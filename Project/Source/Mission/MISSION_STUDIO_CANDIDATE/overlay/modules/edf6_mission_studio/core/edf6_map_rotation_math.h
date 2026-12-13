#pragma once

// Independent, testable MAPB orientation calculation (no Godot dependencies).
// The EDF row-vector rotation, transposed for Godot column-vector convention,
// is Rz(z) * Ry(y) * Rx(x). This header does not change EDF axis handedness.
#include <cmath>

namespace EDF6MapRotation {
struct Columns {
    double x[3];
    double y[3];
    double z[3];
};

struct Degrees {
    double rx;
    double ry;
    double rz;
};

inline Columns columns_from_degrees(double rx, double ry, double rz) {
    constexpr double radians = 3.14159265358979323846264338327950288 / 180.0;
    const double sa = std::sin(rx * radians);
    const double ca = std::cos(rx * radians);
    const double sb = std::sin(ry * radians);
    const double cb = std::cos(ry * radians);
    const double sc = std::sin(rz * radians);
    const double cc = std::cos(rz * radians);
    return {
        { cb * cc, cb * sc, -sb },
        { sa * sb * cc - ca * sc, sa * sb * sc + ca * cc, sa * cb },
        { ca * sb * cc + sa * sc, ca * sb * sc - sa * cc, ca * cb }
    };
}

// NAT-09.4: invert the SAME EDF->Godot basis used above, preserving the
// equivalent Euler branch closest to the original MAPB angles. This is not a
// gizmo or new transform state; it is the bounded export projection only.
// Singular rotations must be retained verbatim when unchanged by the caller,
// otherwise this inverse rejects them rather than choosing an arbitrary spin.
inline bool is_rigid_basis(const Columns &p_basis) {
    const double *axis[3] = {p_basis.x, p_basis.y, p_basis.z};
    for (int a = 0; a < 3; ++a) {
        for (int k = 0; k < 3; ++k) {
            if (!std::isfinite(axis[a][k])) return false;
        }
        for (int b = 0; b < 3; ++b) {
            double dot = 0;
            for (int k = 0; k < 3; ++k) dot += axis[a][k] * axis[b][k];
            if (std::fabs(dot - (a == b ? 1.0 : 0.0)) > 0.00001) return false;
        }
    }
    const double det =
            (p_basis.x[1] * p_basis.y[2] - p_basis.x[2] * p_basis.y[1]) * p_basis.z[0] +
            (p_basis.x[2] * p_basis.y[0] - p_basis.x[0] * p_basis.y[2]) * p_basis.z[1] +
            (p_basis.x[0] * p_basis.y[1] - p_basis.x[1] * p_basis.y[0]) * p_basis.z[2];
    return std::fabs(det - 1.0) <= 0.00001;
}

inline bool degrees_from_columns_near(const Columns &p_basis, const Degrees &p_original, Degrees &r_result) {
    if (!is_rigid_basis(p_basis)) return false;
    constexpr double pi = 3.14159265358979323846264338327950288;
    constexpr double degrees = 180.0 / pi;
    const double cy = std::hypot(p_basis.x[0], p_basis.x[1]);
    if (cy < 0.000001) return false;
    const Degrees principal = {
        std::atan2(p_basis.y[2], p_basis.z[2]) * degrees,
        std::atan2(-p_basis.x[2], cy) * degrees,
        std::atan2(p_basis.x[1], p_basis.x[0]) * degrees
    };
    const Degrees alternate = {
        principal.rx + 180.0, 180.0 - principal.ry, principal.rz + 180.0
    };
    const double original[3] = {p_original.rx, p_original.ry, p_original.rz};
    Degrees best{};
    double best_cost = 1e300;
    const Degrees candidates[2] = {principal, alternate};
    for (const Degrees &candidate : candidates) {
        const double angles[3] = {candidate.rx, candidate.ry, candidate.rz};
        double adjusted[3] = {};
        double cost = 0;
        for (int k = 0; k < 3; ++k) {
            if (!std::isfinite(original[k])) return false;
            adjusted[k] = original[k] + std::remainder(angles[k] - original[k], 360.0);
            const double delta = adjusted[k] - original[k];
            cost += delta * delta;
        }
        if (cost < best_cost) {
            best_cost = cost;
            best = {adjusted[0], adjusted[1], adjusted[2]};
        }
    }
    const Columns reconstructed = columns_from_degrees(best.rx, best.ry, best.rz);
    const double *out[3] = {reconstructed.x, reconstructed.y, reconstructed.z};
    const double *axis[3] = {p_basis.x, p_basis.y, p_basis.z};
    for (int a = 0; a < 3; ++a) for (int k = 0; k < 3; ++k) {
        if (std::fabs(out[a][k] - axis[a][k]) > 0.0001) return false;
    }
    r_result = best;
    return true;
}
} // namespace EDF6MapRotation
