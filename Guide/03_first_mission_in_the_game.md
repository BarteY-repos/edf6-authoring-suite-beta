# 03. Your first mission in the game

In this chapter you will create a playable mission on an existing **EARTH DEFENSE FORCE 6** map, package it into a **Bundle**, test it in the game, and return your game cleanly to its previous state.

> [!IMPORTANT]
> **Original game files are never changed.** Reading a map from the game leaves the game archives untouched. When you run **Stage Test**, **Mod Platform** temporarily places your Bundle inside the `Mods` folder and restores your previous setup as soon as you click **Finish Test** or **Abort Test**.

## Key terms used in this chapter

- **Mission Pack**: A campaign list in **EARTH DEFENSE FORCE 6** (shown in **Select Game Mode**). Each Mission Pack holds one or more missions.
- **Bundle**: Your mod project package. It holds one or more Mission Packs, their missions, and any modified maps or extra assets they need.
- **Map Copy**: An editable copy of a game map (or a new custom map). You do **not** need a Map Copy for this chapter—here you build a mission on an unchanged game map.
- **NAV**: Navigation data that tells enemies and allies where they can walk and what obstacles to walk around. Whenever you edit a map in a way that affects NAV (such as sculpting terrain or moving/adding/removing buildings), you must rebuild NAV from scratch via **Build Map Copy...** before publishing or testing. Unchanged game maps already have valid NAV.
- **Stage Test**: Sends your last published Bundle to **Mod Platform** for a temporary test run in the game.

## Before you start

Make sure you have completed [01. Install and first start](01_install_and_first_start.md):

1. Your **EDF6 installation** and **Projects** folders are set in **EDF6 > Shared Folders...**.
2. A project is open in **EDF6 Authoring Suite**.
3. **Mod Platform** files (`winmm.dll`, `Mods\.edf6ml\EDF6MLCore.dll`, `Mods\Plugins\Patcher.dll`) are copied into your **EARTH DEFENSE FORCE 6** folder.
4. **EARTH DEFENSE FORCE 6** is completely closed.

---

## Step 1: Open a game map

1. In the top menu bar, click **EDF6 > Open Game Map...** (or click **Open Game Map...** in the **Nothing open yet** panel on the left).
   If the editor has not indexed the game archives yet, a progress window reads the file list from your **EDF6 installation** (read-only). Then the **Open Game Map** window opens.

![Open Game Map dialog with NW_EUROPE01 selected](images/03_open_game_map.png)

2. In **Search maps**, type `NW_EUROPE01`, select `NW_EUROPE01` in the list, and click **Open**.
   The map opens in the 3D viewport. On the top-right bar you see **Native map: ... placements** and an **Edit Map** button.

> [!NOTE]
> Do **not** click **Edit Map** for this tutorial. You only need **Edit Map** when you want to change the terrain, textures, or buildings on the map itself.

---

## Step 2: Create a mission on the map

1. In the top menu bar, click **EDF6 > New or Open Mission...**.
   The **Mission** dialog opens.

![Mission dialog creating a new mission on NW_EUROPE01](images/03_new_mission_dialog.png)

2. Select **New mission on the unchanged game map: NW_EUROPE01**.
3. Check that **Add a new mission and its map to the Bundle** (ending with **of that map** or your open Bundle name, **needed to test it in the game**) is turned on (it is checked by default).
4. Click **Open or Create**.
   The editor creates a new mission scene, places a safe player start and an enemy group on the ground, creates a Bundle in your project's `output` folder, adds the mission to that Bundle, switches to **Mission** mode, and focuses the 3D camera on the player start.
5. Read the **Mission created** summary window—it confirms your mission already has a player start, one group of ten **Giant Ants**, and **all enemies destroyed** as its win condition—then click **OK**.

![Mission created summary popup](images/03_mission_created.png)

---

## Step 3: Name your mission and check it in 3D

1. In the left Scene tree, click **EDF6 Mission Project**.
   The **Inspector** on the right shows the mission's properties.
