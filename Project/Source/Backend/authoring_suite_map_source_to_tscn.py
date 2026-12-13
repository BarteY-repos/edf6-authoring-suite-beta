#!/usr/bin/env python3
"""Convert output from authoring_suite_bfa_map_import.py to an editable Godot scene.

Only the frozen-project importer contract is accepted. IDs and source paths are
kept; case-folded asset references are resolved to the definition's exact ID so
the existing editor preview's case-sensitive link lookup succeeds.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
from pathlib import Path
import re
import sys

SCHEMA = "EDF6_AUTHORING_SUITE_MAP_SOURCE_POC_V1"
ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")


class ConversionError(ValueError):
    pass


def obj(value, where):
    if not isinstance(value, dict):
        raise ConversionError(f"{where} must be an object")
    return value


def only_keys(value, allowed, where):
    extra = sorted(set(value) - allowed)
    if extra:
        raise ConversionError(f"{where} contains unsupported fields: {', '.join(extra)}")


def string(value, where, *, nonempty=False, trim_safe=False):
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise ConversionError(f"{where} must be {'a non-empty ' if nonempty else 'a '}string")
    if "\x00" in value:
        raise ConversionError(f"{where} cannot contain NUL")
    if trim_safe and value != value.strip():
        raise ConversionError(f"{where} has surrounding whitespace that the Godot property setter would trim")
    return value


def number(value, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ConversionError(f"{where} must be a finite number")
    return float(value)


def vector(value, size, where, *, positive=False):
    if not isinstance(value, list) or len(value) != size:
        raise ConversionError(f"{where} must contain {size} numbers")
    out = [number(v, f"{where}[{i}]") for i, v in enumerate(value)]
    if positive and any(v <= 0 for v in out):
        raise ConversionError(f"{where} components must be positive")
    return out


def identifier(value, where):
    string(value, where, nonempty=True, trim_safe=True)
    if not ID_RE.fullmatch(value):
        raise ConversionError(f"{where} is not a valid scene-safe identifier")
    return value


def gstr(value):
    return json.dumps(value, ensure_ascii=False)


def gnum(value):
    return repr(number(value, "scene number"))


def gvec(values, kind="Vector3"):
    return f"{kind}({', '.join(gnum(v) for v in values)})"


def node_name(value, where):
    name = string(value, where, nonempty=True, trim_safe=True)
    if name in {'.', '..'} or any(c in name for c in '/:@"%\\') or '\x00' in name:
        raise ConversionError(f"{where} is not a safe direct Godot child name")
    return name


def godot_zyx_basis_columns(euler_deg, scale):
    """Same explicit ZYX order as the retained C++ Map Source exporter."""
    x, y, z = (math.radians(v) for v in euler_deg)
    sx, cx = math.sin(x), math.cos(x)
    sy, cy = math.sin(y), math.cos(y)
    sz, cz = math.sin(z), math.cos(z)
    return [
        [cz * cy * scale[0], sz * cy * scale[0], -sy * scale[0]],
        [(cz * sy * sx - sz * cx) * scale[1], (sz * sy * sx + cz * cx) * scale[1], cy * sx * scale[1]],
        [(cz * sy * cx + sz * sx) * scale[2], (sz * sy * cx - cz * sx) * scale[2], cy * cx * scale[2]],
    ]


def prop(lines, name, value):
    if isinstance(value, str):
        rendered = gstr(value)
    elif isinstance(value, bool):
        rendered = "true" if value else "false"
    elif isinstance(value, (int, float)):
        rendered = gnum(value)
    elif isinstance(value, dict):
        rendered = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        raise ConversionError(f"cannot serialize property {name}")
    lines.append(f"{name} = {rendered}")


def convert_document(document):
    root = obj(document, "Map Source")
    only_keys(root, {"schema", "axis", "units", "source_owner", "project", "assets", "objects", "static_scatter", "building_stacks", "collapse_groups", "native_grass_regions", "native_grass_species"}, "Map Source")
    if root.get("schema") != SCHEMA:
        raise ConversionError(f"unsupported Map Source schema: {root.get('schema')!r}")
    if root.get("axis") != "Y_UP" or root.get("units") != "metres":
        raise ConversionError("only Y_UP, metre-based Map Source documents are supported")
    source_owner = root.get("source_owner")
    if source_owner not in {"Bforartists frozen Map project import", "Godot / EDF6 Authoring Suite"}:
        raise ConversionError("source_owner must identify the frozen importer or the existing Godot Map Source exporter")
    from_godot = source_owner == "Godot / EDF6 Authoring Suite"

    project = obj(root.get("project"), "project")
    weather_keys = {"weather_profile", "weather_profile_json", "weather_local_rmpa_json", "weather_resource_rab"}
    builtin_weather_modes = {"builtin_daylight_v1", "builtin_sunset_v1", "builtin_night_v1", "builtin_overcast_v1", "builtin_winter_v1", "builtin_cave_v1"}
    only_keys(project, {"id", "display_name", "map_family", "weather_mode", "weather_params", "playable_bounds", "fresh_navmesh", "allow_experimental_fmep", "allow_mixed_fmep_offline", "allow_mixed_fmep_bundle", "fmep_sgott_path", "allow_experimental_native_grass", *weather_keys}, "project")
    project_id = identifier(project.get("id"), "project.id")
    display_name = string(project.get("display_name"), "project.display_name", nonempty=True)
    family = string(project.get("map_family"), "project.map_family", nonempty=True, trim_safe=True)
    if family != family.upper():
        raise ConversionError("project.map_family must be uppercase because EDF6MapProject3D canonicalizes it on load")
    if not re.fullmatch(r"[A-Z0-9_]+", family):
        raise ConversionError("project.map_family must be a safe uppercase ASCII resource basename")
    weather_mode = project.get("weather_mode")
    if weather_mode in builtin_weather_modes:
        if (weather_keys | {"weather_params"}) & project.keys():
            raise ConversionError("project weather source fields require weather_mode=source_profile")
    elif weather_mode == "authored_weather_v1":
        if weather_keys & project.keys():
            raise ConversionError("project weather source fields require weather_mode=source_profile")
        if "weather_params" in project:
            obj(project["weather_params"], "project.weather_params")
    elif weather_mode == "source_profile":
        if not re.fullmatch(r"[A-Za-z0-9_]+", string(project.get("weather_profile"), "project.weather_profile", nonempty=True, trim_safe=True)):
            raise ConversionError("project.weather_profile must contain only ASCII letters, digits and underscore")
        for field in ("weather_profile_json", "weather_local_rmpa_json", "weather_resource_rab"):
            value = string(project.get(field), f"project.{field}", nonempty=True, trim_safe=True)
            expected = ".rab" if field == "weather_resource_rab" else ".json"
            if "\x00" in value or Path(value).suffix.lower() != expected:
                raise ConversionError(f"project.{field} must be a non-empty {expected} path")
    else:
        raise ConversionError("project.weather_mode is unsupported by EDF6MapProject3D")
    if "allow_experimental_fmep" in project and project["allow_experimental_fmep"] is not True:
        raise ConversionError("project.allow_experimental_fmep must be explicitly true if present")
    if "allow_mixed_fmep_offline" in project:
        if project["allow_mixed_fmep_offline"] is not True or project.get("allow_experimental_fmep") is not True:
            raise ConversionError("project.allow_mixed_fmep_offline requires explicit true and allow_experimental_fmep=true")
    if "allow_mixed_fmep_bundle" in project:
        if project["allow_mixed_fmep_bundle"] is not True or project.get("allow_experimental_fmep") is not True:
            raise ConversionError("project.allow_mixed_fmep_bundle requires explicit true and allow_experimental_fmep=true")
    if "fmep_sgott_path" in project:
        if project.get("allow_experimental_fmep") is not True:
            raise ConversionError("project.fmep_sgott_path requires explicit allow_experimental_fmep")
        string(project["fmep_sgott_path"], "project.fmep_sgott_path", nonempty=True, trim_safe=True)
    if "allow_experimental_native_grass" in project and type(project["allow_experimental_native_grass"]) is not bool:
        raise ConversionError("project.allow_experimental_native_grass must be boolean")
    bounds = obj(project.get("playable_bounds"), "project.playable_bounds")
    only_keys(bounds, {"center_xz", "half_extents_xz", "vertical_center", "vertical_half_extent"}, "project.playable_bounds")
    center = vector(bounds.get("center_xz"), 2, "project.playable_bounds.center_xz")
    half = vector(bounds.get("half_extents_xz"), 2, "project.playable_bounds.half_extents_xz", positive=True)
    vertical_center = number(bounds.get("vertical_center"), "project.playable_bounds.vertical_center")
    vertical_half = number(bounds.get("vertical_half_extent"), "project.playable_bounds.vertical_half_extent")
    if vertical_half <= 0:
        raise ConversionError("project.playable_bounds.vertical_half_extent must be positive")
    fresh_navmesh = project.get("fresh_navmesh")
    nav_groups = []
    if fresh_navmesh is not None:
        fresh_navmesh = obj(fresh_navmesh, "project.fresh_navmesh")
        only_keys(fresh_navmesh, {"enabled", "mode", "source_path", "navigation_groups"}, "project.fresh_navmesh")
        if type(fresh_navmesh.get("enabled")) is not bool or fresh_navmesh.get("mode") not in {"SINGLE_TILE", "MULTI_TILE"}:
            raise ConversionError("project.fresh_navmesh requires boolean enabled and SINGLE_TILE/MULTI_TILE")
        if fresh_navmesh["enabled"] and (fresh_navmesh.get("source_path") or not from_godot):
            nav_path = string(fresh_navmesh.get("source_path"), "project.fresh_navmesh.source_path", nonempty=True, trim_safe=True)
            if Path(nav_path).suffix.lower() != ".json":
                raise ConversionError("project.fresh_navmesh.source_path must be JSON")
        elif not fresh_navmesh["enabled"] and not from_godot:
            raise ConversionError("disabled Fresh NAV is accepted only from the existing Godot exporter")
        if "source_path" in fresh_navmesh and not fresh_navmesh["enabled"]:
            string(fresh_navmesh["source_path"], "project.fresh_navmesh.source_path", nonempty=True, trim_safe=True)
        # A NUL inside an otherwise .json-suffixed path survives JSON/TSCN
        # quoting, but cannot identify a file for the frozen NAV request loader.
        if "source_path" in fresh_navmesh and "\x00" in fresh_navmesh["source_path"]:
            raise ConversionError("project.fresh_navmesh.source_path cannot contain NUL")
        if "navigation_groups" in fresh_navmesh:
            nav_groups = fresh_navmesh["navigation_groups"]
            if not isinstance(nav_groups, list) or any(not isinstance(g, str) or not g.strip() or g != g.strip() or "\x00" in g for g in nav_groups):
                raise ConversionError("project.fresh_navmesh.navigation_groups must be string array")
            if len({g.casefold() for g in nav_groups}) != len(nav_groups):
                raise ConversionError("project.fresh_navmesh.navigation_groups duplicates")

    assets = root.get("assets")
    if not isinstance(assets, list) or not assets:
        raise ConversionError("assets must be a non-empty array")
    asset_ids = {}
    water_asset_count = 0
    asset_fields = {"asset_id", "asset_kind", "source_mesh_path", "uv_mode", "bake_anchor", "material_mode", "material_id", "material_bindings", "albedo_path", "normal_path", "packed_path", "occlusion_path", "dirt_path", "collision_mode", "collision_mesh_path", "meters_per_tile", "edf_stem", "water", "water_surface_r51", "manual_lod", "destructible", "experimental_fmep", "fmep_stem", "fmep_material_profile", "fmep_resource_mode", "fmep_resource_rab", "fmep_projected_arrays", "fmep_paint_profile_json", "navigation_mesh_path", "companion_blend_path", "terrain3d_publication"}
    for i, raw in enumerate(assets):
        a = obj(raw, f"assets[{i}]")
        only_keys(a, asset_fields, f"assets[{i}]")
        aid = identifier(a.get("asset_id"), f"assets[{i}].asset_id")
        if aid.casefold() in asset_ids:
            raise ConversionError(f"duplicate asset_id {aid!r} under case-folded comparison")
        asset_ids[aid.casefold()] = aid
        if a.get("asset_kind") not in {"authored_terrain_mesh", "authored_static_mesh"}:
            raise ConversionError(f"assets[{i}].asset_kind is unsupported")
        if not from_godot and any(field in a for field in ("navigation_mesh_path", "companion_blend_path", "terrain3d_publication")):
            raise ConversionError(f"assets[{i}] Godot-only fields require Godot source_owner")
        for field in ("source_mesh_path", "collision_mesh_path", "edf_stem", "navigation_mesh_path", "companion_blend_path"):
            if field in a:
                string(a[field], f"assets[{i}].{field}", nonempty=(field == "source_mesh_path"), trim_safe=True)
        if "edf_stem" in a and not re.fullmatch(r"[a-z0-9_]{16}", a["edf_stem"]):
            if a["edf_stem"] != "":
                raise ConversionError(f"assets[{i}].edf_stem must be 16 lowercase letters/digits/underscores")
        if a.get("navigation_mesh_path") and Path(a["navigation_mesh_path"]).suffix.lower() != ".obj":
            raise ConversionError(f"assets[{i}].navigation_mesh_path must be OBJ")
        if a.get("companion_blend_path") and Path(a["companion_blend_path"]).suffix.lower() != ".blend":
            raise ConversionError(f"assets[{i}].companion_blend_path must be .blend")
        if "terrain3d_publication" in a:
            obj(a["terrain3d_publication"], f"assets[{i}].terrain3d_publication")
        if a.get("uv_mode") not in {"auto", "preserve_obj", "world_box"}:
            raise ConversionError(f"assets[{i}].uv_mode is unsupported")
        if a.get("bake_anchor") not in {"origin", "center_aabb", "top_center_aabb"}:
            raise ConversionError(f"assets[{i}].bake_anchor is unsupported")
        mode = a.get("material_mode")
        pbr_3slot = {"standard_pbr_static_v1", "pbr_alpha_cutout_v1", "pbr_emissive_v1", "pbr_alpha_blend_v1", "glass_v1"}
        if mode not in ({"none", "terrain_pbr_3uv_v1"} | pbr_3slot):
            raise ConversionError(f"assets[{i}].material_mode is unsupported")
        pbr_fields = ("albedo_path", "normal_path", "packed_path")
        terrain_fields = ("occlusion_path", "dirt_path")
        if mode in ({"terrain_pbr_3uv_v1"} | pbr_3slot):
            identifier(a.get("material_id"), f"assets[{i}].material_id")
            for field in pbr_fields + (terrain_fields if mode == "terrain_pbr_3uv_v1" else ()):
                value = string(a.get(field), f"assets[{i}].{field}", nonempty=True, trim_safe=True)
                if Path(value).suffix.lower() not in {".dds", ".png", ".tga"}:
                    raise ConversionError(f"assets[{i}].{field} must be DDS, PNG or TGA")
        if mode == "terrain_pbr_3uv_v1" and (a["asset_kind"] != "authored_terrain_mesh" or Path(a["source_mesh_path"]).suffix.lower() != ".fbx" or a.get("uv_mode") != "preserve_obj"):
            raise ConversionError(f"assets[{i}] Terrain 3UV requires a Terrain FBX with preserve_obj UV policy")
        if mode != "terrain_pbr_3uv_v1" and any(a.get(field) for field in terrain_fields):
            raise ConversionError(f"assets[{i}] occlusion/dirt paths require Terrain 3UV")
        if mode == "none" and any(a.get(field) for field in (*pbr_fields, "material_id")):
            raise ConversionError(f"assets[{i}] material_mode none cannot contain PBR inputs")
        if "material_bindings" in a:
            bindings = a["material_bindings"]
            if not isinstance(bindings, dict) or len(bindings) < 2:
                raise ConversionError(f"assets[{i}].material_bindings requires two or more named FBX slots")
            if (a["asset_kind"] != "authored_static_mesh" or Path(a["source_mesh_path"]).suffix.lower() != ".fbx"
                    or a.get("uv_mode") != "preserve_obj" or mode != "none" or any(a.get(field) for field in (*pbr_fields, *terrain_fields, "material_id"))):
                raise ConversionError(f"assets[{i}].material_bindings requires static FBX preserve_obj without single material")
            folded = set()
            for slot, mat in bindings.items():
                if not isinstance(slot, str) or not slot.strip() or slot != slot.strip() or "\x00" in slot or slot.casefold() in folded:
                    raise ConversionError(f"assets[{i}].material_bindings has invalid/duplicate slot")
                folded.add(slot.casefold())
                mat = obj(mat, f"assets[{i}].material_bindings[{slot!r}]")
                if set(mat) != {"material_id", "material_mode", "albedo_path", "normal_path", "packed_path"}:
                    raise ConversionError(f"assets[{i}].material_bindings[{slot!r}] requires exact Standard PBR fields")
                if mat.get("material_mode") not in {"standard_pbr_static_v1", "legacy_static_noao_v1"}:
                    raise ConversionError(f"assets[{i}].material_bindings[{slot!r}].material_mode must be standard_pbr_static_v1 or legacy_static_noao_v1")
                identifier(mat.get("material_id"), f"assets[{i}].material_bindings[{slot!r}].material_id")
                for field in pbr_fields:
                    value = string(mat.get(field), f"assets[{i}].material_bindings[{slot!r}].{field}", nonempty=True, trim_safe=True)
                    if "\x00" in value or Path(value).suffix.lower() not in {".dds", ".png", ".tga"}:
                        raise ConversionError(f"assets[{i}].material_bindings[{slot!r}].{field} requires DDS, PNG or TGA")
        if a.get("collision_mode") not in {"render_mesh", "source_mesh"}:
            raise ConversionError(f"assets[{i}].collision_mode is unsupported")
        if a["collision_mode"] == "source_mesh" and not a.get("collision_mesh_path"):
            raise ConversionError(f"assets[{i}].collision_mesh_path is required for source_mesh collision")
        if a["collision_mode"] == "render_mesh" and a.get("collision_mesh_path"):
            raise ConversionError(f"assets[{i}].collision_mesh_path is invalid for render_mesh collision")
        if "meters_per_tile" in a and number(a["meters_per_tile"], f"assets[{i}].meters_per_tile") <= 0:
            raise ConversionError(f"assets[{i}].meters_per_tile must be positive")

        # K44 F3/W-009: these authoring definitions already exist in R82 and
        # have editor-native EDF6MapAssetDefinition properties. Preserve the
        # *definitions*, never their baked resource output. Reject any shape
        # that the existing Godot Map Source exporter could silently change.
        if "water" in a and "water_surface_r51" in a:
            raise ConversionError(f"assets[{i}] requires exactly one Water R51 alias")
        if any(field in a and a[field] is None for field in ("water", "water_surface_r51", "manual_lod", "destructible")):
            raise ConversionError(f"assets[{i}] advanced R82 definition cannot be null")
        water = a.get("water", a.get("water_surface_r51"))
        lod = a.get("manual_lod")
        destroyed = a.get("destructible")
        experimental = a.get("experimental_fmep")
        if water is not None:
            water_asset_count += 1
            if water_asset_count > 1:
                raise ConversionError("retained Water R51 allows one distinct water asset per map")
            water = obj(water, f"assets[{i}].water")
            water_fields = {"parameters", "bubble_texture", "bubble_source", "bubble_lod_source", "normal_texture", "normal_source", "normal_lod_source"}
            only_keys(water, water_fields, f"assets[{i}].water")
            if set(water) != water_fields:
                raise ConversionError(f"assets[{i}].water requires all seven retained fields")
            if (a["asset_kind"] != "authored_static_mesh" or a["collision_mode"] != "render_mesh"
                    or a["uv_mode"] != "preserve_obj" or Path(a["source_mesh_path"]).suffix.lower() != ".obj"
                    or mode != "none" or not re.fullmatch(r"[a-z0-9_]{16}", a.get("edf_stem", ""))):
                raise ConversionError(f"assets[{i}].water requires Static UV OBJ, render_mesh, no PBR, 16-char edf_stem")
            for prefix in ("bubble", "normal"):
                tex = string(water[f"{prefix}_texture"], f"assets[{i}].water.{prefix}_texture", nonempty=True, trim_safe=True)
                if "/" in tex or "\\" in tex or not tex.lower().endswith(".dds"):
                    raise ConversionError(f"assets[{i}].water.{prefix}_texture must be a DDS basename")
                for key in (f"{prefix}_source", f"{prefix}_lod_source"):
                    string(water[key], f"assets[{i}].water.{key}", nonempty=True, trim_safe=True)
            obj(water["parameters"], f"assets[{i}].water.parameters")
        if lod is not None:
            lod = obj(lod, f"assets[{i}].manual_lod")
            only_keys(lod, {"source_mesh_path", "edf_stem"}, f"assets[{i}].manual_lod")
            if (a["asset_kind"] != "authored_static_mesh" or Path(a["source_mesh_path"]).suffix.lower() not in {".obj", ".fbx"}):
                raise ConversionError(f"assets[{i}].manual_lod requires authored Static mesh")
            if "source_mesh_path" not in lod:
                raise ConversionError(f"assets[{i}].manual_lod requires source_mesh_path")
            string(lod["source_mesh_path"], f"assets[{i}].manual_lod.source_mesh_path", nonempty=True, trim_safe=True)
            if Path(lod["source_mesh_path"]).suffix.lower() not in {".obj", ".fbx"}:
                raise ConversionError(f"assets[{i}].manual_lod source mesh must be OBJ/FBX")
            stem = string(lod.get("edf_stem", a.get("edf_stem")), f"assets[{i}].manual_lod.edf_stem", nonempty=True, trim_safe=True)
            if not re.fullmatch(r"[a-z0-9_]{16}", stem) or stem != a.get("edf_stem"):
                raise ConversionError(f"assets[{i}].manual_lod stem must match explicit base edf_stem")
        if destroyed is not None:
            destroyed = obj(destroyed, f"assets[{i}].destructible")
            only_keys(destroyed, {"destroyed_mesh_path"}, f"assets[{i}].destructible")
            if (a["asset_kind"] != "authored_static_mesh" or Path(a["source_mesh_path"]).suffix.lower() != ".obj"
                    or "destroyed_mesh_path" not in destroyed):
                raise ConversionError(f"assets[{i}].destructible requires authored Static OBJ and destroyed_mesh_path")
            string(destroyed["destroyed_mesh_path"], f"assets[{i}].destructible.destroyed_mesh_path", nonempty=True, trim_safe=True)
            if Path(destroyed["destroyed_mesh_path"]).suffix.lower() != ".obj":
                raise ConversionError(f"assets[{i}].destructible destroyed mesh must be OBJ")
        if (water is not None or experimental) and (lod is not None or destroyed is not None):
            raise ConversionError(f"assets[{i}] Water/FMEP cannot be combined with Manual LOD/Destructible")
        if lod is not None and destroyed is not None:
            raise ConversionError(f"assets[{i}] retained R62 does not allow Manual LOD and Destructible on one asset")
        if water is not None and experimental:
            raise ConversionError(f"assets[{i}] Water and FMEP cannot be combined")
        fmep_fields = {"fmep_stem", "fmep_material_profile", "fmep_resource_mode", "fmep_resource_rab", "fmep_projected_arrays", "fmep_paint_profile_json"}
        if experimental is not None:
            if experimental is not True:
                raise ConversionError(f"assets[{i}].experimental_fmep must be true if present")
            allowed_exts = {".fbx", ".obj"} if a.get("terrain3d_publication") or project.get("allow_mixed_fmep_bundle") else {".fbx"}
            if (project.get("allow_experimental_fmep") is not True
                    or a["asset_kind"] != "authored_terrain_mesh" or mode != "none"
                    or Path(a["source_mesh_path"]).suffix.lower() not in allowed_exts):
                raise ConversionError(f"assets[{i}].experimental_fmep requires supported Terrain mesh, material none and project opt-in")
            stem = string(a.get("fmep_stem"), f"assets[{i}].fmep_stem", nonempty=True, trim_safe=True)
            if not re.fullmatch(r"[a-z0-9_]{16}", stem):
                raise ConversionError(f"assets[{i}].fmep_stem requires a lowercase 16-character stem")
            string(a.get("fmep_material_profile"), f"assets[{i}].fmep_material_profile", nonempty=True, trim_safe=True)
            resource_mode = a.get("fmep_resource_mode")
            if resource_mode == "RAB":
                if "fmep_projected_arrays" in a:
                    raise ConversionError(f"assets[{i}].fmep RAB excludes projected arrays")
                resource = string(a.get("fmep_resource_rab"), f"assets[{i}].fmep_resource_rab", nonempty=True, trim_safe=True)
                if Path(resource).suffix.lower() != ".rab":
                    raise ConversionError(f"assets[{i}].fmep_resource_rab must be RAB")
            elif resource_mode == "PROJECTED_ARRAYS":
                if "fmep_resource_rab" in a:
                    raise ConversionError(f"assets[{i}].fmep projected arrays exclude RAB")
                arrays = obj(a.get("fmep_projected_arrays"), f"assets[{i}].fmep_projected_arrays")
                keys = {"color_array", "color_lod_array", "normal_array", "normal_lod_array"}
                if set(arrays) != keys:
                    raise ConversionError(f"assets[{i}].fmep_projected_arrays requires exactly four DDS fields")
                for key in keys:
                    path = string(arrays[key], f"assets[{i}].fmep_projected_arrays.{key}", nonempty=True, trim_safe=True)
                    if Path(path).suffix.lower() != ".dds":
                        raise ConversionError(f"assets[{i}].fmep_projected_arrays.{key} requires DDS")
            else:
                raise ConversionError(f"assets[{i}].fmep_resource_mode is unsupported")
            if "fmep_paint_profile_json" in a:
                path = string(a["fmep_paint_profile_json"], f"assets[{i}].fmep_paint_profile_json", nonempty=True, trim_safe=True)
                if Path(path).suffix.lower() != ".json":
                    raise ConversionError(f"assets[{i}].fmep_paint_profile_json must be JSON")
        elif fmep_fields & a.keys():
            raise ConversionError(f"assets[{i}] stray FMEP fields without experimental_fmep opt-in")
        if "material_bindings" in a and any(x is not None and x is not False for x in (water, lod, destroyed, experimental)):
            raise ConversionError(f"assets[{i}] advanced R82 profiles cannot combine with FBX material_bindings")

    # K35 W-009: R82 authored Static Scatter is not a list of baked object
    # placements. Import it as existing editor-native EDF6MapStaticScatter nodes.
    scatter = root.get("static_scatter")
    scatter_sets = []
    if scatter is not None:
        scatter = obj(scatter, "static_scatter")
        only_keys(scatter, {"schema", "sets"}, "static_scatter")
        if scatter.get("schema") != "EDF6_MAP_TOOLS_STATIC_SCATTER_V1":
            raise ConversionError("unsupported fields: static_scatter schema is not retained R82 V1")
        if not isinstance(scatter.get("sets"), list) or (not scatter["sets"] and not from_godot):
            raise ConversionError("static_scatter.sets must be a non-empty array (except empty Godot export)")
        if scatter["sets"] and (fresh_navmesh is None or not fresh_navmesh["enabled"]):
            raise ConversionError("static_scatter requires the retained enabled Fresh NAV source")
        seen_sets = set()
        required = {"id", "asset_ref", "count", "instance_prefix", "min_distance_xz", "navigation_groups",
                    "seed", "surface_offset_y", "uniform_scale", "yaw_deg"}
        asset_by_name = {a["asset_id"].casefold(): a for a in assets}
        for i, raw in enumerate(scatter["sets"]):
            entry = obj(raw, f"static_scatter.sets[{i}]")
            only_keys(entry, required | {"bounds_xz"}, f"static_scatter.sets[{i}]")
            if not required <= entry.keys():
                raise ConversionError(f"static_scatter.sets[{i}] has implicit/unsupported R82 defaults")
            sid = identifier(entry["id"], f"static_scatter.sets[{i}].id")
            if sid.casefold() in seen_sets:
                raise ConversionError("static_scatter.sets has duplicate IDs")
            seen_sets.add(sid.casefold())
            prefix = identifier(entry["instance_prefix"], f"static_scatter.sets[{i}].instance_prefix")
            aid = identifier(entry["asset_ref"], f"static_scatter.sets[{i}].asset_ref")
            asset = asset_by_name.get(aid.casefold())
            if asset is None or asset["asset_kind"] != "authored_static_mesh":
                raise ConversionError(f"static_scatter.sets[{i}] requires an ordinary authored Static asset")
            count = entry["count"]
            seed = entry["seed"]
            if type(count) is not int or not 1 <= count <= 10000 or type(seed) is not int or not 0 <= seed <= 2147483647:
                raise ConversionError(f"static_scatter.sets[{i}] count/seed outside retained editor range")
            min_distance = number(entry["min_distance_xz"], f"static_scatter.sets[{i}].min_distance_xz")
            offset = number(entry["surface_offset_y"], f"static_scatter.sets[{i}].surface_offset_y")
            scale_range = vector(entry["uniform_scale"], 2, f"static_scatter.sets[{i}].uniform_scale", positive=True)
            yaw = vector(entry["yaw_deg"], 2, f"static_scatter.sets[{i}].yaw_deg")
            if min_distance < 0 or scale_range[0] > scale_range[1] or yaw[0] > yaw[1]:
                raise ConversionError(f"static_scatter.sets[{i}] range is invalid")
            groups = entry["navigation_groups"]
            if not isinstance(groups, list) or not groups or any(not isinstance(g, str) or not g.strip() or "\x00" in g for g in groups):
                raise ConversionError(f"static_scatter.sets[{i}] navigation_groups is invalid")
            bounds = entry.get("bounds_xz")
            if bounds is not None:
                if not isinstance(bounds, list) or len(bounds) != 4:
                    raise ConversionError(f"static_scatter.sets[{i}] bounds_xz must be four numbers")
                bounds = [number(v, f"static_scatter.sets[{i}].bounds_xz") for v in bounds]
                if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
                    raise ConversionError(f"static_scatter.sets[{i}] bounds_xz is not positive")
            scatter_sets.append((sid, asset["asset_id"], prefix, count, seed, min_distance, offset, scale_range, yaw, groups, bounds))

    # F3/R8: keep authored stack plans editable in the existing native Godot
    # class. Never replace the plan with baked per-floor instances here.
    stacks = root.get("building_stacks", [])
    if not isinstance(stacks, list):
        raise ConversionError("building_stacks must be an array")
    canonical_stacks = []
    seen_stacks = set()
    asset_by_name = {a["asset_id"].casefold(): a for a in assets}
    stack_fields = {"id", "stack_id", "base_asset_id", "middle_asset_ids", "top_asset_id",
                    "levels", "level_count", "level_height", "pattern", "middle_plan",
                    "seed", "yaw_step_degrees", "yaw_per_level_deg", "position", "rotation_deg", "scale"}
    for i, raw in enumerate(stacks):
        row = obj(raw, f"building_stacks[{i}]")
        only_keys(row, stack_fields, f"building_stacks[{i}]")
        for aliases in (("id", "stack_id"), ("levels", "level_count"),
                        ("pattern", "middle_plan"), ("yaw_step_degrees", "yaw_per_level_deg")):
            if sum(k in row for k in aliases) != 1:
                raise ConversionError(f"building_stacks[{i}] requires exactly one of {aliases}")
        sid = identifier(row.get("id", row.get("stack_id")), f"building_stacks[{i}].id")
        if sid.casefold() in seen_stacks:
            raise ConversionError(f"duplicate building stack ID {sid!r}")
        seen_stacks.add(sid.casefold())
        base = row.get("base_asset_id", "")
        top = row.get("top_asset_id", "")
        middles = row.get("middle_asset_ids", [])
        if not isinstance(middles, list) or len(middles) > 3:
            raise ConversionError(f"building_stacks[{i}].middle_asset_ids supports 0..3 modules")
        for field, value in (("base_asset_id", base), ("top_asset_id", top)):
            string(value, f"building_stacks[{i}].{field}", trim_safe=True)
        ids = [base, *middles, top]
        if not any(ids):
            raise ConversionError(f"building_stacks[{i}] requires at least one authored Static module")
        canonical_ids = []
        for j, aid in enumerate(ids):
            if aid == "" and j in (0, len(ids) - 1):
                canonical_ids.append("")
                continue
            aid = identifier(aid, f"building_stacks[{i}].asset_id[{j}]")
            asset = asset_by_name.get(aid.casefold())
            if asset is None or asset["asset_kind"] != "authored_static_mesh":
                raise ConversionError(f"building_stacks[{i}] requires authored Static asset {aid!r}")
            canonical_ids.append(asset["asset_id"])
        base, top = canonical_ids[0], canonical_ids[-1]
        middles = canonical_ids[1:-1]
        levels = row.get("levels", row.get("level_count"))
        seed = row.get("seed")
        if type(levels) is not int or not 1 <= levels <= 1024 or type(seed) is not int or not 0 <= seed <= 2147483647:
            raise ConversionError(f"building_stacks[{i}] level count/seed outside supported range")
        pattern = row.get("pattern", row.get("middle_plan"))
        if pattern not in {"A_ONLY", "CYCLE", "RANDOM_SEEDED"}:
            raise ConversionError(f"building_stacks[{i}] unsupported middle plan")
        height = number(row.get("level_height"), f"building_stacks[{i}].level_height")
        yaw_step = number(row.get("yaw_step_degrees", row.get("yaw_per_level_deg")), f"building_stacks[{i}].yaw_per_level_deg")
        if height <= 0 or (levels - bool(base) > 0 and not middles):
            raise ConversionError(f"building_stacks[{i}] invalid floor height/middle modules")
        position = vector(row.get("position"), 3, f"building_stacks[{i}].position")
        rotation = vector(row.get("rotation_deg"), 3, f"building_stacks[{i}].rotation_deg")
        scale = vector(row.get("scale"), 3, f"building_stacks[{i}].scale", positive=True)
        if abs(rotation[0]) > 1e-6 or abs(rotation[2]) > 1e-6:
            raise ConversionError(f"building_stacks[{i}] requires yaw-only root rotation")
        canonical_stacks.append((sid, base, middles, top, levels, height, pattern, seed, yaw_step,
                                 position, rotation, scale))

    # K45 F3/W-009: native Grass R53 and Collapse R60 have existing editor
    # nodes and retained build contracts. Preserve authored polygons/modules,
    # not baked grass meshes or a guessed R62 physics payload.
    grass_regions = root.get("native_grass_regions", [])
    if not isinstance(grass_regions, list) or ("native_grass_regions" in root and not grass_regions):
        raise ConversionError("native_grass_regions must be a non-empty array if present")
    species = root.get("native_grass_species", "sk_grassleaf504a")
    if species not in {"sk_grassleaf504a", "sk_grassleaf501a"}:
        raise ConversionError("native_grass_species is not a retained R53 species")
    if "native_grass_species" in root and not grass_regions:
        raise ConversionError("native_grass_species requires native_grass_regions")
    if species == "sk_grassleaf501a" and project.get("allow_experimental_native_grass") is not True:
        raise ConversionError("experimental R53 species requires project.allow_experimental_native_grass=true")
    canonical_grass = []
    grass_names = set()
    for i, raw in enumerate(grass_regions):
        region = obj(raw, f"native_grass_regions[{i}]")
        only_keys(region, {"name", "points"}, f"native_grass_regions[{i}]")
        name = node_name(region.get("name"), f"native_grass_regions[{i}].name")
        if name.casefold() in grass_names:
            raise ConversionError("duplicate native grass region name")
        grass_names.add(name.casefold())
        points = region.get("points")
        if not isinstance(points, list) or len(points) < 3 or len(points) > 4096:
            raise ConversionError(f"native_grass_regions[{i}] requires 3..4096 polygon points")
        canonical = [vector(p, 3, f"native_grass_regions[{i}].points[{j}]") for j, p in enumerate(points)]
        if len({(p[0], p[2]) for p in canonical}) != len(canonical):
            raise ConversionError(f"native_grass_regions[{i}] polygon repeats XZ vertices")
        area = sum(canonical[j][0]*canonical[(j+1)%len(canonical)][2] - canonical[(j+1)%len(canonical)][0]*canonical[j][2] for j in range(len(canonical)))*0.5
        if abs(area) < 1e-6:
            raise ConversionError(f"native_grass_regions[{i}] polygon has zero XZ area")
        canonical_grass.append((name, canonical))

    collapses = root.get("collapse_groups", [])
    if not isinstance(collapses, list):
        raise ConversionError("collapse_groups must be an array")
    canonical_collapses = []
    seen_collapse = set()
    for i, raw in enumerate(collapses):
        group = obj(raw, f"collapse_groups[{i}]")
        only_keys(group, {"group_id", "module_asset_ids", "modules", "link_pairs", "links"}, f"collapse_groups[{i}]")
        for aliases in (("module_asset_ids", "modules"), ("link_pairs", "links")):
            if sum(key in group for key in aliases) != 1:
                raise ConversionError(f"collapse_groups[{i}] requires exactly one of {aliases}")
        gid = identifier(group.get("group_id"), f"collapse_groups[{i}].group_id")
        if gid.casefold() in seen_collapse:
            raise ConversionError("duplicate collapse group_id")
        seen_collapse.add(gid.casefold())
        modules = group.get("module_asset_ids", group.get("modules"))
        if not isinstance(modules, list) or len(modules) < 2:
            raise ConversionError(f"collapse_groups[{i}] requires at least two modules")
        ids = []
        for j, mid in enumerate(modules):
            mid = identifier(mid, f"collapse_groups[{i}].modules[{j}]")
            resolved = asset_by_name.get(mid.casefold())
            if resolved is None or not isinstance(resolved.get("destructible"), dict):
                raise ConversionError(f"collapse_groups[{i}] module must resolve to Destructible asset: {mid}")
            ids.append(resolved["asset_id"])
        if len({aid.casefold() for aid in ids}) != len(ids):
            raise ConversionError(f"collapse_groups[{i}] duplicate module asset")
        links = group.get("link_pairs", group.get("links"))
        if not isinstance(links, list):
            raise ConversionError(f"collapse_groups[{i}].link_pairs must be an array")
        canonical_links = []
        seen_links = set()
        indices = {aid.casefold(): idx for idx, aid in enumerate(ids)}
        for j, link in enumerate(links):
            if isinstance(link, str):
                pair = [v.strip() for v in link.split(',')]
                if len(pair) != 2 or any(not v for v in pair) or any(v.casefold() not in indices for v in pair):
                    raise ConversionError(f"collapse_groups[{i}].link_pairs[{j}] needs two known asset IDs")
                first, second = (indices[v.casefold()] for v in pair)
            elif isinstance(link, list) and len(link) == 2 and all(type(v) is int for v in link):
                first, second = link
            else:
                raise ConversionError(f"collapse_groups[{i}].link_pairs[{j}] must be ID pair or index pair")
            if not (0 <= first < len(ids) and 0 <= second < len(ids)) or first == second:
                raise ConversionError(f"collapse_groups[{i}].link_pairs[{j}] invalid endpoint or self-link")
            key = tuple(sorted((first, second)))
            if key in seen_links:
                raise ConversionError(f"collapse_groups[{i}] duplicate/reverse duplicate link")
            seen_links.add(key)
            canonical_links.append(f"{ids[first]},{ids[second]}")
        canonical_collapses.append((gid, ids, canonical_links))

    objects = root.get("objects")
    if not isinstance(objects, list) or not objects:
        raise ConversionError("objects must be a non-empty array; generator-only frozen maps require separate eligibility")
    instance_ids = set()
    object_fields = {"instance_id", "object_name", "kind", "asset_id", "position", "rotation_deg", "scale", "navigation_group", "basis"}
    canonical_objects = []
    for i, raw in enumerate(objects):
        row = obj(raw, f"objects[{i}]")
        only_keys(row, object_fields, f"objects[{i}]")
        iid = identifier(row.get("instance_id"), f"objects[{i}].instance_id")
        if iid.casefold() in instance_ids:
            raise ConversionError(f"duplicate instance_id {iid!r} under case-folded comparison")
        instance_ids.add(iid.casefold())
        if row.get("kind") not in {"authored_terrain_mesh", "authored_static_mesh"}:
            raise ConversionError(f"objects[{i}].kind is unsupported")
        aid = identifier(row.get("asset_id"), f"objects[{i}].asset_id")
        if aid.casefold() not in asset_ids:
            raise ConversionError(f"objects[{i}].asset_id is unresolved")
        if row["kind"] != next(a["asset_kind"] for a in assets if a["asset_id"].casefold() == aid.casefold()):
            raise ConversionError(f"objects[{i}].kind does not match its referenced asset kind")
        name = node_name(row.get("object_name", iid), f"objects[{i}].object_name")
        if not from_godot and name != iid:
            raise ConversionError(f"objects[{i}].object_name must match instance_id in frozen importer output")
        position = vector(row.get("position"), 3, f"objects[{i}].position")
        rotation = vector(row.get("rotation_deg"), 3, f"objects[{i}].rotation_deg")
        scale = vector(row.get("scale", [1, 1, 1]), 3, f"objects[{i}].scale", positive=True)
        if "basis" in row:
            if not from_godot:
                raise ConversionError(f"objects[{i}].basis requires Godot source_owner")
            basis = row["basis"]
            if not isinstance(basis, list) or len(basis) != 3:
                raise ConversionError(f"objects[{i}].basis must be three source basis columns")
            basis = [vector(column, 3, f"objects[{i}].basis[{j}]") for j, column in enumerate(basis)]
            expected_basis = godot_zyx_basis_columns(rotation, scale)
            if any(abs(basis[j][k]-expected_basis[j][k]) > 1e-3 for j in range(3) for k in range(3)):
                raise ConversionError(f"objects[{i}].basis contains shear/mirror or differs from ZYX Euler/scale")
        nav_group = row.get("navigation_group")
        if row["kind"] == "authored_terrain_mesh":
            string(nav_group, f"objects[{i}].navigation_group", nonempty=True, trim_safe=True)
        elif nav_group is not None:
            raise ConversionError(f"objects[{i}].navigation_group is only valid for terrain assets")
        canonical_objects.append((iid, name, row, asset_ids[aid.casefold()], position, rotation, scale))

    # A direct-child node's name is the retained Grass export identity. Do not
    # silently rename it if it collides with a generated/ordinary scene node.
    scene_names = [a['asset_id']+' Asset' for a in assets]
    scene_names += ['Static Scatter '+row[0] for row in scatter_sets]
    scene_names += ['Building Stack '+row[0] for row in canonical_stacks]
    scene_names += ['Collapse Group '+row[0] for row in canonical_collapses]
    scene_names += [row[1] for row in canonical_objects]
    scene_names += [row[0] for row in canonical_grass]
    if len(scene_names) != len({name.casefold() for name in scene_names}):
        raise ConversionError('Map Source has colliding Godot scene child names')

    # These node properties are intentionally in scene form, so Godot makes them
    # editable as ordinary Node3D transforms without losing source Euler values.
    lines = ["[gd_scene format=3]", "", f"[node name=\"Map Source\" type=\"EDF6MapProject3D\"]"]
    prop(lines, "project_id", project_id)
    prop(lines, "display_name", display_name)
    prop(lines, "map_family", family)
    prop(lines, "weather_mode", project["weather_mode"])
    if weather_mode == "authored_weather_v1" and "weather_params" in project:
        prop(lines, "weather_params", project["weather_params"])
    if weather_mode == "source_profile":
        for field in ("weather_profile", "weather_profile_json", "weather_local_rmpa_json", "weather_resource_rab"):
            prop(lines, field, project[field])
    lines.extend([f"gameplay_center_xz = {gvec(center, 'Vector2')}", f"gameplay_half_extents_xz = {gvec(half, 'Vector2')}", f"gameplay_vertical_center = {gnum(vertical_center)}", f"gameplay_vertical_half_extent = {gnum(vertical_half)}"])
    if fresh_navmesh is not None:
        prop(lines, "fresh_navmesh_enabled", fresh_navmesh["enabled"])
        prop(lines, "navmesh_mode", fresh_navmesh["mode"])
        if "source_path" in fresh_navmesh:
            prop(lines, "navmesh_source_path", fresh_navmesh["source_path"])
        if "navigation_groups" in fresh_navmesh:
            lines.append('navmesh_navigation_groups = PackedStringArray(' + ', '.join(gstr(g) for g in nav_groups) + ')')
    if project.get("allow_experimental_fmep") is True:
        prop(lines, "allow_experimental_fmep", True)
        if "fmep_sgott_path" in project:
            prop(lines, "fmep_sgott_path", project["fmep_sgott_path"])
    if project.get("allow_mixed_fmep_offline") is True:
        prop(lines, "allow_mixed_fmep_offline", True)
    if project.get("allow_mixed_fmep_bundle") is True:
        prop(lines, "allow_mixed_fmep_bundle", True)
    if project.get('allow_experimental_native_grass') is True:
        prop(lines, 'allow_experimental_native_grass', True)
    if canonical_grass:
        prop(lines, 'native_grass_species', species)

    asset_prop_map = {"asset_id":"asset_id", "asset_kind":"asset_kind", "source_mesh_path":"source_mesh_path", "uv_mode":"uv_mode", "bake_anchor":"bake_anchor", "material_mode":"material_mode", "material_id":"material_id", "material_bindings":"material_bindings", "albedo_path":"albedo_path", "normal_path":"normal_path", "packed_path":"packed_path", "occlusion_path":"occlusion_path", "dirt_path":"dirt_path", "collision_mode":"collision_mode", "collision_mesh_path":"collision_mesh_path", "meters_per_tile":"meters_per_tile", "edf_stem":"edf_stem", "companion_blend_path":"companion_blend_path", "navigation_mesh_path":"navigation_mesh_path"}
    for a in assets:
        aid = a["asset_id"]
        lines.extend(["", f"[node name={gstr(aid + ' Asset')} type=\"EDF6MapAssetDefinition\" parent=\".\"]"])
        for source, dest in asset_prop_map.items():
            if source in a:
                prop(lines, dest, a[source])
        if 'terrain3d_publication' in a:
            prop(lines, 'metadata/edf6_terrain3d_publication_k14', a['terrain3d_publication'])
        water = a.get("water", a.get("water_surface_r51"))
        if water is not None:
            prop(lines, "water_surface_r51", True)
            for source, dest in (("bubble_texture", "water_bubble_texture"),
                                 ("bubble_source", "water_bubble_source"),
                                 ("bubble_lod_source", "water_bubble_lod_source"),
                                 ("normal_texture", "water_normal_texture"),
                                 ("normal_source", "water_normal_source"),
                                 ("normal_lod_source", "water_normal_lod_source"),
                                 ("parameters", "water_parameters")):
                prop(lines, dest, water[source])
        if "manual_lod" in a:
            prop(lines, "manual_lod_r60", True)
            prop(lines, "manual_lod_source_path", a["manual_lod"]["source_mesh_path"])
            prop(lines, "manual_lod_stem", a["manual_lod"].get("edf_stem", a["edf_stem"]))
        if "destructible" in a:
            prop(lines, "destructible_prop_r60", True)
            prop(lines, "destroyed_mesh_path", a["destructible"]["destroyed_mesh_path"])
        if a.get("experimental_fmep") is True:
            prop(lines, "experimental_fmep", True)
            for source, dest in (("fmep_stem", "fmep_stem"),
                                 ("fmep_material_profile", "fmep_material_profile"),
                                 ("fmep_resource_mode", "fmep_resource_mode"),
                                 ("fmep_resource_rab", "fmep_resource_rab"),
                                 ("fmep_paint_profile_json", "fmep_paint_profile_json")):
                if source in a:
                    prop(lines, dest, a[source])
            if a["fmep_resource_mode"] == "PROJECTED_ARRAYS":
                arrays = a["fmep_projected_arrays"]
                for source, dest in (("color_array", "fmep_color_array"),
                                     ("color_lod_array", "fmep_color_lod_array"),
                                     ("normal_array", "fmep_normal_array"),
                                     ("normal_lod_array", "fmep_normal_lod_array")):
                    prop(lines, dest, arrays[source])

    for sid, aid, prefix, count, seed, min_distance, offset, scale_range, yaw, groups, bounds in scatter_sets:
        lines.extend(["", f"[node name={gstr('Static Scatter ' + sid)} type=\"EDF6MapStaticScatter\" parent=\".\"]"])
        prop(lines, "scatter_id", sid)
        prop(lines, "asset_id", aid)
        prop(lines, "instance_prefix", prefix)
        prop(lines, "count", count)
        prop(lines, "seed", seed)
        prop(lines, "min_distance_xz", min_distance)
        prop(lines, "surface_offset_y", offset)
        lines.append(f"uniform_scale = {gvec(scale_range, 'Vector2')}")
        lines.append(f"yaw_deg = {gvec(yaw, 'Vector2')}")
        lines.append("navigation_groups = PackedStringArray(" + ", ".join(gstr(g) for g in groups) + ")")
        if bounds is not None:
            prop(lines, "limit_to_bounds", True)
            lines.append(f"bounds_min_xz = {gvec(bounds[:2], 'Vector2')}")
            lines.append(f"bounds_max_xz = {gvec(bounds[2:], 'Vector2')}")

    for sid, base, middles, top, levels, height, pattern, seed, yaw_step, position, rotation, scale in canonical_stacks:
        lines.extend(["", f"[node name={gstr('Building Stack ' + sid)} type=\"EDF6MapBuildingStack\" parent=\".\"]"])
        prop(lines, "stack_id", sid)
        prop(lines, "base_asset_id", base)
        lines.append("middle_asset_ids = PackedStringArray(" + ", ".join(gstr(v) for v in middles) + ")")
        prop(lines, "top_asset_id", top)
        prop(lines, "level_count", levels)
        prop(lines, "level_height", height)
        prop(lines, "middle_plan", pattern)
        prop(lines, "seed", seed)
        prop(lines, "yaw_per_level_deg", yaw_step)
        lines.append("rotation_order = 5")
        lines.extend([f"position = {gvec(position)}", f"rotation_degrees = {gvec(rotation)}", f"scale = {gvec(scale)}"])

    for gid, modules, links in canonical_collapses:
        lines.extend(['', f'[node name={gstr("Collapse Group " + gid)} type="EDF6MapCollapseGroup" parent="."]'])
        prop(lines, 'group_id', gid)
        lines.append('module_asset_ids = PackedStringArray(' + ', '.join(gstr(v) for v in modules) + ')')
        lines.append('link_pairs = PackedStringArray(' + ', '.join(gstr(v) for v in links) + ')')

    for name, points in canonical_grass:
        lines.extend(['', f'[node name={gstr(name)} type="EDF6MapGrassRegion" parent="."]'])
        numbers = [gnum(value) for point in points for value in point]
        lines.append('outline = PackedVector3Array(' + ', '.join(numbers) + ')')

    for iid, name, row, canonical_aid, position, rotation, scale in canonical_objects:
        lines.extend(["", f"[node name={gstr(name)} type=\"EDF6MapObject3D\" parent=\".\"]"])
        prop(lines, "instance_id", iid)
        prop(lines, "object_kind", row["kind"])
        prop(lines, "asset_id", canonical_aid)
        if "navigation_group" in row:
            prop(lines, "navigation_group", row["navigation_group"])
        # The frozen compiler and Godot exporter both use EDF Euler ZYX.
        lines.append("rotation_order = 5")
        lines.extend([f"position = {gvec(position)}", f"rotation_degrees = {gvec(rotation)}", f"scale = {gvec(scale)}"])
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="EDF6_AUTHORING_SUITE_MAP_SOURCE_POC_V1 JSON")
    parser.add_argument("output", type=Path, help="destination .tscn")
    parser.add_argument("--force", action="store_true", help="replace an existing destination")
    args = parser.parse_args(argv)
    try:
        # The same K50 ownership rule applies to the standalone scene importer.
        # It is also loaded via spec_from_file_location in the original tests,
        # so resolve the guard as a sibling without requiring Backend on sys.path.
        guard_path = Path(__file__).resolve().with_name("authoring_suite_map_source_inputs_k50.py")
        spec = importlib.util.spec_from_file_location("_suite_scene_source_inputs_k50", guard_path)
        if spec is None or spec.loader is None:
            raise ConversionError("K50 Map Source path guard is missing")
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        if any(guard._has_symlink_component(path) for path in (args.source, args.output)):
            raise ConversionError("unsafe symlink/junction source or destination scene path")
        source = args.source.resolve()
        output = args.output.resolve()
        if source == output:
            raise ConversionError("output must not overwrite source JSON")
        if output.exists() and not args.force:
            raise ConversionError("destination exists; pass --force to replace it")
        scene = convert_document(json.loads(source.read_text(encoding="utf-8-sig")))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(scene, encoding="utf-8", newline="\n")
        print(json.dumps({"status": "PASS", "output": str(output)}))
        return 0
    except Exception as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

