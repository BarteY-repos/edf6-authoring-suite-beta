#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CR = HERE.parent / 'full_map_v3' / 'CompilerRuntime'
sys.path[:0] = [str(HERE), str(CR)]

from havok2020_serializer import load_mad_payload
from map_author_compiler import split_payload, typ_size
from scene_serializer import _pool_head
from tagreader2015 import TagReader


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def off(r, i: int) -> int:
    return r.dataStart + r.items[i].offset


def raw_item(r, i: int) -> bytes:
    it = r.items[i]
    return bytes(r.d[off(r, i):off(r, i) + typ_size(it.typ) * it.count])


def unique(r, name: str) -> int:
    hits = [i for i, it in enumerate(r.items) if i and it.typ and it.typ.name == name and it.count == 1]
    if len(hits) != 1:
        raise ValueError(f'expected one {name}, got {hits}')
    return hits[0]


def system(r) -> dict:
    i = unique(r, 'hknpPhysicsSystemData')
    ma, mo, ba = struct.unpack_from('<III', r.d, off(r, i))
    return {'item': i, 'material_array': ma, 'motion_array': mo, 'body_array': ba}


def library(r, name: str) -> dict:
    i = unique(r, name)
    pool, head, alloc, peak = struct.unpack_from('<4I', r.d, off(r, i))
    return {'item': i, 'pool': pool, 'head': head, 'allocated': alloc, 'peak': peak,
            'capacity': r.items[pool].count, 'stride': typ_size(r.items[pool].typ)}


def rows(r, item: int) -> list[bytes]:
    it = r.items[item]
    stride = typ_size(it.typ)
    raw = raw_item(r, item)
    return [raw[i * stride:(i + 1) * stride] for i in range(it.count)]


