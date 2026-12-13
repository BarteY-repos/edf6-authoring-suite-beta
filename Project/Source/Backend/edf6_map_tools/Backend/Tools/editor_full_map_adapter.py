#!/usr/bin/env python3
from __future__ import annotations
import argparse,hashlib,json,math,os,re,shutil,struct,subprocess,sys,tempfile
from copy import deepcopy
from pathlib import Path
HERE=Path(__file__).resolve().parent; ROOT=HERE.parent; REPO_ROOT=ROOT.parent
sys.path.insert(0,str(ROOT/'Core'));sys.path.insert(0,str(REPO_ROOT))
import edf6_editor_core as editor_core

V3ROOT=ROOT/'Backends'/'full_map_v3'; PACKAGED_PROFILE_ROOT=ROOT/'Backends'/'clean_p7_profile'; PROFILE_ROOT=PACKAGED_PROFILE_ROOT
STATIC_ADAPTER=ROOT/'Backends'/'static_mdb_adapter'; STATIC_TOOL=STATIC_ADAPTER/'Tools'/'editor_static_mdb_adapter.py'; STATIC_BACKEND=STATIC_ADAPTER/'Backends'/'static_mdb_v1'
WEATHER_BACKEND=ROOT/'Backends'/'weather_source_v1'
NATIVE_BACKEND=ROOT/'Backends'/'native_reuse_v1'
NATIVE_V2_BACKEND=ROOT/'Backends'/'native_reuse_v2'
FMEP_BACKEND=ROOT/'Backends'/'fmep_v0'
COMMON_BACKEND=ROOT/'Backends'/'common'
sys.path.insert(0,str(V3ROOT/'Tools'));sys.path.insert(0,str(V3ROOT/'CompilerRuntime'));sys.path.insert(0,str(WEATHER_BACKEND));sys.path.insert(0,str(NATIVE_BACKEND));sys.path.insert(0,str(NATIVE_V2_BACKEND));sys.path.insert(0,str(FMEP_BACKEND));sys.path.insert(0,str(COMMON_BACKEND))
os.environ['EDF6_BLANK_PROFILE_ROOT']=str(PROFILE_ROOT)
import V3GenericBackend as v3
import V2Core as v2core
from rab_tool import parse_ssa_bytes,build_ssa
from cmpl_tool import compress_literal,decompress
from map_author_compiler import _make_lod_dds,typ_size
from mdb_tool import MDBModel
from havok2020_serializer import load_mad_payload
from tagreader2015 import TagReader
from obj_contract import load_obj,to_ir
import editor_weather_adapter as weather_adapter
import native_cache as native_cache_mod
import mixed_scene as native_mixed
import native_cache_v2 as native_cache_v2_mod
import scene_builder as native_v2_product
import family_builder as fmep_family
import fmb_source_builder as fmep_source
import fmb_builder as fmep_fmb
import paint_profile as fmep_paint_profile
import terrain_collision_profile as terrain_collision_profile
import runtime_authoring_extensions as runtime_authoring_extensions
from map_family_identity import ORACLE_FAMILY, MapFamilyIdentityError, audit_output_family, core_family_names, nav_family_names, validate_map_family

WEATHER='fine'

R4C_EXACT={
 'IG_FLOATINGISLANDS01.MAC':{'sha256':'ddd17909dfd3bfe233141f82bed44f1ad6faaabaaac5f2f7c54b068e15c851e6','bytes':45512},
 'IG_FLOATINGISLANDS01.MAD':{'sha256':'abc0f7e672caf93adff2c6f67ad6fdab433af1b22d85e2544f2151719b31d54a','bytes':5378040},
 'IG_FLOATINGISLANDS01.RAB':{'sha256':'d446c918765d22ca7bcc31b0b506fd4746d1b43206f8a2cf38037c1861618fe2','bytes':56475652},
 'IG_FLOATINGISLANDS01_FINE.MAE':{'sha256':'34185a95ba04b8deb4231ddb1de1ebec38ef0789d2d866b83099dc92b68429e5','bytes':7344},
 'IG_FLOATINGISLANDS01_FINE.RAB':{'sha256':'6f2656f4b2d6cfe7022e1ea887d476e15164668afc2eb7a0bf3145ced0f1492d','bytes':48676035},
}

