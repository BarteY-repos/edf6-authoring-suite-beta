#!/usr/bin/env python3
"""Build a bounded single-tile fresh HKT+NVMD structural pair.

This is a research bridge, not a runtime candidate.  It combines the already
separate source-owned contracts without introducing new binary semantics:

* fresh authored triangle IR -> modern HKT structural core;
* rebuilt Aabb6 cached-face static tree;
* null precomputed clearance seed (retained evidence-backed structural profile);
* bounded neutral NVMD with no active placement modifiers;
* exactly one navmesh tile; multi-tile streaming remains unresolved.

``placement_count`` is explicit because NVMD participation cannot be inferred
universally from the HKT alone.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from fresh_navmesh_hkt_core import build_structural_core, validate_roundtrip
from fresh_navmesh_ir import build_fresh_navmesh_ir, load_source_json
from fresh_navmesh_nvmd import build_no_active_modifier_nvmd, report as nvmd_report

SCHEMA = "EDF6_FRESH_NAVMESH_SINGLE_TILE_STRUCTURAL_BUNDLE_V1"


def build_bundle(source: dict, *, placement_count: int, schema_path: Path | None = None):
    ir = build_fresh_navmesh_ir(source["vertices"], source["triangles"])
    hkt, hrep = build_structural_core(ir, schema_path)
    hrt = validate_roundtrip(ir, hkt)
    nvmd = build_no_active_modifier_nvmd(placement_count=placement_count, tile_count=1)
    nrep = nvmd_report(nvmd)
    rep = {
        "schema": SCHEMA,
        "status": "OFFLINE_STRUCTURAL_PAIR_PASS__NOT_RUNTIME_CANDIDATE",
        "single_tile_only": True,
        "placement_count": placement_count,
        "hkt": {
            "bytes": len(hkt),
            "sha256": hashlib.sha256(hkt).hexdigest(),
            "roundtrip": hrt,
            "profile": hrep["status"],
        },
        "nvmd": nrep,
        "cross_file_invariants": {
            "hkt_navmesh_tiles": 1,
            "nvmd_section_d": [0],
            "tile_identity_count_match": True,
            "active_nvmd_modifiers": 0,
            "precomputed_clearance_seed": False,
        },
        "source_or_native_payload_bytes_copied": False,
        "runtime_blockers": {
            "cluster_partition_and_nontrivial_graph_costs": "UNRESOLVED",
            "agent_radius_erosion_and_step_ledge_semantics": "UNRESOLVED",
            "multi_tile_streaming": "UNRESOLVED",
            "active_nvmd_modifier_bake": "UNRESOLVED",
            "fresh_edf6_ai_runtime": "NOT_TESTED",
        },
    }
    return hkt, nvmd, rep


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source_json", type=Path)
    ap.add_argument("output_base", type=Path, help="base path; .NAVMESH.HKT/.NVMD are appended")
    ap.add_argument("--placement-count", type=int, required=True)
    ap.add_argument("--schema-json", type=Path)
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    source = load_source_json(a.source_json)
    hkt, nvmd, rep = build_bundle(source, placement_count=a.placement_count, schema_path=a.schema_json)
    hp = Path(str(a.output_base) + ".NAVMESH.HKT")
    np = Path(str(a.output_base) + ".NAVMESH.NVMD")
    hp.parent.mkdir(parents=True, exist_ok=True)
    hp.write_bytes(hkt); np.write_bytes(nvmd)
    if a.report:
        a.report.parent.mkdir(parents=True, exist_ok=True)
        a.report.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(rep, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
