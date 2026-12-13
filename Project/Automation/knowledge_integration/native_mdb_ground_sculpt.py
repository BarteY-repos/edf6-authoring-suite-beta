"""P3c: Local subdivision, 65,535-vertex split, seam stitching, and MAD/RAB packaging for ground MDBs."""
from __future__ import annotations

import copy
import importlib.util
import math
import struct
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
STATIC_MDB_DIR = REPO_ROOT / "Project" / "Source" / "Backend" / "edf6_map_tools" / "Backend" / "Backends" / "static_mdb_adapter" / "Backends" / "static_mdb_v1"
COMPILER_RUNTIME = REPO_ROOT / "Project" / "Source" / "Backend" / "edf6_map_tools" / "Backend" / "Backends" / "full_map_v3" / "CompilerRuntime"
NAVMESH_DIR = REPO_ROOT / "Project" / "Source" / "Backend" / "edf6_map_tools" / "Backend" / "Backends" / "full_map_v3" / "navmesh"

for _p in (COMPILER_RUNTIME, NAVMESH_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def _load_static_mdb_tool():
    name = "edf6_static_mdb_v1_tool"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, STATIC_MDB_DIR / "mdb_tool.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load static_mdb_v1/mdb_tool.py from {STATIC_MDB_DIR}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


mdb_tool = _load_static_mdb_tool()
from compressed_mesh import build_mesh_tree  # noqa: E402

MAX_MESH_VERTICES = 65535


class GroundMdbSculptError(ValueError):
    pass


def _dist2(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2


def _norm3(v: tuple[float, float, float]) -> tuple[float, float, float]:
    l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if l <= 1e-12:
        return (0.0, 1.0, 0.0)
    return (v[0] / l, v[1] / l, v[2] / l)


def _unpack_mesh(mesh: dict) -> tuple[list[list[tuple]], list[tuple[int, int, int]]]:
    """Decode every vertex lane and triangle index from an MDB mesh dict."""
    v_cnt = int(mesh["vertex_count"])
    stride = int(mesh["stride"])
    vdata = mesh["vertex_data"]
    decls = mesh["declarations"]
    verts: list[list[tuple]] = []
    for vi in range(v_cnt):
        base = vi * stride
        lanes: list[tuple] = []
        for d in decls:
            off = base + int(d["byte_offset"])
            w = int(d["width"])
            lanes.append(mdb_tool.decode_lane(int(d["format"]), vdata[off:off + w]))
        verts.append(lanes)

    idata = mesh["index_data"]
    idx_cnt = int(mesh["index_count"])
    indices = struct.unpack(f"<{idx_cnt}H", idata[:idx_cnt * 2])
    tris = [(indices[i], indices[i + 1], indices[i + 2]) for i in range(0, len(indices) - 2, 3)]
    return verts, tris


def _pack_mesh(mesh: dict, verts: list[list[tuple]], tris: list[tuple[int, int, int]]) -> dict:
    """Re-encode vertex_data and index_data for a mesh dict."""
    stride = int(mesh["stride"])
    decls = mesh["declarations"]
    vbuf = bytearray(len(verts) * stride)
    for vi, lanes in enumerate(verts):
        base = vi * stride
        for d, val in zip(decls, lanes):
            off = base + int(d["byte_offset"])
            w = int(d["width"])
            vbuf[off:off + w] = mdb_tool.encode_lane(int(d["format"]), val)[:w]
    flat_idx = [i for tri in tris for i in tri]
    ibuf = struct.pack(f"<{len(flat_idx)}H", *flat_idx)
    out = dict(mesh)
    out["vertex_count"] = len(verts)
    out["index_count"] = len(flat_idx)
    out["vertex_data"] = bytes(vbuf)
    out["index_data"] = ibuf
    return out


def _interp_vertex(va: list[tuple], vb: list[tuple], decls: list[dict], t: float = 0.5) -> list[tuple]:
    """Linearly interpolate all vertex declaration lanes (positions, normals, tangents, 2-3 UVs)."""
    out: list[tuple] = []
    for d, a, b in zip(decls, va, vb):
        fmt = int(d["format"])
        sem = str(d["semantic_name"]).upper()
        if fmt == 21:
            out.append(tuple(int(round(x * (1.0 - t) + y * t)) & 0xFF for x, y in zip(a, b)))
            continue
        interp = tuple(float(x) * (1.0 - t) + float(y) * t for x, y in zip(a, b))
        if sem == "NORMAL" and len(interp) >= 3:
            nx, ny, nz = _norm3((interp[0], interp[1], interp[2]))
            interp = (nx, ny, nz) + interp[3:]
        elif sem == "TANGENT" and len(interp) >= 3:
            tx, ty, tz = _norm3((interp[0], interp[1], interp[2]))
            interp = (tx, ty, tz) + interp[3:]
        out.append(interp)
    return out


def _subdivide_local(
    verts: list[list[tuple]],
    tris: list[tuple[int, int, int]],
    decls: list[dict],
    pos_lane: int,
    centers: list[tuple[float, float, float]],
    radius: float,
    max_edge: float,
    max_passes: int = 3,
) -> tuple[list[list[tuple]], list[tuple[int, int, int]], int]:
    """Subdivide triangles near edit centers when any edge exceeds max_edge."""
    if not centers or max_edge <= 0.0:
        return verts, tris, 0
    r2 = radius * radius
    me2 = max_edge * max_edge
    splits = 0

    for _ in range(max_passes):
        edge_mid: dict[tuple[int, int], int] = {}

        def get_mid(ia: int, ib: int) -> int:
            key = (ia, ib) if ia < ib else (ib, ia)
            if key not in edge_mid:
                edge_mid[key] = len(verts)
                verts.append(_interp_vertex(verts[ia], verts[ib], decls, 0.5))
            return edge_mid[key]

        new_tris: list[tuple[int, int, int]] = []
        changed = False
        for i0, i1, i2 in tris:
            p0 = verts[i0][pos_lane][:3]
            p1 = verts[i1][pos_lane][:3]
            p2 = verts[i2][pos_lane][:3]
            cx = (p0[0] + p1[0] + p2[0]) / 3.0
            cy = (p0[1] + p1[1] + p2[1]) / 3.0
            cz = (p0[2] + p1[2] + p2[2]) / 3.0
            near = any(
                _dist2(p0, c) <= r2 or _dist2(p1, c) <= r2 or _dist2(p2, c) <= r2 or _dist2((cx, cy, cz), c) <= r2
                for c in centers
            )
            e01 = _dist2(p0, p1)
            e12 = _dist2(p1, p2)
            e20 = _dist2(p2, p0)
            if near and max(e01, e12, e20) > me2:
                m01 = get_mid(i0, i1)
                m12 = get_mid(i1, i2)
                m20 = get_mid(i2, i0)
                new_tris.extend([
                    (i0, m01, m20),
                    (m01, i1, m12),
                    (m20, m12, i2),
                    (m01, m12, m20),
                ])
                splits += 1
                changed = True
            else:
                new_tris.append((i0, i1, i2))
        tris = new_tris
        if not changed:
            break
    return verts, tris, splits


def _split_submeshes(
    verts: list[list[tuple]],
    tris: list[tuple[int, int, int]],
    max_verts: int = MAX_MESH_VERTICES,
) -> list[tuple[list[list[tuple]], list[tuple[int, int, int]]]]:
    """Partition triangles into submeshes so each stays <= max_verts (uint16 index limit)."""
    if len(verts) <= max_verts:
        return [(verts, tris)]
    chunks: list[tuple[list[list[tuple]], list[tuple[int, int, int]]]] = []
    cur_verts: list[list[tuple]] = []
    cur_tris: list[tuple[int, int, int]] = []
    remap: dict[int, int] = {}

    for i0, i1, i2 in tris:
        needed = sum(1 for vi in (i0, i1, i2) if vi not in remap)
        if len(cur_verts) + needed > max_verts and cur_tris:
            chunks.append((cur_verts, cur_tris))
            cur_verts = []
            cur_tris = []
            remap = {}
        local = []
        for vi in (i0, i1, i2):
            if vi not in remap:
                remap[vi] = len(cur_verts)
                cur_verts.append(verts[vi])
            local.append(remap[vi])
        cur_tris.append((local[0], local[1], local[2]))
    if cur_tris:
        chunks.append((cur_verts, cur_tris))
    return chunks


def _recompute_normals(
    verts: list[list[tuple]],
    tris: list[tuple[int, int, int]],
    pos_lane: int,
    norm_lane: int | None,
    moved: set[int],
) -> None:
    if norm_lane is None or not moved:
        return
    accum: dict[int, list[float]] = {vi: [0.0, 0.0, 0.0] for vi in moved}
    for i0, i1, i2 in tris:
        if i0 not in moved and i1 not in moved and i2 not in moved:
            continue
        p0 = verts[i0][pos_lane][:3]
        p1 = verts[i1][pos_lane][:3]
        p2 = verts[i2][pos_lane][:3]
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        for vi in (i0, i1, i2):
            if vi in accum:
                accum[vi][0] += nx
                accum[vi][1] += ny
                accum[vi][2] += nz
    for vi, acc in accum.items():
        if abs(acc[0]) + abs(acc[1]) + abs(acc[2]) > 1e-12:
            nx, ny, nz = _norm3((acc[0], acc[1], acc[2]))
            old = verts[vi][norm_lane]
            verts[vi][norm_lane] = (nx, ny, nz) + old[3:]


def sculpt_ground_mdb(
    src: mdb_tool.MDBModel,
    edits: list[tuple[tuple[float, float, float], tuple[float, float, float]]],
    *,
    max_edge: float = 5.0,
    brush_radius: float = 24.0,
    max_vertices_per_mesh: int = MAX_MESH_VERTICES,
    match_tol: float = 0.25,
) -> tuple[mdb_tool.MDBModel, dict]:
    """Apply XYZ edits to a native ground MDB with local subdivision, normal recompute, and 65k split."""
    if not edits:
        return src, {"meshes_edited": 0, "subdivisions": 0, "submesh_splits": 0, "vertices_moved": 0}

    model = copy.deepcopy(src)
    centers = [orig for orig, _ in edits]
    tol2 = match_tol * match_tol
    total_subdivs = 0
    total_splits = 0
    total_moved = 0
    meshes_edited = 0

    for obj in model.objects:
        new_meshes: list[dict] = []
        for mesh in obj["meshes"]:
            decls = mesh["declarations"]
            pos_lane = next((i for i, d in enumerate(decls) if d["semantic_name"] == "POSITION"), None)
            if pos_lane is None or int(mesh["topology"]) != 4:
                new_meshes.append(mesh)
                continue
            norm_lane = next((i for i, d in enumerate(decls) if d["semantic_name"] == "NORMAL"), None)
            verts, tris = _unpack_mesh(mesh)
            verts, tris, subdivs = _subdivide_local(verts, tris, decls, pos_lane, centers, brush_radius, max_edge)
            total_subdivs += subdivs

            moved: set[int] = set()
            for vi, lanes in enumerate(verts):
                p = lanes[pos_lane][:3]
                best_d2 = tol2
                best_new = None
                for orig, new in edits:
                    d2 = _dist2(p, orig)
                    if d2 <= best_d2:
                        best_d2 = d2
                        best_new = new
                if best_new is not None:
                    lanes[pos_lane] = best_new + lanes[pos_lane][3:]
                    moved.add(vi)

            if moved or subdivs:
                meshes_edited += 1
                total_moved += len(moved)
                _recompute_normals(verts, tris, pos_lane, norm_lane, moved)

            chunks = _split_submeshes(verts, tris, max_vertices_per_mesh)
            if len(chunks) > 1:
                total_splits += len(chunks) - 1
            for ci, (cv, ct) in enumerate(chunks):
                packed = _pack_mesh(mesh, cv, ct)
                if ci > 0:
                    packed["mesh_index"] = len(new_meshes)
                new_meshes.append(packed)
        obj["meshes"] = new_meshes

    return model, {
        "meshes_edited": meshes_edited,
        "subdivisions": total_subdivs,
        "submesh_splits": total_splits,
        "vertices_moved": total_moved,
    }


def stitch_ground_seams(models: list[mdb_tool.MDBModel], *, eps: float = 0.05) -> dict:
    """Average positions and normals of shared boundary vertices across piecewise ground MDBs."""
    if len(models) < 2:
        return {"stitched_groups": 0, "stitched_vertices": 0}
    cell_size = max(eps * 2.0, 0.1)
    buckets: dict[tuple[int, int, int], list[tuple[int, int, int, int, int, int | None, list[list[tuple]]]]] = defaultdict(list)
    unpacked: dict[tuple[int, int, int], tuple[list[list[tuple]], list[tuple[int, int, int]], dict]] = {}

    for mi_idx, model in enumerate(models):
        for oi, obj in enumerate(model.objects):
            for mi, mesh in enumerate(obj["meshes"]):
                decls = mesh["declarations"]
                pos_lane = next((i for i, d in enumerate(decls) if d["semantic_name"] == "POSITION"), None)
                if pos_lane is None:
                    continue
                norm_lane = next((i for i, d in enumerate(decls) if d["semantic_name"] == "NORMAL"), None)
                verts, tris = _unpack_mesh(mesh)
                unpacked[(mi_idx, oi, mi)] = (verts, tris, mesh)
                for vi, lanes in enumerate(verts):
                    x, y, z = lanes[pos_lane][:3]
                    key = (int(round(x / cell_size)), int(round(y / cell_size)), int(round(z / cell_size)))
                    buckets[key].append((mi_idx, oi, mi, vi, pos_lane, norm_lane, verts))

    stitched_groups = 0
    stitched_vertices = 0
    eps2 = eps * eps
    for items in buckets.values():
        distinct_models = {it[0] for it in items}
        if len(distinct_models) < 2:
            continue
        ref = items[0]
        rp = ref[6][ref[3]][ref[4]][:3]
        group = [it for it in items if _dist2(it[6][it[3]][it[4]][:3], rp) <= eps2]
        if len({g[0] for g in group}) < 2:
            continue
        ax = sum(g[6][g[3]][g[4]][0] for g in group) / len(group)
        ay = sum(g[6][g[3]][g[4]][1] for g in group) / len(group)
        az = sum(g[6][g[3]][g[4]][2] for g in group) / len(group)
        nx = ny = nz = 0.0
        has_norm = all(g[5] is not None for g in group)
        if has_norm:
            for g in group:
                n = g[6][g[3]][g[5]]
                nx += n[0]
                ny += n[1]
                nz += n[2]
            nx, ny, nz = _norm3((nx, ny, nz))
        for g in group:
            lanes = g[6][g[3]]
            lanes[g[4]] = (ax, ay, az) + lanes[g[4]][3:]
            if has_norm and g[5] is not None:
                lanes[g[5]] = (nx, ny, nz) + lanes[g[5]][3:]
        stitched_groups += 1
        stitched_vertices += len(group)

    for (mi_idx, oi, mi), (verts, tris, mesh) in unpacked.items():
        models[mi_idx].objects[oi]["meshes"][mi] = _pack_mesh(mesh, verts, tris)
    return {"stitched_groups": stitched_groups, "stitched_vertices": stitched_vertices}


def rebuild_ground_mdb_collision_payload(mdb: mdb_tool.MDBModel) -> dict:
    """Build verified 1/226 Aabb4/Aabb5 Havok compressed mesh collision payload from an edited ground MDB."""
    all_verts: list[tuple[float, float, float]] = []
    all_tris: list[tuple[int, int, int]] = []
    for obj in mdb.objects:
        for mesh in obj["meshes"]:
            decls = mesh["declarations"]
            pos_lane = next((i for i, d in enumerate(decls) if d["semantic_name"] == "POSITION"), None)
            if pos_lane is None or int(mesh["topology"]) != 4:
                continue
            verts, tris = _unpack_mesh(mesh)
            base = len(all_verts)
            for lanes in verts:
                p = lanes[pos_lane][:3]
                all_verts.append((float(p[0]), float(p[1]), float(p[2])))
            for i0, i1, i2 in tris:
                all_tris.append((base + i0, base + i1, base + i2))
    if not all_tris:
        raise GroundMdbSculptError("Ground MDB contains no triangle geometry for MAD collision rebuild")
    tree = build_mesh_tree(all_verts, all_tris)
    sections = tree[0] if isinstance(tree, tuple) else tree["sections"]
    return {
        "vertex_count": len(all_verts),
        "triangle_count": len(all_tris),
        "sections": len(sections),
        "mesh_tree": tree,
    }


def apply_mdb_ground_edits_to_rab(
    rab_bytes: bytes,
    edits_doc: dict,
    *,
    max_edge: float = 5.0,
    brush_radius: float = 24.0,
) -> tuple[bytes, dict]:
    """Update ground .mdb entries in a RAB archive and prepare 1/226 MAD collision payloads."""
    from rab_tool import build_ssa, parse_ssa_bytes  # noqa: E402
    from cmpl_tool import compress_fast, decompress  # noqa: E402

    raw_edits = edits_doc.get("edits") or []
    edits = [
        (tuple(float(v) for v in row["orig"][:3]), tuple(float(v) for v in row["new"][:3]))
        for row in raw_edits
        if isinstance(row, dict) and len(row.get("orig", ())) >= 3 and len(row.get("new", ())) >= 3
    ]
    if not edits:
        return rab_bytes, {"mdb_models_edited": 0, "collision_payloads": []}

    wanted = {str(n).casefold() for n in (edits_doc.get("ground_names") or []) if str(n).strip()}
    parsed = parse_ssa_bytes(rab_bytes)
    entries = parsed.get("entries") or []
    edited_models: list[tuple[int, mdb_tool.MDBModel, dict, bool]] = []

    for idx, entry in enumerate(entries):
        name = str(entry.get("name", ""))
        if not name.lower().endswith(".mdb"):
            continue
        if wanted and name.casefold() not in wanted:
            continue
        if not wanted and "field" not in name.lower() and "ground" not in name.lower():
            continue
        blob = bytes(entry["blob"])
        was_cmpl = blob[:4] == b"CMPL"
        raw_mdb = decompress(blob) if was_cmpl else blob
        model = mdb_tool.MDBModel(raw_mdb)
        updated, stats = sculpt_ground_mdb(model, edits, max_edge=max_edge, brush_radius=brush_radius)
        if stats["meshes_edited"] > 0:
            edited_models.append((idx, updated, {"name": name, **stats}, was_cmpl))

    if not edited_models:
        return rab_bytes, {"mdb_models_edited": 0, "collision_payloads": []}

    if len(edited_models) > 1:
        stitch_stats = stitch_ground_seams([m for _, m, _, _ in edited_models])
    else:
        stitch_stats = {"stitched_groups": 0, "stitched_vertices": 0}

    collision_payloads = []
    for idx, model, stats, was_cmpl in edited_models:
        out_mdb = mdb_tool.serialize_native_mdb(model)
        entries[idx]["blob"] = compress_fast(out_mdb) if was_cmpl else out_mdb
        col = rebuild_ground_mdb_collision_payload(model)
        collision_payloads.append({"name": stats["name"], "vertex_count": col["vertex_count"], "triangle_count": col["triangle_count"], "sections": col["sections"]})

    new_rab = build_ssa(entries, parsed["ver"], parsed["types"], preserve_order=True)
    return new_rab, {
        "mdb_models_edited": len(edited_models),
        "models": [s for _, _, s, _ in edited_models],
        "edited_models": [(s["name"], m) for (_, m, s, _) in edited_models],
        "stitch": stitch_stats,
        "collision_payloads": collision_payloads,
    }


def make_mdb_ground_sampler(models: list[mdb_tool.MDBModel], cell_size: float = 16.0):
    """Build a spatial (x, z) -> y sampler from edited ground MDB triangles for NAV and Objects Follow."""
    tri_list: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)

    for model in models:
        for obj in model.objects:
            for mesh in obj["meshes"]:
                decls = mesh["declarations"]
                pos_lane = next((i for i, d in enumerate(decls) if d["semantic_name"] == "POSITION"), None)
                if pos_lane is None or int(mesh["topology"]) != 4:
                    continue
                verts, tris = _unpack_mesh(mesh)
                for i0, i1, i2 in tris:
                    p0 = verts[i0][pos_lane][:3]
                    p1 = verts[i1][pos_lane][:3]
                    p2 = verts[i2][pos_lane][:3]
                    ti = len(tri_list)
                    tri_list.append((p0, p1, p2))
                    x0 = int(math.floor(min(p0[0], p1[0], p2[0]) / cell_size))
                    x1 = int(math.floor(max(p0[0], p1[0], p2[0]) / cell_size))
                    z0 = int(math.floor(min(p0[2], p1[2], p2[2]) / cell_size))
                    z1 = int(math.floor(max(p0[2], p1[2], p2[2]) / cell_size))
                    for gx in range(x0, x1 + 1):
                        for gz in range(z0, z1 + 1):
                            grid[(gx, gz)].append(ti)

    def sample(x: float, z: float) -> float | None:
        gx = int(math.floor(x / cell_size))
        gz = int(math.floor(z / cell_size))
        best_y = None
        for ti in grid.get((gx, gz), ()):
            p0, p1, p2 = tri_list[ti]
            denom = (p1[2] - p2[2]) * (p0[0] - p2[0]) + (p2[0] - p1[0]) * (p0[2] - p2[2])
            if abs(denom) < 1e-10:
                continue
            w0 = ((p1[2] - p2[2]) * (x - p2[0]) + (p2[0] - p1[0]) * (z - p2[2])) / denom
            w1 = ((p2[2] - p0[2]) * (x - p2[0]) + (p0[0] - p2[0]) * (z - p2[2])) / denom
            w2 = 1.0 - w0 - w1
            if w0 >= -1e-4 and w1 >= -1e-4 and w2 >= -1e-4:
                y = w0 * p0[1] + w1 * p1[1] + w2 * p2[1]
                if best_y is None or y > best_y:
                    best_y = y
        return best_y

    return sample


def rebuild_ground_mad_bytes(
    mad_bytes: bytes,
    edited_models: list[tuple[str, mdb_tool.MDBModel]],
    work_dir: Path,
) -> tuple[bytes, dict]:
    """Rebuild collision for edited ground MDBs in a MAD archive using 1/226 compressed meshes."""
    import mad_import  # noqa: E402
    from edf6_type_writer import build_type_section  # noqa: E402
    from havok2020_serializer import Ser, build_marc, build_payload2  # noqa: E402
    from mesh_compound_serializer import serialize_source_mesh  # noqa: E402
    from scene_serializer import allocate_scene_scaffold, build_system_material, finalize_scene  # noqa: E402
    import native_cache_v2 as nc  # noqa: E402

    work_dir.mkdir(parents=True, exist_ok=True)
    cur_mad = work_dir / "ground_cur.MAD"
    cur_mad.write_bytes(mad_bytes)
    rebuilt_bodies = []

    for mdb_name, model in edited_models:
        stem = Path(mdb_name).stem.casefold()
        all_verts: list[tuple[float, float, float]] = []
        all_tris: list[tuple[int, int, int]] = []
        for obj in model.objects:
            for mesh in obj["meshes"]:
                decls = mesh["declarations"]
                pos_lane = next((i for i, d in enumerate(decls) if d["semantic_name"] == "POSITION"), None)
                if pos_lane is None or int(mesh["topology"]) != 4:
                    continue
                verts, tris = _unpack_mesh(mesh)
                base = len(all_verts)
                for lanes in verts:
                    p = lanes[pos_lane][:3]
                    all_verts.append((float(p[0]), float(p[1]), float(p[2])))
                for i0, i1, i2 in tris:
                    all_tris.append((base + i0, base + i1, base + i2))
        if not all_tris:
            continue

        # Build a standalone single-body MAD for this ground mesh in 1/226 codec.
        s = Ser()
        s.schema_path = COMPILER_RUNTIME / "EDF6_HAVOK_2020_COLLISION_SCHEMA.json"
        scaffold = allocate_scene_scaffold(s, 1, 1)
        mat_idx = build_system_material(s)
        shape_idx, _ = serialize_source_mesh(s, all_verts, all_tris, property_item=mat_idx)
        body_name = f"{stem}.Field"
        finalize_scene(s, scaffold, [{"name": body_name, "shape": shape_idx, "pos": (0.0, 0.0, 0.0), "rot": (0.0, 0.0, 0.0, 1.0)}])
        payload = build_payload2(s, build_type_section(s))
        ground_mad = work_dir / f"ground_{stem}.MAD"
        ground_mad.write_bytes(build_marc(payload))

        # Merge into cur_mad, replacing any existing body matching stem if present.
        out_mad = work_dir / f"merged_{stem}.MAD"
        mad_import.import_native_bodies(
            authored_mad=cur_mad,
            native_mad=ground_mad,
            source_body_indices=[0],
            out=out_mad,
            body_names={0: body_name},
        )
        cur_mad = out_mad
        rebuilt_bodies.append({"body": body_name, "vertices": len(all_verts), "triangles": len(all_tris)})

    return cur_mad.read_bytes(), {"rebuilt_bodies": rebuilt_bodies}
