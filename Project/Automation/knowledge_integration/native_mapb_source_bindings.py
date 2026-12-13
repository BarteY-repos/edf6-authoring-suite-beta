#!/usr/bin/env python3
"""NAT-09.2: read-only compiled EDF6 placement identity for a future Godot scene.

Consumes the existing NAT-09.1 fixture receipt, K8 MAPB reader, and optional
existing R82 MAPO census. It is NOT an importer, parser replacement, mesh
editor, or an authorization to rewrite arbitrary native binaries.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
import struct

from native_mac_transform_patch import PatchError, _parse_mac_mapb


SCHEMA = "EDF6_NAT092_MAPB_SOURCE_BINDINGS_V3"
FIXTURE_SCHEMA = "EDF6_NAT09_COMPILED_ONLY_FIXTURE_V1"
SUPPORTED_OPERATIONS = frozenset({"READ", "TRANSFORM_PROJECTION_ONLY"})


class BindingError(ValueError):
    pass


def _canonical_sha(data: object) -> str:
    blob = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _checked_resources(receipt: dict, mac_name: str, mac: bytes) -> dict:
    if not isinstance(receipt, dict) or receipt.get("schema") != FIXTURE_SCHEMA:
        raise BindingError("unsupported NAT-09.1 compiled-only receipt")
    if receipt.get("status") != "INPUT_INVENTORY_PASS_NOT_IMPORT_QUALIFICATION":
        raise BindingError("fixture inventory status is not PASS")
    resources = receipt.get("resources")
    if not isinstance(resources, dict) or not resources or len(resources) > 2048:
        raise BindingError("invalid fixture resource inventory")
    if any(not isinstance(k, str) or Path(k).name != k or "\\" in k for k in resources):
        raise BindingError("invalid resource filename in fixture")
    if len({k.casefold() for k in resources}) != len(resources):
        raise BindingError("case-ambiguous fixture resource names")
    for name, info in resources.items():
        if not isinstance(info, dict) or type(info.get("bytes")) is not int or info["bytes"] <= 0:
            raise BindingError(f"invalid size for {name}")
        digest = info.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise BindingError(f"invalid resource SHA for {name}")
    if mac_name not in resources or not mac_name.upper().endswith(".MAC"):
        raise BindingError("selected MAC absent from fixture receipt")
    expected = resources[mac_name]
    actual_sha = hashlib.sha256(mac).hexdigest()
    if len(mac) != expected["bytes"] or actual_sha != expected["sha256"]:
        raise BindingError("source MAC SHA/size drift from fixture receipt")
    other_mac = [n for n in resources if n.upper().endswith(".MAC") and n != mac_name]
    if other_mac:
        raise BindingError("ambiguous multiple source MAC files")
    return resources


def scan_with_existing_r82(mac: bytes, mac_name: str, scanner) -> dict:
    """SHA-bind the existing R82 reader's report to precisely these MAC bytes."""
    result = scanner(mac, "MAP/" + mac_name)
    if not isinstance(result, dict):
        raise BindingError("existing R82 scanner returned no report")
    return {**result, "source_mac_sha256": hashlib.sha256(mac).hexdigest()}


