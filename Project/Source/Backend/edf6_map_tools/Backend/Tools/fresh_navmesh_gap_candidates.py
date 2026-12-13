#!/usr/bin/env python3
"""Conservative source-owned general-gap candidate analysis for EDF6 fresh navmesh.

This module does NOT emit gap bridge faces yet.  It deliberately recognizes
only a bounded subset where two Y-up boundary edges are parallel, oppositely
oriented, face one another, overlap along their tangent, satisfy explicit gap
and step limits, and have a corridor whose projected interior is empty in the
retained full generation-source geometry.

The full native stage supports arbitrary clipped targets and exact blocker
clipping.  Unsupported/ambiguous cases fail closed here.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
import math
from typing import Iterable

from fresh_navmesh_ir import FreshNavMeshIR


@dataclass(frozen=True)
class GapCandidate:
    edge_a: int
    edge_b: int
    face_a: int
    face_b: int
    gap_width: float
    max_step_height_observed: float
    overlap_length: float
    a_t0: float
    a_t1: float
    b_t0: float
    b_t1: float
    corridor_clear: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _dot2(a,b): return a[0]*b[0]+a[1]*b[1]
def _cross2(a,b): return a[0]*b[1]-a[1]*b[0]
def _sub2(a,b): return (a[0]-b[0],a[1]-b[1])
def _lerp3(a,b,t): return tuple(a[k]+(b[k]-a[k])*t for k in range(3))


def _interval_hits_open_box(src_lo, src_hi, box_lo, box_hi, eps):
    # Projected blocker geometry may collapse to a line/point (e.g. a vertical
    # wall in XZ). Such degenerate projections still block if they lie inside
    # the strict corridor interior.
    if box_hi <= box_lo:
        return False
    if src_hi - src_lo <= eps:
        v = 0.5 * (src_lo + src_hi)
        return box_lo < v < box_hi
    return min(src_hi, box_hi) - max(src_lo, box_lo) > eps


def _corridor_clear_conservative(ir: FreshNavMeshIR, a3, b3, c3, d3, lo, hi, uc, ud, tol: float) -> bool:
    """Reject if any full source face projects into the strict corridor interior.

    Uses a tangent/normal AABB in projection.  This is intentionally more
    conservative than native clipping: false negatives are acceptable, false
    positive links through retained blocker geometry are not.
    """
    A=(a3[0],a3[2]); B=(b3[0],b3[2]); C=(c3[0],c3[2]); D=(d3[0],d3[2])
    dv=_sub2(B,A); ln=math.hypot(*dv)
    if ln <= tol: return False
    t=(dv[0]/ln,dv[1]/ln)
    # Pick normal toward the target line.
    n=(-t[1],t[0])
    target_mid=((C[0]+D[0])*0.5,(C[1]+D[1])*0.5)
    if _dot2(_sub2(target_mid,A),n)<0: n=(-n[0],-n[1])
    s0=lo*ln; s1=hi*ln
    gap=_dot2(_sub2(target_mid,A),n)
    if gap <= tol: return True
    eps=max(tol,1e-9)

    # Strict interior excludes the two source boundary lines and overlap ends.
    for face in ir.generation_source_faces:
        pts=[ir.generation_source_vertices[v] for v in face]
        ss=[]; nn=[]
        for p in pts:
            xz=(p[0],p[2]); rel=_sub2(xz,A)
            ss.append(_dot2(rel,t)); nn.append(_dot2(rel,n))
        if not _interval_hits_open_box(min(ss),max(ss),s0+eps,s1-eps,eps):
            continue
        if not _interval_hits_open_box(min(nn),max(nn),eps,gap-eps,eps):
            continue
        return False
    return True


def find_gap_candidates(
    ir: FreshNavMeshIR,
    *,
    max_gap_width: float,
    max_step_height: float,
    parallel_tolerance: float | None = None,
) -> tuple[GapCandidate, ...]:
    if ir.options.up_axis != 'Y':
        raise ValueError('gap candidate analyzer currently requires Y-up')
    if max_gap_width <= 0 or max_step_height < 0:
        return ()
    if not ir.generation_source_vertices or not ir.generation_source_faces:
        raise ValueError('full generation-source geometry sidecar is required')
    tol=ir.options.weld_tolerance
    angular_tol=parallel_tolerance if parallel_tolerance is not None else max(1e-7,tol)
    boundary=[i for i,e in enumerate(ir.half_edges) if e.twin is None]
    out=[]
    for ii in range(len(boundary)):
        ia=boundary[ii]; ea=ir.half_edges[ia]
        a3,b3=ir.vertices[ea.start],ir.vertices[ea.end]
        A=(a3[0],a3[2]); B=(b3[0],b3[2]); d=_sub2(B,A); d2=_dot2(d,d)
        if d2<=tol*tol: continue
        dl=math.sqrt(d2)
        ca=ir.faces[ea.face].centroid; CA=(ca[0],ca[2])
        for jj in range(ii+1,len(boundary)):
            ib=boundary[jj]; eb=ir.half_edges[ib]
            if ea.face==eb.face: continue
            c3,d3=ir.vertices[eb.start],ir.vertices[eb.end]
            C=(c3[0],c3[2]); D=(d3[0],d3[2]); e=_sub2(D,C); e2=_dot2(e,e)
            if e2<=tol*tol or _dot2(d,e)>=0: continue
            el=math.sqrt(e2)
            # Parallel/opposite bounded subset.
            if abs(_cross2(d,e))/(dl*el) > angular_tol: continue
            # Both target endpoints should lie at the same signed line offset.
            off_c=_cross2(d,_sub2(C,A))/dl
            off_d=_cross2(d,_sub2(D,A))/dl
            if abs(off_c-off_d)>tol: continue
            gap=abs((off_c+off_d)*0.5)
            if gap<=tol or gap>max_gap_width+tol: continue
            # Facing check: each face interior must be on the opposite side of
            # its boundary from the other boundary.
            target_mid=((C[0]+D[0])*0.5,(C[1]+D[1])*0.5)
            side_face_a=_cross2(d,_sub2(CA,A))
            side_target_a=_cross2(d,_sub2(target_mid,A))
            cb=ir.faces[eb.face].centroid; CB=(cb[0],cb[2])
            side_face_b=_cross2(e,_sub2(CB,C))
            source_mid=((A[0]+B[0])*0.5,(A[1]+B[1])*0.5)
            side_target_b=_cross2(e,_sub2(source_mid,C))
            if side_face_a*side_target_a >= 0 or side_face_b*side_target_b >= 0: continue

            tc=_dot2(_sub2(C,A),d)/d2; td=_dot2(_sub2(D,A),d)/d2
            lo=max(0.0,min(tc,td)); hi=min(1.0,max(tc,td))
            if (hi-lo)*dl<=tol: continue
            P0=(A[0]+d[0]*lo,A[1]+d[1]*lo); P1=(A[0]+d[0]*hi,A[1]+d[1]*hi)
            uc=_dot2(_sub2(P0,C),e)/e2; ud=_dot2(_sub2(P1,C),e)/e2
            if min(uc,ud)<-1e-8 or max(uc,ud)>1+1e-8: continue
            pa0=_lerp3(a3,b3,lo); pa1=_lerp3(a3,b3,hi)
            pb0=_lerp3(c3,d3,uc); pb1=_lerp3(c3,d3,ud)
            step=max(abs(pa0[1]-pb0[1]),abs(pa1[1]-pb1[1]))
            if step>max_step_height+tol: continue
            clear=_corridor_clear_conservative(ir,a3,b3,c3,d3,lo,hi,uc,ud,tol)
            out.append(GapCandidate(ia,ib,ea.face,eb.face,gap,step,(hi-lo)*dl,lo,hi,min(uc,ud),max(uc,ud),clear))
    out.sort(key=lambda c:(c.face_a,c.face_b,c.edge_a,c.edge_b))
    return tuple(out)


def clear_gap_candidates(ir: FreshNavMeshIR, **kwargs) -> tuple[GapCandidate, ...]:
    return tuple(c for c in find_gap_candidates(ir, **kwargs) if c.corridor_clear)
