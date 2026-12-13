"""R2 authoring adapters for recovered Map Tools navmesh, scatter and R8 stacks.

All generated placements use the existing Map project/Workspace contracts. This
module adds no runtime records or schemas.
"""
from __future__ import annotations

import importlib.util
import json
import math
import shutil
import sys
from pathlib import Path
from typing import Any


class GeneratorError(ValueError):
    pass


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise GeneratorError(f"could not load recovered Map module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _finite_vec(value: Any, n: int, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != n:
        raise GeneratorError(f"{label} must contain {n} finite numbers")
    out = []
    for x in value:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(float(x)):
            raise GeneratorError(f"{label} must contain {n} finite numbers")
        out.append(float(x))
    return out


def _basis_columns(value: Any, label: str) -> list[list[float]]:
    if not isinstance(value, list) or len(value) != 3:
        raise GeneratorError(f"{label}.basis must contain the three Godot basis columns")
    return [_finite_vec(col, 3, f"{label}.basis[{i}]") for i, col in enumerate(value)]


def _transform_vertex(vertex, basis, position):
    x, y, z = (float(v) for v in vertex)
    return [
        basis[0][0] * x + basis[1][0] * y + basis[2][0] * z + position[0],
        basis[0][1] * x + basis[1][1] * y + basis[2][1] * z + position[1],
        basis[0][2] * x + basis[1][2] * y + basis[2][2] * z + position[2],
    ]


def _portable_nav_request(source_path: str, source_root: Path, project_root: Path, nav_bridge):
    raw = Path(source_path)
    src = (raw if raw.is_absolute() else source_root / raw).resolve()
    if not src.is_file():
        raise GeneratorError(f"Fresh NavMesh request is missing: {source_path}")
    try:
        request = json.loads(src.read_text(encoding="utf-8-sig"))
        normalized = nav_bridge.normalize_request(request)
    except Exception as exc:
        raise GeneratorError(f"Fresh NavMesh request is not valid under the frozen bridge: {exc}") from exc
    content = normalized["content"]
    copied = {
        "schema": nav_bridge.REQUEST_SCHEMA,
        "profile": nav_bridge.PROFILE,
        "request_id": normalized.get("request_id"),
        "geometry": content["geometry"],
        "policy": content["policy"],
        "unsupported_transitions": content["unsupported_transitions"],
    }
    for key in ("polygonization", "tile_partition"):
        if key in content:
            copied[key] = content[key]
    return copied


def _load_mesh_triangles(path: Path, map_tools_root: Path):
    """Read triangles through the same OBJ/FBX frontend importer as the Map adapter."""
    compiler = map_tools_root / "Backend/Backends/full_map_v3/CompilerRuntime"
    static_backend = map_tools_root / "Backend/Backends/static_mdb_adapter/Backends/static_mdb_v1"
    for directory in (compiler, static_backend):
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))
    ext = path.suffix.lower()
    try:
        if ext == ".obj":
            from obj_contract import load_obj

            mesh = load_obj(path)
            positions = [list(v) for v in mesh.positions]
            faces = [[int(c.v) for c in face] for face in mesh.faces]
        elif ext == ".fbx":
            from fbx_static_adapter import load_fbx_static

            mesh = load_fbx_static(path, "NavMesh", component_groups=True, normalize_closed_winding=True)
            positions = [list(v) for v in mesh.positions]
            faces = [list(c.v for c in tri.corners) for tri in mesh.triangles]
        else:
            raise GeneratorError(f"Fresh NavMesh mesh source must be OBJ or FBX: {path}")
    except GeneratorError:
        raise
    except Exception as exc:
        raise GeneratorError(f"could not read Fresh NavMesh mesh {path}: {exc}") from exc
    if not positions or not faces:
        raise GeneratorError(f"Fresh NavMesh mesh has no triangle geometry: {path}")
    if any(len(face) != 3 for face in faces):
        raise GeneratorError(f"Fresh NavMesh requires triangles: {path}")
    return positions, faces


