#!/usr/bin/env python3
"""NB-3.3 / P2: duplicate existing placements inside an ORIGINAL (retail) native MAC.

`scene_builder.build_mapb_native_append` appends T2 rows under the donor's T1 and
`scene_builder.build_mapo_native_append` appends the MAPO slots, refs, objects, far
lists and T50 rows, from the complete pointer map of the format (census of all 50
game maps). This module is the publishing gate: it decodes both files before and
after and refuses unless every existing placement, slot, string, link list, T50
graph and p58 group is unchanged, every copy equals its donor, and no other MARC
block changed. No retail file is written; the caller gets new bytes.
"""
from __future__ import annotations

import hashlib
import math
import struct

import native_compiled_map_duplicate as ncd
import native_mac_transform_patch as k8

SCHEMA = "EDF6_NB3_NATIVE_RETAIL_DUPLICATE_V1"
INTENT_SCHEMA = "edf6-native-duplicate-intents-v1"
MAX_DUPLICATES = 512


class RetailDuplicateError(ValueError):
    pass


def _vec3(value, name):
    if not isinstance(value, list) or len(value) != 3 or any(type(v) not in (int, float) for v in value):
        raise RetailDuplicateError(f"{name} must be an array of 3 numbers")
    out = [float(v) for v in value]
    if not all(math.isfinite(v) and abs(v) <= 1e6 for v in out):
        raise RetailDuplicateError(f"{name} contains non-finite or unreasonable values")
    return list(struct.unpack("<3f", struct.pack("<3f", *out)))


NAT13_SINGLE = "EDF6_NAT13_SOURCE_SCENE_STRUCTURAL_V1"
NAT13_BATCH = "EDF6_NAT13_SOURCE_SCENE_DUPLICATE_BATCH_V1"


def normalize_intents(document: dict) -> dict:
    """Accept the editor's NAT-13 Duplicate action (single or batch) as intents.

    Only the donor index, its asset name and the new transform are used; the
    action's other fields (record ids, instance ids, roles) stay advisory.
    """
    if not isinstance(document, dict):
        raise RetailDuplicateError("duplicate intents must be a JSON object")
    schema = document.get("schema")
    if schema == INTENT_SCHEMA:
        return document
    if schema == NAT13_SINGLE:
        if document.get("operation") != "duplicate":
            raise RetailDuplicateError("only the NAT-13 Duplicate operation is supported for native copies")
        ops = [document]
    elif schema == NAT13_BATCH:
        ops = document.get("operations")
        if not isinstance(ops, list) or any(not isinstance(o, dict) or o.get("operation") != "duplicate" for o in ops):
            raise RetailDuplicateError("NAT-13 batch contains a non-Duplicate operation")
    else:
        raise RetailDuplicateError("unsupported duplicate intent schema")
    return {"schema": INTENT_SCHEMA, "source_mac_sha256": document.get("source_mac_sha256"),
            "additions": [{k: o.get(k) for k in ("source_index", "asset_name", "position", "rotation_deg")} for o in ops]}


def _check_mapb(mapo_mod, mb: bytes, new_mb: bytes, before: list, after: list) -> None:
    t1o, t1c, t2o, t2c = struct.unpack_from("<4I", mb, 0x18)
    n1o, n1c, n2o, _n2c = struct.unpack_from("<4I", new_mb, 0x18)
    if (t1o, t1c, t2o) != (n1o, n1c, n2o):
        raise RetailDuplicateError("MAPB tables moved")
    if mb[t1o + 60 * t1c:t2o + 72 * t2c] != new_mb[t1o + 60 * t1c:t2o + 72 * t2c]:
        raise RetailDuplicateError("existing MAPB link lists or placements changed")
    for i in range(t1c):
        if mapo_mod._t1_profile(mb, i)["template_sha256"] != mapo_mod._t1_profile(new_mb, i)["template_sha256"]:
            raise RetailDuplicateError(f"MAPB asset row {i} changed")
    for i, row in enumerate(before):
        if any(row[x] != after[i][x] for x in ("asset_name", "position", "rotation_deg")):
            raise RetailDuplicateError(f"existing placement {i} changed")
    if mb[t2o + 72 * t2c:] != new_mb[len(new_mb) - (len(mb) - t2o - 72 * t2c):]:
        raise RetailDuplicateError("MAPB data behind the placements changed")


