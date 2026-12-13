#!/usr/bin/env python3
"""Source-owned fresh-navmesh authoring IR for EDF6 Map Tools research.

This module is intentionally *not* an HKT writer.  The maintained EDF5->EDF6
navmesh path already owns the modern HKT/NVMD migration contracts; fresh
navmesh authoring starts one layer earlier, where no source HKT exists.

The bounded V2 IR implemented here turns either explicit authored triangles
or explicit ordered convex-planar polygon loops into deterministic navmesh
topology:

    authored faces -> canonical vertices/faces -> half-edges/twins
    -> connected components -> face-centroid transition graph

It deliberately does not guess Havok generator products that are not yet
qualified for fresh authoring (agent-radius erosion, step/ledge treatment,
multi-tile streaming, active NVMD modifier baking or native-equivalent AI
query semantics).  Static-tree generation and a no-precomputed-clearance /
neutral-NVMD structural profile now exist in separate source-owned bridges.
Those boundaries are emitted as machine-readable capability/blocker metadata
so later work cannot silently treat structural
migration as a fresh bake.
"""
from __future__ import annotations

from dataclasses import dataclass
import argparse
import json
import math
from pathlib import Path
from typing import Iterable, Sequence

SCHEMA = "EDF6_FRESH_NAVMESH_IR_V2"
EPS = 1.0e-12


class FreshNavMeshError(ValueError):
    pass


def _finite3(v: Sequence[float]) -> tuple[float, float, float]:
    if len(v) != 3:
        raise FreshNavMeshError(f"vertex must contain 3 coordinates, got {len(v)}")
    out = tuple(float(x) for x in v)
    if not all(math.isfinite(x) for x in out):
        raise FreshNavMeshError(f"non-finite vertex: {v!r}")
    return out  # type: ignore[return-value]


def _sub(a, b):
    return (a[0]-b[0], a[1]-b[1], a[2]-b[2])


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _dot(a, b):
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]


def _length(v):
    return math.sqrt(_dot(v, v))


def _normalize(v):
    n = _length(v)
    if n <= EPS:
        raise FreshNavMeshError("zero-length vector")
    return (v[0]/n, v[1]/n, v[2]/n)


def _dist(a, b):
    return _length(_sub(a, b))


def _canonical_float(x: float) -> float:
    # Collapse signed zero; keep authored numeric precision otherwise.
    return 0.0 if x == 0.0 else float(x)


@dataclass(frozen=True)
class BakeOptions:
    up_axis: str = "Y"
    max_slope_degrees: float = 90.0
    weld_tolerance: float = 1.0e-5
    min_triangle_area: float = 1.0e-8
    orient_walkable_up: bool = False
    max_step_height: float = 0.0

    def validate(self) -> None:
        if self.up_axis not in {"X", "Y", "Z"}:
            raise FreshNavMeshError("up_axis must be X, Y or Z")
        if not (0.0 <= self.max_slope_degrees <= 90.0):
            raise FreshNavMeshError("max_slope_degrees must be in [0, 90]")
        if not (self.weld_tolerance > 0.0 and math.isfinite(self.weld_tolerance)):
            raise FreshNavMeshError("weld_tolerance must be finite and > 0")
        if not (self.min_triangle_area > 0.0 and math.isfinite(self.min_triangle_area)):
            raise FreshNavMeshError("min_triangle_area must be finite and > 0")
        if not (self.max_step_height >= 0.0 and math.isfinite(self.max_step_height)):
            raise FreshNavMeshError("max_step_height must be finite and >= 0")

    @property
    def up(self) -> tuple[float, float, float]:
        return {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}[self.up_axis]


@dataclass(frozen=True)
class Face:
    vertices: tuple[int, ...]
    normal: tuple[float, float, float]
    centroid: tuple[float, float, float]
    aabb_min: tuple[float, float, float]
    aabb_max: tuple[float, float, float]
    slope_degrees: float


@dataclass(frozen=True)
class HalfEdge:
    face: int
    local_edge: int
    start: int
    end: int
    twin: int | None
    twin_kind: str | None = None


@dataclass(frozen=True)
class GraphConnection:
    source_face: int
    target_face: int
    via_half_edge: int
    cost: float


