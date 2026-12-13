from __future__ import annotations

import hashlib
import struct

from map_author_compiler import typ_size
from scene_serializer import _pool_head

from havok_merge import ItemGraphImporter, MutableMad, canonical_record_hash, iter_record_refs


def _unique_item(reader, name: str) -> int:
    hits = [i for i, it in enumerate(reader.items) if i and it.typ and it.typ.name == name and it.count == 1]
    if len(hits) != 1:
        raise ValueError(f'expected one {name}, got {hits}')
    return hits[0]


def _item_flag(parts: dict, idx: int) -> int:
    return struct.unpack_from('<I', parts['item_table'], idx * 12)[0]


def _item_raw(reader, idx: int) -> bytes:
    it = reader.items[idx]
    size = typ_size(it.typ) * it.count
    return bytes(reader.d[reader.dataStart + it.offset: reader.dataStart + it.offset + size])


def _record_rows(reader, item: int) -> list[bytes]:
    if not item:
        return []
    it = reader.items[item]
    stride = typ_size(it.typ)
    raw = _item_raw(reader, item)
    return [raw[i * stride:(i + 1) * stride] for i in range(it.count)]


def _record_hashes(reader, item: int) -> list[str]:
    if not item:
        return []
    it = reader.items[item]
    return [canonical_record_hash(reader, it.typ, row) for row in _record_rows(reader, item)]


def _system_info(reader) -> dict:
    si = _unique_item(reader, 'hknpPhysicsSystemData')
    o = reader.dataStart + reader.items[si].offset
    mat, mot, body = struct.unpack_from('<III', reader.d, o)
    return {'item': si, 'material_array': mat, 'motion_array': mot, 'body_array': body}


def _library_info(reader, name: str) -> dict:
    li = _unique_item(reader, name)
    o = reader.dataStart + reader.items[li].offset
    pool, head, allocated, peak = struct.unpack_from('<4I', reader.d, o)
    if not pool:
        raise ValueError(f'{name} has null pool')
    pit = reader.items[pool]
    return {
        'item': li,
        'pool_item': pool,
        'head': head,
        'allocated': allocated,
        'peak': peak,
        'capacity': pit.count,
        'stride': typ_size(pit.typ),
    }


def _body_requirements(reader, body_indices: list[int]) -> dict:
    sy = _system_info(reader)
    ba = sy['body_array']
    if not ba:
        raise ValueError('source system has no bodies')
    bit = reader.items[ba]
    stride = typ_size(bit.typ)
    if stride != 160:
        raise ValueError(f'unexpected body stride {stride}')
    base = reader.dataStart + bit.offset
    rows = []
    mats, quals, motions = set(), set(), set()
    for idx in body_indices:
        if not 0 <= idx < bit.count:
            raise ValueError(f'body index {idx} out of range {bit.count}')
        raw = bytes(reader.d[base + idx * stride:base + (idx + 1) * stride])
        mid = struct.unpack_from('<H', raw, 16)[0]
        qid = raw[18]
        mt = raw[32]
        drag = struct.unpack_from('<I', raw, 120)[0]
        mpid = struct.unpack_from('<H', raw, 124)[0]
        mats.add(mid); quals.add(qid)
        if mt == 2 or (mt == 0 and drag != 0 and 0 < mpid < 0xffff):
            motions.add(mpid)
        rows.append({'body_index': idx, 'material_id': mid, 'quality_id': qid,
                     'motion_type': mt, 'motion_properties_id': mpid})
    return {'material_ids': sorted(mats), 'quality_ids': sorted(quals),
            'motion_ids': sorted(motions), 'bodies': rows}


def _content(typ, raw: bytes) -> str:
    """Identity of a record without its names (and any other reference)."""
    out = bytearray(raw)
    for at, _ref in iter_record_refs(raw, typ):
        struct.pack_into('<I', out, at, 0)
    return hashlib.sha256(out).hexdigest()


