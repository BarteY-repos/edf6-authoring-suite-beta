from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

MAX_PREVIEW_VERTICES = 500_000
MAX_PREVIEW_TRIANGLES = 1_000_000

_STEMS = {
    'wooden_box_large': 'com_sk_woodenbox_l1',
    'base_tent': 'com_sk_basetent01',
    'forklift': 'kenki_ym_forklift01',
}

class NativePropPreviewError(ValueError):
    pass

# Session-local caches. Integrity is still checked on first use of each unchanged
# cache generation; repeated placements/previews then reuse the parsed RAB and
# decoded geometry instead of hashing and decoding the same bytes again.
_V1_VALIDATION_CACHE={}
_V2_VALIDATION_CACHE={}
_V1_PARSED_RAB_CACHE={}
_V2_PARSED_RAB_CACHE={}
_V1_GEOMETRY_CACHE={}
_V2_GEOMETRY_CACHE={}

def _stat_identity(path:Path)->tuple[str,int,int]:
    p=Path(path).resolve();st=p.stat();return (str(p),int(st.st_size),int(st.st_mtime_ns))

def _cache_token(parts)->str:
    return hashlib.sha256(repr(parts).encode('utf-8')).hexdigest()

def clear_preview_caches()->None:
    _V1_VALIDATION_CACHE.clear();_V2_VALIDATION_CACHE.clear();_V1_PARSED_RAB_CACHE.clear();_V2_PARSED_RAB_CACHE.clear();_V1_GEOMETRY_CACHE.clear();_V2_GEOMETRY_CACHE.clear()


def _sha256(path: Path) -> str:
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def validate_cache_integrity(cache_dir: Path | str) -> dict:
    cache_dir=Path(cache_dir).resolve()
    mp=cache_dir/'NATIVE_PROP_CACHE.json'
    if not mp.is_file():raise NativePropPreviewError(f'Native Prop Cache manifest missing: {mp}')
    x=json.loads(mp.read_text(encoding='utf-8'))
    if x.get('schema')!='EDF6_NATIVE_PROP_CACHE_V0_1' or x.get('status')!='PASS':
        raise NativePropPreviewError('Native Prop Cache manifest has unsupported schema/status')
    profiles=x.get('profiles') or {}
    missing=[cid for cid in _STEMS if cid not in profiles]
    if missing:raise NativePropPreviewError(f'Native Prop Cache lacks profiles: {missing}')
    files=x.get('files') or {}
    nr=cache_dir/str(files.get('native_resources','native_resources.rab'))
    cm=cache_dir/str(files.get('source_collision','source_collision.edf5.mad'))
    for p in (nr,cm):
        if not p.is_file():raise NativePropPreviewError(f'Native Prop Cache file missing: {p.name}')
    identity=(_stat_identity(mp),_stat_identity(nr),_stat_identity(cm))
    cached=_V1_VALIDATION_CACHE.get(identity)
    if cached is not None:return cached
    rab=x.get('native_rab') or {}
    if int(rab.get('bytes',-1))!=nr.stat().st_size or str(rab.get('sha256','')).lower()!=_sha256(nr):
        raise NativePropPreviewError('native_resources.rab failed Native Prop Cache size/SHA-256 integrity check')
    srcmad=(x.get('sources') or {}).get('mad') or {}
    if srcmad:
        if int(srcmad.get('bytes',-1))!=cm.stat().st_size or str(srcmad.get('sha256','')).lower()!=_sha256(cm):
            raise NativePropPreviewError('source_collision.edf5.mad failed Native Prop Cache size/SHA-256 integrity check')
    out={'manifest':x,'native_resources':nr,'source_collision':cm,'cache_identity':identity,'cache_key':_cache_token(identity)}
    _V1_VALIDATION_CACHE[identity]=out
    return out


def _runtime_modules():
    import sys
    root=Path(__file__).resolve().parent/'Backend'/'Backends'/'full_map_v3'/'CompilerRuntime'
    if str(root) not in sys.path:sys.path.insert(0,str(root))
    from rab_tool import parse_ssa_bytes
    from cmpl_tool import decompress
    from mdb_tool import MDBModel,decode_lane
    return parse_ssa_bytes,decompress,MDBModel,decode_lane


