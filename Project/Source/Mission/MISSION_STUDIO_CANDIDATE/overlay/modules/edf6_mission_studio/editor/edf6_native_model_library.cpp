#include "edf6_native_model_library.h"
#include "edf6_tool_log.h"

#ifdef TOOLS_ENABLED

#include "../field/edf6_field_sculpt_core.h"
#include "../core/edf6_native_map_preview.h"
#include "../map/edf6_map_authoring_nodes.h"
#include "core/config/project_settings.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/io/resource_loader.h"
#include "core/io/resource_saver.h"
#include "core/input/input_event.h"
#include "core/math/triangle_mesh.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "core/os/os.h"
#include "editor/editor_data.h"
#include "editor/editor_interface.h"
#include "editor/editor_node.h"
#include "editor/editor_undo_redo_manager.h"
#include "editor/scene/3d/node_3d_editor_plugin.h"
#include "edf6_folders.h"
#include "edf6_mission_semantic_gizmo_plugin.h"
#include "edf6_native_source_owned_scene_save.h"
#include "edf6_progress.h"
#include "scene/3d/camera_3d.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/resources/packed_scene.h"

EDF6NativeModelLibrary *EDF6NativeModelLibrary::singleton = nullptr;

static const char *FOREIGN_META = "edf6_foreign_model_v1";
static const char *MODELS_DIR = "res://native_maps/_models";

void EDF6NativeModelLibrary::_bind_methods() {
	ClassDB::bind_method(D_METHOD("list_models", "refresh"), &EDF6NativeModelLibrary::list_models, DEFVAL(false));
	ClassDB::bind_method(D_METHOD("place", "family", "index", "name"), &EDF6NativeModelLibrary::place);
	ClassDB::bind_method(D_METHOD("begin_place", "family", "index", "name"), &EDF6NativeModelLibrary::begin_place);
	ClassDB::bind_method(D_METHOD("replace_selected", "family", "index", "name"), &EDF6NativeModelLibrary::replace_selected);
	ClassDB::bind_method(D_METHOD("add_map_surroundings", "family"), &EDF6NativeModelLibrary::add_map_surroundings);
	ClassDB::bind_method(D_METHOD("get_last_error"), &EDF6NativeModelLibrary::get_last_error);
	ClassDB::bind_method(D_METHOD("attach", "parent", "object"), &EDF6NativeModelLibrary::attach);
	ClassDB::bind_method(D_METHOD("detach", "object"), &EDF6NativeModelLibrary::detach);
}

EDF6NativeModelLibrary::EDF6NativeModelLibrary() {
	singleton = this;
}

EDF6NativeModelLibrary::~EDF6NativeModelLibrary() {
	if (singleton == this) {
		singleton = nullptr;
	}
}

EDF6MapProject3D *EDF6NativeModelLibrary::edited_map() {
	EditorInterface *editor = EditorInterface::get_singleton();
	EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
	if (root && !root->get_native_source_bindings_path().is_empty()) {
		return root->get_child_count(false) == 3 ? root : nullptr;
	}
	if (root) {
		return root;
	}
	Node *scene = editor ? editor->get_edited_scene_root() : nullptr;
	const TypedArray<Node> maps = scene ? scene->find_children("*", "EDF6MapProject3D", true, true) : TypedArray<Node>();
	return maps.size() == 1 ? Object::cast_to<EDF6MapProject3D>(maps[0]) : nullptr;
}

bool EDF6NativeModelLibrary::is_game_model(const Node *p_node) {
	return p_node && p_node->has_meta(StringName(FOREIGN_META));
}

// Where objects of the map live: the first group of a copy, the map itself when it is new.
Node3D *EDF6NativeModelLibrary::_home(EDF6MapProject3D *p_root) {
	return p_root->get_native_source_bindings_path().is_empty() ? p_root : Object::cast_to<Node3D>(p_root->get_child(0, false));
}

