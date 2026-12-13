#!/usr/bin/env python3
"""Canonical RAB/SSA tool for EDF5 -> EDF6 map resources.

Consolidates rab_convert.py, rab_pack.py, rab_inspect.py, the corrected CMPL
lineage and the current MDB converter.  The canonical conversion does NOT
assume that an EDF5 RAB can be copied 1:1: it rebuilds the SSA tables and can
convert every embedded MDB through the canonical MDB converter.  That MDB
converter includes the runtime-positive EDF6/v32 Object-name-role reconstruction
from the source linked-bone graph.

Opaque entries (for example verified DDS payloads) are preserved byte-for-byte.
No hard-coded game paths and no automatic deployment are used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from cmpl_tool import decompress as cmpl_decompress, compress_exact
from mdb_tool import MDBModel, convert_model_to_edf6


def _read_utf16(data: bytes, off: int) -> str:
    if not 0 <= off < len(data):
        raise ValueError(f"string offset OOB: 0x{off:X}")
    end = off
    while end + 1 < len(data) and data[end:end+2] != b"\x00\x00":
        end += 2
    if end + 1 >= len(data):
        raise ValueError(f"unterminated UTF-16 string @0x{off:X}")
    return data[off:end].decode("utf-16-le", "replace")


def parse_ssa_bytes(d: bytes) -> dict:
    if len(d) < 0x28 or d[:4] != b"SSA\x00":
        raise ValueError("not an SSA/RAB container")
    magic, ver, content_start, max_comp, max_dec, count, info_pos, names_pos, ntypes, tt = struct.unpack_from("<10I", d, 0)
    if info_pos + count * 0x20 > len(d):
        raise ValueError("SSA info table OOB")
    entries=[]
    for i in range(count):
        off=info_pos+i*0x20
        rel,csize,tidx,hd,ft1,ft2,doff,z=struct.unpack_from("<8I",d,off)
        name=_read_utf16(d, off + rel)
        if doff + csize > len(d):
            raise ValueError(f"entry {i} {name!r} payload OOB")
        entries.append({"name":name,"csize":csize,"tidx":tidx,"hd":hd,"ft":(ft1,ft2),"doff":doff,"z":z,"blob":d[doff:doff+csize]})
    types=[]
    for t in range(ntypes):
        eo=tt+t*4
        rel=struct.unpack_from("<i",d,eo)[0]
        types.append(_read_utf16(d, eo+rel))
    return {"ver":ver,"content_start":content_start,"max_comp":max_comp,"max_dec":max_dec,"ntypes":ntypes,"entries":entries,"types":types,
            "info_pos":info_pos,"names_pos":names_pos,"type_table":tt}


def parse_ssa(path: Path | str) -> dict:
    return parse_ssa_bytes(Path(path).read_bytes())


def decompressed_size(blob: bytes) -> int:
    if blob[:4] == b"CMPL" and len(blob) >= 8:
        return struct.unpack_from(">I", blob, 4)[0]
    return len(blob)


def build_ssa(entries: list[dict], ver: int, types: list[str], *, preserve_order: bool=False) -> bytes:
    if preserve_order:
        new_entries=list(entries)
    else:
        new_entries=sorted(entries,key=lambda e:(e["tidx"],e["name"]))
    count=len(new_entries); ntypes=len(types)
    info_pos=0x28
    names_pos=info_pos+count*0x20
    tt=names_pos+count*8
    pos=tt+ntypes*4

    # Single lexicographically sorted pool, matching the measured E6 layout.
    string_items=[(t,"type",i) for i,t in enumerate(types)] + [(e["name"],"name",i) for i,e in enumerate(new_entries)]
    string_items.sort(key=lambda x:x[0])
    type_abs=[None]*ntypes
    name_abs={}
    blob=bytearray()
    for s,kind,idx in string_items:
        absolute=pos+len(blob)
        if kind=="type": type_abs[idx]=absolute
        else: name_abs.setdefault(s,absolute)
        blob += (s+"\x00").encode("utf-16-le")
    data_start=pos+len(blob)
    doffs=[]; p=data_start
    for e in new_entries:
        doffs.append(p); p += len(e["blob"])

    max_comp=max((len(e["blob"]) for e in new_entries), default=0)
    max_dec=max((decompressed_size(e["blob"]) for e in new_entries), default=0)

    out=bytearray(b"SSA\x00")
    out += struct.pack("<9I",ver,data_start,max_comp,max_dec,count,info_pos,names_pos,ntypes,tt)
    for i,e in enumerate(new_entries):
        off=info_pos+i*0x20
        out += struct.pack("<iIIIIIII", name_abs[e["name"]]-off, len(e["blob"]), int(e["tidx"]), int(e.get("hd",0)), 0,0,doffs[i],0)
    # name-sorted lookup table
    indexed=list(enumerate(new_entries))
    indexed.sort(key=lambda t:t[1]["name"])
    for table_i,(info_i,e) in enumerate(indexed):
        off=names_pos+table_i*8
        out += struct.pack("<iI",name_abs[e["name"]]-off,info_i)
    for i,t in enumerate(types):
        eo=tt+i*4
        out += struct.pack("<i",int(type_abs[i])-eo)
    out += blob
    for e in new_entries: out += e["blob"]
    return bytes(out)


def inspect_report(data: bytes) -> dict:
    p=parse_ssa_bytes(data)
    exts={}
    for e in p["entries"]:
        ext=Path(e["name"]).suffix.lower() or "<none>"
        exts[ext]=exts.get(ext,0)+1
    return {
        "size":len(data),"version":p["ver"],"entry_count":len(p["entries"]),"types":p["types"],"extensions":dict(sorted(exts.items())),
        "max_comp_declared":p["max_comp"],"max_dec_declared":p["max_dec"],
        "max_comp_actual":max((len(e["blob"]) for e in p["entries"]),default=0),
        "max_dec_actual":max((decompressed_size(e["blob"]) for e in p["entries"]),default=0),
    }


def convert_mdb_entries(data: bytes, *, codec: str="exact", preserve_order: bool=False) -> tuple[bytes,dict]:
    p=parse_ssa_bytes(data)
    converted=[]; reports=[]
    for e in p["entries"]:
        ne=dict(e)
        if e["name"].lower().endswith(".mdb"):
            raw=cmpl_decompress(e["blob"]) if e["blob"][:4]==b"CMPL" else e["blob"]
            model=MDBModel(raw)
            out_raw=convert_model_to_edf6(model)
            if codec=="exact":
                out_blob=compress_exact(out_raw)
            elif codec=="literal":
                out=bytearray(b"CMPL"+struct.pack(">I",len(out_raw)))
                for i in range(0,len(out_raw),8):
                    chunk=out_raw[i:i+8]; out.append((1<<len(chunk))-1); out += chunk
                out_blob=bytes(out)
            else:
                raise ValueError(codec)
            ne["blob"]=out_blob; ne["csize"]=len(out_blob)
            reports.append({"name":e["name"],"input_raw_size":len(raw),"output_raw_size":len(out_raw),"input_version":struct.unpack_from("<I",raw,4)[0] if raw[:4]==b"MDB0" else None,
                            "output_version":struct.unpack_from("<I",out_raw,4)[0] if out_raw[:4]==b"MDB0" else None,
                            "output_sha256":hashlib.sha256(out_blob).hexdigest()})
        converted.append(ne)
    result=build_ssa(converted,p["ver"],p["types"],preserve_order=preserve_order)
    return result,{"mdb_converted":len(reports),"entries":len(converted),"codec":codec,"models":reports}



def ensure_localenv_aliases(data: bytes, map_name: str, preset: str, *, include_lowercase: bool=True) -> tuple[bytes, dict]:
    """Ensure the EDF6 LocalEnv resolver query names exist in a weather RAB.

    This does not synthesize texture content.  It aliases an already-present
    LocalEnv payload in the supplied RAB under the exact target names.  The
    payload provenance therefore remains the input RAB/reference.
    """
    p=parse_ssa_bytes(data)
    main=lod=None
    for e in p["entries"]:
        n=e["name"].lower()
        if "localenv" not in n: continue
        if ".lod." in n or "lod.dds" in n: lod=dict(e)
        elif main is None: main=dict(e)
    if main is None:
        raise ValueError("input RAB contains no LocalEnv texture payload to alias")
    target_main=f"LocalEnv_{map_name}_{preset}.dds"
    target_lod=f"LocalEnv_{map_name}_{preset}.LOD.dds"
    entries=list(p["entries"])
    additions=[]
    for template,name in ((main,target_main),(lod or main,target_lod)):
        ne=dict(template); ne["name"]=name; additions.append(ne)
        if include_lowercase:
            nl=dict(template); nl["name"]=name.lower(); additions.append(nl)
    # Case-sensitive names may both be queried in historical experiments; only
    # deduplicate exact spellings, not lowercase-equivalent spellings.
    by_name={e["name"]:e for e in entries}
    for e in additions: by_name[e["name"]]=e
    out_entries=list(by_name.values())
    out=build_ssa(out_entries,p["ver"],p["types"],preserve_order=False)
    return out,{"mode":"LOCALENV_ALIAS","map_name":map_name,"preset":preset,"source_main":main["name"],"source_lod":(lod or main)["name"],"target_names":[e["name"] for e in additions],"entry_count":len(out_entries),"warning":"texture bytes are aliased, not synthesized"}

def main() -> int:
    ap=argparse.ArgumentParser(description="Canonical RAB/SSA inspect/rebuild/MDB conversion tool")
    sub=ap.add_subparsers(dest="cmd",required=True)
    i=sub.add_parser("inspect"); i.add_argument("input",type=Path)
    n=sub.add_parser("normalize"); n.add_argument("input",type=Path); n.add_argument("output",type=Path); n.add_argument("--preserve-order",action="store_true")
    c=sub.add_parser("convert-mdbs"); c.add_argument("input",type=Path); c.add_argument("output",type=Path); c.add_argument("--codec",choices=["exact","literal"],default="exact"); c.add_argument("--preserve-order",action="store_true")
    w=sub.add_parser("ensure-localenv"); w.add_argument("input",type=Path); w.add_argument("output",type=Path); w.add_argument("--map-name",required=True); w.add_argument("--preset",required=True); w.add_argument("--no-lowercase-alias",action="store_true")
    args=ap.parse_args(); data=args.input.read_bytes()
    if args.cmd=="inspect": print(json.dumps(inspect_report(data),indent=2)); return 0
    if args.cmd=="normalize":
        p=parse_ssa_bytes(data); out=build_ssa(p["entries"],p["ver"],p["types"],preserve_order=args.preserve_order); args.output.write_bytes(out)
        print(json.dumps({"input":len(data),"output":len(out),"sha256":hashlib.sha256(out).hexdigest()},indent=2)); return 0
    if args.cmd=="ensure-localenv":
        out,report=ensure_localenv_aliases(data,args.map_name,args.preset,include_lowercase=not args.no_lowercase_alias); args.output.write_bytes(out); report["output_size"]=len(out); report["output_sha256"]=hashlib.sha256(out).hexdigest(); print(json.dumps(report,indent=2)); return 0
    out,report=convert_mdb_entries(data,codec=args.codec,preserve_order=args.preserve_order); args.output.write_bytes(out); report["output_size"]=len(out); report["output_sha256"]=hashlib.sha256(out).hexdigest(); print(json.dumps(report,indent=2)); return 0


if __name__=="__main__": raise SystemExit(main())
