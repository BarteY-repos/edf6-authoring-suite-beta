#pragma once

#include "core/math/vector3.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"

class EDF6MissionRMPAFormat {
public:
    struct Waypoint {
        uint32_t gid = 0;
        String name;
        Vector3 position;
        float width = -1.0f;
        Vector<int> next_global;
    };

    struct RouteGroup {
        String name;
        Vector<int> members;
    };

    struct Shape {
        String type;
        String name;
        uint32_t gid = 0;
        Vector<uint8_t> payload; // Exact 0x40 target payload. Empty means zero-initialize.
        int metadata_count = 1; // Shipping profile supports 0 or standard Usage/通常 metadata.
    };

    struct ShapeGroup {
        String name;
        Vector<Shape> rows;
    };

    struct Spawn {
        String name;
        uint32_t gid = 0;
        Vector3 p1;
        Vector3 p2;
    };

    struct SpawnGroup {
        String name;
        Vector<Spawn> rows;
    };

    struct Model {
        Vector<Waypoint> waypoints;
        Vector<RouteGroup> route_groups;
        Vector<ShapeGroup> shape_groups;
        Vector<SpawnGroup> spawn_groups;
    };

    struct BuildResult {
        bool ok = false;
        String error;
        Vector<uint8_t> bytes;
    };

    static String format_width(float p_width);
    static Vector<uint8_t> make_shape_payload(const Vector3 &p_position, const Vector3 &p_box_size, float p_angle, float p_diameter, float p_height);
    static bool patch_shape_payload(Vector<uint8_t> &r_payload, const Vector3 &p_position, const Vector3 &p_box_size, float p_angle, float p_diameter, float p_height);
    static BuildResult build(const Model &p_model);
};
