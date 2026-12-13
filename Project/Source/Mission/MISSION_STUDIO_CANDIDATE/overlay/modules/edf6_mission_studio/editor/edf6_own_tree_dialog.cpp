#include "edf6_own_tree_dialog.h"
#include "edf6_tool_log.h"

#ifdef TOOLS_ENABLED

#include "core/config/project_settings.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/image.h"
#include "core/io/json.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "core/os/os.h"
#include "edf6_native_model_library.h"
#include "editor/themes/editor_scale.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/grid_container.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/option_button.h"
#include "scene/gui/spin_box.h"

LineEdit *EDF6OwnTreeDialog::_path_row(Control *p_parent, const String &p_hint, const char *p_kind) {
	HBoxContainer *row = memnew(HBoxContainer);
	row->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	LineEdit *edit = memnew(LineEdit);
	edit->set_placeholder(p_hint);
	edit->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	row->add_child(edit);
	Button *browse = memnew(Button);
	browse->set_text("Browse...");
	browse->connect(SceneStringName(pressed), callable_mp(this, &EDF6OwnTreeDialog::_browse).bind(edit->get_instance_id(), String(p_kind)));
	row->add_child(browse);
	p_parent->add_child(row);
	return edit;
}

void EDF6OwnTreeDialog::_browse(ObjectID p_target, const String &p_kind) {
	pick_target = p_target;
	picker->clear_filters();
	if (p_kind == "model") {
		picker->add_filter("*.obj, *.fbx", "Tree model");
	} else {
		picker->add_filter("*.png, *.tga, *.jpg, *.jpeg, *.webp, *.bmp", "Picture");
	}
	const LineEdit *edit = ObjectDB::get_instance<LineEdit>(p_target);
	const String folder = edit && !edit->get_text().is_empty() ? edit->get_text().get_base_dir() : model_edit->get_text().get_base_dir();
	if (!folder.is_empty() && DirAccess::exists(folder)) {
		picker->set_current_dir(folder);
	}
	picker->popup_centered_ratio(0.65);
}

void EDF6OwnTreeDialog::_picked(const String &p_path) {
	LineEdit *edit = ObjectDB::get_instance<LineEdit>(pick_target);
	if (!edit) {
		return;
	}
	edit->set_text(p_path);
	if (edit == model_edit || edit == stump_edit) {
		if (edit == model_edit && name_edit->get_text().strip_edges().is_empty()) {
			name_edit->set_text(p_path.get_file().get_basename().capitalize().left(40));
		}
		_read(false);
	}
}

void EDF6OwnTreeDialog::_show_error(const String &p_text) {
	error_label->set_text(p_text);
	error_label->set_visible(!p_text.is_empty());
}

Dictionary EDF6OwnTreeDialog::_spec() const {
	Dictionary spec;
	spec["schema"] = "edf6-own-tree-v1";
	spec["name"] = name_edit->get_text().strip_edges();
	spec["model"] = ProjectSettings::get_singleton()->globalize_path(model_edit->get_text().strip_edges());
	const String stump = stump_edit->get_text().strip_edges();
	spec["stump_model"] = stump.is_empty() ? String() : ProjectSettings::get_singleton()->globalize_path(stump);
	return spec;
}

