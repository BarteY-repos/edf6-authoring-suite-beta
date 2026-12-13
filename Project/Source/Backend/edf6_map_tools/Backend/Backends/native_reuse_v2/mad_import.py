from __future__ import annotations

import hashlib
import struct
from pathlib import Path

from havok2020_serializer import build_marc, build_payload2, load_mad_payload
from map_author_compiler import split_payload, typ_size
from tagreader2015 import TagReader

from havok_merge import MutableMad, build_type_map
from system_tables import merge_required_system_tables, _system_info


def _item_flag(parts: dict, idx: int) -> int:
    return struct.unpack_from('<I', parts['item_table'], idx * 12)[0]


def _item_string(reader, idx: int) -> str:
    if not idx:
        return ''
    it = reader.items[idx]
    raw = reader.d[reader.dataStart + it.offset: reader.dataStart + it.offset + it.count]
    return bytes(raw).split(b'\0', 1)[0].decode('utf-8', 'replace')


def _body_rows(reader, body_item: int) -> list[bytes]:
    it = reader.items[body_item]
    stride = typ_size(it.typ)
    if stride != 160:
        raise ValueError(f'body stride {stride} !=160')
    base = reader.dataStart + it.offset
    return [bytes(reader.d[base + i * stride: base + (i + 1) * stride]) for i in range(it.count)]


def _variants(reader):
    """The root's named variants: (array item, raw rows of 12 bytes: name, class name, object)."""
    roots = [i for i, it in enumerate(reader.items) if i and it.typ and it.typ.name == 'hkRootLevelContainer' and it.count == 1]
    if len(roots) != 1:
        raise ValueError(f'expected one root container, got {roots}')
    hits = [struct.unpack_from('<I', reader.d, reader.dataStart + reader.items[roots[0]].offset)[0]]
    if not hits[0] or reader.items[hits[0]].typ.name != 'hkRootLevelContainer::NamedVariant':
        raise ValueError('the root container has no named variants')
    it = reader.items[hits[0]]
    base = reader.dataStart + it.offset
    if typ_size(it.typ) != 12:
        raise ValueError('named variant record is not 12 bytes')
    return hits[0], [bytes(reader.d[base + 12 * k:base + 12 * k + 12]) for k in range(it.count)]


def _import_palettes(ar, apart, nr, importer, target, bodies: dict) -> list[str]:
    """Material palettes of the imported bodies; `bodies` maps a body's source name to its new name or None."""
    item, rows = _variants(ar)
    roots = [i for i, it in enumerate(ar.items) if i and it.typ and it.typ.name == 'hkRootLevelContainer' and it.count == 1]
    root_at = ar.items[roots[0]].offset if len(roots) == 1 else -1
    if root_at < 0 or struct.unpack_from('<I', target.data, root_at)[0] != item:
        raise ValueError('the target has no plain hkRootLevelContainer')
    np_parts = importer.sp
    added = []
    _src_item, src = _variants(nr)
    typ = nr.items[_src_item].typ
    for raw0 in src:
        name_item, _cls, obj = struct.unpack('<III', raw0)
        name = _item_string(nr, name_item)
        if name not in bodies or nr.items[obj].typ.name != 'hknpMaterialPalette':
            continue
        raw = importer.import_record_dependencies(typ, raw0)
        if bodies[name]:
            text = bodies[name].encode('utf-8') + bytes(1)
            struct.pack_into('<I', raw, 0, target.append_item(
                type_id=importer._target_type_id(name_item), count=len(text), raw=text,
                source_flag=_item_flag(np_parts, name_item), alignment_mod16=nr.items[name_item].offset % 16))
        rows.append(bytes(raw))
        added.append(bodies[name] or name)
    if added:
        flag = _item_flag(apart, item)
        new = target.append_item(type_id=flag & 0xFFFFFF, count=len(rows), raw=b''.join(rows), source_flag=flag,
                                 alignment_mod16=ar.items[item].offset % 16)
        struct.pack_into('<I', target.data, root_at, new)
    return added


def retype_mad(*, mad: Path, types_from: Path, out: Path) -> bool:
    """Write `mad` with the type section of another MAD, when that one has every type `mad` uses.

    A map with nothing but terrain (5 caves) only carries the types of its terrain; models need more.
    """
    reader, other = TagReader(load_mad_payload(mad)), TagReader(load_mad_payload(types_from))
    parts, other_parts = split_payload(load_mad_payload(mad)), split_payload(load_mad_payload(types_from))
    rows = [struct.unpack_from('<3I', parts['item_table'], i * 12) for i in range(len(reader.items))]
    try:
        types = build_type_map(reader, other, sorted({r[0] & 0xFFFFFF for r in rows[1:]}))
    except ValueError:
        return False
    items = rows[:1] + [((r[0] & 0xFF000000) | types[r[0] & 0xFFFFFF], r[1], r[2]) for r in rows[1:]]
    out.write_bytes(build_marc(build_payload2(bytes(parts['data_content']), other_parts['type_scope'], items)))
    return True


