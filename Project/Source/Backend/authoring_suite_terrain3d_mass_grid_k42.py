#!/usr/bin/env python3
"""K42: bounded contiguous K22 Terrain3D Paint -> multi-cell FMEP Mass candidate.

This is a read-only structural/weight experiment. It reuses K23's exact
Terrain3D manual-control decoding and K24's pinned native-derived one-cell
Mass candidate. The output is JSON, NOT an FMB, g_mass or runtime writer.
Pixel-Y->FMEP +Z, material IDs, UV and target shader parity are unverified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct

import authoring_suite_terrain3d_color_projection_analysis as k23
import authoring_suite_terrain3d_fmep_mass_candidate as k24
from authoring_suite_terrain3d_blend_analysis import four_corner_weights

SCHEMA = 'EDF6_TERRAIN3D_K42_CONTIGUOUS_MASS_GRID_CANDIDATE_V1'
MAX_AXIS_CELLS = 16
MAX_CELLS = 256
CELL_CORNERS = ((0, 0), (1, 0), (0, 1), (1, 1))
SAMPLE_UV = ((0.25, 0.5), (0.5, 0.5), (0.75, 0.25))


class K42GridError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mapped_corner(corner: dict, mapping: dict[int, int]) -> dict[int, int]:
    return {mapping[mid]: weight for mid, weight in corner['source_native_id_weights_u8'].items()}


def _sample(weights: tuple[dict[int, int], ...], x: float, y: float) -> dict[int, float]:
    # FMEP corner order is (0,0), (1,0), (0,1), (1,1).
    factors = ((1-x)*(1-y), x*(1-y), (1-x)*y, x*y)
    used = {mid for corner in weights for mid in corner}
    return {mid: sum(f*corner.get(mid, 0)/255. for corner, f in zip(weights, factors))
            for mid in sorted(used)}


def control_window(path: Path, doc: dict, *, region_x: int, region_z: int,
                   cell_x: int, cell_y: int, width: int, height: int,
                   allow_cross_region: bool = False,
                   outer_edge: tuple[int, int] | None = None) -> tuple[list[list[int]], list[dict]]:
    """Read each global lattice point once, including adjacent region edges."""
    first = k23._region_row(doc, kind='control', region_x=region_x, region_z=region_z)
    cw, ch = first['width'], first['height']
    if not allow_cross_region and (cell_x + width >= cw or cell_y + height >= ch):
        raise K42GridError('grid crosses unqualified Terrain3D region boundary')
    regions = {(r['region_x'], r['region_z']): r for r in doc['records']
               if r['kind'] == 'control'}
    buffers = {}
    used = []
    points = []
    for y in range(cell_y, cell_y + height + 1):
        row = []
        sy = min(y, outer_edge[1]) if outer_edge else y
        rz, ly = divmod(sy, ch)
        for x in range(cell_x, cell_x + width + 1):
            sx = min(x, outer_edge[0]) if outer_edge else x
            rx, lx = divmod(sx, cw)
            key = (region_x + rx, region_z + rz)
            if key not in buffers:
                record = regions.get(key)
                if record is None:
                    raise K42GridError(f'missing adjacent Terrain3D region {key}')
                if (record['width'], record['height'], record['format']) != (cw, ch, 8):
                    raise K42GridError('incompatible Terrain3D region dimensions or control format')
                raw = (path.parent / record['file']).read_bytes()
                if len(raw) != cw * ch * 4 or _sha(raw) != record['sha256']:
                    raise K42GridError('control layout or SHA changed during grid read')
                buffers[key] = raw
                used.append(record)
            row.append(struct.unpack_from('<I', buffers[key], (ly * cw + lx) * 4)[0])
        points.append(row)
    return points, used


def project_verified_grid(manifest_path: Path, *, region_x: int, region_z: int,
                          cell_x: int, cell_y: int, width: int, height: int,
                          mapping: dict[int, int], basis_ack: str,
                          max_axis_cells: int = MAX_AXIS_CELLS,
                          max_cells: int = MAX_CELLS,
                          allow_cross_region: bool = False,
                          outer_edge: tuple[int, int] | None = None) -> dict:
    if any(type(i) is not int for i in (region_x, region_z, cell_x, cell_y, width, height)):
        raise K42GridError('region, origin and grid dimensions require strict integers')
    if (not 1 <= width <= max_axis_cells or not 1 <= height <= max_axis_cells
            or width*height > max_cells or cell_x < 0 or cell_y < 0):
        raise K42GridError('grid dimensions/origin exceed bounded K42 cell range')
    if basis_ack != k24.BASIS_ACK:
        raise K42GridError('explicit UNVERIFIED pixel-Y to +Z basis acknowledgement required')
    if (not isinstance(mapping, dict) or any(type(k) is not int or type(v) is not int
            or not 0 <= k < 32 or not 0 <= v < 255 for k, v in mapping.items())
            or len(set(mapping.values())) != len(mapping)):
        raise K42GridError('requires injective explicit Terrain3D palette -> FMEP ID map')

    path, doc, manifest_sha = k23._load_verified_k22_archive(manifest_path)
    words_at, control_rows = control_window(path, doc, region_x=region_x, region_z=region_z,
                                               cell_x=cell_x, cell_y=cell_y, width=width, height=height,
                                               allow_cross_region=allow_cross_region, outer_edge=outer_edge)
    palette_ids = {p['id'] for p in doc['palette'] if not p['empty']}
    if not palette_ids:
        raise K42GridError('verified K22 palette has no material IDs')

    # A single verified shared point grid makes edge continuity an invariant,
    # not a by-eye comparison of independently rounded cell results.
    vertices: dict[tuple[int, int], tuple[dict[int, int], bool]] = {}
    native_lists: list[bytes] = []
    native_list_index: dict[bytes, int] = {}
    masses = bytearray()
    records = []
    used_ids: set[int] = set()
    max_cell_slots = 0
    oracle_samples = 0
    for y in range(height):
        for x in range(width):
            ox, oy = cell_x+x, cell_y+y
            words = [words_at[y+dy][x+dx] for dx, dy in k23.LOOKUP_ORDER]
            candidate = k23.project_four_corners_to_12slot_weight_candidate(words, palette_ids)
            used_ids.update(candidate['slot_source_native_ids'])
            local_map = {i: mapping[i] for i in candidate['slot_source_native_ids'] if i in mapping}
            if len(local_map) != len(candidate['slot_source_native_ids']):
                raise K42GridError('missing target material ID for an observed Terrain3D palette ID')
            one = k24.bridge_candidate_to_fmep_mass(candidate, local_map, basis_ack=basis_ack)
            local_ids = tuple(one['fmep_material_id_list'])
            max_cell_slots = max(max_cell_slots, len(local_ids))
            list_bytes = bytes.fromhex(one['material_id_list_hex'])
            if list_bytes not in native_list_index:
                native_list_index[list_bytes] = len(native_lists)
                native_lists.append(list_bytes)
            li = native_list_index[list_bytes]
            mass = bytearray.fromhex(one['mass_hex'])
            struct.pack_into('<I', mass, 0, li)
            masses.extend(mass)

            corners = []
            for ci, (dx, dy) in enumerate(CELL_CORNERS):
                source_row = next(r for r in candidate['corners'] if r['source_xy_offset'] == [dx, dy])
                weights = _mapped_corner(source_row, mapping)
                key = (x+dx, y+dy)
                current = (weights, source_row['nav_flag'])
                if key in vertices and vertices[key] != current:
                    raise K42GridError('adjacent cells disagree on shared MassPoint/flags')
                vertices[key] = current
                decoded_weights = {mid: mass[0x10+ci*16+i] for i, mid in enumerate(local_ids)
                                   if mass[0x10+ci*16+i]}
                if decoded_weights != weights or sum(decoded_weights.values()) != 255:
                    raise K42GridError('packed MassPoint lost source weights or corner order')
                corners.append(weights)

            for fx, fy in SAMPLE_UV:
                source_bilinear = _sample(tuple(corners), fx, fy)
                mass_bilinear = _sample(tuple({mid: mass[0x10+ci*16+i]
                                               for i, mid in enumerate(local_ids) if mass[0x10+ci*16+i]}
                                              for ci in range(4)), fx, fy)
                if source_bilinear.keys() != mass_bilinear.keys() or any(
                        abs(source_bilinear[mid]-mass_bilinear[mid]) > 1e-12 for mid in source_bilinear):
                    raise K42GridError('bilinear source/Mass control-only sample mismatch')
                # Reuse K22's actual vendor lookup order as a separate factor
                # oracle; this is NOT the native EDF6 shader interpolation.
                factors = four_corner_weights(fx, fy)
                native_factors = ((1-fx)*fy, fx*fy, fx*(1-fy), (1-fx)*(1-fy))
                if factors != native_factors:
                    raise K42GridError('Terrain3D control lookup factor drift')
                oracle_samples += 1
            records.append({'source_cell_xy': [ox, oy], 'material_list_index': li,
                            'material_ids': list(local_ids), 'source_native_ids': candidate['slot_source_native_ids']})

    if set(mapping) != used_ids:
        raise K42GridError('ID map must cover exactly the observed grid palette IDs, without hidden extras')
    if len(vertices) != (width+1)*(height+1):
        raise K42GridError('noncontiguous/duplicate source control lattice')
    mass_bytes = bytes(masses)
    ids_bytes = b''.join(native_lists)
    # Pinned K24 native contract is also consumed by the actual FMEP parser.
    native_contract = k24.verify_pinned_native_fmep_contract()
    # K24 does not export a new codec; use the recovered parser via the same
    # loader and demand a perfect structural decode of the candidate records.
    from authoring_suite_terrain3d_fmep_mass_candidate import FM as field_paint_path
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location('_k42_field_paint_parser', field_paint_path)
    if spec is None or spec.loader is None:
        raise K42GridError('pinned FieldRender parser unavailable')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    parsed = module.parse_packed_paint(mass_bytes=mass_bytes, material_id_list_bytes=ids_bytes,
                                       mass_count=width*height, material_list_count=len(native_lists))
    if len(parsed['masses']) != len(records) or parsed['corner_order'] != tuple(native_contract['corner_order']):
        raise K42GridError('native FMEP parser rejected grid ABI/corner order')
    for rec, decoded in zip(records, parsed['masses']):
        if rec['material_list_index'] != decoded['material_list_index'] or tuple(rec['material_ids']) != decoded['material_ids']:
            raise K42GridError('native FMEP parser material-list roundtrip mismatch')

    return {
        'schema': SCHEMA,
        'status': 'SOURCE_CONTIGUOUS_GRID_AND_NATIVE_SHAPED_FMEP_PARSER_PASS__NOT_EDF6_RUNTIME_READY',
        'source_manifest_sha256': manifest_sha,
        'source_control_sha256': (control_rows[0]['sha256'] if len(control_rows) == 1 else
                                  _sha(''.join(r['sha256'] for r in control_rows).encode('ascii'))),
        'source_control_regions': [[r['region_x'], r['region_z']] for r in control_rows],
        'source_region': [region_x, region_z], 'source_cell_origin_xy': [cell_x, cell_y],
        'source_grid_size_cells': [width, height],
        'source_vertices_verified': len(vertices),
        'source_shared_vertices_verified': (width+1)*(height+1)-4*width*height if width*height == 1 else
            (width-1)*(height+1)+(height-1)*(width+1)-(width-1)*(height-1),
        'cell_count': width*height, 'material_list_count': len(native_lists),
        'unique_palette_ids': sorted(used_ids), 'material_id_mapping': {str(k): mapping[k] for k in sorted(mapping)},
        'max_material_slots_per_cell': max_cell_slots, 'native_fmep_corner_order': native_contract['corner_order'],
        'control_only_bilinear_samples_checked': oracle_samples,
        'mass_hex': mass_bytes.hex(), 'material_id_list_hex': ids_bytes.hex(),
        'mass_sha256': _sha(mass_bytes), 'material_id_list_sha256': _sha(ids_bytes),
        'cells_source_row_major': records,
        'basis_acknowledgement': basis_ack,
        'basis_verified': False, 'material_id_equivalence_verified': False, 'uv_equivalence_verified': False,
        'mass_grid_order_verified_against_native': False,
        'native_g_mass_writer': 'NOT_IMPLEMENTED',
        'limitations': ['NOT_NATIVE_MATERIAL_ID_MAPPING', 'NOT_NATIVE_CELL_SPACING_OR_ORIGIN',
                        'NOT_TERRAIN3D_TO_EDF6_UV', 'NOT_EDF6_SHADER_TEXTURE_PARITY',
                        'NOT_FMB_OR_G_MASS_WRITER', 'NOT_EDF6_RUNTIME_TESTED'],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paint_manifest', type=Path)
    parser.add_argument('--region-x', type=int, default=0)
    parser.add_argument('--region-z', type=int, default=0)
    parser.add_argument('--x', type=int, required=True)
    parser.add_argument('--y', type=int, required=True)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    parser.add_argument('--id-map-json', required=True)
    parser.add_argument('--basis-ack', required=True)
    args = parser.parse_args()
    try:
        serialized = json.loads(args.id_map_json)
        if not isinstance(serialized, dict) or any(not k.isdecimal() or (k.startswith('0') and k != '0') for k in serialized):
            raise K42GridError('material ID mapping JSON needs canonical numeric keys')
        mapping = {int(k): v for k, v in serialized.items()}
        result = project_verified_grid(args.paint_manifest, region_x=args.region_x,
                                       region_z=args.region_z, cell_x=args.x, cell_y=args.y,
                                       width=args.width, height=args.height,
                                       mapping=mapping, basis_ack=args.basis_ack)
    except (OSError, ValueError, KeyError, TypeError, k23.K23ColorProjectionError, k24.K24MassCandidateError) as exc:
        parser.exit(2, 'BLOCKED K42: ' + str(exc) + '\n')
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
