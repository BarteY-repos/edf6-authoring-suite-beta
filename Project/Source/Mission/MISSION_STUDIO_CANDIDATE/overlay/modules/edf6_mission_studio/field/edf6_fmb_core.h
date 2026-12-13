#pragma once

#include "core/math/vector2.h"
#include "core/math/vector2i.h"
#include "core/math/vector3.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"

#include "edf6_field_render_bridge.h"

namespace EDF6FmbCore {

static constexpr int FMB_HEADER_BYTES = 0x2C;
static constexpr int WRAPPER_HEADER_BYTES = 0x24;
static constexpr int LEAF_VERTEX_STRIDE_BYTES = 0x18;
static constexpr int SOURCE_MATERIAL_STRIDE_BYTES = 0x50;
static constexpr int SOURCE_ORIENTATION_STRIDE_BYTES = 0x20;
static constexpr int SHADER_CONFIG_DWORDS = 7;
static constexpr int SHADER_CONFIG_BYTES = 0x1C;

struct SourceMaterial {
    Vector2i orientation_pairs[3];
    uint32_t raw_paint_mode = 0;
    int color_indices[3] = { 0, 0, 0 };
    int multiplier_indices[3] = { 0, 0, 0 };
    int normal_indices[3] = { 0, 0, 0 };
    real_t correction = (real_t)0.0;
    Vector3 aux;
};

struct SourceOrientation {
    Vector3 euler_degrees;
    Vector3 scale;
    Vector2 offset;
};

struct ShaderConfigRow {
    uint32_t value[SHADER_CONFIG_DWORDS] = { 0, 0, 0, 0, 0, 0, 0 };
};

struct WrapperRecord {
    int directory_index = -1;
    uint32_t offset = 0;
    uint32_t compressed_size = 0;
    Vector3 center;
    Vector3 extents;
};

struct FileInfo {
    uint32_t version = 0;
    uint32_t directory_count = 0;
    uint32_t max_decoded_wrapper_size = 0;
    Vector<WrapperRecord> wrappers;
    Vector<SourceMaterial> materials;
    Vector<SourceOrientation> orientations;
    Vector<ShaderConfigRow> shader_configs;
    bool valid = false;
    String error;
};

struct DecodedLeaf {
    Vector<Vector3> vertices;
    Vector<Vector3> normals;
    Vector<int> indices;
    Vector2 mass_size;
    Vector2i mass_divisions;
    Vector2 mass_origin;
    Vector<uint8_t> mass_records;
    Vector<uint8_t> material_id_lists;
    uint32_t local_material_width = 0;
    uint32_t shader_profile = 0;
    uint32_t config_index = 0;
    int triangle_count = 0;
    int vertex_count = 0;
    int index_count = 0;
    int decoded_bytes = 0;
    bool valid = false;
    String error;
};

FileInfo parse_file(const Vector<uint8_t> &p_data);
DecodedLeaf decode_wrapper(const Vector<uint8_t> &p_fmb_data, const WrapperRecord &p_wrapper);
Vector<EDF6FieldRenderBridge::MaterialSpec> build_material_specs(const FileInfo &p_file);
int get_normal_path_variant(const FileInfo &p_file, const DecodedLeaf &p_leaf, String *r_error = nullptr);

} // namespace EDF6FmbCore
