#include "edf6_map_authoring_nodes.h"
#include "edf6_native_scene_transform_export.h"

#include "core/config/engine.h"
#include "core/error/error_macros.h"
#include "core/io/image.h"
#include "core/object/class_db.h"
#include "core/variant/array.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/material.h"
#include "scene/resources/mesh.h"

void EDF6MapProject3D::_bind_methods() {
#define BIND_MAP_METHODS(T, name) \
    ClassDB::bind_method(D_METHOD("set_" #name, "value"), &T::set_##name); \
    ClassDB::bind_method(D_METHOD("get_" #name), &T::get_##name)

    BIND_MAP_METHODS(EDF6MapProject3D, project_id);
    BIND_MAP_METHODS(EDF6MapProject3D, display_name);
    BIND_MAP_METHODS(EDF6MapProject3D, map_family);
    BIND_MAP_METHODS(EDF6MapProject3D, weather_mode);
    BIND_MAP_METHODS(EDF6MapProject3D, weather_params);
    BIND_MAP_METHODS(EDF6MapProject3D, weather_profile);
    BIND_MAP_METHODS(EDF6MapProject3D, weather_profile_json);
    BIND_MAP_METHODS(EDF6MapProject3D, weather_local_rmpa_json);
    BIND_MAP_METHODS(EDF6MapProject3D, weather_resource_rab);
    BIND_MAP_METHODS(EDF6MapProject3D, gameplay_center_xz);
    BIND_MAP_METHODS(EDF6MapProject3D, gameplay_half_extents_xz);
    BIND_MAP_METHODS(EDF6MapProject3D, gameplay_vertical_center);
    BIND_MAP_METHODS(EDF6MapProject3D, gameplay_vertical_half_extent);
    BIND_MAP_METHODS(EDF6MapProject3D, navmesh_mode);
    BIND_MAP_METHODS(EDF6MapProject3D, navmesh_source_path);
    BIND_MAP_METHODS(EDF6MapProject3D, navmesh_navigation_groups);
    BIND_MAP_METHODS(EDF6MapProject3D, native_source_bindings_path);
    BIND_MAP_METHODS(EDF6MapProject3D, native_source_bindings_sha256);
    BIND_MAP_METHODS(EDF6MapProject3D, native_source_mac_sha256);
    BIND_MAP_METHODS(EDF6MapProject3D, native_source_rab_sha256);
    ClassDB::bind_method(D_METHOD("export_native_transform_patch", "new_json_path"), &EDF6MapProject3D::export_native_transform_patch);
    ClassDB::bind_method(D_METHOD("export_native_structural_action", "new_json_path"), &EDF6MapProject3D::export_native_structural_action);
    ClassDB::bind_method(D_METHOD("export_native_material_scalar_action", "selected_object", "parameter_name", "new_json_path"), &EDF6MapProject3D::export_native_material_scalar_action);
    ClassDB::bind_method(D_METHOD("export_native_dds_pair_action", "selected_object", "texture_slot", "hd_file", "lod_file", "new_json_path"), &EDF6MapProject3D::export_native_dds_pair_action);
    ClassDB::bind_method(D_METHOD("get_last_native_transform_projection_error"), &EDF6MapProject3D::get_last_native_transform_projection_error);
    ClassDB::bind_method(D_METHOD("set_fresh_navmesh_enabled", "value"), &EDF6MapProject3D::set_fresh_navmesh_enabled);
    ClassDB::bind_method(D_METHOD("is_fresh_navmesh_enabled"), &EDF6MapProject3D::is_fresh_navmesh_enabled);
    ClassDB::bind_method(D_METHOD("set_allow_experimental_fmep", "value"), &EDF6MapProject3D::set_allow_experimental_fmep);
    ClassDB::bind_method(D_METHOD("is_allow_experimental_fmep"), &EDF6MapProject3D::is_allow_experimental_fmep);
    ClassDB::bind_method(D_METHOD("set_allow_mixed_fmep_offline", "value"), &EDF6MapProject3D::set_allow_mixed_fmep_offline);
    ClassDB::bind_method(D_METHOD("is_allow_mixed_fmep_offline"), &EDF6MapProject3D::is_allow_mixed_fmep_offline);
    ClassDB::bind_method(D_METHOD("set_allow_mixed_fmep_bundle", "value"), &EDF6MapProject3D::set_allow_mixed_fmep_bundle);
    ClassDB::bind_method(D_METHOD("is_allow_mixed_fmep_bundle"), &EDF6MapProject3D::is_allow_mixed_fmep_bundle);
    ClassDB::bind_method(D_METHOD("set_native_grass_species", "value"), &EDF6MapProject3D::set_native_grass_species);
    ClassDB::bind_method(D_METHOD("get_native_grass_species"), &EDF6MapProject3D::get_native_grass_species);
    ClassDB::bind_method(D_METHOD("set_allow_experimental_native_grass", "value"), &EDF6MapProject3D::set_allow_experimental_native_grass);
    ClassDB::bind_method(D_METHOD("is_allow_experimental_native_grass"), &EDF6MapProject3D::is_allow_experimental_native_grass);
    ClassDB::bind_method(D_METHOD("set_fmep_sgott_path", "value"), &EDF6MapProject3D::set_fmep_sgott_path);
    ClassDB::bind_method(D_METHOD("get_fmep_sgott_path"), &EDF6MapProject3D::get_fmep_sgott_path);

    ADD_GROUP("Map Identity", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "project_id"), "set_project_id", "get_project_id");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "display_name"), "set_display_name", "get_display_name");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "map_family"), "set_map_family", "get_map_family");
    ADD_GROUP("Environment / Gameplay Bounds", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "weather_mode", PROPERTY_HINT_ENUM, "builtin_daylight_v1,builtin_sunset_v1,builtin_night_v1,builtin_overcast_v1,builtin_cave_v1,authored_weather_v1,source_profile"), "set_weather_mode", "get_weather_mode");
    ADD_PROPERTY(PropertyInfo(Variant::DICTIONARY, "weather_params"), "set_weather_params", "get_weather_params");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "weather_profile"), "set_weather_profile", "get_weather_profile");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "weather_profile_json", PROPERTY_HINT_FILE, "*.json"), "set_weather_profile_json", "get_weather_profile_json");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "weather_local_rmpa_json", PROPERTY_HINT_FILE, "*.json"), "set_weather_local_rmpa_json", "get_weather_local_rmpa_json");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "weather_resource_rab", PROPERTY_HINT_FILE, "*.rab"), "set_weather_resource_rab", "get_weather_resource_rab");
    ADD_PROPERTY(PropertyInfo(Variant::VECTOR2, "gameplay_center_xz"), "set_gameplay_center_xz", "get_gameplay_center_xz");
    ADD_PROPERTY(PropertyInfo(Variant::VECTOR2, "gameplay_half_extents_xz"), "set_gameplay_half_extents_xz", "get_gameplay_half_extents_xz");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "gameplay_vertical_center"), "set_gameplay_vertical_center", "get_gameplay_vertical_center");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "gameplay_vertical_half_extent", PROPERTY_HINT_RANGE, "0.1,100000,0.1,or_greater"), "set_gameplay_vertical_half_extent", "get_gameplay_vertical_half_extent");
    ADD_GROUP("Fresh NavMesh", "");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "fresh_navmesh_enabled"), "set_fresh_navmesh_enabled", "is_fresh_navmesh_enabled");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "navmesh_mode", PROPERTY_HINT_ENUM, "SINGLE_TILE,MULTI_TILE"), "set_navmesh_mode", "get_navmesh_mode");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "navmesh_source_path", PROPERTY_HINT_FILE, "*.json"), "set_navmesh_source_path", "get_navmesh_source_path");
    ADD_PROPERTY(PropertyInfo(Variant::PACKED_STRING_ARRAY, "navmesh_navigation_groups"), "set_navmesh_navigation_groups", "get_navmesh_navigation_groups");
    ADD_GROUP("Experimental Field Terrain FMEP V0", "");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "allow_experimental_fmep"), "set_allow_experimental_fmep", "is_allow_experimental_fmep");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "allow_mixed_fmep_offline"), "set_allow_mixed_fmep_offline", "is_allow_mixed_fmep_offline");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "allow_mixed_fmep_bundle"), "set_allow_mixed_fmep_bundle", "is_allow_mixed_fmep_bundle");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_sgott_path", PROPERTY_HINT_FILE, "*.js"), "set_fmep_sgott_path", "get_fmep_sgott_path");
    ADD_GROUP("Native Grass R53", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "native_grass_species", PROPERTY_HINT_ENUM, "sk_grassleaf504a,sk_grassleaf501a"), "set_native_grass_species", "get_native_grass_species");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "allow_experimental_native_grass"), "set_allow_experimental_native_grass", "is_allow_experimental_native_grass");
    ADD_GROUP("Native Imported Source (NAT-09.3)", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "native_source_bindings_path", PROPERTY_HINT_FILE, "*.json"), "set_native_source_bindings_path", "get_native_source_bindings_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "native_source_bindings_sha256", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_STORAGE), "set_native_source_bindings_sha256", "get_native_source_bindings_sha256");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "native_source_mac_sha256", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_STORAGE), "set_native_source_mac_sha256", "get_native_source_mac_sha256");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "native_source_rab_sha256", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_STORAGE), "set_native_source_rab_sha256", "get_native_source_rab_sha256");
