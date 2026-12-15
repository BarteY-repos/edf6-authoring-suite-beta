#!/usr/bin/env python3
"""Closed cave mesh from a layout of halls and tunnels (new native caves, P6).

The air of the cave is a union of halls (flattened ellipsoids with a flat floor) and tunnels
(capsules cut by a floor line). Its boundary is extracted with surface nets on a regular grid,
so the mesh is closed, has no seams of its own and every face looks into the air (seen from
inside, like the game's caves). Rock bumps are deterministic noise on walls and ceilings only;
floors stay flat so NAV and characters have walkable ground. Pure numpy, no game data.
"""
from __future__ import annotations

import math

import numpy as np

LAYOUT_FORMAT = "edf6_cave_layout_v1"

# Two halls joined by a tunnel that rises 6 m; the first hall floor is the map origin.
MAX_CARVES = 4096  # spheres of the rock brush in one layout
MAX_ROCKS = 4  # local materials of one triplanar Field leaf (native_triplanar_v1)
ROCK_CELL_M = 4.0  # paint grid step
ROCK_MARGIN_M = 3.0  # the rock of a hall or tunnel reaches this far past its floor plan (walls)

DEFAULT_LAYOUT = {
    "format": LAYOUT_FORMAT,
    "voxel_m": 1.0,
    "roughness_m": 0.8,
    "seed": 503,
    "halls": [
        {"center": [0.0, 0.0, 0.0], "radius": [30.0, 30.0], "height": 14.0},
        {"center": [92.0, 6.0, 24.0], "radius": [26.0, 20.0], "height": 12.0, "rock": 1},
    ],
    "tunnels": [
        {"from": [22.0, 0.0, 6.0], "to": [70.0, 6.0, 20.0], "radius": 5.0},
    ],
}


class CaveLayoutError(ValueError):
    pass


def _vec(value, n: int, what: str) -> np.ndarray:
    try:
        out = np.array([float(v) for v in value], np.float64)
    except (TypeError, ValueError) as exc:
        raise CaveLayoutError(f"{what} must be {n} numbers") from exc
    if out.shape != (n,) or not np.isfinite(out).all():
        raise CaveLayoutError(f"{what} must be {n} finite numbers")
    return out


def normalize_layout(layout: dict | None) -> dict:
    """Checked copy of a layout; refuses anything the generator cannot make walkable."""
    doc = dict(DEFAULT_LAYOUT if layout is None else layout)
    if doc.get("format") != LAYOUT_FORMAT:
        raise CaveLayoutError(f"cave layout format must be {LAYOUT_FORMAT}")
    voxel = float(doc.get("voxel_m", 1.0))
    if not 0.5 <= voxel <= 4.0:
        raise CaveLayoutError("voxel_m must be between 0.5 and 4 metres")
    rough = float(doc.get("roughness_m", 0.0))
    if not 0.0 <= rough <= 4.0:
        raise CaveLayoutError("roughness_m must be between 0 and 4 metres")
    waves = float(doc.get("waves_m", 0.0))
    if not 0.0 <= waves <= 5.0:
        raise CaveLayoutError("waves_m must be between 0 and 5 metres")
    halls = []
    for i, h in enumerate(doc.get("halls") or []):
        c, r = _vec(h.get("center"), 3, f"hall {i} center"), _vec(h.get("radius"), 2, f"hall {i} radius")
        height = float(h.get("height", 0.0))
        if (r < 4.0).any() or (r > 400.0).any() or not 4.0 <= height <= 120.0:
            raise CaveLayoutError(f"hall {i}: radius 4..400 m and height 4..120 m")
        halls.append({"center": c.tolist(), "radius": r.tolist(), "height": height, "rock": _rock(h, f"hall {i}")})
    if not halls:
        raise CaveLayoutError("a cave needs at least one hall")
    tunnels = []
    for i, t in enumerate(doc.get("tunnels") or []):
        a, b = _vec(t.get("from"), 3, f"tunnel {i} from"), _vec(t.get("to"), 3, f"tunnel {i} to")
        radius = float(t.get("radius", 0.0))
        length = float(np.linalg.norm((b - a)[[0, 2]]))
        if not 2.0 <= radius <= 40.0 or length < 1.0:
            raise CaveLayoutError(f"tunnel {i}: radius 2..40 m and some horizontal length")
        if abs(b[1] - a[1]) > length * math.tan(math.radians(35.0)):
            raise CaveLayoutError(f"tunnel {i} is steeper than 35 degrees: not walkable")
        tunnels.append({"from": a.tolist(), "to": b.tolist(), "radius": radius, "rock": _rock(t, f"tunnel {i}")})
    carves = []
    raw = doc.get("carves") or []
    if not isinstance(raw, list) or len(raw) > MAX_CARVES:
        raise CaveLayoutError(f"carves must be a list of at most {MAX_CARVES} spheres")
    for i, c in enumerate(raw):
        centre = _vec(c.get("center") if isinstance(c, dict) else None, 3, f"carve {i} center")
        radius = c.get("radius")
        if isinstance(radius, bool) or not isinstance(radius, (int, float)) or not 0.5 <= radius <= 40.0:
            raise CaveLayoutError(f"carve {i}: radius 0.5..40 m")
        if type(c.get("fill", False)) is not bool:
            raise CaveLayoutError(f"carve {i}: fill must be true or false")
        carves.append({"center": centre.tolist(), "radius": float(radius), "fill": c.get("fill", False)})
    lo, hi = _bounds(halls, tunnels, carves, waves)
    cells = np.ceil((hi - lo) / voxel).astype(int) + 1
    if int(np.prod(cells.astype(np.int64))) > 24_000_000:
        raise CaveLayoutError("cave is too large for this voxel size (more than 24M samples)")
    out = {"format": LAYOUT_FORMAT, "voxel_m": voxel, "roughness_m": rough, "seed": int(doc.get("seed", 0)),
           "halls": halls, "tunnels": tunnels}
    if waves:  # a cave without waves keeps the layout it had before
        out["waves_m"] = waves
    if carves:
        out["carves"] = carves
    return out


