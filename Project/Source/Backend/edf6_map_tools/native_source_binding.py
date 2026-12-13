from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import struct
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CPK_BACKEND = ROOT / 'Backend' / 'Backends' / 'native_reuse_v1'
WEATHER_BACKEND = ROOT / 'Backend' / 'Backends' / 'weather_source_v1'
FULL_RUNTIME = ROOT / 'Backend' / 'Backends' / 'full_map_v3' / 'CompilerRuntime'
FINE_VALUES_JSON = WEATHER_BACKEND / 'fine_compat_source_values.json'
FINE_RMPA_JSON = WEATHER_BACKEND / 'fine_compat_rmpa_semantics.json'

FINE_EXPECTED = {
    'fine.mae': {'bytes': 7344, 'sha256': '34185a95ba04b8deb4231ddb1de1ebec38ef0789d2d866b83099dc92b68429e5'},
    'fine.rab': {'bytes': 48676035, 'sha256': '6f2656f4b2d6cfe7022e1ea887d476e15164668afc2eb7a0bf3145ced0f1492d'},
}
FINE_DSGO_EXPECTED = {'bytes': 3830, 'sha256': 'fbe9767f3532e8ec68b9a8d95b1d9b8a77e2f081f7aae28c478f01d5b67661b8'}
FINE_RMPA_EXPECTED = {'bytes': 3344, 'sha256': '7296bf4c805e47a60106a1eeb2725e79fcc2b9cbd713ae9540a1a0f2848c9d98'}
FINE_RESOURCE_EXPECTED = {
    'localenv_base_fine.lod.dds': {'raw_bytes': 138868, 'raw_sha256': '76fe2dbd7d0b0964dddf8f9a3734667df02c54a5f1791c965ec8f37c7bf2c470', 'blob_bytes': 153153, 'blob_sha256': '8a0034b7bf3a9c25f412ccedd04cef2b82fdca9478c5857dd0f5719f437d58a3', 'tidx': 0, 'hd': 0, 'ft': [883772183, 30645227], 'z': 0},
    'cube_sky_sun01_bc7.dds': {'raw_bytes': 25165972, 'raw_sha256': 'd4a8ceed595581f1ff041173ee921a2f9c9f9fa116b14e8f31c947b0d4d410b5', 'blob_bytes': 11349449, 'blob_sha256': '7df3acf032243c28d729155da6e29a1eb885b78d9d767656680ab50b33f82a27', 'tidx': 0, 'hd': 0, 'ft': [809196342, 30530745], 'z': 0},
    'sun02.dds': {'raw_bytes': 262272, 'raw_sha256': 'dd7b7e11b31fe2557bd6cd46166f4260cf785e5c43ec0a7edf90d3a176a7a114', 'blob_bytes': 47615, 'blob_sha256': '2232de3fe87cb0a8ed36a3c62cefcfcf3d7e2f285d7c562f1a30fb15c1be254f', 'tidx': 0, 'hd': 0, 'ft': [2909949583, 30454527], 'z': 0},
    'localenv_base_fine.dds': {'raw_bytes': 35651188, 'raw_sha256': '071c4ff3320817b09921514642261199555496d1e2042447b39e510a2786cb38', 'blob_bytes': 37125406, 'blob_sha256': 'a9b165de77ff11cd7393770129105e469b99ba150735a5c9c5fb2c5147d8980a', 'tidx': 1, 'hd': 1, 'ft': [2881718588, 30578214], 'z': 0},
}
FINE_RESOURCE_ORDER = ['localenv_base_fine.lod.dds', 'cube_sky_sun01_bc7.dds', 'sun02.dds', 'localenv_base_fine.dds']
FINE_RAB_VERSION = 272
FINE_RAB_TYPES = ['TEXTURE', 'HD-TEXTURE']
BINDING_SCHEMA = 'EDF6_GAME_SOURCE_BINDING_V1'
CACHE_SCHEMA = 'EDF6_MAPTOOLS_CPK_COMPAT_CACHE_V2__RESOURCE_REBUILD'


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _load_cpk_backend():
    import sys
    p = str(CPK_BACKEND)
    if p not in sys.path:
        sys.path.insert(0, p)
    import installation_index  # type: ignore
    return installation_index


