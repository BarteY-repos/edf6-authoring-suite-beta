"""Minimal Havok-2020 tagfile serializer primitives.

This version keeps the historical API for compatibility, but adds explicit
object/array ITEM allocation so callers do not accidentally encode singleton
arrays as PTR items or singleton objects as VARN items.

No native EDF6 map, SDK source, or runtime template is embedded here.
"""
from __future__ import annotations
import struct
from pathlib import Path

ITEM_PTR = 0x10000000
ITEM_VARN = 0x20000000


class Ser:
    def __init__(self, type_by_name, template_data=b'', template_items=(), placement_offsets=None, type_overrides=None, type_alignments=None):
        self.types = type_by_name
        self.type_overrides = type_overrides or {}
        self.type_alignments = type_alignments or {}
        self.bf = template_data
        self.bf_items = list(template_items or ())
        self.data = bytearray()
        self.items = [(0, 0, 0)]
        self.obj_off = {}
        self.placement_offsets = placement_offsets or {}
        self._placed_ranges = []
        self._string_items = {}

    def align(self, n=16):
        if self.placement_offsets:
            return
        while len(self.data) % n:
            self.data.append(0)

    def _write_data(self, off, data):
        end = off + len(data)
        for oo, oe in self._placed_ranges:
            if off < oe and oo < end:
                raise ValueError(f'explicit DATA placement overlap: {off}:{end} with {oo}:{oe}')
        if len(self.data) < end:
            self.data.extend(b'\0' * (end - len(self.data)))
        self.data[off:end] = data
        self._placed_ranges.append((off, end))

    def _type_id(self, type_name):
        # Do not use dict.get(..., self.types[type_name]); the default expression
        # is evaluated eagerly and breaks pseudo/override-only types.
        if type_name in self.type_overrides:
            return self.type_overrides[type_name]
        return self.types[type_name]

    def _append_item(self, type_name, count, raw, item_kind, align_object=False, alignment=None):
        if item_kind not in ('PTR', 'VARN'):
            raise ValueError(f'unsupported item_kind={item_kind!r}')
        tid = self._type_id(type_name)
        idx = len(self.items)
        raw = bytes(raw)
        if self.placement_offsets and idx in self.placement_offsets:
            off = self.placement_offsets[idx]
            self._write_data(off, raw)
        else:
            type_alignment=int(self.type_alignments.get(type_name,1) or 1)
            if alignment is None:
                alignment = max(16,type_alignment) if align_object else type_alignment
            else:
                # A caller may request stronger alignment, never weaker than the
                # reflected physical requirement.
                alignment=max(int(alignment),type_alignment)
            if alignment > 1:
                self.align(alignment)
            off = len(self.data)
            self.data += raw
        packed = ITEM_PTR if item_kind == 'PTR' else ITEM_VARN
        self.items.append((packed | tid, off, count))
        self.obj_off[idx] = off
        return idx

    def allocate_object(self, type_name, data=None, *, count=1):
        """Allocate object storage explicitly as PTR-kind.

        Count is normally 1. This function exists so object identity and ITEM
        kind are not inferred from count.
        """
        return self._append_item(type_name, count, data or b'', 'PTR', align_object=True)

    def allocate_array(self, elem_type_name, count, data, *, alignment=None):
        """Allocate array/value storage explicitly as VARN-kind.

        Empty hkArray members should normally be encoded as a null item reference
        and therefore should not call this function with count=0.
        """
        if count <= 0:
            raise ValueError('allocate_array requires count > 0; use null item ref for empty arrays')
        return self._append_item(elem_type_name, count, data, 'VARN', align_object=False, alignment=alignment)

    # Historical compatibility wrappers. New source-only code should prefer
    # allocate_object/allocate_array.
    def obj(self, type_name, count=1, data=None, varn=False):
        return self._append_item(type_name, count, data or b'', 'VARN' if varn or count != 1 else 'PTR', align_object=True)

    def arr(self, elem_type_name, count, data, *, varn=None):
        if count == 0:
            # Legacy behavior retained only when explicitly requested via arr().
            # New code should use a null field reference instead.
            kind = 'VARN' if varn is not False else 'PTR'
            return self._append_item(elem_type_name, 0, data, kind, align_object=False)
        if varn is True:
            kind = 'VARN'
        elif varn is False:
            kind = 'PTR'
        else:
            kind = 'PTR' if count == 1 else 'VARN'
        return self._append_item(elem_type_name, count, data, kind, align_object=False)

    def str_item(self, s):
        s = str(s)
        cached = self._string_items.get(s)
        if cached:
            return cached
        raw = s.encode('utf-8') + b'\0'
        item = self.allocate_array('char', len(raw), raw)
        self._string_items[s] = item
        return item

    def patch(self, item_idx, rel, value):
        struct.pack_into('<I', self.data, self.obj_off[item_idx] + rel, value)

    def overwrite(self, item_idx, rel, b):
        off = self.obj_off[item_idx] + rel
        self.data[off:off + len(b)] = b

    def bf_raw(self, item_index, size):
        if not self.bf_items:
            raise ValueError('template item access requested without explicit template items')
        it = self.bf_items[item_index]
        data_start = getattr(it, '_reader_data_start', 0x20)
        return self.bf[data_start + it.offset:data_start + it.offset + size]


