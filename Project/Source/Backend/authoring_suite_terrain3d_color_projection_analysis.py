#!/usr/bin/env python3
"""K23 read-only Terrain3D RGBA8 Paint sampling and EDF6 12-slot WEIGHT candidate.

Only the control/color source semantics and the normalized four-corner weight
relationship are asserted. This is NOT a native EDF6 g_mass/3UV/FMB writer,
texture-ID resolver, color-managed pixel-equivalent renderer or 12-slot binary
serializer. EDF SDK authority: MDB-1.0 / EDF_SDK_START_HERE.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct

from authoring_suite_terrain3d_control_analysis import decode_word
from authoring_suite_terrain3d_freshness import (
    K22_PAINT_SCHEMA, K22_SCHEMA, Terrain3DFreshnessError, _verify_paint_archive,
)

NATIVE_RGBA8_FORMAT = 5  # Native Terrain3D 1.1.0 Image.FORMAT_RGBA8, Godot 4.6.3 oracle.
LOOKUP_ORDER = ((0, 1), (1, 1), (1, 0), (0, 0))
MAX_MANIFEST_BYTES = 1024 * 1024


class K23ColorProjectionError(ValueError):
    pass


def conditional_lightweight_color_stage(*, pre_color_albedo_rgb: tuple[float, float, float],
                                        pre_color_roughness: float,
                                        color_map_rgba: tuple[float, float, float, float],
                                        macro_variation_rgb: tuple[float, float, float]) -> dict:
    """Exact final color/roughness formulas in optional lightweight.gdshader.

    Caller must supply explicit already-height-blended/tinted sample values.
    This deliberately makes NO claim about the source of those inputs, sampler
    filtering, GPU color space, palette ID mapping, or built-in/native EDF6 PS.
    """
    rgb = (pre_color_albedo_rgb, macro_variation_rgb)
    if (any(not isinstance(v, (tuple, list)) or len(v) != 3 for v in rgb)
        or not isinstance(color_map_rgba, (tuple, list)) or len(color_map_rgba) != 4):
        raise K23ColorProjectionError('requires explicit RGB/RGBA input vectors')
    values = [*pre_color_albedo_rgb, *macro_variation_rgb, *color_map_rgba, pre_color_roughness]
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
        raise K23ColorProjectionError('requires explicit finite numeric shader inputs')
    rough = max(0.0, min(1.0, pre_color_roughness + 2.0*(color_map_rgba[3]-0.5)))
    return {
        'schema': 'EDF6_TERRAIN3D_K23_OPTIONAL_LIGHTWEIGHT_FINAL_COLOR_STAGE_V1',
        'status': 'CONDITIONAL_MATH_ONLY__NOT_GPU_PARITY',
        'albedo_rgb': [pre_color_albedo_rgb[i]*color_map_rgba[i]*macro_variation_rgb[i] for i in range(3)],
        'roughness': rough, 'specular': 1.0 - rough,
        'requires_preblended_tinted_albedo_and_roughness': True,
        'shader_family': 'OPTIONAL_TERRAIN3D_1_1_LIGHTWEIGHT_NOT_BUILTIN_OR_EDF6',
    }


def _full_rgba8_mipmap_size(width: int, height: int) -> tuple[int, int]:
    base = width * height * 4
    total = base
    count = 0
    while width > 1 or height > 1:
        width = max(1, width // 2)
        height = max(1, height // 2)
        total += width * height * 4
        count += 1
    return total, count


def _load_verified_k22_archive(manifest_path: Path) -> tuple[Path, dict, str]:
    path = Path(manifest_path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_MANIFEST_BYTES:
        raise K23ColorProjectionError('K22 Paint manifest missing, symlinked or oversized')
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (UnicodeError, ValueError) as exc:
        raise K23ColorProjectionError('K22 Paint manifest unreadable') from exc
    if not isinstance(doc, dict) or doc.get('schema') != K22_PAINT_SCHEMA or not isinstance(doc.get('asset_id'), str):
        raise K23ColorProjectionError('Requires exact K22 shader+palette+Paint source manifest')
    identity = doc['asset_id']
    try:
        _verify_paint_archive({'schema': K22_SCHEMA,
                               'paint_manifest_path': str(path.resolve(strict=True)),
                               'paint_manifest_sha256': hashlib.sha256(path.read_bytes()).hexdigest()},
                              identity, path)
    except (OSError, Terrain3DFreshnessError) as exc:
        raise K23ColorProjectionError('K22 source archive verification failed') from exc
    return path, doc, hashlib.sha256(path.read_bytes()).hexdigest()


def _region_row(doc: dict, *, kind: str, region_x: int, region_z: int) -> dict:
    matches = [r for r in doc['records'] if r['kind'] == kind
               and r['region_x'] == region_x and r['region_z'] == region_z]
    if len(matches) != 1:
        raise K23ColorProjectionError('requested region map not present exactly once')
    return matches[0]


def sample_verified_k22_rgba8(manifest_path: Path, *, region_x: int, region_z: int,
                              pixel_x: int, pixel_y: int) -> dict:
    """Verify K22 archive hashes FIRST, then sample base-level RGBA8 raw bytes.

    All mipmaps remain preserved in the source archive. This does not model
    GPU color-space conversion, filtering, or shader textureLod sampling.
    """
    path, doc, source_sha = _load_verified_k22_archive(manifest_path)
    if any(type(v) is not int for v in (region_x, region_z, pixel_x, pixel_y)):
        raise K23ColorProjectionError('region and pixel coordinates must be integers')
    row = _region_row(doc, kind='color', region_x=region_x, region_z=region_z)
    w, h = row['width'], row['height']
    if row['format'] != NATIVE_RGBA8_FORMAT:
        raise K23ColorProjectionError('unsupported native color format; requires RGBA8=5')
    if not (0 <= pixel_x < w and 0 <= pixel_y < h):
        raise K23ColorProjectionError('pixel coordinate out of region bounds')
    raw = (path.parent / row['file']).read_bytes()
    full, mip_count = _full_rgba8_mipmap_size(w, h)
    if len(raw) not in {w*h*4, full}:
        raise K23ColorProjectionError('RGBA8 image has unexpected/partial mipmap byte layout')
    offset = (pixel_y*w + pixel_x)*4
    rgba = list(raw[offset:offset+4])
    return {
        'schema': 'EDF6_TERRAIN3D_K23_COLOR_SOURCE_SAMPLE_V1',
        'status': 'VERIFIED_SOURCE_TEXEL__NOT_SHADER_PIXEL',
        'source_manifest_sha256': source_sha,
        'location': [region_x, region_z], 'pixel': [pixel_x, pixel_y],
        'dimensions': [w, h], 'format': 'GODOT_IMAGE_RGBA8',
        'mip_count': mip_count if len(raw) == full and full != w*h*4 else 0,
        'raw_bytes': len(raw), 'base_mip_offset': offset,
        'rgba8': rgba, 'rgba_unorm8': [x / 255. for x in rgba],
        'conditional_lightweight_roughness_delta': 2. * (rgba[3] / 255. - 0.5),
        'conditional_assumptions': 'Unfiltered direct normalized alpha; no GPU filtering, linearization or textureLod parity',
        'edf6_color_mapping': 'UNRESOLVED',
    }


def project_verified_k22_cell(manifest_path: Path, *, region_x: int, region_z: int,
                              cell_x: int, cell_y: int) -> dict:
    """Extract exact four native manual control words from a single region.

    Boundaries spanning different regions and outside-region AUTO fallback
    require native scene placement and are deliberately refused.
    """
    path, doc, digest = _load_verified_k22_archive(manifest_path)
    if any(type(v) is not int for v in (region_x, region_z, cell_x, cell_y)):
        raise K23ColorProjectionError('region/cell coordinates must be integers')
    row = _region_row(doc, kind='control', region_x=region_x, region_z=region_z)
    if row['format'] != 8:
        raise K23ColorProjectionError('requires native FORMAT_RF control u32 bit pattern')
    width, height = row['width'], row['height']
    if not (0 <= cell_x < width-1 and 0 <= cell_y < height-1):
        raise K23ColorProjectionError('cell crosses region boundary; native region mapping unresolved')
    data = (path.parent / row['file']).read_bytes()
    if len(data) != width * height * 4:
        raise K23ColorProjectionError('control byte layout is not native RF, or has unqualified mips')
    words = []
    for dx, dy in LOOKUP_ORDER:
        byte_offset = ((cell_y+dy)*width + cell_x+dx)*4
        words.append(struct.unpack_from('<I', data, byte_offset)[0])
    palette_ids = {r['id'] for r in doc['palette'] if not r['empty']}
    result = project_four_corners_to_12slot_weight_candidate(words, palette_ids)
    result.update({'source_manifest_sha256': digest,
                   'region': [region_x, region_z], 'cell_origin': [cell_x, cell_y],
                   'proof': 'ALL_K22_PAINT_PALETTE_SHADER_BYTES_VERIFIED'})
    return result


def project_four_corners_to_12slot_weight_candidate(words: list[int] | tuple[int, ...],
                                                     palette_ids: set[int]) -> dict:
    """Lossless-to-u8, LOCAL SLOT-LABEL candidate for *manual* control only.

    Control samples contain at most eight distinct textures across four
    corners. The EDF6 12-slot target is inferred from separate EDF6 shader
    research, but placement, material-ID correspondence, packed layout and
    actual color/height shader parity are NOT known; no bytes are written.
    """
    if not isinstance(words, (list, tuple)) or len(words) != 4:
        raise K23ColorProjectionError('requires exactly four control u32 words')
    if not isinstance(palette_ids, set) or not palette_ids or any(
        type(i) is not int or not 0 <= i < 32 for i in palette_ids
    ):
        raise K23ColorProjectionError('requires exact valid native palette ID set')
    samples = []
    used: set[int] = set()
    for idx, word in enumerate(words):
        try:
            c = decode_word(word)
        except ValueError as exc:
            raise K23ColorProjectionError('invalid Terrain3D control word') from exc
        if c['auto'] or c['hole']:
            raise K23ColorProjectionError('AUTO/hole needs shader/geometry processing; not a manual 12-slot candidate')
        if c['reserved4'] or c['uv_rotation4'] or c['uv_scale3']:
            raise K23ColorProjectionError('per-pixel UV transforms/reserved bits have no validated target mapping')
        weights = {c['base_id']: 255 - c['blend8']}
        weights[c['overlay_id']] = weights.get(c['overlay_id'], 0) + c['blend8']
        weights = {k: v for k, v in sorted(weights.items()) if v > 0}
        if any(key not in palette_ids for key in weights):
            raise K23ColorProjectionError('visible source texture ID is missing from verified native palette')
        if sum(weights.values()) != 255:
            raise K23ColorProjectionError('u8 manual source weights did not sum to 255')
        used.update(weights)
        samples.append({'source_xy_offset': list(LOOKUP_ORDER[idx]),
                        'source_native_id_weights_u8': weights, 'nav_flag': c['nav']})
    slots = sorted(used)
    if len(slots) > 12:
        raise K23ColorProjectionError('exceeds EDF6 source-research 12-slot budget')
    return {
        'schema': 'EDF6_TERRAIN3D_K23_12SLOT_WEIGHT_CANDIDATE_V1',
        'status': 'MATHEMATICAL_WEIGHT_CANDIDATE_ONLY',
        'source_lookup_order': [list(c) for c in LOOKUP_ORDER],
        'slot_source_native_ids': slots,
        'corners': samples,
        'per_corner_normalization_u8': 255,
        'source_to_edf6_material_id_mapping': 'UNRESOLVED',
        'source_to_edf6_coordinate_and_pack_order': 'UNRESOLVED',
        'source_to_edf6_color_and_height_blend': 'UNRESOLVED',
        'source_to_edf6_g_mass_or_3uv_writer': 'NOT_IMPLEMENTED',
    }


def main() -> int:
    parser = argparse.ArgumentParser(description='K23 read-only K22 Terrain3D color texel and 12-slot weight feasibility')
    parser.add_argument('operation', choices=['sample-color', 'project-cell'])
    parser.add_argument('paint_manifest', type=Path)
    parser.add_argument('--region-x', type=int, default=0)
    parser.add_argument('--region-z', type=int, default=0)
    parser.add_argument('--x', type=int, required=True)
    parser.add_argument('--y', type=int, required=True)
    args = parser.parse_args()
    try:
        if args.operation == 'sample-color':
            result = sample_verified_k22_rgba8(args.paint_manifest, region_x=args.region_x,
                                                region_z=args.region_z, pixel_x=args.x, pixel_y=args.y)
        else:
            result = project_verified_k22_cell(args.paint_manifest, region_x=args.region_x,
                                                region_z=args.region_z, cell_x=args.x, cell_y=args.y)
    except (OSError, K23ColorProjectionError) as exc:
        parser.exit(2, f'BLOCKED: {exc}\n')
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
