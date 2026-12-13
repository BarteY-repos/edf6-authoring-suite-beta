from __future__ import annotations
import argparse, contextlib, io, os, shutil, tempfile, uuid
from pathlib import Path

PRODUCT_NAME = 'EDF6 Authoring Suite'
NATIVE_MARKER = '// EDF6 Authoring Suite native product host R36R30.'
MAIN_SCREEN_MARKER = '// EDF6 Authoring Suite native main-screen labels R36R30.'
BRANDING_MARKER = '// EDF6 Authoring Suite branded shell: dedicated host project owns the window title.'


EDITOR_CORE_FILES = ('editor_node.cpp', 'editor_main_screen.cpp', 'scene/scene_tree_editor.cpp')


def atomic_replace_source(target: Path, content: str | bytes) -> None:
    """Write a complete C++ replacement beside its original, then atomically swap."""
    if not target.is_file() or target.is_symlink():
        raise OSError(f'Refusing unsafe or missing source target: {target}')
    # Keep the sibling name shorter than editor_node.cpp for legacy Windows
    # path limits. Exclusive creation ensures we only remove our own stage.
    staged = target.with_name('.e6w-' + uuid.uuid4().hex[:8])
    owned = False
    try:
        if isinstance(content, str):
            with staged.open('x', encoding='utf-8') as stream:
                owned = True
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        else:
            with staged.open('xb') as stream:
                owned = True
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        shutil.copymode(target, staged)  # not the date: SCons skips a file whose date did not change
        staged.replace(target)
    finally:
        if owned and staged.exists() and not staged.is_symlink():
            staged.unlink()


