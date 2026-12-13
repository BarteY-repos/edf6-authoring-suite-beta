#pragma once

#include "core/math/vector3.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"
#include "core/variant/variant.h"

class EDF6MissionProject3D;

class EDF6MissionRMPAImporter {
public:
    struct Waypoint {
        int record_offset = 0;
        uint32_t no = 0;
        uint32_t gid = 0;
        uint32_t kind = 3;
        String name;
        Vector3 position;
        float width = -1.0f;
        Vector<int> next;
    };

    struct Route {
        int record_offset = 0;
        String name;
        Vector<int> members;
    };

    struct Shape {
        int record_offset = 0;
        int payload_offset = 0;
        int group_index = -1;
        String group_name;
        String type;
        String name;
        uint32_t gid = 0;
        Vector<uint8_t> payload;
        int metadata_count = 1;
        Vector3 position;
        Vector3 box_size;
        float angle = 0.0f;
        float diameter = 0.0f;
        float height = 0.0f;
    };

    struct Spawn {
        int record_offset = 0;
        int group_index = -1;
        String group_name;
        String name;
        uint32_t gid = 0;
        Vector3 p1;
        Vector3 p2;
    };

    struct ParseResult {
        bool valid = false;
        String error;
        String source_path;
        String source_sha256;
        Vector<Waypoint> waypoints;
        Vector<Route> routes;
        Vector<String> shape_group_names;
        Vector<Shape> shapes;
        Vector<String> spawn_group_names;
        Vector<Spawn> spawns;
        int camera_group_count = 0;
    };

    struct ApplyResult {
        bool ok = false;
        String error;
        int routes = 0;
        int route_points = 0;
        int areas = 0;
        int matched_spawns = 0;
        int raw_spawns = 0;
        int shared_groups = 0; // groups at a place another node owns
        int unplaced_groups = 0;
    };

    struct PatchExportResult {
        bool ok = false;
        String error;
        String output_path;
        String source_sha256;
        String output_sha256;
        int patch_count = 0;
        int waypoint_patch_count = 0;
        int shape_patch_count = 0;
        int spawn_patch_count = 0;
        bool structural_rebuild = false;
        int rebuilt_routes = 0;
        int rebuilt_waypoints = 0;
        int rebuilt_shapes = 0;
        int rebuilt_spawns = 0;
        String export_mode;
    };

    static ParseResult parse_file(const String &p_path);
    static ParseResult parse_bytes(const PackedByteArray &p_data, const String &p_source);
    static ApplyResult apply_to_scene(const ParseResult &p_rmpa, EDF6MissionProject3D *p_project);
    static PatchExportResult export_patched_file(EDF6MissionProject3D *p_project, const String &p_output_path);
    static PatchExportResult export_edited_file(EDF6MissionProject3D *p_project, const String &p_output_path);
};
