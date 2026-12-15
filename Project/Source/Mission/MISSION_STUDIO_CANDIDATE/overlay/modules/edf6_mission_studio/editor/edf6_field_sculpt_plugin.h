#pragma once

#ifdef TOOLS_ENABLED

#include "../field/edf6_field_paint_core.h"
#include "core/templates/pair.h"
#include "../field/edf6_field_sculpt_core.h"
#include "editor/plugins/editor_plugin.h"

class Button;
class ConfirmationDialog;
class MenuButton;
class Control;
class EDF6MapObject3D;
class ImmediateMesh;
class Label;
class LineEdit;
class FileDialog;
class MeshInstance3D;
class OptionButton;
class SpinBox;
class EDF6TerrainMaterialDialog;

// F3: sculpt the native Field terrain of an editable imported map scene. Edits are height
// points stored on the scene root; Build Map Copy turns them into FMB + collision (F2 + F4).
class EDF6FieldSculptPlugin : public EditorPlugin {
	GDCLASS(EDF6FieldSculptPlugin, EditorPlugin);

	static EDF6FieldSculptPlugin *singleton;

	Control *toolbar = nullptr;
	Button *sculpt_button = nullptr;
	Button *plants_button = nullptr;
	Button *follow_button = nullptr;
	Control *options = nullptr;
	OptionButton *tool_option = nullptr;
	SpinBox *radius_spin = nullptr;
	SpinBox *wave_spin = nullptr;
	real_t other_radius = 8.0, other_strength = 3.0; // the brush of caves while a surface is open, and the reverse
	bool cave_brush = false;
	void _show_tool_options();
	SpinBox *strength_spin = nullptr;
	Button *reset_button = nullptr;
	// Rock brush of a new cave (native_new_map.py recave): spheres of rock carved or filled, built into a new cave.
	OptionButton *rock_option = nullptr;
	Button *carve_build_button = nullptr;
	ConfirmationDialog *carve_dialog = nullptr;
	LineEdit *carve_family_edit = nullptr;
	ObjectID carve_markers_id;
	String carve_source_dir;
	void _rock_click(Node *p_root);
	void _set_carves(Object *p_root, const Array &p_carves);
	void _draw_carves(Node *p_root);
	void _free_carve_markers();
	void _carve_build_pressed();
	void _carve_build_confirmed();
	static String _new_cave_dir(Node *p_root, String *r_family = nullptr);
	Label *status = nullptr;
	OptionButton *field_option = nullptr;
	Button *paint_button = nullptr;
	Button *ground_button = nullptr;
	Button *expand_button = nullptr;
	ConfirmationDialog *expand_dialog = nullptr;
	SpinBox *expand_size_spin = nullptr;
	Button *veg_button = nullptr;
	Button *own_tree_button = nullptr;
	ObjectID own_tree_dialog_id;
	ConfirmationDialog *veg_dialog = nullptr;
	OptionButton *veg_family_option = nullptr;
	SpinBox *veg_density_spin = nullptr;
	Button *veg_regenerate = nullptr;
	LineEdit *veg_recipe = nullptr;
	FileDialog *veg_recipe_picker = nullptr;
	OptionButton *veg_model_option = nullptr;
	String veg_model_family;
	ConfirmationDialog *veg_stamp_dialog = nullptr;
	OptionButton *veg_stamp_species = nullptr;
	SpinBox *veg_stamp_x = nullptr;
	SpinBox *veg_stamp_z = nullptr;
	SpinBox *veg_stamp_radius = nullptr;
	SpinBox *veg_stamp_density = nullptr;
	String veg_stamp_sha;
	ObjectID veg_stamp_root;
	bool veg_drag_active = false;
	Dictionary veg_drag_stamp;
	Vector<Vector2> veg_drag_points;
	Control *paint_options = nullptr;
	OptionButton *material_option = nullptr;
	SpinBox *paint_radius_spin = nullptr;
	SpinBox *paint_strength_spin = nullptr;
	Button *paint_reset_button = nullptr;
	MenuButton *texture_button = nullptr;
	Button *add_material_button = nullptr;
	EDF6TerrainMaterialDialog *material_dialog = nullptr;
	Label *paint_status = nullptr;

