from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

try:
    from .map_family_identity import MapFamilyIdentityError, core_family_names, nav_family_names, validate_map_family
except ImportError:
    from map_family_identity import MapFamilyIdentityError, core_family_names, nav_family_names, validate_map_family


def static_scatter_semantic_rows(project_path: Path) -> list[dict]:
    """Return Workspace V1 semantic rows for deterministic Static Scatter instances.

    Scatter has no Blender object per expanded placement, but Mission Studio requires
    complete semantic coverage whenever authoring.available is true. Re-expand from
    the project-owned sidecar/nav request and map each ordinary runtime instance to
    the authored_static semantic role.
    """
    pp=Path(project_path).resolve()
    try:
        project=json.loads(pp.read_text(encoding="utf-8-sig"))
    except Exception as e:
        raise WorkspaceManifestError(f"static scatter semantic project JSON failed: {e}") from e
    cfg=((project.get("authoring") or {}).get("static_scatter") if isinstance(project.get("authoring"),dict) else None)
    if not isinstance(cfg,dict):
        return []
    src=cfg.get("source");nav=((project.get("build") or {}).get("fresh_navmesh") or {}).get("source")
    if not isinstance(src,str) or not src or not isinstance(nav,str) or not nav:
        raise WorkspaceManifestError("Static Scatter workspace semantics require scatter and fresh-navmesh sources")
    root=pp.parent
    def owned(rel,label):
        if "\\" in rel: raise WorkspaceManifestError(f"{label}: backslashes are not portable")
        q=(root/Path(rel)).resolve()
        try:q.relative_to(root)
        except ValueError as e: raise WorkspaceManifestError(f"{label}: path escapes project root") from e
        if not q.is_file():raise WorkspaceManifestError(f"{label}: file missing: {rel}")
        return q
    sp=owned(src,"authoring.static_scatter.source")
    np=owned(nav,"build.fresh_navmesh.source")
    try:
        try:
            from .static_scatter import expand_spec
        except ImportError:
            from static_scatter import expand_spec
        spec=json.loads(sp.read_text(encoding="utf-8-sig"));request=json.loads(np.read_text(encoding="utf-8-sig"))
        expanded=expand_spec(spec,request)
    except Exception as e:
        raise WorkspaceManifestError(f"Static Scatter workspace semantic expansion failed: {e}") from e
    assets={str(x.get("id")) for x in project.get("assets",[]) if isinstance(x,dict)}
    instances={str(x.get("id")):x for x in project.get("instances",[]) if isinstance(x,dict)}
    rows=[]
    for inst in expanded["instances"]:
        iid=inst["id"];aid=inst["asset_ref"]
        if aid not in assets or iid not in instances:
            raise WorkspaceManifestError(f"Static Scatter workspace semantic reference missing from project: {iid} -> {aid}")
        got=instances[iid]
        if str(got.get("asset_ref"))!=aid:
            raise WorkspaceManifestError(f"Static Scatter workspace asset_ref drift: {iid}")
        rows.append({"object_name":f"Static Scatter / {iid}","instance_id":iid,"asset_id":aid,"role":"authored_static"})
    return rows

SCHEMA = "EDF6_MAP_TOOLS_WORKSPACE_V1"
FILENAME = "EDF6_MAP_TOOLS_WORKSPACE.json"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ALLOWED_AUTHORING_ROLES = {"terrain", "authored_static", "native_prop"}


class WorkspaceManifestError(ValueError):
    pass

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def _json_number(value: Any) -> bool:
    # Match Godot Variant JSON numerics: INT/FLOAT only.  Python bool is an int
    # subclass and numeric-looking strings are coercible by float(), but the
    # Mission Studio Workspace V1 consumer deliberately rejects both.
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))

def _finite3(v: Any, label: str) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 3 or not all(_json_number(x) for x in v):
        raise WorkspaceManifestError(f"{label} must contain three finite JSON numbers")
    return [float(x) for x in v]

def _finite2(v: Any, label: str, *, positive: bool = False) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 2 or not all(_json_number(x) for x in v):
        raise WorkspaceManifestError(f"{label} must contain two finite JSON numbers")
    out=[float(x) for x in v]
    if positive and not all(x > 0 for x in out):
        raise WorkspaceManifestError(f"{label} values must be positive")
    return out

def _safe_rel(path: Path, root: Path) -> str:
    p = Path(path).resolve()
    r = Path(root).resolve()
    try:
        rel = p.relative_to(r)
    except ValueError as e:
        raise WorkspaceManifestError(f"workspace resource escapes build directory: {p}") from e
    if any(part in ("", ".", "..") for part in rel.parts):
        raise WorkspaceManifestError(f"unsafe workspace resource path: {rel}")
    return rel.as_posix()