bool EDF6NativeModelLibrary::_tools(String &r_python, String &r_script, String &r_game, String &r_error) {
	OS *os = OS::get_singleton();
	r_python = os->get_environment("EDF6_AUTHORING_SUITE_PYTHON").strip_edges();
	if (r_python.is_empty()) {
		r_python = "python";
	}
	String tools = os->get_environment("EDF6_AUTHORING_SUITE_NATIVE_TOOLS").strip_edges();
	if (tools.is_empty()) {
		const String backend = os->get_environment("EDF6_AUTHORING_SUITE_BACKEND").strip_edges();
		if (!backend.is_empty()) {
			tools = backend.path_join("../../Automation/knowledge_integration").simplify_path();
		}
	}
	r_script = tools.path_join("native_foreign_models.py");
	if (tools.is_empty() || !FileAccess::exists(r_script)) {
		r_error = "The native tools were not found. Set the Native tools folder in EDF6 > Shared Folders...";
		return false;
	}
	r_game = os->get_environment("EDF6_GAME_DIR").strip_edges();
	if (r_game.is_empty() || !DirAccess::dir_exists_absolute(r_game)) {
		r_game = os->get_environment("EDF6_AUTHORING_SUITE_GAME_DIR").strip_edges();
	}
	if (r_game.is_empty() || !DirAccess::dir_exists_absolute(r_game)) {
		r_game = EDF6Folders::get(EDF6Folders::GAME);
	}
	if (r_game.is_empty() || !DirAccess::dir_exists_absolute(r_game)) {
		r_error = "The EDF6 folder is not set (EDF6 > Setup).";
		return false;
	}
	return true;
}

bool EDF6NativeModelLibrary::_run(const String &p_label, const List<String> &p_args, String &r_error, const String &p_tool) {
	String python, script, game;
	if (!_tools(python, script, game, r_error)) {
		return false;
	}
	if (!p_tool.is_empty()) {
		script = script.get_base_dir().path_join(p_tool);
	}
	List<String> args;
	args.push_back(script);
	for (const String &arg : p_args) {
		args.push_back(arg);
	}
	args.push_back("--game-dir");
	args.push_back(game);
	String output;
	int code = -1;
	Error err = FAILED;
	EDF6Progress::run(p_label, [&]() { err = EDF6ToolLog::execute(python, args, &output, &code, true); });
	if (err != OK || code != 0) {
		r_error = output.strip_edges().right(300);
		if (r_error.is_empty()) {
			r_error = "the native tools could not be started";
		}
		return false;
	}
	return true;
}

String EDF6NativeModelLibrary::local_catalog_path(const String &p_family) const {
	return local_catalog_paths.get(p_family, String());
}

bool EDF6NativeModelLibrary::_verify_local_family(const String &p_family, String &r_error) {
	if (!p_family.begins_with("LOCAL_")) return true;
	const String catalog = local_catalog_path(p_family);
	if (catalog.is_empty() || !local_sources.has(p_family)) {
		r_error = "Local donor catalog is missing. Import the source again.";
		return false;
	}
	const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(catalog));
	if (parsed.get_type() != Variant::DICTIONARY || Dictionary(parsed).get("local_source", Dictionary()) != local_sources[p_family]) {
		r_error = "Local donor catalog changed. Refresh and reimport the source.";
		return false;
	}
	List<String> args;
	args.push_back("verify-local-catalog");
	args.push_back("--local-catalog");
	args.push_back(catalog);
	args.push_back("--family");
	args.push_back(p_family);
	return _run("Checking local model source", args, r_error);
}

bool EDF6NativeModelLibrary::import_local_family(const String &p_mac, String &r_error) {
	const String folder = ProjectSettings::get_singleton()->globalize_path(MODELS_DIR);
	DirAccess::make_dir_recursive_absolute(folder);
	const String pending = folder.path_join(".local_import.json");
	List<String> args;
	args.push_back("local-catalog");
	args.push_back("--source");
	args.push_back(p_mac);
	args.push_back("--output");
	args.push_back(pending);
	if (!_run("Reading local native models", args, r_error)) {
		return false;
	}
	const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(pending));
	const Dictionary catalog = parsed.get_type() == Variant::DICTIONARY ? Dictionary(parsed) : Dictionary();
	const Dictionary binding = catalog.get("local_source", Dictionary());
	const String family = binding.get("family", String());
	if (!family.begins_with("LOCAL_") || family != family.validate_filename()) {
		r_error = "Invalid local model catalog.";
		return false;
	}
	const String path = folder.path_join("local_" + family + ".json");
	if (FileAccess::exists(path)) {
		const Variant previous = JSON::parse_string(FileAccess::get_file_as_string(path));
		if (previous != parsed) {
			r_error = "This donor identity is already registered at another location.";
			return false;
		}
		DirAccess::remove_absolute(pending);
	} else if (DirAccess::rename_absolute(pending, path) != OK) {
		r_error = "Cannot save local model catalog.";
		return false;
	}
	models.clear();
	return true;
}

