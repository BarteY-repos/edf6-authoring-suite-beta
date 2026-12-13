"""Own Tree: a tree modelled outside the game as a new species of a New Map, beside the trees of the game.

The user gives a model (OBJ or FBX), a picture per material and, if wanted, a stump model. Everything else EDF6 needs is
made from the model: the box one bumps into (three numbers in the tree rule), the picture shown from far away and the
distances where it takes over. Own trees live in a vegetation group of their own, added after the groups of the game map,
so they never take the place of a game plant. EDF6 (EDF.dll, read only) walks these groups and multiplies by the cell size
of each, with no fixed number of either.

First version: the tree does not sway and drops no loose leaves; both rule forms are used by trees of the game.
"""
from __future__ import annotations

import functools
import hashlib
import importlib
import json
import math
import re
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np

import native_field_plants as plants
import native_field_trees as trees
import native_foreign_models as nfm

BACKEND = nfm.REPO / "Project" / "Source" / "Backend"
STATIC = BACKEND / "edf6_map_tools" / "Backend" / "Backends" / "static_mdb_adapter" / "Backends" / "static_mdb_v1"
for _p in (STATIC, BACKEND):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from static_mesh_ir import IRCorner, IRTriangle, StaticMeshIR  # noqa: E402

SCHEMA = "edf6-own-tree-v1"
GROUP = "Own Trees"
CELL = 4.0              # one own tree per 4 x 4 m at full brush density; the game's groups use 1 m
MAX_TEXTURE = 1024      # the largest the game's trees use
MAX_TRIANGLES = 60000
MANY_TRIANGLES = 4000   # the trees of IG_HEIGEN507 have up to 1995
PICTURE_HEIGHT = 512
# Height of the tree (m) up to -> distance (m) where the picture takes over; after the trees of IG_HEIGEN507.
VIEW_DISTANCE = ((4.5, 50.0), (8.5, 70.0), (12.5, 100.0), (17.5, 110.0), (25.5, 120.0), (30.5, 150.0), (math.inf, 170.0))
CLIP, SOLID = "edf6_brdf_map_common_clip_rmo", "edf6_brdf_map_common_rmo"


class OwnTreeError(ValueError):
    pass


@functools.lru_cache(maxsize=None)
def _writer():
    """The static model compiler with the `mdb_tool` beside it.

    Another `mdb_tool` (full_map_v3) is usually loaded first in this process; it does not align the vertices of a model
    with several materials, and the compiler refuses its own result.
    """
    names = ("mdb_tool", "generic_static_mdb", "generic_static_mdb_v1_1")
    before = {n: sys.modules.pop(n, None) for n in names}
    sys.path.insert(0, str(STATIC))
    try:
        return importlib.import_module("generic_static_mdb_v1_1")
    finally:
        sys.path.remove(str(STATIC))
        for n in names:
            sys.modules.pop(n, None)
            if before[n] is not None:
                sys.modules[n] = before[n]


# ---- the model

class Model:
    """Triangles of a static model: `tri` (t, 3, 3) holds position, UV and normal numbers, -1 for none."""

    def __init__(self, positions, uvs, normals, tri, material, names):
        self.positions = np.asarray(positions, float).reshape(-1, 3)
        self.uvs = np.asarray(uvs, float).reshape(-1, 2)
        self.normals = np.asarray(normals, float).reshape(-1, 3)
        self.tri = np.asarray(tri, np.int64).reshape(-1, 3, 3)
        self.material = np.asarray(material, np.int64)
        self.names = list(names)
        a, b, c = (self.positions[self.tri[:, i, 0]] for i in range(3))
        keep = np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-12   # a triangle without area has no normal
        self.tri, self.material = self.tri[keep], self.material[keep]
        if not len(self.tri):
            raise OwnTreeError("the model has no triangles")
        used = self.positions[np.unique(self.tri[:, :, 0])]
        self.low, self.high = used.min(0), used.max(0)

    @property
    def height(self) -> float:
        """Metres above the ground; roots below it do not count."""
        return float(self.high[1])

    def corners(self, picked=None):
        tri = self.tri if picked is None else self.tri[picked]
        return self.positions[tri[:, :, 0]]


