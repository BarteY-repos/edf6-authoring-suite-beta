#include "edf6_project_tools.h"
#include "scene/gui/text_edit.h"

#ifdef TOOLS_ENABLED

#include "../core/edf6_cpk_core.h"
#include "../mission/edf6_bundle_plugin.h"
#include "../mission/edf6_bundle_project.h"
#include "../mission/edf6_map_weather.h"
#include "../mission/edf6_mission_authoring_nodes.h"
#include "../mission/edf6_mission_compiler.h"
#include "../mission/edf6_mission_weather_policy.h"
#include "../mission/edf6_native_package_policy.h"
#include "core/config/project_settings.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/image.h"
#include "core/io/json.h"
#include "core/io/resource_loader.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "core/os/os.h"
#include "edf6_mission_studio_editor_plugin.h"
#include "edf6_progress.h"
#include "editor/editor_data.h"
#include "editor/editor_interface.h"
#include "editor/editor_node.h"
#include "editor/file_system/editor_paths.h"
#include "editor/scene/3d/node_3d_editor_plugin.h"
#include "editor/themes/editor_scale.h"
#include "scene/3d/camera_3d.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/check_box.h"
#include "scene/gui/dialogs.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/grid_container.h"
#include "scene/gui/item_list.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/option_button.h"
#include "scene/gui/spin_box.h"
#include "scene/gui/tab_container.h"
#include "scene/gui/texture_rect.h"
#include "scene/gui/tree.h"
#include "scene/main/scene_tree.h"
#include "scene/main/timer.h"
#include "scene/main/viewport.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/packed_scene.h"
#include "scene/scene_string_names.h"

using Plugin = EDF6MissionStudioEditorPlugin;

EDF6ProjectTools *EDF6ProjectTools::singleton = nullptr;

EDF6ProjectTools::EDF6ProjectTools() {
	singleton = this;
}

EDF6ProjectTools::~EDF6ProjectTools() {
	if (singleton == this) {
		singleton = nullptr;
	}
}

void EDF6ProjectTools::_bind_methods() {
	ClassDB::bind_method(D_METHOD("move_mission", "pack", "mission", "to_pack", "to_index"), &EDF6ProjectTools::move_mission);
	ClassDB::bind_method(D_METHOD("find_in_project", "text"), &EDF6ProjectTools::find_in_project);
	ClassDB::bind_method(D_METHOD("check_bundle"), &EDF6ProjectTools::check_bundle);
	ClassDB::bind_method(D_METHOD("dependency_rows"), &EDF6ProjectTools::dependency_rows);
	ClassDB::bind_method(D_METHOD("unused_rows"), &EDF6ProjectTools::unused_rows);
	ClassDB::bind_method(D_METHOD("remove_assets", "ids"), &EDF6ProjectTools::remove_assets);
	ClassDB::bind_method(D_METHOD("plugin_rows"), &EDF6ProjectTools::plugin_rows);
	ClassDB::bind_method(D_METHOD("add_plugins", "files"), &EDF6ProjectTools::add_plugins);
	ClassDB::bind_method(D_METHOD("remove_plugins", "names"), &EDF6ProjectTools::remove_plugins);
	ClassDB::bind_method(D_METHOD("campaign_rows"), &EDF6ProjectTools::campaign_rows);
	ClassDB::bind_method(D_METHOD("build_batch", "items", "folder"), &EDF6ProjectTools::build_batch);
}

void EDF6ProjectTools::attach(Node *p_owner, Tree *p_bundle_tree) {
	EDF6ProjectTools *tools = memnew(EDF6ProjectTools);
	tools->set_name("EDF6ProjectTools");
	p_owner->add_child(tools);
	tools->bundle_tree = p_bundle_tree;
	p_bundle_tree->set_drag_forwarding(callable_mp(tools, &EDF6ProjectTools::_drag).bind(p_bundle_tree), callable_mp(tools, &EDF6ProjectTools::_can_drop).bind(p_bundle_tree), callable_mp(tools, &EDF6ProjectTools::_drop).bind(p_bundle_tree));
}

bool EDF6ProjectTools::run(const String &p_tool) {
	if (!singleton || !Plugin::active) {
		return false;
	}
	if (p_tool == "@tool_search") {
		singleton->_show_search();
	} else if (p_tool == "@tool_check") {
		singleton->_show_check();
	} else if (p_tool == "@tool_templates") {
		singleton->_show_templates();
	} else if (p_tool == "@tool_subtitles") {
		singleton->_show_subtitles();
	} else if (p_tool == "@tool_weather") {
		singleton->_show_weather();
	} else if (p_tool == "@tool_picture") {
		singleton->_show_picture();
	} else if (p_tool == "@tool_campaign") {
		singleton->_show_campaign();
	} else if (p_tool == "@tool_files") {
		singleton->_show_files();
	} else if (p_tool == "@tool_plugins") {
		singleton->_show_plugins();
	} else if (p_tool == "@tool_batch") {
		singleton->_show_batch();
	} else {
		return false;
	}
	return true;
}

template <typename T>
static T *_window(const String &p_title, VBoxContainer **r_column) {
	T *dialog = memnew(T);
	dialog->set_title(p_title);
	dialog->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
	*r_column = memnew(VBoxContainer);
	dialog->add_child(*r_column);
	EditorInterface::get_singleton()->get_base_control()->add_child(dialog);
	return dialog;
}

// The window deletes itself when it closes.
static void _open(AcceptDialog *p_dialog, const Size2i &p_size) {
	p_dialog->popup_centered_clamped(p_size * EDSCALE);
	p_dialog->connect(SceneStringName(visibility_changed), callable_mp(static_cast<Node *>(p_dialog), &Node::queue_free), Object::CONNECT_ONE_SHOT | Object::CONNECT_DEFERRED);
}

static Label *_text(const String &p_text) {
	Label *label = memnew(Label);
	label->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	label->set_custom_minimum_size(Size2(440 * EDSCALE, 0)); // without a width the text asks for a very tall window
	label->set_text(p_text);
	return label;
}

static EDF6MissionProject3D *_mission(Node **r_root = nullptr) {
	Node *root = EditorInterface::get_singleton()->get_edited_scene_root();
	if (r_root) {
		*r_root = root;
	}
	if (!root) {
		return nullptr;
	}
	if (EDF6MissionProject3D *project = Object::cast_to<EDF6MissionProject3D>(root)) {
		return project;
	}
	for (int i = 0; i < root->get_child_count(); i++) {
		if (EDF6MissionProject3D *project = Object::cast_to<EDF6MissionProject3D>(root->get_child(i))) {
			return project;
		}
	}
	return nullptr;
}

// ---------------------------------------------------------------- mission order

static bool _row(const TreeItem *p_item, String &r_kind, int &r_pack, int &r_mission) {
	if (!p_item || p_item->get_metadata(0).get_type() != Variant::DICTIONARY) {
		return false;
	}
	const Dictionary data = p_item->get_metadata(0);
	r_kind = data.get("kind", String());
	r_pack = data.get("pack", -1);
	r_mission = data.get("mission", -1);
	return true;
}

Variant EDF6ProjectTools::_drag(const Point2 &p_point, Tree *p_tree) {
	String kind;
	int pack = -1, mission = -1;
	TreeItem *item = p_tree->get_item_at_position(p_point);
	if (!_row(item, kind, pack, mission) || kind != "mission") {
		return Variant();
	}
	Label *preview = memnew(Label);
	preview->set_text(item->get_text(0));
	p_tree->set_drag_preview(preview);
	Dictionary data;
	data["type"] = "edf6_bundle_mission";
	data["pack"] = pack;
	data["mission"] = mission;
	return data;
}

bool EDF6ProjectTools::_drop_target(const Point2 &p_point, const Variant &p_data, const Tree *p_tree, int &r_pack, int &r_index) const {
	if (!Plugin::active || p_data.get_type() != Variant::DICTIONARY || String(Dictionary(p_data).get("type", String())) != "edf6_bundle_mission") {
		return false;
	}
	const EDF6BundleProject::Project &project = Plugin::active->bundle_project;
	String kind;
	int mission = -1;
	if (!_row(p_tree->get_item_at_position(p_point), kind, r_pack, mission) || r_pack < 0 || r_pack >= project.packs.size()) {
		return false;
	}
	if (kind == "pack") {
		r_index = project.packs[r_pack].missions.size();
		return true;
	}
	if (kind != "mission") {
		return false;
	}
	r_index = mission + (p_tree->get_drop_section_at_position(p_point) > 0 ? 1 : 0);
	return true;
}

bool EDF6ProjectTools::_can_drop(const Point2 &p_point, const Variant &p_data, Tree *p_tree) {
	String kind;
	int pack = -1, mission = -1, index = -1;
	_row(p_tree->get_item_at_position(p_point), kind, pack, mission);
	p_tree->set_drop_mode_flags(kind == "pack" ? Tree::DROP_MODE_ON_ITEM : Tree::DROP_MODE_INBETWEEN);
	return _drop_target(p_point, p_data, p_tree, pack, index);
}

void EDF6ProjectTools::_drop(const Point2 &p_point, const Variant &p_data, Tree *p_tree) {
	int pack = -1, index = -1;
	if (_drop_target(p_point, p_data, p_tree, pack, index)) {
		const Dictionary data = p_data;
		move_mission(data["pack"], data["mission"], pack, index);
	}
}

bool EDF6ProjectTools::move_mission(int p_pack, int p_mission, int p_to_pack, int p_to_index) {
	Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded) {
		return false;
	}
	EDF6BundleProject::Project candidate = plugin->bundle_project;
	if (p_pack < 0 || p_pack >= candidate.packs.size() || p_to_pack < 0 || p_to_pack >= candidate.packs.size() ||
			p_mission < 0 || p_mission >= candidate.packs[p_pack].missions.size() ||
			p_to_index < 0 || p_to_index > candidate.packs[p_to_pack].missions.size()) {
		return false;
	}
	const EDF6BundleProject::MissionRef moving = candidate.packs[p_pack].missions[p_mission];
	if (p_pack == p_to_pack) {
		if (p_to_index > p_mission) {
			p_to_index--; // the row leaves its old place first
		}
		if (p_to_index == p_mission) {
			return false;
		}
	}
	const String before = EDF6BundleProject::to_json(plugin->bundle_project);
	candidate.packs.write[p_pack].missions.remove_at(p_mission);
	candidate.packs.write[p_to_pack].missions.insert(p_to_index, moving);
	String error;
	// Packs can have their own files for one map, so a move between packs passes the full check, as the button does.
	if ((p_pack != p_to_pack && (!EDF6BundleProject::validate(candidate, error, true) || !plugin->_bundle_validate_custom_map_coverage(error, String(), &candidate))) ||
			!EDF6BundleProject::save(plugin->selected_bundle_project_path, candidate, error)) {
		plugin->_report_product_error("BUNDLE", "bundle-edit", "The mission was not moved.", "Correct the reported Bundle problem, then move the mission again. The old order is kept.", error, "BUNDLE", plugin->selected_bundle_project_path);
		return false;
	}
	plugin->bundle_project = candidate;
	plugin->_bundle_refresh_tree();
	plugin->_bundle_select_tree_pack_or_mission(candidate.packs[p_to_pack].id, moving.scene_path);
	plugin->_register_bundle_snapshot_undo("Move Bundle Mission", before);
	plugin->_set_status(vformat("%s is now mission %d of %s.", moving.id, p_to_index + 1, candidate.packs[p_to_pack].id));
	return true;
}

// ---------------------------------------------------------------- mission picture

static constexpr int PICTURE_W = 440;
static constexpr int PICTURE_H = 220;

void EDF6ProjectTools::_show_picture() {
	Node *root = nullptr;
	if (!_mission(&root) || root->get_scene_file_path().is_empty()) {
		Plugin::active->_set_status("Open and save a mission first. The picture is kept next to its scene.");
		return;
	}
	if (AcceptDialog *open = ObjectDB::get_instance<AcceptDialog>(picture_dialog)) {
		open->grab_focus();
		return;
	}
	EditorInterface::get_singleton()->set_main_screen_editor("3D");
	VBoxContainer *column = nullptr;
	AcceptDialog *dialog = _window<AcceptDialog>("Mission picture", &column);
	picture_dialog = dialog->get_instance_id();
	dialog->set_exclusive(false); // the 3D view behind it stays usable
	dialog->set_ok_button_text("Save picture");
	picture_view = memnew(SubViewport);
	picture_view->set_size(Size2i(PICTURE_W, PICTURE_H) * 2);
	picture_view->set_msaa_3d(Viewport::MSAA_4X);
	picture_view->set_update_mode(SubViewport::UPDATE_ALWAYS);
	picture_view->set_world_3d(Node3DEditor::get_singleton()->get_editor_viewport(0)->get_viewport_node()->find_world_3d());
	Camera3D *camera = memnew(Camera3D);
	picture_view->add_child(camera);
	column->add_child(picture_view);
	camera->set_current(true);
	TextureRect *shown = memnew(TextureRect);
	shown->set_texture(picture_view->get_texture());
	shown->set_custom_minimum_size(Size2(PICTURE_W, PICTURE_H));
	shown->set_expand_mode(TextureRect::EXPAND_IGNORE_SIZE);
	shown->set_h_size_flags(Control::SIZE_SHRINK_CENTER);
	column->add_child(shown);
	CheckBox *units = memnew(CheckBox);
	units->set_text("Show units and mission guides");
	units->connect(SceneStringName(toggled), callable_mp(this, &EDF6ProjectTools::_picture_units));
	column->add_child(units);
	column->add_child(_text("Move the camera in the 3D view until the picture looks right. Players see it in the mission list."));
	Timer *timer = memnew(Timer);
	timer->set_wait_time(0.05);
	timer->set_autostart(true);
	timer->connect(SNAME("timeout"), callable_mp(this, &EDF6ProjectTools::_picture_tick));
	column->add_child(timer);
	_picture_units(false);
	_picture_tick();
	dialog->connect(SceneStringName(confirmed), callable_mp(this, &EDF6ProjectTools::_picture_save));
	_open(dialog, Size2i(500, 360));
}

