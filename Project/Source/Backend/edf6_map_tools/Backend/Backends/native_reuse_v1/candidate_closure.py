from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_RUNTIME = _HERE.parent / 'full_map_v3' / 'CompilerRuntime'
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

from marc_tool import parse_marc  # type: ignore
from cmpl_tool import decompress  # type: ignore
from mdb_tool import MDBModel  # type: ignore
from tagreader2015 import TagReader  # type: ignore

SCHEMA = 'EDF6_NATIVE_PROP_CANDIDATE_CLOSURE_V1'


def _i32(b: bytes, o: int) -> int:
    if o < 0 or o + 4 > len(b):
        raise ValueError(f'i32 OOB @{o:#x}')
    return struct.unpack_from('<i', b, o)[0]


def _utf16z(b: bytes, o: int) -> str:
    if o < 0 or o >= len(b) or (o & 1):
        raise ValueError(f'UTF16 target OOB/misaligned @{o:#x}')
    e = o
    while e + 1 < len(b) and b[e:e+2] != b'\0\0':
        e += 2
    if e + 1 >= len(b):
        raise ValueError(f'unterminated UTF16 @{o:#x}')
    return b[o:e].decode('utf-16le', 'replace')


def _rel_utf16(b: bytes, field: int) -> str | None:
    v = _i32(b, field)
    if v in (0, -1):
        return None
    return _utf16z(b, field + v)


def mapb_auxiliary_rows_ok(mapb: bytes, start: int, end: int, t2_count: int) -> bool:
    """Rows some maps keep between T1 and T2: n x u32 T2 index, i32 -4*n, u32 n (opaque, only bounded here)."""
    pos = start
    while pos < end:
        n = 0
        while True:
            if pos + 4 > end or n > 64:
                return False
            value = struct.unpack_from('<i', mapb, pos)[0]
            if n and value == -4 * n and pos + 8 <= end and struct.unpack_from('<I', mapb, pos + 4)[0] == n:
                pos += 8
                break
            if struct.unpack_from('<I', mapb, pos)[0] >= t2_count:
                return False
            n += 1
            pos += 4
    return pos == end


def _mapb_profile(mapb: bytes):
    if len(mapb) < 0x28 or mapb[:4] != b'MAPB':
        raise ValueError('map.mapb is not MAPB')
    t1o, t1c, t2o, t2c = struct.unpack_from('<4I', mapb, 0x18)
    if t1c == 0:
        return t1o, t1c, t2o, t2c, 60
    span = t2o - t1o
    for stride in (60, 56):
        if span == t1c * stride:
            return t1o, t1c, t2o, t2c, stride
    if span > t1c * 60 and mapb_auxiliary_rows_ok(mapb, t1o + t1c * 60, t2o, t2c):
        return t1o, t1c, t2o, t2c, 60
    raise ValueError(f'unsupported MAPB T1 stride span={span} count={t1c}')


def _t1_resources(mac_bytes: bytes, model: str) -> dict:
    _h, blocks = parse_marc(mac_bytes)
    by_name = {b.name.casefold(): b.payload for b in blocks}
    mapb = by_name.get('map.mapb')
    if mapb is None:
        raise ValueError('MAC has no map.mapb')
    t1o, t1c, _t2o, _t2c, stride = _mapb_profile(mapb)
    hits = []
    for i in range(t1c):
        row = t1o + i * stride
        name = _rel_utf16(mapb, row + 0x0C)
        if (name or '').casefold() == model.casefold():
            hits.append({
                'model': name,
                'aux_14': _rel_utf16(mapb, row + 0x14),
                'lod_model': _rel_utf16(mapb, row + 0x24),
                'aux_2c': _rel_utf16(mapb, row + 0x2C),
            })
    if len(hits) != 1:
        raise ValueError(f'expected exactly one T1 row for {model!r}, got {len(hits)}')
    return hits[0]


def _p58_groups(mac_bytes: bytes) -> dict[str, int]:
    _h, blocks = parse_marc(mac_bytes)
    by_name = {b.name.casefold(): b.payload for b in blocks}
    mapo = by_name.get('map.mapo')
    if mapo is None:
        raise ValueError('MAC has no map.mapo')
    if len(mapo) < 0x60 or mapo[:4] != b'MAPO':
        raise ValueError('map.mapo is not MAPO')
    _p50, _c50, p58, c58 = struct.unpack_from('<4I', mapo, 0x50)
    if c58 == 0:
        return {}
    if p58 <= 0 or p58 + c58 * 12 > len(mapo):
        raise ValueError('MAPO p58 table out of bounds')
    out: dict[str, int] = {}
    for i in range(c58):
        row = p58 + i * 12
        name = _rel_utf16(mapo, row)
        count = struct.unpack_from('<I', mapo, row + 4)[0]
        if not name:
            raise ValueError(f'MAPO p58[{i}] has no group name')
        key = name.casefold()
        if key in out:
            raise ValueError(f'duplicate MAPO p58 group {name!r}')
        out[key] = int(count)
    return out


