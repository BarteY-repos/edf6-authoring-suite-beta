#!/usr/bin/env python3
"""Evidence-only native EDF6 map resource census.

This scanner is deliberately descriptive: it inventories a native research
oracle's MAC/RAB graph and reports measurable feature signals.  It does not
promote those signals into an authoring contract and does not copy native
payloads into generated projects.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
from pathlib import Path
import sys
from typing import Any

_HERE = Path(__file__).resolve().parent
_RUNTIME = _HERE.parent / "Backends" / "full_map_v3" / "CompilerRuntime"
sys.path.insert(0, str(_RUNTIME))

from marc_tool import parse_marc  # type: ignore
from rab_tool import parse_ssa  # type: ignore
from cmpl_tool import decompress as cmpl_decompress  # type: ignore
from mdb_tool import MDBModel  # type: ignore

AUX_EXTENSIONS = {".mab", ".mta", ".trb", ".erb", ".mlb", ".sgo", ".rmpa"}
WATER_WORDS = ("water", "river", "ocean", "shore")
SPECIAL_SHADER_WORDS = {
    "water": ("water",),
    "window_glass": ("window", "glass"),
    "parallax": ("para", "parallax"),
    "dirt_scroll": ("dirtscroll",),
    "alpha": ("alpha",),
    "light_emissive": ("light",),
    "signboard": ("signboard",),
    "lod": ("lod", "farmap"),
}


def _embedded_strings(blob: bytes) -> list[str]:
    out: list[str] = []
    out.extend(m.group().decode("ascii", "ignore") for m in re.finditer(rb"[ -~]{4,}", blob))
    out.extend(m.group().decode("utf-16le", "ignore") for m in re.finditer(rb"(?:[ -~]\x00){4,}", blob))
    seen: set[str] = set()
    stable: list[str] = []
    for value in out:
        value = value.strip("\x00")
        if value and value not in seen:
            seen.add(value)
            stable.append(value)
    return stable


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _contains_name(blob: bytes, name: str) -> bool:
    candidates: list[str] = []
    for value in (name, name.casefold(), Path(name).stem, Path(name).stem.casefold()):
        if value and value not in candidates:
            candidates.append(value)
    for value in candidates:
        a = value.encode("ascii", "ignore")
        u = value.encode("utf-16le")
        if (a and a in blob) or (u and u in blob):
            return True
    return False


def _counter_by_ext(names: list[str]) -> dict[str, int]:
    c = collections.Counter(Path(name).suffix.casefold() or "<none>" for name in names)
    return dict(sorted(c.items()))


def scan(mac_path: Path, rab_path: Path, *, label: str | None = None) -> dict[str, Any]:
    mac_path = Path(mac_path)
    rab_path = Path(rab_path)
    if not mac_path.is_file():
        raise FileNotFoundError(mac_path)
    if not rab_path.is_file():
        raise FileNotFoundError(rab_path)

    _hdr, blocks = parse_marc(mac_path.read_bytes())
    by_name = {b.name: b.payload for b in blocks}
    mapb = by_name.get("map.mapb", b"")
    mapo = by_name.get("map.mapo", b"")

    rab = parse_ssa(rab_path)
    model_rows: list[dict[str, Any]] = []
    shader_models: dict[str, list[str]] = collections.defaultdict(list)
    model_parse_errors: list[dict[str, str]] = []

    for entry in rab["entries"]:
        name = entry["name"]
        if not name.casefold().endswith(".mdb"):
            continue
        try:
            raw = cmpl_decompress(entry["blob"]) if entry["blob"][:4] == b"CMPL" else entry["blob"]
            model = MDBModel(raw)
            shaders = sorted({m["shader_name"] for m in model.materials})
            row = {
                "name": name,
                "version": model.version,
                "objects": model.object_count,
                "materials": model.material_count,
                "textures": model.texture_count,
                "shaders": shaders,
                "mapb_name_or_stem_ref": _contains_name(mapb, name),
                "mapo_name_or_stem_ref": _contains_name(mapo, name),
            }
            model_rows.append(row)
            for shader in shaders:
                shader_models[shader].append(name)
        except Exception as exc:  # evidence scanner should preserve partial census
            model_parse_errors.append({"name": name, "error": str(exc)})

    model_names = [r["name"] for r in model_rows]
    lod_models = [r for r in model_rows if "lod" in r["name"].casefold()]
    hk_models = [r for r in model_rows if "_hk.mdb" in r["name"].casefold()]
    water_models = [r for r in model_rows if any(w in r["name"].casefold() for w in WATER_WORDS)]

    aux_rows: list[dict[str, Any]] = []
    for block in blocks:
        ext = Path(block.name).suffix.casefold()
        if ext not in AUX_EXTENSIONS:
            continue
        stem = Path(block.name).stem.casefold()
        associated = [
            name for name in model_names
            if Path(name).stem.casefold() == stem or Path(name).stem.casefold().startswith(stem + "_")
        ]
        embedded = _embedded_strings(block.payload)
        aux_rows.append({
            "name": block.name,
            "extension": ext,
            "bytes": len(block.payload),
            "magic_hex": block.payload[:4].hex(),
            "contains_mtab_marker": "MTAB" in embedded,
            "mapb_name_or_stem_ref": _contains_name(mapb, block.name),
            "mapo_name_or_stem_ref": _contains_name(mapo, block.name),
            "associated_rab_models": associated,
            "associated_mapo_model_refs": [name for name in associated if _contains_name(mapo, name)],
            "embedded_lod_identities": [x for x in embedded if "lod" in x.casefold()][:32],
        })

    all_rab_names = [e["name"] for e in rab["entries"]]
    lod_named_entries = [n for n in all_rab_names if "lod" in n.casefold()]
    dedicated_keywords = {
        key: [n for n in all_rab_names if key in n.casefold()]
        for key in ("water", "river", "ocean", "shore", "decal", "mirror", "reflect")
    }
    special_shader_usage = {
        feature: sorted(
            shader for shader in shader_models
            if any(word in shader.casefold() for word in words)
        )
        for feature, words in SPECIAL_SHADER_WORDS.items()
    }

    return {
        "schema": "EDF6_NATIVE_MAP_RESOURCE_INVENTORY_SCAN_V1",
        "label": label or mac_path.stem,
        "inputs": {
            "mac": {"path": str(mac_path), "bytes": mac_path.stat().st_size, "sha256": sha256_file(mac_path)},
            "rab": {"path": str(rab_path), "bytes": rab_path.stat().st_size, "sha256": sha256_file(rab_path)},
        },
        "mac": {
            "block_count": len(blocks),
            "extension_counts": _counter_by_ext([b.name for b in blocks]),
            "blocks": [
                {"name": b.name, "bytes": len(b.payload), "magic_hex": b.payload[:4].hex()}
                for b in blocks
            ],
        },
        "rab": {
            "version": rab["ver"],
            "entry_count": len(rab["entries"]),
            "types": rab["types"],
            "extension_counts": _counter_by_ext(all_rab_names),
            "lod_named_entry_count": len(lod_named_entries),
            "keyword_hits": dedicated_keywords,
        },
        "models": {
            "parsed_count": len(model_rows),
            "parse_errors": model_parse_errors,
            "lod_named_count": len(lod_models),
            "lod_mapo_ref_count": sum(bool(r["mapo_name_or_stem_ref"]) for r in lod_models),
            "lod_models": lod_models,
            "hk_count": len(hk_models),
            "hk_mapo_ref_count": sum(bool(r["mapo_name_or_stem_ref"]) for r in hk_models),
            "water_like": water_models,
        },
        "shader_usage": {
            shader: {"model_count": len(names), "models": names}
            for shader, names in sorted(shader_models.items())
        },
        "special_shader_usage": special_shader_usage,
        "auxiliary_blocks": aux_rows,
        "feature_signals": {
            "explicit_geometry_lod_mdb": {
                "observed": bool(lod_models),
                "model_count": len(lod_models),
                "direct_mapo_ref_count": sum(bool(r["mapo_name_or_stem_ref"]) for r in lod_models),
            },
            "water_model": {
                "observed": bool(water_models),
                "models": [r["name"] for r in water_models],
                "direct_mapo_refs": [r["name"] for r in water_models if r["mapo_name_or_stem_ref"]],
                "shaders": sorted({s for r in water_models for s in r["shaders"]}),
            },
            "mab": {
                "count": sum(r["extension"] == ".mab" for r in aux_rows),
                "stem_associated_model_count": len({m for r in aux_rows if r["extension"] == ".mab" for m in r["associated_rab_models"]}),
            },
            "mta": {
                "count": sum(r["extension"] == ".mta" for r in aux_rows),
                "mtab_marker_count": sum(r["extension"] == ".mta" and r["contains_mtab_marker"] for r in aux_rows),
                "stem_associated_model_count": len({m for r in aux_rows if r["extension"] == ".mta" for m in r["associated_rab_models"]}),
            },
            "trb": {
                "count": sum(r["extension"] == ".trb" for r in aux_rows),
                "lod_identity_count": len({x for r in aux_rows if r["extension"] == ".trb" for x in r["embedded_lod_identities"]}),
            },
            "mlb": {"count": sum(r["extension"] == ".mlb" for r in aux_rows)},
            "erb": {"count": sum(r["extension"] == ".erb" for r in aux_rows)},
            "cas": {"count": sum(Path(n).suffix.casefold() == ".cas" for n in all_rab_names)},
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Inventory a native EDF6 map MAC/RAB oracle without changing it")
    ap.add_argument("--mac", required=True, type=Path)
    ap.add_argument("--rab", required=True, type=Path)
    ap.add_argument("--label")
    ap.add_argument("--json", dest="json_out", type=Path)
    args = ap.parse_args()
    report = scan(args.mac, args.rab, label=args.label)
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
