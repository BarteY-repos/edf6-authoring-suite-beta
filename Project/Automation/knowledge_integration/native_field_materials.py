"""Terrain materials of every map, usable in any native map copy.

Checked on all 46 game FMBs and the arrays of all 22 maps that have them (read only,
docs/evidence/field_materials_2026-12-02):
- the material section (header word 4) is exactly `{count, 16, orientations, 16 + 80 * count}`, the
  80-byte material records and the 32-byte orientation records, so it can grow: the sections behind it
  move as one block and the header words 5, 6 and 8 with them;
- a record holds only indices: three (colour, multiplier) orientation pairs, the paint mode, three colour,
  multiplier and normal layers (-1 = as in set 0 or unused), a correction and the paint tool's colour;
- colour arrays are 2048 BC1 (and 512 in `.lod`), normal arrays 2048 BC1 or BC3 (128 in `.lod`); the header
  differs only in the layer count. Two maps keep a single normal layer in a plain DDS;
- the layers of the `.lod` arrays have the same numbers as the full ones.
BC1 normal layers keep X in red, BC3 ones in alpha; the shader multiplies both.

A layer added to a compressed array keeps the game's own compressed bytes; only the header literal and the
new tail differ, so no 20-50 MB array is compressed again. Whether the game draws an added record and layer
is not known until it is tried in the game.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import tempfile
import struct
import sys
import zlib
from pathlib import Path

import native_field_fork as nff  # also puts the CompilerRuntime on the path
import native_foreign_models as models

MATERIAL, ORIENTATION = 80, 32
CATALOG_SCHEMA = "edf6-native-field-material-catalog-v1"
BLOCK = {71: 8, 77: 16}  # BC1, BC3
CLASSIC = {b"DXT1": 71, b"DXT5": 77}
MAX_MATERIALS = 255


class FieldMaterialError(ValueError):
    pass


# --- FMB material section ---------------------------------------------------------------------------

class Table:
    """The material section of an FMB."""

    def __init__(self, fmb: bytes):
        head = struct.unpack_from("<11I", fmb, 0)
        self.base = head[4]
        if not self.base:
            raise FieldMaterialError("the FMB has no materials")
        self.end = min(o for o in (head[5], head[6], head[8], len(fmb)) if o > self.base)
        count, at, orientations, orientation_at = struct.unpack_from("<4I", fmb, self.base)
        size = 16 + MATERIAL * count + ORIENTATION * orientations
        if at != 16 or orientation_at != 16 + MATERIAL * count or self.base + size != self.end:
            raise FieldMaterialError("unknown layout of the material section")
        at += self.base
        self.records = [bytes(fmb[at + MATERIAL * i:at + MATERIAL * (i + 1)]) for i in range(count)]
        at = self.base + orientation_at
        self.orientations = [bytes(fmb[at + ORIENTATION * i:at + ORIENTATION * (i + 1)]) for i in range(orientations)]

    def encode(self) -> bytes:
        count = len(self.records)
        return (struct.pack("<4I", count, 16, len(self.orientations), 16 + MATERIAL * count)
                + b"".join(self.records) + b"".join(self.orientations))


class Record:
    def __init__(self, raw: bytes):
        v = struct.unpack("<6iI9i", raw[:64])
        self.pairs = [list(v[2 * i:2 * i + 2]) for i in range(3)]
        self.mode = v[6]
        self.color, self.multiplier, self.normal = list(v[7:10]), list(v[10:13]), list(v[13:16])
        self.rest = raw[64:]

    def encode(self) -> bytes:
        return struct.pack("<6iI9i", *[x for p in self.pairs for x in p], self.mode,
                           *self.color, *self.multiplier, *self.normal) + self.rest


def with_table(fmb: bytes, table: Table) -> bytes:
    """The FMB with another material section; everything behind it moves."""
    body = table.encode()
    delta = len(body) - (table.end - table.base)
    if delta % 16:
        raise FieldMaterialError("the material section changed its alignment")
    out = bytearray(fmb[:table.base] + body + fmb[table.end:])
    for at in (20, 24, 32):
        offset = struct.unpack_from("<I", fmb, at)[0]
        if offset > table.base:
            struct.pack_into("<I", out, at, offset + delta)
    return bytes(out)


# --- texture arrays -----------------------------------------------------------------------------------

def array_info(dds: bytes) -> dict:
    if len(dds) < 148 or dds[:4] != b"DDS ":
        raise FieldMaterialError("not a DDS array")
    height, width = struct.unpack_from("<II", dds, 12)
    mips = struct.unpack_from("<I", dds, 28)[0]
    if dds[84:88] == b"DX10":
        kind, dimension, misc, layers = struct.unpack_from("<4I", dds, 128)
        offset = 148
        if dimension != 3 or misc:
            raise FieldMaterialError("not a 2D texture array")
    else:
        kind, layers, offset = CLASSIC.get(dds[84:88]), 1, 128
    if kind not in BLOCK:
        raise FieldMaterialError("unsupported format of a terrain texture array")
    sizes = [max(1, ((width >> m) + 3) // 4) * max(1, ((height >> m) + 3) // 4) * BLOCK[kind] for m in range(mips)]
    return {"width": width, "height": height, "mips": mips, "format": kind, "layers": layers, "offset": offset,
            "sizes": sizes, "layer": sum(sizes)}


def grown_header(dds: bytes, layers: int) -> bytes:
    info = array_info(dds[:148])
    head = bytearray(dds[:128])
    head[84:88] = b"DX10"
    return bytes(head) + struct.pack("<5I", info["format"], 3, 0, layers, 0)


def _split(data: bytes):
    """Every BC1 block as (c0, c1, indices); numpy, also for BC3 colour halves."""
    import numpy as np  # noqa: PLC0415
    words = np.frombuffer(data, dtype="<u2").reshape(-1, 4)
    return words[:, 0].astype(np.int32), words[:, 1].astype(np.int32), words[:, 2].astype(np.uint32) | words[:, 3].astype(np.uint32) << 16


def _colors(c0, c1, indices, always_four: bool):
    """(blocks, 16, 3) 0..255 of BC1 colour blocks."""
    import numpy as np  # noqa: PLC0415

    def rgb(c):
        r, g, b = c >> 11 & 31, c >> 5 & 63, c & 31
        return np.stack([r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2], axis=1)

    a, b = rgb(c0), rgb(c1)
    four = np.ones(len(c0), dtype=bool) if always_four else c0 > c1
    palette = np.zeros((len(c0), 4, 3), dtype=np.int32)
    palette[:, 0], palette[:, 1] = a, b
    palette[:, 2] = np.where(four[:, None], (2 * a + b) // 3, (a + b) // 2)
    palette[:, 3] = np.where(four[:, None], (a + 2 * b) // 3, 0)
    pick = (indices[:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3
    return np.take_along_axis(palette, pick[:, :, None].astype(np.int64), axis=1)


def _alphas(data: bytes):
    """(blocks, 16) 0..255 of the alpha halves of BC3 blocks."""
    import numpy as np  # noqa: PLC0415
    rows = np.frombuffer(data, dtype=np.uint8).reshape(-1, 16)[:, :8].astype(np.int64)
    a, b = rows[:, 0], rows[:, 1]
    palette = np.zeros((len(rows), 8), dtype=np.int64)
    palette[:, 0], palette[:, 1] = a, b
    eight = a > b
    for k in range(1, 7):
        wide = ((7 - k) * a + k * b) // 7
        narrow = ((5 - k) * a + k * b) // 5 if k < 5 else (0 * a if k == 5 else 0 * a + 255)
        palette[:, k + 1] = np.where(eight, wide, narrow)
    bits = sum(rows[:, 2 + k].astype(np.uint64) << np.uint64(8 * k) for k in range(6))
    pick = (bits[:, None] >> (3 * np.arange(16, dtype=np.uint64))) & np.uint64(7)
    return np.take_along_axis(palette, pick.astype(np.int64), axis=1)


def _encode_bc1(pixels) -> bytes:
    """Four-colour BC1 of (blocks, 16, 3): the ends lie on the main axis of each block."""
    import numpy as np  # noqa: PLC0415
    p = pixels.astype(np.float32)
    mean = p.mean(axis=1, keepdims=True)
    d = p - mean
    cov = np.einsum("bij,bik->bjk", d, d)
    axis = np.ones((len(p), 3), dtype=np.float32)
    axis[:, 0] += cov[:, 0, 1] * 0 + 0.01
    for _ in range(6):
        axis = np.einsum("bjk,bk->bj", cov, axis)
        axis /= np.maximum(np.abs(axis).max(axis=1, keepdims=True), 1e-6)
    length = np.maximum((axis * axis).sum(axis=1, keepdims=True), 1e-9)
    t = np.einsum("bij,bj->bi", d, axis) / length
    ends = [np.clip(mean[:, 0] + axis * t.max(axis=1, keepdims=True), 0, 255),
            np.clip(mean[:, 0] + axis * t.min(axis=1, keepdims=True), 0, 255)]

    def pack(c):
        q = [np.rint(c[:, k] * n / 255).astype(np.int32) for k, n in enumerate((31, 63, 31))]
        return q[0] << 11 | q[1] << 5 | q[2]

    c0, c1 = pack(ends[0]), pack(ends[1])
    c0, c1 = np.maximum(c0, c1), np.minimum(c0, c1)
    palette = np.stack([_colors(c0, c1, np.full(len(c0), v * 0x55555555, dtype=np.uint32), True)[:, 0] for v in range(4)], axis=1)
    error = ((p[:, :, None, :] - palette[:, None, :, :]) ** 2).sum(axis=3)
    pick = error.argmin(axis=2).astype(np.uint32)
    pick[c0 == c1] = 0  # such a block is read in the other mode
    indices = (pick << (2 * np.arange(16, dtype=np.uint32))).sum(axis=1).astype(np.uint32)
    out = np.zeros((len(p), 4), dtype="<u2")
    out[:, 0], out[:, 1], out[:, 2], out[:, 3] = c0, c1, indices & 0xFFFF, indices >> 16
    return out.tobytes()


def convert_normal(layer: bytes, source: int, target: int) -> bytes:
    """A normal layer in the block format of another map's array."""
    import numpy as np  # noqa: PLC0415
    if source == target:
        return layer
    out = []
    step = 1 << 16  # blocks at a time
    for at in range(0, len(layer), step * BLOCK[source]):
        part = layer[at:at + step * BLOCK[source]]
        if source == 77:
            rows = np.frombuffer(part, dtype=np.uint8).reshape(-1, 16)
            pixels = _colors(*_split(rows[:, 8:].tobytes()), True).copy()
            pixels[:, :, 0] = (pixels[:, :, 0] * _alphas(part) + 127) // 255
            pixels[:, :, 2] = 0
            out.append(_encode_bc1(pixels))
        else:
            c0, c1, indices = _split(part)
            blocks = np.zeros((len(c0), 16), dtype=np.uint8)
            blocks[:, 0] = blocks[:, 1] = 255  # opaque
            color = np.frombuffer(part, dtype=np.uint8).reshape(-1, 8).copy()
            three = c0 <= c1  # BC3 has no three-colour mode
            if three.any():
                again = _encode_bc1(_colors(c0[three], c1[three], indices[three], False))
                color[three] = np.frombuffer(again, dtype=np.uint8).reshape(-1, 8)
            blocks[:, 8:] = color
            out.append(blocks.tobytes())
    return b"".join(out)


