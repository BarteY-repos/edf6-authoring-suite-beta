#pragma once

#ifdef TOOLS_ENABLED

#include "scene/gui/dialogs.h"

class CheckBox;
class FileDialog;
class ItemList;
class Label;

// What to play on: an existing mission scene, a built map copy or a map of the game.
class EDF6NewMissionDialog : public ConfirmationDialog {
	GDCLASS(EDF6NewMissionDialog, ConfirmationDialog);

public:
	struct Choice {
		String text;
		String kind; // "scene", "copy" or "game"
		String value;
	};

private:
	Vector<Choice> choices;
	Label *note = nullptr;
	ItemList *list = nullptr;
	CheckBox *bundle = nullptr;
	FileDialog *folder = nullptr;

	void _choose();
	void _activated(int p_index);
	void _custom(const StringName &p_action);
	void _folder_picked(const String &p_dir);

protected:
	static void _bind_methods();

public:
	void open(const Vector<Choice> &p_choices, const String &p_note, const String &p_bundle, const String &p_start_dir);
	EDF6NewMissionDialog();
};

#endif // TOOLS_ENABLED