def _manifest_relpath(value: Any, label: str = "resource path") -> str:
    if not isinstance(value, str) or not value:
        raise WorkspaceManifestError(f"{label} must be a non-empty string")
    # Workspace V1 canonical paths always use POSIX separators, even on Windows.
    if "\\" in value or value.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", value):
        raise WorkspaceManifestError(f"{label} must be a relative POSIX path: {value!r}")
    parts=value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise WorkspaceManifestError(f"unsafe {label}: {value!r}")
    return value

def _checked_resource_path(root: Path, rel: str, label: str = "resource path") -> Path:
    rel=_manifest_relpath(rel,label)
    root=Path(root).resolve()
    p=(root / Path(*rel.split("/"))).resolve()
    try:p.relative_to(root)
    except ValueError as e:raise WorkspaceManifestError(f"{label} escapes workspace root: {rel!r}") from e
    return p

def _expect_sha256(value: Any, label: str) -> str:
    if not isinstance(value,str):
        raise WorkspaceManifestError(f"{label} must be a lowercase 64-character SHA-256 string")
    v=value.lower()
    if not SHA256_RE.fullmatch(v):
        raise WorkspaceManifestError(f"{label} must be a lowercase 64-character SHA-256")
    return v

def _unique_id_rows(rows: Any, label: str) -> dict[str, dict]:
    if not isinstance(rows,list):raise WorkspaceManifestError(f"{label} must be an array")
    out={}
    for row in rows:
        if not isinstance(row,dict):raise WorkspaceManifestError(f"{label} contains a non-object row")
        rid=row.get("id")
        if not isinstance(rid,str) or not rid:raise WorkspaceManifestError(f"{label} contains a missing/invalid id")
        key=rid.casefold()
        if key in out:raise WorkspaceManifestError(f"duplicate {label} id: {rid}")
        out[key]=row
    return out

def _role_for_name(name: str, map_family: str | None = None) -> str:
    n = name.upper()
    family = validate_map_family(map_family).upper() if map_family is not None else None
    if n == "BUILD_REPORT.JSON":
        return "build_report"
    if n.endswith(".MAE"):
        return "weather_archive"
    if family and n.startswith(family + "_") and n.endswith(".RAB"):
        return "weather_resources"
    if n.endswith("_FINE.RAB"):
        return "weather_resources"
    if n.endswith(".MAC"):
        return "map_container"
    if n.endswith(".MAD"):
        return "collision_world"
    if n.endswith(".FMB"):
        return "field_terrain"
    if n.endswith(".NVMD"):
        return "navmesh_metadata"
    if n.endswith(".HKT") and "NAVMESH" in n:
        return "navmesh"
    if n.endswith(".HKT"):
        return "havok_resource"
    if n.endswith(".RAB"):
        return "map_resources"
    if n.endswith(".MDB"):
        return "model"
    return "other"

def _sanitized_assets(project: dict) -> list[dict]:
    out = []
    for a in project.get("assets", []):
        if not isinstance(a, dict):
            continue
        row = {
            "id": a.get("id"),
            "kind": a.get("kind"),
            "backend": a.get("backend"),
        }
        if a.get("edf_stem"):
            row["edf_stem"] = a.get("edf_stem")
        if a.get("material_ref"):
            row["material_ref"] = a.get("material_ref")
        if isinstance(a.get("material_bindings"), dict):
            row["material_bindings"] = dict(a["material_bindings"])
        src = a.get("source") or {}
        if isinstance(src, dict):
            row["source_mode"] = src.get("mode")
            if src.get("catalog_id"):
                row["native_catalog_id"] = src.get("catalog_id")
        fmep = a.get("fmep")
        if isinstance(fmep, dict):
            row["field_terrain"] = {
                "stem": fmep.get("stem"),
                "material_profile": fmep.get("material_profile"),
            }
        out.append(row)
    return out

def _sanitized_instances(project: dict) -> list[dict]:
    out = []
    for i in project.get("instances", []):
        if not isinstance(i, dict):
            continue
        row = {
            "id": i.get("id"),
            "asset_ref": i.get("asset_ref"),
            "position": _finite3(i.get("position", []), "instance position"),
            "rotation_deg": _finite3(i.get("rotation_deg", []), "instance rotation"),
            "scale": _finite3(i.get("scale", []), "instance scale"),
        }
        out.append(row)
    return out