def _terrain3d_navigation_faces(vertices, faces):
    """Normalize the verified heightfield's Godot winding to the EDF6 Y-up source.

    Historical publications keep their original hashes. Only the derived NAV
    request changes; ordinary authored mesh and explicit requests stay as-is.
    """
    signs = set()
    for first, second, third in faces:
        a, b, c = vertices[first], vertices[second], vertices[third]
        ny = (b[2]-a[2])*(c[0]-a[0]) - (b[0]-a[0])*(c[2]-a[2])
        if ny == 0:
            raise GeneratorError("Published Terrain3D NAV has a degenerate horizontal triangle")
        signs.add(ny > 0)
        if len(signs) > 1:
            raise GeneratorError("Published Terrain3D NAV has inconsistent heightfield winding")
    return faces if True in signs else [[a, c, b] for a, b, c in faces]


def _asset_bake_anchor(asset: dict, portable: dict, project_root: Path, map_tools_root: Path) -> list[float]:
    """Mirror the frozen adapter's local render-mesh anchor policy."""
    policy = str(asset.get("bake_anchor", "origin")).strip().lower()
    if policy == "origin":
        return [0.0, 0.0, 0.0]
    rel = portable.get("_source_rel")
    if not isinstance(rel, str) or not rel:
        raise GeneratorError(f"Terrain asset {asset.get('asset_id')} lacks its portable render mesh for bake-anchor resolution")
    render_path = (project_root / rel).resolve()
    try:
        render_path.relative_to(project_root.resolve())
    except ValueError as exc:
        raise GeneratorError(f"Terrain asset {asset.get('asset_id')} render mesh escaped the project") from exc
    if not render_path.is_file():
        raise GeneratorError(f"Terrain asset {asset.get('asset_id')} render mesh is missing: {rel}")
    positions, _faces = _load_mesh_triangles(render_path, map_tools_root)
    mins = [min(float(p[i]) for p in positions) for i in range(3)]
    maxs = [max(float(p[i]) for p in positions) for i in range(3)]
    if policy == "center_aabb":
        return [(mins[i] + maxs[i]) * 0.5 for i in range(3)]
    if policy == "top_center_aabb":
        return [(mins[0] + maxs[0]) * 0.5, maxs[1], (mins[2] + maxs[2]) * 0.5]
    raise GeneratorError(f"Terrain asset {asset.get('asset_id')} has unsupported bake_anchor {policy!r}")


def _baked_world_vertices(vertices, basis, position, anchor):
    # MAD bakes scale around the render anchor before applying rotation.
    scale = [math.hypot(*column) for column in basis]
    if any(component <= 0 for component in scale):
        raise GeneratorError("Fresh NavMesh placement has an invalid scale")
    offset = [anchor[i] / scale[i] - anchor[i] for i in range(3)]
    return [_transform_vertex([float(v[i]) + offset[i] for i in range(3)], basis, position) for v in vertices]


def _static_obstacle_bounds(source, assets, portable_assets, project_root, map_tools_root):
    """Use the same collision source and baked transform as the R82 MAD path."""
    cache = {}
    bounds = []
    converter = None
    for i, obj in enumerate(source.get("objects", [])):
        if obj.get("kind") != "authored_static_mesh":
            continue
        aid = str(obj["asset_id"]).casefold()
        asset = assets[aid]
        if any(asset.get(key) for key in ("water", "water_surface_r51", "manual_lod", "destructible")):
            continue
        if aid not in cache:
            portable = portable_assets[aid]
            rel = portable.get("_collision_rel" if asset.get("collision_mode") == "source_mesh" else "_source_rel")
            if not rel:
                raise GeneratorError(f"Static obstacle {aid} lacks its portable collision mesh")
            path = (project_root / rel).resolve()
            if not path.is_relative_to(project_root.resolve()) or not path.is_file():
                raise GeneratorError(f"Static obstacle {aid} has an invalid collision mesh: {rel}")
            positions, faces = _load_mesh_triangles(path, map_tools_root)
            # Only referenced collision vertices contribute to the obstacle.
            used = sorted({index for face in faces for index in face})
            cache[aid] = ([positions[index] for index in used], _asset_bake_anchor(asset, portable, project_root, map_tools_root))
        positions, anchor = cache[aid]
        if "basis" in obj:
            basis = _basis_columns(obj["basis"], f"objects[{i}]")
        else:
            if converter is None:
                converter = _load_module("_suite_nav_basis_converter", Path(__file__).with_name("authoring_suite_map_source_to_tscn.py"))
            basis = converter.godot_zyx_basis_columns(obj["rotation_deg"], obj.get("scale", [1, 1, 1]))
        position = _finite_vec(obj["position"], 3, f"objects[{i}].position")
        world = _baked_world_vertices(positions, basis, position, anchor)
        bounds.append((obj["instance_id"], [min(v[k] for v in world) for k in range(3)],
                       [max(v[k] for v in world) for k in range(3)]))
    return bounds


