#!/usr/bin/env python3
"""K87: explicit Terrain3D K22 publication -> retained K43 FMEP Paint V1 sidecar.

This is authoring plumbing only. It never guesses EDF6 material IDs, projected
array slices, orientation semantics, world XZ calibration, or an FMEP geometry
source. The request must contain the exact K43 binding template and the explicit
calibration acknowledgement already required by K43.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import os
import re
import tempfile
import sys

import authoring_suite_map_bridge as bridge
from authoring_suite_map_source_inputs_k50 import _has_symlink_component
import authoring_suite_terrain3d_color_projection_analysis as k23
import authoring_suite_terrain3d_control_analysis as k21
import authoring_suite_terrain3d_fmep_arrays as fmep_arrays
import authoring_suite_terrain3d_freshness as freshness
import authoring_suite_terrain3d_fmep_profile_k43 as k43
import authoring_suite_terrain3d_mass_grid_k42 as k42

REQUEST_SCHEMA = "EDF6_TERRAIN3D_K87_FMEP_PAINT_AUTHORING_REQUEST_V1"
RECEIPT_SCHEMA = "EDF6_TERRAIN3D_K87_FMEP_PAINT_AUTHORING_RECEIPT_V1"


class K87Error(ValueError):
    pass


def _write_exact(path: Path, data: bytes) -> None:
    # Resolve only the spelling to an absolute path. Path.resolve() would
    # follow a symlink/junction before this check and silently redirect the
    # output into a different authoring workspace.
    path = Path(os.path.abspath(path))
    if _has_symlink_component(path):
        raise K87Error(f"refusing redirected output path: {path}")
    if path.exists():
        if not path.is_file() or path.read_bytes() != data:
            raise K87Error(f"output already exists with different bytes: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".pending")
    if tmp.exists() or _has_symlink_component(tmp):
        raise K87Error(f"stale pending output exists: {tmp}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def compile_request(source_path: Path, asset_id: str, request_path: Path, output_path: Path) -> dict:
    source_path = source_path.resolve()
    request_path = request_path.resolve()
    # Keep the original output spelling so _write_exact can reject linked
    # ancestors and Windows junctions before any write.
    output_path = Path(os.path.abspath(output_path))
    source_sha256 = hashlib.sha256(source_path.read_bytes()).hexdigest()
    doc = bridge.load_source(source_path)  # includes exact publication freshness gates
    matches = [a for a in doc.get("assets", []) if str(a.get("asset_id", "")).casefold() == asset_id.casefold()]
    if len(matches) != 1:
        raise K87Error(f"target asset_id must resolve exactly once: {asset_id!r}")
    asset = matches[0]
    pub = asset.get("terrain3d_publication")
    if not isinstance(pub, dict) or pub.get("schema") != freshness.K22_SCHEMA:
        raise K87Error("target requires an exact K22 Terrain3D publication with palette/shader provenance")
    proof = freshness.validate_publications(doc, source_path)
    row = next((x for x in proof if x.get("asset_id") == asset.get("asset_id")), None)
    if not row or row.get("paint_source_status") != "PASS_RAW_PAINT_AND_PALETTE_SOURCE_ONLY":
        raise K87Error("target K22 Paint publication did not pass exact freshness/palette verification")

    try:
        request_bytes = request_path.read_bytes()
        request = json.loads(request_bytes.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise K87Error(f"cannot read request JSON: {exc}") from exc
    keys = {"schema", "region_x", "region_z", "cell_x", "cell_y", "width", "height",
            "origin_xz", "cell_size_xz", "calibration_ack", "bindings_template"}
    if not isinstance(request, dict) or set(request) != keys or request.get("schema") != REQUEST_SCHEMA:
        raise K87Error("request must use the exact K87 schema and fields")
    for key in ("region_x", "region_z", "cell_x", "cell_y", "width", "height"):
        if type(request[key]) is not int:
            raise K87Error(f"{key} must be an integer")
    if request["width"] <= 0 or request["height"] <= 0 or request["width"] > 4096 or request["height"] > 4096:
        raise K87Error("width/height must be 1..4096 cells")

    manifest_text = pub.get("paint_manifest_path")
    if not isinstance(manifest_text, str) or not manifest_text.strip():
        raise K87Error("K22 publication has no Paint manifest path")
    manifest_path = Path(manifest_text)
    if not manifest_path.is_absolute():
        manifest_path = (source_path.parent / manifest_path).resolve()
    result = k43.compile_verified_profile(
        manifest_path,
        region_x=request["region_x"], region_z=request["region_z"],
        cell_x=request["cell_x"], cell_y=request["cell_y"],
        width=request["width"], height=request["height"],
        template=request["bindings_template"], origin_xz=request["origin_xz"],
        cell_size_xz=request["cell_size_xz"], calibration_ack=request["calibration_ack"],
    )
    # K43 validates the bytes it sampled, but a source or request can change
    # after K22 preflight while K43 is still deriving the output. Recheck the
    # complete publication (including raw Control, Color, palette, geometry
    # and NAV pins) immediately before creating any new author-owned sidecar.
    if hashlib.sha256(source_path.read_bytes()).hexdigest() != source_sha256:
        raise K87Error("Map Source changed during Paint derivation; retry from a fresh publication")
    try:
        freshness.validate_publications(doc, source_path)
    except freshness.Terrain3DFreshnessError as exc:
        raise K87Error(f"K22 publication changed during Paint derivation: {exc}") from exc
    if request_path.read_bytes() != request_bytes:
        raise K87Error("K87 request changed during Paint derivation; retry with a fresh request")
    profile_bytes = (json.dumps(result["profile"], sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    _write_exact(output_path, profile_bytes)
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "status": "PASS_SOURCE_ONLY__EXPLICIT_BINDINGS_AND_UNVERIFIED_XZ_ACK",
        "source_map_sha256": source_sha256,
        "source_asset_id": asset["asset_id"],
        "source_paint_manifest_sha256": pub["paint_manifest_sha256"],
        "request_sha256": hashlib.sha256(request_bytes).hexdigest(),
        "output_profile": str(output_path),
        "output_profile_sha256": hashlib.sha256(profile_bytes).hexdigest(),
        "k43": result["receipt"],
        "next_step": "Bind this sidecar to a dedicated FMEP asset using PROJECTED_ARRAYS; FMEP geometry and EDF6 runtime remain separately qualified.",
    }
    return receipt


def compile_terrain3d_to_fmep(
    source_path: Path,
    asset_id: str,
    output_dir: Path,
    *,
    region_x: int = 0,
    region_z: int = 0,
    cell_x: int = 0,
    cell_y: int = 0,
    width: int | None = None,
    height: int | None = None,
    origin_xz: list[float] | None = None,
    cell_size_xz: list[float] | None = None,
    calibration_ack: str = k43.CALIBRATION_ACK,
    tile_mode: str = "repeat",
    array_overrides: dict | None = None,
    stem: str = "terrain_field",
    max_axis_cells: int = 1024,
    max_cells: int = 262144,
    all_regions: bool = False,
) -> dict:
    """One-step K22 Terrain3D -> full-region FMEP Paint sidecar + 4 DX10 DDS arrays."""
    source_path = Path(source_path).resolve()
    out_dir = Path(os.path.abspath(output_dir))
    if _has_symlink_component(out_dir):
        raise K87Error(f"refusing redirected FMEP output directory: {out_dir}")
    if not re.fullmatch(r"[a-z0-9_]{1,63}", stem):
        raise K87Error("invalid Field output stem")

    source_sha256 = hashlib.sha256(source_path.read_bytes()).hexdigest()
    doc = bridge.load_source(source_path, verify_derived=False)
    matches = [a for a in doc.get("assets", []) if str(a.get("asset_id", "")).casefold() == asset_id.casefold()]
    if len(matches) != 1:
        raise K87Error(f"target asset_id must resolve exactly once: {asset_id!r}")
    asset = matches[0]
    pub = asset.get("terrain3d_publication")
    if not isinstance(pub, dict) or pub.get("schema") != freshness.K22_SCHEMA:
        raise K87Error("target requires an exact K22 Terrain3D publication with palette/shader provenance")
    proof = freshness.validate_publications(doc, source_path, verify_derived=False)
    row = next((x for x in proof if x.get("asset_id") == asset.get("asset_id")), None)
    if not row or row.get("paint_source_status") != "PASS_RAW_PAINT_AND_PALETTE_SOURCE_ONLY":
        raise K87Error("target K22 Paint publication did not pass exact freshness/palette verification")

    manifest_text = pub.get("paint_manifest_path")
    if not isinstance(manifest_text, str) or not manifest_text.strip():
        raise K87Error("K22 publication has no Paint manifest path")
    manifest_path = Path(manifest_text)
    if not manifest_path.is_absolute():
        manifest_path = (source_path.parent / manifest_path).resolve()
    mpath, pdoc, _ = k23._load_verified_k22_archive(manifest_path)
    if all_regions:
        if (region_x, region_z, cell_x, cell_y) != (0, 0, 0, 0) or width is not None or height is not None:
            raise K87Error("all_regions excludes explicit region or cell windows")
        locations = {(r["region_x"], r["region_z"]) for r in pdoc["records"] if r["kind"] == "control"}
        region_x = min(x for x, _ in locations)
        region_z = min(z for _, z in locations)
        nx = max(x for x, _ in locations) - region_x + 1
        nz = max(z for _, z in locations) - region_z + 1
        if len(locations) != nx * nz:
            raise K87Error("all_regions requires a rectangular contiguous Terrain3D region set")
    crow = k23._region_row(pdoc, kind="control", region_x=region_x, region_z=region_z)
    cw, ch = int(crow["width"]), int(crow["height"])
    w = nx * cw - 1 if all_regions else (int(width) if width is not None else cw - 1)
    h = nz * ch - 1 if all_regions else (int(height) if height is not None else ch - 1)
    spacing = float(pdoc.get("vertex_spacing", 1.0))
    if not 0 < spacing <= 10000:
        raise K87Error("invalid Terrain3D vertex spacing")
    outer_edge = None
    if all_regions:
        # Native bake_mesh includes the far boundary at region_size, whereas
        # its control Image ends at region_size-1. Extend only the exterior
        # sample by edge replication; interior seams must come from neighbors.
        mesh = freshness._path(asset["source_mesh_path"], source_path)
        bounds = [[float("inf"), float("inf")], [-float("inf"), -float("inf")]]
        with mesh.open(encoding="utf-8") as stream:
            for line in stream:
                if line.startswith("v "):
                    _, x, _, z, *_ = line.split()
                    for i, value in enumerate((float(x), float(z))):
                        bounds[0][i] = min(bounds[0][i], value)
                        bounds[1][i] = max(bounds[1][i], value)
        starts = [region_x * cw * spacing, region_z * ch * spacing]
        limits = [w, h]
        for i in range(2):
            end = (bounds[1][i] - starts[i]) / spacing
            if abs(bounds[0][i] - starts[i]) > 1e-4 or min(abs(end - limits[i]), abs(end - limits[i] - 1)) > 1e-4:
                raise K87Error("published geometry does not match the Terrain3D control lattice")
            if end > limits[i] + 1e-4:
                limits[i] += 1
        outer_edge = (w, h)
        w, h = limits
    if not (1 <= w <= max_axis_cells and 1 <= h <= max_axis_cells and w*h <= max_cells
            and cell_x >= 0 and cell_y >= 0):
        raise K87Error("invalid or unbounded Terrain3D FMEP cell window")
    words, _ = k42.control_window(mpath, pdoc, region_x=region_x, region_z=region_z,
                                 cell_x=cell_x, cell_y=cell_y, width=w, height=h,
                                 allow_cross_region=all_regions, outer_edge=outer_edge)
    palette_ids_present = {int(p["id"]) for p in pdoc["palette"] if not p.get("empty")}
    active_ids: set[int] = set()
    for yy, row_words in enumerate(words):
        for xx, word in enumerate(row_words):
            dec = k21.decode_word(word)
            if dec["auto"] or dec["hole"] or dec["reserved4"] or dec["uv_scale3"] != 0 or dec["uv_rotation4"] != 0:
                raise K87Error("K22 Control contains unsupported AUTO/hole/UV transform at (%d,%d)" % (xx, yy))
            if dec["blend8"] != 255:
                active_ids.add(int(dec["base_id"]))
            if dec["blend8"] != 0:
                active_ids.add(int(dec["overlay_id"]))
    ordered_pids = sorted(active_ids)
    if not ordered_pids or not active_ids.issubset(palette_ids_present):
        raise K87Error(f"Control references missing palette IDs: {sorted(active_ids - palette_ids_present)}")
    if len(ordered_pids) < 2:
        raise K87Error("FMEP planar Paint requires at least 2 painted palette layers; use standard_pbr_static_v1 for single-material terrain")
    if len(ordered_pids) > 8:
        raise K87Error(f"Terrain3D->FMEP supports at most 8 global palette slices (got {len(ordered_pids)})")

    if origin_xz is None:
        ox = float(region_x * cw + cell_x) * spacing
        oz = float(region_z * ch + cell_y) * spacing
        origin_xz = [ox, oz]
    if cell_size_xz is None:
        cell_size_xz = [spacing, spacing]
    if all_regions and (origin_xz != [(region_x * cw) * spacing, (region_z * ch) * spacing]
                        or cell_size_xz != [spacing, spacing]):
        raise K87Error("all_regions requires the native source XZ lattice")

    # Palette cardinality is known before encoding; reject an invalid weight
    # grid first, without spending time producing or replacing large DDS files.
    val = {"color_slices": len(ordered_pids) + 1, "normal_slices": len(ordered_pids)}
    template = {
        "schema": k43.TEMPLATE_SCHEMA,
        "orientations": [
            {"id": "base", "euler_deg": [90.0, 0.0, 0.0], "scale_xyz": [20.0, 20.0, 20.0], "offset_uv": [0.0, 0.0]},
            {"id": "detail", "euler_deg": [90.0, 0.0, 0.0], "scale_xyz": [20.0, 20.0, 20.0], "offset_uv": [0.0, 0.0]},
        ],
        "bindings": [
            {
                "source_palette_id": pid,
                "id": f"layer_{i}_{pid}",
                "paint_mode": "planar",
                "correction": 6.0,
                "projections": [
                    {
                        "color_orientation": "base",
                        "detail_orientation": "detail",
                        "color_slice": i,
                        "detail_slice": len(ordered_pids),
                        "normal_slice": i,
                    }
                ],
            }
            for i, pid in enumerate(ordered_pids)
        ],
        "array_validation": {
            "color_slices": int(val["color_slices"]),
            "normal_slices": int(val["normal_slices"]),
        },
    }
    k43_res = k43.compile_verified_profile(
        manifest_path,
        region_x=region_x, region_z=region_z,
        cell_x=cell_x, cell_y=cell_y, width=w, height=h,
        template=template, origin_xz=origin_xz, cell_size_xz=cell_size_xz,
        calibration_ack=calibration_ack,
        max_axis_cells=max_axis_cells, max_cells=max_cells,
        allow_cross_region=all_regions, outer_edge=outer_edge,
    )
    paint_path = out_dir / f"{stem}_paint_v1.json"
    with tempfile.TemporaryDirectory(prefix="edf6-fmep-arrays-") as staged:
        array_res = fmep_arrays.compile_palette_to_field_arrays(
            manifest_path, Path(staged), palette_ids=ordered_pids, stem=stem,
            tile_mode=tile_mode, overrides=array_overrides,
        )
        if array_res["neutral_detail_slice"] != len(ordered_pids):
            raise K87Error("Field detail multiplier binding does not match the compiled array")
        array_paths = {role: out_dir / Path(path).name for role, path in array_res["files"].items()}
        arrays = {role: Path(path).read_bytes() for role, path in array_res["files"].items()}
        # Keep the generated profile bound to the exact publication and four
        # resource arrays. A subsequent republish cannot silently reuse it.
        profile = dict(k43_res["profile"])
        profile["terrain3d_source"] = {
            "asset_id": asset["asset_id"],
            "paint_manifest_sha256": pub["paint_manifest_sha256"],
            "compiler_revision": freshness.K87_FMEP_ARRAY_REVISION,
            "array_sha256": {role: hashlib.sha256(data).hexdigest() for role, data in arrays.items()},
        }
        paint_bytes = (json.dumps(profile, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        if hashlib.sha256(source_path.read_bytes()).hexdigest() != source_sha256:
            raise K87Error("Map Source changed during Terrain3D->FMEP derivation")
        freshness.validate_publications(doc, source_path, verify_derived=False)
        outputs = [(array_paths[role], data) for role, data in arrays.items()] + [(paint_path, paint_bytes)]
        for path, data in outputs:
            if _has_symlink_component(path) or (path.exists() and (not path.is_file() or path.read_bytes() != data)):
                raise K87Error(f"output already exists with different bytes or redirected: {path}")
            if path.with_name(path.name + ".pending").exists():
                raise K87Error(f"stale pending output exists: {path}")
        for path, data in outputs:
            _write_exact(path, data)
    return {
        "schema": RECEIPT_SCHEMA,
        "status": "PASS_TERRAIN3D_AUTO_FMEP_COMPILED",
        "source_map_sha256": source_sha256,
        "source_asset_id": asset["asset_id"],
        "source_paint_manifest_sha256": pub["paint_manifest_sha256"],
        "active_palette_ids": ordered_pids,
        "origin_xz": origin_xz,
        "cell_size_xz": cell_size_xz,
        "grid_cells": [w, h],
        "paint_profile_json": str(paint_path),
        "paint_profile_sha256": hashlib.sha256(paint_bytes).hexdigest(),
        "array_sha256": profile["terrain3d_source"]["array_sha256"],
        "projected_arrays": {role: str(path) for role, path in array_paths.items()},
        "k43": k43_res["receipt"],
    }


def propose_field_binding(source_path: Path, receipt: dict, stem: str, sgott: Path) -> dict:
    """Validate the exact existing Map Source with the derived Field inputs attached.

    The editor can apply the returned fields as a single scene-owned Undo/Redo
    action. The source export itself remains immutable until the editor saves.
    """
    source_path = Path(source_path).resolve()
    if receipt.get("schema") != RECEIPT_SCHEMA or receipt.get("status") != "PASS_TERRAIN3D_AUTO_FMEP_COMPILED":
        raise K87Error("Field binding requires a successful K87 auto-compile receipt")
    if hashlib.sha256(source_path.read_bytes()).hexdigest() != receipt["source_map_sha256"]:
        raise K87Error("Map Source changed before Field binding")
    doc = bridge.load_source(source_path, verify_derived=False)
    matches = [a for a in doc["assets"] if a["asset_id"] == receipt["source_asset_id"]]
    if len(matches) != 1:
        raise K87Error("Field binding receipt does not identify a unique source asset")
    target = matches[0]
    if any(target.get(key) for key in ("water", "water_surface_r51", "manual_lod", "destructible", "material_bindings",
                                       "albedo_path", "normal_path", "packed_path", "occlusion_path", "dirt_path")):
        raise K87Error("Field binding would replace existing authored material or advanced inputs")
    sgott = Path(sgott)
    if not sgott.is_absolute():
        sgott = source_path.parent / sgott
    if not sgott.exists():
        raise K87Error("Field binding requires the configured SGOTT entrypoint/package")
    fields = {
        "material_mode": "none",
        "experimental_fmep": True,
        "fmep_stem": stem,
        "fmep_material_profile": "engine_resident_planar_paint_v1",
        "fmep_resource_mode": "PROJECTED_ARRAYS",
        "fmep_paint_profile_json": receipt["paint_profile_json"],
        "fmep_projected_arrays": {role + "_array": path for role, path in receipt["projected_arrays"].items()},
    }
    project = doc["project"]
    flags = {"allow_experimental_fmep": True, "fmep_sgott_path": str(sgott.resolve())}
    # Keep an explicit offline-only choice. A new Field+Static map uses the
    # already existing opt-in for offline Mission/Bundle adoption.
    if project.get("allow_mixed_fmep_offline"):
        flags["allow_mixed_fmep_offline"] = True
    elif len(doc["assets"]) > 1:
        flags["allow_mixed_fmep_bundle"] = True
    target.pop("fmep_resource_rab", None)
    target.update(fields)
    project.update(flags)
    bridge.validate_source(doc)
    freshness.validate_publications(doc, source_path)
    if hashlib.sha256(source_path.read_bytes()).hexdigest() != receipt["source_map_sha256"]:
        raise K87Error("Map Source changed during Field binding validation")
    return {"asset": fields, "project": flags}


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "auto-compile":
        ap = argparse.ArgumentParser(prog="k87 auto-compile")
        ap.add_argument("subcmd")
        ap.add_argument("source", type=Path)
        ap.add_argument("asset_id")
        ap.add_argument("output_dir", type=Path)
        ap.add_argument("--all-regions", action="store_true")
        ap.add_argument("--region-x", type=int, default=0)
        ap.add_argument("--region-z", type=int, default=0)
        ap.add_argument("--x", type=int, default=0)
        ap.add_argument("--y", type=int, default=0)
        ap.add_argument("--width", type=int)
        ap.add_argument("--height", type=int)
        ap.add_argument("--stem", type=str, default="terrain_field")
        ap.add_argument("--tile-mode", choices=("repeat", "bilinear"), default="repeat")
        ap.add_argument("--receipt", type=Path)
        ap.add_argument("--binding-sgott", type=Path, help="Validate an editor Field binding with this configured SGOTT path")
        args = ap.parse_args()
        try:
            rep = compile_terrain3d_to_fmep(
                args.source, args.asset_id, args.output_dir,
                region_x=args.region_x, region_z=args.region_z,
                cell_x=args.x, cell_y=args.y, width=args.width, height=args.height,
                stem=args.stem, tile_mode=args.tile_mode, all_regions=args.all_regions,
            )
            if args.binding_sgott:
                rep["field_binding"] = propose_field_binding(args.source, rep, args.stem, args.binding_sgott)
            data = (json.dumps(rep, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            if args.receipt:
                _write_exact(args.receipt, data)
            print(data.decode("utf-8"), end="")
            return 0
        except (OSError, ValueError, TypeError, KeyError) as exc:
            ap.exit(2, "BLOCKED K87: " + str(exc) + "\n")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path)
    ap.add_argument("asset_id")
    ap.add_argument("request", type=Path)
    ap.add_argument("output_profile", type=Path)
    ap.add_argument("--receipt", type=Path)
    args = ap.parse_args()
    try:
        receipt = compile_request(args.source, args.asset_id, args.request, args.output_profile)
        data = (json.dumps(receipt, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        if args.receipt:
            _write_exact(args.receipt, data)
        print(data.decode("utf-8"), end="")
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        ap.exit(2, "BLOCKED K87: " + str(exc) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
