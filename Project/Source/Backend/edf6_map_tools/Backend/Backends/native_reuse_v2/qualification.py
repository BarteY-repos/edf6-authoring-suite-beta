from __future__ import annotations

import hashlib
import json

# Runtime-qualified Native-Reuse V2 contracts. Qualification is keyed by a
# canonical structural contract digest, never by prop/model name.  The display
# model is retained only as human-facing provenance.
RUNTIME_QUALIFIED_CONTRACTS = {
    'fe24facc184f38dcd0d7a521bde01eb4c1da571aaed64f6aba053948532f5b8f': {
        'display_model': 'eu1_ym_eusignal01.mdx',
        'authority': 'V26_5_FIX4_FULL_RUNTIME_PASS_2026-09-20',
    },
    'db733bbcff68a595b95946977fe586e31713ebb9ee080f5a2edde8afb834e1bf': {
        'display_model': 'eu1_nw_dentei01.mdx',
        'authority': 'V26_5_FIX4_FULL_RUNTIME_PASS_2026-09-20',
    },
    '58ef9823b7570cda836775ce140315539a1d3d732b6515b2badf774b934a0922': {
        'display_model': 'ym_so_sin_parkbench01.mdx',
        'authority': 'V26_5_FIX4_FULL_RUNTIME_PASS_2026-09-20',
    },
}


def profile_contract_payload(profile: dict) -> dict:
    sysids = profile.get('system_record_identities') or {}
    return {
        'profile_template_sha256': profile.get('profile_template_sha256'),
        'slot_template_sha256': [x.get('template_sha256') for x in (profile.get('slots') or [])],
        't50_template_sha256': (profile.get('t50') or {}).get('template_sha256'),
        'p58_template_sha256': [x.get('template_sha256') for x in (profile.get('p58_groups') or [])],
        'bodies': [
            {
                k: b.get(k)
                for k in (
                    'binding_role', 'record_sha256', 'material_id', 'quality_id',
                    'motion_type', 'motion_properties_id',
                )
            }
            for b in (profile.get('native_bodies') or [])
        ],
        'system': {
            'material': [x.get('semantic_sha256') for x in (sysids.get('material') or [])],
            'motion': [x.get('raw_sha256') for x in (sysids.get('motion') or [])],
            'quality': [x.get('raw_sha256') for x in (sysids.get('quality') or [])],
            'quality_library_sha256': sysids.get('quality_library_sha256'),
        },
    }


def profile_contract_signature(profile: dict) -> str:
    raw = json.dumps(profile_contract_payload(profile), sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def qualification_for_profile(profile: dict) -> dict:
    sig = profile_contract_signature(profile)
    q = RUNTIME_QUALIFIED_CONTRACTS.get(sig)
    if q is None:
        return {
            'status': 'OFFLINE_STRUCTURAL_ONLY',
            'runtime_qualified': False,
            'contract_signature': sig,
            'placeable': False,
        }
    return {
        'status': 'QUALIFIED_RUNTIME_V2',
        'runtime_qualified': True,
        'contract_signature': sig,
        'placeable': True,
        **q,
    }


def qualify_cache(cache: dict) -> dict:
    rows = {}
    for pid, profile in (cache.get('profiles') or {}).items():
        rows[pid] = qualification_for_profile(profile)
    return {
        'schema': 'EDF6_NATIVE_REUSE_V2_RUNTIME_QUALIFICATION_V1',
        'profiles': rows,
        'qualified_count': sum(1 for x in rows.values() if x['runtime_qualified']),
        'profile_count': len(rows),
    }
