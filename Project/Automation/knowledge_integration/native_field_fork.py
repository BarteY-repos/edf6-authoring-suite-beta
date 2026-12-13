"""F2 packaging: put an edited Field FMB into a native map copy under a new terrain stem.

What references the main Field stem (checked on retail IG_HEIGEN507, read-only):
- MAC: UTF-16 `<stem>.fmb` (externals) and `<stem>.fmep` (MAPB T1 name);
- RAB: Field texture arrays `<family>_color(.lod).dds`, `<family>_normal(.lod).dds`: named after the
  MAP, not the FMB (IG_PLATEAU with ig_sangaku603.fmb has ig_plateau_color.dds, and so on for all six
  maps whose FMB has another name; no file holds these names, so the game must build them);
- MAD: collision body name `<stem>.<Model>` in the Havok string table and its JSON user data.
Distant-view FMBs (`<stem>_enkei*`) have their own names and stay untouched.

The new stem has the same length, so MAC and MAD strings are replaced in place (no offset
moves). RAB gets *aliases*: the four texture entries are added again under the new map name through
the existing `rab_tool` (which rebuilds its sorted lookup table byte-exactly), the old names stay.
The FMB bytes come from the existing NAT-14/F2 writer (`native_fmb_vertex_edit`).
The MAD's Field collision is rebuilt by F4 (`native_field_mad_rebuild`) before the body is
renamed; a map whose collision is not per-leaf terrain is refused. NAV follows the ground (`native_field_nav`) or is reported stale.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parents[1] / "Source" / "Backend" / "edf6_map_tools" / "Backend" / "Backends" / "full_map_v3" / "CompilerRuntime"
if str(RUNTIME) not in sys.path:
    sys.path.insert(0, str(RUNTIME))

import native_fmb_vertex_edit as fmb_writer  # noqa: E402

TEXTURE_SUFFIXES = ("_color.dds", "_color.lod.dds", "_normal.dds", "_normal.lod.dds")
_ALPHABET = "abcdefghijklmnopqrstuvwxyz"


class FieldForkError(ValueError):
    pass


def new_field_stem(old_stem: str, fork_family: str, taken: set[str]) -> str:
    """Same-length stem: the last three characters replaced by a tag derived from the fork."""
    old = old_stem.lower()
    if len(old) < 6 or not re.fullmatch(r"[a-z0-9_]+", old):
        raise FieldForkError(f"unsupported Field stem {old_stem!r}")
    digest = hashlib.sha256(fork_family.upper().encode("ascii")).digest()
    for attempt in range(64):
        tag = "".join(_ALPHABET[(digest[(attempt * 3 + i) % len(digest)] + attempt) % 26] for i in range(3))
        candidate = old[:-3] + tag
        if candidate != old and candidate.upper() not in taken:
            return candidate
    raise FieldForkError("no free Field stem")


def _replace_exact(data: bytes, old: bytes, new: bytes, terminators: tuple[bytes, ...], expected: int | None) -> tuple[bytes, int]:
    """Replace `old` only where it is a whole string (followed by one of `terminators`)."""
    if len(old) != len(new):
        raise FieldForkError("in-place rename needs equal lengths")
    out = bytearray(data)
    count = 0
    start = 0
    while True:
        at = data.find(old, start)
        if at < 0:
            break
        after = data[at + len(old):at + len(old) + max(len(t) for t in terminators)]
        if any(after.startswith(t) for t in terminators):
            out[at:at + len(old)] = new
            count += 1
        start = at + 1
    if expected is not None and count != expected:
        raise FieldForkError(f"expected {expected} exact '{old[:40]!r}' strings, found {count}")
    return bytes(out), count


def rename_in_mac(mac: bytes, old_stem: str, new_stem: str) -> tuple[bytes, dict]:
    out = mac
    report = {}
    for ext in (".fmb", ".fmep"):
        old = (old_stem.lower() + ext).encode("utf-16le")
        new = (new_stem + ext).encode("utf-16le")
        # .fmb: one externals.sgo entry; .fmep: every MAPB name of the Field placement (2 on HEIGEN507).
        out, n = _replace_exact(out, old, new, (b"\x00\x00",), 1 if ext == ".fmb" else None)
        if n < 1:
            raise FieldForkError(f"MAC names no {old_stem}{ext}")
        report[ext] = n
    return out, report


def _rename_authored_polymsh(mad: bytes, old_stem: str, new_stem: str, json_name: re.Pattern) -> tuple[bytes, dict]:
    """Rename R82's exact typed collision body name and its JSON mirror."""
    from native_field_mad_rebuild import _Mad, _find_field_body, FieldCollisionError

    try:
        parsed = _Mad(mad)
        row, name = _find_field_body(parsed, old_stem)
        if name.casefold() != (old_stem + ".polymsh").casefold():
            raise FieldForkError("authored Field MAD body identity mismatch")
        at, count = parsed.item(parsed.u32(row + 20), "char")
        before = name.encode("ascii")
        after = new_stem.encode("ascii") + before[len(old_stem):]
        if len(before) != len(after) or count < len(before) or parsed.d[at:at+len(before)] != before:
            raise FieldForkError("authored Field MAD body rename changed length or identity")
        parsed.d[at:at+len(before)] = after
        out, count_json = json_name.subn(lambda match: match.group(1) + after + match.group(2), parsed.output())
        if not count_json or len(out) != len(mad):
            raise FieldForkError("authored Field MAD JSON name mirror is missing")
        _, reread = _find_field_body(_Mad(out), new_stem)
        if reread != after.decode("ascii"):
            raise FieldForkError("authored Field MAD name did not survive re-read")
        return out, {"body_name_strings_renamed": 1 + count_json}
    except FieldCollisionError as exc:
        raise FieldForkError(f"authored Field MAD rename refused: {exc}") from exc


