from __future__ import annotations
import importlib.util
from pathlib import Path

ROOT=Path(__file__).resolve().parent
MOD=ROOT/'Backend'/'Backends'/'native_reuse_v1'/'installation_index.py'

def _load_backend():
    # Import with its sibling modules available, without making Backend a public addon package.
    import sys
    nr=str(MOD.parent)
    if nr not in sys.path:sys.path.insert(0,nr)
    spec=importlib.util.spec_from_file_location('edf6_maptools_native_installation_index',MOD)
    if spec is None or spec.loader is None:raise RuntimeError('cannot load native installation index backend')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

_backend=_load_backend()
SCHEMA=_backend.SCHEMA

def load_or_build(game_dir,force=False):return _backend.load_or_build_index(game_dir,force=force)
def filter_items(report,query='',status='ALL'):return _backend.filter_browser_items(report,query,status)
def inspect_object(game_dir,report,virtual_path):return _backend.inspect_object_sgo(game_dir,report,virtual_path)
def write_portable_census(report,path):return _backend.write_portable_census(report,path)

def analyze_candidate(game_dir,report,model_or_id):return _backend.analyze_candidate_closure(game_dir,report,model_or_id)
def write_candidate_closure(report,path):return _backend.write_candidate_closure_report(report,path)

# R73 recovered from retained R6 release-hardening authority.
def _load_v2_backend():
    import sys, json, tempfile, shutil, hashlib, struct
    v2=ROOT/'Backend'/'Backends'/'native_reuse_v2'
    cr=ROOT/'Backend'/'Backends'/'full_map_v3'/'CompilerRuntime'
    for q in (str(v2),str(cr)):
        if q not in sys.path:sys.path.insert(0,q)
    import native_cache_v2, qualification, marc_tool
    return native_cache_v2,qualification,marc_tool

def _catalog_row(report:dict, model_or_id:str)->dict:
    key=str(model_or_id or '').strip().casefold();hits=[]
    for row in report.get('map_model_catalog',[]):
        vals=(row.get('id',''),row.get('model',''),row.get('display_name',''),row.get('catalog_id',''))
        if any(str(v).strip().casefold()==key for v in vals if v is not None):hits.append(row)
    if len(hits)!=1:raise ValueError(f'native model must resolve uniquely, got {len(hits)} for {model_or_id!r}')
    return hits[0]

def _t1_index_for_model(mac:bytes,model:str,marc_tool)->int:
    import struct
    _h,blocks=marc_tool.parse_marc(mac);by={b.name.casefold():b.payload for b in blocks};mb=by.get('map.mapb')
    if mb is None or mb[:4]!=b'MAPB':raise ValueError('source MAC has no valid map.mapb')
    t1o,t1c,t2o,_=struct.unpack_from('<4I',mb,0x18);stride=(t2o-t1o)//t1c
    if stride!=60:raise ValueError(f'unsupported source T1 stride {stride}')
    def i32(o):return struct.unpack_from('<i',mb,o)[0]
    def ws(o):
        e=o
        while e+1<len(mb) and mb[e:e+2]!=b'\0\0':e+=2
        if e+1>=len(mb):raise ValueError('unterminated MAPB UTF16')
        return mb[o:e].decode('utf-16le','replace')
    hits=[]
    for i in range(t1c):
        f=t1o+i*stride+0x0c;v=i32(f)
        if v not in (0,-1) and ws(f+v).casefold()==model.casefold():hits.append(i)
    if len(hits)!=1:raise ValueError(f'expected one T1 for {model!r}, got {hits}')
    return hits[0]