# --- compressed streams -------------------------------------------------------------------------------

HEAD = 148 + 4096 + 18  # behind it no token of a stream can refer to the DDS header


def _tokens(stream: bytes):
    """(end of the stream, its last flag byte, tokens in the last group, bytes, (position, bytes) of the
    first group behind HEAD). The codec's own decoder gives the data; this only walks the tokens."""
    size = struct.unpack_from(">I", stream, 4)[0]
    at, out, flag_at, used, bits = 8, 0, 0, 8, 0
    first = None
    n = len(stream)
    while out < size and at < n:
        if used == 8:
            if first is None and out >= HEAD:
                first = (at, out)
            flag_at, used = at, 0
            bits = stream[at]
            at += 1
            if bits == 0xFF and out + 8 <= size:
                at, out, used = at + 8, out + 8, 8
                continue
        if bits >> used & 1:
            at, out = at + 1, out + 1
        else:
            out += (stream[at + 1] & 15) + 3
            at += 2
        used += 1
    if out < size:
        raise FieldMaterialError("truncated compressed texture")
    return at, flag_at, used, out, first


def _literal_groups(data: bytes) -> bytes:
    whole = len(data) // 8
    body = bytearray(9 * whole)
    body[0::9] = b"\xff" * whole
    for k in range(8):
        body[k + 1::9] = data[k:8 * whole:8]
    rest = data[8 * whole:]
    return bytes(body) + (bytes([(1 << len(rest)) - 1]) + rest if rest else b"")


