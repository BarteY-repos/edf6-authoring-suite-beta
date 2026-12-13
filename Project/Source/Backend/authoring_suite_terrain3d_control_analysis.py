#!/usr/bin/env python3
"""K21 read-only native Terrain3D 1.1.0 control-source decoder.

All bit positions were tested against live Terrain3DUtil GDExtension methods,
and independently corroborated in the pinned vendor lightweight.gdshader.
This is NOT an EDF6 3UV/FMB writer or a pixel-identical renderer.
EDF SDK authority: /EDF6_AUTHORING_SUITE/EDF_SDK_START_HERE.md -> MDB-1.0.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct

try:
    from authoring_suite_terrain3d_freshness import (
        K20_SCHEMA, K20_PAINT_SCHEMA, K22_SCHEMA, K22_PAINT_SCHEMA,
        Terrain3DFreshnessError, _verify_paint_archive,
    )
except ImportError as exc:
    raise ImportError('K21 requires the exact SDK K20 provenance backend') from exc

CONTROL_RF_FORMAT = 8  # Actual Terrain3D 1.1.0 Image.FORMAT_RF, IEEE754 payload bits.
FIELDS = {'base_id': (27, 31), 'overlay_id': (22, 31), 'blend8': (14, 255),
          'uv_rotation4': (10, 15), 'uv_scale3': (7, 7),
          'reserved4': (3, 15)}
FLAGS = {'hole': 4, 'nav': 2, 'auto': 1}
MAX_REGION_PIXELS = 4096 * 4096
STAT_KEYS = ('pixels', 'hole', 'nav', 'auto', 'reserved_nonzero',
             'uv_rotation_nonzero', 'uv_scale_nonzero', 'manual_visible',
             'base_weight_nonzero', 'overlay_weight_nonzero')


class ControlDecodeError(ValueError):
    pass


def decode_word(word: int) -> dict:
    if type(word) is not int or not (0 <= word < 2**32):
        raise ControlDecodeError('Terrain3D control bit pattern must be unsigned u32')
    fields = {key: (word >> shift) & mask for key, (shift, mask) in FIELDS.items()}
    fields.update({key: bool(word & flag) for key, flag in FLAGS.items()})
    fields['blend01'] = fields['blend8'] / 255.0
    return fields


def encode_word(*, base_id: int, overlay_id: int, blend8: int,
                uv_rotation4: int = 0, uv_scale3: int = 0, reserved4: int = 0,
                hole: bool = False, nav: bool = False, auto: bool = False) -> int:
    fields = locals()
    for key, (_, max_value) in FIELDS.items():
        value = fields[key]
        if type(value) is not int or not (0 <= value <= max_value):
            raise ControlDecodeError(f'Cannot encode out-of-range Terrain3D {key}')
    if any(type(fields[k]) is not bool for k in FLAGS):
        raise ControlDecodeError('Terrain3D control flags must be bool')
    value = sum(fields[key] << shift for key, (shift, _) in FIELDS.items())
    return value | sum(mask for key, mask in FLAGS.items() if fields[key])


def analyze_verified_k20_archive(manifest_path: Path) -> dict:
    """Verify all archive bytes first, then examine control source, no mutation.

    AUTO samples are deliberately unresolved because the shader overrides IDs
    with scene material auto_base_texture/auto_overlay_texture at runtime.
    Hole samples do not count as visible palette usage. Unknown/reserved and
    rotation/scale values are reported, never silently converted.
    """
    if manifest_path.is_symlink():
        raise ControlDecodeError('K21 refuses symlinked Paint manifest')
    path = manifest_path.resolve(strict=True)
    if path.stat().st_size > 1024 * 1024:
        raise ControlDecodeError('Unsafe or oversized K20 manifest')
    try:
        doc = json.loads(path.read_text(encoding='utf8'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ControlDecodeError('Unreadable K20 manifest') from exc
    if not isinstance(doc, dict) or doc.get('schema') not in {K20_PAINT_SCHEMA, K22_PAINT_SCHEMA} or not isinstance(doc.get('asset_id'), str):
        raise ControlDecodeError('Requires a genuine K20/K22 Paint+palette source manifest')
    aid = doc['asset_id']
    if path.parent.name != aid or path.parent.parent.name != 'EDF6TerrainGenerated':
        raise ControlDecodeError('K20 archive identity/path mismatch')
    file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    is_k22 = doc['schema'] == K22_PAINT_SCHEMA
    proof = _verify_paint_archive({'schema': K22_SCHEMA if is_k22 else K20_SCHEMA, 'paint_manifest_sha256': file_hash,
                                   'paint_manifest_path': str(path)}, aid, path)

    palette_ids = {row['id'] for row in doc['palette'] if not row['empty']}
    region_reports: list[dict] = []
    used_material_ids: set[int] = set()
    missing_ids: set[int] = set()
    total_stats: Counter = Counter()
    pair_usage: Counter = Counter()
    for item in doc['records']:
        if item['kind'] != 'control':
            continue
        width, height, format_id = item['width'], item['height'], item['format']
        if format_id != CONTROL_RF_FORMAT:
            raise ControlDecodeError(f'Expected native control Image.FORMAT_RF=8; got {format_id}')
        if width * height > MAX_REGION_PIXELS:
            raise ControlDecodeError('K21 region dimension limit exceeded')
        data = (path.parent / item['file']).read_bytes()
        if len(data) != width * height * 4:
            raise ControlDecodeError('K21 cannot losslessly decode control image with extra mip/plane bytes')
        stats = Counter()
        local_pairs: Counter = Counter()
        ids = set()
        for (word,) in struct.iter_unpack('<I', data):
            base = (word >> 27) & 31
            over = (word >> 22) & 31
            blend = (word >> 14) & 255
            flags = word & 7
            stats['pixels'] += 1
            if flags & 4:
                stats['hole'] += 1
            if flags & 2:
                stats['nav'] += 1
            if flags & 1:
                stats['auto'] += 1
            if (word >> 3) & 15:
                stats['reserved_nonzero'] += 1
            if (word >> 10) & 15:
                stats['uv_rotation_nonzero'] += 1
            if (word >> 7) & 7:
                stats['uv_scale_nonzero'] += 1
            if flags & 5:  # painted hole or autoshader: palette ownership unknown/invisible
                continue
            stats['manual_visible'] += 1
            if blend < 255:
                ids.add(base)
                stats['base_weight_nonzero'] += 1
            if blend > 0:
                ids.add(over)
                stats['overlay_weight_nonzero'] += 1
            local_pairs[(base, over)] += 1
        total_stats.update(stats)
        pair_usage.update(local_pairs)
        used_material_ids.update(ids)
        missing_ids.update(ids - palette_ids)
        region_reports.append({'location': [item['region_x'], item['region_z']],
                               'shape': [width, height], 'stats': {k: stats[k] for k in STAT_KEYS},
                               'manual_palette_ids': sorted(ids)})

    warnings = []
    if total_stats['auto']:
        warnings.append('AUTO_SHADER_IDS_REQUIRE_SCENE_MATERIAL_UNIFORMS')
        if is_k22:
            warnings.append('NATIVE_SHADER_STATE_CAPTURED_BUT_EFFECTIVE_DEFAULTS_AND_EDF6_MAPPING_UNRESOLVED')
    if total_stats['reserved_nonzero']:
        warnings.append('UNKNOWN_RESERVED_CONTROL_BITS_PRESERVED_NOT_MAPPED')
    if total_stats['uv_rotation_nonzero'] or total_stats['uv_scale_nonzero']:
        warnings.append('PER_PIXEL_UV_CONTROLS_NOT_MAPPED_TO_EDF6_3UV')
    if missing_ids:
        warnings.append('VISIBLE_PALETTE_IDS_MISSING_FROM_TEXTURE_LIST')
    if total_stats['hole']:
        warnings.append('TERRAIN3D_HOLES_ARE_NOT_MAPPED_TO_NATIVE_EDF6_MATERIAL')
    common_pairs = [{'base': a, 'overlay': b, 'pixels': count}
                    for (a, b), count in sorted(pair_usage.items(), key=lambda x: (-x[1], x[0]))[:64]]
    return {'schema': 'EDF6_TERRAIN3D_CONTROL_ANALYSIS_K21_V1',
            'status': 'SOURCE_BITS_DECODED__NO_EDF6_MATERIAL_MAPPING',
            'asset_id': aid, 'source_sha256': file_hash,
            'paint_proof': proof, 'shader_state': doc['shader'] if is_k22 else None,
            'control_format': 'RF_IEEE754_U32_LE',
            'native_codec': 'Terrain3DUtil 1.1.0, Godot 4.6.3 GDExtension (oracle tested)',
            'palette_ids': sorted(palette_ids), 'manual_visible_ids': sorted(used_material_ids),
            'missing_manual_palette_ids': sorted(missing_ids),
            'stats': {k: total_stats[k] for k in STAT_KEYS}, 'regions': region_reports,
            'common_pairs_top64': common_pairs, 'warnings': warnings,
            'representable_as_edf6_3uv': False,
            'reason': 'No verified native EDF6 control-to-3UV/FMB translation, dynamic auto shader or visual parity'}


def main() -> int:
    parser = argparse.ArgumentParser(description='Read-only K21/K22 Terrain3D control map analysis; no EDF6 material write')
    parser.add_argument('k20_paint_manifest', type=Path)
    args = parser.parse_args()
    try:
        report = analyze_verified_k20_archive(args.k20_paint_manifest)
    except (OSError, Terrain3DFreshnessError, ControlDecodeError) as exc:
        parser.exit(2, f'BLOCKED: {exc}\n')
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
