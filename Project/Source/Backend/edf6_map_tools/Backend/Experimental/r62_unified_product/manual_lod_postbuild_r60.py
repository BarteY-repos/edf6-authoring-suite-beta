from __future__ import annotations
import hashlib,struct,sys
from pathlib import Path

def _sha(b):return hashlib.sha256(b).hexdigest()
def _ws16(d,o):
    e=o
    while e+1<len(d) and d[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(d):raise ValueError('unterminated UTF16')
    return d[o:e].decode('utf-16le')
def _relstr(d,f):
    v=struct.unpack_from('<i',d,f)[0]
    return '' if v in (0,-1) else _ws16(d,f+v)

def setup(core_root:Path):
    core_root=Path(core_root);crt=core_root/'Backend/Backends/full_map_v3/CompilerRuntime'
    if str(crt) not in sys.path:sys.path.insert(0,str(crt))
    from marc_tool import parse_marc,build_marc,MarcBlock
    from rab_tool import parse_ssa_bytes,build_ssa
    from cmpl_tool import compress_literal,decompress
    from mdb_tool import MDBModel
    return parse_marc,build_marc,MarcBlock,parse_ssa_bytes,build_ssa,compress_literal,decompress,MDBModel

def patch_mapb(mapb:bytes,stem:str):
    if len(stem)!=16:raise ValueError('manual LOD requires exact 16-char stem')
    t1o,t1c,t2o,_=struct.unpack_from('<4I',mapb,0x18);stride=(t2o-t1o)//t1c if t1c else 0
    if stride!=60:raise ValueError('unsupported T1 stride')
    hits=[]
    for i in range(t1c):
        ro=t1o+i*60
        if _relstr(mapb,ro+0x0c).casefold()==(stem+'.mdx').casefold():hits.append((i,ro))
    if len(hits)!=1:raise ValueError(f'expected one T1 {stem}.mdx, got {len(hits)}')
    pool,chars=struct.unpack_from('<II',mapb,8)
    if pool+chars*2!=len(mapb):raise ValueError('MAPB string pool not terminal')
    name=stem+'_lod.mdx';raw=(name+'\0').encode('utf-16le');target=len(mapb);out=bytearray(mapb);out+=raw
    struct.pack_into('<I',out,0x0c,chars+len(raw)//2);i,ro=hits[0];struct.pack_into('<i',out,ro+0x24,target-(ro+0x24))
    if _relstr(out,ro+0x24)!=name:raise AssertionError('LOD pointer roundtrip')
    return bytes(out),{'t1_index':i,'lod_identity':name,'sha256':_sha(out)}

def patch_mac(mac:bytes,stem:str,core_root:Path):
    parse_marc,build_marc,MarcBlock,*_=setup(core_root);_h,blocks=parse_marc(mac);hits=[i for i,b in enumerate(blocks) if b.name.casefold()=='map.mapb']
    if len(hits)!=1:raise ValueError('MAC needs exactly one map.mapb')
    i=hits[0];mb,rep=patch_mapb(blocks[i].payload,stem);blocks[i]=MarcBlock(blocks[i].name,mb,blocks[i].u1,blocks[i].u2,blocks[i].u3);out=build_marc(blocks)
    return out,{'mapb':rep,'sha256':_sha(out),'bytes':len(out)}

def add_lod_model(rab:bytes,stem:str,lod_raw:bytes,core_root:Path):
    *_,parse_ssa,build_ssa,compress,decompress,MDBModel=setup(core_root)
    if lod_raw[:4]!=b'MDB0':raise ValueError('LOD model must be raw MDB0');MDBModel(lod_raw)
    p=parse_ssa(rab);types=p['types'];mi=next((i for i,x in enumerate(types) if x.casefold()=='model'),None)
    if mi is None:raise ValueError('RAB has no MODEL type')
    name=stem+'_lod.mdb';cf=name.casefold();entries=[dict(e) for e in p['entries'] if e['name'].casefold()!=cf]
    templ=next((e for e in p['entries'] if e['tidx']==mi),None)
    if templ is None:raise ValueError('RAB no model template')
    row=dict(templ);row['name']=name;row['blob']=compress(lod_raw);row['hd']=0;entries.append(row)
    out=build_ssa(entries,p['ver'],types,preserve_order=False);q=parse_ssa(out);hits=[e for e in q['entries'] if e['name'].casefold()==cf]
    if len(hits)!=1:raise AssertionError('LOD model count')
    raw=decompress(hits[0]['blob']) if hits[0]['blob'][:4]==b'CMPL' else hits[0]['blob'];MDBModel(raw)
    return out,{'lod_name':name,'lod_sha256':_sha(lod_raw),'rab_sha256':_sha(out),'entries':len(q['entries'])}
