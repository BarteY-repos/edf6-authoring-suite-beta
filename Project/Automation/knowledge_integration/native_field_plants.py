"""F5: plants (grass, trees, shrubs, small objects) follow an F2 height edit.

Field vegetation is not placed in the MAPB. The FMB's trailing table 2 says what grows in which
cell, table 3 holds the jitter, and the MAPO inside the MAC stores one world height (float32) per
occupied cell, groups in order and cells row-major (world height: it includes the height of the
Field placement, +80 m on IG_PLATEAU). EDF6 reads those heights, so plants on edited
ground would float or be buried. Heights are moved in place by exactly the change of the ground the
plant stands on; nothing else in the MAC changes and its size stays.

Layout facts: owner corpus (`fmex.py`, Knowledge `edf41-sk-terrain`); checked here on the file
itself: the array must be unique in the MAC and must agree with the source terrain.
"""
from __future__ import annotations

import math
import struct
from collections import defaultdict

import numpy as np

import native_fmb_vertex_edit as fmb_writer

CELL = 4.0
GROUND_TOLERANCE = 0.5
SAMPLE = 200
MIN_STANDING = 0.25  # IG_2000MPARK1 has 36%, every other Field 80% or more


class FieldPlantsError(ValueError):
    pass


def _groups(fmb: bytes):
    """Read the native cell arrays and jitter table in stored order."""
    header = struct.unpack_from("<11I", fmb, 0)
    table, jitter_table, jitter_count = header[5:8]
    groups, first = struct.unpack_from("<Ii", fmb, table)
    if not groups:
        return [], ()
    if (groups > 64 or first != 8 or jitter_count != 256 or
            jitter_table + 4096 > len(fmb)):
        raise FieldPlantsError("unsupported Field vegetation table")
    jitters = [struct.unpack_from("<4f", fmb, jitter_table + 16 * i) for i in range(256)]
    result = []
    for g in range(groups):
        at = table + first + 0x28 * g
        _, cell, cols, rows, ox, oz, types, kind, jitter, records = struct.unpack_from("<ifIIffIiii", fmb, at)
        if not (0 < cols <= 8192 and 0 < rows <= 8192 and 0 <= types <= 254 and
                cell > 0 and all(math.isfinite(v) for v in (cell, ox, oz))):
            raise FieldPlantsError("unsupported Field vegetation grid")
        count = cols * rows
        k, j = at + kind, at + jitter
        if min(k, j) < table + 8 + groups * 40 or max(k, j) + count > jitter_table or abs(k-j) < count:
            raise FieldPlantsError("Field vegetation grid is cut off or overlaps")
        if any(v != 255 and v >= types for v in fmb[k:k + count]):
            raise FieldPlantsError("unknown Field vegetation species")
        result.append((cell, cols, rows, ox, oz, types, k, j, at + records))
    return result, jitters


def _text(fmb, at):
    end = at
    while 0 <= end and end + 2 <= len(fmb) and fmb[end:end + 2] != b"\0\0":
        end += 2
    if at < 0 or end + 2 > len(fmb):
        raise FieldPlantsError("Field vegetation name is cut off")
    return fmb[at:end].decode("utf-16le")


def read_table(fmb: bytes) -> tuple[list[dict], tuple]:
    """Vegetation groups as dicts (cells, jitter numbers, species as (record, name, file)) and the jitter table."""
    groups, jitters = _groups(fmb)
    if groups:
        _validate_stamp_layout(fmb, groups, jitters)
    table = struct.unpack_from("<I", fmb, 20)[0]
    out = []
    for g, (cell, cols, rows, ox, oz, types, kinds, jitter, records) in enumerate(groups):
        at, size = table + 8 + 0x28 * g, cols * rows
        species = []
        for t in range(types):
            rec = records + 0x40 * t
            _kind, name, file = struct.unpack_from("<Iii", fmb, rec)
            species.append((fmb[rec:rec + 0x40], _text(fmb, rec + name), _text(fmb, rec + file)))
        out.append({"name": _text(fmb, at + struct.unpack_from("<i", fmb, at)[0]), "cell": cell, "cols": cols, "rows": rows,
                    "ox": ox, "oz": oz, "kinds": fmb[kinds:kinds + size], "jitters": fmb[jitter:jitter + size], "types": species})
    return out, tuple(jitters)