def _triangulated_obj(text: str) -> str:
    """OBJ faces with more corners as fans, without the records the model compiler does not read (lines, points)."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == "f":
            c = parts[1:]
            out += [f"f {c[0]} {c[i]} {c[i + 1]}" for i in range(1, len(c) - 1)
                    if len({x.split("/")[0] for x in (c[0], c[i], c[i + 1])}) == 3]
        elif parts and parts[0] in {"v", "vt", "vn", "usemtl"}:
            out.append(line)
    return "\n".join(out) + "\n"


def load_model(path: Path) -> Model:
    path = Path(path)
    if not path.is_file():
        raise OwnTreeError(f"model not found: {path}")
    kind = path.suffix.lower()
    if kind == ".obj":
        with tempfile.TemporaryDirectory(prefix="edf6_tree_obj_") as work:
            plain = Path(work) / "model.obj"
            plain.write_text(_triangulated_obj(path.read_text(encoding="utf-8-sig", errors="replace")), encoding="utf-8")
            try:
                mesh = _writer().v1.load_visual_obj(plain)
            except (ValueError, IndexError) as exc:
                raise OwnTreeError(f"{path.name}: {str(exc).split(': ', 1)[-1]}") from exc
        rows, materials = mesh.faces, mesh.materials
    elif kind == ".fbx":
        from fbx_static_adapter import load_fbx_static
        try:
            mesh = load_fbx_static(path, preserve_materials=True, component_groups=False)
        except ValueError as exc:
            text = str(exc)
            if "one static Geometry+Model" in text:
                text = "the FBX must hold one object; join the trunk and the leaves into one object, or export OBJ"
            elif "FBX axis" in text:
                text = "the FBX must be exported with Y up (Forward -Z, Up Y in Blender)"
            elif "skinning" in text:
                text = "the FBX has bones; export the mesh alone"
            raise OwnTreeError(f"{path.name}: {text}") from exc
        rows, materials = mesh.triangles, mesh.materials
    else:
        raise OwnTreeError("a tree model must be OBJ or FBX")
    used = {r.material for r in rows}
    names = [m for m in materials if m in used]
    number = {m: i for i, m in enumerate(names)}
    tri = [[(c.v, -1 if c.vt is None else c.vt, -1 if c.vn is None else c.vn) for c in r.corners] for r in rows]
    return Model(mesh.positions, mesh.uvs, mesh.normals, tri, [number[r.material] for r in rows], names)


def _material_pictures(path: Path) -> dict:
    """Colour picture each material of the file names itself: `map_Kd` of the MTL, the diffuse texture of the FBX."""
    out = {}
    here = path.parent

    def found(name):
        name = name.strip().strip('"').replace("\\", "/")
        for candidate in (here / name, here / Path(name).name, here / "textures" / Path(name).name):
            if name and candidate.is_file():
                return candidate
        return None

    if path.suffix.lower() == ".obj":
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if not line.startswith("mtllib"):
                continue
            library, current = here / line[6:].strip(), None
            for row in library.read_text(encoding="utf-8-sig", errors="replace").splitlines() if library.is_file() else ():
                word, _, rest = row.strip().partition(" ")
                if word == "newmtl":
                    current = rest.strip()
                elif word.casefold() == "map_kd" and current is not None and rest.strip():
                    picture = found(rest) or found(rest.split()[-1])
                    if picture:
                        out[current] = picture
        return out
    import fbx_binary as fb
    try:
        _raw, _version, nodes = fb.read_fbx(path)
        objects = {n.props[0]: n for n in fb.top(nodes, "Objects").children if n.props}
        for link in fb.top(nodes, "Connections").children:
            p = link.props
            if len(p) < 4 or p[0] != "OP" or "diffuse" not in str(p[3]).casefold():
                continue
            texture, material = objects.get(p[1]), objects.get(p[2])
            if texture is None or material is None or texture.name != "Texture" or material.name != "Material":
                continue
            for key in ("RelativeFilename", "FileName"):
                node = texture.child(key)
                picture = found(str(fb.node_value(node))) if node is not None else None
                if picture:
                    out[str(material.props[1]).split("\0")[0]] = picture
                    break
    except (ValueError, KeyError, IndexError, AttributeError, TypeError, struct.error):
        pass                                        # only a convenience: the user can choose the pictures
    return out


PICTURES = (".png", ".tga", ".jpg", ".jpeg", ".webp", ".bmp", ".dds")
NORMAL_WORDS = ("_normal", "-normal", "_nrm", "_nm", "-nm", "_nor", "_n", "normalgl", "normaldx", "normal")


def _guess_pictures(path: Path, names) -> dict:
    """material -> {"texture", "normal"}: what the file names, else a picture named like the material."""
    named = _material_pictures(path)
    files = sorted(p for p in path.parent.iterdir() if p.suffix.lower() in PICTURES)

    def is_normal(p):
        return p.stem.casefold().endswith(NORMAL_WORDS)

    def plain(text):
        return re.sub(r"[^a-z0-9]+", "", text.casefold())

    out = {}
    for name in names:
        colour, key = named.get(name), plain(name)
        if colour is None and key:
            free = [p for p in files if not is_normal(p)]
            colour = next((p for p in free if plain(p.stem) == key), None) or next((p for p in free if key in plain(p.stem)), None)
        normal = None
        if colour is not None:
            base = re.sub(r"[-_](df|diffuse|albedo|basecolor|color|col|d)$", "", colour.stem.casefold())
            normal = next((p for p in files if p != colour and is_normal(p) and p.stem.casefold().startswith(base)), None)
        out[name] = {"texture": str(colour or ""), "normal": str(normal or "")}
    return out


# ---- what is worked out from the model

def trunk_box(model: Model, solid) -> tuple[float, float]:
    """(width, height) of the box one bumps into: the trunk near the ground, and how far up it goes.

    Measured on the game: the width is the trunk at 1 to 2.5 m, the height 0.8 to 1.0 of the bark's
    (camphor of 25 m: trunk 2.98 x 2.77, bark to 17.0, rule 3 x 16 x 3).
    """
    points = model.corners(solid if solid.any() else None)
    top = float(points[:, :, 1].max())
    low, high = (1.0, 2.5) if top >= 6.0 else (0.15 * top, 0.4 * top)
    widths = []
    for y in np.linspace(low, high, 7):
        ring = _cut(points, y)
        if len(ring):
            near = _cluster(ring)
            widths.append(float((near.max(0) - near.min(0)).max()))
    width = float(np.median(widths)) if widths else 0.05 * top
    return max(0.3, round(width, 1)), max(1.0, float(round(0.9 * top)))


def _cut(points, y):
    """Pieces (n, 2 ends, X/Z) where the triangles cross height y."""
    ends, owner = [], []
    for i, j in ((0, 1), (1, 2), (2, 0)):
        a, b = points[:, i], points[:, j]
        cross = np.nonzero((a[:, 1] - y) * (b[:, 1] - y) < 0)[0]
        t = ((y - a[cross, 1]) / (b[cross, 1] - a[cross, 1]))[:, None]
        ends.append((a[cross] + t * (b[cross] - a[cross]))[:, (0, 2)])
        owner.append(cross)
    ends, owner = np.concatenate(ends), np.concatenate(owner)
    order = np.argsort(owner, kind="stable")
    ends, owner = ends[order], owner[order]
    pairs = np.nonzero(owner[:-1] == owner[1:])[0]
    return np.stack([ends[pairs], ends[pairs + 1]], 1) if len(pairs) else np.zeros((0, 2, 2))


def _cluster(pieces):
    """Points of the outline nearest to the origin: branches beside the trunk do not count."""
    keys = np.round(pieces.reshape(-1, 2), 4)
    _u, number = np.unique(keys, axis=0, return_inverse=True)
    number = number.reshape(-1, 2)
    part = np.arange(number.max() + 1)
    while True:                                     # every piece joins its two ends
        low = np.minimum(part[number[:, 0]], part[number[:, 1]])
        new = part.copy()
        np.minimum.at(new, number[:, 0], low)
        np.minimum.at(new, number[:, 1], low)
        new = new[new]
        if (new == part).all():
            break
        part = new
    mine = part[number[:, 0]]
    best = None
    for p in np.unique(mine):
        points = pieces[mine == p].reshape(-1, 2)
        lo, hi = points.min(0), points.max(0)
        away = float(np.linalg.norm(np.maximum(0, np.maximum(lo, -hi))))    # 0 when the origin is inside
        rank = (round(away, 3), -float((hi - lo).max()))
        if best is None or rank < best[0]:
            best = (rank, points)
    return best[1]


def view_distance(height: float) -> float:
    return next(d for limit, d in VIEW_DISTANCE if height <= limit)


def _place(model: Model, solid, scale: float) -> None:
    """Puts the foot of the trunk on the origin when the model stands elsewhere, and scales to metres."""
    points = model.corners(solid if solid.any() else None)
    low, top = points[:, :, 1].min(), points[:, :, 1].max()
    foot = points[points[:, :, 1] <= low + 0.02 * (top - low) + 1e-6]
    middle = (foot.min(0) + foot.max(0)) / 2
    move = np.zeros(3)
    if math.hypot(middle[0], middle[2]) > 0.02 * (top - low):      # else keep the origin the author chose
        move[0], move[2] = -middle[0], -middle[2]
    if model.low[1] > 0.02 * (top - low) or model.high[1] <= 0:    # hangs in the air or lies under the ground
        move[1] = -model.low[1]
    model.positions = (model.positions + move) * scale
    model.low, model.high = (model.low + move) * scale, (model.high + move) * scale


# ---- pictures

def _encoder():
    import authoring_suite_terrain3d_fmep_arrays as encoder
    return encoder


def _picture(path: str) -> np.ndarray:
    path = Path(path)
    if not path.is_file():
        raise OwnTreeError(f"picture not found: {path}")
    if path.suffix.lower() not in {".png", ".tga"}:
        raise OwnTreeError(f"{path.name}: save the picture as PNG or TGA")
    try:
        image = _encoder()._load_png_or_tga_rgba(path)
    except ValueError as exc:
        raise OwnTreeError(f"{path.name}: {exc}") from exc
    for axis in (0, 1):
        size = image.shape[axis]
        want = min(MAX_TEXTURE, max(32, 2 ** round(math.log2(size))))
        if want != size:
            image = _resize(image, axis, want)
    return image


def _resize(image, axis, want):
    """Area average (linear when growing) along one axis, colours weighted by alpha."""
    a = np.moveaxis(image.astype(np.float64), axis, 0)
    a = np.concatenate([a[..., :3] * (a[..., 3:4] / 255.0), a[..., 3:4]], -1)
    size = len(a)
    if want < size:
        total = np.concatenate([np.zeros((1,) + a.shape[1:]), np.cumsum(a, 0)])
        edges = np.arange(want + 1) * size / want
        low = np.minimum(edges.astype(int), size - 1)
        a = np.diff(total[low] + (edges - low).reshape(-1, 1, 1) * a[low], axis=0) * want / size
    else:
        at = np.clip((np.arange(want) + 0.5) * size / want - 0.5, 0, size - 1)
        low = np.minimum(at.astype(int), size - 1)
        t = (at - low).reshape(-1, 1, 1)
        a = a[low] * (1 - t) + a[np.minimum(low + 1, size - 1)] * t
    colour = np.where(a[..., 3:4] > 0, a[..., :3] / np.maximum(a[..., 3:4] / 255.0, 1e-6), 0)
    out = np.clip(np.rint(np.concatenate([colour, a[..., 3:4]], -1)), 0, 255).astype(np.uint8)
    return np.moveaxis(out, 0, axis)


def _dds(image: np.ndarray, *, cutout=False, normal=False) -> bytes:
    import source_texture_v1_recovered as source
    h, w = image.shape[:2]
    mips = int(math.log2(max(w, h))) + 1
    encoder = _encoder()
    return source._dds_header(w, h, mips) + encoder._encode_slice_mip_chain(
        image, mips, dxgi=encoder.DXGI_BC1_UNORM, is_normal=normal, grass_alpha=cutout)


def _plain(colour, size=32) -> np.ndarray:
    return np.full((size, size, 4), (*colour, 255), np.uint8)


def _normal_picture(path: str) -> np.ndarray:
    """EDF6 keeps normals with green along +V (DirectX); Blender and most libraries write them the other way."""
    image = _picture(path).copy()
    image[..., 3] = 255
    if "dx" not in Path(path).stem.casefold():
        image[..., 1] = 255 - image[..., 1]
    return image


# Roughness in red, metal in green, blue as in the game: means of the bark and leaf maps of IG_HEIGEN507.
PACKED = {False: (170, 0, 255), True: (235, 0, 255)}


def far_picture(model: Model, pictures, width_m: float, height_m: float) -> np.ndarray:
    """The tree seen from the front, as the game's own distant pictures show it: feet at the bottom, clear background."""
    scale = 2                                       # drawn twice as large, then averaged
    high = PICTURE_HEIGHT
    wide = min(high, max(64, 2 ** round(math.log2(high * width_m / height_m))))
    H, W = high * scale, wide * scale
    colour = np.zeros((H, W, 3))
    depth = np.full((H, W), -np.inf)
    p = model.positions[model.tri[:, :, 0]]
    sx = (p[:, :, 0] / width_m + 0.5) * W
    sy = (1.0 - p[:, :, 1] / height_m) * H
    normal = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    sun = np.array([0.35, 0.8, 0.5]) / np.linalg.norm([0.35, 0.8, 0.5])
    light = 0.55 + 0.45 * np.abs(normal @ sun)
    det = (sx[:, 1] - sx[:, 0]) * (sy[:, 2] - sy[:, 0]) - (sx[:, 2] - sx[:, 0]) * (sy[:, 1] - sy[:, 0])
    for t in np.nonzero(np.abs(det) > 1e-9)[0]:
        x0, x1 = max(0, int(math.floor(sx[t].min()))), min(W, int(math.ceil(sx[t].max())) + 1)
        y0, y1 = max(0, int(math.floor(sy[t].min()))), min(H, int(math.ceil(sy[t].max())) + 1)
        if x0 >= x1 or y0 >= y1:
            continue
        gx, gy = np.arange(x0, x1) + 0.5 - sx[t, 0], (np.arange(y0, y1) + 0.5 - sy[t, 0])[:, None]
        u = (gx * (sy[t, 2] - sy[t, 0]) - gy * (sx[t, 2] - sx[t, 0])) / det[t]
        v = (gy * (sx[t, 1] - sx[t, 0]) - gx * (sy[t, 1] - sy[t, 0])) / det[t]
        z = p[t, 0, 2] + u * (p[t, 1, 2] - p[t, 0, 2]) + v * (p[t, 2, 2] - p[t, 0, 2])
        ys, xs = np.nonzero((u >= 0) & (v >= 0) & (u + v <= 1) & (z > depth[y0:y1, x0:x1]))
        if not len(ys):
            continue
        a, b = u[ys, xs][:, None], v[ys, xs][:, None]
        uv = model.uvs[model.tri[t, :, 1]]
        at = uv[0] + a * (uv[1] - uv[0]) + b * (uv[2] - uv[0])
        image = pictures[model.material[t]]
        texel = image[(np.mod(at[:, 1], 1.0) * image.shape[0]).astype(int) % image.shape[0],
                      (np.mod(at[:, 0], 1.0) * image.shape[1]).astype(int) % image.shape[1]]
        seen = texel[:, 3] >= 128
        ys, xs = ys[seen], xs[seen]
        colour[ys + y0, xs + x0] = texel[seen, :3] * light[t]
        depth[ys + y0, xs + x0] = z[ys, xs]
    covered = np.isfinite(depth).astype(float)

    def cells(a):
        return a.reshape(high, scale, wide, scale, *a.shape[2:]).mean((1, 3))

    share = cells(covered)
    out = np.zeros((high, wide, 4), np.uint8)
    out[..., :3] = np.clip(cells(colour * covered[..., None]) / np.maximum(share[..., None], 1e-6), 0, 255)
    out[..., 3] = np.where(share >= 0.5, 255, 0)
    out[out[..., 3] == 0] = 0
    return out


