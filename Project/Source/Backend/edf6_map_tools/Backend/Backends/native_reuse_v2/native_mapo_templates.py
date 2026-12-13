from __future__ import annotations

import base64
import hashlib
import json
import struct
from collections import Counter


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _canon_hash(x) -> str:
    return _sha(json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))


def _i32(b: bytes | bytearray, o: int) -> int:
    return struct.unpack_from('<i', b, o)[0]


def _u32(b: bytes | bytearray, o: int) -> int:
    return struct.unpack_from('<I', b, o)[0]


def _utf16z(b: bytes | bytearray, o: int) -> str:
    if not 0 <= o < len(b) or (o & 1):
        raise ValueError(f'UTF16 target OOB/misaligned @{o:#x}')
    e = o
    while e + 1 < len(b) and b[e:e+2] != b'\0\0':
        e += 2
    if e + 1 >= len(b):
        raise ValueError(f'unterminated UTF16 @{o:#x}')
    return bytes(b[o:e]).decode('utf-16le', 'replace')


def _rel_utf16(b: bytes | bytearray, field: int) -> str | None:
    v = _i32(b, field)
    return None if v in (0, -1) else _utf16z(b, field + v)


def _full_string_and_delta(b: bytes | bytearray, target: int) -> tuple[str, int]:
    # Native MAPO frequently points at a suffix of a shared UTF-16 string.
    p = target
    while p >= 2 and b[p-2:p] != b'\0\0':
        p -= 2
    return _utf16z(b, p), (target - p) // 2


def _rel_full_string(b: bytes | bytearray, field: int) -> dict | None:
    v = _i32(b, field)
    if v in (0, -1):
        return None
    full, delta = _full_string_and_delta(b, field + v)
    return {'full': full, 'delta_chars': int(delta)}


def _mapb_shape(mapb: bytes) -> tuple[int, int, int, int, int, int]:
    if len(mapb) < 0x28 or mapb[:4] != b'MAPB':
        raise ValueError('not MAPB')
    t1o, t1c, t2o, t2c = struct.unpack_from('<4I', mapb, 0x18)
    if t1c <= 0 or t2c <= 0:
        raise ValueError('native profile extraction requires non-empty T1/T2')
    t1s = 60
    t2_min = t1o + t1c * t1s
    # EDF6 stores T1 at fixed stride 60 starting at t1o, and T2 at explicit header offset t2o
    # (which may include alignment padding or small T1-owned subtables between T1 and T2).
    if t2o < t2_min:
        raise ValueError(f'expected EDF6 T1 stride 60 before T2 (gap={t2o - t2_min})')
    # EDF6 production maps use 72-byte T2. String/SGO data begins after the fixed table.
    t2s = 72
    if t2o + t2c * t2s > len(mapb):
        raise ValueError('T2 table OOB')
    return t1o, t1c, t2o, t2c, t1s, t2s


def _mapo_shape(mapo: bytes) -> dict:
    if len(mapo) < 0x60 or mapo[:4] != b'MAPO':
        raise ValueError('not EDF6 MAPO')
    objo, objc = struct.unpack_from('<2I', mapo, 8)
    sloto, slotc = struct.unpack_from('<2I', mapo, 0x20)
    refo, refc = struct.unpack_from('<2I', mapo, 0x28)
    p50, c50, p58, c58 = struct.unpack_from('<4I', mapo, 0x50)
    if refc != slotc:
        raise ValueError('MAPO slot/ref cardinality unsupported')
    if slotc == 0:
        slot_stride = 60
    else:
        slot_stride = (refo - sloto) // slotc
        if slot_stride != 60:
            raise ValueError(f'expected MAPO slot stride 60, got {slot_stride}')
    if objc <= 0 or c50 != objc:
        raise ValueError(f'MAPO object/T50 mismatch objects={objc} t50={c50}')
    return {'object_offset': objo, 'object_count': objc, 'slot_offset': sloto,
            'slot_count': slotc, 'ref_offset': refo, 'ref_count': refc,
            'slot_stride': slot_stride, 'p50': p50, 'c50': c50, 'p58': p58, 'c58': c58}


