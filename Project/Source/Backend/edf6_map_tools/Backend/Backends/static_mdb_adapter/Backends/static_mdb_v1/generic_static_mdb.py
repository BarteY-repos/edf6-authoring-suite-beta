#!/usr/bin/env python3
"""Donor-free generic static EDF6 MDB authoring subset.

Scope v1:
- Wavefront OBJ, triangulated faces
- one EDF MDB object containing N mesh sections
- N named materials using the runtime-qualified snd_Map_Object_NoAO ABI
- POSITION/NORMAL/BINORMAL/TANGENT/UV0 + static blend lanes
- uint16 indices, automatic mesh splitting before the 65535-vertex limit
- no requirement that the visual OBJ is closed/manifold

The binary writer is the maintained EDF6 serializer from mdb_tool.py.  No MDB
file is read as a scaffold at compile time: bones, declarations and material
ABI are synthesized from the frozen, runtime-qualified static profile.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from mdb_tool import MDBModel, convert_model_to_edf6, encode_lane
import cmpl_tool as cmpl

cmpl.NULL = 0x1000
cmpl.MAXC = 18

MAX_MESH_VERTICES = 65535
MAX_TRIANGLES_PER_MESH = MAX_MESH_VERTICES // 3
CANONICAL_DECLARATIONS = [
    {"format": 7, "byte_offset": 0,  "stream": 0, "semantic_name": "POSITION",     "width": 8},
    {"format": 7, "byte_offset": 8,  "stream": 0, "semantic_name": "NORMAL",       "width": 8},
    {"format": 7, "byte_offset": 16, "stream": 0, "semantic_name": "BINORMAL",     "width": 8},
    {"format": 7, "byte_offset": 24, "stream": 0, "semantic_name": "TANGENT",      "width": 8},
    {"format": 12,"byte_offset": 32, "stream": 0, "semantic_name": "TEXCOORD",     "width": 8},
    {"format": 1, "byte_offset": 40, "stream": 0, "semantic_name": "BLENDWEIGHT",  "width": 16},
    {"format": 21,"byte_offset": 56, "stream": 0, "semantic_name": "BLENDINDICES", "width": 4},
]


# Exact declaration ABI observed on every one of the 28 native
# snd_BRDF_Map_Build_Basic_NC materials in the retained HEIGEN507 +
# NW_EUROPE01 corpus.  The apparently unusual occurrence order is real and is
# intentionally preserved rather than normalized to the generic static layout.
TERRAIN_3UV_DECLARATIONS = [
    {"format": 7, "byte_offset": 0,  "stream": 0, "semantic_name": "BINORMAL",     "width": 8},
    {"format": 12,"byte_offset": 8,  "stream": 1, "semantic_name": "TEXCOORD",     "width": 8},
    {"format": 7, "byte_offset": 16, "stream": 0, "semantic_name": "TANGENT",      "width": 8},
    {"format": 7, "byte_offset": 24, "stream": 0, "semantic_name": "NORMAL",       "width": 8},
    {"format": 7, "byte_offset": 32, "stream": 0, "semantic_name": "POSITION",     "width": 8},
    {"format": 12,"byte_offset": 40, "stream": 0, "semantic_name": "TEXCOORD",     "width": 8},
    {"format": 12,"byte_offset": 48, "stream": 2, "semantic_name": "TEXCOORD",     "width": 8},
    {"format": 1, "byte_offset": 56, "stream": 0, "semantic_name": "BLENDWEIGHT",  "width": 16},
    {"format": 21,"byte_offset": 72, "stream": 0, "semantic_name": "BLENDINDICES", "width": 4},
]

# Frozen static 3-bone profile.  It contains no resource/string identity; name
# indices are 0/1/2 and are supplied by our synthetic name table.  Bone 2 AABB
# center/half-extents are overwritten per authored model below.
_BONE_HEX = [
"00000000ffffffffffffffff01000000000000000100000000010000000000000000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f0000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f000000000000008000000080000000800000803f0000000000000000000000000000803f0000000000000000000000000000803f",
"0100000000000000ffffffff02000000010000000100000000010000000000000000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f0000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f000000000000008000000080000000800000803f0000000000000000000000000000803f0000000000000000000000000000803f",
"0200000001000000ffffffffffffffff020000000000000002020100000000000000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f0000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f000000000000000000000000000000000000803f0000a0408fc2753d14ae9f400000803f000000008fc2753d000000000000803f",
]

NOAO_PARAMETERS = [
    ("diffuse",         [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 4),
    ("change_color",    [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 4),
    ("normal_amount",   [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 1, 2),
    ("specular_pow",    [60.0,1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("specular_color",  [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 4),
    ("light_smooth",    [0.0, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("metallic",        [0.0, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("roughness",       [0.0, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("fall_off_amount", [0.1, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("fall_off_scale",  [0.5, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("fall_off_offset", [0.01,1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
]

# Runtime-qualified R7B profile.  The parameter ABI is the native EDF6
# snd_BRDF_Map_Common contract observed across HEIGEN/EUROPE.  Values are the
# exact Island4 artist-oracle values used in the R7 A/B discriminator that
# produced the positive R7B runtime result.
R7B_MAP_COMMON_RMO_PARAMETERS = [
    ("diffuse",                 [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 3),
    ("metallic",                [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("normal_amount",           [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("roughness",               [0.800000011920929, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("specular_color",          [0.3597704768180847, 0.3597704768180847, 0.3597704768180847, 0.0, 0.0, 0.0], 2, 3),
    ("specular_diffuse_blend",  [0.699999988079071, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
]

MAP_COMMON_CLIP_RMO_PARAMETERS = [
    ("alpha_clip",              [0.5, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("diffuse",                 [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 3),
    ("metallic",                [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("normal_amount",           [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("roughness",               [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("specular_color",          [0.5, 0.5, 0.5, 0.0, 0.0, 0.0], 2, 3),
    ("specular_diffuse_blend",  [0.5, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
]

MAP_COMMON_LIGHT_RMO_PARAMETERS = [
    ("diffuse",                 [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 3),
    ("light_color",             [5.0, 5.0, 5.0, 0.0, 0.0, 0.0], 2, 3),
    ("metallic",                [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("normal_amount",           [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("roughness",               [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("specular_color",          [0.341, 0.341, 0.341, 0.0, 0.0, 0.0], 2, 3),
    ("specular_diffuse_blend",  [0.5, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
]

MAP_COMMON_ALPHA_RMO_PARAMETERS = [
    ("diffuse",                     [1.0, 1.0, 1.0, 1.0, 0.0, 0.0], 3, 4),
    ("metallic",                    [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("normal_amount",               [0.1, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("roughness",                   [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("specular_color",              [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 3),
    ("specular_diffuse_blend",      [0.5, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("translucent_fall_off_amount", [0.5, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("translucent_fall_off_offset", [0.6, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("translucent_fall_off_scale",  [2.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
]

MAP_OBJECT_GLASS_PARAMETERS = [
    ("diffuse",                     [1.0, 1.0, 1.0, 1.0, 0.0, 0.0], 3, 4),
    ("normal_amount",               [1.0, 1.0, 1.0, 1.0, 0.0, 0.0], 1, 2),
    ("specular_pow",                [200.0, 1.0, 1.0, 1.0, 0.0, 0.0], 0, 1),
    ("specular_color",              [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 3),
    ("light_smooth",                [0.0, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("fall_off_amount",             [0.5, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("fall_off_scale",              [0.7, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("fall_off_offset",             [0.14, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("translucent_fall_off_amount", [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("translucent_fall_off_scale",  [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
    ("translucent_fall_off_offset", [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 0, 1),
]


# Offline native-ABI candidate for mapper-facing `Terrain PBR (3 UV)`.
# Names/types/order, sampler ABI, sampler state, record flags, 76-byte vertex
# stride and declaration layout are directly native-corpus proven.  Defaults are
# the exact modal native values across all 28 retained Build_Basic_NC materials
# (25/28 diffuse=1, 26/28 dirt_adjust=.8, 26/28 roughness=1; every other value
# below is 28/28).  This materially strengthens offline provenance, but does NOT
# substitute for an authored-map EDF6 runtime qualification.
TERRAIN_BUILD_BASIC_NC_PARAMETERS = [
    ("diffuse",                 [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 3),
    ("dirt_adjust",             [0.800000011920929, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("dirt_amount",             [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("dirt_material_adjust",    [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("metallic",                [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("normal_amount",           [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("roughness",               [1.0, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
    ("specular_color",          [1.0, 1.0, 1.0, 0.0, 0.0, 0.0], 2, 3),
    ("specular_diffuse_blend",  [0.5, 0.0, 0.0, 0.0, 0.0, 0.0], 0, 1),
]

MATERIAL_PROFILES = {
    "legacy_noao": {
        "shader": "snd_Map_Object_NoAO",
        "parameters": NOAO_PARAMETERS,
        "slots": ("albedo", "normal", "param_reflect_cm0_spec_hspec"),
        "texture_keys": ("albedo", "normal", "mask"),
        "qualification": "RUNTIME_POSITIVE_LEGACY",
        "uv_sets": 1,
    },
    "edf6_brdf_map_common_rmo": {
        "shader": "snd_BRDF_Map_Common",
        "parameters": R7B_MAP_COMMON_RMO_PARAMETERS,
        "slots": ("albedo", "normal", "param_r_m_xxx_hr"),
        "texture_keys": ("albedo", "normal", "packed"),
        "qualification": "RUNTIME_POSITIVE_STANDARD_PBR_STATIC",
        "uv_sets": 1,
    },
    "edf6_brdf_map_common_clip_rmo": {
        "shader": "snd_BRDF_Map_Common_Clip",
        "parameters": MAP_COMMON_CLIP_RMO_PARAMETERS,
        "slots": ("albedo", "normal", "param_r_m_xxx_hr"),
        "texture_keys": ("albedo", "normal", "packed"),
        "qualification": "NATIVE_CORPUS_ALPHA_CUTOUT_STATIC",
        "uv_sets": 1,
        "priority": 0,
        "layer": 0,
        "flags": 3,
    },
    "edf6_brdf_map_common_light_rmo": {
        "shader": "snd_BRDF_Map_Common_Light",
        "parameters": MAP_COMMON_LIGHT_RMO_PARAMETERS,
        "slots": ("albedo", "normal", "param_r_m_light_hr"),
        "texture_keys": ("albedo", "normal", "packed"),
        "qualification": "NATIVE_CORPUS_EMISSIVE_STATIC",
        "uv_sets": 1,
        "priority": 0,
        "layer": 0,
        "flags": 3,
    },
    "edf6_brdf_map_common_alpha_rmo": {
        "shader": "snd_BRDF_Map_Common_Alpha",
        "parameters": MAP_COMMON_ALPHA_RMO_PARAMETERS,
        "slots": ("albedo", "normal", "param_r_m_xxx_hr"),
        "texture_keys": ("albedo", "normal", "packed"),
        "qualification": "NATIVE_CORPUS_ALPHA_BLEND_STATIC",
        "uv_sets": 1,
        "priority": 0,
        "layer": 2,
        "flags": 3,
    },
    "edf6_map_object_glass": {
        "shader": "snd_Map_Object_Glass",
        "parameters": MAP_OBJECT_GLASS_PARAMETERS,
        "slots": ("albedo", "normal", "param_reflect_XXX_spec_hspec"),
        "texture_keys": ("albedo", "normal", "packed"),
        "qualification": "NATIVE_CORPUS_GLASS_STATIC",
        "uv_sets": 1,
        "priority": 1,
        "layer": 2,
        "flags": 2,
    },
    "edf6_brdf_map_build_basic_nc_3uv_candidate": {
        "shader": "snd_BRDF_Map_Build_Basic_NC",
        "parameters": TERRAIN_BUILD_BASIC_NC_PARAMETERS,
        # Exact native sampler order from HEIGEN/EUROPE corpus.
        "slots": ("param_occlusion", "dirt", "albedo", "normal", "param_r_m_xxx_hr"),
        "texture_keys": ("occlusion", "dirt", "albedo", "normal", "packed"),
        "qualification": "OFFLINE_NATIVE_ABI_CANDIDATE_RUNTIME_PENDING",
        "uv_sets": 3,
    },
}
DEFAULT_MATERIAL_PROFILE = "legacy_noao"


def serialize_profiled_document(doc, material_profiles):
    """Serialize the synthetic document while preserving the qualified legacy path.

    The legacy NoAO profile is emitted directly and therefore remains byte-exact to
    the already runtime-qualified R4C/static lineage.  R7B was runtime-qualified from
    a *material-only v32 rewrite* of that exact legacy MDB: parse the legacy output,
    replace shader/parameter/sampler semantics, then serialize with the maintained
    v32 writer.  Reproducing that same two-stage path is intentional; a direct R7B
    synthesis is semantically equivalent but does not reproduce the runtime-tested
    R7B bytes because v32 serialization adds the canonical Object-name entry.
    """
    profiles=list(material_profiles or [])
    if len(profiles)!=len(doc.materials):
        raise ValueError('material profile count mismatch')
    if all(x==DEFAULT_MATERIAL_PROFILE for x in profiles):
        return convert_model_to_edf6(doc), 'direct_legacy_v32'
    if any(MATERIAL_PROFILES.get(x,{}).get('uv_sets',1)==3 for x in profiles):
        # Candidate-only path. Product adapter blocks this profile until runtime qualification.
        return convert_model_to_edf6(doc, preserve_declaration_layout=True), 'direct_profiled_v32__terrain_3uv_native_layout_candidate'

    # First stage: exact legacy geometry/material carrier.  Keep names, textures,
    # bones, mesh/index/vertex data and material indices identical; only materials
    # that will become non-legacy are temporarily represented by the frozen NoAO ABI.
    base=copy.deepcopy(doc)
    desired=copy.deepcopy(doc.materials)
    for i,profile_name in enumerate(profiles):
        if profile_name==DEFAULT_MATERIAL_PROFILE:
            continue
        if profile_name not in MATERIAL_PROFILES:
            raise ValueError(f'unsupported material profile {profile_name!r}')
        old=base.materials[i]
        tex=tuple(s['texture_index'] for s in old['samplers'])
        base.materials[i]=_make_material(old['index'],old['name_index'],tex,{},DEFAULT_MATERIAL_PROFILE)
        # Preserve record-level fields that are not part of the shader ABI.
        for k in ('priority','layer','flags'):
            base.materials[i][k]=old[k]
    legacy_raw=convert_model_to_edf6(base)

    # Second stage mirrors the exact historical R7B construction: parse the v32
    # legacy file, change only the material ABI, and reserialize.
    parsed=MDBModel(legacy_raw)
    for i,profile_name in enumerate(profiles):
        if profile_name==DEFAULT_MATERIAL_PROFILE:
            continue
        want=desired[i]; got=parsed.materials[i]
        if len(got['samplers'])!=len(want['samplers']):
            raise ValueError(f'material[{i}] sampler-count drift during R7B rewrite')
        got['shader_name']=want['shader_name']
        got['priority']=want.get('priority',0)
        got['layer']=want.get('layer',0)
        got['flags']=want.get('flags',3)
        got['parameters']=copy.deepcopy(want['parameters'])
        for gs,ws in zip(got['samplers'],want['samplers']):
            if gs['texture_index']!=ws['texture_index']:
                raise ValueError(f'material[{i}] texture-index drift during R7B rewrite')
            gs['slot_name']=ws['slot_name']
    return convert_model_to_edf6(parsed), 'legacy_v32_then_material_rewrite_v32'


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _vsub(a,b): return (a[0]-b[0],a[1]-b[1],a[2]-b[2])
def _dot(a,b): return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]
def _cross(a,b): return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def _mul(a,s): return tuple(x*s for x in a)
def _norm(v):
    n=math.sqrt(_dot(v,v))
    if n < 1e-12: raise ValueError("zero-length vector")
    return tuple(x/n for x in v)


def _tangent_space(a,b,c,ua,ub,uc,n):
    e1=_vsub(b,a); e2=_vsub(c,a)
    du1=ub[0]-ua[0]; dv1=ub[1]-ua[1]; du2=uc[0]-ua[0]; dv2=uc[1]-ua[1]
    det=du1*dv2-dv1*du2
    if abs(det)<1e-10:
        t=_norm(e1); t=_norm(tuple(t[i]-n[i]*_dot(n,t) for i in range(3)))
        return t,_norm(_cross(n,t))
    inv=1.0/det
    t=_mul(tuple(e1[i]*dv2-e2[i]*dv1 for i in range(3)),inv)
    bv=_mul(tuple(e2[i]*du1-e1[i]*du2 for i in range(3)),inv)
    t=_norm(tuple(t[i]-n[i]*_dot(n,t) for i in range(3)))
    bn=_norm(_cross(n,t))
    if _dot(bn,bv)<0: bn=_mul(bn,-1)
    return t,bn


def _world_box_uv(p,n,meters=4.0):
    # V grows downwards: the game counts it from the top of the picture.
    x,y,z=p; ax=[abs(q) for q in n]
    if ax[0]>=ax[1] and ax[0]>=ax[2]: return ((-z if n[0]>=0 else z)/meters, -y/meters)
    if ax[1]>=ax[0] and ax[1]>=ax[2]: return (x/meters, (z if n[1]>=0 else -z)/meters)
    return ((x if n[2]>=0 else -x)/meters, -y/meters)


@dataclass(frozen=True)
class Corner:
    v:int; vt:int|None; vn:int|None; vt1:int|None=None; vt2:int|None=None

@dataclass(frozen=True)
class Face:
    corners:tuple[Corner,Corner,Corner]
    material:str
    group:str

@dataclass
class VisualOBJ:
    positions:list[tuple[float,float,float]]
    uvs:list[tuple[float,float]]
    normals:list[tuple[float,float,float]]
    faces:list[Face]
    materials:list[str]
    groups:list[str]
    source_sha256:str
    extra_uvs:list[list[tuple[float,float]]]|None=None


def _resolve_index(idx:int,n:int)->int:
    if idx>0: q=idx-1
    elif idx<0: q=n+idx
    else: raise ValueError("OBJ index 0 is invalid")
    if not 0<=q<n: raise ValueError(f"OBJ index {idx} out of range {n}")
    return q


def load_visual_obj(path:Path)->VisualOBJ:
    raw=path.read_bytes(); text=raw.decode('utf-8-sig')
    pos=[]; uvs=[]; normals=[]; faces=[]; materials=[]; groups=[]
    mat='__default__'; group='default'; objname='default'
    materials.append(mat); groups.append(f'{objname}/{group}')
    for ln,line in enumerate(text.splitlines(),1):
        s=line.strip()
        if not s or s.startswith('#'): continue
        parts=s.split(); tag=parts[0]
        if tag=='v':
            if len(parts)<4: raise ValueError(f'{path}:{ln}: malformed v')
            pos.append(tuple(map(float,parts[1:4])))
        elif tag=='vt':
            if len(parts)<3: raise ValueError(f'{path}:{ln}: malformed vt')
            uvs.append(tuple(map(float,parts[1:3])))
        elif tag=='vn':
            if len(parts)<4: raise ValueError(f'{path}:{ln}: malformed vn')
            normals.append(tuple(map(float,parts[1:4])))
        elif tag=='usemtl':
            mat=' '.join(parts[1:]).strip() or '__default__'
            if mat not in materials: materials.append(mat)
        elif tag=='o':
            objname=' '.join(parts[1:]).strip() or 'default'
            key=f'{objname}/{group}'
            if key not in groups: groups.append(key)
        elif tag=='g':
            group=' '.join(parts[1:]).strip() or 'default'
            key=f'{objname}/{group}'
            if key not in groups: groups.append(key)
        elif tag in ('s','mtllib'):
            # Smoothing is represented by explicit vn when supplied.  MTL
            # parsing is intentionally separate from geometry admission in v1.
            continue
        elif tag=='f':
            if len(parts)!=4: raise ValueError(f'{path}:{ln}: v1 requires triangulated OBJ; got {len(parts)-1}-gon')
            cs=[]
            for tok in parts[1:]:
                q=tok.split('/')
                vi=_resolve_index(int(q[0]),len(pos))
                ti=_resolve_index(int(q[1]),len(uvs)) if len(q)>1 and q[1] else None
                ni=_resolve_index(int(q[2]),len(normals)) if len(q)>2 and q[2] else None
                cs.append(Corner(vi,ti,ni))
            if len({x.v for x in cs})<3: raise ValueError(f'{path}:{ln}: degenerate face')
            key=f'{objname}/{group}'
            if key not in groups: groups.append(key)
            faces.append(Face(tuple(cs),mat,key))
        else:
            raise ValueError(f'{path}:{ln}: unsupported OBJ record {tag!r}')
    if not pos or not faces: raise ValueError('OBJ has no geometry')
    return VisualOBJ(pos,uvs,normals,faces,materials,groups,sha(raw))


def _slug(s:str)->str:
    q=re.sub(r'[^A-Za-z0-9_]+','_',s.strip()).strip('_').lower()
    return q or 'default'


def material_specs(obj:VisualOBJ,stem:str,config:dict|None):
    cfg=config or {}; matscfg=cfg.get('materials',cfg)
    if not isinstance(matscfg,dict): raise ValueError('material config must be an object')
    out=[]
    fallback_suffix={'albedo':'-df.dds','normal':'-nm.dds','packed':'-rmo.dds','mask':'-msk.dds','occlusion':'-occ.dds','dirt':'-dirt.dds'}
    for name in obj.materials:
        spec=copy.deepcopy(matscfg.get(name,{})) if isinstance(matscfg.get(name,{}),dict) else {}
        profile_name=str(spec.get('profile',DEFAULT_MATERIAL_PROFILE))
        if profile_name not in MATERIAL_PROFILES:
            raise ValueError(f'unsupported material profile {profile_name!r}')
        profile=MATERIAL_PROFILES[profile_name]
        base=f'{stem}_{_slug(name)}'; tx=spec.get('textures',{}) or {}
        resources=[]
        for key in profile['texture_keys']:
            # Preserve compatibility synonyms for historical third-slot configs.
            value=tx.get(key)
            if value is None and key=='packed': value=tx.get('mask')
            if value is None and key=='mask': value=tx.get('packed')
            if value is None: value=f'{base}{fallback_suffix[key]}'
            value=str(value)
            if '/' in value or '\\' in value or not value.lower().endswith('.dds'):
                raise ValueError(f'invalid texture resource {value!r}')
            resources.append(value)
        out.append({'name':name,'profile':profile_name,'textures':tuple(resources),'params':spec.get('parameters',{}) or {}})
    return out

def _make_bones(bounds):
    mins,maxs=bounds
    center=[(mins[i]+maxs[i])/2 for i in range(3)]
    half=[(maxs[i]-mins[i])/2 for i in range(3)]
    bones=[bytearray.fromhex(x) for x in _BONE_HEX]
    if any(len(x)!=192 for x in bones): raise AssertionError('static bone template size drift')
    struct.pack_into('<4f',bones[2],0xA0,*half,1.0)
    struct.pack_into('<4f',bones[2],0xB0,*center,1.0)
    return [bytes(x) for x in bones]


def _make_material(index:int,name_index:int,textures:tuple[int,...],params_override:dict,profile_name:str=DEFAULT_MATERIAL_PROFILE):
    if profile_name not in MATERIAL_PROFILES:
        raise ValueError(f'unsupported material profile {profile_name!r}')
    profile=MATERIAL_PROFILES[profile_name]
    template=profile['parameters']
    params=[]
    valid={x[0] for x in template}
    bad=set(params_override)-valid
    if bad: raise ValueError(f'unsupported {profile_name} material parameters: {sorted(bad)}')
    for name,vals,typ,comp in template:
        v=list(vals)
        if name in params_override:
            ov=params_override[name]
            if isinstance(ov,(int,float)): v[0]=float(ov)
            elif isinstance(ov,(list,tuple)):
                if not 1<=len(ov)<=6: raise ValueError(f'{name}: expected 1..6 floats')
                for i,x in enumerate(ov): v[i]=float(x)
            else: raise ValueError(f'{name}: invalid parameter override')
        if not all(math.isfinite(float(x)) for x in v): raise ValueError(f'{name}: nonfinite parameter')
        params.append({'values':v,'name':name,'type':typ,'comp_count':comp})
    samplers=[]
    for ti,slot in zip(textures,profile['slots']):
        samplers.append({'texture_index':ti,'slot_name':slot,'sampler_flags':0,'filter':0,'address_u':0,'address_v':0,'address_w':0,'max_aniso':0,'min_lod':0.0,'max_lod':0.0,'lod_bias':0.0})
    return {'index':index,'priority':int(profile.get('priority',0)),'layer':int(profile.get('layer',0)),'name_index':name_index,'shader_name':profile['shader'],'flags':int(profile.get('flags',3)),'parameters':params,'samplers':samplers}


def _face_uv_mode(obj:VisualOBJ,faces:list[Face],requested:str):
    total=len(faces)*3; present=sum(c.vt is not None for f in faces for c in f.corners)
    req=requested.lower()
    if req=='auto':
        if present==total: return 'preserve_obj'
        if present==0: return 'world_box'
        raise ValueError(f'partial UV coverage {present}/{total}; use complete UVs or none')
    if req=='preserve_obj':
        if present!=total: raise ValueError(f'preserve_obj requires complete UVs; {present}/{total}')
        return req
    if req=='world_box': return req
    raise ValueError(f'unsupported uv mode {requested!r}')


def _mesh_profile(obj:VisualOBJ, material_index:int):
    profiles=getattr(obj,'_material_profiles_by_index',None) or {}
    return str(profiles.get(material_index,DEFAULT_MATERIAL_PROFILE))

def _layout_for_profile(profile_name:str):
    p=MATERIAL_PROFILES[profile_name]
    if int(p.get('uv_sets',1))==3: return TERRAIN_3UV_DECLARATIONS,76
    return CANONICAL_DECLARATIONS,60

def _build_mesh(obj:VisualOBJ,faces:list[Face],material_index:int,mesh_index:int,uv_mode:str,meters:float):
    if len(faces)>MAX_TRIANGLES_PER_MESH: raise AssertionError('mesh chunk too large')
    profile_name=_mesh_profile(obj,material_index); profile=MATERIAL_PROFILES[profile_name]
    decls,stride=_layout_for_profile(profile_name); need_uvs=int(profile.get('uv_sets',1))
    extra=obj.extra_uvs or []
    if need_uvs==3:
        if uv_mode!='preserve_obj': raise ValueError('Terrain PBR (3 UV) requires preserved authored UV sets')
        if len(extra)<2: raise ValueError('Terrain PBR (3 UV) requires UV0 + UV1 + UV2')
    vdata=bytearray(); indices=[]
    for face in faces:
        ids=[c.v for c in face.corners]; a,b,c=[obj.positions[i] for i in ids]
        gn=_norm(_cross(_vsub(b,a),_vsub(c,a)))
        if uv_mode=='preserve_obj': uv0=[obj.uvs[q.vt] for q in face.corners]
        else: uv0=[_world_box_uv(obj.positions[q.v],gn,meters) for q in face.corners]
        tangent,base_bn=_tangent_space(a,b,c,*uv0,gn)
        for ci,(corner,u0) in enumerate(zip(face.corners,uv0)):
            n=gn if corner.vn is None else _norm(obj.normals[corner.vn])
            tt=_norm(tuple(tangent[i]-n[i]*_dot(n,tangent) for i in range(3))); bn=_norm(_cross(n,tt))
            if _dot(bn,base_bn)<0: bn=_mul(bn,-1)
            uvsets=[u0]
            if need_uvs==3:
                if corner.vt1 is None or corner.vt2 is None: raise ValueError('Terrain PBR (3 UV) has incomplete UV1/UV2 corner coverage')
                uvsets.extend((extra[0][corner.vt1],extra[1][corner.vt2]))
            lanes={'POSITION':(*obj.positions[corner.v],1.0),'NORMAL':(*n,1.0),'BINORMAL':(*bn,1.0),'TANGENT':(*tt,1.0),'BLENDWEIGHT':(1.0,0.0,0.0,0.0),'BLENDINDICES':(2,0,0,0)}
            row=bytearray(stride)
            for d in decls:
                val=uvsets[d['stream']] if d['semantic_name']=='TEXCOORD' else lanes[d['semantic_name']]
                row[d['byte_offset']:d['byte_offset']+d['width']]=encode_lane(d['format'],val)
            vdata+=row; indices.append(len(indices))
    if len(indices)>MAX_MESH_VERTICES: raise AssertionError('uint16 index limit exceeded')
    idata=struct.pack('<'+'H'*len(indices),*indices)
    return {'topology':0,'skinned':1,'bones_per_vertex':1,'material_index':material_index,'stride':stride,'vertex_count':len(indices),'mesh_index':mesh_index,'index_count':len(indices),'declarations':copy.deepcopy(decls),'vertex_data':bytes(vdata),'index_data':idata}

def build_document(obj:VisualOBJ,stem:str,config:dict|None=None):
    if not re.fullmatch(r'[A-Za-z0-9_]+',stem): raise ValueError('stem must contain only ASCII letters, digits, underscore')
    cfg=config or {}; uv_cfg=cfg.get('uv',{}) or {}; requested=str(uv_cfg.get('mode','auto')); meters=float(uv_cfg.get('meters_per_tile',4.0))
    if not math.isfinite(meters) or meters<=0: raise ValueError('meters_per_tile must be finite >0')
    specs=material_specs(obj,stem,cfg)
    mat_index={x['name']:i for i,x in enumerate(specs)}
    # Empty default material is dropped if no face actually used it.
    used=[]
    for f in obj.faces:
        if f.material not in used: used.append(f.material)
    specs=[x for x in specs if x['name'] in used]
    mat_index={x['name']:i for i,x in enumerate(specs)}
    obj._material_profiles_by_index={i:x['profile'] for i,x in enumerate(specs)}

    names=[{'rel':0,'string':'mdl'},{'rel':0,'string':stem},{'rel':0,'string':'polymsh'}]
    mat_name_indices={}
    for x in specs:
        mat_name_indices[x['name']]=len(names); names.append({'rel':0,'string':x['name']})

    textures=[]; tex_by_file={}
    material_tex_indices=[]
    for x in specs:
        row=[]
        for res in x['textures']:
            if res not in tex_by_file:
                idx=len(textures); tex_by_file[res]=idx
                textures.append({'index':idx,'name':res.replace('.','_'),'filename':res,'reserved':0})
            row.append(tex_by_file[res])
        material_tex_indices.append(tuple(row))
    materials=[_make_material(i,mat_name_indices[x['name']],material_tex_indices[i],x['params'],x['profile']) for i,x in enumerate(specs)]

    # Mesh partition key = OBJ object/group + material.  Preserve first encounter.
    buckets=[]; bykey={}
    for f in obj.faces:
        key=(f.group,f.material)
        if key not in bykey:
            bykey[key]=[]; buckets.append((key,bykey[key]))
        bykey[key].append(f)
    meshes=[]; mesh_sources=[]
    for (group,mat),faces in buckets:
        mode=_face_uv_mode(obj,faces,requested)
        for start in range(0,len(faces),MAX_TRIANGLES_PER_MESH):
            chunk=faces[start:start+MAX_TRIANGLES_PER_MESH]
            meshes.append(_build_mesh(obj,chunk,mat_index[mat],len(meshes),mode,meters))
            mesh_sources.append({'group':group,'material':mat,'triangles':len(chunk),'uv_mode':mode})

    mins=[min(p[k] for p in obj.positions) for k in range(3)]; maxs=[max(p[k] for p in obj.positions) for k in range(3)]
    doc=SimpleNamespace(
        name_entries=names,
        bones=_make_bones((mins,maxs)), bone_count=3,
        textures=textures, texture_count=len(textures),
        materials=materials, material_count=len(materials),
        objects=[{'index':0,'name_ref':2,'meshes':meshes}], object_count=1,
    )
    return doc, {'bounds':{'min':mins,'max':maxs},'materials':[x['name'] for x in specs],'material_profiles':[x['profile'] for x in specs],'mesh_sources':mesh_sources,'texture_resources':[x['filename'] for x in textures]}


def _ptr_target(base:int,rel:int,size:int):
    if rel==0: return None
    t=base+rel
    if not 0<=t<size: raise ValueError(f'rel32 OOB base={base:#x} rel={rel:#x} target={t:#x} size={size:#x}')
    return t


def audit_mdb(raw:bytes,expected=None):
    m=MDBModel(raw); errors=[]
    def ck(cond,msg):
        if not cond: errors.append(msg)
    ck(m.version==0x20,'version != 0x20')
    ck(m.object_count==1,'static v1 expects one EDF object')
    ck(m.bone_count==3,'static v1 expects 3-bone profile')
    ck(all('sikiita' not in x['string'].lower() for x in m.name_entries),'donor Sikiita name leaked')
    ck(all('sikiita' not in x['filename'].lower() for x in m.textures),'donor Sikiita texture leaked')
    for i,t in enumerate(m.textures): ck(t['index']==i,f'texture[{i}] index mismatch')
    expected_profiles=(expected or {}).get('material_profiles') if expected else None
    for i,mat in enumerate(m.materials):
        ck(mat['index']==i,f'material[{i}] index mismatch')
        profile_name=(expected_profiles[i] if expected_profiles and i < len(expected_profiles) else DEFAULT_MATERIAL_PROFILE)
        profile=MATERIAL_PROFILES.get(profile_name)
        if profile is None:
            errors.append(f'material[{i}] unknown expected profile {profile_name!r}')
        else:
            ck(mat['shader_name']==profile['shader'],f'material[{i}] shader {mat["shader_name"]!r} != {profile["shader"]!r}')
            got_params=[(p['name'],p['type'],p['comp_count']) for p in mat['parameters']]
            exp_params=[(name,typ,comp) for name,vals,typ,comp in profile['parameters']]
            ck(got_params==exp_params,f'material[{i}] parameter ABI mismatch: {got_params!r}')
            got_slots=[s['slot_name'] for s in mat['samplers']]
            ck(got_slots==list(profile['slots']),f'material[{i}] sampler ABI mismatch: {got_slots!r}')
        ck(0<=mat['name_index']<m.name_count,f'material[{i}] name index OOB')
        if profile is not None: ck(len(mat['samplers'])==len(profile['slots']),f'material[{i}] sampler count != expected {len(profile["slots"])}')
        for samp in mat['samplers']: ck(0<=samp['texture_index']<m.texture_count,f'material[{i}] texture index OOB')
    mesh_count=0
    for oi,o in enumerate(m.objects):
        ck(0<=o['name_ref']<m.bone_count,f'object[{oi}] bone link OOB')
        for mi,x in enumerate(o['meshes']):
            mesh_count+=1
            ck(x['topology']==0,f'mesh[{mi}] topology != triangle list')
            ck(0<=x['material_index']<m.material_count,f'mesh[{mi}] material OOB')
            mesh_profile=(expected_profiles[x['material_index']] if expected_profiles and x['material_index'] < len(expected_profiles) else DEFAULT_MATERIAL_PROFILE)
            exp_decl_obj,exp_stride=_layout_for_profile(mesh_profile)
            ck(x['stride']==exp_stride,f'mesh[{mi}] stride {x["stride"]} != expected {exp_stride}')
            ck(x['vertex_count']<=MAX_MESH_VERTICES,f'mesh[{mi}] > uint16 vertex limit')
            ck(x['index_count']%3==0,f'mesh[{mi}] index count not /3')
            ck(len(x['index_data'])==x['index_count']*2,f'mesh[{mi}] index byte count mismatch')
            inds=struct.unpack('<'+'H'*x['index_count'],x['index_data']) if x['index_count'] else ()
            ck(not inds or max(inds)<x['vertex_count'],f'mesh[{mi}] index OOB')
            got=[(d['semantic_name'],d['format'],d['byte_offset'],d['stream']) for d in x['declarations']]
            expected_decls=[(d['semantic_name'],d['format'],d['byte_offset'],d['stream']) for d in exp_decl_obj]
            ck(got==expected_decls,f'mesh[{mi}] declaration mismatch')
    # Raw mesh vertex pointers must each be 16-byte aligned, as in native EDF6 multi-mesh corpus.
    for oi,o in enumerate(m.objects):
        oo=m.object_offset+oi*16; mesh_base=oo+struct.unpack_from('<I',raw,oo+12)[0]
        for mi in range(len(o['meshes'])):
            mo=mesh_base+mi*40; vrel=struct.unpack_from('<I',raw,mo+28)[0]
            ck((mo+vrel)%16==0,f'mesh[{mi}] vertex buffer not 16-byte aligned')
    if expected:
        ck(mesh_count==expected.get('mesh_count',mesh_count),f'mesh count {mesh_count} != expected')
        ck(m.material_count==expected.get('material_count',m.material_count),'material count mismatch')
    return {'status':'PASS' if not errors else 'FAIL','errors':errors,'version':m.version,'names':m.name_count,'bones':m.bone_count,'objects':m.object_count,'meshes':mesh_count,'materials':m.material_count,'textures':m.texture_count,'bytes':len(raw),'sha256':sha(raw),'mesh_summary':[{'material_index':x['material_index'],'vertex_count':x['vertex_count'],'index_count':x['index_count'],'stride':x['stride']} for o in m.objects for x in o['meshes']]}


def compile_static_obj(obj_path:Path,stem:str,out_path:Path,config:dict|None=None,compression:str='exact'):
    obj=load_visual_obj(obj_path); doc,meta=build_document(obj,stem,config)
    raw,serialization=serialize_profiled_document(doc,meta['material_profiles'])
    meta['profile_serialization']=serialization
    audit=audit_mdb(raw,{'mesh_count':len(doc.objects[0]['meshes']),'material_count':len(doc.materials),'material_profiles':meta['material_profiles']})
    if audit['status']!='PASS': raise ValueError('MDB self-audit failed: '+repr(audit['errors']))
    compression=str(compression).lower()
    if compression not in ('exact','fast','none'): raise ValueError('compression must be exact, fast, or none')
    blob=None
    if compression!='none':
        blob=(cmpl.compress_exact(raw) if compression=='exact' else cmpl.compress_fast(raw))
        if cmpl.decompress(blob)!=raw: raise AssertionError('CMPL roundtrip mismatch')
    out_path.parent.mkdir(parents=True,exist_ok=True); out_path.write_bytes(raw)
    if blob is not None: out_path.with_suffix(out_path.suffix+'.cmpl').write_bytes(blob)
    rep={'status':'PASS','schema':'EDF6_GENERIC_STATIC_MDB_V1','source_obj':str(obj_path),'source_obj_sha256':obj.source_sha256,'stem':stem,'visual_contract':{'triangulated':True,'visual_closed_manifold_required':False,'edf_objects':1,'multi_mesh':True,'multi_material':True,'shader_profiles':meta['material_profiles'],'index_type':'uint16','large_mesh_policy':'split_at_triangle_boundary','vertex_buffer_alignment':16},'meta':meta,'audit':audit,'cmpl':({'mode':compression,'bytes':len(blob),'sha256':sha(blob),'roundtrip':True} if blob is not None else {'mode':'none'})}
    out_path.with_suffix('.audit.json').write_text(json.dumps(rep,indent=2)+'\n',encoding='utf-8')
    return rep


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('obj',type=Path); ap.add_argument('out_mdb',type=Path); ap.add_argument('--stem',required=True); ap.add_argument('--config',type=Path)
    ap.add_argument('--compression',choices=('exact','fast','none'),default='exact')
    a=ap.parse_args(); cfg=json.loads(a.config.read_text(encoding='utf-8')) if a.config else None
    print(json.dumps(compile_static_obj(a.obj,a.stem,a.out_mdb,cfg,a.compression),indent=2))

if __name__=='__main__': main()