#undef BIND_MAP_METHODS
}

bool EDF6MapProject3D::export_native_transform_patch(const String &p_new_json_path) {
    last_native_transform_projection_error = String();
    return EDF6NativeSceneTransformExport::write_k8_patch(this, p_new_json_path, last_native_transform_projection_error);
}

bool EDF6MapProject3D::export_native_structural_action(const String &p_new_json_path) {
    last_native_transform_projection_error = String();
    return EDF6NativeSceneTransformExport::write_structural_action(this, p_new_json_path, last_native_transform_projection_error);
}

bool EDF6MapProject3D::export_native_material_scalar_action(EDF6MapObject3D *p_selected,
        const String &p_parameter, const String &p_new_json_path) {
    last_native_transform_projection_error = String();
    return EDF6NativeSceneTransformExport::write_material_scalar_action(this, p_selected,
            p_parameter, p_new_json_path, last_native_transform_projection_error);
}

bool EDF6MapProject3D::export_native_dds_pair_action(EDF6MapObject3D *p_selected,
        const String &p_texture_slot, const String &p_hd_file,
        const String &p_lod_file, const String &p_new_json_path) {
    last_native_transform_projection_error = String();
    return EDF6NativeSceneTransformExport::write_dds_pair_action(this, p_selected,
            p_texture_slot, p_hd_file, p_lod_file, p_new_json_path,
            last_native_transform_projection_error);
}

void EDF6MapProject3D::set_fresh_navmesh_enabled(bool p_value) {
    fresh_navmesh_enabled = p_value;
    if (!p_value) {
        clear_navmesh_preview_triangle_edges();
    }
}

