#!/usr/bin/env python3
"""Bounded source-owned EDF6 fresh multi-tile HKT+NVMD structural bundle.

This composes two separately-audited contracts:
- explicit multi-tile HKT streaming wire from ``fresh_navmesh_multitile``;
- no-active-placement-modifier NVMD profile from ``fresh_navmesh_nvmd``.

The low-level bundle still accepts explicit tiles/seams; higher-level source-owned
auto partition/clustering/graph/seam assembly is now available separately.
Active modifiers and final EDF6 runtime semantics remain outside this layer. The cross-file contract enforced here is native-observed:
NVMD Section D stores streaming section UIDs in NavMesh variant order, and
HKT faceData values index NVMD Section C. The bounded neutral profile uses
faceData=1 -> C row ``(0,0,0)``, directly observed in native CAVE503.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Sequence

from fresh_navmesh_multitile import TileSpec, SeamSpec, build_multitile_structural
from fresh_navmesh_nvmd import build_no_active_modifier_nvmd, decode_profile, report as nvmd_report
from fresh_navmesh_hkt_core import decode_structural_core

SCHEMA="EDF6_FRESH_NAVMESH_MULTITILE_STRUCTURAL_BUNDLE_V1"


def _as_list(x):
    if x is None: return []
    if isinstance(x,list): return x
    if isinstance(x,dict): return [x]
    return [x]


def build_multitile_bundle(
    tiles:Sequence[TileSpec],
    seams:Sequence[SeamSpec],
    *,
    placement_count:int,
    schema_path:Path|None=None,
    navmesh_variant:str|None=None,
):
    hkt,hrep=build_multitile_structural(tiles,seams,schema_path,navmesh_variant=navmesh_variant)
    uids=tuple(int(t.uid) for t in tiles)
    nvmd=build_no_active_modifier_nvmd(placement_count=placement_count,tile_uids=uids)
    nd=decode_profile(nvmd)
    if nd['D']!=list(uids):
        raise AssertionError('NVMD Section D / HKT tile UID order mismatch')
    if len(nd['C'])<=1 or tuple(nd['C'][1])!=(0,0,0):
        raise AssertionError('neutral NVMD Section C row 1 contract missing')

    root=decode_structural_core(hkt)
    navs=[v['variant'] for v in _as_list(root.get('namedVariants')) if str(v.get('className','')).rstrip('\0')=='hkaiNavMesh']
    if len(navs)!=len(tiles):
        raise AssertionError('HKT navmesh variant count / tile count mismatch')
    fd_count=0
    for nav in navs:
        fd=[int(x) for x in _as_list(nav.get('faceData'))]
        fd_count+=len(fd)
        if any(x!=1 for x in fd):
            raise AssertionError('bounded neutral multi-tile HKT must use faceData=1')
        if any(not (0<=x<len(nd['C'])) for x in fd):
            raise AssertionError('HKT faceData index outside NVMD Section C')

    rep={
        'schema':SCHEMA,
        'status':'OFFLINE_STRUCTURAL_MULTITILE_PAIR_PASS__NOT_RUNTIME_CANDIDATE',
        'hkt':{
            'bytes':len(hkt),
            'sha256':hashlib.sha256(hkt).hexdigest(),
            'profile':hrep,
        },
        'nvmd':nvmd_report(nvmd),
        'cross_file_invariants':{
            'hkt_navmesh_variants':len(navs),
            'nvmd_section_d':nd['D'],
            'ordered_tile_uids':list(uids),
            'variant_count_matches_section_d':len(navs)==len(nd['D']),
            'section_d_matches_streaming_uids_in_variant_order':nd['D']==list(uids),
            'neutral_face_data_index':1,
            'neutral_section_c_row_1':list(nd['C'][1]),
            'face_data_entries_checked':fd_count,
            'face_data_all_valid':True,
        },
        'runtime_blockers':{
            'automatic_tile_partition':'SOURCE_OWNED_OUTDOOR_PARTITION_AND_AUTOTILE_PIPELINE_AVAILABLE__THIS_LOW_LEVEL_API_ACCEPTS_FINAL_TILES',
            'cluster_partition':'CLOSED_OFFLINE_FORWARD__HIGHER_LEVEL_AUTO_LAYER_AVAILABLE',
            'representative_face_exact_selection':'CLOSED_OFFLINE_FORWARD__NATIVE_REVERSE_NUMERIC_RESIDUALS',
            'internal_graph_cost_generation':'CLOSED_OFFLINE_HIGHER_LEVEL__EXPLICIT_AT_MULTITILE_WIRE_API',
            'seam_graph_cost_generation':'CLOSED_OFFLINE_HIGHER_LEVEL__EUCLIDEAN_NODE_DISTANCE_AUTO_LAYER__EXPLICIT_AT_THIS_LOW_LEVEL_API',
            'native_walkability_surface_classification':'CLOSED_OFFLINE_UPWARD_ONLY_NO_GLOBAL_SLOPE_CUTOFF__STEP_GAP_SUBSETS_AVAILABLE',
            'active_nvmd_modifier_bake':'UNRESOLVED',
            'fresh_edf6_ai_runtime':'NOT_TESTED',
        },
        'source_or_native_payload_bytes_copied':False,
    }
    return hkt,nvmd,rep

__all__=['build_multitile_bundle']