void EDF6ProjectTools::_picture_units(bool p_on) {
	if (ObjectDB::get_instance(picture_dialog)) {
		// Godot draws gizmos, the grid and its tools on layers above the 20 a scene can use.
		const uint32_t scene_layers = (1u << 20) - 1;
		Object::cast_to<Camera3D>(picture_view->get_child(0))->set_cull_mask(p_on ? scene_layers | (1u << Node3DEditorViewport::GIZMO_EDIT_LAYER) : scene_layers);
	}
}

void EDF6ProjectTools::_picture_tick() {
	if (!ObjectDB::get_instance(picture_dialog)) {
		return;
	}
	const Camera3D *from = Node3DEditor::get_singleton()->get_editor_viewport(0)->get_camera_3d();
	Camera3D *to = Object::cast_to<Camera3D>(picture_view->get_child(0));
	to->set_global_transform(from->get_global_transform());
	if (from->get_projection() == Camera3D::PROJECTION_PERSPECTIVE) {
		to->set_perspective(from->get_fov(), from->get_near(), from->get_far());
	} else {
		to->set_orthogonal(from->get_size(), from->get_near(), from->get_far());
	}
}

void EDF6ProjectTools::_picture_save() {
	if (!ObjectDB::get_instance(picture_dialog)) {
		return;
	}
	String error;
	const String path = save_picture(picture_view->get_texture()->get_image(), error);
	if (path.is_empty()) {
		EditorNode::get_singleton()->show_warning(error, "Mission picture");
		return;
	}
	Plugin::active->_set_status("Mission picture saved: " + path + ". Save the mission, then publish the Bundle.");
}

String EDF6ProjectTools::save_picture(const Ref<Image> &p_image, String &r_error) {
	Node *root = nullptr;
	EDF6MissionProject3D *project = _mission(&root);
	if (!project || p_image.is_null() || p_image->is_empty()) {
		r_error = "There is no picture of an open mission to save.";
		return String();
	}
	Ref<Image> image = p_image->duplicate();
	image->convert(Image::FORMAT_RGB8);
	image->clear_mipmaps();
	if (image->get_size() != Size2i(PICTURE_W, PICTURE_H)) {
		image->resize(PICTURE_W, PICTURE_H, Image::INTERPOLATE_LANCZOS);
	}
	if (image->compress_from_channels(Image::COMPRESS_S3TC, Image::USED_CHANNELS_RGB) != OK || image->get_format() != Image::FORMAT_DXT1) {
		r_error = "The picture could not be compressed to DXT1.";
		return String();
	}
	// DDS: magic, 124-byte header, one level.
	Vector<uint8_t> dds;
	dds.resize_initialized(128);
	uint32_t *head = reinterpret_cast<uint32_t *>(dds.ptrw());
	head[0] = 0x20534444; // "DDS "
	head[1] = 124;
	head[2] = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000; // caps, height, width, pixel format, linear size
	head[3] = PICTURE_H;
	head[4] = PICTURE_W;
	head[5] = image->get_data().size();
	head[19] = 32;
	head[20] = 0x4; // four-character code
	head[21] = 0x31545844; // "DXT1"
	head[27] = 0x1000; // texture
	dds.append_array(image->get_data());

	// A new file every time, so that Undo finds the picture that was there before.
	const String base = root->get_scene_file_path().get_basename() + "_picture";
	String path = base + ".dds";
	for (int i = 2; FileAccess::exists(path); i++) {
		path = base + "_" + itos(i) + ".dds";
	}
	if (!Plugin::active->_ensure_safe_product_output(ProjectSettings::get_singleton()->globalize_path(path), "Mission picture")) {
		r_error = "The folder of this mission cannot be written to.";
		return String();
	}
	Ref<FileAccess> file = FileAccess::open(path, FileAccess::WRITE);
	if (file.is_null() || !file->store_buffer(dds)) {
		r_error = "Could not write " + path;
		return String();
	}
	file.unref();
	Vector<uint8_t> check;
	int w = 0, h = 0;
	if (!EDF6MissionCompiler::read_thumbnail_dds(path, check, w, h, r_error)) {
		return String();
	}
	const Dictionary before = Plugin::active->_capture_storage_state(project);
	project->set_thumbnail_source_path(path);
	Plugin::active->_register_storage_undo("Set Mission Picture", project, before);
	EditorInterface::get_singleton()->mark_scene_as_unsaved();
	Plugin::active->_mission_note_document_changed();
	return path;
}

// ---------------------------------------------------------------- search

static void _project_files(const String &p_dir, int p_depth, PackedStringArray &r_files) {
	if (p_depth > 8 || FileAccess::exists(p_dir.path_join(".gdignore"))) {
		return;
	}
	for (const String &file : DirAccess::get_files_at(p_dir)) {
		const String ext = file.get_extension().to_lower();
		if (ext == "tscn" || ext == "json" || ext == "ac") {
			r_files.push_back(p_dir.path_join(file));
		}
	}
	for (const String &dir : DirAccess::get_directories_at(p_dir)) {
		if (!dir.begins_with(".") && dir != "addons") {
			_project_files(p_dir.path_join(dir), p_depth + 1, r_files);
		}
	}
}

static String _attribute(const String &p_line, const String &p_name) {
	const int at = p_line.find(" " + p_name + "=\"");
	return at < 0 ? String() : p_line.substr(at + p_name.length() + 3).get_slice("\"", 0);
}

static String _decode(const Vector<uint8_t> &p_bytes) {
	return p_bytes.size() > 1 && p_bytes[0] == 0xff && p_bytes[1] == 0xfe
			? String::utf16(reinterpret_cast<const char16_t *>(p_bytes.ptr() + 2), (p_bytes.size() - 2) / 2)
			: String::utf8(reinterpret_cast<const char *>(p_bytes.ptr()), p_bytes.size());
}

Array EDF6ProjectTools::find_in_project(const String &p_text) const {
	Array found;
	const String needle = p_text.strip_edges();
	if (needle.is_empty()) {
		return found;
	}
	PackedStringArray files;
	_project_files("res://", 0, files);
	const String bundle = Plugin::active ? Plugin::active->selected_bundle_project_path : String();
	if (!bundle.is_empty() && !files.has(ProjectSettings::get_singleton()->localize_path(bundle))) {
		files.push_back(bundle);
	}
	for (const String &path : files) {
		if (FileAccess::get_size(path) > 64 * 1024 * 1024) {
			continue; // a scene with its meshes inside, not a mission
		}
		const bool scene = path.get_extension().to_lower() == "tscn";
		const String text = _decode(FileAccess::get_file_as_bytes(path));
		if (text.findn(needle) < 0) {
			continue;
		}
		String node, property;
		bool in_node = false, in_string = false;
		const Vector<String> lines = text.split("\n");
		for (int i = 0; i < lines.size(); i++) {
			const String &line = lines[i];
			if (scene && !in_string) {
				if (line.begins_with("[")) {
					in_node = line.begins_with("[node ");
					property = String();
					const String parent = _attribute(line, "parent"), name = _attribute(line, "name");
					if (!in_node) {
						node = String();
					} else if (parent.is_empty()) {
						node = "."; // the scene's root
					} else {
						node = parent == "." ? name : parent + "/" + name;
					}
				} else if (line.contains(" = ")) {
					property = line.get_slice(" = ", 0);
				}
			}
			if (scene && (in_string || !line.begins_with("["))) {
				// A text value can run over several lines; those lines are not properties.
				for (int c = 0; c < line.length(); c++) {
					if (line[c] == '\\') {
						c++;
					} else if (line[c] == '"') {
						in_string = !in_string;
					}
				}
			}
			if ((scene && !in_node) || line.findn(needle) < 0) {
				continue;
			}
			Dictionary hit;
			hit["file"] = path;
			hit["line"] = i + 1;
			hit["node"] = node;
			hit["property"] = property;
			hit["text"] = line.strip_edges().left(180);
			found.push_back(hit);
			if (found.size() >= 1000) {
				return found;
			}
		}
	}
	return found;
}

void EDF6ProjectTools::_show_search() {
	VBoxContainer *column = nullptr;
	AcceptDialog *dialog = _window<AcceptDialog>("Find in project", &column);
	dialog->set_ok_button_text("Close");
	LineEdit *edit = memnew(LineEdit);
	edit->set_placeholder("ID, text or file path, then Enter");
	column->add_child(edit);
	Label *count = _text("Searches every mission, script and Bundle file of this project as last saved.");
	column->add_child(count);
	ItemList *list = memnew(ItemList);
	list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	column->add_child(list);
	edit->connect(SceneStringName(text_submitted), callable_mp(this, &EDF6ProjectTools::_search_run).bind(list, count));
	list->connect(SNAME("item_activated"), callable_mp(this, &EDF6ProjectTools::_search_open).bind(list, dialog));
	_open(dialog, Size2i(900, 560));
	edit->grab_focus();
}

void EDF6ProjectTools::_search_run(const String &p_text, ItemList *p_list, Label *p_count) {
	p_list->clear();
	const Array found = find_in_project(p_text);
	for (int i = 0; i < found.size(); i++) {
		const Dictionary hit = found[i];
		const String node = hit["node"];
		const int row = p_list->add_item(String(hit["file"]).get_file() + "  |  " + (node.is_empty() ? "line " + itos(hit["line"]) : node) + "  |  " + String(hit["text"]));
		p_list->set_item_metadata(row, hit);
		p_list->set_item_tooltip(row, String(hit["file"]) + ":" + itos(hit["line"]));
	}
	p_count->set_text(found.is_empty()
					? String("Nothing found. Unsaved changes are not searched.")
					: vformat("%d places%s. Double-click opens the mission and selects the object.", found.size(), found.size() >= 1000 ? " (the first 1000)" : ""));
}

void EDF6ProjectTools::_search_open(int p_row, ItemList *p_list, AcceptDialog *p_dialog) {
	const Dictionary hit = p_list->get_item_metadata(p_row);
	const String path = hit["file"];
	p_dialog->hide();
	if (path.get_extension().to_lower() != "tscn") {
		OS::get_singleton()->shell_show_in_file_manager(ProjectSettings::get_singleton()->globalize_path(path), true);
		return;
	}
	EditorInterface::get_singleton()->open_scene_from_path(path);
	callable_mp(this, &EDF6ProjectTools::_search_select).call_deferred(path, hit["node"], 20);
	// Opening a mission also loads its map and selects that, so the object is selected once more after it.
	get_tree()->create_timer(1.0)->connect(SNAME("timeout"), callable_mp(this, &EDF6ProjectTools::_search_select).bind(path, hit["node"], 0), CONNECT_DEFERRED);
}

void EDF6ProjectTools::_search_select(const String &p_scene, const String &p_node, int p_tries) {
	Node *root = EditorInterface::get_singleton()->get_edited_scene_root();
	if (!root || root->get_scene_file_path() != p_scene) {
		if (p_tries > 0) { // the editor opens the scene over the next frames
			get_tree()->connect(SNAME("process_frame"), callable_mp(this, &EDF6ProjectTools::_search_select).bind(p_scene, p_node, p_tries - 1), CONNECT_ONE_SHOT);
		}
		return;
	}
	if (Node *node = root->get_node_or_null(NodePath(p_node))) {
		Plugin::active->_mission_navigation_select_node(node, "AUTO");
	}
}

// ---------------------------------------------------------------- Bundle check

static String _key(const String &p_path) {
	const String key = p_path.replace("\\", "/").to_lower().trim_prefix("app:/").trim_prefix("/");
	return key.begins_with("sound/adx/") ? "sound/pc/" + key.trim_prefix("sound/adx/") : key; // one folder for the game
}

// Runtime path (lower case) -> file.
static void _tree_files(const String &p_root, const String &p_prefix, HashMap<String, String> &r_files, int p_depth = 0) {
	if (p_depth > 16 || !DirAccess::dir_exists_absolute(p_root)) {
		return;
	}
	for (const String &file : DirAccess::get_files_at(p_root)) {
		r_files[_key(p_prefix.path_join(file))] = p_root.path_join(file);
	}
	for (const String &dir : DirAccess::get_directories_at(p_root)) {
		_tree_files(p_root.path_join(dir), p_prefix.path_join(dir), r_files, p_depth + 1);
	}
}

static void _asset_files(const EDF6BundleProject::AssetRef &p_asset, HashMap<String, String> &r_files) {
	const String source = ProjectSettings::get_singleton()->globalize_path(p_asset.source_path);
	if (DirAccess::dir_exists_absolute(source)) {
		_tree_files(source, p_asset.runtime_path, r_files);
	} else {
		r_files[_key(p_asset.runtime_path)] = source;
	}
}

// False when the index of the game's archives is missing or old.
bool EDF6ProjectTools::_game_files(HashSet<String> &r_files) {
	const Plugin *plugin = Plugin::active;
	return !plugin->catalog_archives.is_empty() && plugin->_indexed_game_paths(r_files) == plugin->catalog_archives.size();
}

static bool _same_file(const String &p_a, const String &p_b) {
	return FileAccess::get_size(p_a) == FileAccess::get_size(p_b) && FileAccess::get_sha256(p_a) == FileAccess::get_sha256(p_b);
}

// The core DLL carries "EDF6MLCore 1.2.3 ..." as UTF-16.
static String _platform_version(const String &p_dll) {
	const Vector<uint8_t> bytes = FileAccess::get_file_as_bytes(p_dll);
	const char *mark = "EDF6MLCore ";
	const int length = 11;
	for (int i = 0; i + (length + 24) * 2 < bytes.size(); i++) {
		int n = 0;
		while (n < length && bytes[i + n * 2] == uint8_t(mark[n]) && bytes[i + n * 2 + 1] == 0) {
			n++;
		}
		if (n < length || !is_digit(bytes[i + n * 2])) {
			continue;
		}
		String version;
		for (; version.length() < 24 && bytes[i + n * 2] > ' ' && bytes[i + n * 2 + 1] == 0; n++) {
			version += char32_t(bytes[i + n * 2]);
		}
		return version;
	}
	return String();
}

