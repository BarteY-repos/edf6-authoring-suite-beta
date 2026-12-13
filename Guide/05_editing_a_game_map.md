# 05. Editing a copy of a game map

In this chapter you learn how to open a game map, make an editable **Map Copy**, move or replace buildings, sculpt and paint terrain, edit textures, add models from other maps, and build a playable copy without ever touching the original game files.

> [!IMPORTANT]
> **Original game maps stay read-only.** When you edit a game map, **EDF6 Authoring Suite** writes your changes into a brand-new map copy inside your project (`res://native_forks/`). You must choose a new name starting with `IG_`.

---

## Step 1: Open a game map and make it editable

1. Click **EDF6 > Open Game Map...**.
2. Search for the map you want (for example, `IG_HEIGEN507` or `NW_EUROPE01`), select it, and click **Open**.
   The map opens as a read-only 3D preview. The top-right bar shows **Native map: ... placements** and an **Edit Map** button.
3. Click **Edit Map** in the top-right bar.
   A progress bar prepares an editable scene for this map. When it finishes, the top-right bar changes to **Native map: editable** and **Build Map Copy...**, and the terrain and map tools appear on the 3D viewport toolbar.

![Editable native map in Map mode with 3D terrain toolbar and Build Map Copy button](images/05_editable_native_map.png)

---

## Step 2: Move, rotate, duplicate, or delete map objects

1. Click any building, tree, fence, or prop in the 3D viewport.
2. Check the colored badge at the top of **Inspector**:
   - **Green badge**: `Native object: move, turn, duplicate or delete it. Its size is fixed.`
     - Use the 3D arrows and rotation rings to move or turn the object.
     - Press `Ctrl+D` (or right-click in 3D -> **Duplicate**) to copy it.
     - Press `Delete` to remove it.
     - Click **Terrain Tools > Put on Ground** (or right-click in 3D -> **Snap to Ground**) to drop a floating object onto the terrain surface.
     - Use `Ctrl+Z` / `Ctrl+Y` to undo and redo.
   - **Yellow badge (`Read-only`)**: the map files do not allow moving that item (for example, terrain itself).

> [!NOTE]
> Game map objects have a **fixed size** in EDF6. Scaling them in the editor is not supported and is not saved into a Map Copy.

---

## Step 3: Sculpt the terrain (`Sculpt Terrain`)

> [!NOTE]
> Terrain sculpting works on **Field** terrain maps (both surface maps and game caves). Maps whose ground is made only of static 3D model meshes (MDB ground) cannot be sculpted.

1. On the 3D viewport toolbar, click **Sculpt Terrain** to turn on the brush.
   A second toolbar row appears with brush settings.
2. Choose a sculpt tool from the dropdown: **Raise**, **Lower**, **Smooth**, or **Flatten**.
   - Hold the left mouse button and drag over the terrain to sculpt.
   - Hold `Shift` while dragging to swap **Raise** and **Lower**.
   - Adjust **Radius** (`m`) and **Strength** (`m/s`).
3. Keep **Objects Follow** turned on if you want buildings and props standing on the ground you sculpt to move up and down with the terrain automatically.
   Turn on **Plants** to preview grass, shrubs, and field trees moving with the ground.
4. If a map has more than one terrain piece, use the terrain selector dropdown on the toolbar to pick which terrain to edit.
5. To undo all sculpting back to the original terrain height, click **Reset Terrain** (this can also be undone with `Ctrl+Z`).
6. Click **Sculpt Terrain** again when finished to turn off the brush.

---

## Step 4: Paint terrain and add materials (`Paint Terrain`)

1. On the 3D viewport toolbar, click **Paint Terrain**.
   The paint toolbar row appears with the map's materials, **Add Material...**, **Texture**, and **Reset Paint**.
