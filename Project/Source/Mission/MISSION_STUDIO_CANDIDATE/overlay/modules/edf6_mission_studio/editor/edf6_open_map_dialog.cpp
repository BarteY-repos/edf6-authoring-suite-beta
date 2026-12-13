#include "edf6_open_map_dialog.h"

#ifdef TOOLS_ENABLED

#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "editor/themes/editor_scale.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/item_list.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"

void EDF6OpenMapDialog::_filter(const String &p_text) {
	const PackedStringArray words = p_text.strip_edges().to_lower().split(" ", false);
	list->clear();
	for (const String &map : maps) {
		bool fits = true;
		for (const String &word : words) {
			fits = fits && map.to_lower().contains(word);
		}
		if (fits) {
			list->add_item(map);
		}
	}
	if (list->get_item_count() > 0) {
		list->select(0);
	}
	count->set_text(vformat("%d of %d maps", list->get_item_count(), maps.size()));
	get_ok_button()->set_disabled(list->get_item_count() == 0);
}

void EDF6OpenMapDialog::_choose() {
	const PackedInt32Array selected = list->get_selected_items();
	if (selected.is_empty()) {
		return;
	}
	hide();
	emit_signal(SNAME("map_chosen"), list->get_item_text(selected[0]));
}

void EDF6OpenMapDialog::_activated(int p_index) {
	_choose();
}

void EDF6OpenMapDialog::open(const PackedStringArray &p_maps) {
	set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED); // Not in the constructor: these need the theme.
	set_title("Open Game Map");
	set_ok_button_text("Open");
	maps = p_maps;
	search->clear();
	_filter(String());
	popup_centered(Size2(460, 560) * EDSCALE);
	search->grab_focus();
}

void EDF6OpenMapDialog::_bind_methods() {
	ADD_SIGNAL(MethodInfo("map_chosen", PropertyInfo(Variant::STRING, "map")));
}

EDF6OpenMapDialog::EDF6OpenMapDialog() {
	VBoxContainer *column = memnew(VBoxContainer);
	add_child(column);
	search = memnew(LineEdit);
	search->set_placeholder("Search maps");
	search->set_clear_button_enabled(true);
	search->connect(SceneStringName(text_changed), callable_mp(this, &EDF6OpenMapDialog::_filter));
	column->add_child(search);
	list = memnew(ItemList);
	list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	list->set_custom_minimum_size(Size2(400, 400) * EDSCALE);
	list->connect("item_activated", callable_mp(this, &EDF6OpenMapDialog::_activated));
	column->add_child(list);
	count = memnew(Label);
	count->set_self_modulate(Color(1, 1, 1, 0.6));
	column->add_child(count);
	register_text_enter(search);
	connect(SceneStringName(confirmed), callable_mp(this, &EDF6OpenMapDialog::_choose));
}

#endif // TOOLS_ENABLED
