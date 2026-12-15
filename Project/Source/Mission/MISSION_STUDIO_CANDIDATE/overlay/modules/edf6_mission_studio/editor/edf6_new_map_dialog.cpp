#include "edf6_new_map_dialog.h"
#include "edf6_tool_log.h"

#ifdef TOOLS_ENABLED

#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "core/os/os.h"
#include "edf6_folders.h"
#include "edf6_native_model_library.h"
#include "edf6_terrain_material_dialog.h"
#include "editor/themes/editor_scale.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/grid_container.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/option_button.h"
#include "scene/gui/spin_box.h"

static bool _valid_ig_family(const String &p_name) {
	if (!p_name.begins_with("IG_") || p_name.length() <= 3 || p_name.length() > 64) {
		return false;
	}
	for (int i = 0; i < p_name.length(); i++) {
		const char32_t ch = p_name[i];
		const bool ok = (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9') || ch == '_';
		if (!ok) {
			return false;
		}
	}
	return true;
}

void EDF6NewMapDialog::_populate_defaults() {
	material_option->clear();
	material_items.clear();

	const String cat_path = EDF6TerrainMaterialDialog::folder().path_join("catalog.json");
	if (FileAccess::exists(cat_path)) {
		const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(cat_path));
		if (parsed.get_type() == Variant::DICTIONARY) {
			const Array all = Dictionary(parsed).get("materials", Array());
			for (int i = 0; i < all.size(); i++) {
				const Dictionary m = all[i];
				if ((int)m.get("mode", 0) != 0) {
					continue; // Starter flat terrain uses planar paint_mode=0 materials.
				}
				const int idx = material_items.size();
				material_items.push_back(m);
				material_option->add_item(EDF6TerrainMaterialDialog::title(m), idx);
			}
		}
	}
	if (material_items.is_empty()) {
		struct FallbackMat {
			const char *label;
			const char *family;
			const char *fmb;
			int index;
		};
		const FallbackMat defaults[] = {
			{ "HEIGEN507 0 (Grass)", "IG_HEIGEN507", "IG_HEIGEN507.FMB", 0 },
			{ "HEIGEN507 1 (Dirt)", "IG_HEIGEN507", "IG_HEIGEN507.FMB", 1 },
			{ "HEIGEN507 2 (Meadow)", "IG_HEIGEN507", "IG_HEIGEN507.FMB", 2 },
			{ "HEIGEN507 3 (Stone)", "IG_HEIGEN507", "IG_HEIGEN507.FMB", 3 },
			{ "DESERT508 0 (Sand)", "IG_DESERT508", "IG_DESERT508.FMB", 0 },
		};
		for (int i = 0; i < 5; i++) {
			Dictionary m;
			m["family"] = defaults[i].family;
			m["fmb"] = defaults[i].fmb;
			m["index"] = defaults[i].index;
			material_items.push_back(m);
			material_option->add_item(defaults[i].label, i);
		}
	}
	material_option->select(0);
}

void EDF6NewMapDialog::_load_game_options() {
	if (options_loaded) {
		return;
	}
	weather_option->clear();
	weather_items.clear();
	surroundings_option->clear();
	surroundings_option->add_item("None (empty horizon)", 0);
	vegetation_option->clear();
	vegetation_option->add_item("None (Bare Terrain)", 0);
	map_items.clear();
	vegetation_items.clear();

	const String game = EDF6Folders::get(EDF6Folders::GAME);
	if (!game.is_empty()) {
		String python = OS::get_singleton()->get_environment("EDF6_AUTHORING_SUITE_PYTHON").strip_edges();
		if (python.is_empty()) {
			python = "python";
		}
		String tools = OS::get_singleton()->get_environment("EDF6_AUTHORING_SUITE_NATIVE_TOOLS").strip_edges();
		if (tools.is_empty()) {
			const String backend = OS::get_singleton()->get_environment("EDF6_AUTHORING_SUITE_BACKEND").strip_edges();
			if (!backend.is_empty()) {
				tools = backend.path_join("../../Automation/knowledge_integration").simplify_path();
			}
		}
		const String script = tools.is_empty() ? String() : tools.path_join("native_new_map.py");
		if (!script.is_empty() && FileAccess::exists(script)) {
			List<String> args;
			args.push_back(script);
			args.push_back("options");
			args.push_back("--game-dir");
			args.push_back(game);
			String out;
			int code = -1;
			if (EDF6ToolLog::execute(python, args, &out, &code, true) == OK && code == 0) {
				const int json_at = out.find("{");
				const Variant parsed = json_at >= 0 ? JSON::parse_string(out.substr(json_at)) : Variant();
				if (parsed.get_type() == Variant::DICTIONARY) {
					const Dictionary doc = parsed;
					const Array weathers = doc.get("weathers", Array());
					int default_w = 0;
					for (int i = 0; i < weathers.size(); i++) {
						const Dictionary w = weathers[i];
						const String fam = w.get("family", String());
						const String pre = w.get("preset", String());
						if (fam == "IG_HEIGEN507" && pre == "FINE") {
							default_w = i;
						}
						weather_items.push_back(w);
						weather_option->add_item(w.get("label", fam + " - " + pre), i);
					}
					if (!weather_items.is_empty()) {
						weather_option->select(default_w);
					}
					const Array maps = doc.get("maps", Array());
					for (int i = 0; i < maps.size(); i++) {
						const String m = maps[i];
						map_items.push_back(m);
						surroundings_option->add_item(m, i + 1);
					}
					const Array vmaps = doc.has("vegetation_maps") ? Array(doc.get("vegetation_maps", Array())) : maps;
					for (int i = 0; i < vmaps.size(); i++) {
						const String m = vmaps[i];
						vegetation_items.push_back(m);
						vegetation_option->add_item(m, i + 1);
					}
					options_loaded = true;
				}
			}
		}
	}

	if (weather_items.is_empty()) {
		Dictionary w;
		w["family"] = "IG_HEIGEN507";
		w["preset"] = "FINE";
		w["label"] = "IG_HEIGEN507 — FINE";
		weather_items.push_back(w);
		weather_option->add_item("IG_HEIGEN507 — FINE", 0);
		weather_option->select(0);
	}
	surroundings_option->select(0);
	vegetation_option->select(0);
}