// Runs own-tree-inspect: materials with the pictures found beside the model, size, trunk and view distance.
bool EDF6OwnTreeDialog::_read(bool p_quiet) {
	const Dictionary spec = _spec();
	const String model = spec["model"], stump = spec["stump_model"];
	if (model.is_empty()) {
		if (!p_quiet) {
			_show_error("Choose the tree model.");
		}
		return false;
	}
	String python, script, game, error;
	if (!EDF6NativeModelLibrary::get_tools(python, script, game, error)) {
		_show_error(error);
		return false;
	}
	const String base = OS::get_singleton()->get_temp_path().path_join(vformat("edf6_own_tree_%d", OS::get_singleton()->get_process_id()));
	{
		Ref<FileAccess> file = FileAccess::open(base + "_read.json", FileAccess::WRITE);
		if (file.is_null()) {
			_show_error("Could not write to the temporary folder.");
			return false;
		}
		file->store_string(JSON::stringify(spec));
	}
	List<String> args;
	args.push_back(script.get_base_dir().path_join("native_new_map.py"));
	args.push_back("own-tree-inspect");
	args.push_back("--spec");
	args.push_back(base + "_read.json");
	args.push_back("--result-json");
	args.push_back(base + "_found.json");
	DirAccess::remove_absolute(base + "_found.json");
	String out;
	int code = -1;
	EDF6ToolLog::execute(python, args, &out, &code, true);
	const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(base + "_found.json"));
	DirAccess::remove_absolute(base + "_read.json");
	DirAccess::remove_absolute(base + "_found.json");
	const Dictionary found = parsed.get_type() == Variant::DICTIONARY ? Dictionary(parsed) : Dictionary();
	if (String(found.get("status", "")) != "PASS") {
		_show_error(found.get("error", "The model could not be read. Look at the output of the tool."));
		return false;
	}
	_show_error(String());

	// Pictures already chosen by hand stay when the stump is read later.
	HashMap<String, Pair<String, String>> chosen;
	if (read_model == model) {
		for (const Material &m : materials) {
			chosen[m.name] = Pair<String, String>(m.colour->get_text(), m.normal->get_text());
		}
	}
	while (pictures->get_child_count() > 3) { // the three headings stay
		Node *child = pictures->get_child(pictures->get_child_count() - 1);
		pictures->remove_child(child);
		child->queue_free();
	}
	materials.clear();
	const Dictionary tree = found["model"];
	for (const Dictionary &part : { tree, Dictionary(found.get("stump_model", Dictionary())) }) {
		const Array rows = part.get("materials", Array());
		for (int i = 0; i < rows.size(); i++) {
			const Dictionary row = rows[i];
			Material m;
			m.name = row.get("name", String());
			bool known = false;
			for (const Material &other : materials) {
				known = known || other.name == m.name;
			}
			if (known) {
				continue; // the stump uses the bark of the tree
			}
			Label *label = memnew(Label);
			label->set_text(m.name);
			pictures->add_child(label);
			m.colour = _path_row(pictures, "Choose a picture", "picture");
			m.normal = _path_row(pictures, "None", "picture");
			const Pair<String, String> *before = chosen.getptr(m.name);
			m.colour->set_text(before && !before->first.is_empty() ? before->first : String(row.get("texture", String())));
			m.normal->set_text(before ? before->second : String(row.get("normal", String())));
			materials.push_back(m);
		}
	}
	if (read_model != model) {
		filling = true;
		model_height = tree["height"];
		made_width = tree["trunk_width"];
		made_trunk = tree["trunk_height"];
		height_spin->set_value(model_height);
		trunk_width_spin->set_value(made_width);
		trunk_height_spin->set_value(made_trunk);
		view_spin->set_value(0);
		filling = false;
	}
	found_label->set_text(vformat("%d triangles, %.1f m wide. Trunk and height are measured on the model; change them if you want.", int(tree["triangles"]), double(tree["width"])));
	read_model = model;
	read_stump = stump;
	reset_size();
	return true;
}

void EDF6OwnTreeDialog::_height_changed(double p_value) {
	if (filling || model_height <= 0.0 || p_value <= 0.0) {
		return;
	}
	// The trunk grows with the tree as long as it is the measured one.
	const double scale = p_value / model_height;
	filling = true;
	if (Math::abs(trunk_width_spin->get_value() - made_width) < 0.051) {
		trunk_width_spin->set_value(made_width * scale);
	}
	if (Math::abs(trunk_height_spin->get_value() - made_trunk) < 0.51) {
		trunk_height_spin->set_value(made_trunk * scale);
	}
	filling = false;
	made_width *= scale;
	made_trunk *= scale;
	model_height = p_value;
}

void EDF6OwnTreeDialog::_known_selected(int p_index) {
	const bool old_tree = known_option->get_item_id(p_index) > 0;
	remove_button->set_disabled(!old_tree);
	name_edit->set_editable(!old_tree);
	if (old_tree) {
		name_edit->set_text(known_option->get_item_text(p_index));
	}
	set_ok_button_text(old_tree ? "Replace Tree" : "Add Tree");
}

void EDF6OwnTreeDialog::_remove_pressed() {
	if (known_option->get_selected_id() > 0) {
		remove_confirm->set_text(vformat("Remove \"%s\" and every tree planted of it?\nThis cannot be undone.", known_option->get_item_text(known_option->get_selected())));
		remove_confirm->popup_centered();
	}
}

void EDF6OwnTreeDialog::_remove_confirmed() {
	hide();
	emit_signal(SNAME("remove_requested"), known_option->get_item_text(known_option->get_selected()));
}

