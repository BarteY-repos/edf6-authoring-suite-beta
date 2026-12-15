#include "edf6_sound_core.h"

#include "core/io/file_access.h"
#include "core/math/math_funcs.h"

#include <cstring>

namespace EDF6Sound {

static uint32_t be16(const uint8_t *p) {
	return (uint32_t(p[0]) << 8) | p[1];
}

static uint32_t be32(const uint8_t *p) {
	return (be16(p) << 16) | be16(p + 2);
}

static uint32_t le(const uint8_t *p, int p_size) {
	uint32_t v = 0;
	for (int i = p_size - 1; i >= 0; i--) {
		v = (v << 8) | p[i];
	}
	return v;
}

static Vector<uint8_t> _read(const String &p_file, uint64_t p_at, uint64_t p_size, String &r_error) {
	Vector<uint8_t> data;
	Ref<FileAccess> f = FileAccess::open(p_file, FileAccess::READ);
	if (f.is_null()) {
		r_error = "Cannot open " + p_file;
		return data;
	}
	const uint64_t length = f->get_length();
	if (p_size == 0 || p_size > 0x10000000 || p_at > length || p_size > length - p_at) {
		r_error = "The sound file is cut short: " + p_file;
		return data;
	}
	f->seek(p_at);
	data.resize(p_size);
	if (f->get_buffer(data.ptrw(), p_size) != p_size) {
		data.clear();
		r_error = "Cannot read " + p_file;
	}
	return data;
}

// A text that ends with a zero; false when it runs past the data.
static bool _string(const Vector<uint8_t> &p_data, uint64_t p_at, String &r_text) {
	const uint64_t size = p_data.size();
	const uint8_t *d = p_data.ptr();
	uint64_t end = p_at;
	while (end < size && d[end]) {
		end++;
	}
	if (end >= size) {
		return false;
	}
	r_text = String::utf8(reinterpret_cast<const char *>(d + p_at), end - p_at);
	return true;
}

// ---- Lists ----

bool read_awb(const String &p_file, uint64_t p_base, uint64_t p_size, HashMap<uint32_t, Wave> &r_waves, String &r_error) {
	const Vector<uint8_t> head = _read(p_file, p_base, 16, r_error);
	if (head.is_empty()) {
		return false;
	}
	const uint8_t *h = head.ptr();
	const int offset_size = h[5], id_size = h[6];
	const uint32_t count = le(h + 8, 4), align = le(h + 12, 2);
	if (memcmp(h, "AFS2", 4) != 0 || (offset_size != 2 && offset_size != 4) || (id_size != 2 && id_size != 4) || align == 0 || count > 1000000) {
		r_error = "Not a list of recordings the editor knows: " + p_file;
		return false;
	}
	const Vector<uint8_t> table = _read(p_file, p_base + 16, uint64_t(count) * (id_size + offset_size) + offset_size, r_error);
	if (table.is_empty()) {
		return false;
	}
	const uint8_t *ids = table.ptr(), *offsets = ids + uint64_t(count) * id_size;
	for (uint64_t i = 0; i < count; i++) {
		Wave wave;
		wave.file = p_file;
		const uint64_t from = (uint64_t(le(offsets + i * offset_size, offset_size)) + align - 1) / align * align;
		const uint64_t to = le(offsets + (i + 1) * offset_size, offset_size);
		if (from >= to || to > p_size) {
			continue;
		}
		wave.offset = p_base + from;
		wave.size = to - from;
		r_waves.insert(le(ids + i * id_size, id_size), wave);
	}
	return true;
}

float wave_seconds(const Wave &p_wave) {
	String error;
	const Vector<uint8_t> head = _read(p_wave.file, p_wave.offset, 24, error); // "fmt" is always the first block
	if (head.is_empty()) {
		return -1;
	}
	const uint8_t *d = head.ptr();
	const uint32_t rate = be32(d + 12) & 0xFFFFFF;
	const int64_t frames = int64_t(be32(d + 16)) * 1024 - be16(d + 20) - be16(d + 22);
	return (d[8] & 0x7F) == 'f' && rate && frames > 0 ? float(double(frames) / rate) : -1;
}

bool read_awe(const String &p_file, Vector<Cue> &r_cues, String &r_error) {
	Ref<FileAccess> f = FileAccess::open(p_file, FileAccess::READ);
	const Vector<uint8_t> data = _read(p_file, 0, f.is_valid() ? f->get_length() : 0, r_error);
	if (data.is_empty()) {
		return false;
	}
	const uint8_t *d = data.ptr();
	const uint64_t size = data.size();
	const String unknown = "Not a voice list the editor knows: " + p_file;
	if (size < 24 || memcmp(d, "AWBE", 4) != 0) {
		r_error = unknown;
		return false;
	}
	const uint32_t version = le(d + 4, 2);
	const uint64_t count = le(d + 8, 4), names = le(d + 12, 4), ids = le(d + 16, 4);
	if ((version != 0x100 && version != 0x200) || names + count * 4 > size || ids + count * 2 > size) {
		r_error = unknown;
		return false;
	}
	r_cues.resize(count);
	for (uint64_t i = 0; i < count; i++) {
		Cue &cue = r_cues.write[i];
		const uint64_t at = names + i * 4; // a name's place counts from its own entry
		if (!_string(data, at + le(d + at, 4), cue.name)) {
			r_cues.clear();
			r_error = unknown;
			return false;
		}
		cue.id = le(d + ids + i * 2, 2);
	}
	return true;
}

// ---- ACB ----

static int _cell_size(int p_type) {
	static const int sizes[] = { 1, 1, 2, 2, 4, 4, 8, 8, 4, 8, 4, 8 };
	return p_type >= 0 && p_type < 12 ? sizes[p_type] : 0;
}

bool Acb::Table::open(const Vector<uint8_t> &p_data, String &r_error) {
	data = p_data;
	const uint8_t *d = data.ptr();
	const uint64_t size = data.size();
	auto damaged = [&]() {
		r_error = "The sound bank is damaged.";
		rows = 0;
		return false;
	};
	if (size < 32 || memcmp(d, "@UTF", 4) != 0) {
		return damaged();
	}
	rows_at = 8 + be16(d + 10);
	strings_at = 8 + uint64_t(be32(d + 12));
	data_at = 8 + uint64_t(be32(d + 16));
	const uint32_t count = be16(d + 24);
	width = be16(d + 26);
	rows = be32(d + 28);
	if (rows_at + uint64_t(rows) * width > size) {
		return damaged();
	}
	uint64_t at = 32, row = 0;
	for (uint32_t i = 0; i < count; i++) {
		String name;
		if (at + 5 > size || !_string(data, strings_at + be32(d + at + 1), name)) {
			return damaged();
		}
		const int flags = d[at];
		at += 5;
		Column column;
		column.type = flags & 0x0F;
		const int cell_size = _cell_size(column.type);
		if (cell_size == 0) {
			return damaged();
		}
		if (flags & 0x20) { // one value for all rows
			column.at = at;
			at += cell_size;
			if (at > size) {
				return damaged();
			}
		} else if (flags & 0x40) {
			column.per_row = true;
			column.at = row;
			row += cell_size;
			column.empty = row > width; // the game's banks name three columns more than their row holds
		} else {
			column.empty = true;
		}
		columns.insert(name, column);
	}
	return true;
}

const uint8_t *Acb::Table::cell(const String &p_name, uint32_t p_row, int &r_type) const {
	const Column *column = columns.getptr(p_name);
	if (!column || column->empty || p_row >= rows) {
		return nullptr;
	}
	r_type = column->type;
	return data.ptr() + (column->per_row ? rows_at + uint64_t(p_row) * width + column->at : column->at);
}

uint32_t Acb::Table::number(const String &p_name, uint32_t p_row, uint32_t p_default) const {
	int type = 0;
	const uint8_t *p = cell(p_name, p_row, type);
	if (!p || type > 5) {
		return p_default;
	}
	return _cell_size(type) == 1 ? p[0] : _cell_size(type) == 2 ? be16(p) : be32(p);
}

String Acb::Table::text(const String &p_name, uint32_t p_row) const {
	int type = 0;
	const uint8_t *p = cell(p_name, p_row, type);
	String out;
	if (p && type == 10) {
		_string(data, strings_at + be32(p), out);
	}
	return out;
}

bool Acb::Table::range(const String &p_name, uint32_t p_row, uint64_t &r_at, uint64_t &r_size) const {
	int type = 0;
	const uint8_t *p = cell(p_name, p_row, type);
	if (!p || type != 11 || be32(p + 4) == 0) {
		return false;
	}
	r_at = data_at + be32(p);
	r_size = be32(p + 4);
	return true;
}

Vector<uint8_t> Acb::Table::bytes(const String &p_name, uint32_t p_row) const {
	uint64_t at = 0, size = 0;
	if (!range(p_name, p_row, at, size) || at + size > uint64_t(data.size())) {
		return Vector<uint8_t>();
	}
	return data.slice(at, at + size);
}

bool Acb::open(const String &p_file, String &r_error) {
	file = p_file;
	// Only the tables are read; the recordings stay on the disk.
	const Vector<uint8_t> head = _read(p_file, 0, 32, r_error);
	if (head.is_empty() || memcmp(head.ptr(), "@UTF", 4) != 0) {
		r_error = "Not a sound bank: " + p_file;
		return false;
	}
	Table top;
	if (!top.open(_read(p_file, 0, uint64_t(be32(head.ptr() + 16)) + 8, r_error), r_error)) {
		return false;
	}
	auto table = [&](const char *p_name, Table &r_table) {
		uint64_t at = 0, size = 0;
		return !top.range(p_name, 0, at, size) || r_table.open(_read(p_file, at, size, r_error), r_error);
	};
	Table cue_names, stream_names;
	if (!table("CueNameTable", cue_names) || !table("CueTable", cues) || !table("SynthTable", synths) || !table("SequenceTable", sequences) ||
			!table("TrackTable", tracks) || !table("TrackEventTable", events) || !table("WaveformTable", waves) || !table("BlockSequenceTable", block_sequences) ||
			!table("BlockTable", blocks)) {
		return false;
	}
	String none; // a bank without streamed recordings has zeros here
	uint64_t stream_at = 0, stream_size = 0;
	if (top.range("StreamAwbHash", 0, stream_at, stream_size)) {
		stream_names.open(_read(p_file, stream_at, stream_size, none), none);
	}
	top.range("AwbFile", 0, memory_at, memory_size);
	for (uint32_t i = 0; i < stream_names.rows; i++) {
		streams.push_back(stream_names.text("Name", i));
	}
	for (uint32_t i = 0; i < cue_names.rows; i++) {
		Cue cue;
		cue.name = cue_names.text("CueName", i);
		cue.id = cue_names.number("CueIndex", i, 0xFFFF);
		const uint32_t length = cues.number("Length", cue.id, 0xFFFFFFFF); // ms; all ones when it never ends
		cue.seconds = length == 0xFFFFFFFF ? -1.0f : length / 1000.0f;
		names.push_back(cue);
	}
	return true;
}

bool Acb::_wave(uint32_t p_index, Wave &r_wave, String &r_error) {
	if (p_index >= waves.rows) {
		r_error = "The sound bank is damaged.";
		return false;
	}
	const bool stream = waves.number("Streaming", p_index, 0) != 0;
	const HashMap<uint32_t, Wave> *list = &memory_waves;
	if (stream) {
		const uint32_t port = waves.number("StreamAwbPortNo", p_index, 0);
		if (port >= uint32_t(streams.size())) {
			r_error = "The sound bank does not say where this recording is.";
			return false;
		}
		if (!stream_waves.has(port)) {
			const String path = file.get_base_dir().path_join(streams[port].to_upper() + ".AWB");
			Ref<FileAccess> f = FileAccess::open(path, FileAccess::READ);
			HashMap<uint32_t, Wave> found;
			if (!read_awb(path, 0, f.is_valid() ? f->get_length() : 0, found, r_error)) {
				return false;
			}
			stream_waves.insert(port, found);
		}
		list = stream_waves.getptr(port);
	} else if (memory_waves.is_empty() && (memory_size == 0 || !read_awb(file, memory_at, memory_size, memory_waves, r_error))) {
		r_error = r_error.is_empty() ? String("The sound bank has no recordings.") : r_error;
		return false;
	}
	const Wave *found = list->getptr(waves.number(stream ? "StreamAwbId" : "MemoryAwbId", p_index, 0xFFFF));
	if (!found) {
		r_error = "The recording is not in the sound bank.";
		return false;
	}
	r_wave = *found;
	return true;
}

bool Acb::_track(uint32_t p_track, float p_start, int p_depth, Play &r_play, String &r_error) {
	const Vector<uint8_t> commands = events.bytes("Command", tracks.number("EventIndex", p_track, 0xFFFF));
	const uint8_t *c = commands.ptr();
	for (int at = 0; at + 3 <= commands.size();) {
		const uint32_t code = be16(c + at);
		const int size = c[at + 2];
		at += 3;
		if (at + size > commands.size()) {
			break;
		}
		if ((code == 2000 || code == 2003) && size >= 4) { // starts a sound
			if (!_reference(be16(c + at), be16(c + at + 2), p_start, p_depth + 1, r_play, r_error)) {
				return false;
			}
		} else if (code == 2001 && size == 4) { // waits, in ms
			p_start += be32(c + at) / 1000.0f;
		}
		at += size;
	}
	return true;
}

bool Acb::_reference(int p_type, uint32_t p_index, float p_start, int p_depth, Play &r_play, String &r_error) {
	if (p_type == 0) {
		return true;
	}
	if (p_depth > 8 || r_play.parts.size() >= 64 || p_start > 120.0f) {
		r_play.skipped++;
		return true;
	}
	if (p_type == 1) {
		Play::Part part;
		part.start = p_start;
		if (!_wave(p_index, part.wave, r_error)) {
			return false;
		}
		r_play.parts.push_back(part);
		return true;
	}
	if (p_type == 2 && p_index < synths.rows) {
		const Vector<uint8_t> items = synths.bytes("ReferenceItems", p_index);
		for (int i = 0; i + 4 <= items.size(); i += 4) {
			if (!_reference(be16(items.ptr() + i), be16(items.ptr() + i + 2), p_start, p_depth + 1, r_play, r_error)) {
				return false;
			}
		}
		return true;
	}
	auto all_tracks = [&](const Table &p_table, uint32_t p_row, bool p_one) {
		const Vector<uint8_t> list = p_table.bytes("TrackIndex", p_row);
		const uint32_t count = MIN(p_table.number("NumTracks", p_row, 0), uint32_t(list.size() / 2));
		uint32_t from = 0, to = count;
		if (p_one && count > 1) {
			r_play.variants = true;
			r_play.random = r_play.random * 1103515245u + 12345u;
			from = (r_play.random >> 16) % count;
			to = from + 1;
		}
		for (uint32_t i = from; i < to; i++) {
			if (!_track(be16(list.ptr() + i * 2), p_start, p_depth, r_play, r_error)) {
				return false;
			}
		}
		return true;
	};
	if (p_type == 3 && p_index < sequences.rows) {
		return all_tracks(sequences, p_index, sequences.number("Type", p_index, 0) != 0); // type 0 plays every track, the others one of them
	}
	if (p_type == 8 && p_index < block_sequences.rows) { // its own tracks and the first block
		const Vector<uint8_t> index = block_sequences.bytes("BlockIndex", p_index);
		return all_tracks(block_sequences, p_index, false) && (index.size() < 2 || all_tracks(blocks, be16(index.ptr()), false));
	}
	r_play.skipped++;
	return true;
}

bool Acb::find(uint32_t p_cue, Play &r_play, String &r_error) {
	if (!_reference(cues.number("ReferenceType", p_cue, 0), cues.number("ReferenceIndex", p_cue, 0xFFFF), 0.0f, 0, r_play, r_error)) {
		return false;
	}
	if (r_play.parts.is_empty()) {
		r_error = "The sound bank has this name, but no recording for it.";
		return false;
	}
	return true;
}

// ---- Playback ----

static bool _decode(const Wave &p_wave, Pcm &r_pcm, String &r_error) {
	const Vector<uint8_t> data = _read(p_wave.file, p_wave.offset, p_wave.size, r_error);
	return !data.is_empty() && decode_hca(data, r_pcm, r_error);
}

bool render(const Vector<Play::Part> &p_parts, Pcm &r_pcm, String &r_error) {
	if (p_parts.is_empty()) {
		r_error = "Nothing to play.";
		return false;
	}
	if (p_parts.size() == 1) {
		return _decode(p_parts[0].wave, r_pcm, r_error);
	}
	const int rate = 48000;
	Vector<Pcm> all;
	int64_t frames = 0;
	r_pcm = Pcm();
	r_pcm.channels = 1;
	r_pcm.rate = rate;
	for (const Play::Part &part : p_parts) {
		Pcm pcm;
		if (!_decode(part.wave, pcm, r_error)) {
			return false;
		}
		r_pcm.channels = MAX(r_pcm.channels, pcm.channels);
		frames = MAX(frames, int64_t(part.start * rate) + pcm.frames() * rate / pcm.rate);
		all.push_back(pcm);
	}
	r_pcm.samples.resize_initialized(frames * r_pcm.channels);
	float *out = r_pcm.samples.ptrw();
	for (int i = 0; i < all.size(); i++) {
		const Pcm &pcm = all[i];
		const float *in = pcm.samples.ptr();
		const int64_t start = int64_t(p_parts[i].start * rate), count = pcm.frames();
		for (int64_t n = 0; n < count * rate / pcm.rate; n++) {
			const double at = double(n) * pcm.rate / rate;
			const int64_t a = MIN(int64_t(at), count - 1), b = MIN(a + 1, count - 1);
			for (int c = 0; c < r_pcm.channels; c++) {
				const int from = MIN(c, pcm.channels - 1);
				out[(start + n) * r_pcm.channels + c] += Math::lerp(in[a * pcm.channels + from], in[b * pcm.channels + from], float(at - a));
			}
		}
	}
	return true;
}

} // namespace EDF6Sound
