#!/usr/bin/env python3
"""Canonical FMB tool for EDF5 -> EDF6 map-field research.

This replaces the historical fmb_convert.py / fmb_rebuild.py / fmb_tree.py /
instant/literal variants with one guarded implementation.

Evidence contract (2026-08-21):
* FMB is CONDITIONAL, not globally "EDF5 byte 0x58 + 5".
* The verified Desert path used the EDF5 FMB with decoded byte 0x58 preserved.
* Shared-map comparisons prove byte 0x58 is map/per-value dependent; HEIGEN507
  is explicitly non-constant.  Therefore the default operation is preservation.
* A transformation is only performed when the caller supplies an explicit
  value mapping, or explicitly asks to derive per-stream values from an EDF6
  reference.

The source-topology rebuild updates the directory and all trailing-section
absolute offsets, so CMPL streams are allowed to change compressed size.  It
never performs the historical unsafe byte-splice that left later offsets stale.

No game paths are hard-coded and no command deploys to Mods\\MAP.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from cmpl_tool import decompress as cmpl_decompress, compress_exact, compress_literal

MAGIC = b"FMB\x00"


def _u32(d: bytes, o: int) -> int:
    if o < 0 or o + 4 > len(d):
        raise ValueError(f"u32 OOB @0x{o:X}")
    return struct.unpack_from("<I", d, o)[0]


def _f32(v: float) -> float:
    return struct.unpack("<f", struct.pack("<f", v))[0]


def merge_bbox(a, b):
    """Reverse-engineered EDF6 FMB tree bbox merge formula.

    Historical fmb_tree.py reported 9648/9648 matches across seven maps under
    its tolerance checks.  Kept here so the canonical tool subsumes that
    analysis rather than requiring another script.
    """
    mins, sizes = [], []
    for k in range(3):
        amax = _f32(a[k] + a[k + 3])
        bmax = _f32(b[k] + b[k + 3])
        a_in_b = b[k] <= a[k] and amax <= bmax
        b_in_a = a[k] <= b[k] and bmax <= amax
        if a_in_b:
            omin = b[k]
        elif b_in_a:
            omin = a[k]
        else:
            if amax >= bmax:
                midx = (amax + bmax) / 2 - b[k + 3]
            else:
                midx = (amax + bmax) / 2 - a[k + 3]
            omin = min(midx, max(a[k], b[k]))
        mins.append(omin)
        sizes.append(max(amax, bmax) - omin)
    return tuple(mins + sizes)


@dataclass
class Record:
    dir_index: int
    kind: str
    offset: int
    raw: bytes
    bbox: tuple[float, ...] | None
    stream: bytes | None = None
    lo_hi: tuple[int, int] | None = None


@dataclass
class FMB:
    raw: bytes
    version: int
    directory_count: int
    directory_offset: int
    t10: int
    t14: int
    t18: int
    x1c: int
    chunk_offset: int
    chunk_count: int
    x28: int
    records: list[Record]


def parse_fmb(d: bytes) -> FMB:
    if len(d) < 0x2C or d[:4] != MAGIC:
        raise ValueError("not an FMB container")
    version = _u32(d, 4)
    dirn = _u32(d, 8)
    diroff = _u32(d, 0x0C)
    t10, t14, t18, x1c, chk, chkcnt, x28 = struct.unpack_from("<7I", d, 0x10)
    if diroff + 4 * dirn > len(d):
        raise ValueError("FMB directory OOB")
    offsets = [_u32(d, diroff + i * 4) for i in range(dirn)]
    if any(o >= len(d) for o in offsets):
        raise ValueError("FMB record offset OOB")

    # Record end is the next record offset, or the first trailing section.
    boundaries = [x for x in (t10, t14, t18, chk, len(d)) if x > 0]
    records = []
    for i, off in enumerate(offsets):
        next_candidates = [o for o in offsets if o > off] + [b for b in boundaries if b > off]
        end = min(next_candidates) if next_candidates else len(d)
        raw = d[off:end]
        if off + 0x28 <= len(d) and d[off + 0x24:off + 0x28] == b"CMPL":
            comp = _u32(d, off + 0x20)
            if comp < 8 or off + 0x24 + comp > len(d):
                raise ValueError(f"wrapper {i} CMPL size invalid")
            stream = d[off + 0x24:off + 0x24 + comp]
            bbox = struct.unpack_from("<6f", d, off + 4)
            records.append(Record(i, "W", off, raw, bbox, stream, None))
        elif len(raw) >= 0x24 and raw[:4] == b"\x00\x00\x00\x00":
            bbox = struct.unpack_from("<6f", d, off + 4)
            lohi = struct.unpack_from("<II", d, off + 0x1C)
            records.append(Record(i, "T", off, raw, bbox, None, lohi))
        else:
            records.append(Record(i, "?", off, raw, None, None, None))
    return FMB(d, version, dirn, diroff, t10, t14, t18, x1c, chk, chkcnt, x28, records)


def _trailing_sections(f: FMB) -> dict[str, bytes]:
    d = f.raw
    ordered = [("t10", f.t10), ("t14", f.t14), ("t18", f.t18), ("chunk", f.chunk_offset)]
    ordered = [(n, o) for n, o in ordered if 0 < o < len(d)]
    ordered.sort(key=lambda x: x[1])
    result = {"t10": b"", "t14": b"", "t18": b"", "chunk": b""}
    for idx, (name, off) in enumerate(ordered):
        end = ordered[idx + 1][1] if idx + 1 < len(ordered) else len(d)
        if name == "chunk" and f.chunk_count:
            expected = off + f.chunk_count * 0x1C
            if expected <= len(d):
                end = expected
        result[name] = d[off:end]
    return result


def rebuild_source_topology(f: FMB, stream_transform: Callable[[int, bytes], bytes]) -> bytes:
    """Rebuild using the source FMB's topology and trailing-section payloads.

    Unlike historical in-place stream replacement, all absolute offsets are
    regenerated.  Unknown directory record kinds are preserved byte-for-byte.
    """
    if f.directory_offset != 0x2C:
        # We can support another offset, but it has not been established by the
        # corpus. Refuse rather than silently normalize an unknown layout.
        raise ValueError(f"unsupported directory offset 0x{f.directory_offset:X}; expected 0x2C")
    out = bytearray(0x2C + 4 * f.directory_count)
    out[:4] = MAGIC
    struct.pack_into("<III", out, 4, f.version, f.directory_count, f.directory_offset)
    dir_offsets = []
    for rec in f.records:
        dir_offsets.append(len(out))
        if rec.kind == "W":
            assert rec.stream is not None and rec.bbox is not None
            new_stream = stream_transform(rec.dir_index, rec.stream)
            # canonical wrapper: count=2, bbox, stream rel=0x24, comp size, CMPL
            out += struct.pack("<I6fII", 2, *rec.bbox, 0x24, len(new_stream))
            out += new_stream
            out += b"\x00" * ((4 - (0x24 + len(new_stream)) % 4) % 4)
        else:
            # Table and unknown record data do not contain absolute pointers in
            # the currently documented layout; preserve exact record bytes.
            out += rec.raw
    for i, off in enumerate(dir_offsets):
        struct.pack_into("<I", out, f.directory_offset + i * 4, off)

    sec = _trailing_sections(f)
    new_offsets = {}
    for name in ("t10", "t14", "t18", "chunk"):
        payload = sec[name]
        if payload:
            new_offsets[name] = len(out)
            out += payload
        else:
            new_offsets[name] = 0
    struct.pack_into("<I", out, 0x10, new_offsets["t10"])
    struct.pack_into("<I", out, 0x14, new_offsets["t14"])
    struct.pack_into("<I", out, 0x18, new_offsets["t18"])
    struct.pack_into("<I", out, 0x1C, f.x1c)
    struct.pack_into("<I", out, 0x20, new_offsets["chunk"])
    struct.pack_into("<I", out, 0x24, f.chunk_count)
    struct.pack_into("<I", out, 0x28, f.x28)
    return bytes(out)


def parse_mapping(spec: str) -> dict[int, int]:
    """Parse e.g. '0:5,1:6,2:7'."""
    out = {}
    if not spec.strip():
        return out
    for part in spec.split(","):
        a, b = part.split(":", 1)
        k, v = int(a, 0), int(b, 0)
        if not 0 <= k <= 255 or not 0 <= v <= 255:
            raise ValueError("mapping values must be bytes")
        out[k] = v
    return out


def patch_stream_byte58(comp: bytes, mapping: dict[int, int], codec: str = "exact") -> bytes:
    dec = bytearray(cmpl_decompress(comp))
    if len(dec) <= 0x58:
        raise ValueError("decoded FMB stream shorter than 0x59 bytes")
    old = dec[0x58]
    if old not in mapping:
        raise ValueError(f"no explicit 0x58 mapping for source value {old}")
    dec[0x58] = mapping[old]
    return compress_exact(bytes(dec)) if codec == "exact" else compress_literal(bytes(dec))


def _stream_values(f: FMB) -> list[dict]:
    rows=[]
    ordinal=0
    for rec in f.records:
        if rec.kind != "W":
            continue
        dec=cmpl_decompress(rec.stream or b"")
        rows.append({
            "stream_index":ordinal,
            "directory_index":rec.dir_index,
            "compressed_size":len(rec.stream or b""),
            "decoded_size":len(dec),
            "byte_0x58":dec[0x58] if len(dec)>0x58 else None,
        })
        ordinal += 1
    return rows


def verify_tree(f: FMB) -> dict:
    stack=[]
    computed={}
    checked=matched=0
    for rec in f.records:
        if rec.kind == "W":
            stack.append(("W", rec.dir_index, rec.bbox, rec.dir_index, rec.dir_index))
        elif rec.kind == "T":
            if len(stack)<2:
                return {"valid_postorder":False,"bbox_components_matched":matched,"bbox_components_checked":checked,"error":f"stack underflow at dir {rec.dir_index}"}
            right=stack.pop(); left=stack.pop()
            merged=merge_bbox(left[2],right[2])
            for a,b in zip(merged,rec.bbox or ()):
                checked+=1
                if abs(a-b)<1e-3: matched+=1
            lo,hi=rec.lo_hi or (-1,-1)
            stack.append(("T",rec.dir_index,merged,min(left[3],right[3]),max(left[4],right[4])))
            computed[rec.dir_index] = merged
        else:
            return {"valid_postorder":False,"bbox_components_matched":matched,"bbox_components_checked":checked,"error":f"unknown directory record {rec.dir_index}"}
    return {"valid_postorder":len(stack)==1,"final_stack_depth":len(stack),"bbox_components_matched":matched,"bbox_components_checked":checked,"bbox_match_ratio":(matched/checked if checked else None)}


def inspect_report(d: bytes) -> dict:
    f=parse_fmb(d); vals=_stream_values(f)
    hist={}
    for r in vals:
        k=str(r["byte_0x58"]); hist[k]=hist.get(k,0)+1
    return {
        "size":len(d),"sha256":hashlib.sha256(d).hexdigest(),"version":f.version,
        "directory_count":f.directory_count,"wrappers":sum(r.kind=="W" for r in f.records),
        "tables":sum(r.kind=="T" for r in f.records),"unknown_records":sum(r.kind=="?" for r in f.records),
        "byte_0x58_histogram":hist,"header_offsets":{"t10":f.t10,"t14":f.t14,"t18":f.t18,"chunk":f.chunk_offset,"chunk_count":f.chunk_count},
        "tree":verify_tree(f),"streams":vals,
    }


def derive_reference_mapping(src: FMB, ref: FMB) -> tuple[dict[int,int], list[int]]:
    """Derive a value mapping only where it is unambiguous across paired streams.

    Returns (mapping, conflicting source byte values).  A per-stream reference
    path is available separately when the E6 map has non-constant mapping.
    """
    a=[r for r in src.records if r.kind=="W"]
    b=[r for r in ref.records if r.kind=="W"]
    seen={}; conflicts=set()
    for ra,rb in zip(a,b):
        da,db=cmpl_decompress(ra.stream or b""),cmpl_decompress(rb.stream or b"")
        if len(da)<=0x58 or len(db)<=0x58: continue
        x,y=da[0x58],db[0x58]
        if x in seen and seen[x]!=y: conflicts.add(x)
        else: seen[x]=y
    for c in conflicts: seen.pop(c,None)
    return seen,sorted(conflicts)


def rebuild_reference_topology(src: FMB, ref: FMB, codec: str="exact") -> bytes:
    """Reference-assisted rebuild using E6 record topology/trailing sections.

    This consolidates fmb_rebuild.py. It is deliberately explicit because it
    depends on an existing EDF6 map and is NOT a source-only conversion.
    """
    sw=[r for r in src.records if r.kind=="W"]
    rw=[r for r in ref.records if r.kind=="W"]
    if len(sw)!=len(rw):
        raise ValueError(f"wrapper count differs: source {len(sw)} ref {len(rw)}")
    converted=[]
    for i,(a,b) in enumerate(zip(sw,rw)):
        da=bytearray(cmpl_decompress(a.stream or b"")); db=cmpl_decompress(b.stream or b"")
        if len(da)!=len(db):
            raise ValueError(f"stream {i} decoded size differs ({len(da)} vs {len(db)}); refusing reference substitution")
        if len(da)>0x58: da[0x58]=db[0x58]
        converted.append(compress_exact(bytes(da)) if codec=="exact" else compress_literal(bytes(da)))
    ci=0
    # Build using reference topology but source stream bboxes/payloads.
    out=bytearray(0x2C+4*ref.directory_count); out[:4]=MAGIC
    struct.pack_into("<III",out,4,ref.version,ref.directory_count,0x2C)
    dirs=[]; stack=[]
    for rec in ref.records:
        dirs.append(len(out))
        if rec.kind=="W":
            src_rec=sw[ci]; stream=converted[ci]
            dec=cmpl_decompress(src_rec.stream or b"")
            bbox=struct.unpack_from("<6f",dec,4) if len(dec)>=28 else src_rec.bbox
            out += struct.pack("<I6fII",2,*bbox,0x24,len(stream)); out += stream
            out += b"\0"*((4-(0x24+len(stream))%4)%4)
            stack.append((bbox,ci,ci)); ci+=1
        elif rec.kind=="T":
            if len(stack)<2: raise ValueError("reference topology stack underflow")
            right=stack.pop(); left=stack.pop(); merged=tuple(_f32(x) for x in merge_bbox(left[0],right[0]))
            out += struct.pack("<I6fII",0,*merged,left[1],right[2]); stack.append((merged,left[1],right[2]))
        else:
            raise ValueError(f"unknown reference record at dir {rec.dir_index}")
    for i,o in enumerate(dirs): struct.pack_into("<I",out,0x2C+i*4,o)
    src_sec=_trailing_sections(src); ref_sec=_trailing_sections(ref)
    # Historical verified rebuild: t10/t18 from source, t14/chunk from E6 reference.
    chosen={"t10":src_sec["t10"],"t14":ref_sec["t14"],"t18":src_sec["t18"],"chunk":ref_sec["chunk"]}
    offs={}
    for n in ("t10","t14","t18","chunk"):
        offs[n]=len(out) if chosen[n] else 0; out += chosen[n]
    for pos,n in ((0x10,"t10"),(0x14,"t14"),(0x18,"t18"),(0x20,"chunk")): struct.pack_into("<I",out,pos,offs[n])
    struct.pack_into("<I",out,0x1C,ref.x1c); struct.pack_into("<I",out,0x24,ref.chunk_count); struct.pack_into("<I",out,0x28,ref.x28)
    return bytes(out)


def main() -> int:
    ap=argparse.ArgumentParser(description="Canonical guarded FMB inspect/convert/rebuild tool")
    sub=ap.add_subparsers(dest="cmd",required=True)
    p=sub.add_parser("inspect"); p.add_argument("input",type=Path); p.add_argument("--compact",action="store_true")
    p=sub.add_parser("preserve"); p.add_argument("input",type=Path); p.add_argument("output",type=Path)
    p=sub.add_parser("patch-map",help="source-topology rebuild with EXPLICIT decoded-byte 0x58 mapping")
    p.add_argument("input",type=Path); p.add_argument("output",type=Path); p.add_argument("--mapping",required=True,help="e.g. 0:5,1:6,2:7"); p.add_argument("--codec",choices=["exact","literal"],default="exact")
    p=sub.add_parser("derive-map",help="compare source/reference and report only unambiguous value mapping")
    p.add_argument("input",type=Path); p.add_argument("edf6_reference",type=Path)
    p=sub.add_parser("rebuild-reference",help="explicit reference-assisted historical reconstruction")
    p.add_argument("input",type=Path); p.add_argument("edf6_reference",type=Path); p.add_argument("output",type=Path); p.add_argument("--codec",choices=["exact","literal"],default="exact")
    a=ap.parse_args(); data=a.input.read_bytes()
    if a.cmd=="inspect":
        r=inspect_report(data)
        if a.compact: r.pop("streams",None)
        print(json.dumps(r,indent=2)); return 0
    if a.cmd=="preserve":
        # Byte-exact copy is intentional and reflects the Desert control evidence.
        a.output.write_bytes(data); print(json.dumps({"mode":"preserve","size":len(data),"sha256":hashlib.sha256(data).hexdigest()},indent=2)); return 0
    src=parse_fmb(data)
    if a.cmd=="patch-map":
        mapping=parse_mapping(a.mapping)
        out=rebuild_source_topology(src,lambda _i,c: patch_stream_byte58(c,mapping,a.codec))
        a.output.write_bytes(out); print(json.dumps({"mode":"explicit_mapping","mapping":mapping,"input_size":len(data),"output_size":len(out),"sha256":hashlib.sha256(out).hexdigest()},indent=2)); return 0
    ref=parse_fmb(a.edf6_reference.read_bytes())
    if a.cmd=="derive-map":
        m,c=derive_reference_mapping(src,ref); print(json.dumps({"unambiguous_mapping":m,"conflicting_source_values":c,"note":"conflicts mean a single value mapping is insufficient; use explicit per-map evidence/reference rebuild"},indent=2)); return 0
    if a.cmd=="rebuild-reference":
        out=rebuild_reference_topology(src,ref,a.codec); a.output.write_bytes(out); print(json.dumps({"mode":"reference_assisted","input_size":len(data),"output_size":len(out),"sha256":hashlib.sha256(out).hexdigest()},indent=2)); return 0
    return 2


if __name__=="__main__":
    raise SystemExit(main())