GENERATED_LIMITS = {"halls": (1, 8), "hall_radius": (8.0, 120.0), "hall_height": (5.0, 60.0),
                    "tunnel_radius": (2.5, 15.0), "roughness": (0.0, 3.0), "waves": (0.0, 5.0), "rocks": (1, MAX_ROCKS)}


def generate_layout(*, halls: int = 2, hall_radius: float = 28.0, hall_height: float = 13.0, tunnel_radius: float = 5.0,
                    roughness: float = 0.8, waves: float = 0.0, seed: int = 503, rocks: int = 2) -> dict:
    """A normalized layout from a few numbers (the New Map dialog): a chain of halls, each joined to the next by a
    tunnel that rises or falls at most 20 degrees; the same numbers always give the same cave. Hall `i` gets rock
    `i % rocks`, the tunnels rock 0. The voxel grows (1 m steps of 0.25) until the cave fits the sample limit."""
    values = {"halls": halls, "hall_radius": hall_radius, "hall_height": hall_height, "tunnel_radius": tunnel_radius,
              "roughness": roughness, "waves": waves, "rocks": rocks}
    for name, (lo, hi) in GENERATED_LIMITS.items():
        v = values[name]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
            raise CaveLayoutError(f"{name} must be between {lo} and {hi}")
        if isinstance(lo, int) and int(v) != v:
            raise CaveLayoutError(f"{name} must be a whole number")
    if tunnel_radius > min(hall_radius, hall_height) / 2.0:
        raise CaveLayoutError("tunnel_radius must be at most half of the hall size and height")
    if type(seed) is not int or not 0 <= seed < 2 ** 31:
        raise CaveLayoutError("seed must be a whole number 0..2147483647")
    rng = np.random.default_rng(seed)
    hall_list, tunnel_list = [], []
    center = np.zeros(3)
    for i in range(int(halls)):
        radius = (hall_radius * rng.uniform(0.85, 1.15, 2)).round(2)
        height = round(float(hall_height * rng.uniform(0.9, 1.1)), 2)
        if i:
            prev = hall_list[-1]
            gap = float(rng.uniform(1.0, 2.0) * tunnel_radius * 4.0)
            heading = float(rng.uniform(-0.6, 0.6))
            step = max(prev["radius"]) + max(radius) + gap
            center = np.array(prev["center"]) + (step * math.cos(heading), 0.0, step * math.sin(heading))
            center[1] = prev["center"][1] + float(rng.uniform(-1.0, 1.0)) * math.tan(math.radians(20.0)) * gap
            center = center.round(2)
            a, b = np.array(prev["center"]), center
            d = (b - a)[[0, 2]] / float(np.linalg.norm((b - a)[[0, 2]]))
            start = a + (0.7 * prev["radius"][0] * d[0], 0.0, 0.7 * prev["radius"][1] * d[1])
            end = b - (0.7 * radius[0] * d[0], 0.0, 0.7 * radius[1] * d[1])
            tunnel_list.append({"from": start.round(2).tolist(), "to": end.round(2).tolist(),
                                "radius": float(tunnel_radius), "rock": 0})
        hall_list.append({"center": center.tolist(), "radius": radius.tolist(), "height": height, "rock": i % int(rocks)})
    voxel = 1.0
    while True:
        doc = {"format": LAYOUT_FORMAT, "voxel_m": voxel, "roughness_m": float(roughness), "waves_m": float(waves), "seed": seed,
               "halls": hall_list, "tunnels": tunnel_list}
        try:
            return normalize_layout(doc)
        except CaveLayoutError as exc:
            if "too large" not in str(exc) or voxel >= 4.0:
                raise
            voxel += 0.25


