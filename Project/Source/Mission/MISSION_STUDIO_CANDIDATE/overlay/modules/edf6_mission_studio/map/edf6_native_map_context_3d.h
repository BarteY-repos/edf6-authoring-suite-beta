#pragma once

#include "core/string/ustring.h"
#include "core/variant/dictionary.h"
#include "core/variant/array.h"
#include "scene/3d/node_3d.h"
#include "scene/resources/environment.h"
#include "scene/resources/material.h"

class EDF6NativeMapContext3D : public Node3D {
    GDCLASS(EDF6NativeMapContext3D, Node3D);

public:
    enum WorkLight { WORK_LIGHT_GAME, WORK_LIGHT_HEAD, WORK_LIGHT_FULL };

private:
    String mac_path;
    String mac_sha256;
    String rab_path;
    String rab_sha256;
    String map_family;
    PackedStringArray fmb_paths;
    String load_status = "UNINITIALIZED";

    int placement_count = 0;
    int geometry_resolved = 0;
    int field_resolved = 0;
    int field_missing = 0;
    int material_fallback = 0;
    int limited_preview = 0;
    int unresolved_count = 0;
    int mosb_complete_count = 0;
    int mosb_partial_count = 0;
    int mosb_unresolved_count = 0;
    int tree_trunk_count = 0;
    int tree_limited_count = 0;
    int tree_unresolved_count = 0;
    int total_surfaces = 0;
    int total_vertices = 0;
    int total_indices = 0;
    String appearance_notice = "Preview appearance approximation using packaged shaders (honest vertex normal shading, conservative culling, decoded DDS albedo). EDF6 native deferred G-buffer / full pixel parity is not claimed.";
    bool preview_fog_enabled = true;
    bool preview_shadow_enabled = true;
    String preview_weather_json_path;
    String preview_weather_variant = "fine";
    // Preview-only tuning; defaults keep the established render byte-identical.
    float preview_sun_energy_scale = 3.25f;
    float preview_exposure = 1.0f;  // the game's own exposure, nothing added
    // Folder holding extracted <MAP>_<PRESET>.MAE + matching weather .RAB (read-only copies).
    String preview_weather_source_dir;
    // 0 = MAE chain (linear tone + auto exposure from _tone + bloom), 1 = legacy ACES preview.
    int preview_tone_chain = 0;
    String preview_environment_status;
    bool preview_weather_loaded = false;
    // Game-formula exposure (MAE _tone) measured from the rendered view.
    bool native_tone_active = false;
    float native_tone[5] = { 0, 0, 0, 0, 0 };
    float native_tone_exposure = 1.0f;
    int native_tone_frame = 0;
    Ref<Environment> native_tone_env;
    Ref<ShaderMaterial> native_post_material;  // fog + bloom screen pass (MAE chain)
    float native_tone_target = 1.0f;
    void _update_native_tone_exposure();
    void _approach_native_tone_exposure(double p_delta);
    void _resolve_weather_sources(String &r_mae, String &r_rab) const;
    bool transient_preview_built = false;

    // Working light of the 3D view, one for the whole editor. It changes neither the scene nor the map's weather.
    static int work_light;
    static bool work_fog;
    static float work_brightness;
    int built_work_light = WORK_LIGHT_GAME;
    void _sync_work_light();
    bool _fog_on() const { return preview_fog_enabled && work_fog; }
    // The light of the map keeps the brightness of the game; only the working lights can be made brighter.
    float _exposure() const { return preview_exposure * (work_light == WORK_LIGHT_GAME ? native_tone_exposure : work_brightness); }
    void _apply_fog_and_exposure();
    void _follow_headlight();

    void _rebuild_preview_lighting();

    // Serialized transform-only edits. Source MAPB remains authoritative/read-only.
    Array placement_edits;
    String placement_edits_source_sha256; // persisted source binding; prevents stale scene edits from following a different MAC
    Array source_placements; // runtime original placements (never serialized)
    bool update_preview_placement(int p_index, const Vector3 &p_position, const Vector3 &p_rotation_deg, bool p_is_override = true);

protected:
    void _notification(int p_what);
    static void _bind_methods();

public:
    void set_mac_path(const String &p_path) { mac_path = p_path; }
    String get_mac_path() const { return mac_path; }

    void set_mac_sha256(const String &p_sha) { mac_sha256 = p_sha; }
    String get_mac_sha256() const { return mac_sha256; }

    void set_rab_path(const String &p_path) { rab_path = p_path; }
    String get_rab_path() const { return rab_path; }

    void set_rab_sha256(const String &p_sha) { rab_sha256 = p_sha; }
    String get_rab_sha256() const { return rab_sha256; }

    void set_map_family(const String &p_family) { map_family = p_family; }
    String get_map_family() const { return map_family; }

    void set_fmb_paths(const PackedStringArray &p_paths) { fmb_paths = p_paths; }
    PackedStringArray get_fmb_paths() const { return fmb_paths; }

    static void set_work_light(int p_light, bool p_fog, float p_brightness);
    static int get_work_light() { return work_light; }
    static bool is_work_fog() { return work_fog; }
    static float get_work_brightness() { return work_brightness; }

    void set_preview_fog_enabled(bool p_enabled);
    bool is_preview_fog_enabled() const { return preview_fog_enabled; }