def _checked_mapo(mapo_report: dict | None, placements: list[dict],
                  mac_name: str, mac_sha256: str, mapb_offset: int,
                  mac: bytes) -> tuple[str, dict, list[dict] | None]:
    if mapo_report is None:
        return "UNVERIFIED", {}, None
    if not isinstance(mapo_report, dict):
        raise BindingError("invalid R82 MAPO scanner report")
    if mapo_report.get("source_mac_sha256") != mac_sha256:
        raise BindingError("R82 scanner source SHA mismatch")
    if mapo_report.get("status") != "PASS" or mapo_report.get("placement_warnings") != []:
        raise BindingError("R82 MAPO scanner did not prove unambiguous placement ownership")
    placement_count = len(placements)
    if mapo_report.get("placement_count") != placement_count or mapo_report.get("mapo_object_count") != placement_count:
        raise BindingError("MAPB/MAPO placement owner count mismatch")
    if mapo_report.get("map_family") != Path(mac_name).stem:
        raise BindingError("R82 MAPO scanner map family mismatch")
    families = mapo_report.get("model_families")
    if not isinstance(families, list):
        raise BindingError("R82 model family census missing")
    by_name = {}
    model_counts = {}
    for family in families:
        if not isinstance(family, dict) or not isinstance(family.get("model"), str):
            raise BindingError("invalid R82 model family")
        key = family["model"].casefold()
        if key in by_name:
            raise BindingError("ambiguous R82 model family")
        if type(family.get("placements")) is not int or family["placements"] < 0:
            raise BindingError("R82 model family placement count missing")
        by_name[key] = family
        model_counts[key] = family["placements"]
    if Counter(item["asset_name"].casefold() for item in placements) != model_counts:
        raise BindingError("R82 MAPO scanner model ownership census mismatch")
    links = mapo_report.get("placement_links")
    if links is not None:
        if not isinstance(links, list) or len(links) != placement_count:
            raise BindingError("R82 per-instance MAPO link count mismatch")
        t1_count = mapo_report.get("t1_count")
        slot_count = mapo_report.get("mapo_slot_count")
        object_offset = mapo_report.get("mapo_object_table_offset")
        if (type(t1_count) is not int or t1_count <= 0 or
                type(slot_count) is not int or slot_count < 0 or
                type(object_offset) is not int or object_offset < 0):
            raise BindingError("R82 per-instance MAPO table bounds missing")
        required = {"placement_index", "mapb_t1_index", "mapb_parent_offset", "asset_name",
                    "mapo_object_ordinal", "mapo_object_offset", "mapo_slot_indices", "mapo_slot_profiles"}
        for index, link in enumerate(links):
            if not isinstance(link, dict) or set(link) != required:
                raise BindingError("R82 per-instance MAPO link fields invalid")
            if (type(link["placement_index"]) is not int or link["placement_index"] != index or
                    type(link["mapo_object_ordinal"]) is not int or link["mapo_object_ordinal"] != index or
                    type(link["mapb_t1_index"]) is not int or not 0 <= link["mapb_t1_index"] < t1_count or
                    type(link["mapo_object_offset"]) is not int or
                    link["mapo_object_offset"] != object_offset + index * 28 or
                    type(link["mapb_parent_offset"]) is not int):
                raise BindingError("R82 per-instance MAPO link ordinal/owner invalid")
            parent_row = placements[index]["transform_absolute_offset"] - 4
            parent_relative = struct.unpack_from("<i", mac, parent_row)[0]
            if (link["mapb_parent_offset"] != parent_row + parent_relative - mapb_offset or
                    not isinstance(link["asset_name"], str) or
                    link["asset_name"].casefold() != placements[index]["asset_name"].casefold()):
                raise BindingError("R82 per-instance MAPO link parent/model mismatch")
            sis, profiles = link["mapo_slot_indices"], link["mapo_slot_profiles"]
            if (not isinstance(sis, list) or not isinstance(profiles, list) or
                    len(sis) != len(profiles) or len(sis) > 65536 or
                    any(type(si) is not int or not 0 <= si < slot_count for si in sis)):
                raise BindingError("R82 per-instance MAPO slot indices invalid")
            for profile in profiles:
                if (not isinstance(profile, dict) or
                        any(key not in {"mdb", "hkt", "hk_mdb", "hk_hkt"} for key in profile) or
                        any(value is not None and (not isinstance(value, str) or len(value) > 2048)
                            for value in profile.values())):
                    raise BindingError("R82 per-instance MAPO slot profile invalid")
    return "R82_ORDINAL_MAPO_COUNT_AND_REFERENCE_VERIFIED", by_name, links


def _checked_rab(rab_report: dict | None, resources: dict) -> dict | None:
    if rab_report is None:
        return None
    if not isinstance(rab_report, dict) or rab_report.get("schema") != "EDF6_R82_READONLY_RAB_ENTRY_INDEX_V1":
        raise BindingError("unsupported R82 RAB entry index")
    rab_names = [name for name in resources if name.upper().endswith(".RAB")]
    if len(rab_names) != 1 or rab_report.get("source_rab_name") != rab_names[0]:
        raise BindingError("RAB entry index source is missing or ambiguous")
    info = resources[rab_names[0]]
    if (rab_report.get("source_rab_sha256") != info["sha256"] or
            rab_report.get("source_rab_bytes") != info["bytes"] or
            rab_report.get("payload_embedded") is not False):
        raise BindingError("RAB entry index SHA/size/provenance mismatch")
    entries = rab_report.get("entries")
    if (not isinstance(entries, list) or len(entries) > 200000 or
            type(rab_report.get("entry_count")) is not int or rab_report["entry_count"] != len(entries)):
        raise BindingError("RAB entry index count invalid")
    by_name = {}
    for row in entries:
        if (not isinstance(row, dict) or set(row) != {"name", "payload_offset", "stored_bytes"} or
                not isinstance(row["name"], str) or not row["name"] or len(row["name"]) > 2048 or
                type(row["payload_offset"]) is not int or type(row["stored_bytes"]) is not int or
                row["payload_offset"] < 0 or row["stored_bytes"] < 0 or
                row["payload_offset"] + row["stored_bytes"] > info["bytes"]):
            raise BindingError("RAB entry index span/name invalid")
        key = row["name"].casefold()
        if key in by_name:
            raise BindingError("case-ambiguous RAB entry name")
        by_name[key] = row
    return by_name


