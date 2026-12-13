"""Assemble a self-contained Windows release of the EDF6 Authoring Suite.

The result is one folder (and a .zip of it) that runs on a PC with nothing
installed but a GPU driver:

    EDF6AuthoringSuite.exe            the editor (Godot 4.7.2 + edf6_mission_studio)
    EDF6AuthoringSuite.console.exe    the same with a console window, for logs
    python/                           CPython 3.12 + numpy, used only by the editor
    tools/Project/...                 the native map tools, in the repository layout they expect
    addons/zylann.voxel/              Voxel Tools (MIT), Windows binaries, to copy into a project
    ModPlatform/                      EDF6 Mod Platform (MIT): the Stage Test bridge the editor uses by
                                      default, and game_files/ (the runtime the user copies into the game)
    Guide/                            the user guide, start with 00_README.md
    README.txt, LICENSE.txt, THIRD_PARTY_NOTICES.txt, LICENSES/

The editor finds python/ and tools/ next to its exe (register_types.cpp,
_edf6_bind_bundled_tools), so no environment variable or launcher is needed.

Nothing is downloaded: every input is a local folder, given on the command line or in
release_paths.local.json next to this file. Run with the Python you build with:

    python Project/Automation/release/build_release.py --out <folder>
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]  # .../edf6_authoring_suite_integration

INPUTS = {
    "godot_bin": "folder with the built editor (Godot's bin folder)",
    "godot_src": "Godot 4.7.2-stable source (its licenses)",
    "python_home": "CPython 3.12 for Windows",
    "numpy_dir": "folder with numpy, numpy.libs and numpy-*.dist-info",
    "voxel_addon": "the zylann.voxel add-on",
    "mod_platform_repo": "EDF6-Mod-Platform checkout with OUTPUT_MOD_PLATFORM built",
    "mod_platform_bridge": "folder with AUTHORING_TEST_BRIDGE.* and internal/ (ModPlatform of a release)",
}
LOCAL_PATHS = HERE / "release_paths.local.json"  # the same keys, so that they need not be typed; not in Git
GUIDE = next((g for g in ("docs/user_guide", "Guide") if (REPO / g).is_dir()), "Guide")
MODULE = "Project/Source/Mission/MISSION_STUDIO_CANDIDATE/overlay/modules/edf6_mission_studio/"


def suite_version() -> str:
    """"Beta 0.8", as the editor shows it."""
    return re.search(r'EDF6_SUITE_VERSION "([^"]+)"', (REPO / MODULE / "core/edf6_version.h").read_text(encoding="utf-8"))[1]


EXE_NAME = "EDF6AuthoringSuite"

# Parts of the standard library the tools never use (GUI, tests, installers).
STDLIB_SKIP = {
    "test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "venv",
    "site-packages", "__pycache__", "pydoc_data",
}
DLLS_SKIP_PREFIX = ("tcl", "tk", "_tkinter")

# Folders of the repository the native tools import from (see the sys.path
# inserts in knowledge_integration/*.py: REPO / "Project" / ...).
TOOL_TREES = [
    "Project/Automation/knowledge_integration",
    "Project/Automation/voxel_caves",
    "Project/Source/Backend",
]
TREE_SKIP = {"__pycache__", ".pytest_cache", ".git"}

# Only files known to Git are shipped: a git-ignored file is local for a reason (for example
# clean_p7_profile, "not cleared for redistribution"). The exceptions are named here one by one.
LOCAL_TOOLS = (  # the owner's own FMB/CMPL codec, needed by every terrain edit
    "Project/Automation/knowledge_integration/fmb_tools/cmpl_tool.py",
    "Project/Automation/knowledge_integration/fmb_tools/fmb_tool.py",
)
# New Map, New Cave, Own Tree and Map Source builds start from this 85 KB scaffold. The owner cleared
# it for releases on 2026-12-13. The textures and models of the same folder (RAB/*.bin) stay out.
_SCAFFOLD = "Project/Source/Backend/edf6_map_tools/Backend/Backends/clean_p7_profile/Profile/"
SCAFFOLD = tuple(_SCAFFOLD + f for f in ("PROFILE_LOCK.json", "Map/mapb.bin", "Map/mapo.bin",
                                         "Collision/floatingislands01.mad", "RAB/rab_profile.json"))
TOOL_SUFFIXES = (".py", ".json")
# Tests, research notes and samples: the editor never runs or reads them.
TOOL_SKIP_DIRS = {"tests", "docs", "devfixtures", "examples", "research", "_recovery", "fixtures",
                  "native_reuse_v2_research", "nat14_field_vertex_action", "nat14j_stock_godot",
                  "nat093b_custom_godot", "nat14k_custom_godot", "nat14n_custom_godot"}
TOOL_SKIP_NAME = re.compile(r"test_(?!map_session\.py$).*|.*_harness\.py|FREEZE_MANIFEST_.*|MANIFEST.*\.json|"
                            r"fine_compat_.*\.json|PRODUCT_AUTHORITY\.json|.*_VERIFICATION_.*\.json|k6_.*|nat142k_.*")
TOOL_KEEP = {  # read (and checked by SHA-256) by authoring_suite_terrain3d_fmep_mass_candidate.py
    "Project/Source/Backend/edf6_map_tools/Research/FMEP_MASS_CORNER_ORDER_NATIVE_CONTINUITY_AUDIT_2026-09-13.json",
}


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), "-c", "core.quotepath=off", *args],
                          capture_output=True, text=True, encoding="utf-8", check=True).stdout


def tool_files() -> list[str]:
    """Repository paths of the files that go into tools/."""
    out = [*LOCAL_TOOLS, *SCAFFOLD]
    for rel in _git("ls-files", "--", *TOOL_TREES).splitlines():
        folders, name = rel.lower().split("/")[:-1], rel.rsplit("/", 1)[-1]
        if rel in TOOL_KEEP or (name.endswith(TOOL_SUFFIXES) and not TOOL_SKIP_DIRS.intersection(folders)
                                and not TOOL_SKIP_NAME.fullmatch(name)):
            out.append(rel)
    return sorted(set(out))


def _check_committed() -> None:
    """RELEASE.json names a commit, so what is shipped has to be that commit."""
    dirty = _git("status", "--porcelain", "--", "Project", GUIDE, "LICENSE").strip()
    if dirty:
        raise SystemExit("commit these first, the release names one commit:\n" + dirty)


def _copytree(src: Path, dst: Path, skip_dirs=TREE_SKIP, skip_file=lambda p: False) -> int:
    count = 0
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        rel = Path(root).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for name in files:
            p = Path(root) / name
            if p.suffix in (".pyc", ".pyo") or skip_file(p):
                continue
            shutil.copy2(p, dst / rel / name)
            count += 1
    return count


def _copy_python(home: Path, numpy_dir: Path, dst: Path) -> None:
    dst.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe", "python3.dll", "python312.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        if (home / name).exists():
            shutil.copy2(home / name, dst / name)
    _copytree(home / "DLLs", dst / "DLLs", skip_file=lambda p: p.name.lower().startswith(DLLS_SKIP_PREFIX))
    _copytree(home / "Lib", dst / "Lib", skip_dirs=TREE_SKIP | STDLIB_SKIP)
    site = dst / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    numpy_found = False
    for entry in numpy_dir.iterdir():
        if entry.name == "numpy" or entry.name == "numpy.libs" or (entry.name.startswith("numpy-") and entry.name.endswith(".dist-info")):
            if entry.is_dir():
                _copytree(entry, site / entry.name)
            numpy_found = numpy_found or entry.name == "numpy"
    if not numpy_found:
        raise SystemExit(f"numpy not found in {numpy_dir}")


def _check_python(py: Path) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1")
    out = subprocess.run([str(py), "-B", "-c", "import sys, numpy; print(sys.version.split()[0], numpy.__version__, sys.prefix)"],
                         capture_output=True, text=True, env=env, timeout=120)
    if out.returncode != 0:
        raise SystemExit("bundled Python does not start or has no numpy:\n" + out.stderr)
    return out.stdout.strip()


BRIDGE_FILES = ("AUTHORING_TEST_BRIDGE.cmd", "internal/AUTHORING_TEST_BRIDGE.ps1", "AUTHORING_TEST_BRIDGE_CONTRACT.json")
KNOWN_BRIDGE_DRIFT = ("28fd986781f9d8f04978d356abc0acf6d0f92989bd5f87f78ee34d4bf20cbf2d",  # contract
                      "331e477c15c778974961c7819927a132025b0f489633ddefe1a009369e6adf71",  # cmd
                      "842fa3de0b401b3db279e6bcc0ca8636828c1138ae9e90fd7f5258ada3754e19")  # ps1
RUNTIME_FILES = ("winmm.dll", "Mods/Plugins/Patcher.dll", "Mods/.edf6ml/EDF6MLCore.dll")

MOD_PLATFORM_README = """EDF6 Mod Platform (MIT License, see LICENSE and NOTICE)
=======================================================

