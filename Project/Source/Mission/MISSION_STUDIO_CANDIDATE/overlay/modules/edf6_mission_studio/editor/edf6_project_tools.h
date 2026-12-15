#pragma once

#ifdef TOOLS_ENABLED

#include "core/templates/hash_set.h"
#include "core/variant/array.h"
#include "core/variant/dictionary.h"
#include "scene/main/node.h"

class AcceptDialog;
class Button;
class ConfirmationDialog;
class FileDialog;
class Image;
class ItemList;
class Label;
class LineEdit;
class SubViewport;
class Tree;

// Tools that work on the whole project or Bundle: mission order by drag, mission picture from the 3D view,
// Bundle check, campaign view, file overview, builds of several parts, project search, event templates and weather changes. They call the plugin's existing operations,
// so saving, validation and Undo stay the same.
class EDF6ProjectTools : public Node {
	GDCLASS(EDF6ProjectTools, Node);

	static EDF6ProjectTools *singleton;
	Tree *bundle_tree = nullptr;

	ObjectID picture_dialog;
	SubViewport *picture_view = nullptr;
	void _show_picture();
	void _picture_tick();
	void _picture_units(bool p_on);
	void _picture_save();

	Variant _drag(const Point2 &p_point, Tree *p_tree);
	bool _can_drop(const Point2 &p_point, const Variant &p_data, Tree *p_tree);
	void _drop(const Point2 &p_point, const Variant &p_data, Tree *p_tree);
	bool _drop_target(const Point2 &p_point, const Variant &p_data, const Tree *p_tree, int &r_pack, int &r_index) const;

	String _save_plugins(const Vector<String> &p_plugins, const String &p_action);
	static bool _game_files(HashSet<String> &r_files);
	void _show_check();

	String campaign_shown; // the Bundle as the campaign view shows it
	void _show_campaign();
	void _campaign_fill(Tree *p_tree, Label *p_text);
	void _campaign_tick(Tree *p_tree, Label *p_text);
	void _campaign_open(Tree *p_tree, AcceptDialog *p_dialog);

	void _show_files();
	void _unused_fill(Tree *p_tree, Label *p_text);
	void _unused_remove(Tree *p_tree, Label *p_text);

	void _show_plugins();
	void _plugins_fill(Tree *p_tree, Label *p_text, const String &p_message);
	void _plugins_add(const PackedStringArray &p_files, Tree *p_tree, Label *p_text);
	void _plugins_add_one(const String &p_file, Tree *p_tree, Label *p_text);
	void _plugins_remove(Tree *p_tree, Label *p_text);

	void _show_batch();
	void _batch_build(const String &p_folder, Tree *p_tree, Label *p_text);

	void _show_search();
	void _search_run(const String &p_text, ItemList *p_list, Label *p_count);
	void _search_open(int p_row, ItemList *p_list, AcceptDialog *p_dialog);
	void _search_select(const String &p_scene, const String &p_node, int p_tries);

	void _show_templates();
	void _templates_fill(ItemList *p_list);
	void _template_selected(int p_row, ItemList *p_list, Label *p_detail);
	void _template_insert(ItemList *p_list, AcceptDialog *p_dialog);
	void _template_insert_confirmed(const String &p_path);
	void _template_save(LineEdit *p_name, LineEdit *p_description, ItemList *p_list, Label *p_detail);
	void _template_delete(ItemList *p_list, Label *p_detail);

	ObjectID weather_node; // the event that gets the action, or the action being changed
	void _show_subtitles();
	void _subtitle_apply(ConfirmationDialog *p_dialog);
	void _show_weather();
	void _weather_effect(int p_index, ConfirmationDialog *p_dialog);
	void _weather_examples(ItemList *p_list);
	void _weather_example_chosen(int p_row, ItemList *p_list, ConfirmationDialog *p_dialog);
	void _weather_apply(ConfirmationDialog *p_dialog);

protected:
	static void _bind_methods();

public:
	static void attach(Node *p_owner, Tree *p_bundle_tree);
	// Opens the window of an EDF6 menu entry ("@tool_..."); false for any other entry.
	static bool run(const String &p_tool);

	// `p_to_index` is the place in the target pack's list as it is shown before the move.
	bool move_mission(int p_pack, int p_mission, int p_to_pack, int p_to_index);
	// Rows: file, line, node (path in the scene), property, text.
	Array find_in_project(const String &p_text) const;
	// "lines" for the window, "required", "installed", "too_old", "conflicts", "missing"; or "error".
	Dictionary check_bundle() const;
	// Every mission and the files it leads to. Rows: depth, text, path, state ("mission", "bundle", "game", "mods", "missing",
	// "unknown", "closed", "partly", "again", "cycle").
	Array dependency_rows() const;
	// Entries of the Bundle that no mission leads to. Rows: ids, name, files, bytes. "error" in the only row when it cannot be told.
	Array unused_rows() const;
	// Takes entries out of the Bundle (one Undo step); the files stay on the disk. Empty, or what went wrong.
	String remove_assets(const PackedStringArray &p_ids);
	// DLLs of the Bundle. Rows: name, path, bytes, needs, problem (the game would not start), warning.
	Array plugin_rows() const;
	// Adds DLLs or points an entry of the same file name to another file (one Undo step). Empty, or what went wrong.
	String add_plugins(const PackedStringArray &p_files);
	String remove_plugins(const PackedStringArray &p_names);
	// Packs and missions in order. Rows: kind, pack, mission, id, title, map, weather, description, picture, problems.
	Array campaign_rows() const;
	// Items: "pack" or "pack/mission". Each goes to its own folder in a new folder; rows: item, ok, text.
	Array build_batch(const PackedStringArray &p_items, const String &p_folder);
	// Writes a DDS next to the open mission and assigns it. Empty on error.
	String save_picture(const Ref<Image> &p_image, String &r_error);
	// IDs a template uses but does not bring.
	static PackedStringArray template_needs(const Dictionary &p_template);

	EDF6ProjectTools();
	~EDF6ProjectTools();
};

#endif // TOOLS_ENABLED
