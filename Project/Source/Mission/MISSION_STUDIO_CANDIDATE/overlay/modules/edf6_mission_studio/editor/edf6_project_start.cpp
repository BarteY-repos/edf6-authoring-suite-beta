#include "edf6_project_start.h"

#ifdef TOOLS_ENABLED

#include "edf6_folders.h"
#include "../core/edf6_version.h"
#include "core/config/engine.h"
#include "core/io/file_access.h"
#include "core/io/image.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "editor/editor_string_names.h"
#include "editor/settings/editor_settings.h"
#include "editor/themes/editor_icons.h"
#include "editor/themes/editor_scale.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/check_button.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/option_button.h"
#include "scene/gui/rich_text_label.h"
#include "scene/main/scene_tree.h"
#include "scene/main/window.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/style_box_flat.h"
#include "servers/display/display_server.h"

static const char *PRODUCT = "EDF6 Authoring Suite";

// Original emblem: a ridge with a marker above it.
static const char *EMBLEM_SVG =
		"<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"128\" height=\"128\" viewBox=\"0 0 128 128\">"
		"<rect x=\"4\" y=\"4\" width=\"120\" height=\"120\" rx=\"22\" fill=\"#17212b\"/>"
		"<path d=\"M14 104 46 54l18 26 14-18 36 42z\" fill=\"#3f8f9b\"/>"
		"<path d=\"M14 104 46 54l12 17-20 33z\" fill=\"#66bcc6\"/>"
		"<path d=\"M84 18a17 17 0 0 0-17 17c0 12 17 25 17 25s17-13 17-25a17 17 0 0 0-17-17z\" fill=\"#f08a3c\"/>"
		"<circle cx=\"84\" cy=\"35\" r=\"7\" fill=\"#17212b\"/></svg>\n";

static Ref<Image> emblem(int p_pixels) {
	Ref<Image> image;
	image.instantiate();
	if (image->load_svg_from_string(EMBLEM_SVG, p_pixels / 128.0f) != OK) {
		return Ref<Image>();
	}
	return image;
}

// The first descendant (internal children included) that the test accepts.
template <typename T, typename F>
static T *find_node(Node *p_from, F p_test) {
	for (int i = 0; i < p_from->get_child_count(true); i++) {
		Node *child = p_from->get_child(i, true);
		T *hit = Object::cast_to<T>(child);
		if (hit && p_test(hit)) {
			return hit;
		}
		hit = find_node<T>(child, p_test);
		if (hit) {
			return hit;
		}
	}
	return nullptr;
}

static Button *button_by_text(Node *p_from, const String &p_text) {
	return find_node<Button>(p_from, [&](Button *b) { return b->get_text() == p_text; });
}

void EDF6ProjectStart::install() {
	if (Engine::get_singleton()->is_project_manager_hint() || Engine::get_singleton()->is_editor_hint()) {
		SceneTree::add_idle_callback(&EDF6ProjectStart::_install_when_ready);
	}
}

void EDF6ProjectStart::_install_when_ready() {
	static bool done = false;
	SceneTree *tree = SceneTree::get_singleton();
	if (done || !tree || !tree->get_root()) {
		return;
	}
	static bool has_icon = false;
	if (!has_icon) {
		has_icon = true;
		Ref<Image> icon = emblem(128);
		if (icon.is_valid()) {
			DisplayServer::get_singleton()->set_icon(icon);
		}
	}
	if (!Engine::get_singleton()->is_project_manager_hint()) {
		done = true;
		return;
	}
	Control *manager = find_node<Control>(tree->get_root(), [](Control *c) { return c->get_class() == "ProjectManager"; });
	if (!manager || !manager->is_ready()) {
		return;
	}
	done = true;
	EDF6ProjectStart *start = memnew(EDF6ProjectStart);
	start->set_name("EDF6ProjectStart");
	start->_setup(manager);
	manager->add_child(start);
}

