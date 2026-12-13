#!/usr/bin/env python3
"""Source-owned native-like hierarchy clustering for fresh EDF6 navmesh IR.

This module implements the forward clustering lifecycle recovered from native
EDF6 qualification plus private Havok-2020 research-oracle analysis, without
copying Havok source or depending on Havok at runtime.

Qualified forward contract implemented here:
  * connected regions are clustered independently;
  * desiredFacesPerCluster defaults to 20 and is a soft target;
  * deterministic hk-style PRNG seeding/shuffle chooses initial representatives;
  * per-face shortest-path rows use bounded 128-state / 128-open storage;
  * face transition cost is portal-aware, not centroid-only Euclidean distance;
  * assignment/recenter runs for at most 10 iterations;
  * representatives are member faces nearest the unweighted mean of member-face
    centroids;
  * singleton clusters are merged after recentering and the surviving target
    representative is deliberately NOT recentered;
  * no arbitrary epsilon and no agent-clearance edge mask are applied.

The implementation is intended for *fresh authored forward generation*.  It is
not a promise that every final serialized native HKT can be reverse-replayed
bit-for-bit: native final files can lose pre-bake float precision at tie-level
geometric decisions.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct
from typing import Iterable, Sequence

from fresh_navmesh_ir import FreshNavMeshIR

SCHEMA = "EDF6_FRESH_NAVMESH_CLUSTER_V1"
DEFAULT_DESIRED_FACES_PER_CLUSTER = 20
DEFAULT_MAX_ITERATIONS = 10
DEFAULT_STATE_CAPACITY = 128
DEFAULT_OPEN_CAPACITY = 128
_DEFAULT_SEED = ord("h") + ord("k") + ord("a") + ord("i")
_FLOAT_MAX = struct.unpack("<f", bytes.fromhex("ffff7f7f"))[0]


class FreshNavMeshClusterError(ValueError):
    pass


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


def _fadd(a: float, b: float) -> float:
    return _f32(_f32(a) + _f32(b))


def _fmul(a: float, b: float) -> float:
    return _f32(_f32(a) * _f32(b))


def _v3(v: Sequence[float]) -> tuple[float, float, float]:
    return (_f32(v[0]), _f32(v[1]), _f32(v[2]))


def _vsub(a, b):
    return (_f32(a[0] - b[0]), _f32(a[1] - b[1]), _f32(a[2] - b[2]))


def _vcross(a, b):
    return (
        _f32(_fmul(a[1], b[2]) - _fmul(a[2], b[1])),
        _f32(_fmul(a[2], b[0]) - _fmul(a[0], b[2])),
        _f32(_fmul(a[0], b[1]) - _fmul(a[1], b[0])),
    )


def _vdot(a, b) -> float:
    x = _fmul(a[0], b[0])
    y = _fmul(a[1], b[1])
    z = _fmul(a[2], b[2])
    return _fadd(_fadd(x, y), z)


def _vlen(v) -> float:
    return _f32(math.sqrt(max(0.0, _vdot(v, v))))


def _dist(a, b) -> float:
    return _vlen(_vsub(b, a))


def _vnormalize(v) -> tuple[float, float, float]:
    n = _vlen(v)
    if n == 0.0:
        return (0.0, 0.0, 1.0)
    inv = _f32(1.0 / n)
    return (_fmul(v[0], inv), _fmul(v[1], inv), _fmul(v[2], inv))


def _mean3(points: Sequence[Sequence[float]]) -> tuple[float, float, float]:
    if not points:
        raise FreshNavMeshClusterError("cannot compute mean of empty point set")
    x = y = z = 0.0
    for p in points:
        x = _fadd(x, p[0])
        y = _fadd(y, p[1])
        z = _fadd(z, p[2])
    inv = _f32(1.0 / _f32(len(points)))
    return (_fmul(x, inv), _fmul(y, inv), _fmul(z, inv))


def _deterministic_face_reciprocal(count: int) -> float:
    """Deterministic native-like MID reciprocal for authored face centroids.

    Havok 2020 uses a hardware-approximate reciprocal + refinement path for
    face-centroid construction. Its exact historical bit pattern is not a
    portable CPU contract. For forward Map Tools generation we use an explicit
    software-defined profile: one float32 ULP toward zero from the scalar
    float32 reciprocal. This is host-independent and corpus-qualified; it is
    not claimed to reproduce every historical hardware reciprocal seed bit.
    """
    if count <= 0:
        raise FreshNavMeshClusterError("face reciprocal requires count > 0")
    exact = _f32(1.0 / _f32(count))
    raw = struct.unpack("<I", struct.pack("<f", exact))[0]
    if raw == 0:
        return exact
    return struct.unpack("<f", struct.pack("<I", raw - 1))[0]


def _face_centroid(ir: FreshNavMeshIR, face_index: int) -> tuple[float, float, float]:
    ids = ir.faces[face_index].vertices
    x = y = z = 0.0
    for vi in ids:
        v = ir.vertices[vi]
        x = _fadd(x, v[0])
        y = _fadd(y, v[1])
        z = _fadd(z, v[2])
    inv = _deterministic_face_reciprocal(len(ids))
    return (_fmul(x, inv), _fmul(y, inv), _fmul(z, inv))


def _face_normal(ir: FreshNavMeshIR, face_index: int) -> tuple[float, float, float]:
    """Float32 cross-sum normal used by the clustering transition metric."""
    ids = ir.faces[face_index].vertices
    v0 = _v3(ir.vertices[ids[0]])
    normal = (0.0, 0.0, 0.0)
    for i in range(len(ids)):
        a = _vsub(_v3(ir.vertices[ids[i]]), v0)
        b = _vsub(_v3(ir.vertices[ids[(i + 1) % len(ids)]]), v0)
        c = _vcross(a, b)
        normal = (_fadd(normal[0], c[0]), _fadd(normal[1], c[1]), _fadd(normal[2], c[2]))
    return _vnormalize(normal)


def _float_bits(x: float) -> int:
    return struct.unpack("<I", struct.pack("<f", _f32(x)))[0]


class _BoundedHeap:
    """Min-heap with the strict float-bit ordering used by the bounded search."""

    def __init__(self, capacity: int):
        self.capacity = int(capacity)
        self._a: list[list[object]] = []  # [node, float cost, uint32 bits]

    def __len__(self) -> int:
        return len(self._a)

    def is_full(self) -> bool:
        return len(self._a) >= self.capacity

    def insert(self, node: int, cost: float) -> None:
        if self.is_full():
            raise FreshNavMeshClusterError("bounded open set overflow")
        pair: list[object] = [int(node), _f32(cost), _float_bits(cost)]
        self._a.append(pair)
        i = len(self._a) - 1
        bits = int(pair[2])
        while i > 0:
            parent = (i - 1) // 2
            if int(self._a[parent][2]) <= bits:
                break
            self._a[i] = self._a[parent]
            i = parent
        self._a[i] = pair

    def pop_min(self) -> int:
        if not self._a:
            raise FreshNavMeshClusterError("pop from empty bounded open set")
        ret = int(self._a[0][0])
        last = self._a.pop()
        if self._a:
            self._a[0] = last
            i = 0
            while True:
                left = 2 * i + 1
                if left >= len(self._a):
                    break
                right = left + 1
                child = left if right >= len(self._a) or int(self._a[left][2]) <= int(self._a[right][2]) else right
                if int(self._a[child][2]) >= int(self._a[i][2]):
                    break
                self._a[i], self._a[child] = self._a[child], self._a[i]
                i = child
        return ret

    def adjust(self, node: int, new_cost: float) -> None:
        bits = _float_bits(new_cost)
        for i, pair in enumerate(self._a):
            if int(pair[0]) != node:
                continue
            pair[1] = _f32(new_cost)
            pair[2] = bits
            cur = pair
            while i > 0:
                parent = (i - 1) // 2
                if int(self._a[parent][2]) <= bits:
                    break
                self._a[i] = self._a[parent]
                i = parent
            self._a[i] = cur
            return
        raise FreshNavMeshClusterError(f"open-set adjust target {node} not present")


class _DeterministicPrng:
    def __init__(self, seed: int = _DEFAULT_SEED):
        self.state = int(seed) & 0xFFFFFFFF

    def _rand32(self) -> int:
        self.state = (1664525 * self.state + 1013904223) & 0xFFFFFFFF
        return self.state

    @staticmethod
    def _bswap32(x: int) -> int:
        return int.from_bytes(int(x & 0xFFFFFFFF).to_bytes(4, "little"), "big")

    def range_int(self, start: int, end: int) -> int:
        if not start < end:
            raise FreshNavMeshClusterError("invalid PRNG range")
        size = end - start
        while True:
            x = self._bswap32(self._rand32())
            offset = x % size
            bucket_start = x - offset
            if bucket_start <= 0xFFFFFFFF - (size - 1):
                return start + offset

    def shuffle(self, values: list[int]) -> None:
        for i in range(max(0, len(values) - 1)):
            j = self.range_int(i, len(values))
            values[i], values[j] = values[j], values[i]


@dataclass(frozen=True)
class ClusterSettings:
    desired_faces_per_cluster: int = DEFAULT_DESIRED_FACES_PER_CLUSTER
    max_iterations: int = DEFAULT_MAX_ITERATIONS
    search_state_capacity: int = DEFAULT_STATE_CAPACITY
    open_set_capacity: int = DEFAULT_OPEN_CAPACITY

    def validate(self) -> None:
        if self.desired_faces_per_cluster <= 0:
            raise FreshNavMeshClusterError("desired_faces_per_cluster must be > 0")
        if self.max_iterations <= 0:
            raise FreshNavMeshClusterError("max_iterations must be > 0")
        if self.search_state_capacity <= 0 or self.open_set_capacity <= 0:
            raise FreshNavMeshClusterError("bounded search capacities must be > 0")


@dataclass(frozen=True)
class ClusterRegionReport:
    faces: int
    initial_groups: int
    iterations: int


@dataclass(frozen=True)
class ClusterResult:
    cluster_of_face: tuple[int, ...]
    representative_faces: tuple[int, ...]
    representative_positions: tuple[tuple[float, float, float], ...]
    region_reports: tuple[ClusterRegionReport, ...]
    singleton_merges: int
    settings: ClusterSettings

    @property
    def cluster_count(self) -> int:
        return len(self.representative_faces)

    def members(self) -> tuple[tuple[int, ...], ...]:
        out: list[list[int]] = [[] for _ in self.representative_faces]
        for face, cluster in enumerate(self.cluster_of_face):
            out[cluster].append(face)
        return tuple(tuple(v) for v in out)

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "status": "CLOSED_OFFLINE_SOURCE_OWNED_FORWARD_ALGORITHM__RUNTIME_UNQUALIFIED",
            "settings": {
                "desired_faces_per_cluster": self.settings.desired_faces_per_cluster,
                "max_iterations": self.settings.max_iterations,
                "search_state_capacity": self.settings.search_state_capacity,
                "open_set_capacity": self.settings.open_set_capacity,
                "agent_clearance_edge_mask": None,
                "tie_epsilon": None,
                "face_centroid_reciprocal_profile": "deterministic_mid_native_like_prev_f32",
            },
            "cluster_count": self.cluster_count,
            "cluster_of_face": list(self.cluster_of_face),
            "representative_faces": list(self.representative_faces),
            "representative_positions": [list(p) for p in self.representative_positions],
            "members": [list(v) for v in self.members()],
            "regions": [
                {"faces": r.faces, "initial_groups": r.initial_groups, "iterations": r.iterations}
                for r in self.region_reports
            ],
            "singleton_merges": self.singleton_merges,
            "qualification_boundary": {
                "forward_fresh_authored_generation": "IMPLEMENTED",
                "reverse_reconstruction_from_final_native_hkt": "BOUNDED_BY_LOST_PREBAKE_PRECISION_AND_OPEN_RESIDUALS",
                "runtime_ai_semantics": "NOT_YET_QUALIFIED",
            },
        }


def _face_edge_range(ir: FreshNavMeshIR, face_index: int) -> range:
    start = 0
    for i in range(face_index):
        start += len(ir.faces[i].vertices)
    return range(start, start + len(ir.faces[face_index].vertices))


def _face_edge_starts(ir: FreshNavMeshIR) -> tuple[int, ...]:
    out = []
    cur = 0
    for face in ir.faces:
        out.append(cur)
        cur += len(face.vertices)
    return tuple(out)


def _portal_transition_cost(
    ir: FreshNavMeshIR,
    centroids: Sequence[Sequence[float]],
    normals: Sequence[Sequence[float]],
    face_index: int,
    other_face: int,
    half_edge_index: int,
    base_cost: float,
) -> float:
    he = ir.half_edges[half_edge_index]
    ca = centroids[face_index]
    cb = centroids[other_face]
    direction = _vsub(cb, ca)
    plane = _vcross(normals[face_index], direction)
    w = _f32(-_vdot(plane, ca))
    va = _v3(ir.vertices[he.start])
    vb = _v3(ir.vertices[he.end])
    da = _fadd(_vdot(plane, va), w)
    db = _fadd(_vdot(plane, vb), w)
    if da > 0.0 or db < 0.0:
        portal_point = va if da > 0.0 else vb
        edge_cost = _fadd(_dist(ca, portal_point), _dist(portal_point, cb))
    else:
        edge_cost = _dist(ca, cb)
    return _fadd(base_cost, edge_cost)


def portal_transition_cost(ir: FreshNavMeshIR, face_index: int, half_edge_index: int) -> float:
    """Public diagnostic for a single zero-base-cost local face transition."""
    if not 0 <= face_index < len(ir.faces):
        raise FreshNavMeshClusterError("face_index out of range")
    if not 0 <= half_edge_index < len(ir.half_edges):
        raise FreshNavMeshClusterError("half_edge_index out of range")
    he = ir.half_edges[half_edge_index]
    if he.face != face_index or he.twin is None:
        raise FreshNavMeshClusterError("half edge is not an internal edge of the requested face")
    other = ir.half_edges[he.twin].face
    centroids = tuple(_face_centroid(ir, i) for i in range(len(ir.faces)))
    normals = tuple(_face_normal(ir, i) for i in range(len(ir.faces)))
    return _portal_transition_cost(ir, centroids, normals, face_index, other, half_edge_index, 0.0)


def _nearest_neighbor_costs(
    ir: FreshNavMeshIR,
    region: Sequence[int],
    centroids: Sequence[Sequence[float]],
    normals: Sequence[Sequence[float]],
    edge_starts: Sequence[int],
    settings: ClusterSettings,
) -> dict[int, dict[int, float]]:
    face_count = len(ir.faces)
    rows: dict[int, dict[int, float]] = {face: {face: 0.0} for face in region}
    # Portal geometry is fixed for a directed half-edge. Reuse its rounded
    # zero-base transition cost across searches; preserve each f32 addition.
    transition_costs: dict[int, float] = {}
    for start in region:
        # 0=new, 1=open, 2=closed. A valid opposite target consumes search
        # state on first touch, before relaxation; this is important at capacity.
        status: dict[int, int] = {start: 1}
        gcost: dict[int, float] = {start: 0.0}
        heap = _BoundedHeap(settings.open_set_capacity)
        heap.insert(start, 0.0)

        while len(heap) and not heap.is_full() and len(status) < settings.search_state_capacity:
            current = heap.pop_min()
            base = gcost[current]
            e0 = edge_starts[current]
            for local_edge in range(len(ir.faces[current].vertices)):
                if len(status) >= settings.search_state_capacity:
                    break
                ei = e0 + local_edge
                he = ir.half_edges[ei]
                if he.twin is None:
                    continue
                other = ir.half_edges[he.twin].face
                if other not in status:
                    status[other] = 0
                    gcost[other] = _FLOAT_MAX
                edge_cost = transition_costs.get(ei)
                if edge_cost is None:
                    edge_cost = _portal_transition_cost(ir, centroids, normals, current, other, ei, 0.0)
                    transition_costs[ei] = edge_cost
                new_cost = _fadd(base, edge_cost)
                old_cost = gcost[other]
                is_new = status[other] == 0
                relaxed = new_cost < old_cost
                if is_new or relaxed:
                    rows[start][other] = new_cost
                    gcost[other] = new_cost
                    was_open = status[other] == 1
                    status[other] = 1
                    if not was_open:
                        if heap.is_full():
                            break
                        heap.insert(other, new_cost)
                    else:
                        heap.adjust(other, new_cost)
            status[current] = 2
    return rows


def _merge_singletons(
    ir: FreshNavMeshIR,
    cluster_of_face: list[int],
    representatives: list[int],
    edge_starts: Sequence[int],
) -> int:
    sizes = [0] * len(representatives)
    for cluster in cluster_of_face:
        sizes[cluster] += 1

    allow_singleton_target = False
    changed = True
    merge_count = 0
    while changed:
        changed = False
        ri = len(representatives) - 1
        while ri >= 0:
            representative_face = representatives[ri]
            if sizes[cluster_of_face[representative_face]] == 1:
                e0 = edge_starts[representative_face]
                for local_edge in range(len(ir.faces[representative_face].vertices)):
                    he = ir.half_edges[e0 + local_edge]
                    if he.twin is None:
                        continue
                    neighbor = ir.half_edges[he.twin].face
                    target = cluster_of_face[neighbor]
                    if allow_singleton_target or sizes[target] > 1:
                        cluster_of_face[representative_face] = target
                        sizes[target] += 1
                        last = len(representatives) - 1
                        if ri != last:
                            representatives[ri] = representatives[last]
                            sizes[ri] = sizes[last]
                        representatives.pop()
                        sizes.pop()
                        # removeAt moves the old last group to ri. Update every
                        # face that still points at the old-last group id.
                        new_size = len(representatives)
                        for face, cluster in enumerate(cluster_of_face):
                            if cluster == new_size:
                                cluster_of_face[face] = ri
                        merge_count += 1
                        changed = True
                        break
            ri -= 1
        if not changed and not allow_singleton_target:
            allow_singleton_target = True
            changed = True
    return merge_count


def generate_clusters(ir: FreshNavMeshIR, settings: ClusterSettings | None = None) -> ClusterResult:
    ir.validate()
    settings = settings or ClusterSettings()
    settings.validate()
    if not ir.faces:
        raise FreshNavMeshClusterError("fresh navmesh clustering requires at least one face")

    centroids = tuple(_face_centroid(ir, i) for i in range(len(ir.faces)))
    normals = tuple(_face_normal(ir, i) for i in range(len(ir.faces)))
    edge_starts = _face_edge_starts(ir)
    prng = _DeterministicPrng()
    cluster_of_face = [-1] * len(ir.faces)
    representatives: list[int] = []
    reports: list[ClusterRegionReport] = []

    for region_tuple in ir.components:
        region = list(region_tuple)
        group_count = (len(region) + settings.desired_faces_per_cluster - 1) // settings.desired_faces_per_cluster
        costs = _nearest_neighbor_costs(ir, region, centroids, normals, edge_starts, settings)
        reps = list(region)
        prng.shuffle(reps)
        reps = reps[:group_count]
        local_group = [-1] * len(region)
        iterations = 0

        for iteration in range(settings.max_iterations):
            iterations = iteration + 1
            sorted_reps = sorted((rep, group) for group, rep in enumerate(reps))
            for li, node in enumerate(region):
                assigned = -1
                for rep, group in sorted_reps:
                    if rep == node:
                        assigned = group
                        break
                if assigned >= 0:
                    local_group[li] = assigned
                    continue

                best_cost = _f32(1.0e6)
                row = costs[node]
                for rep, group in sorted_reps:
                    if rep in row and row[rep] < best_cost:
                        best_cost = row[rep]
                        assigned = group

                # Native path uses Euclidean fallback only when no current
                # representative is present in this sparse cache row.
                if assigned < 0:
                    for group, rep in enumerate(reps):
                        d = _dist(centroids[rep], centroids[node])
                        # Important native lifecycle detail: the fallback cache
                        # write is transposed. It stores representative -> node,
                        # not node -> representative. The immediate assignment
                        # uses the local distance, but later k-means iterations
                        # can observe these transposed cache entries if a prior
                        # node becomes a representative.
                        costs[rep][node] = d
                        if d < best_cost:
                            best_cost = d
                            assigned = group
                if assigned < 0:
                    raise FreshNavMeshClusterError("failed to assign face to any cluster")
                local_group[li] = assigned

            sizes = [0] * group_count
            sums = [(0.0, 0.0, 0.0) for _ in range(group_count)]
            for li, node in enumerate(region):
                group = local_group[li]
                sx, sy, sz = sums[group]
                c = centroids[node]
                sums[group] = (_fadd(sx, c[0]), _fadd(sy, c[1]), _fadd(sz, c[2]))
                sizes[group] += 1
            if any(size == 0 for size in sizes):
                raise FreshNavMeshClusterError("empty k-means group encountered")

            means = []
            for group in range(group_count):
                inv = _f32(1.0 / _f32(sizes[group]))
                s = sums[group]
                means.append((_fmul(s[0], inv), _fmul(s[1], inv), _fmul(s[2], inv)))

            previous = list(reps)
            best_distance = [_FLOAT_MAX] * group_count
            for li, node in enumerate(region):
                group = local_group[li]
                d = _dist(means[group], centroids[node])
                if d < best_distance[group]:
                    reps[group] = node
                    best_distance[group] = d
            if reps == previous:
                break

        offset = len(representatives)
        representatives.extend(reps)
        for li, node in enumerate(region):
            cluster_of_face[node] = local_group[li] + offset
        reports.append(ClusterRegionReport(len(region), group_count, iterations))

    if any(cluster < 0 for cluster in cluster_of_face):
        raise FreshNavMeshClusterError("cluster partition did not cover every face")

    merge_count = _merge_singletons(ir, cluster_of_face, representatives, edge_starts)
    if len(representatives) > 0xFFFF:
        raise FreshNavMeshClusterError("cluster count exceeds uint16 target face metadata range")

    positions = tuple(centroids[face] for face in representatives)
    result = ClusterResult(
        cluster_of_face=tuple(cluster_of_face),
        representative_faces=tuple(representatives),
        representative_positions=positions,
        region_reports=tuple(reports),
        singleton_merges=merge_count,
        settings=settings,
    )

    # Internal consistency: every representative must still belong to its own
    # surviving cluster, and every face id must map into the final range.
    if any(not 0 <= c < result.cluster_count for c in result.cluster_of_face):
        raise FreshNavMeshClusterError("final cluster id out of range")
    for group, rep in enumerate(result.representative_faces):
        if result.cluster_of_face[rep] != group:
            raise FreshNavMeshClusterError("representative/group identity mismatch after singleton merge")
    return result


__all__ = [
    "SCHEMA",
    "ClusterSettings",
    "ClusterRegionReport",
    "ClusterResult",
    "FreshNavMeshClusterError",
    "generate_clusters",
    "portal_transition_cost",
]
