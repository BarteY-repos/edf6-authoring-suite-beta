#!/usr/bin/env python3
"""Source-owned built-in daylight texture/RAB generator.

No EDF game texture bytes are read or embedded.  The DDS resources are generated
from constant RGB colours using the already-qualified BC1/DXT1 authoring class.
The cube resources use standard DDS/DX10 TextureCube layout; the sun/halo use
classic DXT1 2D DDS.  This module is deliberately tiny and deterministic so a
clean shipping Map Tools install can build its default weather without a
private Fine oracle or game-weather extraction.
"""
from __future__ import annotations
import hashlib, struct, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
CR=HERE.parent/'full_map_v3'/'CompilerRuntime'
if str(CR) not in sys.path: sys.path.insert(0,str(CR))
from cmpl_tool import compress_literal
from rab_tool import build_ssa, parse_ssa_bytes

DDS_FLAGS=0x000A1007
DDS_CAPS=0x00401008
DDSCAPS2_CUBEMAP_ALLFACES=0x0000FE00
D3D10_RESOURCE_DIMENSION_TEXTURE2D=3
D3D11_RESOURCE_MISC_TEXTURECUBE=4
DXGI_FORMAT_BC1_UNORM=71

ENV_NAME='edf6mt_daylight_env.dds'
ENV_LOD_NAME='edf6mt_daylight_env.lod.dds'
SKY_NAME='edf6mt_daylight_sky.dds'
SUN_NAME='edf6mt_daylight_sun.dds'
HALO_NAME='edf6mt_daylight_halo.dds'


