#pragma once

#include "scene/3d/node_3d.h"
#include "core/math/vector2.h"
#include "core/variant/dictionary.h"

class EDF6MapObject3D;

// Map source authority. Its fields are editor metadata consumed by the existing
// authoring bridge; they do not define a runtime format.
class EDF6MapProject3D : public Node3D {
    GDCLASS(EDF6MapProject3D, Node3D);

    String project_id = "edf6_map_001";
    String display_name = "EDF6 Map";
    String map_family = "IG_CUSTOM01";
    String weather_mode = "builtin_daylight_v1";
    Dictionary weather_params;
    String weather_profile;
    String weather_profile_json;
    String weather_local_rmpa_json;
    String weather_resource_rab;
    Vector2 gameplay_center_xz = Vector2(0.0, 0.0);
    Vector2 gameplay_half_extents_xz = Vector2(200.0, 200.0);
    real_t gameplay_vertical_center = 0.0;
    real_t gameplay_vertical_half_extent = 200.0;
    bool fresh_navmesh_enabled = false;
    bool allow_experimental_fmep = false;
    bool allow_mixed_fmep_offline = false;
    bool allow_mixed_fmep_bundle = false;
    String native_grass_species = "sk_grassleaf504a";
    bool allow_experimental_native_grass = false;
    String fmep_sgott_path;
    String navmesh_mode = "SINGLE_TILE";
    String navmesh_source_path;
    PackedStringArray navmesh_navigation_groups;
    PackedVector3Array navmesh_preview_triangle_edges;
    // NAT-09.3: immutable source-sidecar locator for a scene-owned native map.
    // The compiled MAC/MAD/RAB bytes are never serialized into the scene.
    String native_source_bindings_path;
    String native_source_bindings_sha256;
    String native_source_mac_sha256;
    String native_source_rab_sha256;
    // Derived export diagnostics only; never a second editable transform.
    String last_native_transform_projection_error;

protected:
    static void _bind_methods();

public:
    void set_project_id(const String &p_value) { project_id = p_value.strip_edges(); }
    String get_project_id() const { return project_id; }
    void set_display_name(const String &p_value) { display_name = p_value; }
    String get_display_name() const { return display_name; }
    void set_map_family(const String &p_value) { map_family = p_value.strip_edges().to_upper(); }
    String get_map_family() const { return map_family; }
    void set_weather_mode(const String &p_value) {
        const String value = p_value.strip_edges().to_lower();
        if (value == "builtin_daylight_v1" || value == "builtin_sunset_v1" ||
                value == "builtin_night_v1" || value == "builtin_overcast_v1" ||
                value == "builtin_cave_v1" || value == "authored_weather_v1" ||
                value == "source_profile") {
            weather_mode = value;
        }
    }
    String get_weather_mode() const { return weather_mode; }
    void set_weather_params(const Dictionary &p_value) { weather_params = p_value.duplicate(true); }
    Dictionary get_weather_params() const { return weather_params.duplicate(true); }
    void set_weather_profile(const String &p_value) { weather_profile = p_value.strip_edges(); }
    String get_weather_profile() const { return weather_profile; }
    void set_weather_profile_json(const String &p_value) { weather_profile_json = p_value.strip_edges(); }
    String get_weather_profile_json() const { return weather_profile_json; }
    void set_weather_local_rmpa_json(const String &p_value) { weather_local_rmpa_json = p_value.strip_edges(); }
    String get_weather_local_rmpa_json() const { return weather_local_rmpa_json; }
    void set_weather_resource_rab(const String &p_value) { weather_resource_rab = p_value.strip_edges(); }
    String get_weather_resource_rab() const { return weather_resource_rab; }
    void set_gameplay_center_xz(const Vector2 &p_value) { gameplay_center_xz = p_value; }
    Vector2 get_gameplay_center_xz() const { return gameplay_center_xz; }
    void set_gameplay_half_extents_xz(const Vector2 &p_value) { if (p_value.x > 0.0 && p_value.y > 0.0) gameplay_half_extents_xz = p_value; }
    Vector2 get_gameplay_half_extents_xz() const { return gameplay_half_extents_xz; }
    void set_gameplay_vertical_center(real_t p_value) { gameplay_vertical_center = p_value; }
    real_t get_gameplay_vertical_center() const { return gameplay_vertical_center; }
    void set_gameplay_vertical_half_extent(real_t p_value) { if (p_value > 0.0) gameplay_vertical_half_extent = p_value; }
    real_t get_gameplay_vertical_half_extent() const { return gameplay_vertical_half_extent; }
    void set_fresh_navmesh_enabled(bool p_value);
    bool is_fresh_navmesh_enabled() const { return fresh_navmesh_enabled; }
    void set_allow_experimental_fmep(bool p_value) { allow_experimental_fmep = p_value; }
    bool is_allow_experimental_fmep() const { return allow_experimental_fmep; }
    void set_allow_mixed_fmep_offline(bool p_value) { allow_mixed_fmep_offline = p_value; }
    bool is_allow_mixed_fmep_offline() const { return allow_mixed_fmep_offline; }
    void set_allow_mixed_fmep_bundle(bool p_value) { allow_mixed_fmep_bundle = p_value; }
    bool is_allow_mixed_fmep_bundle() const { return allow_mixed_fmep_bundle; }
    void set_native_grass_species(const String &p_value) { const String value = p_value.strip_edges().to_lower(); if (value == "sk_grassleaf504a" || value == "sk_grassleaf501a") native_grass_species = value; }
    String get_native_grass_species() const { return native_grass_species; }
    void set_allow_experimental_native_grass(bool p_value) { allow_experimental_native_grass = p_value; }
    bool is_allow_experimental_native_grass() const { return allow_experimental_native_grass; }
    void set_fmep_sgott_path(const String &p_value) { fmep_sgott_path = p_value.strip_edges(); }
    String get_fmep_sgott_path() const { return fmep_sgott_path; }
    void set_navmesh_mode(const String &p_value);
    String get_navmesh_mode() const { return navmesh_mode; }
    void set_navmesh_source_path(const String &p_value);
    String get_navmesh_source_path() const { return navmesh_source_path; }
    void set_navmesh_navigation_groups(const PackedStringArray &p_value);
    PackedStringArray get_navmesh_navigation_groups() const { return navmesh_navigation_groups; }
    // Transient editor preview line list: every triangle contributes three
    // independent line segments (six node-local endpoints). Never serialized.
    void set_navmesh_preview_triangle_edges(const PackedVector3Array &p_edges);
    PackedVector3Array get_navmesh_preview_triangle_edges() const { return navmesh_preview_triangle_edges; }
    void clear_navmesh_preview_triangle_edges();
    void set_native_source_bindings_path(const String &p_value) { native_source_bindings_path = p_value.strip_edges(); }
    String get_native_source_bindings_path() const { return native_source_bindings_path; }
    void set_native_source_bindings_sha256(const String &p_value) { native_source_bindings_sha256 = p_value.strip_edges().to_lower(); }
    String get_native_source_bindings_sha256() const { return native_source_bindings_sha256; }
    void set_native_source_mac_sha256(const String &p_value) { native_source_mac_sha256 = p_value.strip_edges().to_lower(); }
    String get_native_source_mac_sha256() const { return native_source_mac_sha256; }
    void set_native_source_rab_sha256(const String &p_value) { native_source_rab_sha256 = p_value.strip_edges().to_lower(); }
    String get_native_source_rab_sha256() const { return native_source_rab_sha256; }
    bool export_native_transform_patch(const String &p_new_json_path);
    bool export_native_structural_action(const String &p_new_json_path);
    bool export_native_material_scalar_action(EDF6MapObject3D *p_selected,
            const String &p_parameter, const String &p_new_json_path);
    bool export_native_dds_pair_action(EDF6MapObject3D *p_selected,
            const String &p_texture_slot, const String &p_hd_file,
            const String &p_lod_file, const String &p_new_json_path);
    String get_last_native_transform_projection_error() const { return last_native_transform_projection_error; }
};

