#include "edf6_static_map_core.h"
#include "edf6_packaged_shaders.h"

#include "core/crypto/crypto_core.h"
#include "core/io/image.h"
#include "core/math/math_funcs.h"
#include "core/math/vector4.h"
#include "core/object/object.h"
#include "core/os/mutex.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/material.h"
#include "scene/resources/shader.h"

#include <cstring>

namespace EDF6StaticMapCore {

static bool _range_ok(uint64_t p_offset, uint64_t p_size, uint64_t p_total) {
    return p_offset <= p_total && p_size <= p_total - p_offset;
}

static uint16_t _u16(const Vector<uint8_t> &p, uint64_t o) {
    return (uint16_t)p[o] | ((uint16_t)p[o + 1] << 8);
}

static uint32_t _u32(const Vector<uint8_t> &p, uint64_t o) {
    return (uint32_t)p[o] | ((uint32_t)p[o + 1] << 8) | ((uint32_t)p[o + 2] << 16) | ((uint32_t)p[o + 3] << 24);
}

static int32_t _i32(const Vector<uint8_t> &p, uint64_t o) {
    return (int32_t)_u32(p, o);
}

static float _f32(const Vector<uint8_t> &p, uint64_t o) {
    const uint32_t bits = _u32(p, o);
    float out;
    memcpy(&out, &bits, sizeof(out));
    return out;
}

static float _half_to_float(uint16_t h) {
    const uint32_t sign = ((uint32_t)h & 0x8000U) << 16;
    uint32_t exp = ((uint32_t)h >> 10) & 0x1FU;
    uint32_t mant = (uint32_t)h & 0x3FFU;
    uint32_t bits = 0;
    if (exp == 0) {
        if (mant == 0) {
            bits = sign;
        } else {
            int e = -14;
            while ((mant & 0x400U) == 0) {
                mant <<= 1;
                e--;
            }
            mant &= 0x3FFU;
            bits = sign | ((uint32_t)(e + 127) << 23) | (mant << 13);
        }
    } else if (exp == 31) {
        bits = sign | 0x7F800000U | (mant << 13);
    } else {
        bits = sign | ((exp + (127 - 15)) << 23) | (mant << 13);
    }
    float out;
    memcpy(&out, &bits, sizeof(out));
    return out;
}

static bool _utf16_z(const Vector<uint8_t> &p, int64_t p_offset, String &r_text) {
    if (p_offset < 0 || p_offset >= p.size()) {
        return false;
    }
    Vector<char16_t> chars;
    int64_t c = p_offset;
    while (c + 1 < p.size()) {
        const uint16_t ch = (uint16_t)p[c] | ((uint16_t)p[c + 1] << 8);
        c += 2;
        if (ch == 0) {
            chars.push_back(0);
            r_text = String::utf16(chars.ptr());
            return true;
        }
        chars.push_back((char16_t)ch);
        if (chars.size() > (1 << 20)) {
            return false;
        }
    }
    return false;
}

static bool _ascii_z(const Vector<uint8_t> &p, int64_t p_offset, String &r_text) {
    if (p_offset < 0 || p_offset >= p.size()) {
        return false;
    }
    Vector<char> chars;
    int64_t c = p_offset;
    while (c < p.size()) {
        const uint8_t ch = p[c++];
        if (ch == 0) {
            chars.push_back(0);
            r_text = String::utf8(chars.ptr());
            return true;
        }
        chars.push_back((char)ch);
        if (chars.size() > (1 << 20)) {
            return false;
        }
    }
    return false;
}

String asset_stem(const String &p_name) {
    return p_name.replace("\\", "/").get_file().get_basename();
}

int MarcResult::find_block_ci(const String &p_name) const {
    const String needle = p_name.to_lower();
    int found = -1;
    for (int i = 0; i < blocks.size(); i++) {
        if (blocks[i].name.to_lower() == needle) {
            if (found >= 0) {
                return -2;
            }
            found = i;
        }
    }
    return found;
}

MarcResult parse_marc(const Vector<uint8_t> &p_data) {
    MarcResult out;
    if (p_data.size() < 0x24 || p_data[0] != 'M' || p_data[1] != 'A' || p_data[2] != 'R' || p_data[3] != 'C') {
        out.error = "Not a MARC container.";
        return out;
    }
    const uint32_t count = _u32(p_data, 0x18);
    if (count == 0 || count > 4096) {
        out.error = "MARC block count is unreasonable.";
        return out;
    }
    const uint64_t descriptor_bytes = (uint64_t)count * 24U;
    if (descriptor_bytes > (uint64_t)p_data.size() || (uint64_t)p_data.size() - descriptor_bytes < 0x24) {
        out.error = "MARC descriptor table is outside the file.";
        return out;
    }
    const uint64_t descriptor_offset = (uint64_t)p_data.size() - descriptor_bytes;
    for (uint32_t i = 0; i < count; i++) {
        const uint64_t e = descriptor_offset + (uint64_t)i * 24U;
        const int32_t name_rel = _i32(p_data, e + 0);
        const uint32_t payload_offset = _u32(p_data, e + 4);
        const uint32_t payload_size = _u32(p_data, e + 8);
        const int64_t name_abs = (int64_t)e + (int64_t)name_rel;
        String name;
        if (!_utf16_z(p_data, name_abs, name) || name.is_empty()) {
            out.error = "MARC block has an invalid name.";
            out.blocks.clear();
            return out;
        }
        if (!_range_ok(payload_offset, payload_size, p_data.size())) {
            out.error = "MARC block payload is outside the file: " + name;
            out.blocks.clear();
            return out;
        }
        MarcBlock block;
        block.name = name;
        block.data.resize(payload_size);
        if (payload_size > 0) {
            memcpy(block.data.ptrw(), p_data.ptr() + payload_offset, payload_size);
        }
        out.blocks.push_back(block);
    }
    out.valid = true;
    return out;
}

MapbResult parse_mapb(const Vector<uint8_t> &p_data) {
    MapbResult out;
    if (p_data.size() < 0x28 || p_data[0] != 'M' || p_data[1] != 'A' || p_data[2] != 'P' || p_data[3] != 'B') {
        out.error = "Not an EDF6 MAPB block.";
        return out;
    }
    const uint32_t t1_offset = _u32(p_data, 0x18);
    const uint32_t t1_count = _u32(p_data, 0x1C);
    const uint32_t t2_offset = _u32(p_data, 0x20);
    const uint32_t t2_count = _u32(p_data, 0x24);
    if (t1_count == 0 || t1_count > 100000U || t2_count > 1000000U) {
        out.error = "MAPB T1/T2 counts are unreasonable.";
        return out;
    }
    if (t1_offset >= t2_offset || t2_offset > (uint32_t)p_data.size()) {
        out.error = "MAPB T1/T2 offsets are invalid.";
        return out;
    }
    const uint32_t t1_span = t2_offset - t1_offset;
    // EDF6 T1 records are 60 bytes. Some retail maps (IG_SANGAKU506, NW_HAIKYO601) carry
    // an auxiliary section between T1 and T2 made of variable-length rows:
    // n x u32 T2 index, then i32 -4*n, then u32 n (n = 1 gives the 12-byte rows seen
    // in SANGAKU506). It is recognized, bounded and ignored here (not an asset row or
    // transform); same rule as knowledge_integration/native_mac_transform_patch.py.
    const uint64_t t1_end_60 = (uint64_t)t1_offset + (uint64_t)t1_count * 60U;
    bool auxiliary_rows = false;
    if (t1_end_60 < t2_offset && ((uint64_t)t2_offset - t1_end_60) % 4U == 0 &&
            _range_ok(t1_end_60, (uint64_t)t2_offset - t1_end_60, p_data.size())) {
        uint64_t pos = t1_end_60;
        int rows = 0;
        bool ok = true;
        while (ok && pos < t2_offset) {
            uint32_t n = 0;
            while (true) {
                if (pos + 4U > t2_offset || n > 64U) { ok = false; break; }
                const int32_t value = (int32_t)_u32(p_data, pos);
                if (n > 0 && value == -4 * (int32_t)n && pos + 8U <= t2_offset && _u32(p_data, pos + 4) == n) {
                    pos += 8U;
                    break;
                }
                if (_u32(p_data, pos) >= t2_count) { ok = false; break; }
                n++;
                pos += 4U;
            }
            if (ok && ++rows > 4096) ok = false;
        }
        auxiliary_rows = ok && pos == t2_offset;
    }
    if (!auxiliary_rows && t1_span % t1_count != 0) {
        out.error = "MAPB T1 span is not divisible by T1 count.";
        return out;
    }
    out.t1_stride = auxiliary_rows ? 60 : (int)(t1_span / t1_count);
    if (out.t1_stride < 16 || out.t1_stride > 512) {
        out.error = "MAPB T1 stride is outside the supported sanity range.";
        return out;
    }
    if (!_range_ok(t1_offset, t1_span, p_data.size())) {
        out.error = "MAPB T1 table is outside the block.";
        return out;
    }
    out.assets.resize(t1_count);
    for (uint32_t i = 0; i < t1_count; i++) {
        const uint64_t e = (uint64_t)t1_offset + (uint64_t)i * out.t1_stride;
        if (!_range_ok(e, 16, p_data.size())) {
            out.error = "MAPB T1 row is truncated.";
            out.assets.clear();
            return out;
        }
        const int32_t rel = _i32(p_data, e + 12);
        String name;
        if (!_utf16_z(p_data, (int64_t)e + 12 + rel, name) || name.is_empty()) {
            out.error = "MAPB T1 asset name is invalid.";
            out.assets.clear();
            return out;
        }
        MapbAsset asset;
        asset.index = i;
        asset.class_id = (int)_u32(p_data, e + 0);
        asset.name = name;
        asset.is_distant_view = (out.t1_stride >= 0x24 && _u32(p_data, e + 0x20) != 0);
        out.assets.write[i] = asset;
    }
    constexpr uint32_t T2_STRIDE = 72;
    if (!_range_ok(t2_offset, (uint64_t)t2_count * T2_STRIDE, p_data.size())) {
        out.error = "MAPB T2 table is outside the block.";
        return out;
    }
    out.placements.resize(t2_count);
    for (uint32_t i = 0; i < t2_count; i++) {
        const uint64_t e = (uint64_t)t2_offset + (uint64_t)i * T2_STRIDE;
        const int32_t parent_rel = _i32(p_data, e + 0);
        const int64_t parent_abs = (int64_t)e + parent_rel;
        const int64_t delta = parent_abs - (int64_t)t1_offset;
        if (delta < 0 || delta % out.t1_stride != 0) {
            out.error = "MAPB T2 parent reference is invalid.";
            out.placements.clear();
            return out;
        }
        const int parent = (int)(delta / out.t1_stride);
        if (parent < 0 || parent >= out.assets.size()) {
            out.error = "MAPB T2 parent index is out of range.";
            out.placements.clear();
            return out;
        }
        MapbPlacement row;
        row.index = i;
        row.asset_index = parent;
        row.asset_name = out.assets[parent].name;
        row.position = Vector3(_f32(p_data, e + 4), _f32(p_data, e + 8), _f32(p_data, e + 12));
        row.rotation_deg = Vector3(_f32(p_data, e + 16), _f32(p_data, e + 20), _f32(p_data, e + 24));
        row.is_distant_view = out.assets[parent].is_distant_view || (_u32(p_data, e + 0x44) != 0);
        if (!row.position.is_finite() || !row.rotation_deg.is_finite()) {
            out.error = "MAPB T2 contains non-finite transform values.";
            out.placements.clear();
            return out;
        }
        out.placements.write[i] = row;
    }
    out.valid = true;
    return out;
}

// Strict optional MAPO part decode. Legacy counts-only fixtures are supported when
// both part and link counts are zero. This leaves MOSB explicitly unresolved.
MapoInfo parse_mapo(const Vector<uint8_t> &p_data, int p_expected_objects, const MapbResult *p_mapb) {
    MapoInfo out;
    if (p_data.size() < 0x30 || p_data[0] != 'M' || p_data[1] != 'A' || p_data[2] != 'P' || p_data[3] != 'O') {
        out.error = "Not an EDF6 MAPO block.";
        return out;
    }
    const uint32_t group_offset = _u32(p_data, 0x08);
    const uint32_t group_count = _u32(p_data, 0x0C);
    const uint32_t part_offset = _u32(p_data, 0x20);
    const uint32_t part_count = _u32(p_data, 0x24);
    const uint32_t link_offset = _u32(p_data, 0x28);
    const uint32_t link_count = _u32(p_data, 0x2C);
    if (group_count > 1000000U || part_count > 1000000U || link_count > 1000000U ||
            group_offset > (uint32_t)p_data.size() || part_offset > (uint32_t)p_data.size() ||
            link_offset > (uint32_t)p_data.size()) {
        out.error = "MAPO header counts/offsets are unreasonable.";
        return out;
    }
    if (p_expected_objects >= 0 && (int)group_count != p_expected_objects) {
        out.error = vformat("MAPO object count %d does not match MAPB placement count %d.", group_count, p_expected_objects);
        return out;
    }
    if (p_mapb && p_mapb->placements.size() != (int)group_count) {
        out.error = "MAPO part association requires one MAPB placement per MAPO group.";
        return out;
    }
    out.object_count = group_count;
    out.slot_count = part_count;
    out.reference_count = link_count;
    out.parts_by_placement.resize(group_count);
    out.colour_by_placement.resize(group_count);
    if (part_count == 0 && link_count == 0) {
        out.valid = true; // No MAPO part records: old qualification descriptor.
        return out;
    }
    if (part_count == 0 || link_count == 0 || link_offset <= part_offset ||
            (link_offset - part_offset) % part_count != 0 ||
            !_range_ok(group_offset, (uint64_t)group_count * 28, p_data.size()) ||
            !_range_ok(link_offset, (uint64_t)link_count * 4, p_data.size())) {
        out.error = "MAPO group/part/link table bounds are invalid.";
        return out;
    }
    const uint32_t stride = (link_offset - part_offset) / part_count;
    if ((stride != 56 && stride != 60) || !_range_ok(part_offset, (uint64_t)part_count * stride, p_data.size())) {
        out.error = "MAPO part record stride or bounds are unsupported.";
        return out;
    }
    const uint32_t colour_offset = stride == 60 ? _u32(p_data, 0x40) : 0;
    const uint32_t colour_count = stride == 60 ? _u32(p_data, 0x44) : 0;
    const auto read_colour = [&](int64_t p_record, MapoPart &r_part) {
        const int32_t rel = _i32(p_data, p_record + 16);
        const int64_t at = p_record + (int64_t)rel;
        if (rel == 0 || rel == -1 || colour_count == 0 || at < (int64_t)colour_offset || (at - colour_offset) % 16 != 0 ||
                at >= (int64_t)colour_offset + 16 * (int64_t)colour_count || !_range_ok((uint64_t)at, 16, p_data.size())) return;
        const Color c(_f32(p_data, at), _f32(p_data, at + 4), _f32(p_data, at + 8));
        if (!Math::is_finite(c.r) || !Math::is_finite(c.g) || !Math::is_finite(c.b)) return;
        r_part.change_color = c;
        r_part.has_change_color = true;
    };
    for (uint32_t gi = 0; gi < group_count; gi++) {
        // A MAPO group is not universally a part list. EDF tree placements
        // reuse these bytes as tree-specific data. Only parse strict MOSB
        // parts when MAPB establishes that the placement is a MOSB. This
        // prevents an unrelated tree record from rejecting the entire map.
        // Without a MAPB witness, retain legacy strict parsing semantics.
        if (p_mapb && p_mapb->placements[gi].asset_name.get_extension().to_lower() != "mosb") {
            const uint64_t row = (uint64_t)group_offset + (uint64_t)gi * 28;
            const int64_t link = (int64_t)row + _i32(p_data, row + 4);
            if (_i32(p_data, row + 8) > 0 && link >= (int64_t)link_offset && (link - link_offset) % 4 == 0 &&
                    link < (int64_t)link_offset + 4 * (int64_t)link_count) {
                const int64_t record = link + (int64_t)_i32(p_data, link);
                if (record >= (int64_t)part_offset && (record - part_offset) % stride == 0 &&
                        record < (int64_t)part_offset + (int64_t)stride * part_count) {
                    read_colour(record, out.colour_by_placement.write[gi]);
                }
            }
            continue;
        }
        const uint64_t group = (uint64_t)group_offset + (uint64_t)gi * 28;
        const int32_t rel = _i32(p_data, group + 4);
        const int32_t count = _i32(p_data, group + 8);
        if (rel == 0 && count == 0) continue;
        if (rel == 0 || count <= 0 || count > (int32_t)link_count) {
            out.error = vformat("MAPO placement %d has invalid part link count.", gi);
            return out;
        }
        const int64_t first = (int64_t)group + rel;
        if (first < (int64_t)link_offset || (first - link_offset) % 4 != 0 ||
                !_range_ok((uint64_t)first, (uint64_t)count * 4, p_data.size()) ||
                (uint64_t)first + (uint64_t)count * 4 > (uint64_t)link_offset + (uint64_t)link_count * 4) {
            out.error = vformat("MAPO placement %d references links outside the link table.", gi);
            return out;
        }
        for (int j = 0; j < count; j++) {
            const int64_t link = first + (int64_t)j * 4;
            const int64_t record = link + (int64_t)_i32(p_data, link);
            if (record < (int64_t)part_offset || (record - part_offset) % stride != 0 ||
                    record >= (int64_t)part_offset + (int64_t)stride * part_count) {
                out.error = vformat("MAPO placement %d references a part outside its part table.", gi);
                return out;
            }
            auto read_part_string = [&](int field, String &r_value) -> bool {
                const int32_t offset = _i32(p_data, record + field);
                if (offset == 0) {
                    r_value = String();
                    return true;
                }
                return _utf16_z(p_data, record + (int64_t)offset, r_value);
            };
            MapoPart part;
            part.source_index = (record - part_offset) / stride;
            if (!read_part_string(0x20, part.model_name) ||
                    !read_part_string(0x14, part.destroyed_model_name) ||
                    !read_part_string(0x28, part.lod1_model_name) ||
                    (stride == 60 && !read_part_string(0x30, part.lod2_model_name))) {
                out.error = vformat("MAPO placement %d contains an invalid part model name.", gi);
                return out;
            }
            const int32_t trans_rel = _i32(p_data, record + 12);
            if (trans_rel != 0) {
                const int64_t t = record + (int64_t)trans_rel;
                if (t < 0 || !_range_ok((uint64_t)t, 12, p_data.size())) {
                    out.error = "MAPO part translation is outside its block.";
                    return out;
                }
                part.local_translation = Vector3(_f32(p_data, t), _f32(p_data, t + 4), _f32(p_data, t + 8));
            }
            const int32_t quat_rel = _i32(p_data, record + 8);
            if (quat_rel != 0) {
                const int64_t q = record + (int64_t)quat_rel;
                if (q < 0 || !_range_ok((uint64_t)q, 16, p_data.size())) {
                    out.error = "MAPO part quaternion is outside its block.";
                    return out;
                }
                part.local_rotation = Quaternion(_f32(p_data, q), _f32(p_data, q + 4), _f32(p_data, q + 8), _f32(p_data, q + 12));
                part.has_local_rotation = true;
                if (!part.local_rotation.is_finite() || part.local_rotation.length_squared() < 0.000001f) {
                    out.error = "MAPO part quaternion is non-finite or degenerate.";
                    return out;
                }
            }
            if (!part.local_translation.is_finite()) {
                out.error = "MAPO part translation is non-finite.";
                return out;
            }
            read_colour(record, part);
            out.parts_by_placement.write[gi].push_back(part);
        }
    }
    out.part_lists_decoded = true;
    out.valid = true;
    return out;
}

struct _Decl {
    uint32_t format = 0;
    uint32_t byte_offset = 0;
    uint32_t stream = 0;
    String semantic;
};

static bool _decl_fits_stride(const _Decl *p_decl, uint32_t p_stride, uint32_t p_bytes) {
    if (!p_decl) {
        return true;
    }
    return p_decl->byte_offset <= p_stride && p_bytes <= p_stride - p_decl->byte_offset;
}

static const _Decl *_find_decl(const Vector<_Decl> &p_decls, const String &p_semantic, int p_stream = -1) {
    const _Decl *single = nullptr;
    int count = 0;
    for (int i = 0; i < p_decls.size(); i++) {
        if (p_decls[i].semantic != p_semantic) {
            continue;
        }
        count++;
        single = &p_decls[i];
        if (p_stream >= 0 && (int)p_decls[i].stream == p_stream) {
            return &p_decls[i];
        }
        if (p_stream < 0) {
            return &p_decls[i];
        }
    }
    return (p_stream >= 0 && count == 1) ? single : nullptr;
}

static Vector3 _decode_vec3(const Vector<uint8_t> &p, uint64_t base, const _Decl &d) {
    const uint64_t o = base + d.byte_offset;
    if (d.format == 4) {
        return Vector3(_f32(p, o), _f32(p, o + 4), _f32(p, o + 8));
    }
    if (d.format == 7) {
        return Vector3(_half_to_float(_u16(p, o)), _half_to_float(_u16(p, o + 2)), _half_to_float(_u16(p, o + 4)));
    }
    return Vector3();
}

static Vector2 _decode_vec2(const Vector<uint8_t> &p, uint64_t base, const _Decl &d) {
    const uint64_t o = base + d.byte_offset;
    if (d.format == 12) {
        return Vector2(_f32(p, o), _f32(p, o + 4));
    }
    if (d.format == 7) {
        return Vector2(_half_to_float(_u16(p, o)), _half_to_float(_u16(p, o + 2)));
    }
    return Vector2();
}

static Vector4 _decode_vec4(const Vector<uint8_t> &p, uint64_t base, const _Decl &d) {
    const uint64_t o = base + d.byte_offset;
    if (d.format == 1) {
        return Vector4(_f32(p, o), _f32(p, o + 4), _f32(p, o + 8), _f32(p, o + 12));
    }
    if (d.format == 7) {
        return Vector4(_half_to_float(_u16(p, o)), _half_to_float(_u16(p, o + 2)), _half_to_float(_u16(p, o + 4)), _half_to_float(_u16(p, o + 6)));
    }
    return Vector4(1, 0, 0, 1);
}

static const MdbParameter *_find_param(const MdbMaterial &p_mat, const String &p_name) {
    const String needle = p_name.to_lower();
    for (int i = 0; i < p_mat.parameters.size(); i++) {
        if (p_mat.parameters[i].name.to_lower() == needle) {
            return &p_mat.parameters[i];
        }
    }
    return nullptr;
}

static const MdbSampler *_find_sampler(const MdbMaterial &p_mat, const String &p_name) {
    const String needle = p_name.to_lower();
    for (int i = 0; i < p_mat.samplers.size(); i++) {
        if (p_mat.samplers[i].slot_name.to_lower() == needle) {
            return &p_mat.samplers[i];
        }
    }
    return nullptr;
}

static const MdbTextureRecord *_find_texture(const Vector<MdbTextureRecord> &p_textures, int p_index) {
    for (int i = 0; i < p_textures.size(); i++) {
        if (p_textures[i].index == p_index) {
            return &p_textures[i];
        }
    }
    if (p_index >= 0 && p_index < p_textures.size()) {
        return &p_textures[p_index];
    }
    return nullptr;
}

struct _DdsResult {
    Ref<ImageTexture> texture;
    int width = 0;
    int height = 0;
    int decoded_bytes = 0;
    String decoded_sha256;
    bool valid = false;
    String error;
};

static int _mip_size(int w, int h, int mips, int block_bytes) {
    int total = 0;
    for (int i = 0; i < mips; i++) {
        total += MAX(1, (w + 3) >> 2) * MAX(1, (h + 3) >> 2) * block_bytes;
        w = MAX(1, w >> 1);
        h = MAX(1, h >> 1);
    }
    return total;
}

bool decompress_dxt1_punch_through(const Ref<Image> &p_image) {
    if (p_image.is_null() || p_image->is_empty() || p_image->get_format() != Image::FORMAT_DXT1) {
        return false;
    }
    const Vector<uint8_t> data = p_image->get_data();
    const int blocks = MAX(1, (p_image->get_width() + 3) >> 2) * MAX(1, (p_image->get_height() + 3) >> 2);
    if (data.size() < blocks * 8) {
        return false;
    }
    const uint8_t *blk = data.ptr();
    bool punch_through = false;
    for (int bi = 0; bi < blocks && !punch_through; bi++, blk += 8) {
        const uint16_t c0 = uint16_t(blk[0] | (blk[1] << 8));
        const uint16_t c1 = uint16_t(blk[2] | (blk[3] << 8));
        if (c0 > c1) continue;
        const uint32_t bits = uint32_t(blk[4]) | (uint32_t(blk[5]) << 8) | (uint32_t(blk[6]) << 16) | (uint32_t(blk[7]) << 24);
        for (int t = 0; t < 16; t++) {
            if (((bits >> (2 * t)) & 3U) == 3U) { punch_through = true; break; }
        }
    }
    if (!punch_through) {
        return false;
    }
    p_image->decompress();
    if (p_image->get_format() != Image::FORMAT_RGBA8) {
        p_image->convert(Image::FORMAT_RGBA8);
    }
    return true;
}

static _DdsResult _decode_dds(const Vector<uint8_t> &p_data) {
    _DdsResult out;
    if (p_data.size() < 128 || _u32(p_data, 0) != 0x20534444U || _u32(p_data, 4) != 124U) {
        out.error = "DDS header is invalid.";
        return out;
    }
    const int h = (int)_u32(p_data, 12);
    const int w = (int)_u32(p_data, 16);
    const int mips = MAX(1, (int)_u32(p_data, 28));
    if (w <= 0 || h <= 0 || w > 32768 || h > 32768 || mips > 32) {
        out.error = "DDS dimensions/mips are unreasonable.";
        return out;
    }
    String fourcc;
    for (int i = 84; i < 88; i++) {
        fourcc += String::chr(p_data[i]);
    }
    int data_offset = 128;
    int block_bytes = 0;
    Image::Format format = Image::FORMAT_DXT1;
    if (fourcc == "DXT1") { format = Image::FORMAT_DXT1; block_bytes = 8; }
    else if (fourcc == "DXT3") { format = Image::FORMAT_DXT3; block_bytes = 16; }
    else if (fourcc == "DXT5") { format = Image::FORMAT_DXT5; block_bytes = 16; }
    else if (fourcc == "ATI1" || fourcc == "BC4U") { format = Image::FORMAT_RGTC_R; block_bytes = 8; }
    else if (fourcc == "ATI2" || fourcc == "BC5U") { format = Image::FORMAT_RGTC_RG; block_bytes = 16; }
    else if (fourcc == "DX10") {
        if (p_data.size() < 148) { out.error = "DDS DX10 header is truncated."; return out; }
        const uint32_t dxgi = _u32(p_data, 128);
        const uint32_t dim = _u32(p_data, 132);
        const uint32_t array_size = _u32(p_data, 140);
        if (dim != 3 || array_size != 1) { out.error = "Static DDS is not a single Texture2D."; return out; }
        data_offset = 148;
        if (dxgi == 71 || dxgi == 72) { format = Image::FORMAT_DXT1; block_bytes = 8; }
        else if (dxgi == 77 || dxgi == 78) { format = Image::FORMAT_DXT5; block_bytes = 16; }
        else if (dxgi == 83) { format = Image::FORMAT_RGTC_RG; block_bytes = 16; }
        else if (dxgi == 98 || dxgi == 99) { format = Image::FORMAT_BPTC_RGBA; block_bytes = 16; }
        else { out.error = "Unsupported static DDS DXGI format."; return out; }
    } else {
        out.error = "Unsupported static DDS FourCC: " + fourcc;
        return out;
    }
    const int payload_bytes = _mip_size(w, h, mips, block_bytes);
    if (!_range_ok(data_offset, payload_bytes, p_data.size())) {
        out.error = "DDS mip payload is truncated.";
        return out;
    }
    Vector<uint8_t> payload;
    payload.resize(payload_bytes);
    memcpy(payload.ptrw(), p_data.ptr() + data_offset, payload_bytes);
    // Some chains stop a level or two before 1x1 and Godot wants them complete: repeat the last block.
    int full_mips = 1;
    for (int lw = w, lh = h; lw > 1 || lh > 1; lw = MAX(1, lw >> 1), lh = MAX(1, lh >> 1)) full_mips++;
    const int missing_bytes = mips > 1 && mips < full_mips ? _mip_size(w, h, full_mips, block_bytes) - payload_bytes : 0;
    if (missing_bytes > 0 && missing_bytes <= 4 * block_bytes) {
        payload.resize(payload_bytes + missing_bytes);
        for (int at = payload_bytes; at < payload.size(); at += block_bytes) {
            memcpy(payload.ptrw() + at, p_data.ptr() + data_offset + payload_bytes - block_bytes, block_bytes);
        }
    } else if (missing_bytes > 0) {
        payload.resize(_mip_size(w, h, 1, block_bytes)); // only the full-size level
    }
    Ref<Image> image = Image::create_from_data(w, h, mips > 1 && missing_bytes <= 4 * block_bytes, format, payload);
    if (image.is_null() || image->is_empty()) {
        out.error = "Godot rejected static DDS texture data.";
        return out;
    }
    // Godot uploads FORMAT_DXT1 as BC1_RGB (no alpha). EDF6 cutout textures (leaves,
    // fences, grilles, grass) use BC1 1-bit punch-through alpha, which would then decode as
    // opaque black. When any top-mip block uses that mode, decompress to RGBA8.
    decompress_dxt1_punch_through(image);
    out.texture = ImageTexture::create_from_image(image);
    if (out.texture.is_null()) {
        out.error = "ImageTexture::create_from_image failed.";
        return out;
    }
    out.width = w;
    out.height = h;
    out.decoded_bytes = p_data.size();
    unsigned char hash[32];
    CryptoCore::sha256(p_data.ptr(), p_data.size(), hash);
    out.decoded_sha256 = String::hex_encode_buffer(hash, 32).to_lower();
    out.valid = true;
    return out;
}

static int _find_rab_texture(const EDF6RabCore::FileInfo &p_rab, const String &p_filename) {
    String name = p_filename.replace("\\", "/").get_file();
    if (name.is_empty()) {
        return EDF6RabCore::FIND_NOT_FOUND;
    }
    int hit = EDF6RabCore::find_entry_exact(p_rab, name, false);
    if (hit >= 0 || hit == EDF6RabCore::FIND_AMBIGUOUS) {
        return hit;
    }
    if (name.to_lower().ends_with(".dds") && !name.to_lower().ends_with(".lod.dds")) {
        const String lod = name.substr(0, name.length() - 4) + ".lod.dds";
        return EDF6RabCore::find_entry_exact(p_rab, lod, false);
    }
    return EDF6RabCore::FIND_NOT_FOUND;
}

static float _param_scalar(const MdbMaterial &p_mat, const String &p_name, float p_default) {
    const MdbParameter *p = _find_param(p_mat, p_name);
    return p && Math::is_finite(p->values[0]) ? p->values[0] : p_default;
}

static float _legacy_roughness_from_mdb(const MdbMaterial &p_mat, float p_default) {
    const float r = _param_scalar(p_mat, "roughness", p_default);
    const MdbParameter *spec_pow_param = _find_param(p_mat, "specular_pow");
    if (spec_pow_param && Math::is_finite(spec_pow_param->values[0]) && spec_pow_param->values[0] > 1.0f && r <= 0.05f) {
        const float sp = CLAMP(spec_pow_param->values[0], 1.0f, 128.0f);
        return CLAMP(0.45f + 0.45f * (1.0f - sp / 128.0f), 0.45f, 0.90f);
    }
    return CLAMP(r, 0.0f, 1.0f);
}

static Color _param_color(const MdbMaterial &p_mat, const String &p_name, const Color &p_default) {
    const MdbParameter *p = _find_param(p_mat, p_name);
    if (!p || !Math::is_finite(p->values[0]) || !Math::is_finite(p->values[1]) || !Math::is_finite(p->values[2])) {
        return p_default;
    }
    const float a = (p->comp_count >= 4 && Math::is_finite(p->values[3])) ? p->values[3] : p_default.a;
    return Color(p->values[0], p->values[1], p->values[2], a);
}

// Native constants are linear and go to plain vec4 uniforms. The value must be a Vector4: when a material is saved,
// ShaderMaterial replaces a Color on a vec4 without source_color by the shader default.
static Vector4 _vec4(const Color &p_color) {
    return Vector4(p_color.r, p_color.g, p_color.b, p_color.a);
}

static Vector<String> _roles_for_slot(const String &p_slot) {
    Vector<String> roles;
    const String s = p_slot.to_lower();
    if (s == "albedo" || s == "bubble_albedo") {
        roles.push_back("albedo");
    } else if (s == "normal" || s == "normal_map1") {
        roles.push_back("normal");
    } else if (s == "normal_map2") {
        roles.push_back("normal_map2");
    } else if (s == "normal_map3") {
        roles.push_back("normal_map3");
    } else if (s == "param_cm0_cm1" || s == "switching_mask") {
        roles.push_back("color_mask");
    } else if (s == "dirt") {
        roles.push_back("dirt");
    } else if (s == "param_occlusion" || s == "occlusion") {
        roles.push_back("param_occlusion");
    } else if (s == "interior_texture") {
        roles.push_back("interior_texture");
    } else if (s == "window_frame_texture") {
        roles.push_back("window_frame_texture");
    } else if (s == "window_normal") {
        roles.push_back("window_normal");
    } else if (s.begins_with("param_r_m")) {
        if (s.contains("light")) {
            roles.push_back("light_mask");
            roles.push_back(s.ends_with("_hr") ? "param_r_m_hr" : "param_r_m");
        } else {
            roles.push_back(s.ends_with("_hr") ? "param_r_m_hr" : "param_r_m");
        }
    }
    return roles;
}

static String _uniform_for_role(const String &p_role) {
    if (p_role == "albedo" || p_role == "bubble_albedo") return "u_albedo_tex";
    if (p_role == "normal" || p_role == "normal_map1") return "u_normal_tex";
    if (p_role == "normal_map2") return "u_water_normal2_tex";
    if (p_role == "normal_map3") return "u_water_normal3_tex";
    if (p_role == "packed" || p_role == "param_r_m" || p_role == "param_r_m_hr") return "u_packed_tex";
    if (p_role == "color_mask" || p_role == "param_cm0_cm1") return "u_color_mask_tex";
    if (p_role == "light_mask" || p_role == "emission_mask") return "u_emission_mask_tex";
    if (p_role == "dirt") return "u_dirt_tex";
    if (p_role == "param_occlusion" || p_role == "occlusion") return "u_occlusion_tex";
    if (p_role == "interior_texture") return "u_interior_tex";
    if (p_role == "window_frame_texture") return "u_window_frame_tex";
    if (p_role == "window_normal") return "u_window_normal_tex";
    return String();
}

// Shaders and placeholder textures are the same for every model, so one live copy is shared (a city had 696 shaders).
// Only weak references are kept, and never to a resource that was already saved to a file of some scene.
template <class T>
static Ref<T> _shared_resource(HashMap<String, ObjectID> &r_map, const String &p_key) {
    const ObjectID *id = r_map.getptr(p_key);
    const Ref<T> found = id ? Ref<T>(ObjectDB::get_instance<T>(*id)) : Ref<T>();
    return found.is_valid() && found->get_path().is_empty() ? found : Ref<T>();
}
static Mutex _shared_resource_mutex;

static Ref<ImageTexture> _solid_color_texture(uint8_t r, uint8_t g, uint8_t b, uint8_t a) {
    static HashMap<String, ObjectID> shared;
    MutexLock lock(_shared_resource_mutex);
    const String key = vformat("%d,%d,%d,%d", r, g, b, a);
    const Ref<ImageTexture> found = _shared_resource<ImageTexture>(shared, key);
    if (found.is_valid()) {
        return found;
    }
    Vector<uint8_t> bytes;
    bytes.resize(16);
    uint8_t *w = bytes.ptrw();
    for (int i = 0; i < 4; i++) {
        w[i * 4 + 0] = r;
        w[i * 4 + 1] = g;
        w[i * 4 + 2] = b;
        w[i * 4 + 3] = a;
    }
    Ref<Image> img = Image::create_from_data(2, 2, false, Image::FORMAT_RGBA8, bytes);
    const Ref<ImageTexture> texture = ImageTexture::create_from_image(img);
    shared.insert(key, texture->get_instance_id());
    return texture;
}

struct _CachedTexture {
    Ref<ImageTexture> texture;
    String source;
    int width = 0;
    int height = 0;
    int decoded_bytes = 0;
    String decoded_sha256;
    bool valid = false;
    String error;
};

static const _CachedTexture *_decode_texture_by_index(int p_texture_index, const Vector<MdbTextureRecord> &p_textures, const Vector<uint8_t> &p_rab_data, const EDF6RabCore::FileInfo &p_rab, HashMap<int, _CachedTexture> &r_cache) {
    if (p_texture_index < 0) return nullptr;
    if (r_cache.has(p_texture_index)) {
        return &r_cache[p_texture_index];
    }
    _CachedTexture entry;
    const MdbTextureRecord *record = _find_texture(p_textures, p_texture_index);
    if (!record || record->filename.is_empty()) {
        entry.error = "Empty texture record or filename.";
        r_cache.insert(p_texture_index, entry);
        return &r_cache[p_texture_index];
    }
    const int rab_entry = _find_rab_texture(p_rab, record->filename);
    if (rab_entry == EDF6RabCore::FIND_AMBIGUOUS) {
        entry.error = "RAB texture name is ambiguous: " + record->filename;
        r_cache.insert(p_texture_index, entry);
        return &r_cache[p_texture_index];
    }
    if (rab_entry < 0) {
        entry.error = "Texture is absent from map RAB: " + record->filename;
        r_cache.insert(p_texture_index, entry);
        return &r_cache[p_texture_index];
    }
    if (!p_rab.shared_textures.has(rab_entry)) {
        const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(p_rab_data, p_rab, rab_entry);
        if (!decoded.valid) {
            entry.error = decoded.error;
            r_cache.insert(p_texture_index, entry);
            return &r_cache[p_texture_index];
        }
        const _DdsResult dds = _decode_dds(decoded.data);
        if (!dds.valid) {
            entry.error = dds.error;
            r_cache.insert(p_texture_index, entry);
            return &r_cache[p_texture_index];
        }
        EDF6RabCore::SharedTexture decoded_texture;
        decoded_texture.texture = dds.texture;
        decoded_texture.width = dds.width;
        decoded_texture.height = dds.height;
        decoded_texture.decoded_bytes = dds.decoded_bytes;
        decoded_texture.decoded_sha256 = dds.decoded_sha256;
        p_rab.shared_textures.insert(rab_entry, decoded_texture);
    }
    const EDF6RabCore::SharedTexture &shared = p_rab.shared_textures[rab_entry];
    entry.valid = true;
    entry.texture = shared.texture;
    entry.source = p_rab.entries[rab_entry].name;
    entry.width = shared.width;
    entry.height = shared.height;
    entry.decoded_bytes = shared.decoded_bytes;
    entry.decoded_sha256 = shared.decoded_sha256;
    r_cache.insert(p_texture_index, entry);
    return &r_cache[p_texture_index];
}

static const _CachedTexture *_texture_for_sampler(const MdbMaterial &p_mat, const Vector<MdbTextureRecord> &p_textures, const String &p_slot, const Vector<uint8_t> &p_rab_data, const EDF6RabCore::FileInfo &p_rab, HashMap<int, _CachedTexture> &r_cache) {
    const MdbSampler *sampler = _find_sampler(p_mat, p_slot);
    if (!sampler) {
        return nullptr;
    }
    return _decode_texture_by_index(sampler->texture_index, p_textures, p_rab_data, p_rab, r_cache);
}

static Ref<Shader> _get_or_compile_shader(const String &p_source, HashMap<String, Ref<Shader>> &r_cache) {
    if (r_cache.has(p_source)) {
        return r_cache[p_source];
    }
    static HashMap<String, ObjectID> shared;
    MutexLock lock(_shared_resource_mutex);
    Ref<Shader> shader = _shared_resource<Shader>(shared, p_source);
    if (shader.is_null()) {
        shader.instantiate();
        shader->set_code(p_source);
        shared.insert(p_source, shader->get_instance_id());
    }
    r_cache.insert(p_source, shader);
    return shader;
}

static MdbSamplerProvenance _decode_sampler_provenance(
        const MdbMaterial &p_mat,
        const MdbSampler &p_sampler,
        const Vector<MdbTextureRecord> &p_textures,
        const Vector<uint8_t> &p_rab_data,
        const EDF6RabCore::FileInfo &p_rab,
        HashMap<int, _CachedTexture> &r_cache) {
    MdbSamplerProvenance prov;
    prov.material_index = p_mat.index;
    prov.slot = p_sampler.slot_name;
    prov.texture_index = p_sampler.texture_index;
    const MdbTextureRecord *rec = _find_texture(p_textures, p_sampler.texture_index);
    if (rec) {
        prov.texture_name = rec->name;
        prov.texture_filename = rec->filename;
    }
    const _CachedTexture *cached = _decode_texture_by_index(p_sampler.texture_index, p_textures, p_rab_data, p_rab, r_cache);
    if (cached && cached->valid) {
        prov.decoded_ok = true;
        prov.rab_entry_name = cached->source;
        prov.width = cached->width;
        prov.height = cached->height;
        prov.decoded_bytes = cached->decoded_bytes;
        prov.decoded_sha256 = cached->decoded_sha256;
    } else if (cached) {
        prov.error = cached->error;
    }
    return prov;
}

// NB-6.8: one preview body for the legacy snd_Map_* families, written from the
// game's own Deferred G-buffer expressions (shader_gbuffer.json.gz in
// blender-mdb-addon 1.9.4, extracted from the fxc disassembly; facts only):
//   b      = albedo * mix(diffuse, change_color, mask.g if cm0)
//   dirt   = lerp(b, dirt.rgb, w), w = (1 - sat(sum(b) * dirt_adjust / 3)) * dirt.a
//   f      = sat(off + (1 - sat(N.V)^max(amount, .01)) * scale) * mask.r(reflect) * (1 - w)
//   albedo = b + f (1 - b); metallic = sqrt(f)
//   spec   = (1 - w) * mask.b * mask.a * specular_color
//   rough  = max(clamp((1 - spec * specular_pow / 150)^(3 + 2f), 0.1, 1), roughness)
//   normal = (2 R*A - 1, 2 G - 1) * normal_amount, scaled by param_occlusion.r
static const char *SHADER_LEGACY_MAP_NATIVE = R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_dirt_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_occ_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform bool u_use_normal = false;
uniform bool u_use_mask = false;
uniform bool u_mask_reflect = false;
uniform bool u_mask_cm0 = false;
uniform int u_dirt_uv = 0;
uniform float u_dirt_scale = 1.0;
uniform bool u_use_occ = false;
uniform bool u_use_falloff = true;
uniform int u_lod = 0;
uniform vec3 u_diffuse = vec3(1.0);
uniform vec3 u_change_color = vec3(1.0);
uniform float u_dirt_adjust = 0.8;
uniform vec3 u_falloff = vec3(1.0, 1.0, 0.0);
uniform vec3 u_specular_color = vec3(1.0);
uniform float u_specular_pow = 100.0;
uniform float u_roughness_floor = 0.0;
uniform vec2 u_normal_amount = vec2(1.0);
uniform float u_alpha_clip = 0.0;
varying vec2 v_uv3;
void vertex() {
    v_uv3 = CUSTOM0.xy;
    if (u_dirt_uv == 3) {
        v_uv3.y = -((MODEL_MATRIX * vec4(VERTEX, 1.0)).y + MODEL_MATRIX[3].x + MODEL_MATRIX[3].z) * u_dirt_scale;
    }
}
void fragment() {
    vec4 a = texture(u_albedo_tex, UV);
    if (a.a < u_alpha_clip) { discard; }
    vec4 m = u_use_mask ? texture(u_mask_tex, UV) : vec4(0.0);
    vec3 b = a.rgb * (u_mask_cm0 ? mix(u_diffuse, u_change_color, m.g) : u_diffuse);
    float w = 0.0;
    if (u_dirt_uv > 0) {
        vec4 d = texture(u_dirt_tex, u_dirt_uv == 1 ? UV2 : v_uv3);
        w = (1.0 - clamp((b.r + b.g + b.b) * u_dirt_adjust * 0.333333, 0.0, 1.0)) * d.a;
        b = b + w * (d.rgb - b);
    }
    vec3 n_view = NORMAL;
    if (u_use_normal) {
        vec4 nt = texture(u_normal_tex, UV);
        float rx = nt.r * nt.a * 2.0 - 1.0;
        float ry = nt.g * 2.0 - 1.0;
        float nz = sqrt(max(1.0 - rx * rx - ry * ry, 0.00001));
        vec3 nm = vec3(rx * u_normal_amount.x, ry * u_normal_amount.y, nz);
        n_view = normalize(TANGENT * nm.x + BINORMAL * nm.y + NORMAL * nm.z);
        NORMAL_MAP = normalize(nm) * 0.5 + 0.5;
    }
    float f = 0.0;
    if (u_use_falloff && u_mask_reflect) {
        float ndv = clamp(dot(n_view, normalize(-VERTEX)), 0.0, 1.0);
        f = clamp(u_falloff.z + (1.0 - pow(ndv, max(u_falloff.x, 0.01))) * u_falloff.y, 0.0, 1.0) * m.r * (1.0 - w);
    }
    if (u_lod == 1 && u_mask_reflect) { f = m.r; }
    ALBEDO = b + f * (1.0 - b);
    METALLIC = sqrt(f);
    float spec = (1.0 - w) * m.b * m.a;
    float t = spec * u_specular_pow * 0.006667;
    ROUGHNESS = u_lod == 2 ? 1.0 : max(clamp(pow(max(1.0 - t, 0.0), 3.0 + 2.0 * f), 0.1, 1.0), u_roughness_floor);
    SPECULAR = clamp(0.5 * sqrt(max(spec * dot(u_specular_color, vec3(0.333333)), 0.0)), 0.0, 1.0);
    if (u_use_occ) {
        AO = texture(u_occ_tex, UV2).r;
        AO_LIGHT_AFFECT = 1.0;
    }
}
)SHADER_CODE";

