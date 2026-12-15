#pragma once

#ifdef TOOLS_ENABLED

#include "scene/gui/dialogs.h"

class FileDialog;
class Label;
class LineEdit;
class OptionButton;
class SpinBox;

// New Map dialog (§2.3): creates an empty IG_* family in the game layout and opens it editable.
class EDF6NewMapDialog : public ConfirmationDialog {
	GDCLASS(EDF6NewMapDialog, ConfirmationDialog);

	LineEdit *family_edit = nullptr;
	OptionButton *kind_option = nullptr;
	SpinBox *size_spin = nullptr;
	OptionButton *step_option = nullptr;
	OptionButton *material_option = nullptr;
	OptionButton *weather_option = nullptr;
	FileDialog *weather_mae_dialog = nullptr;
	String external_weather_mae;
	OptionButton *surroundings_option = nullptr;
	OptionButton *vegetation_option = nullptr;
	SpinBox *vegetation_density_spin = nullptr;
	// Cave layout (native_cave_layout.generate_layout): a chain of halls joined by tunnels.
	SpinBox *cave_halls_spin = nullptr;
	SpinBox *cave_radius_spin = nullptr;
	SpinBox *cave_height_spin = nullptr;
	SpinBox *cave_tunnel_spin = nullptr;
	SpinBox *cave_roughness_spin = nullptr;
	SpinBox *cave_waves_spin = nullptr;
	SpinBox *cave_seed_spin = nullptr;
	SpinBox *cave_rocks_spin = nullptr;
	Vector<Control *> surface_rows;
	Vector<Control *> cave_rows;
	Label *error_label = nullptr;

	Array material_items;
	Array weather_items;
	PackedStringArray map_items;
	PackedStringArray vegetation_items;
	bool options_loaded = false;

	void _populate_defaults();
	void _load_game_options();
	void _confirmed();
	void _kind_changed(int p_index);
	void _choose_weather_mae();
	void _weather_mae_selected(const String &p_path);

protected:
	static void _bind_methods();

public:
	void open(const String &p_suggested_family = String());
	EDF6NewMapDialog();
};

#endif // TOOLS_ENABLED
