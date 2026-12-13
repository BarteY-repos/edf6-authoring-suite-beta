#!/usr/bin/env python3
"""K26 source-only impact frontier for Terrain3D publication revisions.

This is a *planner*, not an installed Godot signal handler or EDF6 writer.  It
never calls a backend.  Consumers must separately prove that dirty products
were rebuilt and that a Bundle's map references were rebound before staging.
"""
from __future__ import annotations

import re
from typing import Mapping

SCHEMA = 'EDF6_TERRAIN_DIRTY_FRONTIER_K26_V1'
SOURCE_KEYS = ('geometry_sha256', 'nav_source_sha256', 'paint_manifest_sha256')
HEX = re.compile(r'[0-9a-f]{64}\Z')
GRAPH = {
    'geometry_sha256': ('render_geometry', 'collision_world', 'navmesh', 'static_scatter', 'workspace', 'mission_map_ref', 'bundle'),
    'nav_source_sha256': ('navmesh', 'workspace', 'mission_map_ref', 'bundle'),
    'paint_manifest_sha256': ('material_candidate', 'workspace', 'mission_map_ref', 'bundle'),
}
ORDER = ('render_geometry', 'collision_world', 'navmesh', 'static_scatter', 'material_candidate',
         'workspace', 'mission_map_ref', 'bundle')


class DirtyFrontierError(ValueError):
    pass


def _snapshot(snapshot: Mapping[str, str | None]) -> dict[str, str | None]:
    if not isinstance(snapshot, Mapping) or set(snapshot) != set(SOURCE_KEYS):
        raise DirtyFrontierError('revision snapshot must contain exactly three source hashes')
    clean = {}
    for key in SOURCE_KEYS:
        val = snapshot[key]
        if val is not None and (not isinstance(val, str) or not HEX.fullmatch(val)):
            raise DirtyFrontierError(f'{key} must be SHA-256 or null')
        clean[key] = val
    if clean['geometry_sha256'] is None or clean['nav_source_sha256'] is None:
        raise DirtyFrontierError('render and navigation provenance must both be pinned')
    return clean


def plan_dirty_frontier(previous: Mapping[str, str | None],
                        current: Mapping[str, str | None]) -> dict:
    """Return a deterministic conservative invalidation plan, without side effects.

    W-004 cannot be declared integrated from this plan alone.  In particular,
    scatter and 3UV material conversion need a separately proven consumer.
    """
    a, b = _snapshot(previous), _snapshot(current)
    changed = [key for key in SOURCE_KEYS if a[key] != b[key]]
    impacted = {node for key in changed for node in GRAPH[key]}
    return {
        'schema': SCHEMA,
        'source_changes': changed,
        'dirty_products': [node for node in ORDER if node in impacted],
        'publication_allowed': not bool(impacted),
        'requires_rebuild_proof': [node for node in ORDER if node in impacted and node not in {'mission_map_ref', 'bundle'}],
        'requires_rebind': 'mission_map_ref' in impacted,
        'requires_bundle_restage': 'bundle' in impacted,
        'qualification': 'SOURCE_ONLY_IMPACT_PLAN__NOT_GODOT_EVENT_WIRING_OR_EDF6_RUNTIME',
        'limitations': {
            'static_scatter': 'DIRTY_PREDICTION_ONLY__CONSUMER_REBUILD_NOT_PROVEN',
            'material_candidate': 'SOURCE_CAPTURE_ONLY__NO_EDF6_MATERIAL_MAPPING_PROOF',
        },
    }


__all__ = ['SCHEMA', 'SOURCE_KEYS', 'DirtyFrontierError', 'plan_dirty_frontier']
