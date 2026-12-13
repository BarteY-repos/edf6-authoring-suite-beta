#!/usr/bin/env python3
"""K22 deterministic 4-corner control-weight oracle (source-only; no EDF6 renderer).

Matches the UV weight ordering and 8-bit control blend in Terrain3D 1.1.0's
OPTIONAL extras/shaders/lightweight.gdshader (fragment() control lookup).
This is not a replacement for its height-aware material sampling, normals,
detiling, or the EDF6 map shader's 12-slot material interpolation.
"""
from __future__ import annotations

import math

from authoring_suite_terrain3d_control_analysis import decode_word


class BlendAnalysisError(ValueError):
    pass


def four_corner_weights(frac_x: float, frac_y: float) -> tuple[float, float, float, float]:
    """Actual lightweight shader lookup order: (0,1),(1,1),(1,0),(0,0)."""
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v < 1
           for v in (frac_x, frac_y)):
        raise BlendAnalysisError('fractional UV coordinates must be finite in [0,1)')
    x, y = min(frac_x, 1.0 - 1e-7), min(frac_y, 1.0 - 1e-7)
    return ((1-x)*y, x*y, x*(1-y), (1-x)*(1-y))


def _auto_blend8(params: dict) -> int:
    needed = {'base_id', 'overlay_id', 'auto_slope', 'auto_height_reduction', 'normal_y', 'world_y'}
    if not isinstance(params, dict) or set(params) != needed:
        raise BlendAnalysisError('AUTO requires all six explicit native/source inputs; defaults are unresolved')
    for k, v in params.items():
        if type(v) not in (int, float) or not math.isfinite(v):
            raise BlendAnalysisError(f'invalid/nonfinite AUTO parameter: {k}')
    for k in ('base_id', 'overlay_id'):
        if type(params[k]) is not int or not 0 <= params[k] < 32:
            raise BlendAnalysisError(f'invalid AUTO texture ID: {k}')
    value = 2.0*params['auto_slope']*(params['normal_y']-1.0) + 1.0 - (
        params['auto_height_reduction']*0.01*params['world_y'])
    value = max(0., min(1., value))
    return min(255, int(math.floor(value*255.0 + 0.5)))


def texture_weights_from_four_corners(words: tuple[int, int, int, int],
                                      frac_x: float, frac_y: float,
                                      *, auto: dict | None = None) -> dict[int, float]:
    """Control-map interpolation, BEFORE actual shader height/texture mixing.

    Hole masking and out-of-region fallback depend on other pipeline inputs,
    and therefore cannot be simulated with this four-word helper.
    """
    if not isinstance(words, (tuple, list)) or len(words) != 4:
        raise BlendAnalysisError('requires four control u32 words, in vendor lookup order')
    factors = four_corner_weights(frac_x, frac_y)
    accumulated: dict[int, float] = {}
    for word, corner in zip(words, factors):
        try:
            sample = decode_word(word)
        except ValueError as exc:
            raise BlendAnalysisError('invalid control word') from exc
        if sample['hole']:
            raise BlendAnalysisError('hole samples require real shader/discard handling')
        if sample['auto']:
            if auto is None:
                raise BlendAnalysisError('AUTO sample requires explicitly resolved shader inputs')
            blend8 = _auto_blend8(auto)
            base_id, overlay_id = auto['base_id'], auto['overlay_id']
        else:
            blend8 = sample['blend8']
            base_id, overlay_id = sample['base_id'], sample['overlay_id']
        overlay = corner * blend8 / 255.0
        base = corner - overlay
        accumulated[base_id] = accumulated.get(base_id, 0.) + base
        accumulated[overlay_id] = accumulated.get(overlay_id, 0.) + overlay
    return {k: v for k, v in sorted(accumulated.items()) if v > 0.0}
