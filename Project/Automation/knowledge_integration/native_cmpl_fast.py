"""CMPL decompression about twice as fast as the canonical ``cmpl_tool.decompress``, with its bytes.

``cmpl_tool.py`` is pinned by SHA-256 in the backend manifests, so it stays as it is; this module gives the same
result and, on a damaged stream, raises the canonical decoder's own error (it calls it then). Reading every model of
a map for Edit Map (build_nat093_v3_source_sidecar.py) spent most of its time decompressing.

Output byte k sits at ring position (0xFEE + k) & 0xFFF of the 4096-byte window, so a copy token reads the output
d = (ring position - token position) & 0xFFF bytes back (4096 when 0); a window place never written yet holds 0.
Runs of literals and copies are slices instead of one byte at a time.
"""
from __future__ import annotations

import contextlib
import importlib
import struct
import sys
from pathlib import Path

_BE16 = struct.Struct(">H").unpack_from
_RUNTIME = (Path(__file__).resolve().parents[2] / "Source" / "Backend" / "edf6_map_tools" / "Backend" / "Backends" /
            "full_map_v3" / "CompilerRuntime")


def reference():
    """The canonical (pinned) cmpl_tool module."""
    if str(_RUNTIME) not in sys.path:
        sys.path.insert(0, str(_RUNTIME))
    return importlib.import_module("cmpl_tool")


def _fast(data: bytes) -> bytes:
    assert data[:4] == b"CMPL", "not CMPL"
    out_size = struct.unpack_from(">I", data, 4)[0]
    n = len(data)
    i = 8
    out = bytearray()
    k = 0
    while i < n and k < out_size:
        flags = data[i]
        i += 1
        bit = 0
        while bit < 8:
            # The first token after a flag byte is read without this check, as in the canonical decoder.
            if bit and not (i < n and k < out_size):
                break
            if flags & 1:
                if i >= n:
                    raise IndexError("index out of range")
                run = 1
                f = flags >> 1
                while bit + run < 8 and f & 1:
                    run += 1
                    f >>= 1
                take = min(run, n - i, out_size - k)
                out += data[i:i + take]
                i += take
                k += take
                if take < run:
                    break
                flags >>= take
                bit += take
                continue
            tok = _BE16(data, i)[0]
            i += 2
            length = (tok & 0xF) + 3
            d = ((0xFEE + k) - (tok >> 4)) & 0xFFF or 0x1000
            s = k - d
            if s >= 0:
                if d >= length:
                    out += out[s:s + length]
                else:  # overlapping: the last d bytes repeat
                    out += (out[s:k] * (length // d + 1))[:length]
            elif s + length <= 0:
                out += bytes(length)
            else:
                for j in range(length):
                    out.append(out[s + j] if s + j >= 0 else 0)
            k += length
            flags >>= 1
            bit += 1
    return bytes(out[:out_size])


def decompress(data: bytes) -> bytes:
    try:
        return _fast(data)
    except Exception:
        return reference().decompress(data)  # its own error, word for word


@contextlib.contextmanager
def in_backend():
    """While inside, the backend readers that decompress through candidate_closure use this decoder."""
    if str(_RUNTIME.parent.parent / "native_reuse_v1") not in sys.path:
        sys.path.insert(0, str(_RUNTIME.parent.parent / "native_reuse_v1"))
    closure = importlib.import_module("candidate_closure")
    before = closure.decompress
    closure.decompress = decompress
    try:
        yield
    finally:
        closure.decompress = before
