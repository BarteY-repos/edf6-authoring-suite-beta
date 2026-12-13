"""Independent geometric mass-property reconstruction for compact MAD convexes.

This module intentionally stops before Havok's hkPackedVector3 byte codec.  It
computes the authoritative geometric quantities needed by the target F100 cache
from the normalized convex hull: volume, mass, center of mass, inertia tensor,
principal inertias, and a major-axis quaternion.

No Havok SDK implementation code or native EDF6 object bytes are embedded.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from compact_collision import ConvexHull, Vec3

Mat3 = tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
Quat = tuple[float, float, float, float]


@dataclass(frozen=True)
class GeometricMassProperties:
    center_of_mass: Vec3
    inertia_tensor: Mat3
    principal_inertia: Vec3
    major_axis_space: Quat
    mass: float
    volume: float
    density: float


def _det3(a: Vec3, b: Vec3, c: Vec3) -> float:
    return (
        a[0] * (b[1] * c[2] - b[2] * c[1])
        - a[1] * (b[0] * c[2] - b[2] * c[0])
        + a[2] * (b[0] * c[1] - b[1] * c[0])
    )


def _matrix_to_quaternion(m: Sequence[Sequence[float]]) -> Quat:
    """Convert a right-handed orthonormal 3x3 matrix to x,y,z,w quaternion."""
    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]
    tr = m00 + m11 + m22
    if tr > 0.0:
        s = math.sqrt(max(0.0, tr + 1.0)) * 2.0
        w = 0.25 * s
        x = (m21 - m12) / s
        y = (m02 - m20) / s
        z = (m10 - m01) / s
    elif m00 >= m11 and m00 >= m22:
        s = math.sqrt(max(0.0, 1.0 + m00 - m11 - m22)) * 2.0
        x = 0.25 * s
        y = (m01 + m10) / s
        z = (m02 + m20) / s
        w = (m21 - m12) / s
    elif m11 >= m22:
        s = math.sqrt(max(0.0, 1.0 + m11 - m00 - m22)) * 2.0
        x = (m01 + m10) / s
        y = 0.25 * s
        z = (m12 + m21) / s
        w = (m02 - m20) / s
    else:
        s = math.sqrt(max(0.0, 1.0 + m22 - m00 - m11)) * 2.0
        x = (m02 + m20) / s
        y = (m12 + m21) / s
        z = 0.25 * s
        w = (m10 - m01) / s
    qn = math.sqrt(x*x + y*y + z*z + w*w)
    if qn == 0.0:
        return (0.0, 0.0, 0.0, 1.0)
    q = (x/qn, y/qn, z/qn, w/qn)
    # q and -q encode the same rotation; make the representation deterministic.
    if q[3] < 0.0 or (q[3] == 0.0 and next((v for v in q[:3] if v != 0.0), 0.0) < 0.0):
        q = tuple(-v for v in q)  # type: ignore[assignment]
    return q  # type: ignore[return-value]


def _jacobi_symmetric_3x3(a: Mat3, eps: float = 1e-13, sweeps: int = 32) -> tuple[Vec3, Mat3]:
    """Eigen-decompose a real symmetric 3x3 matrix without third-party deps.

    Returns eigenvalues and a matrix whose *columns* are corresponding
    eigenvectors.  Eigenpairs are sorted ascending by eigenvalue, then the basis
    is made right-handed and sign-canonicalized for deterministic serialization.
    """
    A = [list(row) for row in a]
    V = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for _ in range(sweeps):
        p, q = max(((0, 1), (0, 2), (1, 2)), key=lambda pq: abs(A[pq[0]][pq[1]]))
        apq = A[p][q]
        if abs(apq) <= eps * max(1.0, abs(A[p][p]), abs(A[q][q])):
            break
        tau = (A[q][q] - A[p][p]) / (2.0 * apq)
        t = math.copysign(1.0 / (abs(tau) + math.sqrt(1.0 + tau*tau)), tau) if tau != 0.0 else 1.0
        c = 1.0 / math.sqrt(1.0 + t*t)
        s = t * c
        app, aqq = A[p][p], A[q][q]
        A[p][p] = app - t * apq
        A[q][q] = aqq + t * apq
        A[p][q] = A[q][p] = 0.0
        for r in range(3):
            if r == p or r == q:
                continue
            arp, arq = A[r][p], A[r][q]
            A[r][p] = A[p][r] = c * arp - s * arq
            A[r][q] = A[q][r] = s * arp + c * arq
        for r in range(3):
            vrp, vrq = V[r][p], V[r][q]
            V[r][p] = c * vrp - s * vrq
            V[r][q] = s * vrp + c * vrq

    pairs = [(A[i][i], [V[r][i] for r in range(3)]) for i in range(3)]
    pairs.sort(key=lambda x: x[0])
    vals = [p[0] for p in pairs]
    cols = [p[1] for p in pairs]

    # Canonicalize each axis sign by making its largest-magnitude component +.
    for c in cols:
        k = max(range(3), key=lambda i: abs(c[i]))
        if c[k] < 0.0:
            for i in range(3):
                c[i] = -c[i]

    def cross(u, v):
        return [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
    handed = sum(cross(cols[0], cols[1])[i] * cols[2][i] for i in range(3))
    if handed < 0.0:
        for i in range(3):
            cols[2][i] = -cols[2][i]

    mat: Mat3 = (
        (cols[0][0], cols[1][0], cols[2][0]),
        (cols[0][1], cols[1][1], cols[2][1]),
        (cols[0][2], cols[1][2], cols[2][2]),
    )
    return (vals[0], vals[1], vals[2]), mat


def convex_polyhedron_mass_properties(hull: ConvexHull, density: float = 1000.0) -> GeometricMassProperties:
    """Integrate uniform-density mass properties over the polygonal hull core.

    Faces are fan-triangulated and integrated as signed tetrahedra around an
    interior reference point (the mean of hull vertices).  This makes the
    calculation stable even when the world origin lies outside the shape.

    The calculation covers the polygonal core only.  A non-zero hknp convex
    radius can add a rounded shell in Havok's constructor semantics; until that
    exact rule is proven, callers must not claim byte-identical F100 parity for
    rounded shapes from this function alone.
    """
    hull.validate()
    if not math.isfinite(density) or density <= 0.0:
        raise ValueError('density must be finite and positive')
    ref = (
        sum(v[0] for v in hull.vertices) / len(hull.vertices),
        sum(v[1] for v in hull.vertices) / len(hull.vertices),
        sum(v[2] for v in hull.vertices) / len(hull.vertices),
    )

    vol = 0.0
    mx = my = mz = 0.0
    xx = yy = zz = xy = xz = yz = 0.0

    for face in hull.faces:
        ids = face.indices
        a0w = hull.vertices[ids[0]]
        for k in range(1, len(ids) - 1):
            bw = hull.vertices[ids[k]]
            cw = hull.vertices[ids[k + 1]]
            a = (a0w[0]-ref[0], a0w[1]-ref[1], a0w[2]-ref[2])
            b = (bw[0]-ref[0], bw[1]-ref[1], bw[2]-ref[2])
            c = (cw[0]-ref[0], cw[1]-ref[1], cw[2]-ref[2])
            v = _det3(a, b, c) / 6.0
            vol += v
            mx += v * (a[0] + b[0] + c[0]) / 4.0
            my += v * (a[1] + b[1] + c[1]) / 4.0
            mz += v * (a[2] + b[2] + c[2]) / 4.0

            def second(i: int) -> float:
                ai, bi, ci = a[i], b[i], c[i]
                return v * (ai*ai + bi*bi + ci*ci + ai*bi + ai*ci + bi*ci) / 10.0

            def mixed(i: int, j: int) -> float:
                ai, bi, ci = a[i], b[i], c[i]
                aj, bj, cj = a[j], b[j], c[j]
                return v * (
                    2.0*(ai*aj + bi*bj + ci*cj)
                    + ai*bj + aj*bi + ai*cj + aj*ci + bi*cj + bj*ci
                ) / 20.0

            xx += second(0); yy += second(1); zz += second(2)
            xy += mixed(0, 1); xz += mixed(0, 2); yz += mixed(1, 2)

    if abs(vol) <= 1e-12:
        raise ValueError('convex hull has zero volume')
    if vol < 0.0:
        vol, mx, my, mz = (-vol, -mx, -my, -mz)
        xx, yy, zz, xy, xz, yz = (-xx, -yy, -zz, -xy, -xz, -yz)

    local_com = (mx/vol, my/vol, mz/vol)
    com = (local_com[0] + ref[0], local_com[1] + ref[1], local_com[2] + ref[2])
    mass = vol * density

    # Inertia about reference-origin from volume moments, then shift to COM.
    Ixx = density * (yy + zz)
    Iyy = density * (xx + zz)
    Izz = density * (xx + yy)
    Ixy = -density * xy
    Ixz = -density * xz
    Iyz = -density * yz
    cx, cy, cz = local_com
    Ixx -= mass * (cy*cy + cz*cz)
    Iyy -= mass * (cx*cx + cz*cz)
    Izz -= mass * (cx*cx + cy*cy)
    Ixy += mass * cx * cy
    Ixz += mass * cx * cz
    Iyz += mass * cy * cz
    tensor: Mat3 = ((Ixx, Ixy, Ixz), (Ixy, Iyy, Iyz), (Ixz, Iyz, Izz))

    vals, basis = _jacobi_symmetric_3x3(tensor)
    # Clamp tiny negative eigenvalues from floating-point cancellation only.
    scale = max(1.0, max(abs(x) for x in vals))
    vals = tuple(0.0 if -1e-10*scale < x < 0.0 else x for x in vals)  # type: ignore[assignment]
    if any(x < 0.0 for x in vals):
        raise ValueError(f'negative principal inertia: {vals}')
    quat = _matrix_to_quaternion(basis)
    return GeometricMassProperties(
        center_of_mass=com,
        inertia_tensor=tensor,
        principal_inertia=vals,  # type: ignore[arg-type]
        major_axis_space=quat,
        mass=mass,
        volume=vol,
        density=float(density),
    )


def combine_mass_properties(parts: Sequence[GeometricMassProperties]) -> GeometricMassProperties:
    """Combine already-scaled child mass properties into one compound cache.

    Child inertia tensors are assumed to already contain the target per-shape
    inertia factor (1.5 for the current EDF6 compact-shape profile).  The
    parallel-axis contribution is physical geometry and is therefore added
    *without* applying that factor again.  Paired EUROPE multi-child compounds
    strongly match this convention.
    """
    parts = tuple(parts)
    if not parts:
        raise ValueError('need at least one child mass property')
    total_mass = sum(float(p.mass) for p in parts)
    total_volume = sum(float(p.volume) for p in parts)
    if not math.isfinite(total_mass) or total_mass <= 0.0:
        raise ValueError('combined mass must be finite and positive')
    if not math.isfinite(total_volume) or total_volume <= 0.0:
        raise ValueError('combined volume must be finite and positive')
    com = tuple(
        sum(float(p.mass) * float(p.center_of_mass[k]) for p in parts) / total_mass
        for k in range(3)
    )
    T = [[0.0, 0.0, 0.0] for _ in range(3)]
    for p in parts:
        m = float(p.mass)
        d = tuple(float(p.center_of_mass[k]) - com[k] for k in range(3))
        d2 = d[0]*d[0] + d[1]*d[1] + d[2]*d[2]
        for i in range(3):
            for j in range(3):
                parallel = m * ((d2 if i == j else 0.0) - d[i] * d[j])
                T[i][j] += float(p.inertia_tensor[i][j]) + parallel
    tensor: Mat3 = (tuple(T[0]), tuple(T[1]), tuple(T[2]))  # type: ignore[assignment]
    vals, basis = _jacobi_symmetric_3x3(tensor)
    scale = max(1.0, max(abs(x) for x in vals))
    vals = tuple(0.0 if -1e-10*scale < x < 0.0 else x for x in vals)  # type: ignore[assignment]
    if any(x < 0.0 for x in vals):
        raise ValueError(f'negative combined principal inertia: {vals}')
    quat = _matrix_to_quaternion(basis)
    return GeometricMassProperties(
        center_of_mass=com,  # type: ignore[arg-type]
        inertia_tensor=tensor,
        principal_inertia=vals,  # type: ignore[arg-type]
        major_axis_space=quat,
        mass=total_mass,
        volume=total_volume,
        density=total_mass / total_volume,
    )
