#pragma once

#include "edf6_mission_weather_policy.h"
#include "scene/3d/node_3d.h"
#include "scene/main/node.h"

class EDF6MissionProject3D : public Node3D {
    GDCLASS(EDF6MissionProject3D, Node3D);

    String mission_id = "MISSION_001";
    String display_title = "Custom Mission";
    String display_description;
    String title_ja;
    String description_ja;
    String title_kr;
    String description_kr;
    String title_cn;
    String description_cn;
    String title_sc;
    String description_sc;
    String pack_title;
    String pack_title_ja;
    String pack_title_kr;
    String pack_title_cn;
    String thumbnail_source_path;
    String target_pack = "MissionPack07";
    String target_slot = "M001";
    String map_family;
    String weather = "fine";
    String start_event_id = "mission_start";
    String source_mode = "generated";
    String source_ac_path;
    String source_ac_sha256;
    String source_rmpa_path;
    String source_rmpa_sha256;
    String expert_origin_mode;
    String expert_base_ac_text;
    String expert_ac_text;

protected:
    static void _bind_methods();

public:
    void set_mission_id(const String &p_value) { mission_id = p_value; }
    String get_mission_id() const { return mission_id; }
    void set_display_title(const String &p_value) { display_title = p_value; }
    String get_display_title() const { return display_title; }
    void set_display_description(const String &p_value) { display_description = p_value; }
    String get_display_description() const { return display_description; }
    void set_title_ja(const String &p_value) { title_ja = p_value; }
    String get_title_ja() const { return title_ja; }
    void set_description_ja(const String &p_value) { description_ja = p_value; }
    String get_description_ja() const { return description_ja; }
    void set_title_kr(const String &p_value) { title_kr = p_value; }
    String get_title_kr() const { return title_kr; }
    void set_description_kr(const String &p_value) { description_kr = p_value; }
    String get_description_kr() const { return description_kr; }
    void set_title_cn(const String &p_value) { title_cn = p_value; }
    String get_title_cn() const { return title_cn; }
    void set_description_cn(const String &p_value) { description_cn = p_value; }
    String get_description_cn() const { return description_cn; }
    void set_title_sc(const String &p_value) { title_sc = p_value; }
    String get_title_sc() const { return title_sc; }
    void set_description_sc(const String &p_value) { description_sc = p_value; }
    String get_description_sc() const { return description_sc; }
    void set_pack_title(const String &p_value) { pack_title = p_value; }
    String get_pack_title() const { return pack_title; }
    void set_pack_title_ja(const String &p_value) { pack_title_ja = p_value; }
    String get_pack_title_ja() const { return pack_title_ja; }
    void set_pack_title_kr(const String &p_value) { pack_title_kr = p_value; }
    String get_pack_title_kr() const { return pack_title_kr; }
    void set_pack_title_cn(const String &p_value) { pack_title_cn = p_value; }
    String get_pack_title_cn() const { return pack_title_cn; }
    void set_thumbnail_source_path(const String &p_value) { thumbnail_source_path = p_value; }
    String get_thumbnail_source_path() const { return thumbnail_source_path; }
    void set_target_pack(const String &p_value) { target_pack = p_value; }
    String get_target_pack() const { return target_pack; }
    void set_target_slot(const String &p_value) { target_slot = p_value; }
    String get_target_slot() const { return target_slot; }
    void set_map_family(const String &p_value) { map_family = p_value; }
    String get_map_family() const { return map_family; }
    void set_weather(const String &p_value) { weather = p_value; }
    String get_weather() const { return weather; }
    void set_start_event_id(const String &p_value) { start_event_id = p_value; }
    String get_start_event_id() const { return start_event_id; }
    void set_source_mode(const String &p_value) { const String v = p_value.strip_edges(); if (v == "generated" || v == "imported_lossless" || v == "expert_source") source_mode = v; }
    String get_source_mode() const { return source_mode; }
    void set_source_ac_path(const String &p_value) { source_ac_path = p_value; }
    String get_source_ac_path() const { return source_ac_path; }
    void set_source_ac_sha256(const String &p_value) { source_ac_sha256 = p_value; }
    String get_source_ac_sha256() const { return source_ac_sha256; }
    void set_source_rmpa_path(const String &p_value) { source_rmpa_path = p_value; }
    String get_source_rmpa_path() const { return source_rmpa_path; }
    void set_source_rmpa_sha256(const String &p_value) { source_rmpa_sha256 = p_value; }
    String get_source_rmpa_sha256() const { return source_rmpa_sha256; }
    void set_expert_origin_mode(const String &p_value) { expert_origin_mode = p_value; }
    String get_expert_origin_mode() const { return expert_origin_mode; }
    void set_expert_base_ac_text(const String &p_value) { expert_base_ac_text = p_value; }
    String get_expert_base_ac_text() const { return expert_base_ac_text; }
    void set_expert_ac_text(const String &p_value) { expert_ac_text = p_value; }
    String get_expert_ac_text() const { return expert_ac_text; }
};

class EDF6MissionPlayerStart3D : public Node3D {
    GDCLASS(EDF6MissionPlayerStart3D, Node3D);

    String spawn_id = "player_start";
    String rmpa_name = String::utf8("プレイヤー");
    String create_function = "CreatePlayer"; // CreatePlayer or CreatePlayer_NoWeapon
    // R15H53: native RMPA spawn records retain their source group and exact p2-p1 vector.
    String rmpa_group_name = "Mission Studio Spawns";
    bool rmpa_use_exact_p2_offset = false;
    Vector3 rmpa_p2_offset = Vector3(0, 0, -10);
    String source_binding_json;
    String rmpa_source_binding_json;

protected:
    static void _bind_methods();

public:
    void set_spawn_id(const String &p_value) { spawn_id = p_value; }
    String get_spawn_id() const { return spawn_id; }
    void set_rmpa_name(const String &p_value) { rmpa_name = p_value; }
    String get_rmpa_name() const { return rmpa_name; }
    void set_create_function(const String &p_value) { const String v=p_value.strip_edges(); if (v=="CreatePlayer" || v=="CreatePlayer_NoWeapon") create_function=v; }
    String get_create_function() const { return create_function; }
    void set_rmpa_group_name(const String &p_value) { rmpa_group_name = p_value; }
    String get_rmpa_group_name() const { return rmpa_group_name; }
    void set_rmpa_use_exact_p2_offset(bool p_value) { rmpa_use_exact_p2_offset = p_value; }
    bool is_rmpa_use_exact_p2_offset() const { return rmpa_use_exact_p2_offset; }
    void set_rmpa_p2_offset(const Vector3 &p_value) { rmpa_p2_offset = p_value; }
    Vector3 get_rmpa_p2_offset() const { return rmpa_p2_offset; }
    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
    void set_rmpa_source_binding_json(const String &p_value) { rmpa_source_binding_json = p_value; }
    String get_rmpa_source_binding_json() const { return rmpa_source_binding_json; }
};

class EDF6MissionRoutePoint3D : public Node3D {
    GDCLASS(EDF6MissionRoutePoint3D, Node3D);

    float width = -1.0f;
    int waypoint_kind = 3;
    String rmpa_name = String::utf8("名無し");
    int rmpa_gid = 0;
    bool rmpa_enabled = true;
    String point_id = "point_01";
    PackedStringArray next_point_ids;
    String source_binding_json;
    String rmpa_source_binding_json;

protected:
    static void _bind_methods();

public:
    void set_width(float p_value) { width = p_value; }
    float get_width() const { return width; }
    void set_waypoint_kind(int p_value) { waypoint_kind = p_value; }
    int get_waypoint_kind() const { return waypoint_kind; }
    void set_rmpa_name(const String &p_value) { rmpa_name = p_value; }
    String get_rmpa_name() const { return rmpa_name; }
    void set_rmpa_gid(int p_value) { rmpa_gid = p_value < 0 ? 0 : p_value; }
    int get_rmpa_gid() const { return rmpa_gid; }
    void set_rmpa_enabled(bool p_value) { rmpa_enabled = p_value; }
    bool is_rmpa_enabled() const { return rmpa_enabled; }
    void set_point_id(const String &p_value) { point_id = p_value; }
    String get_point_id() const { return point_id; }
    void set_next_point_ids(const PackedStringArray &p_value) { next_point_ids = p_value; }
    PackedStringArray get_next_point_ids() const { return next_point_ids; }
    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
    void set_rmpa_source_binding_json(const String &p_value) { rmpa_source_binding_json = p_value; }
    String get_rmpa_source_binding_json() const { return rmpa_source_binding_json; }
};

class EDF6MissionRoute3D : public Node3D {
    GDCLASS(EDF6MissionRoute3D, Node3D);

    String route_id = "route_01";
    String rmpa_name = String::utf8("ルート01");
    bool rmpa_enabled = true;
    String topology_mode = "source"; // source preserves imported topology; Generated treats source as legacy linear.
    String source_binding_json;
    String rmpa_source_binding_json;

protected:
    static void _bind_methods();

public:
    void set_route_id(const String &p_value) { route_id = p_value; }
    String get_route_id() const { return route_id; }
    void set_rmpa_name(const String &p_value) { rmpa_name = p_value; }
    String get_rmpa_name() const { return rmpa_name; }
    void set_rmpa_enabled(bool p_value) { rmpa_enabled = p_value; }
    bool is_rmpa_enabled() const { return rmpa_enabled; }
    void set_topology_mode(const String &p_value) { topology_mode = (p_value == "explicit" || p_value == "linear" || p_value == "source") ? p_value : String("source"); }
    String get_topology_mode() const { return topology_mode; }
    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
    void set_rmpa_source_binding_json(const String &p_value) { rmpa_source_binding_json = p_value; }
    String get_rmpa_source_binding_json() const { return rmpa_source_binding_json; }
};

class EDF6MissionArea3D : public Node3D {
    GDCLASS(EDF6MissionArea3D, Node3D);

