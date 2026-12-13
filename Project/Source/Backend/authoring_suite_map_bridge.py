#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path


SOURCE_SCHEMA = "EDF6_AUTHORING_SUITE_MAP_SOURCE_POC_V1"
RESULT_SCHEMA = "EDF6_AUTHORING_SUITE_MAP_BRIDGE_POC_R1_RESULT_V1"
PROFILES = {"parkbench", "eu_signal", "eu_dentei", "eu_hasigeta", "eu_roadsign", "eu_streetlight", "eu_hydrant"}
SCENE_SAFE_SOURCE_ID_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
GENERATED_BOX_MATERIAL_ID = "poc_box_material"
CUSTOM_GENERATED_MATERIAL_ID = "r2_generated_pbr_material"
GENERATED_BOX_OBJ = "Generated/poc_unit_box.obj"
AUTHORED_BOX_VARIANTS = {
    ("authored_terrain_box", "render_mesh"): ("poc_terrain_box_render", "terrain", "terrain"),
    ("authored_static_box", "render_mesh"): ("poc_static_box_render", "authored_static", "authored_static"),
}

def _project_scoped_stem(map_family: str, kind: str, collision_mode: str) -> str:
    prefix = "poc_t_" if kind == "authored_terrain_box" else "poc_s_"
    digest = hashlib.sha256(f"{map_family}|{kind}|{collision_mode}".encode("utf-8")).hexdigest()[:10]
    return prefix + digest

class BridgeError(RuntimeError):
    pass

def _reject_duplicate_json_keys(pairs):
    """Keep raw Map Source identity from being overwritten by JSON last-wins."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise BridgeError(f"duplicate JSON key {key!r} in authored Map Source")
        out[key] = value
    return out

def _reject_nonstandard_json_constant(token: str):
    """json.loads otherwise accepts the non-JSON NaN/Infinity extensions."""
    raise BridgeError(f"nonstandard JSON numeric token {token!r} in authored Map Source")

def _require_scene_safe_source_id(value: str, label: str) -> None:
    if not SCENE_SAFE_SOURCE_ID_RE.fullmatch(value):
        raise BridgeError(f"{label} must be a scene-safe identifier")

def _godot_source_basis_columns(euler_deg, scale):
    """Reuse the sibling Godot converter under isolated importlib callers too.

    K66 loads this file directly with -I, without Backend on sys.path. Resolve
    the existing converter by its exact sibling file only when a basis is used.
    """
    name = "_suite_source_basis_converter"
    converter = sys.modules.get(name)
    if converter is None:
        path = Path(__file__).resolve().with_name("authoring_suite_map_source_to_tscn.py")
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise BridgeError(f"Godot Map Source basis converter missing: {path}")
        converter = importlib.util.module_from_spec(spec)
        sys.modules[name] = converter
        spec.loader.exec_module(converter)
    return converter.godot_zyx_basis_columns(euler_deg, scale)

def _require_finite_json_numbers(document) -> None:
    """Also reject exponent overflow (1e309 -> inf) and in-memory nonfinite data."""
    pending = [document]
    while pending:
        value = pending.pop()
        if type(value) is float and not math.isfinite(value):
            raise BridgeError("non-finite JSON number in authored Map Source")
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)

WEATHER_SOURCE_FIELDS = ("weather_profile_json", "weather_local_rmpa_json", "weather_resource_rab")
BUILTIN_WEATHER_MODES = (
    "builtin_daylight_v1",
    "builtin_sunset_v1",
    "builtin_night_v1",
    "builtin_overcast_v1",
    "builtin_winter_v1",
    "builtin_cave_v1",
)
AUTHORED_WEATHER_PARAM_KEYS = {
    "base_preset", "scene_type", "sun_dir", "sun_color", "sky_color", "sky_tex_color",
    "fog_color", "fog_begin", "fog_end", "fog_curve", "brightness", "brightness_lerp",
    "tone_intensity", "far_clip_z", "wind", "halo_color", "halo_size", "sun_size",
    "sub_light_dir", "sub_light_color",
}


def _weather_source_spec(meta: dict) -> dict:
    """Map Source weather metadata -> retained R82 environment.weather contract."""
    mode = meta.get("weather_mode")
    if not isinstance(mode, str):
        raise BridgeError("project.weather_mode must be builtin_*_v1, authored_weather_v1, or source_profile")
    if mode in BUILTIN_WEATHER_MODES:
        # Godot refuses even explicitly present empty weather source fields.
        # A direct Build must not silently discard them.
        if any(key in meta for key in ("weather_profile", "weather_params", *WEATHER_SOURCE_FIELDS)):
            raise BridgeError("project weather source fields require weather_mode=source_profile")
        return {"mode": mode}
    if mode == "authored_weather_v1":
        if any(key in meta for key in ("weather_profile", *WEATHER_SOURCE_FIELDS)):
            raise BridgeError("project weather source fields require weather_mode=source_profile")
        params = meta.get("weather_params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise BridgeError("project.weather_params must be an object")
        extra = sorted(set(params) - AUTHORED_WEATHER_PARAM_KEYS)
        if extra:
            raise BridgeError(f"project.weather_params contains unsupported fields: {', '.join(extra)}")
        if "base_preset" in params and params["base_preset"] not in BUILTIN_WEATHER_MODES:
            raise BridgeError("project.weather_params.base_preset must be a built-in weather mode")
        for key, val in params.items():
            if key == "base_preset":
                continue
            if isinstance(val, list):
                if not val or any(not _is_num(x) for x in val):
                    raise BridgeError(f"project.weather_params.{key} must contain finite numbers")
            elif not _is_num(val):
                raise BridgeError(f"project.weather_params.{key} must be a finite number")
        return {"mode": "authored_weather_v1", "params": dict(params)}
    if mode != "source_profile":
        raise BridgeError("project.weather_mode must be builtin_*_v1, authored_weather_v1, or source_profile")
    profile = meta.get("weather_profile")
    if not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_]+", profile):
        raise BridgeError("project.weather_profile must contain only letters, digits and underscore")
    if profile != profile.lower():
        raise BridgeError("project.weather_profile must use canonical lowercase identity")
    out = {"mode": "source_profile", "profile": profile}
    for field, target in zip(WEATHER_SOURCE_FIELDS, ("profile_json", "local_rmpa_json", "resource_rab")):
        value = meta.get(field)
        _validate_path_text(value, f"project.{field}")
        if value != value.strip():
            raise BridgeError(f"project.{field} must not have surrounding whitespace")
        expected = ".rab" if field == "weather_resource_rab" else ".json"
        if Path(value).suffix.lower() != expected:
            raise BridgeError(f"project.{field} must be a {expected} path")
        out[target] = value
    return out

def _validate_source_r1_doc(doc: dict) -> dict:
    _require_finite_json_numbers(doc)
    if not isinstance(doc, dict):
        raise BridgeError("map source JSON root must be an object")
    if doc.get("schema") != SOURCE_SCHEMA:
        raise BridgeError(f"unsupported map source schema: {doc.get('schema')!r}")
    if doc.get("axis") != "Y_UP" or doc.get("units") != "metres":
        raise BridgeError("POC Map Source must use Y_UP/metres")
    project = doc.get("project")
    if not isinstance(project, dict):
        raise BridgeError("map source project must be an object")
    _require_known_source_fields(
        project,
        {"id", "display_name", "map_family", "weather_mode", "weather_profile", "weather_params",
         *WEATHER_SOURCE_FIELDS, "playable_bounds", "fresh_navmesh",
         "allow_experimental_fmep", "fmep_sgott_path", "allow_mixed_fmep_offline",
         "allow_mixed_fmep_bundle",
         "allow_experimental_native_grass", "authoring_scene_path",
         "authoring_scene_sha256"},
        "project",
    )
    # K69/K50 treats the saved Godot scene and its exact digest as one
    # source-owner pin. An explicit null or half-pair must not turn off that
    # protection at Validate while a later Build silently ignores the scene.
    scene_fields = {"authoring_scene_path", "authoring_scene_sha256"}
    if scene_fields & project.keys():
        if doc.get("source_owner") != "Godot / EDF6 Authoring Suite":
            raise BridgeError("project.authoring_scene_path/SHA requires Godot source_owner")
        _validate_path_text(project.get("authoring_scene_path"), "project.authoring_scene_path")
        scene_sha = project.get("authoring_scene_sha256")
        if not isinstance(scene_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", scene_sha):
            raise BridgeError("project.authoring_scene_sha256 must be a lowercase SHA-256 digest")
    for key in ("id", "display_name", "map_family"):
        if not isinstance(project.get(key), str) or not project[key].strip():
            raise BridgeError(f"map source project.{key} is required")
    if "\x00" in project["display_name"]:
        raise BridgeError("project.display_name cannot contain NUL")
    if project["map_family"] != project["map_family"].strip() or project["map_family"] != project["map_family"].upper():
        raise BridgeError("project.map_family must be canonical uppercase without surrounding whitespace")
    # The map family becomes the basename of native MAC/MAD/RAB/FMB products.
    # Uppercase alone permits path traversal, Windows separators, drive colons
    # and NUL bytes. Keep this source identity a portable EDF resource stem.
    if not re.fullmatch(r"[A-Z0-9_]+", project["map_family"]):
        raise BridgeError("project.map_family must contain only uppercase ASCII letters, digits and underscore")
    if project["id"] != project["id"].strip():
        raise BridgeError("map source project.id must be a canonical identifier without surrounding whitespace")
    _require_scene_safe_source_id(project["id"], "map source project.id")
    _weather_source_spec(project)
    bounds = project.get("playable_bounds")
    if not isinstance(bounds, dict):
        raise BridgeError("map source project.playable_bounds is required")
    _require_known_source_fields(
        bounds, {"center_xz", "half_extents_xz", "vertical_center", "vertical_half_extent"},
        "project.playable_bounds",
    )
    for key in ("center_xz", "half_extents_xz"):
        values = bounds.get(key)
        if not isinstance(values, list) or len(values) != 2 or any(not _is_num(x) for x in values):
            raise BridgeError(f"project.playable_bounds.{key} must contain two finite numbers")
    if any(float(x) <= 0.0 for x in bounds["half_extents_xz"]):
        raise BridgeError("project.playable_bounds.half_extents_xz must be positive")
    for key in ("vertical_center", "vertical_half_extent"):
        value = bounds.get(key)
        if not _is_num(value):
            raise BridgeError(f"project.playable_bounds.{key} must be a finite number")
    if float(bounds["vertical_half_extent"]) <= 0.0:
        raise BridgeError("project.playable_bounds.vertical_half_extent must be positive")
    objects = doc.get("objects")
    if not isinstance(objects, list) or not objects:
        raise BridgeError("POC R1 requires at least one map object")
    seen = set()
    for i, row in enumerate(objects):
        if not isinstance(row, dict):
            raise BridgeError(f"objects[{i}] must be an object")
        # R1 native-prop primitives and R2 authored meshes share the same
        # source object namespace. Preserve their supported union, but never
        # silently drop a new field before the R82 build.
        _require_known_source_fields(
            row,
            {"instance_id", "object_name", "kind", "asset_id", "position",
             "rotation_deg", "scale", "navigation_group", "basis",
             "profile_key", "collision_mode"},
            f"objects[{i}]",
        )
        if not isinstance(row.get("instance_id"), str):
            raise BridgeError(f"objects[{i}].instance_id must be a string")
        iid = row["instance_id"].strip()
        if iid != row["instance_id"]:
            raise BridgeError(f"objects[{i}].instance_id must be a canonical identifier without surrounding whitespace")
        if not iid or iid.casefold() in seen:
            raise BridgeError(f"objects[{i}] has empty/duplicate instance_id")
        _require_scene_safe_source_id(iid, f"objects[{i}].instance_id")
        if "object_name" in row:
            name = row["object_name"]
            if (not isinstance(name, str) or not name.strip() or name != name.strip()
                    or name in {".", ".."} or any(c in name for c in '/="%\\')
                    or "\x00" in name):
                raise BridgeError(f"objects[{i}].object_name must be a safe direct Godot child name")
            if doc.get("source_owner") == "Bforartists frozen Map project import" and name != iid:
                raise BridgeError(f"objects[{i}].object_name must match instance_id for frozen importer output")
        seen.add(iid.casefold())
        kind = row.get("kind")
        if not isinstance(kind, str) or kind not in {"native_prop_v2", "authored_terrain_box", "authored_static_box"}:
            raise BridgeError(f"objects[{i}] unsupported POC kind: {kind!r}")
        if kind == "native_prop_v2" and (not isinstance(row.get("profile_key"), str) or (row["profile_key"] not in PROFILES and not re.fullmatch(r"t1_[0-9]+_[a-f0-9]+", row["profile_key"]))):
            raise BridgeError(f"objects[{i}] unsupported Native-Reuse V2 profile: {row.get('profile_key')!r}")
        if kind != "native_prop_v2":
            collision_mode = str(row.get("collision_mode", "")).strip().lower()
            if collision_mode != "render_mesh":
                raise BridgeError(f"objects[{i}].collision_mode must be render_mesh for the frozen v0.2 authored path")
            if kind == "authored_terrain_box":
                navigation_group = row.get("navigation_group")
                if not isinstance(navigation_group, str) or not navigation_group.strip() or "\x00" in navigation_group:
                    raise BridgeError(f"objects[{i}].navigation_group is required for authored terrain")
                if navigation_group != navigation_group.strip():
                    raise BridgeError(f"objects[{i}].navigation_group must be canonical without surrounding whitespace")
        for key in ("position", "rotation_deg", "scale"):
            values = row.get(key, [1.0, 1.0, 1.0] if key == "scale" else None)
            if not isinstance(values, list) or len(values) != 3 or any(not _is_num(x) for x in values):
                raise BridgeError(f"objects[{i}].{key} must contain three finite numbers")
            if key == "scale" and any(float(x) <= 0.0 for x in values):
                raise BridgeError(f"objects[{i}].scale components must be positive")
        if kind == "native_prop_v2" and any(abs(float(x) - 1.0) > 1e-6 for x in row.get("scale", [1.0, 1.0, 1.0])):
            raise BridgeError(f"objects[{i}] Native-Reuse V2 scale must remain [1,1,1]")
    return doc

def _load_source_r1(path: Path) -> dict:
    try: doc = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_reject_duplicate_json_keys,
                          parse_constant=_reject_nonstandard_json_constant)
    except Exception as e: raise BridgeError(f"map source JSON could not be read: {e}") from e
    return _validate_source_r1_doc(doc)

def load_map_modules(map_tools_root: Path):
    map_tools_root = map_tools_root.resolve()
    if not (map_tools_root / "project_model.py").is_file():
        raise BridgeError(f"not an exact Map Tools root: {map_tools_root}")
    pkg = map_tools_root.name
    # Do not import the Blender add-on package __init__.py: it imports bpy.
    # Treat the folder as a namespace package so backend/contract modules can use
    # their existing relative imports without any Bforartists runtime dependency.
    if pkg not in sys.modules:
        namespace = types.ModuleType(pkg)
        namespace.__path__ = [str(map_tools_root)]
        namespace.__package__ = pkg
        sys.modules[pkg] = namespace
    pm = importlib.import_module(f"{pkg}.project_model")
    source_binding = importlib.import_module(f"{pkg}.native_source_binding")
    workspace = importlib.import_module(f"{pkg}.workspace_manifest")
    return pm, source_binding, workspace

def _unit_cube_obj() -> str:
    # One-metre closed box centered at origin. Instance scale is authored in Godot
    # and baked by the existing static_mdb_v1 path, so one canonical source mesh
    # serves all POC Terrain Box placements.
    return """# EDF6 Authoring Suite POC generated terrain primitive