def _checked_closure(closure_report: dict | None, resources: dict, mac_name: str,
                     exact_instance_links: bool, placement_count: int,
                     rab_entries: dict | None) -> tuple[list[dict] | None, dict]:
    if closure_report is None:
        return None, {}
    if not exact_instance_links:
        raise BindingError("source graph requires exact R82 MAPO owner links")
    c = closure_report
    if (not isinstance(c, dict) or c.get("schema") != "EDF6_R82_READONLY_NATIVE_MAP_SOURCE_GRAPH_V1" or
            c.get("status") != "READONLY_SOURCE_EDGES_NOT_EDITABLE_IMPORT_OR_RUNTIME_QUALIFICATION" or
            c.get("native_payloads_embedded") is not False or c.get("placeable") is not False or
            c.get("map_family") != Path(mac_name).stem or
            c.get("placement_count") != placement_count):
        raise BindingError("invalid R82 native source graph metadata")
    for suffix, stem in (("MAC", "mac"), ("MAD", "mad"), ("RAB", "rab")):
        names = [name for name in resources if name.upper().endswith("." + suffix)]
        if len(names) != 1 or names[0].casefold() != Path(mac_name).with_suffix("." + suffix).name.casefold():
            raise BindingError("native source graph resource owner absent or ambiguous")
        if (c.get(f"source_{stem}_sha256") != resources[names[0]]["sha256"] or
                c.get(f"source_{stem}_bytes") != resources[names[0]]["bytes"]):
            raise BindingError("R82 native source graph source SHA/size mismatch")
    if rab_entries is None or c.get("rab_entry_count") != len(rab_entries):
        raise BindingError("R82 native source graph requires matching RAB entry index")
    rows = c.get("placements")
    if not isinstance(rows, list) or len(rows) != placement_count:
        raise BindingError("R82 native source graph placement count mismatch")
    valid_t50 = {"NO_MAPO_SLOTS", "EXACT_T2_T50_TEMPLATE_BOUND", "T50_PIECE_GRAPH_UNRESOLVED"}
    valid_collision = {"P58_MAD_NAME_AND_COUNT_MATCH", "P58_MAD_BODY_COUNT_OR_OWNER_UNRESOLVED",
                       "P58_MAD_EXACT_PIECE_IDENTITIES", "P58_MAD_PIECE_IDENTITY_UNRESOLVED"}
    for i, row in enumerate(rows):
        if (not isinstance(row, dict) or row.get("mapb_t2_index") != i or
                row.get("mapo_object_ordinal") != i or row.get("t50_status") not in valid_t50 or
                type(row.get("t50_piece_count")) is not int or row["t50_piece_count"] < 0 or
                type(row.get("t50_edge_count")) is not int or row["t50_edge_count"] < 0 or
                not isinstance(row.get("collision_groups"), list) or len(row["collision_groups"]) > 1024):
            raise BindingError("R82 per-placement T50 evidence invalid")
        if row["t50_status"] == "EXACT_T2_T50_TEMPLATE_BOUND":
            digest = row.get("t50_template_sha256")
            if not isinstance(digest, str) or len(digest) != 64 or any(x not in "0123456789abcdef" for x in digest):
                raise BindingError("R82 per-placement T50 hash invalid")
        elif row.get("t50_template_sha256") is not None or row["t50_piece_count"] != 0:
            raise BindingError("R82 zero-slot placement has unexpected T50 evidence")
        if "t50_cross_slot_edge_count" in row:
            cross = row["t50_cross_slot_edge_count"]
            ranges = row.get("t50_slot_piece_ranges")
            if (type(cross) is not int or not 0 <= cross <= row["t50_edge_count"] or
                    not isinstance(ranges, list) or len(ranges) > 65536):
                raise BindingError("R82 T50 cross-slot evidence invalid")
            expected_piece_start = 0
            for owner in ranges:
                if (not isinstance(owner, dict) or
                        type(owner.get("slot_ordinal")) is not int or owner["slot_ordinal"] < 0 or
                        type(owner.get("piece_start")) is not int or owner["piece_start"] != expected_piece_start or
                        type(owner.get("piece_count")) is not int or owner["piece_count"] < 0 or
                        not isinstance(owner.get("p58_group_name"), str)):
                    raise BindingError("R82 T50 slot piece ranges invalid")
                expected_piece_start += owner["piece_count"]
            if expected_piece_start != row["t50_piece_count"]:
                raise BindingError("R82 T50 slot piece range sum mismatch")
        for field in ("mapb_t2_row_sha256", "mapo_object_row_sha256"):
            digest = row.get(field)
            if digest is not None and (not isinstance(digest, str) or len(digest) != 64 or
                                       any(x not in "0123456789abcdef" for x in digest)):
                raise BindingError("R82 opaque source record digest invalid")
        if "mapo_slot_row_sha256" in row:
            slot_hashes = row["mapo_slot_row_sha256"]
            if (not isinstance(slot_hashes, list) or len(slot_hashes) > 65536 or
                    any(not isinstance(digest, str) or len(digest) != 64 or
                        any(x not in "0123456789abcdef" for x in digest)
                        for digest in slot_hashes)):
                raise BindingError("R82 opaque MAPO slot digest invalid")
        if sum(g.get("p58_piece_count", 0) for g in row["collision_groups"] if isinstance(g, dict)) != row["t50_piece_count"]:
            raise BindingError("R82 T50/p58 aggregate mismatch")
        for group in row["collision_groups"]:
            if (not isinstance(group, dict) or group.get("resolution") not in valid_collision or
                    not isinstance(group.get("name"), str) or
                    type(group.get("p58_piece_count")) is not int or
                    type(group.get("mad_body_count")) is not int or
                    not isinstance(group.get("mad_body_names"), list) or
                    group["mad_body_count"] != len(group["mad_body_names"])):
                raise BindingError("R82 collision owner evidence invalid")
            if ((group["resolution"] in ("P58_MAD_NAME_AND_COUNT_MATCH", "P58_MAD_EXACT_PIECE_IDENTITIES"))
                    != (group["p58_piece_count"] == group["mad_body_count"])):
                raise BindingError("R82 collision source status contradicts body count")
    models = c.get("model_resources")
    if (not isinstance(models, list) or len(models) > 100000 or
            c.get("model_resource_count") != len(models)):
        raise BindingError("R82 model resource graph count invalid")
    by_key = {}
    for row in models:
        if not isinstance(row, dict) or row.get("role") not in ("mdb", "hk_mdb") or not isinstance(row.get("name"), str):
            raise BindingError("R82 model resource graph key invalid")
        key = (row["role"], row["name"].casefold())
        if key in by_key:
            raise BindingError("ambiguous R82 model resource graph identity")
        entry = rab_entries.get(key[1])
        if row.get("rab_entry_name") != (entry["name"] if entry else None):
            raise BindingError("R82 MDB resource graph disagrees with exact RAB index")
        if (row.get("resolution") not in ("NOT_FOUND_IN_THIS_RAB", "MDB_PARSED_TEXTURES_INDEXED",
                                            "MDB_PARSED_WITH_MISSING_RAB_TEXTURES", "MDB_PARSE_FAILED") or
                not isinstance(row.get("shader_names"), list) or
                not isinstance(row.get("textures"), list) or len(row["textures"]) > 100000):
            raise BindingError("R82 MDB resource graph metadata invalid")
        for texture in row["textures"]:
            if not isinstance(texture, dict) or not isinstance(texture.get("name"), str):
                raise BindingError("R82 MDB texture graph invalid")
            match = rab_entries.get(texture["name"].casefold())
            if texture.get("rab_entry_name") != (match["name"] if match else None):
                raise BindingError("R82 texture owner disagrees with exact RAB index")
        by_key[key] = row
    return rows, by_key


