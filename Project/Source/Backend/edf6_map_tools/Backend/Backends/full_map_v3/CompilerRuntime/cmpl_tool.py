#!/usr/bin/env python3
"""Canonical CMPL codec for EDF5 -> EDF6 research.

Consolidates the historical ``cmpl.py``, ``cmpl_encode_exact.py``,
``cmpl_encode_fast.py``, ``cmpl_encode_reference.py`` and ``cmpl_literals.py``
lineages into one maintained tool.

Evidence policy:
- ``exact`` is the default and is the reverse-engineered EDF.dll encoder.
- ``fast`` was byte-exact on the documented CAVE501 corpus but remains a
  separate implementation and is retained as an optimization profile.
- ``reference`` is the slow, simple matcher useful for cross-checking.
- ``literal`` creates a valid uncompressed/literal CMPL stream; it is useful
  for experiments, not a byte-equivalent encoder.

No game paths are hard-coded.
"""
from __future__ import annotations

import argparse
import hashlib
import struct
from pathlib import Path

# Reverse-engineered EDF CMPL encoder constants.
# NULL is the 4096-node sentinel; MAXC is the maximum 18-byte match length.
NULL = 0x1000
MAXC = 18

def decompress(data: bytes) -> bytes:
    """BlueAmulet's CMPL decompressor (FIXED token decode 2026-08-12).

    Reference CMPLCompress.cpp encodes copy tokens as:
        copyVal = (bestPos << 4) | (bestLen - 3)
    i.e. LOW 4 bits = length-3, HIGH 12 bits = backref position, stored BE.
    So the correct decode is: len = (tok & 0xF) + 3 ; pos = tok >> 4.
    (The old code used len=(tok>>12)+3, pos=tok&0xFFF — wrong; it produced
    garbage for anything with backrefs, and '0x300000-header' artifacts.)
    """
    assert data[:4] == b'CMPL', "not CMPL"
    out_size = struct.unpack_from('>I', data, 4)[0]
    src = data[8:]
    buf = bytearray(4096)
    pos = 0xFEE
    out = bytearray()
    bitbuf = 0
    bits = 0
    i = 0
    n = len(src)
    while i < n and len(out) < out_size:
        if bits == 0:
            bitbuf = src[i]
            i += 1
            bits = 8
        if bitbuf & 1:
            b = src[i]
            i += 1
            out.append(b)
            buf[pos] = b
            pos = (pos + 1) & 0xFFF
        else:
            tok = struct.unpack_from('>H', src, i)[0]
            i += 2
            length = (tok & 0xF) + 3
            cpos = tok >> 4
            for _ in range(length):
                b = buf[cpos]
                cpos = (cpos + 1) & 0xFFF
                out.append(b)
                buf[pos] = b
                pos = (pos + 1) & 0xFFF
        bitbuf >>= 1
        bits -= 1
    return bytes(out[:out_size])

class _Ctx:
    __slots__ = ('buf', 'A', 'B', 'C', 'head', 'match_pos', 'match_len')

