from __future__ import annotations
# EDF6_MAP_STUDIO_SOURCE_TEXTURE_V1_RECOVERED_R1
"""Recovered Source Texture V1 contract for Map Studio.

This module intentionally implements the retained public/runtime contract rather than
claiming byte identity with the lost 2026-09-10 TextureSource.py source.  It accepts
8-bit RGB/RGBA PNG and 24/32-bit true-colour TGA, validates production constraints,
and writes classic DXT1/BC1 DDS with a complete mip chain.  Normal-map mip generation
uses vector-average + renormalization; colour/mask/RMO use box average.

The existing frozen full-map backend remains responsible for deriving the .lod.dds
companion from the HD DDS at mip 4, preserving the already runtime-qualified contract.
"""
from dataclasses import dataclass
from pathlib import Path
import hashlib, struct, zlib

# Self-contained deterministic BC1/DXT1 core.  This deliberately does not depend on
# the separate experimental alpha-cutout branch.
DDS_FLAGS=0x000A1007
DDS_CAPS=0x00401008

def _rgb565(rgb):
    r,g,b=[max(0,min(255,int(x))) for x in rgb]
    return ((r*31+127)//255)<<11 | ((g*63+127)//255)<<5 | ((b*31+127)//255)

def _rgb888(c):
    return (((c>>11)&31)*255//31,((c>>5)&63)*255//63,(c&31)*255//31)

def _dist(a,b):return sum((int(a[i])-int(b[i]))**2 for i in range(3))

def _encode_block_opaque(pixels):
    if len(pixels)!=16:raise SourceTextureError('BC1 block requires 16 RGBA pixels')
    rgb=[p[:3] for p in pixels]
    lo=min(rgb,key=lambda q:(q[0]+q[1]+q[2],q));hi=max(rgb,key=lambda q:(q[0]+q[1]+q[2],q))
    c0,c1=_rgb565(lo),_rgb565(hi)
    if c0<=c1:c0,c1=c1,c0
    if c0==c1:
        if c0<0xffff:c0+=1
        elif c1>0:c1-=1
    a=_rgb888(c0);b=_rgb888(c1)
    pal=[a,b,tuple((2*a[i]+b[i])//3 for i in range(3)),tuple((a[i]+2*b[i])//3 for i in range(3))]
    idx=0
    for i,p in enumerate(pixels):idx|=(min(range(4),key=lambda j:_dist(p,pal[j]))&3)<<(2*i)
    return struct.pack('<HHI',c0,c1,idx)

def _sample(src,w,h,x,y):
    x=max(0,min(w-1,x));y=max(0,min(h-1,y));return src[y*w+x]

def _encode_level(pixels,w,h):
    out=bytearray()
    for by in range((h+3)//4):
        for bx in range((w+3)//4):
            block=[_sample(pixels,w,h,bx*4+px,by*4+py) for py in range(4) for px in range(4)]
            out+=_encode_block_opaque(block)
    return bytes(out)

def _dds_header(w,h,mips):
    top=max(8,((w+3)//4)*((h+3)//4)*8)
    out=bytearray(b'DDS ');out+=struct.pack('<I',124);out+=struct.pack('<I',DDS_FLAGS)
    out+=struct.pack('<I',h)+struct.pack('<I',w)+struct.pack('<I',top)+struct.pack('<I',0)+struct.pack('<I',mips)
    out+=b'\0'*(11*4);out+=struct.pack('<I',32)+struct.pack('<I',4)+b'DXT1'+b'\0'*20
    out+=struct.pack('<I',DDS_CAPS)+b'\0'*16
    if len(out)!=128:raise AssertionError(len(out))
    return bytes(out)

def _dds_report(raw):
    if raw[:4]!=b'DDS ' or raw[84:88]!=b'DXT1':raise SourceTextureError('generated output is not classic DXT1 DDS')
    return {'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'width':struct.unpack_from('<I',raw,16)[0],'height':struct.unpack_from('<I',raw,12)[0],'mips':struct.unpack_from('<I',raw,28)[0],'fourcc':'DXT1'}

PNG_SIG=b'\x89PNG\r\n\x1a\n'
MIN_DIM=32
MAX_DIM=4096
ROLES={'ALBEDO':'color','COLOR':'color','RMO':'mask','MASK':'mask','OCCLUSION':'mask','DIRT':'color','NORMAL':'normal'}

@dataclass(frozen=True)
class SourceImage:
    width:int
    height:int
    pixels:tuple[tuple[int,int,int,int],...]
    format:str

class SourceTextureError(ValueError):pass

def _paeth(a:int,b:int,c:int)->int:
    p=a+b-c;pa=abs(p-a);pb=abs(p-b);pc=abs(p-c)
    return a if pa<=pb and pa<=pc else b if pb<=pc else c

def decode_png(raw:bytes)->SourceImage:
    if not raw.startswith(PNG_SIG):raise SourceTextureError('not a PNG')
    off=8;ihdr=None;idat=[]
    while off+12<=len(raw):
        n=struct.unpack_from('>I',raw,off)[0];typ=raw[off+4:off+8];beg=off+8;end=beg+n
        if end+4>len(raw):raise SourceTextureError('truncated PNG chunk')
        data=raw[beg:end]
        if typ==b'IHDR':ihdr=data
        elif typ==b'IDAT':idat.append(data)
        elif typ==b'IEND':break
        off=end+4
    if ihdr is None or len(ihdr)!=13:raise SourceTextureError('PNG IHDR missing/invalid')
    w,h,depth,ctype,comp,filt,interlace=struct.unpack('>IIBBBBB',ihdr)
    if depth!=8 or ctype not in (2,6):raise SourceTextureError('PNG must be 8-bit RGB or RGBA')
    if comp!=0 or filt!=0 or interlace!=0:raise SourceTextureError('PNG must use standard compression/filter and be non-interlaced')
    bpp=3 if ctype==2 else 4;stride=w*bpp
    try:stream=zlib.decompress(b''.join(idat))
    except Exception as e:raise SourceTextureError('PNG IDAT decompression failed') from e
    if len(stream)!=(stride+1)*h:raise SourceTextureError('PNG scanline payload size mismatch')
    prev=bytearray(stride);pos=0;out=[]
    for _y in range(h):
        ft=stream[pos];pos+=1;scan=bytearray(stream[pos:pos+stride]);pos+=stride
        if ft>4:raise SourceTextureError(f'unsupported PNG filter {ft}')
        for i in range(stride):
            a=scan[i-bpp] if i>=bpp else 0;b=prev[i];c=prev[i-bpp] if i>=bpp else 0
            if ft==1:scan[i]=(scan[i]+a)&255
            elif ft==2:scan[i]=(scan[i]+b)&255
            elif ft==3:scan[i]=(scan[i]+((a+b)//2))&255
            elif ft==4:scan[i]=(scan[i]+_paeth(a,b,c))&255
        if ctype==2:
            out.extend((scan[i],scan[i+1],scan[i+2],255) for i in range(0,stride,3))
        else:out.extend(tuple(scan[i:i+4]) for i in range(0,stride,4))
        prev=scan
    return SourceImage(w,h,tuple(out),'PNG')

def decode_tga(raw:bytes)->SourceImage:
    if len(raw)<18:raise SourceTextureError('TGA too small')
    idlen,cmap,imgtype=raw[0],raw[1],raw[2]
    if cmap!=0 or imgtype not in (2,10):raise SourceTextureError('TGA must be true-colour uncompressed or RLE')
    w,h=struct.unpack_from('<HH',raw,12);bpp=raw[16];desc=raw[17]
    if bpp not in (24,32):raise SourceTextureError('TGA must be 24-bit or 32-bit true-colour')
    pxbytes=bpp//8;pos=18+idlen
    if pos>len(raw):raise SourceTextureError('TGA ID field truncated')
    pix=[]
    def one():
        nonlocal pos
        if pos+pxbytes>len(raw):raise SourceTextureError('TGA pixel payload truncated')
        q=raw[pos:pos+pxbytes];pos+=pxbytes
        return (q[2],q[1],q[0],q[3] if pxbytes==4 else 255)
    total=w*h
    if imgtype==2:
        for _ in range(total):pix.append(one())
    else:
        while len(pix)<total:
            if pos>=len(raw):raise SourceTextureError('TGA RLE packet truncated')
            head=raw[pos];pos+=1;n=(head&0x7f)+1
            if head&0x80:
                p=one();pix.extend([p]*n)
            else:
                for _ in range(n):pix.append(one())
            if len(pix)>total:raise SourceTextureError('TGA RLE packet overruns image')
    top=bool(desc&0x20);right=bool(desc&0x10)
    # File-order pixels follow the descriptor origin. Normalize to top-left row-major.
    rows=[pix[y*w:(y+1)*w] for y in range(h)]
    if not top:rows.reverse()
    if right:rows=[list(reversed(r)) for r in rows]
    norm=tuple(p for row in rows for p in row)
    return SourceImage(w,h,norm,'TGA')

def decode_source(path:Path|str)->SourceImage:
    p=Path(path);raw=p.read_bytes();s=p.suffix.casefold()
    if s=='.png' or raw.startswith(PNG_SIG):return decode_png(raw)
    if s=='.tga':return decode_tga(raw)
    raise SourceTextureError('source texture must be PNG or TGA')

def validate_image(img:SourceImage,*,allow_alpha:bool=False)->None:
    w,h=img.width,img.height
    if w<MIN_DIM or h<MIN_DIM or w>MAX_DIM or h>MAX_DIM:raise SourceTextureError(f'image dimensions must be {MIN_DIM}..{MAX_DIM}')
    if (w&(w-1)) or (h&(h-1)):raise SourceTextureError('image dimensions must be powers of two')
    if len(img.pixels)!=w*h:raise SourceTextureError('pixel count mismatch')
    if not allow_alpha and any(p[3]!=255 for p in img.pixels):raise SourceTextureError('opaque Source Texture V1 path requires alpha=255 everywhere')

def _avg4(ps):return tuple(sum(int(p[i]) for p in ps)//4 for i in range(4))

def _normal_avg(ps):
    vs=[]
    for p in ps:
        vs.append((p[0]/127.5-1.0,p[1]/127.5-1.0,p[2]/127.5-1.0))
    x=sum(v[0] for v in vs)/len(vs);y=sum(v[1] for v in vs)/len(vs);z=sum(v[2] for v in vs)/len(vs)
    mag=(x*x+y*y+z*z)**0.5
    if mag<1e-12:x,y,z=0.0,0.0,1.0
    else:x,y,z=x/mag,y/mag,z/mag
    enc=lambda v:max(0,min(255,int(round((v+1.0)*127.5))))
    return (enc(x),enc(y),enc(z),sum(p[3] for p in ps)//len(ps))

def downsample(pixels,w,h,role='color'):
    nw=max(1,w//2);nh=max(1,h//2);out=[]
    for y in range(nh):
        for x in range(nw):
            ps=[]
            for dy in (0,1):
                for dx in (0,1):
                    sx=min(w-1,2*x+dx);sy=min(h-1,2*y+dy);ps.append(pixels[sy*w+sx])
            out.append(_normal_avg(ps) if role=='normal' else _avg4(ps))
    return tuple(out),nw,nh

def encode_dds(img:SourceImage,*,role='color',allow_alpha:bool=False)->bytes:
    validate_image(img,allow_alpha=allow_alpha)
    role=ROLES.get(str(role).upper(),str(role).casefold())
    if role not in {'color','mask','normal'}:raise SourceTextureError(f'unknown source texture role: {role}')
    levels=[];cur=img.pixels;w=img.width;h=img.height
    alpha_mode=bool(allow_alpha and any(p[3]<128 for p in cur))
    while True:
        if alpha_mode:raise SourceTextureError('Recovered Source Texture V1 production path is opaque; use the separately qualified cutout branch for 1-bit alpha')
        levels.append(_encode_level(cur,w,h))
        if w==1 and h==1:break
        cur,w,h=downsample(cur,w,h,role)
    return _dds_header(img.width,img.height,len(levels))+b''.join(levels)

def compile_source(source:Path|str,destination:Path|str,*,role='color',allow_alpha:bool=False)->dict:
    src=Path(source);dst=Path(destination);img=decode_source(src);raw=encode_dds(img,role=role,allow_alpha=allow_alpha)
    dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(raw)
    rep=_dds_report(raw)
    rep.update({'schema':'EDF6_SOURCE_TEXTURE_V1_RECOVERED_R1','status':'PASS','source':str(src),'destination':str(dst),'source_format':img.format,'role':ROLES.get(str(role).upper(),str(role).casefold()),'alpha_mode':bool(allow_alpha),'source_sha256':hashlib.sha256(src.read_bytes()).hexdigest()})
    return rep

def _png_bytes(w,h,pixels):
    # Selftest writer: filter 0 RGBA only.
    rows=[]
    for y in range(h):rows.append(b'\0'+bytes(c for p in pixels[y*w:(y+1)*w] for c in p))
    def chunk(t,d):return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
    return PNG_SIG+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(rows),9))+chunk(b'IEND',b'')

def _tga_bytes(w,h,pixels):
    hdr=bytearray(18);hdr[2]=2;struct.pack_into('<HH',hdr,12,w,h);hdr[16]=32;hdr[17]=0x28
    body=bytes(c for p in pixels for c in (p[2],p[1],p[0],p[3]))
    return bytes(hdr)+body

def selftest(tmp:Path)->dict:
    tmp.mkdir(parents=True,exist_ok=True);w=h=32
    px=tuple(((x*7+y*3)&255,(x*2+y*11)&255,(255-x*5)&255,255) for y in range(h) for x in range(w))
    pp=tmp/'same.png';tp=tmp/'same.tga';pp.write_bytes(_png_bytes(w,h,px));tp.write_bytes(_tga_bytes(w,h,px))
    a=encode_dds(decode_source(pp),role='color');b=encode_dds(decode_source(tp),role='color')
    if a!=b:raise AssertionError('equivalent PNG/TGA are not byte-identical')
    if len(a)!=824: # 128 + BC1 full mip chain; sub-4x4 mips each still occupy one 8-byte block
        raise AssertionError(f'32x32 full-mip DXT1 size mismatch: {len(a)}')
    # 512 contract size/header without expensive arbitrary file dependency.
    p512=tuple((80,120,200,255) for _ in range(512*512));d512=encode_dds(SourceImage(512,512,p512,'MEM'),role='color')
    if len(d512)!=174904:raise AssertionError(f'512x512 contract size mismatch: {len(d512)}')
    if struct.unpack_from('<I',d512,8)[0]!=0x000A1007 or d512[84:88]!=b'DXT1' or struct.unpack_from('<I',d512,108)[0]!=0x00401008:raise AssertionError('classic DDS header contract mismatch')
    # Normal-mip discriminator: average four significantly different normals and ensure result encodes near unit length.
    ns=((255,128,128,255),(128,255,128,255),(128,128,255,255),(128,128,255,255))
    n,_w,_h=downsample(ns,2,2,'normal');r,g,b,_=n[0];x=r/127.5-1;y=g/127.5-1;z=b/127.5-1;mag=(x*x+y*y+z*z)**0.5
    if not (0.98<=mag<=1.02):raise AssertionError(f'normal mip not normalized: {mag}')
    return {'schema':'EDF6_SOURCE_TEXTURE_V1_RECOVERED_SELFTEST','status':'PASS','png_tga_byte_identical':True,'dds_32_sha256':hashlib.sha256(a).hexdigest(),'dds_512_bytes':len(d512),'dds_512_mips':struct.unpack_from('<I',d512,28)[0],'normal_mip_length':mag}

if __name__=='__main__':
    import json,tempfile
    with tempfile.TemporaryDirectory(prefix='edf6_source_tex_') as d:print(json.dumps(selftest(Path(d)),indent=2))
