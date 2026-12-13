#!/usr/bin/env python3
"""NAT-13.6–13.16: apply SHA-bound Godot and offline native structural actions.

Consumes source-bound Godot Duplicate/Delete intents or an explicitly generated
existing-MODEL Relink intent, through the maintained R82 compiled builders.
No second binary writer, new Godot gesture engine or retail/game qualification.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from native_compiled_map_delete_tail import delete_shared, delete_retaining_orphan, delete_many, MAX_BATCH_DELETES
from native_compiled_map_duplicate import (duplicate, duplicate_many, relink_existing_models,
                                           INSTANCE_RE, MAX_BATCH_DUPLICATES)
from native_compiled_map_export import ExportError, _json_file, _preflight, _source_inventory
from native_compiled_only_fixture import _no_link
from native_mac_transform_patch import _parse_mac_mapb, _vec3


SCHEMA = "EDF6_NAT13_SOURCE_SCENE_STRUCTURAL_V1"
BATCH_SCHEMA = "EDF6_NAT13_SOURCE_SCENE_DUPLICATE_BATCH_V1"
BATCH_DELETE_SCHEMA = "EDF6_NAT13_SOURCE_SCENE_DELETE_BATCH_V1"
RELINK_SCHEMA = "EDF6_NAT13_SOURCE_SCENE_RELINK_MODELS_V1"
BATCH_KEYS = frozenset({
    "schema", "status", "source_mac_sha256", "source_bindings_sha256",
    "source_placement_count", "operations",
})
BATCH_ROW_KEYS = frozenset({
    "operation", "source_index", "source_record_id", "asset_name", "asset_role",
    "position", "rotation_deg", "instance_id",
})
BATCH_DELETE_ROW_KEYS = frozenset({
    "operation", "source_index", "source_record_id", "asset_name", "asset_role",
})
RELINK_ROW_KEYS = BATCH_DELETE_ROW_KEYS | {
    "donor_source_index", "donor_source_record_id", "donor_asset_name",
}
COMMON_KEYS = frozenset({
    "schema", "status", "operation", "source_mac_sha256", "source_bindings_sha256",
    "source_placement_count", "source_index", "source_record_id", "asset_name", "asset_role",
})


def create_relink_action(compiled_dir: Path, source_receipt: Path, source_v3: Path,
                         action_json: Path, pairs: list[tuple[int, int]]) -> dict:
    """Create a new exact-V3 action for existing-source MODEL replacement.

    Only creates an intent file; the existing package_action transaction
    validates it again before changing any compiled resource copy.
    """
    for path, label in ((source_v3, "source V3"), (action_json, "new relink action")):
        _no_link(path, label)
    if (not source_v3.is_file() or not action_json.parent.is_dir() or
            action_json.suffix.casefold() != ".json" or action_json.exists() or
            action_json.resolve().is_relative_to(compiled_dir.resolve()) or
            action_json.resolve() in (source_v3.resolve(), source_receipt.resolve())):
        raise ExportError("relink action must be a new external .json file beside an intact V3")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= MAX_BATCH_DUPLICATES:
        raise ExportError("model relink intent must contain 1–32 exact target/donor pairs")
    receipt, resources, mac_name = _source_inventory(compiled_dir, source_receipt)
    provenance = receipt.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("mode") != "AUTHORED_R82_REPORT_BOUND":
        raise ExportError("relink intent requires authored R82 receipt provenance")
    v3 = _json_file(source_v3, 32 * 1024 * 1024, "canonical source V3")
    mac_sha = resources[mac_name]["sha256"]
    records = _parse_mac_mapb((compiled_dir / mac_name).read_bytes())[2]
    count = v3.get("binding_count")
    if (v3.get("source", {}).get("mac_sha256") != mac_sha or
            v3.get("source", {}).get("mac_name") != mac_name or
            type(count) is not int or count != len(records) or
            not isinstance(v3.get("bindings"), list) or len(v3["bindings"]) != count):
        raise ExportError("relink intent V3 does not match the original compiled MAPB")
    unique = set()
    operations = []
    for pair in pairs:
        if (not isinstance(pair, (tuple, list)) or len(pair) != 2 or
                any(type(i) is not int or not 0 <= i < count for i in pair) or
                pair[0] == pair[1] or pair[0] in unique):
            raise ExportError("relink intent target/donor is repeated, self-linked or out of bounds")
        target, donor = pair
        unique.add(target)
        for index in pair:
            row = v3["bindings"][index]
            if (not isinstance(row, dict) or row.get("mapb_index") != index or
                    row.get("record_id") != f"MAPB_T2_{index:08d}" or
                    row.get("source_mac_sha256") != mac_sha or
                    row.get("asset_role") != "MODEL" or
                    row.get("asset_name") != records[index]["asset_name"]):
                raise ExportError("relink intent contains unsupported or stale native MODEL binding")
        t = v3["bindings"][target]
        d = v3["bindings"][donor]
        operations.append({
            "operation": "relink_model", "source_index": target,
            "source_record_id": t["record_id"], "asset_name": t["asset_name"],
            "asset_role": "MODEL", "donor_source_index": donor,
            "donor_source_record_id": d["record_id"],
            "donor_asset_name": d["asset_name"],
        })
    doc = {
        "schema": RELINK_SCHEMA,
        "status": "SOURCE_BOUND_MODEL_RELINK_NOT_BINARY_OUTPUT",
        "source_mac_sha256": mac_sha,
        "source_bindings_sha256": hashlib.sha256(source_v3.read_bytes()).hexdigest(),
        "source_placement_count": count,
        "operations": operations,
    }
    with action_json.open("x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
    return {"schema": RELINK_SCHEMA, "status": "SOURCE_BOUND_RELINK_INTENT_WRITTEN",
            "action_sha256": hashlib.sha256(action_json.read_bytes()).hexdigest(),
            "operation_count": len(operations), "compiled_resource_files_unchanged": True}


def apply_scene_action(compiled_dir: Path, source_receipt: Path, source_v3: Path,
                       action_json: Path, destination: Path, manifest: Path,
                       backend_root: Path | None = None, dry_run: bool = False,
                       allow_retained_orphan: bool = False) -> dict:
    _preflight(compiled_dir, source_receipt, action_json, destination, manifest)
    _no_link(source_v3, "native source V3")
    if not source_v3.is_file() or source_v3.resolve().is_relative_to(compiled_dir.resolve()):
        raise ExportError("V3 source binding must exist outside compiled-only family")
    if action_json.resolve() == source_v3.resolve():
        raise ExportError("scene action and source V3 are not separate files")
    receipt, original_resources, mac_name = _source_inventory(compiled_dir, source_receipt)
    provenance = receipt.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("mode") != "AUTHORED_R82_REPORT_BOUND":
        raise ExportError("scene structural action requires authored R82 receipt-bound source")
    action = _json_file(action_json, 256 * 1024, "source scene structural action")
    v3 = _json_file(source_v3, 32 * 1024 * 1024, "native scene V3 bindings")
    batch_duplicate = action.get("schema") == BATCH_SCHEMA
    batch_delete = action.get("schema") == BATCH_DELETE_SCHEMA
    relink = action.get("schema") == RELINK_SCHEMA
    batch = batch_duplicate or batch_delete or relink
    if batch:
        expected_status = ("SOURCE_BOUND_BATCH_DUPLICATE_NOT_BINARY_OUTPUT" if batch_duplicate
                           else "SOURCE_BOUND_BATCH_DELETE_NOT_BINARY_OUTPUT" if batch_delete
                           else "SOURCE_BOUND_MODEL_RELINK_NOT_BINARY_OUTPUT")
        lower = 1 if batch_duplicate or relink else 2
        maximum = MAX_BATCH_DUPLICATES if batch_duplicate else MAX_BATCH_DELETES
        if (action.get("status") != expected_status or set(action) != BATCH_KEYS or
                not isinstance(action.get("operations"), list) or
                not lower <= len(action["operations"]) <= maximum or
                (batch_duplicate and allow_retained_orphan)):
            raise ExportError("unsupported native scene batch structural format or policy")
        op = "duplicate_batch" if batch_duplicate else "delete_batch" if batch_delete else "relink_models"
    else:
        if action.get("schema") != SCHEMA or action.get("status") != "SOURCE_BOUND_SINGLE_OPERATION_NOT_BINARY_OUTPUT":
            raise ExportError("unrecognized Godot source-bound structural action")
        op = action.get("operation")
        expected_keys = COMMON_KEYS | ({"position", "rotation_deg", "instance_id"} if op == "duplicate" else set())
        if op not in ("duplicate", "delete_shared") or set(action) != expected_keys:
            raise ExportError("scene structural action contains unsupported operation or fields")
    mac_sha = original_resources[mac_name]["sha256"]
    actual_v3_sha = hashlib.sha256(source_v3.read_bytes()).hexdigest()
    if action.get("source_bindings_sha256") != actual_v3_sha:
        raise ExportError("scene V3 was replaced after Godot source-bound action export")
    if (action.get("source_mac_sha256") != mac_sha or
            v3.get("source", {}).get("mac_sha256") != mac_sha or
            v3.get("source", {}).get("mac_name") != mac_name):
        raise ExportError("scene action/V3 MAC does not match immutable compiled source")
    count = v3.get("binding_count")
    if (type(count) is not int or not 2 <= count <= 4096 or
            action.get("source_placement_count") != count or
            not isinstance(v3.get("bindings"), list) or len(v3["bindings"]) != count):
        raise ExportError("scene structural action has invalid source record count/index")
    original_mac = (compiled_dir / mac_name).read_bytes()
    _, _, records = _parse_mac_mapb(original_mac)
    if len(records) != count:
        raise ExportError("scene source V3 count disagrees with actual compiled MAPB")
    def bound_row(intent: dict) -> tuple[int, str]:
        index = intent.get("source_index")
        if type(index) is not int or not 0 <= index < count:
            raise ExportError("scene structural action has invalid source record count/index")
        row = v3["bindings"][index]
        if not isinstance(row, dict):
            raise ExportError("selected V3 source record is malformed")
        record_id = f"MAPB_T2_{index:08d}"
        if (row.get("mapb_index") != index or row.get("record_id") != record_id or
                row.get("source_mac_sha256") != mac_sha or
                row.get("asset_name") != records[index]["asset_name"] or
                row.get("asset_role") != "MODEL" or
                intent.get("source_record_id") != record_id or
                intent.get("asset_name") != row["asset_name"] or
                intent.get("asset_role") != "MODEL"):
            raise ExportError("selected scene source object has invalid model/identity binding")
        return index, record_id

    additions = []
    removals = []
    relinks = []
    if batch:
        for intent in action["operations"]:
            keys = (BATCH_ROW_KEYS if batch_duplicate else
                    BATCH_DELETE_ROW_KEYS if batch_delete else RELINK_ROW_KEYS)
            expected_operation = ("duplicate" if batch_duplicate else
                                  "delete_shared" if batch_delete else "relink_model")
            if (not isinstance(intent, dict) or set(intent) != keys or
                    intent.get("operation") != expected_operation):
                raise ExportError("scene batch contains an unsupported edit or fields")
            index, record_id = bound_row(intent)
            if batch_duplicate:
                instance_id = intent["instance_id"]
                if not isinstance(instance_id, str) or not INSTANCE_RE.fullmatch(instance_id):
                    raise ExportError("scene batch Duplicate instance ID is invalid")
                pos = _vec3(intent["position"], "position")
                rot = _vec3(intent["rotation_deg"], "rotation_deg")
                additions.append({"source_index": index, "instance_id": instance_id,
                                  "position": list(pos), "rotation_deg": list(rot)})
            elif batch_delete:
                if index in removals:
                    raise ExportError("scene batch Delete contains repeated source index")
                removals.append(index)
            else:
                donor, _ = bound_row({
                    "source_index": intent["donor_source_index"],
                    "source_record_id": intent["donor_source_record_id"],
                    "asset_name": intent["donor_asset_name"],
                    "asset_role": "MODEL",
                })
                if donor == index or any(x["target_index"] == index for x in relinks):
                    raise ExportError("relink model contains repeated/self target")
                relinks.append({"target_index": index, "donor_index": donor})
    else:
        index, record_id = bound_row(action)
        if op == "duplicate":
            instance_id = action["instance_id"]
            if not isinstance(instance_id, str) or not INSTANCE_RE.fullmatch(instance_id):
                raise ExportError("source scene Duplicate instance ID is invalid")
            pos = _vec3(action["position"], "position")
            rot = _vec3(action["rotation_deg"], "rotation_deg")
    if hashlib.sha256(source_v3.read_bytes()).hexdigest() != actual_v3_sha:
        raise ExportError("native source V3 drifted while validating scene action")
    if batch_duplicate:
        result = duplicate_many(compiled_dir, source_receipt, destination, manifest,
                                additions, backend_root=backend_root, dry_run=dry_run)
    elif batch_delete:
        result = delete_many(compiled_dir, source_receipt, destination, manifest,
                             removals, backend_root=backend_root, dry_run=dry_run,
                             allow_retained_orphan=allow_retained_orphan)
    elif relink:
        result = relink_existing_models(compiled_dir, source_receipt, destination, manifest,
                                        relinks, backend_root=backend_root, dry_run=dry_run,
                                        allow_retained_orphan=allow_retained_orphan)
    elif op == "duplicate":
        result = duplicate(compiled_dir, source_receipt, destination, manifest,
                           index, instance_id, list(pos), list(rot),
                           backend_root=backend_root, dry_run=dry_run)
    else:
        operation = delete_retaining_orphan if allow_retained_orphan else delete_shared
        result = operation(compiled_dir, source_receipt, destination, manifest,
                           index, backend_root=backend_root, dry_run=dry_run)
    return {
        "schema": (BATCH_SCHEMA if batch_duplicate else BATCH_DELETE_SCHEMA if batch_delete
                   else RELINK_SCHEMA if relink else SCHEMA),
        "status": ("SOURCE_BOUND_MODEL_RELINK_APPLIED_TO_R82_PRODUCT" if relink else
                   "GODOT_SCENE_BATCH_APPLIED_TO_BOUND_R82_PRODUCT" if batch
                   else "GODOT_SCENE_ACTION_APPLIED_TO_BOUND_R82_PRODUCT"),
        "operation": op,
        **({"source_record_id": record_id} if not batch else
           {"source_record_ids": [item["source_record_id"] for item in action["operations"]]}),
        "source_action_sha256": hashlib.sha256(action_json.read_bytes()).hexdigest(),
        "source_v3_sha256": actual_v3_sha,
        "structural_result": result,
        "inert_orphan_owners_retained": result.get("inactive_source_owner_rows_retained", False),
        "native_game_qualification": False,
        "godot_gui_click_selection_verified": False,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", type=Path, required=True)
    ap.add_argument("--source-receipt", type=Path, required=True)
    ap.add_argument("--source-v3", type=Path, required=True)
    ap.add_argument("--scene-action", type=Path, required=True)
    ap.add_argument("--destination", type=Path)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--make-relink-intent", action="store_true",
                    help="create a fresh SHA-bound intent without mutating the compiled family")
    ap.add_argument("--relink", nargs=2, type=int, metavar=("TARGET", "DONOR"),
                    action="append", help="repeat one or more original source index pairs")
    ap.add_argument("--backend-root", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-retained-orphan", action="store_true",
                    help="explicitly keep unreferenced native T1/slot rows (authored R82 only; not game qualified)")
    args = ap.parse_args(argv)
    try:
        if args.make_relink_intent:
            if (not args.relink or args.destination or args.manifest or
                    args.dry_run or args.allow_retained_orphan):
                raise ExportError("relink intent creation only accepts --relink target donor pairs")
            result = create_relink_action(args.compiled_dir, args.source_receipt,
                                          args.source_v3, args.scene_action,
                                          [tuple(p) for p in args.relink])
        else:
            if args.relink or args.destination is None or args.manifest is None:
                raise ExportError("structural apply needs destination/manifest and no --relink generator pairs")
            result = apply_scene_action(args.compiled_dir, args.source_receipt, args.source_v3,
                                        args.scene_action, args.destination, args.manifest,
                                        args.backend_root, args.dry_run,
                                        args.allow_retained_orphan)
    except (ExportError, ValueError, OSError, KeyError, IndexError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
