#!/usr/bin/env python3
"""K53/W-005: verified *single-layer* Terrain3D Paint to retained R82 3UV.

This is a deliberately narrow material-binding profile.  K42 proves that an
entire author-selected source Control cell grid has exactly one visible Paint
palette layer at 255/255 at every vertex; K38 then substitutes that palette's
real DDS textures in an existing R82 3UV material and builds a real map.

It does not align Terrain3D source coordinates to EDF6 geometry, translate
multi-layer Paint, or prove native EDF6 material IDs, UV, g_mass or rendering.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct

import authoring_suite_terrain3d_color_projection_analysis as k23
import authoring_suite_terrain3d_control_analysis as k21
import authoring_suite_terrain3d_mass_grid_k42 as k42
import authoring_suite_terrain3d_3uv_binding as k38
from authoring_suite_terrain3d_fmep_mass_candidate import BASIS_ACK


SCHEMA = 'EDF6_K53_W005_SINGLE_LAYER_PAINT_R82_3UV_BUILD_V1'
LAYOUT_ACK = 'AUTHOR_SELECTED_CONTROL_CROP__NOT_NATIVE_EDF6_XZ_OR_UV_VERIFIED'
STATUS = 'PASS_SOURCE_SINGLE_LAYER_PAINT_AND_R82_3UV_FULLMAP__NATIVE_SHADER_PARITY_NOT_PROVEN'


class K53PaintBindingError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_single_layer_control(manifest_path: Path, *, region_x: int, region_z: int,
                                cell_x: int, cell_y: int, width: int, height: int,
                                palette_id: int, layout_ack: str) -> dict:
    """Verify the whole Control lattice; no output and no source mutations."""
    if layout_ack != LAYOUT_ACK:
        raise K53PaintBindingError('explicit unverified Control crop/XZ acknowledgement required')
    if type(palette_id) is not int or not 0 <= palette_id < 32:
        raise K53PaintBindingError('palette_id must be a native Terrain3D 0..31 integer')
    # K42 verifies K22 archive hashes, every shared corner, original u8 Paint
    # weights, unsupported AUTO/hole/UV modes, and the existing FMEP byte oracle.
    # Mapping only the selected ID makes any *visible* second layer fail closed.
    try:
        grid = k42.project_verified_grid(
            manifest_path, region_x=region_x, region_z=region_z,
            cell_x=cell_x, cell_y=cell_y, width=width, height=height,
            mapping={palette_id: 0}, basis_ack=BASIS_ACK)
    except (ValueError, KeyError, TypeError) as exc:
        raise K53PaintBindingError(f'Control not qualified for single-layer 3UV: {exc}') from exc
    if grid['unique_palette_ids'] != [palette_id] or grid['max_material_slots_per_cell'] != 1:
        raise K53PaintBindingError('Control includes a visible second layer')

    # K42 intentionally keeps NAV flags as metadata, not packed Paint.  R82's
    # unrelated geometry/NavMesh route cannot silently inherit these flags.
    path, doc, manifest_sha = k23._load_verified_k22_archive(manifest_path)
    row = k23._region_row(doc, kind='control', region_x=region_x, region_z=region_z)
    raw = (path.parent / row['file']).read_bytes()
    if _sha(raw) != grid['source_control_sha256']:
        raise K53PaintBindingError('source Control changed during qualification')
    inspected = 0
    for y in range(cell_y, cell_y + height + 1):
        for x in range(cell_x, cell_x + width + 1):
            word = struct.unpack_from('<I', raw, (y * row['width'] + x) * 4)[0]
            if k21.decode_word(word)['nav']:
                raise K53PaintBindingError('source Control NAV flags have no 3UV mapping')
            inspected += 1
    if inspected != grid['source_vertices_verified'] or manifest_sha != grid['source_manifest_sha256']:
        raise K53PaintBindingError('source Control lattice/provenance mismatch')
    return {
        'source_manifest_sha256': manifest_sha,
        'source_control_sha256': grid['source_control_sha256'],
        'source_control_file': row['file'],
        'source_region_xz': [region_x, region_z],
        'source_cell_origin_xy': [cell_x, cell_y],
        'source_grid_size_cells': [width, height],
        'source_cells_verified': grid['cell_count'],
        'source_vertices_verified_255_of_255': inspected,
        'source_palette_id': palette_id,
        'k42_packed_mass_sha256_oracle_only': grid['mass_sha256'],
        'source_shared_vertices_verified': grid['source_shared_vertices_verified'],
        'native_xz_geometry_alignment_verified': False,
        'nav_flags_accepted': False,
    }


def bind_verified_single_layer_and_build(manifest_path: Path, frozen_project: Path,
                                         output_dir: Path, *, region_x: int, region_z: int,
                                         cell_x: int, cell_y: int, width: int, height: int,
                                         palette_id: int, material_id: str,
                                         navigation_group: str, layout_ack: str) -> dict:
    control = verify_single_layer_control(
        manifest_path, region_x=region_x, region_z=region_z,
        cell_x=cell_x, cell_y=cell_y, width=width, height=height,
        palette_id=palette_id, layout_ack=layout_ack)
    # Do not modify the stable K38 bridge or frozen R82 writer.  It already
    # enforces output separation, real DDS source encoding and full R82 build.
    k38_report = k38.bind_and_build(
        manifest_path, frozen_project, output_dir, palette_id=palette_id,
        material_id=material_id, navigation_group=navigation_group)
    path = Path(manifest_path)
    if (_sha(path.read_bytes()) != control['source_manifest_sha256'] or
            _sha((path.parent / control['source_control_file']).read_bytes()) != control['source_control_sha256'] or
            k38_report['source_paint_manifest_sha256'] != control['source_manifest_sha256']):
        raise K53PaintBindingError('Paint source changed during R82 build; K53 receipt refused')
    k38_receipt = Path(output_dir) / 'K38_BINDING_RECEIPT.json'
    report = {
        'schema': SCHEMA, 'status': STATUS,
        'paint_control': control,
        'selected_existing_r82_material_id': material_id,
        'affected_terrain_assets': k38_report['affected_assets'],
        'k38_receipt_sha256': _sha(k38_receipt.read_bytes()),
        'derived_map_source_sha256': k38_report['derived_source_sha256'],
        'retained_r82_build': k38_report['retained_r82_build'],
        'layout_acknowledgement': layout_ack,
        'not_proven': [
            'NO_TERRAIN3D_CONTROL_WORLD_XZ_TO_EDF6_GEOMETRY_ALIGNMENT',
            'NO_MULTI_LAYER_OR_NONUNIFORM_TERRAIN3D_PAINT_3UV_TRANSLATION',
            'NO_NATIVE_EDF6_MATERIAL_ID_OR_UV0_UV1_UV2_EQUIVALENCE',
            'NO_EDF6_G_MASS_OR_HEIGHT_BLEND_SHADER_PARITY',
            'NO_EDF6_RUNTIME_OR_WINDOWS_GUI_QUALIFICATION',
        ],
    }
    (Path(output_dir) / 'K53_SINGLE_LAYER_PAINT_3UV_RECEIPT.json').write_text(
        json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return report


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('paint_manifest', type=Path)
    p.add_argument('frozen_r82_project_json', type=Path)
    p.add_argument('output_dir', type=Path)
    p.add_argument('--region-x', type=int, default=0)
    p.add_argument('--region-z', type=int, default=0)
    p.add_argument('--x', type=int, required=True)
    p.add_argument('--y', type=int, required=True)
    p.add_argument('--width', type=int, required=True)
    p.add_argument('--height', type=int, required=True)
    p.add_argument('--palette-id', type=int, required=True)
    p.add_argument('--material-id', required=True)
    p.add_argument('--navigation-group', required=True)
    p.add_argument('--layout-ack', required=True)
    args = p.parse_args()
    try:
        report = bind_verified_single_layer_and_build(
            args.paint_manifest, args.frozen_r82_project_json, args.output_dir,
            region_x=args.region_x, region_z=args.region_z,
            cell_x=args.x, cell_y=args.y, width=args.width, height=args.height,
            palette_id=args.palette_id, material_id=args.material_id,
            navigation_group=args.navigation_group, layout_ack=args.layout_ack)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(2, 'BLOCKED K53: ' + str(exc) + '\n')
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
