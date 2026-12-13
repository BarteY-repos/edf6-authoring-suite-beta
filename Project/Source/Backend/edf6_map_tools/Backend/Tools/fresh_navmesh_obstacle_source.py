"""Conforming local AABB subtraction on authored NAV source triangles.

The existing Fresh NAV builder still owns welding, polygonization and native
output. Exact rational arithmetic is confined to the intersected source faces
and their neighbors, so independently calculated shared-edge cuts agree before
conversion back to the ordinary floating-point triangle request.
"""
from __future__ import annotations

from bisect import bisect_right
from fractions import Fraction
import math
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from fresh_navmesh_ir import BakeOptions, _weld_vertices

POLICY = "CONFORMING_COLLISION_AABB"


def _exact(point):
    return tuple(Fraction(v) for v in point)


def _area_xz(loop):
    if len(loop) < 3:
        return 0
    origin = loop[0]
    return abs(sum((a[0]-origin[0])*(b[2]-origin[2]) - (a[2]-origin[2])*(b[0]-origin[0])
                   for a, b in zip(loop[1:-1], loop[2:]))) / 2


def _split_plane(loop, axis, bound, greater):
    values = [(p[axis] - bound) * (1 if greater else -1) for p in loop]
    if all(v >= 0 for v in values):
        return loop, []
    if all(v <= 0 for v in values):
        return [], loop
    inside, outside = [], []
    previous, pv = loop[-1], values[-1]
    for current, cv in zip(loop, values):
        if pv * cv < 0:
            t = pv / (pv - cv)
            point = tuple(a + (b-a)*t for a, b in zip(previous, current))
            inside.append(point)
            outside.append(point)
        if cv >= 0:
            inside.append(current)
        if cv <= 0:
            outside.append(current)
        previous, pv = current, cv
    return inside, outside


def _subtract_box(loop, minimum, maximum):
    """Disjoint convex remainder. A plane-coincident polygon is inside the box."""
    inside = loop
    remainder = []
    for axis in (0, 2, 1):
        for bound, greater in ((minimum[axis], True), (maximum[axis], False)):
            inside, outside = _split_plane(inside, axis, bound, greater)
            if _area_xz(outside) > 0:
                remainder.append(outside)
            if _area_xz(inside) == 0:
                return [loop], 0
    return remainder, _area_xz(inside)


def _edge_key(a, b):
    return tuple(sorted((a, b)))


def _interior_parameter(a, b, point):
    """Exact directed segment membership; endpoints already belong to the loop."""
    axis = max(range(3), key=lambda k: abs(b[k]-a[k]))
    delta = b[axis]-a[axis]
    if not delta:
        return None
    t = (point[axis]-a[axis])/delta
    if 0 < t < 1 and all(point[k] == a[k]+t*(b[k]-a[k]) for k in range(3)):
        return t
    return None


def _edges(loop):
    return zip(loop, loop[1:] + loop[:1])


def _conform_loop(loop, points):
    result = []
    for a, b in _edges(loop):
        result.append(a)
        splits = []
        for point in points:
            t = _interior_parameter(a, b, point)
            if t is not None:
                splits.append((t, point))
        result.extend(p for _, p in sorted(splits))
    return result


def _triangulate(loop):
    if len(loop) == 3:
        return [loop]
    # Prefer a minimal fan when its boundary has a suitable corner. A fan
    # must keep every conformed edge, even if some vertices are collinear.
    for i in range(len(loop)):
        ordered = loop[i:] + loop[:i]
        fan = [[ordered[0], a, b] for a, b in zip(ordered[1:-1], ordered[2:])]
        if all(_area_xz(tri) > 0 for tri in fan):
            return fan
    # A convex polygon's interior centroid provides a non-degenerate fan even
    # when its boundary contains collinear shared-edge subdivision vertices.
    center = tuple(sum(p[k] for p in loop)/len(loop) for k in range(3))
    return [[center, a, b] for a, b in _edges(loop)]


