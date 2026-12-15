#pragma once

#include "../core/edf6_cpk_core.h"
#include "../core/edf6_maptools_workspace.h"
#include "../mission/edf6_bundle_project.h"
#include "editor/plugins/editor_plugin.h"
#include "editor/scene/3d/node_3d_editor_gizmos.h"

class AcceptDialog;
class ConfirmationDialog;
class Button;
class CheckButton;
class PopupMenu;
class VBoxContainer;
class CodeEdit;
class CodeTextEditor;
class Control;
class EditorDock;
class EditorInspectorPlugin;
class EditorUndoRedoManager;
class Object;
class FileDialog;
class GraphEdit;
class ItemList;
class Window;
class Label;
class OptionButton;
class Tree;
class TreeItem;
class LineEdit;
class TextEdit;
class Node;
class Node3D;
class MeshInstance3D;
class Camera3D;
class InputEvent;
class SpinBox;
class Timer;
class TabContainer;
class ScrollContainer;
class ScriptEditor;
class EDF6NativeMapContext3D;
class EDF6MapProject3D;
class EDF6MapObject3D;
class EDF6MapAssetDefinition;
class EDF6MissionProject3D;
class EDF6MissionEvent;
class EDF6MissionEventRegistration;
class EDF6MissionEntity3D;
class EDF6MissionMapObjectReference3D;

class EDF6MissionStudioEditorPlugin : public EditorPlugin {
    GDCLASS(EDF6MissionStudioEditorPlugin, EditorPlugin);
    friend class EDF6ProjectTools;
    friend class EDF6SoundTools;

    struct CatalogArchive {
        String label;
        String path;
        uint64_t indexed_size = 0;
        uint64_t indexed_mtime = 0;
        EDF6CpkCore::Index index;
    };

    struct MissionAssetItem {
        bool ready = true;
        String display_name;
        String virtual_path;
        String source_label;
        String category;
        String classification_reason;
        String error;
        int archive_index = -1;
        int entry_index = -1;
        String bundle_asset_id;
        String bundle_source_sha;
    };

    // R38: read-only Dialogue/Voice usage catalog derived from literal keys in
    // local shipping MISSION.AC files. Subtitle/speaker-name enrichment remains
    // fail-closed until the owning EDF6 local table format is independently proven.
    struct MissionDialogueUsageItem {
        String source_context;
        String captions;
        String search_text;
        String preview;
        String key;
        String domain; // voice | dialog
        String call_kinds;
        String target_hint;
        String source_label;
        String first_mission_path;
        Vector<String> mission_paths;
        int occurrences = 0;
    };

    // R39: audit-bounded BGM/SE shipping-usage catalog. Uses only proven
    // literal Bgm/Bgm2/CrossFadeBgm and PlaySe argument contracts. It does not
    // infer audio resource files, friendly names or preview paths.
    struct MissionAudioUsageItem {
        String key;
        String domain; // bgm | se
        String call_kinds;
        String source_label;
        String first_mission_path;
        Vector<String> mission_paths;
        int occurrences = 0;
    };

    struct CatalogItem {
        bool from_cpk = false;
        bool ready = false;
        String display_name;
        String source_label;
        String fmb_stem;
        String field_stem;
        String fmb_location;
        String rab_location;
        String error;
        uint64_t fmb_indexed_size = 0;
        uint64_t fmb_indexed_mtime = 0;
        uint64_t rab_indexed_size = 0;
        uint64_t rab_indexed_mtime = 0;
        int fmb_archive_index = -1;
        int fmb_entry_index = -1;
        int rab_archive_index = -1;
        int rab_entry_index = -1;
    };

    EditorDock *dock = nullptr;
    EditorDock *mission_assets_dock = nullptr;
    Control *mission_assets_dock_root = nullptr;
    // GUI refactor Stage 1: bottom Content Drawer = Godot's bottom panel tabs
    // (ASSETS, PROBLEMS and the Terrain3D add-on dock share one collapsible strip).
    EditorDock *mission_problems_dock = nullptr;
    ItemList *drawer_problem_list = nullptr;
    Label *drawer_problem_summary = nullptr;
    // GUI refactor Stage 2: one visible Mode Switcher (Map | Mission | Events |
    // AC | Bundle) over separate ActiveDocument (MAP / MISSION / BUNDLE) and
    // ActiveWorkspace (3D / EVENTS / AC / BUNDLE) state, plus a fixed Quick
    // Build Bar. Both live in Godot's title bar and only call existing actions.
    Control *studio_mode_bar = nullptr;
    Button *studio_mode_buttons[5] = {};
    VBoxContainer *studio_empty_scene_panel = nullptr;
    class EDF6ContentBrowser *content_browser = nullptr;
    PopupMenu *studio_edf6_menu = nullptr;
    ObjectID studio_edf6_menu_id;
    AcceptDialog *studio_settings_dialog = nullptr;
    TabContainer *studio_settings_tabs = nullptr;
    Vector<ObjectID> studio_settings_moved;
    Control *suite_dock_shell = nullptr;
    bool studio_fit_dock_queued = false;
    bool studio_pages_reorganized = false;
    ObjectID studio_empty_scene_panel_id;
    Control *studio_stock_main_buttons = nullptr;
    Control *studio_quick_build_bar = nullptr;
    ObjectID studio_mode_bar_id;
    ObjectID studio_quick_build_bar_id;
    Button *studio_preflight_badge = nullptr;
    Button *studio_build_button = nullptr;
    Button *studio_stage_button = nullptr;
    String studio_mode = "MISSION";
    String studio_active_document = "MISSION";
    String studio_active_workspace = "3D";
    String studio_last_map_scene;
    String studio_last_mission_scene;
    int studio_bar_refresh_frames = 0;
    ObjectID studio_filter_root;
    int studio_filter_root_children = 0;
    ObjectID studio_native_bar;
    Ref<EditorInspectorPlugin> studio_inspector_actions;
    // GUI refactor Stage 3: viewport-first placement (D&D + ghost), 3D
    // right-click menu and the centered Welcome dialog.
    ObjectID studio_drop_catcher_ids[4];
    ObjectID studio_drag_ghost_id;
    bool studio_drag_active = false;
    String studio_drag_kind;
    String studio_drag_asset_id;
    Control *studio_drag_source = nullptr;
    bool studio_rmb_tracking = false;
    float studio_rmb_travel = 0.0f;
    PopupMenu *studio_viewport_menu = nullptr;
    ObjectID studio_viewport_menu_target;
    AcceptDialog *studio_welcome_dialog = nullptr;
    VBoxContainer *studio_welcome_setup_host = nullptr;
    ItemList *studio_recent_bundle_list = nullptr;
    Label *studio_welcome_recovery_label = nullptr;
    Node *studio_setup_panel_home_parent = nullptr;
    int studio_setup_panel_home_index = -1;
    Control *mission_spatial_toolbar = nullptr;
    Ref<EditorNode3DGizmoPlugin> mission_semantic_gizmo_plugin;
    Label *status_label = nullptr;
    Label *mission_latest_error_label = nullptr;
    Button *mission_latest_error_copy_button = nullptr;
    Button *mission_latest_error_dismiss_button = nullptr;
    Button *developer_ui_button = nullptr;
    Vector<EditorDock *> developer_hidden_docks;
    Vector<Control *> developer_hidden_controls;
    Control *developer_scene_tabs = nullptr;
    bool shell_applied_after_editor_ready = false;
    // Frames to wait after editor-ready before touching dock layout: Godot's
    // _load_editor_layout() forces EditorProgress iterations, so the first
    // "ready" process frames can run before saved docks are restored.
    int studio_layout_settle_frames = -1;
    String scene_tree_original_title;
    String inspector_original_title;
    String spatial_original_button_text;
    String script_original_button_text;
    int scene_tree_original_default_slot = -1;
    int inspector_original_default_slot = -1;
    bool developer_ui_visible = false;
    Label *source_summary_label = nullptr;

    // R36R45: one project-wide search/find-references surface over current canonical data.
    struct GlobalSearchResult {
        String kind;
        String label;
        String detail;
        String node_path;
        int source_offset = -1;
        int asset_index = -1;
        String bundle_kind;
        int bundle_pack = -1;
        int bundle_mission = -1;
        int bundle_asset = -1;
    };
    // R46 product first-run setup. This state is editor-local and never written into EDF6.
    Control *product_setup_panel = nullptr;
    Control *mission_product_content = nullptr;
    Control *suite_task_navigation = nullptr;
    CheckButton *suite_setup_toggle = nullptr;
    ScrollContainer *suite_authoring_scroll = nullptr;
    void _k100_toggle_setup_panel(bool p_show);
    Label *product_setup_game_label = nullptr;
    Label *product_setup_authoring_label = nullptr;
    Label *product_setup_status_label = nullptr;
    Button *product_setup_continue_button = nullptr;
    FileDialog *authoring_root_dialog = nullptr;
    String selected_authoring_root;
    bool product_setup_complete = false;