Stage Test in the editor needs the Mod Platform runtime inside the game.
Install it once, with the game closed:

  1. If a Stage Test is still open in the editor, choose Finish Test first.
  2. If you already use Mod Platform, copy these three files somewhere safe:
     winmm.dll, Mods\\.edf6ml\\EDF6MLCore.dll, Mods\\Plugins\\Patcher.dll.
  3. Copy the CONTENTS of game_files into the EARTH DEFENSE FORCE 6 folder
     (winmm.dll next to EDF6.exe, and the Mods folder with .edf6ml and Plugins).

Do not delete Mods\\.edf6ml\\state: it holds the mode slots of your mods, and
your mission progress belongs to those slots. To go back, copy the three old
files over the new ones. To remove Mod Platform, delete the three files.

This version also shows per-language mission titles/descriptions and mission
thumbnails (DXT1, 440 x 220) from a Bundle.

The other files here (AUTHORING_TEST_BRIDGE.*, internal) are the Stage Test
bridge. The editor uses this folder automatically; another Mod Platform
folder can be chosen in EDF6 > Shared Folders.

Runtime built from commit {commit}.
"""


def _mod_platform(out: Path, repo: Path, bridge: Path) -> str:
    dst = out / "ModPlatform"
    contract = json.loads((bridge / "AUTHORING_TEST_BRIDGE_CONTRACT.json").read_text(encoding="utf-8"))
    for rel in BRIDGE_FILES:
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bridge / rel, dst / rel)
    sha = {rel: hashlib.sha256((dst / rel).read_bytes()).hexdigest() for rel in BRIDGE_FILES}
    # The editor accepts exactly one known metadata drift (HF5.48 Beta1: the contract names the
    # pre-final PS1 SHA); see _validate_mod_platform_bridge. Anything else must match the contract.
    known_drift = (sha[BRIDGE_FILES[2]], sha[BRIDGE_FILES[0]], sha[BRIDGE_FILES[1]]) == KNOWN_BRIDGE_DRIFT
    if sha[BRIDGE_FILES[0]] != contract["cmd_sha256"] or (sha[BRIDGE_FILES[1]] != contract["ps1_sha256"] and not known_drift):
        raise SystemExit("Mod Platform bridge does not match its contract SHA-256")
    for rel in RUNTIME_FILES:
        src = repo / "OUTPUT_MOD_PLATFORM" / rel
        if not src.is_file():
            raise SystemExit(f"Mod Platform runtime missing (build it first): {src}")
        (dst / "game_files" / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst / "game_files" / rel)
    shutil.copy2(repo / "LICENSE", dst / "LICENSE")
    shutil.copy2(repo / "NOTICE", dst / "NOTICE")
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    (dst / "README.txt").write_text(MOD_PLATFORM_README.format(commit=commit or "unknown"), encoding="utf-8")
    return commit


def _notices(out: Path, godot_src: Path, python_home: Path, numpy_dir: Path, voxel: Path) -> None:
    shutil.copy2(REPO / "LICENSE", out / "LICENSE.txt")
    lic = out / "LICENSES"
    lic.mkdir()
    shutil.copy2(godot_src / "LICENSE.txt", lic / "Godot_LICENSE.txt")
    shutil.copy2(godot_src / "COPYRIGHT.txt", lic / "Godot_COPYRIGHT_third_party.txt")
    shutil.copy2(python_home / "LICENSE.txt", lic / "Python_LICENSE.txt")
    for dist in numpy_dir.glob("numpy-*.dist-info"):
        for f in (dist / "licenses").rglob("*"):
            if f.is_file():
                shutil.copy2(f, lic / ("numpy_" + "_".join(f.relative_to(dist / "licenses").parts)))
    if (voxel / "LICENSE.md").exists():
        shutil.copy2(voxel / "LICENSE.md", lic / "VoxelTools_LICENSE.md")
    (out / "THIRD_PARTY_NOTICES.txt").write_text(NOTICES, encoding="utf-8")


NOTICES = (
    "EDF6 Authoring Suite is released under the MIT License (LICENSE.txt).\n"
    "It includes the following third-party software, each under its own license.\n"
    "Full license texts are in the LICENSES folder.\n\n"
    "- Godot Engine 4.7.2 (MIT License), Copyright (c) 2014-present Godot Engine contributors,\n"
    "  (c) 2007-2014 Juan Linietsky, Ariel Manzur. Its bundled third-party components are listed in\n"
    "  LICENSES/Godot_COPYRIGHT_third_party.txt.\n"
    "- Python 3.12 (Python Software Foundation License), LICENSES/Python_LICENSE.txt.\n"
    "- NumPy (BSD 3-Clause License) and the libraries it bundles (OpenBLAS and others),\n"
    "  LICENSES/numpy_*.\n"
    "- Voxel Tools for Godot by Marc Gilleron (MIT License), LICENSES/VoxelTools_LICENSE.md.\n"
    "- EDF6 Mod Platform (MIT License), ModPlatform/LICENSE; it contains a small part of\n"
    "  AUK233/EDF6ModPlugin (MIT License), ModPlatform/NOTICE.\n\n"
    "Credits: the CMPL decompression in tools (cmpl_tool.py) follows BlueAmulet's published work on\n"
    "the format. The preview of terrain and lighting was checked against Ktaro's EDFModelUtility (MIT\n"
    "License). Community research by Ktaro and hajisensai helped to understand the game's formats.\n"
    "Thanks also to KittopiaCreator, FevGrave, SwordStrike, Novae, and everyone most likely forgotten here.\n\n"
    "EARTH DEFENSE FORCE 6 is a trademark of its owners. This is an unofficial fan\n"
    "project. It contains no models, textures, sounds or missions of the game: it reads the user's own\n"
    "installation. New maps start from a small empty map scaffold (about 85 KB) in tools.\n")


README = r"""EDF6 Authoring Suite {version}
==============================

