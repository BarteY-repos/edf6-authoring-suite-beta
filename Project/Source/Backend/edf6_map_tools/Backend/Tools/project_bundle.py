#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
CORE = BACKEND / 'Core'
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
import edf6_editor_core as core  # type: ignore

SCHEMA = 'EDF6_MAP_TOOLS_PROJECT_BUNDLE_V1'
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)
TOKEN_NATIVE_CACHE = '${EDF6_NATIVE_PROP_CACHE}'
TOKEN_NATIVE_CACHE_V2 = '${EDF6_NATIVE_PROP_CACHE_V2}'
TOKEN_SGOTT = '${EDF6_SGOTT_JS}'
_SAFE_ROOT_RE = re.compile(r'[^A-Za-z0-9_.-]+')


class ProjectBundleError(ValueError):
    pass


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n').encode('utf-8')


def _load_json(path: Path, label: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except Exception as e:
        raise ProjectBundleError(f'{label} is not readable JSON: {e}') from e
    if not isinstance(data, dict):
        raise ProjectBundleError(f'{label} root must be an object')
    return data


def _safe_rel(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProjectBundleError(f'{label}: expected non-empty project-relative POSIX path')
    raw = value.strip()
    if '\\' in raw:
        raise ProjectBundleError(f'{label}: backslashes are not allowed in portable project paths: {raw!r}')
    p = PurePosixPath(raw)
    if p.is_absolute() or any(part in ('', '.', '..') for part in p.parts):
        raise ProjectBundleError(f'{label}: path must stay inside the project root: {raw!r}')
    if ':' in p.parts[0]:
        raise ProjectBundleError(f'{label}: drive-qualified path is not portable: {raw!r}')
    return p.as_posix()


def _owned_references(project: dict) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    env = project.get('environment')
    if isinstance(env, dict) and isinstance(env.get('weather'), dict):
        w = env['weather']
        if str(w.get('mode', '')).strip().lower() == 'source_profile':
            for key in ('profile_json', 'local_rmpa_json', 'resource_rab'):
                refs.append((f'environment.weather.{key}', _safe_rel(w.get(key), f'environment.weather.{key}')))
    mats = project.get('materials') or {}
    if isinstance(mats, dict):
        for mid, mat in mats.items():
            if not isinstance(mat, dict):
                continue
            sf = mat.get('source_files') or {}
            if isinstance(sf, dict):
                for slot, value in sf.items():
                    if value is not None:
                        refs.append((f'materials.{mid}.source_files.{slot}', _safe_rel(value, f'materials.{mid}.source_files.{slot}')))
    assets = project.get('assets') or []
    if isinstance(assets, list):
        for idx, asset in enumerate(assets):
            if not isinstance(asset, dict):
                continue
            src = asset.get('source') or {}
            if isinstance(src, dict) and src.get('mode') == 'mesh_file':
                refs.append((f'assets[{idx}].source.path', _safe_rel(src.get('path'), f'assets[{idx}].source.path')))
            col = asset.get('collision') or {}
            if isinstance(col, dict) and col.get('mode') == 'source_mesh':
                refs.append((f'assets[{idx}].collision.source', _safe_rel(col.get('source'), f'assets[{idx}].collision.source')))
            fm = asset.get('fmep') or {}
            if isinstance(fm, dict):
                if fm.get('resource_rab') is not None:
                    refs.append((f'assets[{idx}].fmep.resource_rab', _safe_rel(fm.get('resource_rab'), f'assets[{idx}].fmep.resource_rab')))
                pa = fm.get('projected_arrays')
                if isinstance(pa, dict):
                    for key, value in pa.items():
                        refs.append((f'assets[{idx}].fmep.projected_arrays.{key}', _safe_rel(value, f'assets[{idx}].fmep.projected_arrays.{key}')))
                if fm.get('paint_profile_json') is not None:
                    refs.append((f'assets[{idx}].fmep.paint_profile_json', _safe_rel(fm.get('paint_profile_json'), f'assets[{idx}].fmep.paint_profile_json')))
    authoring=project.get('authoring') or {}
    if isinstance(authoring,dict):
        scatter=authoring.get('static_scatter') or {}
        if isinstance(scatter,dict) and scatter.get('source') is not None:
            refs.append(('authoring.static_scatter.source', _safe_rel(scatter.get('source'), 'authoring.static_scatter.source')))
    build = project.get('build') or {}
    if isinstance(build, dict):
        fresh = build.get('fresh_navmesh') or {}
        if isinstance(fresh, dict) and fresh.get('source') is not None:
            refs.append(('build.fresh_navmesh.source', _safe_rel(fresh.get('source'), 'build.fresh_navmesh.source')))
    # One physical file may satisfy several semantic references.  Keep a stable
    # one-row-per-path inventory and retain every referring label in the manifest.
    return refs


def _resolve_owned(project_root: Path, rel: str, label: str) -> Path:
    root = project_root.resolve()
    p = (root / Path(*PurePosixPath(rel).parts)).resolve()
    try:
        p.relative_to(root)
    except ValueError as e:
        raise ProjectBundleError(f'{label}: resolved path escapes project root: {rel!r}') from e
    if not p.is_file():
        raise ProjectBundleError(f'{label}: referenced project file does not exist: {rel}')
    return p


def _native_cache_signature(path: Path, required_ids: list[str]) -> dict:
    p = Path(path).expanduser().resolve()
    mf = p / 'NATIVE_PROP_CACHE.json'
    if not mf.is_file():
        raise ProjectBundleError(f'native prop cache missing NATIVE_PROP_CACHE.json: {p}')
    x = _load_json(mf, 'NATIVE_PROP_CACHE.json')
    if x.get('schema') != 'EDF6_NATIVE_PROP_CACHE_V0_1' or x.get('status') != 'PASS':
        raise ProjectBundleError('native prop cache has unsupported schema/status')
    profiles = x.get('profiles') or {}
    missing = [cid for cid in required_ids if cid not in profiles]
    if missing:
        raise ProjectBundleError(f'native prop cache lacks required catalog profiles: {missing}')
    rab = x.get('native_rab') or {}
    mad = ((x.get('sources') or {}).get('mad') or {})
    files=x.get('files') or {}
    nr=p/str(files.get('native_resources','native_resources.rab'))
    cm=p/str(files.get('source_collision','source_collision.edf5.mad'))
    if not nr.is_file():raise ProjectBundleError(f'native prop cache payload missing: {nr.name}')
    want_rab={'sha256':str(rab.get('sha256','')).lower(),'bytes':int(rab.get('bytes',-1))}
    got_rab={'sha256':_sha(nr),'bytes':nr.stat().st_size}
    if want_rab!=got_rab:raise ProjectBundleError('native prop cache native_resources.rab integrity mismatch')
    want_mad={'sha256':str(mad.get('sha256','')).lower(),'bytes':int(mad.get('bytes',-1))} if mad else None
    if want_mad is not None:
        if not cm.is_file():raise ProjectBundleError(f'native prop cache payload missing: {cm.name}')
        got_mad={'sha256':_sha(cm),'bytes':cm.stat().st_size}
        if want_mad!=got_mad:raise ProjectBundleError('native prop cache source collision MAD integrity mismatch')
    return {
        'schema': x.get('schema'),
        'required_catalog_ids': required_ids,
        'native_rab': want_rab,
        'source_mad': want_mad,
    }


def _verify_native_cache_binding(path: Path, expected: dict) -> None:
    got = _native_cache_signature(path, list(expected.get('required_catalog_ids') or []))
    for key in ('native_rab', 'source_mad'):
        if expected.get(key) != got.get(key):
            raise ProjectBundleError(f'native prop cache binding provenance mismatch for {key}')


def _native_cache_v2_signature(path: Path, required_ids: list[str]) -> dict:
    p=Path(path).expanduser().resolve();mf=p/'NATIVE_PROP_CACHE_V2.json'
    if not mf.is_file():raise ProjectBundleError(f'native V2 cache missing NATIVE_PROP_CACHE_V2.json: {p}')
    x=_load_json(mf,'NATIVE_PROP_CACHE_V2.json')
    if x.get('schema')!='EDF6_NATIVE_PROP_CACHE_V2' or x.get('status')!='PASS_OFFLINE_CACHE_V2':raise ProjectBundleError('native V2 cache has unsupported schema/status')
    profiles=x.get('profiles') or {};missing=[pid for pid in required_ids if pid not in profiles]
    if missing:raise ProjectBundleError(f'native V2 cache lacks required profiles: {missing}')
    files=x.get('files') or {};nr=p/str(files.get('native_resources','native_resources.rab'));cm=p/str(files.get('source_collision','source_collision.edf6.mad'))
    if not nr.is_file() or not cm.is_file():raise ProjectBundleError('native V2 cache payload is incomplete')
    rab=((x.get('union') or {}).get('rab') or {});mad=((x.get('sources') or {}).get('mad') or {})
    got_rab={'sha256':_sha(nr),'bytes':nr.stat().st_size};want_rab={'sha256':str(rab.get('sha256','')).lower(),'bytes':int(rab.get('bytes',-1))}
    got_mad={'sha256':_sha(cm),'bytes':cm.stat().st_size};want_mad={'sha256':str(mad.get('sha256','')).lower(),'bytes':int(mad.get('bytes',-1))}
    if got_rab!=want_rab:raise ProjectBundleError('native V2 cache RAB integrity mismatch')
    if got_mad!=want_mad:raise ProjectBundleError('native V2 cache MAD integrity mismatch')
    return {'schema':x.get('schema'),'required_profile_ids':required_ids,'native_rab':want_rab,'source_mad':want_mad,
            'reserved_tokens_sha256':x.get('reserved_native_t2_tokens_sha256')}

def _verify_native_cache_v2_binding(path:Path, expected:dict)->None:
    got=_native_cache_v2_signature(path,list(expected.get('required_profile_ids') or []))
    if got!=expected:raise ProjectBundleError('native V2 cache binding provenance mismatch')

def _sgott_signature(path: Path) -> dict:
    p = Path(path).expanduser().resolve()
    if p.is_dir():
        p = p / 'sgott.js'
    if not p.is_file():
        raise ProjectBundleError(f'sgott.js binding not found: {p}')
    return {'basename': p.name, 'sha256': _sha(p), 'bytes': p.stat().st_size}


def _portable_project_and_dependencies(project: dict, project_path: Path) -> tuple[dict, list[dict]]:
    out = copy.deepcopy(project)
    deps: list[dict] = []
    build = out.get('build') if isinstance(out.get('build'), dict) else {}
    assets = out.get('assets') or []
    native_ids = sorted({
        str((a.get('source') or {}).get('catalog_id'))
        for a in assets if isinstance(a, dict) and a.get('kind') == 'native_prop' and a.get('backend','auto') != 'native_reuse_v2'
    })
    if native_ids:
        nr = build.get('native_reuse') if isinstance(build.get('native_reuse'), dict) else {}
        cache = nr.get('cache_dir')
        if not isinstance(cache, str) or not cache.strip():
            raise ProjectBundleError('native props require build.native_reuse.cache_dir before bundling')
        cp = Path(cache).expanduser()
        if not cp.is_absolute():
            cp = (project_path.parent / cp).resolve()
        sig = _native_cache_signature(cp, native_ids)
        build.setdefault('native_reuse', {})['cache_dir'] = TOKEN_NATIVE_CACHE
        deps.append({'id': 'native_prop_cache', 'kind': 'native_prop_cache', 'token': TOKEN_NATIVE_CACHE, 'required': True, 'signature': sig})
    native_v2_ids=sorted({str((a.get('source') or {}).get('profile_id')) for a in assets if isinstance(a,dict) and a.get('backend')=='native_reuse_v2'})
    if native_v2_ids:
        nr2=build.get('native_reuse_v2') if isinstance(build.get('native_reuse_v2'),dict) else {};cache2=nr2.get('cache_dir')
        if not isinstance(cache2,str) or not cache2.strip():raise ProjectBundleError('native V2 props require build.native_reuse_v2.cache_dir before bundling')
        cp2=Path(cache2).expanduser();cp2=(project_path.parent/cp2).resolve() if not cp2.is_absolute() else cp2.resolve()
        sig2=_native_cache_v2_signature(cp2,native_v2_ids);build.setdefault('native_reuse_v2',{})['cache_dir']=TOKEN_NATIVE_CACHE_V2
        deps.append({'id':'native_prop_cache_v2','kind':'native_prop_cache_v2','token':TOKEN_NATIVE_CACHE_V2,'required':True,'signature':sig2})
    fmep = [a for a in assets if isinstance(a, dict) and a.get('backend') == 'fmep_v0']
    if fmep:
        fb = build.get('fmep') if isinstance(build.get('fmep'), dict) else {}
        sg = fb.get('sgott_path')
        if not isinstance(sg, str) or not sg.strip():
            raise ProjectBundleError('fmep_v0 requires build.fmep.sgott_path before bundling')
        sp = Path(sg).expanduser()
        if not sp.is_absolute():
            sp = (project_path.parent / sp).resolve()
        sig = _sgott_signature(sp)
        build.setdefault('fmep', {})['sgott_path'] = TOKEN_SGOTT
        deps.append({'id': 'sgott_js', 'kind': 'tool', 'token': TOKEN_SGOTT, 'required': True, 'signature': sig})
    out['build'] = build
    return out, deps


def _deterministic_zip(stage_root: Path, out_zip: Path) -> dict:
    files = sorted((p for p in stage_root.rglob('*') if p.is_file()), key=lambda p: p.relative_to(stage_root).as_posix().casefold())
    if out_zip.exists():
        out_zip.unlink()
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, 'w', compression=zipfile.ZIP_STORED) as z:
        for p in files:
            rel = f'{stage_root.name}/{p.relative_to(stage_root).as_posix()}'
            info = zipfile.ZipInfo(rel, ZIP_EPOCH)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o100644 << 16
            z.writestr(info, p.read_bytes())
    with zipfile.ZipFile(out_zip, 'r') as z:
        bad = z.testzip()
        if bad is not None:
            raise ProjectBundleError(f'project bundle ZIP CRC failure: {bad}')
    return {'path': str(out_zip), 'sha256': _sha(out_zip), 'bytes': out_zip.stat().st_size, 'entries': len(files)}


def pack_project_bundle(project_path: Path, out_zip: Path | None = None, *, addon_version: str = '0.6.8') -> dict:
    project_path = Path(project_path).expanduser().resolve()
    if not project_path.is_file():
        raise ProjectBundleError(f'project.json missing: {project_path}')
    project = _load_json(project_path, 'project.json')
    validation = core.validate_project(project, project_path, check_files=True)
    if validation.get('status') != 'PASS':
        raise ProjectBundleError('project must pass backend validation before bundling: ' + '; '.join(validation.get('errors', [])[:8]))
    refs = _owned_references(project)
    project_root = project_path.parent.resolve()
    by_path: dict[str, dict] = {}
    for label, rel in refs:
        p = _resolve_owned(project_root, rel, label)
        row = by_path.setdefault(rel, {'path': rel, 'labels': [], 'sha256': _sha(p), 'bytes': p.stat().st_size})
        row['labels'].append(label)
    portable, deps = _portable_project_and_dependencies(project, project_path)
    pid = str((project.get('project') or {}).get('id') or 'project')
    safe = _SAFE_ROOT_RE.sub('_', pid).strip('._-') or 'project'
    root_name = f'_EDF6_MAP_PROJECT_{safe}'
    out_zip = Path(out_zip or (project_root / f'EDF6_MAP_PROJECT_BUNDLE_{safe}.zip')).expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix='edf6_map_bundle_') as td:
        stage = Path(td) / root_name
        projdir = stage / 'Project'
        projdir.mkdir(parents=True)
        (projdir / 'project.json').write_bytes(_json_bytes(portable))
        for rel, row in sorted(by_path.items(), key=lambda kv: kv[0].casefold()):
            src = _resolve_owned(project_root, rel, ','.join(row['labels']))
            dst = projdir / Path(*PurePosixPath(rel).parts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        manifest = {
            'schema': SCHEMA,
            'status': 'PASS_PORTABLE_PROJECT_BUNDLE',
            'addon_version': addon_version,
            'project': {
                'id': pid,
                'display_name': (project.get('project') or {}).get('display_name'),
                'map_family': (project.get('project') or {}).get('map_family'),
                'project_schema': project.get('schema'),
            },
            'portable_project_path': 'Project/project.json',
            'owned_files': [by_path[k] for k in sorted(by_path, key=str.casefold)],
            'external_dependencies': deps,
            'policies': {
                'owned_paths': 'project-relative POSIX only; no traversal/absolute paths',
                'native_game_cache': 'external binding; Sandlot assets are never bundled',
                'external_tooling': 'external binding; only exact provenance signature is retained',
                'absolute_source_paths_in_bundle': False,
            },
        }
        (stage / 'BUNDLE_MANIFEST.json').write_bytes(_json_bytes(manifest))
        z = _deterministic_zip(stage, out_zip)
    result = {'schema': SCHEMA, 'status': 'PASS', 'project_id': pid, 'owned_files': len(by_path), 'external_dependencies': deps, 'bundle': z}
    return result


def _safe_zip_members(z: zipfile.ZipFile) -> tuple[str, list[zipfile.ZipInfo]]:
    infos = [i for i in z.infolist() if not i.is_dir()]
    if not infos:
        raise ProjectBundleError('project bundle is empty')
    roots = set()
    seen = set()
    for info in infos:
        name = info.filename
        if '\\' in name:
            raise ProjectBundleError(f'unsafe ZIP path uses backslash: {name!r}')
        p = PurePosixPath(name)
        if p.is_absolute() or any(part in ('', '.', '..') for part in p.parts) or len(p.parts) < 2:
            raise ProjectBundleError(f'unsafe ZIP member path: {name!r}')
        roots.add(p.parts[0])
        cf = name.casefold()
        if cf in seen:
            raise ProjectBundleError(f'case-insensitive duplicate ZIP member: {name!r}')
        seen.add(cf)
    if len(roots) != 1:
        raise ProjectBundleError(f'project bundle must contain exactly one package root, got {sorted(roots)}')
    return next(iter(roots)), infos


def _read_bundle(bundle_zip: Path) -> tuple[str, dict, dict[str, bytes]]:
    bundle_zip = Path(bundle_zip).expanduser().resolve()
    if not bundle_zip.is_file():
        raise ProjectBundleError(f'project bundle missing: {bundle_zip}')
    with zipfile.ZipFile(bundle_zip, 'r') as z:
        bad = z.testzip()
        if bad is not None:
            raise ProjectBundleError(f'project bundle ZIP CRC failure: {bad}')
        root, infos = _safe_zip_members(z)
        files = {PurePosixPath(i.filename).relative_to(root).as_posix(): z.read(i) for i in infos}
    try:
        manifest = json.loads(files['BUNDLE_MANIFEST.json'].decode('utf-8'))
    except Exception as e:
        raise ProjectBundleError(f'BUNDLE_MANIFEST.json missing/unreadable: {e}') from e
    if not isinstance(manifest, dict) or manifest.get('schema') != SCHEMA:
        raise ProjectBundleError(f'unsupported project bundle schema: {manifest.get("schema") if isinstance(manifest, dict) else None!r}')
    if manifest.get('status') != 'PASS_PORTABLE_PROJECT_BUNDLE':
        raise ProjectBundleError('project bundle manifest status is not PASS')
    ppath = manifest.get('portable_project_path')
    if ppath != 'Project/project.json' or ppath not in files:
        raise ProjectBundleError('portable project descriptor missing')
    rows = manifest.get('owned_files') or []
    if not isinstance(rows, list):
        raise ProjectBundleError('owned_files manifest must be an array')
    for row in rows:
        if not isinstance(row, dict):
            raise ProjectBundleError('owned_files row is invalid')
        rel = _safe_rel(row.get('path'), 'owned_files.path')
        member = f'Project/{rel}'
        data = files.get(member)
        if data is None:
            raise ProjectBundleError(f'bundled owned file missing: {member}')
        if int(row.get('bytes', -1)) != len(data) or str(row.get('sha256', '')).lower() != hashlib.sha256(data).hexdigest():
            raise ProjectBundleError(f'bundled owned file integrity mismatch: {rel}')
    return root, manifest, files


def verify_project_bundle(bundle_zip: Path) -> dict:
    root, manifest, files = _read_bundle(bundle_zip)
    p = json.loads(files['Project/project.json'].decode('utf-8'))
    if not isinstance(p, dict):
        raise ProjectBundleError('portable project root must be an object')
    # Portable descriptor intentionally contains tokens for external dependencies;
    # ensure no accidental local absolute path leaked into any owned-path slot.
    _owned_references(p)
    deps = manifest.get('external_dependencies') or []
    dep_tokens = {d.get('token') for d in deps if isinstance(d, dict)}
    text = files['Project/project.json'].decode('utf-8')
    for token in (TOKEN_NATIVE_CACHE, TOKEN_NATIVE_CACHE_V2, TOKEN_SGOTT):
        if token in text and token not in dep_tokens:
            raise ProjectBundleError(f'portable project contains undeclared external token {token}')
    return {
        'schema': SCHEMA,
        'status': 'PASS',
        'bundle_sha256': _sha(Path(bundle_zip)),
        'package_root': root,
        'owned_files': len(manifest.get('owned_files') or []),
        'external_dependencies': manifest.get('external_dependencies') or [],
    }


def extract_project_bundle(bundle_zip: Path, target_dir: Path, *, native_cache: Path | None = None, native_cache_v2: Path | None = None, sgott: Path | None = None) -> dict:
    bundle_zip = Path(bundle_zip).expanduser().resolve()
    root, manifest, files = _read_bundle(bundle_zip)
    project = json.loads(files['Project/project.json'].decode('utf-8'))
    if not isinstance(project, dict):
        raise ProjectBundleError('portable project root must be an object')
    deps = manifest.get('external_dependencies') or []
    for dep in deps:
        if not isinstance(dep, dict):
            raise ProjectBundleError('invalid external dependency row')
        did = dep.get('id')
        if did == 'native_prop_cache':
            if native_cache is None:
                raise ProjectBundleError('bundle requires --native-cache binding')
            cp = Path(native_cache).expanduser().resolve()
            _verify_native_cache_binding(cp, dep.get('signature') or {})
            project.setdefault('build', {}).setdefault('native_reuse', {})['cache_dir'] = str(cp)
        elif did == 'native_prop_cache_v2':
            if native_cache_v2 is None:
                raise ProjectBundleError('bundle requires --native-cache-v2 binding')
            cp2=Path(native_cache_v2).expanduser().resolve();_verify_native_cache_v2_binding(cp2,dep.get('signature') or {})
            project.setdefault('build',{}).setdefault('native_reuse_v2',{})['cache_dir']=str(cp2)
        elif did == 'sgott_js':
            if sgott is None:
                raise ProjectBundleError('bundle requires --sgott binding')
            sp = Path(sgott).expanduser().resolve()
            got = _sgott_signature(sp)
            if got != (dep.get('signature') or {}):
                raise ProjectBundleError('sgott.js binding provenance mismatch')
            if sp.is_dir():
                sp = sp / 'sgott.js'
            project.setdefault('build', {}).setdefault('fmep', {})['sgott_path'] = str(sp)
        else:
            raise ProjectBundleError(f'unknown external dependency id {did!r}')
    target = Path(target_dir).expanduser().resolve()
    if target.exists() and any(target.iterdir()):
        raise ProjectBundleError(f'target directory must be empty or absent: {target}')
    tmp = target.parent / (target.name + '.importing')
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        for member, data in sorted(files.items(), key=lambda kv: kv[0].casefold()):
            if not member.startswith('Project/') or member == 'Project/project.json':
                continue
            rel = PurePosixPath(member).relative_to('Project')
            dst = tmp / Path(*rel.parts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        (tmp / 'project.json').write_bytes(_json_bytes(project))
        validation = core.validate_project(project, tmp / 'project.json', check_files=True)
        if validation.get('status') != 'PASS':
            raise ProjectBundleError('imported project validation failed: ' + '; '.join(validation.get('errors', [])[:8]))
        report = {
            'schema': SCHEMA,
            'status': 'PASS_IMPORTED',
            'source_bundle_sha256': _sha(bundle_zip),
            'source_package_root': root,
            'project_id': (project.get('project') or {}).get('id'),
            'owned_files': len(manifest.get('owned_files') or []),
            'external_bindings': [d.get('id') for d in deps],
            'backend_validation': 'PASS',
        }
        (tmp / 'PROJECT_BUNDLE_IMPORT_REPORT.json').write_bytes(_json_bytes(report))
        if target.exists():
            target.rmdir()
        os.replace(tmp, target)
    except Exception:
        if tmp.exists():
            shutil.rmtree(tmp)
        raise
    return {**report, 'target': str(target), 'project_path': str(target / 'project.json')}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='EDF6 Map Tools deterministic project bundle pack/verify/extract tool')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('pack'); p.add_argument('project'); p.add_argument('output', nargs='?')
    v = sub.add_parser('verify'); v.add_argument('bundle')
    e = sub.add_parser('extract'); e.add_argument('bundle'); e.add_argument('target'); e.add_argument('--native-cache'); e.add_argument('--native-cache-v2'); e.add_argument('--sgott')
    ns = ap.parse_args(argv)
    if ns.cmd == 'pack':
        result = pack_project_bundle(Path(ns.project), Path(ns.output) if ns.output else None)
    elif ns.cmd == 'verify':
        result = verify_project_bundle(Path(ns.bundle))
    else:
        result = extract_project_bundle(Path(ns.bundle), Path(ns.target), native_cache=Path(ns.native_cache) if ns.native_cache else None, native_cache_v2=Path(ns.native_cache_v2) if ns.native_cache_v2 else None, sgott=Path(ns.sgott) if ns.sgott else None)
    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except ProjectBundleError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        raise SystemExit(2)
