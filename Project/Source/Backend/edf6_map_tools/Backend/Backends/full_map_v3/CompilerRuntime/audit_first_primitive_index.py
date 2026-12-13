#!/usr/bin/env python3
"""Audit hkcdStaticMeshTree::Section.firstPrimitiveIndex prefix semantics.

This is an independently written structural validator. It reads the serialized
Section records and checks that firstPrimitiveIndex is the prefix sum of the
preceding numPrimitives values within each Section array.
"""
from __future__ import annotations
import argparse, json, struct, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# At project runtime these imports live beside the canonical MAD tools. For the
# standalone diagnostic copy, allow explicit --module-dir additions.

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('mad', type=Path)
    ap.add_argument('--module-dir', action='append', default=[])
    ap.add_argument('--json', dest='json_path', type=Path)
    args = ap.parse_args()
    for d in reversed(args.module_dir):
        sys.path.insert(0, d)
    from havok2020_serializer import load_mad_payload
    from tagreader2015 import TagReader

    payload = load_mad_payload(args.mad)
    r = TagReader(payload)
    arrays = sections = mismatches = 0
    examples = []
    for item_index, it in enumerate(r.items):
        if not (it.typ and it.typ.name == 'hkcdStaticMeshTree::Section'):
            continue
        arrays += 1
        cursor = 0
        base = r.dataStart + it.offset
        for section_index in range(it.count):
            sections += 1
            rec = base + section_index * 96
            first = struct.unpack_from('<I', payload, rec + 80)[0]
            nprim = payload[rec + 89]
            if first != cursor:
                mismatches += 1
                if len(examples) < 16:
                    examples.append({
                        'item': item_index,
                        'section': section_index,
                        'serialized': first,
                        'expected': cursor,
                        'numPrimitives': nprim,
                    })
            cursor += nprim
    report = {
        'file': str(args.mad),
        'section_arrays': arrays,
        'sections': sections,
        'mismatches': mismatches,
        'pass': mismatches == 0,
        'examples': examples,
    }
    text = json.dumps(report, indent=2)
    print(text)
    if args.json_path:
        args.json_path.write_text(text + '\n', encoding='utf-8')
    return 0 if mismatches == 0 else 1

if __name__ == '__main__':
    raise SystemExit(main())
