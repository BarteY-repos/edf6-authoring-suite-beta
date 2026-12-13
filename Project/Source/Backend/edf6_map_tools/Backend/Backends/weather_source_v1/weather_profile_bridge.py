#!/usr/bin/env python3
"""EDF5 legacy weather SGO -> EDF6 weathers.dsgo semantic bridge (research candidate).

The mapping mirrors the legacy weather reader that still exists in the canonical
EDF6.dll and writes into the same runtime weather structure as the modern DSGO
reader.  This tool deliberately performs no visual tuning and no unit scaling.

Status: current Map Tools source-profile application runtime-positive via Gate 04. R73 runtime-negative exposed the mandatory modern _brightnessFog ABI omission; R74 corrected it. Gate 04 synthetic blue values are a stress-profile result, not Fine-parity evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from marc_tool import parse_marc

PROFILE_NAMES = ("FINE", "FINECLOUD", "CLOUDY", "CLOUDY2", "EVENING", "SUNSET")

# R69 binary-verified canonical EDF6 contract.  Serialized _tone order is NOT
# the same as ascending runtime-member offsets: the modern reader routes DSGO
# indices 0..4 to +0x310,+0x308,+0x30C,+0x318,+0x314 respectively.
# Keep this tuple as the serialized schema; do not reorder it by member offset.
TONE_SERIALIZED_ORDER = (
    "v3_brightness",
    "v3_brightness_max",
    "v3_center_brightness",
    "v3_intensity",
    "v3_lerp",
)
TONE_RUNTIME_OFFSETS = {
    "v3_brightness_max": 0x308,
    "v3_center_brightness": 0x30C,
    "v3_brightness": 0x310,
    "v3_lerp": 0x314,
    "v3_intensity": 0x318,
}
# EventLightTool_EnvFadeAnimation names in the same target build establish the
# runtime meaning of the four mutable tone channels.  Notably v3_intensity is
# EVENT_LIGHT_ENV_FADE_TONE_POWER, so legacy v2_ToneIntensity must not be
# mapped to it from naming alone.
TONE_EVENT_TYPES = {
    "v3_center_brightness": "EVENT_LIGHT_ENV_FADE_TONE_CENTER_BRIGHTNESS",
    "v3_brightness": "EVENT_LIGHT_ENV_FADE_TONE_BRIGHTNESS",
    "v3_lerp": "EVENT_LIGHT_ENV_FADE_TONE_BRIGHTNESS_LERP",
    "v3_intensity": "EVENT_LIGHT_ENV_FADE_TONE_POWER",
}

# R71 canonical EDF5.exe -> canonical EDF6.dll binary/shader lineage.
# These are compatibility mappings, not target-legacy-reader aliases: canonical EDF5
# parses the three v2 fields into profile +2D8/+2DC/+2E0, copies them to weather
# singleton +68/+6C/+70, and its ComputeToneLerpSetting RDEF exposes target/lerp/power.
# EDF6 inserts a new center-brightness lane at cbuffer +0 while preserving those
# three semantic shader lanes shifted by +4.
SOURCE_V2_TONE_TO_V3 = {
    "v2_Brightness": "v3_brightness",
    "v2_BrightnessLerp": "v3_lerp",
    "v2_ToneIntensity": "v3_intensity",
}
SOURCE_V2_TONE_DEFAULTS = {
    "v2_Brightness": 0.5,
    "v2_BrightnessLerp": 0.5,
    "v2_ToneIntensity": 0.9,
}
SOURCE_COMPAT_FIELDS = set(SOURCE_V2_TONE_TO_V3)

# Defaults from canonical EDF6.dll weather object initializer at EDF+0x1648D0.
# Only defaults needed to complete a modern positional array when EDF5's legacy
# reader leaves one member untouched are used during synthesis.
DEFAULTS = {
    "SceneType": 0.0,
    "FarClipZ": 1000.0,
    "DistantViewNearClipZ": 500.0,
    "DistantViewFarClipZ": 20000.0,
    "FogBegin": 300.0,
    "FogEnd": 8000.0,
    "FogCurve": 1.0,
    "FogColorR": 0.27000001072883606,
    "FogColorG": 0.27000001072883606,
    "FogColorB": 0.30000001192092896,
    "FogColorA": 1.0,
    "BrightnessFogBegin": 100.0,
    "BrightnessFogEnd": 3000.0,
    "BrightnessFogCurve": 0.5,
    "BrightnessFogColorR": 0.0,
    "BrightnessFogColorG": 0.0,
    "BrightnessFogColorB": 0.0,
    "BrightnessFogColorA": 1.0,
    "SkyColorR": 0.2,
    "SkyColorG": 0.2,
    "SkyColorB": 0.2,
    "SkyTextureColorR": 1.0,
    "SkyTextureColorG": 1.0,
    "SkyTextureColorB": 1.0,
    "ShadowLightOffsetX": 0.0,
    "ShadowLightOffsetY": 0.0,
    "ShadowLightOffsetZ": 0.0,
    "Wind": 0.0,
    # Raw legacy/default direction fed to EDF6's derived-direction helper.
    "LightX": -100.0, "LightY": 100.0, "LightZ": -100.0,
    "SubLightX": -100.0, "SubLightY": 100.0, "SubLightZ": -100.0,
    "Light2X": -100.0, "Light2Y": 100.0, "Light2Z": -100.0,
    "Light3X": -100.0, "Light3Y": 100.0, "Light3Z": -100.0,
    # Light 0 default color/spec is 0.8; lights 1..3 default to zero.
    "LightColorR": 0.8, "LightColorG": 0.8, "LightColorB": 0.8,
    "SpecularColorR": 0.8, "SpecularColorG": 0.8, "SpecularColorB": 0.8,
    "SubLightColorR": 0.0, "SubLightColorG": 0.0, "SubLightColorB": 0.0,
    "SubSpecularColorR": 0.0, "SubSpecularColorG": 0.0, "SubSpecularColorB": 0.0,
    "LightColor2R": 0.0, "LightColor2G": 0.0, "LightColor2B": 0.0,
    "SpecularColor2R": 0.0, "SpecularColor2G": 0.0, "SpecularColor2B": 0.0,
    "LightColor3R": 0.0, "LightColor3G": 0.0, "LightColor3B": 0.0,
    "SpecularColor3R": 0.0, "SpecularColor3G": 0.0, "SpecularColor3B": 0.0,
    # v2 bloom defaults, reordered below to modern array order.
    "v2_LowBloomCutOff": 0.0,
    "v2_LowBloomCutOffFade": 0.2,
    "v2_LowBloomBrightness": 0.2,
    "v2_LowBloomBrightnessMax": 1000.0,
    "v2_HighBloomCutOff": 0.5,
    "v2_HighBloomCutOffFade": 0.4,
    "v2_HighBloomBrightness": 0.2,
    "v2_HighBloomBrightnessMax": 1000.0,
    # Target-only v3 tone defaults.  Normally omitted entirely if EDF5 has no
    # v3 fields, matching the legacy reader's 'leave constructor default' behavior.
    "v3_brightness": 0.5,
    "v3_brightness_max": 10.0,
    "v3_center_brightness": 0.5,
    "v3_intensity": 0.9,
    "v3_lerp": 0.2,
}

# Direct target legacy-reader RE: absent SunMaskTexture takes the not-found branch,
# passes a null source string to the target string helper, and overwrites the runtime
# member with the resulting empty string.  This is not an invented resource name.
LEGACY_STRING_ABSENT_DEFAULTS = {"SunMaskTexture": ""}

# Strings observed in the canonical EDF6 legacy reader.  Old EDF5 tone fields
# (ToneAdjust/ToneIntensity/Tone_A/P/Q/v2_ToneIntensity) are intentionally absent.
LEGACY_READER_FIELDS = {
    "SceneType", "FarClipZ", "DistantViewFarClipZ", "DistantViewNearClipZ",
    "FogBegin", "FogEnd", "FogCurve",
    "BrightnessFogBegin", "BrightnessFogEnd", "BrightnessFogCurve",
    "Wind", "EnvmapTexture", "EnvmapArea", "SkyTexture", "SunTexture",
    "SunMaskTexture", "HaloTexture",
    *(f"ShadowLightOffset{a}" for a in "XYZ"),
    *(f"SkyColor{a}" for a in "RGB"),
    *(f"FogColor{a}" for a in "RGBA"),
    *(f"BrightnessFogColor{a}" for a in "RGBA"),
    *(f"SkyTextureColor{a}" for a in "RGB"),
    *(f"SunTextureColor{a}" for a in "RGBA"),
    *(f"SunPosition{a}" for a in "XYZ"),
    "SunMaskAlpha", "SunTextureSize",
    *(f"HaloTextureColor{a}" for a in "RGBA"), "HaloTextureSize",
    *(f"LightColor{a}" for a in "RGB"),
    *(f"SubLightColor{a}" for a in "RGB"),
    *(f"LightColor2{a}" for a in "RGB"),
    *(f"LightColor3{a}" for a in "RGB"),
    *(f"Light{a}" for a in "XYZ"), *(f"SubLight{a}" for a in "XYZ"),
    *(f"Light2{a}" for a in "XYZ"), *(f"Light3{a}" for a in "XYZ"),
    *(f"SpecularColor{a}" for a in "RGB"),
    *(f"SubSpecularColor{a}" for a in "RGB"),
    *(f"SpecularColor2{a}" for a in "RGB"),
    *(f"SpecularColor3{a}" for a in "RGB"),
    "v2_LowBloomCutOff", "v2_LowBloomCutOffFade", "v2_LowBloomBrightness", "v2_LowBloomBrightnessMax",
    "v2_HighBloomCutOff", "v2_HighBloomCutOffFade", "v2_HighBloomBrightness", "v2_HighBloomBrightnessMax",
    "v3_brightness_max", "v3_center_brightness", "v3_brightness", "v3_lerp", "v3_intensity",
}


def d(value: Any, name: str | None = None) -> dict[str, Any]:
    out = {"type": "double", "value": float(value)}
    if name is not None:
        out["name"] = name
    return out


def s(value: Any, name: str | None = None) -> dict[str, Any]:
    out = {"type": "string", "value": str(value)}
    if name is not None:
        out["name"] = name
    return out


def p(children: Iterable[dict[str, Any]], name: str | None = None) -> dict[str, Any]:
    out = {"type": "ptr", "value": list(children)}
    if name is not None:
        out["name"] = name
    return out


def source_variables_to_dict(obj: dict[str, Any]) -> dict[str, Any]:
    """Convert a classic SGOTT SGO JSON object (one weather SGO) to name->value."""
    if not isinstance(obj, dict) or "variables" not in obj:
        raise ValueError("expected SGOTT SGO JSON object with a variables array")
    out: dict[str, Any] = {}
    duplicates: list[str] = []
    for node in obj["variables"]:
        name = node.get("name")
        if not name:
            continue
        if name in out:
            duplicates.append(name)
        ntype = node.get("type")
        if ntype not in {"int", "float", "string"}:
            # Weather fields consumed by the legacy reader are scalar/string.
            continue
        out[name] = node.get("value")
    if duplicates:
        raise ValueError(f"duplicate top-level SGO names: {sorted(set(duplicates))}")
    return out


def _present(src: dict[str, Any], names: Iterable[str]) -> bool:
    return any(n in src for n in names)


def _complete_or_default(src: dict[str, Any], names: Iterable[str], group: str) -> list[Any]:
    names = list(names)
    present = [n for n in names if n in src]
    if not present:
        return [DEFAULTS[n] for n in names]
    # Numeric vector/group members can safely take constructor defaults exactly
    # where the legacy reader would leave them untouched.
    return [src[n] if n in src else DEFAULTS[n] for n in names]


def _require_strings(src: dict[str, Any], names: Iterable[str], group: str) -> list[str]:
    names = list(names)
    missing = [n for n in names if n not in src]
    if missing:
        raise ValueError(f"{group}: cannot faithfully synthesize partial resource-string group; missing {missing}")
    return [str(src[n]) for n in names]


def build_modern_profile(src: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build one modern weather profile node using EDF6 legacy-reader semantics."""
    fields: list[dict[str, Any]] = []
    consumed: set[str] = set()
    defaulted: set[str] = set()

    def val(name: str) -> Any:
        if name in src:
            consumed.add(name)
            return src[name]
        defaulted.add(name)
        return DEFAULTS[name]

    # _sceneType = SceneType
    if "SceneType" in src:
        fields.append(d(val("SceneType"), "_sceneType"))

    # _lights = 4 x [color RGB, specular RGB, raw direction XYZ]
    light_specs = [
        ("", "", ""),
        ("Sub", "Sub", "Sub"),
        ("2", "2", "2"),
        ("3", "3", "3"),
    ]
    light_nodes = []
    light_source_names: list[str] = []
    for color_tag, spec_tag, dir_tag in light_specs:
        color_prefix = "LightColor" if color_tag == "" else ("SubLightColor" if color_tag == "Sub" else f"LightColor{color_tag}")
        spec_prefix = "SpecularColor" if spec_tag == "" else ("SubSpecularColor" if spec_tag == "Sub" else f"SpecularColor{spec_tag}")
        dir_prefix = "Light" if dir_tag == "" else ("SubLight" if dir_tag == "Sub" else f"Light{dir_tag}")
        c_names = [f"{color_prefix}{a}" for a in "RGB"]
        sp_names = [f"{spec_prefix}{a}" for a in "RGB"]
        dr_names = [f"{dir_prefix}{a}" for a in "XYZ"]
        light_source_names += c_names + sp_names + dr_names
        c = [val(n) for n in c_names]
        sp = [val(n) for n in sp_names]
        dr = [val(n) for n in dr_names]
        light_nodes.append(p([p(d(x) for x in c), p(d(x) for x in sp), p(d(x) for x in dr)]))
    if _present(src, light_source_names):
        fields.append(p(light_nodes, "_lights"))
    else:
        # Undo bookkeeping for a group left completely at constructor default.
        defaulted.difference_update(light_source_names)

    # _ambient = legacy SkyColor RGB
    ambient_names = [f"SkyColor{a}" for a in "RGB"]
    if _present(src, ambient_names):
        fields.append(p([d(val(n)) for n in ambient_names], "_ambient"))

    # _sub_spec_factor_max has no matching legacy-reader field: omit it so the
    # target constructor retains its exact 10.0 default.

    # _sky = [SkyTextureColor RGB, SkyTexture]
    sky_color_names = [f"SkyTextureColor{a}" for a in "RGB"]
    if _present(src, sky_color_names + ["SkyTexture"]):
        if "SkyTexture" not in src:
            raise ValueError("_sky: SkyTexture missing while sky color fields are present")
        fields.append(p([p(d(val(n)) for n in sky_color_names), s(src["SkyTexture"])], "_sky"))
        consumed.add("SkyTexture")

    # _envMap = [EnvmapArea, EnvmapTexture]
    if _present(src, ["EnvmapArea", "EnvmapTexture"]):
        area, tex = _require_strings(src, ["EnvmapArea", "EnvmapTexture"], "_envMap")
        consumed.update(["EnvmapArea", "EnvmapTexture"])
        fields.append(p([s(area), s(tex)], "_envMap"))

    # _tone. R69 closes the target positional/runtime contract; R71 closes the
    # canonical EDF5 v2 source lineage for brightness target / lerp / tone power.
    # Target-only v3_brightness_max and v3_center_brightness retain canonical EDF6
    # constructor defaults because no EDF5 source equivalent is proven.
    tone_names = list(TONE_SERIALIZED_ORDER)
    source_v2_tone_names = list(SOURCE_V2_TONE_TO_V3)
    has_v3_tone = _present(src, tone_names)
    has_v2_tone = _present(src, source_v2_tone_names)
    if has_v3_tone and has_v2_tone:
        raise ValueError("_tone: ambiguous profile contains both v2 source tone fields and v3 target tone fields")
    if has_v3_tone:
        fields.append(p([d(val(n)) for n in tone_names], "_tone"))
    elif has_v2_tone:
        lifted = {
            "v3_brightness_max": DEFAULTS["v3_brightness_max"],
            "v3_center_brightness": DEFAULTS["v3_center_brightness"],
        }
        defaulted.update(["v3_brightness_max", "v3_center_brightness"])
        for source_name, target_name in SOURCE_V2_TONE_TO_V3.items():
            if source_name in src:
                lifted[target_name] = src[source_name]
                consumed.add(source_name)
            else:
                # Preserve canonical EDF5 constructor behavior if a source SGO omits
                # one of these names. This intentionally differs from the EDF6 v3_lerp
                # constructor default (0.2): EDF5 v2_BrightnessLerp default is 0.5.
                lifted[target_name] = SOURCE_V2_TONE_DEFAULTS[source_name]
                defaulted.add(source_name)
        fields.append(p([d(lifted[n]) for n in tone_names], "_tone"))

    # _sun positional schema, exact modern reader order.
    sun_names = [
        "SunTexture", "HaloTexture",
        "HaloTextureColorR", "HaloTextureColorG", "HaloTextureColorB", "HaloTextureColorA", "HaloTextureSize",
        "SunMaskTexture", "SunMaskAlpha",
        "SunPositionX", "SunPositionY", "SunPositionZ",
        "SunTextureColorR", "SunTextureColorG", "SunTextureColorB", "SunTextureColorA", "SunTextureSize",
    ]
    if _present(src, sun_names):
        # The real EDF5 corpus can omit SunMaskTexture.  The canonical EDF6
        # legacy reader still performs that lookup and, on miss, overwrites the
        # runtime string with empty.  Preserve that exact behavior.
        missing_required = [n for n in ("SunTexture", "HaloTexture") if n not in src]
        if missing_required:
            raise ValueError(f"_sun: required source strings missing: {missing_required}")
        sun_tex = str(src["SunTexture"]); consumed.add("SunTexture")
        halo_tex = str(src["HaloTexture"]); consumed.add("HaloTexture")
        if "SunMaskTexture" in src:
            mask_tex = str(src["SunMaskTexture"]); consumed.add("SunMaskTexture")
        else:
            mask_tex = LEGACY_STRING_ABSENT_DEFAULTS["SunMaskTexture"]
            defaulted.add("SunMaskTexture")
        halo_rgb = [val(f"HaloTextureColor{a}") for a in "RGB"]
        sun_pos = [val(f"SunPosition{a}") for a in "XYZ"]
        sun_rgb = [val(f"SunTextureColor{a}") for a in "RGB"]
        fields.append(p([
            s(sun_tex),
            s(halo_tex),
            p(d(x) for x in halo_rgb),
            d(val("HaloTextureColorA")),
            d(val("HaloTextureSize")),
            s(mask_tex),
            d(val("SunMaskAlpha")),
            p(d(x) for x in sun_pos),
            p(d(x) for x in sun_rgb),
            d(val("SunTextureColorA")),
            d(val("SunTextureSize")),
        ], "_sun"))

    # Bloom exact modern reader order.
    low_names = ["v2_LowBloomBrightness", "v2_LowBloomBrightnessMax", "v2_LowBloomCutOff", "v2_LowBloomCutOffFade"]
    if _present(src, low_names):
        fields.append(p([d(val(n)) for n in low_names], "_lowBloom"))
    high_names = ["v2_HighBloomBrightness", "v2_HighBloomBrightnessMax", "v2_HighBloomCutOff", "v2_HighBloomCutOffFade"]
    if _present(src, high_names):
        fields.append(p([d(val(n)) for n in high_names], "_highBloom"))

    # Fog arrays require full positional shape; absent legacy members retain the
    # exact target constructor default.
    fog_names = ["FogBegin", "FogColorR", "FogColorG", "FogColorB", "FogColorA", "FogCurve", "FogEnd"]
    if _present(src, fog_names):
        color = [val(f"FogColor{a}") for a in "RGBA"]
        fields.append(p([d(val("FogBegin")), p(d(x) for x in color), d(val("FogCurve")), d(val("FogEnd"))], "_fog"))

    # R74 runtime-negative correction: the modern EDF6 reader looks up
    # _brightnessFog and immediately dereferences the returned index without a
    # -1/not-found guard.  Therefore the node is structural ABI, not optional.
    # When the EDF5 profile exposes BrightnessFog* values preserve them; when it
    # does not (e.g. IG_2000MCITY), explicitly serialize the canonical target
    # constructor defaults already proven above.  This is target-only ABI
    # completion, not visual tuning and not a native-content donor.
    bf_names = ["BrightnessFogBegin", "BrightnessFogColorR", "BrightnessFogColorG", "BrightnessFogColorB", "BrightnessFogColorA", "BrightnessFogCurve", "BrightnessFogEnd"]
    color = [val(f"BrightnessFogColor{a}") for a in "RGBA"]
    fields.append(p([d(val("BrightnessFogBegin")), p(d(x) for x in color), d(val("BrightnessFogCurve")), d(val("BrightnessFogEnd"))], "_brightnessFog"))

    for src_name, modern_name in [
        ("FarClipZ", "_farClipZ"),
        ("DistantViewFarClipZ", "_distantFarClipZ"),
        ("DistantViewNearClipZ", "_distantNearClipZ"),
    ]:
        if src_name in src:
            fields.append(d(val(src_name), modern_name))

    shadow_names = [f"ShadowLightOffset{a}" for a in "XYZ"]
    if _present(src, shadow_names):
        fields.append(p([d(val(n)) for n in shadow_names], "_shadowOffset"))

    if "Wind" in src:
        fields.append(d(val("Wind"), "_wind"))

    # R74 target-reader ABI gate. These nodes are looked up and dereferenced
    # without a not-found guard in the canonical EDF6 modern weather reader.
    # _brightnessFog is the only newly synthesized missing-source family here;
    # any other missing mandatory node remains fail-closed rather than guessed.
    required_modern_nodes = {
        "_lights", "_ambient", "_sky", "_envMap", "_tone", "_sun",
        "_lowBloom", "_highBloom", "_fog", "_brightnessFog", "_farClipZ",
        "_shadowOffset", "_wind",
    }
    emitted_names = {x.get("name") for x in fields if x.get("name")}
    missing_required = sorted(required_modern_nodes - emitted_names)
    if missing_required:
        raise ValueError(f"modern weather ABI: missing unguarded required nodes {missing_required}")

    recognized_source_fields = LEGACY_READER_FIELDS | SOURCE_COMPAT_FIELDS
    ignored_known = sorted(set(src) - consumed & recognized_source_fields)
    source_unknown = sorted(set(src) - recognized_source_fields)
    report = {
        "consumed_source_fields": sorted(consumed),
        "constructor_defaults_used_to_complete_partial_modern_arrays": sorted(defaulted),
        "legacy_reader_fields_present_but_not_consumed": ignored_known,
        "source_fields_not_in_canonical_edf6_legacy_reader": source_unknown,
        "modern_fields_emitted": [x.get("name") for x in fields],
    }
    return p(fields), report


