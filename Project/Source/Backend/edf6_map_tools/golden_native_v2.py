from __future__ import annotations

GOLDEN_V2_AUTHORITY = "V26_5_FIX4_FULL_RUNTIME_PASS_2026-09-20"
GOLDEN_V2_EXPECTED = (
    {"model": "eu1_ym_eusignal01.mdx", "instance_id": "gold_native_v2_signal_01", "location": (40.0, 1.0, 40.0), "rotation_z": 0.0},
    {"model": "eu1_nw_dentei01.mdx", "instance_id": "gold_native_v2_dentei_01", "location": (180.0, 1.0, 70.0), "rotation_z": 0.25},
    {"model": "ym_so_sin_parkbench01.mdx", "instance_id": "gold_native_v2_parkbench_01", "location": (330.0, 1.0, 330.0), "rotation_z": -0.35},
)

def expected_models():
    return tuple(row["model"] for row in GOLDEN_V2_EXPECTED)

def resolve_golden_v2_profiles(cache: dict, qualification: dict) -> list[dict]:
    if not isinstance(cache, dict) or cache.get("schema") != "EDF6_NATIVE_PROP_CACHE_V2" or cache.get("status") != "PASS_OFFLINE_CACHE_V2":
        raise ValueError("Golden V2 requires a valid NATIVE_PROP_CACHE_V2.json")
    if not isinstance(qualification, dict) or qualification.get("schema") != "EDF6_NATIVE_REUSE_V2_RUNTIME_QUALIFICATION_V1":
        raise ValueError("Golden V2 runtime qualification report is invalid")
    profiles = cache.get("profiles") or {}
    qrows = qualification.get("profiles") or {}
    out = []
    for target in GOLDEN_V2_EXPECTED:
        model = target["model"]
        hits = [(pid, p) for pid, p in profiles.items() if str((p or {}).get("display_model") or "").casefold() == model.casefold()]
        if len(hits) != 1:
            raise ValueError(f"Golden V2 cache must contain exactly one profile for {model!r}; got {[pid for pid, _ in hits]}")
        pid, profile = hits[0]
        q = qrows.get(pid) or {}
        if not q.get("runtime_qualified") or q.get("status") != "QUALIFIED_RUNTIME_V2":
            raise ValueError(f"Golden V2 profile {pid!r} / {model!r} is not QUALIFIED_RUNTIME_V2")
        if str(q.get("display_model") or "").casefold() != model.casefold():
            raise ValueError(f"Golden V2 qualification model mismatch for {pid!r}")
        if q.get("authority") != GOLDEN_V2_AUTHORITY:
            raise ValueError(f"Golden V2 profile {pid!r} has unexpected runtime authority {q.get('authority')!r}")
        row = dict(target)
        row.update({"profile_id": pid, "qualification": dict(q), "profile": dict(profile)})
        out.append(row)
    if len({row["profile_id"] for row in out}) != len(GOLDEN_V2_EXPECTED):
        raise ValueError("Golden V2 expected profiles do not resolve to three distinct profile IDs")
    return out

def project_golden_v2_models(assets: list[dict]) -> list[str]:
    return sorted({
        str(((a.get("source") or {}).get("model")) or "")
        for a in assets
        if isinstance(a, dict) and a.get("kind") == "native_prop" and a.get("backend") == "native_reuse_v2"
    }, key=str.casefold)

def project_has_exact_golden_v2_set(assets: list[dict]) -> bool:
    rows = [
        a for a in assets
        if isinstance(a, dict) and a.get("kind") == "native_prop" and a.get("backend") == "native_reuse_v2"
    ]
    if len(rows) != len(GOLDEN_V2_EXPECTED):
        return False
    got = []
    for a in rows:
        source = a.get("source") or {}
        model = str(source.get("model") or "")
        if source.get("mode") != "native_profile_v2" or not str(source.get("profile_id") or "").strip() or not model:
            return False
        got.append(model.casefold())
    want = [x.casefold() for x in expected_models()]
    return sorted(got) == sorted(want)
