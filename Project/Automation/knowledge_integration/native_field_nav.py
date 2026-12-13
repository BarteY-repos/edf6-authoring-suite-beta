"""NB-8: the NAV of a map copy follows a terrain sculpt (F2 height edit).

The navmesh is not baked again. Vertices that stand on the edited ground get exactly the change of the
triangle they stand on; where a face is too large for the new shape it is cut in two along an X or Z
line, again and again, until it keeps to the ground as well as it did before. What stays: every face
that is not cut, what the faces belong to (cluster, the NVMD row of `faceData`), the links between
faces and tiles, the NVMD files, the map's objects in the NAV.

Checked on all 100 NAVMESH(_H).HKT files of the game (1368 tiles, 3.7 million faces, 0 exceptions
unless named; docs/evidence/field_nav_2026-12-02):
- faces are stored one after the other, each edge starts where the one before it ends; all edges have
  flags 4 and no cost, faces have no user edges, one `faceData` and one `edgeData` word;
- 5% of the linked edges point at an edge with other end points (steps): those are never cut;
- the tree has 2n - 1 nodes and its domain is the exact box of the vertices; the box of the navmesh is
  2 / 5 / 10 / 20 m larger (w of the box);
- rows between tiles name open edges and hold the exact boxes of these edges on both sides;
- every position of the cluster graph is the mean of the vertices of one face of that cluster;
- the clearance data of a face has n(n - 1)/2 + 1 bytes for n linked edges; edges to other tiles count
  as open. `fresh_navmesh_clearance` gives the native values (HEIGEN507: pairs 99.8%, vertices 100%),
  and they depend on X and Z only, so faces that are not cut keep theirs;
- steep ground is not left out: 15% of the faces are steeper than 45 degrees, 2% steeper than 80.
"""
from __future__ import annotations

import math
import struct
import sys
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np

import native_fmb_vertex_edit as fmb_writer

