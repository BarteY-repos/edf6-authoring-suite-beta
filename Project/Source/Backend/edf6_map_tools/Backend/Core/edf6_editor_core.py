#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, math, re, sys
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Any

try:
    from static_scatter_core import verify_project_static_scatter, ScatterError as StaticScatterError
except Exception:
    verify_project_static_scatter=None
    class StaticScatterError(ValueError): pass

SCHEMA = "EDF6_MAP_EDITOR_PROJECT_V0_1"
MAP_FAMILY_RE = re.compile(r"^IG_[A-Z0-9][A-Z0-9_]*$")
NATIVE_CATALOG_IDS = {"wooden_box_large","base_tent","forklift"}
FMEP_STEM_RE = re.compile(r"^[a-z0-9_]{1,63}$")
FMEP_MATERIAL_PROFILES = {"engine_resident_cap1_v1","engine_resident_planar_paint_v1","legacy_untextured_diag_v1"}

CAPABILITIES = {
    "static_mdb_v1": {
        "status": "RUNTIME_POSITIVE",
        "asset_kinds": ["terrain", "authored_static"],
        "features": {
            "geometry": "RUNTIME_POSITIVE",
            "placement_trs": "RUNTIME_POSITIVE",
            "positive_scale": "RUNTIME_POSITIVE_BAKED_GEOMETRY",
            "collision": "RUNTIME_POSITIVE_MAD_HKT",
            "terrain_walkable_collision_profile": "RUNTIME_POSITIVE_V16_CLASS3_INTERNAL",
            "authored_static_collision_profile": "RUNTIME_POSITIVE_CLASS6_INTERNAL",
            "albedo": "RUNTIME_POSITIVE",
            "normal": "RUNTIME_POSITIVE",
            "mask": "RUNTIME_POSITIVE",
            "named_materials": "RUNTIME_POSITIVE",
            "standard_pbr_static_v1": "RUNTIME_POSITIVE",
            "pbr_alpha_cutout_v1": "RUNTIME_POSITIVE_NATIVE_CORPUS_CLIP",
            "pbr_emissive_v1": "RUNTIME_POSITIVE_NATIVE_CORPUS_LIGHT",
            "pbr_alpha_blend_v1": "RUNTIME_POSITIVE_NATIVE_CORPUS_ALPHA",
            "glass_v1": "RUNTIME_POSITIVE_NATIVE_CORPUS_GLASS",
            "terrain_pbr_3uv_v1": "RUNTIME_POSITIVE_CURRENT_BUILD_BASIC_NC_3UV",
            "spatial_terrain_partition": "NOT_NATIVE_TERRAIN_BACKEND"
        },
    },
    "fmep_v0": {
        "status": "EXPERIMENTAL_RUNTIME_PARTIAL",
        "asset_kinds": ["terrain"],
        "features": {
            "geometry": "RUNTIME_POSITIVE",
            "fieldrender_leaf_partition": "RUNTIME_POSITIVE",
            "aabb_tree": "RUNTIME_POSITIVE",
            "placement": "RUNTIME_POSITIVE",
            "positive_scale": "RUNTIME_POSITIVE_BAKED_GEOMETRY",
            "collision_binding": "RUNTIME_POSITIVE",
            "authored_texture_material_rendering": "CAP1_RUNTIME_NEGATIVE_GATE05_FIX2__CAP2_CFG4_DISCRIMINATOR_PENDING",
            "multi_material_terrain_paint": "OFFLINE_SOURCE_PROFILE_PLANAR_2_TO_4__CAP2_CFG4_DIRECT_RUNTIME_PENDING",
            "grass_scatter_authoring": "NOT_RUNTIME_QUALIFIED",
        },
    },
    "native_reuse_v1": {
        "status": "RUNTIME_POSITIVE_CURRENT_PRODUCT_PATH",
        "asset_kinds": ["native_prop"],
        "features": {
            "placement": "RUNTIME_POSITIVE",
            "rotation": "RUNTIME_POSITIVE",
            "resource_reuse": "RUNTIME_POSITIVE",
            "native_collision": "RUNTIME_POSITIVE",
            "native_material": "RUNTIME_POSITIVE",
            "current_mixed_full_map_integration": "RUNTIME_POSITIVE",
            "native_destruction_profile": "PROFILE_DEPENDENT__BASE_TENT_DIRECT_PASS",
            "arbitrary_instance_scale": "NOT_QUALIFIED",
        },
    },
    "native_reuse_v2": {
        "status": "RUNTIME_POSITIVE_FIX4_PROFILE_SET__ORDINARY_PRODUCT_INTEGRATION_WIP",
        "asset_kinds": ["native_prop"],
        "features": {
            "placement": "RUNTIME_POSITIVE_FIX4",
            "rotation": "RUNTIME_POSITIVE_FIX4",
            "resource_reuse": "RUNTIME_POSITIVE_FIX4",
            "native_collision": "RUNTIME_POSITIVE_FIX4_PLAYER_FILTER",
            "native_material": "RUNTIME_POSITIVE_FIX4",
            "native_physics": "RUNTIME_POSITIVE_FIX4",
            "ordinary_blender_product_integration": "OFFLINE_QUALIFIED_PENDING_EXACT_RUNTIME_SMOKE",
            "arbitrary_instance_scale": "NOT_QUALIFIED",
        },
    },
}


