"""NB-8.2: NAV of a copy of a game map built again from its collision, only in the areas its edits touch.

Owner decisions 2026-12-05: an edit that changes the NAV needs NAV built from scratch before the map ships; Build Map
Copy builds it (the ship gate is only the fallback when that fails); the game's NAV stays outside the edit areas; the
first version includes the links of new faces to destructible objects (NVMD C rows).

Steps: `edit_areas` (this part) -> cut the game NAV there -> bake new faces from the collision of the copy
(`native_map_collision.world_triangles`) -> stitch them to the rim -> link them to objects.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

import native_field_nav as nav
import native_object_nav as onav

# Space kept round an edit, by NAV world: the agent's reach plus room for the new faces to meet the old ones.
MARGIN = {"NAVMESH_H": 4.0, "NAVMESH": 12.0}


class NavRebuildError(ValueError):
    pass


def _changed(a: dict, b: dict) -> bool:
    return (list(map(float, a["position"])) != list(map(float, b["position"])) or
            list(map(float, a["rotation_deg"])) != list(map(float, b["rotation_deg"])))


def _rect(tris: np.ndarray):
    xz = np.asarray(tris, float)[:, :, [0, 2]].reshape(-1, 2)
    lo, hi = xz.min(0), xz.max(0)
    return [float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])]


def _cell_rects(rects: list, cell: float) -> list:
    """Many small rectangles as the bounding rectangles of their connected groups on a grid of `cell` metres."""
    if not rects:
        return []
    r = np.asarray(rects, float)
    lo, hi = np.floor(r[:, :2] / cell).astype(int), np.floor(r[:, 2:] / cell).astype(int)
    cells = {}
    for k, ((x0, z0), (x1, z1)) in enumerate(zip(lo.tolist(), hi.tolist())):
        for x in range(x0, x1 + 1):
            for z in range(z0, z1 + 1):
                cells.setdefault((x, z), []).append(k)
    seen, out = set(), []
    for start in cells:
        if start in seen:
            continue
        seen.add(start)
        stack, members = [start], []
        while stack:
            x, z = stack.pop()
            members += cells[(x, z)]
            for n in ((x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1)):
                if n in cells and n not in seen:
                    seen.add(n)
                    stack.append(n)
        m = r[members]
        out.append([float(m[:, 0].min()), float(m[:, 1].min()), float(m[:, 2].max()), float(m[:, 3].max())])
    return out


def merge_rects(rects: list) -> list:
    """Union of overlapping or touching rectangles (x0, z0, x1, z1) into their bounding rectangles, until none overlap."""
    out = [list(map(float, r)) for r in rects]
    merged = True
    while merged:
        merged = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    out[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del out[j]
                    merged = True
                    break
            if merged:
                break
    return sorted(out)


def edit_areas(before: list, after: list, world_before: dict, world_after: dict, ground=None,
               margin: float = MARGIN["NAVMESH_H"]) -> dict:
    """Rectangles (x0, z0, x1, z1) of the ground whose NAV the edits of a copy change.

    `before`/`after` are the placements of the source map and of the copy (same index for the source's own, the new
    ones behind); `world_*` come from `native_map_collision.world_triangles` of each. An object counts with the
    collision it had before and the one it has after: a move, a turn, a delete (moved below `DELETED_Y`) or a new
    object. Objects without collision (trees, effects) do not change the NAV. `ground` is the change of the terrain
    (`native_field_nav.Ground`): its triangles that move count. Each area is grown by `margin` and overlapping ones
    are joined.

    Returns {"areas": [...], "objects": [placement indices], "terrain_triangles": n}."""
    if len(after) < len(before):
        raise NavRebuildError("the copy has fewer placements than its source")
    rects, objects = [], []
    owners = {}
    for name, world in (("before", world_before), ("after", world_after)):
        owner = np.asarray(world["owner"])
        order = np.argsort(owner, kind="stable")
        keys, first = np.unique(owner[order], return_index=True)
        bounds = list(first[1:]) + [len(order)]
        owners[name] = {int(k): order[s:e] for k, s, e in zip(keys, first, bounds)}
    for i, b in enumerate(after):
        a = before[i] if i < len(before) else None
        if a is not None and not _changed(a, b):
            continue
        touched = False
        if a is not None and i in owners["before"]:
            rects.append(_rect(world_before["triangles"][owners["before"][i]]))
            touched = True
        if float(b["position"][1]) >= onav.DELETED_Y and i in owners["after"]:
            rects.append(_rect(world_after["triangles"][owners["after"][i]]))
            touched = True
        if touched:
            objects.append(i)
    terrain = 0
    if ground is not None:
        changed = getattr(ground, "changed_triangles", None)
        if changed is None:
            raise NavRebuildError("the edited ground does not say where it changed")
        tris = changed()
        terrain = len(tris)
        rects += [_rect(t[None]) for t in tris]
    grown = [[r[0] - margin, r[1] - margin, r[2] + margin, r[3] + margin] for r in rects]
    return {"areas": merge_rects(_cell_rects(grown, max(margin, 1.0))), "objects": objects, "terrain_triangles": terrain}


# ---------------------------------------------------------------- baking (step 3) and links (step 4)
# Rules measured on the NAV of the game:
# - walkable: terrain and objects the NVMD does not know (no B in this world), not steeper than 45 degrees; in HUMAN
#   also the base of a tall object (B state 1: its slab and first floor, up to BASE_REACH above its origin), whose
#   faces lie on the object (C row field0 = its B: closed once it is destroyed);
# - HUMAN: a tall object leaves a hole under its outline; a low one (state 2) keeps the ground, which is linked to it
#   (C row field1 = its B); BIG: the ground under a tall object is linked to it, low objects are not known;
# - the outlines are those of the game (`native_object_nav.Map.footprint`: the faces under the object in the NAV of
#   the game, the BIG one for a hole in HUMAN), not made from the collision: no margin, the part near the ground;
# - higher up, an object is walkable only when the game has faces on it (rocks; most houses have none on their roofs:
#   baking all roofs drops the precision to 0.83); those faces lie on it (field0); the new faces then meet the ground
#   they stand on, which faces kept from the game would not, because their edges are not on the grid;
# - faces wind clockwise seen from above; field2 is the kind of ground (copied from the nearest old face).
# The faces are baked on a grid aligned to the world, so a road a few centimetres above the terrain is one surface.
CELL = {"NAVMESH_H": 1.0, "NAVMESH": 2.0}
# HUMAN: the game has NAV under 1.7..2.0 m of roof (stairs of the scaffold on IG_EDFBASEMENT01: 1.81 m under its first
# floor; hundreds of points on NW_HAIKYO601, NW_DANTI01_HAIKYO, IG_MOUNTAINVILLAGE); 2.0 cut those stairs off the floor
HEADROOM = {"NAVMESH_H": 1.7, "NAVMESH": 6.0}
# 50 degrees: the game has NAV on rock up to 50-55 degrees (IG_ROCKMAZE01 BIG 1.1% of its area at 45..50, 0.5% at 50..55);
# at 45 a strip of steep rock fell out and cut flatter patches above it off the rest (2026-12-06 census)
SLOPE = math.cos(math.radians(50.0))
LAYER = 0.1          # m: surfaces nearer than this at one point are one surface (the top one is kept)
BASE_REACH = 2.5     # m: ground this near the base of an object is under it
ON_LINE = 0.02       # m: an old vertex this near a grid line lies on it
TAKEN = 0.05         # m2: an old face that could not be cut keeps this much of an area, and new faces keep off it
MERGE = 4            # cells: the longest side of a face made of cells
FLAT = 0.05          # m: cells join into one face when all their corners keep this near one plane
# A cell at the edge of the walkable ground (some corners on a wall, off a platform) keeps the part of it up to where
# the ground ends along its sides, sought in SUB steps; a whole cell was dropped before, and the edge of the new NAV
# stopped 0.5-1 m short of the game's along every wall (NW_DANTI01 2026-12-06: 6.7% of the game's NAV there).
SUB = 4
SUB_RISE = 1.5       # of a step: the most the ground may rise or fall from one step along a side to the next
MIN_PART = 0.05      # of a cell's area: smaller cut cells are dropped
# After all areas: rim edges that lie along each other closer than ALONG but do not meet end to end are split and
# linked; pieces made only of new faces and of remainders of cut faces smaller than SLIVER cells are dropped (an old
# face cut at the border of an area left a strip 4-30 cm wide that joined nothing: IG_ROCKMAZE01, IG_CAVE604_2,
# IG_HAIKYO603, census 2026-12-06).
ALONG = 0.03         # m
SLIVER = 4           # cells
STOOD = 1.0          # m: an old face that stood this near (and a climb) to new ground stood on that ground
# Inside the outline of a tall object the game knows, a point with less headroom than HEADROOM is still walkable where the
# game's NAV there has a face within UNDER of it: the lower flight of a staircase whose upper flight is 0.8-1.2 m above
# its steps (dan_nw_olddanti5011 on NW_DANTI01_HAIKYO; baked again with no edit, the flight was lost and the floor above
# cut off, 2026-12-06).
UNDER = 0.5          # m


class _Classes:
    """What each collision triangle is for this NAV world."""

    def __init__(self, world_name: str, tris: np.ndarray, owner: np.ndarray, placements: list, nvmd, walk_on=frozenset()):
        n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        size = np.linalg.norm(n, axis=1)
        ny = np.where(size > 1e-12, n[:, 1] / np.maximum(size, 1e-12), 0.0)
        b = np.array([nvmd.of(i) for i in range(len(placements))] + [0], np.int64)
        state = np.array([nvmd.b[x][0] if x else 0 for x in b], np.int64)
        base = np.array([float(p["position"][1]) for p in placements] + [0.0])
        owner = np.asarray(owner, np.int64)
        human = world_name == "NAVMESH_H"
        tb, ts = b[owner], state[owner]
        plain = tb == 0
        tall = (ts == 1) if human else np.zeros(len(tris), bool)
        low_part = tris[:, :, 1].max(1) <= base[owner] + BASE_REACH
        on_it = np.isin(tb, np.array(sorted(walk_on), np.int64)) if walk_on else np.zeros(len(tris), bool)
        self.surface = (plain | (tall & (low_part | on_it))) & (ny >= SLOPE)
        self.blocker = plain | tall
        self.b = np.where(tall, tb, 0)  # the object a walkable triangle belongs to


def _raster(tris: np.ndarray, x0: float, z0: float, c: float, ni: int, nj: int, half: bool = False):
    """(triangle, i, j, y) of the grid points x0 + i c, z0 + j c (cell centres with `half`), 0 <= i <= ni, 0 <= j <= nj,
    that lie in a triangle seen from above."""
    off = 0.5 if half else 0.0
    ts, is_, js, ys = [], [], [], []
    for t, (a, b, d) in enumerate(np.asarray(tris, float)):
        xs, zs = (a[0], b[0], d[0]), (a[2], b[2], d[2])
        i0, i1 = max(0, math.ceil((min(xs) - x0) / c - off - 1e-9)), min(ni, math.floor((max(xs) - x0) / c - off + 1e-9))
        j0, j1 = max(0, math.ceil((min(zs) - z0) / c - off - 1e-9)), min(nj, math.floor((max(zs) - z0) / c - off + 1e-9))
        if i0 > i1 or j0 > j1:
            continue
        v0, v1 = d - a, b - a
        den = v0[0] * v1[2] - v1[0] * v0[2]
        if abs(den) < 1e-12:
            continue
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
        ii, jj = ii.ravel(), jj.ravel()
        px, pz = x0 + (ii + off) * c - a[0], z0 + (jj + off) * c - a[2]
        u = (px * v1[2] - v1[0] * pz) / den
        v = (v0[0] * pz - px * v0[2]) / den
        inside = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
        if inside.any():
            ts.append(np.full(int(inside.sum()), t))
            is_.append(ii[inside])
            js.append(jj[inside])
            ys.append(a[1] + u[inside] * v0[1] + v[inside] * v1[1])
    if not ts:
        return np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)
    return np.concatenate(ts), np.concatenate(is_), np.concatenate(js), np.concatenate(ys)


def _by_point(i, j, *rows):
    out = defaultdict(list)
    for k, key in enumerate(zip(i.tolist(), j.tolist())):
        out[key].append(tuple(r[k] for r in rows))
    return out


def _walkable(surface_rows, blocker_rows, headroom: float, owners=None, allow=None) -> dict:
    """Per grid point, the heights one can stand at, top first; with `owners` (per surface triangle), pairs
    (height, object of the triangle or 0). `allow(key, y)`: a point with too little headroom that is walkable all the same."""
    blocks = _by_point(blocker_rows[1], blocker_rows[2], blocker_rows[3])
    whose = owners[surface_rows[0]] if owners is not None and len(surface_rows[0]) else np.zeros(len(surface_rows[0]), np.int64)
    out = {}
    for key, rows in _by_point(surface_rows[1], surface_rows[2], surface_rows[3], whose).items():
        above = np.array([r[0] for r in blocks.get(key, ())])
        kept = []
        for y, b in sorted(set(rows), reverse=True):
            if kept and kept[-1][0] - y < LAYER:
                continue  # the same surface as the one above (a road on the terrain)
            if len(above) and ((above > y + 0.01) & (above < y + headroom)).any() and not (allow and allow(key, y)):
                continue
            kept.append((y, int(b)))
        if kept:
            out[key] = kept if owners is not None else [y for y, _b in kept]
    return out


def _inside(pieces, x0: float, z0: float, c: float, ni: int, nj: int):
    """Cell centres (i, j) inside any of the convex pieces (x, z, any winding)."""
    out = set()
    for piece in pieces:
        p = np.asarray(piece, float)
        if len(p) < 3:
            continue
        if onav.area(p) < 0:
            p = p[::-1]
        i0, i1 = max(0, math.ceil((p[:, 0].min() - x0) / c - 0.5)), min(ni, math.floor((p[:, 0].max() - x0) / c - 0.5))
        j0, j1 = max(0, math.ceil((p[:, 1].min() - z0) / c - 0.5)), min(nj, math.floor((p[:, 1].max() - z0) / c - 0.5))
        if i0 > i1 or j0 > j1:
            continue
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
        q = np.stack([x0 + (ii.ravel() + 0.5) * c, z0 + (jj.ravel() + 0.5) * c], 1)
        good = np.ones(len(q), bool)
        for a, b in zip(p, np.roll(p, -1, axis=0)):
            good &= (b[0] - a[0]) * (q[:, 1] - a[1]) - (b[1] - a[1]) * (q[:, 0] - a[0]) >= -1e-9
        out.update(zip(ii.ravel()[good].tolist(), jj.ravel()[good].tolist()))
    return out


def _on_object(polys, x: float, z: float, y: float, climb: float) -> bool:
    """Whether a face of `polys` (x, y, z vertices) lies over the point (x, z) at a height within `climb` of y."""
    for p in polys:
        if not (p[:, 0].min() - 1e-6 <= x <= p[:, 0].max() + 1e-6 and p[:, 2].min() - 1e-6 <= z <= p[:, 2].max() + 1e-6):
            continue
        for k in range(1, len(p) - 1):
            a, b, d = p[0], p[k], p[k + 1]
            v0, v1 = d - a, b - a
            den = v0[0] * v1[2] - v1[0] * v0[2]
            if abs(den) < 1e-12:
                continue
            px, pz = x - a[0], z - a[2]
            u = (px * v1[2] - v1[0] * pz) / den
            v = (v0[0] * pz - px * v0[2]) / den
            if u >= -1e-6 and v >= -1e-6 and u + v <= 1 + 1e-6 and abs(a[1] + u * v0[1] + v * v1[1] - y) <= climb:
                return True
    return False


def _bake(world_name: str, area, tris: np.ndarray, cls: _Classes, taken=(), shapes=()) -> dict:
    """Faces of the walkable ground of one area: polygons of (i, j, k) corner keys (k-th height of grid point i, j),
    their heights and the B each lies under (0: none). `taken`: cell centres (i, j, y) kept by old faces. `shapes`:
    outlines of objects, {"b", "pieces" (x, z of the world), "base" (height of the ground under it), "hole"}."""
    c = CELL[world_name]
    x0, z0 = math.floor(area[0] / c) * c, math.floor(area[1] / c) * c
    ni, nj = max(1, math.ceil((area[2] - x0) / c)), max(1, math.ceil((area[3] - z0) / c))
    climb = c
    # inside the outline of a tall object the game knows, its NAV there is the measure (`object_shapes` "walked"):
    # corners and points along the sides off it are not walkable, the same for every cell that has them; and where it
    # has a face, too little headroom does not count (the lower flight of a staircase under the upper one)
    tpl_at, tpl_fine, tpl_c = defaultdict(list), defaultdict(list), defaultdict(list)
    f = c / SUB
    for shape in shapes:
        if shape["hole"] and len(shape.get("walked", ())):
            for key in _inside(shape["pieces"], x0 - c / 2, z0 - c / 2, c, ni, nj):
                tpl_at[key].append(shape)
            for key in _inside(shape["pieces"], x0 - f / 2, z0 - f / 2, f, ni * SUB, nj * SUB):
                tpl_fine[key].append(shape)
            for key in _inside(shape["pieces"], x0, z0, c, ni - 1, nj - 1):
                tpl_c[key].append(shape)

    def under(found, step, off):
        def allow(key, y):
            return any(_on_object(s["walked"], x0 + (key[0] + off) * step, z0 + (key[1] + off) * step, y, UNDER)
                       for s in found.get(key, ()))
        return allow if found else None

    corner_s = _raster(tris[cls.surface], x0, z0, c, ni, nj)
    corner_b = _raster(tris[cls.blocker], x0, z0, c, ni, nj)
    corners = _walkable(corner_s, corner_b, HEADROOM[world_name], allow=under(tpl_at, c, 0.0))
    centre_s = _raster(tris[cls.surface], x0, z0, c, ni - 1, nj - 1, True)
    centre_b = _raster(tris[cls.blocker], x0, z0, c, ni - 1, nj - 1, True)
    centres = _walkable(centre_s, centre_b, HEADROOM[world_name], cls.b[cls.surface], allow=under(tpl_c, c, 0.5))
    # parts of tall objects, by B: only the object itself above a point makes its hole (a hall's ceiling 46 m up over a
    # scaffold made holes round it on IG_EDFBASEMENT01, and cut its stairs off the floor)
    fine = _walkable(_raster(tris[cls.surface], x0, z0, f, ni * SUB, nj * SUB),
                     _raster(tris[cls.blocker], x0, z0, f, ni * SUB, nj * SUB), HEADROOM[world_name],
                     allow=under(tpl_fine, f, 0.0))
    fine_h = {}
    covers = defaultdict(list)
    tall = cls.blocker & (cls.b != 0)
    t_, ti, tj, ty = _raster(tris[tall], x0, z0, c, ni - 1, nj - 1, True)
    for key, y_, b_ in zip(zip(ti.tolist(), tj.tolist()), ty.tolist(), cls.b[tall][t_].tolist()):
        covers[key].append((y_, b_))
    marks = defaultdict(list)
    for shape in shapes:
        for key in _inside(shape["pieces"], x0, z0, c, ni - 1, nj - 1):
            marks[key].append(shape)

    def off_tpl(found, x, z, h):
        return any(abs(s["base"] - h) <= BASE_REACH and not _on_object(s["walked"], x, z, h, climb) for s in found)

    taken_at = defaultdict(list)
    for ti, tj, ty in taken:
        taken_at[(ti, tj)].append(ty)
    polys, under, holes, skipped = [], [], 0, 0
    on = []
    part_p, part_u, part_o, cut = [], [], [], 0
    for (ci, cj), layers in centres.items():
        for yc, b_on in layers:
            if any(abs(ty - yc) <= climb for ty in taken_at.get((ci, cj), ())):
                skipped += 1
                continue
            hole, tag = False, Counter()
            for shape in marks.get((ci, cj), ()):
                if abs(shape["base"] - yc) > BASE_REACH:
                    continue
                if shape["hole"] and _on_object(shape.get("walked", ()), x0 + (ci + 0.5) * c, z0 + (cj + 0.5) * c, yc, climb):
                    # the game has NAV here inside the outline, at this height, though parts of the object are above:
                    # round its walls, under its eaves, the lower flight of a scaffold's stairs under the upper one
                    # (IG_EDFBASEMENT01, B 15); inside a house it has none, and the hole stays
                    continue
                if shape["hole"]:
                    # inside the outline the game keeps HUMAN NAV where nothing of the object is above (251 of 256
                    # measured points on NW_DANTI01), and has a hole under it
                    hole = hole or any(ty > yc + 0.3 and tb == shape["b"] for ty, tb in covers.get((ci, cj), ()))
                else:
                    tag[int(shape["b"])] += 1
            if hole:
                holes += 1
                continue
            ring = ((ci, cj), (ci, cj + 1), (ci + 1, cj + 1), (ci + 1, cj))  # clockwise seen from above
            keys = []
            for gi, gj in ring:
                hs = corners.get((gi, gj), ())
                k = min(range(len(hs)), key=lambda n: abs(hs[n] - yc), default=None)
                good = k is not None and abs(hs[k] - yc) <= climb
                if good and tpl_at.get((gi, gj)) and off_tpl(tpl_at[(gi, gj)], x0 + gi * c, z0 + gj * c, hs[k]):
                    good = False
                keys.append((gi, gj, k) if good else None)
            u = tag.most_common(1)[0][0] if tag else 0
            if all(keys):
                polys.append(keys)
                under.append(u)
                on.append(b_on)
                continue
            if not any(keys):
                continue
            part = []
            for n in range(4):
                a, b = keys[n], keys[(n + 1) % 4]
                if a:
                    part.append(a)
                if (a is None) != (b is None):
                    good, far = (a, ring[(n + 1) % 4]) if a else (b, ring[n])
                    end = _edge_end(good, corners[good[:2]][good[2]], far, fine, fine_h, yc, climb, c,
                                    lambda fi, fj, h: not (tpl_fine.get((fi, fj)) and off_tpl(
                                        tpl_fine[(fi, fj)], x0 + fi * c / SUB, z0 + fj * c / SUB, h)))
                    if end is not None:
                        part.append(end)
            if len(part) >= 3:
                part_p.append(part)
                part_u.append(u)
                part_o.append(b_on)
    heights = {key: corners[key[:2]][key[2]] for p in polys for key in p}
    polys, under, on = _merge(polys, under, on, heights, c)
    for part, u, b_on in zip(part_p, part_u, part_o):
        hs = {key: (fine_h[key] if key in fine_h else corners[key[:2]][key[2]]) for key in part}
        flat = np.array([(key[0], key[1]) for key in part], float)
        if abs(onav.area(flat)) < MIN_PART:
            continue
        heights.update(hs)
        polys.append(part)
        under.append(u)
        on.append(b_on)
        cut += 1
    return {"origin": (x0, z0), "cell": c, "size": (ni, nj), "polys": polys, "under": under, "on": on, "heights": heights,
            "holes": holes, "skipped": skipped, "cut": cut}


def _edge_end(good, h0: float, far, fine: dict, fine_h: dict, yc: float, climb: float, c: float, allowed=None):
    """Where the walkable ground ends on the side of a cell from its corner `good` (key (i, j, k), height h0) to the
    grid point `far` that is not walkable at this layer: the key (i, j, k) of the last fine point reached, with
    fractional i or j (the same for both cells along that side), its height in `fine_h`; None at the corner itself."""
    di, dj = far[0] - good[0], far[1] - good[1]
    prev, last = h0, None
    for s in range(1, SUB):
        fi, fj = good[0] * SUB + s * di, good[1] * SUB + s * dj
        hs = fine.get((fi, fj), ())
        k = min(range(len(hs)), key=lambda n: abs(hs[n] - prev), default=None)
        if k is None or abs(hs[k] - prev) > SUB_RISE * c / SUB or abs(hs[k] - yc) > climb:
            break
        if allowed is not None and not allowed(fi, fj, hs[k]):
            break
        prev = hs[k]
        last = (fi / SUB, fj / SUB, k)
        fine_h[last] = hs[k]
    return last


def _merge(polys: list, under: list, on: list, heights: dict, c: float):
    """Cells of one layer with the same links and nearly one plane, joined into rectangles of up to MERGE x MERGE.
    Every grid corner on the border of a rectangle stays a vertex, so neighbours meet edge to edge."""
    cell = {}
    for n, keys in enumerate(polys):
        cell[(keys[0][0], keys[0][1], keys[0][2], keys[1][2], keys[2][2], keys[3][2])] = n
    at = defaultdict(list)
    for n, keys in enumerate(polys):
        at[keys[0][:2]].append(n)

    def right(n):  # the cell beyond the edge (i+1, j)-(i+1, j+1)
        k = polys[n]
        for m in at.get((k[0][0] + 1, k[0][1]), ()):
            if polys[m][0] == k[3] and polys[m][1] == k[2] and (under[m], on[m]) == (under[n], on[n]):
                return m
        return None

    def up(n):  # the cell beyond the edge (i, j+1)-(i+1, j+1)
        k = polys[n]
        for m in at.get((k[0][0], k[0][1] + 1), ()):
            if polys[m][0] == k[1] and polys[m][3] == k[2] and (under[m], on[m]) == (under[n], on[n]):
                return m
        return None

    def flat(members):
        pts = np.array([(key[0] * c, key[1] * c, heights[key]) for m in members for key in polys[m]])
        a = np.column_stack([pts[:, 0], pts[:, 1], np.ones(len(pts))])
        coef, *_ = np.linalg.lstsq(a, pts[:, 2], rcond=None)
        return float(np.abs(a @ coef - pts[:, 2]).max()) <= FLAT

    done = [False] * len(polys)
    order = sorted(range(len(polys)), key=lambda n: (polys[n][0][1], polys[n][0][0]))
    out_p, out_u, out_o = [], [], []
    for n in order:
        if done[n]:
            continue
        row = [n]
        while len(row) < MERGE:
            m = right(row[-1])
            if m is None or done[m] or not flat(row + [m]):
                break
            row.append(m)
        rows = [row]
        while len(rows) < MERGE:
            nxt = []
            for m in rows[-1]:
                u = up(m)
                if u is None or done[u]:
                    break
                nxt.append(u)
            if len(nxt) != len(row) or any(right(a) != b for a, b in zip(nxt, nxt[1:])) or not flat([x for r in rows for x in r] + nxt):
                break
            rows.append(nxt)
        members = [x for r in rows for x in r]
        for m in members:
            done[m] = True
        key = {}
        for m in members:
            for k in polys[m]:
                key[k[:2]] = k
        i0, j0 = polys[rows[0][0]][0][:2]
        i1, j1 = i0 + len(row), j0 + len(rows)
        loop = ([key[(i0, j)] for j in range(j0, j1)] + [key[(i, j1)] for i in range(i0, i1)] +
                [key[(i1, j)] for j in range(j1, j0, -1)] + [key[(i, j0)] for i in range(i1, i0, -1)])  # clockwise from above
        out_p.append(loop)
        out_u.append(under[n])
        out_o.append(on[n])
    return out_p, out_u, out_o


def _point(baked: dict, key) -> tuple:
    (x0, z0), c = baked["origin"], baked["cell"]
    return (float(np.float32(x0 + key[0] * c)), float(np.float32(baked["heights"][key])), float(np.float32(z0 + key[1] * c)))


def _under_point(polygon: np.ndarray, points: np.ndarray, reach: float) -> bool:
    """Does one of the points lie over or under this (convex) face, not farther than `reach`?"""
    p = np.asarray(polygon, float)
    lo, hi = p.min(0), p.max(0)
    near = points[(points[:, 0] >= lo[0]) & (points[:, 0] <= hi[0]) & (points[:, 2] >= lo[2]) & (points[:, 2] <= hi[2])
                  & (points[:, 1] >= lo[1] - reach) & (points[:, 1] <= hi[1] + reach)]
    if not len(near):
        return False
    q = np.roll(p, -1, 0)
    side = (q[:, 0] - p[:, 0]) * (near[:, None, 2] - p[:, 2]) - (q[:, 2] - p[:, 2]) * (near[:, None, 0] - p[:, 0])
    return bool(((side >= -1e-6).all(1) | (side <= 1e-6).all(1)).any())


class _Rebuild:
    """Cut areas out of one NAV world (`native_object_nav.World`) and fill them with baked faces."""

    def __init__(self, world, world_name: str):
        self.w, self.name = world, world_name
        self.w.near((0.0, 0.0), (0.0, 0.0))  # boxes of the faces as read, before anything is cut
        self.report = Counter()
        self._old_at = {}
        # new faces, remainders of cut faces and the faces round each rim; a dict keeps the order they came in, so the
        # same edit gives the same file every time (a set of faces went by memory address)
        self.touched: dict = {}
        self.remainders = set()  # the parts of old faces cut at the border of an area that stay

    # -- cutting -------------------------------------------------------------------------------------
    def _cut(self, area):
        w = self.w
        piece = np.array([[area[0], area[1]], [area[2], area[1]], [area[2], area[3]], [area[0], area[3]]], float)
        dead, kept = [], []
        for face in w.near(piece.min(0), piece.max(0)):
            if face not in w.tile_of:
                continue
            inside, outside = w._carve(face, piece)
            dead += inside
            kept += outside
            if inside:
                self.remainders.update(outside)
        dead = list(dict.fromkeys(dead))
        rows = {face: w.rows_of[face] for face in dead}
        centres = {face: w.polygon(face).mean(0) for face in dead}
        tiles = {face: w.tile_of[face] for face in dead}
        heads = {face: (face.head.copy(), face.cluster) for face in dead}
        rim = self._delete(dead)
        self.touched.update(dict.fromkeys(e.face for e in rim))
        self.touched.update(dict.fromkeys(kept))
        taken = []
        for face in dict.fromkeys(kept):
            if face not in w.tile_of:
                continue
            p = w.polygon(face)
            flat = p[:, [0, 2]]
            flat = flat if onav.area(flat) >= 0 else flat[::-1]
            inner = onav.clip(flat, piece)
            if len(inner) > 2 and onav.area(inner) > TAKEN:
                taken.append(p)
        return {"dead": dead, "rows": rows, "centres": centres, "tiles": tiles, "heads": heads, "rim": rim, "taken": taken}

    def _delete(self, dead: list) -> list:
        """Remove faces; returns the edges of the faces that stay and lost a link to them."""
        w = self.w
        gone = set(dead)
        lost = set()
        for face in dead:
            for e in face.edges:
                lost.add(e)
        rim = []
        for tile in dict.fromkeys(w.tile_of[f] for f in dead):
            tile.faces = [f for f in tile.faces if f not in gone]
            tile.changed = tile.cut = True
            for f in tile.faces:
                for e in f.edges:
                    hit = False
                    if e.twin is not None and e.twin in lost:
                        e.twin, hit = None, True
                    if e.other is not None and e.other in lost:
                        e.other, hit = None, True
                    if hit:
                        if e.twin is None and e.other is None:
                            e.hard = False
                        f.dirty = True
                        rim.append(e)
        for seam in dict.fromkeys(row.sets for e in lost for row in e.rows):
            keep = []
            for row in seam.rows:
                if row.edges[0] in lost or row.edges[1] in lost:
                    for e in row.edges:
                        if e not in lost:
                            e.rows.remove(row)
                            e.face.dirty = True
                            far = seam.tiles[row.edges.index(e)]
                            far.changed = far.cut = True  # its clearance counts the links of the face
                            self.report["tile links removed"] += 1
                else:
                    keep.append(row)
            seam.rows = keep
        for face in dead:
            row = w.rows_of.pop(face)
            w.tile_of.pop(face)
            for table, b in ((w.under, row[1]), (w.on, row[0])):
                if b and face in table.get(b, ()):
                    table[b].remove(face)
        self.report["faces removed"] += len(dead)
        return rim

    # -- filling -------------------------------------------------------------------------------------
    def fill(self, area, tris: np.ndarray, cls: _Classes, shapes=()) -> None:
        c = CELL[self.name]
        area = [math.floor(area[0] / c) * c, math.floor(area[1] / c) * c, math.ceil(area[2] / c) * c, math.ceil(area[3] / c) * c]
        cut = self._cut(area)
        if not cut["dead"]:
            self.report["areas without NAV"] += 1
            return
        c = CELL[self.name]
        x0, z0 = math.floor(area[0] / c) * c, math.floor(area[1] / c) * c
        taken = []
        for p in cut["taken"]:
            fan = np.array([[p[0], p[k], p[k + 1]] for k in range(1, len(p) - 1)])
            ni, nj = math.ceil((area[2] - x0) / c), math.ceil((area[3] - z0) / c)
            _t, ti, tj, ty = _raster(fan, x0, z0, c, ni - 1, nj - 1, True)
            taken += list(zip(ti.tolist(), tj.tolist(), ty.tolist()))
        baked = _bake(self.name, area, tris, cls, taken, shapes)
        self.report["holes under tall objects"] += baked["holes"]
        self.report["cells kept by old faces"] += baked["skipped"]
        self.report["cells cut at the edge of the ground"] += baked["cut"]
        if not baked["polys"]:
            self.report["areas without walkable ground"] += 1
            return
        dead = cut["dead"]
        middles = np.array([cut["centres"][f] for f in dead])
        cells = []
        for keys in baked["polys"]:
            m = np.mean([_point(baked, k) for k in keys], axis=0)
            cells.append(dead[int(np.argmin(np.linalg.norm(middles - m, axis=1)))])
        self._stitch(baked, cells, cut)

    def _seam(self, a, b):
        """The link table between two tiles and the side of `a` in it."""
        for seam in self.w.seams.values():
            if seam.tiles[0] is a and seam.tiles[1] is b:
                return seam, 0
            if seam.tiles[1] is a and seam.tiles[0] is b:
                return seam, 1
        return None, 0

    def _stitch(self, baked: dict, nearest: list, cut: dict) -> None:
        """New faces in the tiles of the old faces they replace, joined to each other and to the rim: a twin inside a
        tile, a row of the link table between two tiles. Edges meet end to end on the grid lines: the old rim edges
        are split at the new corners, and the old rim vertices are put into the new border edges."""
        w = self.w
        c = baked["cell"]
        (x0, z0) = baked["origin"]
        polys = [list(p) for p in baked["polys"]]
        tile_of = [cut["tiles"][f] for f in nearest]
        directed = {}
        for n, p in enumerate(polys):
            for a, b in zip(p, p[1:] + p[:1]):
                directed[(a, b)] = n
        # border of each tile's new faces: no new face of the same tile on the other side
        border = [(a, b) for (a, b), n in directed.items() if (b, a) not in directed or tile_of[directed[(b, a)]] is not tile_of[n]]
        lines = defaultdict(list)
        for a, b in border:
            if a[0] == b[0] and float(a[0]).is_integer():
                lines[("x", a[0])].append((a, b))
            elif a[1] == b[1] and float(a[1]).is_integer():
                lines[("z", a[1])].append((a, b))
            # else: the cut side of a cell at the edge of the ground, inside the cell: no rim there
        rim_by_line = defaultdict(list)
        for e in cut["rim"]:
            if e.face not in w.tile_of:
                continue
            tile = w.tile_of[e.face]
            p, q = tile.xyz[e.a], tile.xyz[tile.end(e)]
            for axis, at, other in (("x", 0, 2), ("z", 2, 0)):
                g = (p[at] - (x0 if axis == "x" else z0)) / c
                if abs(p[at] - q[at]) <= ON_LINE and abs(g - round(g)) * c <= ON_LINE and abs(p[other] - q[other]) > ON_LINE:
                    rim_by_line[(axis, int(round(g)))].append(e)
                    break
            else:
                self.report["rim edges off the grid"] += 1
        extra = defaultdict(list)   # (a, b) border edge -> old rim points inside it: (tile, vertex, position)
        alias = {}                  # (tile, corner key) -> old vertex of that tile at the corner
        for line, edges in rim_by_line.items():
            news = lines.get(line, [])
            if not news:
                self.report["rim edges with no new face"] += len(edges)
                continue
            along = 2 if line[0] == "x" else 0

            def param(key):
                return (z0 + key[1] * c) if line[0] == "x" else (x0 + key[0] * c)

            points = {key: (param(key), baked["heights"][key]) for a, b in news for key in (a, b)}
            todo, done = list(edges), []
            while todo:  # split the old edges at the new corners inside them (farthest first)
                e = todo.pop()
                tile = w.tile_of[e.face]
                p, q = np.array(tile.xyz[e.a]), np.array(tile.xyz[tile.end(e)])
                lo, hi = sorted((p[along], q[along]))
                inner = [(s - p[along]) / (q[along] - p[along]) for s, y in points.values()
                         if lo + ON_LINE < s < hi - ON_LINE and abs(p[1] + (q[1] - p[1]) * (s - p[along]) / (q[along] - p[along]) - y) <= c]
                if not inner:
                    done.append(e)
                    continue
                v = nav._split_edge(tile, e, max(inner), onav.STILL)
                if v is None:
                    done.append(e)
                    self.report["rim edges that could not be split"] += 1
                    continue
                done.append(e.face.edges[(e.face.edges.index(e) + 1) % len(e.face.edges)])
                todo.append(e)
            olds = {}
            for e in done:
                tile = w.tile_of[e.face]
                for v in (e.a, tile.end(e)):
                    olds[(tile, v)] = (tile.xyz[v][along], tile.xyz[v][1], tile.xyz[v])
            for key, (s, y) in points.items():
                for (tile, v), (s2, y2, _xyz) in olds.items():
                    if abs(s2 - s) <= ON_LINE and abs(y2 - y) <= c and (tile, key) not in alias:
                        alias[(tile, key)] = v
            for a, b in news:
                sa, sb = param(a), param(b)
                lo, hi = sorted((sa, sb))
                ya, yb = baked["heights"][a], baked["heights"][b]
                inside = sorted(((s2, xyz) for (_t, _v), (s2, y2, xyz) in olds.items()
                                 if lo + ON_LINE < s2 < hi - ON_LINE and abs(ya + (yb - ya) * (s2 - sa) / (sb - sa) - y2) <= c),
                                key=lambda r: r[0], reverse=sb < sa)
                kept = []
                for s2, xyz in inside:  # one point per place (the same corner may be in two tiles)
                    if not kept or abs(kept[-1][0] - s2) > ON_LINE:
                        kept.append((s2, xyz))
                extra[(a, b)] = [xyz for _s, xyz in kept]
        # vertices, per tile
        index = {}

        def vertex(tile, key=None, xyz=None):
            name = (tile, key) if key is not None else (tile, tuple(np.round(xyz, 4)))
            if name not in index:
                if key is not None and (tile, key) in alias:
                    index[name] = alias[(tile, key)]
                else:
                    index[name] = tile.add_vertex(_point(baked, key) if key is not None else tuple(map(float, xyz)), onav.STILL, 0, 0, 0.0)
            return index[name]

        rows_dead = cut["rows"]
        made, ends = [], {}
        for n, p in enumerate(polys):
            tile = tile_of[n]
            head, cluster = cut["heads"][nearest[n]]
            face = nav._Face(head.copy(), cluster, 0)
            face.dirty = True
            loop = []
            for a, b in zip(p, p[1:] + p[:1]):
                loop.append((vertex(tile, key=a), _point(baked, a)))
                for xyz in extra.get((a, b), ()):
                    own = self._old_vertex(tile, xyz)  # the old rim point, when it is of this tile
                    loop.append((own if own is not None else vertex(tile, xyz=xyz), xyz))
            for v, _xyz in loop:
                face.edges.append(nav._Edge(v, face, 0, (4, 0, 0)))
            tile.faces.append(face)
            row = (int(baked["on"][n]), int(baked["under"][n]), rows_dead[nearest[n]][2])
            w.rows_of[face], w.tile_of[face] = row, tile
            if row[1]:
                w.under[row[1]].append(face)
            if row[0]:
                w.on[row[0]].append(face)
            made.append(face)
            for k, e in enumerate(face.edges):
                pa, pb = loop[k][1], loop[(k + 1) % len(loop)][1]
                ends[e] = (pa, pb)
        self._link(made, ends, cut, c)

    def _old_vertex(self, tile, xyz):
        """The vertex of an old rim point in its own tile (exact position), or None."""
        key = tuple(np.round(np.asarray(xyz, float), 4))
        cache = self._old_at.setdefault(id(tile), {})
        if not cache.get("_n") == len(tile.xyz):
            cache.clear()
            for v, p in enumerate(tile.xyz):
                cache.setdefault(tuple(np.round(np.asarray(p, float), 4)), v)
            cache["_n"] = len(tile.xyz)
        return cache.get(key)

    def _link(self, made: list, ends: dict, cut: dict, climb: float) -> None:
        w = self.w
        made_set = set(made)

        def flat(p):
            return (round(p[0] / ON_LINE), round(p[2] / ON_LINE))

        by_ends = defaultdict(list)
        for e, (pa, pb) in ends.items():
            by_ends[(flat(pa), flat(pb))].append((e, pa, pb))
        rim = []
        for f in dict.fromkeys(e.face for e in cut["rim"] if e.face in w.tile_of):
            for e in f.edges:  # the rim edges and the parts they were split into
                if e.twin is None and e.other is None and not e.rows:
                    tile = w.tile_of[f]
                    rim.append((e, tile.xyz[e.a], tile.xyz[tile.end(e)]))
        for e, pa, pb in rim:
            by_ends[(flat(pa), flat(pb))].append((e, pa, pb))
        linked_old = cross = 0
        for e, (pa, pb) in ends.items():
            if e.twin is not None or e.rows:
                continue
            best = None
            for o, qa, qb in by_ends.get((flat(pb), flat(pa)), ()):
                if o is e or o.twin is not None or o.rows:
                    continue
                gap = max(abs(qa[1] - pb[1]), abs(qb[1] - pa[1]))
                if gap <= climb and (best is None or gap < best[0]):
                    best = (gap, o)
            if best is None:
                continue
            o = best[1]
            ta, tb = w.tile_of[e.face], w.tile_of[o.face]
            if ta is tb:
                e.twin, o.twin = o, e
            else:
                seam, side = self._seam(ta, tb)
                if seam is None:
                    self.report["new edges between tiles without a link table"] += 1
                    continue
                row = nav._Row(seam)
                row.edges[side], row.edges[1 - side] = e, o
                e.rows.append(row)
                o.rows.append(row)
                seam.rows.append(row)
                ta.changed = tb.changed = True
                cross += 1
            o.face.dirty = True
            w.tile_of[o.face].changed = w.tile_of[o.face].cut = True
            if o.face not in made_set:
                linked_old += 1
        # new faces that reach no old face are left out (a roof, ground closed in by the edit). When the area took the whole
        # NAV (a new map sculpted everywhere) there is no old face to reach: the ground the old faces stood on stays
        stood = np.array(list(cut["centres"].values())) if not cut["rim"] else np.zeros((0, 3))
        seen, keep = set(), {}
        for face in made:
            if face in seen:
                continue
            group, todo, touches = [], [face], False
            seen.add(face)
            while todo:
                f = todo.pop()
                group.append(f)
                for e in f.edges:
                    others = [e.twin] if e.twin is not None else [r.edges[1] if r.edges[0] is e else r.edges[0] for r in e.rows]
                    for o in others:
                        if o.face not in made_set:
                            touches = True
                        elif o.face not in seen:
                            seen.add(o.face)
                            todo.append(o.face)
            if touches or len(stood) and any(_under_point(w.polygon(f), stood, climb + STOOD) for f in group):
                keep.update(dict.fromkeys(group))
        dropped = [f for f in made if f not in keep]
        if dropped:
            gone = set(dropped)
            for tile in dict.fromkeys(w.tile_of[f] for f in dropped):
                tile.faces = [f for f in tile.faces if f not in gone]
            for f in dropped:
                for e in f.edges:
                    for row in list(e.rows):
                        row.sets.rows.remove(row)
                        for x in row.edges:
                            if x is not e:
                                x.rows.remove(row)
                row = w.rows_of.pop(f)
                w.tile_of.pop(f)
                if row[1]:
                    w.under[row[1]].remove(f)
                if row[0]:
                    w.on[row[0]].remove(f)
        for f in keep:
            w.tile_of[f].changed = w.tile_of[f].cut = True
        self.touched.update(dict.fromkeys(keep))
        self.report["faces added"] += len(made) - len(dropped)
        self.report["faces left out (not reached)"] += len(dropped)
        self.report["links to old faces"] += linked_old
        self.report["links between tiles"] += cross
        self.report["faces under objects"] += sum(1 for f in keep if w.rows_of[f][1])
        self.report["faces on objects"] += sum(1 for f in keep if w.rows_of[f][0])


    # -- after all areas -----------------------------------------------------------------------------
    def _drop(self, faces) -> None:
        """Remove faces with their links (faces of a rebuild that join nothing)."""
        w = self.w
        gone = set(faces)
        for tile in dict.fromkeys(w.tile_of[f] for f in faces):
            tile.faces = [f for f in tile.faces if f not in gone]
            tile.changed = tile.cut = True
        for f in faces:
            for e in f.edges:
                for o in (e.twin, e.other):
                    if o is not None and o.face not in gone:
                        if o.twin is e:
                            o.twin = None
                        if o.other is e:
                            o.other = None
                        o.face.dirty = True
                for row in list(e.rows):
                    row.sets.rows.remove(row)
                    for x in row.edges:
                        if x is not e and x is not None:
                            x.rows.remove(row)
                            x.face.dirty = True
            row = w.rows_of.pop(f)
            w.tile_of.pop(f)
            if row[1] and f in w.under.get(row[1], ()):
                w.under[row[1]].remove(f)
            if row[0] and f in w.on.get(row[0], ()):
                w.on[row[0]].remove(f)
            self.touched.pop(f, None)

    def _open_edges(self):
        w = self.w
        out = []
        for f in self.touched:
            if f not in w.tile_of:
                continue
            tile = w.tile_of[f]
            for e in f.edges:
                if e.twin is None and e.other is None and not e.rows:
                    out.append((e, tile, np.array(tile.xyz[e.a], float), np.array(tile.xyz[tile.end(e)], float)))
        return out

    def close_gaps(self, climb: float) -> None:
        """Rim edges that lie along each other, opposite ways, but whose ends fall at other places on the line (an old
        face cut at the border of an area; new faces whose corners were put elsewhere): each is split at the ends of the
        other that lie inside it, then the parts that meet end to end are linked."""
        w = self.w
        edges = self._open_edges()
        cells = defaultdict(list)
        for k, (_e, _t, p, q) in enumerate(edges):
            lo, hi = np.minimum(p, q), np.maximum(p, q)
            for i in range(int(math.floor(lo[0] / 4)), int(math.floor(hi[0] / 4)) + 1):
                for j in range(int(math.floor(lo[2] / 4)), int(math.floor(hi[2] / 4)) + 1):
                    cells[(i, j)].append(k)
        cuts = defaultdict(list)
        seen = set()
        for members in cells.values():
            for x in members:
                e, _t, p, q = edges[x]
                d = (q - p)[[0, 2]]
                length = float(np.linalg.norm(d))
                if length < 1e-6:
                    continue
                u = d / length
                for y in members:
                    if y <= x or (x, y) in seen:
                        continue
                    seen.add((x, y))
                    o, _t2, a, b = edges[y]
                    if o.face is e.face:
                        continue
                    d2 = (b - a)[[0, 2]]
                    l2 = float(np.linalg.norm(d2))
                    if l2 < 1e-6 or float(u @ d2) / l2 > -0.999:
                        continue  # not along each other, opposite ways
                    side = [abs(float(u[0] * (r - p)[2] - u[1] * (r - p)[0])) for r in (a, b)]
                    if max(side) > ALONG:
                        continue
                    sa, sb = float(u @ (a - p)[[0, 2]]), float(u @ (b - p)[[0, 2]])
                    lo, hi = max(0.0, min(sa, sb)), min(length, max(sa, sb))
                    if hi - lo <= ON_LINE:
                        continue
                    ya = p[1] + (q[1] - p[1]) * lo / length
                    yb = p[1] + (q[1] - p[1]) * hi / length
                    ta, tb = (lo - sa) / (sb - sa), (hi - sa) / (sb - sa)
                    if abs(ya - (a[1] + (b[1] - a[1]) * ta)) > climb or abs(yb - (a[1] + (b[1] - a[1]) * tb)) > climb:
                        continue
                    for s in (sa, sb):  # ends of o inside e
                        if ON_LINE < s < length - ON_LINE:
                            cuts[x].append(s / length)
                    for s in (0.0, length):  # ends of e inside o
                        t2 = (s - sa) / (sb - sa)
                        if ON_LINE / l2 < t2 < 1 - ON_LINE / l2:
                            cuts[y].append(t2)
        split = 0
        for x, ts in cuts.items():
            e, tile, _p, _q = edges[x]
            ts = sorted(set(round(v, 6) for v in ts))
            for t_ in reversed(ts):  # farthest first: e keeps the part from its start
                if nav._split_edge(tile, e, t_, onav.STILL) is None:
                    self.report["rim edges that could not be split"] += 1
                    break
                split += 1
        if split:
            self.report["rim edges split to meet along a line"] += split
        # link the parts that now meet end to end
        def flat(r):
            return (round(r[0] / ON_LINE), round(r[2] / ON_LINE))
        by_ends = defaultdict(list)
        edges = self._open_edges()
        for e, tile, p, q in edges:
            by_ends[(flat(p), flat(q))].append((e, tile, p, q))
        linked = 0
        for e, tile, p, q in edges:
            if e.twin is not None or e.rows:
                continue
            best = None
            for o, t2, a, b in by_ends.get((flat(q), flat(p)), ()):
                if o is e or o.face is e.face or o.twin is not None or o.rows:
                    continue
                gap = max(abs(a[1] - q[1]), abs(b[1] - p[1]))
                if gap <= climb and (best is None or gap < best[0]):
                    best = (gap, o, t2)
            if best is None:
                continue
            _g, o, t2 = best
            if tile is t2:
                e.twin, o.twin = o, e
            else:
                seam, side = self._seam(tile, t2)
                if seam is None:
                    continue
                row = nav._Row(seam)
                row.edges[side], row.edges[1 - side] = e, o
                e.rows.append(row)
                o.rows.append(row)
                seam.rows.append(row)
            tile.changed = tile.cut = t2.changed = t2.cut = True
            e.face.dirty = o.face.dirty = True
            linked += 1
        if linked:
            self.report["links along a line"] += linked

    def orphans(self, before: dict, cell: float) -> None:
        """Pieces the rebuild made (`before`: piece of each face before it). Made only of new faces and remainders of cut
        faces: dropped when smaller than SLIVER cells, else named. With old faces whose piece before lies in other pieces
        now: named (an edit may close a place off, or the new faces there do not continue the old ground)."""
        w = self.w
        seen, groups = set(), []
        for f in self.touched:
            if f in seen or f not in w.tile_of:
                continue
            group, todo = [], [f]
            seen.add(f)
            while todo:
                g = todo.pop()
                group.append(g)
                for o in w.neighbours(g):
                    if o not in seen:
                        seen.add(o)
                        todo.append(o)
            groups.append(group)
        alive = Counter(b for f, b in before.items() if f in w.tile_of and f not in self.remainders)
        every = Counter(b for f, b in before.items() if f in w.tile_of)
        dropped, places = [], []
        if not every and groups:  # nothing is left of the old NAV: its place is taken by the largest new piece
            groups.remove(max(groups, key=lambda g: sum(abs(onav.area(w.polygon(f)[:, [0, 2]])) for f in g)))
        for group in groups:
            here = Counter(before[f] for f in group if f in before and f not in self.remainders)
            if not here:
                was = Counter(before[f] for f in group if f in before)
                if was and all(was[b] == every[b] for b in was):
                    continue  # remainders of a piece that was apart already in the NAV before
                size = sum(abs(onav.area(w.polygon(f)[:, [0, 2]])) for f in group)
                if size < SLIVER * cell * cell:
                    dropped.append(group)
                    continue
            elif all(2 * here[b] >= alive[b] for b in here):
                continue  # the whole of each piece it comes from, or its greater part
            else:
                size = sum(abs(onav.area(w.polygon(f)[:, [0, 2]])) for f in group)
            pts = np.concatenate([w.polygon(f) for f in group])
            places.append({"x": round(float(pts[:, 0].mean()), 1), "y": round(float(pts[:, 1].mean()), 1),
                           "z": round(float(pts[:, 2].mean()), 1), "square_metres": round(size, 1)})
        for group in dropped:
            self.report["remainders dropped"] += len(group)
            self._drop(group)
        self.places_cut_off = sorted(places, key=lambda p: -p["square_metres"])


def _meets(pieces, area) -> bool:
    if not len(pieces):
        return False
    p = np.concatenate([np.asarray(q, float) for q in pieces])
    return p[:, 0].max() >= area[0] and p[:, 0].min() <= area[2] and p[:, 1].max() >= area[1] and p[:, 1].min() <= area[3]


def object_shapes(world_name: str, nvmd: bytes, placements: list, footprint, indices, walked=None) -> tuple[list, list]:
    """Outlines of the placements `indices` of a copy for one NAV world, and those the game has no outline for.

    `nvmd`: the NVMD of the copy after `native_object_nav.fit` (moved and new objects have their B there);
    `footprint(world, index)` gives (pieces about the object, height above its origin, whole) like
    `native_object_nav.Map.footprint` for the placement (its own outline, or that of the placement it was copied from).
    A tall object (B state 1) makes a hole in HUMAN; otherwise the ground under the outline is linked to its B.
    `walked(world, index)`: faces the game has over the outline about the origin (`native_object_nav.Map.walked`); the
    hole leaves them out."""
    table = onav.Nvmd(nvmd)
    shapes, missing = [], []
    for i in indices:
        b = table.of(i)
        if not b or float(placements[i]["position"][1]) < onav.DELETED_Y:
            continue
        state = table.b[b][0]
        if world_name == "NAVMESH" and state != 1:
            continue  # BIG does not know low objects
        got = footprint(world_name, i)
        if not got or got == "tilt":
            missing.append(i)
            continue
        pieces, height, _whole = got
        at = np.asarray(placements[i]["position"], float)
        shapes.append({"b": b, "pieces": [np.asarray(q, float) + at[[0, 2]] for q in pieces], "base": float(at[1] + height),
                       "hole": world_name == "NAVMESH_H" and state == 1, "index": i,
                       "walked": [q + at for q in walked(world_name, i)] if walked and world_name == "NAVMESH_H" and state == 1 else []})
    return shapes, missing


def _groups(world) -> list:
    """The faces of a NAV world in separate pieces (joined by a twin or a tile link)."""
    seen, out = set(), []
    for tile in world.tiles:
        for face in tile.faces:
            if face in seen:
                continue
            group, todo = [], [face]
            seen.add(face)
            while todo:
                g = todo.pop()
                group.append(g)
                for o in world.neighbours(g):
                    if o not in seen:
                        seen.add(o)
                        todo.append(o)
            out.append(group)
    return out


def pieces(world) -> int:
    """How many separate pieces the faces of a NAV world make (faces joined by a twin or a tile link)."""
    seen, n = set(), 0
    for tile in world.tiles:
        for face in tile.faces:
            if face in seen:
                continue
            n += 1
            todo = [face]
            seen.add(face)
            while todo:
                for o in world.neighbours(todo.pop()):
                    if o not in seen:
                        seen.add(o)
                        todo.append(o)
    return n


def _compact(tile) -> None:
    """Drop the vertices no face uses any more (of removed faces and of faces left out) and number the rest again.

    The tree of a tile spans its faces, and `native_field_nav.verify` wants that box to be the box of all vertices."""
    used = {e.a for f in tile.faces for e in f.edges}
    if len(used) == len(tile.xyz):
        return
    old = [v for v in range(tile.old_vertices) if v in used]
    new = [v for v in range(tile.old_vertices, len(tile.xyz)) if v in used]
    number = {v: k for k, v in enumerate(old + new)}
    tile.vertices = tile.vertices[old]
    if getattr(tile, "vertex_clearance", None) is not None and tile.clearance:
        tile.vertex_clearance = tile.vertex_clearance[old]
    for name in ("xyz", "moves", "stands"):
        rows = getattr(tile, name)
        setattr(tile, name, [rows[v] for v in old + new])
    tile.old_vertices = len(old)
    for f in tile.faces:
        for e in f.edges:
            e.a = number[e.a]


def rebuild_world(hkt: bytes, nvmd: bytes, world_name: str, areas: list, tris: np.ndarray, owner: np.ndarray,
                  placements: list, shapes=()) -> tuple[bytes, bytes, dict]:
    """The NAV world with every area cut out and baked again from `tris` (the collision of the copy, with `owner`
    placement indices). `shapes`: outlines of the objects (`object_shapes`). Objects the given NAV has faces on are
    walkable on top. Raises NavRebuildError when it cannot be done; the caller keeps the old NAV and the ship gate."""
    w = onav.World(hkt, nvmd)
    pieces_before = pieces(w)
    before = {}
    for n_, group in enumerate(_groups(w)):
        for f in group:
            before[f] = n_
    walk_on = frozenset(b for b, faces in w.on.items() if faces) if world_name == "NAVMESH_H" else frozenset()
    cls = _Classes(world_name, tris, owner, placements, w.nvmd, walk_on)
    job = _Rebuild(w, world_name)
    c = CELL[world_name]
    for area in areas:
        lo = np.array([area[0] - c, area[1] - c])
        hi = np.array([area[2] + c, area[3] + c])
        xz_lo, xz_hi = tris[:, :, [0, 2]].min(1), tris[:, :, [0, 2]].max(1)
        here = np.nonzero((xz_hi[:, 0] >= lo[0]) & (xz_lo[:, 0] <= hi[0]) & (xz_hi[:, 1] >= lo[1]) & (xz_lo[:, 1] <= hi[1]))[0]
        sub = _Classes.__new__(_Classes)
        for k in ("surface", "blocker", "b"):
            setattr(sub, k, getattr(cls, k)[here])
        job.fill(area, tris[here], sub, [s for s in shapes if _meets(s["pieces"], area)])
    if job.touched:
        job.close_gaps(c)
        job.orphans(before, c)
    for tile in w.tiles:
        if tile.cut:
            _compact(tile)
    try:
        out_hkt, out_nvmd = w.build()
        nav.verify(out_hkt)
        onav.verify(out_hkt, out_nvmd)
    except (ValueError, IndexError, KeyError, AssertionError) as exc:
        raise NavRebuildError(f"{world_name}: the rebuilt NAV does not hold: {exc}") from exc
    report = dict(job.report)
    report["areas"] = len(areas)
    # an edit can close a place off, or new faces may fail to join the old ones: the editor says so (census 2026-12-06)
    report["pieces before"], report["pieces after"] = pieces_before, pieces(onav.World(out_hkt, out_nvmd))
    if getattr(job, "places_cut_off", None):
        report["places cut off"] = job.places_cut_off[:10]
    return out_hkt, out_nvmd, report