def _filter_static_obstacles(vertices, faces, groups, bounds, map_tools_root, report):
    """Refine only obstacle-intersected source triangles and shared edges."""
    helper = _load_module("_suite_nav_obstacle_source", map_tools_root / "Backend/Tools/fresh_navmesh_obstacle_source.py")
    try:
        return helper.subtract_static_obstacles(vertices, faces, groups, bounds, report)
    except ValueError as exc:
        raise GeneratorError(str(exc)) from exc


def _build_nav_request(source: dict, source_root: Path, project_root: Path, map_tools_root: Path, portable_assets: dict, nav_bridge, obstacle_report=None):
    project_cfg = source.get("project", {}).get("fresh_navmesh") or {}
    if not isinstance(project_cfg, dict) or not project_cfg.get("enabled", False):
        return None
    mode = str(project_cfg.get("mode", "SINGLE_TILE")).strip().upper()
    if mode not in {"SINGLE_TILE", "MULTI_TILE"}:
        raise GeneratorError("Fresh NavMesh mode must be SINGLE_TILE or MULTI_TILE")
    override = str(project_cfg.get("source_path", "")).strip()
    if override:
        return mode, _portable_nav_request(override, source_root, project_root, nav_bridge)

    assets = {str(a.get("asset_id", "")).casefold(): a for a in source.get("assets", []) if isinstance(a, dict)}
    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    groups: list[str] = []
    for oi, obj in enumerate(source.get("objects", [])):
        if not isinstance(obj, dict) or obj.get("kind") not in {"authored_terrain_mesh", "authored_terrain_box"}:
            continue
        aid = str(obj.get("asset_id", ""))
        asset = assets.get(aid.casefold()) if aid else None
        if obj.get("kind") == "authored_terrain_box":
            basis = _basis_columns(obj.get("basis"), f"objects[{oi}]")
            position = _finite_vec(obj.get("position"), 3, f"objects[{oi}].position")
            cube = [
                [-0.5, -0.5, -0.5], [0.5, -0.5, -0.5], [0.5, 0.5, -0.5], [-0.5, 0.5, -0.5],
                [-0.5, -0.5, 0.5], [0.5, -0.5, 0.5], [0.5, 0.5, 0.5], [-0.5, 0.5, 0.5],
            ]
            # The recovered POC primitive is a box. Only its upward top surface
            # is navigable; side and bottom faces must not become walkable.
            cube_faces = [[3, 7, 6], [3, 6, 2]]
            base = len(vertices)
            vertices.extend(_transform_vertex(v, basis, position) for v in cube)
            faces.extend([[base + idx for idx in face] for face in cube_faces])
            group = str(obj.get("navigation_group", "")).strip()
            if not group:
                raise GeneratorError(f"Terrain box placement {oi} requires an explicit navigation_group")
            groups.extend([group] * len(cube_faces))
            continue
        if asset is None:
            raise GeneratorError(f"Terrain placement {oi} references missing asset {aid!r}")
        portable = portable_assets.get(aid.casefold(), {})
        nav_rel = portable.get("_navigation_rel") or portable.get("navigation_mesh_path")
        if not nav_rel:
            raise GeneratorError(f"Terrain asset {aid} needs an explicit dedicated navigation_mesh_path when Fresh NavMesh is enabled")
        if Path(str(nav_rel)).suffix.lower() != ".obj":
            raise GeneratorError(f"Terrain asset {aid} dedicated navigation source must be OBJ")
        mesh_path = (project_root / nav_rel).resolve()
        try:
            mesh_path.relative_to(project_root.resolve())
        except ValueError as exc:
            raise GeneratorError(f"Terrain asset {aid} navigation mesh escaped the project") from exc
        if not mesh_path.is_file():
            raise GeneratorError(f"Terrain asset {aid} navigation mesh is missing: {nav_rel}")
        basis = _basis_columns(obj.get("basis"), f"objects[{oi}]")
        position = _finite_vec(obj.get("position"), 3, f"objects[{oi}].position")
        local_vertices, local_faces = _load_mesh_triangles(mesh_path, map_tools_root)
        if asset.get("terrain3d_publication"):
            local_faces = _terrain3d_navigation_faces(local_vertices, local_faces)
            if asset.get("collision_mode", "render_mesh") == "render_mesh":
                render_rel = portable.get("_source_rel") or portable.get("source_mesh_path")
                if not render_rel:
                    raise GeneratorError(f"Terrain asset {aid} requires its published render solid for NAV alignment")
                render_path = (project_root / render_rel).resolve()
                if not render_path.is_relative_to(project_root.resolve()) or not render_path.is_file():
                    raise GeneratorError(f"Terrain asset {aid} render solid is missing or escaped the project")
                render_vertices, render_faces = _load_mesh_triangles(render_path, map_tools_root)
                terrain_source = _load_module("_suite_nav_terrain_source",
                    map_tools_root / "Backend/Tools/fresh_navmesh_terrain_source.py")
                try:
                    local_vertices, local_faces, alignment = terrain_source.align_terrain3d_navigation(
                        local_vertices, local_faces, render_vertices, render_faces)
                except ValueError as exc:
                    raise GeneratorError(f"Terrain asset {aid} NAV alignment: {exc}") from exc
                if obstacle_report is not None:
                    obstacle_report.setdefault("terrain_alignment", []).append(dict(alignment, asset_id=aid))
        anchor = _asset_bake_anchor(asset, portable, project_root, map_tools_root)
        base = len(vertices)
        vertices.extend(_baked_world_vertices(local_vertices, basis, position, anchor))
        faces.extend([[base + int(i) for i in face] for face in local_faces])
        group = str(obj.get("navigation_group", asset.get("navigation_group", ""))).strip()
        if not group:
            raise GeneratorError(f"Terrain placement {oi} requires an explicit navigation_group")
        groups.extend([group] * len(local_faces))
    if not faces:
        raise GeneratorError("Fresh NavMesh is enabled, but no Terrain placements provide dedicated navigation meshes")
    project = source.get("project", {})
    if project.get("allow_mixed_fmep_bundle") or project.get("allow_mixed_fmep_offline"):
        bounds = _static_obstacle_bounds(source, assets, portable_assets, project_root, map_tools_root)
        report = obstacle_report if obstacle_report is not None else {}
        vertices, faces, groups = _filter_static_obstacles(vertices, faces, groups, bounds, map_tools_root, report)
    request = {
        "schema": nav_bridge.REQUEST_SCHEMA,
        "profile": nav_bridge.PROFILE,
        "request_id": str(source.get("project", {}).get("id", "")) + "_fresh_navmesh",
        "geometry": {"vertices": vertices, "faces": faces, "semantic_groups": groups},
    }
    if (project.get("allow_mixed_fmep_bundle") or project.get("allow_mixed_fmep_offline")
            or any(asset.get("terrain3d_publication") for asset in assets.values())):
        request["polygonization"] = "local_convex_v1"
        if mode == "MULTI_TILE":
            request["tile_partition"] = "bounded_density_v1"
    try:
        nav_bridge.normalize_request(request)
    except Exception as exc:
        raise GeneratorError(f"generated Fresh NavMesh request is invalid under the frozen bridge: {exc}") from exc
    return mode, request


