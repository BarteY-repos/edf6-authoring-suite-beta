#!/usr/bin/env python3
"""K50: source-owned input fingerprint for the retained Godot -> R82 map bridge.

The result is authoring-only provenance. It never changes a Map Source,
Workspace V1, runtime format, native asset cache, or R82 writer.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


SCHEMA = "EDF6_MAP_SOURCE_INPUTS_K50_V1"
_N2_NAV_SOURCE_REVISION = "terrain3d_physical_footprint_local_convex_v3"
_N2_MULTITILE_NAV_SOURCE_REVISION = "terrain3d_physical_footprint_local_convex_density_v5"
_N2_FMEP_SOURCE_REVISION = "planar_native_mass_leaf_partition_v1"
_MATERIAL = ("albedo_path", "normal_path", "packed_path",
             "occlusion_path", "dirt_path")
_WATER = ("bubble_source", "bubble_lod_source",
          "normal_source", "normal_lod_source")
_FMEP_ARRAYS = ("color_array", "color_lod_array",
                "normal_array", "normal_lod_array")
_SGOTT_FILES = ("globals.js", "package.json")
_SGOTT_DIRS = ("converters", "helpers", "node_modules")


class SourceInputError(ValueError):
    pass


def _has_symlink_component(path: Path) -> bool:
    """Reject symlink aliases and Windows junctions, including ancestors.

    Windows directory junctions are reparse points but not symlinks; leaving
    them out allows a source path alias to bypass the same ownership check.
    Older Python Path implementations do not expose is_junction().
    """
    for component in (path, *path.parents):
        if component.is_symlink():
            return True
        is_junction = getattr(component, "is_junction", None)
        if is_junction is not None and is_junction():
            return True
    return False


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(doc: dict, source: Path, *, output_root: Path | None = None) -> str:
    """Hash exactly the authored external files that the existing bridge reads.

    Companion .blend is intentionally excluded: the build consumes its
    published OBJ/FBX, not the editable DCC file itself. Terrain3D K27
    publications have their own receipt; K50 also covers ordinary authored
    inputs when a direct Bridge build includes K27 alongside other assets.
    A direct Bridge may pass its output_root to refuse publishing R82 files
    over any consumed authored input, reusing this exact source inventory.
    """
    root = source.parent
    inputs: list[dict] = []
    if output_root is not None and _has_symlink_component(output_root):
        raise SourceInputError("K50 symlinked build output root")
    protected_output = output_root.resolve() if output_root is not None else None

    def put(label: str, raw: str | None, *, required: bool = False) -> None:
        if not raw and not required:
            return
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
            raise SourceInputError(f"K50 missing/invalid source input: {label}")
        declared = Path(raw)
        candidate = declared if declared.is_absolute() else root / declared
        if _has_symlink_component(candidate):
            raise SourceInputError(f"K50 symlinked source input: {label}")
        try:
            resolved = candidate.resolve(strict=True)
            if not resolved.is_file():
                raise SourceInputError(f"K50 source input is not a file: {label}")
            if protected_output is not None and (
                    resolved == protected_output or protected_output in resolved.parents):
                raise SourceInputError(
                    f"K50 build output contains authored source input: {label}")
            digest = _sha(resolved)
        except (OSError, RuntimeError) as exc:
            raise SourceInputError(f"K50 missing/unreadable source input: {label}") from exc
        inputs.append({"field": label, "path": str(resolved), "sha256": digest})

    project = doc.get("project", {})
    # K69: the editor's Map Source .tscn is a build input as well as the
    # exported JSON and external meshes. Guard it only for new K69-authored
    # project records; legacy R82/Map Studio JSON remains source compatible.
    scene_path = project.get("authoring_scene_path")
    scene_sha = project.get("authoring_scene_sha256")
    if scene_path is not None or scene_sha is not None:
        if not isinstance(scene_path, str) or not scene_path.strip() or not isinstance(scene_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", scene_sha):
            raise SourceInputError("K69 Map Source scene owner/path/SHA is missing or malformed")
        declared = Path(scene_path)
        candidate = declared if declared.is_absolute() else root / declared
        if _has_symlink_component(candidate):
            raise SourceInputError("K69 Map Source scene is symlinked")
        try:
            current_sha = _sha(candidate.resolve(strict=True))
        except (OSError, RuntimeError) as exc:
            raise SourceInputError("K69 saved Map Source scene is missing/unreadable") from exc
        if current_sha != scene_sha:
            raise SourceInputError("K69 saved Map Source scene changed after JSON export; export and build again")
        put("project.authoring_scene_path", scene_path, required=True)
    if project.get("weather_mode") == "source_profile":
        for field in ("weather_profile_json", "weather_local_rmpa_json",
                      "weather_resource_rab"):
            put("project." + field, project.get(field), required=True)
    nav = project.get("fresh_navmesh") or {}
    if isinstance(nav, dict) and nav.get("enabled") and nav.get("source_path"):
        put("project.fresh_navmesh.source_path", nav["source_path"], required=True)

    for i, asset in enumerate(doc.get("assets", [])):
        prefix = f"assets[{i}]"
        put(prefix + ".source_mesh_path", asset.get("source_mesh_path"), required=True)
        if asset.get("collision_mode") == "source_mesh":
            put(prefix + ".collision_mesh_path", asset.get("collision_mesh_path"), required=True)
        put(prefix + ".navigation_mesh_path", asset.get("navigation_mesh_path"))
        for field in _MATERIAL:
            put(prefix + "." + field, asset.get(field))
        bindings = asset.get("material_bindings") or {}
        for slot, row in sorted(bindings.items()):
            for field in _MATERIAL[:3]:
                put(prefix + f".material_bindings[{slot!r}]." + field,
                    row.get(field), required=True)
        lod = asset.get("manual_lod")
        if isinstance(lod, dict):
            put(prefix + ".manual_lod.source_mesh_path",
                lod.get("source_mesh_path"), required=True)
        destruction = asset.get("destructible")
        if isinstance(destruction, dict):
            put(prefix + ".destructible.destroyed_mesh_path",
                destruction.get("destroyed_mesh_path"), required=True)
        water = asset.get("water") or asset.get("water_surface_r51")
        if isinstance(water, dict):
            for field in _WATER:
                put(prefix + ".water." + field, water.get(field), required=True)
        if asset.get("experimental_fmep"):
            if asset.get("fmep_resource_mode") == "RAB":
                put(prefix + ".fmep_resource_rab", asset.get("fmep_resource_rab"),
                    required=True)
            else:
                arrays = asset.get("fmep_projected_arrays") or {}
                for field in _FMEP_ARRAYS:
                    put(prefix + ".fmep_projected_arrays." + field,
                        arrays.get(field), required=True)
                put(prefix + ".fmep_paint_profile_json",
                    asset.get("fmep_paint_profile_json"))

    # Editable Bforartists companions are intentionally not hashed: changes
    # to an unpublished .blend must not stale an otherwise current R82 head.
    # But a direct build must never point its output into a directory holding
    # that source-owned editable original. Check only output ownership here;
    # do not append companions to the fingerprint's input list.
    if protected_output is not None:
        for i, asset in enumerate(doc.get("assets", [])):
            companion = asset.get("companion_blend_path")
            if not isinstance(companion, str) or not companion.strip():
                continue
            declared = Path(companion)
            candidate = declared if declared.is_absolute() else root / declared
            try:
                resolved = candidate.resolve()
            except (OSError, RuntimeError) as exc:
                raise SourceInputError(
                    f"K50 cannot resolve editable companion owner: assets[{i}]") from exc
            if resolved == protected_output or protected_output in resolved.parents:
                raise SourceInputError(
                    f"K50 build output contains editable companion: assets[{i}]")

    if project.get("allow_experimental_fmep"):
        raw = project.get("fmep_sgott_path")
        if not isinstance(raw, str) or not raw.strip():
            raise SourceInputError("K50 missing project.fmep_sgott_path")
        declared = Path(raw)
        base = declared if declared.is_absolute() else root / declared
        if _has_symlink_component(base):
            raise SourceInputError("K50 symlinked project.fmep_sgott_path")
        try:
            base = base.resolve(strict=True)
        except OSError as exc:
            raise SourceInputError("K50 missing project.fmep_sgott_path") from exc
        directory_selected = base.is_dir()
        entry = base / "sgott.js" if directory_selected else base
        put("project.fmep_sgott_path", str(entry), required=True)
        # A linked sibling is not an absent dependency.  Skipping a linked
        # node_modules/converters tree would produce the same source digest
        # even while the dependency's bytes change underneath the build.
        for name in (*_SGOTT_FILES, *_SGOTT_DIRS):
            if (entry.parent / name).is_symlink():
                raise SourceInputError(f"K50 symlinked SGOTT dependency: {name}")
        siblings = (directory_selected or
                    any((entry.parent / f).is_file() for f in _SGOTT_FILES) or
                    any((entry.parent / d).is_dir() for d in _SGOTT_DIRS))
        if siblings:
            for name in _SGOTT_FILES:
                candidate = entry.parent / name
                if candidate.is_file():
                    put("project.sgott." + name, str(candidate))
            for name in _SGOTT_DIRS:
                directory = entry.parent / name
                if directory.is_dir():
                    for candidate in sorted(directory.rglob("*")):
                        if _has_symlink_component(candidate):
                            raise SourceInputError(f"K50 symlinked SGOTT dependency: {name}")
                        if candidate.is_file():
                            put("project.sgott." + candidate.relative_to(entry.parent).as_posix(),
                                str(candidate))

    payload = {"schema": SCHEMA, "files": inputs}
    if _N2_FMEP_SOURCE_REVISION is not None and any(
            asset.get("fmep_material_profile") == "engine_resident_planar_paint_v1"
            and asset.get("fmep_paint_profile_json") for asset in doc.get("assets", [])):
        payload["fmep_source_revision"] = _N2_FMEP_SOURCE_REVISION
    # Existing immutable heads must become stale when this derived geometry
    # contract changes even if the authored file bytes have not changed.
    # Keep explicit NAV override and ordinary source-only maps reproducible.
    if (isinstance(nav, dict) and nav.get("enabled") and not nav.get("source_path")
            and (project.get("allow_mixed_fmep_bundle") or project.get("allow_mixed_fmep_offline")
                 or any(asset.get("terrain3d_publication") for asset in doc.get("assets", [])))):
        revision = (_N2_MULTITILE_NAV_SOURCE_REVISION
                    if str(nav.get("mode", "SINGLE_TILE")).strip().upper() == "MULTI_TILE"
                    else _N2_NAV_SOURCE_REVISION)
        if revision is not None:
            payload["nav_source_revision"] = revision
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