def _merge_system_array(*, label: str, source_reader, source_parts, source_item: int,
                        required_ids: list[int], target_reader, target_parts,
                        target: MutableMad, target_item: int,
                        importer: ItemGraphImporter, retail_target: bool = False) -> tuple[int, dict[int, int], dict]:
    source_rows = _record_rows(source_reader, source_item)
    target_rows = _record_rows(target_reader, target_item) if target_item else []
    if required_ids and not source_item:
        raise ValueError(f'{label}: source array is null')
    if any(i < 0 or i >= len(source_rows) for i in required_ids):
        raise ValueError(f'{label}: required ids out of range {required_ids}/{len(source_rows)}')
    if not required_ids:
        return target_item, {}, {'label': label, 'changed': False, 'source_to_target': {}}
    styp = source_reader.items[source_item].typ
    ttyp = target_reader.items[target_item].typ if target_item else styp
    if typ_size(styp) != typ_size(ttyp):
        raise ValueError(f'{label}: record stride mismatch')
    by_content = retail_target and label == 'material'
    identity = _content if by_content else (lambda typ, raw: canonical_record_hash(source_reader, typ, raw))
    thashes = ([_content(ttyp, raw) for raw in target_rows] if by_content else
               _record_hashes(target_reader, target_item) if target_item else [])
    source_to_target = {}
    appended = []
    final_rows = list(target_rows)
    for sid in required_ids:
        sraw = source_rows[sid]
        sh = identity(styp, sraw)
        hits = [i for i, h in enumerate(thashes) if h == sh]
        if len(hits) > 1 and not retail_target:
            raise ValueError(f'{label}: ambiguous authored content identity for source id {sid}: {hits}')
        if hits:
            tid = hits[0]
        else:
            remapped = bytes(importer.import_record_dependencies(styp, sraw))
            tid = len(final_rows)
            final_rows.append(remapped)
            thashes.append(sh)
            appended.append({'source_id': sid, 'target_id': tid, 'sha256': hashlib.sha256(sraw).hexdigest(),
                             'semantic_sha256': sh})
        source_to_target[sid] = tid
    if not appended:
        return target_item, source_to_target, {
            'label': label, 'changed': False, 'source_to_target': source_to_target,
            'target_count_before': len(target_rows), 'target_count_after': len(target_rows), 'appended': []}
    old_flag = _item_flag(target_parts, target_item) if target_item else _item_flag(source_parts, source_item)
    tid = old_flag & 0xFFFFFF if target_item else importer._target_type_id(source_item)
    new_item = target.append_item(type_id=tid, count=len(final_rows), raw=b''.join(final_rows), source_flag=old_flag,
                                  alignment_mod16=(target_reader.items[target_item] if target_item else
                                                   source_reader.items[source_item]).offset % 16)
    return new_item, source_to_target, {
        'label': label, 'changed': True, 'source_to_target': source_to_target,
        'target_count_before': len(target_rows), 'target_count_after': len(final_rows), 'appended': appended,
        'new_array_item': new_item}


def _pool_live_hashes(reader, info: dict) -> list[str]:
    if info['allocated'] != (info['peak'] + 1) & 0xFFFFFFFF:
        raise ValueError(f'non-contiguous {reader.items[info["item"]].typ.name} pool unsupported: '
                         f'allocated={info["allocated"]} peak={info["peak"]}')
    pit = reader.items[info['pool_item']]
    rows = _record_rows(reader, info['pool_item'])
    return [canonical_record_hash(reader, pit.typ, rows[i]) for i in range(info['allocated'])]


def _merge_pool(*, label: str, required_source_records: list[tuple[str, bytes]], source_record_type,
                target_reader, target_parts, target: MutableMad, target_lib_name: str,
                importer: ItemGraphImporter, retail_target: bool = False) -> dict:
    info = _library_info(target_reader, target_lib_name)
    live_hashes = _pool_live_hashes(target_reader, info)
    pool_rows = _record_rows(target_reader, info['pool_item'])
    if len(pool_rows) != info['capacity']:
        raise ValueError(f'{label}: pool row count mismatch')
    appended = []
    for semantic_hash, source_raw in required_source_records:
        hits = [i for i, h in enumerate(live_hashes) if h == semantic_hash]
        if len(hits) > 1 and not retail_target:
            # Duplicate pool records are harmless for lookup, but choosing one is ambiguous for audit.
            raise ValueError(f'{label}: duplicate live pool semantic identity {semantic_hash}: {hits}')
        if hits:
            continue
        idx = len(live_hashes)
        if idx >= info['capacity']:
            raise ValueError(f'{label}: pool capacity exceeded {idx + 1}>{info["capacity"]}')
        remapped = bytes(importer.import_record_dependencies(source_record_type, source_raw))
        pool_rows[idx] = remapped
        live_hashes.append(semantic_hash)
        appended.append({'pool_index': idx, 'semantic_sha256': semantic_hash,
                         'raw_sha256': hashlib.sha256(source_raw).hexdigest()})
    if not appended:
        return {'label': label, 'changed': False, 'library_item': info['item'], **info, 'appended': []}
    new_alloc = len(live_hashes)
    old_pool_flag = _item_flag(target_parts, info['pool_item'])
    pool_tid = old_pool_flag & 0xFFFFFF
    new_pool = target.append_item(type_id=pool_tid, count=info['capacity'], raw=b''.join(pool_rows),
                                  source_flag=old_pool_flag,
                                  alignment_mod16=target_reader.items[info['pool_item']].offset % 16)
    lib_off = target_reader.items[info['item']].offset
    new_head = _pool_head(new_alloc, info['capacity'])
    struct.pack_into('<4I', target.data, lib_off, new_pool, new_head, new_alloc, new_alloc - 1)
    return {'label': label, 'changed': True, 'library_item': info['item'], 'old_pool_item': info['pool_item'],
            'new_pool_item': new_pool, 'capacity': info['capacity'], 'allocated_before': info['allocated'],
            'allocated_after': new_alloc, 'peak_before': info['peak'], 'peak_after': new_alloc - 1,
            'head_before': info['head'], 'head_after': new_head, 'appended': appended}


