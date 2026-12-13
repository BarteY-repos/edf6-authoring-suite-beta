"""EDF6 authored static/terrain MAPB T1 collision-profile semantics.

Runtime-qualified 2026-09-16:
- mapper role ``terrain`` -> MAPB T1 class 3 (native terrain profile; runtime group 17)
- mapper role ``authored_static`` -> MAPB T1 class 6 (ordinary static-prop profile; runtime group 20)

The public/editor contract intentionally exposes roles, not reverse-engineering class/group IDs.
Native reuse/FMEP assets keep their own backend-specific T1 semantics and are not rewritten here.
"""
from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import Any, Dict, Iterable, Mapping, MutableSequence, Sequence


TERRAIN_T1_CLASS = 3
AUTHORED_STATIC_T1_CLASS = 6

ROLE_TO_T1_CLASS = {
    "terrain": TERRAIN_T1_CLASS,
    "authored_static": AUTHORED_STATIC_T1_CLASS,
}

_STATIC_BACKENDS = {None, "", "auto", "static_mdb_v1"}


class TerrainCollisionProfileError(ValueError):
    pass


@dataclass(frozen=True)
class T1Row:
    index: int
    offset: int
    stride: int
    identity: str
    class_id: int


@dataclass(frozen=True)
class T1Patch:
    identity: str
    index: int
    mapb_offset: int
    old_class: int
    new_class: int


def _u32(data: bytes | bytearray, off: int) -> int:
    if off < 0 or off + 4 > len(data):
        raise TerrainCollisionProfileError(f"u32 out of range at 0x{off:X}")
    return struct.unpack_from("<I", data, off)[0]


def _i32(data: bytes | bytearray, off: int) -> int:
    if off < 0 or off + 4 > len(data):
        raise TerrainCollisionProfileError(f"i32 out of range at 0x{off:X}")
    return struct.unpack_from("<i", data, off)[0]


def _read_utf16z(data: bytes | bytearray, off: int) -> str:
    if off < 0 or off >= len(data) or off & 1:
        raise TerrainCollisionProfileError(f"bad UTF-16 string offset 0x{off:X}")
    end = off
    while end + 2 <= len(data):
        if data[end : end + 2] == b"\x00\x00":
            try:
                return bytes(data[off:end]).decode("utf-16le")
            except UnicodeDecodeError as exc:
                raise TerrainCollisionProfileError(
                    f"invalid UTF-16 string at 0x{off:X}"
                ) from exc
        end += 2
    raise TerrainCollisionProfileError(f"unterminated UTF-16 string at 0x{off:X}")


def _relative_utf16_field(data: bytes | bytearray, field_off: int) -> str:
    rel = _i32(data, field_off)
    if rel in (0, -1):
        return ""
    return _read_utf16z(data, field_off + rel)


def iter_t1_rows(mapb: bytes | bytearray) -> list[T1Row]:
    """Parse the stable EDF6 MAPB T1/T2 header and return T1 identities/classes.

    MAPB header contract used by the maintained source-owned backend:
      +0x18: t1_offset, t1_count, t2_offset, t2_count (4 x u32)
      T1 +0x00: object type/class ID
      T1 +0x0C: relative UTF-16 .mdx identity
    """
    if len(mapb) < 0x28 or bytes(mapb[:4]) != b"MAPB":
        raise TerrainCollisionProfileError("not an EDF6 MAPB")
    t1_off, t1_count, t2_off, _t2_count = struct.unpack_from("<4I", mapb, 0x18)
    if t1_count == 0:
        return []
    if t1_off >= t2_off or t2_off > len(mapb):
        raise TerrainCollisionProfileError("invalid MAPB T1/T2 bounds")
    span = t2_off - t1_off
    if span % t1_count:
        raise TerrainCollisionProfileError("MAPB T1 span is not divisible by T1 count")
    stride = span // t1_count
    if stride < 0x10:
        raise TerrainCollisionProfileError(f"implausible MAPB T1 stride {stride}")

    rows: list[T1Row] = []
    seen: set[str] = set()
    for index in range(t1_count):
        off = t1_off + index * stride
        if off + stride > t2_off:
            raise TerrainCollisionProfileError("MAPB T1 row exceeds T1 table")
        identity = _relative_utf16_field(mapb, off + 0x0C)
        if not identity:
            raise TerrainCollisionProfileError(f"T1[{index}] has empty model identity")
        key = identity.casefold()
        if key in seen:
            raise TerrainCollisionProfileError(f"duplicate T1 identity: {identity}")
        seen.add(key)
        rows.append(
            T1Row(
                index=index,
                offset=off,
                stride=stride,
                identity=identity,
                class_id=_u32(mapb, off),
            )
        )
    return rows


def _asset_backend(asset: Mapping[str, Any]) -> Any:
    return asset.get("backend", "auto")


def expected_t1_class_for_asset(asset: Mapping[str, Any]) -> int | None:
    """Return the T1 class owned by the generic authored-static route.

    Backend-specific assets such as native_reuse_v1/fmep_v0 are deliberately ignored;
    their exact T1 profiles are owned by those backends.
    """
    if _asset_backend(asset) not in _STATIC_BACKENDS:
        return None
    kind = str(asset.get("kind", "")).strip().casefold()
    return ROLE_TO_T1_CLASS.get(kind)


