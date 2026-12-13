# Optional reverse-engineered tagfile reader. It is not a runtime integration.
#!python3
"""Correct Havok 2015/2016 tagfile VLE (from TagTools).

writePacked:
  <0x80        -> 1 byte
  <0x4000      -> >H | 0x8000
  <0x200000    -> [0xC0 | (v>>16)] [>H v&0xffff]
  <0x8000000   -> >I | 0xE0000000

readPacked (reverse):
  byte <0x80: value = byte
  byte & 0x80 (no 0x40): value = (byte << 8 | next) & 0x3FFF   [2 bytes]
  byte & 0xC0 (0x40 set, no 0x20): (byte << 16 | >H) & 0x1FFFFF [3 bytes]
  byte & 0xE0 (0x20 set): (byte << 24 | b << 16 | >H) & 0x7FFFFFF [4 bytes]
"""
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def read_packed(data, pos):
    if pos >= len(data):
        return None, pos
    byte = data[pos]
    if not (byte & 0x80):
        return byte, pos + 1
    if not (byte & 0x40):
        if pos + 1 >= len(data):
            return None, pos
        return ((byte << 8) | data[pos + 1]) & 0x3FFF, pos + 2
    if not (byte & 0x20):
        if pos + 2 >= len(data):
            return None, pos
        return ((byte << 16) | int.from_bytes(data[pos + 1:pos + 3], "big")) & 0x1FFFFF, pos + 3
    if pos + 3 >= len(data):
        return None, pos
    return ((byte << 24) | (data[pos + 1] << 16) | int.from_bytes(data[pos + 2:pos + 4], "big")) & 0x7FFFFFF, pos + 4


def write_packed(value):
    if value < 0x80:
        return bytes([value])
    if value < 0x4000:
        return (value | 0x8000).to_bytes(2, "big")
    if value < 0x200000:
        return bytes([0xC0 | (value >> 16)]) + (value & 0xFFFF).to_bytes(2, "big")
    if value < 0x8000000:
        return (value | 0xE0000000).to_bytes(4, "big")
    raise ValueError(f"value too large: {value}")


def test():
    for v in [0, 1, 0x7F, 0x80, 0x3FFF, 0x4000, 0x1FFFFF, 0x200000, 0x7FFFFFF]:
        b = write_packed(v)
        got, npos = read_packed(b, 0)
        ok = got == v and npos == len(b)
        print(f"{v:#x} -> {b.hex(' ')} -> {got:#x} {'OK' if ok else 'FAIL'}")
        if not ok:
            return


if __name__ == "__main__":
    test()

