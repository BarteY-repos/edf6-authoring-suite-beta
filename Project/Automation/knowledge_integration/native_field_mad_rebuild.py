"""F4: make the native Field collision follow an F2 height edit, inside a copy of the MAD.

Only for Fields whose MAD body `<stem>.<Model>` is an `hknpCompoundShape` with one identity
`hknpCompressedMeshShape` instance per FMB `W` leaf *in leaf order* and the same triangles
(all 256 leaves of IG_HEIGEN507, NAT-14.2K.10; about 25 sampled leaves on nine other maps).
Every touched leaf is checked before it is written and anything else is refused.

A height edit moves vertices in Y only, so everything that does not describe Y stays byte for
byte: topology, shape keys, PrimitiveDataRuns, palettes, shapeTagCodecInfo, X/Z quantisation,
all other bodies, and the file size. Rewritten, in touched leaf shapes only:
- packed vertex Y with a new section Y codec; shared vertex Y with a new mesh Y domain;
- section / mesh Y bounds and the Y byte of the compressed AABB trees;
- Y lanes of the mesh SIMD tree;
- flat quads whose new geometry is no longer flat-convex become split (never the reverse; the
  runtime-accepted Desert508 policy of `compressed_mesh`), and `triangleIsInterior` is cleared
  for triangles touching a moved vertex (the same policy keeps that bit zero);
and in the owning compound the Y lanes of the SIMD tree, the Y bounds and the bounding radius.

Compressed AABB trees decode as `min + extent * a*a / 226` (checked on native shapes: 0 of 67,324
leaves violated, 59,210 with 225). Boxes are only ever rounded outwards.
Offline structure and geometry are verified by an independent re-read; that is not an EDF6 run.
"""
from __future__ import annotations

import hashlib
import math
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parents[1] / "Source" / "Backend" / "edf6_map_tools" / "Backend" / "Backends" / "full_map_v3" / "CompilerRuntime"
if str(RUNTIME) not in sys.path:
    sys.path.insert(0, str(RUNTIME))

import native_fmb_vertex_edit as fmb_writer  # noqa: E402

TREE_DENOMINATOR = 226.0
MATCH_RADIUS = 0.1      # quantised MAD vertex <-> source FMB vertex (NAT-14.2K.10)
BOX_PAD = 5e-4          # metres, outward, above float32 noise at +-1250 m
VERIFY_TOLERANCE = 2e-3
MASK21 = (1 << 21) - 1
MASK22 = (1 << 22) - 1


class FieldCollisionError(ValueError):
    pass


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _f32_down(value: float) -> float:
    r = _f32(value)
    return r if r <= value else _step(r, -1)


def _f32_up(value: float) -> float:
    r = _f32(value)
    return r if r >= value else _step(r, 1)


def _step(value: float, direction: int) -> float:
    """Neighbouring float32 in the given direction."""
    if value == 0.0:
        return math.copysign(struct.unpack("<f", struct.pack("<I", 1))[0], direction)
    bits = struct.unpack("<I", struct.pack("<f", value))[0]
    bits += 1 if (value > 0) == (direction > 0) else -1
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def encode_axis_nibbles(parent_lo: float, parent_hi: float, lo: float, hi: float) -> int:
    """Largest inward nibbles (min << 4 | max) whose decoded interval still contains [lo, hi]."""
    extent = parent_hi - parent_lo
    if extent <= 0.0:
        return 0
    a = b = 0
    while a < 15 and parent_lo + (a + 1) ** 2 / TREE_DENOMINATOR * extent <= lo:
        a += 1
    while b < 15 and parent_hi - (b + 1) ** 2 / TREE_DENOMINATOR * extent >= hi:
        b += 1
    return (a << 4) | b


def decode_axis_nibbles(parent_lo: float, parent_hi: float, byte: int) -> tuple[float, float]:
    extent = parent_hi - parent_lo
    a, b = byte >> 4, byte & 15
    return parent_lo + a * a / TREE_DENOMINATOR * extent, parent_hi - b * b / TREE_DENOMINATOR * extent


class _Mad:
    """Typed view over a writable copy of the MAD's Havok payload."""

    def __init__(self, mad: bytes):
        import source_mad_reader  # noqa: PLC0415
        from tagreader2015 import TagReader  # noqa: PLC0415
        payload = bytes(source_mad_reader.load_mad_payload(mad))
        at = mad.find(payload[:64])
        if at < 0 or mad.find(payload[:64], at + 1) >= 0 or mad[at:at + len(payload)] != payload:
            raise FieldCollisionError("Havok payload is not one verbatim block of the MAD")
        self.mad, self.payload_at = mad, at
        reader = TagReader(payload)
        if reader.sdkVersion != "20200100":
            raise FieldCollisionError("MAD is not a Havok 2020.1 tagfile")
        self.reader, self.items, self.base = reader, reader.items, reader.dataStart
        self.d = bytearray(payload)

    def output(self) -> bytes:
        out = bytearray(self.mad)
        out[self.payload_at:self.payload_at + len(self.d)] = self.d
        return bytes(out)

    def u32(self, off: int) -> int:
        return struct.unpack_from("<I", self.d, off)[0]

    def floats(self, off: int, n: int) -> tuple:
        return struct.unpack_from(f"<{n}f", self.d, off)

    def put(self, fmt: str, off: int, *values) -> None:
        struct.pack_into(fmt, self.d, off, *values)

    def item(self, index: int, type_name: str, optional: bool = False) -> tuple[int, int]:
        if index == 0 and optional:
            return 0, 0
        if not 0 < index < len(self.items) or not self.items[index].typ or self.items[index].typ.name != type_name:
            raise FieldCollisionError(f"expected Havok item {type_name}")
        return self.base + self.items[index].offset, self.items[index].count

    def body_rows(self):
        """Offsets of the bodies the physics system really has. Adding models writes a new, longer body array and the old
        one stays in the file unused; reading every array found each body twice (2026-12-12)."""
        for it in self.items:
            if it.typ is None or it.typ.name != "hknpPhysicsSystemData":
                continue
            for s in range(it.count):
                at = self.base + it.offset + it.typ.byteSize * s
                rows, count = self.item(self.u32(at + 8), "hknpPhysicsSystemData::bodyCinfoWithAttachment", True)
                yield from (rows + 160 * k for k in range(count))


