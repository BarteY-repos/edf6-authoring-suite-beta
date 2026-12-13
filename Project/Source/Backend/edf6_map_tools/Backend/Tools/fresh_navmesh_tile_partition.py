#!/usr/bin/env python3
"""Source-owned automatic tile partitioning for fresh EDF6 navmesh authoring.

This module implements the *partitioning* portion of the Havok-2020 split-
generation contract recovered for native EDF6 outdoor navmeshes.  It does not
perform navmesh generation, simplification, stitching or streaming-wire
serialization; those remain separate stages.

Qualified forward contract:
  authored triangles -> expanded geometry AABB -> initial horizontal grid
  -> optional adaptive LIFO quadtree refinement by triangle-AABB overlap.

The intentionally asymmetric AABB perturbation (min -= 1/pi,
max += 1/sqrt(2)) and adaptive work-list order are preserved because native
EDF6 outdoor section ordering carries their signature.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import math
import struct
from typing import Iterable, Sequence

SCHEMA = "EDF6_FRESH_NAVMESH_TILE_PARTITION_V1"


def _f32(x: float) -> float:
    return struct.unpack('<f', struct.pack('<f', float(x)))[0]


def _fadd(a: float, b: float) -> float:
    return _f32(_f32(a) + _f32(b))


def _fsub(a: float, b: float) -> float:
    return _f32(_f32(a) - _f32(b))


def _fmul(a: float, b: float) -> float:
    return _f32(_f32(a) * _f32(b))


INV_PI_F32 = _f32(_f32(1.0) / _f32(math.pi))
INV_SQRT2_F32 = _f32(0.70710678118654752440084436210485)


@dataclass(frozen=True)
class Aabb3:
    minimum: tuple[float, float, float]
    maximum: tuple[float, float, float]

    def validate(self) -> None:
        if any(not math.isfinite(v) for v in (*self.minimum, *self.maximum)):
            raise ValueError("AABB contains non-finite values")
        if any(self.minimum[i] > self.maximum[i] for i in range(3)):
            raise ValueError("AABB minimum exceeds maximum")

    def overlaps(self, other: "Aabb3") -> bool:
        # Havok hkAabb::overlaps is inclusive at touching boundaries.
        return all(self.maximum[i] >= other.minimum[i] and other.maximum[i] >= self.minimum[i]
                   for i in range(3))

    def intersection(self, other: "Aabb3") -> "Aabb3 | None":
        lo = tuple(max(self.minimum[i], other.minimum[i]) for i in range(3))
        hi = tuple(min(self.maximum[i], other.maximum[i]) for i in range(3))
        if any(lo[i] > hi[i] for i in range(3)):
            return None
        return Aabb3(lo, hi)

    def center(self) -> tuple[float, float, float]:
        # Source uses hkAabb::getCenter on hkReal storage.  Keep float32-like
        # arithmetic so deterministic split boundaries remain stable.
        return tuple(_fmul(_fadd(self.minimum[i], self.maximum[i]), 0.5) for i in range(3))

    def extent(self, axis: int) -> float:
        return _fsub(self.maximum[axis], self.minimum[axis])


@dataclass(frozen=True)
class TilePartitionSettings:
    up_axis: int = 1
    num_x: int = 2
    num_y: int = 2
    adaptive: bool = True
    max_splits: int = 4
    desired_tris_per_chunk: int = 100_000

    def validate(self) -> None:
        if self.up_axis not in (0, 1, 2):
            raise ValueError("up_axis must be 0, 1 or 2")
        if self.num_x <= 0 or self.num_y <= 0:
            raise ValueError("num_x/num_y must be positive")
        if self.max_splits < 0:
            raise ValueError("max_splits must be >= 0")
        if self.desired_tris_per_chunk < 0:
            raise ValueError("desired_tris_per_chunk must be >= 0")

    @property
    def horizontal_axes(self) -> tuple[int, int]:
        # Matches _getGeomChunkAabb exactly, rather than the different axis
        # ordering used internally by splitAabb.  For Y-up this is X,Z.
        if self.up_axis == 0:
            return 1, 2
        if self.up_axis == 1:
            return 0, 2
        return 0, 1


@dataclass(frozen=True)
class TileChunk:
    ordinal: int
    aabb: Aabb3
    split_depth: int
    source_triangle_ids: tuple[int, ...]


@dataclass(frozen=True)
class TilePartitionResult:
    source_aabb: Aabb3
    expanded_aabb: Aabb3
    chunks: tuple[TileChunk, ...]
    settings: TilePartitionSettings

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "status": "OFFLINE_FORWARD_PARTITION__NO_STITCH_OR_RUNTIME_CLAIM",
            "settings": {
                "up_axis": self.settings.up_axis,
                "num_x": self.settings.num_x,
                "num_y": self.settings.num_y,
                "adaptive": self.settings.adaptive,
                "max_splits": self.settings.max_splits,
                "desired_tris_per_chunk": self.settings.desired_tris_per_chunk,
            },
            "aabb_perturbation": {
                "minimum_subtract": INV_PI_F32,
                "maximum_add": INV_SQRT2_F32,
            },
            "source_aabb": [list(self.source_aabb.minimum), list(self.source_aabb.maximum)],
            "expanded_aabb": [list(self.expanded_aabb.minimum), list(self.expanded_aabb.maximum)],
            "chunks": [
                {
                    "ordinal": c.ordinal,
                    "minimum": list(c.aabb.minimum),
                    "maximum": list(c.aabb.maximum),
                    "split_depth": c.split_depth,
                    "source_triangle_ids": list(c.source_triangle_ids),
                }
                for c in self.chunks
            ],
            "explicit_nonclaims": [
                "navmesh simplification/cropping output bounds",
                "empty generated chunk removal",
                "full HKT/NVMD assembly (implemented by separate autotile/streaming tools)",
                "full fuzzy seam-connectivity fallback beyond exact/near-exact quick-match",
                "EDF6 runtime qualification",
            ],
        }


def _v3(v: Sequence[float]) -> tuple[float, float, float]:
    if len(v) != 3:
        raise ValueError("vertex must contain three coordinates")
    out = tuple(_f32(float(x)) for x in v)
    if any(not math.isfinite(x) for x in out):
        raise ValueError("non-finite vertex")
    return out  # type: ignore[return-value]


def _geometry_aabb(vertices: Sequence[tuple[float, float, float]]) -> Aabb3:
    if not vertices:
        raise ValueError("at least one vertex is required")
    lo = tuple(min(v[i] for v in vertices) for i in range(3))
    hi = tuple(max(v[i] for v in vertices) for i in range(3))
    return Aabb3(lo, hi)


def _triangle_aabb(vertices: Sequence[tuple[float, float, float]], tri: Sequence[int]) -> Aabb3:
    if len(tri) != 3:
        raise ValueError("split-generation partitioner requires explicit triangles")
    try:
        pts = [vertices[int(i)] for i in tri]
    except (IndexError, TypeError):
        raise ValueError(f"triangle contains an invalid vertex index: {tri!r}") from None
    lo = tuple(min(v[i] for v in pts) for i in range(3))
    hi = tuple(max(v[i] for v in pts) for i in range(3))
    return Aabb3(lo, hi)


def _expand_asymmetric(aabb: Aabb3) -> Aabb3:
    return Aabb3(
        tuple(_fsub(aabb.minimum[i], INV_PI_F32) for i in range(3)),
        tuple(_fadd(aabb.maximum[i], INV_SQRT2_F32) for i in range(3)),
    )


def _initial_chunks(geom: Aabb3, settings: TilePartitionSettings) -> list[Aabb3]:
    axis1, axis2 = settings.horizontal_axes
    up = settings.up_axis
    ext = tuple(_fsub(geom.maximum[i], geom.minimum[i]) for i in range(3))
    up_expansion = max(_fmul(0.1, ext[up]), _f32(0.1))
    out: list[Aabb3] = []
    for x in range(settings.num_x):
        for y in range(settings.num_y):
            lo = list(geom.minimum)
            hi = list(geom.maximum)
            fx0 = _f32(float(x) / float(settings.num_x))
            fx1 = _f32(float(x + 1) / float(settings.num_x))
            fy0 = _f32(float(y) / float(settings.num_y))
            fy1 = _f32(float(y + 1) / float(settings.num_y))
            lo[axis1] = _fadd(geom.minimum[axis1], _fmul(ext[axis1], fx0))
            hi[axis1] = _fadd(geom.minimum[axis1], _fmul(ext[axis1], fx1))
            lo[axis2] = _fadd(geom.minimum[axis2], _fmul(ext[axis2], fy0))
            hi[axis2] = _fadd(geom.minimum[axis2], _fmul(ext[axis2], fy1))
            lo[up] = _fsub(geom.minimum[up], up_expansion)
            hi[up] = _fadd(geom.maximum[up], up_expansion)
            out.append(Aabb3(tuple(lo), tuple(hi)))
    return out


def _adaptive_split(aabb: Aabb3, up_axis: int) -> tuple[Aabb3, Aabb3, Aabb3, Aabb3]:
    # Mirrors splitAabb: axis1/axis2 intentionally use cyclic ordering rather
    # than Settings.horizontal_axes.  For Y-up: axis1=Z, axis2=X.
    axis1 = (up_axis + 1) % 3
    axis2 = (up_axis + 2) % 3
    center = aabb.center()
    children: list[Aabb3] = []
    for i in range(4):
        lo = list(aabb.minimum)
        hi = list(aabb.maximum)
        if (i % 2) == 0:
            hi[axis1] = center[axis1]
        else:
            lo[axis1] = center[axis1]
        if (i // 2) == 0:
            hi[axis2] = center[axis2]
        else:
            lo[axis2] = center[axis2]
        children.append(Aabb3(tuple(lo), tuple(hi)))
    return tuple(children)  # type: ignore[return-value]


def partition_authored_triangles(
    vertices: Sequence[Sequence[float]],
    triangles: Sequence[Sequence[int]],
    *,
    settings: TilePartitionSettings = TilePartitionSettings(),
    bounds: Aabb3 | None = None,
) -> TilePartitionResult:
    """Partition explicit authored triangles into deterministic split chunks.

    `source_triangle_ids` deliberately records every triangle whose AABB
    overlaps a chunk, so triangles touching/surrounding a boundary can occur
    in multiple chunks exactly as required by split generation.
    """
    settings.validate()
    vv = tuple(_v3(v) for v in vertices)
    source_aabb = _geometry_aabb(vv)
    geom = source_aabb
    if bounds is not None:
        bounds.validate()
        inter = geom.intersection(bounds)
        if inter is None:
            raise ValueError("generation bounds do not intersect authored geometry")
        geom = inter
    expanded = _expand_asymmetric(geom)
    tri_aabbs = tuple(_triangle_aabb(vv, t) for t in triangles)

    initial_boxes = _initial_chunks(expanded, settings)
    axis_x, axis_y = settings.horizontal_axes
    up = settings.up_axis
    # The grid is X-major/Y-minor. Use its actual rounded bounds so touching
    # triangles still belong to every intersecting cell, including degenerate
    # or coincident boundaries caused by float32 rounding.
    rows = initial_boxes[::settings.num_y]
    columns = initial_boxes[:settings.num_y]
    x_min = [box.minimum[axis_x] for box in rows]
    x_max = [box.maximum[axis_x] for box in rows]
    y_min = [box.minimum[axis_y] for box in columns]
    y_max = [box.maximum[axis_y] for box in columns]
    candidate_ids: list[list[int]] = [[] for _ in initial_boxes]
    for i, ta in enumerate(tri_aabbs):
        if ta.maximum[up] < initial_boxes[0].minimum[up] or ta.minimum[up] > initial_boxes[0].maximum[up]:
            continue
        x_start = bisect_left(x_max, ta.minimum[axis_x])
        x_end = bisect_right(x_min, ta.maximum[axis_x])
        y_start = bisect_left(y_max, ta.minimum[axis_y])
        y_end = bisect_right(y_min, ta.maximum[axis_y])
        for x in range(x_start, x_end):
            for y in range(y_start, y_end):
                candidate_ids[x * settings.num_y + y].append(i)

    initial = [(box, 0, tuple(ids)) for box, ids in zip(initial_boxes, candidate_ids)]
    final: list[tuple[Aabb3, int, tuple[int, ...]]] = []
    if not settings.adaptive:
        final = initial
    else:
        # Exact source lifecycle: a LIFO work list. The uniform array is
        # constructed X-major/Y-minor, then consumed from the back. Children
        # 0..3 are appended and therefore processed 3..0.
        work = list(initial)
        while work:
            aabb, depth, ids = work.pop()
            if depth < settings.max_splits and len(ids) > settings.desired_tris_per_chunk:
                for child in _adaptive_split(aabb, settings.up_axis):
                    child_ids = tuple(i for i in ids if child.overlaps(tri_aabbs[i]))
                    work.append((child, depth + 1, child_ids))
            else:
                final.append((aabb, depth, ids))

    chunks = [TileChunk(ordinal, aabb, depth, ids)
              for ordinal, (aabb, depth, ids) in enumerate(final)]
    return TilePartitionResult(source_aabb, expanded, tuple(chunks), settings)


__all__ = [
    "SCHEMA", "INV_PI_F32", "INV_SQRT2_F32", "Aabb3",
    "TilePartitionSettings", "TileChunk", "TilePartitionResult",
    "partition_authored_triangles",
]
