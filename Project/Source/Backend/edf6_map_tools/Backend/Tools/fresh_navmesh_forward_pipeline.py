#!/usr/bin/env python3
"""Deterministic native-like forward navmesh bake front-end for EDF6 Map Tools.

This module composes already-qualified mechanical stages:
  authored triangles -> deterministic topology weld -> conservative exact polygonization
  -> polygon IR -> V19 clustering.

It deliberately does not guess mapper semantics. ``merge_groups`` is explicit caller
intent used only as a polygonization barrier. Walkability/profile decisions remain the
responsibility of the caller / existing BakeOptions pipeline.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Hashable, Sequence

from fresh_navmesh_ir import BakeOptions, FreshNavMeshIR, build_fresh_navmesh_polygon_ir
from fresh_navmesh_polygonize import PolygonizeResult, polygonize_exact_checked
from fresh_navmesh_cluster import ClusterResult, ClusterSettings, generate_clusters

SCHEMA = "EDF6_FRESH_NAVMESH_FORWARD_PIPELINE_V1"


class FreshNavMeshForwardError(ValueError):
    pass


@dataclass(frozen=True)
class ForwardNavMeshResult:
    polygonization: PolygonizeResult
    conservation: dict
    ir: FreshNavMeshIR
    clusters: ClusterResult
    source_face_to_polygon: tuple[int, ...]
    # V20 polygonization order is source/provenance order; FreshNavMeshIR uses
    # its own deterministic canonical face order.  Keep an explicit mapping
    # rather than assuming both indices are interchangeable.  These fields are
    # intentionally omitted from to_dict() so the qualified V21 serialized
    # regression contract remains stable.
    polygon_to_ir_face: tuple[int, ...]
    ir_face_to_polygon: tuple[int, ...]

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "source_faces": len(self.polygonization.source_faces),
            "polygon_faces": len(self.polygonization.faces),
            "polygon_arities": [len(f) for f in self.polygonization.faces],
            "polygon_source_groups": [list(g) for g in self.polygonization.source_groups],
            "source_face_to_polygon": list(self.source_face_to_polygon),
            "conservation": dict(self.conservation),
            "ir": {
                "vertices": len(self.ir.vertices),
                "faces": len(self.ir.faces),
                "half_edges": len(self.ir.half_edges),
                "components": [list(c) for c in self.ir.components],
                "source_topology": self.ir.source_topology,
            },
            "clusters": self.clusters.to_dict(),
            "qualification_boundary": {
                "polygonization": "V20_CLOSED_OFFLINE_NATIVE_LIKE_EXACT_GEOMETRY",
                "clustering": "V19_CLOSED_OFFLINE_NATIVE_LIKE_FORWARD",
                "historical_tessellation_bit_parity": "NOT_REQUIRED_FOR_PRODUCT",
                "runtime_hkt_integration": "SEPARATE_DOWNSTREAM_STAGE",
            },
        }


def _prepolygon_topology_weld(vertices, triangles, tolerance: float):
    """Weld coincident authored vertices before edge-based polygonization.

    Blender and other editors naturally emit separate vertex-index spaces per
    mesh object.  V20 operates on index topology, so exact shared boundaries
    must be normalized before it runs.  This stage is deterministic, preserves
    authored triangle order/ownership, and never infers semantic roles.
    """
    if not (math.isfinite(float(tolerance)) and float(tolerance) > 0.0):
        raise FreshNavMeshForwardError("weld tolerance must be finite and > 0")
    tol=float(tolerance)
    src=[]
    for vi,v in enumerate(vertices):
        if len(v)!=3:
            raise FreshNavMeshForwardError(f"vertex {vi} must contain three coordinates")
        q=tuple(float(x) for x in v)
        if not all(math.isfinite(x) for x in q):
            raise FreshNavMeshForwardError(f"vertex {vi} contains non-finite coordinates")
        src.append(q)
    groups={}
    key_order=[]
    for i,v in enumerate(src):
        key=tuple(int(round(x/tol)) for x in v)
        if key not in groups:key_order.append(key);groups[key]=[]
        groups[key].append(i)
    welded=[];old_to_new=[-1]*len(src)
    for key in key_order:
        members=groups[key];point=min(src[i] for i in members);ni=len(welded);welded.append(point)
        for oi in members:old_to_new[oi]=ni
    remapped=[]
    for fi,tri in enumerate(triangles):
        if len(tri)!=3:raise FreshNavMeshForwardError(f"triangle {fi} must contain exactly three indices")
        try:ids=tuple(old_to_new[int(i)] for i in tri)
        except (IndexError,ValueError,TypeError) as exc:raise FreshNavMeshForwardError(f"triangle {fi} contains invalid vertex index") from exc
        if len(set(ids))!=3:raise FreshNavMeshForwardError(f"triangle {fi} collapses during topology weld")
        remapped.append(ids)
    return tuple(welded),tuple(remapped)




def _compact_polygon_vertex_pool(vertices, faces):
    """Drop vertices no longer referenced after conservative polygonization.

    V20 may legitimately remove collinear boundary/interior vertices while
    preserving exact boundary geometry.  FreshNavMeshIR/Havok clearance data
    should not retain orphan vertices: native-shaped vertex-clearance arrays
    are defined over the actual navmesh vertex pool.
    """
    used=sorted({int(vi) for face in faces for vi in face})
    remap={old:new for new,old in enumerate(used)}
    compact_vertices=tuple(vertices[old] for old in used)
    compact_faces=tuple(tuple(remap[int(vi)] for vi in face) for face in faces)
    return compact_vertices,compact_faces

def _face_coordinate_key(vertices, face, tolerance: float):
    # Geometry identity independent of vertex-index spaces and face rotation.
    # V20 output polygons are convex/simple, so the quantized vertex set is a
    # sufficient deterministic identity for re-associating IR canonical order.
    tol=float(tolerance)
    return tuple(sorted(
        tuple(int(round(float(vertices[int(vi)][axis]) / tol)) for axis in range(3))
        for vi in face
    ))


def _map_polygonization_to_ir(poly_vertices, poly_faces, ir, tolerance: float):
    by_key={}
    for pi,face in enumerate(poly_faces):
        key=_face_coordinate_key(poly_vertices,face,tolerance)
        if key in by_key:
            raise FreshNavMeshForwardError(f"duplicate polygon geometry identity for faces {by_key[key]} and {pi}")
        by_key[key]=pi
    ir_to_poly=[]
    poly_to_ir=[-1]*len(poly_faces)
    for iri,face in enumerate(ir.faces):
        key=_face_coordinate_key(ir.vertices,face.vertices,tolerance)
        pi=by_key.get(key,-1)
        ir_to_poly.append(pi)
        if pi>=0:
            if poly_to_ir[pi] != -1:
                raise FreshNavMeshForwardError(f"polygon {pi} maps to multiple IR faces")
            poly_to_ir[pi]=iri
    return tuple(poly_to_ir),tuple(ir_to_poly)

def build_forward_navmesh(
    vertices: Sequence[Sequence[float]],
    triangles: Sequence[Sequence[int]],
    *,
    merge_groups: Sequence[Hashable] | None = None,
    bake_options: BakeOptions | None = None,
    cluster_settings: ClusterSettings | None = None,
    planarity_tolerance: float = 1.0e-6,
    convexity_tolerance: float = 1.0e-10,
    collinear_tolerance: float = 1.0e-10,
    geometry_tolerance: float = 1.0e-6,
    area_relative_tolerance: float = 1.0e-9,
    max_output_arity: int | None = 128,
    local_convex_fallback: bool = False,
) -> ForwardNavMeshResult:
    """Build validated polygon IR and hierarchy clusters from authored triangles."""
    options=bake_options or BakeOptions()
    welded_vertices,welded_triangles=_prepolygon_topology_weld(vertices,triangles,options.weld_tolerance)
    poly, conservation = polygonize_exact_checked(
        welded_vertices,
        welded_triangles,
        merge_groups=merge_groups,
        planarity_tolerance=planarity_tolerance,
        convexity_tolerance=convexity_tolerance,
        collinear_tolerance=collinear_tolerance,
        geometry_tolerance=geometry_tolerance,
        area_relative_tolerance=area_relative_tolerance,
        max_output_arity=max_output_arity,
        local_convex_fallback=local_convex_fallback,
    )
    if not conservation.get("pass"):
        raise FreshNavMeshForwardError("polygonization conservation gate did not pass")

    ir_vertices, ir_faces = _compact_polygon_vertex_pool(welded_vertices, poly.faces)
    ir = build_fresh_navmesh_polygon_ir(
        ir_vertices,
        ir_faces,
        options=options,
    )
    ir.validate()
    polygon_to_ir_face, ir_face_to_polygon = _map_polygonization_to_ir(
        welded_vertices, poly.faces, ir, options.weld_tolerance
    )
    clusters = generate_clusters(ir, cluster_settings)

    # Source ownership must remain a bijection after polygonization.
    source_to_poly = [-1] * len(triangles)
    for pi, group in enumerate(poly.source_groups):
        for source_fi in group:
            if not 0 <= source_fi < len(source_to_poly):
                raise FreshNavMeshForwardError("polygon source ownership index OOB")
            if source_to_poly[source_fi] != -1:
                raise FreshNavMeshForwardError("source face belongs to multiple polygons")
            source_to_poly[source_fi] = pi
    if any(v < 0 for v in source_to_poly):
        raise FreshNavMeshForwardError("source face is missing polygon ownership")

    # Cluster ownership must also cover every polygon face exactly once.
    members = clusters.members()
    covered = [fi for group in members for fi in group]
    if sorted(covered) != list(range(len(ir.faces))) or len(covered) != len(set(covered)):
        raise FreshNavMeshForwardError("cluster membership does not bijectively cover polygon faces")

    # No hierarchy cluster may cross disconnected navmesh components.
    component_of = {fi: ci for ci, component in enumerate(ir.components) for fi in component}
    for cluster_index, group in enumerate(members):
        component_ids = {component_of[fi] for fi in group}
        if len(component_ids) != 1:
            raise FreshNavMeshForwardError(
                f"cluster {cluster_index} crosses disconnected components: {sorted(component_ids)}"
            )

    return ForwardNavMeshResult(
        polygonization=poly,
        conservation=conservation,
        ir=ir,
        clusters=clusters,
        source_face_to_polygon=tuple(source_to_poly),
        polygon_to_ir_face=polygon_to_ir_face,
        ir_face_to_polygon=ir_face_to_polygon,
    )
