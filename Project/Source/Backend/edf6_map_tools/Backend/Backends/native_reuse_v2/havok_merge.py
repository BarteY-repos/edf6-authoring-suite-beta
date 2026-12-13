from __future__ import annotations

from dataclasses import dataclass
import hashlib
import struct
from typing import Iterable

from map_author_compiler import sem_type, subtype_of, typ_size
from tagreader2015 import (
    KIND_ARRAY, KIND_BOOL, KIND_FLOAT, KIND_INT, KIND_OPAQUE, KIND_POINTER,
    KIND_RECORD, KIND_STRING, KIND_VOID,
)

_REF_KINDS = (KIND_STRING, KIND_POINTER)
_SCALAR_KINDS = (KIND_VOID, KIND_BOOL, KIND_INT, KIND_FLOAT, None)


def type_identity(t) -> tuple:
    """Stable structural identity used to map source TYPE ids into an authored TYPE table."""
    st = sem_type(t)
    sub = subtype_of(st)
    members = tuple(
        (
            m.name,
            int(m.byteOffset),
            getattr(m.typ, 'name', None),
            int(typ_size(m.typ)),
            getattr(sem_type(m.typ), 'kind', None),
            getattr(sem_type(m.typ), 'format', None),
            getattr(subtype_of(sem_type(m.typ)), 'name', None) if subtype_of(sem_type(m.typ)) else None,
        )
        for m in getattr(t, 'allMembers', ())
    )
    return (
        getattr(t, 'name', None),
        int(typ_size(t)),
        getattr(st, 'kind', None),
        getattr(st, 'format', None),
        getattr(sub, 'name', None) if sub else None,
        int(typ_size(sub)) if sub else 0,
        members,
    )


def build_type_map(source_reader, target_reader, source_type_ids: Iterable[int] | None = None) -> dict[int, int]:
    ids = set(source_type_ids) if source_type_ids is not None else {
        (it.typeId if hasattr(it, 'typeId') else None) for it in source_reader.items[1:] if it.typ
    }
    ids.discard(None)
    target = {}
    for i, t in enumerate(target_reader.types):
        if not t:
            continue
        target.setdefault(type_identity(t), []).append(i)
    out = {}
    for sid in sorted(ids):
        st = source_reader.types[sid]
        key = type_identity(st)
        hits = target.get(key, [])
        if len(hits) != 1:
            raise ValueError(f'no unique authored TYPE mapping for source type {sid} {getattr(st,"name",None)!r}: {hits}')
        out[sid] = hits[0]
    return out


def iter_record_refs(raw: bytes | bytearray, typ, base: int = 0):
    st = sem_type(typ)
    kind = getattr(st, 'kind', None)
    if kind in _SCALAR_KINDS:
        return
    if kind == KIND_OPAQUE:
        raise ValueError(f'opaque reference scan for {getattr(typ,"name",None)}')
    if kind in _REF_KINDS:
        yield base, struct.unpack_from('<I', raw, base)[0]
        return
    if kind == KIND_ARRAY:
        fixed = int(getattr(st, 'format', 0)) >> 8
        sub = subtype_of(st)
        if fixed:
            size = typ_size(sub)
            if not sub or not size:
                raise ValueError(f'bad fixed array type {getattr(typ,"name",None)}')
            for i in range(fixed):
                yield from iter_record_refs(raw, sub, base + i * size)
        else:
            yield base, struct.unpack_from('<I', raw, base)[0]
        return
    if kind == KIND_RECORD:
        for m in typ.allMembers:
            yield from iter_record_refs(raw, m.typ, base + m.byteOffset)
        return
    raise ValueError((kind, getattr(typ, 'name', None)))


def remap_record_refs(raw: bytearray, typ, mapping: dict[int, int], base: int = 0) -> None:
    for off, old in iter_record_refs(raw, typ, base):
        if not old:
            continue
        if old not in mapping:
            raise ValueError(f'missing imported ITEM mapping {old} for {getattr(typ,"name",None)}')
        struct.pack_into('<I', raw, off, mapping[old])


def _item_raw(reader, idx: int) -> bytes:
    it = reader.items[idx]
    size = typ_size(it.typ) * it.count
    return bytes(reader.d[reader.dataStart + it.offset: reader.dataStart + it.offset + size])


def canonical_record(reader, typ, raw: bytes, base: int = 0, _item_stack: tuple[int, ...] = ()) -> bytes:
    st = sem_type(typ)
    kind = getattr(st, 'kind', None)
    name = (getattr(typ, 'name', '') or '').encode('utf-8')
    head = b'T' + len(name).to_bytes(2, 'little') + name + int(typ_size(typ)).to_bytes(4, 'little')
    if kind in _SCALAR_KINDS or kind == KIND_OPAQUE:
        return head + b'V' + bytes(raw[base:base + typ_size(typ)])
    if kind in _REF_KINDS:
        idx = struct.unpack_from('<I', raw, base)[0]
        return head + b'R' + (b'0' if idx == 0 else canonical_item(reader, idx, _item_stack))
    if kind == KIND_ARRAY:
        fixed = int(getattr(st, 'format', 0)) >> 8
        sub = subtype_of(st)
        if fixed:
            size = typ_size(sub)
            return head + b'F' + b''.join(canonical_record(reader, sub, raw, base + i * size, _item_stack) for i in range(fixed))
        idx = struct.unpack_from('<I', raw, base)[0]
        return head + b'A' + (b'0' if idx == 0 else canonical_item(reader, idx, _item_stack))
    if kind == KIND_RECORD:
        out = bytearray(head + b'S')
        for m in typ.allMembers:
            mn = m.name.encode('utf-8')
            out += len(mn).to_bytes(2, 'little') + mn + int(m.byteOffset).to_bytes(4, 'little')
            out += canonical_record(reader, m.typ, raw, base + m.byteOffset, _item_stack)
        return bytes(out)
    raise ValueError((kind, getattr(typ, 'name', None)))


