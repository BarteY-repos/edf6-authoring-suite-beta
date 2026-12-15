#include "edf6_bundle_project.h"
#include "edf6_bundle_plugin.h"
#include "edf6_native_package_policy.h"
#include "core/templates/hash_map.h"

#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/io/resource_loader.h"
#include "core/templates/hash_set.h"
#include "core/config/project_settings.h"
#include "scene/resources/packed_scene.h"
#include "scene/main/scene_tree.h"
#include "scene/main/window.h"

#include "edf6_mission_authoring_nodes.h"
#include "edf6_map_weather.h"
#include "edf6_mission_compiler.h"
#include "edf6_mission_ac_importer.h"
#include "edf6_mission_rmpa_importer.h"

static String _bundle_safe_component(const String &p_value) {
    String out = p_value.strip_edges();
    const String bad = "\\/:*?\"<>|";
    for (int i = 0; i < bad.length(); i++) out = out.replace(String::chr(bad[i]), "_");
    out = out.replace("..", "_");
    return out.is_empty() ? "unnamed" : out;
}

static bool
_bundle_path_has_link_or_unverifiable_component(const String &p_path);

static bool _bundle_write_text(const String &p_path, const String &p_text, String &r_error) {
    // Staging is only checked at Build entry. A redirected generated AC,
    // manifest or Bundle Project temp path appearing later must never be
    // opened for WRITE through a symlink/junction into unrelated user data.
    if (_bundle_path_has_link_or_unverifiable_component(p_path)) {
        r_error = "Refusing Bundle text write through a linked/junction or unverified path: " + p_path;
        return false;
    }
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::WRITE);
    if (f.is_null()) { r_error = "Cannot write: " + p_path; return false; }
    if (!f->store_string(p_text) || f->get_error() != OK) { r_error = "Write failed: " + p_path; return false; }
    f->flush();
    if (f->get_error() != OK) { r_error = "Flush failed: " + p_path; return false; }
    return true;
}

static bool _bundle_write_text_atomic(const String &p_path, const String &p_text, String &r_error) {
    // R36R15: DirAccess::rename() may remove an existing destination before moving the
    // source on Windows. Keep a byte-for-byte backup until promotion has succeeded so
    // a failed/aborted save cannot destroy the last known-good Bundle Project.
    const String tmp = p_path + ".tmp-r36r15";
    const String backup = p_path + ".bak-r36r15";
    // Build output link guards do not protect the independent Bundle Project
    // JSON writer. A dangling symlink to a .tmp/.bak or final path may evade
    // FileAccess::exists() and redirect an atomic save outside its directory.
    auto paths_safe = [&]() -> bool {
        if (!_bundle_path_has_link_or_unverifiable_component(p_path) &&
                !_bundle_path_has_link_or_unverifiable_component(tmp) &&
                !_bundle_path_has_link_or_unverifiable_component(backup)) return true;
        r_error = "Bundle Project save refuses a symlink/junction or unverified final/staging/backup path: " + p_path;
        return false;
    };
    if (!paths_safe()) return false;
    if (FileAccess::exists(tmp) || DirAccess::dir_exists_absolute(tmp)) {
        Error cleanup = DirAccess::remove_absolute(tmp);
        if (cleanup != OK) { r_error = "Cannot clear stale temporary Bundle Project file: " + tmp; return false; }
    }
    if (FileAccess::exists(backup) || DirAccess::dir_exists_absolute(backup)) {
        // A previous interrupted save left recovery evidence. Do not overwrite it.
        r_error = "Bundle Project recovery backup already exists; reopen the project before saving: " + backup;
        return false;
    }
    if (!_bundle_write_text(tmp, p_text, r_error)) return false;

    const bool had_final = FileAccess::exists(p_path);
    if (had_final) {
        Error copy_old = DirAccess::copy_absolute(p_path, backup);
        if (copy_old != OK) {
            DirAccess::remove_absolute(tmp);
            r_error = "Cannot preserve previous Bundle Project before save: " + p_path;
            return false;
        }
    }

    // Re-check immediately before replacement. A redirected final/temp/backup
    // appearing while the temporary JSON is written must not be promoted.
    if (!paths_safe()) return false;

    Error promote = DirAccess::rename_absolute(tmp, p_path);
    if (promote != OK) {
        DirAccess::remove_absolute(tmp);
        if (had_final && FileAccess::exists(backup) && !FileAccess::exists(p_path)) {
            Error restore = DirAccess::copy_absolute(backup, p_path);
            if (restore != OK) {
                r_error = "Bundle Project save failed and previous project could not be restored. Recovery backup preserved: " + backup;
                return false;
            }
        }
        r_error = "Cannot replace Bundle Project; previous project was preserved: " + p_path;
        return false;
    }

    if (had_final && FileAccess::exists(backup)) {
        // Promotion is already committed. Cleanup failure must not be reported as a
        // failed save, otherwise editor memory can stay on the old candidate while the
        // new JSON is already on disk. Preserve the backup and let reopen retry cleanup.
        DirAccess::remove_absolute(backup);
    }
    return true;
}

static bool _bundle_write_bytes(const String &p_path, const Vector<uint8_t> &p_bytes, String &r_error) {
    if (_bundle_path_has_link_or_unverifiable_component(p_path)) {
        r_error = "Refusing Bundle binary write through a linked/junction or unverified path: " + p_path;
        return false;
    }
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::WRITE);
    if (f.is_null()) { r_error = "Cannot write: " + p_path; return false; }
    if (!f->store_buffer(p_bytes) || f->get_error() != OK) { r_error = "Write failed: " + p_path; return false; }
    f->flush();
    if (f->get_error() != OK) { r_error = "Flush failed: " + p_path; return false; }
    return true;
}

static bool _bundle_path_exists(const String &p_path) {
    if (p_path.begins_with("res://") || p_path.begins_with("user://")) {
        const String global = ProjectSettings::get_singleton()->globalize_path(p_path);
        return FileAccess::exists(global) || DirAccess::dir_exists_absolute(global);
    }
    return FileAccess::exists(p_path) || DirAccess::dir_exists_absolute(p_path);
}

static String _bundle_globalize(const String &p_path) {
    if (p_path.begins_with("res://") || p_path.begins_with("user://")) return ProjectSettings::get_singleton()->globalize_path(p_path);
    return p_path;
}

// A lexical source/output overlap check is insufficient when an authoring
// directory or a previous Build output contains a symlink/junction. Following
// such a directory during recursive copy/cleanup can traverse outside the
// selected root (or recurse forever through a link cycle). Fail closed at
// every existing ancestor, including Windows junction/reparse-point paths.
static bool _bundle_path_has_link_or_unverifiable_component(const String &p_path) {
    Ref<DirAccess> filesystem = DirAccess::create(DirAccess::ACCESS_FILESYSTEM);
    if (filesystem.is_null()) return true;
    String component = _bundle_globalize(p_path).simplify_path();
    while (!component.is_empty()) {
        if (filesystem->is_link(component)) return true;
        const String parent = component.get_base_dir();
        if (parent.is_empty() || parent == component) break;
        component = parent;
    }
    return false;
}

static String _bundle_compare_path(const String &p_path) {
    String out = _bundle_globalize(p_path).replace("\\", "/").simplify_path();
    while (out.length() > 1 && out.ends_with("/")) out = out.left(out.length() - 1);
    return out.to_lower();
}

static bool _bundle_paths_overlap(const String &p_a, const String &p_b) {
    const String a = _bundle_compare_path(p_a);
    const String b = _bundle_compare_path(p_b);
    if (a.is_empty() || b.is_empty()) return false;
    return a == b || a.begins_with(b + "/") || b.begins_with(a + "/");
}


static bool _bundle_windows_portable_component(const String &p_value) {
    if (p_value.is_empty() || p_value.ends_with(".") || p_value.ends_with(" ")) return false;
    for (int i = 0; i < p_value.length(); i++) if (p_value[i] < 32) return false;
    const String upper = p_value.to_upper();
    const int dot = upper.find(".");
    const String base = dot >= 0 ? upper.substr(0, dot) : upper;
    if (base == "CON" || base == "PRN" || base == "AUX" || base == "NUL" || base == "CLOCK$") return false;
    if (base.length() == 4 && ((base.begins_with("COM") || base.begins_with("LPT")) && base[3] >= '1' && base[3] <= '9')) return false;
    return true;
}

