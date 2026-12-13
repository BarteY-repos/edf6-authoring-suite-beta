"""Source-only EDF5 hkpListShape -> compact EDF6 hknpCompoundShape path.

This module is deliberately limited to list bodies whose children normalize to
compact convex primitives. Genuine mesh/static-compound children are rejected
so the caller can route them to the compressed-mesh/terrain serializer instead
of silently replacing them with an oversized or semantically different shape.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Sequence

from compact_collision import CompoundChild, CompoundShapeRefs, ConvexShapeRefs, serialize_compound_shape, serialize_convex_shape
from shape_metadata import F100Build, body_identity, build_compound_f100, build_f100, child_identity
from source_collision import NormalizedPrimitive, list_child_items, normalize_primitive_item


@dataclass(frozen=True)
class CompactChildBuild:
    source_item: int
    normalized: NormalizedPrimitive
    f100: F100Build
    f201: str
    shape: ConvexShapeRefs


@dataclass(frozen=True)
class CompactListBuild:
    source_list_item: int
    body_name: str
    body_ordinal: int
    children: tuple[CompactChildBuild, ...]
    parent_f100: F100Build
    parent_f201: str
    compound: CompoundShapeRefs


def serialize_compact_list_shape(serializer, reader, list_item: int, *, body_name: str,
                                 body_ordinal: int) -> CompactListBuild:
    """Serialize one source hkpListShape as a target compact compound.

    Child wrapper transforms are baked into hull geometry by source_collision,
    which is why target hknpShapeInstance records remain identity transforms.
    All F100/F201 metadata is derived from source geometry/metadata; no EDF6 map
    resource is consulted here.
    """
    source_items = list_child_items(reader, int(list_item))
    if not source_items:
        raise ValueError('cannot compact-serialize an empty hkpListShape')

    child_builds: list[CompactChildBuild] = []
    compound_children: list[CompoundChild] = []
    f100s: list[F100Build] = []
    for source_item in source_items:
        n = normalize_primitive_item(reader, source_item)
        f100 = build_f100(n.hull, n.convex_radius)
        f201 = child_identity(body_name, body_ordinal, n.source_user_data).text
        refs = serialize_convex_shape(
            serializer, n.hull,
            convex_radius=n.convex_radius,
            identity=f201,
            mass_properties_raw=f100.raw,
        )
        child_builds.append(CompactChildBuild(source_item, n, f100, f201, refs))
        f100s.append(f100)
        compound_children.append(CompoundChild(
            shape_item=refs.shape,
            vertices=n.hull.vertices,
            convex_radius=n.convex_radius,
        ))

    parent_f100 = build_compound_f100(tuple(f100s))
    parent_f201 = body_identity(body_name, body_ordinal)
    compound = serialize_compound_shape(
        serializer, tuple(compound_children),
        identity=parent_f201,
        mass_properties_raw=parent_f100.raw,
    )
    return CompactListBuild(
        source_list_item=int(list_item), body_name=body_name, body_ordinal=int(body_ordinal),
        children=tuple(child_builds), parent_f100=parent_f100, parent_f201=parent_f201,
        compound=compound,
    )
