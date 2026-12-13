#!/usr/bin/env python3
"""Full-game EDF6 Native Asset Catalog + On-Demand Cache Materializer.

Scans all MAP/*.MAC archives in a user-local EDF6 installation once into a
lightweight metadata-only JSON index (NATIVE_GAME_CATALOG_V1.json, ~150-250 KB,
zero extracted game binary payloads), and extracts individual strict-pass
single-slot .mdx profiles + textures + Havok collision bodies on demand into
NATIVE_PROP_CACHE_V2.json.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAP_TOOLS_ROOT = HERE.parents[2]
V1 = HERE.parent / 'native_reuse_v1'
FULL = HERE.parent / 'full_map_v3'
TOOLS = FULL / 'Tools'
CR = FULL / 'CompilerRuntime'
FMEP_V0 = HERE.parent / 'fmep_v0'
for p in (str(HERE), str(V1), str(TOOLS), str(CR), str(FMEP_V0)):
    if p not in sys.path:
        sys.path.insert(0, p)

import fnmatch
import installation_index as v1_index
from installation_index import cpk
import marc_tool
import struct
import native_cache_v2
from native_mapo_templates import LazyP58Dict, _mapb_shape, _mapo_shape, _rel_full_string, extract_profile, parse_p58_groups
from cmpl_tool import decompress as _cmpl_decompress
from rab_tool import build_ssa, parse_ssa_bytes
import field_texture_array as _fta

CATALOG_SCHEMA = 'EDF6_NATIVE_GAME_CATALOG_V1'
CATALOG_FILENAME = 'NATIVE_GAME_CATALOG_V1.json'
PROFILE_ID_RE = re.compile(r't1_[0-9]+_[a-f0-9]+')

LEGACY_MODEL_ALIASES = {
    'parkbench': 'ym_so_sin_parkbench01.mdx',
    'eu_signal': 'eu1_ym_eusignal01.mdx',
    'eu_dentei': 'eu1_nw_dentei01.mdx',
    'eu_hasigeta': 'eu1_nw_hasigeta.mdx',
    'eu_roadsign': 'eu1_yy_roadsign01.mdx',
    'eu_streetlight': 'eu1_yy_streetlight01.mdx',
    'eu_hydrant': 'eu1_ym_eusyokasen01.mdx',
}


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _infer_category(model: str, source_map: str) -> str:
    m = model.casefold()
    mp = source_map.casefold()
    if m.endswith('.trb') or any(k in m for k in ('tree', 'rock', 'iwaba', 'kusa', 'gake', 'mountain', 'mount')):
        return 'nature'
    if any(k in m for k in ('bridge', 'hasigeta', 'kosenkyo', 'tunnel', 'road', 'syadou', 'hodou', 'unit50', 'unit100')):
        return 'roads_bridges'
    if m.endswith('.mosb') or any(k in m for k in ('dentei', 'station', 'bldg', 'bill', 'hou_', 'house', 'mansion', 'apart', 'tower', 'school', 'hosp', 'shop', 'gasstation', 'conv', 'souko', 'factory', 'base')):
        return 'buildings'
    if any(k in m for k in ('bench', 'signal', 'sign', 'light', 'hydrant', 'syokasen', 'post', 'pole', 'fence', 'wall', 'gate', 'guard')):
        return 'street_props'
    if 'eu' in m or 'europe' in mp:
        return 'europe'
    if '2000m' in m or '2000m' in mp:
        return 'city_2000m'
    return 'misc'


def _object_kind_for_model(model: str) -> str:
    low = model.casefold()
    if low.endswith('.mosb'):
        return 'mosb_structure'
    if low.endswith('.trb'):
        return 'trb_tree'
    return 'mdx_prop'


def _discover_map_families(game_dir: Path) -> tuple[int, dict[str, dict[str, tuple[Path, object, str]]]]:
    """Index CPK TOC entries once and group MAP/<STEM>.{MAC,MAD,RAB} families."""
    archives = v1_index.discover_archives(game_dir)
    maps: dict[str, dict[str, tuple[Path, object, str]]] = {}
    for ap in archives:
        idx = cpk.index(ap)
        for e in idx.get('entries', []):
            vp = v1_index._norm_virtual(e.path)
            up = vp.upper()
            if not up.startswith('MAP/'):
                continue
            ext = Path(up).suffix
            if ext not in ('.MAC', '.MAD', '.RAB'):
                continue
            stem = up[:-4]
            slot = maps.setdefault(stem, {})
            if ext not in slot:
                slot[ext] = (ap, e, vp)
    complete = {
        stem: parts for stem, parts in maps.items()
        if '.MAC' in parts and '.MAD' in parts and '.RAB' in parts
    }
    return len(archives), complete


def _ordered_map_stems(map_families: dict[str, dict]) -> list[str]:
    priority = ['MAP/NW_EUROPE01', 'MAP/IG_2000MCITY', 'MAP/KKJ_CITY01']
    rest = sorted(s for s in map_families if s not in priority)
    return [s for s in priority if s in map_families] + rest


def _scan_map_worker(task: tuple[str, str, dict, str, str, str, set[str]]) -> dict:
    """Parse one MAP/*.MAC and extract all valid native prop/structure/tree profiles."""
    stem, ap_mac, e_mac, vp_mac, vp_mad, vp_rab, allowed_exts = task
    skipped: dict[str, int] = {}
    items: list[tuple[int, str, str, dict | str]] = []
    mac_bytes = cpk.read_entry({'path': ap_mac}, e_mac)
    try:
        _h, blocks = marc_tool.parse_marc(mac_bytes)
        bn = {b.name.casefold(): b.payload for b in blocks}
        mapb = bn['map.mapb']
        mapo = bn['map.mapo']
        t1o, t1c, t2o, t2c, t1s, t2s = _mapb_shape(mapb)
        _mapo_shape(mapo)
        map_p58 = LazyP58Dict(mapo)
        children_by_t1: dict[int, list[int]] = {}
        for ci in range(t2c):
            ro = t2o + ci * t2s
            parent_idx = (ro + struct.unpack_from('<i', mapb, ro)[0] - t1o) // t1s
            children_by_t1.setdefault(parent_idx, []).append(ci)
        sgo_starts = sorted({
            (t1o + ii * t1s + 4) + struct.unpack_from('<i', mapb, t1o + ii * t1s + 4)[0]
            for ii in range(t1c)
            if struct.unpack_from('<i', mapb, t1o + ii * t1s + 4)[0] not in (0, -1)
        })
    except Exception as exc:
        err = f'map_parse:{type(exc).__name__}'
        return {'stem': stem, 'map_error': err, 'total_t1': 0, 'skipped': {err: 1}, 'items': []}

    for ti in range(t1c):
        model_rec = _rel_full_string(mapb, t1o + ti * 60 + 0x0c)
        model = str((model_rec or {}).get('full') or '').strip()
        if not model:
            items.append((ti, '', '', 'empty_model'))
            continue
        ext = Path(model).suffix.casefold()
        if ext not in allowed_exts:
            items.append((ti, model, ext, 'unsupported_ext'))
            continue
        allow_var = ext in {'.mosb', '.trb'}
        try:
            prof = extract_profile(
                mapb, mapo, t1_index=ti,
                allow_variant_selection=allow_var,
                variant_sample_limit=(16 if allow_var else None),
                precomputed_p58=map_p58,
                precomputed_children=children_by_t1.get(ti, []),
                precomputed_sgo_starts=sgo_starts,
            )
        except Exception as exc:
            items.append((ti, model, ext, str(exc).split(':', 1)[0]))
            continue
        slots = prof.get('slots') or []
        mdb_name = ''
        if slots:
            mdb_rec = ((slots[0].get('strings') or {}).get('mdb') or {})
            mdb_name = str(mdb_rec.get('full') or '').strip()
        elif ext == '.trb':
            mdb_name = Path(model).stem + '.mdb'
        pid = f't1_{ti:04d}_{prof["profile_template_sha256"][:12]}'
        rec = {
            'profile_id': pid,
            'display_model': model,
            'object_kind': _object_kind_for_model(model),
            'mdb': mdb_name,
            'category': _infer_category(model, vp_mac),
            'source_virtual_path': vp_mac,
            'source_mad_virtual_path': vp_mad,
            'source_rab_virtual_path': vp_rab,
            'source_t1_index': ti,
            'source_placement_count': int(prof.get('source_placement_count', 0)),
            'slot_count': len(slots),
            'p58_group_count': len(prof.get('p58_groups') or []),
            'allow_variant_selection': allow_var,
            'profile_template_sha256': prof['profile_template_sha256'],
        }
        items.append((ti, model, ext, rec))
    return {'stem': stem, 'map_error': None, 'total_t1': t1c, 'skipped': skipped, 'items': items}


def scan_game_catalog(
    game_dir: Path,
    outdir: Path | None = None,
    *,
    filter_mdx_only: bool = False,
    object_kinds: tuple[str, ...] = ('mdx', 'mosb', 'trb'),
) -> dict:
    """Scan all complete MAP/*.MAC archives in game_dir into a lightweight catalog JSON."""
    root = Path(game_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f'EDF6 game directory not found: {root}')
    archive_count, map_families = _discover_map_families(root)
    allowed_exts = {'.mdx'} if filter_mdx_only else {f'.{k.lstrip(".").casefold()}' for k in object_kinds}

    tasks = []
    for stem in _ordered_map_stems(map_families):
        parts = map_families[stem]
        ap_mac, e_mac, vp_mac = parts['.MAC']
        _, _, vp_mad = parts['.MAD']
        _, _, vp_rab = parts['.RAB']
        tasks.append((stem, str(ap_mac), e_mac, vp_mac, vp_mad, vp_rab, allowed_exts))

    main_file = getattr(sys.modules.get('__main__'), '__file__', None)
    can_mp = bool(main_file and main_file not in {'<stdin>', '<string>'} and Path(main_file).is_file())
    max_workers = min(8, os.cpu_count() or 1, len(tasks)) if (len(tasks) > 2 and can_mp) else 1
    if max_workers > 1:
        try:
            with ProcessPoolExecutor(max_workers=max_workers) as pool:
                map_results = list(pool.map(_scan_map_worker, tasks))
        except Exception:
            map_results = [_scan_map_worker(t) for t in tasks]
    else:
        map_results = [_scan_map_worker(t) for t in tasks]

    profiles_by_id: dict[str, dict] = {}
    seen_models: set[str] = set()
    scanned_maps = len(map_results)
    total_t1 = 0
    skipped_reasons: dict[str, int] = {}

    for res in map_results:
        total_t1 += res['total_t1']
        if res['map_error']:
            err = res['map_error']
            skipped_reasons[err] = skipped_reasons.get(err, 0) + 1
            continue
        for _ti, model, _ext, payload in res['items']:
            if payload == 'empty_model':
                skipped_reasons['empty_model'] = skipped_reasons.get('empty_model', 0) + 1
                continue
            if payload == 'unsupported_ext':
                skipped_reasons['unsupported_ext'] = skipped_reasons.get('unsupported_ext', 0) + 1
                continue
            if model.casefold() in seen_models:
                skipped_reasons['duplicate_model_across_maps'] = skipped_reasons.get('duplicate_model_across_maps', 0) + 1
                continue
            if isinstance(payload, str):
                skipped_reasons[payload] = skipped_reasons.get(payload, 0) + 1
                continue
            pid = payload['profile_id']
            if pid in profiles_by_id:
                continue
            seen_models.add(model.casefold())
            profiles_by_id[pid] = payload

    sorted_ids = sorted(
        profiles_by_id.keys(),
        key=lambda k: (
            0 if profiles_by_id[k]['source_virtual_path'].upper() == 'MAP/NW_EUROPE01.MAC' else 1,
            profiles_by_id[k]['display_model'].casefold(),
            k,
        ),
    )
    catalog = {
        'schema': CATALOG_SCHEMA,
        'status': 'READY',
        'content_policy': 'METADATA_ONLY_CATALOG__ZERO_NATIVE_PAYLOAD__DO_NOT_DISTRIBUTE_EXTRACTED_FILES',
        'archive_count': archive_count,
        'map_count': scanned_maps,
        'total_t1_scanned': total_t1,
        'profile_count': len(sorted_ids),
        'profile_ids': sorted_ids,
        'profiles': {k: profiles_by_id[k] for k in sorted_ids},
        'skipped_counts': skipped_reasons,
    }
    if outdir is not None:
        out = Path(outdir).expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        dest = out / CATALOG_FILENAME
        tmp = dest.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        tmp.replace(dest)
    return catalog


def load_catalog(cache_dir: Path) -> dict | None:
    p = Path(cache_dir) / CATALOG_FILENAME
    if not p.is_file():
        return None
    data = json.loads(p.read_text(encoding='utf-8'))
    if data.get('schema') != CATALOG_SCHEMA or not isinstance(data.get('profiles'), dict):
        raise ValueError(f'Invalid native game catalog manifest: {p}')
    return data


def _resolve_profile_in_mapping(profiles: dict, query_key: str) -> str | None:
    q = (query_key or '').strip()
    if not q:
        return None
    if q in profiles:
        return q
    target_model = LEGACY_MODEL_ALIASES.get(q.casefold(), q).casefold()
    for pid, prof in profiles.items():
        if str(prof.get('display_model') or '').strip().casefold() == target_model:
            return pid
    return None


@contextmanager
def _cache_lock(cache_dir: Path, timeout_s: float = 30.0):
    lock_path = cache_dir / '.catalog_materialize.lock'
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode('ascii'))
            os.close(fd)
            break
        except FileExistsError:
            if time.monotonic() > deadline:
                raise TimeoutError(f'Timed out waiting for native cache lock: {lock_path}')
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def _read_map_family_blobs(game_dir: Path, mac_vp: str, mad_vp: str, rab_vp: str) -> dict[str, bytes]:
    wanted = {mac_vp.casefold(): 'mac', mad_vp.casefold(): 'mad', rab_vp.casefold(): 'rab'}
    found: dict[str, tuple[Path, object]] = {}
    for ap in v1_index.discover_archives(game_dir):
        idx = cpk.index(ap)
        for e in idx.get('entries', []):
            vp_cf = v1_index._norm_virtual(e.path).casefold()
            if vp_cf in wanted and vp_cf not in found:
                found[vp_cf] = (ap, e)
        if len(found) == len(wanted):
            break
    missing = [k for k in wanted if k not in found]
    if missing:
        raise FileNotFoundError(f'Missing EDF6 source map archive entries in {game_dir}: {missing}')
    return {role: cpk.read_entry({'path': str(found[vp_cf][0])}, found[vp_cf][1]) for vp_cf, role in wanted.items()}


def _merge_rab_blobs(existing_rab: Path, new_rab: Path, out_rab: Path) -> dict:
    old_parsed = parse_ssa_bytes(existing_rab.read_bytes())
    new_parsed = parse_ssa_bytes(new_rab.read_bytes())
    if old_parsed['ver'] != new_parsed['ver']:
        raise ValueError(f'RAB version mismatch: {old_parsed["ver"]} != {new_parsed["ver"]}')

    types = list(old_parsed['types'])
    type_index = {t.casefold(): i for i, t in enumerate(types)}
    for t in new_parsed['types']:
        if t.casefold() not in type_index:
            type_index[t.casefold()] = len(types)
            types.append(t)

    merged: dict[str, dict] = {}
    for src in (old_parsed, new_parsed):
        for e0 in src['entries']:
            key = e0['name'].casefold()
            if key in merged:
                continue
            e = dict(e0)
            e['tidx'] = type_index[src['types'][e['tidx']].casefold()]
            merged[key] = e

    phase = {'texture': 0, 'hd-texture': 1, 'model': 2}
    vals = sorted(merged.values(), key=lambda x: (phase.get(types[x['tidx']].casefold(), 99), x['name'].casefold()))
    blob = build_ssa(vals, old_parsed['ver'], types, preserve_order=True)
    tmp = out_rab.with_suffix('.rab.tmp')
    tmp.write_bytes(blob)
    tmp.replace(out_rab)
    return {
        'entries': len(vals),
        'bytes': len(blob),
        'sha256': hashlib.sha256(blob).hexdigest(),
        'resource_names': [x['name'] for x in vals],
    }


def _slug_map_filename(mac_vp: str) -> str:
    stem = Path(mac_vp).stem.lower()
    safe = re.sub(r'[^a-z0-9_]+', '_', stem).strip('_') or 'native_map'
    return f'{safe}.edf6.mad'


def ensure_profile(
    game_dir: Path,
    cache_dir: Path,
    profile_id: str,
    *,
    catalog_path: Path | None = None,
    authored_base_mad: Path | None = None,
) -> dict:
    """Ensure profile_id is materialized in cache_dir/NATIVE_PROP_CACHE_V2.json."""
    cache_root = Path(cache_dir).expanduser().resolve()
    cache_root.mkdir(parents=True, exist_ok=True)
    manifest_path = cache_root / 'NATIVE_PROP_CACHE_V2.json'

    if manifest_path.is_file():
        existing = json.loads(manifest_path.read_text(encoding='utf-8'))
        matched = _resolve_profile_in_mapping(existing.get('profiles') or {}, profile_id)
        if matched is not None:
            prof = existing['profiles'][matched]
            coll_rel = str(prof.get('source_collision_file') or existing['files']['source_collision'])
            rab_rel = str(existing['files']['native_resources'])
            if (cache_root / coll_rel).is_file() and (cache_root / rab_rel).is_file():
                return {
                    'status': 'ALREADY_MATERIALIZED',
                    'profile_id': matched,
                    'display_model': prof.get('display_model'),
                    'source_virtual_path': prof.get('source_virtual_path') or existing.get('source_virtual_path'),
                    'cache_dir': str(cache_root),
                }

    cat_file = Path(catalog_path).expanduser().resolve() if catalog_path else (cache_root / CATALOG_FILENAME)
    if not cat_file.is_file():
        raise FileNotFoundError(f'Native game catalog missing: {cat_file}')
    catalog = json.loads(cat_file.read_text(encoding='utf-8'))
    if catalog.get('schema') != CATALOG_SCHEMA:
        raise ValueError(f'Unsupported catalog schema in {cat_file}: {catalog.get("schema")!r}')

    cat_pid = _resolve_profile_in_mapping(catalog.get('profiles') or {}, profile_id)
    if cat_pid is None:
        raise KeyError(f'Profile {profile_id!r} not found in {cat_file}')
    entry = catalog['profiles'][cat_pid]

    game_root = Path(game_dir).expanduser().resolve()
    if not game_root.is_dir():
        raise FileNotFoundError(f'EDF6 game directory not found for on-demand extraction: {game_root}')

    with _cache_lock(cache_root):
        if manifest_path.is_file():
            existing = native_cache_v2.load_cache(cache_root)
            matched = _resolve_profile_in_mapping(existing.get('profiles') or {}, cat_pid)
            if matched is not None:
                return {
                    'status': 'ALREADY_MATERIALIZED',
                    'profile_id': matched,
                    'display_model': existing['profiles'][matched].get('display_model'),
                    'cache_dir': str(cache_root),
                }

        blobs = _read_map_family_blobs(
            game_root,
            entry['source_virtual_path'],
            entry['source_mad_virtual_path'],
            entry['source_rab_virtual_path'],
        )
        with tempfile.TemporaryDirectory(prefix='edf6_v2_ondemand_') as td:
            td_path = Path(td)
            sm, sd, sr = td_path / 'source.mac', td_path / 'source.mad', td_path / 'source.rab'
            sm.write_bytes(blobs['mac'])
            sd.write_bytes(blobs['mad'])
            sr.write_bytes(blobs['rab'])
            sub_out = td_path / 'build'
            built = native_cache_v2.build_cache(
                source_mac=sm,
                source_mad=sd,
                source_rab=sr,
                t1_indices=[int(entry['source_t1_index'])],
                outdir=sub_out,
                authored_base_mad=Path(authored_base_mad).resolve() if authored_base_mad else None,
                source_virtual_path=entry['source_virtual_path'],
                allow_variant_selection=bool(entry.get('allow_variant_selection', False)),
            )
            new_prof = dict(built['profiles'][cat_pid])
            new_prof['source_virtual_path'] = entry['source_virtual_path']

            if not manifest_path.is_file():
                shutil.copy2(sub_out / 'native_resources.rab', cache_root / 'native_resources.rab')
                shutil.copy2(sub_out / 'source_collision.edf6.mad', cache_root / 'source_collision.edf6.mad')
                new_prof['source_collision_file'] = 'source_collision.edf6.mad'
                built['profiles'][cat_pid] = new_prof
                tmp_json = manifest_path.with_suffix('.json.tmp')
                tmp_json.write_text(json.dumps(built, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
                tmp_json.replace(manifest_path)
            else:
                cur = native_cache_v2.load_cache(cache_root)
                same_primary_mad = (
                    entry['source_virtual_path'].casefold()
                    == str(cur.get('source_virtual_path') or '').casefold()
                )
                if same_primary_mad:
                    coll_rel = cur['files']['source_collision']
                    union_bodies = list((cur.get('union') or {}).get('native_body_indices') or [])
                    for b in new_prof.get('native_bodies') or []:
                        bi = int(b['source_body_index'])
                        if bi not in union_bodies:
                            union_bodies.append(bi)
                    cur['union']['native_body_indices'] = union_bodies
                    cur['union']['native_body_count'] = len(union_bodies)
                else:
                    coll_rel = f"collisions/{_slug_map_filename(entry['source_virtual_path'])}"
                    coll_dest = cache_root / coll_rel
                    coll_dest.parent.mkdir(parents=True, exist_ok=True)
                    src_mad_file = sub_out / 'source_collision.edf6.mad'
                    if not coll_dest.is_file():
                        tmp_mad = coll_dest.with_suffix('.mad.tmp')
                        shutil.copy2(src_mad_file, tmp_mad)
                        tmp_mad.replace(coll_dest)
                    cur.setdefault('source_collisions', {})[coll_rel] = {
                        'source_virtual_path': entry['source_virtual_path'],
                        'bytes': coll_dest.stat().st_size,
                        'sha256': _sha_file(coll_dest),
                    }

                new_prof['source_collision_file'] = coll_rel
                rab_rep = _merge_rab_blobs(
                    cache_root / cur['files']['native_resources'],
                    sub_out / 'native_resources.rab',
                    cache_root / cur['files']['native_resources'],
                )
                cur['union']['rab'] = rab_rep
                toks = sorted(
                    set(cur.get('reserved_native_t2_tokens') or [])
                    | set(built.get('reserved_native_t2_tokens') or [])
                )
                cur['reserved_native_t2_tokens'] = toks
                cur['reserved_native_t2_tokens_sha256'] = hashlib.sha256(
                    b''.join(bytes.fromhex(x) for x in toks)
                ).hexdigest()
                cur['profiles'][cat_pid] = new_prof
                if cat_pid not in cur['profile_ids']:
                    cur['profile_ids'].append(cat_pid)
                cur['union']['profile_count'] = len(cur['profile_ids'])

                tmp_json = manifest_path.with_suffix('.json.tmp')
                tmp_json.write_text(json.dumps(cur, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
                tmp_json.replace(manifest_path)

        final = native_cache_v2.load_cache(cache_root)
        return {
            'status': 'MATERIALIZED_ON_DEMAND',
            'profile_id': cat_pid,
            'display_model': final['profiles'][cat_pid].get('display_model'),
            'source_virtual_path': entry['source_virtual_path'],
            'source_collision_file': final['profiles'][cat_pid].get('source_collision_file'),
            'rab_entries': int(((final.get('union') or {}).get('rab') or {}).get('entries', 0)),
            'cache_dir': str(cache_root),
        }


def _find_map_rab_entries(game_dir: Path, map_stem: str | None = None) -> list[tuple[str, Path, object]]:
    """Return sorted [(map_stem, cpk_path, entry), ...] for MAP/*.RAB inside game_dir."""
    want = None
    if map_stem:
        norm = map_stem.strip().replace('\\', '/').upper()
        if norm.startswith('MAP/'):
            norm = norm[4:]
        if norm.endswith('.RAB') or norm.endswith('.MAC'):
            norm = norm[:-4]
        want = norm
    found: dict[str, tuple[Path, object]] = {}
    for ap in v1_index.discover_archives(game_dir):
        idx = cpk.index(ap)
        for e in idx.get('entries', []):
            vp = v1_index._norm_virtual(e.path)
            up = vp.upper()
            if not up.startswith('MAP/') or not up.endswith('.RAB'):
                continue
            stem = up[4:-4]
            if want is not None and stem != want:
                continue
            if stem not in found:
                found[stem] = (ap, e)
    return [(stem, found[stem][0], found[stem][1]) for stem in sorted(found)]


def list_map_textures(
    game_dir: Path,
    map_stem: str | None = None,
    *,
    filter_text: str = '',
    limit: int = 200,
) -> dict:
    """List native .dds texture entries inside MAP/*.RAB read-only from EDF6."""
    game_root = Path(game_dir).expanduser().resolve(strict=True)
    rabs = _find_map_rab_entries(game_root, map_stem=map_stem)
    if map_stem and not rabs:
        raise FileNotFoundError(f'No MAP/{map_stem}.RAB found in {game_root}')
    needle = str(filter_text or '').strip().casefold()
    rows: list[dict] = []
    for stem, ap, entry in rabs:
        rab_bytes = cpk.read_entry({'path': str(ap)}, entry)
        parsed = parse_ssa_bytes(rab_bytes)
        types = parsed['types']
        for e in parsed['entries']:
            rtype = str(types[e['tidx']]).casefold()
            name = str(e['name'])
            if rtype not in ('texture', 'hd-texture') and not name.casefold().endswith('.dds'):
                continue
            if needle and needle not in name.casefold() and needle not in stem.casefold():
                continue
            rows.append({
                'map_stem': stem,
                'name': name,
                'type': types[e['tidx']],
                'bytes': len(e.get('blob') or b''),
            })
            if limit > 0 and len(rows) >= limit:
                return {'status': 'OK', 'truncated': True, 'count': len(rows), 'textures': rows}
    return {'status': 'OK', 'truncated': False, 'count': len(rows), 'textures': rows}


def extract_map_textures(
    game_dir: Path,
    out_dir: Path,
    *,
    map_stem: str,
    names: list[str] | None = None,
    pattern: str | None = None,
    slice_field_arrays: bool = True,
) -> dict:
    """Extract native EDF6 .dds textures (and optional DX10 Field layers) to out_dir."""
    game_root = Path(game_dir).expanduser().resolve(strict=True)
    dest_root = Path(out_dir).expanduser().resolve()
    if dest_root == game_root or game_root in dest_root.parents:
        raise ValueError(f'Refusing to extract textures inside EDF6 game_dir: {dest_root}')
    dest_root.mkdir(parents=True, exist_ok=True)

    rabs = _find_map_rab_entries(game_root, map_stem=map_stem)
    if not rabs:
        raise FileNotFoundError(f'No MAP/{map_stem}.RAB found in {game_root}')
    stem, ap, entry = rabs[0]
    parsed = parse_ssa_bytes(cpk.read_entry({'path': str(ap)}, entry))
    types = parsed['types']

    want_names = {Path(n).name.casefold() for n in (names or []) if str(n).strip()}
    pat_cf = str(pattern).strip().casefold() if pattern else None

    extracted: list[dict] = []
    for e in parsed['entries']:
        rtype = str(types[e['tidx']]).casefold()
        raw_name = str(e['name'])
        if rtype not in ('texture', 'hd-texture') and not raw_name.casefold().endswith('.dds'):
            continue
        safe_name = Path(raw_name.replace('\\', '/')).name
        if not safe_name or safe_name in ('.', '..'):
            continue
        if want_names and safe_name.casefold() not in want_names:
            continue
        if pat_cf and not (fnmatch.fnmatchcase(safe_name.casefold(), pat_cf) or pat_cf in safe_name.casefold()):
            continue

        raw_blob = bytes(e['blob'])
        blob = _cmpl_decompress(raw_blob) if raw_blob[:4] == b'CMPL' else raw_blob
        target = dest_root / safe_name
        tmp = target.with_suffix('.dds.tmp')
        tmp.write_bytes(blob)
        tmp.replace(target)

        slice_paths: list[str] = []
        if slice_field_arrays and len(blob) >= 148 and blob[84:88] == b'DX10':
            try:
                info, slices = _fta.split_field_array_slices(blob)
            except Exception:
                info, slices = None, []
            if info is not None and len(slices) > 1:
                hdr = _fta.build_dx10_array_header(
                    info.width, info.height, info.mips, info.dxgi, 1, info.bytes_per_block
                )
                base_stem = Path(safe_name).stem
                for idx, sbytes in enumerate(slices):
                    sl_path = dest_root / f'{base_stem}_layer_{idx:02d}.dds'
                    sl_tmp = sl_path.with_suffix('.dds.tmp')
                    sl_tmp.write_bytes(hdr + sbytes)
                    sl_tmp.replace(sl_path)
                    slice_paths.append(str(sl_path))

        extracted.append({
            'map_stem': stem,
            'name': safe_name,
            'type': types[e['tidx']],
            'bytes': len(blob),
            'path': str(target),
            'sha256': _sha_file(target),
            'field_array_slices': slice_paths,
        })

    if want_names and not extracted:
        raise FileNotFoundError(f'Requested texture(s) {sorted(want_names)} not found in MAP/{stem}.RAB')

    return {
        'status': 'EXTRACTED',
        'map_stem': stem,
        'out_dir': str(dest_root),
        'count': len(extracted),
        'textures': extracted,
    }


def extract_map_weather(
    game_dir: Path,
    out_dir: Path,
    *,
    map_stem: str,
) -> dict:
    """Extract native EDF6 weather .MAE/.RAB archives (and parsed weathers.dsgo JSON) for a map."""
    game_root = Path(game_dir).expanduser().resolve(strict=True)
    dest_root = Path(out_dir).expanduser().resolve()
    if dest_root == game_root or game_root in dest_root.parents:
        raise ValueError(f'Refusing to extract weather inside EDF6 game_dir: {dest_root}')
    dest_root.mkdir(parents=True, exist_ok=True)

    norm = str(map_stem or '').strip().upper().replace('\\', '/')
    if norm.startswith('MAP/'):
        norm = norm[4:]
    for ext in ('.MAC', '.MAD', '.RAB', '.MAE'):
        if norm.endswith(ext):
            norm = norm[:-len(ext)]
    if not norm:
        raise ValueError('map_stem is required')

    weather_entries: list[tuple[str, Path, object]] = []
    seen_names: set[str] = set()
    prefix = f'MAP/{norm}_'
    for ap in v1_index.discover_archives(game_root):
        idx = cpk.index(ap)
        for e in idx.get('entries', []):
            vp = v1_index._norm_virtual(e.path)
            up = vp.upper()
            if up.startswith(prefix) and (up.endswith('.MAE') or up.endswith('.RAB')):
                fn = Path(vp).name
                if fn.casefold() not in seen_names:
                    seen_names.add(fn.casefold())
                    weather_entries.append((fn, ap, e))
    if not weather_entries:
        raise FileNotFoundError(f'No MAP/{norm}_*.MAE/.RAB weather files found in {game_root}')

    dsgo_mod = None
    ws_dir = Path(__file__).resolve().parents[1] / 'weather_source_v1'
    if str(ws_dir) not in sys.path:
        sys.path.insert(0, str(ws_dir))
    try:
        import weather_dsgo as dsgo_mod  # type: ignore
    except Exception:
        dsgo_mod = None

    extracted: list[dict] = []
    for fn, ap, entry in sorted(weather_entries, key=lambda x: x[0].casefold()):
        blob = cpk.read_entry({'path': str(ap)}, entry)
        target = dest_root / fn
        tmp = target.with_suffix(target.suffix + '.tmp')
        tmp.write_bytes(blob)
        tmp.replace(target)
        rec: dict[str, object] = {
            'name': fn,
            'bytes': len(blob),
            'path': str(target),
            'sha256': _sha_file(target),
        }
        if fn.casefold().endswith('.mae'):
            try:
                _h, blocks = marc_tool.parse_marc(blob)
                rec['blocks'] = [b.name for b in blocks]
                if dsgo_mod is not None:
                    for b in blocks:
                        if b.name.casefold() == 'weathers.dsgo':
                            parsed_dsgo, dsgo_meta = dsgo_mod.parse_dsgo(b.payload)
                            dsgo_json_path = dest_root / f'{Path(fn).stem}.weathers.json'
                            dsgo_json_path.write_text(
                                json.dumps(parsed_dsgo, indent=2, ensure_ascii=False) + '\n',
                                encoding='utf-8',
                            )
                            rec['weathers_json'] = str(dsgo_json_path)
                            rec['dsgo_meta'] = dsgo_meta
                            break
            except Exception as exc:
                rec['parse_warning'] = str(exc)
        extracted.append(rec)

    return {
        'status': 'EXTRACTED',
        'map_stem': norm,
        'out_dir': str(dest_root),
        'count': len(extracted),
        'files': extracted,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='EDF6 full-game native catalog scanner & on-demand materializer')
    sub = ap.add_subparsers(dest='command', required=True)

    sc = sub.add_parser('scan')
    sc.add_argument('--game-dir', type=Path, required=True)
    sc.add_argument('--cache-dir', type=Path, required=True)

    en = sub.add_parser('ensure-profile')
    en.add_argument('--game-dir', type=Path, required=True)
    en.add_argument('--cache-dir', type=Path, required=True)
    en.add_argument('--profile-id', type=str, required=True)
    en.add_argument('--catalog', type=Path)

    lt = sub.add_parser('list-textures')
    lt.add_argument('--game-dir', type=Path, required=True)
    lt.add_argument('--map-stem', type=str)
    lt.add_argument('--filter', type=str, default='')
    lt.add_argument('--limit', type=int, default=200)

    et = sub.add_parser('extract-texture')
    et.add_argument('--game-dir', type=Path, required=True)
    et.add_argument('--out-dir', type=Path, required=True)
    et.add_argument('--map-stem', type=str, required=True)
    et.add_argument('--name', action='append', dest='names')
    et.add_argument('--pattern', type=str)
    et.add_argument('--no-slice', action='store_true')

    ew = sub.add_parser('extract-weather')
    ew.add_argument('--game-dir', type=Path, required=True)
    ew.add_argument('--out-dir', type=Path, required=True)
    ew.add_argument('--map-stem', type=str, required=True)

    args = ap.parse_args(argv)
    if args.command == 'scan':
        cat = scan_game_catalog(args.game_dir, args.cache_dir)
        print(json.dumps({
            'status': cat['status'],
            'profile_count': cat['profile_count'],
            'map_count': cat['map_count'],
            'archive_count': cat['archive_count'],
            'catalog': str((Path(args.cache_dir).resolve() / CATALOG_FILENAME)),
        }, ensure_ascii=False))
        return 0
    if args.command == 'ensure-profile':
        rep = ensure_profile(args.game_dir, args.cache_dir, args.profile_id, catalog_path=args.catalog)
        print(json.dumps(rep, ensure_ascii=False))
        return 0
    if args.command == 'list-textures':
        rep = list_map_textures(args.game_dir, map_stem=args.map_stem, filter_text=args.filter, limit=args.limit)
        print(json.dumps(rep, ensure_ascii=False))
        return 0
    if args.command == 'extract-texture':
        rep = extract_map_textures(
            args.game_dir, args.out_dir, map_stem=args.map_stem,
            names=args.names, pattern=args.pattern, slice_field_arrays=not args.no_slice,
        )
        print(json.dumps(rep, ensure_ascii=False))
        return 0
    if args.command == 'extract-weather':
        rep = extract_map_weather(args.game_dir, args.out_dir, map_stem=args.map_stem)
        print(json.dumps(rep, ensure_ascii=False))
        return 0
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