Start: EDF6AuthoringSuite.exe. Nothing has to be installed; Python and the
map tools it uses are in this folder (python, tools).

Before the first start
- Unpack the WHOLE zip first (right click > Extract All). Started from inside
  the zip, the editor finds no tools and Edit Map / New Map fail.
- Windows may show "Windows protected your PC": the editor is not signed.
  Click "More info" > "Run anyway".
- Needs Windows 10/11 64-bit and a graphics card with Vulkan (any GPU and
  driver from the last ~6 years). Up to about 1 GB free disk for each game
  map you open (its files are kept in your Projects folder) and about as much
  again for each copy of it you build.

User guide: Guide\00_README.md (any text editor or Markdown viewer).

First start
1. Start window > Set Shared Folders...: choose the folder of your
   EARTH DEFENSE FORCE 6 installation (only read, never changed) and,
   if you like, a Projects folder. These are shared by every project and
   can be changed later in EDF6 > Shared Folders...
2. Create a new project (or open one).
3. Each project writes its builds and bundles to its own output folder,
   <project>\output, set automatically (EDF6 > Project Output Folder...).

The interface is in English. Another language: Editor > Editor Settings >
Interface > Editor > Localization (the EDF6 tools stay in English).

Keep the whole folder together; the editor finds python and tools next to
its exe. Do not put it under Program Files (it must be writable only for
the tools' temporary files, which go to your user temp folder).

Logs: EDF6 > Open Tool Log. EDF6AuthoringSuite.console.exe shows the
editor log in a console window.

Stage Test (play a Bundle in the game): once, with the game closed, copy
the contents of ModPlatform\game_files into the game folder (see
ModPlatform\README.txt). The editor uses the ModPlatform folder by itself.

Voxel Tools (addons/zylann.voxel): the Voxel Tools add-on for Godot (MIT),
Windows binaries. Copy the zylann.voxel folder into the "addons" folder of
a project to use its voxel nodes there. The EDF6 tools do not need it.

License: MIT (LICENSE.txt). Third-party software: THIRD_PARTY_NOTICES.txt,
LICENSES. Unofficial fan project, not made or endorsed by the makers of the game.
"""


def without_author_notes(page: str) -> str:
    return re.sub(r"\r?\n[ >]*<!-- VERIFY:.*?-->", "", page)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="parent folder of the release folder")
    local = json.loads(LOCAL_PATHS.read_text(encoding="utf-8")) if LOCAL_PATHS.is_file() else {}
    for key, text in INPUTS.items():
        ap.add_argument("--" + key.replace("_", "-"), type=Path, default=local.get(key), required=key not in local, help=text)
    ap.add_argument("--no-zip", action="store_true")
    args = ap.parse_args()

    version = suite_version()
    name = "EDF6_Authoring_Suite_" + version.replace(" ", "_")
    out = args.out / name
    if out.exists():
        raise SystemExit(f"{out} exists; remove it first")
    for key in INPUTS:
        if not getattr(args, key).exists():
            raise SystemExit(f"--{key.replace('_', '-')} not found: {getattr(args, key)}")

    _check_committed()

    out.mkdir(parents=True)
    exe = args.godot_bin / "godot.windows.editor.x86_64.exe"
    con = args.godot_bin / "godot.windows.editor.x86_64.console.exe"
    shutil.copy2(exe, out / f"{EXE_NAME}.exe")
    if con.exists():
        shutil.copy2(con, out / f"{EXE_NAME}.console.exe")  # it starts <name>.exe next to it

    print("python ...", flush=True)
    _copy_python(args.python_home, args.numpy_dir, out / "python")
    print("  " + _check_python(out / "python" / "python.exe"))

    print("tools ...", flush=True)
    files = tool_files()
    for rel in files:
        (out / "tools" / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, out / "tools" / rel)
    print(f"  {len(files)} files")

    print("Voxel Tools ...", flush=True)
    vox = out / "addons" / "zylann.voxel"
    _copytree(args.voxel_addon, vox,
              skip_file=lambda p: p.parent.name == "bin" and "windows" not in p.name)
    for leftover in (vox / "bin").glob("*.a"):
        leftover.unlink()

    print("Mod Platform ...", flush=True)
    mp_commit = _mod_platform(out, args.mod_platform_repo, args.mod_platform_bridge)
    _notices(out, args.godot_src, args.python_home, args.numpy_dir, args.voxel_addon)
    for rel in _git("ls-files", "--", GUIDE).splitlines():
        dst = out / "Guide" / Path(rel).relative_to(GUIDE)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dst)
    for page in (out / "Guide").glob("*.md"):  # notes for the authors of the guide
        page.write_text(without_author_notes(page.read_text(encoding="utf-8")), encoding="utf-8")
    (out / "README.txt").write_text(README.format(version=version), encoding="utf-8")

    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    manifest = {"name": name, "version": version, "commit": commit, "mod_platform_commit": mp_commit,
                "built": _dt.datetime.now().isoformat(timespec="seconds"),
                "editor_sha256": hashlib.sha256((out / f"{EXE_NAME}.exe").read_bytes()).hexdigest()}
    (out / "RELEASE.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")

    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"folder: {out} ({size / 2**20:.0f} MiB)")
    if not args.no_zip:
        zpath = args.out / f"{name}.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for p in sorted(out.rglob("*")):
                if p.is_file():
                    z.write(p, Path(name) / p.relative_to(out))
        print(f"zip: {zpath} ({zpath.stat().st_size / 2**20:.0f} MiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
