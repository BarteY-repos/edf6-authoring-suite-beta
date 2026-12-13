# 01. Install and first start

This chapter walks you through unpacking **EDF6 Authoring Suite**, setting up your folders, creating your first project, and installing **Mod Platform** so you can play your mods in **EARTH DEFENSE FORCE 6**.

> [!IMPORTANT]
> Your **EARTH DEFENSE FORCE 6** folder is read-only for the editor. The editor never changes your original game files.

## What you need

- **Windows 10 or Windows 11 (64-bit)**.
- **A Vulkan-capable graphics card** (most GPUs and drivers from the last 6 years).
- **Disk space**: plan for **up to about 1 GB of free space for each game map** you open, and **about as much again for each copy** you build. Map files read from the game are cached in your Projects area, outside the game folder.
- **A copy of EARTH DEFENSE FORCE 6** installed on your PC.

## Key terms used in this chapter

- **Project**: A folder where you keep your maps, mission scenes, and build outputs. Keep it outside your game folder.
- **Mod Platform 1.1.0**: The mod loader (**EDF6ML**) that loads custom missions, maps, thumbnails, multi-language mission texts, pack mode descriptions, and Bundles into **EARTH DEFENSE FORCE 6**. You copy its runtime files into the game folder once.
- **Stage Test**: A temporary, reversible step that places your published **Bundle** into the game's `Mods` folder for testing, then restores your previous setup when you finish.

## Unpack and start the editor

> [!WARNING]
> Do not run the editor from inside the `.zip` archive, and do not place it inside `Program Files`. Keep the entire unpacked folder together: the editor needs the `python`, `tools`, and `ModPlatform` folders right next to `EDF6AuthoringSuite.exe`.

1. Right-click the downloaded `.zip` archive and choose **Extract All**.
   Pick a regular writable folder on your drive (for example, `D:\EDF\Editor`). Wait until unpacking finishes.
2. Open the unpacked folder and double-click `EDF6AuthoringSuite.exe`.
   (If you want to see console messages while running, use `EDF6AuthoringSuite.console.exe` instead.)
3. If Windows shows **Windows protected your PC**, click **More info**, then click **Run anyway**.
   The editor window opens to the Project Manager titled **EDF6 Authoring Suite** with the subtitle **Maps and missions for EDF 6**.

![EDF6 Authoring Suite Project Manager window](images/01_project_manager.png)

## Set your shared folders

Shared folders apply to every project you create, so you only set them once.

1. In the top-right area of the **EDF6 Authoring Suite** start window, click **Set Shared Folders...**.
   The **EDF6 Shared Folders** window opens.

![EDF6 Shared Folders dialog](images/01_shared_folders.png)

2. On the **EDF6 installation** row, click **Browse...** and choose the folder where **EARTH DEFENSE FORCE 6** is installed (the folder containing `EDF6.exe` and `Root.cpk`).
   The status label on the right changes to **Ready**. If you pick the wrong folder, the label warns you that `EDF6.exe` and `Root.cpk` were not found.
3. On the **Projects** row, click **Browse...** and choose a folder outside your game installation where your new projects will live (for example, `D:\EDF\Projects`).
   If the folder does not exist yet, the status label shows **Will be created**.
4. Leave the other fields empty unless you need custom paths:
   - **Custom assets**: optional folder where your own models and pictures live.
   - **Custom maps**: optional folder for loose custom maps.
   - **Game map files**: optional cache folder for map files read from the game. When left empty, the editor uses `_game_maps` inside your **Projects** folder.
   - **Mod Platform**: when left empty, the editor uses the `ModPlatform` folder shipped next to `EDF6AuthoringSuite.exe`.
   - **Python** and **Native tools**: when left empty, the editor uses the `python` and `tools` folders shipped next to `EDF6AuthoringSuite.exe`.
5. Click **Save**.
   The window closes, and the top-right button now reads **Shared Folders**.

## Create your first project

1. On the **EDF6 Authoring Suite** start window, click **+ New Project** (or **+ Create New Project** when the list is empty).
   The **New EDF6 Project** dialog opens.

![New EDF6 Project dialog](images/01_new_project_dialog.png)

2. Enter a project name (the default is `EDF6 Project`) and make sure the project path is inside your **Projects** folder and outside your game folder.
   You do not need to turn on **Advanced**.
3. Keep **Edit Now** checked and click **Create** to create and open the project.
   The main editor window opens.
4. If the **Welcome to EDF6 Authoring Suite** window opens, check **This Project's Output Folder** and **Choose EDF6 Installation...** (they are already filled if you set **Shared Folders** earlier), then click **Validate and Enter Mission Studio**, and click **Close**.
   If your shared folders and project output folder (`<project>\output`) are already valid, the editor skips this popup and opens directly into the workspace. You can open it anytime from **EDF6 > Start Page...**.

![Main editor window on first launch with Nothing open yet panel](images/01_first_launch_empty.png)

## Install Mod Platform 1.1.0 once

To test missions in **EARTH DEFENSE FORCE 6** (including mission thumbnails, multi-language mission texts, and custom pack mode descriptions), the game needs **Mod Platform 1.1.0**. You only install it once.

> [!WARNING]
> Close **EARTH DEFENSE FORCE 6** completely before copying files into the game folder. If you already use an older version of **Mod Platform** or other loader DLLs, back up your saves, your `Mods` folder, and these three files before replacing them: `winmm.dll`, `Mods\.edf6ml\EDF6MLCore.dll`, and `Mods\Plugins\Patcher.dll`. Also remove any standalone MPPP or HAKKEN runtime DLLs from your active mod setup before switching to **Mod Platform**. Do not delete `Mods\.edf6ml\state` — it stores the mode slots that keep your mission progress.

1. Make sure **EARTH DEFENSE FORCE 6** is closed.
2. Open the `ModPlatform\game_files` folder inside your unpacked **EDF6 Authoring Suite** folder.
   You see `winmm.dll` and a `Mods` folder (containing `Mods\.edf6ml\EDF6MLCore.dll` and `Mods\Plugins\Patcher.dll`).
3. Copy the **contents** of `ModPlatform\game_files` into your **EARTH DEFENSE FORCE 6** installation folder (so `winmm.dll` sits next to `EDF6.exe`, and `Mods` merges into the game's `Mods` folder).
4. Start **EARTH DEFENSE FORCE 6** once to check that it launches normally, then close the game again.
   The loader writes `EDF6ModLoader.log` in the game folder on startup, starting with the loader version (`1.1.0`).

You are ready to explore the editor. Continue to [02. The editor window in five minutes](02_editor_window.md).
