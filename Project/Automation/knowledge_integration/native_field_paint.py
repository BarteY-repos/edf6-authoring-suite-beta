"""P3b: terrain paint of a native Field FMB (material weights of the Mass grid).

Document `edf6_native_field_paint_v1`: `source_fmb`, `source_fmb_sha256` and `points`, each
`[leaf, point, {"material": weight 0..255}]`. `leaf` counts the geometry leaves in directory
order, `point` is `iz * (nx + 1) + ix` of that leaf's grid.

What the native files keep, checked on whole maps (docs/evidence/p3b_field_paint_2026-11-30):
- up to four cells share a grid point and all store the same weights per material (0 exceptions);
  points two leaves share are equal as well, so the editor paints both;
- an inactive slot (0xFF) has weight 0; bytes 4..15 of a cell and slots 12..15 are unused;
- descriptor +0x54 = capacity << 8 | largest number of active slots of one list (the 0xF0 flag of
  six leaves is kept); the capacity is word 0 of the leaf's shader row and never smaller than the
  number of different materials in the leaf;
- word 1 of the row is the mask of the paint modes it can draw; word 0 of the descriptor is the
  largest number of different materials in one list (98%).
The leaf order is descriptor, indices, Mass, lists, vertices to the end, so only the vertex offset
moves when lists are added. A leaf that needs more materials than its shader row can hold changes
to another row of the same file (same variant and flag, mask not smaller). When there is none, one
kind of row (the capacity and mask that the fewest leaves use) is widened in the whole table, in every
variant and flag, and its leaves name the new capacity. The game has a shader for every capacity 1..15
and mask 1..7 (MAP_FIELD_RENDER<capacity>_<mask>_14_<variant>, 315 files); rows that carry their own
shader (words 4..6, two old maps) are left alone.
"""
from __future__ import annotations

import hashlib
import struct

import native_fmb_vertex_edit as fmb_writer

FORMAT = "edf6_native_field_paint_v1"
SLOTS = 12
EMPTY = 0xFF
ROW_BYTES = 28
HEADER_WORDS = 11


class FieldPaintError(ValueError):
    pass


class NoShaderRow(FieldPaintError):
    pass


def file_tables(fmb: bytes) -> tuple[list[int], list[tuple]]:
    """(paint mode per material, shader rows)"""
    head = struct.unpack_from(f"<{HEADER_WORDS}I", fmb, 0)
    base, config_at, config_count = head[4], head[8], head[9]
    if not base or not config_count or config_at + ROW_BYTES * config_count > len(fmb):
        raise FieldPaintError("FMB has no material or shader table")
    count, relative = struct.unpack_from("<2I", fmb, base)
    modes = [struct.unpack_from("<I", fmb, base + relative + 80 * i + 0x18)[0] for i in range(count)]
    return modes, [struct.unpack_from("<7I", fmb, config_at + ROW_BYTES * i) for i in range(config_count)]


def mode_bit(mode: int) -> int:
    return 1 << min(mode, 2)