def sha_bytes(b):return hashlib.sha256(b).hexdigest()
def sha(p):return sha_bytes(Path(p).read_bytes())
def writej(p,x):p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(x,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
def fail(s):raise ValueError(s)
def _cf(s):return str(s).casefold()

def _terrain_semantic_project(project:dict, variants:list[dict])->dict:
    """Map compiled static variants back to mapper roles without exposing class IDs."""
    source={a['id']:a for a in project.get('assets',[])}
    assets=[]
    for v in variants:
        if v.get('backend','static_mdb_v1')!='static_mdb_v1':
            continue
        sid=v.get('source_asset',v.get('id'))
        a=source.get(sid)
        if a is None:fail(f'terrain profile: compiled variant {v.get("id")} has unknown source asset {sid!r}')
        kind=a.get('kind')
        if kind not in ('terrain','authored_static'):
            continue
        assets.append({'id':v.get('id',sid),'kind':kind,'backend':'static_mdb_v1','edf_stem':v['stem']})
    return {'schema':'EDF6_MAP_EDITOR_PROJECT_V0_1','assets':assets}

def _apply_terrain_semantic_profile(mapb:bytes, project:dict, variants:list[dict])->tuple[bytes,dict]:
    semantic=_terrain_semantic_project(project,variants)
    out,patches=terrain_collision_profile.apply_project_t1_profile(mapb,semantic)
    issues=terrain_collision_profile.validate_project_t1_profile(out,semantic)
    if issues:fail('terrain collision-profile validation failed: '+json.dumps(issues,ensure_ascii=False))
    return out,{
        'schema':'EDF6_MAP_TOOLS_TERRAIN_COLLISION_PROFILE_APPLY_V1',
        'status':'PASS',
        'profile_by_role':{'terrain':'terrain_walkable_v1','authored_static':'static_prop_v1'},
        'authored_variants':len(semantic['assets']),
        'changed_rows':[{'identity':x.identity,'index':x.index,'mapb_offset':x.mapb_offset,'old_class':x.old_class,'new_class':x.new_class} for x in patches],
        'ui_internal_numbers_exposed':False,
    }

def stem16(asset_id:str,requested:str|None,variant_key:str='')->str:
    if requested and not variant_key:
        s=requested
        if not re.fullmatch(r'[a-z0-9_]{16}',s):fail(f'asset {asset_id}: edf_stem must be exactly 16 lowercase [a-z0-9_]')
        return s
    base=re.sub(r'[^a-z0-9_]+','_',asset_id.lower()).strip('_') or 'asset';h=hashlib.sha256((asset_id+'|'+variant_key).encode()).hexdigest()[:6]
    return ((('ed_'+base)[:9].ljust(9,'_'))+'_'+h)[:16]

def _mat_names(mat:dict)->dict[str,str]:
    if not mat:fail('material missing')
    kind=(mat.get('kind') or '').lower()
    if kind=='terrain_pbr_3uv_v1':
        keys=('occlusion','dirt','albedo','normal','packed')
    elif kind in ('standard_pbr_static_v1','artist_pbr_rmo','pbr_alpha_cutout_v1','pbr_emissive_v1','pbr_alpha_blend_v1','glass_v1'):
        keys=('albedo','normal','packed')
    else:
        keys=('albedo','normal','mask')
    out={k:mat.get(k) for k in keys}
    if not all(isinstance(x,str) and x.lower().endswith('.dds') for x in out.values()):fail(f'material {kind!r} needs DDS resources {keys!r}')
    return out

def _product_family(p:dict)->str:
    meta=p.get('project') or {}
    try:return validate_map_family(meta.get('map_family'))
    except MapFamilyIdentityError as e:fail(str(e))

def _base_policy(p):
    family=_product_family(p)
    try:weather_adapter.normalize_weather_spec(p)
    except Exception as e:fail(str(e))
    if (p.get('build') or {}).get('shim_policy','conservative')!='conservative':fail('Only conservative loader ABI is production-qualified')
    return family

def _compat_publish_oracle_family(outdir:Path,product_family:str)->dict:
    product_family=validate_map_family(product_family)
    if product_family==ORACLE_FAMILY:return {'mode':'ORACLE_IDENTITY','renamed':{},'embedded_oracle_precheck':'NOT_REQUIRED'}
    candidates=[q for q in sorted(outdir.iterdir()) if q.is_file() and q.name.startswith(ORACLE_FAMILY)]
    if not candidates:fail('historical V3 compatibility path produced no oracle-family resources')
    pre=audit_output_family(candidates,product_family,oracle_family=ORACLE_FAMILY)
    if pre['stale_oracle_embedded_hits']:
        fail('historical V3 compatibility path cannot be safely generalized: oracle family is embedded in payload: '+json.dumps(pre['stale_oracle_embedded_hits'],ensure_ascii=False))
    renamed={}
    for src in candidates:
        dst=outdir/(product_family+src.name[len(ORACLE_FAMILY):])
        if dst.exists():fail(f'compat family publication collision: {dst.name}')
        src.rename(dst);renamed[src.name]=dst.name
    return {'mode':'ORACLE_PAYLOAD_PUBLISHED_AS_PRODUCT_FAMILY','renamed':renamed,'embedded_oracle_precheck':'PASS_ZERO_HITS'}

def _family_files_normalized_to_oracle(files:dict,family:str)->dict:
    out={}
    for name,meta in files.items():
        if name.startswith(family):name=ORACLE_FAMILY+name[len(family):]
        out[name]=meta
    return out

def _finalize_family_identity(outdir:Path,report:dict,family:str)->dict:
    family=validate_map_family(family)
    files=report.get('files') or {}
    for name in core_family_names(family):
        if name not in files or not (outdir/name).is_file():fail(f'product family output missing core resource {name}')
    weather=((report.get('weather') or {}).get('files') or [])
    if len(weather)!=2:fail('product family requires exactly one weather MAE/RAB pair')
    for name in weather:
        if not isinstance(name,str) or not name.startswith(family+'_') or not name.upper().endswith(('.MAE','.RAB')):
            fail(f'weather resource does not use product family {family}: {name!r}')
    nav=((report.get('runtime_authoring') or {}).get('fresh_navmesh') or {})
    if nav:
        want=set(nav_family_names(family));got=set((nav.get('files') or {}).keys())
        if got!=want:fail(f'navmesh product family mismatch: expected {sorted(want)}, got {sorted(got)}')
    owned=[]
    for name in files:
        if name in core_family_names(family) or name in weather or name in nav_family_names(family):owned.append(outdir/name)
        if family.casefold()!=ORACLE_FAMILY.casefold() and name.startswith(ORACLE_FAMILY):fail(f'stale oracle-family output filename in product build: {name}')
    audit=audit_output_family(owned,family,oracle_family=ORACLE_FAMILY)
    if audit['status']!='PASS':fail('stale oracle family embedded in product runtime resource: '+json.dumps(audit['stale_oracle_embedded_hits'],ensure_ascii=False))
    report['family_identity']={
        'schema':'EDF6_MAP_TOOLS_PRODUCT_FAMILY_IDENTITY_V1','status':'PASS','product_family':family,
        'oracle_profile_family':ORACLE_FAMILY,'oracle_and_product_separated':True,
        'runtime_authority':'PHYSICAL_MAP_FAMILY_IDENTITY_CLOSED_RUNTIME__EXACT_CURRENT_BUILD_OFFLINE_UNLESS_SEPARATELY_QUALIFIED',
        'embedded_reference_audit':audit,
    }
    writej(outdir/'BUILD_REPORT.json',report);return report

def _load_static_ir(path:Path,material_name='EditorMaterial'):
    if str(STATIC_BACKEND) not in sys.path:sys.path.append(str(STATIC_BACKEND))
    ext=path.suffix.lower()
    if ext=='.fbx':
        from fbx_static_adapter import load_fbx_static
        return load_fbx_static(path,material_name,component_groups=True,normalize_closed_winding=True)
    if ext=='.obj':
        old=to_ir(load_obj(path),path.stem)
        return old
    fail(f'v0.2 general geometry supports FBX/OBJ, not {ext}')

def _positions(ir):return ir.positions if hasattr(ir,'positions') else ir['positions']
def _triangles(ir):
    if hasattr(ir,'triangles'):return [tuple(c.v for c in t.corners) for t in ir.triangles]
    return [tuple(f['v']) for f in ir['faces']]

def _anchor(positions,policy):
    mn=[min(float(p[k]) for p in positions) for k in range(3)];mx=[max(float(p[k]) for p in positions) for k in range(3)]
    if policy=='origin':return (0.,0.,0.)
    if policy=='center_aabb':return tuple((mn[k]+mx[k])*0.5 for k in range(3))
    if policy=='top_center_aabb':return ((mn[0]+mx[0])*0.5,mx[1],(mn[2]+mx[2])*0.5)
    fail(f'unsupported bake_anchor {policy!r}')

def _collision_ir(ir,scale,anchor):
    s=tuple(float(x) for x in scale);pos=[tuple(anchor[k]+s[k]*(float(p[k])-anchor[k]) for k in range(3)) for p in _positions(ir)]
    return {'positions':[list(x) for x in pos],'faces':[{'v':list(t)} for t in _triangles(ir)]}

def _variant_layout(p:dict,static_report:dict):
    # static adapter report is the source of truth for compiled stem selection.
    by={}
    for r in static_report['assets']:
        if r.get('status')=='PASS':by[(r['asset_id'],tuple(float(x) for x in r['scale']))]=r['stem']
    inst_by={a['id']:[] for a in p['assets']}
    for i in p['instances']:inst_by[i['asset_ref']].append(i)
    assets=[];variants={}
    for a in p['assets']:
        scales=[]
        for i in inst_by[a['id']]:
            s=tuple(float(x) for x in i.get('scale',[1,1,1]))
            if s not in scales:scales.append(s)
        for s in scales:
            st=by.get((a['id'],s))
            if not st:fail(f'static compiler did not emit {a["id"]} scale {s}')
            vid=a['id'] if len(scales)==1 else a['id']+'@'+','.join(f'{x:g}' for x in s)
            variants[(a['id'],s)]=vid;assets.append({'id':vid,'stem':st,'source_asset':a['id'],'scale':list(s)})
    instances=[]
    for i in p['instances']:
        s=tuple(float(x) for x in i.get('scale',[1,1,1]));instances.append({'id':i['id'],'asset':variants[(i['asset_ref'],s)],'position':[float(x) for x in i['position']],'rotation_deg':[float(x) for x in i.get('rotation_deg',[0,0,0])]})
    return assets,instances

def _variant_layout_mixed(p:dict,static_report:dict):
    by={}
    for r in static_report['assets']:
        if r.get('status')=='PASS':by[(r['asset_id'],tuple(float(x) for x in r['scale']))]=r['stem']
    inst_by={a['id']:[] for a in p['assets']}
    for i in p['instances']:inst_by[i['asset_ref']].append(i)
    assets=[];variants={}
    for a in p['assets']:
        if a.get('kind')=='native_prop':
            cid=a['source']['catalog_id'];variants[(a['id'],(1.0,1.0,1.0))]=a['id']
            assets.append({'id':a['id'],'stem':native_mixed.CATALOG[cid]['stem'],'source_asset':a['id'],'scale':[1.0,1.0,1.0],'backend':'native_reuse_v1','catalog_id':cid})
            continue
        scales=[]
        for i in inst_by[a['id']]:
            sc=tuple(float(x) for x in i.get('scale',[1,1,1]))
            if sc not in scales:scales.append(sc)
        for sc in scales:
            st=by.get((a['id'],sc))
            if not st:fail(f'static compiler did not emit {a["id"]} scale {sc}')
            vid=a['id'] if len(scales)==1 else a['id']+'@'+','.join(f'{x:g}' for x in sc)
            variants[(a['id'],sc)]=vid;assets.append({'id':vid,'stem':st,'source_asset':a['id'],'scale':list(sc),'backend':'static_mdb_v1'})
    instances=[]
    for i in p['instances']:
        sc=tuple(float(x) for x in i.get('scale',[1,1,1]));a=next(x for x in p['assets'] if x['id']==i['asset_ref'])
        key=(i['asset_ref'],(1.0,1.0,1.0)) if a.get('kind')=='native_prop' else (i['asset_ref'],sc)
        instances.append({'id':i['id'],'asset':variants[key],'position':[float(x) for x in i['position']],'rotation_deg':[float(x) for x in i.get('rotation_deg',[0,0,0])]})
    return assets,instances

def _native_cache_dir(p:dict,project_path:Path)->Path|None:
    if not any(a.get('kind')=='native_prop' for a in p.get('assets',[])):return None
    nr=((p.get('build') or {}).get('native_reuse') or {})
    rel=nr.get('cache_dir')
    if not isinstance(rel,str) or not rel:fail('native props require build.native_reuse.cache_dir')
    q=(project_path.parent/rel).resolve()
    native_cache_mod.load_cache(q)
    return q


def _native_v2_cache_dir(p:dict,project_path:Path)->Path|None:
    if not any(a.get('backend')=='native_reuse_v2' for a in p.get('assets',[])):return None
    nr=((p.get('build') or {}).get('native_reuse_v2') or {})
    rel=nr.get('cache_dir')
    if not isinstance(rel,str) or not rel:fail('native_reuse_v2 props require build.native_reuse_v2.cache_dir')
    q=_resolve_project_path(project_path,rel)
    native_cache_v2_mod.load_cache(q)
    return q

def _variant_layout_v2(p:dict,static_report:dict):
    """Return ordinary authored variants plus V2 placements from one product project."""
    by={}
    for r in static_report['assets']:
        if r.get('status')=='PASS':by[(r['asset_id'],tuple(float(x) for x in r['scale']))]=r['stem']
    assets_by={a['id']:a for a in p['assets']}
    inst_by={a['id']:[] for a in p['assets']}
    for i in p['instances']:inst_by[i['asset_ref']].append(i)
    authored=[];variants={}
    for a in p['assets']:
        if a.get('backend')=='native_reuse_v2':continue
        if a.get('kind')=='native_prop':fail('native_reuse_v1 and native_reuse_v2 may not be mixed in one ordinary product build')
        scales=[]
        for i in inst_by[a['id']]:
            sc=tuple(float(x) for x in i.get('scale',[1,1,1]))
            if sc not in scales:scales.append(sc)
        for sc in scales:
            st=by.get((a['id'],sc))
            if not st:fail(f'static compiler did not emit {a["id"]} scale {sc}')
            vid=a['id'] if len(scales)==1 else a['id']+'@'+','.join(f'{x:g}' for x in sc)
            variants[(a['id'],sc)]=vid;authored.append({'id':vid,'stem':st,'source_asset':a['id'],'scale':list(sc),'backend':'static_mdb_v1'})
    authored_instances=[];placements=[]
    for i in p['instances']:
        a=assets_by[i['asset_ref']];sc=tuple(float(x) for x in i.get('scale',[1,1,1]))
        if a.get('backend')=='native_reuse_v2':
            if sc!=(1.0,1.0,1.0):fail(f'native V2 placement {i["id"]}: scale must be [1,1,1]')
            src=a.get('source') or {};pid=src.get('profile_id')
            if not isinstance(pid,str) or not pid:fail(f'native V2 asset {a["id"]}: missing source.profile_id')
            placements.append({'id':i['id'],'asset_id':a['id'],'profile_id':pid,'position':[float(x) for x in i['position']],'rotation_deg':[float(x) for x in i.get('rotation_deg',[0,0,0])]})
        else:
            authored_instances.append({'id':i['id'],'asset':variants[(i['asset_ref'],sc)],'position':[float(x) for x in i['position']],'rotation_deg':[float(x) for x in i.get('rotation_deg',[0,0,0])]})
    if not authored:fail('native V2 ordinary product build requires at least one authored Terrain/Static asset')
    if not placements:fail('native V2 ordinary product build has no V2 placements')
    return authored,authored_instances,placements

def _profile_entries():
    root=Path(PROFILE_ROOT).resolve();prof=root/'Profile';lock=json.loads((prof/'PROFILE_LOCK.json').read_text(encoding='utf-8'))
    if lock.get('schema')!='EDF6_BLANK_BACKEND_PROFILE_LOCK_V1':fail('Unsupported product profile lock schema')
    for rel,rec in (lock.get('components') or {}).items():
        if str(rel).replace('\\','/').startswith('Profile/Weather/'):
            continue
        q=root/rel
        if '/RAB/' in str(rel).replace('\\','/') and q.suffix=='.bin' and not q.is_file():continue  # see V2Core.rebuild_profile_rab
        if not q.is_file():fail(f'Product geometry profile component missing: {q}')
        if sha(q)!=rec.get('sha256') or q.stat().st_size!=int(rec.get('bytes',-1)):fail(f'Product geometry profile component drift: {rel}')
    mb=(prof/'Map/mapb.bin').read_bytes();mo=(prof/'Map/mapo.bin').read_bytes();mad=(prof/'Collision/floatingislands01.mad').read_bytes();rab=v2core.rebuild_profile_rab(prof);mac=v2core.build_mac_conservative(mb,mo)
    base={f'{ORACLE_FAMILY}.MAC':mac,f'{ORACLE_FAMILY}.MAD':mad,f'{ORACLE_FAMILY}.RAB':rab}
    wmae=prof/'Weather/fine.mae';wrab=prof/'Weather/fine.rab'
    if wmae.is_file() and wrab.is_file():
        base[f'{ORACLE_FAMILY}_FINE.MAE']=wmae.read_bytes();base[f'{ORACLE_FAMILY}_FINE.RAB']=wrab.read_bytes()
    rp=parse_ssa_bytes(rab);return {'root':root,'profile':prof,'lock':lock},base,rp,rp['types']

def _material_resource_entries(p:dict,rp,types,project_path:Path):
    by={_cf(e['name']):e for e in rp['entries']};lod_template=next(e for e in rp['entries'] if types[e['tidx']].casefold()=='texture');hd_template=next(e for e in rp['entries'] if types[e['tidx']].casefold()=='hd-texture')
    lods={};hds={};audit=[]
    used=[]
    for a in p['assets']:
        mids=[]
        mid=a.get('material_ref')
        if mid:mids.append(mid)
        bindings=a.get('material_bindings') or {}
        if isinstance(bindings,dict):mids.extend(bindings.values())
        for x in mids:
            if x and x not in used:used.append(x)
    for mid in used:
        mat=p['materials'][mid];names=_mat_names(mat);srcs=mat.get('source_files') or {}
        srcnorm={k:srcs.get(k) for k in names}
        if 'mask' in srcnorm and not srcnorm.get('mask'):srcnorm['mask']=srcs.get('packed')
        if 'packed' in srcnorm and not srcnorm.get('packed'):srcnorm['packed']=srcs.get('mask')
        for slot,name in names.items():
            lodname=name[:-4]+'.lod.dds';bh=by.get(_cf(name));bl=by.get(_cf(lodname))
            if bh is not None and bl is not None and bh['blob'] and bl['blob'] and not srcnorm.get(slot):
                if _cf(name) in hds and hds[_cf(name)]['blob']!=bh['blob']:fail('texture identity collision '+name)
                hds[_cf(name)]=dict(bh);lods[_cf(lodname)]=dict(bl);audit.append({'material':mid,'slot':slot,'resource':name,'source':'FROZEN_PROFILE'})
                continue
            rel=srcnorm.get(slot)
            if not isinstance(rel,str):fail(f'material {mid} slot {slot}: custom resource {name} requires source_files.{slot}')
            fp=(project_path.parent/rel).resolve()
            if not fp.is_file():fail(f'material {mid} slot {slot}: source DDS missing {fp}')
            raw=fp.read_bytes();lod,lrep=_make_lod_dds(raw);he=dict(hd_template);he['name']=name;he['blob']=compress_literal(raw);le=dict(lod_template);le['name']=lodname;le['blob']=compress_literal(lod)
            old=hds.get(_cf(name));
            if old and old['blob']!=he['blob']:fail('texture resource name collision '+name)
            oldl=lods.get(_cf(lodname));
            if oldl and oldl['blob']!=le['blob']:fail('texture LOD resource name collision '+lodname)
            hds[_cf(name)]=he;lods[_cf(lodname)]=le;audit.append({'material':mid,'slot':slot,'resource':name,'source':str(fp),'source_sha256':sha_bytes(raw),'lod_sha256':sha_bytes(lod),'lod':lrep})
    return [lods[k] for k in sorted(lods)],[hds[k] for k in sorted(hds)],audit

def _build_rab_general(p,assets,compiled_dir,project_path,rp,types):
    model_template=next(e for e in rp['entries'] if types[e['tidx']].casefold()=='model');lod,hd,ta=_material_resource_entries(p,rp,types,project_path);models=[]
    for a in assets:
        cmpl=compiled_dir/(a['stem']+'.mdb.cmpl')
        if not cmpl.is_file():fail('compiled MODEL missing '+str(cmpl))
        e=dict(model_template);e['name']=a['stem']+'.mdb';e['blob']=cmpl.read_bytes();models.append(e)
    entries=lod+hd+models;out=build_ssa(entries,rp['ver'],rp['types'],preserve_order=True)
    return out,{'resource_names':[e['name'] for e in entries],'texture_sources':ta,'entries':len(entries),'sha256':sha_bytes(out),'bytes':len(out)}

def _build_collision_compiled(p,assets,project_path):
    amap={a['id']:a for a in p['assets']};out=[]
    for idx,v in enumerate(assets):
        a=amap[v['source_asset']];src=(project_path.parent/a['source']['path']).resolve();vis=_load_static_ir(src,a.get('source_material_name','EditorMaterial'));anchor=_anchor(_positions(vis),a.get('bake_anchor','top_center_aabb' if a.get('kind')=='terrain' else 'origin'))
        col=a.get('collision') or {'mode':'render_mesh'};mode=col.get('mode','render_mesh')
        if mode=='render_mesh':cir=vis;colsrc=src
        elif mode=='source_mesh':
            colsrc=(project_path.parent/col['source']).resolve()
            if not colsrc.is_file():fail('collision source missing '+str(colsrc))
            cir=_load_static_ir(colsrc,a.get('collision_material_name','CollisionOnly'))
        else:fail(f'asset {a["id"]}: v0.2 general path supports render_mesh/source_mesh collision')
        oldir=_collision_ir(cir,v['scale'],anchor);compat=a.get('compatibility') or {};ordinal=int(compat.get('collision_identity_ordinal',idx))
        out.append({'id':v['id'],'stem':v['stem'],'ir':oldir,'collision_identity_ordinal':ordinal,'collision_source':str(colsrc),'collision_mode':mode,'anchor':list(anchor),'scale':v['scale'],'vertices':len(oldir['positions']),'triangles':len(oldir['faces'])})
    return out

def _mad_with_ordinals(base_mad,compiled,out):
    orig=v3.body_identity;ordmap=[int(x['collision_identity_ordinal']) for x in compiled]
    v3.body_identity=lambda name,ordinal: orig(name,ordmap[ordinal])
    try:return v3.replace_mad_assets(base_mad,compiled,out)
    finally:v3.body_identity=orig

def validate_general(outdir,p,assets,instances,base,weather_report,family):
    edges=[];bad=[]
    def ck(name,ok,**kw):
        e={'check':name,'status':'PASS' if ok else 'FAIL',**kw};edges.append(e)
        if not ok:bad.append(e)
    mac=(outdir/f'{family}.MAC').read_bytes();blocks,_=v2core.parse_marc(mac);ck('MAC conservative blocks',set(blocks)=={'grass.merge.sgo','map.mapb','map.mapo'} and blocks.get('grass.merge.sgo')==v2core.GRASS_BYTES)
    mb=blocks['map.mapb'];mo=blocks['map.mapo'];M=len(assets);N=len(instances);t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb,0x18);t1s=(t2o-t1o)//t1c if t1c else 0;stems=[a['stem'] for a in assets];aidx={a['id']:i for i,a in enumerate(assets)}
    ck('scene cardinality',t1c==M and t2c==N and v3.u32(mo,0x24)==M and v3.u32(mo,0x2c)==M and v3.u32(mo,0x0c)==N and v3.u32(mo,0x54)==N and v3.u32(mo,0x5c)==0,actual=[t1c,t2c,v3.u32(mo,0x24),v3.u32(mo,0x0c)])
    ck('MAPB T1 identities',[v3.relstr_field(mb,t1o+i*t1s+12) for i in range(M)]==[s+'.mdx' for s in stems])
    for i,ins in enumerate(instances):
        ro=t2o+i*72;parent=ro+v3.i32(mb,ro);ai=(parent-t1o)//t1s if t1s and t1o<=parent<t1o+M*t1s else -1;vals=list(struct.unpack_from('<6f',mb,ro+4));want=ins['position']+ins['rotation_deg'];ck('instance '+ins['id'],ai==aidx[ins['asset']] and all(abs(x-y)<1e-4 for x,y in zip(vals,want)),actual={'asset_index':ai,'trs':vals},expected={'asset_index':aidx[ins['asset']],'trs':want})
    sloto,slotc=struct.unpack_from('<II',mo,0x20);refo,refc=struct.unpack_from('<II',mo,0x28);stride=(refo-sloto)//slotc if slotc else 0
    for i,s in enumerate(stems):
        bo=sloto+i*stride;got={'hkt':v3.relstr_base(mo,bo,4),'hk_mdb':v3.relstr_base(mo,bo,0x14),'hk_hkt':v3.relstr_base(mo,bo,0x18),'mdb':v3.relstr_base(mo,bo,0x20)};want={'hkt':s+'.hkt','hk_mdb':s+'_hk.mdb','hk_hkt':'','mdb':s+'.mdb'};ck('MAPO slot '+s,got==want,actual=got)
    ck('MAPO T50',v3._parse_t50_zero(mo,N))
    rp=parse_ssa_bytes((outdir/f'{family}.RAB').read_bytes());types=rp['types'];names=[e['name'] for e in rp['entries']];ck('RAB unique resource names',len(names)==len({_cf(x) for x in names}),names=names)
    typeseq=[types[e['tidx']].casefold() for e in rp['entries']];phase={'texture':0,'hd-texture':1,'model':2};ck('RAB canonical primary type blocks',all(phase[typeseq[i]]<=phase[typeseq[i+1]] for i in range(len(typeseq)-1)),types=typeseq)
    by={_cf(e['name']):e for e in rp['entries']}
    for s in stems:
        me=by.get(_cf(s+'.mdb'));ck('MODEL '+s,me is not None)
        if me:
            raw=decompress(me['blob']) if me['blob'][:4]==b'CMPL' else me['blob'];m=MDBModel(raw)
            for t in m.textures:
                n=t['filename'];ck('sampler '+s+' -> '+n,_cf(n) in by and _cf(n[:-4]+'.lod.dds') in by)
    mad=(outdir/f'{family}.MAD').read_bytes();payload=load_mad_payload(outdir/f'{family}.MAD');r=TagReader(payload);sy=[i for i,it in enumerate(r.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1]
    bc=-1
    if len(sy)==1:
        sa=r.dataStart+r.items[sy[0]].offset;ba=struct.unpack_from('<I',payload,sa+8)[0];bc=r.items[ba].count
    ck('MAD body count',bc==M,actual=bc,expected=M)
    for s in stems:ck('MAD identity '+s,mad.count((s+'.polymsh').encode('ascii'))==2,occurrences=mad.count((s+'.polymsh').encode('ascii')))
    weather_files=weather_report.get('files') or []
    ck('weather output pair',len(weather_files)==2 and all((outdir/n).is_file() for n in weather_files),files=weather_files)
    try:
        mae_name=next(n for n in weather_files if n.lower().endswith('.mae'));rab_name=next(n for n in weather_files if n.lower().endswith('.rab'))
        _h,wblocks=__import__('marc_tool').parse_marc((outdir/mae_name).read_bytes())
        ck('weather source MAE structure',len(wblocks)==2 and wblocks[0].name.casefold()==(family+'.rmpa').casefold() and wblocks[1].name.lower()=='weathers.dsgo' and all((b.u1,b.u2,b.u3)==(0,0,0) for b in wblocks),blocks=[b.name for b in wblocks],expected_family_block=family.lower()+'.rmpa')
        wr=parse_ssa_bytes((outdir/rab_name).read_bytes());required=((weather_report.get('resource_rab') or {}).get('required_references') or []);ck('weather source RAB parse',len(wr['entries'])>0 or not required,entries=len(wr['entries']),required_references=required)
    except Exception as e:
        ck('weather source parse',False,error=str(e))
    return {'status':'PASS' if not bad else 'FAIL','checks':edges,'failures':bad}

def validate_mixed(outdir,p,assets,instances,weather_report,cache,family):
    edges=[];bad=[]
    def ck(name,ok,**kw):
        e={'check':name,'status':'PASS' if ok else 'FAIL',**kw};edges.append(e)
        if not ok:bad.append(e)
    mac=(outdir/f'{family}.MAC').read_bytes();blocks,_=v2core.parse_marc(mac);mb=blocks['map.mapb'];mo=blocks['map.mapo'];M=len(assets);N=len(instances)
    t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb,0x18);t1s=(t2o-t1o)//t1c if t1c else 0
    ck('mixed scene cardinality',t1c==M and t2c==N and v3.u32(mo,0x24)==M and v3.u32(mo,0x2c)==M and v3.u32(mo,0x0c)==N and v3.u32(mo,0x54)==N,actual=[t1c,t2c,v3.u32(mo,0x24),v3.u32(mo,0x0c)])
    # Native T1 +0x24 and T2 identity-token regression gate.
    aidx={a['id']:i for i,a in enumerate(assets)};native_tokens=[]
    for i,a in enumerate(assets):
        if a.get('backend')!='native_reuse_v1':continue
        ro=t1o+i*t1s;target=ro+0x24+v3.i32(mb,ro+0x24);got=v3.ws16(mb,target);want=native_mixed.CATALOG[a['catalog_id']]['stem']+'_lod.mdx'
        ck('native T1 LOD '+a['id'],got.casefold()==want.casefold(),actual=got,expected=want)
    for j,ins in enumerate(instances):
        a=assets[aidx[ins['asset']]]
        if a.get('backend')=='native_reuse_v1':native_tokens.append(mb[t2o+j*72+0x34:t2o+j*72+0x44])
    reserved={bytes.fromhex(x) for x in cache.get('reserved_native_t2_tokens',[])}
    ck('native T2 token uniqueness',len(native_tokens)==len(set(native_tokens)) and not any(x in reserved for x in native_tokens),native_count=len(native_tokens))
    p50,c50,p58,c58=struct.unpack_from('<IIII',mo,0x50);expected_groups=len({native_mixed.CATALOG[a['catalog_id']]['collision_group'] for a in assets if a.get('backend')=='native_reuse_v1'})
    ck('MAPO p58 native group count',c58==expected_groups,actual=c58,expected=expected_groups)
    ck('MAPO p50 placement count',c50==N and p50>p58,actual={'count':c50,'p50':p50,'p58':p58})
    # RAB model/texture closure for both authored and native resources.
    rp=parse_ssa_bytes((outdir/f'{family}.RAB').read_bytes());types=rp['types'];by={_cf(e['name']):e for e in rp['entries']};ck('RAB unique resource names',len(by)==len(rp['entries']))
    for a in assets:
        me=by.get(_cf(a['stem']+'.mdb'));ck('MODEL '+a['id'],me is not None,resource=a['stem']+'.mdb')
        if me:
            raw=decompress(me['blob']) if me['blob'][:4]==b'CMPL' else me['blob'];m=MDBModel(raw)
            for t in m.textures:
                n=t['filename'];ck('sampler '+a['id']+' -> '+n,_cf(n) in by and _cf(n[:-4]+'.lod.dds') in by)
    # MAD selected-native roster is exactly 30 + authored collision variants.
    payload=load_mad_payload(outdir/f'{family}.MAD');r=TagReader(payload);sy=[i for i,it in enumerate(r.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1];bc=-1
    if len(sy)==1:
        sa=r.dataStart+r.items[sy[0]].offset;ba=struct.unpack_from('<I',payload,sa+8)[0];bc=r.items[ba].count
    authored=sum(1 for a in assets if a.get('backend')=='static_mdb_v1')
    ck('MAD mixed body count',bc==30+authored,actual=bc,expected=30+authored)
    # Weather pair remains orthogonal.
    wf=weather_report.get('files') or [];ck('weather output pair',len(wf)==2 and all((outdir/n).is_file() for n in wf),files=wf)
    return {'status':'PASS' if not bad else 'FAIL','checks':edges,'failures':bad}

def validate_v2_product(outdir:Path,p:dict,authored:list[dict],authored_instances:list[dict],placements:list[dict],append_report:dict,weather_report:dict,family:str)->dict:
    checks=[];bad=[]
    def ck(name,ok,**kw):
        e={'check':name,'status':'PASS' if ok else 'FAIL',**kw};checks.append(e)
        if not ok:bad.append(e)
    mac=(outdir/f'{family}.MAC').read_bytes();_h,blocks=__import__('marc_tool').parse_marc(mac);by={b.name.casefold():b.payload for b in blocks}
    mb=by.get('map.mapb');mo=by.get('map.mapo');ck('MAC map blocks present',mb is not None and mo is not None)
    if mb is not None:
        t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb,0x18)
        ck('MAPB ordinary authored + V2 cardinality',t1c==len(authored)+len(placements) and t2c==len(authored_instances)+len(placements),actual=[t1c,t2c],expected=[len(authored)+len(placements),len(authored_instances)+len(placements)])
        sem=_terrain_semantic_project(p,authored);issues=terrain_collision_profile.validate_project_t1_profile(mb,sem);ck('Terrain class3/static role semantics retained',not issues,issues=issues)
    if mo is not None:
        objc=v3.u32(mo,0x0c);slotc=v3.u32(mo,0x24);refc=v3.u32(mo,0x2c);c50=v3.u32(mo,0x54);c58=v3.u32(mo,0x5c)
        ck('MAPO V2 append cardinality',objc==len(authored_instances)+len(placements) and slotc==len(authored)+len(placements) and refc==slotc and c50==objc,actual={'objects':objc,'slots':slotc,'refs':refc,'t50':c50,'p58':c58})
    rp=parse_ssa_bytes((outdir/f'{family}.RAB').read_bytes());names={e['name'].casefold() for e in rp['entries']}
    cache=native_cache_v2_mod.load_cache(_native_v2_cache_dir(p,Path(p.get('_project_path_for_validation',''))) ) if False else None
    ck('RAB remains unique after V2 merge',len(names)==len(rp['entries']),entries=len(rp['entries']))
    wf=weather_report.get('files') or [];ck('weather output pair',len(wf)==2 and all((outdir/n).is_file() for n in wf),files=wf)
    pre_append_item_count = None
    pre_bp = outdir / 'MAD_BROADPHASE_AUTHORED.json'
    mad_path = outdir / f'{family}.MAD'
    if (p.get('_pre_v2_item_count') is not None):
        pre_append_item_count = int(p['_pre_v2_item_count'])
    if pre_append_item_count is None:
        mad_audits=v2core.run_mad_audits(mad_path,outdir)
    else:
        logs=[]
        for script_name, out_name in (
            ('audit_mad_wire.py', 'MAD_WIRE.json'),
            ('audit_first_primitive_index.py', 'MAD_FPI.json'),
        ):
            flag='--report' if script_name=='audit_mad_wire.py' else '--json'
            cmd=[sys.executable,str(v2core.CR/script_name),str(mad_path)]
            if script_name=='audit_first_primitive_index.py':cmd+=['--module-dir',str(v2core.CR)]
            cmd+=[flag,str(outdir/out_name)]
            cp=subprocess.run(cmd,capture_output=True,text=True)
            logs.append({'cmd':[script_name],'returncode':cp.returncode,'stdout_tail':cp.stdout[-2000:],'stderr_tail':cp.stderr[-2000:]})
            if cp.returncode!=0:fail(f'V2 MAD audit failed: {script_name}\n{cp.stdout}\n{cp.stderr}')
        bp_out = outdir / 'MAD_BROADPHASE.json'
        bp_cp = subprocess.run([sys.executable,str(v2core.CR/'audit_all_compressed_mesh_broadphase.py'),str(mad_path),'--out',str(bp_out)],capture_output=True,text=True)
        bp_rep = json.loads(bp_out.read_text(encoding='utf-8')) if bp_out.is_file() else {}
        authored_bp_failures = [f for f in (bp_rep.get('failures') or []) if int(f.get('item', 0)) < pre_append_item_count]
        logs.append({'cmd':['audit_all_compressed_mesh_broadphase.py'],'returncode':bp_cp.returncode,'authored_failures':len(authored_bp_failures),'native_retail_quirks':len(bp_rep.get('failures') or [])-len(authored_bp_failures)})
        if authored_bp_failures:fail('V2 authored MAD broadphase audit failed: '+json.dumps(authored_bp_failures,ensure_ascii=False))
        mad_audits={'status':'PASS','runs':logs,'authored_broadphase_report':str(pre_bp) if pre_bp.is_file() else None}
    ck('MAD wire/FPI/broadphase audits',mad_audits.get('status')=='PASS',mad_audits=mad_audits.get('status'))
    ck('V2 append report',append_report.get('status')=='PASS',append_status=append_report.get('status'))
    return {'status':'PASS' if not bad else 'FAIL','checks':checks,'failures':bad,'mad_audits':mad_audits}