void EDF6ProjectStart::_hide_again(Control *p_control) {
	if (p_control->is_visible()) {
		p_control->hide();
	}
}

void EDF6ProjectStart::_keep_hidden(Control *p_control) {
	if (p_control) {
		p_control->hide();
		p_control->connect(SceneStringName(visibility_changed), callable_mp(this, &EDF6ProjectStart::_hide_again).bind(p_control), CONNECT_DEFERRED);
	}
}

void EDF6ProjectStart::_setup(Control *p_manager) {
	manager = p_manager;
	dialog = find_node<Window>(manager, [](Window *w) { return w->get_class() == "ProjectDialog"; });

	logo = find_node<Button>(manager, [](Button *b) { return b->get_tooltip_text() == TTR("About Godot"); });
	if (logo) {
		logo->set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
		logo->set_text(PRODUCT);
		logo->set_tooltip_text("About the engine, licenses and credits");
		subtitle = memnew(Label);
		subtitle->set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
		subtitle->set_text("Maps and missions for EDF 6 (" EDF6_SUITE_VERSION ")");
		subtitle->set_v_size_flags(Control::SIZE_SHRINK_CENTER);
		logo->add_sibling(subtitle);
	}
	for (const char *text : { "Projects", "Asset Store", "Donate", "Run", "Manage Tags", "Open Asset Store", "Go Online and Open Asset Store" }) {
		_keep_hidden(button_by_text(manager, text));
	}
	_keep_hidden(find_node<Control>(manager, [](Control *c) { return c->get_class() == "EngineUpdateLabel"; }));
	_keep_hidden(find_node<Label>(manager, [](Label *l) { return l->get_text().begins_with("Note: The Asset Store"); }));

	create_button = button_by_text(manager, "Create");
	if (create_button) {
		create_button->set_text("New Project");
	}
	Button *open = button_by_text(manager, "Edit");
	if (open) {
		open->set_text("Open");
	}
	Control *version = find_node<Control>(manager, [](Control *b) { return b->get_class() == "EditorVersionButton"; });
	if (version) {
		Label *built = memnew(Label);
		built->set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
		built->set_text("Built on Godot Engine");
		built->set_self_modulate(Color(1, 1, 1, 0.6));
		built->set_v_size_flags(Control::SIZE_SHRINK_CENTER);
		version->set_v_size_flags(Control::SIZE_SHRINK_CENTER);
		version->get_parent()->add_child(built);
		version->get_parent()->move_child(built, version->get_index());
	}
	Button *settings = button_by_text(manager, "Settings");
	if (settings) {
		folders = memnew(EDF6FoldersDialog);
		folders->connect("folders_changed", callable_mp(this, &EDF6ProjectStart::_folders_changed));
		manager->add_child(folders);
		folders_button = memnew(Button);
		folders_button->set_flat(true);
		folders_button->set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
		folders_button->set_tooltip_text("Game, projects, custom assets, custom maps, game map files and Mod Platform.");
		folders_button->connect(SceneStringName(pressed), callable_mp(folders, &EDF6FoldersDialog::open));
		settings->get_parent()->add_child(folders_button);
		settings->get_parent()->move_child(folders_button, settings->get_index());
		_folders_changed(PackedStringArray());
	}
	_setup_dialog();
}

void EDF6ProjectStart::_folders_changed(const PackedStringArray &p_folders) {
	const String projects = EDF6Folders::get(EDF6Folders::PROJECTS);
	EditorSettings *settings = EditorSettings::get_singleton();
	if (!projects.is_empty() && String(settings->get_setting("filesystem/directories/default_project_path")) != projects) {
		settings->set("filesystem/directories/default_project_path", projects); // The dialogs start there.
		settings->save();
	}
	const bool ready = !projects.is_empty() && EDF6Folders::is_game(EDF6Folders::get(EDF6Folders::GAME));
	folders_button->set_text(ready ? "Shared Folders" : "Set Shared Folders...");
	folders_button->add_theme_color_override(SceneStringName(font_color), ready ? Color(1, 1, 1, 0.85) : Color(1, 0.75, 0.4));
}