class Leaf:
    """Paint of one decoded geometry leaf."""

    def __init__(self, decoded: bytes):
        self.decoded = decoded
        fmb_writer._geometry(decoded)
        vertices, self.vertex_at = struct.unpack_from("<2I", decoded, 0x20)
        self.desc = struct.unpack_from("<I", decoded, 0x2C)[0]
        self.width = struct.unpack_from("<I", decoded, self.desc)[0]
        (self.sx, self.sz, self.nx, self.nz, self.ox, self.oz, self.profile, self.config, cells, lists,
         mass_rel, list_rel) = struct.unpack_from("<2f2I2f6I", decoded, 0x3C)
        self.mass_at, self.list_at = self.desc + mass_rel, self.desc + list_rel
        if (cells != self.nx * self.nz or not cells or not lists or
                self.mass_at + 80 * cells != self.list_at or self.list_at + 16 * lists != self.vertex_at or
                self.vertex_at + 24 * vertices != len(decoded)):
            raise FieldPaintError("unsupported order of the paint data in a leaf")
        self.mass = bytearray(decoded[self.mass_at:self.list_at])
        self.lists = [bytes(decoded[self.list_at + 16 * i:self.list_at + 16 * i + 16]) for i in range(lists)]
        if any(row[SLOTS:] != b"\xff" * 4 for row in self.lists):
            raise FieldPaintError("unsupported MaterialIDList")
        self.spare = set(range(lists)) - self._used()
        self.source_active, self.source_unique = self._widths(self.lists)

    def _used(self) -> set[int]:
        return {struct.unpack_from("<I", self.mass, at)[0] for at in range(0, len(self.mass), 80)}

    @staticmethod
    def _widths(lists: list[bytes]) -> tuple[int, int]:
        return (max(sum(m != EMPTY for m in row) for row in lists), max(len(set(row) - {EMPTY}) for row in lists))

    def cell_list(self, cell: int) -> bytes:
        index = struct.unpack_from("<I", self.mass, 80 * cell)[0]
        if index >= len(self.lists):
            raise FieldPaintError("Mass cell names an absent list")
        return self.lists[index]

    def corner(self, cell: int, corner: int) -> dict[int, int]:
        row, at = self.cell_list(cell), 80 * cell + 16 + 16 * corner
        out: dict[int, int] = {}
        for slot in range(SLOTS):
            weight = self.mass[at + slot]
            if weight:
                if row[slot] == EMPTY:
                    raise FieldPaintError("weight on an empty slot")
                out[row[slot]] = out.get(row[slot], 0) + weight
        return out

    def point_cells(self, point: int) -> list[tuple[int, int]]:
        """(cell, corner) of every cell at this grid point."""
        ix, iz = point % (self.nx + 1), point // (self.nx + 1)
        if not 0 <= iz <= self.nz or point < 0:
            raise FieldPaintError(f"paint point {point} is outside its leaf")
        return [((iz - 1 + dz) * self.nx + ix - 1 + dx, (1 - dz) * 2 + (1 - dx))
                for dz in (0, 1) for dx in (0, 1)
                if 0 <= ix - 1 + dx < self.nx and 0 <= iz - 1 + dz < self.nz]

    def point(self, point: int) -> dict[int, int]:
        values = [self.corner(c, k) for c, k in self.point_cells(point)]
        if any(v != values[0] for v in values):
            raise FieldPaintError("cells disagree at a grid point")
        return values[0]

    def paint(self, points: dict[int, dict[int, int]]) -> int:
        """Set grid points; returns the number of rewritten cells."""
        corners: dict[int, dict[int, dict[int, int]]] = {}
        for point, weights in points.items():
            if self.point(point) == weights:
                continue
            for cell, corner in self.point_cells(point):
                corners.setdefault(cell, {})[corner] = weights
        index = {row: i for i, row in reversed(list(enumerate(self.lists)))}
        for cell, changed in sorted(corners.items()):
            row = self.cell_list(cell)
            values = [changed[k] if k in changed else self.corner(cell, k) for k in range(4)]
            needed = {m for v in values for m in v}
            if not needed <= set(row[:SLOTS]):
                order = [m for m in dict.fromkeys(row) if m in needed]
                order += sorted(needed - set(order))
                if len(order) > SLOTS:
                    raise FieldPaintError("more than 12 materials meet in one cell")
                row = bytes(order) + b"\xff" * (16 - len(order))
            if row not in index:
                index[row] = len(self.lists)
                self.lists.append(row)
            at = 80 * cell
            struct.pack_into("<I", self.mass, at, index[row])
            self.mass[at + 16:at + 80] = bytes(64)
            for k, value in enumerate(values):
                for material, weight in value.items():
                    self.mass[at + 16 + 16 * k + row.index(material)] = weight
        return len(corners)

    def compact(self) -> None:
        """Every cell lists only the materials it shows; a tile that was full gets room this way."""
        index: dict[bytes, int] = {}
        lists: list[bytes] = []
        for cell in range(len(self.mass) // 80):
            values = [self.corner(cell, k) for k in range(4)]
            order = [m for m in dict.fromkeys(self.cell_list(cell)) if any(m in v for v in values)]
            row = bytes(order) + b"\xff" * (16 - len(order))
            if row not in index:
                index[row] = len(lists)
                lists.append(row)
            at = 80 * cell
            struct.pack_into("<I", self.mass, at, index[row])
            self.mass[at + 16:at + 80] = bytes(64)
            for k, value in enumerate(values):
                for material, weight in value.items():
                    self.mass[at + 16 + 16 * k + row.index(material)] = weight
        self.lists, self.spare = lists, set()

    def encode(self, modes: list[int], rows: list[tuple]) -> bytes:
        try:
            return self._encode(modes, rows)
        except NoShaderRow:
            self.compact()
            return self._encode(modes, rows)

    def _encode(self, modes: list[int], rows: list[tuple]) -> bytes:
        """The decoded leaf with this paint. Lists nothing uses any more are dropped; the descriptor
        words only grow (about 2% of the native leaves do not follow the rule and stay as they are)."""
        used = sorted(self._used() | self.spare)
        renumber = {old: new for new, old in enumerate(used)}
        mass = bytearray(self.mass)
        for c in range(len(mass) // 80):
            struct.pack_into("<I", mass, 80 * c, renumber[struct.unpack_from("<I", mass, 80 * c)[0]])
        lists = [self.lists[i] for i in used]
        active, unique = self._widths(lists)
        materials = {m for row in lists for m in row} - {EMPTY}
        if any(m >= len(modes) for m in materials):
            raise FieldPaintError("paint names a material outside the FMB table")
        mask = 0
        for m in materials:
            mask |= mode_bit(modes[m])
        self.needed = (max(len(materials), active), mask)
        config, capacity = choose_row(rows, self.config, self.profile >> 8 & 0xFF, *self.needed)
        low = self.profile & 0xFF
        flag = low & 0xF0 if low >= 0xF0 else 0
        arity = active if active > self.source_active else low & ~flag
        width = max(self.width, unique) if unique > self.source_unique else self.width
        out = bytearray(self.decoded[:self.mass_at])
        struct.pack_into("<I", out, self.desc, width)
        struct.pack_into("<2I", out, 0x54, self.profile & ~0xFFFF | capacity << 8 | flag | arity, config)
        struct.pack_into("<I", out, 0x60, len(lists))
        struct.pack_into("<I", out, 0x24, self.vertex_at + 16 * (len(lists) - (self.vertex_at - self.list_at) // 16))
        return bytes(out + mass + b"".join(lists) + self.decoded[self.vertex_at:])


def choose_row(rows: list[tuple], config: int, capacity: int, materials: int, mask: int) -> tuple[int, int]:
    """(row, capacity) for a leaf: its own if it is enough, else the smallest sufficient one."""
    if config >= len(rows) or rows[config][0] != capacity:
        raise FieldPaintError("leaf capacity does not match its shader row")
    own = rows[config]
    if materials <= own[0] and mask & ~own[1] == 0:
        return config, own[0]
    fit = [(row[0], bin(row[1]).count("1"), i) for i, row in enumerate(rows)
           if row[0] >= materials and (mask | own[1]) & ~row[1] == 0 and row[2:] == own[2:]]
    if not fit:
        raise NoShaderRow(f"the map has no terrain shader for {materials} materials in one tile")
    return min(fit)[2], min(fit)[0]


def widen(rows: list[tuple], leaves: dict[int, Leaf], needs: dict[int, tuple[int, int]]) -> tuple[list[tuple], set[int]]:
    """(rows, leaves that name another capacity): the kind of row fewest leaves use takes all `needs`."""
    if any(any(row[4:]) for row in rows):
        raise FieldPaintError("this terrain brings its own shaders; no more materials fit in one tile")
    count: dict[tuple, int] = {row[:2]: 0 for row in rows}
    for leaf in leaves.values():
        if leaf.config >= len(rows) or rows[leaf.config][0] != leaf.profile >> 8 & 0xFF:
            raise FieldPaintError("leaf capacity does not match its shader row")
        count[rows[leaf.config][:2]] += 1
    used = {tuple(rows[leaves[i].config][:2]) for i in needs}
    shapes = {tuple(rows[leaves[i].config][2:]) for i in needs}  # variant and flag, which a leaf keeps
    kind = min((k for k in count if shapes <= {tuple(row[2:]) for row in rows if row[:2] == k}),
               key=lambda k: (count[k], -k[0], k))
    capacity = max([kind[0]] + [n for n, _m in needs.values()])
    mask = kind[1]
    for k in used:
        mask |= k[1]
    for _n, m in needs.values():
        mask |= m
    if capacity > SLOTS:
        raise FieldPaintError("more than 12 materials meet in one tile")
    new = [(capacity, mask) + tuple(row[2:]) if row[:2] == kind else row for row in rows]
    return new, {i for i, leaf in leaves.items() if rows[leaf.config][:2] == kind}


def apply_paint(fmb: bytes, tool, points: list) -> tuple[bytes, dict]:
    """Paint an FMB (after a height edit if there is one). Geometry and the bbox tree stay."""
    by_leaf: dict[int, dict[int, dict[int, int]]] = {}
    for entry in points:
        try:
            leaf, point, weights = entry
            value = {int(m): int(w) for m, w in dict(weights).items()}
        except (TypeError, ValueError) as exc:
            raise FieldPaintError("damaged paint point") from exc
        if type(leaf) is not int or type(point) is not int or not value or len(value) > SLOTS:
            raise FieldPaintError("damaged paint point")
        if any(not 0 <= m < EMPTY or not 1 <= w <= 255 for m, w in value.items()) or not 240 <= sum(value.values()) <= 255:
            raise FieldPaintError("paint weights must be 1..255 and sum to 240..255")
        if point in by_leaf.setdefault(leaf, {}):
            raise FieldPaintError("duplicate paint point")
        by_leaf[leaf][point] = value
    if not by_leaf:
        raise FieldPaintError("paint edit has no points")
    original = tool.parse_fmb(fmb)
    tail = fmb_writer._source_tail(tool, original, fmb)
    modes, rows = file_tables(fmb)
    leaves = [record for record in original.records if record.kind == "W"]
    changed: dict[int, bytes] = {}
    cells = 0
    painted: dict[int, Leaf] = {}
    needs: dict[int, tuple[int, int]] = {}
    for ordinal, wanted in sorted(by_leaf.items()):
        if not 0 <= ordinal < len(leaves):
            raise FieldPaintError("paint point names an absent leaf")
        decoded = tool.cmpl_decompress(leaves[ordinal].stream)
        leaf = Leaf(decoded)
        if leaf.encode(modes, rows) != decoded:
            raise FieldPaintError("this leaf's paint data is not in the known form")
        cells += leaf.paint(wanted)
        painted[ordinal] = leaf
        try:
            leaf.encode(modes, rows)
        except NoShaderRow:
            needs[ordinal] = leaf.needed
    widened: set[int] = set()
    if needs:
        every = {i: painted.get(i) or Leaf(tool.cmpl_decompress(record.stream)) for i, record in enumerate(leaves)}
        rows, widened = widen(rows, every, needs)
        at = struct.unpack_from("<I", fmb, 32)[0]
        fmb = bytearray(fmb)
        for i, row in enumerate(rows):
            struct.pack_into("<7I", fmb, at + ROW_BYTES * i, *row)
        fmb = bytes(fmb)
        original = tool.parse_fmb(fmb)
        tail = fmb_writer._source_tail(tool, original, fmb)
        for i in widened:
            leaf = every[i]
            leaf.profile = leaf.profile & ~0xFF00 | rows[leaf.config][0] << 8
            decoded = bytearray(leaf.decoded)
            struct.pack_into("<I", decoded, 0x54, leaf.profile)
            leaf.decoded = bytes(decoded)
            if i not in painted:
                changed[leaves[i].dir_index] = leaf.decoded
    for ordinal, wanted in sorted(by_leaf.items()):
        decoded = tool.cmpl_decompress(leaves[ordinal].stream)
        new = painted[ordinal].encode(modes, rows)
        check = Leaf(new)
        if any(check.point(p) != w for p, w in wanted.items()):
            raise FieldPaintError("painted weights did not survive")
        if new != decoded:
            changed[leaves[ordinal].dir_index] = new
    if not changed:
        raise FieldPaintError("paint edit changes nothing")
    streams = {}
    for (directory, new), stream in zip(changed.items(), fmb_writer._in_parallel(
            fmb_writer._encode_leaf, list(changed.values()))):
        if tool.cmpl_decompress(stream) != new:
            raise FieldPaintError("CMPL encode/decode changed a leaf")
        streams[directory] = stream
    out = bytearray(tool.rebuild_source_topology(original, lambda i, stream: streams.get(i, stream)) + tail)
    # Header word 10 is the largest decoded leaf of the file.
    largest = struct.unpack_from("<I", fmb, 40)[0]
    longest = max([largest, *map(len, changed.values())])
    struct.pack_into("<I", out, 40, longest)
    out = bytes(out)
    fmb_writer._verify_tail_block(fmb, out, tail)
    again = tool.parse_fmb(out)
    if len(again.records) != len(original.records) or not tool.verify_tree(again)["valid_postorder"]:
        raise FieldPaintError("painted FMB is structurally invalid")
    for before, after in zip(original.records, again.records):
        if before.kind != after.kind or before.bbox != after.bbox:
            raise FieldPaintError("painted FMB changed its directory")
        if before.kind == "W":
            want = changed.get(before.dir_index)
            if want is None and before.stream != after.stream:
                raise FieldPaintError("an unpainted leaf changed")
            if want is not None and tool.cmpl_decompress(after.stream) != want:
                raise FieldPaintError("a painted leaf changed after the rebuild")
    return out, {"paint_points": len(points), "painted_leaves": len(changed), "painted_cells": cells,
                 "largest_leaf_bytes": longest, "shader_rows_widened": len(widened) if needs else 0, "output_sha256": hashlib.sha256(out).hexdigest(),
                 "edf6_game_qualified": False}
