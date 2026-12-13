#!/usr/bin/env python3
"""Source-owned internal hierarchy graph-cost generator for fresh EDF6 navmeshes.

The implementation follows the Havok 2020 hierarchy/path-search contract recovered
for EDF6 research, without copying Havok source:

* representative face positions are path-search endpoints;
* line-of-sight face walking is attempted first;
* fallback search nodes are navmesh portals/edges, plus start/goal pseudo nodes;
* the normal A* heuristic is Euclidean-to-goal;
* the grandparent shortcut may replace midpoint->midpoint traversal;
* closed states can be reopened when a lower g-cost is found;
* hierarchy edges are emitted in the opposite direction to the corresponding
  navmesh cluster adjacency;
* hkaiDirectedGraphExplicitCost stores graph costs through hkHalf16::setReal<true>
  (Havok's rounded bfloat-style 16-bit storage).

This is an offline forward-authoring backend.  Runtime qualification in EDF6 is a
separate gate.
"""
from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
import struct
from typing import Iterable, Sequence

from fresh_navmesh_ir import FreshNavMeshIR
from fresh_navmesh_cluster import ClusterResult

SCHEMA = "EDF6_FRESH_NAVMESH_GRAPH_COST_V1"


class FreshNavMeshGraphCostError(ValueError):
    pass


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


def _add(a: float, b: float) -> float:
    return _f32(_f32(a) + _f32(b))