void EDF6MapProject3D::set_navmesh_mode(const String &p_value) {
    const String value = p_value.strip_edges().to_upper();
    if (value == "SINGLE_TILE" || value == "MULTI_TILE") {
        if (navmesh_mode != value) {
            navmesh_mode = value;
            clear_navmesh_preview_triangle_edges();
        }
    }
}

void EDF6MapProject3D::set_navmesh_source_path(const String &p_value) {
    const String value = p_value.strip_edges();
    if (navmesh_source_path != value) {
        navmesh_source_path = value;
        clear_navmesh_preview_triangle_edges();
    }
}

void EDF6MapProject3D::set_navmesh_navigation_groups(const PackedStringArray &p_value) {
    navmesh_navigation_groups = p_value;
    clear_navmesh_preview_triangle_edges();
}

void EDF6MapProject3D::set_navmesh_preview_triangle_edges(const PackedVector3Array &p_edges) {
    navmesh_preview_triangle_edges = p_edges;
#ifdef TOOLS_ENABLED
    update_gizmos();
#endif
}

void EDF6MapProject3D::clear_navmesh_preview_triangle_edges() {
    navmesh_preview_triangle_edges.clear();
#ifdef TOOLS_ENABLED
    update_gizmos();
#endif
}

void EDF6MapAssetDefinition::_bind_methods() {
#define BIND_ASSET(name) \
    ClassDB::bind_method(D_METHOD("set_" #name, "value"), &EDF6MapAssetDefinition::set_##name); \
    ClassDB::bind_method(D_METHOD("get_" #name), &EDF6MapAssetDefinition::get_##name)
    BIND_ASSET(asset_id); BIND_ASSET(asset_kind); BIND_ASSET(source_mesh_path); BIND_ASSET(uv_mode);
    BIND_ASSET(meters_per_tile); BIND_ASSET(bake_anchor); BIND_ASSET(material_mode); BIND_ASSET(material_id);
    BIND_ASSET(material_bindings);
    BIND_ASSET(albedo_path); BIND_ASSET(normal_path); BIND_ASSET(packed_path); BIND_ASSET(edf_stem);
    BIND_ASSET(occlusion_path); BIND_ASSET(dirt_path);
    BIND_ASSET(companion_blend_path); BIND_ASSET(collision_mode); BIND_ASSET(collision_mesh_path);
    BIND_ASSET(navigation_mesh_path); BIND_ASSET(water_bubble_texture); BIND_ASSET(water_bubble_source);
    BIND_ASSET(water_bubble_lod_source); BIND_ASSET(water_normal_texture); BIND_ASSET(water_normal_source);
    BIND_ASSET(water_normal_lod_source);
    ClassDB::bind_method(D_METHOD("set_water_parameters", "value"), &EDF6MapAssetDefinition::set_water_parameters);
    ClassDB::bind_method(D_METHOD("get_water_parameters"), &EDF6MapAssetDefinition::get_water_parameters);
    ClassDB::bind_method(D_METHOD("set_water_surface_r51", "value"), &EDF6MapAssetDefinition::set_water_surface_r51);
    ClassDB::bind_method(D_METHOD("is_water_surface_r51"), &EDF6MapAssetDefinition::is_water_surface_r51);
    BIND_ASSET(manual_lod_source_path); BIND_ASSET(manual_lod_stem);
    BIND_ASSET(destroyed_mesh_path);
    BIND_ASSET(fmep_stem); BIND_ASSET(fmep_material_profile); BIND_ASSET(fmep_resource_mode);
    BIND_ASSET(fmep_resource_rab); BIND_ASSET(fmep_color_array); BIND_ASSET(fmep_color_lod_array);
    BIND_ASSET(fmep_normal_array); BIND_ASSET(fmep_normal_lod_array); BIND_ASSET(fmep_paint_profile_json);
    ClassDB::bind_method(D_METHOD("set_manual_lod_r60", "value"), &EDF6MapAssetDefinition::set_manual_lod_r60);
    ClassDB::bind_method(D_METHOD("is_manual_lod_r60"), &EDF6MapAssetDefinition::is_manual_lod_r60);
    ClassDB::bind_method(D_METHOD("set_destructible_prop_r60", "value"), &EDF6MapAssetDefinition::set_destructible_prop_r60);
    ClassDB::bind_method(D_METHOD("is_destructible_prop_r60"), &EDF6MapAssetDefinition::is_destructible_prop_r60);
    ClassDB::bind_method(D_METHOD("set_experimental_fmep", "value"), &EDF6MapAssetDefinition::set_experimental_fmep);
    ClassDB::bind_method(D_METHOD("is_experimental_fmep"), &EDF6MapAssetDefinition::is_experimental_fmep);
    ClassDB::bind_method(D_METHOD("get_source_path_guidance"), &EDF6MapAssetDefinition::get_source_path_guidance);
    ADD_GROUP("Shared Map Asset", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "asset_id"), "set_asset_id", "get_asset_id");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "asset_kind", PROPERTY_HINT_ENUM, "authored_terrain_mesh,authored_static_mesh"), "set_asset_kind", "get_asset_kind");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "source_mesh_path", PROPERTY_HINT_FILE, "*.obj,*.fbx"), "set_source_mesh_path", "get_source_mesh_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "uv_mode", PROPERTY_HINT_ENUM, "auto,preserve_obj,world_box"), "set_uv_mode", "get_uv_mode");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "meters_per_tile", PROPERTY_HINT_RANGE, "0.001,10000,0.01,or_greater"), "set_meters_per_tile", "get_meters_per_tile");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "bake_anchor", PROPERTY_HINT_ENUM, "origin,center_aabb,top_center_aabb"), "set_bake_anchor", "get_bake_anchor");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "material_mode", PROPERTY_HINT_ENUM, "none,standard_pbr_static_v1,pbr_alpha_cutout_v1,pbr_emissive_v1,pbr_alpha_blend_v1,glass_v1,terrain_pbr_3uv_v1"), "set_material_mode", "get_material_mode");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "material_id"), "set_material_id", "get_material_id");
    ADD_GROUP("FBX Multi-Material (Standard PBR, named slots)", "");
    ADD_PROPERTY(PropertyInfo(Variant::DICTIONARY, "material_bindings"), "set_material_bindings", "get_material_bindings");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "albedo_path", PROPERTY_HINT_FILE, "*.dds,*.png,*.tga"), "set_albedo_path", "get_albedo_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "normal_path", PROPERTY_HINT_FILE, "*.dds,*.png,*.tga"), "set_normal_path", "get_normal_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "packed_path", PROPERTY_HINT_FILE, "*.dds,*.png,*.tga"), "set_packed_path", "get_packed_path");
    ADD_GROUP("Terrain PBR 3UV (Terrain FBX only)", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "occlusion_path", PROPERTY_HINT_FILE, "*.dds,*.png,*.tga"), "set_occlusion_path", "get_occlusion_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "dirt_path", PROPERTY_HINT_FILE, "*.dds,*.png,*.tga"), "set_dirt_path", "get_dirt_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "edf_stem"), "set_edf_stem", "get_edf_stem");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "companion_blend_path", PROPERTY_HINT_FILE, "*.blend"), "set_companion_blend_path", "get_companion_blend_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "collision_mode", PROPERTY_HINT_ENUM, "render_mesh,source_mesh"), "set_collision_mode", "get_collision_mode");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "collision_mesh_path", PROPERTY_HINT_FILE, "*.obj,*.fbx"), "set_collision_mesh_path", "get_collision_mesh_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "navigation_mesh_path", PROPERTY_HINT_FILE, "*.obj"), "set_navigation_mesh_path", "get_navigation_mesh_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "source_path_guidance", PROPERTY_HINT_MULTILINE_TEXT, "", PROPERTY_USAGE_EDITOR | PROPERTY_USAGE_READ_ONLY), "", "get_source_path_guidance");
    ADD_GROUP("Water R51 (Runtime Pending)", "");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "water_surface_r51"), "set_water_surface_r51", "is_water_surface_r51");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "water_bubble_texture"), "set_water_bubble_texture", "get_water_bubble_texture");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "water_bubble_source", PROPERTY_HINT_FILE, "*.dds"), "set_water_bubble_source", "get_water_bubble_source");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "water_bubble_lod_source", PROPERTY_HINT_FILE, "*.dds"), "set_water_bubble_lod_source", "get_water_bubble_lod_source");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "water_normal_texture"), "set_water_normal_texture", "get_water_normal_texture");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "water_normal_source", PROPERTY_HINT_FILE, "*.dds"), "set_water_normal_source", "get_water_normal_source");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "water_normal_lod_source", PROPERTY_HINT_FILE, "*.dds"), "set_water_normal_lod_source", "get_water_normal_lod_source");
    ADD_PROPERTY(PropertyInfo(Variant::DICTIONARY, "water_parameters"), "set_water_parameters", "get_water_parameters");
    ADD_GROUP("Manual LOD R60 (Runtime Pending)", "");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "manual_lod_r60"), "set_manual_lod_r60", "is_manual_lod_r60");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "manual_lod_source_path", PROPERTY_HINT_FILE, "*.obj,*.fbx"), "set_manual_lod_source_path", "get_manual_lod_source_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "manual_lod_stem"), "set_manual_lod_stem", "get_manual_lod_stem");
    ADD_GROUP("Destructible R60 (Runtime Pending)", "");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "destructible_prop_r60"), "set_destructible_prop_r60", "is_destructible_prop_r60");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "destroyed_mesh_path", PROPERTY_HINT_FILE, "*.obj"), "set_destroyed_mesh_path", "get_destroyed_mesh_path");
    ADD_GROUP("Experimental Field Terrain FMEP V0", "");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "experimental_fmep"), "set_experimental_fmep", "is_experimental_fmep");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_stem"), "set_fmep_stem", "get_fmep_stem");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_material_profile", PROPERTY_HINT_ENUM, "engine_resident_planar_paint_v1,engine_resident_cap1_v1,legacy_untextured_diag_v1"), "set_fmep_material_profile", "get_fmep_material_profile");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_resource_mode", PROPERTY_HINT_ENUM, "RAB,PROJECTED_ARRAYS"), "set_fmep_resource_mode", "get_fmep_resource_mode");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_resource_rab", PROPERTY_HINT_FILE, "*.rab"), "set_fmep_resource_rab", "get_fmep_resource_rab");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_color_array", PROPERTY_HINT_FILE, "*.dds"), "set_fmep_color_array", "get_fmep_color_array");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_color_lod_array", PROPERTY_HINT_FILE, "*.dds"), "set_fmep_color_lod_array", "get_fmep_color_lod_array");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_normal_array", PROPERTY_HINT_FILE, "*.dds"), "set_fmep_normal_array", "get_fmep_normal_array");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_normal_lod_array", PROPERTY_HINT_FILE, "*.dds"), "set_fmep_normal_lod_array", "get_fmep_normal_lod_array");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "fmep_paint_profile_json", PROPERTY_HINT_FILE, "*.json"), "set_fmep_paint_profile_json", "get_fmep_paint_profile_json");
