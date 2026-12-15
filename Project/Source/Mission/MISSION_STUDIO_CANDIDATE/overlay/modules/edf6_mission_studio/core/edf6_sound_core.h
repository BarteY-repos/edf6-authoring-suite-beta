#pragma once

#include "core/string/ustring.h"
#include "core/templates/hash_map.h"
#include "core/templates/vector.h"

// Reads the game's sound banks: CRI HCA recordings, .AWB wave lists, .AWE voice names and .ACB cues.
// Read only. A damaged file gives an error, not a crash.
namespace EDF6Sound {

struct Pcm {
	int channels = 0;
	int rate = 0;
	Vector<float> samples; // interleaved
	int64_t loop_begin = -1; // in frames; -1 when the recording does not loop
	int64_t loop_end = -1;
	int64_t frames() const { return channels ? samples.size() / channels : 0; }
};

// Only what EDF6 uses: versions 2 and 3, not encrypted, no joint stereo. Anything else is refused.
bool decode_hca(const Vector<uint8_t> &p_data, Pcm &r_pcm, String &r_error);

// One recording inside a file.
struct Wave {
	String file;
	uint64_t offset = 0;
	uint64_t size = 0;
};

// The recordings of an AWB that starts at `p_base` of a file, by their id.
bool read_awb(const String &p_file, uint64_t p_base, uint64_t p_size, HashMap<uint32_t, Wave> &r_waves, String &r_error);

// Length of a recording, from its header; -1 when it cannot be read.
float wave_seconds(const Wave &p_wave);

struct Cue {
	String name;
	uint32_t id = 0; // recording id of a voice, cue index of an .ACB
	float seconds = -1; // of an .ACB cue; -1 when it never ends
};

// Voice names of a _LIST.AWE. The lengths in it are left out: every language has those of an older Japanese recording.
bool read_awe(const String &p_file, Vector<Cue> &r_cues, String &r_error);

// What a cue plays: recordings and the moment each one starts.
struct Play {
	struct Part {
		Wave wave;
		float start = 0;
	};
	uint32_t random = 0; // in: picks the variant where a cue has several
	Vector<Part> parts;
	bool variants = false; // the cue has several variants, one was picked
	int skipped = 0; // parts of a kind that is not read
};

class Acb {
	struct Table {
		struct Column {
			int type = 0;
			bool per_row = false;
			bool empty = false;
			uint64_t at = 0; // in the row, or in the table for a constant
		};
		Vector<uint8_t> data;
		uint32_t rows = 0;
		uint32_t width = 0;
		uint64_t rows_at = 0;
		uint64_t strings_at = 0;
		uint64_t data_at = 0;
		HashMap<String, Column> columns;

		bool open(const Vector<uint8_t> &p_data, String &r_error);
		const uint8_t *cell(const String &p_name, uint32_t p_row, int &r_type) const;
		uint32_t number(const String &p_name, uint32_t p_row, uint32_t p_default) const;
		String text(const String &p_name, uint32_t p_row) const;
		bool range(const String &p_name, uint32_t p_row, uint64_t &r_at, uint64_t &r_size) const;
		Vector<uint8_t> bytes(const String &p_name, uint32_t p_row) const;
	};

	String file;
	Table cues, synths, sequences, tracks, events, waves, block_sequences, blocks;
	Vector<Cue> names;
	uint64_t memory_at = 0;
	uint64_t memory_size = 0;
	Vector<String> streams;
	HashMap<uint32_t, Wave> memory_waves;
	HashMap<uint32_t, HashMap<uint32_t, Wave>> stream_waves;

	bool _wave(uint32_t p_index, Wave &r_wave, String &r_error);
	bool _reference(int p_type, uint32_t p_index, float p_start, int p_depth, Play &r_play, String &r_error);
	bool _track(uint32_t p_track, float p_start, int p_depth, Play &r_play, String &r_error);

public:
	bool open(const String &p_file, String &r_error);
	const Vector<Cue> &get_cues() const { return names; }
	bool find(uint32_t p_cue, Play &r_play, String &r_error);
};

// All parts in one recording. A single part keeps its rate and its loop.
bool render(const Vector<Play::Part> &p_parts, Pcm &r_pcm, String &r_error);

} // namespace EDF6Sound