def compare(base: Path, output: Path, native: Path | None, source_motion_id: int,
            expected_imported: int | None) -> dict:
    bp = load_mad_payload(base); op = load_mad_payload(output)
    br = TagReader(bp); orr = TagReader(op)
    bparts = split_payload(bp); oparts = split_payload(op)
    bs = system(br); os = system(orr)
    bml = library(br, 'hknpMotionPropertiesLibrary'); oml = library(orr, 'hknpMotionPropertiesLibrary')
    bmatl = library(br, 'hknpMaterialLibrary'); omatl = library(orr, 'hknpMaterialLibrary')
    bq = unique(br, 'hknpBodyQualityLibrary'); oq = unique(orr, 'hknpBodyQualityLibrary')

    checks: dict[str, bool] = {}
    details: dict = {}

    checks['type_scope_byte_identical'] = bparts['type_scope'] == oparts['type_scope']
    checks['original_item_table_prefix_byte_identical'] = (
        oparts['item_table'][:len(br.items) * 12] == bparts['item_table'][:len(br.items) * 12]
    )

    changed_original = []
    for i in range(1, len(br.items)):
        if raw_item(br, i) != raw_item(orr, i):
            changed_original.append(i)
    allowed = sorted([bs['item'], bml['item']])
    details['changed_original_item_ids'] = changed_original
    details['allowed_changed_original_item_ids'] = allowed
    checks['only_expected_original_items_changed'] = changed_original == allowed

    bsys = raw_item(br, bs['item']); osys = raw_item(orr, os['item'])
    checks['system_item_identity_stable'] = bs['item'] == os['item']
    checks['system_material_ref_unchanged'] = bs['material_array'] == os['material_array']
    checks['system_motion_ref_replaced'] = bs['motion_array'] != os['motion_array']
    checks['system_body_ref_replaced'] = bs['body_array'] != os['body_array']
    checks['system_nonref_bytes_unchanged'] = bsys[12:] == osys[12:]

    checks['material_library_item_identity_stable'] = bmatl['item'] == omatl['item']
    checks['material_library_wrapper_byte_identical'] = raw_item(br, bmatl['item']) == raw_item(orr, omatl['item'])
    checks['material_pool_ref_unchanged'] = bmatl['pool'] == omatl['pool']
    checks['material_pool_byte_identical'] = raw_item(br, bmatl['pool']) == raw_item(orr, omatl['pool'])
    checks['material_system_array_byte_identical'] = raw_item(br, bs['material_array']) == raw_item(orr, os['material_array'])
    checks['quality_library_byte_identical'] = raw_item(br, bq) == raw_item(orr, oq)

    brow_m = rows(br, bs['motion_array']); orow_m = rows(orr, os['motion_array'])
    checks['motion_count_incremented_by_one'] = len(orow_m) == len(brow_m) + 1
    checks['motion_existing_rows_byte_identical'] = orow_m[:len(brow_m)] == brow_m

    bpool_rows = rows(br, bml['pool']); opool_rows = rows(orr, oml['pool'])
    checks['motion_pool_capacity_unchanged'] = bml['capacity'] == oml['capacity']
    checks['motion_pool_allocated_incremented'] = oml['allocated'] == bml['allocated'] + 1
    checks['motion_pool_peak_incremented'] = oml['peak'] == bml['peak'] + 1
    checks['motion_pool_head_source_owned_valid'] = oml['head'] == _pool_head(oml['allocated'], oml['capacity'])
    inserted_slot = bml['allocated']
    details['motion_pool_inserted_slot'] = inserted_slot
    checks['motion_pool_prior_live_rows_unchanged'] = opool_rows[:inserted_slot] == bpool_rows[:inserted_slot]
    checks['motion_pool_other_slots_unchanged'] = opool_rows[inserted_slot + 1:] == bpool_rows[inserted_slot + 1:]
    checks['motion_pool_insert_matches_new_system_motion'] = (
        inserted_slot < len(opool_rows) and len(orow_m) > len(brow_m) and opool_rows[inserted_slot] == orow_m[-1]
    )

    bbody = rows(br, bs['body_array']); obody = rows(orr, os['body_array'])
    checks['authored_body_rows_byte_identical'] = obody[:len(bbody)] == bbody
    imported_count = len(obody) - len(bbody)
    details['authored_body_count'] = len(bbody)
    details['output_body_count'] = len(obody)
    details['imported_body_count'] = imported_count
    if expected_imported is not None:
        checks['imported_body_count_expected'] = imported_count == expected_imported

    mat_count = orr.items[os['material_array']].count
    motion_count = orr.items[os['motion_array']].count
    bad_ids = []
    for j, raw in enumerate(obody[len(bbody):], start=len(bbody)):
        mid = struct.unpack_from('<H', raw, 16)[0]
        qid = raw[18]
        mt = raw[32]
        mpid = struct.unpack_from('<H', raw, 124)[0]
        ok = 0 <= mid < mat_count and 0 <= qid < 32 and (
            mpid == 0xFFFF if mt != 2 else 0 <= mpid < motion_count
        )
        if not ok:
            bad_ids.append({'body_index': j, 'material_id': mid, 'quality_id': qid,
                            'motion_type': mt, 'motion_properties_id': mpid})
    details['bad_imported_body_ids'] = bad_ids
    checks['all_imported_body_ids_valid'] = not bad_ids

    if native is not None:
        nr = TagReader(load_mad_payload(native)); ns = system(nr)
        nrows = rows(nr, ns['motion_array'])
        if not 0 <= source_motion_id < len(nrows):
            raise ValueError(f'native source motion id {source_motion_id} out of range')
        expected_motion = nrows[source_motion_id]
        details['native_motion_sha256'] = sha(expected_motion)
        details['output_new_motion_sha256'] = sha(orow_m[-1]) if orow_m else None
        details['output_pool_insert_sha256'] = sha(opool_rows[inserted_slot]) if inserted_slot < len(opool_rows) else None
        checks['new_motion_exact_native'] = orow_m[-1] == expected_motion
        checks['pool_insert_exact_native'] = opool_rows[inserted_slot] == expected_motion

    return {
        'schema': 'EDF6_NATIVE_REUSE_V2_AUTHORED_MAD_SEMANTIC_AUDIT_V1',
        'base': {'path': str(base), 'sha256': sha(base.read_bytes()), 'items': len(br.items)},
        'output': {'path': str(output), 'sha256': sha(output.read_bytes()), 'items': len(orr.items)},
        'native': ({'path': str(native), 'sha256': sha(native.read_bytes())} if native is not None else None),
        'checks': checks,
        'details': details,
        'status': 'PASS' if all(checks.values()) else 'FAIL',
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('base', type=Path)
    ap.add_argument('output', type=Path)
    ap.add_argument('--native', type=Path)
    ap.add_argument('--source-motion-id', type=int, default=2)
    ap.add_argument('--expected-imported', type=int)
    ap.add_argument('--report', type=Path, required=True)
    a = ap.parse_args()
    rep = compare(a.base, a.output, a.native, a.source_motion_id, a.expected_imported)
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({'status': rep['status'], 'checks': rep['checks'], 'details': rep['details']}, indent=2))
    return 0 if rep['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