def write_table(fmb: bytes, groups: list[dict], jitters) -> bytes:
    """The terrain with these vegetation groups in place of its own; geometry and material tables stay as they are."""
    table = bytearray(struct.pack("<Ii", len(groups), 8) + bytes(0x28 * len(groups)))

    def put(data: bytes) -> int:
        at = len(table)
        table.extend(data)
        return at

    def pad():
        while len(table) % 4:
            table.append(0)

    for g, group in enumerate(groups):
        at = 8 + 0x28 * g
        kinds = put(group["kinds"])
        pad()
        jitter = put(group["jitters"])
        pad()
        records = put(bytes(0x40 * len(group["types"])))
        name = put((group["name"] + "\0").encode("utf-16le"))
        pad()
        for t, (record, species, file) in enumerate(group["types"]):
            rec = records + 0x40 * t
            row = bytearray(record)
            species_at = put((species + "\0").encode("utf-16le"))
            file_at = put((file + "\0").encode("utf-16le"))
            pad()
            struct.pack_into("<II", row, 4, species_at - rec, file_at - rec)
            table[rec:rec + 0x40] = row
        struct.pack_into("<ifIIffIiii", table, at, name - at, group["cell"], group["cols"], group["rows"], group["ox"], group["oz"],
                         len(group["types"]), kinds - at, jitter - at, records - at)
    places = b"".join(struct.pack("<4f", *j) for j in jitters)
    h = list(struct.unpack_from("<11I", fmb, 0))
    start, after = h[5], h[8]
    h[6] = start + len(table)
    h[7] = len(jitters)
    h[8] = h[6] + len(places)
    out = bytearray(fmb[:start]) + table + places + fmb[after:]
    struct.pack_into("<11I", out, 0, *h)
    return bytes(out)


