#pragma once

#include "../core/edf6_trb_preview_core.h"

// Follow the model tuple only. Other MDB strings include debris, armor and LODs.
// Entries are addressed by node index, offsets by their containing node or table.
namespace EDF6UnitPreview {
struct Model {
    std::string archive;
    std::string entry;
    bool body_only = false;
};

inline Model resolve(const uint8_t *bytes, size_t length) {
    if (!bytes || length < 32 || std::memcmp(bytes, "DSGO", 4)) return {};
    EDF6TrbPreview::Detail::Reader r(bytes, length, false);
    const size_t first = r.u32(4), count = r.u32(8), root = r.u32(12);
    if (first < 16 || count == 0 || count > 1000000 || !r.range(first, count * 16) ||
            root < first || (root - first) % 16 || (root - first) / 16 >= count) return {};
    auto child = [&](size_t node, const char *name, uint32_t slot = 0) -> size_t {
        if (!node || r.u32(node + 8) != 3 || r.u32(node + 12)) return 0;
        size_t table;
        if (!r.relative(node, r.i32(node), 16, table)) return 0;
        const uint32_t size = r.u32(table + 12);
        if (!size || size > 65536) return 0;
        if (name) {
            const uint32_t names = r.u32(table + 4);
            size_t start;
            if (names > 4096 || !r.relative(table, r.i32(table), 8 * names, start)) return 0;
            slot = size;
            for (size_t i = 0; i < names; ++i) {
                const size_t pos = start + i * 8;
                size_t at;
                std::string key;
                if (!r.relative(pos, r.i32(pos), 2, at) || !r.utf16(at, key)) return 0;
                if (key == name) {
                    if (slot != size || r.u32(pos + 4) >= size) return 0;
                    slot = r.u32(pos + 4);
                }
            }
        }
        size_t ids;
        if (slot >= size || !r.relative(table, r.i32(table + 8), 4 * size, ids)) return 0;
        const size_t index = r.u32(ids + slot * 4);
        return index < count ? first + index * 16 : 0;
    };
    auto string_at = [&](size_t node, std::string &text) {
        size_t at;
        return node && r.u32(node + 8) == 1 && !r.u32(node + 12) &&
                r.relative(node, r.i32(node), 2, at) && r.utf16(at, text);
    };
    Model result;
    size_t animation = child(root, "animation_model");
    if (!animation) {
        animation = child(root, "body_model");
        result.body_only = true;
    }
    if (!animation) return {};
    size_t tuple = child(animation, "model");
    if (!tuple) tuple = child(animation, nullptr);
    if (!tuple) return {};
    const size_t inner = child(tuple, nullptr);
    if (inner && r.u32(inner + 8) == 3) tuple = inner;
    if (!string_at(child(tuple, nullptr), result.archive) ||
            !string_at(child(tuple, nullptr, 1), result.entry)) return {};
    return result;
}
} // namespace EDF6UnitPreview