def compress_exact(data: bytes) -> bytes:
    n = len(data)
    out = bytearray(b'CMPL')
    out += struct.pack('>I', n)
    if n == 0:
        return bytes(out)

    ctx = _Ctx()
    ctx.buf = bytearray(0x1020)
    ctx.A = [NULL] * 0x1001
    ctx.B = [NULL] * 0x1001
    ctx.C = [NULL] * 0x1001
    ctx.head = [NULL] * 256
    ctx.match_pos = 0
    ctx.match_len = 0

    seed_cnt = min(MAXC, n)

    def search_insert(pos):
        """EDF+0x3ECD0: BST walk from head[buf[pos]], longest match wins
        (strict >, first-visited on ties); insert pos (append at null child,
        or rotate-replace the node on an 18-byte match)."""
        buf = ctx.buf
        A, B, C = ctx.A, ctx.B, ctx.C
        head = ctx.head
        key = buf[pos] + 0x1001
        B[pos] = NULL
        C[pos] = NULL
        ctx.match_len = 0
        node = key
        sign = 1
        while True:
            if node >= 0x1001:
                nxt = head[buf[pos]]
            elif sign < 0:
                nxt = B[node]
            else:
                nxt = C[node]
            if nxt == NULL:
                if node >= 0x1001:
                    head[buf[pos]] = pos
                elif sign < 0:
                    B[node] = pos
                else:
                    C[node] = pos
                A[pos] = node
                return
            node = nxt
            # byte compare from offset 1 (pos+1..pos+17, mirror-wrapped)
            # chunked: 8+8+2 bytes via int XOR (C-speed)
            p = pos + 1
            q = node + 1
            edx = 1
            i = 0
            diff = 0
            while i < 17:
                step = 8 if i + 8 <= 17 else 17 - i
                a = int.from_bytes(buf[p + i:p + i + step], 'little')
                b = int.from_bytes(buf[q + i:q + i + step], 'little')
                x = a ^ b
                if x:
                    j = ((x & -x).bit_length() - 1) // 8
                    diff = buf[p + i + j] - buf[q + i + j]
                    edx += j
                    break
                edx += step
                i += step
            if edx > ctx.match_len:
                ctx.match_pos = node
                ctx.match_len = edx
                if edx >= MAXC:
                    # rotation: pos replaces node
                    oldA, oldB, oldC = A[node], B[node], C[node]
                    A[pos] = oldA
                    B[pos] = oldB
                    C[pos] = oldC
                    if oldB != NULL:
                        A[oldB] = pos
                    if oldC != NULL:
                        A[oldC] = pos
                    if oldA >= 0x1001:
                        head[buf[pos]] = pos
                    elif C[oldA] == node:
                        C[oldA] = pos
                    else:
                        B[oldA] = pos
                    A[node] = NULL
                    return
            sign = diff

    def remove_pos(pos):
        """EDF+0x3EE80: remove pos from its BST."""
        A, B, C = ctx.A, ctx.B, ctx.C
        head = ctx.head
        buf = ctx.buf
        if A[pos] == NULL:
            return
        r = C[pos]
        l = B[pos]
        if r == NULL:
            repl = l
        elif l == NULL:
            repl = r
        else:
            x = l
            y = C[x]
            if y != NULL:
                while True:
                    x = y
                    y = C[x]
                    if y == NULL:
                        break
                pa = A[x]
                bl = B[x]
                C[pa] = bl
                A[bl] = pa
                B[x] = l
                A[l] = x
                C[x] = r
                A[r] = x
                repl = x
            else:
                C[l] = r
                if r != NULL:
                    A[r] = l
                repl = l
        A[repl] = A[pos]
        pa = A[pos]
        if pa >= 0x1001:
            head[buf[pos]] = repl
        elif C[pa] == pos:
            C[pa] = repl
        else:
            B[pa] = repl
        A[pos] = NULL

    # ---- init ----
    buf = ctx.buf
    for i in range(seed_cnt):
        buf[0xFEE + i] = data[i]
    for pos in range(0xFED, 0xFDB, -1):
        search_insert(pos)
    search_insert(0xFEE)

    # ---- main loop ----
    in_off = seed_cnt
    text_pos = 0xFEE
    write_pos = 0
    r12d = seed_cnt
    temp = bytearray()
    flags = 0
    items = 0
    ebp = 1

    def consume(ml):
        nonlocal in_off, text_pos, write_pos, r12d
        consumed = 0
        while consumed < ml:
            if in_off < n:
                b = data[in_off]
                in_off += 1
                if ctx.A[write_pos] != NULL:
                    remove_pos(write_pos)
                buf[write_pos] = b
                if write_pos < 0x11:
                    buf[write_pos + 0x1000] = b
                write_pos = (write_pos + 1) & 0xFFF
                text_pos = (text_pos + 1) & 0xFFF
                search_insert(text_pos)
                consumed += 1
            else:
                # exhausted path (EDF+0x3F28F)
                remaining = ml - consumed
                while remaining > 0:
                    if ctx.A[write_pos] != NULL:
                        remove_pos(write_pos)
                    write_pos = (write_pos + 1) & 0xFFF
                    text_pos = (text_pos + 1) & 0xFFF
                    r12d -= 1
                    if r12d == 0:
                        pass  # search skipped
                    else:
                        search_insert(text_pos)
                    remaining -= 1
                consumed = ml

    while r12d > 0:
        ml = ctx.match_len
        if ml > r12d:
            ml = r12d
            ctx.match_len = r12d
        if ml >= 3:
            tok = ((ctx.match_pos & 0xFFF) << 4) | (ml - 3)
            temp.append(tok >> 8)
            temp.append(tok & 0xFF)
            ebp += 2
        else:
            flags |= 1 << items
            temp.append(buf[text_pos])
            ebp += 1
            ml = 1
        items += 1
        if items == 8:
            out.append(flags)
            out += temp
            flags = 0
            items = 0
            temp.clear()
            ebp = 1
        consume(ml)
    # final flush
    if ebp > 1:
        out.append(flags)
        out += temp
    return bytes(out)

