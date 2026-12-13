// From a map to a mission on it: choosing or creating the mission scene, and putting a new mission and its map
// copy in a Bundle. Every step is the existing product action; ordinary EDF6MissionStudioEditorPlugin members.

#include "edf6_mission_studio_editor_plugin.h"

#include "../core/edf6_static_map_core.h"
#include "../field/edf6_field_sculpt_core.h"
#include "../map/edf6_native_map_context_3d.h"
#include "../mission/edf6_mission_authoring_nodes.h"
#include "../mission/edf6_mission_start_spot.h"
#include "core/config/project_settings.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/io/resource_saver.h"
#include "core/object/callable_mp.h"
#include "edf6_folders.h"
#include "edf6_new_mission_dialog.h"
#include "edf6_progress.h"
#include "editor/editor_interface.h"
#include "editor/editor_data.h"
#include "editor/editor_node.h"
#include "editor/scene/3d/node_3d_editor_plugin.h"
#include "core/math/triangle_mesh.h"
#include "scene/3d/camera_3d.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/3d/node_3d.h"
#include "scene/gui/label.h"
#include "scene/gui/option_button.h"
#include "scene/resources/packed_scene.h"

EDF6MissionStudioEditorPlugin *EDF6MissionStudioEditorPlugin::active = nullptr;

static const char *MISSIONS_DIR = "res://missions";

// Text scenes name their node types, so nothing has to be loaded to find the missions.
static void _mission_scenes(const String &p_dir, int p_depth, Vector<String> &r_found) {
	if (p_depth > 3 || FileAccess::exists(p_dir.path_join(".gdignore"))) {
		return;
	}
	for (const String &file : DirAccess::get_files_at(p_dir)) {
		if (file.get_extension().to_lower() == "tscn" && FileAccess::get_file_as_string(p_dir.path_join(file)).contains("type=\"EDF6MissionProject3D\"")) {
			r_found.push_back(p_dir.path_join(file));
		}
	}
	for (const String &sub : DirAccess::get_directories_at(p_dir)) {
		if (!sub.begins_with(".") && !sub.ends_with("_parts")) {
			_mission_scenes(p_dir.path_join(sub), p_depth + 1, r_found);
		}
	}
}

// What a new mission has to know about the open map: its ground, and everything
// a player could start inside of.
struct EDF6StartGround {
	struct Surface {
		Transform3D to_world;
		Transform3D to_local;
		Ref<TriangleMesh> triangles;
		AABB box;
		Ref<Mesh> mesh;
	};
	struct Unseen { // A placement whose model is not in the map's own files.
		Vector3 at;
		real_t radius;
	};
	Vector<Surface> ground;
	Vector<Surface> obstacles;
	Vector<Unseen> unseen;

	static bool hit(Surface &p_surface, const Vector3 &p_from, const Vector3 &p_to, Vector3 &r_point) {
		if (!p_surface.box.intersects_segment(p_from, p_to)) {
			return false;
		}
		if (p_surface.triangles.is_null()) {
			p_surface.triangles = p_surface.mesh->generate_triangle_mesh();
			if (p_surface.triangles.is_null()) {
				return false;
			}
		}
		Vector3 point;
		Vector3 normal;
		if (!p_surface.triangles->intersect_segment(p_surface.to_local.xform(p_from), p_surface.to_local.xform(p_to), point, normal)) {
			return false;
		}
		r_point = p_surface.to_world.xform(point);
		return true;
	}

