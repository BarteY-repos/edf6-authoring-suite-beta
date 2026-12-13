# Optional reverse-engineered tagfile reader. It is not a runtime integration.
#!python3
"""Havok tagfile VLE reader (pure Python).

Implements the varint (Dlugosz VLI) used by Havok tagfiles (2014-2020+).
Reference: hkUintVle.h/.cpp (Common/Base/System/Io/Detail/).
"""
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def vle_read(data: bytes, pos: int):
    """Read one hkUintVle at pos. Returns (value, new_pos) or (None, pos) on error."""
    if pos >= len(data):
        return None, pos
    p0 = data[pos]
    if not (p0 & 0x80):
        return p0, pos + 1
    # big-endian payload from pos, masked per prefix
    # 10000xxx -> 2 bytes, 14 bit
    # 11000xxx -> 3 bytes, 21 bit
    # 11100xxx -> 4 bytes, 27 bit
    # 11101xxx -> 5 bytes, 35 bit
    # 11110xxx -> 8 bytes, 59 bit
    # 11111 000 -> 6 bytes, 40 bit ; 11111 001 -> 9 bytes, 64 bit
    top = p0 >> 3
    if 0x10 <= top <= 0x17:
        nb, bits = 2, 14
    elif 0x18 <= top <= 0x1B:
        nb, bits = 3, 21
    elif top == 0x1C:
        nb, bits = 4, 27
    elif top == 0x1D:
        nb, bits = 5, 35
    elif top == 0x1E:
        nb, bits = 8, 59
    else:  # 0x1F
        low = p0 & 0x7
        if low == 0:
            nb, bits = 6, 40
        elif low == 1:
            nb, bits = 9, 64
        else:
            return None, pos
    # load 8 bytes BE (the value occupies the TOP nb bytes of the 8-byte load);
    # the format guarantees >= 8 readable bytes (section padding), so pad defensively
    chunk = data[pos:pos + 8]
    if len(chunk) < 8:
        chunk = chunk + b"\x00" * (8 - len(chunk))
    raw = int.from_bytes(chunk, "big")
    if nb == 9:
        chunk9 = data[pos + 1:pos + 9]
        if len(chunk9) < 8:
            chunk9 = chunk9 + b"\x00" * (8 - len(chunk9))
        val = int.from_bytes(chunk9, "big")  # bytes AFTER the prefix
    else:
        shift = (8 - nb) * 8
        val = (raw >> shift) & ((1 << bits) - 1)
    return val, pos + nb


def vle_write(value: int):
    """Encode an unsigned int as hkUintVle. Returns bytes."""
    def fits(b):
        return value < (1 << b)

    if fits(7):
        return bytes([value])
    if fits(14):
        return bytes([0x80 | (value >> 8), value & 0xFF])
    if fits(21):
        return bytes([0xC0 | (value >> 16), (value >> 8) & 0xFF, value & 0xFF])
    if fits(27):
        return bytes([0xE0 | (value >> 24), (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF])
    if fits(35):
        return bytes([0xE8 | (value >> 32), (value >> 24) & 0xFF, (value >> 16) & 0xFF,
                      (value >> 8) & 0xFF, value & 0xFF])
    if fits(40):
        return bytes([0xF8, (value >> 32) & 0xFF, (value >> 24) & 0xFF, (value >> 16) & 0xFF,
                      (value >> 8) & 0xFF, value & 0xFF])
    if fits(59):
        return bytes([0xF0 | (value >> 56), (value >> 48) & 0xFF, (value >> 40) & 0xFF,
                      (value >> 32) & 0xFF, (value >> 24) & 0xFF, (value >> 16) & 0xFF,
                      (value >> 8) & 0xFF, value & 0xFF])
    return bytes([0xF9]) + value.to_bytes(8, "big")


def vle_encode_signed(s: int) -> bytes:
    """encodeSigned: low bit = negative flag; negatives biased by 1."""
    if s >= 0:
        return vle_write(s << 1)
    a = -(s + 1)
    return vle_write((a << 1) | 1)


def vle_decode_signed(u: int) -> int:
    m = u >> 1
    if not (u & 1):
        return m
    return -m - 1


def test():
    for v in [0, 1, 7, 8, 127, 128, 16383, 16384, 2**20, 2**26, 2**34, 2**39, 2**58, 2**63 - 1]:
        b = vle_write(v)
        got, npos = vle_read(b, 0)
        ok = (got == v and npos == len(b))
        print(f"{v} -> {b.hex(' ')} -> {got} {'OK' if ok else 'FAIL'}")
        if not ok:
            return
    # signed
    for s in [-1, 0, 1, -5, 5, -1000]:
        b = vle_encode_signed(s)
        got, _ = vle_read(b, 0)
        ds = vle_decode_signed(got)
        print(f"signed {s} -> {b.hex(' ')} -> {ds} {'OK' if ds == s else 'FAIL'}")


if __name__ == "__main__":
    test()