def _position(group, index, jitter):
    cell, cols, _, ox, oz = group[:5]
    return (index % cols + jitter[1]) * cell + ox, (index // cols + jitter[2]) * cell + oz


def read_plant_positions(fmb: bytes) -> list[tuple[float, float]]:
    """World X/Z of every occupied vegetation cell in stored-height order."""
    groups, jitters = _groups(fmb)
    out = []
    for group in groups:
        _, cols, rows, _, _, _, k, j, _ = group
        for i, value in enumerate(fmb[k:k + cols * rows]):
            if value != 255:
                out.append(_position(group, i, jitters[fmb[j + i]]))
    return out


def _validate_stamp_layout(fmb, groups, jitters):
    """Refuse overlapping mutable arrays or type records before editing bytes."""
    _, table, jitter_table = struct.unpack_from("<3I", fmb, 16)
    spans = []
    for group in groups:
        _, cols, rows, _, _, types, kinds, jitter, records = group
        size = cols * rows
        spans.extend([(kinds, kinds+size), (jitter, jitter+size)])
        if types:
            if records < table+8+40*len(groups) or records+64*types > jitter_table:
                raise FieldPlantsError("Field species records are outside vegetation table")
            spans.append((records,records+64*types))
    spans.sort()
    if any(a[1] > b[0] for a,b in zip(spans,spans[1:])):
        raise FieldPlantsError("overlapping Field vegetation arrays")
    if any(not all(math.isfinite(v) for v in j) or not (0 <= j[1] <= 1 and 0 <= j[2] <= 1)
           for j in jitters):
        raise FieldPlantsError("invalid Field vegetation jitter")


def _eligible(fmb, groups, installed):
    eligible = set()
    for g, group in enumerate(groups):
        _, cols, rows, _, _, types, k, _, _ = group
        eligible.update((g, t) for t in set(fmb[k:k + cols * rows]) if t != 255)
    for g, t in installed:
        if not 0 <= g < len(groups) or not 0 <= t < groups[g][5]:
            raise FieldPlantsError("stale installed vegetation species")
        eligible.add((g, t))
    return eligible


def species_options(fmb: bytes, installed=()):
    groups, jitters = _groups(fmb)
    _validate_stamp_layout(fmb, groups, jitters)
    options = []
    for g, t in sorted(_eligible(fmb, groups, installed)):
        rec = groups[g][8] + 64 * t
        if rec < 0 or rec + 64 > len(fmb):
            raise FieldPlantsError("Field species records are cut off")
        start = rec + struct.unpack_from("<i", fmb, rec + 8)[0]
        if start < 0 or start >= len(fmb):
            raise FieldPlantsError("Field species name is outside FMB")
        end = start
        while end + 2 <= len(fmb) and fmb[end:end + 2] != b"\0\0":
            end += 2
        if end + 2 > len(fmb):
            raise FieldPlantsError("unterminated Field species name")
        options.append({"group": g, "type": t, "name": fmb[start:end].decode("utf-16le")})
    return options


def single_tree(fmb, heights, group_index, species, x, z, height_at, installed):
    """Use one unreferenced jitter record, never move an existing plant."""
    groups, jitters = _groups(fmb)
    _validate_stamp_layout(fmb, groups, jitters)
    eligible = _eligible(fmb, groups, installed)
    if not 0 <= group_index < len(groups) or (group_index, species) not in eligible:
        raise FieldPlantsError("choose an installed tree")
    group = groups[group_index]
    cell, cols, rows, ox, oz, _, kinds, offsets, _ = group
    if not all(map(math.isfinite, (x, z))) or not (ox <= x < ox + cols*cell and oz <= z < oz + rows*cell):
        raise FieldPlantsError("tree coordinates outside the planting grid")
    u, v = (x-ox)/cell, (z-oz)/cell
    at = int(v)*cols + int(u)
    if fmb[kinds+at] != 255:
        raise FieldPlantsError("this tree cell is occupied; erase the old tree first")
    used, ordinal, count = set(), 0, 0
    for g, (_, w, h, _, _, _, k, j, _) in enumerate(groups):
        for i in range(w*h):
            if fmb[k+i] != 255:
                used.add(fmb[j+i])
                count += 1
                ordinal += (g, i) < (group_index, at)
    if count != len(heights) or not all(map(math.isfinite, heights)):
        raise FieldPlantsError("invalid plant heights")
    dx, dz = struct.unpack("<ff", struct.pack("<ff", u-int(u), v-int(v)))
    slot = next((i for i, t in enumerate(jitters) if t[1:3] == (dx, dz)), None)
    if slot is None:
        slot = next((i for i in range(255, -1, -1) if i not in used), None)
    if slot is None:
        raise FieldPlantsError("all 256 offsets are in use; no existing plant was moved")
    turn, _, _, size = jitters[slot]
    record = (turn, dx, dz, size)
    actual = _position(group, at, record)
    y = height_at({ordinal: actual}).get(ordinal)
    if y is None or not math.isfinite(y):
        raise FieldPlantsError("no unambiguous terrain height at this point")
    out = bytearray(fmb)
    table = struct.unpack_from("<I", fmb, 24)[0]
    struct.pack_into("<4f", out, table + 16*slot, *record)
    out[kinds+at], out[offsets+at] = species, slot
    result = list(heights)
    result.insert(ordinal, y)
    return bytes(out), result, {"changed": 1, "plants": len(result),
                                "position": [actual[0], y, actual[1]], "installed_species": sorted(eligible)}


def stamp(fmb: bytes, heights, group_index: int, species: int, center, radius: float,
          density: float, height_at, installed=()):
    """Plant/replace or erase (-1) a single group inside a circle.

    Unchanged occupied cells retain their exact height and jitter. New cells
    sample actual terrain triangles and get stable jitter and density selection.
    """
    if not all(math.isfinite(v) for v in (*center, radius, density)) or radius <= 0 or not 0 < density <= 1:
        raise FieldPlantsError("invalid vegetation brush radius, center or density")
    groups, jitters = _groups(fmb)
    if not 0 <= group_index < len(groups):
        raise FieldPlantsError("unknown vegetation group")
    _validate_stamp_layout(fmb, groups, jitters)
    eligible = _eligible(fmb, groups, installed)
    if species != -1 and (group_index, species) not in eligible:
        raise FieldPlantsError("species is not installed in this vegetation group")
    result = bytearray(fmb)
    output = []
    ordinal = changed = 0
    pending = {}
    for g, group in enumerate(groups):
        _, cols, rows, _, _, _, k, j, _ = group
        for i in range(cols * rows):
            old = fmb[k + i]
            old_height = None
            if old != 255:
                if ordinal >= len(heights):
                    raise FieldPlantsError("plant height count does not match FMB")
                old_height = heights[ordinal]
                if not math.isfinite(old_height):
                    raise FieldPlantsError("invalid existing plant height")
                ordinal += 1
            new = old
            if g == group_index and (old != 255 or species != -1):
                h = ((i * 0x85EBCA77) ^ ((g + 1) * 0x9E3779B1)) & 0xFFFFFFFF
                h ^= h >> 16
                jit = fmb[j + i] if old != 255 else (h >> 16) & 255
                x, z = _position(group, i, jitters[jit])
                if (x-center[0])**2 + (z-center[1])**2 <= radius**2 and (h & 0xFFFF)/65536 < density:
                    new = 255 if species == -1 else species
                    if new != old:
                        changed += 1
                        result[k + i] = new
                        if new != 255:
                            result[j + i] = jit
                            if old == 255:
                                pending[len(output)] = (x, z)
            if new != 255:
                output.append(old_height)
    if ordinal != len(heights):
        raise FieldPlantsError("plant height count does not match FMB")
    sampled = height_at(pending) if pending else {}
    for i in pending:
        value = sampled.get(i)
        if value is None or not math.isfinite(value):
            raise FieldPlantsError("new vegetation cell has no unambiguous terrain height")
        output[i] = value
    return bytes(result), output, {"changed": changed, "plants": len(output),
                                   "installed_species": sorted(eligible)}


def find_height_array(mac: bytes, count: int) -> int:
    """Offset of the float32 heights: the one `{count, 8}` block of this size in the MAC."""
    pattern = struct.pack("<II", count, 8)
    at = mac.find(pattern)
    if at < 0 or mac.find(pattern, at + 1) >= 0 or at + 8 + 4 * count > len(mac):
        raise FieldPlantsError("the MAC has no single plant height table for this terrain")
    return at + 8


def sample_leaf_heights(leaves, points: dict[int, tuple[float, float]]) -> dict[int, list[float]]:
    """Every ground height of a Field over each X/Z (Field-local)."""
    out: dict[int, list[float]] = defaultdict(list)
    if not points:
        return out
    ids = np.array(list(points))
    xz = np.array([points[i] for i in ids.tolist()], np.float64)
    for b, load in leaves:
        here = np.nonzero((np.abs(xz[:, 0] - b[0]) <= b[3] + 1.0) & (np.abs(xz[:, 1] - b[2]) <= b[5] + 1.0))[0]
        if not len(here):
            continue
        vertices, indices = load()
        tri = np.array([v[:3] for v in vertices], np.float64)[np.array(indices).reshape(-1, 3)]
        p, q, s = tri[:, 0], tri[:, 1], tri[:, 2]
        det = (q[:, 2] - s[:, 2]) * (p[:, 0] - s[:, 0]) + (s[:, 0] - q[:, 0]) * (p[:, 2] - s[:, 2])
        keep = np.abs(det) >= 1e-9
        p, q, s, det = p[keep], q[keep], s[keep], det[keep]
        for k in here:
            x, z = xz[k]
            u = ((q[:, 2] - s[:, 2]) * (x - s[:, 0]) + (s[:, 0] - q[:, 0]) * (z - s[:, 2])) / det
            v = ((s[:, 2] - p[:, 2]) * (x - s[:, 0]) + (p[:, 0] - s[:, 0]) * (z - s[:, 2])) / det
            m = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
            out[int(ids[k])] += (u[m] * p[m, 1] + v[m] * q[m, 1] + (1 - u - v)[m] * s[m, 1]).tolist()
    return out


def _floor_heights(tool, fmb: bytes, points: dict[int, tuple[float, float]]) -> dict[int, list[float]]:
    if not points:
        return {}
    leaves = ((r.bbox, lambda r=r: fmb_writer._geometry(tool.cmpl_decompress(r.stream))[1:])
              for r in tool.parse_fmb(fmb).records if r.kind == "W")
    return sample_leaf_heights(leaves, points)


def _ground_moves(tool, source_fmb: bytes, edited_fmb: bytes, plants, heights, placement_y: float) -> dict[int, tuple[float, float]]:
    """plant -> (distance to the source ground nearest to it, that ground's change). Plants are Field X/Z, heights world Y."""
    cells = defaultdict(list)
    for i, (x, z) in enumerate(plants):
        cells[(math.floor(x / CELL), math.floor(z / CELL))].append(i)
    before = [r for r in tool.parse_fmb(source_fmb).records if r.kind == "W"]
    after = [r for r in tool.parse_fmb(edited_fmb).records if r.kind == "W"]
    if len(before) != len(after):
        raise FieldPlantsError("Field leaf count changed")
    # Ground layers may overlap (the park of IG_2000MCITY): a plant stands on the nearest one.
    best: dict[int, tuple[float, float]] = {}  # plant -> (gap, change)
    leaves = []
    lo_x = lo_z = math.inf
    hi_x = hi_z = -math.inf
    for a, b in zip(before, after):
        if a.stream == b.stream:
            continue
        _o, old, indices = fmb_writer._geometry(tool.cmpl_decompress(a.stream))
        _o, new, _i = fmb_writer._geometry(tool.cmpl_decompress(b.stream))
        leaves.append((old, new, indices))
        for k in range(0, len(indices), 3):
            tri = indices[k:k + 3]
            if any(old[i][1] != new[i][1] for i in tri):
                for i in tri:
                    lo_x, hi_x = min(lo_x, old[i][0]), max(hi_x, old[i][0])
                    lo_z, hi_z = min(lo_z, old[i][2]), max(hi_z, old[i][2])
    for a, b in zip(before, after):
        if a.stream == b.stream and a.bbox[0] - a.bbox[3] <= hi_x and a.bbox[0] + a.bbox[3] >= lo_x and (
                a.bbox[2] - a.bbox[5] <= hi_z and a.bbox[2] + a.bbox[5] >= lo_z):
            _o, old, indices = fmb_writer._geometry(tool.cmpl_decompress(a.stream))
            leaves.append((old, old, indices))
    for old, new, indices in leaves:
        for k in range(0, len(indices), 3):
            tri = indices[k:k + 3]
            xs = [old[i][0] for i in tri]
            zs = [old[i][2] for i in tri]
            if max(xs) < lo_x or min(xs) > hi_x or max(zs) < lo_z or min(zs) > hi_z:
                continue
            (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (old[i] for i in tri)
            det = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz)
            if abs(det) < 1e-9:
                continue
            for gx in range(math.floor(min(ax, bx, cx) / CELL), math.floor(max(ax, bx, cx) / CELL) + 1):
                for gz in range(math.floor(min(az, bz, cz) / CELL), math.floor(max(az, bz, cz) / CELL) + 1):
                    for p in cells.get((gx, gz), ()):
                        x, z = plants[p]
                        u = ((bz - cz) * (x - cx) + (cx - bx) * (z - cz)) / det
                        v = ((cz - az) * (x - cx) + (ax - cx) * (z - cz)) / det
                        w = 1.0 - u - v
                        if min(u, v, w) < -1e-6:
                            continue
                        ground = u * ay + v * by + w * cy + placement_y
                        gap = abs(ground - heights[p])
                        if p not in best or gap < best[p][0]:
                            best[p] = (gap, sum(f * (new[i][1] - old[i][1]) for f, i in zip((u, v, w), tri)))
    return {p: m for p, m in best.items() if m[1] != 0.0}


def move_plants(mac: bytes, source_fmb: bytes, edited_fmb: bytes, tool, placement=(0.0, 0.0, 0.0), others=(),
                stored_mac: bytes | None = None) -> tuple[bytes, dict]:
    """`placement`: position of the edited Field in the MAPB; `others`: (fmb bytes, position) of the map's other Fields.
    `stored_mac`: the MAC before any terrain of this copy was edited (several terrains in one copy).

    A plant follows the terrain it stands on, which need not be its own Field: all 3,393 plants of SK_IG_BASE502_ROCK01
    stand on IG_BASE502. Plants that stand on no terrain (on rock models, or the 0 m plants of IG_2000MPARK1) keep
    their distance to the ground of their own Field.
    """
    stored = mac if stored_mac is None else stored_mac
    out = bytearray(mac)
    report = {"plants": 0, "moved": 0}

    def shift(base: int, p: int, change: float) -> None:
        struct.pack_into("<f", out, base + 4 * p, struct.unpack_from("<f", out, base + 4 * p)[0] + change)

    def table(fmb: bytes):
        plants = read_plant_positions(fmb)
        base = find_height_array(stored, len(plants))
        if find_height_array(mac, len(plants)) != base:
            raise FieldPlantsError("the plant height table has moved")
        return plants, base, struct.unpack_from(f"<{len(plants)}f", stored, base)

    def gap_to(floors, p: int, y: float, place_y: float) -> float:
        return min((abs(h + place_y - y) for h in floors.get(p, ())), default=math.inf)

    def on_other(fmb: bytes, at, points) -> dict[int, list[float]]:
        return _floor_heights(tool, fmb, {p: (x + placement[0] - at[0], z + placement[2] - at[2]) for p, (x, z) in points.items()})

    if read_plant_positions(source_fmb):
        plants, base, heights = table(source_fmb)
        # A wrong table would stand nowhere.
        sample = {p: plants[p] for p in range(0, len(plants), max(1, len(plants) // SAMPLE))}
        floors = [(_floor_heights(tool, source_fmb, sample), placement[1])] + [(on_other(f, at, sample), at[1]) for f, at in others]
        standing = sum(min(gap_to(h, p, heights[p], y) for h, y in floors) <= GROUND_TOLERANCE for p in sample)
        if standing < MIN_STANDING * len(sample):
            raise FieldPlantsError(f"plant heights do not match the terrain ({standing} of {len(sample)} stand on it); refusing to move them")
        moves = _ground_moves(tool, source_fmb, edited_fmb, plants, heights, placement[1])
        loose = {p: plants[p] for p, (gap, _c) in moves.items() if gap > GROUND_TOLERANCE}
        for fmb, at in others:
            floor = on_other(fmb, at, loose)
            for p in list(loose):
                if gap_to(floor, p, heights[p], at[1]) <= GROUND_TOLERANCE:
                    del moves[p], loose[p]  # stands on another terrain
        for p, (_gap, change) in moves.items():
            shift(base, p, change)
        report.update(plants=len(plants), moved=len(moves), plants_on_no_terrain=len(loose))
    for fmb, at in others:
        if not read_plant_positions(fmb):
            continue
        plants, base, heights = table(fmb)
        here = [(x + at[0] - placement[0], z + at[2] - placement[2]) for x, z in plants]
        moves = {p: m for p, m in _ground_moves(tool, source_fmb, edited_fmb, here, heights, placement[1]).items() if m[0] <= GROUND_TOLERANCE}
        own = _floor_heights(tool, fmb, {p: plants[p] for p in moves})
        for p, (gap, change) in moves.items():
            if gap_to(own, p, heights[p], at[1]) > gap:  # else its own terrain is at least as near
                shift(base, p, change)
                report["other_field_plants_moved"] = report.get("other_field_plants_moved", 0) + 1
    return bytes(out), report