	void collect(Node *p_node, bool p_terrain, Vector<Surface> &r_terrain, Vector<Surface> &r_other) {
		if (!p_node || Object::cast_to<EDF6MissionProject3D>(p_node) || p_node->has_meta(SNAME("edf6_distant_view")) || String(p_node->get_name()).begins_with("PreviewLighting")) {
			return;
		}
		// Terrain parts are Map Tools "terrain" instances, native FIELD objects and
		// the "Field Terrain" group of a map copy and of a game map (its "terrain"
		// placements have no mesh of their own).
		const bool terrain = p_terrain || String(p_node->get_meta(SNAME("role"), String())) == "terrain" ||
				String(p_node->get_meta(SNAME("edf6_native_asset_role"), String())) == "FIELD" ||
				String(p_node->get_name()) == "Field Terrain";
		MeshInstance3D *instance = Object::cast_to<MeshInstance3D>(p_node);
		if (instance && instance->get_mesh().is_valid() && instance->is_visible_in_tree() && !Math::is_zero_approx(instance->get_global_transform().basis.determinant())) {
			Surface surface;
			surface.mesh = instance->get_mesh();
			surface.to_world = instance->get_global_transform();
			surface.to_local = surface.to_world.affine_inverse();
			surface.box = surface.to_world.xform(EDF6FieldSculptCore::mesh_bounds(surface.mesh)).grow(0.01);
			(terrain ? r_terrain : r_other).push_back(surface);
		}
		if (String(p_node->get_meta(SNAME("preview_state"), String())) == "unresolved_static_model") {
			if (Node3D *node = Object::cast_to<Node3D>(p_node)) {
				const String name = String(p_node->get_meta(SNAME("runtime_asset_name"), String())).to_lower();
				const bool building = name.contains("bld") || name.contains("_bd") || name.contains("house") || name.contains("tower");
				unseen.push_back({ node->get_global_position(), building ? (real_t)22 : (real_t)3 });
			}
		}
		for (int i = 0; i < p_node->get_child_count(); i++) {
			collect(p_node->get_child(i), terrain, r_terrain, r_other);
		}
	}

	explicit EDF6StartGround(Node *p_root) {
		Vector<Surface> other;
		collect(p_root, false, ground, other);
		const bool has_terrain = !ground.is_empty();
		for (const Surface &surface : other) {
			const real_t narrow = MIN(surface.box.size.x, surface.box.size.z);
			if (narrow > 2700) {
				continue; // Sky, sea and mountains around the map.
			}
			if (narrow < 150) {
				obstacles.push_back(surface);
			} else if (!has_terrain) {
				ground.push_back(surface); // The streets of a city map are one large model.
			}
		}
	}

	bool floor_at(real_t p_x, real_t p_z, real_t p_from, real_t &r_y) {
		bool found = false;
		for (int i = 0; i < ground.size(); i++) {
			Surface &surface = ground.write[i];
			const real_t top = MIN(p_from, surface.box.position.y + surface.box.size.y + 10);
			Vector3 point;
			if (top > surface.box.position.y && hit(surface, Vector3(p_x, top, p_z), Vector3(p_x, surface.box.position.y - 10, p_z), point) && (!found || point.y > r_y)) {
				r_y = point.y;
				found = true;
			}
		}
		return found;
	}

	bool covered(real_t p_x, real_t p_z, real_t p_y) {
		Vector3 point;
		for (int i = 0; i < obstacles.size(); i++) {
			if (hit(obstacles.write[i], Vector3(p_x, p_y + 0.6, p_z), Vector3(p_x, p_y + 500, p_z), point)) {
				return true;
			}
		}
		for (const Unseen &model : unseen) {
			if (Vector2(model.at.x - p_x, model.at.z - p_z).length() < model.radius) {
				return true;
			}
		}
		return false;
	}