    String area_id = "area_01";
    String rmpa_name = String::utf8("エリア01");
    String rmpa_group_name = "Mission Studio Areas";
    int rmpa_gid = 0;
    bool rmpa_enabled = true;
    int rmpa_metadata_count = 1;
    String shape_type = "Rectangle";
    Vector3 box_size = Vector3(20, 10, 20);
    float rectangle_angle = 0.0f;
    float diameter = 20.0f;
    float height = 10.0f;
    String source_binding_json;
    String rmpa_source_binding_json;

protected:
    static void _bind_methods();

public:
    void set_area_id(const String &p_value) { area_id = p_value; }
    String get_area_id() const { return area_id; }
    void set_rmpa_name(const String &p_value) { rmpa_name = p_value; }
    String get_rmpa_name() const { return rmpa_name; }
    void set_rmpa_group_name(const String &p_value) { rmpa_group_name = p_value; }
    String get_rmpa_group_name() const { return rmpa_group_name; }
    void set_rmpa_gid(int p_value) { rmpa_gid = p_value < 0 ? 0 : p_value; }
    int get_rmpa_gid() const { return rmpa_gid; }
    void set_rmpa_enabled(bool p_value) { rmpa_enabled = p_value; }
    bool is_rmpa_enabled() const { return rmpa_enabled; }
    void set_rmpa_metadata_count(int p_value) { rmpa_metadata_count = p_value == 0 ? 0 : 1; }
    int get_rmpa_metadata_count() const { return rmpa_metadata_count; }
    void set_shape_type(const String &p_value) { shape_type = p_value; }
    String get_shape_type() const { return shape_type; }
    void set_box_size(const Vector3 &p_value) { box_size = p_value; }
    Vector3 get_box_size() const { return box_size; }
    void set_rectangle_angle(float p_value) { rectangle_angle = p_value; }
    float get_rectangle_angle() const { return rectangle_angle; }
    void set_diameter(float p_value) { diameter = p_value; }
    float get_diameter() const { return diameter; }
    void set_height(float p_value) { height = p_value; }
    float get_height() const { return height; }
    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
    void set_rmpa_source_binding_json(const String &p_value) { rmpa_source_binding_json = p_value; }
    String get_rmpa_source_binding_json() const { return rmpa_source_binding_json; }
};

class EDF6MissionRMPASpawnPoint3D : public Node3D {
    GDCLASS(EDF6MissionRMPASpawnPoint3D, Node3D);

    String spawn_id = "rmpa_spawn_01";
    String rmpa_name = "Spawn";
    String rmpa_group_name = "Mission Studio Spawns";
    int rmpa_gid = 0;
    bool rmpa_enabled = true;
    bool rmpa_use_exact_p2_offset = false;
    Vector3 rmpa_p2_offset = Vector3(0, 0, -10);
    String rmpa_source_binding_json;

protected:
    static void _bind_methods();

public:
    void set_spawn_id(const String &p_value) { spawn_id = p_value; }
    String get_spawn_id() const { return spawn_id; }
    void set_rmpa_name(const String &p_value) { rmpa_name = p_value; }
    String get_rmpa_name() const { return rmpa_name; }
    void set_rmpa_group_name(const String &p_value) { rmpa_group_name = p_value; }
    String get_rmpa_group_name() const { return rmpa_group_name; }
    void set_rmpa_gid(int p_value) { rmpa_gid = p_value < 0 ? 0 : p_value; }
    int get_rmpa_gid() const { return rmpa_gid; }
    void set_rmpa_enabled(bool p_value) { rmpa_enabled = p_value; }
    bool is_rmpa_enabled() const { return rmpa_enabled; }
    void set_rmpa_use_exact_p2_offset(bool p_value) { rmpa_use_exact_p2_offset = p_value; }
    bool is_rmpa_use_exact_p2_offset() const { return rmpa_use_exact_p2_offset; }
    void set_rmpa_p2_offset(const Vector3 &p_value) { rmpa_p2_offset = p_value; }
    Vector3 get_rmpa_p2_offset() const { return rmpa_p2_offset; }
    void set_rmpa_source_binding_json(const String &p_value) { rmpa_source_binding_json = p_value; }
    String get_rmpa_source_binding_json() const { return rmpa_source_binding_json; }
};

class EDF6MissionMapObjectReference3D : public Node3D {
    GDCLASS(EDF6MissionMapObjectReference3D, Node3D);

    String reference_id = "map_ref_01";
    String display_name = "Map Object Reference";
    String map_family;
    String map_instance_id;
    String map_asset_id;
    String map_role;
    String runtime_asset_name;
    String runtime_stem;
    String workspace_manifest_sha256;
    String rmpa_name = "MS_MAPREF_01";
    String rmpa_group_name = "Mission Studio Areas";
    int rmpa_metadata_count = 1;
    String shape_type = "Rectangle";
    Vector3 box_size = Vector3(1, 1, 1);
    float rectangle_angle = 0.0f;
    float diameter = 1.0f;
    float height = 1.0f;
    Vector3 bound_source_position;
    Vector3 bound_source_rotation_deg;
    Vector3 bound_source_scale = Vector3(1, 1, 1);
    String binding_source = "runtime_preview_mesh_aabb";

protected:
    static void _bind_methods();

public:
    void set_reference_id(const String &p_value) { reference_id = p_value; }
    String get_reference_id() const { return reference_id; }
    void set_display_name(const String &p_value) { display_name = p_value; }
    String get_display_name() const { return display_name; }
    void set_map_family(const String &p_value) { map_family = p_value; }
    String get_map_family() const { return map_family; }
    void set_map_instance_id(const String &p_value) { map_instance_id = p_value; }
    String get_map_instance_id() const { return map_instance_id; }
    void set_map_asset_id(const String &p_value) { map_asset_id = p_value; }
    String get_map_asset_id() const { return map_asset_id; }
    void set_map_role(const String &p_value) { map_role = p_value; }
    String get_map_role() const { return map_role; }
    void set_runtime_asset_name(const String &p_value) { runtime_asset_name = p_value; }
    String get_runtime_asset_name() const { return runtime_asset_name; }
    void set_runtime_stem(const String &p_value) { runtime_stem = p_value; }
    String get_runtime_stem() const { return runtime_stem; }
    void set_workspace_manifest_sha256(const String &p_value) { workspace_manifest_sha256 = p_value; }
    String get_workspace_manifest_sha256() const { return workspace_manifest_sha256; }
    void set_rmpa_name(const String &p_value) { rmpa_name = p_value; }
    String get_rmpa_name() const { return rmpa_name; }
    void set_rmpa_group_name(const String &p_value) { rmpa_group_name = p_value; }
    String get_rmpa_group_name() const { return rmpa_group_name; }
    void set_rmpa_metadata_count(int p_value) { rmpa_metadata_count = p_value == 0 ? 0 : 1; }
    int get_rmpa_metadata_count() const { return rmpa_metadata_count; }
    void set_shape_type(const String &p_value) { shape_type = p_value; }
    String get_shape_type() const { return shape_type; }
    void set_box_size(const Vector3 &p_value) { box_size = p_value; }
    Vector3 get_box_size() const { return box_size; }
    void set_rectangle_angle(float p_value) { rectangle_angle = p_value; }
    float get_rectangle_angle() const { return rectangle_angle; }
    void set_diameter(float p_value) { diameter = p_value; }
    float get_diameter() const { return diameter; }
    void set_height(float p_value) { height = p_value; }
    float get_height() const { return height; }
    void set_bound_source_position(const Vector3 &p_value) { bound_source_position = p_value; }
    Vector3 get_bound_source_position() const { return bound_source_position; }
    void set_bound_source_rotation_deg(const Vector3 &p_value) { bound_source_rotation_deg = p_value; }
    Vector3 get_bound_source_rotation_deg() const { return bound_source_rotation_deg; }
    void set_bound_source_scale(const Vector3 &p_value) { bound_source_scale = p_value; }
    Vector3 get_bound_source_scale() const { return bound_source_scale; }
    void set_binding_source(const String &p_value) { binding_source = p_value; }
    String get_binding_source() const { return binding_source; }
};

class EDF6MissionEntity3D : public Node3D {
    GDCLASS(EDF6MissionEntity3D, Node3D);

