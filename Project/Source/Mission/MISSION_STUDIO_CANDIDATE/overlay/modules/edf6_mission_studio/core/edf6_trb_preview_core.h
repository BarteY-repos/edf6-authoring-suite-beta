#pragma once

// K6: Independent, read-only extraction of the basic model referenced by
// classic EDF .trb SGO rules. Portable C++17, intentionally no Godot or Blender
// dependencies, no game assets or material/shader database. This does NOT
// simulate leaf scattering, randomized distribution, LOD or billboard cards.

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <utility>
#include <vector>

namespace EDF6TrbPreview {

struct Result {
    bool valid = false;
    std::string trunk_model;
    double selected_weight = 0.0;
    int choice_count = 0;
    std::vector<std::pair<std::string, double>> choices; // every model of every weighted choice; a list shares its weight
    std::string root_model; // the heaviest choice of rules[0][3]; drawn with the trunk of a standing tree
    bool has_billboard_rule = false;
    bool has_procedural_leaves = false;
    std::string error;
};

namespace Detail {
struct Value {
    enum Kind { INVALID, NUMBER, STRING, LIST } kind = INVALID;
    double number = 0.0;
    std::string text;
    std::vector<Value> items;
};

struct Reader {
    const uint8_t *data;
    size_t length;
    bool be;
    std::string error;
    unsigned budget = 100000;
    bool opaque_seen = false;
    explicit Reader(const uint8_t *p, size_t len, bool big_endian) : data(p), length(len), be(big_endian) {}

