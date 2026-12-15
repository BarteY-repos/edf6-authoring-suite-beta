#include "edf6_sound_tools.h"

#ifdef TOOLS_ENABLED

#include "../core/edf6_cpk_core.h"
#include "../map/edf6_native_weather_env.h"
#include "core/io/dir_access.h"
#include "core/io/marshalls.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "core/os/os.h"
#include "core/os/time.h"
#include "edf6_mission_studio_editor_plugin.h"
#include "edf6_progress.h"
#include "editor/editor_interface.h"
#include "editor/themes/editor_scale.h"
#include "scene/audio/audio_stream_player.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/dialogs.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/option_button.h"
#include "scene/gui/slider.h"
#include "scene/gui/tree.h"
#include "scene/resources/audio_stream_wav.h"
#include "scene/scene_string_names.h"

using Plugin = EDF6MissionStudioEditorPlugin;

static const int SHOWN = 500;
static const char *KINDS[] = { "voice", "bgm", "se", "cue" };
static const char *LANGUAGES[] = { "EN", "JA", "KR", "CN" };

EDF6SoundTools *EDF6SoundTools::singleton = nullptr;

EDF6SoundTools::EDF6SoundTools() {
	singleton = this;
}

EDF6SoundTools::~EDF6SoundTools() {
	if (singleton == this) {
		singleton = nullptr;
	}
}

void EDF6SoundTools::_bind_methods() {
	ClassDB::bind_method(D_METHOD("find", "kind", "text", "language", "limit"), &EDF6SoundTools::find);
	ClassDB::bind_method(D_METHOD("play", "kind", "name", "language"), &EDF6SoundTools::play, DEFVAL(String()));
	ClassDB::bind_method(D_METHOD("stop"), &EDF6SoundTools::stop);
	ClassDB::bind_method(D_METHOD("get_problems"), &EDF6SoundTools::get_problems);
}

void EDF6SoundTools::attach(Node *p_owner) {
	EDF6SoundTools *tools = memnew(EDF6SoundTools);
	tools->set_name("EDF6SoundTools");
	p_owner->add_child(tools);
	tools->player = memnew(AudioStreamPlayer);
	tools->add_child(tools->player);
	_volume(50);
}

bool EDF6SoundTools::run(const String &p_tool) {
	if (!singleton || !Plugin::active || p_tool != "@tool_sounds") {
		return false;
	}
	singleton->_show();
	return true;
}

void EDF6SoundTools::_volume(double p_percent) {
	if (singleton && singleton->player) {
		singleton->player->set_volume_linear(p_percent / 100.0);
	}
}

bool EDF6SoundTools::_load(String &r_error) {
	const String game = Plugin::active ? Plugin::active->selected_game_dir : String();
	if (game.is_empty()) {
		r_error = "Choose the EDF6 game folder first.";
		return false;
	}
	_load_presets();
	if (game == folder) {
		return true;
	}
	const String path = game.path_join("SOUND/PC");
	if (!DirAccess::dir_exists_absolute(path)) {
		r_error = "The game folder has no SOUND/PC folder.";
		return false;
	}
	stop();
	banks.clear();
	voices.clear();
	cues.clear();
	problems.clear();
	EDF6Progress::Scope progress("Sounds");
	EDF6Progress::phase("Reading the sound lists of the game", 0.1f, 0.9f);
	PackedStringArray files = DirAccess::get_files_at(path);
	files.sort();
	for (const String &file : files) {
		const String upper = file.to_upper();
		Vector<EDF6Sound::Cue> found;
		Bank bank;
		String error, name;
		if (upper.ends_with("_LIST.AWE")) {
			name = file.substr(0, file.length() - 9);
			bank.file = path.path_join(name + ".AWB");
			if (!FileAccess::exists(bank.file)) {
				continue; // a list of an older format next to the lists of each language
			}
			bank.voices = true;
			bank.language = name.get_extension().to_upper();
			EDF6Sound::read_awe(path.path_join(file), found, error);
		} else if (upper.ends_with(".ACB")) {
			name = file.get_basename();
			bank.file = path.path_join(file);
			if (bank.acb.open(bank.file, error)) {
				found = bank.acb.get_cues();
			}
		} else {
			continue;
		}
		if (!error.is_empty()) {
			problems.push_back(error);
			continue;
		}
		Vector<Entry> &list = bank.voices ? voices : cues;
		for (const EDF6Sound::Cue &cue : found) {
			Entry entry;
			entry.name = cue.name;
			entry.bank = name;
			entry.id = cue.id;
			entry.seconds = cue.seconds;
			list.push_back(entry);
		}
		banks.insert(name, bank);
	}
	if (banks.is_empty()) {
		r_error = problems.is_empty() ? String("The game folder has no sound banks.") : problems[0];
		return false;
	}
	folder = game;
	return true;
}

