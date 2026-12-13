from __future__ import annotations
import base64, hashlib, json, shutil, struct, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
BACKENDS_ROOT=HERE.parent
FULL=BACKENDS_ROOT/'full_map_v3'
CR=FULL/'CompilerRuntime'
TOOLS=FULL/'Tools'
sys.path[:0]=[str(HERE),str(CR),str(TOOLS)]

from catalog import CATALOG, CACHE_SCHEMA
import marc_tool, mac_tool
import mapo_source_only_frozen as mapogen
from rab_tool import parse_ssa_bytes, build_ssa
from cmpl_tool import decompress
from mdb_tool import MDBModel


def sha_bytes(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def sha(p:Path)->str:return sha_bytes(Path(p).read_bytes())
def _i32(b,o):return struct.unpack_from('<i',b,o)[0]
def _u32(b,o):return struct.unpack_from('<I',b,o)[0]
def _sent(v):return v in (0,-1)

def _utf16z(b:bytes,o:int)->str:
    e=o
    while e+1<len(b) and b[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(b):raise ValueError(f'unterminated utf16 @ {o:#x}')
    return b[o:e].decode('utf-16le')

def _full_string_and_delta(b:bytes,target:int)->tuple[str,int]:
    p=target
    while p>=2 and b[p-2:p]!=b'\0\0':p-=2
    return _utf16z(b,p),(target-p)//2

def _sgo_span(mb6:bytes,t1_index:int)->tuple[int,int]:
    t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb6,0x18);stride=60
    starts=[]
    for i in range(t1c):
        ro=t1o+i*stride;v=_i32(mb6,ro+4)
        if not _sent(v):starts.append(ro+4+v)
    starts=sorted(set(starts));ro=t1o+t1_index*stride;start=ro+4+_i32(mb6,ro+4)
    if mb6[start:start+4]!=b'SGO\0':raise ValueError('selected T1 SGO target is not SGO')
    end=min([x for x in starts if x>start]+[_u32(mb6,8)])
    return start,end

def _slot_for_source_placement(mb5:bytes,mo5:bytes,t1_index:int)->tuple[int,int]:
    t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb5,0x18)
    o8,c8=struct.unpack_from('<II',mo5,8);o20,c20=struct.unpack_from('<II',mo5,0x20);o28,c28=struct.unpack_from('<II',mo5,0x28)
    stride=(o28-o20)//c20
    for i in range(t2c):
        ro=t2o+i*68;parent=ro+_i32(mb5,ro);pi=(parent-t1o)//56
        if pi!=t1_index:continue
        oo=o8+i*28;rel,n=struct.unpack_from('<iI',mo5,oo+4)
        if n<1:continue
        q=oo+rel;sr=q+_i32(mo5,q);si=(sr-o20)//stride
        if not (0<=si<c20):raise ValueError('source MAPO slot index invalid')
        return i,si
    raise ValueError(f'no source placement/slot for T1 {t1_index}')

