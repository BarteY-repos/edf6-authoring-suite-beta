#!/usr/bin/env python3
"""Automatic source-owned streaming/seam assembly for fresh EDF6 navmesh tiles.

This is the higher-level companion to ``fresh_navmesh_multitile.py``.
It intentionally reuses only contracts already recovered offline:

- automatic outdoor section UID = final tile ordinal (0..N-1);
- internal clusters and hierarchy graph costs come from the source-owned
  cluster/path-search backends;
- streaming quick-match uses reversed boundary-edge endpoints with the native
  ``streamingEdgeMatchTolerance`` (0.1 by default);
- seam GraphConnection costs are symmetric Euclidean distances between graph
  node positions and are quantized by the low-level writer via
  ``hkHalf16::setReal<true>`` semantics.

The full Havok fuzzy ``calculateConnectivity`` fallback is deliberately NOT
reimplemented here yet.  Auto-authored tiles are expected to have matching
split-boundary geometry; ambiguous quick matches fail closed rather than
silently inventing a seam.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
import math
from pathlib import Path
import sys
from typing import Iterable, Sequence

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from fresh_navmesh_ir import FreshNavMeshIR
from fresh_navmesh_cluster import ClusterResult, generate_clusters
from fresh_navmesh_clearance import build_clearance_seed_data
from fresh_navmesh_graph_cost import (
    HierarchyGraphCostResult,
    generate_internal_hierarchy_graph_costs,
    graph_position_distance,
)
from fresh_navmesh_multitile import TileSpec, MeshSeam, SeamSpec

SCHEMA = "EDF6_FRESH_NAVMESH_AUTO_STREAMING_V1"
DEFAULT_STREAMING_EDGE_MATCH_TOLERANCE = 0.1


class FreshNavMeshAutoStreamingError(ValueError):
    pass


@dataclass(frozen=True)
class AutoTileBuild:
    tile: TileSpec
    clusters: ClusterResult
    graph_costs: HierarchyGraphCostResult


@dataclass(frozen=True)
class AutoStreamingResult:
    tiles: tuple[TileSpec, ...]
    seams: tuple[SeamSpec, ...]
    edge_match_tolerance: float

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "status": "OFFLINE_FORWARD_AUTO_STREAMING_QUICKMATCH__RUNTIME_UNQUALIFIED",
            "tile_uids": [int(t.uid) for t in self.tiles],
            "seams": [
                {
                    "a_tile": int(s.a_tile),
                    "b_tile": int(s.b_tile),
                    "uids": [int(self.tiles[s.a_tile].uid), int(self.tiles[s.b_tile].uid)],
                    "mesh_connections": len(s.mesh_connections),
                    "graph_connections": len(s.graph_costs),
                }
                for s in self.seams
            ],
            "edge_match_tolerance": float(self.edge_match_tolerance),
            "contracts": {
                "automatic_outdoor_uid": "FINAL_TILE_ORDINAL_0_TO_N_MINUS_1__NATIVE_OUTDOOR_CORPUS",
                "mesh_seam_match": "HAVOK_QUICKMATCH_REVERSED_ENDPOINTS_COMPONENTWISE_TOLERANCE",
                "seam_graph_cost": "SYMMETRIC_EUCLIDEAN_GRAPH_NODE_DISTANCE__LOW_LEVEL_HKHALF16_SETREAL_TRUE",
                "full_fuzzy_connectivity": "FAIL_CLOSED_NOT_IMPLEMENTED",
                "per_tile_clearance_seed": "SOURCE_OWNED_NATIVE_SHAPED_ACTIVE_CACHE",
            },
        }


def _effective_positions(tile: TileSpec) -> tuple[tuple[float, float, float], ...]:
    if tile.representative_positions is not None:
        return tuple(tuple(float(x) for x in p) for p in tile.representative_positions)
    return tuple(tuple(float(x) for x in tile.ir.faces[int(fi)].centroid) for fi in tile.representative_faces)


def make_auto_tile(ir: FreshNavMeshIR, uid: int) -> AutoTileBuild:
    """Cluster one final tile and generate its internal hierarchy graph."""
    clusters = generate_clusters(ir)
    graph = generate_internal_hierarchy_graph_costs(ir, clusters)
    # Low-level TileSpec wants the actual graph-direction keys.  The graph
    # backend has already applied the native hierarchy direction reversal.
    internal = {(int(e.source_cluster), int(e.target_cluster)): float(e.raw_cost) for e in graph.edges}
    tile = TileSpec(
        int(uid),
        ir,
        tuple(int(x) for x in clusters.cluster_of_face),
        tuple(int(x) for x in clusters.representative_faces),
        internal,
        tuple(tuple(float(x) for x in p) for p in clusters.representative_positions),
        build_clearance_seed_data(ir),
    )
    tile.validate()
    return AutoTileBuild(tile, clusters, graph)


def make_auto_tiles(irs: Sequence[FreshNavMeshIR]) -> tuple[AutoTileBuild, ...]:
    if not irs:
        raise FreshNavMeshAutoStreamingError("at least one final tile is required")
    # Native outdoor auto-split controls use final NavMesh variant ordinal as
    # section UID. Explicit/modular callers remain free to use low-level APIs.
    return tuple(make_auto_tile(ir, i) for i, ir in enumerate(irs))


def _boundary_edges(ir: FreshNavMeshIR):
    for ei, he in enumerate(ir.half_edges):
        if he.twin is not None:
            continue
        a = ir.vertices[he.start]
        b = ir.vertices[he.end]
        yield ei, he.face, he.local_edge, a, b


def _dist2(a, b) -> float:
    return sum((float(a[i]) - float(b[i])) ** 2 for i in range(3))


def _all_equal3(a, b, tol: float) -> bool:
    return all(abs(float(a[i]) - float(b[i])) <= tol for i in range(3))


def _bin(v, tol: float) -> tuple[int, int, int]:
    return tuple(int(math.floor(float(v[i]) / tol)) for i in range(3))


def _neighbor_bins(key: tuple[int, int, int]):
    for dx, dy, dz in product((-1, 0, 1), repeat=3):
        yield key[0] + dx, key[1] + dy, key[2] + dz


def _quick_matches(a: TileSpec, b: TileSpec, tol: float) -> tuple[MeshSeam, ...]:
    if not (tol > 0.0 and math.isfinite(tol)):
        raise FreshNavMeshAutoStreamingError("edge match tolerance must be finite and > 0")
    min_len2 = (2.0 * tol) ** 2
    bedges = list(_boundary_edges(b.ir))
    by_end: dict[tuple[int, int, int], list[tuple]] = {}
    for row in bedges:
        _, _, _, p, q = row
        if _dist2(p, q) < min_len2:
            continue
        by_end.setdefault(_bin(q, tol), []).append(row)

    candidates: dict[int, list[tuple]] = {}
    arows = list(_boundary_edges(a.ir))
    for ae, af, al, ap, aq in arows:
        if _dist2(ap, aq) < min_len2:
            continue
        rows = []
        for key in _neighbor_bins(_bin(ap, tol)):
            for brow in by_end.get(key, ()):  # B.end ~= A.start
                be, bf, bl, bp, bq = brow
                if _all_equal3(ap, bq, tol) and _all_equal3(bp, aq, tol):
                    rows.append(brow)
        # Deterministic + strict fail-closed ambiguity handling. Havok's full
        # matcher can resolve conflicts; this bounded quick-match layer does not
        # pretend to reproduce that fallback.
        uniq = {(r[0], r[1], r[2]): r for r in rows}
        if len(uniq) > 1:
            raise FreshNavMeshAutoStreamingError(
                f"ambiguous streaming quick-match for A edge {ae}: {sorted(uniq)}"
            )
        if uniq:
            candidates[ae] = [next(iter(uniq.values()))]

    # Also ensure one B boundary edge is not consumed twice.
    used_b: dict[int, int] = {}
    out: list[MeshSeam] = []
    for ae in sorted(candidates):
        be, bf, bl, _, _ = candidates[ae][0]
        if be in used_b:
            raise FreshNavMeshAutoStreamingError(
                f"ambiguous streaming quick-match: B edge {be} matched by A edges {used_b[be]} and {ae}"
            )
        used_b[be] = ae
        he = a.ir.half_edges[ae]
        out.append(MeshSeam(int(he.face), int(he.local_edge), int(bf), int(bl)))
    return tuple(out)


def _seam_graph_costs(a: TileSpec, b: TileSpec, mesh: Sequence[MeshSeam]):
    pa = _effective_positions(a)
    pb = _effective_positions(b)
    pairs: set[tuple[int, int]] = set()
    for m in mesh:
        ca = int(a.cluster_indices[m.a_face])
        cb = int(b.cluster_indices[m.b_face])
        pairs.add((ca, cb))
    out = {}
    for ca, cb in sorted(pairs):
        d = float(graph_position_distance(pa[ca], pb[cb]))
        # Native streaming GraphConnection uses the same Euclidean node
        # distance in both directions.
        out[(ca, cb)] = (d, d)
    return out


def generate_auto_seams(
    tiles: Sequence[TileSpec],
    *,
    edge_match_tolerance: float = DEFAULT_STREAMING_EDGE_MATCH_TOLERANCE,
) -> tuple[SeamSpec, ...]:
    if len(tiles) < 2:
        return ()
    for tile in tiles:
        tile.validate()
    if not (edge_match_tolerance > 0.0 and math.isfinite(edge_match_tolerance)):
        raise FreshNavMeshAutoStreamingError("edge match tolerance must be finite and > 0")
    # Matching requires both endpoints to be within tolerance on every axis.
    # This rejects disjoint tile pairs without rebuilding their edge bins.
    bounds = [(tuple(min(v[k] for v in tile.ir.vertices) for k in range(3)),
               tuple(max(v[k] for v in tile.ir.vertices) for k in range(3)))
              for tile in tiles]
    seams: list[SeamSpec] = []
    for i in range(len(tiles)):
        lo_a, hi_a = bounds[i]
        for j in range(i + 1, len(tiles)):
            lo_b, hi_b = bounds[j]
            if any(lo_b[k] - hi_a[k] > edge_match_tolerance or
                   lo_a[k] - hi_b[k] > edge_match_tolerance for k in range(3)):
                continue
            mesh = _quick_matches(tiles[i], tiles[j], edge_match_tolerance)
            if not mesh:
                continue
            costs = _seam_graph_costs(tiles[i], tiles[j], mesh)
            seams.append(SeamSpec(i, j, mesh, costs))
    return tuple(seams)


def build_auto_streaming(
    irs: Sequence[FreshNavMeshIR],
    *,
    edge_match_tolerance: float = DEFAULT_STREAMING_EDGE_MATCH_TOLERANCE,
) -> AutoStreamingResult:
    built = make_auto_tiles(irs)
    tiles = tuple(x.tile for x in built)
    seams = generate_auto_seams(tiles, edge_match_tolerance=edge_match_tolerance)
    return AutoStreamingResult(tiles, seams, edge_match_tolerance)


__all__ = [
    "SCHEMA",
    "DEFAULT_STREAMING_EDGE_MATCH_TOLERANCE",
    "FreshNavMeshAutoStreamingError",
    "AutoTileBuild",
    "AutoStreamingResult",
    "make_auto_tile",
    "make_auto_tiles",
    "generate_auto_seams",
    "build_auto_streaming",
]
