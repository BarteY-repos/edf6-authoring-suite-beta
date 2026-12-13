#!/usr/bin/env python3
"""K24: fail-closed source Terrain3D -> native-shaped EDF6 FieldRender Mass.

This creates an inspectable 80+16-byte ONE-CELL CANDIDATE as hex in JSON,
not a game file or an FMB/3UV writer. The mapping and coordinate basis are
explicit, UNVERIFIED ASSUMPTIONS supplied by a caller, not discovered facts.
Authority: EDF SDK MDB-1.0 / EDF_SDK_START_HERE.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct

from authoring_suite_terrain3d_color_projection_analysis import (
    K23ColorProjectionError, LOOKUP_ORDER, project_verified_k22_cell,
)

SOURCE = Path(__file__).resolve().parent
FM = SOURCE / 'edf6_map_tools/Backend/Backends/fmep_v0/field_paint.py'
AUDIT = SOURCE / 'edf6_map_tools/Research/FMEP_MASS_CORNER_ORDER_NATIVE_CONTINUITY_AUDIT_2026-09-13.json'
FM_SHA = 'b23ea6f26034605aff332751e57d425299da0a60abab9abb71cab7b27767538e'
AUDIT_SHA = '59a1f170dc8b6a9421ffaf413194be4b31f4aac53222b8b65ac60cf689907fa8'
MASS_BYTES = 0x50
POINT_BYTES = 0x10
LIST_BYTES = 0x10
MAX_SLOTS = 12
CORNER_ORDER = ((0, 0), (1, 0), (0, 1), (1, 1))
BASIS_ACK = 'TERRAIN3D_PIXEL_POSITIVE_Y_AS_FMEP_POSITIVE_Z__UNVERIFIED'


class K24MassCandidateError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_pinned_native_fmep_contract() -> dict:
    """Use retained native census and frozen FMEP source, not an invented map.

    Original FMB corpus files are not shipped in K24. Their SHA/counts are
    documented historical evidence, not newly replayed native corpus reads.
    """
    for path, expected in ((FM, FM_SHA), (AUDIT, AUDIT_SHA)):
        if path.is_symlink() or not path.is_file() or _sha(path.read_bytes()) != expected:
            raise K24MassCandidateError(f'pinned native-derived source missing/modified: {path.name}')
    doc = json.loads(AUDIT.read_text(encoding='utf-8'))
    if (doc.get('schema') != 'EDF6_FMEP_MASS_CORNER_ORDER_NATIVE_CONTINUITY_AUDIT_V1'
        or doc.get('status') != 'CLOSED_OFFLINE_NATIVE_DERIVED'
        or doc.get('corner_order') != ['x0z0', 'x1z0', 'x0z1', 'x1z1']
        or doc['edge_mapping']['x_neighbor']['adjacencies'] != 1353787
        or doc['edge_mapping']['z_neighbor']['adjacencies'] != 1353430):
        raise K24MassCandidateError('pinned native FMEP corner-order audit contract changed')
    return {
        'field_paint_sha256': FM_SHA,
        'native_corner_audit_sha256': AUDIT_SHA,
        'native_corpus_sha256_provenance': {name: data['sha256'] for name, data in doc['corpus'].items()},
        'corner_order': doc['corner_order'],
        'historical_native_x_adjacencies': 1353787,
        'historical_native_z_adjacencies': 1353430,
        'native_corpus_bytes_reverified_in_k24': False,
    }


def bridge_candidate_to_fmep_mass(source: dict, mapping: dict[int, int], *, basis_ack: str) -> dict:
    """Preserve Terrain3D manual uint8 corner weights, with NO re-quantization.

    `mapping` is explicit source-ID -> FMEP material-ID (0..254, injective).
    This is byte-structure / normalized-weight candidate ONLY. Source sampling,
    XZ transform, material/texture equivalence and shader mode remain unproven.
    """
    native = verify_pinned_native_fmep_contract()
    if basis_ack != BASIS_ACK:
        raise K24MassCandidateError('explicit UNVERIFIED Terrain3D pixel-Y / FMEP +Z basis acknowledgement required')
    if (not isinstance(source, dict)
        or source.get('schema') != 'EDF6_TERRAIN3D_K23_12SLOT_WEIGHT_CANDIDATE_V1'
        or source.get('status') != 'MATHEMATICAL_WEIGHT_CANDIDATE_ONLY'
        or source.get('source_lookup_order') != [list(p) for p in LOOKUP_ORDER]):
        raise K24MassCandidateError('source must be exact K23 4-corner manual candidate schema')
    src_ids = source.get('slot_source_native_ids')
    corners = source.get('corners')
    if (not isinstance(src_ids, list) or not (1 <= len(src_ids) <= 8)
        or len(src_ids) != len(set(src_ids))
        or any(type(x) is not int or not 0 <= x < 32 for x in src_ids)
        or not isinstance(corners, list) or len(corners) != 4):
        raise K24MassCandidateError('invalid K23 local material ID set or corner count')
    if (not isinstance(mapping, dict) or set(mapping) != set(src_ids)
        or any(type(k) is not int or type(v) is not int or not 0 <= v < 255
               for k, v in mapping.items())
        or len(set(mapping.values())) != len(mapping)):
        raise K24MassCandidateError('requires complete injective ID map with target FMEP material IDs 0..254')
    by_xy = {}
    for row in corners:
        if not isinstance(row, dict):
            raise K24MassCandidateError('invalid source corner record')
        offset = row.get('source_xy_offset')
        weights = row.get('source_native_id_weights_u8')
        if (not isinstance(offset, list) or len(offset) != 2
            or any(type(x) is not int for x in offset)
            or tuple(offset) not in LOOKUP_ORDER or tuple(offset) in by_xy
            or not isinstance(weights, dict) or not weights
            or any(type(k) is not int or k not in src_ids or type(v) is not int
                   or not 1 <= v <= 255 for k, v in weights.items())
            or sum(weights.values()) != 255
            or type(row.get('nav_flag')) is not bool):
            raise K24MassCandidateError('invalid or non-conserving K23 manual corner')
        by_xy[tuple(offset)] = row
    if set(by_xy) != set(CORNER_ORDER) or set().union(*(set(r['source_native_id_weights_u8']) for r in corners)) != set(src_ids):
        raise K24MassCandidateError('K23 corners and local source slot set disagree')
    target_ids = sorted(mapping.values())
    if len(target_ids) > MAX_SLOTS:
        raise K24MassCandidateError('native FMEP Mass has only 12 weight slots')
    # Pinned FieldRender ABI: uint32 listIndex=0, 12 reserved zero bytes,
    # 4 * MassPoint(12 uint8 weights + 4 reserved zero bytes).
    mass = bytearray(MASS_BYTES)
    struct.pack_into('<I', mass, 0, 0)
    target_corners = []
    nav = []
    for ci, xy in enumerate(CORNER_ORDER):
        source_row = by_xy[xy]
        channel = {mapping[k]: v for k, v in source_row['source_native_id_weights_u8'].items()}
        vals = bytes(channel.get(mid, 0) for mid in target_ids)
        mass[0x10 + ci*POINT_BYTES:0x10 + ci*POINT_BYTES + len(vals)] = vals
        if sum(vals) != 255:
            raise K24MassCandidateError('target local MassPoint lost source bytes')
        target_corners.append({'fmep_corner': ['x0z0', 'x1z0', 'x0z1', 'x1z1'][ci],
                               'source_xy': list(xy), 'weights_u8': list(vals), 'sum_u8': sum(vals)})
        nav.append(source_row['nav_flag'])
    ids = bytearray(b'\xff'*LIST_BYTES)
    ids[:len(target_ids)] = bytes(target_ids)
    return {
        'schema': 'EDF6_SDK_K24_TERRAIN3D_FMEP_MASS_CANDIDATE_V1',
        'status': 'FMEP_NATIVE_SHAPED_STRUCTURAL_CANDIDATE_ONLY__NOT_EDF6_RUNTIME_READY',
        'basis_acknowledgement': basis_ack, 'basis_verified': False,
        'source_palette_to_fmep_id_mapping': {str(k): v for k, v in sorted(mapping.items())},
        'material_mapping_verified_against_native_assets': False,
        'native_contract': native,
        'fmep_material_id_list': target_ids, 'fmep_corner_order': native['corner_order'],
        'mass_count': 1, 'material_list_count': 1, 'mass_bytes': MASS_BYTES,
        'material_id_list_bytes': LIST_BYTES,
        'mass_hex': bytes(mass).hex(), 'material_id_list_hex': bytes(ids).hex(),
        'mass_sha256': _sha(mass), 'material_id_list_sha256': _sha(ids),
        'corner_map': target_corners, 'nav_metadata_only': nav,
        'quantization': 'LOSSLESS_SOURCE_MANUAL_U8_NO_SECOND_FLOOR',
        'limitations': ['NOT_G_MASS_TEXTURE_WRITER', 'NOT_NORMAL_TERRAIN_3UV',
                        'NOT_NATIVE_ASSET_ID_VALIDATED', 'NOT_SHADER_PROFILE_SELECTED',
                        'NOT_NATIVE_EDF6_RENDER_OR_RUNTIME_TESTED'],
    }


def bridge_verified_k22_cell(manifest_path: Path, *, region_x: int, region_z: int,
                             cell_x: int, cell_y: int, mapping: dict[int, int], basis_ack: str) -> dict:
    candidate = project_verified_k22_cell(manifest_path, region_x=region_x,
                                         region_z=region_z, cell_x=cell_x, cell_y=cell_y)
    result = bridge_candidate_to_fmep_mass(candidate, mapping, basis_ack=basis_ack)
    result['source_manifest_sha256'] = candidate['source_manifest_sha256']
    result['source_region'] = candidate['region']
    result['source_cell_origin'] = candidate['cell_origin']
    return result


def main() -> int:
    p = argparse.ArgumentParser(description='K24 read-only verified Terrain3D->FMEP Mass structural candidate; never writes native game files')
    p.add_argument('paint_manifest', type=Path)
    p.add_argument('--region-x', type=int, default=0)
    p.add_argument('--region-z', type=int, default=0)
    p.add_argument('--x', type=int, required=True)
    p.add_argument('--y', type=int, required=True)
    p.add_argument('--id-map-json', required=True, help='explicit JSON object mapping source palette IDs to target FMEP IDs')
    p.add_argument('--basis-ack', required=True, help=f'exact explicit assumption: {BASIS_ACK}')
    a = p.parse_args()
    try:
        decoded = json.loads(a.id_map_json)
        if not isinstance(decoded, dict) or any(not k.isdecimal() or k.startswith('0') and k != '0'
                                                for k in decoded):
            raise K24MassCandidateError('ID map must be a JSON object with canonical numeric string keys')
        mapping = {int(k): v for k, v in decoded.items()}
        report = bridge_verified_k22_cell(a.paint_manifest, region_x=a.region_x,
                                         region_z=a.region_z, cell_x=a.x, cell_y=a.y,
                                         mapping=mapping, basis_ack=a.basis_ack)
    except (OSError, ValueError, K23ColorProjectionError, K24MassCandidateError) as exc:
        p.exit(2, f'BLOCKED: {exc}\n')
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
