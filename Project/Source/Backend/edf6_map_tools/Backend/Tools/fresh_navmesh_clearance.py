#!/usr/bin/env python3
"""Source-owned EDF6 fresh-navmesh clearance research backend.

This module implements the forward clearance-cache stages which are already
qualified well enough to own in Map Tools without copying Havok source:

* clearance quantization contract (8-bit, ceiling/bias based),
* per-face nearby boundary gathering over traversable topology,
* maximal-clearance point (MCP) and start-vertex clearance for traversable
  edges.

The edge-pair corridor stage now includes the recovered general 3+ traversable-edge
lifecycle (MCP ordering, transitivity shortcuts, full corridor and open-edge
constraint). The module can therefore build a complete native-shaped
``clearanceCacheSeedingDataSet`` for fresh authored tiles; HKT serialization is
owned by ``fresh_navmesh_hkt_core.attach_clearance_seed_dataset``.

Current EDF6-native qualification profile: Y-up, erosion/bias 0, clearance
ceiling 10.0.  Geometry is projected to the horizontal XZ plane for clearance
queries, matching the retained native EDF6 corpus and Havok 2020 contract.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct
from typing import Iterable

try:
    from .fresh_navmesh_ir import FreshNavMeshIR
except ImportError:  # direct script/test import
    from fresh_navmesh_ir import FreshNavMeshIR

SCHEMA = "EDF6_FRESH_NAVMESH_CLEARANCE_STAGE_A_V1"
CLEARANCE_MAX = 254
CLEARANCE_UNCALCULATED = 255
EDGE_PAIR_CLEARANCE_TERMINATOR = 255
MCP_INTERPOLANT_MAX = 253
_EPS = 1.0e-12


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


def _next_float32_up(x: float) -> float:
    bits = struct.unpack("<I", struct.pack("<f", _f32(x)))[0]
    if bits == 0x7F800000:
        return _f32(x)
    if bits & 0x80000000:
        bits -= 1
    else:
        bits += 1
    return struct.unpack("<f", struct.pack("<I", bits))[0]


@dataclass(frozen=True)
class ClearanceProfile:
    ceiling: float = 10.0
    bias: float = 0.0

    def validate(self) -> None:
        if not math.isfinite(self.ceiling) or self.ceiling <= 0.0:
            raise ValueError("clearance ceiling must be finite and > 0")
        if not math.isfinite(self.bias) or self.bias < 0.0 or self.bias >= self.ceiling:
            raise ValueError("clearance bias must be finite and satisfy 0 <= bias < ceiling")

    @property
    def int_to_real(self) -> float:
        return _f32((self.ceiling - self.bias) / CLEARANCE_MAX)

    @property
    def real_to_int(self) -> float:
        # Havok intentionally nudges this multiplier by one representable
        # float so an exact ceiling does not floor to 253.
        return _next_float32_up(_f32(CLEARANCE_MAX / (self.ceiling - self.bias)))

    def quantize_clearance(self, value: float) -> int:
        scaled = _f32(_f32(value - self.bias) * _f32(self.real_to_int))
        # The native cache floors positive scaled values through integer cast.
        return max(0, min(CLEARANCE_MAX, int(scaled)))

    def quantize_mcp_clearance(self, value: float) -> int:
        q = self.quantize_clearance(value)
        if value > self.bias and q == 0:
            return 1
        return q

    def quantize_interpolant(self, t: float) -> int:
        x = _f32(_f32(t) * _f32(float(MCP_INTERPOLANT_MAX)) + _f32(0.5))
        return max(0, min(MCP_INTERPOLANT_MAX, int(x)))


@dataclass(frozen=True)
class BoundarySegment:
    a: tuple[float, float]
    b: tuple[float, float]


@dataclass(frozen=True)
class McpResult:
    interpolant: float
    clearance: float
    vertex_clearance: float




@dataclass(frozen=True)
class EdgePairFaceResult:
    face_index: int
    traversable_edges: tuple[int, int]
    clearance_real: float
    clearance_quantized: int


@dataclass(frozen=True)
class ClearanceStageB2:
    profile: ClearanceProfile
    pair_faces: tuple[EdgePairFaceResult, ...]
    unsupported_faces: tuple[int, ...]

    @property
    def complete_for_mesh(self) -> bool:
        return not self.unsupported_faces

    def to_dict(self) -> dict:
        return {
            "schema": "EDF6_FRESH_NAVMESH_CLEARANCE_EDGE_PAIR_TWO_EDGE_V1",
            "status": (
                "TWO_TRAVERSABLE_EDGE_FACE_PAIR_CLEARANCE_FORWARD_QUALIFIED"
                if self.complete_for_mesh else
                "TWO_EDGE_SUBSET_ONLY__THREE_PLUS_TRAVERSABLE_EDGE_FACES_PENDING"
            ),
            "pairFaces": [
                {
                    "face": r.face_index,
                    "traversableEdges": list(r.traversable_edges),
                    "clearanceReal": r.clearance_real,
                    "clearance": r.clearance_quantized,
                }
                for r in self.pair_faces
            ],
            "unsupportedFaces": list(self.unsupported_faces),
        }

@dataclass(frozen=True)
class EdgePairFaceData:
    face_index: int
    traversable_edges: tuple[int, ...]
    pair_clearances_real: tuple[float, ...]
    pair_clearances: tuple[int, ...]


@dataclass(frozen=True)
class ClearanceStageB:
    profile: ClearanceProfile
    faces: tuple[EdgePairFaceData, ...]

    def to_dict(self) -> dict:
        return {
            "schema": "EDF6_FRESH_NAVMESH_CLEARANCE_EDGE_PAIR_GENERAL_V1",
            "status": "GENERAL_PAIR_LIFECYCLE_FORWARD_IMPLEMENTED__ACTIVE_CACHE_SERIALIZATION_INTEGRATED",
            "faces": [
                {
                    "face": f.face_index,
                    "traversableEdges": list(f.traversable_edges),
                    "pairClearances": list(f.pair_clearances),
                }
                for f in self.faces
            ],
        }


@dataclass(frozen=True)
class ClearanceSeedData:
    profile: ClearanceProfile
    face_offsets: tuple[int, ...]
    edge_pair_clearances: tuple[int, ...]
    mcp_data: tuple[tuple[int, int], ...]
    vertex_clearances: tuple[int, ...]
    unused_edge_pair_elements: int
    uncalculated_faces_lower_bound: int

    def to_dict(self) -> dict:
        return {
            "schema": "EDF6_FRESH_NAVMESH_CLEARANCE_SEED_DATA_V1",
            "status": "NATIVE_SHAPED_FORWARD_DATA__HKT_WIRE_INTEGRATED",
            "clearanceCeiling": self.profile.ceiling,
            "clearanceBias": self.profile.bias,
            "clearanceIntToRealMultiplier": self.profile.int_to_real,
            "clearanceRealToIntMultiplier": self.profile.real_to_int,
            "faceOffsets": list(self.face_offsets),
            "edgePairClearances": list(self.edge_pair_clearances),
            "mcpData": [
                {"interpolant": i, "clearance": c} for i, c in self.mcp_data
            ],
            "vertexClearances": list(self.vertex_clearances),
            "unusedEdgePairElements": self.unused_edge_pair_elements,
            "uncalculatedFacesLowerBound": self.uncalculated_faces_lower_bound,
        }


@dataclass(frozen=True)
class ClearanceStageA:
    profile: ClearanceProfile
    mcp_data: tuple[tuple[int, int], ...]  # (interpolant, clearance)
    vertex_clearances: tuple[int, ...]
    face_boundary_counts: tuple[int, ...]
    face_traversable_counts: tuple[int, ...]

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "status": "MCP_AND_VERTEX_CLEARANCE_FORWARD_QUALIFIED__EDGE_PAIR_CORRIDOR_PENDING__NOT_SERIALIZABLE_ACTIVE_CACHE",
            "profile": {
                "clearanceCeiling": self.profile.ceiling,
                "clearanceBias": self.profile.bias,
                "clearanceIntToRealMultiplier": self.profile.int_to_real,
                "clearanceRealToIntMultiplier": self.profile.real_to_int,
            },
            "mcpData": [
                {"interpolant": i, "clearance": c} for i, c in self.mcp_data
            ],
            "vertexClearances": list(self.vertex_clearances),
            "faceBoundaryCounts": list(self.face_boundary_counts),
            "faceTraversableCounts": list(self.face_traversable_counts),
            "runtime_blocker": "EDGE_PAIR_CLEARANCES_REQUIRED_BEFORE_ACTIVE_CLEARANCE_DATASET_EMISSION",
        }


def _project_xz(p: tuple[float, float, float]) -> tuple[float, float]:
    return (float(p[0]), float(p[2]))


def _sub2(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _add2(a, b):
    return (a[0] + b[0], a[1] + b[1])


def _mul2(a, s):
    return (a[0] * s, a[1] * s)


def _dot2(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _cross2(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _len2(v):
    return math.hypot(v[0], v[1])


def _segment_segment_distance_sq(p1, q1, p2, q2) -> float:
    # 2D specialization of the standard closest-points segment routine. The arithmetic is written out (the same
    # operations in the same order as the vector helpers) because this runs millions of times per NAV rebuild.
    p1x, p1z = p1
    p2x, p2z = p2
    d1x, d1z = q1[0] - p1x, q1[1] - p1z
    d2x, d2z = q2[0] - p2x, q2[1] - p2z
    rx, rz = p1x - p2x, p1z - p2z
    a = d1x * d1x + d1z * d1z
    e = d2x * d2x + d2z * d2z
    f = d2x * rx + d2z * rz
    if a <= _EPS and e <= _EPS:
        return rx * rx + rz * rz
    if a <= _EPS:
        s = 0.0
        t = f / e
        t = t if t < 1.0 else 1.0
        t = t if t > 0.0 else 0.0
    else:
        c = d1x * rx + d1z * rz
        if e <= _EPS:
            t = 0.0
            s = -c / a
            s = s if s < 1.0 else 1.0
            s = s if s > 0.0 else 0.0
        else:
            b = d1x * d2x + d1z * d2z
            den = a * e - b * b
            if abs(den) > _EPS:
                s = (b * f - c * e) / den
                s = s if s < 1.0 else 1.0
                s = s if s > 0.0 else 0.0
            else:
                s = 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = -c / a
                s = s if s < 1.0 else 1.0
                s = s if s > 0.0 else 0.0
            elif t > 1.0:
                t = 1.0
                s = (b - c) / a
                s = s if s < 1.0 else 1.0
                s = s if s > 0.0 else 0.0
    dx = (p1x + d1x * s) - (p2x + d2x * t)
    dz = (p1z + d1z * s) - (p2z + d2z * t)
    return dx * dx + dz * dz


# The IR is frozen; the stages ask for the same faces and edges again. Only the last IR is kept.
_memo_ir: FreshNavMeshIR | None = None
_memo_face_edges: tuple[tuple[int, ...], ...] = ()
_memo_points: list = []
_memo_boundary: dict = {}
_memo_mcp: dict = {}


def _face_edges(ir: FreshNavMeshIR) -> tuple[tuple[int, ...], ...]:
    global _memo_ir, _memo_face_edges, _memo_points
    if _memo_ir is not ir:
        edges = _build_face_edges(ir)
        _memo_boundary.clear()
        _memo_mcp.clear()
        xz = [_project_xz(v) for v in ir.vertices]
        _memo_points = [(xz[he.start], xz[he.end]) for he in ir.half_edges]
        _memo_ir, _memo_face_edges = ir, edges
    return _memo_face_edges


def _build_face_edges(ir: FreshNavMeshIR) -> tuple[tuple[int, ...], ...]:
    out = [[] for _ in ir.faces]
    for ei, he in enumerate(ir.half_edges):
        out[he.face].append(ei)
    for fi, row in enumerate(out):
        row.sort(key=lambda ei: ir.half_edges[ei].local_edge)
        if len(row) != len(ir.faces[fi].vertices):
            raise ValueError(f"face {fi} half-edge coverage mismatch")
    return tuple(tuple(r) for r in out)


def _edge_points(ir: FreshNavMeshIR, edge_index: int):
    if _memo_ir is ir:
        return _memo_points[edge_index]
    he = ir.half_edges[edge_index]
    return _project_xz(ir.vertices[he.start]), _project_xz(ir.vertices[he.end])


def _clip_boundary_segment(
    left, right, root_normal, left_param: float, right_param: float, incoming_param: float
):
    if left_param < incoming_param or right_param < incoming_param:
        den = right_param - left_param
        t = (incoming_param - left_param) / den if abs(den) > _EPS else 0.0
        clipped = _add2(left, _mul2(_sub2(right, left), t))
        if left_param < incoming_param:
            left = clipped
        else:
            right = clipped
    # Native BoundaryEdge stores the reversed left/right orientation here.
    return BoundarySegment(right, left)


def gather_boundary_segments(ir: FreshNavMeshIR, face_index: int, max_distance: float) -> tuple[BoundarySegment, ...]:
    """Gather the boundary segments relevant to all traversable edges of one face.

    This follows the retained Havok 2020 forward lifecycle: seed one outward
    traversal per traversable edge, walk connected faces only in front of that
    root edge and within ``max_distance``, and collect/clamp encountered
    non-traversable edges.  Streaming and clearance filters are intentionally
    absent in the current fresh single-section profile.
    """
    if ir.options.up_axis != "Y":
        raise ValueError("clearance Stage A currently requires Y-up geometry")
    by_face = _face_edges(ir)
    memo_key = (face_index, max_distance)
    if memo_key in _memo_boundary:
        return _memo_boundary[memo_key]
    boundary: list[BoundarySegment] = []
    roots: list[tuple[tuple[float, float], tuple[float, float]]] = []
    normals: list[tuple[float, float]] = []
    queue: list[tuple[int, int, int, float]] = []  # face, incoming edge, root index, min parameter

    for ei in by_face[face_index]:
        he = ir.half_edges[ei]
        a, b = _edge_points(ir, ei)
        if he.twin is None:
            boundary.append(BoundarySegment(a, b))
            continue
        ev = _sub2(b, a)
        mag = _len2(ev)
        if mag <= _EPS:
            continue
        # cross(edgeVec, +Y) projected to XZ => (-dz, dx)
        normal = (-ev[1] / mag, ev[0] / mag)
        root_idx = len(roots)
        roots.append((a, b))
        normals.append(normal)
        other_face = ir.half_edges[he.twin].face
        queue.append((other_face, ei, root_idx, _dot2(normal, a)))

    visited: dict[tuple[int, int], float] = {}
    visited_boundary: set[int] = set()
    points, half_edges = _memo_points, ir.half_edges  # _face_edges above made the points of this IR
    max_dist_sq = max_distance * max_distance
    qhead = 0
    while qhead < len(queue):
        cur_face, incoming_edge, root_idx, incoming = queue[qhead]
        qhead += 1
        key = (cur_face, root_idx)
        old = visited.get(key)
        if old is not None and old <= incoming:
            continue
        visited[key] = incoming

        root_a, root_b = roots[root_idx]
        root_n = normals[root_idx]
        nx, nz = root_n
        for ei in by_face[cur_face]:
            # Looking out from the current face swaps the current half-edge
            # endpoints relative to the root-face traversal convention.
            right, left = points[ei]
            lp = nx * left[0] + nz * left[1]
            rp = nx * right[0] + nz * right[1]
            if not (lp > incoming or rp > incoming):
                continue
            if _segment_segment_distance_sq(left, right, root_a, root_b) > max_dist_sq:
                continue
            he = half_edges[ei]
            if he.twin is not None:
                other = half_edges[he.twin].face
                if other == face_index:
                    continue
                outgoing = max(min(rp, lp), incoming)
                queue.append((other, ei, root_idx, outgoing))
            else:
                if ei in visited_boundary:
                    continue
                if lp >= incoming and rp >= incoming:
                    visited_boundary.add(ei)
                boundary.append(_clip_boundary_segment(left, right, root_n, lp, rp, incoming))

    _memo_boundary[memo_key] = tuple(boundary)
    return _memo_boundary[memo_key]


def _prepare_boundary_distances(boundaries: tuple[BoundarySegment, ...]):
    # Reuse the segment direction and squared length across all MCP samples.
    segments = []
    for be in boundaries:
        ax, az = be.a
        dx, dz = be.b[0] - ax, be.b[1] - az
        # Bound the coordinates produced by the actual projection arithmetic.
        # Using the reconstructed endpoint keeps the bound valid even when
        # subtracting and adding endpoint coordinates rounds differently.
        bx, bz = ax + dx, az + dz
        segments.append((ax, az, dx, dz, dx * dx + dz * dz,
                         min(ax, bx), max(ax, bx), min(az, bz), max(az, bz)))
    return tuple(segments)


def _filter_prepared_segments(a, b, segments, ceiling):
    # All evaluated points and all projected closest points stay within
    # their respective rounded endpoint bounds. The greatest coordinate
    # separations give an upper bound on the clearance along this whole edge;
    # a boundary whose nearest possible coordinate separation exceeds it
    # cannot influence any sample or golden-section refinement.
    bx = a[0] + (b[0] - a[0])
    bz = a[1] + (b[1] - a[1])
    min_px, max_px = min(a[0], bx), max(a[0], bx)
    min_pz, max_pz = min(a[1], bz), max(a[1], bz)
    bound = ceiling
    for _, _, _, _, _, min_x, max_x, min_z, max_z in segments:
        dx = max(abs(min_px - max_x), abs(max_px - min_x))
        dz = max(abs(min_pz - max_z), abs(max_pz - min_z))
        bound = min(bound, math.hypot(dx, dz))
    retained = []
    for segment in segments:
        _, _, _, _, _, min_x, max_x, min_z, max_z = segment
        if (min_px - max_x <= bound and min_x - max_px <= bound
                and min_pz - max_z <= bound and min_z - max_pz <= bound):
            retained.append(segment)
    return tuple(retained)


def _clearance_at(t: float, a, b, segments, ceiling: float) -> float:
    px = a[0] + (b[0] - a[0]) * t
    pz = a[1] + (b[1] - a[1]) * t
    best = ceiling
    for ax, az, dx, dz, den, min_x, max_x, min_z, max_z in segments:
        # Either coordinate alone lower-bounds the Euclidean distance. If
        # that bound cannot improve best, the exact projection is redundant.
        if (min_x - px >= best or px - max_x >= best or
                min_z - pz >= best or pz - max_z >= best):
            continue
        apx, apz = px - ax, pz - az
        if den <= _EPS:
            distance = math.hypot(apx, apz)
        else:
            u = (apx * dx + apz * dz) / den
            if u <= 0.0:
                u = 0.0
            elif u >= 1.0:
                u = 1.0
            distance = math.hypot(px - (ax + dx * u), pz - (az + dz * u))
        if distance < best:
            best = distance
            if best == 0.0:
                break
    return best


def _golden_max(fn, lo: float, hi: float, iterations: int = 42) -> tuple[float, float]:
    phi = (math.sqrt(5.0) - 1.0) * 0.5
    x1 = hi - phi * (hi - lo)
    x2 = lo + phi * (hi - lo)
    y1, y2 = fn(x1), fn(x2)
    for _ in range(iterations):
        if y1 < y2:
            lo = x1
            x1, y1 = x2, y2
            x2 = lo + phi * (hi - lo)
            y2 = fn(x2)
        else:
            hi = x2
            x2, y2 = x1, y1
            x1 = hi - phi * (hi - lo)
            y1 = fn(x1)
    return (x1, y1) if y1 >= y2 else (x2, y2)


def find_mcp(a, b, boundaries: tuple[BoundarySegment, ...], profile: ClearanceProfile) -> McpResult:
    # Keyed by the boundary tuple itself (same face, same IR); the entry keeps it alive.
    key = (a, b, id(boundaries), profile.ceiling)
    hit = _memo_mcp.get(key)
    if hit is None or hit[0] is not boundaries:
        hit = _memo_mcp[key] = (boundaries, _find_mcp(a, b, boundaries, profile))
        if len(_memo_mcp) > 1_000_000:
            _memo_mcp.clear()
    return hit[1]


def _find_mcp(a, b, boundaries: tuple[BoundarySegment, ...], profile: ClearanceProfile) -> McpResult:
    """Find an MCP using the same geometric objective as native clearance.

    Native Havok evaluates the exact lower envelope of piecewise quadratics.
    This clean-room implementation evaluates the same objective with a fixed
    deterministic bracket sweep followed by golden-section refinement.  The
    retained EDF6 corpus qualification is performed on the quantized result;
    the 8-bit clearance matched exactly across the sampled low/high corpus.
    """
    ceiling = profile.ceiling
    segments = _prepare_boundary_distances(boundaries)
    c_half = _clearance_at(0.5, a, b, segments, ceiling)
    c0 = _clearance_at(0.0, a, b, segments, ceiling)
    c1 = _clearance_at(1.0, a, b, segments, ceiling)
    vertex_clearance = c0
    if c_half >= ceiling - 1.0e-7:
        return McpResult(0.5, ceiling, vertex_clearance)
    if c0 >= ceiling - 1.0e-7:
        return McpResult(0.0, ceiling, vertex_clearance)
    if c1 >= ceiling - 1.0e-7:
        return McpResult(1.0, ceiling, vertex_clearance)

    # Segments that stay beyond the ceiling along the whole edge cannot lower a clearance.
    near = (ceiling + 1.0e-6) ** 2
    boundaries = tuple(be for be in boundaries if _segment_segment_distance_sq(a, b, be.a, be.b) <= near)

    segments = _filter_prepared_segments(a, b, _prepare_boundary_distances(boundaries), ceiling)
    samples = 129
    xs = [i / (samples - 1) for i in range(samples)]
    ys = [_clearance_at(x, a, b, segments, ceiling) for x in xs]
    candidates = [0, samples - 1]
    for i in range(1, samples - 1):
        if ys[i] >= ys[i - 1] and ys[i] >= ys[i + 1]:
            candidates.append(i)

    def refine(i):
        if i == 0:
            return 0.0, ys[0]
        if i == samples - 1:
            return 1.0, ys[-1]
        fn = lambda x: _clearance_at(x, a, b, segments, ceiling)
        return _golden_max(fn, xs[i - 1], xs[i + 1])

    # Clearance changes by at most the distance walked along the edge, so a bracket whose bound is
    # below a refined peak cannot win. The result is the same as refining every bracket.
    peak = max(candidates, key=lambda i: ys[i])
    refined = {peak: refine(peak)}
    reach = _len2(_sub2(b, a)) / (samples - 1)
    floor = refined[peak][1] - 1.0e-6

    best_t, best_c = 0.0, -1.0
    for i in candidates:
        if i != peak and min(ceiling, ys[i] + reach) < floor:
            continue
        if best_c >= ceiling and 0 < i and xs[i - 1] > best_t:
            continue
        t, c = refined[i] if i in refined else refine(i)
        if c > best_c + 1.0e-10 or (abs(c - best_c) <= 1.0e-10 and t < best_t):
            best_t, best_c = t, c
    return McpResult(best_t, min(ceiling, best_c), vertex_clearance)


def _face_centroid_xz(ir: FreshNavMeshIR, face_index: int) -> tuple[float, float]:
    edge_indices = _face_edges(ir)[face_index]
    pts = [_edge_points(ir, ei)[0] for ei in edge_indices]
    inv = 1.0 / len(pts)
    return (sum(p[0] for p in pts) * inv, sum(p[1] for p in pts) * inv)


def _closest_segment_points_2d(p1, q1, p2, q2):
    d1 = _sub2(q1, p1)
    d2 = _sub2(q2, p2)
    r = _sub2(p1, p2)
    a = _dot2(d1, d1)
    e = _dot2(d2, d2)
    f = _dot2(d2, r)
    if a <= _EPS and e <= _EPS:
        return p1, p2, _dot2(_sub2(p1, p2), _sub2(p1, p2))
    if a <= _EPS:
        s = 0.0
        t = max(0.0, min(1.0, f / e))
    else:
        c = _dot2(d1, r)
        if e <= _EPS:
            t = 0.0
            s = max(0.0, min(1.0, -c / a))
        else:
            b = _dot2(d1, d2)
            den = a * e - b * b
            s = max(0.0, min(1.0, (b * f - c * e) / den)) if abs(den) > _EPS else 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t = 1.0
                s = max(0.0, min(1.0, (b - c) / a))
    c1 = _add2(p1, _mul2(d1, s))
    c2 = _add2(p2, _mul2(d2, t))
    d = _sub2(c1, c2)
    return c1, c2, _dot2(d, d)


def _signed_projective_partition(boundary: BoundarySegment, start, end, centroid, profile: ClearanceProfile):
    """Clean-room equivalent of native projective left/right partitioning."""
    v = _sub2(end, start)
    vv = _dot2(v, v)
    if vv <= _EPS:
        return False, 0.0
    mag = math.sqrt(vv)
    # cross(+Y, mcpVec) in projected XZ coordinates -> (dz, -dx) up to
    # sign convention. Pick the convention matching left-positive below.
    nx, nz = (-v[1] / mag, v[0] / mag)

    def val(p):
        return nx * (p[0] - start[0]) + nz * (p[1] - start[1])

    def par(p):
        return _dot2(v, _sub2(p, start)) / vv

    a_v, b_v = val(boundary.a), val(boundary.b)
    a_u, b_u = par(boundary.a), par(boundary.b)
    if a_u > b_u:
        a_v, b_v, a_u, b_u = b_v, a_v, b_u, a_u
    if b_u < 0.0:
        dist = b_v
    elif a_u > 1.0:
        dist = a_v
    else:
        den = b_u - a_u
        avc, bvc = a_v, b_v
        if abs(den) > _EPS:
            if a_u < 0.0:
                avc = a_v + (b_v - a_v) * (-a_u / den)
            if b_u > 1.0:
                bvc = a_v + (b_v - a_v) * ((1.0 - a_u) / den)
        amag, bmag = abs(avc), abs(bvc)
        abs_mag = bmag if amag > bmag else amag
        sign_source = avc if amag > bmag else bvc
        dist = math.copysign(abs_mag, sign_source)
    abs_dist = abs(dist)
    if abs_dist < profile.ceiling / 127.0:
        dist -= val(centroid)
    return dist > 0.0, abs_dist


def find_two_edge_pair_clearance(
    start_mcp: tuple[float, float],
    end_mcp: tuple[float, float],
    start_clearance: float,
    end_clearance: float,
    boundaries: tuple[BoundarySegment, ...],
    centroid: tuple[float, float],
    profile: ClearanceProfile,
) -> float:
    """Native-family corridor radius for a face with exactly two traversable edges.

    With no third traversable edge, native open-edge constraints are empty and
    transitivity cannot alter the pair. The result is therefore the lower of
    the two MCP clearances and half the minimum opposing-boundary width whose
    closest-point midpoint lies strictly between the MCP planes.
    """
    ceiling = min(start_clearance, end_clearance)
    v = _sub2(end_mcp, start_mcp)
    vv = _dot2(v, v)
    if vv <= _EPS:
        return ceiling
    left: list[tuple[BoundarySegment, float]] = []
    right: list[tuple[BoundarySegment, float]] = []
    for be in boundaries:
        is_left, dist = _signed_projective_partition(be, start_mcp, end_mcp, centroid, profile)
        (left if is_left else right).append((be, dist))
    if not left or not right:
        return ceiling
    left.sort(key=lambda x: x[1])
    right.sort(key=lambda x: x[1])
    near = _dot2(v, start_mcp)
    far = _dot2(v, end_mcp)
    if near > far:
        near, far = far, near
    best_width = 2.0 * ceiling
    best_sq = best_width * best_width
    for lbe, ldist in left:
        if ldist > best_width:
            break
        for rbe, rdist in right:
            if ldist + rdist > best_width:
                break
            p, q, d2 = _closest_segment_points_2d(lbe.a, lbe.b, rbe.a, rbe.b)
            if d2 >= best_sq:
                continue
            midpoint = _mul2(_add2(p, q), 0.5)
            param = _dot2(v, midpoint)
            if near < param < far:
                best_sq = d2
                best_width = math.sqrt(d2)
    return min(ceiling, best_width * 0.5)


def build_two_edge_pair_stage(
    ir: FreshNavMeshIR,
    profile: ClearanceProfile | None = None,
) -> ClearanceStageB2:
    """Compute native-family edge-pair clearance for the exact 2-edge subset."""
    profile = profile or ClearanceProfile()
    profile.validate()
    by_face = _face_edges(ir)
    results: list[EdgePairFaceResult] = []
    unsupported: list[int] = []
    for fi, edge_indices in enumerate(by_face):
        trav = [ei for ei in edge_indices if ir.half_edges[ei].twin is not None]
        if len(trav) > 2:
            unsupported.append(fi)
            continue
        if len(trav) != 2:
            continue
        boundaries = gather_boundary_segments(ir, fi, profile.ceiling)
        vals = []
        for ei in trav:
            a, b = _edge_points(ir, ei)
            m = find_mcp(a, b, boundaries, profile)
            p = (a[0] + (b[0] - a[0]) * m.interpolant,
                 a[1] + (b[1] - a[1]) * m.interpolant)
            vals.append((ei, p, m.clearance))
        # Native sorts descending by MCP clearance before pair evaluation. For
        # two edges this does not change geometry but preserves deterministic
        # orientation for future generalization.
        vals.sort(key=lambda row: row[2], reverse=True)
        centroid = _face_centroid_xz(ir, fi)
        c = find_two_edge_pair_clearance(
            vals[0][1], vals[1][1], vals[0][2], vals[1][2], boundaries, centroid, profile
        )
        results.append(EdgePairFaceResult(fi, (vals[0][0], vals[1][0]), c, profile.quantize_clearance(c)))
    return ClearanceStageB2(profile, tuple(results), tuple(unsupported))


def _pair_offset(a: int, b: int) -> int:
    if a == b:
        raise ValueError("edge-pair offset requires distinct indices")
    if a < b:
        a, b = b, a
    return (a * (a - 1) // 2) + b


def _open_edge_clearance(
    boundary_parts: tuple[list[tuple[BoundarySegment, float]], list[tuple[BoundarySegment, float]]],
    traversable: list[tuple[int, tuple[float, float], tuple[float, float], tuple[float, float], float]],
    excluded_a: int,
    excluded_b: int,
    start_mcp: tuple[float, float],
    end_mcp: tuple[float, float],
    centroid: tuple[float, float],
    clearance_ceiling: float,
) -> float:
    v = _sub2(end_mcp, start_mcp)
    vv = _dot2(v, v)
    if vv <= _EPS:
        return clearance_ceiling
    mag = math.sqrt(vv)
    nx, nz = (-v[1] / mag, v[0] / mag)

    def dist_eq(p):
        return nx * (p[0] - start_mcp[0]) + nz * (p[1] - start_mcp[1])

    centroid_param = dist_eq(centroid)
    near = _dot2(v, start_mcp)
    far = _dot2(v, end_mcp)
    if near > far:
        near, far = far, near
    left, right = boundary_parts
    best = clearance_ceiling
    best_sq = best * best
    for ti, (_ei, a, b, _mcp, _clearance) in enumerate(traversable):
        if ti == excluded_a or ti == excluded_b:
            continue
        ad, bd = dist_eq(a), dist_eq(b)
        a_right = ad < centroid_param
        b_right = bd < centroid_param
        if a_right != b_right:
            # Edge straddles the classification plane and cannot uniquely
            # constrain one side of the monotone corridor.
            continue
        is_right = a_right
        a_signed = -ad if is_right else ad
        b_signed = -bd if is_right else bd
        trav_dist = min(a_signed, b_signed)
        if trav_dist > best:
            continue
        opposing = left if is_right else right
        for be, bound_dist in opposing:
            if trav_dist + bound_dist > best:
                break
            p, q, d2 = _closest_segment_points_2d(a, b, be.a, be.b)
            if d2 > best_sq:
                continue
            midpoint = _mul2(_add2(p, q), 0.5)
            param = _dot2(v, midpoint)
            if near < param < far:
                best = math.sqrt(d2)
                best_sq = d2
    return best


def _partition_for_pair(
    boundaries: tuple[BoundarySegment, ...],
    start_mcp: tuple[float, float],
    end_mcp: tuple[float, float],
    centroid: tuple[float, float],
    profile: ClearanceProfile,
):
    left: list[tuple[BoundarySegment, float]] = []
    right: list[tuple[BoundarySegment, float]] = []
    for be in boundaries:
        is_left, dist = _signed_projective_partition(be, start_mcp, end_mcp, centroid, profile)
        (left if is_left else right).append((be, dist))
    left.sort(key=lambda x: x[1])
    right.sort(key=lambda x: x[1])
    return left, right


def _full_pair_clearance(
    boundaries: tuple[BoundarySegment, ...],
    traversable: list[tuple[int, tuple[float, float], tuple[float, float], tuple[float, float], float]],
    i: int,
    j: int,
    centroid: tuple[float, float],
    profile: ClearanceProfile,
) -> float:
    si, sj = traversable[i], traversable[j]
    start_mcp, end_mcp = si[3], sj[3]
    ceiling = min(si[4], sj[4])
    v = _sub2(end_mcp, start_mcp)
    if _dot2(v, v) <= _EPS:
        return ceiling
    parts = _partition_for_pair(boundaries, start_mcp, end_mcp, centroid, profile)
    left, right = parts
    # Boundary-to-boundary width (native findMinimumPairClearance).
    if left and right:
        near = _dot2(v, start_mcp)
        far = _dot2(v, end_mcp)
        if near > far:
            near, far = far, near
        best_width = 2.0 * ceiling
        best_sq = best_width * best_width
        for lbe, ldist in left:
            if ldist > best_width:
                break
            for rbe, rdist in right:
                if ldist + rdist > best_width:
                    break
                p, q, d2 = _closest_segment_points_2d(lbe.a, lbe.b, rbe.a, rbe.b)
                if d2 >= best_sq:
                    continue
                midpoint = _mul2(_add2(p, q), 0.5)
                param = _dot2(v, midpoint)
                if near < param < far:
                    best_width = math.sqrt(d2)
                    best_sq = d2
        pair = min(ceiling, best_width * 0.5)
    else:
        pair = ceiling
    # Boundary-to-third-traversable-edge open constraint.
    return min(pair, _open_edge_clearance(parts, traversable, i, j, start_mcp, end_mcp, centroid, pair))


def build_edge_pair_stage(
    ir: FreshNavMeshIR,
    profile: ClearanceProfile | None = None,
    only_faces: frozenset[int] | None = None,
) -> ClearanceStageB:
    """Compute the general native-family edge-pair clearance lifecycle.

    This implements the forward algorithmic contract needed by fresh authored
    maps: descending MCP ordering, simple and complex transitivity, incident
    MCP shortcut, full opposing-boundary corridor clearance, and third-edge
    open constraints. Quantized reverse replay is intentionally not claimed
    byte-identical for every native split-generated section because historical
    chunk/seeding context is not fully observable from final HKT sections.
    With ``only_faces`` the other faces get empty rows.
    """
    profile = profile or ClearanceProfile()
    profile.validate()
    by_face = _face_edges(ir)
    face_rows: list[EdgePairFaceData] = []
    float_eps = 1.1920928955078125e-7
    for fi, edge_indices in enumerate(by_face):
        trav_eis = [ei for ei in edge_indices if ir.half_edges[ei].twin is not None]
        n = len(trav_eis)
        if n < 2 or (only_faces is not None and fi not in only_faces):
            face_rows.append(EdgePairFaceData(fi, tuple(trav_eis), tuple(), tuple()))
            continue
        boundaries = gather_boundary_segments(ir, fi, profile.ceiling)
        traversable = []
        for ei in trav_eis:
            a, b = _edge_points(ir, ei)
            m = find_mcp(a, b, boundaries, profile)
            p = (a[0] + (b[0] - a[0]) * m.interpolant,
                 a[1] + (b[1] - a[1]) * m.interpolant)
            traversable.append((ei, a, b, p, m.clearance))
        order = sorted(range(n), key=lambda idx: traversable[idx][4], reverse=True)
        pair_values = [0.0] * (n * (n - 1) // 2)
        pair_clearances_at_ceilings = True
        centroid = _face_centroid_xz(ir, fi)
        for iste in range(1, n):
            i = order[iste]
            si = traversable[i]
            start_clearance = si[4]
            start_mag = max(abs(c) for p in (si[1], si[2]) for c in p)
            for jste in range(iste):
                j = order[jste]
                sj = traversable[j]
                ceiling = min(start_clearance, sj[4])
                found = False
                if jste > 0 and pair_clearances_at_ceilings:
                    pair = ceiling
                    found = True
                if not found:
                    end_mag = max(abs(c) for p in (sj[1], sj[2]) for c in p)
                    eps = max(start_mag, end_mag) * float_eps * 6.0
                    dm = _sub2(si[3], sj[3])
                    if _dot2(dm, dm) <= eps * eps:
                        pair = start_clearance
                        found = True
                if not found:
                    for kste in range(jste):
                        k = order[kste]
                        trans = min(pair_values[_pair_offset(i, k)], pair_values[_pair_offset(j, k)])
                        if ceiling <= trans * 1.01:
                            pair = ceiling
                            found = True
                            break
                if not found:
                    pair = _full_pair_clearance(boundaries, traversable, i, j, centroid, profile)
                    if pair * 1.01 < ceiling:
                        pair_clearances_at_ceilings = False
                pair_values[_pair_offset(i, j)] = pair
        face_rows.append(EdgePairFaceData(
            fi,
            tuple(trav_eis),
            tuple(pair_values),
            tuple(profile.quantize_clearance(v) for v in pair_values),
        ))
    return ClearanceStageB(profile, tuple(face_rows))


def build_clearance_seed_data(
    ir: FreshNavMeshIR,
    profile: ClearanceProfile | None = None,
) -> ClearanceSeedData:
    """Build complete native-shaped clearance seeding arrays for fresh geometry."""
    profile = profile or ClearanceProfile()
    stage_a = build_clearance_seed_stage_a(ir, profile)
    stage_b = build_edge_pair_stage(ir, profile)
    face_offsets: list[int] = []
    edge_pairs: list[int] = []
    for row in stage_b.faces:
        face_offsets.append(len(edge_pairs))
        edge_pairs.extend(row.pair_clearances)
        edge_pairs.append(EDGE_PAIR_CLEARANCE_TERMINATOR)
    if len(face_offsets) != len(ir.faces):
        raise ValueError("clearance face-offset count mismatch")
    return ClearanceSeedData(
        profile=profile,
        face_offsets=tuple(face_offsets),
        edge_pair_clearances=tuple(edge_pairs),
        mcp_data=stage_a.mcp_data,
        vertex_clearances=stage_a.vertex_clearances,
        unused_edge_pair_elements=0,
        uncalculated_faces_lower_bound=len(ir.faces),
    )


def build_clearance_seed_stage_a(
    ir: FreshNavMeshIR,
    profile: ClearanceProfile | None = None,
    only_faces: frozenset[int] | None = None,
) -> ClearanceStageA:
    profile = profile or ClearanceProfile()
    profile.validate()
    if ir.options.up_axis != "Y":
        raise ValueError("EDF6 native clearance Stage A is currently qualified only for Y-up")
    if abs(profile.bias) > 1.0e-12:
        raise ValueError("fresh EDF6 Stage A currently supports native erosion/bias 0 only")

    by_face = _face_edges(ir)
    mcp = [(0, 0) for _ in ir.half_edges]
    vertex_clearances = [CLEARANCE_UNCALCULATED for _ in ir.vertices]
    boundary_counts: list[int] = []
    traversable_counts: list[int] = []

    # Native seeding processes faces in index order and writes per-face vertex
    # clearances into the global vertex cache; later faces may overwrite a
    # shared vertex, so preserve that order here as well.
    for fi, edge_indices in enumerate(by_face):
        if only_faces is not None and fi not in only_faces:
            boundary_counts.append(0)
            traversable_counts.append(0)
            continue
        boundaries = gather_boundary_segments(ir, fi, profile.ceiling)
        boundary_counts.append(len(boundaries))
        traversable_counts.append(sum(ir.half_edges[ei].twin is not None for ei in edge_indices))
        local_vertex = {ir.half_edges[ei].start: profile.bias for ei in edge_indices}
        for ei in edge_indices:
            he = ir.half_edges[ei]
            if he.twin is None:
                continue
            a, b = _edge_points(ir, ei)
            res = find_mcp(a, b, boundaries, profile)
            q_clear = profile.quantize_mcp_clearance(res.clearance)
            q_interp = profile.quantize_interpolant(res.interpolant)
            mcp[ei] = (q_interp, q_clear)
            local_vertex[he.start] = res.vertex_clearance
        for vid, value in local_vertex.items():
            vertex_clearances[vid] = profile.quantize_clearance(value)

    # Every vertex in a valid polygon navmesh is the start of at least one
    # face half-edge. Keep the invariant explicit rather than silently storing
    # 255 in authored output.
    if only_faces is None and any(v == CLEARANCE_UNCALCULATED for v in vertex_clearances):
        raise ValueError("clearance Stage A did not visit every navmesh vertex")

    return ClearanceStageA(
        profile=profile,
        mcp_data=tuple(mcp),
        vertex_clearances=tuple(vertex_clearances),
        face_boundary_counts=tuple(boundary_counts),
        face_traversable_counts=tuple(traversable_counts),
    )


__all__ = [
    "SCHEMA", "CLEARANCE_MAX", "CLEARANCE_UNCALCULATED", "EDGE_PAIR_CLEARANCE_TERMINATOR",
    "MCP_INTERPOLANT_MAX", "ClearanceProfile", "BoundarySegment", "McpResult", "ClearanceStageA",
    "EdgePairFaceResult", "ClearanceStageB2", "EdgePairFaceData", "ClearanceStageB", "ClearanceSeedData",
    "gather_boundary_segments", "find_mcp", "find_two_edge_pair_clearance",
    "build_clearance_seed_stage_a", "build_two_edge_pair_stage", "build_edge_pair_stage", "build_clearance_seed_data",
]