// Shared asset data belongs here; placements carry only an asset_id and transform.
class EDF6MapAssetDefinition : public Node3D {
    GDCLASS(EDF6MapAssetDefinition, Node3D);

    String asset_id = "map_asset_001";
    String asset_kind = "authored_static_mesh";
    String source_mesh_path;
    String uv_mode = "auto";
    real_t meters_per_tile = 1.0;
    String bake_anchor = "origin";
    String material_mode = "standard_pbr_static_v1";
    String material_id = "map_material_001";
    Dictionary material_bindings;
    String albedo_path;
    String normal_path;
    String packed_path;
    String occlusion_path;
    String dirt_path;
    String edf_stem;
    String companion_blend_path;
    String collision_mode = "render_mesh";
    String collision_mesh_path;
    String navigation_mesh_path;
    String water_bubble_texture = "water-bubble.dds";
    String water_bubble_source;
    String water_bubble_lod_source;
    String water_normal_texture = "water-n.dds";
    String water_normal_source;
    String water_normal_lod_source;
    Dictionary water_parameters;
    bool water_surface_r51 = false;
    bool manual_lod_r60 = false;
    String manual_lod_source_path;
    String manual_lod_stem;
    bool destructible_prop_r60 = false;
    String destroyed_mesh_path;
    bool experimental_fmep = false;
    String fmep_stem;
    String fmep_material_profile;
    String fmep_resource_mode = "RAB";
    String fmep_resource_rab;
    String fmep_color_array;
    String fmep_color_lod_array;
    String fmep_normal_array;
    String fmep_normal_lod_array;
    String fmep_paint_profile_json;

protected:
    static void _bind_methods();

public:
    String get_source_path_guidance() const;
    void set_asset_id(const String &v) { asset_id = v.strip_edges(); } String get_asset_id() const { return asset_id; }
    void set_asset_kind(const String &v) { const String x = v.strip_edges().to_lower(); if (x == "authored_terrain_mesh" || x == "authored_static_mesh") asset_kind = x; } String get_asset_kind() const { return asset_kind; }
    void set_source_mesh_path(const String &v) { source_mesh_path = v.strip_edges(); } String get_source_mesh_path() const { return source_mesh_path; }
    void set_uv_mode(const String &v) { const String x = v.strip_edges().to_lower(); if (x == "auto" || x == "preserve_obj" || x == "world_box") uv_mode = x; } String get_uv_mode() const { return uv_mode; }
    void set_meters_per_tile(real_t v) { if (v > 0.0) meters_per_tile = v; } real_t get_meters_per_tile() const { return meters_per_tile; }
    void set_bake_anchor(const String &v) { const String x = v.strip_edges().to_lower(); if (x == "origin" || x == "center_aabb" || x == "top_center_aabb") bake_anchor = x; } String get_bake_anchor() const { return bake_anchor; }
    void set_material_mode(const String &v) { const String x = v.strip_edges().to_lower(); if (x == "none" || x == "standard_pbr_static_v1" || x == "terrain_pbr_3uv_v1") material_mode = x; } String get_material_mode() const { return material_mode; }
    void set_material_id(const String &v) { material_id = v.strip_edges(); } String get_material_id() const { return material_id; }
    void set_material_bindings(const Dictionary &v) { material_bindings = v.duplicate(true); } Dictionary get_material_bindings() const { return material_bindings; }
    void set_albedo_path(const String &v) { albedo_path = v.strip_edges(); } String get_albedo_path() const { return albedo_path; }
    void set_normal_path(const String &v) { normal_path = v.strip_edges(); } String get_normal_path() const { return normal_path; }
    void set_packed_path(const String &v) { packed_path = v.strip_edges(); } String get_packed_path() const { return packed_path; }
    void set_occlusion_path(const String &v) { occlusion_path = v.strip_edges(); } String get_occlusion_path() const { return occlusion_path; }
    void set_dirt_path(const String &v) { dirt_path = v.strip_edges(); } String get_dirt_path() const { return dirt_path; }
    void set_edf_stem(const String &v) { edf_stem = v.strip_edges().to_lower(); } String get_edf_stem() const { return edf_stem; }
    void set_companion_blend_path(const String &v) { companion_blend_path = v.strip_edges(); } String get_companion_blend_path() const { return companion_blend_path; }
    void set_collision_mode(const String &v) { const String x = v.strip_edges().to_lower(); if (x == "render_mesh" || x == "source_mesh") collision_mode = x; } String get_collision_mode() const { return collision_mode; }
    void set_collision_mesh_path(const String &v) { collision_mesh_path = v.strip_edges(); } String get_collision_mesh_path() const { return collision_mesh_path; }
    void set_navigation_mesh_path(const String &v) { navigation_mesh_path = v.strip_edges(); } String get_navigation_mesh_path() const { return navigation_mesh_path; }
    void set_water_bubble_texture(const String &v) { water_bubble_texture = v.strip_edges(); } String get_water_bubble_texture() const { return water_bubble_texture; }
    void set_water_bubble_source(const String &v) { water_bubble_source = v.strip_edges(); } String get_water_bubble_source() const { return water_bubble_source; }
    void set_water_bubble_lod_source(const String &v) { water_bubble_lod_source = v.strip_edges(); } String get_water_bubble_lod_source() const { return water_bubble_lod_source; }
    void set_water_normal_texture(const String &v) { water_normal_texture = v.strip_edges(); } String get_water_normal_texture() const { return water_normal_texture; }
    void set_water_normal_source(const String &v) { water_normal_source = v.strip_edges(); } String get_water_normal_source() const { return water_normal_source; }
    void set_water_normal_lod_source(const String &v) { water_normal_lod_source = v.strip_edges(); } String get_water_normal_lod_source() const { return water_normal_lod_source; }
    void set_water_parameters(const Dictionary &v) { water_parameters = v; } Dictionary get_water_parameters() const { return water_parameters; }
    void set_water_surface_r51(bool v) { water_surface_r51 = v; } bool is_water_surface_r51() const { return water_surface_r51; }
    void set_manual_lod_r60(bool v) { manual_lod_r60 = v; } bool is_manual_lod_r60() const { return manual_lod_r60; }
    void set_manual_lod_source_path(const String &v) { manual_lod_source_path = v.strip_edges(); } String get_manual_lod_source_path() const { return manual_lod_source_path; }
    void set_manual_lod_stem(const String &v) { manual_lod_stem = v.strip_edges().to_lower(); } String get_manual_lod_stem() const { return manual_lod_stem; }
    void set_destructible_prop_r60(bool v) { destructible_prop_r60 = v; } bool is_destructible_prop_r60() const { return destructible_prop_r60; }
    void set_destroyed_mesh_path(const String &v) { destroyed_mesh_path = v.strip_edges(); } String get_destroyed_mesh_path() const { return destroyed_mesh_path; }
    void set_experimental_fmep(bool v) { experimental_fmep = v; } bool is_experimental_fmep() const { return experimental_fmep; }
    void set_fmep_stem(const String &v) { fmep_stem = v.strip_edges().to_lower(); } String get_fmep_stem() const { return fmep_stem; }
    void set_fmep_material_profile(const String &v) { fmep_material_profile = v.strip_edges().to_lower(); } String get_fmep_material_profile() const { return fmep_material_profile; }
    void set_fmep_resource_mode(const String &v) { const String x = v.strip_edges().to_upper(); if (x == "RAB" || x == "PROJECTED_ARRAYS") fmep_resource_mode = x; } String get_fmep_resource_mode() const { return fmep_resource_mode; }
    void set_fmep_resource_rab(const String &v) { fmep_resource_rab = v.strip_edges(); } String get_fmep_resource_rab() const { return fmep_resource_rab; }
    void set_fmep_color_array(const String &v) { fmep_color_array = v.strip_edges(); } String get_fmep_color_array() const { return fmep_color_array; }
    void set_fmep_color_lod_array(const String &v) { fmep_color_lod_array = v.strip_edges(); } String get_fmep_color_lod_array() const { return fmep_color_lod_array; }
    void set_fmep_normal_array(const String &v) { fmep_normal_array = v.strip_edges(); } String get_fmep_normal_array() const { return fmep_normal_array; }
    void set_fmep_normal_lod_array(const String &v) { fmep_normal_lod_array = v.strip_edges(); } String get_fmep_normal_lod_array() const { return fmep_normal_lod_array; }
    void set_fmep_paint_profile_json(const String &v) { fmep_paint_profile_json = v.strip_edges(); } String get_fmep_paint_profile_json() const { return fmep_paint_profile_json; }
};

