# 06. New maps

In this chapter you learn how to generate a brand-new **EARTH DEFENSE FORCE 6** map from scratch: choose its size, terrain step, weather, distant surroundings, vegetation, or cave layout, and expand its terrain later if needed.

> [!IMPORTANT]
> Make sure your **EDF6 installation** folder is set in **EDF6 > Shared Folders...** before creating a new map. The generator reads starter materials, weather presets, surroundings, and vegetation directly from the game archives (read-only).

---

## Step 1: Create a new surface map

1. Click **EDF6 > New Map...** (or click **New Map...** in the **Nothing open yet** panel on the left).
   The **New Map** window opens.

![New Map dialog with Surface terrain selected](images/06_new_map_dialog.png)

2. Set the **Map Family (IG_*):** name.
   It must begin with `IG_` followed only by uppercase letters `A-Z`, digits `0-9`, and `_` (for example, `IG_NEWMAP01`).
3. Leave **Kind:** set to **Surface terrain**.
4. Configure your terrain grid:
   - **Size (64 - 2500 m):** — total width and length in meters (default `512 m`).
   - **Terrain Step:** — **1 m (fine)**, **2 m (game standard)**, or **4 m (coarse)**. The grid cannot exceed 1.6 million quads, so use `2 m` or `4 m` for large maps.
5. Choose **Starter Material:** (the ground texture covering the flat terrain at start).
6. Choose **Weather:**
   - Pick any game map weather preset from the dropdown (including authored **Winter** presets).
   - Or click **Import MAE/RAB...** to load weather from an existing `.mae` file with its matching `.rab` file right next to it.
7. Choose **Distant Surroundings:** to place horizon mountains, cityscapes, or sea planes from an existing game map (or keep **None (empty horizon)**).
8. Choose **Vegetation:** (optional donor map for trees, shrubs, and grass) and **Vegetation Density:** (`0.1` to `1.0`).
9. Click **Create Map** and wait while the generator builds your map's terrain, collision, **NAV**, and weather files.
   When finished, the new map opens directly in editable mode in the 3D viewport.

---

## Step 2: Shape, paint, and furnish your new map

Once the map opens, every tool from [05. Editing a copy of a game map](05_editing_a_game_map.md) works the same way:

- Use **Sculpt Terrain** to raise hills, carve valleys, smooth slopes, or flatten plateaus.
- Use **Paint Terrain** (and **Add Material...** / **Add PNG/TGA Material...**) to paint roads, rocks, grass, or custom textures.
- Open **ASSETS > All maps** to place buildings, trees, streetlights, and props, or click **Add Surroundings** if you want to add horizon scenery later.
- Use **Terrain Tools > Set Vegetation...**, **Terrain Tools > Own Tree...**, and **Terrain Tools > Paint Vegetation...** to adjust plants, grass atlases, or trees. (Current **New Map** and **Set Vegetation...** also copy tree stump collisions.)

> [!IMPORTANT]
> After you finish sculpting, painting, or placing buildings, always click **Build Map Copy...** (with a new `IG_*` name) so your changes, collision, and **NAV** are packaged into a playable map copy.

---

## Expand terrain size (`Expand Terrain...`)

If a generated `IG_*` surface map turns out to be too small, you can add flat outer rings around it without losing your sculpted hills or painted textures.

> [!WARNING]
> Maps expanded with an older editor build lost all non-terrain collisions and must be rebuilt cleanly from scratch.

1. Open your editable `IG_*` map in **Map** mode. If it has sculpting, paint or moved objects that are not built yet, use **Build Map Copy...** and open the built map first; the editor refuses otherwise.
2. Click **Terrain Tools > Expand Terrain...** on the 3D viewport toolbar.
   The **Expand Map Terrain** dialog opens.
3. Enter the new total terrain size in meters (up to `2500 m`).
4. Click **Expand**.
   The editor adds outer flat terrain rings while preserving your existing sculpting and paint, and updates collision, **NAV**, and movement bounds.

---

## Create a new cave map (experimental)

You can also generate underground cave maps made of halls joined by tunnels:

1. Open **EDF6 > New Map...**.
2. Set **Kind:** to **Cave: halls joined by tunnels (not yet run in EDF6)**.
   The cave options appear:
   - **Halls:** (`1` to `8`)
   - **Hall Radius:** (`8` to `120 m`)
   - **Hall Height:** (`5` to `60 m`)
   - **Tunnel Radius:** (`2.5` to `15 m`, at most half of **Hall Radius** and **Hall Height**)
   - **Rock Roughness:** (`0` to `3 m`, bumps on walls and ceilings; floors stay flat)
   - **Seed:** (any number for a different cave layout)
   - **Rocks:** (`1` to `3` triplanar rock materials)
3. Click **Create Map**.
4. In the 3D viewport, enable **Sculpt Terrain** to use the cave rock brush dropdown:
   - **Rock: Move** — pushes existing rock vertices in 3D.
   - **Rock: Carve** / **Rock: Fill** — places balls of air or rock (up to `40 m` radius). After placing balls, click **Build Carved Cave...**, enter a new `IG_*` name in **Build Carved Cave**, and confirm to regenerate the cave layout. (Carve before pushing rock with **Rock: Move**, because **Build Carved Cave...** regenerates from the layout.)

## Next step

Understand when **NAV** is rebuilt and why it matters before publishing in [07. NAV](07_nav.md).
