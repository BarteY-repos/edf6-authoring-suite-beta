# Building the editor

The editor is Godot 4.7.2 with one extra C++ module. The map and mission tools it starts are Python scripts. You need neither to use the editor: the zip in Releases has everything.

## What is where

| Folder | What it is |
|---|---|
| `Project/Source/Mission/MISSION_STUDIO_CANDIDATE/overlay/modules/edf6_mission_studio` | The C++ module: windows, 3D preview, mission compiler, game file readers |
| `Project/Source/Mission/MISSION_STUDIO_CANDIDATE/APPLY_TO_GODOT_4_7_2.py` | Copies the module into a Godot source folder and patches three of Godot's editor files |
| `Project/Source/Mission/MISSION_STUDIO_CANDIDATE/addons/edf6_shader_preview` | The preview shaders as a Godot add-on |
| `Project/Automation/knowledge_integration`, `Project/Automation/voxel_caves` | Map tools: new maps, terrain, caves, vegetation, NAV, map copies |
| `Project/Source/Backend` | Map compiler and converters |
| `Project/Automation/release/build_release.py` | Puts the release folder and zip together |

## Build the editor (Windows)

You need Git, Python 3.12, SCons (`pip install scons`) and Visual Studio 2022 with **Desktop development with C++**. Use a short path, Godot has long file names.

```powershell
git clone --depth 1 --branch 4.7.2-stable https://github.com/godotengine/godot.git C:\src\godot
python Project\Source\Mission\MISSION_STUDIO_CANDIDATE\APPLY_TO_GODOT_4_7_2.py C:\src\godot
cd C:\src\godot
python -m SCons platform=windows target=editor accesskit=no d3d12=no -j8
```

After a change in the module, run the second command again with `--force`, then SCons.

## Run your build

1. Unpack a release zip.
2. Replace its `EDF6AuthoringSuite.exe` with `bin\godot.windows.editor.x86_64.exe` and its `EDF6AuthoringSuite.console.exe` with `bin\godot.windows.editor.x86_64.console.exe`.
3. Changed a Python tool? Copy it over the same path in the `tools` folder.

The editor looks for `python` and `tools` next to its exe. To use this checkout instead, set `EDF6_AUTHORING_SUITE_NATIVE_TOOLS` to `Project\Automation\knowledge_integration` and `EDF6_AUTHORING_SUITE_BACKEND` to `Project\Source\Backend` (full paths).

## Files that are only in the zip

Two tool scripts (`fmb_tools`) and five small files of an empty map scaffold (`clean_p7_profile`) are not in this repository. New maps, own trees and every terrain edit need them. Copy `tools\Project` of a release over the `Project` folder here.

## Make a release

`python Project\Automation\release\build_release.py --out <folder>` lists the inputs it needs. The version comes from `core/edf6_version.h` of the module.
