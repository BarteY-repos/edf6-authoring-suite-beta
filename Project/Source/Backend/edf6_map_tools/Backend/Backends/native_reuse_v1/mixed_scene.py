from __future__ import annotations
import base64, hashlib, json, math, struct, sys, tempfile
from collections import OrderedDict
from pathlib import Path

HERE=Path(__file__).resolve().parent
BACKENDS_ROOT=HERE.parent
FULL=BACKENDS_ROOT/'full_map_v3'; CR=FULL/'CompilerRuntime'; V3T=FULL/'Tools'
sys.path[:0]=[str(HERE),str(CR),str(V3T)]

from catalog import CATALOG
from native_cache import load_cache, sha_bytes
import V3GenericBackend as v3
import V2Core as v2core
import mapo_source_only_frozen as mapogen
from mapo_source_only_frozen import PlacementBinding
from rab_tool import parse_ssa_bytes, build_ssa
from cmpl_tool import decompress
from mdb_tool import MDBModel
from map_author_compiler import typ_size
from source_mesh import SourceMesh, extract_mopp_child, static_compound_instance_refs, extract_storage_extended_mesh
from source_collision import list_child_items
from compact_list_serializer import serialize_compact_list_shape
from mesh_compound_serializer import serialize_source_mesh, serialize_mesh_compound_streaming
from shape_metadata import body_identity
from scene_serializer import allocate_scene_scaffold, bind_material_palettes, finalize_scene
from havok2020_serializer import build_payload2, build_marc
from edf6_type_writer import build_type_section
import build_r4_custom_mad as r4mad