def subtract_static_obstacles(vertices, faces, groups, bounds, report):
    report.update(policy=POLICY, input_triangles=len(faces), obstacles=[],
                  removed_triangles=0, replaced_triangles=0, generated_triangles=0,
                  output_triangles=len(faces), removed_area_xz=0.0)
    if not bounds:
        return vertices, faces, groups
    # Use the same canonical source positions as the downstream IR, including
    # coincident vertices with different OBJ indices. No separate weld policy.
    options = BakeOptions()
    canonical, remap = _weld_vertices(vertices, options.weld_tolerance)
    triangles = [[canonical[remap[i]] for i in face] for face in faces]
    ranges = [([min(v[k] for v in tri) for k in range(3)], [max(v[k] for v in tri) for k in range(3)]) for tri in triangles]
    order = sorted(range(len(faces)), key=lambda index: ranges[index][0][0])
    min_x = [ranges[index][0][0] for index in order]
    changed = {}
    removed_areas = []
    for instance_id, minimum, maximum in bounds:
        hits = 0
        box_min, box_max = _exact(minimum), _exact(maximum)
        for offset in range(bisect_right(min_x, maximum[0])):
            index = order[offset]
            lo, hi = ranges[index]
            if any(hi[k] < minimum[k] or lo[k] > maximum[k] for k in range(3)):
                continue
            pieces = changed.get(index)
            if pieces is None:
                pieces = [[_exact(p) for p in triangles[index]]]
            result = []
            area = Fraction(0)
            for piece in pieces:
                outside, cut = _subtract_box(piece, box_min, box_max)
                result.extend(outside)
                area += cut
            if area:
                changed[index] = result
                removed_areas.append(float(area))
                hits += 1
        report['obstacles'].append({'instance_id': instance_id, 'minimum': minimum, 'maximum': maximum,
                                    'intersecting_triangles': hits})
    if not changed:
        return vertices, faces, groups
    # Collect every cut point on each original edge. Adjacent source faces
    # receive the same subdivision, including untouched/sloped neighbors.
    edge_points = {}
    for index, pieces in changed.items():
        triangle = [_exact(p) for p in triangles[index]]
        points = {p for piece in pieces for p in piece}
        for a, b in _edges(triangle):
            splits = {p for p in points if _interior_parameter(a, b, p) is not None}
            if splits:
                edge_points.setdefault(_edge_key(a, b), set()).update(splits)
    output_vertices, output_faces, output_groups = [], [], []
    indices = {}
    replaced = generated = 0
    for index, triangle in enumerate(triangles):
        # Fraction and float keys share equality/hashing for original points.
        shared = set().union(*(edge_points.get(_edge_key(a, b), ()) for a, b in _edges(triangle)))
        if index in changed or shared:
            pieces = changed.get(index, [[_exact(p) for p in triangle]])
            points = shared | {p for piece in pieces for p in piece}
            refined = [tri for piece in pieces for tri in _triangulate(_conform_loop(piece, points))]
            replaced += 1
            generated += len(refined)
        else:
            refined = [triangle]
        for tri in refined:
            row = []
            for point in tri:
                if point not in indices:
                    indices[point] = len(output_vertices)
                    output_vertices.append([float(v) for v in point])
                row.append(indices[point])
            output_faces.append(row)
            output_groups.append(groups[index])
    if not output_faces:
        raise ValueError('Static obstacles cover every Fresh NavMesh source face')
    # An unrepresentable narrow remnant must fail before packaging, rather
    # than silently opening a crack or removing extra walkable geometry.
    welded, mapping = _weld_vertices(output_vertices, options.weld_tolerance)
    for face in output_faces:
        ids = [mapping[i] for i in face]
        a, b, c = (welded[i] for i in ids)
        u, v = [b[k]-a[k] for k in range(3)], [c[k]-a[k] for k in range(3)]
        area = math.hypot(u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])/2
        if len(set(ids)) != 3 or area < options.min_triangle_area:
            raise ValueError('Static obstacle refinement creates a triangle below Fresh NavMesh precision')
    report.update(removed_triangles=sum(not pieces for pieces in changed.values()),
                  replaced_triangles=replaced, generated_triangles=generated,
                  output_triangles=len(output_faces), removed_area_xz=math.fsum(removed_areas))
    return output_vertices, output_faces, output_groups
