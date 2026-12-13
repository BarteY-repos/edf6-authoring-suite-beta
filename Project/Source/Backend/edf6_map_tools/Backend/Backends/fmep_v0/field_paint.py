#!/usr/bin/env python3
"""Semantic Field Terrain projected-material and paint-grid primitives.

This module intentionally stops below shader-profile selection.  It owns the
stable binary contracts already recovered from native FMEP/FMB data:

- MaterialData source records: 0x50 bytes
- Orientation source records: 0x20 bytes
- MaterialIDList: 16 bytes, first 12 bytes are material IDs, 0xFF sentinel
- Mass: 80 bytes, four 16-byte MassPoint rows; first 12 bytes are uint8 weights
- normal authored weight quantization: normalize, then floor(weight * 255)

The higher-level FMB writer remains responsible for selecting a shader config
profile whose capacity/mode mask is qualified for the packed paint payload.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct
from typing import Iterable, Mapping, Sequence

UINT32_MAX = 0xFFFFFFFF
MATERIAL_SENTINEL = 0xFF
MAX_MATERIAL_ID = 0xFE
MAX_MATERIAL_SLOTS = 12
MATERIAL_RECORD_BYTES = 0x50
ORIENTATION_RECORD_BYTES = 0x20
MASS_RECORD_BYTES = 0x50
MASS_POINT_BYTES = 0x10
MATERIAL_ID_LIST_BYTES = 0x10

# Native-derived point order.  CAVE503 + HEIGEN507 continuity census across
# >1.35M adjacent cell pairs proves the shared-edge mapping:
#   X neighbor: 1->0 and 3->2; Z neighbor: 2->0 and 3->1.
# Therefore the four MassPoint rows are x0z0, x1z0, x0z1, x1z1.
# See Research/FMEP_MASS_CORNER_ORDER_NATIVE_CONTINUITY_AUDIT_2026-09-13.*
CORNER_ORDER = ("x0z0", "x1z0", "x0z1", "x1z1")


def _finite(x: float, what: str) -> float:
    x = float(x)
    if not math.isfinite(x):
        raise ValueError(f"{what} must be finite")
    return x


def _triple(v: Sequence[float], what: str) -> tuple[float, float, float]:
    if len(v) != 3:
        raise ValueError(f"{what} requires 3 values")
    return tuple(_finite(x, what) for x in v)  # type: ignore[return-value]


def _pair(v: Sequence[float], what: str) -> tuple[float, float]:
    if len(v) != 2:
        raise ValueError(f"{what} requires 2 values")
    return tuple(_finite(x, what) for x in v)  # type: ignore[return-value]


@dataclass(frozen=True)
class ProjectedOrientation:
    euler_deg: tuple[float, float, float]
    scale_xyz: tuple[float, float, float]
    offset_uv: tuple[float, float] = (0.0, 0.0)

    def validated(self) -> "ProjectedOrientation":
        e = _triple(self.euler_deg, "orientation.euler_deg")
        s = _triple(self.scale_xyz, "orientation.scale_xyz")
        if any(x <= 0.0 for x in s):
            raise ValueError("orientation scale must be > 0 on all axes")
        o = _pair(self.offset_uv, "orientation.offset_uv")
        return ProjectedOrientation(e, s, o)

    def pack_source(self) -> bytes:
        q = self.validated()
        return struct.pack("<3f3f2f", *q.euler_deg, *q.scale_xyz, *q.offset_uv)


@dataclass(frozen=True)
class ProjectedMaterial:
    """One semantic FieldRender material record.

    paint_mode is mapper-facing runtime semantics:
      0 = one planar projection
      1 = two-projection blend
      2 = triplanar / three-projection blend

    Each active projection has (color_orientation, detail_orientation), plus
    color/detail/normal array-slice indices.  Inactive projection slots are
    serialized as 0xFFFFFFFF exactly like native/source records.
    """

    paint_mode: int
    orientation_pairs: tuple[tuple[int, int], ...]
    color_slices: tuple[int, ...]
    detail_slices: tuple[int, ...]
    normal_slices: tuple[int, ...]
    correction: float = 6.0
    aux_rgb: tuple[float, float, float] = (1.0, 1.0, 1.0)

    @property
    def projection_count(self) -> int:
        if self.paint_mode not in (0, 1, 2):
            raise ValueError(f"unsupported semantic paint mode {self.paint_mode!r}")
        return self.paint_mode + 1

    def validated(self, orientation_count: int | None = None) -> "ProjectedMaterial":
        pc = self.projection_count
        if not (len(self.orientation_pairs) == len(self.color_slices) == len(self.detail_slices) == len(self.normal_slices) == pc):
            raise ValueError(f"paint mode {self.paint_mode} requires exactly {pc} projection binding(s)")
        pairs = []
        for p in self.orientation_pairs:
            if len(p) != 2:
                raise ValueError("orientation pair must contain color/detail indices")
            a, b = int(p[0]), int(p[1])
            if a < 0 or b < 0:
                raise ValueError("orientation indices must be non-negative")
            if orientation_count is not None and (a >= orientation_count or b >= orientation_count):
                raise ValueError("material orientation index out of range")
            pairs.append((a, b))
        def slices(xs: Sequence[int], what: str) -> tuple[int, ...]:
            out = tuple(int(x) for x in xs)
            if any(x < 0 or x > UINT32_MAX - 1 for x in out):
                raise ValueError(f"{what} slice index out of range")
            return out
        c = slices(self.color_slices, "color")
        d = slices(self.detail_slices, "detail")
        n = slices(self.normal_slices, "normal")
        correction = _finite(self.correction, "material.correction")
        if correction <= 0.0:
            raise ValueError("material correction must be > 0")
        aux = _triple(self.aux_rgb, "material.aux_rgb")
        return ProjectedMaterial(self.paint_mode, tuple(pairs), c, d, n, correction, aux)

    def pack_source(self, orientation_count: int | None = None) -> bytes:
        q = self.validated(orientation_count)
        pc = q.projection_count
        out = bytearray(b"\xff" * MATERIAL_RECORD_BYTES)
        for i in range(pc):
            struct.pack_into("<2I", out, i * 8, *q.orientation_pairs[i])
        struct.pack_into("<I", out, 0x18, q.paint_mode)
        for base, vals in ((0x1C, q.color_slices), (0x28, q.detail_slices), (0x34, q.normal_slices)):
            for i, x in enumerate(vals):
                struct.pack_into("<I", out, base + i * 4, int(x))
        struct.pack_into("<f3f", out, 0x40, q.correction, *q.aux_rgb)
        return bytes(out)


def pack_material_orientation_section(materials: Sequence[ProjectedMaterial], orientations: Sequence[ProjectedOrientation]) -> bytes:
    if not materials:
        raise ValueError("at least one projected material is required")
    if not orientations:
        raise ValueError("at least one projected orientation is required")
    ors = [o.validated() for o in orientations]
    mats = [m.validated(len(ors)) for m in materials]
    material_off = 0x10
    orientation_off = material_off + MATERIAL_RECORD_BYTES * len(mats)
    out = bytearray(struct.pack("<4I", len(mats), material_off, len(ors), orientation_off))
    for m in mats:
        out += m.pack_source(len(ors))
    for o in ors:
        out += o.pack_source()
    expected = orientation_off + ORIENTATION_RECORD_BYTES * len(ors)
    if len(out) != expected:
        raise AssertionError((len(out), expected))
    return bytes(out)


def parse_material_orientation_section(data: bytes) -> dict:
    if len(data) < 0x10:
        raise ValueError("material/orientation section too small")
    mc, mo, oc, oo = struct.unpack_from("<4I", data, 0)
    if mo != 0x10:
        raise ValueError(f"unsupported material offset {mo:#x}")
    if oo != mo + mc * MATERIAL_RECORD_BYTES:
        raise ValueError("material/orientation section is not tightly packed")
    if oo + oc * ORIENTATION_RECORD_BYTES != len(data):
        raise ValueError("material/orientation section does not close")
    materials = []
    for i in range(mc):
        b = mo + i * MATERIAL_RECORD_BYTES
        pairs = tuple(struct.unpack_from("<2I", data, b + j * 8) for j in range(3))
        mode = struct.unpack_from("<I", data, b + 0x18)[0]
        color = struct.unpack_from("<3I", data, b + 0x1C)
        detail = struct.unpack_from("<3I", data, b + 0x28)
        normal = struct.unpack_from("<3I", data, b + 0x34)
        correction, ar, ag, ab = struct.unpack_from("<4f", data, b + 0x40)
        materials.append({
            "paint_mode_raw": mode,
            "orientation_pairs_raw": pairs,
            "color_slices_raw": color,
            "detail_slices_raw": detail,
            "normal_slices_raw": normal,
            "correction": correction,
            "aux_rgb": (ar, ag, ab),
            "raw": data[b:b + MATERIAL_RECORD_BYTES],
        })
    orientations = []
    for i in range(oc):
        b = oo + i * ORIENTATION_RECORD_BYTES
        vals = struct.unpack_from("<8f", data, b)
        orientations.append({"euler_deg": vals[:3], "scale_xyz": vals[3:6], "offset_uv": vals[6:8], "raw": data[b:b + ORIENTATION_RECORD_BYTES]})
    return {"material_count": mc, "orientation_count": oc, "materials": materials, "orientations": orientations}


def quantize_normalized_weights(weights: Mapping[int, float], *, max_slots: int = MAX_MATERIAL_SLOTS, allow_empty: bool = False) -> dict[int, int]:
    """Native-shaped normalized uint8 weight quantization.

    Positive authored weights are normalized to sum 1, then each channel is
    independently floor(value*255).  This deliberately does *not* force the
    packed byte sum back to 255; native two/three/four-way blends commonly sum
    to 254/253/252 because of independent flooring.
    """
    if not (1 <= int(max_slots) <= MAX_MATERIAL_SLOTS):
        raise ValueError("max_slots out of range")
    clean: dict[int, float] = {}
    for k, v in weights.items():
        mid = int(k)
        if mid < 0 or mid > MAX_MATERIAL_ID:
            raise ValueError(f"material id {mid} is outside uint8 non-sentinel range")
        x = _finite(v, f"weight[{mid}]")
        if x < 0.0:
            raise ValueError("paint weights must be >= 0")
        if x > 0.0:
            clean[mid] = clean.get(mid, 0.0) + x
    if not clean:
        if allow_empty:
            return {}
        raise ValueError("paint point has no positive material weight")
    if len(clean) > max_slots:
        raise ValueError(f"paint point uses {len(clean)} materials; max is {max_slots}")
    total = sum(clean.values())
    if not math.isfinite(total) or total <= 0.0:
        raise ValueError("invalid paint-weight total")
    if len(clean) == 1:
        mid = next(iter(clean))
        return {mid: 255}
    out: dict[int, int] = {}
    for mid in sorted(clean):
        q = int(math.floor((clean[mid] / total) * 255.0 + 1e-12))
        if q > 0:
            out[mid] = min(255, q)
    if not out:
        # Mathematically unreachable for <=12 channels, but fail closed.
        raise ValueError("all normalized paint weights quantized to zero")
    return out


@dataclass(frozen=True)
class PaintGrid:
    divide_x: int
    divide_z: int
    cell_size_x: float
    cell_size_z: float
    origin_x: float
    origin_z: float
    # rows[z][x] -> tuple[(material_id, weight), ...]
    point_rows: tuple[tuple[tuple[tuple[int, float], ...], ...], ...]

    @staticmethod
    def from_weight_rows(*, divide_x: int, divide_z: int, cell_size_x: float, cell_size_z: float,
                         origin_x: float, origin_z: float,
                         rows: Sequence[Sequence[Mapping[int, float] | Sequence[tuple[int, float]]]]) -> "PaintGrid":
        norm_rows = []
        for row in rows:
            qrow = []
            for point in row:
                items = point.items() if isinstance(point, Mapping) else point
                merged: dict[int, float] = {}
                for k, v in items:
                    merged[int(k)] = merged.get(int(k), 0.0) + float(v)
                qrow.append(tuple(sorted(merged.items())))
            norm_rows.append(tuple(qrow))
        return PaintGrid(int(divide_x), int(divide_z), float(cell_size_x), float(cell_size_z), float(origin_x), float(origin_z), tuple(norm_rows))

    def validated(self) -> "PaintGrid":
        dx, dz = int(self.divide_x), int(self.divide_z)
        if dx < 1 or dz < 1:
            raise ValueError("paint grid divide counts must be >= 1")
        sx = _finite(self.cell_size_x, "paint cell_size_x")
        sz = _finite(self.cell_size_z, "paint cell_size_z")
        if sx <= 0.0 or sz <= 0.0:
            raise ValueError("paint cell sizes must be > 0")
        ox = _finite(self.origin_x, "paint origin_x")
        oz = _finite(self.origin_z, "paint origin_z")
        if len(self.point_rows) != dz + 1:
            raise ValueError(f"paint grid requires {dz + 1} point rows")
        for row in self.point_rows:
            if len(row) != dx + 1:
                raise ValueError(f"paint grid requires {dx + 1} points per row")
        # Validate all points now so failures happen before any binary emission.
        for row in self.point_rows:
            for point in row:
                quantize_normalized_weights(dict(point), allow_empty=True)
        return PaintGrid(dx, dz, sx, sz, ox, oz, self.point_rows)


@dataclass(frozen=True)
class PackedPaintGrid:
    mass_bytes: bytes
    material_id_list_bytes: bytes
    mass_count: int
    material_list_count: int
    max_list_arity: int
    max_point_active: int
    weight_sum_histogram: tuple[tuple[int, int], ...]
    material_lists: tuple[tuple[int, ...], ...]
    corner_order: tuple[str, str, str, str] = CORNER_ORDER


def pack_paint_grid(grid: PaintGrid, *, max_slots: int = MAX_MATERIAL_SLOTS) -> PackedPaintGrid:
    q = grid.validated()
    quantized: list[list[dict[int, int]]] = []
    for row in q.point_rows:
        quantized.append([quantize_normalized_weights(dict(point), max_slots=max_slots, allow_empty=True) for point in row])

    lists: list[tuple[int, ...]] = []
    list_index: dict[tuple[int, ...], int] = {}
    masses = bytearray()
    max_arity = 0
    max_active = 0
    sum_hist: dict[int, int] = {}

    def add_list(ids: tuple[int, ...]) -> int:
        idx = list_index.get(ids)
        if idx is None:
            idx = len(lists)
            list_index[ids] = idx
            lists.append(ids)
        return idx

    for z in range(q.divide_z):
        for x in range(q.divide_x):
            corners = (
                quantized[z][x],
                quantized[z][x + 1],
                quantized[z + 1][x],
                quantized[z + 1][x + 1],
            )
            ids = tuple(sorted({mid for c in corners for mid, w in c.items() if w > 0}))
            if not ids:
                raise ValueError(f"paint cell ({x},{z}) has no active material")
            if len(ids) > max_slots:
                raise ValueError(f"paint cell ({x},{z}) uses {len(ids)} material IDs; max is {max_slots}")
            li = add_list(ids)
            max_arity = max(max_arity, len(ids))
            rec = bytearray(MASS_RECORD_BYTES)
            struct.pack_into("<I", rec, 0, li)
            for ci, c in enumerate(corners):
                vals = [int(c.get(mid, 0)) for mid in ids]
                active = sum(v > 0 for v in vals)
                max_active = max(max_active, active)
                s = sum(vals)
                sum_hist[s] = sum_hist.get(s, 0) + 1
                base = 0x10 + ci * MASS_POINT_BYTES
                rec[base:base + len(vals)] = bytes(vals)
            masses += rec

    lid = bytearray()
    for ids in lists:
        row = bytearray([MATERIAL_SENTINEL] * MATERIAL_ID_LIST_BYTES)
        row[:len(ids)] = bytes(ids)
        lid += row

    return PackedPaintGrid(
        bytes(masses), bytes(lid), q.divide_x * q.divide_z, len(lists), max_arity, max_active,
        tuple(sorted(sum_hist.items())), tuple(lists), CORNER_ORDER,
    )


def parse_packed_paint(*, mass_bytes: bytes, material_id_list_bytes: bytes, mass_count: int, material_list_count: int) -> dict:
    if len(mass_bytes) != int(mass_count) * MASS_RECORD_BYTES:
        raise ValueError("mass byte count mismatch")
    if len(material_id_list_bytes) != int(material_list_count) * MATERIAL_ID_LIST_BYTES:
        raise ValueError("material-list byte count mismatch")
    lists = []
    for i in range(material_list_count):
        raw = material_id_list_bytes[i * 16:(i + 1) * 16]
        ids = tuple(x for x in raw[:MAX_MATERIAL_SLOTS] if x != MATERIAL_SENTINEL)
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate material id inside MaterialIDList")
        lists.append(ids)
    masses = []
    for i in range(mass_count):
        raw = mass_bytes[i * 80:(i + 1) * 80]
        li = struct.unpack_from("<I", raw, 0)[0]
        if li >= len(lists):
            raise ValueError("mass references material-list index out of range")
        ids = lists[li]
        corners = []
        for ci in range(4):
            vals = tuple(raw[0x10 + ci * 16:0x10 + ci * 16 + len(ids)])
            corners.append(tuple(zip(ids, vals)))
        masses.append({"material_list_index": li, "material_ids": ids, "corners": tuple(corners)})
    return {"material_lists": tuple(lists), "masses": tuple(masses), "corner_order": CORNER_ORDER}



def crop_paint_grid_to_aabb(grid: PaintGrid, bounds: tuple[tuple[float,float,float], tuple[float,float,float]], *, eps: float = 1e-6) -> PaintGrid:
    """Crop a global regular paint grid to the cells touched by one leaf AABB.

    The cropped grid stays aligned to the same cell lattice, so neighboring
    leaves sample the same authored point weights along shared boundaries.
    """
    q=grid.validated();mn,mx=bounds
    minx,maxx=float(mn[0]),float(mx[0]);minz,maxz=float(mn[2]),float(mx[2])
    gx0,gz0=q.origin_x,q.origin_z
    gx1=gx0+q.divide_x*q.cell_size_x;gz1=gz0+q.divide_z*q.cell_size_z
    if minx < gx0-eps or maxx > gx1+eps or minz < gz0-eps or maxz > gz1+eps:
        raise ValueError(f'leaf AABB {bounds!r} lies outside authored paint grid x=[{gx0},{gx1}] z=[{gz0},{gz1}]')
    def span(lo,hi,origin,size,divide):
        a=(lo-origin)/size;b=(hi-origin)/size
        i0=max(0,min(divide-1,int(math.floor(a+eps))))
        # A max exactly on a lattice boundary belongs to the cell on its left;
        # shader-side clamp also maps the outermost boundary to the final cell.
        i1=int(math.ceil(b-eps))-1
        if i1 < i0:i1=i0
        i1=max(0,min(divide-1,i1))
        return i0,i1
    x0,x1=span(minx,maxx,gx0,q.cell_size_x,q.divide_x)
    z0,z1=span(minz,maxz,gz0,q.cell_size_z,q.divide_z)
    rows=tuple(tuple(q.point_rows[z][x] for x in range(x0,x1+2)) for z in range(z0,z1+2))
    return PaintGrid(x1-x0+1,z1-z0+1,q.cell_size_x,q.cell_size_z,
                     gx0+x0*q.cell_size_x,gz0+z0*q.cell_size_z,rows).validated()

def build_uniform_one_material_grid(*, material_id: int = 0, origin_x: float = 0.0, origin_z: float = 0.0,
                                    cell_size_x: float = 1.0, cell_size_z: float = 1.0) -> PaintGrid:
    p = {int(material_id): 1.0}
    return PaintGrid.from_weight_rows(divide_x=1, divide_z=1, cell_size_x=cell_size_x, cell_size_z=cell_size_z,
                                      origin_x=origin_x, origin_z=origin_z, rows=((p, p), (p, p)))
