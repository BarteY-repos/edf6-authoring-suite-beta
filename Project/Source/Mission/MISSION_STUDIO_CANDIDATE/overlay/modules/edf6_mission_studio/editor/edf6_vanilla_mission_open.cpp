// NB-5.1/5.2: open a vanilla EDF6 mission straight from the indexed game CPKs.
// MISSION/<campaign>/<Mxxx>/MISSION.AC (+ MISSION.RMPA) are copied into the project
// (res://missions/game_sources, named by content), imported through the existing Imported
// Lossless path (_mission_ac_selected, which auto-pairs the sibling RMPA) and the
// mission's native map is opened as the read-only 3D context. Game files are
// never written. Kept in its own translation unit to stay out of the large
// plugin file; these are ordinary EDF6MissionStudioEditorPlugin members.

#include "edf6_mission_studio_editor_plugin.h"

#include "../core/edf6_static_map_core.h"
#include "../mission/edf6_mission_ac_importer.h"
#include "../mission/edf6_mission_authoring_nodes.h"
#include "../mission/edf6_mission_rmpa_importer.h"
#include "core/config/project_settings.h"
#include "core/crypto/crypto_core.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/io/resource_loader.h"
#include "core/io/resource_saver.h"
#include "core/object/callable_mp.h"
#include "edf6_folders.h"
#include "edf6_progress.h"
#include "editor/editor_interface.h"
#include "editor/editor_node.h"
#include "editor/editor_data.h"
#include "editor/scene/3d/node_3d_editor_plugin.h"
#include "scene/3d/node_3d.h"
#include "scene/gui/box_container.h"
#include "scene/gui/dialogs.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/item_list.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/option_button.h"
#include "scene/resources/packed_scene.h"

