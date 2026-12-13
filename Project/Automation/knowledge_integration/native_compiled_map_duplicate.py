#!/usr/bin/env python3
"""Bounded source-lost R82 MAPB/MAPO instance duplication using existing R82.

This is the first NAT-13 structural *compiled-authored* product slice.  It
reuses the retained native_reuse_v2 profile extractor, MAPB/MAPO append
builders and MARC writer; it is NOT a generic original retail map editor.
Only a verified one-slot, zero-p58/T50-edge source profile is admitted.
Output is always a new complete compiled family with an external receipt.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile

from native_compiled_map_export import ExportError, _preflight, _source_inventory
from native_compiled_only_fixture import _file_info
from native_mac_transform_patch import _parse_mac_mapb, _vec3


SCHEMA = "EDF6_NAT13_R82_COMPILED_DUPLICATE_V1"
MULTI_SCHEMA = "EDF6_NAT13_R82_COMPILED_MULTI_DUPLICATE_V1"
RELINK_SCHEMA = "EDF6_NAT13_R82_COMPILED_RELINK_EXISTING_MODELS_V1"
INSTANCE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
MAX_BOUNDED_PLACEMENTS = 4096
MAX_BATCH_DUPLICATES = 32


def _builders(backend_root: Path | None):
    # The shipped repository already owns these generators.  An optional
    # explicit backend path permits testing the independently archived R82HF2.
    if backend_root is None:
        backend_root = (Path(__file__).resolve().parents[2] / "Source" / "Backend" /
                        "edf6_map_tools" / "Backend" / "Backends" / "native_reuse_v2")
    if not all((backend_root / name).is_file()
               for name in ("scene_builder.py", "native_mapo_templates.py")):
        raise ExportError("existing R82 native_reuse_v2 source is missing")
    # Import the actual maintained owner rather than copying its binary logic.
    sys.path.insert(0, str(backend_root))
    try:
        import scene_builder
        import native_mapo_templates
        from marc_tool import MarcBlock, parse_marc, build_marc
    except ImportError as exc:
        raise ExportError("existing R82 builder dependencies are unavailable") from exc
    if not hasattr(native_mapo_templates, "extract_placement_profile"):
        raise ExportError("R82 native source lacks restored per-T2 profile extraction")
    return scene_builder, native_mapo_templates, MarcBlock, parse_marc, build_marc


def _fingerprint(data: bytes) -> dict:
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def duplicate(source: Path, receipt_path: Path, destination: Path, manifest: Path,
              source_index: int, instance_id: str, position: list[float],
              rotation_deg: list[float] | None = None, dry_run: bool = False,
              backend_root: Path | None = None) -> dict:
    """Existing one-object API and receipt remain backward compatible."""
    return _duplicate_batch(
        source, receipt_path, destination, manifest,
        [{"source_index": source_index, "instance_id": instance_id,
          "position": position, "rotation_deg": rotation_deg}],
        backend_root=backend_root, dry_run=dry_run, single=True)


def duplicate_many(source: Path, receipt_path: Path, destination: Path, manifest: Path,
                   additions: list[dict], backend_root: Path | None = None,
                   dry_run: bool = False) -> dict:
    """Append 1..32 verified existing native asset placements in one R82 build.

    Each donor index is relative to the immutable *original* MAPB, not
    intermediate appended outputs. No arbitrary asset or geometry insertion.
    """
    return _duplicate_batch(source, receipt_path, destination, manifest,
                            additions, backend_root=backend_root, dry_run=dry_run,
                            single=False)


def relink_existing_models(source: Path, receipt_path: Path, destination: Path,
                           manifest: Path, relinks: list[dict],
                           backend_root: Path | None = None,
                           dry_run: bool = False,
                           allow_retained_orphan: bool = False) -> dict:
    """Switch an existing placement to an already-bound R82 MODEL owner.

    Rehomes only T2->T1 and MAPO object->slot-ref pointers. Donors are always
    read from the immutable original, even when simultaneously retargeted.
    No new mesh, RAB/MAD asset, owner rows, second writer or retail claim.
    """
    _preflight(source, receipt_path, None, destination, manifest)
    receipt, originals, mac_name = _source_inventory(source, receipt_path)
    provenance = receipt.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("mode") != "AUTHORED_R82_REPORT_BOUND":
        raise ExportError("native model relink requires receipt-bound authored R82 source")
    if not isinstance(relinks, list) or not 1 <= len(relinks) <= MAX_BATCH_DUPLICATES:
        raise ExportError("model relink requires 1–32 source-bound target/donor pairs")
    mac = (source / mac_name).read_bytes()
    _, _, before = _parse_mac_mapb(mac)
    targets = set()
    checked = []
    for row in relinks:
        if (not isinstance(row, dict) or set(row) != {"target_index", "donor_index"} or
                type(row["target_index"]) is not int or type(row["donor_index"]) is not int):
            raise ExportError("model relink requires exact target_index and donor_index integers")
        target, donor = row["target_index"], row["donor_index"]
        if (not 0 <= target < len(before) or not 0 <= donor < len(before) or
                target == donor or target in targets):
            raise ExportError("model relink target/donor is repeated, self-linked or out of bounds")
        targets.add(target)
        checked.append((target, donor))
    builder, native, MarcBlock, parse_marc, build_marc = _builders(backend_root)
    _, blocks = parse_marc(mac)
    names = [e.name.casefold() for e in blocks]
    if names.count("map.mapb") != 1 or names.count("map.mapo") != 1:
        raise ExportError("exactly one native MAPB/MAPO pair required")
    original_mb = blocks[names.index("map.mapb")].payload
    original_mo = blocks[names.index("map.mapo")].payload
    t1o, t1c, t2o, t2c, t1s, t2s = native._mapb_shape(original_mb)
    sh = native._mapo_shape(original_mo)
    if (t2c != len(before) or sh["object_count"] != t2c or
            sh["c50"] != t2c or sh["c58"] != 0):
        raise ExportError("noncanonical native owner/object/T50 cardinality")
    profiles = [native.extract_placement_profile(original_mb, original_mo, t2_index=i)
                for i in range(t2c)]
    parents = []
    slots = []
    for i, profile in enumerate(profiles):
        if (len(profile["slots"]) != 1 or profile["p58_groups"] or
                profile["t50"]["piece_count"] or profile["t50"]["rows"]):
            raise ExportError("model relink rejects collision groups, T50 edges or multiple slots")
        slot = profile["slots"][0]
        cross = slot.get("color_10")
        if isinstance(cross, dict) and cross.get("kind") == "slotrow":
            raise ExportError("cross-slot native owner pointer is unsupported")
        slots.append(slot["source_slot_index"])
        field = t2o + i * t2s
        pointer = field + struct.unpack_from("<i", original_mb, field)[0]
        if (pointer < t1o or pointer >= t1o + t1c * t1s or
                (pointer - t1o) % t1s):
            raise ExportError("native parent pointer does not target T1")
        parents.append((pointer - t1o) // t1s)
    for target, donor in checked:
        if (profiles[target]["t2"]["template_sha256"] !=
                profiles[donor]["t2"]["template_sha256"] or
                profiles[target]["t50"]["template_sha256"] !=
                profiles[donor]["t50"]["template_sha256"]):
            raise ExportError("source and donor native instance/T50 layouts are incompatible")
    original_parent_users = Counter(parents)
    original_slot_users = Counter(slots)
    resulting_parents = Counter(parents)
    resulting_slots = Counter(slots)
    for target, donor in checked:
        resulting_parents[parents[target]] -= 1
        resulting_parents[parents[donor]] += 1
        resulting_slots[slots[target]] -= 1
        resulting_slots[slots[donor]] += 1
    orphans = (any(resulting_parents[k] == 0 for k in original_parent_users) or
               any(resulting_slots[k] == 0 for k in original_slot_users))
    if orphans and not allow_retained_orphan:
        raise ExportError("model relink would orphan native T1/slot owner; explicit opt-in required")
    revised_mb = bytearray(original_mb)
    revised_mo = bytearray(original_mo)
    for target, donor in checked:
        t2_field = t2o + target * t2s
        struct.pack_into("<i", revised_mb, t2_field,
                         t1o + parents[donor] * t1s - t2_field)
        object_row = sh["object_offset"] + target * 28
        donor_object_row = sh["object_offset"] + donor * 28
        ref_field = donor_object_row + struct.unpack_from("<i", original_mo, donor_object_row + 4)[0]
        if (ref_field < sh["ref_offset"] or
                ref_field >= sh["ref_offset"] + sh["ref_count"] * 4 or
                (ref_field - sh["ref_offset"]) % 4):
            raise ExportError("donor MAPO native ref does not resolve to the exact slot-ref table")
        struct.pack_into("<i", revised_mo, object_row + 4, ref_field - object_row)
    try:
        new_mb, mb_report = builder.build_mapb_product(
            bytes(revised_mb), {"profiles": {}, "reserved_native_t2_tokens": []},
            [], [], "NAT13_RELINK_EXISTING_MODEL")
        new_mo, mo_report = builder.build_mapo_product(
            bytes(revised_mo), {"profiles": {}}, [])
        rewritten = [MarcBlock(e.name,
                     new_mb if e.name.casefold() == "map.mapb" else
                     new_mo if e.name.casefold() == "map.mapo" else e.payload,
                     e.u1, e.u2, e.u3) for e in blocks]
        new_mac = build_marc(rewritten)
        _, rebuilt_blocks = parse_marc(new_mac)
        _, _, after = _parse_mac_mapb(new_mac)
    except (ValueError, OverflowError, IndexError, KeyError, struct.error) as exc:
        raise ExportError(f"existing R82 builder rejected native owner relink: {exc}") from exc
    if len(after) != len(before):
        raise ExportError("native model relink unexpectedly changed placement count")
    target_donors = dict(checked)
    for i in range(len(after)):
        newer = native.extract_placement_profile(new_mb, new_mo, t2_index=i)
        expected_owner = profiles[target_donors[i]] if i in target_donors else profiles[i]
        expected_instance = profiles[i]
        old = before[i]
        expected_asset = before[target_donors[i]]["asset_name"] if i in target_donors else old["asset_name"]
        if (after[i]["asset_name"] != expected_asset or
                after[i]["position"] != old["position"] or
                after[i]["rotation_deg"] != old["rotation_deg"] or
                newer["t1"]["template_sha256"] != expected_owner["t1"]["template_sha256"] or
                newer["slot_pattern_sha256"] != expected_owner["slot_pattern_sha256"] or
                newer["t2"]["template_sha256"] != expected_instance["t2"]["template_sha256"] or
                newer["t50"]["template_sha256"] != expected_instance["t50"]["template_sha256"]):
            raise ExportError(f"native owner relink changed unselected placement semantics #{i}")
        old_token = original_mb[t2o+i*t2s+0x34:t2o+i*t2s+0x44]
        new_t2o = native._mapb_shape(new_mb)[2]
        if old_token != new_mb[new_t2o+i*t2s+0x34:new_t2o+i*t2s+0x44]:
            raise ExportError("native relink unexpectedly changed instance identity token")
    new_shape = native._mapo_shape(new_mo)
    if (new_shape["object_count"] != t2c or new_shape["slot_count"] != sh["slot_count"] or
            native._mapb_shape(new_mb)[1] != t1c or len(blocks) != len(rebuilt_blocks)):
        raise ExportError("native model relink changed existing owner/table cardinality")
    for old, new in zip(blocks, rebuilt_blocks):
        if ((old.name, old.u1, old.u2, old.u3) != (new.name, new.u1, new.u2, new.u3) or
                (old.name.casefold() not in ("map.mapb", "map.mapo") and
                 old.payload != new.payload)):
            raise ExportError("model relink modified unrelated MARC content or block identity")
    output_files = dict(originals)
    output_files[mac_name] = _fingerprint(new_mac)
    report = {
        "schema": RELINK_SCHEMA,
        "status": ("R82_AUTHORED_ONLY_RELINK_RETAINED_ORPHAN_NOT_GAME_QUALIFIED" if orphans
                   else "R82_AUTHORED_ONLY_RELINK_SHARED_OWNERS_NOT_RETAIL_QUALIFIED"),
        "source_receipt_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        "source_provenance": provenance,
        "source_resources": originals, "output_resources": output_files,
        "changed_files": [mac_name], "changed_marc_blocks": ["map.mapb", "map.mapo"],
        "source_placement_count": len(before), "output_placement_count": len(after),
        "relinks": [{"target_index": t, "donor_index": d,
                      "previous_asset": before[t]["asset_name"],
                      "relinked_asset": before[d]["asset_name"]} for t, d in checked],
        "mapb_output": mb_report, "mapo_output": mo_report,
        "existing_placement_transforms_and_tokens_preserved": True,
        "all_other_placement_semantics_preserved": True,
        "external_companions_byte_identical": True,
        "unrelated_marc_payloads_unchanged": True,
        "inactive_source_owner_rows_retained": orphans,
        "orphan_cleanup_performed": False,
        "original_retail_input_supported": False,
        "godot_structural_action_connected": False,
        "edf6_game_qualification": False,
    }
    if dry_run:
        return report
    staging = Path(tempfile.mkdtemp(prefix="nat13_relink_pending_", dir=destination.parent))
    try:
        for name, info in originals.items():
            target = staging / name
            if name == mac_name:
                with target.open("xb") as f:
                    f.write(new_mac)
            else:
                shutil.copyfile(source / name, target)
            if _file_info(target) != output_files[name]:
                raise ExportError(f"staged model relink resource hash changed: {name}")
            if _file_info(source / name) != info:
                raise ExportError(f"original model relink resource drifted: {name}")
        if destination.exists() or manifest.exists():
            raise ExportError("native model relink output was claimed before publication")
        staging.rename(destination)
        with manifest.open("x", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return report


def _duplicate_batch(source: Path, receipt_path: Path, destination: Path, manifest: Path,
                     additions: list[dict], *, backend_root: Path | None,
                     dry_run: bool, single: bool) -> dict:
    _preflight(source, receipt_path, None, destination, manifest)
    receipt, originals, mac_name = _source_inventory(source, receipt_path)
    provenance = receipt.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("mode") != "AUTHORED_R82_REPORT_BOUND":
        raise ExportError("structural duplicate requires a verified authored R82 compiled-only source")
    if (not isinstance(additions, list) or not 1 <= len(additions) <= MAX_BATCH_DUPLICATES or
            (single and len(additions) != 1)):
        raise ExportError("native batch Duplicate requires 1..32 additions")
    mac = (source / mac_name).read_bytes()
    _, _, before = _parse_mac_mapb(mac)
    if len(before) + len(additions) > MAX_BOUNDED_PLACEMENTS:
        raise ExportError("native batch placement count exceeds bounded MAPB limit")
    checked = []
    seen_ids = set()
    for entry in additions:
        keys = {"source_index", "instance_id", "position", "rotation_deg"}
        if not isinstance(entry, dict) or set(entry) != keys:
            raise ExportError("native batch addition has unsupported fields")
        source_index, instance_id = entry["source_index"], entry["instance_id"]
        if (type(source_index) is not int or not 0 <= source_index < len(before) or
                not isinstance(instance_id, str) or not INSTANCE_RE.fullmatch(instance_id) or
                instance_id.casefold() in seen_ids):
            raise ExportError("native batch donor index or unique instance ID is invalid")
        seen_ids.add(instance_id.casefold())
        pos = _vec3(entry["position"], "position")
        rot = (_vec3(entry["rotation_deg"], "rotation_deg")
               if entry["rotation_deg"] is not None else tuple(before[source_index]["rotation_deg"]))
        checked.append((source_index, instance_id, list(pos), list(rot)))

    builder, mapo, MarcBlock, parse_marc, build_marc = _builders(backend_root)
    _, blocks = parse_marc(mac)
    names = [entry.name.casefold() for entry in blocks]
    if names.count("map.mapb") != 1 or names.count("map.mapo") != 1:
        raise ExportError("exactly one MAPB and one MAPO block required")
    original_mapb = blocks[names.index("map.mapb")].payload
    original_mapo = blocks[names.index("map.mapo")].payload
    shape = mapo._mapo_shape(original_mapo)
    if (shape["c58"] != 0 or shape["object_count"] != len(before) or
            shape["c50"] != len(before)):
        raise ExportError("nontrivial p58 or mismatched native ownership graph is not supported")

    # No silent normalization of existing placements: all source-native semantic
    # hashes must survive the structural rewrite, not just positions.
    source_profiles = []
    for index in range(len(before)):
        source_profiles.append(mapo.extract_placement_profile(
            original_mapb, original_mapo, t2_index=index))
    profiles = {}
    profile_ids = []
    transforms = []
    models = []
    for source_index, instance_id, pos, rot in checked:
        profile = dict(source_profiles[source_index])
        if (len(profile["slots"]) != 1 or profile["p58_groups"] or
                profile["t50"]["piece_count"] != 0 or
                profile["t50"]["rows"]):
            raise ExportError("selected placement has nontrivial native slot/collision/T50 structure")
        model = profile["t1"]["strings"].get("model")
        if not isinstance(model, str) or not model:
            raise ExportError("selected source model is unresolved")
        profile["display_model"] = model
        profile_id = profile["profile_template_sha256"]
        profiles[profile_id] = profile
        profile_ids.append(profile_id)
        transforms.append({"id": instance_id, "position": pos, "rotation_deg": rot})
        models.append(model)
    source_mb_shape = mapo._mapb_shape(original_mapb)
    if source_mb_shape[3] != len(before) or source_mb_shape[5] != 72:
        raise ExportError("unsupported source MAPB layout")
    t2_offset = source_mb_shape[2]
    tokens = [original_mapb[t2_offset+i*72+0x34:t2_offset+i*72+0x44].hex()
              for i in range(len(before))]
    cache = {"profiles": profiles, "reserved_native_t2_tokens": tokens}
    project_identity = "EDF6_NAT13_" + hashlib.sha256(mac).hexdigest()[:24]
    try:
        new_mb, mb_report = builder.build_mapb_product(
            original_mapb, cache, profile_ids, transforms, project_identity)
        new_mo, mo_report = builder.build_mapo_product(original_mapo, cache, profile_ids)
        rewritten = [MarcBlock(entry.name,
                   new_mb if entry.name.casefold() == "map.mapb" else
                   (new_mo if entry.name.casefold() == "map.mapo" else entry.payload),
                   entry.u1, entry.u2, entry.u3) for entry in blocks]
        new_mac = build_marc(rewritten)
        _, rebuilt_blocks = parse_marc(new_mac)
        _, _, after = _parse_mac_mapb(new_mac)
    except (ValueError, OverflowError, IndexError, KeyError, struct.error) as exc:
        raise ExportError(f"existing R82 structural builder refused source: {exc}") from exc

    if len(after) != len(before) + len(checked):
        raise ExportError("output did not add exactly the requested native placements")
    added_records = []
    for k, ((source_index, instance_id, pos, rot), model) in enumerate(zip(checked, models)):
        record = after[len(before) + k]
        if record["asset_name"] != model:
            raise ExportError("appended native asset identity changed")
        expected_native = tuple(struct.unpack("<6f", struct.pack("<6f", *(pos + rot))))
        if tuple(record["position"] + record["rotation_deg"]) != expected_native:
            raise ExportError("added transform was not preserved as native float32")
        added_profile = mapo.extract_placement_profile(
            new_mb, new_mo, t2_index=len(before) + k)
        donor_profile = source_profiles[source_index]
        if (added_profile["t1"]["template_sha256"] != donor_profile["t1"]["template_sha256"] or
                added_profile["slot_pattern_sha256"] != donor_profile["slot_pattern_sha256"] or
                added_profile["t50"]["template_sha256"] != donor_profile["t50"]["template_sha256"]):
            raise ExportError("added native MAPB/MAPO profile differs from its donor")
        added_records.append({
            "source_index": source_index, "added_index": len(before) + k,
            "added_asset": model, "instance_id": instance_id,
            "new_position": record["position"], "new_rotation_deg": record["rotation_deg"],
        })
    for i, (was, now) in enumerate(zip(before, after)):
        if any(was[key] != now[key] for key in ("asset_name", "position", "rotation_deg")):
            raise ExportError(f"existing placement {i} transform or asset changed")
        # Profile identities exclude relocated pointer values, proving actual
        # T1/T2, slot and T50 content survived the R82 binary rebuild.
        newer = mapo.extract_placement_profile(new_mb, new_mo, t2_index=i)
        older = source_profiles[i]
        if (newer["t1"]["template_sha256"] != older["t1"]["template_sha256"] or
                newer["t2"]["template_sha256"] != older["t2"]["template_sha256"] or
                newer["slot_pattern_sha256"] != older["slot_pattern_sha256"] or
                newer["t50"]["template_sha256"] != older["t50"]["template_sha256"]):
            raise ExportError(f"existing placement {i} native structural identity changed")
    if mapo._mapo_shape(new_mo)["object_count"] != len(after):
        raise ExportError("MAPO and MAPB new record counts disagree")
    for a, b in zip(blocks, rebuilt_blocks):
        if (a.name, a.u1, a.u2, a.u3) != (b.name, b.u1, b.u2, b.u3):
            raise ExportError("MARC block identity/flags changed")
        if a.name.casefold() not in ("map.mapb", "map.mapo") and a.payload != b.payload:
            raise ExportError(f"unrelated MARC block altered: {a.name}")
    if len(rebuilt_blocks) != len(blocks):
        raise ExportError("MARC block count changed")

    output_files = dict(originals)
    output_files[mac_name] = _fingerprint(new_mac)
    report = {
        "schema": SCHEMA if single else MULTI_SCHEMA,
        "status": ("R82_COMPILED_ONLY_SINGLE_DUPLICATE_NOT_RETAIL_QUALIFIED" if single
                   else "R82_COMPILED_ONLY_MULTI_DUPLICATE_NOT_RETAIL_QUALIFIED"),
        "source_receipt_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        "source_provenance": provenance,
        "source_resources": originals, "output_resources": output_files,
        "changed_files": [mac_name], "changed_marc_blocks": ["map.mapb", "map.mapo"],
        "source_placement_count": len(before), "output_placement_count": len(after),
        "mapb_output": mb_report, "mapo_output": mo_report,
        "existing_records_unchanged_semantically": True,
        "unrelated_marc_payloads_unchanged": True,
        "external_companions_byte_identical": True,
        "original_retail_input_supported": False,
        "godot_structural_action_connected": False,
        "edf6_game_qualification": False,
    }
    if single:
        report.update(added_records[0])
    else:
        report["additions"] = added_records
    if dry_run:
        return report
    staging = Path(tempfile.mkdtemp(prefix="nat13_duplicate_pending_", dir=destination.parent))
    try:
        for name, old_info in originals.items():
            staged = staging / name
            if name == mac_name:
                with staged.open("xb") as f:
                    f.write(new_mac)
            else:
                shutil.copyfile(source / name, staged)
            if _file_info(staged) != output_files[name]:
                raise ExportError(f"staged structural product drift: {name}")
            if _file_info(source / name) != old_info:
                raise ExportError(f"source drift while building structural product: {name}")
        for name, old_info in originals.items():
            if _file_info(source / name) != old_info:
                raise ExportError(f"source changed before structural publication: {name}")
        if destination.exists() or manifest.exists():
            raise ExportError("output claimed during structural staging")
        staging.rename(destination)
        with manifest.open("x", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiled-dir", type=Path, required=True)
    ap.add_argument("--source-receipt", type=Path, required=True)
    ap.add_argument("--source-index", type=int, required=True)
    ap.add_argument("--instance-id", required=True)
    ap.add_argument("--position", nargs=3, required=True, type=float, metavar=("X", "Y", "Z"))
    ap.add_argument("--rotation-deg", nargs=3, type=float, metavar=("RX", "RY", "RZ"))
    ap.add_argument("--destination", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--backend-root", type=Path, help="Existing R82 native_reuse_v2 source (test recovery)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        report = duplicate(args.compiled_dir, args.source_receipt, args.destination,
                           args.manifest, args.source_index, args.instance_id,
                           args.position, args.rotation_deg, args.dry_run, args.backend_root)
    except (ExportError, ValueError, OSError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "REFUSED", "reason": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
