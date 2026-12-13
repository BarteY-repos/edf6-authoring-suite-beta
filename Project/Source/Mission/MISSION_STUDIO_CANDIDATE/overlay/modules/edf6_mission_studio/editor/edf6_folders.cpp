#include "edf6_folders.h"

#ifdef TOOLS_ENABLED

#include "core/io/config_file.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "core/os/os.h"
#include "editor/file_system/editor_paths.h"
#include "editor/gui/editor_file_dialog.h"
#include "editor/settings/editor_settings.h"
#include "editor/themes/editor_scale.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"

struct FolderInfo {
	const char *key;
	const char *title;
	const char *text;
};

static const FolderInfo FOLDERS[EDF6Folders::COUNT] = {
	{ "game", "EDF6 installation", "The game. Read only; only Mod Platform changes it, during a test." },
	{ "projects", "Projects", "New projects are created here by default." },
	{ "assets", "Custom assets", "Your own models and pictures; My Assets and texture windows start here." },
	{ "maps", "Custom maps", "Loose custom maps that the Assets index also reads." },
	{ "sources", "Game map files", "Map files read from the game are kept here (up to about 1 GB per map). Empty: _game_maps in Projects." },
	{ "mod_platform", "Mod Platform", "Used by Stage Test and Restore. Empty: the ModPlatform folder shipped with the editor." },
	{ "python", "Python", "A folder with python.exe for the map and mission tools. Empty: the Python shipped with the editor." },
	{ "tools", "Native tools", "Project/Automation/knowledge_integration of the Authoring Suite. Empty: the tools shipped with the editor." },
};

// Environment variables the tools read, the launcher's own values and the values after the
// shipped copies were bound (see apply_tool_environment()).
enum ToolEnv { ENV_PYTHON, ENV_TOOLS, ENV_BACKEND, ENV_NOUSERSITE, ENV_COUNT };
static const char *TOOL_ENV[ENV_COUNT] = { "EDF6_AUTHORING_SUITE_PYTHON", "EDF6_AUTHORING_SUITE_NATIVE_TOOLS", "EDF6_AUTHORING_SUITE_BACKEND", "PYTHONNOUSERSITE" };
static String launcher_env[ENV_COUNT];
static String default_env[ENV_COUNT];

static String clean(const String &p_path) {
	String path = p_path.strip_edges().replace("\\", "/").simplify_path();
	return path.length() > 3 ? path.trim_suffix("/") : path;
}

static String key_of(const String &p_path) {
	return clean(p_path).to_lower().trim_suffix("/");
}

static String settings_file() {
	EditorPaths *paths = EditorPaths::get_singleton();
	return paths ? paths->get_config_dir().path_join("edf6_folders.cfg") : String();
}

// A release ships the Mod Platform test bridge in <exe folder>/ModPlatform; it is used until the user picks another.
static String shipped_mod_platform() {
	const String root = OS::get_singleton()->get_executable_path().get_base_dir().path_join("ModPlatform");
	return FileAccess::exists(root.path_join("AUTHORING_TEST_BRIDGE_CONTRACT.json")) ? clean(root) : String();
}

String EDF6Folders::get(Folder p_folder) {
	Ref<ConfigFile> config;
	config.instantiate();
	String path;
	if (config->load(settings_file()) == OK) {
		path = clean(config->get_value("folders", FOLDERS[p_folder].key, String()));
	}
	if (path.is_empty() && p_folder == MOD_PLATFORM) {
		path = shipped_mod_platform();
	}
	return path;
}

bool EDF6Folders::set(Folder p_folder, const String &p_path) {
	const String path = clean(p_path);
	if (get(p_folder) == path) {
		return true;
	}
	Ref<ConfigFile> config;
	config.instantiate();
	const String file = settings_file();
	if (FileAccess::exists(file)) {
		ERR_FAIL_COND_V_MSG(config->load(file) != OK, false, "Cannot read " + file);
	}
	config->set_value("folders", FOLDERS[p_folder].key, path);
	ERR_FAIL_COND_V_MSG(config->save(file) != OK, false, "Cannot write " + file);
	return true;
}

