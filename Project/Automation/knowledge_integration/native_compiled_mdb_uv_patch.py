#!/usr/bin/env python3
"""NAT-11 bounded source-lost EDF6 MDB TEXCOORD lane -> new R82/V3 package.

Only changes float32x2 UV bytes in one already-existing, SHA-pinned authored
R82 model. This is not a vertex-position, collision, geometry-topology,
texture-paint, arbitrary-retail or game-qualified writer. The private packaging
core also serves NAT-12's separately guarded material-scalar edit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import sys
import tempfile
from typing import Callable

from build_nat093_v3_source_sidecar import build_v3_from_existing_readers
from native_compiled_map_export import ExportError, _source_inventory
from native_compiled_only_fixture import _no_link, _validate_name
from native_mac_transform_patch import _parse_mac_mapb
from native_scene_structural_package import _publish_new_directory


SCHEMA = "EDF6_NAT11_SOURCE_LOST_MDB_UV_PACKAGE_V1"
MAX_RAB_BYTES = 64 * 1024 * 1024
R82_EXACT_FILES = {
    "IG_FLOATINGISLANDS01.MAC": "91999829f1769843c928720070d066c20a38c7d288dfac68204f840c473be642",
    "IG_FLOATINGISLANDS01.MAD": "e8c5f928f52a910b8bd68ad11114886d013ccd2ddbff628caf6aacb92cdf49ea",
    "IG_FLOATINGISLANDS01.RAB": "e928e2ff84ff6ae31f3d5ef638c98c1f691fb99b3ede9269824be44b95551250",
    "IG_FLOATINGISLANDS01_FINE.MAE": "64d3de8c467cc52e2a30bb6946d49d3bcc2454ae6d1fb93d0dfa82dfee31a1f8",
    "IG_FLOATINGISLANDS01_FINE.RAB": "f881ae89fbc0fd2a3649220cefb48f70b99c92d86cb7d542f605c1f50e0df675",
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _patch_uv_lane(raw: bytes, vertex_index: int, u: float, v: float) -> tuple[bytes, int]:
    """Keep original v32 MDB byte layout; allow only one existing UV lane."""
    from mdb_tool import MDBModel

    model = MDBModel(raw)
    if (model.version != 32 or len(model.objects) != 1 or
            len(model.objects[0]["meshes"]) != 1 or
            len(model.materials) != 1 or
            model.materials[0]["shader_name"] != "snd_Map_Object_NoAO"):
        raise ExportError("R82 UV patch only supports the verified one-mesh NoAO EDF6 v32 model")
    mesh = model.objects[0]["meshes"][0]
    uv = [d for d in mesh["declarations"] if d["semantic_name"] == "TEXCOORD"]
    if (len(uv) != 1 or uv[0]["format"] != 12 or uv[0]["width"] != 8 or
            uv[0]["stream"] != 0 or mesh["stride"] != 60 or
            uv[0]["byte_offset"] != 32 or mesh["topology"] != 0 or
            len(mesh["vertex_data"]) != mesh["vertex_count"] * mesh["stride"] or
            not 0 <= vertex_index < mesh["vertex_count"]):
        raise ExportError("unverified MDB UV declaration, stride, topology or vertex index")
    # Object[0] -> ObjectInfo[0] -> vertex buffer, all links relative to
    # their owning table entries. This is the *original* buffer, not a rebuilt
    # mesh with changed declarations or potentially misplaced unknown bytes.
    obj_at = model.object_offset
    mesh_at = obj_at + struct.unpack_from("<I", raw, obj_at + 12)[0]
    vertex_at = mesh_at + struct.unpack_from("<I", raw, mesh_at + 28)[0]
    byte_at = vertex_at + vertex_index * mesh["stride"] + uv[0]["byte_offset"]
    if (vertex_at % 16 or byte_at < 0 or byte_at + 8 > len(raw) or
            raw[vertex_at:vertex_at + len(mesh["vertex_data"])] != mesh["vertex_data"]):
        raise ExportError("MDB native vertex-buffer alignment or bounds mismatch")
    patch = struct.pack("<2f", u, v)
    out = raw[:byte_at] + patch + raw[byte_at + 8:]
    if len(out) != len(raw) or any(
            before != after for i, (before, after) in enumerate(zip(raw, out))
            if not byte_at <= i < byte_at + 8):
        raise ExportError("MDB patch touched a forbidden byte")
    check = MDBModel(out).objects[0]["meshes"][0]["vertex_data"]
    start = vertex_index * mesh["stride"] + uv[0]["byte_offset"]
    if check[start:start + 8] != patch:
        raise ExportError("patched MDB UV did not survive independent reparse")
    return out, byte_at


# Public compatibility API kept from main's B4 backport (tests_r2/test_k103).
MdbUvPatchError = ExportError


def patch_mdb_uv_lane(raw: bytes, vertex_index: int, u: float, v: float, *,
                      backend_root: Path | None = None) -> tuple[bytes, int]:
    """Patch one existing UV lane in memory; same guards as package_uv_edit."""
    del backend_root
    if any(not math.isfinite(x) or abs(x) > 64.0 for x in (u, v)):
        raise MdbUvPatchError("UV must contain finite bounded floats")
    return _patch_uv_lane(raw, vertex_index, u, v)


def package_uv_edit(source: Path, receipt_path: Path, output_dir: Path,
                    model_name: str, vertex_index: int, uv: tuple[float, float],
                    *, allow_shared_resource_edit: bool = False,
                    dry_run: bool = False) -> dict:
    """Create an atomic, new five-file source-bound R82 UV package and V3."""
    if type(vertex_index) is not int:
        raise ExportError("invalid vertex index")
    if (not isinstance(uv, (list, tuple)) or len(uv) != 2 or
            any(type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 64
                for x in uv)):
        raise ExportError("UV must contain two bounded finite floats")
    u, v = (float(uv[0]), float(uv[1]))
    if not all(math.isfinite(x) for x in struct.unpack("<2f", struct.pack("<2f", u, v))):
        raise ExportError("UV cannot be represented as finite float32")
    return _package_mdb_patch(
        source, receipt_path, output_dir, model_name,
        patch_raw=lambda raw: _patch_uv_lane(raw, vertex_index, u, v),
        schema=SCHEMA, status="BOUNDED_MDB_UV_ONLY_OFFLINE_NOT_GAME_QUALIFIED",
        operation="uv_lane_edit", offset_field="modified_raw_mdb_uv_offset",
        details={"vertex_index": vertex_index,
                 "uv_float32": list(struct.unpack("<2f", struct.pack("<2f", u, v)))},
        allow_shared_resource_edit=allow_shared_resource_edit, dry_run=dry_run)


def _package_mdb_patch(source: Path, receipt_path: Path, output_dir: Path,
                       model_name: str, *, patch_raw: Callable[[bytes], tuple[bytes, int]],
                       schema: str, status: str, operation: str, offset_field: str,
                       details: dict, allow_shared_resource_edit: bool = False,
                       dry_run: bool = False) -> dict:
    """Shared sealed R82 transaction; the caller owns a strictly typed patcher.

    No arbitrary raw offsets or unrestricted edit are accepted from the CLI.
    Source checks, RAB invariants, V3 and atomic no-clobber publish are common
    between UV and material scalar mutations, not duplicated implementations.
    """
    from cmpl_tool import decompress, compress_exact
    from rab_tool import parse_ssa_bytes, build_ssa
    for label, path in (("source R82 family", source), ("R82 receipt", receipt_path),
                        ("new package destination", output_dir)):
        _no_link(path, label)
    if (output_dir.exists() or not output_dir.parent.is_dir() or
            not isinstance(model_name, str)):
        raise ExportError("package destination must be new; explicit MDB name required")
    _validate_name(model_name)
    if Path(model_name).suffix.lower() != ".mdb":
        raise ExportError("target must be a previously bound native MDB name")
    if type(allow_shared_resource_edit) is not bool:
        raise ExportError("invalid shared-resource acknowledgment")
    original_files, mac, mad, rab, placements, rab_bytes, parsed = _verified_r82_rab_context(
        source, receipt_path, output_dir)
    owners = [i for i, p in enumerate(placements)
              if Path(p["asset_name"]).with_suffix(".mdb").name.casefold() == model_name.casefold()]
    if not owners or (len(owners) > 1 and not allow_shared_resource_edit):
        raise ExportError("MDB must be source-bound; shared resource edit requires explicit acknowledgment")
    matches = [i for i, e in enumerate(parsed["entries"])
               if e["name"].casefold() == model_name.casefold()]
    if len(matches) != 1:
        raise ExportError("target MDB RAB entry missing or ambiguous")
    idx = matches[0]
    entry = parsed["entries"][idx]
    if entry["blob"][:4] != b"CMPL":
        raise ExportError("unverified MDB compression; expected CMPL")
    original_mdb = decompress(entry["blob"])
    edited_mdb, raw_byte_offset = patch_raw(original_mdb)
    replacement = compress_exact(edited_mdb)
    if decompress(replacement) != edited_mdb:
        raise ExportError("CMPL round-trip lost edited native MDB bytes")
    updated = [dict(e) for e in parsed["entries"]]
    updated[idx]["blob"] = entry["blob"] if edited_mdb == original_mdb else replacement
    edited_rab = build_ssa(updated, parsed["ver"], parsed["types"], preserve_order=True)
    reparsed = parse_ssa_bytes(edited_rab)
    if (len(edited_rab) > MAX_RAB_BYTES or
            reparsed["types"] != parsed["types"] or reparsed["ver"] != parsed["ver"] or
            [(e["name"], e["tidx"], e["hd"], e["ft"], e["z"])
             for e in reparsed["entries"]] !=
            [(e["name"], e["tidx"], e["hd"], e["ft"], e["z"])
             for e in parsed["entries"]] or
            [e["blob"] for i, e in enumerate(reparsed["entries"]) if i != idx] !=
            [e["blob"] for i, e in enumerate(parsed["entries"]) if i != idx]):
        raise ExportError("RAB rewrite changed an unrelated native resource")
    if (edited_mdb == original_mdb and edited_rab != rab_bytes) or (
            edited_mdb != original_mdb and edited_rab == rab_bytes):
        raise ExportError("native RAB no-op/change check failed")

    return _publish_rab_replacement(
        source, receipt_path, output_dir, original_files, mac, mad, rab, placements,
        edited_rab, schema=schema, status=status, operation=operation,
        affected_indices=owners,
        fields={"model_name": entry["name"], **details,
                "original_mdb_sha256": _sha(original_mdb),
                "edited_mdb_sha256": _sha(edited_mdb),
                offset_field: raw_byte_offset},
        dry_run=dry_run)


def _verified_r82_rab_context(source: Path, receipt_path: Path, output_dir: Path):
    """Sealed original source/receipt, placement graph and exact RAB no-op."""
    from rab_tool import parse_ssa_bytes, build_ssa

    for label, path in (("source R82 family", source), ("R82 receipt", receipt_path),
                        ("new package destination", output_dir)):
        _no_link(path, label)
    if output_dir.exists() or not output_dir.parent.is_dir():
        raise ExportError("package destination must be new")
    receipt, original_files, mac_name = _source_inventory(source, receipt_path)
    provenance = receipt.get("provenance")
    if (not isinstance(provenance, dict) or
            provenance.get("mode") != "AUTHORED_R82_REPORT_BOUND" or
            {name: info["sha256"] for name, info in original_files.items()} != R82_EXACT_FILES):
        raise ExportError("only the original five-file receipt-bound authored R82 is supported")
    source_real, dest_real = source.resolve(), output_dir.resolve()
    if (source_real == dest_real or source_real.is_relative_to(dest_real) or
            dest_real.is_relative_to(source_real) or
            dest_real == receipt_path.resolve() or
            dest_real.is_relative_to(receipt_path.resolve())):
        raise ExportError("native output cannot overlap immutable inputs")
    mac = source / mac_name
    mad = source / Path(mac_name).with_suffix(".MAD").name
    rab = source / Path(mac_name).with_suffix(".RAB").name
    if not mad.is_file() or not rab.is_file() or rab.stat().st_size > MAX_RAB_BYTES:
        raise ExportError("missing/excessive primary native MAD/RAB")
    placements = _parse_mac_mapb(mac.read_bytes())[2]
    rab_bytes = rab.read_bytes()
    parsed = parse_ssa_bytes(rab_bytes)
    if build_ssa(parsed["entries"], parsed["ver"], parsed["types"], preserve_order=True) != rab_bytes:
        raise ExportError("native RAB no-op is not byte-identical; refuse mutable rebuild")
    return original_files, mac, mad, rab, placements, rab_bytes, parsed


def _publish_rab_replacement(source: Path, receipt_path: Path, output_dir: Path,
                             original_files: dict, mac: Path, mad: Path, rab: Path,
                             placements: list, edited_rab: bytes, *,
                             schema: str, status: str, operation: str,
                             affected_indices: list[int], fields: dict,
                             dry_run: bool = False) -> dict:
    """Existing atomic five-file+canonical V3 publisher for bounded RAB edits."""
    stage = Path(tempfile.mkdtemp(prefix="nat_rab_patch_pending_", dir=output_dir.parent))
    try:
        compiled = stage / "compiled_native_family"
        compiled.mkdir()
        for name in original_files:
            shutil.copy2(source / name, compiled / name)
        (compiled / rab.name).write_bytes(edited_rab)
        # Reuse the source-bound V3 reader with its exact changed RAB digest;
        # no separate scene importer or ownership database is created.
        v3 = build_v3_from_existing_readers(
            compiled / mac.name, compiled / mad.name, compiled / rab.name,
            "UNVERIFIED_USER_SUPPLIED")
        if v3["binding_count"] != len(placements):
            raise ExportError("native MDB edit changed placement bindings")
        v3_bytes = json.dumps(v3, ensure_ascii=False, separators=(",", ":")).encode()
        (stage / "native_source_bindings_v3.json").write_bytes(v3_bytes)
        result = {
            "schema": schema,
            "status": status,
            "operation": operation,
            **fields,
            "original_rab_sha256": _sha(rab.read_bytes()),
            "edited_rab_sha256": _sha(edited_rab),
            "source_mac_sha256": original_files[mac.name]["sha256"],
            "v3_sha256": _sha(v3_bytes),
            "affected_source_indices": affected_indices,
            "affected_record_ids": [v3["bindings"][i]["record_id"] for i in affected_indices],
            "shared_resource_edit": len(affected_indices) > 1,
            "unchanged_native_companions": sorted(n for n in original_files if n != rab.name),
            "placement_count": len(placements),
            "source_receipt_sha256": _sha(receipt_path.read_bytes()),
            "dry_run": dry_run,
            "retail_verified": False,
            "edf6_game_qualified": False,
            "collision_modified": False,
        }
        (stage / "package_receipt.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
        if dry_run:
            return {**result, "published": False}
        if output_dir.exists():
            raise ExportError("package destination was claimed before publication")
        _publish_new_directory(stage, output_dir)
        return {**result, "published": True}
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", required=True, type=Path)
    ap.add_argument("--receipt", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--mdb", required=True)
    ap.add_argument("--vertex-index", required=True, type=int)
    ap.add_argument("--uv", nargs=2, required=True, type=float, metavar=("U", "V"))
    ap.add_argument("--allow-shared-resource-edit", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        report = package_uv_edit(args.compiled_dir, args.receipt, args.output_dir,
                                 args.mdb, args.vertex_index, args.uv,
                                 allow_shared_resource_edit=args.allow_shared_resource_edit,
                                 dry_run=args.dry_run)
    except (ExportError, ValueError, OSError, IndexError, KeyError, struct.error) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)}),
              file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