def _rock(part: dict, name: str) -> int:
    rock = part.get("rock", 0)
    if type(rock) is not int or not 0 <= rock < MAX_ROCKS:
        raise CaveLayoutError(f"{name}: rock must be a whole number 0..{MAX_ROCKS - 1}")
    return rock


def rock_count(layout: dict) -> int:
    """Rocks (triplanar materials) the cave uses: 1 + the highest `rock` of its halls and tunnels."""
    return 1 + max(p["rock"] for p in layout["halls"] + layout["tunnels"])


def rock_grid(layout: dict, cell_m: float = ROCK_CELL_M) -> dict | None:
    """Top-down rock weights of a normalized layout (`None` for one rock): the floor plan of each hall and tunnel
    gets its rock, halls over tunnels. The FMB keeps paint as an XZ grid (Mass cells), as the game caves do, so
    rock above rock (a passage over a hall) shares the weights of its column."""
    if rock_count(layout) == 1:
        return None
    lo, hi = _bounds(layout["halls"], layout["tunnels"], layout.get("carves", ()), layout.get("waves_m", 0.0))
    nx, nz = (int(math.ceil((hi[k] - lo[k]) / cell_m)) for k in (0, 2))
    xs, zs = lo[0] + cell_m * np.arange(nx + 1), lo[2] + cell_m * np.arange(nz + 1)
    gx, gz = np.meshgrid(xs, zs)
    waves = 2.1 * layout.get("waves_m", 0.0)
    rock = np.zeros(gx.shape, np.int64)
    for t in layout["tunnels"]:
        a, b = np.array(t["from"])[[0, 2]], np.array(t["to"])[[0, 2]]
        d = b - a
        u = np.clip(((gx - a[0]) * d[0] + (gz - a[1]) * d[1]) / float(d @ d), 0.0, 1.0)
        rock[np.hypot(gx - a[0] - u * d[0], gz - a[1] - u * d[1]) <= t["radius"] + min(0.3 * t["radius"], waves) + ROCK_MARGIN_M] = t["rock"]
    for h in layout["halls"]:
        (cx, _cy, cz), (rx, rz) = h["center"], h["radius"]
        out = 1.0 + min(0.3, waves / min(rx, rz, h["height"]))
        rx, rz = rx * out, rz * out
        rock[((gx - cx) / (rx + ROCK_MARGIN_M)) ** 2 + ((gz - cz) / (rz + ROCK_MARGIN_M)) ** 2 <= 1.0] = h["rock"]
    return {"origin_x": float(lo[0]), "origin_z": float(lo[2]), "divide_x": nx, "divide_z": nz, "cell_m": cell_m,
            "rows": [[{int(v): 1.0} for v in row] for row in rock.tolist()]}


def _bounds(halls, tunnels, carves=(), waves=0.0) -> tuple[np.ndarray, np.ndarray]:
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for c in carves:  # only carved air widens the cave
        if not c["fill"]:
            lo = np.minimum(lo, np.array(c["center"]) - c["radius"])
            hi = np.maximum(hi, np.array(c["center"]) + c["radius"])
    for h in halls:
        c, (rx, rz), height = np.array(h["center"]), h["radius"], h["height"]
        out = 1.0 + min(0.3, 2.1 * waves / min(rx, rz, height))  # as far as the folds push the dome out
        lo = np.minimum(lo, c - (rx * out, 0.0, rz * out))
        hi = np.maximum(hi, c + (rx * out, height * out, rz * out))
    for t in tunnels:
        for p in (np.array(t["from"]), np.array(t["to"])):
            out = t["radius"] + min(0.3 * t["radius"], 2.1 * waves)
            lo = np.minimum(lo, p - out)
            hi = np.maximum(hi, p + (out, t["radius"] + out, out))
    return lo - 6.0, hi + 6.0


