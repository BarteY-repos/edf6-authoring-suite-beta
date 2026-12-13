#!/usr/bin/env python3
"""NAT-12.4: source-bound, lossless-size pair replacement of classic R82 DDS HD+LOD.

This is strictly a byte-bounded texture-resource substitution, not a painter,
image encoder, geometry/collision writer, arbitrary EDF6 asset writer or game test.
The source R82 HD and LOD have independently authored texels: never derive LOD
from the HD mip tail. The caller supplies both replacement DDS binaries.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from native_compiled_map_export import ExportError
from native_compiled_only_fixture import _no_link, _validate_name
from native_compiled_mdb_uv_patch import (
    MAX_RAB_BYTES, _sha, _verified_r82_rab_context, _publish_rab_replacement,
)


SCHEMA = "EDF6_NAT12_SOURCE_LOST_RAB_DDS_PAIR_PACKAGE_V1"
STATUS = "BOUNDED_R82_CLASSIC_DXT1_DDS_HD_LOD_ONLY_OFFLINE_NOT_GAME_QUALIFIED"
MAX_DDS_BYTES = 4 * 1024 * 1024
ALLOWED_HD = frozenset({
    "fi_surface01-df.dds", "fi_surface01-nm.dds", "fi_surface01-msk.dds"
})


def _read_verified_dds(path: Path, expected: bytes, role: str) -> tuple[bytes, dict]:
    from map_author_compiler import _dds_mip_layout

    _no_link(path, f"replacement DDS {role}")
    if (not path.is_file() or path.stat().st_size > MAX_DDS_BYTES or
            path.stat().st_size != len(expected)):
        raise ExportError(f"{role} DDS must exist and match the original DDS size")
    raw = path.read_bytes()
    if len(raw) != len(expected) or raw[:128] != expected[:128]:
        raise ExportError(f"{role} DDS header or byte count differs from source")
    try:
        layout = _dds_mip_layout(raw)
        previous = _dds_mip_layout(expected)
    except ValueError as exc:
        raise ExportError(f"unsupported {role} DDS layout: {exc}") from exc
    if layout != previous or layout["fourcc"] != b"DXT1":
        raise ExportError(f"{role} must preserve the original classic DXT1 mip chain")
    if role == "HD" and (layout["width"], layout["height"], layout["mips"]) != (2048, 2048, 12):
        raise ExportError("R82 HD DDS dimensional contract changed")
    if role == "LOD" and (layout["width"], layout["height"], layout["mips"]) != (128, 128, 8):
        raise ExportError("R82 LOD DDS dimensional contract changed")
    return raw, layout


def package_dds_pair_replace(source: Path, receipt_path: Path, output_dir: Path,
                             resource_name: str, replacement_hd_path: Path,
                             replacement_lod_path: Path, *,
                             allow_shared_resource_edit: bool = False,
                             dry_run: bool = False) -> dict:
    """Publish a new five-file R82 + canonical V3, preserving 10 unrelated RAB blobs."""
    from cmpl_tool import decompress, compress_exact
    from mdb_tool import MDBModel
    from rab_tool import parse_ssa_bytes, build_ssa

    if not isinstance(resource_name, str):
        raise ExportError("explicit DDS HD resource name required")
    _validate_name(resource_name)
    if resource_name not in ALLOWED_HD:
        raise ExportError("not a verified R82 HD DDS resource")
    if type(allow_shared_resource_edit) is not bool:
        raise ExportError("invalid shared-resource acknowledgment")
    if replacement_hd_path == replacement_lod_path:
        raise ExportError("HD and LOD require distinct explicit replacement files")
    for label, path in (("HD replacement", replacement_hd_path),
                        ("LOD replacement", replacement_lod_path)):
        _no_link(path, label)
        if (path.resolve() == receipt_path.resolve() or
                path.resolve().is_relative_to(output_dir.resolve())):
            raise ExportError(f"{label} overlaps source receipt or output destination")
    (original_files, mac, mad, rab, placements, rab_bytes, parsed) = (
        _verified_r82_rab_context(source, receipt_path, output_dir))
    lod_name = resource_name[:-4] + ".lod.dds"
    by_name = {e["name"].casefold(): i for i, e in enumerate(parsed["entries"])}
    if len(by_name) != len(parsed["entries"]):
        raise ExportError("R82 contains casefold-ambiguous native resources")
    if resource_name.casefold() not in by_name or lod_name.casefold() not in by_name:
        raise ExportError("source RAB has no complete HD/LOD pair")
    hd_idx, lod_idx = by_name[resource_name.casefold()], by_name[lod_name.casefold()]
    hd_entry, lod_entry = parsed["entries"][hd_idx], parsed["entries"][lod_idx]
    if (hd_entry["name"] != resource_name or lod_entry["name"] != lod_name or
            (hd_entry["tidx"], hd_entry["hd"]) != (1, 1) or
            (lod_entry["tidx"], lod_entry["hd"]) != (0, 0) or
            any(e["blob"][:4] != b"CMPL" for e in (hd_entry, lod_entry))):
        raise ExportError("unverified source SSA DDS roles, type indices or CMPL payloads")
    original_hd, original_lod = (decompress(hd_entry["blob"]),
                                  decompress(lod_entry["blob"]))
    new_hd, hd_layout = _read_verified_dds(replacement_hd_path, original_hd, "HD")
    new_lod, lod_layout = _read_verified_dds(replacement_lod_path, original_lod, "LOD")
    changed = (new_hd != original_hd, new_lod != original_lod)
    if changed[0] != changed[1]:
        raise ExportError("both HD and LOD must change together, or both remain no-op")

    # Derive impacted placements from all *native MDB texture tables*, not from
    # filename assumptions or a separate, lossy owner database.
    model_uses: dict[str, bool] = {}
    for entry in parsed["entries"]:
        if entry["name"].lower().endswith(".mdb"):
            model = MDBModel(decompress(entry["blob"]))
            referenced = [tex["filename"].casefold() for tex in model.textures]
            model_uses[entry["name"].casefold()] = resource_name.casefold() in referenced
    affected = [i for i, placement in enumerate(placements)
                if model_uses.get(Path(placement["asset_name"]).with_suffix(".mdb").name.casefold())]
    if not affected:
        raise ExportError("DDS is not owned by a source-bound R82 model")
    if len(affected) > 1 and not allow_shared_resource_edit:
        raise ExportError("shared resource edit requires explicit acknowledgment")

    updated = [dict(entry) for entry in parsed["entries"]]
    if changed[0]:
        for idx, raw in ((hd_idx, new_hd), (lod_idx, new_lod)):
            payload = compress_exact(raw)
            if decompress(payload) != raw:
                raise ExportError("DDS CMPL round-trip lost texture bytes")
            updated[idx]["blob"] = payload
    edited_rab = build_ssa(updated, parsed["ver"], parsed["types"], preserve_order=True)
    reparsed = parse_ssa_bytes(edited_rab)
    meta = lambda p: [(e["name"], e["tidx"], e["hd"], e["ft"], e["z"])
                      for e in p["entries"]]
    if (len(edited_rab) > MAX_RAB_BYTES or
            reparsed["types"] != parsed["types"] or reparsed["ver"] != parsed["ver"] or
            meta(reparsed) != meta(parsed) or
            any(reparsed["entries"][i]["blob"] != entry["blob"]
                for i, entry in enumerate(parsed["entries"])
                if i not in (hd_idx, lod_idx)) or
            (not changed[0] and edited_rab != rab_bytes) or
            (changed[0] and edited_rab == rab_bytes)):
        raise ExportError("RAB rebuilt with changed unrelated resource or invalid no-op")
    for idx, expected in ((hd_idx, new_hd), (lod_idx, new_lod)):
        if decompress(reparsed["entries"][idx]["blob"]) != expected:
            raise ExportError("published DDS did not survive SSA/CMPL independent reparse")

    return _publish_rab_replacement(
        source, receipt_path, output_dir, original_files, mac, mad, rab,
        placements, edited_rab, schema=SCHEMA, status=STATUS,
        operation="dds_hd_lod_pair_replace", affected_indices=affected,
        fields={
            "resource_name": resource_name, "lod_resource_name": lod_name,
            "original_hd_sha256": _sha(original_hd), "replacement_hd_sha256": _sha(new_hd),
            "original_lod_sha256": _sha(original_lod), "replacement_lod_sha256": _sha(new_lod),
            "hd_dimensions": [hd_layout["width"], hd_layout["height"]],
            "lod_dimensions": [lod_layout["width"], lod_layout["height"]],
            "hd_mip_count": hd_layout["mips"], "lod_mip_count": lod_layout["mips"],
            "dds_fourcc": "DXT1", "source_ssa_entry_indices": [hd_idx, lod_idx],
            "changed_ssa_resource_count": 2 if changed[0] else 0,
            "explicit_independent_lod_required": True, "source_mdb_count": len(model_uses),
        }, dry_run=dry_run)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", required=True, type=Path)
    ap.add_argument("--receipt", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--dds", required=True)
    ap.add_argument("--hd-file", required=True, type=Path)
    ap.add_argument("--lod-file", required=True, type=Path)
    ap.add_argument("--allow-shared-resource-edit", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        result = package_dds_pair_replace(
            args.compiled_dir, args.receipt, args.output_dir, args.dds,
            args.hd_file, args.lod_file,
            allow_shared_resource_edit=args.allow_shared_resource_edit,
            dry_run=args.dry_run)
    except (ExportError, ValueError, OSError, IndexError, KeyError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)}),
              file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