    String entity_id = "enemy_01";
    String entity_type = "enemy_group";
    String rmpa_name = String::utf8("敵01");
    String rmpa_group_name = "Mission Studio Spawns";
    bool rmpa_use_exact_p2_offset = false;
    Vector3 rmpa_p2_offset = Vector3(0, 0, -10);
    String resource_path = "app:/object/GiantAnt01.sgo";
    String secondary_resource_path;
    String preview_model_path;
    int count = 10;
    float radius = 20.0f;
    float hp_scale = 1.0f;
    float secondary_hp_scale = 1.0f;
    float lifetime = 30.0f;
    bool active = false;
    String area_id;
    String route_id;
    float move_speed = -1.0f;
    float spawn_delay = 0.0f;
    float route_distance = 0.0f;
    // OPT7: dedicated native periodic generator Inspector, scoped to a newly authored
    // Incoming Anchor. None means legacy actions/old project behavior is untouched.
    String generator_profile = "none";
    String generator_enemy_resource = "app:/object/GiantAnt01.sgo";
    int generator_active_slots = 5; // native count; replenishes, never a lifetime cap
    float generator_enemy_level = 1.0f;
    float generator_unit_interval = 0.5f;
    float generator_wave_interval = 30.0f;
    bool generator_encountered = true;
    // R15H1: a derived handle returned by another object (shipping anchor/pylon pattern).
    String parent_entity_ref;
    String part_group_expression = "0";
    String part_index_expression = "0";
    // R15H5: authoritative native arguments for the four corpus-defined special-spawn primitives.
    // Empty means derive a literal from the normal friendly Entity fields. Imported shipping calls
    // populate these expressions so symbols/arithmetic/case-dependent resource variables survive.
    String special_spawn_location_expression;
    String special_spawn_radius_expression;
    String special_spawn_primary_resource_expression;
    String special_spawn_primary_level_expression;
    String special_spawn_secondary_resource_expression;
    String special_spawn_count_expression;
    String special_spawn_secondary_level_expression;
    String special_spawn_active_expression;
    String special_spawn_delay_expression;
    String special_spawn_lifetime_expression;
    // R15H40: fifth CreateEnemy_Spawn argument is shipping-proven but its semantic name is not.
    // Preserve it losslessly as an explicitly opaque native argument instead of guessing.
    String special_spawn_native_arg5_expression;
    // R15H20: authoritative ASCOMMON story-NPC helper selector. Arguments reuse the
    // lossless special_spawn expression storage through product-facing aliases below.
    String story_helper = "CreateProfessor";
    // R15H20: exact native ASCOMMON global Object slot for imported/story handle references.
    String story_handle_expression = "g_professor";
    String source_binding_json;
    String rmpa_source_binding_json;

protected:
    static void _bind_methods();
    void _validate_property(PropertyInfo &p_property) const;

public:
    void set_entity_id(const String &p_value) { entity_id = p_value; }
    String get_entity_id() const { return entity_id; }
    void set_entity_type(const String &p_value) { if (entity_type != p_value) { entity_type = p_value; notify_property_list_changed(); } }
    String get_entity_type() const { return entity_type; }
    void set_rmpa_name(const String &p_value) { rmpa_name = p_value; }
    String get_rmpa_name() const { return rmpa_name; }
    void set_rmpa_group_name(const String &p_value) { rmpa_group_name = p_value; }
    String get_rmpa_group_name() const { return rmpa_group_name; }
    void set_rmpa_use_exact_p2_offset(bool p_value) { rmpa_use_exact_p2_offset = p_value; }
    bool is_rmpa_use_exact_p2_offset() const { return rmpa_use_exact_p2_offset; }
    void set_rmpa_p2_offset(const Vector3 &p_value) { rmpa_p2_offset = p_value; }
    Vector3 get_rmpa_p2_offset() const { return rmpa_p2_offset; }
    void set_resource_path(const String &p_value) {
        if (resource_path == p_value) return;
        resource_path = p_value;
#ifdef TOOLS_ENABLED
        update_gizmos();
#endif
    }
    void set_preview_model_path(const String &p_value) {
        if (preview_model_path == p_value) return;
        preview_model_path = p_value;
#ifdef TOOLS_ENABLED
        update_gizmos();
#endif
    }
    String get_preview_model_path() const { return preview_model_path; }
    String get_resource_path() const { return resource_path; }
    void set_secondary_resource_path(const String &p_value) {
        secondary_resource_path = p_value;
#ifdef TOOLS_ENABLED
        update_gizmos();
#endif
    }
    String get_secondary_resource_path() const { return secondary_resource_path; }
    void set_count(int p_value) { count = p_value; }
    int get_count() const { return count; }
    void set_radius(float p_value) { radius = p_value; }
    float get_radius() const { return radius; }
    void set_hp_scale(float p_value) { hp_scale = p_value; }
    float get_hp_scale() const { return hp_scale; }
    void set_secondary_hp_scale(float p_value) { secondary_hp_scale = p_value; }
    float get_secondary_hp_scale() const { return secondary_hp_scale; }
    void set_lifetime(float p_value) { lifetime = p_value; }
    float get_lifetime() const { return lifetime; }
    void set_active(bool p_value) { active = p_value; }
    bool is_active() const { return active; }
    void set_area_id(const String &p_value) { area_id = p_value; }
    String get_area_id() const { return area_id; }
    void set_route_id(const String &p_value) { route_id = p_value; }
    String get_route_id() const { return route_id; }
    void set_move_speed(float p_value) { move_speed = p_value; }
    float get_move_speed() const { return move_speed; }
    void set_spawn_delay(float p_value) { spawn_delay = p_value; }
    float get_spawn_delay() const { return spawn_delay; }
    void set_route_distance(float p_value) { route_distance = p_value; }
    float get_route_distance() const { return route_distance; }
    void set_generator_profile(const String &v) { const String s=v.strip_edges(); if ((s=="none" || s=="incoming_anchor") && generator_profile!=s) { generator_profile=s; notify_property_list_changed(); } }
    String get_generator_profile() const { return generator_profile; }
    void set_generator_enemy_resource(const String &v) { generator_enemy_resource=v.strip_edges(); }
    String get_generator_enemy_resource() const { return generator_enemy_resource; }
    void set_generator_active_slots(int v) { generator_active_slots=v; }
    int get_generator_active_slots() const { return generator_active_slots; }
    void set_generator_enemy_level(float v) { generator_enemy_level=v; }
    float get_generator_enemy_level() const { return generator_enemy_level; }
    void set_generator_unit_interval(float v) { generator_unit_interval=v; }
    float get_generator_unit_interval() const { return generator_unit_interval; }
    void set_generator_wave_interval(float v) { generator_wave_interval=v; }
    float get_generator_wave_interval() const { return generator_wave_interval; }
    void set_generator_encountered(bool v) { generator_encountered=v; }
    bool is_generator_encountered() const { return generator_encountered; }
    void set_parent_entity_ref(const String &p_value) { parent_entity_ref = p_value.strip_edges(); }
    String get_parent_entity_ref() const { return parent_entity_ref; }
    void set_part_group_expression(const String &p_value) { part_group_expression = p_value.strip_edges(); }
    String get_part_group_expression() const { return part_group_expression; }
    void set_part_index_expression(const String &p_value) { part_index_expression = p_value.strip_edges(); }
    String get_part_index_expression() const { return part_index_expression; }
    void set_special_spawn_location_expression(const String &p_value) { special_spawn_location_expression = p_value.strip_edges(); }
    String get_special_spawn_location_expression() const { return special_spawn_location_expression; }
    void set_special_spawn_radius_expression(const String &p_value) { special_spawn_radius_expression = p_value.strip_edges(); }
    String get_special_spawn_radius_expression() const { return special_spawn_radius_expression; }
    void set_special_spawn_primary_resource_expression(const String &p_value) { special_spawn_primary_resource_expression = p_value.strip_edges(); }
    String get_special_spawn_primary_resource_expression() const { return special_spawn_primary_resource_expression; }
    void set_special_spawn_primary_level_expression(const String &p_value) { special_spawn_primary_level_expression = p_value.strip_edges(); }
    String get_special_spawn_primary_level_expression() const { return special_spawn_primary_level_expression; }
    void set_special_spawn_secondary_resource_expression(const String &p_value) { special_spawn_secondary_resource_expression = p_value.strip_edges(); }
    String get_special_spawn_secondary_resource_expression() const { return special_spawn_secondary_resource_expression; }
    void set_special_spawn_count_expression(const String &p_value) { special_spawn_count_expression = p_value.strip_edges(); }
    String get_special_spawn_count_expression() const { return special_spawn_count_expression; }
    void set_special_spawn_secondary_level_expression(const String &p_value) { special_spawn_secondary_level_expression = p_value.strip_edges(); }
    String get_special_spawn_secondary_level_expression() const { return special_spawn_secondary_level_expression; }
    void set_special_spawn_active_expression(const String &p_value) { special_spawn_active_expression = p_value.strip_edges(); }
    String get_special_spawn_active_expression() const { return special_spawn_active_expression; }
    void set_special_spawn_delay_expression(const String &p_value) { special_spawn_delay_expression = p_value.strip_edges(); }
    String get_special_spawn_delay_expression() const { return special_spawn_delay_expression; }
    void set_special_spawn_lifetime_expression(const String &p_value) { special_spawn_lifetime_expression = p_value.strip_edges(); }
    String get_special_spawn_lifetime_expression() const { return special_spawn_lifetime_expression; }
    void set_special_spawn_native_arg5_expression(const String &p_value) { special_spawn_native_arg5_expression = p_value.strip_edges(); }
    String get_special_spawn_native_arg5_expression() const { return special_spawn_native_arg5_expression; }
    void set_story_helper(const String &p_value) { story_helper = p_value.strip_edges(); }
    String get_story_helper() const { return story_helper; }
    void set_story_handle_expression(const String &p_value) { story_handle_expression = p_value.strip_edges(); }
    String get_story_handle_expression() const { return story_handle_expression; }
    void set_story_point_expression(const String &p_value) { special_spawn_location_expression = p_value.strip_edges(); }
    String get_story_point_expression() const { return special_spawn_location_expression; }
    void set_story_point2_expression(const String &p_value) { special_spawn_primary_resource_expression = p_value.strip_edges(); }
    String get_story_point2_expression() const { return special_spawn_primary_resource_expression; }
    void set_story_point3_expression(const String &p_value) { special_spawn_secondary_resource_expression = p_value.strip_edges(); }
    String get_story_point3_expression() const { return special_spawn_secondary_resource_expression; }
    void set_story_radius_expression(const String &p_value) { special_spawn_radius_expression = p_value.strip_edges(); }
    String get_story_radius_expression() const { return special_spawn_radius_expression; }
    void set_story_leader_resource_expression(const String &p_value) { special_spawn_primary_resource_expression = p_value.strip_edges(); }
    String get_story_leader_resource_expression() const { return special_spawn_primary_resource_expression; }
    void set_story_member_resource_expression(const String &p_value) { special_spawn_secondary_resource_expression = p_value.strip_edges(); }
    String get_story_member_resource_expression() const { return special_spawn_secondary_resource_expression; }
    void set_story_member_count_expression(const String &p_value) { special_spawn_count_expression = p_value.strip_edges(); }
    String get_story_member_count_expression() const { return special_spawn_count_expression; }
    void set_story_level_expression(const String &p_value) { special_spawn_primary_level_expression = p_value.strip_edges(); }
    String get_story_level_expression() const { return special_spawn_primary_level_expression; }
    void set_story_auto_follow_expression(const String &p_value) { special_spawn_active_expression = p_value.strip_edges(); }
    String get_story_auto_follow_expression() const { return special_spawn_active_expression; }
    // R15H7 transporter aliases reuse the H5 lossless expression storage while exposing
    // product-facing names in the Inspector.
    void set_transporter_start_expression(const String &p_value) { special_spawn_location_expression = p_value.strip_edges(); }
    String get_transporter_start_expression() const { return special_spawn_location_expression; }
    void set_transporter_drop_expression(const String &p_value) { special_spawn_radius_expression = p_value.strip_edges(); }
    String get_transporter_drop_expression() const { return special_spawn_radius_expression; }
    void set_transporter_resource_expression(const String &p_value) { special_spawn_primary_resource_expression = p_value.strip_edges(); }
    String get_transporter_resource_expression() const { return special_spawn_primary_resource_expression; }
    void set_transporter_aux_expression(const String &p_value) { special_spawn_secondary_resource_expression = p_value.strip_edges(); }
    String get_transporter_aux_expression() const { return special_spawn_secondary_resource_expression; }
    void set_transporter_payload_expression(const String &p_value) { special_spawn_count_expression = p_value.strip_edges(); }
    String get_transporter_payload_expression() const { return special_spawn_count_expression; }
    void set_transporter_level_expression(const String &p_value) { special_spawn_primary_level_expression = p_value.strip_edges(); }
    String get_transporter_level_expression() const { return special_spawn_primary_level_expression; }
    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
    void set_rmpa_source_binding_json(const String &p_value) { rmpa_source_binding_json = p_value; }
    String get_rmpa_source_binding_json() const { return rmpa_source_binding_json; }
};