class EDF6MapObject3D : public Node3D {
    GDCLASS(EDF6MapObject3D, Node3D);
    String instance_id = "map_object_001";
    String object_kind = "native_prop_v2";
    String native_profile_key = "parkbench";
    String asset_id;
    // Only native_imported_v1 objects use this explicit source MODEL relink request.
    String native_model_relink_donor_record_id;
    String collision_mode = "render_mesh";
    String navigation_group = "ground";
protected:
    void _notification(int p_what);
    void _validate_property(PropertyInfo &p_property) const;
    static void _bind_methods();
public:
    EDF6MapObject3D();
    void set_instance_id(const String &v) { instance_id = v.strip_edges(); } String get_instance_id() const { return instance_id; }
    void set_object_kind(const String &v) { const String x = v.strip_edges().to_lower(); if (x == "native_prop_v2" || x == "native_imported_v1" || x == "authored_terrain_box" || x == "authored_static_box" || x == "authored_terrain_mesh" || x == "authored_static_mesh") object_kind = x; } String get_object_kind() const { return object_kind; }
    void set_native_profile_key(const String &v) { const String x = v.strip_edges().to_lower(); if (!x.is_empty()) native_profile_key = x; } String get_native_profile_key() const { return native_profile_key; }
    void set_asset_id(const String &v) { asset_id = v.strip_edges(); } String get_asset_id() const { return asset_id; }
    void set_native_model_relink_donor_record_id(const String &v) { if (object_kind == "native_imported_v1") native_model_relink_donor_record_id = v.strip_edges(); }
    String get_native_model_relink_donor_record_id() const { return native_model_relink_donor_record_id; }
    void set_collision_mode(const String &v) { if (v.strip_edges().to_lower() == "render_mesh") collision_mode = "render_mesh"; } String get_collision_mode() const { return collision_mode; }
    void set_navigation_group(const String &v) { navigation_group = v.strip_edges(); } String get_navigation_group() const { return navigation_group; }
};