FRESH_NAVMESH_CAPABILITIES = {
    "status": "SOURCE_RECOVERED_AND_PRODUCT_INTEGRATED",
    "frontend": "BLENDER_ADDON",
    "preview_bridge": "V24_FRONTEND_NEUTRAL_JSON_CLI_V1_OFFLINE_PASS",
    "blender_preview_integration": "REAL_BLENDER_SMOKE_PASS_V25",
    "single_tile_basic_ai_traversal": "RUNTIME_POSITIVE_V16_UPPER_BRIDGE_LOWER_BIDIRECTIONAL",
    "polygonization": "V20_CLOSED_OFFLINE_NATIVE_LIKE",
    "clustering": "V19_CLOSED_OFFLINE_NATIVE_LIKE",
    "internal_graph_cost": "V12_RECOVERED_CLOSED_OFFLINE_HKHALF16",
    "active_clearance": "V12_RECOVERED_NATIVE_SHAPED_ROUNDTRIP_PASS__R2B_DIRECT_RUNTIME_PENDING",
    "root_named_variant_contract": "V25_1_NAVMESH_GRAPH_NULL_MEDIATOR_PER_TILE_OFFLINE_PASS",
    "runtime_low_high_root_profile": "V25_2_EXPLICIT_PER_TILE_LOW_XYZW_PAD10_HIGH_XYZW_PAD2_OFFLINE_PASS",
    "automatic_outdoor_tiling": "V12_RECOVERED_4_7_13_END_TO_END_PASS",
    "streaming_seams": "V12_RECOVERED_AUTO_QUICKMATCH_PASS",
    "integrated_v19_v20_v12_single_tile": "V25_1_OFFLINE_PASS__R2A_NULL_CLEARANCE_THEN_R2B_ACTIVE_CLEARANCE_RUNTIME_PENDING",
    "integrated_v19_v12_multitile": "V25_2_OFFLINE_PASS__R3_STREAMING_RUNTIME_READY_AFTER_R2B_PASS",
    "diagnostics": "V22_OFFLINE_PASS",
    "explicit_nonclaims": [
        "general gap+step combined semantics",
        "full fuzzy streaming fallback for independently mismatched tiles",
        "historical native tessellation/cluster bit parity",
        "active NVMD modifier authoring without a concrete scene requirement",
    ],
}

_BUILTIN_WEATHER_ENTRY = {
    "status": "RUNTIME_POSITIVE_SOURCE_PROFILE_APPLICATION_GATE04__BUILTIN_DAYLIGHT_PRESET_RUNTIME_SMOKE_PENDING",
    "emits": ["source-owned EDF6 weathers.dsgo", "source-owned empty local-weather RMPA", "MAE", "generated empty weather RAB"],
    "provenance": "no EDF game weather payload; uses the runtime-positive source-weather application path with a source-owned preset",
}

ENVIRONMENT_CAPABILITIES = {
    "source_profile": {
        "status": "RUNTIME_POSITIVE_SOURCE_PROFILE_APPLICATION_GATE04",
        "emits": ["source-derived EDF6 weathers.dsgo", "weather-local RMPA", "MAE", "source resource RAB"],
        "provenance": "existing EDF5->EDF6 weather bridge; Gate 04 directly qualified current Map Tools source-profile application; exact Fine semantic reconstruction compiles byte-identically to the frozen Fine DSGO",
    },
    "builtin_daylight_v1": dict(_BUILTIN_WEATHER_ENTRY),
    "builtin_sunset_v1": dict(_BUILTIN_WEATHER_ENTRY),
    "builtin_night_v1": dict(_BUILTIN_WEATHER_ENTRY),
    "builtin_overcast_v1": dict(_BUILTIN_WEATHER_ENTRY),
    "builtin_winter_v1": dict(_BUILTIN_WEATHER_ENTRY),
    "builtin_cave_v1": dict(_BUILTIN_WEATHER_ENTRY),
    "authored_weather_v1": dict(_BUILTIN_WEATHER_ENTRY),
}

class ProjectError(Exception):
    pass

def _finite_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))

def _vec3(value: Any, label: str, errors: list[str], *, positive: bool=False) -> None:
    if not isinstance(value, list) or len(value) != 3 or not all(_finite_number(x) for x in value):
        errors.append(f"{label}: expected 3 finite numbers")
        return
    if positive and not all(float(x) > 0.0 for x in value):
        errors.append(f"{label}: scale components must be > 0")

def _project_relative_path(value: Any, label: str, errors: list[str]) -> str | None:
    if not isinstance(value,str) or not value.strip():
        errors.append(f"{label}: required non-empty project-relative POSIX path")
        return None
    raw=value.strip()
    if "\\" in raw or re.match(r"^[A-Za-z]:",raw):
        errors.append(f"{label}: absolute/Windows/backslash paths are not allowed for project-owned files")
        return None
    q=PurePosixPath(raw)
    if q.is_absolute() or any(part in ("", ".", "..") for part in q.parts):
        errors.append(f"{label}: path must stay inside the project root")
        return None
    return q.as_posix()

def _casefold_unique(items: list[dict], field: str, label: str, errors: list[str]) -> None:
    seen: dict[str, str] = {}
    for item in items:
        v = item.get(field)
        if not isinstance(v, str) or not v.strip():
            errors.append(f"{label}: missing/non-string {field}")
            continue
        k = v.casefold()
        if k in seen:
            errors.append(f"{label}: case-insensitive duplicate {field}: {seen[k]!r} vs {v!r}")
        else:
            seen[k] = v

def _source_path(asset: dict) -> str | None:
    src = asset.get("source")
    if isinstance(src, dict) and src.get("mode") == "mesh_file":
        p = src.get("path")
        return p if isinstance(p, str) else None
    return None