	EDF6FieldSculptCore core;
	ObjectID session_root;
	ObjectID session_field;
	String session_fmb;
	String session_stem;
	String wanted_stem; // of the terrain to edit; empty = the largest
	EDF6FieldPaintCore paint;
	EDF6FieldPaintCore::Points paint_before;
	int paint_refused = 0;
	String session_sha;

	ObjectID ring_id;
	Ref<ImmediateMesh> ring_mesh;

	bool attaching = false;
	bool stroke = false;
	bool stroke_invert = false;
	real_t stroke_flatten_y = 0.0;
	Vector3 stroke_flatten_pos;
	Vector3 stroke_flatten_normal = Vector3(0, 1, 0);
	uint64_t last_dab_usec = 0;
	EDF6FieldSculptCore::Hit hover;
	HashSet<uint32_t> stroke_points;
	HashMap<uint32_t, float> stroke_before;
	HashMap<uint32_t, Vector3> stroke_before_xyz;

	static EDF6MapObject3D *_find_field_object(Node *p_root, Node3D **r_field, const String &p_stem = String(), PackedStringArray *r_stems = nullptr);
	static String _stem(EDF6MapObject3D *p_object);
	static String _fmb_path(Node *p_root, EDF6MapObject3D *p_object, Node3D *p_field);
	// Scene data of the main terrain keeps the name older scenes have; other terrains add their own.
	static StringName _edit_key(Node *p_root, const char *p_base, const String &p_stem);
	bool _ensure_session(Node *p_root, String &r_error);
	void _drop_session();
	Transform3D _field_transform() const;
	void _toggled(bool p_on);
	void _paint_toggled(bool p_on);
	void _ground_pressed();
	FileDialog *heights_dialog = nullptr;
	void _heights_pressed(bool p_import);
	void _heights_chosen(const String &p_path);
	bool _heights_session(Node *&r_root, String &r_error);
	void _expand_pressed();
	void _expand_confirmed();
	void _vegetation_pressed();
	void _vegetation_confirmed();
	void _vegetation_recipe_browse();
	void _vegetation_recipe_selected(const String &p_path);
	void _vegetation_load_models();
	void _more_menu(int p_id, MenuButton *p_menu);
	void _more_menu_sync(MenuButton *p_menu);
	void _vegetation_stamp_pressed();
	void _vegetation_stamp_confirmed();
	void _vegetation_stamp_custom_action(const StringName &p_action);
	void _veg_drag_dab();
	void _own_tree_pressed();
	void _own_tree_requested(const Dictionary &p_spec, const String &p_folder);
	void _own_tree_removed(const String &p_name);
	bool _apply_vegetation_command(const Dictionary &p_stamp, const String &p_family, real_t p_density, const String &p_custom_models, const String &p_grass_species, const String &p_grass_texture, bool p_regenerate_layout = false);
	void _field_selected(int p_index);
	void _update_fields(Node *p_root);
	bool _ensure_paint(Node *p_root, String &r_error);
	void _fill_materials();
	void _add_material_pressed();
	Dictionary session_materials() const;
	void _materials_chosen(const Array &p_materials);
	// Reads a material of another map and puts it behind the terrain's own ones; returns its number or -1.
	int _add_material(Node *p_root, const Dictionary &p_source, String &r_error);
	// A saved scene names its added materials on the root.
	bool _restore_materials(Node *p_root, String &r_error);
	void _restore_added(ObjectID p_root);
	void _texture_menu(int p_id);
	void _paint_dab(real_t p_seconds);
	void _store_paint(Node *p_root);
	void _commit_paint(Node *p_root, const String &p_name, const PackedInt32Array &p_points, const PackedByteArray &p_before, const PackedByteArray &p_after);
	void _paint_reset_pressed();
	void _apply_paint(Object *p_root, const PackedInt32Array &p_points, const PackedByteArray &p_weights, const String &p_stem);
	void _plants_toggled(bool p_on);
	static Node3D *_find_vegetation(Node3D *p_field);
	static LocalVector<Pair<EDF6MapObject3D *, Node3D *>> _all_fields(Node *p_root);
	// Puts the saved original heights of a terrain (and, with `r_changed`, its edited ones) into a core made from the scene's mesh.
	static bool _load_heights(Node *p_root, EDF6MapObject3D *p_object, Node3D *p_field, EDF6FieldSculptCore &r_core, String &r_error);
	void _classify_plants();
	HashMap<ObjectID, LocalVector<bool>> plants_here; // per plant of a MultiMesh: it goes with the terrain of the session
	void _attach_vegetation(ObjectID p_root);
	void _move_plants(const Vector3 *p_center, real_t p_radius);
	void _on_scene_changed(Node *p_root);
	void _update_hover(Camera3D *p_camera, const Vector2 &p_position);
	void _draw_ring();
	void _free_ring();
	void _begin_stroke(bool p_invert);
	void _dab(real_t p_seconds);
	void _end_stroke();
	void _reset_pressed();
	void _store(Node *p_root);
	void _store_xyz(Node *p_root);
	void _commit(Node *p_root, const String &p_name, const PackedFloat32Array &p_before, const PackedFloat32Array &p_after);
	void _commit_xyz(Node *p_root, const String &p_name, const PackedVector3Array &p_before, const PackedVector3Array &p_after);
	// Adds "objects standing on the changed ground" to the action; returns how many move.
	int _move_objects(Node *p_root, const PackedFloat32Array &p_before, const PackedFloat32Array &p_after, int &r_fixed);
	void _apply_heights(Object *p_root, const PackedFloat32Array &p_xzy, const String &p_stem);
	void _apply_xyz(Object *p_root, const PackedVector3Array &p_xyz_pairs, const String &p_stem);

protected:
	void _notification(int p_what);
	static void _bind_methods();

public:
	static bool is_sculpting();
	static void refresh_material_icons();
	// Grows the plants of a scene that has just been opened, now instead of after the next frame.
	static void grow_plants_now(Node *p_root);
	// Writes one F2 / P3b document per edited terrain of the scene next to `p_base`; builder arguments go to `r_args`.
	static bool write_edits(Node *p_root, const String &p_base, List<String> &r_args, String &r_error);

