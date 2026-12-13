"""Align Terrain3D's painted NAV footprint to its published physical top surface.

The native 1 m NAV mesh carries the mask; the LOD render solid is also the MAD
source. Their heightfields can differ. This source adapter preserves the painted
XZ footprint, using the existing convex triangulation and downstream NAV writer.
"""
from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
import math
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from fresh_navmesh_obstacle_source import _area_xz, _conform_loop, _triangulate


def _cross(a, b, p):
    return (b[0] - a[0]) * (p[2] - a[2]) - (b[2] - a[2]) * (p[0] - a[0])


def _grid_coverage(vertices, faces):
    """Identify nonoverlapping lattice triangles and fully covered cells.

    This is an optimization gate, not a requirement on authored geometry.
    It rejects overlapping/duplicate halves rather than counting them as coverage.
    """
    cells = {}
    face_cells = []
    step = None
    for face in faces:
        tri = [vertices[i] for i in face]
        x0, x1 = min(p[0] for p in tri), max(p[0] for p in tri)
        z0, z1 = min(p[2] for p in tri), max(p[2] for p in tri)
        size = (x1 - x0, z1 - z0)
        if min(size) <= 0 or (step is not None and size != step):
            return None
        step = size
        corners = set()
        for x, _, z in tri:
            if x not in (x0, x1) or z not in (z0, z1):
                return None
            corners.add(int(x == x1) + 2 * int(z == z1))
        if len(corners) != 3:
            return None
        missing = (set(range(4)) - corners).pop()
        key = (x0, z0)
        face_cells.append(key)
        previous = cells.get(key)
        if previous is not None:
            if previous == -1 or previous ^ missing != 3:
                raise ValueError("Terrain3D footprint has overlapping grid triangles")
            cells[key] = -1
        else:
            cells[key] = missing
    if not cells:
        return None
    origin = (min(p[0] for p in cells), min(p[1] for p in cells))
    dx, dz = step
    if any(not ((x - origin[0]) / dx).is_integer() or
           not ((z - origin[1]) / dz).is_integer() for x, z in cells):
        return None
    return step, cells, face_cells, origin


def _complete_grid_bounds(grid):
    if grid is None:
        return None
    step, cells, _, origin = grid
    if any(value != -1 for value in cells.values()):
        return None
    x0, z0 = origin
    dx, dz = step
    x_count = 1 + round((max(p[0] for p in cells) - x0) / dx)
    z_count = 1 + round((max(p[1] for p in cells) - z0) / dz)
    if len(cells) != x_count * z_count:
        return None
    return (x0, z0, x0 + x_count * dx, z0 + z_count * dz)


def _fully_painted_physical_cells(nav_grid, physical_grid):
    if nav_grid is None or physical_grid is None:
        return set()
    (dx, dz), painted, _, (nx, nz) = nav_grid
    (rx, rz), physical, _, (ox, oz) = physical_grid
    ratios = (rx / dx, rz / dz)
    if not all(r >= 1 and r.is_integer() for r in ratios):
        return set()
    if not ((ox - nx) / dx).is_integer() or not ((oz - nz) / dz).is_integer():
        return set()
    width, height = map(int, ratios)
    return {(x, z) for (x, z), mask in physical.items() if mask == -1
            and all(painted.get((x + i*dx, z + j*dz)) == -1
                    for i in range(width) for j in range(height))}