    TabContainer *mission_section_tabs = nullptr;
    LineEdit *global_search_edit = nullptr;
    ItemList *global_search_result_list = nullptr;
    Label *global_search_info_label = nullptr;
    Timer *global_search_debounce_timer = nullptr;
    Vector<GlobalSearchResult> global_search_results;
    void _refresh_global_search(const String &p_query = String());
    void _global_search_query_changed(const String &p_query);
    void _global_search_debounce_timeout();
    void _global_search_submitted(const String &p_query);
    void _global_search_clear();
    void _global_search_find_selected_references();
    void _global_search_open_query(const String &p_query, const String &p_context);
    void _global_search_result_activated(int p_item_index);
    void _global_search_collect_scene(Node *p_root, Node *p_node, const String &p_query_lower);

    // R37 product revision: one fail-closed cross-surface navigator over the
    // existing canonical scene/source/Problems authorities. No second reference model.
    Node *_mission_navigation_selected_node() const;
    String _mission_navigation_stable_ref(Node *p_node) const;
    bool _mission_navigation_select_node(Node *p_target, const String &p_surface = String());
    void _mission_navigation_to_events();
    void _mission_navigation_to_3d();
    void _mission_navigation_to_source();
    void _mission_navigation_find_references();
    void _mission_navigation_to_problems();
    void _activate_mission_task_tab(const String &p_title);
    void _register_mission_commands();
    void _unregister_mission_commands();
    void _command_focus_global_search();
    void _command_toggle_mission_guides();
    bool _select_bundle_search_target(const GlobalSearchResult &p_result);

    struct MissionACProblem {
        String severity;
        String message;
        int source_offset = -1;
        int source_end_offset = -1; // R40: exclusive end only when backed by an exact importer span.
        String target_ref;
    };

    // R44: presentation-only inventory of exact raw calls already retained by the
    // canonical lossless AC parser. This is not a second RawCommand IR/backend.
    struct MissionACRawCall {
        String function;
        String receiver;
        String exact_text;
        String argument_summary;
        int source_offset = -1;
        int source_end_offset = -1;
        int identity_ordinal = 0;
    };

    // R36R31: Mission AC product workspace reusing Godot ScriptEditor/CodeTextEditor.
    Control *mission_ac_workspace = nullptr;
    CodeTextEditor *mission_ac_code_editor = nullptr;
    Label *mission_ac_mode_label = nullptr;
    Label *mission_ac_path_label = nullptr;
    Label *mission_ac_status_label = nullptr;
    Label *mission_ac_signature_label = nullptr;
    Button *mission_ac_diff_button = nullptr;
    Button *mission_ac_go_visual_button = nullptr;
    Button *mission_ac_go_source_button = nullptr;
    Label *mission_ac_ownership_label = nullptr;
    Button *mission_ac_enter_expert_button = nullptr;
    Button *mission_ac_discard_expert_button = nullptr;
    Button *mission_ac_export_expert_button = nullptr;
    ItemList *mission_ac_problem_list = nullptr;
    ItemList *mission_ac_raw_call_list = nullptr;
    Label *mission_ac_raw_call_detail_label = nullptr;
    Button *mission_ac_raw_call_focus_button = nullptr;
    Button *mission_ac_raw_call_edit_button = nullptr;
    ItemList *mission_ac_diff_list = nullptr;
    TabContainer *mission_ac_diff_tabs = nullptr;
    CodeEdit *mission_ac_diff_before_editor = nullptr;
    CodeEdit *mission_ac_diff_after_editor = nullptr;
    CodeEdit *mission_ac_diff_unified_editor = nullptr;
    Label *mission_ac_diff_review_label = nullptr;
    Button *mission_ac_diff_continue_export_button = nullptr;
    Vector<MissionACProblem> mission_ac_problems;
    Vector<MissionACRawCall> mission_ac_raw_calls;
    int mission_ac_raw_call_selected = -1;
    Vector<int> mission_ac_diff_lines;
    bool mission_ac_export_review_ready = false;
    String mission_ac_export_review_mode;
    String mission_ac_export_review_signature;
    String mission_ac_current_text;
    Vector<Control *> mission_ac_stock_script_controls;
    uint64_t mission_ac_loaded_project_id = 0;
    int mission_ac_last_main_screen_index = -1;

    // Authoring Suite POC R1: Godot-first map source authoring. Map and Mission
    // remain separate scene/source authorities inside one editor process.
    Label *suite_map_info_label = nullptr;
    OptionButton *suite_map_native_profile = nullptr;
    LineEdit *suite_map_native_filter = nullptr;
    OptionButton *suite_map_native_category = nullptr;
    Button *suite_scan_native_catalog = nullptr;
    Array suite_native_catalog_entries;
    LineEdit *suite_map_asset_filter = nullptr;
    OptionButton *suite_map_asset_category = nullptr;
    OptionButton *suite_map_asset_library = nullptr;
    Label *suite_map_asset_details_label = nullptr;
    LineEdit *suite_map_terrain_navigation_group = nullptr;
    uint64_t suite_map_asset_library_map_instance_id = 0;
    FileDialog *suite_my_assets_export_dialog = nullptr;
    FileDialog *suite_my_assets_import_dialog = nullptr;
    String suite_my_assets_export_asset_id;
    uint64_t suite_my_assets_export_map_instance_id = 0;
    uint64_t suite_my_assets_job_pid = 0;
    uint64_t suite_my_assets_job_map_instance_id = 0;
    uint64_t suite_my_assets_job_started_usec = 0;
    String suite_my_assets_job_mode;
    String suite_my_assets_job_receipt;
    String suite_my_assets_job_fingerprint;
    String suite_my_assets_job_authoring_root;
    uint64_t suite_my_assets_job_placement_instance_id = 0;
    String suite_my_assets_job_original_asset_id;
    // Map revision builds can take minutes. Keep the retained R82 writer in a
    // child process and read only its bounded, atomic completion receipt.
    uint64_t suite_map_build_job_pid = 0;
    uint64_t suite_map_build_job_map_instance_id = 0;
    String suite_map_build_job_receipt;
    String suite_map_build_job_authoring_root;
    bool suite_map_build_job_mixed_e2 = false;
    String suite_mixed_e2_inspected_workspace;
    FileDialog *suite_native_census_dialog = nullptr;
    LineEdit *suite_native_census_filter = nullptr;
    OptionButton *suite_native_census_status = nullptr;
    ItemList *suite_native_census_list = nullptr;
    Label *suite_native_census_details = nullptr;
    Array suite_native_census_items;
    String suite_native_census_source;
    ItemList *suite_map_problems_list = nullptr;
    FileDialog *suite_legacy_r82_preflight_dialog = nullptr;
    FileDialog *suite_fmep_paint_request_dialog = nullptr;
    uint64_t suite_fmep_paint_request_map_instance_id = 0;
    String suite_fmep_paint_request_asset_id;
    FileDialog *suite_fmep_paint_attach_dialog = nullptr;
    uint64_t suite_fmep_paint_attach_map_instance_id = 0;
    String suite_fmep_paint_attach_asset_id;
    Label *suite_legacy_r82_preflight_label = nullptr;
    LineEdit *suite_legacy_r82_terrain_nav_group = nullptr;
    Label *suite_map_validation_label = nullptr;
    Label *suite_map_fresh_navmesh_label = nullptr;
    CheckButton *suite_map_fresh_navmesh_preview_toggle = nullptr;
    bool suite_surface_placement_armed = false;
    uint64_t suite_surface_placement_map_id = 0;
    String suite_surface_placement_asset_id;
    FileDialog *suite_map_scene_dialog = nullptr;
    String last_mission_scene_path;
    EDF6MapProject3D *_suite_find_map_project(Node *p_root) const;
    void _suite_refresh_map_page();
    void _suite_editor_scene_changed(Node *p_scene_root);
    void _suite_link_active_mission_map_scene();
    bool _suite_mission_workspace_for_navigation(Node *p_scene_root, EDF6MissionProject3D *p_mission, EDF6MapToolsWorkspace::Workspace &r_workspace, String &r_error) const;
    void _suite_map_scene_selected(const String &p_path);
    void _suite_open_bound_map_scene();
    void _suite_back_to_last_mission();
    void _suite_refresh_map_asset_library();
    void _suite_filter_map_asset_library(const String &p_filter);
    void _suite_map_asset_category_changed(int p_index);
    void _suite_update_map_asset_details(int p_index);
    void _suite_edit_selected_map_asset();
    void _suite_set_selected_map_asset_advanced_profile(const String &p_profile);
    void _suite_compile_published_field();
    void _suite_choose_fmep_paint_request();
    void _suite_fmep_paint_request_selected(const String &p_path);
    void _suite_choose_fmep_paint_attachment();
    void _suite_fmep_paint_attachment_selected(const String &p_path);
    void _suite_select_catalog_asset_placements();
    void _suite_choose_my_assets_export();
    void _suite_choose_my_assets_import();
    void _suite_my_assets_export_parent_selected(const String &p_dir);
    void _suite_my_assets_import_dir_selected(const String &p_dir);
    void _suite_start_my_assets_job(const String &p_mode, const String &p_capsule_dir, const String &p_export_asset_id);
    void _suite_poll_my_assets_job();
    void _suite_choose_native_census();
    void _suite_native_census_selected(const String &p_path);
    void _suite_filter_native_census(const String &p_filter);
    void _suite_native_census_status_changed(int p_index);
    void _suite_native_census_item_selected(int p_index);
    void _suite_map_problem_selected(int p_item_index);
    void _suite_append_map_diagnostics(const Dictionary &p_report);
    void _suite_choose_legacy_r82_preflight();
    void _suite_legacy_r82_preflight_selected(const String &p_path);
    void _suite_create_map_source();
    void _suite_edit_map_source_settings();
    void _suite_add_terrain_box();
    void _suite_add_static_box();
    void _suite_reload_native_profile_catalog();
    void _suite_filter_native_profile_options(const String &p_text = String());
    void _suite_native_profile_category_changed(int p_index);
    void _suite_scan_native_game_catalog();
    bool _ensure_native_profile_materialized(const String &p_profile_key, String *r_error = nullptr);
    void _suite_add_native_prop();
    void _suite_add_shared_map_asset(bool p_terrain);
    void _suite_add_static_scatter();
    void _suite_set_scatter_bounds_from_selection();
    void _suite_add_building_stack();
    void _suite_add_grass_region();
    void _suite_add_grass_region_from_selection();
    void _suite_add_collapse_group();
    void _suite_add_collapse_group_from_selection();
    void _suite_add_collapse_link_from_selection();
    void _suite_place_shared_map_asset();
    void _suite_arm_surface_placement();
    void _suite_place_shared_map_asset_at(EDF6MapProject3D *p_map, Node *p_scene_root, EDF6MapAssetDefinition *p_asset, const Vector3 *p_world_position);
    void _suite_duplicate_map_placement();
    void _suite_delete_selected_map_placements();
    void _suite_select_invalid_map_placement_ids();
    void _suite_repair_selected_map_placement_ids();
    void _suite_replace_selected_static_placements();
    void _suite_select_shared_asset_placements();
    void _suite_set_selected_terrain_navigation_group();
    void _suite_make_selected_asset_unique();
    void _suite_edit_selected_geometry_in_bforartists();
    void _suite_validate_map_source();
    bool _suite_write_map_source_json(String &r_path, String &r_error);
    void _suite_export_map_source();
    void _suite_build_map_source();
    void _suite_build_mixed_fmep_offline_e2();
    void _suite_build_map_source_internal(bool p_mixed_e2);
    void _suite_inspect_latest_mixed_e2();
    void _suite_preview_mixed_e2_transient();
    void _suite_clear_mixed_e2_transient();
    void _suite_preview_latest_built_map();
    void _suite_poll_map_build_job();

