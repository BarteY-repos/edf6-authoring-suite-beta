# 11. Known limits

This chapter lists features that are intentionally unsupported, editor-only, or not tested in the game yet, and the known problems.

---

## Intentionally unsupported

- **Scaling existing game map objects**: map placement files in **EARTH DEFENSE FORCE 6** do not store an object scale field. You can move, rotate, duplicate, and delete objects, and edit their materials/textures, but their size stays fixed.
- **Sculpting non-Field ground (MDB ground)**: maps whose ground is made only of static 3D model meshes rather than Field terrain cannot be sculpted with **Sculpt Terrain**; the editor blocks this to avoid broken collision.
- **Per-language Mission Pack names or pack images**: a pack inside a Bundle has one shared display name (`name`), not separate translated pack titles or pack icons per game language.
- **Adding custom DLL plugins to a Bundle from the editor UI**: the editor packages missions, maps, and native resources, not custom native DLL plugins.
- **Using `Edit Map` / `New Map...` from inside a `.zip` or `Program Files`**: the editor must be unpacked to a writable folder with `python`, `tools`, and `ModPlatform` alongside `EDF6AuthoringSuite.exe`.

---

## Practical rules and constraints

- **Two copies of the same game map in one pack**: you can include two copies of the same base map in one **pack** only as long as their unchanged shared files are identical. If two copies modify shared terrain files differently, put the second copy in its own pack—a separate Bundle is not needed.
- **Per-tile paint limit**: each terrain tile supports up to **12 materials**.
- **Mission thumbnails**: must be **DXT1 `.dds`** images sized **440 x 220** pixels, and require **Mod Platform 1.1.0** or newer.
- **Mode descriptions in game**: a pack's **Selected pack: game mode description (optional)** field supports one shared description (up to 500 characters) across all languages and both offline and online modes, and requires **Mod Platform 1.1.0** or newer. If you leave it empty (or use **Mod Platform 1.0.0**), **Mod Platform** shows a fallback description instead (in **1.0.0**, the default campaign description).
- **Custom own trees (`Own Tree...`)**: trees added via **Terrain Tools > Own Tree...** (up to 60,000 triangles, 40-character name, single object in meters with Y up and separate bark/leaf materials) do not sway in the wind yet and cannot be placed individually at exact coordinates like map props.
- **Legacy `Expert Source` and `MISSION.AC` code editing**: raw `MISSION.AC` editing is for advanced users; visual mission tools cannot edit raw script text directly once a mission is switched to **Expert Source** until you discard the expert fork.

---

## Not tested in the game

The main features in this guide were played in **EARTH DEFENSE FORCE 6**. These points were not:

- **Online play with two PCs**, including online mode descriptions. Everyone in the room needs the same Bundle and the same **Mod Platform**.
- **Titles and descriptions in other game languages** than the one used for testing (Japanese text does show). An empty language uses `Display Title`.
- **Own tree crowns as an MDB model** in **Set Vegetation...** (trees made with **Own Tree...** were played).
- **Two differently modified copies of one map in the same pack**. Put each in its own pack.
- **Weapon mods** through **Mod Platform**.
- **Removing Mod Platform** or going back to an older version.

## Known problems

- **Androids and routes**: small and medium androids never walk a route, big ones only with **Active** off. See [04. Missions](04_missions.md#routes-and-waypoints).
- **Destructible objects in a Map Source** (**Enable Destructible**): this release has no textures for them, so the build stops with a message. Breakable objects of the game keep working in a **Map Copy**.
- **Own weapon, armor and enemy limits** are set for a whole pack, not for one mission, and need **Mod Platform 1.2.1**. An older version ignores them without a message, and the pack plays with the campaign's limits. Tested in the game on one PC; not tested with two players. See [08. Bundles and sharing](08_bundles_and_sharing.md#weapon-armor-and-enemy-limits-of-a-pack).
- **Donor `CONFIG.SGO` of a pack** (advanced settings): every player then needs the mission list of the mod the file comes from in `Mods\MISSION`. Without it the game does not start while the Bundle is installed. Use it only for your own tests.
- **Rare shutdown crash (`0xC0000374`)**: closing the editor sometimes records this Windows error (cause unknown). Save before closing; no project was damaged by it so far.
- **Maps made or expanded with an older beta** can have wrong ground collision. Make them again with this version. **Bundles with routes** must be published again.
