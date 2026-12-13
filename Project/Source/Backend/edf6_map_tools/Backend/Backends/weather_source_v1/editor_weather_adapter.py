#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
BACKENDS = HERE.parent
FULL_RUNTIME = BACKENDS / "full_map_v3" / "CompilerRuntime"
if str(FULL_RUNTIME) not in sys.path:
    sys.path.insert(0, str(FULL_RUNTIME))

from marc_tool import MarcBlock, build_marc, parse_marc
from rab_tool import parse_ssa_bytes, build_ssa
from cmpl_tool import decompress

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import weather_profile_bridge as profile_bridge
import weather_dsgo
import weather_rmpa_bridge
import builtin_weather_resources

WEATHER_SCHEMA = "EDF6_MAP_WEATHER_SOURCE_V1"
SOURCE_PROFILE_SCHEMA = "EDF6_WEATHER_SOURCE_PROFILE_V1"
PROFILE_RE = re.compile(r"^[A-Za-z0-9_]+$")
BUILTIN_DAYLIGHT_VALUES = HERE / "builtin_daylight_v1.json"
BUILTIN_DAYLIGHT_RMPA = HERE / "builtin_daylight_rmpa_v1.json"


class WeatherBuildError(ValueError):
    pass


def _sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sha(path: Path) -> str:
    return _sha_bytes(path.read_bytes())