def _rgb565(rgb):
    r,g,b=[max(0,min(255,int(x))) for x in rgb]
    return ((r*31+127)//255)<<11 | ((g*63+127)//255)<<5 | ((b*31+127)//255)


def _solid_bc1_block(rgb):
    # Opaque four-colour BC1 block. Both endpoints intentionally differ so no
    # decoder can interpret the block as the three-colour/transparent variant.
    c=_rgb565(rgb)
    c0=c if c>0 else 1
    c1=c0-1 if c0>0 else 0
    if c0<=c1:
        c0=min(0xffff,c1+1)
    return struct.pack('<HHI',c0,c1,0)


def _classic_dxt1_2d(width:int,height:int,mips:int,rgb)->bytes:
    if min(width,height,mips)<=0: raise ValueError('positive dimensions/mips required')
    block=_solid_bc1_block(rgb)
    top=max(8,((width+3)//4)*((height+3)//4)*8)
    out=bytearray(b'DDS ')
    out+=struct.pack('<I',124)+struct.pack('<I',DDS_FLAGS)
    out+=struct.pack('<IIIII',height,width,top,0,mips)
    out+=b'\0'*(11*4)
    out+=struct.pack('<II',32,4)+b'DXT1'+b'\0'*20
    out+=struct.pack('<I',DDS_CAPS)+b'\0'*16
    w,h=width,height
    for _ in range(mips):
        out += block * (max(1,(w+3)//4)*max(1,(h+3)//4))
        w=max(1,w//2); h=max(1,h//2)
    return bytes(out)


def _dx10_bc1_cube(width:int,height:int,mips:int,face_rgbs)->bytes:
    if len(face_rgbs)!=6: raise ValueError('cube requires six face colours')
    if min(width,height,mips)<=0: raise ValueError('positive dimensions/mips required')
    top=max(8,((width+3)//4)*((height+3)//4)*8)
    out=bytearray(b'DDS ')
    out+=struct.pack('<I',124)+struct.pack('<I',DDS_FLAGS)
    out+=struct.pack('<IIIII',height,width,top,1,mips)
    out+=b'\0'*(11*4)
    out+=struct.pack('<II',32,4)+b'DX10'+b'\0'*20
    out+=struct.pack('<IIIII',DDS_CAPS,DDSCAPS2_CUBEMAP_ALLFACES,0,0,0)
    out+=struct.pack('<IIIII',DXGI_FORMAT_BC1_UNORM,D3D10_RESOURCE_DIMENSION_TEXTURE2D,D3D11_RESOURCE_MISC_TEXTURECUBE,1,0)
    if len(out)!=148: raise AssertionError(len(out))
    for rgb in face_rgbs:
        block=_solid_bc1_block(rgb); w,h=width,height
        for _ in range(mips):
            out += block * (max(1,(w+3)//4)*max(1,(h+3)//4))
            w=max(1,w//2); h=max(1,h//2)
    return bytes(out)


def _mips_to_1(size:int)->int:
    n=1
    while size>1:
        size=max(1,size//2); n+=1
    return n


PRESET_PALETTES = {
    'builtin_daylight_v1': {
        'env_faces': [(94,123,153),(88,116,146),(126,149,171),(58,74,91),(101,129,157),(78,103,132)],
        'sky_faces': [(98,144,198),(92,137,190),(136,173,215),(61,91,130),(111,155,205),(78,121,172)],
        'sun_rgb': (255,242,205),
        'halo_rgb': (255,221,158),
    },
    'builtin_sunset_v1': {
        'env_faces': [(172,102,68),(148,88,62),(164,114,92),(46,32,34),(196,112,64),(112,72,66)],
        'sky_faces': [(214,118,74),(186,96,68),(148,108,128),(52,36,44),(242,136,72),(132,84,88)],
        'sun_rgb': (255,168,92),
        'halo_rgb': (255,124,68),
    },
    'builtin_night_v1': {
        'env_faces': [(22,30,48),(18,26,42),(30,42,68),(10,13,20),(24,34,54),(16,22,36)],
        'sky_faces': [(18,26,46),(16,22,40),(26,38,66),(8,11,18),(20,30,52),(14,20,34)],
        'sun_rgb': (190,210,245),
        'halo_rgb': (120,145,190),
    },
    'builtin_overcast_v1': {
        'env_faces': [(118,124,132),(112,118,126),(146,152,160),(68,72,78),(124,130,138),(104,110,118)],
        'sky_faces': [(138,144,152),(132,138,146),(168,174,182),(82,86,92),(144,150,158),(126,132,140)],
        'sun_rgb': (220,224,228),
        'halo_rgb': (195,200,206),
    },
    'builtin_winter_v1': {
        'env_faces': [(156,174,197),(148,168,192),(190,207,222),(130,145,164),(165,182,203),(145,162,183)],
        'sky_faces': [(165,181,202),(158,177,200),(197,215,231),(132,148,169),(171,190,211),(151,170,193)],
        'sun_rgb': (235,242,255),
        'halo_rgb': (205,221,245),
    },
    'builtin_cave_v1': {
        'env_faces': [(36,34,32),(32,30,28),(44,40,36),(18,16,15),(38,36,33),(28,26,24)],
        'sky_faces': [(28,26,24),(24,22,20),(34,32,29),(14,12,11),(30,28,26),(22,20,18)],
        'sun_rgb': (185,175,160),
        'halo_rgb': (115,108,98),
    },
}


def build_resource_blobs(
    *,
    env_faces=None,
    sky_faces=None,
    sun_rgb=None,
    halo_rgb=None,
)->dict[str,bytes]:
    # Default stays byte-identical to builtin_daylight_v1.
    pal = PRESET_PALETTES['builtin_daylight_v1']
    ef = env_faces or pal['env_faces']
    sf = sky_faces or pal['sky_faces']
    srgb = sun_rgb or pal['sun_rgb']
    hrgb = halo_rgb or pal['halo_rgb']
    env=_dx10_bc1_cube(128,128,_mips_to_1(128),ef)
    env_lod=_dx10_bc1_cube(32,32,_mips_to_1(32),ef)
    sky=_dx10_bc1_cube(256,256,_mips_to_1(256),sf)
    sun=_classic_dxt1_2d(64,64,_mips_to_1(64),srgb)
    halo=_classic_dxt1_2d(64,64,_mips_to_1(64),hrgb)
    return {ENV_LOD_NAME:env_lod,SKY_NAME:sky,SUN_NAME:sun,HALO_NAME:halo,ENV_NAME:env}


def _pack_resource_rab(raw:dict[str,bytes])->bytes:
    types=['TEXTURE','HD-TEXTURE']
    entries=[]
    for name,data in raw.items():
        is_hd=(name==ENV_NAME)
        entries.append({'name':name,'tidx':1 if is_hd else 0,'hd':1 if is_hd else 0,'blob':compress_literal(data)})
    return build_ssa(entries,272,types,preserve_order=True)


def build_resource_rab()->bytes:
    return _pack_resource_rab(build_resource_blobs())


def _scale_faces(faces, tint_rgb):
    r0, g0, b0 = tint_rgb
    return [
        (max(0, min(255, int(round(f[0] * 0.4 + r0 * 0.6)))),
         max(0, min(255, int(round(f[1] * 0.4 + g0 * 0.6)))),
         max(0, min(255, int(round(f[2] * 0.4 + b0 * 0.6)))))
        for f in faces
    ]


def build_resource_rab_for_preset(preset:str='builtin_daylight_v1', *, sky_color_rgb=None, sun_color_rgb=None)->bytes:
    pal = PRESET_PALETTES.get(preset, PRESET_PALETTES['builtin_daylight_v1'])
    ef = pal['env_faces']
    sf = pal['sky_faces']
    srgb = pal['sun_rgb']
    hrgb = pal['halo_rgb']
    if sky_color_rgb is not None:
        rgb = tuple(max(0, min(255, int(round(float(c) * 255.0)))) for c in sky_color_rgb[:3])
        ef = _scale_faces(ef, rgb)
        sf = _scale_faces(sf, rgb)
    if sun_color_rgb is not None:
        srgb = tuple(max(0, min(255, int(round(min(1.0, max(0.0, float(c))) * 255.0)))) for c in sun_color_rgb[:3])
        hrgb = tuple(max(0, min(255, int(round(c * 0.85)))) for c in srgb)
    return _pack_resource_rab(build_resource_blobs(env_faces=ef, sky_faces=sf, sun_rgb=srgb, halo_rgb=hrgb))


def report()->dict:
    raw=build_resource_blobs(); rab=build_resource_rab(); parsed=parse_ssa_bytes(rab)
    return {
      'schema':'EDF6_MAPTOOLS_BUILTIN_DAYLIGHT_RESOURCES_V1','status':'PASS',
      'content_policy':'SOURCE_OWNED_GENERATED__NO_EDF_GAME_WEATHER_BYTES',
      'resources':{k:{'bytes':len(v),'sha256':hashlib.sha256(v).hexdigest()} for k,v in raw.items()},
      'rab':{'bytes':len(rab),'sha256':hashlib.sha256(rab).hexdigest(),'entries':[e['name'] for e in parsed['entries']]}
    }

if __name__=='__main__':
    import json
    print(json.dumps(report(),indent=2))
