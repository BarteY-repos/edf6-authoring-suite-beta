#!/usr/bin/env python3
from __future__ import annotations
import argparse,hashlib,json,math,os,re,shutil,sys,tempfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT/'Core'))
import edf6_editor_core as editor_core

V3ROOT=ROOT/'Backends'/'full_map_v3'
PROFILE_ROOT=ROOT/'Backends'/'clean_p7_profile'
sys.path.insert(0,str(V3ROOT/'Tools'))
sys.path.insert(0,str(V3ROOT/'CompilerRuntime'))
os.environ['EDF6_BLANK_PROFILE_ROOT']=str(PROFILE_ROOT)
import V3GenericBackend as v3
import V2Core as v2core

ORACLE_FAMILY='IG_FLOATINGISLANDS01'
WEATHER='fine'
TEXTURES={'albedo':'fi_surface01-df.dds','normal':'fi_surface01-nm.dds','mask':'fi_surface01-msk.dds'}

def sha_bytes(b): return hashlib.sha256(b).hexdigest()
def sha(p): return sha_bytes(Path(p).read_bytes())
def writej(p,x):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(x,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
def fail(msg): raise ValueError(msg)

def stem16(asset_id:str, requested:str|None, variant_key:str='')->str:
    if requested and not variant_key:
        s=requested
        if not re.fullmatch(r'[a-z0-9_]{16}',s):
            fail(f"asset {asset_id}: edf_stem must be exactly 16 lowercase [a-z0-9_] for Full Map Adapter v0.1")
        return s
    base=re.sub(r'[^a-z0-9_]+','_',asset_id.lower()).strip('_') or 'asset'
    seed=asset_id+'|'+variant_key
    h=hashlib.sha256(seed.encode()).hexdigest()[:6]
    prefix=('ed_'+base)[:9].ljust(9,'_')
    return (prefix+'_'+h)[:16]

def _mat_ok(mat:dict|None)->bool:
    if not mat:return False
    if mat.get('kind') not in ('edf6_static_opaque','legacy_surface','legacy_static_noao_v1'):return False
    return all(str(mat.get(k,'')).casefold()==v.casefold() for k,v in TEXTURES.items())

def translate_project(project_path:Path, workspace:Path)->tuple[dict,dict]:
    p=json.loads(project_path.read_text(encoding='utf-8'))
    vr=editor_core.validate_project(p,project_path)
    if vr['status']!='PASS': fail("Editor project validation failed: "+json.dumps(vr['errors'],ensure_ascii=False))
    plan=editor_core.make_plan(p,project_path,False)
    if plan['status']!='PASS': fail("Editor backend plan failed")
    meta=p['project']
    if meta.get('map_family')!=ORACLE_FAMILY: fail(f"Historical standalone Full Map Adapter v0.1 oracle path is locked to profile family {ORACLE_FAMILY}")
    if str(meta.get('weather','fine')).lower()!=WEATHER: fail("Full Map Adapter v0.1 currently supports weather=fine only")
    if p.get('build',{}).get('shim_policy','conservative')!='conservative': fail("Only conservative loader ABI is production-qualified")
    resolved={x['asset_id']:x['resolved_backend'] for x in plan['assets']}
    assets_by={a['id']:a for a in p['assets']}
    inst_by={a['id']:[] for a in p['assets']}
    for ins in p['instances']: inst_by[ins['asset_ref']].append(ins)

    legacy_assets=[]
    legacy_instances=[]
    variants={}
    source_root=project_path.parent
    assetdir=workspace/'Assets';assetdir.mkdir(parents=True,exist_ok=True)

    for aid,a in assets_by.items():
        if resolved[aid] != 'static_mdb_v1':
            fail(f"asset {aid}: Full Map Adapter v0.1 assembles authored static_mdb_v1 only; got {resolved[aid]}")
        src=a.get('source',{})
        if src.get('mode')!='mesh_file': fail(f"asset {aid}: source mode must be mesh_file in v0.1")
        sp=(source_root/src['path']).resolve()
        if not sp.is_file(): fail(f"asset {aid}: source missing {sp}")
        if sp.suffix.lower()!='.obj':
            fail(f"asset {aid}: full-map v0.1 V3 assembly bridge currently accepts OBJ; FBX visual compiler is qualified separately and will be joined next")
        col=a.get('collision',{'mode':'render_mesh'})
        if col.get('mode')!='render_mesh':
            fail(f"asset {aid}: full-map v0.1 requires collision.mode=render_mesh; dedicated source_mesh join is next")
        mr=a.get('material_ref');mat=(p.get('materials') or {}).get(mr)
        if not _mat_ok(mat):
            fail(f"asset {aid}: v0.1 full-map assembly uses exact runtime-positive fi_surface01 material family")
        uv=a.get('uv') or {'mode':'world_box','meters_per_tile':6.0}
        scales=[]
        for ins in inst_by[aid]:
            sc=tuple(float(x) for x in ins.get('scale',[1,1,1]))
            if sc not in scales:scales.append(sc)
        for sc in scales:
            key=(aid,sc)
            vk='' if len(scales)==1 else repr(sc)
            st=stem16(aid,a.get('edf_stem'),vk)
            # collision-safe and deterministic local copy name
            objname=st+'.obj'
            shutil.copy2(sp,assetdir/objname)
            va={'id':aid if len(scales)==1 else aid+'@'+','.join(f'{x:g}' for x in sc),
                'stem':st,'obj':f'EditorAdapterWorkspace/Assets/{objname}','scale':list(sc),'uv':uv}
            variants[key]=va['id'];legacy_assets.append(va)

    for ins in p['instances']:
        sc=tuple(float(x) for x in ins.get('scale',[1,1,1]))
        legacy_instances.append({'id':ins['id'],'asset':variants[(ins['asset_ref'],sc)],
                                 'position':[float(x) for x in ins['position']],
                                 'rotation_deg':[float(x) for x in ins.get('rotation_deg',[0,0,0])]})
    lp={'schema':'EDF6_GENERIC_BLANK_PROJECT_V3','name':meta.get('display_name',meta['id']),
        'map_family':ORACLE_FAMILY,'weather':WEATHER,'assets':legacy_assets,'instances':legacy_instances,
        'material_policy':'frozen_project_surface01',
        'milestone_scope':'Editor Core v0.1 -> recovered runtime-positive Generic V3 assembly adapter'}
    translation={'editor_project_id':meta['id'],'assets_in':len(p['assets']),'asset_variants_out':len(legacy_assets),
                 'instances':len(legacy_instances),'resolved_backends':resolved,
                 'limitations':['OBJ only in full-map bridge v0.1','collision render_mesh only','exact fi_surface01 compatibility material only',
                                'IG_FLOATINGISLANDS01 + fine + conservative ABI only']}
    return lp,translation

def build(project_path:Path,outdir:Path)->dict:
    project_path=project_path.resolve();outdir=outdir.resolve()
    tmp=outdir.parent/(outdir.name+'__workspace')
    if tmp.exists():shutil.rmtree(tmp)
    if outdir.exists():shutil.rmtree(outdir)
    tmp.mkdir(parents=True)
    lp,trans=translate_project(project_path,tmp)
    lproj=tmp/'project_v3.json';writej(lproj,lp)
    # V3 source resolution is relative to its PACK. Use an ephemeral workspace inside vendored backend.
    legacywork=V3ROOT/'EditorAdapterWorkspace'
    if legacywork.exists():shutil.rmtree(legacywork)
    shutil.copytree(tmp,legacywork)
    legacy_project=legacywork/'project_v3.json'
    old_project=v3.PROJECT
    try:
        v3.PROJECT=legacy_project
        profile=v2core.load_profile()
        a=tmp/'BuildA';b=tmp/'BuildB'
        ra=v3.compile_candidate(profile,a); rb=v3.compile_candidate(profile,b)
        if ra['files']!=rb['files']: fail("deterministic double-build mismatch")
        shutil.copytree(a,outdir)
    finally:
        v3.PROJECT=old_project
        shutil.rmtree(legacywork,ignore_errors=True)
    # Replace inherited report with adapter report; preserve underlying report.
    underlying=json.loads((outdir/'BUILD_REPORT.json').read_text(encoding='utf-8'))
    (outdir/'BUILD_REPORT_V3_UNDERLYING.json').write_text(json.dumps(underlying,indent=2)+'\n',encoding='utf-8')
    rep={'schema':'EDF6_MAP_EDITOR_FULL_MAP_ADAPTER_V0_1_BUILD','status':'PASS',
         'project':json.loads(project_path.read_text(encoding='utf-8'))['project']['id'],
         'translation':trans,'legacy_project':lp,
         'profile_lock_sha256':sha(PROFILE_ROOT/'Profile/PROFILE_LOCK.json'),
         'deterministic_double_build':'PASS','graph':underlying['graph']['status'],
         'mad_audits':underlying['mad_audits'],
         'files':underlying['files']}
    writej(outdir/'BUILD_REPORT.json',rep)
    shutil.rmtree(tmp,ignore_errors=True)
    return rep

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('project');ap.add_argument('output')
    ns=ap.parse_args()
    try:
        r=build(Path(ns.project),Path(ns.output))
        print(json.dumps({'status':'PASS','project':r['project'],'files':r['files'],'graph':r['graph']},indent=2))
        return 0
    except Exception as e:
        print(json.dumps({'status':'FAIL','error':str(e)},ensure_ascii=False))
        return 2
if __name__=='__main__': raise SystemExit(main())
