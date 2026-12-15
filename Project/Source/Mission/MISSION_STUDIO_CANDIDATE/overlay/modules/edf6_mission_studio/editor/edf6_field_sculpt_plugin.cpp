#include "edf6_field_sculpt_plugin.h"
#include "edf6_tool_log.h"

#ifdef TOOLS_ENABLED

#include "../field/edf6_field_vegetation.h"
#include "../map/edf6_native_scene_transform_export.h"
#include "../map/edf6_map_authoring_nodes.h"
#include "core/input/input_event.h"
#include "core/config/project_settings.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/io/marshalls.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "core/os/os.h"
#include "core/io/dir_access.h"
#include "core/io/image.h"
#include "core/io/resource_saver.h"
#include "scene/resources/packed_scene.h"
#include "edf6_native_material_editor.h"
#include "edf6_mission_studio_editor_plugin.h"
#include "edf6_native_map_selection_plugin.h"
#include "edf6_native_model_library.h"
#include "edf6_own_tree_dialog.h"
#include "edf6_progress.h"
#include "edf6_terrain_material_dialog.h"
#include "editor/editor_interface.h"
#include "editor/editor_node.h"
#include "editor/editor_data.h"
#include "editor/editor_undo_redo_manager.h"
#include "editor/themes/editor_scale.h"
#include "scene/3d/camera_3d.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/3d/multimesh_instance_3d.h"
#include "scene/3d/visual_instance_3d.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/dialogs.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/menu_button.h"
#include "editor/editor_string_names.h"
#include "scene/resources/style_box.h"
#include "scene/gui/flow_container.h"
#include "scene/gui/panel_container.h"
#include "scene/gui/popup_menu.h"
#include "scene/gui/option_button.h"
#include "scene/gui/spin_box.h"
#include "scene/resources/3d/primitive_meshes.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/immediate_mesh.h"
#include "scene/resources/material.h"
#include "scene/resources/multimesh.h"

EDF6FieldSculptPlugin *EDF6FieldSculptPlugin::singleton = nullptr;

bool EDF6FieldSculptPlugin::is_sculpting() {
	return singleton && singleton->sculpt_button && (singleton->sculpt_button->is_pressed() || singleton->paint_button->is_pressed() || singleton->veg_drag_active);
}

void EDF6FieldSculptPlugin::_bind_methods() {
	ClassDB::bind_method(D_METHOD("_apply_heights", "root", "xzy", "stem"), &EDF6FieldSculptPlugin::_apply_heights);
	ClassDB::bind_method(D_METHOD("_apply_xyz", "root", "xyz_pairs", "stem"), &EDF6FieldSculptPlugin::_apply_xyz);
	ClassDB::bind_method(D_METHOD("_set_carves", "root", "carves"), &EDF6FieldSculptPlugin::_set_carves);
	ClassDB::bind_method(D_METHOD("_apply_paint", "root", "points", "weights", "stem"), &EDF6FieldSculptPlugin::_apply_paint);
	ClassDB::bind_method(D_METHOD("set_painting", "enabled"), &EDF6FieldSculptPlugin::set_painting);
	ClassDB::bind_method(D_METHOD("add_material", "family", "fmb", "index"), &EDF6FieldSculptPlugin::add_material);
	ClassDB::bind_method(D_METHOD("put_on_ground"), &EDF6FieldSculptPlugin::put_on_ground);
	ClassDB::bind_method(D_METHOD("export_heights", "path"), &EDF6FieldSculptPlugin::export_heights);
	ClassDB::bind_method(D_METHOD("import_heights", "path"), &EDF6FieldSculptPlugin::import_heights);
	ClassDB::bind_method(D_METHOD("expand_terrain", "new_size_m"), &EDF6FieldSculptPlugin::expand_terrain);
	ClassDB::bind_method(D_METHOD("set_vegetation", "family", "density", "custom_models", "grass_species", "grass_texture", "regenerate_layout"), &EDF6FieldSculptPlugin::set_vegetation, DEFVAL(0.25), DEFVAL(String()), DEFVAL(String()), DEFVAL(String()), DEFVAL(false));
	ClassDB::bind_method(D_METHOD("select_field", "stem"), &EDF6FieldSculptPlugin::select_field);
	ClassDB::bind_method(D_METHOD("paint_at_ray", "origin", "direction", "material", "radius", "strength", "seconds"), &EDF6FieldSculptPlugin::paint_at_ray);
	ClassDB::bind_method(D_METHOD("set_sculpting", "enabled"), &EDF6FieldSculptPlugin::set_sculpting);
	ClassDB::bind_method(D_METHOD("sculpt_at_ray", "origin", "direction", "tool", "radius", "strength", "seconds"), &EDF6FieldSculptPlugin::sculpt_at_ray);
}

EDF6FieldSculptPlugin::EDF6FieldSculptPlugin() {
	singleton = this;
	HBoxContainer *bar = memnew(HBoxContainer);
	bar->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
	toolbar = bar;
	sculpt_button = memnew(Button);
	sculpt_button->set_text("Sculpt Terrain");
	sculpt_button->set_toggle_mode(true);
	sculpt_button->set_tooltip_text("Shape the native Field terrain with a brush. Left mouse: sculpt, Shift: swap Raise and Lower. Build Map Copy writes the new terrain and its collision.");
	sculpt_button->connect(SNAME("toggled"), callable_mp(this, &EDF6FieldSculptPlugin::_toggled));
	bar->add_child(sculpt_button);
	paint_button = memnew(Button);
	paint_button->set_text("Paint Terrain");
	paint_button->set_toggle_mode(true);
	paint_button->set_tooltip_text("Paint the terrain with the materials of this map or, with Add Material, of any other map. Left mouse: paint, Shift: take the material under the cursor. Build Map Copy writes it; collision and NAV do not change.");
	paint_button->connect(SNAME("toggled"), callable_mp(this, &EDF6FieldSculptPlugin::_paint_toggled));
	bar->add_child(paint_button);
	ground_button = memnew(Button);
	ground_button->set_text("Put on Ground");
	ground_button->set_tooltip_text("Move the selected objects up or down so that their origin stands on the terrain (can be undone).");
	ground_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_ground_pressed));
	bar->add_child(ground_button);
	plants_button = memnew(Button);
	plants_button->set_text("Plants");
	plants_button->set_toggle_mode(true);
	plants_button->set_pressed_no_signal(true);
	plants_button->set_tooltip_text("Show the trees, shrubs and small objects the Field grows. Includes grass cards. Preview only: never saved with the scene.");
	plants_button->connect(SNAME("toggled"), callable_mp(this, &EDF6FieldSculptPlugin::_plants_toggled));
	bar->add_child(plants_button);
	expand_button = memnew(Button);
	expand_button->set_text("Expand Terrain...");
	expand_button->set_tooltip_text("Expand a new IG_* map by adding outer flat terrain rings while preserving existing sculpting and paint.");
	expand_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_expand_pressed));
	bar->add_child(expand_button);
	veg_button = memnew(Button);
	veg_button->set_text("Set Vegetation...");
	veg_button->set_tooltip_text("Copy forests, shrubs, grass and field props (.trb, .mlb, .dds) from a game map onto this IG_* terrain.");
	veg_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_vegetation_pressed));
	bar->add_child(veg_button);
	own_tree_button = memnew(Button);
	own_tree_button->set_text("Own Tree...");
	own_tree_button->set_tooltip_text("Add your own tree model (OBJ or FBX) as a new species, replace it or remove it.");
	own_tree_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_own_tree_pressed));
	bar->add_child(own_tree_button);
	Button *stamp_button = memnew(Button);
	stamp_button->set_text("Paint Vegetation...");
	stamp_button->set_tooltip_text("Plant or erase an installed species inside a circular area of the terrain.");
	stamp_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_vegetation_stamp_pressed));
	bar->add_child(stamp_button);
	Button *export_button = memnew(Button);
	export_button->set_text("Export Heights...");
	export_button->set_tooltip_text("Save the terrain heights as an EXR or R16 file for World Machine, Gaea, Blender or an image editor.");
	export_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_heights_pressed).bind(false));
	bar->add_child(export_button);
	Button *import_button = memnew(Button);
	import_button->set_text("Import Heights...");
	import_button->set_tooltip_text("Load an edited EXR or R16 file. Only ground that differs from the current terrain moves. Can be undone.");
	import_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_heights_pressed).bind(true));
	bar->add_child(import_button);
	// Progressive disclosure: Sculpt, Paint and Plants stay on the 3D toolbar; the less frequent
	// commands are one level down. The buttons stay (hidden) with their text, so callers and
	// automation that press them keep working (UI rules 4 and 5).
	MenuButton *more = memnew(MenuButton);
	more->set_text("Terrain Tools");
	more->set_flat(false);
	more->set_tooltip_text("Put on Ground, Expand Terrain, Set Vegetation, Own Tree, Paint Vegetation, Export and Import Heights.");
	for (Button *b : { ground_button, expand_button, veg_button, own_tree_button, stamp_button, export_button, import_button }) {
		const int id = more->get_popup()->get_item_count();
		more->get_popup()->add_item(b->get_text(), id);
		more->get_popup()->set_item_tooltip(id, b->get_tooltip_text());
		more->get_popup()->set_item_metadata(id, uint64_t(b->get_instance_id()));
		b->set_visible(false);
	}
	more->get_popup()->connect(SceneStringName(id_pressed), callable_mp(this, &EDF6FieldSculptPlugin::_more_menu).bind(more));
	more->get_popup()->connect(SNAME("about_to_popup"), callable_mp(this, &EDF6FieldSculptPlugin::_more_menu_sync).bind(more));
	bar->add_child(more);
	field_option = memnew(OptionButton);
	field_option->set_tooltip_text("The terrain of this map to edit. Each one keeps its own edits.");
	field_option->connect(SceneStringName(item_selected), callable_mp(this, &EDF6FieldSculptPlugin::_field_selected));
	field_option->set_visible(false);
	bar->add_child(field_option);
	HBoxContainer *row = memnew(HBoxContainer);
	PanelContainer *options_panel = memnew(PanelContainer);
	options_panel->add_child(row);
	options_panel->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED); // product language, like the toolbar
	options = options_panel;
	tool_option = memnew(OptionButton);
	tool_option->add_item("Raise", EDF6FieldSculptCore::TOOL_RAISE);
	tool_option->add_item("Lower", EDF6FieldSculptCore::TOOL_LOWER);
	tool_option->add_item("Smooth", EDF6FieldSculptCore::TOOL_SMOOTH);
	tool_option->add_item("Flatten", EDF6FieldSculptCore::TOOL_FLATTEN);
	tool_option->add_item("Waves", EDF6FieldSculptCore::TOOL_WAVES);
	tool_option->set_tooltip_text("Waves makes the ground or the rock uneven, like the walls of the game's caves. Hold Shift to swap Raise and Lower.");
	tool_option->connect(SceneStringName(item_selected), callable_mp(this, &EDF6FieldSculptPlugin::_show_tool_options).unbind(1));
	row->add_child(tool_option);
	radius_spin = memnew(SpinBox);
	radius_spin->set_min(3.0);
	radius_spin->set_max(300.0);
	radius_spin->set_step(1.0);
	radius_spin->set_value(25.0);
	radius_spin->set_suffix("m");
	radius_spin->set_tooltip_text("Brush radius");
	row->add_child(radius_spin);
	strength_spin = memnew(SpinBox);
	strength_spin->set_min(0.1);
	strength_spin->set_max(50.0);
	strength_spin->set_step(0.1);
	strength_spin->set_value(8.0);
	strength_spin->set_suffix("m/s");
	strength_spin->set_tooltip_text("Raise/Lower speed. Smooth and Flatten use it as their speed as well.");
	row->add_child(strength_spin);
	wave_spin = memnew(SpinBox);
	wave_spin->set_min(3.0);
	wave_spin->set_max(100.0);
	wave_spin->set_step(1.0);
	wave_spin->set_value(12.0);
	wave_spin->set_prefix("Wave");
	wave_spin->set_suffix("m");
	wave_spin->set_tooltip_text("Size of one fold. Use a brush at least as wide.");
	wave_spin->set_custom_minimum_size(Size2(120, 0) * EDSCALE);
	wave_spin->set_visible(false);
	row->add_child(wave_spin);
	follow_button = memnew(Button);
	follow_button->set_text("Objects Follow");
	follow_button->set_toggle_mode(true);
	follow_button->set_pressed_no_signal(true);
	follow_button->set_tooltip_text("Objects that stand on the ground you change move up or down with it, in the same Undo step. Objects high above or deep below the ground stay where they are.");
	row->add_child(follow_button);
	rock_option = memnew(OptionButton);
	rock_option->add_item("Rock: Move", 0);
	rock_option->add_item("Rock: Carve", 1);
	rock_option->add_item("Rock: Fill", 2);
	rock_option->set_tooltip_text("Carve and Fill work only in caves made with New Map. In a cave of the game use Dig, it pushes the walls back. "
								  "Move: the 3D brush pushes the rock. Carve / Fill: each click adds a ball of air or rock "
								  "(brush radius, at most 40 m) where you point; Build Carved Cave makes a new cave with them. Carve before you push: "
								  "a carved cave is made again from its layout, so pushed rock is not carried.");
	rock_option->set_visible(false);
	row->add_child(rock_option);
	carve_build_button = memnew(Button);
	carve_build_button->set_text("Build Carved Cave...");
	carve_build_button->set_tooltip_text("Make a new cave family from this one with the carved and filled balls (not yet run in EDF6).");
	carve_build_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_carve_build_pressed));
	carve_build_button->set_visible(false);
	row->add_child(carve_build_button);
	carve_dialog = memnew(ConfirmationDialog);
	carve_dialog->set_title("Build Carved Cave");
	VBoxContainer *carve_box = memnew(VBoxContainer);
	Label *carve_text = memnew(Label);
	carve_text->set_text("Name of the new cave family (IG_*):");
	carve_box->add_child(carve_text);
	carve_family_edit = memnew(LineEdit);
	carve_box->add_child(carve_family_edit);
	carve_dialog->add_child(carve_box);
	carve_dialog->connect(SceneStringName(confirmed), callable_mp(this, &EDF6FieldSculptPlugin::_carve_build_confirmed));
	add_child(carve_dialog);
	reset_button = memnew(Button);
	reset_button->set_text("Reset Terrain");
	reset_button->set_tooltip_text("Put every sculpted point back to its original height (can be undone).");
	reset_button->connect(SNAME("pressed"), callable_mp(this, &EDF6FieldSculptPlugin::_reset_pressed));
	row->add_child(reset_button);
	status = memnew(Label);
	status->set_custom_minimum_size(Size2(160, 0));
	status->set_clip_text(true);
	row->add_child(status);
	bar->add_child(options_panel);
	options->set_visible(false);
	HBoxContainer *paint_row = memnew(HBoxContainer);
	PanelContainer *paint_panel = memnew(PanelContainer);
	paint_panel->add_child(paint_row);
	paint_panel->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED); // product language, like the toolbar
	paint_options = paint_panel;
	material_option = memnew(OptionButton);
	material_option->set_tooltip_text("Terrain material to paint");
	paint_row->add_child(material_option);
	add_material_button = memnew(Button);
	add_material_button->set_text("Add Material...");
	add_material_button->set_tooltip_text("Terrain materials of every map of the game. Build Map Copy writes the ones you paint with into the copy.");
	add_material_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_add_material_pressed));
	paint_row->add_child(add_material_button);
	paint_radius_spin = memnew(SpinBox);
	paint_radius_spin->set_min(2.0);
	paint_radius_spin->set_max(300.0);
	paint_radius_spin->set_step(1.0);
	paint_radius_spin->set_value(15.0);
	paint_radius_spin->set_suffix("m");
	paint_radius_spin->set_tooltip_text("Brush radius");
	paint_row->add_child(paint_radius_spin);
	paint_strength_spin = memnew(SpinBox);
	paint_strength_spin->set_min(0.1);
	paint_strength_spin->set_max(20.0);
	paint_strength_spin->set_step(0.1);
	paint_strength_spin->set_value(4.0);
	paint_strength_spin->set_suffix("/s");
	paint_strength_spin->set_tooltip_text("How fast the material covers the ground");
	paint_row->add_child(paint_strength_spin);
	texture_button = memnew(MenuButton);
	texture_button->set_text("Texture");
	texture_button->set_flat(false);
	texture_button->set_tooltip_text("The pictures of the chosen material. A picture is shared by every material and place that uses it.");
	texture_button->get_popup()->add_item("Replace Colour...", 0);
	texture_button->get_popup()->add_item("Replace Normal...", 1);
	texture_button->get_popup()->add_separator();
	texture_button->get_popup()->add_item("Save Colour as PNG...", 2);
	texture_button->get_popup()->add_item("Save Normal as PNG...", 3);
	texture_button->get_popup()->add_separator();
	texture_button->get_popup()->add_item("Reset Colour", 4);
	texture_button->get_popup()->add_item("Reset Normal", 5);
	texture_button->get_popup()->connect(SceneStringName(id_pressed), callable_mp(this, &EDF6FieldSculptPlugin::_texture_menu));
	paint_row->add_child(texture_button);
	paint_reset_button = memnew(Button);
	paint_reset_button->set_text("Reset Paint");
	paint_reset_button->set_tooltip_text("Put every painted place back to its original materials (can be undone).");
	paint_reset_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_paint_reset_pressed));
	paint_row->add_child(paint_reset_button);
	paint_status = memnew(Label);
	paint_status->set_custom_minimum_size(Size2(160, 0));
	paint_status->set_clip_text(true);
	paint_row->add_child(paint_status);
	bar->add_child(paint_panel);
	paint_options->set_visible(false);
	toolbar->set_visible(false);
	add_control_to_container(CONTAINER_SPATIAL_EDITOR_MENU, toolbar);
	// The brush settings get a toolbar row of their own in the 3D toolbar's flow, so they wrap
	// under the tools instead of widening the editor past the window (UI rule 6).
	// toolbar -> context HBox -> context PanelContainer -> HFlowContainer.
	Node *flow = toolbar->get_parent() && toolbar->get_parent()->get_parent() ? toolbar->get_parent()->get_parent()->get_parent() : nullptr;
	if (Object::cast_to<HFlowContainer>(flow)) {
		for (Control *panel : { options, paint_options }) {
			bar->remove_child(panel);
			const Ref<Theme> theme = EditorNode::get_singleton() ? EditorNode::get_singleton()->get_editor_theme() : Ref<Theme>();
			if (theme.is_valid() && theme->has_stylebox(SNAME("ContextualToolbar"), EditorStringName(EditorStyles))) {
				panel->add_theme_style_override(SceneStringName(panel), theme->get_stylebox(SNAME("ContextualToolbar"), EditorStringName(EditorStyles)));
			}
			flow->add_child(panel);
		}
	} else {
		for (Control *panel : { options, paint_options }) {
			panel->add_theme_style_override(SceneStringName(panel), memnew(StyleBoxEmpty));
		}
	}
}

