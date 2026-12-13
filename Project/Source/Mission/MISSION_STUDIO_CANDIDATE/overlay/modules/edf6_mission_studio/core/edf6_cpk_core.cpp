#include "edf6_cpk_core.h"

#include "core/io/file_access.h"
#include "core/templates/hash_map.h"

namespace EDF6CpkCore {
namespace {

static constexpr uint64_t MAX_UTF_PACKET_BYTES = 256ULL * 1024ULL * 1024ULL;
static constexpr uint64_t MAX_CRILAYLA_OUTPUT_BYTES = 1ULL << 30;

enum UtfStorage : uint8_t {
    STORAGE_ZERO = 0x10,
    STORAGE_CONSTANT = 0x30,
    STORAGE_PERROW = 0x50,
};

enum UtfType : uint8_t {
    TYPE_U8 = 0x00,
    TYPE_S8 = 0x01,
    TYPE_U16 = 0x02,
    TYPE_S16 = 0x03,
    TYPE_U32 = 0x04,
    TYPE_S32 = 0x05,
    TYPE_U64 = 0x06,
    TYPE_S64 = 0x07,
    TYPE_FLOAT = 0x08,
    TYPE_STRING = 0x0A,
    TYPE_DATA = 0x0B,
};

struct UtfValue {
    enum Kind { NIL, INTEGER, FLOATING, STRING, DATA } kind = NIL;
    int64_t integer = 0;
    double floating = 0.0;
    String string;
    uint32_t data_offset = 0;
    uint32_t data_size = 0;
};

struct UtfColumn {
    String name;
    uint8_t storage = 0;
    uint8_t type = 0;
    UtfValue constant;
};

struct UtfTable {
    Vector<UtfColumn> columns;
    Vector<Vector<UtfValue>> rows;
    bool encrypted = false;
    bool valid = false;
    String error;
};

static bool _range_ok(uint64_t p_offset, uint64_t p_size, uint64_t p_total) {
    return p_offset <= p_total && p_size <= p_total - p_offset;
}

static uint16_t _be16(const Vector<uint8_t> &p, uint32_t o) {
    return ((uint16_t)p[o] << 8) | (uint16_t)p[o + 1];
}
static uint32_t _be32(const Vector<uint8_t> &p, uint32_t o) {
    return ((uint32_t)p[o] << 24) | ((uint32_t)p[o + 1] << 16) | ((uint32_t)p[o + 2] << 8) | (uint32_t)p[o + 3];
}
static uint64_t _be64(const Vector<uint8_t> &p, uint32_t o) {
    return ((uint64_t)_be32(p, o) << 32) | _be32(p, o + 4);
}
static uint32_t _le32(const Vector<uint8_t> &p, uint32_t o) {
    return (uint32_t)p[o] | ((uint32_t)p[o + 1] << 8) | ((uint32_t)p[o + 2] << 16) | ((uint32_t)p[o + 3] << 24);
}
static uint64_t _le64(const Vector<uint8_t> &p, uint32_t o) {
    return (uint64_t)_le32(p, o) | ((uint64_t)_le32(p, o + 4) << 32);
}

static bool _is_valid_utf8_bytes(const Vector<uint8_t> &p_raw) {
    int i = 0;
    while (i < p_raw.size()) {
        const uint8_t b0 = p_raw[i];
        if (b0 <= 0x7F) {
            i++;
            continue;
        }
        int need = 0;
        uint32_t min_cp = 0;
        uint32_t cp = 0;
        if (b0 >= 0xC2 && b0 <= 0xDF) {
            need = 1; min_cp = 0x80; cp = b0 & 0x1F;
        } else if (b0 >= 0xE0 && b0 <= 0xEF) {
            need = 2; min_cp = 0x800; cp = b0 & 0x0F;
        } else if (b0 >= 0xF0 && b0 <= 0xF4) {
            need = 3; min_cp = 0x10000; cp = b0 & 0x07;
        } else {
            return false;
        }
        if (i + need >= p_raw.size()) {
            return false;
        }
        for (int j = 1; j <= need; j++) {
            const uint8_t bx = p_raw[i + j];
            if ((bx & 0xC0) != 0x80) {
                return false;
            }
            cp = (cp << 6) | (bx & 0x3F);
        }
        if (cp < min_cp || cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
            return false;
        }
        i += need + 1;
    }
    return true;
}

static String _escaped_legacy_bytes(const Vector<uint8_t> &p_raw) {
    static const char hex[] = "0123456789ABCDEF";
    String out;
    for (int i = 0; i < p_raw.size(); i++) {
        const uint8_t b = p_raw[i];
        if (b >= 0x20 && b <= 0x7E) {
            out += String::chr((char32_t)b);
        } else {
            out += "\\x";
            out += String::chr((char32_t)hex[(b >> 4) & 0x0F]);
            out += String::chr((char32_t)hex[b & 0x0F]);
        }
    }
    return out;
}

static String _utf8_z(const Vector<uint8_t> &p, uint32_t p_offset) {
    if (p_offset >= (uint32_t)p.size()) {
        return String();
    }
    uint32_t end = p_offset;
    while (end < (uint32_t)p.size() && p[end] != 0) {
        end++;
    }
    if (end == p_offset) {
        return String();
    }
    Vector<uint8_t> raw;
    raw.resize(end - p_offset);
    for (uint32_t i = 0; i < end - p_offset; i++) {
        raw.write[i] = p[p_offset + i];
    }
    if (!_is_valid_utf8_bytes(raw)) {
        return _escaped_legacy_bytes(raw);
    }
    Vector<char> bytes;
    bytes.resize(raw.size() + 1);
    for (int i = 0; i < raw.size(); i++) {
        bytes.write[i] = (char)raw[i];
    }
    bytes.write[raw.size()] = 0;
    return String::utf8(bytes.ptr());
}

static void _decrypt_utf(Vector<uint8_t> &r_packet) {
    uint8_t c = 0x5F;
    const uint8_t m = 0x15;
    for (int i = 0; i < r_packet.size(); i++) {
        r_packet.write[i] ^= c;
        c = (uint8_t)(c * m);
    }
}

static bool _utf_value(const Vector<uint8_t> &p_content, uint32_t &r_pos, uint8_t p_type, uint32_t p_strings_offset, UtfValue &r_value, String &r_error) {
    uint32_t size = 0;
    switch (p_type) {
        case TYPE_U8: case TYPE_S8: size = 1; break;
        case TYPE_U16: case TYPE_S16: size = 2; break;
        case TYPE_U32: case TYPE_S32: case TYPE_FLOAT: case TYPE_STRING: size = 4; break;
        case TYPE_U64: case TYPE_S64: case TYPE_DATA: size = 8; break;
        default: r_error = "Unsupported @UTF column type."; return false;
    }
    if (!_range_ok(r_pos, size, p_content.size())) {
        r_error = "@UTF value is outside the packet.";
        return false;
    }
    switch (p_type) {
        case TYPE_U8: r_value.kind = UtfValue::INTEGER; r_value.integer = p_content[r_pos]; break;
        case TYPE_S8: r_value.kind = UtfValue::INTEGER; r_value.integer = (int8_t)p_content[r_pos]; break;
        case TYPE_U16: r_value.kind = UtfValue::INTEGER; r_value.integer = _be16(p_content, r_pos); break;
        case TYPE_S16: r_value.kind = UtfValue::INTEGER; r_value.integer = (int16_t)_be16(p_content, r_pos); break;
        case TYPE_U32: r_value.kind = UtfValue::INTEGER; r_value.integer = (int64_t)_be32(p_content, r_pos); break;
        case TYPE_S32: r_value.kind = UtfValue::INTEGER; r_value.integer = (int32_t)_be32(p_content, r_pos); break;
        case TYPE_U64: r_value.kind = UtfValue::INTEGER; r_value.integer = (int64_t)_be64(p_content, r_pos); break;
        case TYPE_S64: r_value.kind = UtfValue::INTEGER; r_value.integer = (int64_t)_be64(p_content, r_pos); break;
        case TYPE_FLOAT: {
            union { uint32_t u; float f; } cvt;
            cvt.u = _be32(p_content, r_pos);
            r_value.kind = UtfValue::FLOATING;
            r_value.floating = cvt.f;
        } break;
        case TYPE_STRING: {
            const uint32_t rel = _be32(p_content, r_pos);
            if ((uint64_t)p_strings_offset + rel >= (uint64_t)p_content.size()) {
                r_error = "@UTF string offset is outside the packet.";
                return false;
            }
            r_value.kind = UtfValue::STRING;
            r_value.string = _utf8_z(p_content, p_strings_offset + rel);
        } break;
        case TYPE_DATA:
            r_value.kind = UtfValue::DATA;
            r_value.data_offset = _be32(p_content, r_pos);
            r_value.data_size = _be32(p_content, r_pos + 4);
            break;
    }
    r_pos += size;
    return true;
}

static UtfTable _parse_utf(Vector<uint8_t> p_packet) {
    UtfTable out;
    if (p_packet.size() < 8) {
        out.error = "@UTF packet is shorter than eight bytes.";
        return out;
    }
    if (!(p_packet[0] == '@' && p_packet[1] == 'U' && p_packet[2] == 'T' && p_packet[3] == 'F')) {
        _decrypt_utf(p_packet);
        out.encrypted = true;
    }
    if (!(p_packet[0] == '@' && p_packet[1] == 'U' && p_packet[2] == 'T' && p_packet[3] == 'F')) {
        out.error = "Packet is neither plain nor CRI-encrypted @UTF.";
        return out;
    }
    const uint32_t table_size = _be32(p_packet, 4);
    if (table_size == 0 || !_range_ok(8, table_size, p_packet.size())) {
        out.error = "Invalid @UTF table size.";
        return out;
    }
    Vector<uint8_t> c;
    c.resize(table_size);
    for (uint32_t i = 0; i < table_size; i++) {
        c.write[i] = p_packet[8 + i];
    }
    if (c.size() < 24) {
        out.error = "@UTF content is shorter than its fixed header.";
        return out;
    }
    const uint32_t rows_offset = _be32(c, 0);
    const uint32_t strings_offset = _be32(c, 4);
    const uint32_t data_offset = _be32(c, 8);
    const uint16_t column_count = _be16(c, 16);
    const uint16_t row_width = _be16(c, 18);
    const uint32_t row_count = _be32(c, 20);
    if (!(rows_offset >= 24 && rows_offset <= strings_offset && strings_offset <= data_offset && data_offset <= (uint32_t)c.size())) {
        out.error = "Invalid @UTF section offsets.";
        return out;
    }
    if (column_count > 4096 || row_count > 10'000'000U) {
        out.error = "Unreasonable @UTF dimensions.";
        return out;
    }
    uint32_t cursor = 24;
    out.columns.resize(column_count);
    for (uint32_t i = 0; i < column_count; i++) {
        if (!_range_ok(cursor, 5, c.size())) {
            out.error = "@UTF schema is truncated.";
            return out;
        }
        const uint8_t flags = c[cursor];
        const uint32_t name_rel = _be32(c, cursor + 1);
        cursor += 5;
        UtfColumn column;
        column.storage = flags & 0xF0;
        column.type = flags & 0x0F;
        if ((uint64_t)strings_offset + name_rel >= (uint64_t)c.size()) {
            out.error = "@UTF column-name offset is outside the packet.";
            return out;
        }
        column.name = _utf8_z(c, strings_offset + name_rel);
        if (column.storage == STORAGE_CONSTANT) {
            if (!_utf_value(c, cursor, column.type, strings_offset, column.constant, out.error)) {
                return out;
            }
        } else if (column.storage != STORAGE_ZERO && column.storage != STORAGE_PERROW) {
            out.error = "Unsupported @UTF storage mode.";
            return out;
        }
        out.columns.write[i] = column;
    }
    if (cursor != rows_offset) {
        out.error = "@UTF schema size does not match row offset.";
        return out;
    }
    if (!_range_ok(rows_offset, (uint64_t)row_width * row_count, c.size())) {
        out.error = "@UTF rows are outside the packet.";
        return out;
    }
    out.rows.resize(row_count);
    for (uint32_t ri = 0; ri < row_count; ri++) {
        const uint32_t row_begin = rows_offset + ri * row_width;
        uint32_t rp = row_begin;
        Vector<UtfValue> row;
        row.resize(column_count);
        for (uint32_t ci = 0; ci < column_count; ci++) {
            const UtfColumn &column = out.columns[ci];
            if (column.storage == STORAGE_CONSTANT) {
                row.write[ci] = column.constant;
            } else if (column.storage == STORAGE_ZERO) {
                row.write[ci] = UtfValue();
            } else {
                if (!_utf_value(c, rp, column.type, strings_offset, row.write[ci], out.error)) {
                    return out;
                }
            }
        }
        if (rp - row_begin != row_width) {
            out.error = "@UTF row width mismatch.";
            return out;
        }
        out.rows.write[ri] = row;
    }
    out.valid = true;
    return out;
}

static int _column_index(const UtfTable &p_table, const String &p_name) {
    for (int i = 0; i < p_table.columns.size(); i++) {
        if (p_table.columns[i].name == p_name) {
            return i;
        }
    }
    return -1;
}

static bool _get_integer(const UtfTable &p_table, int p_row, const String &p_name, int64_t &r_value, bool p_allow_nil = false) {
    const int ci = _column_index(p_table, p_name);
    if (ci < 0 || p_row < 0 || p_row >= p_table.rows.size()) {
        return false;
    }
    const UtfValue &v = p_table.rows[p_row][ci];
    if (v.kind == UtfValue::NIL && p_allow_nil) {
        r_value = 0;
        return true;
    }
    if (v.kind != UtfValue::INTEGER) {
        return false;
    }
    r_value = v.integer;
    return true;
}

static bool _get_string(const UtfTable &p_table, int p_row, const String &p_name, String &r_value, bool p_allow_nil = false) {
    const int ci = _column_index(p_table, p_name);
    if (ci < 0 || p_row < 0 || p_row >= p_table.rows.size()) {
        return false;
    }
    const UtfValue &v = p_table.rows[p_row][ci];
    if (v.kind == UtfValue::NIL && p_allow_nil) {
        r_value = String();
        return true;
    }
    if (v.kind != UtfValue::STRING) {
        return false;
    }
    r_value = v.string;
    return true;
}

static bool _read_exact(const Ref<FileAccess> &p_file, uint64_t p_offset, uint64_t p_size, Vector<uint8_t> &r_data) {
    if (p_size > 0x7fffffffULL || p_offset > p_file->get_length() || p_size > p_file->get_length() - p_offset) {
        return false;
    }
    r_data.resize((int)p_size);
    p_file->seek(p_offset);
    return p_file->get_buffer(r_data.ptrw(), p_size) == p_size;
}

static UtfTable _read_packet(const Ref<FileAccess> &p_file, uint64_t p_offset, const char p_expected[4], String &r_error) {
    Vector<uint8_t> header;
    if (!_read_exact(p_file, p_offset, 16, header)) {
        UtfTable bad; bad.error = "Short CPK packet header read."; r_error = bad.error; return bad;
    }
    for (int i = 0; i < 4; i++) {
        if (header[i] != (uint8_t)p_expected[i]) {
            UtfTable bad; bad.error = "Unexpected CPK packet signature."; r_error = bad.error; return bad;
        }
    }
    const uint64_t size = _le64(header, 8);
    if (size < 8 || size > MAX_UTF_PACKET_BYTES) {
        UtfTable bad; bad.error = "Unreasonable CPK @UTF packet size."; r_error = bad.error; return bad;
    }
    Vector<uint8_t> packet;
    if (!_read_exact(p_file, p_offset + 16, size, packet)) {
        UtfTable bad; bad.error = "Short CPK @UTF packet read."; r_error = bad.error; return bad;
    }
    UtfTable table = _parse_utf(packet);
    if (!table.valid) {
        r_error = table.error;
    }
    return table;
}

class ReverseBitReader {
    const Vector<uint8_t> &bytes;
    int index = -1;
    uint8_t mask = 0x80;
public:
    ReverseBitReader(const Vector<uint8_t> &p_bytes) : bytes(p_bytes), index(p_bytes.size() - 1) {}
    bool read_bits(int p_count, uint32_t &r_value) {
        r_value = 0;
        for (int i = 0; i < p_count; i++) {
            if (index < 0) {
                return false;
            }
            r_value = (r_value << 1) | ((bytes[index] & mask) ? 1U : 0U);
            mask >>= 1;
            if (mask == 0) {
                mask = 0x80;
                index--;
            }
        }
        return true;
    }
};

static bool _is_crilayla(const Vector<uint8_t> &p_data) {
    static const char magic[8] = { 'C','R','I','L','A','Y','L','A' };
    if (p_data.size() < 16) return false;
    for (int i = 0; i < 8; i++) if (p_data[i] != (uint8_t)magic[i]) return false;
    return true;
}

static ReadResult _decompress_crilayla(const Vector<uint8_t> &p_data, uint64_t p_expected_size) {
    ReadResult out;
    if (!_is_crilayla(p_data)) {
        out.error = "CPK entry is flagged compressed but is not CRILAYLA.";
        return out;
    }
    const uint32_t body = _le32(p_data, 8);
    const uint32_t compressed_size = _le32(p_data, 12);
    const uint64_t total = (uint64_t)body + 0x100U;
    if (total > MAX_CRILAYLA_OUTPUT_BYTES || total > 0x7fffffffULL) {
        out.error = "CRILAYLA output exceeds the bounded decoder limit.";
        return out;
    }
    if (p_expected_size != UINT64_MAX && total != p_expected_size) {
        out.error = "CRILAYLA output size does not match CPK ExtractSize.";
        return out;
    }
    const uint64_t header_offset = 0x10ULL + compressed_size;
    if (!_range_ok(header_offset, 0x100, p_data.size())) {
        out.error = "CRILAYLA header-copy range is outside the payload.";
        return out;
    }
    Vector<uint8_t> bitstream;
    bitstream.resize(compressed_size);
    for (uint32_t i = 0; i < compressed_size; i++) {
        bitstream.write[i] = p_data[0x10 + i];
    }
    out.data.resize((int)total);
    for (uint32_t i = 0; i < 0x100; i++) {
        out.data.write[i] = p_data[header_offset + i];
    }
    ReverseBitReader reader(bitstream);
    const int64_t out_end = (int64_t)total - 1;
    uint32_t done = 0;
    while (done < body) {
        uint32_t flag = 0;
        if (!reader.read_bits(1, flag)) {
            out.data.clear(); out.error = "CRILAYLA bitstream ended early."; return out;
        }
        if (flag == 0) {
            uint32_t value = 0;
            if (!reader.read_bits(8, value)) {
                out.data.clear(); out.error = "CRILAYLA literal is truncated."; return out;
            }
            out.data.write[(int)(out_end - done)] = (uint8_t)value;
            done++;
        } else {
            uint32_t offs = 0;
            if (!reader.read_bits(13, offs)) {
                out.data.clear(); out.error = "CRILAYLA backreference offset is truncated."; return out;
            }
            int64_t source = out_end - done + offs + 3;
            uint32_t length = 3;
            bool all_levels = true;
            const int widths[4] = { 2, 3, 5, 8 };
            for (int wi = 0; wi < 4; wi++) {
                uint32_t x = 0;
                if (!reader.read_bits(widths[wi], x)) {
                    out.data.clear(); out.error = "CRILAYLA backreference length is truncated."; return out;
                }
                length += x;
                if (x != (uint32_t)((1 << widths[wi]) - 1)) {
                    all_levels = false;
                    break;
                }
            }
            if (all_levels) {
                while (true) {
                    uint32_t x = 0;
                    if (!reader.read_bits(8, x)) {
                        out.data.clear(); out.error = "CRILAYLA extended length is truncated."; return out;
                    }
                    length += x;
                    if (x != 255) break;
                }
            }
            if (length > body - done) {
                out.data.clear(); out.error = "CRILAYLA backreference overruns declared output."; return out;
            }
            for (uint32_t i = 0; i < length; i++) {
                if (source < 0 || source >= out.data.size()) {
                    out.data.clear(); out.error = "CRILAYLA backreference source is outside output."; return out;
                }
                out.data.write[(int)(out_end - done)] = out.data[(int)source];
                source--;
                done++;
            }
        }
    }
    out.valid = true;
    return out;
}

} // namespace

Index index_file(const String &p_path) {
    Index out;
    out.source_path = p_path;
    Error err = OK;
    Ref<FileAccess> file = FileAccess::open(p_path, FileAccess::READ, &err);
    if (file.is_null() || err != OK) {
        out.error = "Unable to open CPK file.";
        return out;
    }
    const uint64_t length = file->get_length();
    String packet_error;
    const char cpk_sig[4] = { 'C','P','K',' ' };
    UtfTable cpk = _read_packet(file, 0, cpk_sig, packet_error);
    if (!cpk.valid || cpk.rows.is_empty()) {
        out.error = packet_error.is_empty() ? "CPK header has no rows." : packet_error;
        return out;
    }
    int64_t toc_offset = -1;
    int64_t content_offset = -1;
    int64_t files_declared = 0;
    if (!_get_integer(cpk, 0, "TocOffset", toc_offset) || !_get_integer(cpk, 0, "ContentOffset", content_offset)) {
        out.error = "CPK header is missing TocOffset or ContentOffset.";
        return out;
    }
    _get_integer(cpk, 0, "Files", files_declared, true);
    if (toc_offset < 0 || content_offset < 0 || (uint64_t)toc_offset >= length || (uint64_t)content_offset > length) {
        out.error = "CPK TocOffset/ContentOffset is invalid.";
        return out;
    }
    const char toc_sig[4] = { 'T','O','C',' ' };
    UtfTable toc = _read_packet(file, (uint64_t)toc_offset, toc_sig, packet_error);
    if (!toc.valid) {
        out.error = packet_error;
        return out;
    }
    int64_t min_file_offset = 0x7fffffffffffffffLL;
    int valid_rows = 0;
    for (int ri = 0; ri < toc.rows.size(); ri++) {
        String file_name;
        int64_t file_offset = -1;
        if (_get_string(toc, ri, "FileName", file_name, true) && !file_name.is_empty() && _get_integer(toc, ri, "FileOffset", file_offset) && file_offset >= 0) {
            min_file_offset = MIN(min_file_offset, file_offset);
            valid_rows++;
        }
    }
    if (valid_rows == 0 || min_file_offset == 0x7fffffffffffffffLL) {
        out.error = "CPK TOC has no valid file rows.";
        return out;
    }
    const int64_t baseline = content_offset - min_file_offset;
    if (baseline < 0) {
        out.error = "CPK ContentOffset/FileOffset baseline is negative.";
        return out;
    }
    for (int ri = 0; ri < toc.rows.size(); ri++) {
        String file_name;
        if (!_get_string(toc, ri, "FileName", file_name, true) || file_name.is_empty()) continue;
        String dir_name;
        _get_string(toc, ri, "DirName", dir_name, true);
        int64_t file_size = 0, extract_size = 0, file_offset = -1, id = -1;
        if (!_get_integer(toc, ri, "FileSize", file_size) || !_get_integer(toc, ri, "FileOffset", file_offset)) {
            out.error = "CPK TOC file row is missing size/offset.";
            return out;
        }
        if (!_get_integer(toc, ri, "ExtractSize", extract_size, true) || extract_size == 0) extract_size = file_size;
        {
            int64_t parsed_id = -1;
            if (_get_integer(toc, ri, "ID", parsed_id, false)) {
                id = parsed_id;
            }
        }
        if (file_size < 0 || extract_size < 0 || file_offset < 0) {
            out.error = "CPK TOC file row has a negative size/offset.";
            return out;
        }
        // baseline and file_offset are already proven non-negative. Cast each
        // operand before addition so malformed near-INT64_MAX metadata cannot
        // trigger signed-overflow UB before the archive-range check.
        const uint64_t absolute = (uint64_t)baseline + (uint64_t)file_offset;
        if (!_range_ok(absolute, (uint64_t)file_size, length)) {
            out.error = "CPK entry lies outside the archive: " + file_name;
            return out;
        }
        dir_name = dir_name.replace("\\", "/").strip_edges();
        file_name = file_name.replace("\\", "/").strip_edges();
        while (dir_name.begins_with("/")) {
            dir_name = dir_name.trim_prefix("/");
        }
        while (dir_name.ends_with("/")) {
            dir_name = dir_name.trim_suffix("/");
        }
        while (file_name.begins_with("/")) {
            file_name = file_name.trim_prefix("/");
        }
        Entry entry;
        entry.virtual_path = dir_name.is_empty() ? file_name : dir_name.path_join(file_name);
        entry.offset = absolute;
        entry.packed_size = (uint64_t)file_size;
        entry.extracted_size = (uint64_t)extract_size;
        entry.id = id;
        entry.compressed = entry.packed_size != entry.extracted_size;
        out.entries.push_back(entry);
    }
    out.toc_offset = (uint64_t)toc_offset;
    out.content_offset = (uint64_t)content_offset;
    out.declared_files = files_declared < 0 ? 0 : (uint64_t)files_declared;
    out.cpk_utf_encrypted = cpk.encrypted;
    out.toc_utf_encrypted = toc.encrypted;
    out.valid = true;
    return out;
}

int find_entry_exact(const Index &p_index, const String &p_virtual_path, bool p_case_sensitive) {
    if (!p_index.valid) return FIND_NOT_FOUND;
    String needle = p_virtual_path.replace("\\", "/").strip_edges();
    while (needle.begins_with("/")) {
        needle = needle.trim_prefix("/");
    }
    if (!p_case_sensitive) needle = needle.to_lower();
    int found = FIND_NOT_FOUND;
    for (int i = 0; i < p_index.entries.size(); i++) {
        String candidate = p_index.entries[i].virtual_path;
        if (!p_case_sensitive) candidate = candidate.to_lower();
        if (candidate == needle) {
            if (found >= 0) {
                return FIND_AMBIGUOUS;
            }
            found = i;
        }
    }
    return found;
}

ReadResult read_entry(const Index &p_index, int p_entry_index) {
    ReadResult out;
    if (!p_index.valid) {
        out.error = "CPK index is invalid.";
        return out;
    }
    if (p_entry_index < 0 || p_entry_index >= p_index.entries.size()) {
        out.error = "CPK entry index is out of range.";
        return out;
    }
    const Entry &entry = p_index.entries[p_entry_index];
    Error err = OK;
    Ref<FileAccess> file = FileAccess::open(p_index.source_path, FileAccess::READ, &err);
    if (file.is_null() || err != OK) {
        out.error = "Unable to reopen CPK file.";
        return out;
    }
    Vector<uint8_t> packed;
    if (!_read_exact(file, entry.offset, entry.packed_size, packed)) {
        out.error = "Short CPK entry read.";
        return out;
    }
    if (!entry.compressed) {
        out.data = packed;
        out.valid = true;
        return out;
    }
    return _decompress_crilayla(packed, entry.extracted_size);
}

} // namespace EDF6CpkCore
