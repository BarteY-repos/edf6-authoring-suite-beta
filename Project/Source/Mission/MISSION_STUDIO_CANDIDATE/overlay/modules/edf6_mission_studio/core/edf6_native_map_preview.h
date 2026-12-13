#pragma once

#include "core/io/file_access.h"
#include "core/object/class_db.h"
#include "core/object/ref_counted.h"
#include "core/string/ustring.h"
#include "core/variant/dictionary.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/3d/node_3d.h"
#include "scene/resources/material.h"
#include "core/math/quaternion.h"
#include "scene/resources/mesh.h"

#include "edf6_static_map_core.h"
#include "../field/edf6_field_scene_loader.h"

class EDF6NativeMapPreview : public RefCounted {
    GDCLASS(EDF6NativeMapPreview, RefCounted);

public:
    struct PartInfo {
        int source_index = -1;
        String model_name;
        String destroyed_model_name;
        String lod1_model_name;
        String lod2_model_name;
        Vector3 local_translation;
        Quaternion local_rotation;
        bool has_local_rotation = false;
        Color change_color;
        bool has_change_color = false;
        Ref<ArrayMesh> mesh;
        int surfaces = 0;
        bool resolved = false;
        String error;
    };

    struct PlacementInfo {
        int index = -1;
        int asset_index = -1;
        String asset_name;
        String stem;
        Vector3 position;
        Vector3 rotation_deg;
        bool is_field = false;
        bool is_mosb = false;
        bool is_tree = false;
        bool is_distant_view = false;
        bool tree_limited = false;
        String tree_source_model;
        String tree_root_model;
        Ref<ArrayMesh> tree_root_mesh; // the indestructible stump the trunk stands on
        bool resolved = false;
        bool parts_complete = false;
        Vector<PartInfo> parts;
        Color change_color;
        bool has_change_color = false;
        Ref<ArrayMesh> mesh;
        int surfaces = 0;
        int textured_surfaces = 0;
        int fallback_surfaces = 0;
        Node3D *field_root = nullptr;
        String error;
    };

private:
    bool valid = false;
    String error;
    String mac_path;
    String mac_sha256;
    String rab_path;
    String rab_sha256;
    String map_family;
    PackedStringArray fmb_paths;
    String load_status;

    int placement_count = 0;
    int geometry_resolved_count = 0;
    int field_resolved_count = 0;
    int field_missing_count = 0;
    int material_fallback_count = 0;
    int limited_preview_count = 0;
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

    Vector<PlacementInfo> placements;
    HashMap<String, Node3D *> vegetation; // by Field stem; owned templates
    int vegetation_drawn = 0;
    int vegetation_unresolved = 0;
    int vegetation_grass_cells = 0;
    int vegetation_grass_drawn = 0;

protected:
    static void _bind_methods();

public:
    EDF6NativeMapPreview() = default;
    ~EDF6NativeMapPreview();

    static Ref<EDF6NativeMapPreview> load_map_from_files(const String &p_mac_path, const String &p_rab_path, const PackedStringArray &p_fmb_paths = PackedStringArray());
    static Ref<EDF6NativeMapPreview> load_map_from_bytes(const Vector<uint8_t> &p_mac_data, const Vector<uint8_t> &p_rab_data, const Dictionary &p_fmb_bytes_by_stem = Dictionary(), const String &p_mac_source = String(), const String &p_rab_source = String(), const PackedStringArray &p_fmb_paths = PackedStringArray());

    bool is_valid() const { return valid; }
    String get_error() const { return error; }
    String get_mac_path() const { return mac_path; }
    String get_mac_sha256() const { return mac_sha256; }
    String get_rab_path() const { return rab_path; }
    String get_rab_sha256() const { return rab_sha256; }
    String get_map_family() const { return map_family; }
    PackedStringArray get_fmb_paths() const { return fmb_paths; }
    String get_load_status() const { return load_status; }
    bool is_complete() const { return geometry_resolved_count > 0 && field_missing_count == 0 && unresolved_count == 0 && tree_limited_count == 0; }

    int get_placement_count() const { return placement_count; }
    int get_geometry_resolved_count() const { return geometry_resolved_count; }
    int get_field_resolved_count() const { return field_resolved_count; }
    int get_field_missing_count() const { return field_missing_count; }
    int get_material_fallback_count() const { return material_fallback_count; }
    int get_limited_preview_count() const { return limited_preview_count; }
    int get_unresolved_count() const { return unresolved_count; }
    int get_mosb_complete_count() const { return mosb_complete_count; }
    int get_mosb_partial_count() const { return mosb_partial_count; }
    int get_mosb_unresolved_count() const { return mosb_unresolved_count; }
    int get_tree_trunk_count() const { return tree_trunk_count; }
    int get_tree_limited_count() const { return tree_limited_count; }
    int get_tree_unresolved_count() const { return tree_unresolved_count; }
    int get_total_surfaces() const { return total_surfaces; }
    int get_total_vertices() const { return total_vertices; }
    int get_total_indices() const { return total_indices; }

    Dictionary get_summary() const;
    String get_summary_text() const;
    Array get_placements_info() const;

    bool build_preview_hierarchy(Node3D *p_parent_context, Node *p_scene_root, bool p_create_descriptor);
    static void clear_transient_preview(Node *p_parent_context);
};
