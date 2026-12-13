#!/usr/bin/env python3
"""NAT-13.10: one safe output transaction for a source-bound Godot structural edit.

Combines the already-maintained NAT-13 scene-action consumer and the canonical
NAT-09.3 structural V3 rebinder. No new MAPB/MAPO, MARC, Godot, or RAB writer.
Every artifact is staged together before publishing a single NEW directory.
"""
from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from native_compiled_map_export import ExportError
from native_compiled_only_fixture import _no_link
from native_scene_structural_apply import apply_scene_action
from native_structural_v3_handoff import handoff


SCHEMA = "EDF6_NAT13_SCENE_STRUCTURAL_PACKAGE_V1"
COMPILED_NAME = "compiled_native_family"
STRUCTURAL_RECEIPT_NAME = "structural_receipt.json"
V3_NAME = "native_source_bindings_v3.json"
PACKAGE_RECEIPT_NAME = "package_receipt.json"


def _publish_new_directory(stage: Path, output_dir: Path) -> None:
    """Publish atomically without clobbering a destination claimed meanwhile.

    Path.rename() can replace an existing *empty directory* on POSIX. The
    existence check is therefore only a friendly early error, not a lock.
    Linux renameat2(RENAME_NOREPLACE) gives the actual no-clobber commit.
    Windows rename() already refuses an existing directory destination.
    Unverified platforms fail closed instead of guessing overwrite rules.
    """
    if sys.platform.startswith("linux"):
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None:
            raise ExportError("atomic no-replace directory publication is unavailable")
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p,
                           ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(-100, os.fsencode(stage), -100, os.fsencode(output_dir), 1) != 0:
            err = ctypes.get_errno()
            if err in (errno.EEXIST, errno.ENOTEMPTY):
                raise ExportError("package destination was claimed while validating")
            raise OSError(err, "atomic no-replace native package publication failed")
    elif os.name == "nt":
        # Windows MoveFile/rename() fails when the target directory exists.
        try:
            stage.rename(output_dir)
        except FileExistsError as exc:
            raise ExportError("package destination was claimed while validating") from exc
    else:
        raise ExportError("atomic no-replace directory publication unverified on this OS")


def package_action(compiled_dir: Path, source_receipt: Path, source_v3: Path,
                   action_json: Path, output_dir: Path,
                   backend_root: Path | None = None, dry_run: bool = False,
                   allow_retained_orphan: bool = False) -> dict:
    """Validate, rebuild and rebind together, then publish a fresh directory.

    A dry run performs the same complete throwaway build/rebind to test the
    package transaction, but publishes no output. This may take some time.
    """
    for label, path in (("immutable compiled family", compiled_dir),
                        ("source receipt", source_receipt),
                        ("source V3", source_v3),
                        ("Godot action", action_json),
                        ("package destination", output_dir)):
        _no_link(path, label)
    if (not compiled_dir.is_dir() or not source_receipt.is_file() or
            not source_v3.is_file() or not action_json.is_file()):
        raise ExportError("complete compiled family, receipt, V3 and action are required")
    if output_dir.exists() or not output_dir.parent.is_dir():
        raise ExportError("package destination must be new and its parent must exist")
    source_real = compiled_dir.resolve()
    dest_real = output_dir.resolve()
    if (dest_real == source_real or dest_real.is_relative_to(source_real) or
            source_real.is_relative_to(dest_real)):
        raise ExportError("package destination overlaps immutable native source")
    for protected in (source_receipt, source_v3, action_json):
        target = protected.resolve()
        if (target == dest_real or target.is_relative_to(dest_real) or
                dest_real.is_relative_to(target)):
            raise ExportError("package destination overlaps an immutable input")

    stage = Path(tempfile.mkdtemp(prefix="nat13_structural_package_pending_",
                                  dir=output_dir.parent))
    try:
        compiled = stage / COMPILED_NAME
        structural_receipt = stage / STRUCTURAL_RECEIPT_NAME
        v3_path = stage / V3_NAME
        applied = apply_scene_action(
            compiled_dir, source_receipt, source_v3, action_json,
            compiled, structural_receipt, backend_root=backend_root,
            allow_retained_orphan=allow_retained_orphan)
        rebound = handoff(compiled, structural_receipt, v3_path)
        if (applied.get("structural_result", {}).get("output_placement_count") !=
                rebound.get("v3_binding_count")):
            raise ExportError("structural binary/V3 placement count mismatch")
        v3_hash = hashlib.sha256(v3_path.read_bytes()).hexdigest()
        receipt = {
            "schema": SCHEMA,
            "status": "COMPLETE_NATIVE_FAMILY_AND_SOURCE_V3_NOT_GAME_QUALIFIED",
            "action_sha256": hashlib.sha256(action_json.read_bytes()).hexdigest(),
            "source_v3_sha256": hashlib.sha256(source_v3.read_bytes()).hexdigest(),
            "output_v3_sha256": v3_hash,
            "native_family_dir": COMPILED_NAME,
            "structural_receipt_file": STRUCTURAL_RECEIPT_NAME,
            "output_v3_file": V3_NAME,
            "placement_count": rebound["v3_binding_count"],
            "operation": applied["operation"],
            "inert_orphan_owners_retained": applied["inert_orphan_owners_retained"],
            "edited_mac_sha256": rebound["edited_mac_sha256"],
            "retail_verified": False,
            "godot_editor_action_verified": False,
            "edf6_game_qualification": False,
        }
        with (stage / PACKAGE_RECEIPT_NAME).open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
        if dry_run:
            return {**receipt, "status": "DRY_RUN_PACKAGE_VALIDATED_NO_OUTPUT",
                    "published": False}
        if output_dir.exists():
            raise ExportError("package destination was claimed while validating")
        _publish_new_directory(stage, output_dir)
        return {**receipt, "published": True}
    finally:
        # Delete only our uniquely-created disposable staging directory.
        # A renamed successful publication has no remaining staging path.
        if stage.exists():
            shutil.rmtree(stage)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", type=Path, required=True)
    ap.add_argument("--source-receipt", type=Path, required=True)
    ap.add_argument("--source-v3", type=Path, required=True)
    ap.add_argument("--scene-action", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--backend-root", type=Path)
    ap.add_argument("--allow-retained-orphan", action="store_true",
                    help="explicit authored R82 only; retains unreferenced T1/slot owners")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        report = package_action(args.compiled_dir, args.source_receipt,
                                args.source_v3, args.scene_action,
                                args.output_dir, args.backend_root,
                                args.dry_run, args.allow_retained_orphan)
    except (ExportError, ValueError, OSError, KeyError, IndexError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
