#!/usr/bin/env python3
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Mapping, Sequence
import hashlib
import struct

SGO_MAGIC=0x004F4753
SGO_VERSION=258


def build_grass_merge_registry(entries: Mapping[str,int] | Sequence[tuple[str,int]]) -> bytes:
    """Build classic-SGO grass.merge registry: vegetation asset name -> integer slot.

    Native controls:
    - Desert508: sk_grassleaf504a -> 0 (86 bytes)
    - HEIGEN507: flower/grass names -> slots 1,4,0,2,3 (286 bytes)
    """
    items=list(entries.items()) if hasattr(entries,'items') else list(entries)
    if not items:
        raise ValueError('grass.merge registry cannot be empty')
    if len({name for name,_ in items})!=len(items):
        raise ValueError('duplicate grass.merge names')
    n=len(items); var_off=32; names_off=var_off+n*12; strings_off=names_off+n*8
    raw_names=[]; pos=strings_off
    for name,_slot in items:
        if not name or '\x00' in name: raise ValueError('invalid registry name')
        raw=(name+'\0').encode('utf-16le'); raw_names.append((pos,raw)); pos+=len(raw)
    out=bytearray(pos)
    struct.pack_into('<8I',out,0,SGO_MAGIC,SGO_VERSION,n,var_off,n,names_off,0,strings_off)
    for i,((name,slot),(name_pos,raw)) in enumerate(zip(items,raw_names)):
        if not -(2**31) <= int(slot) < 2**31: raise ValueError('slot int32 overflow')
        struct.pack_into('<III',out,var_off+i*12,1,4,int(slot)&0xffffffff)
        row=names_off+i*8
        struct.pack_into('<iI',out,row,name_pos-row,i)
        out[name_pos:name_pos+len(raw)]=raw
    return bytes(out)


@dataclass
class _Node:
    typ:int
    value:Any
    offset:int|None=None
    child_off:int|None=None


def _arr(xs): return _Node(0,list(xs))
def _int(v): return _Node(1,int(v))
def _float(v): return _Node(2,float(v))
def _string(v): return _Node(3,str(v))


def build_grassdens2small_profile(species_name: str='sk_grassleaf504a') -> bytes:
    """Source-build the recovered GrassDens2Small GRB fixed semantic profile.

    This reproduces accepted Desert508 exactly for the canonical species name.
    Numeric rule meanings are intentionally *not* guessed into UI labels yet.
    They are retained as the recovered fixed profile until controlled runtime
    mutation/cross-map evidence promotes individual parameters.
    """
    if not species_name or '\x00' in species_name:
        raise ValueError('invalid species name')
    # Fully recovered classic-SGO semantic tree.  Values are expressed as typed
    # source data, not copied bytes.
    rules=_arr([
        _arr([_arr([_float(1.0), _arr([_arr([_int(0), _arr([_float(0),_float(0),_float(1),_float(1)]), _float(1.0)])])])]),
        _arr([_arr([_float(1.6),_float(0.02)]),_arr([_float(0.4),_float(0.05)])]),
        _arr([_arr([_float(9.0),_arr([
            _arr([_float(235),_float(235),_float(235)]),
            _arr([_float(192),_float(192),_float(192)]),
            _arr([_float(160),_float(160),_float(160)]),
            _arr([_float(128),_float(128),_float(128)]),
            _arr([_float(235),_float(230),_float(195)]),
            _arr([_float(205),_float(185),_float(145)]),
            _arr([_float(163),_float(189),_float(225)]),
            _arr([_float(219),_float(181),_float(149)]),
        ])])]),
        _arr([_float(2.0)]),
    ])
    strings=_arr([_string(species_name)])
    roots=[rules,strings]; root_names=['rules','strings']
    for i,n in enumerate(roots): n.offset=32+i*12
    cursor=32+len(roots)*12
    def alloc_arrays(n:_Node):
        nonlocal cursor
        if n.typ==0:
            n.child_off=cursor
            for i,ch in enumerate(n.value): ch.offset=cursor+i*12
            cursor += len(n.value)*12
            for ch in n.value: alloc_arrays(ch)
    for n in roots: alloc_arrays(n)
    names_off=cursor; cursor += 16
    # Canonical recovered string allocation order for this GRB profile.
    rules_name_off=cursor; rules_raw='rules\0'.encode('utf-16le'); cursor+=len(rules_raw)
    species_off=cursor; species_raw=(species_name+'\0').encode('utf-16le'); cursor+=len(species_raw)
    strings_name_off=cursor; strings_raw='strings\0'.encode('utf-16le'); cursor+=len(strings_raw)
    out=bytearray(cursor)
    struct.pack_into('<8I',out,0,SGO_MAGIC,SGO_VERSION,2,32,2,names_off,0,rules_name_off)
    def emit(n:_Node):
        assert n.offset is not None
        if n.typ==0:
            raw=n.child_off-n.offset; size=len(n.value)
        elif n.typ==1:
            raw=int(n.value)&0xffffffff; size=4
        elif n.typ==2:
            raw=struct.unpack('<I',struct.pack('<f',float(n.value)))[0]; size=4
        elif n.typ==3:
            raw=species_off-n.offset; size=len(species_name)
        else: raise AssertionError(n.typ)
        struct.pack_into('<III',out,n.offset,n.typ,size,raw)
        if n.typ==0:
            for ch in n.value: emit(ch)
    for n in roots: emit(n)
    struct.pack_into('<iI',out,names_off,rules_name_off-names_off,0)
    struct.pack_into('<iI',out,names_off+8,strings_name_off-(names_off+8),1)
    out[rules_name_off:rules_name_off+len(rules_raw)]=rules_raw
    out[species_off:species_off+len(species_raw)]=species_raw
    out[strings_name_off:strings_name_off+len(strings_raw)]=strings_raw
    return bytes(out)


def canonical_selftest() -> dict:
    desert_merge=build_grass_merge_registry([('sk_grassleaf504a',0)])
    heigen_merge=build_grass_merge_registry([
        ('sk_flower501',1),('sk_flower502',4),('sk_grassleaf501a',0),('sk_grassleaf502a',2),('sk_grassleaf503a',3)
    ])
    grb=build_grassdens2small_profile('sk_grassleaf504a')
    got={
      'desert_grass_merge':{'bytes':len(desert_merge),'sha256':hashlib.sha256(desert_merge).hexdigest()},
      'heigen_grass_merge':{'bytes':len(heigen_merge),'sha256':hashlib.sha256(heigen_merge).hexdigest()},
      'desert_grassdens2small_grb':{'bytes':len(grb),'sha256':hashlib.sha256(grb).hexdigest()},
    }
    expected={
      'desert_grass_merge':(86,'5203620371650496f62fe3d8aaaee029c6b9ced2d148fb273fbd2e2a8c9af158'),
      'heigen_grass_merge':(286,'17dcb42974d6a15852fdd3d3913eb43efb4be2d31978c141e0e4b62ade5899e5'),
      'desert_grassdens2small_grb':(830,'2f4d759ea752676337027a462e01be968134120fc490b4cb0a32b49eb85a6120'),
    }
    for k,(size,sha) in expected.items():
        if got[k]['bytes']!=size or got[k]['sha256']!=sha:
            raise AssertionError((k,got[k],expected[k]))
    return {'status':'PASS','outputs':got}

if __name__=='__main__':
    import json
    print(json.dumps(canonical_selftest(),indent=2))
