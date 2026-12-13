"""Field kind-0 grass: native species registry and source-owned atlas slices.

The FMB stores species filenames, not individual DDS payloads. The runtime
resolves their stems through grass.merge.sgo into grass.merge.dds array slots.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import struct
import sys

import native_foreign_models as nfm
import native_field_materials as materials

_R53 = nfm.REPO / "Project/Source/Backend/edf6_map_tools/Backend/Experimental/r53_native_grass"
if str(_R53) not in sys.path:
    sys.path.insert(0, str(_R53))
from grass_semantics_policy_r45 import parse_grass_merge

ATLAS = "grass.merge.dds"
REGISTRY = "grass.merge.sgo"


def atlas_info(raw):
    """Use the existing Field DDS reader, with full grass payload validation."""
    if len(raw) < 148 or raw[:4] != b"DDS " or raw[84:88] != b"DX10":
        raise ValueError("grass atlas must be a DX10 DDS array")
    if struct.unpack_from("<I", raw, 4)[0] != 124 or struct.unpack_from("<II", raw, 76) != (32, 4):
        raise ValueError("invalid grass atlas header")
    h, w = struct.unpack_from("<II", raw, 12)
    mips = struct.unpack_from("<I", raw, 28)[0]
    fmt, dimension, misc, layers, misc2 = struct.unpack_from("<5I", raw, 128)
    if not (1 <= w <= 8192 and 1 <= h <= 8192 and 1 <= layers <= 2048
            and 1 <= mips <= max(w, h).bit_length() and dimension == 3 and not misc and not misc2):
        raise ValueError("unsupported grass atlas dimensions or mip layout")
    info = materials.array_info(raw)
    if len(raw) != info["offset"] + info["layer"] * layers:
        raise ValueError("incomplete/extra grass atlas payload")
    return info


def registry_info(block, atlas):
    registry = parse_grass_merge(block.payload)
    folded = {name.casefold(): slot for name, slot in registry.items()}
    if (len(folded) != len(registry) or len(registry) != struct.unpack_from("<I", block.payload, 8)[0]
            or not folded or any(not 0 <= slot < atlas["layers"] for slot in folded.values())):
        raise ValueError("grass registry contains invalid or ambiguous slots")
    return folded


def donor_grass(donor):
    block = donor.blocks.get(REGISTRY)
    entry = donor.entry(ATLAS)
    if block is None and entry is None:
        return None
    if block is None or entry is None or nfm._type_name(donor, entry) != "texture" or entry["hd"] != 0:
        raise ValueError("donor has incomplete grass registry/atlas resources")
    raw = donor.plain(ATLAS)
    info = atlas_info(raw)
    return block, entry, raw, info, registry_info(block, info)


def model_options(donor):
    data = donor_grass(donor)
    if data is None:
        return []
    _block, _entry, _raw, info, registry = data
    return [{"species": name, "slot": slot, "width": info["width"], "height": info["height"],
             "format": info["format"], "mips": info["mips"]} for name, slot in sorted(registry.items())]


def _image_slice(path, info):
    """Use the retained source texture and Field DDS encoders with cutout alpha."""
    backend = nfm.REPO / "Project/Source/Backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    import authoring_suite_terrain3d_fmep_arrays as encoder

    image = encoder._load_png_or_tga_rgba(path)
    if image.shape[:2] != (info["height"], info["width"]):
        raise ValueError(f'grass image must be PNG/TGA at {info["width"]} x {info["height"]}')
    if image[..., 3].max() < 128:
        raise ValueError("grass image contains no visible alpha-cutout pixels")
    return encoder._encode_slice_mip_chain(image, info["mips"], dxgi=info["format"],
                                           is_normal=False, grass_alpha=True)


def compile_slice(path, info):
    path = Path(path)
    if path.suffix.casefold() in {".png", ".tga"}:
        payload = _image_slice(path, info)
    elif path.suffix.casefold() == ".dds":
        raw = path.read_bytes()
        if raw[84:88] == b"DX10":
            other = atlas_info(raw)
            if other["layers"] != 1 or any(other[k] != info[k] for k in ("width", "height", "mips", "format")):
                raise ValueError("custom grass DDS must be one matching atlas layer")
            payload = raw[other["offset"]:]
        else:
            layout = nfm._tool("map_author_compiler")._dds_mip_layout(raw)
            if (layout["width"], layout["height"], layout["mips"], layout["fourcc"]) != (
                    info["width"], info["height"], info["mips"], {71: b"DXT1", 77: b"DXT5"}[info["format"]]):
                raise ValueError("custom grass DDS dimensions, mip count or format differ from donor")
            payload = raw[128:]
    else:
        raise ValueError("custom grass texture must be PNG, TGA or DDS")
    if len(payload) != info["layer"]:
        raise ValueError("custom grass DDS mip chain size differs from atlas layer")
    return payload


def prepare(donor, blocks, rab_rows, types, active_files, *, same_donor=False,
            species=None, texture=None, previous=()):
    """Transfer the native atlas and registry, then replace one explicitly named slice."""
    if bool(species) != bool(texture):
        raise ValueError("grass species and texture must be supplied together")
    if not active_files and not species:
        return blocks, rab_rows, list(previous), {"active_species": [], "unregistered_species": []}
    data = donor_grass(donor)
    active = {Path(name).stem.casefold() for name in active_files}
    if data is None:
        if species:
            raise ValueError("selected donor has no registered grass atlas")
        return blocks, rab_rows, list(previous), {"active_species": [], "unregistered_species": sorted(active)}
    block, entry, raw, info, registry = data
    old_blocks = [b for b in blocks if b.name.casefold() == REGISTRY]
    old_entries = [r for r in rab_rows if r["name"].casefold() == ATLAS]
    if len(old_blocks) > 1 or len(old_entries) > 1:
        raise ValueError("target has ambiguous grass registry/atlas resources")
    old_block = old_blocks[0] if old_blocks else None
    old_entry = old_entries[0] if old_entries else None
    has_grb = any(b.name.casefold().endswith(".grb") for b in blocks)
    if has_grb or (same_donor and old_block is not None and old_entry is not None):
        if old_block is None or old_entry is None:
            raise ValueError("existing grass rules lack their registry/atlas")
        if types[old_entry["tidx"]].casefold() != "texture" or old_entry["hd"] != 0:
            raise ValueError("existing grass atlas has incorrect RAB type")
        cmpl = nfm._tool("cmpl_tool")
        old_raw = cmpl.decompress(old_entry["blob"]) if old_entry["blob"][:4] == b"CMPL" else old_entry["blob"]
        old_info = atlas_info(old_raw)
        if registry_info(old_block, old_info) != registry or old_raw[:148] != raw[:148]:
            raise ValueError("existing grass registry/atlas conflicts with selected donor")
        if has_grb and not same_donor and old_raw != raw:
            raise ValueError("selected donor would replace an existing regional grass atlas")
        block, entry, raw = old_block, old_entry, old_raw
    updated = list(previous) if same_donor else []
    if updated and (old_block is None or old_entry is None):
        raise ValueError("previous custom grass atlas is missing")
    for row in updated:
        if not isinstance(row, dict):
            raise ValueError("invalid previous custom grass receipt")
        slot = row.get("slot")
        if type(slot) is not int or registry.get(row.get("species")) != slot:
            raise ValueError("previous custom grass slot no longer matches the registry")
        start = info["offset"] + slot * info["layer"]
        if hashlib.sha256(raw[start:start + info["layer"]]).hexdigest() != row.get("slice_sha256"):
            raise ValueError("previous custom grass slice is stale")
    if species:
        key = Path(species).stem.casefold()
        if key not in registry or key not in active:
            raise ValueError(f"grass species is not active in the generated Field: {species}")
        slot = registry[key]
        payload = compile_slice(texture, info)
        start = info["offset"] + slot * info["layer"]
        final = raw[:start] + payload + raw[start + info["layer"]:]
        if final != raw:
            cmpl = nfm._tool("cmpl_tool")
            # The existing native New Map builder uses literal CMPL for
            # large DDS arrays. Avoid a full dictionary recompression of all
            # unchanged donor slices after one visual edit.
            blob = cmpl.compress_literal(final)
            if cmpl.decompress(blob) != final:
                raise ValueError("custom grass atlas compression readback failed")
            entry = dict(entry, blob=blob)
        updated = [row for row in updated if row.get("slot") != slot] + [
            {"species": key, "slot": slot, "slice_sha256": hashlib.sha256(payload).hexdigest()}]
    type_index = next((i for i, t in enumerate(types) if t.casefold() == "texture"), None)
    if type_index is None:
        raise ValueError("target RAB lacks TEXTURE type")
    new_entry = dict(entry, tidx=type_index, hd=0)
    blocks = [block if b.name.casefold() == REGISTRY else b for b in blocks]
    if old_block is None:
        blocks.append(block)
    rab_rows = [new_entry if r["name"].casefold() == ATLAS else r for r in rab_rows]
    if old_entry is None:
        at = max((i + 1 for i, r in enumerate(rab_rows) if r["tidx"] == type_index), default=0)
        rab_rows.insert(at, new_entry)
    return blocks, rab_rows, updated, {"active_species": sorted(active & registry.keys()),
        "unregistered_species": sorted(active - registry.keys()), "atlas_layers": info["layers"],
        "atlas_dimensions": [info["width"], info["height"]], "atlas_format": info["format"]}
