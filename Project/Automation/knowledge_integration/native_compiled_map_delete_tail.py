#!/usr/bin/env python3
"""NAT-13: bounded R82 placement deletion, preserving existing owner tables.

This is not generic Delete. Default accepts only a MAPB T2 / MAPO object
with shared native T1/slot and no collision/T50 graph. Explicit opt-in may
retain the now-unreferenced T1 and slot as opaque native rows (no cleanup).
The existing R82 product builders own all pointer recalculation. Original
resource files are immutable; output is a new full compiled-family copy.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile

from native_compiled_map_duplicate import _builders, _fingerprint
from native_compiled_map_export import ExportError, _preflight, _source_inventory
from native_compiled_only_fixture import _file_info
from native_mac_transform_patch import _parse_mac_mapb


SCHEMA = "EDF6_NAT13_R82_COMPILED_SHARED_DELETE_V2"
BATCH_SCHEMA = "EDF6_NAT13_R82_COMPILED_BATCH_DELETE_V1"
MAX_BATCH_DELETES = 32


def _delete(source: Path, receipt_path: Path, destination: Path, manifest: Path,
            source_index: int, dry_run: bool, backend_root: Path | None,
            allow_middle_shared: bool, allow_retained_orphan: bool = False) -> dict:
    return _delete_indices(source, receipt_path, destination, manifest,
                           [source_index], dry_run, backend_root,
                           allow_middle_shared, allow_retained_orphan)


def _delete_indices(source: Path, receipt_path: Path, destination: Path, manifest: Path,
                    source_indices: list[int], dry_run: bool, backend_root: Path | None,
                    allow_middle_shared: bool,
                    allow_retained_orphan: bool = False) -> dict:
    batch = len(source_indices) > 1
    _preflight(source, receipt_path, None, destination, manifest)
    receipt, originals, mac_name = _source_inventory(source, receipt_path)
    provenance = receipt.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("mode") != "AUTHORED_R82_REPORT_BOUND":
        raise ExportError("tail Delete requires receipt-bound authored R82 source")
    if (not isinstance(source_indices, list) or
            not 1 <= len(source_indices) <= MAX_BATCH_DELETES or
            any(type(i) is not int for i in source_indices) or
            len(set(source_indices)) != len(source_indices)):
        raise ExportError("Delete indices must be 1–32 distinct exact integers")
    original_mac = (source / mac_name).read_bytes()
    _, _, before = _parse_mac_mapb(original_mac)
    if (not 2 <= len(before) <= 4096 or
            len(before) - len(source_indices) < (2 if batch else 1) or
            any(not 0 <= i < len(before) for i in source_indices) or
            (not (allow_middle_shared or allow_retained_orphan) and
             source_indices != [len(before) - 1])):
        raise ExportError("only an in-range shared placement (or tail in legacy mode) can be deleted")
    builder, native, MarcBlock, parse_marc, build_marc = _builders(backend_root)
    _, blocks = parse_marc(original_mac)
    names = [entry.name.casefold() for entry in blocks]
    if names.count("map.mapb") != 1 or names.count("map.mapo") != 1:
        raise ExportError("exactly one MAPB and MAPO block required")
    original_mb = blocks[names.index("map.mapb")].payload
    original_mo = blocks[names.index("map.mapo")].payload
    t1o, t1c, t2o, t2c, t1s, t2s = native._mapb_shape(original_mb)
    shape = native._mapo_shape(original_mo)
    if (t2c != len(before) or shape["object_count"] != t2c or
            shape["c50"] != t2c or shape["c58"] != 0):
        raise ExportError("MAPB/MAPO counts or collision ownership exceed tail Delete scope")

    profiles = [native.extract_placement_profile(original_mb, original_mo, t2_index=i)
                for i in range(t2c)]
    # In R82, some objects share the same slot and T1. Delete may remove
    # the last object's references only, preserving the owners' rows.
    slot_users = Counter()
    t1_users = Counter()
    for i, profile in enumerate(profiles):
        if len(profile["slots"]) != 1 or profile["p58_groups"] or profile["t50"]["piece_count"]:
            raise ExportError("non-canonical slots, collision groups or T50 edges present")
        slot = profile["slots"][0]
        cross_slot = slot.get("color_10")
        if isinstance(cross_slot, dict) and cross_slot.get("kind") == "slotrow":
            raise ExportError("cross-slot native pointer present")
        slot_users[slot["source_slot_index"]] += 1
        field = t2o + i * t2s
        target = field + struct.unpack_from("<i", original_mb, field)[0]
        if not (t1o <= target < t1o + t1c * t1s and (target - t1o) % t1s == 0):
            raise ExportError("T2 parent pointer outside T1 table")
        t1_users[(target - t1o) // t1s] += 1
    selected_slots = [profiles[i]["slots"][0]["source_slot_index"] for i in source_indices]
    selected_parents = []
    for i in source_indices:
        field = t2o + i * t2s
        selected_parents.append((field + struct.unpack_from("<i", original_mb, field)[0] - t1o) // t1s)
    deleted_slots = Counter(selected_slots)
    deleted_parents = Counter(selected_parents)
    retains_orphan = (any(slot_users[slot] == n for slot, n in deleted_slots.items()) or
                      any(t1_users[parent] == n for parent, n in deleted_parents.items()))
    if not allow_retained_orphan and retains_orphan:
        raise ExportError("selected placement has an unshared slot/T1; orphan cleanup is not qualified")
    removed_set = set(source_indices)
    keep_indices = [i for i in range(t2c) if i not in removed_set]

    # Compact the live T2 rows while adjusting each T2->T1 relative pointer;
    # the existing zero-append product builder rehomes all downstream offsets.
    # The displaced 72-byte final table tail remains in opaque preserved bytes.
    reduced_mb = bytearray(original_mb)
    for j, old_index in enumerate(keep_indices):
        old = t2o + old_index * t2s
        new = t2o + j * t2s
        row = bytearray(original_mb[old:old+t2s])
        parent_target = old + struct.unpack_from("<i", row)[0]
        struct.pack_into("<i", row, 0, parent_target - new)
        reduced_mb[new:new+t2s] = row
    struct.pack_into("<I", reduced_mb, 0x24, len(keep_indices))
    reduced_mo = bytearray(original_mo)
    # Each 28-byte MAPO object refers to an existing unchanged slot-ref table.
    # Rehome that relative pointer when its object row moves left by 28 bytes.
    for j, old_index in enumerate(keep_indices):
        old = shape["object_offset"] + old_index * 28
        new = shape["object_offset"] + j * 28
        row = bytearray(original_mo[old:old+28])
        ref_target = old + struct.unpack_from("<i", row, 4)[0]
        struct.pack_into("<i", row, 4, ref_target - new)
        reduced_mo[new:new+28] = row
    struct.pack_into("<I", reduced_mo, 0x0c, len(keep_indices))
    # T50 is per-T2, not a free-standing unordered resource. Keep its exact
    # original per-object template order except the selected deleted index.
    t50_keep = [native.parse_t50_template(original_mo, i) for i in keep_indices]
    p50, c50, _ = native.append_t50_templates(reduced_mo, t50_keep)
    struct.pack_into("<II", reduced_mo, 0x50, p50, c50)
    try:
        new_mb, mb_report = builder.build_mapb_product(
            bytes(reduced_mb), {"profiles": {}, "reserved_native_t2_tokens": []},
            [], [], "NAT13_TAIL_DELETE")
        new_mo, mo_report = builder.build_mapo_product(
            bytes(reduced_mo), {"profiles": {}}, [])
        rewritten = [MarcBlock(
            entry.name,
            new_mb if entry.name.casefold() == "map.mapb" else
            new_mo if entry.name.casefold() == "map.mapo" else entry.payload,
            entry.u1, entry.u2, entry.u3) for entry in blocks]
        new_mac = build_marc(rewritten)
        _, reb = parse_marc(new_mac)
        _, _, after = _parse_mac_mapb(new_mac)
    except (ValueError, OverflowError, IndexError, KeyError, struct.error) as exc:
        raise ExportError(f"existing R82 product builder refused tail Delete: {exc}") from exc
    remaining = [before[i] for i in keep_indices]
    if len(after) != len(keep_indices) or any(
            any(a[k] != b[k] for k in ("asset_name", "position", "rotation_deg"))
            for a, b in zip(remaining, after)):
        raise ExportError("indexed Delete altered a surviving placement")
    for i, old_index in enumerate(keep_indices):
        older = profiles[old_index]
        newer = native.extract_placement_profile(new_mb, new_mo, t2_index=i)
        if (any(newer[k]["template_sha256"] != older[k]["template_sha256"]
                for k in ("t1", "t2", "t50")) or
                newer["slot_pattern_sha256"] != older["slot_pattern_sha256"]):
            raise ExportError(f"remaining placement #{i} native semantics changed")
    if native._mapo_shape(new_mo)["object_count"] != len(after):
        raise ExportError("output MAPO object count is not coherent")
    # The extra opt-in is not a compactor for T1/slot ownership. These tables
    # must remain exactly the same cardinality and every survivor must still
    # reference its original row. An orphan is retained, never normalized.
    if retains_orphan and allow_retained_orphan:
        new_t1o, new_t1c, _, _, _, _ = native._mapb_shape(new_mb)
        new_mapo_shape = native._mapo_shape(new_mo)
        if (new_t1c != t1c or new_mapo_shape["slot_count"] != shape["slot_count"] or
                new_t1o != t1o):
            raise ExportError("orphan-preserving Delete changed source T1/slot cardinality")
    if len(blocks) != len(reb):
        raise ExportError("MARC block count changed")
    for old, new in zip(blocks, reb):
        if (old.name, old.u1, old.u2, old.u3) != (new.name, new.u1, new.u2, new.u3):
            raise ExportError("MARC block identity or flags changed")
        if old.name.casefold() not in ("map.mapb", "map.mapo") and old.payload != new.payload:
            raise ExportError("unrelated MARC block content changed")

    output_files = dict(originals)
    output_files[mac_name] = _fingerprint(new_mac)
    report = {
        "schema": BATCH_SCHEMA if batch else SCHEMA,
        "status": (("R82_AUTHORED_ONLY_BATCH_RETAINED_ORPHAN_DELETE_NOT_GAME_QUALIFIED"
                    if retains_orphan else "R82_AUTHORED_ONLY_BATCH_SHARED_OWNER_DELETE_NOT_RETAIL_QUALIFIED")
                   if batch else
                   ("R82_AUTHORED_ONLY_RETAINED_ORPHAN_DELETE_NOT_GAME_QUALIFIED"
                    if retains_orphan else "R82_AUTHORED_ONLY_SHARED_OWNER_DELETE_NOT_RETAIL_QUALIFIED")),
        "source_receipt_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        "source_provenance": provenance,
        "source_resources": originals, "output_resources": output_files,
        "changed_files": [mac_name], "changed_marc_blocks": ["map.mapb", "map.mapo"],
        "source_placement_count": len(before), "output_placement_count": len(after),
        **({"removed_indices": source_indices,
            "removed_assets": [before[i]["asset_name"] for i in source_indices],
            "selected_slot_ref_counts_before": [slot_users[i] for i in selected_slots],
            "selected_t1_ref_counts_before": [t1_users[i] for i in selected_parents]}
           if batch else
           {"removed_index": source_indices[0], "removed_asset": before[source_indices[0]]["asset_name"],
            "selected_slot_shared_ref_count_before": slot_users[selected_slots[0]],
            "selected_t1_shared_ref_count_before": t1_users[selected_parents[0]]}),
        "inactive_source_owner_rows_retained": retains_orphan,
        "orphan_cleanup_performed": False,
        "remaining_records_unchanged_semantically": True,
        "unrelated_marc_payloads_unchanged": True,
        "external_companions_byte_identical": True,
        "inactive_t2_tail_bytes_retained_in_opaque_span": True,
        "mapb_output": mb_report, "mapo_output": mo_report,
        "arbitrary_index_delete_supported": False,
        "shared_source_index_delete_supported": not retains_orphan,
        "explicit_orphan_preserving_delete": retains_orphan and allow_retained_orphan,
        "original_retail_input_supported": False,
        "godot_structural_action_connected": False,
        "edf6_game_qualification": False,
    }
    if dry_run:
        return report
    staging = Path(tempfile.mkdtemp(prefix="nat13_delete_pending_", dir=destination.parent))
    try:
        for name, old_info in originals.items():
            target = staging / name
            if name == mac_name:
                with target.open("xb") as stream:
                    stream.write(new_mac)
            else:
                shutil.copyfile(source / name, target)
            if _file_info(target) != output_files[name]:
                raise ExportError(f"staged native resource SHA drift: {name}")
            if _file_info(source / name) != old_info:
                raise ExportError(f"immutable input changed during structural export: {name}")
        if destination.exists() or manifest.exists():
            raise ExportError("output path was claimed during staging")
        staging.rename(destination)
        with manifest.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return report


def delete_many(source: Path, receipt_path: Path, destination: Path, manifest: Path,
                source_indices: list[int], dry_run: bool = False,
                backend_root: Path | None = None,
                allow_retained_orphan: bool = False) -> dict:
    """One source-bound R82 rebuild for distinct placements; owners are never compacted."""
    if not isinstance(source_indices, list) or not 2 <= len(source_indices) <= MAX_BATCH_DELETES:
        raise ExportError("batch Delete requires 2–32 source indices")
    return _delete_indices(source, receipt_path, destination, manifest,
                           source_indices, dry_run, backend_root,
                           allow_middle_shared=True, allow_retained_orphan=allow_retained_orphan)


def delete_tail(source: Path, receipt_path: Path, destination: Path, manifest: Path,
                source_index: int, dry_run: bool = False,
                backend_root: Path | None = None) -> dict:
    """Retain the original fail-closed tail-only public contract."""
    return _delete(source, receipt_path, destination, manifest,
                   source_index, dry_run, backend_root, allow_middle_shared=False)


def delete_shared(source: Path, receipt_path: Path, destination: Path, manifest: Path,
                  source_index: int, dry_run: bool = False,
                  backend_root: Path | None = None) -> dict:
    """Enable a non-tail source index only when its T1 and slot are shared."""
    return _delete(source, receipt_path, destination, manifest,
                   source_index, dry_run, backend_root, allow_middle_shared=True)


def delete_retaining_orphan(source: Path, receipt_path: Path, destination: Path, manifest: Path,
                            source_index: int, dry_run: bool = False,
                            backend_root: Path | None = None) -> dict:
    """Opt-in R82-only deletion: keep unreferenced T1/slot rows byte-semantically.

    Does not compact/remove those owners and does not claim game acceptance.
    """
    return _delete(source, receipt_path, destination, manifest, source_index,
                   dry_run, backend_root, allow_middle_shared=True,
                   allow_retained_orphan=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", type=Path, required=True)
    ap.add_argument("--source-receipt", type=Path, required=True)
    ap.add_argument("--source-index", type=int, required=True)
    ap.add_argument("--destination", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--backend-root", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-middle-shared", action="store_true",
                    help="explicitly allow a non-tail record only if both T1 and slot stay shared")
    ap.add_argument("--allow-retained-orphan", action="store_true",
                    help="experimental R82-only Delete retaining unreferenced native T1/slot; not game-qualified")
    args = ap.parse_args(argv)
    try:
        if args.allow_retained_orphan and args.allow_middle_shared:
            raise ExportError("select exactly one structural Delete mode")
        operation = (delete_retaining_orphan if args.allow_retained_orphan else
                     delete_shared if args.allow_middle_shared else delete_tail)
        doc = operation(args.compiled_dir, args.source_receipt, args.destination,
                        args.manifest, args.source_index, args.dry_run, args.backend_root)
    except (ExportError, ValueError, OSError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(doc, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
