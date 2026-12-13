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
    if (not isinstance(doc, dict) or doc.get("format") != FORMAT or not doc.get("source_rab_sha256") or
            not isinstance(doc.get("parameters"), list) or not isinstance(doc.get("textures"), list)):
        raise RabEditError("unsupported material edit document")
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