def _select_model_entry(parsed: dict, catalog_id: str) -> dict:
    stem=_STEMS.get(catalog_id)
    if not stem:raise NativePropPreviewError(f'Unsupported native prop catalog ID: {catalog_id!r}')
    types=parsed['types']
    models=[e for e in parsed['entries'] if types[e['tidx']].casefold()=='model' and e['name'].casefold().endswith('.mdb')]
    exact=[e for e in models if e['name'].casefold()==(stem+'.mdb').casefold()]
    if len(exact)==1:return exact[0]
    candidates=[e for e in models if e['name'].casefold().startswith(stem.casefold()) and '_lod' not in e['name'].casefold()]
    if len(candidates)!=1:
        raise NativePropPreviewError(f'{catalog_id}: expected one visual MDB for stem {stem!r}, got {[e["name"] for e in candidates]}')
    return candidates[0]


def extract_mdb_geometry(raw: bytes) -> dict:
    _parse,_decompress,MDBModel,decode_lane=_runtime_modules()
    m=MDBModel(raw)
    vertices=[];faces=[];mesh_count=0
    for obj in m.objects:
        for mesh in obj['meshes']:
            mesh_count+=1
            if int(mesh['topology'])!=0:raise NativePropPreviewError(f'Unsupported MDB preview topology {mesh["topology"]}; expected triangle list')
            decls=[d for d in mesh['declarations'] if d['semantic_name']=='POSITION']
            if len(decls)!=1:raise NativePropPreviewError(f'MDB mesh must have exactly one POSITION declaration, got {len(decls)}')
            d=decls[0];fmt=int(d['format']);width=int(d['width']);off=int(d['byte_offset']);stride=int(mesh['stride'])
            if width<=0 or off+width>stride:raise NativePropPreviewError('Invalid POSITION declaration bounds')
            base=len(vertices);vdata=mesh['vertex_data']
            for i in range(int(mesh['vertex_count'])):
                p=i*stride+off;vals=decode_lane(fmt,vdata[p:p+width])
                if len(vals)<3:raise NativePropPreviewError('POSITION lane has fewer than 3 components')
                vertices.append((float(vals[0]),float(vals[1]),float(vals[2])))
            idata=mesh['index_data'];ic=int(mesh['index_count'])
            if ic%3:raise NativePropPreviewError(f'MDB triangle-list index count is not divisible by 3: {ic}')
            if len(idata)!=ic*2:raise NativePropPreviewError('MDB index byte count mismatch')
            inds=struct.unpack('<'+'H'*ic,idata) if ic else ()
            if inds and max(inds)>=int(mesh['vertex_count']):raise NativePropPreviewError('MDB index out of bounds')
            for i in range(0,ic,3):faces.append((base+inds[i],base+inds[i+1],base+inds[i+2]))
            if len(vertices)>MAX_PREVIEW_VERTICES or len(faces)>MAX_PREVIEW_TRIANGLES:
                raise NativePropPreviewError('Native prop preview exceeds safety geometry cap')
    if not vertices or not faces:raise NativePropPreviewError('Native prop visual MDB contains no previewable triangles')
    return {'vertices':vertices,'faces':faces,'mesh_count':mesh_count,'vertex_count':len(vertices),'triangle_count':len(faces)}


def load_native_prop_preview(cache_dir: Path | str, catalog_id: str) -> dict:
    info=validate_cache_integrity(cache_dir)
    key=(info['cache_identity'],str(catalog_id))
    cached=_V1_GEOMETRY_CACHE.get(key)
    if cached is not None:return cached
    parse_ssa_bytes,decompress,_MDB,_decode=_runtime_modules()
    rp=_V1_PARSED_RAB_CACHE.get(info['cache_identity'])
    if rp is None:
        rp=parse_ssa_bytes(info['native_resources'].read_bytes());_V1_PARSED_RAB_CACHE[info['cache_identity']]=rp
    e=_select_model_entry(rp,catalog_id)
    raw=decompress(e['blob']) if e['blob'][:4]==b'CMPL' else e['blob']
    geom=extract_mdb_geometry(raw)
    geom.update({'catalog_id':catalog_id,'source_mdb':e['name'],'cache_manifest':str(Path(cache_dir)/'NATIVE_PROP_CACHE.json'),'cache_key':info['cache_key']})
    _V1_GEOMETRY_CACHE[key]=geom
    return geom


