"""Source-only EDF5 rigid-body -> EDF6 hknp scene/system serialization.

All constants in this module are expressed as reflected target fields or
algorithmic pool state. No native map payload/template bytes are embedded.
"""
from __future__ import annotations
from dataclasses import dataclass
import math, struct
from typing import Sequence

MATERIAL_POOL_CAPACITY = 64
MOTION_POOL_CAPACITY = 16
INVALID_MOTION_PROPERTIES_ID = 0xFFFF
INVALID_BODY_ID = 0x00FFFFFF
INVALID_MOTION_ID = 0x7FFFFFFF

# Exact schema identities for duplicate generic display names.
REFPTR_SYSTEM_TYPE_ID = 15
POOL_ELEMENT_MATERIAL_TYPE_ID = 105
POOL_ELEMENT_MOTION_TYPE_ID = 108


def f32(x: float) -> float:
    return struct.unpack('<f', struct.pack('<f', float(x)))[0]


def bfloat16_round(x: float) -> int:
    """Round float32 to target hkHalf16/bfloat-like representation, ties-even."""
    bits = struct.unpack('<I', struct.pack('<f', float(x)))[0]
    upper, lower = bits >> 16, bits & 0xFFFF
    if lower > 0x8000 or (lower == 0x8000 and (upper & 1)):
        upper = (upper + 1) & 0xFFFF
    return upper


def _pack_max_finite_f32(out: bytearray, off: int) -> None:
    struct.pack_into('<I', out, off, 0x7F7FFFEE)


def _material_common(out: bytearray, *, friction: float, restitution: float,
                     flags: int, is_exclusive: int = 0, trigger_type: int = 0,
                     trigger_tolerance: int = 0, name_item: int = 0) -> None:
    struct.pack_into('<I', out, 0, int(name_item))
    struct.pack_into('<I', out, 4, 0)  # surfaceVelocity
    struct.pack_into('<B', out, 8, int(is_exclusive) & 0xFF)
    struct.pack_into('<I', out, 12, int(flags) & 0xFFFFFFFF)
    struct.pack_into('<B', out, 16, int(trigger_type) & 0xFF)
    struct.pack_into('<B', out, 17, int(trigger_tolerance) & 0xFF)
    struct.pack_into('<H', out, 18, bfloat16_round(friction))
    struct.pack_into('<H', out, 20, bfloat16_round(friction))
    struct.pack_into('<H', out, 22, bfloat16_round(restitution))
    struct.pack_into('<BB', out, 24, 1, 2)  # target combine policies
    struct.pack_into('<f', out, 28, 0.05)   # weldingTolerance
    _pack_max_finite_f32(out, 32)           # maxContactImpulse
    struct.pack_into('<f', out, 36, 1.0)    # fractionOfClippedImpulseToApply
    struct.pack_into('<B', out, 40, 0)      # massChangerCategory
    struct.pack_into('<H', out, 42, bfloat16_round(1.0))
    struct.pack_into('<H', out, 44, bfloat16_round(0.0))
    struct.pack_into('<H', out, 46, bfloat16_round(0.0))
    struct.pack_into('<B', out, 48, 0)
    struct.pack_into('<H', out, 50, bfloat16_round(5.0))
    struct.pack_into('<Q', out, 52, 0)


def build_system_material(friction: float, restitution: float, response_type: int = 1,
                          *, name_item: int = 0) -> bytes:
    if int(response_type) != 1:
        raise ValueError(f'unresolved EDF5 material responseType={response_type}')
    out = bytearray(60)
    # Paired E5->E6 rule: ordinary nonzero materials carry target collision flag 0x00100000.
    flags = 0x00100000 if (float(friction) != 0.0 or float(restitution) != 0.0) else 0
    _material_common(out, friction=float(friction), restitution=float(restitution),
                     flags=flags, is_exclusive=0, name_item=name_item)
    return bytes(out)


def build_preset_materials(serializer) -> list[bytes]:
    specs = [
        ('', 0, 0, 0),
        ('[Preset] Trigger (broad phase)', 1, 0x00200000, 0xFF),
        ('[Preset] Trigger (narrow phase)', 2, 0x00200000, 0),
        ('[Preset] Trigger (contact solver)', 3, 0x00200000, 0),
    ]
    out=[]
    for name, trig, flags, tol in specs:
        rec=bytearray(60)
        ni=serializer.str_item(name) if name else 0
        _material_common(rec, friction=0.5, restitution=0.0, flags=flags,
                         is_exclusive=1, trigger_type=trig, trigger_tolerance=tol,
                         name_item=ni)
        out.append(bytes(rec))
    return out


