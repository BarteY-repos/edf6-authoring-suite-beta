#!/usr/bin/env python3
"""Stable JSON/CLI bridge for EDF6 Map Tools navmesh editor preview.

Contract V1 deliberately stops at source-owned preview/diagnostics:
  explicit authored triangles + explicit semantic groups
    -> V21 forward navmesh pipeline
    -> V22 factual/policy diagnostics
    -> deterministic editor-preview JSON

It does not write HKT/NVMD, infer mapper roles from geometry, triangulate arbitrary
source polygons, or reconstruct downstream graph/clearance/tiling packaging.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
# Product integration: V19-V22 live beside this bridge in Backend/Tools.
# Keep the bridge frontend-neutral; Blender, CLI, or other editors may call it.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fresh_navmesh_forward_pipeline import build_forward_navmesh  # noqa: E402
from fresh_navmesh_diagnostics import (  # noqa: E402
    DiagnosticPolicy,
    analyze_forward_navmesh,
)

REQUEST_SCHEMA = "EDF6_FRESH_NAVMESH_EDITOR_BRIDGE_REQUEST_V1"
RESPONSE_SCHEMA = "EDF6_FRESH_NAVMESH_EDITOR_BRIDGE_RESPONSE_V1"
PROFILE = "native_like_preview_v1"
BRIDGE_VERSION = 1

EXIT_OK = 0
EXIT_INPUT_ERROR = 2
EXIT_BACKEND_ERROR = 3
EXIT_IO_ERROR = 4


class BridgeInputError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class BridgeBackendError(RuntimeError):
    pass


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _sha256_json(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def capabilities() -> dict[str, Any]:
    return {
        "contract_version": BRIDGE_VERSION,
        "profile": PROFILE,
        "transport": ["json_file", "stdio"],
        "input_geometry": {
            "vertices": "finite_xyz",
            "faces": "triangles_only",
            "semantic_group_per_face": "required_nonempty_string",
            "source_polygon_input": "unsupported_fail_closed",
            "optional_polygonization": ["local_convex_v1"],
            "optional_tile_partition": ["bounded_density_v1"],
        },
        "preview": {
            "variable_arity_polygons": True,
            "source_face_ownership": True,
            "component_ids": True,
            "cluster_ids": True,
            "cluster_representatives": True,
            "boundary_edges": True,
            "internal_edges": True,
            "semantic_interfaces": True,
        },
        "diagnostics": {
            "expected_component_count": True,
            "connected_semantic_groups": True,
            "max_polygon_arity": True,
            "max_cluster_faces": True,
            "explicit_unsupported_transitions": True,
            "geometry_role_inference": False,
        },
        "packaging": {
            "hkt": False,
            "nvmd": False,
            "graph_cost": False,
            "active_clearance": False,
            "autotile_streaming": False,
        },
    }


def _require_object(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BridgeInputError("INVALID_OBJECT", f"{where} must be a JSON object")
    return value


def _reject_unknown(obj: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise BridgeInputError(
            "UNKNOWN_FIELD",
            f"{where} contains unsupported field(s): {', '.join(unknown)}",
        )


def _finite_number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BridgeInputError("INVALID_NUMBER", f"{where} must be a finite number")
    out = float(value)
    if not math.isfinite(out):
        raise BridgeInputError("NONFINITE_NUMBER", f"{where} must be finite")
    return 0.0 if out == 0.0 else out


def _strict_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BridgeInputError("INVALID_INTEGER", f"{where} must be an integer")
    return int(value)


def _parse_vertices(raw: Any) -> list[list[float]]:
    if not isinstance(raw, list) or not raw:
        raise BridgeInputError("INVALID_VERTICES", "geometry.vertices must be a non-empty array")
    out: list[list[float]] = []
    for vi, vertex in enumerate(raw):
        if not isinstance(vertex, list) or len(vertex) != 3:
            raise BridgeInputError(
                "INVALID_VERTEX",
                f"geometry.vertices[{vi}] must contain exactly 3 coordinates",
            )
        out.append([_finite_number(v, f"geometry.vertices[{vi}][{axis}]") for axis, v in enumerate(vertex)])
    return out


def _parse_faces(raw: Any, vertex_count: int) -> list[list[int]]:
    if not isinstance(raw, list) or not raw:
        raise BridgeInputError("INVALID_FACES", "geometry.faces must be a non-empty array")
    out: list[list[int]] = []
    for fi, face in enumerate(raw):
        if not isinstance(face, list):
            raise BridgeInputError("INVALID_FACE", f"geometry.faces[{fi}] must be an array")
        if len(face) != 3:
            raise BridgeInputError(
                "UNSUPPORTED_SOURCE_POLYGON_INPUT",
                f"geometry.faces[{fi}] has arity {len(face)}; bridge V1 accepts authored triangles only",
            )
        ids = [_strict_int(v, f"geometry.faces[{fi}][{i}]") for i, v in enumerate(face)]
        if len(set(ids)) != 3:
            raise BridgeInputError("DEGENERATE_FACE_INDEX", f"geometry.faces[{fi}] repeats a vertex index")
        for idx in ids:
            if idx < 0 or idx >= vertex_count:
                raise BridgeInputError(
                    "FACE_INDEX_OUT_OF_RANGE",
                    f"geometry.faces[{fi}] references vertex {idx}, valid range is 0..{vertex_count - 1}",
                )
        out.append(ids)
    return out


def _parse_semantic_groups(raw: Any, face_count: int) -> list[str]:
    if not isinstance(raw, list):
        raise BridgeInputError(
            "SEMANTIC_GROUPS_REQUIRED",
            "geometry.semantic_groups is required and must contain one explicit group per source face",
        )
    if len(raw) != face_count:
        raise BridgeInputError(
            "SEMANTIC_GROUP_COUNT_MISMATCH",
            f"geometry.semantic_groups has {len(raw)} entries for {face_count} source faces",
        )
    out: list[str] = []
    for fi, value in enumerate(raw):
        if not isinstance(value, str) or not value.strip():
            raise BridgeInputError(
                "INVALID_SEMANTIC_GROUP",
                f"geometry.semantic_groups[{fi}] must be a non-empty string",
            )
        out.append(value)
    return out


def _parse_policy(raw: Any) -> tuple[dict[str, Any], DiagnosticPolicy]:
    if raw is None:
        raw = {}
    obj = _require_object(raw, "policy")
    _reject_unknown(
        obj,
        {
            "expected_component_count",
            "connected_semantic_groups",
            "max_polygon_arity",
            "max_cluster_faces",
        },
        "policy",
    )

    expected = obj.get("expected_component_count")
    if expected is not None:
        expected = _strict_int(expected, "policy.expected_component_count")
        if expected < 1:
            raise BridgeInputError("INVALID_POLICY", "policy.expected_component_count must be >= 1")

    connected = obj.get("connected_semantic_groups", [])
    if not isinstance(connected, list):
        raise BridgeInputError("INVALID_POLICY", "policy.connected_semantic_groups must be an array")
    connected_clean: list[str] = []
    seen: set[str] = set()
    for i, value in enumerate(connected):
        if not isinstance(value, str) or not value.strip():
            raise BridgeInputError(
                "INVALID_POLICY",
                f"policy.connected_semantic_groups[{i}] must be a non-empty string",
            )
        if value not in seen:
            seen.add(value)
            connected_clean.append(value)

    max_arity = obj.get("max_polygon_arity")
    if max_arity is not None:
        max_arity = _strict_int(max_arity, "policy.max_polygon_arity")
        if max_arity < 3:
            raise BridgeInputError("INVALID_POLICY", "policy.max_polygon_arity must be >= 3")

    max_cluster = obj.get("max_cluster_faces")
    if max_cluster is not None:
        max_cluster = _strict_int(max_cluster, "policy.max_cluster_faces")
        if max_cluster < 1:
            raise BridgeInputError("INVALID_POLICY", "policy.max_cluster_faces must be >= 1")

    normalized = {
        "expected_component_count": expected,
        "connected_semantic_groups": connected_clean,
        "max_polygon_arity": max_arity,
        "max_cluster_faces": max_cluster,
    }
    policy = DiagnosticPolicy(
        expected_component_count=expected,
        connected_merge_groups=frozenset(connected_clean),
        max_polygon_arity=max_arity,
        max_cluster_faces=max_cluster,
    )
    return normalized, policy


def _parse_unsupported_transitions(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise BridgeInputError("INVALID_UNSUPPORTED_TRANSITIONS", "unsupported_transitions must be an array")
    out: list[dict[str, Any]] = []
    for i, row in enumerate(raw):
        if not isinstance(row, dict):
            raise BridgeInputError(
                "INVALID_UNSUPPORTED_TRANSITION",
                f"unsupported_transitions[{i}] must be an object",
            )
        # Ensure deterministic JSON compatibility and reject NaN/Infinity early.
        try:
            _canonical_bytes(row)
        except (TypeError, ValueError) as exc:
            raise BridgeInputError(
                "INVALID_UNSUPPORTED_TRANSITION",
                f"unsupported_transitions[{i}] is not canonical-JSON compatible: {exc}",
            ) from exc
        out.append(dict(row))
    return out


def normalize_request(request: Any) -> dict[str, Any]:
    obj = _require_object(request, "request")
    _reject_unknown(
        obj,
        {"schema", "profile", "request_id", "geometry", "policy", "unsupported_transitions", "polygonization", "tile_partition"},
        "request",
    )
    if obj.get("schema") != REQUEST_SCHEMA:
        raise BridgeInputError(
            "UNSUPPORTED_SCHEMA",
            f"request.schema must be exactly {REQUEST_SCHEMA}",
        )
    if obj.get("profile") != PROFILE:
        raise BridgeInputError(
            "UNSUPPORTED_PROFILE",
            f"request.profile must be exactly {PROFILE}",
        )
    request_id = obj.get("request_id")
    if request_id is not None and not isinstance(request_id, str):
        raise BridgeInputError("INVALID_REQUEST_ID", "request_id must be a string when present")

    geometry = _require_object(obj.get("geometry"), "geometry")
    _reject_unknown(geometry, {"vertices", "faces", "semantic_groups"}, "geometry")
    vertices = _parse_vertices(geometry.get("vertices"))
    faces = _parse_faces(geometry.get("faces"), len(vertices))
    semantic_groups = _parse_semantic_groups(geometry.get("semantic_groups"), len(faces))
    policy_dict, policy = _parse_policy(obj.get("policy"))
    unsupported = _parse_unsupported_transitions(obj.get("unsupported_transitions"))

    content = {
        "profile": PROFILE,
        "geometry": {
            "vertices": vertices,
            "faces": faces,
            "semantic_groups": semantic_groups,
        },
        "policy": policy_dict,
        "unsupported_transitions": unsupported,
    }
    if "polygonization" in obj:
        if obj["polygonization"] != "local_convex_v1":
            raise BridgeInputError("INVALID_POLYGONIZATION", "unsupported polygonization policy")
        content["polygonization"] = obj["polygonization"]
    if "tile_partition" in obj:
        if obj["tile_partition"] != "bounded_density_v1" or content.get("polygonization") != "local_convex_v1":
            raise BridgeInputError("INVALID_TILE_PARTITION", "bounded density requires local convex polygonization")
        content["tile_partition"] = obj["tile_partition"]
    return {
        "request_id": request_id,
        "content": content,
        "policy_object": policy,
        "request_content_sha256": _sha256_json(content),
    }


def _component_ids(ir: Any) -> list[int]:
    out = [-1] * len(ir.faces)
    for ci, members in enumerate(ir.components):
        for fi in members:
            if out[fi] != -1:
                raise BridgeBackendError(f"polygon face {fi} occurs in more than one component")
            out[fi] = ci
    if any(ci < 0 for ci in out):
        raise BridgeBackendError("component partition does not cover every polygon face")
    return out


def _polygon_semantics(result: Any, semantic_groups: list[str]) -> list[str]:
    out: list[str] = []
    for ir_fi, poly_fi in enumerate(result.ir_face_to_polygon):
        if poly_fi < 0:
            raise BridgeBackendError(f"IR polygon {ir_fi} has no V20 provenance mapping")
        source_ids = result.polygonization.source_groups[poly_fi]
        groups = {semantic_groups[fi] for fi in source_ids}
        if len(groups) != 1:
            raise BridgeBackendError(f"polygon {poly_fi} crosses explicit semantic groups")
        out.append(next(iter(groups)))
    return out


def _preview_payload(result: Any, diag: dict[str, Any], semantic_groups: list[str]) -> dict[str, Any]:
    ir = result.ir
    component_of = _component_ids(ir)
    polygon_group = _polygon_semantics(result, semantic_groups)
    cluster_of = list(result.clusters.cluster_of_face)
    if len(cluster_of) != len(ir.faces):
        raise BridgeBackendError("cluster assignment does not cover every polygon face")

    polygons = []
    for fi, face in enumerate(ir.faces):
        polygons.append({
            "polygon_id": fi,
            "vertex_indices": list(face.vertices),
            "source_face_indices": list(result.polygonization.source_groups[result.ir_face_to_polygon[fi]]),
            "semantic_group": polygon_group[fi],
            "component_id": component_of[fi],
            "cluster_id": cluster_of[fi],
        })

    boundary_edges = []
    internal_edges = []
    for ei, he in enumerate(ir.half_edges):
        edge_base = {
            "vertex_indices": [he.start, he.end],
            "polygon_id": he.face,
            "component_id": component_of[he.face],
            "semantic_group": polygon_group[he.face],
        }
        if he.twin is None:
            boundary_edges.append(edge_base)
            continue
        if ei > he.twin:
            continue
        other = ir.half_edges[he.twin].face
        ga, gb = polygon_group[he.face], polygon_group[other]
        internal_edges.append({
            "vertex_indices": [he.start, he.end],
            "polygon_ids": [he.face, other],
            "component_id": component_of[he.face],
            "semantic_groups": [ga, gb],
            "semantic_interface": ga != gb,
        })

    clusters = []
    members = result.clusters.members()
    for ci, group in enumerate(members):
        component_ids = sorted({component_of[fi] for fi in group})
        if len(component_ids) != 1:
            raise BridgeBackendError(f"cluster {ci} crosses disconnected components")
        clusters.append({
            "cluster_id": ci,
            "component_id": component_ids[0],
            "polygon_face_indices": list(group),
            "face_count": len(group),
            "representative_polygon_id": result.clusters.representative_faces[ci],
            "representative_position": list(result.clusters.representative_positions[ci]),
        })

    diagnostics = {
        "pass": bool(diag["pass"]),
        "errors": int(diag["errors"]),
        "facts": diag["facts"],
        "components": diag["components"],
        "semantic_interfaces": diag["semantic_interfaces"],
        "semantic_group_components": diag["merge_group_components"],
        "issues": diag["issues"],
    }

    return {
        "vertices": [list(v) for v in ir.vertices],
        "polygons": polygons,
        "source_face_to_polygon": [
            result.polygon_to_ir_face[poly_fi] if poly_fi >= 0 else -1
            for poly_fi in result.source_face_to_polygon
        ],
        "components": diag["components"],
        "clusters": clusters,
        "boundary_edges": boundary_edges,
        "internal_edges": internal_edges,
        "semantic_interfaces": diag["semantic_interfaces"],
        "diagnostics": diagnostics,
    }


def run_bridge(request: Any) -> dict[str, Any]:
    normalized = normalize_request(request)
    content = normalized["content"]
    geometry = content["geometry"]
    try:
        result = build_forward_navmesh(
            geometry["vertices"],
            geometry["faces"],
            merge_groups=geometry["semantic_groups"],
            local_convex_fallback=content.get("polygonization") == "local_convex_v1",
        )
        diag = analyze_forward_navmesh(
            result,
            source_merge_groups=geometry["semantic_groups"],
            policy=normalized["policy_object"],
            unsupported_transitions=content["unsupported_transitions"],
        )
    except BridgeInputError:
        raise
    except Exception as exc:
        raise BridgeBackendError(str(exc)) from exc

    preview = _preview_payload(result, diag, geometry["semantic_groups"])
    backend_pair = {
        "forward": result.to_dict(),
        "diagnostics": diag,
    }
    stable_payload = {
        "profile": PROFILE,
        "status": "PASS" if diag["pass"] else "POLICY_FAIL",
        "preview": preview,
    }
    return {
        "schema": RESPONSE_SCHEMA,
        "contract_version": BRIDGE_VERSION,
        "profile": PROFILE,
        "request_id": normalized["request_id"],
        "status": stable_payload["status"],
        "request_content_sha256": normalized["request_content_sha256"],
        "content_sha256": _sha256_json(stable_payload),
        "regression_fingerprint_sha256": _sha256_json(backend_pair),
        "capabilities": capabilities(),
        "preview": preview,
    }


def _error_response(status: str, code: str, message: str, request_id: Any = None) -> dict[str, Any]:
    return {
        "schema": RESPONSE_SCHEMA,
        "contract_version": BRIDGE_VERSION,
        "profile": PROFILE,
        "request_id": request_id if isinstance(request_id, str) else None,
        "status": status,
        "capabilities": capabilities(),
        "error": {"code": code, "message": message},
    }


def _read_json(path: str) -> Any:
    if path == "-":
        return json.load(sys.stdin)
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _write_json(path: str, value: Any, pretty: bool) -> None:
    text = json.dumps(
        value,
        indent=2 if pretty else None,
        sort_keys=True,
        separators=None if pretty else (",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"
    if path == "-":
        sys.stdout.write(text)
        sys.stdout.flush()
    else:
        Path(path).write_text(text, encoding="utf-8")


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EDF6 Map Tools editor JSON/CLI navmesh preview bridge")
    parser.add_argument("--input", "-i", default="-", help="request JSON path, or - for stdin")
    parser.add_argument("--output", "-o", default="-", help="response JSON path, or - for stdout")
    parser.add_argument("--pretty", action="store_true", help="pretty-print JSON output")
    parser.add_argument("--describe", action="store_true", help="emit bridge contract/capabilities without processing geometry")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.describe:
        _write_json(args.output, {
            "schema": RESPONSE_SCHEMA,
            "contract_version": BRIDGE_VERSION,
            "profile": PROFILE,
            "status": "DESCRIBE",
            "request_schema": REQUEST_SCHEMA,
            "capabilities": capabilities(),
        }, args.pretty)
        return EXIT_OK

    request: Any = None
    try:
        request = _read_json(args.input)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        response = _error_response("INPUT_ERROR", "JSON_READ_FAILED", str(exc))
        try:
            _write_json(args.output, response, args.pretty)
        except OSError:
            pass
        return EXIT_INPUT_ERROR

    try:
        response = run_bridge(request)
        exit_code = EXIT_OK
    except BridgeInputError as exc:
        request_id = request.get("request_id") if isinstance(request, dict) else None
        response = _error_response("INPUT_ERROR", exc.code, str(exc), request_id)
        exit_code = EXIT_INPUT_ERROR
    except BridgeBackendError as exc:
        request_id = request.get("request_id") if isinstance(request, dict) else None
        response = _error_response("BACKEND_ERROR", "FORWARD_PIPELINE_FAILED", str(exc), request_id)
        exit_code = EXIT_BACKEND_ERROR

    try:
        _write_json(args.output, response, args.pretty)
    except OSError as exc:
        sys.stderr.write(f"bridge output error: {exc}\n")
        return EXIT_IO_ERROR
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