def _weather_contract(project: dict, project_path: Path | None, check_files: bool, errors: list[str], warnings: list[str]) -> dict:
    meta=project.get("project") if isinstance(project.get("project"),dict) else {}
    env=project.get("environment")
    if env is None or (isinstance(env,dict) and env.get("weather") is None):
        old=str(meta.get("weather","fine")).strip().lower()
        if old!="fine":
            errors.append("project.weather: legacy weather field supports only 'fine'; use environment.weather for source-derived weather")
        return {"mode":"builtin_daylight_v1","profile":"fine"}
    if not isinstance(env,dict):
        errors.append("environment: expected object"); return {"mode":"invalid"}
    w=env.get("weather")
    if not isinstance(w,dict):
        errors.append("environment.weather: expected object"); return {"mode":"invalid"}
    mode=str(w.get("mode","")).strip().lower()
    if mode in ("frozen_fine","compatibility_fine","fine"):
        warnings.append("environment.weather.mode '"+mode+"' (frozen Fine) was removed; this map uses builtin_daylight_v1. Pick a weather preset in the map settings to silence this warning.")
        return {"mode":"builtin_daylight_v1","profile":"fine"}
    builtin_aliases = {
        "builtin_daylight": "builtin_daylight_v1",
        "builtin_daylight_v1": "builtin_daylight_v1",
        "shipping_daylight": "builtin_daylight_v1",
        "builtin_sunset": "builtin_sunset_v1",
        "builtin_sunset_v1": "builtin_sunset_v1",
        "builtin_night": "builtin_night_v1",
        "builtin_night_v1": "builtin_night_v1",
        "builtin_overcast": "builtin_overcast_v1",
        "builtin_overcast_v1": "builtin_overcast_v1",
        "builtin_winter": "builtin_winter_v1",
        "builtin_winter_v1": "builtin_winter_v1",
        "builtin_cave": "builtin_cave_v1",
        "builtin_cave_v1": "builtin_cave_v1",
        "authored_weather_v1": "authored_weather_v1",
    }
    if mode in builtin_aliases:
        ml=(project.get("build") or {}).get("runtime_move_limit")
        if not isinstance(ml,dict) or str(ml.get("mode","")).strip().lower()!="authored_scene_bounds_v1":
            errors.append("environment.weather: built-in/authored weather requires Build Runtime Move Limit so its local-cubemap region is derived from authored scene bounds")
        else:
            cxz=ml.get("center_xz"); hxz=ml.get("half_extents_xz")
            if not (isinstance(cxz,list) and len(cxz)==2 and isinstance(hxz,list) and len(hxz)==2):
                errors.append("environment.weather: built-in/authored weather runtime_move_limit bounds are incomplete")
            else:
                try:
                    if min(float(hxz[0]),float(hxz[1]),float(ml.get("vertical_half_extent",200.0)))<=0:
                        errors.append("environment.weather: built-in/authored weather runtime_move_limit extents must be positive")
                except (TypeError,ValueError):
                    errors.append("environment.weather: built-in/authored weather runtime_move_limit bounds must be numeric")
        canon_mode = builtin_aliases[mode]
        out = {"mode": canon_mode, "profile": "fine"}
        if canon_mode == "authored_weather_v1":
            if "params" in w and not isinstance(w["params"], dict):
                errors.append("environment.weather.params: expected object")
            elif isinstance(w.get("params"), dict):
                out["params"] = w["params"]
        warnings.append("environment.weather: built-in daylight is source-owned; its required local-cubemap region is derived from authored scene bounds and exact R82 runtime smoke is the current A-Z gate")
        return out
    if mode!="source_profile":
        errors.append(f"environment.weather.mode: unsupported {mode!r}"); return {"mode":"invalid"}
    profile=str(w.get("profile","")).strip()
    if not profile or not all(c.isalnum() or c=='_' for c in profile):
        errors.append("environment.weather.profile: expected letters/digits/_ only")
    out={"mode":"source_profile","profile":profile.lower() if profile else ""}
    for key in ("profile_json","local_rmpa_json","resource_rab"):
        v=w.get(key)
        rel=_project_relative_path(v,f"environment.weather.{key}",errors)
        if rel is not None:
            out[key]=rel
            if check_files and project_path and not (project_path.parent/rel).exists():
                errors.append(f"environment.weather.{key}: file not found relative to project: {rel}")
    warnings.append("environment.weather: source-derived weather application is runtime-qualified by Gate 04; visual appearance follows authored profile values")
    return out

