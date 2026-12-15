#pragma once

#include "core/templates/vector.h"
#include "core/variant/dictionary.h"
#include "scene/main/node.h"

#include "edf6_mission_authoring_nodes.h"

class EDF6MissionCompiler {
public:
    struct RoutePointIR {
        String id;
        String name;
        Vector3 position;
        float width = -1.0f;
        int kind = 3;
        PackedStringArray next_point_ids;
    };

    struct RouteIR {
        String id;
        String name;
        String topology_mode = "source";
        Vector<RoutePointIR> points;
    };

    struct AreaIR {
        String id;
        String name;
        String group_name = "Mission Studio Areas";
        int metadata_count = 1;
        String shape_type;
        Vector3 position;
        Vector3 box_size;
        float rectangle_angle = 0.0f;
        float diameter = 20.0f;
        float height = 10.0f;
    };

    struct MapObjectReferenceIR {
        String id;
        String display_name;
        String map_family;
        String map_instance_id;
        String map_asset_id;
        String map_role;
        String runtime_asset_name;
        String runtime_stem;
        String workspace_manifest_sha256;
        String name;
        String group_name = "Mission Studio Areas";
        int metadata_count = 1;
        String shape_type;
        Vector3 position;
        Vector3 box_size;
        float rectangle_angle = 0.0f;
        float diameter = 1.0f;
        float height = 1.0f;
        Vector3 bound_source_position;
        Vector3 bound_source_rotation_deg;
        Vector3 bound_source_scale = Vector3(1, 1, 1);
        String binding_source;
    };

    struct SpawnPointIR {
        String id;
        String name;
        String group_name = "Mission Studio Spawns";
        Vector3 position;
        Vector3 forward = Vector3(0, 0, -1);
        bool use_exact_p2_offset = false;
        Vector3 p2_offset = Vector3(0, 0, -10);
    };

    struct EntityIR {
        String id;
        String type;
        String name;
        String rmpa_group_name = "Mission Studio Spawns";
        bool rmpa_use_exact_p2_offset = false;
        Vector3 rmpa_p2_offset = Vector3(0, 0, -10);
        String resource_path;
        String secondary_resource_path;
        Vector3 position;
        Vector3 forward = Vector3(0, 0, -1);
        int count = 1;
        float radius = 10.0f;
        float hp_scale = 1.0f;
        float secondary_hp_scale = 1.0f;
        float lifetime = 30.0f;
        bool active = false;
        String area_id;
        String route_id;
        float move_speed = -1.0f;
        float spawn_delay = 0.0f;
        float route_distance = 0.0f;
        String generator_profile = "none";
        String generator_enemy_resource;
        int generator_active_slots = 5;
        float generator_enemy_level = 1.0f;
        float generator_unit_interval = 0.5f;
        float generator_wave_interval = 30.0f;
        bool generator_encountered = true;
        String parent_entity_ref;
        String part_group_expression = "0";
        String part_index_expression = "0";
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
        String special_spawn_native_arg5_expression;
        String story_helper;
        String story_handle_expression;
        int source_order = 0;
    };

    struct FactorIR {
        String type;
        float seconds = 0.0f;
        float number_value = 0.0f;
        int timer_id = 0;
        String target_ref;
        String area_ref;
        int team = 1;
        int count = 0;
        String flag_name;
        int generator_index = 0;
        String generator_slot_expression = "0";
        String generator_count_expression = "0";
        String group_ref;
        String group_count_expression = "0";
        String group_value_expression = "0";
        int difficulty = 1;
        bool condition_value = true;
        String secondary_target_ref;
        String parts_filter_expression = "0";
        String parts_count_expression = "0";
        bool also_when_enemies_dead = false;
    };

