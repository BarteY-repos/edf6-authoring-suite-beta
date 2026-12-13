# 07. NAV (Navigation Data)

**NAV** is the navigation mesh that tells enemies and ally NPCs where they can walk, climb, and route around buildings on a map.

In **EARTH DEFENSE FORCE 6**, a map's visible 3D meshes, its physical collision (what bullets and players hit), and its **NAV** are **three separate things**. Moving a building or raising a hill in the editor does not automatically let enemies walk around the new spot unless **NAV** is rebuilt for those edited areas.

---

## How NAV works in EDF6

- Each map carries **two separate NAV sets**:
  1. **Standard ground NAV** — used by human-sized allies, soldiers, and medium/small ground enemies (like Giant Ants and Spiders).
  2. **Large-unit NAV** — used by giant enemies (like Hectors). Large enemies need wider paths and ignore small low props (such as thin street fences) just like in the base game.
- When you destroy a destructible building or fence during a mission, the game opens the blocked NAV area dynamically so units can walk through the rubble.

---

## When NAV must be rebuilt

Whenever you make an edit that changes where units can stand or walk, **Build Map Copy...** rebuilds NAV from scratch in the edited areas:

- **Sculpting terrain** (`Raise`, `Lower`, `Smooth`, `Flatten`, `Reset Terrain`)
- **Moving, rotating, duplicating, or deleting buildings and obstacles**
- **Placing new buildings or solid props from `All maps`**
- **Expanding terrain** (`Expand Terrain...`)


Changes that do **not** affect walkability—such as **Paint Terrain**, changing object colors or textures in **Materials and Textures...**, or adding small non-blocking grass—do not break NAV.

> [!IMPORTANT]
> **You cannot publish or Stage Test a Bundle if a Map Copy lacks rebuilt NAV.** If a map copy's NAV was not built from scratch after NAV-changing edits, **Validate Bundle**, **Publish Bundle...**, and **Stage Test** refuse it and list the reason in **PROBLEMS**.

---

## Reading NAV warnings after `Build Map Copy...`

When **Build Map Copy...** finishes, check the summary window and **PROBLEMS** drawer:

- **Normal pass**: the build completes without a `map-navigation` warning, and the map copy is ready for **Bundle** validation, publishing, and **Stage Test**.
- **Disconnected NAV warning** (such as notes about separate pieces or places that no longer join the rest, shown with `(x, z)` coordinates):
  - Check those coordinates in your 3D viewport. Often two moved buildings sit too close together, leaving a gap narrower than a soldier or large enemy, or a steep cliff cut off part of a hill.
  - Move the obstacle slightly wider or smooth the slope, then run **Build Map Copy...** again with a fresh `IG_*` name.

> [!TIP]
> After rebuilding a **Map Copy** with updated NAV, remember to refresh that map in your **Bundle** (**Bundle** mode -> **Bundle Maps** -> **Add / Refresh Map Workspace in Bundle...** or **Refresh Bundle from Latest Mission Map Build**), then run **Validate Bundle** and **Publish Bundle...** before **Stage Test**.

## Next step

Learn how to package multiple missions and maps into a shareable Bundle in [08. Bundles and sharing](08_bundles_and_sharing.md).
