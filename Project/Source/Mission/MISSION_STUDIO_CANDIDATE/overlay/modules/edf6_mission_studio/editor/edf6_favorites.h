#pragma once
#include "core/object/callable_mp.h"
#include "core/io/config_file.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/item_list.h"
#include "scene/gui/line_edit.h"

// Keep favorites separate from the Bundle and from the original list metadata.
class EDF6Favorites : public HBoxContainer {
    ItemList *items = nullptr;
    LineEdit *filter = nullptr;
    Button *toggle = nullptr;
    static constexpr const char *path = "user://edf6_favorites.cfg";

    static PackedStringArray &keys() {
        static PackedStringArray saved = []() {
            Ref<ConfigFile> config;
            config.instantiate();
            if (config->load(path) != OK) return PackedStringArray();
            return PackedStringArray(config->get_value("library", "keys", PackedStringArray()));
        }();
        return saved;
    }

    void _refresh() {
        filter->emit_signal(SNAME("text_changed"), filter->get_text());
    }

    void _filter(bool p_enabled) {
        items->set_meta("edf6_favorites_only", p_enabled);
        _refresh();
    }

    void _toggle() {
        const PackedInt32Array selected = items->get_selected_items();
        if (selected.is_empty()) {
            toggle->set_text("Select an item first");
            return;
        }
        PackedStringArray changed = keys();
        const PackedStringArray material_keys = items->get_meta("edf6_material_keys", PackedStringArray());
        for (int i : selected) {
            String key;
            if (items->has_meta("edf6_models")) key = "model/" + items->get_item_text(i).to_lower();
            else if (items->has_meta("edf6_material_keys")) {
                if (i >= material_keys.size()) continue;
                key = material_keys[i];
            } else key = items->get_item_metadata(i);
            if (key.is_empty()) continue;
            const int pos = changed.find(key);
            if (pos >= 0) changed.remove_at(pos);
            else changed.push_back(key);
        }
        Ref<ConfigFile> config;
        config.instantiate();
        config->set_value("library", "keys", changed);
        if (config->save(path) != OK) {
            toggle->set_text("Save failed - retry");
            return;
        }
        keys() = changed;
        toggle->set_text("Toggle favorite");
        _refresh();
    }

public:
    static bool visible(ItemList *p_items, const String &p_key) {
        return !bool(p_items->get_meta("edf6_favorites_only", false)) || keys().has(p_key);
    }
    static String label(const String &p_key) { return keys().has(p_key) ? "[*] " : ""; }
    static void attach(Control *p_parent, ItemList *p_items, LineEdit *p_filter) {
        EDF6Favorites *bar = memnew(EDF6Favorites);
        bar->items = p_items;
        bar->filter = p_filter;
        bar->toggle = memnew(Button);
        bar->toggle->set_text("Toggle favorite");
        bar->toggle->connect(SNAME("pressed"), callable_mp(bar, &EDF6Favorites::_toggle));
        bar->add_child(bar->toggle);
        Button *only = memnew(Button);
        only->set_text("Favorites only");
        only->set_toggle_mode(true);
        only->connect(SNAME("toggled"), callable_mp(bar, &EDF6Favorites::_filter));
        bar->add_child(only);
        p_parent->add_child(bar);
    }
};