Array EDF6NativeModelLibrary::get_models(bool p_refresh, String &r_error) {
	if (!p_refresh && !models.is_empty()) {
		return models;
	}
	const String folder = ProjectSettings::get_singleton()->globalize_path(MODELS_DIR);
	const String path = folder.path_join("catalog.json");
	if (p_refresh || !FileAccess::exists(path)) {
		DirAccess::make_dir_recursive_absolute(folder);
		if (FileAccess::open(folder.path_join(".gdignore"), FileAccess::WRITE).is_null()) {
			r_error = "The project folder is not writable.";
			return Array();
		}
		EDF6Progress::Scope progress("All maps");
		EDF6Progress::phase("Reading the models of every map", 0.0f, 1.0f);
		List<String> args;
		args.push_back("catalog");
		args.push_back("--output");
		args.push_back(path);
		if (!_run("Reading the models of every map", args, r_error)) {
			return Array();
		}
	}
	const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(path));
	if (parsed.get_type() != Variant::DICTIONARY || String(Dictionary(parsed).get("schema", String())) != "edf6-native-model-catalog-v1") {
		r_error = "The list of models is damaged; press Refresh.";
		return Array();
	}
	models = Dictionary(parsed).get("models", Array());
	local_sources.clear();
	local_catalog_paths.clear();
	Dictionary names;
	for (int i = 0; i < models.size(); i++) {
		names[Dictionary(models[i]).get("name", String())] = i;
	}
	for (const String &file : DirAccess::get_files_at(folder)) {
		if (!file.begins_with("local_") || !file.ends_with(".json")) {
			continue;
		}
		const String local_path = folder.path_join(file);
		const Variant value = JSON::parse_string(FileAccess::get_file_as_string(local_path));
		if (value.get_type() != Variant::DICTIONARY) {
			continue;
		}
		const Dictionary catalog = value;
		const Dictionary binding = catalog.get("local_source", Dictionary());
		const String family = binding.get("family", String());
		if (file != "local_" + family + ".json" || !family.begins_with("LOCAL_")) {
			continue;
		}
		local_sources[family] = binding;
		local_catalog_paths[family] = local_path;
		String freshness_error;
		if (!_verify_local_family(family, freshness_error)) {
			local_sources.erase(family);
			local_catalog_paths.erase(family);
			r_error = freshness_error;
			continue;
		}
		const Array rows = catalog.get("models", Array());
		for (int i = 0; i < rows.size(); i++) {
			const Dictionary row = rows[i];
			const String name = row.get("name", String());
			if (names.has(name)) {
				Dictionary existing = models[int(names[name])];
				Array maps = existing.get("maps", Array());
				maps.append_array(row.get("maps", Array()));
				existing["maps"] = maps;
			} else {
				names[name] = models.size();
				models.push_back(row);
			}
		}
	}
	return models;
}

Array EDF6NativeModelLibrary::list_models(bool p_refresh) {
	last_error = String();
	return get_models(p_refresh, last_error);
}

// Visual parts are output, not objects of their own: they stay locked.
void EDF6NativeModelLibrary::_own(Node *p_node, Node *p_owner, bool p_locked) {
	p_node->set_owner(p_owner);
	if (p_locked) {
		p_node->set_meta(SNAME("_edit_lock_"), true);
		if (p_node->has_meta(SNAME("edf6_mission_transient_preview"))) {
			p_node->remove_meta(SNAME("edf6_mission_transient_preview"));
		}
	}
	for (int i = 0; i < p_node->get_child_count(); i++) {
		_own(p_node->get_child(i), p_owner, p_locked);
	}
}

