#!/usr/bin/env python3
"""K55: read-only native-shaped FMB field-paint evidence against K42.

An FMB is an explicitly supplied SOURCE file, never discovered in an EDF6
installation. Reuses our retained R82 FMB/CMPL and Field Paint grammar; does
not use third-party addon code, construct an FMB, assign material identities,
or assert Terrain3D/world-space equivalence from a matching weight pattern.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import sys

BACKEND = Path(__file__).resolve().parent
R82 = BACKEND / 'edf6_map_tools/Backend/Backends/fmep_v0'
RUNTIME = BACKEND / 'edf6_map_tools/Backend/Backends/full_map_v3/CompilerRuntime'
for path in (R82, RUNTIME):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
import fmb_builder as retained_fmb  # noqa: E402
import field_paint as retained_paint  # noqa: E402
from cmpl_tool import decompress as retained_cmpl_decompress  # noqa: E402

SCHEMA = 'EDF6_NATIVE_FMB_PAINT_EVIDENCE_K55_V1'
COMPARE_SCHEMA = 'EDF6_NATIVE_FMB_K42_EXPLICIT_LOCAL_CROP_COMPARISON_V1'
ACK = 'AUTHOR_SELECTED_FMB_CROP__NOT_NATIVE_XZ_OR_MATERIAL_ID_EQUIVALENCE_PROVEN'
MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_LEAF_BYTES = 64 * 1024 * 1024
MAX_LEAVES = 4096
MAX_CROP_AXIS = 16


class FmbOracleError(ValueError):
    pass


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _span(data: bytes, start: int, size: int, label: str) -> bytes:
    if start < 0 or size < 0 or start > len(data) or size > len(data) - start:
        raise FmbOracleError(f'{label} exceeds contained FMB/leaf bounds')
    return data[start:start + size]


def _source_bytes(path: Path) -> bytes:
    absolute = Path(os.path.abspath(path))
    if any(x.is_symlink() for x in (absolute, *absolute.parents)):
        raise FmbOracleError('refusing symlinked FMB input or a symlinked ancestor')
    if absolute.suffix.lower() != '.fmb' or not absolute.is_file():
        raise FmbOracleError('provide one explicit, regular .FMB source file')
    if absolute.stat().st_size > MAX_FILE_BYTES:
        raise FmbOracleError('FMB exceeds 256 MiB source-only evidence cap')
    return absolute.read_bytes()


def _leaf(data: bytes, ro: int, end: int, index: int) -> dict:
    record = _span(data, ro, end - ro, f'FMB leaf[{index}]')
    if len(record) < 36:
        raise FmbOracleError(f'leaf[{index}] has no 36-byte wrapper')
    relative, compressed_size = struct.unpack_from('<II', record, 0x1C)
    if relative != 36 or compressed_size < 8:
        raise FmbOracleError(f'leaf[{index}] requires a bounded CMPL wrapper at +36')
    compressed = _span(record, relative, compressed_size, 'FMB CMPL')
    if compressed[:4] != b'CMPL':
        raise FmbOracleError(f'leaf[{index}] has no CMPL signature')
    length = struct.unpack_from('>I', compressed, 4)[0]
    if not 0x6C <= length <= MAX_LEAF_BYTES:
        raise FmbOracleError(f'leaf[{index}] decompressed size exceeds K55 cap')
    decoded = retained_cmpl_decompress(compressed)
    if len(decoded) != length:
        raise FmbOracleError(f'leaf[{index}] decompression length mismatch')
    if struct.unpack_from('<I', decoded, 0)[0] != 1:
        raise FmbOracleError(f'leaf[{index}] unexpected decoded leaf kind')
    triangle_count, vertex_count, vertex_offset, descriptors, descriptor_offset = struct.unpack_from('<5I', decoded, 0x1C)
    if not (0 < triangle_count <= 10_000_000 and 0 < vertex_count <= 65_536 and descriptors == 1):
        raise FmbOracleError(f'leaf[{index}] is outside retained geometry profile')
    _span(decoded, vertex_offset, vertex_count * 24, 'leaf vertices')
    _span(decoded, descriptor_offset, 0x3C, 'paint descriptor')
    descriptor_value0, index_count, index_relative = struct.unpack_from('<3I', decoded, descriptor_offset)
    # The first descriptor word is NOT the material slot count. In native
    # HEIGEN507_ENKEIRIGHT, for example, it can be 3 with two material slots.
    # The low/high bytes of descriptor word 9 encode slots used / shader
    # capacity respectively (the retained Ktaro FMB source documents this
    # separately as Value0, SlotsUsed and ShaderSlots). Keep word 0 opaque.
    if index_count != triangle_count * 3 or index_count > 3_000_000:
        raise FmbOracleError(f'leaf[{index}] invalid triangle index count')
    indices = _span(decoded, descriptor_offset + index_relative, 2 * index_count, 'leaf triangle indices')
    if max(row[0] for row in struct.iter_unpack('<H', indices)) >= vertex_count:
        raise FmbOracleError(f'leaf[{index}] triangle points outside its vertex table')
    dx, dz, nx, nz, x0, z0 = struct.unpack_from('<ffIIff', decoded, descriptor_offset + 0x0C)
    profile, config_index, cell_count, list_count = struct.unpack_from('<4I', decoded, descriptor_offset + 0x24)
    slots_used = profile & 0xFF
    shader_capacity = (profile >> 8) & 0xFF
    if (not all(math.isfinite(v) for v in (dx, dz, x0, z0)) or dx <= 0 or dz <= 0
            or not 1 <= nx <= 65_536 or not 1 <= nz <= 65_536 or nx * nz != cell_count
            or not 1 <= cell_count <= 262_144 or not 1 <= list_count <= 65_536
            or not 1 <= slots_used <= 12 or not slots_used <= shader_capacity <= 16):
        raise FmbOracleError(f'leaf[{index}] invalid native-shaped Mass geometry/profile')
    mass_relative, list_relative = struct.unpack_from('<2I', decoded, descriptor_offset + 0x34)
    mass = _span(decoded, descriptor_offset + mass_relative, cell_count * 80, 'Mass cells')
    ids = _span(decoded, descriptor_offset + list_relative, list_count * 16, 'MaterialIDLists')
    # The retained *source-authoring* parser requires unique/packed material
    # IDs. Native EDF6 lists are 16-byte sparse records and may repeat a
    # material ID in different slots. Keep original slot positions instead of
    # applying that stronger writer constraint to genuine read-only FMB data.
    rows = [ids[row * 16:(row + 1) * 16] for row in range(list_count)]
    duplicate_lists = 0
    sparse_lists = 0
    observed_ids = set()
    for row in rows:
        active = [mid for mid in row if mid != 255]
        observed_ids.update(active)
        duplicate_lists += len(active) != len(set(active))
        first_empty = next((i for i, mid in enumerate(row) if mid == 255), 16)
        sparse_lists += any(mid != 255 for mid in row[first_empty:])
    for cell in range(cell_count):
        list_index = struct.unpack_from('<I', mass, cell * 80)[0]
        if list_index >= list_count:
            raise FmbOracleError(f'leaf[{index}] Mass cell refers to an absent MaterialIDList')
    # This is only an additional byte/corner oracle for source-compatible
    # records; the native lists themselves must not be coerced into it.
    if not duplicate_lists and not sparse_lists and not any(mid != 255 for row in rows for mid in row[12:]):
        retained_paint.parse_packed_paint(mass_bytes=mass, material_id_list_bytes=ids,
                                          mass_count=cell_count, material_list_count=list_count)
    trailing = sorted({v for row in range(list_count) for v in ids[row * 16 + 12:row * 16 + 16] if v != 255})
    trailing_weights = any(any(mass[cell * 80 + 0x10 + ci * 16 + slot]
                               for slot in range(12, 16) for ci in range(4)) for cell in range(cell_count))
    return {
        'leaf_directory_index': index, 'grid_origin_xz': [x0, z0],
        'cell_size_xz': [dx, dz], 'grid_size_cells': [nx, nz],
        'world_extent_xz': [x0, z0, x0 + dx * nx, z0 + dz * nz],
        'material_list_count': list_count, 'local_material_arity': slots_used,
        'shader_capacity': shader_capacity, 'shader_config_index': config_index,
        'descriptor_value0_unresolved': descriptor_value0,
        'mass_sha256': _digest(mass), 'material_id_list_sha256': _digest(ids),
        'material_ids_observed': sorted(observed_ids),
        'native_duplicate_material_lists': duplicate_lists,
        'native_sparse_material_lists': sparse_lists,
        'unmodeled_material_ids_slots_12_to_15': trailing,
        'unmodeled_nonzero_weights_slots_12_to_15': trailing_weights,
        '_mass': mass, '_ids': ids,
    }


def _crop(leaf: dict, *, cell_x: int, cell_z: int, width: int, height: int) -> list:
    nx, nz = leaf['grid_size_cells']
    if not (0 <= cell_x < nx and 0 <= cell_z < nz and 1 <= width <= MAX_CROP_AXIS
            and 1 <= height <= MAX_CROP_AXIS and cell_x + width <= nx and cell_z + height <= nz):
        raise FmbOracleError('explicit native FMB crop is outside one leaf / 16x16 K55 bound')
    if leaf['unmodeled_material_ids_slots_12_to_15'] or leaf['unmodeled_nonzero_weights_slots_12_to_15']:
        raise FmbOracleError('native FMB uses 16-slot tail outside the retained 12-slot FieldRender profile')
    result = []
    mass, ids = leaf['_mass'], leaf['_ids']
    for z in range(height):
        for x in range(width):
            cell_offset = ((cell_z + z) * nx + cell_x + x) * 80
            list_index = struct.unpack_from('<I', mass, cell_offset)[0]
            id_row = ids[list_index * 16:(list_index + 1) * 16]
            active_ids = [mid for mid in id_row[:12] if mid != 255]
            if len(active_ids) != len(set(active_ids)):
                raise FmbOracleError('selected native Mass uses duplicate material IDs; slot-level comparison required')
            corners = []
            for corner in range(4):
                start = cell_offset + 0x10 + corner * 16
                weights = mass[start:start + 16]
                if any(weights[slot] for slot in range(12) if id_row[slot] == 255):
                    raise FmbOracleError('selected native Mass has weights on an empty material slot')
                corners.append({int(id_row[slot]): int(weights[slot]) for slot in range(12)
                                if id_row[slot] != 255})
            result.append(corners)
    return result


def inspect(path: Path, *, leaf_index: int | None = None, cell_x: int = 0, cell_z: int = 0,
            width: int = 1, height: int = 1, k42: Path | None = None, acknowledgement: str | None = None) -> dict:
    data = _source_bytes(path)
    h = retained_fmb.parse_header(data)
    material_section = data[h.material_offset:h.aux_offset]
    if len(material_section) < 16:
        raise FmbOracleError('FMB has no bounded native material header')
    material_count, material_relative, orientation_count, orientation_relative = struct.unpack_from('<4I', material_section)
    if (not 1 <= material_count <= 255 or orientation_count > 4096
            or material_relative < 16 or orientation_relative < 16
            or material_relative + material_count * 80 > len(material_section)
            or orientation_relative + orientation_count * 32 > len(material_section)):
        raise FmbOracleError('native material/orientation table bounds are not qualified')
    shader_rows = retained_fmb.config_rows(data, h)
    offsets = retained_fmb.directory_offsets(data, h)
    leaves = []
    for index, (ro, end) in enumerate(zip(offsets, [*offsets[1:], h.material_offset])):
        record = _span(data, ro, end - ro, 'FMB directory record')
        if len(record) < 4:
            raise FmbOracleError('truncated FMB directory record')
        kind = struct.unpack_from('<I', record)[0]
        if kind == 2:
            if len(leaves) >= MAX_LEAVES:
                raise FmbOracleError('FMB exceeds bounded native leaf count')
            leaf = _leaf(data, ro, end, index)
            if leaf['shader_config_index'] >= len(shader_rows):
                raise FmbOracleError('FMB leaf refers to an absent shader config row')
            # Ktaro's FMB shader row [0] gives its material count.  The row
            # must cover the low-byte SlotsUsed in the referring leaf.  The
            # second descriptor byte (ShaderSlots) need not equal SlotsUsed:
            # native EDF6 can select a 4-slot shader for a 3-slot leaf.
            config_material_count = shader_rows[leaf['shader_config_index']][0]
            if config_material_count < leaf['local_material_arity']:
                raise FmbOracleError(f'FMB leaf[{index}] shader config material count '
                                     f'{config_material_count} is smaller than SlotsUsed '
                                     f"{leaf['local_material_arity']}")
            leaf['shader_config_material_count'] = config_material_count
            if any(mid >= material_count for mid in leaf['material_ids_observed']):
                raise FmbOracleError('FMB Mass contains material IDs outside its material table')
            leaves.append(leaf)
        elif kind not in (0,):
            raise FmbOracleError(f'unsupported FMB directory kind {kind} at {index}')
    if not leaves:
        raise FmbOracleError('FMB has no retained compressed geometry leaf')
    result = {'schema': SCHEMA, 'status': 'READ_ONLY_FMB_SOURCE_ABI_INSPECTED__NOT_RUNTIME_VERIFIED',
              'input_sha256': _digest(data), 'input_bytes': len(data), 'source_name': Path(path).name,
              'directory_count': h.directory_count, 'leaf_count': len(leaves),
              'material_table_sha256': _digest(material_section),
              'material_count': material_count, 'orientation_count': orientation_count,
              'leaves': [{k: v for k, v in leaf.items() if not k.startswith('_')} for leaf in leaves],
              'source_owned': True, 'native_material_equivalence_verified': False,
              'world_geometry_alignment_verified': False, 'edf6_runtime_verified': False}
    if leaf_index is None:
        if k42 is not None:
            raise FmbOracleError('explicit --leaf-index required for a K42 comparison')
        return result
    matches = [leaf for leaf in leaves if leaf['leaf_directory_index'] == leaf_index]
    if len(matches) != 1:
        raise FmbOracleError('selected FMB directory index is not a decoded leaf')
    leaf = matches[0]
    result['selected'] = {'leaf_directory_index': leaf_index, 'crop_start_xz': [cell_x, cell_z],
                          'crop_size_cells': [width, height], 'cells': _crop(leaf, cell_x=cell_x,
                                                                           cell_z=cell_z, width=width, height=height)}
    if k42 is not None:
        if acknowledgement != ACK:
            raise FmbOracleError('K42 comparison requires explicit unverified alignment acknowledgement')
        candidate = json.loads(Path(k42).read_text(encoding='utf-8'))
        if candidate.get('schema') != 'EDF6_TERRAIN3D_K42_CONTIGUOUS_MASS_GRID_CANDIDATE_V1':
            raise FmbOracleError('expected the exact retained K42 Mass candidate JSON')
        masses = bytes.fromhex(candidate['mass_hex'])
        ids = bytes.fromhex(candidate['material_id_list_hex'])
        if (_digest(masses) != candidate.get('mass_sha256') or _digest(ids) != candidate.get('material_id_list_sha256')
                or candidate.get('source_grid_size_cells') != [width, height]):
            raise FmbOracleError('K42 Mass candidate SHA or grid dimensions do not match selected crop')
        parsed = retained_paint.parse_packed_paint(mass_bytes=masses, material_id_list_bytes=ids,
                                                  mass_count=width * height,
                                                  material_list_count=candidate['material_list_count'])
        checked = []
        for observed, expected in zip(result['selected']['cells'], parsed['masses']):
            want = [dict((int(mid), int(weight)) for mid, weight in corner) for corner in expected['corners']]
            checked.append(observed == want)
        result['comparison'] = {'schema': COMPARE_SCHEMA,
            'status': 'SOURCE_LOCAL_WEIGHT_MATCH__NOT_NATIVE_MAPPING_PROOF' if all(checked) else 'SOURCE_LOCAL_WEIGHT_MISMATCH',
            'cells_compared': len(checked), 'cells_identical': sum(checked),
            'explicit_alignment_ack': acknowledgement,
            'native_material_id_mapping_verified': False, 'native_world_xz_mapping_verified': False,
            'native_uv_equivalence_verified': False, 'runtime_verified': False}
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fmb', type=Path, help='explicit source-owned .FMB; never scans a game directory')
    parser.add_argument('--leaf-index', type=int)
    parser.add_argument('--cell-x', type=int, default=0)
    parser.add_argument('--cell-z', type=int, default=0)
    parser.add_argument('--width', type=int, default=1)
    parser.add_argument('--height', type=int, default=1)
    parser.add_argument('--k42', type=Path, help='existing K42 candidate receipt JSON, read-only')
    parser.add_argument('--alignment-ack')
    args = parser.parse_args(argv)
    try:
        report = inspect(args.fmb, leaf_index=args.leaf_index, cell_x=args.cell_x,
                         cell_z=args.cell_z, width=args.width, height=args.height,
                         k42=args.k42, acknowledgement=args.alignment_ack)
    except (OSError, ValueError, AssertionError, KeyError, struct.error, IndexError) as error:
        parser.exit(2, 'BLOCKED K55: ' + str(error) + '\n')
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