def rename_in_mad(mad: bytes, old_stem: str, new_stem: str) -> tuple[bytes, dict]:
    """Rename the main Field collision body (string table + JSON user data); enkei bodies untouched."""
    # The R82 authored compiler uses a .polymsh suffix. Resolve the real
    # body item rather than guessing from bytes before a name (a Havok
    # binary item may have a printable byte immediately before the stem).
    authored = re.compile(rb'(?i)("name"\s*:\s*")' + re.escape((old_stem + ".polymsh").encode("ascii")) + rb'(")')
    if authored.search(mad):
        return _rename_authored_polymsh(mad, old_stem, new_stem, authored)
    pattern = re.compile(rb"(?i)" + re.escape(old_stem.lower().encode("ascii")) + rb"\.([A-Za-z0-9_]+)(?=[\x00\"])")
    out = bytearray(mad)
    renamed = []
    for m in pattern.finditer(mad):
        model = m.group(1)
        if model.lower() != old_stem.lower().encode("ascii"):
            continue  # e.g. ig_heigen507_enkeiup.ig_Heigen507_enkeiUp never matches (the stem is followed by '_')
        new_model = _case_like(model, new_stem.encode("ascii"))
        replacement = new_stem.encode("ascii") + b"." + new_model
        if len(replacement) != m.end() - m.start():
            raise FieldForkError("MAD body rename changed length")
        out[m.start():m.end()] = replacement
        renamed.append(m.start())
    if not renamed:
        raise FieldForkError("main Field collision body name not found in MAD")
    return bytes(out), {"body_name_strings_renamed": len(renamed)}


def _case_like(template: bytes, new: bytes) -> bytes:
    """Keep the upper/lower pattern of the original model name (ig_Heigen507 -> ig_Heigenxyz)."""
    out = bytearray(new)
    for i, c in enumerate(template[:len(new)]):
        if 65 <= c <= 90 and 97 <= out[i] <= 122:
            out[i] -= 32
    return bytes(out)