class _Shape:
    """Decoded hknpCompressedMeshShape: offsets, vertices by handle, primitives by section."""

    def __init__(self, mad: _Mad, shape_item: int, read_only: bool = False):
        """`read_only`: for reading the triangles of any map body (NB-8.2 NAV): rows that are not triangles are skipped
        and counted in `skipped`, convex or extern children are counted in `children` instead of refused."""
        self.m = mad
        self.skipped = 0
        self.shape, _ = mad.item(shape_item, "hknpCompressedMeshShape")
        self.data, count = mad.item(mad.u32(self.shape + 28), "hknpCompressedMeshShapeData")
        self.children = int(bool(mad.u32(self.shape + 44))) + int(bool(mad.u32(self.shape + 48)))
        if count != 1 or (self.children and not read_only):
            raise FieldCollisionError("convex or extern children in a Field leaf shape")
        d = self.data
        self.root_nodes, self.root_count = mad.item(mad.u32(d), "hkcdCompressedAabbCodecs::Aabb5BytesCodec")
        self.sections, self.section_count = mad.item(mad.u32(d + 64), "hkcdStaticMeshTree::Section")
        self.prims, self.prim_count = mad.item(mad.u32(d + 68), "hkcdStaticMeshTree::Primitive")
        self.shared_idx, self.shared_idx_count = mad.item(mad.u32(d + 72), "hkUint16", True)
        self.packed, self.packed_count = mad.item(mad.u32(d + 76), "unsigned int", True)
        self.shared, self.shared_count = mad.item(mad.u32(d + 80), "unsigned long long", True)
        self.interior, self.interior_words = mad.item(mad.u32(self.shape + 32), "hkUint32")
        self.interior_bits = mad.u32(self.shape + 36)
        if not mad.d[d + 116] and not read_only:
            raise FieldCollisionError("Field leaf shape without a SIMD tree")
        self.simd, self.simd_count = mad.item(mad.u32(d + 96), "hkcdSimdTree::Node")
        self.lo, self.hi = mad.floats(d + 16, 3), mad.floats(d + 32, 3)
        self.vertices: dict[tuple, tuple] = {}
        self.sec: list[dict] = []
        cursor = 0
        owner = {}
        for s in range(self.section_count):
            b = self.sections + 96 * s
            codec = mad.floats(b + 48, 6)
            first_packed, first_shared, first_prim, _run = struct.unpack_from("<4I", mad.d, b + 72)
            n_packed, n_prims = mad.d[b + 88], mad.d[b + 89]
            if first_prim != cursor or first_packed + n_packed > self.packed_count or not n_prims:
                raise FieldCollisionError("compressed mesh section ranges drifted")
            cursor += n_prims
            local: dict[int, tuple] = {}
            rows = []
            for p in range(n_prims):
                row = tuple(mad.d[self.prims + 4 * (first_prim + p):self.prims + 4 * (first_prim + p) + 4])
                if len(set(row[:3])) != 3:
                    if not read_only:
                        raise FieldCollisionError("unsupported primitive in a Field leaf shape")
                    self.skipped += 1
                    continue
                for i in row:
                    if i not in local:
                        local[i] = self._handle(i, n_packed, first_packed, first_shared, codec)
                        if local[i][0] == "p" and owner.setdefault(local[i][1], s) != s and not read_only:
                            raise FieldCollisionError("packed vertex shared by two sections")
                rows.append(row)
            self.sec.append({"at": b, "codec": codec, "first_prim": first_prim, "first_packed": first_packed,
                             "n_packed": n_packed, "rows": rows, "local": local})
        if cursor != self.prim_count:
            raise FieldCollisionError("compressed mesh primitive count drifted")

    def _handle(self, i: int, n_packed: int, first_packed: int, first_shared: int, codec: tuple) -> tuple:
        m = self.m
        if i < n_packed:
            key = ("p", first_packed + i)
            q = m.u32(self.packed + 4 * key[1])
            xyz = (codec[0] + (q & 2047) * codec[3], codec[1] + ((q >> 11) & 2047) * codec[4],
                   codec[2] + (q >> 22) * codec[5])
        else:
            slot = first_shared + i - n_packed
            if slot >= self.shared_idx_count:
                raise FieldCollisionError("shared vertex index outside its array")
            key = ("s", struct.unpack_from("<H", m.d, self.shared_idx + 2 * slot)[0])
            if key[1] >= self.shared_count:
                raise FieldCollisionError("shared vertex outside its array")
            q = struct.unpack_from("<Q", m.d, self.shared + 8 * key[1])[0]
            ext = [self.hi[k] - self.lo[k] for k in range(3)]
            xyz = (self.lo[0] + ext[0] * (q & MASK21) / MASK21, self.lo[1] + ext[1] * ((q >> 21) & MASK21) / MASK21,
                   self.lo[2] + ext[2] * (q >> 42) / MASK22)
        self.vertices[key] = xyz
        return key

    def triangles(self):
        """(shape key, (handle, handle, handle)) in native key order."""
        for s, sec in enumerate(self.sec):
            for p, row in enumerate(sec["rows"]):
                h = [sec["local"][i] for i in row]
                key = (s << 8) | (p << 1)
                yield key, (h[0], h[1], h[2])
                if row[2] != row[3]:
                    yield key | 1, (h[0], h[2], h[3])


