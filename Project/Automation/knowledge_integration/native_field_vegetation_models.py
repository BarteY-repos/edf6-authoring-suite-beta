"""Import authored resources into existing Field MLB and isolated TRB rules.

Only model names in the selected rule's classic-SGO string table change. The
Field grid, weights, other rules and existing RAB resources retain their identity.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import struct
import sys

import native_foreign_models as nfm
import native_field_grass as grass

_SGO_DIR = nfm.REPO / "Project/Source/Backend/edf6_map_tools/Backend/Experimental/r51_water_surface"
if str(_SGO_DIR) not in sys.path:
    sys.path.insert(0, str(_SGO_DIR))
from source_only_sgo import parse_sgo, utf16z, _collect_reachable_sgo_nodes

SCHEMA = "edf6-field-vegetation-models-v1"


def _name(value, suffixes):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", value):
        raise ValueError(f"invalid vegetation resource name: {value!r}")
    if Path(value).suffix.lower() not in suffixes:
        raise ValueError(f"unsupported vegetation resource: {value}")
    return value


def _model_resource(reference):
    return str(Path(reference).with_suffix(".mdb"))


def _string_targets(data):
    parsed = parse_sgo(data)
    root = parsed.node("strings")
    rules = parsed.node("rules")
    if root is None or root.type != 0 or rules is None or rules.type != 0:
        raise ValueError("Vegetation rule must contain classic-SGO strings and rules arrays")
    # Use the existing classic SGO pointer traversal. Restrict changes to
    # direct string-table children; references from any other root are refused.
    offsets = _collect_reachable_sgo_nodes(data, [root.offset])
    start = root.offset + struct.unpack("<i", struct.pack("<I", root.raw))[0]
    expected = {start + 12 * i for i in range(root.size)}
    if set(offsets) != expected | {root.offset}:
        raise ValueError("Vegetation strings table is not a flat list")
    targets = {}
    for at in sorted(expected):
        typ, _size, rel = struct.unpack_from("<IIi", data, at)
        if typ != 3:
            raise ValueError("Vegetation strings table contains a non-string")
        target = at + rel
        targets[target] = utf16z(data, target)
    other = _collect_reachable_sgo_nodes(data, [n.offset for n in parsed.nodes if n.offset != root.offset])
    for at in other:
        typ, _size, rel = struct.unpack_from("<IIi", data, at)
        if typ == 3 and at + rel in targets:
            raise ValueError("Vegetation string target is shared outside its strings table")
    return targets


def _rename_rule(data, old, new):
    targets = _string_targets(data)
    if len(old) != len(new):
        raise ValueError("Vegetation replacement must preserve string length")
    selected = [at for at, text in targets.items() if text.casefold() == old.casefold()]
    if not selected:
        raise ValueError(f"Vegetation rule does not reference {old}")
    out = bytearray(data)
    encoded = new.encode("utf-16le")
    for at in selected:
        end = at + len(encoded)
        if any(other != at and at <= other < end for other in targets):
            raise ValueError("Vegetation string ranges overlap")
        out[at:end] = encoded
    expected = {at: new if at in selected else text for at, text in targets.items()}
    if _string_targets(bytes(out)) != expected:
        raise ValueError("Vegetation string substitution failed readback")
    return bytes(out)


def _family(directory, identity, raw, mac=None):
    family = nfm.Family(directory, identity, mac=mac)
    family._rab = nfm._tool("rab_tool").parse_ssa_bytes(raw)
    family._entries = {e["name"].casefold(): e for e in family.rab["entries"]}
    if any(e["tidx"] >= len(family.rab["types"]) for e in family.rab["entries"]):
        raise ValueError("vegetation resource archive has invalid type indices")
    if len(family._entries) != len(family.rab["entries"]):
        raise ValueError("vegetation resource archive has duplicate entry names")
    if mac is None:
        family._blocks = {}
    return family


def _texture_resource(reference):
    return str(Path(reference).with_suffix(".dds"))


def tree_rule_aliases(blocks, rows, previous, active_rules, donor_family):
    """Plan private Field-only TRB identities, leaving explicit MAPB trees untouched."""
    existing = {b.name.casefold() for b in blocks}
    active = {r.casefold() for r in active_rules}
    aliases = {}
    for row in previous or []:
        rule = row.get("rule", "").casefold()
        alias = row.get("field_rule", "").casefold()
        if rule.endswith(".trb") and alias:
            if alias == rule or alias not in existing or (rule in aliases and aliases[rule] != alias):
                raise ValueError(f"stale Field tree rule alias: {rule}")
            aliases[rule] = alias
    taken = existing | active | set(aliases.values())
    for row in rows or []:
        rule = str(row.get("rule", "")).casefold()
        if rule.endswith(".trb") and rule in active and rule not in aliases:
            alias = nfm.new_name(rule, donor_family + ":field:" + rule, lambda name: name.casefold() in taken)
            aliases[rule] = alias
            taken.add(alias.casefold())
    return aliases


def model_options(donor):
    """List readable Field model references and direct tree DDS textures."""
    options = []
    texture_sizes = {}
    for key, block in sorted(donor.blocks.items()):
        if not key.endswith((".mlb", ".trb")):
            continue
        try:
            targets = _string_targets(block.payload)
        except (ValueError, struct.error):
            continue
        models = sorted({text for text in targets.values()
                         if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", text)
                         and Path(text).suffix.lower() in {"", ".mdb", ".mdx"}
                         and donor.entry(_model_resource(text)) is not None})
        textures = []
        if key.endswith(".trb"):
            for text in sorted(set(targets.values())):
                if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", text) or Path(text).suffix.lower() not in {"", ".dds"}:
                    continue
                name = _texture_resource(text)
                entry = donor.entry(name)
                if entry is None or nfm._type_name(donor, entry) != "texture" or entry["hd"] != 0:
                    continue
                if name.casefold() not in texture_sizes:
                    try:
                        layout = nfm._tool("map_author_compiler")._dds_mip_layout(donor.plain(name))
                        texture_sizes[name.casefold()] = {"width": layout["width"], "height": layout["height"]}
                    except (ValueError, struct.error):
                        texture_sizes[name.casefold()] = None
                size = texture_sizes[name.casefold()]
                if size is not None:
                    textures.append({"reference": text, **size})
        if models or textures:
            options.append({"rule": block.name, "models": models, **({"textures": textures} if key.endswith(".trb") else {})})
    return options


def _tree_texture_source(target, original, path):
    """Compile a source-owned direct TRB leaf/billboard texture with donor layout."""
    name = _texture_resource(original)
    entry = target.entry(name)
    if entry is None or nfm._type_name(target, entry) != "texture" or entry["hd"] != 0:
        raise ValueError(f"TRB texture must be a direct TEXTURE resource: {original}")
    raw = target.plain(name)
    layout = nfm._tool("map_author_compiler")._dds_mip_layout(raw)
    fmt = {b"DXT1": 71, b"DXT5": 77}.get(layout["fourcc"])
    if fmt is None:
        raise ValueError(f"unsupported TRB texture format: {layout['fourcc']!r}")
    info = {"width": layout["width"], "height": layout["height"], "mips": layout["mips"], "format": fmt,
            "layer": len(raw) - 128}
    payload = grass.compile_slice(path, info)
    result = raw[:128] + payload
    return nfm._tool("cmpl_tool").compress_literal(result)


def _check_tree_attachments(target, original, model, strings):
    """The donor's TRB attachment prefixes must still resolve in an authored MDB."""
    donor = nfm._tool("mdb_tool").MDBModel(target.plain(_model_resource(original)))
    def bone_names(mdb):
        return [mdb.name_entries[i]["string"].casefold() for bone in mdb.bones
                if (i := struct.unpack_from("<I", bone)[0]) < len(mdb.name_entries)]
    before, after = bone_names(donor), bone_names(model)
    prefixes = {text.casefold() for text in strings if text.casefold() in {"miki", "eda"}}
    missing = [prefix for prefix in sorted(prefixes) if any(n.startswith(prefix) for n in before)
               and not any(n.startswith(prefix) for n in after)]
    if missing:
        raise ValueError(f"custom TRB model lacks donor attachment bone prefixes: {', '.join(missing)}")