def duplicate(mac: bytes, document: dict) -> tuple[bytes, dict]:
    document = normalize_intents(document)
    if document.get("schema") != INTENT_SCHEMA:
        raise RetailDuplicateError("unsupported duplicate intent schema")
    if document.get("source_mac_sha256") != hashlib.sha256(mac).hexdigest():
        raise RetailDuplicateError("duplicate intents were made for a different MAC")
    additions = document.get("additions")
    if not isinstance(additions, list) or not 1 <= len(additions) <= MAX_DUPLICATES:
        raise RetailDuplicateError(f"native Duplicate needs 1..{MAX_DUPLICATES} additions")
    builder, mapo_mod, MarcBlock, parse_marc, build_marc = ncd._builders(None)
    before = k8._parse_mac_mapb(mac)[2]
    checked = []
    for entry in additions:
        if not isinstance(entry, dict) or set(entry) != {"source_index", "asset_name", "position", "rotation_deg"}:
            raise RetailDuplicateError("duplicate addition has unsupported fields")
        d = entry["source_index"]
        if type(d) is not int or not 0 <= d < len(before):
            raise RetailDuplicateError("duplicate donor index out of range")
        if entry["asset_name"] != before[d]["asset_name"]:
            raise RetailDuplicateError(f"donor {d} asset differs from the intent")
        if before[d]["asset_name"].lower().endswith(".fmep"):
            raise RetailDuplicateError("Field terrain anchors (.fmep) cannot be duplicated")
        checked.append((d, _vec3(entry["position"], "position"), _vec3(entry["rotation_deg"], "rotation_deg")))

    try:
        _, blocks = parse_marc(mac)
        names = [b.name.casefold() for b in blocks]
        if names.count("map.mapb") != 1 or names.count("map.mapo") != 1:
            raise RetailDuplicateError("exactly one MAPB and one MAPO block required")
        mb = blocks[names.index("map.mapb")].payload
        mo = blocks[names.index("map.mapo")].payload
        new_mb, mb_report = builder.build_mapb_native_append(
            mb, checked, "EDF6_NB3_" + hashlib.sha256(mac).hexdigest()[:24])
        new_mo, mo_report = builder.build_mapo_native_append(mo, [d for d, _, _ in checked])
        new_mac = build_marc([MarcBlock(b.name, new_mb if b.name.casefold() == "map.mapb" else
                                        (new_mo if b.name.casefold() == "map.mapo" else b.payload),
                                        b.u1, b.u2, b.u3) for b in blocks])
        _, rebuilt = parse_marc(new_mac)
        after = k8._parse_mac_mapb(new_mac)[2]
        if len(rebuilt) != len(blocks):
            raise RetailDuplicateError("MARC block count changed")
        for a, b in zip(blocks, rebuilt):
            if (a.name, a.u1, a.u2, a.u3) != (b.name, b.u1, b.u2, b.u3):
                raise RetailDuplicateError("MARC block identity changed")
            if a.name.casefold() not in ("map.mapb", "map.mapo") and a.payload != b.payload:
                raise RetailDuplicateError(f"unrelated MARC block altered: {a.name}")
        if len(after) != len(before) + len(checked):
            raise RetailDuplicateError("output did not add exactly the requested placements")
        _check_mapb(mapo_mod, mb, new_mb, before, after)
        old, new = builder._NativeMapo(mo), builder._NativeMapo(new_mo)
        for i in range(old.sc):
            if old.slot_row(i) != new.slot_row(i):
                raise RetailDuplicateError(f"existing slot {i} changed")
        for i in range(old.objc):
            if old.object_row(i) != new.object_row(i):
                raise RetailDuplicateError(f"existing object {i} changed")
        block_at = new.st - (old.st - old.gap)
        same_block = bytearray(new_mo[block_at:block_at + len(mo) - old.gap])
        for k in range(old.c10):  # the only words of the block that point in front of it
            at = old.t10 - old.gap + 12 * k
            same_block[at:at + 4] = mo[old.t10 + 12 * k:old.t10 + 12 * k + 4]
        if bytes(same_block) != mo[old.gap:]:
            raise RetailDuplicateError("collision groups, graphs, Field data or strings changed")
        if old.c58 and (new.p58 - new.st, new.c58) != (old.p58 - old.st, old.c58):
            raise RetailDuplicateError("p58 collision groups moved")
        for i in range(old.objc):
            if mapo_mod.parse_t50_template(mo, i) != mapo_mod.parse_t50_template(new_mo, i):
                raise RetailDuplicateError(f"T50 graph of placement {i} changed")
        added = []
        for k, (d, pos, rot) in enumerate(checked):
            j = len(before) + k
            o, n = old.object_row(d), new.object_row(j)
            if ((o["raw"], o["count"], o["field"], o[16], o[20]) != (n["raw"], n["count"], n["field"], n[16], n[20]) or
                    [old.slot_row(s) for s in o["slots"]] != [new.slot_row(s) for s in n["slots"]] or
                    (o["far"] is None) != (n["far"] is None)):
                raise RetailDuplicateError(f"copy of placement {d} differs from its donor")
            if o["far"] and (o["far"]["distance_bits"] != n["far"]["distance_bits"] or
                             [old.slot_row(s) for s in o["far"]["slots"]] != [new.slot_row(s) for s in n["far"]["slots"]]):
                raise RetailDuplicateError(f"far parts of the copy of placement {d} differ from its donor")
            own = n["slots"] + (n["far"]["slots"] if n["far"] else [])
            if any(s < old.sc for s in own):
                raise RetailDuplicateError(f"copy of placement {d} shares slots with an existing placement")
            t_old, t_new = mapo_mod.parse_t50_template(mo, d), mapo_mod.parse_t50_template(new_mo, j)
            if t_old["template_sha256"] != t_new["template_sha256"] or t_new["source_outer_name"] != str(j):
                raise RetailDuplicateError(f"T50 graph of the copy of placement {d} differs from its donor")
            if after[j]["asset_name"] != before[d]["asset_name"] or after[j]["position"] != pos or after[j]["rotation_deg"] != rot:
                raise RetailDuplicateError(f"copy of placement {d} has the wrong asset or transform")
            added.append({"donor": d, "index": j, "asset_name": after[j]["asset_name"], "position": pos,
                          "rotation_deg": rot, "slots": len(n["slots"]),
                          "collision_parts": sum(1 for s in n["slots"] if new.slot_row(s)[24] not in (0, -1)),
                          "far_slots": len(n["far"]["slots"]) if n["far"] else 0})
    except RetailDuplicateError:
        raise
    except (ValueError, KeyError, IndexError, struct.error, OverflowError) as exc:
        raise RetailDuplicateError(f"native Duplicate refused: {exc}") from exc
    return new_mac, {"schema": SCHEMA, "added": added, "placements_before": len(before),
                     "placements_after": len(after), "mac_bytes": [len(mac), len(new_mac)],
                     "mapo_block_shift": mo_report["block_shift"], "link_lists_not_copied": mb_report["links_dropped"],
                     "edf6_game_qualified": False}


def make_intents(mac: bytes, rows: list[tuple[int, list, list]]) -> dict:
    """Helper for callers/tests: build an intent document for (donor, position, rotation)."""
    before = k8._parse_mac_mapb(mac)[2]
    return {"schema": INTENT_SCHEMA, "source_mac_sha256": hashlib.sha256(mac).hexdigest(),
            "additions": [{"source_index": d, "asset_name": before[d]["asset_name"],
                           "position": list(pos), "rotation_deg": list(rot)} for d, pos, rot in rows]}