def validate_project(project: dict, project_path: Path | None=None, check_files: bool=False) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(project, dict):
        return {"status":"FAIL","errors":["project root must be an object"],"warnings":[]}
    if project.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")

    meta = project.get("project")
    if not isinstance(meta, dict):
        errors.append("project: expected object")
        meta = {}
    for key in ("id", "display_name", "map_family"):
        if not isinstance(meta.get(key), str) or not meta.get(key, "").strip():
            errors.append(f"project.{key}: required non-empty string")
    if isinstance(meta.get("map_family"),str) and meta.get("map_family") and not MAP_FAMILY_RE.fullmatch(meta["map_family"]):
        errors.append("project.map_family: must match IG_[A-Z0-9][A-Z0-9_]* (uppercase ASCII letters/digits/_ only)")
    if meta.get("units", "metres") != "metres":
        errors.append("project.units: only 'metres' is supported in v0.1")
    if meta.get("axis", "Y_UP") != "Y_UP":
        errors.append("project.axis: only 'Y_UP' is supported in v0.1")

    _weather_contract(project,project_path,check_files,errors,warnings)

    materials = project.get("materials", {})
    if not isinstance(materials, dict):
        errors.append("materials: expected object keyed by material id")
        materials = {}
    mat_cf: dict[str,str] = {}
    for mid, mat in materials.items():
        if not isinstance(mid, str) or not mid:
            errors.append("materials: material ids must be non-empty strings")
            continue
        cf=mid.casefold()
        if cf in mat_cf: errors.append(f"materials: case-insensitive duplicate id {mat_cf[cf]!r} vs {mid!r}")
        mat_cf[cf]=mid
        if not isinstance(mat, dict):
            errors.append(f"materials.{mid}: expected object"); continue
        kind=mat.get("kind")
        pbr_3slot=("standard_pbr_static_v1","pbr_alpha_cutout_v1","pbr_emissive_v1","pbr_alpha_blend_v1","glass_v1","artist_pbr_rmo")
        known=pbr_3slot+("legacy_static_noao_v1","terrain_pbr_3uv_v1","edf6_static_opaque","legacy_surface")
        if kind not in known:
            errors.append(f"materials.{mid}.kind: unsupported {kind!r}")
        if kind in pbr_3slot+("terrain_pbr_3uv_v1",):
            pc=mat.get("packed_channels", {})
            if pc != {"R":"roughness","G":"metallic","B":"ao"}:
                errors.append(f"materials.{mid}: PBR packed texture requires canonical channels R=roughness/G=metallic/B=ao")
        if kind=="terrain_pbr_3uv_v1":
            for key in ("albedo","normal","packed","occlusion","dirt"):
                if not isinstance(mat.get(key),str) or not mat.get(key,"").lower().endswith('.dds'):
                    errors.append(f"materials.{mid}.{key}: Terrain PBR (3 UV) requires a DDS resource basename")
            if mat.get("uv_contract") != {"UV0":"base","UV1":"occlusion","UV2":"macro_dirt"}:
                errors.append(f"materials.{mid}: Terrain PBR (3 UV) requires canonical UV0/UV1/UV2 contract")
            warnings.append(f"materials.{mid}: Terrain PBR (3 UV) uses the runtime-qualified Build_Basic_NC 3-UV profile")
        req_slots=("albedo","normal","mask") if kind in ("legacy_static_noao_v1","edf6_static_opaque","legacy_surface") else (("albedo","normal","packed","occlusion","dirt") if kind=="terrain_pbr_3uv_v1" else ("albedo","normal","packed"))
        sf=mat.get("source_files")
        if sf is not None:
            if not isinstance(sf,dict):
                errors.append(f"materials.{mid}.source_files: expected object when supplied")
            else:
                for slot in req_slots:
                    rel=_project_relative_path(sf.get(slot),f"materials.{mid}.source_files.{slot}",errors)
                    if rel is not None and Path(rel).suffix.lower()!=".dds":errors.append(f"materials.{mid}.source_files.{slot}: expected .dds")
                    elif rel is not None and check_files and project_path and not (project_path.parent/rel).is_file():errors.append(f"materials.{mid}.source_files.{slot}: file not found relative to project: {rel}")

    assets = project.get("assets")
    if not isinstance(assets, list) or not assets:
        errors.append("assets: expected non-empty array")
        assets=[]
    _casefold_unique(assets, "id", "assets", errors)
    asset_ids={a.get("id") for a in assets if isinstance(a,dict) and isinstance(a.get("id"),str)}

    policy=((project.get("build") or {}).get("backend_policy") or {}) if isinstance(project.get("build", {}),dict) else {}
    allow_fmep=bool(policy.get("allow_experimental_fmep", False))
    # The old dedicated one-asset Field path remains the default. Multi-asset
    # authoring is a separate, explicit E2-only prototype until R82/EDF6 proof.
    allow_mixed_field=policy.get("allow_mixed_fmep_offline") is True or policy.get("allow_mixed_fmep_bundle") is True

    for i,a in enumerate(assets):
        p=f"assets[{i}]"
        if not isinstance(a,dict): errors.append(f"{p}: expected object"); continue
        kind=a.get("kind")
        if kind not in ("terrain","authored_static","native_prop"):
            errors.append(f"{p}.kind: unsupported {kind!r}"); continue
        backend=a.get("backend","auto")
        if backend not in ("auto","static_mdb_v1","fmep_v0","native_reuse_v1","native_reuse_v2"):
            errors.append(f"{p}.backend: unsupported {backend!r}")
        source=a.get("source")
        if kind in ("terrain","authored_static"):
            if not isinstance(source,dict) or source.get("mode") not in ("mesh_file","legacy_compiled"):
                errors.append(f"{p}.source: authored assets require mode mesh_file or legacy_compiled")
            elif source.get("mode") == "mesh_file":
                path=source.get("path")
                rel=_project_relative_path(path,f"{p}.source.path",errors)
                if rel is not None and Path(rel).suffix.lower() not in (".fbx",".obj",".gltf",".glb"):
                    errors.append(f"{p}.source.path: expected .fbx/.obj/.gltf/.glb")
                elif rel is not None and check_files and project_path and not (project_path.parent/rel).exists():
                    errors.append(f"{p}.source.path: file not found relative to project: {rel}")
            else:
                if not isinstance(source.get("stem"),str) or not source.get("stem"):
                    errors.append(f"{p}.source.stem: legacy_compiled requires stem")
            collision=a.get("collision", {"mode":"render_mesh"})
            if not isinstance(collision,dict) or collision.get("mode") not in ("render_mesh","source_mesh","none","legacy_compiled"):
                errors.append(f"{p}.collision.mode: unsupported")
            elif collision.get("mode") == "source_mesh":
                cp=collision.get("source")
                rel=_project_relative_path(cp,f"{p}.collision.source",errors)
                if rel is not None and Path(rel).suffix.lower() not in (".fbx",".obj",".gltf",".glb"):
                    errors.append(f"{p}.collision.source: expected mesh file")
                elif rel is not None and check_files and project_path and not (project_path.parent/rel).exists():
                    errors.append(f"{p}.collision.source: file not found relative to project: {rel}")
        else:
            if backend == "native_reuse_v2":
                if not isinstance(source,dict) or source.get("mode") != "native_profile_v2" or not isinstance(source.get("profile_id"),str) or not source.get("profile_id"):
                    errors.append(f"{p}.source: native_reuse_v2 requires native_profile_v2/profile_id")
                if isinstance(source,dict) and source.get("model") is not None and not isinstance(source.get("model"),str):
                    errors.append(f"{p}.source.model: expected string when supplied")
            else:
                if not isinstance(source,dict) or source.get("mode") != "native_catalog" or not isinstance(source.get("catalog_id"),str):
                    errors.append(f"{p}.source: native_prop requires native_catalog/catalog_id")
                elif source.get("catalog_id") not in NATIVE_CATALOG_IDS:
                    errors.append(f"{p}.source.catalog_id: unsupported native catalog id {source.get('catalog_id')!r}; known={sorted(NATIVE_CATALOG_IDS)}")
            if a.get("material_ref") is not None:
                errors.append(f"{p}.material_ref: native_prop material override is outside v0.1 contract")
            if a.get("material_bindings") is not None:
                errors.append(f"{p}.material_bindings: native_prop material override is outside v0.1 contract")
        mr=a.get("material_ref")
        mb=a.get("material_bindings")
        if mr is not None and mb is not None:
            errors.append(f"{p}: use either material_ref or material_bindings, not both")
        if mr is not None and mr not in materials:
            errors.append(f"{p}.material_ref: unknown material {mr!r}")
        if mb is not None:
            if not isinstance(mb,dict) or not mb:
                errors.append(f"{p}.material_bindings: expected non-empty object mapping source material name -> project material id")
            else:
                seen_src=set()
                for source_name,target in mb.items():
                    if not isinstance(source_name,str) or not source_name.strip():
                        errors.append(f"{p}.material_bindings: source material names must be non-empty strings"); continue
                    cf=source_name.casefold()
                    if cf in seen_src: errors.append(f"{p}.material_bindings: case-insensitive duplicate source material {source_name!r}")
                    seen_src.add(cf)
                    if not isinstance(target,str) or target not in materials:
                        errors.append(f"{p}.material_bindings[{source_name!r}]: unknown material {target!r}")
        if backend == "fmep_v0" and kind != "terrain":
            errors.append(f"{p}: fmep_v0 is terrain-only")
        if backend in ("native_reuse_v1","native_reuse_v2") and kind != "native_prop":
            errors.append(f"{p}: {backend} is native_prop-only")
        if backend == "static_mdb_v1" and kind == "native_prop":
            errors.append(f"{p}: native_prop cannot use static_mdb_v1")
        if backend == "fmep_v0" and not allow_fmep:
            errors.append(f"{p}: explicit fmep_v0 requires build.backend_policy.allow_experimental_fmep=true")
        if backend == "fmep_v0":
            if mr is not None or mb is not None:
                errors.append(f"{p}: fmep_v0 uses projected Resource RAB and may not use material_ref/material_bindings")
            fm=a.get("fmep")
            if not isinstance(fm,dict):
                errors.append(f"{p}.fmep: required object for fmep_v0")
            else:
                stem=str(fm.get("stem","")).strip().lower()
                if not FMEP_STEM_RE.fullmatch(stem):errors.append(f"{p}.fmep.stem: expected 1..63 lowercase letters/digits/_")
                rr=fm.get("resource_rab");pa=fm.get("projected_arrays")
                if bool(rr)==bool(pa):errors.append(f"{p}.fmep: require exactly one of resource_rab or projected_arrays")
                elif rr:
                    rel=_project_relative_path(rr,f"{p}.fmep.resource_rab",errors)
                    if rel is not None and check_files and project_path and not (project_path.parent/rel).is_file():errors.append(f"{p}.fmep.resource_rab: file not found relative to project: {rel}")
                else:
                    keys={"color","color_lod","normal","normal_lod"}
                    if not isinstance(pa,dict) or set(pa)!=keys:errors.append(f"{p}.fmep.projected_arrays: require exactly color/color_lod/normal/normal_lod")
                    else:
                        for key,value in pa.items():
                            rel=_project_relative_path(value,f"{p}.fmep.projected_arrays.{key}",errors)
                            if rel is not None and check_files and project_path and not (project_path.parent/rel).is_file():errors.append(f"{p}.fmep.projected_arrays.{key}: file not found relative to project: {rel}")
                prof=str(fm.get("material_profile","")).strip().lower()
                if not prof: errors.append(f"{p}.fmep.material_profile: required explicitly; cap1 is runtime-negative and not an implicit default")
                elif prof not in FMEP_MATERIAL_PROFILES:errors.append(f"{p}.fmep.material_profile: unsupported {prof!r}")
                paint_json=fm.get("paint_profile_json")
                if prof=="engine_resident_planar_paint_v1":
                    if not pa:errors.append(f"{p}.fmep: engine_resident_planar_paint_v1 requires projected_arrays so slice cardinality can be validated")
                    rel=_project_relative_path(paint_json,f"{p}.fmep.paint_profile_json",errors)
                    if rel is None:errors.append(f"{p}.fmep.paint_profile_json: required for engine_resident_planar_paint_v1")
                    elif check_files and project_path and not (project_path.parent/rel).is_file():errors.append(f"{p}.fmep.paint_profile_json: file not found relative to project: {rel}")
                elif paint_json is not None:
                    errors.append(f"{p}.fmep.paint_profile_json: only valid with engine_resident_planar_paint_v1")
            collision=a.get("collision") or {"mode":"render_mesh"}
            if collision.get("mode")=="none":errors.append(f"{p}.collision.mode: fmep_v0 dedicated V0 requires render_mesh or source_mesh collision")

    fmep_assets=[a for a in assets if isinstance(a,dict) and a.get("backend")=="fmep_v0"]
    if fmep_assets:
        fb=((project.get("build") or {}).get("fmep") or {}) if isinstance(project.get("build",{}),dict) else {}
        sg=fb.get("sgott_path") if isinstance(fb,dict) else None
        if not isinstance(sg,str) or not sg.strip():errors.append("build.fmep.sgott_path: required when fmep_v0 is present")
        elif check_files and project_path:
            sp=(project_path.parent/sg).resolve() if not Path(sg).is_absolute() else Path(sg).resolve()
            if sp.is_dir():sp=sp/'sgott.js'
            if not sp.is_file():errors.append(f"build.fmep.sgott_path: sgott.js not found: {sg}")
        if len(fmep_assets)!=1 or (len(assets)!=1 and not allow_mixed_field):
            errors.append("fmep_v0 dedicated V0 currently requires exactly one asset total (no static/native mixing)")
        if len(assets)>1 and allow_mixed_field:
            if any(not isinstance(a,dict) or a.get("backend") not in ("static_mdb_v1","fmep_v0","native_reuse_v2") for a in assets):
                errors.append("fmep_v0 mixed offline requires explicitly selected static_mdb_v1/native_reuse_v2 assets; native_reuse_v1 and auto backends are not qualified")
            for j,ordinary in enumerate(assets):
                if (isinstance(ordinary,dict) and ordinary.get("backend")=="static_mdb_v1"
                    and not (ordinary.get("material_ref") or ordinary.get("material_bindings") or ordinary.get("water_surface_r51"))):
                    errors.append(f"assets[{j}]: mixed Field static_mdb_v1 needs explicit material_ref/material_bindings so all MDB samplers can be included in RAB")
            warnings.append("MIXED_FMEP_STATIC_E2_ONLY__WINDOWS_AND_EDF6_RUNTIME_NOT_QUALIFIED")
        warnings.append("fmep_v0: geometry/partition/placement/collision are runtime-positive; Gate 05 FIX2 falsified the historical one-material cap1/cfg6 projected-material profile. Native-shaped cap2/cfg4 FIX3 remains direct-runtime pending")

    native_v1_assets=[a for a in assets if isinstance(a,dict) and a.get("kind")=="native_prop" and a.get("backend","auto")!="native_reuse_v2"]
    native_v2_assets=[a for a in assets if isinstance(a,dict) and a.get("backend")=="native_reuse_v2"]
    if native_v1_assets:
        nr=((project.get("build") or {}).get("native_reuse") or {}) if isinstance(project.get("build",{}),dict) else {}
        cache_dir=nr.get("cache_dir") if isinstance(nr,dict) else None
        if not isinstance(cache_dir,str) or not cache_dir.strip():
            errors.append("build.native_reuse.cache_dir: required when native_reuse_v1 assets are present; use a user-local derived cache")
        elif check_files and project_path:
            cp=(project_path.parent/cache_dir).resolve() if not Path(cache_dir).is_absolute() else Path(cache_dir).resolve()
            if not (cp/"NATIVE_PROP_CACHE.json").is_file():
                errors.append(f"build.native_reuse.cache_dir: NATIVE_PROP_CACHE.json not found: {cache_dir}")
        warnings.append("native_reuse_v1: native payload is resolved only from the configured user-local derived cache; Map Tools does not ship Sandlot game assets")
    if native_v2_assets:
        nr=((project.get("build") or {}).get("native_reuse_v2") or {}) if isinstance(project.get("build",{}),dict) else {}
        cache_dir=nr.get("cache_dir") if isinstance(nr,dict) else None
        if not isinstance(cache_dir,str) or not cache_dir.strip():
            errors.append("build.native_reuse_v2.cache_dir: required when native_reuse_v2 assets are present; use a user-local V2 cache")
        elif check_files and project_path:
            cp=(project_path.parent/cache_dir).resolve() if not Path(cache_dir).is_absolute() else Path(cache_dir).resolve()
            if not (cp/"NATIVE_PROP_CACHE_V2.json").is_file():
                errors.append(f"build.native_reuse_v2.cache_dir: NATIVE_PROP_CACHE_V2.json not found: {cache_dir}")
        warnings.append("native_reuse_v2: exact runtime-qualified native profiles are resolved from a user-local V2 cache; no native EDF6 payload is shipped")

    instances=project.get("instances")
    if not isinstance(instances,list) or not instances:
        errors.append("instances: expected non-empty array")
        instances=[]
    _casefold_unique(instances,"id","instances",errors)
    asset_by_id={a.get("id"):a for a in assets if isinstance(a,dict)}
    for i,inst in enumerate(instances):
        p=f"instances[{i}]"
        if not isinstance(inst,dict): errors.append(f"{p}: expected object"); continue
        ar=inst.get("asset_ref")
        if ar not in asset_ids:
            errors.append(f"{p}.asset_ref: unknown asset {ar!r}")
        _vec3(inst.get("position"),f"{p}.position",errors)
        _vec3(inst.get("rotation_deg",[0,0,0]),f"{p}.rotation_deg",errors)
        _vec3(inst.get("scale",[1,1,1]),f"{p}.scale",errors,positive=True)
        a=asset_by_id.get(ar)
        if a and a.get("kind")=="native_prop" and inst.get("scale",[1,1,1]) != [1,1,1]:
            errors.append(f"{p}.scale: native_prop arbitrary scale is not qualified in v0.1; use [1,1,1]")
        if a and a.get("backend")=="fmep_v0":
            sc=inst.get("scale",[1,1,1])
            if len(sc)==3 and max(abs(float(sc[j])-float(sc[0])) for j in (1,2))>1e-6:
                errors.append(f"{p}.scale: fmep_v0 V0 requires uniform positive scale")
    if fmep_assets:
        if len(assets)==1 and len(instances)!=1:
            errors.append("fmep_v0 dedicated V0 currently requires exactly one instance total")
        if len(assets)>1 and allow_mixed_field:
            fid=fmep_assets[0].get("id") if len(fmep_assets)==1 else None
            if sum(i.get("asset_ref")==fid for i in instances if isinstance(i,dict))!=1:
                errors.append("fmep_v0 mixed offline requires exactly one Field placement")

    scatter_cfg=((project.get('authoring') or {}).get('static_scatter') if isinstance(project.get('authoring'),dict) else None)
    if scatter_cfg is not None:
        if verify_project_static_scatter is None:
            errors.append('authoring.static_scatter: verifier unavailable')
        elif project_path is None:
            errors.append('authoring.static_scatter: project_path is required for deterministic source verification')
        else:
            try:
                sr=verify_project_static_scatter(project,project_path)
                warnings.append(f"static_scatter: deterministic expansion verified ({sr.get('instance_count',0)} ordinary authored-static instances)")
            except Exception as e:
                errors.append(f'authoring.static_scatter: {e}')

    return {"status":"PASS" if not errors else "FAIL", "errors":errors, "warnings":warnings}