def build_weathers_json(profiles: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build target-compatible EDF6 weather DSGO.

    R73 structural correction: the outer target DSGO contains a global
    `_sceneType` scalar plus one type-2 embedded/nested DSGO per weather key.
    The target loader lowercases the requested profile before hash lookup, and
    native target root keys are lowercase, so serialized profile keys are
    lowercase as part of the target ABI rather than preserving EDF5 Name casing.
    """
    if not profiles:
        raise ValueError("no weather profiles supplied")
    root: list[dict[str, Any]] = [d(0.0, "_sceneType")]
    reports: dict[str, Any] = {}
    for name, src in profiles.items():
        source_identity = str(name)
        target_key = source_identity.lower()
        profile_node, report = build_modern_profile(src)
        nested = {
            "format": "DSGO",
            "sgott": "2.1.5",
            "endian": "LE",
            "variables": profile_node.get("value", []),
            "heap": {},
        }
        root.append({"type": "extra", "value": nested, "name": target_key})
        report = dict(report)
        report["source_profile_identity"] = source_identity
        report["target_root_key"] = target_key
        report["target_outer_node_type"] = "extra/type2 embedded DSGO"
        reports[source_identity.upper()] = report
    return {
        "format": "DSGO",
        "sgott": "2.1.5",
        "endian": "LE",
        "variables": root,
        "heap": {},
    }, {
        "status": "R74_BRIGHTNESSFOG_ABI__CURRENT_MAPTOOLS_GATE04_RUNTIME_PASS",
        "mapping_basis": "canonical EDF5 source profile semantics + canonical EDF6.dll weather lookup/embedded-DSGO structure",
        "distance_scaling": "NONE",
        "outer_scene_type": 0.0,
        "profile_count": len(profiles),
        "profiles": reports,
    }


def infer_profile_name(block_name: str) -> str | None:
    u = block_name.upper().replace("-", "_")
    # Longest/specific names first to avoid FINE matching FINECLOUD.
    for pnm in ("FINECLOUD", "CLOUDY2", "EVENING", "SUNSET", "CLOUDY", "FINE"):
        if pnm in u:
            return pnm
    return None


def run_sgott(sgott_js: Path, infile: Path, outfile: Path) -> None:
    subprocess.run(["node", str(sgott_js), str(infile), str(outfile)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def extract_profiles_from_mac(mac: Path, sgott_js: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Extract the six legacy weather SGOs from EDF5 MAC/MAPB.

    EDF5 MAPB stores six self-relative SGO pointers at +0x28,+0x30,...,+0x50.
    The signed 32-bit value is relative to the address of the pointer field itself:
        target = field_offset + rel32
    The adjacent +4 words are zero in the verified corpus and are treated as
    reserved/unknown, not as part of the pointer.

    Profile identity is taken from the SGO's own `Name` variable, not slot order.
    This avoids assuming a fixed profile ordering that real source maps need not use.
    """
    data = mac.read_bytes()
    _hdr, blocks = parse_marc(data)
    mapb_blocks = [b for b in blocks if b.name.lower() == "map.mapb"]
    if len(mapb_blocks) != 1:
        raise ValueError(f"expected exactly one map.mapb MARC block, found {len(mapb_blocks)}")
    mapb = mapb_blocks[0].payload
    if len(mapb) < 0x58 or mapb[:4] != b"MAPB":
        raise ValueError("map.mapb is too short or lacks MAPB magic")

    ptr_fields = [0x28 + i * 8 for i in range(6)]
    targets: list[int] = []
    ptr_rows: list[dict[str, Any]] = []
    for field in ptr_fields:
        rel = struct.unpack_from("<i", mapb, field)[0]
        reserved = struct.unpack_from("<I", mapb, field + 4)[0]
        if rel == 0:
            raise ValueError(f"weather pointer at MAPB+0x{field:X} is zero")
        target = field + rel
        if target < 0 or target + 4 > len(mapb):
            raise ValueError(f"weather pointer MAPB+0x{field:X} -> 0x{target:X} out of range")
        if mapb[target:target+4] not in (b"SGO\0", b"\0OGS"):
            raise ValueError(
                f"weather pointer MAPB+0x{field:X} -> 0x{target:X} does not land on SGO magic: "
                f"{mapb[target:target+4].hex()}"
            )
        targets.append(target)
        ptr_rows.append({
            "field_offset": field,
            "rel32": rel,
            "target_offset": target,
            "reserved_u32": reserved,
            "magic": mapb[target:target+4].hex(),
        })

    if targets != sorted(targets) or len(set(targets)) != 6:
        raise ValueError(f"weather SGO targets are not six unique ascending offsets: {targets}")

    profiles: dict[str, dict[str, Any]] = {}
    candidates: list[dict[str, Any]] = []
    aliases = {
        "FINE": "FINE", "FINECLOUD": "FINECLOUD", "CLOUDY": "CLOUDY",
        "CLOUDY2": "CLOUDY2", "EVENING": "EVENING", "SUNSET": "SUNSET",
    }
    with tempfile.TemporaryDirectory(prefix="edf_weather_bridge_") as td_raw:
        td = Path(td_raw)
        for i, target in enumerate(targets):
            end = targets[i + 1] if i + 1 < len(targets) else len(mapb)
            payload = mapb[target:end]
            inp = td / f"weather_{i}.sgo"
            out = td / f"weather_{i}.json"
            inp.write_bytes(payload)
            run_sgott(sgott_js, inp, out)
            obj = json.loads(out.read_text(encoding="utf-8-sig"))
            vals = source_variables_to_dict(obj)
            hits = sorted(set(vals) & LEGACY_READER_FIELDS)
            raw_name = str(vals.get("Name", "")).strip()
            pname = aliases.get(raw_name.upper())
            row = {
                **ptr_rows[i],
                "end_offset": end,
                "slice_bytes": len(payload),
                "slice_sha256": hashlib.sha256(payload).hexdigest(),
                "source_variable_count": len(vals),
                "legacy_field_hits": len(hits),
                "source_name": raw_name,
                "profile_name": pname,
            }
            candidates.append(row)
            if len(hits) < 40:
                raise ValueError(
                    f"MAPB weather slot {i} ({raw_name!r}) has only {len(hits)} canonical legacy-reader fields"
                )
            if pname is None:
                raise ValueError(f"unrecognized weather profile Name={raw_name!r} in MAPB weather slot {i}")
            if pname in profiles:
                raise ValueError(f"duplicate weather profile {pname} in MAPB")
            profiles[pname] = vals

    missing = sorted(set(PROFILE_NAMES) - set(profiles))
    extra = sorted(set(profiles) - set(PROFILE_NAMES))
    if missing or extra or len(profiles) != 6:
        raise ValueError(f"weather profile set mismatch: missing={missing} extra={extra} count={len(profiles)}")

    return profiles, {
        "mac": str(mac),
        "mac_sha256": hashlib.sha256(data).hexdigest(),
        "mapb_bytes": len(mapb),
        "weather_pointer_encoding": "signed self-relative rel32 from MAPB field address",
        "pointer_fields": [f"0x{x:X}" for x in ptr_fields],
        "profiles_by_source_name_not_slot_order": True,
        "candidates": candidates,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sp = ap.add_subparsers(dest="cmd", required=True)

    p1 = sp.add_parser("profile-json", help="convert one SGOTT classic-SGO JSON weather profile")
    p1.add_argument("profile_name")
    p1.add_argument("legacy_sgo_json", type=Path)
    p1.add_argument("output_json", type=Path)
    p1.add_argument("--report", type=Path)

    p2 = sp.add_parser("mac-json", help="scan an EDF5 MAC for named weather SGOs and emit modern weathers DSGO JSON")
    p2.add_argument("mac", type=Path)
    p2.add_argument("output_json", type=Path)
    p2.add_argument("--sgott", type=Path, required=True)
    p2.add_argument("--report", type=Path)

    p3 = sp.add_parser("compile", help="compile a produced DSGO JSON through SGOTT")
    p3.add_argument("input_json", type=Path)
    p3.add_argument("output_dsgo", type=Path)
    p3.add_argument("--sgott", type=Path, required=True)

    a = ap.parse_args()
    if a.cmd == "profile-json":
        obj = json.loads(a.legacy_sgo_json.read_text(encoding="utf-8-sig"))
        src = source_variables_to_dict(obj)
        out, report = build_weathers_json({a.profile_name: src})
        a.output_json.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        if a.report:
            a.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    if a.cmd == "mac-json":
        profiles, extraction = extract_profiles_from_mac(a.mac, a.sgott)
        out, report = build_weathers_json(profiles)
        report["extraction"] = extraction
        a.output_json.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        if a.report:
            a.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    if a.cmd == "compile":
        run_sgott(a.sgott, a.input_json, a.output_dsgo)
        return 0
    raise AssertionError(a.cmd)


if __name__ == "__main__":
    raise SystemExit(main())