bool EDF6NativeModelLibrary::_build_preview(const String &p_family, int p_index, const String &p_folder, String &r_error) {
	const String absolute = ProjectSettings::get_singleton()->globalize_path(p_folder);
	DirAccess::make_dir_recursive_absolute(absolute);
	if (FileAccess::open(ProjectSettings::get_singleton()->globalize_path(MODELS_DIR).path_join(".gdignore"), FileAccess::WRITE).is_null()) {
		r_error = "The project folder is not writable.";
		return false;
	}
	List<String> args;
	args.push_back("preview");
	args.push_back("--family");
	args.push_back(p_family);
	args.push_back("--index");
	args.push_back(itos(p_index));
	args.push_back("--output");
	args.push_back(absolute);
	if (p_family.begins_with("LOCAL_")) {
		const String catalog = local_catalog_path(p_family);
		if (catalog.is_empty()) {
			r_error = "Local donor catalog is missing.";
			return false;
		}
		args.push_back("--local-catalog");
		args.push_back(catalog);
	}
	if (!_run("Reading native model", args, r_error)) {
		return false;
	}
	const String mac = absolute.path_join("MODEL.MAC");
	const String rab = absolute.path_join("MODEL.RAB");
	Ref<EDF6NativeMapPreview> preview;
	EDF6Progress::run("Decoding the model", [&]() { preview = EDF6NativeMapPreview::load_map_from_files(mac, rab); });
	DirAccess::remove_absolute(mac);
	DirAccess::remove_absolute(rab);
	if (preview.is_null() || !preview->is_valid()) {
		r_error = preview.is_null() ? String("the model could not be decoded") : preview->get_error();
		return false;
	}
	Node3D *staging = memnew(Node3D);
	Node3D *model = memnew(Node3D);
	model->set_name("Model");
	bool drawn = false;
	if (preview->build_preview_hierarchy(staging, nullptr, false)) {
		const TypedArray<Node> proxies = staging->find_children("Placement_*", "Node3D", true, false);
		if (proxies.size() == 1) {
			Node *proxy = Object::cast_to<Node>(proxies[0]);
			for (int i = 0; i < proxy->get_child_count(); i++) {
				if (Node *copy = proxy->get_child(i)->duplicate(0)) {
					model->add_child(copy);
					_own(copy, model, true);
				}
			}
			const TypedArray<Node> meshes = model->find_children("*", "MeshInstance3D", true, false);
			drawn = !meshes.is_empty();
		}
	}
	memdelete(staging);
	if (!drawn) {
		memdelete(model);
		r_error = "the editor cannot draw this model";
		return false;
	}
	EDF6NativeSourceOwnedSceneSave::save_parts(model, p_folder.path_join("parts"));
	Ref<PackedScene> packed;
	packed.instantiate();
	const Error pack_error = packed->pack(model);
	memdelete(model);
	const Error save_error = pack_error == OK ? ResourceSaver::save(packed, absolute.path_join("model2.scn"), ResourceSaver::FLAG_COMPRESS) : pack_error;
	if (save_error != OK) {
		r_error = "the preview could not be saved";
		return false;
	}
	return true;
}

EDF6MapObject3D *EDF6NativeModelLibrary::_make(EDF6MapProject3D *p_root, const String &p_family, int p_index, const String &p_name, String &r_error) {
	if (p_family.is_empty() || p_family != p_family.validate_filename() || p_index < 0) {
		r_error = "unknown model";
		return nullptr;
	}
	if (!_verify_local_family(p_family, r_error)) return nullptr;
	const String folder = String(MODELS_DIR).path_join(vformat("%s_%d", p_family, p_index));
	const String scene = folder.path_join("model2.scn"); // 2: trees with their roots, windows as in the game
	if (!FileAccess::exists(scene) && !_build_preview(p_family, p_index, folder, r_error)) {
		return nullptr;
	}
	Ref<PackedScene> packed = ResourceLoader::load(scene, "PackedScene");
	Node *model = packed.is_valid() ? packed->instantiate() : nullptr;
	if (!model) {
		r_error = "the saved preview of this model is damaged: " + scene;
		return nullptr;
	}
	const String extension = p_name.get_extension().to_lower();
	EDF6MapObject3D *object = memnew(EDF6MapObject3D);
	object->set_name("NEW_" + p_name.get_basename().validate_node_name());
	object->set_instance_id("FOREIGN");
	object->set_object_kind("native_imported_v1");
	Dictionary source;
	source["family"] = p_family;
	source["index"] = p_index;
	source["asset_name"] = p_name;
	if (p_family.begins_with("LOCAL_")) {
		if (!local_sources.has(p_family)) {
			memdelete(model);
			memdelete(object);
			r_error = "Local donor catalog is missing.";
			return nullptr;
		}
		source["local_source"] = local_sources[p_family];
	}
	object->set_meta(StringName(FOREIGN_META), source);
	object->set_meta(SNAME("edf6_native_source_record_id"), "FOREIGN");
	object->set_meta(SNAME("edf6_native_asset_name"), p_name);
	object->set_meta(SNAME("edf6_native_asset_role"), extension == "mosb" ? "STRUCTURE" : (extension == "trb" ? "TREE_TRUNK" : "MODEL"));
	object->set_meta(SNAME("edf6_native_transform_capability"), "TRANSFORM_ONLY_SOURCE_BOUND");
	object->set_meta(SNAME("_edit_group_"), true);
	object->set_display_folded(true);
	while (model->get_child_count() > 0) {
		Node *part = model->get_child(0);
		model->remove_child(part);
		_own(part, nullptr, false);
		object->add_child(part);
	}
	memdelete(model);
	return object;
}

