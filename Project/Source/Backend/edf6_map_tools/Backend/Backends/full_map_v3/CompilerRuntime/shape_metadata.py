"""Source-derived EDF6 compact-shape metadata for MAD conversion.

This module contains independently reconstructed policies only.  Native EDF6
MADs are validation evidence, never payload/template donors.

F201 policy status:
* compound/body identity is deterministic in paired HEIGEN/EUROPE samples;
* leaf userData == 2 maps to the observed p_material=2 config for compact
  compound children; EDFROOM same-map evidence additionally confirms userData 3
  -> p_material=3 and 0x100 -> p_penetration=1;
* userData 0 uses body identity;
* userData 1/4 have paired evidence that they do NOT deterministically imply a
  material config (many native outputs are name-only/direct shapes).  The
  source-only compact-compound policy therefore preserves body identity for
  these values rather than inventing p_material=1/4;
* BASE502 target evidence confirms userData 0x102 is encoded as
  p_material=2;p_penetration=1 on the corresponding forklift compact child;
* unknown values fail closed.

F100 status:
* target byte codec is independently reconstructed and native-roundtrip tested;
* density=1000 and inertiaFactor=1.5 are paired/reference-backed target defaults;
* radius-aware mass integration approximates the exporter temporary expanded
  hull closely but is not claimed byte-identical to native export.
"""
from __future__ import annotations
from dataclasses import dataclass

from compact_collision import ConvexHull
from havok_packing import pack_compressed_mass_properties
from radius_mass import radius_aware_mass_properties
from mass_properties import GeometricMassProperties, combine_mass_properties


def body_identity(body_name: str, body_ordinal: int) -> str:
    if not body_name or '\x00' in body_name:
        raise ValueError('body_name must be non-empty and contain no NUL')
    if body_ordinal < 0:
        raise ValueError('body_ordinal must be non-negative')
    return '{"name": "' + body_name + '",id=' + str(int(body_ordinal)) + ' }'


@dataclass(frozen=True)
class ChildIdentity:
    text: str
    policy: str
    source_user_data: int


def child_identity(body_name: str, body_ordinal: int, source_user_data: int) -> ChildIdentity:
    u = int(source_user_data)
    if u == 2:
        return ChildIdentity('{"hkConfig": "p_material=2;", "name": ""}',
                             'paired_leaf_userdata_2_material_config', u)
    if u == 3:
        return ChildIdentity('{"hkConfig": "p_material=3;", "name": ""}',
                             'paired_edfroom_userdata_3_material_config', u)
    if u == 0x100:
        return ChildIdentity('{"hkConfig": "p_penetration=1;", "name": ""}',
                             'paired_edfroom_userdata_0x100_penetration1', u)
    if u == 0:
        return ChildIdentity(body_identity(body_name, body_ordinal),
                             'paired_default_body_identity', u)
    if u in (1, 4):
        return ChildIdentity(body_identity(body_name, body_ordinal),
                             'conservative_identity_no_deterministic_material_mapping', u)
    if u == 0x102:
        # Desert forklift holdout, independently confirmed by EDF6 BASE502:
        # the corresponding forklift compact child carries exactly
        # p_material=2;p_penetration=1.  Preserve this observed combination; do
        # not generalize arbitrary userData bitfields from this one case.
        return ChildIdentity('{"hkConfig": "p_material=2;p_penetration=1;", "name": ""}',
                             'paired_base502_userdata_0x102_material2_penetration1', u)
    raise ValueError(f'unresolved hkpShape::userData for F201 policy: {u}')


@dataclass(frozen=True)
class F100Build:
    raw: bytes
    center_of_mass: tuple[float, float, float]
    inertia_tensor: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
    principal_inertia: tuple[float, float, float]
    major_axis_space: tuple[float, float, float, float]
    mass: float
    volume: float
    density: float
    inertia_factor: float
    used_extra_rounding_directions: bool
    model: str = 'independent_radius_aware_surface_approximation'