#undef BIND_ASSET
}

String EDF6MapAssetDefinition::get_source_path_guidance() const {
    return "Collision override: assign a separate collision mesh only when Collision Mode is source_mesh; keep it simpler than the render mesh. "
            "Navigation mesh: use walkable geometry in OBJ format. "
            "Water: bubble/normal texture fields are EDF6 DDS basenames; choose authored files in the separate source/LOD source fields. "
            "Manual LOD: assign the authored lower-detail OBJ/FBX used as the explicit LOD source. "
            "Destroyed mesh: assign the alternate destroyed-state OBJ; it is paired with this asset's intact OBJ. "
            "FMEP: project fmep_sgott_path points to external sgott.js.";
}

EDF6MapObject3D::EDF6MapObject3D() {
#ifdef TOOLS_ENABLED
    set_notify_transform(true);
#endif
}

// Native Field CPU layers are the *already-decoded* Image resources from the
// existing DDS reader. A stock Godot 4.7.2 headless save/reload may leave the
// serialized GPU Texture2DArray with zero layers, but these CPU resources
// survive source-lost PackedScene reopening without original EDF6 binaries.
static Ref<Texture2DArray> _native_field_reupload_cpu_layers(Node *p_field_root, const StringName &p_meta_key) {
    Ref<Texture2DArray> result;
    const Variant raw = p_field_root->get_meta(p_meta_key, Variant());
    if (raw.get_type() != Variant::ARRAY) return result;
    const Array layers = raw;
    // Match the existing DDS DX10 parser's maximum supported array size.
    if (layers.is_empty() || layers.size() > 256) return result;
    Vector<Ref<Image>> images;
    if (images.resize(layers.size()) != OK) return result;
    for (int i = 0; i < layers.size(); i++) {
        if (layers[i].get_type() != Variant::OBJECT) return Ref<Texture2DArray>();
        const Ref<Image> image = layers[i];
        if (image.is_null() || image->is_empty()) return Ref<Texture2DArray>();
        images.write[i] = image;
    }
    // Fields that share their layers share one GPU array too.
    static HashMap<ObjectID, ObjectID> array_by_first_layer;
    const ObjectID first = images[0]->get_instance_id();
    if (array_by_first_layer.has(first)) {
        result = Ref<Texture2DArray>(ObjectDB::get_instance<Texture2DArray>(array_by_first_layer[first]));
        if (result.is_valid() && result->get_layers() == images.size()) return result;
        array_by_first_layer.erase(first);
    }
    result.instantiate();
    if (result->create_from_images(images) != OK) result.unref();
    if (result.is_valid()) array_by_first_layer.insert(first, result->get_instance_id());
    return result;
}