def _noise(points: np.ndarray, seed: int, scale: float) -> np.ndarray:
    """Smooth value noise in -1..1 (trilinear over a hashed integer lattice)."""
    q = points / scale
    base = np.floor(q).astype(np.int64)
    t = q - base
    t = t * t * (3.0 - 2.0 * t)
    out = np.zeros(len(points))
    for corner in range(8):
        o = np.array([(corner >> k) & 1 for k in range(3)], np.int64)
        g = base + o
        h = (g[:, 0] * 73856093) ^ (g[:, 1] * 19349663) ^ (g[:, 2] * 83492791) ^ (seed * 2654435761)
        h = (h ^ (h >> 13)) * 1274126177
        value = ((h ^ (h >> 16)) & 0xFFFF) / 32767.5 - 1.0
        w = np.prod(np.where(o == 1, t, 1.0 - t), axis=1)
        out += w * value
    return out


def air_distance(points: np.ndarray, layout: dict) -> np.ndarray:
    """Approximate signed distance to the cave air: negative inside the air, positive in rock."""
    p = np.asarray(points, np.float64)
    rough = layout["roughness_m"]
    bumps = rough * (0.65 * _noise(p, layout["seed"], 7.0) + 0.35 * _noise(p, layout["seed"] + 1, 2.5)) if rough else 0.0
    waves = layout.get("waves_m", 0.0)
    # Folds of the game's caves (IG_CAVE501: 0.75 m over 12 m of wall, 2.4 m over 30 m); `size` keeps a passage open.
    folds = waves * (1.5 * _noise(p, layout["seed"] + 2, 18.0) + 0.6 * _noise(p, layout["seed"] + 3, 8.0)) if waves else None

    def wavy(size: float):
        return bumps if folds is None else bumps + np.clip(folds, -0.3 * size, 0.3 * size)

    d = np.full(len(p), np.inf)
    for h in layout["halls"]:
        c, (rx, rz), height = np.array(h["center"]), h["radius"], h["height"]
        # Half-ellipsoid dome on a flat floor at the hall center height.
        r = np.array([rx, height, rz])
        k = np.linalg.norm((p - c) / r, axis=1)
        dome = (k - 1.0) * min(rx, rz, height) + wavy(min(rx, rz, height))
        d = np.minimum(d, np.maximum(dome, c[1] - p[:, 1]))
    for t in layout["tunnels"]:
        a, b, radius = np.array(t["from"]), np.array(t["to"]), t["radius"]
        lift = np.array([0.0, 0.55 * radius, 0.0])  # the tube axis is above the floor line
        ab = b - a
        s = np.clip(((p - a - lift) @ ab) / (ab @ ab), 0.0, 1.0)
        axis = a + lift + s[:, None] * ab
        tube = np.linalg.norm(p - axis, axis=1) - radius + wavy(radius)
        floor = a[1] + s * ab[1]
        d = np.minimum(d, np.maximum(tube, floor - p[:, 1]))
    for c in layout.get("carves", ()):  # the rock brush, in order: carve adds air, fill adds rock
        ball = np.linalg.norm(p - np.array(c["center"]), axis=1) - c["radius"]
        d = np.maximum(d, -ball) if c["fill"] else np.minimum(d, ball)
    return d


def _split_cases(corners) -> np.ndarray:
    """For each of the 256 air/rock patterns of a cell: True when its air or its rock corners are in two or more
    pieces (joined only through an edge or a point). Surface nets gives such a cell an edge of four faces."""
    bad = np.zeros(256, bool)
    near = [[j for j in range(8) if sum(a != b for a, b in zip(corners[i], corners[j])) == 1] for i in range(8)]
    for case in range(256):
        for side in (True, False):
            todo = {i for i in range(8) if bool(case >> i & 1) == side}
            pieces = 0
            while todo:
                pieces += 1
                stack = [todo.pop()]
                while stack:
                    for j in near[stack.pop()]:
                        if j in todo:
                            todo.discard(j)
                            stack.append(j)
            bad[case] |= pieces > 1
    return bad


