#!/usr/bin/env python3
"""Source-owned EDF6 FieldRender texture-array helpers.

This module deliberately separates two contracts:

* ``r2a_diagnostic_*`` reproduces the historical Island4 R2A diagnostic
  Texture2DArray resources byte-for-byte.  This is a frozen regression/oracle
  for container layout, mip packing and source-only reproducibility; it is not
  an artist-material conversion path.
* ``build_constant_bc_array`` is a small generic primitive for already
  prepared block-compressed Field Terrain slices.  Higher-level artist/project
  conversion must define projected-material semantics explicitly rather than
  pretending ordinary mesh UV textures are equivalent to FieldRender arrays.

No native EDF6 texture payload is required by this module.
"""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import struct
from typing import Iterable, Iterator, Sequence

DDS_MAGIC=b'DDS '
DDS_HEADER_SIZE=124
DDS_PF_SIZE=32
DDS_FLAGS_FIELDRENDER=0xA1007
DDS_CAPS_FIELDRENDER=0x401008
DDS_RESOURCE_DIMENSION_TEXTURE2D=3
DXGI_BC1_UNORM_SRGB=71
DXGI_BC3_UNORM=77

# Frozen R2A diagnostic blocks.  These are definitions, not copied resource
# payloads.  Repeating them deterministically regenerates the historical DDS.
BC1_WHITE=bytes.fromhex('ffff000000000000')
BC1_BLACK=bytes.fromhex('ffff000055555555')
BC3_FLAT_NORMAL=bytes.fromhex('ffff0000000000001f84000000000000')

R2A_EXPECTED={
    'ss_island4_fmep_color.dds':(11185012,'535f1da844970944afcb53f3a321bc15b184e1f71a39618f4396476918d10d4e'),
    'ss_island4_fmep_color.lod.dds':(699252,'543be97d6ad40800639d28e8ed2fbb21635126cc9f030ddcc80600ed8034eb13'),
    'ss_island4_fmep_normal.dds':(22369876,'bb39f0c2d10fb7fe7cbf269b8a67bc5b4b9d4e39f4c687c439eec4fa35b339fc'),
    'ss_island4_fmep_normal.lod.dds':(87636,'210b93d3b138cea1750b2a2e7ee9c72afeb332a24e8f6c827b15346701d8dae8'),
}

@dataclass(frozen=True)
class FieldArrayInfo:
    width:int
    height:int
    mips:int
    array_size:int
    dxgi:int
    bytes_per_block:int
    flags:int=DDS_FLAGS_FIELDRENDER
    caps:int=DDS_CAPS_FIELDRENDER
    depth:int=1
    resource_dimension:int=DDS_RESOURCE_DIMENSION_TEXTURE2D


def sha256_bytes(data:bytes)->str:
    return hashlib.sha256(data).hexdigest()