def _sgo_span(mapb: bytes, t1_index: int) -> tuple[int, int]:
    t1o, t1c, _t2o, _t2c, t1s, _t2s = _mapb_shape(mapb)
    starts = []
    for i in range(t1c):
        f = t1o + i * t1s + 4
        v = _i32(mapb, f)
        if v not in (0, -1):
            starts.append(f + v)
    starts = sorted(set(starts))
    f = t1o + t1_index * t1s + 4
    v = _i32(mapb, f)
    if v in (0, -1):
        raise ValueError(f'T1[{t1_index}] has no SGO ref')
    start = f + v
    if mapb[start:start+4] != b'SGO\0':
        raise ValueError(f'T1[{t1_index}] SGO target lacks SGO magic')
    pool = _u32(mapb, 8)
    end = min([x for x in starts if x > start] + [pool])
    if not start < end <= len(mapb):
        raise ValueError('bad T1 SGO span')
    return start, end


def _descriptor_table(mapo: bytes) -> tuple[int, int, int]:
    off, count = struct.unpack_from('<2I', mapo, 0x30)
    if not off or not count:
        raise ValueError('MAPO descriptor table missing')
    # Find the next live top-level table offset in the 0x60 header.
    offsets = []
    for k in range(2, 20, 2):
        x = _u32(mapo, k * 4)
        if x > off:
            offsets.append(x)
    end = min(offsets + [len(mapo)])
    span = end - off
    if span <= 0 or span % count:
        raise ValueError('cannot infer MAPO descriptor stride')
    return off, count, span // count


def _parse_p58_entry(mapo: bytes, gi: int, p58_off: int) -> dict:
    ro = p58_off + gi * 12
    name = _rel_utf16(mapo, ro)
    count = _u32(mapo, ro + 4)
    rel = _i32(mapo, ro + 8)
    base = ro + rel
    if not name:
        raise ValueError(f'p58[{gi}] missing name')
    pieces = []
    for j in range(count):
        q = base + j * 20
        piece_name = _rel_utf16(mapo, q)
        six = _u32(mapo, q + 4)
        support_pos = q + _i32(mapo, q + 8)
        support = bytes(mapo[support_pos:support_pos + 48])
        if len(support) != 48:
            raise ValueError('p58 support block OOB')
        r1_bits = _u32(mapo, q + 12); r2_bits = _u32(mapo, q + 16)
        pieces.append({'name': piece_name, 'six': six,
                       'support_b64': base64.b64encode(support).decode('ascii'),
                       'support_sha256': _sha(support),
                       'radius1_bits': r1_bits, 'radius2_bits': r2_bits})
    semantic = {'name': name, 'pieces': pieces}
    return {'source_index': gi, **semantic, 'template_sha256': _canon_hash(semantic)}


class LazyP58Dict(dict):
    """On-demand P58 group lookup: verifies header names/indices in O(c58), hashes pieces lazily per key."""

    def __init__(self, mapo: bytes):
        super().__init__()
        sh = _mapo_shape(mapo)
        self._mapo = mapo
        self._p58_off = sh['p58']
        self._meta: dict[str, tuple[int, int]] = {}
        self._parsed: dict[str, dict] = {}
        for gi in range(sh['c58']):
            ro = self._p58_off + gi * 12
            name = _rel_utf16(mapo, ro)
            if not name:
                raise ValueError(f'p58[{gi}] missing name')
            key = name.casefold()
            if key in self._meta:
                raise ValueError(f'duplicate p58 group {name!r}')
            self._meta[key] = (gi, _u32(mapo, ro + 4))

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self._meta

    def __getitem__(self, key: str) -> dict:
        rec = self._parsed.get(key)
        if rec is None:
            if key not in self._meta:
                raise KeyError(key)
            gi, _cnt = self._meta[key]
            rec = _parse_p58_entry(self._mapo, gi, self._p58_off)
            self._parsed[key] = rec
        return rec

    def get(self, key: str, default=None):
        return self[key] if key in self._meta else default

    def piece_count(self, key: str) -> int:
        return self._meta[key][1]