def _sub(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (_f32(a[0] - b[0]), _f32(a[1] - b[1]), _f32(a[2] - b[2]))


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return _f32(_f32(a[0] * b[0]) + _f32(a[1] * b[1]) + _f32(a[2] * b[2]))


def _cross(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (
        _f32(_f32(a[1] * b[2]) - _f32(a[2] * b[1])),
        _f32(_f32(a[2] * b[0]) - _f32(a[0] * b[2])),
        _f32(_f32(a[0] * b[1]) - _f32(a[1] * b[0])),
    )


def _length(v: Sequence[float]) -> float:
    return _f32(math.sqrt(max(0.0, float(_dot(v, v)))))


def _distance(a: Sequence[float], b: Sequence[float]) -> float:
    return _length(_sub(a, b))




def graph_position_distance(a: Sequence[float], b: Sequence[float]) -> float:
    """Float32-style Euclidean node distance used by streaming GraphConnection costs."""
    return _distance(a, b)

def _normalize(v: Sequence[float]) -> tuple[float, float, float]:
    n = _length(v)
    if n <= 1.0e-20:
        return (0.0, 0.0, 0.0)
    return (_f32(v[0] / n), _f32(v[1] / n), _f32(v[2] / n))


def _lerp(a: Sequence[float], b: Sequence[float], t: float) -> tuple[float, float, float]:
    return (
        _f32(a[0] + (b[0] - a[0]) * t),
        _f32(a[1] + (b[1] - a[1]) * t),
        _f32(a[2] + (b[2] - a[2]) * t),
    )


def _midpoint(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (_f32((a[0] + b[0]) * 0.5), _f32((a[1] + b[1]) * 0.5), _f32((a[2] + b[2]) * 0.5))


def hkhalf16_bits(value: float) -> int:
    """Native hkai graph-cost hkHalf16 storage (setReal<true>).

    hkaiDirectedGraphExplicitCost::Edge::init(hkReal) stores its cost through
    hkHalf16::setReal<true>: positive float32 values are first multiplied by
    (1 + 1/256) in float32, then the upper 16 bits are retained.
    """
    rounded = _f32(_f32(value) * _f32(1.0 + 1.0 / 256.0))
    u = struct.unpack("<I", struct.pack("<f", rounded))[0]
    return (u >> 16) & 0xFFFF


def hkhalf16_value(value: float) -> float:
    return struct.unpack("<f", struct.pack("<I", hkhalf16_bits(value) << 16))[0]


def _edge_points(ir: FreshNavMeshIR, edge_index: int):
    he = ir.half_edges[edge_index]
    return ir.vertices[he.start], ir.vertices[he.end]


def _edge_midpoint(ir: FreshNavMeshIR, edge_index: int) -> tuple[float, float, float]:
    a, b = _edge_points(ir, edge_index)
    return _midpoint(a, b)


def _face_edge_starts(ir: FreshNavMeshIR) -> tuple[int, ...]:
    out = []
    cur = 0
    for face in ir.faces:
        out.append(cur)
        cur += len(face.vertices)
    return tuple(out)


def _face_edges(ir: FreshNavMeshIR, face_index: int, starts: Sequence[int]) -> range:
    st = starts[face_index]
    return range(st, st + len(ir.faces[face_index].vertices))


def _closest_point_segment_segment_t_first(
    p0: Sequence[float], p1: Sequence[float], q0: Sequence[float], q1: Sequence[float]
) -> float:
    """Return the clamped parameter on segment P closest to segment Q.

    This is the standard finite segment/segment closest-point solve.  Only the
    parameter on the incoming portal is required by the grandparent shortcut.
    """
    u = tuple(float(x) for x in _sub(p1, p0))
    v = tuple(float(x) for x in _sub(q1, q0))
    w = tuple(float(x) for x in _sub(p0, q0))
    a = sum(x * x for x in u)
    b = sum(u[i] * v[i] for i in range(3))
    c = sum(x * x for x in v)
    d = sum(u[i] * w[i] for i in range(3))
    e = sum(v[i] * w[i] for i in range(3))
    D = a * c - b * b
    eps = 1.0e-20

    if a <= eps:
        return 0.0
    if c <= eps:
        return max(0.0, min(1.0, -d / a))

    sN = D
    sD = D
    tN = D
    tD = D
    if D < eps:
        sN = 0.0
        sD = 1.0
        tN = e
        tD = c
    else:
        sN = b * e - c * d
        tN = a * e - b * d
        if sN < 0.0:
            sN = 0.0
            tN = e
            tD = c
        elif sN > sD:
            sN = sD
            tN = e + b
            tD = c

    if tN < 0.0:
        tN = 0.0
        if -d < 0.0:
            sN = 0.0
        elif -d > a:
            sN = sD
        else:
            sN = -d
            sD = a
    elif tN > tD:
        tN = tD
        if (-d + b) < 0.0:
            sN = 0.0
        elif (-d + b) > a:
            sN = sD
        else:
            sN = (-d + b)
            sD = a

    return max(0.0, min(1.0, 0.0 if abs(sN) < eps else sN / sD))


@dataclass(frozen=True)
class PathCostResult:
    raw_cost: float
    used_line_of_sight: bool
    visited_edges: tuple[int, ...]
    reopened_states: int = 0


@dataclass(frozen=True)
class HierarchyGraphEdge:
    source_cluster: int
    target_cluster: int
    raw_cost: float
    stored_cost: float
    stored_bits: int
    navmesh_source_cluster: int
    navmesh_target_cluster: int
    used_line_of_sight: bool


@dataclass(frozen=True)
class HierarchyGraphCostResult:
    cluster_count: int
    edges: tuple[HierarchyGraphEdge, ...]

    def outgoing(self) -> dict[int, tuple[HierarchyGraphEdge, ...]]:
        rows: dict[int, list[HierarchyGraphEdge]] = {i: [] for i in range(self.cluster_count)}
        for edge in self.edges:
            rows[edge.source_cluster].append(edge)
        return {k: tuple(sorted(v, key=lambda e: e.target_cluster)) for k, v in rows.items()}

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "cluster_count": self.cluster_count,
            "edge_count": len(self.edges),
            "direction_contract": "REVERSED_RELATIVE_TO_NAVMESH_CLUSTER_ADJACENCY",
            "storage": "HKHALF16_SETREAL_TRUE_BFLOAT_STYLE_ROUNDING",
            "edges": [
                {
                    "source_cluster": e.source_cluster,
                    "target_cluster": e.target_cluster,
                    "navmesh_source_cluster": e.navmesh_source_cluster,
                    "navmesh_target_cluster": e.navmesh_target_cluster,
                    "raw_cost": e.raw_cost,
                    "stored_cost": e.stored_cost,
                    "stored_bits": e.stored_bits,
                    "used_line_of_sight": e.used_line_of_sight,
                }
                for e in self.edges
            ],
        }


def _line_of_sight_cost(
    ir: FreshNavMeshIR,
    start_face: int,
    start_point: Sequence[float],
    goal_face: int,
    goal_point: Sequence[float],
) -> PathCostResult | None:
    """Radius-zero Havok-style LOS face walk for one local navmesh section."""
    if start_face == goal_face:
        return PathCostResult(_distance(start_point, goal_point), True, ())

    direction = _sub(goal_point, start_point)
    up = ir.options.up
    plane_n = _normalize(_cross(up, direction))
    if _length(plane_n) <= 1.0e-20:
        return None
    plane_w = _f32(-_dot(plane_n, start_point))

    projected = _sub(direction, tuple(_f32(_dot(direction, up) * x) for x in up))
    if _length(projected) <= 1.0e-20:
        return None

    starts = _face_edge_starts(ir)
    current_face = start_face
    previous_edge = None  # opposite edge on the current face
    point = tuple(_f32(x) for x in start_point)
    accumulated = 0.0
    projected_distance = _dot(projected, start_point)
    visited: list[int] = []
    loop_faces: list[int] = []

    for _ in range(max(16, len(ir.faces) * 4)):
        if current_face == goal_face:
            accumulated = _add(accumulated, _distance(point, goal_point))
            return PathCostResult(accumulated, True, tuple(visited))

        chosen = None
        for ei in _face_edges(ir, current_face, starts):
            if previous_edge is not None and ei == previous_edge:
                continue
            a, b = _edge_points(ir, ei)
            da = _add(_dot(plane_n, a), plane_w)
            db = _add(_dot(plane_n, b), plane_w)
            if da <= 0.0 and db >= 0.0:
                den = _f32(da - db)
                t = 0.0 if abs(den) <= 1.0e-20 else float(_f32(da / den))
                t = max(0.0, min(1.0, t))
                hit = _lerp(a, b, t)
                proj = _dot(projected, hit)
                if proj > projected_distance:
                    loop_faces.clear()
                else:
                    if current_face in loop_faces or len(loop_faces) >= 8:
                        continue
                    loop_faces.append(current_face)
                chosen = (ei, hit, proj)
                break

        if chosen is None:
            return None
        ei, hit, proj = chosen
        he = ir.half_edges[ei]
        if he.twin is None:
            return None
        accumulated = _add(accumulated, _distance(point, hit))
        point = hit
        projected_distance = max(projected_distance, proj)
        visited.append(ei)
        current_face = ir.half_edges[he.twin].face
        previous_edge = he.twin

    return None


def _state_face(ir: FreshNavMeshIR, edge_index: int) -> int:
    he = ir.half_edges[edge_index]
    if he.twin is None:
        raise FreshNavMeshGraphCostError("search state cannot be a boundary edge")
    return ir.half_edges[he.twin].face


def _transition_cost(
    ir: FreshNavMeshIR,
    incoming_edge: int | None,
    outgoing_edge: int | None,
    incoming_cost: float,
    parent_edge: int | None,
    parent_cost: float,
    start_point: Sequence[float],
    goal_point: Sequence[float],
    *,
    use_grandparent: bool = True,
) -> float:
    incoming_pos = tuple(start_point) if incoming_edge is None else _edge_midpoint(ir, incoming_edge)
    outgoing_pos = tuple(goal_point) if outgoing_edge is None else _edge_midpoint(ir, outgoing_edge)
    direct = _distance(incoming_pos, outgoing_pos)
    best = _add(incoming_cost, direct)

    # Havok's grandparent calculation is disabled for the start pseudo-node.
    if incoming_edge is not None and use_grandparent:
        gp_pos = tuple(start_point) if parent_edge is None else _edge_midpoint(ir, parent_edge)
        a, b = _edge_points(ir, incoming_edge)
        t = _closest_point_segment_segment_t_first(a, b, gp_pos, outgoing_pos)
        incoming_opt = _lerp(a, b, t)
        denom = _distance(incoming_pos, gp_pos)
        ratio = 1.0
        if denom > 1.0e-20:
            ratio = max(1.0, float(_f32((incoming_cost - parent_cost) / denom)))
        gp_to_opt = _f32(_distance(gp_pos, incoming_opt) * ratio)
        opt_to_out = _distance(incoming_opt, outgoing_pos)
        gp_total = _add(_add(parent_cost, gp_to_opt), opt_to_out)
        if gp_total < best:
            best = gp_total

    # Native graph clamps against cycles / numeric decreases.
    return max(float(incoming_cost), float(best))


def _astar_path_cost(
    ir: FreshNavMeshIR,
    start_face: int,
    start_point: Sequence[float],
    goal_face: int,
    goal_point: Sequence[float],
    *,
    use_grandparent: bool = True,
) -> PathCostResult:
    starts = _face_edge_starts(ir)
    START = -1
    GOAL = -2

    g: dict[int, float] = {START: 0.0}
    parent: dict[int, int | None] = {START: None}
    closed: set[int] = set()
    heap: list[tuple[float, int, int]] = []
    seq = 0
    heapq.heappush(heap, (_distance(start_point, goal_point), seq, START))
    seq += 1
    reopened = 0

    def heuristic(state: int) -> float:
        if state == GOAL:
            return 0.0
        pos = start_point if state == START else _edge_midpoint(ir, state)
        return _distance(pos, goal_point)

    def current_face(state: int) -> int:
        return start_face if state == START else _state_face(ir, state)

    max_pops = max(1024, len(ir.half_edges) * 16)
    pops = 0
    while heap and pops < max_pops:
        f_est, _, state = heapq.heappop(heap)
        if state in closed:
            continue
        expected = _add(g[state], heuristic(state))
        # Ignore stale duplicate heap records.
        if f_est > expected + max(1.0e-5, abs(expected) * 1.0e-6):
            continue
        if state == GOAL:
            # Recover the traversed portal states, excluding pseudo nodes.
            path: list[int] = []
            cur = parent.get(GOAL)
            while cur is not None and cur != START:
                path.append(cur)
                cur = parent.get(cur)
            path.reverse()
            return PathCostResult(g[GOAL], False, tuple(path), reopened)

        closed.add(state)
        pops += 1
        face = current_face(state)

        candidates: list[int] = []
        incoming_back_edge = None
        if state != START:
            twin = ir.half_edges[state].twin
            incoming_back_edge = twin
        for ei in _face_edges(ir, face, starts):
            if ei == incoming_back_edge:
                continue
            if ir.half_edges[ei].twin is not None:
                candidates.append(ei)
        if face == goal_face:
            candidates.append(GOAL)

        for nxt in candidates:
            old = g.get(nxt, math.inf)
            pstate = parent.get(state)
            parent_edge = None if pstate in (None, START) else pstate
            parent_cost = 0.0 if pstate in (None, START) else g[pstate]
            new = _transition_cost(
                ir,
                None if state == START else state,
                None if nxt == GOAL else nxt,
                g[state],
                parent_edge,
                parent_cost,
                start_point,
                goal_point,
                use_grandparent=use_grandparent,
            )
            if new < old:
                was_closed = nxt in closed
                g[nxt] = new
                parent[nxt] = state
                if was_closed:
                    closed.remove(nxt)
                    reopened += 1
                heapq.heappush(heap, (_add(new, heuristic(nxt)), seq, nxt))
                seq += 1

    raise FreshNavMeshGraphCostError(
        f"navmesh representative path is unreachable: start_face={start_face} goal_face={goal_face}"
    )


def find_path_cost(
    ir: FreshNavMeshIR,
    start_face: int,
    start_point: Sequence[float],
    goal_face: int,
    goal_point: Sequence[float],
    *,
    use_line_of_sight: bool = True,
    use_grandparent: bool = True,
) -> PathCostResult:
    """Return the native-contract path length between two face positions."""
    ir.validate()
    if not (0 <= start_face < len(ir.faces) and 0 <= goal_face < len(ir.faces)):
        raise FreshNavMeshGraphCostError("start/goal face out of range")
    if use_line_of_sight:
        los = _line_of_sight_cost(ir, start_face, start_point, goal_face, goal_point)
        if los is not None:
            return los
    return _astar_path_cost(ir, start_face, start_point, goal_face, goal_point, use_grandparent=use_grandparent)


def _cluster_adjacencies(ir: FreshNavMeshIR, clusters: ClusterResult) -> set[tuple[int, int]]:
    out: set[tuple[int, int]] = set()
    for he in ir.half_edges:
        if he.twin is None:
            continue
        a = int(clusters.cluster_of_face[he.face])
        b = int(clusters.cluster_of_face[ir.half_edges[he.twin].face])
        if a != b:
            out.add((a, b))
    return out


def generate_internal_hierarchy_graph_costs(
    ir: FreshNavMeshIR,
    clusters: ClusterResult,
) -> HierarchyGraphCostResult:
    """Generate all directed internal hierarchy edges and native hkHalf16 costs."""
    ir.validate()
    if len(clusters.cluster_of_face) != len(ir.faces):
        raise FreshNavMeshGraphCostError("cluster partition length mismatch")
    if len(clusters.representative_faces) != clusters.cluster_count:
        raise FreshNavMeshGraphCostError("representative face count mismatch")

    edges: list[HierarchyGraphEdge] = []
    for nav_src, nav_dst in sorted(_cluster_adjacencies(ir, clusters)):
        sf = int(clusters.representative_faces[nav_src])
        gf = int(clusters.representative_faces[nav_dst])
        sp = clusters.representative_positions[nav_src]
        gp = clusters.representative_positions[nav_dst]
        path = find_path_cost(ir, sf, sp, gf, gp)
        bits = hkhalf16_bits(path.raw_cost)
        stored = struct.unpack("<f", struct.pack("<I", bits << 16))[0]
        # Havok hierarchy builder reverses the abstract edge direction.
        edges.append(
            HierarchyGraphEdge(
                source_cluster=nav_dst,
                target_cluster=nav_src,
                raw_cost=float(path.raw_cost),
                stored_cost=float(stored),
                stored_bits=bits,
                navmesh_source_cluster=nav_src,
                navmesh_target_cluster=nav_dst,
                used_line_of_sight=path.used_line_of_sight,
            )
        )

    edges.sort(key=lambda e: (e.source_cluster, e.target_cluster))
    return HierarchyGraphCostResult(clusters.cluster_count, tuple(edges))


__all__ = [
    "FreshNavMeshGraphCostError",
    "PathCostResult",
    "HierarchyGraphEdge",
    "HierarchyGraphCostResult",
    "find_path_cost",
    "generate_internal_hierarchy_graph_costs",
    "graph_position_distance",
    "hkhalf16_bits",
    "hkhalf16_value",
]