static void _native_field_restore_shader_arrays(Node *p_field_root, bool p_set_aside = false) {
    if (!p_field_root->has_meta(SNAME("edf6_native_field_color_cpu_images"))) return;
    const Ref<Texture2DArray> color = p_set_aside ? Ref<Texture2DArray>() : _native_field_reupload_cpu_layers(p_field_root, SNAME("edf6_native_field_color_cpu_images"));
    if (color.is_null() && !p_set_aside) {
        WARN_PRINT("Native imported Field CPU color layers are absent or invalid; preserving mesh without claiming restored material.");
        return;
    }
    const Ref<Texture2DArray> normal = p_set_aside ? Ref<Texture2DArray>() : _native_field_reupload_cpu_layers(p_field_root, SNAME("edf6_native_field_normal_cpu_images"));
    for (int i = 0; i < p_field_root->get_child_count(); i++) {
        MeshInstance3D *mesh_node = Object::cast_to<MeshInstance3D>(p_field_root->get_child(i));
        if (!mesh_node) continue;
        const Ref<Mesh> mesh = mesh_node->get_mesh();
        if (mesh.is_null()) continue;
        for (int s = 0; s < mesh->get_surface_count(); s++) {
            const Ref<Material> surface_material = mesh->surface_get_material(s);
            const Ref<ShaderMaterial> shader_material = surface_material;
            if (shader_material.is_null()) continue;
            if (p_set_aside) {
                shader_material->set_shader_parameter(SNAME("field_color_array"), Variant());
                shader_material->set_shader_parameter(SNAME("field_normal_array"), Variant());
                continue;
            }
            shader_material->set_shader_parameter(SNAME("field_color_array"), color);
            // A saved scene holds neither array, so ask the shader, not the material.
            if (normal.is_valid() && shader_material->get_shader().is_valid() &&
                    shader_material->get_shader()->get_code().contains("field_normal_array")) {
                shader_material->set_shader_parameter(SNAME("field_normal_array"), normal);
            }
        }
    }
}

void EDF6MapObject3D::_validate_property(PropertyInfo &p_property) const {
    // Objects read from a game map keep the authored-only defaults (the NAT-13
    // export checks for them), so "Native Profile Key: parkbench" on a rock only
    // confused people. Keep the value stored, just do not show it there.
    if (object_kind == "native_imported_v1" && p_property.name == "native_profile_key") {
        p_property.usage &= ~PROPERTY_USAGE_EDITOR;
    }
}