    // Primary Map Tools workspace workflow (R21).
    Label *workspace_path_label = nullptr;
    Label *workspace_info_label = nullptr;
    OptionButton *vanilla_map_family_option = nullptr;
    Label *vanilla_map_family_info_label = nullptr;
    Vector<String> vanilla_map_families;
    FileDialog *workspace_dir_dialog = nullptr;
    FileDialog *workspace_locator_dialog = nullptr;
    String selected_workspace_manifest;
    Node *active_workspace_root = nullptr;
    Node *active_field_descriptor = nullptr;
    uint64_t last_edited_scene_instance_id = 0;
    bool workspace_rebuild_in_progress = false;

    // Direct Native Map workflow.
    Button *open_native_map_button = nullptr;
    Button *choose_native_fmb_button = nullptr;
    FileDialog *native_mac_dialog = nullptr;
    FileDialog *native_rab_dialog = nullptr;
    FileDialog *native_fmb_dialog = nullptr;
    String pending_native_mac_path;
    String pending_native_rab_path;
    PackedStringArray pending_native_fmb_paths;
    Node *active_native_map_context = nullptr;
    Label *native_map_info_label = nullptr;
    // K8: native MAC transform editor. Changes remain scene-owned JSON sidecars;
    // the source MAC and MAPO are never written by the editor plugin.
    Control *native_placement_panel = nullptr;
    OptionButton *native_placement_selector = nullptr;
    SpinBox *native_placement_position[3] = { nullptr, nullptr, nullptr };
    SpinBox *native_placement_rotation[3] = { nullptr, nullptr, nullptr };
    Label *native_placement_status = nullptr;
    FileDialog *native_placement_export_dialog = nullptr;
    void _native_placement_refresh(bool p_rebuild_list = true);
    void _native_placement_select(int p_item);
    void _native_placement_picked(Object *p_context, int p_index);
    void _native_placement_apply();
    void _native_placement_revert();
    void _native_placement_focus();
    void _native_placement_export();
    void _native_placement_export_selected(const String &p_path);
    void _native_placement_after_undo_redo();
    void _native_placement_record_undo(EDF6NativeMapContext3D *p_ctx, const Array &p_before, const String &p_before_sha, const String &p_action);

    // Source-bound native Field XYZ edits in the existing Map panel.
    // The preview is transient. Individual saved actions may be queued to write
    // an atomic FMB batch only when all source/companion receipts still match.
    Control *native_field_panel = nullptr;
    OptionButton *native_field_selector = nullptr;
    SpinBox *native_field_wrapper = nullptr;
    SpinBox *native_field_vertex = nullptr;
    int native_field_loaded_placement = -1;
    int native_field_loaded_wrapper = -1;
    int native_field_loaded_vertex = -1;
    SpinBox *native_field_xyz[3] = { nullptr, nullptr, nullptr };
    // Explicit writer options; both stay OFF for source-compatible default output.
    CheckButton *native_field_rebuild_normals_toggle = nullptr;
    CheckButton *native_field_rebuild_bbox_toggle = nullptr;
    CheckButton *native_field_patch_mad_collision_toggle = nullptr;
    Label *native_field_status = nullptr;
    FileDialog *native_field_intent_dialog = nullptr;
    FileDialog *native_field_output_dialog = nullptr;
    String native_field_last_intent_path;
    String native_field_last_intent_sha256;
    String native_field_last_fmb_path;
    String native_field_last_source_sha256;
    String native_field_last_mac_path;
    int native_field_last_placement = -1;
    Array native_field_queued_actions;
    String native_field_queue_source_sha256;
    String native_field_queue_source_fmb_path;
    bool native_field_batch_output_pending = false;
    void _native_field_refresh(EDF6NativeMapContext3D *p_ctx);
    void _native_field_source_selected(int p_item);
    void _native_field_load_vertex();
    void _native_field_revert_preview();
    void _native_field_export();
    void _native_field_export_selected(const String &p_path);
    void _native_field_write_fmb();
    void _native_field_write_fmb_batch();
    void _native_field_queue_matching_owners();
    void _native_field_open_output_dialog();
    void _native_field_clear_batch();
    void _native_field_write_fmb_selected(const String &p_path);


    // Primary source/catalog workflow.
    Label *game_dir_label = nullptr;
    Label *loose_dir_label = nullptr;
    LineEdit *catalog_filter_edit = nullptr;
    ItemList *catalog_list = nullptr;
    Label *catalog_info_label = nullptr;
    FileDialog *game_dir_dialog = nullptr;
    FileDialog *loose_dir_dialog = nullptr;
    String selected_game_dir;
    String selected_loose_dir;
    ObjectID folders_dialog_id;
    ObjectID open_map_dialog_id;
    ObjectID new_map_dialog_id;
    Vector<CatalogArchive> catalog_archives;
    Vector<CatalogItem> catalog_items;
    Vector<int> catalog_visible_indices;

    // Direct resource/debug workflow retained from R19.
    Label *fmb_path_label = nullptr;
    Label *rab_path_label = nullptr;
    LineEdit *field_stem_edit = nullptr;
    LineEdit *color_entry_edit = nullptr;
    LineEdit *normal_entry_edit = nullptr;
    LineEdit *cpk_path_edit = nullptr;
    LineEdit *rab_cpk_path_edit = nullptr;
    LineEdit *cpk_fmb_stem_edit = nullptr;
    LineEdit *cpk_rab_stem_edit = nullptr;
    LineEdit *cpk_fmb_virtual_edit = nullptr;
    LineEdit *cpk_rab_virtual_edit = nullptr;
    FileDialog *fmb_dialog = nullptr;
    FileDialog *rab_dialog = nullptr;
    FileDialog *cpk_dialog = nullptr;
    FileDialog *rab_cpk_dialog = nullptr;
    String selected_fmb_path;
    String selected_rab_path;

    Node *active_preview_root = nullptr;


    struct BundleMapWorkspaceRef {
        String project_id;
        String display_name;
        String map_family;
        String manifest_path;
        String manifest_sha256;
        String authoring_scene_path;
        Vector<String> runtime_paths;
    };