def replace_exact(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise SystemExit(f'Refusing {label}: expected exact Godot 4.7.2 anchor once, found {count}.')
    return text.replace(old, new, 1)


def patch_editor_node(editor_node: Path, package_root: Path) -> None:
    text = editor_node.read_text(encoding='utf-8')

    backup_dir = package_root / 'PRE_CURRENT_EDITOR_CORE_BACKUP'
    backup_file = backup_dir / 'editor_node.cpp'
    if not backup_file.exists():
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(editor_node, backup_file)
        print('Backed up pre-current editor core:', backup_file)

    # Upgrade-safe branded title. R36R25+ trees may already carry the older marker.
    original_title = 'DisplayServer::get_singleton()->window_set_title(title + String(" - ") + GODOT_VERSION_NAME);'
    legacy_branded_title = '''// EDF6 Authoring Suite branded shell: dedicated host project owns the window title.\n\tif (appname == "EDF6 Authoring Suite") {\n\t\tDisplayServer::get_singleton()->window_set_title(title);\n\t} else {\n\t\tDisplayServer::get_singleton()->window_set_title(title + String(" - ") + GODOT_VERSION_NAME);\n\t}'''
    previous_branded_title = '''// EDF6 Authoring Suite branded shell: dedicated host project owns the window title.\n\tif (appname == "EDF6 Authoring Suite") {\n\t\tDisplayServer::get_singleton()->window_set_title(String("EDF6 Authoring Suite"));\n\t} else {\n\t\tDisplayServer::get_singleton()->window_set_title(title + String(" - ") + GODOT_VERSION_NAME);\n\t}'''
    current_branded_title = '''// EDF6 Authoring Suite branded shell: dedicated host project owns the window title.\n\tif (appname == "EDF6 Authoring Suite") {\n\t\tDisplayServer::get_singleton()->window_set_title(String("EDF6 Authoring Suite"));\n\t} else {\n\t\tDisplayServer::get_singleton()->window_set_title(title + String(" - EDF6 Authoring Suite"));\n\t}'''
    if current_branded_title not in text:
        older = next((t for t in (previous_branded_title, legacy_branded_title) if t in text), None)
        if older:
            text = text.replace(older, current_branded_title, 1)
            print('Upgraded branded editor title to clean Mission Studio title:', editor_node)
        else:
            text = replace_exact(text, original_title, current_branded_title, 'window-title patch')

    if NATIVE_MARKER not in text:
        helper_anchor = 'static const String EDITOR_NODE_CONFIG_SECTION = "EditorNode";'
        helper = '''static const String EDITOR_NODE_CONFIG_SECTION = "EditorNode";\n\n// EDF6 Authoring Suite native product host R36R30.\n// The dedicated host project uses Godot editor internals directly, but owns its\n// dock topology and layout persistence instead of repairing stock layout after startup.\nstatic bool _edf6_mission_studio_product_mode() {\n\tProjectSettings *settings = ProjectSettings::get_singleton();\n\treturn settings && String(settings->get_setting("application/config/name", String())) == "EDF6 Authoring Suite";\n}\n\nstatic String _edf6_mission_studio_layout_filename() {\n\treturn _edf6_mission_studio_product_mode() ? String("edf6_mission_studio_layout.cfg") : String("editor_layout.cfg");\n}'''
        text = replace_exact(text, helper_anchor, helper, 'native-host helper insertion')

        # Layout persistence is now a native host concern and is isolated from the
        # ordinary Godot project editor layout. This deliberately replaces every
        # EditorNode project-layout access in exact 4.7.2-stable.
        layout_literal = 'EditorPaths::get_singleton()->get_project_settings_dir().path_join("editor_layout.cfg")'
        count = text.count(layout_literal)
        if count < 3:
            raise SystemExit(f'Refusing native layout patch: expected >=3 editor_layout.cfg anchors, found {count}.')
        text = text.replace(layout_literal, 'EditorPaths::get_singleton()->get_project_settings_dir().path_join(_edf6_mission_studio_layout_filename())')

        scene_anchor = '''\tmemnew(SceneTreeDock(scene_root, editor_selection, editor_data));\n\teditor_dock_manager->add_dock(SceneTreeDock::get_singleton());'''
        scene_new = '''\tmemnew(SceneTreeDock(scene_root, editor_selection, editor_data));\n\tif (_edf6_mission_studio_product_mode()) {\n\t\tSceneTreeDock::get_singleton()->set_default_slot(EditorDock::DOCK_SLOT_RIGHT_UL);\n\t\tSceneTreeDock::get_singleton()->set_title("SCENE TREE");\n\t}\n\teditor_dock_manager->add_dock(SceneTreeDock::get_singleton());'''
        text = replace_exact(text, scene_anchor, scene_new, 'SceneTree native slot')

        inspector_anchor = '''\tmemnew(InspectorDock(editor_data));\n\teditor_dock_manager->add_dock(InspectorDock::get_singleton());'''
        inspector_new = '''\tmemnew(InspectorDock(editor_data));\n\tif (_edf6_mission_studio_product_mode()) {\n\t\tInspectorDock::get_singleton()->set_default_slot(EditorDock::DOCK_SLOT_RIGHT_BL);\n\t\tInspectorDock::get_singleton()->set_title("INSPECTOR");\n\t}\n\teditor_dock_manager->add_dock(InspectorDock::get_singleton());'''
        text = replace_exact(text, inspector_anchor, inspector_new, 'Inspector native slot')

        stock_layout = '''\t{\n\t\tconst String scene_key = SceneTreeDock::get_singleton()->get_effective_layout_key();\n\t\tconst String import_key = ImportDock::get_singleton()->get_effective_layout_key();\n\t\tdefault_layout->set_value(docks_section, "dock_3", vformat("%s,%s", scene_key, import_key));\n\t\tdefault_layout->set_value(docks_section, "dock_3_selected_tab_idx", 0);\n\t}\n\t{\n\t\tconst String filesystem_key = filesystem_dock->get_effective_layout_key();\n\t\tconst String history_key = history_dock->get_effective_layout_key();\n\t\tdefault_layout->set_value(docks_section, "dock_4", vformat("%s,%s", filesystem_key, history_key));\n\t\tdefault_layout->set_value(docks_section, "dock_4_selected_tab_idx", 0);\n\t}\n\t{\n\t\tconst String inspector_key = InspectorDock::get_singleton()->get_effective_layout_key();\n\t\tconst String signals_key = SignalsDock::get_singleton()->get_effective_layout_key();\n\t\tconst String groups_key = GroupsDock::get_singleton()->get_effective_layout_key();\n\t\tdefault_layout->set_value(docks_section, "dock_5", vformat("%s,%s,%s", inspector_key, signals_key, groups_key));\n\t\tdefault_layout->set_value(docks_section, "dock_5_selected_tab_idx", 0);\n\t}'''
        native_layout = '''\tif (_edf6_mission_studio_product_mode()) {\n\t\t// Native Mission Studio topology. Mission Tools is registered by the compiled\n\t\t// module into LEFT_UL; core-owned SceneTree/Inspector start in their product\n\t\t// positions before any persisted layout is loaded. Stock diagnostics remain\n\t\t// instantiated for Developer UI, but do not share the primary product slots.\n\t\tconst String scene_key = SceneTreeDock::get_singleton()->get_effective_layout_key();\n\t\tconst String inspector_key = InspectorDock::get_singleton()->get_effective_layout_key();\n\t\tconst String import_key = ImportDock::get_singleton()->get_effective_layout_key();\n\t\tconst String filesystem_key = filesystem_dock->get_effective_layout_key();\n\t\tconst String history_key = history_dock->get_effective_layout_key();\n\t\tconst String signals_key = SignalsDock::get_singleton()->get_effective_layout_key();\n\t\tconst String groups_key = GroupsDock::get_singleton()->get_effective_layout_key();\n\t\tdefault_layout->set_value(docks_section, "dock_2", vformat("%s,%s,%s", import_key, filesystem_key, history_key));\n\t\tdefault_layout->set_value(docks_section, "dock_5", scene_key);\n\t\tdefault_layout->set_value(docks_section, "dock_6", inspector_key);\n\t\tdefault_layout->set_value(docks_section, "dock_8", vformat("%s,%s", signals_key, groups_key));\n\t\tdefault_layout->set_value(docks_section, "dock_5_selected_tab_idx", 0);\n\t\tdefault_layout->set_value(docks_section, "dock_6_selected_tab_idx", 0);\n\t} else {\n\t\t{\n\t\t\tconst String scene_key = SceneTreeDock::get_singleton()->get_effective_layout_key();\n\t\t\tconst String import_key = ImportDock::get_singleton()->get_effective_layout_key();\n\t\t\tdefault_layout->set_value(docks_section, "dock_3", vformat("%s,%s", scene_key, import_key));\n\t\t\tdefault_layout->set_value(docks_section, "dock_3_selected_tab_idx", 0);\n\t\t}\n\t\t{\n\t\t\tconst String filesystem_key = filesystem_dock->get_effective_layout_key();\n\t\t\tconst String history_key = history_dock->get_effective_layout_key();\n\t\t\tdefault_layout->set_value(docks_section, "dock_4", vformat("%s,%s", filesystem_key, history_key));\n\t\t\tdefault_layout->set_value(docks_section, "dock_4_selected_tab_idx", 0);\n\t\t}\n\t\t{\n\t\t\tconst String inspector_key = InspectorDock::get_singleton()->get_effective_layout_key();\n\t\t\tconst String signals_key = SignalsDock::get_singleton()->get_effective_layout_key();\n\t\t\tconst String groups_key = GroupsDock::get_singleton()->get_effective_layout_key();\n\t\t\tdefault_layout->set_value(docks_section, "dock_5", vformat("%s,%s,%s", inspector_key, signals_key, groups_key));\n\t\t\tdefault_layout->set_value(docks_section, "dock_5_selected_tab_idx", 0);\n\t\t}\n\t}'''
        text = replace_exact(text, stock_layout, native_layout, 'native default dock topology')

    atomic_replace_source(editor_node, text)
    print('Patched native Mission Studio host policy:', editor_node)


def patch_editor_main_screen(editor_main_screen: Path, package_root: Path) -> None:
    text = editor_main_screen.read_text(encoding='utf-8')

    backup_dir = package_root / 'PRE_CURRENT_EDITOR_CORE_BACKUP'
    backup_file = backup_dir / 'editor_main_screen.cpp'
    if not backup_file.exists():
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(editor_main_screen, backup_file)
        print('Backed up pre-current main-screen core:', backup_file)

    if MAIN_SCREEN_MARKER in text:
        print('Native Mission Studio main-screen labels already installed:', editor_main_screen)
        return

    include_anchor = '#include "core/io/config_file.h"'
    include_new = '#include "core/io/config_file.h"\n#include "core/config/project_settings.h"'
    text = replace_exact(text, include_anchor, include_new, 'main-screen ProjectSettings include')

    helper_anchor = '#include "scene/gui/button.h"\n'
    helper = '''#include "scene/gui/button.h"

// EDF6 Authoring Suite native main-screen labels R36R30.
// Plugin identity stays upstream-compatible (3D/Script/etc.); only the dedicated
// product host gets author-facing names. This lets Mission Studio reuse the real
// Node3DEditor and ScriptEditor instead of wrapping replacement editors around them.
static bool _edf6_mission_studio_main_screen_mode() {
\tProjectSettings *settings = ProjectSettings::get_singleton();
\treturn settings && String(settings->get_setting("application/config/name", String())) == "EDF6 Authoring Suite";
}

static String _edf6_mission_studio_main_screen_label(const String &p_plugin_name) {
\tif (!_edf6_mission_studio_main_screen_mode()) {
\t\treturn p_plugin_name;
\t}
\tif (p_plugin_name == "3D") {
\t\treturn "World 3D";
\t}
\tif (p_plugin_name == "Script") {
\t\treturn "Mission AC";
\t}
\tif (p_plugin_name == "2D") {
\t\treturn "Build/Test";
\t}
\treturn p_plugin_name;
}
'''
    text = replace_exact(text, helper_anchor, helper, 'main-screen helper insertion')

    text = replace_exact(text, '\t\tif (buttons[i]->get_text() == p_name) {', '\t\tif (String(buttons[i]->get_name()) == p_name || buttons[i]->get_text() == p_name) {', 'main-screen select_by_name identity preservation')
    text = replace_exact(text, '\t\tif (button->get_text() == "Script") {', '\t\tif (String(button->get_name()) == "Script") {', 'main-screen Script identity preservation')
    text = replace_exact(text, '\t\tif (button->get_text() == selected_plugin->get_plugin_name()) {', '\t\tif (String(button->get_name()) == selected_plugin->get_plugin_name()) {', 'main-screen selected-plugin identity preservation')
    text = replace_exact(text, '\ttb->set_text(p_editor->get_plugin_name());', '\ttb->set_text(_edf6_mission_studio_main_screen_label(p_editor->get_plugin_name()));', 'main-screen author-facing label')
    text = replace_exact(text, '\t\tif (p_editor->get_plugin_name() == buttons[i]->get_text()) {', '\t\tif (p_editor->get_plugin_name() == String(buttons[i]->get_name())) {', 'main-screen removal identity preservation')

    atomic_replace_source(editor_main_screen, text)
    print('Patched native Mission Studio main-screen labels:', editor_main_screen)


SHADER_DEFS = [
    ('edf6_common.gdshader', 'SHADER_COMMON'),
    ('edf6_common_clip.gdshader', 'SHADER_COMMON_CLIP'),
    ('edf6_common_light.gdshader', 'SHADER_COMMON_LIGHT'),
    ('edf6_water.gdshader', 'SHADER_WATER'),
    ('edf6_native_cutout_limited_preview.gdshader', 'SHADER_NATIVE_CUTOUT_LIMITED'),
    ('edf6_actual_building_limited_preview.gdshader', 'SHADER_ACTUAL_BUILDING_LIMITED'),
    ('edf6_build_basic_nc_preview.gdshader', 'SHADER_BUILD_BASIC_NC'),
    ('edf6_lod_cc_preview.gdshader', 'SHADER_LOD_CC'),
    ('edf6_farmap_preview.gdshader', 'SHADER_FARMAP'),
    ('edf6_parallax_preview.gdshader', 'SHADER_PARALLAX'),
    ('edf6_dirt_scroll_preview.gdshader', 'SHADER_DIRT_SCROLL'),
    ('edf6_signboard_preview.gdshader', 'SHADER_SIGNBOARD'),
    ('edf6_build_window_preview.gdshader', 'SHADER_BUILD_WINDOW'),
    ('edf6_glass_preview.gdshader', 'SHADER_GLASS'),
    ('edf6_legacy_build_simple.gdshader', 'SHADER_LEGACY_BUILD_SIMPLE'),
    ('edf6_legacy_build_simple_alpha.gdshader', 'SHADER_LEGACY_BUILD_SIMPLE_ALPHA'),
    ('edf6_legacy_field_basic.gdshader', 'SHADER_LEGACY_FIELD_BASIC'),
    ('edf6_legacy_object_noao.gdshader', 'SHADER_LEGACY_OBJECT_NOAO'),
    ('edf6_noao_dirt_limited_preview.gdshader', 'SHADER_NOAO_DIRT_LIMITED'),
    ('edf6_tree_cutout_limited_preview.gdshader', 'SHADER_TREE_CUTOUT_LIMITED'),
    ('edf6_legacy_object_noao_light.gdshader', 'SHADER_LEGACY_OBJECT_NOAO_LIGHT'),
    ('edf6_legacy_object_noccao.gdshader', 'SHADER_LEGACY_OBJECT_NOCCAO'),
    ('edf6_field_preview.gdshader', 'SHADER_FIELD'),
    ('edf6_research_common.gdshader', 'SHADER_RESEARCH_COMMON'),
]

EXPECTED_PROFILES = {
    'snd_BRDF_Map_Common': 'edf6_common.gdshader',
    'snd_BRDF_Map_Common_Clip': 'edf6_common_clip.gdshader',
    'snd_BRDF_Map_Common_Light': 'edf6_common_light.gdshader',
    'snd_BRDF_Map_Water': 'edf6_water.gdshader',
    'snd_BRDF_Map_Build_Basic_NC': 'edf6_build_basic_nc_preview.gdshader',
    'snd_Map_Build_NoOcc': 'edf6_actual_building_limited_preview.gdshader',
    'snd_Map_Build_Basic_NC': 'edf6_actual_building_limited_preview.gdshader',
    'snd_Map_Build_Basic': 'edf6_actual_building_limited_preview.gdshader',
    'snd_Map_Object_NoAO_Clip': 'edf6_native_cutout_limited_preview.gdshader',
    'snd_Map_Simple_Clip': 'edf6_native_cutout_limited_preview.gdshader',
    'snd_BRDF_Map_LOD_CC': 'edf6_lod_cc_preview.gdshader',
    'snd_FarMap_Simple': 'edf6_farmap_preview.gdshader',
    'snd_BRDF_Map_Build_Para_NC': 'edf6_parallax_preview.gdshader',
    'snd_BRDF_Map_Build_DirtScroll': 'edf6_dirt_scroll_preview.gdshader',
    'snd_BRDF_Map_Signboard_Pattern': 'edf6_signboard_preview.gdshader',
    'snd_BRDF_Map_Build_Window': 'edf6_build_window_preview.gdshader',
    'snd_Map_Build_Window': 'edf6_glass_preview.gdshader',
    'snd_Map_Object_Glass': 'edf6_glass_preview.gdshader',
    'snd_Map_Build_Simple': 'edf6_legacy_build_simple.gdshader',
    'snd_Map_Build_Simple_Alpha': 'edf6_legacy_build_simple_alpha.gdshader',
    'snd_Map_Field_Basic': 'edf6_legacy_field_basic.gdshader',
    'snd_Map_Object_NoAO': 'edf6_legacy_object_noao.gdshader',
    'snd_Map_Object_NoAO_Dirt': 'edf6_noao_dirt_limited_preview.gdshader',
    'snd_Map_Tree': 'edf6_tree_cutout_limited_preview.gdshader',
    'snd_Map_Object_NoAO_Light': 'edf6_legacy_object_noao_light.gdshader',
    'snd_Map_Object_NoCCAO': 'edf6_legacy_object_noccao.gdshader',
    'EDF6_FIELD_PREVIEW': 'edf6_field_preview.gdshader',
    'EDF6_COMMON_RESEARCH_PREVIEW': 'edf6_research_common.gdshader',
}


def patch_scene_tree_editor(scene_tree_editor: Path, package_root: Path) -> None:
    """Scroll to a tree item by its id, as the same file already does elsewhere.

    Godot 4.7.2 queues `scroll_to_item` with a plain pointer. EDF6 commands that reload a map switch scenes twice before
    the queue runs; the item is gone by then and the editor crashed (2026-12-13, 3 of 3 with 40 selected nodes).
    """
    text = scene_tree_editor.read_text(encoding='utf-8')
    pairs = [('callable_mp(tree, &Tree::scroll_to_item).call_deferred(last_selected, false);',
              'callable_mp(this, &SceneTreeEditor::_tree_scroll_to_item).call_deferred(last_selected->get_instance_id());'),
             ('callable_mp(tree, &Tree::scroll_to_item).call_deferred(Variant(p_parent), false);',
              'callable_mp(this, &SceneTreeEditor::_tree_scroll_to_item).call_deferred(p_parent->get_instance_id());')]
    if all(new in text for _old, new in pairs):
        return
    backup_file = package_root / 'PRE_CURRENT_EDITOR_CORE_BACKUP' / 'scene_tree_editor.cpp'
    if not backup_file.exists():
        backup_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(scene_tree_editor, backup_file)
    for old, new in pairs:
        text = replace_exact(text, old, new, 'scene tree scroll patch')
    atomic_replace_source(scene_tree_editor, text)
    print('Installed safe scene tree scrolling:', scene_tree_editor)


def sync_packaged_shaders(package_root: Path) -> Path:
    shaders_dir = package_root / 'addons' / 'edf6_shader_preview' / 'shaders'
    cpp_file = package_root / 'overlay' / 'modules' / 'edf6_mission_studio' / 'core' / 'edf6_packaged_shaders.cpp'
    if not shaders_dir.is_dir() or not cpp_file.is_file():
        raise SystemExit('Refusing shader sync: addon shader directory or native packaged-shader source is missing.')
    missing = [filename for filename, _ in SHADER_DEFS if not (shaders_dir / filename).is_file()]
    if missing:
        raise SystemExit('Refusing shader sync: required addon shader(s) missing: ' + ', '.join(missing))

    lines = [
        '#include "edf6_packaged_shaders.h"',
        '',
        '#include "core/io/file_access.h"',
        '#include "core/templates/hash_map.h"',
        '',
        'namespace EDF6PackagedShaders {',
        '',
    ]
    for filename, var_name in SHADER_DEFS:
        s_path = shaders_dir / filename
        content = s_path.read_text(encoding='utf-8').replace('\r\n', '\n')
        lines.append(f'static const char *{var_name} = R"SHADER_CODE({content})SHADER_CODE";')
        lines.append('')

    lines.extend([
        'static const HashMap<String, String> &get_profiles() {',
        '    static HashMap<String, String> profiles;',
        '    if (profiles.is_empty()) {',
    ])
    for k, v in EXPECTED_PROFILES.items():
        lines.append(f'        profiles["{k}"] = "{v}";')
    lines.extend([
        '    }',
        '    return profiles;',
        '}',
        '',
        'String profile_for_shader(const String &p_native_shader_name) {',
        '    const HashMap<String, String> &profiles = get_profiles();',
        '    if (profiles.has(p_native_shader_name)) {',
        '        return profiles[p_native_shader_name];',
        '    }',
        '    return String();',
        '}',
        '',
        'bool is_shader_supported(const String &p_native_shader_name) {',
        '    return !profile_for_shader(p_native_shader_name).is_empty();',
        '}',
        '',
        'String get_shader_source(const String &p_shader_or_profile_name) {',
        '    String filename = p_shader_or_profile_name;',
        '    if (!filename.ends_with(".gdshader")) {',
        '        filename = profile_for_shader(p_shader_or_profile_name);',
        '    }',
        '    if (filename.is_empty()) {',
        '        return String();',
        '    }',
        '',
        '    // Check if an unpacked/installed addon shader exists in the project',
        '    const String res_path = "res://addons/edf6_shader_preview/shaders/" + filename;',
        '    if (FileAccess::exists(res_path)) {',
        '        Ref<FileAccess> fa = FileAccess::open(res_path, FileAccess::READ);',
        '        if (fa.is_valid()) {',
        '            return fa->get_as_text();',
        '        }',
        '    }',
        '',
        '    // Default compiled-in shader authority',
    ])
    for filename, var_name in SHADER_DEFS:
        lines.append(f'    if (filename == "{filename}") return String({var_name});')

    lines.extend([
        '',
        '    return String();',
        '}',
        '',
        '} // namespace EDF6PackagedShaders',
        ''
    ])

    code = '\n'.join(lines)
    atomic_replace_source(cpp_file, code)
    print('Synchronized packaged shader authority:', cpp_file)
    return cpp_file


def check_packaged_shaders_parity(package_root: Path) -> bool:
    shaders_dir = package_root / 'addons' / 'edf6_shader_preview' / 'shaders'
    cpp_file = package_root / 'overlay' / 'modules' / 'edf6_mission_studio' / 'core' / 'edf6_packaged_shaders.cpp'
    if not shaders_dir.is_dir() or not cpp_file.is_file():
        print(f'Parity check failed: shaders directory or {cpp_file.name} missing.')
        return False
    cpp_text = cpp_file.read_text(encoding='utf-8').replace('\r\n', '\n')
    for filename, var_name in SHADER_DEFS:
        s_path = shaders_dir / filename
        if not s_path.is_file():
            print(f'Parity check failed: addon shader missing: {filename}')
            return False
        addon_body = s_path.read_text(encoding='utf-8').replace('\r\n', '\n').strip()
        marker = f'static const char *{var_name} = R"SHADER_CODE('
        start = cpp_text.find(marker)
        if start == -1:
            print(f'Parity check failed: {var_name} definition missing in {cpp_file.name}')
            return False
        start += len(marker)
        end = cpp_text.find(')SHADER_CODE";', start)
        if end == -1:
            print(f'Parity check failed: unterminated {var_name} literal in {cpp_file.name}')
            return False
        embedded_body = cpp_text[start:end].strip()
        if addon_body != embedded_body:
            print(f'Parity check failed: shader body mismatch between {filename} and {var_name}')
            return False
    for k, v in EXPECTED_PROFILES.items():
        expected_line = f'profiles["{k}"] = "{v}";'
        if expected_line not in cpp_text:
            print(f'Parity check failed: missing profile mapping: {expected_line}')
            return False
    return True


def preflight_editor_core(root: Path) -> None:
    """Validate all core patch anchor sets without touching the target tree."""
    with tempfile.TemporaryDirectory(prefix='edf6-editor-preflight-') as temporary:
        scratch = Path(temporary)
        for filename in EDITOR_CORE_FILES:
            src = root / 'editor' / filename
            if not src.is_file():
                raise SystemExit(f'Refusing install: editor core file missing: {src}')
            shutil.copy2(src, scratch / src.name)
        # Existing patchers perform the actual validation and only write to the
        # temporary copies and temporary backup folder during this dry run.
        with contextlib.redirect_stdout(io.StringIO()):
            patch_editor_node(scratch / 'editor_node.cpp', scratch)
            patch_editor_main_screen(scratch / 'editor_main_screen.cpp', scratch)
            patch_scene_tree_editor(scratch / 'scene_tree_editor.cpp', scratch)


def main() -> int:
    ap = argparse.ArgumentParser(description='Install EDF6 Authoring Suite native host/module into Godot 4.7.2-stable')
    ap.add_argument('godot_source', nargs='?', type=Path, default=None)
    ap.add_argument('--force', action='store_true')
    shader_action = ap.add_mutually_exclusive_group()
    shader_action.add_argument('--sync-shaders', action='store_true', help='Deterministically synchronize packaged shaders in module from addons/edf6_shader_preview/shaders')
    shader_action.add_argument('--check-shaders', action='store_true', help='Read-only check of all packaged shader bodies and profile mappings; does not require Godot')
    a = ap.parse_args()

    package_root = Path(__file__).resolve().parent
    if a.sync_shaders:
        sync_packaged_shaders(package_root)
        return 0
    if a.check_shaders:
        if not check_packaged_shaders_parity(package_root):
            return 1
        print(f'Packaged shader parity PASS: {len(SHADER_DEFS)} shader bodies and all profile mappings.')
        return 0

    if a.godot_source is None:
        ap.error('godot_source is required unless --sync-shaders or --check-shaders is specified')

    root = a.godot_source.resolve()
    version = root / 'version.py'
    if not version.is_file():
        raise SystemExit('Not a Godot source root: version.py missing')
    txt = version.read_text(encoding='utf-8')
    required = ['major = 4', 'minor = 7', 'patch = 2', 'status = "stable"']
    if not all(x in txt for x in required):
        raise SystemExit('Refusing source tree that is not Godot 4.7.2-stable')

    if not check_packaged_shaders_parity(package_root):
        raise SystemExit('Refusing install: packaged shader authority parity check failed.')

    src = package_root / 'overlay' / 'modules' / 'edf6_mission_studio'
    dst = root / 'modules' / 'edf6_mission_studio'
    modules_dir = dst.parent
    if not src.is_dir() or not modules_dir.is_dir():
        raise SystemExit('Refusing install: native module source or target modules directory missing')
    if modules_dir.is_symlink() or (hasattr(modules_dir, 'is_junction') and modules_dir.is_junction()):
        raise SystemExit('Refusing install: target modules directory is a link/junction')
    if dst.is_symlink() or (hasattr(dst, 'is_junction') and dst.is_junction()):
        raise SystemExit('Refusing install: target native module is a link/junction')
    if dst.exists():
        if not a.force:
            raise SystemExit(f'{dst} already exists; use --force to replace this module only')

    # The old --force removed the previous module *before* testing Godot editor
    # anchors or copying a complete replacement. A patch/copy error then left
    # an unusable partial installation. Validate first, stage a full copy, and
    # retain the previous module outside modules/ (SCons scans that directory).
    preflight_editor_core(root)
    staged = modules_dir / ('.e6s-' + uuid.uuid4().hex[:12])
    backup = None
    original_moved = False
    new_installed = False
    editor_files = [root / 'editor' / f for f in EDITOR_CORE_FILES]
    editor_before = {p: p.read_bytes() for p in editor_files}
    staged.mkdir()  # exclusive; only our own stage may be removed on failure
    try:
        shutil.copytree(src, staged, dirs_exist_ok=True)
        if dst.exists():
            backup = root / ('.e6m-' + uuid.uuid4().hex[:12])
            if backup.exists() or backup.is_symlink():
                raise FileExistsError(f'Refusing occupied native module backup: {backup}')
            dst.rename(backup)
            original_moved = True
        staged.rename(dst)
        new_installed = True

        patch_editor_node(editor_files[0], package_root)
        patch_editor_main_screen(editor_files[1], package_root)
        patch_scene_tree_editor(editor_files[2], package_root)
    except BaseException:
        # Restore editor source if the second patch or an actual disk write
        # fails after the first one succeeded. Backups in package_root remain.
        try:
            for editor_file, original in editor_before.items():
                if editor_file.read_bytes() != original:
                    atomic_replace_source(editor_file, original)
        finally:
            # Restoring the previous module must not be skipped merely because
            # one editor-core rollback write itself encountered an I/O error.
            if new_installed and dst.exists():
                shutil.rmtree(dst)
            if original_moved and backup is not None:
                backup.rename(dst)
        raise
    finally:
        if staged.exists():
            shutil.rmtree(staged)

    print('Installed:', dst)
    if backup is not None:
        print('Previous native module retained for recovery:', backup)
    print('Native host: core owns Mission Studio dock topology + separate layout persistence; Godot 3D/Script/asset infrastructure remains reusable.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
