#!/usr/bin/env python3
"""Research-only EDF6 fresh navmesh multi-tile structural emitter.

This module closes a bounded *wire contract*, not the automatic bake:
- caller supplies already-authored per-tile navmesh IR;
- caller supplies cluster assignment + representative face per cluster;
- graph costs are mandatory inputs and are never guessed;
- caller supplies tile seam face/local-edge pairs.

The serializer derives native-observed EDF6 streaming structure source-only:
reciprocal side 0/1 annotations, section UIDs, NavMeshConnection records,
per-side edge AABB XYZ, and GraphConnection topology from unique seam cluster
pairs.  Connection-AABB W lanes use the bounded source-owned value 0.0; native
EDF6 shows that XYZ is semantic while W is not stable enough to promote here.

No EDF5 source map or converted payload is required or consulted by the tool.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence
import hashlib
import struct
import sys

_HERE=Path(__file__).resolve().parent
_BACKEND=_HERE.parent
_RUNTIME=_BACKEND/'Backends'/'full_map_v3'/'CompilerRuntime'
for _p in (_HERE,_RUNTIME):
    if str(_p) not in sys.path: sys.path.insert(0,str(_p))

from fresh_navmesh_ir import FreshNavMeshIR
from fresh_navmesh_hkt_core import root_navmesh_aabb, normalize_navmesh_variant, NAVMESH_RUNTIME_VARIANT_PADDING, attach_clearance_seed_dataset
from fresh_navmesh_graph_cost import hkhalf16_bits, hkhalf16_value
from fresh_navmesh_clearance import ClearanceSeedData
from havok2020_navmesh_type_schema import load_schema, schema_effective_alignments
from havok2020_serializer import Ser, build_payload2
from aabb6_static_tree import encode_tree as build_aabb6_tree, validate_tree as validate_aabb6_tree

SCHEMA='EDF6_FRESH_NAVMESH_MULTITILE_WIRE_V1'
CANONICAL_TYPE_SHA256='1cb8d28487cb5c341dc77e4d758bc4e24c565b911e5b2b03cf0b7f7cad4f2ef9'


def _default_schema_path()->Path:
    return _BACKEND/'Schemas'/'edf6_navmesh_havok_2020_schema_v1.json'


def _bf16_bits(value:float)->int:
    """Directed-graph hkHalf16 storage via native setReal<true> rounding."""
    return hkhalf16_bits(value)


def _bf16_value(value:float)->float:
    return hkhalf16_value(value)


@dataclass(frozen=True)
class TileSpec:
    uid:int
    ir:FreshNavMeshIR
    cluster_indices:tuple[int,...]
    representative_faces:tuple[int,...]
    # Mandatory only for directed inter-cluster adjacencies inside this tile.
    # Kept as the fifth field for backward-compatible positional callers.
    internal_graph_costs:Mapping[tuple[int,int],float]
    # Optional exact graph-node positions from the cluster generator.  Legacy
    # callers may omit this and fall back to the authored Face.centroid.
    representative_positions:tuple[tuple[float,float,float],...]|None = None
    # Optional native-shaped active clearance seeding data for this tile.
    # Low-level callers may keep the historical null-cache path by omitting it.
    clearance_seed:ClearanceSeedData|None = None

    def validate(self)->None:
        self.ir.validate()
        if self.uid<0 or self.uid>0xffffffff: raise ValueError('tile uid out of uint32 range')
        if len(self.cluster_indices)!=len(self.ir.faces): raise ValueError('cluster_indices length mismatch')
        if not self.cluster_indices: raise ValueError('tile must contain at least one face')
        cs=sorted(set(int(x) for x in self.cluster_indices))
        if cs!=list(range(len(cs))): raise ValueError('cluster ids must be contiguous zero-based')
        if len(self.representative_faces)!=len(cs): raise ValueError('representative_faces length mismatch')
        if self.representative_positions is not None and len(self.representative_positions)!=len(cs):
            raise ValueError('representative_positions length mismatch')
        for c,fi in enumerate(self.representative_faces):
            if not 0<=fi<len(self.ir.faces): raise ValueError(f'cluster {c} representative face OOB')
            if int(self.cluster_indices[fi])!=c: raise ValueError(f'cluster {c} representative face does not belong to cluster')


@dataclass(frozen=True)
class MeshSeam:
    a_face:int
    a_local_edge:int
    b_face:int
    b_local_edge:int


@dataclass(frozen=True)
class SeamSpec:
    a_tile:int
    b_tile:int
    mesh_connections:tuple[MeshSeam,...]
    # key=(aCluster,bCluster), value=(A->B cost, B->A cost)
    graph_costs:Mapping[tuple[int,int],tuple[float,float]]


def _face_ranges(ir:FreshNavMeshIR)->list[tuple[int,int]]:
    out=[];cur=0
    for f in ir.faces:
        out.append((cur,len(f.vertices)));cur+=len(f.vertices)
    if cur!=len(ir.half_edges): raise ValueError('IR face ranges do not cover half-edges')
    return out


def _edge_global(ir:FreshNavMeshIR,ranges:list[tuple[int,int]],face:int,local:int)->int:
    if not 0<=face<len(ir.faces): raise ValueError('seam face OOB')
    start,n=ranges[face]
    if not 0<=local<n: raise ValueError('seam local edge OOB')
    ei=start+local
    he=ir.half_edges[ei]
    if he.face!=face or he.local_edge!=local: raise ValueError('IR not face-major')
    return ei


def _edge_aabb(ir:FreshNavMeshIR,ei:int)->bytes:
    he=ir.half_edges[ei];a=ir.vertices[he.start];b=ir.vertices[he.end]
    mn=[min(a[k],b[k]) for k in range(3)];mx=[max(a[k],b[k]) for k in range(3)]
    return struct.pack('<8f',mn[0],mn[1],mn[2],0.0,mx[0],mx[1],mx[2],0.0)


def _internal_cluster_adjacency(tile:TileSpec)->set[tuple[int,int]]:
    out=set()
    for he in tile.ir.half_edges:
        if he.twin is None: continue
        a=int(tile.cluster_indices[he.face]);b=int(tile.cluster_indices[tile.ir.half_edges[he.twin].face])
        if a!=b: out.add((a,b))
    return out


def _allocate_tile(s:Ser,tile:TileSpec,navmesh_variant:str|None=None):
    tile.validate();ir=tile.ir;ranges=_face_ranges(ir)
    # vertices
    vraw=b''.join(struct.pack('<4f',*v,0.0) for v in ir.vertices)
    vref=s.allocate_array('hkVector4',len(ir.vertices),vraw)
    # faces
    fraw=bytearray(16*len(ir.faces))
    for fi,(start,n) in enumerate(ranges):
        struct.pack_into('<iiHHHH',fraw,fi*16,start,-1,n,0,int(tile.cluster_indices[fi]),0)
    fref=s.allocate_array('hkaiNavMesh::Face',len(ir.faces),fraw)
    # edges
    eraw=bytearray(20*len(ir.half_edges))
    for ei,he in enumerate(ir.half_edges):
        oe=0xffffffff if he.twin is None else int(he.twin)
        of=0xffffffff if he.twin is None else int(ir.half_edges[he.twin].face)
        struct.pack_into('<IIII',eraw,ei*20,int(he.start),int(he.end),oe,of)
        eraw[ei*20+16]=4
        eraw[ei*20+17]=0
        struct.pack_into('<H',eraw,ei*20+18,0)
    eref=s.allocate_array('hkaiNavMesh::Edge',len(ir.half_edges),eraw)
    fd=s.allocate_array('int',len(ir.faces),struct.pack('<'+'i'*len(ir.faces),*([1]*len(ir.faces))))
    ed=s.allocate_array('int',len(ir.half_edges),struct.pack('<'+'i'*len(ir.half_edges),*([0]*len(ir.half_edges))))
    nav=s.allocate_object('hkaiNavMesh',bytearray(112));s.patch(nav,0,fref);s.patch(nav,4,eref);s.patch(nav,8,vref);s.patch(nav,16,fd);s.patch(nav,20,ed)
    s.overwrite(nav,24,struct.pack('<II',1,1));s.overwrite(nav,32,b'\0')
    amin,amax=root_navmesh_aabb(ir,navmesh_variant);s.overwrite(nav,48,struct.pack('<8f',*(amin+amax)));s.overwrite(nav,80,struct.pack('<f',0.0));s.overwrite(nav,84,struct.pack('<I',0))
    # source-owned Aabb6 tree
    tree_nav={'vertices':[list(v)+[0.0] for v in ir.vertices],'faces':[{'startEdgeIndex':st,'numEdges':n} for st,n in ranges],'edges':[{'a':he.start,'b':he.end} for he in ir.half_edges]}
    bt=build_aabb6_tree(tree_nav);gate=validate_aabb6_tree(bt)
    if not gate['pass']: raise ValueError('Aabb6 validation failed: '+'; '.join(gate['errors']))
    nr=s.allocate_array('hkcdCompressedAabbCodecs::Aabb6BytesCodec',len(bt['nodes']),bt['raw_nodes'])
    dmin,dmax=bt['domain'];impl=s.allocate_object('hkcdStaticAabbTree::Impl',bytearray(48));s.patch(impl,0,nr);s.overwrite(impl,16,struct.pack('<8f',dmin[0],dmin[1],dmin[2],0.0,dmax[0],dmax[1],dmax[2],0.0))
    wrap=s.allocate_object('hkcdStaticAabbTree',bytearray(4));s.patch(wrap,0,impl);it=s.allocate_object('hkaiNavMeshStaticTreeFaceIterator',bytearray(4));s.patch(it,0,wrap);s.patch(nav,92,it)
    attach_clearance_seed_dataset(s, nav, ir, tile.clearance_seed)
    # cluster graph from explicit labels/representatives; topology is derived, costs mandatory.
    ncl=max(tile.cluster_indices)+1
    graph_positions = (
        tile.representative_positions
        if tile.representative_positions is not None
        else tuple(ir.faces[int(tile.representative_faces[c])].centroid for c in range(ncl))
    )
    praw=b''.join(struct.pack('<4f',*graph_positions[c],0.0) for c in range(ncl));pref=s.allocate_array('hkVector4',ncl,praw)
    adj=_internal_cluster_adjacency(tile)
    missing=sorted(adj-set(tile.internal_graph_costs))
    extra=sorted(set(tile.internal_graph_costs)-adj)
    if missing: raise ValueError(f'missing internal graph costs for {missing[:8]}')
    if extra: raise ValueError(f'internal graph costs supplied for nonadjacent clusters {extra[:8]}')
    outgoing={c:[] for c in range(ncl)}
    for a,b in sorted(adj): outgoing[a].append((b,float(tile.internal_graph_costs[(a,b)])))
    gnodes=bytearray(8*ncl);gedges=bytearray();cursor=0
    for c in range(ncl):
        rows=sorted(outgoing[c],key=lambda x:x[0]);struct.pack_into('<ii',gnodes,c*8,cursor,len(rows))
        for target,cost in rows:
            gedges+=struct.pack('<HHI',_bf16_bits(cost),0,int(target));cursor+=1
    nref=s.allocate_array('hkaiDirectedGraphExplicitCost::Node',ncl,gnodes)
    eref_g=s.allocate_array('hkaiDirectedGraphExplicitCost::Edge',cursor,bytes(gedges)) if cursor else 0
    graph=s.allocate_object('hkaiDirectedGraphExplicitCost',bytearray(40));s.patch(graph,0,pref);s.patch(graph,4,nref)
    if eref_g:s.patch(graph,8,eref_g)
    s.overwrite(graph,20,struct.pack('<II',0,0));s.overwrite(graph,32,struct.pack('<I',0))
    return {'nav':nav,'graph':graph,'ranges':ranges,'tree':bt,'clusters':ncl,'adj':adj,'root_aabb':[amin,amax]}


def build_multitile_structural(tiles:Sequence[TileSpec],seams:Sequence[SeamSpec],schema_path:Path|None=None,*,navmesh_variant:str|None=None):
    navmesh_variant=normalize_navmesh_variant(navmesh_variant)
    if len(tiles)<2: raise ValueError('multi-tile emitter requires at least two tiles')
    if len({t.uid for t in tiles})!=len(tiles): raise ValueError('tile UIDs must be unique')
    schema_path=schema_path or _default_schema_path();schema,tb,tbn=load_schema(schema_path)
    if len(tb)!=3960 or hashlib.sha256(tb).hexdigest()!=CANONICAL_TYPE_SHA256: raise ValueError('unexpected NAVMESH TYPE branch')
    s=Ser(tbn,type_alignments=schema_effective_alignments(schema));root=s.allocate_object('hkRootLevelContainer',bytearray(4))
    built=[_allocate_tile(s,t,navmesh_variant) for t in tiles]
    nav_anns=[[] for _ in tiles];graph_anns=[[] for _ in tiles]
    seen_pairs=set();seam_report=[]
    for seam in sorted(seams,key=lambda z:(tiles[z.a_tile].uid,tiles[z.b_tile].uid)):
        if not (0<=seam.a_tile<len(tiles) and 0<=seam.b_tile<len(tiles)) or seam.a_tile==seam.b_tile: raise ValueError('bad seam tile indices')
        ta,tb_tile=tiles[seam.a_tile],tiles[seam.b_tile];ba,bb=built[seam.a_tile],built[seam.b_tile]
        kp=(int(ta.uid),int(tb_tile.uid))
        if kp in seen_pairs or (kp[1],kp[0]) in seen_pairs: raise ValueError('duplicate tile-pair seam')
        seen_pairs.add(kp)
        if not seam.mesh_connections: raise ValueError('streaming seam must contain mesh connections')
        mraw=bytearray();aaraw=bytearray();bbaraw=bytearray();cluster_pairs=set()
        for m in seam.mesh_connections:
            ae=_edge_global(ta.ir,ba['ranges'],m.a_face,m.a_local_edge);be=_edge_global(tb_tile.ir,bb['ranges'],m.b_face,m.b_local_edge)
            mraw+=struct.pack('<IIII',int(m.a_face),ae,int(m.b_face),be);aaraw+=_edge_aabb(ta.ir,ae);bbaraw+=_edge_aabb(tb_tile.ir,be)
            cluster_pairs.add((int(ta.cluster_indices[m.a_face]),int(tb_tile.cluster_indices[m.b_face])))
        supplied=set(seam.graph_costs)
        if supplied!=cluster_pairs:
            raise ValueError(f'seam graph costs must match unique mesh-derived cluster pairs; missing={sorted(cluster_pairs-supplied)} extra={sorted(supplied-cluster_pairs)}')
        # NavMesh streaming object: mesh only + exact own-edge XYZ AABBs.
        ns=s.allocate_object('hkaiStreamingSet',bytearray(28));s.overwrite(ns,0,struct.pack('<II',*kp))
        mr=s.allocate_array('hkaiStreamingSet::NavMeshConnection',len(seam.mesh_connections),mraw);ar=s.allocate_array('hkAabb',len(seam.mesh_connections),aaraw);br=s.allocate_array('hkAabb',len(seam.mesh_connections),bbaraw)
        s.patch(ns,8,mr);s.patch(ns,20,ar);s.patch(ns,24,br)
        # Graph streaming object: graph only; topology exactly unique cluster pairs.
        gs=s.allocate_object('hkaiStreamingSet',bytearray(28));s.overwrite(gs,0,struct.pack('<II',*kp));graw=bytearray()
        for ca,cb in sorted(cluster_pairs):
            ac,bc=seam.graph_costs[(ca,cb)];graw+=struct.pack('<IIIIHH',ca,cb,0,0,_bf16_bits(ac),_bf16_bits(bc))
        gr=s.allocate_array('hkaiStreamingSet::GraphConnection',len(cluster_pairs),graw);s.patch(gs,12,gr)
        nav_anns[seam.a_tile].append((0,ns));nav_anns[seam.b_tile].append((1,ns));graph_anns[seam.a_tile].append((0,gs));graph_anns[seam.b_tile].append((1,gs))
        seam_report.append({'uids':list(kp),'mesh_connections':len(seam.mesh_connections),'graph_connections':len(cluster_pairs),'cluster_pairs':[list(x) for x in sorted(cluster_pairs)],'aabb_w_profile':'SOURCE_OWNED_ZERO__XYZ_NATIVE_OBSERVED_EXACT','graph_costs':'EXPLICIT_CALLER_SUPPLIED_HKHALF16_SETREAL_TRUE_ROUNDED'})
    def ann_array(rows):
        if not rows:return 0
        raw=bytearray(8*len(rows));ref=s.allocate_array('hkaiAnnotatedStreamingSet',len(rows),raw)
        for i,(side,ss) in enumerate(rows): s.overwrite(ref,i*8,bytes([int(side)&0xff,0,0,0])+struct.pack('<I',ss))
        return ref
    for i,b in enumerate(built):
        na=ann_array(sorted(nav_anns[i],key=lambda z:(z[0],z[1])));ga=ann_array(sorted(graph_anns[i],key=lambda z:(z[0],z[1])))
        if na:s.patch(b['nav'],12,na)
        if ga:s.patch(b['graph'],28,ga)
    records=[]
    for i,b in enumerate(built):
        records.extend([
            (f'NavMesh{i}','hkaiNavMesh',b['nav']),
            (f'Graph{i}','hkaiDirectedGraphExplicitCost',b['graph']),
            # Native/runtime-qualified root contract keeps one explicit null
            # query-mediator named variant per navmesh layer/tile identity.
            (f'Mediator{i}','hkaiQueryMediator',0),
        ])
    nv=s.allocate_array('hkRootLevelContainer::NamedVariant',len(records),bytearray(12*len(records)))
    for i,(name,cls,ref) in enumerate(records): s.patch(nv,i*12,s.str_item(name));s.patch(nv,i*12+4,s.str_item(cls));s.patch(nv,i*12+8,ref)
    s.patch(root,0,nv);payload=build_payload2(bytes(s.data),tb,s.items)
    report={'schema':SCHEMA,'status':'OFFLINE_BOUNDED_MULTITILE_WIRE__NOT_RUNTIME_CANDIDATE','tiles':len(tiles),'tile_uids':[int(t.uid) for t in tiles],'navmesh_variant':navmesh_variant,'root_aabb_profile':{'mode':'LEGACY_STRUCTURAL_EXACT_XYZ_W10' if navmesh_variant is None else f'RUNTIME_{navmesh_variant.upper()}','xyz_padding':None if navmesh_variant is None else NAVMESH_RUNTIME_VARIANT_PADDING[navmesh_variant],'tile_aabbs':[b['root_aabb'] for b in built]},'seams':seam_report,'native_edf6_contract':{'reciprocal_side_annotations':True,'mesh_seam_aabb_xyz':'EXACT_OWN_EDGE_AABB','graph_seam_topology':'UNIQUE_MESH_SEAM_CLUSTER_PAIRS','graph_cost_generation':'INTERNAL_SOURCE_OWNED_CLOSED__LOW_LEVEL_API_ACCEPTS_EXPLICIT_COSTS__AUTO_LAYER_AVAILABLE','seam_graph_cost_generation':'SOURCE_OWNED_EUCLIDEAN_GRAPH_NODE_DISTANCE__HKHALF16_SETREAL_TRUE__AUTO_LAYER_AVAILABLE','aabb_w':'UNRESOLVED_NATIVE_AUX__SOURCE_PROFILE_ZERO'},'runtime_blockers':{'automatic_tile_partition':'SOURCE_OWNED_OUTDOOR_AUTOTILE_PIPELINE_INTEGRATED__4_7_13_E2E_PASS__RUNTIME_UNQUALIFIED','cluster_partition':'CLOSED_OFFLINE_FORWARD__RUNTIME_UNQUALIFIED','representative_face_selection_exact':'CLOSED_OFFLINE_FORWARD__NATIVE_REVERSE_NUMERIC_RESIDUALS','internal_graph_cost_generation':'CLOSED_OFFLINE_HIGHER_LEVEL__EXPLICIT_AT_THIS_LOW_LEVEL_API','seam_graph_cost_generation':'CLOSED_OFFLINE_HIGHER_LEVEL_QUICKMATCH_AUTO_LAYER__FULL_FUZZY_CONNECTIVITY_FAIL_CLOSED','agent_ledge_clearance_semantics':'PARTIALLY_CLOSED__ACTIVE_CLEARANCE_AVAILABLE__GAP_STEP_COMBINED_PENDING','edf6_ai_runtime':'NOT_TESTED'},'payload_bytes':len(payload),'payload_sha256':hashlib.sha256(payload).hexdigest()}
    return payload,report

__all__=['TileSpec','MeshSeam','SeamSpec','build_multitile_structural','_bf16_value']
