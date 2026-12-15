#!/usr/bin/env python3
"""NB-2: build an edited copy ("fork") of a native EDF6 map family.

Reads a read-only extracted native family (e.g. the editor's private CPK cache),
applies supported edit intents through the EXISTING writers, renames every
family file to a new IG_* family and publishes one Map Workspace V1 package
(EDF6_MAP_TOOLS_WORKSPACE.json + BUILD_REPORT.json) that Bundle/Mod Platform
already consume. No retail file is written; output is a new directory.

Supported in this version:
- K8 transform patch (native_mac_transform_patch.apply_patch) on the MAC.
- NB-3.3 Duplicate of existing placements (native_retail_duplicate.duplicate),
  only on maps whose whole MAPB/MAPO graph the existing profile reader describes.
Not yet qualified for retail maps (refused with a clear reason, see NB-3):
- Delete, NAT-12 material/DDS and other NAT-13 structural intents.
Edited Field terrain (F2): the edited main FMB is packaged under a new same-length
terrain stem (MAC names, MAD body name and RAB texture aliases follow, see
native_field_fork.py); its collision (F4) and its NAV (native_field_nav.py) follow.
The NAV then follows the objects (native_object_nav.py). Terrain paint (P3b) is written to the same FMB and changes neither collision nor NAV.
Unchanged FMB files keep their native names and are NOT packaged (the game
loads them from the base installation).

Decision record: docs/ADR_NB1_NATIVE_MAP_FORK_PACKAGING.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
MAP_TOOLS = REPO / "Project" / "Source" / "Backend" / "edf6_map_tools"
for p in (str(HERE), str(MAP_TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import native_mac_transform_patch as k8  # noqa: E402
import native_retail_duplicate as nrd  # noqa: E402
import native_field_fork as nff  # noqa: E402
import native_rab_edits as nre  # noqa: E402
import native_foreign_models as nfm  # noqa: E402
import native_field_materials as nfmat  # noqa: E402
from map_family_identity import MapFamilyIdentityError, validate_map_family  # noqa: E402
import workspace_manifest as wm  # noqa: E402

def _mad_body_prefixes(mad_path: Path) -> set[str]:
    nc = nfm._tool("native_cache_v2")
    names = nc._body_rows(nc.TagReader(nc.load_mad_payload(mad_path)))[2]
    return {n.split(".", 1)[0].casefold() for n in names if n}


def _variant_bodies(mad: bytes, source_mad: Path, report: list, work_parent: Path) -> tuple[bytes, dict]:
    """Beta 0.9 P3: a model variant collides like its model. The bodies `<model>.<node>` of the
    source MAD are added once more as `<variant>.<node>`; nothing else of the MAD changes.
    Two variants of one model copy the same bodies, so every variant is its own import step."""
    nc, mi = nfm._tool("native_cache_v2"), nfm._tool("mad_import")
    source_names = nc._body_rows(nc.TagReader(nc.load_mad_payload(source_mad)))[2]
    counts = {}
    with tempfile.TemporaryDirectory(prefix=".variant-bodies-", dir=str(work_parent)) as tmp:
        current = Path(tmp) / "BASE.MAD"
        current.write_bytes(mad)
        expected = list(nc._body_rows(nc.TagReader(nc.load_mad_payload(current)))[2])
        step = 0
        for row in report:
            for old, new in sorted((row.get("bodies") or {}).items()):
                found = [i for i, n in enumerate(source_names) if n.split(".", 1)[0].casefold() == old.casefold()]
                if not found:
                    raise ValueError(f"{row['name']}: the map has no collision body {old}")
                names = {i: new + source_names[i][len(old):] for i in found}
                step += 1
                out = Path(tmp) / f"STEP{step}.MAD"
                rep = mi.import_native_bodies(authored_mad=current, native_mad=source_mad, source_body_indices=found,
                                              out=out, body_names=names, retail_target=True)
                if rep["imported_body_count"] != len(found):
                    raise ValueError(f"{row['name']}: not every collision body was copied")
                expected += list(names.values())
                counts[row["name"]] = counts.get(row["name"], 0) + len(found)
                current = out
        after = nc._body_rows(nc.TagReader(nc.load_mad_payload(current)))[2]
        if sorted(after) != sorted(expected):
            raise ValueError("the collision file does not have the expected variant bodies")
        return current.read_bytes(), counts


SCHEMA = "EDF6_NATIVE_MAP_FORK_RECEIPT_V1"
BUILD_MODE = "native_fork_v1"
MAX_FILE_BYTES = 1024 * 1024 * 1024


# NB-8.1: paint and materials never need new NAV; the rest is said in the editor after every build.
NAV_GAP_TOLD = 1.5  # m
NAVIGATION_NOTES = {
    "FOLLOWS_FIELD_EDIT": "",
    "FOLLOWS_OBJECT_EDIT": "",
    "FOLLOWS_FIELD_AND_OBJECT_EDIT": "",
    "FOLLOWS_FIELD_EDIT_NOT_OBJECTS": "NAV follows the ground, but characters still avoid the old places of moved or deleted "
                                      "objects and do not know the new ones.",
    "STALE_AFTER_FIELD_EDIT": "NAV was not rebuilt: characters still walk as on the old ground.",
    "REBUILT_AFTER_CAVE_EDIT": "",
    "REBUILT_IN_EDIT_AREAS": "",
    "REBUILT_AFTER_CAVE_EDIT_NOT_OBJECTS": "NAV was rebuilt from the edited rock, but characters do not know moved, deleted or "
                                           "new objects.",
    "SOURCE_NAV_REUSED_AFTER_TRANSFORM_EDIT": "NAV was not rebuilt: characters still avoid the old places of moved or deleted "
                                              "objects and may walk into the new ones.",
}


class ForkError(ValueError):
    """A refusal; ``stage`` names the writer and ``targets`` the scene objects it is about (NB-2.5)."""

    def __init__(self, message: str, stage: str | None = None, targets: list[dict] | None = None):
        super().__init__(message)
        self.stage = stage
        self.targets = list(targets or [])


STAGES = {
    "input": "Reading the map",
    "moves": "Moved, turned or deleted objects",
    "copies": "Copied objects",
    "materials": "Material values and textures",
    "models": "Objects from other maps",
    "terrain": "Terrain",
    "collision": "Collision",
    "writing": "Writing the copy",
    "build": "Building the copy",
}


def placement_target(index: int, asset_name: str = "") -> dict:
    """The scene object of MAPB placement ``index`` (``edf6_native_source_record_id`` in the editor)."""
    return {"ref": f"MAPB_T2_{int(index):08d}", "label": f"object {int(index)}" + (f" ({asset_name})" if asset_name else "")}


def asset_target(name: str) -> dict:
    """The first scene object whose asset has this stem, e.g. the terrain placement of a Field FMB."""
    stem = Path(str(name)).stem
    return {"ref": f"ASSET:{stem.lower()}", "label": str(name)}


_PLACEMENT_IN_TEXT = re.compile(r"\bplacement (\d+)\b")


class _stage:
    """Tags a ForkError raised inside with the writer that refused and, if the text names one, the placement."""

    def __init__(self, name: str, targets: list[dict] | None = None):
        self.name, self.targets = name, targets or []

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, _tb):
        if isinstance(exc, ForkError):
            if exc.stage is None:
                exc.stage = self.name
            if not exc.targets:
                exc.targets = list(self.targets) or [placement_target(int(m)) for m in _PLACEMENT_IN_TEXT.findall(str(exc))[:20]]
        return False


def where(exc: BaseException) -> str:
    """`file:line in function` of the innermost frame of the project's own code an exception passed through."""
    frames = traceback.extract_tb(exc.__traceback__)
    project = Path(__file__).resolve().parents[2]  # Project/: Automation and Source
    own = [f for f in frames if Path(f.filename).resolve().is_relative_to(project)] or frames
    if not own:
        return ""
    f = own[-1]
    return f"{Path(f.filename).name}:{f.lineno} in {f.name}"


