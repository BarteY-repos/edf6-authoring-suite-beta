"""Opt-in, bounded physical EDF6 MAD collision vertex patch from an edited FMB.

This is NOT a second FMB editor or Havok parser. It replays the existing
source-verified FMB writer, uses the historical Havok-2020 TagReader and the
existing NAT-14 typed original-MAD/FMB geometry oracle, and changes exactly
one existing packed vertex word in a NEW native MAD copy.

First supported profile: original EDF6_RESEARCH_ONLY CAVE503. An isolated
single-owner interior FMB XYZ edit or one complete 2..8-owner cross-leaf XYZ
seam group must match unique 32-bit local or 64-bit shared Havok vertices,
one axis, and original split-quad or triangle primitives whose AABBs stay
exactly unchanged. No convex, topology, bounds, mass, material or NAV rebake.
Offline structural/geometry readback is not EDF6 game/physics qualification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

from native_fmb_vertex_edit import (
    _geometry, edit_coordinated_vertices, edit_one_vertex, load_canonical_tool,
)


SOURCE_FMB_SHA = "ba1fe0ee6bdae7692eec3aae18780565b10304e4fb43718124b57ac69dc719f3"
SOURCE_MAD_SHA = "42eb2f9fc3620ceaf45c973e1b42b9a253dd5451b0f659b707ecd544336a0da0"
RECEIPT_FORMAT = "edf6_native_mad_bounded_primitive_vertex_patch_v1"
COORDINATED_RECEIPT_FORMAT = "edf6_native_mad_coordinated_shared_vertex_patch_v1"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _vec3(data: bytes, offset: int) -> tuple[float, float, float]:
    return struct.unpack_from("<3f", data, offset)


def _cross(a, b, c):
    ab = tuple(b[i] - a[i] for i in range(3))
    ac = tuple(c[i] - a[i] for i in range(3))
    return (ab[1] * ac[2] - ab[2] * ac[1],
            ab[2] * ac[0] - ab[0] * ac[2],
            ab[0] * ac[1] - ab[1] * ac[0])


def _fmb_single_owner_replay(source: bytes, edited: bytes, tool,
                             directory_index: int, vertex_index: int):
    """Require byte-for-byte output of the existing default FMB XYZ writer."""
    original = tool.parse_fmb(source)
    new = tool.parse_fmb(edited)
    if original.version != 272 or new.version != 272:
        raise ValueError("not a supported native CAVE FMB")
    leaves = [row for row in original.records if row.kind == "W"]
    changed = next((n for n, row in enumerate(leaves)
                    if row.dir_index == directory_index), None)
    if changed is None or len(leaves) != 102:
        raise ValueError("FMB leaf index/count differs from original CAVE")
    edited_leaves = [row for row in new.records if row.kind == "W"]
    if len(edited_leaves) != len(leaves):
        raise ValueError("FMB edited leaf count drift")
    data = tool.cmpl_decompress(edited_leaves[changed].stream)
    _off, xyz, _indices = _geometry(data)
    if not 0 <= vertex_index < len(xyz):
        raise ValueError("edited FMB vertex index invalid")
    # This checks single-owner source XYZ, all 102 leaves, normals/bboxes,
    # triangle winding, canonical stream serialization and any other bytes.
    reproduced, witness = edit_one_vertex(
        source, tool, directory_index, vertex_index, xyz[vertex_index],
        SOURCE_FMB_SHA, rebuild_normals=False, rebuild_bbox=False)
    if reproduced != edited:
        raise ValueError("edited FMB is not the exact existing default writer output")
    old = tuple(witness["old_xyz"])
    target = tuple(witness["new_xyz"])
    axes = [a for a in range(3) if old[a] != target[a]]
    if len(axes) != 1 or not 1e-6 <= abs(target[axes[0]] - old[axes[0]]) <= 0.05:
        raise ValueError("first physical MAD patch allows one axis and <=0.05 FMB delta")
    return leaves, changed, old, target, axes[0]


def _fmb_coordinated_replay(source: bytes, edited: bytes, tool,
                            rebuild_normals: bool = False):
    """Discover one complete float32 XYZ owner group, replay via existing FMB writer."""
    original = tool.parse_fmb(source)
    changed = tool.parse_fmb(edited)
    if original.version != 272 or changed.version != 272 or \
            len(original.records) != len(changed.records):
        raise ValueError("unsupported coordinated FMB source topology")
    leaves = [row for row in original.records if row.kind == "W"]
    changed_leaves = [row for row in changed.records if row.kind == "W"]
    if len(leaves) != len(changed_leaves) or len(leaves) != 102:
        raise ValueError("coordinated FMB original 102 leaves changed")
    edits = []
    for ordinal, (before, after) in enumerate(zip(leaves, changed_leaves)):
        if before.dir_index != after.dir_index:
            raise ValueError("coordinated FMB leaf directory identity drift")
        if before.stream == after.stream:
            continue
        old_dec = tool.cmpl_decompress(before.stream)
        new_dec = tool.cmpl_decompress(after.stream)
        _offset_old, old_points, _old_indices = _geometry(old_dec)
        _offset_new, new_points, _new_indices = _geometry(new_dec)
        if len(old_points) != len(new_points):
            raise ValueError("coordinated FMB vertex count drift")
        for vertex, (old_xyz, new_xyz) in enumerate(zip(old_points, new_points)):
            if struct.pack("<3f", *old_xyz) != struct.pack("<3f", *new_xyz):
                edits.append((ordinal, before.dir_index, vertex, old_xyz, new_xyz))
                if len(edits) > 8:
                    raise ValueError("first coordinated physical MAD edit allows at most eight owners")
    if len(edits) < 2 or len({e[1] for e in edits}) != len(edits):
        raise ValueError("coordinated physical MAD edit requires 2..8 distinct FMB leaves")
    source_positions = {struct.pack("<3f", *e[3]) for e in edits}
    targets = {struct.pack("<3f", *e[4]) for e in edits}
    if len(source_positions) != 1 or len(targets) != 1:
        raise ValueError("coordinated FMB edits must share one original and target XYZ")
    old_xyz, new_xyz = edits[0][3], edits[0][4]
    axes = [a for a in range(3) if old_xyz[a] != new_xyz[a]]
    if len(axes) != 1 or not 1e-6 <= abs(new_xyz[axes[0]] - old_xyz[axes[0]]) <= 0.05:
        raise ValueError("first coordinated MAD edit allows one axis and <=0.05 displacement")
    reproduced, _witness = edit_coordinated_vertices(
        source, tool, [(e[1], e[2], e[4]) for e in edits], SOURCE_FMB_SHA,
        rebuild_normals=rebuild_normals, rebuild_bbox=False)
    if reproduced != edited:
        raise ValueError("coordinated FMB does not replay byte-exactly with the existing writer")
    return leaves, [(ordinal, directory, vertex, old, new, axes[0])
                    for ordinal, directory, vertex, old, new in edits]


def _resolve_cave_shape(reader, leaf_ordinal: int, leaf):
    from nat142k_mad_typed_probe import u32
    items = reader.items
    systems = [i for i in items if i.typ and i.typ.name == "hknpPhysicsSystemData"]
    if len(systems) != 1:
        raise ValueError("original CAVE must contain one physics system")
    def bound(index, name):
        if not 0 < index < len(items) or not items[index].typ or items[index].typ.name != name:
            raise ValueError("Havok body/shape owner TYPE drift: " + name)
        return reader.dataStart + items[index].offset, items[index]
    system = reader.dataStart + systems[0].offset
    bodies_offset, bodies = bound(u32(reader.d, system + 8),
                                 "hknpPhysicsSystemData::bodyCinfoWithAttachment")
    if bodies.typ.byteSize != 160 or bodies.count != 1:
        raise ValueError("CAVE physical body ownership changed")
    compound_offset, _ = bound(u32(reader.d, bodies_offset), "hknpCompoundShape")
    instances_offset, instances = bound(u32(reader.d, compound_offset + 28),
                                       "hkFreeListArrayElement")
    if instances.count != 102:
        raise ValueError("CAVE 102 original physical leaf owners changed")
    instance = instances_offset + leaf_ordinal * 64
    if struct.unpack_from("<H", reader.d, instance + 28)[0] != 0xFFFF:
        raise ValueError("original Havok compound leaf sentinel changed")
    shape_offset, _ = bound(u32(reader.d, instance + 48), "hknpCompressedMeshShape")
    data_offset, _ = bound(u32(reader.d, shape_offset + 28),
                           "hknpCompressedMeshShapeData")
    domain_min = _vec3(reader.d, data_offset + 16)
    domain_max = _vec3(reader.d, data_offset + 32)
    center, extent = leaf.bbox[:3], leaf.bbox[3:]
    if max(abs(domain_min[a] - (center[a] - extent[a])) for a in range(3)) > 0.001 or \
            max(abs(domain_max[a] - (center[a] + extent[a])) for a in range(3)) > 0.001:
        raise ValueError("original FMB leaf/MAD collision AABB ownership mismatch")
    return shape_offset, data_offset, domain_min, domain_max


def _collision_vertex_patch(reader, data_offset, old_xyz, target_xyz, axis):
    """Return one raw packed-word offset and its replacement, or fail closed."""
    from nat142k_mad_typed_probe import u32
    d, items = reader.d, reader.items
    def array(rel, expected):
        index = u32(d, data_offset + rel)
        if not 0 < index < len(items) or not items[index].typ or items[index].typ.name != expected:
            raise ValueError("unexpected Havok-2020 mesh array TYPE " + expected)
        return reader.dataStart + items[index].offset, items[index].count
    sections, section_count = array(64, "hkcdStaticMeshTree::Section")
    primitives, primitive_count = array(68, "hkcdStaticMeshTree::Primitive")
    shared_indices, shared_index_count = array(72, "hkUint16")
    packed, packed_count = array(76, "unsigned int")
    shared, shared_count = array(80, "unsigned long long")
    domain_min = _vec3(d, data_offset + 16)
    domain_max = _vec3(d, data_offset + 32)
    if not 0 < section_count <= 512 or not 0 < primitive_count <= 300000:
        raise ValueError("compressed mesh section/primitive count outside bounded profile")
    handle_values = {}
    packed_owners = {}
    primitive_rows = []
    primitive_cursor = 0
    for section in range(section_count):
        base = sections + section * 96
        offset, scale = _vec3(d, base + 48), _vec3(d, base + 60)
        first_packed, first_shared, first_primitive = struct.unpack_from("<3I", d, base + 72)
        nlocal, nprimitives = d[base + 88], d[base + 89]
        if (first_primitive != primitive_cursor or not nprimitives or
                first_packed + nlocal > packed_count):
            raise ValueError("compressed mesh section cursor/range drift")
        primitive_cursor += nprimitives

        def decode(k):
            if k < nlocal:
                index = first_packed + k
                if index in packed_owners and packed_owners[index] != section:
                    raise ValueError("packed vertex storage reused across sections")
                packed_owners[index] = section
                bits = u32(d, packed + index * 4)
                q = (bits & 0x7FF, (bits >> 11) & 0x7FF,
                     (bits >> 22) & 0x3FF)
                xyz = tuple(offset[a] + q[a] * scale[a] for a in range(3))
                key = ("local", index)
            else:
                local_shared = first_shared + k - nlocal
                if local_shared >= shared_index_count:
                    raise ValueError("shared vertex index outside Havok mesh array")
                index = struct.unpack_from("<H", d, shared_indices + local_shared * 2)[0]
                if index >= shared_count:
                    raise ValueError("global shared vertex index outside Havok mesh array")
                bits = struct.unpack_from("<Q", d, shared + index * 8)[0]
                q = (bits & ((1 << 21) - 1), (bits >> 21) & ((1 << 21) - 1),
                     (bits >> 42) & ((1 << 22) - 1))
                xyz = tuple(domain_min[a] + (domain_max[a] - domain_min[a]) *
                            q[a] / ((1 << (21 if a < 2 else 22)) - 1)
                            for a in range(3))
                key = ("shared", index)
            if key in handle_values and handle_values[key][0] != xyz:
                raise ValueError("inconsistent repeated packed vertex identity")
            handle_values[key] = (xyz, q, bits, offset, scale)
            return key, xyz

        for ordinal in range(nprimitives):
            row = tuple(d[primitives + (first_primitive + ordinal) * 4:
                          primitives + (first_primitive + ordinal + 1) * 4])
            if len(row) != 4 or row[0] == row[1]:
                raise ValueError("unsupported compressed mesh convex primitive")
            # Full-row values are the broadphase primitive AABB inputs. Quads
            # are one tree primitive with two triangle shape keys.
            values = tuple(decode(idx) for idx in row)
            primitive_rows.append((section, ordinal, row, values))
    if primitive_cursor != primitive_count:
        raise ValueError("Havok primitive count/cursor mismatch")
    nearby = [(key, math.dist(xyz, old_xyz))
              for key, (xyz, _q, _bits, _origin, _scale) in handle_values.items()
              if math.dist(xyz, old_xyz) <= 0.05]
    if len(nearby) != 1:
        raise ValueError("MAD collision XYZ is not one uniquely identified packed/shared vertex")
    key = nearby[0][0]
    old, quantized, bits, origin, scale = handle_values[key]
    if key[0] == "shared":
        origin = domain_min
        scale = tuple((domain_max[a] - domain_min[a]) /
                      ((1 << (21 if a < 2 else 22)) - 1)
                      for a in range(3))
    if not all(math.isfinite(v) for v in old + scale) or scale[axis] <= 0:
        raise ValueError("invalid packed Havok section quantizer")
    max_q = ((1 << (21 if axis < 2 else 22)) - 1) if key[0] == "shared" else \
            (1023 if axis == 2 else 2047)
    # FMB float32 and original MAD quantization need not have exactly equal
    # base XYZ. Apply the verified FMB *displacement* to the existing native
    # quantized value, preserving their original sub-cell registration.
    new_q = quantized[axis] + round((target_xyz[axis] - old_xyz[axis]) / scale[axis])
    if not 0 <= new_q <= max_q or new_q == quantized[axis]:
        raise ValueError("collision edit is unrepresentable or quantized to a no-op")
    new_xyz = list(old)
    new_xyz[axis] = origin[axis] + new_q * scale[axis]
    if abs((new_xyz[axis] - old[axis]) - (target_xyz[axis] - old_xyz[axis])) > \
            scale[axis] / 2 + 1e-6:
        raise ValueError("MAD quantization does not track FMB XYZ displacement")
    shift = ((0, 21, 42) if key[0] == "shared" else (0, 11, 22))[axis]
    mask = max_q << shift
    replacement = (bits & ~mask) | (new_q << shift)
    affected = []
    for section, ordinal, row, values in primitive_rows:
        if key not in (v[0] for v in values):
            continue
        if row[2] != row[3] and row[1] > row[3]:
            raise ValueError("MAD vertex would change a baseline-flat quad; rebake required")
        before = [v[1] for v in values]
        after = [tuple(new_xyz) if v[0] == key else v[1] for v in values]
        active_values = values if row[2] != row[3] else values[:3]
        if sum(v[0] == key for v in active_values) != 1:
            raise ValueError("ambiguous repeated collision vertex")
        for dim in range(3):
            if min(p[dim] for p in before) != min(p[dim] for p in after) or \
                    max(p[dim] for p in before) != max(p[dim] for p in after):
                raise ValueError("MAD primitive broadphase AABB would change; rebake required")
        faces = [(0, 1, 2)] + ([(0, 2, 3)] if row[2] != row[3] else [])
        for face in faces:
            if key not in (values[i][0] for i in face):
                continue
            n0 = _cross(*(before[i] for i in face))
            n1 = _cross(*(after[i] for i in face))
            area0 = sum(x * x for x in n0)
            area1 = sum(x * x for x in n1)
            if area0 < 1e-12 or area1 < area0 * 0.05 or \
                    sum(a * b for a, b in zip(n0, n1)) <= 0:
                raise ValueError("MAD edit degenerates or reverses collision triangle")
        affected.append((section, ordinal))
    if not affected:
        raise ValueError("MAD packed vertex is not referenced by collision primitives")
    packed_word_offset = ((shared + 8 * key[1]) if key[0] == "shared" else
                          (packed + 4 * key[1]))
    word_format = "<Q" if key[0] == "shared" else "<I"
    if struct.unpack_from(word_format, d, packed_word_offset)[0] != bits:
        raise ValueError("MAD packed word drift")
    return packed_word_offset, word_format, bits, replacement, old, tuple(new_xyz), affected, key


def _pinned_sources(source_mad, source_fmb, edited_fmb, output_mad,
                    receipt_path, tool_root, reader_root):
    """One immutable-source and no-clobber gate for both physical MAD modes."""
    for path in (source_mad, source_fmb, edited_fmb):
        if not path.is_file():
            raise ValueError("required source file missing: " + str(path))
    forbidden = {path.resolve() for path in (source_mad, source_fmb, edited_fmb)}
    if (output_mad.resolve() in forbidden or receipt_path.resolve() in forbidden or
            output_mad.resolve() == receipt_path.resolve() or
            output_mad.suffix.upper() != ".MAD"):
        raise ValueError("new MAD and receipt must be separate paths, never originals")
    if (output_mad.exists() or output_mad.is_symlink() or
            receipt_path.exists() or receipt_path.is_symlink()):
        raise FileExistsError("MAD or collision receipt output already exists; no-clobber")
    if not (reader_root / "tagreader2015.py").is_file():
        raise ValueError("historical Havok TagReader source root required")
    if str(reader_root.resolve()) not in sys.path:
        sys.path.insert(0, str(reader_root.resolve()))
    from tagreader2015 import TagReader, load_mad_payload
    from nat142k_mad_typed_probe import CASES
    mad = source_mad.read_bytes()
    fmb = source_fmb.read_bytes()
    edited = edited_fmb.read_bytes()
    if (_sha(mad) != SOURCE_MAD_SHA or _sha(fmb) != SOURCE_FMB_SHA or
            CASES["cave"]["sha"] != SOURCE_MAD_SHA or source_fmb.name != "IG_CAVE503.FMB"):
        raise ValueError("unknown original source MAD/FMB; CAVE503 SHA pins are mandatory")
    return mad, fmb, edited, load_canonical_tool(tool_root), TagReader, load_mad_payload


def _write_result(output_mad, receipt_path, changed_raw, receipt):
    receipt_data = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode()
    created = []
    try:
        with output_mad.open("xb") as output:
            created.append(output_mad)
            output.write(changed_raw)
        with receipt_path.open("xb") as output:
            created.append(receipt_path)
            output.write(receipt_data)
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise
    return receipt


def patch(source_mad: Path, source_fmb: Path, edited_fmb: Path,
          output_mad: Path, receipt_path: Path, tool_root: Path,
          reader_root: Path, directory_index: int, vertex_index: int):
    mad, fmb, edited, tool, TagReader, load_mad_payload = _pinned_sources(
        source_mad, source_fmb, edited_fmb, output_mad, receipt_path,
        tool_root, reader_root)
    from nat142k_mad_typed_probe import (
        _collision_geometry_witness, _original_fmb_indexed_geometry, u32)
    leaves, ordinal, old_xyz, edited_xyz, axis = _fmb_single_owner_replay(
        fmb, edited, tool, directory_index, vertex_index)
    payload = load_mad_payload(source_mad)
    reader = TagReader(payload)
    if reader.sdkVersion != "20200100":
        raise ValueError("source MAD is not Havok-2020")
    shape_offset, data_offset, _min, _max = _resolve_cave_shape(
        reader, ordinal, leaves[ordinal])
    original_decoded = tool.cmpl_decompress(leaves[ordinal].stream)
    triangle_count = u32(reader.d, shape_offset + 40)
    fmb_vertices, fmb_indices = _original_fmb_indexed_geometry(
        original_decoded, u32(original_decoded, 0x1C))
    if triangle_count != len(fmb_indices) // 3:
        raise ValueError("unsupported source FMB/MAD triangle omission")
    original_witness = _collision_geometry_witness(
        reader, data_offset, fmb_vertices, fmb_indices, triangle_count,
        detailed=False)
    if (original_witness["fmb_only_faces"] or original_witness["mad_only_faces"] or
            original_witness["mad_faces_with_unmapped_vertices"] or
            original_witness["matched_fmb_mad_winding_reversed"] != triangle_count):
        raise ValueError("original MAD/FMB collision geometry binding unqualified")
    word_offset, word_format, before, after, original_mad_xyz, changed_mad_xyz, affected, handle = \
        _collision_vertex_patch(reader, data_offset, old_xyz, edited_xyz, axis)
    # MARC stores an uncompressed TAG0 payload. Preserve every other byte and
    # the entire MARC header/footer, ITEM table, TYPE, arrays and body graph.
    header = struct.unpack_from("<9I", mad, 0)
    table_offset = 0x14 + header[5]
    _name, payload_offset, payload_size, _x, _y, _z = struct.unpack_from(
        "<6i", mad, table_offset)
    if payload_offset < 0 or payload_size != len(payload) or \
            mad[payload_offset:payload_offset + payload_size] != payload:
        raise ValueError("unexpected source MARC payload binding")
    absolute = payload_offset + word_offset
    changed_raw = bytearray(mad)
    word_bytes = struct.calcsize(word_format)
    struct.pack_into(word_format, changed_raw, absolute, after)
    changed_raw = bytes(changed_raw)
    if changed_raw[:absolute] != mad[:absolute] or \
            changed_raw[absolute + word_bytes:] != mad[absolute + word_bytes:]:
        raise ValueError("MAD patch touched unrelated native bytes")
    # Independently reparse the actual edited TAG0 payload and rerun the
    # established FMB/MAD geometric face+winding oracle on the edited FMB.
    cold = TagReader(changed_raw[payload_offset:payload_offset + payload_size])
    edited_leaf = next(row for row in tool.parse_fmb(edited).records
                       if row.kind == "W" and row.dir_index == directory_index)
    edited_decoded = tool.cmpl_decompress(edited_leaf.stream)
    vertices, indices = _original_fmb_indexed_geometry(
        edited_decoded, u32(edited_decoded, 0x1C))
    edited_witness = _collision_geometry_witness(
        cold, data_offset, vertices, indices, triangle_count, detailed=False)
    if (edited_witness["fmb_only_faces"] or edited_witness["mad_only_faces"] or
            edited_witness["mad_faces_with_unmapped_vertices"] or
            edited_witness["matched_fmb_mad_winding_reversed"] != triangle_count):
        raise ValueError("patched MAD/FMB geometry or winding failed cold reparse")
    receipt = {
        "format": RECEIPT_FORMAT,
        "original_mad": {"name": source_mad.name, "sha256": _sha(mad)},
        "edited_mad": {"name": output_mad.name, "sha256": _sha(changed_raw)},
        "original_fmb": {"name": source_fmb.name, "sha256": _sha(fmb)},
        "edited_fmb": {"name": edited_fmb.name, "sha256": _sha(edited)},
        "fmb_directory_index": directory_index,
        "fmb_vertex_index": vertex_index,
        "source_xyz": old_xyz,
        "edited_xyz": edited_xyz,
        "collision_xyz_before": original_mad_xyz,
        "collision_xyz_after": changed_mad_xyz,
        "axis": "XYZ"[axis],
        "collision_vertex_storage": handle[0],
        "packed_vertex_index": handle[1],
        "changed_mad_word_absolute_offset": absolute,
        "replaced_mad_word_bytes": word_bytes,
        "affected_primitive_rows": [list(x) for x in affected],
        "matched_collision_faces": edited_witness["multiset_shared_faces"],
        "collision_state": "PHYSICAL_VERTEX_PATCHED_UNQUALIFIED",
        "navigation_state": "STALE_REBUILD_REQUIRED",
        "publish_ready": False,
        "edf6_game_qualified": False,
    }
    return _write_result(output_mad, receipt_path, changed_raw, receipt)


def patch_coordinated(source_mad: Path, source_fmb: Path, edited_fmb: Path,
                      output_mad: Path, receipt_path: Path, tool_root: Path,
                      reader_root: Path, fmb_normals_rebuilt: bool = False):
    """Patch all physical copies of exactly one fully authored FMB seam group.

    The same original Havok compound body owns distinct compressed shapes.
    No new primitive/BVH construction is attempted: every affected *row* must
    retain its original AABB, and all original faces must match after export.
    """
    mad, fmb, edited, tool, TagReader, load_mad_payload = _pinned_sources(
        source_mad, source_fmb, edited_fmb, output_mad, receipt_path,
        tool_root, reader_root)
    from nat142k_mad_typed_probe import (
        _collision_geometry_witness, _original_fmb_indexed_geometry, u32)
    leaves, edits = _fmb_coordinated_replay(
        fmb, edited, tool, rebuild_normals=fmb_normals_rebuilt)
    payload = load_mad_payload(source_mad)
    reader = TagReader(payload)
    if reader.sdkVersion != "20200100":
        raise ValueError("source MAD is not Havok-2020")
    physical = []
    for ordinal, directory, vertex, old_xyz, edited_xyz, axis in edits:
        leaf = leaves[ordinal]
        shape_offset, data_offset, _min, _max = _resolve_cave_shape(
            reader, ordinal, leaf)
        original_decoded = tool.cmpl_decompress(leaf.stream)
        triangle_count = u32(reader.d, shape_offset + 40)
        fmb_vertices, fmb_indices = _original_fmb_indexed_geometry(
            original_decoded, u32(original_decoded, 0x1C))
        if triangle_count != len(fmb_indices) // 3:
            raise ValueError("coordinated source FMB/MAD triangle omission")
        witness = _collision_geometry_witness(
            reader, data_offset, fmb_vertices, fmb_indices, triangle_count,
            detailed=False)
        if (witness["fmb_only_faces"] or witness["mad_only_faces"] or
                witness["mad_faces_with_unmapped_vertices"] or
                witness["matched_fmb_mad_winding_reversed"] != triangle_count):
            raise ValueError("coordinated original physical leaf lacks full face/winding binding")
        offset, word_format, before, after, old_mad, new_mad, rows, key = \
            _collision_vertex_patch(reader, data_offset, old_xyz, edited_xyz, axis)
        physical.append({"directory_index": directory, "vertex_index": vertex,
                         "ordinal": ordinal, "old_xyz": old_xyz, "new_xyz": edited_xyz,
                         "axis": "XYZ"[axis], "data_offset": data_offset,
                         "triangle_count": triangle_count, "word_offset": offset,
                         "word_format": word_format, "before": before, "after": after,
                         "old_mad": old_mad, "new_mad": new_mad,
                         "affected_rows": rows, "storage": key[0], "storage_index": key[1]})
    if len({p["word_offset"] for p in physical}) != len(physical):
        raise ValueError("multiple FMB owners alias the same compressed MAD word")

    header = struct.unpack_from("<9I", mad, 0)
    table_offset = 0x14 + header[5]
    _name, payload_offset, payload_size, _x, _y, _z = struct.unpack_from(
        "<6i", mad, table_offset)
    if payload_offset < 0 or payload_size != len(payload) or \
            mad[payload_offset:payload_offset + payload_size] != payload:
        raise ValueError("unexpected coordinated source MARC payload binding")
    spans = sorted((payload_offset + p["word_offset"],
                    struct.calcsize(p["word_format"])) for p in physical)
    if any(spans[n][0] + spans[n][1] > spans[n + 1][0]
           for n in range(len(spans) - 1)):
        raise ValueError("coordinated compressed MAD storage words overlap")
    changed_raw = bytearray(mad)
    for p in physical:
        absolute = payload_offset + p["word_offset"]
        if struct.unpack_from(p["word_format"], changed_raw, absolute)[0] != p["before"]:
            raise ValueError("coordinated compressed MAD word source drift")
        struct.pack_into(p["word_format"], changed_raw, absolute, p["after"])
        p["absolute"] = absolute
    # The entire MARC must revert byte-exactly by restoring only the owner
    # words. This guards TYPE, ITEM, other physical shapes and every other bit.
    restored = bytearray(changed_raw)
    for absolute, size in spans:
        restored[absolute:absolute + size] = mad[absolute:absolute + size]
    if bytes(restored) != mad:
        raise ValueError("coordinated MAD patch touched unrelated native bytes")
    changed_raw = bytes(changed_raw)

    cold = TagReader(changed_raw[payload_offset:payload_offset + payload_size])
    changed_leaves = {leaf.dir_index: leaf for leaf in
                      tool.parse_fmb(edited).records if leaf.kind == "W"}
    total_faces = 0
    recorded_owners = []
    for p in physical:
        changed_leaf = changed_leaves[p["directory_index"]]
        decoded = tool.cmpl_decompress(changed_leaf.stream)
        vertices, indices = _original_fmb_indexed_geometry(
            decoded, u32(decoded, 0x1C))
        count = p["triangle_count"]
        witness = _collision_geometry_witness(
            cold, p["data_offset"], vertices, indices, count, detailed=False)
        if (witness["fmb_only_faces"] or witness["mad_only_faces"] or
                witness["mad_faces_with_unmapped_vertices"] or
                witness["matched_fmb_mad_winding_reversed"] != count):
            raise ValueError("coordinated edited MAD/FMB face or winding failed cold reparse")
        total_faces += witness["multiset_shared_faces"]
        recorded_owners.append({
            "directory_index": p["directory_index"],
            "fmb_vertex_index": p["vertex_index"],
            "havok_leaf_ordinal": p["ordinal"],
            "source_xyz": p["old_xyz"], "edited_xyz": p["new_xyz"],
            "collision_xyz_before": p["old_mad"],
            "collision_xyz_after": p["new_mad"], "axis": p["axis"],
            "collision_vertex_storage": p["storage"],
            "packed_vertex_index": p["storage_index"],
            "changed_mad_word_absolute_offset": p["absolute"],
            "replaced_mad_word_bytes": struct.calcsize(p["word_format"]),
            "affected_primitive_rows": [list(row) for row in p["affected_rows"]],
            "matched_collision_faces": witness["multiset_shared_faces"],
        })
    receipt = {
        "format": COORDINATED_RECEIPT_FORMAT,
        "original_mad": {"name": source_mad.name, "sha256": _sha(mad)},
        "edited_mad": {"name": output_mad.name, "sha256": _sha(changed_raw)},
        "original_fmb": {"name": source_fmb.name, "sha256": _sha(fmb)},
        "edited_fmb": {"name": edited_fmb.name, "sha256": _sha(edited)},
        "source_xyz": edits[0][3], "edited_xyz": edits[0][4],
        "axis": "XYZ"[edits[0][5]],
        "fmb_normals_rebuilt": fmb_normals_rebuilt,
        "shared_positions_coordinated": 1,
        "physical_owners_patched": len(recorded_owners),
        "changed_mad_words": len(spans),
        "owners": recorded_owners,
        "matched_collision_faces": total_faces,
        "collision_state": "PHYSICAL_VERTEX_PATCHED_UNQUALIFIED",
        "navigation_state": "STALE_REBUILD_REQUIRED",
        "publish_ready": False,
        "edf6_game_qualified": False,
    }
    return _write_result(output_mad, receipt_path, changed_raw, receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-mad", type=Path, required=True)
    parser.add_argument("--source-fmb", type=Path, required=True)
    parser.add_argument("--edited-fmb", type=Path, required=True)
    parser.add_argument("--output-mad", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--fmb-tool-root", type=Path, required=True)
    parser.add_argument("--havok-reader-root", type=Path, required=True)
    parser.add_argument("--directory-index", type=int)
    parser.add_argument("--vertex-index", type=int)
    parser.add_argument("--coordinated", action="store_true",
                        help="replay one complete 2..8-owner FMB XYZ group with the existing writer")
    parser.add_argument("--fmb-normals-rebuilt", action="store_true",
                        help="require canonical coordinated writer normal-rebuild output")
    args = parser.parse_args()
    if args.fmb_normals_rebuilt and not args.coordinated:
        parser.error("--fmb-normals-rebuilt requires --coordinated")
    if args.coordinated and (args.directory_index is not None or args.vertex_index is not None):
        parser.error("--coordinated is exclusive with single-vertex indices")
    if not args.coordinated and (args.directory_index is None or args.vertex_index is None):
        parser.error("single-owner patch requires --directory-index and --vertex-index")
    try:
        if args.coordinated:
            result = patch_coordinated(
                args.source_mad, args.source_fmb, args.edited_fmb,
                args.output_mad, args.receipt, args.fmb_tool_root,
                args.havok_reader_root,
                fmb_normals_rebuilt=args.fmb_normals_rebuilt)
        else:
            result = patch(args.source_mad, args.source_fmb, args.edited_fmb,
                           args.output_mad, args.receipt, args.fmb_tool_root,
                           args.havok_reader_root, args.directory_index,
                           args.vertex_index)
    except (OSError, ValueError, AssertionError, struct.error) as exc:
        parser.error(str(exc))
    print(json.dumps({"edited_mad_sha256": result["edited_mad"]["sha256"],
                      "collision_state": result["collision_state"],
                      "matched_collision_faces": result["matched_collision_faces"],
                      "publish_ready": False}, indent=2))


if __name__ == "__main__":
    main()
