#pragma once

#include "core/math/vector2.h"
#include "core/math/vector2i.h"
#include "core/math/vector3.h"
#include "core/math/vector4.h"
#include "core/templates/vector.h"

namespace EDF6FieldRenderContract {

struct GridSample {
    Vector2i cell;
    Vector2 fraction;
    int64_t mass_index = -1;
    bool valid = false;
};

// Binary/shader-proven FMB FieldRender ABI constants.
static constexpr int MASS_STRIDE_BYTES = 0x50;
static constexpr int MATERIAL_ID_LIST_STRIDE_BYTES = 0x10;
static constexpr int MATERIAL_GPU_STRIDE_BYTES = 0x50;
static constexpr int ORIENTATION_GPU_STRIDE_BYTES = 0x40;
static constexpr int MAX_LOCAL_MATERIAL_SLOTS = 12;

// Canonical EDF.dll-proven FieldRender D3D11 sampler state. Raw numeric values
// are retained here so this cross-platform Godot module does not depend on
// D3D11 headers; comments name the corresponding D3D11 enums.
static constexpr int SAMPLER_FILTER_MIN_MAG_MIP_LINEAR = 0x15; // D3D11_FILTER_MIN_MAG_MIP_LINEAR
static constexpr int SAMPLER_ADDRESS_WRAP = 1; // D3D11_TEXTURE_ADDRESS_WRAP
static constexpr real_t SAMPLER_MIP_LOD_BIAS = (real_t)0.0;
static constexpr int SAMPLER_MAX_ANISOTROPY_FIELD = 4;
static constexpr int SAMPLER_COMPARISON_NEVER = 1; // D3D11_COMPARISON_NEVER
static constexpr real_t NORMAL_INTERPOLATION_START = (real_t)100.0;
static constexpr real_t NORMAL_INTERPOLATION_WIDTH = (real_t)100.0;

// Exact native Field deferred material outputs. Proven across all 315 primary
// MAP_FIELD_RENDER pixel shaders and mapped through SND_BRDF_MAP_COMMON RDEF.
static constexpr real_t GBUFFER_METALLIC = (real_t)0.0;
static constexpr real_t GBUFFER_ROUGHNESS = (real_t)0.980133056640625; // float bits 0x3F7AEA00
static constexpr real_t GBUFFER_SPECULAR = (real_t)0.0;

enum NormalPathVariant {
    NORMAL_PATH_SAMPLED = 0,
    NORMAL_PATH_DISTANCE_TO_GEOMETRY = 1,
    NORMAL_PATH_GEOMETRY = 2,
};

GridSample compute_grid_sample(const Vector3 &p_local_pos, const Vector2 &p_mass_origin, const Vector2 &p_mass_size_xz, const Vector2i &p_divide_count_xz);
Vector4 bilinear_weights(const Vector4 &p_x0z0, const Vector4 &p_x1z0, const Vector4 &p_x0z1, const Vector4 &p_x1z1, const Vector2 &p_fraction);
Vector<real_t> projection_weights(const Vector3 &p_surface_normal, const Vector<Vector3> &p_projection_axes, real_t p_correction);

// Real-DX11 primary-PS proven helpers. The MAP_FIELD_RENDER1_1_14_0 normal
// sample has t1.xywz resource swizzle, so output register z holds texture A.
// Keep all four logical RGBA channels here to prevent the old R*B error.
Vector3 combine_planar_color_pair(const Vector3 &p_base_rgb, const Vector3 &p_multiplier_rgb);
Vector3 decode_field_normal_sample(const Vector4 &p_sample_rgba);

// Exact axis3=1 PS tail. VIEW_POSITION.z is used as absolute view-space depth.
// The native shader does not clamp/saturate the factor and does not renormalize
// after this final interpolation before applying g_world_matrix.
real_t normal_distance_transition_factor(real_t p_view_position_z);
Vector3 axis3_mode1_normal_transition(const Vector3 &p_sampled_normal, const Vector3 &p_geometry_normal, real_t p_view_position_z);

// The fourth MAP_FIELD_RENDER filename component is config-row DWORD2 and
// selects the three NormalPathVariant behaviors above. The original symbolic
// engine enum name is unknown and intentionally not invented.

} // namespace EDF6FieldRenderContract