	// Walks from p_from in steps of two meters: no wall in the way and no step
	// higher than a person takes. r_to is the ground at the end.
	bool walk(const Vector3 &p_from, real_t p_angle, real_t p_distance, Vector3 &r_to) {
		const Vector3 step = Vector3(Math::cos(p_angle), 0, Math::sin(p_angle)) * 2;
		const Vector3 chest(0, 1.2, 0);
		r_to = p_from;
		for (real_t done = 0; done < p_distance; done += 2) {
			Vector3 next = r_to + step;
			if (!floor_at(next.x, next.z, r_to.y + 1.6, next.y) || Math::abs(next.y - r_to.y) > 1.6) {
				return false;
			}
			Vector3 point;
			for (Vector<Surface> *surfaces : { &obstacles, &ground }) {
				for (int i = 0; i < surfaces->size(); i++) {
					if (hit(surfaces->write[i], r_to + chest, next + chest, point)) {
						return false;
					}
				}
			}
			for (const Unseen &model : unseen) {
				if (Vector2(model.at.x - next.x, model.at.z - next.z).length() < model.radius * 0.6) {
					return false;
				}
			}
			r_to = next;
		}
		return true;
	}

	int ways_out(real_t p_x, real_t p_z, real_t p_y) {
		int ways = 0;
		Vector3 to;
		for (int i = 0; i < 32; i++) {
			ways += walk(Vector3(p_x, p_y, p_z), i * Math::TAU / 32, 30, to);
		}
		return ways;
	}

	// In a cave a fixed distance from the player is usually inside the rock: stand
	// the first group as far away as one can walk in a straight line.
	bool settle_in_cave(const Vector3 &p_start, Node3D *p_group) {
		real_t top = 0;
		if (!floor_at(p_start.x, p_start.z, 1e6, top) || top < p_start.y + 3) {
			return false;
		}
		for (real_t distance = 30; distance > 0; distance -= 6) {
			for (int i = 0; i < 32; i++) {
				Vector3 to;
				if (walk(p_start, i * Math::TAU / 32, distance, to)) {
					p_group->set_global_position(to);
					return true;
				}
			}
		}
		p_group->set_global_position(p_start);
		return true;
	}

	// Returns false when the node may still stand inside something.
	bool settle(Node3D *p_node) {
		const Vector3 at = p_node->get_global_position();
		const EDF6MissionStartSpot::Spot spot = EDF6MissionStartSpot::settle(
				at.x, at.y, at.z,
				[&](double x, double z, double from, double &y) {
					real_t found_y = 0;
					const bool found = floor_at(x, z, from, found_y);
					y = found_y;
					return found;
				},
				[&](double x, double z, double y) { return covered(x, z, y); },
				[&](double x, double z, double y) { return ways_out(x, z, y); });
		if (spot.moved) {
			p_node->set_global_position(Vector3(spot.x, spot.y, spot.z));
		}
		return spot.open;
	}
};

