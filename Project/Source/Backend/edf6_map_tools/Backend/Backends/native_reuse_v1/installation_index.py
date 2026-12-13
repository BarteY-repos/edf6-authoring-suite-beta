from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from catalog import CATALOG, MODEL_TO_ID
from cpk_oracle import cpk
import candidate_closure as candidate_closure_backend

_HERE = Path(__file__).resolve().parent
_RUNTIME = _HERE.parent / "full_map_v3" / "CompilerRuntime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))
from marc_tool import parse_marc  # type: ignore
from mac_tool import parse_mapb_header  # type: ignore

SCHEMA = "EDF6_NATIVE_INSTALL_INDEX_V2"
EXPECTED_ARCHIVES = ("Root.cpk", "Chunk01.cpk", "Chunk02.cpk", "DX11.cpk")


def _sha_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", errors="surrogatepass")).hexdigest()


def _norm_virtual(path: str) -> str:
    p = str(path or "").replace("\\", "/").strip()
    while p.startswith("/"):
        p = p[1:]
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        raise ValueError(f"unsafe CPK virtual path: {path!r}")
    return "/".join(parts)


def _find_ci_child_file(root: Path, wanted: str) -> Path | None:
    root = Path(root)
    if not root.is_dir():
        return None
    exact = root / wanted
    if exact.is_file():
        return exact
    hits = [p for p in root.iterdir() if p.is_file() and p.name.casefold() == wanted.casefold()]
    if len(hits) > 1:
        raise ValueError(f"ambiguous case-insensitive archive name {wanted!r}: {[p.name for p in hits]}")
    return hits[0] if hits else None


def discover_archives(game_dir: str | Path) -> list[Path]:
    root = Path(game_dir).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"EDF6 installation folder does not exist: {root}")
    out = []
    for name in EXPECTED_ARCHIVES:
        p = _find_ci_child_file(root, name)
        if p is not None:
            out.append(p)
    if not out:
        raise ValueError("no Root.cpk / Chunk01.cpk / Chunk02.cpk / DX11.cpk found in selected EDF6 folder")
    return out


def _archive_stat(p: Path) -> dict:
    st = p.stat()
    return {"name": p.name, "bytes": int(st.st_size), "mtime_ns": int(st.st_mtime_ns)}


def _resource_kind(vp: str) -> str:
    low = vp.casefold()
    ext = Path(vp).suffix.casefold().lstrip(".")
    if low.startswith("object/") and ext == "sgo":
        return "object_sgo"
    if low.startswith("map/") and ext in {"mac", "mad", "rab", "fmb", "mae", "hkt", "nvmd", "rmpa"}:
        return "map_" + ext
    if low.startswith("model/") and ext in {"mdb", "mdx"}:
        return "model_" + ext
    return "other"


def _entry_record(archive_name: str, e) -> dict:
    vp = _norm_virtual(e.path)
    return {
        "virtual_path": vp,
        "archive": archive_name,
        "entry_id": int(e.id),
        "offset": int(e.offset),
        "packed_size": int(e.packed_size),
        "extracted_size": int(e.extracted_size),
        "compressed": bool(e.compressed),
        "resource_kind": _resource_kind(vp),
    }


def _archive_index_fingerprint(rows: Iterable[dict]) -> str:
    h = hashlib.sha256()
    for r in rows:
        h.update(r["virtual_path"].casefold().encode("utf-8")); h.update(b"\0")
        for k in ("offset", "packed_size", "extracted_size", "entry_id"):
            h.update(str(r[k]).encode("ascii")); h.update(b"\0")
        h.update(b"1" if r["compressed"] else b"0"); h.update(b"\n")
    return h.hexdigest()


def _i32(b: bytes, o: int) -> int:
    if o < 0 or o + 4 > len(b):
        raise ValueError(f"i32 OOB @{o:#x}")
    return struct.unpack_from("<i", b, o)[0]


def _utf16z(b: bytes, o: int) -> str:
    if o < 0 or o >= len(b) or (o & 1):
        raise ValueError(f"UTF16 target OOB/misaligned @{o:#x}")
    e = o
    while e + 1 < len(b) and b[e:e + 2] != b"\0\0":
        e += 2
    if e + 1 >= len(b):
        raise ValueError(f"unterminated UTF16 @{o:#x}")
    return b[o:e].decode("utf-16le", "replace")


def _rel_utf16(b: bytes, field: int) -> str | None:
    v = _i32(b, field)
    if v in (0, -1):
        return None
    return _utf16z(b, field + v)


def _full_rel_utf16(b: bytes, field: int) -> str | None:
    """Resolve EDF relative pointer and recover the owning full string.

    Native MAPO intentionally points some fields into suffixes of a shared full
    string.  Backtracking to the preceding UTF-16 NUL recovers the stable
    resource identity without assuming a prefix from the asset name.
    """
    v = _i32(b, field)
    if v in (0, -1):
        return None
    target = field + v
    if target < 0 or target >= len(b) or (target & 1):
        raise ValueError(f"MAPO string target OOB/misaligned @{target:#x}")
    p = target
    while p >= 2 and b[p - 2:p] != b"\0\0":
        p -= 2
    return _utf16z(b, p)


def _mapb_profile(mapb: bytes) -> tuple[object, int, int, str]:
    h = parse_mapb_header(mapb)
    if h.t1_count:
        delta = h.t2_offset - h.t1_offset
        if delta == h.t1_count * 60:
            return h, 60, 72, "EDF6_T1_60_T2_72"
        if delta == h.t1_count * 56:
            return h, 56, 68, "LEGACY_T1_56_T2_68"
        if delta > h.t1_count * 60 and candidate_closure_backend.mapb_auxiliary_rows_ok(
                mapb, h.t1_offset + h.t1_count * 60, h.t2_offset, h.t2_count):
            return h, 60, 72, "EDF6_T1_60_T2_72"
        raise ValueError(f"unsupported/ambiguous MAPB T1 span: delta={delta} count={h.t1_count}")
    return h, 60, 72, "EMPTY_T1"


def _infer_mapo_slot_stride(mapo: bytes, slot_offset: int, slot_count: int, ref_offset: int, object_offset: int) -> int | None:
    if slot_count == 0:
        return None
    if slot_offset <= 0 or slot_offset >= len(mapo):
        raise ValueError("MAPO slot table offset invalid")
    next_offsets = [x for x in (ref_offset, object_offset, len(mapo)) if x > slot_offset]
    if not next_offsets:
        raise ValueError("cannot bound MAPO slot table")
    span = min(next_offsets) - slot_offset
    if span <= 0 or span % slot_count:
        raise ValueError(f"cannot infer MAPO slot stride: span={span} count={slot_count}")
    stride = span // slot_count
    if stride < 0x24 or stride % 4:
        raise ValueError(f"implausible MAPO slot stride {stride}")
    return stride


