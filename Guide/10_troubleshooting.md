# 10. Troubleshooting

Find your symptom below to see what caused it and how to fix it.

---

## Editor startup and folders

### `Edit Map` or `New Map...` fails immediately (`tools` or `python` missing)
- **Cause**: You launched `EDF6AuthoringSuite.exe` directly from inside the `.zip` archive, moved the `.exe` out of its folder, or placed the editor inside `Program Files`.
- **What to do**: Extract the **entire** `.zip` archive into a normal writable folder (for example, `D:\EDF\Editor`), keeping `python`, `tools`, and `ModPlatform` next to `EDF6AuthoringSuite.exe`.

### Windows shows "Windows protected your PC"
- **Cause**: The editor executable is not digitally signed.
- **What to do**: Click **More info**, then click **Run anyway**.

### `EDF6 Shared Folders` refuses my game folder
- **Cause**: The chosen folder does not contain both `EDF6.exe` and `Root.cpk`.
- **What to do**: Click **Browse...** on **EDF6 installation** and select the main **EARTH DEFENSE FORCE 6** folder (where `EDF6.exe` sits), not a subfolder.

---

## Maps and `Build Map Copy...`

### `Build Map Copy...` refuses to build with an existing name
- **Cause**: You used the same `IG_*` map name as an earlier build in `res://native_forks/`. The editor never overwrites an existing map copy.
- **What to do**: Enter a new unique `IG_*` name (for example, increment `_EDIT1` to `_EDIT2`).

### A map object has a yellow `Read-only` badge or cannot be moved
- **Cause**: Some map items (such as terrain itself or objects whose parts are not fully described in map files) cannot be moved directly, or an older scene needs a fresh **Edit Map**.
- **What to do**: For terrain height changes, use **Sculpt Terrain** instead of moving the terrain node. For trees on older scenes, reopen the map and run **Edit Map** on a fresh copy.

### `Build Map Copy...` stops with a tool error
- **Cause**: A backend map tool reported an invalid edit or missing source file.
- **What to do**: Click **Open Log** in the error dialog (or **EDF6 > Open Tool Log** in the top menu). Read the last error lines, undo the problematic change (`Ctrl+Z`), or share the screenshot of the dialog and the session log file when asking for help.

### Editor closes with an unexpected error on exit (`0xC0000374`)
- **Cause**: In rare cases, closing the editor triggers a Windows `0xC0000374` shutdown error (cause unknown).
- **What to do**: Always press `Ctrl+S` before closing the editor. If you lost unsaved mission changes before a crash, check **EDF6 > Recovery** -> **Export Recovery Copy...** after reopening your project.

---

## Missions and Bundles

### `Preflight` shows an error about missing weather or `FINE` weather crashes on load
- **Cause**: Not every map has a `FINE` weather preset, or you typed a weather preset name that the map copy does not include.
- **What to do**: Select **EDF6 Mission Project** in the Scene tree, check **Weather** in **Inspector**, and set it to one of the presets listed as available in the validation message.

### An edited game mission ignores my `Map Copy`
- **Cause**: The mission is still pointing to the original game map instead of your copy.
- **What to do**: Select **EDF6 Mission Project** in the Scene tree, click **Use Map Copy...** at the top of **Inspector**, select your built `IG_*` folder, then click **Add to Bundle** and republish.

### Deleting an enemy group causes `Preflight` to fail on a game mission
- **Cause**: The original game script still references that group by name.
- **What to do**: Undo the deletion (`Ctrl+Z`), or keep the group and change its count/position instead.

### `Validate Bundle` fails with an error about a unit or incomplete map coverage
- **Cause**: Either a unit referenced by the mission is missing from the game and Bundle, or a mission uses a **Map Copy** that has not been added/refreshed in **Bundle Maps**, or a pack has no enabled missions.
- **What to do**:
  - For missing units: import the unit package under **ASSETS > Mission resources > Objects > Import Native Package...** and run **Check Dependencies**.
  - For missing maps: open **Bundle** mode and click **Add / Refresh Map Workspace in Bundle...** (or **Add / Refresh Active Mission Map in Bundle**), ensure at least one mission is enabled in the pack, then click **Validate Bundle** again.

---

## `Stage Test` and playing in the game

### `Stage Test` button is grayed out (disabled)
- **Cause**: One of the required preconditions is missing. Hover over **Stage Test** to see the exact reason in the tooltip:
  - **EDF6 installation not set**: set it in **EDF6 > Shared Folders...**.
  - **Mod Platform bridge not ready**: verify **Mod Platform** in **EDF6 > Shared Folders...** (or **Choose Mod Platform...** in **Bundle** mode).
  - **no verified published Bundle**: you edited the mission, map, or Bundle after the last **Publish Bundle...**. Click **Validate Bundle**, then **Publish Bundle...** again.
  - **a test session is active**: finish or abort the previous test (**Finish Test**, **Abort Test**, or **Recover Test**).
  - **Preflight has error(s)** or **NAV not built from scratch**: fix the errors in **PROBLEMS**, rebuild the map copy via **Build Map Copy...**, refresh it in the Bundle, and republish.

### `Stage Test` or `Finish Test` refuses because `EDF6.exe` is running
- **Cause**: **EARTH DEFENSE FORCE 6** is still open in the background.
- **What to do**: Close the game completely (check Task Manager if needed), then click **Stage Test**, **Finish Test**, **Abort Test**, or **Recover Test** again.

### My custom Mission Pack does not appear in the game, or the game crashes when loading a mission
- **Cause**: Either **Mod Platform** runtime files (`winmm.dll`, `Mods\.edf6ml\EDF6MLCore.dll`, `Mods\Plugins\Patcher.dll`) are missing/outdated in the game folder, legacy MPPP/HAKKEN DLLs are still present, or the mission requests a missing resource/weather.
- **What to do**:
  1. Close the game and run **Finish Test**.
  2. Re-check [09. Testing in the game and going back](09_testing_and_going_back.md#install-or-update-mod-platform-110-once), making sure **Mod Platform 1.1.0** is installed (check that `EDF6ModLoader.log` starts with `1.1.0`; **1.0.0** ignores pack mode descriptions and lacks thumbnail/multi-language support) and legacy MPPP/HAKKEN DLLs are removed.
  3. Open `EDF6ModLoader.log` in the game folder to see which files or errors the loader recorded.

### Mission #2 inside my pack is locked in the game
- **Cause**: **EARTH DEFENSE FORCE 6** locks later missions in a single **Mission Pack** until you clear the earlier ones.
- **What to do**: Put independent test missions into separate **Logical Packs** (`+ Logical Pack`) inside your Bundle.

---

## Recovery and project maintenance

- **Manual crash-recovery snapshot**: click **EDF6 > Recovery > Snapshot Now**, **Export Recovery Copy...** (writes a new `.tscn` without overwriting your scene), or **Clear Recovery**.
- **Older projects**: click **EDF6 > Project Compatibility > Check Project Compatibility** or **Upgrade Legacy Project** (which backs up your scene before upgrading).
- **Broken panel layout**: click **EDF6 > Reset Studio Layout** to restore the default windows.
- **Copy diagnostics**: in **Bundle** mode -> **PROBLEMS**, select a problem and click **Copy Technical Details** (or **Copy Error Details** on the latest error banner).
