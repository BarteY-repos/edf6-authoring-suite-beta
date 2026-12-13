#!/usr/bin/env python3
"""Read-only EDF6 .MAC/MAPB/MAPO *structure* diagnostic for MOSB previews.

Independent reference implementation of publicly describable binary layout.
It never imports the Blender add-on, edits maps or claims round-trip export.
All inputs are caller-provided; native game assets are never bundled.

Usage: python audit_mosb_mapo.py path/to/IG_DESERT508.MAC -o mosb_audit.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct


class FormatError(ValueError):
    pass


def _need(data: bytes, offset: int, size: int, label: str) -> None:
    if offset < 0 or size < 0 or offset > len(data) or size > len(data) - offset:
        raise FormatError(f"{label}: outside input ({offset}, +{size}, length={len(data)})")


def _read(data: bytes, offset: int, fmt: str, label: str):
    _need(data, offset, struct.calcsize(fmt), label)
    result = struct.unpack_from(fmt, data, offset)
    return result[0] if len(result) == 1 else result


def _text(data: bytes, offset: int, label: str) -> str:
    _need(data, offset, 2, label)
    # Bounded UTF-16LE; the original engine may accept arbitrary-length pools.
    words = []
    for pos in range(offset, min(len(data)-1, offset + 4096), 2):
        c = _read(data, pos, "<H", label)
        if c == 0:
            return bytes().join(struct.pack("<H", w) for w in words).decode("utf-16le", "replace")
        words.append(c)
    raise FormatError(f"{label}: missing UTF-16 terminator")


def _relative_text(data: bytes, base: int, field: int, label: str) -> str:
    rel = _read(data, base + field, "<i", label)
    return _text(data, base + field + rel, label) if rel else ""


def parse_mac(mac: bytes) -> dict[str, bytes]:
    _need(mac, 0, 0x24, "MARC header")
    if mac[:4] != b"MARC":
        raise FormatError("Expected uncompressed MARC container; provide extracted .MAC")
    count = _read(mac, 0x18, "<I", "MARC block count")
    if not 1 <= count <= 4096:
        raise FormatError("Unreasonable MARC block count")
    desc_start = len(mac) - 24 * count
    _need(mac, desc_start, 24 * count, "MARC descriptors")
    blocks = {}
    for index in range(count):
        base = desc_start + index * 24
        name = _relative_text(mac, base, 0, f"MARC name #{index}").lower()
        off, size = _read(mac, base + 4, "<II", f"MARC payload #{index}")
        _need(mac, off, size, name)
        if name in blocks:
            raise FormatError(f"Duplicate MARC block: {name}")
        blocks[name] = mac[off:off + size]
    for required in ("map.mapb", "map.mapo"):
        if required not in blocks:
            raise FormatError(f"Missing {required} block")
    return blocks


def parse_mapb(data: bytes):
    _need(data, 0, 0x28, "MAPB header")
    if data[:4] != b"MAPB":
        raise FormatError("Invalid MAPB magic")
    asset_off, asset_count, row_off, row_count = _read(data, 0x18, "<IIII", "MAPB tables")
    if not 0 < asset_count <= 100000 or row_count > 1000000 or not (asset_off < row_off <= len(data)):
        raise FormatError("Invalid MAPB table dimensions")
    if (row_off - asset_off) % asset_count:
        raise FormatError("MAPB asset records are not aligned")
    asset_stride = (row_off - asset_off) // asset_count
    if asset_stride != 60:
        raise FormatError(f"Unsupported MAPB asset stride {asset_stride}")
    _need(data, row_off, row_count * 72, "EDF6 MAPB placement table")
    assets = []
    for index in range(asset_count):
        base = asset_off + index * asset_stride
        assets.append(_relative_text(data, base, 12, f"MAPB asset {index}"))
    placements = []
    for index in range(row_count):
        base = row_off + index * 72
        rel = _read(data, base, "<i", "MAPB placement asset ref")
        delta = base + rel - asset_off
        if delta < 0 or delta % asset_stride or delta // asset_stride >= asset_count:
            raise FormatError(f"Placement {index} references invalid asset")
        name = assets[delta // asset_stride]
        position = _read(data, base + 4, "<fff", "MAPB position")
        rotation = _read(data, base + 16, "<fff", "MAPB rotation")
        if not all(math.isfinite(v) for v in (*position, *rotation)):
            raise FormatError(f"MAPB placement {index} has a non-finite transform")
        placements.append({"index": index, "asset": name,
                           "position": position, "rotation_degrees": rotation})
    return placements


def _record_text(data: bytes, record: int, field: int, label: str) -> str:
    rel = _read(data, record + field, "<i", label)
    return _text(data, record + rel, label) if rel else ""


def parse_mapo_parts(data: bytes, placement_count: int, placement_names: list[str] | None = None):
    _need(data, 0, 0x30, "MAPO header")
    if data[:4] != b"MAPO":
        raise FormatError("Invalid MAPO magic")
    group_off, group_count = _read(data, 0x08, "<II", "MAPO groups")
    part_off, part_count = _read(data, 0x20, "<II", "MAPO parts")
    link_off, link_count = _read(data, 0x28, "<II", "MAPO links")
    if group_count != placement_count:
        raise FormatError(f"MAPO groups {group_count} != MAPB placements {placement_count}")
    if placement_names is not None and len(placement_names) != placement_count:
        raise FormatError("Placement names do not match MAPO group count")
    if max(group_count, part_count, link_count) > 1_000_000:
        raise FormatError("Unreasonable MAPO table count")
    _need(data, group_off, 28 * group_count, "MAPO group records")
    _need(data, link_off, 4 * link_count, "MAPO link records")
    if bool(part_count) != bool(link_count):
        raise FormatError("MAPO part/link counts must both be zero or both nonzero")
    if part_count:
        if link_off <= part_off or (link_off - part_off) % part_count:
            raise FormatError("MAPO part stride cannot be determined")
        stride = (link_off - part_off) // part_count
        if stride not in (56, 60):
            raise FormatError(f"Unsupported MAPO part stride {stride}")
        _need(data, part_off, part_count * stride, "MAPO part table")
    else:
        stride = 60
    result = []
    for index in range(group_count):
        # MAPO groups of ordinary props and trees do not have to represent
        # MOSB part lists. The group union is interpreted only for MOSB.
        if placement_names is not None and not placement_names[index].lower().endswith(".mosb"):
            result.append([])
            continue
        group = group_off + index * 28
        rel, count = _read(data, group + 4, "<ii", "MAPO group link")
        if rel == 0 and count == 0:
            result.append([])
            continue
        if rel == 0 or count <= 0 or count > link_count:
            raise FormatError(f"MAPO MOSB group {index} has an invalid part link count")
        first = group + rel
        if first < link_off or first + 4 * count > link_off + 4 * link_count or (first - link_off) % 4:
            raise FormatError(f"MAPO group {index} link list is invalid")
        parts = []
        for link_index in range(count):
            link = first + link_index * 4
            part_record = link + _read(data, link, "<i", "MAPO part link")
            if part_record < part_off or part_record >= part_off + stride * part_count or (part_record - part_off) % stride:
                raise FormatError(f"MAPO group {index} points outside part records")
            pos_ptr = _read(data, part_record + 12, "<i", "MAPO part translation ref")
            quat_ptr = _read(data, part_record + 8, "<i", "MAPO part quaternion ref")
            offset = _read(data, part_record + pos_ptr, "<fff", "MAPO translation") if pos_ptr else (0., 0., 0.)
            rotation = _read(data, part_record + quat_ptr, "<ffff", "MAPO quaternion") if quat_ptr else None
            if not all(math.isfinite(v) for v in offset):
                raise FormatError(f"MAPO group {index} has a non-finite part translation")
            if rotation is not None and (
                not all(math.isfinite(v) for v in rotation) or
                sum(v * v for v in rotation) < 0.000001
            ):
                raise FormatError(f"MAPO group {index} has a non-finite or degenerate quaternion")
            parts.append({
                "model": _record_text(data, part_record, 0x20, "MAPO model"),
                "destroyed": _record_text(data, part_record, 0x14, "MAPO destroyed model"),
                "lod1": _record_text(data, part_record, 0x28, "MAPO LOD model"),
                "lod2": _record_text(data, part_record, 0x30, "MAPO LOD2 model") if stride == 60 else "",
                "translation": offset,
                "quaternion_xyzw": rotation,
                "part_index": (part_record - part_off) // stride,
            })
        result.append(parts)
    return result


def audit(mac: bytes):
    blocks = parse_mac(mac)
    placements = parse_mapb(blocks["map.mapb"])
    groups = parse_mapo_parts(blocks["map.mapo"], len(placements), [p["asset"] for p in placements])
    mosb = []
    other = 0
    for placement, parts in zip(placements, groups):
        if placement["asset"].lower().endswith(".mosb"):
            mosb.append({**placement, "part_count": len(parts), "parts": parts})
        else:
            other += 1
    return {
        "schema": "EDF6_MAPO_MOSB_DIAGNOSTIC_V1",
        "source_sha256": hashlib.sha256(mac).hexdigest(),
        "placements_total": len(placements),
        "mosb_placements": len(mosb),
        "mosb_with_parts": sum(bool(m["parts"]) for m in mosb),
        "mosb_unresolved_empty": sum(not m["parts"] for m in mosb),
        "other_placements": other,
        "mosb": mosb,
        "qualification": "STRUCTURAL_ONLY__NOT_GODOT_PREVIEW_OR_GAME_RUNTIME",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mac", type=Path, help="Uncompressed MARC/MAC input, read-only")
    parser.add_argument("-o", "--output", type=Path, help="Optional JSON report")
    args = parser.parse_args()
    try:
        result = audit(args.mac.read_bytes())
    except (FormatError, OSError, struct.error) as exc:
        parser.exit(2, f"ERROR: {exc}\n")
    txt = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(txt + "\n", encoding="utf-8")
    else:
        print(txt)


if __name__ == "__main__":
    main()
