"""Bounded native FMB vertex XYZ edits using the retained source-owned FMB tool.

This is a *geometry* writer for a disposable FMB copy, not an EDF6 gameplay,
collision MAD, NAV, or editor-gesture qualification. Its default mode preserves
every source record except explicitly addressed XYZ bytes in decoded CMPL leaves.
Source-checked normal and bbox-tree reconstruction are separate opt-in modes.
Original source bytes are never overwritten.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import concurrent.futures.process
import copy
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import struct
import sys


DEPENDENCY_SOURCES_FORMAT = "edf6_native_fmb_dependency_sources_v1"
DEPENDENCY_RECEIPT_FORMAT = "edf6_native_fmb_dependency_invalidation_v1"
DEPENDENCY_ROLES = ("collision_mad", "navigation_hkt", "navigation_nvmd")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _source_bound_dependencies(source: Path, expected_sha: str,
                               manifest_path: Path) -> dict:
    """Read-only SHA-pinned physical owners, before any edited FMB is written.

    Explicit per-source bindings are required: HEIGEN outer FMBs share one
    physical MAD owner and cannot safely infer it by replacing .FMB with .MAD.
    This validates identity, not original Havok/NAV semantics or rebuilt data.
    """
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    if not isinstance(manifest, dict) or set(manifest) != {
            "format", "source_fmb_name", "source_fmb_sha256", "companions"}:
        raise ValueError("unsupported FMB companion dependency source manifest")
    if (manifest["format"] != DEPENDENCY_SOURCES_FORMAT or
            manifest["source_fmb_name"] != source.name or
            manifest["source_fmb_sha256"] != expected_sha.lower()):
        raise ValueError("FMB companion dependency source identity mismatch")
    rows = manifest["companions"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
        raise ValueError("FMB companion dependency list is missing or oversized")
    parsed, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"role", "path", "sha256"}:
            raise ValueError("invalid FMB companion dependency entry")
        role, path_string, expected = row["role"], row["path"], row["sha256"]
        if (role not in DEPENDENCY_ROLES or not isinstance(path_string, str) or
                not isinstance(expected, str) or len(expected) != 64 or
                expected != expected.lower() or
                any(c not in "0123456789abcdef" for c in expected)):
            raise ValueError("unsupported FMB companion role, path or SHA-256")
        path = Path(path_string)
        if not path.is_absolute() or not path.is_file() or path.resolve() == source.resolve():
            raise ValueError("FMB companion must be an existing separate absolute file")
        suffix = {"collision_mad": ".MAD", "navigation_hkt": ".HKT",
                  "navigation_nvmd": ".NVMD"}[role]
        if not path.name.upper().endswith(suffix):
            raise ValueError("FMB companion extension disagrees with declared role")
        identity = (role, path.name)
        if identity in seen:
            raise ValueError("duplicate native FMB companion dependency")
        seen.add(identity)
        if _sha256_file(path) != expected:
            raise ValueError("FMB companion SHA-256 drift: " + path.name)
        parsed.append({"role": role, "name": path.name, "sha256": expected,
                       "bytes": path.stat().st_size,
                       "status": "STALE_AFTER_FMB_GEOMETRY_CHANGE"})
    if sum(row["role"] == "collision_mad" for row in parsed) != 1:
        raise ValueError("exactly one source-bound physical MAD owner required")
    hkt = {row["name"][:-4] for row in parsed if row["role"] == "navigation_hkt"}
    nvmd = {row["name"][:-5] for row in parsed if row["role"] == "navigation_nvmd"}
    if hkt != nvmd:
        raise ValueError("NAV HKT and NVMD companion pairs must match")
    return {"source_fmb_name": source.name,
            "source_fmb_sha256": expected_sha.lower(),
            "companions": sorted(parsed, key=lambda item: (item["role"], item["name"])),
            "nav_binding_complete": bool(hkt)}


def _geometry_dependency_invalidation(bound: dict, output: Path,
                                      output_sha256: str) -> dict:
    """Machine-readable stale owner graph; never marks game-ready output."""
    return {
        "format": DEPENDENCY_RECEIPT_FORMAT,
        "source_fmb": {"name": bound["source_fmb_name"],
                       "sha256": bound["source_fmb_sha256"]},
        "edited_fmb": {"name": output.name, "sha256": output_sha256},
        "collision_state": "STALE_REBUILD_REQUIRED",
        "navigation_state": ("STALE_REBUILD_REQUIRED" if bound["nav_binding_complete"]
                             else "NOT_BOUND_REQUIRES_QUALIFICATION"),
        "companions": bound["companions"],
        "edf6_game_qualified": False,
        "publish_ready": False,
    }


FMB_HEADER = struct.Struct("<11I")
HEIGHT_POINTS_FORMAT = "edf6_native_field_height_points_v1"


def _source_tail(tool, original, source: bytes) -> bytes:
    """Bytes after the canonical layout, kept verbatim (F2, retail Field FMBs).

    Retail open-Field FMBs (IG_HEIGEN507, BASE502, KAIGAN502, SANGAKU506) end with a
    1.6-2.1 KB UTF-16 vegetation/scatter name table after the chunk table, which the
    canonical source-topology writer does not model. Records in the aux section point
    into it with *self-relative* offsets, so the whole aux..EOF block may move as one
    unit but must stay byte-identical. Anything else than an exact prefix is refused.
    """
    noop = tool.rebuild_source_topology(original, lambda _i, stream: stream)
    if noop == source:
        return b""
    if len(noop) < len(source) and source.startswith(noop):
        return source[len(noop):]
    raise ValueError("canonical source no-op is not byte-exact")


def _verify_tail_block(source: bytes, output: bytes, tail: bytes) -> None:
    if not tail:
        return
    if not output.endswith(tail):
        raise ValueError("FMB trailing name table was not preserved")
    src_aux = FMB_HEADER.unpack_from(source, 0)[5]
    out_aux = FMB_HEADER.unpack_from(output, 0)[5]
    if source[src_aux:] != output[out_aux:]:
        raise ValueError("FMB aux..EOF block changed; self-relative name offsets would break")


def load_canonical_tool(tool_root: Path):
    """Load the already-maintained fmb_tool + cmpl_tool, never shadow their parsers."""
    root = tool_root.resolve()
    if not (root / "fmb_tool.py").is_file() or not (root / "cmpl_tool.py").is_file():
        raise ValueError("canonical fmb_tool.py and cmpl_tool.py are required")
    spec = importlib.util.spec_from_file_location("nat14_canonical_fmb_tool", root / "fmb_tool.py")
    if spec is None or spec.loader is None:
        raise ValueError("cannot import canonical FMB tool")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    # Its folder has a cmpl_tool.py of its own, older than the compiler's (compress_exact there fails). It must not stay
    # on the path or in sys.modules: a texture edit after a terrain edit of the same build would import it.
    # fmb_tool.py adds its folder too, and worker processes get a copy of this path: put back the whole list.
    codec = sys.modules.get("cmpl_tool")
    path = list(sys.path)
    sys.path.insert(0, str(root))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = path
        if codec is None:
            sys.modules.pop("cmpl_tool", None)
    module.cmpl_decompress = _remembering(module.cmpl_decompress)
    return module


# Leaf streams repeat many times in one build and the codec is pure Python: remember results.
_DECODED: dict[bytes, bytes] = {}
_WORKER_TOOL = None


def _remembering(decompress):
    def call(stream):
        key = bytes(stream)
        out = _DECODED.get(key)
        if out is None:
            out = _DECODED[key] = bytes(decompress(key))
        return out
    return call


def _worker_start(tool_root: str) -> None:
    global _WORKER_TOOL
    _WORKER_TOOL = load_canonical_tool(Path(tool_root))


def _worker_decode(stream: bytes) -> bytes:
    return _WORKER_TOOL.cmpl_decompress(stream)


def _in_parallel(function, items: list, initializer=None, initargs=()) -> list:
    """map() on several processes. Anything wrong with the pool falls back to this process."""
    workers = min(len(items), max(1, (os.cpu_count() or 2) - 2), 12)
    if workers > 1:
        try:
            with concurrent.futures.ProcessPoolExecutor(workers, initializer=initializer, initargs=initargs) as pool:
                return list(pool.map(function, items))
        except (concurrent.futures.process.BrokenProcessPool, OSError, RuntimeError):
            pass
    if initializer is not None:
        initializer(*initargs)
    return [function(item) for item in items]


def decode_leaves(tool, streams: list) -> None:
    """Fill the decoded-leaf memory; used before a whole terrain is read."""
    missing = [s for s in dict.fromkeys(bytes(s) for s in streams) if s not in _DECODED]
    if len(missing) >= 16 and getattr(tool, "__file__", None):
        for stream, decoded in zip(missing, _in_parallel(_worker_decode, missing, _worker_start, (str(Path(tool.__file__).parent),))):
            _DECODED[stream] = decoded


def _encode_leaf(decoded: bytes) -> bytes:
    """CMPL-encode an edited leaf with the retained CompilerRuntime encoder.

    `compress_exact` reproduces retail leaf streams byte for byte (IG_HEIGEN507) and is the
    encoder of the R2H FMB that was accepted in the game; literal-only streams were never run.
    It is loaded by path because `cmpl_tool` in the canonical FMB tool folder has the same
    module name (and a broken `compress_exact`).
    """
    name = "edf6_compiler_runtime_cmpl_tool"
    module = sys.modules.get(name)
    if module is None:
        path = (Path(__file__).resolve().parents[2] / "Source" / "Backend" / "edf6_map_tools" / "Backend" /
                "Backends" / "full_map_v3" / "CompilerRuntime" / "cmpl_tool.py")
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ValueError("cannot import the retained CMPL encoder")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module.compress_exact(decoded)


def _cross(a, b, c):
    u = tuple(b[i] - a[i] for i in range(3))
    v = tuple(c[i] - a[i] for i in range(3))
    return (u[1] * v[2] - u[2] * v[1],
            u[2] * v[0] - u[0] * v[2],
            u[0] * v[1] - u[1] * v[0])


def _geometry(dec: bytes):
    if len(dec) < 0x6C or struct.unpack_from("<I", dec, 0)[0] != 1:
        raise ValueError("not a measured native FMB leaf")
    triangles, vertices, vertex_off, descriptors, desc = struct.unpack_from("<5I", dec, 0x1C)
    if (descriptors != 1 or not 0 < triangles < 10_000_000 or
            not 0 < vertices <= 65535 or vertex_off + vertices * 24 > len(dec) or
            desc + 12 > len(dec)):
        raise ValueError("unsupported native leaf vertex layout")
    _width, index_count, index_rel = struct.unpack_from("<3I", dec, desc)
    index_off = desc + index_rel
    if index_count != triangles * 3 or index_off + index_count * 2 > len(dec):
        raise ValueError("unsupported native triangle index span")
    indices = struct.unpack_from(f"<{index_count}H", dec, index_off)
    if any(index >= vertices for index in indices):
        raise ValueError("triangle references missing vertex")
    xyz = [struct.unpack_from("<3f", dec, vertex_off + i * 24) for i in range(vertices)]
    return vertex_off, xyz, indices


def _unit_face_normal(a, b, c):
    # Original CAVE503 vertex normals follow the *opposite* face-index winding.
    # The mean is taken over unit face normals, not area-weighted faces.
    normal = _cross(a, b, c)
    length_sq = sum(value * value for value in normal)
    if length_sq < 1e-14:
        return None
    scale = -1.0 / math.sqrt(length_sq)
    return tuple(value * scale for value in normal)


def _normalized_sum(values):
    length_sq = sum(value * value for value in values)
    if length_sq < 1e-14:
        return None
    length = math.sqrt(length_sq)
    return tuple(value / length for value in values)


def rebuild_impacted_native_normals(geometry: dict, selected: dict,
                                    decoded_edits: dict) -> dict:
    """Rebuild normals touched by an XYZ edit, across *all* source XYZ owners.

    The original CAVE503 source shows that the second float3 of every 24-byte
    vertex is a unit normal averaged over adjacent *unit* face normals, with
    opposite index winding.  This is an opt-in and source-checked operation:
    reject any affected neighborhood whose *original* normals do not already
    reproduce the measured rule.  This matters at hard edges and unusual native
    normal groups, where geometrically equal XYZ must not be blindly smoothed.

    The FMB tree, Mass, collision MAD and NAV are not modified here.
    """
    if not selected:
        raise ValueError("normal rebuild requires a source XYZ edit")
    original_keys = {}
    all_owners = {}
    for directory, (_leaf, decoded, offset, points, _indices) in geometry.items():
        for vertex in range(len(points)):
            key = bytes(decoded[offset + 24 * vertex:offset + 24 * vertex + 12])
            original_keys[(directory, vertex)] = key
            all_owners.setdefault(key, []).append((directory, vertex))

    # Position identity and smoothing groups stay anchored to original source
    # keys throughout the transaction.  Do not merge distinct original keys.
    for (_directory, _vertex), (old_key, new_key) in selected.items():
        if new_key in all_owners and new_key != old_key:
            raise ValueError("edited XYZ would merge distinct original normal owners")

    # Any changed triangle affects the normals of all three corners, including
    # source-XYZ duplicates located in different compressed FMB leaves.
    impacted = set()
    affected_faces = 0
    for directory, (_leaf, _decoded, _offset, _points, indices) in geometry.items():
        changed_vertices = {v for (d, v) in selected if d == directory}
        if not changed_vertices:
            continue
        for at in range(0, len(indices), 3):
            face = indices[at:at + 3]
            if changed_vertices.intersection(face):
                impacted.update(original_keys[(directory, vertex)] for vertex in face)
                affected_faces += 1
    if not impacted or affected_faces == 0:
        raise ValueError("normal rebuild found no changed source triangles")

    before_sums = {key: [0.0, 0.0, 0.0] for key in impacted}
    after_sums = {key: [0.0, 0.0, 0.0] for key in impacted}
    changed_xyz = {identity: struct.unpack("<3f", pair[1])
                   for identity, pair in selected.items()}
    for directory, (_leaf, _decoded, _offset, points, indices) in geometry.items():
        for at in range(0, len(indices), 3):
            face = indices[at:at + 3]
            keys = [original_keys[(directory, vertex)] for vertex in face]
            if not any(key in impacted for key in keys):
                continue
            old_normal = _unit_face_normal(*(points[vertex] for vertex in face))
            new_normal = _unit_face_normal(
                *(changed_xyz.get((directory, vertex), points[vertex]) for vertex in face))
            if old_normal is None or new_normal is None:
                raise ValueError("normal rebuild encountered a degenerate source neighborhood")
            for key in keys:
                if key not in impacted:
                    continue
                prior = before_sums[key]
                later = after_sums[key]
                for axis in range(3):
                    prior[axis] += old_normal[axis]
                    later[axis] += new_normal[axis]

    changed_groups = 0
    changed_normals = 0
    normal_only_leaves = set()
    for key in impacted:
        old = _normalized_sum(before_sums[key])
        new = _normalized_sum(after_sums[key])
        if old is None or new is None:
            raise ValueError("normal rebuild has no valid source tangent neighborhood")
        group_changed = False
        for directory, vertex in all_owners[key]:
            _leaf, original_decoded, offset, _points, _indices = geometry[directory]
            at = offset + 24 * vertex + 12
            source_normal = struct.unpack_from("<3f", original_decoded, at)
            if math.dist(source_normal, old) > 1e-4:
                raise ValueError("original native normal differs from face-average rule; edit refused")
            # Retain original stored bytes if this smooth normal is unchanged
            # within the source's 6-decimal observed quantization.
            if math.dist(source_normal, new) <= 1e-5:
                continue
            patched = decoded_edits.setdefault(directory, bytearray(original_decoded))
            patched[at:at + 12] = struct.pack("<3f", *new)
            if directory not in {d for d, _v in selected}:
                normal_only_leaves.add(directory)
            group_changed = True
            changed_normals += 1
        if group_changed:
            changed_groups += 1
    return {"normals_rebuilt": True,
            "normal_groups_validated": len(impacted),
            "normal_groups_changed": changed_groups,
            "normal_vertices_changed": changed_normals,
            "normal_only_leaves": len(normal_only_leaves),
            "normal_source_reconstruction_tolerance": 1e-4,
            "normal_rule": "source-checked_opposite_unit_face_average"}


def _bboxes_verified(gate: dict) -> bool:
    """Every tree bbox is the merge of its children; a single-leaf FMB has no tree record to check."""
    return bool(gate.get("valid_postorder")) and (gate.get("bbox_match_ratio") == 1.0 or gate.get("bbox_components_checked") == 0)


def rebuild_source_bbox_tree(original, geometry: dict, decoded_edits: dict, tool):
    """Rebound edited FMB leaves and their postorder ancestors, source-first.

    Reuse the original canonical source-topology writer and its measured tree
    merge rule.  Only XYZ extrema of edited decoded leaves can justify a leaf
    bbox change.  All untouched tree records and opaque sections stay exact.
    This does *not* rebuild MAD broadphase, NAV or world gameplay collision.
    """
    gate = tool.verify_tree(original)
    if not _bboxes_verified(gate):
        raise ValueError("source FMB bbox merge identity is not fully verified")
    edited = copy.copy(original)
    edited.records = [copy.copy(record) for record in original.records]
    bbox_changed = set()
    stack = []
    for rec in edited.records:
        if rec.kind == "W":
            if rec.dir_index in decoded_edits:
                _leaf, _before_dec, original_off, original_xyz, _indices = geometry[rec.dir_index]
                changed_dec = decoded_edits[rec.dir_index]
                vertex_off, changed_xyz, _changed_indices = _geometry(changed_dec)
                if vertex_off != original_off or len(changed_xyz) != len(original_xyz):
                    raise ValueError("rebound FMB decoded geometry layout changed")
                old_box = rec.bbox
                if old_box is None:
                    raise ValueError("native leaf has no source bbox")
                new_bbox = []
                extrema_changed = False
                for axis in range(3):
                    old_min = min(p[axis] for p in original_xyz)
                    old_max = max(p[axis] for p in original_xyz)
                    if (abs(old_box[axis] - old_box[axis + 3] - old_min) > 1e-3 or
                            abs(old_box[axis] + old_box[axis + 3] - old_max) > 1e-3):
                        raise ValueError("source leaf bbox does not match original geometry")
                    minimum = min(p[axis] for p in changed_xyz)
                    maximum = max(p[axis] for p in changed_xyz)
                    if (minimum, maximum) != (old_min, old_max):
                        extrema_changed = True
                    if not all(math.isfinite(value) for value in (minimum, maximum)):
                        raise ValueError("rebound FMB leaf extrema are not finite")
                    center = struct.unpack("<f", struct.pack("<f", (minimum + maximum) / 2))[0]
                    half = struct.unpack("<f", struct.pack("<f", (maximum - minimum) / 2))[0]
                    if (not math.isfinite(center) or not math.isfinite(half) or half < 0 or
                            abs(center - half - minimum) > 1e-3 or
                            abs(center + half - maximum) > 1e-3):
                        raise ValueError("new leaf AABB is not representable within native tolerance")
                    new_bbox.append((center, half))
                if not extrema_changed:
                    stack.append((rec.bbox, False))
                    continue
                candidate = tuple(v[0] for v in new_bbox) + tuple(v[1] for v in new_bbox)
                if candidate != old_box:
                    rec.bbox = candidate
                    bbox_changed.add(rec.dir_index)
            stack.append((rec.bbox, rec.dir_index in bbox_changed))
        elif rec.kind == "T":
            if len(stack) < 2:
                raise ValueError("rebound FMB postorder stack underflow")
            right, left = stack.pop(), stack.pop()
            if left[1] or right[1]:
                merged = tuple(struct.unpack("<f", struct.pack("<f", value))[0]
                               for value in tool.merge_bbox(left[0], right[0]))
                if not all(math.isfinite(value) for value in merged) or any(
                        value < 0 for value in merged[3:]):
                    raise ValueError("rebound FMB parent bbox is invalid")
                if len(rec.raw) < 28:
                    raise ValueError("rebound FMB parent record is truncated")
                if merged != rec.bbox:
                    opaque = bytearray(rec.raw)
                    struct.pack_into("<6f", opaque, 4, *merged)
                    rec.raw = bytes(opaque)
                    rec.bbox = merged
                    bbox_changed.add(rec.dir_index)
                stack.append((rec.bbox, True))
            else:
                stack.append((rec.bbox, False))
        else:
            raise ValueError("rebound FMB encountered an unknown tree record")
    if len(stack) != 1:
        raise ValueError("rebound FMB final tree stack is not singular")
    return edited, bbox_changed


def resolve_scene_intent(raw: bytes, tool, intent: dict, source_sha256: str):
    """Bind a Godot Field ArrayMesh vertex action to its original FMB record.

    The production importer already exposes wrapper_ordinal, directory_index,
    chunk and surface. Recheck that mapping against source directory order, not
    against an assumed direct surface-index=directory-index identity.
    """
    if not isinstance(intent, dict) or intent.get("format") != "edf6_native_field_xyz_action_v1":
        raise ValueError("not a supported native Field XYZ scene intent")
    if intent.get("source_fmb_sha256") != source_sha256.lower():
        raise ValueError("scene FMB source SHA-256 mismatch")
    location = intent.get("source_surface")
    if not isinstance(location, dict):
        raise ValueError("scene Field source surface receipt missing")
    keys = ("wrapper_ordinal", "fmb_directory_index", "chunk", "surface")
    if any(type(location.get(k)) is not int for k in keys):
        raise ValueError("scene Field surface receipt has invalid source indices")
    ordinal, directory, chunk, surface = (location[k] for k in keys)
    if ordinal < 0 or chunk != ordinal // 128 or surface != ordinal % 128:
        raise ValueError("scene Field surface location does not match native chunk layout")
    vertex = intent.get("vertex_index")
    if type(vertex) is not int or vertex < 0:
        raise ValueError("scene vertex index is not a nonnegative integer")
    old, new = intent.get("original_xyz"), intent.get("edited_xyz")
    if (not all(isinstance(p, list) and len(p) == 3 for p in (old, new)) or
            not all(type(x) in (int, float) and math.isfinite(x) for p in (old, new) for x in p)):
        raise ValueError("scene vertex XYZ records must be three finite numbers")
    parsed = tool.parse_fmb(raw)
    wrappers = [rec for rec in parsed.records if rec.kind == "W"]
    if ordinal >= len(wrappers) or wrappers[ordinal].dir_index != directory:
        raise ValueError("scene surface owner is inconsistent with source FMB directory")
    decoded = tool.cmpl_decompress(wrappers[ordinal].stream)
    off, points, _indices = _geometry(decoded)
    if vertex >= len(points):
        raise ValueError("scene vertex index is outside the source FMB leaf")
    if struct.pack("<3f", *old) != decoded[off + vertex * 24:off + vertex * 24 + 12]:
        raise ValueError("scene original vertex XYZ does not match source FMB")
    return directory, vertex, tuple(new)


def edit_one_vertex(source: bytes, tool, directory_index: int, vertex_index: int,
                    position: tuple[float, float, float], expected_sha256: str,
                    rebuild_normals: bool = False,
                    rebuild_bbox: bool = False) -> tuple[bytes, dict]:
    """Change one source vertex while preserving source topology.

    Fails closed for source drift, multi-owner positions, degenerate/flipped
    incident faces and any non-target decoded differences. Extrema/bounds changes
    require the explicit bbox reconstruction option.
    """
    if rebuild_normals or rebuild_bbox:
        output, receipt = edit_coordinated_vertices(
            source, tool, [(directory_index, vertex_index, position)],
            expected_sha256, rebuild_normals=rebuild_normals,
            rebuild_bbox=rebuild_bbox, allow_single=True)
        entry = receipt["edits"][0]
        receipt.update({"directory_index": directory_index,
                        "vertex_index": vertex_index,
                        "old_xyz": entry["old_xyz"],
                        "new_xyz": entry["new_xyz"]})
        return output, receipt
    if _digest(source) != expected_sha256.lower():
        raise ValueError("source FMB SHA-256 mismatch")
    if len(position) != 3 or not all(math.isfinite(x) for x in position):
        raise ValueError("XYZ must be three finite numbers")
    try:
        target_bytes = struct.pack("<3f", *position)
    except (OverflowError, struct.error) as exc:
        raise ValueError("XYZ cannot be represented as native float32") from exc
    position = struct.unpack("<3f", target_bytes)

    original = tool.parse_fmb(source)
    if original.version != 272 or not tool.verify_tree(original)["valid_postorder"]:
        raise ValueError("not a verified native FMB topology")
    tail = _source_tail(tool, original, source)
    leaves = [record for record in original.records if record.kind == "W"]
    selected = next((record for record in leaves if record.dir_index == directory_index), None)
    if selected is None:
        raise ValueError("directory index does not select an FMB leaf")
    decoded = tool.cmpl_decompress(selected.stream)
    vertex_off, xyz, indices = _geometry(decoded)
    if not 0 <= vertex_index < len(xyz):
        raise ValueError("vertex index outside selected source leaf")
    old = xyz[vertex_index]
    if struct.pack("<3f", *old) == target_bytes:
        raise ValueError("requested geometry edit is a no-op")

    # Native wrapper bounds are center +/- half-extents, not min + extents.
    bounds = selected.bbox
    for axis in range(3):
        lo = min(p[axis] for p in xyz)
        hi = max(p[axis] for p in xyz)
        if not lo < old[axis] < hi:
            raise ValueError("editing an original leaf extremum requires a bbox-tree writer")
        if not lo <= position[axis] <= hi:
            raise ValueError("XYZ would change leaf extrema; bbox-tree rebuild required")
        if not (bounds[axis] - bounds[axis + 3] - 1e-3 <= position[axis] <=
                bounds[axis] + bounds[axis + 3] + 1e-3):
            raise ValueError("XYZ would escape source wrapper bounds")

    # Refuse a source vertex with multiple owners until seamless edits are wired.
    old_bytes = struct.pack("<3f", *old)
    owners = 0
    for leaf in leaves:
        stream = decoded if leaf is selected else tool.cmpl_decompress(leaf.stream)
        other_off, points, _indices = _geometry(stream)
        owners += sum(stream[other_off + i * 24:other_off + i * 24 + 12] == old_bytes
                      for i in range(len(points)))
        if owners > 1:
            raise ValueError("vertex is shared across FMB owners; coordinated edit required")
    if owners != 1:
        raise ValueError("target vertex source identity missing")

    changed_faces = 0
    for offset in range(0, len(indices), 3):
        face = indices[offset:offset + 3]
        if vertex_index not in face:
            continue
        before = _cross(*(xyz[i] for i in face))
        after = _cross(*(position if i == vertex_index else xyz[i] for i in face))
        before2 = sum(x * x for x in before)
        after2 = sum(x * x for x in after)
        if before2 < 1e-12 or after2 < before2 * 0.05 or sum(a*b for a, b in zip(before, after)) <= 0:
            raise ValueError("geometry edit degenerates or reverses an incident triangle")
        changed_faces += 1
    if not changed_faces:
        raise ValueError("vertex is not used by any triangle")

    changed_dec = bytearray(decoded)
    changed_dec[vertex_off + vertex_index * 24:vertex_off + vertex_index * 24 + 12] = target_bytes
    new_stream = _encode_leaf(bytes(changed_dec))
    if tool.cmpl_decompress(new_stream) != changed_dec:
        raise ValueError("CMPL geometry encode/decode changed decoded bytes")
    result = tool.rebuild_source_topology(
        original, lambda index, stream: new_stream if index == directory_index else stream) + tail
    _verify_tail_block(source, result, tail)
    reparsed = tool.parse_fmb(result)
    if not tool.verify_tree(reparsed)["valid_postorder"]:
        raise ValueError("modified FMB tree is structurally invalid")
    if tool._trailing_sections(reparsed) != tool._trailing_sections(original):
        raise ValueError("FMB trailing sections changed")
    for before, after in zip(original.records, reparsed.records):
        if before.kind != after.kind or before.bbox != after.bbox:
            raise ValueError("FMB directory topology or bounds changed")
        if before.dir_index == directory_index:
            if tool.cmpl_decompress(after.stream) != changed_dec:
                raise ValueError("edited leaf was not preserved after FMB rebuild")
        elif before.kind == "W" and before.stream != after.stream:
            raise ValueError("untargeted leaf compression stream changed")
        elif before.kind != "W" and before.raw != after.raw:
            raise ValueError("untargeted FMB tree/opaque record changed")

    return result, {"source_sha256": expected_sha256.lower(), "output_sha256": _digest(result),
                    "directory_index": directory_index, "vertex_index": vertex_index,
                    "old_xyz": old, "new_xyz": position, "incident_triangles": changed_faces,
                    "source_bytes": len(source), "output_bytes": len(result),
                    "other_leaves_unchanged": len(leaves) - 1,
                    "collision_mad_modified": False, "normals_rebuilt": False,
                    "edf6_game_qualified": False}


NORMAL_MATCH = 1e-3
VERTICAL_TRIANGLE = 1e-4  # squared cosine: steeper than 89.4 degrees counts as vertical


def _corner_angles(a, b, c) -> tuple[float, float, float]:
    out = []
    for p, q, r in ((a, b, c), (b, c, a), (c, a, b)):
        u = tuple(q[i] - p[i] for i in range(3))
        v = tuple(r[i] - p[i] for i in range(3))
        d = math.sqrt(sum(x * x for x in u) * sum(x * x for x in v))
        out.append(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(u, v)) / d))) if d > 0.0 else 0.0)
    return tuple(out)


def _rotate_between(vector, old, new):
    """Rotate `vector` by the shortest rotation that takes unit `old` to unit `new`."""
    c = sum(x * y for x, y in zip(old, new))
    if c <= -0.9999:
        return new
    k = (old[1] * new[2] - old[2] * new[1], old[2] * new[0] - old[0] * new[2], old[0] * new[1] - old[1] * new[0])
    kxv = (k[1] * vector[2] - k[2] * vector[1], k[2] * vector[0] - k[0] * vector[2], k[0] * vector[1] - k[1] * vector[0])
    kv = sum(x * y for x, y in zip(k, vector)) / (1.0 + c)
    out = tuple(vector[i] * c + kxv[i] + k[i] * kv for i in range(3))
    size = math.sqrt(sum(x * x for x in out))
    return tuple(x / size for x in out) if size > 0.0 else new


def rebuild_height_edit_normals(geometry: dict, selected: dict, decoded_edits: dict) -> dict:
    """Normals after a height edit, for the two rules measured on the game's terrains (2026-11-29).

    A terrain stores the average of the adjacent unit face normals over the whole FMB, either
    unweighted (HEIGEN507, SANGAKU506) or weighted by the corner angle (BASE502, HEIGEN601,
    KAIGAN502, STEEPCOAST, MOUNTAINVILLAGE). The rule that explains more of the edited
    neighbourhood is used. A stored normal it does not explain (hard edge, distant-terrain
    border, HAIKYO602) is turned by the same rotation as the rule's normal, so its offset from
    the rule is kept. Normals of untouched triangles keep their bytes.
    """
    changed_xyz = {identity: struct.unpack("<3f", pair[1]) for identity, pair in selected.items()}
    changed_by_leaf: dict = {}
    for directory, vertex in selected:
        changed_by_leaf.setdefault(directory, set()).add(vertex)
    impacted = set()
    for directory, changed in changed_by_leaf.items():
        _leaf, decoded, offset, _points, indices = geometry[directory]
        for at in range(0, len(indices), 3):
            face = indices[at:at + 3]
            if not changed.isdisjoint(face):
                impacted.update(bytes(decoded[offset + 24 * v:offset + 24 * v + 12]) for v in face)
    if not impacted:
        raise ValueError("normal rebuild found no changed source triangles")
    sums = {key: [[0.0] * 3 for _ in range(4)] for key in impacted}  # unit before/after, angle before/after
    owners: dict = {key: [] for key in impacted}
    for directory, (_leaf, decoded, offset, points, indices) in geometry.items():
        local = {}
        for vertex in range(len(points)):
            key = bytes(decoded[offset + 24 * vertex:offset + 24 * vertex + 12])
            if key in sums:
                local[vertex] = key
                owners[key].append((directory, vertex))
        if not local:
            continue
        for at in range(0, len(indices), 3):
            face = indices[at:at + 3]
            if not (face[0] in local or face[1] in local or face[2] in local):
                continue
            old = [points[v] for v in face]
            new = [changed_xyz.get((directory, v), points[v]) for v in face]
            for slot, corners in ((0, old), (1, new)):
                normal = _unit_face_normal(*corners)
                if normal is None:
                    continue  # a degenerate source triangle has no direction
                for v, angle in zip(face, _corner_angles(*corners)):
                    key = local.get(v)
                    if key is None:
                        continue
                    rows = sums[key]
                    for axis in range(3):
                        rows[slot][axis] += normal[axis]
                        rows[2 + slot][axis] += normal[axis] * angle
    normals: dict = {}
    explained = [0, 0]
    total = 0
    for key, rows in sums.items():
        computed = [_normalized_sum(r) for r in rows]
        normals[key] = computed
        for directory, vertex in owners[key]:
            _leaf, decoded, offset, _points, _indices = geometry[directory]
            stored = struct.unpack_from("<3f", decoded, offset + 24 * vertex + 12)
            total += 1
            for rule in (0, 1):
                before = computed[2 * rule]
                explained[rule] += before is not None and math.dist(stored, before) <= NORMAL_MATCH
    rule = 1 if explained[1] > explained[0] else 0
    changed_normals = rotated = 0
    normal_only_leaves = set()
    for key, computed in normals.items():
        old, new = computed[2 * rule], computed[2 * rule + 1]
        if old is None or new is None or math.dist(old, new) <= 1e-5:
            continue
        for directory, vertex in owners[key]:
            _leaf, decoded, offset, _points, _indices = geometry[directory]
            at = offset + 24 * vertex + 12
            stored = struct.unpack_from("<3f", decoded, at)
            if math.dist(stored, old) <= NORMAL_MATCH:
                target = new
            else:
                target = _rotate_between(stored, old, new)
                rotated += 1
            decoded_edits.setdefault(directory, bytearray(decoded))[at:at + 12] = struct.pack("<3f", *target)
            if directory not in changed_by_leaf:
                normal_only_leaves.add(directory)
            changed_normals += 1
    return {"normals_rebuilt": True,
            "normal_groups_validated": len(impacted),
            "normal_vertices_changed": changed_normals,
            "normal_vertices_rotated": rotated,
            "normal_vertices_explained": {"unit": explained[0], "angle": explained[1], "of": total},
            "normal_only_leaves": len(normal_only_leaves),
            "normal_rule": ("angle" if rule else "unit") + "_face_average"}


def edit_coordinated_vertices(source: bytes, tool, edits: list[tuple[int, int, tuple]],
                              expected_sha256: str, rebuild_normals: bool = False,
                              rebuild_bbox: bool = False,
                              allow_single: bool = False,
                              max_edits: int = 1024,
                              heights_only: bool = False,
                              measured_normals: bool = False) -> tuple[bytes, dict]:
    """Atomically update an entire source-position ownership set, possibly across leaves.

    Use the existing canonical FMB codec, never independently infer its tree.
    Each source location must be supplied by a source-bound scene intent. Reject
    missing seam owners, mismatched new seam positions, degenerate triangles,
    and source drift. Leaf extrema changes need explicit bbox reconstruction.
    """
    if _digest(source) != expected_sha256.lower():
        raise ValueError("source FMB SHA-256 mismatch")
    if not (1 if allow_single else 2) <= len(edits) <= max_edits:
        raise ValueError(f"coordinated edit requires {1 if allow_single else 2}..{max_edits} source vertices")
    original = tool.parse_fmb(source)
    if original.version != 272 or not tool.verify_tree(original)["valid_postorder"]:
        raise ValueError("not a verified native FMB topology")
    tail = _source_tail(tool, original, source)
    leaves = [record for record in original.records if record.kind == "W"]
    geometry = {}
    owners = {}
    for leaf in leaves:
        decoded = tool.cmpl_decompress(leaf.stream)
        vertex_off, points, indices = _geometry(decoded)
        geometry[leaf.dir_index] = (leaf, decoded, vertex_off, points, indices)
        for idx in range(len(points)):
            key = decoded[vertex_off + 24 * idx:vertex_off + 24 * idx + 12]
            owners.setdefault(key, set()).add((leaf.dir_index, idx))

    selected = {}
    for directory, vertex, target in edits:
        if type(directory) is not int or type(vertex) is not int or directory not in geometry:
            raise ValueError("invalid coordinated source leaf/vertex identity")
        leaf, decoded, vertex_off, points, _indices = geometry[directory]
        if not 0 <= vertex < len(points) or (directory, vertex) in selected:
            raise ValueError("coordinated vertex is missing or duplicated")
        if len(target) != 3 or not all(type(x) in (int, float) and math.isfinite(x) for x in target):
            raise ValueError("coordinated XYZ must contain finite numbers")
        try:
            new_bytes = struct.pack("<3f", *target)
        except (OverflowError, struct.error) as exc:
            raise ValueError("coordinated XYZ is outside native float32") from exc
        old_bytes = decoded[vertex_off + vertex * 24:vertex_off + vertex * 24 + 12]
        if old_bytes == new_bytes:
            raise ValueError("coordinated vertex edit is a no-op")
        selected[(directory, vertex)] = (old_bytes, new_bytes)

    # Never leave a duplicate source XYZ in a different wrapper/leaf behind.
    # Identical original positions must get identical final float32 bytes.
    shared_groups = 0
    for old_bytes in {old for old, _new in selected.values()}:
        required = owners[old_bytes]
        if not required.issubset(selected):
            raise ValueError("shared source XYZ has unedited owners; coordinated edit required")
        if len({selected[key][1] for key in required}) != 1:
            raise ValueError("shared source XYZ owners would split apart")
        if len(required) > 1:
            shared_groups += 1

    changed_decoded = {}
    receipt_edits = []
    total_faces = 0
    for directory, (leaf, decoded, vertex_off, points, indices) in geometry.items():
        local = {vertex: change for (leaf_index, vertex), change in selected.items()
                 if leaf_index == directory}
        if not local:
            continue
        updated = list(points)
        for vertex, (_old_bytes, new_bytes) in local.items():
            new = struct.unpack("<3f", new_bytes)
            old = points[vertex]
            # Without an explicit bbox rebuild, preserve original extrema and
            # the entire source-owned postorder broadphase tree.
            if not rebuild_bbox:
                for axis in range(3):
                    if not min(p[axis] for p in points) < old[axis] < max(p[axis] for p in points):
                        raise ValueError("edited vertex touches leaf extremum; bbox tree writer required")
                    if not (leaf.bbox[axis] - leaf.bbox[axis + 3] - 1e-3 <= new[axis] <=
                            leaf.bbox[axis] + leaf.bbox[axis + 3] + 1e-3):
                        raise ValueError("coordinated edit escapes source wrapper bounds")
            updated[vertex] = new
        if not rebuild_bbox:
            for axis in range(3):
                if (min(p[axis] for p in points) != min(p[axis] for p in updated) or
                        max(p[axis] for p in points) != max(p[axis] for p in updated)):
                    raise ValueError("coordinated edit changes leaf extrema; bbox tree writer required")
        touched = set()
        for offset in range(0, len(indices), 3):
            face = indices[offset:offset + 3]
            incident = set(face) & local.keys()
            if not incident:
                continue
            before = _cross(*(points[i] for i in face))
            after = _cross(*(updated[i] for i in face))
            before2 = sum(x * x for x in before)
            after2 = sum(x * x for x in after)
            if heights_only and (before2 < 1e-12 or before[1] * before[1] > VERTICAL_TRIANGLE * before2):
                # Seen from above a height edit cannot change this triangle, so it cannot fold;
                # it may become much smaller (a flattened cliff).
                touched.update(incident)
                total_faces += 1
                continue
            if before2 < 1e-12 or after2 < before2 * 0.05 or sum(a*b for a, b in zip(before, after)) <= 0:
                raise ValueError("coordinated edit degenerates or reverses an incident triangle")
            touched.update(incident)
            total_faces += 1
        if touched != local.keys():
            raise ValueError("coordinated edit contains an unused source vertex")
        new_dec = bytearray(decoded)
        for vertex, (old_bytes, new_bytes) in local.items():
            off = vertex_off + 24 * vertex
            if new_dec[off:off + 12] != old_bytes:
                raise ValueError("coordinated source drift during application")
            new_dec[off:off + 12] = new_bytes
            receipt_edits.append({"directory_index": directory, "vertex_index": vertex,
                                  "old_xyz": points[vertex], "new_xyz": updated[vertex]})
        changed_decoded[directory] = new_dec

    normal_receipt = {"normals_rebuilt": False}
    if rebuild_normals:
        # measured_normals: the measured face-average rules with rotation of unexplained normals
        # (hard edges), which hold for any XYZ move; the strict rule refuses such neighbourhoods.
        normal_receipt = (rebuild_height_edit_normals if heights_only or measured_normals else
                          rebuild_impacted_native_normals)(geometry, selected, changed_decoded)

    changed_streams = {}
    for (directory, new_dec), compressed in zip(changed_decoded.items(), _in_parallel(
            _encode_leaf, [bytes(d) for d in changed_decoded.values()])):
        if tool.cmpl_decompress(compressed) != new_dec:
            raise ValueError("coordinated CMPL encode/decode changed decoded bytes")
        changed_streams[directory] = (compressed, bytes(new_dec))

    rebounded = original
    bbox_changed = set()
    if rebuild_bbox:
        rebounded, bbox_changed = rebuild_source_bbox_tree(
            original, geometry, changed_decoded, tool)
    output = tool.rebuild_source_topology(
        rebounded, lambda index, stream: changed_streams[index][0]
        if index in changed_streams else stream) + tail
    _verify_tail_block(source, output, tail)
    reparsed = tool.parse_fmb(output)
    tree_gate = tool.verify_tree(reparsed)
    if not tree_gate["valid_postorder"] or (rebuild_bbox and
            not _bboxes_verified(tree_gate)):
        raise ValueError("coordinated FMB tree is structurally invalid")
    if tool._trailing_sections(reparsed) != tool._trailing_sections(original):
        raise ValueError("coordinated FMB trailing sections changed")
    if len(original.records) != len(reparsed.records):
        raise ValueError("coordinated FMB directory record count changed")
    for before, after in zip(original.records, reparsed.records):
        if before.kind != after.kind:
            raise ValueError("coordinated FMB record type changed")
        if before.dir_index in bbox_changed:
            expected = rebounded.records[before.dir_index].bbox
            if after.bbox != expected:
                raise ValueError("rebounded FMB directory bbox did not survive output")
            if before.kind == "T" and (
                    before.raw[:4] + before.raw[28:] != after.raw[:4] + after.raw[28:]):
                raise ValueError("rebounded FMB tree changed bytes outside its bbox")
        elif before.bbox != after.bbox:
            raise ValueError("untargeted FMB directory bbox changed")
        if before.dir_index in changed_streams:
            if tool.cmpl_decompress(after.stream) != changed_streams[before.dir_index][1]:
                raise ValueError("coordinated FMB leaf changed after rebuild")
        elif before.kind == "W" and before.stream != after.stream:
            raise ValueError("unselected FMB leaf compression stream changed")
        elif (before.kind != "W" and before.dir_index not in bbox_changed and
              before.raw != after.raw):
            raise ValueError("unselected FMB opaque tree record changed")
    return output, {"source_sha256": expected_sha256.lower(), "output_sha256": _digest(output),
                    "edits": sorted(receipt_edits, key=lambda p: (p["directory_index"], p["vertex_index"])),
                    "edited_leaves": len(changed_streams),
                    "other_leaves_unchanged": len(leaves) - len(changed_streams),
                    "shared_position_groups_coordinated": shared_groups,
                    "incident_triangles": total_faces,
                    "source_bytes": len(source), "output_bytes": len(output),
                    "collision_mad_modified": False,
                    "edf6_game_qualified": False,
                    "bbox_tree_rebuilt": bool(bbox_changed),
                    "changed_bbox_records": len(bbox_changed),
                    "trailing_name_table_bytes_preserved": len(tail), **normal_receipt}


def edit_heightfield_points(source: bytes, tool, points: list, expected_sha256: str,
                            rebuild_normals: bool = True, rebuild_bbox: bool = True,
                            max_points: int = 2_000_000) -> tuple[bytes, dict]:
    """F2 bulk height edit for open-Field FMBs (terrain brush output).

    Each point is (x, z, new_y) addressing an *original* grid position by its exact
    float32 X/Z. Every source owner of that X/Z (seams across leaves included) gets the
    same new Y, so shared positions never split. A position with owners at different
    heights (cliff/overhang, not a heightfield) is refused, as is an unknown X/Z.
    Topology, indices, paint and every untouched byte stay as in the source.
    """
    if not 1 <= len(points) <= max_points:
        raise ValueError(f"height edit requires 1..{max_points} points")
    original = tool.parse_fmb(source)
    decode_leaves(tool, [record.stream for record in original.records if record.kind == "W"])
    by_xz = {}
    for leaf in (record for record in original.records if record.kind == "W"):
        decoded = tool.cmpl_decompress(leaf.stream)
        vertex_off, xyz, _indices = _geometry(decoded)
        for idx in range(len(xyz)):
            raw = decoded[vertex_off + 24 * idx:vertex_off + 24 * idx + 12]
            key = raw[0:4] + raw[8:12]
            by_xz.setdefault(key, []).append((leaf.dir_index, idx, raw[4:8]))
    edits = []
    seen = set()
    for point in points:
        if len(point) != 3 or not all(type(v) in (int, float) and math.isfinite(v) for v in point):
            raise ValueError("height point must be finite (x, z, y)")
        x, z, y = point
        key = struct.pack("<f", x) + struct.pack("<f", z)
        if key in seen:
            raise ValueError("duplicate height point")
        seen.add(key)
        owners = by_xz.get(key)
        if not owners:
            raise ValueError(f"height point ({x}, {z}) is not an original grid position")
        if len({old_y for _d, _i, old_y in owners}) != 1:
            raise ValueError(f"height point ({x}, {z}) has several original heights (not a heightfield)")
        if struct.unpack("<f", owners[0][2])[0] == struct.unpack("<f", struct.pack("<f", y))[0]:
            continue  # unchanged after float32 rounding
        for directory, vertex, _old in owners:
            edits.append((directory, vertex, (struct.unpack("<f", key[0:4])[0], y, struct.unpack("<f", key[4:8])[0])))
    if not edits:
        raise ValueError("height edit changes nothing")
    output, receipt = edit_coordinated_vertices(
        source, tool, edits, expected_sha256, rebuild_normals=rebuild_normals,
        rebuild_bbox=rebuild_bbox, allow_single=True, max_edits=max(1024, len(edits)),
        heights_only=True)
    receipt["height_points"] = len(seen)
    receipt["source_action"] = HEIGHT_POINTS_FORMAT
    return output, receipt


XYZ_POINTS_FORMAT = "edf6_native_field_xyz_points_v1"


def edit_xyz_points(source: bytes, tool, points: list, expected_sha256: str,
                    max_points: int = 2_000_000) -> tuple[bytes, dict]:
    """3D mesh (cave) bulk edit: the 3D sculpt brush output of the editor.

    Each point is (ox, oy, oz, nx, ny, nz): an *original* vertex position given by its exact
    float32 XYZ and its new XYZ. Every owner of that position (seams across leaves included)
    moves together, so shared positions never split. Unknown positions, duplicates, folded or
    collapsed triangles are refused by the coordinated writer. Normals and the bbox tree are
    rebuilt; topology, indices, paint and every untouched byte stay as in the source.
    """
    if not 1 <= len(points) <= max_points:
        raise ValueError(f"3D edit requires 1..{max_points} points")
    original = tool.parse_fmb(source)
    decode_leaves(tool, [record.stream for record in original.records if record.kind == "W"])
    by_xyz = {}
    for leaf in (record for record in original.records if record.kind == "W"):
        decoded = tool.cmpl_decompress(leaf.stream)
        vertex_off, xyz, _indices = _geometry(decoded)
        for idx in range(len(xyz)):
            by_xyz.setdefault(decoded[vertex_off + 24 * idx:vertex_off + 24 * idx + 12], []).append((leaf.dir_index, idx))
    edits, seen = [], set()
    for point in points:
        if len(point) != 6 or not all(type(v) in (int, float) and math.isfinite(v) for v in point):
            raise ValueError("3D point must be six finite numbers (old xyz, new xyz)")
        try:
            key, new = struct.pack("<3f", *point[:3]), struct.pack("<3f", *point[3:])
        except (OverflowError, struct.error) as exc:
            raise ValueError("3D point is outside native float32") from exc
        if key in seen:
            raise ValueError("duplicate 3D point")
        seen.add(key)
        owners = by_xyz.get(key)
        if not owners:
            raise ValueError(f"3D point {tuple(point[:3])} is not an original vertex position")
        if key == new:
            continue  # unchanged after float32 rounding
        target = struct.unpack("<3f", new)
        edits.extend((directory, vertex, target) for directory, vertex in owners)
    if not edits:
        raise ValueError("3D edit changes nothing")
    output, receipt = edit_coordinated_vertices(
        source, tool, edits, expected_sha256, rebuild_normals=True, rebuild_bbox=True,
        allow_single=True, max_edits=max(1024, len(edits)), heights_only=False, measured_normals=True)
    receipt["xyz_points"] = len(seen)
    receipt["source_action"] = XYZ_POINTS_FORMAT
    return output, receipt


def main() -> int:
    parser = argparse.ArgumentParser(description="Source-bound XYZ edit of native FMB vertices")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--fmb-tool-root", required=True, type=Path)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--scene-intent", type=Path,
                        help="Godot Field source-bound XYZ action JSON; alternative to explicit XYZ arguments")
    parser.add_argument("--scene-intents", type=Path,
                        help="JSON batch of existing source-bound Godot Field XYZ intents, atomic across shared owners")
    parser.add_argument("--height-points", type=Path,
                        help=f"F2 bulk terrain height edit JSON ({HEIGHT_POINTS_FORMAT}); implies normal and bbox rebuild")
    parser.add_argument("--directory-index", type=int)
    parser.add_argument("--vertex-index", type=int)
    parser.add_argument("--xyz", nargs=3, type=float, metavar=("X", "Y", "Z"))
    parser.add_argument("--rebuild-normals", action="store_true",
                        help="opt-in: source-check then rebuild affected FMB normal groups across all leaves")
    parser.add_argument("--rebuild-bbox", action="store_true",
                        help="opt-in: recompute exact source FMB leaf extrema and postorder bounding tree")
    parser.add_argument("--dependency-sources", type=Path,
                        help="opt-in SHA-pinned original MAD/NAV source-binding manifest")
    parser.add_argument("--dependency-output", type=Path,
                        help="new no-clobber stale-collision/NAV receipt output; requires --dependency-sources")
    args = parser.parse_args()
    if args.source.resolve() == args.output.resolve():
        parser.error("original source may never be overwritten")
    if args.output.exists():
        parser.error("output already exists; no-clobber policy")
    if (args.dependency_sources is None) != (args.dependency_output is None):
        parser.error("--dependency-sources and --dependency-output are a pair")
    if args.dependency_output is not None:
        if args.dependency_output.resolve() in {
                args.source.resolve(), args.output.resolve(),
                args.dependency_sources.resolve()}:
            parser.error("dependency receipt must use a separate output path")
        if args.dependency_output.exists():
            parser.error("dependency receipt already exists; no-clobber policy")
    original = args.source.read_bytes()
    bound = None
    if args.dependency_sources is not None:
        bound = _source_bound_dependencies(
            args.source, args.expected_sha256, args.dependency_sources)
    tool = load_canonical_tool(args.fmb_tool_root)
    if args.height_points is not None:
        batch = json.loads(args.height_points.read_text(encoding="utf-8"))
        if (not isinstance(batch, dict) or batch.get("format") != HEIGHT_POINTS_FORMAT or
                batch.get("source_fmb_sha256") != args.expected_sha256.lower() or
                not isinstance(batch.get("points"), list)):
            raise ValueError("unsupported or source-mismatched height point batch")
        changed, receipt = edit_heightfield_points(
            original, tool, [tuple(p) for p in batch["points"]], args.expected_sha256)
    elif args.scene_intents is not None:
        if args.scene_intent is not None or any(x is not None for x in (args.directory_index, args.vertex_index, args.xyz)):
            parser.error("--scene-intents is exclusive with single-vertex arguments")
        batch = json.loads(args.scene_intents.read_text(encoding="utf-8"))
        if (not isinstance(batch, dict) or batch.get("format") != "edf6_native_field_xyz_action_batch_v1" or
                batch.get("source_fmb_sha256") != args.expected_sha256.lower() or
                not isinstance(batch.get("actions"), list)):
            raise ValueError("unsupported or source-mismatched FMB scene action batch")
        if not 2 <= len(batch["actions"]) <= 1024:
            raise ValueError("FMB batch requires 2..1024 original scene actions")
        edits = [resolve_scene_intent(original, tool, action, args.expected_sha256)
                 for action in batch["actions"]]
        changed, receipt = edit_coordinated_vertices(
            original, tool, edits, args.expected_sha256,
            rebuild_normals=args.rebuild_normals,
            rebuild_bbox=args.rebuild_bbox)
        receipt["source_action"] = "godot_field_scene_batch"
    elif args.scene_intent is not None:
        if any(x is not None for x in (args.directory_index, args.vertex_index, args.xyz)):
            parser.error("--scene-intent is exclusive with direct directory/vertex/XYZ arguments")
        directory, vertex, xyz = resolve_scene_intent(
            original, tool, json.loads(args.scene_intent.read_text(encoding="utf-8")),
            args.expected_sha256)
        changed, receipt = edit_one_vertex(
            original, tool, directory, vertex, xyz, args.expected_sha256,
            rebuild_normals=args.rebuild_normals,
            rebuild_bbox=args.rebuild_bbox)
        receipt["source_action"] = "godot_field_scene"
    else:
        if args.directory_index is None or args.vertex_index is None or args.xyz is None:
            parser.error("direct FMB edit requires --directory-index, --vertex-index and --xyz")
        directory, vertex, xyz = args.directory_index, args.vertex_index, tuple(args.xyz)
        changed, receipt = edit_one_vertex(
            original, tool, directory, vertex, xyz, args.expected_sha256,
            rebuild_normals=args.rebuild_normals,
            rebuild_bbox=args.rebuild_bbox)
        receipt["source_action"] = "direct_xyz"
    dependency_payload = None
    if bound is not None:
        dependency_receipt = _geometry_dependency_invalidation(
            bound, args.output, receipt["output_sha256"])
        dependency_payload = (json.dumps(dependency_receipt, indent=2, sort_keys=True)
                              + "\n").encode("utf8")
        receipt["dependency_receipt_sha256"] = _digest(dependency_payload)
        receipt["dependency_receipt_name"] = args.dependency_output.name
        receipt["collision_state"] = dependency_receipt["collision_state"]
        receipt["navigation_state"] = dependency_receipt["navigation_state"]
        receipt["publish_ready"] = False
    created_paths = []
    try:
        with args.output.open("xb") as dest:
            created_paths.append(args.output)
            dest.write(changed)
        if dependency_payload is not None:
            with args.dependency_output.open("xb") as sidecar:
                created_paths.append(args.dependency_output)
                sidecar.write(dependency_payload)
    except BaseException:
        # Close both handles before rollback (also works on Windows); only
        # remove paths exclusively created by this invocation.
        for path in reversed(created_paths):
            path.unlink()
        raise
    print(json.dumps(receipt, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