// Expand Terrain and Set Vegetation work on maps made with New Map or built with Build Map Copy
// (their folder has a Map Tools workspace): grey them out with the reason elsewhere instead of
// offering a command that only refuses.
void EDF6FieldSculptPlugin::_more_menu_sync(MenuButton *p_menu) {
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	const String dir = root ? String(root->get_meta(SNAME("edf6_native_original_mac_path"), String())).get_base_dir() : String();
	const bool generated = !dir.is_empty() && FileAccess::exists(dir.path_join("EDF6_MAP_TOOLS_WORKSPACE.json"));
	PopupMenu *popup = p_menu->get_popup();
	for (Button *b : { expand_button, veg_button, own_tree_button }) {
		for (int i = 0; i < popup->get_item_count(); i++) {
			if (ObjectID(uint64_t(popup->get_item_metadata(i))) != b->get_instance_id()) continue;
			popup->set_item_disabled(i, !generated);
			popup->set_item_tooltip(i, generated ? b->get_tooltip_text() :
					b->get_tooltip_text() + "\nOnly for maps made with EDF6 > New Map... or built with Build Map Copy (open that map, then Edit Map).");
		}
	}
}

void EDF6FieldSculptPlugin::_more_menu(int p_id, MenuButton *p_menu) {
	if (Button *b = Object::cast_to<Button>(ObjectDB::get_instance(ObjectID(uint64_t(p_menu->get_popup()->get_item_metadata(p_id)))))) {
		b->emit_signal(SceneStringName(pressed));
	}
}

EDF6FieldSculptPlugin::~EDF6FieldSculptPlugin() {
	_free_ring();
	for (Control *panel : { options, paint_options }) {
		if (panel && toolbar && panel->get_parent() != toolbar) {
			if (panel->get_parent()) panel->get_parent()->remove_child(panel);
			memdelete(panel);
		}
	}
	if (toolbar) {
		remove_control_from_container(CONTAINER_SPATIAL_EDITOR_MENU, toolbar);
		memdelete(toolbar);
	}
	if (singleton == this) {
		singleton = nullptr;
	}
}

void EDF6FieldSculptPlugin::_notification(int p_what) {
	if (p_what == NOTIFICATION_ENTER_TREE) {
		set_input_event_forwarding_always_enabled();
		if (!is_connected(SNAME("scene_changed"), callable_mp(this, &EDF6FieldSculptPlugin::_on_scene_changed))) {
			connect(SNAME("scene_changed"), callable_mp(this, &EDF6FieldSculptPlugin::_on_scene_changed));
		}
	}
	if (p_what == NOTIFICATION_PROCESS && stroke) {
		const uint64_t now = OS::get_singleton()->get_ticks_usec();
		const real_t seconds = MIN(real_t(now - last_dab_usec) / 1000000.0, (real_t)0.1);
		if (seconds >= 0.03) {
			last_dab_usec = now;
			paint_button->is_pressed() ? _paint_dab(seconds) : _dab(seconds);
		}
	}
}

String EDF6FieldSculptPlugin::_stem(EDF6MapObject3D *p_object) {
	return String(p_object->get_meta(SNAME("edf6_native_asset_name"), String())).to_lower().get_file().get_basename();
}

// The named Field, or the largest non-distant FIELD object with a resolved native FMB mesh.
EDF6MapObject3D *EDF6FieldSculptPlugin::_find_field_object(Node *p_root, Node3D **r_field, const String &p_stem, PackedStringArray *r_stems) {
	EDF6MapProject3D *project = Object::cast_to<EDF6MapProject3D>(p_root);
	if (!project || project->get_native_source_bindings_path().is_empty()) {
		return nullptr;
	}
	EDF6MapObject3D *best = nullptr;
	int best_surfaces = 0;
	const TypedArray<Node> objects = p_root->find_children("*", "EDF6MapObject3D", true, false);
	for (int i = 0; i < objects.size(); i++) {
		EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(objects[i]);
		if (!object || String(object->get_meta(SNAME("edf6_native_asset_role"), String())) != "FIELD") {
			continue;
		}
		const String asset = String(object->get_meta(SNAME("edf6_native_asset_name"), String())).to_lower();
		if (asset.contains("enkei") || asset.get_extension() != "fmep") {
			continue;
		}
		for (int c = 0; c < object->get_child_count(); c++) {
			Node3D *field = Object::cast_to<Node3D>(object->get_child(c));
			if (!field || !field->has_meta(SNAME("edf6_native_field_fmb_source_sha256"))) {
				continue;
			}
			const Array receipt = field->get_meta(SNAME("edf6_native_field_surface_source_receipt_v1"), Array());
			if (r_stems) {
				r_stems->push_back(_stem(object));
			}
			if (!p_stem.is_empty() && _stem(object) != p_stem) {
				continue;
			}
			if (receipt.size() > best_surfaces) {
				best_surfaces = receipt.size();
				best = object;
				if (r_field) {
					*r_field = field;
				}
			}
		}
	}
	return best;
}

void EDF6FieldSculptPlugin::_drop_session() {
	stroke = false;
	set_process(false);
	stroke_points.clear();
	stroke_before.clear();
	stroke_before_xyz.clear();
	paint_before.clear();
	paint.clear();
	session_stem = String();
	session_root = ObjectID();
	session_field = ObjectID();
	session_fmb = String();
	session_sha = String();
	plants_here.clear();
	core.clear();
	hover = EDF6FieldSculptCore::Hit();
	_free_ring();
}

bool EDF6FieldSculptPlugin::_ensure_session(Node *p_root, String &r_error) {
	if (p_root && session_root == p_root->get_instance_id() && ObjectDB::get_instance(session_field) &&
			(wanted_stem.is_empty() || wanted_stem == session_stem)) {
		return true;
	}
	_drop_session();
	Node3D *field = nullptr;
	EDF6MapObject3D *object = _find_field_object(p_root, &field, wanted_stem);
	if (!object || !field) {
		r_error = "this map has no native Field terrain";
		return false;
	}
	if (!field->is_inside_tree() || !field->get_global_transform().basis.is_equal_approx(Basis())) {
		r_error = "the Field is rotated or scaled";
		return false;
	}
	if (!core.build(field, r_error)) {
		return false;
	}
	if (!_load_heights(p_root, object, field, core, r_error)) {
		return false;
	}
	const String stem = _stem(object);
	const String fmb = stem + ".fmb";
	const String sha = String(field->get_meta(SNAME("edf6_native_field_fmb_source_sha256"))).to_lower();
	session_fmb = fmb;
	session_stem = stem;
	session_sha = sha;
	session_root = p_root->get_instance_id();
	session_field = field->get_instance_id();
	_classify_plants();
	_move_plants(nullptr, 0.0);
	return true;
}

bool EDF6FieldSculptPlugin::_load_heights(Node *p_root, EDF6MapObject3D *p_object, Node3D *p_field, EDF6FieldSculptCore &r_core, String &r_error) {
	const String stem = _stem(p_object);
	if (r_core.is_mesh_3d()) {
		const Dictionary saved_xyz = p_root->get_meta(_edit_key(p_root, "edf6_native_field_xyz_edits_v1", stem), Dictionary());
		if (saved_xyz.is_empty()) {
			return true;
		}
		if (String(saved_xyz.get("source_fmb", "")) != stem + ".fmb" ||
				String(saved_xyz.get("source_fmb_sha256", "")) != String(p_field->get_meta(SNAME("edf6_native_field_fmb_source_sha256"))).to_lower()) {
			r_error = "saved 3D terrain edits belong to another FMB";
			return false;
		}
		const PackedVector3Array pairs = saved_xyz.get("points", PackedVector3Array());
		for (int i = 0; i + 1 < pairs.size(); i += 2) {
			if (!r_core.set_original_xyz(pairs[i], pairs[i + 1])) {
				r_error = "a saved 3D terrain edit is not a point of this Field";
				return false;
			}
		}
		HashSet<uint32_t> changed;
		if (r_core.apply_xyz(pairs, changed) != 0) {
			r_error = "a saved 3D terrain edit is not a point of this Field";
			return false;
		}
		if (!changed.is_empty()) {
			r_core.upload(changed);
		}
		return true;
	}
	// The saved mesh already carries earlier edits; the original heights come from the scene data.
	const Dictionary saved = p_root->get_meta(_edit_key(p_root, "edf6_native_field_height_edits_v1", stem), Dictionary());
	if (saved.is_empty()) {
		return true;
	}
	if (String(saved.get("source_fmb", "")) != stem + ".fmb" ||
			String(saved.get("source_fmb_sha256", "")) != String(p_field->get_meta(SNAME("edf6_native_field_fmb_source_sha256"))).to_lower()) {
		r_error = "saved terrain edits belong to another FMB";
		return false;
	}
	const PackedFloat32Array rows = saved.get("points", PackedFloat32Array());
	PackedFloat32Array heights;
	for (int i = 0; i + 3 < rows.size(); i += 4) {
		if (!r_core.set_original(rows[i], rows[i + 1], rows[i + 2])) {
			r_error = "a saved terrain edit is not a point of this Field";
			return false;
		}
		heights.push_back(rows[i]);
		heights.push_back(rows[i + 1]);
		heights.push_back(rows[i + 3]);
	}
	HashSet<uint32_t> changed;
	if (r_core.apply_heights(heights, changed) != 0) {
		r_error = "a saved terrain edit is not a point of this Field";
		return false;
	}
	if (!changed.is_empty()) {
		r_core.upload(changed);
	}
	return true;
}

LocalVector<Pair<EDF6MapObject3D *, Node3D *>> EDF6FieldSculptPlugin::_all_fields(Node *p_root) {
	LocalVector<Pair<EDF6MapObject3D *, Node3D *>> out;
	PackedStringArray stems;
	_find_field_object(p_root, nullptr, String(), &stems);
	for (const String &stem : stems) {
		Node3D *field = nullptr;
		EDF6MapObject3D *object = _find_field_object(p_root, &field, stem);
		if (object && field) {
			out.push_back(Pair<EDF6MapObject3D *, Node3D *>(object, field));
		}
	}
	return out;
}

// A plant follows the terrain it stands on, which need not be the one it grows from (the plants of
// SK_IG_BASE502_ROCK01 stand on IG_BASE502). The same rule as native_field_plants.py.
void EDF6FieldSculptPlugin::_classify_plants() {
	constexpr real_t TOLERANCE = 0.5;
	plants_here.clear();
	Node *root = Object::cast_to<Node>(ObjectDB::get_instance(session_root));
	const LocalVector<Pair<EDF6MapObject3D *, Node3D *>> fields = _all_fields(root);
	LocalVector<EDF6FieldSculptCore> cores; // of the other terrains, made when one is needed
	LocalVector<int> state; // 0 = not made, 1 = ready, 2 = cannot be read
	cores.resize(fields.size());
	state.resize(fields.size());
	for (int &v : state) {
		v = 0;
	}
	const auto gap_on = [&](uint32_t p_field, const Vector3 &p_world) -> real_t {
		Node3D *field = fields[p_field].second;
		EDF6FieldSculptCore *ground = &core;
		if (field->get_instance_id() != session_field) {
			if (state[p_field] == 0) {
				String error;
				state[p_field] = field->get_global_transform().basis.is_equal_approx(Basis()) && cores[p_field].build(field, error) &&
								_load_heights(root, fields[p_field].first, field, cores[p_field], error)
						? 1
						: 2;
			}
			if (state[p_field] == 2) {
				return 1e20;
			}
			ground = &cores[p_field];
		}
		const Vector3 at = field->get_global_transform().affine_inverse().xform(p_world);
		real_t gap = 1e20;
		real_t delta = 0.0;
		return ground->ground_delta(at.x, at.z, at.y, gap, delta) ? gap : (real_t)1e20;
	};
	uint32_t here = 0;
	while (here < fields.size() && fields[here].second->get_instance_id() != session_field) {
		here++;
	}
	if (here == fields.size()) {
		return;
	}
	for (uint32_t f = 0; f < fields.size(); f++) {
		Node3D *plants = _find_vegetation(fields[f].second);
		for (int c = 0; plants && c < plants->get_child_count(); c++) {
			MultiMeshInstance3D *node = Object::cast_to<MultiMeshInstance3D>(plants->get_child(c));
			const Ref<MultiMesh> multi = node ? node->get_multimesh() : Ref<MultiMesh>();
			if (multi.is_null()) {
				continue;
			}
			const PackedFloat32Array base = node->get_meta(SNAME("edf6_plant_heights"), PackedFloat32Array());
			LocalVector<bool> follows;
			follows.resize(base.size());
			for (int i = 0; i < base.size(); i++) {
				Vector3 world = node->get_global_transform().xform(multi->get_instance_transform(i).origin);
				world.y = node->get_global_transform().origin.y + base[i];
				const real_t gap = gap_on(here, world);
				follows[i] = f == here ? gap < 1e19 : gap <= TOLERANCE;
				if (f != here && follows[i]) {
					follows[i] = gap_on(f, world) > gap;
				} else if (f == here && gap > TOLERANCE) {
					for (uint32_t o = 0; o < fields.size() && follows[i]; o++) {
						follows[i] = o == here || gap_on(o, world) > TOLERANCE;
					}
				}
			}
			plants_here.insert(node->get_instance_id(), follows);
		}
	}
}

StringName EDF6FieldSculptPlugin::_edit_key(Node *p_root, const char *p_base, const String &p_stem) {
	EDF6MapObject3D *main = _find_field_object(p_root, nullptr);
	return main && _stem(main) == p_stem ? StringName(p_base) : StringName(String(p_base) + "_" + p_stem);
}

// The FMB the scene was made from, or nothing when it is gone or changed.
String EDF6FieldSculptPlugin::_fmb_path(Node *p_root, EDF6MapObject3D *p_object, Node3D *p_field) {
	const String mac = p_root->get_meta(SNAME("edf6_native_original_mac_path"), String());
	const String stem = String(p_object->get_meta(SNAME("edf6_native_asset_name"))).get_file().get_basename();
	String fmb = mac.get_base_dir().path_join(stem + ".fmb");
	if (!FileAccess::exists(fmb)) {
		fmb = mac.get_base_dir().path_join(stem.to_upper() + ".FMB");
	}
	if (!FileAccess::exists(fmb) || FileAccess::get_sha256(fmb).to_lower() !=
					String(p_field->get_meta(SNAME("edf6_native_field_fmb_source_sha256"))).to_lower()) {
		return String();
	}
	return fmb;
}

bool EDF6FieldSculptPlugin::_ensure_paint(Node *p_root, String &r_error) {
	if (!_ensure_session(p_root, r_error)) {
		return false;
	}
	if (paint.is_open()) {
		return true;
	}
	Node3D *field = nullptr;
	EDF6MapObject3D *object = _find_field_object(p_root, &field, session_stem);
	const String path = object && field ? _fmb_path(p_root, object, field) : String();
	if (path.is_empty()) {
		r_error = "the FMB file this scene was made from is missing or changed";
		return false;
	}
	if (!paint.open(FileAccess::get_file_as_bytes(path), field, core.is_cave(), r_error)) {
		return false;
	}
	if (!_restore_materials(p_root, r_error)) {
		paint.clear();
		return false;
	}
	// The saved surface textures already carry earlier paint; the original weights come from the file.
	const Dictionary saved = p_root->get_meta(_edit_key(p_root, "edf6_native_field_paint_edits_v1", session_stem), Dictionary());
	if (!saved.is_empty()) {
		HashSet<uint32_t> changed;
		if (String(saved.get("source_fmb", "")) != session_fmb || String(saved.get("source_fmb_sha256", "")) != session_sha ||
				!paint.apply(saved.get("points", PackedInt32Array()), saved.get("weights", PackedByteArray()), changed)) {
			paint.clear();
			r_error = "saved terrain paint belongs to another FMB";
			return false;
		}
		paint.upload(changed);
	}
	_fill_materials();
	return true;
}

void EDF6FieldSculptPlugin::refresh_material_icons() {
	if (singleton && singleton->paint.is_open()) {
		const int selected = singleton->material_option->get_selected();
		singleton->_fill_materials();
		if (selected >= 0 && selected < singleton->material_option->get_item_count()) {
			singleton->material_option->select(selected);
		}
	}
}

void EDF6FieldSculptPlugin::_texture_menu(int p_id) {
	Node3D *field = ObjectDB::get_instance<Node3D>(session_field);
	EDF6NativeMaterialEditor *materials = EDF6NativeMaterialEditor::get_singleton();
	const int material = material_option->get_selected();
	if (!field || !materials || !paint.is_open() || material < 0) {
		return;
	}
	if (material >= paint.get_own_count()) {
		paint_status->set_text("only this map's own pictures");
		paint_status->set_tooltip_text("The pictures of an added material belong to another map; they cannot be replaced here.");
		return;
	}
	const bool normal = p_id % 2 == 1;
	const int layer = normal ? paint.get_normal_slice(material) : paint.get_color_slice(material);
	if (p_id < 2) {
		materials->replace_field_texture(field, layer, normal);
	} else if (p_id < 4) {
		materials->save_field_texture(field, layer, normal);
	} else {
		materials->reset_field_texture(field, layer, normal);
	}
}

void EDF6FieldSculptPlugin::_fill_materials() {
	material_option->clear();
	const Ref<ShaderMaterial> surface = paint.get_surface_material();
	const Ref<Texture2DArray> colors = surface.is_valid() ? surface->get_shader_parameter(SNAME("field_color_array")) : Variant();
	for (int i = 0; i < paint.get_material_count(); i++) {
		Ref<Texture2D> icon;
		const int slice = paint.get_color_slice(i);
		Ref<Image> image = colors.is_valid() && slice >= 0 && slice < colors->get_layers() ? colors->get_layer_data(slice) : Ref<Image>();
		if (image.is_valid() && !image->is_empty()) {
			image = image->duplicate();
			if (!image->is_compressed() || image->decompress() == OK) {
				image->clear_mipmaps();
				image->convert(Image::FORMAT_RGB8);
				image->resize(32, 32, Image::INTERPOLATE_TRILINEAR);
				icon = ImageTexture::create_from_image(image);
			}
		}
		const Array added = i < paint.get_own_count() ? Array() : Array(Dictionary(session_materials()).get("list", Array()));
		const int at = i - paint.get_own_count();
		const String name = at >= 0 && at < added.size() ? EDF6TerrainMaterialDialog::title(added[at]) : vformat("Map material %d", i + 1); // the FMB keeps no names for its own materials
		icon.is_valid() ? material_option->add_icon_item(icon, name, i) : material_option->add_item(name, i);
	}
}

static constexpr const char *MATERIALS_META = "edf6_native_field_materials_v1";

Dictionary EDF6FieldSculptPlugin::session_materials() const {
	Node *root = ObjectDB::get_instance<Node>(session_root);
	return root ? Dictionary(root->get_meta(_edit_key(root, MATERIALS_META, session_stem), Dictionary())) : Dictionary();
}