def _literal_head(data: bytes) -> bytes:
    """`data` as whole groups: literals, and one copy of zeros so that their number is a multiple of 8."""
    extra = len(data) % 8
    if not extra:
        return _literal_groups(data)
    length = extra + 1 if extra > 1 else 10
    if data[32:72] != bytes(40):  # the reserved words of the DDS header
        raise FieldMaterialError("unexpected DDS header")
    token = ((0xFEE + 32) & 0xFFF) << 4 | (length - 3)
    front, back = data[:48], data[48 + length:]
    out = bytearray(_literal_groups(front))  # 6 whole groups, then the copy opens one
    out.append(0xFE)
    out += struct.pack(">H", token) + back[:7]
    return bytes(out) + _literal_groups(back[7:])


def append_to_stream(stream: bytes, old: bytes, new: bytes) -> bytes:
    """`new` starts like `old` except for its header; the old stream is kept, its start and the rest are literal."""
    from cmpl_tool import compress_exact, decompress  # noqa: PLC0415
    end, flag_at, used, length, first = _tokens(stream)
    grown = len(new) - len(old)
    try:
        if first is not None and length == len(old) and new[148:len(old)] == old[148:]:
            out = bytearray(b"CMPL" + struct.pack(">I", len(new)) + _literal_head(new[:first[1]]))
            moved = len(out) - first[0]
            out += stream[first[0]:end]
            tail = new[len(old):]
            at = 0
            while used < 8 and at < len(tail):  # the last group has room
                out[flag_at + moved] |= 1 << used
                out.append(tail[at])
                used, at = used + 1, at + 1
            out = bytes(out) + _literal_groups(tail[at:])
            if grown >= 0 and decompress(out) == new:
                return out
    except FieldMaterialError:
        pass
    out = compress_exact(new)
    if decompress(out) != new:
        raise FieldMaterialError("compressed texture does not read back")
    return out


def layer_identity(kind: str, full: bytes, lod: bytes) -> tuple[str, bytes, bytes]:
    """The material slice identifies a pair of HD and LOD mip chains."""
    return kind, hashlib.sha256(full).digest(), hashlib.sha256(lod).digest()


