#!/usr/bin/env python3
"""Bounded automatic multi-tile fresh-navmesh bake from authored triangles.

Pipeline:
  authored triangles
  -> recovered adaptive tile partition
  -> deterministic horizontal clipping into convex per-tile polygons
  -> native-like walkable polygon IR
  -> source-owned clustering/internal hierarchy graph
  -> automatic streaming quick-match + seam graph costs.

This intentionally does NOT claim native boundary simplification/retriangulation
or the full fuzzy streaming-connectivity fallback.  It is a forward, fail-closed
pipeline suitable for controlled fresh-authored geometry and offline validation.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import struct
import sys
from typing import Sequence

_HERE=Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0,str(_HERE))

from fresh_navmesh_ir import BakeOptions, FreshNavMeshIR, build_fresh_navmesh_polygon_ir, _weld_vertices
from fresh_navmesh_polygonize import polygonize_exact_checked
from fresh_navmesh_forward_pipeline import _compact_polygon_vertex_pool
from fresh_navmesh_tile_partition import (
    Aabb3, TilePartitionSettings, TilePartitionResult, partition_authored_triangles,
)
from fresh_navmesh_streaming_auto import AutoStreamingResult, build_auto_streaming
from fresh_navmesh_multitile import build_multitile_structural
from fresh_navmesh_multitile_bundle import build_multitile_bundle

SCHEMA='EDF6_FRESH_NAVMESH_AUTOTILE_V1'


class FreshNavMeshAutotileError(ValueError):
    pass


def _f32(x:float)->float:
    return struct.unpack('<f',struct.pack('<f',float(x)))[0]


def _inside(v, axis:int, bound:float, keep_greater:bool, eps:float=1e-7)->bool:
    return (v[axis] >= bound-eps) if keep_greater else (v[axis] <= bound+eps)


def _intersect(a,b,axis:int,bound:float):
    da=float(b[axis])-float(a[axis])
    if abs(da)<1e-20:
        out=list(a); out[axis]=bound
        return tuple(_f32(x) for x in out)
    t=(float(bound)-float(a[axis]))/da
    t=max(0.0,min(1.0,t))
    out=[float(a[i])+(float(b[i])-float(a[i]))*t for i in range(3)]
    out[axis]=float(bound)
    return tuple(_f32(x) for x in out)


def _points_close(a,b,tol:float)->bool:
    return all(abs(float(a[i])-float(b[i])) <= tol for i in range(3))


def _dedupe_loop(poly,tol:float):
    clean=[]
    for p in poly:
        p=tuple(_f32(x) for x in p)
        if not clean or not _points_close(p,clean[-1],tol):
            clean.append(p)
    if len(clean)>1 and _points_close(clean[0],clean[-1],tol):
        clean.pop()
    return clean


def _clip_plane(poly,axis:int,bound:float,keep_greater:bool,*,cleanup_tolerance:float=1e-7):
    if not poly:return []
    out=[]
    prev=poly[-1]; pin=_inside(prev,axis,bound,keep_greater)
    for cur in poly:
        cin=_inside(cur,axis,bound,keep_greater)
        if cin:
            if not pin: out.append(_intersect(prev,cur,axis,bound))
            out.append(cur)
        elif pin:
            out.append(_intersect(prev,cur,axis,bound))
        prev=cur; pin=cin
    return _dedupe_loop(out,cleanup_tolerance)


def clip_triangle_to_chunk(vertices:Sequence[Sequence[float]],tri:Sequence[int],chunk:Aabb3,*,up_axis:int=1,cleanup_tolerance:float=1e-5):
    if len(tri)!=3: raise FreshNavMeshAutotileError('autotile input must be triangles')
    try: poly=[tuple(_f32(x) for x in vertices[int(i)]) for i in tri]
    except (IndexError,ValueError,TypeError):
        raise FreshNavMeshAutotileError(f'invalid triangle {tri!r}') from None
    horiz=[i for i in range(3) if i!=up_axis]
    for axis in horiz:
        poly=_clip_plane(poly,axis,float(chunk.minimum[axis]),True,cleanup_tolerance=cleanup_tolerance)
        poly=_clip_plane(poly,axis,float(chunk.maximum[axis]),False,cleanup_tolerance=cleanup_tolerance)
        if len(poly)<3:return ()
    return tuple(poly)


def _chunk_polygon_source(vertices,triangles,chunk,up_axis,cleanup_tolerance,merge_groups=None,triangle_indices=None):
    loops=[]
    for i in range(len(triangles)) if triangle_indices is None else triangle_indices:
        p=clip_triangle_to_chunk(vertices,triangles[i],chunk,up_axis=up_axis,cleanup_tolerance=cleanup_tolerance)
        if len(p)>=3: loops.append((p,merge_groups[i] if merge_groups is not None else None))
    # Exact float32 vertex reuse inside one tile.
    unique=sorted({v for loop,_ in loops for v in loop})
    idx={v:i for i,v in enumerate(unique)}
    faces=[]; groups=[]
    for loop,group in loops:
        ids=tuple(idx[v] for v in loop)
        # Collapse any accidental duplicate ids created by plane clipping.
        clean=[]
        for i in ids:
            if not clean or i!=clean[-1]:clean.append(i)
        if len(clean)>1 and clean[0]==clean[-1]:clean.pop()
        if len(set(clean))>=3:
            faces.append(tuple(clean)); groups.append(group)
    return unique,faces,groups


@dataclass(frozen=True)
class AutotileTile:
    source_chunk_ordinal:int
    final_uid:int
    chunk_aabb:Aabb3
    ir:FreshNavMeshIR
    polygonization:dict|None=None


@dataclass(frozen=True)
class AutotileResult:
    partition:TilePartitionResult
    tiles:tuple[AutotileTile,...]
    streaming:AutoStreamingResult

    def to_dict(self)->dict:
        return {
            'schema':SCHEMA,
            'status':'OFFLINE_BOUNDED_END_TO_END_AUTOTILE__RUNTIME_UNQUALIFIED',
            'partition':self.partition.to_dict(),
            'tiles':[
                {'source_chunk_ordinal':t.source_chunk_ordinal,'final_uid':t.final_uid,
                 'faces':len(t.ir.faces),'vertices':len(t.ir.vertices),
                 **({'polygonization':t.polygonization} if t.polygonization is not None else {})} for t in self.tiles
            ],
            'streaming':self.streaming.to_dict(),
            'nonclaims':[
                'native boundary simplification/retriangulation exactness',
                'full fuzzy calculateConnectivity streaming fallback',
                'gap+step bridge generation',
                'EDF6 AI runtime qualification',
            ],
        }


def build_autotiled_ir(
    vertices:Sequence[Sequence[float]],
    triangles:Sequence[Sequence[int]],
    *,
    bake_options:BakeOptions|None=None,
    partition_settings:TilePartitionSettings|None=None,
    bounds:Aabb3|None=None,
    merge_groups:Sequence|None=None,
    local_convex_fallback:bool=False,
    max_output_arity:int=128,
)->AutotileResult:
    bake_options=bake_options or BakeOptions()
    axis={'X':0,'Y':1,'Z':2}[bake_options.up_axis]
    partition_settings=partition_settings or TilePartitionSettings(up_axis=axis)
    if partition_settings.up_axis!=axis:
        raise FreshNavMeshAutotileError('partition up_axis must match bake_options.up_axis')
    if merge_groups is not None and len(merge_groups)!=len(triangles):
        raise FreshNavMeshAutotileError('merge_groups length must match triangles')
    part=partition_authored_triangles(vertices,triangles,settings=partition_settings,bounds=bounds)
    final=[]
    for chunk in part.chunks:
        # Without explicit generation bounds the partition covers the full
        # vertical extent. Its inclusive AABB IDs therefore cover every
        # intersecting source triangle. Keep historical clipping for bounded
        # requests and legacy mode.
        candidates=chunk.source_triangle_ids if local_convex_fallback and bounds is None else None
        vv,ff,groups=_chunk_polygon_source(vertices,triangles,chunk.aabb,axis,bake_options.weld_tolerance,
                                          merge_groups if local_convex_fallback else None,candidates)
        if not ff:
            continue
        try:
            proof=None
            if local_convex_fallback:
                # Weld under the retained IR precision before merging, and
                # keep every exterior segment for reciprocal streaming match.
                vv,remap=_weld_vertices(vv,bake_options.weld_tolerance)
                ff=[tuple(remap[i] for i in loop) for loop in ff]
                poly,proof=polygonize_exact_checked(vv,ff,merge_groups=groups,
                    local_convex_fallback=True,preserve_boundary_vertices=True,max_output_arity=max_output_arity)
                vv,ff=_compact_polygon_vertex_pool(vv,poly.faces)
            ir=build_fresh_navmesh_polygon_ir(vv,ff,options=bake_options)
        except Exception as exc:
            raise FreshNavMeshAutotileError(f'chunk {chunk.ordinal} IR build failed: {exc}') from exc
        if not ir.faces:
            continue
        final.append(AutotileTile(chunk.ordinal,len(final),chunk.aabb,ir,proof))
    if not final:
        raise FreshNavMeshAutotileError('partition produced no walkable final tiles')
    streaming=build_auto_streaming([t.ir for t in final])
    return AutotileResult(part,tuple(final),streaming)


def build_autotiled_hkt(*args, schema_path:Path|None=None, navmesh_variant:str|None=None, **kwargs):
    result=build_autotiled_ir(*args,**kwargs)
    if len(result.streaming.tiles)<2:
        raise FreshNavMeshAutotileError('multi-tile HKT helper requires at least two nonempty final tiles')
    payload,wire=build_multitile_structural(result.streaming.tiles,result.streaming.seams,schema_path,navmesh_variant=navmesh_variant)
    return payload,{'autotile':result.to_dict(),'wire':wire}


def build_autotiled_bundle(*args, placement_count:int, schema_path:Path|None=None, navmesh_variant:str|None=None, **kwargs):
    """Bake one authored triangle source directly to matching HKT + neutral NVMD.

    This is the highest-level bounded backend entry point currently available:
    partition/clipping -> per-tile IR -> cluster/internal graph/clearance -> seams
    -> multi-tile HKT -> ordered UID Section-D neutral NVMD.
    """
    return _emit_autotiled_bundle(build_autotiled_ir(*args,**kwargs),placement_count,schema_path,navmesh_variant)


def build_autotiled_bundle_pair(*args, placement_count:int, schema_path:Path|None=None, **kwargs):
    """Share clipping, tile IR, graph, clearance and seam matching across LOW/HIGH."""
    result=build_autotiled_ir(*args,**kwargs)
    return tuple(_emit_autotiled_bundle(result,placement_count,schema_path,variant) for variant in ('low','high'))


def _emit_autotiled_bundle(result,placement_count,schema_path,navmesh_variant):
    if len(result.streaming.tiles)<2:
        raise FreshNavMeshAutotileError('multi-tile bundle helper requires at least two nonempty final tiles')
    hkt,nvmd,bundle=build_multitile_bundle(
        result.streaming.tiles,result.streaming.seams,
        placement_count=placement_count,schema_path=schema_path,navmesh_variant=navmesh_variant,
    )
    return hkt,nvmd,{'autotile':result.to_dict(),'bundle':bundle}


__all__=['SCHEMA','FreshNavMeshAutotileError','AutotileTile','AutotileResult',
         'clip_triangle_to_chunk','build_autotiled_ir','build_autotiled_hkt','build_autotiled_bundle','build_autotiled_bundle_pair']