static Dictionary _resolved_authored_source(Node *p_root, const Dictionary &p_source) {
	Dictionary source = p_source.duplicate(true);
	for (const char *kind : {"color", "normal"}) {
		String path = source.get(kind, "");
		if (path.is_relative_path()) {
			path = p_root->get_scene_file_path().get_base_dir().path_join(path);
		}
		source[kind] = ProjectSettings::get_singleton()->globalize_path(path).simplify_path();
	}
	return source;
}

static String _field_normal_format(Node3D *p_field) {
	const Array normals = p_field->get_meta(SNAME("edf6_native_field_normal_cpu_images"), Array());
	const Ref<Image> normal = normals.is_empty() ? Ref<Image>() : Ref<Image>(normals[0]);
	return normal.is_valid() && normal->get_format() == Image::FORMAT_DXT5 ? "77" : "71";
}

static bool _prepare_authored_preview(const Dictionary &p_source, const String &p_format, const String &p_source_dir,
		String &r_dir, Dictionary &r_doc, String &r_error) {
	const String color = p_source.get("color", "");
	const String normal = p_source.get("normal", "");
	const String color_sha = p_source.get("color_sha256", "");
	const String normal_sha = p_source.get("normal_sha256", "");
	if (color_sha.length() != 64 || normal_sha.length() != 64 ||
			FileAccess::get_sha256(color) != color_sha || FileAccess::get_sha256(normal) != normal_sha) {
		r_error = "Authored texture changed or is missing";
		return false;
	}
	const String scale = String::num((double)p_source.get("scale_m", 20.0), 9);
	r_dir = EDF6TerrainMaterialDialog::folder().path_join("authored_v2_" + (color_sha + normal_sha + p_format + scale).sha256_text());
	List<String> args;
	for (const String &arg : {String("authored"), String("--color"), color, String("--normal"), normal,
			String("--color-sha256"), color_sha, String("--normal-sha256"), normal_sha,
			String("--normal-format"), p_format, String("--scale-m"), scale, String("--output"), r_dir}) {
		args.push_back(arg);
	}
	if (!p_source_dir.is_empty()) {
		args.push_back("--source-dir");
		args.push_back(p_source_dir);
	}
	if (!EDF6NativeModelLibrary::run_tool("native_field_materials.py", "Preparing authored terrain material", args, r_error)) {
		return false;
	}
	const Variant doc = JSON::parse_string(FileAccess::get_file_as_string(r_dir.path_join("material.json")));
	if (doc.get_type() != Variant::DICTIONARY) {
		r_error = "Invalid authored material preview";
		return false;
	}
	r_doc = doc;
	return true;
}

bool EDF6FieldSculptPlugin::_restore_materials(Node *p_root, String &r_error) {
	const Dictionary saved = session_materials();
	const Array list = saved.get("list", Array());
	Node3D *field = ObjectDB::get_instance<Node3D>(session_field);
	if (list.is_empty()) {
		return true;
	}
	if (String(saved.get("source_fmb_sha256", "")) != session_sha || (int)saved.get("own", -1) != paint.get_own_count()) {
		r_error = "added terrain materials belong to another FMB";
		return false;
	}
	for (int i = 0; i < list.size(); i++) {
		const Dictionary entry = list[i];
		String folder = entry.get("folder", "");
		Dictionary doc = entry.get("doc", Dictionary());
		if (entry.has("authored")) {
			if (!_prepare_authored_preview(_resolved_authored_source(p_root, entry["authored"]),
					_field_normal_format(field), String(), folder, doc, r_error)) {
				return false;
			}
		}
		if (!paint.add_material(doc, folder, field, r_error)) {
			return false;
		}
	}
	return paint.refresh_surface(field, r_error);
}

// Added materials of a scene that has just been opened.
void EDF6FieldSculptPlugin::_restore_added(ObjectID p_root) {
	Node *root = ObjectDB::get_instance<Node>(p_root);
	EditorInterface *editor = get_editor_interface();
	if (!root || !root->is_inside_tree() || !editor || editor->get_edited_scene_root() != root) {
		return;
	}
	const String wanted = wanted_stem;
	for (const Pair<EDF6MapObject3D *, Node3D *> &pair : _all_fields(root)) {
		const String stem = _stem(pair.first);
		if (root->has_meta(_edit_key(root, MATERIALS_META, stem))) {
			wanted_stem = stem;
			String error;
			if (!_ensure_paint(root, error)) {
				ERR_PRINT("EDF6 paint: " + error);
			}
		}
	}
	wanted_stem = wanted;
	if (wanted.is_empty() && field_option->get_item_count() > 1) {
		_drop_session(); // the next brush opens the main terrain
	}
}

int EDF6FieldSculptPlugin::_add_material(Node *p_root, const Dictionary &p_source, String &r_error) {
	Node3D *field = ObjectDB::get_instance<Node3D>(session_field);
	const bool authored = p_source.has("authored");
	Dictionary source = p_source.get("authored", Dictionary());
	Dictionary input_source = source.duplicate(true);
	const String family = p_source.get("family", "");
	const String fmb = p_source.get("fmb", "");
	const int index = p_source.get("index", -1);
	if (!field || !paint.is_open() || (!authored && (!family.is_valid_ascii_identifier() || !fmb.get_basename().is_valid_ascii_identifier() || index < 0))) {
		r_error = "unknown material";
		return -1;
	}
	String source_dir;
	if (authored) {
		if (p_root->get_scene_file_path().is_empty()) {
			r_error = "Save the map scene before importing textures";
			return -1;
		}
		input_source = _resolved_authored_source(p_root, source);
		const String relative_dir = "Source/FieldMaterials";
		source_dir = ProjectSettings::get_singleton()->globalize_path(p_root->get_scene_file_path().get_base_dir().path_join(relative_dir));
		for (const char *kind : {"color", "normal"}) {
			const String sha = input_source.get(String(kind) + "_sha256", "");
			const String path = input_source.get(kind, "");
			if (sha.length() != 64 || FileAccess::get_sha256(path) != sha) {
				r_error = "Authored texture source changed";
				return -1;
			}
			source[kind] = relative_dir.path_join(sha + "." + path.get_extension().to_lower());
		}
	}
	Dictionary saved = session_materials().duplicate(true);
	Array list = saved.get("list", Array());
	for (int i = 0; i < list.size(); i++) {
		const Dictionary entry = list[i];
		if (authored ? entry.get("authored", Dictionary()) == source : (!entry.has("authored") && entry["family"] == p_source["family"] && entry["fmb"] == p_source["fmb"] && (int)entry["index"] == index)) {
			return paint.get_own_count() + i;
		}
	}
	const String format = _field_normal_format(field);
	String dir;
	Dictionary doc;
	if (authored) {
		if (!_prepare_authored_preview(input_source, format, source_dir, dir, doc, r_error)) {
			return -1;
		}
	} else {
		dir = EDF6TerrainMaterialDialog::folder().path_join(vformat("%s_%s_%d_%s", family, fmb.get_basename(), index, format));
		if (!FileAccess::exists(dir.path_join("material.json"))) {
			DirAccess::make_dir_recursive_absolute(dir);
			List<String> args;
			for (const String &arg : { String("fetch"), String("--family"), family, String("--fmb"), fmb, String("--index"), itos(index),
					 String("--normal-format"), format, String("--output"), dir }) {
				args.push_back(arg);
			}
			if (!EDF6NativeModelLibrary::run_tool("native_field_materials.py", "Reading " + EDF6TerrainMaterialDialog::title(p_source), args, r_error)) {
				return -1;
			}
		}
		const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(dir.path_join("material.json")));
		if (parsed.get_type() != Variant::DICTIONARY) {
			r_error = "Invalid terrain material";
			return -1;
		}
		doc = parsed;
	}
	if (!paint.add_material(doc, dir, field, r_error)) {
		return -1;
	}
	if (!paint.refresh_surface(field, r_error)) {
		return -1;
	}
	Dictionary entry;
	if (authored) {
		entry["authored"] = source;
		entry["name"] = String(input_source.get("color", "")).get_file();
	} else {
		entry["family"] = family;
		entry["fmb"] = fmb;
		entry["index"] = index;
	}
	entry["doc"] = doc;
	entry["folder"] = dir;
	list.push_back(entry);
	saved["list"] = list;
	saved["own"] = paint.get_own_count();
	saved["source_fmb"] = session_fmb;
	saved["source_fmb_sha256"] = session_sha;
	p_root->set_meta(_edit_key(p_root, MATERIALS_META, session_stem), saved);
	return paint.get_own_count() + list.size() - 1;
}

void EDF6FieldSculptPlugin::_add_material_pressed() {
	if (!paint.is_open()) {
		return;
	}
	if (!material_dialog) {
		material_dialog = memnew(EDF6TerrainMaterialDialog);
		material_dialog->connect("materials_chosen", callable_mp(this, &EDF6FieldSculptPlugin::_materials_chosen));
		EditorInterface::get_singleton()->get_base_control()->add_child(material_dialog);
	}
	String error;
	if (!material_dialog->load_catalog(error)) {
		paint_status->set_text(error);
		paint_status->set_tooltip_text(error);
		ERR_PRINT("EDF6 paint: " + error);
		// Source-owned import remains available without the catalog.
	}
	callable_mp(material_dialog, &EDF6TerrainMaterialDialog::open).call_deferred();
}

void EDF6FieldSculptPlugin::_materials_chosen(const Array &p_materials) {
	EditorInterface *editor = get_editor_interface();
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	if (!root || session_root != root->get_instance_id()) {
		return;
	}
	int last = -1;
	String error;
	{
		EDF6Progress::Scope progress("Add Material");
		for (int i = 0; i < p_materials.size(); i++) {
			const String title = EDF6TerrainMaterialDialog::title(p_materials[i]);
			EDF6Progress::phase("Reading " + title, float(i) / p_materials.size(), float(i + 1) / p_materials.size());
			const int added = _add_material(root, p_materials[i], error);
			last = added >= 0 ? added : last;
		}
	}
	_fill_materials();
	if (last >= 0) {
		material_option->select(material_option->get_item_index(last));
		EditorUndoRedoManager::get_singleton()->set_history_as_unsaved(EditorUndoRedoManager::get_singleton()->get_history_id_for_object(root));
	}
	paint_status->set_text(error.is_empty() ? vformat("%d materials", paint.get_material_count()) : error);
	paint_status->set_tooltip_text(error);
	if (!error.is_empty()) {
		ERR_PRINT("EDF6 paint: " + error);
	}
}

int EDF6FieldSculptPlugin::add_material(const String &p_family, const String &p_fmb, int p_index) {
	Dictionary source;
	source["family"] = p_family;
	source["fmb"] = p_fmb;
	source["index"] = p_index;
	Array one;
	one.push_back(source);
	_materials_chosen(one);
	return material_option->get_selected_id();
}

Transform3D EDF6FieldSculptPlugin::_field_transform() const {
	Node3D *field = Object::cast_to<Node3D>(ObjectDB::get_instance(session_field));
	return field && field->is_inside_tree() ? field->get_global_transform() : Transform3D();
}

void EDF6FieldSculptPlugin::_on_scene_changed(Node *p_root) {
	if (p_root && session_root == p_root->get_instance_id()) {
		return; // same scene, e.g. after a save
	}
	if (stroke) {
		_end_stroke();
	}
	_drop_session();
	if (sculpt_button->is_pressed()) {
		sculpt_button->set_pressed(false);
	}
	if (paint_button->is_pressed()) {
		paint_button->set_pressed(false);
	}
	wanted_stem = String();
	_update_fields(p_root);
	const bool has_field = _find_field_object(p_root, nullptr) != nullptr;
	toolbar->set_visible(has_field);
	if (has_field) {
		callable_mp(this, &EDF6FieldSculptPlugin::_attach_vegetation).call_deferred(p_root->get_instance_id());
		callable_mp(this, &EDF6FieldSculptPlugin::_restore_added).call_deferred(p_root->get_instance_id());
	}
}

void EDF6FieldSculptPlugin::grow_plants_now(Node *p_root) {
	if (singleton && p_root) {
		singleton->_attach_vegetation(p_root->get_instance_id());
	}
}

Node3D *EDF6FieldSculptPlugin::_find_vegetation(Node3D *p_field) {
	for (int i = 0; p_field && i < p_field->get_child_count(true); i++) {
		Node3D *child = Object::cast_to<Node3D>(p_field->get_child(i, true));
		if (child && child->has_meta(SNAME("edf6_vegetation_drawn"))) {
			return child;
		}
	}
	return nullptr;
}

// The editable scene keeps no vegetation. Grow it from the map files it was imported from, as
// an internal, unowned child (never saved, exported or selected), only if they are unchanged.
void EDF6FieldSculptPlugin::_attach_vegetation(ObjectID p_root) {
	EDF6MapProject3D *root = Object::cast_to<EDF6MapProject3D>(ObjectDB::get_instance(p_root));
	if (!root || !root->is_inside_tree() || attaching) {
		return;
	}
	int drawn = 0;
	int unresolved = 0;
	int grass = 0;
	int grass_drawn = 0;
	bool edited = false;
	const LocalVector<Pair<EDF6MapObject3D *, Node3D *>> fields = _all_fields(root);
	Vector<String> stems;
	for (const Pair<EDF6MapObject3D *, Node3D *> &pair : fields) {
		stems.push_back(_stem(pair.first));
	}
	for (const String &stem : stems) {
		Node3D *field = nullptr;
		EDF6MapObject3D *object = _find_field_object(root, &field, stem); // again: drawing progress frames may have changed the scene
		if (!object || !field) {
			continue;
		}
		edited = edited || root->has_meta(_edit_key(root, "edf6_native_field_height_edits_v1", stem));
		Node3D *plants = _find_vegetation(field);
		if (!plants) {
			const String mac = root->get_meta(SNAME("edf6_native_original_mac_path"), String());
			const String rab = root->get_meta(SNAME("edf6_native_original_rab_path"), String());
			const String fmb = _fmb_path(root, object, field);
			if (!FileAccess::exists(mac) || !FileAccess::exists(rab) || fmb.is_empty() ||
					FileAccess::get_sha256(mac).to_lower() != root->get_native_source_mac_sha256() ||
					FileAccess::get_sha256(rab).to_lower() != root->get_native_source_rab_sha256()) {
				plants_button->set_tooltip_text("Plants are not shown: the map files this scene was made from are missing or changed.");
				plants_button->set_disabled(true);
				return;
			}
			attaching = true; // the progress window draws frames, which may ask for the plants again
			const ObjectID field_id = field->get_instance_id();
			const EDF6FieldVegetation::BuildResult grown = EDF6FieldVegetation::build(
					FileAccess::get_file_as_bytes(mac), FileAccess::get_file_as_bytes(rab), FileAccess::get_file_as_bytes(fmb));
			attaching = false;
			root = Object::cast_to<EDF6MapProject3D>(ObjectDB::get_instance(p_root));
			field = ObjectDB::get_instance<Node3D>(field_id);
			if (!root || !field) {
				if (grown.root) {
					memdelete(grown.root);
				}
				return;
			}
			if (!grown.error.is_empty()) {
				WARN_PRINT("EDF6 Field vegetation of " + stem + ": " + grown.error);
			}
			plants = grown.root;
			if (plants) {
				// Stored plant heights are world heights; the Field placement adds its own (+80 m on IG_PLATEAU).
				plants->set_position(Vector3(0, -field->get_global_transform().origin.y, 0));
				field->add_child(plants, false, Node::INTERNAL_MODE_BACK);
			}
		}
		if (plants) {
			drawn += (int)plants->get_meta(SNAME("edf6_vegetation_drawn"));
			unresolved += (int)plants->get_meta(SNAME("edf6_vegetation_unresolved"));
			grass_drawn += (int)plants->get_meta(SNAME("edf6_vegetation_grass_drawn"), 0);
			grass += (int)plants->get_meta(SNAME("edf6_vegetation_grass_cells"));
			plants->set_visible(plants_button->is_pressed());
		}
	}
	plants_button->set_disabled(drawn == 0 && grass_drawn == 0);
	if (drawn == 0 && grass_drawn == 0) {
		plants_button->set_tooltip_text("This map's terrain grows no vegetation that can be drawn.");
		return;
	}
	plants_button->set_tooltip_text(vformat("%d trees, shrubs and small objects grown by the terrain (%d could not be drawn, %d of %d grass cells drawn). Preview only: never saved with the scene.",
			drawn, unresolved, grass_drawn, grass));
	if (session_root == p_root) {
		_classify_plants(); // the plants came after the session
		_move_plants(nullptr, 0.0);
	}
	if (edited) {
		// Every edited terrain moves the plants that stand on it.
		const String wanted = wanted_stem;
		const String open_stem = session_stem;
		for (const String &stem : stems) {
			if (!root->has_meta(_edit_key(root, "edf6_native_field_height_edits_v1", stem))) {
				continue;
			}
			wanted_stem = stem;
			String error;
			if (!_ensure_session(root, error)) {
				ERR_PRINT("EDF6 F3 sculpt: " + error);
			}
		}
		wanted_stem = wanted;
		String error;
		if (!open_stem.is_empty() && session_stem != open_stem) {
			wanted_stem = open_stem;
			_ensure_session(root, error);
			wanted_stem = wanted;
		} else if (wanted_stem.is_empty() && stems.size() > 1) {
			_drop_session(); // the next brush opens the main terrain
		}
	}
}

void EDF6FieldSculptPlugin::_plants_toggled(bool p_on) {
	EditorInterface *editor = get_editor_interface();
	for (const Pair<EDF6MapObject3D *, Node3D *> &pair : _all_fields(editor ? editor->get_edited_scene_root() : nullptr)) {
		if (Node3D *plants = _find_vegetation(pair.second)) {
			plants->set_visible(p_on);
		}
	}
}

// Plants stand where the MAC puts them plus the change of the ground under them, exactly as
// Build Map Copy writes it. `p_center` limits the work to one brush dab.
void EDF6FieldSculptPlugin::_move_plants(const Vector3 *p_center, real_t p_radius) {
	const Transform3D to_field = _field_transform().affine_inverse();
	for (const KeyValue<ObjectID, LocalVector<bool>> &kv : plants_here) {
		MultiMeshInstance3D *node = ObjectDB::get_instance<MultiMeshInstance3D>(kv.key);
		const Ref<MultiMesh> multi = node ? node->get_multimesh() : Ref<MultiMesh>();
		if (multi.is_null()) {
			continue;
		}
		const PackedFloat32Array base = node->get_meta(SNAME("edf6_plant_heights"), PackedFloat32Array());
		const Transform3D node_to_field = to_field * node->get_global_transform();
		if (p_center && node->has_meta(SNAME("edf6_grass_batch_center"))) {
			const Vector3 center = node_to_field.xform(Vector3(node->get_meta(SNAME("edf6_grass_batch_center"))));
			// A 32 m batch spans at most 46 m diagonally from any of its plants.
			if (Vector2(center.x - p_center->x, center.z - p_center->z).length() > p_radius + 106.0) {
				continue;
			}
		}
		for (int i = 0; i < base.size() && i < (int)kv.value.size(); i++) {
			if (!kv.value[i]) {
				continue;
			}
			Transform3D at = multi->get_instance_transform(i);
			const Vector3 stood = node_to_field.xform(Vector3(at.origin.x, base[i], at.origin.z));
			if (p_center && Vector2(stood.x - p_center->x, stood.z - p_center->z).length() > p_radius + 60.0) {
				continue;
			}
			real_t gap = 0.0;
			real_t delta = 0.0;
			if (!core.ground_delta(stood.x, stood.z, stood.y, gap, delta)) {
				continue;
			}
			const real_t y = base[i] + delta;
			if (at.origin.y != y) {
				at.origin.y = y;
				multi->set_instance_transform(i, at);
			}
		}
	}
}

