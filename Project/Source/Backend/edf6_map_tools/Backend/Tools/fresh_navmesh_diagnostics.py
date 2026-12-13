#!/usr/bin/env python3
"""Mapper-facing factual diagnostics for the EDF6 fresh-navmesh forward pipeline.

This module intentionally does not infer mapper intent from geometry.  It reports
mechanical facts from an already validated V21 ForwardNavMeshResult.  Optional
policy constraints are explicit caller intent; only violations of those explicit
constraints become ERROR diagnostics.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Hashable, Iterable, Sequence

from fresh_navmesh_forward_pipeline import ForwardNavMeshResult

SCHEMA = "EDF6_FRESH_NAVMESH_DIAGNOSTICS_V1"


class FreshNavMeshDiagnosticError(ValueError):
    pass


@dataclass(frozen=True)
class DiagnosticPolicy:
    expected_component_count: int | None = None
    connected_merge_groups: frozenset[Hashable] = field(default_factory=frozenset)
    max_polygon_arity: int | None = None
    max_cluster_faces: int | None = None

    def validate(self) -> None:
        if self.expected_component_count is not None and self.expected_component_count < 1:
            raise FreshNavMeshDiagnosticError("expected_component_count must be >= 1")
        if self.max_polygon_arity is not None and self.max_polygon_arity < 3:
            raise FreshNavMeshDiagnosticError("max_polygon_arity must be >= 3")
        if self.max_cluster_faces is not None and self.max_cluster_faces < 1:
            raise FreshNavMeshDiagnosticError("max_cluster_faces must be >= 1")


def _dist(a, b) -> float:
    return math.sqrt(sum((float(a[i]) - float(b[i])) ** 2 for i in range(3)))


def _polygon_area(vertices, loop) -> float:
    nx = ny = nz = 0.0
    for i, vi in enumerate(loop):
        vj = loop[(i + 1) % len(loop)]
        a, b = vertices[vi], vertices[vj]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def _bbox(vertices, face_ids, faces):
    vids = {vid for fi in face_ids for vid in faces[fi].vertices}
    if not vids:
        return None
    lo = [min(vertices[v][axis] for v in vids) for axis in range(3)]
    hi = [max(vertices[v][axis] for v in vids) for axis in range(3)]
    return {"min": lo, "max": hi}


def _jsonable_group(value: Hashable):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return repr(value)


def analyze_forward_navmesh(
    result: ForwardNavMeshResult,
    *,
    source_merge_groups: Sequence[Hashable] | None = None,
    policy: DiagnosticPolicy | None = None,
    unsupported_transitions: Iterable[dict] = (),
) -> dict:
    """Return deterministic mapper-facing diagnostics for a validated V21 result."""
    policy = policy or DiagnosticPolicy()
    policy.validate()
    ir = result.ir
    poly = result.polygonization
    vertices = ir.vertices

    if source_merge_groups is not None and len(source_merge_groups) != len(poly.source_faces):
        raise FreshNavMeshDiagnosticError("source_merge_groups length must equal source face count")

    component_of = {}
    components = []
    for ci, face_ids in enumerate(ir.components):
        for fi in face_ids:
            component_of[fi] = ci
        arities = [len(ir.faces[fi].vertices) for fi in face_ids]
        area = sum(_polygon_area(vertices, ir.faces[fi].vertices) for fi in face_ids)
        boundary_half_edges = [
            ei for ei, he in enumerate(ir.half_edges)
            if he.face in face_ids and he.twin is None
        ]
        boundary_length = sum(
            _dist(vertices[ir.half_edges[ei].start], vertices[ir.half_edges[ei].end])
            for ei in boundary_half_edges
        )
        components.append({
            "component": ci,
            "faces": len(face_ids),
            "area": area,
            "aabb": _bbox(vertices, face_ids, ir.faces),
            "boundary_half_edges": len(boundary_half_edges),
            "boundary_length": boundary_length,
            "max_polygon_arity": max(arities) if arities else 0,
        })

    cluster_members = result.clusters.members()
    clusters_by_component = [0 for _ in ir.components]
    cluster_sizes = []
    for members in cluster_members:
        if not members:
            raise FreshNavMeshDiagnosticError("empty hierarchy cluster")
        cis = {component_of[fi] for fi in members}
        if len(cis) != 1:
            raise FreshNavMeshDiagnosticError("cluster crosses disconnected components")
        ci = next(iter(cis))
        clusters_by_component[ci] += 1
        cluster_sizes.append(len(members))
    for ci, count in enumerate(clusters_by_component):
        components[ci]["clusters"] = count

    polygon_groups = None
    group_components = {}
    semantic_interfaces = []
    if source_merge_groups is not None:
        polygon_groups = []
        for ir_fi, poly_fi in enumerate(result.ir_face_to_polygon):
            if poly_fi < 0:
                raise FreshNavMeshDiagnosticError(
                    f"IR face {ir_fi} cannot be mapped back to a V20 polygon; semantic diagnostics fail closed"
                )
            source_faces = poly.source_groups[poly_fi]
            values = {source_merge_groups[fi] for fi in source_faces}
            if len(values) != 1:
                raise FreshNavMeshDiagnosticError("polygon spans multiple explicit merge groups")
            polygon_groups.append(next(iter(values)))
        for fi, group in enumerate(polygon_groups):
            group_components.setdefault(group, set()).add(component_of[fi])

        interface_acc = {}
        for ei, he in enumerate(ir.half_edges):
            if he.twin is None or ei > he.twin:
                continue
            other = ir.half_edges[he.twin].face
            ga, gb = polygon_groups[he.face], polygon_groups[other]
            if ga == gb:
                continue
            # repr-based ordering only controls deterministic report order; no semantics.
            key = tuple(sorted((ga, gb), key=lambda x: repr(x)))
            row = interface_acc.setdefault(key, {"edges": 0, "length": 0.0})
            row["edges"] += 1
            row["length"] += _dist(vertices[he.start], vertices[he.end])
        for key in sorted(interface_acc, key=lambda k: (repr(k[0]), repr(k[1]))):
            row = interface_acc[key]
            semantic_interfaces.append({
                "groups": [_jsonable_group(key[0]), _jsonable_group(key[1])],
                "edges": row["edges"],
                "length": row["length"],
            })

    source_faces = len(poly.source_faces)
    polygon_faces = len(poly.faces)
    reduction = source_faces - polygon_faces
    max_arity = max((len(face.vertices) for face in ir.faces), default=0)
    boundary_half_edges = sum(he.twin is None for he in ir.half_edges)
    internal_edges = sum(he.twin is not None for he in ir.half_edges) // 2

    issues = []
    if len(ir.components) > 1:
        issues.append({
            "severity": "INFO",
            "code": "DISCONNECTED_NAVMESH_COMPONENTS",
            "message": f"Navmesh contains {len(ir.components)} disconnected components; this may be intentional.",
            "components": len(ir.components),
        })
    if policy.expected_component_count is not None and len(ir.components) != policy.expected_component_count:
        issues.append({
            "severity": "ERROR",
            "code": "COMPONENT_COUNT_CONSTRAINT_FAILED",
            "expected": policy.expected_component_count,
            "actual": len(ir.components),
        })
    if policy.max_polygon_arity is not None and max_arity > policy.max_polygon_arity:
        issues.append({
            "severity": "ERROR",
            "code": "POLYGON_ARITY_CONSTRAINT_FAILED",
            "limit": policy.max_polygon_arity,
            "actual": max_arity,
        })
    if policy.max_cluster_faces is not None and cluster_sizes and max(cluster_sizes) > policy.max_cluster_faces:
        issues.append({
            "severity": "ERROR",
            "code": "CLUSTER_SIZE_CONSTRAINT_FAILED",
            "limit": policy.max_cluster_faces,
            "actual": max(cluster_sizes),
        })
    if policy.connected_merge_groups:
        if source_merge_groups is None:
            raise FreshNavMeshDiagnosticError("connected_merge_groups requires source_merge_groups")
        for group in sorted(policy.connected_merge_groups, key=repr):
            cis = group_components.get(group, set())
            if len(cis) > 1:
                issues.append({
                    "severity": "ERROR",
                    "code": "MERGE_GROUP_CONNECTIVITY_CONSTRAINT_FAILED",
                    "group": _jsonable_group(group),
                    "components": sorted(cis),
                })
            elif not cis:
                issues.append({
                    "severity": "ERROR",
                    "code": "REQUIRED_MERGE_GROUP_ABSENT",
                    "group": _jsonable_group(group),
                })

    for transition in unsupported_transitions:
        issues.append({
            "severity": "ERROR",
            "code": "EXPLICIT_UNSUPPORTED_TRANSITION",
            "transition": dict(transition),
        })

    error_count = sum(row["severity"] == "ERROR" for row in issues)
    return {
        "schema": SCHEMA,
        "pass": error_count == 0,
        "errors": error_count,
        "facts": {
            "source_faces": source_faces,
            "polygon_faces": polygon_faces,
            "polygon_reduction_faces": reduction,
            "polygon_reduction_ratio": (reduction / source_faces) if source_faces else 0.0,
            "max_polygon_arity": max_arity,
            "half_edges": len(ir.half_edges),
            "internal_edges": internal_edges,
            "boundary_half_edges": boundary_half_edges,
            "components": len(ir.components),
            "clusters": len(cluster_members),
            "cluster_size_min": min(cluster_sizes) if cluster_sizes else 0,
            "cluster_size_max": max(cluster_sizes) if cluster_sizes else 0,
            "cluster_size_mean": (sum(cluster_sizes) / len(cluster_sizes)) if cluster_sizes else 0.0,
        },
        "components": components,
        "semantic_interfaces": semantic_interfaces,
        "merge_group_components": [
            {"group": _jsonable_group(group), "components": sorted(cis)}
            for group, cis in sorted(group_components.items(), key=lambda kv: repr(kv[0]))
        ],
        "issues": issues,
        "qualification_boundary": {
            "geometry_role_inference": "NONE",
            "default_disconnected_component_severity": "INFO_ONLY",
            "errors_require_explicit_policy_or_upstream_unsupported_transition": True,
        },
    }