SCAN = [(0xFEB + i) & 0xFFF for i in range(4096)]
SCANIDX = [0] * 4096
for _i, _j in enumerate(SCAN):
    SCANIDX[_j] = _i

MASKS2 = [0] * 65536
for _s, _j in enumerate(SCAN):
    # initial buffer all zeros: key 0x0000 has all positions
    MASKS2[0] |= 1 << _s


def compress_fast(data: bytes) -> bytes:
    out_size = len(data)
    buf = bytearray(4096)
    bufPos = 0xFEE
    sp = 0
    n = len(data)
    out = bytearray(b'CMPL')
    out += struct.pack('>I', out_size)
    temp = bytearray()
    masks2 = MASKS2.copy()

    def write_byte(b):
        nonlocal bufPos, sp
        # update the 2-byte key masks for position bufPos-1 (key ends here)
        p = (bufPos - 1) & 0xFFF
        old = buf[p]
        oldkey = (old << 8) | buf[bufPos]
        newkey = (old << 8) | b
        if oldkey != newkey:
            masks2[oldkey] &= ~(1 << SCANIDX[p])
            masks2[newkey] |= 1 << SCANIDX[p]
        # update key at position bufPos (starts here)
        oldkey2 = (buf[bufPos] << 8) | buf[(bufPos + 1) & 0xFFF]
        newkey2 = (b << 8) | buf[(bufPos + 1) & 0xFFF]
        if oldkey2 != newkey2:
            masks2[oldkey2] &= ~(1 << SCANIDX[bufPos])
            masks2[newkey2] |= 1 << SCANIDX[bufPos]
        buf[bufPos] = b
        bufPos = (bufPos + 1) & 0xFFF
        sp += 1

    while sp < n:
        bits = 0
        for i in range(8):
            if sp >= n:
                break
            v = data[sp]
            bestPos = 0
            bestLen = 0
            key = (v << 8) | (data[sp + 1] if sp + 1 < n else 0)
            m = masks2[key]
            while m:
                s = (m & -m).bit_length() - 1
                m &= m - 1
                j = SCAN[s]
                cap = (bufPos - j) & 0xFFF
                if cap > 18:
                    cap = 18
                if cap <= bestLen:
                    continue
                ln = 0
                while ln < cap and sp + ln < n and buf[(j + ln) & 0xFFF] == data[sp + ln]:
                    ln += 1
                if ln > bestLen:
                    bestPos = j
                    bestLen = ln
                    if bestLen == 18:
                        break
            if bestLen >= 3:
                copyVal = (bestLen - 3) | (bestPos << 4)
                temp.append(copyVal >> 8)
                temp.append(copyVal & 0xFF)
                for _ in range(bestLen):
                    write_byte(data[sp])
            else:
                temp.append(data[sp])
                write_byte(data[sp])
                bits |= 1 << i
        out.append(bits)
        out += temp
        temp.clear()
    return bytes(out)