static int _version_number(const String &p_version) {
	const PackedStringArray parts = p_version.get_slice("-", 0).split(".");
	return parts.size() < 3 ? 0 : parts[0].to_int() * 1000000 + parts[1].to_int() * 1000 + parts[2].to_int();
}

// Game paths in a property or in a script (without its comments).
static void _app_paths(const String &p_text, PackedStringArray &r_paths) {
	if (p_text.findn("app:/") < 0) {
		return;
	}
	for (const String &raw : p_text.split("\n")) {
		const String line = raw.get_slice("//", 0);
		for (int at = line.findn("app:/"); at >= 0; at = line.findn("app:/", at + 5)) {
			const String path = line.substr(at).get_slice("\"", 0).strip_edges();
			if (!path.get_extension().is_empty() && !r_paths.has(path)) {
				r_paths.push_back(path);
			}
		}
	}
}

struct Use {
	String chain; // who names the file
	String path;
};

// What a mission uses, read from its saved scene without building it.
struct SavedMission {
	bool loaded = false;
	bool languages = false;
	String map_family;
	String weather;
	String description;
	String picture;
	String text; // every text of the scene, to look for names in it
	Vector<Use> uses;
};

static SavedMission _read_mission(const EDF6BundleProject::MissionRef &p_ref) {
	SavedMission out;
	const Ref<PackedScene> packed = ResourceLoader::load(p_ref.scene_path, "PackedScene", ResourceLoader::CACHE_MODE_IGNORE);
	if (packed.is_null()) {
		return out;
	}
	out.loaded = true;
	out.weather = ClassDB::class_get_default_property_value("EDF6MissionProject3D", "weather");
	out.map_family = ClassDB::class_get_default_property_value("EDF6MissionProject3D", "map_family");
	const Ref<SceneState> state = packed->get_state();
	Vector<Pair<String, Pair<String, String>>> texts; // node, property, value
	bool expert = false;
	for (int n = 0; n < state->get_node_count(); n++) {
		const bool project = state->get_node_type(n) == SNAME("EDF6MissionProject3D");
		bool unit = state->get_node_type(n) == SNAME("EDF6MissionEntity3D");
		for (int p = 0; p < state->get_node_property_count(n); p++) {
			const Variant raw = state->get_node_property_value(n, p);
			const String property = state->get_node_property_name(n, p);
			if (raw.get_type() != Variant::STRING) {
				continue;
			}
			const String value = raw;
			unit = unit && property != "resource_path";
			if (project && property == "weather") {
				out.weather = value;
			} else if (project && property == "map_family") {
				out.map_family = value;
			} else if (project && property == "display_description") {
				out.description = value;
			}
			if (value.strip_edges().is_empty()) {
				continue;
			}
			texts.push_back({ state->get_node_name(n), { property, value } });
			expert = expert || (property == "source_mode" && value == "expert_source");
			if (property == "thumbnail_source_path") {
				out.picture = value;
			}
			for (const char *locale : { "_ja", "_kr", "_cn", "_sc" }) {
				out.languages = out.languages || property == "title" + String(locale) || property == "description" + String(locale);
			}
		}
		if (unit) { // a scene does not store values that are the default
			texts.push_back({ state->get_node_name(n), { "resource_path", ClassDB::class_get_default_property_value("EDF6MissionEntity3D", "resource_path") } });
		}
	}
	PackedStringArray all;
	for (const Pair<String, Pair<String, String>> &text : texts) {
		all.push_back(text.second.second);
		// An expert mission plays its script text, every other one its objects.
		if ((text.second.first == "expert_ac_text") != expert) {
			continue;
		}
		PackedStringArray paths;
		_app_paths(text.second.second, paths);
		for (const String &path : paths) {
			out.uses.push_back({ expert ? String("MISSION.AC") : text.first, path });
		}
	}
	out.text = String("\n").join(all).to_lower();
	return out;
}

Dictionary EDF6ProjectTools::check_bundle() const {
	Dictionary out;
	PackedStringArray lines, conflicts, missing;
	const Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded) {
		out["error"] = "Open a Bundle first.";
		return out;
	}
	const EDF6BundleProject::Project &project = plugin->bundle_project;

	Vector<Use> uses;
	PackedStringArray needs_110, needs_121;
	for (const EDF6BundleProject::LogicalPack &pack : project.packs) {
		if (!pack.description.strip_edges().is_empty()) {
			needs_110.push_back(pack.id + ": game mode description");
		}
		if (!pack.mode_limits.is_empty()) {
			needs_121.push_back(pack.id + ": weapon, armor or enemy limits");
		}
		for (const EDF6BundleProject::MissionRef &ref : pack.missions) {
			if (!ref.enabled) {
				continue;
			}
			const String mission = pack.id + " > " + ref.id;
			const SavedMission saved = _read_mission(ref);
			if (!saved.loaded) {
				missing.push_back(mission + " > " + ref.scene_path);
				continue;
			}
			for (const Use &use : saved.uses) {
				uses.push_back({ mission + " > " + use.chain, use.path });
			}
			if (!saved.picture.is_empty()) {
				needs_110.push_back(mission + ": own picture");
				if (!FileAccess::exists(saved.picture)) {
					missing.push_back(mission + " > mission picture > " + saved.picture);
				}
			}
			if (saved.languages) {
				needs_110.push_back(mission + ": title or description per language");
			}
		}
	}

	const String required = !needs_121.is_empty() ? "1.2.1" : !needs_110.is_empty() ? "1.1.0" : "1.0.0";
	out["required"] = required;
	lines.push_back("#Mod Platform");
	lines.push_back("This Bundle needs Mod Platform " + required + " or newer.");
	for (const String &reason : needs_121) {
		lines.push_back("    1.2.1  " + reason);
	}
	for (const String &reason : needs_110) {
		lines.push_back("    1.1.0  " + reason);
	}
	const String mods = plugin->selected_game_dir.is_empty() ? String() : plugin->selected_game_dir.path_join("Mods");
	const String core = mods.path_join(".edf6ml/EDF6MLCore.dll");
	const bool present = !mods.is_empty() && FileAccess::exists(core);
	const String installed = present ? _platform_version(core) : String();
	const bool too_old = !installed.is_empty() && _version_number(installed) < _version_number(required);
	out["installed"] = installed;
	out["too_old"] = too_old;
	if (!present) {
		lines.push_back("Mod Platform was not found in the game folder.");
	} else if (installed.is_empty()) {
		lines.push_back("The version of Mod Platform in the game folder could not be read.");
	} else {
		lines.push_back(too_old ? "!The game folder has " + installed + ". It is too old for this Bundle." : "The game folder has " + installed + ".");
	}

	HashMap<String, String> own;
	HashSet<String> known; // of the game, and declared as files the player installs
	const bool indexed = _game_files(known);
	for (const EDF6BundleProject::AssetRef &asset : project.assets) {
		if (asset.distribution == EDF6BundleProject::ASSET_GLOBAL_DEPENDENCY) {
			known.insert(_key(asset.runtime_path));
			continue;
		}
		_asset_files(asset, own);
		const String source = ProjectSettings::get_singleton()->globalize_path(asset.source_path);
		if (asset.required && !FileAccess::exists(source) && !DirAccess::dir_exists_absolute(source)) {
			missing.push_back((asset.pack_id.is_empty() ? project.id : asset.pack_id) + " > " + asset.runtime_path + " > " + source);
		}
	}
	if (indexed) {
		HashMap<String, PackedStringArray> nested; // files a unit of this Bundle needs and nobody has
		HashSet<String> reported;
		for (const Use &use : uses) {
			const String key = _key(use.path);
			if (!own.has(key)) {
				if (!known.has(key) && !FileAccess::exists(mods.path_join(key)) && !reported.has(use.chain + key)) {
					reported.insert(use.chain + key);
					missing.push_back(use.chain + " > " + use.path);
				}
				continue;
			}
			if (key.get_extension() != "sgo") {
				continue;
			}
			if (!nested.has(key)) {
				PackedStringArray lost;
				const Array found = EDF6BundleProject::inspect_native_dependencies(project, known, use.path).get("missing", Array());
				for (int i = 0; i < found.size(); i++) {
					lost.push_back(found[i].get_type() == Variant::DICTIONARY ? String(Dictionary(found[i]).get("path", String())) : String(found[i]));
				}
				nested[key] = lost;
			}
			for (const String &lost : nested[key]) {
				if (!own.has(_key(lost)) && !reported.has(use.chain + key + lost) && !FileAccess::exists(mods.path_join(_key(lost)))) {
					reported.insert(use.chain + key + lost);
					missing.push_back(use.chain + " > " + use.path + " > " + lost);
				}
			}
		}
	}
	lines.push_back("#Missing files");
	if (!indexed) {
		lines.push_back("Files of the game were not checked: choose the game folder and refresh the asset index first.");
	}
	for (const String &line : missing) {
		lines.push_back("!" + line);
	}
	if (missing.is_empty() && indexed) {
		lines.push_back("None.");
	}

	lines.push_back("#Same file name, other content");
	if (mods.is_empty()) {
		lines.push_back("Not checked: choose the game folder first.");
	} else {
		const String bundles = mods.path_join("MissionBundles");
		for (const String &dir : DirAccess::get_directories_at(bundles)) {
			const String root = bundles.path_join(dir);
			const String manifest_path = root.path_join("bundle.json");
			const Variant parsed = FileAccess::exists(manifest_path) ? JSON::parse_string(FileAccess::get_file_as_string(manifest_path)) : Variant();
			const Dictionary manifest = parsed.get_type() == Variant::DICTIONARY ? Dictionary(parsed) : Dictionary();
			if (manifest.is_empty() || String(manifest.get("id", String())) == project.id) {
				continue; // an installed copy of this very Bundle
			}
			HashMap<String, String> theirs;
			_tree_files(root.path_join("override"), String(), theirs);
			_tree_files(root.path_join("shared"), String(), theirs);
			for (const String &pack : DirAccess::get_directories_at(root)) {
				_tree_files(root.path_join(pack).path_join("override"), String(), theirs);
			}
			for (const KeyValue<String, String> &E : own) {
				const String *other = theirs.getptr(E.key);
				if (other && FileAccess::exists(E.value) && !_same_file(E.value, *other)) {
					conflicts.push_back(String(manifest.get("name", dir)) + "  |  " + E.key);
				}
			}
		}
		for (const KeyValue<String, String> &E : own) {
			const String loose = mods.path_join(E.key);
			if (FileAccess::exists(E.value) && FileAccess::exists(loose) && !_same_file(E.value, loose)) {
				conflicts.push_back("Mods folder  |  " + E.key);
			}
		}
		lines.append_array(conflicts);
		lines.push_back(conflicts.is_empty() ? "None." : "Give your file another name if it should not stand for the other one.");
	}
	const Array plugins = plugin_rows();
	PackedStringArray loose_dlls;
	for (const KeyValue<String, String> &E : own) {
		if (E.key.get_extension() == "dll" || E.key.get_extension() == "asi") {
			loose_dlls.push_back(E.key);
		}
	}
	if (!plugins.is_empty() || !loose_dlls.is_empty()) {
		lines.push_back("#Plugins");
		for (int i = 0; i < plugins.size(); i++) {
			const Dictionary row = plugins[i];
			const String problem = row["problem"], warning = row["warning"];
			lines.push_back(!problem.is_empty() ? "!" + problem : (warning.is_empty() ? String(row["name"]) : "!" + String(row["name"]) + ": " + warning));
		}
		for (const String &dll : loose_dlls) {
			lines.push_back("!" + dll + " is an ordinary file of the Bundle, so the game does not run it. Add it in EDF6 > Plugins of the Bundle.");
		}
	}
	out["lines"] = lines;
	out["conflicts"] = conflicts;
	out["missing"] = missing;
	return out;
}

void EDF6ProjectTools::_show_check() {
	Dictionary result;
	{
		EDF6Progress::Scope progress("Check Bundle");
		EDF6Progress::phase("Reading missions and files", 0.1f, 0.9f);
		result = check_bundle();
	}
	if (result.has("error")) {
		Plugin::active->_set_status(result["error"]);
		return;
	}
	VBoxContainer *column = nullptr;
	AcceptDialog *dialog = _window<AcceptDialog>("Check Bundle", &column);
	dialog->set_ok_button_text("Close");
	ItemList *list = memnew(ItemList);
	list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	column->add_child(list);
	const PackedStringArray lines = result["lines"];
	for (const String &line : lines) {
		const bool title = line.begins_with("#"), problem = line.begins_with("!");
		const String text = title || problem ? line.substr(1) : line;
		const int row = list->add_item(text, Ref<Texture2D>(), !title);
		list->set_item_tooltip(row, text);
		if (title) {
			list->set_item_custom_fg_color(row, Color(0.39, 0.81, 0.99));
		} else if (problem) {
			list->set_item_custom_fg_color(row, Color(1.0, 0.55, 0.45));
		}
	}
	_open(dialog, Size2i(900, 560));
}

// ---------------------------------------------------------------- files of the Bundle

// Lower case and without zero bytes, so that one search finds a name in plain text and in UTF-16.
static std::string _squeezed(const Vector<uint8_t> &p_bytes) {
	std::string out;
	out.reserve(p_bytes.size());
	for (int64_t i = 0; i < p_bytes.size(); i++) {
		const uint8_t c = p_bytes[i];
		if (c) {
			out.push_back(char(c >= 'A' && c <= 'Z' ? c + 32 : c));
		}
	}
	return out;
}

static bool _contains(const std::string &p_text, const String &p_name) {
	return p_text.find(p_name.to_lower().utf8().get_data()) != std::string::npos;
}

struct FileWalk {
	HashMap<String, String> own;
	HashSet<String> game;
	bool indexed = false;
	String mods;
	HashSet<String> opened; // each file is shown with its contents once
	Vector<String> chain;
	Array rows;

	static constexpr int MAX_ROWS = 5000;

