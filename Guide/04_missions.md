# 04. Missions

In this chapter you learn how to expand a mission: add enemies, allies, spawn points, routes, trigger areas, events, wait steps, map object references, titles, descriptions, thumbnails, and how to edit an existing game mission.

> [!IMPORTANT]
> Make sure the top-center mode bar is on **Mission** (or **Events** when wiring triggers and actions). Always press `Ctrl+S` after editing a mission, then click the top-right **Preflight** badge to check for errors before building.

## Add enemies, allies, routes, and areas

In **Mission** mode, you have three quick ways to add mission objects:

1. **3D viewport toolbar** (above the 3D view): click **+ Enemy**, **+ Route**, **+ Area**, **+ Map Ref**, or **+ Event**.
2. **MISSION TOOLS** dock (bottom-right) -> **Quick Add**: pick **Enemy Group**, **Ally Squad**, **Route**, **Trigger / Spawn Area**, **Event**, or **Map Ref from selected map prop**, then click **Add**.
3. **ASSETS** drawer (bottom) -> **Mission resources**: browse game enemies, allies, and vehicles under **Objects**, choose a role under **ADD AS MISSION ENTITY** (**Enemy (single)**, **Enemy Group**, **Ally / NPC**, **Vehicle**, or **Neutral Mission Object**), and click **Add to Mission 3D** (or drag a row into the 3D viewport).

![Mission mode 3D viewport toolbar and selected Wave 01 - Giant Ants](images/04_mission_3d_toolbar.png)

After placing any object, select it in the 3D view or left Scene tree and use the 3D arrows to move or rotate it, then adjust its settings in **Inspector**:

- **Enemy Group / Ally Squad**: set `Entity Id`, `Resource Path`, `Count`, `Radius`, `Hp Scale`, and `Active` (unchecked means the group waits until a **Spawn / activate entity** action triggers it). For **Ally Squad**, set `Secondary Resource Path` for follower soldiers.
- **Player Start** and **Spawn points**: move **Player Start** to change where the player spawns. For game missions imported with spawn points, select a spawn point in the Scene tree to move it.
- **Trigger / Spawn Area**: choose `Shape Type` (**Rectangle**, **Cylinder**, or **Sphere**) and adjust `Box Size`, `Rectangle Angle`, `Diameter`, or `Height` in **Inspector**.

### Routes and waypoints

1. Click **+ Route** to create a linear route with three waypoints (`Point 1`, `Point 2`, `Point 3`).
2. Select a waypoint in the 3D view or Scene tree and move it with the 3D arrows.
3. To add another waypoint after the selected point, click **+ Point** on the 3D viewport toolbar (or **Add Point After** at the top of **Inspector** / in the right-click menu).
4. To assign a route to a squad or enemy group, select the group in **Mission** mode, look at **MISSION TOOLS** -> **Selected Object**, pick the route from the **Route** dropdown, and click **Assign**.

The three new points are only 20 m apart, in the middle of the map. Move them to where the group should walk, and use **Focus 3D** to find them.

**Who walks a route in the game:**

- Ants, frogs, Cosmonauts and soldiers walk it. Turn **Active** off if the group should walk instead of attacking at once; it still notices a player who comes close.
- Big androids (`e602_berserker_large`) walk it only with **Active** off. Once alerted, they leave the route and go for the player.
- Small and medium androids (`e602_berserker` and the others) never walk a route. That is how the game works; in a mixed squad only the big android walks.

**Preflight** warns about androids that will not walk their route.

For branching or looping paths, select the route node and change `Topology Mode` in **Inspector** to `explicit` (or use **Route: Materialize Explicit Topology** under **EDF6 > EDF6 Settings... > Advanced**).

### Bind a map building or prop (`+ Map Ref`)

A **Map Ref** lets a mission target, protect, or destroy an object that is part of the map (such as a building or bridge).

1. Select a map object in the 3D view.
2. Click **+ Map Ref** on the 3D viewport toolbar (or choose **Map Ref from selected map prop** in **Quick Add** and click **Add**).
   A new reference node appears under **Map Object References** in the Scene tree.
3. Select the reference node and use **MISSION TOOLS** -> **Behavior** (**Destroy map object** or **Make map object invincible / vulnerable**) and click **Add / Edit Behavior**.

> [!WARNING]
> If you later rebuild a **Map Copy** and move or delete that building, open the mission and run **Preflight** to verify that the **Map Ref** still matches the map.

---

## Wire events, triggers, and `Wait` steps

Every mission starts at **Mission Start** (`Start Event Id` on **EDF6 Mission Project**) and moves from event to event through triggers.

1. Click **Events** on the top-center mode bar to open the **EVENTS** workspace.
   You see the node graph in the center and **Flow**, **Timeline**, and **Problems** tabs on the right.

![Events mode graph showing Mission Start connected to Mission Clear](images/04_events_graph.png)

2. To add a new event, click **+ Event** on the **EVENTS** toolbar (or right-click / use **MISSION TOOLS**).
3. To connect two events, drag from the output port of the first event to the input port of the next event.
   This creates a **Registration** (trigger path) under the first event.