// The tool reads 8-bit PNG and TGA. Everything else the editor can open (JPG, WebP, BMP, PNG with a palette or 16 bits)
// goes through a PNG beside the recipe; very large pictures are made smaller here, which is much faster.
bool EDF6OwnTreeDialog::_tool_picture(const String &p_path, const String &p_folder, String &r_path, String &r_error) {
	Ref<Image> image;
	image.instantiate();
	if (image->load(p_path) != OK || image->is_empty()) {
		r_error = "Could not open the picture: " + p_path;
		return false;
	}
	if (image->is_compressed() && image->decompress() != OK) {
		r_error = "Could not read the picture: " + p_path;
		return false;
	}
	image->clear_mipmaps();
	image->convert(Image::FORMAT_RGBA8);
	if (image->get_width() > 1024 || image->get_height() > 1024) {
		const double scale = 1024.0 / MAX(image->get_width(), image->get_height());
		image->resize(MAX(1, int(image->get_width() * scale)), MAX(1, int(image->get_height() * scale)), Image::INTERPOLATE_LANCZOS);
	}
	// The file name stays: it says whether a normal map is a DirectX one.
	r_path = p_folder.path_join(p_path.md5_text().left(8) + "_" + p_path.get_file().get_basename() + ".png");
	if (image->save_png(r_path) != OK) {
		r_error = "Could not write to the temporary folder: " + r_path;
		return false;
	}
	return true;
}

void EDF6OwnTreeDialog::_confirmed() {
	Dictionary spec = _spec();
	if (String(spec["name"]).is_empty()) {
		_show_error("Give the tree a name.");
		return;
	}
	if (read_model != String(spec["model"]) || read_stump != String(spec["stump_model"])) {
		// A path typed by hand: show what was found before anything is made.
		_read(false);
		return;
	}
	for (const Material &m : materials) {
		if (m.colour->get_text().strip_edges().is_empty()) {
			_show_error("Choose a picture for the material " + m.name + ".");
			return;
		}
	}
	const String folder = OS::get_singleton()->get_temp_path().path_join(vformat("edf6_own_tree_pictures_%d", OS::get_singleton()->get_process_id()));
	DirAccess::make_dir_recursive_absolute(folder);
	Dictionary chosen;
	for (const Material &m : materials) {
		Dictionary row;
		String path, error;
		if (!_tool_picture(ProjectSettings::get_singleton()->globalize_path(m.colour->get_text().strip_edges()), folder, path, error)) {
			_show_error(error);
			return;
		}
		row["texture"] = path;
		row["normal"] = String();
		if (!m.normal->get_text().strip_edges().is_empty()) {
			if (!_tool_picture(ProjectSettings::get_singleton()->globalize_path(m.normal->get_text().strip_edges()), folder, path, error)) {
				_show_error(error);
				return;
			}
			row["normal"] = path;
		}
		chosen[m.name] = row;
	}
	spec["materials"] = chosen;
	spec["height"] = height_spin->get_value();
	// A number nobody touched is left to the tool, which measures again once it has opened the pictures.
	if (Math::abs(trunk_width_spin->get_value() - made_width) > 0.051) {
		spec["trunk_width"] = trunk_width_spin->get_value();
	}
	if (Math::abs(trunk_height_spin->get_value() - made_trunk) > 0.51) {
		spec["trunk_height"] = trunk_height_spin->get_value();
	}
	spec["view_distance"] = view_spin->get_value();
	_show_error(String());
	hide();
	emit_signal(SNAME("tree_requested"), spec, folder);
}

bool EDF6OwnTreeDialog::choose(const String &p_name, const String &p_model, const String &p_stump) {
	name_edit->set_text(p_name);
	model_edit->set_text(p_model);
	stump_edit->set_text(p_stump);
	return _read(false);
}

void EDF6OwnTreeDialog::open(const Array &p_known) {
	set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
	known_option->clear();
	known_option->add_item("New tree", 0);
	for (int i = 0; i < p_known.size(); i++) {
		known_option->add_item(Dictionary(p_known[i]).get("name", String()), i + 1);
	}
	known_option->select(0);
	_known_selected(0);
	_show_error(String());
	popup_centered(Size2(760, 0) * EDSCALE);
}

void EDF6OwnTreeDialog::_bind_methods() {
	ClassDB::bind_method(D_METHOD("choose", "name", "model", "stump"), &EDF6OwnTreeDialog::choose);
	ADD_SIGNAL(MethodInfo("tree_requested", PropertyInfo(Variant::DICTIONARY, "spec"), PropertyInfo(Variant::STRING, "picture_folder")));
	ADD_SIGNAL(MethodInfo("remove_requested", PropertyInfo(Variant::STRING, "name")));
}