o POC_Terrain_Box
v -0.5 -0.5 -0.5
v 0.5 -0.5 -0.5
v 0.5 0.5 -0.5
v -0.5 0.5 -0.5
v -0.5 -0.5 0.5
v 0.5 -0.5 0.5
v 0.5 0.5 0.5
v -0.5 0.5 0.5
f 1 3 2
f 1 4 3
f 5 6 7
f 5 7 8
f 1 2 6
f 1 6 5
f 4 8 7
f 4 7 3
f 1 5 8
f 1 8 4
f 2 3 7
f 2 7 6
"""

def write_generated_sources(project_root: Path, map_tools_root: Path) -> dict:
    generated = project_root / "Generated"
    generated.mkdir(parents=True, exist_ok=True)
    obj = generated / "poc_unit_box.obj"
    obj.write_text(_unit_cube_obj(), encoding="utf-8", newline="\n")
    pkg = map_tools_root.resolve().name
    smoke = importlib.import_module(f"{pkg}.smoke_fixture")
    textures = {
        "albedo": (generated / "poc-box-df.dds", (104, 92, 70)),
        "normal": (generated / "poc-box-nm.dds", (128, 128, 255)),
        "packed": (generated / "poc-box-rmo.dds", (204, 0, 255)),
    }
    for _key, (path, rgb) in textures.items():
        path.write_bytes(smoke.make_solid_dxt1_dds(64, 64, rgb))
    texture_dir = project_root / "Textures"
    texture_dir.mkdir(parents=True, exist_ok=True)
    for path, _rgb in textures.values():
        shutil.copy2(path, texture_dir / path.name)
    return {"obj": obj, **{k: v[0] for k, v in textures.items()}}

def _build_project_doc_r1(source: dict, pm, *, game_root: Path | None = None, cache_root: Path | None = None, native_cache_v2: Path | None = None) -> tuple[dict, dict]:
    meta = source["project"]
    project = pm.base_project(meta["id"], meta["display_name"], False, meta["map_family"])
    # Keep legacy project.weather at the canonical compatibility value, but use the
    # normal source-owned shipping path explicitly. This mirrors current Map Studio
    # BUILTIN_DAYLIGHT rather than the donor-dependent frozen Fine compatibility path.
    project["project"]["weather"] = "fine"
    project["environment"] = {"weather": _weather_source_spec(meta)}
    bounds = meta["playable_bounds"]
    project["build"]["runtime_move_limit"] = {
        "mode": "authored_scene_bounds_v1",
        "center_xz": [float(x) for x in bounds["center_xz"]],
        "half_extents_xz": [float(x) for x in bounds["half_extents_xz"]],
        "vertical_center": float(bounds["vertical_center"]),
        "vertical_half_extent": float(bounds["vertical_half_extent"]),
        "margin": 0.0,
    }
    if game_root is not None:
        if cache_root is None:
            raise BridgeError("cache_root is required with game_root")
        _pm, source_binding, _workspace = load_map_modules(Path(pm.__file__).resolve().parent)
        binding = source_binding.installation_binding_cached(game_root.resolve(), cache_root.resolve())
        project["edf6_source"] = binding
        os.environ["EDF6_GAME_DIR"] = str(game_root.resolve())
        os.environ["EDF6_MAPTOOLS_CACHE_DIR"] = str(cache_root.resolve())
    if native_cache_v2 is not None:
        manifest = native_cache_v2 / "NATIVE_PROP_CACHE_V2.json"
        if not manifest.is_file():
            raise BridgeError(f"Native-Reuse V2 cache is missing: {manifest}")
        project["build"]["native_reuse_v2"] = {"cache_dir": str(native_cache_v2.resolve())}

    seen_profiles = set()
    semantic = []
    authored_assets_added = set()
    material_added = False
    for row in source["objects"]:
        kind = row["kind"]
        scale = [float(x) for x in row.get("scale", [1.0, 1.0, 1.0])]
        if kind == "native_prop_v2":
            profile = row["profile_key"]
            if profile not in seen_profiles:
                project["assets"].append(pm.native_prop_v2_asset_record(profile, native_cache_v2=native_cache_v2))
                seen_profiles.add(profile)
            aid = pm.native_prop_v2_asset_id(profile)
            role = "native_prop"
            scale = [1.0, 1.0, 1.0]
            semantic_row = {
                "object_name": str(row.get("object_name") or row["instance_id"]),
                "instance_id": row["instance_id"],
                "asset_id": aid,
                "role": role,
            }
        else:
            collision_mode = str(row.get("collision_mode", "render_mesh")).strip().lower()
            variant_key = (kind, collision_mode)
            aid, asset_kind, role = AUTHORED_BOX_VARIANTS[variant_key]
            stem = _project_scoped_stem(meta["map_family"], kind, collision_mode)
            if not material_added:
                project["materials"][GENERATED_BOX_MATERIAL_ID] = pm.material_record(
                    "standard_pbr_static_v1",
                    "poc-box-df.dds", "poc-box-nm.dds", "poc-box-rmo.dds",
                    "Generated/poc-box-df.dds", "Generated/poc-box-nm.dds", "Generated/poc-box-rmo.dds",
                )
                material_added = True
            if variant_key not in authored_assets_added:
                project["assets"].append(pm.asset_record(
                    aid, asset_kind, GENERATED_BOX_OBJ,
                    GENERATED_BOX_MATERIAL_ID, "static_mdb_v1", {"mode": collision_mode},
                    "origin", "world_box", 4.0, stem,
                ))
                authored_assets_added.add(variant_key)
            semantic_row = {
                "object_name": str(row.get("object_name") or row["instance_id"]),
                "instance_id": row["instance_id"],
                "asset_id": aid,
                "role": role,
            }
            if kind == "authored_terrain_box":
                semantic_row["navigation_group"] = str(row["navigation_group"]).strip()
        project["instances"].append(pm.instance_record(row["instance_id"], aid, row["position"], row["rotation_deg"], scale))
        semantic.append(semantic_row)
    cx, cz = project["build"]["runtime_move_limit"]["center_xz"]
    hx, hz = project["build"]["runtime_move_limit"]["half_extents_xz"]
    cy = project["build"]["runtime_move_limit"]["vertical_center"]
    hy = project["build"]["runtime_move_limit"]["vertical_half_extent"]
    authoring = {
        "available": True,
        "semantic_instances": semantic,
        "source": "EDF6_AUTHORING_SUITE_MAP_SOURCE_POC_V1",
        "authored_bounds": {"min": [cx-hx, cy-hy, cz-hz], "max": [cx+hx, cy+hy, cz+hz], "units": "metres", "axis": "Y_UP"},
        "recommended_move_limit": {
            "source": "godot_map_project_explicit_bounds",
            "center_xz": [cx, cz],
            "half_extents_xz": [hx, hz],
            "margin": 0.0,
            "units": "metres",
        },
    }
    return project, authoring

# R2 bridge extensions are intentionally a source adapter over project_model and
# existing frozen Map Tools contracts. They do not add runtime records.
AUTHORED_MESH_KINDS = {"authored_terrain_mesh", "authored_static_mesh"}
MATERIAL_FIELDS = ("albedo_path", "normal_path", "packed_path")

def _is_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(float(v))
    except (OverflowError, ValueError):
        return False

def _require_known_source_fields(row: dict, allowed: set[str], label: str) -> None:
    """Match the existing Godot importer's no-silent-field-loss policy."""
    extras = sorted(set(row) - allowed)
    if extras:
        raise BridgeError(f"{label} contains unsupported fields: {', '.join(extras)}")

def _validate_path_text(value, label, required=True):
    # An absent/explicitly empty optional source path keeps legacy semantics.
    # Whitespace-only or padded values are *not* empty: Godot rejects them and
    # the direct compiler must not silently resolve a different file identity.
    if not required and (value is None or value == ""): return
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise BridgeError(f"{label} must be a non-empty path")
    if value != value.strip():
        raise BridgeError(f"{label} must not have surrounding whitespace")

def _validate_native_grass_source(doc: dict) -> None:
    """Validate source-owned R53 regions with the retained semantic codec.

    This deliberately reuses the recovered region triangulator instead of
    inventing a second polygon contract in the Authoring Suite bridge.
    """
    present = "native_grass_regions" in doc
    regions = doc.get("native_grass_regions")
    if not present:
        if "native_grass_species" in doc:
            raise BridgeError("native_grass_species requires native_grass_regions")
        return
    if not isinstance(regions, list) or not regions:
        raise BridgeError("native_grass_regions must be a non-empty array if present")
    if len(regions) > 65534:
        raise BridgeError("native_grass_regions exceeds retained R53 region index capacity")

    codec_path = Path(__file__).resolve().parent / "edf6_map_tools/Backend/Experimental/r53_native_grass/grass_region_codec.py"
    module_name = "_suite_grass_region_codec_r53"
    codec = sys.modules.get(module_name)
    if codec is None:
        spec = importlib.util.spec_from_file_location(module_name, codec_path)
        if spec is None or spec.loader is None:
            raise BridgeError(f"retained Native Grass R53 region codec missing: {codec_path}")
        codec = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = codec
        spec.loader.exec_module(codec)

    seen_names = set()
    for i, raw in enumerate(regions):
        if not isinstance(raw, dict) or set(raw) != {"name", "points"}:
            raise BridgeError(f"native_grass_regions[{i}] requires exactly name + points")
        name = raw.get("name")
        if (not isinstance(name, str) or not name.strip() or name != name.strip() or name in {".", ".."}
                or any(c in name for c in '/:%\\"') or "\x00" in name):
            raise BridgeError(f"native_grass_regions[{i}].name must be a safe direct Godot child name")
        key = name.casefold()
        if key in seen_names:
            raise BridgeError("duplicate native grass region name")
        seen_names.add(key)
        points = raw.get("points")
        if not isinstance(points, list) or not (3 <= len(points) <= 4096):
            raise BridgeError(f"native_grass_regions[{i}] requires 3..4096 polygon points")
        vecs = []
        for j, point in enumerate(points):
            if (not isinstance(point, list) or len(point) != 3
                    or any(not _is_num(v) for v in point)):
                raise BridgeError(f"native_grass_regions[{i}].points[{j}] must contain three finite numbers")
            vecs.append(codec.Vec3(*(float(v) for v in point)))
        try:
            codec.build_semantic_regions([codec.Region(name, tuple(vecs))])
        except (TypeError, ValueError) as exc:
            raise BridgeError(f"Native Grass Region {name!r}: {exc}") from exc


