"""Tree rules (TRB) of a Field: what they say, writing them, and the collision of their stumps.

A `.tree` of the FMB names a `.trb` in the MAC. It is a classic SGO with two arrays, `rules` and `strings`; `rules` refers
to `strings` by number. EDF6 gives a standing tree a box from three numbers of the rule. A stump has a body in the MAD,
found by the name of its model before the first dot, so a map without that body has stumps one walks through
(G13D, 2026-12-13: none of the 11 stump bodies of IG_HEIGEN507 came along).
"""
from __future__ import annotations

import struct
import tempfile
from pathlib import Path

import native_foreign_models as nfm

SGO_VERSION = 0x102


class TreeRuleError(ValueError):
    pass


def read_rule(data: bytes) -> dict:
    """`{"rules": [...], "strings": [...]}` of a TRB as plain lists and numbers."""
    if data[:4] != b"SGO\0" or len(data) < 32:
        raise TreeRuleError("not a tree rule")

    def text(at):
        end = at
        while data[end:end + 2] not in (b"\0\0", b""):
            end += 2
        return data[at:end].decode("utf-16le")

    def node(at, depth=0):
        if depth > 16 or not 0 <= at <= len(data) - 12:
            raise TreeRuleError("tree rule is cut off")
        kind, size, value = struct.unpack_from("<Iii", data, at)
        if kind == 0:
            if not 0 <= size <= 4096:
                raise TreeRuleError("tree rule list is too long")
            return [node(at + value + 12 * i, depth + 1) for i in range(size)]
        if kind == 1:
            return value
        if kind == 2:
            return struct.unpack_from("<f", data, at + 8)[0]
        if kind == 3:
            return text(at + value)
        raise TreeRuleError(f"unknown value {kind} in a tree rule")

    count, start, names, names_at = struct.unpack_from("<4I", data, 8)
    out = {}
    for i in range(names):
        at = names_at + 8 * i
        rel, index = struct.unpack_from("<iI", data, at)
        if index >= count:
            raise TreeRuleError("tree rule name points outside")
        out[text(at + rel)] = node(start + 12 * index)
    if not isinstance(out.get("rules"), list) or not isinstance(out.get("strings"), list):
        raise TreeRuleError("a tree rule needs rules and strings")
    return out


def write_rule(value: dict) -> bytes:
    """The classic SGO of `value`; lists, int, float and str only. `read_rule` gives the same back."""
    top = [value["rules"], value["strings"]]
    start = 32
    rows = bytearray(12 * len(top))
    strings = []                                    # (offset of the row in `rows`, text)
    queue = [(12 * i, v) for i, v in enumerate(top)]
    while queue:
        at, v = queue.pop(0)
        if isinstance(v, (list, tuple)):
            child = len(rows)
            rows += bytes(12 * len(v))
            struct.pack_into("<Iii", rows, at, 0, len(v), child - at)
            queue += [(child + 12 * i, x) for i, x in enumerate(v)]
        elif isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise TreeRuleError(f"a tree rule cannot hold {type(v).__name__}")
        elif isinstance(v, int):
            struct.pack_into("<Iii", rows, at, 1, 4, v)
        elif isinstance(v, float):
            struct.pack_into("<Iif", rows, at, 2, 4, v)
        else:
            strings.append((at, v))
    names_at = start + len(rows)
    names = [("rules", 0), ("strings", 1)]
    texts_at = names_at + 8 * len(names)
    pool = bytearray()

    def put(text):
        at = texts_at + len(pool)
        pool.extend((text + "\0").encode("utf-16le"))
        return at

    name_rows = b"".join(struct.pack("<iI", put(n) - (names_at + 8 * i), index) for i, (n, index) in enumerate(names))
    for at, text in strings:
        struct.pack_into("<Iii", rows, at, 3, len(text), put(text) - (start + at))
    while len(pool) % 4:
        pool.append(0)
    return struct.pack("<4sI6I", b"SGO\0", SGO_VERSION, len(top), start, len(names), names_at, 0, texts_at) + bytes(rows) + name_rows + bytes(pool)


def stump_models(rule: dict) -> list[str]:
    """Models a rule leaves standing after the tree is cut; empty when it has none."""
    first = rule["rules"][0]
    choice = first[3] if isinstance(first, list) and len(first) > 3 else 0
    if not isinstance(choice, list):
        return []
    return [rule["strings"][i] for _weight, numbers in choice for i in numbers]


def _body_names(mad_path: Path) -> list[str]:
    nc = nfm._tool("native_cache_v2")
    return nc._body_rows(nc.TagReader(nc.load_mad_payload(mad_path)))[2]


def add_stump_bodies(folder: Path, family: str, mac: bytes, mad_path: Path, donor) -> tuple[bytes | None, list[str]]:
    """The map's MAD with the bodies of the stumps that its tree rules name and `donor` has; (None, []) if none is new."""
    wanted = set()
    for block in nfm._modules()[3](mac)[1]:
        if block.name.lower().endswith(".trb"):
            try:
                wanted.update(Path(s).stem.casefold() for s in stump_models(read_rule(block.payload)))
            except (TreeRuleError, IndexError, TypeError, ValueError, struct.error):
                continue                            # not a rule of this form: nothing to look up
    if not wanted:
        return None, []
    have = {n.split(".", 1)[0].casefold() for n in _body_names(mad_path)}
    missing = sorted(w for w in wanted - have if donor.bodies().get(w))
    if not missing:
        return None, []
    merge = nfm.Merge(nfm.Family(folder, family, mac=mac))
    for prefix in missing:
        # The rule finds the body by this name, so it must not be renamed.
        if merge._bodies(donor, prefix, None, False).casefold() != prefix:
            raise TreeRuleError(f"this map already has another body named {prefix}")
    with tempfile.TemporaryDirectory(prefix="edf6_stumps_") as work:
        made, _report = merge.build_mad(Path(work), mad_path)
        return Path(made).read_bytes(), missing


def carry_bodies(old_mad: Path, new_mad: Path, rebuilt: str) -> bytes:
    """`new_mad` with every body of `old_mad` except the rebuilt one (a terrain made anew)."""
    names = _body_names(old_mad)
    keep = [i for i, n in enumerate(names) if n.split(".", 1)[0].casefold() != rebuilt.casefold()]
    if not keep:
        return new_mad.read_bytes()
    mi = nfm._tool("mad_import")
    with tempfile.TemporaryDirectory(prefix="edf6_bodies_") as work:
        out = Path(work) / "out.MAD"
        mi.import_native_bodies(authored_mad=new_mad, native_mad=old_mad, source_body_indices=keep, out=out, retail_target=True)
        if sorted(_body_names(out)) != sorted(_body_names(new_mad) + [names[i] for i in keep]):
            raise TreeRuleError("the collision file does not have the expected bodies")
        return out.read_bytes()
