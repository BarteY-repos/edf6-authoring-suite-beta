#!/usr/bin/env python3
"""Read-only MAPB/MAPO ownership inventory to scope NAT-13 structural edits.

Existing EDF6 R82 readers own MARC and native profile formats. This tool
counts graph relationships only; it does not infer unknown EDF6 semantics,
authorize Delete, rewrite binaries, or qualify a retail/game round-trip.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys

from native_compiled_map_duplicate import ExportError, _builders
from native_compiled_only_fixture import _file_info


SCHEMA = "EDF6_NAT13_MAPB_MAPO_GRAPH_AUDIT_V1"
# Raised on main for full-game catalog maps (B4); bounds only, no new semantics.
MAX_OBJECTS = 50000
MAX_SLOTS = 200000


def _rel_i32(data: bytes, field: int) -> int:
    return struct.unpack_from("<i", data, field)[0]


def audit(mac_path: Path, backend_root: Path | None = None) -> dict:
    if mac_path.suffix.casefold() != ".mac":
        raise ExportError("the input must be one explicit .MAC resource")
    info = _file_info(mac_path)
    _builder, native, _mb, parse_marc, _build_marc = _builders(backend_root)
    _header, blocks = parse_marc(mac_path.read_bytes())
    names = [b.name.casefold() for b in blocks]
    if names.count("map.mapb") != 1 or names.count("map.mapo") != 1:
        raise ExportError("one MAPB and one MAPO block required")
    mapb = blocks[names.index("map.mapb")].payload
    mapo = blocks[names.index("map.mapo")].payload
    t1o, t1c, t2o, t2c, t1s, t2s = native._mapb_shape(mapb)
    sh = native._mapo_shape(mapo)
    if t2c > MAX_OBJECTS or sh["object_count"] > MAX_OBJECTS or sh["slot_count"] > MAX_SLOTS:
        raise ExportError("MAPB/MAPO exceeds bounded relationship audit")
    if t2c != sh["object_count"]:
        raise ExportError("MAPB T2 and MAPO object cardinalities disagree")
    if sh["object_offset"] + sh["object_count"] * 28 > len(mapo):
        raise ExportError("MAPO object table is truncated")
    if sh["ref_offset"] + sh["ref_count"] * 4 > len(mapo):
        raise ExportError("MAPO slot-reference table is truncated")
    if sh["slot_offset"] + sh["slot_count"] * 60 > len(mapo):
        raise ExportError("MAPO slot table is truncated")

    parent_owners = Counter()
    for i in range(t2c):
        field = t2o + i * t2s
        target = field + _rel_i32(mapb, field)
        if not (t1o <= target < t1o + t1c * t1s and (target - t1o) % t1s == 0):
            raise ExportError(f"T2[{i}] has invalid T1 parent pointer")
        parent_owners[(target - t1o) // t1s] += 1

    slot_owners = Counter()
    per_object_slots = Counter()
    multi_slot_objects = 0
    for i in range(sh["object_count"]):
        row = sh["object_offset"] + i * 28
        rel, count = struct.unpack_from("<iI", mapo, row + 4)
        if count > sh["slot_count"]:
            raise ExportError(f"MAPO object[{i}] has impossible slot count")
        if count > 1:
            multi_slot_objects += 1
        per_object_slots[count] += 1
        if not count:
            continue
        start = row + rel
        if start < sh["ref_offset"] or start + count * 4 > sh["ref_offset"] + sh["ref_count"] * 4:
            raise ExportError(f"MAPO object[{i}] slot ref range is out of table")
        for k in range(count):
            ref = start + k * 4
            slot = ref + _rel_i32(mapo, ref)
            if not (sh["slot_offset"] <= slot < sh["slot_offset"] + sh["slot_count"] * 60 and
                    (slot - sh["slot_offset"]) % 60 == 0):
                raise ExportError(f"MAPO object[{i}] points outside slot table")
            slot_owners[(slot - sh["slot_offset"]) // 60] += 1

    p58 = native.parse_p58_groups(mapo)
    collision_refs = Counter()
    unknown_collision = Counter()
    slot_links = 0
    for i in range(sh["slot_count"]):
        row = sh["slot_offset"] + i * 60
        hit = native._rel_full_string(mapo, row + 0x18)
        if hit is not None:
            key = hit["full"].casefold()
            if key in p58:
                collision_refs[key] += 1
            else:
                unknown_collision[key] += 1
        v = _rel_i32(mapo, row + 0x10)
        if v not in (0, -1):
            target = row + 0x10 + v
            if (sh["slot_offset"] <= target < sh["slot_offset"] + sh["slot_count"] * 60 and
                    (target - sh["slot_offset"]) % 60 == 0):
                slot_links += 1

    nonempty_t50 = 0
    t50_edge_rows = 0
    t50_edges = 0
    for i in range(sh["c50"]):
        rec = native.parse_t50_template(mapo, i)
        if rec["piece_count"]:
            nonempty_t50 += 1
        for row in rec["rows"]:
            if row:
                t50_edge_rows += 1
            t50_edges += len(row)

    # Candidate count means only that four observed blockers are absent; it
    # does NOT authorize deletion (other native owners remain unproven).
    return {
        "schema": SCHEMA, "status": "READ_ONLY_REFERENCE_COUNTS_NOT_DELETE_QUALIFICATION",
        "mac_file": mac_path.name, "mac_bytes": info["bytes"], "mac_sha256": info["sha256"],
        "marc_block_count": len(blocks), "mapb_t1_count": t1c, "mapb_t2_count": t2c,
        "mapb_t1_unused_count": t1c - len(parent_owners),
        "mapb_t1_shared_by_multiple_t2": sum(v > 1 for v in parent_owners.values()),
        "mapo_object_count": sh["object_count"], "mapo_slot_count": sh["slot_count"],
        "mapo_slot_ref_count": sh["ref_count"],
        "mapo_object_slot_count_histogram": dict(sorted(per_object_slots.items())),
        "mapo_objects_with_multiple_slots": multi_slot_objects,
        "mapo_referenced_distinct_slots": len(slot_owners),
        "mapo_unreferenced_slots": sh["slot_count"] - len(slot_owners),
        "mapo_slots_shared_by_multiple_object_refs": sum(v > 1 for v in slot_owners.values()),
        "mapo_slot_to_slot_pointers_0x10": slot_links,
        "mapo_p58_group_count": sh["c58"],
        "mapo_p58_groups_referenced_by_slots": len(collision_refs),
        "mapo_slots_referring_to_p58": sum(collision_refs.values()),
        "mapo_slots_referring_to_unknown_p58": sum(unknown_collision.values()),
        "mapo_p58_piece_count": sum(len(g["pieces"]) for g in p58.values()),
        "mapo_t50_count": sh["c50"], "mapo_t50_nonempty_objects": nonempty_t50,
        "mapo_t50_nonempty_edge_rows": t50_edge_rows, "mapo_t50_edge_count": t50_edges,
        "all_structural_owners_proven": False,
        "original_retail_provenance_proven": False, "edf6_game_qualification": False,
        "native_delete_supported": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mac", required=True, type=Path)
    parser.add_argument("--backend-root", type=Path)
    args = parser.parse_args(argv)
    try:
        result = audit(args.mac, args.backend_root)
    except (ExportError, ValueError, OSError, IndexError, KeyError, struct.error) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)}),
              file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
