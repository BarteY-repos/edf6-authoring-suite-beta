#!/usr/bin/env python3
"""Stable semantic sidecar for authored EDF6 Field Terrain paint.

The sidecar intentionally contains mapper-facing names and regular-grid paint
weights only.  Numeric FMB material IDs are assigned deterministically from
``layers[]`` order at compile time.

Schema: ``EDF6_FIELD_TERRAIN_PAINT_V1``

This module owns no shader-profile policy.  It compiles semantic data into the
already recovered ``ProjectedMaterial`` / ``ProjectedOrientation`` /
``PaintGrid`` primitives and reports the requirements a higher-level FMEP
profile must satisfy.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from field_paint import (
    PaintGrid,
    ProjectedMaterial,
    ProjectedOrientation,
    pack_paint_grid,
)

SCHEMA = "EDF6_FIELD_TERRAIN_PAINT_V1"
PAINT_MODE_NAME_TO_ID = {
    "planar": 0,
    "two_projection": 1,
    "two-projection": 1,
    "dual": 1,
    "triplanar": 2,
    "tri_planar": 2,
    "tri-planar": 2,
}
PAINT_MODE_ID_TO_NAME = {0: "planar", 1: "two_projection", 2: "triplanar"}


@dataclass(frozen=True)
class CompiledPaintProfile:
    materials: tuple[ProjectedMaterial, ...]
    orientations: tuple[ProjectedOrientation, ...]
    grid: PaintGrid
    layer_ids: tuple[str, ...]
    orientation_ids: tuple[str, ...]
    report: dict[str, Any]


def _finite(v: Any, what: str) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{what} must be numeric") from e
    if not math.isfinite(x):
        raise ValueError(f"{what} must be finite")
    return x


def _vec(v: Any, n: int, what: str) -> tuple[float, ...]:
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise ValueError(f"{what} must contain exactly {n} values")
    return tuple(_finite(x, f"{what}[{i}]") for i, x in enumerate(v))


def _name(v: Any, what: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{what} must be a non-empty string")
    return v.strip()


def _unique_named(items: Sequence[Mapping[str, Any]], what: str) -> tuple[tuple[str, ...], dict[str, int]]:
    names: list[str] = []
    by_cf: dict[str, int] = {}
    for i, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise ValueError(f"{what}[{i}] must be an object")
        name = _name(item.get("id"), f"{what}[{i}].id")
        cf = name.casefold()
        if cf in by_cf:
            raise ValueError(f"case-insensitive duplicate {what} id {name!r}")
        by_cf[cf] = i
        names.append(name)
    return tuple(names), by_cf


def _paint_mode(v: Any, what: str) -> int:
    if isinstance(v, str):
        key = v.strip().casefold()
        if key not in PAINT_MODE_NAME_TO_ID:
            raise ValueError(f"{what}: unsupported paint mode {v!r}")
        return PAINT_MODE_NAME_TO_ID[key]
    try:
        i = int(v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{what}: unsupported paint mode {v!r}") from e
    if i not in (0, 1, 2):
        raise ValueError(f"{what}: unsupported paint mode {v!r}")
    return i


def _projection_count(mode: int) -> int:
    return mode + 1


def _slice(v: Any, what: str) -> int:
    if isinstance(v, bool):
        raise ValueError(f"{what} must be an integer")
    try:
        i = int(v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{what} must be an integer") from e
    if i < 0:
        raise ValueError(f"{what} must be >= 0")
    return i


def _resolve_orientation(name: Any, by_cf: Mapping[str, int], what: str) -> int:
    q = _name(name, what)
    try:
        return int(by_cf[q.casefold()])
    except KeyError as e:
        raise ValueError(f"{what}: unknown orientation {q!r}") from e


def _compile_orientations(raw: Any) -> tuple[tuple[ProjectedOrientation, ...], tuple[str, ...], dict[str, int]]:
    # V1 canonical form is a list, which preserves stable public ordering.
    # Also accept an insertion-ordered object for hand-authored convenience.
    if isinstance(raw, Mapping):
        items = []
        for key, val in raw.items():
            if not isinstance(val, Mapping):
                raise ValueError(f"orientations[{key!r}] must be an object")
            item = dict(val)
            if "id" in item and str(item["id"]).casefold() != str(key).casefold():
                raise ValueError(f"orientation key/id mismatch for {key!r}")
            item["id"] = str(key)
            items.append(item)
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("orientations must be a non-empty list or object")
    if not items:
        raise ValueError("orientations must not be empty")
    ids, by_cf = _unique_named(items, "orientations")
    out = []
    for i, item in enumerate(items):
        out.append(ProjectedOrientation(
            _vec(item.get("euler_deg", (0, 0, 0)), 3, f"orientations[{i}].euler_deg"),
            _vec(item.get("scale_xyz"), 3, f"orientations[{i}].scale_xyz"),
            _vec(item.get("offset_uv", (0, 0)), 2, f"orientations[{i}].offset_uv"),
        ).validated())
    return tuple(out), ids, by_cf


def _compile_layers(raw: Any, orientation_by_cf: Mapping[str, int]) -> tuple[tuple[ProjectedMaterial, ...], tuple[str, ...], dict[str, int]]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("layers must be a non-empty list")
    ids, by_cf = _unique_named(raw, "layers")
    if len(ids) > 0xFF:
        raise ValueError("Field Terrain V1 supports at most 255 semantic layers")
    out = []
    for i, item in enumerate(raw):
        mode = _paint_mode(item.get("paint_mode", "planar"), f"layers[{i}].paint_mode")
        pc = _projection_count(mode)
        projs = item.get("projections")
        if not isinstance(projs, list) or len(projs) != pc:
            raise ValueError(f"layers[{i}].projections must contain exactly {pc} projection(s)")
        pairs=[]; color=[]; detail=[]; normal=[]
        for j, p in enumerate(projs):
            if not isinstance(p, Mapping):
                raise ValueError(f"layers[{i}].projections[{j}] must be an object")
            pairs.append((
                _resolve_orientation(p.get("color_orientation"), orientation_by_cf, f"layers[{i}].projections[{j}].color_orientation"),
                _resolve_orientation(p.get("detail_orientation"), orientation_by_cf, f"layers[{i}].projections[{j}].detail_orientation"),
            ))
            color.append(_slice(p.get("color_slice"), f"layers[{i}].projections[{j}].color_slice"))
            detail.append(_slice(p.get("detail_slice"), f"layers[{i}].projections[{j}].detail_slice"))
            normal.append(_slice(p.get("normal_slice"), f"layers[{i}].projections[{j}].normal_slice"))
        out.append(ProjectedMaterial(
            mode, tuple(pairs), tuple(color), tuple(detail), tuple(normal),
            _finite(item.get("correction", 6.0), f"layers[{i}].correction"),
            _vec(item.get("aux_rgb", (1,1,1)), 3, f"layers[{i}].aux_rgb"),
        ).validated(len(orientation_by_cf)))
    return tuple(out), ids, by_cf


def _point_weights(point: Any, layer_by_cf: Mapping[str, int], what: str) -> dict[int, float]:
    if not isinstance(point, Mapping):
        raise ValueError(f"{what} must be an object mapping layer id -> weight")
    out: dict[int, float] = {}
    seen: set[str] = set()
    for k, v in point.items():
        name = _name(k, f"{what} layer")
        cf = name.casefold()
        if cf in seen:
            raise ValueError(f"{what}: duplicate layer key {name!r}")
        seen.add(cf)
        if cf not in layer_by_cf:
            raise ValueError(f"{what}: unknown layer {name!r}")
        w = _finite(v, f"{what}[{name!r}]")
        if w < 0:
            raise ValueError(f"{what}[{name!r}] must be >= 0")
        if w > 0:
            out[int(layer_by_cf[cf])] = w
    return out


def _compile_grid(raw: Any, layer_by_cf: Mapping[str, int]) -> PaintGrid:
    if not isinstance(raw, Mapping):
        raise ValueError("grid must be an object")
    divide = raw.get("divide_xz")
    if not isinstance(divide, (list, tuple)) or len(divide) != 2:
        raise ValueError("grid.divide_xz must contain [x,z]")
    try:
        dx, dz = int(divide[0]), int(divide[1])
    except (TypeError, ValueError) as e:
        raise ValueError("grid.divide_xz must contain integers") from e
    origin = _vec(raw.get("origin_xz"), 2, "grid.origin_xz")
    cell = _vec(raw.get("cell_size_xz"), 2, "grid.cell_size_xz")
    points = raw.get("points")
    if not isinstance(points, list) or len(points) != dz + 1:
        raise ValueError(f"grid.points must contain exactly {dz+1} rows")
    rows=[]
    for z,row in enumerate(points):
        if not isinstance(row,list) or len(row)!=dx+1:
            raise ValueError(f"grid.points[{z}] must contain exactly {dx+1} points")
        rows.append([_point_weights(point,layer_by_cf,f"grid.points[{z}][{x}]") for x,point in enumerate(row)])
    return PaintGrid.from_weight_rows(divide_x=dx,divide_z=dz,cell_size_x=cell[0],cell_size_z=cell[1],
                                      origin_x=origin[0],origin_z=origin[1],rows=rows).validated()


def _validate_array_cardinality(materials: Sequence[ProjectedMaterial], array_validation: Mapping[str, Any]) -> dict[str, int]:
    try:
        color_count = int(array_validation["color_slices"])
        normal_count = int(array_validation["normal_slices"])
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError("array validation must provide color_slices and normal_slices") from e
    if color_count < 1 or normal_count < 1:
        raise ValueError("projected array slice counts must be positive")
    max_color=-1;max_normal=-1
    for mi,m in enumerate(materials):
        for x in (*m.color_slices,*m.detail_slices):
            max_color=max(max_color,int(x))
            if x>=color_count:
                raise ValueError(f"layer material {mi} references color/detail slice {x}, but color array has {color_count} slices")
        for x in m.normal_slices:
            max_normal=max(max_normal,int(x))
            if x>=normal_count:
                raise ValueError(f"layer material {mi} references normal slice {x}, but normal array has {normal_count} slices")
    return {"color_slices":color_count,"normal_slices":normal_count,"max_color_slice":max_color,"max_normal_slice":max_normal}


def compile_paint_profile(doc: Mapping[str, Any], *, array_validation: Mapping[str, Any] | None = None) -> CompiledPaintProfile:
    if not isinstance(doc, Mapping):
        raise ValueError("paint sidecar root must be an object")
    if doc.get("schema") != SCHEMA:
        raise ValueError(f"paint sidecar schema must be {SCHEMA!r}")
    if "terrain3d_source" in doc:
        raw_grid = doc.get("grid")
        points = raw_grid.get("points") if isinstance(raw_grid, Mapping) else None
        if not isinstance(points, list):
            raise ValueError("derived Terrain3D Paint requires exact uint8 point rows")
        for row in points:
            if not isinstance(row, list):
                raise ValueError("derived Terrain3D Paint requires exact uint8 point rows")
            for point in row:
                if (not isinstance(point, Mapping) or not point
                        or any(type(v) is not int or not 1 <= v <= 255 for v in point.values())
                        or sum(point.values()) != 255):
                    raise ValueError("derived Terrain3D Paint weights must conserve exactly 255 per point")
    orientations, orientation_ids, orientation_by_cf = _compile_orientations(doc.get("orientations"))
    materials, layer_ids, layer_by_cf = _compile_layers(doc.get("layers"), orientation_by_cf)
    grid = _compile_grid(doc.get("grid"), layer_by_cf)
    packed = pack_paint_grid(grid)
    # Ensure grid material ids resolve into declared ordered layers before any FMB write.
    max_mid=max((max(ids) for ids in packed.material_lists if ids),default=-1)
    if max_mid>=len(materials):
        raise AssertionError((max_mid,len(materials)))
    mask=0
    for m in materials:mask |= (1 << int(m.paint_mode))
    max_color=max((*[x for m in materials for x in (*m.color_slices,*m.detail_slices)],-1))
    max_normal=max((*[x for m in materials for x in m.normal_slices],-1))
    array_rep=None
    if array_validation is not None:
        array_rep=_validate_array_cardinality(materials,array_validation)
    report={
        "schema":SCHEMA,
        "status":"PASS",
        "layers":list(layer_ids),
        "orientations":list(orientation_ids),
        "material_count":len(materials),
        "orientation_count":len(orientations),
        "paint_modes":[PAINT_MODE_ID_TO_NAME[m.paint_mode] for m in materials],
        "paint_mode_mask":mask,
        "required_max_local_arity":packed.max_list_arity,
        "max_point_active":packed.max_point_active,
        "material_list_count":packed.material_list_count,
        "weight_sum_histogram":[list(x) for x in packed.weight_sum_histogram],
        "grid":{
            "origin_xz":[grid.origin_x,grid.origin_z],
            "cell_size_xz":[grid.cell_size_x,grid.cell_size_z],
            "divide_xz":[grid.divide_x,grid.divide_z],
        },
        "max_referenced_color_or_detail_slice":max_color,
        "max_referenced_normal_slice":max_normal,
        "array_validation":array_rep,
    }
    return CompiledPaintProfile(materials,orientations,grid,layer_ids,orientation_ids,report)


def load_paint_profile(path: Path | str, *, array_validation: Mapping[str, Any] | None = None) -> CompiledPaintProfile:
    p=Path(path)
    try:
        doc=json.loads(p.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid Field Terrain paint JSON {p}: {e}") from e
    return compile_paint_profile(doc,array_validation=array_validation)