    struct ActionIR {
        String type;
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
        int generator_index = 0;
        String generator_call_style = "receiver";
        String generator_slot_expression = "0";
        String generator_resource_path;
        int generator_count = 10;
        float generator_level = 1.0f;
        float generator_unit_interval = 0.5f;
        float generator_wave_interval = 30.0f;
        String generator_count_expression = "10";
        String generator_level_expression = "1";
        String generator_unit_interval_expression = "0.5";
        String generator_wave_interval_expression = "30";
        bool generator_encountered = false;
        String generator_area_function = "InstantGenerateEnemy_Area";
        String generator_area_ref;
        String generator_area_ex_resource_path;
        String generator_area_ex_arg8_text;
        String generator_area_ex_arg9_expression = "0";
        String generator_area_ex_arg10_text;
        String object_group_ref;
        String object_group_mode = "append";
        String object_group_begin_expression;
        float ai_route_lag_distance = 1.0f;
        float ai_route_lag_min_speed = 1.0f;
        float ai_route_lead_distance = 10.0f;
        float ai_route_lead_max_speed = 4.0f;
        String ai_route_lag_distance_expression = "1";
        String ai_route_lag_min_speed_expression = "1";
        String ai_route_lead_distance_expression = "10";
        String ai_route_lead_max_speed_expression = "4";
        String navigation_ai_call_style = "receiver";
        String navigation_ai_enabled_expression = "true";
        String primary_object_ref_mode = "entity"; int primary_player_index = 0;
        String secondary_object_ref_mode = "entity"; int secondary_player_index = 0;
        String map_object_group_name;
        String map_object_target_mode = "map_reference";
        String map_object_destroy_flags = "0";
        String vehicle_ai_call_style = "receiver";
        String vehicle_ai_enabled_expression = "true";
        String object_state_call_style = "global";
        String object_action_call_style = "receiver";
        String mission_clear_function = "MissionClear_EDF5";
        String mission_escape_clear_function = "MissionEscapeClear_EDF5";
        String route_guide_result_ref;
        String route_guide_area_ref;
        String route_guide_distance_expression = "10";
        String route_guide_join_start_expression = "15", route_guide_join_near_expression = "7", route_guide_iteration_expression = "5000", route_guide_straight_expression = "false";
        String event_object_point_ref, event_object_resource_path = "app:/object/GiantAnt01B.sgo";
        String player_move_speed_expression = "1.5";
        String ui_result_ref;
        String ui_handle_ref;
        String ui_create_function = "CreateUi";
        String ui_name = "ui_fade_screen_simple";
        String ui_fade_mode_expression = "FADE_CONTROL_IN_TO_OUT";
        String ui_fade_duration_expression = "1.0";
        String ui_call_style = "global";
        String story_window_result_ref, story_window_handle_ref;
        String story_window_function = "WhiteOutMessage";
        String story_window_seconds_expression = "2", story_window_vertical_expression = "25";
        bool story_window_direct = false;
        String story_window_text_key, story_window_text_duration_expression = "3";
        String special_native_function;
        String special_native_call_style = "receiver";
        int special_native_arg_count = 0;
        String special_native_arg1_expression, special_native_arg2_expression, special_native_arg3_expression, special_native_arg4_expression;
        String special_native_arg5_expression, special_native_arg6_expression, special_native_arg7_expression, special_native_arg8_expression;
        String speak_target_expression;
        String speak_voice_key;
        String speak_mode_expression = "SPK_DEFAULT";
        String speak_delay_expression = "0.0";
        String airstrike_function = "AirStrike2";
        String airstrike_target_expression;
        String airstrike_point_ref;
        String airstrike_radius_expression = "30";
        String airstrike_resource_path;
        String airstrike_level_or_angle_expression = "1";
        String airstrike_count_expression = "1";
        String airstrike_interval_expression = "0.1";
        String weather_function = "SceneEffect_Rain";
        String weather_arg1_expression = "0.45", weather_arg2_expression = "0.9", weather_arg3_expression = "1", weather_arg4_expression = "4000", weather_arg5_expression = "4", weather_arg6_expression = "1.0";
        String camera_area_ref, camera_duration_expression = "5.0", camera_object_expression, camera_arg2_expression = "0", camera_arg3_expression = "1", camera_arg4_expression = "1", camera_arg5_expression = "5", camera_type_expression = "PLAYER_CAMERA_MIDDLE";
        String statement_id;
        String parent_statement_id;
        int statement_order = 0;
        String condition_join = "and";
        String condition_term1_source = "difficulty";
        String condition_term1_lhs_expression;
        String condition_term1_operator = ">=";
        String condition_term1_value = "MISSION_DIFFICULTY_HARDEST";
        String condition_term2_source = "none";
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
        String controller_state_id;
        String controller_spawn_point;
        String controller_respawn_point;
        String controller_speed_expression = "1";
        String controller_create_interval_expression = "0";
        String controller_delete_interval_expression = "7*90";
        String controller_enable_variable;
    };

    struct EventRegistrationIR {
        String id;
        String target_event_id;
        String check_mode = "and";
        float delay_seconds = 0.0f;
        Vector<FactorIR> factors;
        bool explicit_registration = false;
    };

    struct EventIR {
        String id;
        String display_name;
        String event_type;
        String check_mode;
        // R37 source counter scaffold parity.  A generated event owns one
        // stable state slot; repeated registrations increment this counter.
        String invocation_mode = "once";
        int invocation_threshold = 1;
        String function_return_type = "void";
        String function_parameters;
        Vector<FactorIR> factors;
        Vector<ActionIR> actions;
        Vector<EventRegistrationIR> registrations;
        // Legacy/visual edge cache retained for migration and graph rendering.
        // New semantic ownership lives in registrations[].
        Vector<String> next_event_ids;
        int source_order = 0;
    };

    struct ProjectIR {
        String mission_id;
        String display_title;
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
        String target_pack;
        String target_slot;
        String map_family;
        String weather;
        String start_event_id;
        String player_spawn_name;
        String player_create_function = "CreatePlayer";
        String player_rmpa_group_name = "Mission Studio Spawns";
        bool player_rmpa_use_exact_p2_offset = false;
        Vector3 player_rmpa_p2_offset = Vector3(0, 0, -10);
        Vector3 player_position;
        Vector3 player_forward = Vector3(0, 0, -1);
        Vector<RouteIR> routes;
        Vector<AreaIR> areas;
        Vector<MapObjectReferenceIR> map_object_references;
        Vector<SpawnPointIR> rmpa_spawn_points;
        Vector<EntityIR> entities;
        Vector<EventIR> events;
    };

    struct BuildResult {
        bool ok = false;
        String error;
        String output_root;
        String overlay_mission_dir;
        String pack_workspace_root;
        int pack_slot_count = 0;
        int route_points = 0;
        int areas = 0;
        int spawns = 0;
        int events = 0;
        int factors = 0;
        int actions = 0;
    };

    static bool read_scene(EDF6MissionProject3D *p_project, ProjectIR &r_project, String &r_error);
    static bool validate(const ProjectIR &p_project, String &r_error);
    static String build_ac(const ProjectIR &p_project, String &r_error);
    static Vector<uint8_t> build_rmpa(const ProjectIR &p_project, String &r_error);
    static String build_project_json(const ProjectIR &p_project);
    static BuildResult build_to_directory(const ProjectIR &p_project, const String &p_output_parent);
    // Reads a mission thumbnail source and applies the same raw-DDS checks as the MissionPack path.
    static bool read_thumbnail_dds(const String &p_path, Vector<uint8_t> &r_data, int &r_width, int &r_height, String &r_error);
};