// Focus Selection keeps the angle and the distance of the view, so on a map the ground can come between the camera and
// the object. Look from higher up until the object is in sight; where no angle helps (a cave), come closer.
void EDF6MissionStudioEditorPlugin::clear_view_of_ground(ObjectID p_camera) {
	Node3DEditor *spatial = Node3DEditor::get_singleton();
	EditorInterface *editor = EditorInterface::get_singleton();
	Camera3D *camera = ObjectDB::get_instance<Camera3D>(p_camera);
	Node *root = editor ? editor->get_edited_scene_root() : nullptr;
	if (!spatial || !root || !camera || camera->get_projection() != Camera3D::PROJECTION_PERSPECTIVE) {
		return;
	}
	Node3DEditorViewport *viewport = nullptr;
	for (int i = 0; i < (int)Node3DEditor::VIEWPORTS_COUNT && !viewport; i++) {
		viewport = spatial->get_editor_viewport(i)->get_camera_3d() == camera ? spatial->get_editor_viewport(i) : nullptr;
	}
	if (!viewport) {
		return;
	}
	EDF6StartGround ground(root);
	if (ground.ground.is_empty()) {
		return;
	}
	Dictionary state = viewport->get_state();
	const real_t angle = state["x_rotation"];
	const real_t turn = state["y_rotation"];
	const real_t distance = state["distance"];
	Vector3 at = state["position"];
	Vector3 from = at + Vector3(0, 1, 0);
	auto nearest = [&](const Vector3 &p_to) {
		real_t best = -1;
		for (int i = 0; i < ground.ground.size(); i++) {
			Vector3 point;
			if (EDF6StartGround::hit(ground.ground.write[i], from, p_to, point) && (best < 0 || from.distance_to(point) < best)) {
				best = from.distance_to(point);
			}
		}
		return best;
	};
	// The origin of some objects (the terrain itself, deep foundations) is under the ground.
	if (nearest(from - Vector3(0, 50, 0)) < 0) {
		const real_t above = nearest(from + Vector3(0, 50, 0));
		if (above >= 0) {
			from.y += above + 1;
			at = from;
		}
	}
	real_t best_distance = 0;
	real_t best_angle = angle;
	for (real_t x = angle; x < (real_t)1.5 || x == angle; x = MAX(x, (real_t)-0.1) + (real_t)0.1) {
		const Vector3 back(-Math::cos(x) * Math::sin(turn), Math::sin(x), Math::cos(x) * Math::cos(turn));
		const real_t hit = nearest(at + back * (distance + (real_t)0.5) - Vector3(0, 0.5, 0)); // the camera is not a point
		if (hit < 0) {
			best_distance = distance;
			best_angle = x;
			break;
		}
		if (hit > best_distance) {
			best_distance = hit * (real_t)0.85;
			best_angle = x;
		}
	}
	if (best_angle == angle && best_distance >= distance && at == Vector3(state["position"])) {
		return;
	}
	state["position"] = at;
	state["x_rotation"] = best_angle;
	state["distance"] = MAX((real_t)1, best_distance);
	viewport->set_state(state);
}

String EDF6MissionStudioEditorPlugin::_studio_mission_bundle_path(const String &p_family) const {
	return selected_authoring_root.is_empty() ? String() : selected_authoring_root.path_join(p_family + "_bundle.json");
}

void EDF6MissionStudioEditorPlugin::_studio_show_mission_dialog() {
	Node *root = EditorInterface::get_singleton()->get_edited_scene_root();
	Vector<EDF6NewMissionDialog::Choice> choices;
	Vector<String> scenes;
	_mission_scenes("res://", 0, scenes);
	for (const String &path : scenes) {
		choices.push_back({ "Open mission: " + path.trim_prefix("res://"), "scene", path });
	}
	const String forks = ProjectSettings::get_singleton()->globalize_path("res://native_forks");
	for (const String &copy : DirAccess::dir_exists_absolute(forks) ? DirAccess::get_directories_at(forks) : PackedStringArray()) {
		if (FileAccess::exists(forks.path_join(copy).path_join("EDF6_MAP_TOOLS_WORKSPACE.json"))) {
			choices.push_back({ "New mission on map copy: " + copy, "copy", forks.path_join(copy) });
		}
	}
	String family;
	if (EDF6NativeMapContext3D *context = Object::cast_to<EDF6NativeMapContext3D>(_find_native_map_context(root))) {
		family = context->get_map_family();
	}
	if (family.is_empty() && root) {
		family = String(root->get_meta(SNAME("edf6_native_original_mac_path"), String())).get_file().get_basename();
	}
	if (!family.is_empty() && vanilla_map_families.find(family) >= 0) {
		choices.push_back({ "New mission on the unchanged game map: " + family, "game", family });
	}
	EDF6NewMissionDialog *dialog = Object::cast_to<EDF6NewMissionDialog>(ObjectDB::get_instance(new_mission_dialog_id));
	if (!dialog) {
		dialog = memnew(EDF6NewMissionDialog);
		dialog->connect("mission_chosen", callable_mp(this, &EDF6MissionStudioEditorPlugin::_studio_mission_chosen));
		EditorNode::get_singleton()->get_gui_base()->add_child(dialog);
		new_mission_dialog_id = dialog->get_instance_id();
	}
	dialog->open(choices,
			"A mission is a scene of its own and plays on one map. The scene that is open stays open in its own tab. "
			"Changes of a game map reach a mission only through a map copy (Build Map Copy).",
			bundle_project_loaded ? "\"" + bundle_project.name + "\"" : String("of that map"), forks);
}