# R73 recovered from retained R6 release-hardening authority.
def validate_v2_cache_integrity(cache_dir: Path | str) -> dict:
    cache_dir=Path(cache_dir).resolve()
    mp=cache_dir/'NATIVE_PROP_CACHE_V2.json'
    if not mp.is_file():raise NativePropPreviewError(f'Native Prop Cache V2 manifest missing: {mp}')
    x=json.loads(mp.read_text(encoding='utf-8'))
    if x.get('schema')!='EDF6_NATIVE_PROP_CACHE_V2' or x.get('status')!='PASS_OFFLINE_CACHE_V2':
        raise NativePropPreviewError('Native Prop Cache V2 manifest has unsupported schema/status')
    files=x.get('files') or {}
    nr=cache_dir/str(files.get('native_resources','native_resources.rab'))
    cm=cache_dir/str(files.get('source_collision','source_collision.edf6.mad'))
    for p in (nr,cm):
        if not p.is_file():raise NativePropPreviewError(f'Native Prop Cache V2 file missing: {p.name}')
    identity=(_stat_identity(mp),_stat_identity(nr),_stat_identity(cm))
    cached=_V2_VALIDATION_CACHE.get(identity)
    if cached is not None:return cached
    rab=(x.get('union') or {}).get('rab') or {}
    if int(rab.get('bytes',-1))!=nr.stat().st_size or str(rab.get('sha256','')).lower()!=_sha256(nr):
        raise NativePropPreviewError('native_resources.rab failed Native Prop Cache V2 size/SHA-256 integrity check')
    srcmad=(x.get('sources') or {}).get('mad') or {}
    if int(srcmad.get('bytes',-1))!=cm.stat().st_size or str(srcmad.get('sha256','')).lower()!=_sha256(cm):
        raise NativePropPreviewError('source_collision.edf6.mad failed Native Prop Cache V2 size/SHA-256 integrity check')
    out={'manifest':x,'native_resources':nr,'source_collision':cm,'manifest_path':mp,'cache_identity':identity,'cache_key':_cache_token(identity)}
    _V2_VALIDATION_CACHE[identity]=out
    return out


def load_native_prop_v2_preview(cache_dir: Path | str, profile_id: str) -> dict:
    info=validate_v2_cache_integrity(cache_dir)
    key=(info['cache_identity'],str(profile_id))
    cached=_V2_GEOMETRY_CACHE.get(key)
    if cached is not None:return cached
    profile=(info['manifest'].get('profiles') or {}).get(profile_id)
    if not profile:raise NativePropPreviewError(f'Native Prop Cache V2 lacks profile: {profile_id!r}')
    model=str(profile.get('display_model') or '')
    if not model.casefold().endswith('.mdx'):raise NativePropPreviewError(f'V2 profile has invalid display model: {model!r}')
    mdb=model[:-4]+'.mdb'
    parse_ssa_bytes,decompress,_MDB,_decode=_runtime_modules()
    rp=_V2_PARSED_RAB_CACHE.get(info['cache_identity'])
    if rp is None:
        rp=parse_ssa_bytes(info['native_resources'].read_bytes());_V2_PARSED_RAB_CACHE[info['cache_identity']]=rp
    types=rp['types'];hits=[e for e in rp['entries'] if types[e['tidx']].casefold()=='model' and e['name'].casefold()==mdb.casefold()]
    if len(hits)!=1:raise NativePropPreviewError(f'{profile_id}: expected exactly one visual MDB {mdb!r}, got {[e["name"] for e in hits]}')
    e=hits[0];raw=decompress(e['blob']) if e['blob'][:4]==b'CMPL' else e['blob'];geom=extract_mdb_geometry(raw)
    geom.update({'profile_id':profile_id,'source_mdb':e['name'],'display_model':model,'cache_manifest':str(info['manifest_path']),'cache_key':info['cache_key']})
    _V2_GEOMETRY_CACHE[key]=geom
    return geom