// Where the middle of the view meets the map; 20 m ahead when it meets nothing.
Vector3 EDF6NativeModelLibrary::_place_in_view(EDF6MapProject3D *p_root) {
	Node3DEditorViewport *view = Node3DEditor::get_singleton() ? Node3DEditor::get_singleton()->get_editor_viewport(0) : nullptr;
	Camera3D *camera = view ? view->get_camera_3d() : nullptr;
	if (!camera) {
		return Vector3();
	}
	const Vector3 origin = camera->get_global_position();
	const Vector3 direction = -camera->get_global_basis().get_column(2).normalized();
	Vector3 point;
	return surface_under(p_root, origin, direction, nullptr, point) ? point : origin + direction * (real_t)20.0;
}

bool EDF6NativeModelLibrary::surface_under(Node *p_root, const Vector3 &p_origin, const Vector3 &p_direction, const Node *p_skip, Vector3 &r_point) {
	const Vector3 origin = p_origin;
	const Vector3 direction = p_direction;
	real_t best = 2000.0;
	bool found = false;
	EDF6MapProject3D *map = Object::cast_to<EDF6MapProject3D>(p_root);
	if (map && map->get_native_source_bindings_path().is_empty() && EDF6MissionSemanticGizmoPlugin::get_singleton()) {
		EDF6MapSurfaceQuery::Hit hit; // terrain and models of a new map are drawn by their gizmos
		if (EDF6MissionSemanticGizmoPlugin::get_singleton()->raycast_map_surface(map, p_origin, p_direction, hit) && hit.distance < best) {
			best = hit.distance;
			found = true;
		}
	}
	const TypedArray<Node> meshes = p_root->find_children("*", "MeshInstance3D", true, false);
	for (int i = 0; i < meshes.size(); i++) {
		MeshInstance3D *mesh = Object::cast_to<MeshInstance3D>(meshes[i]);
		if (!mesh || mesh->get_mesh().is_null() || !mesh->is_visible_in_tree() || mesh->has_meta(SNAME("edf6_distant_view")) || (p_skip && p_skip->is_ancestor_of(mesh))) {
			continue;
		}
		const Transform3D inverse = mesh->get_global_transform().affine_inverse();
		const Vector3 from = inverse.xform(origin);
		const Vector3 along = inverse.basis.xform(direction).normalized();
		if (!EDF6FieldSculptCore::mesh_bounds(mesh->get_mesh()).grow(0.01).intersects_ray(from, along)) {
			continue;
		}
		const Ref<TriangleMesh> triangles = mesh->get_mesh()->generate_triangle_mesh();
		Vector3 point, normal;
		// Terrain is drawn from its upper side only: from outside a cave its floor is seen through the ceiling.
		const bool one_sided = mesh->get_parent() && mesh->get_parent()->has_meta(SNAME("edf6_native_field_fmb_source_sha256"));
		int32_t face = -1;
		// intersect_ray() turns the normal towards the ray, so the side is read from the triangle itself.
		auto unseen = [&]() {
			const TriangleMesh::Triangle &t = triangles->get_triangles()[face];
			const Vector<Vector3> &v = triangles->get_vertices();
			return Face3(v[t.indices[0]], v[t.indices[1]], v[t.indices[2]]).get_plane().get_normal().dot(along) > 0.0;
		};
		bool met = triangles.is_valid() && triangles->intersect_ray(from, along, point, normal, nullptr, &face);
		for (int layer = 0; met && one_sided && unseen(); layer++) {
			met = layer < 64 && triangles->intersect_ray(point + along * 0.01, along, point, normal, nullptr, &face);
		}
		if (met) {
			const real_t distance = origin.distance_to(mesh->get_global_transform().xform(point));
			if (distance < best) {
				best = distance;
				found = true;
			}
		}
	}
	r_point = origin + direction * best;
	return found;
}

void EDF6NativeModelLibrary::attach(Node *p_parent, Node *p_object) {
	p_parent->add_child(p_object, true);
	_own(p_object, p_parent->get_owner() ? p_parent->get_owner() : p_parent, false);
}

void EDF6NativeModelLibrary::detach(Node *p_object) {
	if (p_object->get_parent()) {
		p_object->get_parent()->remove_child(p_object);
	}
}