def _resource_rows(output_dir: Path, report: dict, map_family: str) -> list[dict]:
    report_files = report.get("files") or {}
    if not isinstance(report_files, dict):
        raise WorkspaceManifestError("BUILD_REPORT files must be an object")
    rows = []
    for name, meta in sorted(report_files.items(), key=lambda kv: kv[0].casefold()):
        if not isinstance(name, str) or not name:
            raise WorkspaceManifestError("BUILD_REPORT contains invalid file name")
        path = output_dir / name
        if not path.is_file():
            raise WorkspaceManifestError(f"BUILD_REPORT resource is missing: {name}")
        rel = _safe_rel(path, output_dir)
        actual_sha = _sha256(path)
        actual_bytes = path.stat().st_size
        if isinstance(meta, dict):
            expected_sha = meta.get("sha256")
            expected_bytes = meta.get("bytes")
            if expected_sha and str(expected_sha).lower() != actual_sha:
                raise WorkspaceManifestError(f"BUILD_REPORT hash mismatch: {name}")
            if expected_bytes is not None:
                if isinstance(expected_bytes,bool) or not isinstance(expected_bytes,(int,float)) or not math.isfinite(float(expected_bytes)):
                    raise WorkspaceManifestError(f"BUILD_REPORT file byte count is invalid: {name}")
                if int(expected_bytes) != actual_bytes:
                    raise WorkspaceManifestError(f"BUILD_REPORT size mismatch: {name}")
        rows.append({
            "path": rel,
            "role": _role_for_name(name, map_family),
            "sha256": actual_sha,
            "bytes": actual_bytes,
        })
    return rows

def _validate_resource_family(rows: list[dict], map_family: str) -> None:
    try:family=validate_map_family(map_family)
    except MapFamilyIdentityError as e:raise WorkspaceManifestError(str(e)) from e
    core=set(core_family_names(family));nav=set(nav_family_names(family))
    for row in rows:
        path=row.get("path");role=row.get("role")
        if not isinstance(path,str):continue
        name=Path(path).name
        if role=="map_container" and name != f"{family}.MAC":raise WorkspaceManifestError(f"map_container does not use project.map_family {family}: {name}")
        if role=="collision_world" and name != f"{family}.MAD":raise WorkspaceManifestError(f"collision_world does not use project.map_family {family}: {name}")
        if role=="map_resources" and name != f"{family}.RAB":raise WorkspaceManifestError(f"map_resources does not use project.map_family {family}: {name}")
        if role in ("weather_archive","weather_resources") and not name.startswith(family+"_"):
            raise WorkspaceManifestError(f"weather resource does not use project.map_family {family}: {name}")
        if role in ("navmesh","navmesh_metadata") and name not in nav:
            raise WorkspaceManifestError(f"navigation resource does not use project.map_family {family}: {name}")
        if role in ("map_container","collision_world","map_resources") and name not in core:
            raise WorkspaceManifestError(f"core map resource is outside project family {family}: {name}")

