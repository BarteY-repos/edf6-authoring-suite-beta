#pragma once

#ifdef TOOLS_ENABLED

#include "../core/edf6_rab_core.h"
#include "../core/edf6_static_map_core.h"
#include "../core/edf6_texture_edit_core.h"
#include "core/templates/hash_set.h"
#include "editor/plugins/editor_plugin.h"

class AcceptDialog;
class EDF6MapObject3D;
class EDF6MapProject3D;
class FileDialog;
class Label;
class LineEdit;
class Button;
class OptionButton;
class ShaderMaterial;
class VBoxContainer;

// NB-3.4: material values and textures of an editable native map scene. A model and a texture
// belong to the whole map copy: every object that uses them changes. The scene keeps only what
// changed (meta `edf6_native_material_edits_v1`: "parameters" {"mdb|material|name": floats} and
// "textures" {"entry|layer": {"image", "sha256"}}); the map files are read only. Build Map Copy
// writes the changes with native_rab_edits.py.
class EDF6NativeMaterialEditor : public EditorPlugin {
	GDCLASS(EDF6NativeMaterialEditor, EditorPlugin);

	static EDF6NativeMaterialEditor *singleton;

	struct Target {
		Ref<ShaderMaterial> material;
		int surface = 0;
	};

	ObjectID session_root;
	Vector<uint8_t> rab;
	EDF6RabCore::FileInfo info;
	HashMap<String, int> entry_by_name; // lower case
	HashMap<String, int> model_by_stem; // lower case, -2 = ambiguous
	HashMap<String, String> tree_models; // "<name>.trb" -> model stem
	HashMap<String, Vector<String>> texture_users; // texture entry -> model stems; filled when first needed
	bool users_known = false;
	HashMap<String, LocalVector<Target>> targets; // model stem -> materials in the scene
	bool targets_known = false;
	HashMap<String, Vector<uint8_t>> payloads; // "entry|layer|sha256"

	AcceptDialog *dialog = nullptr;
	OptionButton *material_option = nullptr;
	Label *shared_label = nullptr;
	VBoxContainer *rows = nullptr;
	FileDialog *open_dialog = nullptr;
	FileDialog *save_dialog = nullptr;
	struct Choice {
		String model; // entry name
		int material = 0;
	};
	LocalVector<Choice> choices;
	String pending_entry;
	int pending_layer = 0;

	ObjectID focused;
	LineEdit *variant_name = nullptr;
	Button *release_variant = nullptr;
	Button *prune = nullptr;
	bool _missing(bool apply);
	void _clear_missing();
	String _scope(EDF6MapProject3D *root) const;
	Dictionary _current(EDF6MapProject3D *root) const;
	void _new_variant(bool selection);
	void _release_variant();
	void _preview_variants(EDF6MapProject3D *root, const Dictionary &before, const Dictionary &after);
	static EDF6MapProject3D *_edited_root();
	bool _open(EDF6MapProject3D *p_root, String &r_error);
	void _close();
	Vector<uint8_t> _decode(int p_entry);
	EDF6StaticMapCore::MdbBuildResult _tables(const String &p_stem);
	String _model_stem(EDF6MapObject3D *p_object, Node *p_mesh) const;
	void _find_targets();
	void _find_users();
	static int _field_layers(Node *p_root, const String &p_entry, LocalVector<Node3D *> &r_fields, bool &r_normal);
	Vector<uint8_t> _payload(const String &p_entry, int p_layer, const Dictionary &p_edit, String &r_error);
	Vector<uint8_t> _texture_bytes(const String &p_entry, const Dictionary &p_textures, String &r_error);
	void _refresh_model(const String &p_stem, const Dictionary &p_edits, bool p_textures, const LocalVector<Target> *p_local = nullptr);
	void _refresh_field(Node *p_root, const String &p_entry, int p_layer, const Dictionary &p_textures);
	void _refresh(EDF6MapProject3D *p_root, const Dictionary &p_before, const Dictionary &p_after, bool p_fields);
	void _apply_saved(ObjectID p_root);
	void _commit(EDF6MapProject3D *p_root, const String &p_name, const Dictionary &p_edits, bool p_merge);
	static String _parameter_key(const String &p_model, int p_material, const String &p_name);

	void _fill_rows();
	void _material_selected(int p_index);
	void _value_changed(double p_value, const String &p_name, int p_component);
	void _reset_parameter(const String &p_name);
	void _replace_pressed(const String &p_entry, int p_layer);
	void _save_pressed(const String &p_entry, int p_layer);
	void _reset_texture(const String &p_entry, int p_layer);
	void _open_selected(const String &p_path);
	void _save_selected(const String &p_path);
	void _report(const String &p_error);

protected:
	static void _bind_methods();

public:
	static EDF6NativeMaterialEditor *get_singleton() { return singleton; }

	// The whole edit state of a scene; used by Undo and Redo.
	void set_edits(Object *p_root, const Dictionary &p_edits);
	void open_for_object(ObjectID p_object);
	void open_selection();
	bool create_variant(const String &p_name, const Array &p_objects);
	bool export_edits(const String &p_base);
	Array list_materials(Object *p_object); // [{model, material, shader, parameters, textures}]
	bool set_parameter(const String &p_model, int p_material, const String &p_name, const PackedFloat32Array &p_values);
	bool replace_texture(const String &p_entry, int p_layer, const String &p_image);
	bool reset_texture(const String &p_entry, int p_layer);
	bool save_texture(const String &p_entry, int p_layer, const String &p_png);
	// Terrain: asks for a file. `p_normal` = the normal texture instead of the colour texture.
	void replace_field_texture(Node3D *p_field, int p_layer, bool p_normal);
	void save_field_texture(Node3D *p_field, int p_layer, bool p_normal);
	void reset_field_texture(Node3D *p_field, int p_layer, bool p_normal);

	static bool write_edits(Node *p_root, const String &p_base, List<String> &r_args, String &r_error, const Dictionary &p_placements);

	virtual void edited_scene_changed() override;
	virtual String get_plugin_name() const override { return "EDF6 Native Materials"; }
	virtual bool handles(Object *p_object) const override { return false; }

	EDF6NativeMaterialEditor();
	~EDF6NativeMaterialEditor() override;
};

#endif // TOOLS_ENABLED
