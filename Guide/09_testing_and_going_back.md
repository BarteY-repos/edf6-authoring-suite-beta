# 09. Testing in the game and going back

**EDF6 Authoring Suite** never modifies your original **EARTH DEFENSE FORCE 6** files, and it never launches the game for you. Instead, it uses **EDF6 Mod Platform** as a safe, reversible bridge so you can test a published **Bundle** and restore your `Mods` folder afterward.

---

## Install or update Mod Platform 1.1.0 (once)

You only need to copy the **Mod Platform 1.1.0** loader files into your game folder once (or when updating from **1.0.0**). Version **1.1.0** is required for mission thumbnails, multi-language mission texts, custom pack mode descriptions, and scrollable long pack lists.

> [!WARNING]
> **Close EARTH DEFENSE FORCE 6 before copying or removing any loader files.**
> - If you already have mods or an older loader installed, back up your game saves, your `Mods` folder, and these three files first: `winmm.dll`, `Mods\.edf6ml\EDF6MLCore.dll`, and `Mods\Plugins\Patcher.dll`.
> - Remove any standalone legacy **MPPP** or **HAKKEN** runtime DLLs from your active mod setup before switching to **Mod Platform**.
> - **Never delete `Mods\.edf6ml\state`**. It stores the slot assignments for your mods and keeps your mission progress tied to those slots.

1. Open `ModPlatform\game_files` inside your **EDF6 Authoring Suite** folder.
2. Copy the contents of `ModPlatform\game_files` into your **EARTH DEFENSE FORCE 6** installation folder:
   - `winmm.dll` (next to `EDF6.exe`)
   - `Mods\.edf6ml\EDF6MLCore.dll`
   - `Mods\Plugins\Patcher.dll`
3. Start **EARTH DEFENSE FORCE 6** once and close it again to confirm the loader starts cleanly (`EDF6ModLoader.log` appears in the game folder and starts with the loader version `1.1.0`).

### How to roll back or remove Mod Platform

- **Return to an older loader**: close the game, make sure no **Stage Test** session is open (click **Finish Test** first if needed), and copy your backed-up three files (`winmm.dll`, `Mods\.edf6ml\EDF6MLCore.dll`, `Mods\Plugins\Patcher.dll`) back over the new ones.
- **Remove Mod Platform completely**: close the game, finish any active **Stage Test**, and delete those same three files (`winmm.dll`, `Mods\.edf6ml\EDF6MLCore.dll`, `Mods\Plugins\Patcher.dll`).

---

## The Stage Test cycle (`Stage Test` -> Play -> `Finish Test`)

Before **Stage Test** becomes clickable:
- Your **EDF6 installation** must be set in **EDF6 > Shared Folders...**.
- **Mod Platform** must be ready (by default the editor uses the `ModPlatform` folder shipped next to `EDF6AuthoringSuite.exe`; you can point to another copy with **Choose Mod Platform...** in **Bundle** mode or **EDF6 > Shared Folders...**).
- Your Bundle must have zero **Preflight** errors, rebuilt **NAV** on any edited **Map Copy**, and a fresh **Publish Bundle...** output (if you edit and save a mission or Bundle after publishing, you must click **Publish Bundle...** again).
- No previous test session can still be active.

### Run a test

> [!WARNING]
> **Make sure EARTH DEFENSE FORCE 6 is closed before clicking `Stage Test` or `Finish Test`.**

1. In **Bundle** mode (under **TEST RUNTIME**) or on the top-right bar, click **Stage Test**.
   **Mod Platform** backs up any previous version of that Bundle in `Mods\MissionBundles\` and stages your newly published Bundle. **BUILD / TEST STATUS** updates to `Runtime test STAGED`.
2. Launch **EARTH DEFENSE FORCE 6** manually.
3. Advance to **Select Game Mode > Offline Mission Mode**, open **Mission Packs**, pick your pack, and test your mission.
4. Close **EARTH DEFENSE FORCE 6** completely.
5. Return to **EDF6 Authoring Suite** (**Bundle** mode -> **TEST RUNTIME**) and click **Finish Test**.
   **Mod Platform** copies test logs into a session evidence folder and restores `Mods\MissionBundles\` byte-for-byte to its state before **Stage Test**.

![TEST RUNTIME bar in Bundle mode with Stage Test ready](images/09_test_runtime_bar.png)

---

## `Abort Test` and `Recover Test`

> [!IMPORTANT]
> **Always close every `Stage Test` with `Finish Test` or `Abort Test`.**

- **Abort Test**: use this instead of **Finish Test** if you staged a test and decided to cancel before playing (or after an incomplete test). Make sure the game is closed first, then click **Abort Test**. It restores your previous `Mods\MissionBundles\` state and marks the session aborted.
- **Recover Test**: use this if the editor closed unexpectedly, crashed, or lost power while a **Stage Test** was active. Close **EARTH DEFENSE FORCE 6**, reopen your project in **EDF6 Authoring Suite**, go to **Bundle** mode, and click **Recover Test**. It restores your `Mods\MissionBundles\` baseline from the transaction backup.

### Inspecting session details

Click **Copy Test Session Details** under **BUILD / TEST STATUS** to copy the session status, assigned slot numbers, and log file hashes to your clipboard (useful when reporting an issue). Click **?  How Stage Test works** for a quick in-editor reminder.

## Next step

If something does not work as expected, check [10. Troubleshooting](10_troubleshooting.md).
