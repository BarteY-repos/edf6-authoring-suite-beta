#pragma once

#ifdef TOOLS_ENABLED

#include "scene/main/node.h"

class Button;
class CheckButton;
class EDF6FoldersDialog;
class Control;
class Label;
class Window;

// Turns the stock project manager into the start window of the suite: product name and icon, no engine
// store, donate, run or tag buttons, and a short New Project dialog (renderer and Git files under
// Advanced). It edits the live controls, so the engine source stays untouched; a control that is not
// found is left as it is.
class EDF6ProjectStart : public Node {
	GDCLASS(EDF6ProjectStart, Node);

	Control *manager = nullptr;
	Window *dialog = nullptr;
	Button *logo = nullptr;
	Button *create_button = nullptr;
	Button *folders_button = nullptr;
	EDF6FoldersDialog *folders = nullptr;
	Label *subtitle = nullptr;
	Label *hint = nullptr;
	CheckButton *advanced = nullptr;
	Control *renderer_box = nullptr;
	Control *vcs_box = nullptr;
	bool new_project = false;
	bool queued = false;

	static void _install_when_ready();
	void _setup(Control *p_manager);
	void _setup_dialog();
	void _folders_changed(const PackedStringArray &p_folders);
	void _keep_hidden(Control *p_control);
	void _hide_again(Control *p_control);
	void _queue_style();
	void _style();
	void _dialog_opening();
	void _advanced_toggled(bool p_on);
	void _project_created(const String &p_dir, bool p_edit);

protected:
	void _notification(int p_what);

public:
	static void install(); // The window icon, and in the project manager the start window.
};

#endif // TOOLS_ENABLED