void EDF6FieldSculptPlugin::edited_scene_changed() {
	EditorInterface *editor = get_editor_interface();
	_on_scene_changed(editor ? editor->get_edited_scene_root() : nullptr);
}

void EDF6FieldSculptPlugin::_update_fields(Node *p_root) {
	PackedStringArray stems;
	EDF6MapObject3D *main = _find_field_object(p_root, nullptr, String(), &stems);
	field_option->clear();
	for (const String &stem : stems) {
		field_option->add_item(stem);
		field_option->set_item_metadata(-1, stem);
		if (main && stem == (wanted_stem.is_empty() ? _stem(main) : wanted_stem)) {
			field_option->select(field_option->get_item_count() - 1);
		}
	}
	field_option->set_visible(is_sculpting() && stems.size() > 1);
}

void EDF6FieldSculptPlugin::_field_selected(int p_index) {
	select_field(field_option->get_item_metadata(p_index));
}

bool EDF6FieldSculptPlugin::select_field(const String &p_stem) {
	if (stroke) {
		_end_stroke();
	}
	EditorInterface *editor = get_editor_interface();
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	if (!_find_field_object(root, nullptr, p_stem)) {
		return false;
	}
	_free_ring();
	wanted_stem = p_stem;
	_update_fields(root);
	if (sculpt_button->is_pressed()) {
		_toggled(true);
	} else if (paint_button->is_pressed()) {
		_paint_toggled(true);
	}
	return !is_sculpting() || session_stem == p_stem;
}

void EDF6FieldSculptPlugin::_paint_toggled(bool p_on) {
	if (p_on && sculpt_button->is_pressed()) {
		sculpt_button->set_pressed(false);
	}
	paint_options->set_visible(p_on);
	EditorInterface *editor = get_editor_interface();
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	_update_fields(root);
	if (!p_on) {
		if (stroke) {
			_end_stroke();
		}
		_free_ring();
		return;
	}
	String error;
	if (!_ensure_paint(root, error)) {
		paint_button->set_pressed_no_signal(false);
		paint_button->set_tooltip_text("Paint Terrain: " + error);
		paint_options->set_visible(false);
		_update_fields(root);
		ERR_PRINT("EDF6 paint: " + error);
		return;
	}
	paint_status->set_text(vformat("%d materials", paint.get_material_count()));
}

bool EDF6FieldSculptPlugin::set_painting(bool p_on) {
	paint_button->set_pressed(p_on);
	return paint_button->is_pressed() == p_on;
}

void EDF6FieldSculptPlugin::_paint_dab(real_t p_seconds) {
	if (!hover.valid || !paint.is_open()) {
		return;
	}
	HashSet<uint32_t> changed;
	const real_t amount = 1.0 - Math::exp(-paint_strength_spin->get_value() * p_seconds);
	paint_refused = MAX(paint_refused, paint.dab(hover.position, paint_radius_spin->get_value(), material_option->get_selected_id(), amount, changed, paint_before));
	if (!changed.is_empty()) {
		paint.upload(changed);
	}
	paint_status->set_text(paint_refused > 0 ? vformat("%d tiles cannot take this material", paint_refused) : String());
}

void EDF6FieldSculptPlugin::_store_paint(Node *p_root) {
	PackedInt32Array points;
	PackedByteArray weights;
	paint.collect(points, weights);
	const StringName key = _edit_key(p_root, "edf6_native_field_paint_edits_v1", session_stem);
	if (points.is_empty()) {
		if (p_root->has_meta(key)) {
			p_root->remove_meta(key);
		}
		paint_status->set_text("no paint");
		return;
	}
	Dictionary data;
	data["source_fmb"] = session_fmb;
	data["source_fmb_sha256"] = session_sha;
	data["points"] = points;
	data["weights"] = weights;
	p_root->set_meta(key, data);
	paint_status->set_text(vformat("%d points painted", points.size() / 2));
	if (paint_refused > 0) {
		paint_status->set_text(paint_status->get_text() + vformat(", %d tiles full", paint_refused));
		paint_status->set_tooltip_text("The game has no shader in this map for one more material in those tiles of the terrain. Use a material they already have.");
	}
}

void EDF6FieldSculptPlugin::_commit_paint(Node *p_root, const String &p_name, const PackedInt32Array &p_points, const PackedByteArray &p_before, const PackedByteArray &p_after) {
	EditorUndoRedoManager *undo = get_undo_redo();
	undo->create_action(p_name, UndoRedo::MERGE_DISABLE, p_root);
	undo->add_do_method(this, SNAME("_apply_paint"), p_root, p_points, p_after, session_stem);
	undo->add_undo_method(this, SNAME("_apply_paint"), p_root, p_points, p_before, session_stem);
	undo->commit_action();
}

void EDF6FieldSculptPlugin::_apply_paint(Object *p_root, const PackedInt32Array &p_points, const PackedByteArray &p_weights, const String &p_stem) {
	Node *root = Object::cast_to<Node>(p_root);
	String error = "no scene";
	wanted_stem = p_stem;
	if (!root || !_ensure_paint(root, error)) {
		ERR_PRINT("EDF6 paint: " + error);
		return;
	}
	_update_fields(root);
	HashSet<uint32_t> changed;
	if (!paint.apply(p_points, p_weights, changed)) {
		ERR_PRINT("EDF6 paint: a terrain point of this action could not be set");
	}
	paint.upload(changed);
	_store_paint(root);
}

void EDF6FieldSculptPlugin::_paint_reset_pressed() {
	EditorInterface *editor = get_editor_interface();
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	String error = "no scene";
	if (!root || !_ensure_paint(root, error)) {
		paint_status->set_text(error);
		return;
	}
	PackedInt32Array points;
	PackedByteArray now, original;
	paint.collect(points, now);
	if (points.is_empty()) {
		paint_status->set_text("no paint");
		return;
	}
	PackedInt32Array same;
	for (int i = 0; i < points.size(); i += 2) {
		const uint64_t key = (uint64_t(points[i]) << 32) | uint32_t(points[i + 1]);
		EDF6FieldPaintCore::append(key, paint.get_originals()[key], same, original);
	}
	_commit_paint(root, "Reset Paint", points, now, original);
}

Dictionary EDF6FieldSculptPlugin::paint_at_ray(const Vector3 &p_origin, const Vector3 &p_direction, int p_material, real_t p_radius, real_t p_strength, real_t p_seconds) {
	Dictionary out;
	out["hit"] = false;
	if (!paint_button->is_pressed() || !paint.is_open()) {
		return out;
	}
	const Transform3D inverse = _field_transform().affine_inverse();
	hover = core.raycast(inverse.xform(p_origin), inverse.basis.xform(p_direction));
	if (!hover.valid) {
		return out;
	}
	out["hit"] = true;
	out["position"] = hover.position;
	out["material_before"] = paint.pick(hover.position);
	material_option->select(material_option->get_item_index(p_material));
	paint_radius_spin->set_value(p_radius);
	paint_strength_spin->set_value(p_strength);
	_begin_stroke(false);
	for (real_t t = 0.0; t < p_seconds; t += 0.05) {
		_paint_dab(0.05);
	}
	out["points"] = (int)paint_before.size();
	out["refused"] = paint_refused;
	out["material_after"] = paint.pick(hover.position);
	_end_stroke();
	return out;
}

void EDF6FieldSculptPlugin::_toggled(bool p_on) {
	if (p_on && paint_button->is_pressed()) {
		paint_button->set_pressed(false);
	}
	options->set_visible(p_on);
	_update_fields(get_editor_interface() ? get_editor_interface()->get_edited_scene_root() : nullptr);
	if (!p_on) {
		if (stroke) {
			_end_stroke();
		}
		_free_ring();
		_free_carve_markers();
		return;
	}
	EditorInterface *editor = get_editor_interface();
	String error;
	bool ready = _ensure_session(editor ? editor->get_edited_scene_root() : nullptr, error);
	if (!ready) {
		sculpt_button->set_pressed_no_signal(false);
		sculpt_button->set_tooltip_text("Sculpt Terrain: " + error);
		options->set_visible(false);
		_update_fields(editor ? editor->get_edited_scene_root() : nullptr);
		ERR_PRINT("EDF6 F3 sculpt: " + error);
		return;
	}
	Node *scene_root = editor ? editor->get_edited_scene_root() : nullptr;
	carve_source_dir = core.is_mesh_3d() ? _new_cave_dir(scene_root) : String();
	rock_option->set_visible(core.is_mesh_3d());
	rock_option->set_item_disabled(1, carve_source_dir.is_empty());
	rock_option->set_item_disabled(2, carve_source_dir.is_empty());
	if (core.is_mesh_3d() != cave_brush) {
		// 25 m is right for a field, but wider than most tunnels.
		cave_brush = core.is_mesh_3d();
		const real_t radius = radius_spin->get_value(), strength = strength_spin->get_value();
		radius_spin->set_value(other_radius);
		strength_spin->set_value(other_strength);
		other_radius = radius;
		other_strength = strength;
	}
	tool_option->set_item_text(tool_option->get_item_index(EDF6FieldSculptCore::TOOL_RAISE), cave_brush ? "Add Rock" : "Raise");
	tool_option->set_item_text(tool_option->get_item_index(EDF6FieldSculptCore::TOOL_LOWER), cave_brush ? "Dig" : "Lower");
	_show_tool_options();
	carve_build_button->set_visible(!carve_source_dir.is_empty());
	rock_option->select(0);
	if (!carve_source_dir.is_empty()) {
		_draw_carves(scene_root);
	}
	if (core.is_mesh_3d()) {
		follow_button->set_visible(false);
		String text = vformat("%d points (3D mesh cave; saved copy not yet run in EDF6)", core.get_point_count());
		status->set_text(text);
		status->set_tooltip_text(text);
	} else {
		follow_button->set_visible(true);
		String text = vformat("%d points", core.get_point_count());
		if (core.get_locked_count() > 0) {
			text += vformat(", %d locked", core.get_locked_count());
		}
		status->set_text(text);
		status->set_tooltip_text(text + " (locked: several heights at one place, not editable)");
	}
}

bool EDF6FieldSculptPlugin::set_sculpting(bool p_on) {
	sculpt_button->set_pressed(p_on);
	return sculpt_button->is_pressed() == p_on;
}

void EDF6FieldSculptPlugin::_free_ring() {
	Node *ring = Object::cast_to<Node>(ObjectDB::get_instance(ring_id));
	if (ring) {
		if (ring->get_parent()) {
			ring->get_parent()->remove_child(ring);
		}
		memdelete(ring);
	}
	ring_id = ObjectID();
	ring_mesh.unref();
}

void EDF6FieldSculptPlugin::_update_hover(Camera3D *p_camera, const Vector2 &p_position) {
	const Transform3D inverse = _field_transform().affine_inverse();
	hover = core.raycast(inverse.xform(p_camera->project_ray_origin(p_position)),
			inverse.basis.xform(p_camera->project_ray_normal(p_position)));
	_draw_ring();
}

void EDF6FieldSculptPlugin::_show_tool_options() {
	wave_spin->set_visible(tool_option->get_selected_id() == EDF6FieldSculptCore::TOOL_WAVES);
}

void EDF6FieldSculptPlugin::_draw_ring() {
	Node3D *field = Object::cast_to<Node3D>(ObjectDB::get_instance(session_field));
	MeshInstance3D *ring = Object::cast_to<MeshInstance3D>(ObjectDB::get_instance(ring_id));
	if (!field || !hover.valid) {
		if (ring) {
			ring->set_visible(false);
		}
		return;
	}
	if (!ring) {
		ring_mesh.instantiate();
		ring = memnew(MeshInstance3D);
		ring_id = ring->get_instance_id();
		ring->set_name("EDF6FieldSculptRing");
		ring->set_mesh(ring_mesh);
		ring->set_cast_shadows_setting(GeometryInstance3D::SHADOW_CASTING_SETTING_OFF);
		Ref<StandardMaterial3D> material;
		material.instantiate();
		material->set_shading_mode(BaseMaterial3D::SHADING_MODE_UNSHADED);
		material->set_flag(BaseMaterial3D::FLAG_DISABLE_DEPTH_TEST, true);
		material->set_flag(BaseMaterial3D::FLAG_DISABLE_FOG, true);
		material->set_albedo(Color(1.0, 0.85, 0.2));
		ring->set_material_override(material);
		field->add_child(ring, false, Node::INTERNAL_MODE_BACK); // no owner: never saved
	}
	ring->set_visible(true);
	ring_mesh->clear_surfaces();
	ring_mesh->surface_begin(Mesh::PRIMITIVE_LINE_STRIP);
	const real_t radius = veg_drag_active ? real_t(veg_drag_stamp.get("radius", 32.0)) : (paint_button->is_pressed() ? paint_radius_spin : radius_spin)->get_value();
	if (core.is_mesh_3d()) {
		const Vector3 n = hover.normal.is_zero_approx() ? Vector3(0, 1, 0) : hover.normal.normalized();
		const Vector3 ref = Math::abs(n.y) < 0.9 ? Vector3(0, 1, 0) : Vector3(1, 0, 0);
		const Vector3 u = ref.cross(n).normalized();
		const Vector3 v = n.cross(u).normalized();
		for (int i = 0; i <= 64; i++) {
			const real_t angle = Math::TAU * i / 64.0;
			const Vector3 at = hover.position + (u * Math::cos(angle) + v * Math::sin(angle)) * radius + n * 0.15;
			ring_mesh->surface_add_vertex(at);
		}
	} else {
		for (int i = 0; i <= 64; i++) {
			const real_t angle = Math::TAU * i / 64.0;
			Vector3 at = hover.position + Vector3(Math::cos(angle), 0, Math::sin(angle)) * radius;
			real_t y = hover.position.y;
			if (core.height_at(at.x, at.z, 8.0, y)) {
				at.y = y;
			}
			ring_mesh->surface_add_vertex(at + Vector3(0, 0.3, 0));
		}
	}
	ring_mesh->surface_end();
}

void EDF6FieldSculptPlugin::_begin_stroke(bool p_invert) {
	stroke = true;
	stroke_invert = p_invert;
	stroke_flatten_y = hover.position.y;
	stroke_flatten_pos = hover.position;
	stroke_flatten_normal = hover.normal;
	stroke_points.clear();
	stroke_before.clear();
	stroke_before_xyz.clear();
	paint_before.clear();
	paint_refused = 0;
	veg_drag_points.clear();
	last_dab_usec = OS::get_singleton()->get_ticks_usec();
	set_process(true);
	if (veg_drag_active) {
		_veg_drag_dab();
	} else {
		paint_button->is_pressed() ? _paint_dab(0.1) : _dab(0.03); // a single click already does something
	}
}

void EDF6FieldSculptPlugin::_dab(real_t p_seconds) {
	if (!hover.valid) {
		return;
	}
	if (veg_drag_active) {
		_veg_drag_dab();
		return;
	}
	EDF6FieldSculptCore::Tool tool = (EDF6FieldSculptCore::Tool)tool_option->get_selected_id();
	if (stroke_invert && tool == EDF6FieldSculptCore::TOOL_RAISE) {
		tool = EDF6FieldSculptCore::TOOL_LOWER;
	} else if (stroke_invert && tool == EDF6FieldSculptCore::TOOL_LOWER) {
		tool = EDF6FieldSculptCore::TOOL_RAISE;
	}
	HashSet<uint32_t> changed;
	if (core.is_mesh_3d()) {
		HashMap<uint32_t, Vector3> before_xyz;
		core.dab_3d(tool, hover.position, hover.normal, stroke_flatten_pos, stroke_flatten_normal, radius_spin->get_value(), strength_spin->get_value() * p_seconds, changed, before_xyz, wave_spin->get_value(), &stroke_before_xyz);
		if (changed.is_empty()) {
			return;
		}
		for (const KeyValue<uint32_t, Vector3> &kv : before_xyz) {
			if (!stroke_before_xyz.has(kv.key)) {
				stroke_before_xyz.insert(kv.key, kv.value);
			}
			stroke_points.insert(kv.key);
		}
		core.upload(changed);
		_draw_ring();
		return;
	}
	HashMap<uint32_t, float> before;
	core.dab(tool, hover.position, radius_spin->get_value(), strength_spin->get_value() * p_seconds, stroke_flatten_y, changed, before, wave_spin->get_value());
	if (changed.is_empty()) {
		return;
	}
	for (const KeyValue<uint32_t, float> &kv : before) {
		if (!stroke_before.has(kv.key)) {
			stroke_before.insert(kv.key, kv.value);
		}
		stroke_points.insert(kv.key);
	}
	core.upload(changed);
	_move_plants(&hover.position, radius_spin->get_value());
	real_t y;
	if (core.height_at(hover.position.x, hover.position.z, 8.0, y)) {
		hover.position.y = y;
	}
	_draw_ring();
}

void EDF6FieldSculptPlugin::_end_stroke() {
	stroke = false;
	set_process(false);
	if (veg_drag_active && !veg_drag_points.is_empty()) {
		veg_drag_active = false;
		const Vector<Vector2> pts = veg_drag_points;
		veg_drag_points.clear();
		// The whole stroke in one go: every command changes the terrain file, so a second one for the same stroke
		// would be refused as made for an older file (found 2026-12-13).
		Dictionary dab = veg_drag_stamp.duplicate();
		dab["x"] = pts[0].x;
		dab["z"] = pts[0].y;
		Array more;
		for (int i = 1; i < pts.size(); i++) {
			more.push_back(Array({ pts[i].x, pts[i].y }));
		}
		dab["more"] = more;
		_apply_vegetation_command(dab, String(), 1.0, String(), String(), String());
		_free_ring();
		return;
	}
	Node *root = Object::cast_to<Node>(ObjectDB::get_instance(session_root));
	if (root && !stroke_points.is_empty()) {
		if (core.is_mesh_3d()) {
			PackedVector3Array before, after;
			for (uint32_t id : stroke_points) {
				const Vector3 key = core.get_original_position(id);
				const Vector3 prev = stroke_before_xyz[id];
				const Vector3 cur = core.get_position(id);
				before.push_back(key);
				before.push_back(prev);
				after.push_back(key);
				after.push_back(cur);
			}
			_commit_xyz(root, "Sculpt 3D Mesh", before, after);
		} else {
			PackedFloat32Array before, after;
			for (uint32_t id : stroke_points) {
				const Vector3 p = core.get_position(id);
				before.push_back(p.x);
				before.push_back(p.z);
				before.push_back(stroke_before[id]);
				after.push_back(p.x);
				after.push_back(p.z);
				after.push_back(p.y);
			}
			_commit(root, "Sculpt Terrain", before, after);
		}
	}
	if (root && !paint_before.is_empty()) {
		PackedInt32Array points, same;
		PackedByteArray before, after;
		for (const KeyValue<uint64_t, EDF6FieldPaintCore::Weights> &kv : paint_before) {
			EDF6FieldPaintCore::append(kv.key, kv.value, points, before);
			EDF6FieldPaintCore::append(kv.key, paint.get(kv.key), same, after);
		}
		_commit_paint(root, "Paint Terrain", points, before, after);
	}
	paint_before.clear();
	stroke_points.clear();
	stroke_before.clear();
	stroke_before_xyz.clear();
}

