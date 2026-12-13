#!/usr/bin/env python3
"""Bounded source-owned General Gap bridge emission for fresh EDF6 navmesh.

V2 supports a conservative native-shaped subset:
- Y-up;
- parallel, facing boundary edges;
- full or partial tangent overlap;
- coplanar/equal-height overlap endpoints;
- explicit max-gap/max-step profile;
- corridor proven clear by retained full generation-source geometry;
- one unambiguous counterpart per participating boundary edge.

Partial overlaps are represented by real boundary subdivision before a real
upward walkable quadrilateral bridge face is added. Gap+step, arbitrary-angle
targets, multiple competing counterparts and the full native clipping/
beachline stage remain fail-closed.
"""
from __future__ import annotations
from dataclasses import replace
import math

from fresh_navmesh_ir import FreshNavMeshIR, build_fresh_navmesh_polygon_ir
from fresh_navmesh_gap_candidates import clear_gap_candidates, GapCandidate


def _lerp3(a,b,t):
    return tuple(a[k]+(b[k]-a[k])*t for k in range(3))


def _bridge_loop_up(vertices, ids):
    pts=[vertices[i] for i in ids]
    ny=0.0
    for i,p in enumerate(pts):
        q=pts[(i+1)%len(pts)]
        ny += (p[2]-q[2])*(p[0]+q[0])
    return tuple(ids if ny>0 else reversed(ids))


def _edge_param_point(ir: FreshNavMeshIR, edge_index: int, t: float):
    e=ir.half_edges[edge_index]
    return _lerp3(ir.vertices[e.start],ir.vertices[e.end],t)


def _match_b_params_to_a(ir: FreshNavMeshIR, c: GapCandidate):
    """Return B params corresponding to A t0/t1 by closest XZ projection."""
    a0=_edge_param_point(ir,c.edge_a,c.a_t0); a1=_edge_param_point(ir,c.edge_a,c.a_t1)
    b0=_edge_param_point(ir,c.edge_b,c.b_t0); b1=_edge_param_point(ir,c.edge_b,c.b_t1)
    def d2(p,q): return (p[0]-q[0])**2+(p[2]-q[2])**2
    if d2(a0,b0)+d2(a1,b1) <= d2(a0,b1)+d2(a1,b0):
        return c.b_t0,c.b_t1
    return c.b_t1,c.b_t0


def apply_clear_coplanar_gap_bridges(
    ir: FreshNavMeshIR,
    *,
    max_gap_width: float,
    max_step_height: float,
    coplanar_tolerance: float | None = None,
) -> tuple[FreshNavMeshIR, dict]:
    tol=ir.options.weld_tolerance if coplanar_tolerance is None else coplanar_tolerance
    candidates=[c for c in clear_gap_candidates(ir,max_gap_width=max_gap_width,max_step_height=max_step_height)
                if c.max_step_height_observed <= tol]

    # Competing counterparts for one boundary edge are still outside V2. This
    # keeps bridge ownership deterministic and avoids approximating the native
    # clipper's conflict resolution.
    counts={}
    for c in candidates:
        counts[c.edge_a]=counts.get(c.edge_a,0)+1
        counts[c.edge_b]=counts.get(c.edge_b,0)+1
    selected=[c for c in candidates if counts[c.edge_a]==1 and counts[c.edge_b]==1]
    selected.sort(key=lambda c:(c.face_a,c.face_b,c.edge_a,c.edge_b))

    if not selected:
        return ir, {
            'status':'NO_SAFE_V2_BRIDGES',
            'emitted_bridges':0,
            'candidate_count':len(candidates),
            'unsupported_or_ambiguous':len(candidates),
        }

    vertices=list(ir.vertices)
    loops=[list(f.vertices) for f in ir.faces]
    edge_by_face_local={(e.face,e.local_edge):i for i,e in enumerate(ir.half_edges)}
    split_params: dict[int,set[float]]={}
    for c in selected:
        split_params.setdefault(c.edge_a,set()).update((c.a_t0,c.a_t1))
        split_params.setdefault(c.edge_b,set()).update((c.b_t0,c.b_t1))

    # Insert split vertices into participating source/target boundary loops.
    # Keep a coordinate lookup for bridge corners; the ordinary polygon builder
    # performs the final deterministic weld/reindex pass.
    point_id: dict[tuple[int,int],int]={}
    def get_point_id(edge_index,t):
        if t <= 1e-10:
            return ir.half_edges[edge_index].start
        if t >= 1.0-1e-10:
            return ir.half_edges[edge_index].end
        key=(edge_index,int(round(t*10**12)))
        if key not in point_id:
            vertices.append(_edge_param_point(ir,edge_index,t))
            point_id[key]=len(vertices)-1
        return point_id[key]

    rebuilt_loops=[]
    for fi,f in enumerate(ir.faces):
        ids=list(f.vertices); out=[]
        for le in range(len(ids)):
            out.append(ids[le])
            ei=edge_by_face_local[(fi,le)]
            for t in sorted(x for x in split_params.get(ei,set()) if x>1e-10 and x<1.0-1e-10):
                out.append(get_point_id(ei,t))
        rebuilt_loops.append(out)

    bridge_loops=[]
    used_pairs=set()
    partial_count=0
    for c in selected:
        pair=tuple(sorted((c.edge_a,c.edge_b)))
        if pair in used_pairs: continue
        ub0,ub1=_match_b_params_to_a(ir,c)
        a0=get_point_id(c.edge_a,c.a_t0); a1=get_point_id(c.edge_a,c.a_t1)
        b0=get_point_id(c.edge_b,ub0); b1=get_point_id(c.edge_b,ub1)
        # Source edge subspan runs a0->a1. The bridge must traverse it in the
        # opposite direction, then the target subspan in opposite face order.
        loop=_bridge_loop_up(vertices,(a1,a0,b0,b1))
        bridge_loops.append(list(loop)); used_pairs.add(pair)
        if c.a_t0>1e-9 or c.a_t1<1-1e-9 or c.b_t0>1e-9 or c.b_t1<1-1e-9:
            partial_count += 1

    rebuilt=build_fresh_navmesh_polygon_ir(vertices,rebuilt_loops+bridge_loops,options=ir.options)
    rebuilt=replace(
        rebuilt,
        generation_source_vertices=ir.generation_source_vertices,
        generation_source_faces=ir.generation_source_faces,
    )
    rebuilt.validate()
    return rebuilt, {
        'status':'BOUNDED_CLEAN_COPLANAR_GAP_BRIDGES_V2_EMITTED',
        'emitted_bridges':len(used_pairs),
        'partial_overlap_bridges':partial_count,
        'candidate_count':len(candidates),
        'unsupported_or_ambiguous':len(candidates)-len(used_pairs),
        'scope':'PARALLEL_COPLANAR_CLEAR_CORRIDOR__FULL_OR_PARTIAL_SINGLE_COUNTERPART',
    }
