"""Source-only compact collision primitives for EDF5 -> EDF6 MAD conversion.

This module contains only independently reconstructed algorithms derived from
observed EDF5/EDF6 data contracts.  It intentionally does not embed or require
native EDF6 map bytes or Havok SDK source.

Current scope:
* compact hknpConvexHull topology construction;
* EDF5 cylinder -> 16-vertex capped octagonal convex hull normalization;
* hknp hull array serialization through the explicit ITEM-kind serializer API;
* hkHalf16-compatible high-16-bit packing helper;
* physical 64-byte hknpShapeInstance records for the zero-local-size free-list
  alias;
* compact compound hkcdSimdTree construction (dummy node 0, root node 1);
* compound AABB/bounding-radius derivation.

F100/F201 policy is implemented in the sibling shape_metadata module so the
geometry serializer remains independent from source naming/material policy.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct
from typing import Iterable, Sequence

Vec3 = tuple[float, float, float]
Plane = tuple[float, float, float, float]
Aabb = tuple[float, float, float, float, float, float]


class HullError(ValueError):
    pass


@dataclass(frozen=True)
class Face:
    indices: tuple[int, ...]
    normal: Vec3
    plane: Plane
    min_half_angle: int


@dataclass(frozen=True)
class EdgeRef:
    face_index: int
    edge_index: int


@dataclass(frozen=True)
class ConvexHull:
    vertices: tuple[Vec3, ...]
    planes: tuple[Plane, ...]
    faces: tuple[Face, ...]
    indices: tuple[int, ...]
    face_links: tuple[EdgeRef, ...]
    vertex_edges: tuple[EdgeRef, ...]
    planar: bool = False

    def validate(self, eps: float = 1e-5) -> None:
        if len(self.vertices) < 4:
            raise HullError("convex hull needs at least four vertices")
        min_faces = 2 if self.planar else 4
        if len(self.faces) < min_faces or len(self.planes) != len(self.faces):
            raise HullError("invalid face/plane population")
        if self.planar and len(self.faces) != 2:
            raise HullError("canonical planar hull must contain exactly two active faces")
        if len(self.face_links) != len(self.indices):
            raise HullError("faceLinks must have one entry per directed face edge")
        if len(self.vertex_edges) != len(self.vertices):
            raise HullError("vertexEdges must have one outgoing edge per vertex")

        directed: dict[tuple[int, int], tuple[int, int]] = {}
        cursor = 0
        for fi, face in enumerate(self.faces):
            if len(face.indices) < 3:
                raise HullError(f"face {fi} has fewer than three vertices")
            for edge_i, a in enumerate(face.indices):
                b = face.indices[(edge_i + 1) % len(face.indices)]
                key = (a, b)
                if key in directed:
                    raise HullError(f"duplicate directed edge {key}")
                directed[key] = (fi, edge_i)

                link = self.face_links[cursor]
                if not (0 <= link.face_index < len(self.faces)):
                    raise HullError(f"face link {cursor} has invalid face index")
                nf = self.faces[link.face_index]
                if not (0 <= link.edge_index < len(nf.indices)):
                    raise HullError(f"face link {cursor} has invalid edge index")
                na = nf.indices[link.edge_index]
                nb = nf.indices[(link.edge_index + 1) % len(nf.indices)]
                if (na, nb) != (b, a):
                    raise HullError(
                        f"face link {cursor} is not the opposite half-edge: "
                        f"{a}->{b} -> {na}->{nb}"
                    )
                cursor += 1

            nx, ny, nz, w = face.plane
            for vi, v in enumerate(self.vertices):
                d = nx * v[0] + ny * v[1] + nz * v[2] + w
                if d > eps:
                    raise HullError(
                        f"plane {fi} does not contain hull on negative side; "
                        f"vertex {vi} distance={d}"
                    )

        for vi, ref in enumerate(self.vertex_edges):
            if not (0 <= ref.face_index < len(self.faces)):
                raise HullError(f"vertexEdges[{vi}] invalid face")
            face = self.faces[ref.face_index]
            if not (0 <= ref.edge_index < len(face.indices)):
                raise HullError(f"vertexEdges[{vi}] invalid edge")
            if face.indices[ref.edge_index] != vi:
                raise HullError(f"vertexEdges[{vi}] does not start at vertex {vi}")


@dataclass(frozen=True)
class HullItemRefs:
    vertices: int
    planes: int
    faces: int
    indices: int
    face_links: int
    vertex_edges: int


@dataclass(frozen=True)
class CompoundChild:
    shape_item: int
    vertices: tuple[Vec3, ...]
    convex_radius: float = 0.0
    rotation: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
    translation: Vec3 = (0.0, 0.0, 0.0)
    scale: Vec3 = (1.0, 1.0, 1.0)
    leaf_index: int = 0xFFFF
    shape_tag: int = 0xFFFF
    destruction_tag: int = 0xFFFF
    flags: int = 0x40


# Native invalid-lane sentinels observed in compact compound trees.  The exact
# bit patterns are retained as scalar constants, not copied tree payloads.
_SENT_POS_BITS = 0x7F7FFFEE
_SENT_NEG_BITS = 0xFF7FFFEE
_SENT_POS = struct.unpack("<f", struct.pack("<I", _SENT_POS_BITS))[0]
_SENT_NEG = struct.unpack("<f", struct.pack("<I", _SENT_NEG_BITS))[0]
_EMPTY_AABB: Aabb = (_SENT_POS, _SENT_POS, _SENT_POS,
                     _SENT_NEG, _SENT_NEG, _SENT_NEG)


def _vsub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _vadd(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _vscale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _length(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _normalize(a: Vec3, eps: float = 1e-12) -> Vec3:
    n = _length(a)
    if n <= eps:
        raise HullError("zero-length vector")
    return (a[0] / n, a[1] / n, a[2] / n)


def _canonical_plane(normal: Vec3, point: Vec3) -> Plane:
    n = _normalize(normal)
    return (n[0], n[1], n[2], -_dot(n, point))


def _polygon_normal(vertices: Sequence[Vec3], loop: Sequence[int]) -> Vec3:
    # Newell's method is stable for polygons with more than three points.
    nx = ny = nz = 0.0
    for i, ia in enumerate(loop):
        ib = loop[(i + 1) % len(loop)]
        a, b = vertices[ia], vertices[ib]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    return _normalize((nx, ny, nz))


def _order_face(vertices: Sequence[Vec3], face_indices: Iterable[int], normal: Vec3) -> tuple[int, ...]:
    """Return the convex boundary cycle of coplanar support vertices.

    Source hkpConvexVerticesShape planes can contain points lying inside a
    polygonal face.  Angularly sorting *all* coplanar points creates spurious
    chords/non-manifold edges, so project to the face plane and run a small 2-D
    monotonic-chain hull.  Collinear interior points are deliberately dropped.
    """
    ids = tuple(dict.fromkeys(int(i) for i in face_indices))
    if len(ids) < 3:
        raise HullError("face needs at least three unique vertices")
    center = (
        sum(vertices[i][0] for i in ids) / len(ids),
        sum(vertices[i][1] for i in ids) / len(ids),
        sum(vertices[i][2] for i in ids) / len(ids),
    )
    n = _normalize(normal)
    u = None
    for i in ids:
        d = _vsub(vertices[i], center)
        # remove tiny off-plane component before selecting a basis
        d = _vsub(d, _vscale(n, _dot(d, n)))
        if _length(d) > 1e-10:
            u = _normalize(d)
            break
    if u is None:
        raise HullError("degenerate face")
    v = _normalize(_cross(n, u))
    pts = []
    for i in ids:
        d = _vsub(vertices[i], center)
        pts.append((_dot(d, u), _dot(d, v), i))
    pts.sort(key=lambda x: (x[0], x[1], x[2]))
    scale = max(1.0, max(max(abs(x), abs(y)) for x, y, _ in pts))
    eps = 1e-10 * scale * scale
    def cross2(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
    lower = []
    for p in pts:
        while len(lower) >= 2 and cross2(lower[-2], lower[-1], p) <= eps:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross2(upper[-2], upper[-1], p) <= eps:
            upper.pop()
        upper.append(p)
    cycle = lower[:-1] + upper[:-1]
    ordered = tuple(p[2] for p in cycle)
    if len(ordered) < 3:
        raise HullError("degenerate projected face")
    if _dot(_polygon_normal(vertices, ordered), n) < 0.0:
        ordered = tuple(reversed(ordered))
    return ordered


def quantize_min_half_angle(angle_radians: float) -> int:
    """Provisional paired-map-compatible angle quantizer.

    Native samples correlate with angle/pi*255.  Exact constructor rounding is
    not yet proven; nearest integer is used here and kept isolated for later
    one-byte tuning.
    """
    if not math.isfinite(angle_radians):
        raise ValueError("angle must be finite")
    x = max(0.0, min(math.pi, float(angle_radians))) * (255.0 / math.pi)
    return max(0, min(255, int(math.floor(x + 0.5))))


def _topology(vertices: Sequence[Vec3], face_loops: Sequence[Sequence[int]], planes: Sequence[Plane], *, face_ordered: bool = False, planar: bool = False) -> ConvexHull:
    if len(face_loops) != len(planes):
        raise HullError("face/plane count mismatch")
    verts = tuple(tuple(map(float, v[:3])) for v in vertices)
    canonical_loops: list[tuple[int, ...]] = []
    canonical_planes: list[Plane] = []
    normals: list[Vec3] = []
    for loop, p in zip(face_loops, planes):
        nx, ny, nz, w = map(float, p)
        nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nlen <= 1e-12:
            raise HullError("zero plane normal")
        n = (nx / nlen, ny / nlen, nz / nlen)
        pw = w / nlen
        if face_ordered:
            ordered = tuple(dict.fromkeys(int(i) for i in loop))
            if len(ordered) < 3:
                raise HullError("face needs at least three unique vertices")
            # Qhull already supplies a manifold triangular facet graph.  Do not
            # project/re-hull those triangles: extremely thin but valid facets
            # occur in quantized EDF5 convexes and can collapse numerically in
            # the 2-D polygon helper.  Only orient the supplied cycle to match
            # the outward plane normal.
            a = verts[ordered[0]]
            orient = None
            for k in range(1, len(ordered) - 1):
                cr = _cross(_vsub(verts[ordered[k]], a), _vsub(verts[ordered[k + 1]], a))
                if _dot(cr, cr) > 1e-40:
                    orient = cr
                    break
            if orient is None:
                raise HullError("degenerate ordered face")
            if _dot(orient, n) < 0.0:
                ordered = (ordered[0],) + tuple(reversed(ordered[1:]))
        else:
            ordered = _order_face(verts, loop, n)
        # Re-derive w from the actual face to remove source quantization drift.
        cp = _canonical_plane(n, verts[ordered[0]])
        # Ensure all vertices are on the negative side.  If not, the supplied
        # normal points inward and must be flipped together with winding.
        if max(_dot(cp[:3], v) + cp[3] for v in verts) > 1e-5:
            n = (-n[0], -n[1], -n[2])
            ordered = tuple(reversed(ordered))
            cp = _canonical_plane(n, verts[ordered[0]])
        canonical_loops.append(ordered)
        canonical_planes.append(cp)
        normals.append(cp[:3])

    directed: dict[tuple[int, int], tuple[int, int]] = {}
    flat_indices: list[int] = []
    for fi, loop in enumerate(canonical_loops):
        for ei, a in enumerate(loop):
            b = loop[(ei + 1) % len(loop)]
            key = (a, b)
            if key in directed:
                raise HullError(f"duplicate directed edge {a}->{b}")
            directed[key] = (fi, ei)
            flat_indices.append(a)

    face_links: list[EdgeRef] = []
    face_min_angles: list[int] = []
    for fi, loop in enumerate(canonical_loops):
        adjacent_angles: list[float] = []
        for ei, a in enumerate(loop):
            b = loop[(ei + 1) % len(loop)]
            other = directed.get((b, a))
            if other is None:
                raise HullError(f"open/non-manifold edge {a}->{b}")
            face_links.append(EdgeRef(*other))
            n2 = normals[other[0]]
            adjacent_angles.append(math.acos(max(-1.0, min(1.0, _dot(normals[fi], n2)))))
        face_min_angles.append(quantize_min_half_angle(min(adjacent_angles)))

    faces: list[Face] = []
    cursor = 0
    for fi, loop in enumerate(canonical_loops):
        faces.append(Face(loop, normals[fi], canonical_planes[fi], face_min_angles[fi]))
        cursor += len(loop)

    vertex_edges: list[EdgeRef | None] = [None] * len(verts)
    for (a, _b), ref in directed.items():
        if vertex_edges[a] is None:
            vertex_edges[a] = EdgeRef(*ref)
    if any(x is None for x in vertex_edges):
        missing = [i for i, x in enumerate(vertex_edges) if x is None]
        raise HullError(f"vertices without outgoing edges: {missing}")

    hull = ConvexHull(
        vertices=verts,
        planes=tuple(canonical_planes),
        faces=tuple(faces),
        indices=tuple(flat_indices),
        face_links=tuple(face_links),
        vertex_edges=tuple(x for x in vertex_edges if x is not None),
        planar=bool(planar),
    )
    hull.validate()
    return hull


def box_hull(half_extents: Sequence[float]) -> ConvexHull:
    hx, hy, hz = (abs(float(x)) for x in half_extents[:3])
    if min(hx, hy, hz) <= 0.0:
        raise HullError("box half-extents must be positive")
    v: tuple[Vec3, ...] = (
        (-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
        (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz),
    )
    loops = (
        (1, 2, 6, 5),   # +X
        (0, 4, 7, 3),   # -X
        (3, 7, 6, 2),   # +Y
        (0, 1, 5, 4),   # -Y
        (4, 5, 6, 7),   # +Z
        (0, 3, 2, 1),   # -Z
    )
    planes = (
        (1.0, 0.0, 0.0, -hx), (-1.0, 0.0, 0.0, -hx),
        (0.0, 1.0, 0.0, -hy), (0.0, -1.0, 0.0, -hy),
        (0.0, 0.0, 1.0, -hz), (0.0, 0.0, -1.0, -hz),
    )
    return _topology(v, loops, planes)


def _stable_perpendicular_basis(axis: Vec3) -> tuple[Vec3, Vec3]:
    n = _normalize(axis)
    ref = (1.0, 0.0, 0.0) if abs(n[0]) < 0.75 else (0.0, 1.0, 0.0)
    u = _normalize(_cross(n, ref))
    v = _normalize(_cross(n, u))
    return u, v


def cylinder_hull(
    vertex_a: Sequence[float],
    vertex_b: Sequence[float],
    cyl_radius: float,
    base_radius_factor: float,
    perpendicular1: Sequence[float] | None = None,
    perpendicular2: Sequence[float] | None = None,
) -> ConvexHull:
    """Normalize EDF5 hkpCylinderShape to the observed EDF6 16-vertex hull.

    The target is a capped 8-sided prism: 8 vertices at each source endpoint,
    with ring radius ``cyl_radius * base_radius_factor``.
    """
    a: Vec3 = tuple(map(float, vertex_a[:3]))  # type: ignore[assignment]
    b: Vec3 = tuple(map(float, vertex_b[:3]))  # type: ignore[assignment]
    axis = _vsub(b, a)
    if _length(axis) <= 1e-10:
        raise HullError("cylinder endpoints coincide")
    n = _normalize(axis)
    cylinder_radius = abs(float(cyl_radius))
    if cylinder_radius <= 0.0:
        raise HullError("cylinder radius must be positive")
    # EDF5's 16-sphere cylinder support representation uses the reduced
    # base-radius factor only for a sufficiently long cylinder.  Short/coin
    # cylinders keep the full cylinder radius.  Paired EUROPE MADs reproduce
    # the same threshold: axis_length >= 2*cylinder_radius.
    ring_radius = (cylinder_radius * abs(float(base_radius_factor))
                   if _dot(axis, axis) >= 4.0 * cylinder_radius * cylinder_radius
                   else cylinder_radius)
    if ring_radius <= 0.0:
        raise HullError("cylinder ring radius must be positive")

    if perpendicular1 is not None:
        p1 = tuple(map(float, perpendicular1[:3]))
        # Remove any axial component before normalizing.
        u0 = _vsub(p1, _vscale(n, _dot(p1, n)))
        u = _normalize(u0)
        if perpendicular2 is not None:
            p2 = tuple(map(float, perpendicular2[:3]))
            v0 = _vsub(p2, _vscale(n, _dot(p2, n)))
            v0 = _vsub(v0, _vscale(u, _dot(v0, u)))
            v = _normalize(v0)
            if _dot(_cross(u, v), n) < 0.0:
                v = _vscale(v, -1.0)
        else:
            v = _normalize(_cross(n, u))
    else:
        u, v = _stable_perpendicular_basis(n)

    verts: list[Vec3] = []
    for center in (a, b):
        for i in range(8):
            ang = 2.0 * math.pi * i / 8.0
            radial = _vadd(_vscale(u, math.cos(ang) * ring_radius),
                           _vscale(v, math.sin(ang) * ring_radius))
            verts.append(_vadd(center, radial))

    loops: list[tuple[int, ...]] = []
    # Side faces.  This winding gives outward radial normals for cross(u,v)=axis.
    for i in range(8):
        j = (i + 1) % 8
        loops.append((i, j, 8 + j, 8 + i))
    # A cap points opposite the axis; B cap points along it.
    loops.append(tuple([0] + list(range(7, 0, -1))))
    loops.append(tuple(range(8, 16)))

    planes: list[Plane] = []
    for loop in loops:
        p0, p1, p2 = (verts[loop[k]] for k in range(3))
        normal = _cross(_vsub(p1, p0), _vsub(p2, p0))
        planes.append(_canonical_plane(normal, p0))
    return _topology(verts, loops, planes)


def planar_hull_from_vertices(vertices: Sequence[Sequence[float]], *, tolerance: float | None = None) -> ConvexHull:
    """Build a two-sided zero-thickness convex polygon representation.

    Havok 2020 accepts planar compact convexes.  EDFROOM provides a matched
    source/native example where four coplanar EDF5 convex vertices remain four
    target ``hknpConvexShape`` vertices rather than being triangulated or
    artificially extruded.  Internally we keep the mathematically minimal two
    active polygon faces; :func:`serialize_hull_arrays` emits the padded target
    face/plane arrays required by the observed wire representation.
    """
    verts: tuple[Vec3, ...] = tuple(tuple(map(float, v[:3])) for v in vertices)  # type: ignore[assignment]
    if len(verts) < 4:
        raise HullError("planar convex needs at least four vertices")
    scale=max(1.0,max(abs(c) for v in verts for c in v))
    tol=float(tolerance) if tolerance is not None else 1e-9*scale
    base=verts[0]; normal=None
    for i in range(1,len(verts)-1):
        for j in range(i+1,len(verts)):
            cr=_cross(_vsub(verts[i],base),_vsub(verts[j],base))
            if _length(cr) > max(1e-12, tol):
                normal=_normalize(cr); break
        if normal is not None: break
    if normal is None:
        raise HullError("planar convex vertices are collinear")
    w=-_dot(normal,base)
    residual=max(abs(_dot(normal,v)+w) for v in verts)
    if residual > tol:
        raise HullError(f"vertices are not coplanar: residual={residual}")
    loop=_order_face(verts,range(len(verts)),normal)
    p=_canonical_plane(normal,verts[loop[0]])
    q=(-p[0],-p[1],-p[2],-p[3])
    return _topology(verts,(loop,tuple(reversed(loop))),(p,q),face_ordered=True,planar=True)


def reduce_convex_vertex_cloud_for_uint8(
    vertices: Sequence[Sequence[float]],
    *,
    convex_radius: float,
    max_vertices: int = 255,
) -> tuple[Vec3, ...]:
    """Deterministically reduce an oversized 3-D convex point cloud.

    ``hknpConvexHull`` vertex references are uint8 on the target wire, so a
    source hull with more than 255 retained extreme points needs a compacting
    pass.  EDFROOM contains matched source examples with 266/333 Qhull extreme
    points; the native target also simplifies these shapes substantially.

    This source-only compatibility pass does *not* consult native geometry.  It
    clusters only near-coincident source extreme points, keeps original source
    coordinates as representatives, pins all six coordinate-AABB supports, and
    verifies the reduced hull against the original support envelope before it is
    accepted.  The clustering cell starts at convexRadius/32 and grows by powers
    of two only as needed to fit the uint8 index space.  A candidate fails closed
    if support/AABB/volume loss exceeds a small radius-relative budget.
    """
    verts: tuple[Vec3, ...] = tuple(tuple(map(float, v[:3])) for v in vertices)  # type: ignore[assignment]
    if len(verts) <= max_vertices:
        return verts
    if max_vertices < 4 or max_vertices > 255:
        raise ValueError('max_vertices must be in [4,255] for the hknp uint8 path')
    try:
        import numpy as _np
        from scipy.spatial import ConvexHull as _SciPyConvexHull
    except ImportError as ex:
        raise HullError('oversized convex reduction requires scipy/Qhull') from ex

    arr = _np.asarray(tuple(dict.fromkeys(verts)), dtype=float)
    if len(arr) < 4:
        raise HullError('oversized convex collapsed below four unique vertices')
    try:
        original = _SciPyConvexHull(arr)
    except Exception as ex:
        raise HullError(f'could not construct source hull for uint8 reduction: {ex}') from ex
    extreme = arr[_np.asarray(original.vertices, dtype=int)]
    if len(extreme) <= max_vertices:
        return tuple(tuple(map(float, v)) for v in extreme)

    mn = extreme.min(axis=0); mx = extreme.max(axis=0); center = (mn + mx) * 0.5
    scale = max(1.0, float(_np.max(_np.abs(extreme))))
    radius = abs(float(convex_radius))
    # Radius is the natural tolerance scale for rounded convexes.  Keep a tiny
    # scale-relative floor so zero-radius holdouts still fail/reduce predictably.
    epsilon = max(radius / 32.0, scale * 1.0e-9)

    # Keep one exact source support for each coordinate axis even if clustering
    # would otherwise choose a different representative from that cell.
    pinned: set[int] = set()
    for axis in range(3):
        pinned.add(int(_np.argmin(extreme[:, axis])))
        pinned.add(int(_np.argmax(extreme[:, axis])))

    normals = _np.asarray(original.equations[:, :3], dtype=float)
    nl = _np.linalg.norm(normals, axis=1)
    normals = normals[nl > 1.0e-15] / nl[nl > 1.0e-15, None]
    directions = _np.vstack((normals, _np.eye(3), -_np.eye(3)))
    old_support = (extreme @ directions.T).max(axis=0)
    old_volume = float(original.volume)

    # The budget is deliberately much smaller than the rounded collision shell.
    support_budget = max(scale * 1.0e-6, radius * 0.05)
    volume_budget = 5.0e-3  # 0.5% maximum shrink; EDFROOM cases are ~0.02% or less.

    for _attempt in range(14):
        buckets: dict[tuple[int, int, int], tuple[float, tuple[float, float, float], int]] = {}
        for i, row in enumerate(extreme):
            keyv = _np.floor((row - mn) / epsilon + 0.5).astype(_np.int64)
            key = (int(keyv[0]), int(keyv[1]), int(keyv[2]))
            tup = (float(row[0]), float(row[1]), float(row[2]))
            # Prefer the representative furthest from the AABB center: this
            # biases toward preserving the outer envelope.  Lexicographic tie
            # breaking makes the choice deterministic.
            score = float(_np.dot(row - center, row - center))
            prev = buckets.get(key)
            if prev is None or score > prev[0] + 1.0e-18 or (abs(score - prev[0]) <= 1.0e-18 and tup < prev[1]):
                buckets[key] = (score, tup, i)
        selected = {rec[2] for rec in buckets.values()} | pinned
        candidate_points = extreme[_np.asarray(sorted(selected), dtype=int)]
        try:
            reduced_qh = _SciPyConvexHull(candidate_points)
        except Exception:
            epsilon *= 2.0
            continue
        reduced = candidate_points[_np.asarray(reduced_qh.vertices, dtype=int)]
        if len(reduced) > max_vertices:
            epsilon *= 2.0
            continue

        new_support = (reduced @ directions.T).max(axis=0)
        max_support_loss = float(_np.max(_np.maximum(0.0, old_support - new_support)))
        aabb_loss = float(_np.max(_np.abs(_np.concatenate((mn - reduced.min(axis=0), mx - reduced.max(axis=0))))))
        rel_volume_loss = 0.0 if old_volume <= 1.0e-30 else max(0.0, (old_volume - float(reduced_qh.volume)) / old_volume)
        if max_support_loss > support_budget or aabb_loss > support_budget or rel_volume_loss > volume_budget:
            raise HullError(
                'uint8 convex reduction exceeded geometry budget: '
                f'{len(extreme)}->{len(reduced)} vertices, supportLoss={max_support_loss:.9g}, '
                f'aabbLoss={aabb_loss:.9g}, volumeLoss={rel_volume_loss:.9g}, budget={support_budget:.9g}'
            )
        return tuple(tuple(map(float, v)) for v in reduced)

    raise HullError(f'could not reduce convex hull from {len(extreme)} to <= {max_vertices} vertices')


def hull_from_vertices(vertices: Sequence[Sequence[float]], source_planes: Sequence[Sequence[float]] | None = None) -> ConvexHull:
    """Build a polygonal convex hull without native target topology bytes.

    Source planes are used when they identify supporting faces.  Otherwise a
    deterministic O(n^4) supporting-plane enumeration is used.  This is aimed
    at the small EDF5 convex-vertices leaf population, not large terrain meshes.
    """
    verts: tuple[Vec3, ...] = tuple(tuple(map(float, v[:3])) for v in vertices)  # type: ignore[assignment]
    if len(verts) < 4:
        raise HullError("need at least four vertices")
    scale = max(1.0, max(abs(c) for v in verts for c in v))
    tol = 1e-5 * scale
    # Detect genuinely coplanar source convexes with a much tighter tolerance
    # than the ordinary support-plane tolerance, so very thin 3-D convexes are
    # not collapsed accidentally.
    try:
        return planar_hull_from_vertices(verts, tolerance=1e-9*scale)
    except HullError:
        pass
    candidates: dict[frozenset[int], tuple[tuple[int, ...], Plane]] = {}

    if source_planes:
        for raw in source_planes:
            if len(raw) < 4:
                continue
            nx, ny, nz, w = map(float, raw[:4])
            nl = math.sqrt(nx * nx + ny * ny + nz * nz)
            if nl <= 1e-12:
                continue
            n = (nx / nl, ny / nl, nz / nl)
            ww = w / nl
            d = [_dot(n, v) + ww for v in verts]
            # Prefer the serialized plane if it is a valid support.  Otherwise
            # retain its normal but derive the support offset from the vertices.
            if max(d) <= tol:
                support = [i for i, x in enumerate(d) if abs(x) <= tol]
                cp = (n[0], n[1], n[2], ww)
            elif min(d) >= -tol:
                n = _vscale(n, -1.0)
                ww = -ww
                d = [-x for x in d]
                support = [i for i, x in enumerate(d) if abs(x) <= tol]
                cp = (n[0], n[1], n[2], ww)
            else:
                projections = [_dot(n, v) for v in verts]
                mx = max(projections)
                support = [i for i, x in enumerate(projections) if abs(x - mx) <= tol]
                cp = (n[0], n[1], n[2], -mx)
            if len(support) >= 3:
                key = frozenset(support)
                candidates[key] = (_order_face(verts, support, cp[:3]), cp)

    # Fast path for EDF5 hkpConvexVerticesShape: its serialized plane equations
    # normally describe the complete support hull.  Build/validate from them
    # first; only pay the O(n^4) fallback cost if topology is incomplete.
    if source_planes and len(candidates) >= 4:
        ordered_source = sorted(candidates.values(), key=lambda x: (min(x[0]), len(x[0]), x[0]))
        try:
            return _topology(verts, [x[0] for x in ordered_source], [x[1] for x in ordered_source])
        except HullError:
            pass

    # Fast generic path for larger point clouds.  scipy/Qhull is optional: it
    # discovers only the geometric convex hull.  We keep its manifold triangular
    # facets rather than over-merging near-coplanar quantized EDF5 faces; the
    # target hknp hull accepts triangular faces and this preserves the exact
    # convex solid.
    if len(verts) >= 12:
        try:
            import numpy as _np
            from scipy.spatial import ConvexHull as _SciPyConvexHull
            # Drop only bit-identical duplicate source vertices before Qhull.
            # Near-duplicate points are intentionally retained: several native
            # EDF5 convexes use very thin legitimate facets.
            qinput = tuple(dict.fromkeys(verts))
            qh = _SciPyConvexHull(_np.asarray(qinput, dtype=float))
            extreme = sorted(int(i) for i in qh.vertices)
            remap = {old: new for new, old in enumerate(extreme)}
            subverts = tuple(qinput[i] for i in extreme)
            qloops = []
            qplanes = []
            for simplex, eq in zip(qh.simplices, qh.equations):
                ids = tuple(remap[int(i)] for i in simplex)
                nx, ny, nz, w = map(float, eq[:4])
                qloops.append(ids)
                qplanes.append((nx, ny, nz, w))
            return _topology(subverts, qloops, qplanes, face_ordered=True)
        except ImportError:
            pass

    # Last-resort dependency-free supporting-plane enumeration.
    nverts = len(verts)
    for ia in range(nverts - 2):
        for ib in range(ia + 1, nverts - 1):
            ab = _vsub(verts[ib], verts[ia])
            for ic in range(ib + 1, nverts):
                normal = _cross(ab, _vsub(verts[ic], verts[ia]))
                if _length(normal) <= 1e-10 * scale:
                    continue
                n = _normalize(normal)
                w = -_dot(n, verts[ia])
                ds = [_dot(n, v) + w for v in verts]
                if max(ds) <= tol:
                    pass
                elif min(ds) >= -tol:
                    n = _vscale(n, -1.0)
                    w = -w
                    ds = [-x for x in ds]
                else:
                    continue
                support = [i for i, x in enumerate(ds) if abs(x) <= tol]
                if len(support) < 3:
                    continue
                key = frozenset(support)
                if key not in candidates:
                    cp = (n[0], n[1], n[2], w)
                    candidates[key] = (_order_face(verts, support, n), cp)

    if len(candidates) < 4:
        raise HullError(f"could not construct closed convex hull: {len(candidates)} faces")
    # Deterministic ordering independent of triple enumeration details.
    ordered_candidates = sorted(candidates.values(), key=lambda x: (min(x[0]), len(x[0]), x[0]))
    loops = [x[0] for x in ordered_candidates]
    planes = [x[1] for x in ordered_candidates]
    try:
        return _topology(verts, loops, planes)
    except HullError as primary_error:
        # Small, extremely thin convexes can make the dependency-free
        # supporting-plane merge ambiguous even though the point cloud is a
        # valid 3-D convex.  Larger clouds already use Qhull above.  Use the
        # same independent geometric fallback here *only after* the existing
        # small-cloud route has failed, so every previously successful build
        # remains byte-identical.
        try:
            import numpy as _np
            from scipy.spatial import ConvexHull as _SciPyConvexHull
            qinput = tuple(dict.fromkeys(verts))
            qh = _SciPyConvexHull(_np.asarray(qinput, dtype=float))
            extreme = sorted(int(i) for i in qh.vertices)
            remap = {old: new for new, old in enumerate(extreme)}
            subverts = tuple(qinput[i] for i in extreme)
            qloops = []
            qplanes = []
            for simplex, eq in zip(qh.simplices, qh.equations):
                qloops.append(tuple(remap[int(i)] for i in simplex))
                nx, ny, nz, w = map(float, eq[:4])
                qplanes.append((nx, ny, nz, w))
            return _topology(subverts, qloops, qplanes, face_ordered=True)
        except ImportError:
            raise primary_error


def serialize_hull_arrays(serializer, hull: ConvexHull) -> HullItemRefs:
    """Allocate all six hknpConvexHull arrays explicitly as VARN ITEMs."""
    hull.validate()
    vraw = b"".join(struct.pack("<3f", *v) for v in hull.vertices)
    fraw = bytearray()
    iraw = bytearray()
    if hull.planar:
        # Matched EDFROOM5 -> EDFROOM601 evidence shows the target keeps the
        # zero-thickness polygon as a convex shape but pads face/plane arrays to
        # the vertex population.  Only the first two faces own unique index
        # ranges; remaining records repeat face 0.  Generate that structure from
        # source geometry rather than copying target bytes.
        pad=max(4,len(hull.vertices))
        planes=list(hull.planes)+[hull.planes[0]]*(pad-len(hull.planes))
        praw=b"".join(struct.pack("<4f",*p) for p in planes)
        for fi in range(pad):
            face=hull.faces[fi] if fi < 2 else hull.faces[0]
            first=0 if fi != 1 else len(hull.faces[0].indices)
            fraw += struct.pack("<HBB", first, len(face.indices), face.min_half_angle)
        for face in hull.faces:
            for i in face.indices:
                if i > 0xFF:
                    raise HullError("hknp convex hull vertex index exceeds uint8")
                iraw.append(i)
    else:
        praw = b"".join(struct.pack("<4f", *p) for p in hull.planes)
        cursor = 0
        for face in hull.faces:
            if cursor > 0xFFFF:
                raise HullError("face index stream exceeds hknpConvexHull::Face::firstIndex")
            if len(face.indices) > 0xFF:
                raise HullError("face has more than 255 vertices")
            fraw += struct.pack("<HBB", cursor, len(face.indices), face.min_half_angle)
            for i in face.indices:
                if i > 0xFF:
                    raise HullError("hknp convex hull vertex index exceeds uint8")
                iraw.append(i)
            cursor += len(face.indices)
    lraw = b"".join(struct.pack("<HBB", e.face_index, e.edge_index, 0) for e in hull.face_links)
    eraw = b"".join(struct.pack("<HBB", e.face_index, e.edge_index, 0) for e in hull.vertex_edges)
    return HullItemRefs(
        vertices=serializer.allocate_array("hkFloat3", len(hull.vertices), vraw),
        planes=serializer.allocate_array("hkVector4", (max(4,len(hull.vertices)) if hull.planar else len(hull.planes)), praw),
        faces=serializer.allocate_array("hknpConvexHull::Face", (max(4,len(hull.vertices)) if hull.planar else len(hull.faces)), bytes(fraw)),
        indices=serializer.allocate_array("hkUint8", len(iraw), bytes(iraw)),
        face_links=serializer.allocate_array("hknpConvexHull::Edge", len(hull.face_links), lraw),
        vertex_edges=serializer.allocate_array("hknpConvexHull::Edge", len(hull.vertex_edges), eraw),
    )


def hk_half16_truncate(value: float) -> int:
    """Pack Havok hkHalf16 as the high 16 bits of an IEEE-754 float32."""
    bits = struct.unpack("<I", struct.pack("<f", float(value)))[0]
    return (bits >> 16) & 0xFFFF


def estimate_max_allowed_penetration(hull: ConvexHull, convex_radius: float = 0.0) -> float:
    """Compatibility estimate: minimum rounded support width / 6.

    Paired compact boxes/cylinders show that the constructor uses the full
    rounded width (core support width plus two convex-radius shells), then stores
    the result as Havok hkHalf16/bfloat-like high bits.  Source-vs-native tests
    are normally within one or two hkHalf16 ULPs; the final exporter float-order
    convention is therefore still treated as compatibility-level, not byte-exact.
    """
    if hull.planar:
        # The matched native planar EDFROOM convex tracks the smallest positive
        # coordinate-AABB span for this tolerance rather than requiring physical
        # thickness normal to the polygon plane.  The final hkHalf16 is typically
        # within one ULP of the native exporter.
        mins=[min(v[i] for v in hull.vertices) for i in range(3)]
        maxs=[max(v[i] for v in hull.vertices) for i in range(3)]
        # Native planar EDFROOM examples follow the smallest coordinate-AABB
        # extent; an exactly zero axis is internally kept at a tiny positive
        # tolerance.  2^-22 reproduces the observed order of magnitude and stays
        # within one hkHalf16 ULP of the matched zero-thickness box.
        spans=[max(2.0**-22,maxs[i]-mins[i]) for i in range(3)]
        return (min(spans) + 2.0 * max(0.0, float(convex_radius))) / 6.0
    widths = []
    for p in hull.planes:
        n = p[:3]
        proj = [_dot(n, v) for v in hull.vertices]
        widths.append(max(proj) - min(proj))
    if not widths or min(widths) <= 0.0:
        raise HullError("cannot derive positive hull thickness")
    return (min(widths) + 2.0 * max(0.0, float(convex_radius))) / 6.0


def aabb_from_vertices(vertices: Sequence[Vec3]) -> Aabb:
    if not vertices:
        raise ValueError("vertices must not be empty")
    return (
        min(v[0] for v in vertices), min(v[1] for v in vertices), min(v[2] for v in vertices),
        max(v[0] for v in vertices), max(v[1] for v in vertices), max(v[2] for v in vertices),
    )


def union_aabb(a: Aabb, b: Aabb) -> Aabb:
    return (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]),
            max(a[3], b[3]), max(a[4], b[4]), max(a[5], b[5]))


def transform_vertex(v: Vec3, rotation: Sequence[float], translation: Vec3, scale: Vec3) -> Vec3:
    # Quaternion x,y,z,w.  This keeps the compound helper independent from the
    # upstream normalization choice (transforms may already have been baked).
    x, y, z, w = map(float, rotation[:4])
    qn = math.sqrt(x*x + y*y + z*z + w*w)
    if qn <= 1e-12:
        raise ValueError("zero quaternion")
    x, y, z, w = x/qn, y/qn, z/qn, w/qn
    px, py, pz = v[0] * scale[0], v[1] * scale[1], v[2] * scale[2]
    # q * p * q^-1 expanded.
    tx = 2.0 * (y * pz - z * py)
    ty = 2.0 * (z * px - x * pz)
    tz = 2.0 * (x * py - y * px)
    rx = px + w * tx + (y * tz - z * ty)
    ry = py + w * ty + (z * tx - x * tz)
    rz = pz + w * tz + (x * ty - y * tx)
    return (rx + translation[0], ry + translation[1], rz + translation[2])


def child_world_vertices(child: CompoundChild) -> tuple[Vec3, ...]:
    return tuple(transform_vertex(v, child.rotation, child.translation, child.scale) for v in child.vertices)


def pack_shape_instance(child: CompoundChild) -> bytes:
    if not (0 <= child.leaf_index <= 0xFFFF):
        raise ValueError("leaf_index out of uint16 range")
    raw = bytearray(64)
    struct.pack_into("<4f", raw, 0, *map(float, child.rotation))
    struct.pack_into("<3f", raw, 16, *map(float, child.translation))
    struct.pack_into("<H", raw, 28, child.leaf_index)
    struct.pack_into("<B", raw, 30, child.flags & 0xFF)
    struct.pack_into("<3f", raw, 32, *map(float, child.scale))
    struct.pack_into("<H", raw, 44, child.shape_tag & 0xFFFF)
    struct.pack_into("<H", raw, 46, child.destruction_tag & 0xFFFF)
    struct.pack_into("<I", raw, 48, child.shape_item & 0xFFFFFFFF)
    return bytes(raw)


def serialize_instance_freelist(serializer, children: Sequence[CompoundChild]) -> tuple[int, bytes]:
    """Serialize physical 64-byte instances using the zero-size alias ITEM.

    Returns ``(item_index, inline_header)`` where inline_header is the 12-byte
    hkFreeListRelArray state: element ref, firstFree=-1, numAllocated=count.
    """
    if not children:
        raise ValueError("compound needs at least one child")
    raw = b"".join(pack_shape_instance(c) for c in children)
    item = serializer.allocate_array("hkFreeListArrayElement", len(children), raw, alignment=16)
    header = struct.pack("<IiI", item, -1, len(children))
    return item, header


@dataclass
class _TreeNode:
    is_leaf: bool
    lanes: list[tuple[Aabb, int | "_TreeNode"]]
    union: Aabb
    index: int = -1


def _union_many(aabbs: Sequence[Aabb]) -> Aabb:
    if not aabbs:
        raise ValueError("empty AABB list")
    out = aabbs[0]
    for a in aabbs[1:]:
        out = union_aabb(out, a)
    return out


def build_compound_simd_tree(instance_aabbs: Sequence[Aabb]) -> bytes:
    """Build a compact 4-way compound tree with native root/dummy semantics.

    Node 0 is invalid/sentinel, node 1 is always a non-leaf root, and terminal
    nodes carry instance indices in their four data lanes.  For 256 instances
    this produces 86 nodes (dummy + 1 + 4 + 16 + 64); for one instance it
    produces the observed three-node dummy/root/leaf form.
    """
    if not instance_aabbs:
        raise ValueError("compound tree requires at least one AABB")
    aabbs = [tuple(map(float, a)) for a in instance_aabbs]
    for i, a in enumerate(aabbs):
        if not (a[0] <= a[3] and a[1] <= a[4] and a[2] <= a[5]):
            raise ValueError(f"invalid AABB {i}: {a}")

    level: list[_TreeNode] = []
    for start in range(0, len(aabbs), 4):
        lanes = [(aabbs[i], i) for i in range(start, min(start + 4, len(aabbs)))]
        level.append(_TreeNode(True, lanes, _union_many([x[0] for x in lanes])))

    while len(level) > 1:
        parents: list[_TreeNode] = []
        for start in range(0, len(level), 4):
            children = level[start:start + 4]
            lanes = [(c.union, c) for c in children]
            parents.append(_TreeNode(False, lanes, _union_many([c.union for c in children])))
        level = parents

    top = level[0]
    # Native one-child/small compounds still use root=1 as an internal node.
    root = top if not top.is_leaf else _TreeNode(False, [(top.union, top)], top.union)

    ordered: list[_TreeNode] = [root]
    cursor = 0
    while cursor < len(ordered):
        node = ordered[cursor]
        cursor += 1
        if not node.is_leaf:
            for _aabb, target in node.lanes:
                assert isinstance(target, _TreeNode)
                ordered.append(target)
    for idx, node in enumerate(ordered, start=1):
        node.index = idx

    out = bytearray((len(ordered) + 1) * 128)

    def write_lane(raw: bytearray, base: int, lane: int, a: Aabb, data: int) -> None:
        struct.pack_into("<f", raw, base + 0 + lane * 4, a[0])
        struct.pack_into("<f", raw, base + 16 + lane * 4, a[3])
        struct.pack_into("<f", raw, base + 32 + lane * 4, a[1])
        struct.pack_into("<f", raw, base + 48 + lane * 4, a[4])
        struct.pack_into("<f", raw, base + 64 + lane * 4, a[2])
        struct.pack_into("<f", raw, base + 80 + lane * 4, a[5])
        struct.pack_into("<I", raw, base + 96 + lane * 4, data & 0xFFFFFFFF)

    # Dummy node 0: invalid bounds, non-leaf, zero child ids.
    for lane in range(4):
        write_lane(out, 0, lane, _EMPTY_AABB, 0)
    struct.pack_into("<I", out, 112, 0)

    for node in ordered:
        base = node.index * 128
        for lane in range(4):
            if lane < len(node.lanes):
                a, target = node.lanes[lane]
                data = target if node.is_leaf else target.index  # type: ignore[union-attr]
                write_lane(out, base, lane, a, int(data))
            else:
                write_lane(out, base, lane, _EMPTY_AABB, 0xFFFFFFFF if node.is_leaf else 0)
        struct.pack_into("<I", out, base + 112, 1 if node.is_leaf else 0)
    return bytes(out)


def compound_bounds(children: Sequence[CompoundChild]) -> tuple[Aabb, float, tuple[Aabb, ...]]:
    if not children:
        raise ValueError("compound needs children")
    world = [child_world_vertices(c) for c in children]
    child_aabbs_list: list[Aabb] = []
    for child, verts in zip(children, world):
        core = aabb_from_vertices(verts)
        r = max(0.0, float(child.convex_radius))
        child_aabbs_list.append((
            core[0] - r, core[1] - r, core[2] - r,
            core[3] + r, core[4] + r, core[5] + r,
        ))
    child_aabbs = tuple(child_aabbs_list)
    total = _union_many(child_aabbs)
    center = ((total[0] + total[3]) * 0.5,
              (total[1] + total[4]) * 0.5,
              (total[2] + total[5]) * 0.5)
    radius = 0.0
    for child, verts in zip(children, world):
        for v in verts:
            radius = max(radius, _length(_vsub(v, center)) + max(0.0, child.convex_radius))
    return total, radius, child_aabbs


def serialize_compound_acceleration(serializer, children: Sequence[CompoundChild]) -> tuple[int, bytes, int, bytes, Aabb, float]:
    """Allocate instance/free-list and SIMD nodes; return fields for a compound.

    The returned 32-byte bounding-volume block is suitable for placement at
    hknpCompoundShape +0x5c (offset 92): empty dynamic AABB tree, SIMD nodes,
    isCompact=1, bounding-volume type=2 (SIMD tree).
    """
    inst_item, freelist_header = serialize_instance_freelist(serializer, children)
    total, radius, child_aabbs = compound_bounds(children)
    tree_raw = build_compound_simd_tree(child_aabbs)
    tree_item = serializer.allocate_array("hkcdSimdTree::Node", len(tree_raw) // 128, tree_raw, alignment=16)
    bvd = bytearray(32)
    struct.pack_into("<I", bvd, 20, tree_item)
    struct.pack_into("<B", bvd, 24, 1)  # hkcdSimdTree::isCompact
    struct.pack_into("<B", bvd, 28, 2)  # SIMD_TREE
    return inst_item, freelist_header, tree_item, bytes(bvd), total, radius


# Property keys observed in the compact native convex family.
F100_MASS_PROPERTIES_KEY = 0xF100
F201_IDENTITY_KEY = 0xF201


@dataclass(frozen=True)
class ShapePropertyRefs:
    property_array: int
    mass_object: int = 0
    identity_object: int = 0
    identity_chars: int = 0


def serialize_identity_object(serializer, identity: str) -> tuple[int, int]:
    """Serialize an F201-compatible hkStringObject from caller-owned identity.

    This encodes only the reflected mechanics.  Source-derived F201 text policy
    lives in shape_metadata and is passed here explicitly.
    """
    if not identity or '\x00' in identity:
        raise ValueError('identity must be non-empty and contain no NUL')
    chars = serializer.str_item(identity)
    obj = serializer.allocate_object('hkStringObject', struct.pack('<I', chars))
    return obj, chars


def serialize_shape_properties(
    serializer,
    *,
    mass_properties_raw: bytes | None = None,
    identity: str | None = None,
) -> ShapePropertyRefs:
    """Serialize the compact shape property array using explicit ITEM kinds.

    ``mass_properties_raw`` must be an independently generated 32-byte target
    ``hknpShapeMassProperties`` record; this function never accepts or fetches a
    native EDF6 object/template.  F100 byte packing is implemented independently
    in havok_packing/shape_metadata; callers may still omit it for structural tests.

    F100 precedes F201 when both are present, matching the current intended
    canonical order.  The property array itself is always VARN, even if it has
    only one entry.
    """
    entries: list[tuple[int, int]] = []
    mass_item = 0
    identity_item = 0
    identity_chars = 0
    if mass_properties_raw is not None:
        raw = bytes(mass_properties_raw)
        if len(raw) != 32:
            raise ValueError('hknpShapeMassProperties must be exactly 32 bytes')
        mass_item = serializer.allocate_object('hknpShapeMassProperties', raw)
        entries.append((mass_item, F100_MASS_PROPERTIES_KEY))
    if identity is not None:
        identity_item, identity_chars = serialize_identity_object(serializer, identity)
        entries.append((identity_item, F201_IDENTITY_KEY))
    if not entries:
        return ShapePropertyRefs(0)
    raw = bytearray(8 * len(entries))
    for i, (obj, key) in enumerate(entries):
        struct.pack_into('<IH', raw, i * 8, obj, key)
    arr = serializer.allocate_array('hknpShapeProperties::Property', len(entries), raw)
    return ShapePropertyRefs(arr, mass_item, identity_item, identity_chars)


@dataclass(frozen=True)
class ConvexShapeRefs:
    shape: int
    hull: HullItemRefs
    properties: ShapePropertyRefs
    max_allowed_penetration: float


def serialize_convex_shape(
    serializer,
    hull: ConvexHull,
    *,
    convex_radius: float,
    identity: str | None = None,
    mass_properties_raw: bytes | None = None,
    dispatch_type: int = 2,
    flags: int = 0x43,
    num_shape_key_bits: int = 0,
    user_data: int = 0,
    max_allowed_penetration: float | None = None,
) -> ConvexShapeRefs:
    """Serialize one compact 52-byte hknpConvexShape as a PTR ITEM.

    Header defaults are scoped to the observed compact-convex family: shape
    type CONVEX=0, convex-family dispatch 2, and HEIGEN's common flags 0x43.
    Radius is intentionally caller-supplied; there is no universal 0.03 rule.
    """
    hull.validate()
    if not math.isfinite(convex_radius) or convex_radius < 0.0:
        raise ValueError('convex_radius must be finite and non-negative')
    if not (0 <= dispatch_type <= 0xFF and 0 <= flags <= 0xFFFF):
        raise ValueError('dispatch/flags out of range')
    if not (0 <= num_shape_key_bits <= 0xFFFFFFFF and 0 <= user_data <= 0xFFFFFFFFFFFFFFFF):
        raise ValueError('shape header integer out of range')

    hrefs = serialize_hull_arrays(serializer, hull)
    props = serialize_shape_properties(
        serializer,
        mass_properties_raw=mass_properties_raw,
        identity=identity,
    )
    penetration = estimate_max_allowed_penetration(hull, convex_radius) if max_allowed_penetration is None else float(max_allowed_penetration)
    if not math.isfinite(penetration) or penetration < 0.0:
        raise ValueError('max_allowed_penetration must be finite and non-negative')

    raw = bytearray(52)
    struct.pack_into('<B', raw, 0, 0)  # hknpShapeType::CONVEX
    struct.pack_into('<B', raw, 1, dispatch_type)
    struct.pack_into('<H', raw, 2, flags)
    struct.pack_into('<I', raw, 4, num_shape_key_bits)
    struct.pack_into('<f', raw, 8, float(convex_radius))
    struct.pack_into('<Q', raw, 12, user_data)
    struct.pack_into('<I', raw, 20, props.property_array)
    struct.pack_into(
        '<6I', raw, 24,
        hrefs.vertices, hrefs.planes, hrefs.faces, hrefs.indices,
        hrefs.face_links, hrefs.vertex_edges,
    )
    struct.pack_into('<H', raw, 48, hk_half16_truncate(penetration))
    shape = serializer.allocate_object('hknpConvexShape', raw)
    return ConvexShapeRefs(shape, hrefs, props, penetration)


@dataclass(frozen=True)
class CompoundShapeRefs:
    shape: int
    properties: ShapePropertyRefs
    instances: int
    simd_nodes: int
    aabb: Aabb
    bounding_radius: float


def serialize_compound_shape(
    serializer,
    children: Sequence[CompoundChild],
    *,
    identity: str | None = None,
    mass_properties_raw: bytes | None = None,
    dispatch_type: int = 3,
    flags: int = 0x0004,
    num_shape_key_bits: int | None = None,
    convex_radius: float = 0.0,
    user_data: int = 0,
    shape_tag_codec_info: int = 0xFFFFFFFF,
    is_mutable: bool = False,
    estimated_num_shape_keys: int | None = None,
    precomputed_child_aabbs: Sequence[Aabb] | None = None,
    precomputed_total: Aabb | None = None,
    precomputed_radius: float | None = None,
) -> CompoundShapeRefs:
    """Serialize a compact static hknpCompoundShape with a live SIMD BVH.

    The compound is a PTR object.  Its inherited free-list child storage is
    VARN and physically 64 bytes per instance.  Empty velocity storage remains
    a zero hkRelArray field rather than allocating a fake empty ITEM.
    """
    if not children:
        raise ValueError('compound needs at least one child')
    if not math.isfinite(convex_radius) or convex_radius < 0.0:
        raise ValueError('convex_radius must be finite and non-negative')
    if num_shape_key_bits is None:
        # Native static compounds use the number of bits needed to encode the
        # child-key range including the terminal/sentinel value: 1 child -> 1,
        # 2/3 -> 2, 4..7 -> 3, etc.
        num_shape_key_bits = len(children).bit_length()
    if not (0 <= num_shape_key_bits <= 0xFFFFFFFF):
        raise ValueError('num_shape_key_bits out of range')
    if estimated_num_shape_keys is None:
        estimated_num_shape_keys = len(children)
    if not (-0x80000000 <= estimated_num_shape_keys <= 0x7FFFFFFF):
        raise ValueError('estimated_num_shape_keys out of int32 range')

    props = serialize_shape_properties(
        serializer,
        mass_properties_raw=mass_properties_raw,
        identity=identity,
    )
    # Large mesh compounds can be emitted from precomputed child AABBs without
    # retaining every source vertex in memory.  The ordinary compact-convex
    # path continues to derive the same values directly from child vertices.
    pre_aabbs = locals().get("precomputed_child_aabbs")
    pre_total = locals().get("precomputed_total")
    pre_radius = locals().get("precomputed_radius")
    if pre_aabbs is None:
        inst_item, freelist, tree_item, bvd, total, radius = serialize_compound_acceleration(serializer, children)
    else:
        if len(pre_aabbs) != len(children):
            raise ValueError("precomputed_child_aabbs count must match children")
        child_aabbs = tuple(tuple(map(float, a)) for a in pre_aabbs)
        total = tuple(map(float, pre_total)) if pre_total is not None else _union_many(child_aabbs)
        radius = float(pre_radius) if pre_radius is not None else 0.5 * math.sqrt(
            (total[3]-total[0])**2 + (total[4]-total[1])**2 + (total[5]-total[2])**2)
        inst_item, freelist = serialize_instance_freelist(serializer, children)
        tree_raw = build_compound_simd_tree(child_aabbs)
        tree_item = serializer.allocate_array("hkcdSimdTree::Node", len(tree_raw)//128, tree_raw, alignment=16)
        bvd_raw = bytearray(32)
        struct.pack_into("<I", bvd_raw, 20, tree_item)
        struct.pack_into("<B", bvd_raw, 24, 1)
        struct.pack_into("<B", bvd_raw, 28, 2)
        bvd = bytes(bvd_raw)
    raw = bytearray(128)
    struct.pack_into('<B', raw, 0, 11)  # hknpShapeType::COMPOUND
    struct.pack_into('<B', raw, 1, dispatch_type)
    struct.pack_into('<H', raw, 2, flags)
    struct.pack_into('<I', raw, 4, num_shape_key_bits)
    struct.pack_into('<f', raw, 8, float(convex_radius))
    struct.pack_into('<Q', raw, 12, user_data)
    struct.pack_into('<I', raw, 20, props.property_array)
    struct.pack_into('<I', raw, 24, shape_tag_codec_info & 0xFFFFFFFF)
    raw[28:40] = freelist
    # instanceVelocities @40 is an empty 4-byte hkRelArray: zero is canonical null.
    struct.pack_into('<8f', raw, 48, total[0], total[1], total[2], 0.0,
                     total[3], total[4], total[5], 0.0)
    struct.pack_into('<f', raw, 80, radius)
    struct.pack_into('<B', raw, 84, 1 if is_mutable else 0)
    struct.pack_into('<i', raw, 88, estimated_num_shape_keys)
    raw[92:124] = bvd
    shape = serializer.allocate_object('hknpCompoundShape', raw)
    return CompoundShapeRefs(shape, props, inst_item, tree_item, total, radius)
