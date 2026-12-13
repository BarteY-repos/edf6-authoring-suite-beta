#ifdef TOOLS_ENABLED

#include "edf6_new_mission_dialog.h"

#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "editor/themes/editor_scale.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/check_box.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/item_list.h"
#include "scene/gui/label.h"

void EDF6NewMissionDialog::_choose() {
	const PackedInt32Array selected = list->get_selected_items();
	if (selected.is_empty()) {
		return;
	}
	const Choice choice = choices[selected[0]];
	hide();
	emit_signal(SNAME("mission_chosen"), choice.kind, choice.value, bundle->is_pressed());
}

void EDF6NewMissionDialog::_activated(int p_index) {
	_choose();
}

void EDF6NewMissionDialog::_custom(const StringName &p_action) {
	if (p_action == SNAME("folder")) {
		folder->popup_centered_ratio(0.6);
		return;
	}
	hide();
	emit_signal(SNAME("mission_chosen"), String(p_action), String(), bundle->is_pressed());
}

void EDF6NewMissionDialog::_folder_picked(const String &p_dir) {
	hide();
	emit_signal(SNAME("mission_chosen"), "copy", p_dir, bundle->is_pressed());
}

void EDF6NewMissionDialog::open(const Vector<Choice> &p_choices, const String &p_note, const String &p_bundle, const String &p_start_dir) {
	set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED); // Not in the constructor: these need the theme.
	set_title("Mission");
	set_ok_button_text("Open or Create");
	choices = p_choices;
	note->set_text(p_note);
	bundle->set_text("Add a new mission and its map to the Bundle " + p_bundle + " (needed to test it in the game)");
	list->clear();
	for (const Choice &choice : choices) {
		list->add_item(choice.text);
	}
	if (!choices.is_empty()) {
		list->select(0);
	}
	get_ok_button()->set_disabled(choices.is_empty());
	if (!p_start_dir.is_empty()) {
		folder->set_current_dir(p_start_dir);
	}
	popup_centered(Size2(640, 460) * EDSCALE);
}

void EDF6NewMissionDialog::_bind_methods() {
	ADD_SIGNAL(MethodInfo("mission_chosen", PropertyInfo(Variant::STRING, "kind"), PropertyInfo(Variant::STRING, "value"), PropertyInfo(Variant::BOOL, "bundle")));
}

EDF6NewMissionDialog::EDF6NewMissionDialog() {
	VBoxContainer *column = memnew(VBoxContainer);
	add_child(column);
	note = memnew(Label);
	note->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	note->set_custom_minimum_size(Size2(600, 0) * EDSCALE);
	column->add_child(note);
	list = memnew(ItemList);
	list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	list->set_custom_minimum_size(Size2(0, 240) * EDSCALE);
	list->connect("item_activated", callable_mp(this, &EDF6NewMissionDialog::_activated));
	column->add_child(list);
	bundle = memnew(CheckBox);
	bundle->set_pressed(true);
	column->add_child(bundle);
	folder = memnew(FileDialog);
	folder->set_file_mode(FileDialog::FILE_MODE_OPEN_DIR);
	folder->set_access(FileDialog::ACCESS_FILESYSTEM);
	folder->connect("dir_selected", callable_mp(this, &EDF6NewMissionDialog::_folder_picked));
	add_child(folder);
	add_button("Map Copy Folder...", false, "folder");
	add_button("Open Game Mission...", false, "vanilla");
	connect("custom_action", callable_mp(this, &EDF6NewMissionDialog::_custom));
	connect(SceneStringName(confirmed), callable_mp(this, &EDF6NewMissionDialog::_choose));
}

#endif // TOOLS_ENABLED