    void set_preview_shadow_enabled(bool p_enabled);
    bool is_preview_shadow_enabled() const { return preview_shadow_enabled; }

    void set_preview_weather_json_path(const String &p_path);
    String get_preview_weather_json_path() const { return preview_weather_json_path; }

    void set_preview_sun_energy_scale(float p_scale);
    float get_preview_sun_energy_scale() const { return preview_sun_energy_scale; }
    void set_preview_exposure(float p_exposure);
    float get_preview_exposure() const { return preview_exposure; }

    void set_preview_weather_source_dir(const String &p_dir);
    String get_preview_weather_source_dir() const { return preview_weather_source_dir; }
    void _validate_property(PropertyInfo &p_property) const;
    void set_preview_tone_chain(int p_mode);
    int get_preview_tone_chain() const { return preview_tone_chain; }
    String get_preview_environment_status() const { return preview_environment_status; }
    // Verifies a Map Workspace V1 folder/manifest with the same C++ consumer Mission/Bundle use.
    static Dictionary verify_map_workspace(const String &p_manifest_or_dir);

    void set_preview_weather_variant(const String &p_variant);
    String get_preview_weather_variant() const { return preview_weather_variant; }

    bool apply_preview_weather();

    void set_load_status(const String &p_status) { load_status = p_status; }
    String get_load_status() const { return load_status; }

    void set_placement_count(int p_val) { placement_count = p_val; }
    int get_placement_count() const { return placement_count; }

    void set_geometry_resolved(int p_val) { geometry_resolved = p_val; }
    int get_geometry_resolved() const { return geometry_resolved; }

    void set_field_resolved(int p_val) { field_resolved = p_val; }
    int get_field_resolved() const { return field_resolved; }

    void set_field_missing(int p_val) { field_missing = p_val; }
    int get_field_missing() const { return field_missing; }

    void set_material_fallback(int p_val) { material_fallback = p_val; }
    int get_material_fallback() const { return material_fallback; }

    void set_limited_preview(int p_val) { limited_preview = p_val; }
    int get_limited_preview() const { return limited_preview; }

    void set_unresolved_count(int p_val) { unresolved_count = p_val; }
    int get_unresolved_count() const { return unresolved_count; }
    void set_mosb_complete_count(int p_val) { mosb_complete_count = p_val; }
    int get_mosb_complete_count() const { return mosb_complete_count; }
    void set_mosb_partial_count(int p_val) { mosb_partial_count = p_val; }
    int get_mosb_partial_count() const { return mosb_partial_count; }
    void set_mosb_unresolved_count(int p_val) { mosb_unresolved_count = p_val; }
    int get_mosb_unresolved_count() const { return mosb_unresolved_count; }
    void set_tree_trunk_count(int p_val) { tree_trunk_count = p_val; }
    int get_tree_trunk_count() const { return tree_trunk_count; }
    void set_tree_limited_count(int p_val) { tree_limited_count = p_val; }
    int get_tree_limited_count() const { return tree_limited_count; }
    void set_tree_unresolved_count(int p_val) { tree_unresolved_count = p_val; }
    int get_tree_unresolved_count() const { return tree_unresolved_count; }

    void set_total_surfaces(int p_val) { total_surfaces = p_val; }
    int get_total_surfaces() const { return total_surfaces; }

    void set_total_vertices(int p_val) { total_vertices = p_val; }
    int get_total_vertices() const { return total_vertices; }

    void set_total_indices(int p_val) { total_indices = p_val; }
    int get_total_indices() const { return total_indices; }

    void set_appearance_notice(const String &p_val) { appearance_notice = p_val; }
    String get_appearance_notice() const { return appearance_notice; }

    bool is_complete() const { return transient_preview_built && geometry_resolved > 0 && field_missing == 0 && unresolved_count == 0 && tree_limited_count == 0; }
    bool is_transient_preview_built() const { return transient_preview_built; }

    bool rebuild_transient_preview();
    void clear_transient_preview();

    void set_placement_edits_source_sha256(const String &p_sha) { placement_edits_source_sha256 = p_sha; }
    String get_placement_edits_source_sha256() const { return placement_edits_source_sha256; }
    void set_placement_edits(const Array &p_edits);
    Array get_placement_edits() const { return placement_edits.duplicate(true); }
    Dictionary get_source_placement(int p_index) const;
    // NAT-08 selection bridge. Resolve only live, context-owned transient
    // placement proxies; arbitrary authored nodes with index metadata are not
    // native selections. These methods never modify a native source file.
    Vector<Node3D *> get_preview_proxies() const;
    Node3D *get_preview_proxy_for_placement(int p_index) const;
    int get_placement_index_for_preview_node(Node *p_node) const;
    // Ray cast against only current, transient, owned mesh previews. Returns
    // { index, distance, hit_position } or an empty dictionary on no hit.
    Dictionary pick_preview_placement_ray(const Vector3 &p_world_origin, const Vector3 &p_world_direction, real_t p_max_distance) const;
    bool set_placement_edit(int p_index, const Vector3 &p_position, const Vector3 &p_rotation_deg);
    bool remove_placement_edit(int p_index);
    bool export_placement_patch(const String &p_output_json) const;
    Dictionary get_summary() const;
    String get_summary_text() const;
};

