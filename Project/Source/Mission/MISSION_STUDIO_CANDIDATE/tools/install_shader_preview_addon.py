#!/usr/bin/env python3
"""Opt-in installer for the EDF6 shader preview Godot addon.

Copies only addons/edf6_shader_preview into an explicitly supplied Godot project.
With --enable, updates that project's [editor_plugins] enabled list atomically.
"""
from __future__ import annotations
import argparse
from pathlib import Path
import re
import shutil
import sys
import uuid

SOURCE = Path(__file__).resolve().parent.parent / "addons" / "edf6_shader_preview"
PLUGIN_PATH = "res://addons/edf6_shader_preview/plugin.cfg"


def _updated_project_text(text: str) -> str:
    """Add the plugin path while preserving other enabled editor plugins."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    sections = [i for i, line in enumerate(lines) if line.strip().startswith("[") and line.strip().endswith("]")]
    starts = [i for i in sections if lines[i].strip() == "[editor_plugins]"]
    if len(starts) > 1:
        raise ValueError("project.godot has multiple [editor_plugins] sections; refusing ambiguous edit")
    if not starts:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(["[editor_plugins]", f'enabled=PackedStringArray("{PLUGIN_PATH}")'])
        return newline.join(lines) + (newline if text.endswith(("\n", "\r")) else "")

    start = starts[0]
    end = next((i for i in sections if i > start), len(lines))
    enabled_lines = [i for i in range(start + 1, end) if re.match(r"^\s*enabled\s*=", lines[i])]
    if len(enabled_lines) > 1:
        raise ValueError("[editor_plugins] has multiple enabled keys; refusing ambiguous edit")
    if not enabled_lines:
        lines.insert(start + 1, f'enabled=PackedStringArray("{PLUGIN_PATH}")')
        return newline.join(lines) + (newline if text.endswith(("\n", "\r")) else "")

    index = enabled_lines[0]
    match = re.fullmatch(r'\s*enabled\s*=\s*PackedStringArray\((.*)\)(\s*(?:#.*)?)', lines[index])
    if not match:
        raise ValueError("[editor_plugins] enabled must be a single-line PackedStringArray; refusing to rewrite custom syntax")
    values_text = match.group(1)
    values = re.findall(r'"((?:[^"\\]|\\.)*)"', values_text)
    residue = re.sub(r'"(?:[^"\\]|\\.)*"', "", values_text)
    if re.sub(r"[\s,]", "", residue):
        raise ValueError("[editor_plugins] enabled contains an unsupported value; refusing to rewrite it")
    if PLUGIN_PATH not in values:
        values.append(PLUGIN_PATH)
    lines[index] = "enabled=PackedStringArray(" + ", ".join('"' + value + '"' for value in values) + ")" + match.group(2)
    return newline.join(lines) + (newline if text.endswith(("\n", "\r")) else "")


def _is_link_or_junction(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _assert_child(root: Path, path: Path, label: str, expected_parent: Path) -> None:
    """Reject links/junctions and anything outside the selected project tree."""
    if _is_link_or_junction(path):
        raise ValueError(f"{label} must not be a symlink or junction: {path}")
    resolved_root = root.resolve(strict=True)
    resolved_parent = expected_parent.resolve(strict=True)
    if resolved_parent != resolved_root and resolved_root not in resolved_parent.parents:
        raise ValueError(f"{label} parent escapes the selected project: {path}")
    if path.parent.resolve(strict=True) != resolved_parent:
        raise ValueError(f"{label} is not a direct child of its expected project directory: {path}")
    if path.exists():
        resolved = path.resolve(strict=True)
        if resolved.parent != resolved_parent:
            raise ValueError(f"{label} escapes the selected project: {path}")


def _unique_sibling(path: Path, label: str) -> Path:
    # Keep sibling paths short: the candidate path can sit under a deep Work
    # directory, and copying nested addon files through a long staging basename
    # can exceed legacy Windows path handling even when the final path fits.
    # Callers create exclusively (mkdir/xb/x) and fail closed on any collision.
    return path.with_name(f".edf6sp-{label}-{uuid.uuid4().hex[:12]}")


def _unique_addon_sibling(path: Path, label: str) -> Path:
    """Use a stage/backup name shorter than the final addon directory.

    A final shader path fitting Windows' legacy 259-character limit must also
    fit while staged or backed up.  The generic sibling name is longer than
    ``edf6_shader_preview`` and previously failed at staging length 260.
    """
    prefix = {"install": ".e6i-", "backup": ".e6b-"}[label]
    candidate = path.with_name(prefix + uuid.uuid4().hex[:12])
    if len(candidate.name) > len(path.name):
        raise ValueError("Addon staging/backup path cannot exceed final addon path length")
    return candidate


def _write_atomic(root: Path, path: Path, text: str) -> Path:
    _assert_child(root, path, "project.godot", root)
    backup = _unique_sibling(path, "backup")
    temp = _unique_sibling(path, "tmp")
    _assert_child(root, backup, "project settings backup", root)
    _assert_child(root, temp, "project settings staging file", root)
    backup_created = False
    temp_created = False
    try:
        with backup.open("xb") as backup_stream:
            backup_created = True
            with path.open("rb") as source_stream:
                shutil.copyfileobj(source_stream, backup_stream)
        shutil.copystat(path, backup)
        with temp.open("x", encoding="utf-8", newline="") as stream:
            temp_created = True
            stream.write(text)
        _assert_child(root, path, "project.godot", root)
        temp.replace(path)
    except Exception:
        if temp_created and temp.exists() and not _is_link_or_junction(temp):
            temp.unlink()
        if backup_created and backup.exists() and not _is_link_or_junction(backup):
            backup.unlink()
        raise
    return backup


def install(target: Path, *, enable: bool = False, overwrite: bool = False) -> None:
    root = target.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Project root must be an existing directory.")
    project_file = root / "project.godot"
    _assert_child(root, project_file, "project.godot", root)
    if not project_file.is_file():
        raise ValueError("project.godot not found. Pass the real Godot project directory.")
    if not SOURCE.is_dir():
        raise ValueError(f"Bundled addon missing: {SOURCE}")

    project_update = None
    if enable:
        original_project_text = project_file.read_text(encoding="utf-8")
        project_update = _updated_project_text(original_project_text)

    addons_dir = root / "addons"
    _assert_child(root, addons_dir, "addons directory", root)
    if addons_dir.exists() and not addons_dir.is_dir():
        raise ValueError(f"addons path is not a directory: {addons_dir}")
    dst = addons_dir / "edf6_shader_preview"
    if addons_dir.exists():
        _assert_child(root, dst, "shader addon", addons_dir)
    if dst.exists() and not overwrite:
        raise FileExistsError(f"{dst} already exists. Pass --overwrite only after reviewing the current addon.")
    addons_dir_created = False
    if not addons_dir.exists():
        addons_dir.mkdir()
        addons_dir_created = True
    _assert_child(root, addons_dir, "addons directory", root)
    staged = _unique_addon_sibling(dst, "install")
    addon_backup = None
    stage_owned = False
    original_moved = False
    new_installed = False
    try:
        _assert_child(root, staged, "addon staging directory", addons_dir)
        # Create the uniquely named stage ourselves so a partial copy is known to
        # be ours and safe to remove if copytree raises midway through.
        staged.mkdir()
        stage_owned = True
        shutil.copytree(SOURCE, staged, dirs_exist_ok=True)
        _assert_child(root, staged, "addon staging directory", addons_dir)
        if dst.exists():
            _assert_child(root, dst, "existing shader addon", addons_dir)
            addon_backup = _unique_addon_sibling(dst, "backup")
            _assert_child(root, addon_backup, "existing addon backup", addons_dir)
            if addon_backup.exists():
                raise FileExistsError(addon_backup)
            try:
                dst.rename(addon_backup)
            finally:
                original_moved = not dst.exists() and addon_backup.exists()
        try:
            staged.rename(dst)
        finally:
            new_installed = not staged.exists() and dst.exists()
        if project_update is not None and project_update != original_project_text:
            project_backup = _write_atomic(root, project_file, project_update)
    except Exception:
        if stage_owned and staged.exists():
            _assert_child(root, staged, "owned addon staging directory", addons_dir)
            shutil.rmtree(staged)
        if new_installed and dst.exists():
            _assert_child(root, dst, "newly installed shader addon", addons_dir)
            shutil.rmtree(dst)
        if original_moved and addon_backup is not None and addon_backup.exists():
            _assert_child(root, addon_backup, "existing addon backup", addons_dir)
            _assert_child(root, dst, "restore destination", addons_dir)
            if dst.exists():
                raise RuntimeError(f"Cannot restore prior addon because destination is occupied: {dst}")
            addon_backup.rename(dst)
        if addons_dir_created and addons_dir.exists():
            _assert_child(root, addons_dir, "owned empty addons directory", root)
            if not any(addons_dir.iterdir()):
                addons_dir.rmdir()
        raise

    if enable and project_update != original_project_text:
        print("Backed up project settings to:", project_backup)
    print("Installed shader preview addon:", dst)
    if enable:
        print("Enabled EDF6 Shader Preview in the project's [editor_plugins] list.")
    else:
        print("Enable EDF6 Shader Preview in Project Settings > Plugins, or rerun with --enable.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True, help="Godot project root containing project.godot")
    parser.add_argument("--enable", action="store_true", help="also enable the plugin in project.godot")
    parser.add_argument("--overwrite", action="store_true", help="back up and replace an existing addon after review")
    args = parser.parse_args()
    try:
        install(args.project, enable=args.enable, overwrite=args.overwrite)
    except (OSError, ValueError) as exc:
        print("INSTALL FAILED:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