def _find_field_body(mad: _Mad, stem: str) -> tuple[int, str]:
    found = []
    for row in mad.body_rows():
        idx = mad.u32(row + 20)
        if not idx:
            continue
        at, n = mad.item(idx, "char")
        name = bytes(mad.d[at:at + n]).split(b"\0")[0].decode("ascii", "replace")
        if name.lower().split(".")[0] == stem.lower():
            found.append((row, name))
    if len(found) != 1:
        raise FieldCollisionError(f"expected one collision body '{stem}.*', found {len(found)}")
    return found[0]


def _compound(mad: _Mad, stem: str) -> dict:
    row, name = _find_field_body(mad, stem)
    shape_index = mad.u32(row)
    if not 0 < shape_index < len(mad.items) or mad.items[shape_index].typ.name != "hknpCompoundShape":
        raise FieldCollisionError(f"collision body {name} is not a compound of leaf meshes; terrain edit unsupported")
    if (mad.floats(row + 48, 3) != (0.0, 0.0, 0.0) or mad.floats(row + 64, 4) != (0.0, 0.0, 0.0, 1.0)):
        raise FieldCollisionError("Field collision body is not at identity")
    at, _ = mad.item(shape_index, "hknpCompoundShape")
    instances, count = mad.item(mad.u32(at + 28), "hkFreeListArrayElement")
    if mad.u32(at + 120) != 2:
        raise FieldCollisionError("Field compound has no SIMD bounding tree")
    simd, simd_count = mad.item(mad.u32(at + 112), "hkcdSimdTree::Node")
    shapes = []
    for k in range(count):
        o = instances + 64 * k
        if (mad.floats(o, 4) != (0.0, 0.0, 0.0, 1.0) or mad.floats(o + 16, 3) != (0.0, 0.0, 0.0) or
                mad.floats(o + 32, 3) != (1.0, 1.0, 1.0)):
            raise FieldCollisionError("Field compound instance is not at identity")
        shapes.append(mad.u32(o + 48))
    if len(set(shapes)) != count:
        raise FieldCollisionError("Field compound reuses a leaf shape")
    return {"at": at, "name": name, "shapes": shapes, "simd": simd, "simd_count": simd_count}


def _leaves(tool, fmb: bytes) -> list:
    return [r for r in tool.parse_fmb(fmb).records if r.kind == "W"]


def _match_vertices(shape: _Shape, xyz: list) -> dict:
    """Handle -> source FMB position (one distinct XYZ). Refuses missing or ambiguous matches."""
    grid = defaultdict(list)
    for p in set(xyz):
        grid[tuple(math.floor(v / MATCH_RADIUS) for v in p)].append(p)
    out = {}
    for handle, v in shape.vertices.items():
        cell = [math.floor(c / MATCH_RADIUS) for c in v]
        near = sorted((math.dist(v, p), p) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
                      for p in grid.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), ()))
        near = [n for n in near if n[0] <= MATCH_RADIUS]
        if not near:
            raise FieldCollisionError("collision vertex has no FMB vertex: collision is not this leaf's mesh")
        if len(near) > 1 and near[1][0] - near[0][0] <= 0.01:
            raise FieldCollisionError("ambiguous collision vertex; refusing a guess")
        out[handle] = near[0][1]
    return out


def _check_faces(shape: _Shape, match: dict, xyz: list, indices) -> int:
    """Every MAD triangle must be an FMB triangle; returns the FMB triangles absent from the MAD."""
    faces = Counter(tuple(sorted(xyz[i] for i in indices[k:k + 3])) for k in range(0, len(indices), 3))
    for _key, tri in shape.triangles():
        face = tuple(sorted(match[h] for h in tri))
        if not faces[face]:
            raise FieldCollisionError("collision triangle is not an FMB triangle of the paired leaf")
        faces[face] -= 1
    return sum(faces.values())


def _simd_update(mad: _Mad, nodes: int, count: int, leaf_bounds, axis: int = 1) -> tuple[float, float]:
    """Rewrite `axis` (0=X, 1=Y, 2=Z) lanes bottom-up; `leaf_bounds(key)` -> (lo, hi) or None to keep."""
    done: dict[int, tuple] = {}
    seen_leaves: list[int] = []
    lo_base = 32 * axis
    hi_base = lo_base + 16

    def visit(n: int, depth: int) -> tuple:
        if not 0 < n < count or depth > 64 or n in done:
            raise FieldCollisionError("malformed SIMD tree")
        o = nodes + 128 * n
        leaf = mad.d[o + 112]
        lo_all, hi_all = [], []
        done[n] = (0.0, 0.0)
        for lane in range(4):
            data = mad.u32(o + 96 + 4 * lane)
            xlo, xhi = mad.floats(o + 4 * lane, 1)[0], mad.floats(o + 16 + 4 * lane, 1)[0]
            alo, ahi = mad.floats(o + lo_base + 4 * lane, 1)[0], mad.floats(o + hi_base + 4 * lane, 1)[0]
            if leaf:
                if xlo > xhi:
                    continue
                seen_leaves.append(data)
                new = leaf_bounds(data)
            else:
                if data == 0:
                    continue
                new = visit(data, depth + 1)
            if new is not None:
                alo, ahi = new
                mad.put("<f", o + lo_base + 4 * lane, alo)
                mad.put("<f", o + hi_base + 4 * lane, ahi)
            lo_all.append(alo)
            hi_all.append(ahi)
        if not lo_all:
            raise FieldCollisionError("empty SIMD node")
        done[n] = (min(lo_all), max(hi_all))
        return done[n]

    root = visit(1, 0)
    if len(seen_leaves) != len(set(seen_leaves)):
        raise FieldCollisionError("duplicate SIMD leaf key")
    _simd_update.last_leaves = len(seen_leaves)
    return root