    // R33 Bundle Project V1: project-centric authoring above the existing per-mission scene/compiler layer.
    Tree *bundle_tree = nullptr;
    Label *bundle_info_label = nullptr;
    Label *bundle_selection_label = nullptr;
    ItemList *bundle_map_coverage_items = nullptr;
    Label *bundle_map_coverage_summary = nullptr;
    LineEdit *bundle_id_edit = nullptr;
    LineEdit *bundle_name_edit = nullptr;
    LineEdit *bundle_version_edit = nullptr;
    LineEdit *bundle_author_edit = nullptr;
    LineEdit *bundle_pack_id_edit = nullptr;
    LineEdit *bundle_pack_name_edit = nullptr;
    TextEdit *bundle_pack_description_edit = nullptr;
    LineEdit *bundle_mode_config_source_edit = nullptr;
    LineEdit *bundle_mode_config_slot_edit = nullptr;
    LineEdit *bundle_asset_id_edit = nullptr;
    LineEdit *bundle_asset_runtime_edit = nullptr;
    LineEdit *bundle_asset_source_edit = nullptr;
    OptionButton *bundle_asset_distribution = nullptr;
    OptionButton *bundle_map_workspace_picker = nullptr;
    OptionButton *bundle_mission_move_target_picker = nullptr;
    Button *mission_destructive_map_change_button = nullptr;
    FileDialog *bundle_new_dialog = nullptr;
    FileDialog *bundle_open_dialog = nullptr;
    FileDialog *bundle_output_dialog = nullptr;
    FileDialog *bundle_map_workspace_dialog = nullptr;
    ConfirmationDialog *bundle_limits_dialog = nullptr;
    Label *bundle_limits_label = nullptr;
    Label *bundle_limits_warning = nullptr;
    Vector<SpinBox *> bundle_limits_spins; // BUNDLE_LIMIT_COLUMNS per difficulty
    int bundle_limits_drop_width[EDF6BundleProject::DIFFICULTY_COUNT] = {}; // highest minus lowest, the same in every mission
    FileDialog *bundle_mode_config_dialog = nullptr;
    String selected_bundle_project_path;
    EDF6BundleProject::Project bundle_project;
    Vector<BundleMapWorkspaceRef> bundle_map_workspaces;
    bool bundle_project_loaded = false;
    int bundle_output_operation = 0; // 1=current pack build, 2=bundle build, 3=publish
    bool mission_destructive_map_change_armed = false;
    bool create_mission_from_bundle_selection = false;
    String mission_destructive_target_project_id;
    String mission_destructive_target_family;
    String mission_destructive_target_manifest_sha;

    // R36R42: custom Mission Studio mutations join Godot's native editor Undo/Redo.
    Dictionary _capture_storage_state(Object *p_object) const;
    void _register_storage_undo(const String &p_action, Object *p_object, const Dictionary &p_before);
    void _register_multi_storage_undo(const String &p_action, const Vector<Object *> &p_objects, const Vector<Dictionary> &p_before);
    void _register_added_node_undo(const String &p_action, Node *p_parent, Node *p_node, Node *p_owner);
    void _register_added_node_at_index_undo(const String &p_action, Node *p_parent, Node *p_node, Node *p_owner, int p_index);
    void _register_added_node_with_storage_undo(const String &p_action, Node *p_parent, Node *p_node, Node *p_owner, Object *p_storage_object, const Dictionary &p_before);
    void _register_added_nodes_undo(const String &p_action, const Vector<Node *> &p_parents, const Vector<Node *> &p_nodes, Node *p_owner);
    void _register_added_nodes_with_storage_undo(const String &p_action, const Vector<Node *> &p_parents, const Vector<Node *> &p_nodes, Node *p_owner, Object *p_storage_object, const Dictionary &p_before);
    void _mission_restore_owner_recursive(Node *p_node, Node *p_owner);
    void _mission_after_undo_redo();
    bool _bundle_restore_snapshot_json(const String &p_json, bool p_sync_registry = true);
    void _bundle_restore_snapshot_with_registry(const String &p_json, const String &p_registry_text, bool p_registry_existed);
    void _register_bundle_snapshot_undo(const String &p_action, const String &p_before_json);
    void _register_bundle_snapshot_undo_with_registry(const String &p_action, const String &p_before_json, const String &p_before_registry_text, bool p_before_registry_existed);

    void _bundle_new_project();
    void _bundle_create_selected(const String &p_path);
    void _bundle_open_project();
    void _bundle_open_selected(const String &p_path);
    bool _bundle_save();
    void _bundle_save_pressed();
    void _bundle_apply_settings();
    void _bundle_refresh_tree();
    void _bundle_tree_selected();
    void _bundle_choose_mode_config();
    void _bundle_mode_config_selected(const String &p_path);
    void _bundle_edit_limits();
    void _bundle_limits_campaign_values(const String &p_action);
    void _bundle_limits_set_drop(int p_row, int p_first, int p_last, int p_width);
    void _bundle_limits_drop_changed(double p_value, int p_row, int p_column);
    void _bundle_limits_confirmed();
    int _bundle_selected_pack_index() const;
    bool _bundle_selected_indices(int &r_pack, int &r_mission, int &r_asset, String &r_kind) const;
    void _bundle_add_pack();
    void _bundle_add_current_mission();
    void _bundle_open_selected_mission_scene();
    void _bundle_refresh_selected_mission_from_scene();
    void _bundle_remove_selected();
    void _bundle_move_mission(int p_delta);
    void _bundle_move_mission_up();
    void _bundle_move_mission_down();
    void _bundle_move_mission_to_pack();
    void _bundle_move_pack(int p_delta);
    void _bundle_move_pack_up();
    void _bundle_move_pack_down();
    void _bundle_select_tree_pack_or_mission(const String &p_pack_id, const String &p_scene_path = String());
    void _bundle_add_asset();
    void _bundle_add_map_workspace();
    void _bundle_add_map_workspace_default();
    void _bundle_add_active_mission_map_workspace();
    void _bundle_add_map_workspace_selected(const String &p_path);
    String _bundle_map_registry_path() const;
    bool _bundle_map_registry_load(String &r_error);
    bool _bundle_map_registry_save(String &r_error) const;
    void _bundle_map_registry_refresh_ui();
    void _bundle_map_registry_upsert(const EDF6MapToolsWorkspace::Workspace &p_workspace);
    void _bundle_bind_active_mission_to_selected_map();
    void _bundle_create_mission_on_selected_map();
    void _bundle_open_selected_map_scene();
    bool _bundle_validate_custom_map_coverage(String &r_error, const String &p_only_pack_id, const EDF6BundleProject::Project *p_candidate = nullptr) const;
    void _bundle_validate();
    void _bundle_preview_map_coverage();
    void _bundle_coverage_item_activated(int p_index);
    void _bundle_choose_current_pack_build();
    void _bundle_choose_build();
    void _bundle_choose_publish();
    void _bundle_output_dir_selected(const String &p_path);
    bool _bundle_current_source_signature(String &r_signature, String &r_error) const;

    // R24 first real mission-authoring vertical slice.
    Label *mission_info_label = nullptr;
    SpinBox *mission_enemy_count_spin = nullptr;
    SpinBox *wave_builder_count_spin = nullptr;
    // OPT8: contextual, source-proven, one-selection authoring actions.
    // Produces canonical Event/Action/Factor nodes; no new runtime schema.
    OptionButton *quick_configure_mode = nullptr;
    // OPT15 / HF5.29: selection-first object UX. The controls below are only a
    // contextual projection over the existing canonical Mission nodes; they do
    // not introduce a second data model or runtime path.
    Label *ux_home_status_label = nullptr;
    Label *ux_home_health_label = nullptr;
    Label *ux_home_next_step_label = nullptr;
    bool ux_preflight_recorded = false;
    String ux_preflight_state;
    uint64_t ux_preflight_generation = 0;
    uint64_t ux_preflight_project_instance = 0;
    bool ux_build_recorded = false;
    uint64_t ux_build_generation = 0;
    uint64_t ux_build_project_instance = 0;
    bool ux_problem_scan_recorded = false;
    bool mission_commands_registered = false;
    uint64_t ux_problem_scan_generation = 0;
    uint64_t ux_problem_scan_project_instance = 0;
    OptionButton *ux_quick_add_type = nullptr;
    Label *ux_selected_object_title = nullptr;
    Label *ux_selected_object_summary = nullptr;
    Label *ux_behavior_help = nullptr;
    Control *ux_generator_slot_row = nullptr;
    Control *ux_route_row = nullptr;
    OptionButton *ux_route_picker = nullptr;
    Control *ux_area_row = nullptr;
    OptionButton *ux_area_picker = nullptr;
    Control *ux_route_edit_panel = nullptr;
    OptionButton *ux_route_next_picker = nullptr;
    Control *ux_route_next_row = nullptr;
    Button *mission_route_point_button = nullptr;
    Control *ux_lifecycle_panel = nullptr;
    // OPT12: one canonical object-centric Event/Registration workspace. The
    // existing Event Graph remains the only execution topology authority.
    SpinBox *opt12_generator_slot = nullptr;
    OptionButton *opt12_bound_action = nullptr;
    OptionButton *opt12_activation_event = nullptr;
    Label *opt12_lifecycle_status = nullptr;