def _canonical_collapse_source_groups(doc: dict) -> list[dict]:
    """Canonicalize authored Collapse groups before any R60/R62 staging."""
    raw_groups = doc.get("collapse_groups", [])
    if not isinstance(raw_groups, list):
        raise BridgeError("collapse_groups must be an array")
    if not raw_groups:
        return []
    destructible_ids = {
        str(a.get("asset_id", "")).casefold(): str(a.get("asset_id", ""))
        for a in doc.get("assets", []) if isinstance(a, dict) and isinstance(a.get("destructible"), dict)
    }
    seen_groups = set()
    out = []
    for i, group in enumerate(raw_groups):
        if not isinstance(group, dict):
            raise BridgeError(f"collapse_groups[{i}] must be an object")
        allowed = {"group_id", "module_asset_ids", "modules", "link_pairs", "links"}
        extra = sorted(set(group) - allowed)
        if extra:
            raise BridgeError(f"collapse_groups[{i}] contains unsupported fields: {', '.join(extra)}")
        gid = group.get("group_id")
        if not isinstance(gid, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", gid):
            raise BridgeError(f"collapse_groups[{i}].group_id must be a safe non-empty identifier")
        gkey = gid.casefold()
        if gkey in seen_groups:
            raise BridgeError(f"duplicate collapse group_id {gid!r}")
        seen_groups.add(gkey)
        module_keys = [key for key in ("module_asset_ids", "modules") if key in group]
        link_keys = [key for key in ("link_pairs", "links") if key in group]
        if len(module_keys) != 1 or len(link_keys) != 1:
            raise BridgeError(f"collapse group {gid}: requires exactly one module list and one link list")
        modules = group[module_keys[0]]
        if not isinstance(modules, list) or len(modules) < 2:
            raise BridgeError(f"collapse group {gid}: requires at least two Destructible module assets")
        canonical_modules = []
        seen_modules = set()
        for j, raw_id in enumerate(modules):
            if not isinstance(raw_id, str) or not raw_id.strip() or raw_id != raw_id.strip():
                raise BridgeError(f"collapse group {gid}: module[{j}] must be a non-empty asset ID")
            key = raw_id.casefold()
            if key in seen_modules:
                raise BridgeError(f"collapse group {gid}: duplicate module asset {raw_id!r}")
            if key not in destructible_ids:
                raise BridgeError(f"collapse group {gid}: every module must resolve to a Destructible asset: {raw_id}")
            seen_modules.add(key)
            canonical_modules.append(destructible_ids[key])
        index = {asset_id.casefold(): idx for idx, asset_id in enumerate(canonical_modules)}
        links = group[link_keys[0]]
        if not isinstance(links, list):
            raise BridgeError(f"collapse group {gid}: link list must be an array")
        edges = []
        seen_edges = set()
        for j, raw in enumerate(links):
            if isinstance(raw, str):
                parts = [part.strip() for part in raw.split(",")]
                if len(parts) != 2 or any(not part for part in parts):
                    raise BridgeError(f"collapse group {gid}: link[{j}] must be asset_id_a,asset_id_b")
                try:
                    a, b = index[parts[0].casefold()], index[parts[1].casefold()]
                except KeyError as exc:
                    raise BridgeError(f"collapse group {gid}: unknown link endpoint {exc.args[0]!r}") from exc
            elif isinstance(raw, list) and len(raw) == 2 and all(type(v) is int for v in raw):
                a, b = raw
            else:
                raise BridgeError(f"collapse group {gid}: link[{j}] must be an asset-ID pair or integer index pair")
            if not (0 <= a < len(canonical_modules) and 0 <= b < len(canonical_modules)) or a == b:
                raise BridgeError(f"collapse group {gid}: link[{j}] has invalid endpoint or self-link")
            pair = (min(a, b), max(a, b))
            if pair in seen_edges:
                raise BridgeError(f"collapse group {gid}: duplicate/reverse duplicate link")
            seen_edges.add(pair)
            edges.append([pair[0], pair[1]])
        out.append({"group_id": gid, "modules": canonical_modules, "edges": edges})
    return out


def _validate_game_models(doc: dict) -> None:
    """Objects copied from maps of the game (buildings, trees, props); written behind the authored build."""
    rows = doc.get("game_models", [])
    if not isinstance(rows, list) or len(rows) > 2048:
        raise BridgeError("game_models must be an array of at most 2048 models")
    objects = doc.get("objects")
    seen = {str(r.get(k)).casefold() for r in (objects if isinstance(objects, list) else []) if isinstance(r, dict)
            for k in ("instance_id", "object_name")}
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BridgeError(f"game_models[{i}] must be an object")
        _require_known_source_fields(row, {"instance_id", "family", "source_index", "asset_name", "position", "rotation_deg", "local_source"},
                                     f"game_models[{i}]")
        iid = row.get("instance_id")
        if not isinstance(iid, str) or not iid or iid != iid.strip():
            raise BridgeError(f"game_models[{i}].instance_id is required")
        _require_scene_safe_source_id(iid, f"game_models[{i}].instance_id")
        if iid.casefold() in seen:
            raise BridgeError(f"game_models[{i}].instance_id is used twice: {iid}")
        seen.add(iid.casefold())
        if (not isinstance(row.get("family"), str) or not re.fullmatch(r"[A-Z0-9_]{1,64}", row["family"])
                or type(row.get("source_index")) is not int or row["source_index"] < 0):
            raise BridgeError(f"game_models[{i}] has no valid source")
        binding = row.get("local_source")
        is_local = row["family"].startswith("LOCAL_")
        if is_local:
            if (not isinstance(binding, dict) or set(binding) != {"family", "source_family", "directory", "sha256"}
                    or binding.get("family") != row["family"] or not isinstance(binding.get("directory"), str)
                    or not isinstance(binding.get("sha256"), dict)):
                raise BridgeError(f"game_models[{i}] has no valid local donor binding")
        elif binding is not None:
            raise BridgeError(f"game_models[{i}] has an unexpected local donor binding")
        if not isinstance(row.get("asset_name"), str) or not re.fullmatch(r"[^/\\]+\.(mdx|mosb|trb)", row["asset_name"], re.IGNORECASE):
            raise BridgeError(f"game_models[{i}].asset_name must be a model of the game")
        for key in ("position", "rotation_deg"):
            values = row.get(key)
            if not isinstance(values, list) or len(values) != 3 or any(not _is_num(x) or abs(float(x)) > 1e6 for x in values):
                raise BridgeError(f"game_models[{i}].{key} must contain three finite numbers")


def _add_game_models(source: dict, build_dir: Path, game_root: Path | None) -> dict | None:
    """Runs the existing writer for objects of the game on the finished build and refreshes its report."""
    rows = source.get("game_models") or []
    if not rows:
        return None
    family = source["project"]["map_family"]
    tools = os.environ.get("EDF6_AUTHORING_SUITE_NATIVE_TOOLS", "").strip()
    tools = Path(tools) if tools else Path(__file__).resolve().parents[2] / "Automation" / "knowledge_integration"
    script = tools / "native_foreign_models.py"
    if not script.is_file():
        raise BridgeError("game_models: the native tools were not found; set the Native tools folder in EDF6 > Shared Folders...")
    result = build_dir / "GAME_MODELS_REPORT.json"
    with tempfile.TemporaryDirectory(prefix=".game-models-", dir=str(build_dir.parent)) as td:
        intents = Path(td) / "game_models.json"
        intents.write_text(json.dumps({"schema": "edf6-native-foreign-intents-v1", "additions": [
            {k: row[k] for k in ("family", "source_index", "asset_name", "position", "rotation_deg", "local_source") if k in row} for row in rows]}), encoding="utf-8")
        args = [sys.executable, str(script), "new-map", "--build", str(build_dir),
                "--family", family, "--foreign-models", str(intents), "--output", str(result)]
        if game_root is not None:
            args += ["--game-dir", str(game_root)]
        cp = subprocess.run(args,
                            capture_output=True, text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
    if cp.returncode:
        raise BridgeError("models of the game: " + ((cp.stdout or "") + (cp.stderr or ""))[-2000:].strip())
    report_path = build_dir / "BUILD_REPORT.json"
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    added = json.loads(result.read_text(encoding="utf-8"))
    for name in report.get("files") or {}:
        q = build_dir / name
        report["files"][name] = {"sha256": sha256(q), "bytes": q.stat().st_size}
    report["game_models"] = added
    tmp = report_path.with_name(report_path.name + ".suite-tmp")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, report_path)
    return added


def validate_source(doc: dict) -> dict:
    """Validate HF5 and R2 source through one path for inspect and build."""
    _require_finite_json_numbers(doc)
    if not isinstance(doc, dict):
        raise BridgeError("map source JSON root must be an object")
    _require_known_source_fields(
        doc, {"schema", "axis", "units", "source_owner", "project", "assets", "objects",
              "static_scatter", "building_stacks", "collapse_groups", "native_grass_regions",
              "native_grass_species", "game_models"},
        "Map Source",
    )
    _validate_game_models(doc)
    # Retain old direct R1 documents without an owner marker, but an explicit
    # unknown source owner must never be silently treated as authored output.
    if ("source_owner" in doc and doc["source_owner"] not in
            ("Bforartists frozen Map project import", "Godot / EDF6 Authoring Suite")):
        raise BridgeError("source_owner must identify the Bforartists frozen importer or Godot Map Source exporter")
    # Reuse all frozen HF5 source gates, allowing R2 mesh kinds by projecting
    # them to the existing authored-box source shape for validation only.
    probe = json.loads(json.dumps(doc))
    probe.setdefault("assets", [])
    probe.setdefault("static_scatter", None)
    probe.setdefault("building_stacks", [])
    # Reject wrong container types before scatter/stack/NAV generators call
    # .get() or iterate authored rows during direct Build.
    stacks = probe["building_stacks"]
    if not isinstance(stacks, list):
        raise BridgeError("building_stacks must be an array")
    for index, stack in enumerate(stacks):
        if not isinstance(stack, dict):
            raise BridgeError(f"building_stacks[{index}] must be an object")
        # The existing Godot source-to-scene bridge already rejects ambiguous
        # R8 aliases and unsupported keys. Direct Map Build used to silently
        # ignore the competing value, creating a different Stack than the
        # editor would load.
        supported = {"id", "stack_id", "base_asset_id", "middle_asset_ids", "top_asset_id",
                     "levels", "level_count", "level_height", "pattern", "middle_plan",
                     "seed", "yaw_step_degrees", "yaw_per_level_deg", "position", "rotation_deg", "scale"}
        extra = sorted(set(stack) - supported)
        if extra:
            raise BridgeError(f"building_stacks[{index}] contains unsupported fields: {', '.join(extra)}")
        for aliases in (("id", "stack_id"), ("levels", "level_count"),
                        ("pattern", "middle_plan"), ("yaw_step_degrees", "yaw_per_level_deg")):
            if all(alias in stack for alias in aliases):
                raise BridgeError(f"building_stacks[{index}] requires exactly one of {aliases}")
        if not any(alias in stack for alias in ("id", "stack_id")):
            raise BridgeError(f"building_stacks[{index}].id/stack_id is required")
        levels = stack.get("levels", stack.get("level_count", 1))
        if type(levels) is int and not 1 <= levels <= 1024:
            raise BridgeError(f"building_stacks[{index}].levels must be within 1..1024")
        seed = stack.get("seed", 0)
        if type(seed) is int and not 0 <= seed <= 2147483647:
            raise BridgeError(f"building_stacks[{index}].seed must be within 0..2147483647")
        for key in ("id", "stack_id", "base_asset_id", "top_asset_id"):
            if key in stack and not isinstance(stack[key], str):
                raise BridgeError(f"building_stacks[{index}].{key} must be a string")
        for key in ("base_asset_id", "top_asset_id"):
            if key in stack and stack[key] != stack[key].strip():
                raise BridgeError(f"building_stacks[{index}].{key} must be canonical without surrounding whitespace")
        for key in ("id", "stack_id"):
            if key in stack:
                _require_scene_safe_source_id(stack[key], f"building_stacks[{index}].{key}")
        if "middle_asset_ids" in stack:
            middles = stack["middle_asset_ids"]
            if not isinstance(middles, list) or any(not isinstance(aid, str) for aid in middles):
                raise BridgeError(f"building_stacks[{index}].middle_asset_ids must be an array of strings")
            for j, aid in enumerate(middles):
                if aid != aid.strip():
                    raise BridgeError(f"building_stacks[{index}].middle_asset_ids[{j}] must be canonical without surrounding whitespace")
        # The retained R8 generator consumes these with int()/float(). A JSON
        # string, boolean or collection must not pass Validate and then be
        # coerced (or crash) after portable Map staging begins.
        for key in ("levels", "level_count", "seed"):
            if key in stack and type(stack[key]) is not int:
                raise BridgeError(f"building_stacks[{index}].{key} must be an integer")
        for key in ("level_height", "yaw_step_degrees", "yaw_per_level_deg"):
            if key in stack and not _is_num(stack[key]):
                raise BridgeError(f"building_stacks[{index}].{key} must be a finite number")
        for key in ("pattern", "middle_plan"):
            if key in stack and not isinstance(stack[key], str):
                raise BridgeError(f"building_stacks[{index}].{key} must be a string")
            if key in stack and stack[key] not in {"A_ONLY", "CYCLE", "RANDOM_SEEDED"}:
                raise BridgeError(f"building_stacks[{index}].{key} must be a canonical R8 mode")
        # R8's source transform is optional, but an authored value must be a
        # finite XYZ vector. Otherwise the generator fails after staging.
        for key in ("position", "rotation_deg", "scale"):
            if key in stack:
                values = stack[key]
                if (not isinstance(values, list) or len(values) != 3
                        or any(not _is_num(value) for value in values)):
                    raise BridgeError(f"building_stacks[{index}].{key} must contain three finite numbers")
                if key == "scale" and any(float(value) <= 0 for value in values):
                    raise BridgeError(f"building_stacks[{index}].scale components must be positive")
    scatter = probe["static_scatter"]
    if scatter is not None and not isinstance(scatter, dict):
        raise BridgeError("static_scatter must be an object")
    if isinstance(scatter, dict):
        _require_known_source_fields(scatter, {"schema", "sets"}, "static_scatter")
        scatter_sets = scatter.get("sets")
        if not isinstance(scatter_sets, list):
            raise BridgeError("static_scatter.sets must be an array")
        for index, entry in enumerate(scatter_sets):
            if not isinstance(entry, dict):
                raise BridgeError(f"static_scatter.sets[{index}] must be an object")
            _require_known_source_fields(
                entry,
                {"id", "asset_ref", "instance_prefix", "count", "seed", "min_distance_xz",
                 "surface_offset_y", "yaw_deg", "uniform_scale", "navigation_groups", "bounds_xz"},
                f"static_scatter.sets[{index}]",
            )
            # The frozen R82 scatter validator accepts JSON booleans as Python
            # ints/floats. Enforce authored JSON types before any portable
            # source files are written, while leaving placement rules in R82.
            for key in ("id", "asset_ref"):
                if not isinstance(entry.get(key), str):
                    raise BridgeError(f"static_scatter.sets[{index}].{key} must be a string")
            if ("instance_prefix" in entry and entry["instance_prefix"] is not None
                    and not isinstance(entry["instance_prefix"], str)):
                raise BridgeError(f"static_scatter.sets[{index}].instance_prefix must be a string")
            for key in ("count", "seed"):
                if (key == "count" or key in entry) and type(entry.get(key)) is not int:
                    raise BridgeError(f"static_scatter.sets[{index}].{key} must be an integer")
            for key in ("min_distance_xz", "surface_offset_y"):
                if key in entry and not _is_num(entry[key]):
                    raise BridgeError(f"static_scatter.sets[{index}].{key} must be a finite number")
            for key in ("yaw_deg", "uniform_scale"):
                if key in entry:
                    values = entry[key]
                    if (not isinstance(values, list) or len(values) != 2
                            or any(not _is_num(value) for value in values)):
                        raise BridgeError(f"static_scatter.sets[{index}].{key} must contain two finite numbers")
            if entry.get("bounds_xz") is not None:
                values = entry["bounds_xz"]
                if (not isinstance(values, list) or len(values) != 4
                        or any(not _is_num(value) for value in values)):
                    raise BridgeError(f"static_scatter.sets[{index}].bounds_xz must contain four finite numbers")
            if "navigation_groups" in entry:
                groups = entry["navigation_groups"]
                if (not isinstance(groups, list) or not groups
                        or any(not isinstance(group, str) or not group.strip()
                               or group != group.strip() or "\x00" in group for group in groups)
                        or len({group.casefold() for group in groups}) != len(groups)):
                    raise BridgeError(f"static_scatter.sets[{index}].navigation_groups must be a non-empty array of strings (canonical and unique)")
    source_project = probe.get("project")
    if (isinstance(source_project, dict) and "fresh_navmesh" in source_project
            and not isinstance(source_project["fresh_navmesh"], dict)):
        raise BridgeError("project.fresh_navmesh must be an object")
    if (isinstance(source_project, dict) and isinstance(source_project.get("fresh_navmesh"), dict)
            and "enabled" in source_project["fresh_navmesh"]
            and type(source_project["fresh_navmesh"]["enabled"]) is not bool):
        raise BridgeError("project.fresh_navmesh.enabled must be a boolean")
    if isinstance(source_project, dict) and isinstance(source_project.get("fresh_navmesh"), dict):
        nav = source_project["fresh_navmesh"]
        _require_known_source_fields(
            nav, {"enabled", "mode", "source_path", "navigation_groups"},
            "project.fresh_navmesh",
        )
        if "mode" in nav and not isinstance(nav["mode"], str):
            raise BridgeError("project.fresh_navmesh.mode must be a string")
        # Keep the prior R82 direct-Bridge lowercase mode alias (covered by
        # original K50 positive fixture), but reject extra whitespace that
        # could be silently stripped and change the authored source value.
        if "mode" in nav and (nav["mode"] != nav["mode"].strip()
                              or nav["mode"].upper() not in {"SINGLE_TILE", "MULTI_TILE"}):
            raise BridgeError("project.fresh_navmesh.mode must be SINGLE_TILE or MULTI_TILE")
        if "source_path" in nav and not isinstance(nav["source_path"], str):
            raise BridgeError("project.fresh_navmesh.source_path must be a string")
        if "source_path" in nav and nav["source_path"]:
            _validate_path_text(nav["source_path"], "project.fresh_navmesh.source_path")
            if Path(nav["source_path"]).suffix.lower() != ".json":
                raise BridgeError("project.fresh_navmesh.source_path must select a JSON request")
        if "navigation_groups" in nav:
            groups = nav["navigation_groups"]
            if (not isinstance(groups, list) or not groups
                    or any(not isinstance(group, str) or not group.strip()
                           or group != group.strip() or "\x00" in group for group in groups)
                    or len({group.casefold() for group in groups}) != len(groups)):
                raise BridgeError("project.fresh_navmesh.navigation_groups must be a non-empty array of strings")
    source_objects = probe.get("objects", [])
    if not isinstance(source_objects, list):
        raise BridgeError("map source objects must be an array")
    for index, row in enumerate(source_objects):
        if not isinstance(row, dict):
            raise BridgeError(f"objects[{index}] must be an object")
        if not isinstance(row.get("kind"), str):
            raise BridgeError(f"objects[{index}] unsupported POC kind: {row.get('kind')!r}")
        # Authored R2 placement collision follows its Shared Asset. A present
        # R1-style source hint is valid only with the exact projection value;
        # otherwise the R1 .strip().lower() coercion hides authored JSON drift
        # before Build overwrites the temporary box's collision mode.
        if (row.get("kind") in AUTHORED_MESH_KINDS and "collision_mode" in row
                and row["collision_mode"] != "render_mesh"):
            raise BridgeError(f"objects[{index}].collision_mode must be canonical render_mesh for authored placement")
    probe["objects"] = [
        ({**r, "kind": "authored_terrain_box" if r.get("kind") == "authored_terrain_mesh" else "authored_static_box",
          "collision_mode": r.get("collision_mode", "render_mesh"),
          "navigation_group": r.get("navigation_group", "ground")}
         if r.get("kind") in AUTHORED_MESH_KINDS else r)
        for r in source_objects
    ]
    # HF5 requires at least one object. A stack-only authoring source may still
    # generate its first canonical placement, so validate its required fields
    # with a temporary validation-only static primitive.
    if not probe.get("objects") and probe.get("building_stacks"):
        probe["objects"] = [{"instance_id":"_stack_validation_anchor","kind":"authored_static_box","position":[0,0,0],"rotation_deg":[0,0,0],"scale":[1,1,1]}]
    _validate_source_r1_doc(probe)
    _validate_native_grass_source(doc)
    _canonical_collapse_source_groups(doc)
    grass_species = doc.get("native_grass_species", "sk_grassleaf504a")
    if not isinstance(grass_species, str) or grass_species not in {"sk_grassleaf504a", "sk_grassleaf501a"}:
        raise BridgeError("native_grass_species must be sk_grassleaf504a (canonical) or sk_grassleaf501a (experimental)")
    if grass_species == "sk_grassleaf501a" and doc.get("project", {}).get("allow_experimental_native_grass") is not True:
        raise BridgeError("alternate Native Grass R53 species requires project.allow_experimental_native_grass=true")
    if "allow_experimental_native_grass" in doc.get("project", {}) and not isinstance(doc["project"]["allow_experimental_native_grass"], bool):
        raise BridgeError("project.allow_experimental_native_grass must be a boolean")
    project = doc.get("project", {})
    if "allow_experimental_fmep" in project and project["allow_experimental_fmep"] is not True:
        raise BridgeError("project.allow_experimental_fmep must be explicitly true if present")
    if project.get("allow_experimental_fmep") is True:
        _validate_path_text(project.get("fmep_sgott_path"), "project.fmep_sgott_path")
        sgott_path = Path(project["fmep_sgott_path"])
        if sgott_path.suffix and sgott_path.suffix.lower() != ".js":
            raise BridgeError("project.fmep_sgott_path must select sgott.js/a JavaScript entrypoint or its package directory")
    elif "fmep_sgott_path" in project:
        raise BridgeError("project.fmep_sgott_path requires explicit allow_experimental_fmep=true")
    # E2-only mixed Field+Static compilation is available in the retained R82
    # adapter, but must not silently become an ordinary Godot Map build. The
    # extra source opt-in is deliberately distinct from dedicated FMEP.
    mixed_fmep_offline = project.get("allow_mixed_fmep_offline") is True
    if "allow_mixed_fmep_offline" in project and not mixed_fmep_offline:
        raise BridgeError("project.allow_mixed_fmep_offline must be explicitly true if present")
    mixed_fmep_bundle = project.get("allow_mixed_fmep_bundle") is True
    if "allow_mixed_fmep_bundle" in project and not mixed_fmep_bundle:
        raise BridgeError("project.allow_mixed_fmep_bundle must be explicitly true if present")
    if mixed_fmep_offline and mixed_fmep_bundle:
        raise BridgeError("project cannot enable both allow_mixed_fmep_offline and allow_mixed_fmep_bundle")
    if mixed_fmep_offline and project.get("allow_experimental_fmep") is not True:
        raise BridgeError("mixed Field offline requires project.allow_experimental_fmep=true")
    if mixed_fmep_bundle and project.get("allow_experimental_fmep") is not True:
        raise BridgeError("mixed Field bundle requires project.allow_experimental_fmep=true")
    defs = doc.get("assets", [])
    if not isinstance(defs, list): raise BridgeError("assets must be an array")
    asset_by_id = {}
    for i, a in enumerate(defs):
        if not isinstance(a, dict): raise BridgeError(f"assets[{i}] must be an object")
        _require_known_source_fields(
            a,
            {"asset_id", "asset_kind", "source_mesh_path", "uv_mode", "bake_anchor",
             "material_mode", "material_id", "material_bindings", "albedo_path",
             "normal_path", "packed_path", "occlusion_path", "dirt_path",
             "collision_mode", "collision_mesh_path", "meters_per_tile", "edf_stem",
             "water", "water_surface_r51", "manual_lod", "destructible",
             "experimental_fmep", "fmep_stem", "fmep_material_profile",
             "fmep_resource_mode", "fmep_resource_rab", "fmep_projected_arrays",
             "fmep_paint_profile_json", "navigation_mesh_path", "companion_blend_path",
             "terrain3d_publication", "navigation_group"},
            f"assets[{i}]",
        )
        # The frozen Bforartists importer never owns these Godot export-only
        # source bindings. Match the existing scene importer's provenance gate,
        # while preserving the historical direct source with no owner marker.
        if (doc.get("source_owner") == "Bforartists frozen Map project import"
                and any(field in a for field in (
                    "navigation_mesh_path", "companion_blend_path", "terrain3d_publication"))):
            raise BridgeError(f"assets[{i}] Godot-only fields require Godot source_owner")
        for field in ("navigation_mesh_path", "companion_blend_path", "collision_mesh_path"):
            if field in a and a[field] is None:
                raise BridgeError(f"assets[{i}].{field} must be a path string if explicitly present")
        if not isinstance(a.get("asset_id"), str):
            raise BridgeError(f"assets[{i}].asset_id must be a string")
        aid = a["asset_id"].strip()
        if aid != a["asset_id"]:
            raise BridgeError(f"assets[{i}].asset_id must be a canonical identifier without surrounding whitespace")
        if not aid or aid.casefold() in asset_by_id: raise BridgeError(f"assets[{i}] has empty/duplicate asset_id")
        _require_scene_safe_source_id(aid, f"assets[{i}].asset_id")
        if not isinstance(a.get("asset_kind"), str) or a["asset_kind"] not in AUTHORED_MESH_KINDS: raise BridgeError(f"assets[{i}].asset_kind is unsupported")
        _validate_path_text(a.get("source_mesh_path"), f"assets[{i}].source_mesh_path")
        if "edf_stem" in a:
            source_stem = a["edf_stem"]
            if not isinstance(source_stem, str):
                raise BridgeError(f"assets[{i}].edf_stem must be a string")
            if source_stem and not re.fullmatch(r"[a-z0-9_]{16}", source_stem):
                raise BridgeError(f"assets[{i}].edf_stem must contain 16 lowercase letters/digits/underscores")
        if not isinstance(a.get("uv_mode", "auto"), str) or a.get("uv_mode", "auto") not in {"auto", "preserve_obj", "world_box"}: raise BridgeError(f"assets[{i}].uv_mode is unsupported")
        if not isinstance(a.get("bake_anchor", "origin"), str) or a.get("bake_anchor", "origin") not in {"origin", "center_aabb", "top_center_aabb"}: raise BridgeError(f"assets[{i}].bake_anchor is unsupported")
        if not isinstance(a.get("collision_mode", "render_mesh"), str) or a.get("collision_mode", "render_mesh") not in {"render_mesh", "source_mesh"}: raise BridgeError(f"assets[{i}].collision_mode is unsupported")
        if a.get("collision_mode") == "source_mesh": _validate_path_text(a.get("collision_mesh_path"), f"assets[{i}].collision_mesh_path")
        elif a.get("collision_mesh_path"): raise BridgeError(f"assets[{i}].collision_mesh_path requires source_mesh collision")
        if a.get("uv_mode") == "world_box" and (not _is_num(a.get("meters_per_tile")) or float(a["meters_per_tile"]) <= 0):
            raise BridgeError(f"assets[{i}].meters_per_tile must be positive for world_box UV")
        if (a.get("asset_kind") == "authored_terrain_mesh" and "navigation_group" in a
                and (not isinstance(a["navigation_group"], str) or not a["navigation_group"].strip()
                     or "\x00" in a["navigation_group"])):
            raise BridgeError(f"assets[{i}].navigation_group is required for Terrain")
        if (a.get("asset_kind") == "authored_terrain_mesh" and "navigation_group" in a
                and a["navigation_group"] != a["navigation_group"].strip()):
            raise BridgeError(f"assets[{i}].navigation_group must be canonical without surrounding whitespace")
        for f in (*MATERIAL_FIELDS, "occlusion_path", "dirt_path"):
            _validate_path_text(a.get(f), f"assets[{i}].{f}", required=False)
        material_mode = a.get("material_mode", "generated")
        pbr_3slot_modes = {"standard_pbr_static_v1", "pbr_alpha_cutout_v1", "pbr_emissive_v1", "pbr_alpha_blend_v1", "glass_v1"}
        if not isinstance(material_mode, str) or material_mode not in ({"generated", "legacy_static_noao_v1", "terrain_pbr_3uv_v1", "none"} | pbr_3slot_modes):
            raise BridgeError(f"assets[{i}].material_mode is unsupported by R2 portable path")
        if (material_mode in ({"legacy_static_noao_v1", "terrain_pbr_3uv_v1"} | pbr_3slot_modes)
                and "material_id" in a and (not isinstance(a["material_id"], str) or not a["material_id"])):
            raise BridgeError(f"assets[{i}].material_id must be a non-empty source identifier when explicit")
        if a.get("material_id") is not None and not isinstance(a["material_id"], str):
            raise BridgeError(f"assets[{i}].material_id must be a string")
        if isinstance(a.get("material_id"), str) and a["material_id"] != a["material_id"].strip():
            raise BridgeError(f"assets[{i}].material_id must be a canonical identifier without surrounding whitespace")
        if isinstance(a.get("material_id"), str) and a["material_id"]:
            _require_scene_safe_source_id(a["material_id"], f"assets[{i}].material_id")
        if "material_bindings" in a:
            bindings = a["material_bindings"]
            if not isinstance(bindings, dict) or len(bindings) < 2:
                raise BridgeError(f"assets[{i}].material_bindings requires at least two named FBX material slots")
            if (a["asset_kind"] != "authored_static_mesh" or Path(a["source_mesh_path"]).suffix.lower() != ".fbx"
                    or a.get("uv_mode") != "preserve_obj" or material_mode != "none"
                    or any(a.get(field) for field in ("material_id", *MATERIAL_FIELDS, "occlusion_path", "dirt_path"))
                    or any(a.get(field) for field in ("experimental_fmep", "water", "water_surface_r51", "manual_lod", "destructible"))):
                raise BridgeError(f"assets[{i}].material_bindings supports only static FBX preserve_obj with no competing material/resource profile")
            seen_slots = set()
            for slot, binding in bindings.items():
                if not isinstance(slot, str) or not slot.strip() or slot != slot.strip() or "\x00" in slot or slot.casefold() in seen_slots:
                    raise BridgeError(f"assets[{i}].material_bindings has empty, unsafe or duplicate FBX slot")
                seen_slots.add(slot.casefold())
                if not isinstance(binding, dict) or set(binding) != {"material_id", "material_mode", "albedo_path", "normal_path", "packed_path"}:
                    raise BridgeError(f"assets[{i}].material_bindings[{slot!r}] requires exact Standard PBR material fields")
                mid = binding["material_id"]
                if not isinstance(mid, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", mid) or binding["material_mode"] not in (pbr_3slot_modes | {"legacy_static_noao_v1"}):
                    raise BridgeError(f"assets[{i}].material_bindings[{slot!r}] requires a valid PBR or Legacy NoAO material ID/mode")
                for field in MATERIAL_FIELDS:
                    path_value = binding[field]
                    _validate_path_text(path_value, f"assets[{i}].material_bindings[{slot!r}].{field}")
                    if Path(path_value).suffix.lower() not in {".dds", ".png", ".tga"}:
                        raise BridgeError(f"assets[{i}].material_bindings[{slot!r}].{field} must be DDS, PNG or TGA")
        supplied = [bool(a.get(f)) for f in MATERIAL_FIELDS]
        extra_supplied = [bool(a.get(f)) for f in ("occlusion_path", "dirt_path")]
        if any(supplied) and not all(supplied): raise BridgeError(f"assets[{i}] PBR textures must provide albedo, normal, and packed together")
        if material_mode == "terrain_pbr_3uv_v1":
            if a["asset_kind"] != "authored_terrain_mesh" or Path(a["source_mesh_path"]).suffix.lower() != ".fbx" or a.get("uv_mode", "auto") != "preserve_obj":
                raise BridgeError(f"assets[{i}] Terrain 3UV requires Terrain FBX source with preserve_obj UV policy")
            if not all(supplied + extra_supplied):
                raise BridgeError(f"assets[{i}] Terrain 3UV requires all five DDS texture paths")
            if a.get("experimental_fmep") or a.get("water") or a.get("water_surface_r51"):
                raise BridgeError(f"assets[{i}] Terrain 3UV cannot be combined with Field/Water resource profiles")
        elif any(extra_supplied):
            raise BridgeError(f"assets[{i}] occlusion/dirt texture paths require Terrain 3UV mode")
        if material_mode in pbr_3slot_modes and not all(supplied):
            raise BridgeError(f"assets[{i}] PBR material ({material_mode}) requires all three DDS texture paths")
        if all(supplied) and material_mode == "none": raise BridgeError(f"assets[{i}] material_mode none cannot include PBR textures")
        _validate_path_text(a.get("companion_blend_path"), f"assets[{i}].companion_blend_path", required=False)
        _validate_path_text(a.get("navigation_mesh_path"), f"assets[{i}].navigation_mesh_path", required=False)
        _validate_path_text(a.get("collision_mesh_path"), f"assets[{i}].collision_mesh_path", required=False)
        # The existing Godot source-to-scene importer stores navigation as OBJ
        # and Bforartists handoff as .blend, never an arbitrary mesh/script.
        # Do not let direct Build accept a different extension and only fail
        # later after portable source staging. Case-insensitive suffixes are
        # retained exactly as in the original importer.
        for field, extension in (("navigation_mesh_path", ".obj"),
                                 ("companion_blend_path", ".blend")):
            value = a.get(field)
            if value and Path(value).suffix.lower() != extension:
                raise BridgeError(f"assets[{i}].{field} must be a {extension} source")
        if "water" in a and "water_surface_r51" in a:
            raise BridgeError(f"assets[{i}] requires exactly one Water R51 alias")
        for advanced_field in ("water", "water_surface_r51", "manual_lod", "destructible"):
            if advanced_field in a and a[advanced_field] is None:
                raise BridgeError(f"assets[{i}].{advanced_field} advanced definition cannot be null")
            if advanced_field in a and not isinstance(a[advanced_field], dict):
                raise BridgeError(f"assets[{i}].{advanced_field} advanced definition must be an object")
        water = a.get("water") if "water" in a else a.get("water_surface_r51")
        if water is not None:
            if not isinstance(water, dict): raise BridgeError(f"assets[{i}].water must be an object")
            water_fields = {"parameters", "bubble_texture", "bubble_source", "bubble_lod_source", "normal_texture", "normal_source", "normal_lod_source"}
            if set(water) != water_fields:
                missing = sorted(water_fields - set(water)); extra = sorted(set(water) - water_fields)
                details = []
                if missing: details.append("missing " + ", ".join(missing))
                if extra: details.append("unsupported " + ", ".join(extra))
                raise BridgeError(f"asset {aid}: Water R51 requires exactly the seven retained water fields ({'; '.join(details)})")
            if (a["asset_kind"] != "authored_static_mesh" or a.get("collision_mode", "render_mesh") != "render_mesh"
                    or a.get("uv_mode", "auto") != "preserve_obj" or a.get("material_mode", "generated") != "none"):
                raise BridgeError(f"asset {aid}: Water R51 requires authored Static, render_mesh collision, preserve_obj UV, and material_mode none")
            if Path(a["source_mesh_path"]).suffix.lower() != ".obj": raise BridgeError(f"asset {aid}: Water R51 requires a planar UV OBJ source")
            stem = str(a.get("edf_stem", ""))
            if not re.fullmatch(r"[a-z0-9_]{16}", stem): raise BridgeError(f"asset {aid}: Water R51 requires explicit 16-character lowercase edf_stem")
            for key in ("bubble_texture", "normal_texture"):
                value = water.get(key)
                if not isinstance(value, str) or value != value.strip() or not value.lower().endswith(".dds") or "/" in value or "\\" in value: raise BridgeError(f"asset {aid}.water.{key} must be a DDS resource basename")
            for key in ("bubble_source", "bubble_lod_source", "normal_source", "normal_lod_source"):
                _validate_path_text(water.get(key), f"asset {aid}.water.{key}")
            params = water.get("parameters")
            if not isinstance(params, dict): raise BridgeError(f"asset {aid}.water.parameters must be an object")
            water_module_path = Path(__file__).resolve().parent / "edf6_map_tools/Backend/Experimental/r51_water_surface/water_surface_r51.py"
            water_module_name = "_suite_water_surface_contract_r51"
            water_contract = sys.modules.get(water_module_name)
            if water_contract is None:
                water_spec = importlib.util.spec_from_file_location(water_module_name, water_module_path)
                if water_spec is None or water_spec.loader is None: raise BridgeError(f"retained Water R51 contract missing: {water_module_path}")
                water_contract = importlib.util.module_from_spec(water_spec); sys.modules[water_module_name] = water_contract; water_spec.loader.exec_module(water_contract)
            try:
                water_contract.resolve_water_parameters(params)
            except (TypeError, ValueError) as exc:
                raise BridgeError(f"asset {aid}.water.parameters: {exc}") from exc
        if isinstance(a.get("manual_lod"), dict):
            lod = a["manual_lod"]
            if set(lod) - {"source_mesh_path", "edf_stem"}: raise BridgeError(f"asset {aid}.manual_lod contains unsupported fields")
            if "edf_stem" in lod and not isinstance(lod["edf_stem"], str):
                raise BridgeError(f"asset {aid}.manual_lod.edf_stem must be a string")
            if a["asset_kind"] != "authored_static_mesh" or Path(a["source_mesh_path"]).suffix.lower() not in {".obj", ".fbx"}:
                raise BridgeError(f"asset {aid}: Manual LOD R60 requires authored Static OBJ/FBX base mesh")
            _validate_path_text(lod.get("source_mesh_path"), f"asset {aid}.manual_lod.source_mesh_path")
            if Path(lod["source_mesh_path"]).suffix.lower() not in {".obj", ".fbx"}: raise BridgeError(f"asset {aid}: Manual LOD source mesh must be OBJ/FBX")
            base_stem = str(a.get("edf_stem", ""))
            lod_stem = str(lod.get("edf_stem") or base_stem)
            if not re.fullmatch(r"[a-z0-9_]{16}", base_stem) or lod_stem != base_stem:
                raise BridgeError(f"asset {aid}: Manual LOD stem must match explicit 16-character lowercase base edf_stem")
        if isinstance(a.get("destructible"), dict):
            destroyed = a["destructible"]
            if set(destroyed) != {"destroyed_mesh_path"}: raise BridgeError(f"asset {aid}.destructible requires exactly destroyed_mesh_path")
            if a["asset_kind"] != "authored_static_mesh" or Path(a["source_mesh_path"]).suffix.lower() != ".obj": raise BridgeError(f"asset {aid}: Destructible R60 supports authored Static OBJ sources only")
            _validate_path_text(destroyed.get("destroyed_mesh_path"), f"asset {aid}.destructible.destroyed_mesh_path")
            if Path(destroyed["destroyed_mesh_path"]).suffix.lower() != ".obj": raise BridgeError(f"asset {aid}: destroyed source must be OBJ")
        if "experimental_fmep" in a and a["experimental_fmep"] is not True:
            raise BridgeError(f"asset {aid}: experimental_fmep must be true if present")
        if (water is not None or a.get("experimental_fmep")) and (isinstance(a.get("manual_lod"), dict) or isinstance(a.get("destructible"), dict)):
            raise BridgeError(f"asset {aid}: Water R51/FMEP assets cannot also use Manual LOD or Destructible")
        if isinstance(a.get("manual_lod"), dict) and isinstance(a.get("destructible"), dict):
            raise BridgeError(f"asset {aid}: retained R62 does not allow Manual LOD and Destructible on one asset")
        if water is not None and a.get("experimental_fmep"):
            raise BridgeError(f"asset {aid}: Water R51 and FMEP cannot share one asset definition")
        fmep_fields = {"fmep_stem", "fmep_material_profile", "fmep_resource_mode", "fmep_resource_rab", "fmep_projected_arrays", "fmep_paint_profile_json"}
        if a.get("experimental_fmep"):
            if doc.get("project", {}).get("allow_experimental_fmep") is not True: raise BridgeError(f"asset {aid}: FMEP requires project.allow_experimental_fmep=true")
            if a.get("asset_kind") != "authored_terrain_mesh" or a.get("material_mode") != "none": raise BridgeError(f"asset {aid}: FMEP requires Terrain with material_mode none")
            allowed_fmep_exts = {".fbx", ".obj"} if (a.get("terrain3d_publication") or mixed_fmep_bundle) else {".fbx"}
            if Path(a["source_mesh_path"]).suffix.lower() not in allowed_fmep_exts:
                raise BridgeError(f"asset {aid}: FMEP V0 source mesh must be FBX" if allowed_fmep_exts == {".fbx"} else f"asset {aid}: FMEP source mesh must be FBX or OBJ")
            if "fmep_stem" in a and not isinstance(a["fmep_stem"], str):
                raise BridgeError(f"asset {aid}.fmep_stem must be a string")
            stem = str(a.get("fmep_stem", ""))
            if not re.fullmatch(r"[a-z0-9_]{16}", stem): raise BridgeError(f"asset {aid}: FMEP requires explicit 16-character lowercase stem")
            profile = a.get("fmep_material_profile")
            if not isinstance(profile, str) or profile not in {"engine_resident_planar_paint_v1", "engine_resident_cap1_v1", "legacy_untextured_diag_v1"}:
                raise BridgeError(f"asset {aid}: unsupported FMEP material profile")
            # Gate 05 FIX2 is a real EDF6 runtime-negative result for cap1:
            # geometry/collision rendered, while the projected material stayed black.
            # Keep that retained backend profile available to research/regression tools,
            # but never let the normal Authoring Suite product path publish it.
            if profile == "engine_resident_cap1_v1":
                raise BridgeError(f"asset {aid}: FMEP engine_resident_cap1_v1 is runtime-negative (Gate 05 FIX2 black projected material); use engine_resident_planar_paint_v1 for authoring or the retained research tools for cap1 diagnostics")
            resource_mode = a.get("fmep_resource_mode")
            if resource_mode == "RAB":
                if a.get("fmep_projected_arrays") is not None: raise BridgeError(f"asset {aid}: FMEP RAB mode excludes projected arrays")
                _validate_path_text(a.get("fmep_resource_rab"), f"asset {aid}.fmep_resource_rab")
                if Path(a["fmep_resource_rab"]).suffix.lower() != ".rab": raise BridgeError(f"asset {aid}.fmep_resource_rab must be RAB")
            elif resource_mode == "PROJECTED_ARRAYS":
                if a.get("fmep_resource_rab") is not None: raise BridgeError(f"asset {aid}: FMEP projected arrays exclude RAB")
                arrays = a.get("fmep_projected_arrays")
                keys = {"color_array", "color_lod_array", "normal_array", "normal_lod_array"}
                if not isinstance(arrays, dict) or set(arrays) != keys: raise BridgeError(f"asset {aid}.fmep_projected_arrays requires exactly four DDS fields")
                for key in keys:
                    _validate_path_text(arrays.get(key), f"asset {aid}.fmep_projected_arrays.{key}")
                    if Path(arrays[key]).suffix.lower() != ".dds": raise BridgeError(f"asset {aid}.fmep_projected_arrays.{key} requires DDS")
            else:
                raise BridgeError(f"asset {aid}: unsupported FMEP resource mode")
            if "fmep_paint_profile_json" in a:
                _validate_path_text(a.get("fmep_paint_profile_json"), f"asset {aid}.fmep_paint_profile_json")
                if Path(a["fmep_paint_profile_json"]).suffix.lower() != ".json": raise BridgeError(f"asset {aid}.fmep_paint_profile_json must be JSON")
                # The retained full-map adapter can validate semantic Paint only
                # against the cardinality of explicit projected DDS arrays. A
                # donor/resource RAB does not expose that source-owned proof and
                # is intentionally rejected before portable staging.
                if resource_mode != "PROJECTED_ARRAYS":
                    raise BridgeError(f"asset {aid}: FMEP semantic paint requires PROJECTED_ARRAYS so color/normal slice cardinality can be validated; resource RAB paint is not source-qualified")
                if profile != "engine_resident_planar_paint_v1":
                    raise BridgeError(f"asset {aid}: FMEP semantic paint is qualified only with engine_resident_planar_paint_v1; diagnostic/cap1 profiles are not product paint paths")
        elif fmep_fields & set(a):
            raise BridgeError(f"asset {aid}: stray FMEP fields without experimental_fmep opt-in")
        asset_by_id[aid.casefold()] = a
    # The retained R82 generators reject missing/terrain/specialized module
    # assets only after prepare_project has staged portable files. Resolve
    # their references against the same authored Shared Asset table here,
    # before direct Build can mutate the Map Source directory.
    def _require_generator_static_asset(value: str, label: str, *, strip: bool = False) -> None:
        key = (value.strip() if strip else value).casefold()
        referenced = asset_by_id.get(key)
        if (referenced is None or referenced["asset_kind"] != "authored_static_mesh"
                or any(referenced.get(field) for field in (
                    "water", "water_surface_r51", "manual_lod", "destructible", "experimental_fmep"))):
            raise BridgeError(f"{label} must resolve to an ordinary authored-static asset")

    if isinstance(scatter, dict) and scatter["sets"]:
        nav = doc["project"].get("fresh_navmesh") or {}
        if nav.get("enabled") is not True:
            raise BridgeError("Static Scatter requires Fresh NavMesh to be enabled")
        for index, entry in enumerate(scatter["sets"]):
            _require_generator_static_asset(entry["asset_ref"], f"static_scatter.sets[{index}].asset_ref")
    for index, stack in enumerate(stacks):
        for field in ("base_asset_id", "top_asset_id"):
            value = stack.get(field, "")
            if value.strip():
                _require_generator_static_asset(value, f"building_stacks[{index}].{field}", strip=True)
        for j, value in enumerate(stack.get("middle_asset_ids") or []):
            _require_generator_static_asset(value, f"building_stacks[{index}].middle_asset_ids[{j}]", strip=True)
    # Reuse the retained R82/R8 planners for semantic range and topology
    # checks. These are the actual contracts consumed by apply_generators,
    # not parallel rules guessed from the source schema.
    if isinstance(scatter, dict) and scatter["sets"]:
        core_name = "_suite_scatter_source_preflight"
        core = sys.modules.get(core_name)
        if core is None:
            core_path = Path(__file__).resolve().parent / "edf6_map_tools/Backend/Core/static_scatter_core.py"
            spec = importlib.util.spec_from_file_location(core_name, core_path)
            if spec is None or spec.loader is None:
                raise BridgeError(f"retained R82 Scatter contract missing: {core_path}")
            core = importlib.util.module_from_spec(spec)
            sys.modules[core_name] = core
            spec.loader.exec_module(core)
        scatter_spec = dict(scatter)
        scatter_spec.setdefault("schema", core.SCHEMA)
        checked = core.validate_spec(scatter_spec)
        if checked["status"] != "PASS":
            raise BridgeError("Static Scatter source invalid: " + "; ".join(checked["errors"]))
    stack_plans = []
    if stacks:
        core_name = "_suite_stack_source_preflight"
        core = sys.modules.get(core_name)
        if core is None:
            core_path = Path(__file__).resolve().parent / "edf6_map_tools/building_stack_core.py"
            spec = importlib.util.spec_from_file_location(core_name, core_path)
            if spec is None or spec.loader is None:
                raise BridgeError(f"retained R8 Building Stack contract missing: {core_path}")
            core = importlib.util.module_from_spec(spec)
            sys.modules[core_name] = core
            spec.loader.exec_module(core)
        for index, stack in enumerate(stacks):
            rotation = stack.get("rotation_deg", [0, 0, 0])
            if abs(float(rotation[0])) > 1e-6 or abs(float(rotation[2])) > 1e-6:
                raise BridgeError(f"building_stacks[{index}] supports a yaw-only root rotation")
            try:
                stack_plan = core.build_stack_plan(
                    levels=stack.get("levels", stack.get("level_count", 1)),
                    level_height=stack.get("level_height", 3.0),
                    has_base=bool(stack.get("base_asset_id")),
                    middle_variants=len(stack.get("middle_asset_ids") or []),
                    has_top=bool(stack.get("top_asset_id")),
                    pattern=str(stack.get("pattern", stack.get("middle_plan", "A_ONLY"))).strip().upper(),
                    seed=stack.get("seed", 0),
                    yaw_step_degrees=stack.get("yaw_step_degrees", stack.get("yaw_per_level_deg", 0.0)),
                )
            except (ValueError, TypeError, OverflowError) as exc:
                raise BridgeError(f"building_stacks[{index}]: {exc}") from exc
            stack_plans.append(stack_plan)
    # All three placement producers publish into one case-insensitive ID
    # namespace. Their generated spellings are deterministic even before
    # NAV geometry exists; reject collisions before either generator writes
    # Navigation/ or Authoring/ sidecars.
    used_instance_ids = {row["instance_id"].casefold() for row in doc.get("objects", [])}

    def _claim_generated_instance_id(instance_id: str) -> None:
        key = instance_id.casefold()
        if key in used_instance_ids:
            raise BridgeError(f"generated instance id collides with another authored or generated placement: {instance_id!r}")
        used_instance_ids.add(key)

    if isinstance(scatter, dict):
        for entry in scatter["sets"]:
            prefix = entry.get("instance_prefix") or entry["id"]
            for n in range(1, entry["count"] + 1):
                _claim_generated_instance_id(f"{prefix}_{n:05d}")
    for stack, plan in zip(stacks, stack_plans):
        stack_id = stack.get("id", stack.get("stack_id", "")).strip()
        for floor in plan:
            _claim_generated_instance_id(f"{stack_id}_{floor.role.lower()}_{floor.level:04d}")
    # Match the bounded retained runtime builders at the canonical Map Source
    # validation boundary.  Do not let an authored source pass Validate only to
    # fail later after portable staging / R51 or R60 overlay preparation.
    direct_objects = doc.get("objects", [])
    water_defs = [a for a in defs if isinstance(a.get("water") or a.get("water_surface_r51"), dict)]
    for water_asset in water_defs:
        water_id = str(water_asset["asset_id"])
        placements = [row for row in direct_objects
                      if str(row.get("asset_id", "")).casefold() == water_id.casefold()]
        if not placements:
            raise BridgeError(f"asset {water_id}: Water R51 requires at least one direct authored placement")
        for row in placements:
            rotation = row.get("rotation_deg", [0, 0, 0])
            scale = row.get("scale", [1, 1, 1])
            if abs(float(rotation[0])) > 1e-6 or abs(float(rotation[2])) > 1e-6:
                raise BridgeError(f"asset {water_id}: Water R51 placement {row.get('instance_id')!r} allows yaw only; pitch/roll must be zero")
            if any(abs(float(v) - 1.0) > 1e-6 for v in scale):
                raise BridgeError(f"asset {water_id}: Water R51 placement {row.get('instance_id')!r} requires unit scale; resize the source mesh instead")

    for destructible_asset in (a for a in defs if isinstance(a.get("destructible"), dict)):
        destructible_id = str(destructible_asset["asset_id"])
        placements = [row for row in direct_objects
                      if str(row.get("asset_id", "")).casefold() == destructible_id.casefold()]
        if len(placements) != 1:
            raise BridgeError(f"asset {destructible_id}: bounded Destructible R60 requires exactly one direct authored placement")
        row = placements[0]
        rotation = row.get("rotation_deg", [0, 0, 0])
        scale = row.get("scale", [1, 1, 1])
        if any(abs(float(v)) > 1e-6 for v in rotation):
            raise BridgeError(f"asset {destructible_id}: bounded Destructible R60 placement requires zero rotation")
        if any(abs(float(v) - 1.0) > 1e-6 for v in scale):
            raise BridgeError(f"asset {destructible_id}: bounded Destructible R60 placement requires unit scale")

    fmep_defs = [a for a in defs if a.get("experimental_fmep") is True]
    if (mixed_fmep_offline or mixed_fmep_bundle) and not fmep_defs:
        raise BridgeError("mixed Field requires exactly one Field Shared Asset")
    if fmep_defs:
        fmep = fmep_defs[0]
        placements = doc.get("objects", [])
        if mixed_fmep_offline or mixed_fmep_bundle:
            if len(fmep_defs) != 1 or len(defs) < 2:
                raise BridgeError("mixed Field offline requires one Field and at least one authored Static Shared Asset")
            if (fmep.get("fmep_material_profile") != "engine_resident_planar_paint_v1"
                    or fmep.get("fmep_resource_mode") != "PROJECTED_ARRAYS"
                    or not fmep.get("fmep_paint_profile_json")):
                raise BridgeError("mixed Field offline requires planar Paint with four projected arrays and explicit semantic Paint JSON")
            if mixed_fmep_offline:
                scatter = doc.get("static_scatter")
                has_scatter = bool(scatter.get("sets")) if isinstance(scatter, dict) else bool(scatter)
                if has_scatter or any(doc.get(key) for key in ("building_stacks", "native_grass_regions", "collapse_groups")):
                    raise BridgeError("mixed Field offline excludes generated Stack/Scatter/Grass/Collapse until composition is qualified")
                if any((a["asset_kind"] != "authored_static_mesh" or a.get("water") or a.get("water_surface_r51")
                       or a.get("manual_lod") or a.get("destructible")
                       or not (a.get("material_bindings") or (a.get("material_mode") in {"standard_pbr_static_v1", "pbr_alpha_cutout_v1", "pbr_emissive_v1", "pbr_alpha_blend_v1", "glass_v1"}
                           and all(a.get(field) for field in MATERIAL_FIELDS))))
                       for a in defs if a is not fmep):
                    raise BridgeError("mixed Field offline supports only ordinary Static meshes with explicit Standard PBR DDS materials")
            if (any(row.get("kind") not in AUTHORED_MESH_KINDS and row.get("kind") != "native_prop_v2" for row in placements)
                    or sum(str(row.get("asset_id", "")).casefold() == str(fmep["asset_id"]).casefold()
                           for row in placements) != 1
                    or not any(str(row.get("asset_id", "")).casefold() != str(fmep["asset_id"]).casefold()
                               for row in placements)):
                raise BridgeError("mixed Field offline requires one Field placement and at least one ordinary Static or Native placement")
            field_placement = next(row for row in placements if str(row.get("asset_id", "")).casefold() == str(fmep["asset_id"]).casefold())
        else:
            if len(fmep_defs) != 1 or len(defs) != 1:
                raise BridgeError("FMEP dedicated V0 requires exactly one Shared Asset total (no static/native Shared Asset mixing)")
            if (not isinstance(placements, list) or len(placements) != 1
                    or placements[0].get("kind") != "authored_terrain_mesh"
                    or str(placements[0].get("asset_id", "")).casefold() != str(fmep["asset_id"]).casefold()):
                raise BridgeError("FMEP dedicated V0 requires exactly one Terrain placement total")
            if doc.get("building_stacks"):
                raise BridgeError("FMEP dedicated V0 cannot include Building Stack generated placements")
            field_placement = placements[0]
        scale = field_placement.get("scale", [1, 1, 1])
        if (not isinstance(scale, list) or len(scale) != 3 or any(not _is_num(v) or float(v) <= 0 for v in scale)
                or max(abs(float(scale[i]) - float(scale[0])) for i in (1, 2)) > 1e-6):
            raise BridgeError("FMEP mixed Field placement requires one uniform positive placement scale" if (mixed_fmep_offline or mixed_fmep_bundle)
                              else "FMEP dedicated V0 requires one uniform positive placement scale")
    material_ids = {}
    for i, a in enumerate(defs):
        if isinstance(a.get("water") or a.get("water_surface_r51"), dict) or a.get("experimental_fmep"): mid = None
        elif all(a.get(f) for f in MATERIAL_FIELDS):
            mid = str(a.get("material_id") or ("material_" + hashlib.sha256(a["asset_id"].encode()).hexdigest()[:12])).casefold()
            # Reused material IDs must agree on the *entire* 3- or 5-slot
            # source image signature. The old comparison ignored Terrain UV1/UV2.
            slots = (*MATERIAL_FIELDS, *(("occlusion_path", "dirt_path") if a.get("material_mode") == "terrain_pbr_3uv_v1" else ()))
            signature = (a.get("material_mode"), *(str(a[f]) for f in slots))
            if mid in material_ids and material_ids[mid] != signature: raise BridgeError(f"assets[{i}] conflicting material definition for material_id {mid!r}")
            material_ids[mid] = signature
    for i, row in enumerate(doc["objects"]):
        if row.get("kind") in AUTHORED_MESH_KINDS:
            if row["kind"] == "authored_static_mesh" and row.get("navigation_group") is not None:
                raise BridgeError(f"objects[{i}].navigation_group is only valid for Terrain")
            if not isinstance(row.get("asset_id"), str):
                raise BridgeError(f"objects[{i}].asset_id must be a string")
            aid = str(row.get("asset_id", "")).casefold()
            if aid not in asset_by_id: raise BridgeError(f"objects[{i}] unresolved Shared Asset reference {row.get('asset_id')!r}")
            a = asset_by_id[aid]
            if row["kind"] != a["asset_kind"]: raise BridgeError(f"objects[{i}] kind does not match asset definition")
            if a["asset_kind"] == "authored_terrain_mesh" and not str(row.get("navigation_group", a.get("navigation_group", ""))).strip():
                raise BridgeError(f"objects[{i}].navigation_group is required for Terrain")
            if "basis" in row:
                # The historical direct Bridge permits missing owner metadata;
                # an explicitly frozen-importer owner may not carry Godot basis.
                if "source_owner" in doc and doc["source_owner"] != "Godot / EDF6 Authoring Suite":
                    raise BridgeError(f"objects[{i}].basis requires Godot source_owner")
                b = row["basis"]
                if not isinstance(b, list) or len(b) != 3 or any(not isinstance(c, list) or len(c) != 3 or any(not _is_num(x) for x in c) for c in b):
                    raise BridgeError(f"objects[{i}].basis must be three finite column vectors")
                cols = [[float(x) for x in c] for c in b]
                lens = [math.sqrt(sum(x*x for x in c)) for c in cols]
                scale = [float(x) for x in row.get("scale", [1,1,1])]
                if any(length <= 0 or abs(length-scale[j]) > 1e-4 for j,length in enumerate(lens)):
                    raise BridgeError(f"objects[{i}].basis column lengths must match placement scale")
                if any(abs(sum(cols[a][k]*cols[b][k] for k in range(3)) / (lens[a]*lens[b])) > 1e-4 for a,b in ((0,1),(0,2),(1,2))):
                    raise BridgeError(f"objects[{i}].basis may not contain shear")
                det = cols[0][0]*(cols[1][1]*cols[2][2]-cols[1][2]*cols[2][1])-cols[1][0]*(cols[0][1]*cols[2][2]-cols[0][2]*cols[2][1])+cols[2][0]*(cols[0][1]*cols[1][2]-cols[0][2]*cols[1][1])
                if det <= 0: raise BridgeError(f"objects[{i}].basis may not be mirrored")
                expected = _godot_source_basis_columns(row["rotation_deg"], scale)
                if any(abs(cols[j][k] - expected[j][k]) > 1e-3
                       for j in range(3) for k in range(3)):
                    raise BridgeError(f"objects[{i}].basis must match ZYX Euler/scale source transform")
    # The retained Godot scene importer publishes each source definition and
    # placement as a direct child. Distinct instance_id values do not prevent
    # two explicit object_name values (or an asset/region node) from colliding
    # after Godot's case-folded child-name resolution. Keep direct Validate and
    # Build in agreement with the existing TSCN converter before any staging.
    scene_child_names = [a["asset_id"] + " Asset" for a in defs]
    if isinstance(scatter, dict):
        scene_child_names.extend("Static Scatter " + entry["id"] for entry in scatter["sets"])
    scene_child_names.extend("Building Stack " + stack.get("id", stack.get("stack_id", "")) for stack in stacks)
    scene_child_names.extend("Collapse Group " + group["group_id"] for group in doc.get("collapse_groups", []))
    scene_child_names.extend(row.get("object_name", row["instance_id"]) for row in doc["objects"])
    scene_child_names.extend(region["name"] for region in doc.get("native_grass_regions", []))
    if len(scene_child_names) != len({name.casefold() for name in scene_child_names}):
        raise BridgeError("Map Source has colliding Godot scene child names")
    pending = []
    if sum(1 for a in defs if isinstance(a.get("water") or a.get("water_surface_r51"), dict)) > 1:
        raise BridgeError("recovered Water R51 supports exactly one distinct water asset per map")
    pending_reasons = {"Water R51":"R51 offline-qualified; EDF6 runtime pending.","Manual LOD R60":"R60 source contract only; runtime-source/EDF6 pending.","Destructible R60":"R60/R62 bounded authoring; HEIGEN/runtime-source/EDF6 pending.","Experimental FMEP V0":"Experimental material/runtime pending; cap1 is runtime-negative."}
    for a in defs:
        for k, label in (("water", "Water R51"), ("water_surface_r51", "Water R51"), ("manual_lod", "Manual LOD R60"), ("destructible", "Destructible R60"), ("experimental_fmep", "Experimental FMEP V0")):
            if isinstance(a.get(k), dict) or a.get(k) is True:
                if label not in pending_reasons: continue
                item={"feature":label,"asset_id":a["asset_id"],"status":"PENDING_RUNTIME","reason":pending_reasons[label]}
                if item not in pending: pending.append(item)
    if doc.get("collapse_groups"): pending.append({"feature":"Collapse R60/R62","status":"PENDING_RUNTIME","reason":"R62 preparation only; HEIGEN/runtime-source/EDF6 pending."})
    if doc.get("native_grass_regions"):
        pending.append({"feature": "Native Grass R53", "status": "PENDING_RUNTIME", "reason": "EDF6 grass rendering pending."})
    return {"status": "PASS", "blocking_errors": [], "runtime_pending": pending}

def _terrain3d_preflight(doc: dict, path: Path, *, verify_derived: bool = True) -> list[dict]:
    # Source-side dependency proof only; no frozen Map Tools edits.
    helper = Path(__file__).resolve().with_name("authoring_suite_terrain3d_freshness.py")
    if not helper.is_file():
        raise BridgeError(f"Terrain3D source freshness helper missing: {helper}")
    spec = importlib.util.spec_from_file_location("authoring_suite_terrain3d_freshness", helper)
    freshness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(freshness)
    try:
        return freshness.validate_publications(doc, path, verify_derived=verify_derived)
    except freshness.Terrain3DFreshnessError as exc:
        raise BridgeError(f"Terrain3D freshness preflight: {exc}") from exc

def load_source(path: Path, *, verify_derived: bool = True) -> dict:
    try: doc = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_reject_duplicate_json_keys,
                          parse_constant=_reject_nonstandard_json_constant)
    except Exception as e: raise BridgeError(f"map source JSON could not be read: {e}") from e
    if not isinstance(doc, dict): raise BridgeError("map source JSON root must be an object")
    if doc.get("schema") != SOURCE_SCHEMA: raise BridgeError(f"unsupported map source schema: {doc.get('schema')!r}")
    if doc.get("axis") != "Y_UP" or doc.get("units") != "metres": raise BridgeError("POC Map Source must use Y_UP/metres")
    p = doc.get("project")
    if not isinstance(p, dict): raise BridgeError("map source project must be an object")
    spec = _weather_source_spec(p)
    if spec["mode"] == "source_profile":
        # Resolve before output mutation, including inspect and build paths.
        for field in WEATHER_SOURCE_FIELDS:
            source_file = Path(p[field])
            resolved = (source_file if source_file.is_absolute() else path.parent / source_file).resolve()
            if not resolved.is_file():
                raise BridgeError(f"project.{field}: source weather file not found: {p[field]}")
    validate_source(doc)
    _terrain3d_preflight(doc, path, verify_derived=verify_derived)
    return doc

def _exact_error_mentions(error: str, identifier: str) -> bool:
    """Match identifiers only in the explicit asset/instance reference forms."""
    if not identifier:
        return False
    quoted = re.search(r"(?<![\w.-])(['\"])" + re.escape(identifier) + r"\1(?![\w.-])", error, re.IGNORECASE)
    # K52: texture/geometry IO errors name `asset ID.field:` rather than the
    # earlier `asset ID:` form. Match only actual source-owned fields: do not
    # accidentally select asset `A` from an unrelated `asset A.foo` token.
    asset_ref = re.search(r"\basset\s+" + re.escape(identifier) +
                          r"(?=[:\s]|\.(?:source_mesh_path|collision_mesh_path|navigation_mesh_path|albedo_path|normal_path|packed_path|occlusion_path|dirt_path):)",
                          error, re.IGNORECASE)
    instance_ref = re.search(r"\binstance(?:_id)?\s+" + re.escape(identifier) + r"(?=[:\s])", error, re.IGNORECASE)
    return quoted is not None or asset_ref is not None or instance_ref is not None

def _inspect_asset_use_counts(source: dict, project: dict) -> list[dict]:
    """Report final project use counts, retaining source definition ordering."""
    instances = project.get("instances", []) if isinstance(project, dict) else []
    counts = {}
    for row in instances if isinstance(instances, list) else []:
        if not isinstance(row, dict):
            continue
        aid = row.get("asset_ref")
        if isinstance(aid, str) and aid:
            folded = aid.casefold()
            counts[folded] = counts.get(folded, 0) + 1
    source_assets = source.get("assets", []) if isinstance(source, dict) else []
    source_assets = source_assets if isinstance(source_assets, list) else []
    asset_info = {}
    if isinstance(source_assets, list):
        for i, asset in enumerate(source_assets):
            if not isinstance(asset, dict) or not isinstance(asset.get("asset_id"), str):
                continue
            aid = asset["asset_id"]
            folded = aid.casefold()
            asset_info.setdefault(folded, {"source_index": i, "asset_id": aid})
    project_assets = project.get("assets", []) if isinstance(project, dict) else []
    project_assets = project_assets if isinstance(project_assets, list) else []
    if isinstance(project_assets, list):
        for asset in project_assets:
            if not isinstance(asset, dict) or not isinstance(asset.get("id"), str):
                continue
            aid = asset["id"]
            folded = aid.casefold()
            asset_info.setdefault(folded, {"source_index": None, "asset_id": aid})
    return [
        {**info, "placement_count": counts.get(folded, 0)}
        for folded, info in asset_info.items()
    ]

def _inspect_diagnostics(errors: list[str], source: dict, project: dict | None = None) -> list[dict]:
    """Enrich legacy errors with exact, stable source rows when they can be identified."""
    objects = source.get("objects", []) if isinstance(source, dict) else []
    assets = source.get("assets", []) if isinstance(source, dict) else []
    objects = objects if isinstance(objects, list) else []
    assets = assets if isinstance(assets, list) else []
    use_counts = ({str(row["asset_id"]).casefold(): row["placement_count"]
                  for row in _inspect_asset_use_counts(source, project) if row.get("asset_id")}
                  if project is not None else {})
    result = []
    for error in errors:
        object_indices = {int(i) for i in re.findall(r"\bobjects\[(\d+)\]", error)}
        asset_indices = {int(i) for i in re.findall(r"\bassets\[(\d+)\]", error)}
        object_hints = []
        for i, row in enumerate(objects):
            if not isinstance(row, dict): row = {}
            iid = str(row.get("instance_id", ""))
            aid = str(row.get("asset_id", ""))
            if i in object_indices or (iid and _exact_error_mentions(error, iid)):
                hint = {"source_index": i}
                if iid: hint["instance_id"] = iid
                if row.get("object_name"): hint["object_name"] = row["object_name"]
                if aid: hint["asset_id"] = aid
                object_hints.append(hint)
        asset_hints = []
        source_locations = []
        for i, row in enumerate(assets):
            if not isinstance(row, dict): row = {}
            aid = str(row.get("asset_id", ""))
            if i in asset_indices or (aid and _exact_error_mentions(error, aid)):
                hint = {"source_index": i}
                if project is not None:
                    hint["placement_count"] = use_counts.get(aid.casefold(), 0)
                if aid: hint["asset_id"] = aid
                asset_hints.append(hint)
                for field in ("source_mesh_path", "collision_mesh_path", "navigation_mesh_path",
                              "albedo_path", "normal_path", "packed_path", "occlusion_path", "dirt_path"):
                    if aid and f"asset {aid}.{field}:" in error:
                        source_locations.append({"source_path": f"assets[{i}].{field}",
                                                 "source_file": str(row.get(field, ""))})
        diagnostic = {"code": "SOURCE_VALIDATION_ERROR", "severity": "error", "message": error,
                      "source_object_hints": object_hints, "source_asset_hints": asset_hints}
        if len(source_locations) == 1:
            diagnostic.update(source_locations[0])
        result.append(diagnostic)
    return result

def _portable_file(source_path: str, source_root: Path, project_root: Path, relative: str) -> str:
    raw = Path(source_path)
    src = (raw if raw.is_absolute() else source_root / raw).resolve()
    if not src.is_file(): raise BridgeError(f"portable source file is missing: {source_path}")
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts: raise BridgeError(f"unsafe generated path: {relative}")
    dst = project_root / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        tmp = dst.with_name(dst.name + ".suite-tmp")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    return rel.as_posix()

def _stage_weather_sources(source: dict, source_path: Path, project_root: Path) -> dict:
    spec = _weather_source_spec(source["project"])
    if spec["mode"] != "source_profile":
        return spec
    staged = dict(spec)
    for source_key, dest_key, dest_path in (
        ("weather_profile_json", "profile_json", "Weather/source_profile.json"),
        ("weather_local_rmpa_json", "local_rmpa_json", "Weather/local_rmpa.json"),
        ("weather_resource_rab", "resource_rab", "Weather/resources.rab"),
    ):
        staged[dest_key] = _portable_file(source["project"][source_key], source_path.parent, project_root, dest_path)
    return staged

KNOWN_SGOTT_FILES = ("globals.js", "package.json")
KNOWN_SGOTT_DIRS = ("converters", "helpers", "node_modules")

def _stage_portable_sgott(source_path: str, source_root: Path, project_root: Path) -> str:
    raw = Path(source_path)
    src = (raw if raw.is_absolute() else source_root / raw).resolve()
    is_dir_source = src.is_dir()
    if is_dir_source:
        src = src / "sgott.js"
    if not src.is_file():
        raise BridgeError(f"portable source file is missing: {source_path}")

    pkg_dir = src.parent
    has_siblings = (
        is_dir_source
        or any((pkg_dir / f).is_file() for f in KNOWN_SGOTT_FILES)
        or any((pkg_dir / d).is_dir() for d in KNOWN_SGOTT_DIRS)
    )

    if not has_siblings:
        return _portable_file(str(src), source_root, project_root, "Authoring/sgott.js")

    authoring_dir = project_root / "Authoring"
    authoring_dir.mkdir(parents=True, exist_ok=True)
    target_pkg_dir = Path(tempfile.mkdtemp(prefix="sgott-", dir=authoring_dir))
    rel_entry = (target_pkg_dir.relative_to(project_root) / "sgott.js").as_posix()

    shutil.copy2(src, target_pkg_dir / "sgott.js")

    for fname in KNOWN_SGOTT_FILES:
        sfile = pkg_dir / fname
        if sfile.is_file() and not sfile.is_symlink():
            shutil.copy2(sfile, target_pkg_dir / fname)

    for dname in KNOWN_SGOTT_DIRS:
        sdir = pkg_dir / dname
        if sdir.is_dir() and not sdir.is_symlink():
            shutil.copytree(
                sdir,
                target_pkg_dir / dname,
                symlinks=False,
                ignore=lambda d, entries: [e for e in entries if (Path(d) / e).is_symlink()],
            )

    return rel_entry

def _portable_assets(source: dict, source_path: Path, project_root: Path, map_tools_root: Path) -> dict:
    copied = {}
    multi_material_sources = {}
    for a in source.get("assets", []):
        aid = a["asset_id"]
        def copy_field(field, target):
            if not a.get(field):
                return None
            try:
                return _portable_file(a[field], source_path.parent, project_root, target)
            except BridgeError as exc:
                raise BridgeError(f"asset {aid}.{field}: {exc}") from exc
        ext = Path(a["source_mesh_path"]).suffix.lower()
        if ext not in {".obj", ".fbx"}: raise BridgeError(f"asset {aid}: source mesh must be OBJ or FBX")
        stem = hashlib.sha256(aid.encode()).hexdigest()[:12]
        material_token = str(a.get("material_id") or aid)
        material_stem = hashlib.sha256(material_token.encode("utf-8")).hexdigest()[:12]
        row = dict(a)
        row["_source_rel"] = copy_field("source_mesh_path", f"Source/{stem}{ext}")
        if a.get("collision_mode") == "source_mesh":
            cext = Path(a["collision_mesh_path"]).suffix.lower()
            if cext not in {".obj", ".fbx"}: raise BridgeError(f"asset {aid}: collision source must be OBJ or FBX")
            row["_collision_rel"] = copy_field("collision_mesh_path", f"Source/{stem}__collision{cext}")
        def stage_texture_slot(raw_str: str, *, field_label: str, name: str, material_token: str, mat_stem: str) -> str:
            raw_path = Path(raw_str)
            ext = raw_path.suffix.casefold()
            if ext not in {".dds", ".png", ".tga"}:
                raise BridgeError(f"asset {aid}.{field_label}: use DDS, PNG or TGA (opaque R5 only)")
            compiled_rel = f"Textures/{mat_stem}-{name}.dds"
            if ext == ".dds":
                return _portable_file(raw_str, source_path.parent, project_root, compiled_rel)
            # Bforartists R5 source-aware authoring contract: PNG/TGA must
            # belong to the editable project, not an arbitrary external path.
            source_root = source_path.parent.resolve()
            original = (raw_path if raw_path.is_absolute() else source_root / raw_path).resolve()
            if not original.is_relative_to(source_root):
                raise BridgeError(f"asset {aid}.{field_label}: PNG/TGA source must be project-owned")
            try:
                source_rel = _portable_file(raw_str, source_root, project_root,
                                            f"SourceTextures/{mat_stem}-{name}{ext}")
            except BridgeError as exc:
                raise BridgeError(f"asset {aid}.{field_label}: {exc}") from exc
            role = {"albedo": "color", "normal": "normal", "packed": "mask",
                    "occlusion": "mask", "dirt": "color"}[name]
            # Import the retained dependency-free R5 codec, never Bforartists/bpy.
            source_textures = importlib.import_module(f"{map_tools_root.name}.source_texture_v1_recovered")
            target = project_root / compiled_rel
            try:
                rep = source_textures.compile_source(project_root / source_rel, target,
                                                      role=role, allow_alpha=False)
            except Exception as e:
                target.unlink(missing_ok=True)  # Never leave a stale DDS after failure.
                raise BridgeError(f"asset {aid}.{field_label}: source texture compile failed: {e}") from e
            source_tex_rows.append({"asset_id": aid, "material_id": material_token,
                                    "slot": name, "role": role, "source": source_rel,
                                    "source_sha256": rep["source_sha256"],
                                    "dds": compiled_rel, "dds_sha256": rep["sha256"],
                                    "width": rep["width"], "height": rep["height"],
                                    "mips": rep["mips"], "status": "COMPILED"})
            return compiled_rel

        source_tex_rows = []
        for field, name in (("albedo_path", "albedo"), ("normal_path", "normal"), ("packed_path", "packed"),
                            ("occlusion_path", "occlusion"), ("dirt_path", "dirt")):
            if not a.get(field):
                continue
            row[f"_{name}_rel"] = stage_texture_slot(
                a[field], field_label=field, name=name,
                material_token=material_token, mat_stem=material_stem,
            )
        if a.get("material_bindings"):
            portable_bindings = {}
            for slot, binding in a["material_bindings"].items():
                mid = binding["material_id"]
                key = mid.casefold()
                contents = tuple(hashlib.sha256((Path(binding[f]) if Path(binding[f]).is_absolute() else source_path.parent / binding[f]).resolve().read_bytes()).hexdigest() for f in MATERIAL_FIELDS)
                previous = multi_material_sources.get(key)
                if previous is not None and previous != (mid, binding["material_mode"], contents):
                    raise BridgeError(f"material_id {mid!r} is reused with different casing, mode, or texture inputs")
                multi_material_sources[key] = (mid, binding["material_mode"], contents)
                digest = hashlib.sha256(mid.encode("utf-8")).hexdigest()[:12]
                staged = {"material_id": mid, "material_mode": binding["material_mode"]}
                for field, channel in (("albedo_path", "albedo"), ("normal_path", "normal"), ("packed_path", "packed")):
                    staged[field] = stage_texture_slot(
                        binding[field], field_label=f"material_bindings[{slot!r}].{field}",
                        name=channel, material_token=mid, mat_stem=digest,
                    )
                portable_bindings[slot] = staged
            row["_material_bindings_portable"] = portable_bindings
        row["_source_texture_rows"] = source_tex_rows
        if a.get("navigation_mesh_path"):
            if Path(a["navigation_mesh_path"]).suffix.lower() != ".obj": raise BridgeError(f"asset {aid}: dedicated navigation source must be OBJ")
            row["_navigation_rel"] = copy_field("navigation_mesh_path", f"Navigation/{stem}.obj")
        if isinstance(a.get("manual_lod"), dict):
            lod = a["manual_lod"].get("source_mesh_path")
            _validate_path_text(lod, f"asset {aid}.manual_lod.source_mesh_path")
            row["_lod_rel"] = _portable_file(lod, source_path.parent, project_root, f"Source/{stem}__lod{Path(lod).suffix.lower()}")
        if isinstance(a.get("destructible"), dict):
            destroyed = a["destructible"].get("destroyed_mesh_path")
            _validate_path_text(destroyed, f"asset {aid}.destructible.destroyed_mesh_path")
            dext = Path(destroyed).suffix.lower()
            # `ext` above is reused by the source texture loop (often .dds).
            # Destruction eligibility depends on the intact *mesh* suffix.
            if Path(a["source_mesh_path"]).suffix.lower() != ".obj" or dext != ".obj": raise BridgeError(f"asset {aid}: bounded Destructible R60 requires intact and destroyed OBJ sources")
            row["_destroyed_rel"] = _portable_file(destroyed, source_path.parent, project_root, f"Destructible/Sources/{stem}__destroyed.obj")
        water = a.get("water") or a.get("water_surface_r51")
        if isinstance(water, dict):
            bubble = str(water.get("bubble_texture", "water-bubble.dds"))
            normal = str(water.get("normal_texture", "water-n.dds"))
            for field, resource in (("bubble_source", bubble), ("bubble_lod_source", water_impl_lod_name(bubble)), ("normal_source", normal), ("normal_lod_source", water_impl_lod_name(normal))):
                _validate_path_text(water.get(field), f"asset {aid}.water.{field}")
                rel = _portable_file(water[field], source_path.parent, project_root, f"Textures/{resource}")
                row[f"_{field}_rel"] = rel
        if a.get("experimental_fmep"):
            if a.get("fmep_resource_mode") == "RAB":
                row["_fmep_rab_rel"] = _portable_file(a.get("fmep_resource_rab", ""), source_path.parent, project_root, f"FieldTerrain/{stem}/resources.rab")
            else:
                raw_arrays = a.get("fmep_projected_arrays") or {}
                for field, key in (("color_array", "color"), ("color_lod_array", "color_lod"), ("normal_array", "normal"), ("normal_lod_array", "normal_lod")):
                    _validate_path_text(raw_arrays.get(field), f"asset {aid}.fmep_projected_arrays.{field}")
                    row[f"_fmep_{key}_rel"] = _portable_file(raw_arrays[field], source_path.parent, project_root, f"FieldTerrain/{stem}/{key}.dds")
                if a.get("fmep_paint_profile_json"):
                    row["_fmep_paint_rel"] = _portable_file(a["fmep_paint_profile_json"], source_path.parent, project_root, f"FieldTerrain/{stem}/paint_layers.json")
        copied[aid.casefold()] = row
    if source.get("project", {}).get("allow_experimental_fmep"):
        sgott = source.get("project", {}).get("fmep_sgott_path")
        _validate_path_text(sgott, "project.fmep_sgott_path")
        copied["_fmep_sgott_rel"] = _stage_portable_sgott(sgott, source_path.parent, project_root)
    return copied

def water_impl_lod_name(resource):
    if not isinstance(resource, str) or not resource.lower().endswith(".dds") or "/" in resource or "\\" in resource:
        raise BridgeError("Water texture resource must be a DDS basename")
    return resource[:-4] + ".lod.dds"

def build_project_doc(source, pm, *, game_root=None, cache_root=None, native_cache_v2=None, portable_assets=None, project_root=None):
    # Start from the R1 canonical project (compatibility defaults and V2 bindings).
    r1 = json.loads(json.dumps(source))
    if not r1.get("objects") and source.get("building_stacks"):
        r1["objects"] = [{"instance_id":"_stack_validation_anchor","kind":"authored_static_box","position":[0,0,0],"rotation_deg":[0,0,0],"scale":[1,1,1]}]
    if source.get("objects"):
        r1["objects"] = [dict(row, kind=("authored_terrain_box" if row.get("kind") == "authored_terrain_mesh" else "authored_static_box"), collision_mode="render_mesh", navigation_group=row.get("navigation_group", "ground")) if row.get("kind") in AUTHORED_MESH_KINDS else row for row in source["objects"]]
    project, authoring = _build_project_doc_r1(r1, pm, game_root=game_root, cache_root=cache_root, native_cache_v2=native_cache_v2)
    # Replace generated R1 boxes with shared asset definitions and placements.
    box_ids = {"poc_terrain_box_render", "poc_static_box_render"}
    keep_box_ids = {"poc_terrain_box_render" if row.get("kind") == "authored_terrain_box" else "poc_static_box_render" for row in source["objects"] if row.get("kind") in {"authored_terrain_box", "authored_static_box"}}
    project["assets"] = [a for a in project["assets"] if a.get("id") not in box_ids or a.get("id") in keep_box_ids]
    if not keep_box_ids: project["materials"].pop(GENERATED_BOX_MATERIAL_ID, None)
    if portable_assets is None: portable_assets = {a["asset_id"].casefold(): a for a in source.get("assets", [])}
    additions = []
    semantic = []
    for a in source.get("assets", []):
        ca = portable_assets.get(a["asset_id"].casefold(), a)
        aid = a["asset_id"]
        bindings = ca.get("_material_bindings_portable") if a.get("material_bindings") else None
        if bindings:
            mid = None
            for binding in bindings.values():
                material_id = binding["material_id"]
                mat_kind = binding["material_mode"]
                third_slot = "mask" if mat_kind == "legacy_static_noao_v1" else "packed"
                sources = tuple(binding[field] for field in MATERIAL_FIELDS)
                prior = project["materials"].get(material_id)
                if prior and (prior.get("kind") != mat_kind or tuple(prior.get("source_files", {}).get(f) for f in ("albedo", "normal", third_slot)) != sources):
                    raise BridgeError(f"conflicting multi-material definition for material_id {material_id!r}")
                project["materials"][material_id] = pm.material_record(mat_kind, *(Path(x).name for x in sources), *sources)
        elif isinstance(a.get("water") or a.get("water_surface_r51"), dict) or a.get("experimental_fmep"):
            mid = None
        elif all(a.get(f) for f in MATERIAL_FIELDS):
            mid = a.get("material_id") or f"material_{hashlib.sha256(aid.encode()).hexdigest()[:12]}"
            terrain_3uv = a.get("material_mode") == "terrain_pbr_3uv_v1"
            slots = ("albedo", "normal", "packed", "occlusion", "dirt") if terrain_3uv else ("albedo", "normal", "packed")
            sig = tuple(ca[f"_{name}_rel"] for name in slots)
            prior = project["materials"].get(mid)
            if prior and (prior.get("kind") != a.get("material_mode") or tuple(prior.get("source_files", {}).get(k) for k in slots) != sig):
                raise BridgeError(f"conflicting material definition for material_id {mid!r}")
            if terrain_3uv:
                names = [Path(x).name for x in sig]
                project["materials"][mid] = pm.material_record("terrain_pbr_3uv_v1", *names[:3], *sig[:3],
                                                                *names[3:], *sig[3:])
            else:
                mat_kind = str(a.get("material_mode") or "standard_pbr_static_v1")
                project["materials"][mid] = pm.material_record(mat_kind, *(Path(x).name for x in sig), *sig)
        # Unbound ordinary meshes use the existing neutral material during compilation.
        # The Map Source document retains its authored material_mode.
        else:
            mid = CUSTOM_GENERATED_MATERIAL_ID
            if mid not in project["materials"]:
                project["materials"][mid] = pm.material_record("standard_pbr_static_v1", "poc-box-df.dds", "poc-box-nm.dds", "poc-box-rmo.dds", "Textures/poc-box-df.dds", "Textures/poc-box-nm.dds", "Textures/poc-box-rmo.dds")
        asset_kind = "terrain" if a["asset_kind"] == "authored_terrain_mesh" else "authored_static"
        mode = a.get("collision_mode", "render_mesh")
        collision = {"mode": mode}
        if mode == "source_mesh": collision["source"] = ca["_collision_rel"]
        stem = a.get("edf_stem") or ("poc_t_" if asset_kind == "terrain" else "poc_s_") + hashlib.sha256(f"{source['project']['map_family']}|{aid}|{mode}".encode("utf-8")).hexdigest()[:10]
        backend = "static_mdb_v1"
        fmep = None
        if a.get("experimental_fmep"):
            backend = "fmep_v0"
            fmep = {"stem": a.get("fmep_stem"), "material_profile": a.get("fmep_material_profile")}
            if a.get("fmep_resource_mode") == "RAB": fmep["resource_rab"] = ca.get("_fmep_rab_rel")
            else: fmep["projected_arrays"] = {k: ca.get(f"_fmep_{k}_rel") for k in ("color", "color_lod", "normal", "normal_lod")}
            if ca.get("_fmep_paint_rel"): fmep["paint_profile_json"] = ca["_fmep_paint_rel"]
        pmasset = pm.asset_record(aid, asset_kind, ca["_source_rel"], mid, backend, collision, a.get("bake_anchor", "origin"), "auto" if fmep else a.get("uv_mode", "auto"), a.get("meters_per_tile"), None if fmep else stem, material_bindings={slot: row["material_id"] for slot, row in bindings.items()} if bindings else None, fmep=fmep)
        project["assets"].append(pmasset)
        additions.append((aid, a, ca))

    # R51 compiles a closed internal proxy before replacing it with the true
    # planar water render/collision.  The retained proxy builder requires one
    # ordinary material record, but that is a compiler scaffold rather than an
    # authored Water material.  Keep Map Source semantics clean and inject the
    # already-existing neutral material only into the generated R82 project
    # when a water-only map would otherwise have no material at all.
    if (not project["materials"]
            and any(isinstance(a.get("water") or a.get("water_surface_r51"), dict) for a in source.get("assets", []))):
        project["materials"][CUSTOM_GENERATED_MATERIAL_ID] = pm.material_record(
            "standard_pbr_static_v1",
            "poc-box-df.dds", "poc-box-nm.dds", "poc-box-rmo.dds",
            "Textures/poc-box-df.dds", "Textures/poc-box-nm.dds", "Textures/poc-box-rmo.dds")

    newinstances = []
    for row in source["objects"]:
        if row["kind"] in AUTHORED_MESH_KINDS:
            aid = row["asset_id"]; a = next(x for x in source["assets"] if x["asset_id"].casefold() == aid.casefold())
            iid = row["instance_id"]
            inst = pm.instance_record(iid, aid, row["position"], row["rotation_deg"], row.get("scale", [1,1,1]))
            newinstances.append(inst)
            semantic.append({"object_name": str(row.get("object_name") or iid), "instance_id": iid, "asset_id": aid, "role": "terrain" if a["asset_kind"] == "authored_terrain_mesh" else "authored_static", **({"navigation_group": row.get("navigation_group", a.get("navigation_group", "ground"))} if a["asset_kind"] == "authored_terrain_mesh" else {})})
        else:
            # Keep existing R1 native and box handling results as emitted by R1.
            iid = row["instance_id"]
            found = next((x for x in project["instances"] if x["id"] == iid), None)
            if found: newinstances.append(found)
            sem = next((x for x in authoring["semantic_instances"] if x["instance_id"] == iid), None)
            if sem: semantic.append(sem)
    project["instances"] = newinstances
    authoring["semantic_instances"] = semantic
    authoring["source"] = SOURCE_SCHEMA
    if source.get("project", {}).get("allow_experimental_fmep"):
        project["build"]["backend_policy"]["allow_experimental_fmep"] = True
        project["build"]["fmep"] = {"sgott_path": portable_assets.get("_fmep_sgott_rel")}
    if source.get("project", {}).get("allow_mixed_fmep_offline") is True:
        project["build"]["backend_policy"]["allow_mixed_fmep_offline"] = True
    if source.get("project", {}).get("allow_mixed_fmep_bundle") is True:
        project["build"]["backend_policy"]["allow_mixed_fmep_bundle"] = True
    _apply_recovered_asset_overlays(source, project, portable_assets, pm, Path(project_root or "."))
    return project, authoring

def _apply_recovered_asset_overlays(source, project, portable_assets, pm, project_root):
    """Translate bounded recovered R51/R60 authoring into existing project fields."""
    tools_root = Path(pm.__file__).resolve().parent
    r60_path = tools_root / "product_contract_r60.py"
    r60_spec = importlib.util.spec_from_file_location("_suite_product_contract_r60", r60_path)
    r60 = importlib.util.module_from_spec(r60_spec); sys.modules[r60_spec.name] = r60; r60_spec.loader.exec_module(r60)
    water_path = tools_root / "Backend/Experimental/r51_water_surface/water_surface_r51.py"
    water_spec = importlib.util.spec_from_file_location("_suite_water_surface_r51", water_path)
    water_backend = importlib.util.module_from_spec(water_spec); sys.modules[water_spec.name] = water_backend; water_spec.loader.exec_module(water_backend)
    for src in source.get("assets", []):
        aid = src["asset_id"]
        target = next(a for a in project["assets"] if a.get("id") == aid)
        local = portable_assets.get(aid.casefold(), {})
        water = src.get("water") or src.get("water_surface_r51")
        if isinstance(water, dict):
            excludes = {"bubble_texture","bubble_source","bubble_lod_source","normal_texture","normal_source","normal_lod_source","parameters"}
            params = water.get("parameters")
            if params is None: params = {k:v for k,v in water.items() if k not in excludes}
            canonical_params = {spec.name:(vals[0] if len(vals)==1 else list(vals)) for spec, vals in water_backend.resolve_water_parameters(params)}
            target["water_surface_r51"] = {"profile":"static_water_v1","bubble_texture":water["bubble_texture"],"normal_texture":water["normal_texture"],"parameters":canonical_params}
        lod = src.get("manual_lod")
        if isinstance(lod, dict):
            requested_stem = str(lod.get("edf_stem", src.get("edf_stem", ""))).strip().lower()
            canonical_stem = str(target.get("edf_stem", "")).strip().lower()
            if requested_stem and requested_stem != canonical_stem: raise BridgeError(f"asset {aid}: Manual LOD stem must equal asset edf_stem")
            target["manual_lod_r60"] = r60.manual_lod(aid, canonical_stem, local["_lod_rel"])
        if isinstance(src.get("destructible"), dict): target["destructible_prop_r60"] = r60.destructible(aid, local["_destroyed_rel"])

    destructible_props = []
    by_asset = {a["asset_id"].casefold():a for a in source.get("assets", [])}
    for src in source.get("assets", []):
        if not isinstance(src.get("destructible"), dict): continue
        aid = src["asset_id"]
        instances = [r for r in source.get("objects", []) if str(r.get("asset_id", "")).casefold() == aid.casefold()]
        if len(instances) != 1: raise BridgeError(f"asset {aid}: bounded Destructible R60 requires exactly one placement")
        instance = instances[0]
        if any(abs(float(x)) > 1e-6 for x in instance["rotation_deg"]) or any(abs(float(x)-1.0) > 1e-6 for x in instance.get("scale", [1,1,1])):
            raise BridgeError(f"asset {aid}: bounded Destructible R60 requires zero rotation and unit scale")
        canonical = next(a for a in project["assets"] if a.get("id") == aid)
        source_rel = canonical["source"]["path"]
        intact_rel = f"Sources/{hashlib.sha256(aid.encode()).hexdigest()[:12]}__intact.obj"
        # The portable canonical mesh is the intact source of record.
        project_root = Path(project_root).resolve()
        intact_path = project_root / "Destructible" / intact_rel
        intact_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(project_root / source_rel, intact_path)
        destroyed_rel = Path(portable_assets[aid.casefold()]["_destroyed_rel"]).relative_to("Destructible").as_posix()
        destructible_props.append({"id":aid,"intact_obj":intact_rel,"destroyed_obj":destroyed_rel,"position":instance["position"],"rotation_deg":[0.0,0.0,0.0]})
    if destructible_props:
        project.setdefault("build", {})["destructible_props_r60"] = {"schema":"EDF6_SIMPLE_DESTRUCTIBLE_AUTHORING_V1","root":"Destructible","props":destructible_props,"runtime_pending":True}

    collapse_rows = []
    canonical_collapse_groups = _canonical_collapse_source_groups(source)
    if canonical_collapse_groups:
        collapse_path = tools_root / "Backend/Experimental/r62_unified_product/collapse_links_r59.py"
        c_spec = importlib.util.spec_from_file_location("_suite_collapse_links_r59", collapse_path)
        collapse_core = importlib.util.module_from_spec(c_spec); sys.modules[c_spec.name] = collapse_core; c_spec.loader.exec_module(collapse_core)
        for group in canonical_collapse_groups:
            try:
                contract = r60.collapse(group["group_id"], group["modules"], group["edges"], collapse_core.canonical_links)
            except Exception as exc:
                raise BridgeError(f"collapse group {group['group_id']}: {exc}") from exc
            collapse_rows.append(contract)
    if collapse_rows:
        project.setdefault("build", {})["collapse_objects_r60"] = collapse_rows

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def _refresh_build_report(build_dir: Path, family: str) -> dict:
    """Refresh file hashes after the recovered post-build Water R51 overlay."""
    report_path = build_dir / "BUILD_REPORT.json"
    if not report_path.is_file(): raise BridgeError("Water R51 finalization requires BUILD_REPORT.json")
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    names = list((report.get("files") or {}).keys())
    for q in sorted(build_dir.glob(family + "*")):
        if q.is_file() and q.name not in names and q.name != "BUILD_REPORT_R51.json": names.append(q.name)
    files = {}
    for name in names:
        if Path(name).name != name: raise BridgeError(f"unsafe BUILD_REPORT resource name {name!r}")
        q = build_dir / name
        if not q.is_file(): raise BridgeError(f"BUILD_REPORT resource missing after Water R51: {name}")
        files[name] = {"sha256": sha256(q), "bytes": q.stat().st_size}
    report["files"] = files
    report["r51_finalization"] = {"status": "PASS", "postbuild_files_refreshed": True}
    tmp = report_path.with_name(report_path.name + ".suite-tmp")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, report_path)
    return report