def _project_rel(project_path: Path, value: str, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise WeatherBuildError(f"{label}: required non-empty project-relative path")
    p = (project_path.parent / value).resolve()
    if not p.is_file():
        raise WeatherBuildError(f"{label}: file not found: {p}")
    return p


# The frozen Fine track (exact copy of a historical fine.mae/fine.rab pair) was removed on
# 2026-12-11 by owner decision: retail EDF6 lacks its resources, so it only produced refusals.
# Projects that still ask for it, or that have no environment.weather, build with the
# source-owned daylight preset instead.
RETIRED_FINE_MODES = frozenset({"frozen_fine", "compatibility_fine", "fine"})
LEGACY_DEFAULT_WEATHER_MODE = "builtin_daylight_v1"

BUILTIN_PRESET_ALIASES = {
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
}

BUILTIN_PRESET_OVERRIDES: dict[str, dict[str, Any]] = {
    "builtin_daylight_v1": {},
    "builtin_sunset_v1": {
        "FogBegin": 450.0, "FogEnd": 2200.0,
        "FogColorR": 0.68, "FogColorG": 0.44, "FogColorB": 0.36, "FogColorA": 1.0,
        "BrightnessFogBegin": 800.0, "BrightnessFogEnd": 2800.0,
        "BrightnessFogColorR": 0.72, "BrightnessFogColorG": 0.45, "BrightnessFogColorB": 0.34, "BrightnessFogColorA": 1.0,
        "SkyColorR": 0.56, "SkyColorG": 0.34, "SkyColorB": 0.30,
        "SkyTextureColorR": 1.0, "SkyTextureColorG": 0.72, "SkyTextureColorB": 0.56,
        "LightX": -0.85, "LightY": 0.28, "LightZ": 0.44,
        "LightColorR": 1.15, "LightColorG": 0.68, "LightColorB": 0.42,
        "SpecularColorR": 0.78, "SpecularColorG": 0.48, "SpecularColorB": 0.32,
        "SubLightColorR": 0.24, "SubLightColorG": 0.19, "SubLightColorB": 0.25,
        "SunTextureColorR": 1.0, "SunTextureColorG": 0.62, "SunTextureColorB": 0.36,
        "HaloTextureColorR": 1.0, "HaloTextureColorG": 0.52, "HaloTextureColorB": 0.30, "HaloTextureSize": 560.0,
        "v2_Brightness": 0.48, "v2_ToneIntensity": 0.85,
    },
    "builtin_night_v1": {
        "FarClipZ": 2600.0,
        "FogBegin": 250.0, "FogEnd": 1700.0,
        "FogColorR": 0.08, "FogColorG": 0.11, "FogColorB": 0.19, "FogColorA": 1.0,
        "BrightnessFogBegin": 500.0, "BrightnessFogEnd": 2200.0,
        "BrightnessFogColorR": 0.08, "BrightnessFogColorG": 0.11, "BrightnessFogColorB": 0.19, "BrightnessFogColorA": 1.0,
        "SkyColorR": 0.07, "SkyColorG": 0.10, "SkyColorB": 0.18,
        "SkyTextureColorR": 0.25, "SkyTextureColorG": 0.32, "SkyTextureColorB": 0.50,
        "LightX": 0.45, "LightY": 0.82, "LightZ": -0.35,
        "LightColorR": 0.34, "LightColorG": 0.42, "LightColorB": 0.62,
        "SpecularColorR": 0.26, "SpecularColorG": 0.32, "SpecularColorB": 0.48,
        "SubLightColorR": 0.10, "SubLightColorG": 0.12, "SubLightColorB": 0.18,
        "SunTextureColorR": 0.72, "SunTextureColorG": 0.80, "SunTextureColorB": 0.96, "SunTextureSize": 14.0,
        "HaloTextureColorR": 0.45, "HaloTextureColorG": 0.55, "HaloTextureColorB": 0.78, "HaloTextureColorA": 0.45,
        "v2_Brightness": 0.38, "v2_BrightnessLerp": 0.45, "v2_ToneIntensity": 0.72,
    },
    "builtin_overcast_v1": {
        "FarClipZ": 2500.0,
        "FogBegin": 320.0, "FogEnd": 1900.0,
        "FogColorR": 0.56, "FogColorG": 0.58, "FogColorB": 0.62, "FogColorA": 1.0,
        "BrightnessFogBegin": 600.0, "BrightnessFogEnd": 2400.0,
        "BrightnessFogColorR": 0.56, "BrightnessFogColorG": 0.58, "BrightnessFogColorB": 0.62, "BrightnessFogColorA": 1.0,
        "SkyColorR": 0.48, "SkyColorG": 0.50, "SkyColorB": 0.54,
        "SkyTextureColorR": 0.84, "SkyTextureColorG": 0.86, "SkyTextureColorB": 0.90,
        "LightX": -0.40, "LightY": 0.90, "LightZ": 0.25,
        "LightColorR": 0.74, "LightColorG": 0.76, "LightColorB": 0.79,
        "SpecularColorR": 0.32, "SpecularColorG": 0.33, "SpecularColorB": 0.35,
        "SubLightColorR": 0.34, "SubLightColorG": 0.35, "SubLightColorB": 0.38,
        "HaloTextureColorA": 0.35, "SunMaskAlpha": 0.2,
        "v2_Brightness": 0.46, "v2_ToneIntensity": 0.75,
    },
    "builtin_winter_v1": {
        "FarClipZ": 2400.0,
        "FogBegin": 160.0, "FogEnd": 1450.0,
        "FogColorR": 0.72, "FogColorG": 0.79, "FogColorB": 0.88, "FogColorA": 1.0,
        "BrightnessFogBegin": 400.0, "BrightnessFogEnd": 2100.0,
        "BrightnessFogColorR": 0.64, "BrightnessFogColorG": 0.71, "BrightnessFogColorB": 0.81,
        "SkyColorR": 0.58, "SkyColorG": 0.67, "SkyColorB": 0.78,
        "SkyTextureColorR": 0.88, "SkyTextureColorG": 0.94, "SkyTextureColorB": 1.0,
        "LightX": -0.5, "LightY": 0.70, "LightZ": 0.5,
        "LightColorR": 0.80, "LightColorG": 0.88, "LightColorB": 1.0,
        "SpecularColorR": 0.55, "SpecularColorG": 0.63, "SpecularColorB": 0.75,
        "SubLightColorR": 0.42, "SubLightColorG": 0.48, "SubLightColorB": 0.56,
        "HaloTextureColorA": 0.3, "SunMaskAlpha": 0.25,
        "v2_Brightness": 0.48, "v2_ToneIntensity": 0.78,
    },
    "builtin_cave_v1": {
        "SceneType": 1.0,
        "FarClipZ": 1800.0,
        "FogBegin": 120.0, "FogEnd": 950.0,
        "FogColorR": 0.14, "FogColorG": 0.13, "FogColorB": 0.12, "FogColorA": 1.0,
        "BrightnessFogBegin": 200.0, "BrightnessFogEnd": 1200.0,
        "BrightnessFogColorR": 0.14, "BrightnessFogColorG": 0.13, "BrightnessFogColorB": 0.12, "BrightnessFogColorA": 1.0,
        "SkyColorR": 0.10, "SkyColorG": 0.10, "SkyColorB": 0.10,
        "SkyTextureColorR": 0.18, "SkyTextureColorG": 0.17, "SkyTextureColorB": 0.16,
        "LightX": 0.0, "LightY": 1.0, "LightZ": 0.0,
        "LightColorR": 0.46, "LightColorG": 0.44, "LightColorB": 0.40,
        "SpecularColorR": 0.20, "SpecularColorG": 0.19, "SpecularColorB": 0.18,
        "SubLightColorR": 0.18, "SubLightColorG": 0.17, "SubLightColorB": 0.16,
        "SunTextureColorA": 0.0, "HaloTextureColorA": 0.0, "Wind": 0.0,
        "v2_Brightness": 0.42, "v2_ToneIntensity": 0.70,
    },
}

AUTHORED_WEATHER_PARAM_KEYS = {
    "base_preset", "scene_type", "sun_dir", "sun_color", "sky_color", "sky_tex_color",
    "fog_color", "fog_begin", "fog_end", "fog_curve", "brightness", "brightness_lerp",
    "tone_intensity", "far_clip_z", "wind", "halo_color", "halo_size", "sun_size",
    "sub_light_dir", "sub_light_color",
}


def validate_authored_weather_params(raw_params: Any) -> dict[str, Any]:
    """Normalize and validate parametric authored_weather_v1 inputs cleanly."""
    if raw_params is None:
        return {}
    if not isinstance(raw_params, dict):
        raise WeatherBuildError("environment.weather.params must be an object")
    extra = sorted(set(raw_params) - AUTHORED_WEATHER_PARAM_KEYS)
    if extra:
        raise WeatherBuildError(f"environment.weather.params contains unsupported keys: {', '.join(extra)}")
    out: dict[str, Any] = {}
    if "base_preset" in raw_params:
        bp = BUILTIN_PRESET_ALIASES.get(str(raw_params["base_preset"]).strip().lower())
        if not bp:
            raise WeatherBuildError("authored_weather_v1.params.base_preset is unsupported")
        out["base_preset"] = bp
    for scalar_key in (
        "scene_type", "fog_begin", "fog_end", "fog_curve",
        "brightness", "brightness_lerp", "tone_intensity",
        "far_clip_z", "wind", "halo_size", "sun_size",
    ):
        if scalar_key in raw_params:
            val = raw_params[scalar_key]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise WeatherBuildError(f"authored_weather_v1.params.{scalar_key} must be numeric")
            fval = float(val)
            out[scalar_key] = fval
    for vec_key, nmin, nmax in (
        ("sun_dir", 3, 3), ("sub_light_dir", 3, 3),
        ("sun_color", 3, 3), ("sky_color", 3, 3), ("sky_tex_color", 3, 3),
        ("sub_light_color", 3, 3), ("fog_color", 3, 4), ("halo_color", 3, 4),
    ):
        if vec_key in raw_params:
            arr = raw_params[vec_key]
            if not isinstance(arr, list) or not (nmin <= len(arr) <= nmax) or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in arr):
                raise WeatherBuildError(f"authored_weather_v1.params.{vec_key} must have {nmin}..{nmax} numbers")
            out[vec_key] = [float(x) for x in arr]
    return out