def _fresh_navmesh_source_diagnostics(mode: str, request: dict, nav_bridge, include_preview: bool = False) -> tuple[dict, dict | None]:
    """Summarize canonical authored triangles and optionally provide a bounded overlay."""
    normalized = nav_bridge.normalize_request(request)
    geometry = normalized["content"]["geometry"]
    vertices = geometry["vertices"]
    faces = geometry["faces"]
    groups = geometry["semantic_groups"]
    counts: dict[str, int] = {}
    used_vertex_ids: set[int] = set()
    for face, group in zip(faces, groups):
        counts[group] = counts.get(group, 0) + 1
        used_vertex_ids.update(face)
    used_vertices = [vertices[i] for i in sorted(used_vertex_ids)]
    min_x = min(v[0] for v in used_vertices)
    max_x = max(v[0] for v in used_vertices)
    min_z = min(v[2] for v in used_vertices)
    max_z = max(v[2] for v in used_vertices)
    summary = {
        "mode": mode,
        "triangle_count": len(faces),
        "semantic_groups": [
            {"name": name, "triangle_count": counts[name]}
            for name in sorted(counts)
        ],
        "bounds_xz": {"min": [min_x, min_z], "max": [max_x, max_z]},
    }
    if not include_preview:
        return summary, None
    line_vertices: list[list[float]] = []
    preview_limit = 256
    for face in faces[:preview_limit]:
        p0, p1, p2 = (vertices[i] for i in face)
        line_vertices.extend((p0, p1, p1, p2, p2, p0))
    preview = {
        "triangle_count": len(faces),
        "shown_triangle_count": min(len(faces), preview_limit),
        "truncated": len(faces) > preview_limit,
        "line_vertices": line_vertices,
    }
    return summary, preview