def _prepare_native_grass(source, project, pm, game_root):
    regions = source.get("native_grass_regions", [])
    if not isinstance(regions, list):
        raise BridgeError("native_grass_regions must be an array")
    if not regions:
        return
    frontend = importlib.import_module(f"{pm.__package__}.grass_frontend_r53")
    species = source.get("native_grass_species", frontend.CANONICAL)
    if species != frontend.CANONICAL and source.get("project", {}).get("allow_experimental_native_grass") is not True:
        raise BridgeError("alternate Native Grass R53 species requires project.allow_experimental_native_grass=true")
    rows = []
    for region in regions:
        if not isinstance(region, dict) or not isinstance(region.get("points"), list):
            raise BridgeError("Each native grass region requires a points array")
        points = region["points"]
        rows.append({"name": region.get("name"), "vertices": points, "faces": [list(range(len(points)))]})
    try:
        spec = frontend.build_spec(rows, species)
    except (TypeError, ValueError) as exc:
        raise BridgeError(f"Native Grass Region: {exc}") from exc
    project.setdefault("build", {})["native_grass_r53"] = {
        "schema": "EDF6_MAP_STUDIO_NATIVE_GRASS_R53_V1",
        "spec": spec,
        "source": {"mode": "edf6_install", "game_dir": str(game_root) if game_root else "",
                   "virtual_path": frontend.SOURCE_MAP[species]},
        "qualification": "EDF6_RUNTIME_PENDING",
    }