@dataclass(frozen=True)
class FreshNavMeshIR:
    vertices: tuple[tuple[float, float, float], ...]
    faces: tuple[Face, ...]
    half_edges: tuple[HalfEdge, ...]
    components: tuple[tuple[int, ...], ...]
    graph_connections: tuple[GraphConnection, ...]
    options: BakeOptions
    source_triangle_count: int
    rejected_slope_count: int
    rejected_orientation_count: int = 0
    source_face_count: int | None = None
    source_topology: str = "triangles"
    generation_source_vertices: tuple[tuple[float, float, float], ...] = ()
    generation_source_faces: tuple[tuple[int, ...], ...] = ()

    def validate(self) -> None:
        nv, nf, ne = len(self.vertices), len(self.faces), len(self.half_edges)
        expected_edges = sum(len(f.vertices) for f in self.faces)
        if ne != expected_edges:
            raise FreshNavMeshError(f"half-edge count {ne} != sum(face arity) {expected_edges}")
        if any(len(f.vertices) < 3 for f in self.faces):
            raise FreshNavMeshError("every face must have at least 3 vertices")
        seen_faces: set[int] = set()
        for ci, comp in enumerate(self.components):
            if not comp:
                raise FreshNavMeshError(f"empty component {ci}")
            for f in comp:
                if not 0 <= f < nf:
                    raise FreshNavMeshError(f"component face out of range: {f}")
                if f in seen_faces:
                    raise FreshNavMeshError(f"face {f} occurs in multiple components")
                seen_faces.add(f)
        if seen_faces != set(range(nf)):
            raise FreshNavMeshError("component partition does not cover every face")

        for i, he in enumerate(self.half_edges):
            if not (0 <= he.face < nf):
                raise FreshNavMeshError(f"bad half-edge owner at {i}")
            if not (0 <= he.local_edge < len(self.faces[he.face].vertices)):
                raise FreshNavMeshError(f"bad local-edge index at {i}")
            if not (0 <= he.start < nv and 0 <= he.end < nv) or he.start == he.end:
                raise FreshNavMeshError(f"bad half-edge vertices at {i}")
            if he.twin is None:
                if he.twin_kind is not None:
                    raise FreshNavMeshError(f"boundary half-edge {i} carries twin kind")
            else:
                if not 0 <= he.twin < ne or he.twin == i:
                    raise FreshNavMeshError(f"bad twin index at {i}")
                tw = self.half_edges[he.twin]
                if tw.twin != i or tw.twin_kind != he.twin_kind:
                    raise FreshNavMeshError(f"non-reciprocal twin metadata at {i}")
                if he.twin_kind == "manifold":
                    if (tw.start, tw.end) != (he.end, he.start):
                        raise FreshNavMeshError(f"non-reciprocal manifold twin geometry at {i}")
                elif he.twin_kind == "step_aligned":
                    if self.options.max_step_height <= 0.0:
                        raise FreshNavMeshError(f"step twin {i} exists while max_step_height is disabled")
                else:
                    raise FreshNavMeshError(f"unknown twin kind {he.twin_kind!r} at {i}")

        if self.generation_source_vertices or self.generation_source_faces:
            if not self.generation_source_vertices or not self.generation_source_faces:
                raise FreshNavMeshError("generation source geometry must contain both vertices and faces")
            gnv = len(self.generation_source_vertices)
            for fi, loop in enumerate(self.generation_source_faces):
                if len(loop) < 3 or any(not 0 <= vid < gnv for vid in loop):
                    raise FreshNavMeshError(f"invalid generation source face {fi}")

        expected_graph = {(i, he.twin) for i, he in enumerate(self.half_edges) if he.twin is not None}
        actual_graph = {(c.via_half_edge, self.half_edges[c.via_half_edge].twin) for c in self.graph_connections}
        if actual_graph != expected_graph:
            raise FreshNavMeshError("transition graph does not cover every internal half-edge exactly")

    def to_dict(self) -> dict:
        self.validate()
        blockers = {
            "agent_radius_erosion": "UNRESOLVED_NOT_APPLIED",
            "step_ledge_and_clearance_classification": "HORIZONTAL_STEP_V2_IMPLEMENTED__GENERAL_GAP_V2_CLEAN_COPLANAR_FULL_AND_PARTIAL_SPAN__LEDGE_AS_BOUNDARY_TOPOLOGY__ACTIVE_CLEARANCE_SEED_IMPLEMENTED_SEPARATE_HKT_TOOL__GAP_STEP_COMBINED_PENDING",
            "multi_tile_streaming_wire": "IMPLEMENTED_SEPARATE_EXPLICIT_TOOL__RUNTIME_UNQUALIFIED",
            "automatic_tile_partition": "SOURCE_OWNED_OUTDOOR_2X2_ADAPTIVE_LIFO_PARTITION_AND_CLIPPING_PIPELINE__4_7_13_E2E_PASS__RUNTIME_UNQUALIFIED",
            "target_static_tree_generation": "IMPLEMENTED_IN_HKT_BRIDGE__IR_ITSELF_NOT_SERIALIZER",
            "clearance_cache_seeding": "SOURCE_OWNED_NATIVE_SHAPED_ACTIVE_CACHE_IMPLEMENTED_SEPARATE_HKT_TOOL__NULL_PROFILE_RETAINED__RUNTIME_UNQUALIFIED",
            "fresh_nvmd_generation": "BOUNDED_NO_ACTIVE_MODIFIER_PROFILE_IMPLEMENTED_SEPARATE_TOOL__ACTIVE_MODIFIERS_UNRESOLVED",
            "target_cluster_graph_generation": "CLUSTER_PARTITION_AND_INTERNAL_GRAPH_COST_FORWARD_SEMANTICS_IMPLEMENTED_SEPARATE_TOOLS__HKHALF16_HKT_EMISSION__RUNTIME_UNQUALIFIED",
            "native_walkability_surface_classification": "HAVOK2020_SIMPLE_GEOMETRY_UPWARD_ORIENTATION_SOURCE_QUALIFIED__EDF6_NATIVE_STEEP_FACES_CORROBORATE__HORIZONTAL_STEP_V2__BOUNDED_GENERAL_GAP_V2_FULL_AND_PARTIAL_COPLANAR__LEDGE_BOUNDARY_TOPOLOGY__GAP_STEP_OPEN",
            "edf6_hkt_runtime_candidate": "OFFLINE_FORWARD_PIPELINE_AVAILABLE__GAP_STEP_AND_RUNTIME_AI_NOT_QUALIFIED",
            "edf6_ai_semantic_runtime": "PENDING",
        }
        return {
            "schema": SCHEMA,
            "status": "TOPOLOGY_CORE_OFFLINE_IR_ONLY",
            "coordinate_system": {"up_axis": self.options.up_axis},
            "bake_options": {
                "max_slope_degrees": self.options.max_slope_degrees,
                "weld_tolerance": self.options.weld_tolerance,
                "min_triangle_area": self.options.min_triangle_area,
                "orient_walkable_up": self.options.orient_walkable_up,
                "max_step_height": self.options.max_step_height,
            },
            "statistics": {
                "source_triangles": self.source_triangle_count,
                "source_faces": self.source_face_count if self.source_face_count is not None else self.source_triangle_count,
                "source_topology": self.source_topology,
                "walkable_faces": len(self.faces),
                "rejected_slope_faces": self.rejected_slope_count,
                "rejected_orientation_faces": self.rejected_orientation_count,
                "vertices": len(self.vertices),
                "half_edges": len(self.half_edges),
                "internal_half_edges": sum(e.twin is not None for e in self.half_edges),
                "boundary_half_edges": sum(e.twin is None for e in self.half_edges),
                "connected_components": len(self.components),
                "directed_graph_connections": len(self.graph_connections),
            },
            "generation_source_geometry": {
                "purpose": "ORIGINAL_FULL_GEOMETRY_FOR_GAP_LEDGE_BLOCKER_TESTS__NOT_HKT_FACE_PAYLOAD",
                "vertices": [list(v) for v in self.generation_source_vertices],
                "faces": [list(f) for f in self.generation_source_faces],
            },
            "vertices": [list(v) for v in self.vertices],
            "faces": [
                {
                    "vertices": list(f.vertices),
                    "normal": list(f.normal),
                    "centroid": list(f.centroid),
                    "aabb_min": list(f.aabb_min),
                    "aabb_max": list(f.aabb_max),
                    "slope_degrees": f.slope_degrees,
                }
                for f in self.faces
            ],
            "half_edges": [
                {"face": e.face, "local_edge": e.local_edge, "start": e.start, "end": e.end, "twin": e.twin, "twin_kind": e.twin_kind}
                for e in self.half_edges
            ],
            "components": [list(c) for c in self.components],
            "graph_connections": [
                {
                    "source_face": c.source_face,
                    "target_face": c.target_face,
                    "via_half_edge": c.via_half_edge,
                    "cost": c.cost,
                    "connection_kind": self.half_edges[c.via_half_edge].twin_kind,
                }
                for c in self.graph_connections
            ],
            "capabilities": {
                "walkable_surface_classifier": "IMPLEMENTED_NATIVE_LIKE_UPWARD_ONLY__VERTICAL_AND_DOWNWARD_REJECTED__NO_DEFAULT_SLOPE_CUTOFF",
                "walkable_slope_filter": "OPTIONAL_AUTHORED_PROFILE_ONLY__DEFAULT_90DEG_DOES_NOT_REJECT_POSITIVE_UP_FACES",
                "native_slope_threshold": "NONE_IN_HAVOK2020_SIMPLE_GEOMETRY_PREFILTER__POSITIVE_PROJECTED_ORIENTATION_REQUIRED",
                "deterministic_vertex_weld": "IMPLEMENTED",
                "deterministic_triangle_topology": "IMPLEMENTED_BACKWARD_COMPATIBLE",
                "explicit_convex_planar_polygon_topology": "IMPLEMENTED_OFFLINE_WIRE_SUPPORT__NOT_NATIVE_AUTO_MERGE",
                "half_edge_adjacency": "IMPLEMENTED",
                "connected_components": "IMPLEMENTED",
                "face_transition_graph_helper": "IMPLEMENTED_NOT_TARGET_CLUSTER_GRAPH",
                "single_tile_boundary_detection": "IMPLEMENTED",
                "aligned_step_connections_v1": "SUPERSEDED_BY_V2",
                "horizontal_step_connections_v2": "IMPLEMENTED_EXPLICIT_PROFILE__FULL_AND_UNAMBIGUOUS_PARTIAL_PROJECTED_OVERLAP__EDGE_SUBDIVISION__GENERAL_GAPS_FAIL_CLOSED",
                "generation_source_geometry_sidecar": "IMPLEMENTED_FULL_VALID_INPUT_GEOMETRY__RETAINS_NONWALKABLE_BLOCKERS_FOR_GAP_LEDGE_RESEARCH",
                "general_gap_bridge_v2": "IMPLEMENTED_SEPARATE_TOOL__CLEAN_PARALLEL_COPLANAR_FULL_AND_PARTIAL_SPAN_CLEAR_CORRIDOR_ONLY__REAL_EDGE_SUBDIVISION__HKT_ROUNDTRIP_PASS",
                "multi_tile_streaming_wire": "IMPLEMENTED_SEPARATE_TOOL__NATIVE_EDF6_UID_SIDE_MESH_AABBXYZ_GRAPH_TOPOLOGY_CONTRACT__RUNTIME_UNQUALIFIED",
                "modern_hkt_structural_core_bridge": "IMPLEMENTED_SEPARATE_TOOL_NOT_RUNTIME_CANDIDATE",
                "modern_hkt_static_tree_bridge": "IMPLEMENTED_OFFLINE_REBUILT_AABB6_NOT_RUNTIME_QUALIFIED",
                "fresh_nvmd_no_active_modifier_profile": "IMPLEMENTED_OFFLINE_SEPARATE_TOOL_RUNTIME_UNQUALIFIED",
                "clearance_null_seed_profile": "RETAINED_EVIDENCE_BACKED_RUNTIME_UNQUALIFIED_FOR_FRESH_BAKE",
            },
            "runtime_blockers": blockers,
        }


