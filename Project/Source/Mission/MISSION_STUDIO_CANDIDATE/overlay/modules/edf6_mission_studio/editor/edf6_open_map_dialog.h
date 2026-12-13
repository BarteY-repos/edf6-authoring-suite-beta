#pragma once

#ifdef TOOLS_ENABLED

#include "scene/gui/dialogs.h"

class ItemList;
class Label;
class LineEdit;

// The maps of the game, with a search field. Emits "map_chosen" with the map name.
class EDF6OpenMapDialog : public ConfirmationDialog {
	GDCLASS(EDF6OpenMapDialog, ConfirmationDialog);

	PackedStringArray maps;
	LineEdit *search = nullptr;
	ItemList *list = nullptr;
	Label *count = nullptr;

	void _filter(const String &p_text);
	void _choose();
	void _activated(int p_index);

protected:
	static void _bind_methods();

public:
	void open(const PackedStringArray &p_maps);
	EDF6OpenMapDialog();
};

#endif // TOOLS_ENABLED
