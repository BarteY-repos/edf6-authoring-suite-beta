#!/usr/bin/env python3
from __future__ import annotations
from pathlib import Path
import argparse,base64,copy,hashlib,importlib,importlib.util,json,os,shutil,struct,subprocess,sys,tempfile,types

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
import destructible_spec_v1 as ds
import destructible_backend_r56 as r56
import collapse_links_r59 as r59
import manual_lod_postbuild_r60 as lod60

FAMILY_DEFAULT='IG_FLOATINGISLANDS01'

def sha(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def sha_file(p:Path)->str:return sha(Path(p).read_bytes())

def _refresh_primary_build_report(outdir:Path,family:str)->dict:
    """Rebind BUILD_REPORT.json file identities to final post-R62 bytes.

    The base adapter writes BUILD_REPORT before R62 appends destructible/collapse
    data and Manual LOD. Workspace/deploy/runtime consumers treat BUILD_REPORT as
    authoritative, so stale pre-R62 hashes are invalid. Preserve all non-file
    metadata and atomically refresh every declared resource plus final family
    resources from disk.
    """
    report_path=outdir/'BUILD_REPORT.json'
    if not report_path.is_file():
        raise RuntimeError('R62 finalization requires BUILD_REPORT.json from base build')
    try:
        report=json.loads(report_path.read_text(encoding='utf-8-sig'))
    except Exception as e:
        raise RuntimeError('R62 could not parse BUILD_REPORT.json') from e
    files=report.get('files')
    if not isinstance(files,dict) or not files:
        raise RuntimeError('R62 finalization requires BUILD_REPORT.files object')
    names=list(files)
    for q in sorted(outdir.glob(family+'*')):
        if q.is_file() and q.name not in names and q.name not in {'R62_BUILD_REPORT.json'}:
            names.append(q.name)
    refreshed={}
    for name in names:
        if not isinstance(name,str) or not name or Path(name).name!=name:
            raise RuntimeError('R62 BUILD_REPORT contains unsafe resource name: '+repr(name))
        q=outdir/name
        if not q.is_file():
            raise RuntimeError('R62 BUILD_REPORT resource missing after finalization: '+name)
        refreshed[name]={'sha256':sha_file(q),'bytes':q.stat().st_size}
    report['files']=refreshed
    report['r62_finalization']={'status':'PASS','family':family,'postbuild_files_refreshed':True}
    payload=json.dumps(report,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n'
    tmp=report_path.with_name(report_path.name+'.r62tmp')
    tmp.write_text(payload,encoding='utf-8')
    os.replace(tmp,report_path)
    return report


def _load_patched_native_mapo_templates(core:Path):
    """Extend the current native parser with R35 shared-slot-row support in memory only."""
    p=core/'Backend/Backends/native_reuse_v2/native_mapo_templates.py';src=p.read_text(encoding='utf-8')
    if "descriptor = {'kind': 'shared_slot_row'" not in src:
        # Since 57d2692 the common parser recognizes descriptor table 0x38.
        # Preserve both existing descriptor variants and insert only the R35
        # case before the validated fail-closed branch. Refuse unknown drift.
        old="""            else:
                raise ValueError('slot descriptor target not in descriptor table30/38')
"""
        new="""            elif (sh['slot_offset'] <= da < sh['slot_offset'] + sh['slot_count'] * sh['slot_stride'] and
                  (da - sh['slot_offset']) % sh['slot_stride'] == 0):
                di = (da - sh['slot_offset']) // sh['slot_stride']
                draw = bytes(mapo[da:da + sh['slot_stride']])
                descriptor = {'kind': 'shared_slot_row', 'source_index': di, 'stride': sh['slot_stride'],
                              'raw_b64': base64.b64encode(draw).decode('ascii'), 'sha256': _sha(draw)}
            else:
                raise ValueError('slot descriptor target not in descriptor table30/38 or aligned shared-slot row')
"""
        if (src.count(old)!=1 or
                "descriptor = {'kind': 'descriptor_table_38'" not in src):
            raise RuntimeError('R62 native_mapo_templates anchor mismatch; refuse silent parser drift')
        src=src.replace(old,new,1)
    mod=types.ModuleType('native_mapo_templates');mod.__file__=str(p);exec(compile(src,str(p),'exec'),mod.__dict__);sys.modules['native_mapo_templates']=mod
    return mod

def setup_core(core:Path):
    paths=[core/'Backend/Backends/native_reuse_v2',core/'Backend/Backends/native_reuse_v1',core/'Backend/Backends/full_map_v3/CompilerRuntime',core/'Backend/Backends/full_map_v3/Tools',core/'Backend/Backends/common',core]
    for p in paths:
        if str(p) not in sys.path:sys.path.insert(0,str(p))
    _load_patched_native_mapo_templates(core)
    # ensure scene_builder binds to our in-memory parser, not an earlier cached module
    sys.modules.pop('scene_builder',None)
    return r56.setup_imports(core)

def _rel_full(buf:bytes,field:int):
    v=struct.unpack_from('<i',buf,field)[0]
    if v in (0,-1):return None
    target=field+v;p=target
    while p>=2 and buf[p-2:p]!=b'\0\0':p-=2
    e=p
    while e+1<len(buf) and buf[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(buf):raise ValueError('unterminated UTF16')
    return {'full':buf[p:e].decode('utf-16le','replace'),'delta_chars':(target-p)//2}

def _generic_grouped_mapo(base:bytes,profiles:list[dict],mods):
    nmt=mods['native_mapo_templates'];u32=lambda o:struct.unpack_from('<I',base,o)[0];i32=lambda o:struct.unpack_from('<i',base,o)[0]
    objo,objc=u32(8),u32(12);sloto,slotc=u32(0x20),u32(0x24);refo,refc=u32(0x28),u32(0x2c);stro,strc=u32(0x48),u32(0x4c);_p50,_c50,_p58,c58=struct.unpack_from('<4I',base,0x50)
    base_groups=list(nmt.parse_p58_groups(base).values()) if c58 else []
    if refc!=slotc or slotc<1 or (refo-sloto)//slotc!=60:raise ValueError('R62 base MAPO contract mismatch')
    pslots=[s for p in profiles for s in p['slots']];M=slotc+len(pslots);N=objc+len(profiles);gap=base[objo+objc*28:stro]
    new_refo=sloto+M*60;new_objo=new_refo+M*4;new_stro=new_objo+N*28+len(gap)
    base_sp=[{k:_rel_full(base,sloto+i*60+x) for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb'))} for i in range(slotc)]
    strings=bytearray();spos={};p=stro;pend=stro+strc*2
    while p<pend:
        e=p
        while e+1<pend and base[e:e+2]!=b'\0\0':e+=2
        if e+1>=pend:raise ValueError('base MAPO string pool malformed')
        s=base[p:e].decode('utf-16le','replace');spos.setdefault(s,new_stro+len(strings))
        if spos[s]==new_stro+len(strings):strings.extend((s+'\0').encode('utf-16le'))
        p=e+2
    for sp in base_sp+[s['strings'] for s in pslots]:
        for rec in sp.values():
            if rec and rec['full'] not in spos:spos[rec['full']]=new_stro+len(strings);strings.extend((rec['full']+'\0').encode('utf-16le'))
    slots=bytearray()
    for i in range(slotc):
        gb=sloto+i*60;row=bytearray(base[gb:gb+60])
        for off,key in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
            rec=base_sp[i].get(key)
            if rec:struct.pack_into('<i',row,off,(spos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+off))
        slots+=row
    for k,s in enumerate(pslots):
        i=slotc+k;gb=sloto+i*60;row=bytearray(base64.b64decode(s['raw_row_b64']));struct.pack_into('<i',row,0x0c,0x60-gb)  # row 0 of the translations, counted from the start of the slot row
        for off,key in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
            rec=s['strings'].get(key);struct.pack_into('<i',row,off,0 if not rec else (spos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+off))
        slots+=row
    refs=bytearray()
    for i in range(refc):
        of=refo+i*4;oldt=of+i32(of)
        if oldt<sloto or oldt>=sloto+slotc*60 or (oldt-sloto)%60:raise ValueError('base MAPO ref target invalid')
        nf=new_refo+len(refs);refs+=struct.pack('<i',(sloto+((oldt-sloto)//60)*60)-nf)
    profile_ref_starts=[];flat=0
    for prof in profiles:
        profile_ref_starts.append(new_refo+len(refs))
        for _ in prof['slots']:
            si=slotc+flat;nf=new_refo+len(refs);refs+=struct.pack('<i',(sloto+si*60)-nf);flat+=1
    objects=bytearray()
    for i in range(objc):
        oldgb=objo+i*28;row=bytearray(base[oldgb:oldgb+28]);rel,count=struct.unpack_from('<iI',row,4)
        if count==0 and rel==0:
            v=struct.unpack_from('<i',row,0)[0]  # Field data behind the objects moves with them
            if v:struct.pack_into('<i',row,0,oldgb+v-(objo+objc*28)+new_objo+N*28-(new_objo+len(objects)))
            objects+=row
            continue
        oldt=oldgb+rel
        if oldt<refo or oldt>=refo+refc*4 or (oldt-refo)%4 or (oldt-refo)//4+count>refc:raise ValueError('base MAPO object ref span invalid')
        ri=(oldt-refo)//4;gb=new_objo+len(objects);struct.pack_into('<i',row,4,(new_refo+ri*4)-gb);objects+=row
    template=bytearray(base[objo:objo+28])
    for k,prof in enumerate(profiles):
        row=bytearray(template);gb=new_objo+len(objects);struct.pack_into('<iI',row,4,profile_ref_starts[k]-gb,len(prof['slots']));objects+=row
    out=bytearray(base[:sloto]+slots+refs+objects+gap+strings)
    groups=list(base_groups);seen={g['name'].casefold() for g in groups}
    for prof in profiles:
        for g in prof['p58_groups']:
            key=g['name'].casefold()
            if key in seen:raise ValueError('duplicate p58 identity')
            seen.add(key);groups.append(g)
    np58,nc58,r58=nmt.append_p58_templates(out,groups);bt=[nmt.parse_t50_template(base,i) for i in range(objc)];nt=bt+[p['t50'] for p in profiles];np50,nc50,r50=nmt.append_t50_templates(out,nt)
    struct.pack_into('<II',out,8,new_objo,N);struct.pack_into('<II',out,0x20,sloto,M);struct.pack_into('<II',out,0x28,new_refo,M);struct.pack_into('<II',out,0x48,new_stro,len(strings)//2);struct.pack_into('<IIII',out,0x50,np50,nc50,np58,nc58)
    return bytes(out),{'base_objects':objc,'base_slots':slotc,'objects':N,'slots':M,'p58_count':nc58,'t50_count':nc50,'profile_slot_counts':[len(p['slots']) for p in profiles],'p58':r58,'p50':r50,'sha256':sha(out),'bytes':len(out)}

def _merge_custom_models(base_rab:bytes,custom_rab:bytes,wanted:set[str],mods):
    rab=mods['rab_tool'];a=rab.parse_ssa_bytes(base_rab);c=rab.parse_ssa_bytes(custom_rab);amap={x.casefold():i for i,x in enumerate(a['types'])};want={x.casefold() for x in wanted};entries=[dict(e) for e in a['entries']];by={e['name'].casefold():e for e in entries};added=[]
    for e in c['entries']:
        if e['name'].casefold() not in want:continue
        typ=c['types'][e['tidx']].casefold()
        if typ not in amap:raise ValueError('target RAB lacks '+typ)
        ne=dict(e);ne['tidx']=amap[typ];k=ne['name'].casefold()
        if k in by and (by[k]['blob']!=ne['blob'] or by[k]['tidx']!=ne['tidx']):raise ValueError('RAB collision '+ne['name'])
        if k not in by:entries.append(ne);by[k]=ne;added.append(ne['name'])
    phase={'texture':0,'hd-texture':1,'model':2};entries.sort(key=lambda e:(phase.get(a['types'][e['tidx']].casefold(),99),e['name'].casefold()))
    out=rab.build_ssa(entries,a['ver'],a['types'],preserve_order=True);return out,{'added':sorted(added,key=str.casefold),'sha256':sha(out),'entries':len(entries)}

def _reserved_tokens(mapb:bytes):
    _t1o,_t1c,t2o,t2c=struct.unpack_from('<4I',mapb,0x18);return list(dict.fromkeys(mapb[t2o+i*72+0x34:t2o+i*72+0x44].hex() for i in range(t2c)))

def _translate_obj(src:Path,dst:Path,delta):
    dx,dy,dz=map(float,delta);lines=[]
    for line in src.read_text(encoding='ascii').splitlines():
        if line.startswith('v '):
            p=line.split();line=f'v {float(p[1])+dx:.9g} {float(p[2])+dy:.9g} {float(p[3])+dz:.9g}'
        lines.append(line)
    dst.parent.mkdir(parents=True,exist_ok=True);dst.write_text('\n'.join(lines)+'\n',encoding='ascii')

def _prepare_destructible_authoring(project_dir:Path,build:dict,scratch:Path):
    raw=build.get('destructible_props_r60');collapse=build.get('collapse_objects_r60') or []
    if not raw:return None,[],[],{}
    if raw.get('schema')!='EDF6_SIMPLE_DESTRUCTIBLE_AUTHORING_V1':raise ValueError('R60 destructible schema mismatch')
    exact={'schema':raw['schema'],'props':raw.get('props') or []};validated=ds.validate(project_dir/str(raw.get('root') or 'Destructible'),exact);items={x['id']:x for x in validated['props']}
    membership={};groups=[]
    for c in collapse:
        if c.get('schema')!='EDF6_MAP_STUDIO_COLLAPSE_OBJECT_R60':raise ValueError('R60 collapse schema mismatch')
        allowed={'schema','group_id','modules','links','piece_order','t50_scalar_ui_exposed','runtime_pending'}
        extra=set(c)-allowed
        if extra:raise ValueError('R60 collapse unsupported/raw fields: '+', '.join(sorted(extra)))
        if bool(c.get('t50_scalar_ui_exposed',False)):raise ValueError('raw T50 scalar override rejected')
        mods=list(c.get('modules') or []);links=list(c.get('links') or [])
        if len(mods)<2:raise ValueError('Collapse Object needs >=2 modules')
        r59.canonical_links(len(mods),links)
        for aid in mods:
            if aid not in items:raise ValueError('collapse module lacks destructible manifest: '+aid)
            if aid in membership:raise ValueError('destructible belongs to multiple Collapse Objects: '+aid)
            membership[aid]=c.get('group_id')
        groups.append({'group_id':str(c.get('group_id')),'modules':mods,'links':links})
    # Bake grouped modules to first-module/root local; simple modules stay unmodified.
    baked={};root_positions={}
    for g in groups:
        root_pos=items[g['modules'][0]]['position'];root_positions[g['group_id']]=root_pos
        for aid in g['modules']:
            rec=items[aid];delta=[rec['position'][i]-root_pos[i] for i in range(3)];bd=scratch/'BakedCollapse'/g['group_id'];ip=bd/(aid+'__intact.obj');dp=bd/(aid+'__destroyed.obj');_translate_obj(rec['primary_path'],ip,delta);_translate_obj(rec['crash_path'],dp,delta);baked[aid]={'primary_path':ip,'crash_path':dp,'position':[0.,0.,0.],'rotation_deg':[0.,0.,0.]}
    ordered=[]
    for rec in validated['props']:
        aid=rec['id'];x=dict(rec);x.update(baked.get(aid,{}));ordered.append(x)
    return {'schema':validated['schema'],'props':ordered},groups,validated['props'],root_positions

def _strip_for_base(project:dict,destruct_ids:set[str]):
    p=copy.deepcopy(project);p['assets']=[a for a in p.get('assets',[]) if a.get('id') not in destruct_ids];p['instances']=[i for i in p.get('instances',[]) if i.get('asset_ref') not in destruct_ids]
    for a in p['assets']:
        a.pop('manual_lod_r60',None);a.pop('destructible_prop_r60',None)
    b=p.setdefault('build',{});b.pop('destructible_props_r60',None);b.pop('collapse_objects_r60',None)
    return p

def _run(cmd,env=None):
    cp=subprocess.run(cmd,capture_output=True,text=True,env=env)
    if cp.returncode:raise RuntimeError('command failed: '+' '.join(map(str,cmd))+'\n'+cp.stdout[-6000:]+'\n'+cp.stderr[-4000:])
    return cp

def _build_base(core:Path,project_path:Path,outdir:Path):
    doc=json.loads(project_path.read_text(encoding='utf-8'))
    has_grass=isinstance((doc.get('build') or {}).get('native_grass_r53'),dict)
    has_water=any(isinstance(a.get('water_surface_r51'),dict) for a in doc.get('assets',[]))
    if has_grass:
        script=core/'Backend/Experimental/r53_native_grass/editor_full_map_adapter_r53.py';adapter='R53_GRASS'+('_R51_WATER' if has_water else '')
    elif has_water:
        script=core/'Backend/Experimental/r51_water_surface/editor_full_map_adapter_r51.py';adapter='R51_WATER'
    else:
        script=core/'Backend/Tools/editor_full_map_adapter.py';adapter='NORMAL'
    _run([sys.executable,str(script),str(project_path),str(outdir)]);return {'adapter':adapter,'script':str(script)}

def _extract_model_raw(rabblob:bytes,name:str,mods):
    p=mods['rab_tool'].parse_ssa_bytes(rabblob);hits=[e for e in p['entries'] if e['name'].casefold()==name.casefold()]
    if len(hits)!=1:raise ValueError(f'model {name} count {len(hits)}')
    b=hits[0]['blob'];return mods['cmpl_tool'].decompress(b) if b[:4]==b'CMPL' else b

def _compile_lod_raw(core:Path,project:dict,asset:dict,project_dir:Path,scratch:Path,mods):
    spec=asset.get('manual_lod_r60');stem=spec['base_stem'];lod_asset=copy.deepcopy(asset);lod_asset['source']=copy.deepcopy(spec['source']);lod_asset.pop('manual_lod_r60',None);lod_asset.pop('destructible_prop_r60',None)
    mini={'schema':project.get('schema','EDF6_MAP_EDITOR_PROJECT_V0_1'),'project':copy.deepcopy(project['project']),'materials':copy.deepcopy(project.get('materials',{})),'assets':[lod_asset],'instances':[{'id':'r62_lod_compile','asset_ref':lod_asset['id'],'position':[0,0,0],'rotation_deg':[0,0,0],'scale':[1,1,1]}],'build':{}}
    # Paths remain relative to original project directory, so write mini there in scratch but absolutize source/material paths via a temporary project copy root symlink/copy contract.
    # The backend resolves relative paths to the project JSON parent; mirror referenced project folders into mini root.
    mroot=scratch/'LodMini'/lod_asset['id'];mroot.mkdir(parents=True,exist_ok=True)
    for d in ('Source','Textures','Materials','Weather'):
        src=project_dir/d
        if src.exists():
            dst=mroot/d
            if dst.exists():shutil.rmtree(dst)
            shutil.copytree(src,dst)
    mp=mroot/'project.json';mp.write_text(json.dumps(mini,indent=2),encoding='utf-8');out=mroot/'Build'
    static_tool=core/'Backend/Backends/static_mdb_adapter/Tools/editor_static_mdb_adapter.py'
    _run([sys.executable,str(static_tool),str(mp),str(out),'--source-root',str(mroot)])
    return (out/f'{stem}.mdb').read_bytes()

def _resolve_heigen(core:Path,mods,scratch:Path,explicit:Path|None):
    if explicit:
        mac=explicit/'IG_HEIGEN507.MAC';mad=explicit/'IG_HEIGEN507.MAD'
        if not mac.is_file() or not mad.is_file():raise FileNotFoundError('explicit HEIGEN dir lacks MAC/MAD')
        return mac,mad,{'mode':'explicit'}
    env=os.environ.get('EDF6_MAPTOOLS_HEIGEN_DIR','').strip()
    if env:return _resolve_heigen(core,mods,scratch,Path(env))
    game=r56.detect_game_root(scratch)
    if game is None:raise RuntimeError('Destructible/Collapse build needs local EDF6 HEIGEN507 physics oracle. Set EDF6_GAME_DIR or EDF6_MAPTOOLS_HEIGEN_DIR.')
    out=scratch/'NativeSource';rep=r56.extract_source_pair(game,out,mods['installation_index']);return out/'IG_HEIGEN507.MAC',out/'IG_HEIGEN507.MAD',{'mode':'local_game','game':str(game),'extract':rep}

def _validate_normal_product_contract(project:dict,project_dir:Path):
    assets=project.get('assets') or []
    for a in assets:
        if not isinstance(a,dict):continue
        lod=a.get('manual_lod_r60')
        if not isinstance(lod,dict):continue
        if lod.get('schema')!='EDF6_MAP_STUDIO_MANUAL_LOD_R60':raise ValueError('Manual LOD R60 schema mismatch')
        if lod.get('asset_id')!=a.get('id'):raise ValueError('Manual LOD asset_id mismatch')
        stem=lod.get('base_stem')
        if not isinstance(stem,str) or len(stem)!=16 or stem!=a.get('edf_stem'):raise ValueError('Manual LOD base stem mismatch')
        src=lod.get('source')
        if not isinstance(src,dict) or src.get('mode')!='mesh_file' or not isinstance(src.get('path'),str) or not src.get('path'):raise ValueError('Manual LOD companion source invalid')
        q=(project_dir/src['path']).resolve()
        try:q.relative_to(project_dir.resolve())
        except ValueError as e:raise ValueError('Manual LOD companion must stay inside project') from e
        if not q.is_file() or q.stat().st_size<=0:raise ValueError('Manual LOD companion missing/empty: '+src['path'])
        if isinstance(a.get('water_surface_r51'),dict) or isinstance(a.get('destructible_prop_r60'),dict) or a.get('backend')=='fmep_v0':
            raise ValueError('unsupported feature combination on Manual LOD asset')

def build(project_path:Path,outdir:Path,heigen_dir:Path|None=None):
    core=ROOT;mods=setup_core(core);project_path=project_path.resolve();project_dir=project_path.parent;project=json.loads(project_path.read_text(encoding='utf-8'));_validate_normal_product_contract(project,project_dir);buildcfg=project.get('build') or {};scratch=outdir.parent/(outdir.name+'__r62work');shutil.rmtree(scratch,ignore_errors=True);scratch.mkdir(parents=True)
    destruct,groups,original_props,root_positions=_prepare_destructible_authoring(project_dir,buildcfg,scratch);destruct_ids={x['id'] for x in original_props};baseproj=_strip_for_base(project,destruct_ids);bp=scratch/'BaseProject'/'project.json';bp.parent.mkdir(parents=True);bp.write_text(json.dumps(baseproj,indent=2),encoding='utf-8')
    # mirror relative project inputs for base build
    for d in ('Source','Textures','Weather','Materials','FieldTerrain','Tools','Authoring'):
        src=project_dir/d
        if src.exists():shutil.copytree(src,bp.parent/d,dirs_exist_ok=True)
    shutil.rmtree(outdir,ignore_errors=True);base_rep=_build_base(core,bp,outdir);family=project['project']['map_family']
    destruct_rep=None
    if destruct:
        hmac,hmad,native_rep=_resolve_heigen(core,mods,scratch,heigen_dir);donor,donor_scan=r56.scan_simple_donor(hmac,hmad,mods)
        modules=[r56.transform_profile(donor['profile'],x['id']) for x in destruct['props']]
        byid={rec['id']:p for rec,p in zip(destruct['props'],modules)}
        for p in modules:p['display_model']=p['t1']['strings']['model']
        grouped_ids=set();profiles=[];transforms=[]
        for g in groups:
            ps=[byid[x] for x in g['modules']];combo=r59.combine_one_piece_profiles(ps,g['group_id'],g['links'],profile_id='r62_collapse_'+hashlib.sha256(g['group_id'].encode()).hexdigest()[:12]);combo['display_model']=combo['t1']['strings']['model'];profiles.append(combo);transforms.append({'id':g['group_id'],'position':root_positions[g['group_id']],'rotation_deg':[0,0,0]});grouped_ids.update(g['modules'])
        for rec in destruct['props']:
            if rec['id'] in grouped_ids:continue
            p=byid[rec['id']];profiles.append(p);transforms.append({'id':rec['id'],'position':next(x['position'] for x in original_props if x['id']==rec['id']),'rotation_deg':[0,0,0]})
        # compile modules from exact R15 schema paths, including R62 root-local baked copies
        authoring={'props':destruct['props']};modelrep,custom_rab=r56.compile_models(core,scratch/'DestructibleCompile',modules,mods,project_dir/'Destructible',authoring);wanted={n for x in modelrep['models'] for n in (x['stem']+'.mdb',x['stem']+'_hk.mdb')} | {'fi_surface01-df.dds','fi_surface01-df.lod.dds','fi_surface01-nm.dds','fi_surface01-nm.lod.dds','fi_surface01-msk.dds','fi_surface01-msk.lod.dds'}
        _h,blocks=mods['marc_tool'].parse_marc((outdir/f'{family}.MAC').read_bytes());by={b.name.casefold():b for b in blocks};base_mb=by['map.mapb'].payload;base_mo=by['map.mapo'].payload;cache={'profiles':{p['profile_id']:p for p in profiles},'reserved_native_t2_tokens':_reserved_tokens(base_mb)};pids=[p['profile_id'] for p in profiles]
        mb,mbrep=mods['scene_builder'].build_mapb_product(base_mb,cache,pids,transforms,project['project']['id']);mo,morep=_generic_grouped_mapo(base_mo,profiles,mods);reb=[]
        for b in blocks:reb.append(mods['marc_tool'].MarcBlock(b.name,mb if b.name.casefold()=='map.mapb' else mo if b.name.casefold()=='map.mapo' else b.payload,b.u1,b.u2,b.u3))
        (outdir/f'{family}.MAC').write_bytes(mods['marc_tool'].build_marc(reb));rabp=outdir/f'{family}.RAB';rb,rabrep=_merge_custom_models(rabp.read_bytes(),custom_rab,wanted,mods);rabp.write_bytes(rb);madp=outdir/f'{family}.MAD';madrep=r56.build_custom_mad(madp,hmad,donor,modelrep['models'],madp,core,mods,synthetic=False)
        destruct_rep={'native_source':native_rep,'donor':{'model':donor['model'],'t1_index':donor['t1_index'],'physics':donor['physics']},'groups':groups,'profiles':[{'id':p['profile_id'],'slots':len(p['slots'])} for p in profiles],'mapb':mbrep,'mapo':morep,'rab':rabrep,'mad':madrep}
    # Manual LOD after destructible append so T1 string-pool rewrite is final.
    lodrep=[];rabp=outdir/f'{family}.RAB';macp=outdir/f'{family}.MAC'
    for asset in project.get('assets',[]):
        if not isinstance(asset.get('manual_lod_r60'),dict):continue
        stem=asset['manual_lod_r60']['base_stem'];raw=_compile_lod_raw(core,project,asset,project_dir,scratch,mods);rb,rr=lod60.add_lod_model(rabp.read_bytes(),stem,raw,core);rabp.write_bytes(rb);mc,mr=lod60.patch_mac(macp.read_bytes(),stem,core);macp.write_bytes(mc);lodrep.append({'asset_id':asset['id'],'stem':stem,'rab':rr,'mac':mr})
    audits=mods['V2Core'].run_mad_audits(outdir/f'{family}.MAD',outdir)
    if audits.get('status')!='PASS':raise RuntimeError('final MAD audits failed')
    files={p.name:{'sha256':sha_file(p),'bytes':p.stat().st_size} for p in sorted(outdir.glob(family+'*')) if p.is_file()}
    rep={'schema':'EDF6_MAP_STUDIO_R62_NORMAL_BUILD_ROUTER','status':'PASS','project':project['project']['id'],'family':family,'base':base_rep,'working_grass_compatibility_path':isinstance(buildcfg.get('native_grass_r53'),dict),'destructible_collapse':destruct_rep,'manual_lod':lodrep,'mad_audits':audits,'files':files}
    (outdir/'R62_BUILD_REPORT.json').write_text(json.dumps(rep,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    _refresh_primary_build_report(outdir,family)
    return rep

def main():
    ap=argparse.ArgumentParser();ap.add_argument('project',type=Path);ap.add_argument('output',type=Path);ap.add_argument('--heigen-dir',type=Path);a=ap.parse_args()
    try:rep=build(a.project,a.output,a.heigen_dir);print(json.dumps({'status':rep['status'],'family':rep['family'],'features':{'destructible_collapse':rep['destructible_collapse'] is not None,'manual_lod':len(rep['manual_lod']),'base':rep['base']['adapter']},'mad_audits':rep['mad_audits']['status']},indent=2));return 0
    except Exception as e:print('R62 FAIL:',e,file=sys.stderr);return 2
if __name__=='__main__':raise SystemExit(main())
