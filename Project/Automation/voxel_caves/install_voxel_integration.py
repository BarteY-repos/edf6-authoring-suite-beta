#!/usr/bin/env python3
"""Install exact Voxel Tools GDExtension (MIT, Zylann/godot_voxel) and EDF6 cave bridge into a Godot project.

Pure source/binary copy, following the same packaging pattern as terrain3d/install_host_integration.py.
Vendor ZIP is never committed to Git; pass --vendor-zip or place it at vendor/GodotVoxelExtension.zip.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import shutil
import tempfile
from zipfile import BadZipFile, ZipFile

BASE = Path(__file__).resolve().parent
DEFAULT_VENDOR = BASE / "vendor" / "GodotVoxelExtension.zip"
ADDON_SRC = BASE / "edf6_voxel_cave_addon"
EXPECTED_SHA256 = "600737572a5e25541ba6f503e842a3717ba19afafa5474510a6ceff995a1d2d8"
ROOT_PREFIX = "addons/zylann.voxel/"
MAX_FILES = 400
MAX_EXTRACTED_BYTES = 200_000_000
MAX_SINGLE_FILE = 64_000_000


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _no_symlink_parents(root: Path, target: Path) -> None:
    for piece in [root, *list(target.relative_to(root).parents)[::-1]]:
        if piece == Path("."):
            continue
        p = piece if piece == root else root / piece
        if p.is_symlink():
            raise ValueError(f"Refusing to follow symlink: {p}")


def _extract_vendor(vendor_zip: Path, dest_project: Path) -> int:
    if not vendor_zip.is_file():
        raise FileNotFoundError(f"Voxel Tools vendor ZIP not found: {vendor_zip}")
    actual = _sha256(vendor_zip)
    if actual != EXPECTED_SHA256:
        raise ValueError(f"Voxel Tools ZIP SHA-256 mismatch: expected {EXPECTED_SHA256}, got {actual}")

    count = 0
    total_bytes = 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        try:
            with ZipFile(vendor_zip, "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_FILES:
                    raise ValueError(f"Too many files in vendor ZIP: {len(infos)}")
                for info in infos:
                    if info.is_dir():
                        continue
                    norm = info.filename.replace("\\", "/").lstrip("./")
                    if not norm.startswith(ROOT_PREFIX) or ".." in norm.split("/"):
                        continue
                    if info.file_size > MAX_SINGLE_FILE:
                        raise ValueError(f"Oversized file in vendor ZIP: {norm}")
                    total_bytes += info.file_size
                    if total_bytes > MAX_EXTRACTED_BYTES:
                        raise ValueError("Vendor ZIP exceeds extracted byte limit")
                    out_path = tmp_root / norm
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, out_path.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    count += 1
        except BadZipFile as exc:
            raise ValueError(f"Corrupt vendor ZIP: {vendor_zip}") from exc

        src_addon = tmp_root / "addons" / "zylann.voxel"
        dst_addon = dest_project / "addons" / "zylann.voxel"
        _no_symlink_parents(dest_project, dst_addon)
        if dst_addon.exists():
            shutil.rmtree(dst_addon)
        shutil.copytree(src_addon, dst_addon)
    return count


def install(project_dir: Path, vendor_zip: Path = DEFAULT_VENDOR) -> dict:
    project_dir = project_dir.resolve()
    if not (project_dir / "project.godot").is_file():
        raise FileNotFoundError(f"Not a Godot project (missing project.godot): {project_dir}")
    extracted = _extract_vendor(vendor_zip, project_dir)
    dst_bridge = project_dir / "addons" / "edf6_voxel_cave_bridge"
    _no_symlink_parents(project_dir, dst_bridge)
    if dst_bridge.exists():
        shutil.rmtree(dst_bridge)
    shutil.copytree(ADDON_SRC, dst_bridge)
    return {
        "status": "PASS",
        "project_dir": str(project_dir),
        "voxel_files_installed": extracted,
        "bridge_addon": str(dst_bridge),
        "vendor_sha256": EXPECTED_SHA256,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Voxel Tools (MIT) + EDF6 cave bridge into a Godot project.")
    parser.add_argument("project_dir", type=Path, help="Target Godot project directory containing project.godot")
    parser.add_argument("--vendor-zip", type=Path, default=DEFAULT_VENDOR, help="Path to GodotVoxelExtension.zip")
    args = parser.parse_args()
    report = install(args.project_dir, args.vendor_zip)
    print(f"PASS: installed {report['voxel_files_installed']} Voxel Tools files and edf6_voxel_cave_bridge into {report['project_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