static bool _visual_bounds(Node *p_node, const Transform3D &p_to_world, AABB &r_bounds, bool &r_any) {
	for (int i = 0; i < p_node->get_child_count(); i++) {
		Node3D *child = Object::cast_to<Node3D>(p_node->get_child(i));
		if (!child) {
			continue;
		}
		const Transform3D at = p_to_world * child->get_transform();
		if (VisualInstance3D *visual = Object::cast_to<VisualInstance3D>(child)) {
			const AABB box = at.xform(visual->get_aabb());
			r_bounds = r_any ? r_bounds.merge(box) : box;
			r_any = true;
		}
		_visual_bounds(child, at, r_bounds, r_any);
	}
	return r_any;
}

void EDF6FieldSculptPlugin::_ground_pressed() {
	if (put_on_ground() == 0) {
		EditorNode::get_singleton()->show_warning("No object was moved.\nSelect editable map objects that stand above or below the native terrain. Roads, floors of buildings and other models are not terrain; cave maps have several floors.", "Put on Ground");
	}
}

int EDF6FieldSculptPlugin::put_on_ground() {
	EditorInterface *editor = get_editor_interface();
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	String error = "no scene";
	if (!root || !_ensure_session(root, error) || core.is_cave()) {
		ERR_PRINT("EDF6 Put on Ground: " + (root && core.is_cave() ? String("a cave has several floors") : error));
		return 0;
	}
	const Transform3D to_field = _field_transform().affine_inverse();
	const HashMap<uint32_t, float> none;
	EditorUndoRedoManager *undo = get_undo_redo();
	int moved = 0;
	const TypedArray<Node> selected = editor->get_selection()->get_selected_nodes();
	for (int i = 0; i < selected.size(); i++) {
		EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(selected[i]);
		if (!object || object->has_meta(SNAME("_edit_lock_")) ||
				String(object->get_meta(SNAME("edf6_native_transform_capability"), String())) != "TRANSFORM_ONLY_SOURCE_BOUND") {
			continue;
		}
		const Vector3 at = to_field.xform(object->get_global_position());
		real_t height = 0.0;
		real_t change = 0.0;
		if (!core.ground_change(at.x, at.z, none, height, change) || Math::abs(height - at.y) < (real_t)1e-3) {
			continue;
		}
		if (moved++ == 0) {
			undo->create_action("Put on Ground", UndoRedo::MERGE_DISABLE, root);
		}
		undo->add_do_property(object, SNAME("position"), object->get_position() + Vector3(0, height - at.y, 0));
		undo->add_undo_property(object, SNAME("position"), object->get_position());
	}
	if (moved > 0) {
		undo->commit_action();
	}
	return moved;
}

int EDF6FieldSculptPlugin::_move_objects(Node *p_root, const PackedFloat32Array &p_before, const PackedFloat32Array &p_after, int &r_fixed) {
	r_fixed = 0;
	Node3D *root = Object::cast_to<Node3D>(p_root);
	if (!root || p_before.size() != p_after.size()) {
		return 0;
	}
	HashMap<uint32_t, float> changes;
	Rect2 area;
	for (int i = 0; i + 2 < p_after.size(); i += 3) {
		uint32_t id = 0;
		if (!core.find_point(p_after[i], p_after[i + 1], id)) {
			continue;
		}
		if (changes.is_empty()) {
			area.position = Vector2(p_after[i], p_after[i + 1]);
		} else {
			area.expand_to(Vector2(p_after[i], p_after[i + 1]));
		}
		changes.insert(id, p_after[i + 2] - p_before[i + 2]);
	}
	// Points just outside the stroke share triangles with it.
	area = area.grow(64.0);
	// A stroke is committed after it was drawn, a reset before: the stored heights tell which.
	uint32_t first = 0;
	const bool applied = p_after.size() >= 3 && core.find_point(p_after[0], p_after[1], first) &&
			Math::abs(core.get_position(first).y - p_after[2]) <= Math::abs(core.get_position(first).y - p_before[2]);
	const Transform3D to_field = _field_transform().affine_inverse();
	EditorUndoRedoManager *undo = get_undo_redo();
	int moved = 0;
	for (int g = 0; g < root->get_child_count(false); g++) {
		Node *group = root->get_child(g, false);
		for (int j = 0; j < group->get_child_count(); j++) {
			EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(group->get_child(j));
			if (!object || String(object->get_meta(SNAME("edf6_native_asset_role"), String())) == "FIELD") {
				continue;
			}
			const Transform3D world = object->get_global_transform();
			const Vector3 at = to_field.xform(world.origin);
			if (!area.has_point(Vector2(at.x, at.z))) {
				continue;
			}
			real_t height = 0.0;
			real_t change = 0.0;
			if (!core.ground_change(at.x, at.z, changes, height, change) || Math::abs(change) < (real_t)1e-4) {
				continue;
			}
			const real_t ground = applied ? height - change : height; // before the stroke
			AABB bounds;
			bool any = false;
			_visual_bounds(object, to_field * world, bounds, any);
			if (any) {
				// Skies, distant rings and whole-map meshes only have their origin here.
				// A wide flat slab is ground itself (the 50 m floor tiles of the cities, also under the parks).
				const real_t width = MIN(bounds.size.x, bounds.size.z);
				if (width > 20.0 && bounds.size.y < width * 0.1) {
					continue;
				}
				if (MAX(bounds.size.x, bounds.size.z) > 400.0 || !bounds.grow(20.0).has_point(Vector3(at.x, bounds.get_center().y, at.z)) ||
						bounds.position.y > ground + 3.0 || bounds.position.y + bounds.size.y < ground - 3.0) {
					continue;
				}
			} else if (Math::abs(at.y - ground) > 3.0) {
				continue;
			}
			// The same rule as Build Map Copy: these could not be written.
			if (g != 0 || object->has_meta(SNAME("_edit_lock_")) ||
					String(object->get_meta(SNAME("edf6_native_transform_capability"), String())) != "TRANSFORM_ONLY_SOURCE_BOUND") {
				r_fixed++;
				continue;
			}
			const Vector3 old_position = object->get_position();
			undo->add_do_property(object, SNAME("position"), old_position + Vector3(0, change, 0));
			undo->add_undo_property(object, SNAME("position"), old_position);
			moved++;
		}
	}
	return moved;
}

void EDF6FieldSculptPlugin::_commit(Node *p_root, const String &p_name, const PackedFloat32Array &p_before, const PackedFloat32Array &p_after) {
	EditorUndoRedoManager *undo = get_undo_redo();
	undo->create_action(p_name, UndoRedo::MERGE_DISABLE, p_root);
	undo->add_do_method(this, SNAME("_apply_heights"), p_root, p_after, session_stem);
	undo->add_undo_method(this, SNAME("_apply_heights"), p_root, p_before, session_stem);
	int fixed = 0;
	const int objects = follow_button->is_pressed() ? _move_objects(p_root, p_before, p_after, fixed) : 0;
	undo->commit_action();
	if (objects > 0) {
		status->set_text(status->get_text() + vformat(", %d objects moved", objects));
	}
	if (fixed > 0) {
		status->set_text(status->get_text() + vformat(", %d cannot move", fixed));
		status->set_tooltip_text("Some objects on this ground are read-only in a native map copy and stay at their old height.");
	}
}

void EDF6FieldSculptPlugin::_apply_heights(Object *p_root, const PackedFloat32Array &p_xzy, const String &p_stem) {
	wanted_stem = p_stem;
	Node *root = Object::cast_to<Node>(p_root);
	String error = "no scene";
	if (!root || !_ensure_session(root, error)) {
		ERR_PRINT("EDF6 F3 sculpt: " + error);
		return;
	}
	HashSet<uint32_t> changed;
	if (core.apply_heights(p_xzy, changed) != 0) {
		ERR_PRINT("EDF6 F3 sculpt: a terrain point of this action no longer exists");
	}
	if (!changed.is_empty()) {
		core.upload(changed);
		_move_plants(nullptr, 0.0);
	}
	_store(root);
}

void EDF6FieldSculptPlugin::_store(Node *p_root) {
	const PackedFloat32Array edits = core.collect_edits();
	const StringName key = _edit_key(p_root, "edf6_native_field_height_edits_v1", session_stem);
	if (edits.is_empty()) {
		if (p_root->has_meta(key)) {
			p_root->remove_meta(key);
		}
		status->set_text("no terrain edits");
		return;
	}
	Dictionary data;
	data["source_fmb"] = session_fmb;
	data["source_fmb_sha256"] = session_sha;
	data["points"] = edits;
	p_root->set_meta(key, data);
	status->set_text(vformat("%d points changed", edits.size() / 4));
}

void EDF6FieldSculptPlugin::_commit_xyz(Node *p_root, const String &p_name, const PackedVector3Array &p_before, const PackedVector3Array &p_after) {
	EditorUndoRedoManager *undo = get_undo_redo();
	undo->create_action(p_name, UndoRedo::MERGE_DISABLE, p_root);
	undo->add_do_method(this, SNAME("_apply_xyz"), p_root, p_after, session_stem);
	undo->add_undo_method(this, SNAME("_apply_xyz"), p_root, p_before, session_stem);
	undo->commit_action();
}

void EDF6FieldSculptPlugin::_apply_xyz(Object *p_root, const PackedVector3Array &p_xyz_pairs, const String &p_stem) {
	wanted_stem = p_stem;
	Node *root = Object::cast_to<Node>(p_root);
	String error = "no scene";
	if (!root || !_ensure_session(root, error)) {
		ERR_PRINT("EDF6 3D sculpt: " + error);
		return;
	}
	HashSet<uint32_t> changed;
	if (core.apply_xyz(p_xyz_pairs, changed) != 0) {
		ERR_PRINT("EDF6 3D sculpt: a 3D mesh point of this action no longer exists");
	}
	if (!changed.is_empty()) {
		core.upload(changed);
	}
	_store_xyz(root);
}

void EDF6FieldSculptPlugin::_store_xyz(Node *p_root) {
	const PackedVector3Array edits = core.collect_xyz_edits();
	const StringName key = _edit_key(p_root, "edf6_native_field_xyz_edits_v1", session_stem);
	if (edits.is_empty()) {
		if (p_root->has_meta(key)) {
			p_root->remove_meta(key);
		}
		status->set_text("no 3D terrain edits");
		return;
	}
	PackedInt32Array dir_indices;
	for (int i = 0; i < core.get_surface_count(); i++) {
		dir_indices.push_back(core.get_surface_directory_index(i));
	}
	Dictionary data;
	data["source_fmb"] = session_fmb;
	data["source_fmb_sha256"] = session_sha;
	data["directory_indices"] = dir_indices;
	data["points"] = edits;
	p_root->set_meta(key, data);
	status->set_text(vformat("%d 3D points changed (not yet run in EDF6)", edits.size() / 2));
}

void EDF6FieldSculptPlugin::_heights_pressed(bool p_import) {
	if (!heights_dialog) {
		heights_dialog = memnew(FileDialog);
		heights_dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
		heights_dialog->add_filter("*.exr", "EXR, heights in metres");
		heights_dialog->add_filter("*.r16", "R16, 16-bit raw");
		heights_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6FieldSculptPlugin::_heights_chosen));
		EditorInterface::get_singleton()->get_base_control()->add_child(heights_dialog);
	}
	heights_dialog->set_file_mode(p_import ? FileDialog::FILE_MODE_OPEN_FILE : FileDialog::FILE_MODE_SAVE_FILE);
	heights_dialog->set_title(p_import ? "Import Heights" : "Export Heights");
	if (!p_import) {
		heights_dialog->set_current_file("heights.exr");
	}
	heights_dialog->popup_centered_ratio(0.6);
}

void EDF6FieldSculptPlugin::_heights_chosen(const String &p_path) {
	const bool import = heights_dialog->get_file_mode() == FileDialog::FILE_MODE_OPEN_FILE;
	const String error = import ? import_heights(p_path) : export_heights(p_path);
	if (!error.is_empty()) {
		EditorNode::get_singleton()->show_warning(error, import ? "Import Heights" : "Export Heights");
	} else if (!import) {
		EditorNode::get_singleton()->show_warning("Saved:\n" + p_path + "\n\nKeep the size and proportions of the picture: it covers the whole terrain.", "Export Heights");
	}
}

bool EDF6FieldSculptPlugin::_heights_session(Node *&r_root, String &r_error) {
	r_root = get_editor_interface() ? get_editor_interface()->get_edited_scene_root() : nullptr;
	r_error = "no map is open";
	if (!r_root || !_ensure_session(r_root, r_error)) {
		r_error = "Heights need an editable map: " + r_error + ".";
		return false;
	}
	if (core.is_mesh_3d()) {
		r_error = "A cave has a floor and a ceiling, so it has no single height to export.";
		return false;
	}
	return true;
}

String EDF6FieldSculptPlugin::export_heights(const String &p_path) {
	Node *root = nullptr;
	String error;
	if (!_heights_session(root, error)) {
		return error;
	}
	const bool r16 = p_path.get_extension().to_lower() == "r16";
	if (!r16 && p_path.get_extension().to_lower() != "exr") {
		return "Choose a name that ends with .exr or .r16.";
	}
	const AABB box = core.get_bounds();
	const Vector3 origin = _field_transform().origin;
	// 2^n + 1 cells on the longer side, at least two per terrain point.
	const real_t longer = MAX(box.size.x, box.size.z);
	const real_t spacing = Math::sqrt(box.size.x * box.size.z / MAX(1, core.get_point_count()));
	int side = 128;
	while (side < 4096 && longer / side > spacing * 0.5) {
		side *= 2;
	}
	const int w = MAX(2, int(Math::round(side * box.size.x / longer)) + 1);
	const int h = MAX(2, int(Math::round(side * box.size.z / longer)) + 1);
	LocalVector<float> heights;
	core.raster(w, h, heights);
	const float low = box.position.y + origin.y, high = low + box.size.y;
	for (float &v : heights) {
		v = Math::is_nan(v) ? low : v + origin.y;
	}
	// Room to dig and to raise: an R16 file cannot leave its range.
	const float margin = box.size.y * 0.5f + 10.0f, base = low - margin, range = high + margin - base;
	Vector<uint8_t> bytes;
	if (r16) {
		bytes.resize(int64_t(w) * h * 2);
		uint8_t *out = bytes.ptrw();
		for (uint32_t i = 0; i < heights.size(); i++) {
			encode_uint16(uint16_t(CLAMP(Math::round((heights[i] - base) / range * 65535.0), 0.0, 65535.0)), out + i * 2);
		}
	} else {
		Vector<uint8_t> raw;
		raw.resize(int64_t(w) * h * 4);
		memcpy(raw.ptrw(), heights.ptr(), raw.size());
		bytes = Image::create_from_data(w, h, false, Image::FORMAT_RF, raw)->save_exr_to_buffer(true);
	}
	Ref<FileAccess> file = FileAccess::open(p_path, FileAccess::WRITE);
	if (bytes.is_empty() || file.is_null() || !file->store_buffer(bytes)) {
		return "Could not write " + p_path;
	}
	file.unref();
	Dictionary info;
	info["schema"] = "edf6-terrain-heights-v1";
	info["terrain"] = session_fmb;
	info["width"] = w;
	info["height"] = h;
	info["format"] = r16 ? "unsigned 16-bit, little endian" : "32-bit float, metres";
	if (r16) {
		info["height_at_0_m"] = base;
		info["height_at_65535_m"] = base + range;
	}
	info["size_x_m"] = box.size.x;
	info["size_z_m"] = box.size.z;
	info["first_row"] = "lowest Z";
	info["first_column"] = "lowest X";
	file = FileAccess::open(p_path + ".json", FileAccess::WRITE);
	if (file.is_null() || !file->store_string(JSON::stringify(info, "  "))) {
		return "Could not write " + p_path + ".json";
	}
	status->set_text(vformat("exported %d x %d heights", w, h));
	return String();
}

String EDF6FieldSculptPlugin::import_heights(const String &p_path) {
	Node *root = nullptr;
	String error;
	if (!_heights_session(root, error)) {
		return error;
	}
	const Variant parsed = FileAccess::exists(p_path + ".json") ? JSON::parse_string(FileAccess::get_file_as_string(p_path + ".json")) : Variant();
	const Dictionary info = parsed.get_type() == Variant::DICTIONARY ? Dictionary(parsed) : Dictionary();
	int w = 0, h = 0;
	LocalVector<float> heights;
	float step = 0.0f; // what one unit of an R16 file is worth
	if (p_path.get_extension().to_lower() == "r16") {
		const double base = info.get("height_at_0_m", NAN), top = info.get("height_at_65535_m", NAN);
		w = info.get("width", 0);
		h = info.get("height", 0);
		const Vector<uint8_t> bytes = FileAccess::get_file_as_bytes(p_path);
		if (w < 2 || h < 2 || w > 16385 || h > 16385 || !Math::is_finite(base) || !Math::is_finite(top) || top <= base) {
			return "An R16 file has no size or height range inside. Keep the .json file that Export Heights wrote next to it, with the same name: " + p_path.get_file() + ".json";
		}
		if (bytes.size() != int64_t(w) * h * 2) {
			return vformat("This file does not hold %d x %d 16-bit values. Export it from your tool in the size it had.", w, h);
		}
		step = (top - base) / 65535.0;
		heights.resize(uint32_t(w) * h);
		for (uint32_t i = 0; i < heights.size(); i++) {
			heights[i] = base + decode_uint16(bytes.ptr() + i * 2) * (top - base) / 65535.0;
		}
	} else {
		const Ref<Image> image = Image::load_from_file(p_path);
		if (image.is_null() || image->is_empty() || image->get_width() < 2 || image->get_height() < 2) {
			return "This is not an EXR file that can be read: " + p_path;
		}
		if (image->get_format() < Image::FORMAT_RF || image->get_format() > Image::FORMAT_RGBAH) {
			return "Heights need an EXR with 16 or 32-bit float values.";
		}
		image->convert(Image::FORMAT_RF);
		w = image->get_width();
		h = image->get_height();
		heights.resize(uint32_t(w) * h);
		memcpy(heights.ptr(), image->get_data().ptr(), size_t(w) * h * 4);
	}
	const AABB box = core.get_bounds();
	if (Math::abs((w - 1.0) / (h - 1.0) / (box.size.x / box.size.z) - 1.0) > 0.02) {
		return vformat("The picture is %d x %d, but the terrain is %d x %d m. Keep the proportions of the exported file.", w, h, int(box.size.x), int(box.size.z));
	}
	const float origin = _field_transform().origin.y;
	float low = INFINITY, high = -INFINITY;
	for (float v : heights) {
		if (!Math::is_finite(v) || Math::abs(v) > 10000.0f) {
			return "The file holds a height that is not a number or is over 10 km.";
		}
		low = MIN(low, v);
		high = MAX(high, v);
	}
	if (step == 0.0f && low >= 0.0f && high <= 1.0f && box.size.y > 4.0) {
		return "This file holds values from 0 to 1, not metres. Export it from your tool without normalizing the heights.";
	}
	LocalVector<float> delta;
	core.raster(w, h, delta);
	int holes = 0;
	for (uint32_t i = 0; i < delta.size(); i++) {
		if (Math::is_nan(delta[i])) {
			holes++;
			continue;
		}
		const float change = heights[i] - (delta[i] + origin);
		delta[i] = Math::abs(change) <= MAX(step * 0.51f, 0.0005f) ? 0.0f : change; // rounding of the file, not an edit
	}
	PackedFloat32Array before, after;
	core.offset_by_raster(delta, w, h, before, after);
	if (after.is_empty()) {
		status->set_text("the file has the same heights");
		return String();
	}
	_commit(root, "Import Heights", before, after);
	status->set_text(vformat("%d points moved", after.size() / 3) + (holes ? ", places without ground skipped" : ""));
	return String();
}

