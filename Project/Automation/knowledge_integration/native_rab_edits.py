"""NB-3.4: material parameters and textures of a native map copy (its own RAB only).

Document `edf6_native_rab_edits_v1`, made by the editor for one source RAB:
- `parameters`: {"mdb", "material" (index in the model), "name", "values"}. Only the floats of an
  existing parameter of type 0 (scalar), 1 (vector) or 2 (colour) change; nothing in the MDB moves.
- `textures`: {"entry", "layer", "file", "sha256"}. `file` (next to the document) holds the block data
  of one layer, every mip level, in exactly the layout of the original DDS; header, size, format and
  mip count cannot change. Terrain arrays (`<map>_color.dds`...) are edited under the copy's name.

A model or texture entry is shared by everything in the copy that names it. Generalises the NAT-12
R82 writers (native_compiled_mdb_material_patch, native_compiled_rab_dds_pair_patch), whose source
gates are for one sealed family; the readers and codecs are the same.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import native_field_fork as nff  # also puts the CompilerRuntime on the path

FORMAT = "edf6_native_rab_edits_v1"
PARAMETER_TYPES = {0: 1, 1: 2, 2: 4}  # type -> most components
LIMIT = 1.0e4
BLOCK_BYTES = {b"DXT1": 8, b"DXT3": 16, b"DXT5": 16, b"BC5U": 16, b"ATI2": 16,
               71: 8, 72: 8, 74: 16, 75: 16, 77: 16, 78: 16, 83: 16, 98: 16, 99: 16}


class RabEditError(ValueError):
    pass


def load(path: Path) -> dict:
    path = Path(path)
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(doc, dict) or doc.get("format") not in (FORMAT, "edf6_native_rab_edits_v2") or not doc.get("source_rab_sha256") or
            not isinstance(doc.get("parameters"), list) or not isinstance(doc.get("textures"), list)):
        raise RabEditError("unsupported material edit document")
    scopes = doc.get("variants", {})
    if not isinstance(scopes, dict) or bool(scopes) != (doc["format"] == "edf6_native_rab_edits_v2"):
        raise RabEditError("invalid variant table or version")
    for row in doc["parameters"] + doc["textures"]:
        if not isinstance(row, dict) or ("variant" in row and
                (not isinstance(row["variant"], str) or not row["variant"] or row["variant"] not in scopes)):
            raise RabEditError("unknown variant in material edit")
    for t in doc["textures"]:
        name = str(t.get("file", ""))
        if not name or Path(name).name != name:
            raise RabEditError("a texture file must be next to its document")
        data = (path.parent / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != str(t.get("sha256", "")).lower():
            raise RabEditError(f"texture file {name} has changed")
        t["data"] = data
    return doc


def dds_layout(dds: bytes) -> tuple[int, int, int]:
    """(data offset, layers, bytes of one layer); the whole file must be explained."""
    if len(dds) < 128 or dds[:4] != b"DDS " or struct.unpack_from("<I", dds, 4)[0] != 124:
        raise RabEditError("not a DDS texture")
    height, width = struct.unpack_from("<II", dds, 12)
    mips = max(1, struct.unpack_from("<I", dds, 28)[0])
    kind = dds[84:88]
    offset, layers = 128, 1
    if kind == b"DX10":
        kind, dimension, misc, layers = struct.unpack_from("<4I", dds, 128)
        offset = 148
        if dimension != 3 or misc & 4:
            raise RabEditError("only 2D textures can be edited")
    if kind not in BLOCK_BYTES:
        raise RabEditError(f"unsupported texture format {kind!r}")
    size = sum(max(1, ((width >> m) + 3) // 4) * max(1, ((height >> m) + 3) // 4) * BLOCK_BYTES[kind] for m in range(mips))
    if layers < 1 or mips > 16 or offset + layers * size != len(dds):
        raise RabEditError("DDS size does not match its header")
    return offset, layers, size


def patch_layer(dds: bytes, layer: int, data: bytes) -> bytes:
    offset, layers, size = dds_layout(dds)
    if not 0 <= layer < layers:
        raise RabEditError(f"texture has no layer {layer}")
    if len(data) != size:
        raise RabEditError(f"texture layer needs {size} bytes, got {len(data)}")
    at = offset + layer * size
    return dds[:at] + data + dds[at + size:]


def patch_parameter(mdb: bytes, material: int, name: str, values) -> bytes:
    from mdb_tool import MDBModel  # noqa: PLC0415
    model = MDBModel(mdb)
    if not isinstance(material, int) or not 0 <= material < len(model.materials):
        raise RabEditError(f"model has no material {material}")
    found = [(i, p) for i, p in enumerate(model.materials[material]["parameters"]) if p["name"] == name]
    if len(found) != 1:
        raise RabEditError(f"material {material} has {len(found)} parameters {name!r}")
    index, parameter = found[0]
    count = parameter["comp_count"]
    if parameter["type"] not in PARAMETER_TYPES or not 1 <= count <= PARAMETER_TYPES[parameter["type"]]:
        raise RabEditError(f"parameter {name!r} is not a number or colour")
    values = [float(v) for v in values]
    if len(values) != count or not all(math.isfinite(v) and abs(v) <= LIMIT for v in values):
        raise RabEditError(f"parameter {name!r} needs {count} finite numbers")
    entry = model.material_offset + material * 32
    at = entry + struct.unpack_from("<I", mdb, entry + 12)[0] + index * 32
    if at + 32 > len(mdb) or struct.unpack_from(f"<{count}f", mdb, at) != tuple(parameter["values"][:count]):
        raise RabEditError("MDB parameter table does not match the reader")
    out = mdb[:at] + struct.pack(f"<{count}f", *values) + mdb[at + 4 * count:]
    after = MDBModel(out).materials[material]["parameters"][index]
    if after["name"] != name or len(out) != len(mdb):
        raise RabEditError("parameter edit did not survive reading back")
    return out


def _encode(job: tuple[str, bytes]) -> tuple[str, bytes]:
    from cmpl_tool import compress_exact, decompress  # noqa: PLC0415
    name, raw = job
    blob = compress_exact(raw)
    if decompress(blob) != raw:
        raise RabEditError(f"{name}: compressed data does not read back")
    return name, blob


def apply(rab: bytes, doc: dict, source_family: str, copy_family: str) -> tuple[bytes, dict]:
    """`rab`: the copy's RAB, after its terrain texture aliases were added."""
    import rab_tool  # noqa: PLC0415
    from cmpl_tool import decompress  # noqa: PLC0415
    parsed = rab_tool.parse_ssa_bytes(rab)
    if rab_tool.build_ssa(parsed["entries"], parsed["ver"], parsed["types"], preserve_order=True) != rab:
        raise RabEditError("RAB no-op rebuild is not byte-exact; refusing to edit it")
    by_name: dict[str, int] = {}
    for i, e in enumerate(parsed["entries"]):
        if e["name"].lower() in by_name:
            raise RabEditError(f"RAB has two entries {e['name']}")
        by_name[e["name"].lower()] = i

    def entry_of(name: str) -> int:
        key = str(name).lower()
        if key.startswith(source_family.lower() + "_") and key.endswith(nff.TEXTURE_SUFFIXES):
            key = copy_family.lower() + key[len(source_family):]
        if key not in by_name:
            raise RabEditError(f"RAB has no entry {name}")
        return by_name[key]

    raws: dict[int, bytes] = {}

    def raw(i: int) -> bytes:
        if i not in raws:
            blob = parsed["entries"][i]["blob"]
            if blob[:4] != b"CMPL":
                raise RabEditError(f"{parsed['entries'][i]['name']} is not compressed; unsupported")
            raws[i] = decompress(blob)
        return raws[i]

    seen = set()
    for p in doc["parameters"]:
        i = entry_of(p["mdb"])
        key = (i, p["material"], p["name"])
        if key in seen:
            raise RabEditError(f"two edits of {p['name']} in {p['mdb']}")
        seen.add(key)
        if not str(p["mdb"]).lower().endswith(".mdb"):
            raise RabEditError("parameters belong to MDB models")
        raws[i] = patch_parameter(raw(i), p["material"], str(p["name"]), p["values"])
    for t in doc["textures"]:
        i = entry_of(t["entry"])
        key = (i, int(t["layer"]))
        if key in seen:
            raise RabEditError(f"two edits of {t['entry']} layer {t['layer']}")
        seen.add(key)
        raws[i] = patch_layer(raw(i), int(t["layer"]), t["data"])
    changed = {i: r for i, r in raws.items() if r != decompress(parsed["entries"][i]["blob"])}
    if not changed:
        return rab, {"parameters": len(doc["parameters"]), "textures": len(doc["textures"]), "entries_changed": []}
    entries = [dict(e) for e in parsed["entries"]]
    jobs = [(str(i), r) for i, r in changed.items()]
    if sum(len(r) for _n, r in jobs) > 4_000_000 and len(jobs) > 1:
        with ProcessPoolExecutor(min(4, len(jobs))) as pool:
            done = list(pool.map(_encode, jobs))
    else:
        done = [_encode(j) for j in jobs]
    for name, blob in done:
        entries[int(name)]["blob"] = blob
    out = rab_tool.build_ssa(entries, parsed["ver"], parsed["types"], preserve_order=True)
    check = rab_tool.parse_ssa_bytes(out)
    if len(check["entries"]) != len(entries):
        raise RabEditError("RAB entry count changed")
    for i, (a, b) in enumerate(zip(parsed["entries"], check["entries"])):
        if (a["name"], a["tidx"], a["hd"]) != (b["name"], b["tidx"], b["hd"]) or (i not in changed and a["blob"] != b["blob"]):
            raise RabEditError(f"RAB entry {a['name']} changed unexpectedly")
        if i in changed and decompress(b["blob"]) != changed[i]:
            raise RabEditError(f"RAB entry {a['name']} does not read back")
    return out, {"parameters": len(doc["parameters"]), "textures": len(doc["textures"]),
                 "entries_changed": sorted(parsed["entries"][i]["name"] for i in changed)}