def _append_stacks(source: dict, project: dict, map_tools_root: Path):
    stacks = source.get("building_stacks") or []
    if not isinstance(stacks, list):
        raise GeneratorError("building_stacks must be an array")
    if not stacks:
        return
    stack_core = _load_module("_suite_building_stack_core", map_tools_root / "building_stack_core.py")
    asset_kinds = {str(a.get("id", "")).casefold(): a.get("kind") for a in project.get("assets", [])}
    used_ids = {str(x.get("id", "")).casefold() for x in project.get("instances", [])}
    for si, stack in enumerate(stacks):
        if not isinstance(stack, dict):
            raise GeneratorError(f"building_stacks[{si}] must be an object")
        stack_id = str(stack.get("id", stack.get("stack_id", ""))).strip()
        if not stack_id:
            raise GeneratorError(f"building_stacks[{si}].stack_id is required")
        base_id = str(stack.get("base_asset_id", "")).strip()
        middle_ids = stack.get("middle_asset_ids") or []
        top_id = str(stack.get("top_asset_id", "")).strip()
        if not isinstance(middle_ids, list) or len(middle_ids) > 3:
            raise GeneratorError(f"building stack {stack_id} supports zero to three middle_asset_ids")
        module_ids = [x for x in (base_id, *[str(v).strip() for v in middle_ids], top_id) if x]
        if not module_ids:
            raise GeneratorError(f"building stack {stack_id} must reference at least one module asset")
        for aid in module_ids:
            if asset_kinds.get(aid.casefold()) != "authored_static":
                raise GeneratorError(f"building stack {stack_id} requires resolved authored-static asset {aid!r}")
            definition = next((a for a in source.get("assets", []) if str(a.get("asset_id", "")).casefold() == aid.casefold()), {})
            if any(definition.get(key) for key in ("water_surface_r51", "manual_lod", "destructible")):
                raise GeneratorError(f"building stack {stack_id} does not accept specialized asset {aid!r}")
        levels = int(stack.get("levels", stack.get("level_count", 1)))
        pattern = str(stack.get("pattern", stack.get("middle_plan", "A_ONLY"))).strip().upper()
        rows = stack_core.build_stack_plan(
            levels=levels,
            level_height=float(stack.get("level_height", 3.0)),
            has_base=bool(base_id),
            middle_variants=len(middle_ids),
            has_top=bool(top_id),
            pattern=pattern,
            seed=int(stack.get("seed", 0)),
            yaw_step_degrees=float(stack.get("yaw_step_degrees", stack.get("yaw_per_level_deg", 0.0))),
        )
        position = _finite_vec(stack.get("position", [0, 0, 0]), 3, f"building_stacks[{si}].position")
        rotation = _finite_vec(stack.get("rotation_deg", [0, 0, 0]), 3, f"building_stacks[{si}].rotation_deg")
        scale = _finite_vec(stack.get("scale", [1, 1, 1]), 3, f"building_stacks[{si}].scale")
        if any(s <= 0 for s in scale):
            raise GeneratorError(f"building stack {stack_id} scale must be positive")
        # R8 emits yaw-only per-floor rotations. Restrict stack roots to yaw so
        # adding the recovered yaw step preserves exact transform semantics.
        if abs(rotation[0]) > 1e-6 or abs(rotation[2]) > 1e-6:
            raise GeneratorError(f"building stack {stack_id} supports a yaw-only root rotation")
        for entry in rows:
            if entry.role == "BASE": aid = base_id
            elif entry.role == "TOP": aid = top_id
            else: aid = str(middle_ids[entry.variant])
            iid = f"{stack_id}_{entry.role.lower()}_{entry.level:04d}"
            if iid.casefold() in used_ids:
                raise GeneratorError(f"building stack generated duplicate instance id {iid!r}")
            used_ids.add(iid.casefold())
            # R8's historical planner uses a vertical z offset. This source is
            # Y_UP, so use that scalar as Y while retaining its seeded plan/yaw.
            yaw = rotation[1] + float(entry.yaw_degrees)
            rad = math.radians(rotation[1])
            local_y = float(entry.z) * scale[1]
            loc = [position[0], position[1] + local_y, position[2]]
            project.setdefault("instances", []).append({
                "id": iid,
                "asset_ref": aid,
                "position": loc,
                "rotation_deg": [rotation[0], yaw, rotation[2]],
                "scale": scale,
            })


