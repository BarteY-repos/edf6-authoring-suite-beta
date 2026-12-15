#include "edf6_terrain_material_dialog.h"
#include "edf6_favorites.h"

#ifdef TOOLS_ENABLED

#include "core/config/project_settings.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/image.h"
#include "core/io/json.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "edf6_folders.h"
#include "edf6_native_model_library.h"
#include "edf6_progress.h"
#include "editor/themes/editor_scale.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/spin_box.h"
#include "scene/gui/item_list.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/resources/image_texture.h"

String EDF6TerrainMaterialDialog::folder() {
	const String maps = EDF6Folders::game_maps();
	return (maps.is_empty() ? ProjectSettings::get_singleton()->globalize_path("user://edf6_mission_studio") : maps).path_join("_terrain");
}

String EDF6TerrainMaterialDialog::title(const Dictionary &p_material) {
	if (p_material.has("authored")) {
		return p_material.get("name", String(Dictionary(p_material["authored"]).get("color", "")).get_file());
	}
	return vformat("%s %d", String(p_material.get("fmb", "")).get_basename().trim_prefix("IG_").trim_prefix("SK_IG_"), (int)p_material.get("index", 0));
}

bool EDF6TerrainMaterialDialog::load_catalog(String &r_error) {
	if (!materials.is_empty()) {
		return true;
	}
	const String path = folder().path_join("catalog.json");
	if (!FileAccess::exists(path)) {
		DirAccess::make_dir_recursive_absolute(folder());
		EDF6Progress::Scope progress("Terrain materials");
		EDF6Progress::phase("Reading the terrains of every map (once, about 2 minutes)", 0.0f, 1.0f);
		List<String> args;
		args.push_back("catalog");
		args.push_back("--output");
		args.push_back(folder());
		if (!EDF6NativeModelLibrary::run_tool("native_field_materials.py", "Reading the terrains of every map (once, about 2 minutes)", args, r_error)) {
			return false;
		}
	}
	const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(path));
	if (parsed.get_type() != Variant::DICTIONARY || String(Dictionary(parsed).get("schema", String())) != "edf6-native-field-material-catalog-v1") {
		r_error = "the list of terrain materials is damaged: " + path;
		return false;
	}
	materials = Dictionary(parsed).get("materials", Array());
	for (int i = 0; i < materials.size(); i++) {
		const String picture = Dictionary(materials[i]).get("thumbnail", "");
		Ref<Image> image;
		image.instantiate();
		if (!pictures.has(picture) && FileAccess::exists(folder().path_join(picture)) && image->load(folder().path_join(picture)) == OK) {
			pictures.insert(picture, ImageTexture::create_from_image(image));
		}
	}
	return true;
}

void EDF6TerrainMaterialDialog::_filter(const String &p_text) {
	PackedStringArray favorites;
	const PackedStringArray words = p_text.strip_edges().to_lower().split(" ", false);
	static const char *modes[] = { "projected from above", "projected from two sides", "projected from three sides (rock, cave)" };
	list->clear();
	for (int i = 0; i < materials.size(); i++) {
		const Dictionary material = materials[i];
		String maps;
		const Array users = material.get("maps", Array());
		for (int m = 0; m < users.size(); m++) {
			maps += (m ? ", " : "") + String(users[m]);
		}
		const String text = (title(material) + " " + maps).to_lower();
		bool fits = true;
		for (const String &word : words) {
			fits = fits && text.contains(word);
		}
		if (!fits) {
			continue;
		}
		const Ref<Texture2D> *picture = pictures.getptr(material.get("thumbnail", ""));
		const String key = vformat("terrain/%s/%s/%d", String(material.get("family", "")), String(material.get("fmb", "")), int(material.get("index", -1)));
        if (!EDF6Favorites::visible(list, key)) continue;
        favorites.push_back(key);
        const int item = list->add_item(EDF6Favorites::label(key) + title(material), picture ? *picture : Ref<Texture2D>());
		list->set_item_metadata(item, i);
		list->set_item_tooltip(item, maps + "\n" + modes[CLAMP((int)material.get("mode", 0), 0, 2)]);
	}
	list->set_meta("edf6_material_keys", favorites);
	count->set_text(vformat("%d of %d materials. Ctrl or Shift selects several.", list->get_item_count(), materials.size()));
}

