#!/usr/bin/env python3
"""K37 W-005: verified native Terrain3D palette RGBA8 -> recovered R82 BC1 DDS.

Source texture COMPILATION ONLY: no material-ID mapping, UV3, FieldRender Mass,
FMB writer, g_mass or EDF6 pixel parity. The retained Source Texture V1 owns
encoding, mip generation and normal downsampling. Fail closed on sources whose
native alpha/format/dimensions cannot be represented by that existing codec.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

from authoring_suite_terrain3d_color_projection_analysis import (
    K23ColorProjectionError, _full_rgba8_mipmap_size, _load_verified_k22_archive,
)

TEXTURE_SOURCE = Path(__file__).resolve().parent / "edf6_map_tools/source_texture_v1_recovered.py"
PINNED_TEXTURE_SOURCE_SHA256 = "4dda8c40cb8cf9815078dbd37db2b66bdf62f3a79299d182c8a4bd3384fdacfb"
PALETTE_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}$")
MAX_CHANNEL_BYTES = 32 * 1024 * 1024


class PaletteDDSBridgeError(ValueError):
    pass


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def retained_codec():
    if not TEXTURE_SOURCE.is_file() or sha(TEXTURE_SOURCE.read_bytes()) != PINNED_TEXTURE_SOURCE_SHA256:
        raise PaletteDDSBridgeError("retained R82 Source Texture V1 codec SHA drift")
    spec = importlib.util.spec_from_file_location("_k37_pinned_r82_source_texture", TEXTURE_SOURCE)
    if spec is None or spec.loader is None:
        raise PaletteDDSBridgeError("R82 Source Texture V1 codec unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _image(raw: bytes, channel: dict, codec, where: str):
    width, height = channel["width"], channel["height"]
    if channel["format"] != 5:
        raise PaletteDDSBridgeError(f"{where} requires Godot RGBA8 format 5")
    if (type(width) is not int or type(height) is not int or
            not codec.MIN_DIM <= width <= codec.MAX_DIM or not codec.MIN_DIM <= height <= codec.MAX_DIM or
            width & (width - 1) or height & (height - 1)):
        raise PaletteDDSBridgeError(f"{where} dimensions incompatible with retained Source Texture V1")
    full_size, _ = _full_rgba8_mipmap_size(width, height)
    base_size = width * height * 4
    if len(raw) not in {base_size, full_size} or len(raw) > MAX_CHANNEL_BYTES:
        raise PaletteDDSBridgeError(f"{where} unqualified raw RGBA8 mip layout")
    # Use the actual verified mip-zero bytes, not Godot's old mip chain: the
    # retained R82 codec deterministically creates a new complete BC1 chain.
    pixels = tuple(tuple(raw[i:i+4]) for i in range(0, base_size, 4))
    image = codec.SourceImage(width, height, pixels, "GODOT_RGBA8_VERIFIED_K22")
    try:
        codec.validate_image(image, allow_alpha=False)
    except codec.SourceTextureError as exc:
        raise PaletteDDSBridgeError(f"{where}: {exc}") from exc
    return image, full_size == len(raw) and full_size != base_size


def compile_verified_palette(paint_manifest: Path, output_dir: Path, *, palette_ids: list[int],
                             channels: tuple[str, ...] = ("albedo", "normal")) -> dict:
    """Compile selected authored channels without guessing missing material slots."""
    path, doc, manifest_sha = _load_verified_k22_archive(paint_manifest)
    if (not isinstance(palette_ids, list) or not 1 <= len(palette_ids) <= 8 or
            any(type(sid) is not int or not 0 <= sid < 32 for sid in palette_ids) or
            len(set(palette_ids)) != len(palette_ids)):
        raise PaletteDDSBridgeError("select 1..8 distinct Terrain3D palette IDs")
    if not channels or len(set(channels)) != len(channels) or any(c not in {"albedo", "normal"} for c in channels):
        raise PaletteDDSBridgeError("only explicit unique albedo/normal channels are in bounded scope")
    codec = retained_codec()
    by_id = {p["id"]: p for p in doc["palette"] if not p["empty"]}
    asset_id = doc["asset_id"]
    if not PALETTE_ID_RE.fullmatch(asset_id):
        raise PaletteDDSBridgeError("asset_id is unsafe for portable DDS basename")
    staged = []
    for sid in palette_ids:
        row = by_id.get(sid)
        if row is None:
            raise PaletteDDSBridgeError(f"palette ID {sid} missing from verified source")
        for channel_name in channels:
            channel = row["channels"].get(channel_name)
            if channel is None:
                raise PaletteDDSBridgeError(f"palette {sid} has no authored {channel_name} image")
            source_path = path.parent / channel["file"]
            if source_path.is_symlink() or not source_path.is_file() or source_path.stat().st_size > MAX_CHANNEL_BYTES:
                raise PaletteDDSBridgeError("verified palette input missing, symlinked or oversized")
            raw = source_path.read_bytes()
            if sha(raw) != channel["sha256"]:
                raise PaletteDDSBridgeError("source palette changed after K22 verification")
            image, had_source_mips = _image(raw, channel, codec, f"palette {sid} {channel_name}")
            role = "ALBEDO" if channel_name == "albedo" else "NORMAL"
            try:
                dds = codec.encode_dds(image, role=role)
            except codec.SourceTextureError as exc:
                raise PaletteDDSBridgeError(f"R82 Source Texture V1 rejected palette {sid} {channel_name}: {exc}") from exc
            name = f"{asset_id}_palette{sid:02d}_{channel_name}_{sha(raw)[:16]}.dds"
            staged.append((name, dds, {"palette_id": sid, "source_channel": channel_name,
                                        "source_sha256": sha(raw), "derived_dds_sha256": sha(dds),
                                        "dds_file": name, "width": image.width, "height": image.height,
                                        "source_had_mip_chain": had_source_mips, "derived_format": "BC1_DXT1_CLASSIC_FULL_MIP",
                                        "compiler_role": role}))

    dest = Path(output_dir)
    if dest.is_symlink() or (dest.exists() and (not dest.is_dir() or any(dest.iterdir()))):
        raise PaletteDDSBridgeError("output must be a new/empty non-symlink directory")
    # Everything above is checked before touching output. No stale DDS may be
    # silently reused or overwritten in a user source directory.
    dest.mkdir(parents=True, exist_ok=True)
    for name, dds, _receipt in staged:
        (dest / name).write_bytes(dds)
    return {
        "schema": "EDF6_K37_W005_VERIFIED_TERRAIN3D_PALETTE_TO_R82_DDS_V1",
        "status": "SOURCE_DDS_COMPILE_PASS__NOT_3UV_OR_G_MASS_MAPPING",
        "source_paint_manifest_sha256": manifest_sha,
        "asset_id": asset_id,
        "retained_codec_sha256": PINNED_TEXTURE_SOURCE_SHA256,
        "files": [receipt for _name, _dds, receipt in staged],
        "limitations": ["NO_3UV_COORDINATE_OR_G_MASS_MAPPING", "NO_MATERIAL_ID_MATCH",
                        "NO_ROUGHNESS_METALLIC_AO_OCCLUSION_DIRT_ASSIGNMENT",
                        "NO_SHADER_TINT_COLOR_SPACE_PIXEL_PARITY", "NO_GAME_RUNTIME_EVIDENCE"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paint_manifest", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--palette-id", action="append", required=True, type=int)
    parser.add_argument("--channel", action="append", choices=("albedo", "normal"))
    args = parser.parse_args()
    try:
        report = compile_verified_palette(args.paint_manifest, args.output_dir,
                                          palette_ids=args.palette_id,
                                          channels=tuple(args.channel) if args.channel else ("albedo", "normal"))
    except (OSError, K23ColorProjectionError, PaletteDDSBridgeError) as exc:
        parser.exit(2, f"BLOCKED: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