    // OPT9: user-local parameter templates (not duplicate mission objects) and
    // selected-object diagnostics. The model/AC compiler remains authoritative.
    LineEdit *opt9_template_name = nullptr;
    OptionButton *opt9_template_picker = nullptr;
    Label *opt9_selected_checks = nullptr;
    // OPT14: explicit stable-ID rename. Inspector edits remain available, but this
    // operation is the reference-safe path for generated mission semantic IDs.
    LineEdit *mission_safe_rename_edit = nullptr;
    uint64_t opt9_last_selected_instance = 0;
    uint64_t opt9_last_scene_instance = 0;

    FileDialog *mission_build_dir_dialog = nullptr;
    FileDialog *mission_ac_import_dialog = nullptr;
    FileDialog *mission_ac_patch_export_dialog = nullptr;
    FileDialog *mission_ac_expert_export_dialog = nullptr;
    FileDialog *mission_rmpa_import_dialog = nullptr;
    FileDialog *mission_rmpa_patch_export_dialog = nullptr;
    String selected_mission_build_parent;
    bool mission_ui_syncing = false;

    // R26 authoring UX, promoted in R36R35 to a first-class Assets workspace and now hosted in the persistent dock.
    Control *mission_assets_workspace = nullptr;
    Vector<Control *> mission_assets_stock_controls;
    Label *mission_assets_title = nullptr;
    Control *mission_asset_buttons = nullptr;
    LineEdit *mission_asset_filter_edit = nullptr;
    OptionButton *mission_asset_category_option = nullptr;
    ItemList *mission_asset_list = nullptr;
    Label *mission_asset_info_label = nullptr;
    Label *mission_asset_preview_label = nullptr;
    OptionButton *mission_asset_add_kind_option = nullptr;
    Button *mission_asset_add_button = nullptr;
    String assetlib_original_button_text;
    Vector<MissionAssetItem> mission_asset_items;
    Vector<int> mission_asset_visible_indices;
    Vector<String> mission_asset_recent_paths;

    LineEdit *mission_dialogue_filter_edit = nullptr;
    LineEdit *mission_dialogue_custom_key_edit = nullptr;
    OptionButton *mission_dialogue_domain_option = nullptr;
    ItemList *mission_dialogue_list = nullptr;
    Label *mission_dialogue_info_label = nullptr;
    Label *mission_dialogue_detail_label = nullptr;
    Button *mission_dialogue_apply_button = nullptr;
    Vector<MissionDialogueUsageItem> mission_dialogue_items;
    HashMap<String, String> mission_voice_lines[5]; // voice key -> "speaker  |  text"; EN, JA, CN, SC, KR
    Vector<int> mission_dialogue_visible_indices;
    int mission_dialogue_scanned_missions = 0;
    int mission_dialogue_parse_failures = 0;
    int mission_dialogue_dynamic_usages = 0;
    LineEdit *mission_audio_filter_edit = nullptr;
    LineEdit *mission_audio_custom_key_edit = nullptr;
    OptionButton *mission_audio_domain_option = nullptr;
    ItemList *mission_audio_list = nullptr;
    Label *mission_audio_info_label = nullptr;
    Label *mission_audio_detail_label = nullptr;
    Button *mission_audio_apply_button = nullptr;
    Vector<MissionAudioUsageItem> mission_audio_items;
    Vector<int> mission_audio_visible_indices;
    int mission_audio_scanned_missions = 0;
    int mission_audio_parse_failures = 0;
    int mission_audio_dynamic_usages = 0;
    GraphEdit *mission_graph_edit = nullptr;
    Label *mission_flow_summary_label = nullptr;
    Label *mission_preflight_label = nullptr;
    bool mission_graph_syncing = false;

    // R36R36: first-class Events main workspace. It remains the graph authoring view
    // over the existing mission event IR; the persistent Assets shelf uses the old dock slot.
    Control *mission_events_workspace = nullptr;
    Vector<Control *> mission_events_stock_controls;
    GraphEdit *mission_events_graph_edit = nullptr;
    LineEdit *mission_event_filter_edit = nullptr;
    Timer *mission_event_filter_debounce_timer = nullptr;
    Label *mission_event_filter_info_label = nullptr;
    ItemList *mission_event_flow_list = nullptr;
    ItemList *mission_event_timeline_list = nullptr;
    ItemList *mission_event_problem_list = nullptr;
    Label *mission_event_selection_label = nullptr;
    Label *mission_event_timing_label = nullptr;
    Label *mission_event_timeline_label = nullptr;
    String game_original_button_text;
    uint64_t mission_events_last_selected_id = 0;

    // R36R37: first-class whole-product Problems + Build/Test workspace. Reuses
    // the upstream CanvasItemEditor/2D host in product mode; Developer UI restores
    // the stock 2D editor. Diagnostics are views over canonical compiler/importer
    // authority rather than a second validator/backend.
    struct BuildProblem {
        String severity;
        String domain;
        String message;
        String phase;
        String remediation;
        String technical_details;
        String target_surface;
        String stable_reference;
        int source_offset = -1;
        int source_end_offset = -1; // R40: exclusive end; -1 means point/no proven range.
        String target_ref;
    };
    Control *mission_build_test_workspace = nullptr;
    Vector<Control *> mission_build_test_stock_controls;
    ItemList *mission_build_problem_list = nullptr;
    LineEdit *mission_build_problem_filter = nullptr;
    Label *mission_build_problem_details = nullptr;
    Vector<int> mission_build_visible_problem_indices;
    int mission_build_selected_problem_index = -1;
    uint64_t mission_events_problems_scene_instance = 0;
    Label *mission_build_summary_label = nullptr;
    Label *mission_build_mode_label = nullptr;
    Label *mission_build_evidence_label = nullptr;
    Button *mission_build_primary_button = nullptr;
    Button *mission_build_review_diff_button = nullptr;
    Button *mission_build_rmpa_button = nullptr;
    Button *mission_test_button = nullptr;
    Button *mission_test_finish_button = nullptr;
    Button *mission_test_abort_button = nullptr;
    Button *mission_test_recover_button = nullptr;
    Button *mission_test_copy_session_button = nullptr;
    FileDialog *mission_mod_platform_dialog = nullptr;
    String selected_mod_platform_root;
    String mission_test_session_file;
    String mission_test_last_session_file;
    String last_published_bundle_root;
    String last_published_bundle_source_signature;
    String last_published_bundle_output_signature;
    String canvas_original_button_text;
    Vector<BuildProblem> mission_build_problems;
    // NB-2.5: refusals of the last Build Map Copy; kept across Validate until the next copy build.
    Vector<BuildProblem> native_build_problems;
    BuildProblem mission_latest_product_error;
    bool mission_latest_product_error_valid = false;

    // R36R43: reference-safe same-project Generated mission clipboard.
    Array mission_safe_clipboard;
    uint64_t mission_safe_clipboard_project_instance = 0;

    // R15H55: portable Generated-mode compound recipes reuse Copy/Paste serialization.
    // Internal copied references are remapped; external references remain explicit for Preflight.
    Array mission_recipe_pending_templates;
    FileDialog *mission_recipe_export_dialog = nullptr;
    FileDialog *mission_recipe_import_dialog = nullptr;

    // R36R44: Godot scene dirty state remains authoritative; Mission Studio adds
    // non-destructive periodic crash-recovery snapshots and explicit recovery-copy export.
    Timer *mission_recovery_timer = nullptr;
    Label *mission_recovery_status_label = nullptr;
    FileDialog *mission_recovery_export_dialog = nullptr;
    uint64_t mission_recovery_generation = 0;
    uint64_t mission_document_change_generation = 0;
    uint64_t mission_recovery_saved_change_generation = 0;
    String mission_recovery_last_snapshot;
    String mission_recovery_last_manifest;

    // R36R48: one explicit editable-project compatibility/migration policy.
    // Output/package schemas, source bindings and Map Studio workspaces remain external contracts.
    Label *mission_migration_status_label = nullptr;
    Button *mission_migration_upgrade_button = nullptr;
    Button *mission_migration_export_button = nullptr;
    FileDialog *mission_migration_export_dialog = nullptr;
    String mission_migration_last_backup;
    String mission_migration_last_manifest;
    int _mission_editable_schema_version(EDF6MissionProject3D *p_project, String &r_state, String &r_detail) const;
    bool _mission_project_schema_allows_output(EDF6MissionProject3D *p_project, String &r_error) const;
    String _mission_migration_key(EDF6MissionProject3D *p_project) const;
    String _mission_migration_latest_backup(EDF6MissionProject3D *p_project) const;
    bool _mission_migration_backup(EDF6MissionProject3D *p_project, String &r_backup_path, String &r_manifest_path, String &r_error);
    void _mission_project_compatibility_refresh();
    void _mission_project_check_compatibility();
    void _mission_project_upgrade_legacy();
    void _mission_migration_export_backup();
    void _mission_migration_export_selected(const String &p_path);

