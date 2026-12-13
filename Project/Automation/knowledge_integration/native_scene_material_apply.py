#!/usr/bin/env python3
"""NAT-12.2: validate one Godot native material action and reuse NAT-12 MDB writer.

Only consumes a SHA-bound scalar edit intent from an EDF6MapObject3D scene;
all compiled-format mutation belongs to native_compiled_mdb_material_patch.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from native_compiled_map_export import ExportError, _json_file, _source_inventory
from native_compiled_only_fixture import _no_link
from native_mac_transform_patch import _parse_mac_mapb
from native_compiled_mdb_material_patch import package_material_scalar_edit, SCALAR_PARAMETERS


SCHEMA = "EDF6_NAT12_SOURCE_SCENE_MATERIAL_SCALAR_V1"
ACTION_KEYS = frozenset({
    "schema", "status", "source_mac_sha256", "source_bindings_sha256",
    "source_placement_count", "source_index", "source_record_id", "asset_name",
    "asset_role", "material_index", "parameter_name", "value_float32",
})


def _verified_scene_material_source(source: Path, source_receipt: Path,
                                    source_v3: Path, action_path: Path,
                                    action: dict) -> dict:
    """Original R82/V3/SceneTree source row gate shared with texture actions."""
    for path, label in ((source_v3, "native V3"), (action_path, "material action JSON")):
        _no_link(path, label)
        if not path.is_file() or path.resolve().is_relative_to(source.resolve()):
            raise ExportError(f"{label} must be a separate existing file outside source family")
    if source_v3.resolve() == action_path.resolve():
        raise ExportError("action and native V3 must be distinct")
    v3_bytes = source_v3.read_bytes()
    v3 = _json_file(source_v3, 32 * 1024 * 1024, "native source bindings V3")
    if action.get("source_bindings_sha256") != hashlib.sha256(v3_bytes).hexdigest():
        raise ExportError("source native V3 changed after scene material intent export")
    receipt, resources, mac_name = _source_inventory(source, source_receipt)
    provenance = receipt.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("mode") != "AUTHORED_R82_REPORT_BOUND":
        raise ExportError("only the original report-bound R82 is supported")
    mac_sha = resources[mac_name]["sha256"]
    rab_name = Path(mac_name).with_suffix(".RAB").name
    src = v3.get("source", {})
    resources_in_v3 = src.get("resource_sha256_by_name") if isinstance(src, dict) else None
    if (not isinstance(src, dict) or not isinstance(resources_in_v3, dict) or
            src.get("mac_name") != mac_name or
            src.get("mac_sha256") != mac_sha or
            resources_in_v3.get(rab_name) != resources[rab_name]["sha256"] or
            action.get("source_mac_sha256") != mac_sha):
        raise ExportError("scene material source MAC/RAB fingerprints do not match source")
    original_records = _parse_mac_mapb((source / mac_name).read_bytes())[2]
    count = v3.get("binding_count")
    index = action.get("source_index")
    if (type(count) is not int or count != len(original_records) or
            type(index) is not int or not 0 <= index < count or
            action.get("source_placement_count") != count or
            not isinstance(v3.get("bindings"), list) or len(v3["bindings"]) != count):
        raise ExportError("material action source record count/index does not match V3")
    row = v3["bindings"][index]
    if (not isinstance(row, dict) or row.get("mapb_index") != index or
            row.get("record_id") != f"MAPB_T2_{index:08d}" or
            row.get("source_mac_sha256") != mac_sha or row.get("asset_role") != "MODEL" or
            row.get("asset_name") != original_records[index]["asset_name"] or
            action.get("source_record_id") != row["record_id"] or
            action.get("asset_name") != row["asset_name"]):
        raise ExportError("material action targets a missing/changed native MODEL source row")
    return row


def apply_scene_material_action(source: Path, source_receipt: Path, source_v3: Path,
                                action_path: Path, output_dir: Path,
                                *, allow_shared_resource_edit: bool = False,
                                dry_run: bool = False) -> dict:
    action = _json_file(action_path, 16 * 1024, "source-bound material action")
    if (set(action) != ACTION_KEYS or action.get("schema") != SCHEMA or
            action.get("status") != "SOURCE_BOUND_MATERIAL_SCALAR_NOT_BINARY_OUTPUT" or
            action.get("asset_role") != "MODEL" or type(action.get("material_index")) is not int or
            action.get("material_index") != 0 or
            action.get("parameter_name") not in SCALAR_PARAMETERS):
        raise ExportError("unsupported native material action schema, profile or fields")
    row = _verified_scene_material_source(source, source_receipt, source_v3,
                                          action_path, action)
    value = action.get("value_float32")
    if type(value) not in (int, float):
        raise ExportError("material action value must be a float32 number")
    model_name = Path(row["asset_name"]).with_suffix(".mdb").name
    result = package_material_scalar_edit(
        source, source_receipt, output_dir, model_name,
        action["parameter_name"], value,
        allow_shared_resource_edit=allow_shared_resource_edit, dry_run=dry_run)
    return {**result,
            "source_scene_action_sha256": hashlib.sha256(action_path.read_bytes()).hexdigest(),
            "source_scene_material_action_schema": SCHEMA}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", required=True, type=Path)
    ap.add_argument("--receipt", required=True, type=Path)
    ap.add_argument("--source-v3", required=True, type=Path)
    ap.add_argument("--scene-action", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--allow-shared-resource-edit", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        result = apply_scene_material_action(
            args.compiled_dir, args.receipt, args.source_v3,
            args.scene_action, args.output_dir,
            allow_shared_resource_edit=args.allow_shared_resource_edit,
            dry_run=args.dry_run)
    except (ExportError, ValueError, OSError, IndexError, KeyError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)}),
              file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

