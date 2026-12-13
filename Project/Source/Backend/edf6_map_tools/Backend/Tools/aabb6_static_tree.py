#!/usr/bin/env python3
"""Independent Aabb6 static-tree builder for final navmesh polygon geometry.

No native target tree bytes are required.  The builder uses a deterministic
binary BVH and a conservative 3-axis 4+4-bit quadratic AABB codec whose scale
is 1/226.  Nodes are flattened in preorder; leaves store face indices.
"""
from __future__ import annotations
from dataclasses import dataclass
import struct
from typing import Iterable
import numpy as np

F=np.float32
INV226=F(1.0/226.0)

@dataclass
class BvhNode:
    lo: np.ndarray
    hi: np.ndarray
    face: int | None = None
    left: 'BvhNode | None' = None
    right: 'BvhNode | None' = None
    flat_index: int = -1
    right_index: int = -1


def _v3(v): return np.asarray(v[:3],dtype=np.float32)


def face_bounds(navmesh: dict):
    verts=np.asarray([_v3(v) for v in navmesh['vertices']],dtype=np.float32)
    edges=navmesh['edges']; out=[]
    for face in navmesh['faces']:
        st=int(face['startEdgeIndex']); n=int(face['numEdges'])
        ids=[]
        for e in edges[st:st+n]:
            ids.append(int(e['a'])); ids.append(int(e['b']))
        # Avoid coordinate welding: vertex identity comes from edge indices.
        ids=sorted(set(ids))
        pts=verts[ids]
        out.append((pts.min(axis=0),pts.max(axis=0)))
    return out


def _union(bounds, ids):
    lo=np.min(np.stack([bounds[i][0] for i in ids]),axis=0).astype(np.float32)
    hi=np.max(np.stack([bounds[i][1] for i in ids]),axis=0).astype(np.float32)
    return lo,hi


def build_bvh(bounds):
    """Build deterministic median BVH, splitting the largest centroid extent."""
    cents=np.asarray([(a+b)*F(0.5) for a,b in bounds],dtype=np.float32)
    def rec(ids):
        lo,hi=_union(bounds,ids)
        if len(ids)==1:return BvhNode(lo,hi,face=ids[0])
        c=cents[ids]
        span=c.max(axis=0)-c.min(axis=0)
        axis=int(np.argmax(span))
        ordered=sorted(ids,key=lambda i:(float(cents[i][axis]),i))
        mid=len(ordered)//2
        left=rec(ordered[:mid]); right=rec(ordered[mid:])
        return BvhNode(lo,hi,left=left,right=right)
    if not bounds: raise ValueError('navmesh has no faces')
    return rec(list(range(len(bounds))))


def flatten_preorder(root:BvhNode):
    nodes=[]
    def rec(n):
        n.flat_index=len(nodes); nodes.append(n)
        if n.face is None:
            rec(n.left); n.right_index=len(nodes); rec(n.right)
    rec(root); return nodes


def decode_xyz(parent, xyz):
    p0,p1=parent
    ext=(p1-p0)*INV226
    lo=np.empty(3,dtype=np.float32); hi=np.empty(3,dtype=np.float32)
    for a,b in enumerate(xyz):
        mn=(int(b)>>4)&15; mx=int(b)&15
        lo[a]=F(p0[a] + F(ext[a]*F(mn*mn)))
        hi[a]=F(p1[a] - F(ext[a]*F(mx*mx)))
    return lo,hi


def encode_xyz(parent, child):
    """Conservative quadratic trim. Returns three packed min/max-nibble bytes."""
    p0,p1=parent; out=[]
    for a in range(3):
        ext=F(F(p1[a]-p0[a])*INV226)
        mn=0
        for n in range(1,16):
            decoded=F(p0[a] + F(ext*F(n*n)))
            if decoded <= child[0][a]: mn=n
            else: break
        mx=0
        for n in range(1,16):
            decoded=F(p1[a] - F(ext*F(n*n)))
            if decoded >= child[1][a]: mx=n
            else: break
        out.append((mn<<4)|mx)
    return out


def _encode_payload(n:BvhNode):
    if n.face is not None:
        data=int(n.face)
        if not 0 <= data < (1<<23): raise ValueError('leaf face index overflow')
        return (data>>16)&0x7f, data&0xffff
    delta=n.right_index-n.flat_index
    if delta<=0 or (delta&1): raise ValueError(f'internal right-child delta must be positive even, got {delta}')
    packed=delta>>1
    if packed >= (1<<23): raise ValueError('right-child delta overflow')
    return 0x80|((packed>>16)&0x7f), packed&0xffff


def encode_tree(navmesh:dict):
    bounds=face_bounds(navmesh); root=build_bvh(bounds); flat=flatten_preorder(root)
    domain=(root.lo.copy(),root.hi.copy())
    records=[None]*len(flat); decoded=[None]*len(flat)
    def rec(n,parent):
        xyz=encode_xyz(parent,(n.lo,n.hi)); box=decode_xyz(parent,xyz)
        hi,lo=_encode_payload(n); records[n.flat_index]=(xyz,hi,lo); decoded[n.flat_index]=box
        if n.face is None:
            rec(n.left,box); rec(n.right,box)
    rec(root,domain)
    raw=b''.join(struct.pack('<4BH',xyz[0],xyz[1],xyz[2],hi,lo) for xyz,hi,lo in records)
    return {'domain':domain,'nodes':records,'flat_nodes':flat,'raw_nodes':raw,'decoded_bounds':decoded,'face_bounds':bounds}


def validate_tree(built):
    nodes=built['nodes']; dec=built['decoded_bounds']; fb=built['face_bounds']; N=len(nodes)
    leaves=[]; internal=0; errors=[]
    flat=built.get('flat_nodes')
    for i,(xyz,hi,lo) in enumerate(nodes):
        if flat is not None:
            true=(flat[i].lo,flat[i].hi); d=dec[i]
            if np.any(d[0]>true[0]) or np.any(d[1]<true[1]):
                errors.append(f'node {i}: decoded node does not contain true subtree bound')
        if hi&0x80:
            internal+=1; delta=((((hi&0x7f)<<16)|lo)<<1); r=i+delta
            if i+1>=N or r>=N:errors.append(f'node {i}: child out of range')
        else:
            f=((hi&0x7f)<<16)|lo;leaves.append(f)
            if not 0<=f<len(fb):errors.append(f'node {i}: face {f} out of range');continue
            d=dec[i]; true=fb[f]
            if np.any(d[0]>true[0]) or np.any(d[1]<true[1]):errors.append(f'node {i}: decoded leaf does not contain face {f}')
    if sorted(leaves)!=list(range(len(fb))):errors.append('leaf payloads are not a permutation of all faces')
    if N!=2*len(fb)-1:errors.append('node count != 2*faces-1')
    if internal!=len(fb)-1:errors.append('internal count != faces-1')
    return {'pass':not errors,'errors':errors[:20],'nodes':N,'faces':len(fb),'internal':internal,'leaves':len(leaves)}
