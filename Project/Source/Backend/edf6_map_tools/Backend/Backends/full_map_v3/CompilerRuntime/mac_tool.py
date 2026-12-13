#!/usr/bin/env python3
"""Canonical MAC/MAPB/MAPO tool for EDF5 -> EDF6 map-port research.

Why this exists
---------------
The archive contained many mutually inconsistent MAC converters.  This tool
keeps the *verified structural deltas* in one place and exposes unresolved or
reference-assisted operations as explicit modes rather than silently picking a
historical script.

Current evidence contract (2026-08-21)
--------------------------------------
MAPB conversion is REQUIRED:
* T1 56 -> 60 bytes.
* Native cross-game audits place the new zero dword at +0x20 (dw_8); the EDF5
  +0x20 field moves to EDF6 +0x24.  Older notes saying "insert at +0x24" are
  superseded for canonical conversion.
* T2 68 -> 72 bytes, zero dword appended.
* all entry-relative T1 resource/string refs and every T2->T1 ref are rebased.
* EDF6-style weather pointer dwords are zeroed.

SGO semantic normalization is part of the current generic compatibility
profile.  Same-map EDFROOM paired evidence confirms the target schema extension
``CrashType=int32(0)`` on 30/30 matched T1-linked prop SGOs.  The rewrite is
name/graph-driven and preserves all other EDF5 content values.  The accepted
Desert508 regression profile is an explicit historical exception: it may
preserve missing CrashType because that exact suite is runtime-positive.  The
stale historical 16-byte/fixed-index insertion remains forbidden because
classic SGO variable nodes are 12 bytes and that path corrupts relative
strings/pointers.

MAPO conversion is REQUIRED but profile-sensitive.  No universal default is
chosen.  The CLI forces the caller to select a named mode.

No hard-coded game paths.  No automatic deployment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

_HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(_HERE))
from marc_tool import MarcBlock, parse_marc, build_marc

MAPB_MAGIC=b"MAPB"
SGO_MAGIC=b"SGO\x00"


def _i32(d: bytes, o: int) -> int: return struct.unpack_from("<i",d,o)[0]
def _u32(d: bytes, o: int) -> int: return struct.unpack_from("<I",d,o)[0]
def _utf16z(d: bytes, off: int) -> str:
    if not 0 <= off < len(d): raise ValueError(f"string target OOB 0x{off:X}")
    e=off
    while e+1<len(d) and d[e:e+2]!=b"\0\0": e+=2
    if e+1>=len(d): raise ValueError(f"unterminated UTF16 @0x{off:X}")
    return d[off:e].decode("utf-16-le","replace")


@dataclass
class MapbHeader:
    version:int; string_offset:int; string_count:int; sgo_offset:int; sgo_count:int
    t1_offset:int; t1_count:int; t2_offset:int; t2_count:int


def parse_mapb_header(d: bytes) -> MapbHeader:
    if len(d)<0x90 or d[:4]!=MAPB_MAGIC: raise ValueError("not MAPB")
    vals=struct.unpack_from("<9I",d,4)
    h=MapbHeader(*vals)
    if h.version!=2: raise ValueError(f"unexpected MAPB version {h.version}")
    return h


def _sentinel(v:int)->bool: return v in (0,-1)


def mapb_inspect(d: bytes, stride: str="auto") -> dict:
    h=parse_mapb_header(d)
    if stride=="auto":
        # EDF5 is detectable from t2 start when tables are contiguous; otherwise
        # report both possible interpretations instead of guessing.
        delta=h.t2_offset-h.t1_offset
        if h.t1_count and delta==h.t1_count*56: t1s,t2s,profile=56,68,"EDF5-like"
        elif h.t1_count and delta==h.t1_count*60: t1s,t2s,profile=60,72,"EDF6-like"
        else: t1s,t2s,profile=None,None,"ambiguous"
    else:
        t1s,t2s=(56,68) if stride=="edf5" else (60,72); profile=stride
    rep={"size":len(d),"sha256":hashlib.sha256(d).hexdigest(),"version":h.version,
         "string_offset":h.string_offset,"string_count":h.string_count,"sgo_offset":h.sgo_offset,"sgo_count":h.sgo_count,
         "t1_offset":h.t1_offset,"t1_count":h.t1_count,"t2_offset":h.t2_offset,"t2_count":h.t2_count,
         "profile":profile,"t1_stride":t1s,"t2_stride":t2s}
    if t1s:
        bad_parent=0; names=[]; sgo_vars={}; bad_refs=[]
        for i in range(h.t1_count):
            eo=h.t1_offset+i*t1s
            if eo+t1s>len(d): bad_refs.append(f"T1[{i}] OOB"); break
            f=struct.unpack_from("<%di"%(t1s//4),d,eo)
            try:
                name_idx=3
                if not _sentinel(f[name_idx]): names.append(_utf16z(d,eo+0x0C+f[name_idx]))
            except Exception as e: bad_refs.append(f"T1[{i}] name: {e}")
            try:
                if not _sentinel(f[1]):
                    so=eo+4+f[1]
                    if d[so:so+4]==SGO_MAGIC and so+32<=len(d):
                        nv=_u32(d,so+8); sgo_vars[str(nv)]=sgo_vars.get(str(nv),0)+1
                    else: bad_refs.append(f"T1[{i}] SGO target 0x{so:X} invalid")
            except Exception as e: bad_refs.append(f"T1[{i}] SGO: {e}")
        for i in range(h.t2_count):
            eo=h.t2_offset+i*t2s
            if eo+t2s>len(d): bad_parent+=1; break
            rel=_i32(d,eo); ta=eo+rel
            if not (h.t1_offset<=ta<h.t1_offset+h.t1_count*t1s) or ((ta-h.t1_offset)%t1s): bad_parent+=1
        rep.update({"resolved_t1_names":names,"sgo_variable_histogram":sgo_vars,"invalid_t2_parent_refs":bad_parent,"reference_errors":bad_refs})
    return rep


def convert_mapb_structural(mb5: bytes) -> bytes:
    """Source-driven EDF5 MAPB -> EDF6 structural conversion.

    Preserves the complete tail byte-for-byte and moves it as a unit.  This is
    intentionally separate from SGO semantic upgrading.
    """
    h=parse_mapb_header(mb5)
    if h.t2_offset != h.t1_offset + h.t1_count*56:
        raise ValueError("source does not have the expected contiguous EDF5 T1(56) layout")
    old_t2_end=h.t2_offset+h.t2_count*68
    if old_t2_end>len(mb5): raise ValueError("EDF5 T2 table OOB")
    shift=h.t1_count*4+h.t2_count*4
    new_t1o=h.t1_offset
    new_t2o=new_t1o+h.t1_count*60
    tail=mb5[old_t2_end:]

    def moved_target(old_abs:int)->int:
        return old_abs+shift if old_abs>=old_t2_end else old_abs

    nt1=bytearray()
    for i in range(h.t1_count):
        o5=h.t1_offset+i*56; o6=new_t1o+i*60
        f5=list(struct.unpack_from("<14i",mb5,o5)); f6=[0]*15
        def rebase(old_idx:int,new_idx:int)->int:
            v=f5[old_idx]
            if _sentinel(v): return v
            old_target=o5+old_idx*4+v
            return moved_target(old_target)-(o6+new_idx*4)
        f6[0]=f5[0]; f6[1]=rebase(1,1); f6[2]=f5[2]; f6[3]=rebase(3,3)
        f6[4]=f5[4]; f6[5]=rebase(5,5); f6[6]=f5[6]; f6[7]=f5[7]
        f6[8]=0                         # VERIFIED native EDF6 padding @ +0x20
        f6[9]=rebase(8,9)              # old +0x20 LOD -> new +0x24
        f6[10]=f5[9]
        f6[11]=rebase(10,11)           # old +0x28 LOD2 -> new +0x2C
        f6[12:15]=f5[11:14]
        nt1 += struct.pack("<15i",*f6)

    nt2=bytearray()
    for i in range(h.t2_count):
        o5=h.t2_offset+i*68; o6=new_t2o+i*72
        f5=list(struct.unpack_from("<17i",mb5,o5)); target=o5+f5[0]
        if not (h.t1_offset<=target<h.t1_offset+h.t1_count*56) or ((target-h.t1_offset)%56):
            raise ValueError(f"T2[{i}] invalid EDF5 parent ref")
        idx=(target-h.t1_offset)//56; new_target=new_t1o+idx*60
        nt2 += struct.pack("<18i",new_target-o6,*f5[1:17],0)

    hdr=bytearray(mb5[:h.t1_offset])
    # Rebase known absolute tail offsets.
    if h.string_offset: struct.pack_into("<I",hdr,0x08,moved_target(h.string_offset))
    if h.sgo_offset: struct.pack_into("<I",hdr,0x10,moved_target(h.sgo_offset))
    struct.pack_into("<I",hdr,0x18,new_t1o); struct.pack_into("<I",hdr,0x20,new_t2o)
    # EDF6 style: 14 weather-related dwords are zero in the verified profile.
    if len(hdr)>=0x60:
        for off in range(0x28,0x60,4): struct.pack_into("<I",hdr,off,0)
    # Known absolute Table3/Table4 locations.
    for off in (0x78,0x7C):
        if off+4<=len(hdr):
            v=_u32(mb5,off)
            if v: struct.pack_into("<I",hdr,off,moved_target(v))
    # Known field-relative references to grass/scenetype SGOs.
    for off in (0x70,0x88):
        if off+4<=len(hdr):
            v=_i32(mb5,off)
            if not _sentinel(v):
                old_target=off+v; struct.pack_into("<i",hdr,off,moved_target(old_target)-off)
    out=bytes(hdr)+bytes(nt1)+bytes(nt2)+tail
    return out


def _t1_sgo_starts(mb6: bytes) -> list[int]:
    h=parse_mapb_header(mb6)
    if h.t2_offset != h.t1_offset+h.t1_count*60: raise ValueError("not canonical EDF6 T1 stride")
    starts=[]
    for i in range(h.t1_count):
        eo=h.t1_offset+i*60; rel=_i32(mb6,eo+4)
        if _sentinel(rel): continue
        so=eo+4+rel
        if mb6[so:so+4]!=SGO_MAGIC: raise ValueError(f"T1[{i}] points to non-SGO @0x{so:X}")
        starts.append(so)
    return sorted(set(starts))


def upgrade_mapb_sgo33_source_only(mb6: bytes) -> tuple[bytes,dict]:
    """Compatibility wrapper for the superseded 16-byte SGO upgrader.

    Historical implementations inserted a 16-byte tuple into a classic SGO
    whose real variable-node stride is 12 bytes.  That corrupts relative
    string/pointer targets and produced the broken R4 Desert MAPB.  Keep this
    public function only so old callers fail safe: delegate to the semantic
    relocation-based rewriter in :mod:`source_only_sgo`.
    """
    from source_only_sgo import normalize_mapb_crash_type
    out, rep = normalize_mapb_crash_type(mb6, policy='normalize-all-eligible')
    rep = dict(rep)
    rep['legacy_function'] = 'upgrade_mapb_sgo33_source_only'
    rep['legacy_16byte_inserter'] = 'SUPERSEDED_BROKEN_DO_NOT_USE'
    return out, rep


def patch_t1_class_by_model(mb6: bytes, model_name: str, new_class: int) -> tuple[bytes,dict]:
    """Apply an explicit content/profile class correction to one EDF6 T1 row.

    This is intentionally *not* part of :func:`convert_mapb_structural`.  The
    Desert exit-ramp class 3->6 correction is runtime-verified as a grass/
    surface-behavior fix, but it is map content policy rather than a universal
    EDF5->EDF6 binary-format delta.
    """
    h=parse_mapb_header(mb6)
    if h.t2_offset != h.t1_offset+h.t1_count*60:
        raise ValueError('expected canonical EDF6 T1 stride')
    hits=[]
    for i in range(h.t1_count):
        eo=h.t1_offset+i*60
        rel=_i32(mb6,eo+0x0C)
        if _sentinel(rel):
            continue
        name=_utf16z(mb6,eo+0x0C+rel)
        if name.casefold()==model_name.casefold():
            hits.append((i,eo,name,_i32(mb6,eo)))
    if len(hits)!=1:
        raise ValueError(f'expected exactly one T1 model {model_name!r}, found {len(hits)}')
    i,eo,name,old=hits[0]
    out=bytearray(mb6); struct.pack_into('<i',out,eo,int(new_class))
    return bytes(out), {'model':name,'t1_index':i,'old_class':old,'new_class':int(new_class),
                        'evidence':'DESERT_RUNTIME_CONTENT_FIX_NOT_UNIVERSAL_FORMAT_RULE'}

def prune_t2_by_t1(mb6: bytes, t1_index:int, keep:int) -> tuple[bytes,dict]:
    """Explicit experiment/profile operation used for Desert TRB capacity fix.

    Rebuilds T2 and shifts the entire tail; all documented tail pointers are
    relocated.  It never silently assumes T1 index 37 or keep=2.
    """
    h=parse_mapb_header(mb6)
    if h.t2_offset!=h.t1_offset+h.t1_count*60: raise ValueError("expected EDF6 T1 stride")
    old_end=h.t2_offset+h.t2_count*72
    entries=[]; matched=kept=removed=0
    for i in range(h.t2_count):
        eo=h.t2_offset+i*72; e=mb6[eo:eo+72]; target=eo+_i32(e,0)
        idx=(target-h.t1_offset)//60 if h.t1_offset<=target<h.t1_offset+h.t1_count*60 else -1
        if idx==t1_index:
            matched+=1
            if kept>=keep: removed+=1; continue
            kept+=1
        entries.append((idx,e))
    delta=-(removed*72); new_count=len(entries); new_end=old_end+delta
    nt2=bytearray()
    for i,(idx,e) in enumerate(entries):
        eo=h.t2_offset+i*72; ne=bytearray(e)
        if idx>=0: struct.pack_into("<i",ne,0,(h.t1_offset+idx*60)-eo)
        nt2+=ne
    out=bytearray(mb6[:h.t2_offset])+nt2+mb6[old_end:]
    struct.pack_into("<I",out,0x24,new_count)
    def reloc(v:int)->int: return v+delta if v>=old_end else v
    for off in (0x08,0x10,0x78,0x7C):
        if off+4<=len(mb6):
            v=_u32(mb6,off)
            if v: struct.pack_into("<I",out,off,reloc(v))
    for off in (0x70,0x88):
        if off+4<=len(mb6):
            v=_i32(mb6,off)
            if not _sentinel(v): struct.pack_into("<i",out,off,reloc(off+v)-off)
    # T1 refs to tail also move.
    for i in range(h.t1_count):
        eo=h.t1_offset+i*60
        for field_off in (0x04,0x0C,0x14,0x24,0x2C):
            v=_i32(mb6,eo+field_off)
            if _sentinel(v): continue
            struct.pack_into("<i",out,eo+field_off,reloc(eo+field_off+v)-(eo+field_off))
    return bytes(out),{"matched":matched,"kept":kept,"removed":removed,"new_t2_count":new_count}


def mapo_shift8(mo: bytes) -> bytes:
    """Shared-map +8 MAPO profile. Explicit only; NOT universal/Desert default."""
    if len(mo)<0x60 or mo[:4]!=b"MAPO": raise ValueError("not MAPO")
    out=bytearray(mo[:0x58]+b"\0"*8+mo[0x58:])
    # Documented absolute table offsets that move if they target the shifted tail.
    for off in (0x08,0x20,0x28,0x30,0x38,0x40,0x48):
        if off+4<=len(mo):
            v=_u32(mo,off); struct.pack_into("<I",out,off,v+8 if v>=0x58 else v)
    return bytes(out)


def mapo_desert_clean_tables(mo: bytes,t1_count:int,t2_count:int)->bytes:
    """Latest 2026-08-21 zero-graft Desert MAPO candidate, parameterized.

    This reproduces the source-derived +0x50/+0x58 table strategy from the
    latest clean script but is tagged candidate rather than verified runtime.
    """
    if len(mo)<0x60 or mo[:4]!=b"MAPO": raise ValueError("not MAPO")
    spatial=_u32(mo,0x08); out=bytearray(mo)
    p50=len(out)
    for k in range(t2_count): out += struct.pack("<3I",spatial+k*8,(t2_count-k)*12,0)
    p58=len(out)
    for _ in range(t1_count): out += struct.pack("<3I",0,1,0)
    struct.pack_into("<IIII",out,0x50,p50,t2_count,p58,t1_count)
    return bytes(out)


def convert_mac(src: bytes, *, sgo_mode:str, mapo_mode:str, rmpa:bytes|None,
                prune_t1:int|None=None, prune_keep:int|None=None) -> tuple[bytes,dict]:
    _hdr,blocks=parse_marc(src); out=[]; report={"blocks":[],"evidence":[]}; t1c=t2c=None
    for b in blocks:
        payload=b.payload; action="preserve"
        if b.name=="map.mapb":
            payload=convert_mapb_structural(payload); action="MAPB structural EDF5->EDF6"
            if sgo_mode in ("normalize-crashtype","upgrade-33"):
                payload,srep=upgrade_mapb_sgo33_source_only(payload); report["sgo"]=srep; action += "+ canonical CrashType schema normalization"
                if sgo_mode=="upgrade-33": report.setdefault("warnings",[]).append("legacy sgo_mode upgrade-33 alias used; prefer normalize-crashtype")
            elif sgo_mode in ("preserve-research","preserve"):
                report.setdefault("warnings",[]).append("CrashType schema left unnormalized by explicit research/legacy request")
            else: raise ValueError(sgo_mode)
            if prune_t1 is not None:
                if prune_keep is None: raise ValueError("prune_keep required")
                payload,prep=prune_t2_by_t1(payload,prune_t1,prune_keep); report["prune"]=prep; action += "+ explicit T2 prune"
            hh=parse_mapb_header(payload); t1c,t2c=hh.t1_count,hh.t2_count
        elif b.name=="map.mapo":
            if mapo_mode=="shift8": payload=mapo_shift8(payload); action="MAPO shared-profile +8"
            elif mapo_mode=="desert-clean":
                if t1c is None: raise ValueError("map.mapb must precede map.mapo for desert-clean mode")
                payload=mapo_desert_clean_tables(payload,t1c,t2c); action="MAPO Desert zero-graft candidate"
            elif mapo_mode=="preserve-experiment": action="MAPO preserved BY EXPLICIT REQUEST (not EDF6-native claim)"
            else: raise ValueError(mapo_mode)
        elif b.name=="map.rmpa" and rmpa is not None:
            payload=rmpa; action="replace with explicit converted EDF6 RMPA"
        out.append(MarcBlock(b.name,payload,0)); report["blocks"].append({"name":b.name,"input_size":len(b.payload),"output_size":len(payload),"action":action})
    result=build_marc(out); report.update({"input_size":len(src),"output_size":len(result),"output_sha256":hashlib.sha256(result).hexdigest(),"sgo_mode":sgo_mode,"mapo_mode":mapo_mode})
    return result,report


def main()->int:
    ap=argparse.ArgumentParser(description="Canonical guarded MAC/MAPB/MAPO converter")
    sub=ap.add_subparsers(dest="cmd",required=True)
    p=sub.add_parser("inspect-mapb"); p.add_argument("input",type=Path); p.add_argument("--profile",choices=["auto","edf5","edf6"],default="auto")
    p=sub.add_parser("convert-mapb"); p.add_argument("input",type=Path); p.add_argument("output",type=Path);
    p.add_argument("--normalize-crashtype",action="store_true",help="apply current semantic CrashType schema normalization")
    p.add_argument("--upgrade-sgo33",action="store_true",help="legacy alias for --normalize-crashtype")
    p=sub.add_parser("convert-mac"); p.add_argument("input",type=Path); p.add_argument("output",type=Path)
    p.add_argument("--sgo-mode",choices=["normalize-crashtype","preserve-research","upgrade-33","preserve"],default="normalize-crashtype",
                   help="compatibility default normalizes CrashType; preserve is a supported explicit A/B policy")
    p.add_argument("--mapo-mode",choices=["shift8","desert-clean","preserve-experiment"],required=True)
    p.add_argument("--rmpa",type=Path,help="explicit already-converted EDF6 RMPA payload")
    p.add_argument("--prune-t1",type=int); p.add_argument("--prune-keep",type=int)
    a=ap.parse_args(); d=a.input.read_bytes()
    if a.cmd=="inspect-mapb": print(json.dumps(mapb_inspect(d,a.profile),indent=2)); return 0
    if a.cmd=="convert-mapb":
        o=convert_mapb_structural(d); rep={"structural":True}
        if a.normalize_crashtype or a.upgrade_sgo33:
            o,srep=upgrade_mapb_sgo33_source_only(o); rep["sgo"]=srep
            if a.upgrade_sgo33: rep["warning"]="--upgrade-sgo33 is a legacy alias; use --normalize-crashtype"
        a.output.write_bytes(o); rep.update({"output_size":len(o),"sha256":hashlib.sha256(o).hexdigest()}); print(json.dumps(rep,indent=2)); return 0
    rmpa=a.rmpa.read_bytes() if a.rmpa else None
    o,rep=convert_mac(d,sgo_mode=a.sgo_mode,mapo_mode=a.mapo_mode,rmpa=rmpa,prune_t1=a.prune_t1,prune_keep=a.prune_keep)
    a.output.write_bytes(o); print(json.dumps(rep,indent=2)); return 0

if __name__=="__main__": raise SystemExit(main())