def build_bindings(mac: bytes, mac_name: str, receipt: dict,
                   mapo_report: dict | None = None,
                   require_companion_inventory: bool = False,
                   rab_report: dict | None = None,
                   closure_report: dict | None = None) -> dict:
    """Describe immutable source records; scene transforms live elsewhere."""
    resources = _checked_resources(receipt, mac_name, mac)
    try:
        mapb_offset, _mapb, placements = _parse_mac_mapb(mac)
    except PatchError as exc:
        raise BindingError(f"K8 MAPB source invalid: {exc}") from exc
    mapo_status, model_families, instance_links = _checked_mapo(
        mapo_report, placements, mac_name, resources[mac_name]["sha256"], mapb_offset, mac)
    rab_entries = _checked_rab(rab_report, resources)
    closure_rows, closure_models = _checked_closure(
        closure_report, resources, mac_name, instance_links is not None, len(placements), rab_entries)
    resource_names = {name.casefold(): name for name in resources}
    rab_names = [n for n in resources if n.upper().endswith(".RAB")]
    missing = set()
    bindings = []
    for item in placements:
        index = item["index"]
        row = item["transform_absolute_offset"] - 4
        parent_rel32 = struct.unpack_from("<i", mac, row)[0]
        asset_name = item["asset_name"]
        asset_lower = asset_name.casefold()
        role = ("FIELD" if asset_lower.endswith(".fmep") else
                "STRUCTURE" if asset_lower.endswith(".mosb") else
                "TREE_TRUNK" if asset_lower.endswith(".trb") else
                "MODEL" if asset_lower.endswith(".mdx") else "UNKNOWN")
        companion_name = None
        companion_status = "UNRESOLVED"
        if role == "FIELD":
            expected = Path(asset_name).stem.casefold() + ".fmb"
            companion_name = resource_names.get(expected)
            companion_status = "FMB_FILENAME_CANDIDATE" if companion_name else "MISSING_FMB"
            if not companion_name:
                missing.add(expected)
        elif role in ("MODEL", "STRUCTURE", "TREE_TRUNK"):
            companion_status = "RAB_INVENTORY_ONLY" if rab_names else "MISSING_RAB"
            if not rab_names:
                missing.add("*.RAB")
        family = model_families.get(asset_lower)
        model_slots = []
        model_status = "UNRESOLVED"
        if family is not None:
            profiles = family.get("slot_profiles")
            if isinstance(profiles, list) and len(profiles) == 1 and isinstance(profiles[0], list):
                model_slots = [{k: slot.get(k) for k in ("mdb", "hkt", "hk_mdb", "hk_hkt")}
                               for slot in profiles[0] if isinstance(slot, dict)]
                model_status = "R82_MODEL_FAMILY_AGGREGATE_CANDIDATE"
            else:
                model_status = "R82_AMBIGUOUS_OR_UNRESOLVED_MODEL_VARIANT"
        link = instance_links[index] if instance_links is not None else None
        if link is not None:
            model_slots = [{k: slot.get(k) for k in ("mdb", "hkt", "hk_mdb", "hk_hkt")}
                           for slot in link["mapo_slot_profiles"]]
            model_status = "R82_PER_INSTANCE_SLOT_PROFILES_VERIFIED"
        rab_references = []
        if rab_entries is not None:
            for slot_index, slot in enumerate(model_slots):
                for role_name in ("mdb", "hk_mdb"):
                    ref_name = slot.get(role_name)
                    if not ref_name:
                        continue
                    is_mdb = ref_name.casefold().endswith(".mdb")
                    matched = rab_entries.get(ref_name.casefold()) if is_mdb else None
                    rab_references.append({
                        "slot_ordinal": slot_index,
                        "role": role_name,
                        "reference_name": ref_name,
                        "rab_entry_name": matched["name"] if matched else None,
                        "rab_payload_offset": matched["payload_offset"] if matched else None,
                        "rab_stored_bytes": matched["stored_bytes"] if matched else None,
                        "resolution": ("EXACT_RAB_ENTRY_NAME" if matched else
                                       "NOT_AN_MDB_RESOURCE_REFERENCE" if not is_mdb else
                                       "NOT_FOUND_IN_THIS_RAB"),
                    })
        rab_status = ("RAB_NOT_INDEXED" if rab_entries is None else
                      "RAB_REFERENCE_PARTIAL_OR_OTHER_OWNER" if any(x["rab_entry_name"] is None for x in rab_references) else
                      "RAB_REFERENCES_NAME_RESOLVED" if rab_references else "NO_MDB_SLOT_REFERENCES")
        source_graph = closure_rows[index] if closure_rows is not None else None
        model_graph_refs = []
        if source_graph is not None:
            source_t2_hash = source_graph.get("mapb_t2_row_sha256")
            if source_t2_hash is not None and source_t2_hash != hashlib.sha256(mac[row:row + 72]).hexdigest():
                raise BindingError("R82 opaque MAPB T2 source row hash mismatch")
            slot_hashes = source_graph.get("mapo_slot_row_sha256")
            if slot_hashes is not None and len(slot_hashes) != len(model_slots):
                raise BindingError("R82 opaque MAPO slot record count mismatch")
            for slot in model_slots:
                for role_name in ("mdb", "hk_mdb"):
                    ref_name = slot.get(role_name)
                    if not ref_name or not ref_name.casefold().endswith(".mdb"):
                        continue
                    row_graph = closure_models.get((role_name, ref_name.casefold()))
                    if row_graph is None:
                        raise BindingError("per-instance MDB edge missing from R82 source graph")
                    model_graph_refs.append({
                        "role": role_name, "name": ref_name,
                        "resolution": row_graph["resolution"],
                        "material_count": row_graph["material_count"],
                        "shader_names": row_graph["shader_names"],
                        "texture_names": [x["name"] for x in row_graph["textures"]],
                    })
            if source_graph["t50_status"] == "NO_MAPO_SLOTS" and model_slots:
                raise BindingError("zero-slot T50 report contradicts MAPO slot owner")
            collision_in_slots = [s["hk_hkt"] for s in model_slots if s.get("hk_hkt")]
            graph_groups = [g["name"].casefold() for g in source_graph["collision_groups"]]
            if source_graph["t50_status"] != "T50_PIECE_GRAPH_UNRESOLVED" and graph_groups != [x.casefold() for x in collision_in_slots]:
                raise BindingError("per-instance collision graph differs from MAPO slot owner")
            ranges = source_graph.get("t50_slot_piece_ranges")
            if ranges is not None:
                for owner in ranges:
                    ordinal = owner["slot_ordinal"]
                    if (ordinal >= len(model_slots) or
                            (model_slots[ordinal].get("hk_hkt") or "").casefold() != owner["p58_group_name"].casefold()):
                        raise BindingError("per-instance T50 slot range differs from MAPO slot owner")
        materials_status = ("UNRESOLVED_NO_PER_PLACEMENT_MATERIAL_GRAPH" if source_graph is None else
                            "FIELD_FMB_MATERIAL_GRAPH_NOT_COVERED" if role == "FIELD" else
                            "R82_MDB_RENDER_MATERIALS_TEXTURES_INDEXED" if
                            model_graph_refs and all(x["resolution"] == "MDB_PARSED_TEXTURES_INDEXED"
                                                     for x in model_graph_refs if x["role"] == "mdb") and
                            any(x["role"] == "mdb" for x in model_graph_refs) else
                            "R82_MDB_MATERIAL_GRAPH_PARTIAL_OR_UNRESOLVED")
        bindings.append({
            "record_id": f"MAPB_T2_{index:08d}",
            "source_mac_name": mac_name,
            "source_mac_sha256": resources[mac_name]["sha256"],
            "mapb_index": index,
            "asset_name": asset_name,
            "asset_role": role,
            "mapb_parent_t1_file_offset": row + parent_rel32,
            "mapb_parent_rel32": parent_rel32,
            "original_position": item["position"],
            "original_rotation_deg": item["rotation_deg"],
            "original_transform_float32_hex": mac[row + 4:row + 28].hex(),
            "transform_file_offset": row + 4,
            "mapo_object_ordinal": index if mapo_status != "UNVERIFIED" else None,
            "mapb_t1_index": link["mapb_t1_index"] if link is not None else None,
            "mapo_object_payload_offset": link["mapo_object_offset"] if link is not None else None,
            "mapo_slot_indices": link["mapo_slot_indices"] if link is not None else [],
            "model_slot_reference_status": model_status,
            "model_slot_reference_candidates": model_slots,
            "rab_mdb_references": rab_references,
            "rab_reference_status": rab_status,
            "t50_template_sha256": source_graph["t50_template_sha256"] if source_graph else None,
            "t50_piece_count": source_graph["t50_piece_count"] if source_graph else None,
            "t50_edge_count": source_graph["t50_edge_count"] if source_graph else None,
            "t50_cross_slot_edge_count": source_graph.get("t50_cross_slot_edge_count") if source_graph else None,
            "t50_slot_piece_ranges": source_graph.get("t50_slot_piece_ranges", []) if source_graph else [],
            "opaque_source_record_hashes": ({k: source_graph.get(k) for k in
                                              ("mapb_t2_row_sha256", "mapo_object_row_sha256", "mapo_slot_row_sha256")}
                                             if source_graph else {}),
            "collision_group_evidence": source_graph["collision_groups"] if source_graph else [],
            "mdb_material_reference_evidence": model_graph_refs,
            "companion_name_candidate": companion_name,
            "companion_status": companion_status,
            "materials_status": materials_status,
        })
    if require_companion_inventory and missing:
        raise BindingError("missing required companion inventory: " + ", ".join(sorted(missing)))
    provenance = receipt.get("provenance")
    if not isinstance(provenance, dict):
        raise BindingError("fixture provenance missing")
    return {
        "schema": SCHEMA,
        "status": "SOURCE_RECORDS_BOUND_NOT_EDITABLE_IMPORT_QUALIFICATION",
        "source": {
            "mac_name": mac_name,
            "mac_sha256": resources[mac_name]["sha256"],
            "mac_bytes": len(mac),
            "resource_inventory_sha256": _canonical_sha(resources),
            "resource_names": sorted(resources, key=str.casefold),
            # Bind each exact compiled companion to the future Godot preview.
            # The previous inventory digest alone could not be compared with
            # a live RAB path when the original fixture receipt was absent.
            "resource_sha256_by_name": {
                name: resources[name]["sha256"]
                for name in sorted(resources, key=str.casefold)
            },
            "fixture_provenance_mode": provenance.get("mode"),
            "source_path_serialized": False,
        },
        "mapo_ownership_status": mapo_status,
        "mapo_instance_link_status": ("R82_PER_INSTANCE_MAPO_SLOT_LINKS_VERIFIED"
                                      if instance_links is not None else "UNVERIFIED_NOT_EXPORTED_BY_R82"),
        "rab_entry_index_status": ("SOURCE_SHA_BOUND_ENTRY_NAMES_ONLY" if rab_entries is not None else "NOT_INDEXED"),
        "native_source_graph_status": ("SHA_BOUND_T50_P58_MAD_MDB_EVIDENCE" if closure_rows is not None else "NOT_INDEXED"),
        "unresolved_required_companions": sorted(missing),
        "binary_source_snapshot_embedded": False,
        "binding_count": len(bindings),
        "bindings": bindings,
        "editable_scene_verified": False,
        "native_geometry_rewrite_verified": False,
    }