def build_payload2(data_bytes, type_bytes, items):
    item_tbl = b''.join(struct.pack('<3I', *t) for t in items)
    indx = struct.pack('>I', 8 + 8 + len(item_tbl)) + b'INDX' + struct.pack('>I', 0x40000000 | (8 + len(item_tbl))) + b'ITEM' + item_tbl
    data_scope = struct.pack('>I', 0x40000000 | (8 + len(data_bytes))) + b'DATA' + data_bytes
    body = data_scope + type_bytes + indx
    payload = bytearray(struct.pack('>I', 0) + b'TAG0' + struct.pack('<I', 0x10000040) + b'SDKV20200100' + body)
    struct.pack_into('>I', payload, 0, len(payload))
    return bytes(payload)


def build_marc(payload: bytes, entry_name='collision.hkt') -> bytes:
    name_utf16 = entry_name.encode('utf-16-le') + b'\0\0'
    base = 0x24 + len(payload)
    pad = (-base) % 16
    name_off = base + pad
    entry_off = name_off + len(name_utf16) + 4
    hdr = bytearray(0x24)
    struct.pack_into('<I', hdr, 0, 0x4352414D)
    struct.pack_into('<I', hdr, 4, 5)
    struct.pack_into('<I', hdr, 8, 0x24)
    struct.pack_into('<I', hdr, 0x0C, len(payload) + pad)
    struct.pack_into('<I', hdr, 0x10, len(payload))
    struct.pack_into('<I', hdr, 0x14, entry_off - 0x14)
    struct.pack_into('<I', hdr, 0x18, 1)
    struct.pack_into('<I', hdr, 0x1C, name_off)
    struct.pack_into('<I', hdr, 0x20, len(entry_name) + 1)
    out = bytearray(hdr) + payload + b'\0' * pad + name_utf16 + b'\0\0\0\0'
    out += struct.pack('<6i', -(len(name_utf16) + 4), 0x24, len(payload), 0, 0, 0)
    return bytes(out)


def parse_marc_entries(data: bytes):
    """Return MARC entries as dictionaries using the archive entry table.

    Entry addresses are absolute file offsets.  Name offsets are signed and
    relative to the corresponding 24-byte table record.
    """
    if len(data) < 0x24 or data[:4] != b'MARC':
        raise ValueError('not a complete MARC container')
    hdr = struct.unpack_from('<9I', data, 0)
    table_off = 0x14 + hdr[5]
    count = hdr[6]
    if count > 0x100000 or table_off < 0x24 or table_off + count * 24 > len(data):
        raise ValueError('invalid MARC entry table')
    entries = []
    for i in range(count):
        rec = table_off + i * 24
        name_rel, addr, size, u1, u2, u3 = struct.unpack_from('<6i', data, rec)
        name_abs = rec + name_rel
        if name_abs < 0 or name_abs >= len(data):
            raise ValueError(f'invalid MARC name pointer for entry {i}')
        end = name_abs
        while end + 1 < len(data) and data[end:end + 2] != b'\0\0':
            end += 2
        if end + 1 >= len(data):
            raise ValueError(f'unterminated MARC UTF-16 name for entry {i}')
        name = data[name_abs:end].decode('utf-16-le', errors='strict')
        if addr < 0 or size < 0 or addr + size > len(data):
            raise ValueError(f'invalid MARC payload range for entry {i}')
        entries.append({
            'name': name, 'offset': addr, 'size': size,
            'u1': u1, 'u2': u2, 'u3': u3, 'record_offset': rec,
        })
    return entries


def load_mad_payload(path) -> bytes:
    b = Path(path).read_bytes()
    if b[:4] == b'TAG0':
        return b
    if b[:4] != b'MARC':
        raise ValueError('MAD is neither raw TAG0 nor MARC')
    entries = parse_marc_entries(b)
    preferred = next((e for e in entries if e['name'].lower() == 'collision.hkt'), None)
    if preferred is None:
        hkt = [e for e in entries if e['name'].lower().endswith('.hkt')]
        if len(hkt) == 1:
            preferred = hkt[0]
    if preferred is None:
        raise ValueError('MARC does not contain a unique collision/HKT payload')
    payload = b[preferred['offset']:preferred['offset'] + preferred['size']]
    # Sandlot/Havok tagfiles are size-prefixed: [u32 BE total_size]['TAG0']...
    # Keep the size prefix because TagReader expects the wrapper at offset 0.
    if len(payload) >= 8 and payload[4:8] == b'TAG0':
        return payload
    # Accept an already-unwrapped TAG0 block defensively by restoring the prefix.
    if payload[:4] == b'TAG0':
        wrapped = struct.pack('>I', len(payload) + 4) + payload
        return wrapped
    raise ValueError(f"MARC entry {preferred['name']!r} is not a Havok TAG0 wrapper")