# ---- the resources of one tree

def _safe_name(text) -> str:
    name = " ".join(str(text or "").split())
    if not name or len(name) > 40 or not name.isprintable():
        raise OwnTreeError("give the tree a name of 1 to 40 characters")
    return name


def _read_spec(spec) -> dict:
    if not isinstance(spec, dict):
        spec = json.loads(Path(spec).read_text(encoding="utf-8-sig"))
    if not isinstance(spec, dict) or spec.get("schema") != SCHEMA:
        raise OwnTreeError("unsupported own tree file")
    return spec


def _number(spec, key, low, high) -> float:
    """A number the user set; 0 or none means: work it out."""
    value = spec.get(key) or 0
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise OwnTreeError(f"{key.replace('_', ' ')} must be a number")
    if value and not low <= value <= high:
        raise OwnTreeError(f"{key.replace('_', ' ')} must be between {low:g} and {high:g} m")
    return float(value)


def _pictures_for(path: Path, names, chosen) -> dict:
    """material -> paths; what the user chose wins over what was found beside the model."""
    out = _guess_pictures(path, names)
    for name, row in (chosen or {}).items():
        if name in out and isinstance(row, dict):
            out[name].update({k: str(row[k]) for k in ("texture", "normal") if row.get(k) is not None})
    return out