def _extract_profile(mb5:bytes,mb6:bytes,mo5:bytes,mo6:bytes,catalog_id:str,reserved_tokens:list[str])->dict:
    c=CATALOG[catalog_id];model=c['model'];t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb6,0x18)
    names=[]
    for i in range(t1c):
        ro=t1o+i*60;v=_i32(mb6,ro+12);names.append(_utf16z(mb6,ro+12+v) if not _sent(v) else '')
    hits=[i for i,n in enumerate(names) if n.casefold()==model.casefold()]
    if len(hits)!=1:raise ValueError(f'{catalog_id}: expected one T1 {model}, got {hits}')
    ti=hits[0];t1row=bytearray(mb6[t1o+ti*60:t1o+(ti+1)*60]);ss,se=_sgo_span(mb6,ti);sgo=mb6[ss:se]
    t1_strings={}
    for off,label in ((0x0c,'model'),(0x14,'aux_14'),(0x24,'lod_model'),(0x2c,'aux_2c')):
        v=_i32(t1row,off)
        if _sent(v):t1_strings[label]=None
        else:t1_strings[label]=_utf16z(mb6,t1o+ti*60+off+v)
    expected_lod=c['stem']+'_lod.mdx'
    if t1_strings['lod_model'].casefold()!=expected_lod.casefold():
        raise ValueError(f'{catalog_id}: T1+0x24 must resolve to {expected_lod!r}, got {t1_strings["lod_model"]!r}')
    # source placement gives the exact native T2 non-transform profile and MAPO slot identity.
    src_t2,si=_slot_for_source_placement(mb5,mo5,ti)
    row5_t2o=struct.unpack_from('<I',mb5,0x20)[0];row6_t2o=struct.unpack_from('<I',mb6,0x20)[0]
    # structural conversion preserves ordinal, so donor T2 index is identical.
    t2row=bytearray(mb6[row6_t2o+src_t2*72:row6_t2o+(src_t2+1)*72])
    # converted MAPO slot index remains identical to source.
    sloto,slotc=struct.unpack_from('<II',mo6,0x20);refo,refc=struct.unpack_from('<II',mo6,0x28);stride=(refo-sloto)//slotc
    slotrow=bytearray(mo6[sloto+si*stride:sloto+(si+1)*stride])
    slot_strings={}
    for off,label in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
        v=_i32(slotrow,off)
        if _sent(v):slot_strings[label]=None
        else:
            full,delta=_full_string_and_delta(mo6,sloto+si*stride+off+v);slot_strings[label]={'full':full,'delta_chars':delta}
    return {
        'catalog_id':catalog_id,'display_name':c['display_name'],'model':model,'stem':c['stem'],'collision_group':c['collision_group'],
        't1_index':ti,'source_t2_index':src_t2,'source_slot_index':si,
        't1_row_b64':base64.b64encode(t1row).decode(),'t1_sgo_b64':base64.b64encode(sgo).decode(),'t1_strings':t1_strings,
        't2_row_b64':base64.b64encode(t2row).decode(),'mapo_slot_row_b64':base64.b64encode(slotrow).decode(),'mapo_slot_strings':slot_strings,
        'reserved_source_tokens_sha256':sha_bytes(b''.join(bytes.fromhex(x) for x in reserved_tokens)),
    }

def _compact_native_rab(source_rab:Path,out:Path)->dict:
    rp=parse_ssa_bytes(source_rab.read_bytes());types=rp['types'];selected_models=[]
    for cid,c in CATALOG.items():
        stem=c['stem'].casefold()
        for e in rp['entries']:
            if types[e['tidx']].casefold()=='model' and e['name'].casefold().startswith(stem) and e['name'].casefold().endswith('.mdb'):
                selected_models.append(e)
    # exact unique models in original RAB order
    seen=set();models=[]
    for e in selected_models:
        k=e['name'].casefold()
        if k not in seen:seen.add(k);models.append(e)
    textures=set()
    for e in models:
        raw=decompress(e['blob']) if e['blob'][:4]==b'CMPL' else e['blob'];m=MDBModel(raw)
        for t in m.textures:textures.add(t['filename'].casefold())
    want=set(textures)
    want.update(n[:-4]+'.lod.dds' for n in textures if n.endswith('.dds'))
    tex_entries=[e for e in rp['entries'] if types[e['tidx']].casefold() in ('texture','hd-texture') and e['name'].casefold() in want]
    found={e['name'].casefold() for e in tex_entries};missing=sorted(want-found)
    if missing:raise ValueError(f'native RAB closure missing {missing}')
    entries=tex_entries+models
    # Canonical type block order used by current full-map backend: TEXTURE, HD-TEXTURE, MODEL.
    phase={'texture':0,'hd-texture':1,'model':2};entries=sorted(entries,key=lambda e:(phase[types[e['tidx']].casefold()],e['name'].casefold()))
    blob=build_ssa(entries,rp['ver'],rp['types'],preserve_order=True);out.write_bytes(blob)
    return {'entries':len(entries),'models':len(models),'textures':len(tex_entries),'unique_texture_identities':len(textures),'names':[e['name'] for e in entries],'bytes':len(blob),'sha256':sha_bytes(blob)}