def prepare_project(source_path: Path, map_tools: Path, project_root: Path, *, game_root=None, native_cache_v2=None, fresh_navmesh_preview=False, static_scatter_preview=False):
    """Canonical source-to-project preparation shared by inspect and build."""
    source_path = source_path.resolve(); project_root = project_root.resolve(); map_tools = map_tools.resolve()
    source = load_source(source_path)
    pm, _source_binding, workspace = load_map_modules(map_tools)
    local_cache = project_root / ".edf6_map_tools" / "cache"
    portable_weather = _stage_weather_sources(source, source_path, project_root)
    portable_assets = _portable_assets(source, source_path, project_root, map_tools) if source.get("assets") else {}
    source_rows = [item for a in source.get("assets", [])
                   for item in portable_assets[a["asset_id"].casefold()].get("_source_texture_rows", [])]
    source_texture_report = {"schema": "EDF6_AUTHORING_SUITE_SOURCE_TEXTURE_BUILD_K11",
                             "status": "PASS", "compiler": "retained R5 source_texture_v1_recovered",
                             "compiled_sources": len(source_rows), "rows": source_rows}
    # Even a zero-source run overwrites the prior manifest: a project switching
    # back to DDS must never report old, nonexistent PNG/TGA compiles as current.
    report_path = project_root / ".edf6_map_tools" / "SOURCE_TEXTURE_BUILD_K11.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(source_texture_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    project, authoring = build_project_doc(source, pm, game_root=Path(game_root).resolve() if game_root else None,
        cache_root=local_cache if game_root else None, native_cache_v2=Path(native_cache_v2).resolve() if native_cache_v2 else None,
        portable_assets=portable_assets, project_root=project_root)
    project["environment"]["weather"] = portable_weather
    if any(row.get("kind") in {"authored_terrain_box", "authored_static_box"} for row in source["objects"]) or source.get("assets"):
        write_generated_sources(project_root, map_tools)
    helper = Path(__file__).resolve().with_name("AUTHORING_SUITE_MAP_GENERATORS.py")
    needs_generators = bool(source.get("project", {}).get("fresh_navmesh", {}).get("enabled") or (source.get("static_scatter") or {}).get("sets") or source.get("building_stacks"))
    if helper.is_file():
        spec = importlib.util.spec_from_file_location("authoring_suite_map_generators", helper)
        generators = importlib.util.module_from_spec(spec); spec.loader.exec_module(generators)
        generators.apply_generators(source, project, authoring, source_path.parent, project_root, map_tools, portable_assets,
                                    fresh_navmesh_preview=fresh_navmesh_preview,
                                    static_scatter_preview=static_scatter_preview)
    elif needs_generators: raise BridgeError(f"required authoring generator helper is missing: {helper}")
    for asset in source.get("assets", []):
        if not isinstance(asset.get("destructible"), dict): continue
        rows = [x for x in project.get("instances", []) if str(x.get("asset_ref", "")).casefold() == asset["asset_id"].casefold()]
        if len(rows) != 1: raise BridgeError(f"asset {asset['asset_id']}: bounded Destructible R60 requires exactly one final placement")
        row = rows[0]
        if any(abs(float(x)) > 1e-6 for x in row.get("rotation_deg", [])) or any(abs(float(x)-1.0) > 1e-6 for x in row.get("scale", [1,1,1])):
            raise BridgeError(f"asset {asset['asset_id']}: bounded Destructible R60 requires zero rotation and unit scale")
    _prepare_native_grass(source, project, pm, game_root)
    project_path = project_root / "project.json"
    pm.dump_project(project, project_path)
    _validate_recovered_extensions(project, project_root, map_tools)
    return source, project, authoring, pm, workspace, project_path