def _weld_vertices(vertices: Sequence[Sequence[float]], tol: float):
    src = [_finite3(v) for v in vertices]
    # Quantized-key grouping is deterministic and deliberately bounded.  It is
    # not a spatial epsilon search: points must land in the same quantization
    # bucket, which keeps the V1 contract reproducible and easy to audit.
    groups: dict[tuple[int, int, int], list[int]] = {}
    for i, v in enumerate(src):
        key = tuple(int(round(x / tol)) for x in v)
        groups.setdefault(key, []).append(i)

    canonical: list[tuple[float, float, float]] = []
    old_to_new = [-1] * len(src)
    for key in sorted(groups):
        members = groups[key]
        # Choose lexicographically-smallest original point rather than average;
        # this never moves authored geometry merely to weld it.
        point = min(src[i] for i in members)
        ni = len(canonical)
        canonical.append(tuple(_canonical_float(x) for x in point))
        for oi in members:
            old_to_new[oi] = ni
    return tuple(canonical), tuple(old_to_new)


def _canonical_cycle(ids: tuple[int, ...]) -> tuple[int, ...]:
    if not ids:
        return ids
    return min(ids[i:] + ids[:i] for i in range(len(ids)))


def _newell_normal(points: Sequence[Sequence[float]]) -> tuple[float, float, float]:
    nx = ny = nz = 0.0
    n = len(points)
    for i, p in enumerate(points):
        q = points[(i + 1) % n]
        nx += (p[1] - q[1]) * (p[2] + q[2])
        ny += (p[2] - q[2]) * (p[0] + q[0])
        nz += (p[0] - q[0]) * (p[1] + q[1])
    return (nx, ny, nz)