def _tree_update(mad: _Mad, nodes: int, count: int, five: bool, leaf_bounds, domain: tuple[float, float], axis: int = 1) -> None:
    """Re-encode the `axis` (0=X, 1=Y, 2=Z) byte of every compressed AABB node."""
    size = 5 if five else 4
    children: dict[int, tuple] = {}
    bounds: dict[int, tuple] = {}

    def gather(i: int, depth: int) -> tuple:
        if not 0 <= i < count or i in bounds or depth > 64:
            raise FieldCollisionError("malformed compressed AABB tree")
        o = nodes + size * i
        bounds[i] = (0.0, 0.0)
        if five:
            hi, lo = mad.d[o + 3], mad.d[o + 4]
            internal, value = hi & 0x80, ((hi & 0x7F) << 8) | lo
        else:
            internal, value = mad.d[o + 3] & 1, mad.d[o + 3] >> 1
        if internal:
            kids = (i + 1, i + 2 * value)
            children[i] = kids
            parts = [gather(k, depth + 1) for k in kids]
            bounds[i] = (min(p[0] for p in parts), max(p[1] for p in parts))
        else:
            bounds[i] = leaf_bounds(value)
        return bounds[i]

    gather(0, 0)
    if len(bounds) != count:
        raise FieldCollisionError("compressed AABB tree has unreachable nodes")
    stack = [(0, domain[0], domain[1])]
    while stack:
        i, plo, phi = stack.pop()
        o = nodes + size * i
        lo, hi = bounds[i]
        # The root is the domain itself (native roots carry zero nibbles).
        byte = 0 if i == 0 else encode_axis_nibbles(plo, phi, lo - BOX_PAD / 2, hi + BOX_PAD / 2)
        mad.d[o + axis] = byte
        dlo, dhi = decode_axis_nibbles(plo, phi, byte)
        for k in children.get(i, ()):
            stack.append((k, dlo, dhi))


def _rebuild_shape(mad: _Mad, shape: _Shape, target_y: dict, moved: set) -> dict:
    """Write the new Y of every handle in `target_y` (moved handles differ from the source)."""
    from compressed_mesh import _apply_runtime_safe_flat_policy  # noqa: PLC0415
    d = mad.d
    final: dict[tuple, tuple] = dict(shape.vertices)
    # Shared vertices: new mesh Y domain (with room for every vertex), X/Z bits kept.
    ys = [target_y[h] for h in shape.vertices]
    domain = (_f32_down(min(ys) - BOX_PAD), _f32_up(max(ys) + BOX_PAD))
    max_error = 0.0
    for handle in shape.vertices:
        if handle[0] != "s":
            continue
        at = shape.shared + 8 * handle[1]
        q = struct.unpack_from("<Q", d, at)[0]
        y = target_y[handle] if handle in moved else shape.vertices[handle][1]
        qy = max(0, min(MASK21, round((y - domain[0]) / (domain[1] - domain[0]) * MASK21)))
        mad.put("<Q", at, (q & ~(MASK21 << 21)) | (qy << 21))
        new_y = domain[0] + (domain[1] - domain[0]) * qy / MASK21
        max_error = max(max_error, abs(new_y - y))
        final[handle] = (final[handle][0], new_y, final[handle][2])
    requantised = 0
    for sec in shape.sec:
        handles = {h for h in sec["local"].values() if h[0] == "p"}
        if not handles & moved:
            continue
        requantised += 1
        ymin, ymax = min(target_y[h] for h in handles), max(target_y[h] for h in handles)
        origin = _f32(ymin)
        scale = _f32_up((ymax - origin) / 2047.0) if ymax > origin else 0.0
        mad.put("<f", sec["at"] + 52, origin)
        mad.put("<f", sec["at"] + 64, scale)
        for h in handles:
            at = shape.packed + 4 * h[1]
            q = mad.u32(at)
            qy = max(0, min(2047, round((target_y[h] - origin) / scale))) if scale else 0
            mad.put("<I", at, (q & ~(2047 << 11)) | (qy << 11))
            new_y = origin + qy * scale
            max_error = max(max_error, abs(new_y - target_y[h]))
            final[h] = (final[h][0], new_y, final[h][2])

    # Flat -> split only, and only for quads that contain a moved vertex.
    split = 0
    prim_y: dict[int, tuple] = {}
    for s, sec in enumerate(shape.sec):
        for p, row in enumerate(sec["rows"]):
            handles = [sec["local"][i] for i in row]
            if row[2] != row[3] and row[1] > row[3] and any(h in moved for h in handles):
                new = tuple(_apply_runtime_safe_flat_policy(row, [final[h] for h in handles]))
                if new != row:
                    split += 1
                    at = shape.prims + 4 * (sec["first_prim"] + p)
                    d[at:at + 4] = bytes(new)
            py = [final[h][1] for h in handles]
            prim_y[(s << 8) | (p << 1)] = (min(py), max(py))

    # Interior bits: clear every triangle touching a vertex of a changed triangle's neighbourhood.
    near = set(moved)
    for _key, tri in shape.triangles():
        if any(h in moved for h in tri):
            near.update(tri)
    cleared = 0
    for key, tri in shape.triangles():
        if key >= shape.interior_bits:
            raise FieldCollisionError("shape key outside the interior bit field")
        if any(h in near for h in tri):
            at = shape.interior + 4 * (key >> 5)
            word = mad.u32(at)
            if word >> (key & 31) & 1:
                cleared += 1
                mad.put("<I", at, word & ~(1 << (key & 31)))

    # Bounds, inside out.
    mad.put("<f", shape.data + 20, domain[0])
    mad.put("<f", shape.data + 36, domain[1])
    section_y = []
    for s, sec in enumerate(shape.sec):
        rows = [prim_y[(s << 8) | (p << 1)] for p in range(len(sec["rows"]))]
        lo = max(domain[0], _f32_down(min(r[0] for r in rows) - BOX_PAD))
        hi = min(domain[1], _f32_up(max(r[1] for r in rows) + BOX_PAD))
        section_y.append((lo, hi))
        mad.put("<f", sec["at"] + 20, lo)
        mad.put("<f", sec["at"] + 36, hi)
        nodes, count = mad.item(mad.u32(sec["at"]), "hkcdCompressedAabbCodecs::Aabb4BytesCodec")
        _tree_update(mad, nodes, count, False, lambda v, rows=rows: rows[v], (lo, hi))
    _tree_update(mad, shape.root_nodes, shape.root_count, True, lambda v: section_y[v], domain)
    _simd_update(mad, shape.simd, shape.simd_count,
                 lambda key: (_f32_down(prim_y[key][0] - BOX_PAD), _f32_up(prim_y[key][1] + BOX_PAD)))
    if _simd_update.last_leaves != len(prim_y):
        raise FieldCollisionError("SIMD tree does not list every primitive")
    return {"domain_y": domain, "moved_vertices": len(moved), "sections_requantised": requantised,
            "flat_quads_split": split, "interior_bits_cleared": cleared, "max_y_error": max_error}


