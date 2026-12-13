#!/usr/bin/env python3
"""Compile verified Terrain3D K22 palette RGBA8 layers -> EDF6 FieldRender DX10 Texture2DArrays.

Produces the exact four DX10 Texture2DArray files required by fmep_v0 / family_builder:
  - <prefix>_color.dds       (2048x2048, 12 mips, DXGI_BC1_UNORM = 71)
  - <prefix>_color.lod.dds   (512x512,   10 mips, DXGI_BC1_UNORM = 71)
  - <prefix>_normal.dds      (2048x2048, 12 mips, DXGI_BC3_UNORM = 77, R*A layout)
  - <prefix>_normal.lod.dds  (128x128,    8 mips, DXGI_BC3_UNORM = 77, R*A layout)

Normal map packing follows EDF6's exact FieldRender pixel shader unpack rule
(edf6_field_render_contract::decode_field_normal_sample):
  nx = 2.0 * (R * A - 0.5)
  ny = -2.0 * (G - 0.5)
Input OpenGL/Godot tangent-space normals store (nx -> R, +ny -> G), so we pack:
  R = 255 (1.0), G = 255 - g_gl (-ny), B = 255, A = r_gl (nx)
giving full 8-bit BC3 Alpha precision to nx and 6-bit G precision to -ny.
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path
from typing import Sequence

import numpy as np

BACKEND = Path(__file__).resolve().parent
MAP_TOOLS = BACKEND / 'edf6_map_tools'
FMEP_DIR = MAP_TOOLS / 'Backend' / 'Backends' / 'fmep_v0'
for p in (str(BACKEND), str(MAP_TOOLS), str(FMEP_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from authoring_suite_terrain3d_color_projection_analysis import (
    _full_rgba8_mipmap_size,
    _load_verified_k22_archive,
)
import family_builder as fmep_family
import field_texture_array as fta
import source_texture_v1_recovered as stex

DXGI_BC1_UNORM = fta.DXGI_BC1_UNORM_SRGB  # historical pinned constant, value 71
DXGI_BC1_UNORM_SRGB = DXGI_BC1_UNORM  # compatibility alias for legacy callers
DXGI_BC3_UNORM = fta.DXGI_BC3_UNORM            # 77

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resize_or_tile_rgba(img: np.ndarray, target_size: int, mode: str) -> np.ndarray:
    """Resize/tile square power-of-2 RGBA8 array (H, W, 4) -> (target_size, target_size, 4)."""
    h, w, c = img.shape
    if c != 4:
        raise ValueError(f'Expected RGBA image, got shape {img.shape}')
    if h == target_size and w == target_size:
        return img.astype(np.uint8, copy=False)
    if mode == 'repeat' and target_size >= w and target_size >= h and (target_size % w == 0) and (target_size % h == 0):
        return np.tile(img, (target_size // h, target_size // w, 1)).astype(np.uint8)
    # Bilinear resample via pure NumPy for arbitrary power-of-2 sizes.
    ys = (np.arange(target_size, dtype=np.float32) + 0.5) * (h / float(target_size)) - 0.5
    xs = (np.arange(target_size, dtype=np.float32) + 0.5) * (w / float(target_size)) - 0.5
    ys = np.clip(ys, 0.0, h - 1.0)
    xs = np.clip(xs, 0.0, w - 1.0)
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(y0 + 1, h - 1)
    x1 = np.minimum(x0 + 1, w - 1)
    wy = (ys - y0)[:, None, None]
    wx = (xs - x0)[None, :, None]
    out = (
        img[y0[:, None], x0[None, :]] * (1.0 - wy) * (1.0 - wx)
        + img[y0[:, None], x1[None, :]] * (1.0 - wy) * wx
        + img[y1[:, None], x0[None, :]] * wy * (1.0 - wx)
        + img[y1[:, None], x1[None, :]] * wy * wx
    )
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def _downsample_mip(level: np.ndarray, *, is_normal: bool, alpha_weighted: bool = False) -> np.ndarray:
    h, w, _ = level.shape
    nh, nw = max(1, h // 2), max(1, w // 2)
    if nh == h and nw == w:
        return level
    # Rectangular chains retain the last row/column when one axis reaches 1.
    if h == 1 or w == 1:
        level = level[np.minimum(np.arange(nh * 2), h - 1)[:, None],
                      np.minimum(np.arange(nw * 2), w - 1)[None, :]]
    blocks = level[: nh * 2, : nw * 2, :].reshape(nh, 2, nw, 2, 4).astype(np.float32)
    avg = blocks.mean(axis=(1, 3))
    if is_normal:
        nx_samples = blocks[..., 3] * (2.0 / 255.0) - 1.0
        ny_samples = 1.0 - blocks[..., 1] * (2.0 / 255.0)
        nz_samples = np.sqrt(np.maximum(0.0, 1.0 - nx_samples**2 - ny_samples**2))
        nx = nx_samples.mean(axis=(1, 3))
        ny = ny_samples.mean(axis=(1, 3))
        nz = nz_samples.mean(axis=(1, 3))
        mag = np.maximum(np.sqrt(nx * nx + ny * ny + nz * nz), 1e-8)
        nx /= mag
        ny /= mag
        out = np.empty((nh, nw, 4), dtype=np.uint8)
        out[..., 0] = 255
        out[..., 1] = np.clip(np.rint((0.5 - 0.5 * ny) * 255.0), 0, 255).astype(np.uint8)
        out[..., 2] = 255
        out[..., 3] = np.clip(np.rint((0.5 + 0.5 * nx) * 255.0), 0, 255).astype(np.uint8)
        return out
    if alpha_weighted:
        weights = blocks[..., 3:4]
        total = weights.sum(axis=(1, 3))
        weighted = (blocks[..., :3] * weights).sum(axis=(1, 3))
        avg[..., :3] = np.where(total > 0, weighted / np.maximum(total, 1), avg[..., :3])
    # Native Field color resources use DXGI 71 (BC1_UNORM); the loader
    # preserves the declared transfer. Average the stored channel values.
    return np.clip(np.rint(avg), 0, 255).astype(np.uint8)


def _encode_bc1_level_np(rgba: np.ndarray, *, cutout: bool = False) -> bytes:
    """Fast vectorized DXT1/BC1 encoder over (H, W, 4) uint8 -> (H/4 * W/4 * 8) bytes."""
    h, w, _ = rgba.shape
    bh, bw = max(1, (h + 3) // 4), max(1, (w + 3) // 4)
    ph, pw = bh * 4, bw * 4
    if ph != h or pw != w:
        pad = np.empty((ph, pw, 4), dtype=np.uint8)
        yy = np.minimum(np.arange(ph), h - 1)[:, None]
        xx = np.minimum(np.arange(pw), w - 1)[None, :]
        pad[:] = rgba[yy, xx]
        rgba = pad
    # Reshape to (N, 16, 3) RGB uint16/int32
    rgb = rgba[..., :3].reshape(bh, 4, bw, 4, 3).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 3).astype(np.int32)
    luma = rgb[..., 0] + rgb[..., 1] + rgb[..., 2]
    if cutout:
        transparent = rgba[..., 3].reshape(bh, 4, bw, 4).transpose(0, 2, 1, 3).reshape(-1, 16) < 128
        three = transparent.any(axis=1)
        idx_lo = np.argmin(np.where(transparent, 766, luma), axis=1)
        idx_hi = np.argmax(np.where(transparent, -1, luma), axis=1)
    else:
        idx_lo = np.argmin(luma, axis=1)
        idx_hi = np.argmax(luma, axis=1)
    n = rgb.shape[0]
    rows = np.arange(n)
    lo = rgb[rows, idx_lo]
    hi = rgb[rows, idx_hi]

    c0 = (((hi[:, 0] * 31 + 127) // 255) << 11) | (((hi[:, 1] * 63 + 127) // 255) << 5) | ((hi[:, 2] * 31 + 127) // 255)
    c1 = (((lo[:, 0] * 31 + 127) // 255) << 11) | (((lo[:, 1] * 63 + 127) // 255) << 5) | ((lo[:, 2] * 31 + 127) // 255)
    swap = c0 < c1
    if np.any(swap):
        t = np.where(swap, c1, c0)
        c1 = np.where(swap, c0, c1)
        c0 = t
    eq = c0 == c1
    if np.any(eq):
        inc = eq & (c0 < 0xFFFF)
        dec = eq & (c0 == 0xFFFF)
        c0 = np.where(inc, c0 + 1, c0)
        c1 = np.where(dec, c1 - 1, c1)

    if cutout:
        # BC1 three-colour mode reserves index 3 for transparent texels.
        low, high = np.minimum(c0, c1), np.maximum(c0, c1)
        c0, c1 = np.where(three, low, c0), np.where(three, high, c1)

    def _expand(c: np.ndarray) -> np.ndarray:
        r = ((c >> 11) & 31) * 255 // 31
        g = ((c >> 5) & 63) * 255 // 63
        b = (c & 31) * 255 // 31
        return np.stack([r, g, b], axis=-1).astype(np.int32)

    a = _expand(c0)
    b = _expand(c1)
    pal = np.stack([
        a,
        b,
        (2 * a + b) // 3,
        (a + 2 * b) // 3,
    ], axis=1)  # (N, 4, 3)

    if cutout:
        pal[three, 2] = ((a + b) // 2)[three]
    diff = rgb[:, :, None, :] - pal[:, None, :, :]
    dist = np.sum(diff * diff, axis=-1)  # (N, 16, 4)
    if cutout:
        dist[three, :, 3] = np.iinfo(dist.dtype).max
    best = np.argmin(dist, axis=-1).astype(np.uint32)  # (N, 16)
    if cutout:
        best[transparent] = 3
    shifts = (np.arange(16, dtype=np.uint32) * 2)[None, :]
    word = np.bitwise_or.reduce(best << shifts, axis=1)

    out = np.empty((n,), dtype=np.dtype([('c0', '<u2'), ('c1', '<u2'), ('idx', '<u4')]))
    out['c0'] = c0.astype(np.uint16)
    out['c1'] = c1.astype(np.uint16)
    out['idx'] = word
    return out.tobytes()


def _encode_bc3_alpha_np(alpha: np.ndarray) -> np.ndarray:
    """Encode (H, W) uint8 alpha channel into (N, 8) BC3 alpha blocks."""
    h, w = alpha.shape
    bh, bw = max(1, (h + 3) // 4), max(1, (w + 3) // 4)
    ph, pw = bh * 4, bw * 4
    if ph != h or pw != w:
        pad = np.empty((ph, pw), dtype=np.uint8)
        yy = np.minimum(np.arange(ph), h - 1)[:, None]
        xx = np.minimum(np.arange(pw), w - 1)[None, :]
        pad[:] = alpha[yy, xx]
        alpha = pad
    vals = alpha.reshape(bh, 4, bw, 4).transpose(0, 2, 1, 3).reshape(-1, 16).astype(np.int32)
    a0 = np.max(vals, axis=1)
    a1 = np.min(vals, axis=1)
    eq = a0 == a1
    if np.any(eq):
        a0 = np.where(eq & (a0 < 255), a0 + 1, a0)
        a1 = np.where(eq & (a0 == 255), a1 - 1, a1)
    # 8-entry BC3 interpolation table for a0 > a1
    pal = np.stack([
        a0,
        a1,
        (6 * a0 + 1 * a1) // 7,
        (5 * a0 + 2 * a1) // 7,
        (4 * a0 + 3 * a1) // 7,
        (3 * a0 + 4 * a1) // 7,
        (2 * a0 + 5 * a1) // 7,
        (1 * a0 + 6 * a1) // 7,
    ], axis=1)  # (N, 8)
    dist = np.abs(vals[:, :, None] - pal[:, None, :])  # (N, 16, 8)
    best = np.argmin(dist, axis=-1).astype(np.uint64)  # (N, 16)
    shifts = (np.arange(16, dtype=np.uint64) * 3)[None, :]
    bits48 = np.bitwise_or.reduce(best << shifts, axis=1)
    # Pack 8 bytes: a0 (u8), a1 (u8), 6 low bytes of bits48
    out = np.empty((vals.shape[0], 8), dtype=np.uint8)
    out[:, 0] = a0.astype(np.uint8)
    out[:, 1] = a1.astype(np.uint8)
    for k in range(6):
        out[:, 2 + k] = ((bits48 >> (8 * k)) & 0xFF).astype(np.uint8)
    return out


def _encode_bc3_level_np(rgba: np.ndarray) -> bytes:
    """Vectorized BC3 encoder over (H, W, 4) uint8 -> (N * 16) bytes."""
    alpha_blocks = _encode_bc3_alpha_np(rgba[..., 3])
    rgb_bytes = np.frombuffer(_encode_bc1_level_np(rgba), dtype=np.uint8).reshape(-1, 8)
    combined = np.concatenate([alpha_blocks, rgb_bytes], axis=1)
    return combined.tobytes()


def _swizzle_gl_normal_to_edf6_field(rgba: np.ndarray) -> np.ndarray:
    """Convert Godot/OpenGL RGBA8 tangent normal (nx=R, +ny=G) -> EDF6 Field R*A swizzle."""
    out = np.empty_like(rgba)
    out[..., 0] = 255
    out[..., 1] = (255 - rgba[..., 1].astype(np.int32)).clip(0, 255).astype(np.uint8)
    out[..., 2] = 255
    out[..., 3] = rgba[..., 0]
    return out


def _encode_slice_mip_chain(base_rgba: np.ndarray, mips: int, *, dxgi: int, is_normal: bool, grass_alpha: bool = False) -> bytes:
    if grass_alpha and is_normal:
        raise ValueError("grass alpha cannot be used for normal maps")
    out = bytearray()
    cur = base_rgba
    for mi in range(mips):
        if dxgi == DXGI_BC1_UNORM:
            out += _encode_bc1_level_np(cur, cutout=grass_alpha)
        elif dxgi == DXGI_BC3_UNORM:
            out += _encode_bc3_level_np(cur)
        else:
            raise ValueError(f'Unsupported Field array DXGI {dxgi}')
        if mi + 1 < mips:
            cur = _downsample_mip(cur, is_normal=is_normal, alpha_weighted=grass_alpha)
    return bytes(out)


def _load_rgba_image_from_raw(raw: bytes, width: int, height: int, fmt: int) -> np.ndarray:
    if fmt != 5:
        raise ValueError(f'Expected Godot RGBA8 format 5, got {fmt}')
    full_size, _ = _full_rgba8_mipmap_size(width, height)
    base_size = width * height * 4
    if len(raw) not in {base_size, full_size}:
        raise ValueError(f'Unexpected RGBA8 byte length {len(raw)} for {width}x{height}')
    return np.frombuffer(raw[:base_size], dtype=np.uint8).reshape(height, width, 4).copy()


def _load_png_or_tga_rgba(path: Path) -> np.ndarray:
    ext = path.suffix.casefold()
    raw = path.read_bytes()
    if ext == '.png':
        img = stex.decode_png(raw)
    elif ext == '.tga':
        img = stex.decode_tga(raw)
    else:
        raise ValueError(f'Unsupported image format for Field array layer: {path}')
    return np.array(img.pixels, dtype=np.uint8).reshape(img.height, img.width, 4)


def compile_palette_to_field_arrays(
    paint_manifest: Path,
    output_dir: Path,
    *,
    palette_ids: Sequence[int],
    stem: str = 'terrain_field',
    tile_mode: str = 'repeat',
    overrides: dict[int, dict[str, Path]] | None = None,
) -> dict:
    """Build all four DX10 FieldRender DDS arrays from K22 palette layers (or explicit overrides)."""
    path, doc, manifest_sha = _load_verified_k22_archive(paint_manifest)
    pids = [int(x) for x in palette_ids]
    if not 1 <= len(pids) <= 8 or len(set(pids)) != len(pids):
        raise ValueError('Field arrays require 1..8 distinct palette IDs')
    if tile_mode not in {'repeat', 'bilinear'}:
        raise ValueError(f'Unsupported tile_mode {tile_mode!r}')

    by_id = {int(p['id']): p for p in doc['palette'] if not p.get('empty')}
    color_slices_hi: list[bytes] = []
    normal_slices_hi: list[bytes] = []

    for pid in pids:
        ovr = (overrides or {}).get(pid)
        if ovr and 'albedo' in ovr:
            c_rgba = _load_png_or_tga_rgba(Path(ovr['albedo']))
        else:
            row = by_id.get(pid)
            if not row or not isinstance(row.get('channels', {}).get('albedo'), dict):
                raise ValueError(f'Palette {pid} missing verified albedo channel')
            ch = row['channels']['albedo']
            raw = (path.parent / ch['file']).read_bytes()
            if _sha(raw) != ch['sha256']:
                raise ValueError(f'Palette {pid} albedo SHA mismatch')
            c_rgba = _load_rgba_image_from_raw(raw, int(ch['width']), int(ch['height']), int(ch['format']))

        if ovr and 'normal' in ovr:
            n_gl = _load_png_or_tga_rgba(Path(ovr['normal']))
        else:
            row = by_id.get(pid)
            if row and isinstance(row.get('channels', {}).get('normal'), dict):
                ch = row['channels']['normal']
                raw = (path.parent / ch['file']).read_bytes()
                if _sha(raw) != ch['sha256']:
                    raise ValueError(f'Palette {pid} normal SHA mismatch')
                n_gl = _load_rgba_image_from_raw(raw, int(ch['width']), int(ch['height']), int(ch['format']))
            else:
                # Flat neutral OpenGL normal (128, 128, 255, 255)
                n_gl = np.full((64, 64, 4), (128, 128, 255, 255), dtype=np.uint8)

        n_edf6 = _swizzle_gl_normal_to_edf6_field(n_gl)

        c2048 = _resize_or_tile_rgba(c_rgba, 2048, tile_mode)
        n2048 = _resize_or_tile_rgba(n_edf6, 2048, tile_mode)

        color_slices_hi.append(_encode_slice_mip_chain(c2048, 12, dxgi=DXGI_BC1_UNORM, is_normal=False))
        normal_slices_hi.append(_encode_slice_mip_chain(n2048, 12, dxgi=DXGI_BC3_UNORM, is_normal=True))

    # FieldRender multiplies base color by the detail RGB. Palette albedo
    # already contains the intended color, so use one shared white multiplier.
    # This is an array slice only, never an extra Mass material ID.
    neutral_detail_slice = len(pids)
    neutral_blocks = fta.expected_bc_payload_bytes(2048, 2048, 12, 1, 8) // 8
    color_slices_hi.append(fta.BC1_WHITE * neutral_blocks)
    # LOD and HD resources share the same projection UVs. Reuse the exact
    # compressed suffix of each chain, rather than independently tiling a
    # smaller image (which changes the texture's spatial frequency).
    color_lod_bytes = fta.expected_bc_payload_bytes(512, 512, 10, 1, 8)
    normal_lod_bytes = fta.expected_bc_payload_bytes(128, 128, 8, 1, 16)
    color_slices_lo = [chain[-color_lod_bytes:] for chain in color_slices_hi]
    normal_slices_lo = [chain[-normal_lod_bytes:] for chain in normal_slices_hi]
    blobs = {
        'color': fta.build_field_array_from_slices(2048, 2048, 12, DXGI_BC1_UNORM, color_slices_hi),
        'color_lod': fta.build_field_array_from_slices(512, 512, 10, DXGI_BC1_UNORM, color_slices_lo),
        'normal': fta.build_field_array_from_slices(2048, 2048, 12, DXGI_BC3_UNORM, normal_slices_hi),
        'normal_lod': fta.build_field_array_from_slices(128, 128, 8, DXGI_BC3_UNORM, normal_slices_lo),
    }
    vr = fmep_family.validate_projected_array_set(blobs)

    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    filenames = {
        'color': f'{stem}_color.dds',
        'color_lod': f'{stem}_color.lod.dds',
        'normal': f'{stem}_normal.dds',
        'normal_lod': f'{stem}_normal.lod.dds',
    }
    written = {}
    for role, fname in filenames.items():
        p = out / fname
        tmp = p.with_suffix('.dds.tmp')
        tmp.write_bytes(blobs[role])
        tmp.replace(p)
        written[role] = str(p)

    return {
        'schema': 'EDF6_TERRAIN3D_FMEP_ARRAYS_V1',
        'status': 'PASS',
        'source_manifest_sha256': manifest_sha,
        'palette_ids': pids,
        'slice_count': len(pids),
        'neutral_detail_slice': neutral_detail_slice,
        'files': written,
        'validation': vr,
    }
