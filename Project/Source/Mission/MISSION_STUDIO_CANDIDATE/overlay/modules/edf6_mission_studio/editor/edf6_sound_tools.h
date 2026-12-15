#pragma once

#ifdef TOOLS_ENABLED

#include "../core/edf6_sound_core.h"
#include "core/variant/array.h"
#include "core/variant/dictionary.h"
#include "scene/main/node.h"

class AudioStreamPlayer;
class Button;
class Label;
class LineEdit;
class OptionButton;
class Tree;

// Plays the game's own voices, music and effects in the editor. It reads SOUND/PC of the game folder and writes nothing.
class EDF6SoundTools : public Node {
	GDCLASS(EDF6SoundTools, Node);

	static EDF6SoundTools *singleton;

	struct Entry {
		String name;
		String bank;
		uint32_t id = 0;
		float seconds = -1;
	};
	struct Bank {
		String file; // .AWB of voices, .ACB of cues
		String language; // of a voice bank; empty when it is for all languages
		bool voices = false;
		bool loaded = false; // the recordings of a voice bank
		HashMap<uint32_t, EDF6Sound::Wave> waves;
		EDF6Sound::Acb acb;
	};
	String folder; // the game folder the lists were read from
	HashMap<String, Bank> banks;
	Vector<Entry> voices;
	Vector<Entry> cues;
	HashMap<String, PackedStringArray> presets; // effect name of a mission -> cues
	int presets_from = 0; // archives indexed when the presets were read
	PackedStringArray problems;

	AudioStreamPlayer *player = nullptr;
	String language = "EN";
	uint32_t turn = 0; // another variant each time

	bool _load(String &r_error);
	bool _load_voices(Bank &p_bank, String &r_error);
	void _load_presets();
	static String _caption(const String &p_name, const String &p_language);

	struct Window {
		Tree *tree = nullptr;
		Label *text = nullptr;
		LineEdit *search = nullptr;
		OptionButton *kind = nullptr;
		OptionButton *language = nullptr;
		Button *apply = nullptr;
	} window;
	void _show();
	void _fill();
	void _play_row();
	void _apply_row();
	void _language_chosen(int p_index);
	void _closed();
	static void _volume(double p_percent);

protected:
	static void _bind_methods();

public:
	static void attach(Node *p_owner);
	static EDF6SoundTools *get_singleton() { return singleton; }
	static bool run(const String &p_tool);

	// Kinds: "voice", "bgm", "se" (names that PlaySe takes), "cue" (every effect of the banks).
	// Rows: name, text, seconds (-1 when not stated), bank. At most `p_limit` rows.
	Array find(const String &p_kind, const String &p_text, const String &p_language, int p_limit);
	// "ok" and "text" for the status line; also "bank", "seconds", "loops" when it plays.
	Dictionary play(const String &p_kind, const String &p_name, const String &p_language = String());
	void stop();
	PackedStringArray get_problems() const { return problems; } // files that could not be read

	EDF6SoundTools();
	~EDF6SoundTools();
};

#endif // TOOLS_ENABLED
