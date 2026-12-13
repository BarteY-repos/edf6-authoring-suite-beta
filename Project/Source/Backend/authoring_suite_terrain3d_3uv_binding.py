#!/usr/bin/env python3
"""W-005: bind one verified Terrain3D palette entry to an EXISTING R82 3UV material.

This is a source-owned, explicit texture substitution for a separate derived
Map Source and real retained R82 build. It does not translate painted per-pixel
control IDs/weights or prove EDF6 shader/material/UV parity.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import authoring_suite_bfa_map_import as frozen_import
import authoring_suite_map_bridge as map_bridge
from authoring_suite_terrain3d_palette_dds_bridge import (
    PaletteDDSBridgeError, compile_verified_palette,
)

SCHEMA = "EDF6_K38_W005_EXPLICIT_R82_3UV_SOURCE_TEXTURE_BINDING_V1"
NOT_PARITY = "PASS_OFFLINE_R82_BUILD__PAINT_CONTROL_MATERIAL_AND_EDF6_PARITY_NOT_PROVEN"


class Terrain3UVBindingError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def bind_and_build(paint_manifest: Path, frozen_project: Path, output_dir: Path,
                   *, palette_id: int, material_id: str,
                   navigation_group: str) -> dict:
    """Produce derived MapSource + actual R82 .MAC/.RAB without editing inputs.

    The caller chooses an existing R82 material identity. We deliberately do
    not infer a game-side material ID from a Terrain3D palette index.
    """
    input_path = Path(frozen_project)
    if input_path.is_symlink() or not input_path.is_file() or input_path.name != "project.json":
        raise Terrain3UVBindingError("requires a regular frozen R82 project.json")
    if input_path.stat().st_size > 2 * 1024 * 1024:
        raise Terrain3UVBindingError("frozen project exceeds bounded input size")
    frozen_sha_at_start = _sha(input_path.read_bytes())
    if type(palette_id) is not int or not 0 <= palette_id < 32:
        raise Terrain3UVBindingError("palette_id must be a native Terrain3D 0..31 index")
    if not isinstance(material_id, str) or not material_id or not isinstance(navigation_group, str) or not navigation_group.strip():
        raise Terrain3UVBindingError("explicit material_id and terrain navigation_group required")
    try:
        frozen = json.loads(input_path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise Terrain3UVBindingError("frozen project JSON malformed") from exc
    if not isinstance(frozen, dict):
        raise Terrain3UVBindingError("frozen project must be a JSON object")
    materials = frozen.get("materials")
    if not isinstance(materials, dict) or material_id not in materials:
        raise Terrain3UVBindingError("explicit material_id does not exist in frozen project")
    target = materials[material_id]
    if not isinstance(target, dict) or target.get("kind") != "terrain_pbr_3uv_v1":
        raise Terrain3UVBindingError("selected material is not the retained terrain_pbr_3uv_v1")
    try:
        source = frozen_import.convert_project(
            frozen, source_root=input_path.resolve().parent,
            terrain_navigation_group=navigation_group.strip())
    except (frozen_import.ImportError, OSError, ValueError) as exc:
        raise Terrain3UVBindingError(f"frozen R82 import blocked: {exc}") from exc
    affected = [asset for asset in source["assets"] if asset.get("material_id") == material_id
                and asset.get("material_mode") == "terrain_pbr_3uv_v1"]
    if not affected:
        raise Terrain3UVBindingError("selected R82 terrain 3UV material is not used by an authored terrain asset")

    # Source isolation: the derived project must never live inside the frozen
    # owner's directory, nor inside the verified Terrain3D source archive.
    dst = Path(output_dir)
    resolved_dst = dst.resolve()
    if (_inside(resolved_dst, input_path.resolve().parent)
            or _inside(resolved_dst, Path(paint_manifest).resolve().parent)
            or dst.is_symlink() or (dst.exists() and (not dst.is_dir() or any(dst.iterdir())))):
        raise Terrain3UVBindingError("derived output must be a new/empty separate directory")

    # Compile only after the known material and source importer passed preflight.
    # The underlying K37 compiler verifies raw K22 image hashes before writing.
    derived = dst / "DerivedDDS"
    receipts = compile_verified_palette(paint_manifest, derived, palette_ids=[palette_id])
    channels = {r["source_channel"]: r for r in receipts["files"]}
    if set(channels) != {"albedo", "normal"}:
        raise Terrain3UVBindingError("verified palette must provide albedo and normal DDS")
    for asset in affected:
        for channel in ("albedo", "normal"):
            asset[channel + "_path"] = str((derived / channels[channel]["dds_file"]).resolve())

    source_path = dst / "DerivedMapSource.json"
    source_path.write_text(json.dumps(source, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    build = map_bridge.run_build(SimpleNamespace(
        source=source_path, backend=Path(__file__).resolve().parent,
        output=dst / "Build", game_root=None, native_cache_v2=None, heigen_dir=None))
    if build.get("status") != "PASS":
        raise Terrain3UVBindingError("retained R82 fullmap builder did not pass")
    if _sha(input_path.read_bytes()) != frozen_sha_at_start:
        raise Terrain3UVBindingError("frozen R82 source changed during derived build; receipt refused")

    report = {
        "schema": SCHEMA,
        "status": NOT_PARITY,
        "source_frozen_project_sha256": frozen_sha_at_start,
        "source_paint_manifest_sha256": receipts["source_paint_manifest_sha256"],
        "selected_existing_material_id": material_id,
        "selected_terrain3d_palette_id": palette_id,
        "affected_assets": [asset["asset_id"] for asset in affected],
        "derived_source_sha256": _sha(source_path.read_bytes()),
        "derived_dds": receipts["files"],
        "retained_r82_build": {
            "map_family": build["map_family"],
            "workspace_sha256": build["workspace_sha256"],
            "canonical_project_sha256": build["canonical_project_sha256"],
            "source_texture_build": build["source_texture_build"],
        },
        "not_proven": [
            "NO_TERRAIN3D_CONTROL_OR_12_SLOT_WEIGHT_TRANSLATION",
            "NO_NATIVE_EDF6_MATERIAL_ID_IDENTITY",
            "NO_UV0_UV1_UV2_OR_G_MASS_COORDINATE_EQUIVALENCE",
            "NO_RMO_OCCLUSION_DIRT_OR_NORMAL_SHADER_PARITY",
            "NO_EDF6_RUNTIME_OR_WINDOWS_GUI_QUALIFICATION",
        ],
    }
    (dst / "K38_BINDING_RECEIPT.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paint_manifest", type=Path)
    parser.add_argument("frozen_r82_project_json", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--palette-id", type=int, required=True)
    parser.add_argument("--material-id", required=True)
    parser.add_argument("--navigation-group", required=True)
    args = parser.parse_args()
    try:
        result = bind_and_build(args.paint_manifest, args.frozen_r82_project_json,
                                args.output_dir, palette_id=args.palette_id,
                                material_id=args.material_id,
                                navigation_group=args.navigation_group)
    except (OSError, ValueError, PaletteDDSBridgeError, map_bridge.BridgeError) as exc:
        parser.exit(2, f"BLOCKED: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
