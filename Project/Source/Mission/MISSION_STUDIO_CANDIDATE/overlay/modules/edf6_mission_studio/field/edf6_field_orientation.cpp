#include "edf6_field_orientation.h"

#include "core/math/math_funcs.h"

#include <math.h>

namespace EDF6FieldOrientation {

static constexpr double EDF6_PI_AS_DOUBLE = 3.1415927410125732;
static constexpr double EDF6_DEGREES_PER_TURN_HALF = 180.0;

static _FORCE_INLINE_ float _native_radians(real_t p_degrees) {
    // Canonical loader: f32 -> f64, /180.0, *3.1415927410125732,
    // then cvtpd2ps before the imported sinf/cosf calls.
    const float source_f32 = (float)p_degrees;
    return (float)(((double)source_f32 / EDF6_DEGREES_PER_TURN_HALF) * EDF6_PI_AS_DOUBLE);
}

BuildResult build_gpu_rows(const Vector<EDF6FmbCore::SourceOrientation> &p_source) {
    BuildResult out;
    if (p_source.is_empty()) {
        out.error = "Field Orientation conversion requires at least one source record.";
        return out;
    }

    if (out.rows.resize(p_source.size()) != OK) {
        out.error = "Field Orientation GPU-row allocation failed.";
        return out;
    }
    for (int i = 0; i < p_source.size(); i++) {
        const EDF6FmbCore::SourceOrientation &src = p_source[i];
        const float scale_x = (float)src.scale.x;
        const float scale_y = (float)src.scale.y;
        const float scale_z = (float)src.scale.z;
        if (!Math::is_finite(scale_x) || !Math::is_finite(scale_y) || !Math::is_finite(scale_z) || scale_x == 0.0f || scale_y == 0.0f || scale_z == 0.0f) {
            out.error = "Field source Orientation has a non-finite or zero scale; native reciprocal projection would be invalid.";
            out.rows.clear();
            return out;
        }

        const float x = _native_radians(src.euler_degrees.x);
        const float y = _native_radians(src.euler_degrees.y);
        const float z = _native_radians(src.euler_degrees.z);
        const float sx = sinf(x);
        const float cx = cosf(x);
        const float sy = sinf(y);
        const float cy = cosf(y);
        const float sz = sinf(z);
        const float cz = cosf(z);

        // Canonical loader composes Rx * Ry * Rz using row vectors and
        // right multiplication. Keep the stages explicit to retain native
        // single-precision operation ordering instead of collapsing to a
        // different Euler helper convention.
        float r0x = 1.0f;
        float r0y = 0.0f;
        float r0z = 0.0f;
        float r1x = 0.0f;
        float r1y = cx;
        float r1z = sx;
        float r2x = 0.0f;
        float r2y = -sx;
        float r2z = cx;

        // Right-multiply by Ry.
        {
            const float n0x = r0x * cy + r0z * sy;
            const float n0z = -r0x * sy + r0z * cy;
            const float n1x = r1x * cy + r1z * sy;
            const float n1z = -r1x * sy + r1z * cy;
            const float n2x = r2x * cy + r2z * sy;
            const float n2z = -r2x * sy + r2z * cy;
            r0x = n0x;
            r0z = n0z;
            r1x = n1x;
            r1z = n1z;
            r2x = n2x;
            r2z = n2z;
        }

        // Right-multiply by Rz. z components are unchanged.
        {
            const float n0x = r0x * cz - r0y * sz;
            const float n0y = r0x * sz + r0y * cz;
            const float n1x = r1x * cz - r1y * sz;
            const float n1y = r1x * sz + r1y * cz;
            const float n2x = r2x * cz - r2y * sz;
            const float n2y = r2x * sz + r2y * cz;
            r0x = n0x;
            r0y = n0y;
            r1x = n1x;
            r1y = n1y;
            r2x = n2x;
            r2y = n2y;
        }

        // 0x18010D453/460/482 use scalar float reciprocal scale. The loader
        // assembles rows, applies its EDF projection sign basis, then performs
        // a full 4x4 transpose before the 0x40-byte GPU store.
        const float inv_x = 1.0f / scale_x;
        const float inv_y = 1.0f / scale_y;
        const float inv_z = 1.0f / scale_z;
        const float ox = (float)src.offset.x;
        const float oy = (float)src.offset.y;

        EDF6FieldRenderBridge::OrientationRows dst;
        dst.row0 = Vector4(-r0x * inv_x, +r1x * inv_x, -r2x * inv_x, ox * inv_x);
        dst.row1 = Vector4(-r0y * inv_y, +r1y * inv_y, -r2y * inv_y, oy * inv_y);
        dst.row2 = Vector4(-r0z * inv_z, +r1z * inv_z, -r2z * inv_z, 0.0f);
        out.rows.write[i] = dst;
    }

    out.valid = true;
    return out;
}

} // namespace EDF6FieldOrientation