class EDF6MissionEvent : public Node {
    GDCLASS(EDF6MissionEvent, Node);

    String event_id = "event_01";
    String display_name = "Event 01";
    String event_type = "sync";
    String check_mode = "and";
    // R36R38 / R37 source-counter parity: one target event state can be
    // invoked more than once as it is re-registered.  once = first invocation
    // only, repeat = every invocation, nth = exactly invocation_threshold.
    String invocation_mode = "once";
    int invocation_threshold = 1;
    PackedStringArray next_event_ids;
    Vector2 editor_graph_position;
    String function_return_type = "void";
    String function_parameters;
    String source_binding_json;

protected:
    static void _bind_methods();

public:
    void set_event_id(const String &p_value) { event_id = p_value; }
    String get_event_id() const { return event_id; }
    void set_display_name(const String &p_value) { display_name = p_value; }
    String get_display_name() const { return display_name; }
    void set_event_type(const String &p_value) { event_type = p_value; }
    String get_event_type() const { return event_type; }
    void set_check_mode(const String &p_value) { check_mode = p_value; }
    String get_check_mode() const { return check_mode; }
    void set_invocation_mode(const String &p_value) { const String v = p_value.strip_edges(); if (v == "once" || v == "repeat" || v == "nth") invocation_mode = v; }
    String get_invocation_mode() const { return invocation_mode; }
    void set_invocation_threshold(int p_value) { invocation_threshold = p_value < 1 ? 1 : p_value; }
    int get_invocation_threshold() const { return invocation_threshold; }
    void set_next_event_ids(const PackedStringArray &p_value) { next_event_ids = p_value; }
    PackedStringArray get_next_event_ids() const { return next_event_ids; }
    void set_editor_graph_position(const Vector2 &p_value) { editor_graph_position = p_value; }
    Vector2 get_editor_graph_position() const { return editor_graph_position; }
    void set_function_return_type(const String &p_value) { function_return_type = p_value.strip_edges(); }
    String get_function_return_type() const { return function_return_type; }
    void set_function_parameters(const String &p_value) { function_parameters = p_value.strip_edges(); }
    String get_function_parameters() const { return function_parameters; }
    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
};

class EDF6MissionEventRegistration : public Node {
    GDCLASS(EDF6MissionEventRegistration, Node);

    String registration_id = "registration_01";
    String target_event_id;
    String check_mode = "and";
    float delay_seconds = 0.0f;
    String source_binding_json;

protected:
    static void _bind_methods();

public:
    void set_registration_id(const String &p_value) { registration_id = p_value; }
    String get_registration_id() const { return registration_id; }
    void set_target_event_id(const String &p_value) { target_event_id = p_value; }
    String get_target_event_id() const { return target_event_id; }
    void set_check_mode(const String &p_value) { const String v = p_value.strip_edges(); if (v == "and" || v == "or") check_mode = v; }
    String get_check_mode() const { return check_mode; }
    void set_delay_seconds(float p_value) { delay_seconds = p_value; }
    float get_delay_seconds() const { return delay_seconds; }
    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
};

class EDF6MissionFactor : public Node {
    GDCLASS(EDF6MissionFactor, Node);

    String factor_type = "all_enemy_destroyed";
    float seconds = 0.0f;
    float number_value = 0.0f;
    int timer_id = 0;
    String target_ref;
    String area_ref;
    int team = 1;
    int count = 0;
    String flag_name;
    int generator_index = 0; // legacy storage only; R15H1 uses expression fields below.
    String generator_slot_expression = "0";
    String generator_count_expression = "0";
    String group_ref;
    String group_count_expression = "0";
    String group_value_expression = "0";
    int difficulty = 1;
    bool condition_value = true;
    String secondary_target_ref;
    // R15H13: lossless shipping expressions for Factor_ObjectPartsCount.
    String parts_filter_expression = "0";
    String parts_count_expression = "0";
    // player_area_in only: the event also runs when every enemy is dead, so a
    // player who never walks into the area is not left without anything to do.
    // Off for a factor that does not store it: saved and opened game missions
    // keep their behavior. The editor turns it on for each new area factor.
    bool also_when_enemies_dead = false;
    String source_binding_json;

protected:
    static void _bind_methods();
    void _validate_property(PropertyInfo &p_property) const;

public:
    void set_factor_type(const String &p_value);
    void set_also_when_enemies_dead(bool p_value) { also_when_enemies_dead = p_value; }
    bool get_also_when_enemies_dead() const { return also_when_enemies_dead; }
    String get_factor_type() const { return factor_type; }
    void set_seconds(float p_value) { seconds = p_value; }
    float get_seconds() const { return seconds; }
    void set_number_value(float p_value) { number_value = p_value; }
    float get_number_value() const { return number_value; }
    void set_timer_id(int p_value) { timer_id = p_value; }
    int get_timer_id() const { return timer_id; }
    void set_target_ref(const String &p_value) { target_ref = p_value; }
    String get_target_ref() const { return target_ref; }
    void set_area_ref(const String &p_value) { area_ref = p_value; }
    String get_area_ref() const { return area_ref; }
    // R15H8: RMPA point-name alias. Kept in area_ref storage to avoid a duplicate IR field.
    void set_point_ref(const String &p_value) { area_ref = p_value; }
    String get_point_ref() const { return area_ref; }
    void set_team(int p_value) { team = p_value; }
    int get_team() const { return team; }
    void set_count(int p_value) { count = p_value; }
    int get_count() const { return count; }
    void set_flag_name(const String &p_value) { flag_name = p_value; }
    String get_flag_name() const { return flag_name; }
    void set_generator_index(int p_value) { generator_index = p_value < 0 ? 0 : p_value; }
    int get_generator_index() const { return generator_index; }
    void set_generator_slot_expression(const String &p_value) { generator_slot_expression = p_value.strip_edges(); }
    String get_generator_slot_expression() const { return generator_slot_expression; }
    void set_generator_count_expression(const String &p_value) { generator_count_expression = p_value.strip_edges(); }
    String get_generator_count_expression() const { return generator_count_expression; }
    void set_group_ref(const String &p_value) { group_ref = p_value.strip_edges(); }
    String get_group_ref() const { return group_ref; }
    void set_group_count_expression(const String &p_value) { group_count_expression = p_value.strip_edges(); }
    String get_group_count_expression() const { return group_count_expression; }
    void set_group_value_expression(const String &p_value) { group_value_expression = p_value.strip_edges(); }
    String get_group_value_expression() const { return group_value_expression; }
    void set_difficulty(int p_value) { difficulty = p_value < 0 ? 0 : (p_value > 4 ? 4 : p_value); }
    int get_difficulty() const { return difficulty; }
    void set_condition_value(bool p_value) { condition_value = p_value; }
    bool get_condition_value() const { return condition_value; }
    void set_secondary_target_ref(const String &p_value) { secondary_target_ref = p_value; }
    String get_secondary_target_ref() const { return secondary_target_ref; }
    // R15H9 bounded resurrection target: entity_id or entity_id.Follower(index_expr).
    void set_resurrection_target_expression(const String &p_value) { secondary_target_ref = p_value.strip_edges(); }
    String get_resurrection_target_expression() const { return secondary_target_ref; }
    void set_parts_filter_expression(const String &p_value) { parts_filter_expression = p_value.strip_edges(); }
    String get_parts_filter_expression() const { return parts_filter_expression; }
    void set_parts_count_expression(const String &p_value) { parts_count_expression = p_value.strip_edges(); }
    String get_parts_count_expression() const { return parts_count_expression; }
    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
};

class EDF6MissionAction : public Node {
    GDCLASS(EDF6MissionAction, Node);

    String action_type = "spawn_entity";
    String target_ref;
    String entity_ref;
    String route_ref;
    String flag_name;
    String text_value;
    String text_value2;
    float number_value = 0.0f;
    float number_value2 = 0.0f;
    int int_value = 0;
    int int_value2 = 0;
    Vector3 vector_value;
    int team = 1;
    bool bool_value = false;
    int generator_index = 0; // legacy storage only
    String generator_call_style = "receiver";
    String generator_slot_expression = "0";
    String generator_resource_path = "app:/object/GiantAnt01.sgo";
    int generator_count = 10; // legacy storage only
    float generator_level = 1.0f; // legacy storage only
    float generator_unit_interval = 0.5f; // legacy storage only
    float generator_wave_interval = 30.0f; // legacy storage only
    String generator_count_expression = "10";
    String generator_level_expression = "1";
    String generator_unit_interval_expression = "0.5";
    String generator_wave_interval_expression = "30";
    bool generator_encountered = false;
    // R15H36: exact global InstantGenerateEnemy_Area / AreaEX family.
    String generator_area_function = "InstantGenerateEnemy_Area";
    String generator_area_ref;
    String generator_area_ex_resource_path;
    String generator_area_ex_arg8_text;
    String generator_area_ex_arg9_expression = "0";
    String generator_area_ex_arg10_text;
    String object_group_ref;
    String object_group_mode = "append";
    String object_group_begin_expression;
    float ai_route_lag_distance = 1.0f; // legacy numeric mirror
    float ai_route_lag_min_speed = 1.0f; // legacy numeric mirror
    float ai_route_lead_distance = 10.0f; // legacy numeric mirror
    float ai_route_lead_max_speed = 4.0f; // legacy numeric mirror
    // R15H4 exact shipping navigation family. SetAiRouteNavigate uses scalar
    // expressions such as Friend_Distance+30 / MaxSpeed_Distance, so the
    // expression strings are authoritative and the floats remain compatibility mirrors.
    String ai_route_lag_distance_expression = "1";
    String ai_route_lag_min_speed_expression = "1";
    String ai_route_lead_distance_expression = "10";
    String ai_route_lead_max_speed_expression = "4";
    String navigation_ai_call_style = "receiver"; // receiver, global
    String navigation_ai_enabled_expression = "true";
    // R15H21 shared object references. Player getters are first-class, not raw snippets.
    String primary_object_ref_mode = "entity"; // entity, player_object, player_object_id
    int primary_player_index = 0;
    String secondary_object_ref_mode = "entity";
    int secondary_player_index = 0;
    String map_object_group_name;
    String map_object_target_mode = "map_reference"; // map_reference, native_shape
    String map_object_destroy_flags = "0";