void EDF6ProjectStart::_setup_dialog() {
	if (!dialog) {
		return;
	}
	Button *forward = find_node<Button>(dialog, [](Button *b) { return b->has_meta(SNAME("rendering_method")); });
	OptionButton *vcs = find_node<OptionButton>(dialog, [](OptionButton *b) { return b->get_item_count() == 2 && b->get_item_text(1) == "Git"; });
	if (!forward || !vcs) {
		return;
	}
	renderer_box = Object::cast_to<Control>(forward->get_parent()->get_parent()->get_parent());
	vcs_box = Object::cast_to<Control>(vcs->get_parent());
	ERR_FAIL_COND(!renderer_box || !vcs_box || renderer_box->get_parent() != vcs_box->get_parent());
	Node *column = renderer_box->get_parent();
	hint = memnew(Label);
	hint->set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
	hint->set_text("A folder for your maps, missions and bundles. Keep it outside the game folder.");
	hint->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	hint->set_custom_minimum_size(Size2(540, 0) * EDSCALE);
	hint->set_modulate(Color(1, 1, 1, 0.7));
	advanced = memnew(CheckButton);
	advanced->set_text("Advanced");
	advanced->set_h_size_flags(Control::SIZE_SHRINK_BEGIN);
	advanced->connect(SceneStringName(toggled), callable_mp(this, &EDF6ProjectStart::_advanced_toggled));
	column->add_child(hint);
	column->move_child(hint, renderer_box->get_index());
	column->add_child(advanced);
	column->move_child(advanced, renderer_box->get_index());
	dialog->connect("about_to_popup", callable_mp(this, &EDF6ProjectStart::_dialog_opening));
	// Before the manager's own handler, which may open the project at once.
	List<Connection> handlers;
	dialog->get_signal_connection_list("project_created", &handlers);
	for (const Connection &c : handlers) {
		dialog->disconnect("project_created", c.callable);
	}
	dialog->connect("project_created", callable_mp(this, &EDF6ProjectStart::_project_created));
	for (const Connection &c : handlers) {
		dialog->connect("project_created", c.callable, c.flags);
	}
}

void EDF6ProjectStart::_dialog_opening() {
	new_project = renderer_box->is_visible();
	hint->set_visible(new_project);
	advanced->set_visible(new_project);
	if (!new_project) {
		return;
	}
	dialog->set_title("New EDF6 Project");
	advanced->set_pressed_no_signal(false);
	// The map previews are made for Forward+. Without a GPU for it the dialog has chosen Compatibility.
	if (DisplayServer::is_rendering_device_supported()) {
		Button *forward = find_node<Button>(renderer_box, [](Button *b) { return String(b->get_meta(SNAME("rendering_method"), String())) == "forward_plus"; });
		if (forward && !forward->is_disabled()) {
			forward->set_pressed(true);
			forward->emit_signal(SceneStringName(pressed)); // Refreshes the description.
		}
	}
	LineEdit *name = find_node<LineEdit>(dialog, [](LineEdit *e) { return e->get_text() == TTR("New Game Project"); });
	if (name) {
		name->set_text("EDF6 Project");
		name->emit_signal(SceneStringName(text_changed), name->get_text()); // Renames the proposed folder.
		callable_mp(name, &LineEdit::select_all).call_deferred();
	}
	OptionButton *vcs = find_node<OptionButton>(vcs_box, [](OptionButton *) { return true; });
	if (vcs) {
		vcs->select(0);
	}
	_advanced_toggled(false);
}

void EDF6ProjectStart::_advanced_toggled(bool p_on) {
	renderer_box->set_visible(p_on);
	vcs_box->set_visible(p_on);
	callable_mp(dialog, &Window::reset_size).call_deferred();
}