void EDF6FieldSculptPlugin::_reset_pressed() {
	EditorInterface *editor = get_editor_interface();
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	String error = "no scene";
	if (!root || !_ensure_session(root, error)) {
		status->set_text(error);
		return;
	}
	if (core.is_mesh_3d()) {
		const PackedVector3Array edits = core.collect_xyz_edits();
		if (edits.is_empty()) {
			status->set_text("no 3D terrain edits");
			return;
		}
		PackedVector3Array before, after;
		for (int i = 0; i + 1 < edits.size(); i += 2) {
			before.push_back(edits[i]);
			before.push_back(edits[i + 1]);
			after.push_back(edits[i]);
			after.push_back(edits[i]);
		}
		_commit_xyz(root, "Reset 3D Terrain", before, after);
		return;
	}
	const PackedFloat32Array edits = core.collect_edits();
	if (edits.is_empty()) {
		status->set_text("no terrain edits");
		return;
	}
	PackedFloat32Array before, after;
	for (int i = 0; i + 3 < edits.size(); i += 4) {
		before.push_back(edits[i]);
		before.push_back(edits[i + 1]);
		before.push_back(edits[i + 3]);
		after.push_back(edits[i]);
		after.push_back(edits[i + 1]);
		after.push_back(edits[i + 2]);
	}
	_commit(root, "Reset Terrain", before, after);
}

Dictionary EDF6FieldSculptPlugin::sculpt_at_ray(const Vector3 &p_origin, const Vector3 &p_direction, int p_tool, real_t p_radius, real_t p_strength, real_t p_seconds) {
	Dictionary out;
	out["hit"] = false;
	if (!sculpt_button->is_pressed() || p_tool < 0 || p_tool >= EDF6FieldSculptCore::TOOL_MAX) {
		return out;
	}
	const Transform3D inverse = _field_transform().affine_inverse();
	hover = core.raycast(inverse.xform(p_origin), inverse.basis.xform(p_direction));
	if (!hover.valid) {
		return out;
	}
	out["hit"] = true;
	out["position"] = hover.position;
	tool_option->select(tool_option->get_item_index(p_tool));
	_show_tool_options();
	radius_spin->set_value(p_radius);
	strength_spin->set_value(p_strength);
	_begin_stroke(false);
	for (real_t t = 0.0; t < p_seconds; t += 0.05) {
		_dab(0.05);
	}
	out["points"] = (int)stroke_points.size();
	_end_stroke();
	return out;
}

EditorPlugin::AfterGUIInput EDF6FieldSculptPlugin::forward_3d_gui_input(Camera3D *p_camera, const Ref<InputEvent> &p_event) {
	if (!is_sculpting() || !p_camera || !ObjectDB::get_instance(session_field)) {
		return AFTER_GUI_INPUT_PASS;
	}
	const Ref<InputEventMouseMotion> motion = p_event;
	if (motion.is_valid()) {
		// Camera navigation (right/middle button) stays Godot's and needs no hover.
		if (motion->get_button_mask().has_flag(MouseButtonMask::RIGHT) || motion->get_button_mask().has_flag(MouseButtonMask::MIDDLE)) {
			return AFTER_GUI_INPUT_PASS;
		}
		_update_hover(p_camera, motion->get_position());
		return stroke ? AFTER_GUI_INPUT_STOP : AFTER_GUI_INPUT_PASS;
	}
	const Ref<InputEventMouseButton> button = p_event;
	if (button.is_null() || button->get_button_index() != MouseButton::LEFT) {
		return AFTER_GUI_INPUT_PASS;
	}
	if (button->is_pressed()) {
		if (button->is_alt_pressed()) {
			return AFTER_GUI_INPUT_PASS;
		}
		_update_hover(p_camera, button->get_position());
		if (hover.valid && !stroke && paint_button->is_pressed() && button->is_shift_pressed()) {
			const int picked = paint.pick(hover.position);
			if (picked >= 0) {
				material_option->select(material_option->get_item_index(picked));
			}
			return AFTER_GUI_INPUT_STOP;
		}
		if (hover.valid && !stroke && !paint_button->is_pressed() && rock_option->is_visible() && rock_option->get_selected_id() > 0) {
			_rock_click(Object::cast_to<Node>(ObjectDB::get_instance(session_root)));
			return AFTER_GUI_INPUT_STOP;
		}
		if (hover.valid && !stroke) {
			_begin_stroke(button->is_shift_pressed());
		}
		return AFTER_GUI_INPUT_STOP;
	}
	if (stroke) {
		_end_stroke();
		return AFTER_GUI_INPUT_STOP;
	}
	return AFTER_GUI_INPUT_PASS;
}

static const char *CAVE_CARVES_META = "edf6_native_cave_carves_v1";

String EDF6FieldSculptPlugin::_new_cave_dir(Node *p_root, String *r_family) {
	// Folder of a cave made by New Map (BUILD_REPORT generator native_new_cave_v1); empty for game caves and edited copies.
	Node3D *field = nullptr;
	EDF6MapObject3D *object = p_root ? _find_field_object(p_root, &field) : nullptr;
	const String fmb = object && field ? _fmb_path(p_root, object, field) : String();
	if (fmb.is_empty()) {
		return String();
	}
	const String dir = fmb.get_base_dir();
	const String report_path = dir.path_join("BUILD_REPORT.json");
	const Variant parsed = FileAccess::exists(report_path) ? JSON::parse_string(FileAccess::get_file_as_string(report_path)) : Variant();
	if (parsed.get_type() != Variant::DICTIONARY || String(Dictionary(parsed).get("generator", "")) != "native_new_cave_v1") {
		return String();
	}
	if (r_family) {
		*r_family = String(Dictionary(Dictionary(parsed).get("family_identity", Dictionary())).get("product_family", ""));
	}
	return dir;
}

void EDF6FieldSculptPlugin::_rock_click(Node *p_root) {
	if (!p_root || !hover.valid) {
		return;
	}
	const Vector3 at = _field_transform().affine_inverse().xform(hover.position);
	Dictionary ball;
	Array center;
	center.push_back(at.x);
	center.push_back(at.y);
	center.push_back(at.z);
	ball["center"] = center;
	ball["radius"] = CLAMP(radius_spin->get_value(), 0.5, 40.0);
	ball["fill"] = rock_option->get_selected_id() == 2;
	const Array before = p_root->get_meta(CAVE_CARVES_META, Array());
	if (before.size() >= 4096) {
		status->set_text("At most 4096 rock balls");
		return;
	}
	Array after = before.duplicate(true);
	after.push_back(ball);
	EditorUndoRedoManager *undo = get_undo_redo();
	undo->create_action(bool(ball["fill"]) ? "Fill Rock" : "Carve Rock", UndoRedo::MERGE_DISABLE, p_root);
	undo->add_do_method(this, SNAME("_set_carves"), p_root, after);
	undo->add_undo_method(this, SNAME("_set_carves"), p_root, before);
	undo->commit_action();
}

void EDF6FieldSculptPlugin::_set_carves(Object *p_root, const Array &p_carves) {
	Node *root = Object::cast_to<Node>(p_root);
	if (!root) {
		return;
	}
	if (p_carves.is_empty()) {
		root->remove_meta(CAVE_CARVES_META);
	} else {
		root->set_meta(CAVE_CARVES_META, p_carves);
	}
	_draw_carves(root);
	status->set_text(vformat("%d rock balls (Build Carved Cave)", p_carves.size()));
}

void EDF6FieldSculptPlugin::_free_carve_markers() {
	if (Node *old = Object::cast_to<Node>(ObjectDB::get_instance(carve_markers_id))) {
		old->queue_free();
	}
	carve_markers_id = ObjectID();
}

void EDF6FieldSculptPlugin::_draw_carves(Node *p_root) {
	_free_carve_markers();
	Node3D *field = Object::cast_to<Node3D>(ObjectDB::get_instance(session_field));
	const Array carves = p_root ? Array(p_root->get_meta(CAVE_CARVES_META, Array())) : Array();
	if (!field || carves.is_empty()) {
		return;
	}
	// See-through balls in the Field's own space; not owned, so never saved into the scene.
	Node3D *markers = memnew(Node3D);
	markers->set_name("EDF6RockBrushPreview");
	Ref<StandardMaterial3D> materials[2];
	for (int k = 0; k < 2; k++) {
		materials[k].instantiate();
		materials[k]->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA);
		materials[k]->set_shading_mode(BaseMaterial3D::SHADING_MODE_UNSHADED);
		materials[k]->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
		materials[k]->set_albedo(k ? Color(0.3, 0.55, 1.0, 0.35) : Color(1.0, 0.4, 0.2, 0.35));
	}
	for (int i = 0; i < carves.size(); i++) {
		const Dictionary ball = carves[i];
		const Array c = ball.get("center", Array());
		if (c.size() != 3) {
			continue;
		}
		const real_t r = ball.get("radius", 1.0);
		Ref<SphereMesh> mesh;
		mesh.instantiate();
		mesh->set_radius(r);
		mesh->set_height(2.0 * r);
		MeshInstance3D *mi = memnew(MeshInstance3D);
		mi->set_mesh(mesh);
		mi->set_material_override(materials[bool(ball.get("fill", false)) ? 1 : 0]);
		mi->set_position(Vector3(c[0], c[1], c[2]));
		markers->add_child(mi);
	}
	field->add_child(markers);
	carve_markers_id = markers->get_instance_id();
}

void EDF6FieldSculptPlugin::_carve_build_pressed() {
	EditorInterface *editor = get_editor_interface();
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	String family;
	const String dir = _new_cave_dir(root, &family);
	if (dir.is_empty() || Array(root->get_meta(CAVE_CARVES_META, Array())).is_empty()) {
		EditorNode::get_singleton()->show_warning("Carve or fill some rock first (Rock: Carve / Fill, then click on the cave).");
		return;
	}
	carve_family_edit->set_text(family.length() < 60 ? family + "_C" : String("IG_CAVECARVED01"));
	carve_dialog->popup_centered(Size2(360, 0) * EDSCALE);
	carve_family_edit->grab_focus();
	carve_family_edit->select_all();
}

void EDF6FieldSculptPlugin::_carve_build_confirmed() {
	EditorInterface *editor = get_editor_interface();
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	String family;
	const String dir = _new_cave_dir(root, &family);
	if (dir.is_empty() || !EDF6MissionStudioEditorPlugin::active) {
		return;
	}
	// edf6_cave_carves_v1 next to the source folder; the generator checks it against the source build report.
	Dictionary doc;
	doc["format"] = "edf6_cave_carves_v1";
	doc["source_family"] = family;
	doc["source_report_sha256"] = FileAccess::get_sha256(dir.path_join("BUILD_REPORT.json")).to_lower();
	doc["carves"] = root->get_meta(CAVE_CARVES_META, Array());
	const String path = dir.get_base_dir().path_join(family + ".cave_carves.json");
	Ref<FileAccess> f = FileAccess::open(path, FileAccess::WRITE);
	if (f.is_null()) {
		EditorNode::get_singleton()->show_warning("Could not write " + path);
		return;
	}
	f->store_string(JSON::stringify(doc, "\t"));
	f.unref();
	Dictionary spec;
	spec["family"] = carve_family_edit->get_text().strip_edges().to_upper();
	spec["kind"] = "recave";
	spec["carve_source_dir"] = dir;
	spec["carves"] = path;
	EDF6MissionStudioEditorPlugin::active->call(SNAME("_studio_create_new_map"), spec);
}

static bool _write_json(const String &p_path, const char *p_format, const Dictionary &p_data, const Array &p_points, String &r_error, const Array &p_materials = Array()) {
	Dictionary doc;
	doc["format"] = p_format;
	doc["source_fmb"] = p_data["source_fmb"];
	doc["source_fmb_sha256"] = p_data["source_fmb_sha256"];
	doc["points"] = p_points;
	if (!p_materials.is_empty()) {
		doc["materials"] = p_materials;
	}
	Ref<FileAccess> file = FileAccess::open(p_path, FileAccess::WRITE);
	if (file.is_null() || !file->store_string(JSON::stringify(doc, "", false, true))) {
		r_error = "cannot write the terrain edit document";
		return false;
	}
	return true;
}

bool EDF6FieldSculptPlugin::write_edits(Node *p_root, const String &p_base, List<String> &r_args, String &r_error) {
	List<StringName> keys;
	if (p_root) {
		p_root->get_meta_list(&keys);
	}
	for (const StringName &key : keys) {
		if (String(key).begins_with("edf6_native_field_xyz_edits_v1")) {
			const Dictionary xyz_data = p_root->get_meta(key);
			const String xyz_src = String(xyz_data.get("source_fmb", ""));
			if (xyz_src.get_extension().to_lower() == "mdb") {
				const PackedVector3Array xyz_pts = PackedVector3Array(xyz_data.get("points", PackedVector3Array()));
				Array edits_arr;
				for (int i = 0; i + 1 < xyz_pts.size(); i += 2) {
					Dictionary row;
					Array o, n;
					o.push_back((double)xyz_pts[i].x); o.push_back((double)xyz_pts[i].y); o.push_back((double)xyz_pts[i].z);
					n.push_back((double)xyz_pts[i + 1].x); n.push_back((double)xyz_pts[i + 1].y); n.push_back((double)xyz_pts[i + 1].z);
					row["orig"] = o;
					row["new"] = n;
					edits_arr.push_back(row);
				}
				Array gnames;
				gnames.push_back(xyz_src.get_file());
				Dictionary out_doc;
				out_doc["edits"] = edits_arr;
				out_doc["ground_names"] = gnames;
				const String out_path = p_base + ".mdb_ground_edits.json";
				Ref<FileAccess> jf = FileAccess::open(out_path, FileAccess::WRITE);
				if (jf.is_null()) { r_error = "cannot write MDB ground edits"; return false; }
				jf->store_string(JSON::stringify(out_doc));
				jf->close();
				r_args.push_back("--mdb-ground-edits");
				r_args.push_back(out_path);
				continue;
			}
			// Native cave FMB: FMB, per-leaf collision and NAV follow in the fork build (not yet run in EDF6, G4).
			const String xyz_stem = xyz_src.get_basename();
			const PackedVector3Array xyz_pairs = PackedVector3Array(xyz_data.get("points", PackedVector3Array()));
			if (xyz_stem.is_empty() || !xyz_stem.is_valid_ascii_identifier() || String(xyz_data.get("source_fmb_sha256", "")).length() != 64 ||
					xyz_pairs.is_empty() || xyz_pairs.size() % 2 != 0) {
				r_error = "stored 3D terrain edits are damaged";
				return false;
			}
			Array xyz_points;
			for (int i = 0; i + 1 < xyz_pairs.size(); i += 2) {
				Array point;
				// Doubles hold the float32 values exactly; the original XYZ is the vertex identity.
				for (int axis = 0; axis < 3; axis++) {
					point.push_back((double)xyz_pairs[i][axis]);
				}
				for (int axis = 0; axis < 3; axis++) {
					point.push_back((double)xyz_pairs[i + 1][axis]);
				}
				xyz_points.push_back(point);
			}
			const String xyz_path = p_base + "." + xyz_stem + ".field_xyz.json";
			if (!_write_json(xyz_path, "edf6_native_field_xyz_points_v1", xyz_data, xyz_points, r_error)) {
				return false;
			}
			r_args.push_back("--field-heights");
			r_args.push_back(xyz_path);
			continue;
		}
		const bool heights = String(key).begins_with("edf6_native_field_height_edits_v1");
		if (!heights && !String(key).begins_with("edf6_native_field_paint_edits_v1")) {
			continue;
		}
		const Dictionary data = p_root->get_meta(key);
		const String stem = String(data.get("source_fmb", "")).get_basename();
		const PackedFloat32Array rows = heights ? PackedFloat32Array(data.get("points", PackedFloat32Array())) : PackedFloat32Array();
		const PackedInt32Array places = heights ? PackedInt32Array() : PackedInt32Array(data.get("points", PackedInt32Array()));
		const PackedByteArray weights = data.get("weights", PackedByteArray());
		const int slots = EDF6FieldPaintCore::SLOTS;
		if (stem.is_empty() || !stem.is_valid_ascii_identifier() || String(data.get("source_fmb_sha256", "")).length() != 64 ||
				(heights ? rows.is_empty() || rows.size() % 4 != 0
						 : places.is_empty() || places.size() % 2 != 0 || weights.size() != places.size() * slots)) {
			r_error = "stored terrain edits are damaged";
			return false;
		}
		Array points;
		for (int i = 0; heights && i < rows.size(); i += 4) {
			Array point;
			// Doubles hold the float32 values exactly; full precision keeps the X/Z identity.
			point.push_back((double)rows[i]);
			point.push_back((double)rows[i + 1]);
			point.push_back((double)rows[i + 3]);
			points.push_back(point);
		}
		Array materials;
		const Dictionary added = heights ? Dictionary() : Dictionary(p_root->get_meta(String(key).replace("edf6_native_field_paint_edits_v1", MATERIALS_META), Dictionary()));
		const int own = added.get("own", 256);
		bool others = false;
		for (int i = 0; i < places.size() * slots / 2; i++) {
			const int row = i / slots * slots * 2 + i % slots;
			others = others || (weights[row + slots] > 0 && weights[row] >= own);
		}
		const Array list = added.get("list", Array());
		for (int i = 0; others && i < list.size(); i++) {
			const Dictionary entry = list[i];
			Dictionary out;
			if (entry.has("authored")) {
				out["authored"] = _resolved_authored_source(p_root, entry["authored"]);
			} else {
				for (const char *name : { "family", "fmb", "index" }) {
					out[name] = entry[name];
				}
			}
			materials.push_back(out);
		}
		for (int i = 0; i < places.size(); i += 2) {
			Dictionary value;
			for (int k = 0; k < slots; k++) {
				if (weights[i * slots + slots + k] > 0) {
					value[itos(weights[i * slots + k])] = weights[i * slots + slots + k];
				}
			}
			Array point;
			point.push_back(places[i]);
			point.push_back(places[i + 1]);
			point.push_back(value);
			points.push_back(point);
		}
		const String path = p_base + "." + stem + (heights ? ".field_heights.json" : ".field_paint.json");
		if (!_write_json(path, heights ? "edf6_native_field_height_points_v1" : "edf6_native_field_paint_v1", data, points, r_error, materials)) {
			return false;
		}
		if (!materials.is_empty()) {
			const String game = OS::get_singleton()->get_environment("EDF6_GAME_DIR").strip_edges();
			if (game.is_empty()) {
				r_error = "terrain materials of other maps need the EDF6 folder (EDF6 > Setup)";
				return false;
			}
			r_args.push_back("--game-dir");
			r_args.push_back(game);
		}
		r_args.push_back(heights ? "--field-heights" : "--field-paint");
		r_args.push_back(path);
	}
	return true;
}