def _validate_recovered_extensions(project: dict, project_root: Path, map_tools: Path):
    assets = project.get("assets", [])
    if any(isinstance(a.get("water_surface_r51"), dict) for a in assets):
        water_dir = map_tools / "Backend/Experimental/r51_water_surface"
        if str(water_dir) not in sys.path: sys.path.insert(0, str(water_dir))
        os.environ.setdefault("R51_MAPTOOLS_CORE", str(map_tools.resolve()))
        try:
            import r51_water_overlay
            r51_water_overlay._validate_project(project, project_root)
        except Exception as e: raise BridgeError(f"Water R51 source validation failed: {e}") from e
    build = project.get("build", {})
    has_r62 = bool(build.get("destructible_props_r60") or build.get("collapse_objects_r60")) or any(isinstance(a.get("manual_lod_r60"), dict) for a in assets)
    if has_r62:
        r62_dir = map_tools / "Backend/Experimental/r62_unified_product"
        if str(r62_dir) not in sys.path: sys.path.insert(0, str(r62_dir))
        try:
            import editor_unified_product_r62 as r62
            r62._validate_normal_product_contract(project, project_root)
            with tempfile.TemporaryDirectory(prefix="edf6-r62-prepare-") as td:
                r62._prepare_destructible_authoring(project_root, build, Path(td))
        except Exception as e: raise BridgeError(f"R60/R62 source preparation failed: {e}") from e
    # FMEP semantic Paint used to be validated only inside the final full-map
    # adapter. Reuse the retained array inspector + Paint V1 compiler here so
    # Validate Map Source reports malformed sidecars/slice counts before any
    # R82 output directory is created. No shader/FMB writer is duplicated.
    fmep_assets = [a for a in assets if isinstance(a, dict) and a.get("backend") == "fmep_v0"]
    if fmep_assets:
        fmep_dir = map_tools / "Backend/Backends/fmep_v0"
        compiler_runtime = map_tools / "Backend/Backends/full_map_v3/CompilerRuntime"
        for entry in (fmep_dir, compiler_runtime):
            if str(entry) not in sys.path: sys.path.insert(0, str(entry))
        try:
            import family_builder as fmep_family
            import paint_profile as fmep_paint_profile
        except Exception as e:
            raise BridgeError(f"FMEP retained Paint validator import failed: {e}") from e
        for asset in fmep_assets:
            fm = asset.get("fmep") or {}
            paint_ref = fm.get("paint_profile_json")
            if not paint_ref:
                continue
            aid = str(asset.get("id") or "unknown")
            arrays = fm.get("projected_arrays")
            if not isinstance(arrays, dict) or set(arrays) != {"color", "color_lod", "normal", "normal_lod"}:
                raise BridgeError(f"asset {aid}: FMEP Paint preflight requires four explicit projected arrays")
            try:
                resources = {}
                for key, ref in arrays.items():
                    q = Path(str(ref)); q = q if q.is_absolute() else project_root / q
                    resources[key] = q.read_bytes()
                array_validation = fmep_family.validate_projected_array_set(resources)
                paint_path = Path(str(paint_ref)); paint_path = paint_path if paint_path.is_absolute() else project_root / paint_path
                paint = fmep_paint_profile.load_paint_profile(paint_path, array_validation=array_validation)
                if fm.get("material_profile") != "engine_resident_planar_paint_v1":
                    raise ValueError("semantic Paint requires engine_resident_planar_paint_v1")
                if any(material.paint_mode != 0 for material in paint.materials):
                    raise ValueError("engine_resident_planar_paint_v1 accepts planar paint layers only")
                arity = int(paint.report.get("required_max_local_arity", 0))
                if arity < 2:
                    raise ValueError("planar Paint currently requires at least two locally active layers; one-layer FIX3 remains EDF6-runtime pending")
                if arity > 4:
                    raise ValueError("planar Paint supports at most four locally blended layers")
            except Exception as e:
                raise BridgeError(f"asset {aid}: FMEP Paint source validation failed: {e}") from e