def resolve_backend(asset: dict, project: dict) -> tuple[str,list[str]]:
    warnings=[]
    kind=asset["kind"]
    explicit=asset.get("backend","auto")
    policy=(project.get("build",{}).get("backend_policy",{}) or {})
    if explicit != "auto":
        backend=explicit
    elif kind == "native_prop":
        backend="native_reuse_v1"
    elif kind == "authored_static":
        backend="static_mdb_v1"
    elif kind == "terrain":
        mode=policy.get("terrain_auto","prefer_runtime_positive")
        has_material=asset.get("material_ref") is not None or bool(asset.get("material_bindings"))
        if mode == "prefer_native_terrain" and policy.get("allow_experimental_fmep",False) and not has_material:
            backend="fmep_v0"
        else:
            backend="static_mdb_v1"
            if mode == "prefer_native_terrain" and has_material:
                warnings.append("AUTO_FALLBACK_STATIC_MDB__FMEP_TEXTURE_MATERIAL_NOT_RUNTIME_QUALIFIED")
    else:
        raise ProjectError(f"unsupported asset kind {kind}")
    if backend == "fmep_v0" and (asset.get("material_ref") or asset.get("material_bindings")):
        warnings.append("FMEP_V0_TEXTURE_MATERIAL_UNQUALIFIED__CURRENT_R2H_RUNTIME_WAS_UNTEXTURED")
    return backend,warnings

