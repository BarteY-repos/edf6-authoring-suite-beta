"""Source-only EDF5 MOPP/static-compound -> EDF6 compressed mesh/compound path."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Sequence

from compact_collision import CompoundChild, serialize_compound_shape, serialize_shape_properties
from compressed_mesh import serialize_compressed_mesh
from shape_metadata import F100Build, body_identity, build_aabb_f100, build_compound_f100
from source_mesh import SourceMesh, DEFAULT_TRIANGLE_TAG


@dataclass(frozen=True)
class MeshShapeBuild:
    source: SourceMesh
    f100: F100Build
    f201: str
    shape_item: int
    mesh_data_item: int

@dataclass(frozen=True)
class MeshCompoundBuild:
    body_name: str
    body_ordinal: int
    children: tuple[MeshShapeBuild,...]
    parent_f100: F100Build
    parent_f201: str
    compound_item: int


def _target_materials(mesh: SourceMesh, *, preserve_material_tags: bool) -> tuple[int,...]:
    if preserve_material_tags:
        return tuple(int(x)&0xffff for x in mesh.triangle_materials)
    return (DEFAULT_TRIANGLE_TAG,)*len(mesh.triangles)


def serialize_source_mesh(serializer, mesh: SourceMesh, *, identity: str,
                          preserve_material_tags: bool=True) -> MeshShapeBuild:
    f100=build_aabb_f100(mesh.aabb)
    props=serialize_shape_properties(serializer,mass_properties_raw=f100.raw,identity=identity)
    mats=_target_materials(mesh,preserve_material_tags=preserve_material_tags)
    sh,md=serialize_compressed_mesh(serializer,mesh.vertices,mesh.triangles,
                                    property_item=props.property_array,
                                    triangle_materials=mats,
                                    allow_nonplanar_quads=True)
    return MeshShapeBuild(mesh,f100,identity,sh,md)


def serialize_mesh_compound(serializer, meshes: Sequence[SourceMesh], *, body_name: str,
                            body_ordinal: int, preserve_material_tags: bool=True, progress=None) -> MeshCompoundBuild:
    if not meshes: raise ValueError('mesh compound needs children')
    identity=body_identity(body_name,body_ordinal)
    builds=[];children=[];f100s=[]
    for mesh_index, mesh in enumerate(meshes):
        b=serialize_source_mesh(serializer,mesh,identity=identity,
                                preserve_material_tags=preserve_material_tags)
        builds.append(b);f100s.append(b.f100)
        children.append(CompoundChild(shape_item=b.shape_item,vertices=mesh.vertices,convex_radius=0.0))
        if progress is not None:
            progress(mesh_index + 1, len(meshes), len(serializer.data))
    pf=build_compound_f100(tuple(f100s))
    estimated_keys=sum(1 << int.from_bytes(serializer.data[serializer.obj_off[b.shape_item]+4:serializer.obj_off[b.shape_item]+8],'little')
                       for b in builds)
    comp=serialize_compound_shape(serializer,tuple(children),identity=identity,mass_properties_raw=pf.raw,
                                  estimated_num_shape_keys=estimated_keys)
    return MeshCompoundBuild(body_name,int(body_ordinal),tuple(builds),pf,identity,comp.shape)


def serialize_mesh_compound_streaming(serializer, mesh_factory, mesh_count: int, *, body_name: str,
                                      body_ordinal: int, preserve_material_tags: bool=True, progress=None) -> MeshCompoundBuild:
    """Serialize a large identity-instance mesh compound without retaining all source meshes.

    ``mesh_factory`` must return a fresh iterable of SourceMesh objects each time.
    Pass 1 keeps only child AABBs. Pass 2 serializes one mesh at a time, computes
    the exact parent bounding radius against the known compound AABB center, and
    retains only target ITEM refs/F100 records. This avoids multi-hundred-MB
    source vertex retention for Desert's 256/114-tile terrain compounds.
    """
    import math
    from compact_collision import union_aabb
    if mesh_count <= 0:
        raise ValueError('mesh_count must be positive')
    child_aabbs=[]; total=None; seen=0
    for mesh in mesh_factory():
        a=mesh.aabb; child_aabbs.append(a); total=a if total is None else union_aabb(total,a); seen+=1
    if seen != mesh_count:
        raise ValueError(f'mesh prepass count {seen} != expected {mesh_count}')
    assert total is not None
    center=((total[0]+total[3])*0.5,(total[1]+total[4])*0.5,(total[2]+total[5])*0.5)

    identity=body_identity(body_name,body_ordinal)
    builds=[]; children=[]; f100s=[]; radius=0.0; seen=0
    for mesh in mesh_factory():
        b=serialize_source_mesh(serializer,mesh,identity=identity,
                                preserve_material_tags=preserve_material_tags)
        builds.append(b); f100s.append(b.f100)
        # Vertices are intentionally not retained after this iteration.
        children.append(CompoundChild(shape_item=b.shape_item,vertices=(),convex_radius=0.0))
        cx,cy,cz=center
        for x,y,z in mesh.vertices:
            d=math.sqrt((x-cx)*(x-cx)+(y-cy)*(y-cy)+(z-cz)*(z-cz))
            if d>radius: radius=d
        seen+=1
        if progress is not None:
            progress(seen,mesh_count,len(serializer.data))
    if seen != mesh_count:
        raise ValueError(f'mesh serialization count {seen} != expected {mesh_count}')
    pf=build_compound_f100(tuple(f100s))
    estimated_keys=sum(1 << int.from_bytes(serializer.data[serializer.obj_off[b.shape_item]+4:serializer.obj_off[b.shape_item]+8],'little')
                       for b in builds)
    comp=serialize_compound_shape(serializer,tuple(children),identity=identity,mass_properties_raw=pf.raw,
                                  estimated_num_shape_keys=estimated_keys,
                                  precomputed_child_aabbs=tuple(child_aabbs),
                                  precomputed_total=total,precomputed_radius=radius)
    return MeshCompoundBuild(body_name,int(body_ordinal),tuple(builds),pf,identity,comp.shape)