LEAF_WORDS = re.compile(r"leaf|leaves|foliage|crown|branch|needle|frond|twig", re.I)


def inspect(spec) -> dict:
    """What the window shows before anything is made. Pictures are found, not opened, so leaves are told by name here;
    the build tells them by the clear parts of the picture."""
    spec = _read_spec(spec)
    out = {"status": "PASS"}
    if not spec.get("model"):
        raise OwnTreeError("choose the tree model")
    for part in ("model", "stump_model"):
        if not spec.get(part):
            continue
        path = Path(spec[part])
        model = load_model(path)
        pictures = _pictures_for(path, model.names, spec.get("materials"))
        leaves = np.array([bool(LEAF_WORDS.search(n) or LEAF_WORDS.search(Path(pictures[n]["texture"]).stem)) for n in model.names])
        solid = ~leaves[model.material]
        _place(model, solid, 1.0)
        width, height = trunk_box(model, solid)
        out[part] = {
            "height": round(model.height, 2), "width": round(float((model.high - model.low)[[0, 2]].max()), 2),
            "triangles": int(len(model.tri)), "trunk_width": width, "trunk_height": height,
            "view_distance": view_distance(model.height),
            "materials": [{"name": n, "triangles": int((model.material == i).sum()), **pictures[n]} for i, n in enumerate(model.names)],
        }
    return out


