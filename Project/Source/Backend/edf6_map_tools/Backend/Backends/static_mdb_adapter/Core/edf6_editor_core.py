#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, math, re, sys
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Any

SCHEMA = "EDF6_MAP_EDITOR_PROJECT_V0_1"
MAP_FAMILY_RE = re.compile(r"^IG_[A-Z0-9][A-Z0-9_]*$")

CAPABILITIES = {
    "static_mdb_v1": {
        "status": "RUNTIME_POSITIVE",
        "asset_kinds": ["terrain", "authored_static"],
        "features": {
            "geometry": "RUNTIME_POSITIVE",
            "placement_trs": "RUNTIME_POSITIVE",
            "positive_scale": "RUNTIME_POSITIVE_BAKED_GEOMETRY",
            "collision": "RUNTIME_POSITIVE_MAD_HKT",
            "albedo": "RUNTIME_POSITIVE",
            "normal": "RUNTIME_POSITIVE",
            "mask": "RUNTIME_POSITIVE",
            "named_materials": "RUNTIME_POSITIVE",
            "standard_pbr_static_v1": "RUNTIME_POSITIVE",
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
            "authored_texture_material_rendering": "NOT_RUNTIME_QUALIFIED_R2H_UNTEXTURED",
            "multi_material_terrain_paint": "NOT_RUNTIME_QUALIFIED",
            "grass_scatter_authoring": "NOT_RUNTIME_QUALIFIED",
        },
    },
    "native_reuse_v1": {
        "status": "RUNTIME_POSITIVE",
        "asset_kinds": ["native_prop"],
        "features": {
            "placement": "RUNTIME_POSITIVE",
            "rotation": "RUNTIME_POSITIVE",
            "resource_reuse": "RUNTIME_POSITIVE",
            "native_collision": "RUNTIME_POSITIVE",
            "native_material": "RUNTIME_POSITIVE",
            "native_destruction_profile": "PROFILE_DEPENDENT",
            "arbitrary_instance_scale": "NOT_QUALIFIED",
        },
    },
    "native_reuse_v2": {
        "status": "RUNTIME_POSITIVE_REPRESENTATIVE_BATCH",
        "asset_kinds": ["native_prop"],
        "features": {
            "placement": "RUNTIME_POSITIVE",
            "rotation": "RUNTIME_POSITIVE",
            "resource_reuse": "RUNTIME_POSITIVE",
            "native_collision": "RUNTIME_POSITIVE",
            "native_material": "RUNTIME_POSITIVE",
            "native_dynamics": "RUNTIME_POSITIVE_PROFILE_DEPENDENT",
            "system_table_merge": "RUNTIME_POSITIVE_REPRESENTATIVE_BATCH",
            "arbitrary_instance_scale": "NOT_QUALIFIED",
        },
    },
}

_BUILTIN_WEATHER_ENTRY = {
    "status": "RUNTIME_POSITIVE_SOURCE_PROFILE_APPLICATION_GATE04__BUILTIN_DAYLIGHT_PRESET_RUNTIME_SMOKE_PENDING",
    "emits": ["source-owned EDF6 weathers.dsgo", "source-owned local-weather RMPA", "MAE", "generated source-owned weather RAB"],
    "provenance": "no EDF game weather payload; built-in source-owned weather preset resources; exact preset A2Z runtime pending",
}

ENVIRONMENT_CAPABILITIES = {
    "source_profile": {
        "status": "RUNTIME_POSITIVE_CURRENT_MAPTOOLS_APPLICATION",
        "emits": ["source-derived EDF6 weathers.dsgo", "weather-local RMPA", "MAE", "source resource RAB"],
        "provenance": "Gate 04 direct EDF6 application PASS; source-derived weather remains authored-value/fail-closed",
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
        if canon_mode == "authored_weather_v1" and isinstance(w.get("params"), dict):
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
                if source.get("model") is not None and not isinstance(source.get("model"),str):
                    errors.append(f"{p}.source.model: expected string when supplied")
            else:
                if not isinstance(source,dict) or source.get("mode") != "native_catalog" or not isinstance(source.get("catalog_id"),str):
                    errors.append(f"{p}.source: native_prop requires native_catalog/catalog_id")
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
        assets.append({
            "asset_id":a["id"],"kind":a["kind"],"resolved_backend":backend,
            "backend_status":CAPABILITIES[backend]["status"],
            "scale_application":"bake_geometry" if backend in ("static_mdb_v1","fmep_v0") else "native_placement_profile",
            "emits":emitted,
        })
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
            "experimental":"fmep_v0 geometry/partition/placement/collision is runtime-positive; projected material cap1/cfg6 is runtime-negative and native-shaped cap2/cfg4 remains a direct-runtime discriminator",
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
    p2=deepcopy(p); p2["assets"][0].update(kind="terrain",backend="fmep_v0"); assert validate_project(p2)["status"]=="FAIL"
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
        if ns.cmd=="capabilities": dump({"schema":SCHEMA,"capabilities":CAPABILITIES,"environment_capabilities":ENVIRONMENT_CAPABILITIES}); return 0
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
