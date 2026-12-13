from __future__ import annotations

import hashlib
import json
import shutil
import struct
import sys
import tempfile
from pathlib import Path

HERE=Path(__file__).resolve().parent
CR=HERE.parent/'full_map_v3'/'CompilerRuntime'
sys.path[:0]=[str(HERE),str(CR)]

import marc_tool
from cmpl_tool import decompress
from mdb_tool import MDBModel
from rab_tool import parse_ssa_bytes, build_ssa
from havok2020_serializer import load_mad_payload
from tagreader2015 import TagReader
from map_author_compiler import typ_size

from havok_merge import canonical_record_hash
from mad_import import import_native_bodies
from native_mapo_templates import LazyP58Dict, _mapb_shape, extract_profile
from system_tables import _system_info

CACHE_SCHEMA='EDF6_NATIVE_PROP_CACHE_V2'


def sha_bytes(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def sha(path:Path)->str:return sha_bytes(Path(path).read_bytes())

def _item_raw(r,idx:int)->bytes:
    it=r.items[idx];o=r.dataStart+it.offset
    return bytes(r.d[o:o+typ_size(it.typ)*it.count])

def _body_rows(r)->tuple[int,list[bytes],list[str]]:
    sy=_system_info(r);bi=sy['body_array'];it=r.items[bi];stride=typ_size(it.typ)
    if stride!=160:raise ValueError(f'body stride {stride} !=160')
    raw=_item_raw(r,bi);rows=[raw[i*stride:(i+1)*stride] for i in range(it.count)];names=[]
    for row in rows:
        ni=struct.unpack_from('<I',row,20)[0]
        if not ni:names.append('');continue
        nr=_item_raw(r,ni);names.append(nr.split(b'\0',1)[0].decode('utf-8','replace'))
    return bi,rows,names

def _body_registry_hkt(body_name:str)->str|None:
    # EDF6 registers a MAD body under <body-prefix>.hkt, where body-prefix is
    # the identity before the first dot. This is the same runtime identity
    # convergence used by the source-owned/FMEP collision path.
    n=str(body_name)
    if not n or '.' not in n:return None
    return n.split('.',1)[0]+'.hkt'

def _resolve_body_binding_indices(names:list[str],profile:dict)->list[tuple[int,str,str]]:
    """Resolve primary + destruction bodies from exact MAPO/MAD identities.

    Primary collision is bound by the slot's exact `hkt` registry identity.
    Destruction/detached collision is bound by exact p58 group+piece identity.
    No asset-name heuristic or stem catalog rule participates.
    """
    by_name={}
    by_hkt={}
    by_compound={}
    for i,n in enumerate(names):
        by_name.setdefault(n.casefold(),[]).append(i)
        h=_body_registry_hkt(n)
        if h:by_hkt.setdefault(h.casefold(),[]).append(i)
        # Sandlot sometimes stores destruction bodies as:
        # GROUP.GROUP_COL|PIECE or GROUP.GROUP|PIECE instead of GROUP.PIECE.
        # Only this EXACT grammar may be admitted, never a stem/suffix heuristic.
        if '.' in n and '|' in n:
            group, tail=n.split('.',1)
            container, separator, piece=tail.partition('|')
            if (separator and piece and
                    container.casefold() in (group.casefold(),group.casefold()+'_col')):
                by_compound.setdefault((group.casefold(),piece.casefold()),[]).append(i)
    out=[];seen=set()
    # One profile may expose multiple slots. Admit every body whose native MAD
    # registry identity exactly matches the slot's primary HKT identity.
    for slot in profile.get('slots',[]):
        rec=slot.get('strings',{}).get('hkt')
        if not rec:continue
        hkt=str(rec['full'])
        hits=by_hkt.get(hkt.casefold(),[])
        if not hits:raise ValueError(f'no MAD primary body registered for exact slot HKT {hkt!r}')
        for i in hits:
            if i not in seen:
                seen.add(i);out.append((i,'primary_hkt',hkt))
    # p58 is authoritative for detachable/destruction piece identities.
    for g in profile['p58_groups']:
        group=g['name'][:-4] if g['name'].casefold().endswith('.hkt') else g['name']
        for piece in g['pieces']:
            identity=group+'.'+str(piece['name'])
            hits=by_name.get(identity.casefold(),[])
            if not hits:
                hits=by_compound.get((group.casefold(),str(piece['name']).casefold()),[])
            if len(hits)!=1:
                raise ValueError(f'no unique MAD body for exact p58 piece identity {identity!r}: {hits}')
            i=hits[0]
            if i not in seen:
                seen.add(i);out.append((i,'p58_piece',g['name']))
    t1_model=str((profile.get('t1') or {}).get('strings',{}).get('model') or '')
    is_tree=t1_model.casefold().endswith('.trb')
    if is_tree and not out:
        stem=Path(t1_model).stem.casefold()
        candidates=[stem+'_kabu']
        if stem.endswith('_dai'):
            candidates.append(stem[:-4]+'_kabu')
        for cand in candidates:
            prefix=cand+'.'
            for i,n in enumerate(names):
                if n.casefold().startswith(prefix) and i not in seen:
                    seen.add(i);out.append((i,'trb_stump',cand+'.hkt'))
        return out
    if not out:
        if any(s.get('strings',{}).get('hkt') or s.get('strings',{}).get('hk_hkt') for s in profile.get('slots',[])):
            raise ValueError('profile resolves no native physics bodies')
        # Render-only distant buildings (e.g. enkeibld with hkt=None on all slots) legitimately lack MAD bodies.
    return out

def _resolve_profile_bodies(r,profile:dict)->list[dict]:
    _bi,rows,names=_body_rows(r);out=[]
    for i,role,binding in _resolve_body_binding_indices(names,profile):
        row=rows[i]
        out.append({'source_body_index':i,'identity':names[i],'binding_role':role,'binding_identity':binding,
                    'record_sha256':sha_bytes(row),'material_id':struct.unpack_from('<H',row,16)[0],
                    'quality_id':row[18],'motion_type':row[32],
                    'motion_properties_id':struct.unpack_from('<H',row,124)[0]})
    return out

def _system_record_identities(r,bodies:list[dict])->dict:
    if not bodies:
        return {'material':[],'motion':[],'quality':[],'quality_library_sha256':None}
    sy=_system_info(r);ma=sy['material_array'];mo=sy['motion_array']
    mids=sorted({x['material_id'] for x in bodies}); qids=sorted({x['quality_id'] for x in bodies});mpids=sorted({x['motion_properties_id'] for x in bodies if x['motion_type']==2})
    def recs(item,ids):
        it=r.items[item];stride=typ_size(it.typ);raw=_item_raw(r,item);out=[]
        for i in ids:
            if not 0<=i<it.count:raise ValueError(f'system record {i} OOB/{it.count}')
            row=raw[i*stride:(i+1)*stride]
            out.append({'source_id':i,'raw_sha256':sha_bytes(row),'semantic_sha256':canonical_record_hash(r,it.typ,row)})
        return out
    qitem=next(i for i,it in enumerate(r.items) if i and it.typ and it.typ.name=='hknpBodyQualityLibrary' and it.count==1)
    qraw=_item_raw(r,qitem);qstride=len(qraw)//32
    return {'material':recs(ma,mids),'motion':recs(mo,mpids),
            'quality':[{'source_id':i,'raw_sha256':sha_bytes(qraw[i*qstride:(i+1)*qstride])} for i in qids],
            'quality_library_sha256':sha_bytes(qraw)}

def _collect_mdb_dependencies(rp:dict,by:dict[str,dict],want:list[str],mdb_name:str,*,require_lod:bool=True)->None:
    e=by.get(mdb_name.casefold())
    if e is None:raise ValueError(f'RAB lacks {mdb_name}')
    if e['name'].casefold() not in {x.casefold() for x in want}:want.append(e['name'])
    raw=decompress(e['blob']) if e['blob'][:4]==b'CMPL' else e['blob'];m=MDBModel(raw)
    for t in m.textures:
        n=str(t['filename']);te=by.get(n.casefold())
        if te is None:raise ValueError(f'RAB lacks texture {n}')
        if te['name'].casefold() not in {x.casefold() for x in want}:want.append(te['name'])
        if n.casefold().endswith('.dds'):
            lod=n[:-4]+'.lod.dds';le=by.get(lod.casefold())
            if le is not None:
                if le['name'].casefold() not in {x.casefold() for x in want}:want.append(le['name'])
            elif require_lod:
                raise ValueError(f'RAB lacks LOD texture {lod}')


def _resource_closure(rp:dict,t1_strings:dict,slots:list[dict]|None=None)->list[dict]:
    types=rp['types'];by={e['name'].casefold():e for e in rp['entries']};want=[]
    t1_model=str(t1_strings.get('model') or '')
    is_mosb=t1_model.casefold().endswith('.mosb')
    is_trb=t1_model.casefold().endswith('.trb')
    for role in ('model','aux_14','lod_model','aux_2c'):
        ref=t1_strings.get(role)
        if not ref:continue
        rlow=ref.casefold()
        if rlow.endswith('.mdx'):
            _collect_mdb_dependencies(rp,by,want,ref[:-4]+'.mdb',require_lod=True)
        elif rlow.endswith('.mosb'):
            # .mosb structure models resolve their render/destruction .mdb assets from MAPO slots below.
            continue
        elif rlow.endswith('.trb'):
            stem=Path(ref).stem
            mdb_stem = stem[:-4] if (stem.casefold().endswith('_dai') and (stem+'.mdb').casefold() not in by and (stem[:-4]+'.mdb').casefold() in by) else stem
            _collect_mdb_dependencies(rp,by,want,mdb_stem+'.mdb',require_lod=False)
            if (mdb_stem+'_kabu.mdb').casefold() in by:
                _collect_mdb_dependencies(rp,by,want,mdb_stem+'_kabu.mdb',require_lod=False)
            for cand_tex in (stem+'_lod.dds', (stem[:-4]+'_lod.dds' if stem.casefold().endswith('_dai') else '')):
                if cand_tex and cand_tex.casefold() in by:
                    te=by[cand_tex.casefold()]
                    if te['name'].casefold() not in {x.casefold() for x in want}:want.append(te['name'])
        elif rlow.endswith('.mdb'):
            _collect_mdb_dependencies(rp,by,want,ref,require_lod=not is_trb)
        elif rlow.endswith('.dds'):
            te=by.get(rlow)
            if te is not None and te['name'].casefold() not in {x.casefold() for x in want}:want.append(te['name'])
        else:
            raise ValueError(f'unsupported T1 resource {ref!r}')
    if is_mosb or slots:
        for slot in (slots or []):
            sstr=slot.get('strings') or {}
            mdb_rec=sstr.get('mdb')
            if mdb_rec and mdb_rec.get('full'):
                _collect_mdb_dependencies(rp,by,want,str(mdb_rec['full']),require_lod=True)
            hk_rec=sstr.get('hk_mdb')
            if hk_rec and hk_rec.get('full'):
                hk_name=str(hk_rec['full'])
                if hk_name.casefold() in by:
                    _collect_mdb_dependencies(rp,by,want,hk_name,require_lod=False)
    rows=[]
    for n in want:
        e=by[n.casefold()]
        rows.append({'name':e['name'],'type':types[e['tidx']],'tidx':e['tidx'],'blob_sha256':sha_bytes(e['blob']),'blob_bytes':len(e['blob'])})
    return rows

def _compact_rab(rp:dict,resource_names:set[str],out:Path)->dict:
    types=rp['types'];wanted={x.casefold() for x in resource_names};entries=[dict(e) for e in rp['entries'] if e['name'].casefold() in wanted]
    if len(entries)!=len(wanted):
        got={e['name'].casefold() for e in entries};raise ValueError(f'RAB subset missing {sorted(wanted-got)}')
    # Reproduce current Map Tools canonical resource phase ordering.
    phase={'texture':0,'hd-texture':1,'model':2}
    entries.sort(key=lambda e:(phase[types[e['tidx']].casefold()],e['name'].casefold()))
    blob=build_ssa(entries,rp['ver'],types,preserve_order=True);out.write_bytes(blob)
    return {'entries':len(entries),'bytes':len(blob),'sha256':sha_bytes(blob),'resource_names':[e['name'] for e in entries]}

def _reserved_tokens(mapb:bytes)->list[str]:
    _t1o,_t1c,t2o,t2c,_t1s,_t2s=_mapb_shape(mapb)
    toks=[bytes(mapb[t2o+i*72+0x34:t2o+i*72+0x44]) for i in range(t2c)]
    if any(len(x)!=16 for x in toks) or len(toks)!=len(set(toks)):raise ValueError('native T2 token census not unique')
    return [x.hex() for x in toks]

def build_cache(*,source_mac:Path,source_mad:Path,source_rab:Path,t1_indices:list[int],outdir:Path,authored_base_mad:Path|None=None,source_virtual_path:str='MAP/UNKNOWN.MAC',allow_variant_selection:bool=False)->dict:
    source_mac=Path(source_mac).resolve();source_mad=Path(source_mad).resolve();source_rab=Path(source_rab).resolve();outdir=Path(outdir).resolve();outdir.mkdir(parents=True,exist_ok=True)
    _h,blocks=marc_tool.parse_marc(source_mac.read_bytes());bn={b.name.casefold():b.payload for b in blocks};mapb=bn['map.mapb'];mapo=bn['map.mapo']
    nr=TagReader(load_mad_payload(source_mad));rp=parse_ssa_bytes(source_rab.read_bytes())
    profiles={};union_resources=set();union_bodies=[];lazy_p58=LazyP58Dict(mapo)
    for ti in t1_indices:
        p=extract_profile(mapb,mapo,t1_index=int(ti),allow_variant_selection=allow_variant_selection,variant_sample_limit=(16 if allow_variant_selection else None),precomputed_p58=lazy_p58);bodies=_resolve_profile_bodies(nr,p);sysids=_system_record_identities(nr,bodies);resources=_resource_closure(rp,p['t1']['strings'],slots=p.get('slots'))
        for x in resources:union_resources.add(x['name'])
        for x in bodies:
            if x['source_body_index'] not in union_bodies:union_bodies.append(x['source_body_index'])
        pid=f't1_{ti:04d}_{p["profile_template_sha256"][:12]}'
        profiles[pid]={**p,'profile_id':pid,'display_model':p['t1']['strings'].get('model'),'native_bodies':bodies,'system_record_identities':sysids,'rab_resources':resources}
    compact=_compact_rab(rp,union_resources,outdir/'native_resources.rab')
    cache_mad=outdir/'source_collision.edf6.mad';shutil.copy2(source_mad,cache_mad)
    remap=None
    if authored_base_mad is not None and union_bodies:
        with tempfile.TemporaryDirectory(prefix='edf6_native_cache_v2_') as td:
            tmp=Path(td)/'proof.mad';irep=import_native_bodies(authored_mad=Path(authored_base_mad),native_mad=source_mad,source_body_indices=union_bodies,out=tmp)
        st=irep['system_tables']
        remap={'authored_base_sha256':sha(Path(authored_base_mad)),'union_source_body_indices':union_bodies,
               'remap':st['remap'],'material':st['material'],'motion':st['motion'],'quality':st['quality'],
               'material_pool':st['material_pool'],'motion_pool':st['motion_pool']}
    toks=_reserved_tokens(mapb)
    rep={'schema':CACHE_SCHEMA,'status':'PASS_OFFLINE_CACHE_V2','content_policy':'USER_LOCAL_DERIVED_NATIVE_EDF6_CACHE__DO_NOT_DISTRIBUTE_NATIVE_PAYLOAD',
         'source_virtual_path':source_virtual_path.replace('\\','/'),
         'sources':{'mac':{'sha256':sha(source_mac),'bytes':source_mac.stat().st_size},'mad':{'sha256':sha(source_mad),'bytes':source_mad.stat().st_size},'rab':{'sha256':sha(source_rab),'bytes':source_rab.stat().st_size},
                    'mapb':{'sha256':sha_bytes(mapb),'bytes':len(mapb)},'mapo':{'sha256':sha_bytes(mapo),'bytes':len(mapo)}},
         'profiles':profiles,'profile_ids':list(profiles),'reserved_native_t2_tokens':toks,'reserved_native_t2_tokens_sha256':sha_bytes(b''.join(bytes.fromhex(x) for x in toks)),
         'union':{'profile_count':len(profiles),'native_body_indices':union_bodies,'native_body_count':len(union_bodies),'rab':compact},
         'canonical_authored_remap':remap,
         'files':{'source_collision':'source_collision.edf6.mad','native_resources':'native_resources.rab'}}
    (outdir/'NATIVE_PROP_CACHE_V2.json').write_text(json.dumps(rep,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    return rep

def load_cache(cache_dir:Path)->dict:
    cache_dir=Path(cache_dir);p=cache_dir/'NATIVE_PROP_CACHE_V2.json';x=json.loads(p.read_text(encoding='utf-8'))
    if x.get('schema')!=CACHE_SCHEMA or x.get('status')!='PASS_OFFLINE_CACHE_V2':raise ValueError('invalid native V2 cache manifest')
    for k,n in x.get('files',{}).items():
        q=cache_dir/n
        if not q.is_file():raise FileNotFoundError(q)
    nr=x['union']['rab'];q=cache_dir/x['files']['native_resources']
    if q.stat().st_size!=nr['bytes'] or sha(q)!=nr['sha256']:raise ValueError('native V2 RAB cache integrity mismatch')
    q=cache_dir/x['files']['source_collision'];sr=x['sources']['mad']
    if q.stat().st_size!=sr['bytes'] or sha(q)!=sr['sha256']:raise ValueError('native V2 MAD cache integrity mismatch')
    for rel, rec in (x.get('source_collisions') or {}).items():
        cq = cache_dir / rel
        if not cq.is_file():
            raise FileNotFoundError(cq)
        if cq.stat().st_size != int(rec['bytes']) or sha(cq) != rec['sha256']:
            raise ValueError(f'native V2 multi-map MAD cache integrity mismatch: {rel}')
    return x