// The workspace preview draws authored models only. A copy of a game map is drawn as the map itself: not saved,
// not selectable and not a map binding of the scene.
void EDF6MissionStudioEditorPlugin::_studio_show_copy_map(Node *p_scene_root, const EDF6MapToolsWorkspace::Workspace &p_workspace) {
	if (p_workspace.build_mode != "native_fork_v1" || p_scene_root->get_node_or_null(NodePath("EDF6MapView"))) {
		return;
	}
	const String dir = p_workspace.manifest_path.get_base_dir();
	const String mac = dir.path_join(p_workspace.map_family + ".MAC");
	const String rab = dir.path_join(p_workspace.map_family + ".RAB");
	if (!FileAccess::exists(mac) || !FileAccess::exists(rab)) {
		return;
	}
	// Terrain the copy did not change is not packaged: it is next to the source map's files.
	const Variant receipt = JSON::parse_string(FileAccess::get_file_as_string(dir.path_join("NATIVE_FORK_RECEIPT.json")));
	const String source = receipt.get_type() == Variant::DICTIONARY ? String(Dictionary(receipt).get("source_family", String())) : String();
	Vector<String> places;
	places.push_back(dir);
	const String maps = EDF6Folders::game_maps();
	if (!source.is_empty() && !maps.is_empty() && DirAccess::dir_exists_absolute(maps)) {
		for (const String &sub : DirAccess::get_directories_at(maps)) {
			if (sub.to_upper().begins_with(source.to_upper() + "_")) {
				places.push_back(maps.path_join(sub));
			}
		}
	}
	PackedStringArray fmbs;
	const EDF6StaticMapCore::MarcResult marc = EDF6StaticMapCore::parse_marc(FileAccess::get_file_as_bytes(mac));
	const int mapb = marc.valid ? marc.find_block_ci("map.mapb") : -1;
	if (mapb >= 0) {
		HashSet<String> seen;
		for (const EDF6StaticMapCore::MapbPlacement &placement : EDF6StaticMapCore::parse_mapb(marc.blocks[mapb].data).placements) {
			const String stem = EDF6StaticMapCore::asset_stem(placement.asset_name);
			if (placement.asset_name.get_extension().to_lower() != "fmep" || seen.has(stem.to_lower())) {
				continue;
			}
			seen.insert(stem.to_lower());
			for (const String &place : places) {
				const String fmb = place.path_join(stem + ".FMB"); // Windows ignores the case of the name.
				if (FileAccess::exists(fmb)) {
					fmbs.push_back(fmb);
					break;
				}
			}
		}
	}
	EDF6NativeMapContext3D *view = memnew(EDF6NativeMapContext3D);
	view->set_name("EDF6MapView");
	view->set_map_family(p_workspace.map_family);
	view->set_mac_path(mac);
	view->set_rab_path(rab);
	view->set_fmb_paths(fmbs);
	view->set_meta(SNAME("edf6_lighting_only"), true); // Every reader of map contexts skips it.
	p_scene_root->add_child(view, false, Node::INTERNAL_MODE_BACK); // Builds the picture on entering the tree.
}