def _source_archive(model_path):
    """Use the authored static compiler's existing DDS LOD and RAB writers."""
    model = model_path.read_bytes()
    name = _name(model_path.name, {".mdb"})
    compiler = nfm._tool("map_author_compiler")
    compress = nfm._tool("cmpl_tool").compress_exact
    rows = [{"name": name, "blob": compress(model), "tidx": 2, "hd": 0}]
    seen = set()
    for texture in nfm.textures_of(model):
        texture = _name(texture, {".dds"})
        if texture.casefold() in seen:
            continue
        seen.add(texture.casefold())
        hd = (model_path.parent / texture).read_bytes()
        lod, _report = compiler._make_lod_dds(hd)
        lod_name = str(Path(texture).with_suffix(".lod.dds"))
        lod_path = model_path.parent / lod_name
        if lod_path.is_file() and lod_path.read_bytes() != lod:
            raise ValueError(f"custom vegetation source has inconsistent LOD: {lod_path}")
        rows.extend([{"name": texture, "blob": compress(hd), "tidx": 1, "hd": 1},
                     {"name": lod_name, "blob": compress(lod), "tidx": 0, "hd": 0}])
    return nfm._tool("rab_tool").build_ssa(rows, 272, ["TEXTURE", "HD-TEXTURE", "MODEL"], preserve_order=True)