def _cross2(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _dot2(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _lerp3(a: tuple[float, float, float], b: tuple[float, float, float], t: float) -> tuple[float, float, float]:
    return tuple(_canonical_float(a[k] + (b[k] - a[k]) * t) for k in range(3))  # type: ignore[return-value]


def _apply_partial_overlap_step_subdivision(
    welded: tuple[tuple[float, float, float], ...],
    accepted: list[tuple[tuple[int, ...], tuple[float, float, float], float]],
    options: BakeOptions,
) -> tuple[tuple[tuple[float, float, float], ...], list[tuple[tuple[int, ...], tuple[float, float, float], float]]]:
    """Subdivide unambiguous partially-overlapping Y-up step boundaries.

    This is a conservative clean-room subset of the native horizontal
    connection stage.  It only handles collinear XZ projections with opposite
    traversal, non-zero overlap, and vertical separation within
    ``max_step_height``.  General gaps remain out of scope.  If multiple
    candidate counterparts overlap the same interior interval of an edge, the
    ambiguous candidates are skipped rather than guessed.
    """
    if options.max_step_height <= 0.0 or options.up_axis != "Y":
        return welded, accepted

    # Provisional exact-manifold census so only true boundaries participate.
    provisional: list[tuple[int, int, int, int]] = []  # face, local, start, end
    incidence: dict[tuple[int, int], list[int]] = {}
    for fi, (ids, _n, _slope) in enumerate(accepted):
        for le in range(len(ids)):
            a, b = ids[le], ids[(le + 1) % len(ids)]
            pi = len(provisional)
            provisional.append((fi, le, a, b))
            incidence.setdefault((min(a, b), max(a, b)), []).append(pi)
    boundary = [i for i, (_fi, _le, a, b) in enumerate(provisional)
                if len(incidence[(min(a, b), max(a, b))]) == 1]

    tol = options.weld_tolerance
    tol2 = tol * tol
    candidates: list[dict] = []
    for ia in range(len(boundary)):
        ea = boundary[ia]
        fa, lea, a_id, b_id = provisional[ea]
        a3, b3 = welded[a_id], welded[b_id]
        a = (a3[0], a3[2]); b = (b3[0], b3[2])
        d = (b[0]-a[0], b[1]-a[1]); d2 = _dot2(d, d)
        if d2 <= tol2:
            continue
        dlen = math.sqrt(d2)
        for ib in range(ia + 1, len(boundary)):
            eb = boundary[ib]
            fb, leb, c_id, d_id = provisional[eb]
            if fa == fb:
                continue
            c3, d3 = welded[c_id], welded[d_id]
            c = (c3[0], c3[2]); q = (d3[0], d3[2])
            e = (q[0]-c[0], q[1]-c[1]); e2 = _dot2(e, e)
            if e2 <= tol2 or _dot2(d, e) >= 0.0:
                continue
            # Both endpoints of B must lie on A's projected infinite line.
            if abs(_cross2(d, (c[0]-a[0], c[1]-a[1]))) / dlen > tol:
                continue
            if abs(_cross2(d, (q[0]-a[0], q[1]-a[1]))) / dlen > tol:
                continue
            tc = _dot2((c[0]-a[0], c[1]-a[1]), d) / d2
            tq = _dot2((q[0]-a[0], q[1]-a[1]), d) / d2
            lo = max(0.0, min(tc, tq)); hi = min(1.0, max(tc, tq))
            if (hi - lo) * dlen <= tol:
                continue
            p_lo = (a[0] + d[0]*lo, a[1] + d[1]*lo)
            p_hi = (a[0] + d[0]*hi, a[1] + d[1]*hi)
            # Parameters on B for the same projected overlap endpoints.
            uc = _dot2((p_lo[0]-c[0], p_lo[1]-c[1]), e) / e2
            ud = _dot2((p_hi[0]-c[0], p_hi[1]-c[1]), e) / e2
            u0, u1 = min(uc, ud), max(uc, ud)
            if u0 < -1e-8 or u1 > 1.0 + 1e-8:
                continue
            u0=max(0.0,u0); u1=min(1.0,u1)
            pa0=_lerp3(a3,b3,lo); pa1=_lerp3(a3,b3,hi)
            pb0=_lerp3(c3,d3,uc); pb1=_lerp3(c3,d3,ud)
            sep=max(abs(pa0[1]-pb0[1]), abs(pa1[1]-pb1[1]))
            if sep > options.max_step_height + tol:
                continue
            # Full/full pairs are already handled by the simpler V1 matcher;
            # subdivision is only needed if either side is clipped.
            full_a = lo <= 1e-10 and hi >= 1.0-1e-10
            full_b = u0 <= 1e-10 and u1 >= 1.0-1e-10
            if full_a and full_b:
                continue
            candidates.append({
                'ea':ea,'eb':eb,'fa':fa,'fb':fb,'lea':lea,'leb':leb,
                'a_interval':(lo,hi),'b_interval':(u0,u1),'sep':sep,
            })

    if not candidates:
        return welded, accepted

    # Fail closed on competing candidates that overlap the interior of the same
    # source edge. Touching intervals are allowed (e.g. one long edge opposite
    # two adjacent stair/platform edges).
    ambiguous: set[int] = set()
    by_edge: dict[int, list[tuple[float,float,int]]] = {}
    for ci,cand in enumerate(candidates):
        by_edge.setdefault(cand['ea'],[]).append((*cand['a_interval'],ci))
        by_edge.setdefault(cand['eb'],[]).append((*cand['b_interval'],ci))
    param_eps=1e-10
    for rows in by_edge.values():
        rows=sorted(rows)
        for i in range(len(rows)):
            lo1,hi1,c1=rows[i]
            for j in range(i+1,len(rows)):
                lo2,hi2,c2=rows[j]
                if min(hi1,hi2)-max(lo1,lo2) > param_eps:
                    ambiguous.add(c1); ambiguous.add(c2)
    candidates=[c for i,c in enumerate(candidates) if i not in ambiguous]
    if not candidates:
        return welded, accepted

    split_params: dict[int, set[float]] = {}
    for cand in candidates:
        split_params.setdefault(cand['ea'],set()).update(cand['a_interval'])
        split_params.setdefault(cand['eb'],set()).update(cand['b_interval'])

    expanded_vertices=list(welded)
    new_loops: list[list[int]]=[]
    # Map provisional edge by (face, local) for subdivision parameters.
    edge_index={(fi,le):ei for ei,(fi,le,_a,_b) in enumerate(provisional)}
    for fi,(ids,_n,_slope) in enumerate(accepted):
        loop=[]
        for le in range(len(ids)):
            a_id,b_id=ids[le],ids[(le+1)%len(ids)]
            loop.append(a_id)
            ei=edge_index[(fi,le)]
            params=sorted(t for t in split_params.get(ei,set()) if t>param_eps and t<1.0-param_eps)
            for t in params:
                expanded_vertices.append(_lerp3(welded[a_id],welded[b_id],t))
                loop.append(len(expanded_vertices)-1)
        new_loops.append(loop)

    # Re-weld/reindex globally so newly introduced coincident vertices are
    # deterministic and reusable by later topology stages.
    new_welded, remap=_weld_vertices(expanded_vertices,tol)
    rebuilt=[]
    for (old_ids,n,slope),loop in zip(accepted,new_loops):
        ids=tuple(remap[i] for i in loop)
        # Collapse accidental repeated neighbors caused by quantization.
        compact=[]
        for vid in ids:
            if not compact or compact[-1] != vid:
                compact.append(vid)
        if len(compact)>1 and compact[0]==compact[-1]: compact.pop()
        if len(set(compact))<3:
            raise FreshNavMeshError('partial-overlap step subdivision collapsed a face')
        rebuilt.append((_canonical_cycle(tuple(compact)),n,slope))
    rebuilt.sort(key=lambda x:x[0])
    return new_welded, rebuilt

def _finish_ir(
    welded: tuple[tuple[float, float, float], ...],
    accepted: list[tuple[tuple[int, ...], tuple[float, float, float], float]],
    *,
    options: BakeOptions,
    source_triangle_count: int,
    source_face_count: int,
    source_topology: str,
    rejected_slope: int,
    rejected_orientation: int = 0,
    generation_source_vertices: tuple[tuple[float, float, float], ...] = (),
    generation_source_faces: tuple[tuple[int, ...], ...] = (),
) -> FreshNavMeshIR:
    if not accepted:
        raise FreshNavMeshError("no walkable faces remain after slope filtering")
    accepted.sort(key=lambda x: x[0])
    if len({row[0] for row in accepted}) != len(accepted):
        raise FreshNavMeshError("duplicate walkable face after canonicalization")

    # Horizontal-step V2: split unambiguous partially overlapping projected
    # boundaries before final half-edge construction. Full/full aligned steps
    # remain handled by the matcher below.
    welded, accepted = _apply_partial_overlap_step_subdivision(welded, accepted, options)

    faces: list[Face] = []
    for ids, n, slope in accepted:
        pts = [welded[i] for i in ids]
        inv = 1.0 / len(pts)
        centroid = tuple(sum(p[k] for p in pts) * inv for k in range(3))
        mn = tuple(min(p[k] for p in pts) for k in range(3))
        mx = tuple(max(p[k] for p in pts) for k in range(3))
        faces.append(Face(ids, n, centroid, mn, mx, slope))

    mutable: list[dict] = []
    undirected: dict[tuple[int, int], list[int]] = {}
    for fi, face in enumerate(faces):
        ids = face.vertices
        for le in range(len(ids)):
            a, b = ids[le], ids[(le + 1) % len(ids)]
            ei = len(mutable)
            mutable.append({"face": fi, "local_edge": le, "start": a, "end": b, "twin": None, "twin_kind": None})
            undirected.setdefault((min(a, b), max(a, b)), []).append(ei)

    for key, edges in undirected.items():
        if len(edges) > 2:
            raise FreshNavMeshError(f"non-manifold edge {key}: {len(edges)} incident faces")
        if len(edges) == 2:
            ea, eb = edges
            a, b = mutable[ea], mutable[eb]
            if (a["start"], a["end"]) == (b["start"], b["end"]):
                raise FreshNavMeshError(f"adjacent faces use same directed winding on edge {key}")
            a["twin"] = eb
            b["twin"] = ea
            a["twin_kind"] = "manifold"
            b["twin_kind"] = "manifold"

    # Bounded forward step subset: pair boundary edges whose horizontal
    # projections have the same endpoints and opposite direction, while their
    # endpoint height separation stays within max_step_height. Havok 2020 also
    # supports partial-overlap subdivision and general gap connections; those
    # remain fail-closed rather than being approximated here.
    if options.max_step_height > 0.0:
        if options.up_axis != "Y":
            raise FreshNavMeshError("aligned step connections V1 currently require Y-up authored geometry")
        tol = options.weld_tolerance
        def hq(v):
            return (int(round(v[0] / tol)), int(round(v[2] / tol)))
        buckets: dict[tuple[tuple[int,int], tuple[int,int]], list[int]] = {}
        for ei, row in enumerate(mutable):
            if row["twin"] is not None:
                continue
            va, vb = welded[row["start"]], welded[row["end"]]
            qa, qb = hq(va), hq(vb)
            if qa == qb:
                continue
            key = tuple(sorted((qa, qb)))
            buckets.setdefault(key, []).append(ei)
        for key in sorted(buckets):
            candidates = buckets[key]
            pair_rows = []
            for ai in range(len(candidates)):
                ea = candidates[ai]
                if mutable[ea]["twin"] is not None:
                    continue
                ra = mutable[ea]; a0, a1 = welded[ra["start"]], welded[ra["end"]]
                qa0, qa1 = hq(a0), hq(a1)
                for bi in range(ai + 1, len(candidates)):
                    eb = candidates[bi]
                    rb = mutable[eb]
                    if rb["twin"] is not None or ra["face"] == rb["face"]:
                        continue
                    b0, b1 = welded[rb["start"]], welded[rb["end"]]
                    qb0, qb1 = hq(b0), hq(b1)
                    # Horizontal projection must be reversed, matching half-edge
                    # traversal orientation.
                    if (qa0, qa1) != (qb1, qb0):
                        continue
                    sep0 = abs(a0[1] - b1[1])
                    sep1 = abs(a1[1] - b0[1])
                    sep = max(sep0, sep1)
                    if sep <= options.max_step_height + tol:
                        pair_rows.append((sep, min(ra["face"], rb["face"]), max(ra["face"], rb["face"]), ea, eb))
            for _sep, _fa, _fb, ea, eb in sorted(pair_rows):
                if mutable[ea]["twin"] is not None or mutable[eb]["twin"] is not None:
                    continue
                mutable[ea]["twin"] = eb
                mutable[eb]["twin"] = ea
                mutable[ea]["twin_kind"] = "step_aligned"
                mutable[eb]["twin_kind"] = "step_aligned"

    half_edges = tuple(HalfEdge(**row) for row in mutable)
    adj: list[set[int]] = [set() for _ in faces]
    graph: list[GraphConnection] = []
    for ei, he in enumerate(half_edges):
        if he.twin is None:
            continue
        other = half_edges[he.twin].face
        adj[he.face].add(other)
        graph.append(GraphConnection(he.face, other, ei, _dist(faces[he.face].centroid, faces[other].centroid)))
    graph.sort(key=lambda c: (c.source_face, c.target_face, c.via_half_edge))

    unseen = set(range(len(faces)))
    components: list[tuple[int, ...]] = []
    while unseen:
        root = min(unseen)
        stack = [root]
        comp: set[int] = set()
        while stack:
            cur = stack.pop()
            if cur in comp:
                continue
            comp.add(cur)
            unseen.discard(cur)
            stack.extend(sorted(adj[cur] - comp, reverse=True))
        components.append(tuple(sorted(comp)))
    components.sort(key=lambda c: c[0])

    ir = FreshNavMeshIR(
        vertices=welded,
        faces=tuple(faces),
        half_edges=half_edges,
        components=tuple(components),
        graph_connections=tuple(graph),
        options=options,
        source_triangle_count=source_triangle_count,
        rejected_slope_count=rejected_slope,
        rejected_orientation_count=rejected_orientation,
        source_face_count=source_face_count,
        source_topology=source_topology,
        generation_source_vertices=generation_source_vertices,
        generation_source_faces=generation_source_faces,
    )
    ir.validate()
    return ir


def build_fresh_navmesh_ir(
    vertices: Sequence[Sequence[float]],
    triangles: Sequence[Sequence[int]],
    *,
    options: BakeOptions | None = None,
) -> FreshNavMeshIR:
    """Backward-compatible triangulated authored input path."""
    options = options or BakeOptions()
    options.validate()
    if not vertices:
        raise FreshNavMeshError("fresh navmesh requires at least one vertex")
    if not triangles:
        raise FreshNavMeshError("fresh navmesh requires at least one triangle")

    welded, old_to_new = _weld_vertices(vertices, options.weld_tolerance)
    up = options.up
    slope_limit_cos = 0.0 if options.max_slope_degrees >= 90.0 else math.cos(math.radians(options.max_slope_degrees))
    accepted: list[tuple[tuple[int, ...], tuple[float, float, float], float]] = []
    generation_source_faces: list[tuple[int, ...]] = []
    rejected_slope = 0
    rejected_orientation = 0
    for ti, tri in enumerate(triangles):
        if len(tri) != 3:
            raise FreshNavMeshError(f"triangle {ti} must contain exactly 3 indices")
        try:
            ids = tuple(old_to_new[int(i)] for i in tri)
        except (ValueError, IndexError) as exc:
            raise FreshNavMeshError(f"triangle {ti} contains invalid vertex index") from exc
        if len(set(ids)) != 3:
            raise FreshNavMeshError(f"triangle {ti} collapses after vertex welding")
        a, b, c = (welded[i] for i in ids)
        raw = _cross(_sub(b, a), _sub(c, a))
        area = 0.5 * _length(raw)
        if area < options.min_triangle_area:
            raise FreshNavMeshError(f"triangle {ti} is degenerate (area={area})")
        generation_source_faces.append(_canonical_cycle(ids))
        n = _normalize(raw)
        if options.orient_walkable_up and _dot(n, up) < 0.0:
            # Explicit authoring repair helper only. Native Havok's simple
            # geometry source does not do this; it rejects downward winding.
            ids = (ids[0], ids[2], ids[1])
            n = (-n[0], -n[1], -n[2])
        vertical = _dot(n, up)
        # Havok 2020 SimpleGeometrySource exposes a triangle as potentially
        # walkable only when its projected orientation is strictly positive.
        # There is no global max-slope test in this native prefilter.
        if vertical <= 0.0:
            rejected_orientation += 1
            continue
        if vertical < slope_limit_cos:
            rejected_slope += 1
            continue
        slope = math.degrees(math.acos(max(-1.0, min(1.0, vertical))))
        ids = _canonical_cycle(ids)
        accepted.append((ids, n, slope))

    return _finish_ir(
        welded, accepted, options=options,
        source_triangle_count=len(triangles), source_face_count=len(triangles),
        source_topology="triangles", rejected_slope=rejected_slope, rejected_orientation=rejected_orientation,
        generation_source_vertices=welded, generation_source_faces=tuple(sorted(set(generation_source_faces))),
    )


def build_fresh_navmesh_polygon_ir(
    vertices: Sequence[Sequence[float]],
    faces: Sequence[Sequence[int]],
    *,
    options: BakeOptions | None = None,
    planarity_tolerance: float = 1.0e-5,
) -> FreshNavMeshIR:
    """Build IR from explicit ordered convex-planar polygon loops.

    ``planarity_tolerance`` is an authoring-validation tolerance only.  It is
    deliberately NOT claimed to be a native EDF6/Havok merge threshold.  This
    path proves variable-arity topology/wire support without guessing the
    automatic convex/coplanar merge stage of the native bake.
    """
    options = options or BakeOptions()
    options.validate()
    if not vertices:
        raise FreshNavMeshError("fresh navmesh requires at least one vertex")
    if not faces:
        raise FreshNavMeshError("fresh navmesh requires at least one polygon face")
    if not (planarity_tolerance >= 0.0 and math.isfinite(planarity_tolerance)):
        raise FreshNavMeshError("planarity_tolerance must be finite and >= 0")

    welded, old_to_new = _weld_vertices(vertices, options.weld_tolerance)
    up = options.up
    slope_limit_cos = 0.0 if options.max_slope_degrees >= 90.0 else math.cos(math.radians(options.max_slope_degrees))
    accepted: list[tuple[tuple[int, ...], tuple[float, float, float], float]] = []
    generation_source_faces: list[tuple[int, ...]] = []
    rejected_slope = 0
    rejected_orientation = 0
    for fi, src_face in enumerate(faces):
        if len(src_face) < 3:
            raise FreshNavMeshError(f"polygon face {fi} must contain at least 3 indices")
        try:
            ids = tuple(old_to_new[int(i)] for i in src_face)
        except (ValueError, IndexError) as exc:
            raise FreshNavMeshError(f"polygon face {fi} contains invalid vertex index") from exc
        if len(set(ids)) != len(ids):
            raise FreshNavMeshError(f"polygon face {fi} repeats/collapses a vertex after welding")
        pts = [welded[i] for i in ids]
        raw = _newell_normal(pts)
        area = 0.5 * _length(raw)
        if area < options.min_triangle_area:
            raise FreshNavMeshError(f"polygon face {fi} is degenerate (area={area})")
        generation_source_faces.append(_canonical_cycle(ids))
        n = _normalize(raw)
        if options.orient_walkable_up and _dot(n, up) < 0.0:
            # Explicit authoring repair helper only; not native classification.
            ids = tuple(reversed(ids))
            pts = [welded[i] for i in ids]
            n = (-n[0], -n[1], -n[2])
        vertical = _dot(n, up)
        if vertical <= 0.0:
            rejected_orientation += 1
            continue
        centroid = tuple(sum(p[k] for p in pts) / len(pts) for k in range(3))
        max_plane_error = max(abs(_dot(_sub(p, centroid), n)) for p in pts)
        if max_plane_error > planarity_tolerance:
            raise FreshNavMeshError(
                f"polygon face {fi} is non-planar: max error {max_plane_error} > {planarity_tolerance}"
            )
        # Ordered convexity gate.  Collinear boundary points are allowed, but a
        # sign reversal is not.  This validates explicit polygons; it does not
        # infer or perform native automatic merging.
        turn_eps = max(1.0e-12, planarity_tolerance * planarity_tolerance)
        positive_turn = False
        for i in range(len(pts)):
            a = pts[i]
            b = pts[(i + 1) % len(pts)]
            c = pts[(i + 2) % len(pts)]
            turn = _dot(_cross(_sub(b, a), _sub(c, b)), n)
            if turn < -turn_eps:
                raise FreshNavMeshError(f"polygon face {fi} is concave or self-inconsistent at corner {i}")
            positive_turn |= turn > turn_eps
        if not positive_turn:
            raise FreshNavMeshError(f"polygon face {fi} has no positive convex turn")
        if vertical < slope_limit_cos:
            rejected_slope += 1
            continue
        slope = math.degrees(math.acos(max(-1.0, min(1.0, vertical))))
        ids = _canonical_cycle(ids)
        accepted.append((ids, n, slope))

    return _finish_ir(
        welded, accepted, options=options,
        source_triangle_count=0, source_face_count=len(faces),
        source_topology="explicit_convex_planar_polygons", rejected_slope=rejected_slope, rejected_orientation=rejected_orientation,
        generation_source_vertices=welded, generation_source_faces=tuple(sorted(set(generation_source_faces))),
    )


def build_fresh_navmesh_ir_from_source(data: dict, *, options: BakeOptions | None = None) -> FreshNavMeshIR:
    if not isinstance(data, dict) or not isinstance(data.get("vertices"), list):
        raise FreshNavMeshError("input JSON must contain vertices[]")
    has_tri = isinstance(data.get("triangles"), list)
    has_faces = isinstance(data.get("faces"), list)
    if has_tri == has_faces:
        raise FreshNavMeshError("input JSON must contain exactly one of triangles[] or faces[]")
    if has_faces:
        return build_fresh_navmesh_polygon_ir(data["vertices"], data["faces"], options=options)
    return build_fresh_navmesh_ir(data["vertices"], data["triangles"], options=options)

def load_source_json(path: Path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("vertices"), list):
        raise FreshNavMeshError("input JSON must contain vertices[]")
    has_tri = isinstance(data.get("triangles"), list)
    has_faces = isinstance(data.get("faces"), list)
    if has_tri == has_faces:
        raise FreshNavMeshError("input JSON must contain exactly one of triangles[] or faces[]")
    return data


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build deterministic fresh-navmesh topology IR from explicit triangles or convex-planar polygon loops")
    ap.add_argument("source_json", type=Path)
    ap.add_argument("output_json", type=Path)
    ap.add_argument("--up-axis", choices=["X", "Y", "Z"], default="Y")
    ap.add_argument("--max-slope", type=float, default=90.0)
    ap.add_argument("--weld-tolerance", type=float, default=1.0e-5)
    ap.add_argument("--max-step-height", type=float, default=0.0, help="Explicit horizontal-step profile; 0 disables step linking")
    ns = ap.parse_args(list(argv) if argv is not None else None)
    src = load_source_json(ns.source_json)
    ir = build_fresh_navmesh_ir_from_source(
        src, options=BakeOptions(up_axis=ns.up_axis, max_slope_degrees=ns.max_slope, weld_tolerance=ns.weld_tolerance, max_step_height=ns.max_step_height)
    )
    ns.output_json.parent.mkdir(parents=True, exist_ok=True)
    ns.output_json.write_text(json.dumps(ir.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"PASS {SCHEMA}: faces={len(ir.faces)} components={len(ir.components)} boundary_edges={sum(e.twin is None for e in ir.half_edges)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