def _rebuild_shape_xyz(mad: _Mad, shape: _Shape, target_xyz: dict[tuple, tuple[float, float, float]], moved: set) -> dict:
    """Offline XYZ extension: rewrite all 3 axes (X, Y, Z) of shared/packed vertices, AABB trees, and SIMD tree."""
    from compressed_mesh import _apply_runtime_safe_flat_policy  # noqa: PLC0415
    d = mad.d
    final: dict[tuple, tuple] = dict(shape.vertices)
    domains = []
    for axis in range(3):
        vals = [target_xyz[h][axis] for h in shape.vertices]
        domains.append((_f32_down(min(vals) - BOX_PAD), _f32_up(max(vals) + BOX_PAD)))
    max_error = [0.0, 0.0, 0.0]
    shared_bits = ((MASK21, 0), (MASK21, 21), (MASK22, 42))
    for handle in shape.vertices:
        if handle[0] != "s":
            continue
        at = shape.shared + 8 * handle[1]
        pos = target_xyz[handle] if handle in moved else shape.vertices[handle]
        q_val = 0
        decoded = []
        for axis, (mask, shift) in enumerate(shared_bits):
            lo, hi = domains[axis]
            qi = max(0, min(mask, round((pos[axis] - lo) / (hi - lo) * mask))) if hi > lo else 0
            q_val |= (qi << shift)
            nv = lo + (hi - lo) * qi / mask if hi > lo else lo
            max_error[axis] = max(max_error[axis], abs(nv - pos[axis]))
            decoded.append(nv)
        mad.put("<Q", at, q_val)
        final[handle] = tuple(decoded)

    requantised = 0
    packed_bits = ((2047, 0), (2047, 11), (1023, 22))
    for sec in shape.sec:
        handles = {h for h in sec["local"].values() if h[0] == "p"}
        if not handles & moved:
            continue
        requantised += 1
        origins, scales = [], []
        for axis, (mask, _shift) in enumerate(packed_bits):
            vmin = min(target_xyz[h][axis] for h in handles)
            vmax = max(target_xyz[h][axis] for h in handles)
            orig = _f32(vmin)
            scl = _f32_up((vmax - orig) / float(mask)) if vmax > orig else 0.0
            mad.put("<f", sec["at"] + 48 + 4 * axis, orig)
            mad.put("<f", sec["at"] + 60 + 4 * axis, scl)
            origins.append(orig)
            scales.append(scl)
        for h in handles:
            at = shape.packed + 4 * h[1]
            q_val = 0
            decoded = []
            for axis, (mask, shift) in enumerate(packed_bits):
                orig, scl = origins[axis], scales[axis]
                qi = max(0, min(mask, round((target_xyz[h][axis] - orig) / scl))) if scl else 0
                q_val |= (qi << shift)
                nv = orig + qi * scl
                max_error[axis] = max(max_error[axis], abs(nv - target_xyz[h][axis]))
                decoded.append(nv)
            mad.put("<I", at, q_val)
            final[h] = tuple(decoded)

    split = 0
    prim_bounds: dict[int, tuple] = {}
    for s, sec in enumerate(shape.sec):
        for p, row in enumerate(sec["rows"]):
            handles = [sec["local"][i] for i in row]
            if row[2] != row[3] and row[1] > row[3] and any(h in moved for h in handles):
                new = tuple(_apply_runtime_safe_flat_policy(row, [final[h] for h in handles]))
                if new != row:
                    split += 1
                    at = shape.prims + 4 * (sec["first_prim"] + p)
                    d[at:at + 4] = bytes(new)
            pts = [final[h] for h in handles]
            prim_bounds[(s << 8) | (p << 1)] = tuple((min(pt[a] for pt in pts), max(pt[a] for pt in pts)) for a in range(3))

    near = set(moved)
    for _key, tri in shape.triangles():
        if any(h in moved for h in tri):
            near.update(tri)
    cleared = 0
    for key, tri in shape.triangles():
        if key >= shape.interior_bits:
            raise FieldCollisionError("shape key outside the interior bit field")
        if any(h in near for h in tri):
            at = shape.interior + 4 * (key >> 5)
            word = mad.u32(at)
            if word >> (key & 31) & 1:
                cleared += 1
                mad.put("<I", at, word & ~(1 << (key & 31)))

    for axis in range(3):
        mad.put("<f", shape.data + 16 + 4 * axis, domains[axis][0])
        mad.put("<f", shape.data + 32 + 4 * axis, domains[axis][1])
        section_axis = []
        for s, sec in enumerate(shape.sec):
            rows = [prim_bounds[(s << 8) | (p << 1)][axis] for p in range(len(sec["rows"]))]
            lo = max(domains[axis][0], _f32_down(min(r[0] for r in rows) - BOX_PAD))
            hi = min(domains[axis][1], _f32_up(max(r[1] for r in rows) + BOX_PAD))
            section_axis.append((lo, hi))
            mad.put("<f", sec["at"] + 16 + 4 * axis, lo)
            mad.put("<f", sec["at"] + 32 + 4 * axis, hi)
            nodes, count = mad.item(mad.u32(sec["at"]), "hkcdCompressedAabbCodecs::Aabb4BytesCodec")
            _tree_update(mad, nodes, count, False, lambda v, rows=rows: rows[v], (lo, hi), axis=axis)
        _tree_update(mad, shape.root_nodes, shape.root_count, True, lambda v, sa=section_axis: sa[v], domains[axis], axis=axis)
        _simd_update(mad, shape.simd, shape.simd_count,
                     lambda key, ax=axis: (_f32_down(prim_bounds[key][ax][0] - BOX_PAD), _f32_up(prim_bounds[key][ax][1] + BOX_PAD)),
                     axis=axis)
        if _simd_update.last_leaves != len(prim_bounds):
            raise FieldCollisionError("SIMD tree does not list every primitive")
    return {"domains_xyz": domains, "moved_vertices": len(moved), "sections_requantised": requantised,
            "flat_quads_split": split, "interior_bits_cleared": cleared, "max_xyz_error": max_error}


