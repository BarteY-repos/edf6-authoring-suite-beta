#pragma once

#include "editor/scene/3d/node_3d_editor_gizmos.h"
#include "edf6_map_surface_query.h"
#include "../core/edf6_cpk_core.h"
#include "../mission/edf6_bundle_project.h"
#include "scene/resources/material.h"
#include "core/templates/hash_map.h"

class EDF6MapProject3D;

// EDF6 semantic gizmos supplement Godot's native transform gizmo. Mission
// semantics remain selection-only; Map source geometry/bounds stay visible as
// level-authoring guides. Stock viewport/camera/snapping/Undo-Redo stay native.
class EDF6MissionSemanticGizmoPlugin : public EditorNode3DGizmoPlugin {
    GDCLASS(EDF6MissionSemanticGizmoPlugin, EditorNode3DGizmoPlugin);

    Ref<StandardMaterial3D> spawn_material;
    Ref<StandardMaterial3D> route_material;
    Ref<StandardMaterial3D> area_material;
    Ref<StandardMaterial3D> map_ref_material;
    Ref<StandardMaterial3D> generator_material;
    Ref<StandardMaterial3D> map_terrain_material;
    Ref<StandardMaterial3D> grass_disabled_material;
    ObjectID grass_edit_region_id;
    PackedVector3Array grass_edit_restore;
    Ref<StandardMaterial3D> map_static_material;
    Ref<StandardMaterial3D> map_mesh_material;
    Ref<StandardMaterial3D> map_mesh_error_material;
    Ref<StandardMaterial3D> map_native_material;
    Ref<StandardMaterial3D> map_bounds_material;
    Ref<StandardMaterial3D> map_preview_material;
    Ref<StandardMaterial3D> collision_preview_material;
    Ref<StandardMaterial3D> navmesh_preview_material;
    Ref<StandardMaterial3D> scatter_preview_material;
    String preview_map_dir;
    EDF6BundleProject::Project unit_preview_bundle;
    struct UnitPreview {
        Ref<ArrayMesh> mesh;
        String description;
    };
    HashMap<String, UnitPreview> unit_preview_cache;
    HashMap<String, Ref<ArrayMesh>> unit_models;
    EDF6CpkCore::Index unit_cpk;
    HashMap<String, int> unit_entries;
    String unit_game_dir;
    UnitPreview _load_unit_preview(const String &p_resource, const String &p_hint);

protected:
    static void _bind_methods() {}

public:
    virtual String get_gizmo_name() const override;
    virtual bool has_gizmo(Node3D *p_node) override;
    virtual void redraw(EditorNode3DGizmo *p_gizmo) override;
    virtual String get_handle_name(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary) const override;
    virtual Variant get_handle_value(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary) const override;
    virtual void begin_handle_action(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary) override;
    virtual void set_handle(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary, Camera3D *p_camera, const Point2 &p_point) override;
    virtual void commit_handle(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary, const Variant &p_restore, bool p_cancel = false) override;
    virtual bool can_commit_handle_on_click() const override { return true; }

    void clear_mesh_preview_cache();
    void set_unit_preview_bundle(const EDF6BundleProject::Project &p_bundle, const String &p_game_dir);
    Ref<ArrayMesh> unit_mesh(const String &p_resource, const String &p_hint, String &r_description);
    static EDF6MissionSemanticGizmoPlugin *get_singleton();
    bool raycast_map_surface(EDF6MapProject3D *p_map_root, const Vector3 &p_origin, const Vector3 &p_direction, EDF6MapSurfaceQuery::Hit &r_hit) const;
    void set_preview_map_dir(const String &p_dir) { preview_map_dir = p_dir; }

    EDF6MissionSemanticGizmoPlugin();
    ~EDF6MissionSemanticGizmoPlugin();
};