void EDF6FieldSculptPlugin::_expand_pressed() {
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	if (!root) {
		EditorNode::get_singleton()->show_warning("Open an editable new map (IG_*) first.");
		return;
	}
	const String mac = root->get_meta(SNAME("edf6_native_original_mac_path"), String());
	const String dir = mac.get_base_dir();
	if (dir.is_empty() || !FileAccess::exists(dir.path_join("EDF6_MAP_TOOLS_WORKSPACE.json"))) {
		EditorNode::get_singleton()->show_warning("Only generated/built IG_* map folders can be expanded in place. Use Build Map Copy first if this is a game map.");
		return;
	}
	if (!expand_dialog) {
		expand_dialog = memnew(ConfirmationDialog);
		expand_dialog->set_title("Expand Map Terrain");
		expand_dialog->set_ok_button_text("Expand");
		VBoxContainer *box = memnew(VBoxContainer);
		Label *lbl = memnew(Label);
		lbl->set_custom_minimum_size(Size2(400, 0) * EDSCALE); // wrapped label: give it a width (2929 px tall without)
		lbl->set_text("New total terrain size (metres, up to 2500 m).\nPreserves existing FMB sculpting and paint, and updates MAD collision, NAV and move bounds.");
		lbl->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
		box->add_child(lbl);
		expand_size_spin = memnew(SpinBox);
		expand_size_spin->set_min(128.0);
		expand_size_spin->set_max(2500.0);
		expand_size_spin->set_step(64.0);
		expand_size_spin->set_suffix("m");
		box->add_child(expand_size_spin);
		expand_dialog->add_child(box);
		expand_dialog->connect(SceneStringName(confirmed), callable_mp(this, &EDF6FieldSculptPlugin::_expand_confirmed));
		EditorNode::get_singleton()->get_gui_base()->add_child(expand_dialog);
	}
	const String report_path = dir.path_join("BUILD_REPORT.json");
	double cur_size = 512.0;
	if (FileAccess::exists(report_path)) {
		const Variant v = JSON::parse_string(FileAccess::get_file_as_string(report_path));
		if (v.get_type() == Variant::DICTIONARY && Dictionary(v).has("size_m")) {
			cur_size = double(Dictionary(v)["size_m"]);
		}
	}
	expand_size_spin->set_min(MIN(2500.0, cur_size + 64.0));
	expand_size_spin->set_value(MIN(2500.0, cur_size + 256.0));
	expand_dialog->popup_centered(Size2i(440, 180));
}

void EDF6FieldSculptPlugin::_expand_confirmed() {
	if (expand_size_spin) {
		expand_terrain(real_t(expand_size_spin->get_value()));
	}
}

static bool _map_files_can_change(EDF6MapProject3D *root, const String &p_what) {
	const String source_mac = root->get_meta(SNAME("edf6_native_original_mac_path"), String());
	const String source_rab = root->get_meta(SNAME("edf6_native_original_rab_path"), String());
	if (FileAccess::get_sha256(source_mac).to_lower() != root->get_native_source_mac_sha256() ||
			FileAccess::get_sha256(source_rab).to_lower() != root->get_native_source_rab_sha256()) {
		EditorNode::get_singleton()->show_warning("Map source changed. Reopen the current map before " + p_what + ".");
		return false;
	}
	// These commands reload the generated files. Publish pending Field edits
	// first, so an imported plant model cannot discard painted/sculpted work.
	List<StringName> keys;
	root->get_meta_list(&keys);
	for (const StringName &key : keys) {
		const String name = key;
		if (name.begins_with("edf6_native_field_height_edits_v1") || name.begins_with("edf6_native_field_xyz_edits_v1") ||
				name.begins_with("edf6_native_field_paint_edits_v1") || name.begins_with(MATERIALS_META)) {
			const Variant pending = root->get_meta(key);
			if (pending.get_type() == Variant::DICTIONARY && !Dictionary(pending).is_empty()) {
				EditorNode::get_singleton()->show_warning("Build Map Copy and reopen the built map before " + p_what + ". There are pending Field edits.");
				return false;
			}
		}
	}
	if (!Dictionary(root->get_meta(SNAME("edf6_native_material_edits_v1"), Dictionary())).is_empty()) {
		EditorNode::get_singleton()->show_warning("Build Map Copy first: pending material changes.");
		return false;
	}
	const String check = OS::get_singleton()->get_temp_path().path_join("edf6_vegetation_check");
	const String check_k8 = check + ".k8.json";
	const String check_dup = check + ".duplicates.json";
	DirAccess::remove_absolute(check_k8);
	DirAccess::remove_absolute(check_dup);
	EDF6NativeSceneTransformExport::CopyEdits edits;
	String check_error;
	const bool collected = EDF6NativeSceneTransformExport::write_copy_edits(root, check_k8, check_dup, edits, check_error);
	DirAccess::remove_absolute(check_k8);
	DirAccess::remove_absolute(check_dup);
	if (!collected || edits.moved || edits.hidden || edits.added || !edits.foreign.is_empty()) {
		EditorNode::get_singleton()->show_warning("Build Map Copy and reopen before " + p_what + ". Pending object changes or invalid source bindings.\n" + check_error);
		return false;
	}
	return true;
}

bool EDF6FieldSculptPlugin::expand_terrain(real_t p_new_size_m) {
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	if (!root) {
		return false;
	}
	const String dir = String(root->get_meta(SNAME("edf6_native_original_mac_path"), String())).get_base_dir();
	if (dir.is_empty() || !FileAccess::exists(dir.path_join("EDF6_MAP_TOOLS_WORKSPACE.json"))) {
		if (status) status->set_text("Expand Terrain requires a generated IG_* map folder.");
		return false;
	}
	if (!_map_files_can_change(root, "expanding the terrain")) {
		return false;
	}
	String python, script, game, error;
	if (!EDF6NativeModelLibrary::get_tools(python, script, game, error)) {
		EditorNode::get_singleton()->show_warning(error);
		return false;
	}
	const String new_map_py = script.get_base_dir().path_join("native_new_map.py");
	const String tmp_json = OS::get_singleton()->get_temp_path().path_join("edf6_expand_map.json");
	List<String> args;
	args.push_back(new_map_py);
	args.push_back("expand");
	args.push_back("--map-dir");
	args.push_back(dir);
	args.push_back("--size-m");
	args.push_back(rtos(p_new_size_m));
	args.push_back("--result-json");
	args.push_back(tmp_json);

	EDF6Progress::Scope progress("Expand Terrain");
	EDF6Progress::phase(vformat("Expanding terrain to %d m", int(p_new_size_m)), 0.0f, 1.0f);
	String out;
	int exit_code = -1;
	const Error err = EDF6ToolLog::execute(python, args, &out, &exit_code, true);
	if (err != OK || exit_code != 0 || !FileAccess::exists(tmp_json)) {
		const String msg = FileAccess::exists(tmp_json) ? FileAccess::get_file_as_string(tmp_json) : String("Expand tool failed.");
		EditorNode::get_singleton()->show_warning("Expand Terrain failed:\n" + msg);
		return false;
	}
	const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(tmp_json));
	if (parsed.get_type() != Variant::DICTIONARY || String(Dictionary(parsed).get("status", "")) != "PASS") {
		const String msg = parsed.get_type() == Variant::DICTIONARY ? String(Dictionary(parsed).get("error", "Unknown error")) : String("Invalid response.");
		EditorNode::get_singleton()->show_warning("Expand Terrain refused:\n" + msg);
		return false;
	}
	const String fam = String(Dictionary(parsed).get("family", root->get_map_family()));
	const String mac_path = dir.path_join(fam + ".MAC");
	const String rab_path = dir.path_join(fam + ".RAB");
	const String fmb_path = dir.path_join(String(Dictionary(parsed).get("field_fmb", fam + ".FMB")));
	if (EDF6MissionStudioEditorPlugin::active) {
		EDF6MissionStudioEditorPlugin::active->reload_map(fam, mac_path, rab_path, fmb_path);
	}
	return true;
}

void EDF6FieldSculptPlugin::_vegetation_pressed() {
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	if (!root) {
		EditorNode::get_singleton()->show_warning("Open and Edit a generated IG_* map first.");
		return;
	}
	const String dir = String(root->get_meta(SNAME("edf6_native_original_mac_path"), String())).get_base_dir();
	if (dir.is_empty() || !FileAccess::exists(dir.path_join("EDF6_MAP_TOOLS_WORKSPACE.json"))) {
		EditorNode::get_singleton()->show_warning("Set Vegetation is enabled for generated IG_* maps (EDF6 > New Map...).");
		return;
	}
	if (!veg_dialog) {
		veg_dialog = memnew(ConfirmationDialog);
		veg_dialog->set_title("Set Map Vegetation");
		veg_dialog->set_ok_button_text("Apply Vegetation");
		VBoxContainer *box = memnew(VBoxContainer);
		Label *lbl = memnew(Label);
		lbl->set_custom_minimum_size(Size2(580, 0) * EDSCALE); // wrapped label: give it a width (1766 px tall without)
		lbl->set_text("Source map for trees, shrubs, grass and field props (.trb, .mlb, .dds):");
		lbl->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
		box->add_child(lbl);
		veg_family_option = memnew(OptionButton);
		box->add_child(veg_family_option);
		Label *dlbl = memnew(Label);
		dlbl->set_text("Density (0.1 - 1.0):");
		box->add_child(dlbl);
		veg_density_spin = memnew(SpinBox);
		veg_density_spin->set_min(0.1);
		veg_density_spin->set_max(1.0);
		veg_density_spin->set_step(0.05);
		veg_density_spin->set_value(0.25);
		box->add_child(veg_density_spin);
		veg_regenerate = memnew(Button);
		veg_regenerate->set_text("Replace painted vegetation layout (density / donor)");
		veg_regenerate->set_toggle_mode(true);
		veg_regenerate->set_tooltip_text("Off: preserve existing cells and heights when replacing models or textures. On: discard the painted layout and regenerate from the donor.");
		box->add_child(veg_regenerate);
		Label *recipe_label = memnew(Label);
		recipe_label->set_text("Custom plants, tree textures or grass (optional):");
		box->add_child(recipe_label);
		HBoxContainer *recipe_row = memnew(HBoxContainer);
		veg_recipe = memnew(LineEdit);
		veg_recipe->set_placeholder("Own MDB, recipe JSON or PNG/TGA/DDS");
		veg_recipe->set_h_size_flags(Control::SIZE_EXPAND_FILL);
		recipe_row->add_child(veg_recipe);
		Button *browse = memnew(Button);
		browse->set_text("Browse...");
		browse->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_vegetation_recipe_browse));
		recipe_row->add_child(browse);
		box->add_child(recipe_row);
		veg_recipe_picker = memnew(FileDialog);
		veg_recipe_picker->set_access(FileDialog::ACCESS_FILESYSTEM);
		veg_recipe_picker->set_file_mode(FileDialog::FILE_MODE_OPEN_FILE);
		veg_recipe_picker->add_filter("*.mdb, *.json, *.png, *.tga, *.dds", "Vegetation model or grass texture");
		veg_recipe_picker->connect("file_selected", callable_mp(this, &EDF6FieldSculptPlugin::_vegetation_recipe_selected));
		veg_dialog->add_child(veg_recipe_picker);
		HBoxContainer *model_row = memnew(HBoxContainer);
		veg_model_option = memnew(OptionButton);
		veg_model_option->set_h_size_flags(Control::SIZE_EXPAND_FILL);
		model_row->add_child(veg_model_option);
		Button *load_models = memnew(Button);
		load_models->set_text("Load donor models");
		load_models->set_tooltip_text("Choose a donor model, tree texture or grass atlas layer to replace. The crown of a tree is part of its model: to change how the leaves look, replace the model with your own MDB.");
		load_models->connect(SceneStringName(pressed), callable_mp(this, &EDF6FieldSculptPlugin::_vegetation_load_models));
		model_row->add_child(load_models);
		box->add_child(model_row);
		veg_dialog->add_child(box);
		veg_dialog->connect(SceneStringName(confirmed), callable_mp(this, &EDF6FieldSculptPlugin::_vegetation_confirmed));
		EditorNode::get_singleton()->get_gui_base()->add_child(veg_dialog);
	}
	if (veg_family_option->get_item_count() == 0) {
		String python, script, game, error;
		if (EDF6NativeModelLibrary::get_tools(python, script, game, error)) {
			const String new_map_py = script.get_base_dir().path_join("native_new_map.py");
			List<String> args;
			args.push_back(new_map_py);
			args.push_back("options");
			args.push_back("--game-dir");
			args.push_back(game);
			String out;
			int code = -1;
			if (EDF6ToolLog::execute(python, args, &out, &code, true) == OK && code == 0) {
				const int json_at = out.find("{");
				const Variant parsed = json_at >= 0 ? JSON::parse_string(out.substr(json_at)) : Variant();
				if (parsed.get_type() == Variant::DICTIONARY) {
					const Dictionary ddoc = Dictionary(parsed);
					const Array maps = ddoc.has("vegetation_maps") ? Array(ddoc.get("vegetation_maps", Array())) : Array(ddoc.get("maps", Array()));
					int def_idx = 0;
					for (int i = 0; i < maps.size(); i++) {
						const String m = maps[i];
						if (m == "IG_HEIGEN507") def_idx = i;
						veg_family_option->add_item(m, i);
					}
					if (veg_family_option->get_item_count() > 0) {
						veg_family_option->select(def_idx);
					}
				}
			}
		}
		if (veg_family_option->get_item_count() == 0) {
			veg_family_option->add_item("IG_HEIGEN507", 0);
			veg_family_option->select(0);
		}
	}
	veg_recipe->clear();
	veg_regenerate->set_pressed(false);
	const Variant saved_report = JSON::parse_string(FileAccess::get_file_as_string(dir.path_join("BUILD_REPORT.json")));
	if (saved_report.get_type() == Variant::DICTIONARY) {
		const String donor = Dictionary(saved_report).get("vegetation_source", String());
		for (int i = 0; i < veg_family_option->get_item_count(); ++i) {
			if (veg_family_option->get_item_text(i).nocasecmp_to(donor) == 0) {
				veg_family_option->select(i);
				break;
			}
		}
	}
	veg_model_option->clear();
	veg_model_family = String();
	veg_dialog->popup_centered(Size2i(620, 340));
}

void EDF6FieldSculptPlugin::_vegetation_recipe_browse() {
	veg_recipe_picker->popup_centered_ratio(0.65);
}

void EDF6FieldSculptPlugin::_vegetation_recipe_selected(const String &p_path) {
	veg_recipe->set_text(p_path);
}

void EDF6FieldSculptPlugin::_vegetation_load_models() {
	if (veg_family_option->get_selected() < 0) {
		return;
	}
	String python, script, game, error;
	if (!EDF6NativeModelLibrary::get_tools(python, script, game, error)) {
		EditorNode::get_singleton()->show_warning(error);
		return;
	}
	const String fam = veg_family_option->get_item_text(veg_family_option->get_selected());
	List<String> args;
	args.push_back(script.get_base_dir().path_join("native_new_map.py"));
	args.push_back("vegetation-model-options");
	args.push_back("--game-dir");
	args.push_back(game);
	args.push_back("--vegetation-family");
	args.push_back(fam);
	String output;
	int code = -1;
	veg_model_option->clear();
	veg_model_family = String();
	if (EDF6ToolLog::execute(python, args, &output, &code, true) != OK || code != 0) {
		EditorNode::get_singleton()->show_warning("Could not load donor vegetation models:\n" + output);
		return;
	}
	const int json_at = output.find("{");
	const Variant parsed = json_at >= 0 ? JSON::parse_string(output.substr(json_at)) : Variant();
	if (parsed.get_type() != Variant::DICTIONARY) {
		EditorNode::get_singleton()->show_warning("Invalid donor vegetation model catalog.");
		return;
	}
	const Array rules = Dictionary(parsed).get("rules", Array());
	for (int i = 0; i < rules.size(); i++) {
		const Dictionary row = rules[i];
		const String rule = row.get("rule", "");
		const Array models = row.get("models", Array());
		for (int j = 0; j < models.size(); j++) {
			const String name = models[j];
			Dictionary item;
			item["rule"] = rule;
			item["replace"] = name;
			veg_model_option->add_item(rule + " / " + name);
			veg_model_option->set_item_metadata(veg_model_option->get_item_count() - 1, item);
		}
		const Array textures = row.get("textures", Array());
		for (int j = 0; j < textures.size(); j++) {
			const Dictionary tex = textures[j];
			const String name = tex.get("reference", "");
			Dictionary item;
			item["rule"] = rule;
			item["replace"] = name;
			item["tree_texture"] = true;
			veg_model_option->add_item(vformat("%s: %s / %s (%d x %d)", name.to_lower().ends_with("_lod") ? "Tree picture from far" : "Loose leaves, not the tree crown", rule, name, int(tex.get("width", 0)), int(tex.get("height", 0))));
			veg_model_option->set_item_metadata(veg_model_option->get_item_count() - 1, item);
		}
	}
	const Array grass = Dictionary(parsed).get("grass", Array());
	for (int i = 0; i < grass.size(); i++) {
		const Dictionary row = grass[i];
		const String name = row.get("species", "");
		Dictionary item;
		item["grass_species"] = name;
		veg_model_option->add_item(vformat("Grass: %s (%d x %d)", name, int(row.get("width", 0)), int(row.get("height", 0))));
		veg_model_option->set_item_metadata(veg_model_option->get_item_count() - 1, item);
	}
	veg_model_family = fam;
	if (veg_model_option->get_item_count() == 0) {
		EditorNode::get_singleton()->show_warning("This donor has no supported small-object or grass references.");
	}
}