def validate_bindings(document: dict, mac: bytes, receipt: dict,
                      mapo_report: dict | None = None,
                      rab_report: dict | None = None,
                      closure_report: dict | None = None) -> dict:
    """Reject stale, duplicated, relabeled, re-parented, or reordered owners."""
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise BindingError("unsupported source binding schema")
    source = document.get("source")
    if not isinstance(source, dict) or not isinstance(source.get("mac_name"), str):
        raise BindingError("missing source MAC identity")
    expected = build_bindings(mac, source["mac_name"], receipt, mapo_report,
                              rab_report=rab_report, closure_report=closure_report)
    observed = document.get("bindings")
    if not isinstance(observed, list) or len(observed) != expected["binding_count"]:
        raise BindingError("source binding count differs")
    indices = [r.get("mapb_index") if isinstance(r, dict) else None for r in observed]
    if any(type(x) is not int or x < 0 or x >= len(observed) for x in indices) or len(set(indices)) != len(indices):
        raise BindingError("duplicate or out-of-range MAPB record index")
    if observed != expected["bindings"]:
        raise BindingError("source binding identity/parent/original transform mismatch")
    if set(document) != set(expected):
        raise BindingError("unknown or missing source binding metadata field")
    if any(document.get(key) != expected[key] for key in expected if key != "bindings"):
        raise BindingError("source binding metadata drift")
    return expected


def check_operation(operation: str) -> None:
    """Restrict NAT-09.2 to identity and K8-compatible transform projection."""
    if operation not in SUPPORTED_OPERATIONS:
        raise BindingError(f"unsupported native operation at NAT-09.2: {operation}")