def failure(exc: BaseException, step: str) -> dict:
    """The ERROR result of a fault of the tools (not a refusal): what failed, during which step and where. The
    traceback goes to stderr, which the editor keeps in its tool log."""
    return {"status": "ERROR", "error": f"{type(exc).__name__}: {exc}" + (f" (while: {step})" if step else ""),
            "stage": "build", "stage_label": step or STAGES["build"], "where": where(exc), "targets": []}


def refusal(exc: Exception) -> dict:
    """The REFUSED result the editor turns into Problems rows."""
    stage = getattr(exc, "stage", None) or "build"
    return {"status": "REFUSED", "error": str(exc), "stage": stage, "stage_label": STAGES.get(stage, stage),
            "targets": list(getattr(exc, "targets", []) or [])}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _find_ci(directory: Path, name: str) -> Path | None:
    want = name.casefold()
    hits = [p for p in directory.iterdir() if p.is_file() and p.name.casefold() == want]
    if len(hits) > 1:
        raise ForkError(f"ambiguous source file (case variants): {name}")
    return hits[0] if hits else None


def _read(path: Path) -> bytes:
    size = path.stat().st_size
    if size <= 0 or size > MAX_FILE_BYTES:
        raise ForkError(f"source file empty or too large: {path.name}")
    return path.read_bytes()


def collect_source(source_dir: Path, family: str, weather: list[str] | None) -> dict:
    fam = family.upper()
    files: dict[str, Path] = {}
    for ext in ("MAC", "MAD", "RAB"):
        p = _find_ci(source_dir, f"{fam}.{ext}")
        if p is None:
            raise ForkError(f"required source file missing: {fam}.{ext}")
        files[ext] = p
    nav = {}
    for suffix in ("NAVMESH.HKT", "NAVMESH_H.HKT", "NAVMESH.NVMD", "NAVMESH_H.NVMD"):
        p = _find_ci(source_dir, f"{fam}.{suffix}")
        if p is not None:
            nav[suffix] = p
    if nav and len(nav) != 4:
        raise ForkError("navigation set is incomplete; need LOW/HIGH HKT and NVMD or none")
    presets: dict[str, dict[str, Path]] = {}
    prefix = f"{fam}_".casefold()
    for p in sorted(source_dir.iterdir()):
        if not p.is_file() or not p.name.casefold().startswith(prefix):
            continue
        stem, ext = p.stem, p.suffix.upper().lstrip(".")
        if ext not in ("MAE", "RAB"):
            continue
        preset = stem[len(fam) + 1:].upper()
        presets.setdefault(preset, {})[ext] = p
    presets = {k: v for k, v in presets.items() if "MAE" in v}
    if weather:
        wanted = [w.upper() for w in weather]
        missing = [w for w in wanted if w not in presets]
        if missing:
            raise ForkError(f"weather preset(s) not found in source: {', '.join(missing)}")
        presets = {k: presets[k] for k in wanted}
    if not presets:
        raise ForkError("no weather MAE found for the source family; a playable map needs at least one preset")
    return {"core": files, "nav": nav, "weather": presets}


_UTF16_NAME = re.compile(rb"(?:[\x20-\x7e]\x00){3,120}")


def _utf16_names(data: bytes, suffixes: tuple[str, ...]) -> list[str]:
    out = set()
    for m in _UTF16_NAME.finditer(data):
        text = m.group().decode("utf-16-le").lower()
        if text.endswith(suffixes):
            out.add(text)
    return sorted(out)


def base_installation_dependencies(srcset: dict) -> dict:
    """Native names the copied files still reference (NB-3.1 finding).

    The MAC names its Field FMB files explicitly (e.g. ig_heigen507.fmb) and
    every MAE names its map RMPA and LocalEnv DDS by the SOURCE family. A fork
    keeps those names, so the game resolves them from the base installation;
    an edited FMB therefore needs these references renamed (NB-3.5).
    """
    mac = srcset["core"]["MAC"].read_bytes()
    mae_refs: set[str] = set()
    for parts in srcset["weather"].values():
        mae_refs.update(_utf16_names(parts["MAE"].read_bytes(), (".rmpa", ".dds")))
    return {"mac_field_fmb": _utf16_names(mac, (".fmb",)), "mae_native_refs": sorted(mae_refs)}


def _placements(mac: bytes) -> list[dict]:
    _, _, placements = k8._parse_mac_mapb(mac)
    return placements


def field_documents(heights, paint) -> dict[str, tuple]:
    """source FMB name -> (height document, paint document)"""
    out: dict[str, list] = {}
    for slot, load, paths in ((0, nff.load_height_points, heights), (1, nff.load_paint_points, paint)):
        for path in paths if isinstance(paths, (list, tuple)) else [paths] if paths is not None else []:
            doc = load(Path(path))
            pair = out.setdefault(str(doc["source_fmb"]).lower(), [None, None])
            if pair[slot] is not None:
                raise nff.FieldForkError(f"two edits of one kind for {doc['source_fmb']}")
            if pair[1 - slot] and str(pair[1 - slot]["source_fmb_sha256"]).lower() != str(doc["source_fmb_sha256"]).lower():
                raise nff.FieldForkError("the height and paint edits belong to different Field FMBs")
            pair[slot] = doc
    return {k: tuple(v) for k, v in out.items()}


def _navigation_state(sculpted: bool, nav_report, objects: bool, object_report=None, rebuild_report=None) -> str:
    if rebuild_report and not rebuild_report.get("error") and (sculpted or objects):
        return "REBUILT_IN_EDIT_AREAS"
    if sculpted and (not nav_report or nav_report.get("error")):
        return "STALE_AFTER_FIELD_EDIT"
    fitted = bool(object_report) and not object_report.get("error")
    if sculpted and nav_report.get("rebuilt_from_edited_rock"):
        return "REBUILT_AFTER_CAVE_EDIT_NOT_OBJECTS" if objects and not fitted else "REBUILT_AFTER_CAVE_EDIT"
    if sculpted:
        return ("FOLLOWS_FIELD_AND_OBJECT_EDIT" if fitted else "FOLLOWS_FIELD_EDIT_NOT_OBJECTS") if objects else "FOLLOWS_FIELD_EDIT"
    return ("FOLLOWS_OBJECT_EDIT" if fitted else "SOURCE_NAV_REUSED_AFTER_TRANSFORM_EDIT") if objects else "UNCHANGED_SOURCE"


# NB-8.2 (owner decision 2026-12-05): a playable map ships only with a NAV built fresh after any edit that changes it.
# NAV that follows the ground or the objects, or the old NAV, is not enough.
SHIPPABLE_NAV_STATES = {"UNCHANGED_SOURCE", "REBUILT_AFTER_CAVE_EDIT", "REBUILT_IN_EDIT_AREAS"}
NAV_SHIP_BLOCKED = ("This copy cannot be published or staged: its edits change the NAV, and building the NAV again where the "
                    "map was edited did not succeed (owner decision NB-8.2). The build report says why.")
NAV_SHIP_BLOCKED_SOURCE = ("This copy cannot be published or staged: it is a copy of a copy whose NAV was not built from scratch "
                           "after its edits (owner decision NB-8.2).")


def _source_nav_shippable(source_dir: Path) -> bool:
    """A game map or a new map (no fork receipt) ships its own NAV; a copy says it in its receipt (absent = no)."""
    path = Path(source_dir) / "NATIVE_FORK_RECEIPT.json"
    if not path.is_file():
        return True
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("navigation_shippable") is True
    except (OSError, ValueError):
        return False