def _mad_tag_payload_bytes(mad_bytes: bytes) -> bytes:
    b = bytes(mad_bytes)
    if len(b) >= 8 and b[4:8] == b'TAG0':
        return b
    if b[:4] == b'TAG0':
        return struct.pack('>I', len(b) + 4) + b
    if b[:4] != b'MARC':
        raise ValueError('MAD is neither raw TAG0 nor MARC')
    _h, blocks = parse_marc(b)
    preferred = next((x for x in blocks if x.name.casefold() == 'collision.hkt'), None)
    if preferred is None:
        hkt = [x for x in blocks if x.name.casefold().endswith('.hkt')]
        if len(hkt) == 1:
            preferred = hkt[0]
    if preferred is None:
        raise ValueError('MARC does not contain a unique collision/HKT payload')
    payload = preferred.payload
    if len(payload) >= 8 and payload[4:8] == b'TAG0':
        return payload
    if payload[:4] == b'TAG0':
        return struct.pack('>I', len(payload) + 4) + payload
    raise ValueError(f'MARC entry {preferred.name!r} is not a Havok TAG0 wrapper')


def _native_mad_body_names(mad_bytes: bytes) -> list[str]:
    r = TagReader(_mad_tag_payload_bytes(mad_bytes))
    systems = [i for i, it in enumerate(r.items) if i and it.typ and it.typ.name == 'hknpPhysicsSystemData' and it.count == 1]
    if len(systems) != 1:
        raise ValueError(f'expected one hknpPhysicsSystemData ITEM, got {systems}')
    so = r.dataStart + r.items[systems[0]].offset
    body_arr = struct.unpack_from('<I', r.d, so + 8)[0]
    if not body_arr:
        return []
    it = r.items[body_arr]
    q = r.dataStart + it.offset
    names = []
    for i in range(it.count):
        row = q + i * 160
        name_ref = struct.unpack_from('<I', r.d, row + 20)[0]
        if not name_ref:
            names.append('')
            continue
        nit = r.items[name_ref]
        no = r.dataStart + nit.offset
        raw = r.d[no:no + nit.count]
        names.append(raw.split(b'\0', 1)[0].decode('utf-8', 'replace'))
    return names


def _mdx_to_mdb(name: str) -> str | None:
    if not name:
        return None
    if name.casefold().endswith('.mdx'):
        return name[:-4] + '.mdb'
    return None


def _rab_entry_index(rab_bytes: bytes) -> list[dict]:
    """Index SSA/RAB entries without copying every payload blob.

    Candidate analysis can run on very large native map RABs.  The generic
    parse_ssa_bytes() helper materializes a bytes slice for every payload; that
    is unnecessary here and can nearly double peak memory.  This bounded reader
    retains only entry names + payload ranges and copies bytes only for MDBs we
    actually inspect.
    """
    if len(rab_bytes) < 0x28 or rab_bytes[:4] != b'SSA\0':
        raise ValueError('not an SSA/RAB container')
    _magic, _ver, _content_start, _max_comp, _max_dec, count, info_pos, _names_pos, _ntypes, _tt = struct.unpack_from('<10I', rab_bytes, 0)
    if info_pos + count * 0x20 > len(rab_bytes):
        raise ValueError('SSA info table OOB')
    rows = []
    for i in range(count):
        off = info_pos + i * 0x20
        rel, csize, tidx, hd, ft1, ft2, doff, z = struct.unpack_from('<8I', rab_bytes, off)
        name = _utf16z(rab_bytes, off + rel)
        if doff + csize > len(rab_bytes):
            raise ValueError(f'RAB entry {i} {name!r} payload OOB')
        rows.append({'name': name, 'csize': int(csize), 'tidx': int(tidx), 'hd': int(hd), 'ft': (int(ft1), int(ft2)), 'doff': int(doff), 'z': int(z)})
    return rows