def add_rab_texture_aliases(rab: bytes, old_family: str, new_family: str) -> tuple[bytes, dict]:
    """Add the Field texture arrays again under the new map name (old names stay).

    Aliases duplicate the texture payloads (~38 MB on IG_HEIGEN507). A map without arrays is
    returned unchanged.
    """
    import rab_tool  # noqa: PLC0415 (retained CompilerRuntime reader/writer)
    parsed = rab_tool.parse_ssa_bytes(rab)
    if not any(e["name"].lower().startswith(old_family.lower() + "_") and e["name"].lower().endswith(TEXTURE_SUFFIXES)
               for e in parsed["entries"]):
        return rab, {"texture_aliases_added": []}
    if rab_tool.build_ssa(parsed["entries"], parsed["ver"], parsed["types"], preserve_order=True) != rab:
        raise FieldForkError("RAB no-op rebuild is not byte-exact; refusing to add aliases")
    by_name = {e["name"].lower(): e for e in parsed["entries"]}
    added = []
    entries = list(parsed["entries"])
    for suffix in TEXTURE_SUFFIXES:
        source = by_name.get(old_family.lower() + suffix)
        if source is None:
            continue
        alias = dict(source)
        alias["name"] = new_family.lower() + suffix
        if alias["name"] in by_name:
            raise FieldForkError(f"RAB already has {alias['name']}")
        entries.append(alias)
        added.append(alias["name"])
    if not added:
        return rab, {"texture_aliases_added": []}
    out = rab_tool.build_ssa(entries, parsed["ver"], parsed["types"], preserve_order=True)
    check = {e["name"].lower(): e for e in rab_tool.parse_ssa_bytes(out)["entries"]}
    for name in added:
        suffix = next(sfx for sfx in TEXTURE_SUFFIXES if name.lower().endswith(sfx))
        old = by_name[old_family.lower() + suffix]
        if check[name.lower()]["blob"] != old["blob"]:
            raise FieldForkError("RAB alias payload differs from its source entry")
    for name, entry in by_name.items():
        if check[name]["blob"] != entry["blob"]:
            raise FieldForkError("existing RAB entry changed while adding aliases")
    return out, {"texture_aliases_added": added}


def load_height_points(path: Path) -> dict:
    doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if (not isinstance(doc, dict) or doc.get("format") not in (fmb_writer.HEIGHT_POINTS_FORMAT, fmb_writer.XYZ_POINTS_FORMAT) or
            not isinstance(doc.get("points"), list) or not doc.get("source_fmb") or not doc.get("source_fmb_sha256")):
        raise FieldForkError("unsupported Field height edit document")
    return doc


def is_xyz(doc: dict | None) -> bool:
    """A 3D mesh (cave) edit: vertices move in X, Y and Z, not only up and down."""
    return bool(doc) and doc.get("format") == fmb_writer.XYZ_POINTS_FORMAT


def load_paint_points(path: Path) -> dict:
    import native_field_paint as paint  # noqa: PLC0415
    doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if (not isinstance(doc, dict) or doc.get("format") != paint.FORMAT or
            not isinstance(doc.get("points"), list) or not doc.get("source_fmb") or not doc.get("source_fmb_sha256")):
        raise FieldForkError("unsupported Field paint document")
    return doc


def paint_field_fmb(fmb: bytes, doc: dict, tool_root: Path, game=None, arrays=None) -> tuple[bytes, dict]:
    """P3b: after a height edit, if there is one (the caller checks the source identity). `game` and `arrays`
    (native_field_materials) are needed when the paint names materials of other maps."""
    import native_field_paint as paint  # noqa: PLC0415
    tool = fmb_writer.load_canonical_tool(Path(tool_root))
    try:
        points, extra = doc["points"], {}
        if doc.get("materials"):
            import native_field_materials as materials  # noqa: PLC0415
            fmb, points, extra = materials.extend(fmb, doc["materials"], points, game, arrays)
        out, report = paint.apply_paint(fmb, tool, points)
        return out, {**report, **extra}
    except ValueError as exc:
        raise FieldForkError(f"Field paint refused: {exc}") from exc