def mip_dims(width:int,height:int,mips:int)->Iterator[tuple[int,int,int,int,int]]:
    if min(width,height,mips)<=0: raise ValueError('positive width/height/mips required')
    w,h=int(width),int(height)
    for i in range(int(mips)):
        yield i,w,h,max(1,(w+3)//4),max(1,(h+3)//4)
        w=max(1,w//2);h=max(1,h//2)


def expected_bc_payload_bytes(width:int,height:int,mips:int,array_size:int,bytes_per_block:int)->int:
    if array_size<=0 or bytes_per_block<=0: raise ValueError('positive array/block size required')
    per_slice=sum(bw*bh*bytes_per_block for _,_,_,bw,bh in mip_dims(width,height,mips))
    return per_slice*array_size


def build_dx10_array_header(width:int,height:int,mips:int,dxgi:int,array_size:int,bytes_per_block:int)->bytes:
    """Emit the exact 148-byte native-shaped FieldRender DDS/DX10 header."""
    if min(width,height,mips,array_size,bytes_per_block)<=0: raise ValueError('positive dimensions required')
    linear=max(1,(width+3)//4)*max(1,(height+3)//4)*bytes_per_block
    b=bytearray(DDS_MAGIC)
    b+=struct.pack('<I',DDS_HEADER_SIZE)
    b+=struct.pack('<I',DDS_FLAGS_FIELDRENDER)
    b+=struct.pack('<II',height,width)
    b+=struct.pack('<III',linear,1,mips)
    b+=b'\0'*(11*4)
    b+=struct.pack('<II',DDS_PF_SIZE,4)+b'DX10'+b'\0'*(5*4)
    b+=struct.pack('<I',DDS_CAPS_FIELDRENDER)+b'\0'*(4*4)
    # DXGI_FORMAT, D3D10_RESOURCE_DIMENSION_TEXTURE2D, miscFlag, arraySize, miscFlags2
    b+=struct.pack('<IIIII',dxgi,DDS_RESOURCE_DIMENSION_TEXTURE2D,0,array_size,0)
    if len(b)!=148: raise AssertionError(len(b))
    return bytes(b)


def inspect_field_array(data:bytes)->FieldArrayInfo:
    """Validate/inspect the bounded FieldRender DDS contract used by Map Tools."""
    if len(data)<148 or data[:4]!=DDS_MAGIC: raise ValueError('not a DDS/DX10 array')
    if struct.unpack_from('<I',data,4)[0]!=124: raise ValueError('DDS header size')
    flags=struct.unpack_from('<I',data,8)[0]
    h,w=struct.unpack_from('<II',data,12)
    depth,mips=struct.unpack_from('<II',data,24)
    pf_size,pf_flags=struct.unpack_from('<II',data,76)
    fourcc=data[84:88]
    caps=struct.unpack_from('<I',data,108)[0]
    if (pf_size,pf_flags,fourcc)!=(32,4,b'DX10'): raise ValueError('DDS pixel format is not DX10')
    dxgi,dim,misc,array_size,misc2=struct.unpack_from('<IIIII',data,128)
    if misc or misc2: raise ValueError('unsupported DX10 misc flags')
    bpb={DXGI_BC1_UNORM_SRGB:8,DXGI_BC3_UNORM:16}.get(dxgi)
    if bpb is None: raise ValueError(f'unsupported FieldRender DXGI {dxgi}')
    info=FieldArrayInfo(w,h,mips,array_size,dxgi,bpb,flags,caps,depth,dim)
    expected=148+expected_bc_payload_bytes(w,h,mips,array_size,bpb)
    if len(data)!=expected: raise ValueError(f'incomplete/extra DDS payload {len(data)} != {expected}')
    return info


def _build_from_block_rows(width:int,height:int,mips:int,array_size:int,dxgi:int,bpb:int,block_for)->bytes:
    out=bytearray(build_dx10_array_header(width,height,mips,dxgi,array_size,bpb))
    # Native/R2A ordering: complete mip chain for slice 0, then slice 1, ...
    for s in range(array_size):
        for mi,_,_,bw,bh in mip_dims(width,height,mips):
            for y in range(bh):
                for x in range(bw):
                    block=block_for(s,mi,x,y,bw,bh)
                    if len(block)!=bpb: raise ValueError('block callback returned wrong size')
                    out+=block
    return bytes(out)




def split_field_array_slices(data:bytes)->tuple[FieldArrayInfo,list[bytes]]:
    """Split a native-shaped Texture2DArray into complete per-slice mip chains.

    Slice payloads contain only BC blocks (no DDS header) and preserve the native
    ordering: all mips for slice 0, then all mips for slice 1, etc.
    """
    info=inspect_field_array(data)
    payload=data[148:]
    if len(payload)%info.array_size:
        raise ValueError('Field Terrain array payload is not divisible by array_size')
    n=len(payload)//info.array_size
    slices=[payload[i*n:(i+1)*n] for i in range(info.array_size)]
    if any(len(x)!=n for x in slices):raise AssertionError('slice split drift')
    return info,slices


def build_field_array_from_slices(width:int,height:int,mips:int,dxgi:int,slices:Sequence[bytes])->bytes:
    """Pack already block-compressed complete mip chains into a DX10 array.

    This is the low-level authoring primitive for projected Field Terrain layers.
    It intentionally does not assign paint weights or projection semantics.
    """
    if not slices:raise ValueError('at least one Field Terrain slice is required')
    bpb={DXGI_BC1_UNORM_SRGB:8,DXGI_BC3_UNORM:16}.get(int(dxgi))
    if bpb is None:raise ValueError(f'unsupported Field Terrain DXGI {dxgi}')
    one=expected_bc_payload_bytes(width,height,mips,1,bpb)
    for i,x in enumerate(slices):
        if len(x)!=one:raise ValueError(f'Field Terrain slice {i} payload {len(x)} != expected {one}')
    out=build_dx10_array_header(width,height,mips,dxgi,len(slices),bpb)+b''.join(slices)
    inspect_field_array(out)
    return out


def repack_field_array(data:bytes)->bytes:
    """Parse then rebuild an array byte-for-byte; useful as a format regression gate."""
    info,slices=split_field_array_slices(data)
    return build_field_array_from_slices(info.width,info.height,info.mips,info.dxgi,slices)

def r2a_diagnostic_color(width:int,height:int,mips:int,array_size:int=4)->bytes:
    """Rebuild the historical R2A checker array exactly for any native-shaped size."""
    def block(s,mi,x,y,bw,bh):
        if s!=0:return BC1_WHITE
        # 16 BC1 blocks = 64 pixels at top mip.  The block-cell halves each mip.
        cell=max(1,16>>mi)
        return BC1_BLACK if ((x//cell+y//cell)&1) else BC1_WHITE
    return _build_from_block_rows(width,height,mips,array_size,DXGI_BC1_UNORM_SRGB,8,block)


def r2a_flat_normal(width:int,height:int,mips:int,array_size:int=4)->bytes:
    return _build_from_block_rows(width,height,mips,array_size,DXGI_BC3_UNORM,16,
                                  lambda s,mi,x,y,bw,bh:BC3_FLAT_NORMAL)


def build_r2a_diagnostic_set(prefix:str='ss_island4_fmep')->dict[str,bytes]:
    """Return the exact four R2A diagnostic resources under a caller-selected stem."""
    return {
        f'{prefix}_color.dds':r2a_diagnostic_color(2048,2048,12,4),
        f'{prefix}_color.lod.dds':r2a_diagnostic_color(512,512,10,4),
        f'{prefix}_normal.dds':r2a_flat_normal(2048,2048,12,4),
        f'{prefix}_normal.lod.dds':r2a_flat_normal(128,128,8,4),
    }


def verify_r2a_fixed_point()->dict:
    """Self-contained exact regression; does not read historical R2A payload files."""
    blobs=build_r2a_diagnostic_set()
    rows=[]
    for name,(n,sha) in R2A_EXPECTED.items():
        data=blobs[name]
        info=inspect_field_array(data)
        got=sha256_bytes(data)
        if len(data)!=n or got!=sha:
            raise AssertionError((name,len(data),got,n,sha))
        rows.append({'name':name,'bytes':len(data),'sha256':got,'info':info.__dict__})
    return {'status':'PASS','source_only':True,'rows':rows}


if __name__=='__main__':
    import json
    print(json.dumps(verify_r2a_fixed_point(),indent=2))
