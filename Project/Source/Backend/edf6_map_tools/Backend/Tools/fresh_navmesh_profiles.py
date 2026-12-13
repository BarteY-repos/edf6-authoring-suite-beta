#!/usr/bin/env python3
"""Internal EDF6 native-navmesh profile candidates.

These are research-qualified backend identifiers, not mapper-facing labels.
Only max_step_height is currently safe to activate. max_gap_width remains
evidence-only until general gap clipping/blockage is source-owned.
"""
from __future__ import annotations
from dataclasses import dataclass
from fresh_navmesh_ir import BakeOptions

@dataclass(frozen=True)
class NativeNavMeshProfile:
    backend_id: str
    max_step_height: float
    max_gap_width_evidence: float
    status: str

EDF6_NATIVE_LOW = NativeNavMeshProfile(
    "edf6_native_low_v1", 2.0, 5.0,
    "STEP_ACTIVE_OFFLINE_QUALIFIED__GAP_EVIDENCE_ONLY",
)
EDF6_NATIVE_HIGH = NativeNavMeshProfile(
    "edf6_native_high_v1", 1.0, 0.5,
    "STEP_ACTIVE_OFFLINE_QUALIFIED__GAP_EVIDENCE_ONLY",
)
PROFILES = {p.backend_id: p for p in (EDF6_NATIVE_LOW, EDF6_NATIVE_HIGH)}

def bake_options_for_profile(profile: NativeNavMeshProfile, **overrides) -> BakeOptions:
    values = dict(max_step_height=profile.max_step_height)
    values.update(overrides)
    return BakeOptions(**values)