void EDF6NewMapDialog::_choose_weather_mae() {
	weather_mae_dialog->popup_centered_ratio(0.76);
}

void EDF6NewMapDialog::_weather_mae_selected(const String &p_path) {
	external_weather_mae = p_path;
	Dictionary entry;
	entry["family"] = "EXTERNAL";
	entry["preset"] = "AUTO";
	const String label = "Imported MAE/RAB — " + p_path.get_file();
	for (int i = 0; i < weather_items.size(); ++i) {
		const Dictionary prior = weather_items[i];
		if (String(prior.get("family", "")) == "EXTERNAL") {
			weather_items[i] = entry;
			weather_option->set_item_text(i, label);
			weather_option->select(i);
			return;
		}
	}
	const int index = weather_items.size();
	weather_items.push_back(entry);
	weather_option->add_item(label, index);
	weather_option->select(index);
}

void EDF6NewMapDialog::_confirmed() {
	const String family = family_edit->get_text().strip_edges().to_upper();
	if (!_valid_ig_family(family)) {
		error_label->set_text("Name must start with IG_ followed by A-Z, 0-9, and _.");
		error_label->set_visible(true);
		popup_centered();
		return;
	}
	const int step_id = step_option->get_selected_id();
	const double step_m = (step_id == 1) ? 1.0 : (step_id == 4 ? 4.0 : 2.0);
	const double size_m = size_spin->get_value();
	const int n_cells = (int)Math::round(size_m / step_m);
	const bool cave = kind_option->get_selected_id() == 1;
	if (cave && cave_tunnel_spin->get_value() > MIN(cave_radius_spin->get_value(), cave_height_spin->get_value()) / 2.0) {
		error_label->set_text("Tunnel radius must be at most half of the hall radius and height.");
		error_label->set_visible(true);
		popup_centered();
		return;
	}
	if (!cave && (int64_t)n_cells * (int64_t)n_cells > 1600000) {
		error_label->set_text("Grid exceeds 1.6M quads: use 2 m or 4 m step for large maps.");
		error_label->set_visible(true);
		popup_centered();
		return;
	}
	error_label->set_visible(false);

	Dictionary spec;
	spec["family"] = family;
	spec["kind"] = cave ? "cave" : "surface";
	if (cave) {
		spec["cave_halls"] = (int)cave_halls_spin->get_value();
		spec["cave_hall_radius"] = cave_radius_spin->get_value();
		spec["cave_hall_height"] = cave_height_spin->get_value();
		spec["cave_tunnel_radius"] = cave_tunnel_spin->get_value();
		spec["cave_roughness"] = cave_roughness_spin->get_value();
		spec["cave_waves"] = cave_waves_spin->get_value();
		spec["cave_seed"] = (int)cave_seed_spin->get_value();
		spec["cave_rocks"] = (int)cave_rocks_spin->get_value();
	}
	spec["size_m"] = size_m;
	spec["step_m"] = step_m;

	const int mat_idx = material_option->get_selected_id();
	if (mat_idx >= 0 && mat_idx < material_items.size()) {
		const Dictionary m = material_items[mat_idx];
		spec["material_family"] = m.get("family", "IG_HEIGEN507");
		spec["material_fmb"] = m.get("fmb", "IG_HEIGEN507.FMB");
		spec["material_index"] = m.get("index", 0);
	} else {
		spec["material_family"] = "IG_HEIGEN507";
		spec["material_fmb"] = "IG_HEIGEN507.FMB";
		spec["material_index"] = 0;
	}

	const int w_idx = weather_option->get_selected_id();
	if (w_idx >= 0 && w_idx < weather_items.size()) {
		const Dictionary w = weather_items[w_idx];
		spec["weather_family"] = w.get("family", "IG_HEIGEN507");
		spec["weather_preset"] = w.get("preset", "FINE");
		if (String(w.get("family", "")) == "EXTERNAL") {
			if (!FileAccess::exists(external_weather_mae)) {
				error_label->set_text("Select a native MAE with its matching sibling RAB.");
				error_label->set_visible(true);
				popup_centered();
				return;
			}
			spec["weather_mae"] = external_weather_mae;
		}
	} else {
		spec["weather_family"] = "IG_HEIGEN507";
		spec["weather_preset"] = "FINE";
	}

	const int s_idx = surroundings_option->get_selected_id();
	if (s_idx > 0 && s_idx - 1 < map_items.size()) {
		spec["surroundings_family"] = map_items[s_idx - 1];
	} else {
		spec["surroundings_family"] = String();
	}

	const int v_idx = vegetation_option->get_selected_id();
	if (v_idx > 0 && v_idx - 1 < vegetation_items.size()) {
		spec["vegetation_family"] = vegetation_items[v_idx - 1];
	} else {
		spec["vegetation_family"] = String();
	}
	spec["vegetation_density"] = vegetation_density_spin->get_value();

	hide();
	emit_signal(SNAME("map_requested"), spec);
}

