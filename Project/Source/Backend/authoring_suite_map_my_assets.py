#!/usr/bin/env python3
"""K47 / MAP-08: source-only cross-map My Assets transfer.

The transfer format is a directory containing capsule.json and hashed source
files. It is *not* an EDF6/R82 archive, an installed mod, or a native writer.
Import creates a NEW Map Source JSON and editable Godot .tscn; neither the
original map nor an existing scene is overwritten.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

from authoring_suite_map_source_to_tscn import ConversionError, convert_document, identifier
from authoring_suite_map_source_inputs_k50 import _has_symlink_component


CAPSULE_SCHEMA = "EDF6_MAP_MY_ASSET_CAPSULE_V1"
MAP_SCHEMA = "EDF6_AUTHORING_SUITE_MAP_SOURCE_POC_V1"
MAX_FILES = 64
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_CAPSULE_JSON_BYTES = 2 * 1024 * 1024
FILE_NAME = re.compile(r"files/[0-9]{3}_[a-z0-9_]+\.[a-z0-9]{1,8}\Z")


class MyAssetsError(ValueError):
    pass


def _owned_path(value, label):
    """Preserve path spelling while rejecting redirected parents and junctions.

    Resolving before this check would erase a symlink ancestor, and Windows
    NTFS junctions are not reported by Path.is_symlink(). Reuse the K50 gate.
    """
    path = Path(os.path.abspath(value))
    if _has_symlink_component(path):
        raise MyAssetsError(f"redirected {label} path is not portable: {path}")
    return path


def _exact(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise MyAssetsError(f"{label} must contain exactly {', '.join(sorted(keys))}")


def _json_file(path, *, limit=MAX_CAPSULE_JSON_BYTES):
    if not path.is_file() or path.stat().st_size > limit:
        raise MyAssetsError(f"missing/oversize JSON: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise MyAssetsError(f"invalid JSON: {path}: {error}") from error


def _source_document(path):
    document = _json_file(path, limit=24 * 1024 * 1024)
    if not isinstance(document, dict) or document.get("schema") != MAP_SCHEMA:
        raise MyAssetsError("expected the retained EDF6 Godot Map Source JSON")
    # Reuse the *existing* strict scene validator: no parallel format grammar.
    convert_document(document)
    return document


def _path_slots(asset):
    """Yield every external dependency, including nested R51/R60/FMEP/PBR."""
    for key in ("source_mesh_path", "collision_mesh_path", "navigation_mesh_path",
                "companion_blend_path", "albedo_path", "normal_path", "packed_path",
                "occlusion_path", "dirt_path", "fmep_resource_rab", "fmep_paint_profile_json"):
        if key in asset and asset[key]:
            yield (key,), asset[key]
    for group, fields in (
        ("water", ("bubble_source", "bubble_lod_source", "normal_source", "normal_lod_source")),
        ("manual_lod", ("source_mesh_path",)),
        ("destructible", ("destroyed_mesh_path",)),
        ("fmep_projected_arrays", ("color_array", "color_lod_array", "normal_array", "normal_lod_array")),
    ):
        if group in asset:
            for key in fields:
                if asset[group].get(key):
                    yield (group, key), asset[group][key]
    for slot, binding in sorted(asset.get("material_bindings", {}).items()):
        for key in ("albedo_path", "normal_path", "packed_path"):
            if binding.get(key):
                yield ("material_bindings", slot, key), binding[key]


def _assign(obj, keys, value):
    for key in keys[:-1]:
        obj = obj[key]
    obj[keys[-1]] = value


def _read_hash(path):
    h = hashlib.sha256()
    count = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            count += len(chunk)
            if count > MAX_FILE_BYTES:
                raise MyAssetsError(f"source file exceeds 512 MiB cap: {path}")
            h.update(chunk)
    return h.hexdigest(), count


def _source_path(value, base):
    if not isinstance(value, str) or not value.strip() or "\x00" in value or value.startswith(("res://", "user://")):
        raise MyAssetsError(f"dependency must be a local file path: {value!r}")
    path = Path(value)
    path = path if path.is_absolute() else base / path
    # Reject symlinked source files and parents; no opaque dereferencing.
    absolute = Path(os.path.abspath(path))
    if _has_symlink_component(absolute):
        raise MyAssetsError(f"symlinked dependency is not portable: {absolute}")
    if not absolute.is_file():
        raise MyAssetsError(f"missing dependency: {absolute}")
    return absolute


def export_capsule(source_json: Path, asset_id: str, capsule_dir: Path):
    source_json = _owned_path(source_json, "source Map Source")
    capsule_dir = _owned_path(capsule_dir, "capsule destination")
    identifier(asset_id, "asset_id")
    if capsule_dir.exists():
        raise MyAssetsError("capsule destination already exists; no overwrite")
    source = _source_document(source_json)
    matches = [a for a in source["assets"] if a["asset_id"].casefold() == asset_id.casefold()]
    if len(matches) != 1:
        raise MyAssetsError("asset_id missing or ambiguous in source Map Source")
    asset = copy.deepcopy(matches[0])
    if "terrain3d_publication" in asset:
        raise MyAssetsError("published Terrain3D receipt is map-specific: publish the reusable source mesh without a receipt first")
    files = []
    selected = {}
    total = 0
    for keys, value in _path_slots(asset):
        original = _source_path(value, source_json.parent)
        if original not in selected:
            if len(files) >= MAX_FILES:
                raise MyAssetsError("capsule exceeds dependency count limit")
            sha, size = _read_hash(original)
            total += size
            if total > MAX_TOTAL_BYTES:
                raise MyAssetsError("capsule exceeds 2 GiB aggregate cap")
            suffix = original.suffix.lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
                raise MyAssetsError(f"unsafe dependency extension: {original}")
            label = "_".join(re.sub(r"[^a-z0-9_]", "_", x.lower())[:32] for x in keys)
            rel = f"files/{len(files):03d}_{label}{suffix}"
            files.append({"path": rel, "sha256": sha, "bytes": size})
            selected[original] = rel
        _assign(asset, keys, selected[original])
    if not files or not any(keys == ("source_mesh_path",) for keys, _ in _path_slots(asset)):
        raise MyAssetsError("a reusable asset must include source_mesh_path")
    capsule = {"schema": CAPSULE_SCHEMA, "origin": {"map_family": source["project"]["map_family"], "asset_id": matches[0]["asset_id"]}, "asset": asset, "files": files}
    # All preflight checks occur before the destination becomes visible.
    capsule_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".my_assets_export_", dir=capsule_dir.parent) as staging:
        stage = Path(staging)
        (stage / "files").mkdir()
        for original, rel in selected.items():
            shutil.copyfile(original, stage / rel)
            sha, size = _read_hash(stage / rel)
            row = next(f for f in files if f["path"] == rel)
            if (sha, size) != (row["sha256"], row["bytes"]):
                raise MyAssetsError(f"dependency changed during capsule export: {original}")
        (stage / "capsule.json").write_text(json.dumps(capsule, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        if capsule_dir.exists():
            raise MyAssetsError("capsule destination appeared during export")
        stage.rename(capsule_dir)
    return {"status": "PASS", "capsule": str(capsule_dir / "capsule.json"), "asset_id": matches[0]["asset_id"], "files": len(files)}


def _inspect_capsule(capsule_dir):
    capsule_dir = _owned_path(capsule_dir, "capsule")
    if capsule_dir.is_symlink() or not capsule_dir.is_dir() or (capsule_dir / "capsule.json").is_symlink():
        raise MyAssetsError("capsule directory must be a real directory")
    capsule = _json_file(capsule_dir / "capsule.json")
    _exact(capsule, ("schema", "origin", "asset", "files"), "capsule")
    if capsule["schema"] != CAPSULE_SCHEMA:
        raise MyAssetsError("unsupported My Assets capsule schema")
    _exact(capsule["origin"], ("map_family", "asset_id"), "origin")
    identifier(capsule["origin"]["asset_id"], "origin.asset_id")
    if not isinstance(capsule["origin"]["map_family"], str) or not capsule["origin"]["map_family"]:
        raise MyAssetsError("missing original map family")
    asset = capsule["asset"]
    if not isinstance(asset, dict) or asset.get("asset_id") != capsule["origin"]["asset_id"] or "terrain3d_publication" in asset:
        raise MyAssetsError("asset identity mismatch or map-specific terrain receipt")
    rows = capsule["files"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_FILES:
        raise MyAssetsError("invalid dependency manifest size")
    manifest = {}
    total = 0
    for row in rows:
        _exact(row, ("path", "sha256", "bytes"), "dependency")
        rel = row["path"]
        if not isinstance(rel, str) or not FILE_NAME.fullmatch(rel) or rel in manifest:
            raise MyAssetsError("invalid/duplicate dependency path")
        if not isinstance(row["sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", row["sha256"]):
            raise MyAssetsError("invalid dependency SHA-256")
        size = row["bytes"]
        if type(size) is not int or not 0 <= size <= MAX_FILE_BYTES:
            raise MyAssetsError("invalid dependency byte count")
        total += size
        if total > MAX_TOTAL_BYTES:
            raise MyAssetsError("capsule exceeds aggregate limit")
        dependency = capsule_dir / rel
        if _has_symlink_component(dependency) or not dependency.is_file():
            raise MyAssetsError("missing or symlinked capsule dependency")
        if _read_hash(dependency) != (row["sha256"], size):
            raise MyAssetsError(f"capsule dependency digest mismatch: {rel}")
        manifest[rel] = dependency
    slots = [path for _, path in _path_slots(asset)]
    if not slots or set(slots) != set(manifest):
        raise MyAssetsError("capsule dependency references do not match hashed manifest")
    return capsule, manifest


def _new_asset_id(target, asset, store_parent, requested):
    stem = identifier(requested or asset["asset_id"], "new_asset_id")
    occupied = {a["asset_id"].casefold() for a in target["assets"]}
    for n in range(1000):
        candidate = stem if n == 0 else f"{stem}_copy_{n:03d}"
        if candidate.casefold() not in occupied and not (store_parent / candidate).exists():
            return candidate
    raise MyAssetsError("cannot allocate collision-free asset ID")


def _rebase_identities(asset, target, new_id):
    asset["asset_id"] = new_id
    family = target["project"]["map_family"]
    existing_stems = {a.get(key, "") for a in target["assets"] for key in ("edf_stem", "fmep_stem")}
    def stem(prefix):
        for n in range(1000):
            candidate = prefix + hashlib.sha256(f"{family}|{new_id}|{n}".encode("utf-8")).hexdigest()[:10]
            if candidate not in existing_stems:
                existing_stems.add(candidate)
                return candidate
        raise MyAssetsError("cannot allocate collision-free runtime stem")
    if asset.get("edf_stem"):
        new_stem = stem("poc_s_")
        asset["edf_stem"] = new_stem
        if "manual_lod" in asset:
            asset["manual_lod"]["edf_stem"] = new_stem
    if asset.get("experimental_fmep"):
        asset["fmep_stem"] = stem("poc_f_")
    used = set()
    for row in target["assets"]:
        if row.get("material_id"):
            used.add(row["material_id"].casefold())
        for binding in row.get("material_bindings", {}).values():
            used.add(binding["material_id"].casefold())
    def material_id(base):
        base = re.sub(r"[^A-Za-z0-9_.-]", "_", base)
        for n in range(1000):
            candidate = base if n == 0 else f"{base}_{n:03d}"
            if candidate.casefold() not in used:
                used.add(candidate.casefold())
                return candidate
        raise MyAssetsError("cannot allocate collision-free material ID")
    if asset.get("material_mode") in ("standard_pbr_static_v1", "pbr_alpha_cutout_v1", "pbr_emissive_v1", "pbr_alpha_blend_v1", "glass_v1", "terrain_pbr_3uv_v1"):
        asset["material_id"] = material_id(f"{new_id}_material")
    if asset.get("material_bindings"):
        for slot, binding in sorted(asset["material_bindings"].items()):
            binding["material_id"] = material_id(f"{new_id}_{hashlib.sha256(slot.encode()).hexdigest()[:8]}_material")


def _prepare_import(capsule_dir, target_json, new_asset_id):
    target_json = _owned_path(target_json, "target Map Source")
    target = _source_document(target_json)
    if target.get("source_owner") != "Godot / EDF6 Authoring Suite":
        raise MyAssetsError("target must be a Godot-owned Map Source")
    capsule, manifest = _inspect_capsule(capsule_dir)
    store_parent = target_json.parent / "Source" / "MyAssets"
    new_id = _new_asset_id(target, capsule["asset"], store_parent, new_asset_id)
    destination = store_parent / new_id
    if destination.exists():
        raise MyAssetsError("My Assets destination already exists")
    asset = copy.deepcopy(capsule["asset"])
    _rebase_identities(asset, target, new_id)
    for keys, rel in _path_slots(asset):
        _assign(asset, keys, str(destination / Path(rel).name))
    target["assets"].append(asset)
    # Full parser validation blocks wrong water count, FMEP opt-in, PBR etc.
    scene_text = convert_document(target)
    return capsule, manifest, target, asset, destination, new_id, scene_text


def _stage_and_copy(manifest, capsule, destination, *, output_json=None, output_scene=None, json_text=None, scene_text=None):
    destination = _owned_path(destination, "My Assets destination")
    if output_json is not None:
        output_json = _owned_path(output_json, "output JSON")
    if output_scene is not None:
        output_scene = _owned_path(output_scene, "output scene")
    store_parent = destination.parent
    store_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".my_assets_import_", dir=store_parent) as staging:
        stage = Path(staging)
        for rel, original in manifest.items():
            dst = stage / Path(rel).name
            shutil.copyfile(original, dst)
            expected = next(row for row in capsule["files"] if row["path"] == rel)
            if _read_hash(dst) != (expected["sha256"], expected["bytes"]):
                raise MyAssetsError("dependency changed while staging import")
        if destination.exists() or (output_json and output_json.exists()) or (output_scene and output_scene.exists()):
            raise MyAssetsError("destination appeared during preflight")
        created = []
        destination_owned = False
        stage_info = stage.stat()
        owned_identity = (stage_info.st_dev, stage_info.st_ino)
        try:
            stage.rename(destination)
            destination_owned = True
            if output_json is not None:
                with output_json.open("x", encoding="utf-8") as output:
                    created.append(output_json)
                    output.write(json_text)
                with output_scene.open("x", encoding="utf-8") as output:
                    created.append(output_scene)
                    output.write(scene_text)
        except (OSError, ValueError):
            for path in created:
                path.unlink(missing_ok=True)
            # If rename failed because another process claimed this directory
            # after preflight, it belongs to that process, not to this import.
            if destination_owned:
                # The destination name can be claimed by another process
                # after rename but before a later output JSON/scene write.
                # Never recursively delete a foreign replacement on rollback.
                try:
                    current = destination.lstat()
                    if (current.st_ino != 0 and stat.S_ISDIR(current.st_mode)
                            and (current.st_dev, current.st_ino) == owned_identity
                            and not _has_symlink_component(destination)):
                        shutil.rmtree(destination)
                except OSError:
                    pass  # Preserve the original failure; do not delete uncertain ownership.
            raise


def import_capsule(capsule_dir: Path, target_json: Path, *, new_asset_id: str | None = None, output_json: Path | None = None):
    target_json = _owned_path(target_json, "target Map Source")
    capsule, manifest, target, asset, destination, new_id, scene_text = _prepare_import(capsule_dir, target_json, new_asset_id)
    output_json = _owned_path(output_json, "output JSON") if output_json else target_json.with_name(f"{target_json.stem}_with_{new_id}.json")
    output_scene = output_json.with_suffix(".tscn")
    if (output_json.suffix.lower() != ".json" or output_json == target_json or output_json.exists() or output_scene.exists()
            or output_json.parent != target_json.parent or output_scene == target_json):
        raise MyAssetsError("output JSON/scene must be unused sibling paths; never overwrite the input")
    json_text = json.dumps(target, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    _stage_and_copy(manifest, capsule, destination, output_json=output_json, output_scene=output_scene, json_text=json_text, scene_text=scene_text)
    return {"status": "PASS", "asset_id": new_id, "source_json": str(output_json), "godot_scene": str(output_scene), "source_files": len(manifest), "source_dir": str(destination)}


def import_into_active_scene(capsule_dir: Path, target_json: Path, *, new_asset_id: str | None = None):
    """Prepare audited source files; return only a definition for editor Undo/Redo.

    The editor owns insertion into its live EDF6MapProject3D; this helper never
    mutates an existing Map Source or creates an additional .tscn.
    """
    capsule, manifest, _target, asset, destination, new_id, _scene = _prepare_import(capsule_dir, target_json, new_asset_id)
    _stage_and_copy(manifest, capsule, destination)
    return {"status": "PASS", "asset_id": new_id, "source_files": len(manifest),
            "source_dir": str(destination), "asset": asset,
            "schema": "EDF6_MAP_MY_ASSETS_ACTIVE_IMPORT_RECEIPT_V1"}


def clone_unique_into_active_scene(source_json: Path, asset_id: str, *, new_asset_id: str | None = None):
    """Make a true source-isolated copy of an asset for one selected placement.

    Reuse K47's complete dependency inventory, source-size/SHA verification,
    collision-free ID and material/stem allocation, and atomic source staging.
    The Godot editor alone owns placement reassignment and Undo/Redo.
    """
    source_json = _owned_path(source_json, "source Map Source")
    source = _source_document(source_json)
    if source.get('source_owner') != 'Godot / EDF6 Authoring Suite':
        raise MyAssetsError('unique source copy requires a Godot-owned Map Source')
    identifier(asset_id, 'asset_id')
    matches = [a for a in source['assets'] if a['asset_id'].casefold() == asset_id.casefold()]
    if len(matches) != 1:
        raise MyAssetsError('asset_id is missing or ambiguous in active Map Source')
    original = matches[0]
    if 'terrain3d_publication' in original:
        raise MyAssetsError('published Terrain3D source is map-specific; detach/republish before making unique')
    store = source_json.parent / 'Source' / 'MyAssets'
    new_id = _new_asset_id(source, original, store, new_asset_id or (asset_id + '_unique'))
    destination = store / new_id
    asset = copy.deepcopy(original)
    _rebase_identities(asset, source, new_id)

    # A unique *asset* must not continue to edit the previous asset's OBJ,
    # companion .blend, material images, explicit collision/NAV, R51/R60,
    # named-FBX material slots or FMEP arrays through shared source paths.
    manifest = {}
    records = []
    source_files = {}
    total = 0
    for keys, value in _path_slots(asset):
        original_path = _source_path(value, source_json.parent)
        if original_path not in source_files:
            if len(records) >= MAX_FILES:
                raise MyAssetsError('unique asset exceeds dependency count limit')
            digest, size = _read_hash(original_path)
            total += size
            if total > MAX_TOTAL_BYTES:
                raise MyAssetsError('unique asset exceeds 2 GiB aggregate cap')
            suffix = original_path.suffix.lower()
            if not re.fullmatch(r'\.[a-z0-9]{1,8}', suffix):
                raise MyAssetsError(f'unsafe dependency extension: {original_path}')
            label = '_'.join(re.sub(r'[^a-z0-9_]', '_', key.lower())[:32] for key in keys)
            rel = f'files/{len(records):03d}_{label}{suffix}'
            manifest[rel] = original_path
            records.append({'path': rel, 'sha256': digest, 'bytes': size})
            source_files[original_path] = rel
        _assign(asset, keys, str(destination / Path(source_files[original_path]).name))
    if not manifest or not asset.get('source_mesh_path'):
        raise MyAssetsError('unique asset requires portable source_mesh_path')

    source['assets'].append(asset)
    # Run the retained complete Map Source validator before any copy. This
    # rejects unsupported second Water, inconsistent FMEP and material modes.
    try:
        convert_document(source)
    except ConversionError as error:
        raise MyAssetsError(str(error)) from error
    capsule = {'files': records}
    _stage_and_copy(manifest, capsule, destination)
    return {'status': 'PASS', 'schema': 'EDF6_MAP_MY_ASSETS_ACTIVE_CLONE_RECEIPT_V1',
            'source_asset_id': original['asset_id'], 'asset_id': new_id,
            'source_files': len(records), 'source_dir': str(destination), 'asset': asset}


def _write_cli_receipt(path, target_json, result):
    """Bounded single-writer handoff, read by the Godot editor after process exit."""
    if path is None:
        return
    path = _owned_path(path, "My Assets receipt")
    source_dir = _owned_path(target_json, "Map Source for receipt").parent
    if (path.parent != source_dir or not re.fullmatch(r"\.k48_my_assets_[a-f0-9]{16}\.json", path.name)
            or path.exists() or path.is_symlink()):
        raise MyAssetsError("receipt must be a new .k48_my_assets_<16hex>.json beside the active source")
    with path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, sort_keys=True, ensure_ascii=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def main(argv=None):
    parser = argparse.ArgumentParser(description="EDF6 Map Source My Assets, no native/EDF6 file writes")
    commands = parser.add_subparsers(dest="operation", required=True)
    exporter = commands.add_parser("export", help="package an existing custom Map Source asset")
    exporter.add_argument("source_json", type=Path)
    exporter.add_argument("asset_id")
    exporter.add_argument("capsule_dir", type=Path)
    exporter.add_argument("--receipt", type=Path, help="bounded editor completion receipt")
    importer = commands.add_parser("import", help="create new editable map source with imported asset")
    importer.add_argument("capsule_dir", type=Path)
    importer.add_argument("target_json", type=Path)
    importer.add_argument("--asset-id")
    importer.add_argument("--output-json", type=Path)
    importer.add_argument("--active-scene", action="store_true", help="prepare sources for live Godot Undo/Redo insertion")
    importer.add_argument("--receipt", type=Path, help="bounded editor completion receipt")
    cloner = commands.add_parser('clone', help='isolate all dependencies of an asset for one active placement')
    cloner.add_argument('source_json', type=Path)
    cloner.add_argument('asset_id')
    cloner.add_argument('--new-asset-id')
    cloner.add_argument('--receipt', type=Path, help='bounded editor completion receipt')
    args = parser.parse_args(argv)
    receipt_source = args.source_json if args.operation in ('export', 'clone') else args.target_json
    try:
        if args.operation == "export":
            result = export_capsule(args.source_json, args.asset_id, args.capsule_dir)
        elif args.operation == 'clone':
            result = clone_unique_into_active_scene(args.source_json, args.asset_id,
                                                    new_asset_id=args.new_asset_id)
        elif args.active_scene:
            if args.output_json is not None:
                raise MyAssetsError("--active-scene cannot also write a derived JSON/scene")
            result = import_into_active_scene(args.capsule_dir, args.target_json, new_asset_id=args.asset_id)
        else:
            result = import_capsule(args.capsule_dir, args.target_json, new_asset_id=args.asset_id, output_json=args.output_json)
        _write_cli_receipt(args.receipt, receipt_source, result)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except (OSError, ValueError) as error:
        failure = {"status": "FAIL", "error": str(error)}
        try:
            _write_cli_receipt(args.receipt, receipt_source, failure)
        except (OSError, ValueError):
            pass
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