def _double_sided(model: Model, cutout):
    """EDF6 draws one side of a triangle, so every leaf of the game has a copy turned round. -> tri, material, normals"""
    tri, material, turned = [model.tri], [model.material], len(model.normals)
    _u, place = np.unique(np.round(model.positions, 3), axis=0, return_inverse=True)
    place = place.reshape(-1)
    for i in np.nonzero(cutout)[0]:
        mine = model.tri[model.material == i]
        different = len(np.unique(np.sort(place[mine[:, :, 0]], axis=1), axis=0))
        if len(mine) >= 1.5 * different:
            continue                                # the model has both sides already
        back = mine[:, ::-1].copy()
        back[:, :, 2] = np.where(back[:, :, 2] >= 0, back[:, :, 2] + turned, -1)
        tri.append(back)
        material.append(np.full(len(back), i))
    normals = np.concatenate([model.normals, -model.normals])
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    return np.concatenate(tri), np.concatenate(material), np.where(length > 1e-9, normals / np.maximum(length, 1e-9), (0.0, 1.0, 0.0))


def _compile(path: Path, chosen, stem, scale_of, work, add):
    """One model as MDB bytes with its pictures added; returns (model, MDB, cutout flag and colour picture per material).

    The model comes back with V counted from the top of the picture, as in the MDB.
    """
    model = load_model(path)
    if len(model.tri) > MAX_TRIANGLES:
        raise OwnTreeError(f"{path.name} has {len(model.tri)} triangles; the limit is {MAX_TRIANGLES}")
    paths = _pictures_for(path, model.names, chosen)
    for i, name in enumerate(model.names):
        if not paths[name]["texture"]:
            raise OwnTreeError(f"choose a picture for the material {name}")
        if (model.tri[model.material == i][:, :, 1] < 0).any():
            raise OwnTreeError(f"the material {name} has no UV map")
    colours = [_picture(paths[n]["texture"]) for n in model.names]
    cutout = np.array([(c[..., 3] < 128).mean() > 0.001 for c in colours])
    _place(model, ~cutout[model.material], scale_of(model))
    tri, material, normals = _double_sided(model, cutout)
    model.uvs = model.uvs * (1.0, -1.0) + (0.0, 1.0)     # OBJ and FBX count V from the bottom of the picture
    config = {}
    for i, name in enumerate(model.names):
        colour, clip, normal = colours[i].copy(), bool(cutout[i]), paths[name]["normal"]
        if not clip:
            colour[..., 3] = 255
        config[f"m{i}"] = {"profile": CLIP if clip else SOLID, "textures": {
            "albedo": add(_dds(colour, cutout=clip), "df"),
            "normal": add(_dds(_normal_picture(normal) if normal else _plain((128, 128, 255)), normal=bool(normal)), "nm"),
            "packed": add(_dds(_plain(PACKED[clip])), "pr")}}
    ir = StaticMeshIR(
        positions=[tuple(p) for p in model.positions.tolist()], uvs=[tuple(p) for p in model.uvs.tolist()],
        normals=[tuple(p) for p in normals.tolist()],
        triangles=[IRTriangle(tuple(IRCorner(v, t, n if n >= 0 else None) for v, t, n in corners), f"m{m}", "tree")
                   for corners, m in zip(tri.tolist(), material.tolist())],
        materials=[f"m{i}" for i in range(len(model.names))], groups=["tree"])
    out = work / f"{stem}.mdb"
    _writer().compile_static_ir(ir, stem, out, {"materials": config})
    return model, out.read_bytes(), cutout, colours