    String _mission_recovery_key(EDF6MissionProject3D *p_project) const;
    String _mission_recovery_snapshot_path(EDF6MissionProject3D *p_project) const;
    String _mission_recovery_manifest_path(EDF6MissionProject3D *p_project) const;
    bool _mission_recovery_write(bool p_manual, String &r_error);
    bool _archive_mission_scene(Node *p_root, const String &p_reason, String &r_error, const String &p_snapshot = String());
    void _checkpoint_mission(Node *p_root, const String &p_reason);
    void _show_mission_history();
    void _restore_history(ItemList *p_list);
    void _show_mission_batch();
    void _apply_mission_batch(Array p_ids, bool p_events, OptionButton *p_mode, SpinBox *p_value);
    void _mission_recovery_tick();
    void _mission_recovery_snapshot_now();
    void _mission_recovery_export_copy();
    void _mission_recovery_export_selected(const String &p_path);
    void _mission_recovery_clear();
    void _mission_recovery_refresh_status();
    void _mission_note_document_changed(bool p_visualization_maybe_changed = false);
    void _mission_editor_history_changed();

    // R36R50 + OPT3: transient editor-only Mission 3D visualization. Normal
    // refresh is event-driven/debounced; a 60 s signature scan is safety-only.
    // The overlay is an internal child with no owner, so it is never serialized or compiled.
    Timer *mission_visualization_timer = nullptr;
    Timer *mission_visualization_debounce_timer = nullptr;
    Node3D *mission_visualization_root = nullptr;
    MeshInstance3D *mission_visualization_lines = nullptr;
    Button *mission_visualization_toggle_button = nullptr;
    bool mission_visualization_enabled = false;
    bool mission_visualization_dirty = true;
    uint32_t mission_visualization_signature = 0;
    void _mission_visualization_tick();
    void _mission_visualization_debounce_timeout();
    void _mission_visualization_mark_dirty();
    void _mission_visualization_toggled(bool p_enabled);
    void _mission_visualization_refresh_now();
    void _mission_visualization_root_exiting();
    void _clear_mission_visualization();
    uint32_t _mission_visualization_compute_signature(EDF6MissionProject3D *p_project) const;
    void _refresh_mission_visualization(bool p_force = false);

    Node *_find_mission_descriptor(Node *p_scene_root) const;
    void _create_first_playable_mission();
    void _choose_mission_build_dir();
    void _mission_build_dir_selected(const String &p_path);
    void _mission_enemy_count_changed(double p_value);
    bool _build_first_playable_mission(const String &p_output_parent);

    // R25 EDF6-native common mission authoring core.
    EDF6MissionProject3D *_find_full_mission_project(Node *p_scene_root) const;
    EDF6MissionEvent *_selected_full_mission_event() const;
    EDF6MissionEventRegistration *_selected_full_mission_registration() const;
    EDF6MissionEntity3D *_selected_full_mission_entity() const;
    Node *_selected_workspace_instance_proxy() const;
    EDF6MissionMapObjectReference3D *_find_map_object_reference_by_instance(EDF6MissionProject3D *p_project, const String &p_instance_id) const;
    void _add_or_rebind_map_object_reference();
    bool _validate_map_object_references(EDF6MissionProject3D *p_project, String &r_error, int &r_count) const;
    EDF6MissionEvent *_find_full_mission_event_by_id(EDF6MissionProject3D *p_project, const String &p_event_id) const;
    void _attach_mission_assets_workspace();
    void _set_mission_assets_workspace_product_mode(bool p_product_mode);
    FileDialog *mission_native_package_dialog = nullptr;
    void _choose_native_package();
    void _native_package_selected(const String &p_path);
    String _native_dependency_summary(const String &p_runtime_path = String()) const;
    int _indexed_game_paths(HashSet<String> &r_paths) const;
    PackedStringArray _bundle_missing_units() const;
    void _warn_missing_units();
    void _check_native_dependencies();
    bool _mission_asset_fresh(const MissionAssetItem &p_item, String &r_error) const;
    void _refresh_mission_asset_catalog();
    void _refresh_unit_preview_context(Node *p_scene_root);
    void _refresh_mission_asset_view(const String &p_filter = String());
    void _mission_asset_category_selected(int p_index);
    void _mission_asset_selected(int p_item_index);
    void _assign_selected_asset_primary();
    void _assign_selected_asset_secondary();
    void _add_selected_asset_to_mission();
    void _find_selected_asset_references();
    void _show_mission_analysis();
    void _analysis_select(int p_index, ItemList *p_list, Window *p_window);
    void _refresh_mission_dialogue_catalog();
    void _refresh_mission_dialogue_view(const String &p_filter = String());
    void _mission_dialogue_filter_changed(const String &p_text);
    void _mission_dialogue_domain_selected(int p_index);
    void _mission_dialogue_selected(int p_item_index);
    void _apply_selected_dialogue_key();
    void _apply_custom_dialogue_key();
    void _apply_dialogue_key_value(const String &p_key, const String &p_domain);
    void _find_selected_dialogue_key_references();
    void _add_sound_buttons(Control *p_row, bool p_audio);
    void _play_selected_sound(bool p_audio);
    void _play_sound(const String &p_domain, const String &p_key);
    void _stop_sound();
    void _refresh_mission_audio_catalog();
    void _refresh_mission_audio_view(const String &p_filter = String());
    void _mission_audio_filter_changed(const String &p_text);
    void _mission_audio_domain_selected(int p_index);
    void _mission_audio_selected(int p_item_index);
    void _apply_selected_audio_key();
    void _apply_custom_audio_key();
    void _apply_audio_key_value(const String &p_key, const String &p_domain);
    void _find_selected_audio_key_references();
    void _refresh_mission_graph();
    void _refresh_mission_flow_summary();
    void _run_mission_preflight();
    void _attach_mission_events_workspace();
    void _set_mission_events_workspace_product_mode(bool p_product_mode);
    void _refresh_mission_events_workspace();
    void _refresh_mission_event_view(const String &p_filter = String());
    void _mission_event_filter_changed(const String &p_text);
    void _mission_event_filter_debounce_timeout();
    void _mission_event_flow_selected(int p_item_index);
    void _mission_event_timeline_selected(int p_item_index);
    void _mission_event_problem_selected(int p_item_index);
    void _mission_events_graph_nodes_moved();
    void _sync_mission_event_selection_from_editor();
    void _select_mission_event_by_id(const String &p_event_id);
    void _attach_mission_build_test_workspace();
    void _set_mission_build_test_workspace_product_mode(bool p_product_mode);
    void _refresh_mission_build_test_workspace();
    void _collect_build_problems();
    void _merge_local_build_problems();
    void _refresh_mission_build_problem_rows(const String &p_filter = String());
    String _mission_build_problem_technical_text(int p_index) const;
    void _copy_mission_build_technical_details();
    void _mission_build_problem_selected(int p_item_index);
    void _build_test_preflight();
    void _build_test_primary_action();
    void _choose_mod_platform_root();
    void _mod_platform_root_selected(const String &p_path);
    bool _validate_mod_platform_bridge(String &r_error) const;
    bool _run_mod_platform_bridge(const String &p_action, const String &p_bundle_path, const String &p_session_file, String &r_output, int &r_exit_code, String &r_error) const;
    bool _mission_test_session_restored(const String &p_session_file) const;
    bool _mission_test_write_context(const Dictionary &p_session, String &r_error) const;
    bool _mission_test_session_report(const String &p_session_file, String &r_summary, String &r_details) const;
    void _copy_mission_test_session_details();
    void _mission_test_begin();
    void _mission_test_finish();
    void _mission_test_abort();
    void _mission_test_complete(const String &p_action);
    void _mission_test_recover();
    void _arrange_mission_graph();
    void _mission_graph_connection_request(const StringName &p_from_node, int p_from_port, const StringName &p_to_node, int p_to_port);
    void _mission_graph_disconnection_request(const StringName &p_from_node, int p_from_port, const StringName &p_to_node, int p_to_port);
    void _mission_graph_node_selected(Node *p_node);
    void _mission_graph_nodes_moved();
    void _create_full_mission_project();
    void _choose_existing_mission_ac();
    // NB-5.1/5.2 (edf6_vanilla_mission_open.cpp): vanilla missions from the indexed game CPKs.
    AcceptDialog *vanilla_mission_dialog = nullptr;
    LineEdit *vanilla_mission_filter_edit = nullptr;
    ItemList *vanilla_mission_list = nullptr;
    Vector<String> vanilla_mission_dirs;
    void _open_vanilla_mission_dialog();
    void _vanilla_mission_filter_changed(const String &p_text);
    void _vanilla_mission_activated(int p_index);
    void _vanilla_mission_confirmed();
    void _open_vanilla_mission_dir(const String &p_dir);
    void studio_open_game_mission(const String &p_dir) { _open_vanilla_mission_dir(p_dir); }
    String studio_mission_use_map_copy(const String &p_dir);
    String studio_mission_add_to_bundle();
    void _studio_mission_map_copy_chosen(const String &p_dir);
    void _studio_mission_action(const String &p_action);
    ObjectID mission_map_copy_dialog_id;
    // Corpus check: import, save as a scene, reopen and export without edits. Writes only into p_out_dir.
    Dictionary audit_mission_roundtrip(const String &p_ac_path, const String &p_out_dir);
    Dictionary audit_mission_edits(const String &p_ac_path, const String &p_out_dir, int p_per_kind);
    void _mission_ac_selected(const String &p_path);
    void _choose_mission_ac_patch_export();
    void _mission_ac_patch_export_selected(const String &p_path);
    void _choose_mission_rmpa_import();
    void _mission_rmpa_selected(const String &p_path);
    void _choose_mission_rmpa_patch_export();
    void _mission_rmpa_patch_export_selected(const String &p_path);
    void _add_common_enemy_group();
    void _add_common_friend_squad();
    void _add_common_route();
    void _add_common_area();
    void _add_mission_preset(const String &p_preset);
    void _add_preset_enemy_wave();
    void _add_preset_patrol_group();
    void _add_preset_ally_squad();
    void _add_preset_area_trigger();
    void _add_preset_clear_condition();
    void _add_preset_presentation_skeleton();
    void _add_preset_dlc2_startup();
    void _add_preset_nano_egg();
    void _add_preset_timeship_incoming();
    void _add_preset_anchor_incoming();
    void _add_periodic_generator_to_selected_host();
    void _quick_configure_selected();
    void _ux_refresh_home();
    void _ux_record_preflight(const String &p_state, EDF6MissionProject3D *p_project);
    void _ux_record_build(EDF6MissionProject3D *p_project);
    void _ux_open_author_for_selection();
    void _ux_open_workspace(const String &p_surface);
    void _ux_open_selected_in_inspector();
    void _ux_quick_add_selected();
    void _ux_refresh_selected_object_panel();
    void _ux_assign_selected_route();
    void _ux_go_to_selected_route();
    void _ux_assign_selected_area();
    void _ux_go_to_selected_area();
    void _add_route_point_after_selected();
    void _ux_route_add_next_link();
    void _ux_route_remove_next_link();
    void _ux_route_go_to_next_target();
    void _ux_apply_generator_slot_to_selected_hosts();
    void _opt12_refresh_bound_controls();
    void _opt12_open_bound_action();
    void _opt12_connect_bound_event();
    void _opt12_disconnect_bound_event();
    void _opt12_make_selected_independent();
    void _opt12_repair_bound_references();
    void _opt9_refresh_template_picker();
    void _opt9_save_selected_template();
    void _opt9_apply_selected_template();
    void _opt9_refresh_selected_checks();