def _deactivation_bytes() -> bytes:
    out=bytearray(24)
    struct.pack_into('<II f', out, 0, 0x3B23D70B, 0x3B23D70B, 1.0)
    struct.pack_into('<hhBBBBB', out, 12, 26623, -26213, 4, 0x73, 0x75, 0x06, 0x73)
    return bytes(out)


def _full_cast_bytes() -> bytes:
    out=bytearray(40)
    struct.pack_into('<9fI', out, 0, -0.5, -0.125, -0.25, -0.0875,
                     0.01, 0.025, 0.000025, 0.05, 0.05, 5)
    return bytes(out)


def build_motion_preset_default() -> bytes:
    out=bytearray(104)
    struct.pack_into('<4f', out, 8, 1.0, 1.0, 200.0, 100.0)
    # damping/stabilization fields 24..39 are zero
    out[40:64]=_deactivation_bytes(); out[64:104]=_full_cast_bytes()
    return bytes(out)


def build_motion_profile(source_linear_damping: float) -> bytes:
    """Build the dynamic exporter profile selected by EDF5 damping.

    Paired HEIGEN/EUROPE use 202.8125 speed caps, target angularDamping equal to
    the serialized EDF5 linear-damping value, and fixed stabilization settings.
    """
    out=bytearray(104)
    struct.pack_into('<4f', out, 8, 1.0, 1.0, 202.8125, 202.8125)
    struct.pack_into('<4f', out, 24, 0.0, f32(source_linear_damping), 0.17, 0.49)
    out[40:64]=_deactivation_bytes(); out[64:104]=_full_cast_bytes()
    return bytes(out)


QUALITY_SPECS = (
 (0,0xfffff7ff,0x0,0.1,1,1),(10,0xfffeffbf,0x25c08,0.2,1,1),(10,0xfffeffbf,0x25e08,0.2,1,1),
 (30,0xffffffff,0x20c08,0.1,1,1),(40,0xffffffff,0x20c80,0.1,1,1),(50,0xfffffbff,0x20902,0.1,1,1),
 (60,0xffffffff,0x20e08,0.1,1,1),(50,0xfffffbff,0x20982,0.1,1,1),(80,0xffffffff,0x10440,0.01,3,3),
 (90,0xfffffbff,0x180,0.1,4,4),(100,0xfffffbff,0x80,0.1,4,4),(110,0xfffffbff,0x10180,0.1,3,3),
 (110,0xfffffbff,0x10182,0.1,3,3),(130,0xffffffff,0x2100,0.1,5,5),
 (140,0xffffffff,0,0.1,1,1),(150,0xffffffff,0,0.1,1,1),(160,0xffffffff,0,0.1,1,1),
 (170,0xffffffff,0,0.1,1,1),(180,0xffffffff,0,0.1,1,1),(190,0xffffffff,0,0.1,1,1),
 (200,0xffffffff,0,0.1,1,1),(210,0xffffffff,0,0.1,1,1),(220,0xffffffff,0,0.1,1,1),
 (230,0xffffffff,0,0.1,1,1),(240,0xffffffff,0,0.1,1,1),(250,0xffffffff,0,0.1,1,1),
 (260,0xffffffff,0,0.1,1,1),(270,0xffffffff,0,0.1,1,1),(280,0xffffffff,0,0.1,1,1),
 (290,0xffffffff,0,0.1,1,1),(300,0xffffffff,0,0.1,1,1),(310,0xffffffff,0,0.1,1,1),
)

def build_quality_library_raw() -> bytes:
    out=bytearray(32*24)
    for i,(pri,sup,req,thr,mr,mw) in enumerate(QUALITY_SPECS):
        struct.pack_into('<III f II', out, i*24, pri,sup,req,float(thr),mr,mw)
    return bytes(out)


def _pool_head(allocated: int, capacity: int) -> int:
    # Native hknpThreadSafeObjectPool uses the preceding serial modulo 256.
    # The empty-pool state is therefore serial=0xFF,index=0 (not serial=0).
    serial=(int(allocated)-1)&0xFF
    index=int(allocated) if int(allocated) < int(capacity) else 0xFFFFFF
    return (serial<<24)|(index&0xFFFFFF)


