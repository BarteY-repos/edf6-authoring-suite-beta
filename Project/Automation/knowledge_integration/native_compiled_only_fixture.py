#!/usr/bin/env python3
"""NAT-09.1: stage *only* existing EDF6 compiled resources for recovery tests.

This is a read-only-to-source fixture isolator, NOT a map exporter, native
importer, codec, CPK extractor, or evidence of successful EDF6 map recovery.
Authored builds are bound to their existing R82 BUILD_REPORT file checksums;
retail/extracted native inputs are given explicitly and only inventoried.
The staged directory deliberately contains no .tscn, Map Source, OBJ, DDS
authoring inputs or BUILD_REPORT. The receipt is stored OUTSIDE that directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from native_mac_transform_patch import MAX_MAC_SIZE, PatchError, _parse_mac_mapb


SCHEMA = "EDF6_NAT09_COMPILED_ONLY_FIXTURE_V1"
BINARIES = frozenset({".MAC", ".MAD", ".RAB", ".MAE", ".FMB"})
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
FAMILY_RE = re.compile(r"[A-Za-z0-9_]{1,80}\Z")
MAX_FILE_BYTES = 2**33


class FixtureError(ValueError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _no_link(path: Path, label: str) -> None:
    """Reject lexical links and Windows reparse points, including ancestors."""
    cursor = path.absolute()
    while True:
        if cursor.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(cursor)):
            raise FixtureError(f"{label}: symbolic link or junction is not allowed: {cursor}")
        try:
            if getattr(cursor.lstat(), "st_file_attributes", 0) & 0x400:
                raise FixtureError(f"{label}: reparse point is not allowed: {cursor}")
        except FileNotFoundError:
            pass
        if cursor.parent == cursor:
            break
        cursor = cursor.parent


def _file_info(path: Path) -> dict:
    _no_link(path, "input file")
    if not path.is_file():
        raise FixtureError(f"missing input file: {path}")
    size = path.stat().st_size
    if size == 0 or size > MAX_FILE_BYTES:
        raise FixtureError(f"empty or excessive input file: {path}")
    return {"bytes": size, "sha256": _sha256(path)}


def _validate_name(name: str) -> None:
    if not name or Path(name).name != name or name in (".", "..") or "/" in name or "\\" in name:
        raise FixtureError(f"unsafe resource filename: {name!r}")


def _inventory_authored(build_dir: Path) -> tuple[list[tuple[str, Path, dict]], dict]:
    report_path = build_dir / "BUILD_REPORT.json"
    _no_link(report_path, "existing R82 report")
    if not report_path.is_file() or report_path.stat().st_size > 16 * 1024 * 1024:
        raise FixtureError("missing or excessive existing R82 BUILD_REPORT.json")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, ValueError) as exc:
        raise FixtureError("unreadable existing R82 BUILD_REPORT.json") from exc
    if not isinstance(report, dict) or report.get("status") != "PASS":
        raise FixtureError("existing R82 BUILD_REPORT status is not PASS")
    family_info = report.get("family_identity")
    if not isinstance(family_info, dict) or family_info.get("status") != "PASS":
        raise FixtureError("missing verified product family identity in existing report")
    family = family_info.get("product_family")
    if not isinstance(family, str) or not FAMILY_RE.fullmatch(family):
        raise FixtureError("invalid product map family in existing report")
    files = report.get("files")
    if not isinstance(files, dict) or len(files) > 2048:
        raise FixtureError("invalid existing R82 resource inventory")
    selected = []
    ignored = []
    for name, expected in files.items():
        if not isinstance(name, str):
            raise FixtureError("non-string report resource name")
        _validate_name(name)
        if not isinstance(expected, dict):
            raise FixtureError(f"bad report resource entry: {name}")
        suffix = Path(name).suffix.upper()
        if suffix not in BINARIES:
            # A new source-family binary kind must be classified explicitly.
            # Silently omitting one would make a 'compiled-only' test misleading.
            if name.upper().startswith(family.upper()) and suffix not in {".JSON", ".TXT", ".MD"}:
                raise FixtureError(f"unclassified compiled family resource: {name}")
            ignored.append(name)
            continue
        if not name.upper().startswith(family.upper()):
            raise FixtureError(f"resource outside declared map family: {name}")
        path = build_dir / name
        actual = _file_info(path)
        sha = expected.get("sha256")
        if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
            raise FixtureError(f"invalid R82 SHA for {name}")
        if actual["sha256"] != sha.lower() or actual["bytes"] != expected.get("bytes"):
            raise FixtureError(f"existing R82 build report SHA/size drift: {name}")
        selected.append((name, path, actual))
    required = {family.upper() + s for s in (".MAC", ".MAD", ".RAB")}
    found = {name.upper() for name, _, _ in selected}
    if not required.issubset(found):
        raise FixtureError(f"authored compiled output missing core binaries: {sorted(required - found)}")
    return selected, {
        "mode": "AUTHORED_R82_REPORT_BOUND",
        "family": family,
        "build_report_sha256": _sha256(report_path),
        "ignored_non_runtime_report_files": sorted(ignored),
    }


def _inventory_native(paths: list[Path]) -> tuple[list[tuple[str, Path, dict]], dict]:
    if not paths or len(paths) > 2048:
        raise FixtureError("native inventory requires explicit input resource files")
    selected = []
    for path in paths:
        _validate_name(path.name)
        if path.suffix.upper() not in BINARIES:
            raise FixtureError(f"not an EDF6 map-family compiled resource: {path.name}")
        selected.append((path.name, path, _file_info(path)))
    mac = [row for row in selected if Path(row[0]).suffix.upper() == ".MAC"]
    if len(mac) != 1:
        raise FixtureError("native fixture needs exactly one explicit MAC")
    family = Path(mac[0][0]).stem
    if not FAMILY_RE.fullmatch(family):
        raise FixtureError("invalid native map family name")
    # Actual native Field FMB and indexed RAB resources may have asset-owned
    # filenames unrelated to the MAC family. Explicitly copied != proven
    # referenced: leave ownership unresolved for the next NAT-09 gate.
    companions = sorted(name for name, _, _ in selected
                        if not name.upper().startswith(family.upper()))
    return selected, {"mode": "NATIVE_EXPLICIT_RESOURCES", "family": family,
                      "unverified_companion_names": companions,
                      "retail_source_verified": False,
                      "companion_reference_graph_verified": False}


def _inspect_mapb(selected: list[tuple[str, Path, dict]]) -> dict:
    mac, info = next((path, info) for name, path, info in selected if name.upper().endswith(".MAC"))
    if info["bytes"] > MAX_MAC_SIZE:
        return {"status": "NOT_PROVEN_BY_K8_BOUNDED_PARSER", "reason": "MAC exceeds existing K8 parser size limit"}
    try:
        _, _, placements = _parse_mac_mapb(mac.read_bytes())
    except (PatchError, OSError) as exc:
        return {"status": "NOT_PROVEN_BY_K8_BOUNDED_PARSER", "reason": str(exc)}
    names = sorted({item["asset_name"] for item in placements})
    return {"status": "K8_BOUNDED_MAPB_PARSED", "placement_count": len(placements),
            "asset_names": names[:512], "asset_names_truncated": len(names) > 512,
            "placement_indices_sample": [item["index"] for item in placements[:16]]}


def _check_destination(source_paths: list[Path], destination: Path, manifest: Path,
                       authored_build: Path | None) -> None:
    _no_link(destination, "fixture destination")
    _no_link(manifest, "fixture receipt")
    if destination.exists() or manifest.exists():
        raise FixtureError("fixture destination or receipt already exists; refusing overwrite")
    d = destination.resolve()
    m = manifest.resolve()
    if d == m or m.is_relative_to(d) or d.is_relative_to(m):
        raise FixtureError("manifest must be outside compiled-only fixture directory")
    if not destination.parent.is_dir() or not manifest.parent.is_dir():
        raise FixtureError("fixture destination and receipt parents must already exist")
    protected = [p.resolve() for p in source_paths]
    if authored_build is not None:
        protected.append(authored_build.resolve())
    for src in protected:
        if d == src or d.is_relative_to(src) or src.is_relative_to(d):
            raise FixtureError("fixture destination overlaps an input source")
        if m == src or m.is_relative_to(src):
            raise FixtureError("receipt overlaps an input source")


def stage(authored_build: Path | None, native_files: list[Path] | None,
          destination: Path, manifest: Path, dry_run: bool = False) -> dict:
    if (authored_build is None) == (native_files is None):
        raise FixtureError("choose exactly one input mode")
    if authored_build is not None:
        _no_link(authored_build, "authored build")
        if not authored_build.is_dir():
            raise FixtureError("authored build directory not found")
        selected, provenance = _inventory_authored(authored_build)
    else:
        selected, provenance = _inventory_native(native_files or [])
    by_fold = [name.casefold() for name, _, _ in selected]
    if len(by_fold) != len(set(by_fold)):
        raise FixtureError("case-ambiguous binary resource filenames")
    if not selected:
        raise FixtureError("no compiled binary resources selected")
    _check_destination([path for _, path, _ in selected], destination, manifest, authored_build)
    report = {
        "schema": SCHEMA,
        "status": "INPUT_INVENTORY_PASS_NOT_IMPORT_QUALIFICATION",
        "provenance": provenance,
        "resource_count": len(selected),
        "resources": {name: info for name, _, info in sorted(selected, key=lambda x: x[0].casefold())},
        "mapb": _inspect_mapb(selected),
        "source_files_unchanged": True,
        "source_authoring_files_copied": 0,
        "runtime_import_verified": False,
        "binary_roundtrip_verified": False,
        "godot_editor_verified": False,
        "edf6_runtime_verified": False,
        "fixture_dir": str(destination.absolute()),
    }
    if dry_run:
        return report

    staging = Path(tempfile.mkdtemp(prefix="nat09_compiled_pending_", dir=destination.parent))
    try:
        for name, original, before in selected:
            shutil.copyfile(original, staging / name)
            if _file_info(original) != before or _file_info(staging / name) != before:
                raise FixtureError(f"source drift or stage copy mismatch: {name}")
        if destination.exists() or manifest.exists():
            raise FixtureError("fixture destination or receipt was claimed during staging")
        staging.rename(destination)
        with manifest.open("x", encoding="utf-8", newline="\n") as out:
            out.write(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="NAT-09 compiled-only EDF6 fixture isolator; does not import/build/edit maps")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--authored-build", type=Path, help="Existing R82 build with verified BUILD_REPORT.json")
    source.add_argument("--native-files", type=Path, nargs="+", help="Explicit existing extracted EDF6 binary files")
    parser.add_argument("--destination", type=Path, required=True, help="New binary-only directory outside the input")
    parser.add_argument("--manifest", type=Path, required=True, help="New JSON receipt outside the binary-only directory")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        report = stage(args.authored_build, args.native_files, args.destination, args.manifest, args.dry_run)
    except (FixtureError, OSError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
