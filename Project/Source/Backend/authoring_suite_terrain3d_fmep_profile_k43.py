#!/usr/bin/env python3
"""K43: verified Terrain3D K22 Paint -> EXISTING Field Terrain Paint V1 sidecar.

This is a source-to-source bridge, not an EDF6 material/UV/XZ calibration or
runtime writer.  It uses the unmodified, retained fmep_v0 paint compiler and
packer as an independent byte-level oracle against K42's Mass records.

Callers supply an ordered binding for each *observed* Terrain3D palette ID,
including the actual source-owned array slices/orientation semantics, and an
explicit (currently unverified) XZ origin/cell size.  No ID matching is guessed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import authoring_suite_terrain3d_mass_grid_k42 as k42
import authoring_suite_terrain3d_fmep_mass_candidate as k24

FMEP_DIR = Path(__file__).resolve().parent / 'edf6_map_tools/Backend/Backends/fmep_v0'
if str(FMEP_DIR) not in sys.path:
    sys.path.insert(0, str(FMEP_DIR))
from field_paint import pack_paint_grid, parse_packed_paint  # noqa: E402
from paint_profile import compile_paint_profile  # noqa: E402

TEMPLATE_SCHEMA = 'EDF6_TERRAIN3D_K43_FMEP_LAYER_BINDINGS_V1'
RECEIPT_SCHEMA = 'EDF6_TERRAIN3D_K43_FMEP_V1_PROFILE_BRIDGE_RECEIPT_V1'
CALIBRATION_ACK = 'AUTHOR_SUPPLIED_XZ_AND_ORIENTATIONS__NOT_NATIVE_EDF6_VERIFIED'
MAX_LOCAL_RUNTIME_SLOTS = 4  # retained engine-resident planar source qualification


class K43ProfileError(ValueError):
    pass


def _finite_pair(values: object, name: str, *, positive: bool = False) -> list[float]:
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        raise K43ProfileError(f'{name} must be an explicit [x,z] pair')
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
        raise K43ProfileError(f'{name} must be finite numeric coordinates')
    result = [float(v) for v in values]
    if any(abs(v) > 1e6 for v in result) or (positive and any(v <= 0 or v > 1e4 for v in result)):
        raise K43ProfileError(f'{name} exceeds bounded spatial range')
    return result


def compile_verified_profile(manifest_path: Path, *, region_x: int, region_z: int,
                             cell_x: int, cell_y: int, width: int, height: int,
                             template: dict, origin_xz: object, cell_size_xz: object,
                             calibration_ack: str,
                             max_axis_cells: int = k42.MAX_AXIS_CELLS,
                             max_cells: int = k42.MAX_CELLS,
                             allow_cross_region: bool = False,
                             outer_edge: tuple[int, int] | None = None) -> dict:
    if calibration_ack != CALIBRATION_ACK:
        raise K43ProfileError('explicit UNVERIFIED XZ/orientation calibration acknowledgement required')
    origin = _finite_pair(origin_xz, 'origin_xz')
    spacing = _finite_pair(cell_size_xz, 'cell_size_xz', positive=True)
    if not isinstance(template, dict) or set(template) != {'schema', 'orientations', 'bindings', 'array_validation'}:
        raise K43ProfileError('requires exact K43 bindings template with orientations and array validation')
    if template['schema'] != TEMPLATE_SCHEMA:
        raise K43ProfileError('unsupported K43 bindings template schema')
    bindings = template['bindings']
    if not isinstance(bindings, list) or not 1 <= len(bindings) <= 32:
        raise K43ProfileError('bindings must be 1..32 ordered source palette records')
    palette_ids = []
    layers = []
    for record in bindings:
        if not isinstance(record, dict) or 'source_palette_id' not in record:
            raise K43ProfileError('every layer binding needs source_palette_id')
        sid = record['source_palette_id']
        if type(sid) is not int or not 0 <= sid < 32 or sid in palette_ids:
            raise K43ProfileError('source palette IDs must be distinct integers 0..31')
        palette_ids.append(sid)
        layer = {k: v for k, v in record.items() if k != 'source_palette_id'}
        if layer.get('paint_mode') != 'planar':
            raise K43ProfileError('K43 retains only the planar source-qualified FMEP subset')
        layers.append(layer)

    # K42 verifies the complete content-addressed native Terrain3D Paint
    # archive and preserves manual Control weights without re-quantization.
    numeric_ids = {sid: i for i, sid in enumerate(palette_ids)}
    grid = k42.project_verified_grid(manifest_path, region_x=region_x, region_z=region_z,
                                     cell_x=cell_x, cell_y=cell_y, width=width, height=height,
                                     mapping=numeric_ids, basis_ack=k24.BASIS_ACK,
                                     max_axis_cells=max_axis_cells, max_cells=max_cells,
                                     allow_cross_region=allow_cross_region, outer_edge=outer_edge)
    if grid['max_material_slots_per_cell'] > MAX_LOCAL_RUNTIME_SLOTS:
        raise K43ProfileError('more than four local material slots: outside qualified planar FMEP subset')

    source_mass = bytes.fromhex(grid['mass_hex'])
    source_lists = bytes.fromhex(grid['material_id_list_hex'])
    decoded = parse_packed_paint(mass_bytes=source_mass, material_id_list_bytes=source_lists,
                                 mass_count=width*height,
                                 material_list_count=grid['material_list_count'])
    points: list[list[dict[str, int] | None]] = [[None for _ in range(width+1)] for _ in range(height+1)]
    for i, mass in enumerate(decoded['masses']):
        x, y = i % width, i // width
        for ci, (dx, dy) in enumerate(k42.CELL_CORNERS):
            weights = {layers[mid]['id']: weight for mid, weight in mass['corners'][ci] if weight}
            current = points[y+dy][x+dx]
            if current is not None and current != weights:
                raise K43ProfileError('K42 grid shared vertex failed FMEP sidecar translation')
            points[y+dy][x+dx] = weights
    if any(p is None for row in points for p in row):
        raise K43ProfileError('incomplete source lattice')

    sidecar = {'schema': 'EDF6_FIELD_TERRAIN_PAINT_V1',
               'orientations': template['orientations'], 'layers': layers,
               'grid': {'origin_xz': origin, 'cell_size_xz': spacing,
                        'divide_xz': [width, height], 'points': points}}
    # This is the production *existing* compiler and packer.  If it modifies
    # even one source u8 or material-list index, refuse to emit the sidecar.
    compiled = compile_paint_profile(sidecar, array_validation=template['array_validation'])
    packed = pack_paint_grid(compiled.grid)
    if packed.mass_bytes != source_mass or packed.material_id_list_bytes != source_lists:
        raise K43ProfileError('existing FMEP compiler changed a K42 uint8 or material-list byte')
    if compiled.report['required_max_local_arity'] > MAX_LOCAL_RUNTIME_SLOTS:
        raise K43ProfileError('compiled local planar capacity exceeds four')
    sidecar_bytes = (json.dumps(sidecar, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
    return {'profile': sidecar,
            'receipt': {'schema': RECEIPT_SCHEMA,
                        'status': 'EXISTING_FMEP_V1_COMPILER_AND_EXACT_K42_MASS_BYTES_PASS__SOURCE_ONLY',
                        'source_manifest_sha256': grid['source_manifest_sha256'],
                        'source_control_sha256': grid['source_control_sha256'],
                        'source_control_regions': grid['source_control_regions'],
                        'source_region_xz': [region_x, region_z],
                        'source_cell_origin_xy': [cell_x, cell_y],
                        'source_grid_cells': [width, height],
                        'binding_palette_ids_ordered': palette_ids,
                        'source_palette_to_local_fmep_id': {str(p): i for i, p in enumerate(palette_ids)},
                        'material_id_native_equivalence_verified': False,
                        'calibration_acknowledgement': calibration_ack,
                        'spatial_transform_native_verified': False,
                        'assumed_world_xz_bounds': [origin, [origin[i]+spacing[i]*[width, height][i] for i in range(2)]],
                        'sidecar_sha256': hashlib.sha256(sidecar_bytes).hexdigest(),
                        'existing_fmep_mass_sha256': hashlib.sha256(packed.mass_bytes).hexdigest(),
                        'existing_fmep_material_list_sha256': hashlib.sha256(packed.material_id_list_bytes).hexdigest(),
                        'byte_identical_to_k42': True,
                        'source_vertices': (width+1)*(height+1),
                        'fmep_local_material_count_max': compiled.report['required_max_local_arity'],
                        'array_validation': compiled.report['array_validation'],
                        'limitations': ['MANUAL_XZ_CALIBRATION_NOT_NATIVE_PROVEN',
                                        'NO_TERRAIN3D_SOURCE_PALETTE_TO_NATIVE_EDF6_MATERIAL_EQUIVALENCE',
                                        'NO_NATIVE_EDF6_G_MASS_OR_3UV_SHADER_PARITY',
                                        'NO_TERRAIN3D_AUTO_SHADER_OR_HOLE_OR_UV_TRANSFORM',
                                        'NAV_FLAGS_NOT_ENCODED_IN_PAINT_V1_SIDECAR',
                                        'NO_EDF6_RUNTIME_TEST']}}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('paint_manifest', type=Path)
    p.add_argument('--bindings-json', type=Path, required=True)
    p.add_argument('--region-x', type=int, default=0)
    p.add_argument('--region-z', type=int, default=0)
    p.add_argument('--x', type=int, required=True)
    p.add_argument('--y', type=int, required=True)
    p.add_argument('--width', type=int, required=True)
    p.add_argument('--height', type=int, required=True)
    p.add_argument('--origin-xz-json', required=True)
    p.add_argument('--cell-size-xz-json', required=True)
    p.add_argument('--calibration-ack', required=True)
    p.add_argument('--output-profile', type=Path)
    args = p.parse_args()
    try:
        result = compile_verified_profile(
            args.paint_manifest, region_x=args.region_x, region_z=args.region_z,
            cell_x=args.x, cell_y=args.y, width=args.width, height=args.height,
            template=json.loads(args.bindings_json.read_text(encoding='utf-8')),
            origin_xz=json.loads(args.origin_xz_json), cell_size_xz=json.loads(args.cell_size_xz_json),
            calibration_ack=args.calibration_ack)
        if args.output_profile:
            data = (json.dumps(result['profile'], sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
            if args.output_profile.is_symlink() or (args.output_profile.exists() and
                    (not args.output_profile.is_file() or args.output_profile.read_bytes() != data)):
                raise K43ProfileError('output profile already exists with different bytes or is redirected')
            if not args.output_profile.exists():
                args.output_profile.write_bytes(data)
            print(json.dumps(result['receipt'], sort_keys=True, indent=2))
        else:
            print(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        p.exit(2, 'BLOCKED K43: ' + str(exc) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
