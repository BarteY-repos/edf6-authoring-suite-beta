# 12. Glossary

- **Bundle**: Your mod project package (`.json` project file and published `MissionBundles/<id>/` folder). It holds one or more **Logical Packs**, their missions, any modified maps or **Map Copies**, and extra unit assets.
- **Field terrain**: The heightmap-based terrain format used by outdoor **EARTH DEFENSE FORCE 6** maps (and some caves) that supports **Sculpt Terrain**, **Paint Terrain**, and vegetation.
- **Finish Test / Abort Test / Recover Test**: The three ways to end a **Stage Test** session in **Bundle** mode (**TEST RUNTIME**). **Finish Test** collects logs and restores your `Mods\MissionBundles\` folder after playing. **Abort Test** cancels and restores before/without finishing a play session. **Recover Test** restores after an unexpected editor exit or power loss.
- **Generated mission**: A mission created inside **EDF6 Authoring Suite** where the visual 3D nodes, **Inspector** settings, and **Events** graph generate the mission script automatically.
- **Imported Lossless**: The mode used when you open an existing game mission (**Open Game Mission...** or **Import MISSION.AC...**). It keeps the original mission script untouched and only patches the objects, counts, and positions you change.
- **Inspector**: The top-right panel showing properties and EDF6 quick-action buttons for whatever object is currently selected.
- **Logical Pack / Mission Pack**: A campaign group inside a Bundle. Each **Logical Pack** appears in **EARTH DEFENSE FORCE 6** under **Select Game Mode > Offline Mission Mode > Mission Packs** as its own **Mission Pack** (for example, `Main (Offline)`).
- **Map Copy**: A brand-new, editable copy of a game map (or a newly built `IG_*` map) produced by **Build Map Copy...** inside `res://native_forks/`. Original game maps are never changed.
- **Map Ref (`+ Map Ref`)**: A mission reference node that links to a specific building or prop on the map so mission events can destroy it or make it invincible.
- **Mod Platform (`EDF6ML`)**: The Windows x64 mod loader installed in your game folder (`winmm.dll`, `Mods\.edf6ml\EDF6MLCore.dll`, `Mods\Plugins\Patcher.dll`) that loads Bundles, allocates physical MissionPack slots, and powers **Stage Test**.
- **NAV**: Navigation mesh data used by enemies and allies to pathfind around terrain slopes and obstacles. Maps have separate NAV sets for standard units and giant enemies.
- **MISSION TREE (Scene tree)**: The left panel listing all nodes inside the currently open map or mission scene.
- **Preflight**: Offline validation of your mission (checks references, events, weather, and map bindings) without launching the game.
- **Stage Test**: A reversible test step that temporarily places your last published **Bundle** into the game's `Mods\MissionBundles\` folder so you can launch **EARTH DEFENSE FORCE 6** and play it, then restore your previous setup afterward.
