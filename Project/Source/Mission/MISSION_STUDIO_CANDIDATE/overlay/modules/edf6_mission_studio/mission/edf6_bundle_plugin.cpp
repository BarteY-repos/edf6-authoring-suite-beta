#include "edf6_bundle_plugin.h"

#include "core/config/project_settings.h"
#include "core/io/file_access.h"

namespace {

struct Image {
	Vector<uint8_t> data;
	struct Section {
		uint32_t address = 0, size = 0, offset = 0;
	};
	Vector<Section> sections;

	bool has(uint64_t p_offset, uint64_t p_size) const { return p_offset + p_size <= uint64_t(data.size()); }
	uint32_t number(uint64_t p_offset, int p_bytes) const {
		uint32_t value = 0;
		for (int i = 0; i < p_bytes && has(p_offset, p_bytes); i++) {
			value |= uint32_t(data[p_offset + i]) << (8 * i);
		}
		return value;
	}
	// Place in the file of an address in memory; the end of the file when there is none.
	uint64_t place(uint32_t p_address) const {
		for (const Section &section : sections) {
			if (p_address >= section.address && p_address - section.address < section.size) {
				return uint64_t(section.offset) + (p_address - section.address);
			}
		}
		return data.size();
	}
	String name(uint32_t p_address) const {
		String out;
		for (uint64_t at = place(p_address); has(at, 1) && data[at] && out.length() < 260; at++) {
			out += String::chr(data[at]);
		}
		return out;
	}
};

} // namespace

bool EDF6BundlePlugin::inspect(const String &p_path, Info &r_info, String &r_error) {
	r_info = Info();
	const String path = ProjectSettings::get_singleton()->globalize_path(p_path);
	const String name = path.get_file();
	Ref<FileAccess> file = FileAccess::open(path, FileAccess::READ);
	if (file.is_null()) {
		r_error = "Cannot open the plugin: " + path;
		return false;
	}
	r_info.size = file->get_length();
	if (r_info.size > 256 * 1024 * 1024) {
		r_error = name + " is too large for a plugin.";
		return false;
	}
	Image image;
	image.data = file->get_buffer(r_info.size);

	const uint64_t pe = image.number(0x3c, 4);
	const uint64_t optional = pe + 24;
	if (image.number(0, 2) != 0x5a4d || image.number(pe, 4) != 0x4550 || !image.has(optional, 128)) {
		r_error = name + " is not a Windows DLL.";
		return false;
	}
	if (!(image.number(pe + 22, 2) & 0x2000)) {
		r_error = name + " is a program, not a DLL.";
		return false;
	}
	if (image.number(pe + 4, 2) != 0x8664 || image.number(optional, 2) != 0x20b) {
		r_error = name + " is not built for 64-bit Windows (x64), so the game cannot load it.";
		return false;
	}
	const uint64_t table = optional + image.number(pe + 20, 2);
	for (uint32_t i = 0; i < image.number(pe + 6, 2) && image.has(table + 40 * i, 40); i++) {
		const uint64_t at = table + 40 * i;
		image.sections.push_back({ image.number(at + 12, 4), image.number(at + 16, 4), image.number(at + 20, 4) });
		const Image::Section &section = image.sections[image.sections.size() - 1];
		if (!image.has(section.offset, section.size)) {
			r_error = name + " is cut off or damaged.";
			return false;
		}
	}

	bool loads = false;
	if (const uint32_t exports = image.number(optional + 112, 4)) {
		const uint64_t at = image.place(exports);
		const uint64_t names = image.place(image.number(at + 32, 4));
		for (uint64_t i = 0; i < image.number(at + 24, 4) && image.has(names + 4 * i, 4) && !loads; i++) {
			loads = image.name(image.number(names + 4 * i, 4)) == "EML6_Load";
		}
	}
	if (!loads) {
		r_error = name + " has no function EML6_Load, so it is not a plugin of Mod Platform.";
		return false;
	}
	if (const uint32_t imports = image.number(optional + 120, 4)) {
		for (uint64_t at = image.place(imports); image.has(at, 20) && image.number(at + 12, 4) && r_info.needs.size() < 256; at += 20) {
			const String needed = image.name(image.number(at + 12, 4));
			const String lower = needed.to_lower();
			r_info.needs.push_back(needed);
			if (lower == "ucrtbased.dll" || ((lower.begins_with("vcruntime") || lower.begins_with("msvcp")) && lower.ends_with("d.dll"))) {
				r_info.debug_library = needed;
			}
		}
	}
	return true;
}