    // R15H3 corpus-proven vehicle combat/tactics semantics. Preserve whether
    // shipping source used receiver methods or the legacy/global helper API,
    // and do not collapse helper bool parameters such as is_attack/is_tactics.
    String vehicle_ai_call_style = "receiver"; // receiver, global
    String vehicle_ai_enabled_expression = "true";

    // R15H14: preserve common shipping native call forms instead of normalizing imports.
    String object_state_call_style = "global"; // global SetObject* or receiver Set*
    String object_action_call_style = "receiver"; // ObjectAction(obj,id) or obj.Action(id)
    String mission_clear_function = "MissionClear_EDF5"; // MissionClear, MissionClear_EDF5, MissionClear_MissionPack2, MissionClear_Kaihen, MissionClear_TimeMachine, FinalMissionClear
    String mission_escape_clear_function = "MissionEscapeClear_EDF5"; // MissionEscapeClear or MissionEscapeClear_EDF5

    // R15H15: route-guide handle lifecycle + player movement limiter.
    String route_guide_result_ref;
    String route_guide_area_ref;
    String route_guide_distance_expression = "10";
    // R15H39: route-guide EX and event-object native forms.
    String route_guide_join_start_expression = "15";
    String route_guide_join_near_expression = "7";
    String route_guide_iteration_expression = "5000";
    String route_guide_straight_expression = "false";
    String event_object_point_ref;
    String event_object_resource_path = "app:/object/GiantAnt01B.sgo";
    String player_move_speed_expression = "1.5";

    // R15H28: first-class UI handle lifecycle/fade controls.
    String ui_result_ref;
    String ui_handle_ref;
    String ui_create_function = "CreateUi"; // CreateUi, CreateUI, or CreateUI_File
    String ui_name = "ui_fade_screen_simple";
    String ui_fade_mode_expression = "FADE_CONTROL_IN_TO_OUT";
    String ui_fade_duration_expression = "1.0";
    // R15H38: exact UI native-form + StoryMessageWindow presentation semantics.
    String ui_call_style = "global"; // global helper or receiver method
    String story_window_result_ref;
    String story_window_handle_ref;
    String story_window_function = "WhiteOutMessage";
    String story_window_seconds_expression = "2";
    String story_window_vertical_expression = "25";
    bool story_window_direct = false;
    String story_window_text_key;
    String story_window_text_duration_expression = "3";

    // R15H29: evidence-gated special native call. Function/style/arity are compiler-whitelisted;
    // arguments remain exact editable source expressions, never guessed semantic labels.
    String special_native_function;
    String special_native_call_style = "receiver";
    int special_native_arg_count = 0;
    String special_native_arg1_expression, special_native_arg2_expression, special_native_arg3_expression, special_native_arg4_expression;
    String special_native_arg5_expression, special_native_arg6_expression, special_native_arg7_expression, special_native_arg8_expression;

    // R15H17 corpus-proven native Speak wrappers. Keep these distinct from
    // RadioVoice/Talk transactions: shipping uses stable dedicated APIs.
    String speak_target_expression;
    String speak_voice_key;
    String speak_mode_expression = "SPK_DEFAULT";
    String speak_delay_expression = "0.0";

    // R15H18 scheduler-owned event control. User-facing semantics are an edge
    // from the owning Event to a target Event with break/pass mode. The native
    // state expression is storage-only for Imported Lossless source patching.
    String event_control_state_expression;

    void _refresh_event_control_state_expression() {
        const String ref = target_ref.strip_edges();
        const String mode = text_value == "pass" ? "pass" : "break";
        if (ref.begins_with("event_") && ref.length() > 6) {
            event_control_state_expression = "::__" + ref.substr(6) + "_data.m_is_" + mode;
        }
    }

    // R15H10 corpus-proven airstrike semantics. Dedicated fields avoid overloading
    // generator state and preserve shipping scalar expressions losslessly.
    String airstrike_function = "AirStrike2"; // AirStrike2 or AirStrike; point uses PointAirStrike
    String airstrike_target_expression;
    String airstrike_point_ref;
    String airstrike_radius_expression = "30";
    String airstrike_resource_path;
    String airstrike_level_or_angle_expression = "1";
    String airstrike_count_expression = "1";
    String airstrike_interval_expression = "0.1";

    // R15H11 native weather. Parameter meanings are intentionally not guessed;
    // shipping evidence proves function identity/arity and expression preservation.
    String weather_function = "SceneEffect_Rain";
    String weather_arg1_expression = "0.45";
    String weather_arg2_expression = "0.9";
    String weather_arg3_expression = "1";
    String weather_arg4_expression = "4000";
    String weather_arg5_expression = "4";
    String weather_arg6_expression = "1.0";

    // R15H12 area/persistent camera controls. Native typo is preserved only at lowering.
    String camera_area_ref;
    String camera_duration_expression = "5.0";
    String camera_object_expression;
    String camera_arg2_expression = "0";
    String camera_arg3_expression = "1";
    String camera_arg4_expression = "1";
    String camera_arg5_expression = "5";
    String camera_type_expression = "PLAYER_CAMERA_MIDDLE";

