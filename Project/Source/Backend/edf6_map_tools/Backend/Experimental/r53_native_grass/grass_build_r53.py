from __future__ import annotations
import hashlib,json,math,os,shutil,subprocess,sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
CRT=ROOT/'Backend/Backends/full_map_v3/CompilerRuntime'
NATIVE_V1=ROOT/'Backend/Backends/native_reuse_v1'
for p in (HERE,CRT,NATIVE_V1):
    if str(p) not in sys.path:sys.path.insert(0,str(p))
from native_grass_fullmap_overlay_r53 import overlay_native_grass
from marc_tool import parse_marc
from rab_tool import parse_ssa_bytes
import installation_index as native_index

SCHEMA='EDF6_MAP_STUDIO_NATIVE_GRASS_R53_V1'
CANONICAL='sk_grassleaf504a'
EXPERIMENTAL='sk_grassleaf501a'
SOURCE_MAP={CANONICAL:'MAP/IG_DESERT508.RAB',EXPERIMENTAL:'MAP/IG_HEIGEN507.RAB'}

def _sha(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def _sha_file(p:Path)->str:return _sha(Path(p).read_bytes())
def _finite(x,label):
    v=float(x)
    if not math.isfinite(v):raise ValueError(f'{label} must be finite')
    return v

def _project_has_water(project:dict)->bool:
    return any(isinstance(a,dict) and isinstance(a.get('water_surface_r51'),dict) for a in project.get('assets',[]))

def _move_limit_semantic(project:dict)->dict|None:
    cfg=(project.get('build') or {}).get('runtime_move_limit')
    if cfg is None:return None
    if not isinstance(cfg,dict) or cfg.get('mode')!='authored_scene_bounds_v1':raise ValueError('R53 supports only source-owned authored_scene_bounds_v1 map.rmpa merge')
    c=cfg.get('center_xz');h=cfg.get('half_extents_xz')
    if not isinstance(c,list) or len(c)!=2 or not isinstance(h,list) or len(h)!=2:raise ValueError('runtime_move_limit center_xz/half_extents_xz invalid')
    cx,cz=_finite(c[0],'move_limit X'),_finite(c[1],'move_limit Z')
    hx,hz=_finite(h[0],'move_limit half X'),_finite(h[1],'move_limit half Z')
    cy=_finite(cfg.get('vertical_center',0.0),'move_limit Y');hy=_finite(cfg.get('vertical_half_extent',200.0),'move_limit half Y')
    if min(hx,hy,hz)<=0:raise ValueError('runtime_move_limit half extents must be positive')
    return {'route':{'sub Enum Groups':[]},'shape':{'sub Enum Groups':[{'sub Enum Group Name':'move_limit','base Data':[{
        'shape type name':'Rectangle','name':'move_limit','shape center position':[cx,cy,cz],
        'Rectangle size_XYZ':[hx,hy,hz],'Rectangle angle':0.0,'Sphere OR Cylinder diameter':0.0,'Cylinder height':0.0,
    }]}]},'SpawnPoint':{'sub Enum Groups':[]}}

def _resolve_native_rab(source:dict,species:str)->tuple[bytes,dict]:
    if not isinstance(source,dict):raise ValueError('native_grass_r53 source must be an object')
    mode=source.get('mode')
    want=SOURCE_MAP.get(species)
    if want is None:raise ValueError(f'R53 unsupported species {species!r}')
    # Qualification/local-source override: the working canonical Grass path is
    # port-derived and is not a vanilla EDF6 CPK identity.  Never run the broad
    # Native Asset installation census merely to fetch grass.merge.dds.
    # The override may be a minimal one-entry RAB; the overlay validates the
    # exact resource identity it consumes.
    override=os.environ.get('EDF6_GRASS_SOURCE_RAB','').strip()
    if override:
        p=Path(override).expanduser().resolve()
        if not p.is_file():raise ValueError(f'R53 local Grass source RAB not found: {p}')
        b=p.read_bytes(); parsed=parse_ssa_bytes(b)
        hits=[e for e in parsed.get('entries',[]) if str(e.get('name','')).casefold()=='grass.merge.dds']
        if len(hits)!=1:raise ValueError(f'R53 local Grass source must contain exactly one grass.merge.dds, got {len(hits)}')
        blob=bytes(hits[0]['blob'])
        return b,{'mode':'user_local_grass_resource_rab','path':str(p),'virtual_identity':want,'bytes':len(b),'sha256':_sha(b),'resource':'grass.merge.dds','resource_blob_bytes':len(blob),'resource_blob_sha256':_sha(blob)}
    if mode=='rab_file':
        p=Path(source.get('path') or '').expanduser().resolve()
        if not p.is_file():raise ValueError(f'R53 native grass RAB not found: {p}')
        b=p.read_bytes();return b,{'mode':'rab_file','path':str(p),'virtual_identity':want,'bytes':len(b),'sha256':_sha(b)}
    if mode!='edf6_install':raise ValueError("R53 source mode must be 'edf6_install' or developer/offline 'rab_file'")
    game=Path(source.get('game_dir') or '').expanduser().resolve()
    if not game.is_dir():raise ValueError(f'EDF6 installation folder not found: {game}')
    virtual=str(source.get('virtual_path') or want).replace('\\','/')
    if virtual.casefold()!=want.casefold():raise ValueError(f'{species} R53 source must be {want}, got {virtual}')
    report,index_path,reused=native_index.load_or_build_index(game,force=False)
    b=native_index.read_indexed_resource(game,report,virtual)
    return b,{'mode':'edf6_install','game_dir':str(game),'virtual_path':virtual,'index_path':str(index_path),'index_reused':bool(reused),'bytes':len(b),'sha256':_sha(b)}

def _validate_cfg(cfg:dict)->tuple[dict,str,dict]:
    if not isinstance(cfg,dict) or cfg.get('schema')!=SCHEMA:raise ValueError('unsupported native_grass_r53 schema')
    spec=cfg.get('spec')
    if not isinstance(spec,dict):raise ValueError('native_grass_r53.spec missing')
    species=(spec.get('species') or [{}])[0].get('asset')
    if species not in SOURCE_MAP:raise ValueError(f'unsupported bounded R53 species {species!r}')
    if species!=CANONICAL and not bool(spec.get('experimental_species_substitution',False)):
        raise ValueError('alternate R53 species requires explicit experimental_species_substitution=true')
    return spec,species,cfg.get('source') or {}

def _run_underlying(project_path:Path,outdir:Path,project:dict)->dict:
    if _project_has_water(project):
        script=ROOT/'Backend/Experimental/r51_water_surface/editor_full_map_adapter_r51.py'
    else:
        script=ROOT/'Backend/Tools/editor_full_map_adapter.py'
    cmd=[sys.executable,str(script),str(project_path),str(outdir)]
    cp=subprocess.run(cmd,capture_output=True,text=True)
    if cp.returncode!=0:raise RuntimeError('R53 underlying build failed\n'+cp.stdout[-6000:]+'\n'+cp.stderr[-3000:])
    report_path=outdir/'BUILD_REPORT.json'
    report=json.loads(report_path.read_text(encoding='utf-8')) if report_path.is_file() else {}
    return {'script':str(script),'stdout_tail':cp.stdout[-2000:],'report':report}

def build_r53(project_path:Path,outdir:Path)->dict:
    project_path=Path(project_path).resolve();outdir=Path(outdir).resolve()
    project=json.loads(project_path.read_text(encoding='utf-8-sig'))
    cfg=(project.get('build') or {}).get('native_grass_r53')
    spec,species,source_cfg=_validate_cfg(cfg)
    shutil.rmtree(outdir,ignore_errors=True);outdir.mkdir(parents=True,exist_ok=True)
    under=_run_underlying(project_path,outdir,project)
    family=str((project.get('project') or {}).get('map_family') or '')
    macp=outdir/f'{family}.MAC';rabp=outdir/f'{family}.RAB'
    if not macp.is_file() or not rabp.is_file():raise ValueError('R53 underlying build did not emit MAC/RAB')
    mac=macp.read_bytes();rab=rabp.read_bytes();native,native_rep=_resolve_native_rab(source_cfg,species)
    _h,blocks=parse_marc(mac);names=[b.name for b in blocks]
    has_rmpa='map.rmpa' in names;extra=_move_limit_semantic(project)
    # Fail closed against overwriting unknown RMPA semantics.
    if has_rmpa != (extra is not None):
        raise ValueError(f'R53 map.rmpa provenance mismatch: input_has_rmpa={has_rmpa} source_move_limit={extra is not None}')
    a=overlay_native_grass(mac,rab,native,spec,extra_rmpa_semantic=extra)
    b=overlay_native_grass(mac,rab,native,spec,extra_rmpa_semantic=extra)
    if a[0]!=b[0] or a[1]!=b[1]:raise AssertionError('R53 grass overlay is not deterministic A/B')
    macp.write_bytes(a[0]);rabp.write_bytes(a[1])
    # Independent final structural reads.
    _hh,fb=parse_marc(a[0]);fr=parse_ssa_bytes(a[1])
    fbn=[x.name for x in fb]
    required={'grass.merge.sgo','map.mapb','map.mapo','map.rmpa',str(spec.get('density_resource') or 'ig_grassdens2small')+'.grb'}
    if not required.issubset(fbn):raise AssertionError(f'R53 final MAC missing blocks: {sorted(required-set(fbn))}')
    grass=[e for e in fr['entries'] if e['name'].casefold()=='grass.merge.dds']
    if len(grass)!=1:raise AssertionError('R53 final RAB must contain exactly one grass.merge.dds')
    # Preserve all non-MAC/RAB files and refresh build report hashes.
    brp=outdir/'BUILD_REPORT.json';br=json.loads(brp.read_text(encoding='utf-8')) if brp.is_file() else {}
    files=dict(br.get('files') or {})
    for p in sorted(outdir.iterdir()):
        if p.is_file() and p.name.startswith(family):files[p.name]={'sha256':_sha_file(p),'bytes':p.stat().st_size}
    br['files']=dict(sorted(files.items(),key=lambda kv:kv[0].casefold()))
    br['native_grass_r53']={'schema':SCHEMA,'status':'OFFLINE_FULL_MAP_PRODUCTIZATION_PASS__EDF6_RUNTIME_PENDING','species':species,
        'canonical_exact':species==CANONICAL,'source':native_rep,'overlay':a[2],'deterministic_ab':True,
        'source_owned_rmpa_merge':True,'native_payload_bundled_by_tooling':False}
    brp.write_text(json.dumps(br,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8')
    rep={'schema':'EDF6_MAP_STUDIO_R53_BUILD_REPORT','status':'PASS','project':str(project_path),'family':family,'underlying':under['script'],
         'water_coexistence':_project_has_water(project),'specialized_materials_supported_by_shared_core':True,
         'species':species,'canonical_exact':species==CANONICAL,'source':native_rep,'overlay':a[2],'files':br['files'],'deterministic_ab':True,
         'runtime_promoted':False}
    (outdir/'BUILD_REPORT_R53.json').write_text(json.dumps(rep,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8')
    return rep

def main():
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument('project',type=Path);ap.add_argument('output',type=Path);a=ap.parse_args()
    try:
        r=build_r53(a.project,a.output);print(json.dumps({'status':'PASS','family':r['family'],'species':r['species'],'files':r['files']},indent=2,ensure_ascii=False));return 0
    except Exception as e:
        print(json.dumps({'status':'FAIL','error':str(e)},ensure_ascii=False),file=sys.stderr);return 2
if __name__=='__main__':raise SystemExit(main())