def canonical_item(reader, idx: int, _stack: tuple[int, ...] = ()) -> bytes:
    if idx in _stack:
        raise ValueError(f'cyclic ITEM graph while hashing {idx}: {_stack}')
    it = reader.items[idx]
    if not it.typ:
        raise ValueError(f'ITEM {idx} has no type')
    raw = _item_raw(reader, idx)
    es = typ_size(it.typ)
    out = bytearray(b'I' + int(it.count).to_bytes(4, 'little'))
    for n in range(it.count):
        out += canonical_record(reader, it.typ, raw, n * es, _stack + (idx,))
    return bytes(out)


def canonical_record_hash(reader, typ, raw: bytes) -> str:
    return hashlib.sha256(canonical_record(reader, typ, raw)).hexdigest()


def canonical_item_hash(reader, idx: int) -> str:
    return hashlib.sha256(canonical_item(reader, idx)).hexdigest()


@dataclass
class MutableMad:
    reader: object
    parts: dict
    data: bytearray
    items: list[tuple[int, int, int]]

    @classmethod
    def from_payload(cls, reader, parts):
        items = [struct.unpack_from('<3I', parts['item_table'], i * 12) for i in range(len(reader.items))]
        return cls(reader, parts, bytearray(parts['data_content']), items)

    def append_item(self, *, type_id: int, count: int, raw: bytes, source_flag: int | None = None,
                    alignment_mod16: int = 0) -> int:
        while len(self.data) % 16 != alignment_mod16 % 16:
            self.data.append(0)
        off = len(self.data)
        self.data += raw
        high = (int(source_flag) & 0xFF000000) if source_flag is not None else 0
        idx = len(self.items)
        self.items.append((high | (int(type_id) & 0xFFFFFF), off, int(count)))
        return idx


class ItemGraphImporter:
    """Import an ITEM closure from native data into an authored MutableMad.

    Compatibility is determined by structural TYPE identity. No asset names are
    consulted. Existing target ITEMs are not modified.
    """
    def __init__(self, source_reader, source_parts, target_reader, target: MutableMad):
        self.sr = source_reader
        self.sp = source_parts
        self.tr = target_reader
        self.target = target
        self.mapping: dict[int, int] = {}
        self._type_map_cache: dict[int, int] = {}

    def _source_type_id(self, idx: int) -> int:
        return struct.unpack_from('<I', self.sp['item_table'], idx * 12)[0] & 0xFFFFFF

    def _target_type_id(self, idx: int) -> int:
        sid = self._source_type_id(idx)
        if sid not in self._type_map_cache:
            self._type_map_cache.update(build_type_map(self.sr, self.tr, [sid]))
        return self._type_map_cache[sid]

    def _refs_for_item(self, idx: int) -> set[int]:
        it = self.sr.items[idx]
        raw = _item_raw(self.sr, idx)
        es = typ_size(it.typ)
        refs = set()
        for n in range(it.count):
            refs.update(v for _, v in iter_record_refs(raw, it.typ, n * es) if v)
        return refs

    def collect(self, roots: Iterable[int]) -> list[int]:
        seen = set()
        stack = [int(x) for x in roots if int(x)]
        while stack:
            i = stack.pop()
            if i in seen:
                continue
            if not 0 < i < len(self.sr.items):
                raise ValueError(f'native ITEM ref out of range {i}')
            seen.add(i)
            stack.extend(self._refs_for_item(i) - seen)
        return sorted(seen)

    def import_closure(self, roots: Iterable[int]) -> dict[int, int]:
        closure = [i for i in self.collect(roots) if i not in self.mapping]
        if not closure:
            return dict(self.mapping)
        # Allocate stable future ITEM ids before remapping so forward refs are valid.
        start = len(self.target.items)
        for off, old in enumerate(closure):
            self.mapping[old] = start + off
        staged = []
        for old in closure:
            it = self.sr.items[old]
            raw = bytearray(_item_raw(self.sr, old))
            es = typ_size(it.typ)
            for n in range(it.count):
                remap_record_refs(raw, it.typ, self.mapping, n * es)
            flag = struct.unpack_from('<I', self.sp['item_table'], old * 12)[0]
            staged.append((old, self._target_type_id(old), it.count, bytes(raw), flag, it.offset % 16))
        # append_item ids must exactly equal the preassigned ids.
        for old, tid, count, raw, flag, mod in staged:
            got = self.target.append_item(type_id=tid, count=count, raw=raw, source_flag=flag, alignment_mod16=mod)
            if got != self.mapping[old]:
                raise AssertionError((old, got, self.mapping[old]))
        return dict(self.mapping)

    def import_record_dependencies(self, typ, raw: bytes) -> bytearray:
        roots = [v for _, v in iter_record_refs(raw, typ) if v]
        self.import_closure(roots)
        out = bytearray(raw)
        remap_record_refs(out, typ, self.mapping)
        return out