class EDF6MapStaticScatter : public Node3D {
    GDCLASS(EDF6MapStaticScatter, Node3D);
    String scatter_id = "scatter_001";
    String asset_id;
    String instance_prefix = "scatter";
    int32_t count = 100;
    int32_t seed = 1;
    real_t min_distance_xz = 1.0;
    real_t surface_offset_y = 0.0;
    Vector2 uniform_scale = Vector2(1.0, 1.0);
    Vector2 yaw_deg = Vector2(0.0, 360.0);
    PackedStringArray navigation_groups;
    bool limit_to_bounds = false;
    Vector2 bounds_min_xz = Vector2(-10, -10);
    Vector2 bounds_max_xz = Vector2(10, 10);
    PackedVector3Array preview_points;
protected:
    static void _bind_methods();
public:
    EDF6MapStaticScatter() { navigation_groups.push_back("*"); }
    void set_scatter_id(const String &v); String get_scatter_id() const { return scatter_id; }
    void set_asset_id(const String &v); String get_asset_id() const { return asset_id; }
    void set_instance_prefix(const String &v); String get_instance_prefix() const { return instance_prefix; }
    void set_limit_to_bounds(bool p_enabled);
    bool is_limit_to_bounds() const { return limit_to_bounds; }
    void set_bounds_min_xz(const Vector2 &p_bounds);
    Vector2 get_bounds_min_xz() const { return bounds_min_xz; }
    void set_bounds_max_xz(const Vector2 &p_bounds);
    Vector2 get_bounds_max_xz() const { return bounds_max_xz; }
    void set_count(int32_t v); int32_t get_count() const { return count; }
    void set_seed(int32_t v); int32_t get_seed() const { return seed; }
    void set_min_distance_xz(real_t v); real_t get_min_distance_xz() const { return min_distance_xz; }
    void set_surface_offset_y(real_t v); real_t get_surface_offset_y() const { return surface_offset_y; }
    void set_uniform_scale(const Vector2 &v); Vector2 get_uniform_scale() const { return uniform_scale; }
    void set_yaw_deg(const Vector2 &v); Vector2 get_yaw_deg() const { return yaw_deg; }
    void set_navigation_groups(const PackedStringArray &v); PackedStringArray get_navigation_groups() const { return navigation_groups; }
    // Transient node-local marker positions for generated scatter previews.
    // This data has no property and is never written into the scene.
    void set_preview_points(const PackedVector3Array &p_points);
    PackedVector3Array get_preview_points() const { return preview_points; }
    void clear_preview_points();
};