    bool range(size_t offset, size_t n) const { return offset <= length && n <= length - offset; }
    uint32_t u32(size_t at) const {
        if (!range(at, 4)) return 0;
        if (be) return (uint32_t(data[at]) << 24) | (uint32_t(data[at + 1]) << 16) |
                         (uint32_t(data[at + 2]) << 8) | uint32_t(data[at + 3]);
        return uint32_t(data[at]) | (uint32_t(data[at + 1]) << 8) |
               (uint32_t(data[at + 2]) << 16) | (uint32_t(data[at + 3]) << 24);
    }
    int32_t i32(size_t at) const { return static_cast<int32_t>(u32(at)); }
    float f32(size_t at) const {
        uint32_t word = u32(at);
        float v;
        std::memcpy(&v, &word, sizeof(v));
        return v;
    }
    bool relative(size_t origin, int32_t rel, size_t needed, size_t &dest) const {
        if (origin > static_cast<size_t>(std::numeric_limits<int64_t>::max())) return false;
        const int64_t pos = static_cast<int64_t>(origin) + rel;
        if (pos < 0 || static_cast<uint64_t>(pos) > length) return false;
        dest = static_cast<size_t>(pos);
        return range(dest, needed);
    }
    static void put_utf8(std::string &out, uint32_t cp) {
        if (cp < 0x80) out.push_back(char(cp));
        else if (cp < 0x800) {
            out.push_back(char(0xc0 | (cp >> 6)));
            out.push_back(char(0x80 | (cp & 63)));
        } else if (cp < 0x10000) {
            out.push_back(char(0xe0 | (cp >> 12)));
            out.push_back(char(0x80 | ((cp >> 6) & 63)));
            out.push_back(char(0x80 | (cp & 63)));
        } else {
            out.push_back(char(0xf0 | (cp >> 18)));
            out.push_back(char(0x80 | ((cp >> 12) & 63)));
            out.push_back(char(0x80 | ((cp >> 6) & 63)));
            out.push_back(char(0x80 | (cp & 63)));
        }
    }
    bool utf16(size_t at, std::string &out) {
        out.clear();
        // Bound scans even for malformed strings without a terminator.
        for (unsigned units = 0; units < 16384; ++units) {
            if (!range(at, 2)) { error = "truncated UTF-16 string"; return false; }
            uint16_t u = be ? uint16_t((data[at] << 8) | data[at + 1])
                            : uint16_t(data[at] | (data[at + 1] << 8));
            at += 2;
            if (!u) return true;
            uint32_t cp = u;
            if (u >= 0xd800 && u <= 0xdbff) {
                if (!range(at, 2)) { error = "truncated UTF-16 surrogate"; return false; }
                uint16_t low = be ? uint16_t((data[at] << 8) | data[at + 1])
                                   : uint16_t(data[at] | (data[at + 1] << 8));
                at += 2;
                if (low < 0xdc00 || low > 0xdfff) { error = "invalid UTF-16 surrogate"; return false; }
                cp = 0x10000 + ((uint32_t(u - 0xd800) << 10) | (low - 0xdc00));
            } else if (u >= 0xdc00 && u <= 0xdfff) {
                error = "unpaired UTF-16 surrogate";
                return false;
            }
            put_utf8(out, cp);
        }
        error = "oversized UTF-16 string";
        return false;
    }
    bool node(size_t at, Value &out, unsigned depth = 0, bool tolerate_opaque = false) {
        if (depth > 32 || !budget--) { error = "SGO nesting/node budget exceeded"; return false; }
        if (!range(at, 12)) { error = "SGO node outside block"; return false; }
        const uint32_t type = u32(at);
        const uint32_t count = u32(at + 4);
        const int32_t raw = i32(at + 8);
        if (type == 1) { out.kind = Value::NUMBER; out.number = raw; return true; }
        if (type == 2) { out.kind = Value::NUMBER; out.number = f32(at + 8); return std::isfinite(out.number); }
        if (type == 3) {
            out.kind = Value::STRING;
            if (!count) return true;
            size_t target;
            if (!relative(at, raw, 2, target)) { error = "SGO string pointer OOB"; return false; }
            return utf16(target, out.text);
        }
        if (type == 0) {
            if (count > 16384) { error = "SGO child count too large"; return false; }
            size_t target;
            if (!relative(at, raw, static_cast<size_t>(count) * 12, target)) {
                error = "SGO list pointer OOB";
                return false;
            }
            out.kind = Value::LIST;
            out.items.resize(count);
            for (uint32_t i = 0; i < count; ++i) {
                if (!node(target + 12u * i, out.items[i], depth + 1, tolerate_opaque)) return false;
            }
            return true;
        }
        // Nested SGO and unfamiliar payloads are deliberately unsupported for
        // the small TRB trunk extraction contract: no guessing/false success.
        if (tolerate_opaque && (type == 4 || type == 5)) {
            opaque_seen = true;
            return true;
        }
        error = "unsupported classic SGO node type";
        return false;
    }
};
inline const Value *child(const Value *v, size_t at) {
    return v && v->kind == Value::LIST && at < v->items.size() ? &v->items[at] : nullptr;
}
inline bool numeric(const Value *v, double &out) {
    if (!v || v->kind != Value::NUMBER || !std::isfinite(v->number)) return false;
    out = v->number;
    return true;
}
} // namespace Detail

// Grass atlas registry: classic SGO named integer roots, using the same bounded reader.
inline bool parse_grass_registry(const uint8_t *data, size_t length,
        std::vector<std::pair<std::string, int>> &slots) {
    slots.clear();
    if (!data || length < 28 || std::memcmp(data, "SGO\0", 4) != 0) return false;
    Detail::Reader r(data, length, false);
    const uint32_t roots = r.u32(8), nodes_off = r.u32(12);
    const uint32_t names = r.u32(16), names_off = r.u32(20);
    if (r.u32(4) != 258 || !roots || roots > 2048 || names != roots ||
            !r.range(nodes_off, size_t(roots) * 12) || !r.range(names_off, size_t(names) * 8)) return false;
    std::vector<std::pair<std::string, int>> parsed;
    for (uint32_t i = 0; i < names; ++i) {
        const size_t entry = size_t(names_off) + i * 8;
        size_t ptr;
        std::string name;
        const uint32_t id = r.u32(entry + 4);
        if (id >= roots || !r.relative(entry, r.i32(entry), 2, ptr) ||
                !r.utf16(ptr, name) || name.empty()) return false;
        for (char &c : name) if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
        const size_t node = size_t(nodes_off) + id * 12;
        if (r.u32(node) != 1 || r.u32(node + 4) != 4 || r.i32(node + 8) < 0) return false;
        for (const auto &prior : parsed) if (prior.first == name) return false;
        parsed.emplace_back(name, r.i32(node + 8));
    }
    slots.swap(parsed);
    return true;
}

// `.mlb` (small objects) keeps the same weighted lists one level higher than `.trb`.
inline Result parse(const uint8_t *data, size_t length, bool small_objects = false) {
    Result result;
    if (!data || length < 28) { result.error = "TRB SGO header missing"; return result; }
    const bool le = std::memcmp(data, "SGO\0", 4) == 0;
    const bool be = std::memcmp(data, "\0OGS", 4) == 0;
    if (!le && !be) { result.error = "TRB is not a classic SGO"; return result; }
    Detail::Reader r(data, length, be);
    const uint32_t roots = r.u32(8), nodes_off = r.u32(12);
    const uint32_t names = r.u32(16), names_off = r.u32(20);
    if (!roots || roots > 128 || names > 256 || !r.range(nodes_off, size_t(roots) * 12) ||
            !r.range(names_off, size_t(names) * 8)) {
        result.error = "TRB SGO root/name table out of bounds";
        return result;
    }
    const Detail::Value *strings = nullptr, *rules = nullptr;
    // Each name-table item points to a named root node. We only evaluate two
    // required fields; other / unknown rules remain untouched.
    Detail::Value parsed_strings, parsed_rules;
    for (uint32_t i = 0; i < names; ++i) {
        const size_t entry = size_t(names_off) + i * 8;
        size_t name_ptr;
        if (!r.relative(entry, r.i32(entry), 2, name_ptr)) {
            result.error = "TRB SGO root-name pointer OOB"; return result;
        }
        std::string name;
        if (!r.utf16(name_ptr, name)) { result.error = r.error; return result; }
        if (name != "strings" && name != "rules") continue;
        const uint32_t root_id = r.u32(entry + 4);
        if (root_id >= roots) { result.error = "TRB SGO root index OOB"; return result; }
        Detail::Value value;
        if (!r.node(size_t(nodes_off) + root_id * 12, value)) {
            result.error = r.error; return result;
        }
        if (name == "strings") { parsed_strings = std::move(value); strings = &parsed_strings; }
        else { parsed_rules = std::move(value); rules = &parsed_rules; }
    }
    if (!strings || !rules || strings->kind != Detail::Value::LIST || rules->kind != Detail::Value::LIST) {
        result.error = "TRB missing strings or rules list"; return result;
    }
    const Detail::Value *choices = small_objects ? Detail::child(rules, 0) : Detail::child(Detail::child(rules, 0), 0);
    if (!choices || choices->kind != Detail::Value::LIST) {
        result.error = "TRB missing weighted trunk model choices"; return result;
    }
    double best = -1.0;
    for (const auto &item : choices->items) {
        const Detail::Value *weight_v = Detail::child(&item, 0);
        const Detail::Value *models = Detail::child(&item, 1);
        double weight;
        if (!Detail::numeric(weight_v, weight) || weight <= 0.0 ||
                !models || models->kind != Detail::Value::LIST) continue;
        result.choice_count++;
        bool first = true;
        for (const auto &index_v : models->items) {
            double index_num;
            if (!Detail::numeric(&index_v, index_num) || index_num < 0.0 ||
                    index_num != std::floor(index_num) || index_num >= strings->items.size()) continue;
            const auto &model = strings->items[static_cast<size_t>(index_num)];
            if (model.kind == Detail::Value::STRING && !model.text.empty()) {
                result.choices.emplace_back(model.text, weight / double(models->items.size()));
                if (first && weight > best) {
                    result.trunk_model = model.text;
                    result.selected_weight = weight;
                    best = weight;
                }
                first = false;
            }
        }
    }
    const Detail::Value *roots_rule = small_objects ? nullptr : Detail::child(Detail::child(rules, 0), 3);
    if (roots_rule && roots_rule->kind == Detail::Value::LIST) {
        double best_root = 0.0;
        for (const auto &entry : roots_rule->items) {
            const Detail::Value *models = Detail::child(&entry, 1);
            double weight, index_num;
            if (!Detail::numeric(Detail::child(&entry, 0), weight) || weight <= best_root || !Detail::numeric(Detail::child(models, 0), index_num) ||
                    index_num < 0.0 || index_num != std::floor(index_num) || index_num >= strings->items.size()) continue;
            const auto &model = strings->items[static_cast<size_t>(index_num)];
            if (model.kind != Detail::Value::STRING) continue;
            result.root_model = model.text;
            best_root = weight;
        }
    }
    // Informational only: rendering these requires separate implementation.
    const Detail::Value *billboard_choices = Detail::child(Detail::child(rules, 1), 0);
    if (billboard_choices && billboard_choices->kind == Detail::Value::LIST) {
        for (const auto &entry : billboard_choices->items) {
            double weight;
            if (Detail::numeric(Detail::child(&entry, 0), weight) && weight > 0.0) {
                result.has_billboard_rule = true; break;
            }
        }
    }
    const Detail::Value *leaf_count = Detail::child(Detail::child(rules, 2), 6);
    double leaf_value;
    if (Detail::numeric(Detail::child(leaf_count, 0), leaf_value) && leaf_value > 0.0)
        result.has_procedural_leaves = true;
    if (result.trunk_model.empty()) { result.error = "TRB has no resolvable weighted trunk model"; return result; }
    result.valid = true;
    return result;
}

} // namespace EDF6TrbPreview