def read_recipe(recipe_path):
    recipe = json.loads(Path(recipe_path).read_text(encoding="utf-8-sig"))
    if not isinstance(recipe, dict) or recipe.get("schema") != SCHEMA:
        raise ValueError("unsupported custom vegetation recipe schema")
    rows = recipe.get("models")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        raise ValueError("custom vegetation recipe requires 1–128 model replacements")
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("custom vegetation model must be an object")
    return rows


def replace_models(mac: bytes, rab: bytes, active_rules, recipe_path: Path, *, rows=None, previous_models=(), rule_aliases=None):
    """Apply a source-owned recipe to the generated MAC/RAB in memory."""
    recipe_path = Path(recipe_path).resolve()
    if rows is None:
        rows = read_recipe(recipe_path)
    _builder, _templates, block_cls, parse_marc, build_marc = nfm._modules()
    blocks = parse_marc(mac)[1]
    target = _family(recipe_path.parent, "TARGET", rab, mac)
    if len(target.blocks) != len(blocks):
        raise ValueError("target MAC contains duplicate block names")
    active = {name.casefold() for name in active_rules}
    aliases = rule_aliases or {}
    merge = nfm.Merge(target)
    changed = {}
    applied = []
    previous = {(r["rule"].casefold(), r["original"].casefold()): r for r in previous_models
                if isinstance(r, dict) and isinstance(r.get("rule"), str)
                and isinstance(r.get("original"), str) and isinstance(r.get("imported"), str)
                and (r.get("field_rule") or r["rule"]).casefold() in target.blocks}
    seen = set()
    sources = {}
    for row in rows:
        rule = _name(row.get("rule"), {".mlb", ".trb"}).casefold()
        is_tree = rule.endswith(".trb")
        effective = aliases.get(rule, rule)
        if rule not in active:
            raise ValueError(f"this map does not grow {rule}: choose a plant that its vegetation uses (inactive rule)")
        if is_tree and effective == rule:
            raise ValueError("TRB imports require an isolated Field rule alias")
        is_texture = bool(row.get("texture_file"))
        original = _name(row.get("replace"), {"", ".dds"} if is_texture else {"", ".mdb", ".mdx"})
        key = (rule, original.casefold())
        if key in seen or effective not in target.blocks:
            raise ValueError(f"duplicate vegetation replacement: {rule}/{original}")
        seen.add(key)
        resource = _texture_resource if is_texture else _model_resource
        if target.entry(resource(original)) is None:
            raise ValueError(f"original vegetation resource missing from target RAB: {original}")
        payload = changed.get(effective, target.blocks[effective].payload)
        # Validate before reading or importing any external files.
        reference = original
        strings = {s.casefold() for s in _string_targets(payload).values()}
        if reference.casefold() not in strings and key in previous:
            reference = str(Path(previous[key]["imported"]).with_suffix(Path(original).suffix))
        if reference.casefold() not in strings:
            raise ValueError(f"Vegetation rule does not reference {original}")
        if is_texture:
            if not is_tree or row.get("model_file") or row.get("rab"):
                raise ValueError("texture_file is only valid for a direct TRB texture reference")
            if not isinstance(row["texture_file"], str):
                raise ValueError("TRB texture_file must be a path string")
            path = (recipe_path.parent / row["texture_file"]).resolve()
            if not path.is_file():
                raise ValueError(f"custom TRB texture is missing: {path}")
            blob = _tree_texture_source(target, original, path)
            source_id = hashlib.sha256(blob).hexdigest()
            alias = nfm.new_name(original, source_id, lambda _name: False)
            alias_dds = _texture_resource(alias)
            source_rab = nfm._tool("rab_tool").build_ssa([{"name": alias_dds, "tidx": 0, "hd": 0, "blob": blob}], 272, ["TEXTURE"], preserve_order=True)
            source = _family(path.parent, source_id, source_rab)
            merge.families.append(source)
            imported = merge.put(source, [alias_dds])[alias_dds.casefold()]
            changed[effective] = _rename_rule(payload, reference, str(Path(imported).with_suffix(Path(original).suffix)))
            applied.append({"rule": rule, "field_rule": effective, "original": original, "imported": imported,
                            "source_sha256": source_id, "resource_kind": "texture"})
            continue
        raw_path = row.get("model_file") or row.get("rab")
        if not isinstance(raw_path, str) or not raw_path or bool(row.get("model_file")) == bool(row.get("rab")):
            raise ValueError("choose exactly one custom vegetation source: model_file or rab")
        source_path = (recipe_path.parent / raw_path).resolve()
        direct = bool(row.get("model_file"))
        if source_path.suffix.lower() != (".mdb" if direct else ".rab") or not source_path.is_file():
            raise ValueError(f"custom vegetation source missing: {source_path}")
        source_name = _name(source_path.name if direct else row.get("model"), {".mdb"})
        if source_path not in sources:
            source_raw = _source_archive(source_path) if direct else source_path.read_bytes()
            source_id = hashlib.sha256(source_raw).hexdigest()
            sources[source_path] = (source_id, _family(source_path.parent, source_id, source_raw))
            merge.families.append(sources[source_path][1])
        source_id, source = sources[source_path]
        entry = source.entry(source_name)
        if entry is None or nfm._type_name(source, entry) != "model":
            raise ValueError(f"custom vegetation source model missing: {source_name}")
        model = source.plain(source_name)
        parsed = nfm._tool("mdb_tool").MDBModel(model)
        if parsed.version != 0x20 or not parsed.objects or not any(o["meshes"] for o in parsed.objects):
            raise ValueError(f"custom vegetation source is not an EDF6 model: {source_name}")
        if is_tree:
            _check_tree_attachments(target, original, parsed, strings)
        compiler = nfm._tool("map_author_compiler")
        for texture in nfm.textures_of(model):
            tex = source.entry(texture)
            if tex is None:
                raise ValueError(f"custom vegetation model is missing its DDS: {texture}")
            hd_data = source.plain(texture)
            compiler._dds_mip_layout(hd_data)
            texture_type = nfm._type_name(source, tex)
            if texture_type not in {"texture", "hd-texture"} or tex["hd"] != int(texture_type == "hd-texture"):
                raise ValueError(f"custom vegetation texture has wrong RAB type/HD flag: {texture}")
            if texture_type == "hd-texture":
                lod = str(Path(texture).with_suffix(".lod.dds"))
                lod_entry = source.entry(lod)
                if lod_entry is None or nfm._type_name(source, lod_entry) != "texture" or lod_entry["hd"] != 0:
                    raise ValueError(f"custom vegetation model is missing its LOD DDS: {lod}")
                lod_data = source.plain(lod)
                if compiler._make_lod_dds(hd_data)[0] != lod_data:
                    raise ValueError(f"custom vegetation model has inconsistent HD/LOD DDS: {texture}")
        alias = nfm.new_name(original, source_id + source_name, lambda name: source.entry(_model_resource(name)) is not None)
        alias_mdb = _model_resource(alias)
        source._entries[alias_mdb.casefold()] = dict(entry, name=alias_mdb)
        imported = merge.model(source, alias_mdb)
        if merge.missing:
            raise ValueError("custom vegetation model resource closure failed")
        final_reference = str(Path(imported).with_suffix(Path(original).suffix))
        changed[effective] = _rename_rule(payload, reference, final_reference)
        receipt = {"rule": rule, "original": original, "model": source_name, "imported": imported, "source_sha256": source_id}
        if is_tree:
            receipt["field_rule"] = effective
        applied.append(receipt)
    output_blocks = [block_cls(b.name, changed.get(b.name.casefold(), b.payload), b.u1, b.u2, b.u3) for b in blocks]
    out_mac = build_marc(output_blocks)
    if parse_marc(out_mac)[1] != output_blocks:
        raise ValueError("custom vegetation MAC readback failed")
    return out_mac, merge.build_rab(), [r for key, r in previous.items() if key not in seen] + applied
