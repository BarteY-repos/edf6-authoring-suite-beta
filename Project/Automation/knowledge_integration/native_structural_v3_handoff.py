#!/usr/bin/env python3
"""NAT-13: source-bound V3 handoff from an edited compiled EDF6 map family.

Reuses the *existing* NAT-09.3 V3 builder/validator to make NAT-13's bounded
Duplicate and Delete compiled results importable through the already-shipped
native Godot scene importer. This is a metadata handoff, not a second binary
writer or a claim of interactive GUI / EDF6 game qualification.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from native_compiled_only_fixture import _file_info, _no_link
from native_compiled_map_export import ExportError, _json_file
from build_nat093_v3_source_sidecar import build_v3_from_existing_readers


SCHEMA = "EDF6_NAT13_STRUCTURAL_V3_HANDOFF_V1"
ADMITTED = {
    "EDF6_NAT13_R82_COMPILED_DUPLICATE_V1":
        ("R82_COMPILED_ONLY_SINGLE_DUPLICATE_NOT_RETAIL_QUALIFIED",),
    "EDF6_NAT13_R82_COMPILED_MULTI_DUPLICATE_V1":
        ("R82_COMPILED_ONLY_MULTI_DUPLICATE_NOT_RETAIL_QUALIFIED",),
    "EDF6_NAT13_R82_COMPILED_SHARED_DELETE_V2":
        ("R82_AUTHORED_ONLY_SHARED_OWNER_DELETE_NOT_RETAIL_QUALIFIED",
         "R82_AUTHORED_ONLY_RETAINED_ORPHAN_DELETE_NOT_GAME_QUALIFIED"),
    "EDF6_NAT13_R82_COMPILED_BATCH_DELETE_V1":
        ("R82_AUTHORED_ONLY_BATCH_SHARED_OWNER_DELETE_NOT_RETAIL_QUALIFIED",
         "R82_AUTHORED_ONLY_BATCH_RETAINED_ORPHAN_DELETE_NOT_GAME_QUALIFIED"),
    "EDF6_NAT13_R82_COMPILED_RELINK_EXISTING_MODELS_V1":
        ("R82_AUTHORED_ONLY_RELINK_SHARED_OWNERS_NOT_RETAIL_QUALIFIED",
         "R82_AUTHORED_ONLY_RELINK_RETAINED_ORPHAN_NOT_GAME_QUALIFIED"),
}
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")


def handoff(compiled_dir: Path, structural_receipt: Path, output_v3: Path,
            dry_run: bool = False) -> dict:
    for value, label in ((compiled_dir, "compiled product"),
                         (structural_receipt, "structural receipt"),
                         (output_v3, "new V3 handoff")):
        _no_link(value, label)
    if not compiled_dir.is_dir() or not structural_receipt.is_file():
        raise ExportError("compiled product or NAT-13 receipt is missing")
    if not output_v3.parent.is_dir() or output_v3.suffix.casefold() != ".json":
        raise ExportError("new V3 destination needs an existing parent and .json suffix")
    if output_v3.exists():
        raise ExportError("V3 destination already exists; no overwrite is permitted")
    compiled_real = compiled_dir.resolve()
    receipt_real = structural_receipt.resolve()
    output_real = output_v3.resolve()
    if (receipt_real == output_real or output_real.is_relative_to(compiled_real) or
            compiled_real.is_relative_to(output_real) or
            receipt_real.is_relative_to(compiled_real)):
        raise ExportError("V3/receipt must be distinct and outside the closed compiled product")

    receipt = _json_file(structural_receipt, 5 * 1024 * 1024, "NAT-13 structural receipt")
    kind = receipt.get("schema")
    if kind not in ADMITTED or receipt.get("status") not in ADMITTED[kind]:
        raise ExportError("only a qualified bounded NAT-13 R82 structural output is accepted")
    provenance = receipt.get("source_provenance")
    if not isinstance(provenance, dict) or provenance.get("mode") != "AUTHORED_R82_REPORT_BOUND":
        raise ExportError("edited source lacks R82 authored receipt-bound provenance")
    expected = receipt.get("output_resources")
    if not isinstance(expected, dict) or not 3 <= len(expected) <= 32:
        raise ExportError("edited compiled resource inventory is missing or excessive")
    if (any(not isinstance(name, str) or not name or Path(name).name != name or
            "\\" in name or "/" in name for name in expected) or
            len({name.casefold() for name in expected}) != len(expected)):
        raise ExportError("unsafe or ambiguous compiled resource filename")
    names = {file.name for file in compiled_dir.iterdir()}
    if names != set(expected):
        raise ExportError("edited compiled family is not a closed receipt-bound resource set")
    for name, info in expected.items():
        if (not isinstance(info, dict) or type(info.get("bytes")) is not int or
                not isinstance(info.get("sha256"), str) or
                not SHA256_RE.fullmatch(info["sha256"])):
            raise ExportError(f"invalid structural SHA/size receipt for {name}")
        if _file_info(compiled_dir / name) != info:
            raise ExportError(f"edited source drift from structural receipt: {name}")

    family_mac = [n for n in expected if n.upper().endswith(".MAC")]
    if len(family_mac) != 1:
        raise ExportError("structural source must have exactly one MAC")
    stem = Path(family_mac[0]).stem
    trio = {suffix: next((n for n in expected if n.casefold() == (stem + suffix).casefold()), None)
            for suffix in (".MAC", ".MAD", ".RAB")}
    if any(not n for n in trio.values()):
        raise ExportError("structural source lacks same-family MAC/MAD/RAB")
    if any(n is None for n in trio.values()):
        raise ExportError("ambiguous structural resource family")
    # Existing NAT-09.3 V3 source graph generator owns all MAPB, MAPO, MDB,
    # RAB and collision reference semantics. No invented source record IDs.
    doc = build_v3_from_existing_readers(
        compiled_dir / trio[".MAC"], compiled_dir / trio[".MAD"],
        compiled_dir / trio[".RAB"], "UNVERIFIED_USER_SUPPLIED")
    count = receipt.get("output_placement_count")
    if (type(count) is not int or doc.get("binding_count") != count or
            len(doc.get("bindings", [])) != count or
            doc.get("source", {}).get("mac_sha256") != expected[trio[".MAC"]]["sha256"] or
            doc.get("binary_source_snapshot_embedded") is not False or
            doc.get("editable_scene_verified") is not False):
        raise ExportError("existing V3 reader could not rebind edited native placement graph")
    v3_inventory = doc["source"].get("resource_sha256_by_name", {})
    for name in trio.values():
        if v3_inventory.get(name) != expected[name]["sha256"]:
            raise ExportError(f"V3 companion SHA does not match edited source: {name}")
    for i, row in enumerate(doc["bindings"]):
        if (row.get("record_id") != f"MAPB_T2_{i:08d}" or
                row.get("mapb_index") != i or
                row.get("source_mac_sha256") != expected[trio[".MAC"]]["sha256"]):
            raise ExportError(f"existing V3 source binding #{i} is ambiguous")
    # File content may have changed while the existing source readers worked.
    for name, info in expected.items():
        if _file_info(compiled_dir / name) != info:
            raise ExportError(f"compiled resource changed during V3 handoff: {name}")
    result = {
        "schema": SCHEMA, "status": "V3_REBOUND_FROM_STRUCTURAL_PRODUCT_NOT_GODOT_QUALIFIED",
        "structural_schema": kind, "input_placement_count": count,
        "v3_binding_count": doc["binding_count"],
        "edited_mac_sha256": doc["source"]["mac_sha256"],
        "closed_compiled_resource_count": len(expected),
        "source_provenance": provenance, "retail_verified": False,
        "godot_scene_reimport_executed": False, "edf6_game_qualification": False,
    }
    if dry_run:
        return result
    with output_v3.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(doc, stream, ensure_ascii=False, separators=(",", ":"))
        stream.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", type=Path, required=True)
    ap.add_argument("--structural-receipt", type=Path, required=True)
    ap.add_argument("--output-v3", type=Path, required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        result = handoff(args.compiled_dir, args.structural_receipt, args.output_v3,
                         args.dry_run)
    except (ExportError, ValueError, KeyError, IndexError, OSError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