def normalize_weather_spec(project: dict) -> dict:
    """Normalize old project.weather and the additive v0.5 environment.weather contract.

    Projects without environment.weather, and the retired frozen Fine modes, use the
    built-in daylight preset. Source-derived weather is explicit and fail-closed; there is
    no hidden donor lookup.
    """
    env = project.get("environment")
    if env is None:
        old = str((project.get("project") or {}).get("weather", "fine")).strip().lower()
        if old != "fine":
            raise WeatherBuildError(
                "legacy project.weather supports only 'fine'; use environment.weather for source-derived weather"
            )
        return {"schema": WEATHER_SCHEMA, "mode": LEGACY_DEFAULT_WEATHER_MODE, "profile": "fine"}
    if not isinstance(env, dict):
        raise WeatherBuildError("environment: expected object")
    spec = env.get("weather")
    if spec is None:
        old = str((project.get("project") or {}).get("weather", "fine")).strip().lower()
        if old != "fine":
            raise WeatherBuildError("project.weather must remain 'fine' when environment.weather is omitted")
        return {"schema": WEATHER_SCHEMA, "mode": LEGACY_DEFAULT_WEATHER_MODE, "profile": "fine"}
    if not isinstance(spec, dict):
        raise WeatherBuildError("environment.weather: expected object")
    mode = str(spec.get("mode", "")).strip().lower()
    if mode in RETIRED_FINE_MODES:
        return {"schema": WEATHER_SCHEMA, "mode": LEGACY_DEFAULT_WEATHER_MODE, "profile": "fine"}
    if mode in BUILTIN_PRESET_ALIASES:
        return {"schema": WEATHER_SCHEMA, "mode": BUILTIN_PRESET_ALIASES[mode], "profile": "fine"}
    if mode == "authored_weather_v1":
        params = validate_authored_weather_params(spec.get("params"))
        return {"schema": WEATHER_SCHEMA, "mode": "authored_weather_v1", "profile": "fine", "params": params}
    if mode != "source_profile":
        raise WeatherBuildError(f"environment.weather.mode: unsupported {mode!r}")
    profile = str(spec.get("profile", "")).strip()
    if not profile or not PROFILE_RE.fullmatch(profile):
        raise WeatherBuildError("environment.weather.profile: expected letters/digits/_ only")
    out = {
        "schema": WEATHER_SCHEMA,
        "mode": "source_profile",
        "profile": profile.lower(),
    }
    for key in ("profile_json", "local_rmpa_json", "resource_rab"):
        value = spec.get(key)
        if not isinstance(value, str) or not value.strip():
            raise WeatherBuildError(f"environment.weather.{key}: required for source_profile")
        out[key] = value
    return out


def validate_weather_spec(project: dict, project_path: Path | None = None, check_files: bool = False) -> tuple[dict, list[str]]:
    spec = normalize_weather_spec(project)
    warnings: list[str] = []
    if spec["mode"] == "source_profile":
        warnings.append(
            "source-derived weather uses the reconstructed EDF5->EDF6 weather bridge; "
            "the current Map Tools application path is runtime-qualified by Gate 04. "
            "Visual appearance follows the authored source-profile values; the historical synthetic blue Gate 04 profile is a stress profile, not a Fine-parity oracle."
        )
        if check_files:
            if project_path is None:
                raise WeatherBuildError("project_path is required when check_files=true")
            for key in ("profile_json", "local_rmpa_json", "resource_rab"):
                _project_rel(project_path, spec[key], f"environment.weather.{key}")
    return spec, warnings


