#!/usr/bin/env python3
"""K40/K49/K50: connect Godot Map Source exports to retained R82 revision builds.

This is an authoring-only *orchestrator*, not another writer or a Mission
MapRef/Bundle rebind. For K27 Terrain3D projects it preserves every previous
R82 build, tracks the exact K28 consumer receipt, and calls K39 when terrain
source bytes change. K49 also preserves immutable revisions for ordinary Map
Sources without a K27 terrain receipt. Neither head is a runtime asset or a
valid Mission MapRef; both require explicit Mission/Bundle adoption.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

import authoring_suite_map_bridge as bridge
import authoring_suite_map_source_inputs_k50 as source_inputs
import authoring_suite_terrain3d_consumer_receipt as consumer
import authoring_suite_terrain_rebuild_w004 as terrain_rebuild

SCHEMA = "EDF6_MAP_AUTHORING_BUILD_HEAD_K40_V1"
REGISTRY_NAME = "EDF6_MAP_AUTHORING_BUILD_HEAD_K40.json"
REVISION_RE = re.compile(r"Revision_([a-f0-9]{16})\Z")
ASYNC_RECEIPT_SCHEMA = "EDF6_MAP_REVISION_ASYNC_RECEIPT_K66_V1"
MIXED_FMEP_E2_KIND = "GENERAL_MIXED_FMEP_E2"
MIXED_K27_FMEP_E2_KIND = "TERRAIN_K27_MIXED_FMEP_E2"
MIXED_BUNDLE_FMEP_KIND = "GENERAL_MIXED_FMEP_BUNDLE"
MIXED_K27_FMEP_BUNDLE_KIND = "TERRAIN_K27_MIXED_FMEP_BUNDLE"


class RevisionBuildError(ValueError):
    pass


def _write_cli_receipt(path: Path, result: dict) -> None:
    """Publish one bounded completion receipt; never overwrite a prior job.

    A dead worker without a complete receipt is a failure, not a PASS. The
    separate pending name keeps interrupted JSON invisible to Godot.
    """
    # K50 owns the path/junction check used by Map Source and My Assets.
    # Do not resolve first: that would erase a redirected ancestor's spelling.
    if source_inputs._has_symlink_component(path):
        raise RevisionBuildError("unsafe symlink/junction Map revision job receipt path")
    pending = Path(str(path) + ".pending")
    if path.exists() or path.is_symlink() or pending.exists() or pending.is_symlink():
        raise RevisionBuildError("Map revision job receipt path is already claimed")
    payload = dict(result)
    payload["receipt_schema"] = ASYNC_RECEIPT_SCHEMA
    encoded = (json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    if len(encoded) > 4 * 1024 * 1024:
        raise RevisionBuildError("Map revision job receipt is too large")
    with pending.open("xb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    if source_inputs._has_symlink_component(path):
        raise RevisionBuildError("unsafe symlink/junction Map revision job receipt path during publication")
    if path.exists() or path.is_symlink():
        raise RevisionBuildError("Map revision job receipt was claimed during publication")
    os.replace(pending, path)


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _cleanup_owned_staging(staging: Path, owner: tuple[int, int]) -> None:
    """Clean only this worker's directory, not a path claimed after rename.

    A different process may reuse the staging name immediately after a
    successful os.replace. Its new directory must never be removed by our
    finally block. This is an ownership check, not a cross-process lock.
    """
    if source_inputs._has_symlink_component(staging):
        return
    try:
        current = staging.lstat()
    except FileNotFoundError:
        return
    if (stat.S_ISDIR(current.st_mode) and current.st_ino > 0 and
            (current.st_dev, current.st_ino) == owner):
        shutil.rmtree(staging)


def _verify_general_workspace(workspace: Path, project: dict) -> None:
    """Use the retained Workspace V1/resource verifier, not a second codec."""
    if workspace.is_symlink() or not workspace.is_file():
        raise RevisionBuildError("missing/unsafe general Map Workspace")
    verified = consumer._workspace_module().validate_workspace_manifest(
        workspace, verify_resources=True)
    identity = verified["project"]
    if identity["id"] != project["id"] or identity["map_family"] != project["map_family"]:
        raise RevisionBuildError("general Map Workspace identity mismatch")
    report = workspace.parent / verified["build"]["report"]
    if consumer._read_json(report).get("status") != "PASS":
        raise RevisionBuildError("general Map Workspace BUILD_REPORT not PASS")


def _read_head(path: Path, source: Path, initial: Path, revisions: Path,
               project: dict) -> tuple[Path, str] | None:
    if Path(str(path) + ".pending").exists() or Path(str(path) + ".pending").is_symlink():
        raise RevisionBuildError("incomplete K40 build head transaction")
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32 * 1024:
        raise RevisionBuildError("unsafe K40 build head")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise RevisionBuildError("unreadable K40 build head") from exc
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or (
            doc.get("source_path") != str(source)
            or doc.get("project_id") != project["id"]
            or doc.get("map_family") != project["map_family"]):
        raise RevisionBuildError("K40 head identity/source mismatch")
    raw = doc.get("build_dir")
    if not isinstance(raw, str):
        raise RevisionBuildError("K40 head build path is malformed")
    candidate = Path(raw)
    if candidate != initial:
        if candidate.parent != revisions or not REVISION_RE.fullmatch(candidate.name):
            raise RevisionBuildError("K40 head references an unowned build folder")
    if candidate.is_symlink() or not candidate.is_dir():
        raise RevisionBuildError("K40 head build is missing or unsafe")
    workspace = candidate / "EDF6_MAP_TOOLS_WORKSPACE.json"
    if not workspace.is_file() or workspace.is_symlink() or (
            _sha(workspace) != doc.get("workspace_sha256")):
        raise RevisionBuildError("K40 head Workspace hash drift")
    if doc.get("build_kind") in ("GENERAL_MAP_SOURCE_K49", MIXED_FMEP_E2_KIND,
                                 MIXED_K27_FMEP_E2_KIND, MIXED_BUNDLE_FMEP_KIND,
                                 MIXED_K27_FMEP_BUNDLE_KIND):
        mixed_k27_e2 = doc.get("build_kind") == MIXED_K27_FMEP_E2_KIND
        mixed_k27_bundle = doc.get("build_kind") == MIXED_K27_FMEP_BUNDLE_KIND
        mixed_k27 = mixed_k27_e2 or mixed_k27_bundle
        if mixed_k27_e2 and doc.get("status") != "R82_MIXED_FMEP_E2_ONLY__MISSION_BUNDLE_ADOPTION_REFUSED":
            raise RevisionBuildError("mixed K27 E2 head has unqualified adoption status")
        if mixed_k27_bundle and doc.get("status") == "R82_MIXED_FMEP_E2_ONLY__MISSION_BUNDLE_ADOPTION_REFUSED":
            raise RevisionBuildError("mixed K27 bundle head carries E2-refused status")
        if (not mixed_k27 and doc.get("receipt_sha256") is not None) or not re.fullmatch(
                r"[a-f0-9]{64}", str(doc.get("map_source_sha256", ""))):
            raise RevisionBuildError("K49 general head source proof malformed")
        # Legacy K49 heads lack this field and remain readable for a safe
        # migration build. K41 resolution separately refuses their adoption.
        input_hash = doc.get("source_inputs_sha256")
        if input_hash is not None and not re.fullmatch(r"[a-f0-9]{64}", str(input_hash)):
            raise RevisionBuildError("K50 general head input proof malformed")
        _verify_general_workspace(workspace, project)
        if mixed_k27:
            expected_qual = (consumer.MIXED_E2_QUALIFICATION if mixed_k27_e2
                             else consumer.MIXED_BUNDLE_QUALIFICATION)
            receipt = candidate / consumer.FILENAME
            if (not receipt.is_file() or receipt.is_symlink()
                    or _sha(receipt) != doc.get("receipt_sha256")):
                raise RevisionBuildError("mixed K27 E2 head consumer receipt hash drift")
            # Historical HEAD is allowed to become stale: a newer K27 brush
            # publication must be able to create its next immutable revision.
            # K39's existing historical reader authenticates old R82 outputs
            # without requiring the *current* source to match the old SHA.
            proof = terrain_rebuild._load_previous(receipt, source)
            if (proof.get("mixed_field_qualification") != expected_qual
                    or not proof.get("terrain_assets")
                    or proof.get("map_source_sha256") != doc["map_source_sha256"]
                    or proof.get("source_inputs_sha256") != input_hash
                    or proof.get("workspace_sha256") != doc["workspace_sha256"]):
                raise RevisionBuildError("mixed K27 E2 head consumer/source proof mismatch")
    else:
        if doc.get("build_kind") not in (None, "TERRAIN_K28"):
            raise RevisionBuildError("unknown K40 build kind")
        receipt = candidate / consumer.FILENAME
        if not receipt.is_file() or receipt.is_symlink() or (
                _sha(receipt) != doc.get("receipt_sha256")):
            raise RevisionBuildError("K40 head K28 receipt hash drift")
    return candidate, _sha(path)


def _write_head(path: Path, source: Path, result_dir: Path, project: dict,
                previous_hash: str | None, *, general: bool = False,
                source_hash: str | None = None,
                input_hash: str | None = None,
                mixed_fmep_offline: bool = False,
                mixed_k27_e2: bool = False,
                mixed_fmep_bundle: bool = False,
                mixed_k27_bundle: bool = False) -> None:
    if (mixed_fmep_offline or mixed_fmep_bundle) and not general:
        raise RevisionBuildError("mixed FMEP head requires a general R82 revision")
    if mixed_fmep_offline and mixed_fmep_bundle:
        raise RevisionBuildError("mixed FMEP head cannot enable both offline and bundle modes")
    if mixed_k27_e2 and (not general or not mixed_fmep_offline):
        raise RevisionBuildError("mixed K27 E2 head requires explicit Field revision opt-in")
    if mixed_k27_bundle and (not general or not mixed_fmep_bundle):
        raise RevisionBuildError("mixed K27 bundle head requires allow_mixed_fmep_bundle")
    if path.exists() or path.is_symlink():
        if previous_hash is None or path.is_symlink() or _sha(path) != previous_hash:
            raise RevisionBuildError("K40 build head changed during R82 build")
    elif previous_hash is not None:
        raise RevisionBuildError("K40 build head disappeared during R82 build")
    if general and (source_hash is None or _sha(source) != source_hash):
        raise RevisionBuildError("general Map Source changed before head publication")
    if general and (input_hash is None or
                    source_inputs.fingerprint(bridge.load_source(source), source) != input_hash):
        raise RevisionBuildError("K50 source input changed before head publication")
    document = {
        "schema": SCHEMA,
        "status": ("R82_MIXED_FMEP_E2_ONLY__MISSION_BUNDLE_ADOPTION_REFUSED"
                   if mixed_fmep_offline else
                   "R82_CONSUMER_ONLY__MISSION_BUNDLE_EXPLICIT_REBIND_REQUIRED"),
        "source_path": str(source),
        "project_id": project["id"],
        "map_family": project["map_family"],
        "build_dir": str(result_dir),
        "receipt_sha256": (_sha(result_dir / consumer.FILENAME)
                           if not general or mixed_k27_e2 or mixed_k27_bundle else None),
        "workspace_sha256": _sha(result_dir / "EDF6_MAP_TOOLS_WORKSPACE.json"),
    }
    if general:
        _verify_general_workspace(result_dir / "EDF6_MAP_TOOLS_WORKSPACE.json", project)
        document["build_kind"] = (MIXED_K27_FMEP_E2_KIND if mixed_k27_e2
                                  else MIXED_FMEP_E2_KIND if mixed_fmep_offline
                                  else MIXED_K27_FMEP_BUNDLE_KIND if mixed_k27_bundle
                                  else MIXED_BUNDLE_FMEP_KIND if mixed_fmep_bundle
                                  else "GENERAL_MAP_SOURCE_K49")
        if mixed_k27_e2 or mixed_k27_bundle:
            expected_qual = (consumer.MIXED_E2_QUALIFICATION if mixed_k27_e2
                             else consumer.MIXED_BUNDLE_QUALIFICATION)
            proof = consumer.verify_receipt(result_dir / consumer.FILENAME)
            if (proof.get("mixed_field_qualification") != expected_qual
                    or proof.get("source_inputs_sha256") != input_hash):
                raise RevisionBuildError("mixed K27 E2 consumer proof is missing or stale")
        document["map_source_sha256"] = source_hash
        document["source_inputs_sha256"] = input_hash
    pending = Path(str(path) + ".pending")
    # Never replace somebody else's interrupted transaction.
    with pending.open("x", encoding="utf-8") as stream:
        json.dump(document, stream, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    if path.exists() or path.is_symlink():
        if previous_hash is None or path.is_symlink() or _sha(path) != previous_hash:
            raise RevisionBuildError("K40 build head was concurrently replaced")
    elif previous_hash is not None:
        raise RevisionBuildError("K40 build head was concurrently removed")
    if general and (_sha(source) != source_hash or
                    source_inputs.fingerprint(bridge.load_source(source), source) != input_hash):
        raise RevisionBuildError("K50 source input changed during head publication")
    os.replace(pending, path)


def _full_revision(source: Path, previous_receipt: Path, output: Path, backend: Path,
                   game_root: Path | None, native_cache_v2: Path | None) -> dict:
    """Full non-terrain edit; still use the same R82 builder and K28 receipt."""
    previous_hash = _sha(previous_receipt)
    source_hash = _sha(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".edf6_k40_", dir=output.parent))
    staging_stat = staging.lstat()
    staging_owner = (staging_stat.st_dev, staging_stat.st_ino)
    try:
        result = bridge.run_build(argparse.Namespace(
            source=source, backend=backend, output=staging,
            game_root=game_root, native_cache_v2=native_cache_v2, heigen_dir=None))
        receipt = staging / consumer.FILENAME
        proof = consumer.verify_receipt(receipt)
        if result.get("status") != "PASS" or _sha(source) != source_hash or (
                _sha(previous_receipt) != previous_hash):
            raise RevisionBuildError("source or previous K28 receipt changed during build")
        if output.exists() or output.is_symlink():
            raise RevisionBuildError("revision output was claimed during build")
        os.replace(staging, output)
        return proof
    finally:
        _cleanup_owned_staging(staging, staging_owner)


def _general_revision(source: Path, output: Path, backend: Path, project: dict,
                      game_root: Path | None, native_cache_v2: Path | None,
                      input_hash: str, *, mixed_fmep_offline: bool = False,
                      mixed_k27_e2: bool = False,
                      mixed_fmep_bundle: bool = False,
                      mixed_k27_bundle: bool = False) -> None:
    """Build an authoring map in a private directory, then commit immutable output."""
    if mixed_k27_e2 and not mixed_fmep_offline:
        raise RevisionBuildError("K27 mixed E2 consumer requires explicit Field opt-in")
    if mixed_k27_bundle and not mixed_fmep_bundle:
        raise RevisionBuildError("K27 mixed bundle consumer requires allow_mixed_fmep_bundle")
    mixed_k27 = mixed_k27_e2 or mixed_k27_bundle
    source_hash = _sha(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".edf6_k49_", dir=output.parent))
    staging_stat = staging.lstat()
    staging_owner = (staging_stat.st_dev, staging_stat.st_ino)
    try:
        result = bridge.run_build(argparse.Namespace(
            source=source, backend=backend, output=staging,
            game_root=game_root, native_cache_v2=native_cache_v2, heigen_dir=None,
            allow_mixed_fmep_offline=mixed_fmep_offline))
        if result.get("status") != "PASS" or (bool(result.get("terrain_consumer_receipt")) != mixed_k27):
            raise RevisionBuildError("general Map build returned unexpected R82/K28 proof")
        if mixed_k27:
            expected_qual = (consumer.MIXED_E2_QUALIFICATION if mixed_k27_e2
                             else consumer.MIXED_BUNDLE_QUALIFICATION)
            proof = consumer.verify_receipt(staging / consumer.FILENAME)
            if (proof.get("mixed_field_qualification") != expected_qual
                    or not proof.get("terrain_assets")
                    or proof.get("map_source_sha256") != source_hash
                    or proof.get("source_inputs_sha256") != input_hash):
                raise RevisionBuildError("mixed K27 E2 consumer does not cover this source revision")
        _verify_general_workspace(staging / "EDF6_MAP_TOOLS_WORKSPACE.json", project)
        if _sha(source) != source_hash:
            raise RevisionBuildError("general Map Source changed during R82 build")
        if source_inputs.fingerprint(bridge.load_source(source), source) != input_hash:
            raise RevisionBuildError("K50 source input changed during R82 build")
        if output.exists() or output.is_symlink():
            raise RevisionBuildError("general Map build output was claimed during R82 build")
        os.replace(staging, output)
    finally:
        _cleanup_owned_staging(staging, staging_owner)


def build(source_path: Path, backend: Path, initial_build: Path, revision_root: Path,
          game_root: Path | None = None, native_cache_v2: Path | None = None,
          *, allow_mixed_fmep_offline: bool = False) -> dict:
    # Preserve the caller's path spelling until all components are checked.
    # Resolving source first would hide an aliased Maps/ parent and let K50
    # fingerprint a different path than the one the editor supplied.
    if any(source_inputs._has_symlink_component(path) for path in (
            source_path, initial_build, revision_root)):
        raise RevisionBuildError("symlink/junction source/build roots are unsupported")
    source = source_path.resolve(strict=True)
    backend = backend.resolve(strict=True)
    initial = initial_build.absolute()
    revisions = revision_root.absolute()
    expected_revision_root = source.parent.parent.parent / "MapBuildRevisions" / source.parent.name
    if (initial != source.parent / "Build" or revisions == source.parent or
            source.parent in revisions.parents or initial in revisions.parents or
            revisions in initial.parents or revisions != expected_revision_root or
            source.parent.parent.name != "Maps" or revisions.parent.is_symlink()):
        raise RevisionBuildError("build roots overlap source or previous outputs")
    if (not (backend / "edf6_map_tools").is_dir() or
            (initial.exists() and not initial.is_dir()) or
            (revisions.exists() and not revisions.is_dir())):
        raise RevisionBuildError("missing backend or unsafe build paths")
    data = bridge.load_source(source)
    project = data["project"]
    mixed_fmep_offline = project.get("allow_mixed_fmep_offline") is True
    mixed_fmep_bundle = project.get("allow_mixed_fmep_bundle") is True
    if mixed_fmep_offline != allow_mixed_fmep_offline:
        raise RevisionBuildError("mixed Field revision requires matching Map Source opt-in and --allow-mixed-fmep-offline")
    if mixed_fmep_bundle and (mixed_fmep_offline or project.get("allow_experimental_fmep") is not True):
        raise RevisionBuildError("allow_mixed_fmep_bundle requires allow_experimental_fmep and excludes offline-only mode")
    published = consumer._k27_sources(data, source)
    mixed_k27_e2 = mixed_fmep_offline and bool(published)
    mixed_k27_bundle = mixed_fmep_bundle and bool(published)
    head = source.parent / REGISTRY_NAME
    previous = _read_head(head, source, initial, revisions, project)
    if not published or mixed_fmep_offline or mixed_fmep_bundle:
        if not published and any(isinstance(asset.get("terrain3d_publication"), dict)
               for asset in data.get("assets", [])):
            raise RevisionBuildError("Terrain3D publication lacks K27 consumer-tracked source; refuse legacy overwrite")
        source_hash = _sha(source)
        input_hash = source_inputs.fingerprint(data, source)
        # Revision identity includes bytes of all source-owned inputs, not
        # merely the (often unchanged) exported map_source.poc.json bytes.
        revision_sha = hashlib.sha256((source_hash + "\n" + input_hash).encode()).hexdigest()
        if previous is None:
            # K48 ordinary projects may already have a legacy Build without
            # an authoritative source SHA. Never adopt or overwrite it:
            # freshly build the current source in an immutable K49 revision.
            legacy = initial.exists() or initial.is_symlink()
            output = revisions / ("Revision_" + revision_sha[:16]) if legacy else initial
            if output.exists() or output.is_symlink():
                raise RevisionBuildError("current map revision output is already claimed")
            _general_revision(source, output, backend, project, game_root, native_cache_v2,
                              input_hash, mixed_fmep_offline=mixed_fmep_offline,
                              mixed_k27_e2=mixed_k27_e2,
                              mixed_fmep_bundle=mixed_fmep_bundle,
                              mixed_k27_bundle=mixed_k27_bundle)
            _write_head(head, source, output, project, None, general=True,
                        source_hash=source_hash, input_hash=input_hash,
                        mixed_fmep_offline=mixed_fmep_offline, mixed_k27_e2=mixed_k27_e2,
                        mixed_fmep_bundle=mixed_fmep_bundle, mixed_k27_bundle=mixed_k27_bundle)
            return {"schema": SCHEMA,
                    "status": ("PASS_E2_MIXED_LEGACY_PRESERVED" if legacy else "PASS_E2_MIXED_INITIAL") if mixed_fmep_offline else
                              ("PASS_LEGACY_BUILD_PRESERVED_NEW_HEAD" if legacy else "PASS_INITIAL_MAP_BUILD"),
                    "workspace": str(output / "EDF6_MAP_TOOLS_WORKSPACE.json"),
                    "build_dir": str(output), "mission_bundle": ("REFUSED_UNQUALIFIED_MIXED_FIELD_E2" if mixed_fmep_offline
                                                            else "EXPLICIT_REFRESH_AND_VALIDATION_REQUIRED")}
        previous_dir, previous_head_sha = previous
        old_head = json.loads(head.read_text(encoding="utf-8"))
        expected_kind = (MIXED_K27_FMEP_E2_KIND if mixed_k27_e2
                         else MIXED_FMEP_E2_KIND if mixed_fmep_offline
                         else MIXED_K27_FMEP_BUNDLE_KIND if mixed_k27_bundle
                         else MIXED_BUNDLE_FMEP_KIND if mixed_fmep_bundle
                         else "GENERAL_MAP_SOURCE_K49")
        if old_head.get("build_kind") != expected_kind:
            raise RevisionBuildError("Map head kind transition requires explicit migration")
        if (source_hash == old_head["map_source_sha256"] and
                input_hash == old_head.get("source_inputs_sha256")):
            if mixed_k27_e2 or mixed_k27_bundle:
                consumer.verify_receipt(previous_dir / consumer.FILENAME)
            return {"schema": SCHEMA, "status": ("PASS_E2_MIXED_ALREADY_CURRENT" if mixed_fmep_offline
                                                   else "PASS_ALREADY_CURRENT"),
                    "workspace": str(previous_dir / "EDF6_MAP_TOOLS_WORKSPACE.json"),
                    "build_dir": str(previous_dir), "mission_bundle": ("REFUSED_UNQUALIFIED_MIXED_FIELD_E2" if mixed_fmep_offline
                                                                       else "EXPLICIT_REFRESH_AND_VALIDATION_REQUIRED")}
        output = revisions / ("Revision_" + revision_sha[:16])
        if output.exists() or output.is_symlink():
            raise RevisionBuildError("this Map Source revision already has an output; refusing overwrite")
        _general_revision(source, output, backend, project, game_root, native_cache_v2,
                          input_hash, mixed_fmep_offline=mixed_fmep_offline,
                          mixed_k27_e2=mixed_k27_e2,
                          mixed_fmep_bundle=mixed_fmep_bundle,
                          mixed_k27_bundle=mixed_k27_bundle)
        _write_head(head, source, output, project, previous_head_sha,
                    general=True, source_hash=source_hash, input_hash=input_hash,
                    mixed_fmep_offline=mixed_fmep_offline, mixed_k27_e2=mixed_k27_e2,
                    mixed_fmep_bundle=mixed_fmep_bundle, mixed_k27_bundle=mixed_k27_bundle)
        return {"schema": SCHEMA, "status": ("PASS_E2_MIXED_REBUILD" if mixed_fmep_offline
                                               else "PASS_OTHER_SOURCE_R82_REBUILD"),
                "workspace": str(output / "EDF6_MAP_TOOLS_WORKSPACE.json"),
                "build_dir": str(output),
                "previous_workspace": str(previous_dir / "EDF6_MAP_TOOLS_WORKSPACE.json"),
                "mission_bundle": ("REFUSED_UNQUALIFIED_MIXED_FIELD_E2" if mixed_fmep_offline
                                   else "STALE_UNTIL_EXPLICIT_REFRESH_AND_REBIND")}

    if previous is not None:
        old_head = json.loads(head.read_text(encoding="utf-8"))
        if old_head.get("build_kind") in ("GENERAL_MAP_SOURCE_K49",
                                          MIXED_FMEP_E2_KIND,
                                          MIXED_K27_FMEP_E2_KIND,
                                          MIXED_BUNDLE_FMEP_KIND,
                                          MIXED_K27_FMEP_BUNDLE_KIND):
            raise RevisionBuildError("general-to-terrain head transition requires explicit migration")
    previous_dir, previous_head_sha = previous if previous else (initial, None)
    receipt_path = previous_dir / consumer.FILENAME
    if previous is None and not receipt_path.is_file():
        if initial.exists():
            raise RevisionBuildError("existing Build lacks K28 proof; refusing overwrite")
        result = bridge.run_build(argparse.Namespace(
            source=source, backend=backend, output=initial,
            game_root=game_root, native_cache_v2=native_cache_v2, heigen_dir=None))
        if result.get("status") != "PASS" or not result.get("terrain_consumer_receipt"):
            raise RevisionBuildError("initial Terrain3D R82 build lacks K28 consumer proof")
        consumer.verify_receipt(receipt_path)
        _write_head(head, source, initial, project, None)
        return {"schema": SCHEMA, "status": "PASS_INITIAL_TERRAIN_BUILD",
                "workspace": str(initial / "EDF6_MAP_TOOLS_WORKSPACE.json"),
                "build_dir": str(initial), "mission_bundle": "EXPLICIT_REFRESH_AND_VALIDATION_REQUIRED"}

    old = terrain_rebuild._load_previous(receipt_path, source)
    if previous_head_sha is None and head.exists():
        raise RevisionBuildError("build head appeared during legacy receipt adoption")
    current_source_sha = _sha(source)
    # K27's render/NAV publication is not the entire authored map: Static
    # OBJ/DDS, auxiliary sources and Field Paint may change while JSON and
    # the K27 terrain receipt stay byte-identical. Reuse K50's full input
    # fingerprint (already used by ordinary K49), not source JSON alone.
    current_input_sha = source_inputs.fingerprint(data, source)
    if (current_source_sha == old["map_source_sha256"] and
            current_input_sha == old.get("source_inputs_sha256")):
        consumer.verify_receipt(receipt_path)
        if previous is None:
            _write_head(head, source, previous_dir, project, None)
        return {"schema": SCHEMA, "status": "PASS_ALREADY_CURRENT",
                "workspace": str(previous_dir / "EDF6_MAP_TOOLS_WORKSPACE.json"),
                "build_dir": str(previous_dir), "mission_bundle": "EXPLICIT_REFRESH_AND_VALIDATION_REQUIRED"}

    revision_hash = hashlib.sha256((current_source_sha + "\n" + current_input_sha).encode()).hexdigest()
    output = revisions / ("Revision_" + revision_hash[:16])
    if output.exists() or output.is_symlink():
        raise RevisionBuildError("this Map Source revision already has an output; refusing overwrite")
    now = consumer._k27_sources(data, source)
    if now != old["terrain_assets"]:
        terrain_rebuild.rebuild(source, receipt_path, output, backend,
                                game_root=game_root, native_cache_v2=native_cache_v2)
        kind = "PASS_TERRAIN_R82_REBUILD"
    else:
        _full_revision(source, receipt_path, output, backend, game_root, native_cache_v2)
        kind = "PASS_OTHER_SOURCE_R82_REBUILD"
    if _sha(source) != current_source_sha:
        raise RevisionBuildError("Map Source changed after producing a revision")
    _write_head(head, source, output, project, previous_head_sha)
    return {"schema": SCHEMA, "status": kind,
            "workspace": str(output / "EDF6_MAP_TOOLS_WORKSPACE.json"),
            "build_dir": str(output),
            "previous_workspace": str(previous_dir / "EDF6_MAP_TOOLS_WORKSPACE.json"),
            "mission_bundle": "STALE_UNTIL_EXPLICIT_REFRESH_AND_REBIND"}


def inspect_mixed_e2(source_path: Path, backend: Path, initial_build: Path,
                     revision_root: Path, *, allow_mixed_fmep_offline: bool = False) -> dict:
    """Read-only authoring E2 inspection. Never return a K41/adoptable map ref."""
    if not allow_mixed_fmep_offline:
        raise RevisionBuildError("mixed E2 inspection requires explicit --allow-mixed-fmep-offline")
    if any(source_inputs._has_symlink_component(p) for p in (source_path, initial_build, revision_root)):
        raise RevisionBuildError("mixed E2 inspection refuses symlink/junction source/build roots")
    source = source_path.resolve(strict=True)
    backend = backend.resolve(strict=True)
    initial = initial_build.absolute()
    revisions = revision_root.absolute()
    if (source.name != "map_source.poc.json" or source.parent.parent.name != "Maps"
            or initial != source.parent / "Build"
            or revisions != source.parent.parent.parent / "MapBuildRevisions" / source.parent.name
            or not (backend / "edf6_map_tools").is_dir()):
        raise RevisionBuildError("mixed E2 inspection requires exact owned map source and revision roots")
    data = bridge.load_source(source)
    project = data["project"]
    if (project.get("allow_experimental_fmep") is not True
            or project.get("allow_mixed_fmep_offline") is not True
            or project["id"] != source.parent.name):
        raise RevisionBuildError("mixed E2 inspection requires exact source/project opt-in and identity")
    published = consumer._k27_sources(data, source)
    head_path = source.parent / REGISTRY_NAME
    current_head = _read_head(head_path, source, initial, revisions, project)
    if current_head is None:
        raise RevisionBuildError("no current K40 mixed E2 head; build explicitly first")
    build_dir, head_sha = current_head
    head_doc = json.loads(head_path.read_text(encoding="utf-8"))
    expected_kind = MIXED_K27_FMEP_E2_KIND if published else MIXED_FMEP_E2_KIND
    if (head_doc.get("build_kind") != expected_kind or
            head_doc.get("status") != "R82_MIXED_FMEP_E2_ONLY__MISSION_BUNDLE_ADOPTION_REFUSED"):
        raise RevisionBuildError("current head is not an authoring-only mixed E2 revision")
    source_sha = _sha(source)
    input_sha = source_inputs.fingerprint(data, source)
    if source_sha != head_doc.get("map_source_sha256") or input_sha != head_doc.get("source_inputs_sha256"):
        raise RevisionBuildError("mixed E2 Map Source/transitive dependencies changed; rebuild explicitly")
    workspace = build_dir / "EDF6_MAP_TOOLS_WORKSPACE.json"
    verified = consumer._workspace_module().validate_workspace_manifest(workspace, verify_resources=True)
    roles: dict[str, int] = {}
    for resource in verified["build"]["resources"]:
        role = resource["role"]
        roles[role] = roles.get(role, 0) + 1
    k27_proof = None
    if published:
        receipt = build_dir / consumer.FILENAME
        proof = consumer.verify_receipt(receipt)
        if (proof.get("mixed_field_qualification") != consumer.MIXED_E2_QUALIFICATION
                or proof.get("terrain_assets") != published
                or proof.get("source_inputs_sha256") != input_sha
                or proof.get("workspace_sha256") != _sha(workspace)
                or _sha(receipt) != head_doc.get("receipt_sha256")):
            raise RevisionBuildError("mixed K27 E2 consumer source/product identity changed")
        k27_proof = {"receipt_sha256": _sha(receipt),
                     "terrain_asset_count": len(published),
                     "qualification": consumer.MIXED_E2_QUALIFICATION}
    if (_sha(source) != source_sha or source_inputs.fingerprint(bridge.load_source(source), source) != input_sha
            or _sha(head_path) != head_sha):
        raise RevisionBuildError("mixed E2 source/HEAD changed during read-only inspection")
    result = {
        "schema": "EDF6_MAP_MIXED_E2_INSPECTION_V1",
        "status": "PASS_E2_MIXED_CURRENT_READ_ONLY",
        "qualification": "SOURCE_OWNED_R82_E2_ONLY__NO_MISSION_BUNDLE_ADOPTION",
        "project_id": project["id"], "map_family": project["map_family"],
        "source": str(source), "source_sha256": source_sha,
        "source_inputs_sha256": input_sha,
        "workspace": str(workspace), "workspace_sha256": _sha(workspace),
        "build_dir": str(build_dir), "head_sha256": head_sha,
        "resource_count": sum(roles.values()), "resource_roles": dict(sorted(roles.items())),
        "mission_bundle": "REFUSED_UNQUALIFIED_MIXED_FIELD_E2",
    }
    if k27_proof is not None:
        result["k27_consumer"] = k27_proof
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "inspect-mixed-e2"))
    parser.add_argument("source", type=Path)
    parser.add_argument("--backend", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--initial-build", type=Path, required=True)
    parser.add_argument("--revisions-root", type=Path, required=True)
    parser.add_argument("--game-root", type=Path)
    parser.add_argument("--native-cache-v2", type=Path)
    parser.add_argument("--allow-mixed-fmep-offline", action="store_true",
                        help="explicit source-matched experimental Field+Static R82 revision; never Mission/Bundle-adoptable")
    parser.add_argument("--receipt", type=Path, help="one-time, atomic Godot background-job completion receipt")
    args = parser.parse_args()
    if args.command == "inspect-mixed-e2" and args.receipt:
        parser.exit(2, "K40 mixed E2 inspection is read-only; no completion receipt can be written\n")
    # Refuse a redirected receipt before invoking the expensive Map Build:
    # otherwise an invalid completion path could still publish a new HEAD.
    if args.receipt and source_inputs._has_symlink_component(args.receipt):
        parser.exit(2, "K40 Map revision build refused: unsafe symlink/junction receipt path\n")
    try:
        if args.command == "inspect-mixed-e2":
            result = inspect_mixed_e2(args.source, args.backend, args.initial_build,
                                      args.revisions_root,
                                      allow_mixed_fmep_offline=args.allow_mixed_fmep_offline)
        else:
            result = build(args.source, args.backend, args.initial_build,
                           args.revisions_root, args.game_root, args.native_cache_v2,
                           allow_mixed_fmep_offline=args.allow_mixed_fmep_offline)
    except (RevisionBuildError, OSError, ValueError, KeyError,
            bridge.BridgeError, consumer.ConsumerReceiptError,
            terrain_rebuild.TerrainRebuildError) as exc:
        if args.receipt:
            try:
                _write_cli_receipt(args.receipt, {
                    "schema": SCHEMA, "status": "FAIL", "error": str(exc)[:16384]})
            except (OSError, ValueError) as receipt_exc:
                parser.exit(2, "K40 Map revision build refused: " + str(exc) +
                            "; completion receipt failed: " + str(receipt_exc) + "\n")
        parser.exit(2, "K40 Map revision build refused: " + str(exc) + "\n")
    if args.receipt:
        try:
            _write_cli_receipt(args.receipt, result)
        except (OSError, ValueError) as exc:
            parser.exit(2, "K40 Map revision completion receipt failed: " + str(exc) + "\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