HERE = Path(__file__).resolve().parent
_BACKEND = HERE.parents[1] / "Source" / "Backend" / "edf6_map_tools" / "Backend"
for _p in (_BACKEND / "Backends" / "full_map_v3" / "CompilerRuntime", _BACKEND / "Tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

NONE = 0xFFFFFFFF
STANDS = 1.0         # m between a vertex and the ground it stands on (NAV of open ground: 99% within 0.15 m)
REACHES = 3.0        # m for a new vertex between two that stand on the ground (faces leave the ground by up to 2-3 m)
TOLERANCE = 0.5      # m a face may leave the new ground more than it left the old (native faces: 99% within 0.5 m)
SMALLEST = 4.0       # m; faces are not cut below two terrain cells
SNAP = 0.25          # m; a cut this near a vertex goes through the vertex
OBJECT = 40.0        # m from the origin of an object to NAV on it
CELL = 8.0

FACE = np.dtype([("start", "<i4"), ("user", "<i4"), ("count", "<u2"), ("users", "<u2"), ("cluster", "<u2"), ("pad", "<u2")])
EDGE = np.dtype([("a", "<u4"), ("b", "<u4"), ("edge", "<u4"), ("face", "<u4"), ("flags", "u1"), ("pad", "u1"), ("cost", "<u2")])


class FieldNavError(ValueError):
    pass


class Ground:
    """The change of the ground under any point: triangles of the old terrain and the change of their corners."""

    def __init__(self):
        self._tris, self._moves = [], []
        self._changed = []  # per triangle: a corner moves (in height, or in any direction for 3D edits)
        self._cells = None

    def add(self, tool, source_fmb: bytes, edited_fmb: bytes, placement=(0.0, 0.0, 0.0)) -> None:
        before = [r for r in tool.parse_fmb(source_fmb).records if r.kind == "W"]
        after = [r for r in tool.parse_fmb(edited_fmb).records if r.kind == "W"]
        if len(before) != len(after):
            raise FieldNavError("Field leaf count changed")
        for a, b in zip(before, after):
            if a.stream == b.stream:
                continue
            _o, old, indices = fmb_writer._geometry(tool.cmpl_decompress(a.stream))
            _o, new, other = fmb_writer._geometry(tool.cmpl_decompress(b.stream))
            if indices != other or len(old) != len(new):
                raise FieldNavError("Field leaf topology changed")
            self.add_triangles(np.array(old, np.float64) + placement, np.array(new, np.float64) + placement, indices)

    def add_triangles(self, old, new, indices, allow_xyz: bool = False) -> None:
        if not allow_xyz and (old[:, [0, 2]] != new[:, [0, 2]]).any():
            raise FieldNavError("only heights may change")
        index = np.array(indices).reshape(-1, 3)
        self._tris.append(old[index])
        self._moves.append((new[:, 1] - old[:, 1])[index])
        self._changed.append((self._moves[-1] != 0).any(1))
        self._cells = None

    def add_triangles_xyz(self, old, new, indices) -> None:
        """Offline XYZ prep: record full 3D vertex displacements for 3D meshes / caves."""
        index = np.array(indices).reshape(-1, 3)
        self._tris.append(old[index])
        if not hasattr(self, "_moves_xyz"):
            self._moves_xyz = []
        self._moves_xyz.append((new - old)[index])
        self._moves.append((new[:, 1] - old[:, 1])[index])
        self._changed.append((self._moves_xyz[-1] != 0).any((1, 2)))
        self._cells = None

    def add_still(self, tool, fmb: bytes, placement=(0.0, 0.0, 0.0), edited: bytes | None = None) -> None:
        """Ground that does not move but may lie above or below ground that does. With `edited`, only leaves equal in both."""
        box = self.box()
        if box is None:
            return
        leaves = [r for r in tool.parse_fmb(fmb).records if r.kind == "W"]
        other = [r for r in tool.parse_fmb(edited).records if r.kind == "W"] if edited is not None else leaves
        for r, same in zip(leaves, other):
            if r.stream != same.stream:
                continue
            x, z, hx, hz = r.bbox[0] + placement[0], r.bbox[2] + placement[2], r.bbox[3], r.bbox[5]
            if x - hx > box[1] or x + hx < box[0] or z - hz > box[3] or z + hz < box[2]:
                continue
            _o, xyz, indices = fmb_writer._geometry(tool.cmpl_decompress(r.stream))
            old = np.array(xyz, np.float64) + placement
            self.add_triangles(old, old, indices)

    def box(self):
        """(x0, x1, z0, z1) of the triangles that change."""
        if not self._tris:
            return None
        tri, move = np.concatenate(self._tris), np.concatenate(self._moves)
        t = tri[(move != 0).any(1)]
        return (t[:, :, 0].min(), t[:, :, 0].max(), t[:, :, 2].min(), t[:, :, 2].max()) if len(t) else None

    def changed_triangles(self) -> np.ndarray:
        """Old triangles (n, 3, 3) of the ground with a corner that moves (NB-8.2 edit areas)."""
        if not self._tris:
            return np.zeros((0, 3, 3))
        tri = np.concatenate(self._tris)
        return tri[np.concatenate(self._changed)]

    def largest(self) -> float:
        return max((float(np.abs(m).max()) for m in self._moves if m.size), default=0.0)

    def _index(self) -> None:
        box = self.box()
        self.bounds = box
        tri, move = np.concatenate(self._tris), np.concatenate(self._moves)
        keep = ((tri[:, :, 0].max(1) >= box[0] - 1) & (tri[:, :, 0].min(1) <= box[1] + 1) &
                (tri[:, :, 2].max(1) >= box[2] - 1) & (tri[:, :, 2].min(1) <= box[3] + 1))
        self.tri, self.move = tri[keep], move[keep]
        self._cells = defaultdict(list)
        lo = np.floor(self.tri[:, :, [0, 2]].min(1) / CELL).astype(int)
        hi = np.floor(self.tri[:, :, [0, 2]].max(1) / CELL).astype(int)
        for i, ((x0, z0), (x1, z1)) in enumerate(zip(lo.tolist(), hi.tolist())):
            for x in range(x0, x1 + 1):
                for z in range(z0, z1 + 1):
                    self._cells[(x, z)].append(i)
        self._cells = {k: np.array(v) for k, v in self._cells.items()}
        # sample points: corners of the triangles that change, with the ground under their own layer
        moved = (self.move != 0).any(1)
        rows = np.unique(np.concatenate([self.tri[moved].reshape(-1, 3), self.move[moved].reshape(-1, 1)], 1), axis=0)
        self.samples = rows
        self.sample_cells = defaultdict(list)
        for i, (x, z) in enumerate(np.floor(rows[:, [0, 2]] / CELL).astype(int).tolist()):
            self.sample_cells[(x, z)].append(i)

    def ready(self) -> bool:
        if self._cells is None and self.box() is not None:
            self._index()
        return self._cells is not None

    def change(self, x: float, y: float, z: float, reach: float = STANDS):
        """Change of the ground the point stands on; None when it stands on none."""
        ids = self._cells.get((math.floor(x / CELL), math.floor(z / CELL)))
        if ids is None:
            return None
        t = self.tri[ids]
        p, q, s = t[:, 0], t[:, 1], t[:, 2]
        det = (q[:, 2] - s[:, 2]) * (p[:, 0] - s[:, 0]) + (s[:, 0] - q[:, 0]) * (p[:, 2] - s[:, 2])
        ok = np.abs(det) >= 1e-9
        if not ok.any():
            return None
        p, q, s, det, m = p[ok], q[ok], s[ok], det[ok], self.move[ids][ok]
        u = ((q[:, 2] - s[:, 2]) * (x - s[:, 0]) + (s[:, 0] - q[:, 0]) * (z - s[:, 2])) / det
        v = ((s[:, 2] - p[:, 2]) * (x - s[:, 0]) + (p[:, 0] - s[:, 0]) * (z - s[:, 2])) / det
        inside = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
        if not inside.any():
            return None
        u, v, m = u[inside], v[inside], m[inside]
        gap = np.abs(u * p[inside][:, 1] + v * q[inside][:, 1] + (1 - u - v) * s[inside][:, 1] - y)
        best = int(np.argmin(gap))
        if gap[best] > reach:
            return None
        return float(u[best] * m[best, 0] + v[best] * m[best, 1] + (1 - u[best] - v[best]) * m[best, 2])

    def add_xyz(self, tool, source_fmb: bytes, edited_fmb: bytes, placement=(0.0, 0.0, 0.0)) -> None:
        """Offline XYZ prep: load 3D vertex displacements from an edited FMB."""
        before = [r for r in tool.parse_fmb(source_fmb).records if r.kind == "W"]
        after = [r for r in tool.parse_fmb(edited_fmb).records if r.kind == "W"]
        if len(before) != len(after):
            raise FieldNavError("Field leaf count changed")
        for a, b in zip(before, after):
            if a.stream == b.stream:
                continue
            _o, old, indices = fmb_writer._geometry(tool.cmpl_decompress(a.stream))
            _o, new, other = fmb_writer._geometry(tool.cmpl_decompress(b.stream))
            if indices != other or len(old) != len(new):
                raise FieldNavError("Field leaf topology changed")
            self.add_triangles_xyz(np.array(old, np.float64) + placement, np.array(new, np.float64) + placement, indices)

    def change_xyz(self, x: float, y: float, z: float, reach: float = STANDS):
        """3D displacement (dx, dy, dz) of the ground the point stands on, or None."""
        ids = self._cells.get((math.floor(x / CELL), math.floor(z / CELL)))
        if ids is None or not getattr(self, "_moves_xyz", None):
            return None
        t = self.tri[ids]
        p, q, s = t[:, 0], t[:, 1], t[:, 2]
        det = (q[:, 2] - s[:, 2]) * (p[:, 0] - s[:, 0]) + (s[:, 0] - q[:, 0]) * (p[:, 2] - s[:, 2])
        ok = np.abs(det) >= 1e-9
        if not ok.any():
            return None
        moves_xyz = np.concatenate(self._moves_xyz)[ids][ok]
        p, q, s, det = p[ok], q[ok], s[ok], det[ok]
        u = ((q[:, 2] - s[:, 2]) * (x - s[:, 0]) + (s[:, 0] - q[:, 0]) * (z - s[:, 2])) / det
        v = ((s[:, 2] - p[:, 2]) * (x - s[:, 0]) + (p[:, 0] - s[:, 0]) * (z - s[:, 2])) / det
        inside = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
        if not inside.any():
            return None
        u, v, moves_xyz = u[inside], v[inside], moves_xyz[inside]
        gap = np.abs(u * p[inside][:, 1] + v * q[inside][:, 1] + (1 - u - v) * s[inside][:, 1] - y)
        best = int(np.argmin(gap))
        if gap[best] > reach:
            return None
        w = 1.0 - u[best] - v[best]
        d = u[best] * moves_xyz[best, 0] + v[best] * moves_xyz[best, 1] + w * moves_xyz[best, 2]
        return (float(d[0]), float(d[1]), float(d[2]))


class _File:
    """Items of a Havok 2020 tagfile; pointers are item numbers, so data may move when item offsets follow."""

    def __init__(self, data: bytes):
        self.raw = data
        if data[4:8] != b"TAG0" or data[0x1C:0x20] != b"DATA":
            raise FieldNavError("not a Havok 2020 navmesh file")
        size = struct.unpack_from(">I", data, 0x18)[0] & 0x3FFFFFFF
        self.data = bytearray(data[0x20:0x18 + size])
        at = 0x18 + size
        type_size = struct.unpack_from(">I", data, at)[0] & 0x3FFFFFFF
        if data[at + 4:at + 8] != b"TYPE":
            raise FieldNavError("navmesh file without types")
        self.types = data[at:at + type_size]
        at += type_size
        if data[at + 4:at + 8] != b"INDX" or data[at + 12:at + 16] != b"ITEM":
            raise FieldNavError("navmesh file without items")
        item_size = (struct.unpack_from(">I", data, at + 8)[0] & 0x3FFFFFFF) - 8
        self.items = [list(struct.unpack_from("<3I", data, at + 16 + 12 * i)) for i in range(item_size // 12)]
        self.new: dict[int, tuple[bytes, int]] = {}
        if self.build() != data:
            raise FieldNavError("the navmesh file cannot be written back unchanged")

    def u32(self, at: int) -> int:
        return struct.unpack_from("<I", self.data, at)[0]

    def at(self, item: int) -> int:
        if not 0 < item < len(self.items):
            raise FieldNavError("bad item in the navmesh file")
        return self.items[item][1]

    def array(self, item: int, dtype) -> np.ndarray:
        if not item:
            return np.zeros(0, dtype)
        kind, width = dtype if isinstance(dtype, tuple) else (dtype, 1)
        out = np.frombuffer(self.data, kind, self.items[item][2] * width, self.at(item)).copy()
        return out.reshape(-1, width) if isinstance(dtype, tuple) else out

    def put(self, item: int, values: np.ndarray) -> None:
        self.new[item] = (values.tobytes(), len(values))

    def build(self) -> bytes:
        from havok2020_serializer import build_payload2  # noqa: PLC0415
        data, items = bytes(self.data), [list(i) for i in self.items]
        if self.new:
            order = sorted((i for i in range(1, len(items)) if items[i][2]), key=lambda i: items[i][1])
            out, moved = bytearray(data[:items[order[0]][1]]), 0
            for n, i in enumerate(order):
                start = self.items[i][1]
                end = self.items[order[n + 1]][1] if n + 1 < len(order) else len(data)
                blob = data[start:end]
                items[i][1] = start + moved
                if i in self.new:
                    fresh, count = self.new[i]
                    items[i][2] = count
                    tail = len(fresh) - len(blob)
                    grow = tail + (-tail) % 16 if tail > 0 else 0
                    blob = fresh + bytes(len(blob) + grow - len(fresh))
                    moved += grow
                out += blob
            data = bytes(out)
        return build_payload2(data, self.types, [tuple(i) for i in items])


class _Edge:
    __slots__ = ("a", "face", "twin", "other", "hard", "data", "rows", "flags", "index", "mcp")

    def __init__(self, a, face, data, flags):
        self.a, self.face, self.data, self.flags = a, face, data, flags
        self.twin = self.other = self.mcp = None
        self.hard = False
        self.rows = []
        self.index = -1


class _Face:
    __slots__ = ("edges", "head", "cluster", "data", "pairs", "dirty", "index")

    def __init__(self, head, cluster, data):
        self.head, self.cluster, self.data = head, cluster, data
        self.edges, self.pairs, self.dirty, self.index = [], None, False, -1


class _Row:
    """One link between an edge of tile A and an edge of tile B; `w`: the w words of its two boxes (0 for edges that
    meet end to end, which is 99% of the game's rows)."""
    __slots__ = ("edges", "sets", "w")

    def __init__(self, seam):
        self.edges = [None, None]
        self.sets = seam
        self.w = [(0.0, 0.0), (0.0, 0.0)]


class _Seam:
    def __init__(self, item, connections, boxes):
        self.item, self.connections, self.boxes = item, connections, boxes
        self.rows: list[_Row] = []
        self.tiles = [None, None]
        self.w = None


class _Tile:
    def __init__(self, file: _File, number: int, nav: int, graph: int):
        self.file, self.number, self.nav, self.graph = file, number, file.at(nav), file.at(graph)
        (self.faces_item, self.edges_item, self.verts_item, self.sets_item, self.face_data,
         self.edge_data) = struct.unpack_from("<6I", file.data, self.nav)
        if struct.unpack_from("<2I", file.data, self.nav + 24) != (1, 1):
            raise FieldNavError("unsupported navmesh data layout")
        self.vertices = file.array(self.verts_item, ("<f4", 4))
        faces, edges = file.array(self.faces_item, FACE), file.array(self.edges_item, EDGE)
        face_data, edge_data = file.array(self.face_data, "<u4"), file.array(self.edge_data, "<u4")
        starts = np.concatenate([[0], np.cumsum(faces["count"].astype(int))])
        if ((faces["start"] != starts[:-1]).any() or starts[-1] != len(edges) or len(face_data) != len(faces) or
                len(edge_data) != len(edges) or (faces["users"] != 0).any() or (faces["count"] < 3).any()):
            raise FieldNavError("unsupported order of navmesh faces")
        self.old_vertices = len(self.vertices)
        self.xyz = [tuple(v) for v in self.vertices[:, :3].astype(float).tolist()]  # on the old ground
        self.moves: list[float] = [0.0] * len(self.xyz)
        self.stands: list[bool] = [False] * len(self.xyz)
        self.faces: list[_Face] = []
        self.edges: list[_Edge] = []
        # Plain lists: reading numpy rows one field at a time made this the slowest step of a NAV rebuild.
        ea, eb, eo, ef = (edges[n].tolist() for n in ("a", "b", "edge", "face"))
        flags = list(zip(edges["flags"].tolist(), edges["pad"].tolist(), edges["cost"].tolist()))
        edge_data, clusters, starts = edge_data.tolist(), faces["cluster"].tolist(), starts.tolist()
        for i, (cluster, data) in enumerate(zip(clusters, face_data.tolist())):
            face = _Face(faces[i].copy(), cluster, data)
            face.index = i
            s0, s1 = starts[i], starts[i + 1]
            for k in range(s0, s1):
                e = _Edge(ea[k], face, edge_data[k], flags[k])
                face.edges.append(e)
                self.edges.append(e)
            self.faces.append(face)
            n = s1 - s0
            for k in range(n):
                if eb[s0 + k] != ea[s0 + (k + 1) % n]:
                    raise FieldNavError("a navmesh face is not closed")
        for k, e in enumerate(self.edges):
            o = eo[k]
            if o == NONE:
                continue
            if o >= len(self.edges) or self.edges[o].face.index != ef[k]:
                raise FieldNavError("bad link between navmesh faces")
            t = self.edges[o]
            same = eo[o] == k and ea[o] == eb[k] and eb[o] == e.a
            if same:
                e.twin = t
            else:
                e.other = t
                e.hard = t.hard = True
        self._read_clearance()
        self.changed = self.cut = False

    def _read_clearance(self) -> None:
        f = self.file
        dataset = f.u32(self.nav + 96)
        self.clearance = None
        if not dataset:
            return
        caches = f.u32(f.at(dataset))
        if f.items[caches][2] != 1:
            raise FieldNavError("unsupported clearance data")
        cache = f.at(f.u32(f.at(caches) + 4))
        ceiling, bias = struct.unpack_from("<2f", f.data, cache)
        offsets, pairs, unused, mcp, verts, bound = struct.unpack_from("<2IiIIi", f.data, cache + 16)
        off = f.array(offsets, "<i4")
        blob = f.array(pairs, "u1").tobytes()
        mcp_rows, vert_rows = f.array(mcp, ("u1", 2)), f.array(verts, "u1")
        if (len(off) != len(self.faces) or len(mcp_rows) != len(self.edges) or len(vert_rows) != len(self.xyz) or unused or
                bound != len(self.faces) or bias or (np.diff(off) <= 0).any()):
            raise FieldNavError("unsupported clearance data")
        ends = np.append(off[1:], len(blob))
        for face, a, b in zip(self.faces, off.tolist(), ends.tolist()):
            face.pairs = blob[a:b]
        for e, row in zip(self.edges, mcp_rows.tolist()):
            e.mcp = row
        self.vertex_clearance = vert_rows
        self.clearance = {"ceiling": float(ceiling), "offsets": offsets, "pairs": pairs, "mcp": mcp, "verts": verts, "bound": cache + 36}

    # -- geometry ------------------------------------------------------------------------------------
    def end(self, e: _Edge) -> int:
        row = e.face.edges
        return row[(row.index(e) + 1) % len(row)].a

    def add_vertex(self, p, ground: Ground, a: int, b: int, t: float) -> int:
        """A vertex between the vertices a and b; off the ground it goes with them. Outside the ground that changes
        nothing moves: a long face of a new map (one face of 512 m) cut near a hill got the hill's height far out on the
        flat, and its NAV floated 3-4 m above the ground."""
        move = ground.change(*p, REACHES if self.stands[a] and self.stands[b] else STANDS)
        x0, x1, z0, z1 = getattr(ground, "bounds", None) or (-math.inf, math.inf, -math.inf, math.inf)
        outside = p[0] < x0 or p[0] > x1 or p[2] < z0 or p[2] > z1
        self.xyz.append(p)
        self.moves.append(0.0 if move is None and outside else
                          self.moves[a] + (self.moves[b] - self.moves[a]) * t if move is None else move)
        self.stands.append(move is not None)
        return len(self.xyz) - 1

    def new_y(self, v: int) -> float:
        return self.xyz[v][1] + self.moves[v]

    def worst(self, face: _Face, ground: Ground) -> float:
        """How much more the face leaves the new ground than it left the old."""
        ids = [e.a for e in face.edges]
        p = np.array([self.xyz[i] for i in ids])
        x0, z0, x1, z1 = p[:, 0].min(), p[:, 2].min(), p[:, 0].max(), p[:, 2].max()
        near = [i for cx in range(math.floor(x0 / CELL), math.floor(x1 / CELL) + 1)
                for cz in range(math.floor(z0 / CELL), math.floor(z1 / CELL) + 1) for i in ground.sample_cells.get((cx, cz), ())]
        if not near:
            return 0.0
        s = ground.samples[near]
        m = np.array([self.moves[i] for i in ids])
        worst = 0.0
        a = p[0]
        for k in range(1, len(ids) - 1):
            b, c = p[k], p[k + 1]
            det = (b[2] - c[2]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[2] - c[2])
            if abs(det) < 1e-9:
                continue
            u = ((b[2] - c[2]) * (s[:, 0] - c[0]) + (c[0] - b[0]) * (s[:, 2] - c[2])) / det
            v = ((c[2] - a[2]) * (s[:, 0] - c[0]) + (a[0] - c[0]) * (s[:, 2] - c[2])) / det
            w = 1 - u - v
            here = (u >= 0) & (v >= 0) & (w >= 0)
            if not here.any():
                continue
            u, v, w, t = u[here], v[here], w[here], s[here]
            on = np.abs(u * a[1] + v * b[1] + w * c[1] - t[:, 1]) <= 2 * STANDS
            if on.any():
                worst = max(worst, float(np.abs(u * m[0] + v * m[k] + w * m[k + 1] - t[:, 3])[on].max()))
        return worst


def _split_edge(tile: _Tile, e: _Edge, t: float, ground: Ground) -> int | None:
    """A new vertex on the edge, also on the edge at the other side. None when the edge must stay whole."""
    if e.hard:
        return None
    other = e.twin
    row = None
    if other is not None:
        if other.hard or other.twin is not e:
            return None
    elif e.rows:
        if len(e.rows) != 1:
            return None
        row = e.rows[0]
        side = 0 if row.edges[0] is e else 1
        other, far = row.edges[1 - side], row.sets.tiles[1 - side]
        if other is None or other.hard or other.twin is not None or len(other.rows) != 1:
            return None
        p, q = np.array(tile.xyz[e.a]), np.array(tile.xyz[tile.end(e)])
        a, b = np.array(far.xyz[other.a]), np.array(far.xyz[far.end(other)])
        if np.abs(p - b).max() > 0.02 or np.abs(q - a).max() > 0.02:
            return None
    a, b = tile.xyz[e.a], tile.xyz[tile.end(e)]
    middle = tuple(float(np.float32(a[i] + (b[i] - a[i]) * t)) for i in range(3))
    vertex = tile.add_vertex(middle, ground, e.a, tile.end(e), t)
    second = _insert(e, vertex)
    tile.changed = tile.cut = True  # also when the cut that asked for it is refused afterwards
    if other is not None:
        far_tile = tile if row is None else far
        far_vertex = vertex if row is None else far_tile.add_vertex(middle, ground, other.a, far_tile.end(other), 1 - t)
        far_second = _insert(other, far_vertex)
        if row is None:
            e.twin, far_second.twin, second.twin, other.twin = far_second, e, other, second
        else:
            far_tile.changed = far_tile.cut = True
            extra = _Row(row.sets)
            row.edges[side], row.edges[1 - side] = e, far_second
            extra.edges[side], extra.edges[1 - side] = second, other
            e.rows, far_second.rows, second.rows, other.rows = [row], [row], [extra], [extra]
            rows = row.sets.rows
            rows.insert(rows.index(row) + 1, extra)
    return vertex


def _insert(e: _Edge, vertex: int) -> _Edge:
    second = _Edge(vertex, e.face, e.data, e.flags)
    second.mcp = e.mcp
    e.face.edges.insert(e.face.edges.index(e) + 1, second)
    e.face.dirty = True
    return second


def _cut(tile: _Tile, face: _Face, axis: int, where: float, ground: Ground) -> _Face | None:
    """Cut a face along X = where (axis 0) or Z = where (axis 2); returns the new half."""
    return _cut_at(tile, face, [tile.xyz[e.a][axis] - where for e in face.edges], ground)


def _cut_at(tile: _Tile, face: _Face, side: list, ground: Ground, snap: float = SNAP, least: float = 0.25,
            exact: bool = False) -> _Face | None:
    """Cut a face where `side` (a signed distance for each corner) is 0; returns the new half. `exact`: an edge that must
    stay whole refuses the cut instead of moving it to a corner."""
    n = len(side)
    ends, plan = [], []
    for k in range(n):
        s0, s1 = side[k], side[(k + 1) % n]
        if s0 == 0.0:
            plan.append(("v", k))
        elif s0 * s1 < 0.0:
            plan.append(("e", k))
    if len(plan) != 2:
        return None  # not convex enough
    edges = list(face.edges)
    if exact:
        for kind, k in plan:
            e = edges[k]
            if kind == "e" and (e.hard or len(e.rows) > 1 or (e.twin is not None and (e.twin.hard or e.twin.twin is not e))):
                p, q = tile.xyz[e.a], tile.xyz[edges[(k + 1) % n].a]
                t = side[k] / (side[k] - side[(k + 1) % n])
                if min(t, 1 - t) * math.hypot(q[0] - p[0], q[2] - p[2]) > snap:
                    return None
    for kind, k in plan:
        if kind == "v":
            ends.append(edges[k].a)
            continue
        e, f = edges[k], edges[(k + 1) % n]
        p, q = tile.xyz[e.a], tile.xyz[f.a]
        length = math.hypot(q[0] - p[0], q[2] - p[2])
        t = side[k] / (side[k] - side[(k + 1) % n])
        if t * length <= snap:
            ends.append(e.a)
        elif (1 - t) * length <= snap:
            ends.append(f.a)
        else:
            vertex = None if e.hard else _split_edge(tile, e, t, ground)
            if vertex is None and exact:
                return None
            ends.append(vertex if vertex is not None else (e.a if t < 0.5 else f.a))
    loop = [e.a for e in face.edges]
    if ends[0] == ends[1] or loop.count(ends[0]) != 1 or loop.count(ends[1]) != 1:
        return None
    i, j = sorted((loop.index(ends[0]), loop.index(ends[1])))
    if j - i < 2 or len(loop) - (j - i) < 2:
        return None
    first, second = loop[i:j + 1], loop[j:] + loop[:i + 1]

    def area(ids):
        pts = [tile.xyz[v] for v in ids]
        return 0.5 * abs(sum(a[0] * b[2] - b[0] * a[2] for a, b in zip(pts, pts[1:] + pts[:1])))

    if min(area(first), area(second)) < least:
        return None
    half = _Face(face.head, face.cluster, face.data)
    mine, theirs = face.edges[i:j], face.edges[j:] + face.edges[:i]
    close_a = _Edge(loop[j], face, 0, (4, 0, 0))
    close_b = _Edge(loop[i], half, 0, (4, 0, 0))
    close_a.twin, close_b.twin = close_b, close_a
    face.edges = mine + [close_a]
    half.edges = theirs + [close_b]
    for e in half.edges:
        e.face = half
    face.dirty = half.dirty = True
    tile.faces.append(half)
    return half


def _refine(tile: _Tile, ground: Ground, box) -> dict:
    cuts, left = 0, 0.0
    queue = []
    for face in tile.faces:
        xs = [tile.xyz[e.a][0] for e in face.edges]
        zs = [tile.xyz[e.a][2] for e in face.edges]
        if min(xs) <= box[1] and max(xs) >= box[0] and min(zs) <= box[3] and max(zs) >= box[2]:
            queue.append(face)
    again = True
    while again:  # a vertex added to the edge of a neighbour changes the neighbour
        again, left = False, 0.0
        todo, seen = list(queue), []
        while todo:
            face = todo.pop()
            worst = tile.worst(face, ground)
            if worst <= TOLERANCE:
                seen.append(face)
                continue
            p = [tile.xyz[e.a] for e in face.edges]
            spans = sorted(((max(q[a] for q in p) - min(q[a] for q in p), a) for a in (0, 2)), reverse=True)
            half = None
            for span, axis in spans:
                if span < SMALLEST:
                    continue
                middle = (max(q[axis] for q in p) + min(q[axis] for q in p)) / 2
                for where in (middle, middle - span * 0.17, middle + span * 0.17):
                    half = _cut(tile, face, axis, where, ground)
                    if half is not None:
                        break
                if half is not None:
                    break
            if half is None:
                left = max(left, worst)
                seen.append(face)
                continue
            cuts += 1
            again = True
            todo += [face, half]
        queue = seen
        if cuts > 200000:
            raise FieldNavError("the NAV needs too many faces for this ground")
    if cuts:
        tile.changed = tile.cut = True
    return {"cuts": cuts, "left": left}


def _half16(value: float) -> int:
    from fresh_navmesh_graph_cost import hkhalf16_bits  # noqa: PLC0415
    return hkhalf16_bits(value)


def _scaled(bits: int, factor: float) -> int:
    """A stored cost times a factor; the same bits when nothing changes (storing rounds up)."""
    if factor == 1.0:
        return bits
    value = struct.unpack("<f", struct.pack("<I", bits << 16))[0]
    return _half16(value / (1.0 + 1.0 / 256.0) * factor)


def _write_tile(tile: _Tile, ground: Ground) -> dict:
    from aabb6_static_tree import encode_tree, validate_tree  # noqa: PLC0415
    f = tile.file
    verts = np.zeros((len(tile.xyz), 4), "<f4")
    verts[:tile.old_vertices] = tile.vertices
    for i, (x, _y, z) in enumerate(tile.xyz):
        if i >= tile.old_vertices:
            verts[i] = (x, tile.new_y(i), z, 0.0)
        elif tile.moves[i]:
            verts[i, 1] = tile.new_y(i)
    tile.out = verts
    f.put(tile.verts_item, verts)
    edges = []
    for i, face in enumerate(tile.faces):
        face.index = i
        for e in face.edges:
            e.index = len(edges)
            edges.append(e)
    heads = np.zeros(len(tile.faces), FACE)
    rows = np.zeros(len(edges), EDGE)
    for i, face in enumerate(tile.faces):
        heads[i] = face.head
        heads[i]["start"], heads[i]["count"] = face.edges[0].index, len(face.edges)
        for k, e in enumerate(face.edges):
            link = e.twin if e.twin is not None else e.other
            rows[e.index] = (e.a, face.edges[(k + 1) % len(face.edges)].a, NONE if link is None else link.index,
                             NONE if link is None else link.face.index, *e.flags)
    if tile.cut:
        f.put(tile.faces_item, heads)
        f.put(tile.edges_item, rows)
        f.put(tile.face_data, np.array([face.data for face in tile.faces], "<u4"))
        f.put(tile.edge_data, np.array([e.data for e in edges], "<u4"))
        if tile.clearance:
            _write_clearance(tile, edges)
    nav = {"vertices": verts.tolist(), "faces": [{"startEdgeIndex": int(h["start"]), "numEdges": int(h["count"])} for h in heads],
           "edges": [{"a": int(r["a"]), "b": int(r["b"])} for r in rows]}
    tree = encode_tree(nav)
    gate = validate_tree(tree)
    if not gate["pass"]:
        raise FieldNavError("NAV tree: " + "; ".join(gate["errors"]))
    impl = f.at(f.u32(f.at(f.u32(f.at(f.u32(tile.nav + 92))))))
    old_lo, old_hi = struct.unpack_from("<3f", f.data, impl + 16), struct.unpack_from("<3f", f.data, impl + 32)
    f.put(f.u32(impl), np.frombuffer(tree["raw_nodes"], ("u1", 6)))
    lo, hi = (np.array(d, "<f4") for d in tree["domain"])
    struct.pack_into("<3f", f.data, impl + 16, *lo)
    struct.pack_into("<3f", f.data, impl + 32, *hi)
    box = struct.unpack_from("<8f", f.data, tile.nav + 48)
    low = [float(min(box[i], lo[i] - (old_lo[i] - box[i]))) for i in range(3)]
    high = [float(max(box[4 + i], hi[i] + (box[4 + i] - old_hi[i]))) for i in range(3)]
    struct.pack_into("<3f", f.data, tile.nav + 48, *low)
    struct.pack_into("<3f", f.data, tile.nav + 64, *high)
    _write_graph(tile, ground)
    return {"faces": len(tile.faces), "vertices": len(tile.xyz)}


def _clearance_inputs(tile: _Tile) -> tuple:
    """Plain data of a tile for `_clearance_job` (faces and edges numbered as `_write_tile` numbers them)."""
    k = 0
    for i, face in enumerate(tile.faces):
        face.index = i
        for e in face.edges:
            e.index = k
            k += 1
    halves = []
    for face in tile.faces:
        n = len(face.edges)
        for j, e in enumerate(face.edges):
            link = e.twin if e.twin is not None else e.other
            halves.append((face.index, j, e.a, face.edges[(j + 1) % n].a, None if link is None else link.index))
    faces = [tuple(e.a for e in face.edges) for face in tile.faces]
    dirty = frozenset(face.index for face in tile.faces if face.dirty)
    return list(tile.xyz), halves, faces, dirty, tile.clearance["ceiling"]


def _clearance_job(inputs: tuple) -> tuple:
    """Clearance of the changed faces of one tile: (MCP per edge, clearance per vertex, pairs per changed face).
    A tile needs nothing from the others, so `clearance_for` can give each tile to its own process."""
    from fresh_navmesh_clearance import ClearanceProfile, build_clearance_seed_stage_a, build_edge_pair_stage  # noqa: PLC0415
    xyz, halves, faces, dirty, ceiling = inputs
    ir = SimpleNamespace(vertices=xyz, options=SimpleNamespace(up_axis="Y"),
                         half_edges=[SimpleNamespace(face=f, local_edge=j, start=a, end=b, twin=o) for f, j, a, b, o in halves],
                         faces=[SimpleNamespace(vertices=v) for v in faces])
    profile = ClearanceProfile(ceiling=ceiling)
    one = build_clearance_seed_stage_a(ir, profile, dirty)
    two = build_edge_pair_stage(ir, profile, dirty)
    return one.mcp_data, one.vertex_clearances, {i: bytes(two.faces[i].pair_clearances) for i in dirty}


PARALLEL_TILES = 2  # with fewer tiles to write, starting processes costs more than it saves


def clearance_for(tiles: list) -> None:
    """Work out the clearance of the tiles about to be written, a process per tile: it is most of the time of a NAV
    rebuild, all in Python. The numbers are the same as one by one; when processes cannot be started nothing is kept
    and `_write_clearance` works each tile out itself. EDF6_NAV_PROCESSES=1 turns this off."""
    import os  # noqa: PLC0415
    todo = [t for t in tiles if t.cut and t.clearance and any(face.dirty for face in t.faces)]
    try:
        workers = int(os.environ.get("EDF6_NAV_PROCESSES") or 0) or max(1, min(6, (os.cpu_count() or 2) - 1))
    except ValueError:
        workers = 1
    workers = min(workers, len(todo))
    if workers < 2 or len(todo) < PARALLEL_TILES:
        return
    main = sys.modules.get("__main__")
    hidden = {k: main.__dict__[k] for k in ("__file__", "__spec__") if main is not None and k in main.__dict__}
    try:
        from concurrent.futures import ProcessPoolExecutor  # noqa: PLC0415
        jobs = [_clearance_inputs(t) for t in todo]
        # A new process runs the main script again unless it cannot find it; the tool that called us (Build Map
        # Copy, a test, a script without a __main__ guard) has nothing the processes need, so they do not see it.
        if main is not None:
            main.__dict__.pop("__file__", None)
            main.__spec__ = None
        with ProcessPoolExecutor(workers) as pool:
            results = list(pool.map(_clearance_job, jobs))
    except Exception:  # noqa: BLE001 - one by one then, with the same result
        return
    finally:
        if main is not None:
            main.__dict__.update(hidden)
    for t, job, result in zip(todo, jobs, results):
        t.clearance_done = (job, result)


def _write_clearance(tile: _Tile, edges: list) -> None:
    f, c = tile.file, tile.clearance
    inputs = _clearance_inputs(tile)
    done = getattr(tile, "clearance_done", None)
    tile.clearance_done = None
    if done is not None and done[0] == inputs:
        mcp_data, vertex_clearances, pairs = done[1]
    else:
        mcp_data, vertex_clearances, pairs = _clearance_job(inputs)
    dirty = inputs[3]
    offsets, blob, mcp = [], bytearray(), []
    for face in tile.faces:
        offsets.append(len(blob))
        if face.index in dirty:
            blob += pairs[face.index] + b"\xff"
            mcp += [mcp_data[e.index] for e in face.edges]
        else:
            blob += face.pairs
            mcp += [e.mcp for e in face.edges]
    verts = np.zeros(len(tile.xyz), "u1")
    verts[:tile.old_vertices] = tile.vertex_clearance
    for i in range(tile.old_vertices, len(tile.xyz)):
        if vertex_clearances[i] == 255:
            raise FieldNavError("a new NAV vertex has no clearance")
        verts[i] = vertex_clearances[i]
    f.put(c["offsets"], np.array(offsets, "<i4"))
    f.put(c["pairs"], np.frombuffer(bytes(blob), "u1"))
    f.put(c["mcp"], np.array(mcp, "u1").reshape(-1, 2))
    f.put(c["verts"], verts)
    struct.pack_into("<i", f.data, c["bound"], len(tile.faces))


def _positions(tile: _Tile, ground: Ground) -> tuple[np.ndarray, np.ndarray]:
    old = tile.file.array(tile.file.u32(tile.graph), ("<f4", 4))
    new = old.copy()
    for row in new:
        move = ground.change(float(row[0]), float(row[1]), float(row[2]))
        if move:
            row[1] += np.float32(move)
    return old, new


def _write_graph(tile: _Tile, ground: Ground) -> None:
    """Positions follow the ground; a cost grows with the distance between its two positions."""
    f = tile.file
    old, new = _positions(tile, ground)
    f.put(f.u32(tile.graph), new)
    nodes = f.array(f.u32(tile.graph + 4), ("<i4", 2))
    edge_item = f.u32(tile.graph + 8)
    edges = f.array(edge_item, ("<u2", 4))
    for a, (start, count) in enumerate(nodes.tolist()):
        for k in range(start, start + count):
            b = int(edges[k, 2]) | int(edges[k, 3]) << 16
            if b < len(old):
                edges[k, 0] = _scaled(int(edges[k, 0]), _ratio(old[a], old[b], new[a], new[b]))
    if edge_item:
        f.put(edge_item, edges)


def _ratio(a0, b0, a1, b1) -> float:
    before, after = float(np.linalg.norm(a0[:3] - b0[:3])), float(np.linalg.norm(a1[:3] - b1[:3]))
    return after / before if before > 1e-3 and after != before else 1.0


def follow(hkt: bytes, ground: Ground, objects=()) -> tuple[bytes, dict]:
    """The navmesh file on the new ground. `objects`: (x, z, vertical move) of every object of the map; NAV on an
    object (no ground within reach) goes with the nearest one, which is how objects follow a sculpt."""
    f = _File(hkt)
    if not ground.ready():
        return hkt, {"changed_tiles": 0}
    box = ground.box()
    root = f.at(1)
    table = f.u32(root)
    count, base = f.items[table][2], f.at(table)
    if count % 3:
        raise FieldNavError("unsupported navmesh root")
    refs = [f.u32(base + 12 * k + 8) for k in range(count)]
    tiles = [_Tile(f, k, refs[3 * k], refs[3 * k + 1]) for k in range(count // 3)]
    seams = _read_seams(f, tiles)
    before = [len(t.faces) for t in tiles]
    moved = off = 0
    near = np.array([o for o in objects if box[0] - OBJECT <= o[0] <= box[1] + OBJECT and box[2] - OBJECT <= o[1] <= box[3] + OBJECT],
                    np.float64).reshape(-1, 3)
    near[np.abs(near[:, 2]) > ground.largest() + 1.0, 2] = 0.0  # not the ground: a deleted object is put far below
    for tile in tiles:
        higher = set()
        for i, p in enumerate(tile.xyz):
            if box[0] <= p[0] <= box[1] and box[2] <= p[2] <= box[3]:
                move = ground.change(*p)
                if move is None:
                    higher.add(i)
                    continue
                tile.stands[i] = True
                tile.moves[i] = move
        if higher:  # a low step in one face with ground that moves goes along; roofs stay
            for face in tile.faces:
                ids = [e.a for e in face.edges]
                if higher.intersection(ids) and any(tile.moves[i] for i in ids):
                    for i in higher.intersection(ids):
                        tile.moves[i] = ground.change(*tile.xyz[i], REACHES) or 0.0
            for i in higher if len(near) and near[:, 2].any() else ():
                d = np.hypot(near[:, 0] - tile.xyz[i][0], near[:, 1] - tile.xyz[i][2])
                best = int(np.argmin(d))
                if d[best] <= OBJECT:
                    tile.moves[i] = float(near[best, 2])
            off += sum(not tile.moves[i] for i in higher)
        moved += sum(m != 0.0 for m in tile.moves)
        tile.changed = any(tile.moves)
    cuts, left = 0, 0.0
    for tile in tiles:
        for _ in range(4):  # a cut in a tile may put a vertex on the border of the next
            made = _refine(tile, ground, box)
            cuts += made["cuts"]
            if not made["cuts"]:
                break
        left = max(left, made["left"])
    for tile in tiles:
        if tile.changed:
            _write_tile(tile, ground)
    _write_seams(f, tiles, seams, ground)
    out = f.build() if any(t.changed for t in tiles) else hkt
    return out, {"tiles": len(tiles), "changed_tiles": sum(t.changed for t in tiles), "vertices_moved": moved,
                 "vertices_not_on_this_ground": off, "cuts": cuts, "faces_before": sum(before),
                 "faces": sum(len(t.faces) for t in tiles), "largest_gap_left": round(left, 2)}


def _read_seams(f: _File, tiles: list) -> dict:
    seams: dict[int, _Seam] = {}
    for tile in tiles:
        for k in range(f.items[tile.sets_item][2] if tile.sets_item else 0):
            side, item = struct.unpack_from("<B3xI", f.data, f.at(tile.sets_item) + 8 * k)
            at = f.at(item)
            _u, _v, links, graphs, volumes, box_a, box_b = struct.unpack_from("<7I", f.data, at)
            if side > 1 or graphs or volumes:
                raise FieldNavError("unsupported link between NAV tiles")
            seam = seams.get(item)
            if seam is None:
                seam = seams[item] = _Seam(item, links, (box_a, box_b))
                seam.rows = [_Row(seam) for _ in range(f.items[links][2] if links else 0)]
                seam.links = f.array(links, ("<u4", 4)) if links else np.zeros((0, 4), "<u4")
                seam.w = [f.array(b, ("<f4", 8))[:, [3, 7]] if b else np.zeros((0, 2), "<f4") for b in (box_a, box_b)]
            if seam.tiles[side] is not None:
                raise FieldNavError("unsupported link between NAV tiles")
            seam.tiles[side] = tile
            for n, (row, (face_a, edge_a, face_b, edge_b)) in enumerate(zip(seam.rows, seam.links.tolist())):
                if n < len(seam.w[side]):
                    row.w[side] = tuple(float(v) for v in seam.w[side][n])
                face, edge = ((face_a, edge_a), (face_b, edge_b))[side]
                if edge >= len(tile.edges) or tile.edges[edge].face.index != face:
                    raise FieldNavError("bad link between NAV tiles")
                row.edges[side] = tile.edges[edge]
                tile.edges[edge].rows.append(row)
    for seam in seams.values():
        for row in seam.rows:
            if None in row.edges:
                raise FieldNavError("a link between NAV tiles has one side only")
    return seams


def _write_seams(f: _File, tiles: list, seams: dict, ground: Ground) -> None:
    for seam in seams.values():
        if not any(t.changed for t in seam.tiles):
            continue
        for tile in seam.tiles:
            if not tile.changed:  # numbers of a tile that was not written again
                tile.out = tile.vertices
        links = np.zeros((len(seam.rows), 4), "<u4")
        boxes = [np.zeros((len(seam.rows), 8), "<f4") for _ in range(2)]
        for n, row in enumerate(seam.rows):
            for side in (0, 1):
                e, tile = row.edges[side], seam.tiles[side]
                if not tile.changed and e.index < 0:
                    _number(tile)
                links[n, 2 * side:2 * side + 2] = (e.face.index, e.index)
                p, q = tile.out[e.a, :3], tile.out[tile.end(e), :3]
                boxes[side][n, :3], boxes[side][n, 4:7] = np.minimum(p, q), np.maximum(p, q)
        for side in (0, 1):
            boxes[side][:, [3, 7]] = [row.w[side] for row in seam.rows] if seam.rows else np.zeros((0, 2))
            f.put(seam.boxes[side], boxes[side])
        f.put(seam.connections, links)
    done = set()
    for tile in tiles:  # costs between tiles: the distance of the two positions
        item = f.u32(tile.graph + 28)
        for k in range(f.items[item][2] if item else 0):
            side, ref = struct.unpack_from("<B3xI", f.data, f.at(item) + 8 * k)
            done.add((ref, side, tile.number))
    sides = defaultdict(dict)
    for ref, side, number in done:
        sides[ref][side] = tiles[number]
    cache = {}
    for ref, pair in sides.items():
        if len(pair) != 2 or not any(t.changed for t in pair.values()):
            continue
        for t in pair.values():
            if t.number not in cache:
                cache[t.number] = _positions(t, ground)
        item = f.u32(f.at(ref) + 12)
        if not item:
            continue
        rows = f.array(item, ("<u2", 10))
        (a0, a1), (b0, b1) = cache[pair[0].number], cache[pair[1].number]
        for row in rows:
            a, b = int(row[0]) | int(row[1]) << 16, int(row[2]) | int(row[3]) << 16
            if a < len(a0) and b < len(b0):
                factor = _ratio(a0[a], b0[b], a1[a], b1[b])
                row[8], row[9] = _scaled(int(row[8]), factor), _scaled(int(row[9]), factor)
        f.put(item, rows)


def _number(tile: _Tile) -> None:
    k = 0
    for i, face in enumerate(tile.faces):
        face.index = i
        for e in face.edges:
            e.index = k
            k += 1


def verify(hkt: bytes) -> dict:
    """Read a written file again and check every rule the format keeps."""
    from aabb6_static_tree import decode_xyz  # noqa: PLC0415
    f = _File(hkt)
    root = f.at(1)
    table = f.u32(root)
    refs = [f.u32(f.at(table) + 12 * k + 8) for k in range(f.items[table][2])]
    tiles = [_Tile(f, k, refs[3 * k], refs[3 * k + 1]) for k in range(len(refs) // 3)]
    seams = _read_seams(f, tiles)
    for tile in tiles:
        _number(tile)
        tile.out = tile.vertices
        v = tile.vertices[:, :3]
        impl = f.at(f.u32(f.at(f.u32(f.at(f.u32(tile.nav + 92))))))
        dom = np.frombuffer(bytes(f.data), "<f4", 8, impl + 16)
        if not (np.array_equal(dom[:3], v.min(0)) and np.array_equal(dom[4:7], v.max(0))):
            raise FieldNavError("tree domain")
        box = np.frombuffer(bytes(f.data), "<f4", 8, tile.nav + 48)
        if (box[:3] > dom[:3]).any() or (box[4:7] < dom[4:7]).any():
            raise FieldNavError("navmesh box")
        nodes = f.array(f.u32(impl), ("u1", 6))
        if len(nodes) != 2 * len(tile.faces) - 1:
            raise FieldNavError("tree size")
        seen = set()
        stack = [(0, (dom[:3].copy(), dom[4:7].copy()))]
        while stack:
            i, parent = stack.pop()
            here = decode_xyz(parent, nodes[i, :3])
            low = int(nodes[i, 4]) | int(nodes[i, 5]) << 8
            number = (int(nodes[i, 3]) & 0x7F) << 16 | low
            if nodes[i, 3] & 0x80:
                stack += [(i + 1, here), (i + 2 * number, here)]
                continue
            seen.add(number)
            p = v[[e.a for e in tile.faces[number].edges]]
            if (p.min(0) < here[0] - 1e-3).any() or (p.max(0) > here[1] + 1e-3).any():
                raise FieldNavError(f"tree leaf of face {number}")
        if len(seen) != len(tile.faces):
            raise FieldNavError("tree leaves")
        if tile.clearance:
            for face in tile.faces:
                n = sum(e.twin is not None or e.other is not None for e in face.edges)
                if len(face.pairs) != n * (n - 1) // 2 + 1 or face.pairs[-1] != 255:
                    raise FieldNavError("clearance size")
    for seam in seams.values():
        for side in (0, 1):
            boxes = f.array(seam.boxes[side], ("<f4", 8))
            for n, row in enumerate(seam.rows):
                e, tile = row.edges[side], seam.tiles[side]
                if e.twin is not None or e.other is not None:
                    raise FieldNavError("a link between NAV tiles names a linked edge")
                p, q = tile.vertices[e.a, :3], tile.vertices[tile.end(e), :3]
                if not (np.array_equal(boxes[n, :3], np.minimum(p, q)) and np.array_equal(boxes[n, 4:7], np.maximum(p, q))):
                    raise FieldNavError("box of a link between NAV tiles")
    return {"tiles": len(tiles), "faces": sum(len(t.faces) for t in tiles), "rows": sum(len(s.rows) for s in seams.values())}