def _archive_rows(game_dir: Path):
    backend = _load_cpk_backend()
    rows = []
    for ap in backend.discover_archives(game_dir):
        idx = backend.cpk.index(ap)
        records = [backend._entry_record(ap.name, e) for e in idx['entries']]
        rows.append((ap, idx, records))
    if not rows:
        raise ValueError('no readable EDF6 CPK archives were found')
    return backend, rows


def _binding_from_rows(backend, rows) -> dict:
    archives = []
    for ap, _idx, records in rows:
        archives.append({
            'name': ap.name,
            'bytes': int(ap.stat().st_size),
            'index_fingerprint_sha256': backend._archive_index_fingerprint(records),
            'indexed_entries': len(records),
        })
    archives.sort(key=lambda x: x['name'].casefold())
    canonical = json.dumps(archives, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return {
        'schema': BINDING_SCHEMA,
        'archives': archives,
        'fingerprint_sha256': _sha_bytes(canonical),
        'path_serialized': False,
        'read_only_source': True,
    }

def installation_binding(game_dir: str | Path) -> dict:
    """Return a portable CPK identity. No user-specific path is serialized."""
    root = Path(game_dir).expanduser().resolve()
    backend, rows = _archive_rows(root)
    return _binding_from_rows(backend, rows)



def _archive_stats(backend, root: Path) -> list[dict]:
    stats=[]
    for ap in backend.discover_archives(root):
        st=ap.stat();stats.append({'name':ap.name,'bytes':int(st.st_size),'mtime_ns':int(st.st_mtime_ns)})
    stats.sort(key=lambda x:x['name'].casefold())
    return stats

def _binding_cache_path(cache_root: Path) -> Path:
    return cache_root / 'SourceBinding' / 'EDF6_SOURCE_BINDING_CACHE.json'

def _cached_binding_for_stats(cache_root: Path, stats: list[dict]) -> dict | None:
    state=_binding_cache_path(cache_root)
    if state.is_file():
        try:
            old=json.loads(state.read_text(encoding='utf-8'))
            if old.get('local_archive_stats')==stats and isinstance(old.get('binding'),dict):return old['binding']
        except Exception:pass
    return None

def _store_binding_cache(cache_root: Path, stats: list[dict], binding: dict) -> None:
    _atomic_json(_binding_cache_path(cache_root),{'schema':'EDF6_GAME_SOURCE_BINDING_CACHE_V1','local_archive_stats':stats,'binding':binding})

def installation_binding_cached(game_dir: str | Path, cache_root: str | Path) -> dict:
    """Reuse a portable source binding while local CPK stat tuples are unchanged."""
    root=Path(game_dir).expanduser().resolve();cache_root=Path(cache_root).expanduser().resolve();backend=_load_cpk_backend();stats=_archive_stats(backend,root)
    cached=_cached_binding_for_stats(cache_root,stats)
    if cached is not None:return cached
    backend,indexed=_archive_rows(root);binding=_binding_from_rows(backend,indexed);_store_binding_cache(cache_root,stats,binding);return binding

def binding_matches(expected: dict | None, actual: dict) -> bool:
    if not expected:
        return True
    return (
        expected.get('schema') == BINDING_SCHEMA
        and actual.get('schema') == BINDING_SCHEMA
        and expected.get('fingerprint_sha256') == actual.get('fingerprint_sha256')
    )


def _atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=str(path.parent))
    q = Path(tmp)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(q, path)
    except Exception:
        q.unlink(missing_ok=True)
        raise