def _source_values(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise WeatherBuildError("weather profile JSON root must be an object")
    if isinstance(obj.get("variables"), list):
        return profile_bridge.source_variables_to_dict(obj)
    if obj.get("schema") == SOURCE_PROFILE_SCHEMA and isinstance(obj.get("values"), dict):
        return dict(obj["values"])
    if isinstance(obj.get("values"), dict):
        # Deliberately accept the compact semantic form even if an older helper omitted schema.
        return dict(obj["values"])
    raise WeatherBuildError(
        "weather profile JSON must be SGOTT classic-SGO JSON or EDF6_WEATHER_SOURCE_PROFILE_V1 with a values object"
    )


def _resource_refs(values: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    for key in ("EnvmapTexture", "SkyTexture", "SunTexture", "SunMaskTexture", "HaloTexture"):
        value = values.get(key)
        if isinstance(value, str) and value.strip():
            refs.append(value.strip())
    env = values.get("EnvmapTexture")
    if isinstance(env, str) and env.lower().endswith(".dds"):
        refs.append(env[:-4] + ".lod.dds")
    # Preserve first-seen order while case-insensitively deduplicating.
    out: list[str] = []
    seen: set[str] = set()
    for x in refs:
        k = x.casefold()
        if k not in seen:
            seen.add(k); out.append(x)
    return out


def _validate_resource_rab(path: Path, values: dict[str, Any]) -> dict:
    data = path.read_bytes()
    try:
        parsed = parse_ssa_bytes(data)
    except Exception as exc:
        raise WeatherBuildError(f"weather resource RAB is not a valid SSA/RAB container: {exc}") from exc
    names = [e["name"] for e in parsed["entries"]]
    folded = {x.casefold() for x in names}
    refs = _resource_refs(values)
    missing = [x for x in refs if x.casefold() not in folded]
    if missing:
        raise WeatherBuildError(f"weather resource RAB is missing referenced resources: {missing}")
    return {
        "bytes": len(data),
        "sha256": _sha_bytes(data),
        "entry_count": len(parsed["entries"]),
        "resource_names": names,
        "required_references": refs,
        "missing_references": missing,
        "status": "PASS",
    }


def _validate_weather_dds(blob: bytes, name: str) -> None:
    if blob.startswith(b"CMPL"):
        if len(blob) < 8:
            raise WeatherBuildError(f"truncated weather CMPL: {name}")
        size = struct.unpack_from(">I", blob, 4)[0]
        if not 128 <= size <= 512 * 1024 * 1024:
            raise WeatherBuildError(f"invalid weather CMPL size: {name}")
        blob = decompress(blob)
        if len(blob) != size:
            raise WeatherBuildError(f"truncated weather CMPL payload: {name}")
    if len(blob) < 128 or blob[:4] != b"DDS " or struct.unpack_from("<I", blob, 4)[0] != 124 or struct.unpack_from("<I", blob, 76)[0] != 32:
        raise WeatherBuildError(f"invalid weather DDS header: {name}")
    height, width, _, depth, mips = struct.unpack_from("<5I", blob, 12)
    mips = mips or 1
    if not (0 < width <= 32768 and 0 < height <= 32768 and mips <= max(width, height).bit_length() and depth <= 1):
        raise WeatherBuildError(f"invalid weather DDS dimensions/mips: {name}")
    flags = struct.unpack_from("<I", blob, 80)[0]
    fourcc = blob[84:88]
    caps2 = struct.unpack_from("<I", blob, 112)[0]
    faces = 6 if caps2 & 0x200 else 1
    if faces == 6 and caps2 & 0xfc00 != 0xfc00:
        raise WeatherBuildError(f"incomplete weather DDS cubemap: {name}")
    off, block, bits = 128, 0, 0
    if flags & 4 and fourcc == b"DX10":
        if len(blob) < 148:
            raise WeatherBuildError(f"truncated weather DDS DX10 header: {name}")
        dxgi, dimension, misc, array, _ = struct.unpack_from("<5I", blob, 128)
        if dimension != 3 or not 1 <= array <= 2048:
            raise WeatherBuildError(f"unsupported weather DDS dimension/array: {name}")
        faces = array * (6 if misc & 4 else 1)
        off = 148
        if dxgi in (70,71,72,79,80,81): block = 8
        elif dxgi in (*range(73,79),82,83,84,*range(94,100)): block = 16
        else:
            bits = {2:128,10:64,11:64,16:64,24:32,26:32,28:32,29:32,34:32,35:32,41:32,49:16,54:16,56:16,61:8,65:8,87:32,88:32,91:32,93:32}.get(dxgi,0)
    elif flags & 4:
        block = {b"DXT1":8,b"DXT2":16,b"DXT3":16,b"DXT4":16,b"DXT5":16,b"ATI1":8,b"ATI2":16,b"BC4U":8,b"BC4S":8,b"BC5U":16,b"BC5S":16}.get(fourcc,0)
    else:
        bits = struct.unpack_from("<I", blob, 88)[0]
        if bits not in (8,16,24,32): bits = 0
    if not block and not bits:
        raise WeatherBuildError(f"unsupported weather DDS format: {name}")
    # A native texture can carry alignment padding, but every declared
    # mip/face must have at least its full payload.
    required = 0
    w, h = width, height
    for _ in range(mips):
        required += ((w+3)//4)*((h+3)//4)*block if block else ((w*bits+7)//8)*h
        w, h = max(1,w//2), max(1,h//2)
    if len(blob) < off + required*faces:
        raise WeatherBuildError(f"truncated weather DDS mip/face payload: {name}")


def read_native_weather_pair(mae_path: Path, rab_path: Path | None = None,
                             preset: str = "AUTO") -> tuple[bytes, bytes, dict]:
    """Validate a self-contained native EDF6 MAE/RAB pair without rewriting it.

    Resolve the profile from the explicit name, filename suffix or sole profile.
    Check direct weather texture and local RMPA references using existing readers.
    """
    mae_path = Path(mae_path)
    if mae_path.suffix.casefold() != ".mae" or not mae_path.is_file():
        raise WeatherBuildError("select an existing native .MAE file")
    if rab_path is None:
        candidates = [p for p in mae_path.parent.iterdir()
                      if p.is_file() and p.name.casefold() == (mae_path.stem + ".rab").casefold()]
        if len(candidates) != 1:
            raise WeatherBuildError("native MAE requires one matching sibling RAB")
        rab_path = candidates[0]
    rab_path = Path(rab_path)
    if rab_path.suffix.casefold() != ".rab" or not rab_path.is_file():
        raise WeatherBuildError("select an existing native weather .RAB file")
    if max(mae_path.stat().st_size, rab_path.stat().st_size) > 512 * 1024 * 1024:
        raise WeatherBuildError("native weather exceeds existing preview file limit")
    mae, rab = mae_path.read_bytes(), rab_path.read_bytes()
    try:
        _, blocks = parse_marc(mae)
        names = {b.name.casefold(): b.payload for b in blocks}
        if len(names) != len(blocks) or "weathers.dsgo" not in names:
            raise WeatherBuildError("MAE requires unique MARC block names and weathers.dsgo")
        doc, _ = weather_dsgo.parse_dsgo(names["weathers.dsgo"])
        profiles = {}
        for node in doc["variables"]:
            if node.get("type") == "extra" and node.get("name"):
                name = node["name"].casefold()
                if name in profiles:
                    raise WeatherBuildError("duplicate weather profile name")
                profiles[name] = node["value"]["variables"]
        chosen = preset.strip().casefold()
        if chosen == "auto":
            suffix = mae_path.stem.rsplit("_", 1)[-1].casefold()
            chosen = suffix if suffix in profiles else next(iter(profiles)) if len(profiles) == 1 else ""
        if chosen not in profiles or not PROFILE_RE.fullmatch(chosen):
            raise WeatherBuildError(f"weather profile is ambiguous or missing: {sorted(profiles)}")
        nodes = {node.get("name"): node for node in profiles[chosen]}
        refs = set()
        for field, indices in (("_sky", (1,)), ("_envMap", (1,)), ("_sun", (0, 1, 5))):
            if field not in nodes:
                continue
            values = nodes[field]["value"]
            for index in indices:
                node = values[index]
                if node["type"] != "string":
                    raise WeatherBuildError(f"invalid {field} texture reference")
                if node["value"]:
                    refs.add(node["value"].casefold())
        if "_envMap" in nodes:
            area = nodes["_envMap"]["value"][0]
            if area["type"] != "string":
                raise WeatherBuildError("invalid weather local RMPA reference")
            if area["value"] and area["value"].casefold() not in names:
                raise WeatherBuildError("MAE is missing its referenced local RMPA")
            if area["value"]:
                weather_rmpa_bridge.validate_local_rmpa(names[area["value"].casefold()])
        resources = parse_ssa_bytes(rab)
        entries = {}
        for entry in resources["entries"]:
            key = entry["name"].casefold()
            if key in entries:
                raise WeatherBuildError(f"ambiguous weather RAB entry: {key}")
            entries[key] = entry
        missing = sorted(refs - entries.keys())
        if missing:
            raise WeatherBuildError(f"weather RAB missing direct texture references: {missing}")
        checked = refs | {name[:-4]+".lod.dds" for name in refs if name.endswith(".dds") and name[:-4]+".lod.dds" in entries}
        for key in sorted(checked):
            entry = entries[key]
            if entry["tidx"] >= len(resources["types"]) or resources["types"][entry["tidx"]].upper() not in ("TEXTURE", "HD-TEXTURE"):
                raise WeatherBuildError(f"invalid weather RAB texture type: {key}")
            _validate_weather_dds(entry["blob"], key)
    except WeatherBuildError:
        raise
    except (ValueError, KeyError, TypeError, IndexError, NotImplementedError, RecursionError, struct.error) as exc:
        raise WeatherBuildError(f"native weather parse failed: {exc}") from exc
    return mae, rab, {
        "mode": "native_pair", "profile": chosen, "output_suffix": chosen.upper(),
        "available_profiles": sorted(profiles), "mae_sha256": _sha_bytes(mae),
        "rab_sha256": _sha_bytes(rab), "required_references": sorted(refs),
        "status": "NATIVE_PAIR_OFFLINE_VALIDATED",
    }


def _build_source_profile(project: dict, project_path: Path, outdir: Path, family: str, spec: dict) -> dict:
    profile_path = _project_rel(project_path, spec["profile_json"], "environment.weather.profile_json")
    rmpa_json_path = _project_rel(project_path, spec["local_rmpa_json"], "environment.weather.local_rmpa_json")
    rab_path = _project_rel(project_path, spec["resource_rab"], "environment.weather.resource_rab")

    pobj = json.loads(profile_path.read_text(encoding="utf-8-sig"))
    values = _source_values(pobj)
    profile = spec["profile"]
    modern_json, mapping_report = profile_bridge.build_weathers_json({profile.upper(): values})
    dsgo = weather_dsgo.compile_dsgo(modern_json)
    parsed, dsgo_meta = weather_dsgo.parse_dsgo(dsgo)
    if weather_dsgo.compile_dsgo(parsed) != dsgo:
        raise WeatherBuildError("generated weather DSGO failed byte-identical parse/compile fixed point")

    rmpa_obj = json.loads(rmpa_json_path.read_text(encoding="utf-8-sig"))
    rmpa = weather_rmpa_bridge.build(rmpa_obj)
    block_name = family.lower() + ".rmpa"
    mae = build_marc([
        MarcBlock(block_name, rmpa, 0, 0, 0),
        MarcBlock("weathers.dsgo", dsgo, 0, 0, 0),
    ])
    _hdr, blocks = parse_marc(mae)
    if [b.name for b in blocks] != [block_name, "weathers.dsgo"]:
        raise WeatherBuildError("generated MAE block order/name mismatch")
    if any((b.u1, b.u2, b.u3) != (0, 0, 0) for b in blocks):
        raise WeatherBuildError("generated MAE must use EDF6 zero MARC block flags")
    if blocks[0].payload != rmpa or blocks[1].payload != dsgo:
        raise WeatherBuildError("generated MAE payload roundtrip mismatch")

    rab_report = _validate_resource_rab(rab_path, values)
    suffix = profile.upper()
    mae_path = outdir / f"{family}_{suffix}.MAE"
    out_rab = outdir / f"{family}_{suffix}.RAB"
    mae_path.write_bytes(mae)
    shutil.copy2(rab_path, out_rab)

    return {
        "status": "PASS_RUNTIME__CURRENT_MAPTOOLS_SOURCE_PROFILE_APPLICATION",
        "mode": "source_profile",
        "profile": profile,
        "output_suffix": suffix,
        "runtime_qualification": "CURRENT_MAP_TOOLS_SOURCE_WEATHER_INTEGRATION_RUNTIME_PASS_GATE04",
        "source_profile": {"path": spec["profile_json"], "sha256": _sha(profile_path)},
        "source_local_rmpa_json": {"path": spec["local_rmpa_json"], "sha256": _sha(rmpa_json_path)},
        "resource_rab": {"path": spec["resource_rab"], **rab_report},
        "mapping": mapping_report,
        "dsgo": {"bytes": len(dsgo), "sha256": _sha_bytes(dsgo), "fixed_point": True, "meta": dsgo_meta},
        "rmpa": {"bytes": len(rmpa), "sha256": _sha_bytes(rmpa), "mae_block_name": block_name},
        "mae": {"bytes": len(mae), "sha256": _sha_bytes(mae), "blocks": [b.name for b in blocks]},
        "files": [mae_path.name, out_rab.name],
    }



def _builtin_daylight_local_rmpa(project: dict) -> dict:
    """Build one valid map-local cubemap region from source-owned authored scene bounds.

    Canonical EDF6 localcube runtime dereferences the first serialized local-cubemap
    element before checking the vector end, so a zero-record weather RMPA is not a
    valid runtime object.  Map Tools already exports deterministic authored-scene
    bounds for the runtime move_limit; reuse that same source-owned contract instead
    of inventing a native donor or a fixed global size.
    """
    build = project.get("build") or {}
    ml = build.get("runtime_move_limit")
    if not isinstance(ml, dict) or str(ml.get("mode", "")).strip().lower() != "authored_scene_bounds_v1":
        raise WeatherBuildError(
            "builtin_daylight_v1 requires build.runtime_move_limit mode=authored_scene_bounds_v1; "
            "enable Build Runtime Move Limit so local-cubemap bounds come from the authored scene"
        )
    cxz = ml.get("center_xz"); hxz = ml.get("half_extents_xz")
    if not (isinstance(cxz, list) and len(cxz) == 2 and isinstance(hxz, list) and len(hxz) == 2):
        raise WeatherBuildError("builtin_daylight_v1 runtime_move_limit requires center_xz[2] and half_extents_xz[2]")
    try:
        cx, cz = float(cxz[0]), float(cxz[1])
        hx, hz = float(hxz[0]), float(hxz[1])
        cy = float(ml.get("vertical_center", 0.0))
        hy = float(ml.get("vertical_half_extent", 200.0))
    except (TypeError, ValueError) as exc:
        raise WeatherBuildError("builtin_daylight_v1 runtime_move_limit contains non-numeric bounds") from exc
    if hx <= 0.0 or hz <= 0.0 or hy <= 0.0:
        raise WeatherBuildError("builtin_daylight_v1 runtime_move_limit extents must be positive")
    obj = json.loads(BUILTIN_DAYLIGHT_RMPA.read_text(encoding="utf-8"))
    shapes = obj["shape"]["sub Enum Groups"][0]["base Data"]
    spawns = obj["SpawnPoint"]["sub Enum Groups"][0]["base Data"]
    if len(shapes) != 1 or len(spawns) != 1:
        raise WeatherBuildError("built-in daylight local-cubemap template must contain exactly one shape/spawn pair")
    name = "BuiltInDaylight_Global"
    shapes[0].update({
        "shape type name": "Rectangle", "name": name,
        "shape center position": [cx, cy, cz],
        "Rectangle size_XYZ": [hx * 2.0, hy * 2.0, hz * 2.0],
        "Rectangle angle": 0.0, "Sphere OR Cylinder diameter": 0.0, "Cylinder height": 0.0,
    })
    spawns[0].update({
        "name": name,
        "positions_1": [cx, cy, cz],
        "positions_2": [cx, cy + 1.0, cz],
    })
    return obj


def _apply_authored_weather_params(values: dict[str, Any], params: dict[str, Any]) -> None:
    if "scene_type" in params:
        values["SceneType"] = params["scene_type"]
    if "far_clip_z" in params:
        values["FarClipZ"] = params["far_clip_z"]
    if "wind" in params:
        values["Wind"] = params["wind"]
    if "fog_begin" in params:
        values["FogBegin"] = params["fog_begin"]
    if "fog_end" in params:
        values["FogEnd"] = params["fog_end"]
    if "fog_curve" in params:
        values["FogCurve"] = params["fog_curve"]
    if "brightness" in params:
        values["v2_Brightness"] = params["brightness"]
    if "brightness_lerp" in params:
        values["v2_BrightnessLerp"] = params["brightness_lerp"]
    if "tone_intensity" in params:
        values["v2_ToneIntensity"] = params["tone_intensity"]
    if "halo_size" in params:
        values["HaloTextureSize"] = params["halo_size"]
    if "sun_size" in params:
        values["SunTextureSize"] = params["sun_size"]
    if "sun_dir" in params:
        dx, dy, dz = params["sun_dir"]
        values["LightX"], values["LightY"], values["LightZ"] = dx, dy, dz
        values["SunPositionX"], values["SunPositionY"], values["SunPositionZ"] = dx, dy, dz
    if "sub_light_dir" in params:
        values["SubLightX"], values["SubLightY"], values["SubLightZ"] = params["sub_light_dir"]
    if "sun_color" in params:
        r, g, b = params["sun_color"]
        values["LightColorR"], values["LightColorG"], values["LightColorB"] = r, g, b
        values["SpecularColorR"], values["SpecularColorG"], values["SpecularColorB"] = r * 0.65, g * 0.65, b * 0.65
        values["SunTextureColorR"], values["SunTextureColorG"], values["SunTextureColorB"] = min(1.0, r), min(1.0, g), min(1.0, b)
    if "sub_light_color" in params:
        values["SubLightColorR"], values["SubLightColorG"], values["SubLightColorB"] = params["sub_light_color"]
    if "sky_color" in params:
        values["SkyColorR"], values["SkyColorG"], values["SkyColorB"] = params["sky_color"]
    if "sky_tex_color" in params:
        values["SkyTextureColorR"], values["SkyTextureColorG"], values["SkyTextureColorB"] = params["sky_tex_color"]
    if "fog_color" in params:
        fc = params["fog_color"]
        a = fc[3] if len(fc) > 3 else 1.0
        for prefix in ("FogColor", "BrightnessFogColor"):
            values[f"{prefix}R"], values[f"{prefix}G"], values[f"{prefix}B"], values[f"{prefix}A"] = fc[0], fc[1], fc[2], a
    if "halo_color" in params:
        hc = params["halo_color"]
        a = hc[3] if len(hc) > 3 else values.get("HaloTextureColorA", 0.75)
        values["HaloTextureColorR"], values["HaloTextureColorG"], values["HaloTextureColorB"], values["HaloTextureColorA"] = hc[0], hc[1], hc[2], a


def _build_builtin_daylight(project: dict, outdir: Path, family: str, *, mode: str = "builtin_daylight_v1", params: dict[str, Any] | None = None) -> dict:
    pobj = json.loads(BUILTIN_DAYLIGHT_VALUES.read_text(encoding="utf-8"))
    values = _source_values(pobj)
    preset = str((params or {}).get("base_preset") or (mode if mode in BUILTIN_PRESET_OVERRIDES else "builtin_daylight_v1"))
    if preset != "builtin_daylight_v1":
        values.update(BUILTIN_PRESET_OVERRIDES[preset])
    if params:
        _apply_authored_weather_params(values, params)
    # The env-map area is a map-local RMPA block reference, never a donor map.
    if values.get("EnvmapArea") == "__MAP_FAMILY_RMPA__":
        values["EnvmapArea"] = family.lower() + ".rmpa"
    modern_json, mapping_report = profile_bridge.build_weathers_json({"FINE": values})
    dsgo = weather_dsgo.compile_dsgo(modern_json)
    parsed, dsgo_meta = weather_dsgo.parse_dsgo(dsgo)
    if weather_dsgo.compile_dsgo(parsed) != dsgo:
        raise WeatherBuildError("built-in daylight DSGO failed byte-identical parse/compile fixed point")
    rmpa_obj = _builtin_daylight_local_rmpa(project)
    rmpa = weather_rmpa_bridge.build(rmpa_obj)
    block_name = family.lower() + ".rmpa"
    mae = build_marc([MarcBlock(block_name, rmpa, 0, 0, 0), MarcBlock("weathers.dsgo", dsgo, 0, 0, 0)])
    if mode == "builtin_daylight_v1" and not params:
        rab = builtin_weather_resources.build_resource_rab()
    else:
        rab = builtin_weather_resources.build_resource_rab_for_preset(
            preset,
            sky_color_rgb=(params or {}).get("sky_color"),
            sun_color_rgb=(params or {}).get("sun_color"),
        )
    rab_parsed=parse_ssa_bytes(rab)
    names=[e["name"] for e in rab_parsed["entries"]]
    refs=_resource_refs(values)
    folded={x.casefold() for x in names}
    missing=[x for x in refs if x.casefold() not in folded]
    if missing:
        raise WeatherBuildError(f"built-in daylight resource graph incomplete: {missing}")
    mae_path = outdir / f"{family}_FINE.MAE"
    rab_path = outdir / f"{family}_FINE.RAB"
    mae_path.write_bytes(mae); rab_path.write_bytes(rab)
    return {
        "status": "SOURCE_OWNED_BUILTIN_DAYLIGHT_OFFLINE_PASS__A2Z_RUNTIME_PENDING",
        "mode": mode, "profile": "fine", "output_suffix": "FINE",
        "preset": preset,
        "runtime_qualification": "SOURCE_WEATHER_APPLICATION_GATE04__EXACT_BUILTIN_PRESET_A2Z_RUNTIME_PENDING",
        "content_policy": "SOURCE_OWNED_BUILTIN_WEATHER__NO_GAME_WEATHER_PAYLOAD__NO_EXTERNAL_WEATHER_ORACLE",
        "source_profile": {"path": "<builtin>/builtin_daylight_v1.json", "sha256": _sha(BUILTIN_DAYLIGHT_VALUES)},
        "source_local_rmpa_json": {"path": "<builtin>/builtin_daylight_rmpa_v1.json", "sha256": _sha(BUILTIN_DAYLIGHT_RMPA)},
        "resource_rab": {"path": "<generated-source-owned>", "bytes": len(rab), "sha256": _sha_bytes(rab), "entry_count": len(names), "resource_names": names, "required_references": refs, "missing_references": missing, "status": "PASS_SOURCE_OWNED_GENERATED_RESOURCE_GRAPH"},
        "mapping": mapping_report,
        "dsgo": {"bytes": len(dsgo), "sha256": _sha_bytes(dsgo), "fixed_point": True, "meta": dsgo_meta},
        "rmpa": {"bytes": len(rmpa), "sha256": _sha_bytes(rmpa), "mae_block_name": block_name},
        "mae": {"bytes": len(mae), "sha256": _sha_bytes(mae), "blocks": [block_name, "weathers.dsgo"]},
        "files": [mae_path.name, rab_path.name],
    }

def build_weather(project: dict, project_path: Path, outdir: Path, family: str, profile_root: Path) -> dict:
    spec, _warnings = validate_weather_spec(project, project_path, True)
    if spec["mode"] in BUILTIN_PRESET_OVERRIDES or spec["mode"] == "authored_weather_v1":
        return _build_builtin_daylight(project, outdir, family, mode=spec["mode"], params=spec.get("params"))
    return _build_source_profile(project, project_path, outdir, family, spec)
