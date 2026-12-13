#pragma once

#include "core/math/vector2i.h"
#include "core/math/vector4.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"
#include "scene/resources/material.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/shader.h"

namespace EDF6FieldRenderBridge {

struct LocalSlotTransport {
    Vector2i divisions;
    int id_width = 0;
    int id_height = 0;
    int weight_width = 0;
    int weight_height = 0;
    Vector<uint8_t> material_id_rgba[3];
    Vector<uint8_t> weight_rgba[3];
    bool valid = false;
    String error;
};

struct OrientationRows {
    Vector4 row0;
    Vector4 row1;
    Vector4 row2;
};

struct MaterialSpec {
    int paint_mode = 0;
    real_t correction = (real_t)6.0;
    int color_orientation[3] = { 0, 0, 0 };
    int multiplier_orientation[3] = { 0, 0, 0 };
    int color_slice[3] = { 0, 0, 0 };
    int multiplier_slice[3] = { 0, 0, 0 };
    int normal_slice[3] = { 0, 0, 0 };
};

enum ColorTransferMode {
    COLOR_TRANSFER_UNKNOWN = 0,
    COLOR_TRANSFER_LINEAR = 1,
    COLOR_TRANSFER_SRGB = 2,
};

struct ShaderBuildResult {
    String source;
    bool requires_normal_array = false;
    bool valid = false;
    String error;
};

struct MaterialBuildResult {
    Ref<ShaderMaterial> material;
    Vector<Ref<ImageTexture>> id_textures;
    Vector<Ref<ImageTexture>> weight_textures;
    bool valid = false;
    String error;
};

// Converts native Mass + MaterialIDList records into a Godot-friendly transport
// without collapsing local slots into global-material channels.
//
// material_id_rgba[0..2]: one texel per Mass cell, 12 local IDs total.
// weight_rgba[0..2]: 2x2 texels per Mass cell, one texel for each independent
// native Mass corner, 12 local byte weights total per corner.
LocalSlotTransport build_local_slot_transport(const Vector<uint8_t> &p_mass_records, const Vector<uint8_t> &p_material_id_lists, const Vector2i &p_divisions);

// Builds the exact-known FieldRender albedo + normal translation. Deliberately
// does not invent native G-buffer -> Godot roughness/metallic semantics.
ShaderBuildResult build_shader_source(const Vector<MaterialSpec> &p_materials, const Vector<OrientationRows> &p_orientations, int p_normal_path_variant, ColorTransferMode p_color_transfer);

// Binds an already decoded native color/normal Texture2DArray pair and the
// local-slot transport into a ShaderMaterial. The bridge creates only the six
// small RGBA8 data textures; native DDS array decoding remains EDF6 Core work.
// An optional shared Shader allows every FMB leaf with the same shader variant
// to reuse the same compiled program while keeping per-leaf material uniforms.
// The caller must supply a Shader generated from p_shader.source.
MaterialBuildResult build_shader_material(const LocalSlotTransport &p_transport, const ShaderBuildResult &p_shader, const Ref<Texture2DArray> &p_color_array, const Ref<Texture2DArray> &p_normal_array, const Vector2 &p_mass_size, const Vector2 &p_mass_origin, const Ref<Shader> &p_shared_shader = Ref<Shader>());

// A live change of one leaf (paint brush): its ID and weight textures only.
bool update_shader_material(const Ref<ShaderMaterial> &p_material, const LocalSlotTransport &p_transport);

} // namespace EDF6FieldRenderBridge
