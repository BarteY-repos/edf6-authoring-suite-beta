#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
CORE = BACKEND / 'Core'
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
import edf6_editor_core as core  # type: ignore
from static_scatter_core import verify_project_static_scatter, ScatterError as StaticScatterError

try:
    from project_bundle import _owned_references, ProjectBundleError
except ImportError:  # pragma: no cover
    from .project_bundle import _owned_references, ProjectBundleError

SCHEMA = 'EDF6_MAP_TOOLS_NATIVE_LIKE_PRODUCTION_PROFILE_V1'


class ProductionProfileError(ValueError):
    pass


def _load(path: Path) -> dict:
    try:
        x = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except Exception as e:
        raise ProductionProfileError(f'project.json is not readable JSON: {e}') from e
    if not isinstance(x, dict):
        raise ProductionProfileError('project root must be an object')
    return x


def validate_native_like_project(project: dict, project_path: Path | None = None, *, check_files: bool = True) -> dict:
    base = core.validate_project(project, project_path, check_files=check_files)
    errors = list(base.get('errors') or [])
    warnings = list(base.get('warnings') or [])
    facts: dict[str, object] = {}
    if base.get('status') == 'PASS':
        plan = core.make_plan(project, project_path, check_files=check_files)
        if plan.get('status') != 'PASS':
            errors.append('backend compile plan is not PASS')
        else:
            resolved = {row.get('asset_id'): row.get('resolved_backend') for row in plan.get('assets') or []}
            facts['resolved_backends'] = resolved
            bad = sorted(aid for aid, backend in resolved.items() if backend not in ('static_mdb_v1', 'native_reuse_v1', 'native_reuse_v2'))
            if bad:
                errors.append('native-like production profile excludes experimental/non-product backend(s): ' + ', '.join(bad))
            weather = ((plan.get('environment') or {}).get('weather') or {})
            facts['weather_mode'] = weather.get('mode')
            facts['weather_status'] = weather.get('status')
            if not str(weather.get('status', '')).startswith('RUNTIME_POSITIVE'):
                errors.append(f'weather path is not runtime-positive in current authority: {weather.get("status")!r}')
    try:
        owned = _owned_references(project)
        facts['portable_owned_reference_count'] = len({p for _label, p in owned})
    except ProjectBundleError as e:
        errors.append(f'project portability contract failed: {e}')

    assets = [a for a in (project.get('assets') or []) if isinstance(a, dict)]
    terrains = [a for a in assets if a.get('kind') == 'terrain']
    statics = [a for a in assets if a.get('kind') == 'authored_static']
    natives = [a for a in assets if a.get('kind') == 'native_prop']
    facts.update({'terrain_assets': len(terrains), 'authored_static_assets': len(statics), 'native_prop_assets': len(natives), 'instances': len(project.get('instances') or [])})
    if not terrains:
        errors.append('native-like production profile requires at least one authored Terrain asset')
    for a in terrains:
        col = a.get('collision') or {'mode': 'render_mesh'}
        if col.get('mode') == 'none':
            errors.append(f'terrain asset {a.get("id")!r} has collision disabled')
    for a in statics:
        col = a.get('collision') or {'mode': 'render_mesh'}
        if col.get('mode') == 'none':
            warnings.append(f'authored static {a.get("id")!r} is visual-only (collision disabled)')

    materials = project.get('materials') or {}
    supported_materials = {
        'standard_pbr_static_v1', 'artist_pbr_rmo',
        'pbr_alpha_cutout_v1', 'pbr_emissive_v1', 'pbr_alpha_blend_v1', 'glass_v1',
        'legacy_static_noao_v1', 'edf6_static_opaque', 'legacy_surface',
        'terrain_pbr_3uv_v1',
    }
    for mid, mat in materials.items() if isinstance(materials, dict) else []:
        kind = (mat or {}).get('kind') if isinstance(mat, dict) else None
        if kind not in supported_materials:
            errors.append(f'material {mid!r} is outside current native-like production profile: {kind!r}')

    build = project.get('build') if isinstance(project.get('build'), dict) else {}
    policy = build.get('backend_policy') if isinstance(build.get('backend_policy'), dict) else {}
    if bool(policy.get('allow_experimental_fmep', False)):
        errors.append('build.backend_policy.allow_experimental_fmep must be false for native-like production profile')
    if any(a.get('backend') == 'fmep_v0' for a in assets):
        errors.append('fmep_v0 is excluded from native-like production profile until projected-material runtime qualification is positive')

    move = build.get('runtime_move_limit')
    if not isinstance(move, dict) or move.get('mode') != 'authored_scene_bounds_v1':
        errors.append('native-like production profile requires runtime_move_limit authored_scene_bounds_v1')
    nav = build.get('fresh_navmesh')
    if terrains:
        if not isinstance(nav, dict):
            errors.append('native-like production profile requires fresh runtime navmesh when Terrain is present')
        else:
            if nav.get('mode') not in ('single_tile_active_clearance_v1', 'automatic_multitile_active_clearance_v1'):
                errors.append(f'unsupported native-like navmesh mode: {nav.get("mode")!r}')
            if nav.get('variants') != ['low', 'high']:
                errors.append('native-like runtime navmesh requires LOW/HIGH variants')
            if nav.get('semantic_groups') != 'explicit_from_blender_navigation_groups':
                errors.append('native-like runtime navmesh requires explicit Blender Navigation Groups')
    facts['runtime_move_limit'] = 'configured' if isinstance(move, dict) else 'missing'
    facts['runtime_navmesh'] = (nav or {}).get('mode') if isinstance(nav, dict) else None

    scatter_cfg=((project.get('authoring') or {}).get('static_scatter') if isinstance(project.get('authoring'),dict) else None)
    if scatter_cfg is not None:
        try:
            if project_path is None: raise StaticScatterError('project_path required')
            sr=verify_project_static_scatter(project,project_path)
            facts['static_scatter']={'status':'PASS','set_count':sr['set_count'],'instance_count':sr['instance_count'],'placements_sha256':sr['placements_sha256']}
            asset_by={a.get('id'):a for a in assets}
            spec_path=(Path(project_path).resolve().parent/scatter_cfg['source']).resolve()
            spec=json.loads(spec_path.read_text(encoding='utf-8'))
            bad=[]
            for row in spec.get('sets') or []:
                a=asset_by.get(row.get('asset_ref'))
                if not a or a.get('kind')!='authored_static' or a.get('backend')=='fmep_v0':bad.append(str(row.get('asset_ref')))
            if bad:errors.append('native-like Static Scatter requires authored_static/static_mdb assets only: '+', '.join(sorted(set(bad))))
        except Exception as e:
            errors.append(f'native-like Static Scatter verification failed: {e}')
    else:
        facts['static_scatter']={'status':'NOT_CONFIGURED','set_count':0,'instance_count':0}

    if natives:
        v1=[a for a in natives if a.get('backend','auto')!='native_reuse_v2']
        v2=[a for a in natives if a.get('backend')=='native_reuse_v2']
        if v1:
            nr = build.get('native_reuse') if isinstance(build.get('native_reuse'), dict) else {}
            if not nr.get('cache_dir'):
                errors.append('native_reuse_v1 props require an external Native Prop Cache binding')
        if v2:
            nr2 = build.get('native_reuse_v2') if isinstance(build.get('native_reuse_v2'), dict) else {}
            if not nr2.get('cache_dir'):
                errors.append('native_reuse_v2 props require an external Native Prop Cache V2 binding')
            facts['native_reuse_v2_profiles']=sorted({str((a.get('source') or {}).get('profile_id')) for a in v2})

    return {
        'schema': SCHEMA,
        'status': 'PASS_NATIVE_LIKE_PRODUCTION_PROFILE' if not errors else 'FAIL',
        'errors': errors,
        'warnings': sorted(set(warnings)),
        'facts': facts,
        'supported_scope': {
            'terrain_and_static_geometry': 'static_mdb_v1 runtime-positive path',
            'materials': 'Standard PBR Static + Terrain PBR 3-UV + compatibility static profiles',
            'collision': 'source-generated MAD/HKT current product path',
            'navigation': 'LOW/HIGH active-clearance single-tile or reciprocal automatic multi-tile',
            'environment': 'Fine compatibility or source-derived weather',
            'native_props': 'runtime-qualified V1 catalog and exact V26.5 FIX4 Native-Reuse V2 profiles via external derived cache',
            'gameplay_boundary': 'source-owned map.rmpa move_limit',
            'static_scatter': 'deterministic authoring-time expansion to ordinary runtime-positive authored-static instances',
        },
        'intentional_nonclaims': [
            '1:1 parity for every native EDF6 terrain/material subsystem',
            'FMEP projected-material cap2/cfg4 until direct runtime qualification',
            'active NVMD modifier authoring',
            'general combined gap+step nav transitions',
            'arbitrary native destructible/dynamic object profiles',
        ],
    }


def validate_native_like_project_file(path: Path) -> dict:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise ProductionProfileError(f'project.json missing: {p}')
    return validate_native_like_project(_load(p), p, check_files=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Validate an EDF6 Map Tools project against the current native-like production subset')
    ap.add_argument('project')
    ap.add_argument('--output')
    ns = ap.parse_args(argv)
    report = validate_native_like_project_file(Path(ns.project))
    text = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + '\n'
    if ns.output:
        Path(ns.output).write_text(text, encoding='utf-8')
    print(text, end='')
    return 0 if report['status'].startswith('PASS') else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except ProductionProfileError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        raise SystemExit(2)