// IG_BASE502 has a rectangular hole (picture and collision) that every mission of the game closes with this
// object at the map's own point; without it a mission on the map, or on a copy, has the hole.
void EDF6MissionStudioEditorPlugin::_studio_add_map_support(EDF6MissionProject3D *p_mission, Node *p_scene_root, const String &p_mac_path) {
	const String point = String::utf8("Mapバルガ");
	Vector3 position, direction;
	Node *entities = p_mission->get_node_or_null(NodePath("Entities"));
	if (!entities || p_mac_path.is_empty() || !_studio_mac_spawn(p_mac_path, point, position, direction)) {
		return;
	}
	EDF6MissionEntity3D *cover = memnew(EDF6MissionEntity3D);
	cover->set_name("Base Hatch Cover");
	cover->set_entity_id("map_base_hatch");
	cover->set_entity_type("neutral");
	cover->set_rmpa_name(point);
	cover->set_resource_path("app:/object/ev605_bargabase.sgo");
	cover->set_count(1);
	cover->set_hp_scale(1.0f);
	cover->set_active(true);
	cover->set_position(position);
	cover->set_rmpa_use_exact_p2_offset(true);
	cover->set_rmpa_p2_offset(direction);
	entities->add_child(cover);
	cover->set_owner(p_scene_root);
	// Created as the mission starts, before anything else.
	const TypedArray<Node> events = p_mission->find_children("*", "EDF6MissionEvent", true, false);
	for (int i = 0; i < events.size(); i++) {
		EDF6MissionEvent *event = Object::cast_to<EDF6MissionEvent>(events[i]);
		if (event->get_event_id() != p_mission->get_start_event_id()) {
			continue;
		}
		EDF6MissionAction *create = memnew(EDF6MissionAction);
		create->set_name("Create Base Hatch Cover");
		create->set_action_type("spawn_entity");
		create->set_entity_ref("map_base_hatch");
		event->add_child(create);
		event->move_child(create, 0);
		create->set_owner(p_scene_root);
	}
}

void EDF6MissionStudioEditorPlugin::_studio_mission_chosen(const String &p_kind, const String &p_value, bool p_bundle) {
	if (p_kind == "scene") {
		EditorInterface::get_singleton()->open_scene_from_path(p_value);
		_studio_set_mode("MISSION");
	} else if (p_kind == "vanilla") {
		_open_vanilla_mission_dialog();
	} else if (p_kind == "copy") {
		studio_new_mission_on_copy(p_value, p_bundle);
	} else if (p_kind == "game") {
		_studio_new_mission(p_value, String(), p_bundle);
	}
}

void EDF6MissionStudioEditorPlugin::studio_new_mission_on_copy(const String &p_dir, bool p_bundle) {
	EDF6MapToolsWorkspace::Workspace ws;
	{
		EDF6Progress::Scope progress("New mission");
		EDF6Progress::phase("Checking the map copy", 0.0f, 1.0f);
		EDF6Progress::run("Checking the map copy", [&]() { ws = EDF6MapToolsWorkspace::load_and_verify(p_dir); });
	}
	if (!ws.valid) {
		EditorNode::get_singleton()->show_warning("This folder is not a complete map copy:\n" + p_dir + "\n\n" + ws.error);
		return;
	}
	_studio_new_mission(ws.map_family, ws.manifest_path, p_bundle);
}