def rebuild_field_collision(mad_bytes: bytes, source_fmb: bytes, edited_fmb: bytes, tool, stem: str) -> tuple[bytes, dict]:
    """Return a same-size MAD whose Field collision follows `edited_fmb`, plus a receipt."""
    mad = _Mad(mad_bytes)
    comp = _compound(mad, stem)
    before, after = _leaves(tool, source_fmb), _leaves(tool, edited_fmb)
    if len(before) != len(after) or len(before) != len(comp["shapes"]):
        raise FieldCollisionError(
            f"{len(comp['shapes'])} collision shapes for {len(before)} terrain leaves: "
            "this map's collision is not per-leaf terrain; edit refused")
    receipt = {"body": comp["name"], "leaf_shapes": len(before), "edited": []}
    new_y: dict[int, tuple] = {}
    for ordinal, (a, b) in enumerate(zip(before, after)):
        if a.stream == b.stream:
            continue
        da, db = tool.cmpl_decompress(a.stream), tool.cmpl_decompress(b.stream)
        _oa, xyz_a, idx_a = fmb_writer._geometry(da)
        _ob, xyz_b, idx_b = fmb_writer._geometry(db)
        if tuple(idx_a) != tuple(idx_b) or len(xyz_a) != len(xyz_b) or any(
                p[0] != q[0] or p[2] != q[2] for p, q in zip(xyz_a, xyz_b)):
            raise FieldCollisionError("Field edit changed more than heights")
        change = {}
        for p, q in zip(xyz_a, xyz_b):
            if change.setdefault(p, q[1]) != q[1]:
                raise FieldCollisionError("one source position received two heights")
        if all(p[1] == y for p, y in change.items()):
            continue
        shape = _Shape(mad, comp["shapes"][ordinal])
        # The source AABB must be this leaf's AABB before anything is written.
        for axis in range(3):
            vals = [p[axis] for p in xyz_a]
            if abs(min(vals) - shape.lo[axis]) > 0.01 or abs(max(vals) - shape.hi[axis]) > 0.01:
                raise FieldCollisionError("collision shape bounds are not the paired leaf's bounds")
        match = _match_vertices(shape, xyz_a)
        absent = _check_faces(shape, match, xyz_a, idx_a)
        target = {h: change[p] for h, p in match.items()}
        moved = {h for h, p in match.items() if change[p] != p[1]}
        if not moved:
            raise FieldCollisionError("edited leaf moves no collision vertex")
        info = _rebuild_shape(mad, shape, target, moved)
        new_y[ordinal] = info["domain_y"]
        receipt["edited"].append({"leaf_ordinal": ordinal, "directory_index": a.dir_index,
                                  "source_triangles_absent_from_collision": absent, **info})
    if not new_y:
        raise FieldCollisionError("Field edit changes no collision leaf")

    # Compound: instance lanes, bounds, bounding sphere. Native leaf lanes are the mesh domains.
    root = _simd_update(mad, comp["simd"], comp["simd_count"], new_y.get)
    if _simd_update.last_leaves != len(comp["shapes"]):
        raise FieldCollisionError("compound SIMD tree does not list every leaf")
    at = comp["at"]
    mad.put("<f", at + 52, root[0])
    mad.put("<f", at + 68, root[1])
    lo, hi = mad.floats(at + 48, 3), mad.floats(at + 64, 3)
    radius = _f32_up(math.dist(lo, hi) / 2.0)
    mad.put("<f", at + 80, max(radius, 0.0))
    out = mad.output()
    if len(out) != len(mad_bytes):
        raise FieldCollisionError("MAD size changed")
    receipt["verified"] = verify_field_collision(out, edited_fmb, tool, stem, sorted(new_y))
    receipt["source_sha256"] = hashlib.sha256(mad_bytes).hexdigest()
    receipt["output_sha256"] = hashlib.sha256(out).hexdigest()
    receipt["edf6_game_qualified"] = False
    return out, receipt