def _validate_fbx_assets(project: dict, project_root: Path, map_tools: Path) -> list[str]:
    # Simplify to inspect validation of standard authored render FBX only.
    # Skip fmep_v0, alternate/native routes, collision meshes, and manual LOD.
    fbx_targets: list[tuple[str, Path, bool]] = []
    for a in project.get("assets", []):
        if not isinstance(a, dict):
            continue
        if a.get("backend") != "static_mdb_v1" or a.get("kind") not in ("terrain", "authored_static"):
            continue
        source = a.get("source") or {}
        if not isinstance(source, dict) or source.get("mode") != "mesh_file":
            continue
        source_path = source.get("path")
        if not isinstance(source_path, str) or not source_path.lower().endswith(".fbx"):
            continue
        aid = str(a.get("id") or "unknown")
        sp = (project_root / source_path).resolve()
        fbx_targets.append((aid, sp, (a.get("material_ref") is not None and
            (project.get("materials", {}).get(a["material_ref"], {}).get("kind") == "terrain_pbr_3uv_v1"))))

    if not fbx_targets:
        return []

    # Import parser lazily only if relevant FBX exists.
    # Missing backend must be a reported error for such an asset.
    static_backend = (map_tools / "Backend/Backends/static_mdb_adapter/Backends/static_mdb_v1").resolve()
    if not static_backend.is_dir():
        return [f"asset {aid}: static FBX parser backend directory is missing: {static_backend}" for aid, _, _ in fbx_targets]

    # Established sys.path pattern (matching editor_full_map_adapter._load_static_ir and _validate_recovered_extensions)
    # is required because fbx_static_adapter uses bare imports (static_mesh_ir, fbx_binary).
    if str(static_backend) not in sys.path:
        sys.path.insert(0, str(static_backend))

    try:
        from fbx_static_adapter import load_fbx_static
    except Exception as e:
        return [f"asset {aid}: static FBX parser import failed: {e}" for aid, _, _ in fbx_targets]

    errors: list[str] = []
    for aid, sp, terrain_3uv in fbx_targets:
        if not sp.is_file():
            continue
        try:
            # Exact parser options from normal build authority (editor_full_map_adapter.py lines 238-243)
            mesh = load_fbx_static(sp, "EditorMaterial", component_groups=True, normalize_closed_winding=True)
            if terrain_3uv:
                # The pre-existing writer expects genuine TEXCOORD0/1/2. Merely
                # naming five DDS resources is not sufficient: reject broken
                # FBX inputs before any build/deploy staging.
                if mesh.uv_set_count() != 3 or any(
                    corner.vt is None or corner.vt1 is None or corner.vt2 is None
                    for triangle in mesh.triangles for corner in triangle.corners
                ):
                    errors.append(f"asset {aid}: Terrain 3UV requires three fully populated FBX UV sets")
        except Exception as e:
            # Report actual parser error with asset id without guessing error category via substring
            errors.append(f"asset {aid}: {e}")

    return errors