void EDF6MapObject3D::_notification(int p_what) {
    if (p_what == NOTIFICATION_ENTER_TREE && object_kind == "native_imported_v1" &&
            get_meta(SNAME("edf6_native_asset_role"), String()) == "FIELD") {
        for (int i = 0; i < get_child_count(); i++) {
            _native_field_restore_shader_arrays(get_child(i));
        }
    }
#ifdef TOOLS_ENABLED
    // Saving the scene again must not write the arrays next to the layers they are made from.
    if ((p_what == NOTIFICATION_EDITOR_PRE_SAVE || p_what == NOTIFICATION_EDITOR_POST_SAVE) &&
            object_kind == "native_imported_v1" && get_meta(SNAME("edf6_native_asset_role"), String()) == "FIELD") {
        for (int i = 0; i < get_child_count(); i++) {
            _native_field_restore_shader_arrays(get_child(i), p_what == NOTIFICATION_EDITOR_PRE_SAVE);
        }
    }
    if (p_what == NOTIFICATION_TRANSFORM_CHANGED && Engine::get_singleton()->is_editor_hint()) {
        update_gizmos();
    }
#endif
}

void EDF6MapObject3D::_bind_methods() {
    ClassDB::bind_method(D_METHOD("set_instance_id", "value"), &EDF6MapObject3D::set_instance_id);
    ClassDB::bind_method(D_METHOD("get_map_instance_id"), &EDF6MapObject3D::get_instance_id);
    ClassDB::bind_method(D_METHOD("set_object_kind", "value"), &EDF6MapObject3D::set_object_kind);
    ClassDB::bind_method(D_METHOD("get_object_kind"), &EDF6MapObject3D::get_object_kind);
    ClassDB::bind_method(D_METHOD("set_native_profile_key", "value"), &EDF6MapObject3D::set_native_profile_key);
    ClassDB::bind_method(D_METHOD("get_native_profile_key"), &EDF6MapObject3D::get_native_profile_key);
    ClassDB::bind_method(D_METHOD("set_asset_id", "value"), &EDF6MapObject3D::set_asset_id);
    ClassDB::bind_method(D_METHOD("get_asset_id"), &EDF6MapObject3D::get_asset_id);
    ClassDB::bind_method(D_METHOD("set_native_model_relink_donor_record_id", "value"), &EDF6MapObject3D::set_native_model_relink_donor_record_id);
    ClassDB::bind_method(D_METHOD("get_native_model_relink_donor_record_id"), &EDF6MapObject3D::get_native_model_relink_donor_record_id);
    ClassDB::bind_method(D_METHOD("set_collision_mode", "value"), &EDF6MapObject3D::set_collision_mode);
    ClassDB::bind_method(D_METHOD("get_collision_mode"), &EDF6MapObject3D::get_collision_mode);
    ClassDB::bind_method(D_METHOD("set_navigation_group", "value"), &EDF6MapObject3D::set_navigation_group);
    ClassDB::bind_method(D_METHOD("get_navigation_group"), &EDF6MapObject3D::get_navigation_group);
    ADD_GROUP("EDF6 Map Object", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "instance_id"), "set_instance_id", "get_map_instance_id");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "object_kind", PROPERTY_HINT_ENUM, "native_prop_v2,native_imported_v1,authored_terrain_box,authored_static_box,authored_terrain_mesh,authored_static_mesh"), "set_object_kind", "get_object_kind");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "native_profile_key"), "set_native_profile_key", "get_native_profile_key");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "asset_id"), "set_asset_id", "get_asset_id");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "collision_mode", PROPERTY_HINT_ENUM, "render_mesh"), "set_collision_mode", "get_collision_mode");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "navigation_group"), "set_navigation_group", "get_navigation_group");
    ADD_GROUP("Imported Native Model Relink (Only)", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "native_model_relink_donor_record_id", PROPERTY_HINT_PLACEHOLDER_TEXT, "MAPB_T2_00000007"), "set_native_model_relink_donor_record_id", "get_native_model_relink_donor_record_id");
}

void EDF6MapStaticScatter::_bind_methods() {
    ClassDB::bind_method(D_METHOD("set_limit_to_bounds", "enabled"), &EDF6MapStaticScatter::set_limit_to_bounds);
    ClassDB::bind_method(D_METHOD("is_limit_to_bounds"), &EDF6MapStaticScatter::is_limit_to_bounds);
    ClassDB::bind_method(D_METHOD("set_bounds_min_xz", "bounds"), &EDF6MapStaticScatter::set_bounds_min_xz);
    ClassDB::bind_method(D_METHOD("get_bounds_min_xz"), &EDF6MapStaticScatter::get_bounds_min_xz);
    ClassDB::bind_method(D_METHOD("set_bounds_max_xz", "bounds"), &EDF6MapStaticScatter::set_bounds_max_xz);
    ClassDB::bind_method(D_METHOD("get_bounds_max_xz"), &EDF6MapStaticScatter::get_bounds_max_xz);
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "limit_to_bounds"), "set_limit_to_bounds", "is_limit_to_bounds");
    ADD_PROPERTY(PropertyInfo(Variant::VECTOR2, "bounds_min_xz"), "set_bounds_min_xz", "get_bounds_min_xz");
    ADD_PROPERTY(PropertyInfo(Variant::VECTOR2, "bounds_max_xz"), "set_bounds_max_xz", "get_bounds_max_xz");
