#include "register_types.h"

#include "core/object/class_db.h"
#include "core/edf6_native_model_preview.h"
#include "core/edf6_native_map_preview.h"
#include "mission/edf6_mission_authoring_nodes.h"
#include "map/edf6_map_authoring_nodes.h"
#include "map/edf6_native_map_context_3d.h"

#ifdef TOOLS_ENABLED
#include "editor/edf6_mission_studio_editor_plugin.h"
#include "editor/edf6_native_map_selection_plugin.h"
#include "editor/edf6_field_sculpt_plugin.h"
#include "editor/edf6_native_material_editor.h"
#include "editor/edf6_native_model_library.h"
#include "editor/edf6_folders.h"
#include "editor/edf6_new_map_dialog.h"
#include "editor/edf6_own_tree_dialog.h"
#include "editor/edf6_new_mission_dialog.h"
#include "editor/edf6_open_map_dialog.h"
#include "editor/edf6_terrain_material_dialog.h"
#include "editor/edf6_project_start.h"
#include "editor/edf6_project_tools.h"
#include "editor/edf6_sound_tools.h"
#include "editor/plugins/editor_plugin.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/os/os.h"
#include "editor/file_system/editor_paths.h"
#include "editor/settings/editor_settings.h"

// A release keeps its own Python and the native tools next to the editor:
//   <exe folder>/python/python.exe
//   <exe folder>/tools/Project/Automation/knowledge_integration
//   <exe folder>/tools/Project/Source/Backend
// The editor reads them through the EDF6_AUTHORING_SUITE_* variables; a value
// already set (a developer launcher) wins, so a repository build is unchanged.
static void _edf6_bind_bundled_tools() {
    OS *os = OS::get_singleton();
    const String root = os->get_executable_path().get_base_dir();
    const String python = root.path_join("python/python.exe");
    const String tools = root.path_join("tools/Project/Automation/knowledge_integration");
    const String backend = root.path_join("tools/Project/Source/Backend");
    auto bind = [os](const String &p_name, const String &p_value, bool p_exists) {
        if (p_exists && os->get_environment(p_name).strip_edges().is_empty()) {
            os->set_environment(p_name, p_value);
        }
    };
    const bool own_python = FileAccess::exists(python) && os->get_environment("EDF6_AUTHORING_SUITE_PYTHON").strip_edges().is_empty();
    bind("EDF6_AUTHORING_SUITE_PYTHON", python, FileAccess::exists(python));
    bind("EDF6_AUTHORING_SUITE_NATIVE_TOOLS", tools, DirAccess::dir_exists_absolute(tools));
    bind("EDF6_AUTHORING_SUITE_BACKEND", backend, DirAccess::dir_exists_absolute(backend));
    if (own_python) {
        // The bundled Python must not pick up packages of a Python the user installed.
        os->set_environment("PYTHONNOUSERSITE", "1");
        os->unset_environment("PYTHONHOME");
        os->unset_environment("PYTHONPATH");
        os->set_environment("PYTHONUTF8", "1");
    }
}
// The EDF6 tools speak English; Godot would pick the menus' language from Windows
// and mix it with them. A first start (no editor settings yet) writes settings with
// the English interface, so a later choice in Editor Settings is kept.
static void _edf6_default_editor_language() {
    EditorPaths *paths = EditorPaths::get_singleton();
    if (!paths || !paths->are_paths_valid() || FileAccess::exists(EditorSettings::get_existing_settings_path())) {
        return;
    }
    Ref<FileAccess> file = FileAccess::open(EditorSettings::get_newest_settings_path(), FileAccess::WRITE);
    if (file.is_valid()) {
        file->store_string("[gd_resource type=\"EditorSettings\" format=3]\n\n[resource]\ninterface/editor/localization/editor_language = \"en\"\n");
    }
}
#endif

void initialize_edf6_mission_studio_module(ModuleInitializationLevel p_level) {
    if (p_level == MODULE_INITIALIZATION_LEVEL_SCENE) {
        ClassDB::register_class<EDF6MapProject3D>();
        ClassDB::register_class<EDF6MapAssetDefinition>();
        ClassDB::register_class<EDF6MapObject3D>();
        ClassDB::register_class<EDF6MapStaticScatter>();
        ClassDB::register_class<EDF6MapBuildingStack>();
        ClassDB::register_class<EDF6MapGrassRegion>();
        ClassDB::register_class<EDF6MapCollapseGroup>();
        ClassDB::register_class<EDF6MissionProject3D>();
        ClassDB::register_class<EDF6MissionPlayerStart3D>();
        ClassDB::register_class<EDF6MissionRoute3D>();
        ClassDB::register_class<EDF6MissionRoutePoint3D>();
        ClassDB::register_class<EDF6MissionArea3D>();
        ClassDB::register_class<EDF6MissionRMPASpawnPoint3D>();
        ClassDB::register_class<EDF6MissionMapObjectReference3D>();
        ClassDB::register_class<EDF6MissionEntity3D>();
        ClassDB::register_class<EDF6MissionEvent>();
        ClassDB::register_class<EDF6MissionEventRegistration>();
        ClassDB::register_class<EDF6MissionFactor>();
        ClassDB::register_class<EDF6MissionAction>();
        ClassDB::register_class<EDF6NativeModelPreview>();
        ClassDB::register_class<EDF6NativeMapPreview>();
        ClassDB::register_class<EDF6NativeMapContext3D>();
    }
#ifdef TOOLS_ENABLED
    if (p_level == MODULE_INITIALIZATION_LEVEL_EDITOR) {
        EDF6Folders::remember_launcher_environment();
        _edf6_bind_bundled_tools();
        EDF6Folders::remember_default_environment();
        EDF6Folders::apply_tool_environment();
        _edf6_default_editor_language();
        EditorPlugins::add_by_type<EDF6MissionStudioEditorPlugin>();
        EditorPlugins::add_by_type<EDF6NativeMapSelectionPlugin>();
        EditorPlugins::add_by_type<EDF6FieldSculptPlugin>();
        EditorPlugins::add_by_type<EDF6NativeMaterialEditor>();
        EditorPlugins::add_by_type<EDF6NativeModelLibrary>();
        ClassDB::register_internal_class<EDF6FoldersDialog>();
        ClassDB::register_internal_class<EDF6ProjectTools>();
        ClassDB::register_internal_class<EDF6SoundTools>();
        ClassDB::register_internal_class<EDF6OpenMapDialog>();
        ClassDB::register_internal_class<EDF6TerrainMaterialDialog>();
        ClassDB::register_internal_class<EDF6NewMapDialog>();
        ClassDB::register_internal_class<EDF6OwnTreeDialog>();
        ClassDB::register_internal_class<EDF6NewMissionDialog>();
        EDF6ProjectStart::install();
    }
#endif
}

void uninitialize_edf6_mission_studio_module(ModuleInitializationLevel p_level) {
}