class Arrays:
    """The terrain texture arrays of the map the copy is made from; layers are only added."""

    def __init__(self, rab: bytes, family: str):
        import rab_tool  # noqa: PLC0415
        from cmpl_tool import decompress  # noqa: PLC0415
        self._decompress = decompress
        entries = {e["name"].casefold(): e for e in rab_tool.parse_ssa_bytes(rab)["entries"]}
        self.raw: dict[str, bytes] = {}
        self.added: dict[str, list[bytes]] = {}
        for suffix in nff.TEXTURE_SUFFIXES:
            entry = entries.get(family.lower() + suffix)
            if entry is None or entry["blob"][:4] != b"CMPL":
                raise FieldMaterialError(f"{family} has no {suffix[1:]} array; no material can be added")
            self.raw[suffix] = decompress(entry["blob"])
        self.info = {s: array_info(d) for s, d in self.raw.items()}
        for name, info in self.info.items():
            if info["layers"] <= 0 or len(self.raw[name]) != info["offset"] + info["layers"] * info["layer"]:
                raise FieldMaterialError(f"incomplete {family}{name} array")
        self.known = {}
        for kind in ("color", "normal"):
            full, lod = f"_{kind}.dds", f"_{kind}.lod.dds"
            if self.info[full]["layers"] != self.info[lod]["layers"] or self.info[full]["format"] != self.info[lod]["format"]:
                raise FieldMaterialError(f"the {kind} arrays of {family} do not match")
            full_info, lod_info = self.info[full], self.info[lod]
            for i in range(full_info["layers"]):
                hd_at = full_info["offset"] + i * full_info["layer"]
                lod_at = lod_info["offset"] + i * lod_info["layer"]
                hd_slice = self.raw[full][hd_at:hd_at + full_info["layer"]]
                lod_slice = self.raw[lod][lod_at:lod_at + lod_info["layer"]]
                self.known.setdefault(layer_identity(kind, hd_slice, lod_slice), i)
            self.added[full], self.added[lod] = [], []

    def normal_format(self) -> int:
        return self.info["_normal.dds"]["format"]

    def layer(self, kind: str, full: bytes, lod: bytes) -> int:
        names = (f"_{kind}.dds", f"_{kind}.lod.dds")
        for name, data in zip(names, (full, lod)):
            if len(data) != self.info[name]["layer"]:
                raise FieldMaterialError(f"a {kind} texture has another size")
        key = layer_identity(kind, full, lod)
        if key not in self.known:
            self.known[key] = self.info[names[0]]["layers"] + len(self.added[names[0]])
            self.added[names[0]].append(full)
            self.added[names[1]].append(lod)
        return self.known[key]

    def write(self, rab: bytes, family: str) -> tuple[bytes, dict]:
        """The copy's RAB with the longer arrays under its own name (after any replaced pictures)."""
        import rab_tool  # noqa: PLC0415
        if not any(self.added.values()):
            return rab, {}
        parsed = rab_tool.parse_ssa_bytes(rab)
        entries = [dict(e) for e in parsed["entries"]]
        report = {}
        for suffix, layers in self.added.items():
            if not layers:
                continue
            found = [e for e in entries if e["name"].casefold() == family.lower() + suffix]
            if len(found) != 1:
                raise FieldMaterialError(f"the copy has no {family}{suffix}")
            old = self._decompress(found[0]["blob"])
            count = array_info(old)["layers"] + len(layers)
            new = grown_header(old, count) + old[array_info(old)["offset"]:] + b"".join(layers)
            found[0]["blob"] = append_to_stream(found[0]["blob"], old, new)
            report[found[0]["name"]] = count
        out = rab_tool.build_ssa(entries, parsed["ver"], parsed["types"], preserve_order=True)
        check = rab_tool.parse_ssa_bytes(out)["entries"]
        for a, b, source in zip(entries, check, parsed["entries"]):
            if (a["name"], a["tidx"], a["hd"], a["blob"]) != (b["name"], b["tidx"], b["hd"], b["blob"]) or (
                    a["name"] not in report and b["blob"] != source["blob"]):
                raise FieldMaterialError(f"RAB entry {a['name']} changed unexpectedly")
        if len(check) != len(entries):
            raise FieldMaterialError("RAB entry count changed")
        return out, report


# --- materials of the game ------------------------------------------------------------------------------