def prepare_v2_profile_cache(game_dir,report,model_or_id,cache_dir,authored_base_mad=None):
    """Build/extend one user-local V2 cache from an indexed native source map.

    One cache currently owns one native source map.  Repeated calls against the
    same map extend the cache with additional T1 profiles atomically.
    """
    import json,tempfile,shutil,hashlib
    native_cache_v2,qualification,marc_tool=_load_v2_backend()
    row=_catalog_row(report,model_or_id);model=str(row.get('model') or '')
    if row.get('status') not in {'MAP_PLACED_SELF_CONTAINED_CANDIDATE','QUALIFIED_RUNTIME'}:
        raise ValueError(f'V2 cache preparation requires a self-contained native map candidate; status={row.get("status")!r}')
    observations=sorted((row.get('observations') or []),key=lambda x:str(x.get('virtual_path','')).casefold())
    if not observations:raise ValueError(f'candidate has no native-map observations: {model}')
    root=Path(game_dir).expanduser().resolve();out=Path(cache_dir).expanduser().resolve()
    last=None
    for obs in observations:
        mac_vp=str(obs.get('virtual_path') or '').replace('\\','/')
        if not mac_vp.casefold().endswith('.mac'):continue
        rab_vp=mac_vp[:-4]+'.RAB';mad_vp=mac_vp[:-4]+'.MAD'
        try:
            mac=_backend.read_indexed_resource(root,report,mac_vp);rab=_backend.read_indexed_resource(root,report,rab_vp);mad=_backend.read_indexed_resource(root,report,mad_vp)
            ti=_t1_index_for_model(mac,model,marc_tool)
            chosen=(mac_vp,mac,rab,mad,ti);break
        except Exception as e:last=e
    else:
        raise ValueError(f'no complete source-map triplet for {model}: {last}')
    mac_vp,mac,rab,mad,ti=chosen
    existing=[]
    mp=out/'NATIVE_PROP_CACHE_V2.json'
    if mp.is_file():
        old=json.loads(mp.read_text(encoding='utf-8'))
        if old.get('schema')!='EDF6_NATIVE_PROP_CACHE_V2':raise ValueError('configured cache folder contains a non-V2 manifest')
        if str(old.get('source_virtual_path','')).casefold()!=mac_vp.casefold():
            raise ValueError('one Native-Reuse V2 cache currently supports one native source map; choose a different cache folder for this source family')
        src=old.get('sources') or {}
        checks=(('mac',mac),('mad',mad),('rab',rab))
        for key,data in checks:
            if (src.get(key) or {}).get('sha256')!=hashlib.sha256(data).hexdigest():raise ValueError(f'existing V2 cache source drift: {key}')
        existing=sorted({int(p.get('source_t1_index')) for p in (old.get('profiles') or {}).values() if p.get('source_t1_index') is not None})
    indices=sorted(set(existing+[int(ti)]))
    with tempfile.TemporaryDirectory(prefix='edf6_native_v2_prepare_') as td:
        td=Path(td);sm=td/'source.mac';sd=td/'source.mad';sr=td/'source.rab';build=td/'cache'
        sm.write_bytes(mac);sd.write_bytes(mad);sr.write_bytes(rab)
        rep=native_cache_v2.build_cache(source_mac=sm,source_mad=sd,source_rab=sr,t1_indices=indices,outdir=build,authored_base_mad=Path(authored_base_mad).resolve() if authored_base_mad else None,source_virtual_path=mac_vp)
        qrep=qualification.qualify_cache(rep);(build/'RUNTIME_QUALIFICATION.json').write_text(json.dumps(qrep,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
        out.mkdir(parents=True,exist_ok=True)
        for name in ('NATIVE_PROP_CACHE_V2.json','native_resources.rab','source_collision.edf6.mad','RUNTIME_QUALIFICATION.json'):
            shutil.copy2(build/name,out/name)
    final=native_cache_v2.load_cache(out);qrep=qualification.qualify_cache(final)
    hits=[pid for pid,p in final['profiles'].items() if str(p.get('display_model','')).casefold()==model.casefold()]
    if len(hits)!=1:raise ValueError(f'prepared cache does not resolve selected model uniquely: {hits}')
    pid=hits[0];q=qrep['profiles'][pid]
    return {'cache_dir':str(out),'source_virtual_path':mac_vp,'profile_id':pid,'model':model,'qualification':q,'profile_count':len(final['profiles']),'qualified_count':qrep['qualified_count']}

def load_v2_cache_status(cache_dir):
    import json
    native_cache_v2,qualification,_=_load_v2_backend();x=native_cache_v2.load_cache(Path(cache_dir));return x,qualification.qualify_cache(x)

def prepare_golden_v2_cache_fast(game_dir, cache_dir, models, authored_base_mad=None):
    """Prepare the three Golden V2 profiles without the whole-install MAP census.

    This is intentionally Golden-specific: the runtime-qualified representative
    batch is sourced from MAP/NW_EUROPE01.{MAC,MAD,RAB}.  We still index every
    discovered CPK TOC and require each source path to resolve uniquely, but we
    read/scan only that one native map family instead of every MAP/*.MAC.
    """
    import json, tempfile, shutil, datetime
    native_cache_v2, qualification, marc_tool = _load_v2_backend()
    root = Path(game_dir).expanduser().resolve()
    out = Path(cache_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    progress = out / 'GOLDEN_V2_PREP_PROGRESS.txt'
    progress.write_text('Golden V2 targeted prepare start\n', encoding='utf-8')

    def note(msg: str):
        with progress.open('a', encoding='utf-8') as f:
            f.write(msg.rstrip() + '\n')

    wanted = {
        'map/nw_europe01.mac': 'MAP/NW_EUROPE01.MAC',
        'map/nw_europe01.mad': 'MAP/NW_EUROPE01.MAD',
        'map/nw_europe01.rab': 'MAP/NW_EUROPE01.RAB',
    }
    found = {k: [] for k in wanted}
    archives = _backend.discover_archives(root)
    note(f'CPK TOC scan: {len(archives)} archive(s)')
    for ap in archives:
        note(f'Indexing TOC: {ap.name}')
        idx = _backend.cpk.index(ap)
        for e in idx.get('entries', []):
            vp = _backend._norm_virtual(e.path)
            key = vp.casefold()
            if key in found:
                found[key].append((ap, idx, e, vp))
    for key, rows in found.items():
        if len(rows) != 1:
            raise ValueError(f'Golden V2 source must resolve uniquely: {wanted[key]} -> {len(rows)} source(s)')

    blobs = {}
    for key, rows in found.items():
        ap, idx, e, vp = rows[0]
        note(f'Reading {vp} from {ap.name}')
        blobs[key] = _backend.cpk.read_entry({'path': str(ap)}, e)

    mac = blobs['map/nw_europe01.mac']
    mad = blobs['map/nw_europe01.mad']
    rab = blobs['map/nw_europe01.rab']
    model_list = [str(x) for x in models]
    indices = [_t1_index_for_model(mac, model, marc_tool) for model in model_list]
    note('Resolved Golden T1 indices: ' + ', '.join(f'{m}={i}' for m, i in zip(model_list, indices)))

    with tempfile.TemporaryDirectory(prefix='edf6_golden_v2_fast_') as td:
        td = Path(td)
        sm, sd, sr = td/'source.mac', td/'source.mad', td/'source.rab'
        sm.write_bytes(mac); sd.write_bytes(mad); sr.write_bytes(rab)
        build = td/'cache'
        note('Building compact 3-profile Native-Reuse V2 cache')
        rep = native_cache_v2.build_cache(
            source_mac=sm, source_mad=sd, source_rab=sr,
            t1_indices=indices, outdir=build,
            authored_base_mad=Path(authored_base_mad).resolve() if authored_base_mad else None,
            source_virtual_path='MAP/NW_EUROPE01.MAC',
        )
        qrep = qualification.qualify_cache(rep)
        (build/'RUNTIME_QUALIFICATION.json').write_text(json.dumps(qrep, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
        if int(qrep.get('profile_count', 0)) != len(model_list) or int(qrep.get('qualified_count', 0)) != len(model_list):
            raise ValueError(f'Golden V2 targeted qualification failed: {qrep.get("qualified_count")}/{qrep.get("profile_count")}')
        for name in ('NATIVE_PROP_CACHE_V2.json','native_resources.rab','source_collision.edf6.mad','RUNTIME_QUALIFICATION.json'):
            shutil.copy2(build/name, out/name)

    final = native_cache_v2.load_cache(out)
    qfinal = qualification.qualify_cache(final)
    note(f'PASS: {qfinal.get("qualified_count")}/{qfinal.get("profile_count")} runtime-qualified profiles ready')
    return {
        'cache_dir': str(out),
        'source_virtual_path': 'MAP/NW_EUROPE01.MAC',
        'models': model_list,
        't1_indices': indices,
        'profile_count': int(qfinal.get('profile_count', 0)),
        'qualified_count': int(qfinal.get('qualified_count', 0)),
        'qualification': qfinal,
        'progress_log': str(progress),
    }
