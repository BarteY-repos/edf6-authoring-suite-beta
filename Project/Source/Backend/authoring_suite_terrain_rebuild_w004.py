#!/usr/bin/env python3
"""K39 W-004: rebuild a changed, published Terrain3D map with retained R82 tools.

This authoring-only command does not rebind missions, publish Bundles, launch
Godot, or claim EDF6 gameplay parity. The output is a new build directory;
the previously issued MapRef and Bundle remain stale until explicitly updated.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

import authoring_suite_dependency_frontier as frontier
import authoring_suite_map_bridge as bridge
import authoring_suite_map_source_inputs_k50 as source_inputs
import authoring_suite_terrain3d_consumer_receipt as consumer

SCHEMA = "EDF6_TERRAIN_REBUILD_FRONTIER_K39_V1"
PROOF_NAME = "EDF6_TERRAIN_REBUILD_FRONTIER_K39.json"


class TerrainRebuildError(ValueError):
    pass


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_previous(path: Path, source_path: Path) -> dict:
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 2 * 1024 * 1024:
        raise TerrainRebuildError("previous K28 receipt missing or unsafe")
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise TerrainRebuildError("previous K28 receipt cannot be read") from exc
    if not isinstance(receipt, dict) or receipt.get("schema") != consumer.SCHEMA or (
            receipt.get("status") != "PASS_OFFLINE_R82_REBUILD"
            or receipt.get("qualification") != consumer.QUALIFICATION):
        raise TerrainRebuildError("previous receipt is not a K28 R82 rebuild proof")
    if Path(str(path) + ".pending").exists():
        raise TerrainRebuildError("previous K28 receipt is incomplete")
    if Path(receipt.get("map_source_path", "")).resolve() != source_path:
        raise TerrainRebuildError("previous receipt belongs to a different Map Source")
    previous_workspace = path.parent / "EDF6_MAP_TOOLS_WORKSPACE.json"
    if not previous_workspace.is_file() or previous_workspace.is_symlink() or (
            _digest(previous_workspace) != receipt.get("workspace_sha256")):
        raise TerrainRebuildError("previous Workspace no longer matches its K28 receipt")
    try:
        verified = consumer._workspace_module().validate_workspace_manifest(
            previous_workspace, verify_resources=True)
    except (OSError, ValueError, KeyError) as exc:
        raise TerrainRebuildError("previous retained R82 output no longer validates") from exc
    if (verified["project"]["id"] != receipt.get("project_id")
            or verified["project"]["map_family"] != receipt.get("map_family")):
        raise TerrainRebuildError("previous retained R82 Workspace identity drift")
    for role in consumer.REQUIRED_ROLES:
        rows = [{"path": row["path"], "sha256": row["sha256"]}
                for row in verified["build"]["resources"] if row["role"] == role]
        if not rows or rows != receipt.get("products", {}).get(role):
            raise TerrainRebuildError("previous R82 product registry drift: " + role)
    return receipt


def _snapshot(terrain: dict) -> dict:
    return {
        "geometry_sha256": terrain["render_sha256"],
        "nav_source_sha256": terrain["nav_sha256"],
        "paint_manifest_sha256": terrain["paint_manifest_sha256"] or None,
    }


def _impact(previous: list[dict], current: list[dict]) -> dict:
    old = {row["asset_id"]: row for row in previous}
    new = {row["asset_id"]: row for row in current}
    if not old or set(old) != set(new):
        raise TerrainRebuildError("bounded K39 rebuild requires the same K27 Terrain3D assets")
    changed: list[str] = []
    affected: set[str] = set()
    assets: list[dict] = []
    for aid in sorted(old):
        plan = frontier.plan_dirty_frontier(_snapshot(old[aid]), _snapshot(new[aid]))
        if not plan["source_changes"]:
            continue
        assets.append({"asset_id": aid, "source_changes": plan["source_changes"]})
        changed.extend(plan["source_changes"])
        affected.update(plan["dirty_products"])
        if "paint_manifest_sha256" in plan["source_changes"]:
            # A Paint manifest also owns raw Terrain3D CONTROL maps. A changed
            # control/holes mask can change collision and navigation even when
            # the rendered OBJ bytes have not changed. K26's paint-only planner
            # cannot prove which subrecord changed: conservatively rebuild ALL.
            affected.update(frontier.ORDER)
    if not assets:
        raise TerrainRebuildError("no K27-published Terrain3D revision changed; rebuild not required")
    return {
        "assets": assets,
        "source_changes": [key for key in frontier.SOURCE_KEYS if key in changed],
        "dirty_products": [item for item in frontier.ORDER if item in affected],
        "control_policy": "PAINT_MANIFEST_CHANGE_REBUILDS_ALL__CONTROL_HOLES_NOT_SEPARATELY_PROVEN",
        "requires_mission_map_ref_refresh": True,
        "requires_bundle_rebind": True,
    }


def rebuild(source_path: Path, previous_receipt: Path, output: Path, backend: Path,
            game_root: Path | None = None, native_cache_v2: Path | None = None) -> dict:
    if any(source_inputs._has_symlink_component(Path(path)) for path in (
            source_path, previous_receipt, output)):
        raise TerrainRebuildError("symlink/junction source, K28 receipt or output is unsupported")
    source_path = Path(source_path).resolve(strict=True)
    previous_receipt = Path(previous_receipt).resolve(strict=True)
    output = Path(output).absolute()
    backend = Path(backend).resolve(strict=True)
    if output.exists() or output.is_symlink() or source_path.parent in output.parents or (
            previous_receipt.parent in output.parents or output == previous_receipt.parent):
        raise TerrainRebuildError("fresh output must not exist or overlap source/previous build")
    if not (backend / "edf6_map_tools").is_dir():
        raise TerrainRebuildError("retained R82 backend is missing")
    if any(path.is_symlink() for path in (source_path, previous_receipt, output.parent)):
        raise TerrainRebuildError("symlink source, previous receipt, or output parent is unsupported")

    old = _load_previous(previous_receipt, source_path)
    old_receipt_hash = _digest(previous_receipt)
    old_workspace_hash = old["workspace_sha256"]
    source = bridge.load_source(source_path)  # full K27/geometry/NAV/paint gate
    if source["project"]["id"] != old["project_id"] or (
            source["project"]["map_family"] != old["map_family"]):
        raise TerrainRebuildError("Map Source identity changed; use explicit migration")
    current = consumer._k27_sources(source, source_path)
    impact = _impact(old["terrain_assets"], current)
    source_hash = _digest(source_path)
    if source_hash == old["map_source_sha256"]:
        raise TerrainRebuildError("source JSON did not advance after Terrain3D publication")

    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".edf6_k39_rebuild_", dir=output.parent))
    staging_info = staging.lstat()
    staging_owner = (staging_info.st_dev, staging_info.st_ino)
    try:
        args = argparse.Namespace(source=source_path, backend=backend, output=staging,
                                  game_root=game_root, native_cache_v2=native_cache_v2,
                                  heigen_dir=None)
        result = bridge.run_build(args)  # original R82 writer and Workspace V1
        new_receipt = staging / consumer.FILENAME
        proven = consumer.verify_receipt(new_receipt)
        if result.get("status") != "PASS" or proven["terrain_assets"] != current:
            raise TerrainRebuildError("retained R82 build did not prove this Terrain3D publication")
        if proven["project_id"] != old["project_id"] or (
                proven["map_family"] != old["map_family"]):
            raise TerrainRebuildError("derived R82 Workspace identity drift")
        if _digest(source_path) != source_hash or _digest(previous_receipt) != old_receipt_hash or (
                _digest(previous_receipt.parent / "EDF6_MAP_TOOLS_WORKSPACE.json") != old_workspace_hash):
            raise TerrainRebuildError("source or previous consumer changed during rebuild")
        proof = {
            "schema": SCHEMA,
            "status": "PASS_OFFLINE_R82_REBUILT__MISSION_BUNDLE_REBIND_PENDING",
            "qualification": "SOURCE_AND_RETAINED_R82_BUILD_ONLY__GODOT_GUI_EDF6_NOT_RUN",
            "map_identity": {"project_id": old["project_id"], "map_family": old["map_family"]},
            "previous": {"consumer_receipt_sha256": old_receipt_hash,
                         "workspace_sha256": old_workspace_hash,
                         "map_source_sha256": old["map_source_sha256"]},
            "current": {"consumer_receipt_sha256": _digest(new_receipt),
                        "workspace_sha256": proven["workspace_sha256"],
                        "map_source_sha256": source_hash},
            "frontier": impact,
            "actual_r82_products": proven["products"],
            "mission_map_ref": "STALE_UNTIL_EXPLICIT_REFRESH",
            "bundle": "BLOCKED_UNTIL_EXPLICIT_REBIND_AND_VALIDATION",
        }
        (staging / PROOF_NAME).write_text(
            json.dumps(proof, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise TerrainRebuildError("fresh output was claimed while rebuilding")
        os.replace(staging, output)
        return proof
    finally:
        # A concurrent worker may reuse this name after our os.replace;
        # never delete a foreign directory just because its path matches.
        if not source_inputs._has_symlink_component(staging):
            try:
                current = staging.lstat()
            except FileNotFoundError:
                pass
            else:
                if (stat.S_ISDIR(current.st_mode) and current.st_ino > 0 and
                        (current.st_dev, current.st_ino) == staging_owner):
                    shutil.rmtree(staging)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="new, fully republished MapSource.json")
    parser.add_argument("previous_receipt", type=Path, help="K28 receipt for the same map before terrain edit")
    parser.add_argument("output", type=Path, help="NEW output directory; never previous build")
    parser.add_argument("--backend", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    try:
        result = rebuild(args.source, args.previous_receipt, args.output, args.backend)
    except (TerrainRebuildError, OSError, ValueError, bridge.BridgeError,
            consumer.ConsumerReceiptError) as exc:
        parser.exit(2, "K39 FAIL: " + str(exc) + "\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
