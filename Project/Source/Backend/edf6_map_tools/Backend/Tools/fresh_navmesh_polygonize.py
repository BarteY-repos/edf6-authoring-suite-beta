#!/usr/bin/env python3
"""Deterministic conservative polygonization for authored EDF6 navmesh geometry.

This is a clean-room, exact-geometry stage. It removes only redundant internal
edges between adjacent coplanar faces when their union is a simple convex
polygon. It never moves vertices and never contracts/expands the outer boundary.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Hashable, Sequence
import heapq

EPS = 1.0e-12


class PolygonizeError(ValueError):
    pass


def _sub(a, b):
    return (a[0]-b[0], a[1]-b[1], a[2]-b[2])


def _dot(a, b):
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _len(v):
    return math.sqrt(_dot(v, v))


def _normal(vertices, loop):
    # Newell normal handles polygons and preserves loop orientation.
    nx = ny = nz = 0.0
    for i, vi in enumerate(loop):
        vj = loop[(i + 1) % len(loop)]
        a, b = vertices[vi], vertices[vj]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    n = (nx, ny, nz)
    l = _len(n)
    if l <= EPS:
        raise PolygonizeError("degenerate face normal")
    return (nx/l, ny/l, nz/l)


def _rotate_min(loop):
    k = min(range(len(loop)), key=lambda i: loop[i])
    return tuple(loop[k:] + loop[:k])


def _directed_edges(loop):
    return [(loop[i], loop[(i+1) % len(loop)]) for i in range(len(loop))]


def _remove_collinear(vertices, loop, normal, tol, protected_vertices=frozenset()):
    loop = list(loop)
    changed = True
    while changed and len(loop) > 3:
        changed = False
        for i in range(len(loop)):
            if loop[i] in protected_vertices:
                continue
            a = vertices[loop[i-1]]
            b = vertices[loop[i]]
            c = vertices[loop[(i+1) % len(loop)]]
            ab, bc = _sub(b, a), _sub(c, b)
            cr = _cross(ab, bc)
            # Remove only a straight-through point, never a 180-degree reversal.
            if _len(cr) <= tol and _dot(ab, bc) >= 0.0:
                del loop[i]
                changed = True
                break
    return loop


def _planar_convex(vertices, loop, normal, planarity_tol, convexity_tol):
    if len(loop) < 3 or len(set(loop)) != len(loop):
        return False
    p0 = vertices[loop[0]]
    for vi in loop[1:]:
        if abs(_dot(_sub(vertices[vi], p0), normal)) > planarity_tol:
            return False
    have_positive = False
    for i in range(len(loop)):
        a = vertices[loop[i-1]]
        b = vertices[loop[i]]
        c = vertices[loop[(i+1) % len(loop)]]
        turn = _dot(_cross(_sub(b, a), _sub(c, b)), normal)
        if turn < -convexity_tol:
            return False
        if turn > convexity_tol:
            have_positive = True
    return have_positive


def _merge_loops(vertices, a, b, planarity_tol, convexity_tol, collinear_tol, protected_vertices=frozenset(), max_output_arity=None):
    ea = _directed_edges(a)
    eb = _directed_edges(b)
    set_b = set(eb)
    shared_a = {e for e in ea if (e[1], e[0]) in set_b}
    if not shared_a:
        return None
    shared_b = {(e[1], e[0]) for e in shared_a}
    # Larger exact polygons can share a chain of multiple split edges.
    # Remove the whole reversed chain; the remaining directed edges must still
    # form exactly one simple perimeter cycle or the merge is rejected.
    raw_output_arity = len(ea) + len(eb) - 2 * len(shared_a)
    if max_output_arity is not None and raw_output_arity > max_output_arity:
        return None
    remaining = [e for e in ea if e not in shared_a] + [e for e in eb if e not in shared_b]
    outmap = {}
    indeg = {}
    for s, t in remaining:
        if s in outmap:
            return None
        outmap[s] = t
        indeg[t] = indeg.get(t, 0) + 1
    if any(v != 1 for v in indeg.values()) or set(outmap) != set(indeg):
        return None
    start = min(outmap)
    loop = [start]
    cur = start
    for _ in range(len(remaining)-1):
        cur = outmap.get(cur)
        if cur is None or cur == start or cur in loop:
            return None
        loop.append(cur)
    if outmap.get(cur) != start or len(loop) != len(remaining):
        return None
    na = _normal(vertices, list(a))
    nb = _normal(vertices, list(b))
    if _dot(na, nb) <= 0.0:
        return None
    normal = na
    # Faces must lie on the same plane, not merely have similar normals.
    p0 = vertices[a[0]]
    for vi in b:
        if abs(_dot(_sub(vertices[vi], p0), normal)) > planarity_tol:
            return None
    loop = _remove_collinear(vertices, loop, normal, collinear_tol, protected_vertices)
    if not _planar_convex(vertices, loop, normal, planarity_tol, convexity_tol):
        return None
    return _rotate_min(loop)


@dataclass(frozen=True)
class PolygonizeResult:
    faces: tuple[tuple[int, ...], ...]
    source_faces: tuple[tuple[int, ...], ...]
    source_groups: tuple[tuple[int, ...], ...]
    merges: int
    removed_collinear_vertices: int


def _polygon_area(vertices, loop):
    # Area of a planar 3D polygon from the Newell area vector.
    nx = ny = nz = 0.0
    for i, vi in enumerate(loop):
        vj = loop[(i + 1) % len(loop)]
        a, b = vertices[vi], vertices[vj]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def _boundary_edges(faces):
    directed = {}
    for fi, loop in enumerate(faces):
        for e in _directed_edges(loop):
            if e in directed:
                raise PolygonizeError(f"duplicate directed edge {e}; non-manifold/inconsistent winding")
            directed[e] = fi
    return [(a, b) for (a, b) in directed if (b, a) not in directed]


def _face_components(faces):
    owner = {}
    adj = [set() for _ in faces]
    for fi, loop in enumerate(faces):
        for e in _directed_edges(loop):
            rev = (e[1], e[0])
            other = owner.get(rev)
            if other is not None:
                adj[fi].add(other)
                adj[other].add(fi)
            owner[e] = fi
    out = []
    seen = set()
    for root in range(len(faces)):
        if root in seen:
            continue
        stack = [root]
        seen.add(root)
        comp = []
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nxt in sorted(adj[cur], reverse=True):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        out.append(tuple(sorted(comp)))
    return tuple(out)


def _point_on_segment(vertices, pidx, aidx, bidx, tol):
    p, a, b = vertices[pidx], vertices[aidx], vertices[bidx]
    ab = _sub(b, a)
    ap = _sub(p, a)
    lab2 = _dot(ab, ab)
    if lab2 <= EPS:
        return False
    if _len(_cross(ab, ap)) > tol * max(1.0, math.sqrt(lab2)):
        return False
    t = _dot(ap, ab) / lab2
    return -tol <= t <= 1.0 + tol


def _atomic_segment_signature(vertices, segments, all_segment_vertices, tol):
    # Normalize a boundary/interface with possible collinear vertex removal:
    # split every segment at every known boundary/interface vertex lying on it.
    atoms = set()
    for a, b in segments:
        va, vb = vertices[a], vertices[b]
        ab = _sub(vb, va)
        lab2 = _dot(ab, ab)
        if lab2 <= EPS:
            raise PolygonizeError("zero-length boundary/interface segment")
        pts = []
        for p in all_segment_vertices:
            if _point_on_segment(vertices, p, a, b, tol):
                t = _dot(_sub(vertices[p], va), ab) / lab2
                pts.append((max(0.0, min(1.0, t)), p))
        pts.sort(key=lambda x: (x[0], x[1]))
        ordered = []
        for _t, p in pts:
            if not ordered or p != ordered[-1]:
                ordered.append(p)
        if not ordered or ordered[0] != a or ordered[-1] != b:
            # Numerical ordering may choose an endpoint duplicate by coordinate;
            # force the actual edge endpoints to keep the signature conservative.
            ordered = [a] + [p for p in ordered if p not in (a, b)] + [b]
        for x, y in zip(ordered, ordered[1:]):
            if x != y:
                atoms.add((min(x, y), max(x, y)))
    return frozenset(atoms)


def _semantic_interface_segments(faces, merge_groups):
    if merge_groups is None:
        return []
    owner = {}
    out = []
    for fi, loop in enumerate(faces):
        for e in _directed_edges(loop):
            rev = (e[1], e[0])
            other = owner.get(rev)
            if other is not None and merge_groups[other] != merge_groups[fi]:
                out.append(e)
            owner[e] = fi
    return out


def validate_polygonization(
    vertices: Sequence[Sequence[float]],
    source_faces: Sequence[Sequence[int]],
    result: PolygonizeResult,
    *,
    merge_groups: Sequence[Hashable] | None = None,
    geometry_tolerance: float = 1.0e-6,
    area_relative_tolerance: float = 1.0e-9,
) -> dict:
    """Fail-closed conservation gate for ``polygonize_exact`` output.

    The validator intentionally checks gameplay-relevant invariants rather than
    historical native tessellation identity: exact source-face coverage,
    surface area, outer boundary geometry, connected-component ownership and
    explicit semantic interfaces.
    """
    verts = tuple(tuple(float(x) for x in v) for v in vertices)
    src = tuple(tuple(int(x) for x in f) for f in source_faces)
    out = tuple(tuple(int(x) for x in f) for f in result.faces)
    errors = []

    # Every source face must contribute to exactly one final polygon.
    flattened = [fi for grp in result.source_groups for fi in grp]
    if sorted(flattened) != list(range(len(src))) or len(flattened) != len(set(flattened)):
        errors.append("source face coverage is not a bijection")

    # Explicit semantic groups may never be crossed by a merge.
    if merge_groups is not None:
        if len(merge_groups) != len(src):
            errors.append("merge_groups length mismatch")
        else:
            for oi, grp in enumerate(result.source_groups):
                gs = {merge_groups[fi] for fi in grp}
                if len(gs) != 1:
                    errors.append(f"output face {oi} crosses semantic merge groups")

    source_area = sum(_polygon_area(verts, f) for f in src)
    output_area = sum(_polygon_area(verts, f) for f in out)
    area_tol = max(geometry_tolerance * geometry_tolerance, abs(source_area) * area_relative_tolerance)
    if abs(source_area - output_area) > area_tol:
        errors.append(f"surface area changed: source={source_area} output={output_area} tol={area_tol}")

    src_boundary = _boundary_edges(src)
    out_boundary = _boundary_edges(out)
    boundary_vertices = sorted({v for e in src_boundary + out_boundary for v in e})
    src_sig = _atomic_segment_signature(verts, src_boundary, boundary_vertices, geometry_tolerance)
    out_sig = _atomic_segment_signature(verts, out_boundary, boundary_vertices, geometry_tolerance)
    if src_sig != out_sig:
        errors.append("outer boundary geometry changed")

    src_components = _face_components(src)
    out_components = _face_components(out)
    src_comp_of = {}
    for ci, comp in enumerate(src_components):
        for fi in comp:
            src_comp_of[fi] = ci
    out_to_src_components = []
    for grp in result.source_groups:
        out_to_src_components.append({src_comp_of[fi] for fi in grp})
    if any(len(x) != 1 for x in out_to_src_components):
        errors.append("an output polygon spans disconnected source components")
    mapped_components = []
    for out_comp in out_components:
        mapped_components.append({next(iter(out_to_src_components[oi])) for oi in out_comp if out_to_src_components[oi]})
    if any(len(x) != 1 for x in mapped_components) or len(src_components) != len(out_components):
        errors.append("connected-component topology changed")

    semantic_source_sig = frozenset()
    semantic_output_sig = frozenset()
    if merge_groups is not None and len(merge_groups) == len(src):
        src_sem = _semantic_interface_segments(src, merge_groups)
        # Each output polygon inherits the group of its first contributing face.
        out_groups = [merge_groups[g[0]] for g in result.source_groups]
        out_sem = _semantic_interface_segments(out, out_groups)
        sem_vertices = sorted({v for e in src_sem + out_sem for v in e})
        if src_sem or out_sem:
            semantic_source_sig = _atomic_segment_signature(verts, src_sem, sem_vertices, geometry_tolerance)
            semantic_output_sig = _atomic_segment_signature(verts, out_sem, sem_vertices, geometry_tolerance)
            if semantic_source_sig != semantic_output_sig:
                errors.append("semantic interface geometry changed")

    return {
        "pass": not errors,
        "errors": errors,
        "source_faces": len(src),
        "output_faces": len(out),
        "source_area": source_area,
        "output_area": output_area,
        "area_delta": output_area - source_area,
        "source_components": len(src_components),
        "output_components": len(out_components),
        "source_boundary_atomic_segments": len(src_sig),
        "output_boundary_atomic_segments": len(out_sig),
        "semantic_interface_atomic_segments": len(semantic_source_sig),
        "merges": result.merges,
        "removed_collinear_vertices": result.removed_collinear_vertices,
        "max_output_arity": max((len(f) for f in out), default=0),
    }



# ---------------------------------------------------------------------------
# Production V20 region-based exact polygonization
# ---------------------------------------------------------------------------
# Maximal connected coplanar semantic region -> one polygon only when the
# entire region has a single simple convex perimeter. Otherwise the source
# faces are retained unchanged. This trades some compression for predictable
# performance and topology safety.
def _partition_convex_region(verts, src, region, adjacency, directed_owner, normals,
                             planarity_tol, convexity_tol, collinear_tol, max_arity, preserve_boundary_vertices):
    """Grow exact convex patches while retaining every potential interface edge."""
    remaining = set(region)
    patches = []
    # Arity also drives the quadratic clearance-pair work. Keep local patches
    # compact, while honoring a stricter caller-supplied product bound.
    patch_arity = min(16, max_arity) if max_arity is not None else 16
    for seed in region:
        if seed not in remaining:
            continue
        remaining.remove(seed)
        owned = [seed]
        loop = src[seed]
        frontier = adjacency[seed] & remaining
        while frontier:
            for nxt in sorted(frontier):
                # During growth every original segment is potentially shared
                # with a later patch. Never simplify these endpoints early.
                candidate = _merge_loops(
                    verts, loop, src[nxt], planarity_tol, convexity_tol, collinear_tol,
                    protected_vertices=frozenset((*loop, *src[nxt])), max_output_arity=patch_arity,
                )
                if candidate is None:
                    continue
                loop = candidate
                owned.append(nxt)
                remaining.remove(nxt)
                frontier.discard(nxt)
                frontier.update(adjacency[nxt] & remaining)
                break
            else:
                break
        owned_set = set(owned)
        protected = set()
        for a, b in _directed_edges(loop):
            other = directed_owner.get((b, a))
            if (other is not None and other not in owned_set) or (other is None and preserve_boundary_vertices):
                protected.update((a, b))
        simplified = _remove_collinear(verts, loop, normals[seed], collinear_tol, frozenset(protected))
        patches.append((_rotate_min(simplified), tuple(sorted(owned)), len(loop)-len(simplified)))
    return patches


def polygonize_exact(
    vertices: Sequence[Sequence[float]],
    faces: Sequence[Sequence[int]],
    *,
    merge_groups: Sequence[Hashable] | None = None,
    planarity_tolerance: float = 1.0e-6,
    convexity_tolerance: float = 1.0e-10,
    collinear_tolerance: float = 1.0e-10,
    max_output_arity: int | None = 128,
    local_convex_fallback: bool = False,
    preserve_boundary_vertices: bool = False,
) -> PolygonizeResult:
    """Deterministic region-based exact polygonization used by V20.

    Only an entire maximal connected coplanar semantic region is collapsed, and
    only if its exact union is a single simple convex polygon.  Concave regions,
    holes, ambiguous/non-manifold topology and regions exceeding the product
    arity guard are preserved as source faces by default. The optional local
    convex fallback partitions these regions into exact convex patches. No vertex is moved.

    ``max_output_arity`` is a product/performance guard, not a claimed native
    Havok face cap.
    """
    verts = tuple(tuple(float(x) for x in v) for v in vertices)
    src = tuple(tuple(int(x) for x in f) for f in faces)
    if not verts or not src:
        raise PolygonizeError("vertices and faces are required")
    if merge_groups is not None and len(merge_groups) != len(src):
        raise PolygonizeError("merge_groups length must match faces")
    if max_output_arity is not None and max_output_arity < 3:
        raise PolygonizeError("max_output_arity must be >=3 or None")

    groups = tuple(merge_groups) if merge_groups is not None else (None,) * len(src)
    normals = []
    directed_owner = {}
    adjacency = [set() for _ in src]
    for fi, loop in enumerate(src):
        if len(loop) < 3 or len(set(loop)) != len(loop):
            raise PolygonizeError(f"bad face {fi}")
        if any(v < 0 or v >= len(verts) for v in loop):
            raise PolygonizeError(f"face {fi} has invalid vertex")
        normals.append(_normal(verts, list(loop)))
        for e in _directed_edges(loop):
            if e in directed_owner:
                raise PolygonizeError(f"duplicate directed edge {e}; inconsistent winding/non-manifold input")
            rev = (e[1], e[0])
            other = directed_owner.get(rev)
            if other is not None:
                adjacency[fi].add(other)
                adjacency[other].add(fi)
            directed_owner[e] = fi

    def coplanar_with_seed(seed, fi):
        n = normals[seed]
        if _dot(n, normals[fi]) <= 0.0:
            return False
        p0 = verts[src[seed][0]]
        return all(abs(_dot(_sub(verts[vi], p0), n)) <= planarity_tolerance for vi in src[fi])

    visited = set()
    output = []
    merges = 0
    removed_collinear = 0

    for seed in range(len(src)):
        if seed in visited:
            continue
        group = groups[seed]
        region = []
        stack = [seed]
        visited.add(seed)
        while stack:
            cur = stack.pop()
            region.append(cur)
            for nxt in sorted(adjacency[cur], reverse=True):
                if nxt in visited or groups[nxt] != group:
                    continue
                if coplanar_with_seed(seed, nxt):
                    visited.add(nxt)
                    stack.append(nxt)
        region.sort()

        if len(region) == 1:
            output.append((_rotate_min(list(src[seed])), (seed,), group))
            continue

        region_set = set(region)
        boundary = []
        protected = set()
        for fi in region:
            for e in _directed_edges(src[fi]):
                other = directed_owner.get((e[1], e[0]))
                if other in region_set:
                    continue
                boundary.append(e)
                if other is not None or preserve_boundary_vertices:  # interface or protected tile perimeter
                    protected.update(e)

        # One simple directed boundary cycle only. Holes / branching / duplicate
        # outgoing boundary vertices intentionally fail back to source faces.
        outmap = {}
        indeg = {}
        valid_cycle = True
        for a, b in boundary:
            if a in outmap and outmap[a] != b:
                valid_cycle = False
                break
            outmap[a] = b
            indeg[b] = indeg.get(b, 0) + 1
        if valid_cycle and (set(outmap) != set(indeg) or any(v != 1 for v in indeg.values())):
            valid_cycle = False

        loop = None
        if valid_cycle and outmap:
            start = min(outmap)
            candidate = [start]
            cur = start
            for _ in range(len(boundary) - 1):
                cur = outmap.get(cur)
                if cur is None or cur == start or cur in candidate:
                    valid_cycle = False
                    break
                candidate.append(cur)
            if valid_cycle and outmap.get(cur) == start and len(candidate) == len(boundary):
                n = normals[seed]
                candidate = _remove_collinear(verts, candidate, n, collinear_tolerance, frozenset(protected))
                if (max_output_arity is None or len(candidate) <= max_output_arity) and _planar_convex(
                    verts, candidate, n, planarity_tolerance, convexity_tolerance
                ):
                    loop = _rotate_min(candidate)

        if loop is None:
            if local_convex_fallback:
                patches = _partition_convex_region(
                    verts, src, region, adjacency, directed_owner, normals,
                    planarity_tolerance, convexity_tolerance, collinear_tolerance, max_output_arity, preserve_boundary_vertices,
                )
                for patch, owned, removed in patches:
                    output.append((patch, owned, group))
                    merges += len(owned) - 1
                    removed_collinear += removed
            else:
                for fi in region:
                    output.append((_rotate_min(list(src[fi])), (fi,), groups[fi]))
        else:
            output.append((loop, tuple(region), group))
            merges += len(region) - 1
            removed_collinear += max(0, len(boundary) - len(loop))

    output.sort(key=lambda x: x[1])
    return PolygonizeResult(
        faces=tuple(x[0] for x in output),
        source_faces=src,
        source_groups=tuple(x[1] for x in output),
        merges=merges,
        removed_collinear_vertices=removed_collinear,
    )
def polygonize_exact_checked(
    vertices: Sequence[Sequence[float]],
    faces: Sequence[Sequence[int]],
    *,
    merge_groups: Sequence[Hashable] | None = None,
    planarity_tolerance: float = 1.0e-6,
    convexity_tolerance: float = 1.0e-10,
    collinear_tolerance: float = 1.0e-10,
    geometry_tolerance: float = 1.0e-6,
    area_relative_tolerance: float = 1.0e-9,
    max_output_arity: int | None = 128,
    local_convex_fallback: bool = False,
    preserve_boundary_vertices: bool = False,
) -> tuple[PolygonizeResult, dict]:
    """Production-facing fail-closed exact polygonization entry point."""
    result = polygonize_exact(
        vertices,
        faces,
        merge_groups=merge_groups,
        planarity_tolerance=planarity_tolerance,
        convexity_tolerance=convexity_tolerance,
        collinear_tolerance=collinear_tolerance,
        max_output_arity=max_output_arity,
        local_convex_fallback=local_convex_fallback,
        preserve_boundary_vertices=preserve_boundary_vertices,
    )
    report = validate_polygonization(
        vertices,
        faces,
        result,
        merge_groups=merge_groups,
        geometry_tolerance=geometry_tolerance,
        area_relative_tolerance=area_relative_tolerance,
    )
    if not report["pass"]:
        raise PolygonizeError("polygonization conservation failed: " + "; ".join(report["errors"]))
    return result, report

# ---------------------------------------------------------------------------