int EDF6NativeModelLibrary::place(const String &p_family, int p_index, const String &p_name) {
	last_error = String();
	EDF6MapProject3D *root = edited_map();
	if (!root) {
		last_error = "Open an editable map (Edit Map) or a new map first.";
		return 0;
	}
	EDF6Progress::Scope progress("Place " + p_name);
	EDF6Progress::phase("Reading the model", 0.0f, 1.0f);
	EDF6MapObject3D *object = _make(root, p_family, p_index, p_name, last_error);
	if (!object) {
		return 0;
	}
	Node3D *group = _home(root);
	object->set_position(group->get_global_transform().affine_inverse().xform(_place_in_view(root)));
	EditorUndoRedoManager *undo = get_undo_redo();
	undo->create_action("Place " + p_name, UndoRedo::MERGE_DISABLE, root);
	undo->add_do_method(this, "attach", group, object);
	undo->add_do_reference(object);
	undo->add_undo_method(this, "detach", object);
	undo->commit_action();
	EditorSelection *selection = EditorInterface::get_singleton()->get_selection();
	selection->clear();
	selection->add_node(object);
	return 1;
}

int EDF6NativeModelLibrary::add_map_surroundings(const String &p_family) {
	last_error = String();
	EDF6MapProject3D *root = edited_map();
	if (!root) {
		last_error = "Open an editable map (Edit Map) or a new map first.";
		return 0;
	}
	const String fam = p_family.strip_edges().to_upper();
	if (fam.is_empty() || fam != fam.validate_filename()) {
		last_error = "Choose a valid map family first.";
		return 0;
	}
	String python, script, game;
	if (!_tools(python, script, game, last_error)) {
		return 0;
	}
	const String new_map_py = script.get_base_dir().path_join("native_new_map.py");
	const String tmp_json = OS::get_singleton()->get_temp_path().path_join("edf6_distant_list.json");
	List<String> args;
	args.push_back(new_map_py);
	args.push_back("distant-list");
	args.push_back("--game-dir");
	args.push_back(game);
	args.push_back("--family");
	args.push_back(fam);
	args.push_back("--result-json");
	args.push_back(tmp_json);

	EDF6Progress::Scope progress("Add Surroundings: " + fam);
	EDF6Progress::phase("Reading distant surroundings from " + fam, 0.0f, 1.0f);
	String output;
	int exit_code = -1;
	const Error err = EDF6ToolLog::execute(python, args, &output, &exit_code, true);
	if (err != OK || exit_code != 0 || !FileAccess::exists(tmp_json)) {
		last_error = "Could not read distant surroundings from " + fam;
		return 0;
	}
	const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(tmp_json));
	if (parsed.get_type() != Variant::DICTIONARY) {
		last_error = "Invalid distant-list response.";
		return 0;
	}
	const Dictionary res = parsed;
	if (String(res.get("status", "")) != "PASS") {
		last_error = String(res.get("error", "Failed to list distant surroundings."));
		return 0;
	}
	const Array additions = res.get("additions", Array());
	if (additions.is_empty()) {
		last_error = fam + " has no distant surroundings (T1+0x20 / T2+0x44).";
		return 0;
	}
	Node3D *group = _home(root);
	const Transform3D inv = group->get_global_transform().affine_inverse();
	EditorUndoRedoManager *undo = get_undo_redo();
	undo->create_action("Add Surroundings from " + fam, UndoRedo::MERGE_DISABLE, root);
	int placed = 0;
	for (int i = 0; i < additions.size(); i++) {
		const Dictionary a = additions[i];
		const String afam = String(a.get("family", fam));
		const int idx = int(a.get("source_index", -1));
		const String aname = String(a.get("asset_name", ""));
		String item_err;
		EDF6MapObject3D *obj = _make(root, afam, idx, aname, item_err);
		if (!obj) {
			if (last_error.is_empty()) last_error = item_err;
			continue;
		}
		const Array pos = a.get("position", Array());
		const Array rot = a.get("rotation_deg", Array());
		if (pos.size() == 3) {
			obj->set_position(inv.xform(Vector3(real_t(double(pos[0])), real_t(double(pos[1])), real_t(double(pos[2])))));
		}
		if (rot.size() == 3) {
			obj->set_rotation_degrees(Vector3(real_t(double(rot[0])), real_t(double(rot[1])), real_t(double(rot[2]))));
		}
		obj->set_meta(SNAME("edf6_distant_view"), true);
		undo->add_do_method(this, "attach", group, obj);
		undo->add_do_reference(obj);
		undo->add_undo_method(this, "detach", obj);
		placed++;
	}
	if (placed == 0) {
		undo->commit_action();
		return 0;
	}
	undo->commit_action();
	return placed;
}