void EDF6MissionStudioEditorPlugin::_studio_new_mission(const String &p_family, const String &p_manifest, bool p_bundle) {
	EditorInterface *editor = EditorInterface::get_singleton();
	DirAccess::make_dir_recursive_absolute(ProjectSettings::get_singleton()->globalize_path(MISSIONS_DIR));
	String scene_path;
	for (int i = 1; scene_path.is_empty() || FileAccess::exists(scene_path); i++) {
		scene_path = String(MISSIONS_DIR).path_join(p_family + vformat("_mission_%02d.tscn", i));
	}
	{
		Node3D *scene_root = memnew(Node3D);
		scene_root->set_name(scene_path.get_file().get_basename());
		Ref<PackedScene> packed;
		packed.instantiate();
		Error err = packed->pack(scene_root);
		memdelete(scene_root);
		if (err == OK) {
			err = ResourceSaver::save(packed, scene_path);
		}
		if (err != OK) {
			EditorNode::get_singleton()->show_warning("The mission scene could not be created:\n" + scene_path);
			return;
		}
	}
	editor->open_scene_from_path(scene_path);
	Node *root = editor->get_edited_scene_root();
	if (!root || root->get_scene_file_path() != scene_path) {
		EditorNode::get_singleton()->show_warning("The mission scene could not be opened:\n" + scene_path);
		return;
	}
	studio_mode = "MISSION"; // An empty 3D scene keeps the mode.
	editor->set_main_screen_editor("3D");
	if (p_manifest.is_empty()) {
		const int index = vanilla_map_families.find(p_family);
		if (index >= 0 && vanilla_map_family_option) {
			vanilla_map_family_option->select(index);
			_open_indexed_native_edf6_map();
		}
	} else {
		EDF6Progress::Scope progress("New mission");
		EDF6Progress::phase("Loading the map copy", 0.0f, 1.0f);
		_open_maptools_workspace(p_manifest, true, nullptr);
	}
	root = editor->get_edited_scene_root();
	create_mission_from_bundle_selection = false;
	_create_full_mission_project();
	EDF6MissionProject3D *mission = _find_full_mission_project(root);
	if (!mission) {
		EditorNode::get_singleton()->show_warning("The mission was not created. The empty scene " + scene_path + " stays.\n\n" + (status_label ? status_label->get_text() : String()));
		return;
	}
	if (p_manifest.is_empty()) {
		EDF6NativeMapContext3D *context = Object::cast_to<EDF6NativeMapContext3D>(_find_native_map_context(root));
		Vector3 spawn;
		Vector3 direction;
		if (context && _studio_mac_spawn(context->get_mac_path(), String(), spawn, direction)) {
			const TypedArray<Node> starts = mission->find_children("*", "EDF6MissionPlayerStart3D", true, false);
			const TypedArray<Node> entities = mission->find_children("*", "EDF6MissionEntity3D", true, false);
			if (!starts.is_empty()) {
				Object::cast_to<Node3D>(starts[0])->set_position(spawn);
			}
			if (!entities.is_empty()) {
				Object::cast_to<Node3D>(entities[0])->set_position(spawn + Vector3(30, 0, 0));
			}
		}
	}
	bool start_is_open = true;
	{
		// A spawn point of the map can lie under the terrain of its copy (the
		// IG_HEIGEN507 point has y = 0 under a hill) or inside a building: stand the
		// player start and the first group where they can walk.
		EDF6StartGround ground(root);
		const TypedArray<Node> starts = mission->find_children("*", "EDF6MissionPlayerStart3D", true, false);
		const TypedArray<Node> entities = mission->find_children("*", "EDF6MissionEntity3D", true, false);
		Node3D *start = starts.is_empty() ? nullptr : Object::cast_to<Node3D>(starts[0]);
		Node3D *group = entities.is_empty() ? nullptr : Object::cast_to<Node3D>(entities[0]);
		if (start) {
			const Vector3 before = start->get_global_position();
			start_is_open = ground.settle(start);
			if (group) {
				group->set_global_position(group->get_global_position() + start->get_global_position() - before);
			}
		}
		if (group && !(start && ground.settle_in_cave(start->get_global_position(), group))) {
			ground.settle(group);
		}
	}
	{
		String mac;
		if (EDF6NativeMapContext3D *context = Object::cast_to<EDF6NativeMapContext3D>(_find_native_map_context(root))) {
			mac = context->get_mac_path();
		} else if (!p_manifest.is_empty()) {
			mac = p_manifest.get_base_dir().path_join(p_family + ".MAC");
		}
		_studio_add_map_support(mission, root, mac);
	}
	editor->save_scene();
	studio_last_mission_scene = scene_path;
	String report = "Mission scene: " + scene_path + "\nMap: " + p_family + "\n";
	if (p_bundle) {
		const String error = _studio_mission_to_bundle(mission, p_family, p_manifest);
		if (error.is_empty()) {
			report += "Bundle: " + selected_bundle_project_path + "\n";
		} else {
			report += "\nNot added to a Bundle: " + error + "\n";
		}
	}
	_studio_set_mode("MISSION");
	// Start looking at the player instead of from the scene origin, which is
	// often under the terrain of a game map.
	{
		const TypedArray<Node> starts = mission->find_children("*", "EDF6MissionPlayerStart3D", true, false);
		Node *start = starts.is_empty() ? nullptr : Object::cast_to<Node>(starts[0]);
		Node3DEditor *spatial = Node3DEditor::get_singleton();
		Node3DEditorViewport *viewport = spatial ? spatial->get_editor_viewport(0) : nullptr;
		if (start && viewport && editor->get_selection()) {
			editor->get_selection()->clear();
			editor->get_selection()->add_node(start);
			viewport->focus_selection();
			clear_view_of_ground(viewport->get_camera_3d()->get_instance_id());
		}
	}
	if (!start_is_open) {
		report += "\nThe player start may be inside a building and no free place was found near it: check it and move it.\n";
	}
	report += "\nIt has a player start, one group of ten ants and \"all enemies destroyed\" as its end.\n\n"
			  "To play it: place what you need, save, then in Bundle mode Validate Bundle and Publish Bundle, then Stage Test.";
	AcceptDialog *done = memnew(AcceptDialog);
	done->set_title("Mission created");
	done->set_text(report);
	done->set_autowrap(true);
	done->set_min_size(Size2i(620, 0));
	done->connect(SceneStringName(confirmed), callable_mp((Node *)done, &Node::queue_free));
	done->connect("canceled", callable_mp((Node *)done, &Node::queue_free));
	EditorNode::get_singleton()->get_gui_base()->add_child(done);
	done->popup_centered();
}

