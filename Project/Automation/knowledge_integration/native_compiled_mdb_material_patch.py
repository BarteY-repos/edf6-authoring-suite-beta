#!/usr/bin/env python3
"""NAT-12: SHA-bound native EDF6 MDB NoAO material-scalar edit on R82.

Only the existing roughness/metallic float32 value of an existing material
parameter may change. Reuses NAT-11's sealed family/V3 publisher; this is not
a texture replacement, shader conversion or game-verified material editor.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import struct
import sys

from native_compiled_map_export import ExportError
from native_compiled_mdb_uv_patch import _package_mdb_patch


SCHEMA = "EDF6_NAT12_SOURCE_LOST_MDB_MATERIAL_SCALAR_PACKAGE_V1"
SCALAR_PARAMETERS = frozenset(("metallic", "roughness"))


def _patch_material_scalar_lane(raw: bytes, parameter_name: str,
                                value: float) -> tuple[bytes, int]:
    """Patch one 4-byte native material value without reserializing the MDB."""
    from mdb_tool import MDBModel

    model = MDBModel(raw)
    if (model.version != 32 or model.material_count != 1 or
            len(model.objects) != 1 or len(model.objects[0]["meshes"]) != 1 or
            model.objects[0]["meshes"][0]["material_index"] != 0 or
            model.materials[0]["shader_name"] != "snd_Map_Object_NoAO"):
        raise ExportError("R82 material edit requires the verified one-material NoAO MDB v32")
    if parameter_name not in SCALAR_PARAMETERS:
        raise ExportError("only existing NoAO roughness/metallic scalars are writable")
    parameters = model.materials[0]["parameters"]
    matching = [(i, p) for i, p in enumerate(parameters)
                if p["name"] == parameter_name]
    if len(matching) != 1 or matching[0][1]["type"] != 0 or matching[0][1]["comp_count"] != 1:
        raise ExportError("missing, ambiguous or unsupported typed material scalar")

    # The native material table stores a 32-byte record with a material-entry-
    # relative parameter-array pointer at +12; each parameter is 32 bytes and
    # starts with six raw float32 slots. Preserve the other five slots and all
    # opaque type/name/padding bytes exactly.
    mat_at = model.material_offset
    params_relative = struct.unpack_from("<I", raw, mat_at + 12)[0]
    params_count = struct.unpack_from("<I", raw, mat_at + 16)[0]
    param_index = matching[0][0]
    byte_at = mat_at + params_relative + param_index * 32
    if (params_count != len(parameters) or params_relative == 0 or
            byte_at % 4 or byte_at < mat_at + 32 or byte_at + 32 > len(raw) or
            struct.unpack_from("<f", raw, byte_at)[0] != matching[0][1]["values"][0]):
        raise ExportError("native MDB material parameter offsets do not match the reader")
    patch = struct.pack("<f", value)
    out = raw[:byte_at] + patch + raw[byte_at + 4:]
    if (len(out) != len(raw) or
            out[:byte_at] != raw[:byte_at] or out[byte_at + 4:] != raw[byte_at + 4:]):
        raise ExportError("material scalar edit touched an unrelated byte")
    reparsed = MDBModel(out)
    after = reparsed.materials[0]["parameters"][param_index]
    if after["name"] != parameter_name or after["values"][0] != struct.unpack("<f", patch)[0]:
        raise ExportError("edited scalar did not survive independent native MDB reparse")
    return out, byte_at


def package_material_scalar_edit(source: Path, receipt_path: Path, output_dir: Path,
                                 model_name: str, parameter_name: str, value: float,
                                 *, allow_shared_resource_edit: bool = False,
                                 dry_run: bool = False) -> dict:
    """Produce one new source-bound five-file family, V3 and receipt."""
    if (parameter_name not in SCALAR_PARAMETERS or type(value) not in (int, float) or
            not math.isfinite(value) or not 0.0 <= value <= 1.0):
        raise ExportError("only bounded [0,1] NoAO roughness/metallic scalars are supported")
    value32 = struct.unpack("<f", struct.pack("<f", float(value)))[0]
    if not math.isfinite(value32):
        raise ExportError("material value is not representable as finite float32")
    return _package_mdb_patch(
        source, receipt_path, output_dir, model_name,
        patch_raw=lambda raw: _patch_material_scalar_lane(raw, parameter_name, value32),
        schema=SCHEMA, status="BOUNDED_MDB_MATERIAL_SCALAR_OFFLINE_NOT_GAME_QUALIFIED",
        operation="material_scalar_edit", offset_field="modified_raw_mdb_material_scalar_offset",
        details={"material_index": 0, "parameter_name": parameter_name,
                 "value_float32": value32, "texture_modified": False},
        allow_shared_resource_edit=allow_shared_resource_edit, dry_run=dry_run)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", required=True, type=Path)
    ap.add_argument("--receipt", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--mdb", required=True)
    ap.add_argument("--parameter", choices=sorted(SCALAR_PARAMETERS), required=True)
    ap.add_argument("--value", type=float, required=True)
    ap.add_argument("--allow-shared-resource-edit", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        report = package_material_scalar_edit(
            args.compiled_dir, args.receipt, args.output_dir, args.mdb,
            args.parameter, args.value,
            allow_shared_resource_edit=args.allow_shared_resource_edit,
            dry_run=args.dry_run)
    except (ExportError, ValueError, OSError, IndexError, KeyError, struct.error) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
