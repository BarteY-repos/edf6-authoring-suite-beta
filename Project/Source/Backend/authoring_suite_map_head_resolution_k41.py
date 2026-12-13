#!/usr/bin/env python3
"""K41/K49 read-only, identity-pinned Map head -> Mission/Bundle.

No build, source export, map selection, mission rebind or Bundle mutation occurs
here. Consumers must explicitly adopt the returned verified Workspace through
their existing MapRef reconciliation or Bundle registry refresh actions.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import authoring_suite_map_bridge as bridge
import authoring_suite_map_revision_build as revisions
import authoring_suite_terrain3d_consumer_receipt as consumer

SCHEMA = "EDF6_MAP_HEAD_RESOLUTION_K41_V1"


class HeadResolutionError(ValueError):
    pass


def resolve(source_path: Path, backend: Path, initial_build: Path,
            revisions_root: Path, expected_project_id: str,
            expected_map_family: str) -> dict:
    """Resolve only a fully current, K28-verified head of the expected map."""
    # Resolve only after rejecting links in every input component.  A linked
    # Maps/ ancestor is otherwise erased by source_path.resolve(), allowing
    # an aliased Map Source to satisfy canonical identity checks.
    if any(revisions.source_inputs._has_symlink_component(path)
           for path in (source_path, backend, initial_build, revisions_root)):
        raise HeadResolutionError("symlinked source/backend/build root")
    source = source_path.resolve(strict=True)
    backend = backend.resolve(strict=True)
    initial = initial_build.absolute()
    root = revisions_root.absolute()
    if (not expected_project_id or not expected_map_family
            or expected_project_id in (".", "..")
            or "/" in expected_project_id or "\\" in expected_project_id
            or source.name != "map_source.poc.json"
            or source.parent.name != expected_project_id
            or source.parent.parent.name != "Maps"
            or initial != source.parent / "Build"
            or root != source.parent.parent.parent / "MapBuildRevisions" / expected_project_id
            or not (backend / "edf6_map_tools").is_dir()):
        raise HeadResolutionError("unowned source/build path or project identity")
    source_doc = bridge.load_source(source)
    project = source_doc["project"]
    if (project["id"] != expected_project_id
            or project["map_family"] != expected_map_family):
        raise HeadResolutionError("Mission/Bundle map identity differs from Map Source")
    if project.get("allow_mixed_fmep_offline") is True:
        # K40 can now preserve a real mixed FMEP build for authoring E2, but
        # no Field+Static runtime/visual qualification exists yet. Even a
        # source with a forged ordinary head must not cross this boundary.
        raise HeadResolutionError("mixed Field+Static E2 map is not qualified for Mission/Bundle adoption")
    # K69: also pin the saved Godot .tscn for Terrain3D/K28 map heads.
    # General K49 heads already compare the K50 input fingerprint below;
    # the extra owner gate is intentionally read-only and backward-compatible.
    if "authoring_scene_path" in project or "authoring_scene_sha256" in project:
        try:
            revisions.source_inputs.fingerprint(source_doc, source)
        except revisions.source_inputs.SourceInputError as exc:
            raise HeadResolutionError("K69 saved Map Source scene changed/missing; save, export and rebuild the map") from exc
    head_path = source.parent / revisions.REGISTRY_NAME
    head = revisions._read_head(head_path, source, initial, root, project)
    if head is None:
        raise HeadResolutionError("no K40 head; build the published map explicitly")
    build_dir, head_sha = head
    if revisions._sha(head_path) != head_sha:
        raise HeadResolutionError("K40 head changed during current map resolution")
    head_doc = json.loads(head_path.read_text(encoding="utf-8"))
    if head_doc.get("build_kind") in (revisions.MIXED_FMEP_E2_KIND,
                                       revisions.MIXED_K27_FMEP_E2_KIND):
        raise HeadResolutionError("experimental mixed FMEP E2 head cannot be adopted by Mission/Bundle")
    if head_doc.get("build_kind") in ("GENERAL_MAP_SOURCE_K49",
                                       revisions.MIXED_BUNDLE_FMEP_KIND,
                                       revisions.MIXED_K27_FMEP_BUNDLE_KIND):
        if head_doc.get("build_kind") in (revisions.MIXED_BUNDLE_FMEP_KIND,
                                           revisions.MIXED_K27_FMEP_BUNDLE_KIND):
            if (project.get("allow_mixed_fmep_bundle") is not True
                    or project.get("allow_experimental_fmep") is not True):
                raise HeadResolutionError("mixed FMEP bundle head lacks current Map Source opt-in")
            if head_doc.get("build_kind") == revisions.MIXED_K27_FMEP_BUNDLE_KIND:
                proof = consumer.verify_receipt(build_dir / consumer.FILENAME)
                if (proof.get("mixed_field_qualification") != consumer.MIXED_BUNDLE_QUALIFICATION
                        or proof["map_source_sha256"] != revisions._sha(source)):
                    raise HeadResolutionError("mixed K27 bundle K28 receipt mismatch")
        source_sha = head_doc["map_source_sha256"]
        if source_sha != revisions._sha(source):
            raise HeadResolutionError("K49 general Map Source changed after build; rebuild explicitly")
        input_sha = head_doc.get("source_inputs_sha256")
        if not isinstance(input_sha, str):
            raise HeadResolutionError("K49 general head lacks K50 source input proof; rebuild explicitly")
        try:
            current_inputs = revisions.source_inputs.fingerprint(source_doc, source)
        except revisions.source_inputs.SourceInputError as exc:
            raise HeadResolutionError("K50 source input missing after build; rebuild explicitly") from exc
        if current_inputs != input_sha:
            raise HeadResolutionError("K50 source input changed after build; rebuild explicitly")
        # _read_head already validated the bound Workspace V1, actual resources,
        # BUILD_REPORT PASS, project identity and stored Workspace SHA.
    else:
        receipt_path = build_dir / consumer.FILENAME
        proof = consumer.verify_receipt(receipt_path)
        if not isinstance(proof.get("source_inputs_sha256"), str):
            raise HeadResolutionError("legacy K28 head lacks K50 transitive source proof; rebuild before Mission/Bundle adoption")
        if (proof["map_source_path"] != str(source)
                or proof["project_id"] != expected_project_id
                or proof["map_family"] != expected_map_family
                or proof["map_source_sha256"] != revisions._sha(source)):
            raise HeadResolutionError("K28 receipt not current for canonical map")
        source_sha = proof["map_source_sha256"]
    workspace = build_dir / "EDF6_MAP_TOOLS_WORKSPACE.json"
    return {
        "schema": SCHEMA,
        "status": "PASS_CURRENT_READ_ONLY",
        "project_id": expected_project_id,
        "map_family": expected_map_family,
        "source": str(source),
        "source_sha256": source_sha,
        "workspace": str(workspace),
        "workspace_sha256": revisions._sha(workspace),
        "build_dir": str(build_dir),
        "head_sha256": head_sha,
        "adoption": "EXPLICIT_MISSION_OR_BUNDLE_ACTION_ONLY",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("resolve",))
    parser.add_argument("source", type=Path)
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--initial-build", type=Path, required=True)
    parser.add_argument("--revisions-root", type=Path, required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--map-family", required=True)
    args = parser.parse_args()
    try:
        result = resolve(args.source, args.backend, args.initial_build,
                         args.revisions_root, args.project_id, args.map_family)
    except (OSError, ValueError, KeyError, TypeError,
            bridge.BridgeError, consumer.ConsumerReceiptError) as exc:
        parser.exit(2, "K41 map head resolution refused: " + str(exc) + "\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