def _material_free_record(next_index: int) -> bytes:
    out=bytearray(60)
    _material_common(out, friction=0.5, restitution=0.0, flags=0, is_exclusive=0)
    struct.pack_into('<I', out, 8, int(next_index)&0xFFFFFFFF)
    struct.pack_into('<f', out, 32, -1.0)
    return bytes(out)


def build_material_pool(serializer, system_materials: Sequence[bytes]):
    presets=build_preset_materials(serializer)
    live=list(presets)
    remap=[]
    for rec in system_materials:
        try: idx=live.index(bytes(rec))
        except ValueError:
            idx=len(live); live.append(bytes(rec))
        remap.append(idx)
    if len(live)>MATERIAL_POOL_CAPACITY:
        raise ValueError('material library capacity exceeded')
    raw=bytearray(MATERIAL_POOL_CAPACITY*60)
    for i,rec in enumerate(live):raw[i*60:(i+1)*60]=rec
    for i in range(len(live),MATERIAL_POOL_CAPACITY):
        nxt=i+1 if i+1<MATERIAL_POOL_CAPACITY else 0xFFFFFFFF
        raw[i*60:(i+1)*60]=_material_free_record(nxt)
    item=serializer.allocate_array('__material_pool_element__',MATERIAL_POOL_CAPACITY,raw,alignment=16)
    lib=bytearray(16); struct.pack_into('<4I',lib,0,item,_pool_head(len(live),MATERIAL_POOL_CAPACITY),len(live),len(live)-1)
    lib_item=serializer.allocate_object('hknpMaterialLibrary',lib)
    return lib_item,item,tuple(remap),len(live)


def _motion_free_record(next_index: int) -> bytes:
    # Native CAVE/HEIGEN/EUROPE all retain the normal default motion-properties
    # payload in free pool elements.  The pool overlays the first dword with the
    # next free index and marks the deactivation-pass byte invalid (0xFF).
    out=bytearray(build_motion_preset_default())
    struct.pack_into('<I',out,0,int(next_index)&0xFFFFFFFF)
    out[56]=0xFF
    return bytes(out)


def build_motion_pool(serializer, dynamic_dampings: Sequence[float]):
    vals=[]
    for x in dynamic_dampings:
        x=f32(x)
        if x not in vals:vals.append(x)
    live=[build_motion_preset_default()]+[build_motion_profile(x) for x in vals]
    if len(live)>MOTION_POOL_CAPACITY:raise ValueError('motion library capacity exceeded')
    raw=bytearray(MOTION_POOL_CAPACITY*104)
    for i,rec in enumerate(live):raw[i*104:(i+1)*104]=rec
    for i in range(len(live),MOTION_POOL_CAPACITY):
        nxt=i+1 if i+1<MOTION_POOL_CAPACITY else 0xFFFFFFFF
        raw[i*104:(i+1)*104]=_motion_free_record(nxt)
    item=serializer.allocate_array('__motion_pool_element__',MOTION_POOL_CAPACITY,raw,alignment=16)
    lib=bytearray(16);struct.pack_into('<4I',lib,0,item,_pool_head(len(live),MOTION_POOL_CAPACITY),len(live),len(live)-1)
    lib_item=serializer.allocate_object('hknpMotionPropertiesLibrary',lib)
    ids={x:i+1 for i,x in enumerate(vals)}
    return lib_item,item,tuple(live),ids