def _rab_closure(rab_bytes: bytes, t1: dict) -> dict:
    entries = _rab_entry_index(rab_bytes)
    by_name = {e['name'].casefold(): e for e in entries}
    model_refs = []
    unsupported_refs = []
    for role in ('model', 'aux_14', 'lod_model', 'aux_2c'):
        ref = t1.get(role)
        if not ref:
            continue
        mdb = _mdx_to_mdb(ref)
        if mdb is None:
            unsupported_refs.append({'role': role, 'resource': ref})
            continue
        model_refs.append({'role': role, 'mdx': ref, 'mdb': mdb})

    model_rows = []
    all_texture_missing = []
    parse_errors = []
    for ref in model_refs:
        e = by_name.get(ref['mdb'].casefold())
        row = dict(ref)
        row['present'] = e is not None
        row['textures'] = []
        row['missing_textures'] = []
        if e is not None:
            try:
                blob = rab_bytes[e['doff']:e['doff'] + e['csize']]
                raw = decompress(blob) if blob[:4] == b'CMPL' else blob
                m = MDBModel(raw)
                textures = [str(t['filename']) for t in m.textures]
                row['textures'] = textures
                missing = []
                for tex in textures:
                    if tex.casefold() not in by_name:
                        missing.append(tex)
                    if tex.casefold().endswith('.dds'):
                        lod = tex[:-4] + '.lod.dds'
                        if lod.casefold() not in by_name:
                            missing.append(lod)
                row['missing_textures'] = missing
                all_texture_missing.extend(missing)
            except Exception as exc:
                row['parse_error'] = str(exc)
                parse_errors.append({'mdb': ref['mdb'], 'error': str(exc)})
        model_rows.append(row)

    missing_models = [x['mdb'] for x in model_rows if not x['present']]
    return {
        'rab_entry_count': len(entries),
        'model_resources': model_rows,
        'unsupported_t1_resource_refs': unsupported_refs,
        'missing_models': missing_models,
        'missing_textures': sorted(set(all_texture_missing), key=str.casefold),
        'model_parse_errors': parse_errors,
        'complete': not missing_models and not all_texture_missing and not parse_errors and not unsupported_refs,
    }


def analyze_candidate_closure_bytes(mac_bytes: bytes, rab_bytes: bytes, mad_bytes: bytes, model: str, *, map_virtual_path: str = 'MAP/UNKNOWN.MAC') -> dict:
    if not str(model).casefold().endswith('.mdx'):
        raise ValueError('candidate closure is bounded to MDX map models')
    stem = re.sub(r'\.mdx$', '', str(model), flags=re.I)
    t1 = _t1_resources(mac_bytes, model)
    p58 = _p58_groups(mac_bytes)
    group_name = stem + '_hk.hkt'
    p58_piece_count = p58.get(group_name.casefold())
    bodies = _native_mad_body_names(mad_bytes)
    prefix = (stem + '_hk.').casefold()
    body_hits = [x for x in bodies if x.casefold().startswith(prefix)]
    rab = _rab_closure(rab_bytes, t1)

    checks = {
        't1_exact_model_row': True,
        'rab_model_texture_closure': bool(rab['complete']),
        'mapo_p58_collision_group_present': p58_piece_count is not None and p58_piece_count > 0,
        'mad_collision_body_identity_present': bool(body_hits),
        'p58_piece_count_matches_mad_body_count': p58_piece_count is not None and int(p58_piece_count) == len(body_hits),
    }
    complete = all(checks.values())
    return {
        'schema': SCHEMA,
        'status': 'PASS_OFFLINE_CLOSURE_COMPLETE' if complete else 'PASS_OFFLINE_CLOSURE_INCOMPLETE',
        'qualification': 'OFFLINE_STRUCTURAL_EVIDENCE_ONLY__NOT_RUNTIME_QUALIFIED__NOT_PLACEABLE',
        'placeable': False,
        'model': model,
        'stem': stem,
        'map_virtual_path': str(map_virtual_path).replace('\\', '/'),
        't1_resources': t1,
        'rab': rab,
        'collision': {
            'expected_p58_group': group_name,
            'p58_piece_count': p58_piece_count,
            'mad_body_count': len(body_hits),
            'mad_body_identities': body_hits,
        },
        'checks': checks,
        'complete': complete,
        'input_hashes': {
            'mac_sha256': hashlib.sha256(mac_bytes).hexdigest(),
            'rab_sha256': hashlib.sha256(rab_bytes).hexdigest(),
            'mad_sha256': hashlib.sha256(mad_bytes).hexdigest(),
        },
    }


def portable_report(report: dict) -> dict:
    if report.get('schema') not in (SCHEMA, 'EDF6_NATIVE_PROP_CANDIDATE_CLOSURE_AGGREGATE_V1'):
        raise ValueError('candidate closure report schema mismatch')
    # Reports already contain metadata only: identities, counts and hashes, never payload bytes or local paths.
    return json.loads(json.dumps(report, ensure_ascii=False))