def _stage_build_proxy_inputs(project: dict, project_root: Path) -> None:
    # The R51 and R62 proxies both copy Textures, but omit some input folders.
    refs = [asset["collision"] for asset in project["assets"]
            if asset.get("collision", {}).get("mode") == "source_mesh"]
    refs.extend(row for row in (project.get("build", {}).get("fresh_navmesh"),
                                project.get("authoring", {}).get("static_scatter"))
                if isinstance(row, dict) and row.get("source"))
    prefix = Path("Textures/SuiteProxyInputs")
    for row in refs:
        rel = Path(row["source"])
        row["source"] = _portable_file(rel.as_posix(), project_root, project_root,
                                       (prefix / rel).as_posix())


def run_build(args) -> dict:
    # Direct CLI builds must obey the same K50 source/output ownership policy
    # as K40/K49. Resolving first would erase a redirected Maps/ or output
    # ancestor before prepare_project writes source-owned staging files.
    # Load K50 as a sibling: legacy source-owned harnesses also import this
    # bridge via spec_from_file_location without Backend on sys.path.
    k50_path = Path(__file__).resolve().with_name("authoring_suite_map_source_inputs_k50.py")
    spec = importlib.util.spec_from_file_location("_suite_map_source_inputs_k50", k50_path)
    if spec is None or spec.loader is None:
        raise BridgeError("K50 Map Source path guard is missing")
    source_inputs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(source_inputs)
    if any(source_inputs._has_symlink_component(Path(path)) for path in (
            args.source, args.output)):
        raise BridgeError("unsafe symlink/junction Map Source or build output path")
    source_path = args.source.resolve()
    backend_root = args.backend.resolve()
    map_tools = backend_root / "edf6_map_tools"
    project_root = source_path.parent
    # prepare_project always writes the backend's canonical project.json into
    # project_root. If the user names the authored MapSource that same file,
    # the writer otherwise overwrites the original *before* the post-build
    # SHA gate notices, permanently losing the source on direct CLI builds.
    # On NTFS, Project.JSON and project.json may be the *same* file. The
    # canonical writer uses the lowercase spelling; reject any case variant
    # before it can replace the authored Map Source. Keep this portable on E2.
    if source_path.name.casefold() == "project.json":
        raise BridgeError("Map Source path collides with generated project.json")
    build_dir = args.output.resolve()
    # The public CLI is also called outside K40/K49, whose own build-root
    # checks are stricter. Never let R82 write into the Map Source directory
    # itself or an ancestor that contains the original authoring files.
    if build_dir == project_root or build_dir in project_root.parents:
        raise BridgeError("build output overlaps Map Source root or ancestor")
    # prepare_project writes these derived trees/files beneath the Map Source
    # root. A direct --output into one of them would mix R82 products with
    # canonical source staging even when no external K50 input lives there.
    staged_paths = tuple(project_root / name for name in (
        ".edf6_map_tools", "Source", "SourceTextures", "Textures",
        "Generated", "Authoring", "FieldTerrain", "Navigation",
        "Weather", "Destructible",
        "Navigation/fresh_navmesh_request.json", "project.json"))
    for staged in staged_paths:
        if build_dir == staged or staged in build_dir.parents:
            raise BridgeError("build output overlaps generated Map staging")
    if any(source_inputs._has_symlink_component(staged) for staged in staged_paths):
        raise BridgeError("unsafe generated Map staging alias; refusing redirected source write")
    # Hardlinks are not symlinks or junctions: write_text/write_bytes on a
    # generated file would mutate its other inode owner outside this Map.
    # The canonical project.json is a file at the staging root, so include
    # that direct terminal path as well as descendants discovered below.
    def _claimed_hardlink(path: Path) -> bool:
        try:
            return path.is_file() and path.stat(follow_symlinks=False).st_nlink > 1
        except OSError as exc:
            raise BridgeError(f"could not inspect generated Map staging path: {path}") from exc

    if any(_claimed_hardlink(staged) for staged in staged_paths):
        raise BridgeError("unsafe generated Map staging hardlink; refusing shared-inode write")
    # A normal staging root may still contain a claimed generated filename or
    # a linked subdirectory. Portable asset names are SHA-derived, so check
    # the existing staging tree without following aliases before any copy2,
    # compile or atomic promotion can consume one.
    for staged in staged_paths:
        if staged.is_dir():
            for current, directories, files in os.walk(staged, followlinks=False):
                for entry in (*directories, *files):
                    path = Path(current) / entry
                    if source_inputs._has_symlink_component(path):
                        raise BridgeError("unsafe generated Map staging alias; refusing redirected source write")
                    if _claimed_hardlink(path):
                        raise BridgeError("unsafe generated Map staging hardlink; refusing shared-inode write")
    # The retained Workspace writer promotes FINAL.tmp to FINAL. Neither
    # pathname may be preclaimed by a symlink/junction: a direct R82 build
    # must not silently consume a foreign final or temporary alias.
    workspace_claims = tuple(build_dir / name for name in (
        "EDF6_MAP_TOOLS_WORKSPACE.json", "EDF6_MAP_TOOLS_WORKSPACE.json.tmp"))
    if any(source_inputs._has_symlink_component(path) for path in workspace_claims):
        raise BridgeError("unsafe Workspace publication path (symlink/junction)")
    # K28's Terrain3D consumer proof has its own atomically promoted .pending
    # receipt, outside the frozen Workspace writer. Protect both names before
    # R82 touches an existing output tree; do not adopt foreign aliases.
    k28_claims = tuple(build_dir / name for name in (
        "EDF6_TERRAIN_CONSUMER_REBUILD_K28.json",
        "EDF6_TERRAIN_CONSUMER_REBUILD_K28.json.pending"))
    if any(source_inputs._has_symlink_component(path) for path in k28_claims):
        raise BridgeError("unsafe Terrain3D consumer receipt publication path")
    if (build_dir == backend_root or build_dir in backend_root.parents or
            backend_root in build_dir.parents):
        raise BridgeError("build output overlaps backend source tree")
    game_root = args.game_root.resolve() if args.game_root else None
    native_cache = args.native_cache_v2.resolve() if args.native_cache_v2 else None
    heigen_root = (getattr(args, "heigen_dir", None) or None)
    heigen_root = heigen_root.resolve() if heigen_root else None
    # Retail EDF6, qualified native caches and HEIGEN donor fixtures are
    # read-only inputs. Even an accidental direct CLI --output must never
    # overlap them, regardless of which optional build profile is selected.
    for read_only_root in (game_root, native_cache, heigen_root):
        if read_only_root is not None and (
                build_dir == read_only_root or build_dir in read_only_root.parents
                or read_only_root in build_dir.parents):
            raise BridgeError("build output overlaps read-only game/cache/profile source")
    # Pin the raw document *before* parsing it: an edit between load_source
    # and the first digest could otherwise make the old in-memory document
    # appear current throughout the entire R82 build.
    source_json_sha_at_start = sha256(source_path)
    input_source = load_source(source_path)
    if sha256(source_path) != source_json_sha_at_start:
        raise BridgeError("Map Source JSON changed while loading; export and rebuild")
    source_mixed = input_source.get("project", {}).get("allow_mixed_fmep_offline") is True
    # A manually edited source flag alone must never enable an unqualified
    # mixed map in the existing Godot Validate/Build route. The extra CLI opt-in
    # is available only for explicit disposable E2 builds.
    if source_mixed != bool(getattr(args, "allow_mixed_fmep_offline", False)):
        raise BridgeError("mixed Field offline build requires matching Map Source opt-in and --allow-mixed-fmep-offline CLI flag")
    terrain3d_source_proof = _terrain3d_preflight(input_source, source_path)
    # K40 checks source inputs when it publishes an immutable Map head, but
    # direct R82 CLI builds do not go through K40. Keep the same K50 fingerprint
    # on both sides of the long-running writer for *all* authored sources.
    # A K27 terrain may share a map with ordinary meshes/materials; its
    # dedicated publication proof cannot attest to their bytes.
    try:
        source_input_sha = source_inputs.fingerprint(input_source, source_path,
                                                     output_root=build_dir)
    except source_inputs.SourceInputError as exc:
        raise BridgeError(f"K50 source input preflight failed: {exc}") from exc
    if any(row.get("kind") == "native_prop_v2" for row in input_source["objects"]) and (game_root is None or native_cache is None): raise BridgeError("native_prop_v2 requires --game-root and --native-cache-v2")
    if (native_cache is not None and game_root is not None
            and (native_cache / "NATIVE_GAME_CATALOG_V1.json").is_file()
            and any(row.get("kind") == "native_prop_v2" for row in input_source["objects"])):
        v2_dir = map_tools / "Backend/Backends/native_reuse_v2"
        if str(v2_dir) not in sys.path:
            sys.path.insert(0, str(v2_dir))
        import native_game_catalog
        for row in input_source["objects"]:
            if row.get("kind") == "native_prop_v2":
                pk = str(row.get("profile_key") or "").strip()
                if re.fullmatch(r"t1_[0-9]+_[a-f0-9]+", pk):
                    native_game_catalog.ensure_profile(game_root, native_cache, pk)
    if input_source.get("native_grass_regions") and not os.environ.get("EDF6_GRASS_SOURCE_RAB", "").strip() and (game_root is None or not game_root.is_dir()):
        raise BridgeError("Native Grass requires --game-root pointing to an EDF6 installation")
    if any(not row.get("local_source") for row in input_source.get("game_models", [])) and (game_root is None or not game_root.is_dir()):
        raise BridgeError("models of the game need the EDF6 folder (--game-root)")
    source, project, authoring, pm, workspace, project_path = prepare_project(source_path, map_tools, project_root, game_root=game_root, native_cache_v2=native_cache)
    has_water = any(isinstance(asset.get("water_surface_r51"), dict) for asset in project["assets"])
    has_r62 = any(isinstance(a.get("manual_lod"), dict) or isinstance(a.get("destructible"), dict) for a in source.get("assets", [])) or bool(source.get("collapse_groups"))
    if has_water or has_r62:
        _stage_build_proxy_inputs(project, project_root)
    pm.dump_project(project, project_path)

    build_dir.mkdir(parents=True, exist_ok=True)
    has_grass = bool(project.get("build", {}).get("native_grass_r53"))
    if has_r62: tool = map_tools / "Backend/Experimental/r62_unified_product/editor_unified_product_r62.py"
    elif has_grass: tool = map_tools / "Backend/Experimental/r53_native_grass/editor_full_map_adapter_r53.py"
    elif has_water: tool = map_tools / "Backend/Experimental/r51_water_surface/editor_full_map_adapter_r51.py"
    else: tool = map_tools / "Backend/Tools/editor_full_map_adapter.py"
    cmd = [sys.executable, str(tool), str(project_path), str(build_dir)]
    if has_r62 and getattr(args, "heigen_dir", None): cmd += ["--heigen-dir", str(args.heigen_dir.resolve())]
    cp = subprocess.run(cmd, capture_output=True, text=True)
    if cp.returncode:
        raise BridgeError("frozen Map backend failed:\n" + (cp.stdout or "")[-12000:] + "\n" + (cp.stderr or "")[-12000:])
    # A concurrent sculpt/source edit during the backend build must not publish
    # a Workspace V1 for an obsolete source revision. No frozen writer changes.
    if sha256(source_path) != source_json_sha_at_start:
        raise BridgeError("Map Source JSON changed during build; republish and rebuild before Workspace V1")
    _terrain3d_preflight(input_source, source_path)
    try:
        current_input_sha = source_inputs.fingerprint(input_source, source_path,
                                                       output_root=build_dir)
    except source_inputs.SourceInputError as exc:
        raise BridgeError(f"K50 source inputs changed during build: {exc}") from exc
    if current_input_sha != source_input_sha:
        raise BridgeError("K50 source inputs changed during build; republish and rebuild before Workspace V1")
    if has_water and not has_r62 and not has_grass: _refresh_build_report(build_dir, source["project"]["map_family"])
    game_models = _add_game_models(source, build_dir, game_root)
    # Fresh NavMesh source diagnostics are an inspect-only report field. Keep
    # established scatter authoring metadata in Workspace V1 unchanged.
    workspace_authoring = dict(authoring)
    workspace_authoring.pop("fresh_navmesh_source", None)
    workspace_path, manifest = workspace.write_workspace_manifest(project_path, build_dir, authoring=workspace_authoring, addon_version="authoring-suite-poc-r1")
    # K28 authoring-only consumer proof: the *actual* retained R82 outputs and
    # Workspace V1 must be tied to the same K27 Terrain3D source revision.
    # This does not change the frozen writer or Workspace V1 schema.
    import authoring_suite_terrain3d_consumer_receipt as consumer_receipt
    try:
        terrain_consumer_path = consumer_receipt.publish_receipt(input_source, source_path, workspace_path, manifest)
    except consumer_receipt.ConsumerReceiptError as exc:
        raise BridgeError(f"K28 Terrain3D consumer rebuild proof: {exc}") from exc
    texture_manifest = project_root / ".edf6_map_tools" / "SOURCE_TEXTURE_BUILD_K11.json"
    return {
        "schema": RESULT_SCHEMA,
        "status": "PASS",
        "source_texture_build": json.loads(texture_manifest.read_text(encoding="utf-8")) if texture_manifest.is_file() else {"compiled_sources": 0},
        "source": str(source_path),
        "source_sha256": sha256(source_path),
        "terrain3d_source_proof": terrain3d_source_proof,
        "canonical_project": str(project_path),
        "canonical_project_sha256": sha256(project_path),
        "build_dir": str(build_dir),
        "workspace": str(workspace_path),
        "workspace_sha256": sha256(workspace_path),
        "terrain_consumer_receipt": str(terrain_consumer_path) if terrain_consumer_path else None,
        "terrain_consumer_receipt_sha256": sha256(terrain_consumer_path) if terrain_consumer_path else None,
        "objects": len(source["objects"]),
        "game_models": game_models,
        "map_family": source["project"]["map_family"],
        "backend_stdout_tail": (cp.stdout or "")[-4000:],
    }

def _load_backend_core(path: Path):
    if not path.is_file(): raise BridgeError(f"frozen Map project validator is missing: {path}")
    core_dir = path.parent
    if str(core_dir) not in sys.path: sys.path.insert(0, str(core_dir))
    spec = importlib.util.spec_from_file_location("_suite_edf6_editor_core", path)
    module = importlib.util.module_from_spec(spec); sys.modules[spec.name] = module; spec.loader.exec_module(module)
    return module

def main() -> int:
    ap = argparse.ArgumentParser(description="Godot Map Source -> frozen EDF6 Map backend bridge (R2 WIP)")
    sub = ap.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect")
    inspect.add_argument("source", type=Path)
    inspect.add_argument("--backend", type=Path, default=Path(os.environ.get("EDF6_AUTHORING_SUITE_BACKEND", Path(__file__).resolve().parent)))
    inspect.add_argument("--fresh-navmesh-preview", action="store_true", help="include a bounded source-triangle preview for Fresh Navmesh")
    inspect.add_argument("--static-scatter-preview", action="store_true", help="include bounded Static Scatter placement points")
    build = sub.add_parser("build")
    build.add_argument("source", type=Path)
    build.add_argument("--backend", type=Path, default=Path(os.environ.get("EDF6_AUTHORING_SUITE_BACKEND", ".")))
    build.add_argument("--game-root", type=Path)
    build.add_argument("--native-cache-v2", type=Path)
    build.add_argument("--heigen-dir", type=Path)
    build.add_argument("--allow-mixed-fmep-offline", action="store_true", help="explicit E2-only mixed Field+Static build; not a Godot/EDF6 runtime approval")
    build.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    try:
        if args.command == "inspect":
            doc = load_source(args.source.resolve())
            map_tools = args.backend.resolve() / "edf6_map_tools"
            with tempfile.TemporaryDirectory(prefix="edf6-map-inspect-") as td:
                tdpath = Path(td)
                _src, project, authoring, _pm, _workspace, project_path = prepare_project(
                    args.source.resolve(), map_tools, tdpath, fresh_navmesh_preview=args.fresh_navmesh_preview,
                    static_scatter_preview=args.static_scatter_preview)
                scatter_set_summaries = (authoring.get("static_scatter") or {}).get("set_summaries", [])
                core_path = map_tools / "Backend/Core/edf6_editor_core.py"
                if not any(row.get("kind") == "native_prop_v2" for row in doc["objects"]):
                    core = _load_backend_core(core_path)
                    backend_validation = core.validate_project(project, project_path, check_files=True)
                    blocking = list(backend_validation.get("errors", [])) if backend_validation.get("status") != "PASS" else []
                else: blocking = []
                blocking.extend(_validate_fbx_assets(project, tdpath, map_tools))
                texture_manifest = tdpath / ".edf6_map_tools" / "SOURCE_TEXTURE_BUILD_K11.json"
                source_texture_build = (json.loads(texture_manifest.read_text(encoding="utf-8"))
                                        if texture_manifest.is_file() else {"compiled_sources": 0})
            validation = {"status": "FAIL" if blocking else "PASS", "blocking_errors": blocking,
                          "runtime_pending": validate_source(doc)["runtime_pending"],
                          "diagnostics": _inspect_diagnostics(blocking, doc, project),
                          "asset_use_counts": _inspect_asset_use_counts(doc, project)}
            result = {"schema": RESULT_SCHEMA, "status": "FAIL" if blocking else "PASS_SOURCE", "objects": len(doc["objects"]), "project": doc["project"], "scatter_set_summaries": scatter_set_summaries, "source_texture_build": source_texture_build, "source_validation": validation,
                      "terrain3d_source_proof": _terrain3d_preflight(doc, args.source.resolve())}
            if authoring.get("fresh_navmesh_source") is not None:
                result["fresh_navmesh_source"] = authoring["fresh_navmesh_source"]
            if authoring.get("fresh_navmesh_preview") is not None:
                result["fresh_navmesh_preview"] = authoring["fresh_navmesh_preview"]
            if authoring.get("static_scatter_preview") is not None:
                result["static_scatter_preview"] = authoring["static_scatter_preview"]
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 2 if blocking else 0
        else:
            print(json.dumps(run_build(args), indent=2, ensure_ascii=False))
        return 0
    except Exception as e:
        validation = {"status":"FAIL", "blocking_errors":[str(e)], "runtime_pending":[]}
        if args.command == "inspect":
            try:
                raw_source = json.loads(args.source.read_text(encoding="utf-8-sig"))
                if isinstance(raw_source, dict):
                    validation["diagnostics"] = _inspect_diagnostics([str(e)], raw_source)
            except Exception:
                pass
        print(json.dumps({"schema": RESULT_SCHEMA, "status": "FAIL", "error": str(e), "source_validation":validation}, indent=2, ensure_ascii=False), file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())