	void add(int p_depth, const String &p_text, const String &p_path, const String &p_state) {
		Dictionary row;
		row["depth"] = p_depth;
		row["text"] = p_text;
		row["path"] = p_path;
		row["state"] = p_state;
		rows.push_back(row);
	}

	// Files a file of the Bundle names. False when its contents cannot be read.
	bool children(const String &p_key, PackedStringArray &r_children) const {
		const String file = own[p_key], ext = p_key.get_extension();
		if (ext == "sgo") {
			const Vector<uint8_t> bytes = FileAccess::get_file_as_bytes(file);
			const EDF6NativePackagePolicy::ReferenceScan scan = EDF6NativePackagePolicy::inspect_sgo(bytes.ptr(), bytes.size());
			for (const std::string &path : scan.paths) {
				r_children.push_back(_key(String::utf8(path.c_str())));
			}
			return scan.complete;
		}
		if (ext == "mac") {
			const std::string text = _squeezed(FileAccess::get_file_as_bytes(file));
			for (const KeyValue<String, String> &E : own) {
				if (E.key != p_key && E.key.begins_with("map/") && _contains(text, E.key.get_file())) {
					r_children.push_back(E.key);
				}
			}
			r_children.sort();
			return true;
		}
		return false;
	}

	void visit(int p_depth, const String &p_path, const String &p_prefix = String()) {
		const String key = _key(p_path);
		const String text = p_prefix + key;
		if (rows.size() >= MAX_ROWS) {
			return;
		}
		if (!own.has(key)) {
			if (game.has(key)) {
				add(p_depth, text, key, "game");
			} else if (!mods.is_empty() && FileAccess::exists(mods.path_join(key))) {
				add(p_depth, text, key, "mods");
			} else {
				add(p_depth, text, key, indexed ? "missing" : "unknown");
			}
			return;
		}
		if (!FileAccess::exists(own[key])) {
			add(p_depth, text, key, "missing");
			return;
		}
		if (chain.has(key)) {
			add(p_depth, text, key, "cycle");
			return;
		}
		if (opened.has(key)) {
			add(p_depth, text, key, "again");
			return;
		}
		opened.insert(key);
		PackedStringArray found;
		const bool read = children(key, found);
		add(p_depth, text, key, read ? "bundle" : key.get_extension() == "sgo" ? "partly" : "closed");
		chain.push_back(key);
		for (const String &child : found) {
			visit(p_depth + 1, child);
		}
		chain.remove_at(chain.size() - 1);
	}
};

Array EDF6ProjectTools::dependency_rows() const {
	FileWalk walk;
	const Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded) {
		return walk.rows;
	}
	walk.indexed = _game_files(walk.game);
	walk.mods = plugin->selected_game_dir.is_empty() ? String() : plugin->selected_game_dir.path_join("Mods");
	for (const EDF6BundleProject::AssetRef &asset : plugin->bundle_project.assets) {
		if (asset.distribution == EDF6BundleProject::ASSET_GLOBAL_DEPENDENCY) {
			walk.game.insert(_key(asset.runtime_path));
		} else {
			_asset_files(asset, walk.own);
		}
	}
	for (const EDF6BundleProject::LogicalPack &pack : plugin->bundle_project.packs) {
		for (const EDF6BundleProject::MissionRef &ref : pack.missions) {
			const SavedMission saved = _read_mission(ref);
			walk.add(0, pack.id + "  >  " + ref.id + "  " + ref.title, ref.scene_path, saved.loaded ? "mission" : "missing");
			if (!saved.map_family.is_empty()) {
				walk.visit(1, "map/" + saved.map_family + ".mac", "Map  |  ");
			}
			HashSet<String> listed;
			for (const Use &use : saved.uses) {
				if (!listed.has(use.chain + _key(use.path))) {
					listed.insert(use.chain + _key(use.path));
					walk.visit(1, use.path, use.chain + "  |  ");
				}
			}
		}
	}
	return walk.rows;
}

Array EDF6ProjectTools::unused_rows() const {
	Array out;
	const Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded) {
		return out;
	}
	HashSet<String> game;
	if (!_game_files(game)) {
		// Without the index a replaced game file would look like one that nothing uses.
		Dictionary row;
		row["error"] = "Choose the game folder and refresh the asset index first.";
		out.push_back(row);
		return out;
	}
	struct Group { // the files of one registered map, or one entry
		PackedStringArray ids;
		String pack;
		String family;
		HashMap<String, String> files;
		bool used = false;
	};
	HashMap<String, Group> groups;
	for (const EDF6BundleProject::AssetRef &asset : plugin->bundle_project.assets) {
		if (asset.distribution == EDF6BundleProject::ASSET_GLOBAL_DEPENDENCY) {
			continue; // a note about a file the player installs
		}
		Group &group = groups[asset.pack_id + "|" + (asset.id.begins_with("mapws_") ? asset.id.substr(0, asset.id.rfind("_")) : asset.id)];
		group.ids.push_back(asset.id);
		group.pack = asset.pack_id;
		_asset_files(asset, group.files);
		const String key = _key(asset.runtime_path);
		if (key.begins_with("map/") && key.get_extension() == "mac") {
			group.family = key.get_file().get_basename();
		}
	}
	std::string named; // by missions and by files that are used
	HashSet<String> wanted;
	for (const EDF6BundleProject::LogicalPack &pack : plugin->bundle_project.packs) {
		for (const EDF6BundleProject::MissionRef &ref : pack.missions) {
			const SavedMission saved = _read_mission(ref);
			if (!saved.loaded) {
				Dictionary row;
				row["error"] = "The mission " + ref.id + " cannot be read, so nobody can tell what it uses: " + ref.scene_path;
				out.clear();
				out.push_back(row);
				return out;
			}
			named += saved.text.utf8().get_data();
			named += '\n';
			wanted.insert(pack.id + "|" + saved.map_family.to_lower());
			wanted.insert("|" + saved.map_family.to_lower());
		}
	}
	bool again = true;
	while (again) {
		again = false;
		std::string more;
		for (KeyValue<String, Group> &E : groups) {
			Group &group = E.value;
			if (group.used) {
				continue;
			}
			bool used = !group.family.is_empty() && wanted.has(group.pack + "|" + group.family);
			for (const KeyValue<String, String> &F : group.files) {
				const String stem = F.key.get_file().get_basename();
				// A map is used by a mission that plays on it; its parts have names that other maps share.
				const bool by_name = group.family.is_empty() || stem == group.family;
				used = used || game.has(F.key) || (by_name && (stem.length() < 5 || _contains(named, stem)));
				for (int i = 0; by_name && !used && i < stem.length(); i++) {
					used = stem[i] > 127; // written in other ways in other files
				}
			}
			if (used) {
				group.used = again = true;
				for (const KeyValue<String, String> &F : group.files) {
					more += _squeezed(FileAccess::get_file_as_bytes(F.value));
					more += '\n';
				}
			}
		}
		named = more; // older text has been compared with every group already
	}
	for (const KeyValue<String, Group> &E : groups) {
		if (E.value.used) {
			continue;
		}
		Dictionary row;
		PackedStringArray files;
		int64_t bytes = 0;
		for (const KeyValue<String, String> &F : E.value.files) {
			files.push_back(F.key);
			bytes += FileAccess::exists(F.value) ? int64_t(FileAccess::get_size(F.value)) : 0;
		}
		files.sort();
		row["ids"] = E.value.ids;
		row["name"] = (E.value.pack.is_empty() ? String() : E.value.pack + "  |  ") + (E.value.family.is_empty() ? (files.is_empty() ? E.value.ids[0] : files[0]) : "Map " + E.value.family.to_upper());
		row["files"] = files;
		row["bytes"] = bytes;
		out.push_back(row);
	}
	return out;
}

String EDF6ProjectTools::remove_assets(const PackedStringArray &p_ids) {
	Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded || p_ids.is_empty()) {
		return "Nothing was chosen.";
	}
	const String before = EDF6BundleProject::to_json(plugin->bundle_project);
	EDF6BundleProject::Project candidate = plugin->bundle_project;
	for (int i = candidate.assets.size() - 1; i >= 0; i--) {
		if (p_ids.has(candidate.assets[i].id)) {
			candidate.assets.remove_at(i);
		}
	}
	const auto previous = plugin->bundle_map_workspaces;
	// Only the last MAC for a selected family retires its authoring entry.
	// Shared textures and other packs' overrides must not unregister a map.
	HashSet<String> removed_maps;
	for (const auto &asset : plugin->bundle_project.assets) {
		const String key = _key(asset.runtime_path);
		if (p_ids.has(asset.id) && key.begins_with("map/") && key.get_extension() == "mac") {
			removed_maps.insert(key);
		}
	}
	for (const auto &asset : candidate.assets) {
		removed_maps.erase(_key(asset.runtime_path));
	}
	for (int i = previous.size() - 1; i >= 0; --i) {
		if (removed_maps.has("map/" + previous[i].map_family.to_lower() + ".mac")) {
			plugin->bundle_map_workspaces.remove_at(i);
		}
	}
	const bool changed = previous.size() != plugin->bundle_map_workspaces.size();
	const String path = plugin->_bundle_map_registry_path();
	const bool existed = changed && FileAccess::exists(path);
	const String registry = existed ? FileAccess::get_file_as_string(path) : String();
	String error;
	if (changed && (!existed || registry.is_empty())) {
		plugin->bundle_map_workspaces = previous;
		return "Cannot read the Bundle map registry. Reopen the Bundle before removing maps.";
	}
	if (!plugin->_bundle_validate_custom_map_coverage(error, String(), &candidate) || !EDF6BundleProject::save(plugin->selected_bundle_project_path, candidate, error)) {
		plugin->bundle_map_workspaces = previous;
		return error;
	}
	if (changed && !plugin->_bundle_map_registry_save(error)) {
		plugin->bundle_map_workspaces = previous;
		String rollback_error;
		if (!EDF6BundleProject::save(plugin->selected_bundle_project_path, plugin->bundle_project, rollback_error)) {
			error += " Bundle rollback failed. Reopen the Bundle: " + rollback_error;
		}
		return error;
	}
	plugin->bundle_project = candidate;
	plugin->_bundle_refresh_tree();
	if (changed) {
		plugin->_bundle_map_registry_refresh_ui();
		plugin->_register_bundle_snapshot_undo_with_registry("Remove Unused Bundle Files", before, registry, existed);
	} else {
		plugin->_register_bundle_snapshot_undo("Remove Unused Bundle Files", before);
	}
	plugin->_set_status("Taken out of the Bundle. The files are still on the disk; Undo puts them back.");
	return String();
}

void EDF6ProjectTools::_show_files() {
	if (!Plugin::active->bundle_project_loaded) {
		Plugin::active->_set_status("Open a Bundle first.");
		return;
	}
	Array rows;
	VBoxContainer *column = nullptr;
	AcceptDialog *dialog = _window<AcceptDialog>("Files of the Bundle", &column);
	dialog->set_ok_button_text("Close");
	TabContainer *tabs = memnew(TabContainer);
	tabs->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	column->add_child(tabs);

	VBoxContainer *used = memnew(VBoxContainer);
	used->set_name("What each mission uses");
	tabs->add_child(used);
	Tree *tree = memnew(Tree);
	tree->set_columns(2);
	tree->set_column_expand_ratio(0, 5);
	tree->set_column_expand_ratio(1, 2);
	tree->set_hide_root(true);
	tree->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	used->add_child(tree);
	used->add_child(_text("Read from the saved missions. Maps and unit files are followed; models, archives and textures are listed, their contents are not read."));

	VBoxContainer *unused = memnew(VBoxContainer);
	unused->set_name("Not used");
	tabs->add_child(unused);
	Label *text = _text(String());
	unused->add_child(text);
	Tree *list = memnew(Tree);
	list->set_columns(2);
	list->set_column_expand_ratio(0, 4);
	list->set_hide_root(true);
	list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	unused->add_child(list);
	Button *remove = memnew(Button);
	remove->set_text("Take checked out of the Bundle");
	remove->set_h_size_flags(Control::SIZE_SHRINK_BEGIN);
	remove->connect(SceneStringName(pressed), callable_mp(this, &EDF6ProjectTools::_unused_remove).bind(list, text));
	unused->add_child(remove);
	{
		EDF6Progress::Scope progress("Files of the Bundle");
		EDF6Progress::phase("Reading missions and files", 0.1f, 0.5f);
		rows = dependency_rows();
		EDF6Progress::phase("Looking for files that nothing uses", 0.5f, 0.9f);
		_unused_fill(list, text);
	}
	const HashMap<String, String> states = { { "mission", "" }, { "bundle", "in the Bundle" }, { "closed", "in the Bundle, not read inside" }, { "partly", "in the Bundle, partly read" }, { "game", "in the game" }, { "mods", "in the Mods folder" },
		{ "missing", "MISSING" }, { "unknown", "not checked, no asset index" }, { "again", "in the Bundle, shown above" }, { "cycle", "in the Bundle, a loop" } };
	Vector<TreeItem *> parents;
	parents.push_back(tree->create_item());
	for (int i = 0; i < rows.size(); i++) {
		const Dictionary row = rows[i];
		const int depth = row["depth"];
		const String state = row["state"];
		parents.resize(depth + 1);
		TreeItem *item = tree->create_item(parents[depth]);
		parents.push_back(item);
		item->set_text(0, row["text"]);
		item->set_tooltip_text(0, row["path"]);
		item->set_text(1, states.has(state) ? states[state] : state);
		if (state == "missing") {
			for (TreeItem *up = item; up; up = up->get_parent()) {
				up->set_custom_color(0, Color(1.0, 0.55, 0.45));
				up->set_collapsed(false);
			}
		} else if (state == "bundle") {
			item->set_collapsed(true);
		}
	}
	_open(dialog, Size2i(1000, 620));
}