2. In the **Inspector**, type a clear name in **Display Title** (for example, `My First Test Mission`) and a short summary in **Display Description**.
3. Look at the 3D viewport to see where **Player Start** and **Wave 01 - Giant Ants** stand.
   You can leave them where the editor placed them, or select **Wave 01 - Giant Ants** in the Scene tree and drag the 3D arrows to move them slightly.
4. Click **Scene > Save Scene** (or press `Ctrl+S`) to save your mission scene.
   The unsaved asterisk next to the scene tab disappears.

---

## Step 4: Validate your mission

1. On the top-right bar, click **Preflight: not run**.
   The editor validates your mission and opens the bottom **PROBLEMS** drawer.
2. Check the top-right status badge: it should turn green and read **Preflight: OK** (with zero errors).
   If any error appears, click the row in **PROBLEMS** to jump to the object and fix it, then save (`Ctrl+S`) and click the badge again.

![Preflight OK badge and PROBLEMS drawer showing 0 errors](images/03_preflight_ok.png)

---

## Step 5: Validate and publish the Bundle

1. On the top-center mode switcher, click **Bundle**.
   The center workspace splits into the Bundle tree and tools on the left, and **BUILD / TEST** on the right.

![Bundle mode after Validate Bundle](images/03_bundle_ready_to_publish.png)

2. In the Bundle tree on the left, click your mission entry under **Main** (for example, `MISSION_001`), then click **Refresh Selected Mission from Scene**.
   This updates the Bundle entry with the new **Display Title** you saved in Step 3.
3. Click **Save Bundle** (near the top of the Bundle column).
4. Click **Validate Bundle**.
   **PROBLEMS** confirms zero errors (`Loaded Bundle Project passes current structural/source validation.`).
5. Click **Publish Bundle...**.
   A folder picker opens at your project's `output` folder (`<project>\output`).
6. Confirm the suggested `output` folder without changing into your game folder.
   The editor builds your mission and writes a ready-to-test Bundle inside `<project>\output\MissionBundles\`. When finished, **BUILD / TEST STATUS** on the right shows `Runtime test ready to stage`, and the **Stage Test** button becomes enabled.

---

## Step 6: Stage the test into Mod Platform

> [!WARNING]
> **Make sure EARTH DEFENSE FORCE 6 is completely closed before clicking Stage Test.** Do not touch the `Mods` folder manually while a test session is active.

1. Click **Stage Test** (either on the top-right bar or under **TEST RUNTIME** on the right side of **Bundle** mode).
   **Mod Platform** checks your game folder and temporarily stages your published Bundle. **EDF6 Authoring Suite** does not launch the game automatically.
2. Check **BUILD / TEST STATUS** (or the bottom status bar): it reads `Runtime test STAGED` and both **Finish Test** and **Abort Test** become enabled.

---

## Step 7: Play your mission in the game

1. Launch **EARTH DEFENSE FORCE 6** normally (for example, from Steam).
2. Advance past the title screen (**Press any button.**), confirm input and autosave prompts if shown, and choose your save on **Select Slot**.
3. On **Select Game Mode**, choose **Offline Mission Mode**.
   A **Mission Packs** list opens inside the window.
4. Choose the custom pack created for your Bundle (for example, **Main (Offline)**).
5. Select your mission (**My First Test Mission**), start the mission, and defeat all 10 **Giant Ants**.
   When the last ant falls, **Mission Clear** triggers.

---

## Step 8: Finish the test and return to normal

> [!IMPORTANT]
> **Always end every Stage Test with Finish Test (or Abort Test).** Never leave a staged test active when you continue editing or move files in your game folder.

1. Close **EARTH DEFENSE FORCE 6** completely.
2. Return to **EDF6 Authoring Suite** in **Bundle** mode.
3. Under **TEST RUNTIME**, click **Finish Test**.
   **Mod Platform** collects the test logs from the game and restores your `Mods\MissionBundles` folder to its exact state before the test.
4. Check **BUILD / TEST STATUS**: it reports that the test session is restored (`Runtime test Finish PASS`), and **Stage Test** becomes available again for your next build.

If you ever decide to cancel a test before playing, close the game (if open) and click **Abort Test** instead. If the editor closes unexpectedly while a test is still staged, reopen the editor, go to **Bundle** mode, ensure the game is closed, and click **Recover Test**.
