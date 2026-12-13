#include "edf6_field_render_contract.h"

#include "core/math/math_funcs.h"

namespace EDF6FieldRenderContract {

GridSample compute_grid_sample(const Vector3 &p_local_pos, const Vector2 &p_mass_origin, const Vector2 &p_mass_size_xz, const Vector2i &p_divide_count_xz) {
    GridSample out;
    if (p_mass_size_xz.x == 0.0 || p_mass_size_xz.y == 0.0 || p_divide_count_xz.x <= 0 || p_divide_count_xz.y <= 0) {
        return out;
    }

    const Vector2 local_xz(p_local_pos.x, p_local_pos.z);
    const Vector2 q = (local_xz - p_mass_origin) / p_mass_size_xz;
    // Reject NaN/Inf before converting floating coordinates to integers.
    if (!Math::is_finite(q.x) || !Math::is_finite(q.y)) {
        return out;
    }

    // HLSL int2(q) truncates toward zero before the Mass cell is clamped.
    // Bound in floating-point first to avoid out-of-range integer casts.
    // Compare in double so the int32 maximum remains exact with real_t=float.
    const auto bounded_cell = [](real_t p_coord, int p_count) -> int {
        if (p_coord <= (real_t)0.0) {
            return 0;
        }
        if ((double)p_coord >= (double)(p_count - 1)) {
            return p_count - 1;
        }
        return (int)p_coord;
    };
    const int cx = bounded_cell(q.x, p_divide_count_xz.x);
    const int cz = bounded_cell(q.y, p_divide_count_xz.y);

    out.cell = Vector2i(cx, cz);
    // HLSL frac(q) subtracts floor(q), not the truncated cell coordinate.
    out.fraction = Vector2(q.x - Math::floor(q.x), q.y - Math::floor(q.y));
    out.mass_index = (int64_t)cz * (int64_t)p_divide_count_xz.x + (int64_t)cx;
    out.valid = true;
    return out;
}

Vector4 bilinear_weights(const Vector4 &p_x0z0, const Vector4 &p_x1z0, const Vector4 &p_x0z1, const Vector4 &p_x1z1, const Vector2 &p_fraction) {
    const Vector4 z0 = p_x0z0 + (p_x1z0 - p_x0z0) * p_fraction.x;
    const Vector4 z1 = p_x0z1 + (p_x1z1 - p_x0z1) * p_fraction.x;
    return z0 + (z1 - z0) * p_fraction.y;
}

Vector<real_t> projection_weights(const Vector3 &p_surface_normal, const Vector<Vector3> &p_projection_axes, real_t p_correction) {
    Vector<real_t> out;
    // An allocation failure must not leave an undersized output followed by
    // indexed writes. The public helper represents an unavailable result as
    // an empty vector, consistent with its zero-axis result.
    if (out.resize(p_projection_axes.size()) != OK) {
        return Vector<real_t>();
    }
    if (p_projection_axes.is_empty()) {
        return out;
    }

    const Vector3 n = p_surface_normal.normalized();
    real_t sum = 0.0;
    for (int i = 0; i < p_projection_axes.size(); i++) {
        // Exact DX11 mode1/mode2 behavior: orientation rows are consumed as-is.
        // They are NOT normalized here, correction is NOT clamped, and the
        // dot-product floor is 1e-5.
        const real_t raw = MAX((real_t)0.00001, Math::abs(n.dot(p_projection_axes[i])));
        const real_t w = Math::pow(raw, p_correction);
        out.write[i] = w;
        sum += w;
    }
    if (sum > 0.0) {
        for (int i = 0; i < out.size(); i++) {
            out.write[i] /= sum;
        }
    }
    return out;
}

Vector3 combine_planar_color_pair(const Vector3 &p_base_rgb, const Vector3 &p_multiplier_rgb) {
    return Vector3(
            p_base_rgb.x * p_multiplier_rgb.x,
            p_base_rgb.y * p_multiplier_rgb.y,
            p_base_rgb.z * p_multiplier_rgb.z);
}

Vector3 decode_field_normal_sample(const Vector4 &p_sample_rgba) {
    // Native primary PS: SAMPLE r3.xyz,...,t1.xywz,... followed by
    // MUL r3.x,r3.z,r3.x. The resource swizzle maps r3.z <- texture A.
    // Earlier R4 code incorrectly interpreted r3.z as the blue channel.
    const real_t nx = (real_t)2.0 * (p_sample_rgba.x * p_sample_rgba.w - (real_t)0.5);
    const real_t ny = (real_t)-2.0 * (p_sample_rgba.y - (real_t)0.5);
    const real_t nz_sq = MAX((real_t)0.00001, (real_t)1.0 - nx * nx - ny * ny);
    return Vector3(nx, ny, Math::sqrt(nz_sq));
}

real_t normal_distance_transition_factor(real_t p_view_position_z) {
    // Exact native axis3=1 tail: (abs(VIEW_POSITION.z) - 100) / 100.
    // Deliberately no clamp/saturate.
    return (Math::abs(p_view_position_z) - NORMAL_INTERPOLATION_START) / NORMAL_INTERPOLATION_WIDTH;
}

Vector3 axis3_mode1_normal_transition(const Vector3 &p_sampled_normal, const Vector3 &p_geometry_normal, real_t p_view_position_z) {
    const Vector3 geometry_normal = p_geometry_normal.normalized();
    const real_t factor = normal_distance_transition_factor(p_view_position_z);
    return p_sampled_normal + (geometry_normal - p_sampled_normal) * factor;
}

} // namespace EDF6FieldRenderContract