namespace {

bool _vm_hex(char32_t c) {
    return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F') || (c >= 'a' && c <= 'f');
}

int _vm_hex_value(char32_t c) {
    return c <= '9' ? int(c - '0') : (c <= 'F' ? int(c - 'A') + 10 : int(c - 'a') + 10);
}

// CPK names that are not UTF-8 arrive as "\xHH" byte escapes (edf6_cpk_core _escaped_legacy_bytes), and the
// CPK reader then turns every backslash into "/". Only bytes outside printable ASCII are escaped, so "/xHH"
// or "\xHH" with such a byte is always an escape. It stays inside its path component as "%HH"; as "/" it
// split the Shift-JIS folder MISSION/EDF6/<x83 7B x83 63> into three bogus components.
String _vm_norm(const String &p_virtual) {
    const String in = p_virtual.strip_edges();
    String vp;
    for (int i = 0; i < in.length(); i++) {
        const char32_t c = in[i];
        const bool escape = (c == '\\' || c == '/') && i + 3 < in.length() && in[i + 1] == 'x' && _vm_hex(in[i + 2]) && _vm_hex(in[i + 3]);
        const int byte = escape ? _vm_hex_value(in[i + 2]) * 16 + _vm_hex_value(in[i + 3]) : -1;
        if (escape && (byte < 0x20 || byte > 0x7E)) {
            vp += String("%") + String::chr(in[i + 2]) + String::chr(in[i + 3]);
            i += 3;
        } else {
            vp += String::chr(c == '\\' ? char32_t('/') : c);
        }
    }
    while (vp.begins_with("/")) vp = vp.substr(1);
    return vp;
}

// MISSION/EDF6/<botsu, "cut" in Shift-JIS>: the only non-UTF-8 folder name among the game's missions.
const char *VM_CUT_FOLDER = "%83{%83c";

// A folder name from the game index: printable ASCII and "%HH" escapes, nothing that could act as a
// path step or a Windows reserved character. Only used to find the CPK entries, never as a file name.
bool _vm_index_component(const String &p_value) {
    if (p_value.is_empty() || p_value.length() > 64 || p_value == "." || p_value == "..") return false;
    for (int i = 0; i < p_value.length(); i++) {
        const char32_t c = p_value[i];
        if (c < 0x21 || c > 0x7E) return false;
        if (c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' || c == '"' || c == '<' || c == '>' || c == '|') return false;
        if (c == '%' && !(i + 2 < p_value.length() && _vm_hex(p_value[i + 1]) && _vm_hex(p_value[i + 2]))) return false;
    }
    return true;
}

// MISSION/<campaign>/<Mxxx>, and the deeper developer folders (MISSION/GOTOTEST/BERSERKER/BOM/M001,
// MISSION/TEST/SNAPSHOT/T_EVENT_FACTOR/AIFOLLOW, MISSION/EDF6/<botsu>/M007): what _open_vanilla_mission_dir opens.
bool _vm_openable(const String &p_dir) {
    const PackedStringArray parts = p_dir.split("/");
    if (parts.size() < 3 || parts.size() > 8 || parts[0].to_upper() != "MISSION") return false;
    for (int i = 1; i < parts.size(); i++) {
        if (!_vm_index_component(parts[i])) return false;
    }
    return true;
}

// File-name-safe pieces of the folder below MISSION/ for cache folders, scene names and mission ids.
PackedStringArray _vm_label_parts(const String &p_dir) {
    PackedStringArray out;
    const PackedStringArray parts = p_dir.split("/");
    for (int i = 1; i < parts.size(); i++) {
        String part = parts[i].replace(VM_CUT_FOLDER, "BOTSU");
        String safe;
        for (int j = 0; j < part.length(); j++) {
            const char32_t c = part[j];
            safe += String::chr((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-' ? c : char32_t('_'));
        }
        out.push_back(safe);
    }
    return out;
}

String _vm_label(const String &p_dir) {
    return String("_").join(_vm_label_parts(p_dir));
}

// What the list shows for a mission folder.
String _vm_display(const String &p_dir) {
    String shown = p_dir.substr(String("MISSION/").length()).replace(VM_CUT_FOLDER, String::utf8("\xE3\x83\x9C\xE3\x83\x84"));
    const String upper = shown.to_upper();
    if (p_dir.contains(VM_CUT_FOLDER)) {
        shown += "  (cut from the game)";
    } else if (upper.begins_with("GOTOTEST/") || upper.begins_with("TEST/")) {
        shown += "  (developer test)";
    }
    return shown;
}

bool _vm_stage(const String &p_target, const Vector<uint8_t> &p_bytes, String &r_error) {
    if (FileAccess::exists(p_target)) {
        Ref<FileAccess> existing_file = FileAccess::open(p_target, FileAccess::READ);
        const Vector<uint8_t> existing = existing_file.is_valid() ? existing_file->get_buffer(existing_file->get_length()) : Vector<uint8_t>();
        if (existing == p_bytes) return true;
        r_error = "cache file differs from the indexed game entry: " + p_target;
        return false;
    }
    DirAccess::make_dir_recursive_absolute(p_target.get_base_dir());
    Ref<FileAccess> f = FileAccess::open(p_target, FileAccess::WRITE);
    if (f.is_null()) {
        r_error = "cannot write mission cache: " + p_target;
        return false;
    }
    f->store_buffer(p_bytes.ptr(), p_bytes.size());
    return true;
}

} // namespace

void EDF6MissionStudioEditorPlugin::_open_vanilla_mission_dialog() {
    // A new project has no index of the game archives yet. Open Game Map builds
    // it on demand; this used to stop with a status line nobody saw, so the
    // button seemed to do nothing.
    if (catalog_archives.is_empty() && EDF6Folders::is_game(selected_game_dir)) {
        EDF6Progress::Scope progress("Open Game Mission");
        EDF6Progress::phase("Reading the list of game files", 0.0f, 1.0f);
        _refresh_sources_and_catalog();
    }
    if (catalog_archives.is_empty()) {
        const String message = EDF6Folders::is_game(selected_game_dir)
                ? "No game archives could be read in\n" + selected_game_dir + "\n\nCheck the folder in EDF6 > Shared Folders..."
                : String("Set the EDF6 installation first (EDF6 > Shared Folders...). Missions of the game are read from its archives.");
        _set_status(message);
        EditorNode::get_singleton()->show_warning(message);
        return;
    }
    vanilla_mission_dirs.clear();
    HashSet<String> seen;
    for (const CatalogArchive &archive : catalog_archives) {
        if (!archive.index.valid) continue;
        for (const EDF6CpkCore::Entry &entry : archive.index.entries) {
            const String vp = _vm_norm(entry.virtual_path);
            if (!vp.to_upper().begins_with("MISSION/") || vp.get_file().to_upper() != "MISSION.AC") continue;
            const String dir = vp.get_base_dir();
            const String key = dir.to_upper();
            // The list and the opener share one check: a listed mission always opens (2026-12-07).
            if (seen.has(key) || !_vm_openable(dir)) continue;
            seen.insert(key);
            vanilla_mission_dirs.push_back(dir);
        }
    }
    // Campaign missions first, then cut and developer folders, so the preselected item is a real mission.
    {
        Vector<String> campaign;
        Vector<String> deeper;
        for (const String &dir : vanilla_mission_dirs) {
            (dir.get_slice_count("/") == 3 && !dir.contains("%") ? campaign : deeper).push_back(dir);
        }
        campaign.sort();
        deeper.sort();
        vanilla_mission_dirs = campaign;
        vanilla_mission_dirs.append_array(deeper);
    }
    if (vanilla_mission_dirs.is_empty()) {
        _set_status("No MISSION/<campaign>/<Mxxx>/MISSION.AC entries were found in the indexed EDF6 CPKs.");
        return;
    }
    if (!vanilla_mission_dialog) {
        vanilla_mission_dialog = memnew(AcceptDialog);
        vanilla_mission_dialog->set_title("Open Game Mission");
        vanilla_mission_dialog->set_ok_button_text("Open");
        VBoxContainer *box = memnew(VBoxContainer);
        Label *info = memnew(Label);
        info->set_text("Missions from the indexed game files (read-only). The mission opens as Imported Lossless with its native map as the 3D context.");
        box->add_child(info);
        vanilla_mission_filter_edit = memnew(LineEdit);
        vanilla_mission_filter_edit->set_placeholder("Filter, e.g. EDF6/M01 or EDF6_DLC");
        vanilla_mission_filter_edit->connect(SNAME("text_changed"), callable_mp(this, &EDF6MissionStudioEditorPlugin::_vanilla_mission_filter_changed));
        box->add_child(vanilla_mission_filter_edit);
        vanilla_mission_list = memnew(ItemList);
        vanilla_mission_list->set_custom_minimum_size(Size2(520, 360));
        vanilla_mission_list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
        vanilla_mission_list->connect(SNAME("item_activated"), callable_mp(this, &EDF6MissionStudioEditorPlugin::_vanilla_mission_activated));
        box->add_child(vanilla_mission_list);
        vanilla_mission_dialog->add_child(box);
        vanilla_mission_dialog->connect(SNAME("confirmed"), callable_mp(this, &EDF6MissionStudioEditorPlugin::_vanilla_mission_confirmed));
        EditorInterface::get_singleton()->get_base_control()->add_child(vanilla_mission_dialog);
        vanilla_mission_filter_edit->set_text("EDF6/");
    }
    _vanilla_mission_filter_changed(vanilla_mission_filter_edit->get_text());
    vanilla_mission_dialog->popup_centered_ratio(0.5);
}

void EDF6MissionStudioEditorPlugin::_vanilla_mission_filter_changed(const String &p_text) {
    if (!vanilla_mission_list) return;
    vanilla_mission_list->clear();
    const String needle = p_text.strip_edges().to_upper();
    for (const String &dir : vanilla_mission_dirs) {
        const String shown = _vm_display(dir);
        if (!needle.is_empty() && !shown.to_upper().contains(needle) && !dir.to_upper().contains(needle)) continue;
        vanilla_mission_list->add_item(shown);
        vanilla_mission_list->set_item_metadata(vanilla_mission_list->get_item_count() - 1, dir);
    }
    if (vanilla_mission_list->get_item_count() > 0) vanilla_mission_list->select(0);
}

void EDF6MissionStudioEditorPlugin::_vanilla_mission_activated(int p_index) {
    if (vanilla_mission_dialog) vanilla_mission_dialog->hide();
    _open_vanilla_mission_dir(String(vanilla_mission_list->get_item_metadata(p_index)));
}

void EDF6MissionStudioEditorPlugin::_vanilla_mission_confirmed() {
    if (!vanilla_mission_list) return;
    const PackedInt32Array selected = vanilla_mission_list->get_selected_items();
    if (selected.is_empty()) {
        _set_status("Select a vanilla mission first.");
        return;
    }
    _open_vanilla_mission_dir(String(vanilla_mission_list->get_item_metadata(selected[0])));
}

// NB-7.5: after opening a game mission, look at its player start instead of the scene origin
// (often under the terrain). The inspector keeps showing the mission itself.
static void _vm_focus_player_start(EditorInterface *p_editor, EDF6MissionProject3D *p_mission) {
    if (!p_editor || !p_mission || !p_editor->get_selection()) return;
    const TypedArray<Node> starts = p_mission->find_children("*", "EDF6MissionPlayerStart3D", true, false);
    Node3D *start = starts.is_empty() ? nullptr : Object::cast_to<Node3D>(starts[0]);
    Node3DEditor *spatial = Node3DEditor::get_singleton();
    Node3DEditorViewport *viewport = spatial ? spatial->get_editor_viewport(0) : nullptr;
    if (!start || !viewport || !start->is_inside_tree()) return;
    // Close enough to see the squad and the ground around it, looking down a little;
    // the turn around the vertical axis stays as the user left it.
    Dictionary state = viewport->get_state();
    state["position"] = start->get_global_position();
    state["distance"] = 80.0;
    state["x_rotation"] = 0.6;
    viewport->set_state(state);
    p_mission->set_meta(SNAME("edf6_vanilla_mission_camera_on_start"), true);
}

void EDF6MissionStudioEditorPlugin::_open_vanilla_mission_dir(const String &p_dir) {
    if (!_vm_openable(p_dir)) {
        _set_status("Unsupported vanilla mission path; nothing was opened: " + p_dir);
        return;
    }
    const String ac_key = (p_dir + "/MISSION.AC").to_upper();
    const String rmpa_key = (p_dir + "/MISSION.RMPA").to_upper();
    Vector<uint8_t> ac_bytes;
    Vector<uint8_t> rmpa_bytes;
    for (int a = 0; a < catalog_archives.size(); a++) {
        const CatalogArchive &archive = catalog_archives[a];
        if (!archive.index.valid) continue;
        for (int e = 0; e < archive.index.entries.size(); e++) {
            const String key = _vm_norm(archive.index.entries[e].virtual_path).to_upper();
            if (key != ac_key && key != rmpa_key) continue;
            String fresh_error;
            if (!_catalog_archive_fresh(a, fresh_error)) {
                _set_status("EDF6 CPK changed since indexing. Refresh Sources; nothing was opened: " + fresh_error);
                return;
            }
            const EDF6CpkCore::Entry &meta = archive.index.entries[e];
            if (meta.extracted_size > uint64_t(64) * 1024 * 1024) continue;
            const EDF6CpkCore::ReadResult blob = EDF6CpkCore::read_entry(archive.index, e);
            if (!blob.valid || blob.data.is_empty()) continue;
            if (key == ac_key && ac_bytes.is_empty()) ac_bytes = blob.data;
            if (key == rmpa_key && rmpa_bytes.is_empty()) rmpa_bytes = blob.data;
        }
    }
    if (ac_bytes.is_empty()) {
        _set_status("MISSION.AC could not be read from the indexed CPKs for " + p_dir + ".");
        return;
    }
    unsigned char digest[32];
    CryptoCore::sha256(ac_bytes.ptr(), ac_bytes.size(), digest);
    const String ac_sha = String::hex_encode_buffer(digest, 32).to_lower();
    // Next to the mission scenes: the project keeps working when it is moved or the editor's cache is cleared.
    const String sources = "res://missions/game_sources";
    const String label = _vm_label(p_dir);
    const String cache_dir = sources.path_join(label + "_" + ac_sha.substr(0, 16));
    DirAccess::make_dir_recursive_absolute(ProjectSettings::get_singleton()->globalize_path(sources));
    if (!FileAccess::exists(sources.path_join(".gdignore"))) FileAccess::open(sources.path_join(".gdignore"), FileAccess::WRITE);
    String error;
    const String ac_path = cache_dir.path_join("MISSION.AC");
    if (!_vm_stage(ac_path, ac_bytes, error) || (!rmpa_bytes.is_empty() && !_vm_stage(cache_dir.path_join("MISSION.RMPA"), rmpa_bytes, error))) {
        _set_status("Vanilla mission cache refused: " + error);
        return;
    }

    // A saved scene of its own from the start (one mission per scene): it can go into a Bundle without a save dialog.
    EditorInterface *editor = EditorInterface::get_singleton();
    String scene_path;
    for (int i = 1; scene_path.is_empty() || FileAccess::exists(scene_path); i++) {
        scene_path = "res://missions/" + label + vformat("_edit_%02d.tscn", i);
    }
    {
        Node3D *root = memnew(Node3D);
        root->set_name(scene_path.get_file().get_basename());
        Ref<PackedScene> packed;
        packed.instantiate();
        Error err = packed->pack(root);
        memdelete(root);
        if (err == OK) err = ResourceSaver::save(packed, scene_path);
        if (err != OK) {
            EditorNode::get_singleton()->show_warning("The mission scene could not be created:\n" + scene_path);
            return;
        }
    }
    editor->open_scene_from_path(scene_path);
    if (!editor->get_edited_scene_root() || editor->get_edited_scene_root()->get_scene_file_path() != scene_path) {
        EditorNode::get_singleton()->show_warning("The mission scene could not be opened:\n" + scene_path);
        return;
    }
    _mission_ac_selected(ac_path);

    EDF6MissionProject3D *mission = _find_full_mission_project(editor->get_edited_scene_root());
    if (!mission) return; // _mission_ac_selected already reported the problem.
    mission->set_meta(SNAME("edf6_vanilla_mission_source"), p_dir);
    mission->set_mission_id(scene_path.get_file().get_basename().to_upper().replace("-", "_"));
    mission->set_display_title(String(" ").join(_vm_label_parts(p_dir)) + " (edited)");
    editor->save_scene();
    studio_last_mission_scene = scene_path;
    const String family = mission->get_map_family();
    int family_index = -1;
    for (int i = 0; i < vanilla_map_families.size(); i++) {
        if (vanilla_map_families[i].nocasecmp_to(family) == 0) { family_index = i; break; }
    }
    if (family.is_empty() || family_index < 0 || !vanilla_map_family_option) {
        _set_status("Opened vanilla mission " + p_dir + " (Imported Lossless). Its map family '" + family + "' is not in the indexed game maps, so no native 3D context was opened.");
        _vm_focus_player_start(editor, mission);
        editor->edit_node(mission);
        return;
    }
    vanilla_map_family_option->select(family_index);
    _open_indexed_native_edf6_map();
    if (!_find_native_map_context(editor ? editor->get_edited_scene_root() : nullptr)) {
        const String reason = status_label ? status_label->get_tooltip_text() : String();
        print_line("EDF6 NB-5 vanilla mission: native map not opened: " + reason);
        _set_status("Opened vanilla mission " + p_dir + " (Imported Lossless), but its native map " + family + " was not attached: " + reason);
        _vm_focus_player_start(editor, mission);
        editor->edit_node(mission);
        return;
    }
    _set_status("Opened vanilla mission " + p_dir + " as Imported Lossless on its native map " + family +
            " (read-only copies; game files untouched). Edit spawns/routes/areas in 3D; publish through a Bundle to test it in game.");
    _vm_focus_player_start(editor, mission);
    editor->edit_node(mission);
}

// The mission plays on a copy of its own map: MISSION.AC gets the name of the copy (Map and PreloadMap), nothing else changes.
String EDF6MissionStudioEditorPlugin::studio_mission_use_map_copy(const String &p_dir) {
    EditorInterface *editor = EditorInterface::get_singleton();
    Node *scene_root = editor->get_edited_scene_root();
    EDF6MissionProject3D *mission = _find_full_mission_project(scene_root);
    if (!mission || mission->get_source_mode() != "imported_lossless") return "Open a mission of the game first.";
    const EDF6MapToolsWorkspace::Workspace ws = EDF6MapToolsWorkspace::load_and_verify(p_dir);
    if (!ws.valid) return "This folder is not a complete map copy: " + ws.error;
    const Variant receipt = JSON::parse_string(FileAccess::get_file_as_string(ws.manifest_path.get_base_dir().path_join("NATIVE_FORK_RECEIPT.json")));
    const String source = receipt.get_type() == Variant::DICTIONARY ? String(Dictionary(receipt).get("source_family", String())) : String();
    String original;
    const EDF6MissionACImporter::ImportResult ac = EDF6MissionACImporter::parse_file(mission->get_source_ac_path());
    for (const EDF6MissionACImporter::Call &call : ac.calls) {
        if (call.function != "Map" || call.args.size() < 2) continue;
        original = call.args[0].text.strip_edges().trim_prefix("\"").trim_suffix("\"").get_file().get_basename();
        break;
    }
    if (source.nocasecmp_to(original) != 0 && source.nocasecmp_to(mission->get_map_family()) != 0) {
        return vformat("This is a copy of %s, but the mission plays on %s. Its points would be in the wrong places.", source.is_empty() ? String("another map") : source, original);
    }
    if (!FileAccess::exists(ws.manifest_path.get_base_dir().path_join(ws.map_family + "_" + mission->get_weather().to_upper() + ".MAE"))) {
        return vformat("The copy has no weather \"%s\", which the mission uses.", mission->get_weather());
    }
    const String before = mission->get_map_family();
    const Variant before_project = mission->has_meta(SNAME("edf6_map_project_id")) ? mission->get_meta(SNAME("edf6_map_project_id")) : Variant();
    mission->set_map_family(ws.map_family);
    if (mission->has_meta(SNAME("edf6_map_project_id"))) mission->remove_meta(SNAME("edf6_map_project_id"));
    auto back = [&](const String &p_error) {
        mission->set_map_family(before);
        if (before_project.get_type() == Variant::STRING) mission->set_meta(SNAME("edf6_map_project_id"), before_project);
        return p_error;
    };
    if (!_open_maptools_workspace(ws.manifest_path, true, nullptr)) return back(status_label ? status_label->get_text() : String("The copy could not be opened."));
    _bind_active_mission_to_workspace();
    if (String(mission->get_meta(SNAME("edf6_map_project_id"), String())) != ws.project_id) return back(status_label ? status_label->get_text() : String("The copy could not be bound."));
    if (Node *context = _find_native_map_context(scene_root)) { // the map of the game, drawn in the same place
        context->get_parent()->remove_child(context);
        context->queue_free();
    }
    editor->mark_scene_as_unsaved();
    editor->save_scene();
    return String();
}

String EDF6MissionStudioEditorPlugin::studio_mission_add_to_bundle() {
    EditorInterface *editor = EditorInterface::get_singleton();
    Node *scene_root = editor->get_edited_scene_root();
    EDF6MissionProject3D *mission = _find_full_mission_project(scene_root);
    if (!mission) return "Open a mission first.";
    Node *descriptor = _find_workspace_descriptor(scene_root);
    const String manifest = descriptor ? String(descriptor->get_meta(SNAME("edf6_maptools_workspace_manifest"), String())) : String();
    const String error = _studio_mission_to_bundle(mission, mission->get_map_family(), manifest);
    if (error.is_empty()) editor->save_scene();
    return error;
}

void EDF6MissionStudioEditorPlugin::_studio_mission_map_copy_chosen(const String &p_dir) {
    String error;
    {
        EDF6Progress::Scope progress("Map copy");
        EDF6Progress::phase("Loading the map copy", 0.0f, 1.0f);
        error = studio_mission_use_map_copy(p_dir);
    }
    EditorNode::get_singleton()->show_warning(error.is_empty() ? "The mission now plays on the map copy " + p_dir.get_file() + ". Add to Bundle packs the copy with it." : error, "Map copy");
}

void EDF6MissionStudioEditorPlugin::_studio_mission_action(const String &p_action) {
    if (p_action == "mission_add_to_bundle") {
        const String error = studio_mission_add_to_bundle();
        EditorNode::get_singleton()->show_warning(error.is_empty() ? "The mission is in the Bundle " + selected_bundle_project_path + ".\n\nTo play it: Bundle mode > Validate Bundle, Publish Bundle, Stage Test." : "Not added: " + error, "Bundle");
        return;
    }
    FileDialog *dialog = Object::cast_to<FileDialog>(ObjectDB::get_instance(mission_map_copy_dialog_id));
    if (!dialog) {
        dialog = memnew(FileDialog);
        dialog->set_file_mode(FileDialog::FILE_MODE_OPEN_DIR);
        dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
        dialog->set_title("Map copy the mission plays on");
        dialog->connect("dir_selected", callable_mp(this, &EDF6MissionStudioEditorPlugin::_studio_mission_map_copy_chosen));
        EditorNode::get_singleton()->get_gui_base()->add_child(dialog);
        mission_map_copy_dialog_id = dialog->get_instance_id();
    }
    const String forks = ProjectSettings::get_singleton()->globalize_path("res://native_forks");
    if (DirAccess::dir_exists_absolute(forks)) dialog->set_current_dir(forks);
    dialog->popup_centered_ratio(0.6);
}

Dictionary EDF6MissionStudioEditorPlugin::audit_mission_roundtrip(const String &p_ac_path, const String &p_out_dir) {
    Dictionary r;
    const String rmpa_path = p_ac_path.get_base_dir().path_join("MISSION.RMPA");
    const EDF6MissionACImporter::ImportResult parsed = EDF6MissionACImporter::parse_file(p_ac_path);
    r["parse_error"] = parsed.valid ? String() : parsed.error;
    if (!parsed.valid) return r;
    r["recognized"] = parsed.recognized_call_count;
    r["raw"] = parsed.raw_call_count;
    Dictionary raw_names;
    for (const EDF6MissionACImporter::Call &call : parsed.calls) {
        if (call.classification != "raw") continue;
        raw_names[call.function] = int(raw_names.get(call.function, 0)) + 1;
    }
    r["raw_names"] = raw_names;
    Node3D *scene = memnew(Node3D);
    scene->set_name("Audit");
    add_child(scene); // exports read global transforms
    const EDF6MissionACImporter::SceneImportResult imported = EDF6MissionACImporter::import_into_scene(parsed, scene);
    r["import_error"] = imported.ok ? String() : imported.error;
    if (!imported.ok || !imported.project) { memdelete(scene); return r; }
    r["entities"] = imported.entities;
    r["events"] = imported.events;
    r["actions"] = imported.actions;
    r["map"] = imported.project->get_map_family();
    const bool has_rmpa = FileAccess::exists(rmpa_path);
    if (has_rmpa) {
        const EDF6MissionRMPAImporter::ParseResult rmpa = EDF6MissionRMPAImporter::parse_file(rmpa_path);
        String rmpa_error = rmpa.error;
        if (rmpa.valid) {
            const EDF6MissionRMPAImporter::ApplyResult applied = EDF6MissionRMPAImporter::apply_to_scene(rmpa, imported.project);
            if (!applied.ok) rmpa_error = "apply: " + applied.error;
        }
        r["rmpa_error"] = rmpa_error;
    }
    Ref<PackedScene> packed;
    packed.instantiate();
    r["pack_error"] = int(packed->pack(scene));
    const String scene_path = p_out_dir.path_join("audit.scn");
    r["save_error"] = int(ResourceSaver::save(packed, scene_path));
    Ref<PackedScene> loaded = ResourceLoader::load(scene_path, "PackedScene", ResourceFormatLoader::CACHE_MODE_IGNORE);
    Node *reopened = loaded.is_valid() ? loaded->instantiate(PackedScene::GEN_EDIT_STATE_INSTANCE) : nullptr;
    if (reopened) add_child(reopened);
    Node *scenes[2] = { scene, reopened };
    const char *when[2] = { "direct", "reopened" };
    for (int i = 0; i < 2; i++) {
        const String key = when[i];
        EDF6MissionProject3D *project = _find_full_mission_project(scenes[i]);
        if (!project) { r[key + "_ac"] = "no mission in scene"; continue; }
        const String ac_out = p_out_dir.path_join("MISSION.AC");
        const EDF6MissionACImporter::PatchExportResult ac = EDF6MissionACImporter::export_patched_file(project, ac_out);
        r[key + "_ac"] = !ac.ok ? ac.error : (FileAccess::get_file_as_bytes(ac_out) == FileAccess::get_file_as_bytes(p_ac_path) ? String("identical") : vformat("changed without an edit (%d patches)", ac.patch_count));
        if (ac.ok && i == 0) r["ac_notes"] = ac.patch_notes;
        if (!has_rmpa) continue;
        const String rmpa_out = p_out_dir.path_join("MISSION.RMPA");
        const EDF6MissionRMPAImporter::PatchExportResult rm = EDF6MissionRMPAImporter::export_edited_file(project, rmpa_out);
        r[key + "_rmpa"] = !rm.ok ? rm.error : (FileAccess::get_file_as_bytes(rmpa_out) == FileAccess::get_file_as_bytes(rmpa_path) ? String("identical") : "changed without an edit (" + rm.export_mode + ")");
    }
    // Positive control: one edited number and one moved spawn must change exactly that.
    if (EDF6MissionProject3D *project = _find_full_mission_project(reopened)) {
        const TypedArray<Node> nodes = project->find_children("*", "", true, false);
        String edited, moved;
        for (int i = 0; i < nodes.size(); i++) {
            Node *node = Object::cast_to<Node>(nodes[i]);
            const String binding_text = node ? String(node->get(SNAME("source_binding_json"))) : String();
            const Variant binding = binding_text.begins_with("{") ? JSON::parse_string(binding_text) : Variant();
            if (edited.is_empty() && binding.get_type() == Variant::DICTIONARY) {
                const Dictionary props = Dictionary(binding).get("property_bindings", Dictionary());
                const Array keys = props.keys();
                for (int k = 0; k < keys.size() && edited.is_empty(); k++) {
                    const Variant value = node->get(StringName(String(keys[k])));
                    const String original = Dictionary(props[keys[k]]).get("original_text", "");
                    if (value.get_type() != Variant::FLOAT || !original.trim_suffix("f").is_valid_float()) continue;
                    node->set(StringName(String(keys[k])), double(value) + 1.0);
                    if (!Math::is_equal_approx(double(node->get(StringName(String(keys[k])))), double(value) + 1.0, 1e-4)) { node->set(StringName(String(keys[k])), value); continue; }
                    edited = String(keys[k]) + " " + original;
                }
            }
            Node3D *spatial = Object::cast_to<Node3D>(node);
            if (moved.is_empty() && spatial && bool(spatial->get_meta(SNAME("rmpa_matched_spawn"), false))) {
                spatial->set_position(spatial->get_position() + Vector3(1, 0, 0));
                moved = spatial->get_name();
            }
        }
        r["edit_property"] = edited;
        if (!edited.is_empty()) {
            const EDF6MissionACImporter::PatchExportResult ac = EDF6MissionACImporter::export_patched_file(project, p_out_dir.path_join("MISSION.AC"));
            r["edit_ac"] = ac.ok ? (ac.patch_count == 1 ? String("one change") : vformat("%d changes", ac.patch_count)) : ac.error;
            r["edit_note"] = ac.patch_notes;
        }
        if (has_rmpa && !moved.is_empty()) {
            const EDF6MissionRMPAImporter::PatchExportResult rm = EDF6MissionRMPAImporter::export_edited_file(project, p_out_dir.path_join("MISSION.RMPA"));
            r["move_rmpa"] = rm.ok ? vformat("%d spawn, %d waypoint, %d shape", rm.spawn_patch_count, rm.waypoint_patch_count, rm.shape_patch_count) : rm.error;
        }
    }
    memdelete(scene);
    if (reopened) memdelete(reopened);
    return r;
}

// Every kind of edit an imported mission offers, tried on game missions: edit, export, read the result back.
// Each kind (class, type, property, form of the source text) is tried at most p_per_kind times per editor run.
Dictionary EDF6MissionStudioEditorPlugin::audit_mission_edits(const String &p_ac_path, const String &p_out_dir, int p_per_kind) {
    static HashMap<String, int> tried;
    Dictionary r;
    Array failures;
    Dictionary counts;
    auto note = [&](const String &p_kind, const String &p_problem) {
        Dictionary c = counts.get(p_kind, Dictionary());
        const String key = p_problem.is_empty() ? "ok" : "failed";
        c[key] = int(c.get(key, 0)) + 1;
        counts[p_kind] = c;
        if (!p_problem.is_empty()) failures.push_back(p_kind + ": " + p_problem);
    };
    const String rmpa_path = p_ac_path.get_base_dir().path_join("MISSION.RMPA");
    const EDF6MissionACImporter::ImportResult parsed = EDF6MissionACImporter::parse_file(p_ac_path);
    const EDF6MissionRMPAImporter::ParseResult rmpa = EDF6MissionRMPAImporter::parse_file(rmpa_path);
    if (!parsed.valid || !rmpa.valid) { r["error"] = parsed.error + rmpa.error; return r; }
    Node3D *scene = memnew(Node3D);
    add_child(scene);
    EDF6MissionProject3D *project = EDF6MissionACImporter::import_into_scene(parsed, scene).project;
    const EDF6MissionRMPAImporter::ApplyResult applied = project ? EDF6MissionRMPAImporter::apply_to_scene(rmpa, project) : EDF6MissionRMPAImporter::ApplyResult();
    if (!applied.ok) { r["error"] = applied.error; memdelete(scene); return r; }
    r["shared_groups"] = applied.shared_groups;
    r["unplaced_groups"] = applied.unplaced_groups;
    r["matched_spawns"] = applied.matched_spawns;
    const String ac_out = p_out_dir.path_join("MISSION.AC");
    const String rmpa_out = p_out_dir.path_join("MISSION.RMPA");

    struct Reread {
        Node3D *root = nullptr;
        EDF6MissionProject3D *project = nullptr;
        ~Reread() { if (root) memdelete(root); }
    };
    auto reread = [&](Reread &r_out) -> bool {
        const EDF6MissionACImporter::ImportResult again = EDF6MissionACImporter::parse_file(ac_out);
        if (!again.valid) return false;
        r_out.root = memnew(Node3D);
        r_out.project = EDF6MissionACImporter::import_into_scene(again, r_out.root).project;
        return r_out.project != nullptr;
    };
    auto rows = [](Node *p_root) {
        Vector<Node *> out;
        Vector<Node *> stack;
        stack.push_back(p_root);
        while (!stack.is_empty()) {
            Node *node = stack[stack.size() - 1];
            stack.resize(stack.size() - 1);
            if (String(node->get("source_binding_json")).begins_with("{")) out.push_back(node);
            for (int i = node->get_child_count() - 1; i >= 0; i--) stack.push_back(node->get_child(i));
        }
        return out;
    };
    auto type_of = [](Node *p_node) -> String {
        if (EDF6MissionEntity3D *n = Object::cast_to<EDF6MissionEntity3D>(p_node)) return n->get_entity_type();
        if (EDF6MissionAction *n = Object::cast_to<EDF6MissionAction>(p_node)) return n->get_action_type();
        if (EDF6MissionFactor *n = Object::cast_to<EDF6MissionFactor>(p_node)) return n->get_factor_type();
        return String();
    };
    auto statement = [&](Node *p_node) -> String {
        const String id = Dictionary(JSON::parse_string(String(p_node->get("source_binding_json")))).get("source_call_id", "");
        for (const EDF6MissionACImporter::Call &call : parsed.calls) {
            if (call.id == id) return " [" + call.body + ": " + parsed.source_text.substr(call.statement_span.start, call.statement_span.end - call.statement_span.start).replace("\r", " ").replace("\n", " ").replace("\t", " ").strip_edges().left(160) + "]";
        }
        return " [no call]";
    };
    auto first_time = [&](const String &p_kind) { int &n = tried[p_kind]; return n++ < p_per_kind; };

    // 1. Properties.
    const Vector<Node *> bound = rows(project);
    for (int bi = 0; bi < bound.size(); bi++) {
        Node *node = bound[bi];
        const Dictionary binding = JSON::parse_string(String(node->get("source_binding_json")));
        const Dictionary props = binding.get("property_bindings", Dictionary());
        const Array keys = props.keys();
        for (int k = 0; k < keys.size(); k++) {
            const String prop = keys[k];
            const Dictionary b = props[keys[k]];
            const String original = String(b.get("original_text", "")).strip_edges();
            const String form = String(b.get("kind", "")) == "vector3_components" ? "vector" : original.begins_with("\"") ? "string" : original.trim_suffix("f").is_valid_float() ? "number" : "expression";
            const Variant before = node->get(StringName(prop));
            const String kind = "property " + String(node->get_class()).trim_prefix("EDF6Mission") + "." + type_of(node) + "." + prop + " (" + form + ", " + Variant::get_type_name(before.get_type()) + ")";
            if (prop == "condition_serialized" || !first_time(kind)) continue;
            Variant after;
            switch (before.get_type()) {
                case Variant::FLOAT: after = double(before) + 1.0; break;
                case Variant::INT: after = (prop == "team" || prop == "difficulty") ? (int(before) + 1) % 3 : int(before) + 1; break;
                case Variant::BOOL: after = !bool(before); break;
                case Variant::VECTOR3: after = Vector3(before) + Vector3(1, 2, 3); break;
                case Variant::STRING:
                    if (prop == "action_type" || prop == "object_group_mode" || prop.begins_with("assignment_")) continue;
                    after = form == "number" ? (original.is_valid_int() ? itos(original.to_int() + 1) : String::num(original.trim_suffix("f").to_float() + 1.0, 4)) : String(before).ends_with("\"") ? String(before).trim_suffix("\"") + "x\"" : form == "expression" ? (original.is_valid_ascii_identifier() ? String(before) + "_x" : "(" + String(before) + ")") : String(before) + "x";
                    break;
                default: continue;
            }
            node->set(StringName(prop), after);
            const Variant set_value = node->get(StringName(prop));
            if (set_value == before) { note("fixed choice", String()); continue; }
            const EDF6MissionACImporter::PatchExportResult ac = EDF6MissionACImporter::export_patched_file(project, ac_out);
            String problem = ac.ok ? (ac.patch_count == 0 ? String("no change written") : String()) : ac.error;
            if (problem.is_empty()) {
                Reread again;
                if (!reread(again)) problem = "the result does not read back";
                else {
                    const Vector<Node *> now = rows(again.project);
                    if (form == "expression") { // another object or group: later steps may resolve differently
                        if (before.get_type() == Variant::STRING && !FileAccess::get_file_as_string(ac_out).contains(String(set_value))) problem = "the new expression is not in the result";
                    } else if (now.size() != bound.size() || now[bi]->get_class() != node->get_class()) problem = vformat("the result has %d steps instead of %d", now.size(), bound.size());
                    else {
                        const Variant got = now[bi]->get(StringName(prop));
                        const bool same = got == set_value || (got.get_type() == Variant::FLOAT && Math::is_equal_approx(double(got), double(set_value), 1e-4)) || (got.get_type() == Variant::VECTOR3 && Vector3(got).is_equal_approx(set_value));
                        if (!same) problem = "written " + String(ac.patch_notes.is_empty() ? String() : ac.patch_notes[0]) + ", read back as " + String(got);
                    }
                }
            }
            note(kind, problem);
            node->set(StringName(prop), before);
        }
    }

    // 2. Copies and deletions of groups and actions; a copied group is moved and gets another unit.
    for (Node *node : bound) {
        EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(node);
        if (!entity && !Object::cast_to<EDF6MissionAction>(node)) continue;
        const String type = String(entity ? "group " : "action ") + type_of(node);
        if (first_time("copy " + type)) {
            Node *copy = node->duplicate();
            node->get_parent()->add_child(copy);
            node->get_parent()->move_child(copy, node->get_index() + 1);
            EDF6MissionEntity3D *copied = Object::cast_to<EDF6MissionEntity3D>(copy);
            bool point = false, unit = false;
            if (copied) {
                const Dictionary copied_props = Dictionary(JSON::parse_string(copied->get_source_binding_json())).get("property_bindings", Dictionary());
                for (const char *name : { "rmpa_name", "special_spawn_location_expression", "story_point_expression" }) {
                    if (copied_props.has(name)) { point = String(Dictionary(copied_props[name]).get("original_text", "")).strip_edges().begins_with("\""); break; }
                }
                point = point && (String(copied->get_rmpa_source_binding_json()).contains("\"spawn\"") || String(copied->get_meta(SNAME("rmpa_shared_kind"), String())) == "spawn");
                if (point) copied->set_position(copied->get_position() + Vector3(5, 0, 7));
                unit = Dictionary(Dictionary(JSON::parse_string(copied->get_source_binding_json())).get("property_bindings", Dictionary())).has("resource_path") && copied->get_resource_path().to_lower().begins_with("app:/");
                if (unit) copied->set_resource_path("app:/object/AuditUnit.sgo");
            }
            const EDF6MissionACImporter::PatchExportResult ac = EDF6MissionACImporter::export_patched_file(project, ac_out);
            String problem = ac.ok ? String() : ac.error;
            if (problem.is_empty()) {
                Reread again;
                if (!reread(again)) problem = "the result does not read back";
                else if (rows(again.project).size() <= bound.size()) problem = "the copy is not in the result";
                const String text = FileAccess::get_file_as_string(ac_out);
                if (unit && text.count("AuditUnit.sgo") != 2) problem = vformat("new unit named %d times instead of 2 (group and Preload)", text.count("AuditUnit.sgo"));
            }
            const EDF6MissionRMPAImporter::PatchExportResult rm = EDF6MissionRMPAImporter::export_edited_file(project, rmpa_out);
            if (problem.is_empty() && !rm.ok) problem = "RMPA: " + rm.error;
            if (problem.is_empty()) {
                const EDF6MissionRMPAImporter::ParseResult out_rmpa = EDF6MissionRMPAImporter::parse_file(rmpa_out);
                if (out_rmpa.spawns.size() != rmpa.spawns.size() + (point ? 1 : 0)) problem = vformat("RMPA has %d spawn points instead of %d", out_rmpa.spawns.size(), rmpa.spawns.size() + (point ? 1 : 0));
                else if (point) {
                    bool found = false;
                    for (const EDF6MissionRMPAImporter::Spawn &s : out_rmpa.spawns) {
                        found = found || (s.name.contains("_copy") && s.p1.is_equal_approx(copied->get_global_position()) && FileAccess::get_file_as_string(ac_out).contains("\"" + s.name + "\""));
                    }
                    if (!found) problem = "the copy's spawn point is missing or not named in the AC";
                    if (out_rmpa.routes.size() != rmpa.routes.size() || out_rmpa.shapes.size() != rmpa.shapes.size() || out_rmpa.waypoints.size() != rmpa.waypoints.size()) problem = "RMPA lost routes or areas";
                } else if (FileAccess::get_file_as_bytes(rmpa_out) != FileAccess::get_file_as_bytes(rmpa_path)) problem = "RMPA changed";
            }
            note("copy " + type, problem.is_empty() ? problem : problem + statement(node));
            copy->get_parent()->remove_child(copy);
            memdelete(copy);
        }
        if (first_time("delete " + type)) {
            Node *parent = node->get_parent();
            const int index = node->get_index();
            parent->remove_child(node);
            const EDF6MissionACImporter::PatchExportResult ac = EDF6MissionACImporter::export_patched_file(project, ac_out);
            String problem = ac.ok ? String() : ac.error;
            if (problem.is_empty()) {
                Reread again;
                if (!reread(again)) problem = "the result does not read back";
                else if (rows(again.project).size() >= bound.size()) problem = "the deleted step is still in the result";
                const EDF6MissionRMPAImporter::PatchExportResult rm = EDF6MissionRMPAImporter::export_edited_file(project, rmpa_out);
                if (problem.is_empty() && !rm.ok) problem = "RMPA: " + rm.error;
                if (problem.is_empty() && EDF6MissionRMPAImporter::parse_file(rmpa_out).spawns.size() != rmpa.spawns.size()) problem = "RMPA lost a spawn point";
            }
            note("delete " + type, problem.is_empty() ? problem : problem + statement(node));
            parent->add_child(node);
            parent->move_child(node, index);
        }
    }

    // 3. Map and weather.
    {
        const String family = project->get_map_family(), weather = project->get_weather();
        project->set_map_family("IG_AUDIT_COPY");
        const EDF6MissionACImporter::PatchExportResult ac = EDF6MissionACImporter::export_patched_file(project, ac_out);
        String problem = ac.ok ? String() : ac.error;
        if (problem.is_empty()) {
            Reread again;
            const String text = FileAccess::get_file_as_string(ac_out).to_lower();
            if (!reread(again) || again.project->get_map_family() != "IG_AUDIT_COPY" || again.project->get_weather() != weather) problem = "map not read back";
            else if (!text.contains("preloadmap(\"app:/map/ig_audit_copy.mac\"")) problem = "PreloadMap not changed";
        }
        note("map", problem);
        project->set_map_family(family);
        project->set_weather("audit");
        const EDF6MissionACImporter::PatchExportResult w = EDF6MissionACImporter::export_patched_file(project, ac_out);
        Reread again;
        note("weather", !w.ok ? w.error : !reread(again) || again.project->get_weather() != "audit" || again.project->get_map_family() != family ? String("weather not read back") : String());
        project->set_weather(weather);
    }

    // 4. The same model given to one group only: a Preload line is added when the old one is still needed.
    for (Node *node : bound) {
        EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(node);
        if (!entity || !entity->get_resource_path().to_lower().begins_with("app:/")) continue;
        const String before = entity->get_resource_path();
        if (!Dictionary(Dictionary(JSON::parse_string(entity->get_source_binding_json())).get("property_bindings", Dictionary())).has("resource_path")) continue;
        entity->set_resource_path("app:/object/AuditUnit.sgo");
        const EDF6MissionACImporter::PatchExportResult ac = EDF6MissionACImporter::export_patched_file(project, ac_out);
        note("other unit", !ac.ok ? ac.error : FileAccess::get_file_as_string(ac_out).count("Preload(\"app:/object/AuditUnit.sgo\"") == 1 ? String() : String("no Preload"));
        entity->set_resource_path(before);
        break;
    }

    // 5. Places: spawn points, areas, route points; a group whose place another node owns must refuse to move.
    const TypedArray<Node> nodes = project->find_children("*", "", true, false);
    HashSet<String> done;
    for (int i = 0; i < nodes.size(); i++) {
        Node3D *spatial = Object::cast_to<Node3D>(nodes[i]);
        if (!spatial) continue;
        const String binding = spatial->get("rmpa_source_binding_json");
        const bool shared = spatial->has_meta(SNAME("rmpa_shared_position"));
        const String kind = shared ? "move shared " + String(spatial->get_meta(SNAME("rmpa_shared_kind"))) : binding.begins_with("{") ? "move " + String(Dictionary(JSON::parse_string(binding)).get("kind", "")) + " " + String(spatial->get_class()).trim_prefix("EDF6Mission") : String();
        if (kind.is_empty() || kind.begins_with("move route ") || done.has(kind)) continue;
        done.insert(kind);
        const Transform3D before = spatial->get_transform();
        spatial->set_position(before.origin + Vector3(2, 1, 3));
        EDF6MissionRMPAImporter::PatchExportResult rm = EDF6MissionRMPAImporter::export_edited_file(project, rmpa_out);
        const int moved = rm.spawn_patch_count + rm.waypoint_patch_count + rm.shape_patch_count;
        note(kind, shared ? (rm.ok ? String("a move that does nothing was accepted") : String()) : !rm.ok ? rm.error : moved != 1 ? vformat("%d records moved", moved) : String());
        spatial->set_transform(before);
        if (EDF6MissionArea3D *area = Object::cast_to<EDF6MissionArea3D>(spatial)) {
            const Vector3 size = area->get_box_size();
            const float diameter = area->get_diameter();
            area->set_box_size(size + Vector3(1, 1, 1));
            area->set_diameter(diameter + 1);
            rm = EDF6MissionRMPAImporter::export_edited_file(project, rmpa_out);
            note("resize area", !rm.ok ? rm.error : rm.shape_patch_count != 1 ? String("not one area changed") : String());
            area->set_box_size(size);
            area->set_diameter(diameter);
        }
    }
    const EDF6MissionACImporter::PatchExportResult last = EDF6MissionACImporter::export_patched_file(project, ac_out);
    const EDF6MissionRMPAImporter::PatchExportResult last_rmpa = EDF6MissionRMPAImporter::export_edited_file(project, rmpa_out);
    note("everything undone", !last.ok ? last.error : !last_rmpa.ok ? last_rmpa.error : FileAccess::get_file_as_bytes(ac_out) == FileAccess::get_file_as_bytes(p_ac_path) && FileAccess::get_file_as_bytes(rmpa_out) == FileAccess::get_file_as_bytes(rmpa_path) ? String() : String("not identical"));
    memdelete(scene);
    r["counts"] = counts;
    r["failures"] = failures;
    return r;
}
