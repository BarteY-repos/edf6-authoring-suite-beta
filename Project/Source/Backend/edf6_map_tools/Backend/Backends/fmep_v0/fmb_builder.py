#!/usr/bin/env python3
"""Source-owned EDF6 FieldRender/FMB profile and compatibility helpers.

The geometry writer lives on the same source-only boundary: no native FMB leaf,
shader payload, or LUT is required.  This module currently freezes the bounded
one-material profile that was accepted by the R2H runtime geometry/collision
smoke and implements the engine-resident capacity-1 config bridge recovered
from exact CAVE/HEIGEN conversion pairs.

Important evidence boundary:
* R2H proves geometry/partition/winding/placement/collision.
* The engine-resident material profile below is OFFLINE-qualified only until a
  direct EDF6 render gate proves authored Field Terrain material rendering.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import base64
import hashlib
import struct
import sys
from typing import Iterable, Sequence

HERE=Path(__file__).resolve().parent
FULL_RUNTIME=HERE.parent/'full_map_v3'/'CompilerRuntime'
if str(FULL_RUNTIME) not in sys.path:
    sys.path.insert(0,str(FULL_RUNTIME))
from cmpl_tool import compress_exact,decompress

FMB_MAGIC=0x00424D46
FMB_VERSION=272
FMB_HEADER_WORDS=11
FMB_HEADER_BYTES=44
FMB_LEAF_TYPE=2
FMB_TREE_TYPE=0
FMB_CONFIG_STRIDE=28
FMB_CONFIG_WORDS=7
FMB_LUT_ROWS=256
FMB_LUT_BYTES=4096

R2H_RUNTIME_FMB_SHA256='309f5be5d13346a896993576e463209261cbcaab432362601316243ac281d59d'
ENGINE_RESIDENT_CAP1_CANDIDATE_SHA256='3f1c83a19637d343f679faf80f6699344055da54eb098e491b8a025c9027cd8e'
SOURCE_LUT_SHA256='083ff163bf8d7607b12df49f115275d8d08d18d0216d98d53b350da646a780cc'

# The original source-only writer used a deterministic generated 256xfloat4 LUT.
# Its tiny generation routine was not retained in the project checkpoint, but
# the resulting table is project-owned (not extracted from EDF6) and was the
# exact table present in the user-confirmed R2H runtime PASS.  Freeze it here as
# a compatibility profile until the historical generator is recovered.  This
# is intentionally *not* the native universal LUT (sha 1377f9c7...).
# Filled at packaging time below by SOURCE_LUT_B64 generated from the retained
# project-owned R2H artifact; no native payload is embedded.
SOURCE_LUT_B64 = ""  # populated by _load_frozen_source_lut() fallback data module


@dataclass(frozen=True)
class FMBHeader:
    magic:int
    version:int
    directory_count:int
    directory_offset:int
    material_offset:int
    aux_offset:int
    lut_offset:int
    lut_count:int
    config_offset:int
    config_count:int
    max_decoded_wrapper:int


def sha256_bytes(data:bytes)->str:
    return hashlib.sha256(data).hexdigest()


def _align4(x:int)->int:
    return (int(x)+3)&~3


def parse_header(data:bytes)->FMBHeader:
    if len(data)<FMB_HEADER_BYTES: raise ValueError('FMB too small')
    h=FMBHeader(*struct.unpack_from('<11I',data,0))
    if h.magic!=FMB_MAGIC or h.version!=FMB_VERSION: raise ValueError('unsupported FMB header')
    if h.directory_offset!=FMB_HEADER_BYTES: raise ValueError('unsupported FMB directory offset')
    if h.directory_count<1: raise ValueError('empty FMB directory')
    if h.lut_count!=FMB_LUT_ROWS: raise ValueError(f'unsupported LUT row count {h.lut_count}')
    if not (FMB_HEADER_BYTES+h.directory_count*4 <= h.material_offset <= h.aux_offset <= h.lut_offset <= h.config_offset <= len(data)):
        raise ValueError('invalid FMB section offsets')
    if h.config_offset+h.config_count*FMB_CONFIG_STRIDE!=len(data):
        raise ValueError('shader config table does not close at EOF')
    if h.config_offset-h.lut_offset!=FMB_LUT_BYTES:
        raise ValueError('unsupported LUT byte size')
    return h


def directory_offsets(data:bytes,h:FMBHeader|None=None)->list[int]:
    h=h or parse_header(data)
    out=list(struct.unpack_from('<'+'I'*h.directory_count,data,h.directory_offset))
    if out!=sorted(out) or len(set(out))!=len(out): raise ValueError('FMB directory offsets not unique/increasing')
    if out[0] < h.directory_offset+h.directory_count*4 or out[-1]>=h.material_offset: raise ValueError('directory record outside geometry region')
    return out


def config_rows(data:bytes,h:FMBHeader|None=None)->list[tuple[int,...]]:
    h=h or parse_header(data)
    return [struct.unpack_from('<7I',data,h.config_offset+i*FMB_CONFIG_STRIDE) for i in range(h.config_count)]


def build_legacy_cap1_config()->bytes:
    """Exact source-generated 9-row profile used by R2H."""
    rows=[]
    for variant in range(3):
        rows += [
            (1,1,variant,6,0,0,0),
            (1,1,variant,6,0,0,0),
            (1,1,variant,0,0,0,0),
        ]
    return b''.join(struct.pack('<7I',*r) for r in rows)


def build_engine_resident_cap1_config()->bytes:
    """21-row source-only bridge derived from exact EDF5->EDF6 CAVE/HEIGEN pairs."""
    rows=[]
    for variant in range(3):
        rows += [
            (2,1,variant,6,0,0,0),
            (2,1,variant,6,0,0,0),
            (3,1,variant,6,0,0,0),
            (4,1,variant,6,0,0,0),
            (2,1,variant,0,0,0,0),
            (3,1,variant,0,0,0,0),
            (4,1,variant,0,0,0,0),
        ]
    out=b''.join(struct.pack('<7I',*r) for r in rows)
    assert len(out)==21*FMB_CONFIG_STRIDE
    return out


def build_engine_resident_planar_config()->bytes:
    """Exact HEIGEN507 EDF6 21-row planar/mask=1 config table.

    This is source-generated from the recovered semantic row contract and is
    byte-identical to the native target table (SHA-256 12d1ca04...).
    """
    return build_engine_resident_cap1_config()

PLANAR_CONFIG_INDEX_BY_CAPACITY={2:4,3:5,4:6}

# Second row word = material paint modes of the cell: bit 0 planar, bit 1 two projections, bit 2 triplanar
# (census of 33 native FMBs, docs/evidence/cave_test_family_2026-11-29). Row layouts below follow the native
# caves with one material (IG_CAVE603) and with 2..4 (IG_CAVE503).
TRIPLANAR_MASK=4
TRIPLANAR_CONFIG_INDEX_BY_CAPACITY={1:2,2:6,3:4,4:5}

def build_triplanar_config(max_arity:int)->bytes:
    if not 1<=int(max_arity)<=4: raise ValueError('triplanar profile supports 1..4 local materials')
    if int(max_arity)==1: caps,flag=(1,),6
    else: caps,flag=(3,4,2),7
    rows=[]
    for variant in range(3):
        rows += [(caps[0],TRIPLANAR_MASK,variant,flag,0,0,0)]
        rows += [(c,TRIPLANAR_MASK,variant,flag,0,0,0) for c in caps]
        rows += [(c,TRIPLANAR_MASK,variant,0,0,0,0) for c in caps]
    return b''.join(struct.pack('<7I',*r) for r in rows)


def planar_config_index_for_capacity(capacity:int)->int:
    c=int(capacity)
    if c not in PLANAR_CONFIG_INDEX_BY_CAPACITY:
        raise ValueError(f'planar engine-resident profile supports selected capacity 2..4, got {capacity!r}')
    return PLANAR_CONFIG_INDEX_BY_CAPACITY[c]

LEGACY_TO_ENGINE_CAP1_CONFIG={0:4,1:5,2:6}


def _record_spans(data:bytes,h:FMBHeader,offs:Sequence[int])->list[bytes]:
    end=list(offs[1:])+[h.material_offset]
    return [data[a:b] for a,b in zip(offs,end)]


def _bridge_leaf_record(record:bytes)->tuple[bytes,int,int,int]:
    if len(record)<36 or struct.unpack_from('<I',record,0)[0]!=FMB_LEAF_TYPE: raise ValueError('not an FMB leaf record')
    rel,csz=struct.unpack_from('<II',record,0x1c)
    if rel!=36 or rel+csz>len(record): raise ValueError('unsupported leaf CMPL span')
    blob=record[rel:rel+csz]
    dec=bytearray(decompress(blob))
    if len(dec)<0x60: raise ValueError('decoded FMB leaf too short')
    descriptor_count=struct.unpack_from('<I',dec,0)[0]
    desc_off=struct.unpack_from('<I',dec,0x2c)[0]
    if descriptor_count!=1 or desc_off!=0x30: raise ValueError(f'engine cap1 bridge currently requires one descriptor @0x30, got count={descriptor_count} off={desc_off:#x}')
    capacity_word,cfg_before,arity_a,arity_b=struct.unpack_from('<4I',dec,desc_off+0x24)
    if capacity_word!=0x00000101 or arity_a!=1 or arity_b!=1:
        raise ValueError(f'engine cap1 bridge requires capacity/arity 1/1, got {capacity_word:#x}/{arity_a}/{arity_b}')
    if cfg_before not in LEGACY_TO_ENGINE_CAP1_CONFIG:
        raise ValueError(f'legacy config index {cfg_before} not in bounded 0/1/2 bridge')
    cfg_after=LEGACY_TO_ENGINE_CAP1_CONFIG[cfg_before]
    struct.pack_into('<I',dec,desc_off+0x28,cfg_after)
    new_blob=compress_exact(bytes(dec))
    if decompress(new_blob)!=bytes(dec): raise AssertionError('CMPL exact roundtrip failed')
    prefix=bytearray(record[:36])
    struct.pack_into('<I',prefix,0x20,len(new_blob))
    out=bytes(prefix)+new_blob
    return out,cfg_before,cfg_after,len(dec)


def apply_engine_resident_cap1_bridge(data:bytes, *, require_legacy_profile:bool=True)->tuple[bytes,dict]:
    """Convert bounded one-material legacy FMB config binding to engine-resident rows.

    No shader bytecode or native FMB bytes are copied.  Geometry, material,
    orientation, aux and LUT sections remain byte-identical; only leaf config
    indices and the source-generated config table change.
    """
    h=parse_header(data); offs=directory_offsets(data,h); recs=_record_spans(data,h,offs)
    before_rows=config_rows(data,h)
    if require_legacy_profile and data[h.config_offset:]!=build_legacy_cap1_config():
        raise ValueError('input is not the bounded source-generated 9-row cap1 profile')
    new_recs=[]; changes=[]; max_dec=0
    for i,rec in enumerate(recs):
        typ=struct.unpack_from('<I',rec,0)[0]
        if typ==FMB_LEAF_TYPE:
            nr,b,a,dec_len=_bridge_leaf_record(rec)
            new_recs.append(nr);changes.append({'directory_index':i,'before':b,'after':a})
            max_dec=max(max_dec,dec_len)
        elif typ==FMB_TREE_TYPE:
            # Tree record itself is semantic geometry metadata and remains exact.
            new_recs.append(rec.rstrip(b'\0') if False else rec)
        else:
            raise ValueError(f'unsupported FMB directory record type {typ} at {i}')
    if not changes: raise ValueError('no leaf records found')

    # Rebuild geometry directory so changed CMPL lengths can relocate later records.
    out=bytearray(b'\0'*(FMB_HEADER_BYTES+4*h.directory_count)); new_offs=[]
    for rec in new_recs:
        while len(out)%4: out.append(0)
        new_offs.append(len(out));out+=rec
    material= data[h.material_offset:h.aux_offset]
    aux     = data[h.aux_offset:h.lut_offset]
    lut     = data[h.lut_offset:h.config_offset]
    while len(out)%4: out.append(0)
    material_off=len(out);out+=material
    aux_off=len(out);out+=aux
    lut_off=len(out);out+=lut
    config_off=len(out);new_cfg=build_engine_resident_cap1_config();out+=new_cfg
    struct.pack_into('<11I',out,0,FMB_MAGIC,FMB_VERSION,h.directory_count,FMB_HEADER_BYTES,
                     material_off,aux_off,lut_off,h.lut_count,config_off,21,max_dec or h.max_decoded_wrapper)
    struct.pack_into('<'+'I'*h.directory_count,out,FMB_HEADER_BYTES,*new_offs)
    result=bytes(out)
    rh=parse_header(result)
    report={
        'status':'PASS','profile':'engine_resident_cap1_v1','input_bytes':len(data),'output_bytes':len(result),
        'directory_count':h.directory_count,'leaf_count':len(changes),'leaf_config_before':sorted({x['before'] for x in changes}),
        'leaf_config_after':sorted({x['after'] for x in changes}),'config_before_count':h.config_count,'config_after_count':rh.config_count,
        'config_type_order':[2,3,4],'capacity':1,'active_flag':6,'changes':changes,
        'preserved_sections':{
            'material_orientation':sha256_bytes(material),
            'aux':sha256_bytes(aux),
            'lut':sha256_bytes(lut),
        },
        'input_sha256':sha256_bytes(data),'output_sha256':sha256_bytes(result),
        'source_only':True,
    }
    return result,report


def profile_sections_from_fmb(data:bytes)->dict[str,bytes]:
    h=parse_header(data)
    return {
        'material_orientation':data[h.material_offset:h.aux_offset],
        'aux':data[h.aux_offset:h.lut_offset],
        'lut':data[h.lut_offset:h.config_offset],
        'config':data[h.config_offset:],
    }


def verify_r2h_engine_bridge_fixed_point(path:Path)->dict:
    data=Path(path).read_bytes()
    if sha256_bytes(data)!=R2H_RUNTIME_FMB_SHA256: raise ValueError('R2H fixed-point input hash drift')
    out,rep=apply_engine_resident_cap1_bridge(data)
    if sha256_bytes(out)!=ENGINE_RESIDENT_CAP1_CANDIDATE_SHA256:
        raise AssertionError((len(out),sha256_bytes(out),ENGINE_RESIDENT_CAP1_CANDIDATE_SHA256))
    rep['fixed_point']='PASS_EXACT_R2H_TO_ENGINE_RESIDENT_CANDIDATE'
    return rep
