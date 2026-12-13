"""NB-8.2: the collision of a native map as world triangles, for building NAV again where a copy was edited.

Measured on game maps:
- every `bodyCinfoWithAttachment` of a MAD stands at the origin (position 0, rotation 0,0,0,1);
- a body belongs to a model by the prefix of its name, `<model>.<piece>`; the prefixes of a part are the `.hkt` names
  of its MAPO slot, and each slot carries the part's offset and turn inside the model (`placement_parts`; multi-part
  `.mosb` buildings repeat one storey per floor); terrain (`.fmep`) has the body of its FMB stem;
- the world is the triangles of these bodies turned by the placement (`native_object_nav.matrix`) and moved to it;
  the NAV of the game lies on it (median vertical distance 2-4 mm; 98-99.97% of NAV vertices within 0.5 m on
  HEIGEN507, BASE502, 2000MCITY);
- trees (`.trb`) have no bodies; the NAV does not know them either.

Shapes: compressed mesh (`native_field_mad_rebuild._Shape`, read-only mode), compound (children with rotation,
translation and scale), convex, box and cylinder (the hull of their stored vertices; a cylinder stores 128 of its
surface; the small convex radius at +8 is left out), sphere (its one stored vertex with the radius at +8, as a coarse
mesh; counted).
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

import native_field_mad_rebuild as mr
import native_foreign_models as nfm
import native_map_fork_build as fork
import native_object_nav as onav



class MapCollisionError(ValueError):
    pass


def _hull(points: np.ndarray) -> np.ndarray:
    """Triangles (n, 3, 3) of the convex hull of a few points, facing out, each face plane triangulated once.

    Brute force over point triples finds the face planes; the points on a plane are ordered round it and fanned.
    Convex shapes are small (a cylinder stores 128 points)."""
    v = np.unique(np.round(np.asarray(points, float), 5), axis=0)
    if len(v) < 4:
        return np.zeros((0, 3, 3))
    if len(v) > 256:
        raise MapCollisionError(f"convex shape with {len(v)} vertices")
    scale = max(float(np.ptp(v, 0).max()), 1e-9)
    tol = 1e-5 * scale
    planes: dict = {}
    n = len(v)
    for i in range(n):
        for j in range(i + 1, n):
            ks = np.arange(j + 1, n)
            if not len(ks):
                continue
            normals = np.cross(v[j] - v[i], v[ks] - v[i])
            size = np.linalg.norm(normals, axis=1)
            good = size > 1e-9 * scale * scale
            normals = normals[good] / size[good, None]
            if not len(normals):
                continue
            d = (v - v[i]) @ normals.T                                   # (points, candidates)
            below, above = (d <= tol).all(0), (d >= -tol).all(0)
            for normal, flip in zip(normals[below | above], above[below | above] & ~below[below | above]):
                out_normal = -normal if flip else normal                 # all points are behind an outer face
                offset = float(out_normal @ v[i])
                key = tuple(np.round(out_normal, 4)) + (round(offset / scale, 4),)
                planes.setdefault(key, out_normal)
    tris = []
    for out_normal in planes.values():
        on = v[np.abs(v @ out_normal - (v @ out_normal).max()) <= tol]
        if len(on) < 3:
            continue
        mid = on.mean(0)
        e1 = on[0] - mid if np.linalg.norm(on[0] - mid) > 1e-12 else on[1] - mid
        e1 = e1 / np.linalg.norm(e1)
        e2 = np.cross(out_normal, e1)
        ring = on[np.argsort(np.arctan2((on - mid) @ e2, (on - mid) @ e1))]  # counter-clockwise seen from outside
        for k in range(1, len(ring) - 1):
            t = (ring[0], ring[k], ring[k + 1])
            if np.linalg.norm(np.cross(t[1] - t[0], t[2] - t[0])) > 1e-12:
                tris.append(t)
    return np.array(tris, float).reshape(-1, 3, 3)


def _sphere(radius: float, rings: int = 6, segments: int = 12) -> np.ndarray:
    tris = []
    for r in range(rings):
        a0, a1 = math.pi * r / rings, math.pi * (r + 1) / rings
        for s in range(segments):
            b0, b1 = 2 * math.pi * s / segments, 2 * math.pi * (s + 1) / segments
            p = [(radius * math.sin(a) * math.cos(b), radius * math.cos(a), radius * math.sin(a) * math.sin(b))
                 for a, b in ((a0, b0), (a1, b0), (a1, b1), (a0, b1))]
            tris += [(p[0], p[1], p[2]), (p[0], p[2], p[3])]
    return np.array(tris, float)


class MapCollision:
    """Bodies of one MAD, by name prefix, and the triangles of their shapes (cached per shape)."""

    def __init__(self, mad_bytes: bytes):
        self.mad = mr._Mad(mad_bytes)
        self.bodies: dict[str, list[int]] = defaultdict(list)
        self.stats: Counter = Counter()
        self._cache: dict[int, np.ndarray] = {}
        self._radius: dict[int, float] = {}
        self._reach: dict[int, float] = {}
        m = self.mad
        for row in m.body_rows():
            name_item = m.u32(row + 20)
            if not name_item:
                continue
            at, n = m.item(name_item, "char")
            name = bytes(m.d[at:at + n]).split(b"\0")[0].decode("ascii", "replace").lower()
            if not np.allclose(m.floats(row + 32, 3) + m.floats(row + 64, 4), (0, 0, 0, 0, 0, 0, 1), atol=1e-4):
                self.stats["body not at the origin"] += 1  # not seen on game maps; such a body is still placed as stored
            self.bodies[name.split(".")[0]].append(m.u32(row))

    def reach(self, item: int) -> float:
        """At least `radius(item)`, read from the stored points without building triangles (a convex hull per shape was
        most of the time of `world_triangles`, which asks this of every body of the map to leave out the far ones)."""
        if item not in self._reach:
            m = self.mad
            kind = m.items[item].typ.name if 0 < item < len(m.items) and m.items[item].typ is not None else None
            at = m.base + m.items[item].offset if kind else 0
            if kind in ("hknpConvexShape", "hknpBoxShape", "hknpConvexPolytopeShape", "hknpCylinderShape"):
                o, c = m.item(m.u32(at + 24), "hkFloat3")
                pts = np.frombuffer(bytes(m.d[o:o + 12 * c]), "<f4").reshape(-1, 3).astype(float)
                value = float(np.linalg.norm(pts, axis=1).max()) + 1e-3 if len(pts) else 0.0
            elif kind == "hknpCompoundShape":
                o, c = m.item(m.u32(at + 28), "hkFreeListArrayElement")
                value = 0.0
                for k in range(c):
                    move, scale, child = np.array(m.floats(o + 64 * k + 16, 3)), np.array(m.floats(o + 64 * k + 32, 3)), m.u32(o + 64 * k + 48)
                    if 0 < child < len(m.items):
                        value = max(value, float(np.linalg.norm(move)) + float(np.abs(scale).max()) * self.reach(child) + 1e-3)
            elif kind == "hknpSphereShape":
                radius = m.floats(at + 8, 1)[0]
                o, c = m.item(m.u32(at + 24), "hkFloat3")
                centres = np.frombuffer(bytes(m.d[o:o + 12 * c]), "<f4").reshape(-1, 3).astype(float)
                value = float(np.linalg.norm(centres, axis=1).max()) + abs(radius) + 1e-3 if len(centres) else 0.0
            else:
                value = self.radius(item)
            self._reach[item] = value
        return self._reach[item]

    def radius(self, item: int) -> float:
        """Distance from the body origin to the farthest point of a shape."""
        if item not in self._radius:
            tris = self.shape(item)
            self._radius[item] = float(np.linalg.norm(tris.reshape(-1, 3), axis=1).max()) if len(tris) else 0.0
        return self._radius[item]

    def shape(self, item: int) -> np.ndarray:
        """Triangles (n, 3, 3) of a shape in body space."""
        if item in self._cache:
            return self._cache[item]
        m = self.mad
        if not 0 < item < len(m.items) or m.items[item].typ is None:
            raise MapCollisionError(f"MAD item {item} is not a shape")
        kind = m.items[item].typ.name
        at = m.base + m.items[item].offset
        if kind == "hknpCompressedMeshShape":
            s = mr._Shape(m, item, read_only=True)
            self.stats["rows that are not triangles"] += s.skipped
            self.stats["compressed mesh children not read"] += s.children
            tris = np.array([[s.vertices[h] for h in hs] for _key, hs in s.triangles()], float).reshape(-1, 3, 3)
        elif kind in ("hknpConvexShape", "hknpBoxShape", "hknpConvexPolytopeShape", "hknpCylinderShape"):
            o, c = m.item(m.u32(at + 24), "hkFloat3")
            tris = _hull(np.frombuffer(bytes(m.d[o:o + 12 * c]), "<f4").reshape(-1, 3).astype(float))
        elif kind == "hknpCompoundShape":
            o, c = m.item(m.u32(at + 28), "hkFreeListArrayElement")
            parts = []
            for k in range(c):
                x, y, z, w = m.floats(o + 64 * k, 4)
                move, scale, child = np.array(m.floats(o + 64 * k + 16, 3)), np.array(m.floats(o + 64 * k + 32, 3)), m.u32(o + 64 * k + 48)
                if not 0 < child < len(m.items):
                    continue  # a free slot of the list
                parts.append((self.shape(child) * scale) @ _quat(x, y, z, w).T + move)
            tris = np.concatenate(parts) if parts else np.zeros((0, 3, 3))
        elif kind == "hknpSphereShape":
            radius = m.floats(at + 8, 1)[0]
            o, c = m.item(m.u32(at + 24), "hkFloat3")
            centres = np.frombuffer(bytes(m.d[o:o + 12 * c]), "<f4").reshape(-1, 3).astype(float)
            tris = np.concatenate([_sphere(radius) + c3 for c3 in centres]) if len(centres) else np.zeros((0, 3, 3))
            self.stats["sphere approximated"] += 1
        else:
            self.stats["shape not read: " + kind] += 1
            tris = np.zeros((0, 3, 3))
        self._cache[item] = tris
        return tris


def _quat(x: float, y: float, z: float, w: float) -> np.ndarray:
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def _slot_floats(v, n: int):
    return np.frombuffer(v[:4 * n], "<f4").astype(float) if isinstance(v, bytes) and len(v) >= 4 * n else None


def placement_parts(donor: "nfm.DonorMap", placements: list, indices=None) -> list[list]:
    """Per placement, its parts: (body name prefixes, turn 3x3, move 3) in placement space.

    A model of several parts (`.mosb`: storeys, railings, signs) keeps one MAPO slot per part; the slot's 12-byte side
    row (+12) is the part's offset and its 16-byte side row (+8) a quaternion x, y, z, w (none: no turn). The same
    storey is listed once per floor. Terrain (`.fmep`) is one part named by its FMB stem. Empty list: no collision.
    `indices`: only these placements are read; the others get an empty list."""
    out = [[] for _ in placements]
    for i in range(len(placements)) if indices is None else indices:
        p = placements[i]
        name = str(p["asset_name"]).lower()
        if name.endswith(".fmep"):
            out[i] = [({Path(name).stem}, np.eye(3), np.zeros(3))]
            continue
        try:
            obj = nfm.take_object(donor, i)
        except nfm.ForeignModelError:
            continue
        parts = []
        for slot in obj["slots"]:
            names = {s[:-4].lower() for s in (slot[o] for o in (4, 20, 24, 32, 40, 48))
                     if isinstance(s, str) and s.lower().endswith(".hkt")}
            if not names:
                continue
            move = _slot_floats(slot[12], 3)
            quat = _slot_floats(slot[8], 4)
            parts.append((names, _quat(*quat) if quat is not None else np.eye(3),
                          move if move is not None else np.zeros(3)))
        out[i] = parts
    return out


def _donor(mac: bytes) -> "nfm.DonorMap":
    mapb, mapo = nfm.mac_tables(mac)
    return nfm.DonorMap(mapb, nfm.game_layout(mapo))  # a map of the map tools has its MAPO in another order


def _read_placements(mac: bytes, collision, only) -> tuple[list, list]:
    """Placements of `mac` and the parts of those in `only` (all: None). Kept on `collision`: a rebuild asks for the
    same map several times (moved objects, then the collision of each NAV world's areas), and reading every model's
    parts was a fifth of its time."""
    cache = collision.__dict__.setdefault("_mac_parts", {})
    entry = cache.get(mac)
    if entry is None:
        placements = fork._placements(mac)
        entry = cache[mac] = (placements, _donor(mac), [None] * len(placements))
    placements, donor, every = entry
    want = range(len(placements)) if only is None else sorted(i for i in only if 0 <= i < len(placements))
    need = [i for i in want if every[i] is None]
    if need:
        got = placement_parts(donor, placements, need)
        for i in need:
            every[i] = got[i]
    return placements, every


def _upside_down(tris: np.ndarray) -> bool:
    """A terrain whose faces nearly all look down. The game's own fields look up (IG_HEIGEN507: 2 040 200 of 2 040 200);
    the MAD of a new map (Backend per-leaf field collision) stores the same ground wound the other way (IG_NEWMAP01:
    294 912 of 294 912 down), and the NAV built again found no ground on it. Caves (both ways) stay as they are."""
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    size = np.linalg.norm(n, axis=1)
    ny = n[size > 1e-12, 1] / size[size > 1e-12]
    return len(ny) > 0 and float((ny < -0.7).mean()) > 0.95


def world_triangles(mac: bytes, mad: bytes, box=None, only=None, collision: MapCollision | None = None) -> dict:
    """Triangles of the whole map collision (or of the placements reaching into `box` = (x0, z0, x1, z1), or of the
    placement indices in `only`).

    Returns {"triangles": (n, 3, 3) float, "owner": (n,) placement index, "stats": {...}}. Deleted objects (moved far
    below by the editor, y < -1900) are left out. `collision`: the MapCollision of `mad`, when already read."""
    collision = collision or MapCollision(mad)
    placements, every = _read_placements(mac, collision, only)
    parts, owners = [], []
    missing = Counter()
    flipped = 0
    for i, (p, pieces) in enumerate(zip(placements, every)):
        if float(p["position"][1]) < onav.DELETED_Y or (only is not None and i not in only):
            continue
        if box is not None and pieces:  # far from the box whatever its turn: not turned at all
            reach = max((float(np.linalg.norm(move)) + collision.reach(s) for names, _turn, move in pieces
                         for name in sorted(names) for s in collision.bodies.get(name, ())), default=0.0)
            x, z = float(p["position"][0]), float(p["position"][2])
            if x + reach < box[0] or x - reach > box[2] or z + reach < box[1] or z - reach > box[3]:
                continue
        local = [collision.shape(s) @ turn.T + move
                 for names, turn, move in pieces for name in sorted(names) for s in collision.bodies.get(name, ())]
        if not local:
            missing[Path(str(p["asset_name"])).suffix.lower() or "?"] += 1
            continue
        local = np.concatenate(local)
        if not len(local):
            continue
        world = local @ onav.matrix(p["rotation_deg"]).T + np.asarray(p["position"], float)
        if str(p["asset_name"]).lower().endswith(".fmep") and _upside_down(world):
            world = world[:, ::-1]
            flipped += 1
        if box is not None:
            lo, hi = world[:, :, [0, 2]].min((0, 1)), world[:, :, [0, 2]].max((0, 1))
            if hi[0] < box[0] or lo[0] > box[2] or hi[1] < box[1] or lo[1] > box[3]:
                continue
        parts.append(world)
        owners.append(np.full(len(world), i, np.int64))
    tris = np.concatenate(parts) if parts else np.zeros((0, 3, 3))
    owner = np.concatenate(owners) if owners else np.zeros(0, np.int64)
    stats = dict(collision.stats)
    stats["placements without collision"] = dict(missing)
    stats["terrain turned face up"] = flipped
    return {"triangles": tris, "owner": owner, "stats": stats}


def vertical_gaps(triangles: np.ndarray, points: np.ndarray, cell: float = 8.0) -> np.ndarray:
    """For each point, the vertical distance to the nearest collision triangle straight above or below it (inf: none).

    Used to check a NAV against the collision it stands on: the game NAV is within 0.5 m of `world_triangles` for
    98.5-100% of its vertices on HEIGEN507, BASE502, 2000MCITY and NW_DANTI01."""
    W = np.asarray(triangles, float).reshape(-1, 3, 3)
    pts = np.asarray(points, float).reshape(-1, 3)
    out = np.full(len(pts), np.inf)
    if not len(W) or not len(pts):
        return out
    A, B, C = W[:, 0], W[:, 1], W[:, 2]
    lo, hi = np.minimum(np.minimum(A, B), C), np.maximum(np.maximum(A, B), C)
    cells = defaultdict(list)
    for k, q in enumerate(pts):
        cells[(int(q[0] // cell), int(q[2] // cell))].append(k)
    grid = defaultdict(list)
    x0, x1 = np.floor(lo[:, 0] / cell).astype(int), np.floor(hi[:, 0] / cell).astype(int)
    z0, z1 = np.floor(lo[:, 2] / cell).astype(int), np.floor(hi[:, 2] / cell).astype(int)
    for t in range(len(W)):
        for x in range(x0[t], x1[t] + 1):
            for z in range(z0[t], z1[t] + 1):
                if (x, z) in cells:
                    grid[(x, z)].append(t)
    for key, ks in cells.items():
        cand = np.array(grid.get(key, ()), int)
        if not len(cand):
            continue
        a, v0, v1 = A[cand], C[cand] - A[cand], B[cand] - A[cand]
        den = v0[:, 0] * v1[:, 2] - v1[:, 0] * v0[:, 2]
        ok = np.abs(den) > 1e-12
        den = np.where(ok, den, 1)
        for k in ks:
            px, pz = pts[k, 0] - a[:, 0], pts[k, 2] - a[:, 2]
            u = (px * v1[:, 2] - v1[:, 0] * pz) / den
            v = (v0[:, 0] * pz - px * v0[:, 2]) / den
            inside = ok & (u >= -1e-4) & (v >= -1e-4) & (u + v <= 1 + 1e-4)
            if inside.any():
                y = a[inside, 1] + u[inside] * v0[inside, 1] + v[inside] * v1[inside, 1]
                out[k] = float(np.min(np.abs(y - pts[k, 1])))
    return out
