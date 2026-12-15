# EDF6 Authoring Suite (Beta 0.9)

A map and mission editor for **EARTH DEFENSE FORCE 6** on PC. No scripting needed. You need your own copy of the game.

**Back up your save before you play modded missions.**

## What you can do

- **Edit game maps** as new copies: move, duplicate and delete objects, sculpt and paint the terrain, change textures and vegetation, add models from other maps. Walking paths (NAV) are rebuilt for you.
- **Make new maps**: open terrain or caves, with weather, plants, your own trees (OBJ/FBX) and NAV.
- **Make missions** on game maps or your own: waves, areas, events, routes. You can also open and change missions of the game.
- **Share them** as one Bundle with its own game modes, descriptions and mission pictures.
- **Try them in the game** with **Stage Test**, then put your mods back as they were with **Finish Test**.

## New in 0.9

- Story subtitles: your own text in a black or white story window, line by line, without a recording.
- Listen to the game's voices, music and effects in the editor and pick them for an action.
- Your own sky, fog and light profiles for the editor, and **View Light** for dark maps and caves.
- A cave brush that moves only the wall under the cursor.
- **Export Heights** and **Import Heights** for terrain (EXR in metres, or R16).
- A campaign view of a Bundle, a check of its files, plugin DLLs in a Bundle, and faster Publish.
- Copies of a model with their own textures keep the model's collision.

**Beta 0.8 projects are not supported in 0.9.** Keep 0.8 for your old projects and start new ones in 0.9.

## Install

1. Download the zip from [Releases](../../releases) and unpack all of it to a normal folder, not Program Files.
2. To play your missions, copy the contents of `ModPlatform\game_files` into the game folder, with the game closed. This is EDF6 Mod Platform 1.2.3. Skip it if you already have 1.2.3. The editor itself works without it: you can make, check and publish maps and missions first.
3. Start `EDF6AuthoringSuite.exe`. Windows may warn about it because the file is not signed: **More info > Run anyway**.
4. Read the [guide](../../wiki); the zip has it too, in `Guide`. [Chapter 3](../../wiki/03-Your-first-mission-in-the-game) takes you to your first mission in the game.

You need 64-bit Windows 10 or 11 and a graphics card with Vulkan.

## Not tested yet

- The editor on other computers. So far it has run on one Windows 10 PC.
- Online play with two PCs. Everyone in the room needs the same Bundle and the same Mod Platform version.
- Mission titles and descriptions in every game language.
- Weapon mods through Mod Platform.
- Removing Mod Platform or going back to an older version.

## Known problems

- Small and medium androids never walk a route. Big ones do only with **Active** off.
- Windows sometimes records error `0xC0000374` when the editor closes. Save before you close it.
- Own trees do not sway in the wind.
- Own weapon, armor and enemy limits work for a whole pack of a Bundle, not for one mission. They need Mod Platform 1.2.1 or newer (an older one ignores them). Tested in the game on one PC, not with two players.

All limits are in [Known limits](../../wiki/11-Known-limits). When you report a problem, add the text from **EDF6 > Open Tool Log**, and `EDF6ModLoader.log` from the game folder if it happened in the game.

## Related projects

The editor is one of three projects that work together:

| Project | What it is for |
|---|---|
| **EDF6 Authoring Suite** (this one) | Make maps, missions and Bundles. |
| [EDF6 Mod Platform](https://github.com/BarteY-repos/EDF6-Mod-Platform) | The loader that puts your Bundles into the game: mission packs, maps, texts and pictures. The zip of the editor already has it. |
| [EDF Technical Knowledge Wiki](https://bartey-repos.github.io/edf-technical-knowledge-wiki/) ([source](https://github.com/BarteY-repos/edf-technical-knowledge-wiki)) | What is known about the game files and the engine of EDF 4.1, 5 and 6. The editor is built on this research. |

## Source

The source of the editor and its map tools is in this repository, except five small files that only the zip has. [BUILD.md](BUILD.md) shows how to build it on Godot 4.7.2.

## Thanks

In no particular order - BlueAmulet, Ktaro, hajisensai, AUK233, KittopiaCreator, FevGrave, SwordStrike and Novae: a massive thank you for your tools, research and help. This release wouldn't be possible without you.
I am sure I have forgotten a few people. If you feel you should be on this list, please let me know. You are most likely right.

## License

[MIT](LICENSE). Third-party software is listed in [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt); its license texts are in the zip. This is an unofficial fan project, not made or endorsed by the makers of the game.