bool EDF6Folders::is_game(const String &p_path) {
	return !p_path.is_empty() && FileAccess::exists(p_path.path_join("Root.cpk")) && FileAccess::exists(p_path.path_join("EDF6.exe"));
}

bool EDF6Folders::inside_game(const String &p_path) {
	String at = clean(p_path);
	while (!at.is_empty()) {
		if (FileAccess::exists(at.path_join("Root.cpk")) || FileAccess::exists(at.path_join("EDF6.exe"))) {
			return true;
		}
		const String up = at.get_base_dir();
		if (up == at) {
			break;
		}
		at = up;
	}
	return false;
}

String EDF6Folders::project_output(const String &p_project) {
	// Every project writes its builds to its own "output" folder by default,
	// wherever it is kept; only a project inside the game is refused. Before,
	// a project outside the shared Projects folder had no output folder and
	// the Map/Mission Tools stayed on the folder setup page.
	const String project = clean(p_project);
	if (project.is_empty() || inside_game(project)) {
		return String();
	}
	return project.path_join("output");
}

String EDF6Folders::game_maps() {
	const String own = get(SOURCES);
	if (!own.is_empty()) {
		return own;
	}
	const String projects = get(PROJECTS);
	return projects.is_empty() ? String() : projects.path_join("_game_maps");
}

void EDF6Folders::remember_launcher_environment() {
	for (int i = 0; i < ENV_COUNT; i++) {
		launcher_env[i] = OS::get_singleton()->get_environment(TOOL_ENV[i]).strip_edges();
	}
}

void EDF6Folders::remember_default_environment() {
	for (int i = 0; i < ENV_COUNT; i++) {
		default_env[i] = OS::get_singleton()->get_environment(TOOL_ENV[i]).strip_edges();
	}
}

static void set_tool_env(ToolEnv p_env, const String &p_value) {
	OS *os = OS::get_singleton();
	if (p_value.is_empty()) {
		os->unset_environment(TOOL_ENV[p_env]);
	} else {
		os->set_environment(TOOL_ENV[p_env], p_value);
	}
}

void EDF6Folders::apply_tool_environment() {
	const String python_dir = get(PYTHON);
	const String python = python_dir.is_empty() ? String() : python_dir.path_join("python.exe");
	if (launcher_env[ENV_PYTHON].is_empty()) {
		const bool own = !python.is_empty() && FileAccess::exists(python);
		set_tool_env(ENV_PYTHON, own ? python : default_env[ENV_PYTHON]);
		// The shipped Python hides user site packages; a Python the user chose keeps its own.
		if (launcher_env[ENV_NOUSERSITE].is_empty()) {
			set_tool_env(ENV_NOUSERSITE, own ? String() : default_env[ENV_NOUSERSITE]);
		}
	}
	const String tools = get(TOOLS);
	const bool own_tools = !tools.is_empty() && FileAccess::exists(tools.path_join("native_map_fork_build.py"));
	if (launcher_env[ENV_TOOLS].is_empty()) {
		set_tool_env(ENV_TOOLS, own_tools ? tools : default_env[ENV_TOOLS]);
	}
	if (launcher_env[ENV_BACKEND].is_empty()) {
		const String backend = own_tools ? tools.path_join("../../Source/Backend").simplify_path() : String();
		set_tool_env(ENV_BACKEND, own_tools && DirAccess::dir_exists_absolute(backend) ? backend : default_env[ENV_BACKEND]);
	}
}

void EDF6Folders::seed(FileDialog *p_dialog, Folder p_folder) {
	const String path = get(p_folder);
	const StringName meta = "edf6_seed_folder";
	if (!p_dialog || path.is_empty() || !DirAccess::dir_exists_absolute(path) || String(p_dialog->get_meta(meta, String())) == path) {
		return;
	}
	p_dialog->set_meta(meta, path);
	p_dialog->set_current_dir(path);
}