def build_workspace_manifest(project_path: Path, output_dir: Path, *,
                             authoring: dict | None = None,
                             addon_version: str = "unknown") -> dict:
    project_path = Path(project_path).resolve()
    output_dir = Path(output_dir).resolve()
    report_path = output_dir / "BUILD_REPORT.json"
    if not project_path.is_file():
        raise WorkspaceManifestError(f"project.json missing: {project_path}")
    if not report_path.is_file():
        raise WorkspaceManifestError(f"BUILD_REPORT.json missing: {report_path}")
    project = json.loads(project_path.read_text(encoding="utf-8-sig"))
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    if report.get("status") != "PASS":
        raise WorkspaceManifestError("workspace manifest requires a PASS build report")
    pmeta = project.get("project") or {}
    if not isinstance(pmeta, dict):
        raise WorkspaceManifestError("project metadata is invalid")
    try:map_family = validate_map_family(pmeta.get("map_family"))
    except MapFamilyIdentityError as e:raise WorkspaceManifestError(str(e)) from e
    resources = _resource_rows(output_dir, report, map_family)
    _validate_resource_family(resources,map_family)
    fid=report.get("family_identity")
    if fid is not None:
        if not isinstance(fid,dict) or fid.get("status")!="PASS":raise WorkspaceManifestError("BUILD_REPORT family_identity must be PASS when present")
        if fid.get("product_family")!=map_family:raise WorkspaceManifestError("BUILD_REPORT family_identity.product_family disagrees with project.map_family")
    roles = {r["role"] for r in resources}
    # Deep-copy mapper metadata: runtime packaging annotations below must never
    # mutate Blender scene/export state owned by the caller.
    authoring = json.loads(json.dumps(authoring or {}, ensure_ascii=False, allow_nan=False))
    authoring.setdefault("available", False)
    runtime_authoring_raw = report.get("runtime_authoring")
    if runtime_authoring_raw is None:
        runtime_authoring = {}
    elif not isinstance(runtime_authoring_raw, dict):
        raise WorkspaceManifestError("BUILD_REPORT runtime_authoring must be an object when present")
    else:
        runtime_authoring = runtime_authoring_raw
    move_runtime = runtime_authoring.get("move_limit") if isinstance(runtime_authoring.get("move_limit"), dict) else None
    nav_runtime = runtime_authoring.get("fresh_navmesh") if isinstance(runtime_authoring.get("fresh_navmesh"), dict) else None
    if isinstance(authoring.get("recommended_move_limit"), dict):
        authoring["recommended_move_limit"]["runtime_packaging"] = "packaged" if move_runtime else "not_packaged"
        if move_runtime:
            authoring["recommended_move_limit"]["runtime_status"] = move_runtime.get("status")
    manifest = {
        "schema": SCHEMA,
        "producer": {
            "name": "EDF6 Map Tools",
            "addon_version": str(addon_version),
            "frontend": "Blender",
        },
        "project": {
            "id": pmeta.get("id"),
            "display_name": pmeta.get("display_name"),
            "map_family": map_family,
            "weather": pmeta.get("weather"),
            "units": pmeta.get("units", "metres"),
            "axis": pmeta.get("axis", "Y_UP"),
        },
        "build": {
            "status": "PASS",
            "mode": report.get("mode"),
            "report": "BUILD_REPORT.json",
            "report_sha256": _sha256(report_path),
            "resources": resources,
        },
        "scene": {
            "assets": _sanitized_assets(project),
            "instances": _sanitized_instances(project),
        },
        "navigation": {
            "runtime_files": "packaged" if ("navmesh" in roles or "navmesh_metadata" in roles) else "not_packaged",
            "authoring_preview": authoring.get("navigation_preview"),
            "runtime_product": ({
                "status": nav_runtime.get("status"),
                "source": nav_runtime.get("source"),
                "semantic_groups": nav_runtime.get("semantic_groups"),
                "mode": ((nav_runtime.get("detail") or {}).get("mode") if isinstance(nav_runtime.get("detail"), dict) else None),
                "tile_count": ((nav_runtime.get("detail") or {}).get("tile_count") if isinstance(nav_runtime.get("detail"), dict) else None),
                "runtime_authority": nav_runtime.get("runtime_authority"),
            } if nav_runtime else None),
        },
        "authoring": authoring,
        "consumer_contract": {
            "source_mutation_allowed": False,
            "cpk_repack_required": False,
            "unknown_schema_policy": "fail_closed",
            "unknown_resource_role_policy": "preserve_and_ignore_unless_supported",
        },
    }
    return manifest