bool EDF6SoundTools::_load_voices(Bank &p_bank, String &r_error) {
	if (!p_bank.loaded) {
		Ref<FileAccess> f = FileAccess::open(p_bank.file, FileAccess::READ);
		p_bank.loaded = EDF6Sound::read_awb(p_bank.file, 0, f.is_valid() ? f->get_length() : 0, p_bank.waves, r_error);
	}
	return p_bank.loaded;
}

static void _strings(const Variant &p_value, PackedStringArray &r_out) {
	if (p_value.get_type() == Variant::STRING) {
		if (!String(p_value).is_empty()) {
			r_out.push_back(p_value);
		}
	} else if (p_value.get_type() == Variant::ARRAY) {
		const Array values = p_value;
		for (int i = 0; i < values.size(); i++) {
			_strings(Dictionary(values[i]).get("value", Variant()), r_out);
		}
	}
}

// PlaySe of a mission takes a name of SEPRESET.SGO, not the name of a cue.
void EDF6SoundTools::_load_presets() {
	const int indexed = Plugin::active->catalog_archives.size();
	if (indexed == presets_from) {
		return;
	}
	presets_from = indexed;
	presets.clear();
	for (const auto &archive : Plugin::active->catalog_archives) {
		for (int i = 0; archive.index.valid && i < archive.index.entries.size(); i++) {
			if (archive.index.entries[i].virtual_path.replace("\\", "/").to_lower().trim_prefix("/") != "sound/sepreset.sgo") {
				continue;
			}
			const EDF6CpkCore::ReadResult file = EDF6CpkCore::read_entry(archive.index, i);
			String error;
			const Array rows = file.valid ? Array(EDF6NativeWeatherEnv::parse_dsgo(file.data, error).get("variables", Array())) : Array();
			for (int r = 0; r < rows.size(); r++) {
				const Dictionary row = rows[r];
				PackedStringArray names;
				_strings(row.get("value", Variant()), names);
				if (row.has("name") && !names.is_empty()) {
					presets.insert(row["name"], names);
				}
			}
		}
	}
}

// Voices with _S or _E at the end say the line that stands without it.
String EDF6SoundTools::_caption(const String &p_name, const String &p_language) {
	const HashMap<String, String> &lines = Plugin::active->mission_voice_lines[p_language == "JA" ? 1 : p_language == "CN" ? 2 : p_language == "KR" ? 4 : 0];
	const String *line = lines.getptr(p_name);
	if (line) {
		return line->replace("\n", " ");
	}
	line = p_name.ends_with("_S") || p_name.ends_with("_E") ? lines.getptr(p_name.left(p_name.length() - 2)) : nullptr;
	return line ? line->replace("\n", " ") + "  (text of " + p_name.left(p_name.length() - 2) + ")" : String();
}