def compress_reference(data: bytes) -> bytes:
    out_size = len(data)
    buf = bytearray(4096)          # all-zero init
    bufPos = 0xFEE
    sp = 0
    out = bytearray(b'CMPL')
    out += struct.pack('>I', out_size)
    temp = bytearray()
    while sp < len(data):
        bits = 0
        for i in range(8):
            if sp >= len(data):
                break
            bestPos = 0
            bestLen = 0
            for step in range(4096):
                j = (0xFEB + step) & 0xFFF
                if buf[j] != data[sp]:
                    continue
                ln = 0
                while ln < 18 and sp + ln < len(data) and ((j + ln) & 0xFFF) != bufPos and buf[(j + ln) & 0xFFF] == data[sp + ln]:
                    ln += 1
                if ln >= 3:
                    bestPos = j
                    bestLen = ln
                    break
            if bestLen >= 3:
                copyVal = (bestLen - 3) | (bestPos << 4)
                temp.append(copyVal >> 8)
                temp.append(copyVal & 0xFF)
                for _ in range(bestLen):
                    buf[bufPos] = data[sp]
                    bufPos = (bufPos + 1) & 0xFFF
                    sp += 1
            else:
                temp.append(data[sp])
                buf[bufPos] = data[sp]
                bufPos = (bufPos + 1) & 0xFFF
                sp += 1
                bits |= 1 << i
        out.append(bits)
        out += temp
        temp.clear()
    return bytes(out)

def compress_literal(raw: bytes) -> bytes:
    out = bytearray(b"CMPL" + struct.pack(">I", len(raw)))
    for offset in range(0, len(raw), 8):
        group = raw[offset:offset + 8]
        out.append((1 << len(group)) - 1)
        out.extend(group)
    return bytes(out)

ENCODERS = {
    "exact": compress_exact,
    "fast": compress_fast,
    "reference": compress_reference,
    "literal": compress_literal,
}

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()

def verify_roundtrip(raw: bytes, encoded: bytes) -> None:
    decoded = decompress(encoded)
    if decoded != raw:
        raise ValueError("CMPL round-trip mismatch")

def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    enc = sub.add_parser("encode", help="encode raw bytes to CMPL")
    enc.add_argument("input", type=Path)
    enc.add_argument("output", type=Path)
    enc.add_argument("--mode", choices=ENCODERS, default="exact")
    enc.add_argument("--no-verify", action="store_true")

    dec = sub.add_parser("decode", help="decode a CMPL stream")
    dec.add_argument("input", type=Path)
    dec.add_argument("output", type=Path)

    check = sub.add_parser("check", help="round-trip and optionally compare encoders")
    check.add_argument("input", type=Path, help="raw input")
    check.add_argument("--compare", action="store_true", help="run all encoders and compare output hashes/sizes")

    args = p.parse_args()
    if args.command == "encode":
        raw = args.input.read_bytes()
        encoded = ENCODERS[args.mode](raw)
        if not args.no_verify:
            verify_roundtrip(raw, encoded)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(encoded)
        print(f"{args.mode}: {len(raw):,} -> {len(encoded):,} B; sha256={sha256(encoded)}")
    elif args.command == "decode":
        encoded = args.input.read_bytes()
        raw = decompress(encoded)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(raw)
        print(f"decoded: {len(encoded):,} -> {len(raw):,} B; sha256={sha256(raw)}")
    else:
        raw = args.input.read_bytes()
        modes = list(ENCODERS) if args.compare else ["exact"]
        outputs = {}
        for mode in modes:
            encoded = ENCODERS[mode](raw)
            verify_roundtrip(raw, encoded)
            outputs[mode] = encoded
            print(f"{mode:9} size={len(encoded):,} sha256={sha256(encoded)}")
        if args.compare and outputs.get("exact") == outputs.get("fast"):
            print("exact == fast")

if __name__ == "__main__":
    main()