def build_world_cinfo(serializer, material_lib_item:int, motion_lib_item:int, quality_lib_item:int) -> int:
    out=bytearray(208)
    struct.pack_into('<4i',out,0,60000,4096,512,16)
    out[16]=0; struct.pack_into('<i',out,20,64)
    struct.pack_into('<III',out,24,material_lib_item,motion_lib_item,quality_lib_item)
    out[36]=1; struct.pack_into('<i',out,40,16)
    struct.pack_into('<4f',out,48,0.0,-9.81,0.0,0.0)
    struct.pack_into('<f',out,64,0.0); out[68:71]=bytes((1,1,1))
    # Native game-global safe region uses +/-0x5f7ffff0 / -0x5f7ffff0 as float.
    neg=struct.unpack('<f',struct.pack('<I',0xDF7FFFF0))[0]
    pos=struct.unpack('<f',struct.pack('<I',0x5F7FFFF0))[0]
    struct.pack_into('<4f',out,80,neg,neg,neg,neg);struct.pack_into('<4f',out,96,pos,pos,pos,pos)
    # broadPhaseConfig/collisionFilter/shapeTagCodec stay null
    struct.pack_into('<3f',out,124,0.05,0.005,0.02)
    out[136]=0;out[137]=0;struct.pack_into('<f',out,140,0.7)
    out[144]=0;out[145]=1;struct.pack_into('<i',out,148,16384)
    struct.pack_into('<2f2i',out,152,0.6,1.0,4,1)
    out[168:171]=bytes((1,1,0));struct.pack_into('<f',out,172,1.0)
    struct.pack_into('<I',out,176,0);out[180]=0;struct.pack_into('<f',out,184,1.0/30.0)
    struct.pack_into('<2i',out,188,1,8)
    return serializer.allocate_object('hknpRefWorldCinfo',out)


def _matrix_to_quaternion(m) -> tuple[float,float,float,float]:
    r00,r01,r02=float(m[0]),float(m[1]),float(m[2]);r10,r11,r12=float(m[4]),float(m[5]),float(m[6]);r20,r21,r22=float(m[8]),float(m[9]),float(m[10])
    tr=r00+r11+r22
    if tr>0:
        s=math.sqrt(tr+1.0)*2.0; q=((r21-r12)/s,(r02-r20)/s,(r10-r01)/s,0.25*s)
    elif r00>r11 and r00>r22:
        s=math.sqrt(1+r00-r11-r22)*2;q=(0.25*s,(r01+r10)/s,(r02+r20)/s,(r21-r12)/s)
    elif r11>r22:
        s=math.sqrt(1+r11-r00-r22)*2;q=((r01+r10)/s,0.25*s,(r12+r21)/s,(r02-r20)/s)
    else:
        s=math.sqrt(1+r22-r00-r11)*2;q=((r02+r20)/s,(r12+r21)/s,0.25*s,(r10-r01)/s)
    l=math.sqrt(sum(x*x for x in q)) or 1.0
    q=tuple(f32(x/l) for x in q)
    if q[3]<0:q=tuple(-x for x in q)
    return q


def source_body_pose(body:dict):
    motion=body.get('motion') or {};ms=motion.get('motionState') or {};m=ms.get('transform')
    if not isinstance(m,(list,tuple)) or len(m)!=16:raise ValueError('source body missing 4x4 motionState transform')
    return (f32(m[12]),f32(m[13]),f32(m[14]),0.0),_matrix_to_quaternion(m)


def build_ref_mass_distribution(serializer, body:dict, shape_f100) -> int:
    motion=body.get('motion') or {}; iam=motion.get('inertiaAndMassInv')
    if not isinstance(iam,(list,tuple)) or len(iam)<4 or float(iam[3])<=0:raise ValueError('dynamic body missing inverse mass/inertia')
    mass=f32(1.0/float(iam[3]))
    inertia=tuple(f32((1.0/float(iam[i]))/mass) if float(iam[i])>1e-12 else 0.0 for i in range(3))
    st=(motion.get('motionState') or {}).get('sweptTransform')
    if not isinstance(st,(list,tuple)) or len(st)<1 or not isinstance(st[0],(list,tuple)):raise ValueError('dynamic body missing sweptTransform center')
    c=st[0]
    out=bytearray(48)
    struct.pack_into('<4f',out,0,f32(c[0]),f32(c[1]),f32(c[2]),f32(shape_f100.volume))
    struct.pack_into('<4f',out,16,0.0,0.0,0.0,1.0)
    struct.pack_into('<4f',out,32,*inertia,0.0)
    return serializer.allocate_object('hknpRefMassDistribution',out)


def quality_id_from_source(body:dict) -> int:
    bp=((body.get('collidable') or {}).get('broadPhaseHandle') or {})
    q=int(bp.get('objectQualityType') or 0)
    if q==0:return 0
    if q==4:return 3
    raise ValueError(f'unresolved source objectQualityType={q}')


def motion_type_from_source(body:dict) -> int:
    mt=int((body.get('motion') or {}).get('type'))
    if mt==5:return 0
    if mt in (2,3):return 2
    raise ValueError(f'unresolved source hkpMotion type={mt}')