def _quality_remap(source_reader, target_reader, required_ids: list[int]) -> tuple[dict[int, int], dict]:
    sitem = _unique_item(source_reader, 'hknpBodyQualityLibrary')
    titem = _unique_item(target_reader, 'hknpBodyQualityLibrary')
    sraw = _item_raw(source_reader, sitem)
    traw = _item_raw(target_reader, titem)
    st = source_reader.items[sitem].typ
    tt = target_reader.items[titem].typ
    ssize = typ_size(st); tsize = typ_size(tt)
    if ssize != tsize or ssize % 32:
        raise ValueError(f'quality library layout mismatch {ssize}/{tsize}')
    stride = ssize // 32
    # Qualities are fixed semantic slots, but remap by exact record content so a source id is not assumed stable.
    srows = [sraw[i * stride:(i + 1) * stride] for i in range(32)]
    trows = [traw[i * stride:(i + 1) * stride] for i in range(32)]
    out = {}
    for sid in required_ids:
        if not 0 <= sid < 32:
            raise ValueError(f'quality id out of range {sid}')
        hits = [i for i, row in enumerate(trows) if row == srows[sid]]
        if len(hits) != 1:
            raise ValueError(f'quality record {sid} has no unique authored content match: {hits}')
        out[sid] = hits[0]
    return out, {'source_item': sitem, 'target_item': titem, 'required_ids': required_ids,
                 'source_to_target': out, 'target_library_changed': False,
                 'libraries_byte_identical': sraw == traw}


def merge_required_system_tables(*, source_reader, source_parts, target_reader, target_parts,
                                 target: MutableMad, source_body_indices: list[int],
                                 retail_target: bool = False) -> dict:
    """Merge only system records required by explicit native body identities.

    The merge is content-driven: source table ids are remapped by canonical record
    identity. Body names and asset names are not used for compatibility decisions.
    """
    req = _body_requirements(source_reader, source_body_indices)
    ss = _system_info(source_reader); ts = _system_info(target_reader)
    importer = ItemGraphImporter(source_reader, source_parts, target_reader, target)

    new_mat, mat_map, mat_rep = _merge_system_array(
        label='material', source_reader=source_reader, source_parts=source_parts,
        source_item=ss['material_array'], required_ids=req['material_ids'],
        target_reader=target_reader, target_parts=target_parts, target=target,
        target_item=ts['material_array'], importer=importer, retail_target=retail_target)
    new_mot, mot_map, mot_rep = _merge_system_array(
        label='motion', source_reader=source_reader, source_parts=source_parts,
        source_item=ss['motion_array'], required_ids=req['motion_ids'],
        target_reader=target_reader, target_parts=target_parts, target=target,
        target_item=ts['motion_array'], importer=importer, retail_target=retail_target)
    qual_map, qual_rep = _quality_remap(source_reader, target_reader, req['quality_ids'])

    # Update world pools only for records that were actually appended to the authored
    # PhysicsSystemData arrays.  A system record that deduplicates against an existing
    # authored record is already represented by the authored world's valid library
    # state; forcing the donor record into that pool would mutate unrelated authored
    # tables (and material system records are not necessarily byte/semantic mirrors of
    # every live world-pool record).
    smat_rows = _record_rows(source_reader, ss['material_array'])
    smot_rows = _record_rows(source_reader, ss['motion_array'])
    smat_typ = source_reader.items[ss['material_array']].typ
    smot_typ = source_reader.items[ss['motion_array']].typ
    mat_appended_source_ids = [int(x['source_id']) for x in mat_rep.get('appended', [])]
    mot_appended_source_ids = [int(x['source_id']) for x in mot_rep.get('appended', [])]
    mat_required = [(canonical_record_hash(source_reader, smat_typ, smat_rows[i]), smat_rows[i])
                    for i in mat_appended_source_ids]
    mot_required = [(canonical_record_hash(source_reader, smot_typ, smot_rows[i]), smot_rows[i])
                    for i in mot_appended_source_ids]
    mat_pool = _merge_pool(label='material_pool', required_source_records=mat_required,
                           source_record_type=smat_typ, target_reader=target_reader,
                           target_parts=target_parts, target=target,
                           target_lib_name='hknpMaterialLibrary', importer=importer, retail_target=retail_target)
    mot_pool = _merge_pool(label='motion_pool', required_source_records=mot_required,
                           source_record_type=smot_typ, target_reader=target_reader,
                           target_parts=target_parts, target=target,
                           target_lib_name='hknpMotionPropertiesLibrary', importer=importer,
                           retail_target=retail_target)

    sys_off = target_reader.items[ts['item']].offset
    struct.pack_into('<II', target.data, sys_off, new_mat, new_mot)
    return {
        'requirements': req,
        'material': mat_rep,
        'motion': mot_rep,
        'quality': qual_rep,
        'material_pool': mat_pool,
        'motion_pool': mot_pool,
        'remap': {'material': mat_map, 'motion': mot_map, 'quality': qual_map},
        'target_system_item': ts['item'],
        'source_system_item': ss['item'],
        'imported_dependency_items': len(importer.mapping),
        '_importer': importer,
    }