class EDF6MapBuildingStack : public Node3D {
    GDCLASS(EDF6MapBuildingStack, Node3D);
    String stack_id = "building_stack_001";
    String base_asset_id;
    PackedStringArray middle_asset_ids;
    String top_asset_id;
    String middle_plan = "CYCLE";
    int32_t level_count = 3;
    int32_t seed = 1;
    real_t level_height = 3.0;
    real_t yaw_per_level_deg = 0.0;
protected:
    static void _bind_methods();
public:
    void set_stack_id(const String &v) { stack_id = v.strip_edges(); } String get_stack_id() const { return stack_id; }
    void set_base_asset_id(const String &v) { base_asset_id = v.strip_edges(); } String get_base_asset_id() const { return base_asset_id; }
    void set_middle_asset_ids(const PackedStringArray &v) { middle_asset_ids = v; } PackedStringArray get_middle_asset_ids() const { return middle_asset_ids; }
    void set_top_asset_id(const String &v) { top_asset_id = v.strip_edges(); } String get_top_asset_id() const { return top_asset_id; }
    void set_middle_plan(const String &v) { const String x = v.strip_edges().to_upper(); if (x == "A_ONLY" || x == "CYCLE" || x == "RANDOM_SEEDED") middle_plan = x; } String get_middle_plan() const { return middle_plan; }
    void set_level_count(int32_t v) { if (v >= 1) level_count = v; } int32_t get_level_count() const { return level_count; }
    void set_seed(int32_t v) { if (v >= 0) seed = v; } int32_t get_seed() const { return seed; }
    void set_level_height(real_t v) { if (v > 0.0) level_height = v; } real_t get_level_height() const { return level_height; }
    void set_yaw_per_level_deg(real_t v) { yaw_per_level_deg = v; } real_t get_yaw_per_level_deg() const { return yaw_per_level_deg; }
    // Ordered vertical offsets for the placements emitted by the R8 stack
    // planner (base, middle floors, top). Kept as derived preview data so the
    // viewport can visualize the same elevations without serializing a second
    // source of truth.
    PackedFloat32Array get_preview_module_offsets_y() const;
};

class EDF6MapCollapseGroup : public Node3D {
    GDCLASS(EDF6MapCollapseGroup, Node3D);
    String group_id = "collapse_group_001";
    PackedStringArray module_asset_ids;
    PackedStringArray link_pairs;
protected:
    static void _bind_methods();
public:
    void set_group_id(const String &v) { group_id = v.strip_edges(); } String get_group_id() const { return group_id; }
    void set_module_asset_ids(const PackedStringArray &v) { module_asset_ids = v; } PackedStringArray get_module_asset_ids() const { return module_asset_ids; }
    void set_link_pairs(const PackedStringArray &v) { link_pairs = v; } PackedStringArray get_link_pairs() const { return link_pairs; }
    String get_authoring_summary() const;
};

class EDF6MapGrassRegion : public Node3D {
    GDCLASS(EDF6MapGrassRegion, Node3D);
    PackedVector3Array outline;
    bool enabled = true;

protected:
    static void _bind_methods();

public:
    EDF6MapGrassRegion();
    void set_outline(const PackedVector3Array &p_outline);
    PackedVector3Array get_outline() const { return outline; }
    void set_enabled(bool p_value) { enabled = p_value; }
    bool is_enabled() const { return enabled; }
};
