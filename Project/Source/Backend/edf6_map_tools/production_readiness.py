from __future__ import annotations

import hashlib
import json
from collections import Counter
try:
    from .golden_native_v2 import project_has_exact_golden_v2_set, project_golden_v2_models
except ImportError:
    from golden_native_v2 import project_has_exact_golden_v2_set, project_golden_v2_models
from pathlib import Path

try:
    from .workspace_manifest import validate_workspace_manifest, WorkspaceManifestError
except ImportError:
    from workspace_manifest import validate_workspace_manifest, WorkspaceManifestError

SCHEMA = 'EDF6_MAP_TOOLS_PRODUCTION_READINESS_V1'

class ProductionReadinessError(ValueError):
    pass


def _load(path: Path, label: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except Exception as e:
        raise ProductionReadinessError(f'{label} is not readable JSON: {e}') from e
    if not isinstance(data, dict):
        raise ProductionReadinessError(f'{label} root must be an object')
    return data


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _status(exercised: bool, *, external: bool = False) -> str:
    if exercised:
        return 'PASS_EXERCISED'
    return 'NOT_EXERCISED_EXTERNAL_OPTIONAL' if external else 'NOT_EXERCISED_OPTIONAL'


def build_production_readiness(project_path: Path, output_dir: Path, workspace_path: Path | None = None, *, require_golden_coverage: bool = False, require_golden_native_v2: bool = False) -> dict:
    project_path = Path(project_path).resolve()
    output_dir = Path(output_dir).resolve()
    workspace_path = Path(workspace_path or (output_dir / 'EDF6_MAP_TOOLS_WORKSPACE.json')).resolve()
    if not project_path.is_file():
        raise ProductionReadinessError(f'project.json missing: {project_path}')
    project = _load(project_path, 'project.json')
    build_path = output_dir / 'BUILD_REPORT.json'
    workflow_path = output_dir / 'EDF6_MAPPER_WORKFLOW_REPORT.json'
    profile_path = output_dir / 'EDF6_NATIVE_LIKE_PRODUCTION_PROFILE.json'
    for p, label in ((build_path, 'BUILD_REPORT.json'), (workflow_path, 'EDF6_MAPPER_WORKFLOW_REPORT.json'), (profile_path, 'EDF6_NATIVE_LIKE_PRODUCTION_PROFILE.json'), (workspace_path, 'EDF6_MAP_TOOLS_WORKSPACE.json')):
        if not p.is_file():
            raise ProductionReadinessError(f'{label} missing')
    build = _load(build_path, 'BUILD_REPORT.json')
    workflow = _load(workflow_path, 'EDF6_MAPPER_WORKFLOW_REPORT.json')
    profile = _load(profile_path, 'EDF6_NATIVE_LIKE_PRODUCTION_PROFILE.json')
    try:
        workspace = validate_workspace_manifest(workspace_path)
    except WorkspaceManifestError as e:
        raise ProductionReadinessError(f'Workspace V1 validation failed: {e}') from e

    errors: list[str] = []
    if build.get('status') != 'PASS':
        errors.append('BUILD_REPORT is not PASS')
    if not str(workflow.get('status', '')).startswith('PASS'):
        errors.append('mapper workflow report is not PASS')
    if not str(profile.get('status', '')).startswith('PASS'):
        errors.append('Native-like Production Profile is not PASS')
    family = ((project.get('project') or {}).get('map_family'))
    if (workspace.get('project') or {}).get('map_family') != family:
        errors.append('workspace map family does not match project')

    assets = [a for a in (project.get('assets') or []) if isinstance(a, dict)]
    instances = [i for i in (project.get('instances') or []) if isinstance(i, dict)]
    materials = project.get('materials') if isinstance(project.get('materials'), dict) else {}
    material_kinds = Counter(str((m or {}).get('kind')) for m in materials.values() if isinstance(m, dict))
    asset_by_id = {str(a.get('id')): a for a in assets if isinstance(a.get('id'), str)}
    instance_refs = Counter(str(i.get('asset_ref')) for i in instances if isinstance(i.get('asset_ref'), str))
    terrain_assets = [a for a in assets if a.get('kind') == 'terrain']
    static_assets = [a for a in assets if a.get('kind') == 'authored_static']
    native_assets = [a for a in assets if a.get('kind') == 'native_prop']
    native_v2_assets = [a for a in native_assets if a.get('backend') == 'native_reuse_v2']
    native_v2_models = project_golden_v2_models(assets)
    exact_golden_v2 = project_has_exact_golden_v2_set(assets)
    collision_enabled = [a for a in terrain_assets + static_assets if (a.get('collision') or {'mode':'render_mesh'}).get('mode') != 'none']
    visual_only_static = [a for a in static_assets if (a.get('collision') or {'mode':'render_mesh'}).get('mode') == 'none']
    multi_material_assets = [a for a in assets if isinstance(a.get('material_bindings'), dict) and len(a.get('material_bindings') or {}) > 1]
    shared_asset_refs = sorted(k for k, n in instance_refs.items() if n > 1)

    scatter_facts = ((profile.get('facts') or {}).get('static_scatter') or {})
    scatter_instances = int(scatter_facts.get('instance_count') or 0)
    scatter_sets = int(scatter_facts.get('set_count') or 0)

    files = build.get('files') if isinstance(build.get('files'), dict) else {}
    resource_bytes = 0
    resource_groups = Counter()
    resources = []
    for name, meta in sorted(files.items(), key=lambda kv: kv[0].casefold()):
        q = output_dir / name
        if not q.is_file():
            errors.append(f'build resource missing on disk: {name}')
            continue
        size = q.stat().st_size
        if int((meta or {}).get('bytes', -1)) != size or (meta or {}).get('sha256') != _sha(q):
            errors.append(f'build resource hash/size drift: {name}')
        resource_bytes += size
        suffix = '.'.join(name.split('.')[1:]).upper() if '.' in name else 'OTHER'
        resource_groups[suffix] += size
        resources.append({'name': name, 'bytes': size, 'sha256': _sha(q)})

    nav = workspace.get('navigation') if isinstance(workspace.get('navigation'), dict) else {}
    nav_product = nav.get('runtime_product') if isinstance(nav.get('runtime_product'), dict) else {}
    tile_count = int(nav_product.get('tile_count') or 0)
    runtime_nav_files = nav.get('runtime_files') == 'packaged'
    move_limit = (((workspace.get('authoring') or {}).get('recommended_move_limit') or {}).get('runtime_packaging') == 'packaged')
    sem = (workspace.get('authoring') or {}).get('semantic_instances') or []
    ws_instances = (workspace.get('scene') or {}).get('instances') or []
    semantic_coverage = len(sem) == len(ws_instances) and bool(ws_instances)
    weather = build.get('weather') if isinstance(build.get('weather'), dict) else {}
    weather_mode = weather.get('mode')
    weather_runtime_positive = str(((profile.get('facts') or {}).get('weather_status') or '')).startswith('RUNTIME_POSITIVE')

    terrain_pbr = material_kinds.get('terrain_pbr_3uv_v1', 0) > 0
    standard_pbr = any(material_kinds.get(k, 0) > 0 for k in ('standard_pbr_static_v1', 'artist_pbr_rmo'))
    source_weather = str(weather_mode).lower() in (
        'source_profile', 'source-derived', 'source_derived',
        'builtin_daylight_v1', 'builtin_daylight',
        'builtin_sunset_v1', 'builtin_night_v1', 'builtin_overcast_v1', 'builtin_winter_v1', 'builtin_cave_v1',
        'authored_weather_v1',
    )
    auto_multitile = nav_product.get('mode') == 'automatic_multitile_active_clearance_v1' and tile_count > 1
    deterministic = build.get('deterministic_double_build') == 'PASS_FRESH_PROCESS_A_B'

    core = {
        'native_like_profile': 'PASS' if str(profile.get('status','')).startswith('PASS') else 'FAIL',
        'normal_build': 'PASS' if build.get('status') == 'PASS' else 'FAIL',
        'mapper_workflow': 'PASS' if str(workflow.get('status','')).startswith('PASS') else 'FAIL',
        'workspace_v1': 'PASS' if workspace.get('schema') == 'EDF6_MAP_TOOLS_WORKSPACE_V1' else 'FAIL',
        'workspace_semantic_coverage': 'PASS' if semantic_coverage else 'FAIL',
        'terrain_present': 'PASS' if terrain_assets else 'FAIL',
        'terrain_collision_present': 'PASS' if terrain_assets and all((a.get('collision') or {'mode':'render_mesh'}).get('mode') != 'none' for a in terrain_assets) else 'FAIL',
        'runtime_move_limit': 'PASS' if move_limit else 'FAIL',
        'runtime_low_high_navmesh': 'PASS' if runtime_nav_files else 'FAIL',
        'runtime_positive_environment': 'PASS' if weather_runtime_positive else 'FAIL',
        'resource_hash_closure': 'PASS' if not any('resource' in e and ('missing' in e or 'drift' in e) for e in errors) else 'FAIL',
    }
    for key, value in core.items():
        if value != 'PASS':
            errors.append(f'core readiness check failed: {key}')

    capability = {
        'terrain_pbr_3uv': _status(terrain_pbr),
        'standard_pbr_static': _status(standard_pbr),
        'multi_material_static': _status(bool(multi_material_assets)),
        'shared_static_instances': _status(bool(shared_asset_refs)),
        'static_scatter': _status(scatter_instances > 0),
        'automatic_multitile_streaming': _status(auto_multitile),
        'native_props': _status(bool(native_assets), external=True),
        'golden_native_reuse_v2_set': _status(exact_golden_v2, external=not require_golden_native_v2),
        'source_derived_weather': _status(source_weather, external=True),
    }
    golden_targets = ['terrain_pbr_3uv', 'standard_pbr_static', 'multi_material_static', 'shared_static_instances', 'static_scatter', 'automatic_multitile_streaming']
    if require_golden_native_v2: golden_targets.append('golden_native_reuse_v2_set')
    golden_missing = [k for k in golden_targets if capability[k] != 'PASS_EXERCISED']
    golden_status = 'PASS_GOLDEN_SMOKE_COVERAGE' if not golden_missing else 'INCOMPLETE_GOLDEN_SMOKE_COVERAGE'
    if require_golden_coverage and golden_missing:
        errors.append('golden smoke coverage missing: ' + ', '.join(golden_missing))

    metrics = {
        'assets': {
            'total': len(assets), 'terrain': len(terrain_assets), 'authored_static': len(static_assets), 'native_prop': len(native_assets), 'native_reuse_v2': len(native_v2_assets), 'native_reuse_v2_models': native_v2_models,
            'collision_enabled_terrain_and_static': len(collision_enabled), 'visual_only_static': len(visual_only_static), 'multi_material': len(multi_material_assets),
        },
        'instances': {
            'project_total': len(instances), 'workspace_total': len(ws_instances), 'workspace_semantic_rows': len(sem),
            'shared_asset_refs': shared_asset_refs, 'max_instances_for_one_asset': max(instance_refs.values(), default=0),
            'scatter_sets': scatter_sets, 'scatter_instances': scatter_instances,
        },
        'materials': {'total': len(materials), 'kinds': dict(sorted(material_kinds.items()))},
        'navigation': {'mode': nav_product.get('mode'), 'tile_count': tile_count, 'runtime_files': nav.get('runtime_files')},
        'environment': {'build_mode': weather_mode, 'profile_fact_mode': (profile.get('facts') or {}).get('weather_mode'), 'runtime_positive': weather_runtime_positive},
        'resources': {'count': len(resources), 'bytes_total': resource_bytes, 'bytes_by_suffix': dict(sorted(resource_groups.items())), 'files': resources},
        'determinism': {'fresh_process_build': deterministic},
    }
    status = 'PASS_NATIVE_LIKE_PRODUCTION_READY_OFFLINE' if not errors else 'FAIL'
    return {
        'schema': SCHEMA,
        'status': status,
        'errors': sorted(set(errors)),
        'warnings': sorted(set(profile.get('warnings') or [])),
        'project_id': (project.get('project') or {}).get('id'),
        'map_family': family,
        'core_readiness': core,
        'capability_exercise': capability,
        'golden_smoke_coverage': {'status': golden_status, 'required_targets': list(golden_targets), 'missing': golden_missing, 'require_golden_native_v2': bool(require_golden_native_v2)},
        'metrics': metrics,
        'policy': {
            'performance_thresholds': 'NOT_GUESSED__METRICS_ONLY',
            'native_props': 'optional external-cache capability for ordinary maps; A2Z Golden requires the exact three runtime-qualified Native-Reuse V2 profiles',
            'source_derived_weather': 'optional alternative environment path; Fine compatibility remains valid native-like environment',
            'runtime_claim': 'NO_EXACT_CURRENT_BUILD_EDF6_RUNTIME_CLAIM',
        },
    }


def write_production_readiness(path: Path, report: dict) -> Path:
    p = Path(path)
    p.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n', encoding='utf-8')
    return p
