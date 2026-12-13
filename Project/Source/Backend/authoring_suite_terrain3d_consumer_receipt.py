#!/usr/bin/env python3
"""K28 authoring-only consumer provenance for existing Map Tools builds.

This binds *actual* R82 build products and Workspace V1 to a published K27
Terrain3D revision. It is not a new map writer, Mission rebind operation,
material conversion, or EDF6 runtime qualification.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from authoring_suite_terrain3d_freshness import (
    K27_DIRTY_SIDECAR, Terrain3DFreshnessError, _path, validate_publications,
)
from authoring_suite_map_source_inputs_k50 import SourceInputError, fingerprint

SCHEMA = 'EDF6_TERRAIN_CONSUMER_REBUILD_K28_V1'
FILENAME = 'EDF6_TERRAIN_CONSUMER_REBUILD_K28.json'
REQUIRED_ROLES = ('map_container', 'map_resources', 'collision_world', 'navmesh', 'navmesh_metadata')
QUALIFICATION = 'OFFLINE_R82_PRODUCTS__MAPREF_AND_BUNDLE_HOST_RUNTIME_PENDING'
MIXED_E2_QUALIFICATION = 'K27_FIELD_STATIC_E2_ONLY__MISSION_BUNDLE_ADOPTION_REFUSED'
MIXED_BUNDLE_QUALIFICATION = 'K27_FIELD_BUNDLE_QUALIFIED'


class ConsumerReceiptError(ValueError):
    pass


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path: Path) -> dict:
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 16 * 1024 * 1024:
        raise ConsumerReceiptError(f'missing/unsafe consumer input: {path}')
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ConsumerReceiptError(f'consumer JSON cannot be parsed: {path}') from exc
    if not isinstance(doc, dict):
        raise ConsumerReceiptError(f'consumer JSON is not an object: {path}')
    return doc


def _k27_sources(source: dict, source_path: Path) -> list[dict]:
    rows = []
    for asset in source.get('assets', []):
        pub = asset.get('terrain3d_publication')
        if not isinstance(pub, dict):
            continue
        mesh = _path(asset['source_mesh_path'], source_path)
        sidecar = mesh.parent / K27_DIRTY_SIDECAR
        if not sidecar.exists() and not sidecar.is_symlink():
            continue  # K14/K22 legacy remains backward compatible.
        # This guard checks status, source hash and presence of .pending first.
        try:
            validate_publications({'assets': [asset], 'project': source['project']}, source_path)
        except Terrain3DFreshnessError as exc:
            raise ConsumerReceiptError(str(exc)) from exc
        rows.append({
            'asset_id': asset['asset_id'],
            'render_sha256': pub['render_sha256'],
            'nav_sha256': pub['nav_sha256'],
            'paint_manifest_sha256': pub.get('paint_manifest_sha256', ''),
            'k27_receipt_path': str(sidecar.resolve()),
            'k27_receipt_sha256': _sha(sidecar),
        })
    return sorted(rows, key=lambda row: row['asset_id'].casefold())


def _workspace_module():
    # Reuse the existing Blender-free namespace loading contract. A direct
    # import of edf6_map_tools invokes __init__.py -> bpy outside Bforartists.
    from authoring_suite_map_bridge import load_map_modules
    _, _, workspace = load_map_modules(Path(__file__).resolve().parent / 'edf6_map_tools')
    return workspace


def make_receipt(source: dict, source_path: Path, workspace_path: Path,
                 workspace_manifest: dict) -> dict | None:
    """Return a K28 proof iff the build contains active K27-published terrain."""
    source_path = source_path.resolve()
    workspace_path = workspace_path.resolve()
    terrain = _k27_sources(source, source_path)
    if not terrain:
        return None
    verified = _workspace_module().validate_workspace_manifest(workspace_path, verify_resources=True)
    if verified != workspace_manifest:
        raise ConsumerReceiptError('Workspace changed since the retained writer produced it')
    report_path = workspace_path.parent / verified['build']['report']
    report = _read_json(report_path)
    if report.get('status') != 'PASS':
        raise ConsumerReceiptError('Map backend BUILD_REPORT is not PASS')
    resources = verified['build']['resources']
    products = {}
    for role in REQUIRED_ROLES:
        matches = [row for row in resources if row['role'] == role]
        if not matches:
            raise ConsumerReceiptError(f'Map build has no actual required {role} output')
        products[role] = [{'path': row['path'], 'sha256': row['sha256']}
                          for row in matches]
    project = verified['project']
    if project['map_family'] != source['project']['map_family'] or project['id'] != source['project']['id']:
        raise ConsumerReceiptError('Workspace and authored MapSource identity mismatch')
    try:
        source_inputs_sha = fingerprint(source, source_path, output_root=workspace_path.parent)
    except SourceInputError as exc:
        raise ConsumerReceiptError(f'K28 transitive Map Source input proof: {exc}') from exc
    result = {
        'schema': SCHEMA,
        'status': 'PASS_OFFLINE_R82_REBUILD',
        'qualification': QUALIFICATION,
        'map_family': project['map_family'],
        'project_id': project['id'],
        'map_source_path': str(source_path),
        'map_source_sha256': _sha(source_path),
        'source_inputs_sha256': source_inputs_sha,
        'workspace_sha256': _sha(workspace_path),
        'build_report_sha256': _sha(report_path),
        'terrain_assets': terrain,
        'products': products,
        'scatter_qualification': 'WORKSPACE_SEMANTICS_ONLY__EDF6_RUNTIME_PENDING'
            if verified['authoring'].get('static_scatter') else 'NOT_REQUESTED',
        'material_qualification': 'SOURCE_SNAPSHOT_ONLY__EDF6_3UV_MAPPING_NOT_PROVEN',
    }
    # A K27-backed Field+Static build needs a positive, source-bound E2
    # consumer identity. Ordinary K28 receipts stay byte/schema compatible.
    # The mixed qualification cannot be used by K41 for Mission adoption.
    if source['project'].get('allow_mixed_fmep_offline') is True:
        if source['project'].get('allow_experimental_fmep') is not True:
            raise ConsumerReceiptError('mixed K27 source lacks the primary Field opt-in')
        result['mixed_field_qualification'] = MIXED_E2_QUALIFICATION
    elif source['project'].get('allow_mixed_fmep_bundle') is True:
        if source['project'].get('allow_experimental_fmep') is not True:
            raise ConsumerReceiptError('mixed K27 bundle source lacks the primary Field opt-in')
        result['mixed_field_qualification'] = MIXED_BUNDLE_QUALIFICATION
    return result


def verify_receipt(receipt_path: Path) -> dict:
    """Fail closed for changed source/consumer bytes, including post-build edits."""
    receipt_path = Path(receipt_path).resolve()
    if Path(str(receipt_path) + '.pending').exists():
        raise ConsumerReceiptError('K28 receipt write is incomplete')
    doc = _read_json(receipt_path)
    if (doc.get('schema') != SCHEMA or doc.get('status') != 'PASS_OFFLINE_R82_REBUILD'
            or doc.get('qualification') != QUALIFICATION):
        raise ConsumerReceiptError('unsupported K28 consumer receipt or status')
    source = Path(doc['map_source_path'])
    workspace = receipt_path.parent / 'EDF6_MAP_TOOLS_WORKSPACE.json'
    if _sha(source) != doc['map_source_sha256'] or _sha(workspace) != doc['workspace_sha256']:
        raise ConsumerReceiptError('Terrain3D MapSource or Workspace revision changed after K28 build')
    current = _workspace_module().validate_workspace_manifest(workspace, verify_resources=True)
    report = workspace.parent / current['build']['report']
    if _sha(report) != doc['build_report_sha256']:
        raise ConsumerReceiptError('K28 BUILD_REPORT changed since build')
    source_doc = _read_json(source)
    mixed_e2 = source_doc.get('project', {}).get('allow_mixed_fmep_offline') is True
    mixed_bundle = source_doc.get('project', {}).get('allow_mixed_fmep_bundle') is True
    if mixed_e2:
        if (source_doc['project'].get('allow_experimental_fmep') is not True
                or doc.get('mixed_field_qualification') != MIXED_E2_QUALIFICATION):
            raise ConsumerReceiptError('mixed K27 Field consumer lacks explicit E2-only qualification')
    elif mixed_bundle:
        if (source_doc['project'].get('allow_experimental_fmep') is not True
                or doc.get('mixed_field_qualification') != MIXED_BUNDLE_QUALIFICATION):
            raise ConsumerReceiptError('mixed K27 Field bundle consumer lacks explicit bundle qualification')
    elif 'mixed_field_qualification' in doc:
        raise ConsumerReceiptError('ordinary K28 consumer carries foreign mixed Field qualification')
    if (current['project']['id'] != doc['project_id'] or
            current['project']['map_family'] != doc['map_family']):
        raise ConsumerReceiptError('K28 Workspace identity changed')
    rows = _k27_sources(source_doc, source)
    if not rows or rows != doc['terrain_assets']:
        raise ConsumerReceiptError('K27 terrain publication was edited after consumer rebuild')
    # Older K28 receipts may be inspected historically, but only newly issued
    # receipts attest to non-JSON OBJ/DDS/K87 Paint dependencies. K41 refuses
    # runtime adoption of a legacy receipt without this transitive proof.
    if 'source_inputs_sha256' in doc:
        try:
            actual_inputs = fingerprint(source_doc, source, output_root=workspace.parent)
        except SourceInputError as exc:
            raise ConsumerReceiptError(f'K28 source input missing/unsafe after build: {exc}') from exc
        if actual_inputs != doc['source_inputs_sha256']:
            raise ConsumerReceiptError('K28 transitive source inputs changed after consumer rebuild')
    actual = {}
    for role in REQUIRED_ROLES:
        actual[role] = [{'path': row['path'], 'sha256': row['sha256']}
                        for row in current['build']['resources'] if row['role'] == role]
    if actual != doc['products']:
        raise ConsumerReceiptError('K28 derived product/output registry drift')
    return doc


def publish_receipt(source: dict, source_path: Path, workspace_path: Path,
                    workspace_manifest: dict) -> Path | None:
    """Atomically commit after the *existing* writer/Workspace validation passes."""
    result = make_receipt(source, source_path, workspace_path, workspace_manifest)
    if result is None:
        return None
    target = workspace_path.parent / FILENAME
    pending = Path(str(target) + '.pending')
    try:
        pending.write_text(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        # Prevent a race between the build's final preflight and receipt commit.
        if make_receipt(source, source_path, workspace_path, workspace_manifest) != result:
            raise ConsumerReceiptError('Terrain3D source or derived outputs changed while signing K28')
        os.replace(pending, target)
        verify_receipt(target)
    except Exception:
        # Deliberately preserve .pending on an interrupted/error commit so all
        # K28-aware Mission consumers block until a successful rebuild.
        raise
    return target

