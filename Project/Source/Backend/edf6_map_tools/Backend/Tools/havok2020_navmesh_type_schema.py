"""Compile a neutral symbolic Havok-2020 TYPE schema into a tagfile TYPE branch.

The schema is an independently represented format specification. It contains
reflection metadata (type names, field names, numeric format/offset metadata),
not copied native TYPE bytes and not SDK source.

Pinned compatibility ABI (runtime-positive, 2026-08-23):
``TST1 / TNA1 / FST1 / TBDY / TPAD``.  Do not reintroduce the legacy
``TPTR / TSTR / TNAM / FSTR / THSH / TPAD`` envelope.

JSON shape (IDs are the 1-based order in ``types``)::

    {
      "schema_name": "EDF6_NAVMESH_HAVOK_2020_SCHEMA",
      "types": [
        {
          "name": "SomeType",
          "parent": null,
          "optbits": 41,
          "format": 7,
          "size": 16,
          "align": 4,
          "fields": [
            {"name": "field", "flags": 0, "offset": 0, "type": "hkInt32"}
          ],
          "hash": 0
        }
      ]
    }

``optbits`` may be omitted; when omitted it is derived from the supplied
properties. Parent identity is always serialized and is not part of optbits.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Dict, Iterable, Tuple

import sys
_RUNTIME = Path(__file__).resolve().parents[1] / "Backends" / "full_map_v3" / "CompilerRuntime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))
from hkvle import vle_write

OPT_FORMAT = 0x01
OPT_SUBTYPE = 0x02
OPT_VERSION = 0x04
OPT_SIZE_ALIGN = 0x08
OPT_FLAGS = 0x10
OPT_DECLS = 0x20
OPT_INTERFACES = 0x40
OPT_ATTRIBUTE_STRING = 0x80
OPT_MUTABLE = 0x100
DECL_ALIGN_FLAG = 0x80


def _pad4(content: bytes) -> bytes:
    return content + b'\0' * ((-len(content)) % 4)


def _section(sig: bytes, content: bytes, *, leaf: bool) -> bytes:
    if len(sig) != 4:
        raise ValueError('section signature must be four bytes')
    content = _pad4(content)
    size = 8 + len(content)
    packed = size | (0x40000000 if leaf else 0)
    return struct.pack('>I', packed) + sig + content


def _derive_optbits(t: dict) -> int:
    bits = 0
    if 'format' in t:
        bits |= OPT_FORMAT
    if t.get('subtype') is not None:
        bits |= OPT_SUBTYPE
    if 'version' in t:
        bits |= OPT_VERSION
    if 'size' in t or 'align' in t:
        if 'size' not in t or 'align' not in t:
            raise ValueError(f"{t.get('name')}: size and align must be supplied together")
        bits |= OPT_SIZE_ALIGN
    if 'flags' in t:
        bits |= OPT_FLAGS
    if t.get('fields') or t.get('num_properties'):
        bits |= OPT_DECLS
    if t.get('interfaces'):
        bits |= OPT_INTERFACES
    if 'attribute_string_id' in t:
        bits |= OPT_ATTRIBUTE_STRING
    if t.get('mutable'):
        bits |= OPT_MUTABLE
    return bits


def _build_string_table(values: Iterable[str]) -> Tuple[list, Dict[str, int], bytes]:
    ordered = []
    seen = set()
    for value in values:
        value = str(value)
        if value not in seen:
            seen.add(value)
            ordered.append(value)
    index = {s: i for i, s in enumerate(ordered)}
    raw = ('\0'.join(ordered) + '\0').encode('utf-8') if ordered else b'\0'
    return ordered, index, raw


def compile_schema(schema: dict):
    types = list(schema.get('types') or [])
    if not types:
        raise ValueError('schema contains no types')

    names = [t.get('name') for t in types]
    if any(not n for n in names):
        raise ValueError('every type needs a non-empty name')
    keys = [t.get('key', t.get('name')) for t in types]
    if any(not k for k in keys) or len(set(keys)) != len(keys):
        raise ValueError('every type needs a unique symbolic key')
    type_id = {key: i + 1 for i, key in enumerate(keys)}
    name_to_keys = {}
    for key, name in zip(keys, names):
        name_to_keys.setdefault(name, []).append(key)

    def resolve_type_ref(ref):
        if ref is None:
            return 0
        if ref in type_id:
            return type_id[ref]
        matches = name_to_keys.get(ref, [])
        if len(matches) == 1:
            return type_id[matches[0]]
        if not matches:
            raise ValueError(f'unknown type reference {ref!r}')
        raise ValueError(f'ambiguous type reference {ref!r}; use symbolic key')

    type_string_values = []
    field_string_values = []
    for t in types:
        type_string_values.append(t['name'])
        for tpl in t.get('templates') or []:
            type_string_values.append(tpl['name'])
        for f in t.get('fields') or []:
            field_string_values.append(f['name'])

    _, tstr_index, tstr_raw = _build_string_table(type_string_values)
    _, fstr_index, fstr_raw = _build_string_table(field_string_values)

    # EDF6/Havok-2020 uses the modern TYPE wire family.  The older retained
    # symbolic writer emitted a legacy-compatible TPTR/TSTR/TNAM/FSTR/THSH
    # envelope which our permissive parser accepted but EDF6 runtime did not.
    # Runtime-positive compatibility requires TST1/TNA1/FST1/TBDY/TPAD and no
    # synthetic TPTR or THSH section.
    tstr = _section(b'TST1', tstr_raw, leaf=True)

    tnam_body = bytearray(vle_write(len(types) + 1))
    for t in types:
        tnam_body += vle_write(tstr_index[t['name']])
        templates = t.get('templates') or []
        tnam_body += vle_write(len(templates))
        for tpl in templates:
            tnam_body += vle_write(tstr_index[tpl['name']])
            if tpl.get('kind', 'int') == 'type':
                ref = tpl.get('value')
                try:
                    val = resolve_type_ref(ref)
                except ValueError as e:
                    raise ValueError(f"{t['name']}: {e}") from e
            else:
                val = int(tpl.get('value', 0))
            tnam_body += vle_write(val)
    tnam = _section(b'TNA1', bytes(tnam_body), leaf=True)
    fstr = _section(b'FST1', fstr_raw, leaf=True)

    tbody = bytearray()
    for i, t in enumerate(types, start=1):
        parent = t.get('parent')
        parent_id = resolve_type_ref(parent) if parent else 0
        optbits = int(t['optbits']) if 'optbits' in t else _derive_optbits(t)

        # Havok-2020 modern TYPE wire omits empty root-only bodies.  The stale
        # writer serialized them as three packed zero-option values
        # (typeId,parent=0,optbits=0), making TBDY 16 bytes larger after section
        # padding for the current 89-type schema.  Omitting exactly these empty
        # records reproduces the independently generated/runtime-positive wire.
        if parent_id == 0 and optbits == 0:
            continue

        tbody += vle_write(i)
        tbody += vle_write(parent_id)
        tbody += vle_write(optbits)
        if optbits & OPT_FORMAT:
            tbody += vle_write(int(t.get('format', 0)))
        if optbits & OPT_SUBTYPE:
            subtype = t.get('subtype')
            try:
                tbody += vle_write(resolve_type_ref(subtype))
            except ValueError as e:
                raise ValueError(f"{t['name']}: {e}") from e
        if optbits & OPT_VERSION:
            tbody += vle_write(int(t.get('version', 0)))
        if optbits & OPT_SIZE_ALIGN:
            tbody += vle_write(int(t.get('size', 0)))
            align = int(t.get('align', 0))
            req_align = int(t.get('req_align_encoded', 0))
            if align < 0 or align > 0xFFF or req_align < 0 or req_align > 0xF:
                raise ValueError(f"{t.get('name')}: invalid SIZE_ALIGN metadata")
            tbody += vle_write(align | (req_align << 12))
        if optbits & OPT_FLAGS:
            tbody += vle_write(int(t.get('flags', 0)))
        if optbits & OPT_DECLS:
            fields = t.get('fields') or []
            num_props = int(t.get('num_properties', 0))
            tbody += vle_write(len(fields) | (num_props << 16))
            for f in fields:
                try:
                    field_tid = resolve_type_ref(f['type'])
                except ValueError as e:
                    raise ValueError(f"{t['name']}.{f['name']}: {e}") from e
                tbody += vle_write(fstr_index[f['name']])
                flags = int(f.get('flags', 0))
                tbody += vle_write(flags)
                if flags & DECL_ALIGN_FLAG:
                    tbody += vle_write(int(f.get('align_req', 0)))
                tbody += vle_write(int(f.get('offset', 0)))
                tbody += vle_write(field_tid)
        if optbits & OPT_INTERFACES:
            interfaces = t.get('interfaces') or []
            tbody += vle_write(len(interfaces))
            for iface in interfaces:
                name = iface['type']
                try:
                    tbody += vle_write(resolve_type_ref(name))
                except ValueError as e:
                    raise ValueError(f"{t['name']}: {e}") from e
                tbody += vle_write(int(iface.get('offset', 0)))
        if optbits & OPT_ATTRIBUTE_STRING:
            tbody += vle_write(int(t.get('attribute_string_id', 0)))
        # OPT_MUTABLE is a flag only.
    tbody += b'\0'  # readType loop terminator / padding sentinel
    tbdy = _section(b'TBDY', bytes(tbody), leaf=True)

    # THSH is not part of the EDF6 modern wire family used by the runtime-
    # accepted NAVMESH profile.  Hash metadata remains in the neutral JSON for
    # research/fingerprinting but is intentionally not serialized here.
    tpad = _section(b'TPAD', b'', leaf=True)

    branch = _section(b'TYPE', tstr + tnam + fstr + tbdy + tpad, leaf=False)
    lookup = dict(type_id)
    for name, ks in name_to_keys.items():
        if len(ks) == 1:
            lookup[name] = type_id[ks[0]]
    return branch, lookup


def load_schema(path):
    path = Path(path)
    schema = json.loads(path.read_text(encoding='utf-8'))
    branch, type_id = compile_schema(schema)
    return schema, branch, type_id


def schema_effective_alignments(schema: dict):
    """Return effective alignment by unique symbolic key and unambiguous name."""
    types = list(schema.get('types') or [])
    by_key = {t.get('key', t.get('name')): t for t in types}
    name_keys = {}
    for t in types:
        k=t.get('key', t.get('name')); name_keys.setdefault(t['name'], []).append(k)
    cache={}
    def resolve_ref(ref):
        if ref is None: return None
        if ref in by_key: return ref
        ks=name_keys.get(ref, [])
        return ks[0] if len(ks)==1 else None
    def eff(k, stack=()):
        if k in cache: return cache[k]
        if k in stack: return 1
        t=by_key[k]
        own=int(t.get('align',0) or 0)
        if own>0: a=own
        else:
            pk=resolve_ref(t.get('parent'))
            a=eff(pk, stack+(k,)) if pk else 1
        cache[k]=max(1,a); return cache[k]
    out={k:eff(k) for k in by_key}
    for name,ks in name_keys.items():
        if len(ks)==1: out[name]=out[ks[0]]
    return out