class Game:
    """The game archives, read only."""

    def __init__(self, game_dir):
        self.catalog = models._tool("native_game_catalog")
        self.entries = {}
        for archive in self.catalog.v1_index.discover_archives(Path(game_dir)):
            for e in self.catalog.cpk.index(archive).get("entries", []):
                path = e.path.replace("\\", "/").upper()
                if path.startswith("MAP/") and path.count("/") == 1:
                    self.entries.setdefault(path[4:], (archive, e))
        self._fmb = {}
        self._rab = {}
        self._plain = {}

    def read(self, name: str) -> bytes:
        found = self.entries.get(name.upper())
        if found is None:
            raise FieldMaterialError(f"{name} is not in the game archives")
        return self.catalog.cpk.read_entry({"path": str(found[0])}, found[1])

    def fmb(self, name: str) -> Table:
        if name.upper() not in self._fmb:
            self._fmb[name.upper()] = Table(self.read(name))
        return self._fmb[name.upper()]

    def array(self, family: str, suffix: str, layers: int | None = None) -> bytes:
        """The array, or at least its first `layers`: the big ones are slow to unpack."""
        key = (family.upper(), suffix)
        if key not in self._rab:
            import rab_tool  # noqa: PLC0415
            blobs = {e["name"].casefold(): e["blob"] for e in rab_tool.parse_ssa_bytes(self.read(f"{family}.RAB"))["entries"]}
            for s in nff.TEXTURE_SUFFIXES:
                blob = blobs.get(family.lower() + s)
                self._rab[(family.upper(), s)] = blob
        blob = self._rab[key]
        if blob is None:
            raise FieldMaterialError(f"{family} has no {suffix[1:]} array")
        if blob[:4] != b"CMPL":
            return blob
        from cmpl_tool import decompress  # noqa: PLC0415
        size = struct.unpack_from(">I", blob, 4)[0]
        if layers is not None:
            info = array_info(decompress(blob[:4] + struct.pack(">I", min(size, 148)) + blob[8:8192]))
            size = min(size, info["offset"] + layers * info["layer"])
        plain = self._plain.get(key, b"")
        if len(plain) < size:
            plain = self._plain[key] = decompress(blob[:4] + struct.pack(">I", size) + blob[8:])
        return plain

    def layer(self, family: str, kind: str, index: int) -> tuple[bytes, bytes, int]:
        out = []
        formats = []
        for suffix in (f"_{kind}.dds", f"_{kind}.lod.dds"):
            dds = self.array(family, suffix, index + 1)
            info = array_info(dds)
            if not 0 <= index < info["layers"]:
                raise FieldMaterialError(f"{family} has no {kind} layer {index}")
            at = info["offset"] + index * info["layer"]
            chain = dds[at:at + info["layer"]]
            if len(chain) != info["layer"]:
                raise FieldMaterialError(f"incomplete {family}{suffix} layer {index}")
            out.append(chain)
            formats.append(info["format"])
        if formats[0] != formats[1]:
            raise FieldMaterialError(f"the {kind} HD/LOD formats of {family} do not match")
        return out[0], out[1], formats[0]


def used_sets(record: Record) -> list[int]:
    """The sets the game reads: 1 and 2 repeat set 0 when their colour layer is -1."""
    if record.mode < 2:
        return [0]
    return [0] + [i for i in (1, 2) if record.color[i] >= 0]


def add(table: Table, donor: Table, index: int, game: Game, family: str, arrays: Arrays) -> int:
    """The material's number in `table`, added when the same one is not there yet."""
    if not 0 <= index < len(donor.records):
        raise FieldMaterialError(f"the terrain has no material {index}")
    record = Record(donor.records[index])
    sets = used_sets(record)

    def orientation(i: int) -> int:
        if i < 0:
            return -1
        raw = donor.orientations[i]
        if raw not in table.orientations:
            table.orientations.append(raw)
        return table.orientations.index(raw)

    for s in range(3):
        if s not in sets:
            record.pairs[s], record.color[s], record.multiplier[s], record.normal[s] = [-1, -1], -1, -1, -1
            continue
        record.pairs[s] = [orientation(i) for i in record.pairs[s]]
        for kind, row in (("color", record.color), ("color", record.multiplier), ("normal", record.normal)):
            if row[s] < 0:
                continue
            full, lod, source = game.layer(family, kind, row[s])
            if kind == "normal" and source != arrays.normal_format():
                full, lod = (convert_normal(d, source, arrays.normal_format()) for d in (full, lod))
            row[s] = arrays.layer(kind, full, lod)
    raw = record.encode()
    for i, old in enumerate(table.records):
        if old[:68] == raw[:68]:  # the rest is the paint tool's colour
            return i
    if len(table.records) >= MAX_MATERIALS:
        raise FieldMaterialError("a terrain can name 255 materials at most")
    table.records.append(raw)
    return len(table.records) - 1


AUTHORED_PREVIEW_REVISION = "native-field-png-tga-v2"


def _authored_bytes(intent: dict, kind: str) -> bytes:
    path = Path(intent[kind])
    if not path.is_absolute() or path.suffix.casefold() not in (".png", ".tga"):
        raise FieldMaterialError(f"authored {kind} requires an absolute PNG/TGA path")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != intent[kind + "_sha256"]:
        raise FieldMaterialError(f"authored {kind} source changed")
    return data


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def snapshot_authored(intent: dict, directory: Path) -> dict:
    """Copy the selected sources into the saved scene's owned source directory."""
    result = dict(intent)
    for kind in ("color", "normal"):
        data = _authored_bytes(intent, kind)
        name = intent[kind + "_sha256"] + Path(intent[kind]).suffix.casefold()
        target = directory.resolve() / name
        if target.exists():
            if target.read_bytes() != data:
                raise FieldMaterialError(f"authored source snapshot has changed: {target}")
        else:
            _write_atomic(target, data)
        result[kind] = str(target)
    return result