def _slot_profile(mapo: bytes, row: int) -> dict:
    return {
        "hkt": _full_rel_utf16(mapo, row + 4),
        "hk_mdb": _full_rel_utf16(mapo, row + 0x14),
        "hk_hkt": _full_rel_utf16(mapo, row + 0x18),
        "mdb": _full_rel_utf16(mapo, row + 0x20),
    }


def _placement_slot_indices(mapo: bytes, object_row: int, slot_offset: int, slot_count: int, slot_stride: int | None) -> list[int]:
    rel, count = struct.unpack_from("<iI", mapo, object_row + 4)
    if count == 0:
        return []
    if slot_count == 0 or slot_stride is None:
        raise ValueError(f"object references {count} slot(s), but MAPO has no slot table")
    if rel == 0:
        raise ValueError(f"object has {count} slot(s) but null slot-list pointer")
    q = object_row + rel
    # Bound the reference list before iterating over a count read from retail
    # bytes. Repeated references to the same slot remain legal.
    if q < 0 or q > len(mapo) or count > (len(mapo) - q) // 4:
        raise ValueError("MAPO object slot-list span outside source")
    out = []
    for k in range(count):
        field = q + 4 * k
        target = field + _i32(mapo, field)
        if not (slot_offset <= target < slot_offset + slot_count * slot_stride) or (target - slot_offset) % slot_stride:
            raise ValueError(f"object slot[{k}] target invalid @{target:#x}")
        out.append((target - slot_offset) // slot_stride)
    return out


def _self_stem_profile(model: str, placement_profiles: list[list[dict]]) -> tuple[bool, str]:
    low = model.casefold()
    if not low.endswith(".mdx"):
        return False, "NON_MDX_MODEL"
    if not placement_profiles:
        return False, "NO_PLACEMENT_PROFILE"
    signatures = {json.dumps(p, sort_keys=True, ensure_ascii=False) for p in placement_profiles}
    if len(signatures) != 1:
        return False, "MULTI_VARIANT_SLOT_PROFILE"
    p = placement_profiles[0]
    if len(p) == 0:
        return False, "NO_SLOT"
    if len(p) != 1:
        return False, "MULTI_SLOT"
    stem = re.sub(r"\.(?:mdx|mosb|fmep|trb)$", "", model, flags=re.I)
    want = {
        "hkt": stem + ".hkt",
        "hk_mdb": stem + "_hk.mdb",
        "hk_hkt": stem + "_hk.hkt",
        "mdb": stem + ".mdb",
    }
    got = p[0]
    if all((got.get(k) or "").casefold() == v.casefold() for k, v in want.items()):
        return True, "SINGLE_SLOT_SELF_STEM"
    return False, "SLOT_RESOURCE_IDENTITY_MISMATCH"


def scan_map_mac_bytes(mac_bytes: bytes, virtual_path: str = "MAP/UNKNOWN.MAC", *,
                       include_placement_links: bool = False) -> dict:
    """Read-only placement census for one native map MAC.

    Descriptive only: a structural candidate remains non-placeable until it has
    independent runtime authority.  This routine never emits/rebuilds game data.
    """
    _hdr, blocks = parse_marc(mac_bytes)
    by_name = {b.name.casefold(): b.payload for b in blocks}
    mapb = by_name.get("map.mapb")
    mapo = by_name.get("map.mapo")
    family = Path(_norm_virtual(virtual_path)).stem
    if mapb is None or mapo is None:
        return {
            "map_family": family,
            "virtual_path": _norm_virtual(virtual_path),
            "status": "NO_MAPB_MAPO",
            "model_families": [],
            "model_family_count": 0,
            "placement_count": 0,
        }

    h, t1_stride, t2_stride, mapb_profile = _mapb_profile(mapb)
    names: list[str] = []
    for i in range(h.t1_count):
        row = h.t1_offset + i * t1_stride
        names.append(_rel_utf16(mapb, row + 0x0C) or f"<unnamed_t1_{i}>")

    if len(mapo) < 0x30 or mapo[:4] != b"MAPO":
        raise ValueError("map.mapo is not MAPO")
    object_offset, object_count = struct.unpack_from("<II", mapo, 8)
    slot_offset, slot_count = struct.unpack_from("<II", mapo, 0x20)
    ref_offset, ref_count = struct.unpack_from("<II", mapo, 0x28)
    slot_stride = _infer_mapo_slot_stride(mapo, slot_offset, slot_count, ref_offset, object_offset)

    profiles_by_model: dict[str, dict[str, list[dict]]] = defaultdict(dict)
    counts = Counter()
    placement_errors: list[dict] = []
    placement_links: list[dict] = []
    usable = min(h.t2_count, object_count)
    for i in range(h.t2_count):
        t2row = h.t2_offset + i * t2_stride
        target = t2row + _i32(mapb, t2row)
        if not (h.t1_offset <= target < h.t1_offset + h.t1_count * t1_stride) or (target - h.t1_offset) % t1_stride:
            placement_errors.append({"placement_index": i, "error": "invalid_t2_parent"})
            continue
        t1_index = (target - h.t1_offset) // t1_stride
        model = names[t1_index]
        counts[model] += 1
        if i >= usable:
            profiles_by_model[model]["<missing_mapo_object>"] = []
            placement_errors.append({"placement_index": i, "model": model, "error": "missing_mapo_object"})
            continue
        object_row = object_offset + i * 28
        if object_row < 0 or object_row + 28 > len(mapo):
            profiles_by_model[model]["<object_oob>"] = []
            placement_errors.append({"placement_index": i, "model": model, "error": "mapo_object_oob"})
            continue
        try:
            sis = _placement_slot_indices(mapo, object_row, slot_offset, slot_count, slot_stride)
            p = []
            for si in sis:
                row = slot_offset + si * int(slot_stride)
                p.append(_slot_profile(mapo, row))
            sig = json.dumps(p, sort_keys=True, ensure_ascii=False)
            profiles_by_model[model][sig] = p
            if include_placement_links:
                # The same validated MAPO object -> slot walk already used by
                # the family census. Opt-in avoids bloating live installation
                # indexes and preserves the existing default scanner contract.
                placement_links.append({
                    "placement_index": i,
                    "mapb_t1_index": t1_index,
                    "mapb_parent_offset": target,
                    "asset_name": model,
                    "mapo_object_ordinal": i,
                    "mapo_object_offset": object_row,
                    "mapo_slot_indices": sis,
                    "mapo_slot_profiles": p,
                })
        except Exception as exc:
            sig = json.dumps([{"error": str(exc)}], sort_keys=True)
            profiles_by_model[model][sig] = [{"error": str(exc)}]
            placement_errors.append({"placement_index": i, "model": model, "error": str(exc)})

    families = []
    for model in sorted(counts, key=lambda x: x.casefold()):
        profile_rows = list(profiles_by_model.get(model, {}).values())
        cid = MODEL_TO_ID.get(model.casefold())
        if cid:
            status = "QUALIFIED_RUNTIME"
            placeable = True
            structural_profile = "RUNTIME_AUTHORITY_NATIVE_REUSE_V1"
        else:
            strong, structural_profile = _self_stem_profile(model, profile_rows)
            status = "MAP_PLACED_SELF_CONTAINED_CANDIDATE" if strong else "MAP_PLACED_SPECIALIST_OR_UNRESOLVED"
            placeable = False
        families.append({
            "model": model,
            "display_name": Path(model).stem,
            "catalog_id": cid or "",
            "status": status,
            "placeable": placeable,
            "structural_profile": structural_profile,
            "placements": int(counts[model]),
            "slot_profile_variants": len(profile_rows),
            "slot_profiles": profile_rows,
        })

    report = {
        "map_family": family,
        "virtual_path": _norm_virtual(virtual_path),
        "status": "PASS" if not placement_errors else "PASS_WITH_PLACEMENT_WARNINGS",
        "mapb_profile": mapb_profile,
        "t1_count": int(h.t1_count),
        "t2_count": int(h.t2_count),
        "mapo_object_count": int(object_count),
        "mapo_slot_count": int(slot_count),
        "mapo_slot_stride": slot_stride,
        "mapo_ref_count": int(ref_count),
        "model_families": families,
        "model_family_count": len(families),
        "placement_count": int(sum(counts.values())),
        "placement_warnings": placement_errors,
    }
    if include_placement_links:
        report["mapo_object_table_offset"] = object_offset
        report["placement_links"] = placement_links
    return report


def scan_rab_entry_names_bytes(rab_bytes: bytes, rab_name: str) -> dict:
    """Opt-in byte-range/name index using the existing native candidate reader.

    This does not decompress MDBs or establish mesh/material/texture closure;
    it only binds exact SSA entries to a SHA-pinned input without payload bytes.
    """
    if len(rab_bytes) > (1 << 30) or not rab_name or "/" in rab_name or "\\" in rab_name or not rab_name.upper().endswith(".RAB"):
        raise ValueError("invalid RAB source for exact entry index")
    rows = candidate_closure_backend._rab_entry_index(rab_bytes)
    if len(rows) > 200000:
        raise ValueError("RAB entry index exceeds bound")
    names = [row["name"] for row in rows]
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("case-ambiguous RAB entry names")
    return {
        "schema": "EDF6_R82_READONLY_RAB_ENTRY_INDEX_V1",
        "source_rab_name": rab_name,
        "source_rab_sha256": hashlib.sha256(rab_bytes).hexdigest(),
        "source_rab_bytes": len(rab_bytes),
        "entry_count": len(rows),
        "entries": [{"name": row["name"], "payload_offset": row["doff"],
                     "stored_bytes": row["csize"]} for row in rows],
        "payload_embedded": False,
    }


def scan_native_map_source_graph_bytes(mac_bytes: bytes, mad_bytes: bytes, rab_bytes: bytes,
                                       virtual_path: str = "MAP/UNKNOWN.MAC") -> dict:
    """NAT-09.2c read-only join of existing MAPO, Havok and MDB readers.

    This is a provenance graph, not a native writer or runtime qualification.
    In particular, missing ``*_hk.mdb`` entries are not converted into claims
    about render-mesh absence: their collision owner is checked independently.
    Every T50 identity remains attached to its own MAPB T2 instance.
    """
    if (len(mac_bytes) > (128 << 20) or len(mad_bytes) > (512 << 20) or
            len(rab_bytes) > (1 << 30)):
        raise ValueError("native source graph input exceeds safety bound")
    details = scan_map_mac_bytes(mac_bytes, virtual_path, include_placement_links=True)
    if details.get("status") != "PASS" or details.get("placement_warnings"):
        raise ValueError("native source graph requires unambiguous MAPB/MAPO placement owners")
    rab_name = Path(_norm_virtual(virtual_path)).with_suffix(".RAB").name
    rab_index = scan_rab_entry_names_bytes(rab_bytes, rab_name)
    entries = {r["name"].casefold(): r for r in rab_index["entries"]}
    bodies = candidate_closure_backend._native_mad_body_names(mad_bytes)
    if len(bodies) > 250000:
        raise ValueError("oversized MAD body identity table")
    # Some maps (CRATER601, HAIKYO603) repeat a body name: only pieces bound to it are unresolved.
    body_uses = defaultdict(int)
    for name in bodies:
        if name:
            body_uses[name.casefold()] += 1

    # Existing R82 v2 parser owns P58/T50 wire interpretation; this optional
    # read path never changes the installation index's default scanning cost.
    _v2 = _HERE.parent / "native_reuse_v2"
    if str(_v2) not in sys.path:
        sys.path.insert(0, str(_v2))
    from native_mapo_templates import parse_p58_groups, parse_t50_template  # type: ignore
    from native_cache_v2 import _resolve_body_binding_indices  # type: ignore

    _header, blocks = parse_marc(mac_bytes)
    mapo = next((x.payload for x in blocks if x.name.casefold() == "map.mapo"), None)
    mapb = next((x.payload for x in blocks if x.name.casefold() == "map.mapb"), None)
    if mapo is None or mapb is None:
        raise ValueError("native MAPB/MAPO missing after placement scan")
    h, _t1_stride, t2_stride, _profile = _mapb_profile(mapb)
    slot_offset, _slot_count = struct.unpack_from("<II", mapo, 0x20)
    slot_stride = details["mapo_slot_stride"]
    has_slots = details["mapo_slot_count"] > 0
    if has_slots:
        p50, n50, p58_offset, n58 = struct.unpack_from("<4I", mapo, 0x50)
        if (n50 != len(details["placement_links"]) or n58 > 50000 or
                p50 > len(mapo) or n50 > (len(mapo) - p50) // 12 or
                p58_offset > len(mapo) or n58 > (len(mapo) - p58_offset) // 12):
            raise ValueError("MAPO T50/p58 outer table count or span invalid")
    p58 = parse_p58_groups(mapo) if has_slots else {}
    # R32's already proven exact piece-name resolver also understands the
    # native GROUP.GROUP_COL|PIECE and GROUP.GROUP|PIECE MAD grammars. Resolve
    # each *unique* p58 group once, not once per repeated building placement.
    exact_piece_bodies = {}
    for group_key, group in p58.items():
        try:
            resolved = _resolve_body_binding_indices(bodies, {"slots": [], "p58_groups": [group]})
            if len(resolved) != len(group["pieces"]):
                raise ValueError("p58 piece-to-MAD body binding not one-to-one")
            names = [bodies[index] for index, _role, _owner in resolved]
            if any(body_uses[(name or "").casefold()] != 1 for name in names):
                raise ValueError("p58 piece bound to a repeated MAD body name")
            exact_piece_bodies[group_key] = names
        except ValueError:
            exact_piece_bodies[group_key] = None
    graph_rows = []
    referenced_models: set[tuple[str, str]] = set()
    for link in details["placement_links"]:
        i = link["placement_index"]
        slots = link["mapo_slot_profiles"]
        t2_offset = h.t2_offset + i * t2_stride
        mapo_offset = link["mapo_object_offset"]
        if t2_offset + t2_stride > len(mapb) or mapo_offset + 28 > len(mapo):
            raise ValueError("native opaque placement source row OOB")
        t2_sha = hashlib.sha256(mapb[t2_offset:t2_offset + t2_stride]).hexdigest()
        object_sha = hashlib.sha256(mapo[mapo_offset:mapo_offset + 28]).hexdigest()
        slot_hashes = []
        for si in link["mapo_slot_indices"]:
            row_start = slot_offset + si * int(slot_stride)
            if row_start + int(slot_stride) > len(mapo):
                raise ValueError("native opaque MAPO slot source row OOB")
            slot_hashes.append(hashlib.sha256(mapo[row_start:row_start + int(slot_stride)]).hexdigest())
        opaque = {"mapb_t2_row_sha256": t2_sha,
                  "mapo_object_row_sha256": object_sha,
                  "mapo_slot_row_sha256": slot_hashes}
        for slot in slots:
            for role in ("mdb", "hk_mdb"):
                name = slot.get(role)
                if name and name.casefold().endswith(".mdb"):
                    referenced_models.add((role, name))
        if not has_slots:
            graph_rows.append({"mapb_t2_index": i, "mapo_object_ordinal": i,
                               "t50_status": "NO_MAPO_SLOTS", "t50_template_sha256": None,
                               "t50_piece_count": 0, "t50_edge_count": 0,
                               "t50_cross_slot_edge_count": 0, "t50_slot_piece_ranges": [],
                               "collision_groups": [], **opaque})
            continue
        # The piece graph is evidence only (Duplicate checks it again from the files). A placement whose
        # pieces cannot be attributed must not keep the rest of the map from being edited.
        slot_groups = [slot["hk_hkt"] for slot in slots if slot.get("hk_hkt")]
        unresolved = [name for name in slot_groups if name.casefold() not in p58]
        t50 = parse_t50_template(mapo, i)
        if unresolved or sum(len(p58[name.casefold()]["pieces"]) for name in slot_groups) != t50["piece_count"]:
            graph_rows.append({"mapb_t2_index": i, "mapo_object_ordinal": i,
                               "t50_status": "T50_PIECE_GRAPH_UNRESOLVED", "t50_template_sha256": None,
                               "t50_piece_count": 0, "t50_edge_count": 0,
                               "t50_cross_slot_edge_count": 0, "t50_slot_piece_ranges": [],
                               "collision_groups": [], **opaque})
            continue
        if t50["piece_count"] > 100000 or len(t50["rows"]) != t50["piece_count"]:
            raise ValueError("MAPO T50 piece count invalid")
        groups = []
        pieces = 0
        piece_to_slot = []
        ranges = []
        for slot_ordinal, slot in enumerate(slots):
            group_name = slot.get("hk_hkt")
            if not group_name:
                continue
            group = p58.get(group_name.casefold())
            if group is None:
                raise ValueError(f"MAPO slot group absent from p58: {group_name}")
            expected = len(group["pieces"])
            matches = exact_piece_bodies[group_name.casefold()]
            groups.append({"name": group["name"], "p58_template_sha256": group["template_sha256"],
                           "p58_piece_count": expected, "mad_body_names": matches or [],
                           "mad_body_count": len(matches) if matches is not None else 0,
                           "resolution": ("P58_MAD_EXACT_PIECE_IDENTITIES" if matches is not None
                                          else "P58_MAD_PIECE_IDENTITY_UNRESOLVED")})
            ranges.append({"slot_ordinal": slot_ordinal, "piece_start": pieces,
                           "piece_count": expected, "p58_group_name": group["name"]})
            piece_to_slot.extend([slot_ordinal] * expected)
            pieces += expected
        if pieces != t50["piece_count"]:
            raise ValueError(f"T2[{i}] T50/p58 piece ownership mismatch")
        edge_count = 0
        cross_slot_count = 0
        for source_piece_index, row in enumerate(t50["rows"]):
            edge_count += len(row)
            if edge_count > 5000000 or any(edge["destination"] >= pieces for edge in row):
                raise ValueError(f"T2[{i}] T50 edge cardinality/destination invalid")
            cross_slot_count += sum(piece_to_slot[edge["destination"]] != piece_to_slot[source_piece_index]
                                    for edge in row)
        graph_rows.append({"mapb_t2_index": i, "mapo_object_ordinal": i,
                           "t50_status": "EXACT_T2_T50_TEMPLATE_BOUND",
                           "t50_template_sha256": t50["template_sha256"],
                           "t50_piece_count": pieces, "t50_edge_count": edge_count,
                           "t50_cross_slot_edge_count": cross_slot_count,
                           "t50_slot_piece_ranges": ranges,
                           "collision_groups": groups, **opaque})

    model_resources = []
    for role, name in sorted(referenced_models, key=lambda x: (x[1].casefold(), x[0])):
        entry = entries.get(name.casefold())
        rec = {"role": role, "name": name, "rab_entry_name": entry["name"] if entry else None,
               "resolution": "NOT_FOUND_IN_THIS_RAB" if entry is None else "MDB_PARSED_TEXTURES_INDEXED",
               "material_count": None, "mesh_object_count": None, "shader_names": [],
               "textures": [], "missing_texture_names": [], "parse_error": None}
        if entry is not None:
            try:
                blob = rab_bytes[entry["payload_offset"]:entry["payload_offset"] + entry["stored_bytes"]]
                if len(blob) >= 8 and blob[:4] == b"CMPL":
                    # R82's existing decoder allocates the declared output
                    # size; guard it before entering that trusted code path.
                    unpacked = struct.unpack_from(">I", blob, 4)[0]
                    if unpacked > (128 << 20):
                        raise ValueError("MDB decompressed size exceeds safety bound")
                    raw = candidate_closure_backend.decompress(blob)
                    if len(raw) != unpacked:
                        raise ValueError("MDB decompression length mismatch")
                else:
                    raw = blob
                if len(raw) > (128 << 20) or len(raw) < 48:
                    raise ValueError("MDB size outside allowed bound")
                hdr = struct.unpack_from("<12I", raw)
                for count, offset, stride in ((hdr[2], hdr[3], 4), (hdr[4], hdr[5], 192),
                                              (hdr[6], hdr[7], 16), (hdr[8], hdr[9], 32),
                                              (hdr[10], hdr[11], 16)):
                    if count > 250000 or offset > len(raw) or count > (len(raw) - offset) // stride:
                        raise ValueError("MDB table offset/count outside allowed bound")
                model = candidate_closure_backend.MDBModel(raw)
                textures = sorted({t["filename"] for t in model.textures if t["filename"]}, key=str.casefold)
                rec["material_count"] = len(model.materials)
                rec["mesh_object_count"] = len(model.objects)
                rec["shader_names"] = sorted({m["shader_name"] for m in model.materials if m["shader_name"]}, key=str.casefold)
                rec["textures"] = [{"name": tex, "rab_entry_name": entries[tex.casefold()]["name"] if tex.casefold() in entries else None,
                                    "lod_rab_entry_name": (entries[tex[:-4].casefold() + ".lod.dds"]["name"]
                                                           if tex.casefold().endswith(".dds") and
                                                           tex[:-4].casefold() + ".lod.dds" in entries else None)} for tex in textures]
                rec["missing_texture_names"] = [t["name"] for t in rec["textures"] if t["rab_entry_name"] is None]
                if rec["missing_texture_names"]:
                    rec["resolution"] = "MDB_PARSED_WITH_MISSING_RAB_TEXTURES"
            except Exception as exc:
                rec["resolution"] = "MDB_PARSE_FAILED"
                rec["parse_error"] = f"{type(exc).__name__}: {exc}"[:300]
        model_resources.append(rec)

    return {"schema": "EDF6_R82_READONLY_NATIVE_MAP_SOURCE_GRAPH_V1",
            "status": "READONLY_SOURCE_EDGES_NOT_EDITABLE_IMPORT_OR_RUNTIME_QUALIFICATION",
            "map_family": details["map_family"],
            "source_mac_sha256": hashlib.sha256(mac_bytes).hexdigest(),
            "source_mad_sha256": hashlib.sha256(mad_bytes).hexdigest(),
            "source_rab_sha256": hashlib.sha256(rab_bytes).hexdigest(),
            "source_mac_bytes": len(mac_bytes), "source_mad_bytes": len(mad_bytes),
            "source_rab_bytes": len(rab_bytes),
            "placement_count": len(graph_rows), "p58_group_count": len(p58),
            "mad_body_count": len(bodies), "rab_entry_count": rab_index["entry_count"],
            "placements": graph_rows, "model_resources": model_resources,
            "model_resource_count": len(model_resources),
            "native_payloads_embedded": False, "placeable": False}


def _read_resource_row(game_dir: Path, r: dict) -> bytes:
    archive = _find_ci_child_file(game_dir, r["archive"])
    if archive is None:
        raise ValueError(f"indexed archive no longer exists: {r['archive']}")
    e = cpk.Entry(r["virtual_path"], int(r["offset"]), int(r["packed_size"]), int(r["extracted_size"]), bool(r["compressed"]), int(r.get("entry_id", -1)))
    return cpk.read_entry({"path": str(archive)}, e)


def _map_placement_census(game_dir: Path, resources: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    by_path: dict[str, list[dict]] = defaultdict(list)
    for r in resources:
        if r.get("resource_kind") == "map_mac":
            by_path[str(r.get("virtual_path", "")).casefold()].append(r)
    maps: list[dict] = []
    failures: list[dict] = []
    observations: dict[str, list[dict]] = defaultdict(list)
    for key in sorted(by_path):
        rows = by_path[key]
        vp = rows[0]["virtual_path"]
        if len(rows) != 1:
            failures.append({"virtual_path": vp, "status": "AMBIGUOUS_PATH", "archives": [x["archive"] for x in rows]})
            continue
        try:
            blob = _read_resource_row(game_dir, rows[0])
            rep = scan_map_mac_bytes(blob, vp)
            rep["archive"] = rows[0]["archive"]
            maps.append(rep)
            for fam in rep.get("model_families", []):
                observations[fam["model"].casefold()].append({
                    "map_family": rep.get("map_family", ""),
                    "virtual_path": vp,
                    **fam,
                })
        except Exception as exc:
            failures.append({"virtual_path": vp, "archive": rows[0]["archive"], "status": "SCAN_FAIL", "error": str(exc)})

    aggregate = []
    for key in sorted(observations):
        rows = observations[key]
        model = rows[0]["model"]
        cid = MODEL_TO_ID.get(model.casefold())
        statuses = {r["status"] for r in rows}
        structural_profiles = sorted({r.get("structural_profile", "") for r in rows})
        if cid:
            status = "QUALIFIED_RUNTIME"
            placeable = True
            structural_profile = "RUNTIME_AUTHORITY_NATIVE_REUSE_V1"
        elif statuses == {"MAP_PLACED_SELF_CONTAINED_CANDIDATE"}:
            status = "MAP_PLACED_SELF_CONTAINED_CANDIDATE"
            placeable = False
            structural_profile = "SINGLE_SLOT_SELF_STEM"
        else:
            status = "MAP_PLACED_SPECIALIST_OR_UNRESOLVED"
            placeable = False
            structural_profile = "CROSS_MAP_OR_SPECIALIST_PROFILE"
        aggregate.append({
            "id": "map-model:" + key,
            "display_name": Path(model).stem,
            "model": model,
            "virtual_path": "",
            "resource_kind": "map_placed_model",
            "status": status,
            "placeable": placeable,
            "catalog_id": cid or "",
            "structural_profile": structural_profile,
            "observed_structural_profiles": structural_profiles,
            "placement_count": sum(int(r.get("placements", 0)) for r in rows),
            "map_families": sorted({str(r.get("map_family", "")) for r in rows if r.get("map_family")}),
            "observations": [
                {k: r.get(k) for k in ("map_family", "virtual_path", "status", "structural_profile", "placements", "slot_profile_variants")}
                for r in rows
            ],
        })
    return maps, aggregate, failures


def _browser_records(resources: list[dict], map_models: list[dict]) -> tuple[list[dict], list[dict]]:
    by_path: dict[str, list[dict]] = defaultdict(list)
    for r in resources:
        if r["resource_kind"] == "object_sgo":
            by_path[r["virtual_path"].casefold()].append(r)
    objects = []
    duplicate_paths = []
    for key in sorted(by_path):
        rows = by_path[key]
        first = rows[0]
        ambiguous = len(rows) != 1
        rec = {
            "id": "resource:" + key,
            "display_name": Path(first["virtual_path"]).stem,
            "virtual_path": first["virtual_path"],
            "resource_kind": "object_sgo",
            "status": "AMBIGUOUS_PATH" if ambiguous else "DISCOVERED_UNQUALIFIED",
            "placeable": False,
            "sources": [{"archive": x["archive"], "entry_id": x["entry_id"]} for x in rows],
        }
        objects.append(rec)
        if ambiguous:
            duplicate_paths.append({"virtual_path": first["virtual_path"], "archives": [x["archive"] for x in rows]})

    # Qualified catalog rows remain stable user-facing entries.  Do not duplicate
    # them as map-model rows; placement census only enriches their evidence.
    map_by_catalog = {x.get("catalog_id"): x for x in map_models if x.get("catalog_id")}
    qualified = []
    for cid, meta in sorted(CATALOG.items()):
        observed = map_by_catalog.get(cid, {})
        qualified.append({
            "id": "catalog:" + cid,
            "display_name": meta["display_name"],
            "catalog_id": cid,
            "virtual_path": "",
            "resource_kind": "qualified_native_prop",
            "status": "QUALIFIED_RUNTIME",
            "placeable": True,
            "runtime_status": meta.get("product_runtime_status") or meta.get("runtime_status"),
            "source_family": meta.get("source_family", ""),
            "model": meta.get("model", ""),
            "stem": meta.get("stem", ""),
            "native_destruction": meta.get("native_destruction", ""),
            "placement_count": int(observed.get("placement_count", 0)),
            "map_families": list(observed.get("map_families", [])),
            "structural_profile": observed.get("structural_profile", "RUNTIME_AUTHORITY_NATIVE_REUSE_V1"),
        })
    unqualified_map_models = [x for x in map_models if not x.get("catalog_id")]
    return qualified + unqualified_map_models + objects, duplicate_paths


def build_installation_index(game_dir: str | Path) -> dict:
    root = Path(game_dir).expanduser().resolve()
    archives = discover_archives(root)
    resources: list[dict] = []
    archive_reports = []
    failures = []
    for p in archives:
        stat = _archive_stat(p)
        try:
            idx = cpk.index(p)
            rows = [_entry_record(p.name, e) for e in idx["entries"]]
            resources.extend(rows)
            archive_reports.append({
                **stat,
                "status": "PASS",
                "declared_files": int(idx.get("declared_files", 0)),
                "indexed_entries": len(rows),
                "cpk_utf_encrypted": bool(idx.get("cpk_utf_encrypted")),
                "toc_utf_encrypted": bool(idx.get("toc_utf_encrypted")),
                "index_fingerprint_sha256": _archive_index_fingerprint(rows),
            })
        except Exception as exc:
            archive_reports.append({**stat, "status": "FAIL", "error": str(exc)})
            failures.append({"archive": p.name, "error": str(exc)})
    passed = [x for x in archive_reports if x["status"] == "PASS"]
    if not passed:
        raise ValueError("all discovered EDF6 CPK archives failed indexing: " + "; ".join(f"{x['archive']}: {x['error']}" for x in failures))
    archive_order = {x.casefold(): i for i, x in enumerate(EXPECTED_ARCHIVES)}
    resources.sort(key=lambda r: (archive_order.get(r["archive"].casefold(), 999), r["virtual_path"].casefold(), r["virtual_path"]))
    kinds = Counter(r["resource_kind"] for r in resources)
    tops = Counter((r["virtual_path"].split("/", 1)[0] if "/" in r["virtual_path"] else "<root>").casefold() for r in resources)

    map_census, map_models, map_scan_failures = _map_placement_census(root, resources)
    browser_items, duplicate_object_paths = _browser_records(resources, map_models)
    install_key = str(root).casefold() if os.name == "nt" else str(root)
    candidate_count = sum(1 for x in map_models if x.get("status") == "MAP_PLACED_SELF_CONTAINED_CANDIDATE")
    specialist_count = sum(1 for x in map_models if x.get("status") == "MAP_PLACED_SPECIALIST_OR_UNRESOLVED")
    report = {
        "schema": SCHEMA,
        "status": "PASS" if not failures else "PASS_WITH_ARCHIVE_FAILURES",
        "policy": {
            "read_only": True,
            "game_files_modified": False,
            "native_payloads_embedded": False,
            "unknown_object_sgo_placeable": False,
            "structural_candidate_placeable": False,
            "qualification_rule": "Only stable Map Tools native catalog IDs with runtime authority are placeable. Installation object/*.sgo discovery and MAPB/MAPO structural candidate status do not imply runtime-safe map-prop placement compatibility.",
        },
        "installation_identity": {
            "path_sha256": _sha_text(install_key),
            "archives_found": [p.name for p in archives],
        },
        "archives": archive_reports,
        "summary": {
            "archives_indexed": len(passed),
            "archive_failures": len(failures),
            "resource_paths": len(resources),
            "object_sgo_resources": int(kinds.get("object_sgo", 0)),
            "map_mac_resources": int(kinds.get("map_mac", 0)),
            "map_mac_scanned": len(map_census),
            "map_scan_failures": len(map_scan_failures),
            "map_model_families": len(map_models),
            "map_placements": sum(int(x.get("placement_count", 0)) for x in map_models),
            "map_self_contained_candidates": candidate_count,
            "map_specialist_or_unresolved": specialist_count,
            "qualified_native_props": len(CATALOG),
            "browser_items": len(browser_items),
            "ambiguous_object_paths": len(duplicate_object_paths),
            "resource_kinds": dict(sorted(kinds.items())),
            "top_directories": dict(sorted(tops.items())),
        },
        "browser_items": browser_items,
        "map_placement_census": map_census,
        "map_model_catalog": map_models,
        "map_scan_failures": map_scan_failures,
        "ambiguous_object_paths": duplicate_object_paths,
        "resources": resources,
        "failures": failures,
    }
    return report


def default_cache_path(game_dir: str | Path) -> Path:
    root = Path(game_dir).expanduser().resolve()
    install_key = str(root).casefold() if os.name == "nt" else str(root)
    key = _sha_text(install_key)[:16]
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".cache")) / "EDF6MapTools" / "NativeAssetIndex" / key
    return base / "EDF6_NATIVE_ASSET_INDEX.json"


def write_index(report: dict, path: str | Path) -> Path:
    p = Path(path).expanduser().resolve(); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return p


def _current_archive_stats(game_dir: str | Path) -> list[dict]:
    return [_archive_stat(p) for p in discover_archives(game_dir)]


def cache_is_current(game_dir: str | Path, report: dict) -> bool:
    if not isinstance(report, dict) or report.get("schema") != SCHEMA:
        return False
    # Never persist a partial archive-index failure as a healthy reusable cache.
    if report.get("status") != "PASS" or report.get("failures"):
        return False
    old = [{k: a.get(k) for k in ("name", "bytes", "mtime_ns")} for a in report.get("archives", [])]
    return old == _current_archive_stats(game_dir)


def load_or_build_index(game_dir: str | Path, cache_path: str | Path | None = None, force: bool = False) -> tuple[dict, Path, bool]:
    cp = Path(cache_path).expanduser().resolve() if cache_path else default_cache_path(game_dir)
    if cp.is_file() and not force:
        try:
            old = json.loads(cp.read_text(encoding="utf-8"))
            if cache_is_current(game_dir, old):
                return old, cp, True
        except Exception:
            pass
    report = build_installation_index(game_dir)
    write_index(report, cp)
    return report, cp, False


def filter_browser_items(report: dict, query: str = "", status: str = "ALL") -> list[dict]:
    q = (query or "").strip().casefold()
    st = (status or "ALL").strip().upper()
    out = []
    for item in report.get("browser_items", []):
        if st != "ALL" and item.get("status") != st:
            continue
        hay = " ".join(str(item.get(k, "")) for k in (
            "display_name", "virtual_path", "catalog_id", "resource_kind", "status", "source_family", "model", "structural_profile", "map_families"
        )).casefold()
        if q and q not in hay:
            continue
        out.append(item)
    return out


def portable_census(report: dict) -> dict:
    if not isinstance(report, dict) or report.get("schema") != SCHEMA:
        raise ValueError("native installation index schema mismatch")
    return {
        "schema": "EDF6_NATIVE_ASSET_CENSUS_V2",
        "status": report.get("status"),
        "policy": {
            "upload_safe_metadata_only": True,
            "contains_native_payload_bytes": False,
            "contains_absolute_install_path": False,
            "qualification_boundary": report.get("policy", {}).get("qualification_rule", ""),
        },
        "installation_identity": dict(report.get("installation_identity", {})),
        "archives": [
            {k: a.get(k) for k in ("name", "bytes", "status", "declared_files", "indexed_entries", "index_fingerprint_sha256", "error") if k in a}
            for a in report.get("archives", [])
        ],
        "summary": dict(report.get("summary", {})),
        "browser_items": [
            {k: x.get(k) for k in (
                "id", "display_name", "virtual_path", "resource_kind", "status", "placeable", "catalog_id", "runtime_status", "source_family", "model", "stem", "native_destruction", "sources", "structural_profile", "placement_count", "map_families", "observed_structural_profiles", "observations"
            ) if k in x}
            for x in report.get("browser_items", [])
        ],
        "map_placement_census": [
            {
                "map_family": m.get("map_family"),
                "virtual_path": m.get("virtual_path"),
                "archive": m.get("archive"),
                "status": m.get("status"),
                "mapb_profile": m.get("mapb_profile"),
                "t1_count": m.get("t1_count"),
                "t2_count": m.get("t2_count"),
                "mapo_object_count": m.get("mapo_object_count"),
                "mapo_slot_count": m.get("mapo_slot_count"),
                "mapo_slot_stride": m.get("mapo_slot_stride"),
                "model_family_count": m.get("model_family_count"),
                "placement_count": m.get("placement_count"),
                "model_families": [
                    {k: f.get(k) for k in ("model", "display_name", "catalog_id", "status", "placeable", "structural_profile", "placements", "slot_profile_variants")}
                    for f in m.get("model_families", [])
                ],
            }
            for m in report.get("map_placement_census", [])
        ],
        "map_model_catalog": [
            {k: x.get(k) for k in ("display_name", "model", "status", "placeable", "catalog_id", "structural_profile", "observed_structural_profiles", "placement_count", "map_families", "observations")}
            for x in report.get("map_model_catalog", [])
        ],
        "map_scan_failures": list(report.get("map_scan_failures", [])),
        "map_family_resources": [
            {"virtual_path": r.get("virtual_path"), "archive": r.get("archive"), "resource_kind": r.get("resource_kind"), "packed_size": r.get("packed_size"), "extracted_size": r.get("extracted_size")}
            for r in report.get("resources", []) if str(r.get("resource_kind", "")).startswith("map_")
        ],
        "ambiguous_object_paths": list(report.get("ambiguous_object_paths", [])),
        "failures": list(report.get("failures", [])),
    }


def write_portable_census(report: dict, path: str | Path) -> Path:
    p = Path(path).expanduser().resolve(); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(portable_census(report), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return p


def exact_resource_sources(report: dict, virtual_path: str) -> list[dict]:
    key = _norm_virtual(virtual_path).casefold()
    return [r for r in report.get("resources", []) if str(r.get("virtual_path", "")).casefold() == key]


def read_indexed_resource(game_dir: str | Path, report: dict, virtual_path: str) -> bytes:
    rows = exact_resource_sources(report, virtual_path)
    if len(rows) != 1:
        raise ValueError(f"resource must resolve uniquely, got {len(rows)} source(s): {virtual_path}")
    return _read_resource_row(Path(game_dir).expanduser().resolve(), rows[0])


def inspect_object_sgo(game_dir: str | Path, report: dict, virtual_path: str) -> dict:
    data = read_indexed_resource(game_dir, report, virtual_path)
    if not virtual_path.casefold().startswith("object/") or not virtual_path.casefold().endswith(".sgo"):
        raise ValueError("inspection is currently bounded to object/*.sgo resources")
    return {
        "schema": "EDF6_NATIVE_OBJECT_RESOURCE_INSPECTION_V1",
        "virtual_path": _norm_virtual(virtual_path),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "magic": data[:4].hex(),
        "sgo_magic": data[:4] == b"SGO\0",
        "qualification": "DISCOVERED_UNQUALIFIED",
        "placeable": False,
        "note": "Read-only resource inspection does not prove MAPB/MAPO/native collision placement semantics.",
    }


CANDIDATE_CLOSURE_AGGREGATE_SCHEMA = "EDF6_NATIVE_PROP_CANDIDATE_CLOSURE_AGGREGATE_V1"


def _map_companion_virtual_path(mac_virtual_path: str, extension: str) -> str:
    vp = _norm_virtual(mac_virtual_path)
    if not vp.casefold().endswith('.mac'):
        raise ValueError(f'expected MAP MAC virtual path, got {mac_virtual_path!r}')
    ext = str(extension).lstrip('.').upper()
    return vp[:-4] + '.' + ext


def _find_map_model_catalog_row(report: dict, model_or_id: str) -> dict:
    key = str(model_or_id or '').strip().casefold()
    hits = []
    for row in report.get('map_model_catalog', []):
        vals = [row.get('id', ''), row.get('model', ''), row.get('display_name', ''), row.get('catalog_id', '')]
        if any(str(v).strip().casefold() == key for v in vals if v is not None):
            hits.append(row)
    if len(hits) != 1:
        raise ValueError(f'candidate must resolve to exactly one map-model catalog row, got {len(hits)} for {model_or_id!r}')
    return hits[0]


def analyze_candidate_closure(game_dir: str | Path, report: dict, model_or_id: str) -> dict:
    """Deep, read-only closure analysis for one map-placed model candidate.

    This deliberately does not promote placement qualification.  It combines
    independent native-map evidence from MAPB, MAPO p58, map RAB and map MAD,
    and reports a metadata-only structural result suitable for review/upload.
    """
    if not isinstance(report, dict) or report.get('schema') != SCHEMA:
        raise ValueError('native installation index schema mismatch')
    row = _find_map_model_catalog_row(report, model_or_id)
    if row.get('status') not in {'MAP_PLACED_SELF_CONTAINED_CANDIDATE', 'QUALIFIED_RUNTIME'}:
        raise ValueError(f"candidate closure is bounded to self-contained map candidates or retained qualified controls; selected status={row.get('status')!r}")
    model = str(row.get('model') or '')
    if not model.casefold().endswith('.mdx'):
        raise ValueError('candidate closure is bounded to MDX map models')
    observations = list(row.get('observations') or [])
    if not observations:
        raise ValueError(f'candidate has no native-map observations: {model}')

    root = Path(game_dir).expanduser().resolve()
    analyses = []
    errors = []
    seen_maps = set()
    for obs in observations:
        mac_vp = _norm_virtual(obs.get('virtual_path', ''))
        # Cross-map aggregation should analyze each source map once even when a
        # future index carries more than one equivalent observation row.
        mk = mac_vp.casefold()
        if mk in seen_maps:
            continue
        seen_maps.add(mk)
        rab_vp = _map_companion_virtual_path(mac_vp, 'RAB')
        mad_vp = _map_companion_virtual_path(mac_vp, 'MAD')
        source = {
            'map_family': obs.get('map_family') or Path(mac_vp).stem,
            'mac_virtual_path': mac_vp,
            'rab_virtual_path': rab_vp,
            'mad_virtual_path': mad_vp,
        }
        try:
            mac = read_indexed_resource(root, report, mac_vp)
            rab = read_indexed_resource(root, report, rab_vp)
            mad = read_indexed_resource(root, report, mad_vp)
            one = candidate_closure_backend.analyze_candidate_closure_bytes(mac, rab, mad, model, map_virtual_path=mac_vp)
            one['source'] = source
            analyses.append(one)
        except Exception as exc:
            errors.append({**source, 'error': str(exc)})

    complete_rows = [x for x in analyses if x.get('complete')]
    complete = bool(analyses) and len(complete_rows) == len(analyses) and not errors
    checks = {
        'all_observed_maps_analyzed': len(analyses) == len(seen_maps) and not errors,
        'all_analyzed_maps_closure_complete': bool(analyses) and len(complete_rows) == len(analyses),
        'runtime_qualification_unchanged': True,
        'candidate_remains_non_placeable': row.get('status') != 'QUALIFIED_RUNTIME',
    }
    result = {
        'schema': CANDIDATE_CLOSURE_AGGREGATE_SCHEMA,
        'status': 'PASS_OFFLINE_CLOSURE_COMPLETE' if complete else 'PASS_OFFLINE_CLOSURE_INCOMPLETE',
        'qualification': ('RETAINED_RUNTIME_QUALIFIED_CONTROL__CLOSURE_ANALYSIS_IS_DIAGNOSTIC' if row.get('status') == 'QUALIFIED_RUNTIME' else 'OFFLINE_STRUCTURAL_EVIDENCE_ONLY__NOT_RUNTIME_QUALIFIED__NOT_PLACEABLE'),
        'placeable': bool(row.get('status') == 'QUALIFIED_RUNTIME' and row.get('placeable')),
        'model': model,
        'catalog_id': str(row.get('catalog_id') or ''),
        'installation_identity': dict(report.get('installation_identity') or {}),
        'observed_map_families': list(row.get('map_families') or []),
        'placement_count': int(row.get('placement_count', 0) or 0),
        'source_map_count': len(seen_maps),
        'analyzed_map_count': len(analyses),
        'complete_map_count': len(complete_rows),
        'checks': checks,
        'complete': complete,
        'maps': analyses,
        'errors': errors,
        'policy': {
            'read_only': True,
            'contains_native_payload_bytes': False,
            'contains_absolute_install_path': False,
            'does_not_promote_runtime_qualification': True,
        },
    }
    return candidate_closure_backend.portable_report(result)


def write_candidate_closure_report(report: dict, path: str | Path) -> Path:
    clean = candidate_closure_backend.portable_report(report)
    p = Path(path).expanduser().resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(clean, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return p