    // R15H2 direct conditional-branch semantics. Shipping corpus conditions in
    // the difficulty/online/retry family use at most two boolean terms.
    String statement_id;
    String condition_join = "and";
    String condition_term1_source = "difficulty"; // difficulty, online, retry, expression
    String condition_term1_lhs_expression;
    String condition_term1_operator = ">=";
    String condition_term1_value = "MISSION_DIFFICULTY_HARDEST";
    String condition_term2_source = "none"; // none, difficulty, online, retry, expression
    String condition_term2_lhs_expression;
    String condition_term2_operator = "==";
    String condition_term2_value;
    String switch_expression = "GetDifficulty()";
    String case_expression = "MISSION_DIFFICULTY_HARD";
    bool case_fallthrough = false;
    String assignment_declaration_type;
    String assignment_target;
    String assignment_operator = "=";
    String assignment_expression;
    String for_init_expression;
    String for_step_expression;
    // R15H50: exact recurring native controller authoring.
    String controller_state_id;
    String controller_spawn_point;
    String controller_respawn_point;
    String controller_speed_expression = "1";
    String controller_create_interval_expression = "0";
    String controller_delete_interval_expression = "7*90";
    String controller_enable_variable;
    String source_binding_json;

protected:
    static void _bind_methods();

public:
    void set_action_type(const String &p_value) { action_type = p_value; if (action_type == "event_control") { if (text_value != "break" && text_value != "pass") text_value = "break"; _refresh_event_control_state_expression(); } if (action_type == "player_cancel_subweapon") { primary_object_ref_mode="player_object"; primary_player_index=0; target_ref="GetPlayerObject(0)"; } }
    String get_action_type() const { return action_type; }
    void set_target_ref(const String &p_value) { target_ref = p_value; if (action_type == "event_control") _refresh_event_control_state_expression(); }
    String get_target_ref() const { return target_ref; }
    void set_entity_ref(const String &p_value) { entity_ref = p_value; }
    String get_entity_ref() const { return entity_ref; }
    void set_route_ref(const String &p_value) { route_ref = p_value; }
    String get_route_ref() const { return route_ref; }
    void set_flag_name(const String &p_value) { flag_name = p_value; }
    String get_flag_name() const { return flag_name; }
    void set_text_value(const String &p_value) { text_value = p_value; if (action_type == "event_control") { if (text_value != "break" && text_value != "pass") text_value = "break"; _refresh_event_control_state_expression(); } }
    String get_text_value() const { return text_value; }
    void set_text_value2(const String &p_value) { text_value2 = p_value; }
    String get_text_value2() const { return text_value2; }
    void set_number_value(float p_value) { number_value = p_value; }
    float get_number_value() const { return number_value; }
    void set_number_value2(float p_value) { number_value2 = p_value; }
    float get_number_value2() const { return number_value2; }
    void set_int_value(int p_value) { int_value = p_value; }
    int get_int_value() const { return int_value; }
    void set_int_value2(int p_value) { int_value2 = p_value; }
    int get_int_value2() const { return int_value2; }
    void set_vector_value(const Vector3 &p_value) { vector_value = p_value; }
    Vector3 get_vector_value() const { return vector_value; }
    void set_team(int p_value) { team = p_value; }
    int get_team() const { return team; }
    void set_bool_value(bool p_value) { bool_value = p_value; }
    bool get_bool_value() const { return bool_value; }
    void set_generator_index(int p_value) { generator_index = p_value < 0 ? 0 : p_value; }
    int get_generator_index() const { return generator_index; }
    void set_generator_call_style(const String &p_value) { const String v = p_value.strip_edges(); if (v == "receiver" || v == "global") generator_call_style = v; }
    String get_generator_call_style() const { return generator_call_style; }
    void set_generator_slot_expression(const String &p_value) { generator_slot_expression = p_value.strip_edges(); }
    String get_generator_slot_expression() const { return generator_slot_expression; }
    void set_generator_resource_path(const String &p_value) { generator_resource_path = p_value; }
    String get_generator_resource_path() const { return generator_resource_path; }
    void set_generator_count(int p_value) { generator_count = p_value; }
    int get_generator_count() const { return generator_count; }
    void set_generator_level(float p_value) { generator_level = p_value; }
    float get_generator_level() const { return generator_level; }
    void set_generator_unit_interval(float p_value) { generator_unit_interval = p_value; }
    float get_generator_unit_interval() const { return generator_unit_interval; }
    void set_generator_wave_interval(float p_value) { generator_wave_interval = p_value; }
    float get_generator_wave_interval() const { return generator_wave_interval; }
    void set_generator_count_expression(const String &p_value) { generator_count_expression = p_value.strip_edges(); }
    String get_generator_count_expression() const { return generator_count_expression; }
    void set_generator_level_expression(const String &p_value) { generator_level_expression = p_value.strip_edges(); }
    String get_generator_level_expression() const { return generator_level_expression; }
    void set_generator_unit_interval_expression(const String &p_value) { generator_unit_interval_expression = p_value.strip_edges(); }
    String get_generator_unit_interval_expression() const { return generator_unit_interval_expression; }
    void set_generator_wave_interval_expression(const String &p_value) { generator_wave_interval_expression = p_value.strip_edges(); }
    String get_generator_wave_interval_expression() const { return generator_wave_interval_expression; }
    void set_generator_encountered(bool p_value) { generator_encountered = p_value; }
    bool is_generator_encountered() const { return generator_encountered; }
    void set_generator_area_function(const String &p_value) { const String v=p_value.strip_edges(); if(v=="InstantGenerateEnemy_Area" || v=="InstantGenerateEnemy_AreaEX") generator_area_function=v; }
    String get_generator_area_function() const { return generator_area_function; }
    void set_generator_area_ref(const String &p_value) { generator_area_ref=p_value; }
    String get_generator_area_ref() const { return generator_area_ref; }
    void set_generator_area_ex_resource_path(const String &p_value) { generator_area_ex_resource_path=p_value; }
    String get_generator_area_ex_resource_path() const { return generator_area_ex_resource_path; }
    void set_generator_area_ex_arg8_text(const String &p_value) { generator_area_ex_arg8_text=p_value; }
    String get_generator_area_ex_arg8_text() const { return generator_area_ex_arg8_text; }
    void set_generator_area_ex_arg9_expression(const String &p_value) { generator_area_ex_arg9_expression=p_value.strip_edges(); }
    String get_generator_area_ex_arg9_expression() const { return generator_area_ex_arg9_expression; }
    void set_generator_area_ex_arg10_text(const String &p_value) { generator_area_ex_arg10_text=p_value; }
    String get_generator_area_ex_arg10_text() const { return generator_area_ex_arg10_text; }
    void set_object_group_ref(const String &p_value) { object_group_ref = p_value; }
    String get_object_group_ref() const { return object_group_ref; }
    void set_object_group_mode(const String &p_value) { const String v = p_value.strip_edges(); object_group_mode = v == "replace" ? String("replace") : String("append"); }
    String get_object_group_mode() const { return object_group_mode; }
    void set_object_group_begin_expression(const String &p_value) { object_group_begin_expression = p_value.strip_edges(); }
    String get_object_group_begin_expression() const { return object_group_begin_expression; }
    void set_ai_route_lag_distance(float p_value) { ai_route_lag_distance = p_value; }
    float get_ai_route_lag_distance() const { return ai_route_lag_distance; }
    void set_ai_route_lag_min_speed(float p_value) { ai_route_lag_min_speed = p_value; }
    float get_ai_route_lag_min_speed() const { return ai_route_lag_min_speed; }
    void set_ai_route_lead_distance(float p_value) { ai_route_lead_distance = p_value; }
    float get_ai_route_lead_distance() const { return ai_route_lead_distance; }
    void set_ai_route_lead_max_speed(float p_value) { ai_route_lead_max_speed = p_value; }
    float get_ai_route_lead_max_speed() const { return ai_route_lead_max_speed; }
    void set_ai_route_lag_distance_expression(const String &p_value) { ai_route_lag_distance_expression = p_value.strip_edges(); }
    String get_ai_route_lag_distance_expression() const { return ai_route_lag_distance_expression; }
    void set_ai_route_lag_min_speed_expression(const String &p_value) { ai_route_lag_min_speed_expression = p_value.strip_edges(); }
    String get_ai_route_lag_min_speed_expression() const { return ai_route_lag_min_speed_expression; }
    void set_ai_route_lead_distance_expression(const String &p_value) { ai_route_lead_distance_expression = p_value.strip_edges(); }
    String get_ai_route_lead_distance_expression() const { return ai_route_lead_distance_expression; }
    void set_ai_route_lead_max_speed_expression(const String &p_value) { ai_route_lead_max_speed_expression = p_value.strip_edges(); }
    String get_ai_route_lead_max_speed_expression() const { return ai_route_lead_max_speed_expression; }
    void set_navigation_ai_call_style(const String &p_value) { const String v = p_value.strip_edges(); if (v == "receiver" || v == "global") navigation_ai_call_style = v; }
    String get_navigation_ai_call_style() const { return navigation_ai_call_style; }
    void set_navigation_ai_enabled_expression(const String &p_value) { navigation_ai_enabled_expression = p_value.strip_edges(); }
    String get_navigation_ai_enabled_expression() const { return navigation_ai_enabled_expression; }
    void set_primary_object_ref_mode(const String &p_value) {
        const String v=p_value.strip_edges(); if (v!="entity" && v!="player_object" && v!="player_object_id") return; primary_object_ref_mode=v;
        if (v=="player_object") target_ref="GetPlayerObject("+String::num_int64(primary_player_index)+")";
        else if (v=="player_object_id") target_ref="GetPlayerObjectID("+String::num_int64(primary_player_index)+")";
        if (action_type=="airstrike_object" && v!="entity") airstrike_target_expression=target_ref;
    }
    String get_primary_object_ref_mode() const { return primary_object_ref_mode; }
    void set_primary_player_index(int p_value) { primary_player_index=p_value<0?0:p_value; if (primary_object_ref_mode=="player_object") target_ref="GetPlayerObject("+String::num_int64(primary_player_index)+")"; else if (primary_object_ref_mode=="player_object_id") target_ref="GetPlayerObjectID("+String::num_int64(primary_player_index)+")"; if (action_type=="airstrike_object" && primary_object_ref_mode!="entity") airstrike_target_expression=target_ref; }
    int get_primary_player_index() const { return primary_player_index; }
    void set_secondary_object_ref_mode(const String &p_value) { const String v=p_value.strip_edges(); if (v!="entity" && v!="player_object" && v!="player_object_id") return; secondary_object_ref_mode=v; if (v=="player_object") entity_ref="GetPlayerObject("+String::num_int64(secondary_player_index)+")"; else if (v=="player_object_id") entity_ref="GetPlayerObjectID("+String::num_int64(secondary_player_index)+")"; }
    String get_secondary_object_ref_mode() const { return secondary_object_ref_mode; }
    void set_secondary_player_index(int p_value) { secondary_player_index=p_value<0?0:p_value; if (secondary_object_ref_mode=="player_object") entity_ref="GetPlayerObject("+String::num_int64(secondary_player_index)+")"; else if (secondary_object_ref_mode=="player_object_id") entity_ref="GetPlayerObjectID("+String::num_int64(secondary_player_index)+")"; }
    int get_secondary_player_index() const { return secondary_player_index; }
    void set_map_object_group_name(const String &p_value) { map_object_group_name = p_value; }
    String get_map_object_group_name() const { return map_object_group_name; }
    void set_map_object_target_mode(const String &p_value) { const String v=p_value.strip_edges(); if(v=="map_reference" || v=="native_shape") map_object_target_mode=v; }
    String get_map_object_target_mode() const { return map_object_target_mode; }
    void set_map_object_shape_name(const String &p_value) { target_ref=p_value; map_object_target_mode="native_shape"; }
    String get_map_object_shape_name() const { return target_ref; }
    void set_map_object_destroy_flags(const String &p_value) { map_object_destroy_flags = p_value.strip_edges(); }
    String get_map_object_destroy_flags() const { return map_object_destroy_flags; }
    void set_vehicle_ai_call_style(const String &p_value) { const String v = p_value.strip_edges(); if (v == "receiver" || v == "global") vehicle_ai_call_style = v; }
    String get_vehicle_ai_call_style() const { return vehicle_ai_call_style; }
    void set_vehicle_ai_enabled_expression(const String &p_value) { vehicle_ai_enabled_expression = p_value.strip_edges(); }
    String get_vehicle_ai_enabled_expression() const { return vehicle_ai_enabled_expression; }
    void set_object_state_call_style(const String &p_value) { const String v=p_value.strip_edges(); if (v=="receiver" || v=="global") object_state_call_style=v; }
    String get_object_state_call_style() const { return object_state_call_style; }
    void set_object_action_call_style(const String &p_value) { const String v=p_value.strip_edges(); if (v=="receiver" || v=="global") object_action_call_style=v; }
    String get_object_action_call_style() const { return object_action_call_style; }
    void set_mission_clear_function(const String &p_value) { const String v=p_value.strip_edges(); if (v=="MissionClear" || v=="MissionClear_EDF5" || v=="MissionClear_MissionPack2" || v=="MissionClear_Kaihen" || v=="MissionClear_TimeMachine" || v=="FinalMissionClear") mission_clear_function=v; }
    String get_mission_clear_function() const { return mission_clear_function; }
    void set_mission_escape_clear_function(const String &p_value) { const String v=p_value.strip_edges(); if (v=="MissionEscapeClear" || v=="MissionEscapeClear_EDF5") mission_escape_clear_function=v; }
    String get_mission_escape_clear_function() const { return mission_escape_clear_function; }
    void set_route_guide_result_ref(const String &v) { route_guide_result_ref=v.strip_edges(); } String get_route_guide_result_ref() const { return route_guide_result_ref; }
    void set_route_guide_area_ref(const String &v) { route_guide_area_ref=v; } String get_route_guide_area_ref() const { return route_guide_area_ref; }
    void set_route_guide_distance_expression(const String &v) { route_guide_distance_expression=v.strip_edges(); } String get_route_guide_distance_expression() const { return route_guide_distance_expression; }
    void set_route_guide_join_start_expression(const String &v) { route_guide_join_start_expression=v.strip_edges(); } String get_route_guide_join_start_expression() const { return route_guide_join_start_expression; }
    void set_route_guide_join_near_expression(const String &v) { route_guide_join_near_expression=v.strip_edges(); } String get_route_guide_join_near_expression() const { return route_guide_join_near_expression; }
    void set_route_guide_iteration_expression(const String &v) { route_guide_iteration_expression=v.strip_edges(); } String get_route_guide_iteration_expression() const { return route_guide_iteration_expression; }
    void set_route_guide_straight_expression(const String &v) { route_guide_straight_expression=v.strip_edges(); } String get_route_guide_straight_expression() const { return route_guide_straight_expression; }
    void set_event_object_point_ref(const String &v) { event_object_point_ref=v; } String get_event_object_point_ref() const { return event_object_point_ref; }
    void set_event_object_resource_path(const String &v) { event_object_resource_path=v; } String get_event_object_resource_path() const { return event_object_resource_path; }
    void set_player_move_speed_expression(const String &v) { player_move_speed_expression=v.strip_edges(); } String get_player_move_speed_expression() const { return player_move_speed_expression; }
    void set_ui_result_ref(const String &v) { ui_result_ref=v.strip_edges(); } String get_ui_result_ref() const { return ui_result_ref; }
    void set_ui_handle_ref(const String &v) { ui_handle_ref=v.strip_edges(); } String get_ui_handle_ref() const { return ui_handle_ref; }
    void set_ui_create_function(const String &v) { const String s=v.strip_edges(); if(s=="CreateUi"||s=="CreateUI"||s=="CreateUI_File") ui_create_function=s; } String get_ui_create_function() const { return ui_create_function; }
    void set_ui_name(const String &v) { ui_name=v; } String get_ui_name() const { return ui_name; }
    void set_ui_fade_mode_expression(const String &v) { ui_fade_mode_expression=v.strip_edges(); } String get_ui_fade_mode_expression() const { return ui_fade_mode_expression; }
    void set_ui_fade_duration_expression(const String &v) { ui_fade_duration_expression=v.strip_edges(); } String get_ui_fade_duration_expression() const { return ui_fade_duration_expression; }
    void set_ui_call_style(const String &v) { const String x=v.strip_edges(); if(x=="global"||x=="receiver") ui_call_style=x; } String get_ui_call_style() const { return ui_call_style; }
    void set_story_window_result_ref(const String &v) { story_window_result_ref=v.strip_edges(); } String get_story_window_result_ref() const { return story_window_result_ref; }
    void set_story_window_handle_ref(const String &v) { story_window_handle_ref=v.strip_edges(); } String get_story_window_handle_ref() const { return story_window_handle_ref; }
    void set_story_window_function(const String &v) { const String x=v.strip_edges(); if(x=="WhiteOutMessage"||x=="BlackOutMessage") story_window_function=x; } String get_story_window_function() const { return story_window_function; }
    void set_story_window_seconds_expression(const String &v) { story_window_seconds_expression=v.strip_edges(); } String get_story_window_seconds_expression() const { return story_window_seconds_expression; }
    void set_story_window_vertical_expression(const String &v) { story_window_vertical_expression=v.strip_edges(); } String get_story_window_vertical_expression() const { return story_window_vertical_expression; }
    void set_story_window_direct(bool v) { story_window_direct = v; }
    bool get_story_window_direct() const { return story_window_direct; }
    void set_story_window_text_key(const String &v) { story_window_text_key=v; } String get_story_window_text_key() const { return story_window_text_key; }
    void set_story_window_text_duration_expression(const String &v) { story_window_text_duration_expression=v.strip_edges(); } String get_story_window_text_duration_expression() const { return story_window_text_duration_expression; }
    void set_special_native_function(const String &v) { special_native_function=v.strip_edges(); } String get_special_native_function() const { return special_native_function; }
    void set_compound_helper_name(const String &v) { const String s=v.strip_edges(); if(s=="CreateNanoEgg"||s=="TimeshipIncoming"||s=="AnkerIncoming"||s=="StopAllGenerator"||s=="DeleteArm"||s=="AdjustArmDurability") special_native_function=s; }
    String get_compound_helper_name() const { return special_native_function; }
    void set_special_native_call_style(const String &v) { const String s=v.strip_edges(); if(s=="receiver"||s=="global"||s=="global_direct") special_native_call_style=s; } String get_special_native_call_style() const { return special_native_call_style; }
    void set_special_native_arg_count(int v) { special_native_arg_count=CLAMP(v,0,8); } int get_special_native_arg_count() const { return special_native_arg_count; }
    void set_special_native_arg1_expression(const String &v) { special_native_arg1_expression=v.strip_edges(); } String get_special_native_arg1_expression() const { return special_native_arg1_expression; }
    void set_special_native_arg2_expression(const String &v) { special_native_arg2_expression=v.strip_edges(); } String get_special_native_arg2_expression() const { return special_native_arg2_expression; }
    void set_special_native_arg3_expression(const String &v) { special_native_arg3_expression=v.strip_edges(); } String get_special_native_arg3_expression() const { return special_native_arg3_expression; }
    void set_special_native_arg4_expression(const String &v) { special_native_arg4_expression=v.strip_edges(); } String get_special_native_arg4_expression() const { return special_native_arg4_expression; }
    void set_special_native_arg5_expression(const String &v) { special_native_arg5_expression=v.strip_edges(); } String get_special_native_arg5_expression() const { return special_native_arg5_expression; }
    void set_special_native_arg6_expression(const String &v) { special_native_arg6_expression=v.strip_edges(); } String get_special_native_arg6_expression() const { return special_native_arg6_expression; }
    void set_special_native_arg7_expression(const String &v) { special_native_arg7_expression=v.strip_edges(); } String get_special_native_arg7_expression() const { return special_native_arg7_expression; }
    void set_special_native_arg8_expression(const String &v) { special_native_arg8_expression=v.strip_edges(); } String get_special_native_arg8_expression() const { return special_native_arg8_expression; }
    // R15H25 movement constraints reuse proven lossless storage with semantic aliases.
    void set_move_area_ref(const String &v) { route_guide_area_ref=v; } String get_move_area_ref() const { return route_guide_area_ref; }
    void set_soldier_battle_move_multiplier_expression(const String &v) { player_move_speed_expression=v.strip_edges(); } String get_soldier_battle_move_multiplier_expression() const { return player_move_speed_expression; }
    void set_speak_target_expression(const String &v) { speak_target_expression=v.strip_edges(); } String get_speak_target_expression() const { return speak_target_expression; }
    void set_speak_voice_key(const String &v) { speak_voice_key=v; } String get_speak_voice_key() const { return speak_voice_key; }
    void set_speak_mode_expression(const String &v) { const String x=v.strip_edges(); if (x=="SPK_DEFAULT" || x=="SPK_VEHICLE" || x=="SPK_FAR_AUTO_RADIO" || x=="SPK_AUTO_RADIO") speak_mode_expression=x; } String get_speak_mode_expression() const { return speak_mode_expression; }
    void set_speak_delay_expression(const String &v) { speak_delay_expression=v.strip_edges(); } String get_speak_delay_expression() const { return speak_delay_expression; }
    // R15H19: corpus-proven Voice2 and Talk_AddSingleFollower use existing lossless
    // storage but expose semantic Inspector aliases instead of generic text/int fields.
    void set_voice2_key(const String &v) { speak_voice_key=v; } String get_voice2_key() const { return speak_voice_key; }
    void set_voice2_delay_expression(const String &v) { speak_delay_expression=v.strip_edges(); } String get_voice2_delay_expression() const { return speak_delay_expression; }
    void set_talk_follower_squad_ref(const String &v) { target_ref=v.strip_edges(); } String get_talk_follower_squad_ref() const { return target_ref; }
    void set_talk_follower_index(int v) { int_value = v < 0 ? 0 : v; } int get_talk_follower_index() const { return int_value; }
    void set_talk_follower_voice_key(const String &v) { speak_voice_key=v; } String get_talk_follower_voice_key() const { return speak_voice_key; }
    void set_talk_follower_animation(const String &v) { text_value2=v; } String get_talk_follower_animation() const { return text_value2; }
    void set_talk_follower_delay_expression(const String &v) { speak_delay_expression=v.strip_edges(); } String get_talk_follower_delay_expression() const { return speak_delay_expression; }
    void set_event_control_target_ref(const String &p_value) { target_ref = p_value; _refresh_event_control_state_expression(); }
    String get_event_control_target_ref() const { return target_ref; }
    void set_event_control_mode(const String &p_value) { text_value = p_value == "pass" ? "pass" : "break"; _refresh_event_control_state_expression(); }
    String get_event_control_mode() const { return text_value == "pass" ? "pass" : "break"; }
    void set_event_control_state_expression(const String &p_value) { event_control_state_expression = p_value; }
    String get_event_control_state_expression() const { return event_control_state_expression; }
    void set_airstrike_function(const String &p_value) { const String v = p_value.strip_edges(); if (v == "AirStrike" || v == "AirStrike2") airstrike_function = v; }
    String get_airstrike_function() const { return airstrike_function; }
    void set_airstrike_target_expression(const String &p_value) { airstrike_target_expression = p_value.strip_edges(); }
    String get_airstrike_target_expression() const { return airstrike_target_expression; }
    void set_airstrike_point_ref(const String &p_value) { airstrike_point_ref = p_value; }
    String get_airstrike_point_ref() const { return airstrike_point_ref; }
    void set_airstrike_radius_expression(const String &p_value) { airstrike_radius_expression = p_value.strip_edges(); }
    String get_airstrike_radius_expression() const { return airstrike_radius_expression; }
    void set_airstrike_resource_path(const String &p_value) { airstrike_resource_path = p_value; }
    String get_airstrike_resource_path() const { return airstrike_resource_path; }
    void set_airstrike_level_or_angle_expression(const String &p_value) { airstrike_level_or_angle_expression = p_value.strip_edges(); }
    String get_airstrike_level_or_angle_expression() const { return airstrike_level_or_angle_expression; }
    void set_airstrike_count_expression(const String &p_value) { airstrike_count_expression = p_value.strip_edges(); }
    String get_airstrike_count_expression() const { return airstrike_count_expression; }
    void set_airstrike_interval_expression(const String &p_value) { airstrike_interval_expression = p_value.strip_edges(); }
    String get_airstrike_interval_expression() const { return airstrike_interval_expression; }
    void set_weather_function(const String &p_value) { const String v=p_value.strip_edges(); if (EDF6MissionWeatherPolicy::arity(v)) weather_function=v; }
    String get_weather_function() const { return weather_function; }
    void set_weather_arg1_expression(const String &v) { weather_arg1_expression=v.strip_edges(); } String get_weather_arg1_expression() const { return weather_arg1_expression; }
    void set_weather_arg2_expression(const String &v) { weather_arg2_expression=v.strip_edges(); } String get_weather_arg2_expression() const { return weather_arg2_expression; }
    void set_weather_arg3_expression(const String &v) { weather_arg3_expression=v.strip_edges(); } String get_weather_arg3_expression() const { return weather_arg3_expression; }
    void set_weather_arg4_expression(const String &v) { weather_arg4_expression=v.strip_edges(); } String get_weather_arg4_expression() const { return weather_arg4_expression; }
    void set_weather_arg5_expression(const String &v) { weather_arg5_expression=v.strip_edges(); } String get_weather_arg5_expression() const { return weather_arg5_expression; }
    void set_weather_arg6_expression(const String &v) { weather_arg6_expression=v.strip_edges(); } String get_weather_arg6_expression() const { return weather_arg6_expression; }
    // R15H27 ASCOMMON/native scene helpers: exact wrapper calls, not generic EventLight authoring.
    void set_scene_helper_arg1_expression(const String &v) { weather_arg1_expression=v.strip_edges(); } String get_scene_helper_arg1_expression() const { return weather_arg1_expression; }
    void set_scene_helper_arg2_expression(const String &v) { weather_arg2_expression=v.strip_edges(); } String get_scene_helper_arg2_expression() const { return weather_arg2_expression; }
    void set_scene_helper_arg3_expression(const String &v) { weather_arg3_expression=v.strip_edges(); } String get_scene_helper_arg3_expression() const { return weather_arg3_expression; }
    void set_scene_helper_arg4_expression(const String &v) { weather_arg4_expression=v.strip_edges(); } String get_scene_helper_arg4_expression() const { return weather_arg4_expression; }
    void set_merman_fog_scene_arity(int v) { if (v==1 || v==3 || v==4) int_value=v; } int get_merman_fog_scene_arity() const { return int_value; }