def parse_p58_groups(mapo: bytes) -> dict[str, dict]:
    sh = _mapo_shape(mapo)
    out = {}
    for gi in range(sh['c58']):
        rec = _parse_p58_entry(mapo, gi, sh['p58'])
        key = rec['name'].casefold()
        if key in out:
            raise ValueError(f'duplicate p58 group {rec["name"]!r}')
        out[key] = rec
    return out


def parse_t50_template(mapo: bytes, t2_index: int) -> dict:
    sh = _mapo_shape(mapo)
    if not 0 <= t2_index < sh['c50']:
        raise ValueError(f'T50 index {t2_index} OOB')
    ro = sh['p50'] + t2_index * 12
    name = _rel_utf16(mapo, ro)
    sub = ro + _i32(mapo, ro + 4)
    count = _u32(mapo, ro + 8)
    rows = []
    for j in range(count):
        sr = sub + j * 8
        edge_count = _u32(mapo, sr)
        edge_base = sr + _i32(mapo, sr + 4)
        edges = []
        for k in range(edge_count):
            distance_bits, dest = struct.unpack_from('<II', mapo, edge_base + k * 8)
            edges.append({'distance_bits': distance_bits, 'destination': dest})
        rows.append(edges)
    semantic = {'piece_count': count, 'rows': rows}
    return {'source_t2_index': t2_index, 'source_outer_name': name,
            **semantic, 'template_sha256': _canon_hash(semantic)}


def _t1_profile(mapb: bytes, t1_index: int) -> dict:
    t1o, t1c, _t2o, _t2c, t1s, _t2s = _mapb_shape(mapb)
    if not 0 <= t1_index < t1c:
        raise ValueError('T1 index OOB')
    ro = t1o + t1_index * t1s
    raw = bytes(mapb[ro:ro+t1s])
    s, e = _sgo_span(mapb, t1_index)
    sgo = bytes(mapb[s:e])
    strings = {}
    for x, name in ((0x0c, 'model'), (0x14, 'aux_14'), (0x24, 'lod_model'), (0x2c, 'aux_2c')):
        strings[name] = _rel_utf16(mapb, ro + x)
    norm = bytearray(raw)
    # Absolute/relative placement is not semantic profile identity.
    for x in (4, 0x0c, 0x14, 0x24, 0x2c):
        norm[x:x+4] = b'\0' * 4
    semantic = {'scalar_row_hex': bytes(norm).hex(), 'strings': strings, 'sgo_sha256': _sha(sgo)}
    return {
        'source_index': t1_index,
        'raw_row_b64': base64.b64encode(raw).decode('ascii'),
        'raw_row_sha256': _sha(raw),
        'sgo_b64': base64.b64encode(sgo).decode('ascii'),
        'sgo_sha256': _sha(sgo),
        'strings': strings,
        'template_sha256': _canon_hash(semantic),
    }


def _children(mapb: bytes, t1_index: int) -> list[int]:
    t1o, _t1c, t2o, t2c, t1s, t2s = _mapb_shape(mapb)
    target = t1o + t1_index * t1s
    out = []
    for i in range(t2c):
        ro = t2o + i * t2s
        if ro + _i32(mapb, ro) == target:
            out.append(i)
    return out