EDF6OwnTreeDialog::EDF6OwnTreeDialog() {
	set_title("Own Tree");
	set_ok_button_text("Add Tree");
	set_hide_on_ok(false);
	VBoxContainer *root = memnew(VBoxContainer);
	add_child(root);

	Label *intro = memnew(Label);
	intro->set_text("Your own tree model becomes a new species beside the trees of the game. After adding it, plant it with Terrain Tools > Paint Vegetation. The tree does not sway in the wind yet.");
	intro->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	intro->set_custom_minimum_size(Size2(740, 0) * EDSCALE); // a wrapped label measures its height at its own width
	root->add_child(intro);

	GridContainer *form = memnew(GridContainer);
	form->set_columns(2);
	form->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	root->add_child(form);
	const auto caption = [&](const String &p_text) {
		Label *label = memnew(Label);
		label->set_text(p_text);
		form->add_child(label);
	};

	caption("Own trees in this map");
	HBoxContainer *known_row = memnew(HBoxContainer);
	known_option = memnew(OptionButton);
	known_option->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	known_option->set_tooltip_text("New tree, or a tree you added before: its planted trees then get the new model.");
	known_option->connect(SceneStringName(item_selected), callable_mp(this, &EDF6OwnTreeDialog::_known_selected));
	known_row->add_child(known_option);
	remove_button = memnew(Button);
	remove_button->set_text("Remove Tree");
	remove_button->set_tooltip_text("Take this tree out of the map, together with everything planted of it.");
	remove_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6OwnTreeDialog::_remove_pressed));
	known_row->add_child(remove_button);
	form->add_child(known_row);

	caption("Name");
	name_edit = memnew(LineEdit);
	name_edit->set_max_length(40);
	name_edit->set_placeholder("Shown in Paint Vegetation");
	name_edit->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	form->add_child(name_edit);

	caption("Tree model");
	model_edit = _path_row(form, "OBJ or FBX, trunk and leaves together", "model");
	model_edit->set_tooltip_text("One model with one material for the bark and one for the leaves. Metres, Y up.");
	caption("Stump (optional)");
	stump_edit = _path_row(form, "OBJ or FBX, what stays when the tree is destroyed", "model");
	stump_edit->set_tooltip_text("Same scale as the tree model. Without it nothing stays behind.");

	found_label = memnew(Label);
	found_label->set_text("Choose the tree model to see its materials and size.");
	root->add_child(found_label);

	pictures = memnew(GridContainer);
	pictures->set_columns(3);
	pictures->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	pictures->set_tooltip_text("Leaves need a picture with transparency.");
	for (const char *text : { "Material", "Picture (leaves: with transparency)", "Normal map (optional)" }) {
		Label *label = memnew(Label);
		label->set_text(text);
		pictures->add_child(label);
	}
	root->add_child(pictures);

	GridContainer *numbers = memnew(GridContainer);
	numbers->set_columns(4);
	root->add_child(numbers);
	const auto number = [&](const String &p_text, double p_low, double p_high, double p_step, const String &p_hint) {
		Label *label = memnew(Label);
		label->set_text(p_text);
		numbers->add_child(label);
		SpinBox *spin = memnew(SpinBox);
		spin->set_min(p_low);
		spin->set_max(p_high);
		spin->set_step(p_step);
		spin->set_tooltip_text(p_hint);
		numbers->add_child(spin);
		return spin;
	};
	height_spin = number("Height (m)", 0.3, 120, 0.1, "The model is scaled to this height.");
	height_spin->connect(SceneStringName(value_changed), callable_mp(this, &EDF6OwnTreeDialog::_height_changed));
	trunk_width_spin = number("Trunk width (m)", 0.1, 20, 0.1, "Width of the box players, enemies and shots hit.");
	view_spin = number("Picture from (m, 0 = automatic)", 0, 1000, 10, "From this distance EDF6 draws a flat picture of the tree. It is made from the model.");
	trunk_height_spin = number("Trunk height (m)", 0.5, 120, 0.5, "Height of the box players, enemies and shots hit.");

	error_label = memnew(Label);
	error_label->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	error_label->set_custom_minimum_size(Size2(740, 0) * EDSCALE);
	error_label->add_theme_color_override("font_color", Color(1, 0.45, 0.4));
	error_label->set_visible(false);
	root->add_child(error_label);

	picker = memnew(FileDialog);
	picker->set_access(FileDialog::ACCESS_FILESYSTEM);
	picker->set_file_mode(FileDialog::FILE_MODE_OPEN_FILE);
	picker->connect("file_selected", callable_mp(this, &EDF6OwnTreeDialog::_picked));
	add_child(picker);
	remove_confirm = memnew(ConfirmationDialog);
	remove_confirm->set_title("Remove Tree");
	remove_confirm->set_ok_button_text("Remove");
	remove_confirm->connect(SceneStringName(confirmed), callable_mp(this, &EDF6OwnTreeDialog::_remove_confirmed));
	add_child(remove_confirm);
	connect(SceneStringName(confirmed), callable_mp(this, &EDF6OwnTreeDialog::_confirmed));
}

#endif // TOOLS_ENABLED