void EDF6ProjectStart::_project_created(const String &p_dir, bool p_edit) {
	if (!new_project) {
		return;
	}
	// Only the files the dialog has just written are changed.
	const String icon = p_dir.path_join("icon.svg");
	if (FileAccess::get_file_as_string(icon) == get_default_project_icon()) {
		Ref<FileAccess> file = FileAccess::open(icon, FileAccess::WRITE);
		if (file.is_valid()) {
			file->store_string(EMBLEM_SVG);
		}
	}
#ifndef D3D12_ENABLED
	const String path = p_dir.path_join("project.godot");
	const String text = FileAccess::get_file_as_string(path);
	const String fixed = text.replace("rendering_device/driver.windows=\"d3d12\"", "rendering_device/driver.windows=\"vulkan\"");
	if (fixed != text) { // The stock default is a driver this build does not have.
		Ref<FileAccess> file = FileAccess::open(path, FileAccess::WRITE);
		if (file.is_valid()) {
			file->store_string(fixed);
		}
	}
#endif
}

void EDF6ProjectStart::_queue_style() {
	if (!queued) {
		queued = true;
		callable_mp(this, &EDF6ProjectStart::_style).call_deferred();
	}
}

void EDF6ProjectStart::_style() {
	queued = false;
	get_tree()->get_root()->set_title(PRODUCT);
	const Color accent = manager->get_theme_color(SNAME("accent_color"), EditorStringName(Editor));
	if (logo) {
		Ref<Image> icon = emblem(28 * EDSCALE);
		if (icon.is_valid()) {
			logo->set_button_icon(ImageTexture::create_from_image(icon));
		}
		logo->add_theme_font_override(SceneStringName(font), manager->get_theme_font(SNAME("bold"), EditorStringName(EditorFonts)));
		logo->add_theme_font_size_override(SceneStringName(font_size), 18 * EDSCALE);
		logo->add_theme_constant_override("h_separation", 8 * EDSCALE);
		subtitle->set_self_modulate(Color(1, 1, 1, 0.6));
	}
	if (create_button) {
		const Color text = accent.get_luminance() > 0.45 ? Color(0.06, 0.08, 0.1) : Color(1, 1, 1);
		const char *states[] = { "normal", "hover", "pressed", "hover_pressed" };
		for (int i = 0; i < 4; i++) {
			Ref<StyleBoxFlat> box;
			box.instantiate();
			box->set_bg_color(i == 0 ? accent : (i == 1 ? accent.lightened(0.12) : accent.darkened(0.15)));
			box->set_corner_radius_all(4 * EDSCALE);
			box->set_content_margin_individual(12 * EDSCALE, 6 * EDSCALE, 12 * EDSCALE, 6 * EDSCALE);
			create_button->add_theme_style_override(states[i], box);
		}
		for (const char *name : { "font_color", "font_hover_color", "font_pressed_color", "font_hover_pressed_color", "font_focus_color", "icon_normal_color", "icon_hover_color", "icon_pressed_color", "icon_hover_pressed_color", "icon_focus_color" }) {
			create_button->add_theme_color_override(name, text);
		}
	}
	RichTextLabel *empty = find_node<RichTextLabel>(manager, [](RichTextLabel *l) { return l->get_text().begins_with("[center][b]"); });
	if (empty) {
		empty->set_text("[center][b]No projects yet.[/b]\nCreate one for your maps and missions, or import an existing folder.[/center]");
	}
}

void EDF6ProjectStart::_notification(int p_what) {
	switch (p_what) {
		case NOTIFICATION_READY:
		case NOTIFICATION_TRANSLATION_CHANGED: // The manager writes its own title and text on both.
		case EditorSettings::NOTIFICATION_EDITOR_SETTINGS_CHANGED: {
			_queue_style();
		} break;
	}
}

#endif // TOOLS_ENABLED
