#pragma once

#include "core/math/vector3.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"

class EDF6MissionFirstPlayable {
public:
    struct Project {
        String mission_id = "R24_FIRST_PLAYABLE";
        String target_pack = "MissionPack07";
        String target_slot = "M001";
        String map_family;
        String weather = "fine";
        Vector3 player_position;
        Vector3 player_forward = Vector3(0, 0, -1);
        Vector3 enemy_position;
        Vector3 enemy_forward = Vector3(0, 0, -1);
        int enemy_count = 10;
        float enemy_radius = 20.0f;
        float enemy_scale = 1.0f;
    };

    struct BuildResult {
        bool valid = false;
        String error;
        String build_root;
        String ac_path;
        String rmpa_path;
        String project_path;
        String report_path;
        String deploy_overlay_root;
        String ac_sha256;
        String rmpa_sha256;
        int rmpa_bytes = 0;
    };

    static bool validate(const Project &p_project, String &r_error);
    static String build_ac(const Project &p_project);
    static Vector<uint8_t> build_rmpa(const Project &p_project);
    static String build_project_json(const Project &p_project);
    static BuildResult build_to_directory(const Project &p_project, const String &p_output_parent);
};