#define BIND_SCATTER(name) \
    ClassDB::bind_method(D_METHOD("set_" #name, "value"), &EDF6MapStaticScatter::set_##name); \
    ClassDB::bind_method(D_METHOD("get_" #name), &EDF6MapStaticScatter::get_##name)
    BIND_SCATTER(scatter_id); BIND_SCATTER(asset_id); BIND_SCATTER(instance_prefix); BIND_SCATTER(count);
    BIND_SCATTER(seed); BIND_SCATTER(min_distance_xz); BIND_SCATTER(surface_offset_y); BIND_SCATTER(uniform_scale);
    BIND_SCATTER(yaw_deg); BIND_SCATTER(navigation_groups);
    ADD_GROUP("Static Scatter", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "scatter_id"), "set_scatter_id", "get_scatter_id");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "asset_id"), "set_asset_id", "get_asset_id");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "instance_prefix"), "set_instance_prefix", "get_instance_prefix");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "count", PROPERTY_HINT_RANGE, "1,10000,1"), "set_count", "get_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "seed", PROPERTY_HINT_RANGE, "0,2147483647,1"), "set_seed", "get_seed");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "min_distance_xz", PROPERTY_HINT_RANGE, "0,10000,0.01,or_greater"), "set_min_distance_xz", "get_min_distance_xz");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "surface_offset_y"), "set_surface_offset_y", "get_surface_offset_y");
    ADD_PROPERTY(PropertyInfo(Variant::VECTOR2, "uniform_scale"), "set_uniform_scale", "get_uniform_scale");
    ADD_PROPERTY(PropertyInfo(Variant::VECTOR2, "yaw_deg"), "set_yaw_deg", "get_yaw_deg");
    ADD_PROPERTY(PropertyInfo(Variant::PACKED_STRING_ARRAY, "navigation_groups"), "set_navigation_groups", "get_navigation_groups");
#undef BIND_SCATTER
}

void EDF6MapBuildingStack::_bind_methods() {
#define BIND_STACK(name) \
    ClassDB::bind_method(D_METHOD("set_" #name, "value"), &EDF6MapBuildingStack::set_##name); \
    ClassDB::bind_method(D_METHOD("get_" #name), &EDF6MapBuildingStack::get_##name)
    BIND_STACK(stack_id); BIND_STACK(base_asset_id); BIND_STACK(top_asset_id);
    ClassDB::bind_method(D_METHOD("set_middle_asset_ids", "value"), &EDF6MapBuildingStack::set_middle_asset_ids);
    ClassDB::bind_method(D_METHOD("get_middle_asset_ids"), &EDF6MapBuildingStack::get_middle_asset_ids);
    BIND_STACK(middle_plan); BIND_STACK(level_count); BIND_STACK(seed); BIND_STACK(level_height); BIND_STACK(yaw_per_level_deg);
    ClassDB::bind_method(D_METHOD("get_preview_module_offsets_y"), &EDF6MapBuildingStack::get_preview_module_offsets_y);
    ADD_GROUP("Building / Floor Stack", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "stack_id"), "set_stack_id", "get_stack_id");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "base_asset_id"), "set_base_asset_id", "get_base_asset_id");
    ADD_PROPERTY(PropertyInfo(Variant::PACKED_STRING_ARRAY, "middle_asset_ids"), "set_middle_asset_ids", "get_middle_asset_ids");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "top_asset_id"), "set_top_asset_id", "get_top_asset_id");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "middle_plan", PROPERTY_HINT_ENUM, "A_ONLY,CYCLE,RANDOM_SEEDED"), "set_middle_plan", "get_middle_plan");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "level_count", PROPERTY_HINT_RANGE, "1,65535,1"), "set_level_count", "get_level_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "seed", PROPERTY_HINT_RANGE, "0,2147483647,1"), "set_seed", "get_seed");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "level_height", PROPERTY_HINT_RANGE, "0.001,10000,0.01,or_greater"), "set_level_height", "get_level_height");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "yaw_per_level_deg", PROPERTY_HINT_RANGE, "-360,360,0.1,or_less,or_greater"), "set_yaw_per_level_deg", "get_yaw_per_level_deg");
    ADD_PROPERTY(PropertyInfo(Variant::PACKED_FLOAT32_ARRAY, "preview_module_offsets_y", PROPERTY_HINT_NONE, "Ordered R8 placement elevations in local Y: base, middles, top. Empty means the module references cannot produce a valid preview.", PROPERTY_USAGE_EDITOR | PROPERTY_USAGE_READ_ONLY), "", "get_preview_module_offsets_y");
#undef BIND_STACK
}

void EDF6MapCollapseGroup::_bind_methods() {
    ClassDB::bind_method(D_METHOD("set_group_id", "value"), &EDF6MapCollapseGroup::set_group_id);
    ClassDB::bind_method(D_METHOD("get_group_id"), &EDF6MapCollapseGroup::get_group_id);
    ClassDB::bind_method(D_METHOD("set_module_asset_ids", "value"), &EDF6MapCollapseGroup::set_module_asset_ids);
    ClassDB::bind_method(D_METHOD("get_module_asset_ids"), &EDF6MapCollapseGroup::get_module_asset_ids);
    ClassDB::bind_method(D_METHOD("set_link_pairs", "value"), &EDF6MapCollapseGroup::set_link_pairs);
    ClassDB::bind_method(D_METHOD("get_link_pairs"), &EDF6MapCollapseGroup::get_link_pairs);
    ClassDB::bind_method(D_METHOD("get_authoring_summary"), &EDF6MapCollapseGroup::get_authoring_summary);
    ADD_GROUP("Collapse Group R60 (Runtime Pending)", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "group_id"), "set_group_id", "get_group_id");
    ADD_PROPERTY(PropertyInfo(Variant::PACKED_STRING_ARRAY, "module_asset_ids", PROPERTY_HINT_NONE, "Ordered destructible asset IDs. Each module must resolve to an asset with destructible metadata."), "set_module_asset_ids", "get_module_asset_ids");
    ADD_PROPERTY(PropertyInfo(Variant::PACKED_STRING_ARRAY, "link_pairs", PROPERTY_HINT_NONE, "Explicit undirected links; each item must be asset_id_a,asset_id_b using IDs from module_asset_ids."), "set_link_pairs", "get_link_pairs");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "authoring_summary", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_EDITOR | PROPERTY_USAGE_READ_ONLY), "", "get_authoring_summary");
}

