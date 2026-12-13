#!/usr/bin/env python3
"""Research-only structural EDF6 HKT core emitter for fresh authored navmesh IR.

This is deliberately NOT a runtime candidate.  It proves only that source-owned
fresh topology can be encoded into the modern EDF6/Havok-2020 tagfile object
model with a reconstructed symbolic TYPE schema and read back losslessly.

The structural writer supports both the runtime-evidenced null-clearance
profile and the source-owned native-shaped active-clearance dataset used by the
current product pipeline. Multi-tile streaming is emitted by the companion
writer; active NVMD placement-modifier semantics remain fail-closed.  The cached static-tree face iterator is
rebuilt source-only with the retained,
byte-exact-qualified Aabb6 /226 codec; no source/native target tree bytes are
copied.  The target directed graph is represented by one bounded single-tile
cluster, not by the IR face-transition helper graph.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
_BACKEND = _HERE.parent
_RUNTIME = _BACKEND / "Backends" / "full_map_v3" / "CompilerRuntime"
for _p in (_HERE, _RUNTIME):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from fresh_navmesh_ir import FreshNavMeshIR, build_fresh_navmesh_ir_from_source, load_source_json
from fresh_navmesh_cluster import ClusterResult, generate_clusters
from fresh_navmesh_clearance import ClearanceSeedData
from fresh_navmesh_graph_cost import HierarchyGraphCostResult, generate_internal_hierarchy_graph_costs
from havok2020_navmesh_type_schema import load_schema, schema_effective_alignments
from havok2020_serializer import Ser, build_payload2
from aabb6_static_tree import encode_tree as build_aabb6_tree, validate_tree as validate_aabb6_tree
from tagreader2015 import (
    TagReader, KIND_VOID, KIND_OPAQUE, KIND_BOOL, KIND_STRING, KIND_INT,
    KIND_FLOAT, KIND_POINTER, KIND_RECORD, KIND_ARRAY, KIND_MASK,
    FMT_INT_BITS_SHIFT, FMT_SIGNED,
)

SCHEMA = "EDF6_FRESH_NAVMESH_HKT_STRUCTURAL_CORE_V2"
CANONICAL_TYPE_SHA256 = "1cb8d28487cb5c341dc77e4d758bc4e24c565b911e5b2b03cf0b7f7cad4f2ef9"

# Runtime-targeted LOW/HIGH root hkaiNavMesh AABB contract.  Retained native
# EDF6 corpus authority covers 227/227 audited navmesh tiles: LOW expands the
# final tile geometry/static-tree domain by 10 units in XYZ and carries W
# [-10,+10]; HIGH uses 2 units and W [-2,+2].  The legacy structural profile
# remains available by passing navmesh_variant=None so historical offline
# fixture hashes do not change implicitly.
NAVMESH_RUNTIME_VARIANT_PADDING = {"low": 10.0, "high": 2.0}


def _default_schema_path() -> Path:
    return _BACKEND / "Schemas" / "edf6_navmesh_havok_2020_schema_v1.json"


def _aabb(ir: FreshNavMeshIR) -> tuple[list[float], list[float]]:
    """Legacy structural-only root profile retained for hash compatibility."""
    mins = [min(v[i] for v in ir.vertices) for i in range(3)]
    maxs = [max(v[i] for v in ir.vertices) for i in range(3)]
    return mins + [-10.0], maxs + [10.0]


def normalize_navmesh_variant(navmesh_variant: str | None) -> str | None:
    if navmesh_variant is None:
        return None
    v = str(navmesh_variant).strip().lower()
    if v not in NAVMESH_RUNTIME_VARIANT_PADDING:
        raise ValueError(f"unknown navmesh_variant {navmesh_variant!r}; expected 'low' or 'high'")
    return v


def root_navmesh_aabb(
    ir: FreshNavMeshIR, navmesh_variant: str | None = None
) -> tuple[list[float], list[float]]:
    """Return root hkaiNavMesh AABB for legacy or explicit runtime profile.

    ``None`` preserves the historical structural writer: exact XYZ geometry
    bounds and W [-10,+10].  Explicit LOW/HIGH is the runtime-targeted native
    profile and expands *each emitted tile* in XYZ by the retained corpus
    padding while applying the matching W sentinel.
    """
    v = normalize_navmesh_variant(navmesh_variant)
    if v is None:
        return _aabb(ir)
    pad = NAVMESH_RUNTIME_VARIANT_PADDING[v]
    mins = [min(p[i] for p in ir.vertices) - pad for i in range(3)]
    maxs = [max(p[i] for p in ir.vertices) + pad for i in range(3)]
    return mins + [-pad], maxs + [pad]


def _cluster_centroid(ir: FreshNavMeshIR) -> tuple[float, float, float, float]:
    n = len(ir.faces)
    if not n:
        raise ValueError("fresh HKT core requires at least one walkable face")
    return (
        sum(f.centroid[0] for f in ir.faces) / n,
        sum(f.centroid[1] for f in ir.faces) / n,
        sum(f.centroid[2] for f in ir.faces) / n,
        0.0,
    )



def attach_clearance_seed_dataset(s, nav_ref: int, ir: FreshNavMeshIR, clearance_seed: ClearanceSeedData | None) -> None:
    """Attach a native-shaped unfiltered clearance seed dataset to one navmesh."""
    if clearance_seed is None:
        return
    if len(clearance_seed.face_offsets) != len(ir.faces):
        raise ValueError("clearance faceOffsets count does not match navmesh faces")
    if len(clearance_seed.mcp_data) != len(ir.half_edges):
        raise ValueError("clearance mcpData count does not match navmesh edges")
    if len(clearance_seed.vertex_clearances) != len(ir.vertices):
        raise ValueError("clearance vertexClearances count does not match navmesh vertices")
    face_offsets_ref = s.allocate_array(
        "int", len(clearance_seed.face_offsets),
        struct.pack("<" + "i" * len(clearance_seed.face_offsets), *clearance_seed.face_offsets),
    )
    edge_pair_ref = s.allocate_array(
        "hkUint8", len(clearance_seed.edge_pair_clearances), bytes(clearance_seed.edge_pair_clearances)
    )
    mcp_raw = bytearray()
    for interpolant, clearance in clearance_seed.mcp_data:
        mcp_raw += bytes((int(interpolant) & 0xFF, int(clearance) & 0xFF))
    mcp_ref = s.allocate_array(
        "hkaiNavMeshClearanceCache::McpDataInteger", len(clearance_seed.mcp_data), mcp_raw
    )
    vertex_ref = s.allocate_array(
        "hkUint8", len(clearance_seed.vertex_clearances), bytes(clearance_seed.vertex_clearances)
    )
    cache_ref = s.allocate_object("hkaiNavMeshClearanceCache", bytearray(40))
    prof = clearance_seed.profile
    s.overwrite(cache_ref, 0, struct.pack(
        "<4f", float(prof.ceiling), float(prof.bias), float(prof.int_to_real), float(prof.real_to_int)
    ))
    s.patch(cache_ref, 16, face_offsets_ref)
    s.patch(cache_ref, 20, edge_pair_ref)
    s.overwrite(cache_ref, 24, struct.pack("<i", int(clearance_seed.unused_edge_pair_elements)))
    s.patch(cache_ref, 28, mcp_ref)
    s.patch(cache_ref, 32, vertex_ref)
    s.overwrite(cache_ref, 36, struct.pack("<i", int(clearance_seed.uncalculated_faces_lower_bound)))
    cache_data_ref = s.allocate_array("hkaiNavMeshClearanceCacheSeeding::CacheData", 1, bytearray(8))
    s.overwrite(cache_data_ref, 0, struct.pack("<I", 0))
    s.patch(cache_data_ref, 4, cache_ref)
    cache_set_ref = s.allocate_object("hkaiNavMeshClearanceCacheSeeding::CacheDataSet", bytearray(4))
    s.patch(cache_set_ref, 0, cache_data_ref)
    s.patch(nav_ref, 96, cache_set_ref)


def build_structural_core(
    ir: FreshNavMeshIR,
    schema_path: Path | None = None,
    *,
    clusters: ClusterResult | None = None,
    clearance_seed: ClearanceSeedData | None = None,
    graph_costs: HierarchyGraphCostResult | None = None,
    navmesh_variant: str | None = None,
) -> tuple[bytes, dict]:
    """Encode a bounded single-tile modern tagfile from fresh IR.

    This emits geometry/topology, a fresh rebuilt Aabb6 static tree and either
    the supplied clustered hierarchy or the legacy one-cluster graph.  The HKT
    accepts an optional source-owned native-shaped clearance seed; passing None
    preserves the runtime-evidenced null-clearance contract. Multi-tile
    streaming and active NVMD modifier baking remain separate/fail-closed here.
    """
    ir.validate()
    navmesh_variant = normalize_navmesh_variant(navmesh_variant)
    schema_path = schema_path or _default_schema_path()
    schema, type_branch, type_by_name = load_schema(schema_path)

    import hashlib
    type_sha = hashlib.sha256(type_branch).hexdigest()
    if type_sha != CANONICAL_TYPE_SHA256 or len(type_branch) != 3960:
        raise ValueError(f"unexpected NAVMESH TYPE branch: bytes={len(type_branch)} sha256={type_sha}")

    s = Ser(type_by_name, type_alignments=schema_effective_alignments(schema))
    root = s.allocate_object("hkRootLevelContainer", bytearray(4))

    # Vertices: target physical hkVector4 array.
    vraw = bytearray()
    for x, y, z in ir.vertices:
        vraw += struct.pack("<4f", x, y, z, 0.0)
    vref = s.allocate_array("hkVector4", len(ir.vertices), vraw)

    # Faces: variable-arity ordered polygon loops.  Legacy structural calls
    # retain the frozen one-cluster fixture; the new clustered path supplies a
    # source-owned forward hierarchy partition explicitly.
    if clusters is not None:
        if len(clusters.cluster_of_face) != len(ir.faces):
            raise ValueError("cluster partition size does not match fresh IR face count")
        cluster_of_face = clusters.cluster_of_face
    else:
        cluster_of_face = (0,) * len(ir.faces)

    # Half-edges are emitted face-major by the IR, so startEdgeIndex is the
    # cumulative arity prefix rather than the old triangle-only fi*3 shortcut.
    fraw = bytearray(16 * len(ir.faces))
    face_ranges: list[tuple[int, int]] = []
    edge_cursor = 0
    for fi, face in enumerate(ir.faces):
        arity = len(face.vertices)
        if not 3 <= arity <= 0xFFFF:
            raise ValueError(f"face {fi} arity {arity} cannot be serialized as target uint16 numEdges")
        for le in range(arity):
            ei = edge_cursor + le
            if ei >= len(ir.half_edges):
                raise ValueError(f"face {fi} edge range exceeds half-edge array")
            he = ir.half_edges[ei]
            if he.face != fi or he.local_edge != le:
                raise ValueError(f"IR half-edge layout is not face-major at face {fi} local edge {le}")
        face_ranges.append((edge_cursor, arity))
        cluster_index = int(cluster_of_face[fi])
        if not 0 <= cluster_index <= 0xFFFF:
            raise ValueError(f"face {fi} cluster index {cluster_index} is outside uint16 range")
        struct.pack_into("<iiHHHH", fraw, fi * 16,
                         edge_cursor, -1, arity, 0, cluster_index, 0)
        edge_cursor += arity
    if edge_cursor != len(ir.half_edges):
        raise ValueError(f"face ranges cover {edge_cursor} half-edges, IR stores {len(ir.half_edges)}")
    fref = s.allocate_array("hkaiNavMesh::Face", len(ir.faces), fraw)

    # Edges: half-edge adjacency maps directly to opposite edge/face identity.
    eraw = bytearray(20 * len(ir.half_edges))
    for ei, he in enumerate(ir.half_edges):
        opp_e = 0xFFFFFFFF if he.twin is None else he.twin
        opp_f = 0xFFFFFFFF if he.twin is None else ir.half_edges[he.twin].face
        struct.pack_into("<IIII", eraw, ei * 20,
                         he.start, he.end, opp_e, opp_f)
        # Profile candidate only: observed compatible NAVMESH edge class uses 4;
        # keep it explicit in metadata and do not present it as a universal law.
        eraw[ei * 20 + 16] = 4
        eraw[ei * 20 + 17] = 0
        struct.pack_into("<H", eraw, ei * 20 + 18, 0)
    eref = s.allocate_array("hkaiNavMesh::Edge", len(ir.half_edges), eraw)

    face_data = s.allocate_array("int", len(ir.faces), struct.pack("<" + "i" * len(ir.faces), *([1] * len(ir.faces))))
    edge_data = s.allocate_array("int", len(ir.half_edges), struct.pack("<" + "i" * len(ir.half_edges), *([0] * len(ir.half_edges))))

    nav = s.allocate_object("hkaiNavMesh", bytearray(112))
    s.patch(nav, 0, fref)
    s.patch(nav, 4, eref)
    s.patch(nav, 8, vref)
    s.patch(nav, 16, face_data)
    s.patch(nav, 20, edge_data)
    s.overwrite(nav, 24, struct.pack("<II", 1, 1))
    s.overwrite(nav, 32, b"\0")
    amin, amax = root_navmesh_aabb(ir, navmesh_variant)
    s.overwrite(nav, 48, struct.pack("<8f", *(amin + amax)))
    s.overwrite(nav, 80, struct.pack("<f", 0.0))
    s.overwrite(nav, 84, struct.pack("<I", 0))
    # Fresh target query tree.  This reuses the independently reconstructed
    # Aabb6 /226 generator recovered from the native-semantic branch; no source
    # or native target tree bytes are copied.
    tree_nav = {
        "vertices": [list(v) + [0.0] for v in ir.vertices],
        "faces": [
            {"startEdgeIndex": start, "numEdges": arity}
            for start, arity in face_ranges
        ],
        "edges": [
            {"a": he.start, "b": he.end}
            for he in ir.half_edges
        ],
    }
    built_tree = build_aabb6_tree(tree_nav)
    tree_gate = validate_aabb6_tree(built_tree)
    if not tree_gate["pass"]:
        raise RuntimeError("fresh Aabb6 static-tree validation failed: " + "; ".join(tree_gate["errors"]))
    nodes_ref = s.allocate_array(
        "hkcdCompressedAabbCodecs::Aabb6BytesCodec",
        len(built_tree["nodes"]),
        built_tree["raw_nodes"],
    )
    dmin, dmax = built_tree["domain"]
    impl_ref = s.allocate_object("hkcdStaticAabbTree::Impl", bytearray(48))
    s.patch(impl_ref, 0, nodes_ref)
    s.overwrite(impl_ref, 16, struct.pack(
        "<8f",
        float(dmin[0]), float(dmin[1]), float(dmin[2]), 0.0,
        float(dmax[0]), float(dmax[1]), float(dmax[2]), 0.0,
    ))
    wrapper_ref = s.allocate_object("hkcdStaticAabbTree", bytearray(4))
    s.patch(wrapper_ref, 0, impl_ref)
    iterator_ref = s.allocate_object("hkaiNavMeshStaticTreeFaceIterator", bytearray(4))
    s.patch(iterator_ref, 0, wrapper_ref)
    s.patch(nav, 92, iterator_ref)

    # Optional source-owned native-shaped clearance seeding dataset.
    # Keeping this path optional preserves frozen structural/null-clearance
    # fixture bytes while allowing fresh authored active-cache emission.
    attach_clearance_seed_dataset(s, nav, ir, clearance_seed)

    # Cluster graph. Legacy structural fixtures intentionally retain their
    # frozen one-node/zero-edge graph. Clustered fresh authoring uses the
    # source-owned hierarchy path-search backend and serializes native-shaped
    # directed graph edges with hkHalf16 costs.
    if clusters is None:
        if graph_costs is not None:
            raise ValueError("graph_costs require a nontrivial cluster partition")
        graph_positions = [_cluster_centroid(ir)]
        graph_costs_effective = None
    else:
        graph_positions = [(*p, 0.0) for p in clusters.representative_positions]
        graph_costs_effective = graph_costs or generate_internal_hierarchy_graph_costs(ir, clusters)
        if graph_costs_effective.cluster_count != clusters.cluster_count:
            raise ValueError("graph cost cluster count does not match cluster partition")

    praw = bytearray()
    for pos in graph_positions:
        praw += struct.pack("<4f", *pos)
    pos_ref = s.allocate_array("hkVector4", len(graph_positions), praw)

    outgoing = {i: [] for i in range(len(graph_positions))}
    if graph_costs_effective is not None:
        for edge in graph_costs_effective.edges:
            if not (0 <= edge.source_cluster < len(graph_positions) and 0 <= edge.target_cluster < len(graph_positions)):
                raise ValueError("graph edge cluster index out of range")
            outgoing[edge.source_cluster].append(edge)

    nraw = bytearray(8 * len(graph_positions))
    geraw = bytearray()
    edge_cursor_graph = 0
    for cluster_index in range(len(graph_positions)):
        rows = sorted(outgoing[cluster_index], key=lambda e: e.target_cluster)
        struct.pack_into("<ii", nraw, cluster_index * 8, edge_cursor_graph, len(rows))
        for edge in rows:
            geraw += struct.pack("<HHI", int(edge.stored_bits), 0, int(edge.target_cluster))
            edge_cursor_graph += 1
    node_ref = s.allocate_array("hkaiDirectedGraphExplicitCost::Node", len(graph_positions), nraw)
    graph_edge_ref = (
        s.allocate_array("hkaiDirectedGraphExplicitCost::Edge", edge_cursor_graph, bytes(geraw))
        if edge_cursor_graph else 0
    )
    graph = s.allocate_object("hkaiDirectedGraphExplicitCost", bytearray(40))
    s.patch(graph, 0, pos_ref)
    s.patch(graph, 4, node_ref)
    if graph_edge_ref:
        s.patch(graph, 8, graph_edge_ref)
    s.overwrite(graph, 20, struct.pack("<II", 0, 0))
    s.overwrite(graph, 32, struct.pack("<I", 0))

    # Runtime-qualified EDF6 navmesh root contract retains a third named
    # variant for the query mediator even when no mediator object is serialized.
    # The variant reference is deliberately null; RC1->RC3 runtime authority
    # proved this exact NavMesh0 / Graph0 / null Mediator0 triplet.
    records = [
        ("NavMesh0", "hkaiNavMesh", nav),
        ("Graph0", "hkaiDirectedGraphExplicitCost", graph),
        ("Mediator0", "hkaiQueryMediator", 0),
    ]
    nv = s.allocate_array("hkRootLevelContainer::NamedVariant", len(records), bytearray(12 * len(records)))
    for i, (name, cls, ref) in enumerate(records):
        s.patch(nv, i * 12 + 0, s.str_item(name))
        s.patch(nv, i * 12 + 4, s.str_item(cls))
        s.patch(nv, i * 12 + 8, ref)
    s.patch(root, 0, nv)

    payload = build_payload2(bytes(s.data), type_branch, s.items)
    report = {
        "schema": SCHEMA,
        "status": "STRUCTURAL_CORE_TAGFILE_ONLY__NOT_RUNTIME_CANDIDATE",
        "type_schema": schema.get("schema_name"),
        "type_branch_bytes": len(type_branch),
        "type_branch_sha256": type_sha,
        "navmesh": {
            "vertices": len(ir.vertices),
            "faces": len(ir.faces),
            "edges": len(ir.half_edges),
            "face_arity": {
                "min": min(len(f.vertices) for f in ir.faces),
                "max": max(len(f.vertices) for f in ir.faces),
                "polygon_faces_gt3": sum(len(f.vertices) > 3 for f in ir.faces),
                "source_topology": ir.source_topology,
            },
            "face_data_profile": "all 1 (bounded compatibility profile candidate)",
            "edge_data_profile": "all 0 (bounded compatibility profile candidate)",
            "edge_flags_profile": "4 (bounded compatibility profile candidate)",
            "cluster_count": len(graph_positions),
            "cluster_graph_edges": edge_cursor_graph,
            "cluster_graph": (
                "TRIVIAL_SINGLE_CLUSTER_ZERO_EDGE_EXPERIMENT"
                if clusters is None
                else "SOURCE_OWNED_CLUSTER_PARTITION_REP_POSITIONS_AND_INTERNAL_GRAPH_COSTS"
            ),
            "cluster_partition": None if clusters is None else clusters.to_dict(),
            "streaming_sets": 0,
            "cached_face_iterator": "FRESH_REBUILT_AABB6_STATIC_TREE",
            "static_tree": {
                "nodes": tree_gate["nodes"],
                "faces": tree_gate["faces"],
                "internal": tree_gate["internal"],
                "leaves": tree_gate["leaves"],
                "codec": "Aabb6 quadratic parent-relative /226",
                "source_or_native_tree_bytes_copied": False,
                "validation": "PASS",
            },
            "clearance_cache_seeding_dataset": (
                "SOURCE_OWNED_NATIVE_SHAPED_V1" if clearance_seed is not None else None
            ),
            "clearance_profile": (
                "NATIVE_EDF6_UNFILTERED_CEILING10_V1" if clearance_seed is not None else
                "NULL_PRECOMPUTED_SEED__RETAINED_EVIDENCE_BACKED__FRESH_RUNTIME_UNQUALIFIED"
            ),
            "fresh_nvmd": "SEPARATE_BOUNDED_NO_ACTIVE_MODIFIER_PROFILE_AVAILABLE",
            "root_aabb_profile": {
                "mode": "LEGACY_STRUCTURAL_EXACT_XYZ_W10" if navmesh_variant is None else f"RUNTIME_{navmesh_variant.upper()}",
                "navmesh_variant": navmesh_variant,
                "min": amin,
                "max": amax,
                "xyz_padding": None if navmesh_variant is None else NAVMESH_RUNTIME_VARIANT_PADDING[navmesh_variant],
                "w_profile": [amin[3], amax[3]],
            },
            "aabb_w_profile": [amin[3], amax[3]],
        },
        "ir_face_transition_graph_serialized_as_target_cluster_graph": False,
        "runtime_blockers": {
            "cluster_generation": (
                "LEGACY_TRIVIAL_SINGLE_CLUSTER_FIXTURE"
                if clusters is None
                else "CLOSED_OFFLINE_SOURCE_OWNED_FORWARD_ALGORITHM__RUNTIME_UNQUALIFIED"
            ),
            "target_static_tree_generation": "IMPLEMENTED_OFFLINE_REBUILT_AABB6__RUNTIME_UNQUALIFIED",
            "clearance_cache_seeding": (
                "SOURCE_OWNED_NATIVE_SHAPED_V1__ROUNDTRIP_PASS__RUNTIME_UNQUALIFIED"
                if clearance_seed is not None else
                "NULL_PRECOMPUTED_SEED_PROFILE_SUPPORTED__OPTIONAL_ACTIVE_SEED_AVAILABLE__RUNTIME_UNQUALIFIED"
            ),
            "multi_tile_streaming_wire": "IMPLEMENTED_SEPARATE_EXPLICIT_TOOL__RUNTIME_UNQUALIFIED",
            "automatic_tile_partition": "SOURCE_OWNED_OUTDOOR_AUTOTILE_PIPELINE_IMPLEMENTED_SEPARATE_TOOL__4_7_13_E2E_PASS__RUNTIME_UNQUALIFIED",
            "fresh_nvmd_generation": "BOUNDED_NO_ACTIVE_MODIFIER_PROFILE_IMPLEMENTED_SEPARATE_TOOL__ACTIVE_MODIFIER_BAKING_UNRESOLVED",
            "agent_radius_erosion_and_ledge_semantics": "EROSION_RADIUS_ZERO_NATIVE_CORPUS__LEDGE_AS_BOUNDARY_TOPOLOGY__ACTIVE_CLEARANCE_SEED_AVAILABLE__GAP_STEP_COMBINED_PENDING",
            "native_walkability_surface_classification": "CLOSED_OFFLINE_HAVOK2020_UPWARD_ONLY_NO_GLOBAL_SLOPE_CUTOFF",
            "graph_cost_generation": (
                "CLOSED_OFFLINE_SOURCE_OWNED_INTERNAL_HIERARCHY_PATH_SEARCH__HKHALF16__RUNTIME_UNQUALIFIED"
                if clusters is not None else
                "LEGACY_TRIVIAL_SINGLE_CLUSTER_ZERO_EDGE_FIXTURE"
            ),
            "edf6_ai_runtime": "NOT_TESTED",
        },
    }
    report["payload_bytes"] = len(payload)
    report["payload_sha256"] = hashlib.sha256(payload).hexdigest()
    return payload, report


def build_clustered_structural_core(
    ir: FreshNavMeshIR,
    schema_path: Path | None = None,
) -> tuple[bytes, dict]:
    """Build the offline clustered structural core while preserving legacy fixture bytes.

    This emits the source-owned internal hierarchy graph and hkHalf16 costs.
    Automatic tiling/seam graph costs and EDF6 runtime AI qualification remain
    separate gates.
    """
    clusters = generate_clusters(ir)
    return build_structural_core(ir, schema_path, clusters=clusters)


class _Decoder:
    """Small validation decoder used only for structural roundtrip tests."""
    def __init__(self, reader: TagReader):
        self.r = reader
        self.d = reader.d
        self.data_start = reader.dataStart
        self.cache: dict[int, Any] = {}

    def stride(self, typ):
        seen = set()
        while typ is not None and id(typ) not in seen:
            seen.add(id(typ))
            if getattr(typ, "byteSize", 0):
                return typ.byteSize
            typ = getattr(typ, "parent", None)
        return 1

    def obj(self, idx: int):
        if idx in self.cache:
            return self.cache[idx]
        if idx <= 0 or idx >= len(self.r.items):
            return None
        it = self.r.items[idx]
        typ = it.typ
        if typ is None:
            return None
        base = self.data_start + it.offset
        st = self.stride(typ)
        vals = [self.one(typ, base + i * st) for i in range(it.count)]
        val = vals[0] if len(vals) == 1 else vals
        self.cache[idx] = val
        return val

    def string(self, idx: int) -> str:
        it = self.r.items[idx]
        base = self.data_start + it.offset
        raw = bytes(self.d[base:base + it.count])
        return raw.rstrip(b"\0").decode("utf-8")

    def fmt(self, f):
        k = f & KIND_MASK
        if k in (KIND_INT, KIND_BOOL):
            nb = f >> FMT_INT_BITS_SHIFT
            sz = (nb + 7) >> 3
            signed = f & FMT_SIGNED
            return {1:"<b" if signed else "<B",2:"<h" if signed else "<H",4:"<i" if signed else "<I",8:"<q" if signed else "<Q"}[sz]
        if k == KIND_FLOAT:
            exp = (f >> 11) & 0x1F
            sig = (f >> 16) & 0xFF
            hidden = (f >> FMT_INT_BITS_SHIFT) & 1
            sz = (hidden + exp + sig + 7) // 8
            return {4:"<f",8:"<d"}.get(sz,"<f")
        return "<I"

    def one(self, typ, off: int):
        k = typ.kind
        if k is None and getattr(typ, "parent", None) is not None:
            return self.one(typ.parent, off)
        if k in (KIND_VOID, KIND_OPAQUE):
            return None
        if k == KIND_BOOL:
            return bool(struct.unpack_from(self.fmt(typ.format), self.d, off)[0])
        if k == KIND_STRING:
            idx = struct.unpack_from("<I", self.d, off)[0]
            return "" if not idx else self.string(idx)
        if k == KIND_INT:
            return struct.unpack_from(self.fmt(typ.format), self.d, off)[0]
        if k == KIND_FLOAT:
            if self.stride(typ) == 2:
                bits = struct.unpack_from("<H", self.d, off)[0] << 16
                return struct.unpack("<f", struct.pack("<I", bits))[0]
            return struct.unpack_from(self.fmt(typ.format), self.d, off)[0]
        if k == KIND_POINTER:
            idx = struct.unpack_from("<I", self.d, off)[0]
            return None if not idx else self.obj(idx)
        if k == KIND_ARRAY:
            fixed = typ.format >> 8
            if fixed:
                el = typ.subtype
                return [self.one(el, off + i * self.stride(el)) for i in range(fixed)]
            idx = struct.unpack_from("<I", self.d, off)[0]
            return [] if not idx else self.obj(idx)
        if k == KIND_RECORD:
            return {m.name: self.one(m.typ, off + m.byteOffset) for m in typ.allMembers}
        return None


def decode_structural_core(payload: bytes) -> dict:
    r = TagReader(payload)
    root = _Decoder(r).obj(1)
    if not isinstance(root, dict):
        raise ValueError("decoded root is not a record")
    return root


def validate_roundtrip(
    ir: FreshNavMeshIR, payload: bytes, *,
    clusters: ClusterResult | None = None,
    clearance_seed: ClearanceSeedData | None = None,
    graph_costs: HierarchyGraphCostResult | None = None,
) -> dict:
    root = decode_structural_core(payload)
    variants = root.get("namedVariants") or []
    by_name = {str(v.get("name", "")).rstrip("\0"): v for v in variants if isinstance(v, dict)}
    if set(by_name) != {"NavMesh0", "Graph0", "Mediator0"}:
        raise ValueError(f"unexpected root variants: {sorted(by_name)}")
    if by_name["Mediator0"].get("className", "").rstrip("\0") != "hkaiQueryMediator":
        raise ValueError("Mediator0 root variant has wrong class name")
    if by_name["Mediator0"].get("variant") is not None:
        raise ValueError("Mediator0 root variant must remain an explicit null reference")
    nav = by_name["NavMesh0"]["variant"]
    graph = by_name["Graph0"]["variant"]

    # Generic ITEM decoding collapses count==1 arrays to their scalar record.
    # Normalize the three navmesh arrays before validating counts/topology so
    # one-face / one-edge fixtures are checked semantically rather than using
    # dict field-count as an accidental array length.
    nav_vertices = nav["vertices"]
    if nav_vertices and isinstance(nav_vertices[0], (int, float)):
        nav_vertices = [nav_vertices]
    nav_faces = nav["faces"] if isinstance(nav["faces"], list) else [nav["faces"]]
    nav_edges = nav["edges"] if isinstance(nav["edges"], list) else [nav["edges"]]
    if len(nav_vertices) != len(ir.vertices) or len(nav_faces) != len(ir.faces) or len(nav_edges) != len(ir.half_edges):
        raise ValueError("fresh structural HKT count mismatch")
    for got, exp in zip(nav_vertices, ir.vertices):
        if any(abs(float(got[i]) - exp[i]) > 1e-6 for i in range(3)):
            raise ValueError("fresh structural HKT vertex mismatch")
    edge_cursor = 0
    for fi, (f, exp_face) in enumerate(zip(nav_faces, ir.faces)):
        arity = len(exp_face.vertices)
        expected_cluster = 0 if clusters is None else int(clusters.cluster_of_face[fi])
        if int(f["startEdgeIndex"]) != edge_cursor or int(f["numEdges"]) != arity or int(f["clusterIndex"]) != expected_cluster:
            raise ValueError("fresh structural HKT face/cluster mismatch")
        edge_cursor += arity
    if edge_cursor != len(ir.half_edges):
        raise ValueError("fresh structural HKT face ranges do not cover all half-edges")
    for ei, e in enumerate(nav_edges):
        he = ir.half_edges[ei]
        if int(e["a"]) != he.start or int(e["b"]) != he.end:
            raise ValueError("fresh structural HKT edge endpoint mismatch")
        exp_oe = 0xFFFFFFFF if he.twin is None else he.twin
        exp_of = 0xFFFFFFFF if he.twin is None else ir.half_edges[he.twin].face
        if int(e["oppositeEdge"]) != exp_oe or int(e["oppositeFace"]) != exp_of:
            raise ValueError("fresh structural HKT edge adjacency mismatch")
    # The generic ITEM decoder intentionally collapses count==1 items to the
    # scalar record/value. Normalize that representation for this assertion.
    gnodes = graph["nodes"] if isinstance(graph["nodes"], list) else [graph["nodes"]]
    gpos = graph["positions"]
    if gpos and isinstance(gpos[0], (int, float)):
        gpos = [gpos]
    expected_nodes = 1 if clusters is None else clusters.cluster_count
    if len(gnodes) != expected_nodes or len(gpos) != expected_nodes:
        raise ValueError("fresh structural HKT cluster-node count mismatch")
    gedges = graph.get("edges") or []
    if isinstance(gedges, dict):
        gedges = [gedges]
    if clusters is None:
        if gedges:
            raise ValueError("legacy structural HKT unexpectedly contains graph edges")
    else:
        for got, exp in zip(gpos, clusters.representative_positions):
            if any(abs(float(got[i]) - float(exp[i])) > 1e-6 for i in range(3)):
                raise ValueError("fresh structural HKT representative position mismatch")
        expected_graph = graph_costs or generate_internal_hierarchy_graph_costs(ir, clusters)
        if len(gedges) != len(expected_graph.edges):
            raise ValueError("fresh structural HKT graph edge count mismatch")
        cursor = 0
        by_source = expected_graph.outgoing()
        for source, node in enumerate(gnodes):
            rows = by_source[source]
            if int(node["startEdgeIndex"]) != cursor or int(node["numEdges"]) != len(rows):
                raise ValueError("fresh structural HKT graph node range mismatch")
            for expected_edge in rows:
                got = gedges[cursor]
                if int(got["target"]) != expected_edge.target_cluster:
                    raise ValueError("fresh structural HKT graph target mismatch")
                if abs(float(got["cost"]) - float(expected_edge.stored_cost)) > 1e-7:
                    raise ValueError("fresh structural HKT graph hkHalf16 cost mismatch")
                cursor += 1
    it = nav.get("cachedFaceIterator")
    if not isinstance(it, dict):
        raise ValueError("fresh structural HKT is missing rebuilt cachedFaceIterator")
    try:
        tree = it["tree"]["treePtr"]["tree"]
        nodes = tree["nodes"]
        domain = tree["domain"]
    except (KeyError, TypeError) as exc:
        raise ValueError("rebuilt cachedFaceIterator graph is incomplete") from exc
    if not isinstance(nodes, list):
        nodes = [nodes]
    if len(nodes) != 2 * len(ir.faces) - 1:
        raise ValueError("rebuilt static-tree node count mismatch")
    leaves = []
    internal = 0
    for i, node in enumerate(nodes):
        hi = int(node["hiData"]); lo = int(node["loData"])
        payload23 = ((hi & 0x7F) << 16) | lo
        if hi & 0x80:
            internal += 1
            right = i + 2 * payload23
            if i + 1 >= len(nodes) or right >= len(nodes):
                raise ValueError("rebuilt static-tree child OOB")
        else:
            leaves.append(payload23)
    if internal != len(ir.faces) - 1 or sorted(leaves) != list(range(len(ir.faces))):
        raise ValueError("rebuilt static-tree topology/leaf permutation mismatch")
    dmin = domain["min"]; dmax = domain["max"]
    used_vertex_ids = sorted({vid for face in ir.faces for vid in face.vertices})
    exp_min = [min(ir.vertices[vid][k] for vid in used_vertex_ids) for k in range(3)]
    exp_max = [max(ir.vertices[vid][k] for vid in used_vertex_ids) for k in range(3)]
    if any(abs(float(dmin[k]) - exp_min[k]) > 1e-6 for k in range(3)) or any(abs(float(dmax[k]) - exp_max[k]) > 1e-6 for k in range(3)):
        raise ValueError("rebuilt static-tree domain is not exact face-vertex union")
    decoded_clearance = nav.get("clearanceCacheSeedingDataSet")
    clearance_summary = None
    if clearance_seed is None:
        if decoded_clearance is not None:
            raise ValueError("null-clearance HKT unexpectedly contains clearance data")
    else:
        if not isinstance(decoded_clearance, dict):
            raise ValueError("active-clearance HKT is missing clearanceCacheSeedingDataSet")
        cache_datas = decoded_clearance.get("cacheDatas")
        if isinstance(cache_datas, list):
            if len(cache_datas) != 1:
                raise ValueError("expected exactly one unfiltered clearance CacheData")
            cache_data = cache_datas[0]
        else:
            cache_data = cache_datas
        if not isinstance(cache_data, dict) or int(cache_data.get("seedingDataIdentifier", -1)) != 0:
            raise ValueError("clearance CacheData identifier mismatch")
        cache = cache_data.get("initialCache")
        if not isinstance(cache, dict):
            raise ValueError("clearance initialCache missing")
        def _vals(v):
            if isinstance(v, list): return v
            if v is None: return []
            return [v]
        if [int(x) for x in _vals(cache.get("faceOffsets"))] != list(clearance_seed.face_offsets):
            raise ValueError("clearance faceOffsets round-trip mismatch")
        if [int(x) for x in _vals(cache.get("edgePairClearances"))] != list(clearance_seed.edge_pair_clearances):
            raise ValueError("clearance edgePairClearances round-trip mismatch")
        mcp = _vals(cache.get("mcpData"))
        got_mcp = [(int(x["interpolant"]), int(x["clearance"])) for x in mcp]
        if got_mcp != list(clearance_seed.mcp_data):
            raise ValueError("clearance mcpData round-trip mismatch")
        if [int(x) for x in _vals(cache.get("vertexClearances"))] != list(clearance_seed.vertex_clearances):
            raise ValueError("clearance vertexClearances round-trip mismatch")
        if int(cache.get("unusedEdgePairElements", -1)) != clearance_seed.unused_edge_pair_elements:
            raise ValueError("clearance unusedEdgePairElements mismatch")
        if int(cache.get("uncalculatedFacesLowerBound", -1)) != clearance_seed.uncalculated_faces_lower_bound:
            raise ValueError("clearance uncalculatedFacesLowerBound mismatch")
        for key, exp in (
            ("clearanceCeiling", clearance_seed.profile.ceiling),
            ("clearanceBias", clearance_seed.profile.bias),
            ("clearanceIntToRealMultiplier", clearance_seed.profile.int_to_real),
            ("clearanceRealToIntMultiplier", clearance_seed.profile.real_to_int),
        ):
            if abs(float(cache[key]) - float(exp)) > 1e-6:
                raise ValueError(f"clearance {key} mismatch")
        clearance_summary = {
            "faces": len(clearance_seed.face_offsets),
            "pair_bytes": len(clearance_seed.edge_pair_clearances),
            "mcp": len(clearance_seed.mcp_data),
            "vertices": len(clearance_seed.vertex_clearances),
            "ceiling": clearance_seed.profile.ceiling,
        }
    return {
        "root_variants": sorted(by_name),
        "vertices": len(nav["vertices"]),
        "faces": len(nav["faces"]),
        "edges": len(nav["edges"]),
        "cluster_nodes": len(gnodes),
        "cluster_graph_edges": len(gedges),
        "static_tree": {"nodes": len(nodes), "internal": internal, "leaves": len(leaves), "domain_exact": True},
        "clearance_dataset": clearance_summary,
        "pass": True,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Emit research-only structural modern HKT from fresh navmesh IR source triangles or explicit convex-planar polygon loops")
    ap.add_argument("source_json", type=Path, help="JSON with vertices + exactly one of triangles[] or faces[]")
    ap.add_argument("output_hkt", type=Path)
    ap.add_argument("--schema-json", type=Path, default=_default_schema_path())
    ap.add_argument("--report", type=Path)
    args = ap.parse_args(argv)
    source = load_source_json(args.source_json)
    ir = build_fresh_navmesh_ir_from_source(source)
    payload, rep = build_structural_core(ir, args.schema_json)
    rt = validate_roundtrip(ir, payload)
    args.output_hkt.parent.mkdir(parents=True, exist_ok=True)
    args.output_hkt.write_bytes(payload)
    rep["roundtrip"] = rt
    rep["bytes"] = len(payload)
    import hashlib
    rep["sha256"] = hashlib.sha256(payload).hexdigest()
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"PASS {SCHEMA}: bytes={len(payload)} sha256={rep['sha256']} faces={rt['faces']} static_tree=rebuilt clearance=null")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