def validate_workspace_manifest(manifest_path: Path, *, verify_resources: bool = True) -> dict:
    """Reference Workspace V1 consumer validator.

    This intentionally validates only the interoperability contract. It does not
    decode EDF6 runtime formats and it never mutates workspace resources.
    """
    manifest_path=Path(manifest_path).resolve()
    if not manifest_path.is_file():raise WorkspaceManifestError(f"workspace manifest missing: {manifest_path}")
    try:m=json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception as e:raise WorkspaceManifestError(f"invalid workspace JSON: {e}") from e
    if not isinstance(m,dict):raise WorkspaceManifestError("workspace root must be an object")
    if m.get("schema") != SCHEMA:raise WorkspaceManifestError(f"unsupported workspace schema: {m.get('schema')!r}")
    root=manifest_path.parent

    project=m.get("project")
    if not isinstance(project,dict):raise WorkspaceManifestError("project must be an object")
    if project.get("axis") != "Y_UP":raise WorkspaceManifestError("Workspace V1 requires project.axis = Y_UP")
    if project.get("units") != "metres":raise WorkspaceManifestError("Workspace V1 requires project.units = metres")
    try:map_family=validate_map_family(project.get("map_family"))
    except MapFamilyIdentityError as e:raise WorkspaceManifestError(str(e)) from e

    build=m.get("build")
    if not isinstance(build,dict) or build.get("status") != "PASS":raise WorkspaceManifestError("build.status must be PASS")
    report_rel=_manifest_relpath(build.get("report"),"build.report")
    report_path=_checked_resource_path(root,report_rel,"build.report")
    report_sha=_expect_sha256(build.get("report_sha256"),"build.report_sha256")
    report_obj=None
    if verify_resources:
        if not report_path.is_file():raise WorkspaceManifestError(f"build report is missing: {report_rel}")
        if _sha256(report_path) != report_sha:raise WorkspaceManifestError("build report hash mismatch")
        try:report_obj=json.loads(report_path.read_text(encoding="utf-8-sig"))
        except Exception as e:raise WorkspaceManifestError(f"invalid build report JSON: {e}") from e
        if not isinstance(report_obj,dict) or report_obj.get("status") != "PASS":raise WorkspaceManifestError("referenced build report must have PASS status")
        if build.get("mode") != report_obj.get("mode"):raise WorkspaceManifestError("workspace build.mode disagrees with BUILD_REPORT")
        fid=report_obj.get("family_identity")
        if fid is not None:
            if not isinstance(fid,dict) or fid.get("status")!="PASS":raise WorkspaceManifestError("BUILD_REPORT family_identity must be PASS when present")
            if fid.get("product_family")!=map_family:raise WorkspaceManifestError("BUILD_REPORT family_identity.product_family disagrees with workspace project.map_family")

    resources=build.get("resources")
    if not isinstance(resources,list):raise WorkspaceManifestError("build.resources must be an array")
    if len(resources)>100000:raise WorkspaceManifestError("Workspace resource count is unreasonable")
    seen_paths=set();roles=[]
    for idx,row in enumerate(resources):
        if not isinstance(row,dict):raise WorkspaceManifestError(f"build.resources[{idx}] must be an object")
        rel=_manifest_relpath(row.get("path"),f"build.resources[{idx}].path")
        key=rel.casefold()
        if key in seen_paths:raise WorkspaceManifestError(f"duplicate build resource path: {rel}")
        seen_paths.add(key)
        role=row.get("role")
        if not isinstance(role,str) or not role:raise WorkspaceManifestError(f"build.resources[{idx}].role is invalid")
        roles.append(role)
        sha=_expect_sha256(row.get("sha256"),f"build.resources[{idx}].sha256")
        raw_size=row.get("bytes")
        if isinstance(raw_size,bool) or not isinstance(raw_size,(int,float)) or not math.isfinite(float(raw_size)):
            raise WorkspaceManifestError(f"build.resources[{idx}].bytes is invalid")
        size=int(raw_size)
        if size < 0:raise WorkspaceManifestError(f"build.resources[{idx}].bytes is negative")
        if verify_resources:
            p=_checked_resource_path(root,rel,f"build.resources[{idx}].path")
            if not p.is_file():raise WorkspaceManifestError(f"workspace resource is missing: {rel}")
            if p.stat().st_size != size:raise WorkspaceManifestError(f"workspace resource size mismatch: {rel}")
            if _sha256(p) != sha:raise WorkspaceManifestError(f"workspace resource hash mismatch: {rel}")
    _validate_resource_family(resources,map_family)
    if roles.count("map_container") != 1:raise WorkspaceManifestError("Workspace V1 requires exactly one map_container resource")
    if roles.count("map_resources") != 1:raise WorkspaceManifestError("Workspace V1 requires exactly one map_resources resource")
    if report_obj is not None:
        rf=report_obj.get("files")
        if not isinstance(rf,dict):raise WorkspaceManifestError("BUILD_REPORT files must be an object")
        manifest_by_path={row["path"]:row for row in resources}
        if set(manifest_by_path) != set(rf):
            missing=sorted(set(rf)-set(manifest_by_path));extra=sorted(set(manifest_by_path)-set(rf))
            raise WorkspaceManifestError(f"workspace resource table disagrees with BUILD_REPORT files (missing={missing}, extra={extra})")
        for rel,meta in rf.items():
            if not isinstance(meta,dict):continue
            row=manifest_by_path[rel]
            if meta.get("bytes") is not None:
                raw_report_bytes=meta["bytes"]
                if isinstance(raw_report_bytes,bool) or not isinstance(raw_report_bytes,(int,float)) or not math.isfinite(float(raw_report_bytes)):
                    raise WorkspaceManifestError(f"BUILD_REPORT file byte count is invalid: {rel}")
                if int(raw_report_bytes) != int(row["bytes"]):raise WorkspaceManifestError(f"workspace resource bytes disagree with BUILD_REPORT: {rel}")
            if meta.get("sha256") and str(meta["sha256"]).lower() != str(row["sha256"]).lower():raise WorkspaceManifestError(f"workspace resource hash disagrees with BUILD_REPORT: {rel}")

    scene=m.get("scene")
    if not isinstance(scene,dict):raise WorkspaceManifestError("scene must be an object")
    raw_assets=scene.get("assets");raw_instances=scene.get("instances")
    if not isinstance(raw_assets,list) or not isinstance(raw_instances,list):raise WorkspaceManifestError("scene assets/instances must be arrays")
    if len(raw_assets)>100000 or len(raw_instances)>1000000:raise WorkspaceManifestError("Workspace scene asset/instance count is unreasonable")
    assets=_unique_id_rows(raw_assets,"scene.assets")
    instances=_unique_id_rows(raw_instances,"scene.instances")
    for row in instances.values():
        ref=row.get("asset_ref")
        if not isinstance(ref,str) or ref.casefold() not in assets:raise WorkspaceManifestError(f"instance {row.get('id')!r} references unknown asset {ref!r}")
        _finite3(row.get("position"),f"instance {row.get('id')} position")
        _finite3(row.get("rotation_deg"),f"instance {row.get('id')} rotation")
        _finite3(row.get("scale"),f"instance {row.get('id')} scale")

    # Mission Studio consumes optional BUILD_REPORT assets[] + instances[] as the
    # per-instance runtime-stem authority (notably for scale-specific variants).
    # Keep the Map-side reference validator aligned so a Workspace publisher can
    # never commit a report that the frozen Mission consumer will reject.
    if report_obj is not None:
        has_report_assets="assets" in report_obj
        has_report_instances="instances" in report_obj
        if has_report_assets != has_report_instances:
            raise WorkspaceManifestError("BUILD_REPORT must provide assets[] and instances[] together")
        if has_report_assets:
            report_assets=report_obj.get("assets");report_instances=report_obj.get("instances")
            if not isinstance(report_assets,list) or not isinstance(report_instances,list):
                raise WorkspaceManifestError("BUILD_REPORT assets/instances must be arrays")
            if len(report_assets)>100000 or len(report_instances)>1000000:
                raise WorkspaceManifestError("BUILD_REPORT asset/instance count is unreasonable")
            report_assets_by_id={}
            for idx,row in enumerate(report_assets):
                if not isinstance(row,dict):raise WorkspaceManifestError(f"BUILD_REPORT assets[{idx}] must be an object")
                rid=row.get("id");stem=row.get("stem")
                if not isinstance(rid,str) or not rid or not isinstance(stem,str) or not stem:
                    raise WorkspaceManifestError(f"BUILD_REPORT assets[{idx}] is missing id/stem")
                key=rid.casefold()
                if key in report_assets_by_id:raise WorkspaceManifestError(f"duplicate BUILD_REPORT asset id: {rid}")
                report_assets_by_id[key]=row
            report_instances_by_id={}
            for idx,row in enumerate(report_instances):
                if not isinstance(row,dict):raise WorkspaceManifestError(f"BUILD_REPORT instances[{idx}] must be an object")
                iid=row.get("id");aid=row.get("asset")
                if not isinstance(iid,str) or not iid or not isinstance(aid,str) or not aid:
                    raise WorkspaceManifestError(f"BUILD_REPORT instances[{idx}] is missing id/asset")
                # C++ consumer accepts JSON numeric INT/FLOAT only for these values.
                for field in ("position","rotation_deg"):
                    v=row.get(field)
                    if not isinstance(v,list) or len(v)!=3 or any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(float(x)) for x in v):
                        raise WorkspaceManifestError(f"BUILD_REPORT instance {iid!r} {field} is invalid")
                key=iid.casefold()
                if key in report_instances_by_id:raise WorkspaceManifestError(f"duplicate BUILD_REPORT instance id: {iid}")
                report_instances_by_id[key]=row
            for iid,inst in instances.items():
                rr=report_instances_by_id.get(iid)
                if rr is None:
                    continue  # legacy Workspace V1 report coverage may be partial
                report_asset=report_assets_by_id.get(rr["asset"].casefold())
                if report_asset is None:
                    raise WorkspaceManifestError(f"BUILD_REPORT instance references unknown report asset: {rr['asset']}")
                source_asset=report_asset.get("source_asset") or report_asset.get("id")
                if not isinstance(source_asset,str) or source_asset.casefold()!=str(inst.get("asset_ref","")).casefold():
                    raise WorkspaceManifestError(f"BUILD_REPORT runtime asset source disagrees with workspace asset_ref for instance: {inst.get('id')}")
                workspace_asset=assets[str(inst.get("asset_ref","")).casefold()]
                report_backend=report_asset.get("backend")
                workspace_backend=workspace_asset.get("backend")
                if isinstance(workspace_backend,str) and workspace_backend and isinstance(report_backend,str) and report_backend and report_backend!=workspace_backend:
                    raise WorkspaceManifestError(f"BUILD_REPORT backend disagrees with workspace scene asset for instance: {inst.get('id')}")
                for field in ("position","rotation_deg"):
                    a=[float(x) for x in rr[field]];b=[float(x) for x in inst[field]]
                    if math.sqrt(sum((x-y)*(x-y) for x,y in zip(a,b)))>1e-4:
                        raise WorkspaceManifestError(f"BUILD_REPORT instance transform disagrees with workspace scene instance: {inst.get('id')}")

    authoring=m.get("authoring")
    if not isinstance(authoring,dict):raise WorkspaceManifestError("authoring must be an object")
    sem=authoring.get("semantic_instances",[])
    if not isinstance(sem,list):raise WorkspaceManifestError("authoring.semantic_instances must be an array")
    sem_ids=set()
    for idx,row in enumerate(sem):
        if not isinstance(row,dict):raise WorkspaceManifestError(f"authoring.semantic_instances[{idx}] must be an object")
        iid=row.get("instance_id");aid=row.get("asset_id");role=row.get("role")
        if not isinstance(iid,str) or iid.casefold() not in instances:raise WorkspaceManifestError(f"semantic instance references unknown instance: {iid!r}")
        if iid.casefold() in sem_ids:raise WorkspaceManifestError(f"duplicate semantic instance: {iid}")
        sem_ids.add(iid.casefold())
        if not isinstance(aid,str) or aid.casefold() not in assets:raise WorkspaceManifestError(f"semantic instance {iid!r} references unknown asset: {aid!r}")
        if role not in ALLOWED_AUTHORING_ROLES:raise WorkspaceManifestError(f"semantic instance {iid!r} has unsupported role: {role!r}")
        if role == "terrain" and (not isinstance(row.get("navigation_group"),str) or not row.get("navigation_group").strip()):
            raise WorkspaceManifestError(f"terrain semantic instance {iid!r} is missing navigation_group")
    if authoring.get("available") is True and len(sem_ids) != len(instances):
        raise WorkspaceManifestError("authoring semantic instance coverage does not match scene instances")
    bounds=authoring.get("authored_bounds")
    if bounds is not None:
        if not isinstance(bounds,dict):raise WorkspaceManifestError("authoring.authored_bounds must be an object")
        mn=_finite3(bounds.get("min"),"authoring.authored_bounds.min");mx=_finite3(bounds.get("max"),"authoring.authored_bounds.max")
        if any(mn[k] > mx[k] for k in range(3)):raise WorkspaceManifestError("authoring.authored_bounds min exceeds max")
        if bounds.get("axis") != "Y_UP" or bounds.get("units") != "metres":raise WorkspaceManifestError("authored_bounds must use Y_UP/metres")
    ml=authoring.get("recommended_move_limit")
    if ml is not None:
        if not isinstance(ml,dict):raise WorkspaceManifestError("authoring.recommended_move_limit must be an object")
        c=_finite2(ml.get("center_xz"),"recommended_move_limit.center_xz")
        h=_finite2(ml.get("half_extents_xz"),"recommended_move_limit.half_extents_xz",positive=True)
        if ml.get("units") != "metres":raise WorkspaceManifestError("recommended_move_limit must use metres")
        rp=ml.get("runtime_packaging")
        if rp is not None and rp not in ("packaged","not_packaged"):
            raise WorkspaceManifestError("recommended_move_limit.runtime_packaging is invalid")

    navigation=m.get("navigation")
    if not isinstance(navigation,dict):raise WorkspaceManifestError("navigation must be an object")
    expected_nav="packaged" if ("navmesh" in roles or "navmesh_metadata" in roles) else "not_packaged"
    if navigation.get("runtime_files") != expected_nav:raise WorkspaceManifestError("navigation.runtime_files disagrees with build resource roles")
    runtime_product=navigation.get("runtime_product")
    if expected_nav=="packaged":
        if roles.count("navmesh") != 2 or roles.count("navmesh_metadata") != 2:
            raise WorkspaceManifestError("packaged runtime navigation requires exactly LOW/HIGH HKT and LOW/HIGH NVMD resources")
        if runtime_product is not None:
            if not isinstance(runtime_product,dict):raise WorkspaceManifestError("navigation.runtime_product must be an object or null")
            if runtime_product.get("mode") not in ("single_tile_active_clearance_v1","automatic_multitile_active_clearance_v1"):
                raise WorkspaceManifestError("navigation.runtime_product.mode is invalid")
            tc=runtime_product.get("tile_count")
            if isinstance(tc,bool) or not isinstance(tc,int) or tc < 1:
                raise WorkspaceManifestError("navigation.runtime_product.tile_count is invalid")
    elif runtime_product is not None:
        raise WorkspaceManifestError("navigation.runtime_product present while runtime_files is not_packaged")

    if report_obj is not None:
        ra_raw=report_obj.get("runtime_authoring")
        if ra_raw is None:
            ra={}
        elif not isinstance(ra_raw,dict):
            raise WorkspaceManifestError("BUILD_REPORT runtime_authoring must be an object when present")
        else:
            ra=ra_raw
        rmove=ra.get("move_limit") if isinstance(ra.get("move_limit"),dict) else None
        rnav=ra.get("fresh_navmesh") if isinstance(ra.get("fresh_navmesh"),dict) else None
        if isinstance(ml,dict):
            expected_move="packaged" if rmove else "not_packaged"
            if ml.get("runtime_packaging") is not None and ml.get("runtime_packaging") != expected_move:
                raise WorkspaceManifestError("recommended_move_limit.runtime_packaging disagrees with BUILD_REPORT runtime_authoring")
            if rmove:
                rc=_finite3(rmove.get("center"),"BUILD_REPORT move_limit center")
                rh=_finite3(rmove.get("half_extents"),"BUILD_REPORT move_limit half_extents")
                if [rc[0],rc[2]] != c:raise WorkspaceManifestError("recommended_move_limit center disagrees with packaged map.rmpa")
                if [rh[0],rh[2]] != h:raise WorkspaceManifestError("recommended_move_limit half extents disagree with packaged map.rmpa")
        if runtime_product is not None:
            if not rnav:raise WorkspaceManifestError("navigation.runtime_product has no BUILD_REPORT fresh_navmesh authority")
            detail=rnav.get("detail") or {}
            if not isinstance(detail,dict):raise WorkspaceManifestError("BUILD_REPORT fresh_navmesh detail is missing")
            detail_tc=detail.get("tile_count")
            if isinstance(detail_tc,bool) or not isinstance(detail_tc,int):raise WorkspaceManifestError("BUILD_REPORT fresh_navmesh detail tile_count is invalid")
            for key in ("mode","tile_count"):
                if runtime_product.get(key) != detail.get(key):raise WorkspaceManifestError(f"navigation.runtime_product.{key} disagrees with BUILD_REPORT")
            if runtime_product.get("source") != rnav.get("source"):raise WorkspaceManifestError("navigation.runtime_product.source disagrees with BUILD_REPORT")

    contract=m.get("consumer_contract")
    if not isinstance(contract,dict):raise WorkspaceManifestError("consumer_contract must be an object")
    if contract.get("source_mutation_allowed") is not False:raise WorkspaceManifestError("consumer contract must forbid source mutation")
    if contract.get("cpk_repack_required") is not False:raise WorkspaceManifestError("consumer contract must not require CPK repack")
    if contract.get("unknown_schema_policy") != "fail_closed":raise WorkspaceManifestError("consumer contract must fail closed on unknown schema")
    return m

def write_workspace_manifest(project_path: Path, output_dir: Path, *,
                             authoring: dict | None = None,
                             addon_version: str = "unknown") -> tuple[Path, dict]:
    output_dir = Path(output_dir).resolve()
    manifest = build_workspace_manifest(project_path, output_dir, authoring=authoring, addon_version=addon_version)
    path = output_dir / FILENAME
    temp = output_dir / (FILENAME + ".tmp")
    try:
        temp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
        # Producer/consumer parity gate: never commit a Workspace V1 document that
        # the frozen reference consumer would reject. Validation happens while the
        # previous final manifest is still untouched, then os.replace semantics from
        # Path.replace() make the final promotion atomic on the same filesystem.
        validate_workspace_manifest(temp, verify_resources=True)
        temp.replace(path)
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path, manifest

__all__ = ["SCHEMA", "FILENAME", "WorkspaceManifestError", "build_workspace_manifest", "validate_workspace_manifest", "write_workspace_manifest", "static_scatter_semantic_rows"]