def project_t1_profile(project: Mapping[str, Any]) -> dict[str, int]:
    assets = project.get("assets")
    if not isinstance(assets, Sequence):
        raise TerrainCollisionProfileError("project.assets must be an array")

    result: dict[str, int] = {}
    for asset in assets:
        if not isinstance(asset, Mapping):
            raise TerrainCollisionProfileError("project asset must be an object")
        expected = expected_t1_class_for_asset(asset)
        if expected is None:
            continue
        stem = str(asset.get("edf_stem", "")).strip()
        if not stem:
            raise TerrainCollisionProfileError(
                f"{asset.get('id', '<unnamed>')}: authored asset lacks edf_stem"
            )
        identity = (stem + ".mdx").casefold()
        if identity in result:
            raise TerrainCollisionProfileError(f"duplicate authored EDF stem: {stem}")
        result[identity] = expected
    return result


def apply_project_t1_profile(
    mapb: bytes,
    project: Mapping[str, Any],
    *,
    require_all_authored_assets: bool = True,
) -> tuple[bytes, list[T1Patch]]:
    """Apply mapper-semantic authored terrain/static classes to a MAPB.

    Only T1 +0x00 DWORDs are changed. No other MAPB byte is touched.
    """
    expected = project_t1_profile(project)
    rows = iter_t1_rows(mapb)
    by_identity = {row.identity.casefold(): row for row in rows}

    if require_all_authored_assets:
        missing = sorted(set(expected) - set(by_identity))
        if missing:
            raise TerrainCollisionProfileError(
                "authored project assets missing from MAPB T1: " + ", ".join(missing)
            )

    out = bytearray(mapb)
    patches: list[T1Patch] = []
    for identity, new_class in expected.items():
        row = by_identity.get(identity)
        if row is None:
            continue
        if row.class_id == new_class:
            continue
        struct.pack_into("<I", out, row.offset, new_class)
        patches.append(
            T1Patch(
                identity=row.identity,
                index=row.index,
                mapb_offset=row.offset,
                old_class=row.class_id,
                new_class=new_class,
            )
        )
    return bytes(out), patches


def _marc_descriptors(mac: bytes | bytearray) -> list[tuple[str, int, int]]:
    if len(mac) < 0x24 or bytes(mac[:4]) != b"MARC":
        raise TerrainCollisionProfileError("not an EDF6 MARC/MAC")
    count = _u32(mac, 0x18)
    if not 0 < count < 64:
        raise TerrainCollisionProfileError(f"invalid MARC block count {count}")
    desc_off = len(mac) - count * 24
    result: list[tuple[str, int, int]] = []
    seen: set[str] = set()
    for i in range(count):
        off = desc_off + i * 24
        rel, data_off, size = struct.unpack_from("<iII", mac, off)
        name = _read_utf16z(mac, off + rel)
        if data_off + size > len(mac):
            raise TerrainCollisionProfileError(f"MARC block {name} out of bounds")
        key = name.casefold()
        if key in seen:
            raise TerrainCollisionProfileError(f"duplicate MARC block {name}")
        seen.add(key)
        result.append((name, data_off, size))
    return result


def apply_project_t1_profile_to_mac(
    mac: bytes,
    project: Mapping[str, Any],
    *,
    require_all_authored_assets: bool = True,
) -> tuple[bytes, list[T1Patch]]:
    """Patch only the embedded map.mapb T1 class DWORDs in a MAC/MARC container."""
    matches = [d for d in _marc_descriptors(mac) if d[0].casefold() == "map.mapb"]
    if len(matches) != 1:
        raise TerrainCollisionProfileError(
            f"expected exactly one map.mapb block, found {len(matches)}"
        )
    _name, data_off, size = matches[0]
    mapb = bytes(mac[data_off : data_off + size])
    patched_mapb, patches = apply_project_t1_profile(
        mapb, project, require_all_authored_assets=require_all_authored_assets
    )
    if len(patched_mapb) != size:
        raise TerrainCollisionProfileError("T1 profile patch unexpectedly resized MAPB")
    out = bytearray(mac)
    out[data_off : data_off + size] = patched_mapb
    return bytes(out), patches


def validate_project_t1_profile(mapb: bytes, project: Mapping[str, Any]) -> list[str]:
    """Return human-readable semantic errors; empty list means PASS."""
    expected = project_t1_profile(project)
    rows = {r.identity.casefold(): r for r in iter_t1_rows(mapb)}
    issues: list[str] = []
    for identity, wanted in sorted(expected.items()):
        row = rows.get(identity)
        if row is None:
            issues.append(f"missing T1 row for {identity}")
        elif row.class_id != wanted:
            role = "terrain" if wanted == TERRAIN_T1_CLASS else "authored_static"
            issues.append(
                f"{row.identity}: project role {role} requires T1 class {wanted}, "
                f"found {row.class_id}"
            )
    return issues
