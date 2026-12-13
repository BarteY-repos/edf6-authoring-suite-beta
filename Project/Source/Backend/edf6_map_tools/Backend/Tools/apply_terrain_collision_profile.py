#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve()
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))

from Backends.common.terrain_collision_profile import (  # noqa: E402
    TerrainCollisionProfileError,
    apply_project_t1_profile_to_mac,
)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Apply EDF6 Map Tools mapper-semantic terrain/static T1 collision profiles"
    )
    ap.add_argument("project_json", type=Path)
    ap.add_argument("input_mac", type=Path)
    ap.add_argument("output_mac", type=Path)
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()

    try:
        project = json.loads(args.project_json.read_text(encoding="utf-8-sig"))
        src = args.input_mac.read_bytes()
        out, patches = apply_project_t1_profile_to_mac(src, project)
        args.output_mac.parent.mkdir(parents=True, exist_ok=True)
        args.output_mac.write_bytes(out)
        report = {
            "schema": "EDF6_MAP_TOOLS_TERRAIN_COLLISION_PROFILE_APPLY_V1",
            "input_mac": str(args.input_mac),
            "output_mac": str(args.output_mac),
            "changed_t1_rows": [
                {
                    "identity": p.identity,
                    "index": p.index,
                    "mapb_offset": p.mapb_offset,
                    "old_class": p.old_class,
                    "new_class": p.new_class,
                }
                for p in patches
            ],
            "status": "PASS",
        }
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"PASS: wrote {args.output_mac}; changed T1 rows={len(patches)}")
        for p in patches:
            print(
                f"  T1[{p.index}] {p.identity}: class {p.old_class} -> {p.new_class} "
                f"(MAPB+0x{p.mapb_offset:X})"
            )
        return 0
    except (OSError, json.JSONDecodeError, TerrainCollisionProfileError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