def _open_pinches(f: np.ndarray, corners, step: float) -> int:
    """Make every cell with split air or rock into air (in place), until none is left: the cave widens by at most
    a voxel where two rock or air parts touch in a line or point, and the mesh stays a closed two-manifold."""
    bad = _split_cases(corners)
    nx, ny, nz = f.shape
    opened = 0
    for _ in range(64):
        neg = f < 0
        case = np.zeros((nx - 1, ny - 1, nz - 1), np.int64)
        for bit, (i, j, k) in enumerate(corners):
            case |= neg[i:nx - 1 + i, j:ny - 1 + j, k:nz - 1 + k].astype(np.int64) << bit
        cells = np.argwhere(bad[case])
        if not len(cells):
            return opened
        opened += len(cells)
        air = -0.3 * step  # clearly air: a value near zero would pull the cell vertices around it together
        for i, j, k in corners:
            sel = (cells[:, 0] + i, cells[:, 1] + j, cells[:, 2] + k)
            f[sel] = np.minimum(f[sel], air)
    raise CaveLayoutError("surface nets: pinched rock did not settle")


def surface_nets(field: np.ndarray, origin: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
    """Closed triangle mesh of the zero set of `field` (air < 0); faces look towards the air."""
    f = np.pad(field, 1, constant_values=max(1.0, float(np.abs(field).max())))  # rock all around: closed
    origin = np.asarray(origin, np.float64) - step
    nx, ny, nz = f.shape
    corners = [(i, j, k) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    _open_pinches(f, corners, step)
    neg = f < 0
    cell_neg = np.stack([neg[i:nx - 1 + i, j:ny - 1 + j, k:nz - 1 + k] for i, j, k in corners])
    active = cell_neg.any(0) & ~cell_neg.all(0)
    index = np.full(active.shape, -1, np.int64)
    cells = np.argwhere(active)
    index[tuple(cells.T)] = np.arange(len(cells))
    # Vertex of a cell: mean of the crossings on its edges.
    total, count = np.zeros((len(cells), 3)), np.zeros(len(cells))
    for axis in range(3):
        for a in (0, 1):
            for b in (0, 1):
                off0 = [0, 0, 0]
                o1, o2 = [ax for ax in range(3) if ax != axis]
                off0[o1], off0[o2] = a, b
                off1 = list(off0)
                off1[axis] = 1
                v0 = f[cells[:, 0] + off0[0], cells[:, 1] + off0[1], cells[:, 2] + off0[2]]
                v1 = f[cells[:, 0] + off1[0], cells[:, 1] + off1[1], cells[:, 2] + off1[2]]
                cross = (v0 < 0) != (v1 < 0)
                t = np.where(cross, v0 / np.where(cross, v0 - v1, 1.0), 0.0)
                pos = cells + np.array(off0) + t[:, None] * (np.array(off1) - np.array(off0))
                total += np.where(cross[:, None], pos, 0.0)
                count += cross
    verts = origin + step * (total / count[:, None])
    faces = []
    for axis in range(3):
        o1, o2 = [ax for ax in range(3) if ax != axis]
        e = [0, 0, 0]
        e[axis] = 1
        lo = neg[:nx - e[0], :ny - e[1], :nz - e[2]]
        hi = neg[e[0]:, e[1]:, e[2]:]
        edges = np.argwhere(lo != hi)
        edges = edges[(edges[:, o1] >= 1) & (edges[:, o2] >= 1) & (edges[:, o1] < f.shape[o1] - 1) & (edges[:, o2] < f.shape[o2] - 1)]
        quad = []
        for d1, d2 in ((-1, -1), (0, -1), (0, 0), (-1, 0)):
            c = edges.copy()
            c[:, o1] += d1
            c[:, o2] += d2
            quad.append(index[tuple(c.T)])
        quad = np.stack(quad, 1)
        if (quad < 0).any():
            raise CaveLayoutError("surface nets: an edge crossing without its four cells")
        air_up = lo[tuple(edges.T)] == 0  # rock at the low end: the air is towards +axis
        want = np.zeros((len(edges), 3))
        want[:, axis] = np.where(air_up, 1.0, -1.0)
        p = verts[quad]
        normal = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
        flip = (normal * want).sum(1) < 0
        quad[flip] = quad[flip][:, ::-1]
        p = verts[quad]
        short = np.linalg.norm(p[:, 0] - p[:, 2], axis=1) <= np.linalg.norm(p[:, 1] - p[:, 3], axis=1)
        # A diagonal whose triangle has no area would leave a crack when it is dropped: split the other way.
        area02 = np.minimum(_area(p[:, 0], p[:, 1], p[:, 2]), _area(p[:, 0], p[:, 2], p[:, 3]))
        area13 = np.minimum(_area(p[:, 0], p[:, 1], p[:, 3]), _area(p[:, 1], p[:, 2], p[:, 3]))
        short = np.where(area02 <= DEGENERATE, False, np.where(area13 <= DEGENERATE, True, short))
        tri = np.where(short[:, None, None],
                       np.stack([quad[:, [0, 1, 2]], quad[:, [0, 2, 3]]], 1),
                       np.stack([quad[:, [0, 1, 3]], quad[:, [1, 2, 3]]], 1))
        faces.append(tri.reshape(-1, 3))
    faces = np.concatenate(faces)
    # Collapse short edges; where a collapse joins two close sheets of rock (an edge of four faces), keep those
    # vertices apart and collapse again.
    kept = np.zeros(len(verts), bool)
    for _ in range(16):
        v2, f2, group = _collapse_short_edges(verts, faces, WELD_M, kept)
        e = np.sort(np.concatenate([f2[:, [0, 1]], f2[:, [1, 2]], f2[:, [2, 0]]]), 1)
        u, counts = np.unique(e, axis=0, return_counts=True)
        bad = np.isin(group, u[counts != 2].ravel())
        if not bad.any() or kept[bad].all():
            break
        kept |= bad
    verts, faces = v2, f2
    a, b, c = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    keep = _area(a, b, c) > DEGENERATE
    return verts, faces[keep]


DEGENERATE = 1e-6
# Edges shorter than this collapse. Native collision matching (native_field_mad_rebuild, 0.1 m radius, 1 cm margin)
# refuses two FMB vertices a few millimetres apart, and surface nets makes such pairs at creases and pinches.
WELD_M = 0.06


def _collapse_short_edges(verts: np.ndarray, faces: np.ndarray, limit: float, kept: np.ndarray):
    """Each group of vertices joined by edges shorter than `limit` (none of them `kept`) becomes one vertex at their
    mean; faces that lose a corner go. Returns (vertices, faces, new index of each old vertex)."""
    if not len(faces):
        return verts, faces, np.arange(len(verts))
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    short = edges[(np.linalg.norm(verts[edges[:, 0]] - verts[edges[:, 1]], axis=1) < limit)
                  & ~kept[edges[:, 0]] & ~kept[edges[:, 1]]]
    label = np.arange(len(verts))
    while len(short):
        low = np.minimum(label[short[:, 0]], label[short[:, 1]])
        before = label.copy()
        np.minimum.at(label, short[:, 0], low)
        np.minimum.at(label, short[:, 1], low)
        label = label[label]
        if np.array_equal(label, before):
            break
    groups, inverse = np.unique(label, return_inverse=True)
    sums = np.zeros((len(groups), 3))
    np.add.at(sums, inverse, verts)
    verts = sums / np.bincount(inverse, minlength=len(groups))[:, None]
    faces = inverse[faces]
    return verts, faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])], inverse


