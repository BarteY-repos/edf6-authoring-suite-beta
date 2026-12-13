from __future__ import annotations

"""Frontend-neutral request builder for the Map Tools navmesh preview bridge.

Blender is responsible only for supplying explicit mapper-selected terrain
triangles and explicit semantic groups.  This module deliberately performs no
geometry-role inference and no winding repair.
"""

from dataclasses import dataclass
from typing import Iterable, Sequence

REQUEST_SCHEMA = "EDF6_FRESH_NAVMESH_EDITOR_BRIDGE_REQUEST_V1"
PROFILE = "native_like_preview_v1"


class NavMeshPreviewError(ValueError):
    pass


@dataclass(frozen=True)
class PreviewMesh:
    group: str
    vertices: Sequence[Sequence[float]]
    triangles: Sequence[Sequence[int]]
    source_name: str = ""


def _finite3(v: Sequence[float], where: str) -> list[float]:
    import math
    if len(v) != 3:
        raise NavMeshPreviewError(f"{where}: vertex must contain 3 coordinates")
    out = [float(x) for x in v]
    if not all(math.isfinite(x) for x in out):
        raise NavMeshPreviewError(f"{where}: vertex contains non-finite coordinates")
    return out


def build_preview_request(
    meshes: Iterable[PreviewMesh],
    *,
    request_id: str = "blender-preview",
    expected_component_count: int | None = 1,
    require_group_connectivity: bool = True,
    max_polygon_arity: int | None = 128,
) -> dict:
    meshes = list(meshes)
    if not meshes:
        raise NavMeshPreviewError("navmesh preview requires at least one explicit Terrain mesh")
    if expected_component_count is not None and int(expected_component_count) < 1:
        raise NavMeshPreviewError("expected_component_count must be >= 1 or None")
    if max_polygon_arity is not None and int(max_polygon_arity) < 3:
        raise NavMeshPreviewError("max_polygon_arity must be >= 3 or None")

    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    groups: list[str] = []
    distinct_groups: list[str] = []
    seen_groups: set[str] = set()

    for mi, mesh in enumerate(meshes):
        group = (mesh.group or "").strip()
        if not group:
            label = mesh.source_name or f"mesh[{mi}]"
            raise NavMeshPreviewError(f"{label}: Navigation Group is required")
        if group not in seen_groups:
            seen_groups.add(group)
            distinct_groups.append(group)
        if not mesh.vertices:
            raise NavMeshPreviewError(f"{mesh.source_name or group}: terrain mesh has no vertices")
        if not mesh.triangles:
            raise NavMeshPreviewError(f"{mesh.source_name or group}: terrain mesh has no triangles")
        offset = len(vertices)
        local_vertices = [_finite3(v, f"{mesh.source_name or group}.vertices[{i}]") for i, v in enumerate(mesh.vertices)]
        vertices.extend(local_vertices)
        for fi, tri in enumerate(mesh.triangles):
            if len(tri) != 3:
                raise NavMeshPreviewError(f"{mesh.source_name or group}.triangles[{fi}]: triangles only")
            ids = [int(x) for x in tri]
            if len(set(ids)) != 3 or any(i < 0 or i >= len(local_vertices) for i in ids):
                raise NavMeshPreviewError(f"{mesh.source_name or group}.triangles[{fi}]: invalid vertex indices")
            faces.append([offset + i for i in ids])
            groups.append(group)

    policy = {
        "expected_component_count": None if expected_component_count is None else int(expected_component_count),
        "connected_semantic_groups": distinct_groups if require_group_connectivity else [],
        "max_polygon_arity": None if max_polygon_arity is None else int(max_polygon_arity),
        "max_cluster_faces": None,
    }
    return {
        "schema": REQUEST_SCHEMA,
        "profile": PROFILE,
        "request_id": str(request_id),
        "geometry": {
            "vertices": vertices,
            "faces": faces,
            "semantic_groups": groups,
        },
        "policy": policy,
        "unsupported_transitions": [],
    }