Array EDF6SoundTools::find(const String &p_kind, const String &p_text, const String &p_language, int p_limit) {
	Array out;
	String error;
	if (!_load(error)) {
		return out;
	}
	const PackedStringArray words = p_text.to_lower().split(" ", false);
	auto add = [&](const String &name, const String &text, float seconds, const String &bank) {
		const String all = (name + " " + text + " " + bank).to_lower();
		for (const String &word : words) {
			if (!all.contains(word)) {
				return;
			}
		}
		Dictionary row;
		row["name"] = name;
		row["text"] = text;
		row["seconds"] = seconds;
		row["bank"] = bank;
		out.push_back(row);
	};
	if (p_kind == "voice") {
		// Voices with a text come first; the others are short calls and creature voices.
		for (const bool with_text : { true, false }) {
			for (const Entry &entry : voices) {
				const int count = out.size();
				if (count >= p_limit) {
					break;
				}
				Bank &bank = banks[entry.bank];
				if (!bank.language.is_empty() && bank.language != p_language) {
					continue;
				}
				const String text = _caption(entry.name, p_language);
				if (text.is_empty() == with_text) {
					continue;
				}
				add(entry.name, text, -1, entry.bank);
				if (out.size() > count) {
					Dictionary row = out[count];
					const EDF6Sound::Wave *wave = _load_voices(bank, error) ? bank.waves.getptr(entry.id) : nullptr;
					row["seconds"] = wave ? EDF6Sound::wave_seconds(*wave) : -1.0f;
				}
			}
		}
	} else if (p_kind == "se") {
		for (const KeyValue<String, PackedStringArray> &preset : presets) {
			if (out.size() >= p_limit) {
				break;
			}
			add(preset.key, String(", ").join(preset.value), -1, "SEPRESET");
		}
	} else {
		for (const Entry &entry : cues) {
			if (out.size() >= p_limit) {
				break;
			}
			if ((p_kind == "bgm") == entry.bank.to_upper().contains("_MUSIC")) {
				add(entry.name, String(), entry.seconds, entry.bank);
			}
		}
	}
	return out;
}

Dictionary EDF6SoundTools::play(const String &p_kind, const String &p_name, const String &p_language) {
	Dictionary out;
	out["ok"] = false;
	String error;
	if (!_load(error)) {
		out["text"] = error;
		return out;
	}
	const String wanted = p_language.is_empty() ? language : p_language;
	String name = p_name, note;
	if (p_kind == "voice" && name.contains_char('*')) { // the game puts the letter of the speaker's variant here
		name = name.replace("*", "A");
		note = "  |  plays " + name;
	}
	if (p_kind == "se") {
		if (presets.is_empty()) {
			out["text"] = "Refresh the asset index first: the names of mission effects are in the game archives.";
			return out;
		}
		const PackedStringArray *names = presets.getptr(p_name);
		if (!names) {
			out["text"] = "The game has no effect preset with this name: " + p_name;
			return out;
		}
		name = (*names)[0];
		note = "  |  plays " + name + (names->size() > 1 ? vformat(", one of %d for different ground", names->size()) : String());
	}
	const Entry *entry = nullptr;
	int same = 0;
	for (const Entry &candidate : p_kind == "voice" ? voices : cues) {
		if (candidate.name != name) {
			continue;
		}
		const String &of = banks[candidate.bank].language;
		if (of.is_empty() || of == wanted) {
			entry = entry ? entry : &candidate;
			same++;
		}
	}
	if (!entry) {
		out["text"] = "The sound banks of the game have no recording with this name: " + name;
		return out;
	}
	if (same > 1) {
		note += vformat("  |  %d banks have this name", same);
	}
	Bank &bank = banks[entry->bank];
	EDF6Sound::Play found;
	found.random = ++turn * 7919u + uint32_t(Time::get_singleton()->get_ticks_usec());
	EDF6Sound::Pcm pcm;
	bool good = true;
	if (bank.voices) {
		good = _load_voices(bank, error);
		const EDF6Sound::Wave *wave = bank.waves.getptr(entry->id);
		if (good && !wave) {
			good = false;
			error = "The recording is not in the sound bank.";
		} else if (good) {
			EDF6Sound::Play::Part part;
			part.wave = *wave;
			found.parts.push_back(part);
		}
	} else {
		good = bank.acb.find(entry->id, found, error);
	}
	if (!good || !EDF6Sound::render(found.parts, pcm, error)) {
		out["text"] = p_name + ": " + error;
		return out;
	}
	// Layers together may be louder than one recording can hold.
	const float *in = pcm.samples.ptr();
	float peak = 1.0f;
	for (int64_t i = 0; i < pcm.samples.size(); i++) {
		peak = MAX(peak, Math::abs(in[i]));
	}
	Vector<uint8_t> data;
	data.resize(pcm.samples.size() * 2);
	uint8_t *bytes = data.ptrw();
	for (int64_t i = 0; i < pcm.samples.size(); i++) {
		encode_uint16(uint16_t(int16_t(Math::round(in[i] / peak * 32767.0f))), bytes + i * 2);
	}
	Ref<AudioStreamWAV> stream;
	stream.instantiate();
	stream->set_format(AudioStreamWAV::FORMAT_16_BITS);
	stream->set_mix_rate(pcm.rate);
	stream->set_stereo(pcm.channels == 2);
	stream->set_data(data);
	if (pcm.loop_begin >= 0) {
		stream->set_loop_mode(AudioStreamWAV::LOOP_FORWARD);
		stream->set_loop_begin(pcm.loop_begin);
		stream->set_loop_end(pcm.loop_end);
	}
	player->set_stream(stream);
	player->play();
	const double seconds = double(pcm.frames()) / pcm.rate;
	if (pcm.loop_begin >= 0) {
		note += "  |  loops until Stop";
	}
	if (found.variants) {
		note += "  |  has variants, Play again may pick another";
	}
	if (found.skipped) {
		note += "  |  a part of it cannot be read";
	}
	out["ok"] = true;
	out["bank"] = entry->bank;
	out["seconds"] = seconds;
	out["loops"] = pcm.loop_begin >= 0;
	out["text"] = p_name + vformat("  |  %.1f s  |  ", seconds) + entry->bank + note;
	return out;
}