    void set_camera_area_ref(const String &v) { camera_area_ref=v; } String get_camera_area_ref() const { return camera_area_ref; }
    void set_camera_duration_expression(const String &v) { camera_duration_expression=v.strip_edges(); } String get_camera_duration_expression() const { return camera_duration_expression; }
    void set_camera_object_expression(const String &v) { camera_object_expression=v.strip_edges(); } String get_camera_object_expression() const { return camera_object_expression; }
    void set_camera_arg2_expression(const String &v) { camera_arg2_expression=v.strip_edges(); } String get_camera_arg2_expression() const { return camera_arg2_expression; }
    void set_camera_arg3_expression(const String &v) { camera_arg3_expression=v.strip_edges(); } String get_camera_arg3_expression() const { return camera_arg3_expression; }
    void set_camera_arg4_expression(const String &v) { camera_arg4_expression=v.strip_edges(); } String get_camera_arg4_expression() const { return camera_arg4_expression; }
    void set_camera_arg5_expression(const String &v) { camera_arg5_expression=v.strip_edges(); } String get_camera_arg5_expression() const { return camera_arg5_expression; }
    void set_camera_type_expression(const String &v) { camera_type_expression=v.strip_edges(); } String get_camera_type_expression() const { return camera_type_expression; }

    void set_resurrection_call_style(const String &p_value) { set_vehicle_ai_call_style(p_value); }
    String get_resurrection_call_style() const { return get_vehicle_ai_call_style(); }
    void set_resurrection_enabled_expression(const String &p_value) { vehicle_ai_enabled_expression = p_value.strip_edges(); }
    String get_resurrection_enabled_expression() const { return vehicle_ai_enabled_expression; }
    // R15H7 DropBoat aliases. Storage is intentionally shared with existing safe
    // expression fields so the IR wire shape does not grow another redundant layer.
    void set_dropboat_call_style(const String &p_value) { set_generator_call_style(p_value); }
    String get_dropboat_call_style() const { return get_generator_call_style(); }
    void set_dropboat_leader_resource_expression(const String &p_value) { generator_slot_expression = p_value.strip_edges(); }
    String get_dropboat_leader_resource_expression() const { return generator_slot_expression; }
    void set_dropboat_leader_level_expression(const String &p_value) { generator_level_expression = p_value.strip_edges(); }
    String get_dropboat_leader_level_expression() const { return generator_level_expression; }
    void set_dropboat_member_resource_expression(const String &p_value) { generator_count_expression = p_value.strip_edges(); }
    String get_dropboat_member_resource_expression() const { return generator_count_expression; }
    void set_dropboat_member_count_expression(const String &p_value) { generator_unit_interval_expression = p_value.strip_edges(); }
    String get_dropboat_member_count_expression() const { return generator_unit_interval_expression; }
    void set_dropboat_member_level_expression(const String &p_value) { generator_wave_interval_expression = p_value.strip_edges(); }
    String get_dropboat_member_level_expression() const { return generator_wave_interval_expression; }
    void set_dropboat_active_expression(const String &p_value) { vehicle_ai_enabled_expression = p_value.strip_edges(); }
    String get_dropboat_active_expression() const { return vehicle_ai_enabled_expression; }
    void set_dropboat_drop_point_expression(const String &p_value) { ai_route_lag_distance_expression = p_value.strip_edges(); }
    String get_dropboat_drop_point_expression() const { return ai_route_lag_distance_expression; }
    void set_dropboat_distance_expression(const String &p_value) { ai_route_lag_min_speed_expression = p_value.strip_edges(); }
    String get_dropboat_distance_expression() const { return ai_route_lag_min_speed_expression; }