2. Select a material from the dropdown, set **Radius** and **Strength**, and drag the left mouse button across the terrain.
   - Hold `Shift` and click the terrain to pick the material under your cursor.
   - Each terrain tile supports up to **12 materials**. If a tile is full, the status label warns how many tiles could not take the material.
3. To bring in a terrain material from another game map:
   - Click **Add Material...**.
   - The **Terrain Materials of All Maps** window opens (on first use it reads the game's terrain materials once).
   - Search by map name, select one or more materials (`Ctrl` or `Shift` to multi-select), and click **Add**.
4. To add your own custom terrain material from image files:
   - In **Terrain Materials of All Maps**, set **Texture repeat (m)** (default `20.0`), then click **Add PNG/TGA Material...**.
   - Choose your color texture (`.png` or `.tga`), then choose your OpenGL normal texture (`.png` or `.tga`).
5. To export or swap textures on a terrain material already on the map, click **Texture** on the paint bar and choose **Save Colour as PNG...**, **Save Normal as PNG...**, **Replace Colour...**, **Replace Normal...**, **Reset Colour**, or **Reset Normal**.
6. To clear all paint edits, click **Reset Paint**.

![Paint Terrain active with Terrain Materials of All Maps dialog open](images/05_paint_terrain_materials.png)

---

## Step 5: Change object colors and textures (`Materials and Textures...`)

1. Select a native object in the 3D viewport.
2. At the top of **Inspector**, click **Materials and Textures...**.
   The **Materials** window opens and tells you how many objects on this map share the same model (**Used by N objects of this map; all of them change.**).
3. Choose the material slot from the top dropdown.
4. Adjust numeric parameters (such as diffuse color or roughness), or click **Replace...** next to a texture slot to load your own `.png` / `.tga` image.
   - Click **Save PNG...** to export the original texture so you can edit it in an image editor.
   - Click **Reset** next to any edited parameter or texture to restore its original value.
5. Click **Close** when done.

![Materials window showing shader parameters and texture previews](images/05_materials_dialog.png)

---

## Step 6: Add models from other maps (`All maps`)

1. Open the bottom **ASSETS** drawer and click **All maps**.
   You see searchable thumbnails of buildings, trees, street props, and scenery from across the game.
2. Filter by model name or map name in **Search models**.
3. Double-click a tile (or select it and click **Place**):
   - Move the mouse over the 3D terrain and left-click to place the model.
   - Hold `Shift` + left-click to keep placing more copies.
   - Press `R` or `Shift+R` to rotate in 15° steps.
   - Press `Esc` to exit placement mode.
4. To swap existing objects in place, select one or more objects in the 3D view, select a model in **All maps**, and click **Replace Selected**.
5. To mark an added model as a distant horizon backdrop (drawn 500 m to 20 km away), select it and toggle **Distant View (500 m - 20 km)** at the top of **Inspector**.

> [!NOTE]
> Custom static `.obj`/`.fbx` models placed in custom maps had their vertical texture coordinate (`V`) fixed in the current editor so textures match in-game. Rebuild older custom maps with the current editor (and undo any manual vertical texture flip you made earlier).

---

## Step 7: Change vegetation (`Set Vegetation...`, `Own Tree...`, and `Paint Vegetation...`)

1. To copy trees, shrubs, and grass from another game map onto your editable map, click **Terrain Tools > Set Vegetation...** to open **Set Map Vegetation**. (Current **Set Vegetation...** and **New Map** also copy tree stump collisions; on older maps, run **Set Vegetation...** again.)
2. Choose a source map, set **Density (0.1 - 1.0):**, and click **Apply Vegetation**.
   - Turn on **Replace painted vegetation layout (density / donor)** if you want to regenerate the layout.
   - Click **Load donor models** if you want to swap a grass atlas (`.png`/`.tga` 2048 x 512 with alpha, or matching DDS), small vegetation models, **Tree picture from far** (distant tree billboard), **Loose leaves, not the tree crown** (loose falling/floating leaves), or a custom compatible tree `.mdb` model. (A tree's crown leaves are part of its `.mdb` model; bone prefixes like `miki`/`eda` are only required when that species's game rule uses them, and the editor does not export game models to `.mdb`.) For your own custom tree model, use **Terrain Tools > Own Tree...** below instead.
3. To paint or erase installed plant groups locally—including every species copied by **Set Vegetation...** (even those not yet growing anywhere) as well as your **Own Tree** species—click **Terrain Tools > Paint Vegetation...**, pick a group (such as **Own tree: <Name>**, **Erase group**, or **Erase own trees**), and either use **Start Brush Drag** to drag across the terrain or set coordinates and click **Apply Area**.

### Add your own tree species (`Terrain Tools > Own Tree...`)

**Own Tree...** lets you add your own 3D tree model (`.obj` or `.fbx`) as a new plantable species alongside the game's trees without replacing any existing tree.

> [!NOTE]
> Prepare your model in **meters** with **Y up** as **one single object** using one material for the bark and one for the leaves, a leaf texture with transparency, a **Name** up to 40 characters, and at most **60,000 triangles** (game trees use up to about 2,000). Custom own trees do not sway in the wind yet and cannot be placed individually at a single exact coordinate like map props.

1. Click **Terrain Tools > Own Tree...** to open the **Own Tree** window.
2. In **Own trees in this map**, keep **New tree** selected to add a new species (or select a tree you added earlier to update it with **Replace Tree** or delete it and all its planted copies with **Remove Tree**).
3. Enter a **Name** (shown in **Paint Vegetation...**).
4. Click **Browse...** on **Tree model** to choose your `.obj` or `.fbx` file, and optionally pick a **Stump (optional)** model at the same scale (without a stump model, nothing remains when the tree is destroyed).
   The editor inspects the model and lists its materials, triangle count, and width.
5. For each material, check **Picture (leaves: with transparency)** and optionally **Normal map (optional)** using **Browse...**.
6. Review **Height (m)**, **Trunk width (m)**, **Trunk height (m)** (measured automatically to build trunk collision; adjust if needed), and **Picture from (m, 0 = automatic)** (distance where EDF6 switches to an auto-generated flat picture of the tree).
7. Click **Add Tree** (or **Replace Tree** when updating an existing species).
8. Open **Terrain Tools > Paint Vegetation...**, select **Own tree: <Name>** (or **Erase own trees**), and paint it onto your terrain, then rebuild via **Build Map Copy...**.

---

## Step 8: Build the Map Copy

> [!IMPORTANT]
> **Always save your scene (`Ctrl+S`) and run `Build Map Copy...` after editing.** Whenever you sculpt terrain or move, add, or delete objects, **Build Map Copy...** rebuilds collision and **NAV** so enemies and allies navigate around your changes properly.

1. Click **Build Map Copy...** in the top-right bar.
   The **Build Map Copy** dialog opens.

![Build Map Copy dialog](images/05_build_map_copy_dialog.png)

2. Enter a unique map name starting with `IG_` using only uppercase letters `A-Z`, digits `0-9`, and `_` (for example, `IG_HEIGEN507_EDIT1`).
   > [!WARNING]
   > Choose a new name each time you build, or pick a fresh folder—the editor refuses to overwrite an existing map copy under the same name.
3. Confirm the dialog and wait for the progress bar to finish.
   The editor writes the new map into `res://native_forks/<name>/` and shows a summary of moved, deleted, and copied objects, terrain edits, materials, foreign models, and **NAV** status.
4. Click **Create Mission on It** in the summary dialog to immediately start a mission on your new map copy (or click **OK** and attach it later via **EDF6 > New or Open Mission...** -> **Map Copy Folder...**).

## Next step

Learn how to build an entire map from scratch in [06. New maps](06_new_maps.md), or read about how navigation works in [07. NAV](07_nav.md).