void EDF6SoundTools::stop() {
	if (player) {
		player->stop();
		player->set_stream(Ref<AudioStream>());
	}
}

// ---- The window ----

void EDF6SoundTools::_show() {
	if (window.tree) {
		return;
	}
	AcceptDialog *dialog = memnew(AcceptDialog);
	dialog->set_title("Sounds of the Game");
	dialog->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
	dialog->set_exclusive(false); // an action can be selected while it is open
	dialog->set_ok_button_text("Close");
	VBoxContainer *column = memnew(VBoxContainer);
	dialog->add_child(column);
	HBoxContainer *top = memnew(HBoxContainer);
	column->add_child(top);
	window.kind = memnew(OptionButton);
	for (const char *name : { "Voices", "Music", "Effects for PlaySe", "All effects (listen only)" }) {
		window.kind->add_item(name);
	}
	window.kind->connect(SceneStringName(item_selected), callable_mp(this, &EDF6SoundTools::_fill).unbind(1));
	top->add_child(window.kind);
	window.language = memnew(OptionButton);
	for (const char *name : { "English", "Japanese", "Korean", "Chinese" }) {
		window.language->add_item(name);
	}
	for (int i = 0; i < 4; i++) {
		if (language == LANGUAGES[i]) {
			window.language->select(i);
		}
	}
	window.language->connect(SceneStringName(item_selected), callable_mp(this, &EDF6SoundTools::_language_chosen));
	top->add_child(window.language);
	window.search = memnew(LineEdit);
	window.search->set_placeholder("Search name, text or bank...");
	window.search->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	window.search->connect(SceneStringName(text_changed), callable_mp(this, &EDF6SoundTools::_fill).unbind(1));
	top->add_child(window.search);

	window.tree = memnew(Tree);
	window.tree->set_columns(4);
	window.tree->set_column_titles_visible(true);
	const char *titles[] = { "Name", "Text", "Length", "Bank" };
	const int ratios[] = { 4, 8, 1, 3 };
	for (int i = 0; i < 4; i++) {
		window.tree->set_column_title(i, titles[i]);
		window.tree->set_column_expand_ratio(i, ratios[i]);
	}
	window.tree->set_hide_root(true);
	window.tree->set_select_mode(Tree::SELECT_ROW);
	window.tree->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	window.tree->connect("item_activated", callable_mp(this, &EDF6SoundTools::_play_row));
	column->add_child(window.tree);

	HBoxContainer *bottom = memnew(HBoxContainer);
	column->add_child(bottom);
	Button *play_button = memnew(Button);
	play_button->set_text("Play");
	play_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6SoundTools::_play_row));
	bottom->add_child(play_button);
	Button *stop_button = memnew(Button);
	stop_button->set_text("Stop");
	stop_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6SoundTools::stop));
	bottom->add_child(stop_button);
	Label *volume_label = memnew(Label);
	volume_label->set_text("Volume");
	bottom->add_child(volume_label);
	HSlider *volume = memnew(HSlider);
	volume->set_custom_minimum_size(Size2(120 * EDSCALE, 0));
	volume->set_v_size_flags(Control::SIZE_SHRINK_CENTER);
	volume->set_value(player->get_volume_linear() * 100.0);
	volume->connect(SceneStringName(value_changed), callable_mp_static(&EDF6SoundTools::_volume));
	bottom->add_child(volume);
	window.apply = memnew(Button);
	window.apply->set_text("Use in the Selected Action");
	window.apply->set_tooltip_text("Puts the name into the action selected in the mission. Undo takes it back.");
	window.apply->connect(SceneStringName(pressed), callable_mp(this, &EDF6SoundTools::_apply_row));
	bottom->add_child(window.apply);
	window.text = memnew(Label);
	window.text->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	window.text->set_custom_minimum_size(Size2(440, 24) * EDSCALE);
	column->add_child(window.text);

	EditorInterface::get_singleton()->get_base_control()->add_child(dialog);
	_fill();
	dialog->popup_centered_clamped(Size2i(1100, 620) * EDSCALE);
	dialog->connect(SceneStringName(visibility_changed), callable_mp(this, &EDF6SoundTools::_closed), Object::CONNECT_ONE_SHOT);
	dialog->connect(SceneStringName(visibility_changed), callable_mp(static_cast<Node *>(dialog), &Node::queue_free), Object::CONNECT_ONE_SHOT | Object::CONNECT_DEFERRED);
}

