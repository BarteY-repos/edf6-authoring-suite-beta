#!/usr/bin/env python3
"""Integrated EDF6 Map Tools fresh-navmesh product pipeline.

This module closes the source-integration gap that existed after V21/V22 while
historical V12 downstream sources were temporarily unavailable.  It composes:

  V20 polygonization -> V19 clustering -> recovered V12 graph costs ->
  recovered V12 active clearance -> recovered V12 HKT -> neutral NVMD

for the single-tile path, and exposes the recovered V12 automatic multi-tile
bundle path (which now automatically uses the retained V19 clustering module).

Mapper intent stays explicit.  The pipeline never infers semantic roles from
geometry and does not enable active NVMD modifiers or general gap+step bridges.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Hashable, Sequence

from fresh_navmesh_ir import BakeOptions
from fresh_navmesh_cluster import ClusterSettings
from fresh_navmesh_forward_pipeline import ForwardNavMeshResult, build_forward_navmesh
from fresh_navmesh_diagnostics import DiagnosticPolicy, analyze_forward_navmesh
from fresh_navmesh_graph_cost import generate_internal_hierarchy_graph_costs
from fresh_navmesh_clearance import build_clearance_seed_data
from fresh_navmesh_hkt_core import build_structural_core, validate_roundtrip
from fresh_navmesh_nvmd import build_no_active_modifier_nvmd, report as nvmd_report
from fresh_navmesh_autotile import build_autotiled_bundle, build_autotiled_bundle_pair

SCHEMA = "EDF6_FRESH_NAVMESH_PRODUCT_PIPELINE_V1"


@dataclass(frozen=True)
class SingleTileProductResult:
    forward: ForwardNavMeshResult
    hkt: bytes
    nvmd: bytes
    report: dict


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_single_tile_product_bundle(
    vertices: Sequence[Sequence[float]],
    triangles: Sequence[Sequence[int]],
    *,
    placement_count: int,
    merge_groups: Sequence[Hashable] | None = None,
    bake_options: BakeOptions | None = None,
    cluster_settings: ClusterSettings | None = None,
    diagnostic_policy: DiagnosticPolicy | None = None,
    unsupported_transitions: Sequence[dict] = (),
    schema_path: Path | None = None,
    navmesh_variant: str | None = None,
    local_convex_fallback: bool = False,
) -> SingleTileProductResult:
    """Build a fully integrated single-tile fresh HKT+neutral-NVMD pair.

    The returned HKT contains the V19 hierarchy partition, recovered V12
    internal hierarchy graph costs, and recovered V12 active clearance seed.
    V20 conservation and V22 mapper diagnostics are part of the same gate.
    """
    return _build_single_tile_products(
        vertices, triangles, placement_count=placement_count, merge_groups=merge_groups,
        bake_options=bake_options, cluster_settings=cluster_settings, diagnostic_policy=diagnostic_policy,
        unsupported_transitions=unsupported_transitions, schema_path=schema_path,
        navmesh_variants=(navmesh_variant,), local_convex_fallback=local_convex_fallback,
    )[0]


def build_single_tile_product_pair(vertices, triangles, **kwargs):
    """LOW/HIGH use one identical topology, graph and clearance computation."""
    return _build_single_tile_products(vertices, triangles, navmesh_variants=("low", "high"), **kwargs)


def _build_single_tile_products(
    vertices, triangles, *, placement_count, navmesh_variants, merge_groups=None,
    bake_options=None, cluster_settings=None, diagnostic_policy=None,
    unsupported_transitions=(), schema_path=None, local_convex_fallback=False,
):
    if placement_count < 0:
        raise ValueError("placement_count must be >= 0")
    forward = build_forward_navmesh(
        vertices,
        triangles,
        merge_groups=merge_groups,
        bake_options=bake_options,
        cluster_settings=cluster_settings, local_convex_fallback=local_convex_fallback,
    )
    graph = generate_internal_hierarchy_graph_costs(forward.ir, forward.clusters)
    clearance = build_clearance_seed_data(forward.ir)
    nvmd = build_no_active_modifier_nvmd(placement_count=placement_count, tile_count=1)
    diagnostics = analyze_forward_navmesh(
        forward,
        source_merge_groups=merge_groups,
        policy=diagnostic_policy,
        unsupported_transitions=unsupported_transitions,
    )
    status = "PASS" if diagnostics["pass"] else "POLICY_FAIL"
    results = []
    for navmesh_variant in navmesh_variants:
        hkt, hkt_report = build_structural_core(
            forward.ir,
            schema_path,
            clusters=forward.clusters,
            clearance_seed=clearance,
            graph_costs=graph,
            navmesh_variant=navmesh_variant,
        )
        roundtrip = validate_roundtrip(
            forward.ir,
            hkt,
            clusters=forward.clusters,
            clearance_seed=clearance,
            graph_costs=graph,
        )
        report = {
            "schema": SCHEMA,
            "status": status,
            "pipeline": [
                "V20_CHECKED_POLYGONIZATION",
                "FRESH_NAVMESH_IR_V2",
                "V19_NATIVE_LIKE_CLUSTERING",
                "V12_INTERNAL_HIERARCHY_GRAPH_COST",
                "V12_ACTIVE_CLEARANCE_SEED",
                "V12_HKT_STRUCTURAL_CORE",
                "V12_NEUTRAL_NVMD",
                "V22_MAPPER_DIAGNOSTICS",
            ],
            "single_tile": True,
            "placement_count": int(placement_count),
            "forward": forward.to_dict(),
            "diagnostics": copy.deepcopy(diagnostics),
            "graph": {
                "clusters": int(graph.cluster_count),
                "directed_edges": len(graph.edges),
            },
            "clearance": {
                "face_offsets": len(clearance.face_offsets),
                "serialized_data_bytes": (
                    len(clearance.edge_pair_clearances)
                    + 2 * len(clearance.mcp_data)
                    + len(clearance.vertex_clearances)
                ),
                "pair_bytes": len(clearance.edge_pair_clearances),
                "mcp_entries": len(clearance.mcp_data),
                "vertex_bytes": len(clearance.vertex_clearances),
            },
            "hkt": {
                "bytes": len(hkt),
                "sha256": _sha(hkt),
                "roundtrip": roundtrip,
                "writer": hkt_report,
            },
            "nvmd": nvmd_report(nvmd),
            "runtime_qualification": {
                "v12_v16_basic_authored_navigation": "RUNTIME_PASS_ON_PRIOR_FORWARD_TOPOLOGY",
                "v19_v20_plus_v12_combined_bytes": "OFFLINE_INTEGRATED__DIRECT_RUNTIME_PENDING",
                "terrain_physical_profile": "V16_RUNTIME_PASS_TERRAIN_WALKABLE_V1",
            },
            "fail_closed": {
                "active_nvmd_modifiers": True,
                "general_gap_step_combined": True,
                "geometry_role_inference": True,
            },
        }
        results.append(SingleTileProductResult(forward, hkt, nvmd, report))

    return tuple(results)


def build_multitile_product_bundle(
    vertices: Sequence[Sequence[float]],
    triangles: Sequence[Sequence[int]],
    *,
    placement_count: int,
    bake_options: BakeOptions | None = None,
    partition_settings=None,
    bounds=None,
    schema_path: Path | None = None,
    navmesh_variant: str | None = None,
    merge_groups: Sequence[Hashable] | None = None,
    local_convex_fallback: bool = False,
    max_output_arity: int = 128,
):
    """Expose the recovered V12 authored-geometry -> multi-tile HKT/NVMD path.

    The V19 cluster module is resolved dynamically by the recovered V12 streaming
    stage, so this wrapper upgrades clustering without duplicating tiling logic.
    """
    hkt, nvmd, downstream = build_autotiled_bundle(
        vertices,
        triangles,
        placement_count=placement_count,
        bake_options=bake_options,
        partition_settings=partition_settings,
        bounds=bounds,
        schema_path=schema_path,
        navmesh_variant=navmesh_variant,
        merge_groups=merge_groups,local_convex_fallback=local_convex_fallback,
        max_output_arity=max_output_arity,
    )
    return _multitile_product_result(hkt,nvmd,downstream)


def build_multitile_product_pair(vertices,triangles,**kwargs):
    """Emit both runtime variants from the same prepared automatic tile mesh."""
    return tuple(_multitile_product_result(*result) for result in build_autotiled_bundle_pair(vertices,triangles,**kwargs))


def _multitile_product_result(hkt,nvmd,downstream):
    return hkt, nvmd, {
        "schema": SCHEMA,
        "status": "PASS",
        "single_tile": False,
        "pipeline": [
            "V12_AUTO_PARTITION_AND_CLIP",
            "FRESH_NAVMESH_POLYGON_IR",
            "V19_NATIVE_LIKE_CLUSTERING",
            "V12_INTERNAL_GRAPH_AND_ACTIVE_CLEARANCE",
            "V12_AUTO_STREAMING_SEAMS",
            "V12_MULTITILE_HKT_AND_NEUTRAL_NVMD",
        ],
        "downstream": downstream,
        "hkt": {"bytes": len(hkt), "sha256": _sha(hkt)},
        "nvmd": {"bytes": len(nvmd), "sha256": _sha(nvmd)},
        "runtime_qualification": "OFFLINE_INTEGRATED__MULTITILE_DIRECT_RUNTIME_PENDING",
    }


__all__ = [
    "SCHEMA",
    "SingleTileProductResult",
    "build_single_tile_product_bundle",
    "build_single_tile_product_pair",
    "build_multitile_product_bundle",
    "build_multitile_product_pair",
]
