#pragma once

#ifdef TOOLS_ENABLED

#include "scene/gui/dialogs.h"

class EditorFileDialog;
class FileDialog;
class Label;
class LineEdit;

// Folders shared by every project of this user. They are kept in their own file in the editor's settings
// folder and read again on each use, so several open editors never overwrite each other's value.
namespace EDF6Folders {
enum Folder { GAME, PROJECTS, ASSETS, MAPS, SOURCES, MOD_PLATFORM, PYTHON, TOOLS, COUNT };

String get(Folder p_folder); // Empty when not set.
bool set(Folder p_folder, const String &p_path);
bool is_game(const String &p_path); // The folder of an EDF6 installation.
bool inside_game(const String &p_path); // Any parent is an EDF6 installation.
String project_output(const String &p_project); // The project's own "output" folder; empty for a project inside the game.
String game_maps(); // Where map files read from the game archives are kept; empty when no folder is set.
void seed(FileDialog *p_dialog, Folder p_folder); // Opens the dialog there the first time.
// Tool locations (EDF6_AUTHORING_SUITE_PYTHON / _NATIVE_TOOLS / _BACKEND). A value set by a launcher
// wins; otherwise the Python and Native tools folders chosen here; otherwise the copies shipped
// next to the editor. Call remember_launcher_environment() before the shipped copies are bound
// and remember_default_environment() after; apply_tool_environment() applies the order above.
void remember_launcher_environment();
void remember_default_environment();
void apply_tool_environment();
} // namespace EDF6Folders

class EDF6FoldersDialog : public ConfirmationDialog {
	GDCLASS(EDF6FoldersDialog, ConfirmationDialog);

	LineEdit *paths[EDF6Folders::COUNT] = {};
	Label *states[EDF6Folders::COUNT] = {};
	EditorFileDialog *picker = nullptr;
	int picking = 0;

	String _problem(int p_folder, String &r_note) const;
	void _browse(int p_folder);
	void _picked(const String &p_path);
	void _update();
	void _confirmed();

protected:
	static void _bind_methods();

public:
	void open();
	EDF6FoldersDialog();
};

#endif // TOOLS_ENABLED