void EDF6SoundTools::_closed() {
	stop();
	window = Window();
}

void EDF6SoundTools::_language_chosen(int p_index) {
	language = LANGUAGES[CLAMP(p_index, 0, 3)];
	_fill();
}

void EDF6SoundTools::_fill() {
	if (!window.tree) {
		return;
	}
	window.tree->clear();
	const String kind = KINDS[MAX(window.kind->get_selected(), 0)];
	window.language->set_visible(kind == "voice");
	window.apply->set_disabled(kind == "cue");
	window.tree->set_column_title(1, kind == "se" ? "Plays" : "Text");
	String error;
	if (!_load(error)) {
		window.text->set_text(error);
		return;
	}
	const Array rows = find(kind, window.search->get_text(), language, SHOWN + 1);
	TreeItem *root = window.tree->create_item();
	for (int i = 0; i < MIN(rows.size(), SHOWN); i++) {
		const Dictionary row = rows[i];
		TreeItem *item = window.tree->create_item(root);
		const double seconds = row["seconds"];
		item->set_text(0, row["name"]);
		item->set_text(1, row["text"]);
		item->set_tooltip_text(1, row["text"]);
		item->set_text(2, seconds >= 0 ? String::num(seconds, 1) + " s" : kind == "bgm" || kind == "cue" ? String("loops") : String());
		item->set_text(3, row["bank"]);
	}
	String text = rows.size() > SHOWN ? vformat("The first %d are shown. Type to narrow the list.", SHOWN) : vformat("%d shown. Double-click plays.", rows.size());
	if (kind == "se" && presets.is_empty()) {
		text = "Refresh the asset index first: the names of mission effects are in the game archives.";
	} else if (kind == "voice" && Plugin::active->mission_voice_lines[0].is_empty()) {
		text += " Refresh the asset index to see what the voices say.";
	}
	if (!problems.is_empty()) {
		text += vformat(" %d sound file(s) could not be read: ", problems.size()) + problems[0];
	}
	window.text->set_text(text);
}

void EDF6SoundTools::_play_row() {
	TreeItem *item = window.tree ? window.tree->get_selected() : nullptr;
	if (!item) {
		return;
	}
	const Dictionary result = play(KINDS[MAX(window.kind->get_selected(), 0)], item->get_text(0));
	window.text->set_text(result["text"]);
}

void EDF6SoundTools::_apply_row() {
	TreeItem *item = window.tree ? window.tree->get_selected() : nullptr;
	if (!item) {
		return;
	}
	const String kind = KINDS[MAX(window.kind->get_selected(), 0)];
	if (kind == "voice") {
		Plugin::active->_apply_dialogue_key_value(item->get_text(0), kind);
	} else if (kind != "cue") {
		Plugin::active->_apply_audio_key_value(item->get_text(0), kind);
	}
	window.text->set_text(Plugin::active->status_label ? Plugin::active->status_label->get_text() : String());
}

#endif // TOOLS_ENABLED