void EDF6ProjectTools::_unused_fill(Tree *p_tree, Label *p_text) {
	p_tree->clear();
	TreeItem *root = p_tree->create_item();
	const Array rows = unused_rows();
	if (!rows.is_empty() && Dictionary(rows[0]).has("error")) {
		p_text->set_text(Dictionary(rows[0])["error"]);
		return;
	}
	for (int i = 0; i < rows.size(); i++) {
		const Dictionary row = rows[i];
		const PackedStringArray files = row["files"];
		TreeItem *item = p_tree->create_item(root);
		item->set_cell_mode(0, TreeItem::CELL_MODE_CHECK);
		item->set_editable(0, true);
		item->set_text(0, String(row["name"]) + (files.size() > 1 ? vformat("  (%d files)", files.size()) : String()));
		item->set_tooltip_text(0, String("\n").join(files));
		item->set_text(1, String::humanize_size(int64_t(row["bytes"])));
		item->set_metadata(0, row["ids"]);
	}
	p_text->set_text(rows.is_empty() ? String("Every file of the Bundle is used, or stands for a file of the game.")
									 : String("No mission of this Bundle leads to these files. If a file you made by hand needs one of them, leave it. Nothing is deleted from the disk, and Undo puts an entry back."));
}

void EDF6ProjectTools::_unused_remove(Tree *p_tree, Label *p_text) {
	PackedStringArray ids;
	for (TreeItem *item = p_tree->get_root() ? p_tree->get_root()->get_first_child() : nullptr; item; item = item->get_next()) {
		if (item->is_checked(0)) {
			ids.append_array(item->get_metadata(0));
		}
	}
	const String error = remove_assets(ids);
	if (error.is_empty()) {
		_unused_fill(p_tree, p_text);
	} else {
		p_text->set_text(error);
	}
}

// ---------------------------------------------------------------- plugins

Array EDF6ProjectTools::plugin_rows() const {
	Array out;
	const Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded) {
		return out;
	}
	const String mods = plugin->selected_game_dir.is_empty() ? String() : plugin->selected_game_dir.path_join("Mods");
	HashMap<String, String> others; // file name -> who brings it to the game already
	if (!mods.is_empty()) {
		for (const String &file : DirAccess::get_files_at(mods.path_join("Plugins"))) {
			others[file.to_lower()] = "Mods/Plugins";
		}
		const String bundles = mods.path_join("MissionBundles");
		for (const String &dir : DirAccess::get_directories_at(bundles)) {
			const String manifest = bundles.path_join(dir).path_join("bundle.json");
			const Variant parsed = FileAccess::exists(manifest) ? JSON::parse_string(FileAccess::get_file_as_string(manifest)) : Variant();
			const Dictionary data = parsed.get_type() == Variant::DICTIONARY ? Dictionary(parsed) : Dictionary();
			if (data.is_empty() || String(data.get("id", String())) == plugin->bundle_project.id || data.get("runtime_plugins", Variant()).get_type() != Variant::ARRAY) {
				continue;
			}
			const Array rows = data["runtime_plugins"];
			for (int i = 0; i < rows.size(); i++) {
				if (rows[i].get_type() == Variant::DICTIONARY) {
					others[String(Dictionary(rows[i]).get("path", String())).get_file().to_lower()] = "the installed Bundle " + String(data.get("name", dir));
				}
			}
		}
	}
	for (const String &source : plugin->bundle_project.plugins) {
		EDF6BundlePlugin::Info info;
		String problem, warning;
		EDF6BundlePlugin::inspect(source, info, problem);
		if (!info.debug_library.is_empty()) {
			warning = "a debug build. It needs " + info.debug_library + ", which players do not have, and their game would not start. Build it as Release.";
		} else if (const String *other = others.getptr(source.get_file().to_lower())) {
			warning = "also in " + *other + ". The game would run both.";
		}
		Dictionary row;
		row["name"] = source.get_file();
		row["path"] = source;
		row["bytes"] = info.size;
		row["needs"] = info.needs;
		row["problem"] = problem;
		row["warning"] = warning;
		out.push_back(row);
	}
	return out;
}

String EDF6ProjectTools::_save_plugins(const Vector<String> &p_plugins, const String &p_action) {
	Plugin *plugin = Plugin::active;
	const String before = EDF6BundleProject::to_json(plugin->bundle_project);
	EDF6BundleProject::Project candidate = plugin->bundle_project;
	candidate.plugins = p_plugins;
	String error;
	if (!EDF6BundleProject::save(plugin->selected_bundle_project_path, candidate, error)) {
		return error;
	}
	plugin->bundle_project = candidate;
	plugin->_bundle_refresh_tree();
	plugin->_register_bundle_snapshot_undo(p_action, before);
	return String();
}

String EDF6ProjectTools::add_plugins(const PackedStringArray &p_files) {
	const Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded || p_files.is_empty()) {
		return "Open a Bundle and choose a DLL first.";
	}
	Vector<String> plugins = plugin->bundle_project.plugins;
	for (const String &file : p_files) {
		const String path = ProjectSettings::get_singleton()->localize_path(file.replace("\\", "/").simplify_path());
		EDF6BundlePlugin::Info info;
		String error;
		if (!EDF6BundlePlugin::inspect(path, info, error)) {
			return error;
		}
		int at = 0;
		while (at < plugins.size() && plugins[at].get_file().to_lower() != path.get_file().to_lower()) {
			at++;
		}
		if (at == plugins.size()) {
			plugins.push_back(path);
		} else {
			plugins.write[at] = path;
		}
	}
	return _save_plugins(plugins, "Add Bundle Plugin");
}

String EDF6ProjectTools::remove_plugins(const PackedStringArray &p_names) {
	const Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded) {
		return "Open a Bundle first.";
	}
	Vector<String> plugins = plugin->bundle_project.plugins;
	for (int i = plugins.size() - 1; i >= 0; i--) {
		if (p_names.has(plugins[i].get_file())) {
			plugins.remove_at(i);
		}
	}
	if (plugins.size() == plugin->bundle_project.plugins.size()) {
		return "Nothing was chosen.";
	}
	return _save_plugins(plugins, "Take Out Bundle Plugin");
}

void EDF6ProjectTools::_show_plugins() {
	if (!Plugin::active->bundle_project_loaded) {
		Plugin::active->_set_status("Open a Bundle first.");
		return;
	}
	VBoxContainer *column = nullptr;
	AcceptDialog *dialog = _window<AcceptDialog>("Plugins of the Bundle", &column);
	dialog->set_ok_button_text("Close");
	column->add_child(_text("A plugin is program code. Mod Platform runs it every time the game starts with this Bundle installed, also in other missions, and the game does not start when a plugin is broken. README.txt of the published Bundle tells the player about it. Add only DLLs that you trust and may share."));
	Tree *tree = memnew(Tree);
	tree->set_columns(3);
	tree->set_column_titles_visible(true);
	tree->set_column_title(0, "Plugin");
	tree->set_column_title(1, "Size");
	tree->set_column_title(2, "State");
	tree->set_column_expand_ratio(0, 3);
	tree->set_column_expand_ratio(2, 5);
	tree->set_hide_root(true);
	tree->set_select_mode(Tree::SELECT_ROW);
	tree->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	column->add_child(tree);
	Label *text = _text(String());
	HBoxContainer *buttons = memnew(HBoxContainer);
	column->add_child(buttons);
	column->add_child(text);

	FileDialog *files = memnew(FileDialog);
	files->set_title("Choose a Plugin");
	files->set_access(FileDialog::ACCESS_FILESYSTEM);
	files->set_file_mode(FileDialog::FILE_MODE_OPEN_FILES);
	files->add_filter("*.dll", "Plugins of Mod Platform");
	dialog->add_child(files);
	files->connect("files_selected", callable_mp(this, &EDF6ProjectTools::_plugins_add).bind(tree, text));
	files->connect("file_selected", callable_mp(this, &EDF6ProjectTools::_plugins_add_one).bind(tree, text));

	Button *add = memnew(Button);
	add->set_text("Add DLL...");
	add->connect(SceneStringName(pressed), callable_mp(static_cast<Window *>(files), &Window::popup_centered_ratio).bind(0.6));
	buttons->add_child(add);
	Button *remove = memnew(Button);
	remove->set_text("Take out of the Bundle");
	remove->connect(SceneStringName(pressed), callable_mp(this, &EDF6ProjectTools::_plugins_remove).bind(tree, text));
	buttons->add_child(remove);
	_plugins_fill(tree, text, String());
	_open(dialog, Size2i(820, 460));
}

void EDF6ProjectTools::_plugins_fill(Tree *p_tree, Label *p_text, const String &p_message) {
	p_tree->clear();
	TreeItem *root = p_tree->create_item();
	const Array rows = plugin_rows();
	for (int i = 0; i < rows.size(); i++) {
		const Dictionary row = rows[i];
		const String problem = row["problem"], warning = row["warning"];
		const String state = !problem.is_empty() ? problem : (warning.is_empty() ? String("Ready") : "Warning: " + warning);
		TreeItem *item = p_tree->create_item(root);
		item->set_text(0, row["name"]);
		item->set_tooltip_text(0, String(row["path"]) + "\nNeeds: " + String(", ").join(PackedStringArray(row["needs"])));
		item->set_text(1, problem.is_empty() ? String::humanize_size(int64_t(row["bytes"])) : String());
		item->set_text(2, state);
		item->set_tooltip_text(2, state);
	}
	p_text->set_text(!p_message.is_empty() ? p_message : (rows.is_empty() ? String("This Bundle has no plugins.") : String("Publish the Bundle again after every new build of a DLL.")));
}

void EDF6ProjectTools::_plugins_add(const PackedStringArray &p_files, Tree *p_tree, Label *p_text) {
	_plugins_fill(p_tree, p_text, add_plugins(p_files));
}

void EDF6ProjectTools::_plugins_add_one(const String &p_file, Tree *p_tree, Label *p_text) {
	_plugins_fill(p_tree, p_text, add_plugins({ p_file }));
}

void EDF6ProjectTools::_plugins_remove(Tree *p_tree, Label *p_text) {
	const TreeItem *item = p_tree->get_selected();
	_plugins_fill(p_tree, p_text, remove_plugins(item ? PackedStringArray({ item->get_text(0) }) : PackedStringArray()));
}

// ---------------------------------------------------------------- campaign

static Ref<Texture2D> _picture(const String &p_path) {
	Vector<uint8_t> data;
	int width = 0, height = 0;
	String error;
	if (p_path.is_empty() || !EDF6MissionCompiler::read_thumbnail_dds(p_path, data, width, height, error)) {
		return Ref<Texture2D>();
	}
	const int size = Image::get_image_data_size(width, height, Image::FORMAT_DXT1);
	if (data.size() < 128 + size) {
		return Ref<Texture2D>();
	}
	Ref<Image> image = Image::create_from_data(width, height, false, Image::FORMAT_DXT1, data.slice(128, 128 + size));
	if (image.is_null() || image->decompress() != OK) {
		return Ref<Texture2D>();
	}
	image->resize(110 * EDSCALE, 55 * EDSCALE, Image::INTERPOLATE_LANCZOS);
	return ImageTexture::create_from_image(image);
}

Array EDF6ProjectTools::campaign_rows() const {
	Array out;
	const Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded) {
		return out;
	}
	for (int p = 0; p < plugin->bundle_project.packs.size(); p++) {
		const EDF6BundleProject::LogicalPack &pack = plugin->bundle_project.packs[p];
		Dictionary head;
		head["kind"] = "pack";
		head["pack"] = p;
		head["mission"] = -1;
		head["id"] = pack.id;
		head["title"] = pack.name;
		head["description"] = pack.description;
		head["problems"] = pack.missions.is_empty() ? String("No missions") : String();
		out.push_back(head);
		for (int m = 0; m < pack.missions.size(); m++) {
			const EDF6BundleProject::MissionRef &ref = pack.missions[m];
			const SavedMission saved = _read_mission(ref);
			PackedStringArray problems;
			if (!ref.enabled) {
				problems.push_back("Not published");
			}
			if (!saved.loaded) {
				problems.push_back("Scene is missing");
			} else {
				if (saved.picture.is_empty()) {
					problems.push_back("No picture");
				} else if (!FileAccess::exists(saved.picture)) {
					problems.push_back("Picture is missing");
				}
				if (saved.description.strip_edges().is_empty()) {
					problems.push_back("No description");
				}
			}
			Dictionary row;
			row["kind"] = "mission";
			row["pack"] = p;
			row["mission"] = m;
			row["id"] = ref.id;
			row["title"] = ref.title;
			row["scene"] = ref.scene_path;
			row["map"] = saved.map_family;
			row["weather"] = saved.weather;
			row["description"] = saved.description;
			row["picture"] = saved.picture;
			row["problems"] = String(", ").join(problems);
			out.push_back(row);
		}
	}
	return out;
}

void EDF6ProjectTools::_campaign_fill(Tree *p_tree, Label *p_text) {
	campaign_shown = EDF6BundleProject::to_json(Plugin::active->bundle_project);
	p_tree->clear();
	TreeItem *root = p_tree->create_item(), *pack = root;
	const Array rows = campaign_rows();
	int missions = 0;
	for (int i = 0; i < rows.size(); i++) {
		const Dictionary row = rows[i];
		const bool mission = row["kind"] == "mission";
		TreeItem *item = p_tree->create_item(mission ? pack : root);
		item->set_metadata(0, row);
		item->set_text(0, (mission ? itos(int(row["mission"]) + 1) + ".  " : String()) + String(row["title"]) + "  [" + String(row["id"]) + "]");
		item->set_text(2, String(row["description"]).replace("\n", " "));
		item->set_tooltip_text(2, row["description"]);
		item->set_text(3, row["problems"]);
		item->set_custom_color(3, Color(0.95, 0.75, 0.4));
		if (mission) {
			missions++;
			item->set_text(1, String(row["map"]) + "  " + String(row["weather"]));
			item->set_icon(0, _picture(row["picture"]));
		} else {
			pack = item;
			for (int c = 0; c < 4; c++) {
				item->set_custom_bg_color(c, Color(1, 1, 1, 0.05));
			}
		}
	}
	p_text->set_text(vformat("%d missions, as last saved. Drag a mission to change its place or its pack. Double-click opens it.", missions));
}