// A reason not to accept the row; `r_note` is what is worth saying about a good one.
String EDF6FoldersDialog::_problem(int p_folder, String &r_note) const {
	using namespace EDF6Folders;
	const String path = clean(paths[p_folder]->get_text());
	r_note = path.is_empty() ? "Not set" : "Ready";
	if (path.is_empty()) {
		if ((p_folder == PYTHON && !OS::get_singleton()->get_environment(TOOL_ENV[ENV_PYTHON]).is_empty()) ||
				(p_folder == TOOLS && !OS::get_singleton()->get_environment(TOOL_ENV[ENV_TOOLS]).is_empty())) {
			r_note = "Automatic";
		}
		return String();
	}
	if (!path.is_absolute_path() || path.contains("://")) {
		return "Give the full path of a folder";
	}
	if (p_folder == GAME) {
		return is_game(path) ? String() : "EDF6.exe and Root.cpk are not in this folder";
	}
	if (p_folder == PROJECTS || p_folder == ASSETS || p_folder == SOURCES) {
		if (inside_game(path)) {
			return "Must be outside the game folder";
		}
		if (!DirAccess::dir_exists_absolute(path)) {
			r_note = "Will be created";
		}
		return FileAccess::exists(path) ? String("This is a file") : String();
	}
	if (!DirAccess::dir_exists_absolute(path)) {
		return "The folder does not exist";
	}
	if (p_folder == MOD_PLATFORM && !FileAccess::exists(path.path_join("AUTHORING_TEST_BRIDGE_CONTRACT.json"))) {
		return "AUTHORING_TEST_BRIDGE_CONTRACT.json is not in this folder";
	}
	if (p_folder == PYTHON && !FileAccess::exists(path.path_join("python.exe"))) {
		return "python.exe is not in this folder";
	}
	if (p_folder == TOOLS && !FileAccess::exists(path.path_join("native_map_fork_build.py"))) {
		return "native_map_fork_build.py is not in this folder";
	}
	return String();
}

void EDF6FoldersDialog::_update() {
	bool good = true;
	for (int i = 0; i < EDF6Folders::COUNT; i++) {
		String note;
		const String problem = _problem(i, note);
		good = good && problem.is_empty();
		states[i]->set_text(problem.is_empty() ? note : problem);
		states[i]->set_self_modulate(!problem.is_empty() ? Color(1, 0.55, 0.45) : (note == "Not set" ? Color(1, 1, 1, 0.5) : Color(0.55, 0.85, 0.6)));
	}
	get_ok_button()->set_disabled(!good);
}

void EDF6FoldersDialog::_browse(int p_folder) {
	picking = p_folder;
	const String now = clean(paths[p_folder]->get_text());
	if (DirAccess::dir_exists_absolute(now)) {
		picker->set_current_dir(now);
	}
	picker->set_title(FOLDERS[p_folder].title);
	picker->popup_file_dialog();
}

void EDF6FoldersDialog::_picked(const String &p_path) {
	paths[picking]->set_text(clean(p_path));
	_update();
}

void EDF6FoldersDialog::_confirmed() {
	PackedStringArray changed;
	String errors;
	for (int i = 0; i < EDF6Folders::COUNT; i++) {
		const EDF6Folders::Folder folder = (EDF6Folders::Folder)i;
		const String path = clean(paths[i]->get_text());
		String note;
		if (!_problem(i, note).is_empty() || path == EDF6Folders::get(folder)) {
			continue;
		}
		if (!path.is_empty() && !DirAccess::dir_exists_absolute(path) && DirAccess::make_dir_recursive_absolute(path) != OK) {
			errors += "Cannot create " + path + "\n";
			continue;
		}
		if (EDF6Folders::set(folder, path)) {
			changed.push_back(FOLDERS[i].key);
		} else {
			errors += "Cannot save " + settings_file() + "\n";
		}
	}
	if (!errors.is_empty()) {
		ERR_PRINT(errors);
	}
	if (changed.has(FOLDERS[EDF6Folders::PYTHON].key) || changed.has(FOLDERS[EDF6Folders::TOOLS].key)) {
		EDF6Folders::apply_tool_environment();
	}
	if (!changed.is_empty()) {
		emit_signal(SNAME("folders_changed"), changed);
	}
}

