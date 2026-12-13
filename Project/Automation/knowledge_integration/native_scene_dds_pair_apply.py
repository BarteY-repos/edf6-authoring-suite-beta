#!/usr/bin/env python3
"""NAT-12.5 source-bound Godot SceneTree DDS pair intent -> existing NAT-12.4 writer.

The source scene JSON is an intent, never an opaque binary/geometry writer.
Both replacement DDS files are explicit; all RAB mutation is delegated to the
existing sealed R82 HD+LOD pair exporter. No per-instance Make Unique.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from cmpl_tool import decompress
from mdb_tool import MDBModel
from rab_tool import parse_ssa_bytes
from native_compiled_map_export import ExportError, _json_file
from native_compiled_rab_dds_pair_patch import package_dds_pair_replace
from native_scene_material_apply import _verified_scene_material_source


SCHEMA = "EDF6_NAT12_SOURCE_SCENE_DDS_PAIR_V1"
STATUS = "SOURCE_BOUND_DDS_PAIR_NOT_BINARY_OUTPUT"
ACTION_KEYS = frozenset({
    "schema", "status", "source_mac_sha256", "source_bindings_sha256",
    "source_placement_count", "source_index", "source_record_id", "asset_name",
    "asset_role", "material_index", "texture_slot", "resource_name",
    "replacement_hd_path", "replacement_lod_path",
})
TEXTURE_RESOURCES = {
    "albedo": "fi_surface01-df.dds",
    "normal": "fi_surface01-nm.dds",
    "mask": "fi_surface01-msk.dds",
}


def apply_scene_dds_pair_action(source: Path, source_receipt: Path, source_v3: Path,
                                action_path: Path, output_dir: Path, *,
                                allow_shared_resource_edit: bool = False,
                                dry_run: bool = False) -> dict:
    action = _json_file(action_path, 16 * 1024, "source-bound DDS pair action")
    slot = action.get("texture_slot")
    if (set(action) != ACTION_KEYS or action.get("schema") != SCHEMA or
            action.get("status") != STATUS or action.get("asset_role") != "MODEL" or
            type(action.get("material_index")) is not int or
            action["material_index"] != 0 or
            type(slot) is not str or slot not in TEXTURE_RESOURCES or
            action.get("resource_name") != TEXTURE_RESOURCES[slot]):
        raise ExportError("unsupported source-bound DDS pair action schema, slot or profile")
    for key in ("replacement_hd_path", "replacement_lod_path"):
        if type(action.get(key)) is not str or not action[key] or len(action[key]) > 4096:
            raise ExportError(f"{key} must be one explicit absolute file path")
        if not Path(action[key]).is_absolute():
            raise ExportError(f"{key} must be an absolute filesystem path")
    row = _verified_scene_material_source(source, source_receipt, source_v3,
                                          action_path, action)
    # The chosen source MODEL must actually use the selected DDS sampler. Do
    # not silently redirect another item's texture to a non-owned resource.
    model_name = Path(row["asset_name"]).with_suffix(".mdb").name.casefold()
    rab = source / "IG_FLOATINGISLANDS01.RAB"
    matches = [e for e in parse_ssa_bytes(rab.read_bytes())["entries"]
               if e["name"].casefold() == model_name]
    if len(matches) != 1:
        raise ExportError("source model is missing or ambiguous in native RAB")
    model = MDBModel(decompress(matches[0]["blob"]))
    if action["resource_name"].casefold() not in {
            texture["filename"].casefold() for texture in model.textures}:
        raise ExportError("selected source MODEL does not reference the requested DDS")

    result = package_dds_pair_replace(
        source, source_receipt, output_dir, action["resource_name"],
        Path(action["replacement_hd_path"]), Path(action["replacement_lod_path"]),
        allow_shared_resource_edit=allow_shared_resource_edit, dry_run=dry_run)
    return {**result,
            "source_scene_action_sha256": hashlib.sha256(action_path.read_bytes()).hexdigest(),
            "source_scene_dds_pair_action_schema": SCHEMA,
            "source_scene_texture_slot": slot,
            "source_scene_record_id": action["source_record_id"]}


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
        result = apply_scene_dds_pair_action(
            args.compiled_dir, args.receipt, args.source_v3, args.scene_action,
            args.output_dir, allow_shared_resource_edit=args.allow_shared_resource_edit,
            dry_run=args.dry_run)
    except (ExportError, ValueError, OSError, IndexError, KeyError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)}),
              file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
