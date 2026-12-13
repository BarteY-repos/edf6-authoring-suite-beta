#include "edf6_fmb_core.h"

#include "../core/edf6_cmpl_codec.h"
#include "edf6_field_render_contract.h"

#include "core/math/math_funcs.h"

#include <cstring>

namespace EDF6FmbCore {

static bool _span_ok(int64_t p_offset, int64_t p_bytes, int64_t p_size) {
    return p_offset >= 0 && p_bytes >= 0 && p_offset <= p_size && p_bytes <= p_size - p_offset;
}

static uint16_t _u16le(const Vector<uint8_t> &p, int64_t o) {
    return (uint16_t)p[o] | ((uint16_t)p[o + 1] << 8);
}

static uint32_t _u32le(const Vector<uint8_t> &p, int64_t o) {
    return (uint32_t)p[o] | ((uint32_t)p[o + 1] << 8) | ((uint32_t)p[o + 2] << 16) | ((uint32_t)p[o + 3] << 24);
}

static float _f32le(const Vector<uint8_t> &p, int64_t o) {
    const uint32_t u = _u32le(p, o);
    float f = 0.0f;
    static_assert(sizeof(float) == sizeof(uint32_t));
    memcpy(&f, &u, sizeof(float));
    return f;
}

static Vector3 _vec3(const Vector<uint8_t> &p, int64_t o) {
    return Vector3(_f32le(p, o), _f32le(p, o + 4), _f32le(p, o + 8));
}

FileInfo parse_file(const Vector<uint8_t> &p_data) {
    FileInfo out;
    const int64_t size = p_data.size();
    if (size < FMB_HEADER_BYTES || p_data[0] != 'F' || p_data[1] != 'M' || p_data[2] != 'B' || p_data[3] != 0) {
        out.error = "Not an FMB container.";
        return out;
    }

    out.version = _u32le(p_data, 4);
    const uint32_t directory_count = _u32le(p_data, 8);
    const uint32_t directory_offset = _u32le(p_data, 0x0C);
    const uint32_t material_offset = _u32le(p_data, 0x10);
    const uint32_t aux_offset = _u32le(p_data, 0x14);
    const uint32_t lut_offset = _u32le(p_data, 0x18);
    const uint32_t config_offset = _u32le(p_data, 0x20);
    const uint32_t config_count = _u32le(p_data, 0x24);
    out.max_decoded_wrapper_size = _u32le(p_data, 0x28);
    out.directory_count = directory_count;

    if (directory_count == 0 || directory_count > 1000000 || !_span_ok(directory_offset, (int64_t)directory_count * 4, size)) {
        out.error = "FMB directory table is invalid.";
        return out;
    }
    if (config_count > 4096 || (config_count > 0 && !_span_ok(config_offset, (int64_t)config_count * SHADER_CONFIG_BYTES, size))) {
        out.error = "FMB shader-config table is invalid.";
        return out;
    }

    Vector<uint32_t> directory_offsets;
    if (directory_offsets.resize((int)directory_count) != OK) {
        out.error = "FMB directory-offset allocation failed.";
        return out;
    }
    for (uint32_t i = 0; i < directory_count; i++) {
        const uint32_t ro = _u32le(p_data, directory_offset + (int64_t)i * 4);
        if (ro >= (uint32_t)size) {
            out.error = "FMB directory record offset is outside the file.";
            return out;
        }
        directory_offsets.write[i] = ro;
    }

    for (uint32_t i = 0; i < directory_count; i++) {
        const uint32_t ro = directory_offsets[i];
        if (!_span_ok(ro, WRAPPER_HEADER_BYTES, size)) {
            continue;
        }
        if (_span_ok((int64_t)ro + WRAPPER_HEADER_BYTES, 4, size) && p_data[ro + 0x24] == 'C' && p_data[ro + 0x25] == 'M' && p_data[ro + 0x26] == 'P' && p_data[ro + 0x27] == 'L') {
            const uint32_t compressed_size = _u32le(p_data, ro + 0x20);
            if (compressed_size < 8 || !_span_ok((int64_t)ro + WRAPPER_HEADER_BYTES, compressed_size, size)) {
                out.error = "FMB wrapper CMPL span is invalid.";
                return out;
            }
            WrapperRecord w;
            w.directory_index = (int)i;
            w.offset = ro;
            w.compressed_size = compressed_size;
            w.center = _vec3(p_data, ro + 4);
            w.extents = _vec3(p_data, ro + 0x10);
            out.wrappers.push_back(w);
        }
    }
    if (out.wrappers.is_empty()) {
        out.error = "FMB contains no CMPL wrapper records.";
        return out;
    }

    if (material_offset > 0) {
        uint32_t material_end = (uint32_t)size;
        for (uint32_t candidate : { aux_offset, lut_offset, config_offset }) {
            if (candidate > material_offset && candidate < material_end) {
                material_end = candidate;
            }
        }
        if (!_span_ok(material_offset, 0x10, size) || material_end <= material_offset) {
            out.error = "FMB material/orientation header is invalid.";
            return out;
        }
        const uint32_t material_count = _u32le(p_data, material_offset);
        const uint32_t material_relative = _u32le(p_data, material_offset + 4);
        const uint32_t orientation_count = _u32le(p_data, material_offset + 8);
        const uint32_t orientation_relative = _u32le(p_data, material_offset + 12);
        if (material_count > 4096 || orientation_count > 4096) {
            out.error = "FMB material/orientation count is unreasonable.";
            return out;
        }
        const int64_t material_base = (int64_t)material_offset + material_relative;
        const int64_t orientation_base = (int64_t)material_offset + orientation_relative;
        if (material_base < (int64_t)material_offset || orientation_base < (int64_t)material_offset ||
                !_span_ok(material_base, (int64_t)material_count * SOURCE_MATERIAL_STRIDE_BYTES, material_end) ||
                !_span_ok(orientation_base, (int64_t)orientation_count * SOURCE_ORIENTATION_STRIDE_BYTES, material_end)) {
            out.error = "FMB material/orientation records are out of bounds.";
            return out;
        }
        if (out.materials.resize((int)material_count) != OK) {
            out.error = "FMB material-table allocation failed.";
            return out;
        }
        for (uint32_t i = 0; i < material_count; i++) {
            const int64_t o = material_base + (int64_t)i * SOURCE_MATERIAL_STRIDE_BYTES;
            SourceMaterial m;
            for (int pair = 0; pair < 3; pair++) {
                m.orientation_pairs[pair] = Vector2i((int)_u32le(p_data, o + pair * 8), (int)_u32le(p_data, o + pair * 8 + 4));
            }
            m.raw_paint_mode = _u32le(p_data, o + 0x18);
            if (m.raw_paint_mode > 3) {
                out.error = "FMB source material paint mode is outside the proven 0..3 range.";
                return out;
            }
            for (int j = 0; j < 3; j++) {
                m.color_indices[j] = (int)_u32le(p_data, o + 0x1C + j * 4);
                m.multiplier_indices[j] = (int)_u32le(p_data, o + 0x28 + j * 4);
                m.normal_indices[j] = (int)_u32le(p_data, o + 0x34 + j * 4);
            }
            m.correction = (real_t)_f32le(p_data, o + 0x40);
            m.aux = _vec3(p_data, o + 0x44);
            if (!Math::is_finite(m.correction) || !m.aux.is_finite()) {
                out.error = "FMB source material contains non-finite scalar/aux data.";
                return out;
            }
            out.materials.write[i] = m;
        }
        if (out.orientations.resize((int)orientation_count) != OK) {
            out.error = "FMB orientation-table allocation failed.";
            return out;
        }
        for (uint32_t i = 0; i < orientation_count; i++) {
            const int64_t o = orientation_base + (int64_t)i * SOURCE_ORIENTATION_STRIDE_BYTES;
            SourceOrientation v;
            v.euler_degrees = _vec3(p_data, o);
            v.scale = _vec3(p_data, o + 0x0C);
            v.offset = Vector2(_f32le(p_data, o + 0x18), _f32le(p_data, o + 0x1C));
            if (!v.euler_degrees.is_finite() || !v.scale.is_finite() || !v.offset.is_finite()) {
                out.error = "FMB source orientation contains non-finite data.";
                return out;
            }
            out.orientations.write[i] = v;
        }
    }

    if (out.shader_configs.resize((int)config_count) != OK) {
        out.error = "FMB shader-config allocation failed.";
        return out;
    }
    for (uint32_t i = 0; i < config_count; i++) {
        ShaderConfigRow row;
        const int64_t o = (int64_t)config_offset + (int64_t)i * SHADER_CONFIG_BYTES;
        for (int j = 0; j < SHADER_CONFIG_DWORDS; j++) {
            row.value[j] = _u32le(p_data, o + j * 4);
        }
        out.shader_configs.write[i] = row;
    }

    out.valid = true;
    return out;
}

DecodedLeaf decode_wrapper(const Vector<uint8_t> &p_fmb_data, const WrapperRecord &p_wrapper) {
    DecodedLeaf out;
    const int64_t cmpl_offset = (int64_t)p_wrapper.offset + WRAPPER_HEADER_BYTES;
    if (p_wrapper.compressed_size < 8 || !_span_ok(cmpl_offset, p_wrapper.compressed_size, p_fmb_data.size())) {
        out.error = "FMB wrapper CMPL span is invalid.";
        return out;
    }
    Vector<uint8_t> cmpl;
    if (cmpl.resize((int)p_wrapper.compressed_size) != OK) {
        out.error = "FMB compressed wrapper allocation failed.";
        return out;
    }
    memcpy(cmpl.ptrw(), p_fmb_data.ptr() + cmpl_offset, p_wrapper.compressed_size);
    const EDF6CmplCodec::DecodeResult decoded = EDF6CmplCodec::decompress(cmpl);
    if (!decoded.valid) {
        out.error = decoded.error;
        return out;
    }
    const Vector<uint8_t> &data = decoded.data;
    const int64_t size = data.size();
    if (size < 0x6C || _u32le(data, 0) != 1) {
        out.error = "Decoded FMB leaf is too small or has the wrong kind.";
        return out;
    }

    const uint32_t triangle_count = _u32le(data, 0x1C);
    const uint32_t vertex_count = _u32le(data, 0x20);
    const uint32_t vertex_offset = _u32le(data, 0x24);
    const uint32_t descriptor_count = _u32le(data, 0x28);
    const uint32_t descriptor_offset = _u32le(data, 0x2C);
    if (triangle_count == 0 || triangle_count > 10000000 || vertex_count == 0 || vertex_count > 10000000 || descriptor_count == 0 || descriptor_count > 64 || !_span_ok(descriptor_offset, 12, size)) {
        out.error = "Decoded FMB leaf geometry descriptor is invalid.";
        return out;
    }
    out.local_material_width = _u32le(data, descriptor_offset);
    const uint32_t index_count = _u32le(data, descriptor_offset + 4);
    const uint32_t index_relative = _u32le(data, descriptor_offset + 8);
    const int64_t index_offset = (int64_t)descriptor_offset + index_relative;
    if (out.local_material_width == 0 || out.local_material_width > EDF6FieldRenderContract::MAX_LOCAL_MATERIAL_SLOTS || index_count == 0 || index_count > 30000000 || index_count != triangle_count * 3 || !_span_ok(index_offset, (int64_t)index_count * 2, size) || !_span_ok(vertex_offset, (int64_t)vertex_count * LEAF_VERTEX_STRIDE_BYTES, size)) {
        out.error = "Decoded FMB leaf width/vertex/index contract is invalid.";
        return out;
    }

    if (out.vertices.resize((int)vertex_count) != OK || out.normals.resize((int)vertex_count) != OK) {
        out.error = "FMB decoded vertex/normal allocation failed.";
        return out;
    }
    for (uint32_t i = 0; i < vertex_count; i++) {
        const int64_t o = (int64_t)vertex_offset + (int64_t)i * LEAF_VERTEX_STRIDE_BYTES;
        const Vector3 position = _vec3(data, o);
        const Vector3 normal = _vec3(data, o + 12);
        if (!position.is_finite() || !normal.is_finite()) {
            out.error = "Decoded FMB leaf contains non-finite vertex data.";
            return out;
        }
        out.vertices.write[i] = position;
        out.normals.write[i] = normal;
    }
    if (out.indices.resize((int)index_count) != OK) {
        out.error = "FMB decoded index allocation failed.";
        return out;
    }
    for (uint32_t i = 0; i < index_count; i++) {
        const uint32_t vi = _u16le(data, index_offset + (int64_t)i * 2);
        if (vi >= vertex_count) {
            out.error = "Decoded FMB leaf index references a vertex outside the leaf.";
            return out;
        }
        out.indices.write[i] = (int)vi;
    }

    out.mass_size = Vector2(_f32le(data, 0x3C), _f32le(data, 0x40));
    out.mass_divisions = Vector2i((int)_u32le(data, 0x44), (int)_u32le(data, 0x48));
    out.mass_origin = Vector2(_f32le(data, 0x4C), _f32le(data, 0x50));
    out.shader_profile = _u32le(data, 0x54);
    out.config_index = _u32le(data, 0x58);
    // Six leaves of STEEPCOAST, MOUNTAINVILLAGE and TERRACEMOUNTAIN store 0xF0 | arity (0x7F1, 0x3F2, ...).
    // The meaning of 0xF0 is unknown; the rest of those leaves has the usual layout.
    const uint32_t low_profile = out.shader_profile & 0xffU;
    const uint32_t actual_arity = low_profile >= 0xf0U ? (low_profile & 0x0fU) : low_profile;
    const uint32_t shader_capacity = (out.shader_profile >> 8) & 0xffU;
    const uint32_t mass_count = _u32le(data, 0x5C);
    const uint32_t list_count = _u32le(data, 0x60);
    const uint32_t mass_relative = _u32le(data, 0x64);
    const uint32_t list_relative = _u32le(data, 0x68);
    const int64_t mass_offset = (int64_t)descriptor_offset + mass_relative;
    const int64_t list_offset = (int64_t)descriptor_offset + list_relative;
    const int64_t expected_mass_count = (int64_t)out.mass_divisions.x * (int64_t)out.mass_divisions.y;
    if (!out.mass_size.is_finite() || !out.mass_origin.is_finite() || out.mass_size.x <= 0.0 || out.mass_size.y <= 0.0 ||
            out.mass_divisions.x <= 0 || out.mass_divisions.y <= 0 || actual_arity == 0 || actual_arity > EDF6FieldRenderContract::MAX_LOCAL_MATERIAL_SLOTS ||
            shader_capacity == 0 || shader_capacity > 15 || mass_count != expected_mass_count || list_count == 0 ||
            !_span_ok(mass_offset, (int64_t)mass_count * EDF6FieldRenderContract::MASS_STRIDE_BYTES, size) || !_span_ok(list_offset, (int64_t)list_count * EDF6FieldRenderContract::MATERIAL_ID_LIST_STRIDE_BYTES, size)) {
        out.error = "Decoded FMB leaf Mass/MaterialIDList/profile layout is invalid.";
        return out;
    }
    if (out.mass_records.resize((int)((int64_t)mass_count * EDF6FieldRenderContract::MASS_STRIDE_BYTES)) != OK ||
            out.material_id_lists.resize((int)((int64_t)list_count * EDF6FieldRenderContract::MATERIAL_ID_LIST_STRIDE_BYTES)) != OK) {
        out.error = "FMB decoded Mass/MaterialIDList allocation failed.";
        return out;
    }
    memcpy(out.mass_records.ptrw(), data.ptr() + mass_offset, out.mass_records.size());
    memcpy(out.material_id_lists.ptrw(), data.ptr() + list_offset, out.material_id_lists.size());

    out.triangle_count = (int)triangle_count;
    out.vertex_count = (int)vertex_count;
    out.index_count = (int)index_count;
    out.decoded_bytes = data.size();
    out.valid = true;
    return out;
}

Vector<EDF6FieldRenderBridge::MaterialSpec> build_material_specs(const FileInfo &p_file) {
    Vector<EDF6FieldRenderBridge::MaterialSpec> out;
    if (!p_file.valid) {
        return out;
    }
    if (out.resize(p_file.materials.size()) != OK) {
        return out;
    }
    for (int i = 0; i < p_file.materials.size(); i++) {
        const SourceMaterial &src = p_file.materials[i];
        EDF6FieldRenderBridge::MaterialSpec dst;
        dst.paint_mode = src.raw_paint_mode == 3 ? 2 : (int)src.raw_paint_mode;
        dst.correction = src.correction;
        for (int pair = 0; pair < 3; pair++) {
            // EDF6's terrain material packing treats color index -1 in
            // secondary projection sets as "reuse set 0" for the entire set:
            // primary/secondary/normal layers and both orientation indices.
            // Keep primary-set invalid indices fail-closed in the shader path.
            if (pair > 0 && src.color_indices[pair] == -1) {
                dst.color_orientation[pair] = dst.color_orientation[0];
                dst.multiplier_orientation[pair] = dst.multiplier_orientation[0];
                dst.color_slice[pair] = dst.color_slice[0];
                dst.multiplier_slice[pair] = dst.multiplier_slice[0];
                dst.normal_slice[pair] = dst.normal_slice[0];
                continue;
            }
            dst.color_orientation[pair] = src.orientation_pairs[pair].x;
            dst.multiplier_orientation[pair] = src.orientation_pairs[pair].y;
            dst.color_slice[pair] = src.color_indices[pair];
            dst.multiplier_slice[pair] = src.multiplier_indices[pair];
            dst.normal_slice[pair] = src.normal_indices[pair];
        }
        out.write[i] = dst;
    }
    return out;
}

int get_normal_path_variant(const FileInfo &p_file, const DecodedLeaf &p_leaf, String *r_error) {
    if (!p_file.valid || !p_leaf.valid || p_leaf.config_index >= (uint32_t)p_file.shader_configs.size()) {
        if (r_error) {
            *r_error = "FMB leaf shader config index is invalid.";
        }
        return -1;
    }
    const uint32_t axis3 = p_file.shader_configs[p_leaf.config_index].value[2];
    if (axis3 > 2) {
        if (r_error) {
            *r_error = "FMB shader config row[2] is outside the proven axis3 range 0..2.";
        }
        return -1;
    }
    return (int)axis3;
}

} // namespace EDF6FmbCore
