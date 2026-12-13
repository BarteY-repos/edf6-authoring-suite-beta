#!/usr/bin/env python3
"""Fail-closed *authoring-source* provenance for Terrain3D published OBJ.

No runtime/writer format changes. Called by the existing Map Source bridge on both
inspect and build, before any backend project mutation or Workspace publication.
EDF SDK authority: /EDF6_AUTHORING_SUITE/EDF_SDK_START_HERE.md -> MDB-1.0.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re

SCHEMA = "EDF6_TERRAIN3D_PUBLICATION_K14_V1"
K19_SCHEMA = "EDF6_TERRAIN3D_PUBLICATION_K19_V1"
PAINT_SCHEMA = "EDF6_TERRAIN3D_PAINT_SOURCE_K19_V1"
K20_SCHEMA = "EDF6_TERRAIN3D_PUBLICATION_K20_V1"
K20_PAINT_SCHEMA = "EDF6_TERRAIN3D_PAINT_SOURCE_K20_V1"
K22_SCHEMA = "EDF6_TERRAIN3D_PUBLICATION_K22_V1"
K22_PAINT_SCHEMA = "EDF6_TERRAIN3D_PAINT_SOURCE_K22_V1"
K22_SHADER_SCHEMA = "EDF6_TERRAIN3D_NATIVE_SHADER_K22_V1"
K87_FMEP_ARRAY_REVISION = "neutral_detail_native_lod_v2"
K27_DIRTY_SCHEMA = "EDF6_TERRAIN_DIRTY_K27_V1"
K27_DIRTY_SIDECAR = ".edf6_terrain_dirty_k27.json"
HASH = re.compile(r"[a-f0-9]{64}\Z")
GENERATOR = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
PAINT_NAME = re.compile(r"paint_(control|color)_(p|m)(0|[1-9][0-9]*)_(p|m)(0|[1-9][0-9]*)_([a-f0-9]{20})\.bin\Z")
MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_PAINT_REGIONS = 16
MAX_PAINT_BYTES = 128 * 1024 * 1024
MAX_PAINT_MANIFEST = 1 * 1024 * 1024
PALETTE_PARAMS = {'normal_depth', 'ao_strength', 'ao_light_affect', 'roughness', 'displacement_scale',
                  'displacement_offset', 'uv_scale', 'detiling_rotation', 'detiling_shift', 'albedo_color'}
K22_SHADER_FLAGS = {'auto_shader_enabled', 'shader_override_enabled', 'buffer_shader_override_enabled',
                    'show_autoshader', 'show_control_blend'}
K22_SHADER_BASE = {'private', 'general_uniforms', 'ground_level', 'region_blend', 'flat_terrain_normals',
                   'distant_normal_scale', 'blend_sharpness', 'mipmaps', 'bias_distance', 'mipmap_bias', 'depth_blur'}
K22_SHADER_AUTO = {'auto_shader', 'auto_slope', 'auto_height_reduction',
                   'auto_base_texture', 'auto_overlay_texture'}


class Terrain3DFreshnessError(ValueError):
    pass


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _path(text: str, origin: Path) -> Path:
    # Existing bridge permits absolute portable Godot paths or source relative
    # references. Restrict this specific publication to authored source storage.
    raw = Path(text)
    return (raw if raw.is_absolute() else origin.parent / raw).resolve(strict=False)


def _verify_k27_event_gate(asset: dict, pub: dict, aid: str, source_path: Path) -> None:
    """Respect native editor dirty events even when an OLD MapSource JSON is built directly.

    K22 projects without a K27 sidecar retain their existing SHA checks. K27
    sidecars are atomic last-known source receipts, never a rebuild proof.
    """
    mesh = _path(asset['source_mesh_path'], source_path)
    sidecar = mesh.parent / K27_DIRTY_SIDECAR
    pending = mesh.parent / (K27_DIRTY_SIDECAR + '.pending')
    if pending.exists() or pending.is_symlink():
        raise Terrain3DFreshnessError(f'asset {aid}: incomplete K27 Terrain3D dirty write; republish')
    if not sidecar.exists() and not sidecar.is_symlink():
        return
    if not sidecar.is_file() or sidecar.is_symlink() or sidecar.stat().st_size > 64 * 1024:
        raise Terrain3DFreshnessError(f'asset {aid}: invalid K27 Terrain3D dirty receipt')
    try:
        data = json.loads(sidecar.read_text(encoding='utf-8'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise Terrain3DFreshnessError(f'asset {aid}: unreadable K27 Terrain3D dirty receipt') from exc
    keys = {'schema', 'status', 'asset_id', 'publication_allowed', 'dirty_products',
            'signals', 'event_count', 'geometry_sha256', 'nav_source_sha256',
            'paint_manifest_sha256'}
    if (not isinstance(data, dict) or set(data) != keys or data['schema'] != K27_DIRTY_SCHEMA
        or data['asset_id'] != aid or type(data['event_count']) is not int
        or not isinstance(data['dirty_products'], list) or not isinstance(data['signals'], list)):
        raise Terrain3DFreshnessError(f'asset {aid}: malformed K27 Terrain3D dirty receipt')
    if (data['status'] != 'PUBLISHED' or data['publication_allowed'] is not True
        or data['dirty_products'] or data['signals'] or data['event_count'] != 0):
        raise Terrain3DFreshnessError(f'asset {aid}: K27 native Terrain3D edit left dependent outputs dirty; republish')
    expected = {'geometry_sha256': pub['render_sha256'], 'nav_source_sha256': pub['nav_sha256'],
                'paint_manifest_sha256': pub.get('paint_manifest_sha256', '')}
    if any(data[key] != digest for key, digest in expected.items()):
        raise Terrain3DFreshnessError(f'asset {aid}: K27 newer Terrain3D publication supersedes this MapSource JSON')


def _verify_palette(manifest: dict, root: Path, aid: str, bytes_used: int) -> int:
    """Validate K20 exact Texture2D resource bytes and material scalar state.

    No conversion to native EDF materials is performed here.
    """
    palette, count = manifest['palette'], manifest['palette_count']
    if not isinstance(palette, list) or type(count) is not int or not 0 <= count <= 32 or len(palette) != count:
        raise Terrain3DFreshnessError(f"asset {aid}: invalid K20 Terrain3D palette size")
    seen_ids: set[int] = set()
    verified = 0
    for index, row in enumerate(palette):
        if not isinstance(row, dict) or row.get('slot') != index or type(row.get('slot')) is not int:
            raise Terrain3DFreshnessError(f"asset {aid}: invalid K20 palette slot index")
        if row.get('empty') is True:
            if set(row) != {'slot', 'empty'}:
                raise Terrain3DFreshnessError(f"asset {aid}: invalid empty K20 palette slot")
            continue
        if set(row) != {'slot', 'empty', 'id', 'name', 'params', 'channels'} or row['empty'] is not False:
            raise Terrain3DFreshnessError(f"asset {aid}: malformed K20 palette entry")
        if type(row['id']) is not int or not 0 <= row['id'] < 32 or row['id'] in seen_ids:
            raise Terrain3DFreshnessError(f"asset {aid}: invalid/duplicate Terrain3D palette ID")
        seen_ids.add(row['id'])
        if not isinstance(row['name'], str) or len(row['name']) > 128:
            raise Terrain3DFreshnessError(f"asset {aid}: invalid Terrain3D palette name")
        params = row['params']
        if not isinstance(params, dict) or set(params) != PALETTE_PARAMS:
            raise Terrain3DFreshnessError(f"asset {aid}: incomplete Terrain3D palette parameters")
        for key, value in params.items():
            values = value if key == 'albedo_color' else [value]
            if not isinstance(values, list) or (key == 'albedo_color' and len(values) != 4):
                raise Terrain3DFreshnessError(f"asset {aid}: malformed palette parameter {key}")
            if any(type(x) not in (int, float) or not math.isfinite(x) for x in values):
                raise Terrain3DFreshnessError(f"asset {aid}: nonfinite palette parameter {key}")
        channels = row['channels']
        if not isinstance(channels, dict) or set(channels) != {'albedo', 'normal'}:
            raise Terrain3DFreshnessError(f"asset {aid}: invalid palette texture channels")
        for channel, source in channels.items():
            if source is None:
                continue
            required = {'width', 'height', 'format', 'size_bytes', 'sha256', 'file', 'resource_path'}
            if not isinstance(source, dict) or set(source) != required:
                raise Terrain3DFreshnessError(f"asset {aid}: malformed palette {channel} image")
            w, h, fmt, size = (source[k] for k in ('width', 'height', 'format', 'size_bytes'))
            if any(type(x) is not int for x in (w, h, fmt, size)) or not (1 <= w <= 4096 and 1 <= h <= 4096 and 0 <= fmt <= 64 and 1 <= size <= 16 * 1024 * 1024):
                raise Terrain3DFreshnessError(f"asset {aid}: invalid palette {channel} image shape")
            digest, filename, origin = source['sha256'], source['file'], source['resource_path']
            if (not isinstance(digest, str) or not HASH.fullmatch(digest) or
                not isinstance(filename, str) or filename != f'paint_palette_{index}_{channel}_{digest[:20]}.bin' or
                not isinstance(origin, str) or len(origin) > 1024):
                raise Terrain3DFreshnessError(f"asset {aid}: invalid palette {channel} source/filename")
            bytes_used += size
            if bytes_used > MAX_PAINT_BYTES:
                raise Terrain3DFreshnessError(f"asset {aid}: Paint + palette exceed archive limits")
            blob = root / filename
            if not blob.is_file() or blob.is_symlink() or blob.stat().st_size != size or _digest(blob) != digest:
                raise Terrain3DFreshnessError(f"asset {aid}: stale or modified K20 palette texture: {filename}")
            verified += 1
    return verified


def _verify_shader_snapshot(shader: dict, aid: str) -> dict:
    """K22 pinned native Terrain3D 1.1 state; unset shader defaults remain unknown."""
    fields = {'schema', 'terrain3d_vendor', 'material_class', 'flags', 'params',
              'effective_defaults', 'visual_parity'}
    if not isinstance(shader, dict) or set(shader) != fields or (
        shader['schema'] != K22_SHADER_SCHEMA or shader['terrain3d_vendor'] != '1.1.0-stable-4'
        or shader['material_class'] != 'Terrain3DMaterial'
        or shader['effective_defaults'] != 'UNRESOLVED_FROM_HEADLESS_NATIVE_API'
        or shader['visual_parity'] != 'NOT_VERIFIED_EDF6_OR_TERRAIN3D_RENDER'
    ):
        raise Terrain3DFreshnessError(f'asset {aid}: unsupported K22 native shader provenance')
    flags = shader['flags']
    if not isinstance(flags, dict) or set(flags) != K22_SHADER_FLAGS or any(type(v) is not bool for v in flags.values()):
        raise Terrain3DFreshnessError(f'asset {aid}: malformed K22 native shader flags')
    if flags['shader_override_enabled'] or flags['buffer_shader_override_enabled']:
        raise Terrain3DFreshnessError(f'asset {aid}: custom shader override is not K22-qualified')
    params = shader['params']
    required = K22_SHADER_BASE | K22_SHADER_AUTO
    allowed_shapes = {frozenset(K22_SHADER_BASE), frozenset(required)}
    if not isinstance(params, dict) or frozenset(params) not in allowed_shapes or (
        flags['auto_shader_enabled'] and set(params) != required
    ):
        raise Terrain3DFreshnessError(f'asset {aid}: incomplete native Terrain3D shader parameter set')
    explicit = 0
    for key, record in params.items():
        if not isinstance(record, dict) or record.get('kind') not in {'native_default_unresolved', 'bool', 'int', 'float'}:
            raise Terrain3DFreshnessError(f'asset {aid}: malformed K22 shader parameter {key}')
        if record['kind'] == 'native_default_unresolved':
            if set(record) != {'kind'}:
                raise Terrain3DFreshnessError(f'asset {aid}: invalid K22 unset parameter {key}')
            continue
        if set(record) != {'kind', 'value'}:
            raise Terrain3DFreshnessError(f'asset {aid}: missing shader parameter value {key}')
        value = record['value']
        valid = ((record['kind'] == 'bool' and type(value) is bool) or
                 (record['kind'] == 'int' and type(value) is int) or
                 (record['kind'] == 'float' and type(value) is float and math.isfinite(value)))
        if not valid:
            raise Terrain3DFreshnessError(f'asset {aid}: wrong/nonfinite shader parameter type {key}')
        if key in {'auto_base_texture', 'auto_overlay_texture'} and (type(value) is not int or not 0 <= value <= 31):
            raise Terrain3DFreshnessError(f'asset {aid}: autoshader texture index out of range')
        explicit += 1
    return {'shader_source_status': 'PASS_NATIVE_STATE_SOURCE_ONLY__DEFAULTS_UNRESOLVED',
            'shader_explicit_parameter_count': explicit, 'shader_autoshader_enabled': flags['auto_shader_enabled']}


def _verify_paint_archive(pub: dict, aid: str, source_path: Path) -> dict:
    """K19: archive raw Terrain3D control/color maps, NOT a native material."""
    manifest_sha = pub['paint_manifest_sha256']
    manifest_path = pub['paint_manifest_path']
    if not isinstance(manifest_sha, str) or not HASH.fullmatch(manifest_sha):
        raise Terrain3DFreshnessError(f"asset {aid}: malformed K19 Paint manifest digest")
    if not isinstance(manifest_path, str) or not manifest_path.strip():
        raise Terrain3DFreshnessError(f"asset {aid}: missing K19 Paint manifest path")
    path = _path(manifest_path, source_path)
    if path.name != f'paint_{manifest_sha[:20]}.json' or path.parent.name != aid or path.parent.parent.name != 'EDF6TerrainGenerated':
        raise Terrain3DFreshnessError(f"asset {aid}: K19 Paint manifest path is outside its generated source directory")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_PAINT_MANIFEST or _digest(path) != manifest_sha:
        raise Terrain3DFreshnessError(f"asset {aid}: missing or stale K19 Paint manifest")
    try:
        manifest = json.loads(path.read_text(encoding='utf-8'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise Terrain3DFreshnessError(f"asset {aid}: invalid K19 Paint manifest JSON") from exc
    is_k22 = pub['schema'] == K22_SCHEMA
    is_k20 = pub['schema'] in {K20_SCHEMA, K22_SCHEMA}
    fields = {'schema', 'asset_id', 'region_count', 'records'} | ({'palette_count', 'palette'} if is_k20 else set()) | ({'shader'} if is_k22 else set())
    # Legacy K22 archives were published with an implicit 1 m lattice.
    # A new producer may explicitly record the native spacing.
    if is_k22 and isinstance(manifest, dict) and 'vertex_spacing' in manifest:
        spacing = manifest['vertex_spacing']
        if type(spacing) not in (int, float) or not math.isfinite(spacing) or not 0 < spacing <= 10000:
            raise Terrain3DFreshnessError(f"asset {aid}: invalid Terrain3D vertex spacing")
        fields.add('vertex_spacing')
    expected_schema = K22_PAINT_SCHEMA if is_k22 else K20_PAINT_SCHEMA if is_k20 else PAINT_SCHEMA
    if not isinstance(manifest, dict) or set(manifest) != fields or manifest['schema'] != expected_schema or manifest['asset_id'] != aid:
        raise Terrain3DFreshnessError(f"asset {aid}: K19 Paint manifest schema/identity mismatch")
    count, records = manifest['region_count'], manifest['records']
    if type(count) is not int or not 1 <= count <= MAX_PAINT_REGIONS or not isinstance(records, list) or len(records) != 2 * count:
        raise Terrain3DFreshnessError(f"asset {aid}: malformed K19 Paint region/record count")
    seen: set[tuple[int, int, str]] = set()
    total = 0
    for row in records:
        needed = {'region_x', 'region_z', 'kind', 'width', 'height', 'format', 'size_bytes', 'sha256', 'file'}
        if not isinstance(row, dict) or set(row) != needed:
            raise Terrain3DFreshnessError(f"asset {aid}: malformed K19 Paint record")
        x, z = row['region_x'], row['region_z']
        kind, digest, filename = row['kind'], row['sha256'], row['file']
        if (type(x) is not int or type(z) is not int or not -(2**24) <= x < 2**24 or not -(2**24) <= z < 2**24
            or kind not in {'control', 'color'} or not isinstance(digest, str) or not HASH.fullmatch(digest)
            or not isinstance(filename, str) or not PAINT_NAME.fullmatch(filename)):
            raise Terrain3DFreshnessError(f"asset {aid}: invalid K19 Paint record id/hash/path")
        xname = f'm{abs(x)}' if x < 0 else f'p{x}'
        zname = f'm{abs(z)}' if z < 0 else f'p{z}'
        if filename != f'paint_{kind}_{xname}_{zname}_{digest[:20]}.bin':
            raise Terrain3DFreshnessError(f"asset {aid}: K19 Paint record filename/hash mismatch")
        key = (x, z, kind)
        if key in seen:
            raise Terrain3DFreshnessError(f"asset {aid}: duplicate K19 Paint region/map")
        seen.add(key)
        w, h, fmt, size = row['width'], row['height'], row['format'], row['size_bytes']
        if (any(type(v) is not int for v in (w, h, fmt, size)) or not (1 <= w <= 4096 and 1 <= h <= 4096 and 0 <= fmt <= 64)
            or not (1 <= size <= 16 * 1024 * 1024)):
            raise Terrain3DFreshnessError(f"asset {aid}: invalid K19 Paint image dimensions/format/size")
        total += size
        if total > MAX_PAINT_BYTES:
            raise Terrain3DFreshnessError(f"asset {aid}: K19 Paint archive exceeds byte limit")
        binary = path.parent / filename
        if not binary.is_file() or binary.is_symlink() or binary.stat().st_size != size or _digest(binary) != digest:
            raise Terrain3DFreshnessError(f"asset {aid}: stale or modified K19 Paint control/color bytes: {filename}")
    for x, z, _ in seen:
        if (x, z, 'control') not in seen or (x, z, 'color') not in seen:
            raise Terrain3DFreshnessError(f"asset {aid}: incomplete K19 Paint region map pair")
    if len({(x, z) for x, z, _ in seen}) != count:
        raise Terrain3DFreshnessError(f"asset {aid}: K19 Paint distinct region count mismatch")
    palette_count = _verify_palette(manifest, path.parent, aid, total) if is_k20 else 0
    shader_proof = _verify_shader_snapshot(manifest['shader'], aid) if is_k22 else {}
    return {'paint_source_status': 'PASS_RAW_PAINT_AND_PALETTE_SOURCE_ONLY' if is_k20 else 'PASS_RAW_PAINT_ARCHIVE_ONLY',
            'paint_records': len(records), 'palette_texture_images': palette_count,
            'paint_manifest_sha256': manifest_sha, **shader_proof}


def validate_publications(doc: dict, source_path: Path, *, verify_derived: bool = True) -> list[dict]:
    """Check claimed OBJ/Navigation payload integrity and source linkage.

    Live in-memory terrain changes are independently checked by Godot before
    export (the Python bridge cannot inspect unsaved GDExtension memory).
    """
    output = []
    for number, asset in enumerate(doc.get('assets') or []):
        aid = asset.get('asset_id', '')
        pub = asset.get('terrain3d_publication')
        render_name = str(asset.get('source_mesh_path') or '').replace('\\', '/')
        nav_name = str(asset.get('navigation_mesh_path') or '').replace('\\', '/')
        generated = '/EDF6TerrainGenerated/' in ('/' + render_name) or '/EDF6TerrainGenerated/' in ('/' + nav_name)
        if pub is None:
            if generated:
                raise Terrain3DFreshnessError(f"asset {aid}: generated Terrain3D source lacks K14 publication; republish with K14")
            continue
        legacy_fields = {'schema', 'asset_id', 'render_sha256', 'nav_sha256', 'lod'}
        paint_fields = {'paint_manifest_path', 'paint_manifest_sha256'}
        if not isinstance(pub, dict) or pub.get('schema') not in {SCHEMA, K19_SCHEMA, K20_SCHEMA, K22_SCHEMA} or set(pub) != (legacy_fields | (paint_fields if pub.get('schema') in {K19_SCHEMA, K20_SCHEMA, K22_SCHEMA} else set())):
            raise Terrain3DFreshnessError(f"asset {aid}: malformed Terrain3D publication fields")
        if pub['asset_id'] != aid or not isinstance(aid, str) or not GENERATOR.fullmatch(aid):
            raise Terrain3DFreshnessError(f"asset {aid}: Terrain3D publication identity/schema mismatch")
        if type(pub['lod']) is not int or pub['lod'] != 4:
            raise Terrain3DFreshnessError(f"asset {aid}: unsupported Terrain3D publish LOD")
        if asset.get('asset_kind') != 'authored_terrain_mesh' or asset.get('collision_mode') != 'render_mesh':
            raise Terrain3DFreshnessError(f"asset {aid}: published Terrain3D must be authored terrain with render_mesh collision")
        if asset.get('uv_mode') != 'world_box' or asset.get('material_mode') == 'terrain_pbr_3uv_v1':
            raise Terrain3DFreshnessError(f"asset {aid}: published OBJ cannot silently use 3UV or non-world_box UV")
        if not doc.get('project', {}).get('fresh_navmesh', {}).get('enabled'):
            raise Terrain3DFreshnessError(f"asset {aid}: Terrain3D NAV requires enabled Fresh NavMesh")
        for kind, field, digest_field, prefix in (
            ('geometry', 'source_mesh_path', 'render_sha256', 'terrain_solid'),
            ('NAV', 'navigation_mesh_path', 'nav_sha256', 'navigation'),
        ):
            digest = pub[digest_field]
            text = asset.get(field)
            if not isinstance(digest, str) or not HASH.fullmatch(digest) or not isinstance(text, str) or not text.strip():
                raise Terrain3DFreshnessError(f"asset {aid}: invalid {kind} hash/path")
            file = _path(text, source_path)
            expected_name = f'{prefix}_{digest[:20]}.obj'
            if file.name != expected_name or file.parent.name != aid or file.parent.parent.name != 'EDF6TerrainGenerated':
                raise Terrain3DFreshnessError(f"asset {aid}: {kind} source is not an exact generated path for this publication")
            if not file.is_file() or file.is_symlink() or file.stat().st_size > MAX_FILE_BYTES:
                raise Terrain3DFreshnessError(f"asset {aid}: missing/unsafe published {kind} OBJ: {file}")
            if _digest(file) != digest:
                raise Terrain3DFreshnessError(f"asset {aid}: stale or modified Terrain3D {kind} OBJ; republish before build")
        _verify_k27_event_gate(asset, pub, aid, source_path)
        paint = _verify_paint_archive(pub, aid, source_path) if pub['schema'] in {K19_SCHEMA, K20_SCHEMA, K22_SCHEMA} else {'paint_source_status':'LEGACY_K14_PAINT_UNTRACKED'}
        if verify_derived and asset.get('experimental_fmep') and asset.get('fmep_paint_profile_json'):
            profile_path = _path(asset['fmep_paint_profile_json'], source_path)
            try:
                profile = json.loads(profile_path.read_text(encoding='utf-8'))
            except (OSError, ValueError) as exc:
                raise Terrain3DFreshnessError(f"asset {aid}: missing or invalid FMEP Paint profile") from exc
            binding = profile.get('terrain3d_source') if isinstance(profile, dict) else None
            if binding is not None:
                if (not isinstance(binding, dict) or set(binding) != {'asset_id', 'paint_manifest_sha256', 'array_sha256', 'compiler_revision'}
                        or binding['compiler_revision'] != K87_FMEP_ARRAY_REVISION
                        or binding['asset_id'] != aid or binding['paint_manifest_sha256'] != pub.get('paint_manifest_sha256')):
                    raise Terrain3DFreshnessError(f"asset {aid}: stale derived FMEP Paint; compile the current Terrain3D publication")
                # The automatic compiler's grid is calibrated in unscaled
                # Terrain3D local coordinates. Legacy explicit K43 profiles
                # can still supply an independently calibrated baked grid.
                for placement in doc.get('objects', []):
                    if (str(placement.get('asset_id', '')).casefold() == aid.casefold()
                            and any(abs(float(v) - 1.0) > 1e-6 for v in placement.get('scale', [1, 1, 1]))):
                        raise Terrain3DFreshnessError(f"asset {aid}: auto-derived FMEP requires unit placement scale")
                expected = binding['array_sha256']
                arrays = asset.get('fmep_projected_arrays') or {}
                if not isinstance(expected, dict) or set(expected) != {'color', 'color_lod', 'normal', 'normal_lod'}:
                    raise Terrain3DFreshnessError(f"asset {aid}: malformed FMEP array provenance")
                for role, digest in expected.items():
                    target = _path(arrays.get(role + '_array', ''), source_path)
                    if not isinstance(digest, str) or not HASH.fullmatch(digest) or not target.is_file() or _digest(target) != digest:
                        raise Terrain3DFreshnessError(f"asset {aid}: stale derived FMEP {role} array")
        output.append({'asset_id': aid, 'render_sha256': pub['render_sha256'], 'nav_sha256': pub['nav_sha256'],
                       'depends_on': ['geometry', 'collision', 'fresh_navmesh', 'scatter'], 'status': 'PASS_PUBLISHED_BYTES', **paint})
    return output
