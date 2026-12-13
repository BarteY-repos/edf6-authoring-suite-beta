from __future__ import annotations
import hashlib, json
from pathlib import Path
try:
    from .map_family_identity import validate_map_family
    from .workspace_manifest import validate_workspace_manifest, WorkspaceManifestError
except ImportError:
    from map_family_identity import validate_map_family
    from workspace_manifest import validate_workspace_manifest, WorkspaceManifestError

SCHEMA='EDF6_MAP_TOOLS_MAPPER_WORKFLOW_REPORT_V1'

class MapperWorkflowError(ValueError):
    pass

def _sha(path:Path)->str:
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()

def _load_json(path:Path,label:str)->dict:
    try:data=json.loads(Path(path).read_text(encoding='utf-8'))
    except Exception as e:raise MapperWorkflowError(f'{label} is not readable JSON: {e}') from e
    if not isinstance(data,dict):raise MapperWorkflowError(f'{label} root must be an object')
    return data

def validate_completed_workflow(project_path:Path, output_dir:Path, workspace_path:Path, *, frontend_validation:dict|None=None, navmesh_preview:dict|None=None)->dict:
    project_path=Path(project_path).resolve();output_dir=Path(output_dir).resolve();workspace_path=Path(workspace_path).resolve()
    project=_load_json(project_path,'project.json')
    family=validate_map_family(((project.get('project') or {}).get('map_family')))
    if frontend_validation is not None and frontend_validation.get('status')!='PASS':
        raise MapperWorkflowError('frontend validation is not PASS')
    report_path=output_dir/'BUILD_REPORT.json'
    if not report_path.is_file():raise MapperWorkflowError('BUILD_REPORT.json is missing')
    build=_load_json(report_path,'BUILD_REPORT.json')
    if build.get('status')!='PASS':raise MapperWorkflowError('BUILD_REPORT status is not PASS')
    if build.get('project')!=(project.get('project') or {}).get('id'):raise MapperWorkflowError('BUILD_REPORT project id mismatch')
    fin=(build.get('family_identity') or {})
    if fin.get('status')!='PASS' or fin.get('product_family')!=family:raise MapperWorkflowError('BUILD_REPORT family_identity mismatch')
    try:workspace=validate_workspace_manifest(workspace_path)
    except WorkspaceManifestError as e:raise MapperWorkflowError(f'Workspace V1 validation failed: {e}') from e
    if (workspace.get('project') or {}).get('map_family')!=family:raise MapperWorkflowError('Workspace map family mismatch')

    files=build.get('files') or {}
    if not isinstance(files,dict):raise MapperWorkflowError('BUILD_REPORT files must be an object')
    core={f'{family}.MAC',f'{family}.MAD',f'{family}.RAB'}
    missing=sorted(core-set(files))
    if missing:raise MapperWorkflowError('missing core family resource(s): '+', '.join(missing))
    weather=((build.get('weather') or {}).get('files') or [])
    if len(weather)!=2 or any(not isinstance(x,str) or not x.startswith(family+'_') for x in weather):
        raise MapperWorkflowError('weather output family mismatch')
    for name,meta in files.items():
        q=output_dir/name
        if not q.is_file():raise MapperWorkflowError(f'BUILD_REPORT resource missing on disk: {name}')
        if int((meta or {}).get('bytes',-1))!=q.stat().st_size:raise MapperWorkflowError(f'BUILD_REPORT byte count mismatch: {name}')
        if (meta or {}).get('sha256')!=_sha(q):raise MapperWorkflowError(f'BUILD_REPORT hash mismatch: {name}')

    build_cfg=project.get('build') or {}
    fresh=build_cfg.get('fresh_navmesh')
    runtime=(build.get('runtime_authoring') or {})
    nav=(runtime.get('fresh_navmesh') or {})
    if fresh:
        expected={f'{family}.NAVMESH.HKT',f'{family}.NAVMESH_H.HKT',f'{family}.NAVMESH.NVMD',f'{family}.NAVMESH_H.NVMD'}
        if not expected.issubset(files):raise MapperWorkflowError('runtime navmesh requested but LOW/HIGH HKT/NVMD are incomplete')
        if not nav:raise MapperWorkflowError('runtime navmesh requested but BUILD_REPORT runtime_authoring.fresh_navmesh is missing')
        if (workspace.get('navigation') or {}).get('runtime_files')!='packaged':raise MapperWorkflowError('Workspace does not mark requested runtime navmesh as packaged')
        if navmesh_preview is not None and navmesh_preview.get('status')!='PASS':raise MapperWorkflowError('navigation preview is not PASS')
    else:
        if (workspace.get('navigation') or {}).get('runtime_files') not in ('not_packaged','packaged'):
            raise MapperWorkflowError('Workspace navigation runtime_files is invalid')

    move=build_cfg.get('runtime_move_limit')
    if move:
        if not runtime.get('move_limit'):raise MapperWorkflowError('runtime move_limit requested but BUILD_REPORT runtime_authoring.move_limit is missing')
        rec=((workspace.get('authoring') or {}).get('recommended_move_limit') or {})
        if rec.get('runtime_packaging')!='packaged':raise MapperWorkflowError('Workspace does not mark requested move_limit as packaged')

    resources=sorted(files)
    return {
        'schema':SCHEMA,'status':'PASS_OFFLINE_MAPPER_WORKFLOW','project_id':(project.get('project') or {}).get('id'),
        'map_family':family,'build_mode':build.get('mode'),'resource_count':len(resources),'resources':resources,
        'weather':{'mode':(build.get('weather') or {}).get('mode'),'files':list(weather)},
        'runtime_move_limit':'packaged' if move else 'not_requested',
        'runtime_navmesh':{
            'requested':bool(fresh),'workspace_state':(workspace.get('navigation') or {}).get('runtime_files'),
            'mode':((workspace.get('navigation') or {}).get('runtime_product') or {}).get('mode'),
            'tile_count':((workspace.get('navigation') or {}).get('runtime_product') or {}).get('tile_count'),
        },
        'workspace_schema':workspace.get('schema'),
        'frontend_validation':(frontend_validation or {}).get('status','NOT_SUPPLIED'),
        'navigation_preview':(navmesh_preview or {}).get('status','NOT_SUPPLIED'),
        'runtime_boundary':'NO_EDF6_RUNTIME_CLAIM_FOR_EXACT_CURRENT_BUILD',
    }

def write_mapper_workflow_report(path:Path, report:dict, steps:list[dict])->Path:
    out=dict(report);out['steps']=steps
    p=Path(path);p.write_text(json.dumps(out,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8')
    return p