def build_cache(source_mac:Path,source_mad:Path,source_rab:Path,outdir:Path)->dict:
    source_mac=Path(source_mac).resolve();source_mad=Path(source_mad).resolve();source_rab=Path(source_rab).resolve();outdir=Path(outdir).resolve();outdir.mkdir(parents=True,exist_ok=True)
    _h,blocks=marc_tool.parse_marc(source_mac.read_bytes());mb5=next(b.payload for b in blocks if b.name=='map.mapb');mo5=next(b.payload for b in blocks if b.name=='map.mapo')
    mb6=mac_tool.convert_mapb_structural(mb5);mo6,mrep=mapogen.build(mo5,mb5,source_mad)
    t2o,t2c=struct.unpack_from('<II',mb6,0x20);reserved=[]
    for i in range(t2c):reserved.append(mb6[t2o+i*72+0x34:t2o+i*72+0x44].hex())
    if len(set(reserved))!=len(reserved):raise ValueError('source native T2 identity token census is not unique')
    profiles={cid:_extract_profile(mb5,mb6,mo5,mo6,cid,reserved) for cid in CATALOG}
    # Keep source MAD only in the user-local cache. The distributable addon never embeds it.
    cache_mad=outdir/'source_collision.edf5.mad';shutil.copy2(source_mad,cache_mad)
    rabrep=_compact_native_rab(source_rab,outdir/'native_resources.rab')
    rep={
      'schema':CACHE_SCHEMA,'status':'PASS','source_family':'DESERT508','content_policy':'USER_LOCAL_DERIVED_CACHE__DO_NOT_DISTRIBUTE_NATIVE_PAYLOAD',
      'sources':{'mac':{'sha256':sha(source_mac),'bytes':source_mac.stat().st_size},'mad':{'sha256':sha(source_mad),'bytes':source_mad.stat().st_size},'rab':{'sha256':sha(source_rab),'bytes':source_rab.stat().st_size}},
      'profiles':profiles,'reserved_native_t2_tokens':reserved,'source_mapo_report':mrep,'native_rab':rabrep,
      'files':{'source_collision':'source_collision.edf5.mad','native_resources':'native_resources.rab'}
    }
    (outdir/'NATIVE_PROP_CACHE.json').write_text(json.dumps(rep,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    return rep

def load_cache(cache_dir:Path)->dict:
    cache_dir=Path(cache_dir);p=cache_dir/'NATIVE_PROP_CACHE.json'
    if not p.is_file():raise FileNotFoundError(f'native prop cache manifest missing: {p}')
    x=json.loads(p.read_text(encoding='utf-8'))
    if x.get('schema')!=CACHE_SCHEMA or x.get('status')!='PASS':raise ValueError('invalid native prop cache manifest')
    for cid in CATALOG:
        if cid not in x.get('profiles',{}):raise ValueError(f'native prop cache lacks {cid}')
    files=x.get('files',{})
    for k,n in files.items():
        if not (cache_dir/n).is_file():raise FileNotFoundError(f'native prop cache file missing: {n}')
    native_path=cache_dir/files.get('native_resources','native_resources.rab')
    nr=x.get('native_rab') or {}
    if nr:
        if int(nr.get('bytes',-1))!=native_path.stat().st_size or str(nr.get('sha256','')).lower()!=sha(native_path):
            raise ValueError('native prop cache native_resources.rab size/SHA-256 mismatch')
    collision_path=cache_dir/files.get('source_collision','source_collision.edf5.mad')
    srcmad=(x.get('sources') or {}).get('mad') or {}
    if srcmad:
        if int(srcmad.get('bytes',-1))!=collision_path.stat().st_size or str(srcmad.get('sha256','')).lower()!=sha(collision_path):
            raise ValueError('native prop cache source_collision.edf5.mad size/SHA-256 mismatch')
    return x