void EDF6TerrainMaterialDialog::_choose() {
	Array chosen;
	for (int item : list->get_selected_items()) {
		const Dictionary material = materials[(int)list->get_item_metadata(item)];
		Dictionary out;
		for (const char *key : { "family", "fmb", "index" }) {
			out[key] = material[key];
		}
		chosen.push_back(out);
	}
	if (!chosen.is_empty()) {
		hide();
		emit_signal(SNAME("materials_chosen"), chosen);
	}
}

void EDF6TerrainMaterialDialog::_choose_authored() {
	color_picker->popup_centered_ratio();
}

void EDF6TerrainMaterialDialog::_color_selected(const String &p_path) {
	authored_color = p_path;
	normal_picker->popup_centered_ratio();
}

void EDF6TerrainMaterialDialog::_normal_selected(const String &p_path) {
	Dictionary source;
	source["color"] = authored_color;
	source["normal"] = p_path;
	source["scale_m"] = authored_scale->get_value();
	source["color_sha256"] = FileAccess::get_sha256(authored_color);
	source["normal_sha256"] = FileAccess::get_sha256(p_path);
	Dictionary material;
	material["authored"] = source;
	Array chosen;
	chosen.push_back(material);
	hide();
	emit_signal(SNAME("materials_chosen"), chosen);
}

void EDF6TerrainMaterialDialog::_activated(int p_index) {
	_choose();
}

void EDF6TerrainMaterialDialog::open() {
	set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED); // Not in the constructor: these need the theme.
	set_title("Terrain Materials of All Maps");
	set_ok_button_text("Add");
	search->clear();
	_filter(String());
	popup_centered(Size2(820, 620) * EDSCALE);
	search->grab_focus();
}

void EDF6TerrainMaterialDialog::_bind_methods() {
	ADD_SIGNAL(MethodInfo("materials_chosen", PropertyInfo(Variant::ARRAY, "materials")));
}

EDF6TerrainMaterialDialog::EDF6TerrainMaterialDialog() {
	VBoxContainer *column = memnew(VBoxContainer);
	add_child(column);
	search = memnew(LineEdit);
	search->set_placeholder("Search by map");
	search->set_clear_button_enabled(true);
	search->connect(SceneStringName(text_changed), callable_mp(this, &EDF6TerrainMaterialDialog::_filter));
	column->add_child(search);
	Button *custom = memnew(Button);
	custom->set_text("Add PNG/TGA Material...");
	custom->connect(SceneStringName(pressed), callable_mp(this, &EDF6TerrainMaterialDialog::_choose_authored));
	HBoxContainer *authored_row = memnew(HBoxContainer);
	column->add_child(authored_row);
	authored_row->add_child(custom);
	Label *scale_label = memnew(Label);
	scale_label->set_text("Texture repeat (m)");
	authored_row->add_child(scale_label);
	authored_scale = memnew(SpinBox);
	authored_scale->set_min(0.01);
	authored_scale->set_max(10000.0);
	authored_scale->set_step(0.01);
	authored_scale->set_value(20.0);
	authored_row->add_child(authored_scale);
	color_picker = memnew(FileDialog);
	normal_picker = memnew(FileDialog);
	for (FileDialog *picker : {color_picker, normal_picker}) {
		picker->set_access(FileDialog::ACCESS_FILESYSTEM);
		picker->set_file_mode(FileDialog::FILE_MODE_OPEN_FILE);
		picker->add_filter("*.png, *.tga", "PNG/TGA");
		add_child(picker);
	}
	color_picker->set_title("Select color texture");
	normal_picker->set_title("Select OpenGL normal texture");
	color_picker->connect("file_selected", callable_mp(this, &EDF6TerrainMaterialDialog::_color_selected));
	normal_picker->connect("file_selected", callable_mp(this, &EDF6TerrainMaterialDialog::_normal_selected));

	list = memnew(ItemList);
	EDF6Favorites::attach(column, list, search);
	list->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	list->set_select_mode(ItemList::SELECT_MULTI);
	list->set_icon_mode(ItemList::ICON_MODE_TOP);
	list->set_max_columns(0);
	list->set_same_column_width(true);
	list->set_fixed_column_width(140 * EDSCALE);
	list->set_fixed_icon_size(Size2i(112, 112) * EDSCALE);
	list->connect("item_activated", callable_mp(this, &EDF6TerrainMaterialDialog::_activated));
	column->add_child(list);
	count = memnew(Label);
	count->set_self_modulate(Color(1, 1, 1, 0.6));
	column->add_child(count);
	register_text_enter(search);
	connect(SceneStringName(confirmed), callable_mp(this, &EDF6TerrainMaterialDialog::_choose));
	set_hide_on_ok(false);
}

#endif // TOOLS_ENABLED