void EDF6NativeModelLibrary::_notification(int p_what) {
	if (p_what == NOTIFICATION_ENTER_TREE) {
		set_input_event_forwarding_always_enabled();
	}
}

EDF6MapObject3D *EDF6NativeModelLibrary::_ghost() const {
	return Object::cast_to<EDF6MapObject3D>(ObjectDB::get_instance(ghost_id));
}

void EDF6NativeModelLibrary::_drop_ghost() {
	if (EDF6MapObject3D *ghost = _ghost()) {
		if (ghost->get_parent()) {
			ghost->get_parent()->remove_child(ghost);
		}
		memdelete(ghost);
	}
	ghost_id = ObjectID();
}

void EDF6NativeModelLibrary::edited_scene_changed() {
	_drop_ghost();
	ghost_release_pending = false;
}

bool EDF6NativeModelLibrary::begin_place(const String &p_family, int p_index, const String &p_name) {
	last_error = String();
	_drop_ghost();
	EDF6MapProject3D *root = edited_map();
	if (!root) {
		last_error = "Open an editable map (Edit Map) or a new map first.";
		return false;
	}
	EDF6MapObject3D *ghost = nullptr;
	{
		EDF6Progress::Scope progress("Place " + p_name);
		EDF6Progress::phase("Reading the model", 0.0f, 1.0f);
		ghost = _make(root, p_family, p_index, p_name, last_error);
	}
	if (!ghost) {
		return false;
	}
	ghost_family = p_family;
	ghost_index = p_index;
	ghost_name = p_name;
	// Internal and without an owner: not saved, not exported, not one of the map's three groups.
	root->add_child(ghost, false, Node::INTERNAL_MODE_BACK);
	ghost->set_global_position(_place_in_view(root));
	ghost_id = ghost->Object::get_instance_id(); // The map object has its own get_instance_id().
	EditorInterface::get_singleton()->set_main_screen_editor("3D");
	return true;
}

void EDF6NativeModelLibrary::_put_ghost(bool p_again) {
	EDF6MapProject3D *root = edited_map();
	EDF6MapObject3D *object = _ghost();
	if (!root || !object) {
		_drop_ghost();
		return;
	}
	if (!_verify_local_family(ghost_family, last_error)) {
		_drop_ghost();
		EditorNode::get_singleton()->show_warning(last_error);
		return;
	}
	const Transform3D where = object->get_global_transform();
	root->remove_child(object);
	ghost_id = ObjectID();
	Node3D *group = _home(root);
	object->set_transform(group->get_global_transform().affine_inverse() * where);
	EditorUndoRedoManager *undo = get_undo_redo();
	undo->create_action("Place " + ghost_name, UndoRedo::MERGE_DISABLE, root);
	undo->add_do_method(this, "attach", group, object);
	undo->add_do_reference(object);
	undo->add_undo_method(this, "detach", object);
	undo->commit_action();
	EditorSelection *selection = EditorInterface::get_singleton()->get_selection();
	selection->clear();
	if (p_again && begin_place(ghost_family, ghost_index, ghost_name)) {
		_ghost()->set_global_transform(where);
		return;
	}
	selection->add_node(object);
}

EditorPlugin::AfterGUIInput EDF6NativeModelLibrary::forward_3d_gui_input(Camera3D *p_camera, const Ref<InputEvent> &p_event) {
	const Ref<InputEventMouseButton> button = p_event;
	if (ghost_release_pending && button.is_valid() && button->get_button_index() == MouseButton::LEFT && !button->is_pressed()) {
		ghost_release_pending = false; // the end of the click that put the model
		return EditorPlugin::AFTER_GUI_INPUT_STOP;
	}
	EDF6MapObject3D *ghost = _ghost();
	EDF6MapProject3D *root = edited_map();
	if (!ghost || !root || !p_camera) {
		return EditorPlugin::AFTER_GUI_INPUT_PASS;
	}
	const Ref<InputEventKey> key = p_event;
	if (key.is_valid() && key->is_pressed()) {
		if (key->get_keycode() == Key::ESCAPE) {
			_drop_ghost();
			return EditorPlugin::AFTER_GUI_INPUT_STOP;
		}
		if (key->get_keycode() == Key::R && !key->is_echo()) {
			ghost->rotate_y(Math::deg_to_rad(key->is_shift_pressed() ? -15.0 : 15.0));
			return EditorPlugin::AFTER_GUI_INPUT_STOP;
		}
		return EditorPlugin::AFTER_GUI_INPUT_PASS;
	}
	const Ref<InputEventMouseMotion> motion = p_event;
	if (motion.is_valid()) {
		const uint64_t now = OS::get_singleton()->get_ticks_msec();
		if (motion->get_button_mask().is_empty() && now - ghost_moved_msec >= 30) {
			Vector3 point;
			if (surface_under(root, p_camera->project_ray_origin(motion->get_position()), p_camera->project_ray_normal(motion->get_position()), ghost, point)) {
				ghost->set_global_position(point);
			}
			ghost_moved_msec = OS::get_singleton()->get_ticks_msec();
		}
		return EditorPlugin::AFTER_GUI_INPUT_PASS;
	}
	if (button.is_valid() && button->get_button_index() == MouseButton::LEFT && button->is_pressed() && !button->is_alt_pressed()) {
		Vector3 point;
		if (surface_under(root, p_camera->project_ray_origin(button->get_position()), p_camera->project_ray_normal(button->get_position()), ghost, point)) {
			ghost->set_global_position(point);
		}
		ghost_release_pending = true;
		_put_ghost(button->is_shift_pressed());
		return EditorPlugin::AFTER_GUI_INPUT_STOP;
	}
	return EditorPlugin::AFTER_GUI_INPUT_PASS;
}

