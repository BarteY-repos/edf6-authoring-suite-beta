#!/usr/bin/env python3
"""Bounded fresh EDF6 NVMD builder for a no-active-placement-modifier profile.

This module does *not* attempt to solve native EDF6 modifier baking.  It reuses
the independently reconstructed NVMD 0x130 grammar and emits only the narrow
profile proven by retained source-only research:

* Section A has one uint16 entry per participating placement slot and every
  entry is ``0xFFFF`` (no placement -> Section-B modifier link).
* Section B contains the required neutral sentinel record ``{state=0,
  parameter=0.0}``.
* Section C contains the two neutral sentinel rows
  ``(FFFF,FFFF,FFFF)`` and ``(0,0,0)`` in the established canonical order.
* Section D enumerates target navmesh streaming section UIDs in NavMesh variant order; the legacy contiguous profile is ``0..tile_count-1``.

The profile is source-owned: bytes are assembled from semantic fields, never
copied from a native NVMD.  Two retained independent regressions anchor the
rule: CAVE503 minimal low/high is native-byte-exact, while the accepted
DESERT508 low compatibility file is reproduced exactly with 895 placement
slots.  This remains a structural/compatibility profile, not general native
NVMD parity and not a runtime qualification of freshly baked navmesh AI.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

from nvmd_source_only import HEADER, MAGIC, V6, parse_header, validate_layout

SCHEMA = "EDF6_FRESH_NAVMESH_NVMD_NO_ACTIVE_MODIFIERS_V1"
PROFILE = "NO_ACTIVE_PLACEMENT_MODIFIERS__STRUCTURAL_COMPATIBILITY__RUNTIME_UNQUALIFIED"
A_NO_MODIFIER = 0xFFFF
B_SENTINEL = (0, 0.0)
C_SENTINELS = ((0xFFFF, 0xFFFF, 0xFFFF), (0, 0, 0))

# Oracle hashes are evidence-only regression constants.  No native payload
# bytes are embedded or copied.
CAVE503_MINIMAL_SHA256 = "9c99e441ad3eeaa16472c63d25fc2e7a5a08c610c4d026e5741ad3fc4374d5a9"
DESERT508_LOW_ACCEPTED_SHA256 = "aea1729b240cdcca38801139da5f6c79ea5453c48abf9c58317994463ea34c8d"


def _require_int(name: str, value: int, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    return value


def build_no_active_modifier_nvmd(*, placement_count: int, tile_count: int | None = None, tile_uids: tuple[int, ...] | list[int] | None = None) -> bytes:
    """Build the bounded neutral NVMD profile from semantic counts.

    ``placement_count`` is the number of placement slots participating in this
    NVMD profile.  It is deliberately explicit: the builder does not guess it
    from MAPB because retained low/high profiles can use different placement
    rosters.  ``tile_count`` keeps the legacy contiguous profile and Section D
    is generated as ``0..N-1``.  ``tile_uids`` is the EDF6-native generalization:
    it supplies the ordered streaming section UIDs corresponding to NavMesh
    variant order.  Native EDF6 proves these identities may be non-contiguous.
    Exactly one of ``tile_count`` or ``tile_uids`` is required.

    The currently qualified profile requires at least one placement slot and
    at least one tile.  Zero-count authoring remains outside the retained
    evidence and therefore fails closed.
    """
    placement_count = _require_int("placement_count", placement_count, minimum=1)
    if (tile_count is None) == (tile_uids is None):
        raise ValueError("exactly one of tile_count or tile_uids must be supplied")
    if tile_uids is None:
        tile_count = _require_int("tile_count", tile_count, minimum=1)
        uids = tuple(range(tile_count))
    else:
        uids = tuple(_require_int("tile_uid", int(x), minimum=0) for x in tile_uids)
        if not uids:
            raise ValueError("tile_uids must contain at least one UID")
        if len(set(uids)) != len(uids):
            raise ValueError("tile_uids must be unique")
        if any(x > 0xFFFFFFFF for x in uids):
            raise ValueError("tile_uid out of uint32 range")
        tile_count = len(uids)
    if placement_count > 0xFFFF:
        # Section-A entries are uint16 indices/sentinels, while count is u32;
        # this bound is conservative until larger real profiles are qualified.
        raise ValueError("placement_count > 65535 is outside the bounded V1 profile")

    A = struct.pack("<" + "H" * placement_count, *([A_NO_MODIFIER] * placement_count))
    B = struct.pack("<If", *B_SENTINEL)
    C = b"".join(struct.pack("<3H", *row) for row in C_SENTINELS)
    D = b"".join(struct.pack("<I", i) for i in uids)

    # Header is 11 little-endian uint32s.  Keep the canonical target u3 rule
    # already established by nvmd_source_only.py: max(0, A_count - 1).
    a_off = HEADER
    b_off = a_off + len(A)
    c_off = b_off + len(B)
    d_off = c_off + len(C)
    header = [
        struct.unpack("<I", MAGIC)[0],
        V6,
        placement_count,
        max(0, placement_count - 1),
        a_off,
        1,
        b_off,
        len(C_SENTINELS),
        c_off,
        d_off,
        tile_count,
    ]
    out = struct.pack("<11I", *header) + A + B + C + D
    gate = validate_layout(out, V6)
    if not gate["pass"]:
        raise AssertionError("fresh NVMD layout invalid: " + "; ".join(gate["errors"]))
    return out


def decode_profile(data: bytes) -> dict:
    """Decode only the fields required by the bounded regression gate."""
    gate = validate_layout(data, V6)
    if not gate["pass"]:
        raise ValueError("; ".join(gate["errors"]))
    u = parse_header(data)
    A = [struct.unpack_from("<H", data, u[4] + i * 2)[0] for i in range(u[2])]
    B = [struct.unpack_from("<If", data, u[6] + i * 8) for i in range(u[5])]
    C = [struct.unpack_from("<3H", data, u[8] + i * 6) for i in range(u[7])]
    D = [struct.unpack_from("<I", data, u[9] + i * 4)[0] for i in range(u[10])]
    return {
        "header": u,
        "A": A,
        "B": B,
        "C": C,
        "D": D,
        "layout_pass": True,
    }


def report(data: bytes) -> dict:
    dec = decode_profile(data)
    u = dec["header"]
    return {
        "schema": SCHEMA,
        "status": PROFILE,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "counts": {"A": u[2], "B": u[5], "C": u[7], "D": u[10]},
        "target_u3": u[3],
        "sections": {
            "A": "0xFFFF for every participating placement slot",
            "B": "single neutral state=0 parameter=0.0 sentinel",
            "C": "two canonical neutral sentinel rows",
            "D": "ordered navmesh streaming section UIDs in NavMesh variant order",
        },
        "source_or_native_payload_bytes_copied": False,
        "native_equivalence_claim": False,
        "runtime_qualified_for_fresh_authored_navmesh": False,
        "remaining_semantic_gap": "active placement modifier/state/parameter/Section-C generation",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("output", type=Path)
    ap.add_argument("--placement-count", type=int, required=True)
    g=ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--tile-count", type=int)
    g.add_argument("--tile-uids", type=str, help="comma-separated uint32 section UIDs in NavMesh variant order")
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()
    uids=None if args.tile_uids is None else tuple(int(x.strip(),0) for x in args.tile_uids.split(",") if x.strip())
    data = build_no_active_modifier_nvmd(
        placement_count=args.placement_count,
        tile_count=args.tile_count,
        tile_uids=uids,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(data)
    rep = report(data)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(rep, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