def _authored_scale(intent: dict) -> float:
    try:
        scale = struct.unpack("<f", struct.pack("<f", float(intent.get("scale_m", 20.0))))[0]
    except (ValueError, TypeError, OverflowError, struct.error) as exc:
        raise FieldMaterialError("invalid authored texture repeat") from exc
    if not math.isfinite(scale) or scale <= 0.0:
        raise FieldMaterialError("authored texture repeat must be positive and finite")
    return scale


def _authored_preview_doc(normal_format: int, scale: float) -> dict:
    backend = Path(__file__).resolve().parents[2] / "Source" / "Backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    import authoring_suite_terrain3d_fmep_arrays as encoder
    color_size = encoder.fta.expected_bc_payload_bytes(2048, 2048, 12, 1, BLOCK[71])
    normal_size = encoder.fta.expected_bc_payload_bytes(2048, 2048, 12, 1, BLOCK[normal_format])
    return {"mode": 0, "correction": 6.0,
            "orientations": [[90.0, 0.0, 0.0, scale, scale, scale, 0.0, 0.0]],
            "sets": [{"pair": [0, 0], "color": "color.bin", "multiplier": "detail.bin",
                      "normal": "normal.bin"}, None, None],
            "files": {"color.bin": color_size, "detail.bin": color_size, "normal.bin": normal_size}}


