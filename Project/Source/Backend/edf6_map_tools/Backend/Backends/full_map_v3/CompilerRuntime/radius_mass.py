"""Independent radius-aware mass reconstruction for hknp compact convex hulls.

The target behavior is represented geometrically: offset each face by the
convex radius, fill edge and vertex gaps using connectivity, and use one extra
edge/corner direction only when the radius is significant relative to the hull
extent.  This is an independently written behavioral implementation; it does
not reproduce SDK source code.
"""
from __future__ import annotations
import math
from typing import Sequence
from compact_collision import ConvexHull, Vec3
from mass_properties import GeometricMassProperties, _jacobi_symmetric_3x3, _matrix_to_quaternion

Tri = tuple[Vec3,Vec3,Vec3]

def _add(a,b): return (a[0]+b[0],a[1]+b[1],a[2]+b[2])
def _sub(a,b): return (a[0]-b[0],a[1]-b[1],a[2]-b[2])
def _scale(a,s): return (a[0]*s,a[1]*s,a[2]*s)
def _dot(a,b): return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]
def _cross(a,b): return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def _norm(a): return math.sqrt(_dot(a,a))
def _unit(a):
    n=_norm(a)
    if n <= 1e-20: return None
    return _scale(a,1.0/n)

def _orient_outward(a:Vec3,b:Vec3,c:Vec3, center:Vec3)->Tri:
    n=_cross(_sub(b,a),_sub(c,a))
    cen=((a[0]+b[0]+c[0])/3,(a[1]+b[1]+c[1])/3,(a[2]+b[2]+c[2])/3)
    if _dot(n,_sub(cen,center)) < 0: return (a,c,b)
    return (a,b,c)

def _incident_face_cycles(h:ConvexHull):
    # Reproduce the topology-defined fan order from the serialized vertexEdges /
    # faceLinks relation rather than choosing an arbitrary graph-cycle start.
    first=[]; c=0
    for f in h.faces:
        first.append(c); c += len(f.indices)
    cycles=[]
    for vi,initial in enumerate(h.vertex_edges):
        seq=[]; cur=initial; seen=set()
        while cur.face_index not in seen:
            seen.add(cur.face_index); seq.append(cur.face_index)
            f=h.faces[cur.face_index]
            prev_edge=(cur.edge_index-1) % len(f.indices)
            cur=h.face_links[first[cur.face_index]+prev_edge]
            if h.faces[cur.face_index].indices[cur.edge_index] != vi:
                raise ValueError(f'broken vertex fan at vertex {vi}')
        if cur.face_index != initial.face_index or len(seq)<3:
            raise ValueError(f'non-manifold vertex fan at vertex {vi}')
        cycles.append(seq)
    edgefaces={}
    for fi,f in enumerate(h.faces):
        for i,a in enumerate(f.indices):
            b=f.indices[(i+1)%len(f.indices)]
            edgefaces.setdefault(tuple(sorted((a,b))),[]).append(fi)
    return cycles,edgefaces

def expanded_surface_triangles(h:ConvexHull,radius:float)->tuple[list[Tri],bool]:
    h.validate(eps=5e-4)
    if radius < 0 or not math.isfinite(radius): raise ValueError('invalid radius')
    center=tuple(sum(v[k] for v in h.vertices)/len(h.vertices) for k in range(3))
    if radius == 0:
        tris=[]
        for f in h.faces:
            a=h.vertices[f.indices[0]]
            for i in range(1,len(f.indices)-1):
                tris.append(_orient_outward(a,h.vertices[f.indices[i]],h.vertices[f.indices[i+1]],center))
        return tris,False
    mins=[min(v[k] for v in h.vertices) for k in range(3)]; maxs=[max(v[k] for v in h.vertices) for k in range(3)]
    half=[(maxs[k]-mins[k])*0.5 for k in range(3)]
    round_extra = radius >= 0.05*math.sqrt(sum(x*x for x in half))
    pface={}
    tris=[]
    for fi,f in enumerate(h.faces):
        off=_scale(f.normal,radius)
        pts=[]
        for vi in f.indices:
            p=_add(h.vertices[vi],off); pface[(fi,vi)]=p; pts.append(p)
        for i in range(1,len(pts)-1): tris.append(_orient_outward(pts[0],pts[i],pts[i+1],center))
    cycles,edgefaces=_incident_face_cycles(h)
    if round_extra:
        pcorner={}
        for vi,seq in enumerate(cycles):
            d=_unit(tuple(sum(h.faces[fi].normal[k] for fi in seq) for k in range(3)))
            if d is None: d=_unit(_sub(h.vertices[vi],center)) or (1.,0.,0.)
            pcorner[vi]=_add(h.vertices[vi],_scale(d,radius))
        for (a,b),fs in edgefaces.items():
            if len(fs)!=2: continue
            fa,fb=fs
            d=_unit(tuple(h.faces[fa].normal[k]+h.faces[fb].normal[k] for k in range(3)))
            if d is None:
                d=_unit(_sub(h.vertices[a],center)) or (1.,0.,0.)
            am=_add(h.vertices[a],_scale(d,radius)); bm=_add(h.vertices[b],_scale(d,radius))
            aA,aB=pface[(fa,a)],pface[(fb,a)]; bA,bB=pface[(fa,b)],pface[(fb,b)]
            # Two bands spanning the edge gap.
            for t in [(aA,am,bm),(bA,aA,bm),(am,aB,bB),(bm,am,bB)]: tris.append(_orient_outward(*t,center))
            # Corner wedges at both endpoints.
            for t in [(aA,pcorner[a],am),(am,pcorner[a],aB),(bA,bm,pcorner[b]),(bm,bB,pcorner[b])]: tris.append(_orient_outward(*t,center))
    else:
        # Edge strips.
        for (a,b),fs in edgefaces.items():
            if len(fs)!=2: continue
            fa,fb=fs; aA,aB=pface[(fa,a)],pface[(fb,a)]; bA,bB=pface[(fa,b)],pface[(fb,b)]
            for t in [(aA,aB,bA),(bA,aB,bB)]: tris.append(_orient_outward(*t,center))
        # Vertex fans through cyclic incident faces.
        for vi,seq in enumerate(cycles):
            if len(seq)<3: continue
            pts=[pface[(fi,vi)] for fi in seq]
            for i in range(1,len(pts)-1): tris.append(_orient_outward(pts[0],pts[i],pts[i+1],center))
    return tris,round_extra