def _pack_f100_mp(mp: GeometricMassProperties, *, inertia_factor: float, rounded: bool, model: str) -> F100Build:
    raw = pack_compressed_mass_properties(
        mp.center_of_mass, mp.principal_inertia, mp.major_axis_space, mp.mass, mp.volume
    )
    if len(raw) != 32:
        raise AssertionError('F100 packed record must be 32 bytes')
    return F100Build(raw, mp.center_of_mass, mp.inertia_tensor, mp.principal_inertia,
                     mp.major_axis_space, mp.mass, mp.volume, mp.density,
                     float(inertia_factor), bool(rounded), model)


def build_f100(hull: ConvexHull, convex_radius: float, *, density: float = 1000.0,
               inertia_factor: float = 1.5) -> F100Build:
    if getattr(hull, 'planar', False):
        if abs(float(convex_radius)) > 1e-12:
            raise ValueError('planar convex with nonzero convex radius is not yet evidenced')
        aabb=tuple(min(v[i] for v in hull.vertices) for i in range(3)) + tuple(max(v[i] for v in hull.vertices) for i in range(3))
        out=build_aabb_f100(aabb,density=float(density),inertia_factor=float(inertia_factor))
        return F100Build(out.raw,out.center_of_mass,out.inertia_tensor,out.principal_inertia,
                         out.major_axis_space,out.mass,out.volume,out.density,out.inertia_factor,
                         out.used_extra_rounding_directions,'paired_planar_convex_coordinate_aabb_mass')
    mp, rounded = radius_aware_mass_properties(
        hull, float(convex_radius), density=float(density), inertia_factor=float(inertia_factor)
    )
    return _pack_f100_mp(mp, inertia_factor=float(inertia_factor), rounded=rounded,
                         model='independent_radius_aware_surface_approximation')


def build_compound_f100(children: list[F100Build] | tuple[F100Build, ...]) -> F100Build:
    """Build parent compound F100 from already-built child F100 geometry.

    Paired multi-child compounds show additive mass/volume, mass-weighted COM,
    and parallel-axis combination of the child tensors without reapplying the
    child inertia factor to the translation term.
    """
    if not children:
        raise ValueError('compound F100 needs at least one child')
    parts = [GeometricMassProperties(
        center_of_mass=c.center_of_mass, inertia_tensor=c.inertia_tensor,
        principal_inertia=c.principal_inertia, major_axis_space=c.major_axis_space,
        mass=c.mass, volume=c.volume, density=c.density) for c in children]
    mp = combine_mass_properties(parts)
    return _pack_f100_mp(mp, inertia_factor=children[0].inertia_factor,
                         rounded=any(c.used_extra_rounding_directions for c in children),
                         model='independent_compound_parallel_axis_combination')


def build_aabb_f100(aabb: tuple[float, float, float, float, float, float], *,
                    density: float = 1000.0, inertia_factor: float = 1.5,
                    min_extent: float = 2.0 ** -20) -> F100Build:
    """Build the target compressed-mesh F100 cache from its geometry AABB.

    Direct MOPP->compressed-mesh pairs show target volume == AABB volume and
    target COM == AABB center.  Degenerate axes are clamped to 2^-20, which
    exactly explains the native flat-water sample.  Principal axes remain the
    world XYZ axes for this cache model.
    """
    mn = tuple(float(aabb[i]) for i in range(3))
    mx = tuple(float(aabb[i+3]) for i in range(3))
    dims = tuple(max(float(min_extent), mx[i] - mn[i]) for i in range(3))
    if any(not (d > 0.0) for d in dims):
        raise ValueError('invalid AABB dimensions')
    volume = dims[0] * dims[1] * dims[2]
    mass = volume * float(density)
    center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))
    ix = mass / 12.0 * (dims[1]*dims[1] + dims[2]*dims[2]) * float(inertia_factor)
    iy = mass / 12.0 * (dims[0]*dims[0] + dims[2]*dims[2]) * float(inertia_factor)
    iz = mass / 12.0 * (dims[0]*dims[0] + dims[1]*dims[1]) * float(inertia_factor)
    tensor = ((ix,0.0,0.0),(0.0,iy,0.0),(0.0,0.0,iz))
    mp = GeometricMassProperties(center, tensor, (ix,iy,iz), (0.0,0.0,0.0,1.0),
                                 mass, volume, float(density))
    return _pack_f100_mp(mp, inertia_factor=float(inertia_factor), rounded=False,
                         model='native_paired_compressed_mesh_aabb_mass')