def import_native_bodies(*, authored_mad: Path, native_mad: Path, source_body_indices: list[int], out: Path,
                         body_names: dict[int, str] | None = None, retail_target: bool = False) -> dict:
    """Import explicit native EDF6 body closures into a source-owned authored MAD.

    `source_body_indices` comes from a locally generated cache/profile. It is not
    inferred from asset names. System material/motion/quality ids are remapped by
    content identity before the body records are admitted.

    `body_names` gives bodies (by source index) another name; `retail_target` is for original
    maps as the target: equal system records may occur more than once, materials are the same when everything but
    their name is the same (the 50 game maps have 304 names but 16 contents, and no map holds more than 64), and the
    material palettes come along (root variants named like their body: glass, metal, what can be shot through).
    """
    ap = load_mad_payload(authored_mad)
    np = load_mad_payload(native_mad)
    ar = TagReader(ap); nr = TagReader(np)
    apart = split_payload(ap); npart = split_payload(np)
    target = MutableMad.from_payload(ar, apart)

    table_rep = merge_required_system_tables(
        source_reader=nr, source_parts=npart, target_reader=ar, target_parts=apart,
        target=target, source_body_indices=source_body_indices, retail_target=retail_target)
    importer = table_rep.pop('_importer')
    ats = _system_info(ar); nts = _system_info(nr)
    old_body_item = ats['body_array']; src_body_item = nts['body_array']
    old_rows = _body_rows(ar, old_body_item); src_rows = _body_rows(nr, src_body_item)
    body_typ = nr.items[src_body_item].typ
    remap = table_rep['remap']

    imported_rows = []
    imported_report = []
    for src_idx in source_body_indices:
        raw0 = src_rows[src_idx]
        name = _item_string(nr, struct.unpack_from('<I', raw0, 20)[0])
        raw = bytearray(importer.import_record_dependencies(body_typ, raw0))
        if body_names and src_idx in body_names:
            ni = struct.unpack_from('<I', raw0, 20)[0]
            name = body_names[src_idx]
            text = name.encode('utf-8') + b'\0'
            struct.pack_into('<I', raw, 20, target.append_item(
                type_id=importer._target_type_id(ni), count=len(text), raw=text,
                source_flag=_item_flag(npart, ni), alignment_mod16=nr.items[ni].offset % 16))
        smat = struct.unpack_from('<H', raw0, 16)[0]
        sq = raw0[18]
        mt = raw0[32]
        sdrag = struct.unpack_from('<I', raw0, 120)[0]
        smot = struct.unpack_from('<H', raw0, 124)[0]
        if smat not in remap['material']:
            raise ValueError(f'body {src_idx}: material {smat} missing remap')
        struct.pack_into('<H', raw, 16, remap['material'][smat])
        if sq not in remap['quality']:
            raise ValueError(f'body {src_idx}: quality {sq} missing remap')
        raw[18] = remap['quality'][sq]
        if mt == 2 or (mt == 0 and sdrag != 0 and 0 < smot < 0xffff):
            if smot not in remap['motion']:
                raise ValueError(f'body {src_idx}: motion {smot} missing remap')
            struct.pack_into('<H', raw, 124, remap['motion'][smot])
        imported_rows.append(bytes(raw))
        imported_report.append({
            'source_body_index': src_idx,
            'name': name,
            'source_material_id': smat,
            'target_material_id': remap['material'][smat],
            'source_quality_id': sq,
            'target_quality_id': remap['quality'][sq],
            'motion_type': mt,
            'source_motion_properties_id': smot,
            'target_motion_properties_id': remap['motion'].get(smot) if mt == 2 else smot,
            'source_record_sha256': hashlib.sha256(raw0).hexdigest(),
            'remapped_record_sha256': hashlib.sha256(raw).hexdigest(),
        })

    palettes = _import_palettes(ar, apart, nr, importer, target, {
        _item_string(nr, struct.unpack_from('<I', src_rows[i], 20)[0]): (body_names or {}).get(i)
        for i in source_body_indices}) if retail_target else []
    body_flag = _item_flag(apart, old_body_item)
    body_tid = body_flag & 0xFFFFFF
    new_rows = old_rows + imported_rows
    new_body_item = target.append_item(
        type_id=body_tid, count=len(new_rows), raw=b''.join(new_rows), source_flag=body_flag,
        alignment_mod16=ar.items[old_body_item].offset % 16)
    sys_off = ar.items[ats['item']].offset
    struct.pack_into('<I', target.data, sys_off + 8, new_body_item)

    payload = build_payload2(bytes(target.data), apart['type_scope'], target.items)
    mad = build_marc(payload)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(mad)
    return {
        'schema': 'EDF6_NATIVE_REUSE_V2_AUTHORED_MAD_IMPORT_V1',
        'authored_base_sha256': hashlib.sha256(authored_mad.read_bytes()).hexdigest(),
        'native_source_sha256': hashlib.sha256(native_mad.read_bytes()).hexdigest(),
        'source_body_indices': list(source_body_indices),
        'authored_body_count_before': len(old_rows),
        'imported_body_count': len(imported_rows),
        'body_count_after': len(new_rows),
        'authored_body_rows_byte_identical_in_new_array': all(new_rows[i] == old_rows[i] for i in range(len(old_rows))),
        'new_body_array_item': new_body_item,
        'imported_bodies': imported_report,
        'system_tables': table_rep,
        'imported_palettes': palettes,
        'imported_item_closure_count': len(importer.mapping),
        'output_bytes': len(mad),
        'output_sha256': hashlib.sha256(mad).hexdigest(),
    }