def compile_authored(intent: dict, normal_format: int) -> tuple[dict, dict]:
    """Compile source-owned images using the retained Field DDS encoder."""
    backend = Path(__file__).resolve().parents[2] / "Source" / "Backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    import authoring_suite_terrain3d_fmep_arrays as encoder
    import field_texture_array as fta
    scale = _authored_scale(intent)
    images = {}
    for kind in ("color", "normal"):
        _authored_bytes(intent, kind)
        images[kind] = encoder._load_png_or_tga_rgba(Path(intent[kind]))
        _authored_bytes(intent, kind)
    color = encoder._encode_slice_mip_chain(
        encoder._resize_or_tile_rgba(images["color"], 2048, "bilinear"), 12,
        dxgi=71, is_normal=False)
    normal = encoder._encode_slice_mip_chain(
        encoder._resize_or_tile_rgba(encoder._swizzle_gl_normal_to_edf6_field(images["normal"]), 2048, "bilinear"),
        12, dxgi=77, is_normal=True)
    normal = convert_normal(normal, 77, normal_format)
    white = fta.BC1_WHITE * (len(color) // 8)
    payloads = {}
    for name, kind, full, size, mips, fmt in (
            ("color", "color", color, 512, 10, 71),
            ("detail", "color", white, 512, 10, 71),
            ("normal", "normal", normal, 128, 8, normal_format)):
        suffix = fta.expected_bc_payload_bytes(size, size, mips, 1, BLOCK[fmt])
        payloads[name] = (kind, full, full[-suffix:])
    doc = _authored_preview_doc(normal_format, scale)
    if doc["files"] != {name + ".bin": len(row[1]) for name, row in payloads.items()}:
        raise FieldMaterialError("authored texture mip chain size mismatch")
    return doc, payloads


def fetch_authored(intent: dict, normal_format: int, output: Path) -> dict:
    for kind in ("color", "normal"):
        _authored_bytes(intent, kind)
    scale = _authored_scale(intent)
    identity = {"revision": AUTHORED_PREVIEW_REVISION, "normal_format": normal_format, "scale_m": scale,
                "color_sha256": intent["color_sha256"], "normal_sha256": intent["normal_sha256"]}
    sidecar = output / "material.json"
    try:
        cached = json.loads(sidecar.read_text(encoding="utf-8"))
        hashes = cached["preview_sha256"]
        expected = _authored_preview_doc(normal_format, scale)
        if (cached["preview_identity"] == identity
                and all(cached.get(key) == value for key, value in expected.items())
                and set(hashes) == {"color.bin", "detail.bin", "normal.bin"}
                and all((output / name).stat().st_size == expected["files"][name]
                        and hashlib.sha256((output / name).read_bytes()).hexdigest() == digest
                        for name, digest in hashes.items())):
            return {"files": len(hashes), "reused": True}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    doc, payloads = compile_authored(intent, normal_format)
    doc["preview_identity"] = identity
    doc["preview_sha256"] = {}
    for name, (_, full, _) in payloads.items():
        filename = name + ".bin"
        _write_atomic(output / filename, full)
        doc["preview_sha256"][filename] = hashlib.sha256(full).hexdigest()
    _write_atomic(sidecar, json.dumps(doc).encode("utf-8"))
    return {"files": len(payloads), "reused": False}


def add_authored(table: Table, intent: dict, arrays: Arrays) -> int:
    doc, payloads = compile_authored(intent, arrays.normal_format())
    orientation = struct.pack("<8f", *doc["orientations"][0])
    if orientation not in table.orientations:
        table.orientations.append(orientation)
    ori = table.orientations.index(orientation)
    ids = {name: arrays.layer(*row) for name, row in payloads.items()}
    record = Record(table.records[0])
    record.mode = 0
    record.pairs = [[ori, ori], [-1, -1], [-1, -1]]
    record.color = [ids["color"], -1, -1]
    record.multiplier = [ids["detail"], -1, -1]
    record.normal = [ids["normal"], -1, -1]
    record.rest = struct.pack("<4f", 6.0, 1.0, 1.0, 1.0)
    raw = record.encode()
    for i, existing in enumerate(table.records):
        if existing[:68] == raw[:68]:
            return i
    if len(table.records) >= MAX_MATERIALS:
        raise FieldMaterialError("a terrain can name 255 materials at most")
    table.records.append(raw)
    return len(table.records) - 1


def extend(fmb: bytes, wanted: list[dict], points: list, game: Game, arrays: Arrays) -> tuple[bytes, list, dict]:
    """(FMB, points, report). In `points` the materials behind the FMB's own are the entries of `wanted`,
    in order; the ones that are painted get real numbers."""
    table = Table(fmb)
    own = len(table.records)
    used = sorted({int(m) for p in points for m in dict(p[2])})
    numbers = {}
    for m in used:
        if m < own:
            numbers[m] = m
            continue
        if m - own >= len(wanted):
            raise FieldMaterialError("paint names a material outside its list")
        w = wanted[m - own]
        if "authored" in w:
            numbers[m] = add_authored(table, w["authored"], arrays)
            continue
        try:
            family, name, index = str(w["family"]), str(w["fmb"]), int(w["index"])
        except (TypeError, KeyError, ValueError) as exc:
            raise FieldMaterialError("damaged list of added materials") from exc
        numbers[m] = add(table, game.fmb(name), index, game, family, arrays)
    out = with_table(fmb, table) if len(table.records) != own else fmb
    renamed = []
    for leaf, point, weights in points:
        value: dict[str, int] = {}
        for m, w in dict(weights).items():
            key = str(numbers[int(m)])
            value[key] = min(255, value.get(key, 0) + int(w))
        renamed.append([leaf, point, value])
    return out, renamed, {"materials_added": len(table.records) - own, "materials": len(table.records),
                          "orientations": len(table.orientations)}


# --- catalog and preview ----------------------------------------------------------------------------------

def _png(width: int, height: int, rgb: bytes) -> bytes:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    rows = b"".join(b"\0" + rgb[3 * width * y:3 * width * (y + 1)] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def thumbnail(dds: bytes, layer: int, size: int = 128) -> bytes:
    import numpy as np  # noqa: PLC0415
    info = array_info(dds)
    mip = max(0, (info["width"] // size).bit_length() - 1)
    at = info["offset"] + layer * info["layer"] + sum(info["sizes"][:mip])
    side = info["width"] >> mip
    pixels = _colors(*_split(dds[at:at + info["sizes"][mip]]), False).reshape(side // 4, side // 4, 4, 4, 3)
    image = pixels.transpose(0, 2, 1, 3, 4).reshape(side, side, 3)
    image = np.minimum(image * max(1.0, min(4.0, 110 / max(1.0, float(image.mean())))), 255)  # the colour layers are dark
    return _png(side, side, image.astype(np.uint8).tobytes())


def build_catalog(game: Game, out_dir: Path) -> dict:
    """Every different terrain material: `{family, fmb, index, mode, thumbnail, maps}`."""
    import re  # noqa: PLC0415
    users: dict[str, list[str]] = {}
    for name in sorted(game.entries):
        if not name.endswith(".MAC") or f"{name[:-4]}.RAB" not in game.entries:
            continue
        for m in re.finditer(rb"(?:[\x20-\x7e]\x00){3,120}?\.\x00f\x00m\x00b\x00(?=\x00\x00)", game.read(name), re.IGNORECASE):
            users.setdefault(m.group().decode("utf-16-le").upper().split("/")[-1], []).append(name[:-4])
    out_dir.mkdir(parents=True, exist_ok=True)
    found: dict[str, dict] = {}
    skipped = {}
    # The main terrains first, so that a distant one gives only what the others lack.
    for fmb in sorted(users, key=lambda n: ("_ENKEI" in n or "_OUT" in n, n)):
        for family in dict.fromkeys(users[fmb]):
            try:
                color, normal = game.array(family, "_color.lod.dds"), game.array(family, "_normal.lod.dds")
                table = game.fmb(fmb)
            except FieldMaterialError as exc:
                skipped[f"{family}/{fmb}"] = str(exc)
                continue
            for i, raw in enumerate(table.records):
                r = Record(raw)
                try:
                    digest = hashlib.sha256(struct.pack("<I", min(r.mode, 2)) + r.rest[:4])
                    for s in used_sets(r):
                        for dds, row in ((color, r.color), (color, r.multiplier), (normal, r.normal)):
                            info = array_info(dds)
                            if row[s] >= info["layers"]:
                                raise FieldMaterialError("layer outside its array")
                            if row[s] >= 0:
                                at = info["offset"] + row[s] * info["layer"]
                                digest.update(dds[at:at + info["layer"]])
                        for o in r.pairs[s]:
                            digest.update(table.orientations[o] if o >= 0 else b"-")
                except (FieldMaterialError, IndexError) as exc:
                    skipped[f"{family}/{fmb}/{i}"] = str(exc)
                    continue
                key = digest.hexdigest()[:20]
                if key not in found:
                    picture = f"{key}.png"
                    if not (out_dir / picture).is_file():
                        (out_dir / picture).write_bytes(thumbnail(color, r.color[0]))
                    found[key] = {"key": key, "family": family, "fmb": fmb, "index": i, "mode": min(r.mode, 2),
                                  "thumbnail": picture, "maps": []}
                if family not in found[key]["maps"]:
                    found[key]["maps"].append(family)
        for family in users[fmb]:  # keep memory for one map at a time
            for s in nff.TEXTURE_SUFFIXES:
                if len(game._rab) > 16:
                    game._rab.pop((family, s), None)
                    game._plain.pop((family, s), None)
    doc = {"schema": CATALOG_SCHEMA, "materials": sorted(found.values(), key=lambda m: (m["family"], m["fmb"], m["index"])),
           "skipped": skipped}
    (out_dir / "catalog.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return {"materials": len(found), "skipped": len(skipped)}


def fetch(game: Game, family: str, fmb: str, index: int, normal_format: int, out_dir: Path) -> dict:
    """One material for the editor's preview: its record and its layers in the open map's formats."""
    table = game.fmb(fmb)
    if not 0 <= index < len(table.records):
        raise FieldMaterialError(f"{fmb} has no material {index}")
    r = Record(table.records[index])
    sets = used_sets(r)
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = {"mode": r.mode, "correction": struct.unpack_from("<f", r.rest)[0], "orientations": [], "sets": [], "files": {}}

    def orientation(i: int) -> int:
        if i < 0:
            return -1
        value = list(struct.unpack("<8f", table.orientations[i]))
        if value not in doc["orientations"]:
            doc["orientations"].append(value)
        return doc["orientations"].index(value)

    def layer(kind: str, i: int) -> str:
        if i < 0:
            return ""
        name = f"{kind}_{i}.bin"
        if name not in doc["files"]:
            full, _lod, source = game.layer(family, kind, i)
            if kind == "normal":
                full = convert_normal(full, source, normal_format)
            (out_dir / name).write_bytes(full)
            doc["files"][name] = len(full)
        return name

    for s in range(3):
        if s not in sets:
            doc["sets"].append(None)
            continue
        doc["sets"].append({"pair": [orientation(i) for i in r.pairs[s]], "color": layer("color", r.color[s]),
                            "multiplier": layer("color", r.multiplier[s]), "normal": layer("normal", r.normal[s])})
    (out_dir / "material.json").write_text(json.dumps(doc), encoding="utf-8")
    return {"files": len(doc["files"])}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("action", choices=["catalog", "fetch", "authored"])
    p.add_argument("--game-dir", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--family")
    p.add_argument("--fmb")
    p.add_argument("--index", type=int)
    p.add_argument("--normal-format", type=int, choices=sorted(BLOCK), default=71)
    p.add_argument("--color", type=Path)
    p.add_argument("--normal", type=Path)
    p.add_argument("--color-sha256")
    p.add_argument("--normal-sha256")
    p.add_argument("--source-dir", type=Path)
    p.add_argument("--scale-m", type=float, default=20.0)
    args = p.parse_args(argv)
    try:
        if args.action == "authored":
            if args.color is None or args.normal is None:
                raise FieldMaterialError("color and normal PNG/TGA are required")
            intent = {kind: str(getattr(args, kind).resolve()) for kind in ("color", "normal")}
            intent.update({kind + "_sha256": hashlib.sha256(Path(intent[kind]).read_bytes()).hexdigest() for kind in ("color", "normal")})
            for kind in ("color", "normal"):
                expected = getattr(args, kind + "_sha256")
                if expected is not None and intent[kind + "_sha256"] != expected:
                    raise FieldMaterialError(f"authored {kind} source changed")
            intent["scale_m"] = _authored_scale({"scale_m": args.scale_m})
            if args.source_dir is not None:
                intent = snapshot_authored(intent, args.source_dir)
            result = fetch_authored(intent, args.normal_format, args.output)
            print(json.dumps(result))
            return 0
        if args.game_dir is None:
            raise FieldMaterialError("game folder is required")
        game = Game(args.game_dir)
        if args.action == "catalog":
            result = build_catalog(game, args.output)
        else:
            result = fetch(game, args.family, args.fmb, args.index, args.normal_format, args.output)
    except (FieldMaterialError, models.ForeignModelError, ValueError, KeyError, IndexError, OSError, struct.error) as exc:
        print(str(exc) or type(exc).__name__)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