def _normalized_t2(mapb: bytes, t2_index: int) -> tuple[bytes, str]:
    _t1o, _t1c, t2o, t2c, _t1s, t2s = _mapb_shape(mapb)
    if not 0 <= t2_index < t2c:
        raise ValueError('T2 index OOB')
    raw = bytes(mapb[t2o+t2_index*t2s:t2o+(t2_index+1)*t2s])
    norm = bytearray(raw)
    # Parent pointer, position+rotation and native per-instance identity token are instance-specific.
    norm[0:28] = b'\0' * 28
    norm[0x34:0x44] = b'\0' * 16
    return raw, _sha(bytes(norm))


def _slot_pattern(mapo: bytes, t2_index: int, p58: dict[str, dict]) -> tuple[list[dict], str]:
    sh = _mapo_shape(mapo)
    if not 0 <= t2_index < sh['object_count']:
        raise ValueError('MAPO object index OOB')
    d_off, d_count, d_stride = _descriptor_table(mapo)
    oo = sh['object_offset'] + t2_index * 28
    rel, count = struct.unpack_from('<iI', mapo, oo + 4)
    if count and rel == 0:
        raise ValueError('MAPO object has slots but null ref list')
    q = oo + rel if count else 0
    slots = []
    for k in range(count):
        rf = q + k * 4
        slot_addr = rf + _i32(mapo, rf)
        if not (sh['slot_offset'] <= slot_addr < sh['slot_offset'] + sh['slot_count'] * sh['slot_stride']):
            raise ValueError('slot ref OOB')
        if (slot_addr - sh['slot_offset']) % sh['slot_stride']:
            raise ValueError('slot ref misaligned')
        si = (slot_addr - sh['slot_offset']) // sh['slot_stride']
        raw = bytes(mapo[slot_addr:slot_addr + sh['slot_stride']])
        norm = bytearray(raw)
        strings = {}
        for x, name in ((4, 'hkt'), (0x14, 'hk_mdb'), (0x18, 'hk_hkt'), (0x20, 'mdb')):
            strings[name] = _rel_full_string(mapo, slot_addr + x)
            norm[x:x+4] = b'\0' * 4
        v = _i32(mapo, slot_addr + 0x0c)
        if v in (0, -1):
            descriptor = None
        else:
            da = slot_addr + 0x0c + v
            d38, c38 = struct.unpack_from('<II', mapo, 0x38)
            if d_off <= da < d_off + d_count * d_stride and (da - d_off) % d_stride == 0:
                di = (da - d_off) // d_stride
                draw = bytes(mapo[da:da + d_stride])
                descriptor = {'source_index': di, 'stride': d_stride,
                              'raw_b64': base64.b64encode(draw).decode('ascii'), 'sha256': _sha(draw)}
            elif c38 and d38 <= da < d38 + c38 * 16 and (da - d38) % 16 == 0:
                di = (da - d38) // 16
                draw = bytes(mapo[da:da + 16])
                if len(draw) != 16:
                    raise ValueError('R24 secondary MAPO record truncated')
                quaternion = struct.unpack('<4f', draw)
                if not all(abs(x) <= 1.0001 and x == x for x in quaternion) or \
                        abs(sum(x*x for x in quaternion) - 1.0) > 0.0005:
                    raise ValueError('R24 secondary MAPO non-unit quaternion')
                descriptor = {'kind': 'descriptor_table_38', 'source_index': di,
                              'stride': 16, 'raw_b64': base64.b64encode(draw).decode('ascii'),
                              'sha256': _sha(draw)}
            else:
                raise ValueError('slot descriptor target not in descriptor table30/38')
        norm[0x0c:0x10] = b'\0' * 4
        # R26: relative UTF16 pointer to auxiliary/LOD model suffix.
        # Canonicalize contents, never use the donor-local rel32 as identity.
        aux_28 = _rel_full_string(mapo, slot_addr + 0x28)
        norm[0x28:0x2c] = b'\0' * 4
        # R27: donor-local rel32 at slot+0x10 can denote a palette40 row
        # or another entire slot row; only the former can be grafted safely.
        color_10 = None
        colorrel = _i32(mapo, slot_addr + 0x10)
        if colorrel not in (0, -1):
            coltarget = slot_addr + 0x10 + colorrel
            paloff, palcount = struct.unpack_from('<II',mapo,0x40)
            if palcount and paloff <= coltarget < paloff+16*palcount and (coltarget-paloff)%16==0:
                palraw = bytes(mapo[coltarget:coltarget+16])
                color_10 = {'kind':'palette40', 'source_index':(coltarget-paloff)//16,
                    'raw_b64':base64.b64encode(palraw).decode('ascii'), 'sha256':_sha(palraw)}
            elif (sh['slot_offset'] <= coltarget < sh['slot_offset']+sh['slot_count']*60 and
                  (coltarget-sh['slot_offset'])%60==0):
                color_10 = {'kind':'slotrow', 'source_slot_index':(coltarget-sh['slot_offset'])//60}
            else:
                raise ValueError('R27 unknown native +0x10 slot target')
        norm[0x10:0x14] = b'\0' * 4
        # R28: native +8 is a pointer to byte 8 of a 16-byte +0x38 row.
        aux_08 = None
        rel08 = _i32(mapo, slot_addr + 8)
        if rel08 not in (0,-1):
            p38,c38 = struct.unpack_from('<II',mapo,0x38)
            t08 = slot_addr + 8 + rel08
            if not (c38 and p38+8<=t08<p38+16*c38 and (t08-p38-8)%16==0):
                raise ValueError('R28 unsupported native slot+0x08 pointer')
            full = bytes(mapo[t08-8:t08+8])
            aux_08 = {'kind':'table38_inner8','source_index':(t08-p38-8)//16,
                      'raw_b64':base64.b64encode(full).decode('ascii'), 'sha256':_sha(full), 'inner_offset':8}
        norm[0x08:0x0c] = b'\0' * 4
        collision_group = None
        hk = strings.get('hk_hkt')
        if hk:
            hit = p58.get(hk['full'].casefold())
            if hit is None:
                raise ValueError(f'slot collision string {hk["full"]!r} has no exact p58 group')
            collision_group = hit['name']
        semantic = {'scalar_row_hex': bytes(norm).hex(), 'strings': strings,
                    'descriptor_sha256': descriptor['sha256'] if descriptor else None,
                    'collision_group': collision_group}
        if aux_28 is not None:
            semantic['aux_28'] = aux_28
        if color_10 is not None:
            semantic['color_10'] = color_10
        if aux_08 is not None:
            semantic['aux_08'] = aux_08
        slots.append({'source_slot_index': si, 'raw_row_b64': base64.b64encode(raw).decode('ascii'),
                      'raw_row_sha256': _sha(raw), 'strings': strings, 'descriptor': descriptor,
                      'aux_28': aux_28, 'color_10': color_10, 'aux_08': aux_08, 'collision_group': collision_group,
                      'template_sha256': _canon_hash(semantic)})
    pattern_hash = _canon_hash([x['template_sha256'] for x in slots])
    return slots, pattern_hash


def extract_profile(
    mapb: bytes,
    mapo: bytes,
    *,
    t1_index: int,
    allow_variant_selection: bool = False,
    variant_sample_limit: int | None = None,
    precomputed_p58: dict[str, dict] | None = None,
    precomputed_children: list[int] | None = None,
    precomputed_sgo_starts: list[int] | None = None,
) -> dict:
    """Extract one generic EDF6-native placement/support profile by structural identity.

    When allow_variant_selection is True (e.g. multi-slot .mosb structures whose
    instances carry multiple destruction/slot layouts), selects the most common
    consistent (t2, slot_pattern, t50) tuple deterministically.
    """
    ms = _mapo_shape(mapo)
    _t1o, _t1c, _t2o, t2c, _t1s, _t2s = _mapb_shape(mapb)
    if ms['object_count'] != t2c:
        raise ValueError('MAPB T2/MAPO object cardinality mismatch')
    if precomputed_sgo_starts is not None:
        t1o, t1c, _x2o, _x2c, t1s, _x2s = _mapb_shape(mapb)
        ro = t1o + t1_index * t1s
        raw = bytes(mapb[ro:ro + t1s])
        f = t1o + t1_index * t1s + 4
        v = _i32(mapb, f)
        if v in (0, -1):
            raise ValueError(f'T1[{t1_index}] has no SGO ref')
        start = f + v
        pool = _u32(mapb, 8)
        end = min([x for x in precomputed_sgo_starts if x > start] + [pool])
        sgo = bytes(mapb[start:end])
        strings = {name: _rel_utf16(mapb, ro + x) for x, name in ((0x0c, 'model'), (0x14, 'aux_14'), (0x24, 'lod_model'), (0x2c, 'aux_2c'))}
        norm = bytearray(raw)
        for x in (4, 0x0c, 0x14, 0x24, 0x2c):
            norm[x:x + 4] = b'\0' * 4
        t1 = {
            'source_index': t1_index,
            'raw_row_b64': base64.b64encode(raw).decode('ascii'),
            'raw_row_sha256': _sha(raw),
            'sgo_b64': base64.b64encode(sgo).decode('ascii'),
            'sgo_sha256': _sha(sgo),
            'strings': strings,
            'template_sha256': _canon_hash({'scalar_row_hex': bytes(norm).hex(), 'strings': strings, 'sgo_sha256': _sha(sgo)}),
        }
    else:
        t1 = _t1_profile(mapb, t1_index)
    children = precomputed_children if precomputed_children is not None else _children(mapb, t1_index)
    if not children:
        raise ValueError(f'T1[{t1_index}] has no native placements')
    p58 = precomputed_p58 if precomputed_p58 is not None else parse_p58_groups(mapo)

    iter_children = children[:variant_sample_limit] if (variant_sample_limit and len(children) > variant_sample_limit) else children
    t2_hashes = Counter(); slot_pattern_hashes = Counter(); t50_hashes = Counter()
    tuple_counts = Counter()
    tuple_rep: dict[tuple[str, str, str], tuple[int, bytes, list[dict], dict]] = {}
    tuple_children: dict[tuple[str, str, str], list[int]] = {}
    for ci in iter_children:
        raw, th = _normalized_t2(mapb, ci); t2_hashes[th] += 1
        slots, sph = _slot_pattern(mapo, ci, p58); slot_pattern_hashes[sph] += 1
        t50 = parse_t50_template(mapo, ci); t50_hashes[t50['template_sha256']] += 1
        expected_pieces = sum(
            p58.piece_count(s['collision_group'].casefold()) if isinstance(p58, LazyP58Dict)
            else len(p58[s['collision_group'].casefold()]['pieces'])
            for s in slots if s['collision_group']
        )
        if t50['piece_count'] != expected_pieces:
            raise ValueError(f'T2[{ci}] T50 piece count {t50["piece_count"]} != p58 slot pieces {expected_pieces}')
        tkey = (th, sph, t50['template_sha256'])
        tuple_counts[tkey] += 1
        tuple_children.setdefault(tkey, []).append(ci)
        if tkey not in tuple_rep:
            tuple_rep[tkey] = (ci, raw, slots, t50)

    if not allow_variant_selection:
        if len(t2_hashes) != 1:
            raise ValueError(f'T1[{t1_index}] has multiple normalized T2 templates: {dict(t2_hashes)}')
        if len(slot_pattern_hashes) != 1:
            raise ValueError(f'T1[{t1_index}] has multiple slot patterns: {dict(slot_pattern_hashes)}')
        if len(t50_hashes) != 1:
            raise ValueError(f'T1[{t1_index}] has multiple T50 templates: {dict(t50_hashes)}')

    chosen_key, _chosen_count = sorted(
        tuple_counts.items(),
        key=lambda kv: (-kv[1], kv[0]),
    )[0]
    rep_ci, first_raw, first_slots, first_t50 = tuple_rep[chosen_key]
    selected_children = tuple_children[chosen_key]
    chosen_th, chosen_sph, _ = chosen_key

    groups = []
    for s in first_slots:
        g = s['collision_group']
        if g and g not in groups:
            groups.append(g)
    p58_templates = [p58[g.casefold()] for g in groups]
    semantic = {'t1': t1['template_sha256'], 't2': chosen_th,
                'slot_pattern': chosen_sph,
                'p58': [x['template_sha256'] for x in p58_templates],
                't50': first_t50['template_sha256']}
    return {
        'schema': 'EDF6_NATIVE_PROP_PROFILE_V2',
        'source_t1_index': t1_index,
        'source_t2_indices': selected_children,
        'source_placement_count': len(children),
        't1': t1,
        't2': {'representative_source_index': rep_ci,
               'raw_row_b64': base64.b64encode(first_raw).decode('ascii'),
               'raw_row_sha256': _sha(first_raw),
               'template_sha256': chosen_th, 'repeat_count': len(selected_children)},
        'slots': first_slots,
        'slot_pattern_sha256': chosen_sph,
        'p58_groups': p58_templates,
        't50': first_t50,
        'profile_template_sha256': _canon_hash(semantic),
        'proof': {
            't2_template_variants': dict(t2_hashes),
            'slot_pattern_variants': dict(slot_pattern_hashes),
            't50_template_variants': dict(t50_hashes),
            'single_t2_template': len(t2_hashes) == 1,
            'single_slot_pattern': len(slot_pattern_hashes) == 1,
            'single_t50_template': len(t50_hashes) == 1,
            'variant_selection_used': len(tuple_counts) > 1,
            'total_variant_count': len(tuple_counts),
        },
    }


def _align(out: bytearray, n: int = 4) -> None:
    while len(out) % n:
        out.append(0)


def _append_u16z(out: bytearray, s: str) -> int:
    p = len(out); out.extend(s.encode('utf-16le') + b'\0\0'); return p


def append_p58_templates(out: bytearray, templates: list[dict]) -> tuple[int, int, dict]:
    """Emit EDF6 +0x58 support groups from exact native semantic templates."""
    _align(out, 4); base = len(out); out.extend(b'\0' * (len(templates) * 12))
    starts = {}; positions = []
    for g in templates:
        starts[g['name']] = len(out)
        for p in g['pieces']:
            q = len(out); positions.append((q, g, p)); out.extend(b'\0' * 20)
    support_pos = {}
    for q, _g, p in positions:
        raw = base64.b64decode(p['support_b64'])
        if len(raw) != 48 or _sha(raw) != p['support_sha256']:
            raise ValueError('p58 template support payload integrity failure')
        support_pos[q] = len(out); out.extend(raw)
    gstr = {g['name']: _append_u16z(out, g['name']) for g in templates}
    pstr = {q: _append_u16z(out, p['name'] or '') for q, _g, p in positions}
    _align(out, 4)
    for i, g in enumerate(templates):
        ro = base + i * 12
        struct.pack_into('<iIi', out, ro, gstr[g['name']] - ro, len(g['pieces']), starts[g['name']] - ro)
    for q, _g, p in positions:
        struct.pack_into('<III', out, q, pstr[q] - q, int(p['six']), support_pos[q] - q)
        struct.pack_into('<II', out, q + 12, int(p['radius1_bits']), int(p['radius2_bits']))
    return base, len(templates), {'groups': len(templates), 'pieces': len(positions),
                                  'template_sha256': [_canon_hash({'name': g['name'], 'pieces': g['pieces']}) for g in templates]}


def append_t50_templates(out: bytearray, templates: list[dict]) -> tuple[int, int, dict]:
    """Emit one +0x50 record per authored placement from native graph templates."""
    _align(out, 4); base = len(out); out.extend(b'\0' * (len(templates) * 12))
    substarts = []
    for t in templates:
        substarts.append(len(out)); out.extend(b'\0' * (int(t['piece_count']) * 8))
    edge_count = 0
    for i, t in enumerate(templates):
        if len(t['rows']) != int(t['piece_count']):
            raise ValueError('T50 row count/template piece count mismatch')
        sb = substarts[i]
        for j, edges in enumerate(t['rows']):
            sr = sb + j * 8; ep = len(out)
            struct.pack_into('<Ii', out, sr, len(edges), ep - sr)
            for e in edges:
                dst = int(e['destination'])
                if not 0 <= dst < int(t['piece_count']):
                    raise ValueError('T50 edge destination OOB')
                out.extend(struct.pack('<II', int(e['distance_bits']), dst)); edge_count += 1
    strpos = [_append_u16z(out, str(i)) for i in range(len(templates))]
    _align(out, 4)
    for i, t in enumerate(templates):
        ro = base + i * 12
        struct.pack_into('<iiI', out, ro, strpos[i] - ro, substarts[i] - ro, int(t['piece_count']))
    return base, len(templates), {'outer': len(templates), 'edges': edge_count,
                                  'template_sha256': [t['template_sha256'] for t in templates]}



def extract_placement_profile(mapb: bytes, mapo: bytes, *, t2_index: int) -> dict:
    """Extract one concrete native placement; do not assert all siblings are identical."""
    ms = _mapo_shape(mapo)
    t1o,t1c,t2o,t2c,t1s,t2s = _mapb_shape(mapb)
    if ms['object_count'] != t2c or not 0 <= t2_index < t2c:
        raise ValueError('MAPB/MAPO T2 mismatch or placement OOB')
    row=t2o+t2_index*t2s
    addr=row+_i32(mapb,row)
    if not (t1o <= addr < t1o+t1c*t1s and (addr-t1o)%t1s==0):
        raise ValueError('T2 parent is not a valid native T1')
    ti=(addr-t1o)//t1s
    t1=_t1_profile(mapb,ti)
    raw,th=_normalized_t2(mapb,t2_index)
    gp=parse_p58_groups(mapo)
    slots,sph=_slot_pattern(mapo,t2_index,gp)
    t50=parse_t50_template(mapo,t2_index)
    expected=sum(len(gp[s['collision_group'].casefold()]['pieces'])
                 for s in slots if s['collision_group'])
    if t50['piece_count']!=expected:
        raise ValueError(f'T2[{t2_index}] T50 {t50["piece_count"]} != native p58 pieces {expected}')
    groups=[]
    for slot in slots:
        g=slot['collision_group']
        if g and g.casefold() not in {x.casefold() for x in groups}:
            groups.append(g)
    selected=[gp[g.casefold()] for g in groups]
    semantic={'t1':t1['template_sha256'],'t2':th,'slot_pattern':sph,
              'p58':[x['template_sha256'] for x in selected],
              't50':t50['template_sha256']}
    return {
        'schema':'EDF6_NATIVE_PROP_PROFILE_V2',
        'source_t1_index':ti,'source_t2_indices':[t2_index],
        'source_placement_count':1,
        't1':t1,
        't2':{'representative_source_index':t2_index,
              'raw_row_b64':base64.b64encode(raw).decode('ascii'),
              'raw_row_sha256':_sha(raw),'template_sha256':th,'repeat_count':1},
        'slots':slots,'slot_pattern_sha256':sph,
        'p58_groups':selected,'t50':t50,
        'profile_template_sha256':_canon_hash(semantic),
        'proof':{'per_t2_exact_native_variant':True,
                 'does_not_claim_all_T1_siblings_identical':True,
                 't50_p58_piece_count_equal':True}
    }
