# 02. The editor window in five minutes

You do not need to know Godot to use **EDF6 Authoring Suite**. Every tool you need for maps, missions, events, and Bundles is arranged in one clean layout.

![Full editor window in Mission mode](images/02_editor_overview.png)

## Top menu bar and the `EDF6` menu

At the top-left, next to **Scene** and **Project**, you find the **EDF6** menu. It holds file actions, map and mission openers, settings, and recovery tools:

- **Bundles**: **Open Bundle...**, **New Bundle...**, **Save Bundle**
- **Maps**: **New Map...**, **Open Game Map...**, **Open Native Map (.MAC)...**
- **Missions**: **Open Game Mission...**, **New or Open Mission...**, **Import MISSION.AC...**, **Open MISSION.AC Source**
- **Search and tools**: **Search and Find References**, **Start Page...**, **Refresh Asset Index**, **Shared Folders...**, **Project Output Folder...**, **Open Tool Log**, **EDF6 Settings...**
- **Safety and layout**: **Recovery** (**Snapshot Now**, **Export Recovery Copy...**, **Clear Recovery**), **Project Compatibility** (**Check Project Compatibility**, **Upgrade Legacy Project**), **Toggle Developer UI**, **Reset Studio Layout**

> [!TIP]
> If you accidentally close or move a panel and want the default arrangement back, click **EDF6 > Reset Studio Layout**.

## Top bar center: Mode switcher

Four buttons in the center of the top bar switch what you are working on:

- **Map** — Opens your map scene in the 3D view and switches the bottom-right panel to **MAP TOOLS**.
- **Mission** — Opens your mission scene in the 3D view and switches the bottom-right panel to **MISSION TOOLS**.
- **Events** — Opens the visual node graph for triggers, waves, dialogues, and win conditions, and switches the bottom-right panel to **EVENT TOOLS**.
- **Bundle** — Opens the full-screen Bundle and **BUILD / TEST** workspace to organize Mission Packs, validate, publish, and run **Stage Test**.

## Top bar right: Quick status and build bar

On the top-right you see three controls at all times:

1. **Status badge** — Shows whether your active map or mission has been checked yet:
   - In **Mission** or **Events** mode: **Preflight: not run**, **Preflight: Stale**, **Preflight: OK**, or **Preflight: N error(s)**. Click it anytime to run validation and open **PROBLEMS**.
   - On a game map preview: **Native map: ... placements** (read-only) or **Native map: editable**.
   - On a custom map: **Map: not validated**, **Map: OK**, or **Map: N error(s)**.
2. **Primary build button** — Changes automatically to match your open scene:
   - **Edit Map** (turns a read-only game map preview into an editable scene)
   - **Build Map Copy...** (writes a new playable map copy)
   - **Build Map** (builds a custom map)
   - **Build Mission** (builds the active mission)
   - **Build Bundle** (builds the open Bundle)
3. **Stage Test** — Prepares your last published **Bundle** for **EARTH DEFENSE FORCE 6**. It stays disabled until you publish an up-to-date Bundle and have no active test session.

## Left column: `MISSION TREE` (Scene tree)

The left panel (tabbed **MISSION TREE**) lists all objects inside the currently open map or mission scene.

- When a mission is open, you see **EDF6 Mission Project**, **Player Start**, **Entities**, **Routes**, **Areas**, **Map Object References**, and **Event Graph**.
- When no scene is open, the panel shows **Nothing open yet** with direct start buttons: **Open Bundle...**, **New Bundle...**, **New Map...**, **Open Game Map...**, **New or Open Mission...**, **Open Native Map (.MAC)...**, and **Start Page...**.

## Center: 3D Viewport, Events, or Bundle

The center area changes with the mode you pick at the top:

- **In `Map` and `Mission` modes**: you see the 3D world.
  - **Move the camera**: hold the right mouse button and press **W**, **A**, **S**, **D** (plus **Q**/**E** to move down/up). Scroll the mouse wheel to adjust move speed or zoom. Hold the middle mouse button to pan. Press **F** to focus on the selected object.
  - **Quick right-click menu**: a quick right-click on a selected object opens context actions such as **Focus Camera**, **Duplicate**, **Open in Events**, **Find References**, or **Snap to Ground** (on map placements).
  - **Viewport toolbar** (directly above the 3D view):
    - In **Mission** mode: **Configure Selected**, **+ Enemy**, **+ Route**, **+ Point** (shown when a route is selected), **+ Area**, **+ Map Ref**, **+ Event**, **All Mission Guides**, and **Refresh Guides**.
    - On an editable game map in **Map** mode: **Sculpt Terrain**, **Paint Terrain**, **Plants**, **Terrain Tools**, and **Advanced**.
- **In `Events` mode**: you see the **EVENTS** graph workspace with **+ Event**, **+ Factor**, **Duplicate Registration**, **+ Action / Branch**, **Refresh**, **Arrange**, **Preflight**, and tabs for **Flow**, **Timeline**, and **Problems**.
- **In `Bundle` mode**: the left side shows your Bundle tree, packs, maps, and **Validate Bundle** / **Build Bundle...** / **Publish Bundle...**; the right side shows **BUILD / TEST** with **PROBLEMS**, **BUILD / TEST STATUS**, and **TEST RUNTIME** (**Choose Mod Platform...**, **Stage Test**, **Finish Test**, **Abort Test**, **Recover Test**).

![Bundle mode split workspace](images/02_bundle_mode.png)

## Right top: Inspector

Click any object in the 3D view or in the left Scene tree to view and edit its settings in the **Inspector**.

At the very top of the **Inspector**, EDF6-specific action buttons appear for the selected object:

- For mission objects: **Focus 3D**, **Related Events**, **Find Refs**, **Configure** (and **Add Point After** on routes).
- For the mission root node: **Preflight**, **Add to Bundle** (and **Use Map Copy...** on imported game missions).
- For map objects: **Focus 3D**, **Materials and Textures...** (plus a green or yellow badge telling you whether the object can be moved, rotated, duplicated, and deleted, or is read-only).

## Right bottom: Context tools

Below the **Inspector**, the context panel automatically follows your top-bar mode:

- **MAP TOOLS** in **Map** mode
- **MISSION TOOLS** in **Mission** mode
- **EVENT TOOLS** in **Events** mode

Common tasks stay visible at the top; less common options sit inside folded sections (such as **Mission Presets (optional)** or **Wave Builder (optional)**).

## Bottom strip: Content Drawer (`ASSETS` and `PROBLEMS`)

At the bottom edge of the window sits the collapsed Content Drawer. Click a tab to open it, and click again (or press Escape / click the header) to collapse it:

- **ASSETS** — Browse **Map models** (models used on the open map), **Mission resources** (enemies, allies, vehicles, dialogue keys, and BGM/SE keys), and **All maps** (models from across the game you can place on editable maps).
- **PROBLEMS** — Lists errors and warnings found by **Validate** or **Preflight**. Click a row to jump straight to the problem object, or click **Open Build/Test** for full details.

![Bottom ASSETS drawer showing Map models, Mission resources, and All maps](images/02_assets_drawer.png)

## `EDF6 Settings` window

Click **EDF6 > EDF6 Settings...** to open a single window with three tabs: **Installation and indexes**, **Mission files**, and **Advanced**. Click **Close** when done.

## Next step

Put this layout to work in [03. Your first mission in the game](03_first_mission_in_the_game.md).
