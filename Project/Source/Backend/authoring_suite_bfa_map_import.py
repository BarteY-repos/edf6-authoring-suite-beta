#!/usr/bin/env python3
"""Convert a deliberately small frozen Map project subset to Map Source JSON.

This is a bounded, one-way import adapter, not general project migration. It
accepts static_mdb_v1 mesh assets with optional single-bound Standard PBR DDS,
canonical authored bounds, and the retained R82 source-profile weather contract.
Unsupported frozen fields fail closed so that source semantics cannot be silently
omitted. The frozen source is never edited.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import sys


FROZEN_SCHEMA = "EDF6_MAP_EDITOR_PROJECT_V0_1"
SOURCE_SCHEMA = "EDF6_AUTHORING_SUITE_MAP_SOURCE_POC_V1"
ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
ROOT_KEYS = {"schema", "project", "materials", "assets", "instances", "build", "authoring", "environment", "edf6_source"}
PROJECT_KEYS = {"id", "display_name", "map_family", "weather", "units", "axis"}
ASSET_KEYS = {"id", "edf_stem", "kind", "backend", "source", "collision", "bake_anchor", "uv", "material_ref", "material_bindings"}
INSTANCE_KEYS = {"id", "asset_ref", "position", "rotation_deg", "scale"}
BUILD_KEYS = {"backend_policy", "shim_policy", "runtime_move_limit", "fresh_navmesh"}


class ImportError(ValueError):
    pass


def inspect_project(doc, *, explicit_bounds=None, source_root=None,
                    terrain_navigation_group=None, allow_rebind_source=False):
    """Inventory frozen R82 authoring before attempting a lossy migration.

    This is an evidence report, *not* a conversion or an alternate writer.
    convert_project remains the single fail-closed authority for eligibility.
    """
    features = []

    def record(feature_id, source_path, status, detail):
        features.append({"id": feature_id, "source_path": source_path,
                         "status": status, "detail": detail})

    if not isinstance(doc, dict):
        record("MAP-01", "$", "BLOCKED", "Frozen source must be a JSON object")
    else:
        schema_ok = doc.get("schema") == FROZEN_SCHEMA
        record("MAP-01", "schema", "MIGRATABLE" if schema_ok else "BLOCKED",
               "Canonical frozen R82 project schema" if schema_ok else "Unknown source schema")
        for key in sorted(set(doc) - ROOT_KEYS):
            record("W-009", key, "BLOCKED", "Unknown top-level field; cannot silently omit")
        meta = doc.get("project")
        if isinstance(meta, dict):
            for key in sorted(set(meta) - PROJECT_KEYS):
                record("MAP-01", "project." + key, "BLOCKED", "Unmapped project field")
            record("MAP-01", "project", "MIGRATABLE", "Identity, units and map family require final validator")
            if meta.get("weather") != "fine":
                record("MAP-13", "project.weather", "BLOCKED", "Non-fine legacy weather selector")
        else:
            record("MAP-01", "project", "BLOCKED", "Project metadata missing or malformed")

        environment = doc.get("environment")
        try:
            weather_fields = _migrate_weather(environment, source_root=source_root)
            source_weather = weather_fields["weather_mode"] == "source_profile"
            record("MAP-13" if source_weather else "MAP-12", "environment.weather" if environment else "environment",
                   "MIGRATABLE", "Source-profile inputs retained by K31 migration and K30 bridge" if source_weather
                   else "Canonical source-owned daylight")
        except (ImportError, TypeError, KeyError) as exc:
            record("MAP-13", "environment.weather" if isinstance(environment, dict) else "environment", "BLOCKED", str(exc))

        mats = doc.get("materials", {})
        if isinstance(mats, dict):
            for name, value in sorted(mats.items(), key=lambda item: str(item[0])):
                kind = value.get("kind") if isinstance(value, dict) else None
                status = "MIGRATABLE" if kind in {"standard_pbr_static_v1", "pbr_alpha_cutout_v1", "pbr_emissive_v1", "pbr_alpha_blend_v1", "glass_v1", "terrain_pbr_3uv_v1"} else "BLOCKED"
                record("TER-22" if kind == "terrain_pbr_3uv_v1" else "TER-24",
                       f"materials[{name}]", status,
                       f"{kind!r}; qualified mapping still requires complete DDS and UV validation" if status == "MIGRATABLE"
                       else f"Unsupported material family {kind!r}; no silent shader fallback")
                if isinstance(value, dict):
                    allowed = {"kind", "albedo", "normal", "packed", "packed_channels", "source_files"}
                    if kind == "terrain_pbr_3uv_v1":
                        allowed |= {"occlusion", "dirt", "uv_contract", "qualification"}
                    for key in sorted(set(value) - allowed):
                        record("TER-24", f"materials[{name}].{key}", "BLOCKED", "Unmapped material field")
        else:
            record("TER-24", "materials", "BLOCKED", "Malformed materials registry")

        assets = doc.get("assets", [])
        material_index = ({str(k).casefold(): (str(k), v) for k, v in mats.items()}
                          if isinstance(mats, dict) else {})
        if isinstance(assets, list):
            for index, value in enumerate(assets):
                path = f"assets[{index}]"
                if not isinstance(value, dict):
                    record("MAP-03", path, "BLOCKED", "Malformed asset record")
                    continue
                source = value.get("source")
                exact_mesh = (value.get("kind") in {"terrain", "authored_static"}
                              and value.get("backend") == "static_mdb_v1"
                              and isinstance(source, dict) and source.get("mode") == "mesh_file")
                record("MAP-03", path, "MIGRATABLE" if exact_mesh else "BLOCKED",
                       "Authored mesh candidate; final conversion validates UV, collision, files and references"
                       if exact_mesh else "Native/catalog/other asset requires a separate migration adapter")
                if value.get("material_bindings"):
                    try:
                        _migrate_material_bindings(value["material_bindings"], material_index, source_root,
                                                   path + ".material_bindings")
                        if (value.get("kind") != "authored_static" or
                                str((value.get("source") or {}).get("path", "")).lower().endswith(".fbx") is False or
                                (value.get("uv") or {}).get("mode") != "preserve_obj" or value.get("material_ref") is not None):
                            raise ImportError("TER-24 multi-material import requires static FBX with preserve_obj UV and no material_ref")
                        record("TER-24", path + ".material_bindings", "MIGRATABLE",
                               "R82 FBX material-name bindings retained in K32 Godot asset definition")
                    except (ImportError, TypeError, KeyError) as exc:
                        record("TER-24", path + ".material_bindings", "BLOCKED", str(exc))
                for key in sorted(set(value) - ASSET_KEYS):
                    record("MAP-03", path + "." + key, "BLOCKED", "Unknown asset field")
        else:
            record("MAP-03", "assets", "BLOCKED", "Malformed asset list")

        instances = doc.get("instances", [])
        record("MAP-04", "instances", "MIGRATABLE" if isinstance(instances, list) else "BLOCKED",
               "Placement transforms subject to final source validation")
        if isinstance(instances, list):
            for index, value in enumerate(instances):
                if not isinstance(value, dict):
                    record("MAP-04", f"instances[{index}]", "BLOCKED", "Malformed placement")
                else:
                    for key in sorted(set(value) - INSTANCE_KEYS):
                        record("MAP-04", f"instances[{index}].{key}", "BLOCKED", "Unmapped placement field")

        authoring = doc.get("authoring")
        if authoring in (None, {}):
            record("VEG-07", "authoring", "MIGRATABLE", "No R82 generator definitions")
        elif isinstance(authoring, dict):
            if "static_scatter" in authoring:
                try:
                    scatter, expanded_ids = _migrate_static_scatter(doc, source_root)
                    record("VEG-07", "authoring.static_scatter", "MIGRATABLE",
                           f"{len(scatter['sets'])} R82 authored sets; {len(expanded_ids)} verified deterministic placements reconstructed by native Godot generator")
                except (ImportError, OSError, ValueError, TypeError, KeyError) as exc:
                    record("VEG-07", "authoring.static_scatter", "BLOCKED", str(exc))
            for key in sorted(set(authoring) - {"static_scatter"}):
                record("W-009", "authoring." + str(key), "BLOCKED",
                       "Retained R82 authoring definition requires a separate lossless editor migration")
        else:
            record("VEG-07", "authoring", "BLOCKED", "Malformed authoring definitions")

        build = doc.get("build", {})
        if isinstance(build, dict):
            for key in sorted(set(build) - BUILD_KEYS):
                record("W-009", "build." + key, "BLOCKED", "Unmapped build contract")
            if "fresh_navmesh" in build:
                record("TER-32", "build.fresh_navmesh", "MIGRATABLE",
                       "Existing Fresh NAV request retained if canonical; final validator decides")
            if "runtime_move_limit" not in build and explicit_bounds is None:
                record("MAP-02", "build.runtime_move_limit", "REQUIRES_INPUT",
                       "No canonical bounds; explicit --bounds-file required")
        else:
            record("W-009", "build", "BLOCKED", "Malformed build contract")

        if "edf6_source" in doc:
            record("MAP-07", "edf6_source", "MIGRATABLE" if allow_rebind_source else "REQUIRES_INPUT",
                   "Explicit external source rebind; original read-only source identity is not transported")

    conversion_error = None
    try:
        converted = convert_project(doc, explicit_bounds=explicit_bounds, source_root=source_root,
                                    terrain_navigation_group=terrain_navigation_group,
                                    allow_rebind_source=allow_rebind_source)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        converted = None
        conversion_error = str(exc)
    if converted is None and not conversion_error:
        conversion_error = "Unexpected empty conversion result"
    ready = converted is not None and not any(f["status"] in {"BLOCKED", "REQUIRES_INPUT"} for f in features)
    dispositions = _k51_dispositions(doc, features, ready=ready,
                                     conversion_error=conversion_error)
    return {
        "schema": "EDF6_R82_TO_GODOT_MIGRATION_PREFLIGHT_V1",
        "status": "READY_BOUNDED_MIGRATION" if ready else "BLOCKED_WITH_EVIDENCE",
        "conversion_eligible": ready,
        "conversion_error": conversion_error,
        "feature_count": len(features),
        "blocked_count": sum(f["status"] == "BLOCKED" for f in features),
        "requires_input_count": sum(f["status"] == "REQUIRES_INPUT" for f in features),
        "features": features,
        "migration_disposition_schema": "EDF6_R82_GODOT_FEATURE_DISPOSITIONS_K51_V1",
        "migration_dispositions": dispositions,
        "migration_disposition_counts": {
            kind: sum(row["disposition"] == kind for row in dispositions)
            for kind in ("MIGRATED", "EXTERNAL_DCC", "EXPERIMENTAL_RETAINED",
                         "REJECTED_WITH_REASON")
        },
        "authority": "EDF SDK MDB-1.0 / W-009; K17 source; no new Map Tools writer",
        "limitations": ["Inspection does not create or publish a Map Source",
                        "MIGRATABLE means candidate, not a successful native EDF6 render",
                        "Existing R82 source and assets remain authoritative"],
    }


_K51_OWNERS = {
    "MAP-01": ("Godot Map Project", "Map Source project + EDF6MapProject3D"),
    "MAP-02": ("Godot Map Project", "playable_bounds; explicit source confirmation"),
    "MAP-03": ("Godot Map Assets", "authored OBJ/FBX + EDF6MapAssetDefinition"),
    "MAP-04": ("Godot Map Scene", "EDF6MapObject3D and authored transforms"),
    "MAP-07": ("External game source / read-only", "explicit native-source rebind only"),
    "MAP-12": ("Godot Map Project", "builtin_daylight_v1"),
    "MAP-13": ("Godot Map Project", "K30/K31 source-profile Weather"),
    "TER-22": ("Godot Map Assets + retained R82", "Terrain 3UV source DDS; native W-005 pending"),
    "TER-24": ("Godot Map Assets + external DCC", "K32 Standard PBR FBX material slots"),
    "TER-32": ("Retained R82 Fresh NavMesh", "existing LOW/HIGH source request"),
    "VEG-07": ("Godot Map Static Scatter", "K35 authored deterministic scatter"),
    "W-009": ("Legacy R82 project", "explicit migration or rejection; no silent field discard"),
}
_K51_EXPERIMENTAL = (
    ".water_surface_r51", ".manual_lod_r60", ".destructible_prop_r60",
    "build.native_grass_r53", "build.destructible_props_r60",
    "build.collapse_objects_r60", "build.fmep",
)


def _k51_dispositions(doc, features, *, ready, conversion_error):
    """Explain owner/transport of legacy features without pretending a blocked
    R82 project was converted. A retained experimental feature stays *only*
    in the original read-only source until a separate explicit migration.
    """
    rows = []
    for feature in features:
        ident, path, legacy = (feature[k] for k in ("id", "source_path", "status"))
        owner, adapter = _K51_OWNERS.get(ident, _K51_OWNERS["W-009"])
        advanced = any(marker in path for marker in _K51_EXPERIMENTAL)
        if (path.startswith("assets[") and path.endswith("]")
                and isinstance(doc, dict) and isinstance(doc.get("assets"), list)):
            try:
                asset = doc["assets"][int(path.split("[", 1)[1].split("]", 1)[0])]
                advanced = advanced or (isinstance(asset, dict) and asset.get("backend") == "fmep_v0")
            except (ValueError, IndexError):
                pass
        if advanced and legacy == "BLOCKED":
            disposition = "EXPERIMENTAL_RETAINED"
            owner = "Legacy R82 source; advanced Godot adapter separately gated"
            adapter = "K44/K45 source definitions; no automatic frozen-project migration"
            reason = feature["detail"] + "; source retained only, not imported"
        elif legacy == "MIGRATABLE" and ready:
            disposition, reason = "MIGRATED", feature["detail"]
        else:
            disposition = "REJECTED_WITH_REASON"
            reason = feature["detail"]
            if legacy == "MIGRATABLE":
                reason += "; not imported while whole R82 project is blocked"
        rows.append({"feature_id": ident, "source_path": path,
                     "disposition": disposition, "owner": owner, "adapter": adapter,
                     "imported_to_godot": disposition == "MIGRATED", "reason": reason})

    # Bforartists still owns editable mesh/UV/texture-paint operations. The
    # *published source path* is carried into Godot; .blend/modifier state is
    # not migrated and must never be presented as migrated.
    if isinstance(doc, dict) and isinstance(doc.get("assets"), list):
        for index, asset in enumerate(doc["assets"]):
            source = asset.get("source") if isinstance(asset, dict) else None
            if isinstance(source, dict) and source.get("mode") == "mesh_file":
                rows.append({
                    "feature_id": "R82-DCC", "source_path": f"assets[{index}].source.path",
                    "disposition": "EXTERNAL_DCC", "owner": "Bforartists/Blender",
                    "adapter": "companion .blend + explicit Publish Geometry Back (K45/K50)",
                    "imported_to_godot": False,
                    "reason": "Editable mesh/UV/modifiers/Texture Paint remain external; only authored OBJ/FBX file input is transferred",
                })
    if not ready:
        rows.append({"feature_id": "R82-CONVERSION-GATE", "source_path": "$",
                     "disposition": "REJECTED_WITH_REASON", "owner": "R82 migration preflight",
                     "adapter": "authoring_suite_bfa_map_import.convert_project",
                     "imported_to_godot": False,
                     "reason": conversion_error or "One or more required R82 features are blocked"})
    return rows


def _object(value, label):
    if not isinstance(value, dict):
        raise ImportError(f"{label} must be an object")
    return value


def _only_keys(value, allowed, label):
    extra = sorted(set(value) - allowed)
    if extra:
        raise ImportError(f"{label} contains unsupported fields: {', '.join(extra)}")


def _finite_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ImportError(f"{label} must be a finite number")
    return float(value)


def _vector(value, n, label, *, positive=False):
    if not isinstance(value, list) or len(value) != n:
        raise ImportError(f"{label} must contain {n} numbers")
    result = [_finite_number(x, f"{label}[{i}]") for i, x in enumerate(value)]
    if positive and any(x <= 0 for x in result):
        raise ImportError(f"{label} components must be positive")
    return result


def _validate_bounds(value, label="playable bounds"):
    b = _object(value, label)
    _only_keys(b, {"center_xz", "half_extents_xz", "vertical_center", "vertical_half_extent"}, label)
    center = _vector(b.get("center_xz"), 2, f"{label}.center_xz")
    half = _vector(b.get("half_extents_xz"), 2, f"{label}.half_extents_xz", positive=True)
    vc = _finite_number(b.get("vertical_center"), f"{label}.vertical_center")
    vh = _finite_number(b.get("vertical_half_extent"), f"{label}.vertical_half_extent")
    if vh <= 0:
        raise ImportError(f"{label}.vertical_half_extent must be positive")
    return {"center_xz": center, "half_extents_xz": half, "vertical_center": vc, "vertical_half_extent": vh}


def _bounds_from_frozen(project):
    build = project.get("build", {})
    if not isinstance(build, dict):
        raise ImportError("build must be an object")
    limit = build.get("runtime_move_limit")
    if limit is None:
        return None
    limit = _object(limit, "build.runtime_move_limit")
    if limit.get("mode") != "authored_scene_bounds_v1":
        raise ImportError("build.runtime_move_limit is not authored_scene_bounds_v1; supply a clean source project or migrate that limit explicitly")
    margin = _finite_number(limit.get("margin", 0.0), "build.runtime_move_limit.margin")
    if margin < 0:
        raise ImportError("build.runtime_move_limit.margin must be non-negative")
    # R82 half_extents_xz already INCLUDES the authoring margin. Both frozen
    # runtime_authoring_extensions.apply_move_limit and the R2 bridge consume
    # the final extents; neither adds the margin a second time. Preserve those
    # exact extents and report the old authoring margin separately.
    _only_keys(limit, {"mode", "center_xz", "half_extents_xz", "vertical_center", "vertical_half_extent", "margin"}, "build.runtime_move_limit")
    return _validate_bounds({k: limit.get(k) for k in ("center_xz", "half_extents_xz", "vertical_center", "vertical_half_extent")}, "build.runtime_move_limit")


def _source_file_path(value, source_root, label):
    """Return a safe project-relative input, or an existing absolute resolved input.

    Input paths in old source JSON are project-relative POSIX. Once the user
    supplies a source directory, paths become absolute for the Godot bridge,
    which stages their contents into its own build tree.
    """
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ImportError(f"{label} must be a non-empty project-relative path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ImportError(f"{label} must be a project-relative POSIX path")
    if source_root is None:
        return path.as_posix()
    base = Path(source_root).resolve()
    resolved = (base / path).resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ImportError(f"{label} resolves outside the source project directory") from exc
    if not resolved.is_file():
        raise ImportError(f"{label} does not exist: {path.as_posix()}")
    return str(resolved)


def _migrate_weather(environment, *, source_root=None):
    """Retain exact weather inputs in K30 Map Source rather than replacing them."""
    if environment is None:
        return {"weather_mode": "builtin_daylight_v1"}
    env = _object(environment, "environment")
    _only_keys(env, {"weather"}, "environment")
    weather = _object(env.get("weather"), "environment.weather")
    mode = weather.get("mode")
    if mode == "builtin_daylight_v1":
        _only_keys(weather, {"mode"}, "environment.weather")
        return {"weather_mode": "builtin_daylight_v1"}
    if mode != "source_profile":
        raise ImportError(f"environment.weather.mode {mode!r} is unsupported; no implicit Fine/daylight fallback")
    fields = {
        "profile_json": "weather_profile_json",
        "local_rmpa_json": "weather_local_rmpa_json",
        "resource_rab": "weather_resource_rab",
    }
    required = {"mode", "profile", *fields}
    if set(weather) != required:
        raise ImportError("source-profile weather requires exactly mode, profile, profile_json, local_rmpa_json and resource_rab")
    profile = weather["profile"]
    if not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_]+", profile):
        raise ImportError("source-profile weather profile must contain only ASCII letters, digits and underscore")
    out = {"weather_mode": "source_profile", "weather_profile": profile}
    for source_key, target_key in fields.items():
        path = _source_file_path(weather[source_key], source_root, f"source-profile weather.{source_key}")
        expected = ".rab" if source_key == "resource_rab" else ".json"
        if Path(path).suffix.lower() != expected:
            raise ImportError(f"source-profile weather.{source_key} must be a {expected} input")
        out[target_key] = path
    return out


def _migrate_static_scatter(root, source_root):
    """Carry R82 authored scatter sets, not their expanded output instances.

    Verify the exact frozen generator's source, NAV geometry, SHA and every
    derived placement before removing any expanded row from the edit scene.
    The existing Godot Static Scatter node and R82 generator own regeneration.
    """
    authoring = root.get("authoring")
    if authoring in (None, {}):
        return None, set()
    _object(authoring, "authoring")
    _only_keys(authoring, {"static_scatter"}, "authoring")
    record = _object(authoring.get("static_scatter"), "authoring.static_scatter")
    _only_keys(record, {"schema", "source", "expanded_instance_count", "expanded_instances_sha256", "runtime_semantics"},
               "authoring.static_scatter")
    if record.get("schema") != "EDF6_MAP_TOOLS_STATIC_SCATTER_V1" or record.get("runtime_semantics") != "expanded_to_ordinary_authored_static_instances":
        raise ImportError("unsupported authoring extensions: R82 Static Scatter has unsupported source/runtime semantics")
    if source_root is None:
        raise ImportError("R82 Static Scatter migration requires the frozen project source directory with its NAV and authored scatter spec")
    build = _object(root.get("build", {}), "build")
    nav = _object(build.get("fresh_navmesh"), "build.fresh_navmesh for Static Scatter")
    if nav.get("mode") not in {"single_tile_active_clearance_v1", "automatic_multitile_active_clearance_v1"}:
        raise ImportError("R82 Static Scatter requires canonical frozen Fresh NAV mode")
    scatter_source = _source_file_path(record.get("source"), source_root, "authoring.static_scatter.source")
    nav_source = _source_file_path(nav.get("source"), source_root, "build.fresh_navmesh.source")
    if Path(scatter_source).suffix.lower() != ".json" or Path(nav_source).suffix.lower() != ".json":
        raise ImportError("R82 Static Scatter source and Fresh NAV source must be JSON")
    scatter_path = Path(__file__).resolve().parent / "edf6_map_tools/Backend/Core/static_scatter_core.py"
    loader = importlib.util.spec_from_file_location("_edf6_frozen_static_scatter", scatter_path)
    if loader is None or loader.loader is None:
        raise ImportError("Retained R82 Static Scatter generator source is unavailable")
    core = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(core)
    spec = json.loads(Path(scatter_source).read_text(encoding="utf-8-sig"))
    request = json.loads(Path(nav_source).read_text(encoding="utf-8-sig"))
    try:
        expansion = core.expand_spec(spec, request)
    except ValueError as exc:
        raise ImportError(f"R82 Static Scatter generator rejected its source: {exc}") from exc
    if (type(record.get("expanded_instance_count")) is not int or
            record["expanded_instance_count"] != expansion["instance_count"] or
            record.get("expanded_instances_sha256") != expansion["placements_sha256"]):
        raise ImportError("R82 Static Scatter expanded count/SHA does not match the original source and NAV")
    # The Godot node exporter always writes these concrete properties. Reject
    # unknown/implicit source defaults that cannot be represented identically.
    required = {"id", "asset_ref", "count", "instance_prefix", "min_distance_xz", "navigation_groups",
                "seed", "surface_offset_y", "uniform_scale", "yaw_deg"}
    for i, entry in enumerate(spec["sets"]):
        if not isinstance(entry, dict) or set(entry) - (required | {"bounds_xz"}) or not required <= set(entry):
            raise ImportError(f"R82 Static Scatter set {i} uses unsupported or implicit generator fields")
    static_assets = {a.get("id", "").casefold() for a in root.get("assets", [])
                     if isinstance(a, dict) and isinstance(a.get("id"), str) and
                     a.get("kind") == "authored_static" and a.get("backend") == "static_mdb_v1"}
    for entry in spec["sets"]:
        if entry["asset_ref"].casefold() not in static_assets:
            raise ImportError(f"R82 Static Scatter asset_ref {entry['asset_ref']!r} is not an ordinary authored Static asset")
    frozen_instances = root.get("instances", [])
    if not isinstance(frozen_instances, list):
        raise ImportError("R82 Static Scatter requires frozen expanded instances array")
    by_id = {str(row.get("id", "")).casefold(): row for row in frozen_instances if isinstance(row, dict)}
    if len(by_id) != len(frozen_instances):
        raise ImportError("R82 Static Scatter frozen instance IDs are duplicate or invalid")
    for expected in expansion["instances"]:
        actual = by_id.get(expected["id"].casefold())
        if actual is None or actual != expected:
            raise ImportError(f"R82 Static Scatter expanded instance drift: {expected['id']} (no authoring definition can safely replace it)")
    return spec, {row["id"].casefold() for row in expansion["instances"]}


def _migrate_material_bindings(bindings, material_by_id, source_root, label):
    """Bounded R82 named FBX slots, each bound to a retained Standard PBR material."""
    if not isinstance(bindings, dict) or len(bindings) < 2:
        raise ImportError(f"{label} requires at least two named material bindings")
    out = {}
    for slot, material_id in bindings.items():
        if not isinstance(slot, str) or not slot.strip() or slot != slot.strip() or "\x00" in slot:
            raise ImportError(f"{label} contains an empty or unsafe FBX material name")
        if slot.casefold() in {name.casefold() for name in out}:
            raise ImportError(f"{label} has duplicate case-folded FBX material names")
        if not isinstance(material_id, str) or material_id.casefold() not in material_by_id:
            raise ImportError(f"{label}[{slot!r}] references an unsupported material ID")
        canonical_id, mat = material_by_id[material_id.casefold()]
        if not isinstance(mat, dict) or mat.get("kind") != "standard_pbr_static_v1":
            raise ImportError(f"{label}[{slot!r}] requires a Standard PBR material, not Terrain 3UV or legacy shader")
        files = mat.get("source_files")
        if not isinstance(files, dict):
            raise ImportError(f"{label}[{slot!r}] material must have source_files")
        row = {"material_id": canonical_id, "material_mode": "standard_pbr_static_v1"}
        for channel in ("albedo", "normal", "packed"):
            path = _source_file_path(files.get(channel), source_root, f"{label}[{slot!r}].{channel}")
            if Path(path).suffix.lower() != ".dds":
                raise ImportError(f"{label}[{slot!r}].{channel} must be a DDS input")
            row[channel + "_path"] = path
        out[slot] = row
    return out


def convert_project(doc, *, explicit_bounds=None, source_root=None, terrain_navigation_group=None, allow_rebind_source=False):
    """Return a bridge-shaped Map Source document or raise ImportError."""
    root = _object(doc, "project JSON")
    _only_keys(root, ROOT_KEYS, "project JSON")
    if root.get("schema") != FROZEN_SCHEMA:
        raise ImportError(f"unsupported frozen project schema: {root.get('schema')!r}")
    meta = _object(root.get("project"), "project")
    _only_keys(meta, PROJECT_KEYS, "project")
    for key in ("id", "display_name", "map_family"):
        value = meta.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ImportError(f"project.{key} is required")
    if meta.get("units") != "metres" or meta.get("axis") != "Y_UP":
        raise ImportError("only metre-based Y_UP projects are supported")
    # The legacy selector remains a compatibility field; environment.weather
    # owns authored weather semantics and must never be replaced with daylight.
    if meta.get("weather") != "fine":
        raise ImportError("project.weather must be the canonical legacy 'fine'; authored weather belongs in environment.weather")

    weather_fields = _migrate_weather(root.get("environment"), source_root=source_root)
    binding = root.get("edf6_source")
    if binding is not None:
        binding = _object(binding, "edf6_source")
        if (binding.get("schema") != "EDF6_GAME_SOURCE_BINDING_V1"
                or not isinstance(binding.get("fingerprint_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", binding["fingerprint_sha256"])
                or binding.get("read_only_source") is not True
                or binding.get("path_serialized") is not False):
            raise ImportError("edf6_source has an unsupported source-binding identity")
        if not allow_rebind_source:
            raise ImportError("edf6_source identity is not representable in Map Source; use --allow-rebind-source and retain the migration report")
    static_scatter, scatter_generated_ids = _migrate_static_scatter(root, source_root)
    materials = root.get("materials", {})
    if not isinstance(materials, dict):
        raise ImportError("materials must be an object")
    material_by_id = {}
    for mat_id, raw in materials.items():
        if not isinstance(mat_id, str) or not ID_RE.fullmatch(mat_id):
            raise ImportError(f"invalid material ID: {mat_id!r}")
        if mat_id.casefold() in material_by_id:
            raise ImportError(f"duplicate material ID under case-folding: {mat_id!r}")
        mat = _object(raw, f"materials[{mat_id}]")
        # Preserve the known R82 five-DDS Terrain 3UV contract intact.
        # Anything else (including legacy shader profiles) fails closed.
        mat_kind = mat.get("kind")
        if mat_kind not in {"standard_pbr_static_v1", "pbr_alpha_cutout_v1", "pbr_emissive_v1", "pbr_alpha_blend_v1", "glass_v1", "terrain_pbr_3uv_v1"}:
            raise ImportError(f"materials[{mat_id}].kind is unsupported for faithful scene migration: {mat_kind!r}")
        terrain = mat_kind == "terrain_pbr_3uv_v1"
        material_slots = ("albedo", "normal", "packed", "occlusion", "dirt") if terrain else ("albedo", "normal", "packed")
        allowed = {"kind", "albedo", "normal", "packed", "packed_channels", "source_files"}
        if terrain:
            allowed |= {"occlusion", "dirt", "uv_contract", "qualification"}
            if mat.get("uv_contract") != {"UV0": "base", "UV1": "occlusion", "UV2": "macro_dirt"}:
                raise ImportError(f"materials[{mat_id}].uv_contract is not the frozen Terrain 3UV contract")
            if mat.get("qualification") != "runtime_qualified":
                raise ImportError(f"materials[{mat_id}].qualification must remain runtime_qualified")
        _only_keys(mat, allowed, f"materials[{mat_id}]")
        if mat.get("packed_channels") != {"R": "roughness", "G": "metallic", "B": "ao"}:
            raise ImportError(f"materials[{mat_id}] packed channel semantics are unsupported")
        src = _object(mat.get("source_files"), f"materials[{mat_id}].source_files")
        _only_keys(src, set(material_slots), f"materials[{mat_id}].source_files")
        for channel in material_slots:
            resource = mat.get(channel)
            if not isinstance(resource, str) or not resource.lower().endswith(".dds") or '/' in resource or '\\' in resource:
                raise ImportError(f"materials[{mat_id}].{channel} must be a DDS basename")
            path = src.get(channel)
            if not isinstance(path, str) or not path.strip() or Path(path).suffix.lower() != '.dds':
                raise ImportError(f"materials[{mat_id}].source_files.{channel} requires a DDS input")
            _source_file_path(path, source_root, f"materials[{mat_id}].source_files.{channel}")
        material_by_id[mat_id.casefold()] = (mat_id, mat)

    frozen_bounds = _bounds_from_frozen(root)
    if explicit_bounds is not None:
        supplied = _validate_bounds(explicit_bounds, "explicit bounds")
        if frozen_bounds is not None and supplied != frozen_bounds:
            raise ImportError("explicit bounds conflict with canonical frozen runtime_move_limit")
        bounds = supplied
    else:
        bounds = frozen_bounds
    if bounds is None:
        raise ImportError("no canonical authored bounds found; supply --bounds-file with center_xz, half_extents_xz, vertical_center, and vertical_half_extent")

    build = root.get("build", {})
    _object(build, "build")
    _only_keys(build, BUILD_KEYS, "build")
    if "backend_policy" in build and build["backend_policy"] != {
        "terrain_auto": "prefer_runtime_positive", "allow_experimental_fmep": False
    }:
        raise ImportError("build.backend_policy must match the frozen Map default; custom backend policy is not represented in Map Source")
    if "shim_policy" in build and build["shim_policy"] != "conservative":
        raise ImportError("build.shim_policy must be conservative; custom shim policy is not represented in Map Source")
    fresh_navmesh = None
    if build.get("fresh_navmesh") is not None:
        nav = _object(build["fresh_navmesh"], "build.fresh_navmesh")
        _only_keys(nav, {"mode", "source", "variants", "semantic_groups"}, "build.fresh_navmesh")
        nav_modes = {"single_tile_active_clearance_v1": "SINGLE_TILE", "automatic_multitile_active_clearance_v1": "MULTI_TILE"}
        mode = nav_modes.get(nav.get("mode"))
        if mode is None or nav.get("variants") != ["low", "high"] or nav.get("semantic_groups") != "explicit_from_blender_navigation_groups":
            raise ImportError("build.fresh_navmesh is not a canonical R82 single-/multi-tile source request")
        source = _source_file_path(nav.get("source"), source_root, "build.fresh_navmesh.source")
        if Path(source).suffix.lower() != ".json":
            raise ImportError("build.fresh_navmesh.source must reference an authored JSON request")
        fresh_navmesh = {"enabled": True, "mode": mode, "source_path": source}

    assets = root.get("assets")
    if not isinstance(assets, list) or not assets:
        raise ImportError("assets must be a non-empty array")
    out_assets = []
    asset_by_id = {}
    for i, raw in enumerate(assets):
        a = _object(raw, f"assets[{i}]")
        _only_keys(a, ASSET_KEYS, f"assets[{i}]")
        aid = a.get("id")
        if not isinstance(aid, str) or not ID_RE.fullmatch(aid):
            raise ImportError(f"assets[{i}].id is invalid")
        if aid.casefold() in asset_by_id:
            raise ImportError(f"duplicate asset id {aid!r}")
        if a.get("kind") not in {"terrain", "authored_static"}:
            raise ImportError(f"assets[{i}] kind is unsupported: {a.get('kind')!r}")
        if a.get("backend") != "static_mdb_v1":
            raise ImportError(f"assets[{i}] supports only static_mdb_v1 mesh assets")
        src = _object(a.get("source"), f"assets[{i}].source")
        _only_keys(src, {"mode", "path"}, f"assets[{i}].source")
        if src.get("mode") != "mesh_file":
            raise ImportError(f"assets[{i}] source must be mesh_file; native catalog assets are unsupported")
        source_path = src.get("path")
        if not isinstance(source_path, str) or not source_path.strip() or "\x00" in source_path:
            raise ImportError(f"assets[{i}].source.path must be a non-empty path")
        p = Path(source_path)
        if p.is_absolute() or ".." in p.parts or "\\" in source_path:
            raise ImportError(f"assets[{i}].source.path must be a project-relative POSIX path")
        bindings = a.get("material_bindings")
        material_ref = a.get("material_ref")
        if material_ref is not None and (not isinstance(material_ref, str) or material_ref.casefold() not in material_by_id):
            raise ImportError(f"assets[{i}].material_ref does not resolve to a supported material")
        collision = _object(a.get("collision", {"mode": "render_mesh"}), f"assets[{i}].collision")
        _only_keys(collision, {"mode", "source"}, f"assets[{i}].collision")
        cmode = collision.get("mode", "render_mesh")
        if cmode not in {"render_mesh", "source_mesh"}:
            raise ImportError(f"assets[{i}].collision.mode is unsupported")
        collision_path = collision.get("source")
        if cmode == "source_mesh":
            if not isinstance(collision_path, str) or not collision_path.strip():
                raise ImportError(f"assets[{i}].collision.source is required for source_mesh")
            cp = Path(collision_path)
            if cp.is_absolute() or ".." in cp.parts or "\\" in collision_path:
                raise ImportError(f"assets[{i}].collision.source must be project-relative POSIX")
        elif collision_path:
            raise ImportError(f"assets[{i}].collision.source requires source_mesh mode")
        uv = _object(a.get("uv", {"mode": "auto"}), f"assets[{i}].uv")
        _only_keys(uv, {"mode", "meters_per_tile"}, f"assets[{i}].uv")
        uv_mode = uv.get("mode", "auto")
        if uv_mode not in {"auto", "preserve_obj", "world_box"}:
            raise ImportError(f"assets[{i}].uv.mode is unsupported")
        meters = uv.get("meters_per_tile")
        if uv_mode == "world_box":
            meters = _finite_number(meters, f"assets[{i}].uv.meters_per_tile")
            if meters <= 0:
                raise ImportError(f"assets[{i}].uv.meters_per_tile must be positive")
        elif meters is not None:
            raise ImportError(f"assets[{i}].uv.meters_per_tile is valid only for world_box")
        anchor = a.get("bake_anchor", "origin")
        if anchor not in {"origin", "center_aabb", "top_center_aabb"}:
            raise ImportError(f"assets[{i}].bake_anchor is unsupported")
        if "edf_stem" in a and (not isinstance(a["edf_stem"], str) or not re.fullmatch(r"[a-z0-9_]{16}", a["edf_stem"])):
            raise ImportError(f"assets[{i}].edf_stem must be 16 lowercase letters/digits/underscores")
        multi_material = None
        if bindings:
            if material_ref is not None:
                raise ImportError(f"assets[{i}] cannot combine material_ref with material_bindings")
            if a["kind"] != "authored_static" or p.suffix.lower() != ".fbx" or uv_mode != "preserve_obj":
                raise ImportError(f"assets[{i}] multi-material requires authored static FBX with preserve_obj UV")
            multi_material = _migrate_material_bindings(bindings, material_by_id, source_root, f"assets[{i}].material_bindings")
        aid_kind = "authored_terrain_mesh" if a["kind"] == "terrain" else "authored_static_mesh"
        if material_ref is not None and material_by_id[material_ref.casefold()][1]["kind"] == "terrain_pbr_3uv_v1":
            # OBJ can carry only one vertex UV channel. Require FBX to avoid a
            # superficially successful import that silently discards UV1/UV2.
            if aid_kind != "authored_terrain_mesh" or p.suffix.lower() != ".fbx" or uv_mode != "preserve_obj":
                raise ImportError(f"assets[{i}] Terrain 3UV requires Terrain FBX source with uv.mode=preserve_obj")
        row = {"asset_id": aid, "asset_kind": aid_kind, "source_mesh_path": p.as_posix(),
               "uv_mode": uv_mode, "bake_anchor": anchor, "material_mode": "none",
               "collision_mode": cmode}
        if multi_material is not None:
            row["material_bindings"] = multi_material
        if material_ref is not None:
            canonical_id, mat = material_by_id[material_ref.casefold()]
            row["material_mode"] = mat["kind"]
            row["material_id"] = canonical_id
            channels = ("albedo", "normal", "packed", "occlusion", "dirt") if mat["kind"] == "terrain_pbr_3uv_v1" else ("albedo", "normal", "packed")
            for channel in channels:
                row[channel + "_path"] = _source_file_path(mat["source_files"][channel], source_root,
                                                              f"materials[{canonical_id}].source_files.{channel}")
        if meters is not None:
            row["meters_per_tile"] = meters
        if collision_path:
            row["collision_mesh_path"] = Path(collision_path).as_posix()
        if source_root is not None:
            base = Path(source_root).resolve()
            mesh_path = (base / p).resolve()
            try:
                mesh_path.relative_to(base)
            except ValueError as exc:
                raise ImportError(f"assets[{i}].source.path resolves outside the frozen project directory") from exc
            if not mesh_path.is_file():
                raise ImportError(f"assets[{i}].source.path does not exist: {p.as_posix()}")
            row["source_mesh_path"] = str(mesh_path)
            if collision_path:
                collision_mesh_path = (base / Path(collision_path)).resolve()
                try:
                    collision_mesh_path.relative_to(base)
                except ValueError as exc:
                    raise ImportError(f"assets[{i}].collision.source resolves outside the frozen project directory") from exc
                if not collision_mesh_path.is_file():
                    raise ImportError(f"assets[{i}].collision.source does not exist: {collision_path}")
                row["collision_mesh_path"] = str(collision_mesh_path)
        if "edf_stem" in a:
            row["edf_stem"] = a["edf_stem"]
        out_assets.append(row)
        asset_by_id[aid.casefold()] = a

    objects = root.get("instances")
    if not isinstance(objects, list) or not objects:
        raise ImportError("instances must be a non-empty array")
    out_objects = []
    seen_instances = set()
    for i, raw in enumerate(objects):
        inst = _object(raw, f"instances[{i}]")
        _only_keys(inst, INSTANCE_KEYS, f"instances[{i}]")
        iid, aid = inst.get("id"), inst.get("asset_ref")
        if not isinstance(iid, str) or not ID_RE.fullmatch(iid):
            raise ImportError(f"instances[{i}].id is invalid")
        if iid.casefold() in seen_instances:
            raise ImportError(f"duplicate instance id {iid!r}")
        seen_instances.add(iid.casefold())
        if iid.casefold() in scatter_generated_ids:
            # Reconstructed from the retained spec by the existing Godot/R82
            # generator; keeping it here would double the placement count.
            continue
        if not isinstance(aid, str) or aid.casefold() not in asset_by_id:
            raise ImportError(f"instances[{i}].asset_ref is unresolved")
        asset = asset_by_id[aid.casefold()]
        converted_object = {
            "instance_id": iid,
            "object_name": iid,
            "kind": "authored_terrain_mesh" if asset["kind"] == "terrain" else "authored_static_mesh",
            "asset_id": asset["id"],
            "position": _vector(inst.get("position"), 3, f"instances[{i}].position"),
            "rotation_deg": _vector(inst.get("rotation_deg"), 3, f"instances[{i}].rotation_deg"),
            "scale": _vector(inst.get("scale", [1, 1, 1]), 3, f"instances[{i}].scale", positive=True),
        }
        if asset["kind"] == "terrain":
            if not isinstance(terrain_navigation_group, str) or not terrain_navigation_group.strip():
                raise ImportError("Terrain assets need an explicit --terrain-navigation-group because frozen projects do not own this Map Source semantic")
            converted_object["navigation_group"] = terrain_navigation_group.strip()
        out_objects.append(converted_object)

    # Unsupported/unreferenced source materials must never disappear silently.
    consumed = {str(a.get("material_ref")).casefold() for a in assets if a.get("material_ref")}
    consumed.update(str(mid).casefold() for a in assets for mid in (a.get("material_bindings") or {}).values())
    unused = sorted(original for folded, (original, _mat) in material_by_id.items() if folded not in consumed)
    if unused:
        raise ImportError("unreferenced frozen material definitions cannot be represented in Map Source: " + ", ".join(unused))

    return {
        "schema": SOURCE_SCHEMA,
        "axis": "Y_UP",
        "units": "metres",
        "source_owner": "Bforartists frozen Map project import",
        "project": {
            "id": meta["id"], "display_name": meta["display_name"],
            "map_family": meta["map_family"], **weather_fields,
            "playable_bounds": bounds,
            **({"fresh_navmesh": fresh_navmesh} if fresh_navmesh is not None else {}),
        },
        "assets": out_assets,
        "objects": out_objects,
        **({"static_scatter": static_scatter} if static_scatter is not None else {}),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Convert a supported frozen Map project to Godot Map Source JSON")
    parser.add_argument("project", type=Path, help="frozen EDF6_MAP_EDITOR_PROJECT_V0_1 project.json")
    parser.add_argument("output", type=Path, nargs="?", help="destination Map Source JSON (required unless --inspect-only)")
    parser.add_argument("--inspect-only", action="store_true", help="write a complete non-mutating R82 feature eligibility report only")
    parser.add_argument("--inspect-stdout", action="store_true", help="with --inspect-only, emit the complete JSON preflight to stdout without writing files")
    parser.add_argument("--bounds-file", type=Path, help="explicit bounds JSON when the source has no canonical authored bounds")
    parser.add_argument("--terrain-navigation-group", help="explicit Map Source navigation group assigned to imported Terrain placements")
    parser.add_argument("--force", action="store_true", help="replace an existing destination")
    parser.add_argument("--allow-rebind-source", action="store_true", help="accept the retained CPK identity as an external read-only binding; target EDF6 must be rebound on build")
    parser.add_argument("--report", type=Path, help="provenance report JSON, defaults to output filename + .migration.json")
    args = parser.parse_args(argv)
    try:
        # Keep the original spelling until all authored output/receipt paths
        # have passed K50's common ancestor symlink and Windows-junction guard.
        # This importer is also loaded by spec_from_file_location callers.
        k50_path = Path(__file__).resolve().with_name("authoring_suite_map_source_inputs_k50.py")
        guard_spec = importlib.util.spec_from_file_location("_suite_bfa_source_inputs_k50", k50_path)
        if guard_spec is None or guard_spec.loader is None:
            raise ImportError("K50 Map Source path guard is missing")
        guard = importlib.util.module_from_spec(guard_spec)
        guard_spec.loader.exec_module(guard)
        input_output_paths = [args.project]
        if args.output is not None:
            input_output_paths.extend((args.output, args.report or Path(str(args.output) + ".migration.json")))
        elif args.report is not None:
            input_output_paths.append(args.report)
        if any(guard._has_symlink_component(path) for path in input_output_paths):
            raise ImportError("unsafe symlink/junction BFA project, Map Source or migration report path")
        source_path = args.project.resolve()
        if args.inspect_stdout and (not args.inspect_only or args.report is not None or args.force):
            raise ImportError("--inspect-stdout requires --inspect-only and forbids --report/--force")
        if args.inspect_only:
            if args.output is not None:
                raise ImportError("--inspect-only does not accept a Map Source output path")
            if args.report is None and not args.inspect_stdout:
                raise ImportError("--inspect-only requires an explicit --report path")
            report_path = args.report.resolve() if args.report is not None else None
            if report_path is not None:
                if report_path == source_path:
                    raise ImportError("inspection report must not overwrite the frozen source project")
                if report_path.exists():
                    if not args.force:
                        raise ImportError("inspection report already exists; pass --force to replace it")
                    try:
                        previous = json.loads(report_path.read_text(encoding="utf-8"))
                    except (ValueError, UnicodeError, OSError) as exc:
                        raise ImportError("--force may overwrite only a previous EDF6 R82 inspection report") from exc
                    if not isinstance(previous, dict) or previous.get("schema") != "EDF6_R82_TO_GODOT_MIGRATION_PREFLIGHT_V1":
                        raise ImportError("--force may overwrite only a previous EDF6 R82 inspection report")
            doc = json.loads(source_path.read_text(encoding="utf-8-sig"))
            explicit = json.loads(args.bounds_file.read_text(encoding="utf-8-sig")) if args.bounds_file else None
            report = inspect_project(doc, explicit_bounds=explicit, source_root=source_path.parent,
                                     terrain_navigation_group=args.terrain_navigation_group,
                                     allow_rebind_source=args.allow_rebind_source)
            report["source_sha256"] = hashlib.sha256(source_path.read_bytes()).hexdigest()
            if args.inspect_stdout:
                print(json.dumps(report, indent=2, ensure_ascii=False))
            else:
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                print(json.dumps({"status": report["status"], "report": str(report_path),
                                  "blocked": report["blocked_count"], "conversion_eligible": report["conversion_eligible"]}))
            return 0
        if args.output is None:
            raise ImportError("destination Map Source output path is required")
        output_path = args.output.resolve()
        if output_path == source_path:
            raise ImportError("output must not overwrite the frozen source project")
        if output_path.exists() and not args.force:
            raise ImportError("destination already exists; pass --force to replace it")
        doc = json.loads(source_path.read_text(encoding="utf-8-sig"))
        explicit = None
        if args.bounds_file:
            explicit = json.loads(args.bounds_file.read_text(encoding="utf-8-sig"))
        converted = convert_project(doc, explicit_bounds=explicit, source_root=source_path.parent,
                                    terrain_navigation_group=args.terrain_navigation_group,
                                    allow_rebind_source=args.allow_rebind_source)
        report_path = (args.report or Path(str(output_path) + ".migration.json")).resolve()
        if report_path in (source_path, output_path):
            raise ImportError("migration report must not overwrite the source or Map Source output")
        if (output_path.exists() or report_path.exists()) and not args.force:
            raise ImportError("output or migration report exists; pass --force to replace it")
        report = {
            "schema": "EDF6_AUTHORING_SUITE_BFA_MIGRATION_REPORT_V1",
            "status": "PASS_BOUNDED_MIGRATION",
            "source_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
            "frozen_schema": FROZEN_SCHEMA,
            "target_schema": SOURCE_SCHEMA,
            "asset_count": len(converted["assets"]),
            "placement_count": len(converted["objects"]),
            "standard_pbr_single_bound_assets": sum(a["material_mode"] == "standard_pbr_static_v1" for a in converted["assets"]),
            "standard_pbr_multi_bound_assets": sum(bool(a.get("material_bindings")) for a in converted["assets"]),
            "source_binding_fingerprint_sha256": (doc.get("edf6_source") or {}).get("fingerprint_sha256"),
            "original_authored_bounds_margin": ((doc.get("build") or {}).get("runtime_move_limit") or {}).get("margin"),
            "source_binding_policy": "requires_rebind_to_target_edf6_install" if doc.get("edf6_source") else "not_present_in_source",
            "source_weather_mode": converted["project"]["weather_mode"],
            "material_resource_identity": "source_dds_content_preserved; resource basenames are recompiled by the retained bridge, not byte-identical old output",
            "excluded_features": "unsupported features fail before migration; source .blend, project.json and external assets remain independently authoritative",
            "visual_runtime_status": "NOT_TESTED",
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        # Both outputs are sibling artifacts; never edit the BFA input project.
        output_path.write_text(json.dumps(converted, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps({"status": "PASS", "output": str(output_path), "report": str(report_path), "assets": len(converted["assets"]), "objects": len(converted["objects"])}))
        return 0
    except Exception as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