// One preview body for the native snd_BRDF_Map_* families, from the same G-buffer expressions:
//   b      = albedo * mix(diffuse, change_color, mask.b if cm0)
//   w      = sat((1 - sat(sum(b) * dirt_adjust / 3)) * dirt.a * dirt_amount)
//   albedo = lerp(b, dirt.rgb, w)
//   d      = sat(w * dirt_material_adjust)
//   metal  = mask.g * metallic * (1 - d^2); rough = lerp(mask.r (* mask.a if hr) * roughness, 1, d)
//   spec   = lerp(specular_color, albedo * specular_color, specular_diffuse_blend); F0 = spec * (0.04 + 0.96 metal)
//   normal = (2 R*A - 1, 2 G - 1) * normal_amount, scaled by param_occlusion.r
// dirt uses TEXCOORD1 (NoOcc*) or TEXCOORD2; DirtScroll replaces its V by -(world y + origin x + origin z) * dirt_scale.
// Parallax offsets are not modeled.
static const char *SHADER_BRDF_MAP_NATIVE = R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_dirt_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_occlusion_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform bool u_use_normal = false;
uniform bool u_use_packed = false;
uniform bool u_high_roughness = false;
uniform bool u_use_change_color = false;
uniform bool u_use_occlusion = false;
uniform int u_dirt_uv = 0;
uniform vec3 u_diffuse = vec3(0.5);
uniform vec3 u_change_color = vec3(1.0);
uniform vec3 u_specular_color = vec3(1.0);
uniform float u_specular_diffuse_blend = 0.5;
uniform float u_metallic = 1.0;
uniform float u_roughness = 1.0;
uniform vec2 u_normal_amount = vec2(1.0);
uniform float u_dirt_adjust = 0.8;
uniform float u_dirt_amount = 1.0;
uniform float u_dirt_material_adjust = 1.0;
uniform float u_dirt_scale = 1.0;
uniform float u_alpha_clip = -1.0;
varying vec2 v_uv3;
void vertex() {
    v_uv3 = CUSTOM0.xy;
    if (u_dirt_uv == 3) {
        v_uv3.y = -((MODEL_MATRIX * vec4(VERTEX, 1.0)).y + MODEL_MATRIX[3].x + MODEL_MATRIX[3].z) * u_dirt_scale;
    }
}
void fragment() {
    vec4 a = texture(u_albedo_tex, UV);
    if (a.a < u_alpha_clip) { discard; }
    vec4 m = u_use_packed ? texture(u_packed_tex, UV) : vec4(1.0, 0.0, 0.0, 1.0);
    vec3 b = a.rgb * (u_use_change_color ? mix(u_diffuse, u_change_color, m.b) : u_diffuse);
    float w = 0.0;
    if (u_dirt_uv > 0) {
        vec4 d = texture(u_dirt_tex, u_dirt_uv == 1 ? UV2 : v_uv3);
        w = clamp((1.0 - clamp((b.r + b.g + b.b) * u_dirt_adjust * 0.333333, 0.0, 1.0)) * d.a * u_dirt_amount, 0.0, 1.0);
        b = b + w * (d.rgb - b);
    }
    ALBEDO = b;
    float dm = clamp(w * u_dirt_material_adjust, 0.0, 1.0);
    METALLIC = clamp(m.g * u_metallic * (1.0 - dm * dm), 0.0, 1.0);
    float r = m.r * (u_high_roughness ? m.a : 1.0) * u_roughness;
    ROUGHNESS = clamp(r + dm * (1.0 - r), 0.04, 1.0);
    vec3 spec = mix(u_specular_color, b * u_specular_color, u_specular_diffuse_blend);
    SPECULAR = clamp(0.5 * sqrt(max(dot(spec, vec3(0.333333)), 0.0)), 0.0, 1.0);
    if (u_use_normal) {
        vec4 nt = texture(u_normal_tex, UV);
        float rx = nt.r * nt.a * 2.0 - 1.0;
        float ry = nt.g * 2.0 - 1.0;
        float nz = sqrt(max(1.0 - rx * rx - ry * ry, 0.00001));
        NORMAL_MAP = normalize(vec3(rx * u_normal_amount.x, ry * u_normal_amount.y, nz)) * 0.5 + 0.5;
    }
    if (u_use_occlusion) {
        AO = texture(u_occlusion_tex, UV2).r;
        AO_LIGHT_AFFECT = 1.0;
    }
}
)SHADER_CODE";