def build(spec, work: Path, progress=lambda fraction, text: None) -> dict:
    """Everything one own tree adds to a map: RAB rows, the rule, the species and the stump for the MAD."""
    spec = _read_spec(spec)
    name = _safe_name(spec.get("name"))
    if not spec.get("model"):
        raise OwnTreeError("choose the tree model")
    height = _number(spec, "height", 0.3, 120.0)
    width, box_height = _number(spec, "trunk_width", 0.1, 20.0), _number(spec, "trunk_height", 0.5, 120.0)
    far = _number(spec, "view_distance", 10.0, 1000.0)
    work = Path(work)
    compress = nfm._tool("cmpl_tool").compress_exact
    lod_of = nfm._tool("map_author_compiler")._make_lod_dds
    rows = {}

    def add(dds, kind):
        """A picture under a name made from its content: trees that use the same one share it."""
        stem = f"ot_{hashlib.sha256(dds).hexdigest()[:12]}-{kind}"
        rows[f"{stem}.dds"] = ("HD-TEXTURE", 1, dds)
        rows[f"{stem}.lod.dds"] = ("TEXTURE", 0, lod_of(dds)[0])
        return f"{stem}.dds"

    progress(0.1, "Reading the tree model")
    scale = {}

    def scale_of(model):
        above = float(model.high[1]) if model.low[1] <= 0 < model.high[1] else float(model.high[1] - model.low[1])
        scale["tree"] = height / above if height else 1.0
        return scale["tree"]

    model, body, cutout, colours = _compile(Path(spec["model"]), spec.get("materials"), "tree", scale_of, work, add)
    if not 0.3 <= model.height <= 120.0:
        raise OwnTreeError(f"the tree is {model.height:.2f} m tall; set the height you want")
    solid = ~cutout[model.material]
    made_width, made_height = trunk_box(model, solid)
    width, box_height, far = width or made_width, box_height or made_height, far or view_distance(model.height)

    progress(0.4, "Drawing the picture seen from far away")
    picture_width = max(0.5, 2.0 * float(np.abs([model.low[0], model.high[0]]).max()))
    picture = far_picture(model, colours, picture_width, model.height)
    if not picture[..., 3].any():
        raise OwnTreeError("nothing of the tree is visible from the front; check the pictures")

    stump = None
    if spec.get("stump_model"):
        progress(0.55, "Reading the stump model")
        stump = _compile(Path(spec["stump_model"]), spec.get("materials"), "stump", lambda _m: scale["tree"], work, add)

    # One name for the model, the rule and the species, made from what they hold.
    slug = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")[:16].strip("_") or "tree"
    far_dds = _dds(picture, cutout=True)
    digest = hashlib.sha256(repr((name, width, box_height, far)).encode() + body + far_dds + (stump[1] if stump else b""))
    stem = f"ot_{slug}_{digest.hexdigest()[:8]}"
    rows[f"{stem}.mdb"] = ("MODEL", 0, body)
    rows[f"{stem}_lod.dds"] = ("TEXTURE", 0, far_dds)
    strings = [stem, f"{stem}_lod"]
    if stump:
        rows[f"{stem}_kabu.mdb"] = ("MODEL", 0, stump[1])
        strings.append(f"{stem}_kabu")
    rule = {"rules": [
        [[[1.0, [0]]], [width, box_height, width], 2, [[1.0, [2]]] if stump else 0, [1000], [min(50.0, far), far], ["樹木"], 0],
        [[[1.0, [1]]], [[picture_width, 0.0], [model.height, 0.0]], 1],
        # No loose leaves and no swaying parts, as nw_koyoj1grndaiss.trb and nw_koyoj1grndirs.trb of the game.
        [0, 1, [2.0, 1.5], [2.5, 0.75], [5.0, 1.0], [6.0, 0.25], [0], [20.0], [0.2, 0.5], 0],
        [0, 0]], "strings": strings}
    warnings = []
    if len(model.tri) > MANY_TRIANGLES:
        warnings.append(f"The model has {len(model.tri)} triangles; the trees of the game have up to 2000. Many of these trees may slow the game down.")
    if not cutout.any():
        warnings.append("No picture has clear parts, so leaves are drawn as full cards. Use a PNG or TGA with transparency for leaves.")
    elif not solid.any():
        warnings.append("Every picture has clear parts, so the trunk was measured on the leaves. Check the trunk width.")
    ir = None
    if stump:
        m = stump[0]
        bark = ~stump[2][m.material]
        ir = {"positions": m.positions.tolist(), "faces": [{"v": t} for t in m.tri[bark if bark.any() else slice(None)][:, :, 0].tolist()]}
    return {
        "info": {"name": name, "rule": f"{stem}.trb", "files": sorted(rows), "height": round(model.height, 2),
                 "trunk_width": round(width, 2), "trunk_height": round(box_height, 2), "view_distance": far,
                 "triangles": int(len(model.tri)), "stump": f"{stem}_kabu" if stump else "",
                 "leaves": [n for n, c in zip(model.names, cutout) if c], "solid": [n for n, c in zip(model.names, cutout) if not c]},
        "rule": trees.write_rule(rule), "species_file": f"{stem}.tree", "stump_ir": ir, "warnings": warnings,
        "record": struct.pack("<Iii13f", 1, 0, 0, 0.0, 0.2, 0.7, 0.3, 0.0, 0.0, 1.0, model.height, 1.0, 1.0, model.height, 1.0, 0.0),
        "rows": [{"name": n, "type": t, "hd": hd, "blob": compress(data)} for n, (t, hd, data) in sorted(rows.items())],
    }


