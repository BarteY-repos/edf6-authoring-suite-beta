#pragma once

#include "core/templates/vector.h"
#include "core/templates/hash_set.h"
#include "core/string/ustring.h"
#include "core/variant/dictionary.h"

class EDF6BundleProject {
public:
    enum AssetDistribution {
        ASSET_GLOBAL_DEPENDENCY,
        ASSET_BUNDLE_OVERRIDE,
        ASSET_PACK_OVERRIDE,
    };

    struct MissionRef {
        String id;
        String title;
        String scene_path;
        bool enabled = true;
    };

    struct LogicalPack {
        String id;
        String name;
        // Text the game shows for this mode in Select Game Mode; empty = Mod Platform writes "bundle / pack id".
        String description;
        Vector<MissionRef> missions;
        int preferred_dev_slot = -1;
        // Optional CONFIG-less bridge. The authoring source is copied into the
        // published logical pack; the runtime manifest never exposes this local path.
        String mode_config_source_path;
        int mode_config_source_slot = -1;
        // What this pack changes in the base campaign's limits: difficulty (see difficulty_name) -> weapon_drop
        // ([highest level in the first mission, in the last mission, levels below that still drop]), weapon_limit,
        // armor_limit ([first mission, last mission]), enemy_hp, enemy_attack (factors). Mod Platform 1.2.1 reads it from bundle.json; an older one ignores it and the pack plays with the campaign's limits.
        Dictionary mode_limits;
    };

    static constexpr int DIFFICULTY_COUNT = 5;
    static const char *difficulty_name(int p_index); // EASY .. INFERNO

    struct AssetRef {
        String id;
        String runtime_path;
        String source_path;
        AssetDistribution distribution = ASSET_GLOBAL_DEPENDENCY;
        String pack_id;
        bool required = true;
    };

    struct Project {
        String id;
        String name;
        String version = "0.1.0";
        String author;
        Vector<LogicalPack> packs;
        Vector<AssetRef> assets;
        // DLLs that Mod Platform runs while the Bundle is installed. The file name is the one in <Bundle>/plugins.
        Vector<String> plugins;
    };

    struct BuildSummary {
        bool ok = false;
        String error;
        String output_root;
        int packs = 0;
        int missions = 0;
        int assets = 0;
    };

    static String schema_name();
    static String distribution_name(AssetDistribution p_distribution);
    static bool parse_distribution(const String &p_name, AssetDistribution &r_distribution);
    static bool load(const String &p_path, Project &r_project, String &r_error);
    static bool save(const String &p_path, const Project &p_project, String &r_error);
    // p_compare_shared = false (opening a project): files of one runtime path are not
    // compared, so a Bundle whose map was rebuilt since still opens and can be repaired.
    static bool validate(const Project &p_project, String &r_error, bool p_require_sources = true, bool p_compare_shared = true);
    // Mod Platform loads a mission only when its ID starts with M or DM and
    // refuses the whole Bundle otherwise. Gives the ID in a form it accepts.
    static String loader_mission_id(const String &p_id);
    static bool loader_mission_ids_gate(const Project &p_project, String &r_error);
    // NB-8.2 (owner decision 2026-12-05): a map copy whose edits changed the NAV ships only with a NAV built from
    // scratch. Reads NATIVE_FORK_RECEIPT.json next to each map asset; one line per blocked copy. Not part of
    // validate(), so a Bundle with such a copy can still be saved and edited.
    static bool navigation_ship_gate(const Project &p_project, Vector<String> &r_blocked);
    // Register a ready-to-use native resource tree in the existing Bundle scope.
    static bool import_native_package(const String &p_root, Project &r_project, int &r_added, String &r_error);
    static Dictionary native_unit_preview_sources(const Project &p_project, const String &p_root, const String &p_model_hint);
    static Dictionary inspect_native_dependencies(const Project &p_project, const HashSet<String> &p_game_paths, const String &p_root = String());
    static bool is_native_object_resource(const String &p_runtime_path, const String &p_source_path);
    static String to_json(const Project &p_project);
    static BuildSummary build_to_directory(const Project &p_project, const String &p_output_parent);
    static BuildSummary publish(const Project &p_project, const String &p_output_parent);
};