    void _add_preset_reinforcement_alert();
    void _add_preset_direct_clear_exit();
    void _export_selection_as_recipe();
    void _mission_recipe_export_selected(const String &p_path);
    void _insert_mission_recipe();
    void _mission_recipe_import_selected(const String &p_path);
    void _add_wave_after_selected_event();
    void _add_final_wave_after_selected_event();
    void _add_wave_after_selected_event_internal(bool p_final_clear);
    void _benchmark_current_mission_performance();
    void _add_rmpa_spawn_point();
    void _duplicate_selected_rmpa_placement();
    void _toggle_selected_rmpa_enabled();
    void _set_selected_rmpa_enabled(bool p_enabled);
    void _set_selected_route_topology_linear();
    void _materialize_selected_route_explicit_topology();
    void _add_common_event();
    void _add_common_factor();
    void _duplicate_selected_registration();
    void _add_common_action();
    Dictionary _serialize_safe_mission_node(Node *p_node) const;
    Node *_instantiate_safe_mission_node(const Dictionary &p_data) const;
    bool _capture_safe_mission_selection(Array &r_templates);
    void _copy_safe_mission_selection();
    void _paste_safe_mission_selection();
    void _duplicate_safe_mission_selection();
    void _delete_safe_mission_selection();
    void _rename_selected_stable_id();
    void _batch_apply_common_settings();
    bool _paste_safe_mission_templates(const Array &p_templates, const String &p_action);
    bool _build_full_mission(const String &p_output_parent);

    void _open_3d_editor();
    void _apply_mission_studio_shell();
    void _restore_mission_studio_shell();
    void _set_developer_ui_visible(bool p_visible);
    void _apply_studio_layout(bool p_force);
    void _reset_studio_layout();
    bool _is_studio_drawer_dock(EditorDock *p_dock) const;
    void _collapse_studio_drawer();
    void _refresh_drawer_problems();
    void _drawer_problem_activated(int p_row);
    void _drawer_validate_problems();
    void _navigate_to_build_problem(int p_index);
    void _studio_build_top_bar();
    void _studio_attach_top_bar(bool p_product_mode);
    void _studio_apply_empty_scene_panel(bool p_product_mode);
    void _studio_attach_edf6_menu();
    void _studio_sync_tools_page();
    void _studio_apply_map_tools_context();
    void _studio_dedupe_tools();
    void _studio_edf6_menu_pressed(int p_id);
    void _studio_show_settings();
    void _studio_settings_visibility_changed();
    void _studio_fit_dock_width();
    void _studio_reorganize_pages();
    void _studio_dock_node_added(Node *p_node);
    void _studio_fit_dock_width_deferred();
    void _studio_set_mode(const String &p_mode);
    void _studio_sync_mode_from_editor();
    void _studio_update_mode_buttons();
    void _studio_apply_tool_filter();
    bool _studio_switch_to_document(bool p_map);
    void _studio_refresh_quick_build_bar();
    bool _studio_stage_test_ready(String &r_missing);
    void _studio_preflight_pressed();
    void _studio_build_pressed();
    void _studio_stage_pressed();
    Variant _studio_map_asset_drag_data(const Point2 &p_position);
    Variant _studio_mission_asset_drag_data(const Point2 &p_position);
    void _studio_begin_drag(const String &p_kind);
    void _studio_end_drag();
    bool _studio_drop_world_position(int p_viewport, const Point2 &p_position, Vector3 &r_world, String &r_surface);
    bool _studio_drop_can_drop(const Point2 &p_position, const Variant &p_data, int p_viewport);
    void _studio_drop(const Point2 &p_position, const Variant &p_data, int p_viewport);
    void _add_selected_asset_to_mission_at(const Vector3 *p_world_position);
    EditorPlugin::AfterGUIInput _studio_forward_viewport_menu(Camera3D *p_camera, const Ref<InputEvent> &p_event);
    void _studio_viewport_menu_id(int p_id);
    void _studio_snap_selected_to_ground();
    void _studio_show_welcome();
    void _studio_welcome_visibility_changed();
    void _studio_fit_welcome();
    void _studio_welcome_content_resized();
    bool studio_fit_welcome_queued = false;
    void _studio_refresh_recent_bundles();
    void _studio_remember_recent_bundle(const String &p_path);
    void _studio_recent_bundle_activated(int p_index);
    void _attach_mission_spatial_toolbar();
    void _attach_mission_ac_workspace();
    void _set_mission_ac_workspace_product_mode(bool p_product_mode);
    void _refresh_mission_ac_workspace();
    void _validate_mission_ac_workspace();
    void _find_in_mission_ac_workspace();
    void _preview_mission_ac_diff();
    void _review_mission_ac_for_export();
    void _continue_mission_ac_export_after_review();
    bool _mission_ac_prepare_diff_review(EDF6MissionProject3D *p_project, String &r_before, String &r_after, String &r_signature, int &r_patch_count, String &r_error);
    void _mission_ac_render_diff_review(const String &p_before, const String &p_after, const String &p_mode, int p_patch_count);
    void _mission_ac_clear_export_review();
    void _mission_ac_enter_expert_source();
    void _mission_ac_discard_expert_source();
    void _choose_mission_ac_expert_export();
    void _mission_ac_expert_export_selected(const String &p_path);
    void _mission_ac_expert_text_changed();
    void _mission_ac_caret_changed();
    void _mission_ac_problem_selected(int p_item_index);
    void _mission_ac_refresh_raw_calls(const String &p_text, const String &p_mode);
    void _mission_ac_raw_call_selected(int p_item_index);
    void _mission_ac_focus_selected_raw_call();
    void _mission_ac_edit_selected_raw_call();
    void _mission_ac_diff_selected(int p_item_index);
    void _mission_ac_go_to_visual();
    void _mission_ac_go_to_source();
    void _mission_ac_clear_problems();
    void _mission_ac_add_problem(const String &p_severity, const String &p_message, int p_source_offset = -1, const String &p_target_ref = String(), int p_source_end_offset = -1);
    void _mission_ac_jump_to_offset(int p_source_offset);
    void _mission_ac_jump_to_range(int p_source_offset, int p_source_end_offset);
    void _toggle_developer_ui();