4. Select the **Registration** in the Scene tree to edit it in **Inspector**:
   - **Check Mode**: choose `and` (all factors inside this Registration must be true) or `or` (any factor triggers it). To build an alternate trigger path (for example, timer *or* all enemies dead), select the Registration and click **Duplicate Registration**.
   - **Delay Seconds**: optional delay before the target event fires.
5. Select the target **Event** and check **Invocation Mode** in **Inspector**:
   - `once` — runs only the first time it triggers.
   - `repeat` — runs every time it triggers.
   - `nth` — runs on the N-th trigger (`Invocation Threshold`).
6. Add trigger conditions by selecting the **Registration** (or the target event when it has one incoming connection) and clicking **+ Factor** on the **EVENTS** toolbar.
   In **Inspector**, set `Factor Type` (for example `all_enemy_destroyed`, `player_area_in`, `timer`, or `wait`).
   - When `Factor Type` is `player_area_in`, **Also When Enemies Dead** (`also_when_enemies_dead`) is turned on by default for new conditions so the mission still advances if the player defeats every enemy without walking into the zone.

### Add actions, `Wait`, and `WaitVoice`

1. Select an **Event** in the **EVENTS** graph or Scene tree.
2. Click **+ Action / Branch** on the **EVENTS** toolbar.
   A new action node appears inside that event.
3. Select the action node in the Scene tree and set `Action Type` in **Inspector**:
   - **Spawn enemies or allies**: `spawn_entity` (set `Entity Ref`).
   - **Pause inside an event**: `wait` (set `Number Value` to seconds) or `wait_voice` (waits until current voice playback finishes).
   - **Music, sound, or voice**: `bgm`, `stop_bgm`, `crossfade_bgm`, `play_se`, `voice`, `radio_voice`, `dialog_message`, `dialog_notification`. To pick proven keys from game missions, open the **ASSETS** drawer -> **Mission resources** -> **Dialogue and Voice** or **BGM and SE**, select a key, and click **Apply to Selected Action** / **Apply to Selected Audio Action**.
   - **End the mission**: `mission_clear` (or `mission_escape_clear`).

> [!TIP]
> Under **MISSION TOOLS**, expand **Mission Presets (optional)** (**Enemy Wave**, **Patrol Group**, **Ally Squad**, **Area Trigger**, **Clear Condition**) or **Wave Builder (optional)** (**Add Wave After Selected Event**, **Add Final Wave + Mission Clear**) to generate ready-made event chains in one click.

---

## Set mission weather, titles, descriptions, and thumbnails

Select **EDF6 Mission Project** at the top of the Scene tree, then check **Inspector** on the right:

- **Titles and descriptions**: edit `Display Title` and `Display Description`.
  Under **Mission Localization**, you can also enter `Title Ja` / `Description Ja`, `Title Kr` / `Description Kr`, `Title Cn` / `Description Cn`, and `Title Sc` / `Description Sc`, plus `Pack Title` variants under **MissionPack Localization** (requires **Mod Platform 1.1.0**). By contrast, a Mission Pack's display name and game mode description in **Bundle** mode have no per-language fields—the game shows one shared text across all languages.
- **Mission Thumbnail**: under **Mission Thumbnail**, set `Thumbnail Source Path` to a `.dds` image (requires **Mod Platform 1.1.0**).
  > [!IMPORTANT]
  > The thumbnail **must** be a **DXT1 `.dds`** file sized exactly **440 x 220** pixels. Other formats or sizes are rejected.
- **Weather**: under **Deployment**, check `Weather`. A new mission picks a weather preset that the map actually has. Change it only to another preset supported by that map, or **Validate** and **Publish Bundle...** will refuse the mission.

---

## Open and edit a game mission (and put it on a Map Copy)

You can open an existing **EARTH DEFENSE FORCE 6** mission without modifying the original game archives.

1. Click **EDF6 > Open Game Mission...** (or click **EDF6 > New or Open Mission...** -> **Open Game Mission...**).
   The **Open Game Mission** window opens.

![Open Game Mission dialog](images/04_open_game_mission.png)

2. Filter by name (for example, `EDF6/M027`), select the mission, and click **Open**.
   The editor opens a read-only imported copy of the mission and its map, and places the 3D camera near the player start.
3. Edit what you need in 3D or **Inspector** (for example, move **Player Start**, change `Count` on an enemy group, or duplicate a squad with `Ctrl+D` / **Duplicate Selection Safely**).
   > [!NOTE]
   > Imported game missions keep their original script intact and only patch the properties you edit. If you delete a group that the original script still references, **Preflight** blocks the build until you restore it.
4. To run this edited game mission on an edited **Map Copy** of the same map:
   - Select **EDF6 Mission Project** in the Scene tree.
   - At the top of **Inspector**, click **Use Map Copy...** and choose your built map copy folder inside `res://native_forks/`.
   - Click **Add to Bundle** at the top of **Inspector** to add both the mission and its map copy to your Bundle.
5. Save the scene (`Ctrl+S`), then validate and publish in **Bundle** mode.

### Import custom unit packages (`Import Native Package...`)

If you have a folder of custom unit assets (`object/`, `model/`), open **ASSETS** -> **Mission resources** -> **Objects** and click **Import Native Package...** to register it in your active Bundle. Click **Check Dependencies** to verify all referenced files are present before publishing.


## Next step

Learn how to modify an existing game map in [05. Editing a copy of a game map](05_editing_a_game_map.md).