int EDF6NativeModelLibrary::replace_selected(const String &p_family, int p_index, const String &p_name) {
	last_error = String();
	EDF6MapProject3D *root = edited_map();
	if (!root) {
		last_error = "Open an editable map (Edit Map) or a new map first.";
		return 0;
	}
	Node3D *group = _home(root);
	LocalVector<EDF6MapObject3D *> old;
	const TypedArray<Node> selected = EditorInterface::get_singleton()->get_selection()->get_selected_nodes();
	for (int i = 0; i < selected.size(); i++) {
		EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(selected[i]);
		if (object && object->get_parent() == group && !object->has_meta(SNAME("_edit_lock_")) &&
				String(object->get_meta(SNAME("edf6_native_transform_capability"), String())) == "TRANSFORM_ONLY_SOURCE_BOUND") {
			old.push_back(object);
		}
	}
	if (old.is_empty()) {
		last_error = "Select the objects to replace.";
		return 0;
	}
	EDF6Progress::Scope progress("Replace with " + p_name);
	EDF6Progress::phase("Reading the model", 0.0f, 1.0f);
	LocalVector<EDF6MapObject3D *> made;
	for (uint32_t i = 0; i < old.size(); i++) {
		EDF6MapObject3D *object = _make(root, p_family, p_index, p_name, last_error);
		if (!object) {
			for (EDF6MapObject3D *other : made) {
				memdelete(other);
			}
			return 0;
		}
		object->set_transform(old[i]->get_transform());
		made.push_back(object);
	}
	EditorUndoRedoManager *undo = get_undo_redo();
	undo->create_action("Replace with " + p_name, UndoRedo::MERGE_DISABLE, root);
	for (uint32_t i = 0; i < old.size(); i++) {
		undo->add_do_method(this, "detach", old[i]);
		undo->add_do_method(this, "attach", group, made[i]);
		undo->add_do_reference(made[i]);
		undo->add_undo_method(this, "detach", made[i]);
		undo->add_undo_method(this, "attach", group, old[i]);
		undo->add_undo_reference(old[i]);
	}
	EditorSelection *selection = EditorInterface::get_singleton()->get_selection();
	selection->clear();
	undo->commit_action();
	for (EDF6MapObject3D *object : made) {
		selection->add_node(object);
	}
	return made.size();
}

bool EDF6NativeModelLibrary::write_edits(EDF6MapProject3D *p_root, const Array &p_additions, const String &p_base, List<String> &r_args, String &r_error) {
	if (p_additions.is_empty()) {
		return true;
	}
	String python, script, game;
	if (!_tools(python, script, game, r_error)) {
		return false;
	}
	Dictionary document;
	document["schema"] = "edf6-native-foreign-intents-v1";
	document["additions"] = p_additions;
	const String path = p_base + ".foreign.json";
	Ref<FileAccess> file = FileAccess::open(path, FileAccess::WRITE);
	if (file.is_null() || !file->store_string(JSON::stringify(document, "", true, true))) {
		r_error = "could not write " + path;
		return false;
	}
	file.unref();
	r_args.push_back("--foreign-models");
	r_args.push_back(path);
	r_args.push_back("--game-dir");
	r_args.push_back(game);
	return true;
}

#endif // TOOLS_ENABLED
