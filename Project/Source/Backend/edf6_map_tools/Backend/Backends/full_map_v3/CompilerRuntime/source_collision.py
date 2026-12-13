"""EDF5 hkp compact-primitive normalization for the source-only MAD path.

The normalizer consumes already-parsed EDF5 tagfile ITEMs and emits the same
ConvexHull representation used by both compact MAD serialization and MAPO
support/cache generation.  It does not consult an EDF6 map.
"""
from __future__ import annotations
from dataclasses import dataclass
import struct
from typing import Sequence

from compact_collision import ConvexHull, box_hull, cylinder_hull, hull_from_vertices, planar_hull_from_vertices, reduce_convex_vertex_cloud_for_uint8, transform_vertex

_SUPPORTED_WRAPPERS = {'hkpConvexTransformShape', 'hkpConvexTranslateShape'}
_PRIMITIVES = {'hkpBoxShape', 'hkpCylinderShape', 'hkpConvexVerticesShape'}


@dataclass(frozen=True)
class NormalizedPrimitive:
    hull: ConvexHull
    convex_radius: float
    source_user_data: int
    source_leaf_type: str
    source_chain: tuple[str, ...]


def _off(r, idx: int) -> int:
    if not (0 < idx < len(r.items)) or r.items[idx].typ is None:
        raise ValueError(f'invalid source ITEM {idx}')
    return r.dataStart + r.items[idx].offset


def _v4(r, off: int):
    return struct.unpack_from('<4f', r.d, off)


def _userdata(r, idx: int) -> int:
    return int(struct.unpack_from('<Q', r.d, _off(r, idx) + 4)[0])


def _flatten_rotated_vertices(decoded, count: int):
    """Decode EDF5 hkFourTransposedPoints/hkMatrix3f array into xyz vertices.

    ``TagReader`` intentionally collapses count-1 arrays to their single value.
    Therefore a four-vertex convex can expose ``rotatedVertices`` directly as
    one 12-float tuple instead of ``[tuple(...)]``.  Normalize both forms before
    lane extraction; this is representation handling only and does not alter
    source geometry.
    """
    rows = decoded.get('rotatedVertices') or []
    if isinstance(rows, (list, tuple)) and rows and isinstance(rows[0], (int, float)):
        rows = [rows]
    out = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 12:
            continue
        for lane in range(4):
            out.append((float(row[lane]), float(row[4 + lane]), float(row[8 + lane])))
            if len(out) >= count:
                return out
    return out[:count]


def _primitive_local(r, idx: int) -> NormalizedPrimitive:
    o = _off(r, idx); typ = r.items[idx].typ.name
    u = _userdata(r, idx)
    if typ == 'hkpBoxShape':
        he=tuple(abs(float(x)) for x in _v4(r, o + 16)[:3])
        zero=[i for i,x in enumerate(he) if x <= 1e-12]
        if not zero:
            h=box_hull(he)
        elif len(zero)==1:
            # EDFROOM contains a genuine zero-thickness box.  The matched EDF6
            # target keeps it as a planar four-vertex hknpConvexShape.
            ax=zero[0]; live=[i for i in range(3) if i!=ax]
            verts=[]
            for a,b in ((-1,-1),(1,-1),(1,1),(-1,1)):
                v=[0.0,0.0,0.0]; v[live[0]]=a*he[live[0]]; v[live[1]]=b*he[live[1]]; verts.append(tuple(v))
            h=planar_hull_from_vertices(verts)
        else:
            raise ValueError(f'box ITEM {idx}: fewer than two positive half-extents {he}')
        return NormalizedPrimitive(h, struct.unpack_from('<f', r.d, o + 12)[0], u, typ, (typ,))
    if typ == 'hkpCylinderShape':
        h = cylinder_hull(
            _v4(r, o + 32), _v4(r, o + 48),
            struct.unpack_from('<f', r.d, o + 16)[0],
            struct.unpack_from('<f', r.d, o + 20)[0],
            _v4(r, o + 64), _v4(r, o + 80),
        )
        return NormalizedPrimitive(h, struct.unpack_from('<f', r.d, o + 12)[0], u, typ, (typ,))
    if typ == 'hkpConvexVerticesShape':
        decoded = r.readItemValue(idx)
        count = int(decoded.get('numVertices') or 0)
        verts = _flatten_rotated_vertices(decoded, count)
        radius = float(decoded.get('radius') or 0.0)
        # EDF5 hkpConvexVerticesShape plane equations describe the expanded
        # collision surface: core hull vertices sit approximately -radius from
        # those planes.  Shift each plane inward by radius before using it to
        # recover the serialized core topology.
        planes = []
        for p in (decoded.get('planeEquations') or []):
            nx, ny, nz, w = map(float, p[:4])
            nl = (nx*nx + ny*ny + nz*nz) ** 0.5
            planes.append((nx, ny, nz, w + radius * nl))
        if len(verts) != count or count < 4:
            raise ValueError(f'convex ITEM {idx}: decoded {len(verts)} / {count} vertices')
        h = hull_from_vertices(verts, planes)
        if len(h.vertices) > 255:
            reduced = reduce_convex_vertex_cloud_for_uint8(verts, convex_radius=radius, max_vertices=255)
            h = hull_from_vertices(reduced)
        return NormalizedPrimitive(h, radius, u, typ, (typ,))
    raise ValueError(f'unsupported compact primitive {typ}')


def normalize_primitive_item(r, idx: int) -> NormalizedPrimitive:
    """Normalize a primitive or convex transform/translate chain.

    Wrapper transforms are baked into the emitted hull.  The deepest primitive
    owns convexRadius and userData, matching the paired compact-child evidence.
    """
    o = _off(r, idx); typ = r.items[idx].typ.name
    if typ in _PRIMITIVES:
        return _primitive_local(r, idx)
    if typ == 'hkpConvexTranslateShape':
        child = struct.unpack_from('<I', r.d, o + 16)[0]
        p = normalize_primitive_item(r, child)
        tr = _v4(r, o + 32)[:3]
        verts = [(v[0] + tr[0], v[1] + tr[1], v[2] + tr[2]) for v in p.hull.vertices]
        return NormalizedPrimitive(hull_from_vertices(verts), p.convex_radius,
                                   p.source_user_data, p.source_leaf_type,
                                   (typ,) + p.source_chain)
    if typ == 'hkpConvexTransformShape':
        child = struct.unpack_from('<I', r.d, o + 16)[0]
        p = normalize_primitive_item(r, child)
        tr = _v4(r, o + 32)[:3]; q = _v4(r, o + 48); sc = _v4(r, o + 64)[:3]
        verts = [transform_vertex(v, q, tr, sc) for v in p.hull.vertices]
        return NormalizedPrimitive(hull_from_vertices(verts), p.convex_radius,
                                   p.source_user_data, p.source_leaf_type,
                                   (typ,) + p.source_chain)
    if typ == 'hkpStaticCompoundShape':
        raise ValueError('hkpStaticCompoundShape is genuine mesh/terrain compound geometry, not a compact primitive')
    raise ValueError(f'unsupported source shape chain root {typ}')


def list_child_items(r, list_item: int) -> list[int]:
    o = _off(r, list_item)
    if r.items[list_item].typ.name != 'hkpListShape':
        raise ValueError('expected hkpListShape')
    arr = struct.unpack_from('<I', r.d, o + 16)[0]
    ai = r.items[arr]
    return [struct.unpack_from('<I', r.d, r.dataStart + ai.offset + i * 16)[0]
            for i in range(ai.count)]