# ---- the own group in the FMB

def detach(fmb: bytes, heights) -> tuple[bytes, list, dict | None]:
    """The terrain and its plant heights without the own group, and the group with the height of every tree."""
    groups, jitters = plants.read_table(fmb)
    own, rest, out, at = None, [], [], 0
    for g in groups:
        count = len(g["kinds"]) - g["kinds"].count(255)
        mine = list(heights[at:at + count])
        at += count
        if g["name"] == GROUP:
            if own is not None:
                raise OwnTreeError("this map has two groups of own trees")
            own = {**g, "heights": mine, "table": jitters}
        else:
            rest.append(g)
            out += mine
    if at != len(heights):
        raise OwnTreeError("plant height count does not match the terrain")
    return (plants.write_table(fmb, rest, jitters) if own else fmb), out, own


def attach(fmb: bytes, heights, own: dict | None) -> tuple[bytes, list]:
    """`detach` turned round. When the map got another jitter table, each tree keeps the nearest place in its cell."""
    if own is None:
        return fmb, list(heights)
    groups, jitters = plants.read_table(fmb)
    if any(g["name"] == GROUP for g in groups):
        raise OwnTreeError("this map already has a group of own trees")
    if len(groups) >= 64:
        raise OwnTreeError("this map has no room for another vegetation group")
    group = {k: v for k, v in own.items() if k not in ("heights", "table")}
    if tuple(jitters) != tuple(own["table"]):
        if groups:
            new, old = np.array(jitters), np.array(own["table"])
            near = [int(np.abs(new[:, 1:3] - old[i, 1:3]).sum(1).argmin()) for i in range(256)]
            group["jitters"] = bytes(near[j] for j in group["jitters"])
        else:
            jitters = own["table"]
    return plants.write_table(fmb, groups + [group], jitters), list(heights) + list(own["heights"])