def _navigation_shippable(state: str, has_nav: bool, source_shippable: bool) -> tuple[bool, str]:
    if state == "REBUILT_AFTER_CAVE_EDIT":
        return True, ""
    if state == "REBUILT_IN_EDIT_AREAS" and not source_shippable:
        return False, NAV_SHIP_BLOCKED_SOURCE  # only the areas of this copy are new; those of the copy before are not
    if not source_shippable:
        return False, NAV_SHIP_BLOCKED_SOURCE
    if not has_nav or state in SHIPPABLE_NAV_STATES:
        return True, ""
    return False, NAV_SHIP_BLOCKED


def _cave_generator(source_dir: Path) -> str | None:
    """The generator of a new cave (also through forks of it), whose NAV may be rebuilt after a 3D edit."""
    path = Path(source_dir) / "BUILD_REPORT.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return None
    value = report.get("generator") or report.get("cave_generator")
    return value if value == "native_new_cave_v1" else None


def _added_objects(before: list, after: list, duplicate_report, foreign_doc) -> list:
    """(index, donor map or None, donor index) of the placements behind those of the source map."""
    out = [(row["index"], None, row["donor"]) for row in (duplicate_report or {}).get("added", ())]
    rows = nfm.normalize(foreign_doc) if foreign_doc else []
    first = len(after) - len(rows)
    out += [(first + k, row["family"], row["source_index"]) for k, row in enumerate(rows)]
    if [row[0] for row in out] != list(range(len(before), len(after))):
        raise ForkError("the new placements are not at the end of the map")
    return out


def _map_opener(game_dir, local_sources=None):
    """`open_map(family)`: the NAV and placements of another map (a local copy or the game), None when it has no NAV."""
    import native_object_nav as objects  # noqa: PLC0415

    def open_map(family):
        if family in (local_sources or {}):
            source = nfm.open_local_family(local_sources[family])
            if not all(f"{source.family}.{suffix}" in source.files for suffix in nfm.NAV_SUFFIXES):
                return None
            data = {suffix: source.path(suffix).read_bytes() for suffix in nfm.NAV_SUFFIXES}
            return objects.Map(data.__getitem__, _placements(source.mac))
        data = nfm.game_nav(game_dir, family) if game_dir is not None else {}
        if not data:
            return None
        return objects.Map(data.__getitem__, _placements(nfm.donor_mac(nfm.game_parts(game_dir)[family], family)))

    return open_map


def _fit_objects(files: dict, before: list, after: list, added: list, ground, game_dir, progress, local_sources=None) -> tuple[dict, dict]:
    """NAV files that know the objects of the copy; the given ones and the reason when that is refused."""
    import native_object_nav as objects  # noqa: PLC0415

    open_map = _map_opener(game_dir, local_sources)
    try:
        return objects.fit(files, before, after, added, open_map, ground, lambda text: progress(0.75, text))
    except (ValueError, IndexError, KeyError, AssertionError, struct.error) as exc:
        return files, {"error": f"NAV refused: {exc}"}