def rebuild_field_collision_xyz(mad_bytes: bytes, source_fmb: bytes, edited_fmb: bytes, tool, stem: str) -> tuple[bytes, dict]:
    """Offline XYZ extension: rebuild per-leaf MAD collision for full 3D vertex edits (E2 only)."""
    mad = _Mad(mad_bytes)
    comp = _compound(mad, stem)
    before, after = _leaves(tool, source_fmb), _leaves(tool, edited_fmb)
    if len(before) != len(after) or len(before) != len(comp["shapes"]):
        raise FieldCollisionError(
            f"{len(comp['shapes'])} collision shapes for {len(before)} terrain leaves: "
            "this map's collision is not per-leaf terrain; edit refused")
    receipt = {"body": comp["name"], "leaf_shapes": len(before), "edited": [], "mode": "xyz_offline_e2"}
    new_xyz: dict[int, list[tuple[float, float]]] = {}
    for ordinal, (a, b) in enumerate(zip(before, after)):
        if a.stream == b.stream:
            continue
        da, db = tool.cmpl_decompress(a.stream), tool.cmpl_decompress(b.stream)
        _oa, xyz_a, idx_a = fmb_writer._geometry(da)
        _ob, xyz_b, idx_b = fmb_writer._geometry(db)
        if tuple(idx_a) != tuple(idx_b) or len(xyz_a) != len(xyz_b):
            raise FieldCollisionError("Field edit changed leaf topology")
        change = {}
        for p, q in zip(xyz_a, xyz_b):
            if change.setdefault(p, q) != q:
                raise FieldCollisionError("one source position received two XYZ targets")
        if all(p == q for p, q in change.items()):
            continue
        shape = _Shape(mad, comp["shapes"][ordinal])
        for axis in range(3):
            vals = [p[axis] for p in xyz_a]
            if abs(min(vals) - shape.lo[axis]) > 0.01 or abs(max(vals) - shape.hi[axis]) > 0.01:
                raise FieldCollisionError("collision shape bounds are not the paired leaf's bounds")
        match = _match_vertices(shape, xyz_a)
        absent = _check_faces(shape, match, xyz_a, idx_a)
        target = {h: change[p] for h, p in match.items()}
        moved = {h for h, p in match.items() if change[p] != p}
        if not moved:
            raise FieldCollisionError("edited leaf moves no collision vertex")
        info = _rebuild_shape_xyz(mad, shape, target, moved)
        new_xyz[ordinal] = info["domains_xyz"]
        receipt["edited"].append({"leaf_ordinal": ordinal, "directory_index": a.dir_index,
                                  "source_triangles_absent_from_collision": absent, **info})
    if not new_xyz:
        raise FieldCollisionError("Field edit changes no collision leaf")

    at = comp["at"]
    for axis in range(3):
        root = _simd_update(mad, comp["simd"], comp["simd_count"],
                            lambda k, ax=axis: new_xyz[k][ax] if k in new_xyz else None, axis=axis)
        if _simd_update.last_leaves != len(comp["shapes"]):
            raise FieldCollisionError("compound SIMD tree does not list every leaf")
        mad.put("<f", at + 48 + 4 * axis, root[0])
        mad.put("<f", at + 64 + 4 * axis, root[1])
    lo, hi = mad.floats(at + 48, 3), mad.floats(at + 64, 3)
    radius = _f32_up(math.dist(lo, hi) / 2.0)
    mad.put("<f", at + 80, max(radius, 0.0))
    out = mad.output()
    if len(out) != len(mad_bytes):
        raise FieldCollisionError("MAD size changed")
    receipt["verified"] = verify_field_collision(out, edited_fmb, tool, stem, sorted(new_xyz))
    receipt["source_sha256"] = hashlib.sha256(mad_bytes).hexdigest()
    receipt["output_sha256"] = hashlib.sha256(out).hexdigest()
    receipt["edf6_game_qualified"] = False
    return out, receipt


