from __future__ import annotations

CATALOG_SCHEMA = "EDF6_NATIVE_PROP_CATALOG_V0_1"
CACHE_SCHEMA = "EDF6_NATIVE_PROP_CACHE_V0_1"

# Public mapper-facing catalog. These IDs are stable project-file identifiers.
# Binary/profile bytes are intentionally NOT shipped here; they are derived into a
# local cache from user-supplied game/source files by Tools/build_native_prop_cache.py.
CATALOG = {
    "wooden_box_large": {
        "display_name": "Wooden Box (Large)",
        "model": "com_sk_woodenbox_l1.mdx",
        "stem": "com_sk_woodenbox_l1",
        "collision_group": "com_sk_woodenbox_l1_hk",
        "source_family": "DESERT508",
        "runtime_status": "R16A_FIX4_PASS_VISUAL_COLLISION",
        "product_runtime_status": "CURRENT_MAPTOOLS_MIXED_PASS_VISUAL_COLLISION",
        "native_destruction": "PRESENT_PROFILE",
    },
    "base_tent": {
        "display_name": "Base Tent",
        "model": "com_sk_basetent01.mdx",
        "stem": "com_sk_basetent01",
        "collision_group": "com_sk_basetent01_hk",
        "source_family": "DESERT508",
        "runtime_status": "R16A_FIX4_PASS_VISUAL_COLLISION_DESTRUCTION",
        "product_runtime_status": "CURRENT_MAPTOOLS_MIXED_PASS_VISUAL_COLLISION_DESTRUCTION",
        "native_destruction": "RUNTIME_PASS",
    },
    "forklift": {
        "display_name": "Forklift",
        "model": "kenki_ym_forklift01.mdx",
        "stem": "kenki_ym_forklift01",
        "collision_group": "kenki_ym_forklift01_hk",
        "source_family": "DESERT508",
        "runtime_status": "R16A_FIX4_PASS_VISUAL_COLLISION",
        "product_runtime_status": "CURRENT_MAPTOOLS_MIXED_PASS_VISUAL_COLLISION",
        "native_destruction": "PRESENT_PROFILE",
    },
}

MODEL_TO_ID = {v["model"].casefold(): k for k, v in CATALOG.items()}

def get(catalog_id: str) -> dict:
    try:
        return CATALOG[catalog_id]
    except KeyError:
        raise KeyError(f"unknown native prop catalog id {catalog_id!r}; known={sorted(CATALOG)}")