static bool _bundle_valid_logical_id(const String &p_id) {
    if (p_id.is_empty() || p_id.length() > 64 || !_bundle_windows_portable_component(p_id)) return false;
    auto first_ok = [](char32_t c) { return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9'); };
    auto rest_ok = [&](char32_t c) { return first_ok(c) || c == '.' || c == '_' || c == '-'; };
    if (!first_ok(p_id[0])) return false;
    for (int i = 1; i < p_id.length(); i++) if (!rest_ok(p_id[i])) return false;
    return true;
}

static bool _bundle_valid_mission_id(const String &p_id) {
    if (p_id.is_empty() || p_id.length() > 128 || p_id.contains("..") || !_bundle_windows_portable_component(p_id)) return false;
    auto alnum = [](char32_t c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9'); };
    if (!alnum(p_id[0])) return false;
    for (int i = 1; i < p_id.length(); i++) {
        const char32_t c = p_id[i];
        if (!(alnum(c) || c == '.' || c == '_' || c == '-')) return false;
    }
    return true;
}

String EDF6BundleProject::loader_mission_id(const String &p_id) {
    const String id = p_id.to_upper();
    if ((id.begins_with("M") && id.length() >= 2) || (id.begins_with("DM") && id.length() >= 3)) return p_id;
    return "MISSION_" + p_id;
}

bool EDF6BundleProject::loader_mission_ids_gate(const Project &p, String &r_error) {
    for (const LogicalPack &pack : p.packs) for (const MissionRef &mission : pack.missions) {
        if (loader_mission_id(mission.id) == mission.id) continue;
        r_error = "Mission " + pack.id + "/" + mission.id + ": the game would refuse the whole Bundle, because a mission ID must start with M or DM. Open this mission and use Refresh Selected Mission from Scene; its ID becomes " + loader_mission_id(mission.id) + ".";
        return false;
    }
    return true;
}

static bool _bundle_valid_runtime_path(const String &p_path) {
    const String trimmed = p_path.strip_edges();
    if (trimmed != p_path) return false;
    String rel = trimmed.replace("\\", "/");
    if (rel.begins_with("app:/")) rel = rel.substr(5);
    while (rel.begins_with("/")) rel = rel.substr(1);
    if (rel.is_empty() || rel.ends_with("/") || rel.contains(":") || rel.contains("//")) return false;
    const String bad = "*?\"<>|";
    for (int i = 0; i < bad.length(); i++) if (rel.contains(String::chr(bad[i]))) return false;
    PackedStringArray parts = rel.split("/", false);
    for (int i = 0; i < parts.size(); i++) {
        if (parts[i] == "." || parts[i] == ".." || parts[i].is_empty() || parts[i].strip_edges() != parts[i] || !_bundle_windows_portable_component(parts[i])) return false;
    }
    return true;
}

static String _bundle_runtime_collision_key(const String &p_path) {
    String rel = p_path.replace("\\", "/");
    if (rel.begins_with("app:/")) rel = rel.substr(5);
    while (rel.begins_with("/")) rel = rel.substr(1);
    return rel.to_lower();
}

static bool _bundle_remove_tree(const String &p_path, String &r_error, int p_depth, int &r_entries, bool p_inspect_only) {
    // A stale output or interrupted staging/backup tree is not constrained by
    // the *source* copy/signature budgets. Preflight the entire cleanup before
    // deleting anything, then bound the deletion pass independently as well.
    if (p_depth > 48 || r_entries >= 16384) {
        r_error = "Bundle cleanup exceeded its 48-level / 16384-entry traversal limit: " + p_path;
        return false;
    }
    r_entries++;
    const String path = _bundle_globalize(p_path);
    if (_bundle_path_has_link_or_unverifiable_component(path)) {
        r_error = "Refusing to recursively clean a Bundle output through a symlink/junction or unverified filesystem path: " + path;
        return false;
    }
    if (FileAccess::exists(path)) {
        if (p_inspect_only) return true;
        Error e = DirAccess::remove_absolute(path);
        if (e != OK) { r_error = "Cannot remove stale output file: " + path; return false; }
        return true;
    }
    if (!DirAccess::dir_exists_absolute(path)) return true;
    Ref<DirAccess> d = DirAccess::open(path);
    if (d.is_null()) { r_error = "Cannot open stale output directory: " + path; return false; }
    if (d->list_dir_begin() != OK) { r_error = "Cannot list stale output directory: " + path; return false; }
    String name;
    while (true) {
        name = d->get_next();
        if (name.is_empty()) break;
        if (name == "." || name == "..") continue;
        if (!_bundle_remove_tree(path.path_join(name), r_error, p_depth + 1, r_entries, p_inspect_only)) { d->list_dir_end(); return false; }
    }
    d->list_dir_end();
    if (p_inspect_only) return true;
    Error e = DirAccess::remove_absolute(path);
    if (e != OK) { r_error = "Cannot remove stale output directory: " + path; return false; }
    return true;
}

static bool _bundle_remove_tree(const String &p_path, String &r_error) {
    int total_entries = 0;
    if (!_bundle_remove_tree(p_path, r_error, 0, total_entries, true)) return false;
    total_entries = 0;
    return _bundle_remove_tree(p_path, r_error, 0, total_entries, false);
}

static bool _bundle_copy_file(const String &p_src, const String &p_dst, String &r_error) {
    const String src = _bundle_globalize(p_src);
    const String dst = _bundle_globalize(p_dst);
    if (_bundle_path_has_link_or_unverifiable_component(src) || _bundle_path_has_link_or_unverifiable_component(dst)) {
        r_error = "Refusing Bundle asset copy through a symlink/junction or unverified filesystem path: " + src + " -> " + dst;
        return false;
    }
    Error mk = DirAccess::make_dir_recursive_absolute(dst.get_base_dir());
    if (mk != OK && mk != ERR_ALREADY_EXISTS) { r_error = "Cannot create directory for: " + dst; return false; }
    if (_bundle_path_has_link_or_unverifiable_component(dst)) { r_error = "Bundle asset destination redirected after directory creation: " + dst; return false; }
    Error e = DirAccess::copy_absolute(src, dst);
    if (e != OK) { r_error = "Cannot copy " + src + " -> " + dst; return false; }
    return true;
}

static bool _bundle_copy_tree(const String &p_src, const String &p_dst, String &r_error, int p_depth, int &r_entries) {
    // Build Current Pack and Build Bundle do not run the editor's Publish
    // signature gate. Bound the actual copy as well, across ALL override
    // assets, so a large/deep source tree cannot recurse without limit.
    if (p_depth > 48 || r_entries >= 16384) {
        r_error = "Bundle override copy exceeded its 48-level / 16384-entry traversal limit: " + p_src;
        return false;
    }
    r_entries++;
    const String src = _bundle_globalize(p_src);
    const String dst = _bundle_globalize(p_dst);
    if (_bundle_path_has_link_or_unverifiable_component(src) || _bundle_path_has_link_or_unverifiable_component(dst)) {
        r_error = "Refusing Bundle directory copy through a symlink/junction or unverified filesystem path: " + src + " -> " + dst;
        return false;
    }
    if (FileAccess::exists(src)) return _bundle_copy_file(src, dst, r_error);
    Ref<DirAccess> d = DirAccess::open(src);
    if (d.is_null()) { r_error = "Override source does not exist: " + src; return false; }
    Error mk = DirAccess::make_dir_recursive_absolute(dst);
    if (mk != OK && mk != ERR_ALREADY_EXISTS) { r_error = "Cannot create override directory: " + dst; return false; }
    if (_bundle_path_has_link_or_unverifiable_component(dst)) { r_error = "Bundle directory destination redirected after creation: " + dst; return false; }
    if (d->list_dir_begin() != OK) { r_error = "Cannot enumerate Bundle asset source directory: " + src; return false; }
    // Preserve the established three-argument recursive call contract while
    // propagating depth/total-entry state to the bounded implementation.
    auto _bundle_copy_tree = [&](const String &p_child_src, const String &p_child_dst, String &r_child_error) -> bool {
        return ::_bundle_copy_tree(p_child_src, p_child_dst, r_child_error, p_depth + 1, r_entries);
    };
    String name;
    while (true) {
        name = d->get_next();
        if (name.is_empty()) break;
        if (name == "." || name == "..") continue;
        const String s = src.path_join(name);
        const String t = dst.path_join(name);
        if (d->current_is_dir()) {
            if (!_bundle_copy_tree(s, t, r_error)) { d->list_dir_end(); return false; }
        } else {
            if (r_entries >= 16384) { d->list_dir_end(); r_error = "Bundle override copy exceeded its 16384-entry traversal limit: " + src; return false; }
            r_entries++;
            if (!_bundle_copy_file(s, t, r_error)) { d->list_dir_end(); return false; }
        }
    }
    d->list_dir_end();
    return true;
}

static EDF6MissionProject3D *_bundle_find_mission_project(Node *p_root) {
    if (!p_root) return nullptr;
    if (EDF6MissionProject3D *project = Object::cast_to<EDF6MissionProject3D>(p_root)) return project;
    for (int i = 0; i < p_root->get_child_count(); i++) {
        if (EDF6MissionProject3D *project = _bundle_find_mission_project(p_root->get_child(i))) return project;
    }
    return nullptr;
}

static bool _bundle_mission_scene_schema_allows_output(EDF6MissionProject3D *p_project, String &r_error) {
    r_error.clear();
    if (!p_project) { r_error = "Mission scene has no EDF6MissionProject3D."; return false; }
    const StringName schema_meta = SNAME("edf6_mission_studio_scene_schema");
    if (!p_project->has_meta(schema_meta)) return true; // supported legacy/unversioned scene
    const String schema = String(p_project->get_meta(schema_meta)).strip_edges();
    if (schema == "EDF6_MISSION_STUDIO_SCENE_PROJECT_V1") return true;
    if (schema.begins_with("EDF6_MISSION_STUDIO_SCENE_PROJECT_V")) {
        r_error = "Mission scene uses a newer unsupported editable schema: " + schema;
    } else {
        r_error = "Mission scene uses an unrecognized editable schema: " + schema;
    }
    return false;
}

static bool _bundle_validate_source_owned_scene(EDF6MissionProject3D *p_project, String &r_error) {
    r_error.clear();
    if (!_bundle_mission_scene_schema_allows_output(p_project, r_error)) return false;
    const String mode = p_project->get_source_mode();
    if (mode == "generated") return true;
    if (mode == "imported_lossless") {
        const String ac_path = p_project->get_source_ac_path();
        if (ac_path.is_empty() || !FileAccess::exists(ac_path)) { r_error = "Imported Lossless source MISSION.AC is missing: " + ac_path; return false; }
        const String expected_ac = p_project->get_source_ac_sha256().to_lower();
        const String actual_ac = FileAccess::get_sha256(ac_path).to_lower();
        if (expected_ac.is_empty() || expected_ac != actual_ac) { r_error = "Imported Lossless source MISSION.AC drifted since import."; return false; }
        const EDF6MissionACImporter::ImportResult parsed_ac = EDF6MissionACImporter::parse_file(ac_path);
        if (!parsed_ac.valid) { r_error = "Imported Lossless source MISSION.AC no longer parses: " + parsed_ac.error; return false; }
        const String rmpa_path = p_project->get_source_rmpa_path();
        if (rmpa_path.is_empty() || !FileAccess::exists(rmpa_path)) { r_error = "Imported Lossless bundle build requires a paired source MISSION.RMPA."; return false; }
        const String expected_rmpa = p_project->get_source_rmpa_sha256().to_lower();
        const String actual_rmpa = FileAccess::get_sha256(rmpa_path).to_lower();
        if (expected_rmpa.is_empty() || expected_rmpa != actual_rmpa) { r_error = "Imported Lossless source MISSION.RMPA drifted since pairing."; return false; }
        const EDF6MissionRMPAImporter::ParseResult parsed_rmpa = EDF6MissionRMPAImporter::parse_file(rmpa_path);
        if (!parsed_rmpa.valid) { r_error = "Imported Lossless source MISSION.RMPA no longer parses: " + parsed_rmpa.error; return false; }
        return true;
    }
    if (mode == "expert_source") {
        const String text = p_project->get_expert_ac_text();
        if (text.strip_edges().is_empty()) { r_error = "Expert Source MISSION.AC is empty."; return false; }
        const EDF6MissionACImporter::ImportResult parsed = EDF6MissionACImporter::parse_text(text);
        if (!parsed.valid) { r_error = "Expert Source is not structurally parseable by the bounded parser: " + parsed.error; return false; }
        const String origin = p_project->get_expert_origin_mode();
        if (origin == "generated") return true;
        if (origin == "imported_lossless") {
            const String rmpa_path = p_project->get_source_rmpa_path();
            if (rmpa_path.is_empty() || !FileAccess::exists(rmpa_path)) { r_error = "Expert Source forked from Imported Lossless requires the paired source MISSION.RMPA for Bundle/Test output."; return false; }
            const String expected_rmpa = p_project->get_source_rmpa_sha256().to_lower();
            const String actual_rmpa = FileAccess::get_sha256(rmpa_path).to_lower();
            if (expected_rmpa.is_empty() || expected_rmpa != actual_rmpa) { r_error = "Expert Source paired MISSION.RMPA drifted since import."; return false; }
            const EDF6MissionRMPAImporter::ParseResult parsed_rmpa = EDF6MissionRMPAImporter::parse_file(rmpa_path);
            if (!parsed_rmpa.valid) { r_error = "Expert Source paired MISSION.RMPA no longer parses: " + parsed_rmpa.error; return false; }
            return true;
        }
        r_error = "Expert Source origin is missing or unsupported: " + origin;
        return false;
    }
    r_error = "Unsupported mission source_mode for Bundle output: " + mode;
    return false;
}

String EDF6BundleProject::schema_name() { return "EDF6_MISSION_BUNDLE_PROJECT_V1"; }

String EDF6BundleProject::distribution_name(AssetDistribution p_distribution) {
    switch (p_distribution) {
        case ASSET_GLOBAL_DEPENDENCY: return "global_dependency";
        case ASSET_BUNDLE_OVERRIDE: return "bundle_override";
        case ASSET_PACK_OVERRIDE: return "pack_override";
    }
    return "global_dependency";
}

bool EDF6BundleProject::parse_distribution(const String &p_name, AssetDistribution &r_distribution) {
    if (p_name == "global_dependency") { r_distribution = ASSET_GLOBAL_DEPENDENCY; return true; }
    if (p_name == "bundle_override") { r_distribution = ASSET_BUNDLE_OVERRIDE; return true; }
    if (p_name == "pack_override") { r_distribution = ASSET_PACK_OVERRIDE; return true; }
    return false;
}

const char *EDF6BundleProject::difficulty_name(int p_index) {
    static const char *names[DIFFICULTY_COUNT] = { "EASY", "NORMAL", "HARD", "HARDEST", "INFERNO" };
    ERR_FAIL_INDEX_V(p_index, DIFFICULTY_COUNT, "");
    return names[p_index];
}

// The rules of Mod Platform's parse_mode_limits: a Bundle it would refuse must not be published.
// r_limits gets whole numbers as int, so the text of a saved and reopened project stays the same.
static bool _bundle_read_limits(const Variant &p_value, const String &p_pack_id, Dictionary &r_limits, String &r_error) {
    const String where = "Pack " + p_pack_id + " limits: ";
    r_limits = Dictionary();
    if (p_value.get_type() == Variant::NIL) return true;
    if (p_value.get_type() != Variant::DICTIONARY) { r_error = where + "must be an object."; return false; }
    const Dictionary source = p_value;
    const Array difficulties = source.keys();
    for (int i = 0; i < difficulties.size(); i++) {
        const String difficulty = difficulties[i];
        bool known = false;
        for (int d = 0; d < EDF6BundleProject::DIFFICULTY_COUNT; d++) known = known || difficulty == EDF6BundleProject::difficulty_name(d);
        if (!known || source[difficulties[i]].get_type() != Variant::DICTIONARY) { r_error = where + "unknown or invalid difficulty " + difficulty + "."; return false; }
        const Dictionary row = source[difficulties[i]];
        const Array keys = row.keys();
        Dictionary out;
        for (int k = 0; k < keys.size(); k++) {
            const String key = keys[k];
            const Variant value = row[keys[k]];
            const String field = difficulty + " " + key;
            if (key == "enemy_hp" || key == "enemy_attack") {
                const double factor = value;
                if (!value.is_num() || !(factor >= 0.01 && factor <= 100.0)) { r_error = where + field + " must be from 0.01 to 100 (1% to 10000%)."; return false; }
                out[key] = factor;
                continue;
            }
            const double highest = key == "armor_limit" ? 1000000.0 : 250.0;
            if (key != "weapon_drop" && key != "weapon_limit" && key != "armor_limit") { r_error = where + "unknown value " + field + "."; return false; }
            const Array pair = value.get_type() == Variant::ARRAY ? Array(value) : Array();
            // weapon_drop: [highest in the first mission, highest in the last mission, levels below]; without the third the campaign's width.
            if (pair.size() != 2 && !(key == "weapon_drop" && pair.size() == 3)) { r_error = where + field + " needs two numbers: first mission, last mission."; return false; }
            Array whole;
            for (int n = 0; n < pair.size(); n++) {
                const double number = pair[n];
                if (!pair[n].is_num() || !(number >= 0.0 && number <= highest) || number != Math::floor(number)) { r_error = where + field + " must be a whole number from 0 to " + itos(int64_t(highest)) + "."; return false; }
                whole.push_back(int64_t(number));
            }
            if (key != "weapon_drop" && (int64_t(whole[0]) == 0) != (int64_t(whole[1]) == 0)) { r_error = where + field + ": set both numbers to 0 for no limit, or both to 1 or more."; return false; }
            out[key] = whole;
        }
        if (!out.is_empty()) r_limits[difficulty] = out;
    }
    return true;
}

static Dictionary _bundle_mission_dict(const EDF6BundleProject::MissionRef &m) {
    Dictionary d; d["id"] = m.id; d["title"] = m.title; d["scene_path"] = m.scene_path; d["enabled"] = m.enabled; return d;
}

static Dictionary _bundle_pack_dict(const EDF6BundleProject::LogicalPack &p) {
    Dictionary d; d["id"] = p.id; d["name"] = p.name; if (!p.description.is_empty()) d["description"] = p.description; d["preferred_dev_slot"] = p.preferred_dev_slot;
    if (!p.mode_config_source_path.strip_edges().is_empty() || p.mode_config_source_slot >= 0) {
        Dictionary mc; mc["path"] = p.mode_config_source_path; mc["source_slot"] = p.mode_config_source_slot; d["mode_config_source"] = mc;
    }
    if (!p.mode_limits.is_empty()) d["mode_limits"] = p.mode_limits;
    Array missions; for (int i = 0; i < p.missions.size(); i++) missions.push_back(_bundle_mission_dict(p.missions[i])); d["missions"] = missions; return d;
}

static Dictionary _bundle_asset_dict(const EDF6BundleProject::AssetRef &a) {
    Dictionary d; d["id"] = a.id; d["runtime_path"] = a.runtime_path; d["source_path"] = a.source_path; d["distribution"] = EDF6BundleProject::distribution_name(a.distribution); d["pack_id"] = a.pack_id; d["required"] = a.required; return d;
}

String EDF6BundleProject::to_json(const Project &p_project) {
    Dictionary root; root["schema"] = schema_name(); root["format"] = 1; root["id"] = p_project.id; root["name"] = p_project.name; root["version"] = p_project.version; root["author"] = p_project.author;
    Array packs; for (int i = 0; i < p_project.packs.size(); i++) packs.push_back(_bundle_pack_dict(p_project.packs[i])); root["packs"] = packs;
    Array assets; for (int i = 0; i < p_project.assets.size(); i++) assets.push_back(_bundle_asset_dict(p_project.assets[i])); root["assets"] = assets;
    if (!p_project.plugins.is_empty()) {
        Array plugins; for (const String &source : p_project.plugins) { Dictionary plugin; plugin["source_path"] = source; plugins.push_back(plugin); }
        root["plugins"] = plugins;
    }
    Dictionary policy; Array precedence; precedence.push_back("pack_override"); precedence.push_back("bundle_override"); precedence.push_back("global_mods"); precedence.push_back("vanilla"); policy["resource_precedence"] = precedence; policy["physical_missionpack_identity"] = "runtime_only"; root["runtime_policy"] = policy;
    return JSON::stringify(root, "  ", false, true);
}

bool EDF6BundleProject::save(const String &p_path, const Project &p_project, String &r_error) {
    if (!validate(p_project, r_error, false)) return false;
    const String output_path = _bundle_globalize(p_path);
    if (_bundle_path_has_link_or_unverifiable_component(output_path)) {
        r_error = "Bundle Project save path contains a symlink/junction or an unverified filesystem component: " + output_path;
        return false;
    }
    Error mk = DirAccess::make_dir_recursive_absolute(output_path.get_base_dir());
    if (mk != OK && mk != ERR_ALREADY_EXISTS) { r_error = "Cannot create Bundle Project directory."; return false; }
    if (_bundle_path_has_link_or_unverifiable_component(output_path)) {
        r_error = "Bundle Project save directory was redirected after creation: " + output_path;
        return false;
    }
    return _bundle_write_text_atomic(output_path, to_json(p_project), r_error);
}

bool EDF6BundleProject::load(const String &p_path, Project &r_project, String &r_error) {
    const String final_path = _bundle_globalize(p_path);
    const String backup_path = final_path + ".bak-r36r15";
    if (_bundle_path_has_link_or_unverifiable_component(final_path)) {
        r_error = "Bundle Project load refuses a linked/junction or unverified project path: " + final_path;
        return false;
    }

    auto parse_project_file = [&](const String &read_path, Project &r_loaded, String &r_parse_error) -> bool {
        Ref<FileAccess> f = FileAccess::open(read_path, FileAccess::READ);
        if (f.is_null()) { r_parse_error = "Cannot open Bundle Project: " + read_path; return false; }
        Variant parsed = JSON::parse_string(f->get_as_text());
        if (parsed.get_type() != Variant::DICTIONARY) { r_parse_error = "Bundle Project root is not an object."; return false; }
        Dictionary d = parsed;

        auto require_string = [&](const Dictionary &obj, const String &key, String &out, bool required = true, const String &fallback = String()) -> bool {
            if (!obj.has(key)) {
                if (!required) { out = fallback; return true; }
                r_parse_error = "Bundle Project field is missing: " + key; return false;
            }
            Variant v = obj[key];
            if (v.get_type() != Variant::STRING) { r_parse_error = "Bundle Project field must be a string: " + key; return false; }
            out = String(v); return true;
        };
        auto require_bool = [&](const Dictionary &obj, const String &key, bool &out, bool required = true, bool fallback = false) -> bool {
            if (!obj.has(key)) {
                if (!required) { out = fallback; return true; }
                r_parse_error = "Bundle Project field is missing: " + key; return false;
            }
            Variant v = obj[key];
            if (v.get_type() != Variant::BOOL) { r_parse_error = "Bundle Project field must be a boolean: " + key; return false; }
            out = bool(v); return true;
        };
        auto require_int = [&](const Dictionary &obj, const String &key, int &out, bool required = true, int fallback = 0) -> bool {
            if (!obj.has(key)) {
                if (!required) { out = fallback; return true; }
                r_parse_error = "Bundle Project field is missing: " + key; return false;
            }
            Variant v = obj[key];
            double n = 0.0;
            if (v.get_type() == Variant::INT) n = double(int64_t(v));
            else if (v.get_type() == Variant::FLOAT) n = double(v);
            else { r_parse_error = "Bundle Project field must be an integer number: " + key; return false; }
            if (n < -2147483648.0 || n > 2147483647.0) { r_parse_error = "Bundle Project integer field is out of range: " + key; return false; }
            const int64_t iv = int64_t(n);
            if (double(iv) != n) { r_parse_error = "Bundle Project field must be an integral number: " + key; return false; }
            out = int(iv); return true;
        };
        auto require_array = [&](const Dictionary &obj, const String &key, Array &out) -> bool {
            if (!obj.has(key) || obj[key].get_type() != Variant::ARRAY) { r_parse_error = "Bundle Project field must be an array: " + key; return false; }
            out = obj[key]; return true;
        };

        String schema;
        if (!require_string(d, "schema", schema) || schema != schema_name()) { if (r_parse_error.is_empty()) r_parse_error = "Unsupported Bundle Project schema."; return false; }
        int format = 0;
        if (!require_int(d, "format", format) || format != 1) { if (r_parse_error.is_empty()) r_parse_error = "Unsupported Bundle Project format."; return false; }

        Project p;
        if (!require_string(d, "id", p.id) || !require_string(d, "name", p.name) || !require_string(d, "version", p.version, false, "0.1.0") || !require_string(d, "author", p.author, false, "")) return false;

        Array packs;
        if (!require_array(d, "packs", packs)) return false;
        for (int i = 0; i < packs.size(); i++) {
            if (packs[i].get_type() != Variant::DICTIONARY) { r_parse_error = "Pack entry is not an object."; return false; }
            Dictionary pd = packs[i];
            LogicalPack pack;
            if (!require_string(pd, "id", pack.id) || !require_string(pd, "name", pack.name) || !require_string(pd, "description", pack.description, false, "") || !require_int(pd, "preferred_dev_slot", pack.preferred_dev_slot, false, -1)) return false;
            Variant mode_source_v = pd.get("mode_config_source", Variant());
            if (mode_source_v.get_type() == Variant::DICTIONARY) {
                Dictionary mc = mode_source_v;
                if (!require_string(mc, "path", pack.mode_config_source_path) || !require_int(mc, "source_slot", pack.mode_config_source_slot)) return false;
                pack.mode_config_source_path = pack.mode_config_source_path.strip_edges();
            } else if (mode_source_v.get_type() != Variant::NIL) {
                r_parse_error = "mode_config_source must be an object for pack " + pack.id; return false;
            }
            if (!_bundle_read_limits(pd.get("mode_limits", Variant()), pack.id, pack.mode_limits, r_parse_error)) return false;
            Array missions;
            if (!require_array(pd, "missions", missions)) return false;
            for (int m = 0; m < missions.size(); m++) {
                if (missions[m].get_type() != Variant::DICTIONARY) { r_parse_error = "Mission entry is not an object."; return false; }
                Dictionary md = missions[m];
                MissionRef mr;
                if (!require_string(md, "id", mr.id) || !require_string(md, "title", mr.title, false, "") || !require_string(md, "scene_path", mr.scene_path) || !require_bool(md, "enabled", mr.enabled, false, true)) return false;
                pack.missions.push_back(mr);
            }
            p.packs.push_back(pack);
        }

        Array assets;
        if (!require_array(d, "assets", assets)) return false;
        for (int i = 0; i < assets.size(); i++) {
            if (assets[i].get_type() != Variant::DICTIONARY) { r_parse_error = "Asset entry is not an object."; return false; }
            Dictionary ad = assets[i];
            AssetRef ar;
            String distribution;
            if (!require_string(ad, "id", ar.id) || !require_string(ad, "runtime_path", ar.runtime_path) || !require_string(ad, "source_path", ar.source_path, false, "") || !require_string(ad, "distribution", distribution) || !require_string(ad, "pack_id", ar.pack_id, false, "") || !require_bool(ad, "required", ar.required, false, true)) return false;
            if (!parse_distribution(distribution, ar.distribution)) { r_parse_error = "Unknown asset distribution for " + ar.id; return false; }
            p.assets.push_back(ar);
        }
        if (d.has("plugins")) {
            Array plugins;
            if (!require_array(d, "plugins", plugins)) return false;
            for (int i = 0; i < plugins.size(); i++) {
                if (plugins[i].get_type() != Variant::DICTIONARY) { r_parse_error = "Plugin entry is not an object."; return false; }
                String source;
                if (!require_string(plugins[i], "source_path", source)) return false;
                p.plugins.push_back(source);
            }
        }
        if (!validate(p, r_parse_error, false, false)) return false;
        r_loaded = p;
        return true;
    };

    Project loaded;
    String primary_error;
    if (parse_project_file(final_path, loaded, primary_error)) {
        // A complete final file wins. A leftover backup means promotion completed but
        // cleanup was interrupted. Remove it best-effort; failure is non-destructive
        // and a later reopen can retry cleanup before the next save.
        if (FileAccess::exists(backup_path) &&
                !_bundle_path_has_link_or_unverifiable_component(backup_path)) DirAccess::remove_absolute(backup_path);
        r_project = loaded;
        return true;
    }

    if (FileAccess::exists(backup_path)) {
        if (_bundle_path_has_link_or_unverifiable_component(backup_path)) {
            r_error = "Bundle Project recovery refuses a linked/junction or unverified backup: " + backup_path;
            return false;
        }
        Project recovered;
        String backup_error;
        if (parse_project_file(backup_path, recovered, backup_error)) {
            // Primary is missing or invalid. Copy, don't rename, so a failed restore
            // never consumes the only known-good recovery copy.
            if (_bundle_path_has_link_or_unverifiable_component(final_path) ||
                    _bundle_path_has_link_or_unverifiable_component(backup_path)) {
                r_error = "Bundle Project recovery path was redirected before restoration: " + backup_path;
                return false;
            }
            Error restore = DirAccess::copy_absolute(backup_path, final_path);
            if (restore != OK) { r_error = "Bundle Project recovery backup is valid, but could not be restored: " + backup_path; return false; }
            DirAccess::remove_absolute(backup_path); // best-effort after successful restore
            r_project = recovered;
            r_error = "Recovered Bundle Project from previous-version backup after primary open failed: " + primary_error;
            return true;
        }
        r_error = "Bundle Project and recovery backup are both invalid. Primary: " + primary_error + " Backup: " + backup_error;
        return false;
    }

    r_error = primary_error;
    return false;
}

// Two copies of one game map carry the same unedited files (distant terrain) under the
// same game names. They are one resource for the game and for Mod Platform when the bytes
// are equal. Every save asks again, so the SHA is kept while size and time stay the same;
// Validate and Publish always read the files.
static bool _bundle_same_file(const String &p_a, const String &p_b, bool p_read_again) {
    const String a = _bundle_globalize(p_a), b = _bundle_globalize(p_b);
    if (_bundle_compare_path(a) == _bundle_compare_path(b)) return true;
    const int64_t size = FileAccess::get_size(a);
    if (size < 0 || size != FileAccess::get_size(b)) return false;
    static HashMap<String, String> known;
    auto sha_of = [&](const String &p_path) -> String {
        const String key = p_path + "|" + itos(size) + "|" + itos(int64_t(FileAccess::get_modified_time(p_path)));
        if (!p_read_again) if (const String *cached = known.getptr(key)) return *cached;
        if (known.size() > 4096) known.clear();
        const String sha = FileAccess::get_sha256(p_path);
        known[key] = sha;
        return sha;
    };
    const String sha = sha_of(a);
    return !sha.is_empty() && sha == sha_of(b);
}

bool EDF6BundleProject::validate(const Project &p, String &r_error, bool p_require_sources, bool p_compare_shared) {
    if (p.id.strip_edges().is_empty() || p.name.strip_edges().is_empty()) { r_error = "Bundle id/name is empty."; return false; }
    if (!_bundle_valid_logical_id(p.id)) { r_error = "Bundle id must match MPPP V0 logical-id contract: [a-z0-9][a-z0-9._-]{0,63}."; return false; }
    if (p.packs.is_empty()) { r_error = "Bundle must contain at least one logical pack."; return false; }
    HashSet<String> pack_ids;
    HashSet<String> scene_paths;
    struct WeatherUse { String pack_id, mission_id, family, weather; };
    Vector<WeatherUse> weather_uses;
    int mode_config_pack_count = 0;
    for (int i = 0; i < p.packs.size(); i++) {
        const LogicalPack &pack = p.packs[i];
        if (pack.id.strip_edges().is_empty() || pack.name.strip_edges().is_empty()) { r_error = "Logical pack id/name is empty."; return false; }
        // The longest mode description of the game has about 220 characters.
        if (pack.description.length() > 500) { r_error = "Pack " + pack.id + " game mode description has " + itos(pack.description.length()) + " characters; the limit is 500."; return false; }
        if (!_bundle_valid_logical_id(pack.id)) { r_error = "Logical pack id violates MPPP V0 id contract: " + pack.id; return false; }
        if (pack_ids.has(pack.id)) { r_error = "Duplicate logical pack id: " + pack.id; return false; }
        pack_ids.insert(pack.id);
        if (pack.preferred_dev_slot != -1 && (pack.preferred_dev_slot < 3 || pack.preferred_dev_slot > 99)) { r_error = "Pack " + pack.id + " preferred_dev_slot must be -1 or MP03..MP99."; return false; }
        const bool has_mode_path = !pack.mode_config_source_path.strip_edges().is_empty();
        const bool has_mode_slot = pack.mode_config_source_slot >= 0;
        if (has_mode_path != has_mode_slot) { r_error = "Pack " + pack.id + " must set both mode_config_source path and source_slot, or neither."; return false; }
        if (has_mode_slot && (pack.mode_config_source_slot < 3 || pack.mode_config_source_slot > 99)) { r_error = "Pack " + pack.id + " mode_config source_slot must be MP03..MP99."; return false; }
        Dictionary checked_limits;
        if (!_bundle_read_limits(pack.mode_limits, pack.id, checked_limits, r_error)) return false;
        if (has_mode_path && !pack.mode_limits.is_empty()) { r_error = "Pack " + pack.id + " has its own limits and an advanced donor CONFIG.SGO. Clear one of them."; return false; }
        if (has_mode_path) {
            mode_config_pack_count++;
            if (p_require_sources && !FileAccess::exists(_bundle_globalize(pack.mode_config_source_path))) { r_error = "Pack mode_config source is missing: " + pack.id + " -> " + pack.mode_config_source_path; return false; }
        }
        HashSet<String> mission_ids;
        for (int m = 0; m < pack.missions.size(); m++) {
            const MissionRef &mission = pack.missions[m];
            if (mission.id.strip_edges().is_empty() || mission.scene_path.strip_edges().is_empty()) { r_error = "Mission id/scene is empty in pack " + pack.id; return false; }
            if (!_bundle_valid_mission_id(mission.id)) { r_error = "Mission id must be a canonical filesystem-safe component [0-9A-Za-z][0-9A-Za-z._-]{0,127} without '..': " + mission.id; return false; }
            const String mission_id_key = mission.id.to_lower();
            if (mission_ids.has(mission_id_key)) { r_error = "Duplicate/case-colliding mission id in pack " + pack.id + ": " + mission.id; return false; }
            mission_ids.insert(mission_id_key);
            const String scene_key = _bundle_compare_path(mission.scene_path);
            if (scene_paths.has(scene_key)) { r_error = "Mission scene is registered more than once (case/path equivalent): " + mission.scene_path; return false; }
            scene_paths.insert(scene_key);
            if (p_require_sources) {
                if (!_bundle_path_exists(mission.scene_path)) { r_error = "Mission scene is missing: " + mission.scene_path; return false; }
                // Bundle validation is about the persisted source, not a possibly
                // stale editor cache entry from an earlier open/edit/save cycle.
                Ref<PackedScene> packed = ResourceLoader::load(mission.scene_path, "PackedScene", ResourceLoader::CACHE_MODE_IGNORE);
                if (packed.is_null()) { r_error = "Cannot load mission scene for Bundle validation: " + mission.scene_path; return false; }
                Node *scene = packed->instantiate(PackedScene::GEN_EDIT_STATE_DISABLED);
                if (!scene) { r_error = "Cannot instantiate mission scene for Bundle validation: " + mission.scene_path; return false; }
                EDF6MissionProject3D *mission_project = _bundle_find_mission_project(scene);
                if (!mission_project) { memdelete(scene); r_error = "Scene has no EDF6MissionProject3D: " + mission.scene_path; return false; }
                // The Bundle row is a persisted reference, not a license to
                // silently compile a different mission after editing its scene.
                // Refresh Selected Mission from Scene explicitly updates both
                // fields; this applies to Generated, Imported and Expert alike.
                if (mission_project->get_mission_id() != mission.id ||
                        (!mission.title.is_empty() && mission_project->get_display_title() != mission.title)) {
                    const String actual_id = mission_project->get_mission_id();
                    const String actual_title = mission_project->get_display_title();
                    memdelete(scene);
                    r_error = "Bundle mission reference differs from its saved scene in pack " + pack.id +
                            ": registered " + mission.id + " [" + mission.title + "]; saved " + actual_id +
                            " [" + actual_title + "]. Open the scene and Refresh Selected Mission from Scene before Build/Publish.";
                    return false;
                }
                String scene_error;
                bool source_ok = _bundle_validate_source_owned_scene(mission_project, scene_error);
                const String thumbnail_source = mission_project->get_thumbnail_source_path().strip_edges();
                if (source_ok && !thumbnail_source.is_empty()) {
                    Vector<uint8_t> thumb; int thumb_w = 0; int thumb_h = 0;
                    if (!EDF6MissionCompiler::read_thumbnail_dds(thumbnail_source, thumb, thumb_w, thumb_h, scene_error)) {
                        scene_error = "thumbnail: " + scene_error;
                        source_ok = false;
                    }
                }
                // A mission on a map of its own: the weather must be among the map's files (checked below).
                // Expert Source may name another weather in its text, so its property says nothing.
                if (mission_project->get_source_mode() != "expert_source" &&
                        !String(mission_project->get_meta(SNAME("edf6_map_project_id"), String())).strip_edges().is_empty()) {
                    weather_uses.push_back({ pack.id, mission.id, mission_project->get_map_family().strip_edges(), mission_project->get_weather().strip_edges().to_lower() });
                }
                memdelete(scene);
                if (!source_ok) { r_error = "Mission " + pack.id + "/" + mission.id + ": " + scene_error; return false; }
            }
        }
    }
    if (mode_config_pack_count != 0 && mode_config_pack_count != p.packs.size()) {
        r_error = "Advanced donor override is all-or-none: every logical pack must declare mode_config_source when any pack does.";
        return false;
    }
    if (p.plugins.size() > EDF6BundlePlugin::MAX_PLUGINS) { r_error = "Mod Platform takes at most 64 plugins in one Bundle."; return false; }
    HashSet<String> plugin_names;
    for (const String &source : p.plugins) {
        const String name = source.get_file();
        if (name.get_extension().to_lower() != "dll" || !_bundle_valid_runtime_path("plugins/" + name)) { r_error = "A plugin must be a DLL file: " + source; return false; }
        if (plugin_names.has(name.to_lower())) { r_error = "Two plugins of the Bundle have one file name: " + name; return false; }
        plugin_names.insert(name.to_lower());
        EDF6BundlePlugin::Info info;
        if (p_require_sources && !EDF6BundlePlugin::inspect(source, info, r_error)) return false;
    }
    HashSet<String> asset_ids;
    HashMap<String, int> scoped_runtime_paths;
    HashSet<String> scoped_runtime_ancestors;
    for (int i = 0; i < p.assets.size(); i++) {
        const AssetRef &a = p.assets[i];
        if (a.id.strip_edges().is_empty() || a.runtime_path.strip_edges().is_empty()) { r_error = "Asset id/runtime_path is empty."; return false; }
        if (!_bundle_valid_logical_id(a.id)) { r_error = "Asset id violates MPPP V0 dependency-id contract: " + a.id; return false; }
        if (!_bundle_valid_runtime_path(a.runtime_path)) { r_error = "Asset runtime_path is unsafe or not relative/app:/ scoped: " + a.runtime_path; return false; }
        if (asset_ids.has(a.id)) { r_error = "Duplicate asset id: " + a.id; return false; }
        asset_ids.insert(a.id);
        if (a.distribution == ASSET_PACK_OVERRIDE && (a.pack_id.is_empty() || !pack_ids.has(a.pack_id))) { r_error = "Pack override asset references unknown pack: " + a.id; return false; }
        if (a.distribution != ASSET_PACK_OVERRIDE && !a.pack_id.is_empty()) { r_error = "Only pack_override assets may set pack_id: " + a.id; return false; }

        const String runtime_key = _bundle_runtime_collision_key(a.runtime_path);
        const String scope_key = a.distribution == ASSET_GLOBAL_DEPENDENCY ? String("global\n") :
                (a.distribution == ASSET_BUNDLE_OVERRIDE ? String("bundle\n") : String("pack\n") + a.pack_id.to_lower() + "\n");
        const String scoped_key = scope_key + runtime_key;
        // Equal runtime names were already forbidden, but a directory asset
        // at `textures` and another asset at `textures/ground.dds` silently
        // overlay each other. Windows case-folding makes these collisions even
        // less predictable. Check ancestors in either insertion order without
        // an O(asset_count^2) scan, while retaining intended pack/global scope.
        const int *prior = scoped_runtime_paths.getptr(scoped_key);
        if (prior && !scoped_runtime_ancestors.has(scoped_key) && a.distribution != ASSET_GLOBAL_DEPENDENCY) {
            // The same file registered by two maps is allowed; two different files are not:
            // one of the maps would get the terrain of the other.
            const String &first = p.assets[*prior].source_path;
            const bool have_both = FileAccess::exists(_bundle_globalize(first)) && FileAccess::exists(_bundle_globalize(a.source_path));
            if (!p_compare_shared || (!have_both && !p_require_sources)) continue;
            if (have_both && _bundle_same_file(first, a.source_path, p_require_sources)) continue;
            if (have_both) {
                r_error = "Two different files use one game path in scope " + scope_key.strip_edges() + ": " + a.runtime_path + "\n" + first + "\n" + a.source_path;
                return false;
            }
        }
        if (prior || scoped_runtime_ancestors.has(scoped_key)) {
            r_error = "Duplicate or overlapping runtime asset path in scope " + scope_key.strip_edges() + ": " + a.runtime_path;
            return false;
        }
        const PackedStringArray components = runtime_key.split("/", false);
        String ancestor = scope_key;
        for (int part = 0; part + 1 < components.size(); part++) {
            if (part > 0) ancestor += "/";
            ancestor += components[part];
            if (scoped_runtime_paths.has(ancestor)) {
                r_error = "Runtime asset path overlaps an existing parent asset in scope " + scope_key.strip_edges() + ": " + a.runtime_path;
                return false;
            }
            scoped_runtime_ancestors.insert(ancestor);
        }
        scoped_runtime_paths.insert(scoped_key, i);

        if (p_require_sources && a.distribution != ASSET_GLOBAL_DEPENDENCY && !_bundle_path_exists(a.source_path)) { r_error = "Override asset source is missing: " + a.id + " -> " + a.source_path; return false; }
        if (p_require_sources && a.distribution == ASSET_GLOBAL_DEPENDENCY && a.required && !_bundle_path_exists(a.source_path)) { r_error = "Required asset source is missing: " + a.id + " -> " + a.source_path; return false; }
    }
    for (const WeatherUse &use : weather_uses) {
        Vector<String> files;
        bool has_map = false;
        for (const AssetRef &a : p.assets) {
            if (a.distribution == ASSET_PACK_OVERRIDE && a.pack_id != use.pack_id) continue;
            const String key = _bundle_runtime_collision_key(a.runtime_path);
            if (!key.begins_with("map/")) continue;
            files.push_back(key);
            has_map = has_map || key == "map/" + use.family.to_lower() + ".mac";
        }
        if (!has_map) continue; // The map itself is not in this Bundle: other checks speak about that.
        const Vector<String> available = EDF6MapWeather::available(files, use.family);
        if (!available.has(use.weather)) {
            r_error = vformat("Mission %s/%s uses the weather \"%s\", but its map %s has only: %s. The game would crash while loading it. Open the mission, select the mission project and set Weather to one of these, or build the map copy again with this weather.",
                    use.pack_id, use.mission_id, use.weather, use.family, available.is_empty() ? String("none") : String(", ").join(available));
            return false;
        }
    }
    return true;
}

bool EDF6BundleProject::is_native_object_resource(const String &p_runtime_path, const String &p_source_path) {
    const String runtime = _bundle_runtime_collision_key(p_runtime_path);
    if (!runtime.begins_with("object/") || runtime.get_extension() != "sgo") return false;
    const String source = _bundle_globalize(p_source_path);
    if (_bundle_path_has_link_or_unverifiable_component(source)) return false;
    Ref<FileAccess> file = FileAccess::open(source, FileAccess::READ);
    if (file.is_null() || file->get_length() < 32) return false;
    const uint32_t magic = file->get_32();
    return EDF6NativePackagePolicy::sgo_header(magic, file->get_length());
}

static bool _bundle_collect_native_package(const String &root, const String &relative, Vector<String> &files,
        int depth, int &entries, String &error) {
    if (depth > 48 || ++entries > 16384) {
        error = "Native package exceeds the Bundle traversal limit.";
        return false;
    }
    const String path = relative.is_empty() ? root : root.path_join(relative);
    if (_bundle_path_has_link_or_unverifiable_component(path)) {
        error = "Native package contains a symlink/junction or unverifiable source: " + path;
        return false;
    }
    if (FileAccess::exists(path)) {
        if (!relative.contains("/") || !_bundle_valid_runtime_path(relative)) {
            error = "Select the native resource root (object/, model/, etc.); invalid relative file: " + relative;
            return false;
        }
        const String extension = relative.get_extension().to_lower();
        if (!EDF6NativePackagePolicy::resource_extension(extension)) {
            error = "Native package contains a program or script, not a game resource: " + relative;
            return false;
        }
        const String top = relative.get_slice("/", 0).to_lower();
        if (!EDF6NativePackagePolicy::resource_root(top)) {
            error = "Use the existing Map Workspace or Mission workflow for: " + relative;
            return false;
        }
        files.push_back(relative);
        return true;
    }
    Ref<DirAccess> dir = DirAccess::open(path);
    if (dir.is_null() || dir->list_dir_begin() != OK) {
        error = "Cannot enumerate native package: " + path;
        return false;
    }
    while (true) {
        String name = dir->get_next();
        if (name.is_empty()) break;
        if (name == "." || name == "..") continue;
        if (name.begins_with(".")) {
            error = "Hidden entries are not part of a ready native resource tree: " + name;
            dir->list_dir_end();
            return false;
        }
        const String child = relative.is_empty() ? name : relative.path_join(name);
        if (!_bundle_collect_native_package(root, child, files, depth + 1, entries, error)) {
            dir->list_dir_end();
            return false;
        }
    }
    dir->list_dir_end();
    return true;
}

bool EDF6BundleProject::import_native_package(const String &p_root, Project &r_project, int &r_added, String &r_error) {
    r_added = 0;
    String root = _bundle_globalize(p_root);
    if (!DirAccess::dir_exists_absolute(root)) {
        r_error = "Select a directory containing native EDF6 resources.";
        return false;
    }
    // Published native packages sometimes have a single app/ wrapper.
    // Accept that layout only if the wrapper is the sole visible directory.
    const PackedStringArray dirs = DirAccess::get_directories_at(root);
    const PackedStringArray top_files = DirAccess::get_files_at(root);
    if (dirs.size() == 1 && dirs[0].to_lower() == "app" && top_files.is_empty()) root = root.path_join(dirs[0]);
    Vector<String> files;
    int entries = 0;
    if (!_bundle_collect_native_package(root, String(), files, 0, entries, r_error)) return false;
    if (files.is_empty()) { r_error = "The native package contains no resource files."; return false; }
    files.sort();
    Project candidate = r_project;
    bool has_object = false;
    bool existing_unit = false;
    int added = 0;
    HashMap<String, int> existing;
    for (int i = 0; i < candidate.assets.size(); ++i) {
        const AssetRef &asset = candidate.assets[i];
        if (asset.distribution == ASSET_BUNDLE_OVERRIDE) {
            existing.insert(_bundle_runtime_collision_key(asset.runtime_path), i);
            if (!existing_unit && is_native_object_resource(asset.runtime_path, asset.source_path)) existing_unit = true;
        }
    }
    HashSet<String> seen;
    for (const String &relative : files) {
        const String source = root.path_join(relative);
        const String key = _bundle_runtime_collision_key(relative);
        if (seen.has(key)) {
            r_error = "Case-insensitive duplicate native resource: " + relative;
            return false;
        }
        seen.insert(key);
        if (key.begins_with("object/") && key.get_extension() == "sgo") {
            if (!is_native_object_resource(relative, source)) {
                r_error = "Invalid native object SGO: " + relative;
                return false;
            }
            has_object = true;
        }
        if (existing.has(key)) {
            const AssetRef &prior = candidate.assets[existing[key]];
            if (_bundle_globalize(prior.source_path) != source) {
                r_error = "Native package conflicts with an existing Bundle resource: " + relative;
                return false;
            }
            continue;
        }
        AssetRef asset;
        asset.id = "native_" + key.sha256_text().substr(0, 40);
        asset.runtime_path = relative;
        asset.source_path = source;
        asset.distribution = ASSET_BUNDLE_OVERRIDE;
        candidate.assets.push_back(asset);
        ++added;
    }
    if (!has_object && !existing_unit) {
        r_error = "Import a native object/*.sgo package first, then supplemental dependency files.";
        return false;
    }
    if (!validate(candidate, r_error, false)) return false;
    r_project = candidate;
    r_added = added;
    return true;
}

Dictionary EDF6BundleProject::inspect_native_dependencies(const Project &p_project, const HashSet<String> &p_game_paths, const String &p_root) {
    using namespace EDF6NativePackagePolicy;
    HashMap<String, String> local, global;
    HashSet<String> pack_only;
    std::vector<std::string> roots;
    for (const AssetRef &asset : p_project.assets) {
        const String key = _bundle_runtime_collision_key(asset.runtime_path);
        if (asset.distribution == ASSET_PACK_OVERRIDE) {
            pack_only.insert(key);
            continue;
        }
        HashMap<String, String> &scope = asset.distribution == ASSET_BUNDLE_OVERRIDE ? local : global;
        scope.insert(key, _bundle_globalize(asset.source_path));
        if (p_root.is_empty() && asset.distribution == ASSET_BUNDLE_OVERRIDE &&
                key.begins_with("object/") && key.get_extension() == "sgo") {
            roots.emplace_back(key.utf8().get_data());
        }
    }
    if (!p_root.is_empty()) roots.emplace_back(_bundle_runtime_collision_key(p_root).utf8().get_data());

    // A directory asset occupies its complete registered runtime subtree.
    auto source_for = [](const HashMap<String, String> &scope, const String &key) -> String {
        if (const String *exact = scope.getptr(key)) return *exact;
        String ancestor = key.get_base_dir();
        while (!ancestor.is_empty() && ancestor != ".") {
            if (const String *dir = scope.getptr(ancestor)) {
                return dir->path_join(key.substr(ancestor.length() + 1));
            }
            const String next = ancestor.get_base_dir();
            if (next == ancestor) break;
            ancestor = next;
        }
        return String();
    };
    Dictionary resolved_sources;
    const DependencyReport result = resolve_dependencies(roots, [&](const std::string &path) {
        ResourceInspection item;
        const String key = String::utf8(path.c_str());
        String source = source_for(local, key);
        if (source.is_empty()) source = source_for(global, key);
        if (!source.is_empty()) {
            if (_bundle_path_has_link_or_unverifiable_component(source) || !FileAccess::exists(source)) return item;
            item.origin = ResourceOrigin::BUNDLE;
            resolved_sources[key] = source;
            if (key.get_extension() == "sgo") {
                Ref<FileAccess> file = FileAccess::open(source, FileAccess::READ);
                if (file.is_valid() && file->get_length() <= 64 * 1024 * 1024) {
                    const PackedByteArray data = file->get_buffer(file->get_length());
                    item.scan = inspect_sgo(data.ptr(), data.size());
                    item.inspected = true;
                }
            }
            return item;
        }
        String ancestor = key;
        while (!ancestor.is_empty() && ancestor != ".") {
            if (pack_only.has(ancestor)) {
                item.origin = ResourceOrigin::PACK_ONLY;
                return item;
            }
            const String next = ancestor.get_base_dir();
            if (next == ancestor) break;
            ancestor = next;
        }
        if (p_game_paths.has(key)) item.origin = ResourceOrigin::GAME;
        return item;
    });
    auto to_array = [](const std::set<std::string> &values) {
        PackedStringArray array;
        for (const std::string &value : values) array.push_back(String::utf8(value.c_str()));
        return array;
    };
    Dictionary report;
    report["sources"] = resolved_sources;
    report["bundle"] = to_array(result.bundle);
    report["game"] = to_array(result.game);
    report["missing"] = to_array(result.missing);
    report["pack_only"] = to_array(result.pack_only);
    report["uninspected"] = to_array(result.uninspected);
    report["roots"] = int(roots.size());
    return report;
}

Dictionary EDF6BundleProject::native_unit_preview_sources(const Project &p_project, const String &p_root, const String &p_model_hint) {
    Dictionary out;
    const String root = _bundle_runtime_collision_key(p_root.to_lower());
    if (!root.begins_with("object/") || root.get_extension() != "sgo") return out;
    const Dictionary report = inspect_native_dependencies(p_project, HashSet<String>(), root);
    const Dictionary sources = report.get("sources", Dictionary());
    if (!sources.has(root)) return out;
    std::set<std::string> paths;
    for (const Variant &v : sources.keys()) {
        const String key = v;
        paths.emplace(key.utf8().get_data());
    }
    const auto selected = EDF6NativePackagePolicy::select_unit_preview(paths);
    const String automatic_archive = String::utf8(selected.archive.c_str());
    const String hint = _bundle_runtime_collision_key(p_model_hint.to_lower());
    String model;
    if (!hint.is_empty() && hint.contains("#")) {
        const String archive = hint.get_slice("#", 0);
        const String entry = hint.get_slice("#", 1);
        if (hint.get_slice_count("#") != 2 || archive.get_extension() != "rab" || entry.get_extension() != "mdb" ||
                entry != entry.get_file()) return out;
        const Dictionary found = inspect_native_dependencies(p_project, HashSet<String>(), archive);
        const Dictionary resolved = found.get("sources", Dictionary());
        if (!resolved.has(archive)) return out;
        out["rab"] = resolved[archive];
        out["rab_entry"] = entry;
        out["model_runtime"] = archive;
    } else if (!hint.is_empty()) {
        if (hint.get_extension() != "mdb") return out;
        if (sources.has(hint)) model = hint;
        else {
            // An explicit editor-only hint can identify a ready model whose
            // object SGO uses an indirect/opaque reference.
            const Dictionary hinted = inspect_native_dependencies(p_project, HashSet<String>(), hint);
            const Dictionary resolved = hinted.get("sources", Dictionary());
            if (!resolved.has(hint)) return out;
            out["model"] = resolved[hint];
            model = hint;
        }
    } else {
        if (selected.ambiguous) return out;
        model = String::utf8(selected.model.c_str());
    }
    if (!model.is_empty()) {
        if (!out.has("model")) out["model"] = sources[model];
        out["model_runtime"] = model;
        const String companion = model.get_basename() + ".rab";
        const Dictionary found = inspect_native_dependencies(p_project, HashSet<String>(), companion);
        const Dictionary found_sources = found.get("sources", Dictionary());
        if (found_sources.has(companion)) out["rab"] = found_sources[companion];
        else if (!automatic_archive.is_empty()) out["rab"] = sources[automatic_archive];
    } else if (!out.has("rab") && !automatic_archive.is_empty()) {
        out["rab"] = sources[automatic_archive];
        out["model_runtime"] = automatic_archive;
    }
    if (!out.has("model") && !out.has("rab")) return out;
    // Both loose MDB and MDB-in-RAB may reference loose DDS files. Keep the
    // same runtime precedence and let the existing decoder resolve names.
    Dictionary textures;
    for (const AssetRef &asset : p_project.assets) {
        if (asset.distribution == ASSET_PACK_OVERRIDE) continue;
        const String key = _bundle_runtime_collision_key(asset.runtime_path);
        if (key.get_extension() != "dds") continue;
        const String source = _bundle_globalize(asset.source_path);
        if (_bundle_path_has_link_or_unverifiable_component(source) || !FileAccess::exists(source)) continue;
        if (!textures.has(key) || asset.distribution == ASSET_BUNDLE_OVERRIDE) textures[key] = source;
    }
    out["textures"] = textures;
    return out;
}

static Dictionary _bundle_published_asset(const EDF6BundleProject::AssetRef &a) {
    Dictionary d; d["id"] = a.id; d["runtime_path"] = a.runtime_path; d["distribution"] = EDF6BundleProject::distribution_name(a.distribution); d["pack_id"] = a.pack_id; d["required"] = a.required; return d;
}

static bool _bundle_source_output_disjoint(const EDF6BundleProject::Project &p_project,
        const String &p_final_root, const String &p_staging_root, const String &p_backup_root, String &r_error) {
    // The current builder replaces its own output directory. Protect source
    // scenes AND their external imported AC/RMPA pairs before recovery, staging
    // cleanup or promotion can touch any of these paths.
    auto protect = [&](const String &p_source, const String &p_identity) -> bool {
        if (p_source.strip_edges().is_empty()) return true;
        if (_bundle_path_has_link_or_unverifiable_component(p_source)) {
            r_error = "Bundle source " + p_identity + " contains a symlink/junction or an unverified path: " + p_source;
            return false;
        }
        if (!_bundle_paths_overlap(p_source, p_final_root) &&
                !_bundle_paths_overlap(p_source, p_staging_root) &&
                !_bundle_paths_overlap(p_source, p_backup_root)) return true;
        r_error = "Bundle output/staging overlaps authoring source " + p_identity + ": " + p_source +
                ". Choose an output directory outside the source tree.";
        return false;
    };
    for (const EDF6BundleProject::AssetRef &asset : p_project.assets) {
        if (!protect(asset.source_path, "asset/dependency " + asset.id)) return false;
    }
    for (const String &source : p_project.plugins) {
        if (!protect(source, "plugin " + source.get_file())) return false;
    }
    for (const EDF6BundleProject::LogicalPack &pack : p_project.packs) {
        if (!protect(pack.mode_config_source_path, "pack " + pack.id + " CONFIG")) return false;
        for (const EDF6BundleProject::MissionRef &ref : pack.missions) {
            if (!protect(ref.scene_path, pack.id + "/" + ref.id + " scene")) return false;
            if (!_bundle_path_exists(ref.scene_path)) continue; // canonical validation reports missing scenes
            Ref<PackedScene> packed = ResourceLoader::load(ref.scene_path, "PackedScene", ResourceLoader::CACHE_MODE_IGNORE);
            Node *scene = packed.is_valid() ? packed->instantiate(PackedScene::GEN_EDIT_STATE_DISABLED) : nullptr;
            EDF6MissionProject3D *project = _bundle_find_mission_project(scene);
            if (project) {
                const String ac = project->get_source_ac_path();
                const String rmpa = project->get_source_rmpa_path();
                const bool safe = protect(ac, pack.id + "/" + ref.id + " imported AC") &&
                        protect(rmpa, pack.id + "/" + ref.id + " imported RMPA");
                memdelete(scene);
                if (!safe) return false;
            } else if (scene) {
                memdelete(scene);
            }
        }
    }
    return true;
}

bool EDF6BundleProject::navigation_ship_gate(const Project &p_project, Vector<String> &r_blocked) {
    r_blocked.clear();
    HashSet<String> seen;
    for (int a = 0; a < p_project.assets.size(); a++) {
        const AssetRef &asset = p_project.assets[a];
        if (asset.distribution == ASSET_GLOBAL_DEPENDENCY || asset.source_path.is_empty()) continue;
        const String source = _bundle_globalize(asset.source_path);
        String dir = DirAccess::dir_exists_absolute(source) ? source : source.get_base_dir();
        // The copy's own folder holds its workspace manifest and receipt; its files may be in subfolders.
        for (int up = 0; up < 4; up++) {
            if (FileAccess::exists(dir.path_join("EDF6_MAP_TOOLS_WORKSPACE.json")) || FileAccess::exists(dir.path_join("NATIVE_FORK_RECEIPT.json"))) break;
            const String parent = dir.get_base_dir();
            if (parent == dir || parent.is_empty()) break;
            dir = parent;
        }
        if (seen.has(_bundle_compare_path(dir))) continue;
        seen.insert(_bundle_compare_path(dir));
        const String receipt_path = dir.path_join("NATIVE_FORK_RECEIPT.json");
        if (!FileAccess::exists(receipt_path)) continue; // a game map or a new map: its NAV is its own
        const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(receipt_path));
        const Dictionary receipt = parsed.get_type() == Variant::DICTIONARY ? Dictionary(parsed) : Dictionary();
        if (receipt.get("navigation_shippable", Variant()) == Variant(true)) continue;
        const String family = String(receipt.get("fork_family", dir.get_file()));
        String reason = String(receipt.get("navigation_ship_blocked", ""));
        if (!receipt.has("navigation_shippable")) {
            reason = "This copy was built before the NAV check (NB-8.2). Build it again; if its edits change the NAV, it needs a NAV built from scratch.";
        }
        r_blocked.push_back(family + ": " + reason + " (NAV: " + String(receipt.get("navigation_state", "unknown")) + ", " + receipt_path + ")");
    }
    return r_blocked.is_empty();
}

static EDF6BundleProject::BuildSummary _bundle_build(const EDF6BundleProject::Project &p, const String &p_root, bool p_published) {
    EDF6BundleProject::BuildSummary result; String err;
    const String final_root = _bundle_globalize(p_root);
    const String root = final_root + ".tmp-r33fix5";
    const String backup_root = final_root + ".bak-r33fix5";
    if (_bundle_path_has_link_or_unverifiable_component(final_root) ||
            _bundle_path_has_link_or_unverifiable_component(root) ||
            _bundle_path_has_link_or_unverifiable_component(backup_root)) {
        result.error = "Bundle final/staging/backup output contains a symlink/junction or an unverified filesystem component. Choose a direct output location.";
        return result;
    }
    // Preflight before the recovery rename and the recursive stale-output
    // cleanup. Otherwise a user selecting their scene/source directory as
    // output could lose the only authoritative mission sources.
    if (!_bundle_source_output_disjoint(p, final_root, root, backup_root, err)) { result.error = err; return result; }

    // Recovery belongs to the previous committed output, not to the validity of
    // the next candidate. Restore the known-good final before validating the new
    // project so a later validation/source failure cannot leave the published/build
    // path missing after an interrupted prior promotion.
    const bool recovery_final_exists = FileAccess::exists(final_root) || DirAccess::dir_exists_absolute(final_root);
    const bool recovery_backup_exists = FileAccess::exists(backup_root) || DirAccess::dir_exists_absolute(backup_root);
    if (recovery_backup_exists && !recovery_final_exists) {
        const Error recover = DirAccess::rename_absolute(backup_root, final_root);
        if (recover != OK) {
            result.error = "Interrupted prior Bundle build detected, but the previous output backup could not be restored: " + backup_root + " -> " + final_root;
            return result;
        }
    }

    if (!EDF6BundleProject::validate(p, err, true)) { result.error = err; return result; }
    if (!EDF6BundleProject::loader_mission_ids_gate(p, err)) { result.error = err; return result; }
    // The loader refuses a whole Bundle that has a pack without any mission.
    for (const EDF6BundleProject::LogicalPack &pack : p.packs) {
        bool has_mission = !p_published;
        for (const EDF6BundleProject::MissionRef &mission : pack.missions) has_mission = has_mission || mission.enabled;
        if (!has_mission) { result.error = "Pack " + pack.id + " has no enabled mission, so the game would refuse the whole Bundle. Add a mission to it or remove the pack, then publish again."; return result; }
    }
    Vector<String> nav_blocked;
    if (!EDF6BundleProject::navigation_ship_gate(p, nav_blocked)) {
        result.error = "Map copy NAV is not built from scratch after its edits; nothing was built.\n" + String("\n").join(nav_blocked);
        return result;
    }
    // If final + backup both exist now, promotion had already committed and only
    // cleanup was interrupted. The final wins; remove the stale previous version
    // immediately before creating a new staging tree.
    if (FileAccess::exists(backup_root) || DirAccess::dir_exists_absolute(backup_root)) {
        if (!_bundle_remove_tree(backup_root, err)) { result.error = err; return result; }
    }
    if (!_bundle_remove_tree(root, err)) { result.error = err; return result; }
    if (DirAccess::make_dir_recursive_absolute(root) != OK && !DirAccess::dir_exists_absolute(root)) { result.error = "Cannot create Bundle staging output: " + root; return result; }

    Array published_packs; Array published_assets;
    int copied_source_entries = 0;
    bool wrote_shared_resources = false;
    for (int a = 0; a < p.assets.size(); a++) {
        const EDF6BundleProject::AssetRef &asset = p.assets[a]; published_assets.push_back(_bundle_published_asset(asset));
        if (asset.distribution == EDF6BundleProject::ASSET_GLOBAL_DEPENDENCY) continue;
        const String rel_runtime = asset.runtime_path.trim_prefix("app:/").trim_prefix("/").replace("\\", "/");
        // Files of the whole Bundle are written once, to "shared". Every Mod Platform gives them to the missions of this
        // Bundle, and keeps one that stands for a file of the game or of another mod out of other missions. An "override"
        // of the Bundle would not do alone: Mod Platform 1.0.0 finds it only when the game already names the mission pack.
        const bool for_pack = asset.distribution == EDF6BundleProject::ASSET_PACK_OVERRIDE;
        const String target = root.path_join(for_pack ? _bundle_safe_component(asset.pack_id).path_join("override") : String("shared")).path_join(rel_runtime);
        if (!_bundle_copy_tree(asset.source_path, target, err, 0, copied_source_entries)) { result.error = err; return result; }
        wrote_shared_resources = wrote_shared_resources || !for_pack;
    }

    int mission_count = 0;
    for (int pi = 0; pi < p.packs.size(); pi++) {
        const EDF6BundleProject::LogicalPack &pack = p.packs[pi];
        const String pack_root = root.path_join(_bundle_safe_component(pack.id));
        if (DirAccess::make_dir_recursive_absolute(pack_root.path_join("missions")) != OK && !DirAccess::dir_exists_absolute(pack_root.path_join("missions"))) { result.error = "Cannot create logical pack output: " + pack_root; return result; }
        Array mission_manifest;
        int active_ordinal = 0;
        for (int mi = 0; mi < pack.missions.size(); mi++) {
            const EDF6BundleProject::MissionRef &ref = pack.missions[mi];
            if (!ref.enabled && p_published) continue;
            const int emitted_ordinal = p_published ? (++active_ordinal) : (mi + 1);
            Dictionary md; md["id"] = ref.id; md["title"] = ref.title; md["ordinal"] = emitted_ordinal; md["enabled"] = ref.enabled; if (!p_published) md["scene_path"] = ref.scene_path;
            if (!ref.enabled) { mission_manifest.push_back(md); continue; }
            // Build the same on-disk revision validated by the Bundle preflight.
            // Cache reuse could otherwise compile a previous saved scene.
            Ref<PackedScene> packed = ResourceLoader::load(ref.scene_path, "PackedScene", ResourceLoader::CACHE_MODE_IGNORE);
            if (packed.is_null()) { result.error = "Cannot load mission scene: " + ref.scene_path; return result; }
            Node *scene = packed->instantiate(PackedScene::GEN_EDIT_STATE_DISABLED);
            if (!scene) { result.error = "Cannot instantiate mission scene: " + ref.scene_path; return result; }

            // Mission compiler spatial IR intentionally uses Node3D global transforms. A
            // PackedScene instantiated for bundle compilation is detached by default, and
            // Godot therefore rejects get_global_transform()/get_global_position() with
            // !is_inside_tree(), returning identity transforms. Attach the transient
            // compile instance to the live SceneTree only for IR capture, then remove it
            // immediately. The saved authoring scene and current editor scene are not
            // mutated. This keeps bundle output spatially identical to standalone build.
            SceneTree *compile_tree = SceneTree::get_singleton();
            Window *compile_root = compile_tree ? compile_tree->get_root() : nullptr;
            if (!compile_root) { memdelete(scene); result.error = "Cannot access SceneTree root for detached mission compilation: " + ref.scene_path; return result; }
            scene->set_process_mode(Node::PROCESS_MODE_DISABLED);
            compile_root->add_child(scene);

            EDF6MissionProject3D *mission_project = _bundle_find_mission_project(scene);
            if (!mission_project) { compile_root->remove_child(scene); memdelete(scene); result.error = "Scene has no EDF6MissionProject3D: " + ref.scene_path; return result; }
            // Re-check after the independent validation/load boundary: a
            // changed scene must never publish under a stale Bundle row.
            if (mission_project->get_mission_id() != ref.id ||
                    (!ref.title.is_empty() && mission_project->get_display_title() != ref.title)) {
                compile_root->remove_child(scene); memdelete(scene);
                result.error = "Saved mission identity/title changed before compilation: " + pack.id + "/" + ref.id +
                        ". Refresh Selected Mission from Scene and rebuild.";
                return result;
            }
            String source_contract_error;
            if (!_bundle_validate_source_owned_scene(mission_project, source_contract_error)) {
                compile_root->remove_child(scene); memdelete(scene);
                result.error = "Mission " + pack.id + "/" + ref.id + ": " + source_contract_error;
                return result;
            }

            const String source_mode = mission_project->get_source_mode();
            const String mission_root = pack_root.path_join("missions").path_join(ref.id);
            if (DirAccess::make_dir_recursive_absolute(mission_root) != OK && !DirAccess::dir_exists_absolute(mission_root)) {
                compile_root->remove_child(scene); memdelete(scene); result.error = "Cannot create mission output: " + mission_root; return result;
            }
            const String ac_path = mission_root.path_join("MISSION.AC");
            const String rmpa_path = mission_root.path_join("MISSION.RMPA");
            // Imported-lossless exporters write their destination themselves,
            // bypassing _bundle_write_text/_bundle_write_bytes. Guard those
            // paths before calling any source-mode exporter as well.
            if (_bundle_path_has_link_or_unverifiable_component(mission_root) ||
                    _bundle_path_has_link_or_unverifiable_component(ac_path) ||
                    _bundle_path_has_link_or_unverifiable_component(rmpa_path)) {
                compile_root->remove_child(scene);
                memdelete(scene);
                result.error = "Mission output path is redirected before export: " + pack.id + "/" + ref.id;
                return result;
            }
            String mission_title = mission_project->get_display_title();
            // Mod Platform writes this into MISSIONLIST TXT (all locales) as the mission description.
            const String mission_description = mission_project->get_display_description().strip_edges();
            // Optional per-locale texts and thumbnail (mission.json "localized" / "thumbnail").
            // Mod Platform builds that do not read them fall back to title/description for
            // every locale and to the base-game list image.
            Dictionary mission_localized;
            {
                const String locales[4] = { "JA", "KR", "CN", "SC" };
                const String titles[4] = { mission_project->get_title_ja(), mission_project->get_title_kr(), mission_project->get_title_cn(), mission_project->get_title_sc() };
                const String descriptions[4] = { mission_project->get_description_ja(), mission_project->get_description_kr(), mission_project->get_description_cn(), mission_project->get_description_sc() };
                for (int li = 0; li < 4; li++) {
                    Dictionary loc;
                    if (!titles[li].strip_edges().is_empty()) loc["title"] = titles[li].strip_edges();
                    if (!descriptions[li].strip_edges().is_empty()) loc["description"] = descriptions[li].strip_edges();
                    if (!loc.is_empty()) mission_localized[locales[li]] = loc;
                }
            }
            const String mission_thumbnail_source = mission_project->get_thumbnail_source_path().strip_edges();
            String mission_map_family = mission_project->get_map_family();
            String mission_weather = mission_project->get_weather();

            if (source_mode == "generated") {
                EDF6MissionCompiler::ProjectIR ir;
                const bool ir_ok = EDF6MissionCompiler::read_scene(mission_project, ir, err) && EDF6MissionCompiler::validate(ir, err);
                if (!ir_ok) { compile_root->remove_child(scene); memdelete(scene); result.error = "Mission " + pack.id + "/" + ref.id + ": " + err; return result; }
                const String ac = EDF6MissionCompiler::build_ac(ir, err); if (!err.is_empty()) { compile_root->remove_child(scene); memdelete(scene); result.error = err; return result; }
                const Vector<uint8_t> rmpa = EDF6MissionCompiler::build_rmpa(ir, err); if (!err.is_empty()) { compile_root->remove_child(scene); memdelete(scene); result.error = err; return result; }
                if (!_bundle_write_text(ac_path, ac, err) || !_bundle_write_bytes(rmpa_path, rmpa, err)) { compile_root->remove_child(scene); memdelete(scene); result.error = err; return result; }
                mission_title = ir.display_title; mission_map_family = ir.map_family; mission_weather = ir.weather;
            } else if (source_mode == "imported_lossless") {
                const EDF6MissionACImporter::PatchExportResult ac_result = EDF6MissionACImporter::export_patched_file(mission_project, ac_path);
                if (!ac_result.ok) { compile_root->remove_child(scene); memdelete(scene); result.error = "Mission " + pack.id + "/" + ref.id + " lossless AC export failed: " + ac_result.error; return result; }
                const EDF6MissionRMPAImporter::PatchExportResult rmpa_result = EDF6MissionRMPAImporter::export_edited_file(mission_project, rmpa_path);
                if (!rmpa_result.ok) { compile_root->remove_child(scene); memdelete(scene); result.error = "Mission " + pack.id + "/" + ref.id + " edited RMPA export failed: " + rmpa_result.error; return result; }
            } else if (source_mode == "expert_source") {
                const String expert_text = mission_project->get_expert_ac_text();
                if (!_bundle_write_text(ac_path, expert_text, err)) { compile_root->remove_child(scene); memdelete(scene); result.error = err; return result; }
                const String origin = mission_project->get_expert_origin_mode();
                if (origin == "generated") {
                    EDF6MissionCompiler::ProjectIR spatial_ir;
                    if (!EDF6MissionCompiler::read_scene(mission_project, spatial_ir, err)) { compile_root->remove_child(scene); memdelete(scene); result.error = "Expert Source RMPA scene read failed: " + err; return result; }
                    const Vector<uint8_t> rmpa = EDF6MissionCompiler::build_rmpa(spatial_ir, err);
                    if (!err.is_empty()) { compile_root->remove_child(scene); memdelete(scene); result.error = "Expert Source RMPA build failed: " + err; return result; }
                    if (!_bundle_write_bytes(rmpa_path, rmpa, err)) { compile_root->remove_child(scene); memdelete(scene); result.error = err; return result; }
                } else if (origin == "imported_lossless") {
                    // The detached Bundle-build scene retains the original imported RMPA
                    // binding. Reuse the already-qualified edited-RMPA exporter without
                    // mutating the saved authoring scene or weakening its ownership model.
                    mission_project->set_source_mode("imported_lossless");
                    const EDF6MissionRMPAImporter::PatchExportResult rmpa_result = EDF6MissionRMPAImporter::export_edited_file(mission_project, rmpa_path);
                    mission_project->set_source_mode("expert_source");
                    if (!rmpa_result.ok) { compile_root->remove_child(scene); memdelete(scene); result.error = "Expert Source imported-origin RMPA export failed: " + rmpa_result.error; return result; }
                } else {
                    compile_root->remove_child(scene); memdelete(scene); result.error = "Unsupported Expert Source origin during Bundle build: " + origin; return result;
                }
            } else {
                compile_root->remove_child(scene); memdelete(scene); result.error = "Unsupported mission source_mode during Bundle build: " + source_mode; return result;
            }

            compile_root->remove_child(scene);
            memdelete(scene);
            // A successful write/flush is not proof that the final output can
            // still be read and hashed. Refuse invalid manifests *before*
            // promoting the staged tree over the last known-good Bundle.
            if (_bundle_path_has_link_or_unverifiable_component(ac_path) ||
                    _bundle_path_has_link_or_unverifiable_component(rmpa_path)) {
                result.error = "Mission output path changed or became linked before digest verification: " + pack.id + "/" + ref.id;
                return result;
            }
            const String ac_sha = FileAccess::get_sha256(ac_path).to_lower();
            const String rmpa_sha = FileAccess::get_sha256(rmpa_path).to_lower();
            if (ac_sha.length() != 64 || rmpa_sha.length() != 64) {
                result.error = "Mission output AC/RMPA SHA-256 could not be verified before Bundle promotion: " + pack.id + "/" + ref.id;
                return result;
            }
            Dictionary mission_thumbnail;
            if (!mission_thumbnail_source.is_empty()) {
                Vector<uint8_t> thumb; int thumb_w = 0; int thumb_h = 0;
                if (!EDF6MissionCompiler::read_thumbnail_dds(mission_thumbnail_source, thumb, thumb_w, thumb_h, err)) {
                    result.error = "Mission " + pack.id + "/" + ref.id + " thumbnail: " + err;
                    return result;
                }
                const String thumb_path = mission_root.path_join("THUMBNAIL.DDS");
                if (!_bundle_write_bytes(thumb_path, thumb, err)) { result.error = err; return result; }
                const String thumb_sha = FileAccess::get_sha256(thumb_path).to_lower();
                if (thumb_sha.length() != 64) { result.error = "Mission thumbnail SHA-256 could not be verified: " + pack.id + "/" + ref.id; return result; }
                mission_thumbnail["path"] = "THUMBNAIL.DDS";
                mission_thumbnail["sha256"] = thumb_sha;
                mission_thumbnail["width"] = thumb_w;
                mission_thumbnail["height"] = thumb_h;
            }
            Dictionary mission_meta; mission_meta["schema"] = "EDF6_MISSION_BUNDLE_MISSION_V1"; mission_meta["id"] = ref.id; mission_meta["title"] = ref.title.is_empty() ? mission_title : ref.title; if (!mission_description.is_empty()) mission_meta["description"] = mission_description; if (!mission_localized.is_empty()) mission_meta["localized"] = mission_localized; if (!mission_thumbnail.is_empty()) mission_meta["thumbnail"] = mission_thumbnail; mission_meta["ordinal"] = emitted_ordinal; mission_meta["map_family"] = mission_map_family; mission_meta["weather"] = mission_weather; if (!p_published) mission_meta["source_scene"] = ref.scene_path; mission_meta["ac_sha256"] = ac_sha; mission_meta["rmpa_sha256"] = rmpa_sha;
            if (!_bundle_write_text(mission_root.path_join("mission.json"), JSON::stringify(mission_meta, "  ", false, true), err)) { result.error = err; return result; }
            md["ac_sha256"] = mission_meta["ac_sha256"]; md["rmpa_sha256"] = mission_meta["rmpa_sha256"]; mission_manifest.push_back(md); mission_count++;
        }
        Dictionary mode_config_runtime;
        const bool has_mode_config = !pack.mode_config_source_path.strip_edges().is_empty();
        if (has_mode_config) {
            const String mode_rel = ".mppp_mode/source_CONFIG.SGO";
            const String mode_dst = pack_root.path_join(mode_rel);
            if (!_bundle_copy_file(pack.mode_config_source_path, mode_dst, err)) { result.error = err; return result; }
            const String src_sha = FileAccess::get_sha256(_bundle_globalize(pack.mode_config_source_path)).to_lower();
            const String dst_sha = FileAccess::get_sha256(mode_dst).to_lower();
            if (src_sha.is_empty() || src_sha != dst_sha) { result.error = "mode_config copy verification failed for pack " + pack.id; return result; }
            mode_config_runtime["path"] = mode_rel;
            mode_config_runtime["source_slot"] = pack.mode_config_source_slot;
            mode_config_runtime["sha256"] = dst_sha;
        }
        Dictionary pack_meta; pack_meta["schema"] = "EDF6_LOGICAL_MISSION_PACK_V1"; pack_meta["id"] = pack.id; pack_meta["name"] = pack.name; pack_meta["ordinal"] = pi + 1; pack_meta["missions"] = mission_manifest;
        if (has_mode_config) pack_meta["mode_config"] = mode_config_runtime;
        else pack_meta["mode_template"] = "vanilla_by_parity";
        if (!_bundle_write_text(pack_root.path_join("pack.json"), JSON::stringify(pack_meta, "  ", false, true), err)) { result.error = err; return result; }
        Dictionary runtime_pack; runtime_pack["id"] = pack.id; runtime_pack["name"] = pack.name; if (!pack.description.strip_edges().is_empty()) runtime_pack["description"] = pack.description.strip_edges(); runtime_pack["root"] = pack.id;
        if (pack.preferred_dev_slot >= 3 && pack.preferred_dev_slot <= 99) { runtime_pack["preferred_slot"] = pack.preferred_dev_slot; runtime_pack["slot_parity"] = (pack.preferred_dev_slot & 1) ? "odd" : "even"; }
        if (has_mode_config) runtime_pack["mode_config"] = mode_config_runtime;
        else runtime_pack["mode_template"] = "vanilla_by_parity";
        if (!pack.mode_limits.is_empty()) runtime_pack["mode_limits"] = pack.mode_limits;
        published_packs.push_back(runtime_pack);
    }

    Dictionary bundle; bundle["schema"] = "EDF6_MISSION_BUNDLE_V1"; bundle["format"] = "edf6-mission-bundle-v1"; bundle["id"] = p.id; bundle["name"] = p.name; bundle["version"] = p.version; bundle["author"] = p.author; bundle["packs"] = published_packs;
    Array dependencies;
    for (int i = 0; i < p.assets.size(); i++) {
        const EDF6BundleProject::AssetRef &a = p.assets[i];
        if (a.distribution == EDF6BundleProject::ASSET_GLOBAL_DEPENDENCY) { Dictionary dep; dep["id"] = a.id; dep["scope"] = "global"; dep["path"] = a.runtime_path.trim_prefix("app:/").trim_prefix("/").replace("\\", "/"); dep["required"] = a.required; dependencies.push_back(dep); }
    }
    bundle["dependencies"] = dependencies; bundle["authoring_assets"] = published_assets;
    if (wrote_shared_resources) {
        const String shared_id = _bundle_safe_component(p.id) + ".shared";
        Dictionary shared_mod;
        shared_mod["schema"] = "edf6mod-package-v3";
        shared_mod["id"] = shared_id;
        shared_mod["name"] = (p.name.is_empty() ? p.id : p.name) + " Shared";
        shared_mod["version"] = p.version.is_empty() ? String("0.1.0") : p.version;
        shared_mod["layout"] = "direct";
        if (!_bundle_write_text(root.path_join("shared").path_join("mod.json"), JSON::stringify(shared_mod, "  ", false, true), err)) { result.error = err; return result; }
        Array embedded_packages;
        Dictionary embedded_entry;
        embedded_entry["id"] = shared_id;
        embedded_entry["path"] = "shared";
        embedded_entry["required"] = true;
        embedded_packages.push_back(embedded_entry);
        bundle["embedded_packages"] = embedded_packages;
    }
    Dictionary policy; Array precedence; precedence.push_back("pack_override"); precedence.push_back("bundle_override"); precedence.push_back("global_mods"); precedence.push_back("vanilla"); policy["resource_precedence"] = precedence; policy["logical_pack_identity"] = "stable"; policy["physical_missionpack_assignment"] = "runtime_materializer_only"; bundle["runtime_policy"] = policy;
    String plugin_text;
    if (!p.plugins.is_empty()) {
        Array plugins;
        for (const String &source : p.plugins) {
            const String path = "plugins/" + source.get_file();
            const String target = root.path_join(path);
            EDF6BundlePlugin::Info info;
            // Checksum and checks of the copy: the author may build the DLL again at any moment.
            if (!_bundle_copy_file(source, target, err) || !EDF6BundlePlugin::inspect(target, info, err)) { result.error = err; return result; }
            const String sha = FileAccess::get_sha256(target);
            if (sha.length() != 64) { result.error = "Cannot read the plugin: " + target; return result; }
            Dictionary plugin; plugin["path"] = path; plugin["sha256"] = sha; plugin["required"] = true; plugins.push_back(plugin);
            plugin_text += "  " + path + "\n    SHA-256 " + sha + "\n";
        }
        bundle["runtime_plugins"] = plugins;
        plugin_text = "\nTHIS BUNDLE RUNS PROGRAM CODE\nMod Platform loads these DLLs into the game every time it starts with this Bundle installed, also when you play other missions. Install the Bundle only if you trust its author.\n" + plugin_text;
    }
    if (!_bundle_write_text(root.path_join("bundle.json"), JSON::stringify(bundle, "  ", false, true), err)) { result.error = err; return result; }
    String readme = "EDF6 Mission Studio Bundle Project V1\n\nThis directory is a logical Mission Bundle. Logical pack ids are canonical. MissionPackXX numbering is intentionally absent and belongs to runtime/development materialization only.\nResource precedence: pack override > bundle override > global Mods > vanilla.\nNormal authored packs publish mode_template=vanilla_by_parity: EDF6 Mod Platform derives the registration/LIST/TXT template read-only from the user's vanilla EDF6 installation after the physical slot is allocated. An explicit mode_config remains an advanced donor override and is copied only when the author configured it.\n";
    readme += plugin_text;
    if (!_bundle_write_text(root.path_join("README.txt"), readme, err)) { result.error = err; return result; }
    int mode_config_packs = 0; for (int pi = 0; pi < p.packs.size(); pi++) if (!p.packs[pi].mode_config_source_path.strip_edges().is_empty()) mode_config_packs++;
    const int vanilla_template_packs = p.packs.size() - mode_config_packs;
    Dictionary report; report["schema"] = "EDF6_MISSION_STUDIO_R35_BUNDLE_BUILD_V1"; report["status"] = vanilla_template_packs == p.packs.size() ? "PASS_OFFLINE_BUILD__VANILLA_TEMPLATE_BUNDLE_READY_RUNTIME_PENDING" : "PASS_OFFLINE_BUILD__CONFIGLESS_BUNDLE_READY_RUNTIME_PENDING"; report["published_layout"] = p_published; report["bundle_id"] = p.id; report["logical_packs"] = p.packs.size(); report["built_missions"] = mission_count; report["assets"] = p.assets.size(); report["plugins"] = p.plugins.size(); report["mode_config_packs"] = mode_config_packs; report["vanilla_template_packs"] = vanilla_template_packs; report["physical_missionpack_identity"] = "ABSENT_BY_DESIGN";
    if (!_bundle_write_text(root.path_join("BUILD_REPORT.json"), JSON::stringify(report, "  ", false, true), err)) { result.error = err; return result; }

    const bool had_final = FileAccess::exists(final_root) || DirAccess::dir_exists_absolute(final_root);
    if (had_final) {
        Error backup = DirAccess::rename_absolute(final_root, backup_root);
        if (backup != OK) {
            _bundle_remove_tree(root, err);
            result.error = "Cannot move previous Bundle output aside before promotion: " + final_root;
            return result;
        }
    }
    Error promote = DirAccess::rename_absolute(root, final_root);
    if (promote != OK) {
        String restore_error;
        if (had_final) {
            Error restore = DirAccess::rename_absolute(backup_root, final_root);
            if (restore != OK) restore_error = " Previous output restore also failed: " + backup_root + " -> " + final_root;
        }
        _bundle_remove_tree(root, err);
        result.error = "Cannot atomically promote Bundle staging output: " + root + " -> " + final_root + restore_error;
        return result;
    }
    if (had_final) {
        String cleanup_error;
        _bundle_remove_tree(backup_root, cleanup_error);
    }

    result.ok = true; result.output_root = final_root; result.packs = p.packs.size(); result.missions = mission_count; result.assets = p.assets.size(); return result;
}

EDF6BundleProject::BuildSummary EDF6BundleProject::build_to_directory(const Project &p, const String &p_output_parent) {
    BuildSummary result;
    if (p_output_parent.strip_edges().is_empty()) { result.error = "No Bundle build output directory selected."; return result; }
    return _bundle_build(p, _bundle_globalize(p_output_parent).path_join("EDF6_BundleBuild_" + _bundle_safe_component(p.id)), false);
}

EDF6BundleProject::BuildSummary EDF6BundleProject::publish(const Project &p, const String &p_output_parent) {
    BuildSummary result;
    if (p_output_parent.strip_edges().is_empty()) { result.error = "No Bundle publish output directory selected."; return result; }
    return _bundle_build(p, _bundle_globalize(p_output_parent).path_join("MissionBundles").path_join(_bundle_safe_component(p.id)), true);
}
