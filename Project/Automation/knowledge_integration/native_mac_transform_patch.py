#!/usr/bin/env python3
"""EDF6 MAPB native placement transform edit, byte-preserving and fail closed.

Owned MAC files only. Transforms (position XYZ + rotation XYZ degrees) only.
No changes to MAPO, geometry, classes, assets, FMB, NAV or other MARC blocks.
This tool is independent of the Blender addon and doesn't need Godot.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile

SCHEMA = "edf6-native-mapb-transform-edits-v1"
T2_STRIDE = 72
MAX_MAC_SIZE = 1 << 30  # avoid accidentally loading extreme inputs
MAX_PLACEMENTS = 1_000_000


class PatchError(ValueError):
    pass


def _check_range(start: int, length: int, size: int, what: str) -> None:
    if start < 0 or length < 0 or start > size or length > size - start:
        raise PatchError(f"{what} is outside buffer")


def _u32(buf: bytes, pos: int) -> int:
    _check_range(pos, 4, len(buf), "u32")
    return struct.unpack_from("<I", buf, pos)[0]


def _i32(buf: bytes, pos: int) -> int:
    _check_range(pos, 4, len(buf), "i32")
    return struct.unpack_from("<i", buf, pos)[0]


def _z_utf16(buf: bytes, offset: int, limit: int) -> str:
    if offset < 0 or offset >= limit or offset % 2:
        raise PatchError("invalid UTF-16 name offset")
    # A per-name length bound prevents accidental interpreting binary as a name.
    for end in range(offset, min(limit, offset + 4096) - 1, 2):
        if buf[end:end + 2] == b"\x00\x00":
            value = buf[offset:end].decode("utf-16-le", errors="strict")
            if not value:
                raise PatchError("empty UTF-16 name")
            return value
    raise PatchError("unterminated UTF-16 name")


def _auxiliary_rows_ok(data: bytes, start: int, end: int, t2_count: int) -> bool:
    """Variable-length auxiliary rows between T1 and T2: n x u32 T2 index, i32 -4*n,
    u32 n (n == 1 is the 12-byte SANGAKU506 form; NW_HAIKYO601 also has n == 2)."""
    pos, rows = start, 0
    while pos < end:
        n = 0
        while True:
            if pos + 4 > end or n > 64:
                return False
            value = struct.unpack_from("<i", data, pos)[0]
            if n and value == -4 * n and pos + 8 <= end and struct.unpack_from("<I", data, pos + 4)[0] == n:
                pos += 8
                break
            if struct.unpack_from("<I", data, pos)[0] >= t2_count:
                return False
            n += 1
            pos += 4
        rows += 1
        if rows > 4096:
            raise PatchError("MAPB auxiliary row count exceeds bound")
    return pos == end


def _parse_mac_mapb(mac: bytes) -> tuple[int, bytes, list[dict]]:
    if len(mac) < 0x24 or mac[:4] != b"MARC":
        raise PatchError("not a MARC container")
    count = _u32(mac, 0x18)
    if count < 1 or count > 4096:
        raise PatchError("invalid MARC block count")
    table_size = count * 24
    table_start = len(mac) - table_size
    if table_start < 0x24:
        raise PatchError("MARC descriptor table outside container")
    blocks = []
    for index in range(count):
        entry = table_start + 24 * index
        name = _z_utf16(mac, entry + _i32(mac, entry), table_start)
        offset, size = _u32(mac, entry + 4), _u32(mac, entry + 8)
        _check_range(offset, size, table_start, "MARC block")
        blocks.append((name.casefold(), offset, size))
    matches = [(offset, size) for name, offset, size in blocks if name == "map.mapb"]
    if len(matches) != 1:
        raise PatchError(f"expected one map.mapb block; found {len(matches)}")
    mapb_offset, mapb_length = matches[0]
    data = mac[mapb_offset:mapb_offset + mapb_length]
    if len(data) < 0x28 or data[:4] != b"MAPB":
        raise PatchError("selected block is not MAPB")
    t1_offset, t1_count = _u32(data, 0x18), _u32(data, 0x1c)
    t2_offset, t2_count = _u32(data, 0x20), _u32(data, 0x24)
    if t1_count < 1 or t1_count > 100_000 or t2_count > MAX_PLACEMENTS:
        raise PatchError("unreasonable MAPB table count")
    if t1_offset >= t2_offset or t2_offset > len(data):
        raise PatchError("invalid MAPB table offsets")
    t1_span = t2_offset - t1_offset
    # EDF6 T1 records are 60 bytes. Some native maps (e.g. SANGAKU506)
    # contain a separate 12-byte-record section between T1 and T2. This
    # section is opaque: we only recognize its bounded structure and preserve
    # its bytes verbatim; it is NOT another asset row or a transform record.
    t1_end_60 = t1_offset + t1_count * 60
    suffix_size = t2_offset - t1_end_60
    if suffix_size > 0 and suffix_size % 4 == 0 and _auxiliary_rows_ok(data, t1_end_60, t2_offset, t2_count):
        stride = 60
    elif suffix_size > 0 and suffix_size % 12 == 0:
        raise PatchError("unrecognized MAPB auxiliary row")
    else:
        if t1_span % t1_count:
            raise PatchError("MAPB T1 stride is fractional")
        stride = t1_span // t1_count
    if not 16 <= stride <= 512:
        raise PatchError("MAPB T1 stride outside supported range")
    _check_range(t2_offset, t2_count * T2_STRIDE, len(data), "MAPB T2 table")
    names = []
    for i in range(t1_count):
        row = t1_offset + i * stride
        rel = _i32(data, row + 12)
        names.append(_z_utf16(data, row + 12 + rel, len(data)))
    placements = []
    for i in range(t2_count):
        row = t2_offset + i * T2_STRIDE
        parent = row + _i32(data, row)
        delta = parent - t1_offset
        if delta < 0 or delta % stride or delta // stride >= t1_count:
            raise PatchError(f"invalid MAPB placement {i} asset reference")
        original = struct.unpack_from("<6f", data, row + 4)
        if not all(math.isfinite(x) for x in original):
            raise PatchError(f"non-finite MAPB transform at placement {i}")
        placements.append({"index": i, "asset_name": names[delta // stride],
                           "position": list(original[:3]), "rotation_deg": list(original[3:]),
                           "transform_absolute_offset": mapb_offset + row + 4})
    return mapb_offset, data, placements


def read_mac(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size > MAX_MAC_SIZE:
        raise PatchError("MAC file missing or too large")
    return path.read_bytes()


def make_template(mac: bytes, indices: list[int]) -> dict:
    _, _, placements = _parse_mac_mapb(mac)
    seen = set()
    edits = []
    for index in indices:
        if index in seen or index < 0 or index >= len(placements):
            raise PatchError(f"duplicate or out-of-range placement index {index}")
        seen.add(index)
        p = placements[index]
        edits.append({"index": index, "asset_name": p["asset_name"],
                      "original_position": p["position"], "original_rotation_deg": p["rotation_deg"],
                      "position": p["position"].copy(), "rotation_deg": p["rotation_deg"].copy()})
    return {"schema": SCHEMA, "source_mac_sha256": hashlib.sha256(mac).hexdigest(),
            "source_placement_count": len(placements), "edits": edits}


def _vec3(value: object, name: str) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3 or any(type(v) not in (int, float) for v in value):
        raise PatchError(f"{name} must be an array of 3 numbers")
    out = tuple(float(v) for v in value)
    if not all(math.isfinite(v) and abs(v) <= 1e9 for v in out):
        raise PatchError(f"{name} contains non-finite or unreasonable values")
    try:
        packed = struct.pack("<3f", *out)
    except (OverflowError, struct.error) as exc:
        raise PatchError(f"{name} not representable by float32") from exc
    if not all(math.isfinite(v) for v in struct.unpack("<3f", packed)):
        raise PatchError(f"{name} rounds to non-finite float32")
    return out


def apply_patch(mac: bytes, document: dict) -> tuple[bytes, list[dict]]:
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise PatchError("unsupported patch schema")
    current_hash = hashlib.sha256(mac).hexdigest()
    if document.get("source_mac_sha256") != current_hash:
        raise PatchError("source MAC SHA256 differs; refusing to apply stale edits")
    _, _, placements = _parse_mac_mapb(mac)
    if document.get("source_placement_count") != len(placements):
        raise PatchError("source placement count differs")
    edits = document.get("edits")
    if not isinstance(edits, list) or len(edits) > len(placements):
        raise PatchError("invalid edits list")
    output = bytearray(mac)
    seen = set()
    changes = []
    for entry in edits:
        if not isinstance(entry, dict):
            raise PatchError("edit entry is not an object")
        index = entry.get("index")
        if type(index) is not int or index < 0 or index >= len(placements) or index in seen:
            raise PatchError("invalid or duplicate edit index")
        seen.add(index)
        p = placements[index]
        if entry.get("asset_name") != p["asset_name"]:
            raise PatchError(f"asset name differs for placement {index}")
        before_pos = _vec3(entry.get("original_position"), "original_position")
        before_rot = _vec3(entry.get("original_rotation_deg"), "original_rotation_deg")
        if before_pos != tuple(p["position"]) or before_rot != tuple(p["rotation_deg"]):
            raise PatchError(f"original transform mismatch for placement {index}")
        after_pos = _vec3(entry.get("position"), "position")
        after_rot = _vec3(entry.get("rotation_deg"), "rotation_deg")
        if after_pos == before_pos and after_rot == before_rot:
            continue
        offset = p["transform_absolute_offset"]
        # The K8 JSON format cannot preserve a float32's signed-zero bit in
        # all serializers (-0.0 may round-trip as 0.0). Repacking the entire
        # 24-byte transform would silently change otherwise untouched source
        # bits. Write ONLY numerically changed float32 components, retaining
        # original bytes for every unchanged XYZ/Euler field.
        original_components = tuple(p["position"]) + tuple(p["rotation_deg"])
        edited_components = after_pos + after_rot
        for component, (before, after) in enumerate(zip(original_components, edited_components)):
            if before != after:
                struct.pack_into("<f", output, offset + component * 4, after)
        changes.append({"index": index, "asset_name": p["asset_name"],
                        "before_position": p["position"], "after_position": list(after_pos),
                        "before_rotation_deg": p["rotation_deg"], "after_rotation_deg": list(after_rot)})
    modified = bytes(output)
    # Fail closed if the resulting file is not parseable or unrelated placements moved.
    _, _, result = _parse_mac_mapb(modified)
    if len(result) != len(placements):
        raise PatchError("output placement count differs")
    for i, (before, after) in enumerate(zip(placements, result)):
        if before["asset_name"] != after["asset_name"]:
            raise PatchError(f"output asset changed at {i}")
        if i not in seen and (before["position"] != after["position"] or before["rotation_deg"] != after["rotation_deg"]):
            raise PatchError(f"unexpected transform edit at {i}")
    # Every different byte MUST be in the transform payload of an edited placement.
    allowed = set()
    for item in changes:
        offset = placements[item["index"]]["transform_absolute_offset"]
        allowed.update(range(offset, offset + 24))
    if any(i not in allowed for i, (a, b) in enumerate(zip(mac, modified)) if a != b):
        raise PatchError("unexpected write outside selected MAPB transform fields")
    return modified, changes


def _write_new_file(path: Path, data: bytes) -> None:
    if path.exists():
        raise PatchError(f"destination already exists: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".edf6_native_", delete=False) as f:
            tmp_path = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        # EXCL prevents overwriting files created concurrently after the first check.
        with path.open("xb") as dest, tmp_path.open("rb") as source:
            while block := source.read(1024 * 1024):
                dest.write(block)
            dest.flush()
            os.fsync(dest.fileno())
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="List native placement indices and source transforms")
    listing.add_argument("source_mac", type=Path)
    listing.add_argument("--name", default="", help="Optional case-insensitive asset-name filter")
    listing.add_argument("--limit", type=int, default=50)
    exp = sub.add_parser("template", help="Export edits template for selected placement indices")
    exp.add_argument("source_mac", type=Path)
    exp.add_argument("output_json", type=Path)
    exp.add_argument("--indices", type=int, nargs="+", required=True)
    app = sub.add_parser("apply", help="Write a copy of MAC with only selected T2 transforms changed")
    app.add_argument("source_mac", type=Path)
    app.add_argument("patch_json", type=Path)
    app.add_argument("output_mac", type=Path)
    app.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        mac = read_mac(args.source_mac)
        if args.command == "list":
            _, _, placements = _parse_mac_mapb(mac)
            printed = 0
            for p in placements:
                if args.name.casefold() not in p["asset_name"].casefold():
                    continue
                if printed >= args.limit:
                    break
                print(f"{p['index']:6d}  {p['asset_name']:<42s}  "
                      f"XYZ={p['position']}  RXRYRZ={p['rotation_deg']}")
                printed += 1
            print(f"Listed {printed} / {len(placements)} placements; source SHA256 {hashlib.sha256(mac).hexdigest()}")
        elif args.command == "template":
            doc = make_template(mac, args.indices)
            _write_new_file(args.output_json, (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            print(f"Template: {len(doc['edits'])} placements / source SHA256 {doc['source_mac_sha256']}")
        elif args.command == "apply":
            doc = json.loads(args.patch_json.read_text(encoding="utf-8"))
            new_mac, changes = apply_patch(mac, doc)
            if not args.dry_run:
                if args.source_mac.resolve() == args.output_mac.resolve():
                    raise PatchError("source and destination must differ")
                _write_new_file(args.output_mac, new_mac)
            print(json.dumps({"status": "PASS", "changed_placements": len(changes),
                              "source_sha256": hashlib.sha256(mac).hexdigest(),
                              "output_sha256": hashlib.sha256(new_mac).hexdigest(),
                              "dry_run": args.dry_run, "changes": changes}, indent=2))
        return 0
    except (PatchError, OSError, json.JSONDecodeError, UnicodeError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