def _rebuild_nav(files: dict, sources: dict, source_mac: bytes, source_mad: bytes, copy_mac: bytes, copy_mad: bytes,
                 before: list, after: list, added: list, ground, game_dir, progress, local_sources=None) -> tuple[dict, dict]:
    """NB-8.2: NAV built again from the collision of the copy in the areas its edits touch (`native_nav_rebuild`).

    `files`: the NAV after following the ground and the objects (its NVMD knows moved and new objects); `sources`: the
    NAV of the source map, whose faces under unchanged objects give their outlines. Returns the new files and a report,
    or the given files and {"error": ...}; then the copy keeps the NAV of the steps before and is not shippable."""
    import numpy as np  # noqa: PLC0415
    import native_map_collision as nmc  # noqa: PLC0415
    import native_nav_rebuild as nnr  # noqa: PLC0415
    import native_object_nav as objects  # noqa: PLC0415

    step = "finding where the edits change the NAV"
    try:
        progress(0.78, "Finding where the edits change the NAV")
        old_world = nmc.MapCollision(source_mad)
        new_world = old_world if copy_mad == source_mad else nmc.MapCollision(copy_mad)  # read the shapes once
        moved = {i for i, (a, b) in enumerate(zip(before, after)) if nnr._changed(a, b)} | set(range(len(before), len(after)))
        if not moved and ground is None:
            return files, {}
        world_before = nmc.world_triangles(source_mac, source_mad, only=moved, collision=old_world)
        world_after = nmc.world_triangles(copy_mac, copy_mad, only=moved, collision=new_world)
        home = objects.Map(sources.__getitem__, before)
        donors = {None: home}
        open_map = _map_opener(game_dir, local_sources)
        origin = {index: (family, donor) for index, family, donor in added}

        def footprint(world, i):
            family, donor = origin.get(i, (None, i))
            if family not in donors:
                donors[family] = open_map(family)
            source = donors[family]
            return source.footprint(world, donor, after[i]["rotation_deg"]) if source is not None else None

        def walked(world, i):
            family, donor = origin.get(i, (None, i))
            source = donors.get(family)
            return source.walked(world, donor, after[i]["rotation_deg"]) if source is not None else []

        out, report = dict(files), {"objects": [], "areas": {}}
        for world in objects.WORLDS:
            step = f"{world}: edit areas"
            found = nnr.edit_areas(before, after, world_before, world_after, ground, nnr.MARGIN[world])
            report["objects"] = found["objects"]
            report["terrain_triangles"] = found["terrain_triangles"]
            report["areas"][world] = found["areas"]
            if not found["areas"]:
                continue
            a = np.array(found["areas"])
            box = (float(a[:, 0].min()), float(a[:, 1].min()), float(a[:, 2].max()), float(a[:, 3].max()))
            progress(0.8, f"Building the NAV again where the map was edited ({world})")
            step = f"{world}: collision of the areas"
            here = nmc.world_triangles(copy_mac, copy_mad, box=box, collision=new_world)
            indices = sorted(set(here["owner"].tolist()))
            step = f"{world}: object outlines"
            shapes, missing = nnr.object_shapes(world, out[world + ".NVMD"], after, footprint, indices, walked)
            step = f"{world}: new faces in {len(found['areas'])} area(s)"
            hkt, nvmd, made = nnr.rebuild_world(out[world + ".HKT"], out[world + ".NVMD"], world, found["areas"],
                                                here["triangles"], here["owner"], after, shapes)
            out[world + ".HKT"], out[world + ".NVMD"] = hkt, nvmd
            report[world] = {**made, "objects_without_outline": missing}
        return out, report
    except Exception as exc:  # noqa: BLE001 - any fault keeps the NAV of the steps before, and the ship gate
        print(f"NAV not built again ({step}):", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return files, {"error": f"NAV not built again ({step}): {type(exc).__name__}: {exc}"[:2000], "step": step, "where": where(exc)}


def _objects_moved(changes: list, ground) -> bool:
    """Objects that only went up or down with the sculpted ground do not count."""
    for c in changes:
        p, q = c["before_position"], c["after_position"]
        if ground is None or p[0] != q[0] or p[2] != q[2] or abs(q[1] - p[1]) > ground.largest() + 1.0 or (
                list(c["before_rotation_deg"]) != list(c["after_rotation_deg"])):
            return True
    return False


def _vertical_moves(before: list, after: list) -> list:
    """(x, z, vertical move) of every object of the source map; 0 when it was also moved sideways or turned."""
    out = []
    for a, b in zip(before, after):
        if str(a["asset_name"]).lower().endswith(".fmep"):
            continue
        p, q = [float(v) for v in a["position"]], [float(v) for v in b["position"]]
        straight = p[0] == q[0] and p[2] == q[2] and a["rotation_deg"] == b["rotation_deg"]
        out.append((p[0], p[2], q[1] - p[1] if straight else 0.0))
    return out


def _rebuild_note(rebuild: dict) -> str:
    """What the editor says after the NAV was built again in the edit areas (NB-8.2)."""
    areas = max((len(v) for v in (rebuild.get("areas") or {}).values()), default=0)
    faces = sum(int(rebuild.get(w, {}).get("faces added", 0)) for w in ("NAVMESH", "NAVMESH_H"))
    note = f"NAV was built again from the collision in {areas} area(s) round the edits ({faces} new faces)."
    blind = sorted({i for w in ("NAVMESH", "NAVMESH_H") for i in rebuild.get(w, {}).get("objects_without_outline", ())})
    if blind:
        note += (f" {len(blind)} object(s) there have no outline in the game's NAV: the ground under them is not linked to them, "
                 "so it does not open when they are destroyed.")
    split = {w: int(rebuild[w]["pieces after"]) - int(rebuild[w]["pieces before"]) for w in ("NAVMESH", "NAVMESH_H")
             if "pieces after" in rebuild.get(w, {})}
    split = {w: n for w, n in split.items() if n > 0}
    if split:
        where_ = ", ".join(f"{n} in {'HUMAN' if w == 'NAVMESH_H' else 'BIG'}" for w, n in sorted(split.items()))
        note += (f" The NAV now has more separate pieces than before ({where_}): an edit may close a place off, or new faces "
                 "may not join the old ones there. Check that soldiers and enemies still reach the edited places in the game.")
    places = [(w, p) for w in ("NAVMESH_H", "NAVMESH") for p in rebuild.get(w, {}).get("places cut off", ())]
    if places:
        named = "; ".join(f"{'HUMAN' if w == 'NAVMESH_H' else 'BIG'} ({p['x']:g}, {p['z']:g}) {p['square_metres']:g} m2"
                          for w, p in places[:5])
        note += f" Places the rebuilt NAV no longer joins to the rest (x, z): {named}."
    return note


def _navigation_note(receipt: dict) -> str:
    note = NAVIGATION_NOTES.get(receipt["navigation_state"], "")
    rebuild = receipt.get("navigation_rebuild") or {}
    if receipt["navigation_state"] == "REBUILT_IN_EDIT_AREAS":
        return _rebuild_note(rebuild)
    if rebuild.get("error"):
        note = f"{note} ({rebuild['error']})".strip()
    follow = receipt.get("navigation_follow") or {}
    if follow.get("error"):
        return f"{note} ({follow['error']})"
    objects = receipt.get("navigation_objects") or {}
    if objects.get("error"):
        note = f"{note} ({objects['error']})"
    elif objects:
        import native_object_nav  # noqa: PLC0415
        note = f"{note} {native_object_nav.note(objects)}".strip()
    gap = max([r.get("largest_gap_left", 0.0) for k, r in follow.items() if k.startswith("NAVMESH") and isinstance(r, dict)],
              default=0.0)  # 0 when no floor moved; a rebuilt NAV has no gap
    if gap > NAV_GAP_TOLD:
        note = f"{note} In some places the NAV leaves the new ground by up to {gap:.1f} m (steep rock or objects).".strip()
    return note


def _edit_field(mac: bytes, heights, paint, fork: str, taken: set[str], dependencies: dict, fmb_dir: Path, fmb_tool_root,
                stored_mac: bytes, game=None, arrays=None):
    """One edited Field FMB under a new same-length terrain stem (F2, F5, P3b); collision follows later."""
    doc = heights or paint
    source_fmb = str(doc["source_fmb"])
    if source_fmb.lower() not in {n.lower() for n in dependencies["mac_field_fmb"]}:
        raise ForkError(f"{source_fmb} is not a Field FMB named by this map")
    if fmb_tool_root is None:
        raise ForkError("Field edits need the canonical fmb_tool (fmb_tool_root)")
    fmb_path = _find_ci(fmb_dir, source_fmb)
    if fmb_path is None:
        raise ForkError(f"source Field FMB {source_fmb} not found next to the map")
    old_stem = Path(source_fmb).stem.lower()
    new_stem = nff.new_field_stem(old_stem, fork, taken)
    source = _read(fmb_path)
    if _sha(source) != str(doc["source_fmb_sha256"]).lower():
        raise ForkError("Field edit was made for a different FMB")
    out, writer, plants, sculpted, painted = source, {}, {}, None, None
    place, others = None, []
    if heights:
        stored_placements = _placements(stored_mac)  # before any terrain of this copy got its new name
        place = nff.field_placement(stored_placements, old_stem)
        out, writer = nff.edit_field_fmb(source, heights, Path(fmb_tool_root))
        # F5: trees, grass and small objects keep their place on the moved ground.
        missing = []
        for name in dependencies["mac_field_fmb"]:
            stem, path = Path(name).stem.lower(), _find_ci(fmb_dir, name)
            if stem == old_stem:
                continue
            try:
                other = nff.field_placement(stored_placements, stem)
            except nff.FieldForkError:
                other = None
            if path is None or other is None:
                missing.append(name)
            else:
                others.append((_read(path), [float(v) for v in other["position"]]))
        mac, plants = nff.move_field_plants(mac, source, out, Path(fmb_tool_root), [float(v) for v in place["position"]], others, stored_mac)
        if missing:
            plants["fields_not_checked"] = missing
        sculpted = out
    if paint:
        out, painted = nff.paint_field_fmb(out, paint, Path(fmb_tool_root), game, arrays)
    mac, renames = nff.rename_in_mac(mac, old_stem, new_stem)
    return {"source_fmb": fmb_path.name, "source_fmb_sha256": doc["source_fmb_sha256"],
            "old_stem": old_stem, "new_stem": new_stem, "fmb_file": f"{new_stem.upper()}.FMB",
            "mac_renames": renames, "plants": plants, "fmb_bytes": out, "source": source, "sculpted": sculpted,
            "nav": None if place is None else {"placement": [float(v) for v in place["position"]], "others": others},
            "xyz": nff.is_xyz(heights),
            "paint": painted, "writer": {k: v for k, v in writer.items() if k != "edits"}}, mac


def profile_copy(mae, preset, variant):
    """Update only independently addressable numeric values in weathers.dsgo."""
    import math
    import copy
    import importlib
    weather_dir = str(MAP_TOOLS / "Backend" / "Backends" / "weather_source_v1")
    if weather_dir not in sys.path:
        sys.path.insert(0, weather_dir)
    parser = importlib.import_module("weather_dsgo")
    if variant.get("sha256") != _sha(mae):
        raise ForkError("Weather source changed. Save the profile again.")
    blocks = [b.payload for b in nfm._modules()[3](mae)[1] if b.name.casefold() == "weathers.dsgo"]
    if len(blocks) != 1 or not blocks[0] or mae.count(blocks[0]) != 1:
        raise ForkError("Weather archive has no unique editable DSGO block")
    blob = blocks[0]
    doc = parser.parse_dsgo(blob, number_base=0)[0]
    expected = copy.deepcopy(doc)
    def named(node, name):
        matches = [v for v in node["variables"] if v.get("name", "").casefold() == name.casefold()]
        if len(matches) != 1:
            raise ForkError(f"Missing or ambiguous weather field {name}")
        return matches[0]
    profile = named(expected, preset)["value"]
    allowed = {"_wind": (0, 1000), "_farClipZ": (1, 1000000), "_distantFarClipZ": (1, 1000000)}
    for fog in ("_fog", "_brightnessFog"):
        allowed.update({fog+"/0": (0, 1000000), fog+"/2": (0.01, 16), fog+"/3": (0.001, 1000000)})
        for i in range(4):
            allowed[f"{fog}/1/{i}"] = (0, 1 if i == 3 else 16)
    for i in range(3):
        allowed[f"_ambient/{i}"] = (0, 16)
        allowed[f"_sky/0/{i}"] = (0, 16)
    for light in range(4):
        for part in range(3):
            for channel in range(3):
                allowed[f"_lights/{light}/{part}/{channel}"] = (-16 if part == 2 else 0, 16)
    data = bytearray(blob)
    used = set()
    values = variant["values"]
    if not isinstance(values, dict) or not values:
        raise ForkError("Empty weather variant")
    for path, number in values.items():
        if path not in allowed or type(number) not in (int, float) or not math.isfinite(number):
            raise ForkError(f"Unsupported numeric weather field {path}")
        lo, hi = allowed[path]
        if not lo <= number <= hi:
            raise ForkError(f"Weather value outside supported range for {path}")
        name, *steps = path.split("/")
        node = named(profile, name)
        for step in steps:
            node = node["value"][int(step)]
        off = node.get("number_offset")
        if node["type"] != "double" or off is None or off in used:
            raise ForkError(f"Invalid or shared weather value {path}")
        used.add(off)
        node["value"] = number
        struct.pack_into("<d" if profile["endian"] == "LE" else ">d", data, off, number)
    for i in range(4):
        if any(path.startswith(f"_lights/{i}/2/") for path in values):
            direction = named(profile, "_lights")["value"][i]["value"][2]["value"]
            if sum(v["value"]**2 for v in direction[:3]) <= 1e-6:
                raise ForkError("A light direction cannot be zero")
    if parser.parse_dsgo(bytes(data), number_base=0)[0] != expected:
        raise ForkError("A different weather field changed during verification")
    return mae.replace(blob, bytes(data), 1)


def build_fork(source_dir: Path, source_family: str, fork_family: str, output_dir: Path, *,
               k8_patch: Path | None = None, duplicates: Path | None = None, weather: list[str] | None = None,
               reserved_families: set[str] | None = None, unsupported_intents: list[Path] | None = None,
               display_name: str = "", field_heights=None, field_paint=None, fmb_tool_root: Path | None = None,
               field_fmb_dir: Path | None = None, rab_edits: Path | None = None,
               foreign_models: Path | None = None, game_dir: Path | None = None,
               mdb_ground_edits: Path | None = None, weather_variant: Path | None = None, progress=lambda fraction, text: None) -> dict:
    source_dir = Path(source_dir).resolve()
    output_dir = Path(output_dir).resolve()
    with _stage("input"):
        try:
            fork = validate_map_family(fork_family, "fork family")
        except MapFamilyIdentityError as exc:
            raise ForkError(str(exc)) from exc
        src = source_family.strip().upper()
        if not src or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for c in src):
            raise ForkError("source family must be an uppercase EDF6 map stem")
        reserved = {r.strip().upper() for r in (reserved_families or set()) if r.strip()}
        if fork == src or fork in reserved:
            raise ForkError(f"fork family {fork} collides with an existing EDF6 map family")
        if unsupported_intents:
            names = ", ".join(p.name for p in unsupported_intents)
            raise ForkError("material/DDS/structural/Field intents are not yet qualified for retail native maps "
                            f"(plan NB-3); remove them or wait for NB-3: {names}")
        if output_dir.exists():
            raise ForkError(f"output already exists (no-clobber): {output_dir}")
        if source_dir == output_dir or source_dir in output_dir.parents:
            raise ForkError("output must not be inside the source folder")

        progress(0.02, "Reading the map files")
        if mdb_ground_edits is not None:
            # P3c is not finished: the edited model would be written, but the map would keep its old collision
            # (the MAD is written before the models) and no game test says whether a second ground body is accepted.
            raise ForkError("sculpting ground that is a model (a map without terrain files) is not supported yet: "
                            "its collision would keep the old shape")
        srcset = collect_source(source_dir, src, weather)
        mac = _read(srcset["core"]["MAC"])
        mac_sha = _sha(mac)
    changes: list[dict] = []
    if k8_patch is not None:
        doc = json.loads(Path(k8_patch).read_text(encoding="utf-8-sig"))
        with _stage("moves"):
            try:
                mac, changes = k8.apply_patch(mac, doc)
            except k8.PatchError as exc:
                raise ForkError(f"K8 transform patch refused: {exc}") from exc
            # NB-3.2: .FMEP placements are Field terrain anchors (FMB patches);
            # moving them desynchronises terrain, collision and the reused NAV.
            # The editor never offers them as movable; the publisher refuses too.
            field = [c for c in changes if str(c.get("asset_name", "")).lower().endswith(".fmep")]
            if field:
                raise ForkError("Field terrain placements (.fmep) cannot be moved in a native map copy: "
                                + ", ".join(f"{c['index']}:{c['asset_name']}" for c in field[:5]),
                                targets=[placement_target(c["index"], c["asset_name"]) for c in field])
    with _stage("copies"):
        duplicate_report = None
        if duplicates is not None:
            # NB-3.3: intents are bound to the SOURCE MAC; a K8 edit changes only
            # transform floats, so donor indices and assets stay valid afterwards.
            try:
                doc = nrd.normalize_intents(json.loads(Path(duplicates).read_text(encoding="utf-8-sig")))
            except nrd.RetailDuplicateError as exc:
                raise ForkError(str(exc)) from exc
            if doc.get("source_mac_sha256") != mac_sha:
                raise ForkError("Duplicate intents were made for a different source MAC")
            doc = dict(doc, source_mac_sha256=hashlib.sha256(mac).hexdigest())
            try:
                mac, duplicate_report = nrd.duplicate(mac, doc)
            except nrd.RetailDuplicateError as exc:
                raise ForkError(str(exc)) from exc
    with _stage("materials"):
        material_edits = None
        if rab_edits is not None:
            try:
                material_edits = nre.load(Path(rab_edits))
            except nre.RabEditError as exc:
                raise ForkError(f"material edits refused: {exc}") from exc
            if _sha(_read(srcset["core"]["RAB"])) != str(material_edits["source_rab_sha256"]).lower():
                raise ForkError("the material edits were made for a different source RAB")
    material_report = None
    mdb_ground_report = None
    mdb_edited_models = []
    foreign_report = foreign = foreign_work = None
    foreign_doc = None
    with _stage("models"):
        if foreign_models is not None:
            progress(0.05, "Reading models of other maps")
            foreign_doc = json.loads(Path(foreign_models).read_text(encoding="utf-8-sig"))
            try:
                local = nfm.local_sources(foreign_doc)
            except nfm.ForeignModelError as exc:
                raise ForkError(f"models of other maps refused: {exc}") from exc
            if game_dir is None and any(row["family"] not in local for row in nfm.normalize(foreign_doc)):
                raise ForkError("models of game maps need the game folder")
            output_dir.parent.mkdir(parents=True, exist_ok=True)
            foreign_work = tempfile.TemporaryDirectory(prefix=f".{output_dir.name}.models-", dir=str(output_dir.parent))
            try:
                parts = nfm.game_parts(game_dir) if any(row["family"] not in local for row in nfm.normalize(foreign_doc)) else {}

                def open_family(name: str):
                    if name not in parts:
                        raise nfm.ForeignModelError(f"the game has no map {name}")
                    return nfm.GameFamily(parts[name], name, foreign_work.name)

                foreign = nfm.add_models(nfm.Family(source_dir, src, mac), foreign_doc, open_family, Path(foreign_work.name), False)
                mac, foreign_report = foreign["mac"], foreign["report"]
            except (nfm.ForeignModelError, ValueError, KeyError, OSError, struct.error) as exc:
                foreign_work.cleanup()
                raise ForkError(f"models of other maps refused: {exc}") from exc
    dependencies = base_installation_dependencies(srcset)
    fields: list[dict] = []
    stored_mac = mac
    game = arrays = None
    try:
        documents = field_documents(field_heights, field_paint)
        wanted = [material for _h, paint in documents.values() if paint
                  for material in paint.get("materials", [])]
        if wanted:
            progress(0.1, "Reading terrain materials")
            needs_game = any("authored" not in material for material in wanted)
            if needs_game and game_dir is None:
                raise ForkError("terrain materials of other maps need the game folder")
            try:
                game = nfmat.Game(game_dir) if needs_game else None
                arrays = nfmat.Arrays(_read(srcset["core"]["RAB"]), src)
            except ValueError as exc:
                raise ForkError(f"terrain materials refused: {exc}") from exc
        for source_fmb, (heights, paint) in sorted(documents.items()):
            with _stage("terrain", [asset_target((heights or paint)["source_fmb"])]):
                try:
                    field, mac = _edit_field(mac, heights, paint, fork, reserved | {src} | {f["new_stem"].upper() for f in fields},
                                             dependencies, Path(field_fmb_dir or source_dir), fmb_tool_root, stored_mac, game, arrays)
                except nff.FieldForkError as exc:
                    raise ForkError(str(exc)) from exc
            fields.append(field)
            progress(0.3, "Writing the terrain")
    except nff.FieldForkError as exc:
        raise ForkError(str(exc), stage="terrain") from exc
    except ForkError as exc:
        if exc.stage is None:
            exc.stage = "terrain"
        raise
    sculpted = any(f["sculpted"] is not None for f in fields)
    cave_generator = _cave_generator(source_dir)
    # A new cave gets its NAV rebuilt from the edited rock, so a widened passage is walkable; a game cave's NAV follows the floor.
    fresh_rock = [(f["fmb_bytes"], f["nav"]["placement"]) for f in fields
                  if cave_generator and f["sculpted"] is not None and f.get("xyz") and f["nav"]]
    ground, nav_report = None, None
    if sculpted and srcset["nav"]:
        progress(0.32, "Reading the ground for the NAV")
        try:
            ground = nff.nav_ground(fields, Path(fmb_tool_root))
        except nff.FieldForkError as exc:
            nav_report = {"error": str(exc)}
    for field in fields:
        field.pop("nav")
    variant_rab, variant_report = None, []
    if material_edits and material_edits.get("variants"):
        try:
            if material_edits.get("source_mac_sha256", "").lower() != mac_sha:
                raise nre.RabEditError("variant bindings belong to another MAC")
            source_rab = foreign["rab"] if foreign else _read(srcset["core"]["RAB"])
            mac, variant_rab, material_edits, variant_report = nre.variants(
                mac, source_rab, material_edits, _mad_body_prefixes(srcset["core"]["MAD"]))
        except (ValueError, KeyError, TypeError, IndexError, struct.error) as exc:
            raise ForkError(f"model variant refused: {exc}", stage="materials") from exc
    placements = _placements(mac)
    stored_placements = _placements(_read(srcset["core"]["MAC"]))

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.stage-", dir=str(output_dir.parent)))
    try:
        written: dict[str, dict] = {}
        source_digests: dict[str, str] = {}
        texture_aliases: dict = {"texture_aliases_added": []}

        def put(name: str, data: bytes, source_name: str, source_sha: str) -> None:
            (stage / name).write_bytes(data)
            written[name] = {"sha256": _sha(data), "bytes": len(data)}
            source_digests[name] = f"{source_name}:{source_sha}"

        put(f"{fork}.MAC", mac, srcset["core"]["MAC"].name, mac_sha)
        for ext in ("MAD", "RAB"):
            progress(0.35 if ext == "MAD" else 0.6, "Rebuilding collision" if ext == "MAD" else "Writing models and textures")
            source_data = _read(srcset["core"][ext])
            data = foreign["rab"] if foreign and ext == "RAB" else source_data
            if ext == "RAB" and variant_rab is not None:
                data = variant_rab
            if ext == "RAB" and any("enkei" not in n for n in dependencies["mac_field_fmb"]):
                # The terrain textures are named after the map, so every renamed Field map needs them.
                try:
                    data, texture_aliases = nff.add_rab_texture_aliases(data, src, fork)
                except nff.FieldForkError as exc:
                    raise ForkError(str(exc), stage="terrain") from exc
            if ext == "RAB" and material_edits is not None:
                try:
                    data, material_report = nre.apply(data, material_edits, src, fork)
                except nre.RabEditError as exc:
                    raise ForkError(f"material edits refused: {exc}", stage="materials") from exc
            if ext == "RAB" and mdb_ground_edits is not None:
                import native_mdb_ground_sculpt as nmgs
                mdb_doc = json.loads(Path(mdb_ground_edits).read_text(encoding="utf-8-sig"))
                data, mdb_ground_report = nmgs.apply_mdb_ground_edits_to_rab(data, mdb_doc)
                mdb_edited_models = mdb_ground_report.pop("edited_models", [])
            if ext == "MAD" and mdb_edited_models:
                import native_mdb_ground_sculpt as nmgs
                with tempfile.TemporaryDirectory(prefix="edf6_mdb_mad_") as mdb_tmp:
                    data, mdb_mad_report = nmgs.rebuild_ground_mad_bytes(data, mdb_edited_models, Path(mdb_tmp))
                mdb_ground_report = {**(mdb_ground_report or {}), "mad": mdb_mad_report}
            if ext == "RAB" and arrays is not None:
                try:  # after replaced pictures, which keep the size of the arrays
                    data, texture_aliases["arrays_extended"] = arrays.write(data, fork)
                except ValueError as exc:
                    raise ForkError(f"terrain materials refused: {exc}", stage="terrain") from exc
            for field in fields if ext == "MAD" else []:
                try:
                    # F4: collision follows the edited FMB, or the build is refused.
                    collision, source, shape = None, field.pop("source"), field.pop("sculpted")
                    if shape is not None:
                        data, collision = nff.rebuild_field_mad(data, source, shape, Path(fmb_tool_root), field["old_stem"],
                                                                field.get("xyz", False))
                    data, field["mad"] = nff.rename_in_mad(data, field["old_stem"], field["new_stem"])
                    field["mad"]["collision"] = collision
                except nff.FieldForkError as exc:
                    raise ForkError(str(exc), stage="collision", targets=[asset_target(field["source_fmb"])]) from exc
            if foreign and ext == "MAD":  # after the terrain, whose rebuild wants an untouched file
                base = Path(foreign_work.name) / "TERRAIN.MAD"
                base.write_bytes(data)
                try:
                    made, foreign_report["collision"] = foreign["merge"].build_mad(Path(foreign_work.name), base)
                    data = _read(made)
                except (nfm.ForeignModelError, ValueError, KeyError, OSError, struct.error) as exc:
                    raise ForkError(f"collision of models of other maps refused: {exc}", stage="collision") from exc
            if ext == "MAD" and any(row.get("bodies") for row in variant_report):
                try:
                    data, variant_bodies = _variant_bodies(data, srcset["core"]["MAD"], variant_report, output_dir.parent)
                except (ValueError, KeyError, OSError, struct.error) as exc:
                    raise ForkError(f"collision of model variants refused: {exc}", stage="collision") from exc
                for row in variant_report:
                    row["collision_bodies"] = variant_bodies.get(row["name"], 0)
            put(f"{fork}.{ext}", data, srcset["core"][ext].name, _sha(source_data))
        for field in fields:
            put(field["fmb_file"], field.pop("fmb_bytes"), field["source_fmb"], field["source_fmb_sha256"])
        edited_stems = {f["old_stem"].casefold() for f in fields}
        fmb_search_dir = Path(field_fmb_dir or source_dir)
        local_fmbs = {p.name.casefold(): p for p in fmb_search_dir.iterdir() if p.is_file() and p.suffix.lower() == ".fmb"} if fmb_search_dir.is_dir() else {}
        for ref_name in dependencies.get("mac_field_fmb", ()):
            ref_base = Path(ref_name).name
            if Path(ref_base).stem.casefold() in edited_stems:
                continue
            cand = local_fmbs.get(ref_base.casefold())
            if cand is not None:
                fmb_raw = _read(cand)
                put(cand.name, fmb_raw, cand.name, _sha(fmb_raw))
        if ground is None and mdb_edited_models:
            import native_mdb_ground_sculpt as nmgs
            ground = nmgs.make_mdb_ground_sampler([m for _, m in mdb_edited_models])
        nav_files, nav_source, object_report, rebuild_report = {}, {}, None, None
        fresh_nav = {}
        if cave_generator and fresh_rock and srcset["nav"]:
            import native_new_map as nnm  # noqa: PLC0415 (imports this module)
            progress(0.7, "Rebuilding the cave NAV from the edited rock")
            try:
                fresh_nav, made = nnm.build_cave_nav_files(nnm.cave_ir_from_fmbs(fresh_rock), lambda f, t: progress(0.7, t), 0.7)
                nav_report = {"rebuilt_from_edited_rock": True, "generator": cave_generator, "agents": made}
            except (nnm.NewMapError, ValueError) as exc:  # the NAV that follows the floor stays, and it is said
                nav_report = {**(nav_report or {}), "rebuild_refused": str(exc)[:300]}
        for suffix, path in sorted(srcset["nav"].items()):
            data = source_data = _read(path)
            if suffix in fresh_nav:
                data = fresh_nav[suffix]
            elif ground is not None and suffix.endswith(".HKT") and not (nav_report or {}).get("error"):
                progress(0.7, "Fitting the NAV to the ground")
                try:
                    data, made = nff.follow_nav(data, ground, _vertical_moves(stored_placements, placements))
                    nav_report = {**(nav_report or {}), suffix: made}
                except nff.FieldForkError as exc:  # the copy is still useful: both worlds keep the old NAV, and it is said
                    nav_report = {"error": str(exc)}
            nav_files[suffix], nav_source[suffix] = data, source_data
        if nav_report and nav_report.get("error"):
            nav_files = dict(nav_source)
        elif nav_files:
            added = _added_objects(stored_placements, placements, duplicate_report, foreign_doc)
            if added or changes:
                progress(0.75, "Fitting the NAV to the objects")
                nav_files, object_report = _fit_objects(nav_files, stored_placements, placements, added, ground, game_dir, progress,
                                                       nfm.local_sources(foreign_doc) if foreign_doc else {})
            if (added or changes or ground is not None) and not fresh_nav and not (object_report or {}).get("error"):
                nav_files, rebuild_report = _rebuild_nav(
                    nav_files, nav_source, _read(srcset["core"]["MAC"]), _read(srcset["core"]["MAD"]), mac,
                    (stage / f"{fork}.MAD").read_bytes(), stored_placements, placements, added, ground, game_dir, progress,
                    nfm.local_sources(foreign_doc) if foreign_doc else {})
        for suffix, path in sorted(srcset["nav"].items()):
            put(f"{fork}.{suffix}", nav_files[suffix], path.name, _sha(nav_source[suffix]))
        profile = None
        if weather_variant:
            profile = json.loads(Path(weather_variant).read_text(encoding="utf-8-sig"))
            if not isinstance(profile, dict) or profile.get("preset") not in srcset["weather"]:
                raise ForkError("The chosen weather preset does not exist on this map")
        for preset, parts in sorted(srcset["weather"].items()):
            for ext, path in sorted(parts.items()):
                data = _read(path)
                source_sha = _sha(data)
                if ext == "MAE" and profile and profile["preset"] == preset:
                    try:
                        data = profile_copy(data, preset, profile)
                    except (KeyError, ValueError, IndexError, TypeError, struct.error) as exc:
                        raise ForkError(f"Weather variant refused: {exc}") from exc
                put(f"{fork}_{preset}.{ext}", data, path.name, source_sha)

        progress(0.85, "Writing the map description")
        asset_ids: dict[str, str] = {}
        assets = []
        instances = []
        semantic_instances = []
        xs = [p["position"][0] for p in placements]
        zs = [p["position"][2] for p in placements]
        for p in placements:
            name = p["asset_name"]
            aid = asset_ids.get(name.casefold())
            if aid is None:
                aid = f"native_{len(asset_ids):05d}"
                asset_ids[name.casefold()] = aid
                assets.append({"id": aid, "kind": "native_mapb_asset", "backend": "native_fork_v1",
                               "edf_stem": Path(name).stem, "source": {"mode": "native_fork"}})
            iid = f"mapb_t2_{p['index']:06d}"
            instances.append({"id": iid, "asset_ref": aid,
                              "position": p["position"], "rotation_deg": p["rotation_deg"], "scale": [1.0, 1.0, 1.0]})
            is_field = name.lower().endswith(".fmep")
            row = {"object_name": iid, "instance_id": iid, "asset_id": aid,
                   "role": "terrain" if is_field else "authored_static"}
            if is_field:
                row["navigation_group"] = "terrain"
            semantic_instances.append(row)
        first_preset = sorted(srcset["weather"])[0]
        project = {"project": {"id": fork.lower(), "display_name": display_name or f"{src} (edited)", "map_family": fork,
                               "weather": first_preset.lower(), "units": "metres", "axis": "Y_UP"},
                   "assets": assets, "instances": instances}
        authoring = {"available": True, "semantic_instances": semantic_instances}
        src_ws_path = Path(source_dir) / "EDF6_MAP_TOOLS_WORKSPACE.json"
        src_ml = None
        src_vegetation = {}
        src_weather = {}
        if src_ws_path.is_file():
            try:
                src_ws = json.loads(src_ws_path.read_text(encoding="utf-8"))
                src_ml = (src_ws.get("authoring") or {}).get("recommended_move_limit")
                # Carry only source-bound vegetation metadata; the native MAC/RAB
                # retain the actual model aliases and resources in the copy.
                src_report_path = source_dir / "BUILD_REPORT.json"
                if (src_report_path.is_file() and src_ws.get("project", {}).get("map_family") == src
                        and src_ws.get("build", {}).get("report") == src_report_path.name):
                    src_report_bytes = src_report_path.read_bytes()
                    if _sha(src_report_bytes) == src_ws["build"].get("report_sha256"):
                        src_report = json.loads(src_report_bytes)
                        preferred_weather = str(src_ws["project"].get("weather", "")).upper()
                        if preferred_weather in srcset["weather"]:
                            project["project"]["weather"] = preferred_weather.lower()
                        source_weather = str(src_report.get("weather_source", ""))
                        if ("FINE" in srcset["weather"] and source_weather.startswith("AUTHORED_")) or (
                                source_weather.startswith("EXTERNAL_") and
                                source_weather.removeprefix("EXTERNAL_") in srcset["weather"]):
                            src_weather = {"weather_source": source_weather}
                            if source_weather.startswith("EXTERNAL_") and isinstance(src_report.get("weather_build"), dict):
                                src_weather["weather_build"] = src_report["weather_build"]
                        if isinstance(src_report.get("vegetation"), dict) and src_report.get("vegetation_source"):
                            src_vegetation = {"vegetation_source": src_report.get("vegetation_source"),
                                              "vegetation": src_report["vegetation"]}
                        if src_report.get("own_trees"):
                            src_vegetation["own_trees"] = src_report["own_trees"]
            except Exception:
                src_ml = None
        if isinstance(src_ml, dict) and src_ml.get("center_xz") and src_ml.get("half_extents_xz"):
            authoring["recommended_move_limit"] = {
                "source": "authored_scene_bounds_plus_margin",
                "center_xz": list(src_ml["center_xz"]),
                "half_extents_xz": list(src_ml["half_extents_xz"]),
                "margin": float(src_ml.get("margin", 0.0)),
                "units": "metres",
            }
        elif xs and zs:
            cx = (min(xs) + max(xs)) * 0.5
            cz = (min(zs) + max(zs)) * 0.5
            hx = max(128.0, (max(xs) - min(xs)) * 0.5)
            hz = max(128.0, (max(zs) - min(zs)) * 0.5)
            authoring["recommended_move_limit"] = {
                "source": "authored_scene_bounds_plus_margin",
                "center_xz": [cx, cz],
                "half_extents_xz": [hx, hz],
                "margin": 0.0,
                "units": "metres",
            }
        receipt = {
            "schema": SCHEMA, "source_family": src, "fork_family": fork,
            "source_files": source_digests, "k8_changes": changes,
            "native_duplicates": duplicate_report,
            "foreign_models": foreign_report,
            "unchanged_field_fmb": "not packaged; loaded from the base installation",
            "field_terrain": fields[0] if fields else None,
            "more_field_terrain": fields[1:],
            "field_textures": texture_aliases,
            "material_edits": material_report,
            "model_variants": variant_report,
            "weather_variant": profile,
            "collision_state": ("FIELD_SHAPE_REBUILT_OFFLINE" if sculpted else "UNCHANGED_SOURCE"),
            "weather_presets": sorted(srcset["weather"]),
            "base_installation_dependencies": dependencies,
            "navigation": ("not packaged" if not srcset["nav"] else
                           "rebuilt from the edited rock" if (nav_report or {}).get("rebuilt_from_edited_rock") else
                           "built again where the map was edited" if rebuild_report and not rebuild_report.get("error") else
                           "follows the edited ground" if nav_report and not nav_report.get("error") else
                           "follows the objects" if object_report and not object_report.get("error") else "copied unchanged"),
            "navigation_state": _navigation_state(sculpted, nav_report, object_report != {} and (
                _objects_moved(changes, ground) or bool(duplicate_report or foreign_report)), object_report, rebuild_report),
            "navigation_follow": nav_report,
            "navigation_objects": object_report,
            "navigation_rebuild": rebuild_report,
            "edf6_game_qualified": False,
        }
        receipt["navigation_shippable"], receipt["navigation_ship_blocked"] = _navigation_shippable(
            receipt["navigation_state"], bool(srcset["nav"]), _source_nav_shippable(source_dir))
        report = {"status": "PASS", "mode": BUILD_MODE, "files": written,
                  "family_identity": {"status": "PASS", "product_family": fork},
                  "native_fork": receipt, **src_vegetation, **src_weather}
        if cave_generator:
            report["cave_generator"] = cave_generator
        (stage / "BUILD_REPORT.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
        project_path = stage / ".native_fork_project.json"
        project_path.write_text(json.dumps(project, indent=1, ensure_ascii=False), encoding="utf-8")
        manifest = wm.build_workspace_manifest(project_path, stage, authoring=authoring, addon_version="native_fork_v1")
        manifest["producer"] = {"name": "EDF6 Authoring Suite native fork", "addon_version": "native_fork_v1", "frontend": "Godot"}
        (stage / "EDF6_MAP_TOOLS_WORKSPACE.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
        project_path.unlink()
        progress(0.93, "Checking the new files")
        wm.validate_workspace_manifest(stage / "EDF6_MAP_TOOLS_WORKSPACE.json")
        (stage / "NATIVE_FORK_RECEIPT.json").write_text(json.dumps(receipt, indent=1, ensure_ascii=False), encoding="utf-8")
        if output_dir.exists():
            raise ForkError(f"output appeared during build (no-clobber): {output_dir}", stage="writing")
        os.rename(stage, output_dir)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    finally:
        if foreign_work:
            foreign_work.cleanup()
    return {"status": "PASS", "output_dir": str(output_dir), "fork_family": fork, "files": len(written),
            "navigation_note": _navigation_note(receipt) if srcset["nav"] else "",
            "navigation_state": receipt["navigation_state"],
            "navigation_shippable": receipt["navigation_shippable"], "navigation_ship_blocked": receipt["navigation_ship_blocked"],
            "k8_changes": len(changes), "duplicates": len(duplicate_report["added"]) if duplicate_report else 0,
            "foreign_models": {k: foreign_report[k] for k in ("added", "models", "source_families", "files_added")} if foreign_report else None,
            "materials": {k: material_report[k] for k in ("parameters", "textures")} if material_report else None,
            "placements": len(placements), "weather_presets": sorted(srcset["weather"]),
            "field_terrain": ({"fmb_file": fields[0]["fmb_file"], "new_stem": fields[0]["new_stem"],
                               "height_points": sum(f["writer"].get("height_points", f["writer"].get("xyz_points", 0)) for f in fields),
                               "paint_points": sum((f["paint"] or {}).get("paint_points", 0) for f in fields)} if fields else None)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source-dir", type=Path, required=True)
    ap.add_argument("--source-family", required=True)
    ap.add_argument("--fork-family", required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--k8-patch", type=Path)
    ap.add_argument("--duplicates", type=Path, help="NB-3.3 duplicate intents (edf6-native-duplicate-intents-v1)")
    ap.add_argument("--weather", nargs="*", help="weather presets to package (default: all found)")
    ap.add_argument("--reserved-families-file", type=Path, help="text file, one existing EDF6 family per line")
    ap.add_argument("--unsupported-intent", type=Path, action="append", default=[])
    ap.add_argument("--display-name", default="")
    ap.add_argument("--field-heights", type=Path, action="append", help="F2 Field height edit (edf6_native_field_height_points_v1) or 3D cave edit (edf6_native_field_xyz_points_v1)")
    ap.add_argument("--field-paint", type=Path, action="append", help="P3b Field paint edit (edf6_native_field_paint_v1)")
    ap.add_argument("--weather-variant", type=Path)
    ap.add_argument("--rab-edits", type=Path, help="NB-3.4 material parameters and textures (edf6_native_rab_edits_v1)")
    ap.add_argument("--foreign-models", type=Path, help="models of other maps (edf6-native-foreign-intents-v1)")
    ap.add_argument("--mdb-ground-edits", type=Path, help="P3c MDB ground sculpt edits JSON")
    ap.add_argument("--game-dir", type=Path, help="EDF6 folder the models and terrain materials of other maps are read from")
    ap.add_argument("--fmb-tool-root", type=Path, help="folder with the canonical fmb_tool.py/cmpl_tool.py")
    ap.add_argument("--field-fmb-dir", type=Path, help="where the source Field FMB is (default: --source-dir)")
    ap.add_argument("--result-json", type=Path, help="also write the result/refusal JSON here (for the editor)")
    args = ap.parse_args(argv)
    reserved = set()
    last = [""]

    def progress(fraction: float, text: str) -> None:
        last[0] = text
        print(f"[{fraction:.2f}] {text}", file=sys.stderr, flush=True)  # the editor keeps stderr in its tool log
        if args.result_json:  # read by the editor's progress window
            try:
                args.result_json.with_suffix(".stage").write_text(f"{fraction:.2f} {text}", encoding="utf-8")
            except OSError:
                pass

    if args.reserved_families_file:
        reserved = set(args.reserved_families_file.read_text(encoding="utf-8-sig").split())
    try:
        result = build_fork(args.source_dir, args.source_family, args.fork_family, args.output_dir,
                            k8_patch=args.k8_patch, duplicates=args.duplicates, weather=args.weather, reserved_families=reserved,
                            unsupported_intents=args.unsupported_intent, display_name=args.display_name,
                            field_heights=args.field_heights, field_paint=args.field_paint, fmb_tool_root=args.fmb_tool_root,
                            field_fmb_dir=args.field_fmb_dir, rab_edits=args.rab_edits,
                            foreign_models=args.foreign_models, game_dir=args.game_dir,
                           mdb_ground_edits=args.mdb_ground_edits, weather_variant=args.weather_variant, progress=progress)
    except (ForkError, wm.WorkspaceManifestError, OSError, json.JSONDecodeError) as exc:
        result = refusal(exc)
    except Exception as exc:  # noqa: BLE001 - a fault of the tools: said with its step and place, never a silent end
        traceback.print_exc(file=sys.stderr)
        result = failure(exc, last[0])
    text = json.dumps(result, ensure_ascii=False)
    print(text)
    if args.result_json:
        args.result_json.parent.mkdir(parents=True, exist_ok=True)
        args.result_json.write_text(text, encoding="utf-8")
    return 0 if result.get("status") == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
