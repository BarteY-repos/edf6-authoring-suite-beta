# EDF6_MAP_STUDIO_PRE_RC_FEATURE_COMPLETION_R2_TEST_MAP_V1
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import time
import zipfile
from pathlib import Path

SCHEMA = "EDF6_MAP_TOOLS_TEST_MAP_SESSION_V1"
MARKER_REL = Path("Mods") / ".edf6_maptools_test_session.json"
SESSION_ROOT_NAME = Path(".edf6_maptools") / "TestSessions"


class TestMapSessionError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _atomic_json(path: Path, payload: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise TestMapSessionError(f"Unreadable test-session JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise TestMapSessionError(f"Test-session JSON root is not an object: {path}")
    return value


def marker_path(game_root: Path) -> Path:
    return Path(game_root).expanduser().resolve() / MARKER_REL


def get_active_session(game_root: Path) -> dict | None:
    marker = marker_path(game_root)
    if not marker.is_file():
        return None
    state = _read_json(marker)
    if state.get("schema") != SCHEMA:
        raise TestMapSessionError(f"Unknown EDF6 Map Tools test-session marker schema: {marker}")
    return state


def _safe_extract(zip_path: Path, dest: Path) -> Path:
    zip_path = Path(zip_path).resolve(); dest = Path(dest).resolve()
    if not zip_path.is_file():
        raise TestMapSessionError(f"Runtime Test Kit ZIP is missing: {zip_path}")
    dest.mkdir(parents=True, exist_ok=True)
    roots = set()
    with zipfile.ZipFile(zip_path, "r") as z:
        bad = z.testzip()
        if bad is not None:
            raise TestMapSessionError(f"Runtime Test Kit ZIP CRC failure: {bad}")
        for info in z.infolist():
            raw = info.filename.replace("\\", "/")
            p = Path(raw)
            if p.is_absolute() or not p.parts or any(x in ("", ".", "..") for x in p.parts):
                raise TestMapSessionError(f"Unsafe Runtime Test Kit ZIP member: {info.filename!r}")
            # Reject symlinks/special files from crafted ZIPs.
            mode = (info.external_attr >> 16) & 0o170000
            if mode not in (0, 0o100000, 0o040000):
                raise TestMapSessionError(f"Unsupported Runtime Test Kit ZIP member type: {info.filename!r}")
            roots.add(p.parts[0])
            target = (dest / p).resolve()
            try:
                target.relative_to(dest)
            except ValueError as exc:
                raise TestMapSessionError(f"Runtime Test Kit ZIP member escapes session root: {info.filename!r}") from exc
        if len(roots) != 1:
            raise TestMapSessionError(f"Runtime Test Kit must contain exactly one package root, found: {sorted(roots)}")
        z.extractall(dest)
    root = dest / next(iter(roots))
    if not (root / "RUNTIME_TEST_KIT_MANIFEST.json").is_file() or not (root / "Tools" / "RuntimeTestKit.py").is_file():
        raise TestMapSessionError("Extracted Runtime Test Kit does not contain the expected manifest/runtime tool")
    return root


def _load_runtime_tool(kit_root: Path):
    script = Path(kit_root) / "Tools" / "RuntimeTestKit.py"
    name = "edf6_maptools_runtime_test_" + hashlib.sha256(str(script).encode("utf-8")).hexdigest()[:16]
    spec = importlib.util.spec_from_file_location(name, script)
    if spec is None or spec.loader is None:
        raise TestMapSessionError(f"Could not load Runtime Test Kit tool: {script}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except BaseException as exc:
        raise TestMapSessionError(f"Could not import Runtime Test Kit tool: {exc}") from exc
    for fn in ("precheck", "install", "status", "restore"):
        if not callable(getattr(module, fn, None)):
            raise TestMapSessionError(f"Runtime Test Kit tool is missing required function: {fn}")
    return module


def _call(module, name: str, game_root: Path) -> None:
    try:
        getattr(module, name)(Path(game_root).resolve())
    except SystemExit as exc:
        code = getattr(exc, "code", 1)
        raise TestMapSessionError(f"Runtime Test Kit {name.upper()} failed (exit {code})") from exc
    except Exception as exc:
        raise TestMapSessionError(f"Runtime Test Kit {name.upper()} failed: {exc}") from exc


def default_session_parent(project_dir: Path) -> Path:
    return Path(project_dir).expanduser().resolve() / SESSION_ROOT_NAME


def activate_runtime_test(zip_path: Path, game_root: Path, project_dir: Path) -> dict:
    zip_path = Path(zip_path).expanduser().resolve()
    game_root = Path(game_root).expanduser().resolve()
    project_dir = Path(project_dir).expanduser().resolve()
    if not game_root.is_dir():
        raise TestMapSessionError(f"EDF6 installation is not a directory: {game_root}")
    existing = get_active_session(game_root)
    if existing is not None:
        raise TestMapSessionError("An EDF6 Map Tools Test Map session is already active. Restore it before starting another test.")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    token = _sha256(zip_path)[:12]
    session_dir = default_session_parent(project_dir) / f"{stamp}_{token}"
    if session_dir.exists():
        raise TestMapSessionError(f"Test Map session directory already exists: {session_dir}")
    kit_root = _safe_extract(zip_path, session_dir)
    tool = _load_runtime_tool(kit_root)
    _call(tool, "precheck", game_root)
    state = {
        "schema": SCHEMA,
        "status": "PREPARED",
        "game_root": str(game_root),
        "project_dir": str(project_dir),
        "runtime_test_zip": str(zip_path),
        "runtime_test_zip_sha256": _sha256(zip_path),
        "session_dir": str(session_dir),
        "kit_root": str(kit_root),
        "activated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    # Write recovery authority before INSTALL. An install routine can fail after
    # partially mutating the game tree, so recovery must never depend on install
    # returning successfully.
    _atomic_json(marker_path(game_root), state)
    _atomic_json(session_dir / "SESSION_ACTIVE.json", state)
    install_attempted = False
    try:
        install_attempted = True
        _call(tool, "install", game_root)
        _call(tool, "status", game_root)
        state["status"] = "ACTIVE"
        _atomic_json(marker_path(game_root), state)
        _atomic_json(session_dir / "SESSION_ACTIVE.json", state)
        return state
    except Exception as primary:
        rollback_error = None
        if install_attempted:
            try:
                _call(tool, "restore", game_root)
            except Exception as exc:
                rollback_error = exc
        marker = marker_path(game_root)
        if rollback_error is None:
            if marker.is_file(): marker.unlink()
            rolled = {**state, "status": "ROLLED_BACK", "error": repr(primary), "restored_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            try:
                _atomic_json(session_dir / "SESSION_RESULT.json", rolled)
                active_note=session_dir / "SESSION_ACTIVE.json"
                if active_note.is_file(): active_note.unlink()
            except Exception: pass
            raise TestMapSessionError(f"Test Map activation failed and was rolled back safely: {primary}") from primary
        recovery = {**state, "status": "RECOVERY_REQUIRED", "activation_error": repr(primary), "rollback_error": repr(rollback_error)}
        try:
            _atomic_json(marker, recovery)
            _atomic_json(session_dir / "SESSION_ACTIVE.json", recovery)
        except Exception: pass
        raise TestMapSessionError(
            f"Test Map activation failed after installation began and automatic restore also failed. "
            f"Recovery marker retained at {marker}. activation={primary}; restore={rollback_error}"
        ) from rollback_error


def check_runtime_test(game_root: Path) -> dict:
    game_root = Path(game_root).expanduser().resolve()
    state = get_active_session(game_root)
    if state is None:
        return {"schema": SCHEMA, "status": "INACTIVE", "game_root": str(game_root)}
    kit_root = Path(str(state.get("kit_root") or "")).expanduser().resolve()
    if not kit_root.is_dir():
        raise TestMapSessionError(f"Active Test Map session points to a missing kit directory: {kit_root}")
    tool = _load_runtime_tool(kit_root)
    _call(tool, "status", game_root)
    return {**state, "status": "ACTIVE_PASS"}


def restore_runtime_test(game_root: Path) -> dict:
    game_root = Path(game_root).expanduser().resolve()
    marker = marker_path(game_root)
    state = get_active_session(game_root)
    if state is None:
        return {"schema": SCHEMA, "status": "INACTIVE", "game_root": str(game_root)}
    if Path(str(state.get("game_root") or "")).resolve() != game_root:
        raise TestMapSessionError("Test Map recovery marker belongs to a different EDF6 installation")
    kit_root = Path(str(state.get("kit_root") or "")).expanduser().resolve()
    if not kit_root.is_dir():
        raise TestMapSessionError(f"Active Test Map session kit is missing; refusing untracked restore: {kit_root}")
    tool = _load_runtime_tool(kit_root)
    # STATUS is diagnostic, not a prerequisite for recovery. A missing/corrupted
    # candidate is exactly when the user most needs Restore to remain available.
    status_warning = None
    try:
        _call(tool, "status", game_root)
    except Exception as exc:
        status_warning = repr(exc)
    try:
        _call(tool, "restore", game_root)
    except Exception as exc:
        failed = {**state, "status": "RECOVERY_REQUIRED", "restore_error": repr(exc), "pre_restore_status_warning": status_warning}
        try:
            _atomic_json(marker, failed)
            _atomic_json(Path(str(state.get("session_dir") or kit_root.parent)) / "SESSION_ACTIVE.json", failed)
        except Exception: pass
        raise TestMapSessionError(f"Test Map restore failed; recovery marker retained at {marker}: {exc}") from exc
    if marker.is_file():
        marker.unlink()
    done = {**state, "status": "RESTORED_PASS", "restored_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if status_warning is not None:
        done["pre_restore_status_warning"] = status_warning
    try:
        _atomic_json(Path(str(state.get("session_dir") or kit_root.parent)) / "SESSION_RESULT.json", done)
        active_note = Path(str(state.get("session_dir") or kit_root.parent)) / "SESSION_ACTIVE.json"
        if active_note.is_file(): active_note.unlink()
    except Exception:
        pass
    return done


def find_edf6_executable(game_root: Path, override: str = "") -> Path:
    game_root = Path(game_root).expanduser().resolve()
    if override:
        p = Path(override).expanduser()
        if not p.is_absolute(): p = game_root / p
        p = p.resolve()
        if not p.is_file() or p.suffix.casefold() != ".exe":
            raise TestMapSessionError(f"EDF6 executable override is not a valid .exe: {p}")
        return p
    direct = [p for p in game_root.iterdir() if p.is_file() and p.name.casefold() == "edf6.exe"] if game_root.is_dir() else []
    if len(direct) == 1:
        return direct[0].resolve()
    if len(direct) > 1:
        raise TestMapSessionError("Multiple EDF6.exe candidates were found; configure EDF6 Executable Override explicitly")
    raise TestMapSessionError("EDF6.exe was not found at the configured EDF6 installation root; set EDF6 Executable Override explicitly")