def _i32(b,o):return struct.unpack_from('<i',b,o)[0]
def _u32(b,o):return struct.unpack_from('<I',b,o)[0]
def _put_rel(b,f,target):struct.pack_into('<i',b,f,target-f)
def _align_mod(x,mod,a=16):return x+((mod-x)%a)
def _ws16(b,o):
    e=o
    while e+1<len(b) and b[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(b):raise ValueError('unterminated utf16')
    return b[o:e].decode('utf-16le')

def _decode64(s):return base64.b64decode(s.encode('ascii'))
def _cf(s):return str(s).casefold()

def _native_profile(cache:dict,cid:str)->dict:
    if cid not in CATALOG:raise ValueError(f'unknown native catalog id {cid!r}')
    try:return cache['profiles'][cid]
    except KeyError:raise ValueError(f'native cache lacks profile {cid!r}')

def _token(project_id:str,instance_id:str,cid:str,reserved:set[bytes],used:set[bytes])->bytes:
    # Deterministic unique per-native-placement token. R16A FIX2 established 16-byte
    # uniqueness as a runtime-critical native-instance invariant.
    for counter in range(1_000_000):
        h=hashlib.sha256(f'EDF6_MAPTOOLS_NATIVE_T2_V1\0{project_id}\0{instance_id}\0{cid}\0{counter}'.encode()).digest()[:16]
        if h not in reserved and h not in used:
            used.add(h);return h
    raise ValueError('could not allocate unique native T2 token')

def build_mapb_mixed(base:bytes,assets:list[dict],instances:list[dict],cache:dict,project_id:str)->tuple[bytes,dict]:
    t1o,t1c,t2o,t2c,t1s,t2s=v3._profile_base_mapb_shape(base)
    old_table_end=t2o+t2c*t2s
    old_sgo_starts=[v3.reltarget_field(base,t1o+i*t1s+4) for i in range(t1c)]
    old_live=min(old_sgo_starts);old_pool=v3.u32(base,8)
    authored_sgo_len=old_sgo_starts[1]-old_sgo_starts[0]
    authored_sgo=bytearray(base[old_live:old_live+authored_sgo_len]);old_model=v3.relstr_field(base,t1o+12);old_stem=old_model[:-4]
    pat=old_model.encode('utf-16le');hits=[];q=0
    while True:
        j=authored_sgo.find(pat,q)
        if j<0:break
        hits.append(j);q=j+2
    if len(hits)!=1:raise ValueError('authored profile SGO identity occurrence mismatch')
    global_region=base[old_table_end:old_live]
    M=len(assets);N=len(instances);new_t2o=t1o+M*60;new_table_end=new_t2o+N*72
    new_global=_align_mod(new_table_end,old_table_end%16,16);delta_global=new_global-old_table_end;new_live=old_live+delta_global
    # Build exact per-asset SGO payloads first; variable lengths are supported.
    sgos=[]
    for a in assets:
        if a['backend']=='native_reuse_v1':
            sgos.append(_decode64(_native_profile(cache,a['catalog_id'])['t1_sgo_b64']))
        else:
            stem=a['stem']
            if len(stem)!=len(old_stem):raise ValueError(f'authored stem {stem!r} violates current fixed-width profile')
            z=bytearray(authored_sgo);z[hits[0]:hits[0]+len(pat)]=(stem+'.mdx').encode('utf-16le');sgos.append(bytes(z))
    sgo_pos=[];cur=new_live
    for s in sgos:sgo_pos.append(cur);cur+=len(s)
    new_pool=cur
    # String pool includes global scaffold names plus every semantic T1 string target.
    names=['elec_wire_default.elec','ig_grassdens2small']
    for a in assets:
        if a['backend']=='native_reuse_v1':
            p=_native_profile(cache,a['catalog_id'])
            for k in ('model','aux_14','lod_model','aux_2c'):
                n=p['t1_strings'].get(k)
                if n and n not in names:names.append(n)
        else:
            n=a['stem']+'.mdx'
            if n not in names:names.append(n)
    pool=bytearray();pool_pos={}
    for n in names:
        pool_pos[n]=new_pool+len(pool);pool+=(n+'\0').encode('utf-16le')
    hdr=bytearray(base[:t1o]);struct.pack_into('<I',hdr,8,new_pool);struct.pack_into('<I',hdr,0x0c,len(pool)//2);struct.pack_into('<4I',hdr,0x18,t1o,M,new_t2o,N)
    for f in (0x70,0x78,0x7c,0x88):_put_rel(hdr,f,v3.reltarget_field(base,f)+delta_global)
    # T1 rows: authored stays byte/profile-compatible; native row preserves exact scalar profile
    # and rehomes all known rel32 dependencies, especially the V2.2-FIX1 +0x24 LOD identity.
    rows=bytearray();row0=bytearray(base[t1o:t1o+60]);native_details=[]
    for i,a in enumerate(assets):
        gb=t1o+i*60
        if a['backend']=='native_reuse_v1':
            p=_native_profile(cache,a['catalog_id']);row=bytearray(_decode64(p['t1_row_b64']))
            if len(row)!=60:raise ValueError('native T1 row size !=60')
            for off,key in ((4,None),(0x0c,'model'),(0x14,'aux_14'),(0x24,'lod_model'),(0x2c,'aux_2c')):
                if off==4:_put_rel(row,off,sgo_pos[i]-gb)  # row-local field offset below is corrected next line
                else:
                    val=_i32(row,off);name=p['t1_strings'].get(key)
                    if val in (0,-1) or not name:struct.pack_into('<i',row,off,val if val in (0,-1) else 0)
                    else:struct.pack_into('<i',row,off,pool_pos[name]-(gb+off))
            # _put_rel above was relative to row bytearray, not global address.
            struct.pack_into('<i',row,4,sgo_pos[i]-(gb+4))
            lod=p['t1_strings']['lod_model'];actual=pool_pos[lod]
            native_details.append({'asset_id':a['id'],'catalog_id':a['catalog_id'],'t1_index':i,'lod_model':lod,'lod_target':actual})
        else:
            row=bytearray(row0);struct.pack_into('<i',row,4,sgo_pos[i]-(gb+4));struct.pack_into('<i',row,12,pool_pos[a['stem']+'.mdx']-(gb+12))
        rows+=row
    # T2 profiles and tokens.
    aidx={a['id']:i for i,a in enumerate(assets)};t2=bytearray();reserved={bytes.fromhex(x) for x in cache.get('reserved_native_t2_tokens',[])};used=set();tokens=[]
    authored_t=bytearray(base[t2o:t2o+72])
    for ins in instances:
        ai=aidx[ins['asset']];a=assets[ai];gb=new_t2o+len(t2)
        if a['backend']=='native_reuse_v1':
            p=_native_profile(cache,a['catalog_id']);row=bytearray(_decode64(p['t2_row_b64']))
        else:row=bytearray(authored_t)
        struct.pack_into('<i',row,0,(t1o+ai*60)-gb);struct.pack_into('<6f',row,4,*ins['position'],*ins.get('rotation_deg',[0,0,0]))
        if a['backend']=='native_reuse_v1':
            tok=_token(project_id,ins['id'],a['catalog_id'],reserved,used);row[0x34:0x44]=tok;tokens.append({'instance':ins['id'],'token':tok.hex()})
        t2+=row
    out=bytearray(hdr+rows+t2+b'\0'*(new_global-new_table_end)+global_region+b''.join(sgos)+pool)
    # Rehome two known global scaffold pool pointers.
    old_targets={};cur0=old_pool
    for _ in range(2):
        n=_ws16(base,cur0);old_targets[cur0]=n;cur0+=len((n+'\0').encode('utf-16le'))
    hit=[]
    for off in range(old_table_end,old_live,4):
        t=off+_i32(base,off)
        if t in old_targets:
            nf=off+delta_global;_put_rel(out,nf,pool_pos[old_targets[t]]);hit.append(old_targets[t])
    if sorted(hit)!=sorted(old_targets.values()):raise ValueError('global MAPB pool pointer closure mismatch')
    # Explicit validation of all native +0x24 pointers.
    for d in native_details:
        ro=t1o+d['t1_index']*60;target=ro+0x24+_i32(out,ro+0x24);got=_ws16(out,target)
        if got!=d['lod_model']:raise ValueError(f'native T1+0x24 failed for {d["asset_id"]}: {got!r}')
    return bytes(out),{'t1_count':M,'t2_count':N,'native_instances':len(tokens),'native_tokens':tokens,'native_t1':native_details,'sha256':sha_bytes(out),'bytes':len(out)}

def _base_shared_target(base:bytes)->int:
    sloto,slotc=struct.unpack_from('<II',base,0x20);refo,refc=struct.unpack_from('<II',base,0x28);stride=(refo-sloto)//slotc
    ro=sloto;v=_i32(base,ro+0x0c)
    if v in (0,-1):raise ValueError('base MAPO slot lacks shared target')
    return ro+0x0c+v

def _load_native_groups(cache_dir:Path,cache:dict,needed:list[str]):
    src=cache_dir/cache['files']['source_collision'];groups=mapogen.extract_compact_groups(src)
    missing=[g for g in needed if g not in groups]
    if missing:raise ValueError(f'native collision groups missing from cache source MAD: {missing}')
    return OrderedDict((g,groups[g]) for g in needed)

def build_mapo_mixed(base:bytes,assets:list[dict],instances:list[dict],cache_dir:Path,cache:dict)->tuple[bytes,dict]:
    if base[:4]!=b'MAPO':raise ValueError('profile mapo not MAPO')
    objo,objc=struct.unpack_from('<II',base,8);sloto,slotc=struct.unpack_from('<II',base,0x20);refo,refc=struct.unpack_from('<II',base,0x28);stro,strc=struct.unpack_from('<II',base,0x48)
    if (slotc,refc,objc)!=(3,3,3):raise ValueError('canonical clean MAPO profile expected 3/3/3')
    stride=(refo-sloto)//slotc
    if stride!=60:raise ValueError('MAPO slot stride !=60')
    gap=base[objo+objc*28:stro];M=len(assets);N=len(instances);new_refo=sloto+M*60;new_objo=new_refo+M*4;new_stro=new_objo+N*28+len(gap);shared=_base_shared_target(base)
    # Build string pool and remember full-name positions. Native pointers intentionally target
    # suffixes inside full strings; exact per-field deltas are preserved from the cache profile.
    strings=bytearray();spos={}
    def add_name(n):
        if n not in spos:spos[n]=new_stro+len(strings);strings.extend((n+'\0').encode('utf-16le'))
    for a in assets:
        if a['backend']=='native_reuse_v1':
            p=_native_profile(cache,a['catalog_id'])
            for v in p['mapo_slot_strings'].values():
                if v:add_name(v['full'])
        else:
            for n in (a['stem']+'.hkt',a['stem']+'.mdb',a['stem']+'_hk.mdb'):add_name(n)
    slots=bytearray();base_slot=bytearray(base[sloto:sloto+60]);slot_report=[]
    for i,a in enumerate(assets):
        gb=sloto+i*60
        if a['backend']=='native_reuse_v1':
            p=_native_profile(cache,a['catalog_id']);row=bytearray(_decode64(p['mapo_slot_row_b64']))
            # shared descriptor points into immutable prefix and therefore remains valid by absolute target.
            struct.pack_into('<i',row,0x0c,shared-(gb+0x0c))
            for off,key in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
                rec=p['mapo_slot_strings'].get(key)
                if not rec:struct.pack_into('<i',row,off,0)
                else:struct.pack_into('<i',row,off,(spos[rec['full']]+2*int(rec['delta_chars']))-(gb+off))
            slot_report.append({'asset':a['id'],'kind':'native','catalog_id':a['catalog_id'],'hk_hkt':p['mapo_slot_strings'].get('hk_hkt')})
        else:
            row=bytearray(base_slot)
            for f in (4,0x14,0x18,0x20):struct.pack_into('<i',row,f,0)
            struct.pack_into('<i',row,0x0c,shared-(gb+0x0c))
            struct.pack_into('<i',row,4,spos[a['stem']+'.hkt']-(gb+4));struct.pack_into('<i',row,0x14,spos[a['stem']+'_hk.mdb']-(gb+0x14));struct.pack_into('<i',row,0x18,0);struct.pack_into('<i',row,0x20,spos[a['stem']+'.mdb']-(gb+0x20))
            slot_report.append({'asset':a['id'],'kind':'authored','hk_hkt':None})
        slots+=row
    refs=bytearray()
    for i in range(M):
        rb=new_refo+i*4;refs+=struct.pack('<i',(sloto+i*60)-rb)
    aidx={a['id']:i for i,a in enumerate(assets)};objects=bytearray();obj_t=bytearray(base[objo:objo+28])
    for ins in instances:
        ai=aidx[ins['asset']];row=bytearray(obj_t);gb=new_objo+len(objects);struct.pack_into('<i',row,4,(new_refo+ai*4)-gb);struct.pack_into('<I',row,8,1);objects+=row
    out=bytearray(base[:sloto]+slots+refs+objects+gap+strings)
    if len(out)!=new_stro+len(strings):raise ValueError('MAPO string pool layout mismatch')
    # Native p58 group set and per-instance T50 binding.
    order=[]
    for a in assets:
        if a['backend']=='native_reuse_v1':
            g=_native_profile(cache,a['catalog_id'])['collision_group']
            if g not in order:order.append(g)
    groups=_load_native_groups(cache_dir,cache,order)
    p58,c58,r58=mapogen.append_t58(out,groups,order)
    bindings=[]
    for idx,ins in enumerate(instances):
        a=assets[aidx[ins['asset']]]
        gs=() if a['backend']!='native_reuse_v1' else (_native_profile(cache,a['catalog_id'])['collision_group'],)
        bindings.append(PlacementBinding(idx,gs))
    p50,c50,r50=mapogen.append_t50(out,bindings,groups)
    struct.pack_into('<II',out,8,new_objo,N);struct.pack_into('<II',out,0x20,sloto,M);struct.pack_into('<II',out,0x28,new_refo,M);struct.pack_into('<II',out,0x48,new_stro,len(strings)//2);struct.pack_into('<IIII',out,0x50,p50,c50,p58,c58)
    return bytes(out),{'slots':M,'objects':N,'p58':r58,'p50':r50,'slot_profiles':slot_report,'sha256':sha_bytes(out),'bytes':len(out)}

def _source_selected(name:str)->bool:
    n=name.casefold()
    return (n=='com_sk_woodenbox_l1.polymsh' or n.startswith('com_sk_woodenbox_l1_hk.') or
            n=='com_sk_basetent01.polymsh' or n.startswith('com_sk_basetent01_hk.') or
            n=='kenki_ym_forklift01.cube12' or n.startswith('kenki_ym_forklift01_hk.'))

def build_mixed_mad(source_mad:Path,compiled:list[dict],out:Path,schema_path:Path)->dict:
    schema=json.loads(Path(schema_path).read_text(encoding='utf-8'));type_branch=build_type_section(schema);r,rows=r4mad.e5_bodies(Path(source_mad));all_ordered=sorted(rows,key=lambda x:x[0].casefold());ordered=[x for x in all_ordered if _source_selected(x[0])]
    if len(ordered)!=30:raise ValueError(f'expected 30 selected native DESERT bodies, got {len(ordered)}')
    palettes=r4mad.precompute_palette_specs(r,ordered);palette_names=[name for name,sh,bi in ordered if name in palettes]
    s,types=r4mad.serializer_from_schema(schema);scaffold=allocate_scene_scaffold(s,palette_names);pbs=[r4mad.serialize_material_palette(s,palettes[n]) for n in palette_names];bind_material_palettes(s,scaffold,[x.palette_item for x in pbs])
    shape_items=[];shape_f100s=[];body_dicts=[];routes=[]
    for ordinal,(name,shape,body_item) in enumerate(ordered):
        typ=r.items[shape].typ.name;b=r4mad.read_body_minimal(r,body_item);body_dicts.append(b)
        if typ=='hkpListShape':
            cs=list_child_items(r,shape);stat=[c for c in cs if r.items[c].typ.name=='hkpStaticCompoundShape']
            if stat:
                refs=[]
                for c in stat:refs.extend(static_compound_instance_refs(r,c))
                spec=palettes.get(name);fac=r4mad.static_mesh_factory(r.d,tuple(refs),palette_size=len(spec.configs) if spec else None);mb=serialize_mesh_compound_streaming(s,fac,len(refs),body_name=name,body_ordinal=ordinal,preserve_material_tags=True)
                target_item=mb.compound_item;f100=mb.parent_f100;route='list-static->mesh-compound'
            else:
                cb=serialize_compact_list_shape(s,r,shape,body_name=name,body_ordinal=ordinal);target_item=cb.compound.shape;f100=cb.parent_f100;route='list->compact-compound'
        elif typ=='hkpMoppBvTreeShape':
            ci=r4mad.mopp_child_item(r,shape);ct=r.items[ci].typ.name
            if ct=='hkpListShape':
                cb=serialize_compact_list_shape(s,r,ci,body_name=name,body_ordinal=ordinal);target_item=cb.compound.shape;f100=cb.parent_f100;route='mopp-list->compact-compound'
            else:
                d=r.readItemValue(shape);mesh=extract_mopp_child(d);spec=palettes.get(name);mb=serialize_source_mesh(s,mesh,identity=body_identity(name,ordinal),preserve_material_tags=spec is not None);target_item=mb.shape_item;f100=mb.f100;route='mopp->compressed-mesh'
        elif typ=='hkpStorageExtendedMeshShape':
            d=r.readItemValue(shape);mesh=extract_storage_extended_mesh(d);spec=palettes.get(name);mb=serialize_source_mesh(s,mesh,identity=body_identity(name,ordinal),preserve_material_tags=spec is not None);target_item=mb.shape_item;f100=mb.f100;route='storage->compressed-mesh'
        else:raise ValueError(f'{name}: unsupported selected native top shape {typ}')
        shape_items.append(target_item);shape_f100s.append(f100);routes.append({'name':name,'route':route})
    # Authored bodies use the already runtime-positive source-derived static body policy from exit01.
    oracle_row=next((x for x in all_ordered if x[0].casefold()=='sk_base508exit01.polymsh'),None)
    if oracle_row is None:raise ValueError('authored collision oracle sk_base508exit01 missing')
    oracle_body=r4mad.read_body_minimal(r,oracle_row[2])
    for j,x in enumerate(compiled):
        stem=x['stem'];ir=x['ir'];verts,tris=v2core.ir_collision(ir);mesh=SourceMesh(tuple(verts),tuple(tris),(0xFFFF,)*len(tris),0.0,'MAPTOOLS_MIXED_AUTHORED_IR')
        ordinal=len(body_dicts);mb=serialize_source_mesh(s,mesh,identity=body_identity(stem+'.polymsh',ordinal),preserve_material_tags=False);b=dict(oracle_body);b['name']=stem+'.polymsh';body_dicts.append(b);shape_items.append(mb.shape_item);shape_f100s.append(mb.f100);routes.append({'name':b['name'],'route':'authored->compressed-mesh'})
    mats,mat_ids=r4mad.material_table_from_bodies(body_dicts);finalize_scene(s,scaffold,body_dicts,shape_items,shape_f100s,mats,mat_ids);payload=build_payload2(bytes(s.data),type_branch,s.items);mad=build_marc(payload);out.write_bytes(mad)
    # Use maintained compactor to drop unreachable source-scaffold debris deterministically.
    tmp=out.with_name(out.name+'.uncompacted');tmp.write_bytes(mad);comp=v2core._compact_mad(tmp,out);tmp.unlink(missing_ok=True)
    return {'native_bodies':30,'authored_bodies':len(compiled),'body_count':30+len(compiled),'routes':routes,'compaction':comp,'sha256':v3.sha(out),'bytes':out.stat().st_size}

def merge_rab(authored_rab:bytes,native_rab:bytes)->tuple[bytes,dict]:
    a=parse_ssa_bytes(authored_rab);n=parse_ssa_bytes(native_rab)
    if a['types']!=n['types']:raise ValueError('authored/native RAB type tables differ')
    types=a['types'];by={}
    for src,label in ((n,'native'),(a,'authored')):
        for e in src['entries']:
            k=e['name'].casefold();old=by.get(k)
            if old:
                if old['entry']['blob']!=e['blob'] or old['entry']['tidx']!=e['tidx']:raise ValueError(f'RAB resource collision with different bytes: {e["name"]}')
            else:by[k]={'entry':dict(e),'source':label}
    phase={'texture':0,'hd-texture':1,'model':2};rows=sorted(by.values(),key=lambda x:(phase[types[x['entry']['tidx']].casefold()],x['entry']['name'].casefold()))
    entries=[x['entry'] for x in rows];blob=build_ssa(entries,a['ver'],types,preserve_order=True)
    return blob,{'entries':len(entries),'native_entries':sum(1 for x in rows if x['source']=='native'),'authored_entries':sum(1 for x in rows if x['source']=='authored'),'names':[e['name'] for e in entries],'sha256':sha_bytes(blob),'bytes':len(blob)}
