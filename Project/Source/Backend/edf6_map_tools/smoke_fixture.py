from __future__ import annotations
import struct
from pathlib import Path

# Tiny source-owned classic DXT1 DDS writer used only for the add-on smoke fixture.
# It writes a complete mip chain so the existing EDF6 HD/LOD splitter can consume it.

def _rgb565(rgb):
    r,g,b=(max(0,min(255,int(x))) for x in rgb)
    return ((r*31+127)//255)<<11 | ((g*63+127)//255)<<5 | ((b*31+127)//255)

def make_solid_dxt1_dds(width:int,height:int,rgb:tuple[int,int,int])->bytes:
    if width<=0 or height<=0 or width&(width-1) or height&(height-1):
        raise ValueError('smoke DDS dimensions must be positive powers of two')
    levels=[];w=width;h=height;c0=_rgb565(rgb);c1=0
    if c0==0:c0=1
    while True:
        bw=max(1,(w+3)//4);bh=max(1,(h+3)//4)
        block=struct.pack('<HHI',c0,c1,0)
        levels.append(block*(bw*bh))
        if w==1 and h==1:break
        w=max(1,w//2);h=max(1,h//2)
    linear=len(levels[0])
    flags=0x1|0x2|0x4|0x1000|0x20000|0x80000
    caps=0x1000|0x8|0x400000
    hdr=bytearray()
    hdr+=b'DDS '
    hdr+=struct.pack('<7I',124,flags,height,width,linear,0,len(levels))
    hdr+=b'\0'*(11*4)
    hdr+=struct.pack('<II4sIIIII',32,0x4,b'DXT1',0,0,0,0,0)
    hdr+=struct.pack('<5I',caps,0,0,0,0)
    if len(hdr)!=128:raise AssertionError(len(hdr))
    return bytes(hdr)+b''.join(levels)

def write_smoke_textures(folder:Path)->dict[str,Path]:
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    specs={
        'albedo':('smoke-df.dds',(110,72,45)),
        'normal':('smoke-nm.dds',(128,128,255)),
        'packed':('smoke-rmo.dds',(204,0,255)),
    }
    out={}
    for key,(name,rgb) in specs.items():
        p=folder/name;p.write_bytes(make_solid_dxt1_dds(64,64,rgb));out[key]=p
    return out

def write_terrain_smoke_textures(folder:Path)->dict[str,Path]:
    """Five tiny DDS inputs for the Terrain PBR (3 UV) Blender/integration fixture."""
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    specs={
        'albedo':('terrain-smoke-df.dds',(95,72,46)),
        'normal':('terrain-smoke-nm.dds',(128,128,255)),
        'packed':('terrain-smoke-rmo.dds',(204,0,255)),
        'occlusion':('terrain-smoke-occ.dds',(220,220,220)),
        'dirt':('terrain-smoke-dirt.dds',(70,55,42)),
    }
    out={}
    for key,(name,rgb) in specs.items():
        p=folder/name;p.write_bytes(make_solid_dxt1_dds(64,64,rgb));out[key]=p
    return out