def make_plan(project: dict, project_path: Path|None=None, check_files: bool=False) -> dict:
    vr=validate_project(project,project_path,check_files)
    if vr["status"] != "PASS":
        return {"status":"FAIL","validation":vr}
    materials=project.get("materials",{})
    assets=[]; warnings=list(vr["warnings"])
    for a in project["assets"]:
        backend,bw=resolve_backend(a,project); warnings.extend(f"asset {a['id']}: {w}" for w in bw)
        emitted=[]
        if backend=="static_mdb_v1":
            emitted=["MDB visual","RAB MODEL + canonical texture resources","MAD/HKT collision","MAPB/MAPO asset+placement"]
        elif backend=="fmep_v0":
            emitted=["FMB FieldRender leaves/tree","FMEP profile/resource graph","MAD/HKT collision","MAPB/MAPO class-3 placement","RAB FieldRender texture-array closure (UNQUALIFIED authored rendering)"]
        elif backend=="native_reuse_v1":
            emitted=["MAPB/MAPO/T50 placement","native profile closure (including p58/destruction metadata when profile requires it)"]
        elif backend=="native_reuse_v2":
            emitted=["ordinary authored MAPB/MAPO + V2 profile append","content-driven native MAD system/body import","native RAB dependency closure merge","T50/p58 profile append"]
        mat=materials.get(a.get("material_ref")) if a.get("material_ref") else None
        rec={
            "asset_id":a["id"],"kind":a["kind"],"resolved_backend":backend,
            "backend_status":CAPABILITIES[backend]["status"],
            "scale_application":"bake_geometry" if backend in ("static_mdb_v1","fmep_v0") else "native_placement_profile",
            "emits":emitted,
        }
        if backend=="fmep_v0":rec["fmep"]=deepcopy(a.get("fmep") or {})
        assets.append(rec)
    instance_counts={a["id"]:0 for a in project["assets"]}
    for i in project["instances"]: instance_counts[i["asset_ref"]]+=1
    weather=_weather_contract(project,project_path,check_files,[],[])
    environment={
        "weather":{
            **weather,
            "status":ENVIRONMENT_CAPABILITIES.get(weather.get("mode"),{}).get("status","INVALID"),
            "emits":ENVIRONMENT_CAPABILITIES.get(weather.get("mode"),{}).get("emits",[]),
        }
    }
    return {
        "status":"PASS","schema":SCHEMA,"project_id":project["project"]["id"],
        "assets":assets,"instance_counts":instance_counts,"total_instances":len(project["instances"]),
        "environment":environment,
        "warnings":sorted(set(warnings)),
        "capability_boundary":{
            "production_default":"static_mdb_v1 for textured authored terrain/static assets using Standard PBR (Static); native_reuse_v1 or runtime-qualified native_reuse_v2 for native props. Terrain PBR (3 UV) is runtime-qualified for the current Build_Basic_NC 3-UV path.",
            "experimental":"fmep_v0 can be selected explicitly for terrain geometry/partition/placement/collision. Historical cap1/cfg6 projected rendering is runtime-negative; native-shaped cap2/cfg4 planar rendering remains a controlled runtime discriminator, not a product-qualified renderer",
        }
    }