String EDF6MissionStudioEditorPlugin::_studio_mission_to_bundle(EDF6MissionProject3D *p_mission, const String &p_family, const String &p_manifest) {
	if (!bundle_project_loaded) {
		const String path = _studio_mission_bundle_path(p_family);
		if (path.is_empty()) {
			return "the project has no output folder (EDF6 > Start Page).";
		}
		if (FileAccess::exists(path)) {
			_bundle_open_selected(path);
		} else {
			_bundle_create_selected(path);
		}
		if (!bundle_project_loaded) {
			return status_label ? status_label->get_text() : path;
		}
	}
	HashSet<String> used;
	int before = 0;
	for (const EDF6BundleProject::LogicalPack &pack : bundle_project.packs) {
		for (const EDF6BundleProject::MissionRef &ref : pack.missions) {
			used.insert(ref.id.to_lower());
			before++;
		}
	}
	if (used.has(p_mission->get_mission_id().to_lower())) {
		for (int i = 1; i <= 999; i++) {
			const String id = vformat("MISSION_%03d", i);
			if (!used.has(id.to_lower())) {
				p_mission->set_mission_id(id);
				p_mission->set_target_slot(vformat("M%03d", i));
				break;
			}
		}
	}
	if (!p_manifest.is_empty()) {
		if (bundle_asset_distribution) {
			bundle_asset_distribution->select(int(EDF6BundleProject::ASSET_BUNDLE_OVERRIDE));
		}
		_bundle_add_map_workspace_selected(p_manifest);
		bool registered = false;
		for (const BundleMapWorkspaceRef &ref : bundle_map_workspaces) {
			registered = registered || ref.map_family == p_family;
		}
		if (!registered) {
			return status_label ? status_label->get_text() : String("the map copy was refused.");
		}
	}
	_bundle_add_current_mission();
	int after = 0;
	for (const EDF6BundleProject::LogicalPack &pack : bundle_project.packs) {
		after += pack.missions.size();
	}
	return after > before ? String() : (status_label ? status_label->get_text() : String("the mission was refused."));
}