def mass_properties_from_triangles(tris:Sequence[Tri],density:float=1000.0,inertia_factor:float=1.0)->GeometricMassProperties:
    if not tris: raise ValueError('empty surface')
    allp=[p for t in tris for p in t]
    ref=tuple(sum(p[k] for p in allp)/len(allp) for k in range(3))
    vol=mx=my=mz=xx=yy=zz=xy=xz=yz=0.0
    for aw,bw,cw in tris:
        a=_sub(aw,ref);b=_sub(bw,ref);c=_sub(cw,ref)
        det=_dot(a,_cross(b,c)); tv=det/6.0; vol+=tv
        mx+=tv*(a[0]+b[0]+c[0])/4;my+=tv*(a[1]+b[1]+c[1])/4;mz+=tv*(a[2]+b[2]+c[2])/4
        def second(i):
            ai,bi,ci=a[i],b[i],c[i];return tv*(ai*ai+bi*bi+ci*ci+ai*bi+ai*ci+bi*ci)/10
        def mixed(i,j):
            ai,bi,ci=a[i],b[i],c[i];aj,bj,cj=a[j],b[j],c[j]
            return tv*(2*(ai*aj+bi*bj+ci*cj)+ai*bj+aj*bi+ai*cj+aj*ci+bi*cj+bj*ci)/20
        xx+=second(0);yy+=second(1);zz+=second(2);xy+=mixed(0,1);xz+=mixed(0,2);yz+=mixed(1,2)
    if abs(vol)<1e-14: raise ValueError('zero expanded volume')
    if vol<0: vol=-vol;mx=-mx;my=-my;mz=-mz;xx=-xx;yy=-yy;zz=-zz;xy=-xy;xz=-xz;yz=-yz
    lc=(mx/vol,my/vol,mz/vol);com=_add(ref,lc);mass=vol*density
    Ixx=density*(yy+zz)-mass*(lc[1]**2+lc[2]**2)
    Iyy=density*(xx+zz)-mass*(lc[0]**2+lc[2]**2)
    Izz=density*(xx+yy)-mass*(lc[0]**2+lc[1]**2)
    Ixy=-density*xy+mass*lc[0]*lc[1];Ixz=-density*xz+mass*lc[0]*lc[2];Iyz=-density*yz+mass*lc[1]*lc[2]
    tensor=((Ixx*inertia_factor,Ixy*inertia_factor,Ixz*inertia_factor),(Ixy*inertia_factor,Iyy*inertia_factor,Iyz*inertia_factor),(Ixz*inertia_factor,Iyz*inertia_factor,Izz*inertia_factor))
    vals,basis=_jacobi_symmetric_3x3(tensor);q=_matrix_to_quaternion(basis)
    return GeometricMassProperties(com,tensor,vals,q,mass,vol,density)

def radius_aware_mass_properties(h:ConvexHull,radius:float,density:float=1000.0,inertia_factor:float=1.5):
    tris,rounded=expanded_surface_triangles(h,radius)
    return mass_properties_from_triangles(tris,density,inertia_factor),rounded