def migrate_blank_v1(old: dict) -> dict:
    if old.get("schema") != "EDF6_BLANK_MAP_PROJECT_V1":
        raise ProjectError("input is not EDF6_BLANK_MAP_PROJECT_V1")
    mats={}
    for mid,m in (old.get("materials") or {}).items():
        mats[mid]={"kind":"legacy_surface", **deepcopy(m)}
    assets=[]; instances=[]; stems={}
    for idx,o in enumerate(old.get("objects") or []):
        stem=o.get("stem")
        if not isinstance(stem,str) or not stem: raise ProjectError(f"legacy objects[{idx}] missing stem")
        aid=stems.get(stem.casefold())
        if aid is None:
            aid=f"asset_{stem}"; stems[stem.casefold()]=aid
            assets.append({
                "id":aid,"kind":"authored_static","backend":"static_mdb_v1",
                "source":{"mode":"legacy_compiled","stem":stem},
                "collision":{"mode":"legacy_compiled","stem":stem},
                **({"material_ref":o["material"]} if o.get("material") in mats else {})
            })
        instances.append({
            "id":str(o.get("id") or f"instance_{idx}"),"asset_ref":aid,
            "position":deepcopy(o.get("position",[0,0,0])),
            "rotation_deg":deepcopy(o.get("rotation",[0,0,0])),"scale":[1,1,1]
        })
    return {
        "schema":SCHEMA,
        "project":{"id":str(old.get("name") or "migrated_project").lower(),"display_name":str(old.get("name") or "Migrated project"),"map_family":old.get("map_family","IG_FLOATINGISLANDS01"),"weather":old.get("weather","fine"),"units":"metres","axis":"Y_UP"},
        "materials":mats,"assets":assets,"instances":instances,
        "build":{"backend_policy":{"terrain_auto":"prefer_runtime_positive","allow_experimental_fmep":False},"shim_policy":old.get("shim_policy_default","conservative")},
        "migration":{"from":"EDF6_BLANK_MAP_PROJECT_V1","note":"legacy compiled source/collision identities preserved; source mesh recovery is a later adapter concern"}
    }