def _atomic_json(path: Path, obj: dict) -> None:
    _atomic_bytes(path, (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode('utf-8'))


def _valid_cached_file(path: Path, expected: dict) -> bool:
    return path.is_file() and path.stat().st_size == expected['bytes'] and _sha_file(path) == expected['sha256']


def _load_fine_build_tools():
    import sys
    for p in (str(WEATHER_BACKEND), str(FULL_RUNTIME)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import weather_profile_bridge  # type: ignore
    import weather_dsgo  # type: ignore
    import weather_rmpa_bridge  # type: ignore
    from marc_tool import MarcBlock, build_marc  # type: ignore
    from cmpl_tool import compress_exact, decompress as cmpl_decompress  # type: ignore
    return weather_profile_bridge, weather_dsgo, weather_rmpa_bridge, MarcBlock, build_marc, compress_exact, cmpl_decompress


def _build_source_fine_mae() -> bytes:
    bridge, dsgo_tool, rmpa_tool, MarcBlock, build_marc, _compress_exact, _cmpl_decompress = _load_fine_build_tools()
    values = json.loads(FINE_VALUES_JSON.read_text(encoding='utf-8'))
    semantics = json.loads(FINE_RMPA_JSON.read_text(encoding='utf-8'))
    modern, report = bridge.build_weathers_json({'FINE': values})
    if report.get('status') != 'R74_BRIGHTNESSFOG_ABI__CURRENT_MAPTOOLS_GATE04_RUNTIME_PASS':
        raise ValueError(f'Fine source bridge status drift: {report.get("status")!r}')
    dsgo = dsgo_tool.compile_dsgo(modern)
    if len(dsgo) != FINE_DSGO_EXPECTED['bytes'] or _sha_bytes(dsgo) != FINE_DSGO_EXPECTED['sha256']:
        raise ValueError('source-built Fine DSGO does not match runtime-qualified authority')
    rmpa = rmpa_tool.build(semantics)
    if len(rmpa) != FINE_RMPA_EXPECTED['bytes'] or _sha_bytes(rmpa) != FINE_RMPA_EXPECTED['sha256']:
        raise ValueError('source-built Fine local-weather RMPA does not match runtime-qualified authority')
    mae = build_marc([
        MarcBlock('ig_desert508.rmpa', rmpa, 0, 0, 0),
        MarcBlock('weathers.dsgo', dsgo, 0, 0, 0),
    ])
    if len(mae) != FINE_EXPECTED['fine.mae']['bytes'] or _sha_bytes(mae) != FINE_EXPECTED['fine.mae']['sha256']:
        raise ValueError('source-built Fine MAE does not match runtime-qualified authority')
    return mae


def _build_fine_rab_exact(blobs: dict[str, bytes]) -> bytes:
    entries=[]
    for name in FINE_RESOURCE_ORDER:
        meta=FINE_RESOURCE_EXPECTED[name]
        blob=blobs.get(name)
        if not isinstance(blob,(bytes,bytearray)):
            raise ValueError(f'Fine resource blob missing: {name}')
        blob=bytes(blob)
        if len(blob)!=meta['blob_bytes'] or _sha_bytes(blob)!=meta['blob_sha256']:
            raise ValueError(f'Fine resource CMPL blob mismatch: {name}')
        entries.append({'name':name,'blob':blob,'tidx':meta['tidx'],'hd':meta['hd'],'ft':tuple(meta['ft']),'z':meta['z']})
    count=len(entries);ntypes=len(FINE_RAB_TYPES);info_pos=0x28;names_pos=info_pos+count*0x20;tt=names_pos+count*8;pos=tt+ntypes*4
    string_items=[(t,'type',i) for i,t in enumerate(FINE_RAB_TYPES)]+[(e['name'],'name',i) for i,e in enumerate(entries)]
    string_items.sort(key=lambda x:x[0]);type_abs=[None]*ntypes;name_abs={};pool=bytearray()
    for text,kind,idx in string_items:
        absolute=pos+len(pool)
        if kind=='type': type_abs[idx]=absolute
        else: name_abs.setdefault(text,absolute)
        pool+=(text+'\x00').encode('utf-16-le')
    data_start=pos+len(pool);doffs=[];cursor=data_start
    for e in entries: doffs.append(cursor);cursor+=len(e['blob'])
    def _dec_size(blob:bytes)->int:
        return struct.unpack_from('>I',blob,4)[0] if blob[:4]==b'CMPL' and len(blob)>=8 else len(blob)
    max_comp=max(len(e['blob']) for e in entries);max_dec=max(_dec_size(e['blob']) for e in entries)
    out=bytearray(b'SSA\x00')+struct.pack('<9I',FINE_RAB_VERSION,data_start,max_comp,max_dec,count,info_pos,names_pos,ntypes,tt)
    for i,e in enumerate(entries):
        off=info_pos+i*0x20;ft=e['ft']
        out+=struct.pack('<iIIIIIII',name_abs[e['name']]-off,len(e['blob']),int(e['tidx']),int(e['hd']),int(ft[0]),int(ft[1]),doffs[i],int(e['z']))
    indexed=list(enumerate(entries));indexed.sort(key=lambda t:t[1]['name'])
    for table_i,(info_i,e) in enumerate(indexed):
        off=names_pos+table_i*8;out+=struct.pack('<iI',name_abs[e['name']]-off,info_i)
    for i,t in enumerate(FINE_RAB_TYPES):
        eo=tt+i*4;out+=struct.pack('<i',int(type_abs[i])-eo)
    out+=pool
    for e in entries:out+=e['blob']
    result=bytes(out)
    if len(result)!=FINE_EXPECTED['fine.rab']['bytes'] or _sha_bytes(result)!=FINE_EXPECTED['fine.rab']['sha256']:
        raise ValueError('resource-rebuilt Fine RAB does not match runtime-qualified authority')
    return result



def _resolve_fine_resource_blobs_from_source_rab(source_rab: str | Path) -> tuple[dict[str, bytes], dict]:
    """Resolve the four runtime-qualified Fine resource blobs from a user-local source RAB.

    The source RAB itself is never copied into the distributed plugin.  It is accepted only when
    its complete size/SHA identity matches the retained runtime-qualified Fine authority.
    Individual entry metadata and CMPL blob identities are revalidated before the normal exact
    metadata-preserving RAB builder is used.
    """
    source = Path(source_rab).expanduser().resolve()
    if not _valid_cached_file(source, FINE_EXPECTED['fine.rab']):
        got = None
        if source.is_file():
            got = {'bytes': source.stat().st_size, 'sha256': _sha_file(source)}
        raise ValueError(f'Fine source RAB identity mismatch: expected={FINE_EXPECTED["fine.rab"]}, got={got}')
    import sys
    p = str(FULL_RUNTIME)
    if p not in sys.path:
        sys.path.insert(0, p)
    from rab_tool import parse_ssa_bytes  # type: ignore
    parsed = parse_ssa_bytes(source.read_bytes())
    if parsed.get('ver') != FINE_RAB_VERSION or parsed.get('types') != FINE_RAB_TYPES:
        raise ValueError(f'Fine source RAB container metadata mismatch: version={parsed.get("ver")}, types={parsed.get("types")}')
    by_name = {str(e.get('name')): e for e in parsed.get('entries', [])}
    blobs: dict[str, bytes] = {}
    provenance: dict[str, dict] = {}
    for name in FINE_RESOURCE_ORDER:
        e = by_name.get(name)
        if e is None:
            raise ValueError(f'Fine source RAB is missing required entry: {name}')
        meta = FINE_RESOURCE_EXPECTED[name]
        blob = bytes(e['blob'])
        got = {
            'blob_bytes': len(blob),
            'blob_sha256': _sha_bytes(blob),
            'tidx': int(e.get('tidx', -1)),
            'hd': int(e.get('hd', -1)),
            'ft': [int(x) for x in e.get('ft', ())],
            'z': int(e.get('z', -1)),
        }
        expected = {k: meta[k] for k in ('blob_bytes','blob_sha256','tidx','hd','ft','z')}
        if got != expected:
            raise ValueError(f'Fine source RAB entry mismatch for {name}: expected={expected}, got={got}')
        blobs[name] = blob
        provenance[name] = {
            'source': 'USER_LOCAL_RUNTIME_QUALIFIED_FINE_RAB',
            'source_file_name': source.name,
            'source_rab_bytes': source.stat().st_size,
            'source_rab_sha256': FINE_EXPECTED['fine.rab']['sha256'],
            **meta,
        }
    return blobs, provenance

def _resolve_fine_resource_blobs(backend, indexed) -> tuple[dict[str, bytes], dict]:
    _bridge,_dsgo,_rmpa,_MarcBlock,_build_marc,compress_exact,cmpl_decompress=_load_fine_build_tools()
    matches={name:[] for name in FINE_RESOURCE_ORDER};diagnostics={name:[] for name in FINE_RESOURCE_ORDER}
    for ap,idx,_records in indexed:
        for e in idx['entries']:
            virtual=str(e.path).replace('\\','/')
            base=virtual.rsplit('/',1)[-1].casefold()
            wanted=next((name for name in FINE_RESOURCE_ORDER if name.casefold()==base),None)
            if wanted is None: continue
            data=backend.cpk.read_entry({'path':str(ap)},e);meta=FINE_RESOURCE_EXPECTED[wanted]
            rec={'archive':ap.name,'virtual_path':virtual,'entry_id':int(e.id),'bytes':len(data),'sha256':_sha_bytes(data)}
            blob=None;mode=None
            if len(data)==meta['blob_bytes'] and rec['sha256']==meta['blob_sha256']:
                blob=data;mode='EXACT_CMPL'
            else:
                raw=None
                if data[:4]==b'CMPL':
                    try: raw=cmpl_decompress(data)
                    except Exception: raw=None
                else: raw=data
                if raw is not None and len(raw)==meta['raw_bytes'] and _sha_bytes(raw)==meta['raw_sha256']:
                    candidate=compress_exact(raw)
                    if len(candidate)==meta['blob_bytes'] and _sha_bytes(candidate)==meta['blob_sha256']:
                        blob=candidate;mode='RAW_DDS_RECOMPRESSED_EXACT'
            rec['qualification']=mode or 'MISMATCH'
            diagnostics[wanted].append(rec)
            if blob is not None: matches[wanted].append((ap.name.casefold(),virtual.casefold(),int(e.id),blob,rec))
    missing=[name for name in FINE_RESOURCE_ORDER if not matches[name]]
    if missing:
        compact={name:diagnostics[name][:8] for name in missing}
        # Retail EDF6 ships these four only inside the historical runtime-qualified Fine RAB, not as
        # CPK entries (checked 2026-12-05: retail map weather RABs carry Sun02.dds only), so this
        # fallback succeeds only on a pre-warmed cache. Tell the user both ways out.
        raise ValueError('runtime-qualified Fine DDS resources were not found in selected EDF6 CPKs: '+', '.join(missing)
                         +'. The legacy frozen Fine weather needs the user-local runtime-qualified Fine RAB: set EDF6_FINE_SOURCE_RAB to it,'
                         +' or give the project source-owned weather (environment.weather.mode = builtin_daylight_v1, the editor default).'
                         +' candidates='+json.dumps(compact,ensure_ascii=False,sort_keys=True))
    blobs={};provenance={}
    for name in FINE_RESOURCE_ORDER:
        rows=sorted(matches[name],key=lambda x:(x[0],x[1],x[2]));chosen=rows[0];blobs[name]=chosen[3]
        provenance[name]={**chosen[4],'matching_qualified_sources':len(rows),**FINE_RESOURCE_EXPECTED[name]}
    return blobs,provenance


def resolve_fine_compat_from_cpk(game_dir: str | Path, cache_root: str | Path, expected_binding: dict | None = None) -> dict:
    """Rebuild the exact runtime-qualified Fine pair without redistributing frozen weather payloads.

    fine.mae is generated entirely from source semantics. fine.rab is rebuilt from four exact
    resource blobs resolved from an explicit user-local runtime-qualified Fine RAB when supplied,
    otherwise from the user's EDF6 CPKs as a fallback. Both final files must match the
    historical runtime-qualified size/SHA identities before publication into derived cache.
    """
    root=Path(game_dir).expanduser().resolve();cache_root=Path(cache_root).expanduser().resolve()
    backend=_load_cpk_backend();stats=_archive_stats(backend,root);actual_binding=_cached_binding_for_stats(cache_root,stats);indexed=None
    if actual_binding is not None:
        if not binding_matches(expected_binding,actual_binding):
            raise ValueError('selected EDF6 installation does not match the project source binding; rebind the project to this installation explicitly')
        key=actual_binding['fingerprint_sha256'][:24];out=cache_root/'CPKDerived'/key/'FineCompatibility';mae=out/'fine.mae';rab=out/'fine.rab'
        if _valid_cached_file(mae,FINE_EXPECTED['fine.mae']) and _valid_cached_file(rab,FINE_EXPECTED['fine.rab']):
            return {'status':'PASS_CACHE_REUSED','cache_dir':str(out),'fine_mae':str(mae),'fine_rab':str(rab),'source_binding':actual_binding}
    backend,indexed=_archive_rows(root);actual_binding=_binding_from_rows(backend,indexed);_store_binding_cache(cache_root,stats,actual_binding)
    if not binding_matches(expected_binding,actual_binding):
        raise ValueError('selected EDF6 installation does not match the project source binding; rebind the project to this installation explicitly')
    key=actual_binding['fingerprint_sha256'][:24];out=cache_root/'CPKDerived'/key/'FineCompatibility';marker=out/'SOURCE_BINDING.json';mae=out/'fine.mae';rab=out/'fine.rab'
    if _valid_cached_file(mae,FINE_EXPECTED['fine.mae']) and _valid_cached_file(rab,FINE_EXPECTED['fine.rab']):
        return {'status':'PASS_CACHE_REUSED','cache_dir':str(out),'fine_mae':str(mae),'fine_rab':str(rab),'source_binding':actual_binding}
    source_mae=_build_source_fine_mae()
    source_rab_env=os.environ.get('EDF6_FINE_SOURCE_RAB','').strip()
    if source_rab_env:
        blobs,provenance=_resolve_fine_resource_blobs_from_source_rab(source_rab_env)
        source_mode='USER_LOCAL_FINE_RAB'
        status='PASS_SOURCE_MAE__USER_LOCAL_RESOURCE_REBUILT_RAB'
        content_policy='SOURCE_SEMANTICS_PLUS_USER_LOCAL_FINE_RAB_RESOURCES__NO_FINE_PAYLOAD_IN_PLUGIN'
    else:
        blobs,provenance=_resolve_fine_resource_blobs(backend,indexed)
        source_mode='EDF6_CPK_RESOURCE_FALLBACK'
        status='PASS_SOURCE_MAE__CPK_RESOURCE_REBUILT_RAB'
        content_policy='SOURCE_SEMANTICS_PLUS_USER_LOCAL_CPK_RESOURCES__NO_FROZEN_FINE_PAIR_DISTRIBUTED'
    rebuilt_rab=_build_fine_rab_exact(blobs)
    out.mkdir(parents=True,exist_ok=True);_atomic_bytes(mae,source_mae);_atomic_bytes(rab,rebuilt_rab)
    report={'schema':CACHE_SCHEMA,'status':status,'source_binding':actual_binding,'fine_resource_source_mode':source_mode,
            'content_policy':content_policy,
            'mae':FINE_EXPECTED['fine.mae'],'rab':FINE_EXPECTED['fine.rab'],'resources':provenance}
    _atomic_json(marker,report)
    return {'status':report['status'],'cache_dir':str(out),'fine_mae':str(mae),'fine_rab':str(rab),'source_binding':actual_binding,'report':report}

def materialize_compat_profile(packaged_profile_root: str | Path, game_dir: str | Path, cache_root: str | Path, expected_binding: dict | None = None) -> dict:
    """Build a local compatibility profile from source-owned scaffolding + locally resolved Fine weather."""
    src_root = Path(packaged_profile_root).resolve()
    profile_src = src_root / 'Profile'
    if not (profile_src / 'PROFILE_LOCK.json').is_file():
        raise ValueError(f'compatibility profile metadata missing: {profile_src}')
    fine = resolve_fine_compat_from_cpk(game_dir, cache_root, expected_binding=expected_binding)
    binding = fine['source_binding']; key = binding['fingerprint_sha256'][:24]
    dest_root = Path(cache_root).expanduser().resolve() / 'CPKDerived' / key / 'ConservativeProfile'
    dest_profile = dest_root / 'Profile'
    lock = json.loads((profile_src / 'PROFILE_LOCK.json').read_text(encoding='utf-8'))

    # Rebuild derived profile atomically in a sibling staging directory when incomplete/drifted.
    def complete() -> bool:
        for rel, rec in (lock.get('components') or {}).items():
            p = dest_root / rel
            if not _valid_cached_file(p, rec):
                return False
        return True
    if not complete():
        # Use an exclusively owned short stage. The previous implementation
        # deleted both the fixed .tmp sibling and the existing derived profile
        # *before* a replacement copy/verification succeeded.
        stage = Path(tempfile.mkdtemp(prefix='.e6c-', dir=dest_root.parent))
        backup = None
        try:
            shutil.copytree(src_root, stage, dirs_exist_ok=True, ignore=shutil.ignore_patterns('Weather'))
            weather = stage / 'Profile' / 'Weather'; weather.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fine['fine_mae'], weather / 'fine.mae')
            shutil.copy2(fine['fine_rab'], weather / 'fine.rab')
            # Verify the complete frozen profile before replacing old cache.
            for rel, rec in (lock.get('components') or {}).items():
                p = stage / rel
                if not _valid_cached_file(p, rec):
                    raise ValueError(f'CPK-derived compatibility profile component mismatch: {rel}')
            if dest_root.is_symlink() or (hasattr(dest_root, 'is_junction') and dest_root.is_junction()):
                raise ValueError('refusing linked derived profile destination')
            if dest_root.exists():
                backup = dest_root.parent / ('.e6b-' + uuid.uuid4().hex[:12])
                if backup.exists() or backup.is_symlink():
                    raise FileExistsError(f'derived profile backup destination claimed: {backup}')
                dest_root.rename(backup)
            try:
                os.replace(stage, dest_root)
            except Exception:
                if backup is not None:
                    backup.rename(dest_root)
                raise
            if backup is not None:
                shutil.rmtree(backup, ignore_errors=True)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    return {
        'status': 'PASS_PROFILE_READY',
        'profile_root': str(dest_root),
        'source_binding': binding,
        'fine': fine,
    }


def resolve_from_environment(packaged_profile_root: str | Path, expected_binding: dict | None = None) -> Path:
    game = os.environ.get('EDF6_GAME_DIR', '').strip()
    cache = os.environ.get('EDF6_MAPTOOLS_CACHE_DIR', '').strip()
    if not game or not cache:
        raise ValueError('EDF6 source binding is required: set EDF6_GAME_DIR and EDF6_MAPTOOLS_CACHE_DIR (frontends set these automatically)')
    return Path(materialize_compat_profile(packaged_profile_root, game, cache, expected_binding=expected_binding)['profile_root'])