def build_body_record(serializer, body:dict, *, shape_item:int, shape_f100, material_id:int,
                      motion_profile_ids:dict[float,int]) -> bytes:
    out=bytearray(160);motion=body.get('motion') or {};mt=motion_type_from_source(body)
    struct.pack_into('<I',out,0,int(shape_item));struct.pack_into('<I',out,4,0);struct.pack_into('<I',out,8,0)
    bp=((body.get('collidable') or {}).get('broadPhaseHandle') or {})
    struct.pack_into('<I',out,12,int(bp.get('collisionFilterInfo') or 0)&0xffffffff)
    struct.pack_into('<H',out,16,int(material_id)&0xffff);out[18]=quality_id_from_source(body)
    name=str(body.get('name') or '').rstrip('\0');struct.pack_into('<I',out,20,serializer.str_item(name))
    struct.pack_into('<Q',out,24,int(body.get('userData') or 0)&0xffffffffffffffff);out[32]=mt
    pos,quat=source_body_pose(body);struct.pack_into('<4f',out,48,*pos);struct.pack_into('<4f',out,64,*quat)
    lv=motion.get('linearVelocity') or (0,0,0,0);av=motion.get('angularVelocity') or (0,0,0,0)
    struct.pack_into('<4f',out,80,*[f32(x) for x in lv[:4]]);struct.pack_into('<4f',out,96,*[f32(x) for x in av[:4]])
    iam=motion.get('inertiaAndMassInv') or (0,0,0,0);mass=f32(1.0/float(iam[3])) if mt==2 and float(iam[3])>1e-12 else -1.0
    struct.pack_into('<f',out,112,mass)
    if mt==2:
        mdi=build_ref_mass_distribution(serializer,body,shape_f100);struct.pack_into('<I',out,116,mdi)
        damp=f32(((motion.get('motionState') or {}).get('linearDamping') or 0.0));mpid=motion_profile_ids[damp]
    else: mpid=INVALID_MOTION_PROPERTIES_ID
    struct.pack_into('<H',out,124,mpid);struct.pack_into('<I',out,128,INVALID_BODY_ID);struct.pack_into('<I',out,132,INVALID_MOTION_ID)
    struct.pack_into('<f',out,136,0.0);out[144]=0;struct.pack_into('<i',out,148,-1)
    return bytes(out)


def build_constraint_group_raw() -> bytes:
    out=bytearray(36);struct.pack_into('<I',out,0,1);out[4]=0
    struct.pack_into('<I',out,8,0);struct.pack_into('<3f',out,12,1e-9,0.5,0.5)
    struct.pack_into('<I',out,24,0x7fffffff);struct.pack_into('<Q',out,28,0)
    return bytes(out)

@dataclass(frozen=True)
class SceneScaffold:
    root_item:int
    named_variants_item:int
    scene_item:int
    palette_variant_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class SceneBuild:
    root_item:int; named_variants_item:int; scene_item:int; system_item:int; world_item:int
    body_array_item:int; material_array_item:int; motion_array_item:int
    material_library_item:int; motion_library_item:int; quality_library_item:int
    body_count:int; material_count:int


def allocate_scene_scaffold(serializer, palette_variant_names:Sequence[str]=()) -> SceneScaffold:
    """Allocate the runtime-visible root chain before any other target objects.

    Item ordering is invariant: root=1, NamedVariant VARN=2, scene=3.  Optional
    source-derived material palettes occupy additional records in Item 2 but
    their target object refs are patched later, after palette serialization.
    """
    if len(serializer.items) != 1:
        raise ValueError('scene scaffold must be allocated before every non-null ITEM')
    names=tuple(str(x) for x in palette_variant_names)
    if len(set(x.casefold() for x in names)) != len(names):
        raise ValueError('duplicate material-palette NamedVariant name')
    root = serializer.allocate_object('hkRootLevelContainer', bytearray(4))
    nv = serializer.allocate_array('hkRootLevelContainer::NamedVariant', 1+len(names), bytearray(12*(1+len(names))), alignment=4)
    scene = serializer.allocate_object('hknpPhysicsSceneData', bytearray(8))
    if (root, nv, scene) != (1, 2, 3):
        raise AssertionError(f'unexpected root scaffold ITEMs {(root,nv,scene)}')
    serializer.patch(root, 0, nv)
    serializer.overwrite(nv, 0, struct.pack(
        '<III', serializer.str_item('Physics Scene Data'),
        serializer.str_item('hknpPhysicsSceneData'), scene))
    for i,name in enumerate(names, start=1):
        serializer.overwrite(nv,i*12,struct.pack('<III',serializer.str_item(name),serializer.str_item('hknpMaterialPalette'),0))
    return SceneScaffold(root, nv, scene, names)