// Layout-checked preview dispatch aliases. Each native family below was compared
// against the retail NW_EUROPE01 MDB slot/parameter census (2026-11-28) and has the
// same sampler roles as the target family for everything the target preview binds;
// extra native slots/parameters stay explicitly omitted. Facts only (no third-party
// code); this is preview routing, not native shader parity.
static String _preview_dispatch_alias(const String &p_native, String &r_note) {
    struct Alias {
        const char *native;
        const char *target;
        const char *note;
    };
    static const Alias aliases[] = {
        { "snd_Map_Field_Parallax", "snd_Map_Field_Basic", "same albedo/normal/dirt/spec-hspec roles; parallax_amount/parallax_dent and the packed height channel are omitted" },
        { "snd_Map_Build_Basic_Parallax_NC", "snd_Map_Build_Basic_NC", "same albedo/normal/dirt/occlusion roles; parallax offsets and the packed height channel are omitted" },
        { "snd_Map_Build_DirtScroll", "snd_Map_Build_Basic", "same Build_Basic layout with change_color/cm0; dirt scrolling is omitted" },
        { "snd_Map_LOD", "snd_Map_LOD_CC", "LOD_CC layout without change_color (reflect/XXX/spec/hspec mask)" },
        { "snd_Map_LOD_NoEnv", "snd_Map_LOD_CC", "LOD_CC body without mask or environment reflection (param_XXX_XXX_spec_XXX is not bound)" },
        { "snd_BRDF_Map_LOD_CC", "snd_BRDF_Map_Build_Basic", "BRDF Build body with param_r_m_cm0_hr and change_color; no normal/occlusion/dirt slots exist in this LOD family" },
        { "snd_BRDF_Map_LOD", "snd_BRDF_Map_Build_Basic_NC", "BRDF Build body with param_r_m_xxx_hr; no normal/occlusion/dirt slots exist in this LOD family" },
        { "snd_BRDF_Map_Build_NoOcc", "snd_BRDF_Map_Build_Basic_NC", "BRDF Build body with param_r_m_xxx_hr, normal and dirt; this family has no occlusion slot" },
        { "snd_BRDF_Map_Common_LightOcc", "snd_BRDF_Map_Common_Light", "Common_Light layout plus param_occlusion, which is omitted" },
        { "snd_BRDF_Map_Simple_Clip", "snd_Map_Simple_Clip", "albedo-only cutout; native alpha_clip is absent, so the 0.5 default threshold is used" },
        { "snd_BRDF_Map_Common_Alpha", "snd_Map_Object_Glass", "translucent approximation; translucent_fall_off_*, packed RM and normal are omitted" },
    };
    for (const Alias &a : aliases) {
        if (p_native == a.native) {
            r_note = a.note;
            return String(a.target);
        }
    }
    r_note = String();
    return p_native;
}