def edit_field_fmb(fmb: bytes, doc: dict, tool_root: Path) -> tuple[bytes, dict]:
    if hashlib.sha256(fmb).hexdigest() != str(doc["source_fmb_sha256"]).lower():
        raise FieldForkError("Field height edit was made for a different FMB")
    tool = fmb_writer.load_canonical_tool(Path(tool_root))
    edit = fmb_writer.edit_xyz_points if is_xyz(doc) else fmb_writer.edit_heightfield_points
    try:
        return edit(fmb, tool, [tuple(p) for p in doc["points"]], str(doc["source_fmb_sha256"]).lower())
    except ValueError as exc:
        raise FieldForkError(f"Field FMB edit refused: {exc}") from exc


def rebuild_field_mad(mad: bytes, source_fmb: bytes, edited_fmb: bytes, tool_root: Path, stem: str,
                      xyz: bool = False) -> tuple[bytes, dict]:
    import native_field_mad_rebuild as f4  # noqa: PLC0415
    tool = fmb_writer.load_canonical_tool(Path(tool_root))
    rebuild = f4.rebuild_field_collision_xyz if xyz else f4.rebuild_field_collision
    try:
        return rebuild(mad, source_fmb, edited_fmb, tool, stem)
    except ValueError as exc:
        raise FieldForkError(f"Field collision rebuild refused: {exc}") from exc


def field_placement(placements: list, stem: str) -> dict:
    """The one MAPB placement of this Field; a turned or repeated Field is refused."""
    found = [p for p in placements if Path(str(p["asset_name"])).name.lower() == stem.lower() + ".fmep"]
    if len(found) != 1:
        raise FieldForkError(f"expected one placement of {stem}.fmep, found {len(found)}")
    if any(v != 0.0 for v in found[0]["rotation_deg"]):
        raise FieldForkError("the Field placement is rotated; terrain edit unsupported")
    return found[0]


def nav_ground(fields: list, tool_root: Path):
    """The change of all edited Fields of a map, with the ground that stays."""
    import native_field_nav as nav  # noqa: PLC0415
    tool = fmb_writer.load_canonical_tool(Path(tool_root))
    ground = nav.Ground()
    try:
        edited = [f for f in fields if f["sculpted"] is not None]
        for f in edited:
            # A 3D (cave) edit: the NAV follows the height change of the floor it stands on.
            add = ground.add_xyz if f.get("xyz") else ground.add
            add(tool, f["source"], f["sculpted"], f["nav"]["placement"])
        own = {hashlib.sha256(f["source"]).hexdigest() for f in edited}
        seen = set()
        for f in edited:
            ground.add_still(tool, f["source"], f["nav"]["placement"], f["sculpted"])
            for fmb, placement in f["nav"]["others"]:
                key = hashlib.sha256(fmb).hexdigest()
                if key not in own and key not in seen:
                    seen.add(key)
                    ground.add_still(tool, fmb, placement)
    except ValueError as exc:
        raise FieldForkError(f"NAV ground refused: {exc}") from exc
    return ground


def follow_nav(hkt: bytes, ground, objects=()) -> tuple[bytes, dict]:
    import native_field_nav as nav  # noqa: PLC0415
    try:
        out, report = nav.follow(hkt, ground, objects)
        if out != hkt:
            nav.verify(out)
        return out, report
    except (ValueError, IndexError, KeyError, struct.error) as exc:
        raise FieldForkError(f"NAV refused: {exc}") from exc


def move_field_plants(mac: bytes, source_fmb: bytes, edited_fmb: bytes, tool_root: Path,
                      placement=(0.0, 0.0, 0.0), others=(), stored_mac: bytes | None = None) -> tuple[bytes, dict]:
    import native_field_plants as plants  # noqa: PLC0415
    tool = fmb_writer.load_canonical_tool(Path(tool_root))
    try:
        return plants.move_plants(mac, source_fmb, edited_fmb, tool, placement, others, stored_mac)
    except ValueError as exc:
        raise FieldForkError(f"Field plants refused: {exc}") from exc