void EDF6NewMapDialog::open(const String &p_suggested_family) {
	set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
	set_title("New Map");
	set_ok_button_text("Create Map");
	error_label->set_visible(false);
	if (!p_suggested_family.is_empty()) {
		family_edit->set_text(p_suggested_family);
	} else if (family_edit->get_text().strip_edges().is_empty()) {
		family_edit->set_text("IG_NEWMAP01");
	}
	_populate_defaults();
	_load_game_options();
	popup_centered(Size2(520, 0) * EDSCALE);
	family_edit->grab_focus();
	family_edit->select_all();
}

void EDF6NewMapDialog::_kind_changed(int p_index) {
	const bool cave = kind_option->get_item_id(p_index) == 1;
	for (Control *c : surface_rows) {
		c->set_visible(!cave);
	}
	for (Control *c : cave_rows) {
		c->set_visible(cave);
	}
	reset_size();
}

void EDF6NewMapDialog::_bind_methods() {
	ADD_SIGNAL(MethodInfo("map_requested", PropertyInfo(Variant::DICTIONARY, "spec")));
}

EDF6NewMapDialog::EDF6NewMapDialog() {
	VBoxContainer *root = memnew(VBoxContainer);
	root->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	add_child(root);

	Label *intro = memnew(Label);
	intro->set_text("Create an empty game-layout map (FMB terrain, collision, NAV, weather) and open it for Sculpt, Paint, All Maps and Build Map Copy.");
	intro->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	// A wrapped label measures its height at its own width, which is 0 before the first layout:
	// the dialog then grew to 739 x 3005 px at 1920 x 1080 and never shrank (UI pass 2026-12-07).
	intro->set_custom_minimum_size(Size2(560, 0) * EDSCALE);
	root->add_child(intro);

	GridContainer *grid = memnew(GridContainer);
	grid->set_columns(2);
	grid->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	root->add_child(grid);

	auto add_row = [&](const String &p_label, Control *p_ctrl, Vector<Control *> *p_group = nullptr) {
		Label *lbl = memnew(Label);
		lbl->set_text(p_label);
		grid->add_child(lbl);
		p_ctrl->set_h_size_flags(Control::SIZE_EXPAND_FILL);
		grid->add_child(p_ctrl);
		if (p_group) {
			p_group->push_back(lbl);
			p_group->push_back(p_ctrl);
		}
	};
	auto add_spin = [&](const String &p_label, double p_min, double p_max, double p_step, double p_value, const String &p_suffix,
						 const String &p_tip) {
		SpinBox *spin = memnew(SpinBox);
		spin->set_min(p_min);
		spin->set_max(p_max);
		spin->set_step(p_step);
		spin->set_value(p_value);
		spin->set_suffix(p_suffix);
		spin->set_tooltip_text(p_tip);
		add_row(p_label, spin, &cave_rows);
		return spin;
	};

	family_edit = memnew(LineEdit);
	family_edit->set_text("IG_NEWMAP01");
	family_edit->set_placeholder("IG_...");
	add_row("Map Family (IG_*):", family_edit);

	kind_option = memnew(OptionButton);
	kind_option->add_item("Surface terrain", 0);
	kind_option->add_item("Cave: halls joined by tunnels (not yet run in EDF6)", 1);
	kind_option->set_tooltip_text("A cave gets the rocks and weather of IG_CAVE503; its halls, tunnels and rocks are set below.");
	kind_option->connect(SNAME("item_selected"), callable_mp(this, &EDF6NewMapDialog::_kind_changed));
	add_row("Kind:", kind_option);

	// Same limits as native_cave_layout.GENERATED_LIMITS; the same numbers always give the same cave.
	cave_halls_spin = add_spin("Halls:", 1, 8, 1, 2, "", "Halls in a chain, each joined to the next by a tunnel.");
	cave_radius_spin = add_spin("Hall Radius:", 8, 120, 1, 28, " m", "Average half width of a hall (each hall varies a little).");
	cave_height_spin = add_spin("Hall Height:", 5, 60, 1, 13, " m", "Height of the dome above the flat hall floor.");
	cave_tunnel_spin = add_spin("Tunnel Radius:", 2.5, 15, 0.5, 5, " m", "Half width of the tunnels; at most half of the hall radius and height.");
	cave_roughness_spin = add_spin("Rock Roughness:", 0, 3, 0.1, 0.8, " m", "Bumps on walls and ceilings; floors stay flat.");
	cave_waves_spin = add_spin("Rock Waves:", 0, 5, 0.1, 2.5, " m", "Large folds of walls and ceilings, like in the game's caves; floors stay flat. 0 gives even walls.");
	cave_seed_spin = add_spin("Seed:", 0, 99999, 1, 503, "", "Another number gives other turns, rises and sizes.");
	cave_rocks_spin = add_spin("Rocks:", 1, 3, 1, 2, "", "Triplanar rocks of IG_CAVE503: hall 1 gets rock 1, hall 2 rock 2, and so on; paint them later with Paint.");

	size_spin = memnew(SpinBox);
	size_spin->set_min(64.0);
	size_spin->set_max(2500.0);
	size_spin->set_step(32.0);
	size_spin->set_value(512.0);
	size_spin->set_suffix(" m");
	add_row("Size (64 - 2500 m):", size_spin, &surface_rows);

	step_option = memnew(OptionButton);
	step_option->add_item("1 m (fine)", 1);
	step_option->add_item("2 m (game standard)", 2);
	step_option->add_item("4 m (coarse)", 4);
	step_option->select(1);
	add_row("Terrain Step:", step_option, &surface_rows);

	material_option = memnew(OptionButton);
	add_row("Starter Material:", material_option, &surface_rows);

	weather_option = memnew(OptionButton);
	HBoxContainer *weather_row = memnew(HBoxContainer);
	weather_option->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	weather_row->add_child(weather_option);
	Button *import_weather = memnew(Button);
	import_weather->set_text("Import MAE/RAB...");
	import_weather->set_tooltip_text("Select a native MAE file with its matching RAB alongside it.");
	import_weather->connect(SceneStringName(pressed), callable_mp(this, &EDF6NewMapDialog::_choose_weather_mae));
	weather_row->add_child(import_weather);
	add_row("Weather:", weather_row, &surface_rows);
	weather_mae_dialog = memnew(FileDialog);
	weather_mae_dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
	weather_mae_dialog->set_file_mode(FileDialog::FILE_MODE_OPEN_FILE);
	weather_mae_dialog->add_filter("*.MAE, *.mae", "EDF6 weather MAE");
	weather_mae_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6NewMapDialog::_weather_mae_selected));
	add_child(weather_mae_dialog);

	surroundings_option = memnew(OptionButton);
	add_row("Distant Surroundings:", surroundings_option, &surface_rows);

	vegetation_option = memnew(OptionButton);
	add_row("Vegetation:", vegetation_option, &surface_rows);

	vegetation_density_spin = memnew(SpinBox);
	vegetation_density_spin->set_min(0.1);
	vegetation_density_spin->set_max(1.0);
	vegetation_density_spin->set_step(0.05);
	vegetation_density_spin->set_value(0.25);
	add_row("Vegetation Density:", vegetation_density_spin, &surface_rows);

	error_label = memnew(Label);
	error_label->add_theme_color_override(SNAME("font_color"), Color(1.0, 0.4, 0.4));
	error_label->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	error_label->set_custom_minimum_size(Size2(560, 0) * EDSCALE);
	error_label->set_visible(false);
	root->add_child(error_label);

	connect(SceneStringName(confirmed), callable_mp(this, &EDF6NewMapDialog::_confirmed));
	_kind_changed(0);
}

#endif // TOOLS_ENABLED
