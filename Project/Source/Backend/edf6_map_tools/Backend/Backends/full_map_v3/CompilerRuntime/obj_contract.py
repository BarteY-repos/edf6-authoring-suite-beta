#!/usr/bin/env python3
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import math, json, hashlib

@dataclass
class Corner:
    v:int
    vt:int|None
    vn:int|None

@dataclass
class ObjMesh:
    positions:list[tuple[float,float,float]]
    uvs:list[tuple[float,float]]
    normals:list[tuple[float,float,float]]
    faces:list[tuple[Corner,Corner,Corner]]
    material_names:list[str]
    source_sha256:str


def _resolve(idx:int,n:int)->int:
    if idx>0: out=idx-1
    elif idx<0: out=n+idx
    else: raise ValueError('OBJ index 0 is invalid')
    if not 0<=out<n: raise ValueError((idx,n,out))
    return out


def load_obj(path:Path)->ObjMesh:
    pos=[];uv=[];nrm=[];faces=[];mats=[];current_mat=None
    data=path.read_bytes(); text=data.decode('utf-8-sig')
    for ln,line in enumerate(text.splitlines(),1):
        s=line.strip()
        if not s or s.startswith('#'): continue
        parts=s.split(); tag=parts[0]
        if tag=='v':
            if len(parts)<4: raise ValueError(f'{path}:{ln}: malformed v')
            pos.append(tuple(map(float,parts[1:4])))
        elif tag=='vt':
            if len(parts)<3: raise ValueError(f'{path}:{ln}: malformed vt')
            uv.append(tuple(map(float,parts[1:3])))
        elif tag=='vn':
            if len(parts)<4: raise ValueError(f'{path}:{ln}: malformed vn')
            nrm.append(tuple(map(float,parts[1:4])))
        elif tag=='usemtl':
            current_mat=' '.join(parts[1:])
            if current_mat not in mats:mats.append(current_mat)
        elif tag=='f':
            if len(parts)!=4:
                raise ValueError(f'{path}:{ln}: R9 contract requires triangulated OBJ faces; got {len(parts)-1}-gon')
            cs=[]
            for tok in parts[1:]:
                q=tok.split('/')
                vi=_resolve(int(q[0]),len(pos))
                ti=_resolve(int(q[1]),len(uv)) if len(q)>1 and q[1] else None
                ni=_resolve(int(q[2]),len(nrm)) if len(q)>2 and q[2] else None
                cs.append(Corner(vi,ti,ni))
            faces.append(tuple(cs))
        elif tag in ('o','g','s','mtllib'):
            continue
        else:
            # Fail closed on geometry-affecting unsupported records; harmless metadata is not silently interpreted.
            raise ValueError(f'{path}:{ln}: unsupported OBJ record {tag!r}')
    if not pos or not faces: raise ValueError('OBJ has no geometry')
    if len(mats)>1: raise ValueError(f'R9 contract supports exactly one material; got {mats}')
    for fi,f in enumerate(faces):
        if len({c.v for c in f})<3: raise ValueError(f'degenerate face {fi}')
    return ObjMesh(pos,uv,nrm,faces,mats,hashlib.sha256(data).hexdigest())


def sub(a,b): return (a[0]-b[0],a[1]-b[1],a[2]-b[2])
def dot(a,b): return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]
def cross(a,b): return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def norm(v):
    l=math.sqrt(dot(v,v))
    if l<1e-12: raise ValueError('zero-length vector')
    return (v[0]/l,v[1]/l,v[2]/l)


def tri_normal(mesh:ObjMesh,f):
    a,b,c=[mesh.positions[x.v] for x in f]
    return norm(cross(sub(b,a),sub(c,a)))


def signed_volume(mesh:ObjMesh)->float:
    vol=0.0
    for f in mesh.faces:
        a,b,c=[mesh.positions[x.v] for x in f]
        vol += dot(a,cross(b,c))/6.0
    return vol


def topology_report(mesh:ObjMesh)->dict:
    edges={}
    adjacency=[set() for _ in mesh.faces]
    edge_faces={}
    for fi,f in enumerate(mesh.faces):
        ids=[c.v for c in f]
        for a,b in ((ids[0],ids[1]),(ids[1],ids[2]),(ids[2],ids[0])):
            k=tuple(sorted((a,b)));edges[k]=edges.get(k,0)+1;edge_faces.setdefault(k,[]).append(fi)
    for fs in edge_faces.values():
        if len(fs)==2: adjacency[fs[0]].add(fs[1]);adjacency[fs[1]].add(fs[0])
    seen=set();components=0
    for i in range(len(mesh.faces)):
        if i in seen: continue
        components+=1;stack=[i];seen.add(i)
        while stack:
            j=stack.pop()
            for k in adjacency[j]:
                if k not in seen:seen.add(k);stack.append(k)
    vals=list(edges.values())
    return {'edge_count':len(edges),'edge_multiplicities':{str(k):vals.count(k) for k in sorted(set(vals))},'closed_two_manifold':all(v==2 for v in vals),'face_components':components}


def normalize_outward(mesh:ObjMesh)->tuple[ObjMesh,bool,float]:
    top=topology_report(mesh)
    if not top['closed_two_manifold']:
        raise ValueError(f"collision OBJ must be closed 2-manifold; edge multiplicities={top['edge_multiplicities']}")
    if top['face_components']!=1:
        raise ValueError(f"R9 contract currently requires one connected closed component; got {top['face_components']}")
    vol=signed_volume(mesh)
    if abs(vol)<1e-8: raise ValueError('closed OBJ signed volume is approximately zero')
    if vol<0:
        faces=[]
        for a,b,c in mesh.faces: faces.append((a,c,b))
        mesh=ObjMesh(mesh.positions,mesh.uvs,mesh.normals,faces,mesh.material_names,mesh.source_sha256)
        vol=-vol
        return mesh,True,vol
    return mesh,False,vol


def to_ir(mesh:ObjMesh,stem:str)->dict:
    mesh,flipped,vol=normalize_outward(mesh)
    mins=[min(p[k] for p in mesh.positions) for k in range(3)];maxs=[max(p[k] for p in mesh.positions) for k in range(3)]
    faces=[]
    for f in mesh.faces:
        faces.append({'v':[c.v for c in f],'vt':[c.vt for c in f],'vn':[c.vn for c in f]})
    top=topology_report(mesh)
    return {
        'format':'EDF6_CUSTOM_MAP_OBJ_IR_V1','stem':stem,'source_obj_sha256':mesh.source_sha256,
        'positions':[list(p) for p in mesh.positions],'uvs':[list(x) for x in mesh.uvs],'normals':[list(x) for x in mesh.normals],
        'faces':faces,'material_names':mesh.material_names,'winding_flipped_by_importer':flipped,'signed_volume':vol,
        'topology':top,'bounds':{'min':mins,'max':maxs},
        'contract':{'triangulated_faces_required':True,'single_material':True,'collision_closed_2_manifold':True,'single_connected_component':True,'units':'EDF map/world metres','axis':'X right, Y up, Z depth'}
    }


def ir_collision(ir:dict):
    verts=[tuple(p) for p in ir['positions']];tris=[tuple(f['v']) for f in ir['faces']]
    return verts,tris
