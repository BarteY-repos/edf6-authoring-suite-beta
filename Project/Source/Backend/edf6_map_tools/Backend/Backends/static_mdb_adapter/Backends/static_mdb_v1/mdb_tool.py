"""Canonical EDF5 -> EDF6 MDB source-driven converter.

MDB is CONVERT_REQUIRED for canonical output. A header/sub-version-only patch may
pass a loader gate for some assets, but it is not treated as native parity.
This file consolidates the current source-driven MDB conversion lineage.

Historical implementation description follows.

mdb_convert.py — EDF5 -> EDF6 MDB (3D Model) source-driven converter.

Transforms EDF5 MDBs (version 0x14) to EDF6 MDBs (version 0x20):
1. Upgrades header version to 0x20 and preserves model sub-versions.
2. Resolves and encodes all string tables using strict entry-relative offsets:
   - Name table (4B each): name_abs - entry_abs
   - Texture table (16B each): name_abs - entry_abs, file_abs - entry_abs
   - Material table (32B each): shader_abs - entry_abs, param_abs - entry_abs, tex_abs - entry_abs
   - Material parameters (32B each): pname_abs - entry_abs
   - Material samplers (28B each): slot_name_abs - entry_abs
   - Object table (16B each): mesh_info_abs - entry_abs
   - Mesh info (40B each): decl_abs - entry_abs, vdata_abs - entry_abs, idata_abs - entry_abs
   - Vertex declarations (16B each): sem_name_abs - entry_abs
3. Decodes vertex layout declarations using verified format widths:
   - Type 1: float32[4] (16 B) — blend weights
   - Type 4: float32[3] (12 B) — 3D vectors
   - Type 7: float16[4] (8 B) — positions, normals, tangents, binormals
   - Type 12: float32[2] (8 B) — UV texcoords
   - Type 21: uint8[4] (4 B) — blend indices
4. Standardizes vertex declaration ordering to canonical EDF6 layout:
   POSITION -> NORMAL -> BINORMAL -> TANGENT -> TEXCOORD(0..N) -> BLENDWEIGHT -> BLENDINDICES.
5. Re-interleaves vertex streams to match the new declaration offsets.
6. Reconstructs the EDF6/v32 Object-name role from each source Object linked-bone reference; paired target corpus confirms first Object name == linked bone name for 165/165 matched objects.
7. Produces a fully compliant EDF6 MDB binary adhering to native section ordering:
   Header -> Names -> Bones -> Textures -> Materials -> Objects -> Mesh Infos -> Declarations -> Index Data -> Vertex Data -> String Pool.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

FORMAT_WIDTHS = {1: 16, 4: 12, 7: 8, 12: 8, 21: 4}

SEMANTIC_PRIORITY = {
    "POSITION": 10,
    "NORMAL": 20,
    "BINORMAL": 30,
    "TANGENT": 40,
    "TEXCOORD": 50,
    "COLOR": 60,
    "BLENDWEIGHT": 70,
    "BLENDINDICES": 80,
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def align(val: int, boundary: int) -> int:
    rem = val % boundary
    return val if rem == 0 else val + (boundary - rem)


def read_ascii_rel(d: bytes, base: int, rel: int) -> str:
    if rel == 0:
        return ""
    off = base + rel
    if not (0 <= off < len(d)):
        return ""
    end = off
    while end < len(d) and 32 <= d[end] <= 126:
        end += 1
    return d[off:end].decode("latin1", "replace")


def read_utf16_rel(d: bytes, base: int, rel: int) -> str:
    if rel == 0:
        return ""
    off = base + rel
    if not (0 <= off < len(d)):
        return ""
    end = off
    while end + 1 < len(d) and d[end:end + 2] != b"\x00\x00":
        end += 2
    return d[off:end].decode("utf-16-le", "replace")


def decode_lane(fmt: int, raw: bytes) -> tuple:
    if fmt == 1:
        return struct.unpack("<4f", raw)
    if fmt == 4:
        return struct.unpack("<3f", raw)
    if fmt == 7:
        return struct.unpack("<4e", raw)
    if fmt == 12:
        return struct.unpack("<2f", raw)
    if fmt == 21:
        return struct.unpack("<4B", raw)
    raise ValueError(f"Unsupported declaration format {fmt}")


def encode_lane(fmt: int, values: tuple) -> bytes:
    if fmt == 1:
        return struct.pack("<4f", *values)
    if fmt == 4:
        return struct.pack("<3f", *values)
    if fmt == 7:
        return struct.pack("<4e", *values)
    if fmt == 12:
        return struct.pack("<2f", *values)
    if fmt == 21:
        return struct.pack("<4B", *[int(v) & 0xFF for v in values])
    raise ValueError(f"Unsupported declaration format {fmt}")


class MDBModel:
    def __init__(self, raw: bytes):
        self.raw = raw
        if len(raw) < 0x30 or raw[:4] != b"MDB0":
            raise ValueError("Not a valid MDB0 file")
        self._parse()

    def _parse(self):
        d = self.raw
        hdr = struct.unpack_from("<12I", d, 0)
        self.magic = d[:4].decode("latin1")
        self.version = hdr[1]
        self.name_count = hdr[2]
        self.name_offset = hdr[3]
        self.bone_count = hdr[4]
        self.bone_offset = hdr[5]
        self.object_count = hdr[6]
        self.object_offset = hdr[7]
        self.material_count = hdr[8]
        self.material_offset = hdr[9]
        self.texture_count = hdr[10]
        self.texture_offset = hdr[11]

        # Parse Name table (entry-relative UTF-16 offsets)
        self.name_entries = []
        pool_offsets = []
        for i in range(self.name_count):
            eo = self.name_offset + i * 4
            rel = struct.unpack_from("<I", d, eo)[0]
            s = read_utf16_rel(d, eo, rel) if rel != 0 else ""
            abs_off = (eo + rel) if rel != 0 else 0
            if abs_off:
                pool_offsets.append(abs_off)
            self.name_entries.append({"rel": rel, "string": s, "_abs": abs_off})

        # Parse Bone table (192 bytes each)
        self.bones = []
        for i in range(self.bone_count):
            bo = self.bone_offset + i * 192
            self.bones.append(d[bo : bo + 192])

        # Parse Texture table (16 bytes each, entry-relative UTF-16 offsets)
        self.textures = []
        for i in range(self.texture_count):
            to = self.texture_offset + i * 16
            tidx, n_rel, f_rel, res = struct.unpack_from("<4I", d, to)
            tname = read_utf16_rel(d, to, n_rel)
            fname = read_utf16_rel(d, to, f_rel)
            n_abs = (to + n_rel) if n_rel != 0 else 0
            f_abs = (to + f_rel) if f_rel != 0 else 0
            if n_abs:
                pool_offsets.append(n_abs)
            if f_abs:
                pool_offsets.append(f_abs)
            self.textures.append({
                "index": tidx,
                "name": tname,
                "filename": fname,
                "reserved": res,
                "_n_abs": n_abs,
                "_f_abs": f_abs,
            })

        # Parse Material table (32 bytes each) + parameters & textures
        self.materials = []
        for i in range(self.material_count):
            mo = self.material_offset + i * 32
            midx, prio, layer, name_idx, s_rel, p_rel, p_cnt, t_rel, t_cnt, flags = struct.unpack_from("<HBBiIIIIIB3x", d, mo)
            shader_name = read_utf16_rel(d, mo, s_rel)
            s_abs = (mo + s_rel) if s_rel != 0 else 0
            if s_abs:
                pool_offsets.append(s_abs)
            
            # Parameters (32 bytes each, relative to material entry)
            params = []
            param_base = mo + p_rel
            for pi in range(p_cnt):
                po = param_base + pi * 32
                v1, v2, v3, v4, v5, v6, pn_rel, ptype, pcomp, pad = struct.unpack_from("<6fIBBH", d, po)
                pname = read_ascii_rel(d, po, pn_rel)
                pn_abs = (po + pn_rel) if pn_rel != 0 else 0
                if pn_abs:
                    pool_offsets.append(pn_abs)
                params.append({
                    "values": [v1, v2, v3, v4, v5, v6],
                    "name": pname,
                    "type": ptype,
                    "comp_count": pcomp,
                    "_pad": pad,
                    "_pn_abs": pn_abs,
                })

            # Textures/Samplers (28 bytes each, relative to material entry)
            tex_samplers = []
            tex_base = mo + t_rel
            for ti in range(t_cnt):
                tso = tex_base + ti * 28
                t_idx, tn_rel, flags_s, filt, u, v, w, aniso, min_lod, max_lod, lod_bias = struct.unpack_from("<IIHHBBBbfff", d, tso)
                slot_name = read_ascii_rel(d, tso, tn_rel)
                tn_abs = (tso + tn_rel) if tn_rel != 0 else 0
                if tn_abs:
                    pool_offsets.append(tn_abs)
                tex_samplers.append({
                    "texture_index": t_idx,
                    "slot_name": slot_name,
                    "sampler_flags": flags_s,
                    "filter": filt,
                    "address_u": u,
                    "address_v": v,
                    "address_w": w,
                    "max_aniso": aniso,
                    "min_lod": min_lod,
                    "max_lod": max_lod,
                    "lod_bias": lod_bias,
                    "_tn_abs": tn_abs,
                })

            self.materials.append({
                "index": midx,
                "priority": prio,
                "layer": layer,
                "name_index": name_idx,
                "shader_name": shader_name,
                "flags": flags,
                "parameters": params,
                "samplers": tex_samplers,
                "_s_abs": s_abs,
            })

        # Parse Object table & Meshes
        self.objects = []
        for i in range(self.object_count):
            oo = self.object_offset + i * 16
            oi, name_ref, mesh_cnt, mesh_rel = struct.unpack_from("<4I", d, oo)
            mesh_base = oo + mesh_rel
            meshes = []
            for mi in range(mesh_cnt):
                mo = mesh_base + mi * 40
                topo, skinned, bones_pv, res_b = struct.unpack_from("<BBBb", d, mo)
                mat_idx, res_u, decl_rel = struct.unpack_from("<iII", d, mo + 4)
                stride, decl_cnt = struct.unpack_from("<HH", d, mo + 16)
                v_cnt, mesh_idx, vdata_rel, idx_cnt, idata_rel = struct.unpack_from("<IIIII", d, mo + 20)
                
                # Parse declarations (16 bytes each, entry-relative string offsets)
                decl_off = mo + decl_rel
                decls = []
                for di in range(decl_cnt):
                    deo = decl_off + di * 16
                    fmt, byte_off, stream, str_rel = struct.unpack("<4I", d[deo : deo + 16])
                    sem_name = read_ascii_rel(d, deo, str_rel).upper()
                    str_abs = (deo + str_rel) if str_rel != 0 else 0
                    if str_abs:
                        pool_offsets.append(str_abs)
                    decls.append({
                        "format": fmt,
                        "byte_offset": byte_off,
                        "stream": stream,
                        "semantic_name": sem_name,
                        "width": FORMAT_WIDTHS.get(fmt, 0),
                        "_str_abs": str_abs,
                    })

                # Parse vertex data
                vdata_off = mo + vdata_rel
                vdata = d[vdata_off : vdata_off + v_cnt * stride]

                # Parse index data
                idata_off = mo + idata_rel
                idata = d[idata_off : idata_off + idx_cnt * 2]

                meshes.append({
                    "topology": topo,
                    "skinned": skinned,
                    "bones_per_vertex": bones_pv,
                    "_res_b": res_b,
                    "material_index": mat_idx,
                    "_res_u": res_u,
                    "stride": stride,
                    "vertex_count": v_cnt,
                    "mesh_index": mesh_idx,
                    "index_count": idx_cnt,
                    "declarations": decls,
                    "vertex_data": vdata,
                    "index_data": idata,
                    "_orig_decl_off": decl_off,
                    "_orig_vtx_off": vdata_off,
                    "_orig_idx_off": idata_off,
                })

            self.objects.append({
                "index": oi,
                "name_ref": name_ref,
                "meshes": meshes,
            })

        self.string_pool_offset = min(pool_offsets) if pool_offsets else len(d)
        self.string_pool_bytes = d[self.string_pool_offset:]
        last_v_end = max((m["_orig_vtx_off"] + len(m["vertex_data"]) for o in self.objects for m in o["meshes"]), default=0)
        self._pool_pad = max(0, self.string_pool_offset - last_v_end)


def convert_model_to_edf6(src: MDBModel, *, preserve_declaration_layout: bool = False) -> bytes:
    """Convert/serialize an MDB model to EDF6 v0x20.

    By default this retains the historical source-conversion behavior and
    canonicalizes declaration order.  ``preserve_declaration_layout`` is only
    for already-authored EDF6-native-layout profiles whose byte offsets and
    repeated TEXCOORD occurrence order are part of the target ABI.
    """
    
    # 1. Process Meshes & Reorder Declarations to EDF6 Standard
    converted_objects = []
    for obj in src.objects:
        conv_meshes = []
        for m in obj["meshes"]:
            decls = m["declarations"]
            v_cnt = m["vertex_count"]
            orig_stride = m["stride"]
            orig_vdata = m["vertex_data"]

            if preserve_declaration_layout:
                # Native EDF6 Build-family layouts are not equivalent to the
                # generic semantic sort.  In particular the audited
                # Build_Basic_NC corpus uses BINORMAL, TEXCOORD1, TANGENT,
                # NORMAL, POSITION, TEXCOORD0, TEXCOORD2, BLENDWEIGHT,
                # BLENDINDICES at fixed offsets. Preserve both declaration
                # occurrence order and physical lane offsets exactly.
                new_decls = [dict(d, orig_decl=d) for d in decls]
                new_stride = orig_stride
                new_vdata = bytearray(orig_vdata)
            else:
                # Historical EDF5->EDF6 source conversion path: canonicalize
                # semantic order while retaining source occurrence semantics.
                def sort_key(d):
                    prio = SEMANTIC_PRIORITY.get(d["semantic_name"], 99)
                    return (prio, d["stream"], d["semantic_name"])

                sorted_decls = sorted(decls, key=sort_key)
                new_decls = []
                curr_off = 0
                for d in sorted_decls:
                    w = d["width"]
                    new_decls.append({
                        "format": d["format"],
                        "byte_offset": curr_off,
                        "stream": d["stream"],
                        "semantic_name": d["semantic_name"],
                        "width": w,
                        "orig_decl": d,
                    })
                    curr_off += w

                new_stride = curr_off
                if new_stride != orig_stride:
                    new_stride = orig_stride
                new_vdata = bytearray(v_cnt * new_stride)
                for vi in range(v_cnt):
                    for nd in new_decls:
                        od = nd["orig_decl"]
                        src_pos = vi * orig_stride + od["byte_offset"]
                        dst_pos = vi * new_stride + nd["byte_offset"]
                        raw_val = orig_vdata[src_pos : src_pos + nd["width"]]
                        new_vdata[dst_pos : dst_pos + nd["width"]] = raw_val

            conv_meshes.append({
                "topology": m["topology"],
                "skinned": m["skinned"],
                "bones_per_vertex": m["bones_per_vertex"],
                "material_index": m["material_index"],
                "stride": new_stride,
                "vertex_count": v_cnt,
                "mesh_index": m["mesh_index"],
                "index_count": m["index_count"],
                "declarations": new_decls,
                "vertex_data": bytes(new_vdata),
                "index_data": m["index_data"],
            })

        converted_objects.append({
            "index": obj["index"],
            "name_ref": obj["name_ref"],
            "meshes": conv_meshes,
        })

    # 2. Reconstruct the EDF6/v32 Object-name role in the name table.
    #
    # In EDF5/v20 the first Object dword commonly points at the dummy ``mdl``
    # name, while the second dword links the Object to its bone/node.  Across
    # the paired EDF6 corpus, v32 instead uses the first dword as a dedicated
    # Object-name-table entry and the second dword remains the linked bone/node
    # index.  The two resolve to the same semantic name in 165/165 matched
    # target objects.  Reconstruct that invariant directly from the source
    # bone graph: append one role-specific name entry per Object, preserving all
    # legacy indices, and point Object.index at that new entry.
    output_name_entries = [dict(name) for name in src.name_entries]
    for obj in converted_objects:
        bone_index = int(obj["name_ref"])
        if not (0 <= bone_index < len(src.bones)):
            raise ValueError(f"Object bone link OOB: {bone_index} / {len(src.bones)}")
        bone_name_index = struct.unpack_from("<I", src.bones[bone_index], 16)[0]
        if not (0 <= bone_name_index < len(src.name_entries)):
            raise ValueError(f"Object linked bone name index OOB: {bone_name_index} / {len(src.name_entries)}")
        object_name = src.name_entries[bone_name_index]["string"]
        if not object_name:
            raise ValueError("Object linked bone has an empty name")
        obj["index"] = len(output_name_entries)
        output_name_entries.append({"rel": 0, "string": object_name})

    # 3. Build String Pool
    ascii_strings: dict[str, int] = {}
    utf16_strings: dict[str, int] = {}

    def add_ascii(s: str):
        if s and s not in ascii_strings:
            ascii_strings[s] = 0

    def add_utf16(s: str):
        if s and s not in utf16_strings:
            utf16_strings[s] = 0

    for name in output_name_entries:
        if name["string"]:
            add_utf16(name["string"])
    for t in src.textures:
        if t["name"]: add_utf16(t["name"])
        if t["filename"]: add_utf16(t["filename"])
    for mat in src.materials:
        if mat["shader_name"]: add_utf16(mat["shader_name"])
        for p in mat["parameters"]:
            if p["name"]: add_ascii(p["name"])
        for s in mat["samplers"]:
            if s["slot_name"]: add_ascii(s["slot_name"])
    for obj in converted_objects:
        for m in obj["meshes"]:
            for d in m["declarations"]:
                if d["semantic_name"]: add_ascii(d["semantic_name"])

    # Compute Table Offsets
    header_size = 0x30
    names_offset = header_size
    bones_offset = names_offset + len(output_name_entries) * 4
    textures_offset = bones_offset + src.bone_count * 192
    materials_offset = textures_offset + src.texture_count * 16

    mat_records_size = src.material_count * 32
    curr_mat_sub_rel = mat_records_size
    mat_sub_offsets = []
    for mat in src.materials:
        p_rel = curr_mat_sub_rel
        curr_mat_sub_rel += len(mat["parameters"]) * 32
        t_rel = curr_mat_sub_rel
        curr_mat_sub_rel += len(mat["samplers"]) * 28
        mat_sub_offsets.append((p_rel, t_rel))

    objects_offset = materials_offset + curr_mat_sub_rel

    total_objs = len(converted_objects)
    obj_records_size = total_objs * 16

    total_meshes = sum(len(o["meshes"]) for o in converted_objects)
    mesh_records_size = total_meshes * 40

    mesh_info_base = objects_offset + obj_records_size
    decl_base = mesh_info_base + mesh_records_size

    total_decls = sum(sum(len(m["declarations"]) for m in o["meshes"]) for o in converted_objects)
    decl_size = total_decls * 16

    index_base = align(decl_base + decl_size, 4)
    total_index_bytes = sum(sum(len(m["index_data"]) for m in o["meshes"]) for o in converted_objects)

    vertex_base = align(index_base + total_index_bytes, 16)
    # Native EDF6 multi-mesh models align every individual vertex-buffer start
    # to 16 bytes.  The historical writer only aligned the first buffer, which
    # was sufficient for one-mesh authored assets but is not a generic contract.
    vertex_cursor = vertex_base
    for obj in converted_objects:
        for m in obj["meshes"]:
            vertex_cursor = align(vertex_cursor, 16)
            m["_planned_vertex_off"] = vertex_cursor
            vertex_cursor += len(m["vertex_data"])
    string_pool_offset = align(vertex_cursor, 16)

    # Build String Pool Blob (ASCII strings first, then UTF-16 aligned)
    str_blob = bytearray()
    for s in sorted(ascii_strings.keys()):
        ascii_strings[s] = string_pool_offset + len(str_blob)
        str_blob.extend(s.encode("latin1") + b"\x00")

    if len(str_blob) % 2 != 0:
        str_blob.append(0)

    for s in sorted(utf16_strings.keys()):
        utf16_strings[s] = string_pool_offset + len(str_blob)
        str_blob.extend(s.encode("utf-16-le") + b"\x00\x00")

    while len(str_blob) % 16 != 0:
        str_blob.append(0)

    # 3. Assemble Output Binary
    out = bytearray()

    # Header (0x30 bytes)
    out.extend(struct.pack(
        "<12I",
        0x3042444D,  # 'MDB0'
        0x20,        # EDF6 version
        len(output_name_entries),
        names_offset,
        src.bone_count,
        bones_offset,
        total_objs,
        objects_offset,
        src.material_count,
        materials_offset,
        src.texture_count,
        textures_offset,
    ))

    # Name Table (entry-relative offsets: name_abs - entry_abs)
    for i, name in enumerate(output_name_entries):
        eo = names_offset + i * 4
        if name["string"] and name["string"] in utf16_strings:
            target_abs = utf16_strings[name["string"]]
            rel = target_abs - eo
            out.extend(struct.pack("<I", rel))
        else:
            out.extend(struct.pack("<I", 0))

    # Bone Table
    for b in src.bones:
        out.extend(b)

    # Texture Table (entry-relative offsets: name_abs - to, file_abs - to)
    for i, t in enumerate(src.textures):
        to = textures_offset + i * 16
        n_rel = (utf16_strings[t["name"]] - to) if t["name"] and t["name"] in utf16_strings else 0
        f_rel = (utf16_strings[t["filename"]] - to) if t["filename"] and t["filename"] in utf16_strings else 0
        out.extend(struct.pack("<4I", t["index"], n_rel, f_rel, t["reserved"]))

    # Material Records (entry-relative offsets)
    for i, mat in enumerate(src.materials):
        p_rel, t_rel = mat_sub_offsets[i]
        entry_abs = materials_offset + i * 32
        param_abs = materials_offset + p_rel
        tex_abs = materials_offset + t_rel
        s_rel = (utf16_strings[mat["shader_name"]] - entry_abs) if mat["shader_name"] and mat["shader_name"] in utf16_strings else 0
        out.extend(struct.pack(
            "<HBBiIIIIIB3x",
            mat["index"],
            mat["priority"],
            mat["layer"],
            mat["name_index"],
            s_rel,
            param_abs - entry_abs,
            len(mat["parameters"]),
            tex_abs - entry_abs,
            len(mat["samplers"]),
            mat["flags"],
        ))

    # Material Parameters & Samplers (entry-relative string offsets)
    for i, mat in enumerate(src.materials):
        p_rel, t_rel = mat_sub_offsets[i]
        param_base_abs = materials_offset + p_rel
        for pi, p in enumerate(mat["parameters"]):
            po = param_base_abs + pi * 32
            pn_rel = (ascii_strings[p["name"]] - po) if p["name"] and p["name"] in ascii_strings else 0
            out.extend(struct.pack(
                "<6fIBBH",
                *p["values"],
                pn_rel,
                p["type"],
                p["comp_count"],
                0,
            ))

        tex_base_abs = materials_offset + t_rel
        for ti, s in enumerate(mat["samplers"]):
            tso = tex_base_abs + ti * 28
            sn_rel = (ascii_strings[s["slot_name"]] - tso) if s["slot_name"] and s["slot_name"] in ascii_strings else 0
            out.extend(struct.pack(
                "<IIHHBBBbfff",
                s["texture_index"],
                sn_rel,
                s["sampler_flags"],
                s["filter"],
                s["address_u"],
                s["address_v"],
                s["address_w"],
                s["max_aniso"],
                s["min_lod"],
                s["max_lod"],
                s["lod_bias"],
            ))

    # Calculate exact offsets for each mesh
    curr_mesh_info_off = mesh_info_base
    curr_decl_off = decl_base
    curr_index_off = index_base
    curr_vertex_off = vertex_base

    mesh_plans = []
    for oi, obj in enumerate(converted_objects):
        obj_entry_off = objects_offset + oi * 16
        obj_mesh_info_start = curr_mesh_info_off
        obj_plans = []

        for mi, m in enumerate(obj["meshes"]):
            m_decl_off = curr_decl_off
            curr_decl_off += len(m["declarations"]) * 16

            m_index_off = curr_index_off
            curr_index_off += len(m["index_data"])

            m_vertex_off = m["_planned_vertex_off"]
            curr_vertex_off = m_vertex_off + len(m["vertex_data"])

            obj_plans.append({
                "mesh_info_off": curr_mesh_info_off,
                "decl_off": m_decl_off,
                "index_off": m_index_off,
                "vertex_off": m_vertex_off,
            })
            curr_mesh_info_off += 40

        mesh_plans.append({
            "obj_mesh_info_rel": obj_mesh_info_start - obj_entry_off,
            "mesh_plans": obj_plans,
        })

    # Object Records
    for oi, obj in enumerate(converted_objects):
        plan = mesh_plans[oi]
        out.extend(struct.pack(
            "<4I",
            obj["index"],
            obj["name_ref"],
            len(obj["meshes"]),
            plan["obj_mesh_info_rel"],
        ))

    # Mesh Info Records
    for oi, obj in enumerate(converted_objects):
        for mi, m in enumerate(obj["meshes"]):
            mp = mesh_plans[oi]["mesh_plans"][mi]
            mo = mp["mesh_info_off"]
            out.extend(struct.pack(
                "<BBBbiIIHHIIIII",
                m["topology"],
                m["skinned"],
                m["bones_per_vertex"],
                0,
                m["material_index"],
                0,
                mp["decl_off"] - mo,
                m["stride"],
                len(m["declarations"]),
                m["vertex_count"],
                m["mesh_index"],
                mp["vertex_off"] - mo,
                m["index_count"],
                mp["index_off"] - mo,
            ))

    # Declarations (entry-relative string offsets: sem_abs - deo)
    for oi, obj in enumerate(converted_objects):
        for mi, m in enumerate(obj["meshes"]):
            for di, d in enumerate(m["declarations"]):
                deo = len(out)
                str_abs = ascii_strings.get(d["semantic_name"], 0)
                str_rel = (str_abs - deo) if str_abs != 0 else 0
                out.extend(struct.pack(
                    "<4I",
                    d["format"],
                    d["byte_offset"],
                    d["stream"],
                    str_rel,
                ))

    # Index Data
    while len(out) < index_base:
        out.append(0)
    for oi, obj in enumerate(converted_objects):
        for m in obj["meshes"]:
            out.extend(m["index_data"])

    # Vertex Data.  Respect the per-mesh 16-byte starts planned above.
    while len(out) < vertex_base:
        out.append(0)
    for oi, obj in enumerate(converted_objects):
        for m in obj["meshes"]:
            target = m["_planned_vertex_off"]
            if len(out) > target:
                raise AssertionError("vertex-buffer plan overlap")
            while len(out) < target:
                out.append(0)
            out.extend(m["vertex_data"])

    # String Pool
    while len(out) < string_pool_offset:
        out.append(0)
    out.extend(str_blob)

    return bytes(out)


def serialize_native_mdb(src: MDBModel) -> bytes:
    """Serialize an already-native EDF6 MDBModel preserving native tables, alignment, and string pool.

    Unmodified models round-trip byte-for-byte identical to the vanilla retail file;
    geometry/mesh edits (vertex_data, index_data, added split meshes) relocate all
    entry-relative offsets and string-pool pointers cleanly.
    """
    if src.version != 0x20:
        raise ValueError(f"serialize_native_mdb requires EDF6 MDB version 0x20, got {src.version:#x}")

    names_offset = 0x30
    bones_offset = names_offset + len(src.name_entries) * 4
    textures_offset = bones_offset + len(src.bones) * 192
    materials_offset = textures_offset + len(src.textures) * 16

    curr_mat_sub_rel = len(src.materials) * 32
    mat_sub_offsets = []
    for mat in src.materials:
        p_rel = curr_mat_sub_rel
        curr_mat_sub_rel += len(mat["parameters"]) * 32
        t_rel = curr_mat_sub_rel
        curr_mat_sub_rel += len(mat["samplers"]) * 28
        mat_sub_offsets.append((p_rel, t_rel))

    objects_offset = materials_offset + curr_mat_sub_rel
    total_objs = len(src.objects)
    total_meshes = sum(len(o["meshes"]) for o in src.objects)
    mesh_info_base = objects_offset + total_objs * 16
    decl_base = mesh_info_base + total_meshes * 40
    total_decls = sum(sum(len(m["declarations"]) for m in o["meshes"]) for o in src.objects)

    flat_meshes = [(oi, mi, m) for oi, o in enumerate(src.objects) for mi, m in enumerate(o["meshes"])]
    decl_order = sorted(flat_meshes, key=lambda x: x[2].get("_orig_decl_off", 0))
    idx_order = sorted(flat_meshes, key=lambda x: x[2].get("_orig_idx_off", 0))
    vtx_order = sorted(flat_meshes, key=lambda x: x[2].get("_orig_vtx_off", 0))

    decl_cursor = decl_base
    decl_plans = {}
    for oi, mi, m in decl_order:
        decl_plans[(oi, mi)] = decl_cursor
        decl_cursor += len(m["declarations"]) * 16

    index_cursor = align(decl_cursor, 16)
    index_plans = {}
    for oi, mi, m in idx_order:
        index_cursor = align(index_cursor, 16)
        index_plans[(oi, mi)] = index_cursor
        index_cursor += len(m["index_data"])

    vertex_cursor = align(index_cursor, 16)
    vertex_plans = {}
    for oi, mi, m in vtx_order:
        vertex_cursor = align(vertex_cursor, 16)
        vertex_plans[(oi, mi)] = vertex_cursor
        vertex_cursor += len(m["vertex_data"])

    new_pool_offset = vertex_cursor + getattr(src, "_pool_pad", 0)
    old_pool_offset = src.string_pool_offset

    def _reloc(old_abs: int, entry_abs: int) -> int:
        if old_abs == 0:
            return 0
        return (new_pool_offset + (old_abs - old_pool_offset)) - entry_abs

    out = bytearray()
    out.extend(struct.pack(
        "<12I",
        0x3042444D,
        src.version,
        len(src.name_entries),
        names_offset,
        len(src.bones),
        bones_offset,
        total_objs,
        objects_offset,
        len(src.materials),
        materials_offset,
        len(src.textures),
        textures_offset,
    ))

    for i, name in enumerate(src.name_entries):
        eo = names_offset + i * 4
        out.extend(struct.pack("<I", _reloc(name.get("_abs", 0), eo)))

    for b in src.bones:
        out.extend(b)

    for i, t in enumerate(src.textures):
        to = textures_offset + i * 16
        out.extend(struct.pack(
            "<4I",
            t["index"],
            _reloc(t.get("_n_abs", 0), to),
            _reloc(t.get("_f_abs", 0), to),
            t["reserved"],
        ))

    for i, mat in enumerate(src.materials):
        p_rel, t_rel = mat_sub_offsets[i]
        entry_abs = materials_offset + i * 32
        out.extend(struct.pack(
            "<HBBiIIIIIB3x",
            mat["index"],
            mat["priority"],
            mat["layer"],
            mat["name_index"],
            _reloc(mat.get("_s_abs", 0), entry_abs),
            p_rel - i * 32,
            len(mat["parameters"]),
            t_rel - i * 32,
            len(mat["samplers"]),
            mat["flags"],
        ))

    for i, mat in enumerate(src.materials):
        p_rel, t_rel = mat_sub_offsets[i]
        param_base_abs = materials_offset + p_rel
        for pi, p in enumerate(mat["parameters"]):
            po = param_base_abs + pi * 32
            out.extend(struct.pack(
                "<6fIBBH",
                *p["values"],
                _reloc(p.get("_pn_abs", 0), po),
                p["type"],
                p["comp_count"],
                p.get("_pad", 0),
            ))
        tex_base_abs = materials_offset + t_rel
        for ti, s in enumerate(mat["samplers"]):
            tso = tex_base_abs + ti * 28
            out.extend(struct.pack(
                "<IIHHBBBbfff",
                s["texture_index"],
                _reloc(s.get("_tn_abs", 0), tso),
                s["sampler_flags"],
                s["filter"],
                s["address_u"],
                s["address_v"],
                s["address_w"],
                s["max_aniso"],
                s["min_lod"],
                s["max_lod"],
                s["lod_bias"],
            ))

    curr_mesh_info_off = mesh_info_base
    mesh_plans = []
    for oi, obj in enumerate(src.objects):
        obj_entry_off = objects_offset + oi * 16
        obj_mesh_info_start = curr_mesh_info_off
        obj_plans = []
        for mi, m in enumerate(obj["meshes"]):
            obj_plans.append({
                "mesh_info_off": curr_mesh_info_off,
                "decl_off": decl_plans[(oi, mi)],
                "index_off": index_plans[(oi, mi)],
                "vertex_off": vertex_plans[(oi, mi)],
            })
            curr_mesh_info_off += 40
        mesh_plans.append((obj_mesh_info_start - obj_entry_off, obj_plans))

    for oi, obj in enumerate(src.objects):
        out.extend(struct.pack("<4I", obj["index"], obj["name_ref"], len(obj["meshes"]), mesh_plans[oi][0]))

    for oi, obj in enumerate(src.objects):
        for mi, m in enumerate(obj["meshes"]):
            mp = mesh_plans[oi][1][mi]
            mo = mp["mesh_info_off"]
            out.extend(struct.pack(
                "<BBBbiIIHHIIIII",
                m["topology"],
                m["skinned"],
                m["bones_per_vertex"],
                m.get("_res_b", 0),
                m["material_index"],
                m.get("_res_u", 0),
                mp["decl_off"] - mo,
                m["stride"],
                len(m["declarations"]),
                m["vertex_count"],
                m["mesh_index"],
                mp["vertex_off"] - mo,
                m["index_count"],
                mp["index_off"] - mo,
            ))

    for oi, mi, m in decl_order:
        for d in m["declarations"]:
            deo = len(out)
            out.extend(struct.pack(
                "<4I",
                d["format"],
                d["byte_offset"],
                d["stream"],
                _reloc(d.get("_str_abs", 0), deo),
            ))

    for oi, mi, m in idx_order:
        target = index_plans[(oi, mi)]
        while len(out) < target:
            out.append(0)
        out.extend(m["index_data"])

    for oi, mi, m in vtx_order:
        target = vertex_plans[(oi, mi)]
        while len(out) < target:
            out.append(0)
        out.extend(m["vertex_data"])

    while len(out) < new_pool_offset:
        out.append(0)
    out.extend(src.string_pool_bytes)
    return bytes(out)


def convert_mdb_file(in_path: Path, out_path: Path) -> dict:
    raw = in_path.read_bytes()
    model = MDBModel(raw)
    converted = convert_model_to_edf6(model)
    out_path.write_bytes(converted)
    return {
        "input_path": str(in_path),
        "output_path": str(out_path),
        "input_size": len(raw),
        "output_size": len(converted),
        "input_sha256": sha(raw),
        "output_sha256": sha(converted),
        "object_count": len(model.objects),
        "mesh_count": sum(len(o["meshes"]) for o in model.objects),
    }


def main():
    parser = argparse.ArgumentParser(description="Convert EDF5 MDB to EDF6 MDB (v0x20)")
    parser.add_argument("input", type=Path, help="Input EDF5 .mdb file")
    parser.add_argument("output", type=Path, help="Output EDF6 .mdb file")
    args = parser.parse_args()

    res = convert_mdb_file(args.input, args.output)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