static void _apply_materials(MdbBuildResult &r_out, const Vector<uint8_t> &p_rab_data, const EDF6RabCore::FileInfo &p_rab) {
    if (r_out.mesh.is_null()) {
        return;
    }
    Ref<Shader> linear_fallback_shader;
    HashMap<String, Ref<Shader>> shader_cache;
    HashMap<int, Ref<Material>> by_index;
    HashMap<int, bool> is_supported_by_index;
    HashMap<int, _CachedTexture> decoded_textures;
    HashMap<int, bool> tangent_complete;
    HashMap<int, bool> uv0_complete;
    HashMap<int, bool> uv1_complete;
    HashMap<int, bool> uv2_complete;
    for (int i = 0; i < r_out.surface_material_indices.size(); i++) {
        const int mat_idx = r_out.surface_material_indices[i];
        const bool has = i < r_out.surface_has_tangents.size() && r_out.surface_has_tangents[i] != 0;
        const bool has_uv0 = i < r_out.surface_has_uv0.size() && r_out.surface_has_uv0[i] != 0;
        if (!tangent_complete.has(mat_idx)) tangent_complete.insert(mat_idx, has);
        else if (!has) tangent_complete[mat_idx] = false;
        if (!uv0_complete.has(mat_idx)) uv0_complete.insert(mat_idx, has_uv0);
        else if (!has_uv0) uv0_complete[mat_idx] = false;
        const bool has_uv1 = i < r_out.surface_has_uv1.size() && r_out.surface_has_uv1[i] != 0;
        if (!uv1_complete.has(mat_idx)) uv1_complete.insert(mat_idx, has_uv1);
        else if (!has_uv1) uv1_complete[mat_idx] = false;
        const bool has_uv2 = i < r_out.surface_has_uv2.size() && r_out.surface_has_uv2[i] != 0;
        if (!uv2_complete.has(mat_idx)) uv2_complete.insert(mat_idx, has_uv2);
        else if (!has_uv2) uv2_complete[mat_idx] = false;
    }
    for (int mi = 0; mi < r_out.materials.size(); mi++) {
        const MdbMaterial &native_src = r_out.materials[mi];
        String alias_note;
        const String dispatch_name = _preview_dispatch_alias(native_src.shader_name, alias_note);
        const bool is_aliased = dispatch_name != native_src.shader_name;
        MdbMaterial aliased_src;
        if (is_aliased) {
            aliased_src = native_src;
            aliased_src.shader_name = dispatch_name;
            r_out.warnings.push_back("Native shader '" + native_src.shader_name + "' (material " + itos(native_src.index) + ") previewed through the '" + dispatch_name + "' body: " + alias_note + ". This is not pixel parity.");
        }
        const MdbMaterial &src = is_aliased ? aliased_src : native_src;

        // NB-6.8: legacy snd_Map_* families through the game's G-buffer expressions.
        {
            struct LegacyFamily { const char *name; int dirt_uv; bool occlusion; bool falloff; float alpha_clip; int lod; };
            static const LegacyFamily families[] = {
                { "snd_Map_Build_Basic", 2, true, true, 0.0f, 0 },
                { "snd_Map_Build_Basic_NC", 2, true, true, 0.0f, 0 },
                { "snd_Map_Build_NoOcc", 1, false, true, 0.0f, 0 },
                { "snd_Map_Object_NoAO_Dirt", 1, false, true, 0.0f, 0 },
                { "snd_Map_Field_Basic", 1, false, false, 0.0f, 0 },
                { "snd_Map_Object_NoAO", 0, false, true, 0.0f, 0 },
                { "snd_Map_Object_NoCCAO", 0, false, true, 0.0f, 0 },
                { "snd_Map_Build_Simple", 0, false, true, 0.0f, 0 },
                { "snd_Map_Tree", 0, false, true, 0.5f, 0 },
                { "snd_Map_Object", 0, true, true, 0.0f, 0 },
                { "snd_Map_Object_NoCC", 0, true, true, 0.0f, 0 },
                { "snd_Map_Build_DirtScroll", 3, true, true, 0.0f, 0 },
                { "snd_Map_Build_DirtScroll_NC", 3, true, true, 0.0f, 0 },
                { "snd_Map_Cave_NoOcc", 1, false, true, 0.0f, 0 },
                { "snd_Map_LOD", 0, false, false, 0.0f, 1 },
                { "snd_Map_LOD_CC", 0, false, false, 0.0f, 1 },
                { "snd_Map_LOD_NoEnv", 0, false, false, 0.0f, 2 },
                { "snd_Map_LOD_CC_NoEnv", 0, false, false, 0.0f, 2 },
            };
            const LegacyFamily *fam = nullptr;
            for (const LegacyFamily &f : families) {
                if (native_src.shader_name == f.name || src.shader_name == f.name) { fam = &f; if (native_src.shader_name == f.name) break; }
            }
            const _CachedTexture *albedo = fam ? _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures) : nullptr;
            const bool uv0_ok = uv0_complete.has(src.index) && uv0_complete[src.index];
            if (fam && albedo && albedo->valid && uv0_ok) {
                const bool uv1_ok = uv1_complete.has(src.index) && uv1_complete[src.index];
                const bool uv2_ok = uv2_complete.has(src.index) && uv2_complete[src.index];
                String mask_slot;
                for (int si = 0; si < src.samplers.size(); si++) {
                    const String slot = src.samplers[si].slot_name.to_lower();
                    if (slot.begins_with("param_") && slot.contains("spec")) { mask_slot = src.samplers[si].slot_name; break; }
                }
                const _CachedTexture *mask = mask_slot.is_empty() ? nullptr : _texture_for_sampler(src, r_out.textures, mask_slot, p_rab_data, p_rab, decoded_textures);
                const _CachedTexture *normal = _texture_for_sampler(src, r_out.textures, "normal", p_rab_data, p_rab, decoded_textures);
                const _CachedTexture *dirt = fam->dirt_uv > 0 ? _texture_for_sampler(src, r_out.textures, "dirt", p_rab_data, p_rab, decoded_textures) : nullptr;
                const _CachedTexture *occ = fam->occlusion ? _texture_for_sampler(src, r_out.textures, "param_occlusion", p_rab_data, p_rab, decoded_textures) : nullptr;
                const bool mask_ready = mask && mask->valid;
                const bool normal_ready = normal && normal->valid && (!tangent_complete.has(src.index) || tangent_complete[src.index]);
                const bool dirt_ready = dirt && dirt->valid && (fam->dirt_uv == 1 ? uv1_ok : uv2_ok);
                const bool occ_ready = occ && occ->valid && uv1_ok;
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(_get_or_compile_shader(String(SHADER_LEGACY_MAP_NATIVE), shader_cache));
                mat->set_name("EDF6 Legacy Map Native " + src.shader_name);
                const Ref<ImageTexture> blank = _solid_color_texture(0, 0, 0, 0);
                mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
                mat->set_shader_parameter(StringName("u_use_normal"), normal_ready);
                mat->set_shader_parameter(StringName("u_normal_tex"), normal_ready ? normal->texture : _solid_color_texture(128, 128, 255, 255));
                mat->set_shader_parameter(StringName("u_use_mask"), mask_ready);
                mat->set_shader_parameter(StringName("u_mask_tex"), mask_ready ? mask->texture : blank);
                mat->set_shader_parameter(StringName("u_mask_reflect"), mask_slot.to_lower().contains("reflect"));
                mat->set_shader_parameter(StringName("u_mask_cm0"), mask_slot.to_lower().contains("cm0"));
                mat->set_shader_parameter(StringName("u_dirt_uv"), dirt_ready ? fam->dirt_uv : 0);
                mat->set_shader_parameter(StringName("u_dirt_tex"), dirt_ready ? dirt->texture : blank);
                mat->set_shader_parameter(StringName("u_dirt_scale"), _param_scalar(src, "dirt_scale", 1.0f));
                mat->set_shader_parameter(StringName("u_lod"), fam->lod);
                mat->set_shader_parameter(StringName("u_use_occ"), occ_ready);
                mat->set_shader_parameter(StringName("u_occ_tex"), occ_ready ? occ->texture : blank);
                mat->set_shader_parameter(StringName("u_use_falloff"), fam->falloff);
                // Shader-table defaults where a material omits a parameter.
                const Color diffuse = _param_color(src, "diffuse", Color(1, 1, 1, 1));
                mat->set_shader_parameter(StringName("u_diffuse"), Vector3(diffuse.r, diffuse.g, diffuse.b));
                const Color cc = _find_param(src, "change_color") ? _param_color(src, "change_color", Color(1, 1, 1, 1)) : diffuse;
                mat->set_shader_parameter(StringName("u_change_color"), Vector3(cc.r, cc.g, cc.b));
                mat->set_shader_parameter(StringName("u_dirt_adjust"), _param_scalar(src, "dirt_adjust", 0.8f));
                mat->set_shader_parameter(StringName("u_falloff"), Vector3(_param_scalar(src, "fall_off_amount", 1.0f), _param_scalar(src, "fall_off_scale", 1.0f), _param_scalar(src, "fall_off_offset", 0.0f)));
                const Color sc = _param_color(src, "specular_color", Color(1, 1, 1, 1));
                mat->set_shader_parameter(StringName("u_specular_color"), Vector3(sc.r, sc.g, sc.b));
                mat->set_shader_parameter(StringName("u_specular_pow"), _param_scalar(src, "specular_pow", 100.0f));
                mat->set_shader_parameter(StringName("u_roughness_floor"), CLAMP(_param_scalar(src, "roughness", 0.0f), 0.0f, 1.0f));
                const MdbParameter *na = _find_param(src, "normal_amount");
                const float nax = na && Math::is_finite(na->values[0]) ? na->values[0] : 1.0f;
                const float nay = na && na->comp_count >= 2 && Math::is_finite(na->values[1]) ? na->values[1] : nax;
                mat->set_shader_parameter(StringName("u_normal_amount"), Vector2(nax, nay));
                mat->set_shader_parameter(StringName("u_alpha_clip"), fam->alpha_clip);
                for (int si = 0; si < src.samplers.size(); si++) {
                    r_out.sampler_provenance.push_back(_decode_sampler_provenance(src, src.samplers[si], r_out.textures, p_rab_data, p_rab, decoded_textures));
                }
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) +
                        ") preview follows the game's Deferred G-buffer expressions (albedo/dirt/fall-off lift, metallic sqrt(f), spec*hspec gloss, R*A normal" +
                        (occ_ready ? String(", occlusion") : String()) + "); lighting is Godot Lambert/GGX. This is not pixel parity.");
                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // Native snd_BRDF_Map_* families through the game's G-buffer expressions.
        {
            struct BrdfFamily { const char *name; int dirt_uv; bool clip; };
            static const BrdfFamily families[] = {
                { "snd_BRDF_Map_Build_Basic", 2, false },
                { "snd_BRDF_Map_Build_Basic_NC", 2, false },
                { "snd_BRDF_Map_Build_Para_NC", 2, false },
                { "snd_BRDF_Map_Build_DirtScroll", 3, false },
                { "snd_BRDF_Map_Build_DirtScroll_NC", 3, false },
                { "snd_BRDF_Map_Build_NoOcc", 1, false },
                { "snd_BRDF_Map_Build_NoOccNcPara", 1, false },
                { "snd_BRDF_Map_Common", 0, false },
                { "snd_BRDF_Map_Common_Occ", 0, false },
                { "snd_BRDF_Map_Common_Clip", 0, true },
                { "snd_BRDF_Map_Common_ClipOcc", 0, true },
                { "snd_BRDF_Map_Object", 0, false },
                { "snd_BRDF_Map_Object_AO", 0, false },
                { "snd_BRDF_Map_Object_Clip", 0, true },
                { "snd_BRDF_Map_LOD", 0, false },
                { "snd_BRDF_Map_LOD_CC", 0, false },
            };
            const BrdfFamily *fam = nullptr;
            for (const BrdfFamily &f : families) {
                if (native_src.shader_name.nocasecmp_to(f.name) == 0) { fam = &f; break; }
            }
            const bool uv0_ok = uv0_complete.has(src.index) && uv0_complete[src.index];
            const _CachedTexture *albedo = fam ? _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures) : nullptr;
            if (fam && albedo && albedo->valid && uv0_ok) {
                const bool uv1_ok = uv1_complete.has(src.index) && uv1_complete[src.index];
                const bool uv2_ok = uv2_complete.has(src.index) && uv2_complete[src.index];
                String packed_slot;
                for (int si = 0; si < src.samplers.size(); si++) {
                    if (src.samplers[si].slot_name.to_lower().begins_with("param_r_m_")) { packed_slot = src.samplers[si].slot_name; break; }
                }
                const _CachedTexture *packed = packed_slot.is_empty() ? nullptr : _texture_for_sampler(src, r_out.textures, packed_slot, p_rab_data, p_rab, decoded_textures);
                const _CachedTexture *normal = _texture_for_sampler(src, r_out.textures, "normal", p_rab_data, p_rab, decoded_textures);
                const _CachedTexture *dirt = fam->dirt_uv > 0 ? _texture_for_sampler(src, r_out.textures, "dirt", p_rab_data, p_rab, decoded_textures) : nullptr;
                const _CachedTexture *occ = _texture_for_sampler(src, r_out.textures, "param_occlusion", p_rab_data, p_rab, decoded_textures);
                const bool packed_ready = packed && packed->valid;
                const bool normal_ready = normal && normal->valid && tangent_complete.has(src.index) && tangent_complete[src.index];
                const bool dirt_ready = dirt && dirt->valid && (fam->dirt_uv == 1 ? uv1_ok : uv2_ok);
                const bool occ_ready = occ && occ->valid && uv1_ok;
                const bool cm0 = packed_slot.to_lower().contains("cm0") && _find_param(src, "change_color");
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(_get_or_compile_shader(String(SHADER_BRDF_MAP_NATIVE), shader_cache));
                mat->set_name("EDF6 BRDF Map Native " + native_src.shader_name);
                const Ref<ImageTexture> blank = _solid_color_texture(0, 0, 0, 0);
                mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
                mat->set_shader_parameter(StringName("u_use_normal"), normal_ready);
                mat->set_shader_parameter(StringName("u_normal_tex"), normal_ready ? normal->texture : _solid_color_texture(128, 128, 255, 255));
                mat->set_shader_parameter(StringName("u_use_packed"), packed_ready);
                mat->set_shader_parameter(StringName("u_packed_tex"), packed_ready ? packed->texture : _solid_color_texture(255, 0, 0, 255));
                mat->set_shader_parameter(StringName("u_high_roughness"), packed_slot.to_lower().ends_with("_hr"));
                mat->set_shader_parameter(StringName("u_use_change_color"), cm0 && packed_ready);
                mat->set_shader_parameter(StringName("u_use_occlusion"), occ_ready);
                mat->set_shader_parameter(StringName("u_occlusion_tex"), occ_ready ? occ->texture : blank);
                mat->set_shader_parameter(StringName("u_dirt_uv"), dirt_ready ? fam->dirt_uv : 0);
                mat->set_shader_parameter(StringName("u_dirt_tex"), dirt_ready ? dirt->texture : blank);
                const auto rgb = [&](const char *p_name, float p_default) {
                    const Color c = _param_color(src, p_name, Color(p_default, p_default, p_default, 1));
                    return Vector3(c.r, c.g, c.b);
                };
                mat->set_shader_parameter(StringName("u_diffuse"), rgb("diffuse", 0.5f));
                mat->set_shader_parameter(StringName("u_change_color"), rgb("change_color", 1.0f));
                mat->set_shader_parameter(StringName("u_specular_color"), rgb("specular_color", 1.0f));
                mat->set_shader_parameter(StringName("u_specular_diffuse_blend"), _param_scalar(src, "specular_diffuse_blend", 0.5f));
                mat->set_shader_parameter(StringName("u_metallic"), _param_scalar(src, "metallic", 1.0f));
                mat->set_shader_parameter(StringName("u_roughness"), _param_scalar(src, "roughness", 1.0f));
                const MdbParameter *na = _find_param(src, "normal_amount");
                const float nax = na && Math::is_finite(na->values[0]) ? na->values[0] : 1.0f;
                const float nay = na && na->comp_count >= 2 && Math::is_finite(na->values[1]) ? na->values[1] : nax;
                mat->set_shader_parameter(StringName("u_normal_amount"), Vector2(nax, nay));
                mat->set_shader_parameter(StringName("u_dirt_adjust"), _param_scalar(src, "dirt_adjust", 0.8f));
                mat->set_shader_parameter(StringName("u_dirt_amount"), _param_scalar(src, "dirt_amount", 1.0f));
                mat->set_shader_parameter(StringName("u_dirt_material_adjust"), _param_scalar(src, "dirt_material_adjust", 1.0f));
                mat->set_shader_parameter(StringName("u_dirt_scale"), _param_scalar(src, "dirt_scale", 1.0f));
                mat->set_shader_parameter(StringName("u_alpha_clip"), fam->clip ? _param_scalar(src, "alpha_clip", 0.0f) : -1.0f);
                for (int si = 0; si < src.samplers.size(); si++) {
                    MdbSamplerProvenance prov = _decode_sampler_provenance(src, src.samplers[si], r_out.textures, p_rab_data, p_rab, decoded_textures);
                    const String slot = src.samplers[si].slot_name;
                    const char *bound = slot == "albedo" ? "u_albedo_tex" :
                            (slot == packed_slot && packed_ready) ? "u_packed_tex" :
                            (slot == "normal" && normal_ready) ? "u_normal_tex" :
                            (slot == "param_occlusion" && occ_ready) ? "u_occlusion_tex" :
                            (slot == "dirt" && dirt_ready) ? "u_dirt_tex" : nullptr;
                    prov.status = bound ? "decoded" : (prov.decoded_ok ? "omitted_by_shader" : "decode_failed");
                    prov.uniform_name = bound ? bound : "";
                    r_out.sampler_provenance.push_back(prov);
                }
                r_out.warnings.push_back("Native shader '" + native_src.shader_name + "' (material " + itos(src.index) +
                        ") preview follows the game's Deferred G-buffer expressions (tint, dirt, packed roughness/metallic, R*A normal" +
                        (occ_ready ? String(", occlusion") : String()) + "); parallax offsets are omitted and lighting is Godot Lambert/GGX. This is not pixel parity.");
                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // 1. Signboard Limited Preview
        if (src.shader_name == "snd_BRDF_Map_Signboard_Pattern") {
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            if (!albedo || !albedo->valid) {
                // Missing/failed required albedo -> honest fallback/warning, not a textured ShaderMaterial!
                r_out.warnings.push_back("Native shader 'snd_BRDF_Map_Signboard_Pattern' (material " + itos(src.index) + ") required albedo texture missing or failed to decode; using fallback display.");

                Ref<StandardMaterial3D> mat;
                mat.instantiate();
                mat->set("cull_mode", (int)BaseMaterial3D::CULL_DISABLED);
                mat->set("albedo_color", _param_color(src, "diffuse", Color(1, 1, 1, 1)));
                mat->set("roughness", CLAMP(_param_scalar(src, "roughness", 0.82f), 0.0f, 1.0f));
                mat->set("metallic", CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov;
                    prov.material_index = src.index;
                    prov.slot = s.slot_name;
                    prov.texture_index = s.texture_index;
                    const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                    if (rec) {
                        prov.texture_name = rec->name;
                        prov.texture_filename = rec->filename;
                    }
                    prov.status = "decode_failed";
                    prov.uniform_name = "";
                    r_out.sampler_provenance.push_back(prov);
                }

                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, false);
                continue;
            }

            // Required albedo decoded successfully: instantiate limited preview ShaderMaterial
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            Ref<Shader> shader;
            shader.instantiate();
            shader->set_code(shader_source);

            Ref<ShaderMaterial> mat;
            mat.instantiate();
            mat->set_shader(shader);
            mat->set_name("EDF6 Preview " + src.shader_name);

            // Bind real shader uniforms declared by edf6_signboard_preview.gdshader
            mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
            mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));

            const MdbParameter *p_split = _find_param(src, "image_split");
            const int64_t frame_count = (p_split && p_split->comp_count > 0 && p_split->type == 4) ? (int64_t)p_split->raw_words[0] : 4;
            mat->set_shader_parameter(StringName("u_frame_count"), (int)MAX(1, frame_count));

            mat->set_shader_parameter(StringName("u_frames_per_second"), _param_scalar(src, "animation_speed", 2.0f));
            mat->set_shader_parameter(StringName("u_emission_power"), 1.7f);

            // Record provenance and explicit omission diagnostics for unused native samplers
            for (int si = 0; si < src.samplers.size(); si++) {
                const MdbSampler &s = src.samplers[si];
                MdbSamplerProvenance prov;
                prov.material_index = src.index;
                prov.slot = s.slot_name;
                prov.texture_index = s.texture_index;
                const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                if (rec) {
                    prov.texture_name = rec->name;
                    prov.texture_filename = rec->filename;
                }
                const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                if (cached && cached->valid) {
                    prov.decoded_ok = true;
                    prov.rab_entry_name = cached->source;
                    prov.width = cached->width;
                    prov.height = cached->height;
                    prov.decoded_bytes = cached->decoded_bytes;
                    prov.decoded_sha256 = cached->decoded_sha256;
                } else if (cached) {
                    prov.error = cached->error;
                }

                if (s.slot_name == "albedo") {
                    prov.status = "decoded";
                    prov.uniform_name = "u_albedo_tex";
                } else {
                    prov.status = "omitted_by_shader";
                    prov.uniform_name = "";
                    r_out.warnings.push_back("Native shader 'snd_BRDF_Map_Signboard_Pattern' (material " + itos(src.index) + ") limited preview omits native sampler slot '" + s.slot_name + "' (" + prov.texture_filename + ")");
                }
                r_out.sampler_provenance.push_back(prov);
            }

            r_out.warnings.push_back("Native shader 'snd_BRDF_Map_Signboard_Pattern' (material " + itos(src.index) + ") limited preview omits native parameters (scroll/switch/specular not in signboard preview shader)");

            by_index.insert(src.index, mat);
            is_supported_by_index.insert(src.index, true);
            continue;
        }

        // Exact native Clip families: the sampled MDBs store diffuse.a == 0 and
        // a separate scalar alpha_clip. Use albedo alpha directly and RGB tint
        // only; do not multiply the albedo alpha by diffuse.a.
        if (src.shader_name == "snd_Map_Object_NoAO_Clip" ||
            src.shader_name == "snd_Map_Simple_Clip" ||
            src.shader_name == "snd_Map_Build_Simple_Clip") {
            const MdbParameter *clip_parameter = _find_param(src, "alpha_clip");
            const bool clip_default_alias = native_src.shader_name == "snd_BRDF_Map_Simple_Clip" && !clip_parameter;
            const bool typed_clip = clip_default_alias || (clip_parameter && clip_parameter->type == 0 &&
                    clip_parameter->comp_count == 1 && Math::is_finite(clip_parameter->values[0]));
            const float clip_threshold = (typed_clip && !clip_default_alias) ? CLAMP(clip_parameter->values[0], 0.0f, 1.0f) : 0.5f;
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            if (!albedo || !albedo->valid || !typed_clip || shader_source.is_empty()) {
                String reason;
                if (!albedo || !albedo->valid) {
                    reason = "required albedo missing or failed to decode";
                } else if (!typed_clip) {
                    reason = "required alpha_clip is not a finite scalar parameter";
                } else {
                    reason = "packaged cutout shader is missing";
                }
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") limited cutout preview unavailable (" + reason + "); using safe fallback display.");

                Ref<StandardMaterial3D> mat;
                mat.instantiate();
                mat->set("cull_mode", (int)BaseMaterial3D::CULL_DISABLED);
                Color diffuse = _param_color(src, "diffuse", Color(1, 1, 1, 1));
                diffuse.a = 1.0f;
                mat->set("albedo_color", diffuse);
                if (albedo && albedo->valid) {
                    mat->set("albedo_texture", albedo->texture);
                }
                if (typed_clip) {
                    mat->set("transparency", (int)BaseMaterial3D::TRANSPARENCY_ALPHA_SCISSOR);
                    mat->set("alpha_scissor_threshold", clip_threshold);
                }

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov;
                    prov.material_index = src.index;
                    prov.slot = s.slot_name;
                    prov.texture_index = s.texture_index;
                    const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                    if (rec) {
                        prov.texture_name = rec->name;
                        prov.texture_filename = rec->filename;
                    }
                    const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (cached && cached->valid) {
                        prov.decoded_ok = true;
                        prov.rab_entry_name = cached->source;
                        prov.width = cached->width;
                        prov.height = cached->height;
                        prov.decoded_bytes = cached->decoded_bytes;
                        prov.decoded_sha256 = cached->decoded_sha256;
                    } else if (cached) {
                        prov.error = cached->error;
                    }
                    if (s.slot_name == "albedo" && albedo && albedo->valid) {
                        prov.status = "decoded";
                        prov.uniform_name = "albedo_texture";
                    } else if (s.slot_name == "albedo") {
                        prov.status = "decode_failed";
                        prov.uniform_name = "";
                    } else {
                        prov.status = "omitted_by_shader";
                        prov.uniform_name = "";
                    }
                    r_out.sampler_provenance.push_back(prov);
                }
                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, false);
                continue;
            }

            Ref<Shader> shader;
            shader.instantiate();
            shader->set_code(shader_source);
            Ref<ShaderMaterial> mat;
            mat.instantiate();
            mat->set_shader(shader);
            mat->set_name("EDF6 Native Alpha Cutout Limited Preview " + src.shader_name);
            mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
            mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));
            mat->set_shader_parameter(StringName("u_alpha_clip"), clip_threshold);

            for (int si = 0; si < src.samplers.size(); si++) {
                const MdbSampler &s = src.samplers[si];
                MdbSamplerProvenance prov;
                prov.material_index = src.index;
                prov.slot = s.slot_name;
                prov.texture_index = s.texture_index;
                const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                if (rec) {
                    prov.texture_name = rec->name;
                    prov.texture_filename = rec->filename;
                }
                const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                if (cached && cached->valid) {
                    prov.decoded_ok = true;
                    prov.rab_entry_name = cached->source;
                    prov.width = cached->width;
                    prov.height = cached->height;
                    prov.decoded_bytes = cached->decoded_bytes;
                    prov.decoded_sha256 = cached->decoded_sha256;
                } else if (cached) {
                    prov.error = cached->error;
                }
                if (s.slot_name == "albedo") {
                    prov.status = "decoded";
                    prov.uniform_name = "u_albedo_tex";
                } else {
                    prov.status = "omitted_by_shader";
                    prov.uniform_name = "";
                    r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") limited cutout preview omits native sampler slot '" + s.slot_name + "' (" + prov.texture_filename + ")");
                }
                r_out.sampler_provenance.push_back(prov);
            }

            if (src.shader_name == "snd_Map_Object_NoAO_Clip") {
                r_out.warnings.push_back("Native shader 'snd_Map_Object_NoAO_Clip' (material " + itos(src.index) + ") limited cutout preview uses albedo alpha, typed alpha_clip, and diffuse RGB; diffuse alpha is ignored. Normal/normal_amount, change_color, cm0/specular packed channels, metallic/roughness, and native specular/falloff/light_smooth controls are omitted.");
            } else {
                r_out.warnings.push_back("Native shader 'snd_Map_Simple_Clip' (material " + itos(src.index) + ") limited cutout preview uses albedo alpha, typed alpha_clip, and diffuse RGB; diffuse alpha is ignored. Native specular_color/specular_pow/light_smooth semantics are omitted.");
            }

            by_index.insert(src.index, mat);
            is_supported_by_index.insert(src.index, true);
            continue;
        }

        // 2. Actual IG_DESERT508 building families: exact-name limited preview.
        // The native contracts establish albedo, diffuse, metallic, and roughness;
        // they do not establish the normal packing, dirt UV/channel semantics,
        // packed reflect/specular channels, occlusion interpretation, or change-color
        // operation. Keep those inputs visible as explicit omissions.
        if (src.shader_name == "snd_Map_Build_NoOcc" ||
            src.shader_name == "snd_Map_Build_Basic_NC" ||
            src.shader_name == "snd_Map_Build_Basic") {
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            if (!albedo || !albedo->valid || shader_source.is_empty()) {
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") limited preview requires a decoded albedo and packaged shader; using fallback display.");

                Ref<StandardMaterial3D> mat;
                mat.instantiate();
                mat->set("cull_mode", (int)BaseMaterial3D::CULL_DISABLED);
                if (albedo && albedo->valid) {
                    mat->set("albedo_texture", albedo->texture);
                }
                mat->set("albedo_color", _param_color(src, "diffuse", Color(1, 1, 1, 1)));
                mat->set("roughness", _legacy_roughness_from_mdb(src, 0.8f));
                mat->set("metallic", CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov;
                    prov.material_index = src.index;
                    prov.slot = s.slot_name;
                    prov.texture_index = s.texture_index;
                    const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                    if (rec) {
                        prov.texture_name = rec->name;
                        prov.texture_filename = rec->filename;
                    }
                    const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (cached && cached->valid) {
                        prov.decoded_ok = true;
                        prov.rab_entry_name = cached->source;
                        prov.width = cached->width;
                        prov.height = cached->height;
                        prov.decoded_bytes = cached->decoded_bytes;
                        prov.decoded_sha256 = cached->decoded_sha256;
                    } else if (cached) {
                        prov.error = cached->error;
                    }
                    if (s.slot_name == "albedo" && albedo && albedo->valid) {
                        prov.status = "decoded";
                        prov.uniform_name = "albedo_texture";
                    } else if (s.slot_name != "albedo") {
                        prov.status = "omitted_by_shader";
                        prov.uniform_name = "";
                    } else {
                        prov.status = "decode_failed";
                        prov.uniform_name = "";
                    }
                    r_out.sampler_provenance.push_back(prov);
                }

                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, false);
                continue;
            }

            Ref<Shader> shader;
            shader.instantiate();
            shader->set_code(shader_source);

            Ref<ShaderMaterial> mat;
            mat.instantiate();
            mat->set_shader(shader);
            mat->set_name("EDF6 Limited Building Preview " + src.shader_name);
            mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
            mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));
            mat->set_shader_parameter(StringName("u_metallic"), CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
            // Raw MDB roughness is kept verbatim (typed contract); the shader remaps the
            // legacy Blinn-Phong gloss encoding (roughness ~0 + specular_pow) so facades
            // and roofs no longer render as 0.04 PBR mirrors.
            mat->set_shader_parameter(StringName("u_roughness"), CLAMP(_param_scalar(src, "roughness", 0.8f), 0.0f, 1.0f));
            mat->set_shader_parameter(StringName("u_specular_pow"), CLAMP(_param_scalar(src, "specular_pow", 0.0f), 0.0f, 256.0f));
            {
                // Legacy gloss mask param_reflect_*_spec_hspec (native deferred graph).
                String mask_slot;
                for (int si = 0; si < src.samplers.size(); si++) {
                    const String slot = src.samplers[si].slot_name.to_lower();
                    if (slot.begins_with("param_reflect") && slot.contains("spec")) { mask_slot = src.samplers[si].slot_name; break; }
                }
                const _CachedTexture *mask = mask_slot.is_empty() ? nullptr : _texture_for_sampler(src, r_out.textures, mask_slot, p_rab_data, p_rab, decoded_textures);
                const bool mask_ready = mask && mask->valid;
                mat->set_shader_parameter(StringName("u_use_mask"), mask_ready);
                mat->set_shader_parameter(StringName("u_mask_tex"), mask_ready ? mask->texture : _solid_color_texture(0, 0, 0, 0));
            }

            for (int si = 0; si < src.samplers.size(); si++) {
                const MdbSampler &s = src.samplers[si];
                MdbSamplerProvenance prov;
                prov.material_index = src.index;
                prov.slot = s.slot_name;
                prov.texture_index = s.texture_index;
                const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                if (rec) {
                    prov.texture_name = rec->name;
                    prov.texture_filename = rec->filename;
                }
                const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                if (cached && cached->valid) {
                    prov.decoded_ok = true;
                    prov.rab_entry_name = cached->source;
                    prov.width = cached->width;
                    prov.height = cached->height;
                    prov.decoded_bytes = cached->decoded_bytes;
                    prov.decoded_sha256 = cached->decoded_sha256;
                } else if (cached) {
                    prov.error = cached->error;
                }

                if (s.slot_name == "albedo") {
                    prov.status = "decoded";
                    prov.uniform_name = "u_albedo_tex";
                } else {
                    prov.status = "omitted_by_shader";
                    prov.uniform_name = "";
                    r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") limited preview omits native sampler slot '" + s.slot_name + "' (" + prov.texture_filename + ")");
                }
                r_out.sampler_provenance.push_back(prov);
            }

            if (src.shader_name == "snd_Map_Build_Basic") {
                r_out.warnings.push_back("Native shader 'snd_Map_Build_Basic' (material " + itos(src.index) + ") limited preview uses only albedo/diffuse/metallic/roughness; omits change_color, normal packing, dirt behavior, cm0/specular packed channels, and occlusion.");
            } else if (src.shader_name == "snd_Map_Build_Basic_NC") {
                r_out.warnings.push_back("Native shader 'snd_Map_Build_Basic_NC' (material " + itos(src.index) + ") limited preview uses only albedo/diffuse/metallic/roughness; omits normal packing, dirt behavior, XXX/specular packed channels, and occlusion.");
            } else {
                r_out.warnings.push_back("Native shader 'snd_Map_Build_NoOcc' (material " + itos(src.index) + ") limited preview uses only albedo/diffuse/metallic/roughness; omits normal packing, dirt behavior, XXX/specular packed channels, and native falloff/specular controls.");
            }
            r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") limited preview uses Godot sampler defaults; native sampler filter/address-state semantics are not decoded.");

            by_index.insert(src.index, mat);
            is_supported_by_index.insert(src.index, true);
            continue;
        }

        // K5: Grounded, preview-only coverage for two previously unsupported families.
        // These paths never claim parity with the native EDF6 deferred renderer.
        if (src.shader_name == "snd_Map_Object_NoAO_Dirt" || src.shader_name == "snd_Map_Tree") {
            const bool is_dirt = src.shader_name == "snd_Map_Object_NoAO_Dirt";
            const bool uv0_ready = uv0_complete.has(src.index) && uv0_complete[src.index];
            const bool uv1_ready = uv1_complete.has(src.index) && uv1_complete[src.index];
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *dirt = is_dirt ? _texture_for_sampler(src, r_out.textures, "dirt", p_rab_data, p_rab, decoded_textures) : nullptr;
            const _CachedTexture *mask = is_dirt ? _texture_for_sampler(src, r_out.textures, "param_reflect_cm0_spec_hspec", p_rab_data, p_rab, decoded_textures) : nullptr;
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            const bool can_preview = uv0_ready && albedo && albedo->valid && !shader_source.is_empty() &&
                (!is_dirt || (uv1_ready && dirt && dirt->valid));
            if (can_preview) {
                Ref<Shader> shader;
                shader.instantiate();
                shader->set_code(shader_source);
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(shader);
                mat->set_name("EDF6 K5 Limited Preview " + src.shader_name);
                mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
                mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));
                mat->set_shader_parameter(StringName("u_metallic"), CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_roughness"), _legacy_roughness_from_mdb(src, is_dirt ? 0.8f : 0.9f));
                if (is_dirt) {
                    mat->set_shader_parameter(StringName("u_dirt_tex"), dirt->texture);
                    mat->set_shader_parameter(StringName("u_dirt_adjust"), CLAMP(_param_scalar(src, "dirt_adjust", 0.8f), 0.0f, 4.0f));
                    const MdbParameter *change_color = _find_param(src, "change_color");
                    const bool use_mask = mask && mask->valid && change_color && change_color->comp_count >= 3 &&
                        Math::is_finite(change_color->values[0]) && Math::is_finite(change_color->values[1]) && Math::is_finite(change_color->values[2]);
                    mat->set_shader_parameter(StringName("u_use_color_mask"), use_mask);
                    if (use_mask) {
                        mat->set_shader_parameter(StringName("u_color_mask_tex"), mask->texture);
                        mat->set_shader_parameter(StringName("u_change_color"), _vec4(_param_color(src, "change_color", Color(1, 1, 1, 1))));
                    }
                } else {
                    // Fixed editor preview threshold, not a native-material alpha_clip import.
                    mat->set_shader_parameter(StringName("u_alpha_clip"), 0.5f);
                }
                by_index.insert(src.index, mat);
            } else {
                Ref<StandardMaterial3D> fallback;
                fallback.instantiate();
                fallback->set("cull_mode", (int)BaseMaterial3D::CULL_DISABLED);
                fallback->set("albedo_color", _param_color(src, "diffuse", Color(1, 1, 1, 1)));
                if (albedo && albedo->valid) fallback->set("albedo_texture", albedo->texture);
                fallback->set("metallic", CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
                fallback->set("roughness", CLAMP(_param_scalar(src, "roughness", 0.9f), 0.0f, 1.0f));
                if (!is_dirt && albedo && albedo->valid) {
                    fallback->set("transparency", (int)BaseMaterial3D::TRANSPARENCY_ALPHA_SCISSOR);
                    fallback->set("alpha_scissor_threshold", 0.5f);
                }
                by_index.insert(src.index, fallback);
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") K5 limited preview unavailable (missing/invalid albedo, UV0, dirt/UV2 or packaged shader); safe fallback in use.");
            }
            // Report only the sampler slots actually bound by the limited preview.
            for (int si = 0; si < src.samplers.size(); si++) {
                const MdbSampler &sampler = src.samplers[si];
                MdbSamplerProvenance prov;
                prov.material_index = src.index;
                prov.slot = sampler.slot_name;
                prov.texture_index = sampler.texture_index;
                const MdbTextureRecord *rec = _find_texture(r_out.textures, sampler.texture_index);
                if (rec) { prov.texture_name = rec->name; prov.texture_filename = rec->filename; }
                const _CachedTexture *cached = _decode_texture_by_index(sampler.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                if (cached && cached->valid) {
                    prov.decoded_ok = true;
                    prov.rab_entry_name = cached->source;
                    prov.width = cached->width;
                    prov.height = cached->height;
                    prov.decoded_bytes = cached->decoded_bytes;
                    prov.decoded_sha256 = cached->decoded_sha256;
                } else if (cached) { prov.error = cached->error; }
                const bool bound_albedo = can_preview && sampler.slot_name == "albedo";
                const bool bound_dirt = can_preview && is_dirt && sampler.slot_name == "dirt";
                const MdbParameter *cc = is_dirt ? _find_param(src, "change_color") : nullptr;
                const bool cc_valid = cc && cc->comp_count >= 3 && Math::is_finite(cc->values[0]) &&
                    Math::is_finite(cc->values[1]) && Math::is_finite(cc->values[2]);
                const bool bound_mask = can_preview && is_dirt && mask && mask->valid && cc_valid &&
                    sampler.slot_name == "param_reflect_cm0_spec_hspec";
                if (bound_albedo || bound_dirt || bound_mask) {
                    prov.status = "decoded";
                    prov.uniform_name = bound_albedo ? "u_albedo_tex" : (bound_dirt ? "u_dirt_tex" : "u_color_mask_tex");
                } else if (!can_preview && sampler.slot_name == "albedo" && albedo && albedo->valid) {
                    // Fallback StandardMaterial3D still binds this decoded texture.
                    prov.status = "decoded";
                    prov.uniform_name = "albedo_texture";
                } else if (!cached || !cached->valid) {
                    prov.status = "decode_failed";
                    prov.uniform_name = "";
                } else {
                    prov.status = "omitted_by_shader";
                    prov.uniform_name = "";
                }
                r_out.sampler_provenance.push_back(prov);
            }
            r_out.warnings.push_back(is_dirt ?
                "Native NoAO_Dirt K5 preview: original UV0/UV2 and decoded dirt-alpha blend; native normal/falloff/specular/packed reflection and exact G-buffer parity NOT implemented." :
                "Native snd_Map_Tree K5 preview: MDB leaves rendered using alpha scissor (0.5) and double-sided albedo; not .trb vegetation spawning, LOD, wind or exact shading.");
            is_supported_by_index.insert(src.index, can_preview);
            continue;
        }

        // 3. Supported Legacy Static Families
        if (src.shader_name == "snd_Map_Build_Simple" ||
            src.shader_name == "snd_Map_Build_Simple_Alpha" ||
            src.shader_name == "snd_Map_Field_Basic" ||
            src.shader_name == "snd_Map_Object_NoAO" ||
            src.shader_name == "snd_Map_Object_NoAO_Light" ||
            src.shader_name == "snd_Map_Object_NoCCAO") {

            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            if (!albedo || !albedo->valid) {
                // Missing/failed required albedo -> honest fallback/warning, not a textured ShaderMaterial!
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") required albedo texture missing or failed to decode; using fallback display.");

                Ref<StandardMaterial3D> mat;
                mat.instantiate();
                mat->set("cull_mode", (int)BaseMaterial3D::CULL_DISABLED);
                mat->set("albedo_color", _param_color(src, "diffuse", Color(1, 1, 1, 1)));
                mat->set("roughness", CLAMP(_param_scalar(src, "roughness", 0.82f), 0.0f, 1.0f));
                mat->set("metallic", CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov;
                    prov.material_index = src.index;
                    prov.slot = s.slot_name;
                    prov.texture_index = s.texture_index;
                    const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                    if (rec) {
                        prov.texture_name = rec->name;
                        prov.texture_filename = rec->filename;
                    }
                    prov.status = "decode_failed";
                    prov.uniform_name = "";
                    r_out.sampler_provenance.push_back(prov);
                }

                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, false);
                continue;
            }

            // Required albedo decoded successfully: instantiate limited preview ShaderMaterial
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            Ref<Shader> shader;
            shader.instantiate();
            shader->set_code(shader_source);

            Ref<ShaderMaterial> mat;
            mat.instantiate();
            mat->set_shader(shader);
            mat->set_name("EDF6 Preview " + src.shader_name);

            // Bind real shader uniforms declared by legacy preview shaders
            mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
            mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));

            // Native normal packing and UV set mapping are not validated for legacy families.
            // Default u_use_normal to false to preserve honest vertex normal shading.
            mat->set_shader_parameter(StringName("u_use_normal"), false);

            if (src.shader_name == "snd_Map_Build_Simple" || src.shader_name == "snd_Map_Build_Simple_Alpha") {
                mat->set_shader_parameter(StringName("u_metallic"), CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_roughness"), _legacy_roughness_from_mdb(src, 1.0f));
            } else if (src.shader_name == "snd_Map_Object_NoAO" || src.shader_name == "snd_Map_Object_NoAO_Light") {
                mat->set_shader_parameter(StringName("u_metallic"), CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_roughness"), _legacy_roughness_from_mdb(src, 0.8f));
                if (src.shader_name == "snd_Map_Object_NoAO_Light") {
                    mat->set_shader_parameter(StringName("u_light_color"), _vec4(_param_color(src, "light_color", Color(0, 0, 0, 0))));
                    mat->set_shader_parameter(StringName("u_use_emission"), false);
                }
            }

            // Record provenance and explicit omission diagnostics for unused native samplers
            for (int si = 0; si < src.samplers.size(); si++) {
                const MdbSampler &s = src.samplers[si];
                MdbSamplerProvenance prov;
                prov.material_index = src.index;
                prov.slot = s.slot_name;
                prov.texture_index = s.texture_index;
                const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                if (rec) {
                    prov.texture_name = rec->name;
                    prov.texture_filename = rec->filename;
                }
                const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                if (cached && cached->valid) {
                    prov.decoded_ok = true;
                    prov.rab_entry_name = cached->source;
                    prov.width = cached->width;
                    prov.height = cached->height;
                    prov.decoded_bytes = cached->decoded_bytes;
                    prov.decoded_sha256 = cached->decoded_sha256;
                } else if (cached) {
                    prov.error = cached->error;
                }

                if (s.slot_name == "albedo") {
                    prov.status = "decoded";
                    prov.uniform_name = "u_albedo_tex";
                } else {
                    prov.status = "omitted_by_shader";
                    prov.uniform_name = "";
                    r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") limited preview omits native sampler slot '" + s.slot_name + "' (" + prov.texture_filename + ")");
                }
                r_out.sampler_provenance.push_back(prov);
            }

            if (src.shader_name == "snd_Map_Build_Simple") {
                r_out.warnings.push_back("Native shader 'snd_Map_Build_Simple' (material " + itos(src.index) + ") limited preview omits native parameters (specular/falloff/light_smooth not in preview shader)");
            } else if (src.shader_name == "snd_Map_Build_Simple_Alpha") {
                r_out.warnings.push_back("Native shader 'snd_Map_Build_Simple_Alpha' (material " + itos(src.index) + ") limited preview omits native parameters (specular/falloff/translucent not in preview shader)");
            } else if (src.shader_name == "snd_Map_Field_Basic") {
                r_out.warnings.push_back("Native shader 'snd_Map_Field_Basic' (material " + itos(src.index) + ") limited preview omits native parameters (dirt_adjust/specular/light_smooth not in preview shader)");
            } else if (src.shader_name == "snd_Map_Object_NoAO") {
                r_out.warnings.push_back("Native shader 'snd_Map_Object_NoAO' (material " + itos(src.index) + ") limited preview omits native parameters (change_color/specular/falloff not in preview shader)");
            } else if (src.shader_name == "snd_Map_Object_NoAO_Light") {
                r_out.warnings.push_back("Native shader 'snd_Map_Object_NoAO_Light' (material " + itos(src.index) + ") limited preview omits native lightmask sampler (param_reflect_spec_lightmask_hlightmask channel unvalidated; emission disabled to prevent unmasked surface glow)");
            } else if (src.shader_name == "snd_Map_Object_NoCCAO") {
                r_out.warnings.push_back("Native shader 'snd_Map_Object_NoCCAO' (material " + itos(src.index) + ") limited preview omits native parameters (specular/falloff/light_smooth not in preview shader)");
            }

            by_index.insert(src.index, mat);
            is_supported_by_index.insert(src.index, true);
            continue;
        }

        // 4. Supplied Common BRDF family previews. Only bind the exact native slots
        // and values consumed by these packaged programs; leave unmodeled controls explicit.
        const String common_key = src.shader_name.to_lower();
        const bool common = common_key == "snd_brdf_map_common";
        const bool common_clip = common_key == "snd_brdf_map_common_clip";
        const bool common_light = common_key == "snd_brdf_map_common_light";
        if (common || common_clip || common_light) {
            const String packed_slot = common_light ? "param_r_m_light_hr" : "param_r_m_xxx_hr";
            const MdbParameter *diffuse_param = _find_param(src, "diffuse");
            const MdbParameter *metallic_param = _find_param(src, "metallic");
            const MdbParameter *normal_amount_param = _find_param(src, "normal_amount");
            const MdbParameter *roughness_param = _find_param(src, "roughness");
            const MdbParameter *alpha_clip_param = common_clip ? _find_param(src, "alpha_clip") : nullptr;
            const MdbParameter *light_color_param = common_light ? _find_param(src, "light_color") : nullptr;
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *packed = _texture_for_sampler(src, r_out.textures, packed_slot, p_rab_data, p_rab, decoded_textures);
            const bool common_params_ok = diffuse_param && diffuse_param->type == 2 && diffuse_param->comp_count >= 3 && Math::is_finite(diffuse_param->values[0]) && Math::is_finite(diffuse_param->values[1]) && Math::is_finite(diffuse_param->values[2]) && metallic_param && metallic_param->type == 0 && metallic_param->comp_count >= 1 && Math::is_finite(metallic_param->values[0]) && normal_amount_param && normal_amount_param->type == 0 && normal_amount_param->comp_count >= 1 && Math::is_finite(normal_amount_param->values[0]) && roughness_param && roughness_param->type == 0 && roughness_param->comp_count >= 1 && Math::is_finite(roughness_param->values[0]);
            const bool clip_ok = !common_clip || (alpha_clip_param && alpha_clip_param->type == 0 && alpha_clip_param->comp_count >= 1 && Math::is_finite(alpha_clip_param->values[0]));
            const bool light_color_ok = !common_light || (light_color_param && light_color_param->type == 2 && light_color_param->comp_count >= 3 && Math::is_finite(light_color_param->values[0]) && Math::is_finite(light_color_param->values[1]) && Math::is_finite(light_color_param->values[2]));
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            if (!albedo || !albedo->valid || !packed || !packed->valid || !common_params_ok || !clip_ok || !light_color_ok || shader_source.is_empty()) {
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") Common preview requires typed finite diffuse/metallic/normal_amount/roughness, decoded albedo and " + packed_slot + (common_clip ? " plus typed finite alpha_clip" : "") + (common_light ? " plus typed finite vec3 light_color" : "") + "; using fallback display.");
                // Continue into the conservative fallback below; it keeps any decoded albedo.
            } else {
                Ref<Shader> shader;
                shader.instantiate();
                shader->set_code(shader_source);
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(shader);
                mat->set_name("EDF6 Limited Native Common Preview " + src.shader_name);
                Color diffuse = _param_color(src, "diffuse", Color(1, 1, 1, 1));
                diffuse.a = 1.0f;
                mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
                mat->set_shader_parameter(StringName("u_diffuse"), _vec4(diffuse));
                mat->set_shader_parameter(StringName("u_metallic"), _param_scalar(src, "metallic", 0.1f));
                mat->set_shader_parameter(StringName("u_roughness"), _param_scalar(src, "roughness", 0.7f));
                mat->set_shader_parameter(StringName("u_use_packed"), true);
                mat->set_shader_parameter(StringName("u_high_roughness"), true);
                mat->set_shader_parameter(StringName("u_packed_tex"), packed->texture);
                mat->set_shader_parameter(StringName("u_use_color_mask"), false);

                const bool normal_ready = tangent_complete.has(src.index) && tangent_complete[src.index] && uv0_complete.has(src.index) && uv0_complete[src.index];
                const _CachedTexture *normal = _texture_for_sampler(src, r_out.textures, "normal", p_rab_data, p_rab, decoded_textures);
                mat->set_shader_parameter(StringName("u_use_normal"), false);
                mat->set_shader_parameter(StringName("u_normal_amount"), _param_scalar(src, "normal_amount", 1.0f));
                if (normal_ready && normal && normal->valid) {
                    mat->set_shader_parameter(StringName("u_normal_tex"), normal->texture);
                    mat->set_shader_parameter(StringName("u_use_normal"), true);
                } else {
                    const String normal_reason = !normal_ready ? "UV0 and complete tangent data are required." : (normal ? normal->error : "normal sampler is absent");
                    r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") normal preview omitted: " + normal_reason);
                }
                if (common_clip) mat->set_shader_parameter(StringName("u_alpha_clip"), alpha_clip_param->values[0]);
                if (common_light) {
                    const Color light_color(light_color_param->values[0], light_color_param->values[1], light_color_param->values[2], 1.0f);
                    mat->set_shader_parameter(StringName("u_light_color"), _vec4(light_color));
                    mat->set_shader_parameter(StringName("u_emission_mask_tex"), packed->texture);
                    mat->set_shader_parameter(StringName("u_emission_power"), 1.0f);
                }

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov;
                    prov.material_index = src.index;
                    prov.slot = s.slot_name;
                    prov.texture_index = s.texture_index;
                    const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                    if (rec) {
                        prov.texture_name = rec->name;
                        prov.texture_filename = rec->filename;
                    }
                    const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (cached && cached->valid) {
                        prov.decoded_ok = true;
                        prov.rab_entry_name = cached->source;
                        prov.width = cached->width;
                        prov.height = cached->height;
                        prov.decoded_bytes = cached->decoded_bytes;
                        prov.decoded_sha256 = cached->decoded_sha256;
                    } else if (cached) {
                        prov.error = cached->error;
                    }
                    if (s.slot_name == "albedo") {
                        prov.status = "decoded";
                        prov.uniform_name = "u_albedo_tex";
                    } else if (s.slot_name == "normal" && normal_ready && normal && normal->valid) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_normal_tex";
                    } else if (s.slot_name == packed_slot) {
                        prov.status = "decoded";
                        prov.uniform_name = common_light ? "u_packed_tex + u_emission_mask_tex" : "u_packed_tex";
                    } else {
                        prov.status = "omitted_by_shader";
                        prov.uniform_name = "";
                        if (s.slot_name == "normal" && !normal_ready) prov.error = "normal decode omitted: complete UV0 and tangent data are required";
                        r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") limited preview omits native sampler slot '" + s.slot_name + "'");
                    }
                    r_out.sampler_provenance.push_back(prov);
                }
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' limited preview preserves the grounded Common roles; omits unmodeled specular_color/specular_diffuse_blend and native sampler state. This is not pixel parity.");
                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // 5. Supplied translucent Glass preview. The native record provides an
        // albedo and diffuse tint, but its alpha/falloff/specular controls do not
        // define this approximate shader's opacity/reflection formula.
        if (common_key == "snd_map_object_glass") {
            const MdbParameter *diffuse_param = _find_param(src, "diffuse");
            const bool diffuse_ok = diffuse_param && diffuse_param->type == 3 && diffuse_param->comp_count >= 3 && Math::is_finite(diffuse_param->values[0]) && Math::is_finite(diffuse_param->values[1]) && Math::is_finite(diffuse_param->values[2]);
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            if (!diffuse_ok || !albedo || !albedo->valid || shader_source.is_empty()) {
                r_out.warnings.push_back("Native shader 'snd_Map_Object_Glass' (material " + itos(src.index) + ") limited glass preview requires typed finite diffuse RGB and decoded albedo; using fallback display.");
            } else {
                Ref<Shader> shader;
                shader.instantiate();
                shader->set_code(shader_source);
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(shader);
                mat->set_name("EDF6 Approximate Native Glass Preview");
                const Color diffuse(diffuse_param->values[0], diffuse_param->values[1], diffuse_param->values[2], 1.0f);
                mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
                mat->set_shader_parameter(StringName("u_diffuse"), _vec4(diffuse));
                // Explicit preview-only controls. Native diffuse alpha, falloff,
                // reflection mask, and specular vector are deliberately not mapped.
                mat->set_shader_parameter(StringName("u_opacity"), 0.33f);
                mat->set_shader_parameter(StringName("u_roughness"), 0.07f);
                mat->set_shader_parameter(StringName("u_reflection"), 0.45f);

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov;
                    prov.material_index = src.index;
                    prov.slot = s.slot_name;
                    prov.texture_index = s.texture_index;
                    const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
                    if (rec) {
                        prov.texture_name = rec->name;
                        prov.texture_filename = rec->filename;
                    }
                    const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (cached && cached->valid) {
                        prov.decoded_ok = true;
                        prov.rab_entry_name = cached->source;
                        prov.width = cached->width;
                        prov.height = cached->height;
                        prov.decoded_bytes = cached->decoded_bytes;
                        prov.decoded_sha256 = cached->decoded_sha256;
                    } else if (cached) {
                        prov.error = cached->error;
                    }
                    if (s.slot_name.to_lower() == "albedo") {
                        prov.status = "decoded";
                        prov.uniform_name = "u_albedo_tex";
                    } else {
                        prov.status = "omitted_by_shader";
                        prov.uniform_name = "";
                        r_out.warnings.push_back("Native shader 'snd_Map_Object_Glass' (material " + itos(src.index) + ") limited preview omits native sampler slot '" + s.slot_name + "'");
                    }
                    r_out.sampler_provenance.push_back(prov);
                }
                r_out.warnings.push_back("Native shader 'snd_Map_Object_Glass' approximate transparent preview uses decoded albedo and diffuse RGB only; u_opacity=0.33, u_roughness=0.07, and u_reflection=0.45 are preview defaults, not native imports. diffuse alpha, normal, packed reflection mask, specular_color/specular_pow, metallic/roughness, light_smooth, fall_off_*, translucent_fall_off_*, and native sampler state are omitted. This is not pixel parity.");
                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // 5b. Grounded Building BRDF Families (snd_BRDF_Map_Build_Basic, snd_BRDF_Map_Build_Basic_NC).
        // snd_BRDF_Map_Build_DirtScroll (param_r_m_cm0_hr) and snd_BRDF_Map_Build_Para_NC
        // (param_r_m_h) share the same 5-sampler layout (albedo/normal/packed RM/occlusion/dirt)
        // as Build_Basic in retail NW_EUROPE01, so they reuse the grounded BRDF Build body.
        // Dirt scrolling and parallax offsets are omitted (reported below).
        const bool is_dirt_scroll_family = (src.shader_name == "snd_BRDF_Map_Build_DirtScroll");
        const bool is_parallax_family = (src.shader_name == "snd_BRDF_Map_Build_Para_NC");
        if (src.shader_name == "snd_BRDF_Map_Build_Basic_NC" ||
            src.shader_name == "snd_BRDF_Map_Build_Basic" ||
            is_dirt_scroll_family || is_parallax_family) {
            const bool uv0_ok = uv0_complete.has(src.index) && uv0_complete[src.index];
            const bool uv1_ok = uv1_complete.has(src.index) && uv1_complete[src.index];
            const bool uv2_ok = uv2_complete.has(src.index) && uv2_complete[src.index];
            const bool tangents_ok = tangent_complete.has(src.index) && tangent_complete[src.index];
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *normal = _texture_for_sampler(src, r_out.textures, "normal", p_rab_data, p_rab, decoded_textures);
            String packed_slot = (src.shader_name == "snd_BRDF_Map_Build_Basic" || is_dirt_scroll_family) ? "param_r_m_cm0_hr" :
                (is_parallax_family ? "param_r_m_h" : "param_r_m_xxx_hr");
            const _CachedTexture *packed = _texture_for_sampler(src, r_out.textures, packed_slot, p_rab_data, p_rab, decoded_textures);
            if (!packed) {
                const char *alt_slots[] = { "param_r_m_cm0_hr", "param_r_m_xxx_hr", "param_r_m_h" };
                for (const char *alt_slot : alt_slots) {
                    if (packed_slot == alt_slot) {
                        continue;
                    }
                    const _CachedTexture *alt = _texture_for_sampler(src, r_out.textures, alt_slot, p_rab_data, p_rab, decoded_textures);
                    if (alt) {
                        packed = alt;
                        packed_slot = alt_slot;
                        break;
                    }
                }
            }
            const _CachedTexture *occ = _texture_for_sampler(src, r_out.textures, "param_occlusion", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *dirt = _texture_for_sampler(src, r_out.textures, "dirt", p_rab_data, p_rab, decoded_textures);
            const String shader_source = EDF6PackagedShaders::get_shader_source(
                (is_dirt_scroll_family || is_parallax_family) ? String("snd_BRDF_Map_Build_Basic") : src.shader_name);
            const bool can_preview = albedo && albedo->valid && uv0_ok && !shader_source.is_empty();
            if (!can_preview) {
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") BRDF Build preview unavailable (requires UV0, decoded albedo, and packaged shader); using linear fallback.");
            } else {
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(_get_or_compile_shader(shader_source, shader_cache));
                mat->set_name("EDF6 BRDF Build Preview " + src.shader_name);

                const bool normal_ready = normal && normal->valid && tangents_ok;
                const bool packed_ready = packed && packed->valid;
                const bool occ_ready = occ && occ->valid && uv1_ok;
                const bool dirt_ready = dirt && dirt->valid;
                const bool use_custom0_dirt = dirt_ready && uv2_ok;
                const bool is_cc_family = (src.shader_name == "snd_BRDF_Map_Build_Basic") || is_dirt_scroll_family;
                const MdbParameter *cc_param = is_cc_family ? _find_param(src, "change_color") : nullptr;
                const bool cc_valid = cc_param && cc_param->comp_count >= 3 &&
                    Math::is_finite(cc_param->values[0]) && Math::is_finite(cc_param->values[1]) && Math::is_finite(cc_param->values[2]);

                mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
                mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));
                mat->set_shader_parameter(StringName("u_roughness"), CLAMP(_param_scalar(src, "roughness", 0.85f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_metallic"), CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_high_roughness"), packed_slot.ends_with("_hr"));
                mat->set_shader_parameter(StringName("u_normal_amount"), CLAMP(_param_scalar(src, "normal_amount", 1.0f), -3.0f, 3.0f));
                mat->set_shader_parameter(StringName("u_use_normal"), normal_ready);
                mat->set_shader_parameter(StringName("u_normal_tex"), normal_ready ? normal->texture : _solid_color_texture(128, 128, 255, 255));
                mat->set_shader_parameter(StringName("u_use_packed"), packed_ready);
                mat->set_shader_parameter(StringName("u_packed_tex"), packed_ready ? packed->texture : _solid_color_texture(255, 0, 0, 255));
                mat->set_shader_parameter(StringName("u_use_change_color"), is_cc_family && cc_valid && packed_ready);
                mat->set_shader_parameter(StringName("u_change_color"), _vec4(cc_valid ? _param_color(src, "change_color", Color(1, 1, 1, 1)) : Color(1, 1, 1, 1)));
                mat->set_shader_parameter(StringName("u_occlusion_tex"), occ_ready ? occ->texture : _solid_color_texture(255, 255, 255, 255));
                mat->set_shader_parameter(StringName("u_dirt_tex"), dirt_ready ? dirt->texture : _solid_color_texture(255, 255, 255, 0));
                mat->set_shader_parameter(StringName("u_use_custom0_uv3"), use_custom0_dirt);
                mat->set_shader_parameter(StringName("u_dirt_scale"), CLAMP(_param_scalar(src, "dirt_material_adjust", 0.33f), 0.01f, 10.0f));
                mat->set_shader_parameter(StringName("u_dirt_strength"), dirt_ready ? CLAMP(_param_scalar(src, "dirt_adjust", 0.35f), 0.0f, 1.0f) : 0.0f);

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov = _decode_sampler_provenance(src, s, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (s.slot_name == "albedo") {
                        prov.status = "decoded";
                        prov.uniform_name = "u_albedo_tex";
                    } else if (s.slot_name == packed_slot && packed_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_packed_tex";
                    } else if (s.slot_name == "normal" && normal_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_normal_tex";
                    } else if (s.slot_name == "param_occlusion" && occ_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_occlusion_tex";
                    } else if (s.slot_name == "dirt" && dirt_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_dirt_tex";
                    } else if (!prov.decoded_ok) {
                        prov.status = "decode_failed";
                    } else {
                        prov.status = "omitted_by_shader";
                    }
                    r_out.sampler_provenance.push_back(prov);
                }
                if (is_dirt_scroll_family) {
                    r_out.warnings.push_back("Native shader 'snd_BRDF_Map_Build_DirtScroll' (material " + itos(src.index) + ") preview reuses the BRDF Build body; dirt_scale/dirt_amount scrolling and specular_diffuse_blend are omitted. This is not pixel parity.");
                } else if (is_parallax_family) {
                    r_out.warnings.push_back("Native shader 'snd_BRDF_Map_Build_Para_NC' (material " + itos(src.index) + ") preview reuses the BRDF Build body; parallax_amount/parallax_dent offsets, packed height channel, and specular_diffuse_blend are omitted. This is not pixel parity.");
                }

                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // 5c. Bounded Building Window Families (snd_BRDF_Map_Build_Window and legacy
        // snd_Map_Build_Window). In retail NW_EUROPE01 the legacy family has the same
        // frame/interior/normal/window_normal slots, but its packed slot is the legacy
        // param_reflect_XXX_spec_hspec (not an RMO map), so it is never bound as RMO and
        // its Blinn-Phong gloss is remapped through _legacy_roughness_from_mdb().
        const bool is_legacy_window_family = (src.shader_name == "snd_Map_Build_Window");
        if (src.shader_name == "snd_BRDF_Map_Build_Window" || is_legacy_window_family) {
            const bool uv0_ok = uv0_complete.has(src.index) && uv0_complete[src.index];
            const bool tangents_ok = tangent_complete.has(src.index) && tangent_complete[src.index];
            const _CachedTexture *frame = _texture_for_sampler(src, r_out.textures, "window_frame_texture", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *interior = _texture_for_sampler(src, r_out.textures, "interior_texture", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *normal = _texture_for_sampler(src, r_out.textures, "normal", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *win_normal = _texture_for_sampler(src, r_out.textures, "window_normal", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *packed = is_legacy_window_family ? nullptr : _texture_for_sampler(src, r_out.textures, "param_r_m_xxx_hr", p_rab_data, p_rab, decoded_textures);
            const String shader_source = EDF6PackagedShaders::get_shader_source(String("snd_BRDF_Map_Build_Window"));
            const bool has_visual = (frame && frame->valid) || (interior && interior->valid);
            if (!has_visual || !uv0_ok || shader_source.is_empty()) {
                r_out.warnings.push_back("Native shader '" + src.shader_name + "' (material " + itos(src.index) + ") window preview unavailable; using linear fallback.");
            } else {
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(_get_or_compile_shader(shader_source, shader_cache));
                mat->set_name(is_legacy_window_family ? "EDF6 Legacy Window Preview" : "EDF6 BRDF Window Preview");

                const bool frame_ready = frame && frame->valid;
                const bool interior_ready = interior && interior->valid;
                const bool normal_ready = normal && normal->valid && tangents_ok;
                const bool win_normal_ready = win_normal && win_normal->valid && tangents_ok;
                const bool packed_ready = packed && packed->valid;

                mat->set_shader_parameter(StringName("u_window_frame_tex"), frame_ready ? frame->texture : _solid_color_texture(0, 0, 0, 0));
                mat->set_shader_parameter(StringName("u_interior_tex"), interior_ready ? interior->texture : _solid_color_texture(200, 210, 220, 255));
                mat->set_shader_parameter(StringName("u_normal_tex"), normal_ready ? normal->texture : _solid_color_texture(128, 128, 255, 255));
                mat->set_shader_parameter(StringName("u_window_normal_tex"), win_normal_ready ? win_normal->texture : _solid_color_texture(128, 128, 255, 255));
                mat->set_shader_parameter(StringName("u_packed_tex"), packed_ready ? packed->texture : _solid_color_texture(255, 0, 0, 255));
                mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));
                mat->set_shader_parameter(StringName("u_roughness"), is_legacy_window_family ? _legacy_roughness_from_mdb(src, 0.2f) : CLAMP(_param_scalar(src, "roughness", 0.2f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_metallic"), CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_interior_color"), _vec4(_param_color(src, "interior_color", Color(1, 1, 1, 1))));
                const MdbParameter *rows = _find_param(src, "interior_wrap_count");
                mat->set_shader_parameter(StringName("u_interior_wrap_count"), rows ? (rows->type == 4 ? CLAMP(int32_t(rows->raw_words[0]), 0, 64) : CLAMP(int(rows->values[0]), 0, 64)) : 1);
                mat->set_shader_parameter(StringName("u_interior_random_seed"), _param_scalar(src, "interior_random_seed", 0.0f));
                mat->set_shader_parameter(StringName("u_window_normal_uv_scale"), _param_scalar(src, "window_normal_uv_scale", 1.0f));

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov = _decode_sampler_provenance(src, s, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (s.slot_name == "window_frame_texture" && frame_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_window_frame_tex";
                    } else if (s.slot_name == "interior_texture" && interior_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_interior_tex";
                    } else if (s.slot_name == "normal" && normal_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_normal_tex";
                    } else if (s.slot_name == "window_normal" && win_normal_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_window_normal_tex";
                    } else if (s.slot_name == "param_r_m_xxx_hr" && packed_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_packed_tex";
                    } else if (!prov.decoded_ok) {
                        prov.status = "decode_failed";
                    } else {
                        prov.status = "omitted_by_shader";
                    }
                    r_out.sampler_provenance.push_back(prov);
                }
                if (is_legacy_window_family) {
                    r_out.warnings.push_back("Native shader 'snd_Map_Build_Window' (material " + itos(src.index) + ") legacy preview reuses the BRDF window body with frame, interior, normal, and window_normal; legacy param_reflect_XXX_spec_hspec, specular_color/specular_pow, fall_off_* and window_normal_amount are omitted. This is not pixel parity.");
                } else {
                    r_out.warnings.push_back("Native shader 'snd_BRDF_Map_Build_Window' preview binds frame, interior, normal, window_normal, and packed RMO; picks the interior row by position instead of the game's seed and omits the falloff glass and specular_color blend. This is not pixel parity.");
                }

                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // 5d. Legacy distant-building family (snd_Map_LOD_CC). Retail NW_EUROPE01 records
        // carry exactly albedo + param_reflect_cm0_spec_hspec and diffuse/change_color/
        // specular_pow/roughness; the packaged LOD CC body follows the native deferred
        // graph for tint, specular mask, and legacy gloss -> roughness.
        if (src.shader_name == "snd_Map_LOD_CC") {
            const bool uv0_ok = uv0_complete.has(src.index) && uv0_complete[src.index];
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            String lod_mask_slot = "param_reflect_cm0_spec_hspec";
            if (native_src.shader_name == "snd_Map_LOD") {
                // Same R reflect / B spec / A hspec channel positions; G is unused (no change_color).
                lod_mask_slot = "param_reflect_XXX_spec_hspec";
            } else if (native_src.shader_name == "snd_Map_LOD_NoEnv") {
                lod_mask_slot = String(); // param_XXX_XXX_spec_XXX has no hspec; keep the mask unbound.
            }
            const _CachedTexture *mask = lod_mask_slot.is_empty() ? nullptr : _texture_for_sampler(src, r_out.textures, lod_mask_slot, p_rab_data, p_rab, decoded_textures);
            const String shader_source = EDF6PackagedShaders::get_shader_source(String("snd_BRDF_Map_LOD_CC"));
            if (!(albedo && albedo->valid) || !uv0_ok || shader_source.is_empty()) {
                r_out.warnings.push_back("Native shader 'snd_Map_LOD_CC' (material " + itos(src.index) + ") LOD preview unavailable (requires UV0, decoded albedo, and packaged shader); using linear fallback.");
            } else {
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(_get_or_compile_shader(shader_source, shader_cache));
                mat->set_name("EDF6 Legacy LOD CC Preview");
                const bool mask_ready = mask && mask->valid;
                mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
                mat->set_shader_parameter(StringName("u_use_mask"), mask_ready);
                mat->set_shader_parameter(StringName("u_mask_tex"), mask_ready ? mask->texture : _solid_color_texture(0, 0, 0, 0));
                mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));
                // Without a native change_color the tint must stay at diffuse (mask.g is not a colour mask then).
                mat->set_shader_parameter(StringName("u_change_color"), _vec4(_find_param(src, "change_color") ? _param_color(src, "change_color", Color(1, 1, 1, 1)) : _param_color(src, "diffuse", Color(1, 1, 1, 1))));
                mat->set_shader_parameter(StringName("u_specular_pow"), CLAMP(_param_scalar(src, "specular_pow", 100.0f), 0.0f, 256.0f));
                mat->set_shader_parameter(StringName("u_roughness"), CLAMP(_param_scalar(src, "roughness", 0.0f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_alpha_clip"), 0.0f);

                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov = _decode_sampler_provenance(src, s, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (s.slot_name == "albedo") {
                        prov.status = "decoded";
                        prov.uniform_name = "u_albedo_tex";
                    } else if (s.slot_name == lod_mask_slot && mask_ready) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_mask_tex";
                    } else if (!prov.decoded_ok) {
                        prov.status = "decode_failed";
                    } else {
                        prov.status = "omitted_by_shader";
                    }
                    r_out.sampler_provenance.push_back(prov);
                }
                r_out.warnings.push_back("Native shader 'snd_Map_LOD_CC' (material " + itos(src.index) + ") preview binds albedo and the reflect/cm0/spec/hspec mask; the native reflect lift, specular_color tint, and light_smooth are omitted. This is not pixel parity.");

                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // 5e. snd_FarMap_Simple (distant enkei backdrop). Retail NW_EUROPE01 layout:
        // albedo, normal; diffuse, normal_amount, specular_color, specular_pow. The packaged
        // preview is unshaded albedo*diffuse; its own fog is disabled because the preview
        // WorldEnvironment already applies MAE fog to every material.
        if (src.shader_name == "snd_FarMap_Simple") {
            const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            const bool uv0_ok = uv0_complete.has(src.index) && uv0_complete[src.index];
            if (!(albedo && albedo->valid) || !uv0_ok || shader_source.is_empty()) {
                r_out.warnings.push_back("Native shader 'snd_FarMap_Simple' (material " + itos(src.index) + ") FarMap preview unavailable (requires UV0, decoded albedo, and packaged shader); using linear fallback.");
            } else {
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(_get_or_compile_shader(shader_source, shader_cache));
                mat->set_name("EDF6 FarMap Preview");
                mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
                mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));
                mat->set_shader_parameter(StringName("u_fog_color"), Color(0.42f, 0.52f, 0.62f, 0.0f));
                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov = _decode_sampler_provenance(src, s, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (s.slot_name == "albedo") {
                        prov.status = "decoded";
                        prov.uniform_name = "u_albedo_tex";
                    } else if (!prov.decoded_ok) {
                        prov.status = "decode_failed";
                    } else {
                        prov.status = "omitted_by_shader";
                    }
                    r_out.sampler_provenance.push_back(prov);
                }
                r_out.warnings.push_back("Native shader 'snd_FarMap_Simple' (material " + itos(src.index) + ") preview is unshaded albedo*diffuse with environment fog; normal, normal_amount, specular_color and specular_pow are omitted. This is not pixel parity.");
                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // 5f. snd_BRDF_Map_Water. Retail NW_EUROPE01 layout: bubble_albedo, normal_map1..3;
        // water_color, normalN_scroll_speed/uv_scale/amount, roughness, metallic, blend/bubble
        // depth controls. The packaged water preview is bound with the native colour, three
        // normal maps and their scroll speeds; vertex waves are disabled on native meshes.
        if (src.shader_name == "snd_BRDF_Map_Water") {
            const _CachedTexture *bubble = _texture_for_sampler(src, r_out.textures, "bubble_albedo", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *n1 = _texture_for_sampler(src, r_out.textures, "normal_map1", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *n2 = _texture_for_sampler(src, r_out.textures, "normal_map2", p_rab_data, p_rab, decoded_textures);
            const _CachedTexture *n3 = _texture_for_sampler(src, r_out.textures, "normal_map3", p_rab_data, p_rab, decoded_textures);
            const String shader_source = EDF6PackagedShaders::get_shader_source(src.shader_name);
            const bool uv0_ok = uv0_complete.has(src.index) && uv0_complete[src.index];
            const bool n1_ok = n1 && n1->valid;
            if (!n1_ok || !uv0_ok || shader_source.is_empty()) {
                r_out.warnings.push_back("Native shader 'snd_BRDF_Map_Water' (material " + itos(src.index) + ") water preview unavailable (requires UV0, decoded normal_map1, and packaged shader); using linear fallback.");
            } else {
                Ref<ShaderMaterial> mat;
                mat.instantiate();
                mat->set_shader(_get_or_compile_shader(shader_source, shader_cache));
                mat->set_name("EDF6 Water Preview");
                const bool n2_ok = n2 && n2->valid;
                const bool n3_ok = n3 && n3->valid;
                const bool bubble_ok = bubble && bubble->valid;
                mat->set_shader_parameter(StringName("u_normal_tex"), n1->texture);
                if (n2_ok) {
                    mat->set_shader_parameter(StringName("u_water_normal2_tex"), n2->texture);
                } else {
                    mat->set_shader_parameter(StringName("u_water_normal2_tex"), _solid_color_texture(128, 128, 255, 255));
                }
                if (n3_ok) {
                    mat->set_shader_parameter(StringName("u_water_normal3_tex"), n3->texture);
                } else {
                    mat->set_shader_parameter(StringName("u_water_normal3_tex"), _solid_color_texture(128, 128, 255, 255));
                }
                if (bubble_ok) {
                    mat->set_shader_parameter(StringName("u_albedo_tex"), bubble->texture);
                } else {
                    mat->set_shader_parameter(StringName("u_albedo_tex"), _solid_color_texture(255, 255, 255, 255));
                }
                const Color water = _param_color(src, "water_color", Color(0.04f, 0.24f, 0.34f, 1.0f));
                mat->set_shader_parameter(StringName("u_shallow_color"), Color(water.r, water.g, water.b, 1.0f));
                mat->set_shader_parameter(StringName("u_deep_color"), Color(water.r * 0.35f, water.g * 0.35f, water.b * 0.35f, 1.0f));
                const char *speed_names[3] = { "normal1_scroll_speed", "normal2_scroll_speed", "normal3_scroll_speed" };
                const char *speed_uniforms[3] = { "u_speed1", "u_speed2", "u_speed3" };
                for (int k = 0; k < 3; k++) {
                    const MdbParameter *sp = _find_param(src, speed_names[k]);
                    if (sp && sp->comp_count >= 2 && Math::is_finite(sp->values[0]) && Math::is_finite(sp->values[1])) {
                        mat->set_shader_parameter(StringName(speed_uniforms[k]), Vector2(sp->values[0], sp->values[1]));
                    }
                }
                mat->set_shader_parameter(StringName("u_wave_scale"), CLAMP(_param_scalar(src, "normal1_uv_scale", 2.0f), 0.01f, 20.0f));
                mat->set_shader_parameter(StringName("u_normal_amount"), CLAMP(_param_scalar(src, "normal1_amount", 0.8f), 0.0f, 3.0f));
                mat->set_shader_parameter(StringName("u_roughness"), CLAMP(_param_scalar(src, "roughness", 0.11f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_metallic"), CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
                mat->set_shader_parameter(StringName("u_wave_height"), 0.0f);
                for (int si = 0; si < src.samplers.size(); si++) {
                    const MdbSampler &s = src.samplers[si];
                    MdbSamplerProvenance prov = _decode_sampler_provenance(src, s, r_out.textures, p_rab_data, p_rab, decoded_textures);
                    if (s.slot_name == "normal_map1") {
                        prov.status = "decoded";
                        prov.uniform_name = "u_normal_tex";
                    } else if (s.slot_name == "normal_map2" && n2_ok) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_water_normal2_tex";
                    } else if (s.slot_name == "normal_map3" && n3_ok) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_water_normal3_tex";
                    } else if (s.slot_name == "bubble_albedo" && bubble_ok) {
                        prov.status = "decoded";
                        prov.uniform_name = "u_albedo_tex";
                    } else if (!prov.decoded_ok) {
                        prov.status = "decode_failed";
                    } else {
                        prov.status = "omitted_by_shader";
                    }
                    r_out.sampler_provenance.push_back(prov);
                }
                r_out.warnings.push_back("Native shader 'snd_BRDF_Map_Water' (material " + itos(src.index) + ") preview binds water_color, three normal maps with native scroll speeds, normal1 uv scale/amount, roughness and metallic; blend/bubble depth, near_fade, per-map uv scales/amounts, all_scroll_* and refraction parity are omitted. This is not pixel parity.");
                by_index.insert(src.index, mat);
                is_supported_by_index.insert(src.index, true);
                continue;
            }
        }

        // 6. Fallback to linear-albedo ShaderMaterial (ktaro-no-gamma: EDF6 DDS textures
        // have no sRGB->Linear c^2.2 decode; Godot StandardMaterial3D would darken them ~10x).
        r_out.warnings.push_back("Unsupported native shader family '" + src.shader_name + "' (material index " + itos(src.index) + "); using fallback display.");

        if (linear_fallback_shader.is_null()) {
            linear_fallback_shader.instantiate();
            linear_fallback_shader->set_code(R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_rmo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.82;
uniform bool u_has_albedo = false;
uniform bool u_use_alpha_clip = false;
uniform float u_alpha_clip : hint_range(0.0, 1.0) = 0.45;
uniform bool u_use_normal = false;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_rmo = false;
void fragment() {
    vec4 alb = u_has_albedo ? texture(u_albedo_tex, UV) : vec4(1.0);
    if (u_use_alpha_clip && alb.a < u_alpha_clip) { discard; }
    ALBEDO = alb.rgb * u_diffuse.rgb;
    float rgh = clamp(u_roughness, 0.0, 1.0);
    float met = clamp(u_metallic, 0.0, 1.0);
    if (u_use_rmo) {
        vec4 rmo = texture(u_rmo_tex, UV);
        rgh = clamp(rmo.r * rgh, 0.0, 1.0);
        met = clamp(rmo.g * met, 0.0, 1.0);
    }
    ROUGHNESS = max(0.04, rgh);
    METALLIC = met;
    if (u_use_normal) {
        vec4 nm = texture(u_normal_tex, UV);
        float raw_nx = nm.r * nm.a * 2.0 - 1.0;
        float raw_ny = nm.g * 2.0 - 1.0;
        float nz = sqrt(max(0.00001, 1.0 - raw_nx * raw_nx - raw_ny * raw_ny));
        NORMAL_MAP = normalize(vec3(raw_nx * u_normal_amount, raw_ny * u_normal_amount, nz)) * 0.5 + 0.5;
        NORMAL_MAP_DEPTH = 1.0;
    }
}
)SHADER_CODE");
        }
        Ref<ShaderMaterial> mat;
        mat.instantiate();
        mat->set_shader(linear_fallback_shader);
        mat->set_name("EDF6 Linear Fallback Preview " + src.shader_name);
        mat->set_shader_parameter(StringName("u_diffuse"), _vec4(_param_color(src, "diffuse", Color(1, 1, 1, 1))));
        mat->set_shader_parameter(StringName("u_roughness"), CLAMP(_param_scalar(src, "roughness", 0.82f), 0.0f, 1.0f));
        mat->set_shader_parameter(StringName("u_metallic"), CLAMP(_param_scalar(src, "metallic", 0.0f), 0.0f, 1.0f));
        if (src.shader_name.to_lower().contains("clip")) {
            mat->set_shader_parameter(StringName("u_use_alpha_clip"), true);
            mat->set_shader_parameter(StringName("u_alpha_clip"), CLAMP(_param_scalar(src, "alpha_clip", 0.45f), 0.0f, 1.0f));
        }

        // Provenance recording for unsupported material samplers
        for (int si = 0; si < src.samplers.size(); si++) {
            const MdbSampler &s = src.samplers[si];
            MdbSamplerProvenance prov;
            prov.material_index = src.index;
            prov.slot = s.slot_name;
            prov.texture_index = s.texture_index;
            const MdbTextureRecord *rec = _find_texture(r_out.textures, s.texture_index);
            if (rec) {
                prov.texture_name = rec->name;
                prov.texture_filename = rec->filename;
            }
            const _CachedTexture *cached = _decode_texture_by_index(s.texture_index, r_out.textures, p_rab_data, p_rab, decoded_textures);
            if (cached && cached->valid) {
                prov.decoded_ok = true;
                prov.rab_entry_name = cached->source;
                prov.width = cached->width;
                prov.height = cached->height;
                prov.decoded_bytes = cached->decoded_bytes;
                prov.decoded_sha256 = cached->decoded_sha256;
            }
            prov.status = "unsupported_family";
            prov.uniform_name = "";
            r_out.sampler_provenance.push_back(prov);
        }

        // Baseline albedo texture
        const _CachedTexture *albedo = _texture_for_sampler(src, r_out.textures, "albedo", p_rab_data, p_rab, decoded_textures);
        if (albedo && albedo->valid) {
            mat->set_shader_parameter(StringName("u_has_albedo"), true);
            mat->set_shader_parameter(StringName("u_albedo_tex"), albedo->texture);
        } else if (albedo && !albedo->error.is_empty()) {
            r_out.warnings.push_back(src.shader_name + " albedo: " + albedo->error);
        }

        // Baseline normal mapping when tangents complete and recognized normal filename
        const bool complete_tangent = tangent_complete.has(src.index) && tangent_complete[src.index];
        const _CachedTexture *norm = _texture_for_sampler(src, r_out.textures, "normal", p_rab_data, p_rab, decoded_textures);
        if (complete_tangent && norm && norm->valid) {
            const String key = norm->source.to_lower();
            if (key.contains("-nm.") || key.contains("_nm.") || key.contains("_normal.") || key.contains("_fnm.") || key.contains("-fnm.") || key.ends_with("_n.dds")) {
                mat->set_shader_parameter(StringName("u_use_normal"), true);
                mat->set_shader_parameter(StringName("u_normal_tex"), norm->texture);
                mat->set_shader_parameter(StringName("u_normal_amount"), MAX(0.0f, _param_scalar(src, "normal_amount", 1.0f)));
            }
        } else if (norm && !norm->error.is_empty()) {
            r_out.warnings.push_back(src.shader_name + " normal: " + norm->error);
        }

        // Baseline Common/Clip fallback RMO binding
        bool fallback_rmo_bound = false;
        const String shader_key = src.shader_name.to_lower();
        if (shader_key == "snd_brdf_map_common" || shader_key == "snd_brdf_map_common_clip") {
            const _CachedTexture *rmo = _texture_for_sampler(src, r_out.textures, "param_r_m_xxx_hr", p_rab_data, p_rab, decoded_textures);
            if (rmo && rmo->valid) {
                mat->set_shader_parameter(StringName("u_use_rmo"), true);
                mat->set_shader_parameter(StringName("u_rmo_tex"), rmo->texture);
                fallback_rmo_bound = true;
            } else if (rmo && !rmo->error.is_empty()) {
                r_out.warnings.push_back(src.shader_name + " RMO: " + rmo->error);
            }
        }
        if (!fallback_rmo_bound) {
            // MDB metallic multiplies the mask; without the mask 1.0 would be a full mirror (black roads on HAIKYO601).
            mat->set_shader_parameter(StringName("u_metallic"), 0.0f);
            // Without a packed RMO map the scalar MDB roughness is usually a legacy
            // Blinn-Phong floor (native graphs derive gloss from packed masks), so a raw
            // ~0 must not become a 0.04 PBR mirror in the generic fallback.
            mat->set_shader_parameter(StringName("u_roughness"), MAX(0.35f, _legacy_roughness_from_mdb(src, 0.82f)));
        }

        by_index.insert(src.index, mat);
        is_supported_by_index.insert(src.index, false);
    }

    Ref<StandardMaterial3D> unmapped_fallback;
    unmapped_fallback.instantiate();
    unmapped_fallback->set("cull_mode", (int)BaseMaterial3D::CULL_DISABLED);
    unmapped_fallback->set("albedo_color", Color(0.72f, 0.74f, 0.78f, 1.0f));
    unmapped_fallback->set("roughness", 0.9f);

    for (int s = 0; s < r_out.mesh->get_surface_count(); s++) {
        const int idx = s < r_out.surface_material_indices.size() ? r_out.surface_material_indices[s] : -1;
        if (by_index.has(idx)) {
            r_out.mesh->surface_set_material(s, by_index[idx]);
            if (is_supported_by_index.has(idx) && is_supported_by_index[idx]) {
                r_out.textured_surfaces++;
            } else {
                r_out.fallback_surfaces++;
            }
        } else {
            r_out.mesh->surface_set_material(s, unmapped_fallback);
            r_out.fallback_surfaces++;
        }
    }
}

MdbBuildResult build_mdb(const Vector<uint8_t> &p_data, const Vector<uint8_t> &p_rab_data, const EDF6RabCore::FileInfo &p_rab, bool p_tables_only) {
    MdbBuildResult out;
    if (p_data.size() < 0x30 || p_data[0] != 'M' || p_data[1] != 'D' || p_data[2] != 'B' || p_data[3] != '0') {
        out.error = "Not an MDB0 model.";
        return out;
    }
    const uint32_t object_count = _u32(p_data, 24);
    const uint32_t object_offset = _u32(p_data, 28);
    const uint32_t material_count = _u32(p_data, 32);
    const uint32_t material_offset = _u32(p_data, 36);
    const uint32_t texture_count = _u32(p_data, 40);
    const uint32_t texture_offset = _u32(p_data, 44);
    if (object_count > 100000U || material_count > 100000U || texture_count > 100000U) {
        out.error = "MDB object/material/texture count is unreasonable.";
        return out;
    }
    if (texture_count > 0 && !_range_ok(texture_offset, (uint64_t)texture_count * 16U, p_data.size())) {
        out.error = "MDB texture table is outside the model.";
        return out;
    }
    for (uint32_t i = 0; i < texture_count; i++) {
        const uint64_t e = (uint64_t)texture_offset + (uint64_t)i * 16U;
        MdbTextureRecord row;
        row.index = _u32(p_data, e);
        const uint32_t name_rel = _u32(p_data, e + 4);
        const uint32_t file_rel = _u32(p_data, e + 8);
        if (name_rel && !_utf16_z(p_data, (int64_t)e + name_rel, row.name)) { out.error = "MDB texture name is invalid."; return out; }
        if (file_rel && !_utf16_z(p_data, (int64_t)e + file_rel, row.filename)) { out.error = "MDB texture filename is invalid."; return out; }
        out.textures.push_back(row);
    }
    if (material_count > 0 && !_range_ok(material_offset, (uint64_t)material_count * 32U, p_data.size())) {
        out.error = "MDB material table is outside the model.";
        return out;
    }
    for (uint32_t i = 0; i < material_count; i++) {
        const uint64_t e = (uint64_t)material_offset + (uint64_t)i * 32U;
        MdbMaterial mat;
        mat.index = _u16(p_data, e);
        mat.priority = p_data[e + 2];
        mat.layer = p_data[e + 3];
        const uint32_t shader_rel = _u32(p_data, e + 8);
        const uint32_t param_rel = _u32(p_data, e + 12);
        const uint32_t param_count = _u32(p_data, e + 16);
        const uint32_t sampler_rel = _u32(p_data, e + 20);
        const uint32_t sampler_count = _u32(p_data, e + 24);
        mat.flags = p_data[e + 28];
        if (param_count > 4096U || sampler_count > 4096U) { out.error = "MDB material child count is unreasonable."; return out; }
        if (shader_rel && !_utf16_z(p_data, (int64_t)e + shader_rel, mat.shader_name)) { out.error = "MDB shader name is invalid."; return out; }
        const int64_t param_base = (int64_t)e + param_rel;
        if (param_count > 0 && (param_base < 0 || !_range_ok(param_base, (uint64_t)param_count * 32U, p_data.size()))) { out.error = "MDB material parameter table is OOB."; return out; }
        for (uint32_t pi = 0; pi < param_count; pi++) {
            const uint64_t q = param_base + (uint64_t)pi * 32U;
            MdbParameter p;
            p.file_offset = q;
            for (int k = 0; k < 6; k++) {
                p.values[k] = _f32(p_data, q + k * 4);
                p.raw_words[k] = _u32(p_data, q + k * 4);
            }
            const uint32_t rel = _u32(p_data, q + 24);
            if (rel && !_ascii_z(p_data, (int64_t)q + rel, p.name)) { out.error = "MDB parameter name is invalid."; return out; }
            p.type = p_data[q + 28];
            p.comp_count = p_data[q + 29];
            mat.parameters.push_back(p);
        }
        const int64_t sampler_base = (int64_t)e + sampler_rel;
        if (sampler_count > 0 && (sampler_base < 0 || !_range_ok(sampler_base, (uint64_t)sampler_count * 28U, p_data.size()))) { out.error = "MDB sampler table is OOB."; return out; }
        for (uint32_t si = 0; si < sampler_count; si++) {
            const uint64_t q = sampler_base + (uint64_t)si * 28U;
            MdbSampler s;
            s.texture_index = _u32(p_data, q);
            const uint32_t rel = _u32(p_data, q + 4);
            if (rel && !_ascii_z(p_data, (int64_t)q + rel, s.slot_name)) { out.error = "MDB sampler slot name is invalid."; return out; }
            s.sampler_flags = _u16(p_data, q + 8);
            s.filter = _u16(p_data, q + 10);
            s.address_u = p_data[q + 12];
            s.address_v = p_data[q + 13];
            s.address_w = p_data[q + 14];
            s.max_aniso = (int8_t)p_data[q + 15];
            s.min_lod = _f32(p_data, q + 16);
            s.max_lod = _f32(p_data, q + 20);
            s.lod_bias = _f32(p_data, q + 24);
            mat.samplers.push_back(s);
        }
        out.materials.push_back(mat);
    }
    if (p_tables_only) {
        out.valid = true;
        return out;
    }
    if (object_count > 0 && !_range_ok(object_offset, (uint64_t)object_count * 16U, p_data.size())) {
        out.error = "MDB object table is OOB.";
        return out;
    }
    out.mesh.instantiate();
    bool bounds_valid = false;
    for (uint32_t oi = 0; oi < object_count; oi++) {
        const uint64_t oe = (uint64_t)object_offset + (uint64_t)oi * 16U;
        const uint32_t mesh_count = _u32(p_data, oe + 8);
        const uint32_t mesh_rel = _u32(p_data, oe + 12);
        if (mesh_count > 100000U) { out.error = "MDB mesh count is unreasonable."; out.mesh.unref(); return out; }
        const int64_t mesh_base = (int64_t)oe + mesh_rel;
        if (mesh_count > 0 && (mesh_base < 0 || !_range_ok(mesh_base, (uint64_t)mesh_count * 40U, p_data.size()))) { out.error = "MDB mesh table is OOB."; out.mesh.unref(); return out; }
        for (uint32_t mi = 0; mi < mesh_count; mi++) {
            const uint64_t me = mesh_base + (uint64_t)mi * 40U;
            const int material_index = _i32(p_data, me + 4);
            const uint32_t decl_rel = _u32(p_data, me + 12);
            const uint16_t stride = _u16(p_data, me + 16);
            const uint16_t decl_count = _u16(p_data, me + 18);
            const uint32_t vertex_count = _u32(p_data, me + 20);
            const uint32_t vertex_rel = _u32(p_data, me + 28);
            const uint32_t index_count = _u32(p_data, me + 32);
            const uint32_t index_rel = _u32(p_data, me + 36);
            if (stride == 0 || stride > 4096 || decl_count > 64 || vertex_count > 10000000U || index_count > 30000000U) { out.error = "MDB mesh metadata is unreasonable."; out.mesh.unref(); return out; }
            const int64_t decl_base = (int64_t)me + decl_rel;
            if (decl_count > 0 && (decl_base < 0 || !_range_ok(decl_base, (uint64_t)decl_count * 16U, p_data.size()))) { out.error = "MDB declaration table is OOB."; out.mesh.unref(); return out; }
            Vector<_Decl> decls;
            for (uint32_t di = 0; di < decl_count; di++) {
                const uint64_t de = decl_base + (uint64_t)di * 16U;
                _Decl d;
                d.format = _u32(p_data, de + 0);
                d.byte_offset = _u32(p_data, de + 4);
                d.stream = _u32(p_data, de + 8);
                const uint32_t rel = _u32(p_data, de + 12);
                if (!_ascii_z(p_data, (int64_t)de + rel, d.semantic)) { out.error = "MDB declaration semantic is invalid."; out.mesh.unref(); return out; }
                d.semantic = d.semantic.to_upper();
                decls.push_back(d);
            }
            const int64_t vertex_offset = (int64_t)me + vertex_rel;
            const int64_t index_offset = (int64_t)me + index_rel;
            if (vertex_offset < 0 || index_offset < 0 || !_range_ok(vertex_offset, (uint64_t)vertex_count * stride, p_data.size()) || !_range_ok(index_offset, (uint64_t)index_count * 2U, p_data.size())) { out.error = "MDB vertex/index data is OOB."; out.mesh.unref(); return out; }
            const _Decl *pos = _find_decl(decls, "POSITION");
            if (!pos || (pos->format != 4 && pos->format != 7)) continue;
            const _Decl *normal = _find_decl(decls, "NORMAL");
            const _Decl *tangent = _find_decl(decls, "TANGENT");
            const _Decl *binormal = _find_decl(decls, "BINORMAL");
            const _Decl *uv0 = _find_decl(decls, "TEXCOORD", 0);
            const _Decl *uv1 = _find_decl(decls, "TEXCOORD", 1);
            const _Decl *uv2 = _find_decl(decls, "TEXCOORD", 2);
            const uint32_t pos_bytes = pos->format == 4 ? 12U : 6U;
            const uint32_t normal_bytes = normal ? (normal->format == 4 ? 12U : (normal->format == 7 ? 6U : 0U)) : 0U;
            const uint32_t tangent_bytes = tangent ? (tangent->format == 1 ? 16U : (tangent->format == 7 ? 8U : (tangent->format == 4 ? 12U : 0U))) : 0U;
            const uint32_t binormal_bytes = binormal ? (binormal->format == 1 ? 16U : (binormal->format == 7 ? 8U : (binormal->format == 4 ? 12U : 0U))) : 0U;
            const uint32_t uv0_bytes = uv0 ? (uv0->format == 12 ? 8U : (uv0->format == 7 ? 4U : 0U)) : 0U;
            const uint32_t uv1_bytes = uv1 ? (uv1->format == 12 ? 8U : (uv1->format == 7 ? 4U : 0U)) : 0U;
            const uint32_t uv2_bytes = uv2 ? (uv2->format == 12 ? 8U : (uv2->format == 7 ? 4U : 0U)) : 0U;
            if (!_decl_fits_stride(pos, stride, pos_bytes) ||
                    (normal_bytes && !_decl_fits_stride(normal, stride, normal_bytes)) ||
                    (tangent_bytes && !_decl_fits_stride(tangent, stride, tangent_bytes)) ||
                    (binormal_bytes && !_decl_fits_stride(binormal, stride, binormal_bytes)) ||
                    (uv0_bytes && !_decl_fits_stride(uv0, stride, uv0_bytes)) ||
                    (uv1_bytes && !_decl_fits_stride(uv1, stride, uv1_bytes)) ||
                    (uv2_bytes && !_decl_fits_stride(uv2, stride, uv2_bytes))) {
                out.error = "MDB declaration byte range exceeds vertex stride.";
                out.mesh.unref();
                return out;
            }
            PackedVector3Array vertices; vertices.resize(vertex_count);
            PackedVector3Array normals; bool use_normals = normal && (normal->format == 4 || normal->format == 7); if (use_normals) normals.resize(vertex_count);
            PackedVector2Array uvs; bool use_uv0 = uv0 && (uv0->format == 7 || uv0->format == 12); if (use_uv0) uvs.resize(vertex_count);
            PackedVector2Array uv1s; bool use_uv1 = uv1 && (uv1->format == 7 || uv1->format == 12); if (use_uv1) uv1s.resize(vertex_count);
            PackedColorArray dummy_uv2;
            PackedFloat32Array uv2s; bool use_uv2 = uv2 && (uv2->format == 7 || uv2->format == 12); if (use_uv2) uv2s.resize(vertex_count * 2);
            PackedFloat32Array tangents; bool use_tangent = use_normals && tangent && tangent_bytes > 0; if (use_tangent) tangents.resize(vertex_count * 4);
            for (uint32_t vi = 0; vi < vertex_count; vi++) {
                const uint64_t vb = vertex_offset + (uint64_t)vi * stride;
                const Vector3 p = _decode_vec3(p_data, vb, *pos);
                if (!p.is_finite()) { out.error = "MDB POSITION is non-finite."; out.mesh.unref(); return out; }
                vertices.set(vi, p);
                if (!bounds_valid) { out.bounds_min = out.bounds_max = p; bounds_valid = true; }
                else { out.bounds_min.x = MIN(out.bounds_min.x, p.x); out.bounds_min.y = MIN(out.bounds_min.y, p.y); out.bounds_min.z = MIN(out.bounds_min.z, p.z); out.bounds_max.x = MAX(out.bounds_max.x, p.x); out.bounds_max.y = MAX(out.bounds_max.y, p.y); out.bounds_max.z = MAX(out.bounds_max.z, p.z); }
                if (use_normals) { Vector3 n = _decode_vec3(p_data, vb, *normal); if (!n.is_finite()) { use_normals = false; use_tangent = false; } else normals.set(vi, n.length_squared() > 0.000001 ? n.normalized() : Vector3(0,1,0)); }
                if (use_uv0) { Vector2 u = _decode_vec2(p_data, vb, *uv0); if (!u.is_finite()) use_uv0 = false; else uvs.set(vi, u); }
                if (use_uv1) { Vector2 u = _decode_vec2(p_data, vb, *uv1); if (!u.is_finite()) use_uv1 = false; else uv1s.set(vi, u); }
                if (use_uv2) { Vector2 u = _decode_vec2(p_data, vb, *uv2); if (!u.is_finite()) use_uv2 = false; else { uv2s.set(vi * 2 + 0, u.x); uv2s.set(vi * 2 + 1, u.y); } }
                if (use_tangent) {
                    Vector4 t = tangent->format == 4 ? Vector4() : _decode_vec4(p_data, vb, *tangent);
                    if (tangent->format == 4) { const Vector3 t3 = _decode_vec3(p_data, vb, *tangent); t = Vector4(t3.x, t3.y, t3.z, 0.0f); }
                    // Godot builds the binormal as cross(N, T) * w; the game stores it.
                    if (binormal_bytes && use_normals) {
                        Vector3 b;
                        if (binormal->format == 1) { const Vector4 b4 = _decode_vec4(p_data, vb, *binormal); b = Vector3(b4.x, b4.y, b4.z); }
                        else b = _decode_vec3(p_data, vb, *binormal);
                        if (b.is_finite()) t.w = normals[vi].cross(Vector3(t.x, t.y, t.z)).dot(b) < 0.0f ? -1.0f : 1.0f;
                    }
                    if (!t.is_finite()) use_tangent = false;
                    else { tangents.set(vi*4+0,t.x); tangents.set(vi*4+1,t.y); tangents.set(vi*4+2,t.z); tangents.set(vi*4+3,Math::abs(t.w)>0.0001?t.w:1.0); }
                }
            }
            (void)dummy_uv2;
            if (index_count % 3 != 0) { out.error = "MDB index count is not divisible by 3."; out.mesh.unref(); return out; }
            PackedInt32Array indices; indices.resize(index_count);
            for (uint32_t ii = 0; ii < index_count; ii++) { const int v = _u16(p_data, index_offset + (uint64_t)ii*2); if (v < 0 || v >= (int)vertex_count) { out.error = "MDB index references an invalid vertex."; out.mesh.unref(); return out; } indices.set(ii,v); }
            // MDB triangles use the opposite front-face winding to Godot. Without this
            // swap, cull_back materials drop camera-facing facades and cull_disabled
            // materials light front faces with Godot's back-face-flipped normals.
            for (uint32_t ti = 0; ti + 2 < index_count; ti += 3) {
                const int i1 = indices[ti + 1];
                indices.set(ti + 1, indices[ti + 2]);
                indices.set(ti + 2, i1);
            }
            Array arrays; arrays.resize(Mesh::ARRAY_MAX); arrays[Mesh::ARRAY_VERTEX]=vertices; arrays[Mesh::ARRAY_INDEX]=indices;
            if (use_normals) arrays[Mesh::ARRAY_NORMAL]=normals;
            if (use_uv0) arrays[Mesh::ARRAY_TEX_UV]=uvs;
            if (use_uv1) arrays[Mesh::ARRAY_TEX_UV2]=uv1s;
            if (use_uv2) arrays[Mesh::ARRAY_CUSTOM0]=uv2s;
            if (use_tangent) arrays[Mesh::ARRAY_TANGENT]=tangents;
            const uint64_t format_flags = use_uv2 ? (uint64_t(Mesh::ARRAY_CUSTOM_RG_FLOAT) << Mesh::ARRAY_FORMAT_CUSTOM0_SHIFT) : 0;
            out.mesh->add_surface_from_arrays(Mesh::PRIMITIVE_TRIANGLES, arrays, TypedArray<Array>(), Dictionary(), format_flags);
            out.surface_material_indices.push_back(material_index);
            out.surface_has_tangents.push_back(use_tangent ? 1 : 0);
            out.surface_has_uv0.push_back(use_uv0 ? 1 : 0);
            out.surface_has_uv1.push_back(use_uv1 ? 1 : 0);
            out.surface_has_uv2.push_back(use_uv2 ? 1 : 0);
            out.surfaces++; out.vertices += vertex_count; out.indices += index_count;
        }
    }
    if (out.surfaces == 0) { out.error = "MDB has no supported renderable surfaces."; out.mesh.unref(); return out; }
    _apply_materials(out, p_rab_data, p_rab);
    out.valid = true;
    return out;
}

StaticMapResult build_static_map(const Vector<uint8_t> &p_mac_data, const Vector<uint8_t> &p_rab_data) {
    StaticMapResult out;
    const MarcResult marc = parse_marc(p_mac_data);
    if (!marc.valid) { out.error = "MAC/MARC: " + marc.error; return out; }
    const int mapb_index = marc.find_block_ci("map.mapb");
    if (mapb_index < 0) { out.error = mapb_index == -2 ? "MAC contains ambiguous map.mapb blocks." : "MAC contains no map.mapb block."; return out; }
    out.mapb = parse_mapb(marc.blocks[mapb_index].data);
    if (!out.mapb.valid) { out.error = "MAPB: " + out.mapb.error; return out; }
    const int mapo_index = marc.find_block_ci("map.mapo");
    if (mapo_index >= 0) {
        out.mapo = parse_mapo(marc.blocks[mapo_index].data, out.mapb.placements.size(), &out.mapb);
        if (!out.mapo.valid) { out.error = "MAPO: " + out.mapo.error; return out; }
    } else if (mapo_index == -2) {
        out.error = "MAC contains ambiguous map.mapo blocks."; return out;
    } else {
        out.error = "MAC contains no map.mapo block."; return out;
    }
    out.rab = EDF6RabCore::parse(p_rab_data);
    if (!out.rab.valid) { out.error = "RAB: " + out.rab.error; return out; }
    HashMap<String, int> model_by_stem;
    for (int i = 0; i < out.rab.entries.size(); i++) {
        const EDF6RabCore::Entry &e = out.rab.entries[i];
        if (e.type_name.to_upper() == "MODEL" || e.name.get_extension().to_lower() == "mdb") {
            const String key = asset_stem(e.name).to_lower();
            if (!model_by_stem.has(key)) model_by_stem.insert(key, i);
            else model_by_stem[key] = -2;
        }
    }
    HashMap<String, MdbBuildResult> cache;
    for (int i = 0; i < out.mapb.placements.size(); i++) {
        PlacementPreview pp;
        pp.placement = out.mapb.placements[i];
        pp.stem = asset_stem(pp.placement.asset_name);
        const String ext = pp.placement.asset_name.get_extension().to_lower();
        pp.is_field = ext == "fmep";
        if (pp.is_field) {
            out.field_placements++;
            pp.error = "Field Terrain is resolved by the workspace field_terrain resource path.";
            out.placements.push_back(pp);
            continue;
        }
        const String key = pp.stem.to_lower();
        if (!model_by_stem.has(key)) {
            pp.error = "MODEL entry not present in map RAB for runtime asset " + pp.placement.asset_name;
            out.unresolved_static++;
            out.placements.push_back(pp);
            continue;
        }
        const int entry_idx = model_by_stem[key];
        if (entry_idx < 0) {
            pp.error = "MODEL basename is ambiguous in map RAB: " + pp.stem;
            out.unresolved_static++;
            out.placements.push_back(pp);
            continue;
        }
        if (!cache.has(key)) {
            const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(p_rab_data, out.rab, entry_idx);
            MdbBuildResult model;
            if (!decoded.valid) model.error = decoded.error;
            else model = build_mdb(decoded.data, p_rab_data, out.rab);
            cache.insert(key, model);
        }
        const MdbBuildResult &model = cache[key];
        if (!model.valid) {
            pp.error = model.error;
            out.unresolved_static++;
        } else {
            pp.mesh = model.mesh;
            pp.resolved = true;
            out.resolved_static++;
            out.total_surfaces += model.surfaces;
            out.total_vertices += model.vertices;
            out.total_indices += model.indices;
        }
        out.placements.push_back(pp);
    }
    out.valid = true;
    return out;
}

} // namespace EDF6StaticMapCore
