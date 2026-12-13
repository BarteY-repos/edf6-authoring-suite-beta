"""NB-8: the NAV of a map copy knows the objects that were deleted, moved, copied or added from other maps.

The navmesh is not baked again. Faces (`native_field_nav`) point at a row (field0, field1, field2) of table C of the
NVMD; field1 names the object the face lies under (free once it is destroyed, and always free for characters whose
threshold reaches its B.float), field0 the object the face lies on (closed once it is destroyed), field2 the ground.

- deleted or moved object: faces under it become plain ground; faces on it (tall objects, HUMAN) are closed, because
  nothing is there any more. The hole under a tall object in the HUMAN navmesh is not filled.
- moved, copied or added object: its footprint is cut out of the ground and gets (0, its B, field2 of the ground).

Measured on all 100 pairs of files of the game (docs/evidence/object_nav_2026-12-01):
- the footprint is the outline of the part of the collision that stands near the ground, without a margin (boxes agree
  to 3 cm; a lamp post with an arm has the outline of the post) and turns with the object. It is the same for all
  placements of a model (BIG: 95-100% overlap), so it is copied from a placement and never made from the collision;
- tall objects (state 1) have a hole instead in the HUMAN navmesh; its edge is the BIG footprint, without a margin;
- B.float is the top of the collision of the placement. Placements of one name differ when they are built of
  different parts (storeys); with the same parts 297 of 298 are equal. So B is copied from the donor placement;
- B.float of an object is the same in both worlds (23711 of 23735).
"""
from __future__ import annotations

import math
import struct
from collections import Counter, defaultdict

import numpy as np

import native_field_nav as nav

from nvmd_source_only import HEADER, V6, canonicalize_section_c, validate_layout  # noqa: E402  (path set by native_field_nav)

WORLDS = ("NAVMESH", "NAVMESH_H")          # big enemies, people
DELETED_Y = -1900.0                        # the editor puts deleted objects at -2000
FREE = 0xFFFF                              # A: the object is not in the NAV
NEVER = 1.0e6                              # B.float no character reaches
TILT = math.cos(math.radians(3.0))         # two rotations with less tilt between them have the same footprint
LAYER = 2.5                                # m between the base of an object and the NAV it stands on
TOP = 10.0                                 # m above the origin: faces on a rock, not on a bridge
POST = 0.2                                 # m
SNAP = 0.02
LEAST = 0.002                              # m2
SAME_FLOAT = 0.02


class ObjectNavError(nav.FieldNavError):
    pass


class _Still:
    """Ground that does not move, for the writer of native_field_nav."""

    @staticmethod
    def change(*_args):
        return 0.0


STILL = _Still()


