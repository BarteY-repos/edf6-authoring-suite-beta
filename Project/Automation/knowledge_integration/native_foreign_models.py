#!/usr/bin/env python3
"""Place models of OTHER game maps in a copy of an original (retail) native map.

A map object is described completely by its MAPB rows (asset row T1 with its SGO, placement row T2) and its MAPO
rows (slots, refs, object, far list, T50 graph, collision groups p58); see the pointer map above `_NativeMapo` in
scene_builder.py. Everything it loads is named there: `.mdb` models live in the map RAB, `.hkt` names are the bodies
of the MAD called `<name>.<piece>`. This module

- `take_object` reads one placement of a donor map into plain data,
- `append_mapo` / `append_mapb` add such objects to a target map,
- `models_of`, `other_files_of`, `blocks_of` and `body_prefixes` list what must come along: RAB entries, small files
  inside the MAC (`.mab` parts lists, `.trb` trees, `.mta`, wires) and collision bodies.

The target's own rows keep their content; the caller checks that with `check_appended`. No retail file is written.
"""
from __future__ import annotations

import hashlib
import importlib
import math
import re
import struct
import sys
from pathlib import Path

import native_compiled_map_duplicate as ncd

REPO = Path(__file__).resolve().parents[3]

T1_STRINGS = (0x0C, 0x14, 0x24, 0x2C)
T1_POINTERS = (4,) + T1_STRINGS


class ForeignModelError(ValueError):
    pass


def _modules():
    return ncd._builders(None)


def _i32(b, o):
    return struct.unpack_from("<i", b, o)[0]


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _sha(b) -> str:
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- reading a donor


class DonorMap:
    """MAPB and MAPO of one original map."""

    def __init__(self, mapb: bytes, mapo: bytes):
        builder, self.templates, *_ = _modules()
        self.strings = builder._SLOT_STRINGS
        self.mapb = mapb
        self.mapo = builder._NativeMapo(mapo)
        self.t1o, self.t1c, self.t2o, self.t2c, _a, _b = self.templates._mapb_shape(mapb)
        if self.t2c != self.mapo.objc:
            raise ForeignModelError("donor MAPB and MAPO disagree about the number of placements")
        self._groups = None

    def parent(self, index: int) -> int:
        row = self.t2o + 72 * index
        at = row + _i32(self.mapb, row) - self.t1o
        if at % 60 or not 0 <= at < 60 * self.t1c:
            raise ForeignModelError(f"donor placement {index} has no asset row")
        return at // 60

    def asset_name(self, index: int) -> str:
        rec = self.templates._rel_full_string(self.mapb, self.t1o + 60 * self.parent(index) + 0x0C)
        return rec["full"] if rec else ""

    def groups(self) -> dict:
        """p58 collision groups: casefolded name -> row."""
        if self._groups is None:
            m, self._groups = self.mapo, {}
            for g in range(m.c58):
                row = m.p58 + 12 * g
                self._groups.setdefault(m.text(row + _i32(m.data, row), f"p58[{g}] name").casefold(), row)
        return self._groups

    def group(self, name: str) -> dict:
        m = self.mapo
        row = self.groups().get(name.casefold())
        if row is None:
            raise ForeignModelError(f"the donor map has no collision group {name}")
        rel_name, count, rel = struct.unpack_from("<iIi", m.data, row)
        pieces = []
        for j in range(count):
            at = row + rel + 20 * j
            piece, kind, support, r1, r2 = struct.unpack_from("<iIi2I", m.data, at)
            if not m.gap <= at + support <= m.st - 48:
                raise ForeignModelError(f"collision group {name} points outside its data")
            pieces.append((m.text(at + piece, f"{name} piece"), kind, bytes(m.data[at + support:at + support + 48]), r1, r2))
        return {"name": m.text(row + rel_name, "p58 name"), "pieces": pieces}


def take_object(donor: DonorMap, index: int) -> dict:
    m = donor.mapo
    if type(index) is not int or not 0 <= index < m.objc:
        raise ForeignModelError("donor placement index out of range")
    row = m.object_row(index)
    name = donor.asset_name(index)
    if row["field"] is not None or name.lower().endswith(".fmep"):
        raise ForeignModelError("terrain cannot be placed as a model")
    if name.lower().rsplit(".", 1)[-1] not in ("mdx", "mosb", "trb"):
        raise ForeignModelError(f"{name or 'this object'} is not a placeable model")

    def slot(i: int) -> dict:
        s = m.slot_row(i)
        out = {"raw": s["raw"]}
        for off in donor.strings:
            out[off] = s[off]
        for off, (base, _count, width) in zip((12, 8, 16), m.sides):
            v = s[off]
            out[off] = bytes(m.data[base + width * v[1]:base + width * (v[1] + 1)]) if isinstance(v, tuple) else v
        return out

    slots = [slot(i) for i in row["slots"]]
    far = None
    if row["far"]:
        far = {"distance_bits": row["far"]["distance_bits"], "slots": [slot(i) for i in row["far"]["slots"]]}
    src = m.p50 + 12 * index
    _nrel, srel, count = struct.unpack_from("<iiI", m.data, src)
    graph = []
    for p in range(count):
        at = src + srel + 8 * p
        edges, erel = struct.unpack_from("<Ii", m.data, at)
        blob = bytes(m.data[at + erel:at + erel + 8 * edges])
        if any(_u32(blob, 8 * e + 4) >= count for e in range(edges)):
            raise ForeignModelError("the donor graph has an edge to another object")
        graph.append(blob)
    groups = {}
    for s in slots + (far["slots"] if far else []):
        if isinstance(s[24], str):
            groups.setdefault(s[24].casefold(), None)
    # Some parts name a group their own map does not have (2,546 objects of the game maps); they have no pieces.
    without = {g for g in groups if g not in donor.groups()}
    groups = [donor.group(g) for g in groups if g not in without]
    pieces = {g["name"].casefold(): len(g["pieces"]) for g in groups}
    if sum(pieces.get(s[24].casefold(), 0) for s in slots + (far["slots"] if far else []) if isinstance(s[24], str)) != count:
        raise ForeignModelError("the donor graph does not match its collision groups")

    t1 = donor.t1o + 60 * donor.parent(index)
    start, end = donor.templates._sgo_span(donor.mapb, donor.parent(index))
    strings = {}
    for off in T1_STRINGS:
        v = _i32(donor.mapb, t1 + off)
        if v in (0, -1):
            strings[off] = v
            continue
        rec = donor.templates._rel_full_string(donor.mapb, t1 + off)
        if not rec or rec.get("delta_chars", 0):
            raise ForeignModelError("the donor asset row has an unsupported name")
        strings[off] = rec["full"]
    t2 = donor.t2o + 72 * index
    return {"asset_name": name, "t1_raw": bytes(donor.mapb[t1:t1 + 60]), "t1_strings": strings,
            "sgo": bytes(donor.mapb[start:end]), "t2_raw": bytes(donor.mapb[t2:t2 + 72]),
            "object_raw": row["raw"], "object_strings": {16: row[16], 20: row[20]},
            "slots": slots, "far": far, "graph": graph, "groups": groups, "without_groups": without,
            "asset_key": _sha(bytes(donor.mapb[t1:t1 + 60]) + repr(sorted(strings.items())).encode() + donor.mapb[start:end])}


def _all_slots(obj: dict) -> list[dict]:
    return obj["slots"] + (obj["far"]["slots"] if obj["far"] else [])


def named(obj: dict) -> set[str]:
    out = {s[o] for s in _all_slots(obj) for o in (4, 20, 24, 32, 40, 48) if isinstance(s[o], str)}
    return out | {v for v in obj["object_strings"].values() if isinstance(v, str)}


def rab_models(obj: dict) -> set[str]:
    return {n for n in named(obj) if n.lower().endswith(".mdb")}


def body_prefixes(obj: dict) -> set[str]:
    return {n[:-4] for n in named(obj) if n.lower().endswith(".hkt")}


def renamed(obj: dict, names: dict) -> dict:
    """The object with resources called by other names (`names` is casefolded old name -> new name)."""
    def to(v):
        return names.get(v.casefold(), v) if isinstance(v, str) else v

    def slot(s):
        return {k: to(v) if k in (4, 20, 24, 32, 40, 48) else v for k, v in s.items()}

    out = dict(obj)
    out["slots"] = [slot(s) for s in obj["slots"]]
    out["far"] = dict(obj["far"], slots=[slot(s) for s in obj["far"]["slots"]]) if obj["far"] else None
    out["object_strings"] = {k: to(v) for k, v in obj["object_strings"].items()}
    out["without_groups"] = {to(g).casefold() for g in obj["without_groups"]}
    out["groups"] = [dict(g, name=to(g["name"])) for g in obj["groups"]]
    out["t1_strings"] = {k: to(v) for k, v in obj["t1_strings"].items()}
    out["asset_name"] = to(obj["asset_name"])
    sgo = bytearray(obj["sgo"])
    for v in obj["t1_strings"].values():  # the SGO holds the model name as well; new names have the same length
        if isinstance(v, str) and to(v) != v:
            old, new = ((x + "\0").encode("utf-16-le") for x in (v, to(v)))
            if len(old) != len(new):
                raise ForeignModelError(f"{v}: the new name has another length")
            sgo = sgo.replace(old, new)
    out["sgo"] = bytes(sgo)
    out["asset_key"] = _sha((obj["asset_key"] + repr(sorted(names.items()))).encode())
    return out


# ---------------------------------------------------------------- writing