    // R21 primary Map Tools Build/Workspace workflow.
    void _choose_maptools_workspace();
    void _locate_maptools_workspace();
    void _edit_in_map_studio();
    void _bind_active_mission_to_workspace();
    void _bind_active_mission_to_workspace_impl(bool p_allow_identity_change);
    void _change_active_mission_map_destructive();
    void _reset_destructive_map_change_arm();
    void _refresh_map_context();
    void _refresh_map_context_impl(const String &p_manifest);
    bool _resolve_latest_map_head(String &r_workspace, String &r_error) const;
    bool _resolve_latest_map_head_for_id(const String &p_project_id, const String &p_map_family, String &r_workspace, String &r_error) const;
    bool _require_current_map_workspace_head(const EDF6MapToolsWorkspace::Workspace &p_workspace, String &r_error) const;
    bool _require_authoring_map_scene_owner(const String &p_scene, const EDF6MapToolsWorkspace::Workspace &p_workspace, String &r_error) const;
    void _refresh_mission_from_latest_map_build();
    void _refresh_bundle_from_latest_map_build();
    bool _validate_active_map_context(EDF6MissionProject3D *p_project, String &r_error) const;
    void _maptools_workspace_selected(const String &p_path);
    void _refresh_vanilla_map_families();
    bool _open_maptools_workspace(const String &p_manifest_or_build_dir, bool p_create_descriptor, Node *p_existing_descriptor = nullptr);
    bool _build_maptools_workspace_preview(const EDF6MapToolsWorkspace::Workspace &p_workspace, Node *p_descriptor, bool p_create_descriptor, bool p_transient_only = false);
    void _try_auto_rebuild_workspace(Node *p_scene_root);
    void _persist_workspace_selection();
    bool _restore_workspace_selection(Node *p_descriptor);
    void _workspace_tree_exiting();
    void _clear_transient_workspace_preview(Node *p_workspace_root);
    void _clear_existing_workspace_descriptor(Node *p_scene_root);
    Node *_find_workspace_descriptor(Node *p_scene_root) const;

    // Direct Native Map workflow.
    void _choose_native_map();
    void _open_indexed_native_edf6_map();
    void _choose_native_fmb();
    void _native_mac_selected(const String &p_path);
    void _native_rab_selected(const String &p_path);
    void _native_fmb_selected(const String &p_path);
    void _native_fmbs_selected(const PackedStringArray &p_paths);
    Node *_find_native_map_context(Node *p_scene_root) const;
    void _try_auto_rebuild_native_map(Node *p_scene_root);

    // Small scene-owned Field descriptor: preserves a catalog-selected map across editor reopen
    // while keeping generated ArrayMesh preview transient/non-serialized.
    Node *_find_field_catalog_descriptor(Node *p_scene_root) const;
    void _clear_existing_field_catalog_descriptor(Node *p_scene_root);
    void _try_auto_rebuild_field_catalog(Node *p_scene_root);
    bool _rebuild_field_catalog_descriptor(Node *p_descriptor);

    // R46 first-run/product setup.
    void _choose_authoring_root();
    void _authoring_root_selected(const String &p_path);
    bool _validate_product_setup_paths(String &r_summary) const;
    void _load_product_setup();
    void _save_product_setup();
    void _refresh_product_setup_ui();
    void _restore_product_setup();
    void _complete_product_setup();
    void _seed_authoring_dialog(FileDialog *p_dialog) const;
    bool _ensure_safe_product_output(const String &p_path, const String &p_operation);

    // Primary source/catalog workflow.
    void _choose_game_dir();
    void _choose_loose_dir();
    void _studio_show_folders();
    void _studio_open_game_map();
    void _studio_show_new_map();
    void _studio_create_new_map(const Dictionary &p_spec);
    void _game_map_chosen(const String &p_family);
    // edf6_mission_start.cpp
    ObjectID new_mission_dialog_id;
    String _studio_mission_bundle_path(const String &p_family) const;
    void _studio_show_mission_dialog();
    void _studio_show_copy_map(Node *p_scene_root, const EDF6MapToolsWorkspace::Workspace &p_workspace);
    void _studio_mission_chosen(const String &p_kind, const String &p_value, bool p_bundle);
    void _studio_new_mission(const String &p_family, const String &p_manifest, bool p_bundle);
    String _studio_mission_to_bundle(EDF6MissionProject3D *p_mission, const String &p_family, const String &p_manifest);
    void _folders_changed(const PackedStringArray &p_folders);
    void _game_dir_selected(const String &p_path);
    void _loose_dir_selected(const String &p_path);
    void _refresh_sources_and_catalog();
    void _refresh_catalog_view(const String &p_filter = String());
    void _catalog_item_selected(int p_item_index);
    void _load_selected_catalog_field();
    void _clear_catalog_state();
    bool _index_game_installation(String &r_summary);
    bool _scan_loose_workspace(String &r_summary);
    bool _catalog_archive_fresh(int p_archive_index, String &r_error) const;
    void _add_catalog_items_from_cpk();
    void _add_catalog_items_from_loose(const Vector<String> &p_fmb_files, const Vector<String> &p_rab_files);
    bool _resolve_catalog_rab_cpk(const String &p_fmb_virtual, int p_preferred_archive, int &r_archive_index, int &r_entry_index, String &r_virtual_path, String &r_field_stem, String &r_error) const;
    bool _resolve_catalog_rab_loose(const String &p_fmb_path, const Vector<String> &p_rab_files, String &r_rab_path, String &r_field_stem, String &r_error) const;

    // R19 direct/debug workflow.
    void _choose_fmb();
    void _choose_rab();
    void _choose_cpk();
    void _choose_rab_cpk();
    void _fmb_selected(const String &p_path);
    void _rab_selected(const String &p_path);
    void _cpk_selected(const String &p_path);
    void _rab_cpk_selected(const String &p_path);
    void _resolve_cpk_paths_from_asset_stems();
    void _invalidate_cpk_resolved_paths();
    void _cpk_resolution_input_changed(const String &p_text);

    void _clear_active_preview();
    void _preview_tree_exiting();
    void _load_field_files();
    void _load_field_cpk_exact();
    bool _attach_imported_root(Node *p_root, int p_wrappers, int p_chunks, const String &p_color_entry, const String &p_normal_entry, const String &p_source_label, Node *p_parent = nullptr);
    void _set_status(const String &p_text);
    void _report_product_error(const String &p_domain, const String &p_phase, const String &p_message, const String &p_remediation, const String &p_technical_details = String(), const String &p_target_surface = String(), const String &p_stable_reference = String(), const String &p_target_ref = String(), int p_source_offset = -1);
    String _product_error_technical_text(const BuildProblem &p_problem) const;
    void _refresh_latest_product_error_card();
    void _copy_latest_product_error_technical_details();
    void _dismiss_latest_product_error();
    void _clear_superseded_product_error(const String &p_domain);

protected:
    void _notification(int p_what);
    static void _bind_methods();

public:
    static EDF6MissionStudioEditorPlugin *active;
    Dictionary studio_preview_unit(const String &p_path);
    // A point of the map's own map.rmpa; without a name the player's start.
    static bool _studio_mac_spawn(const String &p_mac_path, const String &p_name, Vector3 &r_pos, Vector3 &r_direction);
    static void _studio_add_map_support(EDF6MissionProject3D *p_mission, Node *p_scene_root, const String &p_mac_path);
    void studio_new_mission_on_copy(const String &p_dir, bool p_bundle);
    // NB-2.5: Build Map Copy refusals as PROBLEMS rows ({severity, phase, message, remediation, details, target_ref});
    // target_ref is MAPB_T2_<index> or ASSET:<stem>. An empty array clears them.
    void report_native_build_problems(const Array &p_rows);
    // GUI refactor Stage 2: entry point for EDF6StudioInspectorActionsPlugin.
    void studio_inspector_action(const String &p_action, ObjectID p_target);
    static String action_sound(const Object *p_action, String &r_key);
    bool open_native_map(const String &p_mac_path, const String &p_rab_path, const PackedStringArray &p_fmb_paths = PackedStringArray(), bool p_create_descriptor = true, Node *p_existing_descriptor = nullptr);
    bool reload_map(const String &p_family, const String &p_mac_path, const String &p_rab_path, const String &p_fmb_path);
    static void clear_view_of_ground(ObjectID p_camera);
    virtual EditorPlugin::AfterGUIInput forward_3d_gui_input(Camera3D *p_camera, const Ref<InputEvent> &p_event) override;
    virtual String get_plugin_name() const override { return "EDF6 Authoring Suite"; }
};