void EDF6ProjectTools::_campaign_tick(Tree *p_tree, Label *p_text) {
	// Undo and the Bundle page change the same Bundle. Not while the mouse holds a mission.
	if (Plugin::active && Plugin::active->bundle_project_loaded && !p_tree->get_viewport()->gui_is_dragging() &&
			!get_viewport()->gui_is_dragging() && campaign_shown != EDF6BundleProject::to_json(Plugin::active->bundle_project)) {
		_campaign_fill(p_tree, p_text);
	}
}

void EDF6ProjectTools::_campaign_open(Tree *p_tree, AcceptDialog *p_dialog) {
	String kind;
	int pack = -1, mission = -1;
	if (!_row(p_tree->get_selected(), kind, pack, mission) || kind != "mission") {
		return;
	}
	const String scene = Dictionary(p_tree->get_selected()->get_metadata(0))["scene"];
	p_dialog->hide();
	if (FileAccess::exists(scene)) {
		EditorInterface::get_singleton()->open_scene_from_path(scene);
	} else {
		Plugin::active->_set_status("The scene of this mission is missing: " + scene);
	}
}

void EDF6ProjectTools::_show_campaign() {
	if (!Plugin::active->bundle_project_loaded) {
		Plugin::active->_set_status("Open a Bundle first.");
		return;
	}
	VBoxContainer *column = nullptr;
	AcceptDialog *dialog = _window<AcceptDialog>("Campaign: " + Plugin::active->bundle_project.name, &column);
	dialog->set_exclusive(false); // Undo of the editor stays within reach
	dialog->set_ok_button_text("Close");
	Label *text = _text(String());
	column->add_child(text);
	Tree *tree = memnew(Tree);
	tree->set_columns(4);
	tree->set_column_titles_visible(true);
	const char *titles[] = { "Mission", "Map and weather", "Description", "To do" };
	const int ratios[] = { 5, 3, 4, 3 };
	for (int c = 0; c < 4; c++) {
		tree->set_column_title(c, titles[c]);
		tree->set_column_expand_ratio(c, ratios[c]);
		tree->set_column_clip_content(c, true);
	}
	tree->set_select_mode(Tree::SELECT_ROW);
	tree->set_hide_root(true);
	tree->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	tree->set_drag_forwarding(callable_mp(this, &EDF6ProjectTools::_drag).bind(tree), callable_mp(this, &EDF6ProjectTools::_can_drop).bind(tree), callable_mp(this, &EDF6ProjectTools::_drop).bind(tree));
	tree->connect(SNAME("item_activated"), callable_mp(this, &EDF6ProjectTools::_campaign_open).bind(tree, dialog));
	column->add_child(tree);
	_campaign_fill(tree, text);
	Timer *timer = memnew(Timer);
	timer->set_wait_time(0.3);
	timer->set_autostart(true);
	timer->connect(SNAME("timeout"), callable_mp(this, &EDF6ProjectTools::_campaign_tick).bind(tree, text));
	column->add_child(timer);
	_open(dialog, Size2i(1200, 640));
}

// ---------------------------------------------------------------- several builds

Array EDF6ProjectTools::build_batch(const PackedStringArray &p_items, const String &p_folder) {
	Array out;
	Plugin *plugin = Plugin::active;
	if (!plugin || !plugin->bundle_project_loaded || !plugin->_ensure_safe_product_output(p_folder, "Build Several")) {
		return out;
	}
	const EDF6BundleProject::Project &project = plugin->bundle_project;
	// Always a new folder, so no source and no older build can be overwritten.
	String parent;
	for (int i = 1; parent.is_empty() || DirAccess::dir_exists_absolute(parent) || FileAccess::exists(parent); i++) {
		parent = p_folder.path_join(vformat("EDF6_Builds_%s_%03d", project.id, i));
	}
	PackedStringArray unsaved;
	for (const Variant &scene : EditorInterface::get_singleton()->get_unsaved_scenes()) {
		unsaved.push_back(String(scene).simplify_path().to_lower());
	}
	for (int i = 0; i < p_items.size(); i++) {
		const String item = p_items[i], pack_id = item.get_slice("/", 0), mission_id = item.contains("/") ? item.get_slice("/", 1) : String();
		EDF6Progress::phase(vformat("%d of %d: %s", i + 1, p_items.size(), item), 0.05f + 0.9f * i / p_items.size(), 0.05f + 0.9f * (i + 1) / p_items.size());
		EDF6BundleProject::Project part = project;
		part.packs.clear();
		part.assets.clear();
		String error;
		for (EDF6BundleProject::LogicalPack pack : project.packs) {
			if (pack.id != pack_id) {
				continue;
			}
			for (int m = pack.missions.size() - 1; m >= 0; m--) {
				const EDF6BundleProject::MissionRef &ref = pack.missions[m];
				if (!mission_id.is_empty() && ref.id != mission_id) {
					pack.missions.remove_at(m);
				} else if (ref.enabled && unsaved.has(ref.scene_path.simplify_path().to_lower())) {
					error = "Save the mission " + ref.id + " first.";
				}
			}
			if (pack.missions.is_empty()) {
				error = "It has no such mission.";
			}
			part.packs.push_back(pack);
		}
		if (part.packs.is_empty()) {
			error = "The Bundle has no such pack.";
		}
		if (error.is_empty() && mission_id.is_empty()) { // a single mission is built without the files of its map
			for (const EDF6BundleProject::AssetRef &asset : project.assets) {
				if (asset.distribution != EDF6BundleProject::ASSET_PACK_OVERRIDE || asset.pack_id == pack_id) {
					part.assets.push_back(asset);
				}
			}
			plugin->_bundle_validate_custom_map_coverage(error, pack_id);
		}
		EDF6BundleProject::BuildSummary result;
		if (error.is_empty()) {
			const String target = parent.path_join(item.replace("/", "_"));
			if (DirAccess::make_dir_recursive_absolute(target) != OK) {
				error = "Could not create " + target;
			} else {
				result = EDF6BundleProject::build_to_directory(part, target);
				error = result.ok ? String() : (result.error.is_empty() ? String("The build failed.") : result.error);
			}
		}
		Dictionary row;
		row["item"] = item;
		row["ok"] = error.is_empty();
		row["text"] = error.is_empty() ? result.output_root : error;
		out.push_back(row);
	}
	return out;
}

void EDF6ProjectTools::_batch_build(const String &p_folder, Tree *p_tree, Label *p_text) {
	PackedStringArray items;
	HashMap<String, TreeItem *> shown;
	for (TreeItem *pack = p_tree->get_root()->get_first_child(); pack; pack = pack->get_next()) {
		for (TreeItem *item = pack; item; item = item == pack ? pack->get_first_child() : item->get_next()) {
			item->set_text(1, String());
			if (item->is_checked(0)) {
				items.push_back(item->get_metadata(0));
				shown[item->get_metadata(0)] = item;
			}
		}
	}
	if (items.is_empty()) {
		p_text->set_text("Check at least one pack or mission.");
		return;
	}
	Array rows;
	{
		EDF6Progress::Scope progress("Build Several");
		rows = build_batch(items, p_folder);
	}
	int failed = 0;
	for (int i = 0; i < rows.size(); i++) {
		const Dictionary row = rows[i];
		TreeItem *item = shown[row["item"]];
		const bool ok = row["ok"];
		failed += ok ? 0 : 1;
		item->set_text(1, (ok ? "OK  " : "FAILED  ") + String(row["text"]));
		item->set_tooltip_text(1, row["text"]);
		item->set_custom_color(1, ok ? Color(0.5, 0.9, 0.55) : Color(1.0, 0.55, 0.45));
	}
	p_text->set_text(rows.is_empty() ? String("Nothing was built: choose a folder outside the game.") : vformat("%d built, %d failed.", rows.size() - failed, failed));
}

void EDF6ProjectTools::_show_batch() {
	if (!Plugin::active->bundle_project_loaded) {
		Plugin::active->_set_status("Open a Bundle first.");
		return;
	}
	VBoxContainer *column = nullptr;
	AcceptDialog *dialog = _window<AcceptDialog>("Build several", &column);
	dialog->set_ok_button_text("Close");
	Label *text = _text("Check what to build. Each part gets its own folder and its own result; one that fails does not stop the others. A pack brings its maps, a single mission only its script files. To play, use Publish Bundle.");
	column->add_child(text);
	Tree *tree = memnew(Tree);
	tree->set_columns(2);
	tree->set_hide_root(true);
	tree->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	TreeItem *root = tree->create_item();
	for (const EDF6BundleProject::LogicalPack &pack : Plugin::active->bundle_project.packs) {
		TreeItem *head = tree->create_item(root);
		head->set_cell_mode(0, TreeItem::CELL_MODE_CHECK);
		head->set_editable(0, true);
		head->set_text(0, "Pack  " + pack.name + "  [" + pack.id + "]");
		head->set_metadata(0, pack.id);
		for (const EDF6BundleProject::MissionRef &ref : pack.missions) {
			TreeItem *item = tree->create_item(head);
			item->set_cell_mode(0, TreeItem::CELL_MODE_CHECK);
			item->set_editable(0, true);
			item->set_text(0, ref.title + "  [" + ref.id + "]");
			item->set_metadata(0, pack.id + "/" + ref.id);
		}
	}
	column->add_child(tree);
	FileDialog *folder = memnew(FileDialog);
	folder->set_access(FileDialog::ACCESS_FILESYSTEM);
	folder->set_file_mode(FileDialog::FILE_MODE_OPEN_DIR);
	folder->set_title("Folder for the builds");
	folder->connect(SNAME("dir_selected"), callable_mp(this, &EDF6ProjectTools::_batch_build).bind(tree, text));
	dialog->add_child(folder);
	Button *build = memnew(Button);
	build->set_text("Build checked...");
	build->set_h_size_flags(Control::SIZE_SHRINK_BEGIN);
	build->connect(SceneStringName(pressed), callable_mp(static_cast<Window *>(folder), &Window::popup_centered_ratio).bind(0.8));
	column->add_child(build);
	_open(dialog, Size2i(1000, 600));
}

// ---------------------------------------------------------------- templates

struct BuiltinTemplate {
	const char *id;
	const char *name;
	const char *text;
};

// The plugin's own presets. "Game:" ones repeat calls that missions of the game make.
static const BuiltinTemplate BUILTIN_TEMPLATES[] = {
	{ "enemy_wave", "Enemy wave", "An enemy group and the event that creates it." },
	{ "patrol_group", "Patrol", "An enemy group that walks a route." },
	{ "ally_squad", "Ally squad", "Allied soldiers and the event that creates them." },
	{ "area_trigger", "Area trigger", "An area and an event that starts when the player enters it." },
	{ "clear_condition", "Mission clear", "Ends the mission when the enemies are dead." },
	{ "presentation_skeleton", "Presentation beat", "An empty timed event for voices, music and messages." },
	{ "dlc2_startup", "Game: DLC2 start", "The start sequence of Mission Pack 2. Needs the player start point." },
	{ "nano_egg", "Game: nano egg", "Creates the nano egg of the DLC missions with its spider generators. Needs a point named NanoEgg01, or another one typed in the action." },
	{ "timeship_incoming", "Game: incoming time ship", "The time ship arrives, as in the DLC missions. Choose its point after inserting." },
	{ "anchor_incoming", "Game: incoming anchor", "An anchor falls and creates enemies. Choose its point and enemy after inserting." },
	{ "reinforcement_alert", "Game: reinforcement alert", "The alert the game plays before reinforcements." },
	{ "direct_clear_exit", "Game: direct clear exit", "Leaves the mission with the clear result, without the usual ending." },
};

static const char *TEMPLATE_SCHEMA = "edf6-mission-studio-compound-recipe-v1";

static String _templates_dir() {
	return EditorPaths::get_singleton()->get_config_dir().path_join("edf6_event_templates");
}

static Dictionary _read_template(const String &p_path) {
	const Variant parsed = FileAccess::exists(p_path) ? JSON::parse_string(FileAccess::get_file_as_string(p_path)) : Variant();
	const Dictionary data = parsed.get_type() == Variant::DICTIONARY ? Dictionary(parsed) : Dictionary();
	return String(data.get("schema", String())) == TEMPLATE_SCHEMA ? data : Dictionary();
}

// Names a property gives to its own object. An entity's route_id and area_id point to others.
static bool _is_own_id(const String &p_kind, const String &p_property) {
	const String kind = p_kind.to_lower();
	return p_property == "entity_id" || p_property == "event_id" || p_property == "rmpa_name" ||
			(p_property == "route_id" && kind.contains("route")) || (p_property == "area_id" && kind.contains("area"));
}

static void _template_ids(const Dictionary &p_node, HashSet<String> &r_own, PackedStringArray &r_used) {
	const String kind = p_node.get("kind", String());
	const Dictionary properties = p_node.get("properties", Dictionary());
	for (const KeyValue<Variant, Variant> &E : properties) {
		const String name = E.key;
		const Variant value = JSON::to_native(E.value, false);
		PackedStringArray ids;
		if (value.get_type() == Variant::STRING && !String(value).strip_edges().is_empty()) {
			ids.push_back(String(value).strip_edges());
		} else if (name == "next_event_ids" && value.get_type() == Variant::PACKED_STRING_ARRAY) {
			ids = value;
		}
		for (const String &id : ids) {
			if (_is_own_id(kind, name)) {
				r_own.insert(id.to_lower());
			} else if (name == "route_id" || name == "area_id" || name == "target_event_id" || name == "next_event_ids" ||
					(name.ends_with("_ref") && !name.contains("_result_") && !name.contains("_handle_"))) {
				r_used.push_back(id); // results and handles are script variables, not objects
			}
		}
	}
	const Array children = p_node.get("children", Array());
	for (int i = 0; i < children.size(); i++) {
		_template_ids(children[i], r_own, r_used);
	}
}