PackedFloat32Array EDF6MapBuildingStack::get_preview_module_offsets_y() const {
    constexpr int32_t MAX_PREVIEW_MODULES = 256;
    PackedFloat32Array offsets;
    const bool has_base = !base_asset_id.is_empty();
    const bool has_top = !top_asset_id.is_empty();
    const int32_t middle_count = level_count - (has_base ? 1 : 0);

    // Match the recovered bridge planner's preconditions. Showing an empty
    // preview is more useful than inventing elevations for an invalid stack.
    if (middle_asset_ids.size() > 3 || (middle_count > 0 && middle_asset_ids.is_empty())) {
        return offsets;
    }

    if (has_base && offsets.size() < MAX_PREVIEW_MODULES) {
        offsets.push_back(0.0f);
    }
    for (int32_t level = has_base ? 1 : 0; level < level_count && offsets.size() < MAX_PREVIEW_MODULES; ++level) {
        offsets.push_back((float)(level * level_height));
    }
    if (has_top && offsets.size() < MAX_PREVIEW_MODULES) {
        offsets.push_back((float)(level_count * level_height));
    }
    return offsets;
}

String EDF6MapCollapseGroup::get_authoring_summary() const {
    return "Ordered modules: " + itos(module_asset_ids.size()) +
            "; explicit links: " + itos(link_pairs.size()) +
            ". Pair format: asset_id_a,asset_id_b.";
}

EDF6MapGrassRegion::EDF6MapGrassRegion() {
    outline.push_back(Vector3(-4, 0, -4));
    outline.push_back(Vector3(4, 0, -4));
    outline.push_back(Vector3(4, 0, 4));
    outline.push_back(Vector3(-4, 0, 4));
}

void EDF6MapGrassRegion::set_outline(const PackedVector3Array &p_outline) {
    outline = p_outline;
#ifdef TOOLS_ENABLED
    update_gizmos();
#endif
}

void EDF6MapGrassRegion::_bind_methods() {
    ClassDB::bind_method(D_METHOD("set_outline", "outline"), &EDF6MapGrassRegion::set_outline);
    ClassDB::bind_method(D_METHOD("get_outline"), &EDF6MapGrassRegion::get_outline);
    ClassDB::bind_method(D_METHOD("set_enabled", "value"), &EDF6MapGrassRegion::set_enabled);
    ClassDB::bind_method(D_METHOD("is_enabled"), &EDF6MapGrassRegion::is_enabled);
    ADD_PROPERTY(PropertyInfo(Variant::PACKED_VECTOR3_ARRAY, "outline"), "set_outline", "get_outline");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "enabled"), "set_enabled", "is_enabled");
}

void EDF6MapStaticScatter::set_limit_to_bounds(bool p_enabled) {
    limit_to_bounds = p_enabled;
    clear_preview_points();
}

void EDF6MapStaticScatter::set_bounds_min_xz(const Vector2 &p_bounds) {
    bounds_min_xz = p_bounds;
    clear_preview_points();
}

void EDF6MapStaticScatter::set_bounds_max_xz(const Vector2 &p_bounds) {
    bounds_max_xz = p_bounds;
    clear_preview_points();
}

void EDF6MapStaticScatter::set_scatter_id(const String &v) {
    scatter_id = v.strip_edges();
    clear_preview_points();
}

void EDF6MapStaticScatter::set_asset_id(const String &v) {
    asset_id = v.strip_edges();
    clear_preview_points();
}

void EDF6MapStaticScatter::set_instance_prefix(const String &v) {
    instance_prefix = v.strip_edges();
    clear_preview_points();
}

void EDF6MapStaticScatter::set_count(int32_t v) {
    if (v > 0 && v <= 10000) {
        count = v;
        clear_preview_points();
    }
}

void EDF6MapStaticScatter::set_seed(int32_t v) {
    if (v >= 0) {
        seed = v;
        clear_preview_points();
    }
}

void EDF6MapStaticScatter::set_min_distance_xz(real_t v) {
    if (v >= 0.0) {
        min_distance_xz = v;
        clear_preview_points();
    }
}

void EDF6MapStaticScatter::set_surface_offset_y(real_t v) {
    surface_offset_y = v;
    clear_preview_points();
}

void EDF6MapStaticScatter::set_uniform_scale(const Vector2 &v) {
    if (v.x > 0.0 && v.y >= v.x) {
        uniform_scale = v;
        clear_preview_points();
    }
}

void EDF6MapStaticScatter::set_yaw_deg(const Vector2 &v) {
    if (v.y >= v.x) {
        yaw_deg = v;
        clear_preview_points();
    }
}

void EDF6MapStaticScatter::set_navigation_groups(const PackedStringArray &v) {
    navigation_groups = v;
    clear_preview_points();
}

void EDF6MapStaticScatter::set_preview_points(const PackedVector3Array &p_points) {
    preview_points = p_points;
#ifdef TOOLS_ENABLED
    update_gizmos();
#endif
}

void EDF6MapStaticScatter::clear_preview_points() {
    preview_points.clear();
#ifdef TOOLS_ENABLED
    update_gizmos();
#endif
}
