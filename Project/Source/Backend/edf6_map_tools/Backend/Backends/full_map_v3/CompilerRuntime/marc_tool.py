"""Maintained MARC container parser/rebuilder shared by MAC and MAE tools.

EDF5 and EDF6 share the MARC envelope grammar, but measured map MAC entries use
u1=2 in EDF5 and u1=0 in EDF6.  A plain rebuild preserves source flags; target
normalization must be requested explicitly (or supplied by the owning converter).
"""
from __future__ import annotations
from dataclasses import dataclass
import struct

def align(v,n=16): return (v+n-1)&~(n-1)
def utf16z(d,off):
    if off<0 or off>=len(d): raise ValueError(f'UTF16 offset OOB {off:#x}')
    e=off
    while e+1<len(d) and d[e:e+2]!=b'\0\0': e+=2
    if e+1>=len(d): raise ValueError(f'unterminated UTF16 at {off:#x}')
    return d[off:e].decode('utf-16-le','replace')
@dataclass
class MarcBlock:
    name:str
    payload:bytes
    u1:int=0
    u2:int=0
    u3:int=0

def parse_marc(data:bytes):
    if len(data)<0x24 or data[:4]!=b'MARC': raise ValueError('not MARC')
    h=struct.unpack_from('<9I',data,0); tbl=0x14+h[5]; count=h[6]
    if tbl+count*24>len(data): raise ValueError('MARC table OOB')
    blocks=[]; spans=[]
    for i in range(count):
        eo=tbl+i*24; rel,addr,size,u1,u2,u3=struct.unpack_from('<iIIiii',data,eo)
        no=eo+rel
        if addr+size>len(data): raise ValueError(f'MARC block {i} OOB')
        name=utf16z(data,no); blocks.append(MarcBlock(name,data[addr:addr+size],u1,u2,u3)); spans.append((addr,addr+size,i))
    ordered=sorted(spans)
    for i,(a,b,ix) in enumerate(ordered):
        if a<0x24: raise ValueError(f'MARC block {ix} overlaps header')
        if i and a<ordered[i-1][1] and b>a: raise ValueError('overlapping MARC payloads')
    return h,blocks

def normalize_blocks(blocks, *, target:str|None=None, u1:int|None=None):
    """Return copied blocks with explicit target/profile flag normalization.

    `target='edf5'` means u1=2; `target='edf6'` means u1=0.  `u1=` can be used
    for a measured nonstandard profile.  With neither option, all source flags
    are preserved byte-semantically.
    """
    if target and u1 is not None:
        raise ValueError('choose either target or explicit u1, not both')
    if target:
        t=target.lower()
        if t not in {'edf5','edf6'}: raise ValueError('target must be edf5 or edf6')
        u1=2 if t=='edf5' else 0
    out=[]
    for b in blocks:
        out.append(MarcBlock(b.name,bytes(b.payload),b.u1 if u1 is None else int(u1),b.u2,b.u3))
    return out

def build_marc(blocks):
    blocks=list(blocks); payload=bytearray(); addrs=[]
    for i,b in enumerate(blocks):
        target=0x24 if i==0 else align(0x24+len(payload))
        payload += b'\0'*(target-(0x24+len(payload))); addrs.append(target); payload += bytes(b.payload)
    strtab=align(0x24+len(payload)); strings=bytearray(); name_abs={}
    for name in sorted({b.name for b in blocks}):
        name_abs[name]=strtab+len(strings); strings += name.encode('utf-16-le')+b'\0\0'
    table=align(strtab+len(strings)); entries=bytearray()
    for i,b in enumerate(blocks):
        eo=table+i*24; entries += struct.pack('<iIIiii',name_abs[b.name]-eo,addrs[i],len(b.payload),b.u1,b.u2,b.u3)
    out=bytearray(0x24); out[:4]=b'MARC'; struct.pack_into('<I',out,4,5); struct.pack_into('<I',out,8,0x24)
    struct.pack_into('<I',out,0x0c,strtab-0x24); struct.pack_into('<I',out,0x10,sum(len(b.payload) for b in blocks))
    struct.pack_into('<I',out,0x14,table-0x14); struct.pack_into('<I',out,0x18,len(blocks)); struct.pack_into('<I',out,0x1c,strtab); struct.pack_into('<I',out,0x20,len(strings)//2)
    out += payload; out += b'\0'*(strtab-len(out)); out += strings; out += b'\0'*(table-len(out)); out += entries
    return bytes(out)

if __name__ == '__main__':
    import argparse, json
    from pathlib import Path
    ap=argparse.ArgumentParser(description='Canonical MARC container inspector/rebuilder')
    sp=ap.add_subparsers(dest='cmd',required=True)
    pi=sp.add_parser('inspect'); pi.add_argument('input'); pi.add_argument('--json',action='store_true')
    pr=sp.add_parser('rebuild'); pr.add_argument('input'); pr.add_argument('output')
    g=pr.add_mutually_exclusive_group(); g.add_argument('--target',choices=['edf5','edf6'],help='normalize measured MARC u1 flags for target game'); g.add_argument('--u1',type=lambda x:int(x,0),help='explicit measured u1 value')
    a=ap.parse_args(); data=Path(a.input).read_bytes(); hdr, blocks=parse_marc(data)
    if a.cmd=='inspect':
        rows=[{'index':i,'name':b.name,'size':len(b.payload),'u1':b.u1,'u2':b.u2,'u3':b.u3} for i,b in enumerate(blocks)]
        if a.json: print(json.dumps({'header':list(hdr),'blocks':rows},indent=2))
        else:
            print(f'MARC blocks={len(blocks)} size={len(data)}')
            for r in rows: print(f"{r['index']:3} {r['size']:10} u1={r['u1']:3} {r['name']}")
    else:
        blocks=normalize_blocks(blocks,target=a.target,u1=a.u1)
        out=build_marc(blocks); Path(a.output).write_bytes(out)
        mode=f'target={a.target}' if a.target else (f'u1={a.u1}' if a.u1 is not None else 'flags=preserved')
        print(f'wrote {a.output}: {len(out)} bytes; blocks={len(blocks)}; {mode}')