def apply_generators(
    source: dict,
    project: dict,
    authoring: dict,
    source_root: Path,
    project_root: Path,
    map_tools_root: Path,
    portable_assets: dict,
    fresh_navmesh_preview: bool = False,
    static_scatter_preview: bool = False,
) -> None:
    """Apply Fresh NavMesh, Static Scatter and R8 stack authoring extensions.

    ``project`` uses the existing Map Tools editor project schema. ``authoring``
    receives only existing Workspace authoring metadata. All generated scatter
    and stack rows are ordinary authored-static instances.
    """
    source_root = Path(source_root).resolve()
    project_root = Path(project_root).resolve()
    map_tools_root = Path(map_tools_root).resolve()
    nav_bridge = _load_module(
        "_suite_fresh_navmesh_bridge",
        map_tools_root / "Backend/Tools/fresh_navmesh_editor_bridge.py",
    )
    obstacle_report = {}
    nav_data = _build_nav_request(source, source_root, project_root, map_tools_root, portable_assets or {}, nav_bridge, obstacle_report)
    if nav_data is not None:
        mode, request = nav_data
        nav_summary, nav_preview = _fresh_navmesh_source_diagnostics(mode, request, nav_bridge, fresh_navmesh_preview)
        alignment_report = obstacle_report.pop("terrain_alignment", [])
        if alignment_report:
            nav_summary["terrain_alignment"] = alignment_report
        if obstacle_report:
            nav_summary["static_obstacles"] = obstacle_report
        authoring["fresh_navmesh_source"] = nav_summary
        if nav_preview is not None:
            authoring["fresh_navmesh_preview"] = nav_preview
        nav_rel = "Navigation/fresh_navmesh_request.json"
        nav_path = project_root / nav_rel
        nav_path.parent.mkdir(parents=True, exist_ok=True)
        nav_path.write_text(json.dumps(request, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        project.setdefault("build", {})["fresh_navmesh"] = {
            "mode": "single_tile_active_clearance_v1" if mode == "SINGLE_TILE" else "automatic_multitile_active_clearance_v1",
            "source": nav_rel,
            "variants": ["low", "high"],
            "semantic_groups": "explicit_from_blender_navigation_groups",
        }
        if alignment_report:
            project["build"]["fresh_navmesh"]["terrain_alignment"] = alignment_report
        if obstacle_report:
            project["build"]["fresh_navmesh"]["static_obstacles"] = obstacle_report
    else:
        project.setdefault("build", {}).pop("fresh_navmesh", None)

    scatter = source.get("static_scatter")
    if isinstance(scatter, dict) and scatter.get("sets") == []:
        scatter = None
    if scatter is not None:
        if nav_data is None:
            raise GeneratorError("Static Scatter requires Fresh NavMesh to be enabled")
        scatter_core = _load_module(
            "_suite_static_scatter_core",
            map_tools_root / "Backend/Core/static_scatter_core.py",
        )
        if not isinstance(scatter, dict):
            raise GeneratorError("static_scatter must be an object")
        spec = dict(scatter)
        spec.setdefault("schema", scatter_core.SCHEMA)
        try:
            expanded = scatter_core.expand_spec(spec, nav_data[1])
        except Exception as exc:
            raise GeneratorError(f"Static Scatter expansion failed: {exc}") from exc
        assets = {str(a.get("id", "")).casefold(): a for a in project.get("assets", [])}
        source_assets = {str(a.get("asset_id", "")).casefold(): a for a in source.get("assets", []) if isinstance(a, dict)}
        for row in expanded["instances"]:
            asset = assets.get(str(row["asset_ref"]).casefold())
            if asset is None or asset.get("kind") != "authored_static" or asset.get("backend") == "fmep_v0":
                raise GeneratorError(f"Static Scatter asset_ref must resolve to an ordinary authored-static asset: {row['asset_ref']!r}")
            definition = source_assets.get(str(row["asset_ref"]).casefold(), {})
            if any(definition.get(key) for key in ("water_surface_r51", "manual_lod", "destructible")):
                raise GeneratorError(f"Static Scatter does not accept specialized asset {row['asset_ref']!r}")
        existing = {str(x.get("id", "")).casefold() for x in project.get("instances", [])}
        collision = next((x["id"] for x in expanded["instances"] if x["id"].casefold() in existing), None)
        if collision:
            raise GeneratorError(f"Static Scatter instance id collides with an authored placement: {collision}")
        # Keep the frozen scatter spec and expanded rows authoritative. This
        # authoring-only summary makes the deterministic result reviewable by
        # set without adding a new placement/runtime contract.
        by_set: dict[str, list[dict]] = {str(item["id"]): [] for item in spec["sets"]}
        group_counts: dict[str, dict[str, int]] = {key: {} for key in by_set}
        diagnostics_by_id = {str(item["id"]): item for item in expanded["diagnostics"]}
        for row in expanded["instances"]:
            diagnostic = diagnostics_by_id.get(str(row["id"]), {})
            set_id = str(diagnostic.get("scatter_set", ""))
            if set_id in by_set:
                by_set[set_id].append(row)
                group = str(diagnostic.get("navigation_group", ""))
                group_counts[set_id][group] = group_counts[set_id].get(group, 0) + 1
        set_summaries = []
        for set_spec in spec["sets"]:
            set_id = str(set_spec["id"])
            rows = by_set[set_id]
            xs = [float(row["position"][0]) for row in rows]
            zs = [float(row["position"][2]) for row in rows]
            set_summaries.append({
                "set_id": set_id,
                "asset_ref": str(set_spec["asset_ref"]),
                "instance_count": len(rows),
                "seed": int(set_spec.get("seed", 0)),
                "min_distance_xz": float(set_spec.get("min_distance_xz", 0.0)),
                "navigation_group_counts": dict(sorted(group_counts[set_id].items())),
                "expanded_bounds_xz": [min(xs), min(zs), max(xs), max(zs)] if rows else None,
            })
        project.setdefault("instances", []).extend(expanded["instances"])
        sidecar_rel = "Authoring/static_scatter.json"
        sidecar = project_root / sidecar_rel
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        sidecar.write_text(json.dumps(spec, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        scatter_report = {
            "schema": scatter_core.SCHEMA,
            "source": sidecar_rel,
            "expanded_instance_count": expanded["instance_count"],
            "expanded_instances_sha256": expanded["placements_sha256"],
            "runtime_semantics": "expanded_to_ordinary_authored_static_instances",
        }
        project.setdefault("authoring", {})["static_scatter"] = dict(scatter_report)
        authoring["static_scatter"] = {**scatter_report, "set_summaries": set_summaries}
        if static_scatter_preview:
            preview_limit = 512
            points = []
            for row, diagnostic in zip(expanded["instances"], expanded["diagnostics"]):
                if len(points) >= preview_limit:
                    break
                points.append({
                    "position": [float(value) for value in row["position"]],
                    "scatter_set": str(diagnostic["scatter_set"]),
                })
            authoring["static_scatter_preview"] = {
                "instance_count": expanded["instance_count"],
                "shown_instance_count": len(points),
                "truncated": expanded["instance_count"] > len(points),
                "points": points,
            }
        semantic = authoring.setdefault("semantic_instances", [])
        for row, diagnostic in zip(expanded["instances"], expanded["diagnostics"]):
            semantic.append({
                "object_name": row["id"],
                "instance_id": row["id"],
                "asset_id": row["asset_ref"],
                "role": "authored_static",
                "navigation_group": diagnostic["navigation_group"],
            })

    before = len(project.get("instances", []))
    _append_stacks(source, project, map_tools_root)
    if len(project.get("instances", [])) > before:
        semantic = authoring.setdefault("semantic_instances", [])
        for row in project["instances"][before:]:
            semantic.append({
                "object_name": row["id"],
                "instance_id": row["id"],
                "asset_id": row["asset_ref"],
                "role": "authored_static",
            })


__all__ = ["GeneratorError", "apply_generators"]
