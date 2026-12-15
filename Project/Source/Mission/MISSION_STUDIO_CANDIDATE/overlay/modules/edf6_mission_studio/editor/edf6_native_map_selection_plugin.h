#pragma once

#ifdef TOOLS_ENABLED

#include "editor/plugins/editor_plugin.h"

class CheckBox;
class HSlider;
class OptionButton;
class PopupMenu;
class PopupPanel;
class Button;
class Control;
class Label;
class FileDialog;
class ConfirmationDialog;
class LineEdit;
class MenuButton;
class OptionButton;
class VBoxContainer;
class EDF6NativeMapContext3D;

// Opt-in viewport picker for transient native MAPB preview geometry. Kept
// separate from the established K8 editor panel to avoid modifying its large
// UI implementation or altering normal Godot selection and map paint tools.
class EDF6NativeMapSelectionPlugin : public EditorPlugin {
    GDCLASS(EDF6NativeMapSelectionPlugin, EditorPlugin);

    static EDF6NativeMapSelectionPlugin *singleton;
    Control *toolbar = nullptr;
    Button *pick_button = nullptr;
    Button *import_button = nullptr;
    Button *export_patch_button = nullptr;
    Button *export_structural_action_button = nullptr;
    MenuButton *export_material_button = nullptr;
    MenuButton *export_dds_button = nullptr;
    Label *selection_label = nullptr;
    void _set_status(const String &p_text);
    void _refuse(const String &p_text);
    void _sync_advanced_menu(PopupMenu *p_menu);
    FileDialog *bindings_dialog = nullptr;
    FileDialog *scene_dialog = nullptr;
    FileDialog *patch_dialog = nullptr;
    FileDialog *dds_input_dialog = nullptr; // lazily created; existing three dialogs unchanged
    String pending_bindings_path;
    String pending_mac_sha256;
    enum ExportAction {
        EXPORT_K8, EXPORT_STRUCTURAL, EXPORT_MATERIAL_ROUGHNESS, EXPORT_MATERIAL_METALLIC,
        EXPORT_DDS_ALBEDO, EXPORT_DDS_NORMAL, EXPORT_DDS_MASK
    };
    ExportAction pending_export_action = EXPORT_K8;
    int pending_dds_slot = -1;
    int dds_input_stage = 0;
    String pending_dds_hd_path;
    String pending_dds_lod_path;
    // NB-2: Build Native Map Copy (fork) job state.
    Button *build_copy_button = nullptr;
    Button *light_button = nullptr;
    PopupPanel *light_panel = nullptr;
    OptionButton *light_option = nullptr;
    CheckBox *light_fog = nullptr;
    HSlider *light_brightness = nullptr;
    Label *light_note = nullptr;
    void _make_light_button(Control *p_bar);
    void _show_light_panel();
    void _sync_light_panel();
    void _light_changed();
    Button *edit_map_button = nullptr;
    Vector2 editable_press_position;
    bool editable_press_tracking = false;
    Node *_pick_editable_object(Node *p_root, const Vector3 &p_origin, const Vector3 &p_direction) const;
    void _select_editable_deferred(ObjectID p_object);
    void _ensure_editable_lighting(Node *p_scene_root);
    void _fold_editable_tree();
    ConfirmationDialog *fork_dialog = nullptr;
    LineEdit *fork_name_edit = nullptr;
    String fork_source_dir;
    String fork_source_family;
    int fork_hidden = 0;
    int fork_pid = -1;
    String fork_crash; // the end of what the build process wrote to stderr
    String fork_result_path;
    String fork_output_dir;
    String fork_family;
    bool _native_tools(String &r_python, String &r_tools, String &r_error) const;
    bool _auto_build_v3(EDF6NativeMapContext3D *p_context, String &r_v3, String &r_error);
    void _begin_build_native_copy();
public:
    static EDF6NativeMapSelectionPlugin *get_singleton() { return singleton; }
    void begin_edit_map();
    void open_weather_profiles();
    String select_editable_by_ray(const Vector3 &p_origin, const Vector3 &p_direction);
private:
    ObjectID weather_root;
    ConfirmationDialog *weather_dialog = nullptr;
    LineEdit *weather_name = nullptr;
    Label *weather_status = nullptr;
    OptionButton *weather_source = nullptr;
    VBoxContainer *weather_rows = nullptr;
    void _weather_selected(int index);
    bool weather_editor = false;
    Button *weather_map_tab = nullptr;
    Button *weather_editor_tab = nullptr;
    Button *weather_copy = nullptr;
    Button *weather_reset = nullptr;
    VBoxContainer *weather_light = nullptr;
    Dictionary weather_drafts[2];
    void _weather_mode(bool editor, bool copy);
    bool weather_testing = false;
    Dictionary _weather_changes();
    void _weather_closed();
    void _weather_apply(Node *root, const Dictionary &state);
    void _weather_save();
    void _weather_original(const StringName &action);
    void _weather_commit(const Dictionary &state);
    void _fork_confirmed();
    void _fork_report(const String &p_title, const String &p_text, const String &p_copy_dir = String());
    static void _open_tool_log();
    void _mission_on_copy(Node *p_dialog, const String &p_copy_dir);
    void _fork_finished();

    static void _pick_context_tree(Node *p_node, const Vector3 &p_origin,
            const Vector3 &p_direction, real_t p_max_distance,
            EDF6NativeMapContext3D *&r_context, int &r_index, real_t &r_distance);
    static void _find_native_contexts(Node *p_node, EDF6NativeMapContext3D *&r_found, int &r_count);
    void _begin_import_editable();
    void _bindings_selected(const String &p_path);
    void _scene_target_selected(const String &p_path);
    void _begin_export_patch();
    void _advanced_export_pressed(int p_id);
    void _begin_export_structural_action();
    void _begin_export_material(int p_parameter_id);
    void _begin_export_dds_pair(int p_slot_id);
    void _dds_input_selected(const String &p_path);
    void _dds_input_cancelled();
    void _patch_target_selected(const String &p_path);

protected:
    void _notification(int p_what);
    static void _bind_methods();

public:
    EDF6NativeMapSelectionPlugin();
    ~EDF6NativeMapSelectionPlugin() override;
    virtual void clear() override;
    virtual void edited_scene_changed() override;
    virtual EditorPlugin::AfterGUIInput forward_3d_gui_input(Camera3D *p_camera,
            const Ref<InputEvent> &p_event) override;
    virtual String get_plugin_name() const override { return "EDF6 Native Placement Picker"; }
    virtual bool handles(Object *p_object) const override { return false; }
};

#endif // TOOLS_ENABLED