def _area(a, b, c) -> np.ndarray:
    return np.linalg.norm(np.cross(b - a, c - a), axis=1)


GRID_SHIFT = 0.371


def build_cave_mesh(layout: dict | None = None) -> tuple[np.ndarray, np.ndarray, dict]:
    """(vertices, faces, report) of a normalized layout; faces look into the cave."""
    doc = normalize_layout(layout)
    step = doc["voxel_m"]
    lo, hi = _bounds(doc["halls"], doc["tunnels"], doc.get("carves", ()), doc.get("waves_m", 0.0))
    lo = lo - GRID_SHIFT * step  # floors never fall exactly on a sample (a zero there makes vertices meet)
    shape = np.ceil((hi - lo) / step).astype(int) + 1
    axes = [lo[i] + step * np.arange(shape[i]) for i in range(3)]
    grid = np.stack(np.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)
    field = air_distance(grid, doc).reshape(shape)
    if not (field < 0).any():
        raise CaveLayoutError("no air is left in the cave (filled up)")
    verts, faces = surface_nets(field, lo, step)
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), 1)
    _u, counts = np.unique(edges, axis=0, return_counts=True)
    a, b, c = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    volume = float((np.cross(a, b) * c).sum() / 6.0)
    report = {"layout": doc, "vertices": int(len(verts)), "triangles": int(len(faces)),
              "open_or_nonmanifold_edges": int((counts != 2).sum()),
              "signed_volume_m3": round(volume, 1), "faces_look_inwards": volume < 0,
              "bounds": [verts.min(0).round(3).tolist(), verts.max(0).round(3).tolist()] if len(faces) else None}
    return verts, faces, report
