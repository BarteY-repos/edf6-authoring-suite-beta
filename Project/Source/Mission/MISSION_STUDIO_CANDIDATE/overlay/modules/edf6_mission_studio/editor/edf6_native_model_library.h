#pragma once

#ifdef TOOLS_ENABLED

#include "editor/plugins/editor_plugin.h"

class EDF6MapObject3D;
class EDF6MapProject3D;

// Every placeable model of every game map, usable in any editable native map scene and in new maps. The list and the
// preview of one model come from native_foreign_models.py, which reads the game archives and never
// writes to them. A placed model is an EDF6MapObject3D with meta `edf6_foreign_model_v1` {"family",
// "index", "asset_name"}; Build Map Copy or Build Map adds it, with its textures, collision and NAV.
// Previews are kept in res://native_maps/_models.
class EDF6NativeModelLibrary : public EditorPlugin {
	GDCLASS(EDF6NativeModelLibrary, EditorPlugin);

	static EDF6NativeModelLibrary *singleton;
	Array models;
	Dictionary local_sources;
	Dictionary local_catalog_paths;

	static bool _tools(String &r_python, String &r_script, String &r_game, String &r_error);
	static bool _run(const String &p_label, const List<String> &p_args, String &r_error, const String &p_tool = String());
	bool _build_preview(const String &p_family, int p_index, const String &p_folder, String &r_error);
	bool _verify_local_family(const String &p_family, String &r_error);
	EDF6MapObject3D *_make(EDF6MapProject3D *p_root, const String &p_family, int p_index, const String &p_name, String &r_error);
	static Vector3 _place_in_view(EDF6MapProject3D *p_root);
	static Node3D *_home(EDF6MapProject3D *p_root);
	EDF6MapObject3D *_ghost() const;
	void _drop_ghost();
	void _put_ghost(bool p_again);

	ObjectID ghost_id;
	String ghost_family, ghost_name;
	int ghost_index = -1;
	uint64_t ghost_moved_msec = 0;
	bool ghost_release_pending = false;
	static void _own(Node *p_node, Node *p_owner, bool p_locked);

protected:
	void _notification(int p_what);
	static void _bind_methods();

public:
	static EDF6NativeModelLibrary *get_singleton() { return singleton; }
	// The editable copy of a game map, or the new map, of the edited scene.
	static EDF6MapProject3D *edited_map();
	// The nearest surface that the ray meets in the 3D view of this scene.
	static bool surface_under(Node *p_root, const Vector3 &p_origin, const Vector3 &p_direction, const Node *p_skip, Vector3 &r_point);
	static bool is_game_model(const Node *p_node);

	// [{"name", "maps": [{"family", "index", "count"}]}]; reads the game the first time.
	bool import_local_family(const String &p_mac, String &r_error);
	String local_catalog_path(const String &p_family) const;
	Array get_models(bool p_refresh, String &r_error);
	Array list_models(bool p_refresh = false);
	// Both return the new objects' count; the reason of a refusal is in `get_last_error`.
	int place(const String &p_family, int p_index, const String &p_name);
	int replace_selected(const String &p_family, int p_index, const String &p_name);
	int add_map_surroundings(const String &p_family);
	// The model follows the mouse over the map until a click puts it there or Esc cancels.
	bool begin_place(const String &p_family, int p_index, const String &p_name);
	bool is_placing() const { return ghost_id.is_valid() || ghost_release_pending; }
	virtual AfterGUIInput forward_3d_gui_input(Camera3D *p_camera, const Ref<InputEvent> &p_event) override;
	virtual void edited_scene_changed() override;

	// For a worker thread: both strings come from the main thread (get_tools).
	static bool get_tools(String &r_python, String &r_script, String &r_game, String &r_error) { return _tools(r_python, r_script, r_game, r_error); }
	// Another tool of the same folder, with the game folder as its last argument.
	static bool run_tool(const String &p_tool, const String &p_label, const List<String> &p_args, String &r_error) { return _run(p_label, p_args, r_error, p_tool); }
	String get_last_error() const { return last_error; }

	// Undo and Redo.
	void attach(Node *p_parent, Node *p_object);
	void detach(Node *p_object);

	static bool write_edits(EDF6MapProject3D *p_root, const Array &p_additions, const String &p_base, List<String> &r_args, String &r_error);

	virtual String get_plugin_name() const override { return "EDF6 Model Library"; }
	virtual bool handles(Object *p_object) const override { return false; }

	EDF6NativeModelLibrary();
	~EDF6NativeModelLibrary() override;

private:
	String last_error;
};

#endif // TOOLS_ENABLED
