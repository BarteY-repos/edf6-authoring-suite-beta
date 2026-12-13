#pragma once

#ifdef TOOLS_ENABLED

#include "scene/gui/dialogs.h"

class FileDialog;
class SpinBox;
class ItemList;
class Label;
class LineEdit;

// Terrain materials of every game map (native_field_materials.py reads the archives once and keeps the list and
// the pictures in the shared game map folder). Emits "materials_chosen" with an Array of {"family", "fmb", "index"}.
class EDF6TerrainMaterialDialog : public ConfirmationDialog {
	GDCLASS(EDF6TerrainMaterialDialog, ConfirmationDialog);

	Array materials;
	HashMap<String, Ref<Texture2D>> pictures;
	LineEdit *search = nullptr;
	ItemList *list = nullptr;
	Label *count = nullptr;
	FileDialog *color_picker = nullptr;
	FileDialog *normal_picker = nullptr;
	String authored_color;
	SpinBox *authored_scale = nullptr;
	void _choose_authored();
	void _color_selected(const String &p_path);
	void _normal_selected(const String &p_path);

	void _filter(const String &p_text);
	void _choose();
	void _activated(int p_index);

protected:
	static void _bind_methods();

public:
	static String folder();
	static String title(const Dictionary &p_material);
	// Reads the game the first time (about two minutes).
	bool load_catalog(String &r_error);
	Array get_materials() const { return materials; }
	void open();
	EDF6TerrainMaterialDialog();
};

#endif // TOOLS_ENABLED