def _resolve_project_path(project_path:Path,value:str)->Path:
    q=Path(value).expanduser()
    return q.resolve() if q.is_absolute() else (project_path.parent/q).resolve()

def validate_fmep_dedicated(outdir:Path,p:dict,asset:dict,inst:dict,stem:str,support_stem:str,fmb_report:dict,rab_report:dict,weather_report:dict,family:str)->dict:
    checks=[];bad=[]
    def ck(name,ok,**kw):
        e={'check':name,'status':'PASS' if ok else 'FAIL',**kw};checks.append(e)
        if not ok:bad.append(e)
    mac=(outdir/f'{family}.MAC').read_bytes();blocks,meta=v2core.parse_marc(mac)
    ck('FMEP MAC block order',list(blocks)==['grass.merge.sgo','map.mapb','externals.sgo','map.mapo'],actual=list(blocks))
    ck('FMEP conservative grass scaffold',blocks.get('grass.merge.sgo')==v2core.GRASS_BYTES)
    mb=blocks.get('map.mapb',b'');mo=blocks.get('map.mapo',b'')
    if mb:
        t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb,0x18);t1s=(t2o-t1o)//t1c if t1c else 0
        name=v3.relstr_field(mb,t1o+12) if t1c==1 else ''
        cls=struct.unpack_from('<I',mb,t1o)[0] if t1c==1 else -1
        vals=list(struct.unpack_from('<6f',mb,t2o+4)) if t2c==1 else []
        want=[float(x) for x in inst['position']+inst.get('rotation_deg',[0,0,0])]
        ck('FMEP MAPB dedicated cardinality',t1c==1 and t2c==1,actual=[t1c,t2c])
        ck('FMEP MAPB class/name',cls==3 and name.casefold()==(stem+'.fmep').casefold(),actual={'class':cls,'name':name})
        ck('FMEP MAPB transform',len(vals)==6 and all(abs(a-b)<1e-4 for a,b in zip(vals,want)),actual=vals,expected=want)
    ck('FMEP externals source serializer',blocks.get('externals.sgo')==fmep_family.build_externals_sgo(stem))
    if mo:
        objo,objc=struct.unpack_from('<II',mo,8);sloto,slotc=struct.unpack_from('<II',mo,0x20);refo,refc=struct.unpack_from('<II',mo,0x28)
        row=struct.unpack_from('<7I',mo,objo) if objc==1 else ()
        desc=struct.unpack_from('<4I',mo,objo+28) if objc==1 and objo+44<=len(mo) else ()
        ck('FMEP MAPO dedicated cardinality',objc==1 and slotc==1 and refc==1,actual=[objc,slotc,refc])
        ck('FMEP MAPO neutral descriptor',row==(28,0,0,0,0,0,0) and desc==(0,8,0,8),actual={'row':row,'descriptor':desc})
        # Slot strings are backend support identities only; they are deliberately not the FMEP public stem.
        if slotc==1:
            got=v3.relstr_base(mo,sloto,4)
            ck('FMEP MAPO support identity',got.casefold()==(support_stem+'.hkt').casefold(),actual=got)
    fmb_path=outdir/(stem.upper()+'.FMB');ck('FMEP physical FMB',fmb_path.is_file())
    if fmb_path.is_file():
        raw=fmb_path.read_bytes();h=fmep_fmb.parse_header(raw);types=[]
        for off in fmep_fmb.directory_offsets(raw,h):types.append(struct.unpack_from('<I',raw,off)[0])
        ck('FMEP FMB source fixed output',sha_bytes(raw)==fmb_report['sha256'] and len(raw)==fmb_report['bytes'])
        ck('FMEP FMB leaf/tree closure',types.count(fmep_fmb.FMB_LEAF_TYPE)==fmb_report['leaf_partition']['final_leaf_count'] and types.count(fmep_fmb.FMB_TREE_TYPE)==max(0,fmb_report['leaf_partition']['final_leaf_count']-1),actual={'leaf':types.count(2),'tree':types.count(0)})
        want_cfg=21 if asset['fmep']['material_profile'] in ('engine_resident_cap1_v1','engine_resident_planar_paint_v1') else 9
        ck('FMEP FMB material profile table',h.config_count==want_cfg,actual=h.config_count,expected=want_cfg)
    rr=(outdir/f'{family}.RAB').read_bytes();ck('FMEP projected resource RAB',sha_bytes(rr)==rab_report['sha256'] and not rab_report.get('missing'),required=rab_report.get('required'))
    # Source-generated collision identity must converge on the public FMEP stem.
    mad=(outdir/f'{family}.MAD').read_bytes();occ=mad.count((stem+'.polymsh').encode('ascii'))
    ck('FMEP MAD body identity',occ==2,occurrences=occ,expected=2)
    try:
        payload=load_mad_payload(outdir/f'{family}.MAD');r=TagReader(payload);sy=[i for i,it in enumerate(r.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1]
        bc=-1
        if len(sy)==1:
            sa=r.dataStart+r.items[sy[0]].offset;ba=struct.unpack_from('<I',payload,sa+8)[0];bc=r.items[ba].count
        ck('FMEP MAD dedicated body count',bc==1,actual=bc,expected=1)
    except Exception as e:ck('FMEP MAD parse',False,error=str(e))
    wf=weather_report.get('files') or [];ck('FMEP weather output pair',len(wf)==2 and all((outdir/n).is_file() for n in wf),files=wf)
    return {'status':'PASS' if not bad else 'FAIL','checks':checks,'failures':bad}

def build_fmep_once(project_path:Path,outdir:Path,run_audits=True)->dict:
    p=json.loads(project_path.read_text(encoding='utf-8'));vr=editor_core.validate_project(p,project_path,True)
    if vr['status']!='PASS':fail('Editor project validation failed: '+json.dumps(vr['errors'],ensure_ascii=False))
    family=_base_policy(p);plan=editor_core.make_plan(p,project_path,True)
    resolved=[x for x in plan['assets'] if x['resolved_backend']=='fmep_v0']
    if len(p['assets'])!=1 or len(p['instances'])!=1 or len(resolved)!=1:fail('FMEP V0 dedicated assembler requires exactly one FMEP asset and one instance')
    a=p['assets'][0];ins=p['instances'][0];fm=a['fmep'];stem=fmep_family.normalize_stem(fm['stem']);sc=[float(x) for x in ins.get('scale',[1,1,1])]
    if max(abs(x-sc[0]) for x in sc[1:])>1e-6:fail('FMEP V0 requires uniform instance scale')
    scale=sc[0];src=_resolve_project_path(project_path,a['source']['path'])
    if src.suffix.casefold() not in {'.fbx', '.obj'}:fail('FMEP V0 dedicated source mesh must be FBX or OBJ')
    sg=_resolve_project_path(project_path,(p.get('build') or {}).get('fmep',{}).get('sgott_path',''));sg=fmep_family.resolve_sgott(sg)
    resources=None
    if fm.get('resource_rab'):
        resource_rab=_resolve_project_path(project_path,fm['resource_rab']);rab=resource_rab.read_bytes();rabrep=fmep_family.validate_resource_rab(rab,stem);rabrep['source_mode']='resource_rab'
    else:
        pa=fm.get('projected_arrays') or {};resources={k:_resolve_project_path(project_path,v).read_bytes() for k,v in pa.items()}
        rab,rabrep=fmep_family.build_projected_resource_rab(resources,stem);rabrep['source_mode']='projected_arrays'
    paint=None
    if fm.get('paint_profile_json'):
        if resources is None:fail('FMEP semantic paint sidecar requires explicit projected_arrays')
        paint_path=_resolve_project_path(project_path,fm['paint_profile_json'])
        paint=fmep_paint_profile.load_paint_profile(paint_path,array_validation=rabrep.get('array_validation'))
        if fm.get('material_profile')=='engine_resident_planar_paint_v1':
            if any(m.paint_mode!=0 for m in paint.materials):fail('engine_resident_planar_paint_v1 accepts planar paint layers only')
            if paint.report['required_max_local_arity']>4:fail('engine_resident_planar_paint_v1 supports at most four locally blended layers')
            if paint.report['required_max_local_arity']<2:fail('engine_resident_planar_paint_v1 currently requires at least two locally active layers; one-layer width1/cap2 is fail-closed pending Gate 05 FIX3 runtime')
    profile,base,rp,types=_profile_entries();prof=profile['profile']
    shutil.rmtree(outdir,ignore_errors=True);outdir.mkdir(parents=True)
    # Geometry/FMB: scale is baked once; MAPB carries translation/rotation only.
    fmb,fmbrep=fmep_source.build_fmb_from_mesh(src,scale=scale,anchor_policy=a.get('bake_anchor','top_center_aabb'),material_profile=fm['material_profile'],
                                               projected_materials=(paint.materials if paint else None),projected_orientations=(paint.orientations if paint else None),paint_grid=(paint.grid if paint else None))
    if paint is not None:fmbrep['paint_profile']=paint.report
    fmb_name=stem.upper()+'.FMB';(outdir/fmb_name).write_bytes(fmb)
    sgo,sgorep=fmep_family.compile_fmep_profile_sgo(stem,sg);ext=fmep_family.build_externals_sgo(stem)
    mb=fmep_family.build_mapb_fmep((prof/'Map/mapb.bin').read_bytes(),stem,sgo,ins['position'],ins.get('rotation_deg',[0,0,0]))
    support=fmep_family.deterministic_support_stem(a['id']);mo=fmep_family.build_mapo_fmep((prof/'Map/mapo.bin').read_bytes(),support)
    (outdir/f'{family}.MAC').write_bytes(fmep_family.build_mac_fmep(mb,ext,mo));(outdir/f'{family}.RAB').write_bytes(rab)
    # Collision uses the exact same baked uniform scale and public identity.
    variant=[{'id':a['id'],'stem':stem,'source_asset':a['id'],'scale':[scale,scale,scale]}]
    collision=_build_collision_compiled(p,variant,project_path);madrep=_mad_with_ordinals(prof/'Collision/floatingislands01.mad',collision,outdir/f'{family}.MAD')
    weatherrep=weather_adapter.build_weather(p,project_path,outdir,family,prof)
    graph=validate_fmep_dedicated(outdir,p,a,ins,stem,support,fmbrep,rabrep,weatherrep,family)
    if graph['status']!='PASS':fail('FMEP graph validation failed: '+json.dumps(graph['failures'],ensure_ascii=False))
    files={q.name:{'sha256':sha(q),'bytes':q.stat().st_size} for q in sorted(outdir.iterdir()) if q.is_file() and (q.name.startswith(family) or q.suffix.upper()=='.FMB')}
    audits={'status':'SKIPPED_DETERMINISM_LEG'} if not run_audits else v2core.run_mad_audits(outdir/f'{family}.MAD',outdir)
    runtime=('FMEP_GEOMETRY_COLLISION_MECHANISM_RUNTIME_POSITIVE_R2H__PLANAR_MULTILAYER_PAINT_OFFLINE_ONLY' if fm.get('material_profile')=='engine_resident_planar_paint_v1' else 'FMEP_GEOMETRY_COLLISION_RUNTIME_POSITIVE__CAP1_CFG6_PROJECTED_MATERIAL_RUNTIME_NEGATIVE_GATE05_FIX2')
    rep={'schema':'EDF6_MAP_EDITOR_FULL_MAP_ADAPTER_V0_5_FMEP_BUILD','status':'PASS','mode':'FMEP_V0_DEDICATED_SOURCE','project':p['project']['id'],'editor_warnings':plan.get('warnings',[]),'asset':{'id':a['id'],'stem':stem,'support_stem':support,'scale':scale,'source':str(src),'material_profile':fm['material_profile']},'sgott':sgorep,'fmb':fmbrep,'collision':collision,'rab':rabrep,'mad':madrep,'weather':weatherrep,'graph':graph,'mad_audits':audits,'files':files,'runtime_inheritance':runtime,'profile_lock_sha256':sha(prof/'PROFILE_LOCK.json')};writej(outdir/'BUILD_REPORT.json',rep);return rep

def validate_fmep_mixed(outdir:Path,p:dict,assets:list[dict],instances:list[dict],field:dict,
                        support_stem:str,fmb_report:dict,weather_report:dict,family:str)->dict:
    """Bounded physical graph check for Field + ordinary static resources (E2)."""
    checks=[];bad=[]
    def ck(name,ok,**kw):
        row={'check':name,'status':'PASS' if ok else 'FAIL',**kw};checks.append(row)
        if not ok:bad.append(row)
    mac=(outdir/f'{family}.MAC').read_bytes();blocks,_=v2core.parse_marc(mac)
    ck('mixed MAC includes FMB external registration',set(blocks)=={'grass.merge.sgo','map.mapb','externals.sgo','map.mapo'}
       and blocks.get('grass.merge.sgo')==v2core.GRASS_BYTES
       and blocks.get('externals.sgo')==fmep_family.build_externals_sgo(field['stem']))
    if 'map.mapb' not in blocks or 'map.mapo' not in blocks:
        return {'status':'FAIL','checks':checks,'failures':bad,
                'scope':'SOURCE_STRUCTURE_E2_ONLY__NOT_EDF6_RUNTIME_QUALIFIED'}
    mb=blocks['map.mapb'];mo=blocks['map.mapo'];t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb,0x18)
    aidx={a['id']:i for i,a in enumerate(assets)};m=len(assets);n=len(instances)
    ck('mixed MAPB/MAPO cardinality',t1c==m and t2c==n and v3.u32(mo,0x24)==m
       and v3.u32(mo,0x2c)==m and v3.u32(mo,0x0c)==n and v3._parse_t50_zero(mo,n))
    t1s=(t2o-t1o)//t1c if t1c else 0
    for j,a in enumerate(assets):
        row=t1o+j*t1s;is_field=a['id']==field['id']
        got=v3.relstr_field(mb,row+12);wanted=a['stem']+('.fmep' if is_field else '.mdx')
        ck('mixed MAPB asset '+a['id'],got==wanted and (not is_field or v3.u32(mb,row)==3),actual=got,expected=wanted)
    for j,inst in enumerate(instances):
        row=t2o+j*72;parent=row+v3.i32(mb,row)
        vals=list(struct.unpack_from('<6f',mb,row+4));wanted=inst['position']+inst['rotation_deg']
        ck('mixed MAPB instance '+inst['id'],parent==t1o+aidx[inst['asset']]*t1s
           and all(abs(x-y)<1e-4 for x,y in zip(vals,wanted)))
    objo,objc=struct.unpack_from('<II',mo,8)
    last=struct.unpack_from('<7I',mo,objo+(n-1)*28) if objc==n else ()
    trailer=struct.unpack_from('<4I',mo,objo+n*28) if objc==n and objo+n*28+16<=len(mo) else ()
    ck('mixed MAPO final neutral Field descriptor',instances[-1]['asset']==field['id']
       and last==(28,0,0,0,0,0,0) and trailer==(0,8,0,8))
    sloto,slotc=struct.unpack_from('<II',mo,0x20)
    for j,a in enumerate(assets):
        stem=support_stem if a['id']==field['id'] else a['stem']
        got=v3.relstr_base(mo,sloto+j*60,4)
        ck('mixed MAPO collision support '+a['id'],got==stem+'.hkt',actual=got)
    rab=(outdir/f'{family}.RAB').read_bytes()
    try:
        fmep_family.validate_resource_rab(rab,field['stem'])
        pr=parse_ssa_bytes(rab);by={_cf(e['name']):e for e in pr['entries']}
        ck('mixed RAB unique resources',len(by)==len(pr['entries']))
        for a in assets:
            if a['id']==field['id']:continue
            me=by.get(_cf(a['stem']+'.mdb'))
            ck('mixed RAB ordinary MODEL '+a['id'],me is not None)
            if me:
                raw=decompress(me['blob']) if me['blob'][:4]==b'CMPL' else me['blob']
                model=MDBModel(raw)
                for t in model.textures:
                    name=t['filename'];ck('mixed RAB sampler '+name,_cf(name) in by and _cf(name[:-4]+'.lod.dds') in by)
        ck('mixed RAB Field arrays',True)
    except Exception as exc:
        ck('mixed RAB closure',False,error=str(exc))
    fp=outdir/(field['stem'].upper()+'.FMB')
    ck('mixed physical FMB identity',fp.is_file() and sha(fp)==fmb_report['sha256']
       and fp.stat().st_size==fmb_report['bytes'])
    if fp.is_file():
        raw=fp.read_bytes();head=fmep_fmb.parse_header(raw)
        types=[struct.unpack_from('<I',raw,offset)[0] for offset in fmep_fmb.directory_offsets(raw,head)]
        leaves=fmb_report['leaf_partition']['final_leaf_count']
        ck('mixed FMB leaf/tree',types.count(fmep_fmb.FMB_LEAF_TYPE)==leaves
           and types.count(fmep_fmb.FMB_TREE_TYPE)==max(0,leaves-1))
        ck('mixed FMB material table',head.config_count==21 if field['material_profile']=='engine_resident_planar_paint_v1'
           else head.config_count==9)
    mad=(outdir/f'{family}.MAD').read_bytes()
    try:
        payload=load_mad_payload(outdir/f'{family}.MAD');reader=TagReader(payload)
        systems=[i for i,it in enumerate(reader.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1]
        bc=-1
        if len(systems)==1:
            base=reader.dataStart+reader.items[systems[0]].offset
            bc=reader.items[struct.unpack_from('<I',payload,base+8)[0]].count
        ck('mixed MAD body count',bc==m,actual=bc,expected=m)
    except Exception as exc:
        ck('mixed MAD body parse',False,error=str(exc))
    for a in assets:
        ck('mixed MAD identity '+a['id'],mad.count((a['stem']+'.polymsh').encode('ascii'))==2)
    wf=weather_report.get('files') or []
    ck('mixed weather pair',len(wf)==2 and all((outdir/name).is_file() for name in wf))
    return {'status':'PASS' if not bad else 'FAIL','checks':checks,'failures':bad,
            'scope':'SOURCE_STRUCTURE_E2_ONLY__NOT_EDF6_RUNTIME_QUALIFIED'}


def build_fmep_mixed_once(project_path:Path,outdir:Path,run_audits=True)->dict:
    """Opt-in P1-03 offline assembler: one authored Field + ordinary static.

    Full public Map Bridge intentionally still rejects this combination until
    physical native profile, Windows and EDF6 qualification. No new FMB/MDB,
    RAB, MAD, MAPB/MAPO or MAC writer is introduced here.
    """
    p=json.loads(project_path.read_text(encoding='utf-8'))
    vr=editor_core.validate_project(p,project_path,True)
    if vr['status']!='PASS':fail('Editor project validation failed: '+json.dumps(vr['errors'],ensure_ascii=False))
    plan=editor_core.make_plan(p,project_path,True)
    if plan['status']!='PASS':fail('mixed Field backend plan failed')
    policy=((p.get('build') or {}).get('backend_policy') or {})
    if policy.get('allow_mixed_fmep_offline') is not True and policy.get('allow_mixed_fmep_bundle') is not True:fail('mixed Field is an explicit offline-only or bundle-qualified opt-in')
    resolved={row['asset_id']:row['resolved_backend'] for row in plan['assets']}
    field_assets=[a for a in p['assets'] if resolved[a['id']]=='fmep_v0']
    resolved_set=set(resolved.values())
    if len(field_assets)!=1 or len(p['assets'])<2 or not resolved_set.issubset({'fmep_v0','static_mdb_v1','native_reuse_v2'}) or 'static_mdb_v1' not in resolved_set:
        fail('mixed Field E2 requires exactly one Field and at least one ordinary static asset')
    a=field_assets[0];placements=[i for i in p['instances'] if i['asset_ref']==a['id']]
    if len(placements)!=1:fail('mixed Field E2 requires exactly one Field placement')
    ins=placements[0];fm=a['fmep'];stem=fmep_family.normalize_stem(fm['stem'])
    if fm['material_profile']!='engine_resident_planar_paint_v1':
        fail('mixed Field E2 requires explicit planar multi-layer paint, not runtime-negative cap1 or diagnostic profile')
    scales=[float(x) for x in ins.get('scale',[1,1,1])]
    if max(abs(x-scales[0]) for x in scales[1:])>1e-6:fail('mixed Field E2 requires uniform scale')
    src=_resolve_project_path(project_path,a['source']['path'])
    if src.suffix.casefold() not in {'.fbx', '.obj'}:fail('mixed Field E2 source mesh must be FBX or OBJ')
    sg=_resolve_project_path(project_path,(p.get('build') or {}).get('fmep',{}).get('sgott_path',''))
    sg=fmep_family.resolve_sgott(sg)
    pa=fm.get('projected_arrays') or {}
    if set(pa)!=set(('color','color_lod','normal','normal_lod')) or not fm.get('paint_profile_json'):
        fail('mixed Field E2 requires four projected arrays and semantic paint sidecar')
    resources={k:_resolve_project_path(project_path,v).read_bytes() for k,v in pa.items()}
    field_rab,field_rabrep=fmep_family.build_projected_resource_rab(resources,stem)
    paint=fmep_paint_profile.load_paint_profile(_resolve_project_path(project_path,fm['paint_profile_json']),
                                              array_validation=field_rabrep.get('array_validation'))
    if any(row.paint_mode!=0 for row in paint.materials) or not 2<=paint.report['required_max_local_arity']<=4:
        fail('mixed Field E2 requires 2–4 locally active planar layers')
    family=_base_policy(p)
    profile,base,rp,types=_profile_entries();prof=profile['profile']
    shutil.rmtree(outdir,ignore_errors=True);outdir.mkdir(parents=True)
    compiled_dir=outdir/'CompiledAssets';compiled_dir.mkdir(parents=True,exist_ok=True)
    # The generic MAPB static SGO replaces a *fixed-width* 16-char identity.
    # The existing static MDB compiler deliberately accepts shorter default
    # stems, so only this opt-in Field path supplies a canonical one. Keep
    # authored source paths relative to the original project directory.
    cache_v2_dir=_native_v2_cache_dir(p,project_path)
    native_v2_ids={x['id'] for x in p['assets'] if resolved[x['id']]=='native_reuse_v2'}
    compiler_project=deepcopy(p)
    compiler_project['assets']=[x for x in compiler_project['assets'] if x['id']!=a['id'] and x['id'] not in native_v2_ids]
    compiler_project['instances']=[x for x in compiler_project['instances'] if x['asset_ref']!=a['id'] and x['asset_ref'] not in native_v2_ids]
    for ordinary in compiler_project['assets']:
        explicit=ordinary.get('edf_stem')
        if explicit is not None:
            if not isinstance(explicit,str) or not re.fullmatch(r'[a-z0-9_]{16}',explicit):
                fail(f'mixed Field static asset {ordinary["id"]}: explicit edf_stem must be 16 lowercase ASCII characters')
        else:
            ordinary['edf_stem']=stem16(ordinary['id'],None)
    compiler_input=compiled_dir/'mixed_static_compiler_project.json'
    writej(compiler_input,compiler_project)
    cp=subprocess.run([sys.executable,str(STATIC_TOOL),str(compiler_input),str(compiled_dir),
                       '--source-root',str(project_path.parent.resolve())],
                      capture_output=True,text=True)
    if cp.returncode:fail('mixed Field static_mdb adapter failed: '+cp.stdout[-4000:]+cp.stderr[-2000:])
    srep=json.loads((compiled_dir/'ASSET_BUILD_REPORT.json').read_text(encoding='utf-8'))
    ordinary_project={**p,'assets':[x for x in p['assets'] if x['id']!=a['id']],
                      'instances':[x for x in p['instances'] if x['asset_ref']!=a['id']]}
    if cache_v2_dir is not None:
        authored,ordinary_instances,v2placements=_variant_layout_v2(ordinary_project,srep)
    else:
        authored,ordinary_instances=_variant_layout(ordinary_project,srep)
        v2placements=[]
    for row in authored:row['backend']='static_mdb_v1'
    field_variant={'id':a['id'],'stem':stem,'source_asset':a['id'],'scale':scales,'backend':'fmep_v0'}
    assets=[*authored,field_variant]
    instances=[*ordinary_instances,{'id':ins['id'],'asset':a['id'],
                                   'position':[float(x) for x in ins['position']],
                                   'rotation_deg':[float(x) for x in ins.get('rotation_deg',[0,0,0])]}]
    fmb,fmbrep=fmep_source.build_fmb_from_mesh(src,scale=scales[0],
         anchor_policy=a.get('bake_anchor','top_center_aabb'),material_profile=fm['material_profile'],
         projected_materials=paint.materials,projected_orientations=paint.orientations,paint_grid=paint.grid)
    fmbrep['paint_profile']=paint.report
    (outdir/(stem.upper()+'.FMB')).write_bytes(fmb)
    field_sgo,sgorep=fmep_family.compile_fmep_profile_sgo(stem,sg)
    support=fmep_family.deterministic_support_stem(a['id'])
    mb,mo,mixedrep=fmep_family.build_mixed_map_structures(
        (prof/'Map/mapb.bin').read_bytes(),(prof/'Map/mapo.bin').read_bytes(),
        assets,instances,field_asset_id=a['id'],field_profile_sgo=field_sgo,field_support_stem=support)
    # Only ordinary static assets receive the existing terrain collision-role profile.
    mb,terrainrep=_apply_terrain_semantic_profile(mb,p,assets)
    ext=fmep_family.build_externals_sgo(stem)
    (outdir/f'{family}.MAC').write_bytes(fmep_family.build_mac_fmep(mb,ext,mo))
    ordinary_rab,ordinary_rabrep=_build_rab_general(p,authored,compiled_dir,project_path,rp,types)
    rab,rabrep=fmep_family.merge_mixed_field_resources(ordinary_rab,field_rab,stem)
    (outdir/f'{family}.RAB').write_bytes(rab)
    collision=_build_collision_compiled(p,assets,project_path)
    madrep=_mad_with_ordinals(prof/'Collision/floatingislands01.mad',collision,outdir/f'{family}.MAD')
    weatherrep=weather_adapter.build_weather(p,project_path,outdir,family,prof)
    graph=validate_fmep_mixed(outdir,p,assets,instances,field_variant|{'material_profile':fm['material_profile']},
                              support,fmbrep,weatherrep,family)
    if graph['status']!='PASS':fail('mixed Field graph closure failed: '+json.dumps(graph['failures'],ensure_ascii=False))
    appendrep=None
    if cache_v2_dir is not None and v2placements:
        appendrep=native_v2_product.append_product_build(outdir=outdir,family=family,cache_dir=cache_v2_dir,placements=v2placements,project_id=p['project']['id'])
        madrep={'authored_base':madrep,'native_v2_append':appendrep['mad']}
        rabrep={'authored_base':rabrep,'native_v2_append':appendrep['rab']}
        mixedrep={'authored_base':mixedrep,'native_v2_append':{'mapb':appendrep['mapb'],'mapo':appendrep['mapo']}}
    files={q.name:{'sha256':sha(q),'bytes':q.stat().st_size} for q in sorted(outdir.iterdir())
           if q.is_file() and (q.name.startswith(family) or q.suffix.upper()=='.FMB')}
    audits={'status':'SKIPPED_DETERMINISM_LEG'} if not run_audits else v2core.run_mad_audits(outdir/f'{family}.MAD',outdir)
    rep={'schema':'EDF6_MAP_EDITOR_FULL_MAP_ADAPTER_V0_6_5_MIXED_FMEP_E2_BUILD',
         'status':'PASS','mode':'GENERAL_STATIC_WITH_FIELD_E2_EXPERIMENTAL','project':p['project']['id'],
         'editor_warnings':plan.get('warnings',[]),'assets':assets,'instances':instances,
         'field':{'stem':stem,'support_stem':support,'source':str(src),'material_profile':fm['material_profile']},
         'static_mdb':srep,'fmep_fmb':fmbrep,'fmep_sgo':sgorep,'fmep_source_rab':field_rabrep,
         'ordinary_rab':ordinary_rabrep,'rab':rabrep,'mixed_map':mixedrep,
         'terrain_collision_profile':terrainrep,'collision':collision,'mad':madrep,
         'weather':weatherrep,'graph':graph,'mad_audits':audits,'files':files,
         'runtime_inheritance':'MIXED_FIELD_STATIC_SOURCE_E2_ONLY__WINDOWS_AND_EDF6_NOT_QUALIFIED',
         'profile_lock_sha256':sha(prof/'PROFILE_LOCK.json')}
    writej(outdir/'BUILD_REPORT.json',rep)
    return rep


def build_general_once(project_path:Path,outdir:Path,run_audits=True)->dict:
    p=json.loads(project_path.read_text(encoding='utf-8'));vr=editor_core.validate_project(p,project_path,True)
    if vr['status']!='PASS':fail('Editor project validation failed: '+json.dumps(vr['errors'],ensure_ascii=False))
    family=_base_policy(p);plan=editor_core.make_plan(p,project_path,True)
    allowed=('static_mdb_v1','native_reuse_v1','native_reuse_v2')
    unsupported=[x for x in plan['assets'] if x['resolved_backend'] not in allowed]
    if unsupported:fail('general assembler unsupported backends: '+json.dumps(unsupported,ensure_ascii=False))
    has_v1=any(x['resolved_backend']=='native_reuse_v1' for x in plan['assets'])
    has_v2=any(x['resolved_backend']=='native_reuse_v2' for x in plan['assets'])
    if has_v1 and has_v2:fail('native_reuse_v1 and native_reuse_v2 may not be mixed in one ordinary product build')
    cache_dir=_native_cache_dir(p,project_path) if has_v1 else None;cache=native_cache_mod.load_cache(cache_dir) if cache_dir else None
    cache_v2_dir=_native_v2_cache_dir(p,project_path) if has_v2 else None;cache_v2=native_cache_v2_mod.load_cache(cache_v2_dir) if cache_v2_dir else None
    shutil.rmtree(outdir,ignore_errors=True);outdir.mkdir(parents=True);compiled_dir=outdir/'CompiledAssets'
    cmd=[sys.executable,str(STATIC_TOOL),str(project_path),str(compiled_dir)];cp=subprocess.run(cmd,capture_output=True,text=True)
    if cp.returncode!=0:fail('static_mdb adapter failed: '+cp.stdout[-4000:]+cp.stderr[-2000:])
    srep=json.loads((compiled_dir/'ASSET_BUILD_REPORT.json').read_text(encoding="utf-8"))
    v2placements=[]
    if has_v2:
        assets,instances,v2placements=_variant_layout_v2(p,srep)
    elif has_v1:
        assets,instances=_variant_layout_mixed(p,srep)
    else:
        assets,instances=_variant_layout(p,srep)
        for a in assets:a['backend']='static_mdb_v1'
    profile,base,rp,types=_profile_entries();prof=profile['profile']
    authored=[a for a in assets if a.get('backend')=='static_mdb_v1']
    native=[a for a in assets if a.get('backend')=='native_reuse_v1']
    collision=_build_collision_compiled(p,authored,project_path) if authored else []
    mapproj={'assets':[{'id':a['id'],'stem':a['stem']} for a in assets],'instances':instances}
    if has_v1:
        mb,mbrep=native_mixed.build_mapb_mixed((prof/'Map/mapb.bin').read_bytes(),assets,instances,cache,p['project']['id'])
        mo,morep=native_mixed.build_mapo_mixed((prof/'Map/mapo.bin').read_bytes(),assets,instances,cache_dir,cache)
    else:
        mb=v3.build_mapb_generic((prof/'Map/mapb.bin').read_bytes(),mapproj);mo=v3.build_mapo_generic((prof/'Map/mapo.bin').read_bytes(),mapproj);mbrep=morep=None
    mb,terrainrep=_apply_terrain_semantic_profile(mb,p,assets)
    (outdir/f'{family}.MAC').write_bytes(v2core.build_mac_conservative(mb,mo))
    if authored:
        arab,arabrep=_build_rab_general(p,authored,compiled_dir,project_path,rp,types)
    else:
        arab=build_ssa([],rp['ver'],rp['types'],preserve_order=True);arabrep={'entries':0,'resource_names':[]}
    if has_v1:
        nrab=(cache_dir/cache['files']['native_resources']).read_bytes();rab,rabrep=native_mixed.merge_rab(arab,nrab)
    else:
        rab,rabrep=arab,arabrep
    (outdir/f'{family}.RAB').write_bytes(rab)
    if has_v1:
        madrep=native_mixed.build_mixed_mad(cache_dir/cache['files']['source_collision'],collision,outdir/f'{family}.MAD',V3ROOT/'Schema/EDF6_HAVOK_2020_COLLISION_SCHEMA.json')
    else:
        madrep=_mad_with_ordinals(prof/'Collision/floatingislands01.mad',collision,outdir/f'{family}.MAD')
    weatherrep=weather_adapter.build_weather(p,project_path,outdir,family,prof)

    # Prove the ordinary authored product before the V2 append so the V2 layer cannot mask
    # a regression in Terrain/static semantics.
    if has_v2:
        base_graph=validate_general(outdir,p,assets,instances,base,weatherrep,family)
        if base_graph['status']!='PASS':fail('ordinary base graph validation failed before V2 append: '+json.dumps(base_graph['failures'],ensure_ascii=False))
        v2core.run_mad_audits(outdir/f'{family}.MAD',outdir)
        if (outdir/'MAD_BROADPHASE.json').is_file():
            (outdir/'MAD_BROADPHASE_AUTHORED.json').write_bytes((outdir/'MAD_BROADPHASE.json').read_bytes())
        p['_pre_v2_item_count']=len(TagReader(load_mad_payload(outdir/f'{family}.MAD')).items)
        appendrep=native_v2_product.append_product_build(outdir=outdir,family=family,cache_dir=cache_v2_dir,placements=v2placements,project_id=p['project']['id'])
        graph=validate_v2_product(outdir,p,assets,instances,v2placements,appendrep,weatherrep,family)
        p.pop('_pre_v2_item_count', None)
        if graph['status']!='PASS':fail('V2 product graph validation failed: '+json.dumps(graph['failures'],ensure_ascii=False))
        madrep={'authored_base':madrep,'native_v2_append':appendrep['mad']}
        rabrep={'authored_base':arabrep,'native_v2_append':appendrep['rab']}
        mbrep=appendrep['mapb'];morep=appendrep['mapo']
    else:
        appendrep=None;base_graph=None
        graph=validate_mixed(outdir,p,assets,instances,weatherrep,cache,family) if has_v1 else validate_general(outdir,p,assets,instances,base,weatherrep,family)
        if graph['status']!='PASS':fail('general graph validation failed: '+json.dumps(graph['failures'],ensure_ascii=False))

    files={q.name:{'sha256':sha(q),'bytes':q.stat().st_size} for q in sorted(outdir.glob(family+'*')) if q.is_file()}
    if not run_audits:
        audits={'status':'SKIPPED_DETERMINISM_LEG'};runtime_inheritance='NOT_EVALUATED_DETERMINISM_LEG'
    elif has_v2:
        audits=graph['mad_audits'];runtime_inheritance='V26_5_FIX4_TERRAIN_PLUS_NATIVE_REUSE_V2_RUNTIME_PASS__ORDINARY_BLENDER_PRODUCT_INTEGRATION_OFFLINE_PASS__EXACT_CURRENT_PRODUCT_RUNTIME_SMOKE_PENDING'
    elif not has_v1 and _family_files_normalized_to_oracle(files,family)==R4C_EXACT:
        audits={'status':'PASS_BY_PAYLOAD_IDENTITY_RUNTIME_POSITIVE_R4C','authority':'EDF6_SWORDSTRIKE_ISLAND4_R4C_X20_ISLAND_ONLY_RUNTIME_2026-09-11','note':'All five family payloads are byte-exact to the runtime-positive R4C baseline after normalizing the product family filename prefix; physical family identity itself is separately runtime-positive.'};runtime_inheritance='R4C_PAYLOAD_RUNTIME_POSITIVE__PHYSICAL_FAMILY_IDENTITY_RUNTIME_POSITIVE__EXACT_CURRENT_PRODUCT_BUILD_OFFLINE_ONLY'
    else:
        audits=v2core.run_mad_audits(outdir/f'{family}.MAD',outdir);runtime_inheritance='NATIVE_REUSE_V1_CURRENT_PRODUCT_RUNTIME_PASS__CURRENT_BUILD_OFFLINE_UNLESS_SEPARATELY_QUALIFIED' if has_v1 else 'NONE__OFFLINE_BUILD_ONLY_UNLESS_SEPARATELY_QUALIFIED'
    mode='GENERAL_MIXED_NATIVE_REUSE_V2' if has_v2 else ('GENERAL_MIXED_SOURCE' if has_v1 else 'GENERAL_STATIC_SOURCE')
    rep={'schema':'EDF6_MAP_EDITOR_FULL_MAP_ADAPTER_V0_6_5_BUILD','status':'PASS','mode':mode,'project':p['project']['id'],'editor_warnings':plan.get('warnings',[]),'assets':assets,'instances':instances,'static_mdb':srep,
         'native_cache':({'path':str(cache_dir),'profiles':sorted({a['catalog_id'] for a in native}),'content_policy':cache.get('content_policy')} if has_v1 else None),
         'native_cache_v2':({'path':str(cache_v2_dir),'profile_ids':sorted({x['profile_id'] for x in v2placements}),'placements':v2placements,'content_policy':cache_v2.get('content_policy')} if has_v2 else None),
         'native_reuse_v2_append':appendrep,'ordinary_base_graph':base_graph,'mapb':mbrep,'mapo':morep,'terrain_collision_profile':terrainrep,'collision':collision,'rab':rabrep,'mad':madrep,'weather':weatherrep,'mad_audits':audits,'graph':graph,'files':files,'runtime_inheritance':runtime_inheritance,'profile_lock_sha256':sha(prof/'PROFILE_LOCK.json')}
    writej(outdir/'BUILD_REPORT.json',rep);return rep

def _resolve_runtime_profile(project:dict)->Path:
    global PROFILE_ROOT
    prof=PACKAGED_PROFILE_ROOT/'Profile'/'Weather'
    if (prof/'fine.mae').exists() or (prof/'fine.rab').exists():
        fail('release package unexpectedly contains EDF6 Fine compatibility payload')
    # Every weather mode is source-owned (frozen Fine was removed 2026-12-11), so builds use only
    # the packaged geometry/collision/RAB scaffold and never reconstruct Fine from the CPK.
    weather_adapter.normalize_weather_spec(project)
    PROFILE_ROOT=PACKAGED_PROFILE_ROOT
    os.environ['EDF6_BLANK_PROFILE_ROOT']=str(PROFILE_ROOT)
    return PROFILE_ROOT


def build_once(project_path:Path,outdir:Path,force_general=False,run_audits=True):
    p=json.loads(project_path.read_text(encoding='utf-8'));family=_product_family(p);_resolve_runtime_profile(p)
    vr=editor_core.validate_project(p,project_path,True)
    if vr['status']=='PASS':
        pl=editor_core.make_plan(p,project_path,True)
        if any(x['resolved_backend']=='fmep_v0' for x in pl.get('assets',[])):
            rep=(build_fmep_mixed_once(project_path,outdir,run_audits=run_audits)
                 if len(pl['assets'])>1 else build_fmep_once(project_path,outdir,run_audits=run_audits))
            rep=runtime_authoring_extensions.apply_runtime_authoring_extensions(project_path,outdir,rep,family)
            return _finalize_family_identity(outdir,rep,family)
    # force_general is kept for existing callers; the frozen-Fine V0.1 compat route was removed.
    rep=build_general_once(project_path,outdir,run_audits=run_audits)
    rep=runtime_authoring_extensions.apply_runtime_authoring_extensions(project_path,outdir,rep,family)
    return _finalize_family_identity(outdir,rep,family)


def _restore_post_determinism_metadata(rep:dict,outdir:Path)->dict:
    family=validate_map_family(((rep.get('family_identity') or {}).get('product_family')))
    mode=rep.get('mode')
    if mode=='FMEP_V0_DEDICATED_SOURCE':
        rep['mad_audits']=v2core.run_mad_audits(outdir/f'{family}.MAD',outdir)
        profile=((rep.get('asset') or {}).get('material_profile'))
        rep['runtime_inheritance']=('FMEP_GEOMETRY_COLLISION_MECHANISM_RUNTIME_POSITIVE_R2H__PLANAR_MULTILAYER_PAINT_OFFLINE_ONLY' if profile=='engine_resident_planar_paint_v1' else 'FMEP_GEOMETRY_COLLISION_RUNTIME_POSITIVE__CAP1_CFG6_PROJECTED_MATERIAL_RUNTIME_NEGATIVE_GATE05_FIX2')
        return rep
    if mode=='GENERAL_STATIC_WITH_FIELD_E2_EXPERIMENTAL':
        rep['mad_audits']=v2core.run_mad_audits(outdir/f'{family}.MAD',outdir)
        rep['runtime_inheritance']='MIXED_FIELD_STATIC_SOURCE_E2_ONLY__WINDOWS_AND_EDF6_NOT_QUALIFIED'
        return rep
    if mode not in ('GENERAL_STATIC_SOURCE','GENERAL_MIXED_SOURCE','GENERAL_MIXED_NATIVE_REUSE_V2'):
        return rep
    if mode=='GENERAL_STATIC_SOURCE' and _family_files_normalized_to_oracle(rep.get('files') or {},family)==R4C_EXACT:
        rep['mad_audits']={'status':'PASS_BY_PAYLOAD_IDENTITY_RUNTIME_POSITIVE_R4C','authority':'EDF6_SWORDSTRIKE_ISLAND4_R4C_X20_ISLAND_ONLY_RUNTIME_2026-09-11','note':'All five family payloads are byte-exact to the runtime-positive R4C baseline after normalizing the product family filename prefix; no redundant heavy MAD audit rerun required.'}
        rep['runtime_inheritance']='R4C_PAYLOAD_RUNTIME_POSITIVE__PHYSICAL_FAMILY_IDENTITY_RUNTIME_POSITIVE__EXACT_CURRENT_PRODUCT_BUILD_OFFLINE_ONLY'
        return rep
    rep['mad_audits']=v2core.run_mad_audits(outdir/f'{family}.MAD',outdir)
    rep['runtime_inheritance']=('V26_5_FIX4_TERRAIN_PLUS_NATIVE_REUSE_V2_RUNTIME_PASS__ORDINARY_BLENDER_PRODUCT_INTEGRATION_OFFLINE_PASS__EXACT_CURRENT_PRODUCT_RUNTIME_SMOKE_PENDING' if mode=='GENERAL_MIXED_NATIVE_REUSE_V2' else ('NATIVE_REUSE_V1_CURRENT_PRODUCT_RUNTIME_PASS__CURRENT_BUILD_OFFLINE_UNLESS_SEPARATELY_QUALIFIED' if mode=='GENERAL_MIXED_SOURCE' else 'NONE__OFFLINE_BUILD_ONLY_UNLESS_SEPARATELY_QUALIFIED'))
    return rep

def build(project_path:Path,outdir:Path,force_general=False,determinism=False)->dict:
    project_path=project_path.resolve();outdir=outdir.resolve()
    if not determinism:
        return build_once(project_path,outdir,force_general,run_audits=True)
    work=outdir.parent/(outdir.name+'__determinism');shutil.rmtree(work,ignore_errors=True);work.mkdir(parents=True);args=[]
    if force_general:args=['--force-general']
    legs=[]
    for leg in ('A','B'):
        cmd=[sys.executable,str(Path(__file__).resolve()),'--single','--skip-audits',str(project_path),str(work/leg),*args]
        cp=subprocess.run(cmd,capture_output=True,text=True,timeout=300)
        if cp.returncode!=0:fail(f'determinism leg {leg} failed\n{cp.stdout[-6000:]}\n{cp.stderr[-3000:]}')
        legs.append(json.loads((work/leg/'BUILD_REPORT.json').read_text(encoding="utf-8")))
    if legs[0]['files']!=legs[1]['files']:fail('deterministic five-file mismatch')
    shutil.rmtree(outdir,ignore_errors=True);shutil.copytree(work/'A',outdir);rep=json.loads((outdir/'BUILD_REPORT.json').read_text(encoding="utf-8"))
    rep=_restore_post_determinism_metadata(rep,outdir)
    rep['deterministic_double_build']='PASS_FRESH_PROCESS_A_B';writej(outdir/'BUILD_REPORT.json',rep);shutil.rmtree(work);return rep

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--single',action='store_true');ap.add_argument('--force-general',action='store_true');ap.add_argument('--skip-audits',action='store_true');ap.add_argument('--determinism',action='store_true');ap.add_argument('project');ap.add_argument('output');ns=ap.parse_args()
    try:
        r=build_once(Path(ns.project),Path(ns.output),ns.force_general,run_audits=not ns.skip_audits) if ns.single else build(Path(ns.project),Path(ns.output),ns.force_general,determinism=ns.determinism)
        print(json.dumps({'status':'PASS','mode':r['mode'],'project':r['project'],'files':r['files'],'graph':r['graph'] if isinstance(r['graph'],str) else r['graph']['status'],'mad_audits':r['mad_audits']['status'],'determinism':r.get('deterministic_double_build')},indent=2));return 0
    except Exception as e:
        print(json.dumps({'status':'FAIL','error':str(e)},ensure_ascii=False));return 2
if __name__=='__main__':raise SystemExit(main())
