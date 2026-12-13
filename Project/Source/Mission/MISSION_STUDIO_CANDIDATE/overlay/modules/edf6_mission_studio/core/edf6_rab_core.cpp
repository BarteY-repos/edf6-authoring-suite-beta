#include "edf6_rab_core.h"

#include "edf6_cmpl_codec.h"

#include <cstring>

namespace EDF6RabCore {

static bool _range_ok(uint64_t p_offset, uint64_t p_size, uint64_t p_total) {
    return p_offset <= p_total && p_size <= p_total - p_offset;
}

static uint32_t _u32_le(const Vector<uint8_t> &p_data, uint32_t p_offset) {
    return (uint32_t)p_data[p_offset] |
            ((uint32_t)p_data[p_offset + 1] << 8) |
            ((uint32_t)p_data[p_offset + 2] << 16) |
            ((uint32_t)p_data[p_offset + 3] << 24);
}

static int32_t _s32_le(const Vector<uint8_t> &p_data, uint32_t p_offset) {
    return (int32_t)_u32_le(p_data, p_offset);
}

static bool _read_utf16le_z(const Vector<uint8_t> &p_data, uint32_t p_offset, String &r_text) {
    if (p_offset >= (uint32_t)p_data.size()) {
        return false;
    }
    Vector<char16_t> chars;
    uint32_t cursor = p_offset;
    while (cursor + 1 < (uint32_t)p_data.size()) {
        const uint16_t ch = (uint16_t)p_data[cursor] | ((uint16_t)p_data[cursor + 1] << 8);
        cursor += 2;
        if (ch == 0) {
            chars.push_back((char16_t)0);
            r_text = String::utf16(chars.ptr());
            return true;
        }
        chars.push_back((char16_t)ch);
        if (chars.size() > 1 << 20) {
            return false;
        }
    }
    return false;
}

FileInfo parse(const Vector<uint8_t> &p_data) {
    FileInfo out;
    const uint64_t total = p_data.size();
    if (total < SSA_HEADER_BYTES || p_data[0] != 'S' || p_data[1] != 'S' || p_data[2] != 'A' || p_data[3] != 0) {
        out.error = "Not an SSA/RAB container.";
        return out;
    }

    out.version = _u32_le(p_data, 0x04);
    out.content_start = _u32_le(p_data, 0x08);
    out.max_compressed_size = _u32_le(p_data, 0x0C);
    out.max_decompressed_size = _u32_le(p_data, 0x10);
    const uint32_t entry_count = _u32_le(p_data, 0x14);
    out.info_offset = _u32_le(p_data, 0x18);
    out.names_offset = _u32_le(p_data, 0x1C);
    const uint32_t type_count = _u32_le(p_data, 0x20);
    out.type_table_offset = _u32_le(p_data, 0x24);

    if (entry_count > 1'000'000U || type_count > 65'536U) {
        out.error = "SSA entry/type count is unreasonable.";
        return out;
    }
    if (!_range_ok(out.info_offset, (uint64_t)entry_count * SSA_ENTRY_BYTES, total)) {
        out.error = "SSA info table is outside the container.";
        return out;
    }
    if (!_range_ok(out.type_table_offset, (uint64_t)type_count * 4U, total)) {
        out.error = "SSA type table is outside the container.";
        return out;
    }
    if (out.content_start > total || out.names_offset > total) {
        out.error = "SSA header offsets are outside the container.";
        return out;
    }

    if (out.types.resize((int)type_count) != OK) {
        out.error = "SSA type-table allocation failed.";
        return out;
    }
    for (uint32_t i = 0; i < type_count; i++) {
        const uint32_t slot = out.type_table_offset + i * 4U;
        const int32_t rel = _s32_le(p_data, slot);
        const int64_t absolute = (int64_t)slot + (int64_t)rel;
        if (absolute < 0 || absolute >= (int64_t)total) {
            out.error = "SSA type-name relative pointer is outside the container.";
            out.types.clear();
            return out;
        }
        String text;
        if (!_read_utf16le_z(p_data, (uint32_t)absolute, text)) {
            out.error = "SSA type-name UTF-16 string is truncated.";
            out.types.clear();
            return out;
        }
        out.types.write[i] = text;
    }

    if (out.entries.resize((int)entry_count) != OK) {
        out.error = "SSA entry-table allocation failed.";
        return out;
    }
    for (uint32_t i = 0; i < entry_count; i++) {
        const uint32_t record = out.info_offset + i * SSA_ENTRY_BYTES;
        const int32_t name_rel = _s32_le(p_data, record + 0x00);
        Entry entry;
        entry.compressed_size = _u32_le(p_data, record + 0x04);
        entry.type_index = _u32_le(p_data, record + 0x08);
        entry.hd = _u32_le(p_data, record + 0x0C);
        entry.ft1 = _u32_le(p_data, record + 0x10);
        entry.ft2 = _u32_le(p_data, record + 0x14);
        entry.data_offset = _u32_le(p_data, record + 0x18);
        entry.z = _u32_le(p_data, record + 0x1C);

        const int64_t name_absolute = (int64_t)record + (int64_t)name_rel;
        if (name_absolute < 0 || name_absolute >= (int64_t)total) {
            out.error = "SSA entry-name relative pointer is outside the container.";
            out.entries.clear();
            return out;
        }
        if (!_read_utf16le_z(p_data, (uint32_t)name_absolute, entry.name)) {
            out.error = "SSA entry-name UTF-16 string is truncated.";
            out.entries.clear();
            return out;
        }
        if (!_range_ok(entry.data_offset, entry.compressed_size, total)) {
            out.error = "SSA entry payload is outside the container: " + entry.name;
            out.entries.clear();
            return out;
        }
        if (entry.type_index >= (uint32_t)out.types.size()) {
            out.error = "SSA entry type index is out of range: " + entry.name;
            out.entries.clear();
            return out;
        }
        entry.type_name = out.types[entry.type_index];
        out.entries.write[i] = entry;
    }

    out.valid = true;
    return out;
}

int find_entry_exact(const FileInfo &p_file, const String &p_name, bool p_case_sensitive) {
    if (!p_file.valid) {
        return FIND_NOT_FOUND;
    }
    const String needle = p_case_sensitive ? p_name : p_name.to_lower();
    int found = FIND_NOT_FOUND;
    for (int i = 0; i < p_file.entries.size(); i++) {
        const String candidate = p_case_sensitive ? p_file.entries[i].name : p_file.entries[i].name.to_lower();
        if (candidate == needle) {
            if (found >= 0) {
                return FIND_AMBIGUOUS;
            }
            found = i;
        }
    }
    return found;
}

Vector<int> find_entries_suffix(const FileInfo &p_file, const String &p_suffix, bool p_case_sensitive) {
    Vector<int> result;
    if (!p_file.valid) {
        return result;
    }
    const String suffix = p_case_sensitive ? p_suffix : p_suffix.to_lower();
    for (int i = 0; i < p_file.entries.size(); i++) {
        const String candidate = p_case_sensitive ? p_file.entries[i].name : p_file.entries[i].name.to_lower();
        if (candidate.ends_with(suffix)) {
            result.push_back(i);
        }
    }
    return result;
}

DecodeResult decode_entry(const Vector<uint8_t> &p_rab_data, const FileInfo &p_file, int p_entry_index) {
    DecodeResult out;
    if (!p_file.valid) {
        out.error = "RAB metadata is invalid.";
        return out;
    }
    if (p_entry_index < 0 || p_entry_index >= p_file.entries.size()) {
        out.error = "RAB entry index is out of range.";
        return out;
    }
    if (const HashMap<int, Vector<uint8_t>>::ConstIterator other = p_file.decode_overrides.find(p_entry_index)) {
        out.data = other->value;
        out.valid = true;
        return out;
    }
    const Entry &entry = p_file.entries[p_entry_index];
    if (!_range_ok(entry.data_offset, entry.compressed_size, p_rab_data.size())) {
        out.error = "RAB entry payload is outside the supplied byte buffer.";
        return out;
    }
    Vector<uint8_t> blob;
    if (blob.resize((int)entry.compressed_size) != OK) {
        out.error = "RAB entry allocation failed for " + entry.name;
        return out;
    }
    if (entry.compressed_size > 0) {
        // SSA spans were checked in parse() and again above. Copy the
        // contiguous payload once instead of touching every byte through
        // Vector's checked writable proxy on the synchronous Field path.
        memcpy(blob.ptrw(), p_rab_data.ptr() + entry.data_offset, entry.compressed_size);
    }
    if (blob.size() >= 4 && blob[0] == 'C' && blob[1] == 'M' && blob[2] == 'P' && blob[3] == 'L') {
        const EDF6CmplCodec::DecodeResult decoded = EDF6CmplCodec::decompress(blob);
        if (!decoded.valid) {
            out.error = "RAB CMPL decode failed for " + entry.name + ": " + decoded.error;
            return out;
        }
        out.data = decoded.data;
    } else {
        out.data = blob;
    }
    out.valid = true;
    return out;
}

} // namespace EDF6RabCore
