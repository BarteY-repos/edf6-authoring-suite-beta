#!/usr/bin/env python3
"""Inspect and patch EDF6 CONFIG.SGO ModeList caps (weapon drop, online weapon/armor caps, difficulty multipliers)."""

from __future__ import annotations

import argparse
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path


class ModeConfigError(RuntimeError):
    pass


DIFFICULTY_NAMES = ("Easy", "Normal", "Hard", "Hardest", "Inferno")


@dataclass(frozen=True)
class SgoNode:
    type_id: int
    desc_off: int
    count: int
    value_off: int | None
    value: object


def _be32(b: bytes | bytearray, o: int) -> int:
    if o < 0 or o + 4 > len(b):
        raise ModeConfigError(f"u32 OOB @0x{o:x}")
    return struct.unpack_from(">I", b, o)[0]


def _parse_desc(b: bytes | bytearray, o: int) -> SgoNode:
    if o < 0 or o + 12 > len(b):
        raise ModeConfigError(f"descriptor OOB @0x{o:x}")
    typ = _be32(b, o)
    n = _be32(b, o + 4)
    raw = _be32(b, o + 8)
    if typ == 0:
        child = o + raw
        if child < 0 or child + n * 12 > len(b):
            raise ModeConfigError(f"ptr OOB desc=0x{o:x} count={n}")
        vals = [_parse_desc(b, child + i * 12) for i in range(n)]
        return SgoNode(typ, o, n, child, vals)
    if typ == 1:
        val = struct.unpack(">i", struct.pack(">I", raw))[0]
        return SgoNode(typ, o, n, None, val)
    if typ == 2:
        val = struct.unpack(">f", struct.pack(">I", raw))[0]
        return SgoNode(typ, o, n, None, val)
    if typ == 3:
        p = o + raw
        if p < 0 or p + (n + 1) * 2 > len(b):
            raise ModeConfigError(f"string OOB desc=0x{o:x} len={n}")
        s = bytes(b[p : p + n * 2]).decode("utf-16be")
        return SgoNode(typ, o, n, p, s)
    raise ModeConfigError(f"unknown SGO type {typ} @0x{o:x}")


def _read_utf16be_z(b: bytes | bytearray, p: int) -> str:
    end = p
    while end + 2 <= len(b):
        if bytes(b[end : end + 2]) == b"\x00\x00":
            return bytes(b[p:end]).decode("utf-16be")
        end += 2
    raise ModeConfigError(f"unterminated root-name @0x{p:x}")


def _parse_sgo_root(b: bytes | bytearray) -> tuple[int, list[SgoNode], list[str]]:
    if len(b) < 0x20 or bytes(b[:4]) != b"\x00OGS":
        raise ModeConfigError("not a valid big-endian EDF6 CONFIG.SGO")
    version = _be32(b, 4)
    count = _be32(b, 8)
    table = _be32(b, 12)
    name_count = _be32(b, 0x10)
    name_table = _be32(b, 0x14)
    if count != name_count or count > 4096:
        raise ModeConfigError(f"invalid root table counts: {count} vs {name_count}")
    names = [""] * count
    for i in range(name_count):
        ent = name_table + i * 8
        rel = _be32(b, ent)
        idx = _be32(b, ent + 4)
        names[idx] = _read_utf16be_z(b, ent + rel)
    vals = [_parse_desc(b, table + i * 12) for i in range(count)]
    return version, vals, names


def resolve_base_config(game_dir: Path | None, config_path: Path | None = None) -> Path:
    if config_path and Path(config_path).is_file():
        return Path(config_path)
    if game_dir:
        cand = Path(game_dir) / "Mods" / ".edf6ml" / "shadow" / "DefaultPackage" / "CONFIG.SGO"
        if cand.is_file():
            return cand
        cand2 = Path(game_dir) / "DefaultPackage" / "CONFIG.SGO"
        if cand2.is_file():
            return cand2
    raise ModeConfigError("Base CONFIG.SGO not found (provide --config-path or game dir with DefaultPackage/CONFIG.SGO)")


def _find_mode_pair(vals: list[SgoNode], names: list[str], slot: int) -> tuple[SgoNode, SgoNode]:
    if "ModeList" not in names:
        raise ModeConfigError("ModeList root missing in CONFIG.SGO")
    ml = vals[names.index("ModeList")]
    off_row = None
    on_row = None
    for row in ml.value:
        if row.type_id != 0 or len(row.value) < 8 or row.value[0].type_id != 3:
            continue
        mm = re.fullmatch(r"GameMode_(Offline|Online)_MissionPack(\d{2})", str(row.value[0].value))
        if mm and int(mm.group(2)) == slot:
            if mm.group(1) == "Offline":
                off_row = row
            else:
                on_row = row
    if off_row is None or on_row is None:
        raise ModeConfigError(f"MissionPack{slot:02d} Offline/Online pair not found in CONFIG.SGO")
    return off_row, on_row


def _set_inline_float(buf: bytearray, node: SgoNode, value: float) -> None:
    if node.type_id != 2:
        raise ModeConfigError(f"expected float32 node @0x{node.desc_off:x}, got type {node.type_id}")
    struct.pack_into(">f", buf, node.desc_off + 8, float(value))


def _set_inline_int(buf: bytearray, node: SgoNode, value: int) -> None:
    if node.type_id != 1:
        raise ModeConfigError(f"expected int32 node @0x{node.desc_off:x}, got type {node.type_id}")
    struct.pack_into(">i", buf, node.desc_off + 8, int(value))