def _spatial_index(top):
    # The published LOD mesh is typically a regular lattice. A bucket
    # index also handles holes and differing triangle sizes.
    sizes = [max(max(p[0] for p in t) - min(p[0] for p in t),
                 max(p[2] for p in t) - min(p[2] for p in t)) for t in top]
    size = sorted(sizes)[len(sizes) // 2]
    if not math.isfinite(size) or size <= 0:
        raise ValueError("Terrain3D physical surface has invalid projected extent")
    buckets = defaultdict(list)

    def keys(loop):
        x0, x1 = min(p[0] for p in loop), max(p[0] for p in loop)
        z0, z1 = min(p[2] for p in loop), max(p[2] for p in loop)
        for x in range(math.floor(x0 / size), math.floor(x1 / size) + 1):
            for z in range(math.floor(z0 / size), math.floor(z1 / size) + 1):
                yield x, z

    for i, tri in enumerate(top):
        for key in keys(tri):
            buckets[key].append(i)

    def candidates(loop):
        return sorted({i for key in keys(loop) for i in buckets.get(key, ())})

    return candidates


def _height(tri, p):
    a, b, c = tri
    den = _cross(a, b, c)
    u = _cross(a, p, c) / den
    v = _cross(a, b, p) / den
    return a[1] + u * (b[1] - a[1]) + v * (c[1] - a[1])


def _clip_footprint(loop, surface):
    # Both loops are clockwise in XZ (upward Y). Exact rational
    # intersections give the same shared vertex from either owner.
    for a, b in zip(surface, surface[1:] + surface[:1]):
        if not loop:
            break
        output = []
        prev = loop[-1]
        pv = _cross(a, b, prev)
        for point in loop:
            cv = _cross(a, b, point)
            if (pv < 0 < cv) or (cv < 0 < pv):
                t = pv / (pv - cv)
                output.append(tuple(x + (y - x) * t for x, y in zip(prev, point)))
            if cv <= 0:
                output.append(point)
            prev, pv = point, cv
        loop = output
    return loop


def align_terrain3d_navigation(nav_vertices, nav_faces, render_vertices, render_faces):
    """Return exact painted coverage on the upward faces of the render solid.

    For a fully painted rectangle, the physical top triangles themselves
    suffice: all 1 m mask cells have been proved covered. Partial paint uses
    the exact intersection of each source mask triangle and each physical
    triangle. No bottom, wall, or unpainted area is introduced.
    """
    top_faces = [face for face in render_faces if _cross(*(render_vertices[i] for i in face)) < 0]
    if not top_faces:
        raise ValueError("Terrain3D render solid contains no upward physical surface")
    top = [tuple(tuple(render_vertices[i]) for i in face) for face in top_faces]
    candidates = _spatial_index(top)
    nav_grid = _grid_coverage(nav_vertices, nav_faces)
    physical_grid = _grid_coverage(render_vertices, top_faces)
    nav_bounds = _complete_grid_bounds(nav_grid)
    physical_bounds = _complete_grid_bounds(physical_grid)

    # Check every referenced painted vertex against the physical surface,
    # even on the fast path. Coincident native OBJ vertices are common.
    seen = set()
    max_delta = 0.0
    for face in nav_faces:
        for i in face:
            point = tuple(nav_vertices[i])
            if point in seen:
                continue
            seen.add(point)
            heights = []
            for ti in candidates((point,)):
                surface = top[ti]
                if all(_cross(a, b, point) <= 1e-8 for a, b in
                       zip(surface, surface[1:] + surface[:1])):
                    heights.append(_height(surface, point))
            if not heights:
                raise ValueError("Painted Terrain3D NAV lies outside published physical surface")
            if max(heights) - min(heights) > 1e-5:
                raise ValueError("Terrain3D physical surface has inconsistent overlapping heights")
            max_delta = max(max_delta, abs(point[1] - heights[0]))

    complete = nav_bounds is not None and nav_bounds == physical_bounds
    if complete:
        used = sorted({i for face in top_faces for i in face})
        remap = {i: j for j, i in enumerate(used)}
        vertices = [list(render_vertices[i]) for i in used]
        faces = [[remap[i] for i in face] for face in top_faces]
    else:
        exact_top = [tuple(tuple(Fraction(v) for v in p) for p in tri) for tri in top]
        vertices, faces, index = [], [], {}
        full_cells = _fully_painted_physical_cells(nav_grid, physical_grid)
        full_faces = set()
        if full_cells:
            full_faces = {i for i, cell in enumerate(physical_grid[2]) if cell in full_cells}
            (rx, rz), _, _, (ox, oz) = physical_grid
            (dx, dz), _, nav_cells, _ = nav_grid

        def emit(loop):
            for tri in _triangulate(loop):
                row = []
                for point in tri:
                    if point not in index:
                        index[point] = len(vertices)
                        vertices.append([float(v) for v in point])
                    row.append(index[point])
                faces.append(row)

        for fi, face in enumerate(nav_faces):
            if full_cells:
                x, z = nav_cells[fi]
                cell = (ox + math.floor((x - ox) / rx) * rx,
                        oz + math.floor((z - oz) / rz) * rz)
                if (cell in full_cells and x >= cell[0] and z >= cell[1]
                        and x+dx <= cell[0]+rx and z+dz <= cell[1]+rz):
                    continue
            source = [tuple(nav_vertices[i]) for i in face]
            loop = [tuple(Fraction(v) for v in point) for point in source]
            area = _area_xz(loop)
            covered = Fraction(0)
            for ti in candidates(source):
                surface = exact_top[ti]
                part = _clip_footprint(loop, surface)
                part_area = _area_xz(part)
                if not part_area:
                    continue
                if ti in full_faces:
                    raise ValueError("Partial painted cell overlaps a fully covered physical cell")
                covered += part_area
                emit([(p[0], _height(surface, p), p[2]) for p in part])
            if covered != area:
                raise ValueError("Terrain3D painted NAV footprint is not exactly covered by physical terrain")

        # Complete physical cells can omit interior mask vertices, but the
        # shared edge with a partly painted cell must retain its subdivisions.
        split_points = defaultdict(set)
        for point in index:
            for ti in candidates((point,)):
                if ti in full_faces:
                    split_points[ti].add(point)
        for ti in sorted(full_faces):
            emit(_conform_loop(list(exact_top[ti]), split_points[ti]))

    return vertices, faces, {
        "policy": "PHYSICAL_TERRAIN_PAINTED_FOOTPRINT_V1",
        "source_triangles": len(nav_faces),
        "physical_top_triangles": len(top_faces),
        "output_triangles": len(faces),
        "verified_source_vertices": len(seen),
        "maximum_source_height_delta": max_delta,
        "complete_rectangle": complete,
        "compacted_physical_cells": len(physical_grid[1]) if complete else len(full_cells),
    }