void EDF6FoldersDialog::open() {
	set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED); // Not in the constructor: these need the theme.
	set_title("EDF6 Shared Folders");
	set_ok_button_text("Save");
	for (int i = 0; i < EDF6Folders::COUNT; i++) {
		paths[i]->set_text(EDF6Folders::get((EDF6Folders::Folder)i));
	}
	_update();
	popup_centered();
}

void EDF6FoldersDialog::_bind_methods() {
	ClassDB::bind_method(D_METHOD("open"), &EDF6FoldersDialog::open);
	ADD_SIGNAL(MethodInfo("folders_changed", PropertyInfo(Variant::PACKED_STRING_ARRAY, "folders")));
}

EDF6FoldersDialog::EDF6FoldersDialog() {
	VBoxContainer *column = memnew(VBoxContainer);
	column->set_custom_minimum_size(Size2(680, 0) * EDSCALE);
	column->add_theme_constant_override("separation", 10 * EDSCALE);
	add_child(column);
	Label *intro = memnew(Label);
	intro->set_text("Shared by every project; set once, all optional. Each project also has its own output folder for builds and bundles (<project>/output), changed in EDF6 > Project Output Folder...");
	column->add_child(intro);
	for (int i = 0; i < EDF6Folders::COUNT; i++) {
		VBoxContainer *block = memnew(VBoxContainer);
		block->add_theme_constant_override("separation", 2 * EDSCALE);
		column->add_child(block);
		HBoxContainer *head = memnew(HBoxContainer);
		block->add_child(head);
		Label *title = memnew(Label);
		title->set_text(FOLDERS[i].title);
		title->set_h_size_flags(Control::SIZE_EXPAND_FILL);
		head->add_child(title);
		states[i] = memnew(Label);
		head->add_child(states[i]);
		HBoxContainer *row = memnew(HBoxContainer);
		block->add_child(row);
		paths[i] = memnew(LineEdit);
		paths[i]->set_name(FOLDERS[i].key);
		paths[i]->set_h_size_flags(Control::SIZE_EXPAND_FILL);
		paths[i]->set_clear_button_enabled(true);
		paths[i]->set_structured_text_bidi_override(TextServer::STRUCTURED_TEXT_FILE);
		paths[i]->connect(SceneStringName(text_changed), callable_mp(this, &EDF6FoldersDialog::_update).unbind(1));
		row->add_child(paths[i]);
		Button *browse = memnew(Button);
		browse->set_text("Browse...");
		browse->connect(SceneStringName(pressed), callable_mp(this, &EDF6FoldersDialog::_browse).bind(i));
		row->add_child(browse);
		Label *text = memnew(Label);
		text->set_text(FOLDERS[i].text);
		text->set_self_modulate(Color(1, 1, 1, 0.6));
		text->add_theme_font_size_override(SceneStringName(font_size), 12 * EDSCALE);
		block->add_child(text);
	}
	picker = memnew(EditorFileDialog);
	picker->set_access(EditorFileDialog::ACCESS_FILESYSTEM);
	picker->set_file_mode(EditorFileDialog::FILE_MODE_OPEN_DIR);
	picker->connect("dir_selected", callable_mp(this, &EDF6FoldersDialog::_picked));
	add_child(picker);
	connect(SceneStringName(confirmed), callable_mp(this, &EDF6FoldersDialog::_confirmed));
}

#endif // TOOLS_ENABLED