def new_group(half: float) -> dict:
    cells = max(1, math.floor(2.0 * half / CELL + 1e-6))       # whole cells only: no tree beside the ground
    return {"name": GROUP, "cell": CELL, "cols": cells, "rows": cells, "ox": -half, "oz": -half,
            "kinds": b"\xff" * (cells * cells), "jitters": bytes(cells * cells), "types": [], "heights": [], "table": default_jitters()}


def default_jitters() -> tuple:
    """Turn, place in the cell and size for a map without plants of the game; the same every time."""
    out = []
    for i in range(256):
        turn, x, z, size = (int.from_bytes(hashlib.sha256(struct.pack("<II", i, k)).digest()[:3], "little") / 2 ** 24 for k in range(4))
        out.append(struct.unpack("<4f", struct.pack("<4f", turn * 2 * math.pi, x, z, size)))
    return tuple(out)


def stump_body(ir: dict, name: str, work: Path) -> Path:
    """A MAD that holds only the stump, named as EDF6 looks for it. Triangles face out, as in the stumps of the game."""
    import editor_full_map_adapter as adapter
    profile, *_rest = adapter._profile_entries()
    out = Path(work) / "stump.MAD"
    adapter._mad_with_ordinals(profile["profile"] / "Collision/floatingislands01.mad",
                               [{"id": name, "stem": name, "body_name": f"{name}.{name}", "leaf_irs": [ir], "collision_identity_ordinal": 0}], out)
    return out
