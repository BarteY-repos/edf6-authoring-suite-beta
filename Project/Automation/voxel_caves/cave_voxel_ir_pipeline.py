#!/usr/bin/env python3
"""Tor B (P6b): Offline IR-only cave pipeline (no OBJ!), mask=4 triplanar FMB,
narrow passage / steep step validation, and multi-tile NAV build using work/n2 optimizations.

Never unlocks game export without G4; produces offline E2/E3 receipts only.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys
import time

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND = REPO_ROOT / "Project" / "Source" / "Backend" / "edf6_map_tools" / "Backend"
for p in (
    BACKEND / "Backends" / "fmep_v0",
    BACKEND / "Backends" / "static_mdb_adapter" / "Backends" / "static_mdb_v1",
    BACKEND / "Backends" / "full_map_v3" / "CompilerRuntime",
    BACKEND / "Tools",
):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from static_mesh_ir import IRCorner, IRTriangle, StaticMeshIR  # noqa: E402
from field_paint import PaintGrid, ProjectedMaterial, ProjectedOrientation  # noqa: E402
import fmb_source_builder as fsb  # noqa: E402
from fresh_navmesh_profiles import PROFILES, bake_options_for_profile  # noqa: E402
from fresh_navmesh_product_pipeline import build_multitile_product_bundle  # noqa: E402


def load_cave_ir_json(path: Path) -> StaticMeshIR:
    """Load StaticMeshIR directly from JSON (IR-only path; OBJ is explicitly forbidden)."""
    if path.suffix.lower() == ".obj":
        raise ValueError("OBJ path is forbidden for caves (it flips inward normals); use StaticMeshIR JSON")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("format") != "static_mesh_ir_v1":
        raise ValueError(f"Unsupported cave IR format: {doc.get('format')!r}")
    positions = [tuple(map(float, p)) for p in doc["positions"]]
    normals = [tuple(map(float, n)) for n in doc["normals"]]
    uvs = [tuple(map(float, u)) for u in doc.get("uvs", [])]
    tris = []
    for row in doc["triangles"]:
        corners = tuple(IRCorner(v=int(c[0]), vt=(int(c[1]) if c[1] is not None else None), vn=int(c[2])) for c in row["corners"])
        tris.append(IRTriangle(corners=corners, group=str(row.get("group", "FieldTerrain"))))
    return StaticMeshIR(
        positions=positions,
        uvs=uvs,
        normals=normals,
        triangles=tris,
        groups=list(doc.get("groups", ["FieldTerrain"])),
        metadata={"surface_seen_from_inside": bool(doc.get("surface_seen_from_inside", True))},
    )


def build_cave_fmb_from_ir(
    ir: StaticMeshIR,
    materials: list[ProjectedMaterial],
    orientations: list[ProjectedOrientation],
    paint_grid: PaintGrid | None = None,
) -> tuple[bytes, dict]:
    """Build cave FMB from IR enforcing mask=4 (native_triplanar_v1, paint_mode=2)."""
    if not materials or len(materials) != len(orientations):
        raise ValueError("Cave FMB requires matching projected materials and orientations")
    if any(m.paint_mode != 2 for m in materials):
        raise ValueError("Cave triplanar mask=4 rule requires paint_mode=2 on every material")
    raw, report = fsb.build_fmb_from_ir(
        ir,
        material_profile="native_triplanar_v1",
        projected_materials=materials,
        projected_orientations=orientations,
        paint_grid=paint_grid,
    )
    return raw, report


def _headroom_raycast(v: np.ndarray, f: np.ndarray, origins: np.ndarray) -> np.ndarray:
    A = v[f[:, 0]]
    E1 = v[f[:, 1]] - A
    E2 = v[f[:, 2]] - A
    d = np.array([0.0, 1.0, 0.0])
    h = np.cross(d, E2)
    det = (E1 * h).sum(1)
    ok = np.abs(det) > 1e-9
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    out = np.full(len(origins), np.inf, dtype=np.float64)
    # A vertical ray can only hit triangles whose XZ box holds its origin: bucket both by a 4 m XZ grid
    # (boxes padded by 1 mm) and test only those. Same hits as testing every triangle.
    cell = 4.0
    tri = v[f]
    lo = np.floor((tri[:, :, [0, 2]].min(1) - 1e-3) / cell).astype(np.int64)
    hi = np.floor((tri[:, :, [0, 2]].max(1) + 1e-3) / cell).astype(np.int64)
    buckets: dict = defaultdict(list)
    for t in np.nonzero(ok)[0]:
        for gx in range(lo[t, 0], hi[t, 0] + 1):
            for gz in range(lo[t, 1], hi[t, 1] + 1):
                buckets[(gx, gz)].append(t)
    keys = np.floor(origins[:, [0, 2]] / cell).astype(np.int64)
    by_cell: dict = defaultdict(list)
    for idx, (gx, gz) in enumerate(keys.tolist()):
        by_cell[(gx, gz)].append(idx)
    for key, rows in by_cell.items():
        cand = np.array(buckets.get(key, ()), dtype=np.int64)
        if not len(cand):
            continue
        a, e1, e2, hh, iv = A[cand], E1[cand], E2[cand], h[cand], inv[cand]
        for idx in rows:
            s = origins[idx] - a
            u = (s * hh).sum(1) * iv
            q = np.cross(s, e1)
            w = q[:, 1] * iv
            tt = (e2 * q).sum(1) * iv
            m = (u >= 0.0) & (w >= 0.0) & (u + w <= 1.0) & (tt > 0.05)
            if m.any():
                out[idx] = float(tt[m].min())
    return out


def validate_cave_walkability(
    ir: StaticMeshIR,
    *,
    max_slope_deg: float = 45.0,
    min_headroom_m: float = 2.0,
    min_passage_width_m: float = 2.0,
    max_step_height_m: float = 0.6,
    min_island_tris: int = 50,
) -> dict:
    """Validate walkable cave floors, islands, narrow passages, and steep steps."""
    v = np.array(ir.positions, dtype=np.float64)
    f = np.array([[c.v for c in t.corners] for t in ir.triangles], dtype=np.int64)
    fn = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    area = np.linalg.norm(fn, axis=1) * 0.5
    safe_area = np.where(area > 1e-9, area, 1.0)
    up = fn[:, 1] / (2.0 * safe_area)
    floor_idx = np.where((area > 1e-9) & (up > math.cos(math.radians(max_slope_deg))))[0]
    if len(floor_idx) == 0:
        return {"status": "FAIL", "reason": "no_walkable_floor", "floor_triangles": 0}

    centroids = v[f[floor_idx]].mean(1)
    headroom = _headroom_raycast(v, f, centroids)
    walkable_mask = headroom >= min_headroom_m
    walkable_idx = floor_idx[walkable_mask]
    if len(walkable_idx) == 0:
        return {"status": "FAIL", "reason": "insufficient_headroom", "floor_triangles": int(len(floor_idx))}

    # Connected components over shared vertices
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for ti in walkable_idx:
        a, b, c = int(f[ti, 0]), int(f[ti, 1]), int(f[ti, 2])
        ra, rb, rc = find(a), find(b), find(c)
        parent[rb] = ra
        parent[rc] = ra

    comp_tris: dict[int, list[int]] = defaultdict(list)
    for ti in walkable_idx:
        comp_tris[find(int(f[ti, 0]))].append(int(ti))

    large_islands = [tris for tris in comp_tris.values() if len(tris) >= min_island_tris]
    small_fragments = [len(tris) for tris in comp_tris.values() if len(tris) < min_island_tris]

    # Narrow passage check: boundary edges of walkable floor whose nearest opposite wall/boundary is < min_passage_width_m
    edge_counts = Counter()
    for ti in walkable_idx:
        a, b, c = int(f[ti, 0]), int(f[ti, 1]), int(f[ti, 2])
        for u, w in ((a, b), (b, c), (c, a)):
            edge_counts[(min(u, w), max(u, w))] += 1
    boundary_mids = np.array([
        0.5 * (v[u] + v[w]) for (u, w), cnt in edge_counts.items() if cnt == 1
    ], dtype=np.float64)
    narrow_passages = 0
    if len(boundary_mids) > 1:
        # Sample up to 512 boundary midpoints for O(N^2) local width estimate
        sample = boundary_mids[:512]
        dists = np.linalg.norm(sample[:, None, :] - sample[None, :, :], axis=2)
        np.fill_diagonal(dists, np.inf)
        # Ignore immediate adjacent edge midpoints (< 0.5m) along the same wall
        dists[dists < 0.5] = np.inf
        min_d = dists.min(axis=1)
        narrow_passages = int((min_d < min_passage_width_m).sum())

    # Steep step check between large islands
    steep_steps = 0
    if len(large_islands) > 1:
        island_boxes = []
        for tris in large_islands:
            pts = v[f[tris]].reshape(-1, 3)
            island_boxes.append((pts.min(0), pts.max(0)))
        for i in range(len(island_boxes)):
            for j in range(i + 1, len(island_boxes)):
                lo_i, hi_i = island_boxes[i]
                lo_j, hi_j = island_boxes[j]
                xz_gap = max(0.0, max(lo_i[0] - hi_j[0], lo_j[0] - hi_i[0]), max(lo_i[2] - hi_j[2], lo_j[2] - hi_i[2]))
                y_gap = max(0.0, max(lo_i[1] - hi_j[1], lo_j[1] - hi_i[1]))
                if xz_gap < 4.0 and y_gap > max_step_height_m:
                    steep_steps += 1

    warnings = []
    if len(large_islands) > 1:
        warnings.append(f"split_walkable_islands:{len(large_islands)}")
    if narrow_passages > 0:
        warnings.append(f"narrow_passages:{narrow_passages}")
    if steep_steps > 0:
        warnings.append(f"steep_steps:{steep_steps}")

    return {
        "status": "PASS",
        "floor_triangles": int(len(floor_idx)),
        "walkable_triangles": int(len(walkable_idx)),
        "large_islands": sorted((len(x) for x in large_islands), reverse=True),
        "dropped_small_fragments": len(small_fragments),
        "narrow_passages": narrow_passages,
        "steep_steps": steep_steps,
        "warnings": warnings,
        "kept_triangles": [ti for tris in large_islands for ti in tris],
    }


def build_cave_nav_from_ir(ir: StaticMeshIR, profile_name: str = "edf6_native_high_v1",
                          local_convex: bool = False) -> tuple[bytes, bytes, dict]:
    """Build multi-tile cave NAV from IR, filtering small fragments and using work/n2 NAV optimizations.

    local_convex: merge the walkable floor into exact convex polygons first (V20 checked polygonization,
    `local_convex_v1`); about five times faster on a 30k-triangle cave, geometry conserved, not yet run in EDF6.
    """
    t0 = time.perf_counter()
    tall = 10.0 if profile_name == "edf6_native_low_v1" else 2.0
    walk = validate_cave_walkability(ir, min_headroom_m=tall)
    if walk["status"] != "PASS" or not walk.get("kept_triangles"):
        raise ValueError(f"Cave walkability failed: {walk}")
    kept = walk["kept_triangles"]
    v_src = ir.positions
    f_src = [[c.v for c in ir.triangles[i].corners] for i in kept]
    ids = sorted({vi for tri in f_src for vi in tri})
    remap = {vi: k for k, vi in enumerate(ids)}
    verts = [v_src[vi] for vi in ids]
    tris = [tuple(remap[vi] for vi in tri) for tri in f_src]
    opt = bake_options_for_profile(PROFILES[profile_name])
    hkt, nvmd, report = build_multitile_product_bundle(verts, tris, placement_count=1, bake_options=opt,
                                                       local_convex_fallback=local_convex)
    report["polygonization"] = "local_convex_v1" if local_convex else "triangles"
    report["walkability"] = {k: v for k, v in walk.items() if k != "kept_triangles"}
    report["elapsed_s"] = round(time.perf_counter() - t0, 3)
    report["edf6_game_qualified"] = False
    return hkt, nvmd, report
