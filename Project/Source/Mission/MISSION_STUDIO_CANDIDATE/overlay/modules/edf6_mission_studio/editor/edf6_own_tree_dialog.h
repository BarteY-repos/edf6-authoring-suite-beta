#pragma once

#ifdef TOOLS_ENABLED

#include "scene/gui/dialogs.h"

class Button;
class FileDialog;
class GridContainer;
class Label;
class LineEdit;
class OptionButton;
class SpinBox;

// Own Tree: a tree modelled outside the game becomes a species of Paint Vegetation (native_field_own_trees.py).
// The window shows what the tool worked out from the model; nothing has to be filled in but a name and the model.
class EDF6OwnTreeDialog : public ConfirmationDialog {
	GDCLASS(EDF6OwnTreeDialog, ConfirmationDialog);

	OptionButton *known_option = nullptr;
	Button *remove_button = nullptr;
	LineEdit *name_edit = nullptr;
	LineEdit *model_edit = nullptr;
	LineEdit *stump_edit = nullptr;
	GridContainer *pictures = nullptr;
	Label *found_label = nullptr;
	SpinBox *height_spin = nullptr;
	SpinBox *trunk_width_spin = nullptr;
	SpinBox *trunk_height_spin = nullptr;
	SpinBox *view_spin = nullptr;
	Label *error_label = nullptr;
	FileDialog *picker = nullptr;
	ConfirmationDialog *remove_confirm = nullptr;
	ObjectID pick_target;

	struct Material {
		String name;
		LineEdit *colour = nullptr;
		LineEdit *normal = nullptr;
	};
	LocalVector<Material> materials;
	String read_model; // what the rows and numbers below were read from
	String read_stump;
	double model_height = 0.0;
	double made_width = 0.0;
	double made_trunk = 0.0;
	double made_view = 0.0;
	bool filling = false;

	LineEdit *_path_row(Control *p_parent, const String &p_hint, const char *p_kind);
	void _browse(ObjectID p_target, const String &p_kind);
	void _picked(const String &p_path);
	bool _read(bool p_quiet);
	void _height_changed(double p_value);
	void _known_selected(int p_index);
	void _remove_pressed();
	void _remove_confirmed();
	void _confirmed();
	void _show_error(const String &p_text);
	static bool _tool_picture(const String &p_path, const String &p_folder, String &r_path, String &r_error);
	Dictionary _spec() const;

protected:
	static void _bind_methods();

public:
	// Own trees of the open map, as BUILD_REPORT.json lists them.
	void open(const Array &p_known);
	// The same as choosing a model, for probes: reads it and fills the window.
	bool choose(const String &p_name, const String &p_model, const String &p_stump);
	EDF6OwnTreeDialog();
};

#endif // TOOLS_ENABLED
