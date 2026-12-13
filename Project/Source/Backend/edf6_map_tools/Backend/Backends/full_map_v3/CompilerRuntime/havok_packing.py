"""Independent byte codecs needed by EDF6 compact MAD mass properties.

The formulas here are written from the serialized representation and verified
against native EDF6 MAD data.  They do not contain copied Havok implementation
source.
"""
from __future__ import annotations
import math, struct
from typing import Iterable, Sequence

Vec3 = tuple[float, float, float]
Quat = tuple[float, float, float, float]


def _f32(x: float) -> float:
    return struct.unpack('<f', struct.pack('<f', float(x)))[0]


def _f32_bits(x: float) -> int:
    return struct.unpack('<I', struct.pack('<f', _f32(x)))[0]


def _bits_f32(u: int) -> float:
    return struct.unpack('<f', struct.pack('<I', u & 0xFFFFFFFF))[0]


def _s32(u: int) -> int:
    u &= 0xFFFFFFFF
    return u - 0x100000000 if u & 0x80000000 else u


def _s16(u: int) -> int:
    u &= 0xFFFF
    return u - 0x10000 if u & 0x8000 else u


# These constants define the target packed representation.  Their behavior is
# also recoverable from native samples by round-trip fitting.
_PV_EXP_MASK = 0x7F800000
_PV_OFFSET = 0x4E800000
_PV_ROUND = _bits_f32(0x3F800089)
_PV_MANT_ROUND = 0x00008000
_PV_EXP_CORRECTION = 0x3F800000
# A nonzero tiny W lane only exists to give an all-zero vector a normal exponent.
_PV_ZERO_SENTINEL = _f32(1.1920928955078125e-07 ** 2)


def pack_packed_vector3(v: Sequence[float]) -> bytes:
    """Pack xyz into the 8-byte shared-exponent vector used by F100.

    All arithmetic is explicitly rounded to binary32 at the same semantic
    boundaries as the target representation.
    """
    if len(v) < 3:
        raise ValueError('need xyz')
    xyz = tuple(_f32(v[i]) for i in range(3))
    # Compare exponent fields after the target's tiny upward safety scaling.
    exps = [(_f32_bits(_f32(x * _PV_ROUND)) & _PV_EXP_MASK) for x in xyz]
    exps.append(_f32_bits(_PV_ZERO_SENTINEL) & _PV_EXP_MASK)
    ma = max(exps)

    words = []
    for x in xyz:
        b = (_f32_bits(x) + _PV_OFFSET - ma) & 0xFFFFFFFF
        corrected = _bits_f32(b)
        # Values are in range; conversion semantics are truncation toward zero.
        q = math.trunc(corrected)
        q = (q + _PV_MANT_ROUND) & 0xFFFFFFFF
        words.append((q >> 16) & 0xFFFF)
    exp_word = (((ma - _PV_OFFSET) & 0xFFFFFFFF) + _PV_EXP_CORRECTION) & 0xFFFFFFFF
    words.append((exp_word >> 16) & 0xFFFF)
    return struct.pack('<4H', *words)


def unpack_packed_vector3(raw: bytes) -> Vec3:
    if len(raw) != 8:
        raise ValueError('packed vector3 must be 8 bytes')
    w = struct.unpack('<4H', raw)
    scale = _bits_f32(w[3] << 16)
    out = []
    for x in w[:3]:
        # The stored 16-bit word becomes the high half of a signed int32.
        i = _s32(x << 16)
        out.append(_f32(_f32(float(i)) * scale))
    return (out[0], out[1], out[2])


_PU_SCALE = _f32(30000.0 * 65536.0)
_PU_INV_SCALE = _f32(1.0 / _PU_SCALE)
_PU_OFFSET = 0x80000000


def pack_packed_unit_vector4(q: Sequence[float]) -> bytes:
    """Pack a quaternion/unit-vector into four target uint16 lanes."""
    if len(q) != 4:
        raise ValueError('need xyzw')
    words = []
    for x in q:
        scaled = _f32(_f32(x) * _PU_SCALE)
        i = math.trunc(scaled)
        u = (i + _PU_OFFSET) & 0xFFFFFFFF
        words.append((u >> 16) & 0xFFFF)
    return struct.pack('<4H', *words)


def unpack_packed_unit_vector4(raw: bytes) -> Quat:
    if len(raw) != 8:
        raise ValueError('packed unit vector4 must be 8 bytes')
    words = struct.unpack('<4H', raw)
    out = []
    for w in words:
        u = ((w << 16) + _PU_OFFSET) & 0xFFFFFFFF
        i = _s32(u)
        out.append(_f32(_f32(float(i)) * _PU_INV_SCALE))
    return (out[0], out[1], out[2], out[3])


def pack_compressed_mass_properties(center: Sequence[float], inertia: Sequence[float], major_axis: Sequence[float], mass: float, volume: float) -> bytes:
    return (
        pack_packed_vector3(center)
        + pack_packed_vector3(inertia)
        + pack_packed_unit_vector4(major_axis)
        + struct.pack('<ff', _f32(mass), _f32(volume))
    )


def unpack_compressed_mass_properties(raw: bytes):
    if len(raw) != 32:
        raise ValueError('compressed mass properties must be 32 bytes')
    return {
        'center_of_mass': unpack_packed_vector3(raw[0:8]),
        'principal_inertia': unpack_packed_vector3(raw[8:16]),
        'major_axis_space': unpack_packed_unit_vector4(raw[16:24]),
        'mass': struct.unpack_from('<f', raw, 24)[0],
        'volume': struct.unpack_from('<f', raw, 28)[0],
    }