def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))

def dump(x: Any) -> None:
    print(json.dumps(x,indent=2,ensure_ascii=False))

def cmd_selftest() -> int:
    p={"schema":SCHEMA,"project":{"id":"t","display_name":"T","map_family":"IG_TEST","units":"metres","axis":"Y_UP"},"materials":{},"assets":[{"id":"a","kind":"authored_static","source":{"mode":"mesh_file","path":"a.obj"},"collision":{"mode":"render_mesh"},"backend":"auto"}],"instances":[{"id":"i","asset_ref":"a","position":[0,0,0],"rotation_deg":[0,0,0],"scale":[1,1,1]}],"build":{"backend_policy":{"allow_experimental_fmep":False}}}
    assert validate_project(p)["status"]=="PASS"
    assert make_plan(p)["assets"][0]["resolved_backend"]=="static_mdb_v1"
    p2=deepcopy(p); p2["assets"][0].update(kind="terrain",backend="fmep_v0",fmep={"stem":"test_field","resource_rab":"field.rab","material_profile":"engine_resident_cap1_v1"}); p2["build"]["fmep"]={"sgott_path":"sgott.js"}; assert validate_project(p2)["status"]=="FAIL"
    p2["build"]["backend_policy"]["allow_experimental_fmep"]=True; assert validate_project(p2)["status"]=="PASS"
    assert make_plan(p2)["assets"][0]["resolved_backend"]=="fmep_v0"
    print("PASS editor_core selftest")
    return 0

def main(argv=None) -> int:
    ap=argparse.ArgumentParser(description="EDF6 Map Editor Core v0.1 semantic project validator/router")
    sub=ap.add_subparsers(dest="cmd",required=True)
    for name in ("validate","plan"):
        sp=sub.add_parser(name); sp.add_argument("project"); sp.add_argument("--check-files",action="store_true")
    sp=sub.add_parser("migrate-v1"); sp.add_argument("input"); sp.add_argument("output")
    sub.add_parser("capabilities"); sub.add_parser("selftest")
    ns=ap.parse_args(argv)
    try:
        if ns.cmd=="capabilities": dump({"schema":SCHEMA,"capabilities":CAPABILITIES,"environment_capabilities":ENVIRONMENT_CAPABILITIES,"fresh_navmesh_capabilities":FRESH_NAVMESH_CAPABILITIES}); return 0
        if ns.cmd=="selftest": return cmd_selftest()
        if ns.cmd=="migrate-v1":
            out=migrate_blank_v1(load(Path(ns.input))); vr=validate_project(out)
            if vr["status"]!="PASS": dump(vr); return 2
            Path(ns.output).write_text(json.dumps(out,indent=2,ensure_ascii=False)+"\n",encoding="utf-8"); dump({"status":"PASS","output":ns.output}); return 0
        pp=Path(ns.project); project=load(pp)
        result=validate_project(project,pp,ns.check_files) if ns.cmd=="validate" else make_plan(project,pp,ns.check_files)
        dump(result); return 0 if result["status"]=="PASS" else 2
    except (OSError,ValueError,ProjectError) as e:
        dump({"status":"FAIL","error":str(e)}); return 2

if __name__=="__main__": raise SystemExit(main())