void EDF6FieldSculptPlugin::_vegetation_confirmed() {
	if (!veg_family_option || veg_family_option->get_selected() < 0) {
		return;
	}
	const String fam = veg_family_option->get_item_text(veg_family_option->get_selected());
	const real_t dens = veg_density_spin ? real_t(veg_density_spin->get_value()) : real_t(0.25);
	const bool regenerate_layout = veg_regenerate && veg_regenerate->is_pressed();
	const String source = veg_recipe ? veg_recipe->get_text().strip_edges() : String();
	const String extension = source.get_extension().to_lower();
	const bool grass_texture = extension == "png" || extension == "tga" || extension == "dds";
	if (extension != "mdb" && !grass_texture) {
		set_vegetation(fam, dens, source, String(), String(), regenerate_layout);
		return;
	}
	if (veg_model_family != fam || veg_model_option->get_selected() < 0) {
		EditorNode::get_singleton()->show_warning("Load donor models and select the model to replace.");
		return;
	}
	Dictionary row = veg_model_option->get_item_metadata(veg_model_option->get_selected());
	if (grass_texture && row.has("grass_species")) {
		set_vegetation(fam, dens, String(), row["grass_species"], source, regenerate_layout);
		return;
	}
	if (!row.has("rule") || grass_texture != row.has("tree_texture")) {
		EditorNode::get_singleton()->show_warning("Choose a matching donor model or texture from the catalog.");
		return;
	}
	row.erase("tree_texture");
	row[grass_texture ? "texture_file" : "model_file"] = ProjectSettings::get_singleton()->globalize_path(source);
	Array rows;
	rows.push_back(row);
	Dictionary recipe;
	recipe["schema"] = "edf6-field-vegetation-models-v1";
	recipe["models"] = rows;
	const String path = OS::get_singleton()->get_temp_path().path_join(vformat("edf6_plant_recipe_%d.json", OS::get_singleton()->get_process_id()));
	{
		Ref<FileAccess> file = FileAccess::open(path, FileAccess::WRITE);
		if (file.is_null()) {
			EditorNode::get_singleton()->show_warning("Could not create the vegetation model recipe.");
			return;
		}
		file->store_string(JSON::stringify(recipe));
	}
	set_vegetation(fam, dens, path, String(), String(), regenerate_layout);
	DirAccess::remove_absolute(path);
}

void EDF6FieldSculptPlugin::_vegetation_stamp_pressed() {
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	if (!root) return;
	const String dir = String(root->get_meta(SNAME("edf6_native_original_mac_path"), String())).get_base_dir();
	String python, script, game, error;
	if (!EDF6NativeModelLibrary::get_tools(python, script, game, error)) {
		EditorNode::get_singleton()->show_warning(error);
		return;
	}
	List<String> args;
	args.push_back(script.get_base_dir().path_join("native_new_map.py"));
	args.push_back("vegetation-grid-options");
	args.push_back("--map-dir");
	args.push_back(dir);
	String output;
	int exit_code = -1;
	if (EDF6ToolLog::execute(python, args, &output, &exit_code, true) != OK || exit_code != 0) {
		const Variant refused = JSON::parse_string(output);
		EditorNode::get_singleton()->show_warning("Paint Vegetation:\n" + (refused.get_type() == Variant::DICTIONARY ? String(Dictionary(refused).get("error", output)) : output));
		return;
	}
	const Variant parsed = JSON::parse_string(output);
	if (parsed.get_type() != Variant::DICTIONARY) return;
	const Dictionary doc = parsed;
	const Array species = doc.get("species", Array());
	if (species.is_empty()) {
		EditorNode::get_singleton()->show_warning("No installed vegetation species in this map.");
		return;
	}
	if (!veg_stamp_dialog) {
		veg_stamp_dialog = memnew(ConfirmationDialog);
		veg_stamp_dialog->set_title("Paint Vegetation");
		veg_stamp_dialog->set_ok_button_text("Apply Area");
		VBoxContainer *box = memnew(VBoxContainer);
		Label *label = memnew(Label);
		label->set_custom_minimum_size(Size2(420, 0) * EDSCALE); // wrapped label: give it a width
		label->set_text("For one Own Tree choose a species, enter X and Z and click Place one. Height follows terrain. Radius and density apply only to brushes. Build Map Copy first to keep pending edits. This reloads the generated map.");
		label->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
		box->add_child(label);
		veg_stamp_species = memnew(OptionButton);
		box->add_child(veg_stamp_species);
		const auto spin = [&](const String &name, double lo, double hi, double step, double value) {
			Label *lbl = memnew(Label);
			lbl->set_text(name);
			box->add_child(lbl);
			SpinBox *control = memnew(SpinBox);
			control->set_min(lo);
			control->set_max(hi);
			control->set_step(step);
			control->set_value(value);
			box->add_child(control);
			return control;
		};
		veg_stamp_x = spin("Center X (m)", -2500, 2500, 0.001, 0);
		veg_stamp_z = spin("Center Z (m)", -2500, 2500, 0.001, 0);
		veg_stamp_radius = spin("Radius (m)", 1, 2500, 1, 32);
		veg_stamp_density = spin("Density", 0.05, 1, 0.05, 1);
		veg_stamp_dialog->add_child(box);
		veg_stamp_dialog->add_button("Place one", false, "single_tree");
		veg_stamp_dialog->add_button("Start Brush Drag", false, "brush_drag");
		veg_stamp_dialog->connect(SceneStringName(confirmed), callable_mp(this, &EDF6FieldSculptPlugin::_vegetation_stamp_confirmed));
		veg_stamp_dialog->connect("custom_action", callable_mp(this, &EDF6FieldSculptPlugin::_vegetation_stamp_custom_action));
		EditorNode::get_singleton()->get_gui_base()->add_child(veg_stamp_dialog);
	}
	veg_stamp_species->clear();
	HashSet<int> groups;
	for (int i = 0; i < species.size(); i++) {
		const Dictionary row = species[i];
		const int group = row["group"];
		const bool own_tree = row.get("own_tree", false);
		veg_stamp_species->add_item(own_tree ? "Own tree: " + String(row["name"]) : vformat("Group %d: %s", group, String(row["name"])));
		veg_stamp_species->set_item_metadata(-1, row);
		if (!groups.has(group)) {
			groups.insert(group);
			Dictionary erase;
			erase["group"] = group;
			erase["type"] = -1;
			veg_stamp_species->add_item(own_tree ? String("Erase own trees") : vformat("Erase group %d", group));
			veg_stamp_species->set_item_metadata(-1, erase);
		}
	}
	veg_stamp_species->select(0);
	veg_stamp_sha = doc.get("fmb_sha256", String());
	veg_stamp_root = root->get_instance_id();
	if (hover.valid && session_root == veg_stamp_root) {
		veg_stamp_x->set_value(hover.position.x);
		veg_stamp_z->set_value(hover.position.z);
	}
	veg_stamp_dialog->popup_centered(Size2i(460, 360));
}

void EDF6FieldSculptPlugin::_vegetation_stamp_confirmed() {
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	if (!root || root->get_instance_id() != veg_stamp_root || veg_stamp_species->get_selected() < 0) return;
	Dictionary stamp = veg_stamp_species->get_item_metadata(veg_stamp_species->get_selected());
	stamp["x"] = veg_stamp_x->get_value();
	stamp["z"] = veg_stamp_z->get_value();
	stamp["radius"] = veg_stamp_radius->get_value();
	stamp["density"] = veg_stamp_density->get_value();
	stamp["sha"] = veg_stamp_sha;
	_apply_vegetation_command(stamp, String(), 1.0, String(), String(), String());
}

void EDF6FieldSculptPlugin::_vegetation_stamp_custom_action(const StringName &p_action) {
	if (p_action == StringName("single_tree")) {
		auto *root = EDF6NativeModelLibrary::edited_map();
		if (!root || root->get_instance_id() != veg_stamp_root || veg_stamp_species->get_selected() < 0) return;
		Dictionary stamp = Dictionary(veg_stamp_species->get_item_metadata(veg_stamp_species->get_selected())).duplicate();
		if (!bool(stamp.get("own_tree", false))) {
			EditorNode::get_singleton()->show_warning("Select an Own Tree species to place one tree.");
			return;
		}
		stamp["single_tree"] = true;
		stamp["x"] = veg_stamp_x->get_value();
		stamp["z"] = veg_stamp_z->get_value();
		stamp["sha"] = veg_stamp_sha;
		stamp["radius"] = 1;
		stamp["density"] = 1;
		veg_stamp_dialog->hide();
		_apply_vegetation_command(stamp, String(), 1.0, String(), String(), String());
		return;
	}
	if (p_action != StringName("brush_drag")) return;
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	if (!root || root->get_instance_id() != veg_stamp_root || veg_stamp_species->get_selected() < 0) return;
	Dictionary stamp = veg_stamp_species->get_item_metadata(veg_stamp_species->get_selected());
	stamp["radius"] = veg_stamp_radius->get_value();
	stamp["density"] = veg_stamp_density->get_value();
	stamp["sha"] = veg_stamp_sha;
	veg_drag_stamp = stamp;
	veg_drag_points.clear();
	String err;
	if (!_ensure_session(root, err)) {
		EditorNode::get_singleton()->show_warning(err);
		return;
	}
	if (sculpt_button && sculpt_button->is_pressed()) sculpt_button->set_pressed(false);
	if (paint_button && paint_button->is_pressed()) paint_button->set_pressed(false);
	veg_drag_active = true;
	veg_stamp_dialog->hide();
	if (status) {
		status->set_text("Paint Vegetation Brush Drag: drag LMB across terrain to paint/erase.");
	}
}

void EDF6FieldSculptPlugin::_veg_drag_dab() {
	if (!hover.valid || !veg_drag_active) return;
	const Vector2 p(hover.position.x, hover.position.z);
	const real_t min_step = MAX(real_t(2.0), real_t(veg_drag_stamp.get("radius", 32.0)) * real_t(0.55));
	if (!veg_drag_points.is_empty() && veg_drag_points[veg_drag_points.size() - 1].distance_to(p) < min_step) {
		return;
	}
	veg_drag_points.push_back(p);
	_draw_ring();
}

bool EDF6FieldSculptPlugin::set_vegetation(const String &p_family, real_t p_density, const String &p_custom_models, const String &p_grass_species, const String &p_grass_texture, bool p_regenerate_layout) {
	return _apply_vegetation_command(Dictionary(), p_family, p_density, p_custom_models, p_grass_species, p_grass_texture, p_regenerate_layout);
}

void EDF6FieldSculptPlugin::_own_tree_pressed() {
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	if (!root) return;
	const String dir = String(root->get_meta(SNAME("edf6_native_original_mac_path"), String())).get_base_dir();
	// The names come from the report of the map, the same list the tool checks.
	const Variant workspace = JSON::parse_string(FileAccess::get_file_as_string(dir.path_join("EDF6_MAP_TOOLS_WORKSPACE.json")));
	Array known;
	if (workspace.get_type() == Variant::DICTIONARY) {
		const Dictionary build = Dictionary(workspace).get("build", Dictionary());
		const Variant report = JSON::parse_string(FileAccess::get_file_as_string(dir.path_join(String(build.get("report", "BUILD_REPORT.json")))));
		if (report.get_type() == Variant::DICTIONARY) known = Dictionary(report).get("own_trees", Array());
	}
	EDF6OwnTreeDialog *dialog = ObjectDB::get_instance<EDF6OwnTreeDialog>(own_tree_dialog_id);
	if (!dialog) {
		dialog = memnew(EDF6OwnTreeDialog);
		own_tree_dialog_id = dialog->get_instance_id();
		dialog->connect("tree_requested", callable_mp(this, &EDF6FieldSculptPlugin::_own_tree_requested));
		dialog->connect("remove_requested", callable_mp(this, &EDF6FieldSculptPlugin::_own_tree_removed));
		EditorNode::get_singleton()->get_gui_base()->add_child(dialog);
	}
	dialog->open(known);
}

void EDF6FieldSculptPlugin::_own_tree_requested(const Dictionary &p_spec, const String &p_folder) {
	const String spec_path = p_folder.path_join("own_tree.json");
	Ref<FileAccess> file = FileAccess::open(spec_path, FileAccess::WRITE);
	if (file.is_null()) {
		EditorNode::get_singleton()->show_warning("Own Tree: could not write to the temporary folder.");
		return;
	}
	file->store_string(JSON::stringify(p_spec));
	file.unref();
	Dictionary command;
	command["command"] = "add-own-tree";
	command["option"] = "--spec";
	command["value"] = spec_path;
	_apply_vegetation_command(command, String(), 1.0, String(), String(), String());
	Ref<DirAccess> folder = DirAccess::open(p_folder);
	if (folder.is_valid()) {
		folder->erase_contents_recursive();
		DirAccess::remove_absolute(p_folder);
	}
}

void EDF6FieldSculptPlugin::_own_tree_removed(const String &p_name) {
	Dictionary command;
	command["command"] = "remove-own-tree";
	command["option"] = "--name";
	command["value"] = p_name;
	_apply_vegetation_command(command, String(), 1.0, String(), String(), String());
}

bool EDF6FieldSculptPlugin::_apply_vegetation_command(const Dictionary &p_stamp, const String &p_family, real_t p_density, const String &p_custom_models, const String &p_grass_species, const String &p_grass_texture, bool p_regenerate_layout) {
	EDF6MapProject3D *root = EDF6NativeModelLibrary::edited_map();
	if (!root) {
		return false;
	}
	const String dir = String(root->get_meta(SNAME("edf6_native_original_mac_path"), String())).get_base_dir();
	if (dir.is_empty() || !FileAccess::exists(dir.path_join("EDF6_MAP_TOOLS_WORKSPACE.json"))) {
		if (status) status->set_text("Set Vegetation requires a generated IG_* map folder.");
		return false;
	}
	if (!_map_files_can_change(root, "changing vegetation")) {
		return false;
	}
	String python, script, game, error;
	if (!EDF6NativeModelLibrary::get_tools(python, script, game, error)) {
		EditorNode::get_singleton()->show_warning(error);
		return false;
	}
	const String new_map_py = script.get_base_dir().path_join("native_new_map.py");
	const String tmp_json = OS::get_singleton()->get_temp_path().path_join("edf6_apply_veg.json");
	List<String> args;
	args.push_back(new_map_py);
	if (p_stamp.has("command")) { // Own Tree
		args.push_back(String(p_stamp["command"]));
		args.push_back("--map-dir");
		args.push_back(dir);
		args.push_back(String(p_stamp["option"]));
		args.push_back(String(p_stamp["value"]));
	} else if (!p_stamp.is_empty()) {
		args.push_back("stamp-vegetation");
		if (p_stamp.get("single_tree", false)) args.push_back("--single-tree");
		args.push_back("--map-dir");
		args.push_back(dir);
		args.push_back("--group");
		args.push_back(itos(int(p_stamp["group"])));
		args.push_back("--species");
		args.push_back(itos(int(p_stamp["type"])));
		args.push_back("--x");
		args.push_back(rtos(double(p_stamp["x"])));
		args.push_back("--z");
		args.push_back(rtos(double(p_stamp["z"])));
		args.push_back("--radius");
		args.push_back(rtos(double(p_stamp["radius"])));
		args.push_back("--density");
		args.push_back(rtos(double(p_stamp["density"])));
		args.push_back("--expected-sha");
		args.push_back(String(p_stamp["sha"]));
		if (p_stamp.has("more")) {
			args.push_back("--more-centers");
			args.push_back(JSON::stringify(p_stamp["more"]));
		}
	} else {
		args.push_back("apply-vegetation");
		args.push_back("--map-dir");
		args.push_back(dir);
		args.push_back("--game-dir");
		args.push_back(game);
		args.push_back("--vegetation-family");
		args.push_back(p_family);
		args.push_back("--vegetation-density");
		args.push_back(rtos(p_density));
		if (p_regenerate_layout) args.push_back("--regenerate-layout");
		if (!p_custom_models.is_empty()) {
			args.push_back("--custom-models");
			args.push_back(ProjectSettings::get_singleton()->globalize_path(p_custom_models));
		}
		if (!p_grass_species.is_empty() || !p_grass_texture.is_empty()) {
			args.push_back("--grass-species");
			args.push_back(p_grass_species);
			args.push_back("--grass-texture");
			args.push_back(ProjectSettings::get_singleton()->globalize_path(p_grass_texture));
		}
	}
	DirAccess::remove_absolute(tmp_json);
	args.push_back("--result-json");
	args.push_back(tmp_json);

	const String title = p_stamp.has("command") ? String("Own Tree") : (p_stamp.is_empty() ? String("Set Vegetation") : String("Paint Vegetation"));
	EDF6Progress::Scope progress(title);
	EDF6Progress::phase(p_stamp.has("command") ? String("Working on the tree") : (p_stamp.is_empty() ? vformat("Copying vegetation from %s", p_family) : String("Painting vegetation")), 0.0f, 1.0f);
	String out;
	int exit_code = -1;
	const Error err = EDF6ToolLog::execute(python, args, &out, &exit_code, true);
	if (err != OK || !FileAccess::exists(tmp_json)) {
		EditorNode::get_singleton()->show_warning(title + " failed. See the tool log.");
		return false;
	}
	const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(tmp_json));
	if (parsed.get_type() != Variant::DICTIONARY || String(Dictionary(parsed).get("status", "")) != "PASS") {
		const String msg = parsed.get_type() == Variant::DICTIONARY ? String(Dictionary(parsed).get("error", "Unknown error")) : String("Invalid response.");
		EditorNode::get_singleton()->show_warning(title + " refused:\n" + msg);
		return false;
	}
	const String fam = String(Dictionary(parsed).get("family", root->get_map_family()));
	const String mac_path = dir.path_join(fam + ".MAC");
	const String rab_path = dir.path_join(fam + ".RAB");
	const String fmb_path = dir.path_join(String(Dictionary(parsed).get("field_fmb", fam + ".FMB")));
	if (EDF6MissionStudioEditorPlugin::active) {
		EDF6MissionStudioEditorPlugin::active->reload_map(fam, mac_path, rab_path, fmb_path);
	}
	const Array warnings = Dictionary(parsed).get("warnings", Array());
	if (!warnings.is_empty()) {
		String text = title + ":";
		for (int i = 0; i < warnings.size(); i++) {
			text += "\n" + String(warnings[i]);
		}
		EditorNode::get_singleton()->show_warning(text);
	}
	return true;
}

#endif // TOOLS_ENABLED
