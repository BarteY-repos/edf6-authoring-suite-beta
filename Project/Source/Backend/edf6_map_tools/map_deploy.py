from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

SCHEMA='EDF6_MAP_TOOLS_MAP_DEPLOY_V1'
ACTIVE_NAME='ACTIVE_DEPLOYMENT.json'
RESTORED_NAME='LAST_RESTORE.json'
RESTORE_ROLLBACK_NAME='RESTORE_ROLLBACK_FAILED.json'
_SHA256_RE=re.compile(r'^[0-9a-fA-F]{64}$')
_ALLOWED_ACTIONS={'unchanged','replace','create'}

class MapDeployError(RuntimeError):pass

def _sha(path:Path)->str:
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def _read_json(path:Path,label:str)->dict:
    try:data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except Exception as e:raise MapDeployError(f'{label} could not be read: {e}') from e
    if not isinstance(data,dict):raise MapDeployError(f'{label} must be an object')
    return data

def _atomic_bytes(path:Path,data:bytes)->None:
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=str(path.parent));tp=Path(tmp)
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tp,path)
    except Exception:
        try:tp.unlink(missing_ok=True)
        finally:raise

def _write_json(path:Path,obj:dict)->None:
    _atomic_bytes(path,(json.dumps(obj,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n').encode('utf-8'))

def _safe_resource_name(name:object)->str:
    if not isinstance(name,str) or not name or Path(name).name!=name or '/' in name or '\\' in name:
        raise MapDeployError(f'unsafe build resource name: {name!r}')
    return name

def _report_meta(name:str,meta:object)->tuple[str,int]:
    if not isinstance(meta,dict):raise MapDeployError(f'BUILD_REPORT metadata must be an object: {name}')
    expected_sha=str(meta.get('sha256') or '')
    if not _SHA256_RE.fullmatch(expected_sha):raise MapDeployError(f'BUILD_REPORT sha256 missing/invalid: {name}')
    try:expected_bytes=int(meta['bytes'])
    except Exception as e:raise MapDeployError(f'BUILD_REPORT byte count missing/invalid: {name}') from e
    if expected_bytes<0:raise MapDeployError(f'BUILD_REPORT byte count is negative: {name}')
    return expected_sha.lower(),expected_bytes

def _target_rel(name:str)->str:return f'Mods/MAP/{name}'

def _resources(build_dir:Path)->tuple[dict,list[dict]]:
    build=Path(build_dir).expanduser().resolve();report_path=build/'BUILD_REPORT.json'
    report=_read_json(report_path,'BUILD_REPORT.json')
    if report.get('status')!='PASS':raise MapDeployError('BUILD_REPORT status must be PASS')
    files=report.get('files')
    if not isinstance(files,dict) or not files:raise MapDeployError('BUILD_REPORT files must be a non-empty object')
    rows=[];seen=set()
    for raw_name,meta in sorted(files.items(),key=lambda kv:str(kv[0]).casefold()):
        name=_safe_resource_name(raw_name);fold=name.casefold()
        if fold in seen:raise MapDeployError(f'BUILD_REPORT contains a case-insensitive duplicate resource: {name}')
        seen.add(fold)
        expected_sha,expected_bytes=_report_meta(name,meta)
        src=build/name
        if not src.is_file():raise MapDeployError(f'build resource missing: {name}')
        sh=_sha(src);size=src.stat().st_size
        if expected_sha!=sh:raise MapDeployError(f'BUILD_REPORT hash mismatch: {name}')
        if expected_bytes!=size:raise MapDeployError(f'BUILD_REPORT byte count mismatch: {name}')
        rows.append({'name':name,'source':str(src),'sha256':sh,'bytes':size,'target_rel':_target_rel(name)})
    return report,rows

def _validate_active_state(a:dict)->tuple[Path,list[dict]]:
    if a.get('schema')!=SCHEMA or a.get('status')!='ACTIVE_PASS':raise MapDeployError('Active deployment state schema/status is invalid')
    game_raw=a.get('game_root')
    if not isinstance(game_raw,str) or not game_raw.strip():raise MapDeployError('Active deployment state has no game_root')
    game=Path(game_raw).expanduser().resolve()
    if not game.is_dir() or not (game/'Mods').is_dir():raise MapDeployError(f'Active deployment game root is no longer valid: {game}')
    actions=a.get('actions')
    if not isinstance(actions,list) or not actions:raise MapDeployError('Active deployment state has no actions')
    out=[];seen=set()
    for raw in actions:
        if not isinstance(raw,dict):raise MapDeployError('Active deployment action must be an object')
        name=_safe_resource_name(raw.get('name'));fold=name.casefold()
        if fold in seen:raise MapDeployError(f'Active deployment contains duplicate resource: {name}')
        seen.add(fold)
        action=raw.get('action')
        if action not in _ALLOWED_ACTIONS:raise MapDeployError(f'unsupported deployment action: {action!r}')
        rel=raw.get('target_rel')
        if rel!=_target_rel(name):raise MapDeployError(f'unsafe/corrupt deployment target: {rel!r}')
        sha=str(raw.get('sha256') or '')
        if not _SHA256_RE.fullmatch(sha):raise MapDeployError(f'Active deployment sha256 missing/invalid: {name}')
        try:size=int(raw['bytes'])
        except Exception as e:raise MapDeployError(f'Active deployment byte count missing/invalid: {name}') from e
        if size<0:raise MapDeployError(f'Active deployment byte count is negative: {name}')
        before=raw.get('before')
        if not isinstance(before,dict) or not isinstance(before.get('exists'),bool):raise MapDeployError(f'Active deployment before-state invalid: {name}')
        if action=='create' and before.get('exists') is not False:raise MapDeployError(f'Create action has invalid before-state: {name}')
        if action in {'replace','unchanged'}:
            if before.get('exists') is not True:raise MapDeployError(f'{action} action has invalid before-state: {name}')
            bsha=str(before.get('sha256') or '')
            if not _SHA256_RE.fullmatch(bsha):raise MapDeployError(f'Active deployment before sha256 missing/invalid: {name}')
            try:bsize=int(before['bytes'])
            except Exception as e:raise MapDeployError(f'Active deployment before byte count missing/invalid: {name}') from e
            if bsize<0:raise MapDeployError(f'Active deployment before byte count is negative: {name}')
        out.append(raw)
    return game,out

def _assert_predeploy_target_unchanged(game:Path,r:dict)->None:
    dst=game/Path(*r['target_rel'].split('/'));before=r['before'];action=r['action']
    if action=='create':
        if dst.exists():raise MapDeployError(f'deployment target appeared after planning: {r["target_rel"]}')
        return
    if not dst.is_file():raise MapDeployError(f'deployment target disappeared after planning: {r["target_rel"]}')
    if _sha(dst)!=before.get('sha256') or dst.stat().st_size!=int(before.get('bytes',-1)):
        raise MapDeployError(f'deployment target drifted after planning: {r["target_rel"]}')

def verify_map_build(build_dir:Path)->dict:
    """Post-validate a completed Map Tools build without mutating any game files.

    The release UI uses this after the backend exits successfully so a missing,
    non-PASS, unsafe, or hash-drifted BUILD_REPORT can never be presented as a
    successful Validate & Build result.
    """
    report,resources=_resources(build_dir)
    return {
        'schema':'EDF6_MAP_TOOLS_BUILD_POSTVALIDATION_V1',
        'status':'PASS',
        'build_dir':str(Path(build_dir).expanduser().resolve()),
        'resource_count':len(resources),
        'build_report_schema':report.get('schema'),
        'resources':[{k:r[k] for k in ('name','sha256','bytes')} for r in resources],
    }


def _paths(build_dir:Path,state_dir:Path|None=None)->tuple[Path,Path,Path]:
    state=Path(state_dir).expanduser().resolve() if state_dir else Path(build_dir).expanduser().resolve()/'.edf6_map_deploy'
    return state,state/ACTIVE_NAME,state/'Backup'

def plan_map_deployment(build_dir:Path,game_root:Path,state_dir:Path|None=None)->dict:
    build=Path(build_dir).expanduser().resolve();game=Path(game_root).expanduser().resolve();state,active,_=_paths(build,state_dir)
    if active.is_file():raise MapDeployError('A Map Tools deployment is already active for this build state; restore it before deploying again')
    if not game.is_dir():raise MapDeployError(f'EDF6 game root does not exist: {game}')
    if not (game/'Mods').is_dir():raise MapDeployError(f'EDF6 Mods directory is missing under: {game}. Select the actual mod-enabled EDF6 root.')
    try:
        build.relative_to(game/'Mods')
    except ValueError:
        pass
    else:
        raise MapDeployError('Build folder must not be inside the live EDF6 Mods tree; use a project-owned build folder')
    report,resources=_resources(build);rows=[]
    for r in resources:
        dst=game/Path(*r['target_rel'].split('/'))
        if dst.is_file():
            cur={'exists':True,'sha256':_sha(dst),'bytes':dst.stat().st_size}
            action='unchanged' if cur['sha256']==r['sha256'] and cur['bytes']==r['bytes'] else 'replace'
        elif dst.exists():raise MapDeployError(f'deployment target exists but is not a regular file: {dst}')
        else:cur={'exists':False};action='create'
        rows.append({**r,'action':action,'before':cur})
    return {'schema':SCHEMA,'status':'PLAN_PASS','game_root':str(game),'build_dir':str(build),'build_report_sha256':_sha(build/'BUILD_REPORT.json'),'resource_count':len(rows),'actions':rows,'state_dir':str(state),'policy':'MAP_ONLY__NO_MISSION_FILES'}

def _rollback(game:Path,backup:Path,rows:list[dict])->None:
    errors=[]
    for r in reversed(rows):
        dst=game/Path(*r['target_rel'].split('/'));action=r['action']
        try:
            if action=='replace':
                b=backup/Path(*r['target_rel'].split('/'))
                if not b.is_file():raise MapDeployError(f'rollback backup missing: {r["target_rel"]}')
                _atomic_bytes(dst,b.read_bytes())
            elif action=='create':dst.unlink(missing_ok=True)
        except Exception as e:errors.append(f'{r["target_rel"]}: {e}')
    if errors:raise MapDeployError('deployment rollback failed: '+'; '.join(errors))

def deploy_map_build(build_dir:Path,game_root:Path,state_dir:Path|None=None)->dict:
    plan=plan_map_deployment(build_dir,game_root,state_dir);game=Path(plan['game_root']);state=Path(plan['state_dir']);active=state/ACTIVE_NAME;backup=state/'Backup'
    if state.exists():
        # Retain a previous restore receipt, but never stale backup/active state.
        if active.exists() or backup.exists():raise MapDeployError('stale/active deployment state exists; restore or remove only after inspection')
    state.mkdir(parents=True,exist_ok=True);backup.mkdir(parents=True,exist_ok=True)
    published=[]
    try:
        for r in plan['actions']:
            dst=game/Path(*r['target_rel'].split('/'))
            _assert_predeploy_target_unchanged(game,r)
            if r['action']=='replace':
                b=backup/Path(*r['target_rel'].split('/'));b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dst,b)
                before=r['before']
                if _sha(b)!=before['sha256'] or b.stat().st_size!=before['bytes']:raise MapDeployError(f'backup verification failed: {r["target_rel"]}')
            if r['action']!='unchanged':
                _atomic_bytes(dst,Path(r['source']).read_bytes());published.append(r)
            if not dst.is_file() or _sha(dst)!=r['sha256'] or dst.stat().st_size!=r['bytes']:raise MapDeployError(f'published resource verification failed: {r["target_rel"]}')
        active_state={**plan,'status':'ACTIVE_PASS'};_write_json(active,active_state)
        return active_state
    except Exception as e:
        try:_rollback(game,backup,published)
        except Exception as rb:
            _write_json(state/'ROLLBACK_FAILED.json',{'schema':SCHEMA,'status':'ROLLBACK_FAILED','deploy_error':str(e),'rollback_error':str(rb),'plan':plan});raise MapDeployError(f'deploy failed and rollback also failed: deploy={e}; rollback={rb}') from rb
        shutil.rmtree(backup,ignore_errors=True)
        raise MapDeployError(f'deploy failed; published changes were rolled back: {e}') from e

def deployment_status(build_dir:Path,state_dir:Path|None=None)->dict:
    state,active,_=_paths(build_dir,state_dir)
    if not active.is_file():return {'schema':SCHEMA,'status':'INACTIVE','state_dir':str(state)}
    a=_read_json(active,ACTIVE_NAME);game,actions=_validate_active_state(a)
    drift=[]
    for r in actions:
        dst=game/Path(*r['target_rel'].split('/'))
        if not dst.is_file():drift.append({'target_rel':r.get('target_rel'),'reason':'missing'});continue
        sh=_sha(dst);size=dst.stat().st_size
        if sh!=r.get('sha256') or size!=int(r.get('bytes',-1)):drift.append({'target_rel':r.get('target_rel'),'reason':'hash_or_size','sha256':sh,'bytes':size})
    return {'schema':SCHEMA,'status':'ACTIVE_PASS' if not drift else 'ACTIVE_DRIFT','game_root':str(game),'resource_count':len(actions),'drift':drift,'state_dir':str(state)}

def restore_map_deployment(build_dir:Path,state_dir:Path|None=None)->dict:
    state,active,backup=_paths(build_dir,state_dir)
    if not active.is_file():raise MapDeployError('No active Map Tools MAP deployment exists for this build')
    a=_read_json(active,ACTIVE_NAME);game,actions=_validate_active_state(a)
    # Fail closed on bytes that this transaction actually published.
    for r in actions:
        if r['action'] in {'replace','create'}:
            dst=game/Path(*r['target_rel'].split('/'))
            if not dst.is_file() or _sha(dst)!=r['sha256'] or dst.stat().st_size!=int(r['bytes']):
                raise MapDeployError(f'Active deployed bytes drifted; refusing restore: {r["target_rel"]}')
    # Verify every required backup before changing any live byte.
    for r in actions:
        if r['action']=='replace':
            b=backup/Path(*r['target_rel'].split('/'));before=r['before']
            if not b.is_file() or _sha(b)!=before['sha256'] or b.stat().st_size!=int(before['bytes']):raise MapDeployError(f'backup drift/missing; refusing restore: {r["target_rel"]}')
    # Preserve the currently active bytes so a mid-restore I/O failure can be
    # rolled back to the fully deployed state instead of leaving a half restore.
    restore_rb=state/'RestoreRollback'
    if restore_rb.exists():raise MapDeployError('stale RestoreRollback state exists; inspect it before retrying restore')
    restore_rb.mkdir(parents=True,exist_ok=False)
    for r in actions:
        if r['action'] in {'replace','create'}:
            src=game/Path(*r['target_rel'].split('/'));dst=restore_rb/Path(*r['target_rel'].split('/'));dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
            if _sha(dst)!=r['sha256'] or dst.stat().st_size!=int(r['bytes']):
                shutil.rmtree(restore_rb,ignore_errors=True);raise MapDeployError(f'restore rollback snapshot verification failed: {r["target_rel"]}')
    changed=[]
    receipt_path=state/RESTORED_NAME
    try:
        for r in actions:
            dst=game/Path(*r['target_rel'].split('/'));action=r['action']
            if action in {'replace','create'}:
                # Close the precheck->mutation race as far as a file-based tool can.
                if not dst.is_file() or _sha(dst)!=r['sha256'] or dst.stat().st_size!=int(r['bytes']):
                    raise MapDeployError(f'Active deployed bytes drifted during restore; refusing mutation: {r["target_rel"]}')
            if action=='replace':_atomic_bytes(dst,(backup/Path(*r['target_rel'].split('/'))).read_bytes());changed.append(r)
            elif action=='create':dst.unlink();changed.append(r)
            elif action=='unchanged':pass
        # Verify only transaction-owned pre-deploy state.
        for r in actions:
            dst=game/Path(*r['target_rel'].split('/'));before=r['before'];action=r['action']
            if action=='replace':
                if not dst.is_file() or _sha(dst)!=before['sha256'] or dst.stat().st_size!=int(before['bytes']):raise MapDeployError(f'restore verification failed: {r["target_rel"]}')
            elif action=='create':
                if dst.exists():raise MapDeployError(f'candidate-only target survived restore: {r["target_rel"]}')
        receipt={'schema':SCHEMA,'status':'RESTORED_PASS','game_root':str(game),'resource_count':len(actions),'build_report_sha256':a.get('build_report_sha256')}
        _write_json(receipt_path,receipt)
        active.unlink()
    except Exception as e:
        rb_errors=[]
        for r in reversed(changed):
            try:
                src=restore_rb/Path(*r['target_rel'].split('/'));dst=game/Path(*r['target_rel'].split('/'))
                if not src.is_file():raise MapDeployError(f'missing restore rollback snapshot: {r["target_rel"]}')
                _atomic_bytes(dst,src.read_bytes())
                if _sha(dst)!=r['sha256'] or dst.stat().st_size!=int(r['bytes']):raise MapDeployError(f'restore rollback verification failed: {r["target_rel"]}')
            except Exception as rb:rb_errors.append(f'{r["target_rel"]}: {rb}')
        receipt_path.unlink(missing_ok=True)
        if rb_errors:
            _write_json(state/RESTORE_ROLLBACK_NAME,{'schema':SCHEMA,'status':'RESTORE_ROLLBACK_FAILED','restore_error':str(e),'rollback_errors':rb_errors,'active_state':a})
            raise MapDeployError('restore failed and rollback to active deployment also failed: '+str(e)+'; '+'; '.join(rb_errors)) from e
        shutil.rmtree(restore_rb,ignore_errors=True)
        raise MapDeployError(f'restore failed; active deployment was restored: {e}') from e
    shutil.rmtree(restore_rb,ignore_errors=True);shutil.rmtree(backup,ignore_errors=True);return receipt

__all__=['SCHEMA','MapDeployError','verify_map_build','plan_map_deployment','deploy_map_build','deployment_status','restore_map_deployment']