def _verify_tree(mad: _Mad, nodes: int, count: int, five: bool, lo: tuple, hi: tuple, boxes: dict) -> set:
    size = 5 if five else 4
    seen = set()
    stack = [(0, lo, hi, 0)]
    while stack:
        i, plo, phi, depth = stack.pop()
        if not 0 <= i < count or depth > 64:
            raise FieldCollisionError("verify: malformed AABB tree")
        o = nodes + size * i
        parts = [decode_axis_nibbles(plo[k], phi[k], mad.d[o + k]) for k in range(3)]
        nlo, nhi = tuple(p[0] for p in parts), tuple(p[1] for p in parts)
        if five:
            internal, value = mad.d[o + 3] & 0x80, ((mad.d[o + 3] & 0x7F) << 8) | mad.d[o + 4]
        else:
            internal, value = mad.d[o + 3] & 1, mad.d[o + 3] >> 1
        if internal:
            stack += [(i + 1, nlo, nhi, depth + 1), (i + 2 * value, nlo, nhi, depth + 1)]
            continue
        seen.add(value)
        blo, bhi = boxes[value]
        if any(nlo[k] > blo[k] + VERIFY_TOLERANCE or nhi[k] < bhi[k] - VERIFY_TOLERANCE for k in range(3)):
            raise FieldCollisionError("verify: AABB tree node does not contain its geometry")
    return seen


def _verify_simd(mad: _Mad, nodes: int, count: int, boxes: dict) -> None:
    seen = set()

    def visit(n: int, depth: int):
        if not 0 < n < count or depth > 64:
            raise FieldCollisionError("verify: malformed SIMD tree")
        o = nodes + 128 * n
        total = None
        for lane in range(4):
            f = [mad.floats(o + 16 * k + 4 * lane, 1)[0] for k in range(6)]
            lo, hi = (f[0], f[2], f[4]), (f[1], f[3], f[5])
            data = mad.u32(o + 96 + 4 * lane)
            if mad.d[o + 112]:
                if lo[0] > hi[0]:
                    continue
                seen.add(data)
                inner = boxes[data]
                tol = VERIFY_TOLERANCE
            else:
                if not data:
                    continue
                inner, tol = visit(data, depth + 1), 0.0
            if any(lo[k] > inner[0][k] + tol or hi[k] < inner[1][k] - tol for k in range(3)):
                raise FieldCollisionError("verify: SIMD lane does not contain its child")
            total = (lo, hi) if total is None else (tuple(map(min, total[0], lo)), tuple(map(max, total[1], hi)))
        return total

    visit(1, 0)
    if seen != set(boxes):
        raise FieldCollisionError("verify: SIMD tree leaves drifted")


def verify_field_collision(mad_bytes: bytes, fmb: bytes, tool, stem: str, ordinals) -> dict:
    """Independent re-read: geometry against the FMB leaf, and every bounding structure."""
    mad = _Mad(mad_bytes)
    comp = _compound(mad, stem)
    leaves = _leaves(tool, fmb)
    if len(leaves) != len(comp["shapes"]):
        raise FieldCollisionError("verify: leaf count drifted")
    worst = 0.0
    triangles = 0
    for ordinal in ordinals:
        shape = _Shape(mad, comp["shapes"][ordinal])
        _o, xyz, idx = fmb_writer._geometry(tool.cmpl_decompress(leaves[ordinal].stream))
        match = _match_vertices(shape, xyz)
        _check_faces(shape, match, xyz, idx)
        worst = max(worst, max(math.dist(shape.vertices[h], p) for h, p in match.items()))
        section_boxes, prim_boxes = {}, {}
        for s, sec in enumerate(shape.sec):
            local = {}
            for p, row in enumerate(sec["rows"]):
                pts = [shape.vertices[sec["local"][i]] for i in row]
                local[p] = (tuple(map(min, *pts)), tuple(map(max, *pts)))
                prim_boxes[(s << 8) | (p << 1)] = local[p]
                triangles += 1 + (row[2] != row[3])
            lo, hi = mad.floats(sec["at"] + 16, 3), mad.floats(sec["at"] + 32, 3)
            section_boxes[s] = (lo, hi)
            nodes, count = mad.item(mad.u32(sec["at"]), "hkcdCompressedAabbCodecs::Aabb4BytesCodec")
            if _verify_tree(mad, nodes, count, False, lo, hi, local) != set(local):
                raise FieldCollisionError("verify: section tree leaves drifted")
        if _verify_tree(mad, shape.root_nodes, shape.root_count, True, shape.lo, shape.hi, section_boxes) != set(section_boxes):
            raise FieldCollisionError("verify: mesh tree leaves drifted")
        _verify_simd(mad, shape.simd, shape.simd_count, prim_boxes)
    boxes = {}
    for k, item in enumerate(comp["shapes"]):
        at, _ = mad.item(item, "hknpCompressedMeshShape")
        data, _ = mad.item(mad.u32(at + 28), "hknpCompressedMeshShapeData")
        boxes[k] = (mad.floats(data + 16, 3), mad.floats(data + 32, 3))
    _verify_simd(mad, comp["simd"], comp["simd_count"], boxes)
    lo, hi = mad.floats(comp["at"] + 48, 3), mad.floats(comp["at"] + 64, 3)
    if any(lo[k] > b[0][k] + VERIFY_TOLERANCE or hi[k] < b[1][k] - VERIFY_TOLERANCE for b in boxes.values() for k in range(3)):
        raise FieldCollisionError("verify: compound bounds do not contain a leaf")
    if mad.floats(comp["at"] + 80, 1)[0] + VERIFY_TOLERANCE < math.dist(lo, hi) / 2.0:
        raise FieldCollisionError("verify: compound bounding radius too small")
    return {"leaves": len(list(ordinals)), "triangles": triangles, "max_vertex_distance": worst}