def variants(mac, rab, doc, body_prefixes=None):
    """Fork static models and their local DDS families before applying per-scope edits.

    EDF6 finds the collision body of a map object by its model name (`<model>.<node>` in the MAD).
    `body_prefixes` (casefolded body names before the first dot of the map's MAD) lets a variant keep
    its collision: its `<model>.hkt` reference gets the new model name and the report row says which
    bodies the caller copies under that name (`bodies`: old prefix -> new prefix)."""
    import native_foreign_models as fm
    import rab_tool
    from cmpl_tool import decompress

    mb, mo = fm.mac_tables(mac)
    donor = fm.DonorMap(mb, mo)
    table = donor.mapo
    parsed = rab_tool.parse_ssa_bytes(rab)
    entries = parsed["entries"]
    by_name = {e["name"].casefold(): e for e in entries}
    if len(by_name) != len(entries) or rab_tool.build_ssa(entries, parsed["ver"], parsed["types"], preserve_order=True) != rab:
        raise RabEditError("ambiguous or non-reproducible source archive")
    taken = set(by_name)
    taken.update(donor.asset_name(i).casefold() for i in range(donor.t2c))
    block_names = {b.name.casefold() for b in fm._modules()[3](mac)[1]}
    bindings, extra, names, report = {}, {}, {}, []
    pointers = {}
    out = bytearray(mo)

    def clone(key, new, blob=None):
        e = by_name[key]
        extra.setdefault(key, []).append(dict(e, name=new, blob=e["blob"] if blob is None else blob))
        taken.add(new.casefold())

    def point(row, offset, name):
        if name not in pointers:
            pointers[name] = len(out)
            out.extend((name + "\0").encode("utf-16-le"))
        struct.pack_into("<i", out, row + offset, pointers[name] - row)

    def slots(row):
        return row["slots"] + (row["far"]["slots"] if row["far"] else [])

    owners = {}
    for i in range(donor.t2c):
        for slot in slots(table.object_row(i)):
            owners.setdefault(slot, set()).add(i)
    for label, item in sorted(doc["variants"].items()):
        if not label.strip() or not isinstance(item, dict):
            raise RabEditError("invalid variant")
        model = item["model"].casefold()
        indices = item["indices"]
        if not model.endswith(".mdb") or model not in by_name or not isinstance(indices, list) or not indices:
            raise RabEditError(f"{label}: select a local static model")
        if any(type(i) is not int or not 0 <= i < donor.t2c for i in indices) or len(set(indices)) != len(indices):
            raise RabEditError(f"{label}: invalid placement list")
        asset = model[:-4] + ".mdx"
        if model[:-4] + ".mab" in block_names:
            raise RabEditError(f"{model} has additional parts and is not a standalone static model")
        new = fm.new_name(model, label, lambda x: x.casefold() in taken or x[:-4].casefold()+".mdx" in taken)
        dest = new[:-4] + ".mdx"
        taken.add(dest.casefold())
        rename = {model: new, asset: dest}
        bodies = {}
        if body_prefixes is not None and model[:-4] in body_prefixes:
            if new[:-4].casefold() in body_prefixes:
                raise RabEditError(f"{label}: the collision name {new[:-4]} is taken")
            rename[model[:-4] + ".hkt"] = new[:-4] + ".hkt"
            bodies[model[:-4]] = new[:-4]
        texture_map = {}
        mdb = decompress(by_name[model]["blob"])
        for tex in sorted({t.casefold() for t in fm.textures_of(mdb)}):
            if tex not in by_name:
                continue  # external game resource, never edited by a variant
            if not tex.endswith(".dds") or tex.endswith(".lod.dds"):
                raise RabEditError(f"unsupported local model texture {tex}")
            other = fm.new_name(tex, label + model, lambda x: x.casefold() in taken or x[:-4].casefold()+".lod.dds" in taken)
            clone(tex, other)
            texture_map[tex] = other
            lod = tex[:-4] + ".lod.dds"
            if lod in by_name:
                texture_map[lod] = other[:-4] + ".lod.dds"
                clone(lod, texture_map[lod])
        modified = fm.rename_textures(mdb, texture_map)
        clone(model, new, _encode((model, modified))[1])
        names[label] = {model: new, **texture_map}
        for i in indices:
            if i in bindings or donor.asset_name(i).casefold() != asset:
                raise RabEditError(f"{label}: overlapping or mismatched placement {i}")
            obj = fm.take_object(donor, i)
            bindings[i] = fm.renamed(obj, rename)
            row = table.object_row(i)
            matches = 0
            for slot in slots(row):
                values = table.slot_row(slot)
                for off in donor.strings:
                    key = str(values[off]).casefold()
                    if key in rename:
                        if not owners[slot].issubset(indices):
                            raise RabEditError(f"{label}: slot shared outside selection")
                        point(table.so + slot * 60, off, rename[key])
                        matches += key == model
            if not matches:
                raise RabEditError(f"{label}: placement {i} has no matching mesh")
            for off in (16, 20):
                key = str(row[off]).casefold()
                if key in rename:
                    point(table.objo + 28*i, off, rename[key])
        report.append(dict(name=label, model=new, source=model, indices=indices, textures=texture_map, bodies=bodies))
    struct.pack_into("<I", out, 0x4c, (len(out) - table.st)//2)
    new_mb, _ = fm.append_mapb(mb, [], "", rebind=bindings)
    check = fm.DonorMap(new_mb, bytes(out))
    if check.t2c != donor.t2c:
        raise RabEditError("placement count changed")
    for i in range(check.t2c):
        if i in bindings:
            if check.asset_name(i) != bindings[i]["asset_name"] or fm.named(fm.take_object(check, i)) != fm.named(bindings[i]):
                raise RabEditError(f"variant did not read back at {i}")
        elif check.parent(i) != donor.parent(i):
            raise RabEditError(f"unexpected reassignment at {i}")
    new_entries = [v for e in entries for v in (e, *extra.get(e["name"].casefold(), []))]
    new_rab = rab_tool.build_ssa(new_entries, parsed["ver"], parsed["types"], preserve_order=True)
    back = rab_tool.parse_ssa_bytes(new_rab)["entries"]
    if len(back) != len(new_entries) or any(any(a[k] != b[k] for k in ("name","tidx","blob","hd")) for a,b in zip(back,new_entries)):
        raise RabEditError("variant archive failed readback")
    edits = dict(doc)
    for group, field in (("textures", "entry"), ("parameters", "mdb")):
        edits[group] = []
        for edit in doc[group]:
            row = dict(edit)
            if row.get("variant"):
                mapping = names.get(row["variant"], {})
                key = row[field].casefold()
                if key not in mapping:
                    raise RabEditError(f"{key} does not belong to this variant")
                row[field] = mapping[key]
            edits[group].append(row)
    return fm.replace_tables(mac, new_mb, bytes(out)), new_rab, edits, report