PackedStringArray EDF6ProjectTools::template_needs(const Dictionary &p_template) {
	HashSet<String> own;
	PackedStringArray used, needs;
	const Array roots = p_template.get("templates", Array());
	for (int i = 0; i < roots.size(); i++) {
		_template_ids(roots[i], own, used);
	}
	for (const String &id : used) {
		if (!own.has(id.to_lower()) && !needs.has(id)) {
			needs.push_back(id);
		}
	}
	return needs;
}

static void _mission_ids(Node *p_node, HashSet<String> &r_ids) {
	for (const char *name : { "entity_id", "event_id", "rmpa_name", "route_id", "area_id" }) {
		if (_is_own_id(p_node->get_class(), name)) {
			r_ids.insert(String(p_node->get(name)).strip_edges().to_lower());
		}
	}
	for (int i = 0; i < p_node->get_child_count(); i++) {
		_mission_ids(p_node->get_child(i), r_ids);
	}
}

void EDF6ProjectTools::_show_templates() {
	EDF6MissionProject3D *project = _mission();
	if (!project || project->get_source_mode() != "generated") {
		Plugin::active->_set_status("Event templates need an open mission that is built from its objects, not from script text.");
		return;
	}
	VBoxContainer *column = nullptr;
	AcceptDialog *dialog = _window<AcceptDialog>("Event templates", &column);
	dialog->set_ok_button_text("Insert");
	dialog->set_hide_on_ok(false);
	ItemList *list = memnew(ItemList);
	list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	column->add_child(list);
	Label *detail = _text("Select a template.");
	detail->set_custom_minimum_size(Size2(440, 70) * EDSCALE);
	column->add_child(detail);
	HBoxContainer *row = memnew(HBoxContainer);
	LineEdit *name = memnew(LineEdit);
	name->set_placeholder("Name");
	name->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	row->add_child(name);
	LineEdit *description = memnew(LineEdit);
	description->set_placeholder("Description");
	description->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	row->add_child(description);
	Button *save = memnew(Button);
	save->set_text("Save selection as template");
	save->set_tooltip_text("Saves the events, units, routes and areas selected in the mission. All your projects share the templates.");
	save->connect(SceneStringName(pressed), callable_mp(this, &EDF6ProjectTools::_template_save).bind(name, description, list, detail));
	row->add_child(save);
	column->add_child(row);
	Button *remove = dialog->add_button("Delete", true);
	remove->connect(SceneStringName(pressed), callable_mp(this, &EDF6ProjectTools::_template_delete).bind(list, detail));
	list->connect(SceneStringName(item_selected), callable_mp(this, &EDF6ProjectTools::_template_selected).bind(list, detail));
	dialog->connect(SceneStringName(confirmed), callable_mp(this, &EDF6ProjectTools::_template_insert).bind(list, dialog));
	_templates_fill(list);
	_open(dialog, Size2i(820, 560));
}

void EDF6ProjectTools::_templates_fill(ItemList *p_list) {
	p_list->clear();
	const PackedStringArray files = DirAccess::dir_exists_absolute(_templates_dir()) ? DirAccess::get_files_at(_templates_dir()) : PackedStringArray();
	for (const String &file : files) {
		if (file.get_extension() == "json") {
			p_list->set_item_metadata(p_list->add_item(file.get_basename()), _templates_dir().path_join(file));
		}
	}
	for (const BuiltinTemplate &builtin : BUILTIN_TEMPLATES) {
		p_list->set_item_metadata(p_list->add_item(builtin.name), "builtin:" + String(builtin.id));
	}
}

void EDF6ProjectTools::_template_selected(int p_row, ItemList *p_list, Label *p_detail) {
	const String what = p_list->get_item_metadata(p_row);
	for (const BuiltinTemplate &builtin : BUILTIN_TEMPLATES) {
		if (what == "builtin:" + String(builtin.id)) {
			p_detail->set_text(builtin.text);
			return;
		}
	}
	const Dictionary data = _read_template(what);
	if (data.is_empty()) {
		p_detail->set_text("This file is not an event template: " + what);
		return;
	}
	const PackedStringArray needs = template_needs(data);
	p_detail->set_text(String(data.get("description", String())) + "\n" + (needs.is_empty() ? String("Needs nothing else.") : "The mission must have: " + String(", ").join(needs)));
}

void EDF6ProjectTools::_template_insert(ItemList *p_list, AcceptDialog *p_dialog) {
	const PackedInt32Array selected = p_list->get_selected_items();
	EDF6MissionProject3D *project = _mission();
	if (selected.is_empty() || !project) {
		return;
	}
	const String what = p_list->get_item_metadata(selected[0]);
	p_dialog->hide();
	if (what.begins_with("builtin:")) {
		Plugin::active->_add_mission_preset(what.trim_prefix("builtin:"));
		return;
	}
	HashSet<String> here;
	_mission_ids(project, here);
	PackedStringArray absent;
	for (const String &id : template_needs(_read_template(what))) {
		if (!here.has(id.to_lower())) {
			absent.push_back(id);
		}
	}
	if (absent.is_empty()) {
		_template_insert_confirmed(what);
		return;
	}
	VBoxContainer *column = nullptr;
	ConfirmationDialog *ask = _window<ConfirmationDialog>("Insert template", &column);
	ask->set_ok_button_text("Insert anyway");
	column->add_child(_text("This mission has no: " + String(", ").join(absent) + ".\n\nThe inserted events point to these names. Add the objects or change the events before you build the mission."));
	ask->connect(SceneStringName(confirmed), callable_mp(this, &EDF6ProjectTools::_template_insert_confirmed).bind(what));
	_open(ask, Size2i(480, 200));
}

void EDF6ProjectTools::_template_insert_confirmed(const String &p_path) {
	Plugin::active->_mission_recipe_import_selected(p_path);
}

void EDF6ProjectTools::_template_save(LineEdit *p_name, LineEdit *p_description, ItemList *p_list, Label *p_detail) {
	const String name = p_name->get_text().strip_edges();
	if (name.is_empty() || !name.is_valid_filename() || name.begins_with(".")) {
		p_detail->set_text("Type a name that can be a file name.");
		return;
	}
	const String path = _templates_dir().path_join(name + ".json");
	if (FileAccess::exists(path)) {
		p_detail->set_text("There is already a template with this name.");
		return;
	}
	Array templates;
	if (!Plugin::active->_capture_safe_mission_selection(templates)) {
		p_detail->set_text("Select the events, units, routes or areas to save first, without the objects inside them.");
		return;
	}
	DirAccess::make_dir_recursive_absolute(_templates_dir());
	Plugin::active->mission_recipe_pending_templates = templates;
	Plugin::active->_mission_recipe_export_selected(path);
	Dictionary data = _read_template(path);
	if (data.is_empty()) {
		p_detail->set_text("The template was not saved. The status line says why.");
		return;
	}
	data["description"] = p_description->get_text().strip_edges();
	Ref<FileAccess> file = FileAccess::open(path, FileAccess::WRITE);
	if (file.is_valid()) {
		file->store_string(JSON::stringify(data, "  "));
	}
	p_name->clear();
	p_description->clear();
	_templates_fill(p_list);
	p_detail->set_text("Saved: " + name);
}

void EDF6ProjectTools::_template_delete(ItemList *p_list, Label *p_detail) {
	const PackedInt32Array selected = p_list->get_selected_items();
	const String what = selected.is_empty() ? String() : String(p_list->get_item_metadata(selected[0]));
	if (what.is_empty() || what.begins_with("builtin:")) {
		p_detail->set_text("Select one of your own templates to delete.");
		return;
	}
	if (OS::get_singleton()->move_to_trash(what) != OK) {
		p_detail->set_text("Could not delete " + what);
		return;
	}
	_templates_fill(p_list);
	p_detail->set_text("Moved to the Recycle Bin.");
}

// ---------------------------------------------------------------- weather

struct WeatherParameter {
	const char *name;
	double value;
	double low;
	double high;
	double step; // 1 = a whole number
};

struct WeatherEffect {
	const char *function;
	const char *label;
	WeatherParameter parameters[6];
};

// Order and meaning: the declarations in the game's ASCOMMON.H. EDF6 takes four numbers for fog where that file
// documents six, so the last three names are a deduction. The
// starting values are those of the game's own missions M073_5, M015 and M020_5.
static const WeatherEffect WEATHER_EFFECTS[] = {
	{ "SceneEffect_Rain", "Rain", { { "Strength", 0.45, 0, 1, 0.01 }, { "Wet ground reflection", 0.9, 0, 10, 0.01 }, { "Wet ground movement", 1, 0, 10, 0.01 }, { "Number of drops", 4000, 0, 100000, 1 }, { "Fall speed", 4, 0, 1000, 0.1 }, { "Drop opacity", 1, 0, 1, 0.01 } } },
	{ "SceneEffect_Snow", "Snow", { { "Snow on the ground", 0.51, 0, 1, 0.01 }, { "Steepest snowy slope", 0.8, -1, 1, 0.01 }, { "Number of flakes", 10000, 0, 100000, 1 }, { "Fall speed", 0.05, 0, 1000, 0.01 }, {}, {} } },
	{ "SceneEffect_FugitiveDust", "Dust", { { "Strength", 0.2, 0, 1, 0.01 }, { "Number of particles", 250, 0, 100000, 1 }, { "Wind speed", 0.3, 0, 1000, 0.1 }, { "Wind direction X", 0.2, -1, 1, 0.01 }, { "Wind direction Y", 0.1, -1, 1, 0.01 }, { "Wind direction Z", 0.2, -1, 1, 0.01 } } },
	{ "SceneEffect_Fog", "Fog", { { "Strength", 0.1, 0, 1, 0.01 }, { "Wind speed (unconfirmed)", 0.02, 0, 1000, 0.01 }, { "Wind direction X (unconfirmed)", 0.6, -1, 1, 0.01 }, { "Wind direction Z (unconfirmed)", -1, -1, 1, 0.01 }, {}, {} } },
};

// Direct story lines live in MISSION.AC. They never claim a global VOICETABLE key.
static void _story_ids(Node *p_node, HashSet<String> &r_ids) {
	if (auto *entity = Object::cast_to<EDF6MissionEntity3D>(p_node)) {
		r_ids.insert(entity->get_entity_id().strip_edges().to_lower());
	}
	if (auto *action = Object::cast_to<EDF6MissionAction>(p_node)) {
		r_ids.insert(action->get_statement_id().strip_edges().to_lower());
	}
	for (int i = 0; i < p_node->get_child_count(); i++) {
		_story_ids(p_node->get_child(i), r_ids);
	}
}

void EDF6ProjectTools::_show_subtitles() {
	auto *project = _mission();
	const List<Node *> selected = EditorInterface::get_singleton()->get_selection()->get_full_selected_node_list();
	Node *target = selected.size() == 1 ? selected.front()->get() : nullptr;
	auto *action = Object::cast_to<EDF6MissionAction>(target);
	auto *event = Object::cast_to<EDF6MissionEvent>(target);
	if (!project || project->get_source_mode() != "generated" || !target || !project->is_ancestor_of(target) ||
			(!event && (!action || action->get_action_type() != "story_message_add_text" || !action->get_story_window_direct()))) {
		Plugin::active->_set_status("Select an event to add a subtitle or a direct story line to edit in a generated mission.");
		return;
	}
	VBoxContainer *column = nullptr;
	auto *dialog = _window<ConfirmationDialog>(event ? "Story subtitles in " + event->get_event_id() : String("Edit story subtitle"), &column);
	dialog->set_ok_button_text(event ? "Add to event" : "Save line");
	dialog->set_hide_on_ok(false);
	dialog->set_meta("target_id", int64_t(target->get_instance_id()));
	if (event) {
		auto *style = memnew(OptionButton);
		style->add_item("New window on black");
		style->add_item("New window on white");
		HashSet<String> seen;
		for (int i = 0; i < event->get_child_count(); i++) {
			auto *create = Object::cast_to<EDF6MissionAction>(event->get_child(i));
			if (!create || create->get_action_type() != "story_message_create") {
				continue;
			}
			String id = create->get_story_window_result_ref();
			if (!id.is_empty() && !seen.has(id)) {
				seen.insert(id);
				style->add_item("Append to " + id);
				style->set_item_metadata(style->get_item_count() - 1, id);
				style->select(style->get_item_count() - 1);
			}
		}
		column->add_child(style);
		dialog->set_meta("style_choice", style);
	} else {
		column->add_child(_text("Window: " + action->get_story_window_handle_ref()));
	}
	column->add_child(_text("Subtitle text shown directly in the story window without a voice recording"));
	auto *body = memnew(TextEdit);
	body->set_line_wrapping_mode(TextEdit::LINE_WRAPPING_BOUNDARY);
	body->set_custom_minimum_size(Size2(460, 140) * EDSCALE);
	body->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	body->set_text(action ? action->get_story_window_text_key() : String());
	column->add_child(body);
	dialog->set_meta("body", body);
	column->add_child(_text("Line duration in seconds"));
	auto *duration = memnew(LineEdit);
	duration->set_text(action ? action->get_story_window_text_duration_expression() : String("3"));
	column->add_child(duration);
	dialog->set_meta("duration", duration);
	Label *issue = _text("");
	column->add_child(issue);
	dialog->set_meta("issue", issue);
	dialog->connect(SceneStringName(confirmed), callable_mp(this, &EDF6ProjectTools::_subtitle_apply).bind(dialog));
	_open(dialog, Size2i(560, 390));
	body->grab_focus();
}

