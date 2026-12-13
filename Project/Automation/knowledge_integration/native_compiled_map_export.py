#!/usr/bin/env python3
"""Export a source-bound compiled map family using the existing K8 MAC writer.

This is an orchestration layer, not an EDF6 binary encoder.  Its input is a
closed NAT-09 compiled-only directory and the exact NAT-09 receipt; the optional
K8 document is produced by the existing Godot editor.  Unedited companion
resources are copied byte-for-byte to a new directory.  Native structural,
mesh, material and Field changes are intentionally not accepted here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from native_compiled_only_fixture import (
    BINARIES, MAX_FILE_BYTES, SCHEMA as INPUT_SCHEMA, SHA256_RE,
    FixtureError, _file_info, _no_link, _validate_name,
)
from native_mac_transform_patch import (
    MAX_MAC_SIZE, PatchError, _parse_mac_mapb, apply_patch,
)


SCHEMA = "EDF6_NAT10_COMPILED_MAP_EXPORT_V1"
MAX_RECEIPT_BYTES = 16 * 1024 * 1024
MAX_PATCH_BYTES = 32 * 1024 * 1024


class ExportError(ValueError):
    pass


def _json_file(path: Path, limit: int, label: str) -> dict:
    _no_link(path, label)
    if not path.is_file() or path.stat().st_size > limit:
        raise ExportError(f"missing or excessive {label}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, ValueError) as exc:
        raise ExportError(f"invalid {label}") from exc
    if not isinstance(data, dict):
        raise ExportError(f"{label} must be a JSON object")
    return data


def _source_inventory(source: Path, receipt_path: Path) -> tuple[dict, dict, str]:
    _no_link(source, "compiled source")
    if not source.is_dir():
        raise ExportError("compiled-only source directory is missing")
    receipt = _json_file(receipt_path, MAX_RECEIPT_BYTES, "NAT-09 receipt")
    if (receipt.get("schema") != INPUT_SCHEMA or
            receipt.get("status") != "INPUT_INVENTORY_PASS_NOT_IMPORT_QUALIFICATION"):
        raise ExportError("receipt is not a completed NAT-09 compiled-only inventory")
    expected = receipt.get("resources")
    if not isinstance(expected, dict) or not 1 <= len(expected) <= 2048:
        raise ExportError("invalid NAT-09 resource inventory")
    if receipt.get("resource_count") != len(expected):
        raise ExportError("NAT-09 resource count mismatch")
    if len({name.casefold() for name in expected if isinstance(name, str)}) != len(expected):
        raise ExportError("case-ambiguous source inventory")
    files = {}
    mac_names = []
    for name, info in expected.items():
        if not isinstance(name, str):
            raise ExportError("non-string resource name")
        _validate_name(name)
        if Path(name).suffix.upper() not in BINARIES:
            raise ExportError(f"non-compiled resource in receipt: {name}")
        if Path(name).suffix.upper() == ".MAC":
            mac_names.append(name)
        if (not isinstance(info, dict) or type(info.get("bytes")) is not int or
                not 0 < info["bytes"] <= MAX_FILE_BYTES or
                not isinstance(info.get("sha256"), str) or
                not SHA256_RE.fullmatch(info["sha256"])):
            raise ExportError(f"malformed resource fingerprint: {name}")
        actual = _file_info(source / name)
        if actual != {"bytes": info["bytes"], "sha256": info["sha256"].lower()}:
            raise ExportError(f"compiled source SHA/size drift: {name}")
        files[name] = actual
    if len(mac_names) != 1:
        raise ExportError("exactly one MAC required in source inventory")
    # A closed compiled-only input prevents silently dropping an unknown
    # companion and prevents authoring files from leaking into native output.
    actual_names = {entry.name for entry in source.iterdir()}
    if actual_names != set(files):
        raise ExportError("compiled-only directory does not match receipt file set")
    if files[mac_names[0]]["bytes"] > MAX_MAC_SIZE:
        raise ExportError("MAC exceeds existing bounded K8 writer limit")
    return receipt, files, mac_names[0]


def _preflight(source: Path, receipt: Path, patch: Path | None,
               destination: Path, manifest: Path) -> None:
    for label, path in (("output destination", destination),
                        ("output manifest", manifest)):
        _no_link(path, label)
        if path.exists():
            raise ExportError(f"{label} already exists")
        if not path.parent.is_dir():
            raise ExportError(f"{label} parent must already exist")
    src = source.resolve()
    dst = destination.resolve()
    report = manifest.resolve()
    if dst == src or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ExportError("output directory overlaps immutable compiled source")
    if report == src or report.is_relative_to(src) or src.is_relative_to(report):
        raise ExportError("output manifest overlaps immutable compiled source")
    if report == dst or report.is_relative_to(dst) or dst.is_relative_to(report):
        raise ExportError("manifest must be outside exported compiled directory")
    protected = [receipt.resolve(), *( [patch.resolve()] if patch is not None else [])]
    for item in protected:
        if item == report or item == dst or item.is_relative_to(dst) or dst.is_relative_to(item):
            raise ExportError("output overlaps input receipt or K8 document")


def _changed_spans(before: bytes, after: bytes) -> list[list[int]]:
    """Half-open binary ranges for audit; apply_patch validates allowed bytes."""
    if len(before) != len(after):
        raise ExportError("K8 transform output changed MAC length")
    spans = []
    start = None
    for i, (a, b) in enumerate(zip(before, after)):
        if a != b and start is None:
            start = i
        elif a == b and start is not None:
            spans.append([start, i])
            start = None
    if start is not None:
        spans.append([start, len(before)])
    return spans


def export(source: Path, receipt_path: Path, destination: Path, manifest: Path,
           k8_document_path: Path | None = None, dry_run: bool = False) -> dict:
    _preflight(source, receipt_path, k8_document_path, destination, manifest)
    receipt, originals, mac_name = _source_inventory(source, receipt_path)
    mac = (source / mac_name).read_bytes()
    _parse_mac_mapb(mac)  # K8 parser remains the source of MAPB layout truth.
    modified = mac
    changes: list[dict] = []
    if k8_document_path is not None:
        doc = _json_file(k8_document_path, MAX_PATCH_BYTES, "K8 edit document")
        if set(doc) != {"schema", "source_mac_sha256", "source_placement_count", "edits"}:
            raise ExportError("unsupported K8 document keys (structural changes are not serialized)")
        if not isinstance(doc["edits"], list) or any(
            not isinstance(edit, dict) or set(edit) != {
                "index", "asset_name", "original_position", "original_rotation_deg",
                "position", "rotation_deg"
            } for edit in doc["edits"]
        ):
            raise ExportError("unsupported K8 edit entry keys")
        modified, changes = apply_patch(mac, doc)
    output_files = dict(originals)
    output_files[mac_name] = {
        "bytes": len(modified), "sha256": hashlib.sha256(modified).hexdigest(),
    }
    spans = _changed_spans(mac, modified)
    report = {
        "schema": SCHEMA,
        "status": "BOUNDED_MAC_EXPORT_NOT_EDF6_GAME_QUALIFIED",
        "source_receipt_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        "source_provenance": receipt.get("provenance"),
        "source_resources": originals,
        "output_resources": output_files,
        "changed_files": [mac_name] if spans else [],
        "mac_changed_byte_spans_exclusive": spans,
        "changed_placements": [item["index"] for item in changes],
        "untouched_companions_byte_identical": True,
        "native_structural_writer_used": False,
        "godot_editor_qualification": False,
        "edf6_game_qualification": False,
    }
    if dry_run:
        return report

    staging = Path(tempfile.mkdtemp(prefix="nat10_export_pending_", dir=destination.parent))
    try:
        for name, expected in originals.items():
            target = staging / name
            if name == mac_name and spans:
                with target.open("xb") as out:
                    out.write(modified)
            else:
                shutil.copyfile(source / name, target)
            if _file_info(target) != output_files[name]:
                raise ExportError(f"staged output fingerprint mismatch: {name}")
            if _file_info(source / name) != expected:
                raise ExportError(f"source changed while copying: {name}")
        for name, expected in originals.items():
            if _file_info(source / name) != expected:
                raise ExportError(f"source changed before publishing: {name}")
        if destination.exists() or manifest.exists():
            raise ExportError("output claimed during staging")
        staging.rename(destination)
        with manifest.open("x", encoding="utf-8", newline="\n") as out:
            out.write(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiled-dir", type=Path, required=True)
    parser.add_argument("--source-receipt", type=Path, required=True)
    parser.add_argument("--k8-patch", type=Path,
                        help="Optional existing Godot-exported K8 transform JSON")
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = export(args.compiled_dir, args.source_receipt, args.destination,
                        args.manifest, args.k8_patch, args.dry_run)
    except (ExportError, FixtureError, PatchError, OSError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