def append_mapo(base: bytes, objects: list[dict]) -> tuple[bytes, dict]:
    builder, *_ = _modules()
    m = builder._NativeMapo(base)
    rows = [m.object_row(i) for i in range(m.objc)]
    for i in range(m.sc):
        m.slot_row(i)  # every existing pointer must be understood before anything moves
    if not objects:
        raise ForeignModelError("no models to add")

    # Header tables (translations, quaternions, colours): old rows stay first, new rows are appended once each.
    sides, side_at = [], {}
    for off, (at, count, width) in zip((12, 8, 16), m.sides):
        data = bytearray(base[at:at + count * width]) if count else bytearray()
        index = {}
        for k in range(count):
            index.setdefault(bytes(data[k * width:(k + 1) * width]), k)
        for obj in objects:
            for s in _all_slots(obj):
                if isinstance(s[off], bytes) and s[off] not in index:
                    index[s[off]] = len(data) // width
                    data += s[off]
        sides.append((off, data, width, index))
    so = 0x60
    side_new = {}
    for off, data, width, index in sides:
        side_new[off] = (so if data else 0, len(data) // width, width, index)
        so += len(data)

    new_slots, lists = [], []
    for obj in objects:
        far = obj["far"]["slots"] if obj["far"] else []
        lists.append((m.sc + len(new_slots), len(obj["slots"]), len(far)))
        new_slots += obj["slots"] + far
    M, N = m.sc + len(new_slots), m.objc + len(objects)
    ro = so + 60 * M
    objo = ro + 4 * M
    p50 = objo + 28 * N
    far_refs = [(m.t10 + 12 * k + _i32(base, m.t10 + 12 * k) - m.ro) // 4 for k in range(m.c10)]
    far_rows = [struct.unpack_from("<II", base, m.t10 + 12 * k + 4) for k in range(m.c10)]
    new_far = {}
    for j, obj in enumerate(objects):
        if obj["far"]:
            first, near, count = lists[j]
            new_far[j] = len(far_rows)
            far_refs.append(first + near)
            far_rows.append((count, obj["far"]["distance_bits"]))
    t10 = p50 + 12 * N
    graph_at = t10 + (12 * len(far_rows) if new_far else 0)
    graph_bytes = sum(8 + len(blob) for obj in objects for blob in obj["graph"])

    have = {}
    for g in range(m.c58):
        row = m.p58 + 12 * g
        have.setdefault(m.text(row + _i32(base, row), "p58 name").casefold(), row)
    groups = []
    for obj in objects:
        for g in obj["groups"]:
            key = g["name"].casefold()
            if key in have:
                continue  # the caller renames groups that are not the same
            have[key] = None
            groups.append(g)
    p58 = graph_at + graph_bytes
    pieces_at = p58 + (12 * (m.c58 + len(groups)) if groups else 0)
    piece_count = sum(len(g["pieces"]) for g in groups)
    support_at = pieces_at + 20 * piece_count
    extra_end = support_at + 48 * piece_count
    shift = extra_end - m.gap
    if not new_far:
        t10 = m.t10 + shift if m.c10 else m.t10

    st = m.st + shift
    pool, pool_at = bytearray(), {}

    def text(s: str) -> int:
        at = pool_at.get(s)
        if at is None:
            at = pool_at[s] = st + 2 * m.stc + len(pool)
            pool.extend((s + "\0").encode("utf-16-le"))
        return at

    def moved(at: int) -> int:
        return at + shift if at >= m.gap else at

    out = bytearray(base[:0x60])
    for off, data, width, index in sides:
        out += data
    old_side = dict(zip((12, 8, 16), m.sides))
    for k in range(M):
        dst = so + 60 * k
        if k < m.sc:
            src = m.so + 60 * k
            row = bytearray(base[src:src + 60])
            for off in builder._SLOT_STRINGS:
                v = _i32(base, src + off)
                if v not in (0, -1):
                    struct.pack_into("<i", row, off, moved(src + v) - dst)
            for off in builder._SLOT_HEADER:
                v = _i32(base, src + off)
                if v not in (0, -1):
                    struct.pack_into("<i", row, off, src + v - old_side[off][0] + side_new[off][0] - dst)
        else:
            s = new_slots[k - m.sc]
            row = bytearray(s["raw"])
            for off in builder._SLOT_STRINGS:
                struct.pack_into("<i", row, off, text(s[off]) - dst if isinstance(s[off], str) else s[off])
            for off in builder._SLOT_HEADER:
                at, _count, width, index = side_new[off]
                struct.pack_into("<i", row, off, at + width * index[s[off]] - dst if isinstance(s[off], bytes) else s[off])
        out += row
    targets = [(_i32(base, m.ro + 4 * k) + m.ro + 4 * k - m.so) // 60 for k in range(m.rc)] + list(range(m.sc, M))
    for k, s in enumerate(targets):
        out += struct.pack("<i", so + 60 * s - (ro + 4 * k))
    for k in range(N):
        dst = objo + 28 * k
        if k < m.objc:
            src, o = m.objo + 28 * k, rows[k]
            row = bytearray(base[src:src + 28])
            if o["count"]:
                struct.pack_into("<i", row, 4, ro + 4 * o["ref"] - dst)
            if o["field"] is not None:
                struct.pack_into("<i", row, 0, st + o["field"] - dst)
            for off in (16, 20):
                v = _i32(base, src + off)
                if v not in (0, -1):
                    struct.pack_into("<i", row, off, moved(src + v) - dst)
            if o["far"]:
                struct.pack_into("<i", row, 24, t10 + 12 * o["far"]["row"] - dst)
        else:
            j = k - m.objc
            obj = objects[j]
            row = bytearray(obj["object_raw"])
            struct.pack_into("<iI", row, 4, ro + 4 * lists[j][0] - dst if obj["slots"] else 0, len(obj["slots"]))
            for off in (16, 20):
                v = obj["object_strings"][off]
                struct.pack_into("<i", row, off, text(v) - dst if isinstance(v, str) else v)
            if obj["far"]:
                struct.pack_into("<i", row, 24, t10 + 12 * new_far[j] - dst)
        out += row
    t50, graph = bytearray(), bytearray()
    for k in range(N):
        dst = p50 + 12 * k
        if k < m.objc:
            src = m.p50 + 12 * k
            nrel, srel, count = struct.unpack_from("<iiI", base, src)
            if m.text(src + nrel, f"T50[{k}] name") != str(k):
                raise ForeignModelError(f"T50[{k}] is not named after its index")
            if count and not m.gap <= src + srel <= src + srel + 8 * count <= m.st:
                raise ForeignModelError(f"T50[{k}] sub table is outside the gap")
            t50 += struct.pack("<iiI", moved(src + nrel) - dst, moved(src + srel) - dst if count or srel else srel, count)
            continue
        blobs = objects[k - m.objc]["graph"]
        sub = graph_at + len(graph)
        head, edges = bytearray(), bytearray()
        for p, blob in enumerate(blobs):
            head += struct.pack("<Ii", len(blob) // 8, sub + 8 * len(blobs) + len(edges) - (sub + 8 * p))
            edges += blob
        graph += head + edges
        t50 += struct.pack("<iiI", text(str(k)) - dst, sub - dst, len(blobs))
    out += t50
    if new_far:
        for k, (count, dist) in enumerate(far_rows):
            at = t10 + 12 * k
            out += struct.pack("<iII", ro + 4 * far_refs[k] - at, count, dist)
    out += graph
    if groups:
        for g in range(m.c58):
            src, dst = m.p58 + 12 * g, p58 + 12 * g
            nrel, count, rel = struct.unpack_from("<iIi", base, src)
            out += struct.pack("<iIi", moved(src + nrel) - dst, count, moved(src + rel) - dst)
        first = 0
        for j, g in enumerate(groups):
            dst = p58 + 12 * (m.c58 + j)
            out += struct.pack("<iIi", text(g["name"]) - dst, len(g["pieces"]), pieces_at + 20 * first - dst)
            first += len(g["pieces"])
        support = bytearray()
        n = 0
        for g in groups:
            for piece, kind, block, r1, r2 in g["pieces"]:
                at = pieces_at + 20 * n
                out += struct.pack("<iIi2I", text(piece) - at, kind, support_at + 48 * n - at, r1, r2)
                support += block
                n += 1
        out += support
    if len(out) != extra_end:
        raise ForeignModelError("MAPO layout mismatch")
    out += base[m.gap:]
    for k in range(m.c10):  # in place as well, so that no stale pointer is left behind
        at = m.t10 + shift + 12 * k
        struct.pack_into("<i", out, at, ro + 4 * far_refs[k] - at)
    out += pool
    struct.pack_into("<II", out, 8, objo, N)
    struct.pack_into("<II", out, 0x10, t10, len(far_rows) if new_far else m.c10)
    struct.pack_into("<II", out, 0x20, so, M)
    struct.pack_into("<II", out, 0x28, ro, M)
    for off, at in ((12, 0x30), (8, 0x38), (16, 0x40)):
        struct.pack_into("<II", out, at, side_new[off][0], side_new[off][1])
    struct.pack_into("<II", out, 0x48, st, m.stc + len(pool) // 2)
    struct.pack_into("<IIII", out, 0x50, p50, N, p58 if groups else (m.p58 + shift if m.p58 >= m.gap else m.p58), m.c58 + len(groups))
    return bytes(out), {"objects_added": len(objects), "slots_added": len(new_slots), "groups_added": len(groups),
                        "block_shift": shift, "bytes": len(out)}


def game_layout(base: bytes) -> bytes:
    """MAPO of a new map in the order of the game's maps: graphs, collision groups, then every string at the end.

    The writers of new maps put graphs and groups with their own names behind the strings; nothing can be added to that."""
    builder, *_ = _modules()
    h = struct.unpack_from("<24I", base, 0) if len(base) >= 0x60 and base[:4] == b"MAPO" else None
    if h is None:
        raise ForeignModelError("not an EDF6 MAPO")
    try:
        builder._NativeMapo(base)
        return base
    except ValueError:
        pass
    objo, objc, so, sc, ro, rc, st, stc, p50, c50, p58, c58 = h[2], h[3], h[8], h[9], h[10], h[11], h[18], h[19], *h[20:24]
    gap = objo + 28 * objc
    if h[4:8] != (0, 0, 0, 0) or rc != sc or ro != so + 60 * sc or objo != ro + 4 * rc or c50 != objc or not gap <= st <= st + 2 * stc <= len(base):
        raise ForeignModelError("this MAPO was not written by the map tools")
    pool, at_of, fixes = bytearray(), {}, []

    def read(at: int, what: str) -> str:
        if not st <= at < len(base) - 1 or base[at - 2:at] not in (b"\0\0", b"") and not (at == st or at >= st + 2 * stc):
            raise ForeignModelError(f"{what} does not point at a name")
        end = at
        while base[end:end + 2] != b"\0\0":
            end += 2
            if end >= len(base):
                raise ForeignModelError(f"{what} has no end")
        return base[at:end].decode("utf-16-le")

    def name(row: int, field: int, old_row: int, what: str) -> None:
        """The pointer at row+field is filled in when the place of the strings is known; it counts from the row."""
        v = _i32(base, old_row + field)
        if v in (0, -1):
            return
        fixes.append((row + field, row, read(old_row + v, what)))

    out = bytearray(base[:gap])
    for i in range(sc):
        row = so + 60 * i
        for off in builder._SLOT_STRINGS:
            name(row, off, row, f"slot {i} +{off}")
    for i in range(objc):
        row = objo + 28 * i
        for off in (16, 20):
            name(row, off, row, f"object {i} +{off}")
        if _i32(base, row) and not gap <= row + _i32(base, row) <= st - 8 or _i32(base, row + 24) not in (0, -1):
            raise ForeignModelError(f"object {i} has data this tool does not know")
    out += base[gap:st]  # Field data: the same distance from its object
    new50 = len(out)
    out += bytes(12 * c50)
    for i in range(c50):
        old, row = p50 + 12 * i, new50 + 12 * i
        name(row, 0, old, f"graph {i}")
        _n, rel, count = struct.unpack_from("<iiI", base, old)
        sub = len(out)
        head, edges = bytearray(), bytearray()
        for p in range(count):
            at = old + rel + 8 * p
            n, erel = struct.unpack_from("<Ii", base, at)
            blob = base[at + erel:at + erel + 8 * n]
            if len(blob) != 8 * n:
                raise ForeignModelError(f"graph {i} is outside the file")
            head += struct.pack("<Ii", n, 8 * count + len(edges) - 8 * p)
            edges += blob
        struct.pack_into("<iI", out, row + 4, sub - row, count)
        out += head + edges
    new58 = len(out)
    out += bytes(12 * c58)
    for g in range(c58):
        old, row = p58 + 12 * g, new58 + 12 * g
        name(row, 0, old, f"collision group {g}")
        _n, count, rel = struct.unpack_from("<iIi", base, old)
        first = len(out)
        struct.pack_into("<Ii", out, row + 4, count, first - row)
        out += bytes(20 * count)
        for p in range(count):
            src, dst = old + rel + 20 * p, first + 20 * p
            _p, kind, support, r1, r2 = struct.unpack_from("<iIi2I", base, src)
            name(dst, 0, src, f"collision group {g} piece {p}")
            block = base[src + support:src + support + 48]
            if len(block) != 48:
                raise ForeignModelError(f"collision group {g} is outside the file")
            struct.pack_into("<IiII", out, dst + 4, kind, len(out) - dst, r1, r2)
            out += block
    new_st = len(out)
    for field, row, text in fixes:
        if text not in at_of:
            at_of[text] = new_st + len(pool)
            pool += (text + "\0").encode("utf-16-le")
        struct.pack_into("<i", out, field, at_of[text] - row)
    out += pool
    struct.pack_into("<II", out, 0x48, new_st, len(pool) // 2)
    struct.pack_into("<IIII", out, 0x50, new50, c50, new58, c58)
    out = bytes(out)
    m = builder._NativeMapo(out)
    for i in range(sc):
        m.slot_row(i)
    for i in range(objc):
        m.object_row(i)
    return out


def append_mapb(base: bytes, additions: list[tuple[dict, list[float], list[float]]], seed: str, *, rebind=None) -> tuple[bytes, dict]:
    builder, templates, *_ = _modules()
    if len(base) < 0x90 or base[:4] != b"MAPB" or _u32(base, 4) != 2:
        raise ForeignModelError("not an EDF6 MAPB")
    t1o, t1c, t2o, t2c = struct.unpack_from("<4I", base, 0x18)
    t1_end, end, pool = t1o + 60 * t1c, t2o + 72 * t2c, _u32(base, 8)
    if not 0x90 <= t1o <= t1_end <= t2o <= end <= pool or pool + 2 * _u32(base, 0x0C) != len(base):
        raise ForeignModelError("unsupported MAPB layout")
    assets, order = {}, []
    for obj, _p, _r in additions:
        if obj["asset_key"] not in assets:
            assets[obj["asset_key"]] = t1c + len(order)
            order.append(obj)
    # Also support new asset rows referenced by existing placements only.
    for obj in (rebind or {}).values():
        if obj["asset_key"] not in assets:
            assets[obj["asset_key"]] = t1c + len(order)
            order.append(obj)
    grow1 = 60 * len(order)
    new_t2o = t2o + grow1
    new_end = new_t2o + 72 * (t2c + len(additions))
    # The new asset SGOs come first behind the tables; everything that was there keeps its order and its alignment.
    sgo_at, sgos = [], bytearray()
    for obj in order:
        sgos += bytes(-(new_end + len(sgos)) % 4)
        sgo_at.append(new_end + len(sgos))
        sgos += obj["sgo"]
    pad = (end - (new_end + len(sgos))) % 16
    shift = new_end + len(sgos) + pad - end
    names, names_at = bytearray(), {}

    def text(s: str) -> int:
        if s not in names_at:
            names_at[s] = len(base) + shift + len(names)
            names.extend((s + "\0").encode("utf-16-le"))
        return names_at[s]

    out = bytearray(base[:t1_end])
    for i in range(t1c):
        row = t1o + 60 * i
        for off in T1_POINTERS:
            v = _i32(base, row + off)
            if v in (0, -1):
                continue
            if not end <= row + off + v < len(base):
                raise ForeignModelError(f"T1[{i}] +{off:#x} points in front of the data area")
            struct.pack_into("<i", out, row + off, v + shift)
    for k, obj in enumerate(order):
        at = t1_end + 60 * k
        row = bytearray(obj["t1_raw"])
        struct.pack_into("<i", row, 4, sgo_at[k] - (at + 4))
        for off in T1_STRINGS:
            v = obj["t1_strings"][off]
            struct.pack_into("<i", row, off, text(v) - (at + off) if isinstance(v, str) else v)
        out += row
    out += base[t1_end:t2o]  # link lists: they and the placements move together
    reserved, used = set(), set()
    for i in range(t2c):
        src = t2o + 72 * i
        parent = src + _i32(base, src) - t1o
        if parent % 60 or not 0 <= parent < 60 * t1c:
            raise ForeignModelError(f"T2[{i}] parent is not a T1 row")
        row = bytearray(base[src:src + 72])
        target = parent
        if rebind and i in rebind:
            target = 60 * assets[rebind[i]["asset_key"]]
        struct.pack_into("<i", row, 0, t1o + target - (src + grow1))
        if _i32(base, src + 0x2C) and not t1_end <= src + 0x2C + _i32(base, src + 0x2C) < t2o and \
                not t1_end <= src + _i32(base, src + 0x2C) < t2o:
            raise ForeignModelError(f"T2[{i}] link list is not between the tables")
        reserved.add(bytes(base[src + 0x34:src + 0x44]))
        out += row
    for k, (obj, position, rotation) in enumerate(additions):
        dst = new_t2o + 72 * (t2c + k)
        row = bytearray(obj["t2_raw"])
        struct.pack_into("<i", row, 0, t1o + 60 * assets[obj["asset_key"]] - dst)
        struct.pack_into("<6f", row, 4, *position, *rotation)
        struct.pack_into("<i", row, 0x2C, 0)  # a link list names other placements of the donor map
        row[0x34:0x44] = builder._token(seed, f"foreign{k:03d}", obj["asset_key"], reserved, used)
        out += row
    out += sgos + bytes(pad) + base[end:] + names
    for off in (0x70, 0x78, 0x7C, 0x88):
        v = _i32(base, off)
        if v not in (0, -1):
            if not end <= off + v <= len(base):
                raise ForeignModelError(f"MAPB header pointer {off:#x} is unsupported")
            struct.pack_into("<i", out, off, v + shift)
    struct.pack_into("<II", out, 8, pool + shift, _u32(base, 0x0C) + len(names) // 2)
    struct.pack_into("<4I", out, 0x18, t1o, t1c + len(order), new_t2o, t2c + len(additions))
    return bytes(out), {"assets_added": len(order), "placements_added": len(additions), "shift": shift, "bytes": len(out)}


def check_appended(old_mb: bytes, old_mo: bytes, new_mb: bytes, new_mo: bytes,
                   additions: list[tuple[dict, list[float], list[float]]]) -> None:
    """Refuses unless the old content is unchanged and every new object reads back as it was given."""
    builder, templates, *_ = _modules()
    old, new = builder._NativeMapo(old_mo), builder._NativeMapo(new_mo)

    def slot(m, i):
        s = m.slot_row(i)
        for off, (at, _c, width) in zip((12, 8, 16), m.sides):
            if isinstance(s[off], tuple):
                s[off] = bytes(m.data[at + width * s[off][1]:at + width * (s[off][1] + 1)])
        return s

    if new.sc < old.sc or new.objc != old.objc + len(additions):
        raise ForeignModelError("the copy does not have the requested number of objects")
    for i in range(old.sc):
        if slot(old, i) != slot(new, i):
            raise ForeignModelError(f"existing slot {i} changed")
    strip = lambda o: {k: v for k, v in o.items() if k != "field"}
    for i in range(old.objc):
        a, b = old.object_row(i), new.object_row(i)
        if strip(a) != strip(b) or a["field"] != b["field"]:
            raise ForeignModelError(f"existing object {i} changed")
        if templates.parse_t50_template(old_mo, i) != templates.parse_t50_template(new_mo, i):
            raise ForeignModelError(f"T50 graph of placement {i} changed")
    block = bytearray(new_mo[new.st - (old.st - old.gap):new.st + 2 * old.stc])
    for k in range(old.c10):
        at = old.t10 - old.gap + 12 * k
        block[at:at + 4] = old_mo[old.t10 + 12 * k:old.t10 + 12 * k + 4]
    if bytes(block) != old_mo[old.gap:]:
        raise ForeignModelError("existing graphs, collision groups, Field data or strings changed")
    a, b = DonorMap(old_mb, old_mo), DonorMap(new_mb, new_mo)
    for name in a.groups():
        if a.group(name) != b.group(name):
            raise ForeignModelError(f"collision group {name} changed")
    for i in range(a.t1c):
        x, y = templates._t1_profile(old_mb, i), templates._t1_profile(new_mb, i)
        if (x["strings"], x["sgo_sha256"]) != (y["strings"], y["sgo_sha256"]) and \
                (x["strings"] != y["strings"] or not new_mb[templates._sgo_span(new_mb, i)[0]:].startswith(
                    old_mb[slice(*templates._sgo_span(old_mb, i))])):
            raise ForeignModelError(f"asset row {i} changed")
        raw = [bytearray(p[q:q + 60]) for p, q in ((old_mb, a.t1o + 60 * i), (new_mb, b.t1o + 60 * i))]
        for r in raw:
            for off in T1_POINTERS:
                r[off:off + 4] = bytes(4)
        if raw[0] != raw[1]:
            raise ForeignModelError(f"asset row {i} changed")
    for i in range(a.t2c):
        if a.parent(i) != b.parent(i) or old_mb[a.t2o + 72 * i + 4:a.t2o + 72 * (i + 1)] != new_mb[b.t2o + 72 * i + 4:b.t2o + 72 * (i + 1)]:
            raise ForeignModelError(f"existing placement {i} changed")
    if old_mb[a.t1o + 60 * a.t1c:a.t2o] != new_mb[b.t1o + 60 * b.t1c:b.t2o]:
        raise ForeignModelError("the link lists changed")
    tail = old_mb[a.t2o + 72 * a.t2c:]
    if tail not in new_mb[b.t2o + 72 * b.t2c:]:
        raise ForeignModelError("the MAPB data behind the placements changed")
    for k, (obj, position, rotation) in enumerate(additions):
        got = take_object(b, a.t2c + k)
        for key in ("asset_name", "t1_strings", "object_raw", "object_strings", "slots", "far", "graph", "groups", "without_groups"):
            mine = obj[key]
            if key == "object_raw":
                mine, theirs = mine[8:16], got[key][8:16]
            else:
                theirs = got[key]
            if mine != theirs:
                raise ForeignModelError(f"{obj['asset_name']}: {key} differs after writing")
        if not got["sgo"].startswith(obj["sgo"]):
            raise ForeignModelError(f"{obj['asset_name']}: SGO differs after writing")
        x = struct.unpack_from("<6f", got["t2_raw"], 4)
        if x != struct.unpack("<6f", struct.pack("<6f", *position, *rotation)):
            raise ForeignModelError(f"{obj['asset_name']}: wrong place after writing")
        if templates.parse_t50_template(new_mo, a.t2c + k)["source_outer_name"] != str(a.t2c + k):
            raise ForeignModelError(f"{obj['asset_name']}: graph has the wrong name")


# ---------------------------------------------------------------- resources: RAB and MAD

INTENT_SCHEMA = "edf6-native-foreign-intents-v1"
MAX_ADDITIONS = 2048


class Family:
    """The files of one map, read when needed."""

    def __init__(self, directory, family: str, mac: bytes | None = None):
        self.family = family.upper()
        self.files = {p.name.upper(): p for p in Path(directory).iterdir() if p.is_file()}
        self._mac = mac
        self._rab = self._entries = self._donor = self._bodies = self._reader = self._blocks = None
        self._plain = {}

    @property
    def source_id(self):
        return getattr(self, "_source_id", self.family)

    def path(self, ext: str):
        p = self.files.get(f"{self.family}.{ext}")
        if p is None:
            raise ForeignModelError(f"{self.family}.{ext} is missing")
        return p

    @property
    def mac(self) -> bytes:
        if self._mac is None:
            self._mac = self.path("MAC").read_bytes()
        return self._mac

    @property
    def blocks(self) -> dict:
        """The files inside the MAC: casefolded name -> block."""
        if self._blocks is None:
            _b, _t, _block, parse_marc, _build = _modules()
            self._blocks = {b.name.casefold(): b for b in parse_marc(self.mac)[1]}
        return self._blocks

    @property
    def donor(self) -> DonorMap:
        if self._donor is None:
            mapb, mapo = mac_tables(self.mac)
            self._donor = DonorMap(mapb, game_layout(mapo))  # a map of the map tools can give its models too
        return self._donor

    @property
    def rab(self) -> dict:
        if self._rab is None:
            if getattr(self, "_loose_rab", False):
                _pack_loose_rab(self)
            else:
                self._rab = _tool("rab_tool").parse_ssa_bytes(self.path("RAB").read_bytes())
                self._entries = {e["name"].casefold(): e for e in self._rab["entries"]}
        return self._rab

    def entry(self, name: str):
        self.rab
        return self._entries.get(name.casefold())

    def plain(self, name: str) -> bytes:
        blob = self.entry(name)["blob"]
        return _tool("cmpl_tool").decompress(blob) if blob[:4] == b"CMPL" else blob

    def plain_sha(self, name: str) -> str:
        key = name.casefold()
        if key not in self._plain:
            self._plain[key] = _sha(self.plain(name))
        return self._plain[key]

    @property
    def mad_reader(self):
        if self._reader is None:
            nc = _tool("native_cache_v2")
            self._reader = nc.TagReader(nc.load_mad_payload(self.path("MAD")))
        return self._reader

    def bodies(self) -> dict:
        """Collision bodies by the name before the first dot: casefolded prefix -> [(index, name)]."""
        if self._bodies is None:
            self._bodies = {}
            for i, n in enumerate(_tool("native_cache_v2")._body_rows(self.mad_reader)[2]):
                self._bodies.setdefault(n.split(".", 1)[0].casefold(), []).append((i, n))
        return self._bodies


def _tool(name: str):
    back = REPO / "Project" / "Source" / "Backend" / "edf6_map_tools" / "Backend" / "Backends"
    for p in (back / "native_reuse_v2", back / "full_map_v3" / "CompilerRuntime"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    return importlib.import_module(name)


def mac_tables(mac: bytes) -> tuple[bytes, bytes]:
    _b, _t, _block, parse_marc, _build = _modules()
    blocks = {b.name.casefold(): b.payload for b in parse_marc(mac)[1]}
    return blocks["map.mapb"], blocks["map.mapo"]


def replace_tables(mac: bytes, mapb: bytes, mapo: bytes, added: dict | None = None) -> bytes:
    _b, _t, block, parse_marc, build_marc = _modules()
    new = {"map.mapb": mapb, "map.mapo": mapo}
    blocks = parse_marc(mac)[1]
    rows = [block(b.name, new.get(b.name.casefold(), b.payload), b.u1, b.u2, b.u3) for b in blocks]
    for _key, (name, payload, family) in sorted((added or {}).items()):
        like = next(b for b in [*blocks, *family.blocks.values()] if b.name.lower().endswith(name[-4:].lower()))  # a renamed file is not in its family
        at = max((i + 1 for i, b in enumerate(rows) if b.name.lower().endswith(name[-4:].lower())), default=0)
        rows.insert(at, block(name, payload, like.u1, like.u2, like.u3))
    out = build_marc(rows)
    back = parse_marc(out)[1]
    if [(b.name, b.payload) for b in back] != [(b.name, b.payload) for b in rows]:
        raise ForeignModelError("the MAC does not read back")
    kept = [b for b in back if b.name.casefold() not in (added or {})]
    if len(kept) != len(blocks):
        raise ForeignModelError("the MAC lost blocks")
    for a, b in zip(blocks, kept):
        if (a.name, a.u1, a.u2, a.u3) != (b.name, b.u1, b.u2, b.u3) or new.get(a.name.casefold(), a.payload) != b.payload:
            raise ForeignModelError(f"MAC block {a.name} changed")
    return out


def _sgo_strings(sgo: bytes) -> list[str]:
    return [m.group().decode("utf-16-le") for m in re.finditer(rb"(?:[\x20-\x7e]\x00){4,}", sgo)]


BLOCK_KINDS = (".mab", ".trb", ".mta", ".erb", ".dds")
MAP_BLOCKS = ("map.", "externals.", "grass.merge.")


def blocks_of(obj: dict, family: Family) -> list[str]:
    """Files inside the donor MAC that belong to the object, by the names its parts, SGO and those files hold."""
    t1 = [v for v in obj["t1_strings"].values() if isinstance(v, str)]
    todo = list(named(obj)) + t1 + [v.rpartition(".")[0] + "_null" for v in t1] + _sgo_strings(obj["sgo"])
    found, seen = {}, set()
    while todo:
        name = todo.pop().casefold()
        if name in seen:
            continue
        seen.add(name)
        stem, dot, ext = name.rpartition(".")
        names = [name] if dot and "." + ext in BLOCK_KINDS else []
        names += [(stem if dot else name) + ".mab"]
        if not dot:  # .trb files name their pictures and models without an ending
            names += [name + k for k in BLOCK_KINDS]
        for n in names:
            block = family.blocks.get(n)
            if block is None or n in found or n.startswith(MAP_BLOCKS):
                continue
            found[n] = block.name
            todo += _sgo_strings(block.payload)
    return sorted(found.values(), key=str.casefold)


def _tree_names(obj: dict, family: Family) -> set[str]:
    """What the .trb of a tree names: its model and its pictures."""
    out = set()
    for n in blocks_of(obj, family):
        if n.lower().endswith(".trb"):
            out |= set(_sgo_strings(family.blocks[n.casefold()].payload))
    return out


def models_of(obj: dict, family: Family) -> list[str]:
    """The .mdb files an object draws, by its parts and by its asset row (trees and single models)."""
    out = {n.casefold(): n for n in rab_models(obj)}
    for v in obj["t1_strings"].values():
        if not isinstance(v, str) or "." not in v:
            continue
        stem, ext = v.rsplit(".", 1)
        names = {"mdx": [stem + ".mdb"], "mdb": [v]}.get(ext.lower(), [])
        if ext.lower() == "trb":
            short = stem[:-4] if stem.lower().endswith("_dai") else stem
            refs = {stem, short} | _tree_names(obj, family)
            names = [x + t for x in sorted(refs) for t in (".mdb", "_kabu.mdb")]
            names += [x[:-4] + ".mdb" for x in sorted(refs) if x.lower().endswith((".mdb", ".mdx"))]
        for n in names:
            out.setdefault(n.casefold(), n)
    return [family.entry(n)["name"] for n in out.values() if family.entry(n)]


def other_files_of(obj: dict, family: Family) -> list[str]:
    """Other RAB entries an object names: the pictures of a tree."""
    names = {v for v in obj["t1_strings"].values() if isinstance(v, str)} | {x for x in _sgo_strings(obj["sgo"]) if "." in x}
    for v in list(names):
        stem, _dot, ext = v.rpartition(".")
        if ext.lower() == "trb":
            short = stem[:-4] if stem.lower().endswith("_dai") else stem
            for x in {stem, short, stem + "_lod", short + "_lod"} | _tree_names(obj, family):
                if x.lower().endswith(".dds"):
                    names.add(x)
                    if not x.lower().endswith(".lod.dds"):
                        names.add(x[:-4] + ".lod.dds")
                else:
                    names |= {x + ".dds", x + ".lod.dds"}
    return sorted(family.entry(n)["name"] for n in names if family.entry(n) and not n.lower().endswith(".mdb"))


def textures_of(mdb: bytes) -> list[str]:
    return [str(t["filename"]) for t in _tool("mdb_tool").MDBModel(mdb).textures if t["filename"]]


def rename_textures(mdb: bytes, names: dict) -> bytes:
    """MDB with other texture file names; the names are added at its end, nothing else changes."""
    model = _tool("mdb_tool").MDBModel(mdb)
    out = bytearray(mdb)
    placed = {}
    for i, t in enumerate(model.textures):
        new = names.get(str(t["filename"]).casefold())
        if not new:
            continue
        if new not in placed:
            out += bytes(-len(out) % 4)
            placed[new] = len(out)
            out += (new + "\0").encode("utf-16-le")
        row = model.texture_offset + 16 * i
        struct.pack_into("<I", out, row + 8, placed[new] - row)
    after = _tool("mdb_tool").MDBModel(bytes(out))
    want = [names.get(str(t["filename"]).casefold(), t["filename"]) for t in model.textures]
    if [t["filename"] for t in after.textures] != want or [t["name"] for t in after.textures] != [t["name"] for t in model.textures]:
        raise ForeignModelError("a model's texture names could not be changed")
    return bytes(out)


def new_name(name: str, content: str, taken) -> str:
    """Another name of the same length (asset data holds names in place); the ending keeps its meaning."""
    stem, dot, ext = name.partition(".")
    n = min(6, max(1, len(stem) - 2))
    for salt in range(1000):
        tag = hashlib.sha256(f"{name.casefold()}|{content}|{salt}".encode()).hexdigest()
        out = ("x" + tag[:n - 1] if n > 1 else tag[0]) + stem[n:] + dot + ext
        if out.casefold() != name.casefold() and not taken(out):
            return out
    raise ForeignModelError(f"no free name for {name}")


def _body_identity(family: Family, prefix: str) -> str:
    """Content of the bodies of one model, free of table positions."""
    nc, hm, st, mi = _tool("native_cache_v2"), _tool("havok_merge"), _tool("system_tables"), _tool("mad_import")
    r = family.mad_reader
    info = st._system_info(r)
    body_type = r.items[info["body_array"]].typ
    rows = nc._body_rows(r)[1]
    mats = st._record_rows(r, info["material_array"])
    mat_type = r.items[info["material_array"]].typ
    palettes = {}
    for raw in mi._variants(r)[1]:
        n, _c, o = struct.unpack("<III", raw)
        if r.items[o].typ.name == "hknpMaterialPalette":
            palettes[mi._item_string(r, n)] = o
    out = []
    for i, name in family.bodies().get(prefix.casefold(), []):
        row = bytearray(rows[i])
        mat = struct.unpack_from("<H", row, 16)[0]
        row[16:18] = row[124:126] = bytes(2)
        row[18] = 0
        out.append((name, hm.canonical_record_hash(r, body_type, bytes(row)), st._content(mat_type, mats[mat]),
                    hm.canonical_item_hash(r, palettes[name]) if name in palettes else ""))
    return _sha(repr(sorted(out)).encode())


def _type_name(family: Family, entry: dict) -> str:
    return family.rab["types"][entry["tidx"]].casefold()


class Merge:
    """Collects what the added objects need and decides about names."""

    def __init__(self, target: Family):
        self.target = target
        self.families = []
        self.new_entries = {}   # casefolded name -> (type name, blob, plain sha, hd, name)
        self.done = {}          # (family, casefolded name) -> final name
        self.body_done = {}     # (family, prefix) -> final prefix
        self.body_sources = {}  # final casefolded prefix -> (family, prefix, body identity, group identity)
        self.identity = {}
        self.new_blocks = {}    # casefolded name -> (name, payload, family)
        self.missing = set()
        self.shared = set()
        self.renamed_files = {}

    def taken(self, name: str) -> bool:
        return name.casefold() in self.new_entries or self.target.entry(name) is not None

    def same(self, name: str, type_name: str, sha: str, blob: bytes | None) -> bool:
        new = self.new_entries.get(name.casefold())
        if new:
            return (new[0], new[2]) == (type_name, sha)
        e = self.target.entry(name)
        if _type_name(self.target, e) != type_name:
            return False
        return (blob is not None and e["blob"] == blob) or self.target.plain_sha(name) == sha

    def _block(self, name: str):
        """Payload of a file inside the MAC, as it will be; None when there is none."""
        key = name.casefold()
        if key in self.new_blocks:
            return self.new_blocks[key][1]
        block = self.target.blocks.get(key)
        return block.payload if block else None

    def add_block(self, family: Family, name: str, new: str | None = None) -> None:
        payload = family.blocks[name.casefold()].payload
        have = self._block(new or name)
        if have is None:
            self.new_blocks[(new or name).casefold()] = (new or name, payload, family)
        elif have != payload:
            raise ForeignModelError(f"{name} of {family.family} and of this map are different files")

    def put(self, family: Family, names: list[str], contents: dict | None = None, may_rename: bool = True) -> dict:
        """Adds entries that must keep a common name (a texture and its .lod); returns casefolded old -> final name."""
        rows = []
        for n in names:
            e = family.entry(n)
            plain = (contents or {}).get(n.casefold())
            rows.append((n, _type_name(family, e), _sha(plain) if plain is not None else family.plain_sha(n),
                         None if plain is not None else e["blob"], plain, e.get("hd", 0)))

        def clash(name_of) -> bool:
            for n, *_ in rows:  # a model and its .mab stay together
                if n.lower().endswith(".mdb") and self.taken(name_of(n)):
                    mab = family.blocks.get((n[:-4] + ".mab").casefold())
                    if (mab.payload if mab else None) != self._block(name_of(n)[:-4] + ".mab"):
                        return True
            return any(self.taken(name_of(n)) and not self.same(name_of(n), t, sha, blob) for n, t, sha, blob, _p, _h in rows)

        final = {n.casefold(): family.entry(n)["name"] for n in names}
        if clash(lambda n: n):
            if not may_rename:
                raise ForeignModelError(f"{names[0]} of {family.family} and of this map are different files")
            base = len(names[0].partition(".")[0])
            stem = new_name(names[0], "".join(r[2] for r in rows),
                            lambda c: clash(lambda n: c.partition(".")[0] + n[base:])).partition(".")[0]
            final = {n.casefold(): stem + n[base:] for n in names}
            self.renamed_files.update({f"{family.source_id}/{n}": final[n.casefold()] for n in names})
        for n, t, sha, blob, plain, hd in rows:
            name = final[n.casefold()]
            if self.taken(name):
                self.shared.add(name.casefold())
                continue
            if blob is None:
                blob = _tool("cmpl_tool").compress_exact(plain) if family.entry(n)["blob"][:4] == b"CMPL" else plain
            self.new_entries[name.casefold()] = (t, blob, sha, hd, name)
        return final

    def model(self, family: Family, name: str) -> str:
        key = (family.source_id, name.casefold())
        if key in self.done:
            return self.done[key]
        plain = family.plain(name)
        textures = {}
        for t in textures_of(plain):
            tkey = (family.source_id, t.casefold())
            if t.casefold() in textures:
                continue
            if not family.entry(t):
                if not self.taken(t):
                    self.missing.add(t)
                textures[t.casefold()] = t
                continue
            if tkey not in self.done:
                lod = t[:-4] + ".lod.dds"
                group = [t] + ([lod] if t.lower().endswith(".dds") and family.entry(lod) else [])
                self.done[tkey] = self.put(family, group)[t.casefold()]
            textures[t.casefold()] = self.done[tkey]
        changed = {o: n for o, n in textures.items() if n.casefold() != o}
        contents = {name.casefold(): rename_textures(plain, changed)} if changed else None
        self.done[key] = self.put(family, [name], contents)[name.casefold()]
        mab = (name[:-4] + ".mab").casefold()
        if mab in family.blocks:
            self.add_block(family, family.blocks[mab].name, self.done[key][:-4] + ".mab")
        return self.done[key]

    def add(self, family: Family, obj: dict) -> dict:
        """The object as it must be written; everything it needs is collected."""
        names = {}
        tree = obj["asset_name"].lower().endswith(".trb")
        for m in models_of(obj, family):
            final = self.model(family, m)
            if final.casefold() != m.casefold():
                names[m.casefold()] = final
                names[(m[:-4] + ".mdx").casefold()] = final[:-4] + ".mdx"
        if names and tree:
            raise ForeignModelError(f"{obj['asset_name']}: this map has another tree of that name")
        for m in rab_models(obj):
            if not family.entry(m) and not self.taken(m):
                self.missing.add(m)
        models = {m[:-4].casefold() + ".mab" for m in models_of(obj, family)}
        for n in blocks_of(obj, family):
            if n.casefold() not in models:
                self.add_block(family, n)
        for n in other_files_of(obj, family):
            key = (family.source_id, n.casefold())
            if key not in self.done:
                self.done[key] = self.put(family, [n], may_rename=False)[n.casefold()]
        # Collision: bodies, the group of the same name and the names in the parts stay together.
        groups = {g["name"].casefold(): g for g in obj["groups"]}
        for prefix in sorted(body_prefixes(obj), key=str.casefold):
            key = (family.source_id, prefix.casefold())
            hkt = (prefix + ".hkt").casefold()
            if key not in self.body_done:
                self.body_done[key] = self._bodies(family, prefix, groups.get(hkt), hkt in obj["without_groups"])
            if self.body_done[key].casefold() != prefix.casefold():
                names[hkt] = self.body_done[key] + ".hkt"
        if tree and not body_prefixes(obj):  # trees without parts: the stump body is found by its name
            stem = obj["asset_name"][:-4]
            for s in sorted({stem + "_kabu", (stem[:-4] if stem.lower().endswith("_dai") else stem) + "_kabu"}):
                if family.bodies().get(s.casefold()) and self._bodies(family, s, None, False).casefold() != s.casefold():
                    raise ForeignModelError(f"{obj['asset_name']}: this map has another stump of that name")
        return renamed(obj, names) if names else obj

    def _identity(self, family: Family, prefix: str) -> str:
        key = (family.source_id, prefix.casefold())
        if key not in self.identity:
            self.identity[key] = _body_identity(family, prefix) if family.bodies().get(prefix.casefold()) else ""
        return self.identity[key]

    def _bodies(self, family: Family, prefix: str, group, without: bool) -> str:
        have = family.bodies().get(prefix.casefold())
        mine = self._identity(family, prefix)
        shape = repr([group["pieces"]]) if group else ""

        def fits(name: str) -> bool:
            """Free, or already there with the same content."""
            low = name.casefold()
            new = self.body_sources.get(low)
            if new:
                return new[2:] == (mine, shape)
            there = self.target.donor.groups().get(low + ".hkt") is not None
            if not self.target.bodies().get(low) and not there:
                return True
            if low != prefix.casefold():
                return False
            if not have and not group and not without:
                return True  # the donor map has no body of that name either; the name alone changes nothing
            theirs = repr([self.target.donor.group(low + ".hkt")["pieces"]]) if there else ""
            return theirs == shape and self._identity(self.target, prefix) == mine

        final = prefix
        if not fits(prefix):
            final = new_name(prefix + ".hkt", mine + shape, lambda n: not fits(n[:-4]))[:-4]
            self.renamed_files[f"{family.source_id}/{prefix}.hkt"] = final + ".hkt"
        low = final.casefold()
        if low not in self.body_sources and not self.target.bodies().get(low):
            self.body_sources[low] = (family, prefix, mine, shape)
        return final

    # -------- output

    def build_rab(self) -> bytes:
        tool = _tool("rab_tool")
        rab = self.target.rab
        types = list(rab["types"])
        index = {t.casefold(): i for i, t in enumerate(types)}
        entries = [dict(e) for e in rab["entries"]]
        by_type = {}
        for _key, (tname, blob, _plain, hd, name) in sorted(self.new_entries.items()):
            if tname not in index:
                index[tname] = len(types)
                types.append(next(t for f in self.families for t in f.rab["types"] if t.casefold() == tname))
            by_type.setdefault(index[tname], []).append({"name": name, "tidx": index[tname], "hd": hd, "blob": blob})
        for tidx, rows in by_type.items():  # next to the entries of their type
            at = max((i + 1 for i, e in enumerate(entries) if e["tidx"] == tidx), default=len(entries))
            if types[tidx].casefold() == "texture":  # EDF6 binds it while it loads the model: never after a model
                at = min(at, next((i for i, e in enumerate(entries) if types[e["tidx"]].casefold() == "model"), at))
            entries[at:at] = rows
        out = tool.build_ssa(entries, rab["ver"], types, preserve_order=True)
        back = tool.parse_ssa_bytes(out)
        got = {e["name"].casefold(): (back["types"][e["tidx"]].casefold(), e["hd"], e["blob"]) for e in back["entries"]}
        if len(got) != len(entries) or len(back["entries"]) != len(entries):
            raise ForeignModelError("RAB names are not unique")
        for e in rab["entries"]:
            if got.get(e["name"].casefold()) != (rab["types"][e["tidx"]].casefold(), e["hd"], e["blob"]):
                raise ForeignModelError(f"RAB entry {e['name']} changed")
        for key, (tname, blob, _plain, hd, _name) in self.new_entries.items():
            if got.get(key) != (tname, hd, blob):
                raise ForeignModelError(f"RAB entry {key} was not written")
        return out

    def build_mad(self, work: Path, base: Path | None = None) -> tuple[Path, dict]:
        """`base` is the target's MAD after other edits (sculpted terrain)."""
        mi, nc = _tool("mad_import"), _tool("native_cache_v2")
        current = base or self.target.path("MAD")
        report = {"bodies": 0, "palettes": 0, "types_from": None}
        wanted = {}
        for low, (family, prefix, _m, _g) in self.body_sources.items():
            for i, name in family.bodies().get(prefix.casefold(), []):
                rows = wanted.setdefault(family.source_id, (family, [], {}))
                rows[1].append(i)
                if low != prefix.casefold():
                    rows[2][i] = low + name[len(prefix):]
        before = nc._body_rows(nc.TagReader(nc.load_mad_payload(current)))[2]
        for k, (fam, (family, indices, names)) in enumerate(sorted(wanted.items())):
            out = work / f"step{k}.MAD"
            args = dict(native_mad=family.path("MAD"), source_body_indices=sorted(indices), out=out, body_names=names,
                        retail_target=True)
            try:
                rep = mi.import_native_bodies(authored_mad=current, **args)
            except ValueError as exc:
                retyped = work / f"types{k}.MAD"
                if "TYPE mapping" not in str(exc) or not mi.retype_mad(mad=current, types_from=family.path("MAD"), out=retyped):
                    raise ForeignModelError(f"collision of {fam} cannot be added: {exc}") from exc
                report["types_from"] = fam
                rep = mi.import_native_bodies(authored_mad=retyped, **args)
            report["bodies"] += rep["imported_body_count"]
            report["palettes"] += len(rep["imported_palettes"])
            current = out
        after = nc._body_rows(nc.TagReader(nc.load_mad_payload(current)))[2]
        if sorted(after) != sorted(before + [rows[2].get(i) or dict(n for v in rows[0].bodies().values() for n in v)[i]
                                             for rows in wanted.values() for i in rows[1]]):
            raise ForeignModelError("the collision file does not have the expected bodies")
        return current, report


def _source_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _loose_blocks(donor: Family) -> list[Path]:
    """Standalone native MAPB/MAPO package: auxiliary MARC blocks beside the tables."""
    kinds = BLOCK_KINDS if f"{donor.family}.RAB" in donor.files else tuple(k for k in BLOCK_KINDS if k != ".dds")
    return sorted((path for path in donor.files.values()
                   if path.suffix.casefold() in kinds), key=lambda path: path.name.casefold())


def _loose_rab_payloads(donor: Family) -> list[Path]:
    if f"{donor.family}.RAB" in donor.files:
        return []
    return sorted((path for path in donor.files.values()
                   if path.suffix.casefold() in (".mdb", ".dds")), key=lambda path: path.name.casefold())


def _pack_loose_rab(donor: Family) -> None:
    """Archive already-native MDB and DDS files with the retained SSA/CMPL owners."""
    paths = _loose_rab_payloads(donor)
    cmpl = _tool("cmpl_tool")
    compiler = _tool("map_author_compiler")
    payloads, layouts = {}, {}
    for path in paths:
        blob = path.read_bytes()
        raw = cmpl.decompress(blob) if blob.startswith(b"CMPL") else blob
        if path.suffix.casefold() == ".mdb":
            textures_of(raw)  # parse existing native MDB
        else:
            layouts[path.name.casefold()] = compiler._dds_mip_layout(raw)
        payloads[path.name.casefold()] = (path.name, blob if blob.startswith(b"CMPL") else cmpl.compress_fast(raw))
    rows = []
    for key, (name, blob) in payloads.items():
        hd = 0
        if key.endswith(".mdb"):
            tidx = 2
        elif key.endswith(".lod.dds"):
            base = key[:-8] + ".dds"
            if base not in layouts:
                raise ForeignModelError(f"loose package LOD has no HD companion: {name}")
            high, low = layouts[base], layouts[key]
            if high["fourcc"] != low["fourcc"] or not any(
                    (level["width"], level["height"]) == (low["width"], low["height"])
                    for level in high["levels"][1:]):
                raise ForeignModelError(f"loose package DDS pair has incompatible layouts: {name}")
            tidx = 0
        else:
            hd = int(key[:-4] + ".lod.dds" in layouts)
            tidx = hd
        rows.append({"name": name, "blob": blob, "tidx": tidx, "hd": hd})
    if not any(row["tidx"] == 2 for row in rows):
        raise ForeignModelError("standalone package needs RAB or loose native MDB/DDS resources")
    rab = _tool("rab_tool")
    donor._rab = rab.parse_ssa_bytes(rab.build_ssa(rows, 272, ["TEXTURE", "HD-TEXTURE", "MODEL"], preserve_order=True))
    donor._entries = {entry["name"].casefold(): entry for entry in donor._rab["entries"]}


def bind_local_family(source_path: Path) -> dict:
    """Bind a native MAC family or loose native placement package to file identities."""
    source_path = Path(source_path).resolve()
    family = source_path.stem.upper()
    extension = source_path.suffix[1:].upper()
    if not source_path.is_file() or extension not in ("MAC", "MAPB") or not re.fullmatch(r"[A-Z0-9_]{1,64}", family):
        raise ForeignModelError("select a native family MAC or standalone MAPB")
    donor = Family(source_path.parent, family)
    if donor.path(extension).resolve() != source_path:
        raise ForeignModelError("ambiguous native donor source")
    suffixes = ["MAC", "RAB", "MAD"] if extension == "MAC" else ["MAPB", "MAPO", "MAD"]
    if extension == "MAPB" and f"{family}.RAB" in donor.files:
        suffixes.insert(2, "RAB")
    nav = [part for part in NAV_SUFFIXES if f"{family}.{part}" in donor.files]
    if nav and len(nav) != len(NAV_SUFFIXES):
        raise ForeignModelError("local donor NAV set is incomplete")
    paths = {ext: donor.path(ext) for ext in suffixes + nav}
    if extension == "MAPB":
        # Native loose blocks are explicitly scoped to the package's own directory.
        candidates = [p for p in source_path.parent.iterdir() if p.is_file()]
        relevant_names = set(paths.values()) | set(_loose_blocks(donor)) | set(_loose_rab_payloads(donor))
        for path in relevant_names:
            if sum(p.name.casefold() == path.name.casefold() for p in candidates) != 1:
                raise ForeignModelError(f"ambiguous native package file: {path.name}")
        paths.update({"BLOCK:" + path.name: path for path in _loose_blocks(donor)})
        paths.update({"RABFILE:" + path.name: path for path in _loose_rab_payloads(donor)})
    hashes = {key: _source_digest(path) for key, path in paths.items()}
    # Preserve the identity of existing MAC bindings. Loose packages also bind
    # block names to content, since names are meaningful references in EDF6.
    identity = "".join(hashes.values())
    if extension == "MAPB":
        identity = "".join(f"{key}\0{digest}\0" for key, digest in hashes.items())
    token = "LOCAL_" + _sha(identity.encode())[:40].upper()
    return {"family": token, "source_family": family, "directory": str(source_path.parent), "sha256": hashes}


def open_local_family(binding: dict) -> Family:
    if not isinstance(binding, dict) or set(binding) != {"family", "source_family", "directory", "sha256"}:
        raise ForeignModelError("invalid local donor binding")
    family = binding["source_family"]
    hashes = binding["sha256"]
    if (not isinstance(family, str) or not re.fullmatch(r"[A-Z0-9_]{1,64}", family)
            or not isinstance(binding["directory"], str) or not isinstance(hashes, dict)
            or ("MAC" in hashes) == ("MAPB" in hashes)):
        raise ForeignModelError("invalid local donor family")
    directory = Path(binding["directory"])
    if not directory.is_absolute() or not directory.is_dir():
        raise ForeignModelError("local donor directory is missing")
    donor = Family(directory, family)
    loose = "MAPB" in hashes
    actual = bind_local_family(donor.path("MAPB" if loose else "MAC"))
    if actual != binding:
        raise ForeignModelError("local donor files changed; import the new source again")
    if loose:
        _builder, _templates, block, _parse, build = _modules()
        # The existing container writer only wraps already native placement data.
        blocks = [block("map.mapb", donor.path("MAPB").read_bytes()),
                  block("map.mapo", donor.path("MAPO").read_bytes())]
        blocks.extend(block(path.name, path.read_bytes()) for path in _loose_blocks(donor))
        donor._mac = build(blocks)
        donor._loose_rab = "RAB" not in hashes
    donor._source_id = binding["family"]
    return donor


def local_sources(document: dict) -> dict:
    bindings = {}
    for row in normalize(document):
        local = row.get("local_source")
        family = row["family"]
        if local is not None:
            if not isinstance(local, dict) or local.get("family") != family or not family.startswith("LOCAL_"):
                raise ForeignModelError("invalid local donor identity")
            if family in bindings and bindings[family] != local:
                raise ForeignModelError("conflicting local donor bindings")
            bindings[family] = local
        elif family.startswith("LOCAL_"):
            raise ForeignModelError("local donor binding missing")
    return bindings


def normalize(document: dict) -> list[dict]:
    if not isinstance(document, dict) or document.get("schema") != INTENT_SCHEMA:
        raise ForeignModelError("unsupported document for models of other maps")
    rows = document.get("additions")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ADDITIONS:
        raise ForeignModelError(f"1..{MAX_ADDITIONS} models of other maps can be added")
    for r in rows:
        if not isinstance(r, dict) or not {"family", "source_index", "asset_name", "position", "rotation_deg"} <= set(r) or not set(r) <= {"family", "source_index", "asset_name", "position", "rotation_deg", "distant", "local_source"}:
            raise ForeignModelError("a model of another map has unsupported fields")
        if "distant" in r and type(r["distant"]) is not bool:
            raise ForeignModelError(f"{r['asset_name']}: invalid distant flag")
        if not isinstance(r["family"], str) or not re.fullmatch(r"[A-Z0-9_]{1,64}", r["family"]) or type(r["source_index"]) is not int:
            raise ForeignModelError("a model of another map has no valid source")
        for k in ("position", "rotation_deg"):
            v = r[k]
            if not isinstance(v, list) or len(v) != 3 or any(
                    type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1e6 for x in v):
                raise ForeignModelError(f"{r['asset_name']}: invalid {k}")
    return rows


def add_models(target: Family, document: dict, open_family, work: Path, collision: bool = True) -> dict:
    """New MAC and RAB bytes and the path of the new MAD (in `work`). `open_family(name)` gives a donor map.

    Without `collision` the caller runs `merge.build_mad` itself, on a MAD it has edited before."""
    rows = normalize(document)
    bindings = local_sources(document)
    families, objects, additions = {}, {}, []
    merge = Merge(target)
    for r in rows:
        fam = r["family"]
        if fam not in families:
            families[fam] = open_local_family(bindings[fam]) if fam in bindings else open_family(fam)
            merge.families.append(families[fam])
        key = (fam, r["source_index"], r.get("distant"))
        if key not in objects:
            obj = take_object(families[fam].donor, r["source_index"])
            if obj["asset_name"] != r["asset_name"]:
                raise ForeignModelError(f"{fam}:{r['source_index']} is {obj['asset_name']}, not {r['asset_name']}")
            if "distant" in r:
                t1_raw = bytearray(obj["t1_raw"])
                struct.pack_into("<I", t1_raw, 0x20, 1 if r["distant"] else 0)
                obj = {**obj, "t1_raw": bytes(t1_raw), "asset_key": _sha((obj["asset_key"] + repr(bool(r["distant"]))).encode())}
            objects[key] = merge.add(families[fam], obj)
        additions.append((objects[key], [float(x) for x in r["position"]], [float(x) for x in r["rotation_deg"]]))
    mb, mo = mac_tables(target.mac)
    new_mo, mo_report = append_mapo(mo, [a[0] for a in additions])
    new_mb, mb_report = append_mapb(mb, additions, "EDF6_FOREIGN_" + _sha(target.mac)[:24])
    check_appended(mb, mo, new_mb, new_mo, additions)
    rab = merge.build_rab()
    mad, mad_report = merge.build_mad(Path(work)) if collision else (None, None)
    return {"mac": replace_tables(target.mac, new_mb, new_mo, merge.new_blocks), "rab": rab, "mad": mad, "merge": merge,
            "report": {"schema": "EDF6_NATIVE_FOREIGN_MODELS_V1", "added": len(additions), "models": len(objects),
                       "source_families": sorted(families), "assets_added": mb_report["assets_added"],
                       "collision_groups_added": mo_report["groups_added"], "collision": mad_report,
                       "mac_files_added": sorted(n for n, _p, _f in merge.new_blocks.values()),
                       "files_added": len(merge.new_entries), "files_shared": len(merge.shared),
                       "renamed": dict(sorted(merge.renamed_files.items())),
                       "not_in_source_rab": sorted(merge.missing), "edf6_game_qualified": False}}


# ---------------------------------------------------------------- a map made with the map tools

NAV_SUFFIXES = ("NAVMESH.HKT", "NAVMESH.NVMD", "NAVMESH_H.HKT", "NAVMESH_H.NVMD")


def add_to_new_map(build_dir, family: str, document: dict, game_dir) -> dict:
    """Objects of the game's maps in a map built by the map tools: MAC, RAB, MAD and, when it has one, the NAV.

    Everything is made and checked in a work folder first; the files of the build are replaced at the end."""
    import os
    import tempfile
    import native_map_fork_build as fork
    build = Path(build_dir).resolve()
    family = family.upper()
    stored = (build / f"{family}.MAC").read_bytes()
    mb, mo = mac_tables(stored)
    bindings = local_sources(document)
    needs_game = any(row["family"] not in bindings for row in normalize(document))
    if needs_game and game_dir is None:
        raise ForeignModelError("game folder is required for a game donor")
    parts = game_parts(game_dir) if needs_game else {}
    with tempfile.TemporaryDirectory(prefix=f".{family}.models-", dir=str(build.parent)) as folder:
        work = Path(folder)

        def open_family(name):
            if name not in parts:
                raise ForeignModelError(f"the game has no map {name}")
            return GameFamily(parts[name], name, work)

        target = Family(build, family, replace_tables(stored, mb, game_layout(mo)))
        made = add_models(target, document, open_family, work)
        report = made["report"]
        out = {f"{family}.MAC": made["mac"], f"{family}.RAB": made["rab"], f"{family}.MAD": Path(made["mad"]).read_bytes()}
        before, after = fork._placements(target.mac), fork._placements(made["mac"])
        files = {n: build / f"{family}.{n}" for n in NAV_SUFFIXES}
        report["navigation"], report["navigation_note"] = None, ""
        if all(p.is_file() for p in files.values()):
            first = len(before)
            added = [(first + k, row["family"], row["source_index"]) for k, row in enumerate(normalize(document))]
            nav, nav_report = fork._fit_objects({n: p.read_bytes() for n, p in files.items()}, before, after, added, None,
                                                game_dir, lambda *_a: None, local_sources(document))
            import native_object_nav
            report["navigation"] = nav_report
            report["navigation_note"] = nav_report["error"] if nav_report.get("error") else native_object_nav.note(nav_report)
            out.update({f"{family}.{n}": data for n, data in nav.items()})
        for name, data in out.items():
            (work / ("new_" + name)).write_bytes(data)
        for name in out:
            os.replace(work / ("new_" + name), build / name)
    return report


# ---------------------------------------------------------------- the game's maps: list and preview

CATALOG_SCHEMA = "edf6-native-model-catalog-v1"


class GameFamily(Family):
    """A map read straight from the game archives (read only); its MAD is unpacked into `work` when needed."""

    def __init__(self, parts: dict, family: str, work):
        self.family = family.upper()
        self.files = {}
        self._mac = self._rab = self._entries = self._donor = self._bodies = self._reader = self._blocks = None
        self._plain = {}
        self._parts, self._work = parts, Path(work) if work else None

    def read(self, ext: str) -> bytes:
        part = self._parts.get("." + ext)
        if part is None:
            raise ForeignModelError(f"{self.family}.{ext} is not in the game archives")
        return _tool("native_game_catalog").cpk.read_entry({"path": str(part[0])}, part[1])

    @property
    def mac(self) -> bytes:
        if self._mac is None:
            self._mac = self.read("MAC")
        return self._mac

    @property
    def rab(self) -> dict:
        if self._rab is None:
            self._rab = _tool("rab_tool").parse_ssa_bytes(self.read("RAB"))
            self._entries = {e["name"].casefold(): e for e in self._rab["entries"]}
        return self._rab

    def path(self, ext: str):
        p = self._work / f"{self.family}.{ext}"
        if not p.is_file():
            p.write_bytes(self.read(ext))
        return p


def game_parts(game_dir) -> dict:
    """Map family -> archive entries of its MAC, MAD and RAB."""
    _n, found = _tool("native_game_catalog")._discover_map_families(Path(game_dir))
    return {stem.split("/")[-1].upper(): parts for stem, parts in found.items()}


def game_nav(game_dir, family: str) -> dict:
    """The four NAV files of a map of the game, by suffix; empty when it has none."""
    catalog, out = _tool("native_game_catalog"), {}
    want = {f"{family.upper()}.{n}.{e}": f"{n}.{e}" for n in ("NAVMESH", "NAVMESH_H") for e in ("HKT", "NVMD")}
    for archive in catalog.v1_index.discover_archives(Path(game_dir)):
        for entry in catalog.cpk.index(archive).get("entries", []):
            path = catalog.v1_index._norm_virtual(entry.path).upper()
            suffix = want.get(Path(path).name) if path.startswith("MAP/") else None
            if suffix and suffix not in out:
                out[suffix] = catalog.cpk.read_entry({"path": str(archive)}, entry)
    return out if len(out) == len(want) else {}


def _catalog_rows(donor: DonorMap) -> list:
    rows = {}
    for i in range(donor.t2c):
        name = donor.asset_name(i)
        if name.lower().rsplit(".", 1)[-1] not in ("mdx", "mosb", "trb"):
            continue
        row = rows.setdefault(name, {"count": 0, "variants": {}})
        row["count"] += 1
        if len(row["variants"]) < 64:
            try:
                obj = take_object(donor, i)
            except ForeignModelError:
                continue
            key = _sha(repr([(s[4], s[20], s[24], s[32]) for s in obj["slots"]]).encode())
            row["variants"].setdefault(key, [i, 0])[1] += 1
    out = []
    for name, row in sorted(rows.items()):
        if row["variants"]:
            index = max(row["variants"].values(), key=lambda v: (v[1], -v[0]))[0]
            out.append([name, index, row["count"]])
    return out


def _catalog_one(task) -> tuple[str, list, str]:
    family, parts = task
    try:
        donor = GameFamily(parts, family, None).donor
        return family, _catalog_rows(donor), _sha(donor_mac(parts, family))
    except (ForeignModelError, ValueError, KeyError, IndexError, struct.error) as exc:
        return family, [], f"error: {exc}"


def build_local_catalog(source_path) -> dict:
    binding = bind_local_family(Path(source_path))
    donor = open_local_family(binding)
    donor.rab  # refuse malformed SSA before registration
    rows = _catalog_rows(donor.donor)
    if "MAPB" in binding["sha256"]:
        entries = donor.rab["entries"]
        if len(donor._entries) != len(entries) or any(not 0 <= entry["tidx"] < len(donor.rab["types"]) for entry in entries):
            raise ForeignModelError("standalone package has invalid or duplicate RAB entries")
        # A standalone package may not silently rely on another map's visual assets.
        for name, index, _count in rows:
            obj = take_object(donor.donor, index)
            models = models_of(obj, donor)
            if not models:
                raise ForeignModelError(f"{name}: standalone package has no MDB model")
            if name.lower().endswith(".trb"):
                if name.casefold() not in donor.blocks:
                    raise ForeignModelError(f"{name}: standalone package is missing its TRB rule")
                for reference in _tree_names(obj, donor):
                    suffix = Path(reference).suffix.lower()
                    resource = reference[:-4] + ".mdb" if suffix == ".mdx" else reference
                    if suffix in (".mdb", ".mdx", ".dds") and not donor.entry(resource) and resource.casefold() not in donor.blocks:
                        raise ForeignModelError(f"{name}: missing TRB resource {resource}")
            for slot in _all_slots(obj):
                visual = slot[32]
                if isinstance(visual, str) and visual.lower().endswith(".mdb") and not donor.entry(visual):
                    raise ForeignModelError(f"{name}: missing visual resource {visual}")
            for model in models:
                for texture in textures_of(donor.plain(model)):
                    if not donor.entry(texture):
                        raise ForeignModelError(f"{name}: missing texture {texture}")
    if not rows:
        raise ForeignModelError("local donor has no supported MDX/MOSB/TRB placements")
    return {"schema": CATALOG_SCHEMA, "local_source": binding,
            "models": [{"name": name, "maps": [{"family": binding["family"], "index": index,
                        "count": count, "label": "Local: " + binding["source_family"]}]}
                       for name,index,count in rows]}


def donor_mac(parts, family) -> bytes:
    return GameFamily(parts, family, None).mac


def build_catalog(game_dir) -> dict:
    """Every placeable model of every map: name -> maps that have it, with one placement to copy from."""
    from concurrent.futures import ProcessPoolExecutor
    import os
    parts = game_parts(game_dir)
    tasks = [(f, {k: (str(v[0]), v[1]) for k, v in p.items()}) for f, p in sorted(parts.items())]
    models, problems = {}, {}
    with ProcessPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        for family, rows, state in pool.map(_catalog_one, tasks):
            if state.startswith("error"):
                problems[family] = state
            for name, index, count in rows:
                entry = models.setdefault(name.casefold(), {"name": name, "maps": []})
                entry["maps"].append({"family": family, "index": index, "count": count})
    for entry in models.values():
        entry["maps"].sort(key=lambda m: (-m["count"], m["family"]))
    return {"schema": CATALOG_SCHEMA, "maps": len(tasks), "problems": problems,
            "models": sorted(models.values(), key=lambda m: m["name"].casefold())}


def empty_tables(header: bytes) -> tuple[bytes, bytes]:
    """MAPB and MAPO without any object."""
    mb = bytearray(header[:0x90])
    struct.pack_into("<II", mb, 8, 0x90, 0)
    struct.pack_into("<4I", mb, 0x18, 0x90, 0, 0x90, 0)
    for off in (0x70, 0x78, 0x7C, 0x88):
        struct.pack_into("<i", mb, off, 0)
    mo = bytearray(0x60)
    mo[:4] = b"MAPO"
    struct.pack_into("<II", mo, 8, 0x60, 0)
    struct.pack_into("<II", mo, 0x48, 0x60, 0)
    struct.pack_into("<IIII", mo, 0x50, 0x60, 0, 0x60, 0)
    return bytes(mb), bytes(mo)


def write_preview(family: Family, index: int, out_dir) -> dict:
    """A tiny map with one object of `family`: `<out>/MODEL.MAC` and `<out>/MODEL.RAB`, for the editor's 3D view."""
    obj = take_object(family.donor, index)
    _b, _t, block, parse_marc, build_marc = _modules()
    blocks = {b.name.casefold(): b for b in parse_marc(family.mac)[1]}
    old_mb = blocks["map.mapb"].payload
    mb, mo = empty_tables(old_mb)
    new_mo, _ = append_mapo(mo, [obj])
    new_mb, _ = append_mapb(mb, [(obj, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0])], "EDF6_PREVIEW")
    got = take_object(DonorMap(new_mb, new_mo), 0)
    if any(got[k] != obj[k] for k in ("slots", "far", "graph", "groups", "object_strings", "t1_strings")):
        raise ForeignModelError(f"{obj['asset_name']}: the preview does not read back")
    mac = build_marc([block(b.name, {"map.mapb": new_mb, "map.mapo": new_mo}[k], b.u1, b.u2, b.u3)
                      for k, b in blocks.items() if k in ("map.mapb", "map.mapo")] +
                     [block(b.name, b.payload, b.u1, b.u2, b.u3) for b in (blocks[n.casefold()] for n in blocks_of(obj, family))])
    names = {}
    for m in models_of(obj, family):
        names.setdefault(m.casefold(), m)
        for t in textures_of(family.plain(m)):
            for n in (t, t[:-4] + ".lod.dds" if t.lower().endswith(".dds") else t):
                if family.entry(n):
                    names.setdefault(n.casefold(), n)
    for n in other_files_of(obj, family):
        names.setdefault(n.casefold(), n)
    entries = [e for e in family.rab["entries"] if e["name"].casefold() in names]
    rab = _tool("rab_tool").build_ssa(entries, family.rab["ver"], family.rab["types"], preserve_order=True)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "MODEL.MAC").write_bytes(mac)
    (out / "MODEL.RAB").write_bytes(rab)
    return {"family": family.family, "index": index, "asset_name": obj["asset_name"], "files": len(entries),
            "source_mac_sha256": _sha(family.mac), "rab_bytes": len(rab)}


def main(argv=None) -> int:
    import argparse
    import json
    import os
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("catalog")
    c.add_argument("--game-dir", required=True)
    c.add_argument("--output", required=True)
    lc = sub.add_parser("local-catalog")
    lc.add_argument("--source", "--mac", dest="source", required=True)
    lc.add_argument("--game-dir")
    lc.add_argument("--output", required=True)
    vc = sub.add_parser("verify-local-catalog", help="Verify source identity before reusing a cached preview")
    vc.add_argument("--local-catalog", required=True)
    vc.add_argument("--family", required=True)
    vc.add_argument("--game-dir")
    p = sub.add_parser("preview")
    p.add_argument("--game-dir")
    p.add_argument("--family", required=True)
    p.add_argument("--index", type=int, nargs="+", required=True, help="several: each in <output>/<index>, failures are skipped")
    p.add_argument("--output", required=True)
    p.add_argument("--local-catalog")
    m = sub.add_parser("new-map")
    m.add_argument("--game-dir")
    m.add_argument("--build", required=True, help="folder of a finished build of the map tools")
    m.add_argument("--family", required=True)
    m.add_argument("--foreign-models", required=True)
    m.add_argument("--output", required=True, help="report")
    args = ap.parse_args(argv)
    try:
        if args.command == "verify-local-catalog":
            binding = json.loads(Path(args.local_catalog).read_text(encoding="utf-8"))["local_source"]
            if binding["family"] != args.family:
                raise ForeignModelError("local catalog identity differs from requested source")
            open_local_family(binding)
            print("PASS")
            return 0
        elif args.command == "new-map":
            doc = add_to_new_map(args.build, args.family, json.loads(Path(args.foreign_models).read_text(encoding="utf-8-sig")), args.game_dir)
            target = Path(args.output)
        elif args.command == "local-catalog":
            doc = build_local_catalog(args.source)
            target = Path(args.output)
        elif args.command == "catalog":
            doc = build_catalog(args.game_dir)
            target = Path(args.output)
        else:
            if args.local_catalog:
                binding = json.loads(Path(args.local_catalog).read_text(encoding="utf-8"))["local_source"]
                if binding["family"] != args.family:
                    raise ForeignModelError("local catalog identity differs from requested source")
                family = open_local_family(binding)
            else:
                if not args.game_dir:
                    raise ForeignModelError("game folder is required for a game donor")
                parts = game_parts(args.game_dir)
                if args.family.upper() not in parts:
                    raise ForeignModelError(f"the game has no map {args.family}")
                family = GameFamily(parts[args.family.upper()], args.family, None)
            if len(args.index) == 1:
                doc = write_preview(family, args.index[0], args.output)
            else:
                doc = {}
                for index in args.index:
                    try:
                        doc[index] = write_preview(family, index, Path(args.output) / str(index))
                    except (ForeignModelError, ValueError, KeyError, struct.error) as exc:
                        doc[index] = {"error": str(exc)}
            target = Path(args.output) / "MODEL.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, target)
    except (ForeignModelError, ValueError, KeyError, OSError, struct.error) as exc:
        print(f"REFUSED: {exc}")
        return 2
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