def bind_material_palettes(serializer, scaffold:SceneScaffold, palette_items:Sequence[int]) -> None:
    if len(palette_items) != len(scaffold.palette_variant_names):
        raise ValueError('palette object count does not match NamedVariant scaffold')
    for i,item in enumerate(palette_items,start=1):
        if not item:
            raise ValueError('material palette ITEM must be non-null')
        serializer.patch(scaffold.named_variants_item,i*12+8,int(item))


def finalize_scene(serializer, scaffold:SceneScaffold, ordered_bodies:Sequence[dict],
                   shape_items:Sequence[int], shape_f100s:Sequence,
                   material_records:Sequence[bytes], body_material_ids:Sequence[int]) -> SceneBuild:
    n=len(ordered_bodies)
    if not (len(shape_items)==len(shape_f100s)==len(body_material_ids)==n):
        raise ValueError('body/shape metadata count mismatch')
    if scaffold.root_item != 1 or scaffold.named_variants_item != 2 or scaffold.scene_item != 3:
        raise ValueError('invalid scene scaffold ordering')

    mat_lib,_,_,_=build_material_pool(serializer,material_records)
    dampings=[]
    for b in ordered_bodies:
        if motion_type_from_source(b)==2:
            dampings.append(f32((((b.get('motion') or {}).get('motionState') or {}).get('linearDamping') or 0.0)))
    mot_lib,_,mot_live,motion_ids=build_motion_pool(serializer,dampings)
    qual_raw=build_quality_library_raw();qual_lib=serializer.allocate_object('hknpBodyQualityLibrary',qual_raw)
    world=build_world_cinfo(serializer,mat_lib,mot_lib,qual_lib)

    mat_arr=serializer.allocate_array('hknpMaterial',len(material_records),b''.join(material_records),alignment=4) if material_records else 0
    mot_arr=serializer.allocate_array('hknpMotionProperties',len(mot_live),b''.join(mot_live),alignment=4)
    body_raw=bytearray(160*n)
    for i,b in enumerate(ordered_bodies):
        rec=build_body_record(serializer,b,shape_item=shape_items[i],shape_f100=shape_f100s[i],material_id=body_material_ids[i],motion_profile_ids=motion_ids)
        body_raw[i*160:(i+1)*160]=rec
    body_arr=serializer.allocate_array('hknpPhysicsSystemData::bodyCinfoWithAttachment',n,body_raw,alignment=16)

    sysraw=bytearray(56);struct.pack_into('<III',sysraw,0,mat_arr,mot_arr,body_arr)
    struct.pack_into('<I',sysraw,16,serializer.str_item('Default Physics System Data'));sysraw[20:56]=build_constraint_group_raw()
    system=serializer.allocate_object('hknpPhysicsSystemData',sysraw)
    sysrefs=serializer.allocate_array('__system_ref__',1,struct.pack('<I',system),alignment=4)
    serializer.overwrite(scaffold.scene_item, 0, struct.pack('<II',sysrefs,world))
    return SceneBuild(scaffold.root_item,scaffold.named_variants_item,scaffold.scene_item,system,world,
                      body_arr,mat_arr,mot_arr,mat_lib,mot_lib,qual_lib,n,len(material_records))


def serialize_scene(serializer, ordered_bodies:Sequence[dict], shape_items:Sequence[int], shape_f100s:Sequence,
                    material_records:Sequence[bytes], body_material_ids:Sequence[int]) -> SceneBuild:
    """Compatibility entry point; only valid on a fresh serializer."""
    scaffold=allocate_scene_scaffold(serializer)
    return finalize_scene(serializer,scaffold,ordered_bodies,shape_items,shape_f100s,
                          material_records,body_material_ids)


def serializer_type_overrides() -> dict[str,int]:
    return {'__system_ref__':REFPTR_SYSTEM_TYPE_ID,'__material_pool_element__':POOL_ELEMENT_MATERIAL_TYPE_ID,'__motion_pool_element__':POOL_ELEMENT_MOTION_TYPE_ID}