	// Scripted entry points for probes; they run the same code as the mouse.
	bool set_sculpting(bool p_on);
	bool set_painting(bool p_on);
	int add_material(const String &p_family, const String &p_fmb, int p_index);
	// Selected objects that a map copy can move are put on the ground under their origin; returns how many moved.
	int put_on_ground();
	// Heights of the edited terrain as .exr (metres) or .r16 (with a .json next to it). Empty on success, or what is wrong.
	String export_heights(const String &p_path);
	String import_heights(const String &p_path);
	bool expand_terrain(real_t p_new_size_m);
	bool set_vegetation(const String &p_family, real_t p_density = 0.25, const String &p_custom_models = String(), const String &p_grass_species = String(), const String &p_grass_texture = String(), bool p_regenerate_layout = false);
	bool select_field(const String &p_stem);
	Dictionary paint_at_ray(const Vector3 &p_origin, const Vector3 &p_direction, int p_material, real_t p_radius, real_t p_strength, real_t p_seconds);
	Dictionary sculpt_at_ray(const Vector3 &p_origin, const Vector3 &p_direction, int p_tool, real_t p_radius, real_t p_strength, real_t p_seconds);

	virtual EditorPlugin::AfterGUIInput forward_3d_gui_input(Camera3D *p_camera, const Ref<InputEvent> &p_event) override;
	virtual void edited_scene_changed() override;
	virtual String get_plugin_name() const override { return "EDF6 Field Sculpt"; }
	virtual bool handles(Object *p_object) const override { return false; }

	EDF6FieldSculptPlugin();
	~EDF6FieldSculptPlugin() override;
};

#endif // TOOLS_ENABLED