def _set_range_knots(buf: bytearray, list_node: SgoNode, vmin: float, vmax: float, *, as_int: bool) -> None:
    if list_node.type_id != 0 or not list_node.value:
        return
    nodes = list_node.value
    n = len(nodes)
    for i, node in enumerate(nodes):
        t = (i / (n - 1)) if n > 1 else 0.0
        v = vmin + (vmax - vmin) * t
        if as_int:
            _set_inline_int(buf, node, int(round(v)))
        else:
            _set_inline_float(buf, node, float(v))


def inspect_mode_config(config_path: Path, slot: int = 3) -> dict:
    raw = Path(config_path).read_bytes()
    _ver, vals, names = _parse_sgo_root(raw)
    off_row, on_row = _find_mode_pair(vals, names, slot)
    off_diffs = off_row.value[7].value
    on_diffs = on_row.value[7].value
    if len(off_diffs) != 5 or len(on_diffs) != 5:
        raise ModeConfigError("expected 5 difficulty rows in ModeList")
    out_diffs = []
    for i in range(5):
        od = off_diffs[i].value
        nd = on_diffs[i].value
        drop = od[2].value
        hp_atk = od[3].value
        wcap = nd[6].value if nd[6].type_id == 0 else []
        acap = nd[7].value if nd[7].type_id == 0 else []
        out_diffs.append({
            "index": i,
            "name": DIFFICULTY_NAMES[i],
            "drop_min": round(float(drop[0].value), 4),
            "drop_max": round(float(drop[1].value), 4),
            "weapon_cap_min": round(float(wcap[0].value), 4) if wcap else 0.0,
            "weapon_cap_max": round(float(wcap[-1].value), 4) if wcap else 0.0,
            "armor_cap_min": int(acap[0].value) if acap else 0,
            "armor_cap_max": int(acap[-1].value) if acap else 0,
            "enemy_hp_mult": round(float(hp_atk[0].value), 4) if len(hp_atk) >= 1 else 1.0,
            "enemy_atk_mult": round(float(hp_atk[1].value), 4) if len(hp_atk) >= 2 else 1.0,
        })
    return {
        "status": "PASS",
        "source": str(config_path),
        "slot": slot,
        "difficulties": out_diffs,
    }


def write_mode_config(base_path: Path, out_path: Path, spec: dict, slot: int = 3) -> dict:
    buf = bytearray(Path(base_path).read_bytes())
    _ver, vals, names = _parse_sgo_root(buf)
    off_row, on_row = _find_mode_pair(vals, names, slot)
    off_diffs = off_row.value[7].value
    on_diffs = on_row.value[7].value

    diffs_spec = spec.get("difficulties", [])
    for entry in diffs_spec:
        i = int(entry["index"])
        if not (0 <= i < 5):
            raise ModeConfigError(f"difficulty index out of range: {i}")
        od = off_diffs[i].value
        nd = on_diffs[i].value
        if "drop_min" in entry and "drop_max" in entry:
            for d_row in (od, nd):
                _set_inline_float(buf, d_row[2].value[0], float(entry["drop_min"]))
                _set_inline_float(buf, d_row[2].value[1], float(entry["drop_max"]))
        if "weapon_cap_min" in entry and "weapon_cap_max" in entry and nd[6].type_id == 0:
            _set_range_knots(buf, nd[6], float(entry["weapon_cap_min"]), float(entry["weapon_cap_max"]), as_int=False)
        if "armor_cap_min" in entry and "armor_cap_max" in entry and nd[7].type_id == 0:
            _set_range_knots(buf, nd[7], float(entry["armor_cap_min"]), float(entry["armor_cap_max"]), as_int=True)
        if "enemy_hp_mult" in entry and "enemy_atk_mult" in entry:
            hp_m = float(entry["enemy_hp_mult"])
            atk_m = float(entry["enemy_atk_mult"])
            if od[3].type_id == 0 and len(od[3].value) >= 2:
                _set_inline_float(buf, od[3].value[0], hp_m)
                _set_inline_float(buf, od[3].value[1], atk_m)
            if nd[3].type_id == 0 and len(nd[3].value) >= 2:
                _set_inline_float(buf, nd[3].value[0], hp_m * 1.8)
                _set_inline_float(buf, nd[3].value[1], atk_m * 1.5)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(buf))
    verified = inspect_mode_config(out_path, slot=slot)
    return {
        "status": "PASS",
        "output": str(out_path),
        "slot": slot,
        "difficulties": verified["difficulties"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    ins = sub.add_parser("inspect")
    ins.add_argument("--game-dir", type=Path)
    ins.add_argument("--config-path", type=Path)
    ins.add_argument("--slot", type=int, default=3)
    ins.add_argument("--result-json", type=Path)

    wr = sub.add_parser("write")
    wr.add_argument("--game-dir", type=Path)
    wr.add_argument("--config-path", type=Path)
    wr.add_argument("--slot", type=int, default=3)
    wr.add_argument("--spec-json", type=Path, required=True)
    wr.add_argument("--out", type=Path, required=True)
    wr.add_argument("--result-json", type=Path)

    args = ap.parse_args(argv)
    try:
        base = resolve_base_config(args.game_dir, args.config_path)
        if args.cmd == "inspect":
            res = inspect_mode_config(base, slot=args.slot)
        else:
            spec = json.loads(Path(args.spec_json).read_text(encoding="utf-8"))
            res = write_mode_config(base, args.out, spec, slot=args.slot)
    except (ModeConfigError, OSError, ValueError) as exc:
        res = {"status": "REFUSED", "error": str(exc)}

    txt = json.dumps(res, ensure_ascii=False)
    print(txt)
    if args.result_json:
        args.result_json.parent.mkdir(parents=True, exist_ok=True)
        args.result_json.write_text(txt, encoding="utf-8")
    return 0 if res.get("status") == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
