#include "edf6_native_weather_env.h"

#include "../core/edf6_rab_core.h"
#include "../core/edf6_static_map_core.h"
#include "core/io/file_access.h"
#include "core/io/image.h"
#include "core/templates/hash_map.h"
#include "core/templates/hash_set.h"
#include "core/variant/array.h"

#include <cstring>
#include <functional>

namespace EDF6NativeWeatherEnv {

namespace {

constexpr int DSGO_TYPE_DOUBLE = 0;
constexpr int DSGO_TYPE_STRING = 1;
constexpr int DSGO_TYPE_EXTRA = 2;
constexpr int DSGO_TYPE_PTR = 3;
constexpr int DSGO_MAX_NODES = 200000;
constexpr int DSGO_MAX_DEPTH = 64;
constexpr int DSGO_MAX_EXTRA_DEPTH = 8;
constexpr uint64_t MAX_WEATHER_FILE_BYTES = uint64_t(512) * 1024 * 1024;

struct Reader {
    const uint8_t *data = nullptr;
    uint64_t size = 0;
    bool big_endian = false;

    bool ok(uint64_t p_offset, uint64_t p_len) const {
        return p_offset <= size && p_len <= size - p_offset;
    }
    uint32_t u32(uint64_t p) const {
        const uint8_t *b = data + p;
        return big_endian ? (uint32_t(b[0]) << 24) | (uint32_t(b[1]) << 16) | (uint32_t(b[2]) << 8) | uint32_t(b[3])
                          : uint32_t(b[0]) | (uint32_t(b[1]) << 8) | (uint32_t(b[2]) << 16) | (uint32_t(b[3]) << 24);
    }
    uint64_t u64(uint64_t p) const {
        const uint64_t lo = u32(big_endian ? p + 4 : p);
        const uint64_t hi = u32(big_endian ? p : p + 4);
        return (hi << 32) | lo;
    }
    double f64(uint64_t p) const {
        const uint64_t bits = u64(p);
        double out;
        memcpy(&out, &bits, sizeof(out));
        return out;
    }
    bool utf16(uint64_t p, String &r_out) const {
        r_out = String();
        uint64_t q = p;
        while (true) {
            if (!ok(q, 2)) return false;
            const uint16_t c = big_endian ? uint16_t((data[q] << 8) | data[q + 1]) : uint16_t(data[q] | (data[q + 1] << 8));
            if (c == 0) return true;
            r_out += String::chr(c);
            q += 2;
            if (q - p > 4096) return false;
        }
    }
};

struct Table {
    Vector<uint32_t> indices;
    HashMap<uint32_t, String> names;
};

Dictionary _parse_dsgo_bounded(const uint8_t *p_data, uint64_t p_size, int p_extra_depth, int &r_budget, String &r_error) {
    Dictionary result;
    if (p_extra_depth > DSGO_MAX_EXTRA_DEPTH) {
        r_error = "DSGO extra nesting exceeds the preview budget.";
        return result;
    }
    if (p_size < 16) {
        r_error = "DSGO header is truncated.";
        return result;
    }
    Reader rd;
    rd.data = p_data;
    rd.size = p_size;
    if (memcmp(p_data, "DSGO", 4) == 0) {
        rd.big_endian = false;
    } else if (memcmp(p_data, "OGSD", 4) == 0) {
        rd.big_endian = true;
    } else {
        r_error = "Block is not DSGO.";
        return result;
    }
    const uint32_t first = rd.u32(4);
    const uint32_t count = rd.u32(8);
    const uint32_t root_addr = rd.u32(0xC);
    if (count == 0 || count > uint32_t(DSGO_MAX_NODES) || !rd.ok(first, uint64_t(count) * 16) || root_addr < first ||
            (root_addr - first) % 16 != 0 || (root_addr - first) / 16 >= count) {
        r_error = "DSGO node table is out of bounds.";
        return result;
    }
    r_budget -= int(count);
    if (r_budget < 0) {
        r_error = "DSGO node budget exceeded.";
        return result;
    }

    HashMap<uint64_t, Table> tables;
    auto table_at = [&](uint64_t p, Table &r_table) -> bool {
        if (tables.has(p)) {
            r_table = tables[p];
            return true;
        }
        if (!rd.ok(p, 16)) return false;
        const uint32_t name_off = rd.u32(p);
        const uint32_t name_count = rd.u32(p + 4);
        const uint32_t var_off = rd.u32(p + 8);
        const uint32_t var_count = rd.u32(p + 12);
        if (var_count > 65536 || name_count > 65536) return false;
        Table t;
        if (var_off) {
            if (!rd.ok(p + var_off, uint64_t(var_count) * 4)) return false;
            for (uint32_t i = 0; i < var_count; i++) {
                t.indices.push_back(rd.u32(p + var_off + 4 * i));
            }
        }
        if (name_off) {
            uint64_t q = p + name_off;
            for (uint32_t i = 0; i < name_count; i++) {
                if (!rd.ok(q, 8)) return false;
                String name;
                if (!rd.utf16(q + rd.u32(q), name)) return false;
                t.names.insert(rd.u32(q + 4), name);
                q += 8;
            }
        }
        tables.insert(p, t);
        r_table = t;
        return true;
    };

    HashSet<uint32_t> active;
    std::function<bool(uint32_t, int, Dictionary &)> build = [&](uint32_t i, int depth, Dictionary &r_node) -> bool {
        if (depth > DSGO_MAX_DEPTH || i >= count || active.has(i)) {
            r_error = "DSGO node graph is cyclic, too deep or out of range.";
            return false;
        }
        const uint64_t p = uint64_t(first) + uint64_t(i) * 16;
        const uint64_t type = rd.u64(p + 8);
        if (type == DSGO_TYPE_DOUBLE) {
            r_node["type"] = "double";
            r_node["value"] = rd.f64(p);
            return true;
        }
        const uint64_t target = p + rd.u32(p);
        if (type == DSGO_TYPE_STRING) {
            String s;
            if (!rd.utf16(target, s)) {
                r_error = "DSGO string is out of bounds.";
                return false;
            }
            r_node["type"] = "string";
            r_node["value"] = s;
            return true;
        }
        if (type == DSGO_TYPE_EXTRA) {
            if (!rd.ok(target, 8)) {
                r_error = "DSGO extra wrapper is out of bounds.";
                return false;
            }
            const uint32_t nested_size = rd.u32(target);
            const uint32_t nested_off = rd.u32(target + 4);
            if (nested_off < 8 || !rd.ok(target + nested_off, nested_size)) {
                r_error = "DSGO extra payload is out of bounds.";
                return false;
            }
            Dictionary nested = _parse_dsgo_bounded(p_data + target + nested_off, nested_size, p_extra_depth + 1, r_budget, r_error);
            if (nested.is_empty()) return false;
            r_node["type"] = "extra";
            r_node["value"] = nested;
            return true;
        }
        if (type == DSGO_TYPE_PTR) {
            Table t;
            if (!table_at(target, t)) {
                r_error = "DSGO pointer table is out of bounds.";
                return false;
            }
            active.insert(i);
            Array values;
            for (int k = 0; k < t.indices.size(); k++) {
                Dictionary child;
                if (!build(t.indices[k], depth + 1, child)) {
                    active.erase(i);
                    return false;
                }
                if (t.names.has(uint32_t(k))) child["name"] = t.names[uint32_t(k)];
                values.push_back(child);
            }
            active.erase(i);
            r_node["type"] = "ptr";
            r_node["value"] = values;
            return true;
        }
        r_error = "Unsupported DSGO node type.";
        return false;
    };

    Dictionary root;
    if (!build((root_addr - first) / 16, 0, root)) {
        return Dictionary();
    }
    result["format"] = "DSGO";
    result["endian"] = rd.big_endian ? "BE" : "LE";
    result["variables"] = root.get("value", Array());
    return result;
}

int _bc_blocks(int p_dim) {
    return MAX(1, (p_dim + 3) >> 2);
}

} // namespace

Dictionary parse_dsgo(const Vector<uint8_t> &p_data, String &r_error) {
    int budget = DSGO_MAX_NODES;
    return _parse_dsgo_bounded(p_data.ptr(), uint64_t(p_data.size()), 0, budget, r_error);
}

Dictionary load_weathers_from_mae(const String &p_mae_path, String &r_error) {
    if (p_mae_path.is_empty() || !FileAccess::exists(p_mae_path)) {
        r_error = "MAE file is missing.";
        return Dictionary();
    }
    Ref<FileAccess> f = FileAccess::open(p_mae_path, FileAccess::READ);
    if (f.is_null() || f->get_length() > MAX_WEATHER_FILE_BYTES) {
        r_error = "MAE file cannot be read or exceeds the preview limit.";
        return Dictionary();
    }
    const Vector<uint8_t> bytes = f->get_buffer(f->get_length());
    const EDF6StaticMapCore::MarcResult marc = EDF6StaticMapCore::parse_marc(bytes);
    if (!marc.valid) {
        r_error = "MAE is not a valid MARC container: " + marc.error;
        return Dictionary();
    }
    const int block = marc.find_block_ci("weathers.dsgo");
    if (block < 0) {
        r_error = "MAE has no unique weathers.dsgo block.";
        return Dictionary();
    }
    return parse_dsgo(marc.blocks[block].data, r_error);
}

Ref<Cubemap> load_cubemap_from_rab(const String &p_rab_path, const String &p_entry_name, int p_cube_index, int &r_cube_count, String &r_error) {
    r_cube_count = 0;
    if (p_rab_path.is_empty() || !FileAccess::exists(p_rab_path)) {
        r_error = "Weather RAB is missing.";
        return Ref<Cubemap>();
    }
    Ref<FileAccess> f = FileAccess::open(p_rab_path, FileAccess::READ);
    if (f.is_null() || f->get_length() > MAX_WEATHER_FILE_BYTES) {
        r_error = "Weather RAB cannot be read or exceeds the preview limit.";
        return Ref<Cubemap>();
    }
    const Vector<uint8_t> rab_bytes = f->get_buffer(f->get_length());
    const EDF6RabCore::FileInfo rab = EDF6RabCore::parse(rab_bytes);
    if (!rab.valid) {
        r_error = "Weather RAB is invalid: " + rab.error;
        return Ref<Cubemap>();
    }
    const int entry = EDF6RabCore::find_entry_exact(rab, p_entry_name.get_file(), false);
    if (entry < 0) {
        r_error = entry == EDF6RabCore::FIND_AMBIGUOUS ? "Cubemap entry is ambiguous in weather RAB: " + p_entry_name : "Cubemap entry not found in weather RAB: " + p_entry_name;
        return Ref<Cubemap>();
    }
    const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(rab_bytes, rab, entry);
    if (!decoded.valid) {
        r_error = "Cubemap entry decode failed: " + decoded.error;
        return Ref<Cubemap>();
    }
    const Vector<uint8_t> &dds = decoded.data;
    Reader rd;
    rd.data = dds.ptr();
    rd.size = uint64_t(dds.size());
    if (!rd.ok(0, 148) || memcmp(dds.ptr(), "DDS ", 4) != 0 || rd.u32(4) != 124 || memcmp(dds.ptr() + 84, "DX10", 4) != 0) {
        r_error = "Cubemap is not a DX10 DDS.";
        return Ref<Cubemap>();
    }
    const int h = int(rd.u32(12));
    const int w = int(rd.u32(16));
    const int mips = MAX(1, int(rd.u32(28)));
    const uint32_t dxgi = rd.u32(128);
    const uint32_t dim = rd.u32(132);
    const uint32_t misc = rd.u32(136);
    const uint32_t array_size = rd.u32(140);
    if (w <= 0 || w != h || w > 8192 || mips > 16 || dim != 3 || !(misc & 0x4) || array_size == 0 || array_size > 64) {
        r_error = "DDS is not a supported square cube array.";
        return Ref<Cubemap>();
    }
    Image::Format format;
    if (dxgi == 95) {
        format = Image::FORMAT_BPTC_RGBFU;
    } else if (dxgi == 96) {
        format = Image::FORMAT_BPTC_RGBF;
    } else if (dxgi == 98 || dxgi == 99) {
        format = Image::FORMAT_BPTC_RGBA;
    } else {
        r_error = "Unsupported cubemap DXGI format " + itos(int(dxgi)) + " (BC6H/BC7 expected).";
        return Ref<Cubemap>();
    }
    r_cube_count = int(array_size);
    if (p_cube_index < 0 || p_cube_index >= int(array_size)) {
        r_error = "Cube index is outside the cube array.";
        return Ref<Cubemap>();
    }
    uint64_t face_bytes = 0;
    int mw = w;
    for (int m = 0; m < mips; m++) {
        face_bytes += uint64_t(_bc_blocks(mw)) * uint64_t(_bc_blocks(mw)) * 16;
        mw = MAX(1, mw >> 1);
    }
    const uint64_t top_bytes = uint64_t(_bc_blocks(w)) * uint64_t(_bc_blocks(w)) * 16;
    const uint64_t base = 148;
    if (!rd.ok(base, face_bytes * uint64_t(array_size) * 6)) {
        r_error = "Cube array payload is truncated.";
        return Ref<Cubemap>();
    }
    Vector<Ref<Image>> faces;
    for (int face = 0; face < 6; face++) {
        const uint64_t offset = base + face_bytes * uint64_t(p_cube_index * 6 + face);
        Vector<uint8_t> top;
        top.resize(int(top_bytes));
        memcpy(top.ptrw(), dds.ptr() + offset, top_bytes);
        Ref<Image> img = Image::create_from_data(w, w, false, format, top);
        if (img.is_null() || img->is_empty()) {
            r_error = "Godot rejected cubemap face data.";
            return Ref<Cubemap>();
        }
        faces.push_back(img);
    }
    Ref<Cubemap> cube;
    cube.instantiate();
    if (cube->create_from_images(faces) != OK) {
        r_error = "Cubemap creation failed.";
        return Ref<Cubemap>();
    }
    return cube;
}

} // namespace EDF6NativeWeatherEnv
