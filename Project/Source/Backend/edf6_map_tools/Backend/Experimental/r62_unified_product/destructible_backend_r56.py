from __future__ import annotations

import argparse, base64, copy, hashlib, importlib, json, math, os, re, shutil, struct, subprocess, sys, tempfile, time, zipfile
import destructible_spec_v1 as spec_v1
import quickcheck_manifest
from pathlib import Path

SCHEMA = 'EDF6_MAP_STUDIO_DESTRUCTIBLE_AUTHORING_R15'
APPID = '2291060'
SOURCE_MAP = 'IG_HEIGEN507'
PATCH_MARKER = 'EDF6_NATIVE_REUSE_V2_SHARED_SLOT_ROW_EXPERIMENT_R1'
FAMILY = 'IG_DESTRREPL01'
PROJECT_ID = 'destructible_authoring_r15'


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def writej(p: Path, x):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(x, indent=2, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')


def verify_package_integrity(pkg: Path) -> dict:
    mf = pkg / 'GATE_MANIFEST.json'
    if not mf.is_file():
        raise RuntimeError('GATE_MANIFEST.json missing; refuse to run an unqualified/tampered gate')
    data = json.loads(mf.read_text(encoding='utf-8'))
    if data.get('schema') != 'EDF6_MAP_STUDIO_DESTRUCTIBLE_AUTHORING_R15_MANIFEST':
        raise RuntimeError('unexpected gate manifest schema')
    checked = []
    for rel, expected in sorted(data.get('files', {}).items()):
        q = (pkg / rel).resolve()
        try:
            q.relative_to(pkg.resolve())
        except ValueError as e:
            raise RuntimeError('manifest path escapes gate root: '+rel) from e
        if not q.is_file():
            raise RuntimeError('manifest file missing: '+rel)
        got = sha_file(q)
        if got.casefold() != str(expected).casefold():
            raise RuntimeError(f'gate integrity mismatch: {rel}: {got} != {expected}')
        checked.append(rel)
    return {'status':'PASS','checked_files':checked,'count':len(checked)}


def locate_product_root(start: Path) -> Path:
    candidates = []
    for q in [start.resolve(), Path.cwd().resolve()]:
        candidates += [q, *q.parents]
    seen = set()
    for q in candidates:
        k = str(q).casefold()
        if k in seen:
            continue
        seen.add(k)
        if (q / '_app' / 'MapTools' / 'edf6_map_tools').is_dir():
            return q
    raise RuntimeError('Map Studio root not found. Extract this gate inside the current Map Studio folder and run RUN_ME.cmd there.')


def _steam_roots() -> list[Path]:
    roots = []
    env = os.environ.get('STEAM_PATH', '').strip()
    if env:
        roots.append(Path(env))
    if os.name == 'nt':
        try:
            import winreg
            for hive, key in ((winreg.HKEY_CURRENT_USER, r'Software\\Valve\\Steam'),
                              (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\\WOW6432Node\\Valve\\Steam')):
                try:
                    with winreg.OpenKey(hive, key) as h:
                        for vn in ('SteamPath', 'InstallPath'):
                            try:
                                roots.append(Path(winreg.QueryValueEx(h, vn)[0]))
                            except OSError:
                                pass
                except OSError:
                    pass
        except Exception:
            pass
    roots += [Path(r'C:\\Program Files (x86)\\Steam'), Path(r'C:\\Program Files\\Steam')]
    out, seen = [], set()
    for r in roots:
        try:
            r = r.expanduser().resolve()
        except Exception:
            continue
        k = str(r).casefold()
        if k not in seen and r.is_dir():
            seen.add(k); out.append(r)
    return out


def detect_game_root(state_dir: Path) -> Path | None:
    for k in ('EDF6_GAME_DIR', 'EDF6_GAME_ROOT'):
        v = os.environ.get(k, '').strip()
        if v:
            p = Path(v).expanduser().resolve()
            if (p / 'EDF6.exe').is_file():
                return p
    cfg = state_dir / 'CONFIG.json'
    if cfg.is_file():
        try:
            p = Path(json.loads(cfg.read_text(encoding='utf-8'))['game_root']).expanduser().resolve()
            if (p / 'EDF6.exe').is_file():
                return p
        except Exception:
            pass
    libs = []
    for sr in _steam_roots():
        libs.append(sr)
        vdf = sr / 'steamapps' / 'libraryfolders.vdf'
        if vdf.is_file():
            try:
                txt = vdf.read_text(encoding='utf-8-sig', errors='replace')
                for x in re.findall(r'"path"\s+"([^"]+)"', txt, re.I):
                    libs.append(Path(x.replace('\\\\', '\\')))
            except Exception:
                pass
    seen = set()
    for lib in libs:
        try:
            lib = lib.expanduser().resolve()
        except Exception:
            continue
        k = str(lib).casefold()
        if k in seen:
            continue
        seen.add(k)
        acf = lib / 'steamapps' / f'appmanifest_{APPID}.acf'
        if not acf.is_file():
            continue
        try:
            txt = acf.read_text(encoding='utf-8-sig', errors='replace')
            m = re.search(r'"installdir"\s+"([^"]+)"', txt, re.I)
            if not m:
                continue
            p = (lib / 'steamapps' / 'common' / m.group(1)).resolve()
            if (p / 'EDF6.exe').is_file():
                return p
        except Exception:
            pass
    return None


def folder_picker() -> Path | None:
    if os.name != 'nt':
        return None
    ps = r'''Add-Type -AssemblyName System.Windows.Forms; $d=New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description='Select EARTH DEFENSE FORCE 6 folder (contains EDF6.exe)'; $d.ShowNewFolderButton=$false; if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK){[Console]::Out.Write($d.SelectedPath)}'''
    try:
        cp = subprocess.run(['powershell.exe', '-NoLogo', '-NoProfile', '-STA', '-Command', ps], capture_output=True, text=True)
        s = cp.stdout.strip()
        if s:
            p = Path(s).expanduser().resolve()
            if (p / 'EDF6.exe').is_file():
                return p
    except Exception:
        pass
    return None


def copy_and_patch_core(live: Path, scratch: Path) -> dict:
    if scratch.exists():
        shutil.rmtree(scratch)
    shutil.copytree(live, scratch, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pre_rc_feature_*_backup_*', '*.host_fork_*_backup_*'))
    p = scratch / 'Backend' / 'Backends' / 'native_reuse_v2' / 'native_mapo_templates.py'
    s = p.read_text(encoding='utf-8')
    if 'shared_slot_row' not in s:
        old = """            if not (d_off <= da < d_off + d_count * d_stride) or (da - d_off) % d_stride:\n                raise ValueError('slot descriptor target not in descriptor table')\n            di = (da - d_off) // d_stride\n            draw = bytes(mapo[da:da+d_stride])\n            descriptor = {'source_index': di, 'stride': d_stride,\n                          'raw_b64': base64.b64encode(draw).decode('ascii'), 'sha256': _sha(draw)}\n"""
        new = """            # EDF6_NATIVE_REUSE_V2_SHARED_SLOT_ROW_EXPERIMENT_R1\n            if (d_off <= da < d_off + d_count * d_stride) and (da - d_off) % d_stride == 0:\n                di = (da - d_off) // d_stride\n                draw = bytes(mapo[da:da+d_stride])\n                descriptor = {'kind': 'descriptor_table', 'source_index': di, 'stride': d_stride,\n                              'raw_b64': base64.b64encode(draw).decode('ascii'), 'sha256': _sha(draw)}\n            elif (sh['slot_offset'] <= da < sh['slot_offset'] + sh['slot_count'] * sh['slot_stride']) and (da - sh['slot_offset']) % sh['slot_stride'] == 0:\n                di = (da - sh['slot_offset']) // sh['slot_stride']\n                draw = bytes(mapo[da:da+sh['slot_stride']])\n                descriptor = {'kind': 'shared_slot_row', 'source_index': di, 'stride': sh['slot_stride'],\n                              'raw_b64': base64.b64encode(draw).decode('ascii'), 'sha256': _sha(draw)}\n            else:\n                raise ValueError('slot descriptor target is neither descriptor-table nor aligned shared-slot row')\n"""
        if old not in s:
            raise RuntimeError('native_reuse_v2 scratch patch anchor missing; reconcile against current core before running this experimental gate')
        p.write_text(s.replace(old, new, 1), encoding='utf-8')
    compile(p.read_text(encoding='utf-8'), str(p), 'exec')
    return {'path': str(p), 'sha256': sha_file(p), 'marker': PATCH_MARKER, 'live_core_mutated': False}


def setup_imports(core: Path) -> dict:
    v1 = core / 'Backend' / 'Backends' / 'native_reuse_v1'
    v2 = core / 'Backend' / 'Backends' / 'native_reuse_v2'
    cr = core / 'Backend' / 'Backends' / 'full_map_v3' / 'CompilerRuntime'
    tools = core / 'Backend' / 'Backends' / 'full_map_v3' / 'Tools'
    common = core / 'Backend' / 'Backends' / 'common'
    for p in (v2, v1, cr, tools, common, core):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    names = ['installation_index', 'native_cache_v2', 'native_mapo_templates', 'scene_builder',
             'marc_tool', 'runtime_test_kit', 'V2Core', 'rab_tool', 'cmpl_tool',
             'mdb_tool', 'map_author_compiler', 'source_mesh', 'mesh_compound_serializer',
             'shape_metadata', 'havok2020_serializer', 'tagreader2015', 'havok_merge', 'system_tables']
    mods = {n: importlib.import_module(n) for n in names}
    try:
        mods['test_map_session'] = importlib.import_module('test_map_session')
    except ModuleNotFoundError:
        mods['test_map_session'] = None
    return mods


def extract_source_pair(game: Path, out: Path, installation_index) -> dict:
    wanted = {
        'map/ig_heigen507.mac': 'IG_HEIGEN507.MAC',
        'map/ig_heigen507.mad': 'IG_HEIGEN507.MAD',
    }
    found = {k: [] for k in wanted}
    for ap in installation_index.discover_archives(game):
        idx = installation_index.cpk.index(ap)
        for e in idx.get('entries', []):
            vp = installation_index._norm_virtual(e.path)
            k = vp.casefold()
            if k in found:
                found[k].append((ap, e, vp))
    bad = {k: len(v) for k, v in found.items() if len(v) != 1}
    if bad:
        raise RuntimeError('HEIGEN507 source resolution is not unique: ' + repr(bad))
    out.mkdir(parents=True, exist_ok=True)
    rep = {}
    for key, rows in found.items():
        ap, e, vp = rows[0]
        b = installation_index.cpk.read_entry({'path': str(ap)}, e)
        p = out / wanted[key]
        p.write_bytes(b)
        rep[vp] = {'archive': ap.name, 'bytes': len(b), 'sha256': sha_bytes(b)}
    return rep


def _body_rows(reader, typ_size) -> tuple[int, list[bytes], list[str]]:
    sy = next(i for i, it in enumerate(reader.items) if i and it.typ and it.typ.name == 'hknpPhysicsSystemData' and it.count == 1)
    o = reader.dataStart + reader.items[sy].offset
    bi = struct.unpack_from('<I', reader.d, o + 8)[0]
    it = reader.items[bi]
    stride = typ_size(it.typ)
    if stride != 160:
        raise ValueError(f'body stride {stride} !=160')
    base = reader.dataStart + it.offset
    rows = [bytes(reader.d[base+i*160:base+(i+1)*160]) for i in range(it.count)]
    names = []
    for row in rows:
        ni = struct.unpack_from('<I', row, 20)[0]
        if not ni:
            names.append(''); continue
        nit = reader.items[ni]
        raw = bytes(reader.d[reader.dataStart + nit.offset: reader.dataStart + nit.offset + nit.count])
        names.append(raw.split(b'\0', 1)[0].decode('utf-8', 'replace'))
    return bi, rows, names


def _near_vec(v, target, eps=1e-4):
    return all(abs(float(a) - float(b)) <= eps for a, b in zip(v, target))


def scan_simple_donor(mac: Path, mad: Path, mods: dict) -> tuple[dict, dict]:
    marc = mods['marc_tool']; nmt = mods['native_mapo_templates']; nc = mods['native_cache_v2']
    h, blocks = marc.parse_marc(mac.read_bytes())
    by = {b.name.casefold(): b.payload for b in blocks}
    mapb = by['map.mapb']; mapo = by['map.mapo']
    t1o, t1c, t2o, t2c = struct.unpack_from('<4I', mapb, 0x18)
    if (t2o - t1o) // t1c != 60:
        raise RuntimeError('HEIGEN507 T1 stride is not EDF6/60')
    hp = mods['havok2020_serializer'].load_mad_payload(mad)
    nr = mods['tagreader2015'].TagReader(hp)
    _bi, rows, names = _body_rows(nr, mods['map_author_compiler'].typ_size)
    candidates, rejected = [], []
    for ti in range(t1c):
        try:
            p = nmt.extract_profile(mapb, mapo, t1_index=ti)
            model = p['t1']['strings'].get('model') or ''
            if not model.casefold().endswith('.mdx'):
                raise ValueError('model identity is not .mdx')
            if len(p.get('slots') or []) != 1:
                raise ValueError(f'slot count {len(p.get("slots") or [])} !=1')
            slot = p['slots'][0]
            d = slot.get('descriptor') or {}
            source_slot_index = int(slot.get('source_slot_index', -2))
            if d.get('kind') == 'slotrow':
                # R35/current NativeCache spelling.  For this bounded donor the
                # descriptor must still point at the exact same source slot row.
                if int(d.get('source_slot_index', -1)) != source_slot_index:
                    raise ValueError('descriptor slotrow is not self')
                raw_row = base64.b64decode(slot['raw_row_b64'])
                if d.get('sha256') != sha_bytes(raw_row):
                    raise ValueError('descriptor self slotrow hash mismatch')
            elif d.get('kind') == 'shared_slot_row':
                # Historical R15 spelling retained for old fixtures.
                if int(d.get('source_index', -1)) != source_slot_index:
                    raise ValueError('descriptor shared-slot-row is not self')
            else:
                raise ValueError('descriptor is not an authenticated self slotrow')
            if len(p.get('p58_groups') or []) != 1:
                raise ValueError('p58 group count !=1')
            g = p['p58_groups'][0]
            if len(g.get('pieces') or []) != 1:
                raise ValueError('p58 piece count !=1')
            if int(p['t50']['piece_count']) != 1 or len(p['t50']['rows']) != 1:
                raise ValueError('T50 is not one-piece')
            # Current NativeCache _resolve_profile_bodies() is p58-only; R15's
            # older binding_role API no longer exists.  Resolve both roles from
            # exact retained identities instead of guessing by stem.
            piece_name = str(g['pieces'][0]['name'])
            hkt_rec = (slot.get('strings') or {}).get('hkt') or {}
            primary_hkt = str(hkt_rec.get('full') or '')
            if not primary_hkt.casefold().endswith('.hkt'):
                raise ValueError('primary HKT identity missing')
            primary_identity = primary_hkt[:-4] + '.' + piece_name
            debris_group = str(g['name'])[:-4] if str(g['name']).casefold().endswith('.hkt') else str(g['name'])
            debris_identity = debris_group + '.' + piece_name
            def exact_body(identity, role):
                hits = [i for i,n in enumerate(names) if n.casefold() == identity.casefold()]
                if len(hits) != 1:
                    raise ValueError(f'{role} body identity {identity!r} not unique: {hits}')
                i = hits[0]; row = rows[i]
                return {'source_body_index': i, 'identity': names[i],
                        'material_id': struct.unpack_from('<H',row,16)[0], 'quality_id': row[18],
                        'motion_type': row[32], 'motion_properties_id': struct.unpack_from('<H',row,124)[0]}
            primary = [exact_body(primary_identity, 'primary_hkt')]
            debris = [exact_body(debris_identity, 'p58_piece')]
            bodies = primary + debris
            pr = rows[primary[0]['source_body_index']]; dr = rows[debris[0]['source_body_index']]
            if pr[32] != 0:
                raise ValueError(f'primary motionType {pr[32]} !=0')
            if dr[32] != 2:
                raise ValueError(f'debris motionType {dr[32]} !=2')
            for label, row in (('primary', pr), ('debris', dr)):
                pos = struct.unpack_from('<4f', row, 48); ori = struct.unpack_from('<4f', row, 64)
                lv = struct.unpack_from('<4f', row, 80); av = struct.unpack_from('<4f', row, 96)
                if not _near_vec(pos, (0,0,0,0), 1e-3):
                    raise ValueError(f'{label} local position is non-zero {pos}')
                if not (_near_vec(ori, (0,0,0,1), 1e-3) or _near_vec(ori, (0,0,0,-1), 1e-3)):
                    raise ValueError(f'{label} local orientation is non-identity {ori}')
                # hknpBodyCinfo linear/angular velocity are vector4, but only
                # XYZ are velocity components. Native HEIGEN uses non-zero W.
                if any(abs(float(v)) > 1e-3 for v in lv[:3]) or any(abs(float(v)) > 1e-3 for v in av[:3]):
                    raise ValueError(f'{label} has initial XYZ velocity')
                if struct.unpack_from('<I', row, 140)[0] != 0:
                    raise ValueError(f'{label} uses localFrame; V1 refuses transform-coupled donors')
            stem = model[:-4]
            score = (100 if 'rock' in stem.casefold() else 0) + (20 if p['source_placement_count'] > 1 else 0) - ti * 0.001
            candidates.append({'t1_index': ti, 'model': model, 'stem': stem, 'profile': p,
                               'bodies': bodies, 'primary_body_index': primary[0]['source_body_index'],
                               'debris_body_index': debris[0]['source_body_index'], 'piece_name': g['pieces'][0]['name'],
                               'score': score,
                               'physics': {
                                   'primary': {'material_id': primary[0]['material_id'], 'quality_id': primary[0]['quality_id'], 'motion_type': primary[0]['motion_type']},
                                   'debris': {'material_id': debris[0]['material_id'], 'quality_id': debris[0]['quality_id'], 'motion_type': debris[0]['motion_type'],
                                              'motion_properties_id': debris[0]['motion_properties_id'], 'mass': struct.unpack_from('<f', dr, 112)[0]},
                               }})
        except Exception as e:
            rejected.append({'t1_index': ti, 'reason': str(e)})
    if not candidates:
        raise RuntimeError('NO_SIMPLE_DONOR: HEIGEN507 contains no profile satisfying the fail-closed one-slot/one-piece/self-descriptor/dynamic-debris contract')
    candidates.sort(key=lambda x: x['score'], reverse=True)
    chosen = candidates[0]
    report = {'source_map': SOURCE_MAP, 't1_count': t1c, 'accepted_count': len(candidates),
              'chosen': {k: v for k, v in chosen.items() if k not in ('profile',)},
              'accepted': [{k: v for k, v in x.items() if k not in ('profile',)} for x in candidates],
              'rejected_count': len(rejected), 'rejected_first_30': rejected[:30]}
    return chosen, report


def _reserved_tokens(mapb: bytes) -> list[str]:
    t1o, t1c, t2o, t2c = struct.unpack_from('<4I', mapb, 0x18)
    toks = [bytes(mapb[t2o+i*72+0x34:t2o+i*72+0x44]) for i in range(t2c)]
    if any(len(x) != 16 for x in toks) or len(toks) != len(set(toks)):
        raise ValueError('native T2 token census is not unique')
    return [x.hex() for x in toks]


def _custom_stem(n: int, tag: str) -> str:
    if n < 5:
        raise ValueError(f'donor stem too short for safe custom identity: {n}')
    s = 'dr' + hashlib.sha256(tag.encode()).hexdigest()
    return s[:n]


def _canon_hash(x) -> str:
    return sha_bytes(json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))


def transform_profile(src: dict, tag: str) -> dict:
    p = copy.deepcopy(src)
    donor_model = str(p['t1']['strings']['model'])
    donor_stem = donor_model[:-4]
    stem = _custom_stem(len(donor_stem), tag)
    model = stem + '.mdx'
    if len(model) != len(donor_model):
        raise AssertionError('fixed-width SGO identity length changed')
    sgo = base64.b64decode(p['t1']['sgo_b64'])
    old = donor_stem.encode('utf-16le'); new = stem.encode('utf-16le')
    hits = sgo.count(old)
    if hits < 1:
        # At minimum the exact model identity must occur. This keeps the gate fail-closed.
        oldm = donor_model.encode('utf-16le'); newm = model.encode('utf-16le')
        hits = sgo.count(oldm)
        if hits < 1:
            raise ValueError('donor T1 SGO contains neither donor stem nor exact model identity')
        sgo = sgo.replace(oldm, newm)
    else:
        sgo = sgo.replace(old, new)
    if old in sgo or donor_model.encode('utf-16le') in sgo:
        raise ValueError('donor identity remains in transformed T1 SGO')
    p['t1']['sgo_b64'] = base64.b64encode(sgo).decode('ascii')
    p['t1']['sgo_sha256'] = sha_bytes(sgo)
    p['t1']['strings']['model'] = model
    for k in ('aux_14', 'lod_model', 'aux_2c'):
        p['t1']['strings'][k] = None
    slot = p['slots'][0]
    # The game counts these pointers from the start of the slot row and the writers from the field: delta = field offset / 2.
    slot['strings'] = {
        'hkt': {'full': stem + '.hkt', 'delta_chars': 2},
        'hk_mdb': {'full': stem + '_hk.mdb', 'delta_chars': 10},
        'hk_hkt': {'full': stem + '_hk.hkt', 'delta_chars': 12},
        'mdb': {'full': stem + '.mdb', 'delta_chars': 16},
    }
    old_group = p['p58_groups'][0]['name']
    p['p58_groups'][0]['name'] = stem + '_hk.hkt'
    p['p58_groups'][0]['template_sha256'] = _canon_hash({'name': p['p58_groups'][0]['name'], 'pieces': p['p58_groups'][0]['pieces']})
    slot['collision_group'] = p['p58_groups'][0]['name']
    p['experimental_identity'] = {'tag': tag, 'stem': stem, 'donor_stem': donor_stem, 'donor_group': old_group}
    p['profile_id'] = f'exp_{tag}_{sha_bytes((stem+tag).encode())[:12]}'
    return p


def _i32(b, o): return struct.unpack_from('<i', b, o)[0]
def _u32(b, o): return struct.unpack_from('<I', b, o)[0]
def _put_rel(b, f, target): struct.pack_into('<i', b, f, target - f)

def _ws16(b, o):
    e = o
    while e + 1 < len(b) and b[e:e+2] != b'\0\0': e += 2
    if e + 1 >= len(b): raise ValueError(f'unterminated UTF16 @{o:#x}')
    return bytes(b[o:e]).decode('utf-16le', 'replace')

def _full_delta(b, target):
    p = target
    while p >= 2 and b[p-2:p] != b'\0\0': p -= 2
    return _ws16(b, p), (target - p)//2

def _rel_full(b, f):
    v = _i32(b, f)
    if v in (0, -1): return None
    full, delta = _full_delta(b, f+v)
    return {'full': full, 'delta_chars': delta}

def _append_u16z(out: bytearray, s: str) -> int:
    p = len(out); out.extend(s.encode('utf-16le') + b'\0\0'); return p

def _align(out: bytearray, n=4):
    while len(out) % n: out.append(0)


def build_mapo_custom(base: bytes, profiles: list[dict], mods: dict) -> tuple[bytes, dict]:
    nmt = mods['native_mapo_templates']
    objo, objc = struct.unpack_from('<II', base, 8); sloto, slotc = struct.unpack_from('<II', base, 0x20)
    refo, refc = struct.unpack_from('<II', base, 0x28); stro, strc = struct.unpack_from('<II', base, 0x48)
    if (objc, slotc, refc) != (3,3,3): raise ValueError('authored source shell must be 3/3/3')
    stride = (refo - sloto)//slotc
    if stride != 60: raise ValueError('base MAPO slot stride !=60')
    if any(len(p['slots']) != 1 for p in profiles): raise ValueError('V1 gate requires one slot/profile')
    M = 3 + len(profiles); N = M; gap = base[objo+objc*28:stro]
    new_refo = sloto + M*60; new_objo = new_refo + M*4; new_stro = new_objo + N*28 + len(gap)
    # Keep authored base descriptor target for the three source-owned shell slots only.
    v = _i32(base, sloto + 0x0c)
    if v in (0,-1): raise ValueError('base slot shared descriptor null')
    base_shared = sloto + 0x0c + v
    string_profiles = []
    for i in range(3):
        string_profiles.append({k:_rel_full(base, sloto+i*60+x) for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb'))})
    for p in profiles: string_profiles.append(p['slots'][0]['strings'])
    strings = bytearray(); spos = {}
    for sp in string_profiles:
        for rec in sp.values():
            if rec and rec['full'] not in spos:
                spos[rec['full']] = new_stro + len(strings); strings.extend((rec['full']+'\0').encode('utf-16le'))
    slots = bytearray(); slotrep = []
    for i in range(M):
        gb = sloto + i*60
        if i < 3:
            row = bytearray(base[sloto+i*60:sloto+(i+1)*60]); sp = string_profiles[i]
            struct.pack_into('<i', row, 0x0c, base_shared-(gb+0x0c)); policy='AUTHORED_BASE_SHARED_DESCRIPTOR'
        else:
            p = profiles[i-3]; row = bytearray(base64.b64decode(p['slots'][0]['raw_row_b64'])); sp = p['slots'][0]['strings']
            desc = p['slots'][0].get('descriptor') or {}
            source_slot_index = int(p['slots'][0].get('source_slot_index', -2))
            if desc.get('kind') == 'slotrow':
                ok = int(desc.get('source_slot_index', -1)) == source_slot_index and desc.get('sha256') == sha_bytes(bytes(row))
            elif desc.get('kind') == 'shared_slot_row':
                ok = int(desc.get('source_index', -1)) == source_slot_index
            else:
                ok = False
            if not ok:
                raise ValueError('custom destructible requires authenticated donor self-slot descriptor')
            # Native bounded donor points +0x0c back at its own slot row. Preserve that exact structural policy.
            struct.pack_into('<i', row, 0x0c, gb-(gb+0x0c)); policy='DONOR_SELF_SLOT_DESCRIPTOR'
        for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
            rec = sp.get(k)
            if not rec: struct.pack_into('<i', row, x, 0)
            else: struct.pack_into('<i', row, x, (spos[rec['full']] + 2*int(rec.get('delta_chars',0))) - (gb+x))
        slots += row
        slotrep.append({'index':i,'policy':policy,'strings':{k:(v['full'] if v else None) for k,v in sp.items()}})
    refs = bytearray()
    for i in range(M):
        rb = new_refo + i*4; refs += struct.pack('<i', (sloto+i*60)-rb)
    objects = bytearray()
    for i in range(N):
        src_i = i if i < 3 else 0
        row = bytearray(base[objo+src_i*28:objo+src_i*28+28]); gb = new_objo+i*28
        struct.pack_into('<iI', row, 4, (new_refo+i*4)-gb, 1); objects += row
    out = bytearray(base[:sloto] + slots + refs + objects + gap + strings)
    if len(out) != new_stro + len(strings): raise ValueError('MAPO string rebuild mismatch')
    groups = []
    seen_names = set()
    for p in profiles:
        for g in p['p58_groups']:
            k = g['name'].casefold()
            if k in seen_names: raise ValueError('duplicate transformed p58 group name')
            seen_names.add(k); groups.append(g)
    p58,c58,r58 = nmt.append_p58_templates(out, groups)
    t50 = [nmt.parse_t50_template(base,i) for i in range(3)] + [p['t50'] for p in profiles]
    p50,c50,r50 = nmt.append_t50_templates(out, t50)
    struct.pack_into('<II', out, 8, new_objo, N); struct.pack_into('<II', out, 0x20, sloto, M)
    struct.pack_into('<II', out, 0x28, new_refo, M); struct.pack_into('<II', out, 0x48, new_stro, len(strings)//2)
    struct.pack_into('<IIII', out, 0x50, p50,c50,p58,c58)
    return bytes(out), {'slots':M,'objects':N,'slot_profiles':slotrep,'p58':r58,'p50':r50,'sha256':sha_bytes(out),'bytes':len(out)}


def retarget_crash_mdb(raw: bytes, root_name: str, piece_name: str, mods: dict) -> bytes:
    MDBModel = mods['mdb_tool'].MDBModel; conv = mods['mdb_tool'].convert_model_to_edf6
    m = MDBModel(raw)
    if m.object_count != 1 or m.bone_count < 3 or len(m.name_entries) < 3:
        raise ValueError('authored crash MDB scaffold no longer has simple one-object/3-bone topology')
    m.name_entries[0]['string'] = root_name
    # Preserve the known simple 3-bone topology but give the linked leaf the p58 piece identity.
    m.name_entries[1]['string'] = root_name
    m.name_entries[2]['string'] = piece_name
    for x in m.name_entries[3:]:
        if x.get('string') == 'polymsh': x['string'] = piece_name
    out = conv(m)
    q = MDBModel(out)
    names = [x['string'] for x in q.name_entries]
    if root_name not in names or piece_name not in names:
        raise ValueError('crash MDB hierarchy retarget failed')
    return out


def compile_models(core: Path, work: Path, profiles: list[dict], mods: dict, sources: Path, authoring: dict) -> tuple[dict, bytes]:
    v2core=mods['V2Core']; rab=mods['rab_tool']; cmpl=mods['cmpl_tool']; mac=mods['map_author_compiler']; MDBModel=mods['mdb_tool'].MDBModel
    profile_root = core/'Backend'/'Backends'/'clean_p7_profile'/'Profile'
    base_rab = v2core.rebuild_profile_rab(profile_root); rp = rab.parse_ssa_bytes(base_rab)
    if not all(e['blob'] for e in rp['entries']):  # their models draw with the profile textures
        raise ValueError('Destructible objects of a Map Source need textures that are not part of this release. Turn Destructible off on them.')
    models = [e for e in rp['entries'] if rp['types'][e['tidx']].casefold()=='model']
    if not models: raise ValueError('authored profile RAB has no MODEL scaffold')
    scaffold_raw = cmpl.decompress(models[0]['blob']) if models[0]['blob'][:4]==b'CMPL' else models[0]['blob']
    assetdir = work/'AuthoredAssets'; assetdir.mkdir(parents=True, exist_ok=True)
    scaffold = assetdir/'_scaffold.mdb'; scaffold.write_bytes(scaffold_raw)
    specs = [
      {'tag':entry['id'], 'stem':profile['experimental_identity']['stem'],
       'primary':entry['primary_path'], 'crash':entry['crash_path'],
       'same_geometry':entry['primary_path']==entry['crash_path']}
      for entry,profile in zip(authoring['props'],profiles)
    ]
    if len(specs)!=len(profiles): raise ValueError('authoring/profile length mismatch')
    built=[]; new_entries=[]; model_template=dict(models[0])
    for spec,p in zip(specs,profiles):
        stem=spec['stem']; piece=p['p58_groups'][0]['pieces'][0]['name']; root=stem+'_hk'
        ir1,rep1,res1=mac.compile_obj(spec['primary'],stem,scaffold,assetdir,uv_cfg={'mode':'world_box','meters_per_tile':1.0},material_cfg=None,resolve_path=lambda x:sources/x,scale=(1,1,1))
        if res1: raise ValueError('unexpected custom material resources in primary')
        ir2,rep2,res2=mac.compile_obj(spec['crash'],stem+'_hk',scaffold,assetdir,uv_cfg={'mode':'world_box','meters_per_tile':1.0},material_cfg=None,resolve_path=lambda x:sources/x,scale=(1,1,1))
        if res2: raise ValueError('unexpected custom material resources in crash')
        crash_raw=(assetdir/(stem+'_hk.mdb')).read_bytes(); crash_raw2=retarget_crash_mdb(crash_raw,root,piece,mods)
        (assetdir/(stem+'_hk.mdb')).write_bytes(crash_raw2); crash_c=cmpl.compress_exact(crash_raw2); (assetdir/(stem+'_hk.mdb.cmpl')).write_bytes(crash_c)
        for rn in (stem+'.mdb',stem+'_hk.mdb'):
            ne=dict(model_template); ne['name']=rn; ne['blob']=(assetdir/(rn+'.cmpl')).read_bytes(); new_entries.append(ne)
        built.append({'tag':spec['tag'],'stem':stem,'piece_name':piece,'root_name':root,'same_geometry':spec['same_geometry'],
                      'primary_ir':ir1,'crash_ir':ir2,'primary_report':rep1,'crash_report':rep2,
                      'primary_mdb_sha256':sha_file(assetdir/(stem+'.mdb')),'crash_mdb_sha256':sha_file(assetdir/(stem+'_hk.mdb'))})
    # Insert custom models inside the existing MODEL block, name-sorted, without touching source-owned textures.
    base_entries=[dict(e) for e in rp['entries']]
    model_type = next(i for i,t in enumerate(rp['types']) if t.casefold()=='model')
    non=[e for e in base_entries if int(e['tidx'])!=model_type]; mm=[e for e in base_entries if int(e['tidx'])==model_type] + new_entries
    mm.sort(key=lambda e:e['name'].casefold())
    # Preserve type phase ordering as authored profile (TEXTURE, HD-TEXTURE, MODEL).
    entries=[]
    for tidx,_t in enumerate(rp['types']):
        group = mm if tidx==model_type else [e for e in non if int(e['tidx'])==tidx]
        entries.extend(group)
    out_rab=rab.build_ssa(entries,rp['ver'],rp['types'],preserve_order=True)
    q=rab.parse_ssa_bytes(out_rab); names={e['name'].casefold() for e in q['entries']}
    for b in built:
        for n in (b['stem']+'.mdb',b['stem']+'_hk.mdb'):
            if n.casefold() not in names: raise AssertionError('custom model missing from rebuilt RAB '+n)
    return {'models':built,'rab_sha256':sha_bytes(out_rab),'rab_bytes':len(out_rab)},out_rab


def _item_raw(reader, idx: int, typ_size) -> bytes:
    it=reader.items[idx]; o=reader.dataStart+it.offset
    return bytes(reader.d[o:o+typ_size(it.typ)*it.count])


def build_custom_mad(base_mad: Path, native_mad: Path, donor: dict, built_models: list[dict], out: Path, core: Path, mods: dict, synthetic: bool=False) -> dict:
    hav=mods['havok2020_serializer']; mar=mods['map_author_compiler']; TagReader=mods['tagreader2015'].TagReader
    MutableMad=mods['havok_merge'].MutableMad; merge=mods['system_tables'].merge_required_system_tables; sysinfo=mods['system_tables']._system_info
    SourceMesh=mods['source_mesh'].SourceMesh; serialize=mods['mesh_compound_serializer'].serialize_source_mesh; body_identity=mods['shape_metadata'].body_identity
    v2core=mods['V2Core']
    ap=hav.load_mad_payload(base_mad); ar=TagReader(ap); apart=mar.split_payload(ap); target=MutableMad.from_payload(ar,apart); ats=sysinfo(ar)
    bi=ats['body_array']; bit=ar.items[bi]; stride=mar.typ_size(bit.typ)
    if stride!=160: raise ValueError('authored body stride !=160')
    oldraw=_item_raw(ar,bi,mar.typ_size); oldrows=[oldraw[i*160:(i+1)*160] for i in range(bit.count)]
    if not oldrows: raise ValueError('authored base MAD has no bodies')
    importer=None; table_rep={'synthetic':True}; imported_types=[]
    if synthetic:
        primary_template=bytearray(oldrows[0]); dynamic_template=bytearray(oldrows[0])
        dynamic_template[32]=2; struct.pack_into('<f',dynamic_template,112,100.0); struct.pack_into('<H',dynamic_template,124,1)
    else:
        np=hav.load_mad_payload(native_mad); nr=TagReader(np); npart=mar.split_payload(np); nts=sysinfo(nr)
        nbi=nts['body_array']; nraw=_item_raw(nr,nbi,mar.typ_size); nrows=[nraw[i*160:(i+1)*160] for i in range(nr.items[nbi].count)]
        srcids=[int(donor['primary_body_index']),int(donor['debris_body_index'])]
        table_rep=merge(source_reader=nr,source_parts=npart,target_reader=ar,target_parts=apart,target=target,source_body_indices=srcids)
        importer=table_rep.pop('_importer'); remap=table_rep['remap']; btyp=nr.items[nbi].typ
        def remapped(src_idx:int)->bytearray:
            raw0=nrows[src_idx]; tmp=bytearray(raw0)
            # Deliberately do NOT import donor geometry or donor body name. All collision geometry below is authored.
            struct.pack_into('<I',tmp,0,0); struct.pack_into('<I',tmp,20,0)
            raw=bytearray(importer.import_record_dependencies(btyp,bytes(tmp)))
            smat=struct.unpack_from('<H',raw0,16)[0]; sq=raw0[18]; mt=raw0[32]; smot=struct.unpack_from('<H',raw0,124)[0]
            struct.pack_into('<H',raw,16,remap['material'][smat]); raw[18]=remap['quality'][sq]
            if mt==2: struct.pack_into('<H',raw,124,remap['motion'][smot])
            # New world assigns ids; do not retain donor world's allocated identities.
            struct.pack_into('<I',raw,128,0x00FFFFFF); struct.pack_into('<I',raw,132,0x7FFFFFFF)
            return raw
        primary_template=remapped(srcids[0]); dynamic_template=remapped(srcids[1])
        for old,new in importer.mapping.items():
            t=nr.items[old].typ; imported_types.append(getattr(t,'name',''))
        geom=[x for x in imported_types if 'shape' in x.casefold() or 'mesh' in x.casefold()]
        if geom: raise ValueError('native geometry dependency leaked into custom body closure: '+repr(sorted(set(geom))))
    # Generate all authored collision shapes and names in one source-owned serializer.
    schema=json.loads((core/'Backend'/'Backends'/'full_map_v3'/'Schema'/'EDF6_HAVOK_2020_COLLISION_SCHEMA.json').read_text(encoding='utf-8'))
    s,_=mar.serializer_from_schema(schema); local=[]
    for ordinal,b in enumerate(built_models):
        for kind,ir,name in (("primary",b['primary_ir'],b['stem']+'.polymsh'),("debris",b['crash_ir'],b['stem']+'_hk.'+str(b['piece_name']))):
            verts,tris=v2core.ir_collision(ir); mesh=SourceMesh(tuple(verts),tuple(tris),(0xFFFF,)*len(tris),0.0,'DESTRUCTIBLE_REPLACEMENT_GATE_R1')
            mb=serialize(s,mesh,identity=body_identity(name,100+ordinal*2+(kind=='debris')),preserve_material_tags=False); ni=s.str_item(name)
            local.append({'tag':b['tag'],'kind':kind,'shape_local':mb.shape_item,'name_local':ni,'name':name,'triangles':len(tris)})
    first=len(target.items); mapping={i:first+i-1 for i in range(1,len(s.items))}; gdata=bytearray(s.data)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li]; tid=flag&0xffffff
        if tid>=len(ar.types): raise ValueError(f'generated type id {tid} beyond target types')
        typ=ar.types[tid]; es=mar.typ_size(typ)
        for n in range(cnt): v2core._translate_refs(gdata,typ,off+n*es,mapping)
    while len(target.data)%16: target.data.append(0)
    gb=len(target.data); target.data+=gdata
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li]
        # Generated serializer payload was appended as one contiguous block above.
        # Add only the item-table metadata here; do not ask MutableMad.append_item()
        # to perform a second (zero-byte) data append/alignment operation.
        target.items.append((flag,gb+off,cnt))
    by={(x['tag'],x['kind']):x for x in local}; rows=list(oldrows); custom_report=[]
    for b in built_models:
        for kind,tmpl in (('primary',primary_template),('debris',dynamic_template)):
            x=by[(b['tag'],kind)]; row=bytearray(tmpl); struct.pack_into('<I',row,0,mapping[x['shape_local']]); struct.pack_into('<I',row,20,mapping[x['name_local']])
            rows.append(bytes(row)); custom_report.append({'tag':b['tag'],'kind':kind,'name':x['name'],'motion_type':row[32],'mass':struct.unpack_from('<f',row,112)[0],'shape_item':mapping[x['shape_local']],'name_item':mapping[x['name_local']],'triangles':x['triangles']})
    # Append replacement body array, preserving every existing authored/native base body byte-exactly.
    oldflag=struct.unpack_from('<I',apart['item_table'],bi*12)[0]; body_tid=oldflag&0xffffff
    newbi=target.append_item(type_id=body_tid,count=len(rows),raw=b''.join(rows),source_flag=oldflag,alignment_mod16=ar.items[bi].offset%16)
    sys_off=ar.items[ats['item']].offset; struct.pack_into('<I',target.data,sys_off+8,newbi)
    tmp=out.with_suffix(out.suffix+'.precompact.tmp'); tmp.write_bytes(hav.build_marc(hav.build_payload2(bytes(target.data),apart['type_scope'],target.items)))
    comp=v2core._compact_mad(tmp,out); tmp.unlink(missing_ok=True)
    # Re-open and verify body identities/cardinality and no donor identity leakage.
    op=hav.load_mad_payload(out); rr=TagReader(op); sy=sysinfo(rr); obi=sy['body_array']; oraw=_item_raw(rr,obi,mar.typ_size)
    names=[]; mts=[]
    for i in range(rr.items[obi].count):
        row=oraw[i*160:(i+1)*160]; ni=struct.unpack_from('<I',row,20)[0]
        if ni:
            nit=rr.items[ni]; r0=bytes(rr.d[rr.dataStart+nit.offset:rr.dataStart+nit.offset+nit.count]); names.append(r0.split(b'\0',1)[0].decode('utf-8','replace'))
        else:names.append('')
        mts.append(row[32])
    expected=len(oldrows)+2*len(built_models)
    if rr.items[obi].count!=expected: raise ValueError(f'candidate MAD body count {rr.items[obi].count} != {expected}')
    for b in built_models:
        for n in (b['stem']+'.polymsh',b['stem']+'_hk.'+str(b['piece_name'])):
            if names.count(n)!=1: raise ValueError(f'custom body identity mismatch {n}: {names.count(n)}')
    if not synthetic:
        donor_stem=str(donor['stem']).encode('utf-8')
        if donor_stem in out.read_bytes(): raise ValueError('donor body/resource stem leaked into authored MAD')
    return {'body_count':expected,'custom_bodies':custom_report,'body_names':names,'motion_types':mts,'system_tables':table_rep,'native_dependency_types':sorted(set(imported_types)),'native_geometry_dependency_count':0,'compaction':comp,'sha256':sha_file(out),'bytes':out.stat().st_size}


def build_scene(core: Path, source_dir: Path, work: Path, donor: dict, mods: dict, sources: Path, authoring: dict, synthetic=False) -> dict:
    scene=work/'Scene'; scene.mkdir(parents=True,exist_ok=True)
    profile_root=core/'Backend'/'Backends'/'clean_p7_profile'/'Profile'
    items=authoring['props']; tags=[x['id'] for x in items]
    source_paths={str(path) for e in items for path in (e['primary_path'],e['crash_path'])}
    source_hashes={path:sha_file(Path(path)) for path in sorted(source_paths)}
    profiles=[transform_profile(donor['profile'],tag) for tag in tags]
    stems=[p['experimental_identity']['stem'].casefold() for p in profiles]
    if len(stems)!=len(set(stems)): raise ValueError('custom model stem collision')
    modelrep,out_rab=compile_models(core,work,profiles,mods,sources,authoring)
    mb0,terrainrep=mods['scene_builder'].authored_runtime_mapb(profile_root)
    if synthetic:
        reserved=['00'*16,'01'*16,'02'*16]
    else:
        _h,blocks=mods['marc_tool'].parse_marc((source_dir/f'{SOURCE_MAP}.MAC').read_bytes())
        by={b.name.casefold():b.payload for b in blocks}
        reserved=_reserved_tokens(by['map.mapb'])
    cache={'profiles':{p['profile_id']:p for p in profiles},'reserved_native_t2_tokens':reserved}
    transforms=[{'id':e['id'],'position':e['position'],'rotation_deg':e['rotation_deg']} for e in items]
    pids=[p['profile_id'] for p in profiles]
    mb,mbrep=mods['scene_builder'].build_mapb(mb0,cache,pids,transforms,PROJECT_ID)
    mo0=(profile_root/'Map/mapo.bin').read_bytes();mo,morep=build_mapo_custom(mo0,profiles,mods)
    macblob=mods['marc_tool'].build_marc([
       mods['marc_tool'].MarcBlock('grass.merge.sgo',bytes(mods['V2Core'].GRASS_BYTES),0,0,0),
       mods['marc_tool'].MarcBlock('map.mapb',mb,0,0,0),
       mods['marc_tool'].MarcBlock('map.mapo',mo,0,0,0)])
    (scene/f'{FAMILY}.MAC').write_bytes(macblob);(scene/f'{FAMILY}.MAPB').write_bytes(mb)
    (scene/f'{FAMILY}.MAPO').write_bytes(mo);(scene/f'{FAMILY}.RAB').write_bytes(out_rab)
    native_mad=(source_dir/f'{SOURCE_MAP}.MAD') if not synthetic else profile_root/'Collision/floatingislands01.mad'
    madrep=build_custom_mad(profile_root/'Collision/floatingislands01.mad',native_mad,donor,modelrep['models'],scene/f'{FAMILY}.MAD',core,mods,synthetic=synthetic)
    wmae=profile_root/'Weather/fine.mae';wrab=profile_root/'Weather/fine.rab'
    if wmae.is_file() and wrab.is_file():
        (scene/f'{FAMILY}_FINE.MAE').write_bytes(wmae.read_bytes())
        (scene/f'{FAMILY}_FINE.RAB').write_bytes(wrab.read_bytes())
    elif synthetic:
        (scene/f'{FAMILY}_FINE.MAE').write_bytes(b'')
        (scene/f'{FAMILY}_FINE.RAB').write_bytes(b'')
    else: raise FileNotFoundError('clean_p7 profile missing fine weather files')
    p58=mods['native_mapo_templates'].parse_p58_groups(mo)
    motions=[x['motion_type'] for x in madrep['custom_bodies']]
    expected_motions=[m for _ in items for m in (0,2)]
    count=len(items)
    checks={
      'custom_t1_count':mbrep['t1_count']==3+count,
      'custom_object_count':morep['objects']==3+count,
      'unique_p58_groups':len(p58)==count and all(len(g['pieces'])==1 for g in p58.values()),
      'custom_mad_body_count':madrep['body_count']==3+2*count,
      'custom_mad_motion_pairs':motions==expected_motions,
      'custom_profile_count':len(profiles)==count,
      'no_native_geometry_dependency':madrep['native_geometry_dependency_count']==0}
    if not all(v is True for v in checks.values()):raise RuntimeError('authored destructible scene failed structural checks: '+repr(checks))
    file_names=[f'{FAMILY}.MAC',f'{FAMILY}.MAD',f'{FAMILY}.RAB',f'{FAMILY}_FINE.MAE',f'{FAMILY}_FINE.RAB']
    files={n:{'sha256':sha_file(scene/n),'bytes':(scene/n).stat().st_size} for n in file_names}
    for path,sha in source_hashes.items():
        if sha_file(Path(path))!=sha: raise ValueError('authored OBJ changed during build: '+path)
    safe_entries=[{k:v for k,v in e.items() if k not in ('primary_path','crash_path')} for e in items]
    source_identity={e['id']:{'intact_sha256':source_hashes[str(e['primary_path'])],
          'destroyed_sha256':source_hashes[str(e['crash_path'])]} for e in items}
    rep={'schema':'EDF6_SIMPLE_DESTRUCTIBLE_AUTHORING_SOURCE_SCENE_R15',
      'status':'PASS_SYNTHETIC_SELFTEST' if synthetic else 'PASS_OFFLINE_STRUCTURAL__EDF6_RUNTIME_PENDING',
      'family':FAMILY,'project_id':PROJECT_ID,'authoring':safe_entries,'authored_source_identity':source_identity,
      'donor':{k:v for k,v in donor.items() if k!='profile'},
      'transformed_profiles':[{'profile_id':p['profile_id'],**p['experimental_identity']} for p in profiles],
      'model_build':modelrep,'terrain':terrainrep,'mapb':mbrep,'mapo':morep,'mad':madrep,
      'checks':checks,'files':files,
      'content_policy':'NO_NATIVE_GEOMETRY_DISTRIBUTED__BEHAVIOR_PROFILE_DERIVED_LOCALLY'}
    writej(scene/'BUILD_REPORT_FULL.json',rep)
    writej(scene/'BUILD_REPORT.json',{'schema':'EDF6_DESTRUCTIBLE_AUTHORING_RUNTIME_BUILD_R15','status':'PASS',
       'family_identity':{'product_family':FAMILY},'weather':{'profile':'fine'},'files':files,
       'runtime_boundary':'OFFLINE_STRUCTURAL_PASS__EXACT_EDF6_RUNTIME_PENDING'})
    writej(scene/'project.json',{'schema':'EDF6_MAP_EDITOR_PROJECT_V0_1',
      'project':{'id':PROJECT_ID,'display_name':'Simple Destructible Authoring R15','map_family':FAMILY,'weather':'fine'}})
    return rep


def build_runtime_kit(scene: Path, work: Path, mods: dict) -> dict:
    out=work/'EDF6_RUNTIME_DESTRUCTIBLE_REPLACEMENT_R1.zip'
    return mods['runtime_test_kit'].build_runtime_test_kit(scene/'project.json',scene,out,carrier_pack='MissionPack09',carrier_family='IG_FLOATINGISLANDS01',carrier_profile='fine',addon_version='PRE_RC_DESTRUCTIBLE_REPLACEMENT_GATE_R1')


def ask(prompt: str) -> str:
    while True:
        s=input(prompt+' [Y/N/S=skip]: ').strip().lower()
        if s in ('y','yes','t','tak'): return 'PASS'
        if s in ('n','no','nie'): return 'FAIL'
        if s in ('s','skip','p','pomin'): return 'SKIP'


def launch_and_restore(kit: dict, game: Path, work: Path, mods: dict) -> dict:
    # Use the Runtime Test Kit's own transaction engine. This avoids any dependency on
    # a particular Map Studio wrapper module and preserves the already-qualified exact backup/install/restore contract.
    zp=Path(kit['runtime_test_kit']['path']); stage=work/'RuntimeKitStage'
    if stage.exists(): shutil.rmtree(stage)
    stage.mkdir(parents=True)
    with zipfile.ZipFile(zp,'r') as z:
        bad=z.testzip()
        if bad is not None: raise RuntimeError('runtime kit ZIP CRC failure: '+bad)
        for n in z.namelist():
            q=Path(n)
            if q.is_absolute() or '..' in q.parts: raise RuntimeError('unsafe runtime kit member '+n)
        z.extractall(stage)
    roots=[p for p in stage.iterdir() if p.is_dir() and p.name.startswith('_EDF6_MAPTOOLS_RUNTIME_TEST_')]
    if len(roots)!=1: raise RuntimeError('runtime kit extracted root is ambiguous: '+repr([p.name for p in roots]))
    root=roots[0]; tool=root/'Tools'/'RuntimeTestKit.py'
    if not tool.is_file(): raise RuntimeError('runtime transaction tool missing from generated kit')
    def tx(cmd):
        cp=subprocess.run([sys.executable,str(tool),cmd,'--game-root',str(game)],cwd=str(root),text=True,capture_output=True)
        if cp.stdout: print(cp.stdout,end='' if cp.stdout.endswith('\n') else '\n')
        if cp.stderr: print(cp.stderr,file=sys.stderr,end='' if cp.stderr.endswith('\n') else '\n')
        if cp.returncode: raise RuntimeError(f'RuntimeTestKit {cmd} failed rc={cp.returncode}')
        return {'command':cmd,'returncode':cp.returncode,'stdout':cp.stdout,'stderr':cp.stderr}
    pre=tx('precheck'); ins=tx('install'); status=tx('status'); err=None; rc=None; restore=None
    try:
        print('\n=== EDF6 DESTRUCTIBLE REPLACEMENT RUNTIME ===')
        print('EDF6: Offline -> MissionPack09 -> mission 1.')
        print('Two authored props are side-by-side near the test area.')
        print('LEFT: intact tall bin -> visibly crushed authored replacement.')
        print('RIGHT: intact block -> same geometry as dynamic debris.')
        print('Shoot each until it breaks. Then close EDF6 completely. Restore is automatic.')
        exe=game/'EDF6.exe'
        if not exe.is_file(): raise FileNotFoundError(exe)
        proc=subprocess.Popen([str(exe)],cwd=str(game)); rc=proc.wait()
    except Exception as e:
        err=repr(e)
    finally:
        try: restore=tx('restore')
        except Exception as e:
            raise RuntimeError('RESTORE FAILED after runtime attempt: '+repr(e)) from e
    if err: raise RuntimeError('EDF6 launch/runtime failed after exact restore: '+err)
    return {'process_exit_code':rc,'precheck':pre,'install':ins,'status_check':status,'restore':restore,'kit_root':str(root)}

def selftest(core: Path, pkg: Path) -> dict:
    mods=setup_imports(core); work=pkg/'_selftest_work'
    if work.exists(): shutil.rmtree(work)
    work.mkdir(parents=True)
    # Fake one-piece donor profile using authored shell row + synthetic p58. It exercises all source-owned emitters/MDB/MAD/RAB code, not native behavior semantics.
    profile_root=core/'Backend'/'Backends'/'clean_p7_profile'/'Profile'; mb0,_=mods['scene_builder'].authored_runtime_mapb(profile_root); mo0=(profile_root/'Map/mapo.bin').read_bytes()
    nmt=mods['native_mapo_templates']; t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb0,0x18)
    # Start from T1[0] semantics but create a mock fixed-width SGO identity by preserving its model length.
    basep=nmt._t1_profile(mb0,0); rawt2=bytes(mb0[t2o:t2o+72]); sloto,slotc=struct.unpack_from('<II',mo0,0x20); refo=struct.unpack_from('<I',mo0,0x28)[0]
    slotraw=bytearray(mo0[sloto:sloto+60]); struct.pack_into('<i',slotraw,0x0c,-0x0c)
    strings={k:_rel_full(mo0,sloto+x) for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb'))}
    donor_model=basep['strings']['model']; stem=donor_model[:-4]
    # Ensure SGO contains a patchable stem for the selftest; if not, inject model identity into an unused copy by replacing same-length occurrence of current model only.
    p={'schema':'MOCK','source_t1_index':0,'source_placement_count':1,'t1':basep,
       't2':{'raw_row_b64':base64.b64encode(rawt2).decode(),'template_sha256':'mock'},
       'slots':[{'source_slot_index':0,'raw_row_b64':base64.b64encode(bytes(slotraw)).decode(),'strings':strings,'descriptor':{'kind':'shared_slot_row','source_index':0},'collision_group':'mock_hk.hkt','template_sha256':'mock'}],
       'p58_groups':[{'name':'mock_hk.hkt','pieces':[{'name':'piece','six':6,'support_b64':base64.b64encode(b'\0'*48).decode(),'support_sha256':sha_bytes(b'\0'*48),'radius1_bits':0,'radius2_bits':0}],'template_sha256':'mock'}],
       't50':{'piece_count':1,'rows':[[]],'template_sha256':'mock'}}
    # For transform_profile to remain strict, patch current model into SGO if the profile SGO happens not to contain its T1 model in this authored scaffold.
    sgo=base64.b64decode(p['t1']['sgo_b64']); sb=stem.encode('utf-16le')
    if sb not in sgo:
        # Replace first equally-long printable UTF16 run ending .mdx where possible.
        m=donor_model.encode('utf-16le')
        if m not in sgo:
            # The selftest only needs the compiler path, not donor behavior. Add a trailing ignored UTF16 identity to a private SGO copy.
            sgo += donor_model.encode('utf-16le')+b'\0\0'; p['t1']['sgo_b64']=base64.b64encode(sgo).decode(); p['t1']['sgo_sha256']=sha_bytes(sgo)
    donor={'t1_index':0,'model':donor_model,'stem':stem,'profile':p,'primary_body_index':0,'debris_body_index':0,'piece_name':'piece','physics':{'synthetic':True}}
    negative=quickcheck_manifest.run(pkg)
    base=spec_v1.load(pkg)
    variants={}
    for n in (1,2,3,8):
        entries=[]
        for i in range(n):
            template=base['props'][i % len(base['props'])]
            e=dict(template)
            e['id']='fixture_'+str(i+1)
            e['position']=[390.0+i*7,103.0,-125.0]
            entries.append(e)
        variants['n'+str(n)]={'schema':spec_v1.SCHEMA,'props':entries}
    variants['configured']=base
    checks={}; suites={}
    for label,authoring in variants.items():
        n=len(authoring['props']);check_work=work/label
        rep=build_scene(core,pkg/'_none',check_work,donor,mods,pkg/'Sources',authoring,synthetic=True)
        ok=(rep['status']=='PASS_SYNTHETIC_SELFTEST' and rep['mad']['body_count']==3+2*n
            and all(rep['checks'].values()) and len(rep['authoring'])==n
            and len(set(x['stem'] for x in rep['model_build']['models']))==n)
        checks[label]=ok
        suites[label]={'props':n,'bodies':rep['mad']['body_count'],'t1_count':rep['mapb']['t1_count'],
            'model_count':len(rep['model_build']['models']),'status':rep['status']}
    rep_again=build_scene(core,pkg/'_none',work/'configured_repeat',donor,mods,pkg/'Sources',base,synthetic=True)
    checks['configured_determinism']=rep_again['files']==(json.loads((work/'configured'/'Scene'/'BUILD_REPORT_FULL.json').read_text(encoding='utf-8'))['files'])
    shutil.rmtree(work,ignore_errors=True)
    if not all(checks.values()):raise RuntimeError('selftest failed '+repr(checks))
    return {'status':'PASS','checks':checks,'suites':suites,'negative_validation':negative}


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--game-root'); ap.add_argument('--prepare-only',action='store_true'); ap.add_argument('--selftest-only',action='store_true'); ap.add_argument('--core',type=Path,help=argparse.SUPPRESS); a=ap.parse_args()
    pkg=Path(__file__).resolve().parents[1]
    if a.core:
        core=a.core.resolve(); product=None
    else:
        product=locate_product_root(pkg); live=product/'_app'/'MapTools'/'edf6_map_tools'; core=live
    integ=verify_package_integrity(pkg); print('PACKAGE INTEGRITY:',integ['status'],f"({integ['count']} files)")
    authoring=spec_v1.load(pkg)
    st=selftest(core,pkg); print('OFFLINE SELFTEST:',st['status'])
    if a.selftest_only: return 0
    state_dir=pkg/'State'; work=pkg/'Work'; state_dir.mkdir(exist_ok=True)
    game=Path(a.game_root).expanduser().resolve() if a.game_root else (detect_game_root(state_dir) or folder_picker())
    if game is None or not (game/'EDF6.exe').is_file(): raise SystemExit('FAIL: EDF6 installation could not be resolved')
    writej(state_dir/'CONFIG.json',{'game_root':str(game)})
    if work.exists(): shutil.rmtree(work)
    work.mkdir(parents=True)
    live=product/'_app'/'MapTools'/'edf6_map_tools'; live_probe=live/'Backend'/'Backends'/'native_reuse_v2'/'native_mapo_templates.py'; before=sha_file(live_probe)
    scratch=work/'scratch_core'; patch=copy_and_patch_core(live,scratch); mods=setup_imports(scratch)
    src=work/'NativeSource'; extract=extract_source_pair(game,src,mods['installation_index'])
    donor,scanrep=scan_simple_donor(src/f'{SOURCE_MAP}.MAC',src/f'{SOURCE_MAP}.MAD',mods); writej(state_dir/'DONOR_SCAN.json',scanrep)
    print('Donor:',scanrep['chosen']['model'],'T1',scanrep['chosen']['t1_index'],'piece',scanrep['chosen']['piece_name'])
    scene_rep=build_scene(scratch,src,work,donor,mods,pkg/'Sources',authoring,synthetic=False); kit=build_runtime_kit(work/'Scene',work,mods)
    after=sha_file(live_probe)
    if after!=before: raise RuntimeError('LIVE SHARED CORE CHANGED - experimental gate must be scratch-only')
    prep={'schema':SCHEMA,'status':'OFFLINE_PREPARED__EDF6_RUNTIME_PENDING','product_root':str(product),'game_root':str(game),'package_integrity':integ,'selftest':st,'scratch_extension':patch,'live_core_unchanged':True,'source_extract':extract,'donor_scan':scanrep,'scene':scene_rep,'runtime_kit':kit,'content_policy':'NO_NATIVE_PAYLOAD_DISTRIBUTED__BEHAVIOR_DERIVED_LOCALLY__VISUAL_AND_COLLISION_GEOMETRY_AUTHORED'}
    writej(state_dir/'PREP_REPORT.json',prep)
    print('\nOFFLINE PREP PASS:',len(authoring['props']),'author-defined destructible props, live core unchanged.')
    if a.prepare_only:
        print('PREPARE-ONLY: EDF6 was not modified or launched.'); return 0
    run=launch_and_restore(kit,game,work,mods)
    obs={
      'mission_reaches_gameplay':ask('Did the test mission reach gameplay without a new load/crash regression?'),
      'intact_props_visible_collision':ask('Were all authored props visible and collidable before destruction?'),
    }
    for e in authoring['props']:
        ident=e['id']
        obs[ident+'_replacement_switch']=ask('['+ident+'] Did the configured authored destroyed mesh appear?')
        obs[ident+'_replacement_dynamic']=ask('['+ident+'] Was its debris dynamic and collidable?')
    obs['no_recursive_destruction']=ask('Did debris remain finite/non-recursive?')
    obs['stable_after_all']=ask('Was EDF6 stable after destroying every prop?')
    vals=list(obs.values()); status='RUNTIME_OBSERVED_PASS' if all(x=='PASS' for x in vals) else ('RUNTIME_OBSERVED_FAIL' if 'FAIL' in vals else 'RUNTIME_OBSERVATION_INCOMPLETE')
    final={**prep,'status':status,'runtime_run':run,'observations':obs,'promotion_rule':'PROMOTE_SIMPLE_DESTRUCTIBLE_REPLACEMENT_ONLY_IF_ALL_OBSERVATIONS_PASS'}
    writej(state_dir/'RESULT.json',final)
    print('\nRESULT:',status); print('Previous EDF6 bytes were restored exactly by Test Map session.')
    print('Keep State\\RESULT.json for promotion/rejection evidence.')
    return 0

if __name__=='__main__':
    try: raise SystemExit(main())
    except KeyboardInterrupt: raise
    except Exception as e:
        print('\nFAIL-CLOSED:',repr(e),file=sys.stderr); raise