void EDF6ProjectTools::_subtitle_apply(ConfirmationDialog *p_dialog) {
	Node *root = nullptr;
	auto *project = _mission(&root);
	Node *target = ObjectDB::get_instance<Node>(ObjectID(uint64_t(p_dialog->get_meta("target_id"))));
	auto *event = Object::cast_to<EDF6MissionEvent>(target);
	auto *action = Object::cast_to<EDF6MissionAction>(target);
	Label *issue = Object::cast_to<Label>(p_dialog->get_meta("issue"));
	if (!project || project->get_source_mode() != "generated" || !target || !project->is_ancestor_of(target) ||
			(!event && (!action || action->get_action_type() != "story_message_add_text" || !action->get_story_window_direct()))) {
		issue->set_text("The selected event or subtitle is no longer available.");
		return;
	}
	const String body = Object::cast_to<TextEdit>(p_dialog->get_meta("body"))->get_text();
	String seconds = Object::cast_to<LineEdit>(p_dialog->get_meta("duration"))->get_text().strip_edges().trim_suffix("f").replace(",", ".");
	if (body.strip_edges().is_empty()) {
		issue->set_text("Enter a subtitle first.");
		return;
	}
	if (!seconds.is_valid_float() || !Math::is_finite(seconds.to_float()) || seconds.to_float() < 0.01 || seconds.to_float() > 3600) {
		issue->set_text("Enter a duration between 0.01 and 3600 seconds.");
		return;
	}
	seconds = String::num(seconds.to_float(), 6);
	Dictionary before;
	Vector<Node *> parents, nodes;
	if (event) {
		OptionButton *style = Object::cast_to<OptionButton>(p_dialog->get_meta("style_choice"));
		HashSet<String> used;
		_story_ids(project, used);
		int n = 1;
		while (used.has("story_" + itos(n)) || used.has("line_" + itos(n)) || used.has("open_" + itos(n))) {
			n++;
		}
		String id = "story_" + itos(n);
		if (style->get_selected() >= 2) {
			id = style->get_selected_metadata();
		} else {
			Node *entities = project->get_node_or_null(NodePath("Entities"));
			auto *window = memnew(EDF6MissionEntity3D);
			window->set_entity_type("story_message_window");
			window->set_entity_id(id);
			window->set_name(id);
			parents.push_back(entities ? entities : project);
			nodes.push_back(window);
			auto *create = memnew(EDF6MissionAction);
			create->set_action_type("story_message_create");
			create->set_statement_id("open_" + itos(n));
			create->set_name("Open " + id);
			create->set_story_window_function(style->get_selected() == 0 ? "BlackOutMessage" : "WhiteOutMessage");
			create->set_story_window_result_ref(id);
			parents.push_back(event);
			nodes.push_back(create);
		}
		action = memnew(EDF6MissionAction);
		action->set_action_type("story_message_add_text");
		action->set_story_window_direct(true);
		action->set_statement_id("line_" + itos(n));
		action->set_name("Subtitle " + itos(n));
		action->set_story_window_handle_ref(id);
		parents.push_back(event);
		nodes.push_back(action);
	} else {
		before = Plugin::active->_capture_storage_state(action);
	}
	action->set_story_window_text_key(body);
	action->set_story_window_text_duration_expression(seconds);
	if (event) {
		for (int i = 0; i < nodes.size(); i++) {
			parents[i]->add_child(nodes[i], true);
			nodes[i]->set_owner(root);
		}
		Plugin::active->_register_added_nodes_undo("Add Story Subtitle", parents, nodes, root);
	} else {
		Plugin::active->_register_storage_undo("Edit Story Subtitle", action, before);
	}
	EditorInterface::get_singleton()->mark_scene_as_unsaved();
	Plugin::active->_mission_note_document_changed();
	Plugin::active->_refresh_mission_graph();
	Plugin::active->_set_status("Story subtitle saved to " + action->get_story_window_handle_ref() + ".");
	p_dialog->hide();
}

void EDF6ProjectTools::_show_weather() {
	EDF6MissionProject3D *project = _mission();
	if (!project || project->get_source_mode() != "generated") {
		Plugin::active->_set_status("Weather changes need an open mission that is built from its objects, not from script text.");
		return;
	}
	EDF6MissionAction *action = nullptr;
	const List<Node *> selected = EditorInterface::get_singleton()->get_selection()->get_full_selected_node_list();
	if (selected.size() == 1) {
		action = Object::cast_to<EDF6MissionAction>(selected.front()->get());
		if (action && action->get_action_type() != "scene_effect_weather") {
			action = nullptr;
		}
	}
	EDF6MissionEvent *event = action ? nullptr : Plugin::active->_selected_full_mission_event();
	if (!action && !event) {
		Plugin::active->_set_status("Select the event that should change the weather, or an existing weather action.");
		return;
	}
	weather_node = action ? action->get_instance_id() : event->get_instance_id();
	VBoxContainer *column = nullptr;
	ConfirmationDialog *dialog = _window<ConfirmationDialog>(action ? String("Change weather action") : "Weather change in " + event->get_event_id(), &column);
	dialog->set_ok_button_text(action ? "Change" : "Add to event");
	OptionButton *effect = memnew(OptionButton);
	for (const WeatherEffect &e : WEATHER_EFFECTS) {
		effect->add_item(e.label);
	}
	column->add_child(effect);
	GridContainer *grid = memnew(GridContainer);
	grid->set_columns(2);
	column->add_child(grid);
	for (int i = 0; i < 6; i++) {
		Label *label = memnew(Label);
		label->set_h_size_flags(Control::SIZE_EXPAND_FILL);
		grid->add_child(label);
		SpinBox *value = memnew(SpinBox);
		value->set_custom_minimum_size(Size2(160 * EDSCALE, 0));
		grid->add_child(value);
	}
	dialog->set_meta("effect", effect);
	dialog->set_meta("grid", grid);

	// The effect does not depend on the map; the weather the mission starts with does.
	HashSet<String> paths;
	Plugin::active->_indexed_game_paths(paths);
	Vector<String> files;
	for (const String &path : paths) {
		if (path.begins_with("map/")) {
			files.push_back(path.get_file());
		}
	}
	for (const EDF6BundleProject::AssetRef &asset : Plugin::active->bundle_project.assets) {
		files.push_back(asset.runtime_path.get_file());
	}
	const Vector<String> available = EDF6MapWeather::available(files, project->get_map_family());
	String note = "The effect works on every map. The map itself keeps the weather the mission starts with.";
	if (!available.is_empty()) {
		note += "\n" + project->get_map_family() + " can start with: " + String(", ").join(available) + ".";
		if (!available.has(project->get_weather().to_lower())) {
			note += " This mission starts with \"" + project->get_weather() + "\", which the map does not have: the game will crash.";
		}
	}
	column->add_child(_text(note));
	Button *examples = memnew(Button);
	examples->set_text("Show values used by the game's missions");
	column->add_child(examples);
	ItemList *list = memnew(ItemList);
	list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	column->add_child(list);
	examples->connect(SceneStringName(pressed), callable_mp(this, &EDF6ProjectTools::_weather_examples).bind(list));
	list->connect(SceneStringName(item_selected), callable_mp(this, &EDF6ProjectTools::_weather_example_chosen).bind(list, dialog));
	effect->connect(SceneStringName(item_selected), callable_mp(this, &EDF6ProjectTools::_weather_effect).bind(dialog));
	dialog->connect(SceneStringName(confirmed), callable_mp(this, &EDF6ProjectTools::_weather_apply).bind(dialog));

	int index = 0;
	for (int i = 0; action && i < int(std_size(WEATHER_EFFECTS)); i++) {
		if (action->get_weather_function() == WEATHER_EFFECTS[i].function) {
			index = i;
		}
	}
	effect->select(index);
	_weather_effect(index, dialog);
	for (int i = 0; action && i < EDF6MissionWeatherPolicy::arity(action->get_weather_function()); i++) {
		const String text = action->get(vformat("weather_arg%d_expression", i + 1));
		SpinBox *value = Object::cast_to<SpinBox>(grid->get_child(i * 2 + 1));
		if (text.trim_suffix("f").is_valid_float()) {
			value->set_value(text.trim_suffix("f").to_float());
		} else { // a script expression: shown and kept
			value->set_editable(false);
			value->set_tooltip_text(text);
			value->set_meta("expression", text);
		}
	}
	_open(dialog, Size2i(600, 600));
}

void EDF6ProjectTools::_weather_effect(int p_index, ConfirmationDialog *p_dialog) {
	GridContainer *grid = Object::cast_to<GridContainer>(p_dialog->get_meta("grid"));
	for (int i = 0; i < 6; i++) {
		const WeatherParameter &parameter = WEATHER_EFFECTS[p_index].parameters[i];
		Label *label = Object::cast_to<Label>(grid->get_child(i * 2));
		SpinBox *value = Object::cast_to<SpinBox>(grid->get_child(i * 2 + 1));
		label->set_visible(parameter.name != nullptr);
		value->set_visible(parameter.name != nullptr);
		if (value->has_meta("expression")) {
			value->remove_meta("expression");
		}
		value->set_editable(true);
		value->set_tooltip_text(String());
		if (!parameter.name) {
			continue;
		}
		label->set_text(parameter.name);
		value->set_allow_greater(true);
		value->set_allow_lesser(true);
		value->set_step(parameter.step == 1 ? 1 : 0.0001);
		value->set_custom_arrow_step(parameter.step);
		value->set_min(parameter.low);
		value->set_max(parameter.high);
		value->set_value(parameter.value);
	}
}

void EDF6ProjectTools::_weather_examples(ItemList *p_list) {
	p_list->clear();
	if (Plugin::active->catalog_archives.is_empty()) {
		p_list->add_item("Choose the game folder first.");
		return;
	}
	EDF6Progress::Scope progress("Reading the game's missions");
	EDF6Progress::phase("Looking for weather", 0.1f, 0.9f);
	HashSet<String> seen;
	for (const Plugin::CatalogArchive &archive : Plugin::active->catalog_archives) {
		for (int i = 0; i < archive.index.entries.size(); i++) {
			const String path = _key(archive.index.entries[i].virtual_path);
			if (!path.ends_with("/mission.ac")) {
				continue;
			}
			const EDF6CpkCore::ReadResult read = EDF6CpkCore::read_entry(archive.index, i);
			if (!read.valid) {
				continue;
			}
			for (const String &raw : _decode(read.data).split("\n")) {
				const String line = raw.get_slice("//", 0);
				for (const WeatherEffect &effect : WEATHER_EFFECTS) {
					const int at = line.find(String(effect.function) + "(");
					if (at < 0) {
						continue;
					}
					PackedStringArray numbers;
					for (const String &argument : line.substr(at).get_slice("(", 1).get_slice(")", 0).split(",")) {
						const String number = argument.strip_edges().trim_suffix("f");
						if (!number.is_valid_float()) {
							numbers.clear(); // computed in the script
							break;
						}
						numbers.push_back(number);
					}
					const String call = String(effect.label) + "  " + String(", ").join(numbers);
					if (numbers.size() != EDF6MissionWeatherPolicy::arity(String(effect.function)) || seen.has(call)) {
						continue;
					}
					seen.insert(call);
					const int row = p_list->add_item(path.get_base_dir().get_file().to_upper() + "  |  " + call);
					p_list->set_item_tooltip(row, path);
					Dictionary data;
					data["function"] = effect.function;
					data["numbers"] = numbers;
					p_list->set_item_metadata(row, data);
				}
			}
		}
	}
	if (p_list->get_item_count() == 0) {
		p_list->add_item("No weather with plain numbers was found.");
	}
}

void EDF6ProjectTools::_weather_example_chosen(int p_row, ItemList *p_list, ConfirmationDialog *p_dialog) {
	if (p_list->get_item_metadata(p_row).get_type() != Variant::DICTIONARY) {
		return;
	}
	const Dictionary data = p_list->get_item_metadata(p_row);
	const PackedStringArray numbers = data["numbers"];
	for (int e = 0; e < int(std_size(WEATHER_EFFECTS)); e++) {
		if (String(data["function"]) == WEATHER_EFFECTS[e].function) {
			Object::cast_to<OptionButton>(p_dialog->get_meta("effect"))->select(e);
			_weather_effect(e, p_dialog);
		}
	}
	GridContainer *grid = Object::cast_to<GridContainer>(p_dialog->get_meta("grid"));
	for (int i = 0; i < numbers.size(); i++) {
		Object::cast_to<SpinBox>(grid->get_child(i * 2 + 1))->set_value(numbers[i].to_float());
	}
}

void EDF6ProjectTools::_weather_apply(ConfirmationDialog *p_dialog) {
	Node *target = ObjectDB::get_instance<Node>(weather_node);
	Node *root = EditorInterface::get_singleton()->get_edited_scene_root();
	if (!target || !root || !root->is_ancestor_of(target)) {
		Plugin::active->_set_status("The event is no longer in the open mission. The weather was not changed.");
		return;
	}
	const WeatherEffect &effect = WEATHER_EFFECTS[Object::cast_to<OptionButton>(p_dialog->get_meta("effect"))->get_selected()];
	GridContainer *grid = Object::cast_to<GridContainer>(p_dialog->get_meta("grid"));
	EDF6MissionAction *action = Object::cast_to<EDF6MissionAction>(target);
	const bool added = !action;
	Dictionary before;
	if (added) {
		action = memnew(EDF6MissionAction);
		action->set_action_type("scene_effect_weather");
	} else {
		before = Plugin::active->_capture_storage_state(action);
	}
	action->set_weather_function(effect.function);
	for (int i = 0; i < 6 && effect.parameters[i].name; i++) {
		SpinBox *value = Object::cast_to<SpinBox>(grid->get_child(i * 2 + 1));
		String text;
		if (value->has_meta("expression")) {
			text = value->get_meta("expression");
		} else if (effect.parameters[i].step == 1) {
			text = itos(int64_t(value->get_value()));
		} else {
			text = String::num(value->get_value(), 4);
			text += text.contains(".") ? "f" : ".0f";
		}
		action->set(vformat("weather_arg%d_expression", i + 1), text);
	}
	if (added) {
		action->set_name(String("Weather - ") + effect.label);
		target->add_child(action, true);
		action->set_owner(root);
		Plugin::active->_register_added_node_undo("Add Weather Change", target, action, root);
	} else {
		Plugin::active->_register_storage_undo("Change Weather Action", action, before);
	}
	EditorInterface::get_singleton()->mark_scene_as_unsaved();
	Plugin::active->_mission_note_document_changed();
	Plugin::active->_refresh_mission_graph();
	Plugin::active->_set_status(String(effect.label) + (added ? " added to the event." : " changed."));
}

#endif // TOOLS_ENABLED