    void set_statement_id(const String &p_value) { statement_id = p_value.strip_edges(); }
    String get_statement_id() const { return statement_id; }
    void set_condition_join(const String &p_value) { const String v = p_value.strip_edges(); condition_join = v == "or" ? String("or") : String("and"); }
    String get_condition_join() const { return condition_join; }
    void set_condition_term1_source(const String &p_value) { condition_term1_source = p_value.strip_edges(); }
    String get_condition_term1_source() const { return condition_term1_source; }
    void set_condition_term1_lhs_expression(const String &p_value) { condition_term1_lhs_expression = p_value.strip_edges(); }
    String get_condition_term1_lhs_expression() const { return condition_term1_lhs_expression; }
    void set_condition_term1_operator(const String &p_value) { condition_term1_operator = p_value.strip_edges(); }
    String get_condition_term1_operator() const { return condition_term1_operator; }
    void set_condition_term1_value(const String &p_value) { condition_term1_value = p_value.strip_edges(); }
    String get_condition_term1_value() const { return condition_term1_value; }
    void set_condition_term2_source(const String &p_value) { condition_term2_source = p_value.strip_edges(); }
    String get_condition_term2_source() const { return condition_term2_source; }
    void set_condition_term2_lhs_expression(const String &p_value) { condition_term2_lhs_expression = p_value.strip_edges(); }
    String get_condition_term2_lhs_expression() const { return condition_term2_lhs_expression; }
    void set_condition_term2_operator(const String &p_value) { condition_term2_operator = p_value.strip_edges(); }
    String get_condition_term2_operator() const { return condition_term2_operator; }
    void set_condition_term2_value(const String &p_value) { condition_term2_value = p_value.strip_edges(); }
    String get_condition_term2_value() const { return condition_term2_value; }
    void set_switch_expression(const String &p_value) { switch_expression = p_value.strip_edges(); }
    String get_switch_expression() const { return switch_expression; }
    void set_case_expression(const String &p_value) { case_expression = p_value.strip_edges(); }
    String get_case_expression() const { return case_expression; }
    void set_case_fallthrough(bool p_value) { case_fallthrough = p_value; }
    bool is_case_fallthrough() const { return case_fallthrough; }
    void set_assignment_declaration_type(const String &p_value) { assignment_declaration_type = p_value.strip_edges(); }
    String get_assignment_declaration_type() const { return assignment_declaration_type; }
    void set_assignment_target(const String &p_value) { assignment_target = p_value.strip_edges(); }
    String get_assignment_target() const { return assignment_target; }
    void set_assignment_operator(const String &p_value) { assignment_operator = p_value.strip_edges(); }
    String get_assignment_operator() const { return assignment_operator; }
    void set_assignment_expression(const String &p_value) { assignment_expression = p_value.strip_edges(); }
    String get_assignment_expression() const { return assignment_expression; }
    void set_for_init_expression(const String &p_value) { for_init_expression = p_value.strip_edges(); }
    String get_for_init_expression() const { return for_init_expression; }
    void set_for_step_expression(const String &p_value) { for_step_expression = p_value.strip_edges(); }
    String get_for_step_expression() const { return for_step_expression; }
    void set_controller_state_id(const String &v) { controller_state_id=v.strip_edges(); } String get_controller_state_id() const { return controller_state_id; }
    void set_controller_spawn_point(const String &v) { controller_spawn_point=v; } String get_controller_spawn_point() const { return controller_spawn_point; }
    void set_controller_respawn_point(const String &v) { controller_respawn_point=v; } String get_controller_respawn_point() const { return controller_respawn_point; }
    void set_controller_speed_expression(const String &v) { controller_speed_expression=v.strip_edges(); } String get_controller_speed_expression() const { return controller_speed_expression; }
    void set_controller_create_interval_expression(const String &v) { controller_create_interval_expression=v.strip_edges(); } String get_controller_create_interval_expression() const { return controller_create_interval_expression; }
    void set_controller_delete_interval_expression(const String &v) { controller_delete_interval_expression=v.strip_edges(); } String get_controller_delete_interval_expression() const { return controller_delete_interval_expression; }
    void set_controller_enable_variable(const String &v) { controller_enable_variable=v.strip_edges(); } String get_controller_enable_variable() const { return controller_enable_variable; }
    String get_condition_serialized() const;
    void set_condition_serialized(const String &p_value);

    void set_source_binding_json(const String &p_value) { source_binding_json = p_value; }
    String get_source_binding_json() const { return source_binding_json; }
};
