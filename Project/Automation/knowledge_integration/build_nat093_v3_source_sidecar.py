#!/usr/bin/env python3
"""NAT-09.3 opt-in source manifest for the existing Godot native scene importer.

Reuses the K8/R82 source readers and the NAT-09.2 V3 builder/validator. This is
not an EDF6 writer, a new parser or proof of an independently verified retail
source. Output is metadata only; input MAC/MAD/RAB bytes remain untouched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

import native_cmpl_fast
from native_mapb_source_bindings import build_bindings, scan_with_existing_r82, validate_bindings


def _backend_imports() -> None:
    backend = Path(__file__).resolve().parents[2] / "Source" / "Backend" / "edf6_map_tools" / "Backend" / "Backends"
    for sub in ("native_reuse_v1", "native_reuse_v2", "full_map_v3/CompilerRuntime"):
        path = str(backend / sub)
        if path not in sys.path:
            sys.path.insert(0, path)


def build_v3_from_existing_readers(mac: Path, mad: Path, rab: Path, provenance: str,
                                   fmb_paths: list[Path] | None = None) -> dict:
    if provenance not in ("EDF6_RESEARCH_ONLY", "UNVERIFIED_USER_SUPPLIED"):
        raise ValueError("provenance must be explicit and cannot claim qualified retail")
    trio = [mac, mad, rab]
    if len({p.name.casefold() for p in trio}) != 3:
        raise ValueError("companion filenames must be unique")
    if any(not p.is_file() for p in trio):
        raise FileNotFoundError("required MAC/MAD/RAB input missing")
    if (mac.suffix.lower(), mad.suffix.lower(), rab.suffix.lower()) != (".mac", ".mad", ".rab"):
        raise ValueError("expected exactly MAC, MAD and RAB")
    if len({p.stem.casefold() for p in trio}) != 1:
        raise ValueError("MAC/MAD/RAB must belong to the same map family")
    # Existing Field/FMEP source families require their own FMB inventory.
    # Only discover siblings of the selected MAC; never scan another map.
    if fmb_paths is None:
        fmb_paths = sorted((p for p in mac.parent.iterdir()
                            if p.is_file() and p.suffix.casefold() == ".fmb" and
                            (p.stem.casefold() == mac.stem.casefold() or
                             p.stem.casefold().startswith(mac.stem.casefold() + "_"))),
                           key=lambda p: p.name.casefold())
    if any(p.suffix.casefold() != ".fmb" or not p.is_file() for p in fmb_paths):
        raise ValueError("explicit FMB companions must be existing .FMB files")
    inputs = trio + fmb_paths
    if len({p.name.casefold() for p in inputs}) != len(inputs):
        raise ValueError("ambiguous duplicate companion filenames")
    _backend_imports()
    from installation_index import (scan_map_mac_bytes, scan_native_map_source_graph_bytes,
                                    scan_rab_entry_names_bytes)

    data = {p.name: p.read_bytes() for p in inputs}
    resources = {p.name: {"bytes": len(data[p.name]),
                          "sha256": hashlib.sha256(data[p.name]).hexdigest()} for p in inputs}
    receipt = {
        "schema": "EDF6_NAT09_COMPILED_ONLY_FIXTURE_V1",
        "status": "INPUT_INVENTORY_PASS_NOT_IMPORT_QUALIFICATION",
        "resources": resources,
        "provenance": {"mode": provenance},
    }
    mapo = scan_with_existing_r82(
        data[mac.name], mac.name,
        lambda payload, name: scan_map_mac_bytes(payload, name, include_placement_links=True),
    )
    rab_report = scan_rab_entry_names_bytes(data[rab.name], rab.name)
    # Every model of the map is decompressed here: the same bytes, about twice as fast.
    with native_cmpl_fast.in_backend():
        graph = scan_native_map_source_graph_bytes(
            data[mac.name], data[mad.name], data[rab.name], "MAP/" + mac.name
        )
    doc = build_bindings(
        data[mac.name], mac.name, receipt, mapo, True, rab_report, graph
    )
    return validate_bindings(doc, data[mac.name], receipt, mapo, rab_report, graph)


# Evidence the binding checks use while they run; no reader of the sidecar uses it, and it is about 85 % of the
# file on large cities (a 100 MB JSON that the editor has to parse on Edit Map and on every Build Map Copy).
_SIDECAR_OMITS = ("collision_group_evidence", "mdb_material_reference_evidence", "rab_mdb_references",
                  "model_slot_reference_candidates", "t50_slot_piece_ranges")


def slim_sidecar(doc: dict) -> dict:
    if "bindings" not in doc:
        return doc
    return {**doc, "bindings": [{k: v for k, v in row.items() if k not in _SIDECAR_OMITS} for row in doc["bindings"]]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mac", required=True, type=Path)
    parser.add_argument("--mad", required=True, type=Path)
    parser.add_argument("--rab", required=True, type=Path)
    parser.add_argument("--fmb", action="append", default=None, type=Path,
                        help="Explicit FMB companion; repeat for each Field asset. Defaults to same-folder family .FMB inventory")
    parser.add_argument("--output", required=True, type=Path,
                        help="New sidecar file; existing files are never overwritten")
    parser.add_argument("--provenance", choices=("EDF6_RESEARCH_ONLY", "UNVERIFIED_USER_SUPPLIED"),
                        required=True)
    args = parser.parse_args(argv)
    output = args.output
    if output.suffix.lower() != ".json" or not output.parent.is_dir():
        parser.error("output must be a .json inside an existing directory")
    if output.exists():
        raise FileExistsError(f"refusing to overwrite existing binding sidecar: {output}")
    doc = build_v3_from_existing_readers(args.mac, args.mad, args.rab, args.provenance, args.fmb)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        # Large MOSB collision graphs can exceed 50 MiB pretty-printed.
        # Compact JSON is still inspectable and preserves the V3 schema exactly.
        json.dump(slim_sidecar(doc), stream, ensure_ascii=False, separators=(",", ":"))
        stream.write("\n")
    print(json.dumps({
        "status": "V3_SOURCE_GRAPH_BOUND_SCENE_IMPORT_UNTESTED",
        "output": str(output),
        "bindings": doc["binding_count"],
        "source_sha256": doc["source"]["mac_sha256"],
        "binary_source_snapshot_embedded": doc["binary_source_snapshot_embedded"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
