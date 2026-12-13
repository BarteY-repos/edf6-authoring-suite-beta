#!/usr/bin/env python3
"""Minimal source EDF5 MAD roster reader.

Traverses the authoritative Havok object graph instead of scanning ITEMs or
relying on historical scratch helper ``audit_box_pair.e5_bodies``.
Only body identity and top-level shape ITEM references are returned; shape
payloads remain lazily decoded by the canonical TagReader later.
"""
from __future__ import annotations
import struct
from pathlib import Path

try:
    from tagreader2015 import TagReader
except ImportError:  # converter/mad may be used next to converter/navmesh common reader
    import sys
    _HERE=Path(__file__).resolve().parent
    for p in (_HERE, _HERE.parent/'navmesh', _HERE.parent.parent/'tools'/'lib'):
        if p.exists(): sys.path.insert(0,str(p))
    from tagreader2015 import TagReader


def _marc_entries(b: bytes):
    if b[:4] != b'MARC':
        raise ValueError('not MARC')
    n=struct.unpack_from('<I',b,4)[0]
    # Sandlot MARC entry table follows 0x0c header; each entry is 0x18 bytes.
    # Parse defensively from the offsets/count fields used by retained map files.
    # Rather than depend on names, locate the unique embedded TAG0 wrapper below.
    return n


def load_mad_payload(path_or_bytes) -> bytes:
    b=path_or_bytes if isinstance(path_or_bytes,(bytes,bytearray)) else Path(path_or_bytes).read_bytes()
    b=bytes(b)
    if len(b)>=8 and b[4:8]==b'TAG0': return b
    if b[:4]==b'TAG0': return struct.pack('>I',len(b)+4)+b
    if b[:4]!=b'MARC': raise ValueError('MAD is neither TAG0 wrapper nor MARC')
    # Robustly locate a size-prefixed TAG0 entry.  Validate the BE wrapper size.
    hits=[]; pos=0
    while True:
        p=b.find(b'TAG0',pos)
        if p<0: break
        if p>=4:
            total=struct.unpack_from('>I',b,p-4)[0]
            if total>=8 and p-4+total<=len(b): hits.append((p-4,total))
        pos=p+4
    if not hits: raise ValueError('MARC contains no valid size-prefixed TAG0 payload')
    # MADs in this corpus contain one collision tagfile entry. Fail on ambiguity.
    uniq=[]
    for x in hits:
        if x not in uniq: uniq.append(x)
    if len(uniq)!=1:
        raise ValueError(f'ambiguous TAG0 payloads in MAD: {uniq[:8]}')
    o,n=uniq[0]
    return b[o:o+n]


def _item_abs(r, idx:int) -> int:
    if not (0 < idx < len(r.items)): raise ValueError(f'ITEM ref OOB: {idx}')
    return r.dataStart + r.items[idx].offset


def _string_item(r, idx:int) -> str:
    if idx==0: return ''
    o=_item_abs(r,idx); it=r.items[idx]
    return r.d[o:o+it.count].split(b'\0',1)[0].decode('utf-8','replace')


def _ptr_array(r, idx:int) -> list[int]:
    if idx==0: return []
    it=r.items[idx]; o=_item_abs(r,idx)
    # Pointer arrays in EDF5 are 32-bit ITEM refs (T*).
    raw=r.d[o:o+it.count*4]
    if len(raw)!=it.count*4: raise ValueError(f'pointer array {idx} truncated')
    return list(struct.unpack_from('<'+'I'*it.count,raw)) if it.count else []


def e5_bodies(path_or_bytes):
    r=TagReader(load_mad_payload(path_or_bytes))
    phys=[i for i,it in enumerate(r.items) if i and it.typ and it.typ.name=='hkpPhysicsData' and it.count==1]
    if len(phys)!=1: raise ValueError(f'expected one hkpPhysicsData ITEM, got {phys}')
    po=_item_abs(r,phys[0])
    systems_arr=struct.unpack_from('<I',r.d,po+4)[0]
    systems=_ptr_array(r,systems_arr)
    if not systems: raise ValueError('hkpPhysicsData.systems is empty')
    rows=[]; seen=set()
    for si in systems:
        if si==0: continue
        sit=r.items[si]
        if not sit.typ or sit.typ.name!='hkpPhysicsSystem':
            raise ValueError(f'system ref {si} has type {sit.typ.name if sit.typ else None}')
        so=_item_abs(r,si)
        bodies_arr=struct.unpack_from('<I',r.d,so+0)[0]
        for bi in _ptr_array(r,bodies_arr):
            if bi==0 or bi in seen: continue
            seen.add(bi)
            it=r.items[bi]
            if not it.typ or it.typ.name!='hkpRigidBody':
                raise ValueError(f'rigidBodies ref {bi} has type {it.typ.name if it.typ else None}')
            bo=_item_abs(r,bi)
            shape=struct.unpack_from('<I',r.d,bo+8)[0]  # hkpWorldObject.collidable.hkpCdBody.shape
            name_ref=struct.unpack_from('<I',r.d,bo+36)[0]
            name=_string_item(r,name_ref)
            if not shape: raise ValueError(f'body {name!r} has null shape')
            rows.append((name,shape,bi))
    if not rows: raise ValueError('no hkpRigidBody rows found')
    return r,rows
