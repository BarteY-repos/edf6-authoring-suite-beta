#!/usr/bin/env python3
"""Python preflight verifier for EDF6 Mission Bundle <-> K41 Map Head <-> Mod Output.

Checks EDF6_MISSION_BUNDLE_V1 logical IDs, pack/mission uniqueness, asset runtime
path scoping, optional K41 latest-head resolution for registered custom maps,
and optional built bundle manifest/file SHA-256 consistency without launching Godot.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import authoring_suite_map_head_resolution_k41 as k41
import authoring_suite_map_source_inputs_k50 as k50


SCHEMA = "EDF6_BUNDLE_PREFLIGHT_V1"
BUNDLE_SCHEMA = "EDF6_MISSION_BUNDLE_V1"
LOGICAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
MISSION_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,127}$")


class BundlePreflightError(ValueError):
    pass


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _check_no_link(path: Path, label: str) -> None:
    if k50._has_symlink_component(path):
        raise BundlePreflightError(f"{label} traverses a symlink/junction: {path}")


def _valid_runtime_path(raw: str) -> bool:
    s = str(raw or "").strip().replace("\\", "/")
    if not s or "\x00" in s or s.startswith("/"):
        return False
    parts = [p for p in s.split("/") if p]
    return ".." not in parts and "." not in parts


def validate_bundle_document(doc: dict) -> dict:
    """Validate an EDF6_MISSION_BUNDLE_V1 document against MPPP V0 rules."""
    if not isinstance(doc, dict):
        raise BundlePreflightError("Bundle JSON root must be an object")
    if doc.get("schema") != BUNDLE_SCHEMA or doc.get("format") != 1:
        raise BundlePreflightError("Unsupported Bundle schema or format")
    bid = doc.get("id")
    bname = doc.get("name")
    if not isinstance(bid, str) or not LOGICAL_ID_RE.fullmatch(bid):
        raise BundlePreflightError(f"Bundle id violates MPPP V0 contract: {bid!r}")
    if not isinstance(bname, str) or not bname.strip():
        raise BundlePreflightError("Bundle name is empty")

    packs = doc.get("packs")
    if not isinstance(packs, list) or not packs:
        raise BundlePreflightError("Bundle must contain at least one logical pack")

    pack_ids: set[str] = set()
    scene_paths: set[str] = set()
    mode_config_packs = 0
    total_missions = 0
    enabled_missions = 0

    for pi, pack in enumerate(packs):
        if not isinstance(pack, dict):
            raise BundlePreflightError(f"packs[{pi}] must be an object")
        pid = pack.get("id")
        pname = pack.get("name")
        if not isinstance(pid, str) or not LOGICAL_ID_RE.fullmatch(pid):
            raise BundlePreflightError(f"Logical pack id violates MPPP V0 contract: {pid!r}")
        if not isinstance(pname, str) or not pname.strip():
            raise BundlePreflightError(f"Logical pack name is empty for {pid!r}")
        if pid in pack_ids:
            raise BundlePreflightError(f"Duplicate logical pack id: {pid!r}")
        pack_ids.add(pid)
        slot = pack.get("preferred_dev_slot", -1)
        if isinstance(slot, bool) or not isinstance(slot, int) or (slot != -1 and not (3 <= slot <= 99)):
            raise BundlePreflightError(f"Pack {pid} preferred_dev_slot must be -1 or MP03..MP99")
        mc = pack.get("mode_config_source")
        if mc is not None:
            if not isinstance(mc, dict) or not str(mc.get("path", "")).strip():
                raise BundlePreflightError(f"Pack {pid} mode_config_source is incomplete")
            sslot = mc.get("source_slot")
            if isinstance(sslot, bool) or not isinstance(sslot, int) or not (3 <= sslot <= 99):
                raise BundlePreflightError(f"Pack {pid} mode_config_source.source_slot must be MP03..MP99")
            mode_config_packs += 1

        missions = pack.get("missions")
        if not isinstance(missions, list):
            raise BundlePreflightError(f"Pack {pid} missions must be an array")
        mission_ids: set[str] = set()
        for mi, mission in enumerate(missions):
            if not isinstance(mission, dict):
                raise BundlePreflightError(f"Pack {pid} missions[{mi}] must be an object")
            mid = mission.get("id")
            sc = mission.get("scene_path")
            enabled = mission.get("enabled", True)
            if not isinstance(mid, str) or not MISSION_ID_RE.fullmatch(mid) or ".." in mid:
                raise BundlePreflightError(f"Mission id invalid in pack {pid}: {mid!r}")
            if not isinstance(sc, str) or not sc.strip():
                raise BundlePreflightError(f"Mission scene_path is empty for {pid}/{mid}")
            if not isinstance(enabled, bool):
                raise BundlePreflightError(f"Mission enabled must be boolean for {pid}/{mid}")
            if mid.casefold() in mission_ids:
                raise BundlePreflightError(f"Duplicate/case-colliding mission id in pack {pid}: {mid!r}")
            mission_ids.add(mid.casefold())
            sc_key = sc.strip().replace("\\", "/").casefold()
            if sc_key in scene_paths:
                raise BundlePreflightError(f"Duplicate mission scene registration: {sc!r}")
            scene_paths.add(sc_key)
            total_missions += 1
            if enabled:
                enabled_missions += 1

    if mode_config_packs not in (0, len(packs)):
        raise BundlePreflightError("mode_config_source must be declared on all packs or none")

    assets = doc.get("assets", [])
    if not isinstance(assets, list):
        raise BundlePreflightError("Bundle assets must be an array")
    asset_ids: set[str] = set()
    scoped_paths: set[str] = set()
    for ai, asset in enumerate(assets):
        if not isinstance(asset, dict):
            raise BundlePreflightError(f"assets[{ai}] must be an object")
        aid = asset.get("id")
        rpath = asset.get("runtime_path")
        dist = asset.get("distribution")
        apack = str(asset.get("pack_id", ""))
        if not isinstance(aid, str) or not LOGICAL_ID_RE.fullmatch(aid):
            raise BundlePreflightError(f"Asset id violates MPPP V0 contract: {aid!r}")
        if aid in asset_ids:
            raise BundlePreflightError(f"Duplicate asset id: {aid!r}")
        asset_ids.add(aid)
        if not isinstance(rpath, str) or not _valid_runtime_path(rpath):
            raise BundlePreflightError(f"Asset runtime_path invalid: {rpath!r}")
        if dist not in {"global_dependency", "bundle_override", "pack_override"}:
            raise BundlePreflightError(f"Unknown asset distribution for {aid!r}: {dist!r}")
        if dist == "pack_override" and (not apack or apack not in pack_ids):
            raise BundlePreflightError(f"Pack override asset references unknown pack: {aid!r}")
        if dist != "pack_override" and apack:
            raise BundlePreflightError(f"Non-pack override asset must not set pack_id: {aid!r}")
        scope = "global" if dist == "global_dependency" else ("bundle" if dist == "bundle_override" else f"pack:{apack.lower()}")
        skey = f"{scope}\n{rpath.strip().replace('\\', '/').lower()}"
        if skey in scoped_paths:
            raise BundlePreflightError(f"Duplicate runtime path in scope {scope}: {rpath!r}")
        scoped_paths.add(skey)

    return {
        "bundle_id": bid,
        "pack_count": len(packs),
        "mission_count": total_missions,
        "enabled_mission_count": enabled_missions,
        "asset_count": len(assets),
    }


def verify_custom_map_heads(
    custom_maps: list[dict],
    authoring_root: Path,
    backend_root: Path | None = None,
) -> list[dict]:
    """Verify each registered custom map against K41 read-only head resolution."""
    backend = Path(backend_root) if backend_root is not None else HERE
    _check_no_link(authoring_root, "authoring_root")
    root = authoring_root.resolve(strict=True)
    seen_families: set[str] = set()
    resolved_rows: list[dict] = []
    for row in custom_maps:
        if not isinstance(row, dict):
            raise BundlePreflightError("custom_maps entry must be an object")
        pid = str(row.get("project_id", "")).strip()
        fam = str(row.get("map_family", "")).strip()
        if not pid or not fam:
            raise BundlePreflightError("custom_maps entry missing project_id or map_family")
        if fam.casefold() in seen_families:
            raise BundlePreflightError(f"Duplicate custom map_family in registry: {fam}")
        seen_families.add(fam.casefold())
        map_dir = root / "Maps" / pid
        source_json = map_dir / "map_source.poc.json"
        initial_dir = map_dir / "Build"
        revs_dir = root / "MapBuildRevisions" / pid
        try:
            head = k41.resolve(source_json, backend, initial_dir, revs_dir, pid, fam)
        except k41.HeadResolutionError as exc:
            raise BundlePreflightError(f"Map {pid} ({fam}) failed K41 head resolution: {exc}") from exc
        resolved_rows.append({
            "project_id": pid,
            "map_family": fam,
            "build_dir": head["build_dir"],
            "workspace": head["workspace"],
            "status": head["status"],
        })
    return resolved_rows


def verify_built_bundle_output(bundle_dir: Path) -> dict:
    """Verify emitted pack manifests and MISSION.AC / MISSION.RMPA SHA-256 digests."""
    _check_no_link(bundle_dir, "bundle_dir")
    out = bundle_dir.resolve(strict=True)
    if not out.is_dir():
        raise BundlePreflightError(f"Built bundle directory not found: {out}")
    packs_verified = 0
    missions_verified = 0
    for pack_dir in sorted(p for p in out.iterdir() if p.is_dir() and (p / "pack.json").is_file()):
        pack_meta = json.loads((pack_dir / "pack.json").read_text(encoding="utf-8-sig"))
        if pack_meta.get("schema") != "EDF6_LOGICAL_MISSION_PACK_V1":
            raise BundlePreflightError(f"Invalid pack.json schema in {pack_dir.name}")
        missions_root = pack_dir / "missions"
        for m in (pack_meta.get("missions") or []):
            mid = str(m.get("id", ""))
            mdir = missions_root / mid
            mmeta_path = mdir / "mission.json"
            ac_path = mdir / "MISSION.AC"
            rmpa_path = mdir / "MISSION.RMPA"
            for label, fp in (("mission.json", mmeta_path), ("MISSION.AC", ac_path), ("MISSION.RMPA", rmpa_path)):
                _check_no_link(fp, f"{pack_dir.name}/{mid}/{label}")
                if not fp.is_file():
                    raise BundlePreflightError(f"Missing built mission artifact: {fp}")
            mmeta = json.loads(mmeta_path.read_text(encoding="utf-8-sig"))
            if _sha256_file(ac_path) != str(mmeta.get("ac_sha256", "")).lower():
                raise BundlePreflightError(f"MISSION.AC SHA-256 mismatch in {pack_dir.name}/{mid}")
            if _sha256_file(rmpa_path) != str(mmeta.get("rmpa_sha256", "")).lower():
                raise BundlePreflightError(f"MISSION.RMPA SHA-256 mismatch in {pack_dir.name}/{mid}")
            missions_verified += 1
        packs_verified += 1
    if packs_verified == 0:
        raise BundlePreflightError(f"No built pack.json folders found in {out}")
    return {"packs_verified": packs_verified, "missions_verified": missions_verified}


def preflight_bundle(
    bundle_path: Path,
    *,
    authoring_root: Path | None = None,
    custom_maps: list[dict] | None = None,
    backend_root: Path | None = None,
    built_bundle_dir: Path | None = None,
) -> dict:
    """Run full Bundle <-> K41 <-> Built Output preflight audit without GUI."""
    bp = Path(bundle_path)
    _check_no_link(bp, "bundle_path")
    raw = bp.resolve(strict=True).read_text(encoding="utf-8-sig")
    doc = json.loads(raw)
    summary = validate_bundle_document(doc)
    maps_report: list[dict] = []
    if custom_maps:
        if authoring_root is None:
            raise BundlePreflightError("authoring_root is required when custom_maps are provided")
        maps_report = verify_custom_map_heads(custom_maps, Path(authoring_root), backend_root)
    built_report = verify_built_bundle_output(Path(built_bundle_dir)) if built_bundle_dir is not None else None
    return {
        "schema": SCHEMA,
        "status": "PASS",
        "bundle": summary,
        "custom_maps": maps_report,
        "built_output": built_report,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bundle", required=True, type=Path)
    ap.add_argument("--authoring-root", type=Path)
    ap.add_argument("--map-registry", type=Path, help="Optional JSON array or {custom_maps:[...]} file")
    ap.add_argument("--backend-root", type=Path)
    ap.add_argument("--built-dir", type=Path)
    args = ap.parse_args(argv)
    try:
        maps = None
        if args.map_registry is not None:
            _check_no_link(args.map_registry, "map_registry")
            reg = json.loads(args.map_registry.resolve(strict=True).read_text(encoding="utf-8-sig"))
            maps = reg["custom_maps"] if isinstance(reg, dict) else reg
        rep = preflight_bundle(
            args.bundle,
            authoring_root=args.authoring_root,
            custom_maps=maps,
            backend_root=args.backend_root,
            built_bundle_dir=args.built_dir,
        )
    except (BundlePreflightError, k41.HeadResolutionError, ValueError, OSError) as exc:
        print(json.dumps({"schema": SCHEMA, "status": "FAIL", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
