#!/usr/bin/env python3
"""K25 source-only exact byte-domain RGBA8 -> BC1 DDS slice discriminator.

This does NOT establish material identity, projection UV, shader parity,
normal/roughness/height mapping, or native EDF6 game validity. It can only
prove or refute EXACT equality of software-decoded BC1 top-mip texels to
verified K22 Terrain3D source palette RGBA8 texels for a bounded image.
Authority: EDF SDK MDB-1.0 / EDF_SDK_START_HERE.md.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys

from authoring_suite_terrain3d_color_projection_analysis import (
    K23ColorProjectionError, _full_rgba8_mipmap_size, _load_verified_k22_archive,
)

SRC = Path(__file__).resolve().parent
FM = SRC / 'edf6_map_tools/Backend/Backends/fmep_v0'
FIELD_ARRAY = FM / 'field_texture_array.py'
FIELD_SHA = 'a72b4112254025cc11f3a81b2a396cee0cefbd08548a2a32dd1a5a95ac5f76f7'
FIELD_PAINT = FM / 'field_paint.py'
PAINT_SHA = 'b23ea6f26034605aff332751e57d425299da0a60abab9abb71cab7b27767538e'
MAX_TARGET_BYTES = 64 * 1024 * 1024
MAX_TARGET_MATERIAL_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 2048 * 2048
MAX_SELECTED = 8
BC1_SRGB_DXGI = 71
RGBA8_FMT = 5


class K25PaletteCrosswalkError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verified_file(path: Path, *, limit: int) -> bytes:
    p = Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size > limit:
        raise K25PaletteCrosswalkError(f'missing, symlinked or oversized input: {p.name}')
    return p.read_bytes()


def _frozen_array_parser():
    if _sha(_verified_file(FIELD_ARRAY, limit=1024*1024)) != FIELD_SHA:
        raise K25PaletteCrosswalkError('frozen FMEP DDS parser SHA changed')
    spec = importlib.util.spec_from_file_location('edf6_k25_pinned_field_texture_array', FIELD_ARRAY)
    if spec is None or spec.loader is None:
        raise K25PaletteCrosswalkError('cannot import pinned FMEP DDS parser')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _bounded_dds_preflight(data: bytes) -> None:
    """Avoid iteration over attacker-chosen 32-bit mip/array counts in FMEP parser."""
    if len(data) < 148 or data[:4] != b'DDS ':
        raise K25PaletteCrosswalkError('FieldRender DDS header missing')
    h, w = struct.unpack_from('<II', data, 12)
    mips = struct.unpack_from('<I', data, 28)[0]
    array_size = struct.unpack_from('<I', data, 140)[0]
    if (not 1 <= w <= 2048 or not 1 <= h <= 2048 or w*h > MAX_PIXELS
        or not 1 <= mips <= 16 or not 1 <= array_size <= 64):
        raise K25PaletteCrosswalkError('FieldRender DDS dimensions, mip count or array size unbounded')


def _bc1_expand565(c: int) -> tuple[int, int, int]:
    r = (c >> 11) & 31
    g = (c >> 5) & 63
    b = c & 31
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))


def decode_bc1_block_rgba8(block: bytes) -> tuple[tuple[int, int, int, int], ...]:
    """Deterministic software BC1 interpolation. NOT proof of GPU rounding."""
    if len(block) != 8:
        raise K25PaletteCrosswalkError('BC1 block must contain exactly 8 bytes')
    c0, c1, codes = struct.unpack('<HHI', block)
    a = _bc1_expand565(c0)
    b = _bc1_expand565(c1)
    if c0 > c1:
        palette = (
            (*a, 255), (*b, 255),
            (*(int((2*a[i] + b[i]) // 3) for i in range(3)), 255),
            (*(int((a[i] + 2*b[i]) // 3) for i in range(3)), 255),
        )
    else:
        palette = (
            (*a, 255), (*b, 255),
            (*(int((a[i] + b[i]) // 2) for i in range(3)), 255),
            (0, 0, 0, 0),
        )
    return tuple(palette[(codes >> (2*i)) & 3] for i in range(16))


def _first_base_mip_mismatch(image: bytes, width: int, height: int,
                             slice_mip_chain: bytes) -> dict | None:
    """Stop at first mismatch; no false positive based on sampled ROIs."""
    blocks_x, blocks_y = (width+3)//4, (height+3)//4
    size = blocks_x * blocks_y * 8
    if len(slice_mip_chain) < size or len(image) < width*height*4:
        raise K25PaletteCrosswalkError('incomplete base-mip bytes for exact comparison')
    for by in range(blocks_y):
        for bx in range(blocks_x):
            off = (by*blocks_x + bx)*8
            pixels = decode_bc1_block_rgba8(slice_mip_chain[off:off+8])
            for j in range(4):
                y = by*4 + j
                if y >= height:
                    break
                for i in range(4):
                    x = bx*4 + i
                    if x >= width:
                        break
                    rgba = list(image[(y*width+x)*4:(y*width+x+1)*4])
                    decoded = list(pixels[j*4+i])
                    if rgba != decoded:
                        return {'pixel': [x, y], 'source_rgba8': rgba, 'decoded_rgba8': decoded}
    return None


def _inspect_material_data_section(data: bytes, *, slice_count: int) -> list[dict]:
    """Pinned FMEP MaterialData (0x50) source ABI: one planar color slice.

    This is an *albedo-only candidate*, not verified material equivalence.
    Reject invalid section shape; list unsupported paint modes explicitly.
    """
    if _sha(_verified_file(FIELD_PAINT, limit=1024*1024)) != PAINT_SHA:
        raise K25PaletteCrosswalkError('frozen FMEP MaterialData parser SHA changed')
    if len(data) < 16:
        raise K25PaletteCrosswalkError('FMEP material section too small')
    mc, mo, oc, oo = struct.unpack_from('<4I', data)
    if (not 1 <= mc <= 4096 or not 1 <= oc <= 8192 or mo != 16
        or oo != 16+mc*0x50 or oo+oc*0x20 != len(data)):
        raise K25PaletteCrosswalkError('FMEP material/orientation source section layout mismatch')
    result = []
    for idx in range(mc):
        base = mo + idx*0x50
        mode = struct.unpack_from('<I', data, base+0x18)[0]
        color_slices = struct.unpack_from('<3I', data, base+0x1c)
        valid = mode == 0 and 0 <= color_slices[0] < slice_count
        result.append({'material_index': idx, 'paint_mode': mode,
                       'color_slices_raw': list(color_slices),
                       'single_planar_color_slice': color_slices[0] if valid else None,
                       'binding_candidate_scope': 'ALBEDO_ONLY' if valid else 'UNSUPPORTED_OR_OUT_OF_BOUNDS'})
    return result


def inspect_verified_palette_against_field_color_array(
    paint_manifest: Path, dds_path: Path, *, palette_ids: list[int],
    material_section: Path | None = None,
) -> dict:
    """Verified Terrain3D archive vs source-owned BC1 data, never an ID guess."""
    manifest_path, doc, manifest_sha = _load_verified_k22_archive(paint_manifest)
    if (not isinstance(palette_ids, list) or not 1 <= len(palette_ids) <= MAX_SELECTED
        or any(type(x) is not int or not 0 <= x < 32 for x in palette_ids)
        or len(set(palette_ids)) != len(palette_ids)):
        raise K25PaletteCrosswalkError('select 1..8 unique Terrain3D palette IDs')
    fta = _frozen_array_parser()
    raw = _verified_file(dds_path, limit=MAX_TARGET_BYTES)
    _bounded_dds_preflight(raw)
    try:
        info, slices = fta.split_field_array_slices(raw)
    except ValueError as exc:
        raise K25PaletteCrosswalkError('FieldRender DDS array is invalid or unsupported') from exc
    if (info.dxgi != BC1_SRGB_DXGI or info.resource_dimension != 3
        or info.flags != fta.DDS_FLAGS_FIELDRENDER or info.caps != fta.DDS_CAPS_FIELDRENDER
        or info.depth != 1 or info.array_size < 1 or info.array_size > 64
        or info.width*info.height > MAX_PIXELS):
        raise K25PaletteCrosswalkError('target is not bounded FieldRender BC1 sRGB color array')
    materials = (_inspect_material_data_section(_verified_file(material_section, limit=MAX_TARGET_MATERIAL_BYTES),
                                                slice_count=len(slices)) if material_section is not None else None)
    palette = {row['id']: row for row in doc['palette'] if not row['empty']}
    reports = []
    for sid in palette_ids:
        row = palette.get(sid)
        if row is None:
            raise K25PaletteCrosswalkError(f'palette ID {sid} absent from verified K22 archive')
        channel = row['channels']['albedo']
        if channel is None:
            reports.append({'terrain3d_palette_id': sid, 'status': 'UNRESOLVED_NO_SOURCE_ALBEDO_BYTES',
                            'matching_slices': [], 'material_candidates': []})
            continue
        if channel['format'] != RGBA8_FMT:
            reports.append({'terrain3d_palette_id': sid, 'status': 'UNRESOLVED_UNSUPPORTED_SOURCE_FORMAT',
                            'source_format': channel['format'], 'matching_slices': [], 'material_candidates': []})
            continue
        w, h = channel['width'], channel['height']
        if (w, h) != (info.width, info.height) or w*h > MAX_PIXELS:
            reports.append({'terrain3d_palette_id': sid, 'status': 'UNRESOLVED_IMAGE_DIMENSIONS',
                            'source_dimensions': [w, h], 'target_dimensions': [info.width, info.height],
                            'matching_slices': [], 'material_candidates': []})
            continue
        source = _verified_file(manifest_path.parent/channel['file'], limit=16*1024*1024)
        full, _ = _full_rgba8_mipmap_size(w, h)
        if len(source) not in {w*h*4, full}:
            raise K25PaletteCrosswalkError('verified Terrain3D RGBA8 source has unqualified mipmap layout')
        matches, first_diffs = [], []
        for ix, blob in enumerate(slices):
            mismatch = _first_base_mip_mismatch(source, w, h, blob)
            if mismatch is None:
                matches.append(ix)
            elif len(first_diffs) < 3:
                first_diffs.append({'slice': ix, **mismatch})
        material_candidates = []
        if materials is not None:
            material_candidates = [m['material_index'] for m in materials
                                   if m['single_planar_color_slice'] in matches]
        if not matches:
            status = 'UNRESOLVED_NO_EXACT_DECODED_BASE_MIP_MATCH'
        elif len(matches) > 1:
            status = 'AMBIGUOUS_MULTIPLE_EXACT_PIXEL_SLICES'
        else:
            status = 'UNIQUE_EXACT_SOFTWARE_PIXEL_SLICE__MATERIAL_ID_UNVERIFIED'
        reports.append({'terrain3d_palette_id': sid, 'source_palette_name': row['name'],
                        'status': status, 'matching_slices': matches,
                        'material_candidates': material_candidates,
                        'first_differences': first_diffs,
                        'source_format': 'GODOT_RGBA8', 'source_rgba8_sha256': channel['sha256'],
                        'source_tint_rgba': row['params']['albedo_color'],
                        'source_roughness': row['params']['roughness'],
                        'albedo_bytes_equal_after_software_bc1_decode': len(matches) > 0,
                        'full_material_appearance_equivalence_proven': False})
    return {
        'schema': 'EDF6_SDK_K25_TERRAIN3D_FMEP_DDS_PALETTE_CROSSWALK_V1',
        'status': 'OFFLINE_ALBEDO_SOURCE_DISCRIMINATOR_ONLY__NOT_MATERIAL_MAPPING',
        'paint_manifest_sha256': manifest_sha,
        'dds_sha256': _sha(raw),
        'dds_shape': {'width': info.width, 'height': info.height, 'mips': info.mips,
                      'array_size': info.array_size, 'dxgi': info.dxgi},
        'pinned_fmep_field_texture_array_sha256': FIELD_SHA,
        'pinned_fmep_field_paint_sha256': PAINT_SHA if materials is not None else None,
        'material_section_sha256': (_sha(_verified_file(material_section, limit=MAX_TARGET_MATERIAL_BYTES))
                                    if material_section is not None else None),
        'material_records': materials,
        'palette_records': reports,
        'limitations': ['SOFTWARE_BC1_ONLY_GPU_ROUNDING_UNTESTED', 'BASE_MIP_ONLY',
                        'NO_PROOF_OF_COLOR_SPACE_SHADER_TINT_UV_OR_NORMAL',
                        'NO_PROOF_OF_NATIVE_EDF6_TEXTURE_MATERIAL_IDENTITY',
                        'NO_FMEP_3UV_WRITER_OR_RUNTIME_PARITY'],
    }


def main() -> int:
    p = argparse.ArgumentParser(description='K25 read-only BC1 DDS top-mip exact palette discriminator')
    p.add_argument('k22_paint_manifest', type=Path)
    p.add_argument('field_color_dds', type=Path)
    p.add_argument('--palette-id', action='append', required=True, type=int)
    p.add_argument('--material-section', type=Path)
    a = p.parse_args()
    try:
        result = inspect_verified_palette_against_field_color_array(
            a.k22_paint_manifest, a.field_color_dds, palette_ids=a.palette_id,
            material_section=a.material_section)
    except (OSError, K23ColorProjectionError, K25PaletteCrosswalkError) as exc:
        p.exit(2, f'BLOCKED: {exc}\n')
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
