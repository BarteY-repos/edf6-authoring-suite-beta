#pragma once

#include "core/math/vector2.h"
#include "core/math/vector3.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"
#include "core/variant/variant.h"

namespace EDF6MapToolsWorkspace {

struct Resource {
    String path;
    String absolute_path;
    String role;
    String sha256;
    int64_t bytes = -1;
    bool supported_role = false;
};

struct Asset {
    String id;
    String kind;
    String backend;
    String edf_stem;
    String source_mode;
    String native_catalog_id;
    String native_profile_id;
    String native_model;
    String field_stem;
    String field_material_profile;
};

struct Instance {
    String id;
    String asset_ref;
    Vector3 position;
    Vector3 rotation_deg;
    Vector3 scale = Vector3(1, 1, 1);
    // Newer Map Tools builds may materialize one runtime asset per authored
    // instance/scale. BUILD_REPORT.json is hash-bound by Workspace V1 and is
    // therefore the authoritative per-instance bridge from mapper identity to
    // the actual MAPB/RAB runtime stem.
    String runtime_asset_id;
    String runtime_stem;
    String runtime_binding_source;
};

struct SemanticInstance {
    String object_name;
    String instance_id;
    String asset_id;
    String role;
    String navigation_group;
};

struct Bounds {
    bool valid = false;
    Vector3 min;
    Vector3 max;
};

struct MoveLimit {
    bool valid = false;
    Vector2 center_xz;
    Vector2 half_extents_xz;
    double margin = 0.0;
    String source;
};

struct Workspace {
    bool valid = false;
    String error;
    String manifest_path;
    String build_dir;
    String project_id;
    String display_name;
    String map_family;
    String weather;
    String units;
    String axis;
    String producer_name;
    String producer_addon_version;
    String producer_frontend;
    String build_mode;
    String build_report_path;
    bool authoring_available = false;
    String navigation_runtime_files;
    Variant navigation_authoring_preview;
    Vector<Resource> resources;
    Vector<Asset> assets;
    Vector<Instance> instances;
    Vector<SemanticInstance> semantic_instances;
    Vector<String> unknown_roles;
    Bounds authored_bounds;
    MoveLimit recommended_move_limit;

    int find_unique_resource_role(const String &p_role) const;
    int find_asset(const String &p_id) const;
    int find_instance(const String &p_id) const;
    int find_semantic(const String &p_instance_id) const;
};

bool is_safe_relative_path(const String &p_path);
Workspace load_and_verify(const String &p_manifest_or_build_dir);

} // namespace EDF6MapToolsWorkspace