class Nvmd:
    def __init__(self, data: bytes):
        check = validate_layout(data, V6)
        if not check["pass"]:
            raise ObjectNavError("NVMD: " + "; ".join(check["errors"]))
        u = check["header"]
        self.a = list(struct.unpack_from(f"<{u[2]}H", data, u[4]))
        self.b = [struct.unpack_from("<If", data, u[6] + 8 * i) for i in range(u[5])]
        self.c = [struct.unpack_from("<3H", data, u[8] + 6 * i) for i in range(u[7])]
        self.d = data[u[9]:]
        if not self.c or self.c[0] != (FREE, FREE, FREE) or len(set(self.c)) != len(self.c) or not self.b:
            raise ObjectNavError("unsupported NVMD tables")
        if self.build() != data:
            raise ObjectNavError("the NVMD file cannot be written back unchanged")

    def build(self) -> bytes:
        if len(self.b) >= FREE or len(self.a) >= FREE:
            raise ObjectNavError("too many objects for the NVMD file")
        a = struct.pack(f"<{len(self.a)}H", *self.a)
        b = b"".join(struct.pack("<If", *row) for row in self.b)
        c = canonicalize_section_c(b"".join(struct.pack("<3H", *row) for row in self.c), len(self.c))
        at = [HEADER, HEADER + len(a), HEADER + len(a) + len(b), HEADER + len(a) + len(b) + len(c)]
        head = struct.pack("<11I", struct.unpack("<I", b"DMVN")[0], V6, len(self.a), max(0, len(self.a) - 1), at[0],
                           len(self.b), at[1], len(self.c), at[2], at[3], len(self.d) // 4)
        return head + a + b + c + self.d

    def of(self, index: int) -> int:
        """B of a placement, 0 when the NAV does not know it."""
        b = self.a[index] if index < len(self.a) else FREE
        return 0 if b == FREE or b >= len(self.b) else b


# ---------------------------------------------------------------- geometry


def matrix(deg) -> np.ndarray:
    """Rz(z) Ry(y) Rx(x), as edf6_map_rotation_math.h."""
    (sa, sb, sc), (ca, cb, cc) = (tuple(f(math.radians(float(v))) for v in deg) for f in (math.sin, math.cos))
    return np.array([[cb * cc, sa * sb * cc - ca * sc, ca * sb * cc + sa * sc],
                     [cb * sc, sa * sb * sc + ca * cc, ca * sb * sc - sa * cc],
                     [-sb, sa * cb, ca * cb]])


def turn(before, after):
    """2 x 2 matrix on (x, z) when the rotations differ by hardly more than a turn about Y, else None."""
    m = matrix(after) @ matrix(before).T
    if m[1, 1] < TILT:
        return None
    angle = math.atan2(m[0, 2] - m[2, 0], m[0, 0] + m[2, 2])
    return np.array([[math.cos(angle), math.sin(angle)], [-math.sin(angle), math.cos(angle)]])


def upright(deg) -> bool:
    return matrix(deg)[1, 1] > TILT


def area(p) -> float:
    x, z = p[:, 0], p[:, 1]
    # np.roll(v, -1) written out: the same numbers, without its overhead (a million calls in one NAV rebuild)
    xr, zr = np.concatenate((x[1:], x[:1])), np.concatenate((z[1:], z[:1]))
    return float(0.5 * (x * zr - z * xr).sum())


def hull(p: np.ndarray) -> np.ndarray:
    pts = sorted({(float(x), float(z)) for x, z in p})
    if len(pts) < 3:
        return np.array(pts)

    def half(rows):
        out = []
        for q in rows:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1]) -
                                    (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(q)
        return out[:-1]

    return np.array(half(pts) + half(pts[::-1]))


def _plain(p: np.ndarray) -> np.ndarray:
    """Without corners that hardly matter."""
    limit = min(0.05, 0.1 * math.sqrt(max(area(p), 0.0)))
    p = list(p)
    k = 0
    while len(p) > 3 and k < len(p):
        a, b, c = p[k - 1], p[k], p[(k + 1) % len(p)]
        length = math.hypot(*(c - a))
        off = abs((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / length if length > 1e-9 else 0.0
        if off < limit:
            p.pop(k)
            k = max(0, k - 1)
        else:
            k += 1
    return np.array(p)


def convex_pieces(polygons: list) -> list:
    """Few convex polygons (counterclockwise in x, z) that cover the same ground."""
    parts = []
    for p in polygons:
        if area(p) < 0:
            p = p[::-1]
        h = hull(p)
        if len(h) < 3 or area(h) < 1e-4:
            continue
        if area(h) <= 1.03 * area(p) + 0.01:
            parts.append(h)
            continue
        for k in range(1, len(p) - 1):  # not convex
            t = p[[0, k, k + 1]]
            if area(t) > 1e-4:
                parts.append(t)
    merged = True
    while merged and len(parts) > 1:
        merged = False
        whole = hull(np.concatenate(parts))
        if area(whole) <= 1.05 * sum(area(p) for p in parts):
            parts = [whole]
            break
        for i in range(len(parts)):
            for j in range(i + 1, len(parts)):
                a, b = parts[i], parts[j]
                if (a.min(0) > b.max(0) + 0.1).any() or (b.min(0) > a.max(0) + 0.1).any():
                    continue
                both = hull(np.concatenate([a, b]))
                if area(both) <= 1.02 * (area(a) + area(b)) + 0.005:
                    parts = [q for k, q in enumerate(parts) if k not in (i, j)] + [both]
                    merged = True
                    break
            if merged:
                break
    out = []
    for p in (_plain(p) for p in parts):
        if len(p) < 3 or area(p) <= 1e-4:
            continue
        size = np.ptp(p, axis=0)
        if size.max() < POST:  # posts: the game has squares of about this size
            p = p.mean(0) + np.array([(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)]) * POST
        out.append(p)
    return out


def clip(polygon: np.ndarray, piece: np.ndarray) -> np.ndarray:
    """Part of a polygon inside a convex counterclockwise one."""
    out = polygon
    for a, b in zip(piece, np.roll(piece, -1, axis=0)):
        if len(out) < 3:
            return out[:0]
        n = np.array([-(b[1] - a[1]), b[0] - a[0]])
        s = (out - a) @ n
        s2 = np.roll(s, -1)
        rows = []
        for p, q, u, v in zip(out, np.roll(out, -1, axis=0), s, s2):
            if u >= 0:
                rows.append(p)
            if (u > 0 > v) or (u < 0 < v):
                rows.append(p + (q - p) * (u / (u - v)))
        out = np.array(rows).reshape(-1, 2)
    return out


# ---------------------------------------------------------------- one world of one map


class World:
    def __init__(self, hkt: bytes, nvmd: bytes):
        self.hkt, self.nvmd_bytes = hkt, nvmd
        self.nvmd = Nvmd(nvmd)
        self.file = f = nav._File(hkt)
        table = f.u32(f.at(1))
        refs = [f.u32(f.at(table) + 12 * k + 8) for k in range(f.items[table][2])]
        if len(refs) % 3:
            raise ObjectNavError("unsupported navmesh root")
        self.tiles = [nav._Tile(f, k, refs[3 * k], refs[3 * k + 1]) for k in range(len(refs) // 3)]
        self.seams = nav._read_seams(f, self.tiles)
        self.tile_of, self.rows_of = {}, {}
        self.under, self.on = defaultdict(list), defaultdict(list)
        rows = self.nvmd.c
        for tile in self.tiles:
            for face in tile.faces:
                if face.data >= len(rows):
                    raise ObjectNavError("a navmesh face names no NVMD row")
                row = rows[face.data]
                self.rows_of[face] = row
                self.tile_of[face] = tile
                if row[1]:
                    self.under[row[1]].append(face)
                if row[0]:
                    self.on[row[0]].append(face)
        self._boxes = None
        self._halves = defaultdict(list)
        self.cuts = 0

    def polygon(self, face) -> np.ndarray:
        xyz = self.tile_of[face].xyz
        return np.array([xyz[e.a] for e in face.edges])

    def neighbours(self, face):
        for e in face.edges:
            o = e.twin if e.twin is not None else e.other
            if o is not None:
                yield o.face
            for row in e.rows:
                o = row.edges[1] if row.edges[0] is e else row.edges[0]
                if o is not None:
                    yield o.face

    def near(self, lo, hi) -> list:
        """Faces whose box meets a box in x, z."""
        if self._boxes is None:
            self._order = [face for tile in self.tiles for face in tile.faces]
            rows = np.zeros((len(self._order), 4))
            n = 0
            for tile in self.tiles:
                heads, edges = tile.file.array(tile.faces_item, nav.FACE), tile.file.array(tile.edges_item, nav.EDGE)
                if len(heads) != len(tile.faces):
                    raise ObjectNavError("boxes of cut faces")
                xz = tile.vertices[edges["a"]][:, [0, 2]].astype(float)
                rows[n:n + len(heads), :2] = np.minimum.reduceat(xz, heads["start"])
                rows[n:n + len(heads), 2:] = np.maximum.reduceat(xz, heads["start"])
                n += len(heads)
            self._boxes = rows
        b = self._boxes
        hit = np.nonzero((b[:, 0] <= hi[0]) & (b[:, 2] >= lo[0]) & (b[:, 1] <= hi[1]) & (b[:, 3] >= lo[1]))[0]
        out, todo = [], [self._order[i] for i in hit]
        while todo:
            face = todo.pop()
            out.append(face)
            todo += self._halves.get(face, ())
        return out

    def footprint(self, b: int) -> tuple[list, float, bool]:
        """(polygons in x, z, height of the faces, whole?) of the ground under an object."""
        polys, heights, whole = [], [], True
        for face in self.under.get(b, ()):
            p = self.polygon(face)
            polys.append(p[:, [0, 2]])
            heights.append(float(p[:, 1].mean()))
            for e in face.edges:
                o = e.twin if e.twin is not None else e.other
                if o is None and e.rows:
                    o = e.rows[0].edges[1] if e.rows[0].edges[0] is e else e.rows[0].edges[0]
                if o is None or self.rows_of[o.face][1] not in (0, b):
                    whole = False
        return polys, float(np.median(heights)) if heights else 0.0, whole

    # -- edits ---------------------------------------------------------------------------------------

    def free(self, b: int) -> int:
        """The ground under the object is plain ground again."""
        faces = self.under.pop(b, [])
        for face in faces:
            f0, _f1, f2 = self.rows_of[face]
            self.rows_of[face] = (f0, 0, f2)
        return len(faces)

    def never(self) -> int:
        """A B no object owns and no character passes."""
        if not getattr(self, "_never", 0):
            self._never = next((i for i, row in enumerate(self.nvmd.b) if i and row[1] == NEVER), 0)
            if not self._never:
                self.nvmd.b.append((2, NEVER))
                self._never = len(self.nvmd.b) - 1
        return self._never

    def close(self, b: int) -> int:
        """Nothing stands where the faces on the object are."""
        faces = self.on.pop(b, [])
        for face in faces:
            self.rows_of[face] = (0, self.never(), self.rows_of[face][2])
        return len(faces)

    def own(self, index: int, row) -> int:
        """A new B for a placement."""
        a = self.nvmd.a
        a.extend([FREE] * (index + 1 - len(a)))
        self.nvmd.b.append(row)
        a[index] = len(self.nvmd.b) - 1
        return a[index]

    def select(self, pieces: list, base: float) -> tuple[list, float]:
        """Faces of the layer the object stands on, with the area of the footprint on them."""
        pts = np.concatenate(pieces)
        lo, hi = pts.min(0), pts.max(0)
        reach = LAYER + 0.6 * float(np.linalg.norm(hi - lo)) / 2
        found, seeds = {}, []
        for face in self.near(lo, hi):
            row = self.rows_of[face]
            if FREE in row[:2]:
                continue
            p = self.polygon(face)
            low, high = p[:, 1].min(), p[:, 1].max()
            if low > base + reach or high < base - reach:
                continue
            flat = p[:, [0, 2]]
            flat = flat if area(flat) >= 0 else flat[::-1]
            shared, middle = 0.0, np.zeros(2)
            for piece in pieces:
                c = clip(flat, piece)
                if len(c) >= 3 and (s := area(c)) > 1e-4:
                    shared += s
                    middle = middle + c.mean(0) * s
            if shared <= 1e-4:
                continue
            x, z = middle / shared
            plane, *_ = np.linalg.lstsq(np.column_stack([p[:, 0] - x, p[:, 2] - z, np.ones(len(p))]), p[:, 1], rcond=None)
            y = float(min(max(plane[2], low), high))
            if abs(y - base) > reach:
                continue
            found[face] = shared
            if abs(y - base) <= LAYER:
                seeds.append(face)
        taken, todo = set(seeds), list(seeds)
        while todo:
            for other in self.neighbours(todo.pop()):
                if other in found and other not in taken:
                    taken.add(other)
                    todo.append(other)
        return [face for face in found if face in taken], sum(found[face] for face in taken)

    def block(self, pieces: list, base: float, b: int) -> dict:
        faces, wanted = self.select(pieces, base)
        never = getattr(self, "_never", 0)
        threshold = self.nvmd.b[b][1]
        got, marked, kept = 0.0, 0, 0
        for piece in pieces:
            inside_next = []
            for face in faces:
                inside, outside = self._carve(face, piece)
                inside_next += outside
                for part in inside:
                    p = self.polygon(part)[:, [0, 2]]
                    got += abs(area(p))
                    f0, f1, f2 = self.rows_of[part]
                    if f1 and (f1 == never or self.nvmd.b[f1][1] >= threshold):
                        kept += 1  # blocked already, for at least the same characters
                        continue
                    if f1:
                        self.under[f1].remove(part)
                    self.rows_of[part] = (f0, b, f2)
                    self.under[b].append(part)
                    marked += 1
            faces = inside_next
        return {"faces": marked, "kept": kept, "wanted": wanted, "got": got}

    def _halved(self, face, half):
        self.cuts += 1
        tile = self.tile_of[face]
        tile.changed = tile.cut = True
        self._halves[face].append(half)
        self.tile_of[half], self.rows_of[half] = tile, self.rows_of[face]
        f0, f1, _f2 = self.rows_of[face]
        for table, b in ((self.under, f1), (self.on, f0)):
            if b:
                table[b].append(half)
        return half

    def _chord(self, face):
        """Cut a face where no step and no border that must stay whole is in the way; returns the new half."""
        p = self.polygon(face)[:, [0, 2]]
        n = len(p)
        ends = [(k, p[k], True) for k in range(n)]
        for k, e in enumerate(face.edges):
            if not e.hard and len(e.rows) < 2 and (e.twin is None or not e.twin.hard):
                ends.append((k, (p[k] + p[(k + 1) % n]) / 2, False))
        choices = []
        for i in range(len(ends)):
            for j in range(i):
                (k, u, uc), (m, v, vc) = ends[i], ends[j]
                length = math.hypot(*(v - u))
                if length < 1.0 or (uc and vc and (k - m) % n in (1, n - 1)) or (uc != vc and ((k - m) % n in (0, 1) if vc else (m - k) % n in (0, 1))):
                    continue
                normal = np.array([-(v - u)[1], (v - u)[0]]) / length
                side = (p - u) @ normal
                for at, corner in ((k, uc), (m, vc)):
                    if corner:
                        side[at] = 0.0
                if sum(a * b < 0 for a, b in zip(side, np.roll(side, -1))) == 2 - uc - vc and (side == 0).sum() == uc + vc:
                    left = clip(p if area(p) > 0 else p[::-1], np.array([u, v, v + normal * 1e5, u + normal * 1e5]))
                    part = abs(area(left)) / max(abs(area(p)), 1e-9) if len(left) > 2 else 0.0
                    choices.append((abs(part - 0.5), side.tolist()))
        choices.sort(key=lambda c: c[0])
        for uneven, side in choices[:4]:
            if uneven > 0.45:
                break
            half = nav._cut_at(self.tile_of[face], face, side, STILL, SNAP, LEAST, True)
            if half is not None:
                return self._halved(face, half)
            if len(face.edges) != n:
                break  # a corner was added
        return None

    def _carve(self, face, piece, depth: int = 0) -> tuple[list, list]:
        tile = self.tile_of[face]
        inside, outside = face, []
        for a, b in zip(piece, np.roll(piece, -1, axis=0)):
            n = np.array([-(b[1] - a[1]), b[0] - a[0]])
            n = n / np.linalg.norm(n)
            p = self.polygon(inside)[:, [0, 2]]
            s = (p - a) @ n
            s[np.abs(s) < SNAP / 2] = 0.0
            if s.max() <= 0.0:
                return [], outside + [inside]
            if s.min() >= 0.0:
                continue
            half = nav._cut_at(tile, inside, s.tolist(), STILL, SNAP, LEAST, True)
            if half is None:  # a step, a border that must stay whole or a sliver: the greater part decides
                flat = p if area(p) >= 0 else p[::-1]
                inner = clip(flat, piece)
                shared, whole = area(inner) if len(inner) > 2 else 0.0, abs(area(p))
                if shared <= 1e-4:
                    return [], outside + [inside]
                if min(shared, whole - shared) > 0.05 and depth < 8:  # cut it elsewhere and try again
                    half = self._chord(inside)
                    if half is not None:
                        a1, b1 = self._carve(inside, piece, depth + 1)
                        a2, b2 = self._carve(half, piece, depth + 1)
                        return a1 + a2, outside + b1 + b2
                if shared < 0.5 * whole:
                    return [], outside + [inside]
                continue
            self._halved(inside, half)
            q = self.polygon(half)[:, [0, 2]]
            if float(((q - a) @ n).mean()) > float(((self.polygon(inside)[:, [0, 2]] - a) @ n).mean()):
                inside, half = half, inside
            outside.append(half)
        return [inside], outside

    def build(self) -> tuple[bytes, bytes]:
        rows = set(self.nvmd.c) | set(self.rows_of.values())
        self.nvmd.c = sorted(rows, key=lambda r: (r[2], r[1], r[0]), reverse=True)
        number = {row: i for i, row in enumerate(self.nvmd.c)}
        nav.clearance_for(self.tiles)
        for tile in self.tiles:
            old = [face.data for face in tile.faces]
            for face in tile.faces:
                face.data = number[self.rows_of[face]]
            if tile.cut:
                nav._write_tile(tile, STILL)
            elif old != [face.data for face in tile.faces]:
                self.file.put(tile.face_data, np.array([face.data for face in tile.faces], "<u4"))
        nav._write_seams(self.file, self.tiles, self.seams, STILL)
        nvmd = self.nvmd.build()
        if nvmd == self.nvmd_bytes and not self.file.new:
            return self.hkt, self.nvmd_bytes
        return self.file.build(), nvmd


class Map:
    """Both worlds of a map and its placements; `read(suffix)` gives a file."""

    def __init__(self, read, placements: list):
        self._read, self.placements, self._worlds = read, placements, {}
        self._names = None
        self._under: dict = {}  # (world, B) -> World.footprint(B); read before any edit (`fit` clears it)

    def world(self, name: str) -> World:
        if name not in self._worlds:
            self._worlds[name] = World(self._read(name + ".HKT"), self._read(name + ".NVMD"))
        return self._worlds[name]

    def same_model(self, index: int) -> list:
        if self._names is None:
            self._names = defaultdict(list)
            for i, p in enumerate(self.placements):
                self._names[str(p["asset_name"]).lower()].append(i)
        return self._names[str(self.placements[index]["asset_name"]).lower()]

    def entry(self, world: str, index: int):
        """B of a placement; of another placement of the model when all of them agree."""
        nvmd = self.world(world).nvmd
        b = nvmd.of(index)
        if b:
            return nvmd.b[b]
        rows = {nvmd.b[b] for b in (nvmd.of(i) for i in self.same_model(index) if upright(self.placements[i]["rotation_deg"])) if b}
        if rows and len({s for s, _f in rows}) == 1 and max(f for _s, f in rows) - min(f for _s, f in rows) <= SAME_FLOAT:
            return max(rows, key=lambda r: r[1])
        return None

    def known(self, world: str, index: int) -> bool:
        """Any placement of the model is in the NAV of its map. Roads, trees and the like never are."""
        nvmd = self.world(world).nvmd
        return any(nvmd.of(i) for i in self.same_model(index))

    def footprint(self, world: str, index: int, rotation, still=lambda x, z: False):
        """(pieces about the origin of the object, height above it, whole?) for a placement with `rotation`; None when the
        game has none that fits; "tilt" when only the tilt is in the way."""
        tilted = False
        for name in (world, *(w for w in WORLDS if w != world)):  # tall objects: a hole in the HUMAN navmesh
            try:
                here = self.world(name)
            except nav.FieldNavError:
                continue
            choices = []
            for i in [index] + [i for i in self.same_model(index) if i != index]:
                b = here.nvmd.of(i)
                if not b or not here.under.get(b):
                    continue
                m = turn(self.placements[i]["rotation_deg"], rotation)
                if m is None:
                    tilted = True
                    continue
                if (name, b) not in self._under:
                    self._under[(name, b)] = here.footprint(b)
                polys, y, whole = self._under[(name, b)]
                at = np.array(self.placements[i]["position"], float)
                pieces = [(p - at[[0, 2]]) @ m.T for p in polys]
                height = 0.0 if still(at[0], at[2]) else y - at[1]
                choices.append((pieces, height if abs(height) <= 10 * LAYER else 0.0, whole, sum(abs(area(p)) for p in pieces)))
                if whole and i == index:
                    break
                if len(choices) >= 60:
                    break
            if choices:
                best = [c for c in choices if c[2]]
                if best:
                    own = choices[0] if choices[0][2] else None
                    middle = float(np.median([c[3] for c in best]))
                    pick = own or min(best, key=lambda c: abs(c[3] - middle))
                else:
                    pick = max(choices, key=lambda c: c[3])
                pieces = convex_pieces(pick[0])
                if pieces:
                    return pieces, pick[1], pick[2]
        return self._top(world, index, rotation, still) or ("tilt" if tilted else None)

    def walked(self, world: str, index: int, rotation) -> list:
        """Faces of `world` over the outline of a placement, about its origin (x, y, z), turned to `rotation`: where the
        game walks inside the outline of a tall object (round its walls, under its eaves, under the upper flights of a
        scaffold, NB-8.2 2026-12-06). [] when it has no outline or is tilted."""
        rot = self.placements[index]["rotation_deg"]
        got = self.footprint(world, index, rot)
        m = turn(rot, rotation)
        if not got or got == "tilt" or m is None:
            return []
        try:
            here = self.world(world)
        except nav.FieldNavError:
            return []
        at = np.array(self.placements[index]["position"], float)
        pts = np.concatenate(got[0]) + at[[0, 2]]
        out = []
        for face in here.near(pts.min(0), pts.max(0)):
            q = here.polygon(face) - at
            xz = q[:, [0, 2]] @ m.T
            out.append(np.column_stack([xz[:, 0], q[:, 1], xz[:, 1]]))
        return out

    def _top(self, world: str, index: int, rotation, still):
        """Tall objects with a hole in HUMAN and nothing in BIG (rocks): the outline of the faces on them. It lies inside the
        outline of the collision on all maps measured. Not for bridges and decks."""
        here, choices = self.world(world), []
        for i in [index] + [i for i in self.same_model(index) if i != index][:200]:
            b = here.nvmd.of(i)
            m = turn(self.placements[i]["rotation_deg"], rotation) if b and here.on.get(b) else None
            if m is None:
                continue
            at = np.array(self.placements[i]["position"], float)
            faces = [here.polygon(face) for face in here.on[b]]
            if not still(at[0], at[2]) and np.median([p[:, 1].mean() for p in faces]) - at[1] > TOP:
                continue
            flat = [(p[:, [0, 2]] - at[[0, 2]]) @ m.T for p in faces]
            choices.append((sum(abs(area(p)) for p in flat), flat))
        if not choices:
            return None
        size, flat = max(choices, key=lambda c: c[0])
        whole = hull(np.concatenate(flat))
        pieces = convex_pieces([whole] if len(whole) > 2 and area(whole) <= 2 * size else flat)
        return (pieces, 0.0, True) if pieces else None


# ---------------------------------------------------------------- the edits of a copy


def jobs(before: list, after: list, added: list, ground=None) -> list:
    """What changed for the NAV. `added`: (index in `after`, donor map key or None, donor index)."""
    out = []
    largest = (ground.largest() if ground is not None else 0.0) + nav.STANDS
    for i, (p, q) in enumerate(zip(before, after)):
        if str(p["asset_name"]).lower().endswith(".fmep"):
            continue
        a, b = [float(v) for v in p["position"]], [float(v) for v in q["position"]]
        same = a[0] == b[0] and a[2] == b[2] and list(p["rotation_deg"]) == list(q["rotation_deg"])
        if same and abs(b[1] - a[1]) <= largest:
            continue  # up or down with the ground
        if b[1] <= DELETED_Y:
            if a[1] > DELETED_Y:
                out.append({"kind": "deleted", "index": i})
            continue
        out.append({"kind": "moved", "index": i, "family": None, "donor": i})
    for index, family, donor in added:
        if float(after[index]["position"][1]) > DELETED_Y:
            out.append({"kind": "added", "index": index, "family": family, "donor": donor})
    return out


def fit(files: dict, before: list, after: list, added: list, open_map=None, ground=None, progress=lambda text: None) -> tuple[dict, dict]:
    """New NAV files and a report. `open_map(family)` gives the Map of another game map."""
    todo = jobs(before, after, added, ground)
    if not todo:
        return files, {}
    home = Map(lambda suffix: files[suffix], before)
    maps = {None: home}

    def donor_map(family):
        if family not in maps:
            progress(f"Reading the NAV of {family}")
            maps[family] = open_map(family) if open_map else None
        return maps[family]

    box = ground.box() if ground is not None else None

    def still(x, z):
        return box is not None and box[0] <= x <= box[1] and box[2] <= z <= box[3]

    plan = []  # everything is read before anything changes
    unknown, nowhere = set(), set()
    for job in todo:
        if job["kind"] == "deleted":
            continue
        source = donor_map(job["family"])
        if source is None:
            unknown.add(job["index"])
            continue
        target = after[job["index"]]
        for world in WORLDS:
            entry = source.entry(world, job["donor"])
            if entry is None:
                if source.known(world, job["donor"]):
                    unknown.add(job["index"])
                elif world == "NAVMESH_H" and source is not home and not str(target["asset_name"]).lower().endswith(".trb"):
                    nowhere.add(job["index"])
                continue
            shape = source.footprint(world, job["donor"], target["rotation_deg"], still if source is home else lambda x, z: False)
            plan.append((job, world, entry, shape))
    report = {"deleted": sum(j["kind"] == "deleted" for j in todo), "moved": sum(j["kind"] == "moved" for j in todo),
              "added": sum(j["kind"] == "added" for j in todo), "not_in_nav": sorted(unknown),
              "not_in_nav_of_their_map": sorted(nowhere)}
    out = dict(files)
    home._under.clear()  # the worlds of `home` change from here on
    for world in WORLDS:
        here = home.world(world)
        stats = Counter()
        problems = defaultdict(list)
        for job in todo:
            if job["kind"] == "added":
                continue
            b = here.nvmd.of(job["index"])
            if not b:
                continue
            stats["faces_freed"] += here.free(b)
            closed = here.close(b)
            stats["faces_closed"] += closed
            if closed or (world == "NAVMESH_H" and here.nvmd.b[b][0] == 1):
                problems["old_place_empty"].append(job["index"])
        for job, name, entry, shape in plan:
            if name != world:
                continue
            index, target = job["index"], after[job["index"]]
            if shape is None or shape == "tilt":
                problems["tilted" if shape == "tilt" else "no_footprint"].append(index)
                continue
            pieces, height, whole = shape
            at = np.array(target["position"], float)
            b = here.nvmd.of(index) if job["kind"] == "moved" else 0
            b = b or here.own(index, entry)
            made = here.block([p + at[[0, 2]] for p in pieces], at[1] + height, b)
            if not made["faces"] and not made["kept"]:
                problems["not_cut" if made["wanted"] > 0.01 else "off_nav"].append(index)
                continue
            stats["objects_placed"] += 1
            stats["faces_blocked"] += made["faces"]
            stats["square_metres_wanted"] += made["wanted"]
            stats["square_metres_blocked"] += made["got"]
            if not whole:
                problems["part_of_the_footprint"].append(index)
            if abs(made["got"] - made["wanted"]) > max(2.0, 0.25 * made["wanted"]):
                problems["rough_outline"].append(index)
        hkt, nvmd = here.build()
        if hkt != files[world + ".HKT"]:
            nav.verify(hkt)
            verify(hkt, nvmd)
        out[world + ".HKT"], out[world + ".NVMD"] = hkt, nvmd
        stats["square_metres_wanted"], stats["square_metres_blocked"] = (round(stats[k], 1) for k in ("square_metres_wanted", "square_metres_blocked"))
        report[world] = {**stats, "cuts": here.cuts, **problems}
    return out, report


def verify(hkt: bytes, nvmd: bytes) -> dict:
    """Both files of a world fit together (native rules, checked on all files of the game)."""
    world = World(hkt, nvmd)
    rows = world.nvmd.c
    if sorted(rows, key=lambda r: (r[2], r[1], r[0]), reverse=True) != rows:
        raise ObjectNavError("order of NVMD rows")
    if any(v != FREE and v >= len(world.nvmd.b) for row in rows for v in row[:2]):
        raise ObjectNavError("an NVMD row names no object")
    if any(v != FREE and v >= len(world.nvmd.b) for v in world.nvmd.a):
        raise ObjectNavError("an object names no NVMD entry")
    return {"faces": len(world.rows_of), "rows": len(rows), "objects": len(world.nvmd.b)}


def note(report: dict) -> str:
    """What the editor says after the build; empty when there is nothing to know."""
    if not report:
        return ""

    def several(key, world=None):
        return len({i for w in ([world] if world else WORLDS) for i in report.get(w, {}).get(key, ())})

    out = []
    if n := several("old_place_empty"):
        out.append(f"The old places of {n} tall object(s) stay closed to people (the ground there is not in the game's NAV).")
    lost = set(report.get("not_in_nav", ()))
    lost |= {i for w in WORLDS for i in report.get(w, {}).get("no_footprint", ())}
    if lost:
        out.append(f"{len(lost)} object(s) could not be added to the NAV because the game has no NAV data for them; characters may walk into them.")
    if n := several("not_cut"):
        out.append(f"{n} object(s) could not be cut out of the NAV; characters may walk into them.")
    if n := len(report.get("not_in_nav_of_their_map", ())):
        out.append(f"{n} object(s) from other maps are not in the NAV of their own map either, so they were not added.")
    if n := several("tilted"):
        out.append(f"{n} tilted object(s) could not be added to the NAV; characters may walk into them.")
    if n := several("off_nav"):
        out.append(f"{n} object(s) do not stand on ground that is in the NAV.")
    if n := several("rough_outline"):
        out.append(f"The NAV outline of {n} object(s) is rough.")
    return " ".join(out)
