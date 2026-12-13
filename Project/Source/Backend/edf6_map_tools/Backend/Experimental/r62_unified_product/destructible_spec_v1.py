from __future__ import annotations
import json, math, re
from pathlib import Path

SCHEMA = 'EDF6_SIMPLE_DESTRUCTIBLE_AUTHORING_V1'
ID_RE = re.compile(r'^[a-z][a-z0-9_]{1,31}$')
MAX_PROPS = 8
MAX_OBJ_BYTES = 32 * 1024 * 1024


def _local_obj(root: Path, value: object) -> Path:
    if not isinstance(value, str) or not value or '\x00' in value or '\\' in value:
        raise ValueError('OBJ path must be a portable nonempty forward-slash path')
    raw = Path(value)
    if raw.is_absolute() or ':' in value or any(part in ('.','..','') for part in raw.parts):
        raise ValueError('nonlocal/unsafe OBJ path: '+value)
    if not value.startswith('Sources/') or raw.suffix.lower()!='.obj':
        raise ValueError('OBJ must be inside Sources and end with .obj: '+value)
    q = (root/raw).resolve(strict=True)
    try: q.relative_to((root/'Sources').resolve(strict=True))
    except ValueError as exc: raise ValueError('OBJ resolves outside Sources') from exc
    if not q.is_file() or not 0 < q.stat().st_size <= MAX_OBJ_BYTES:
        raise ValueError('missing, empty or oversized OBJ: '+value)
    return q


def _vec3(x: object, label: str) -> list[float]:
    if not isinstance(x,list) or len(x)!=3 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or abs(v)>100000 for v in x):
        raise ValueError(label+' must be three finite bounded numbers')
    return [float(v) for v in x]


def validate(root: Path, data: object) -> dict:
    if not isinstance(data,dict) or set(data)!={'schema','props'} or data['schema']!=SCHEMA:
        raise ValueError('incorrect manifest schema/keys')
    items=data['props']
    if not isinstance(items,list) or not 1 <= len(items) <= MAX_PROPS:
        raise ValueError('props count must be 1..8')
    result=[];ids=set()
    for i,rec in enumerate(items):
        if not isinstance(rec,dict) or set(rec)!={'id','intact_obj','destroyed_obj','position','rotation_deg'}:
            raise ValueError(f'prop[{i}] wrong keys')
        ident=rec['id']
        if not isinstance(ident,str) or not ID_RE.fullmatch(ident) or ident.casefold() in ids:
            raise ValueError(f'prop[{i}] missing/duplicate/unsafe id')
        ids.add(ident.casefold())
        primary=_local_obj(root,rec['intact_obj']);crash=_local_obj(root,rec['destroyed_obj'])
        pos=_vec3(rec['position'],'position')
        rot=_vec3(rec['rotation_deg'],'rotation_deg')
        # Experimental donor behavior has only identity rotations runtime-supported.
        if any(v != 0.0 for v in rot):
            raise ValueError('R15 conservatively requires zero rotation; destruction rotations not yet runtime qualified')
        result.append({'id':ident,'intact_obj':str(rec['intact_obj']),'destroyed_obj':str(rec['destroyed_obj']),
                       'primary_path':primary,'crash_path':crash,'position':pos,'rotation_deg':rot})
    return {'schema':SCHEMA,'props':result}


def load(root: Path) -> dict:
    cfg=root/'Authoring'/'destructible_props.json'
    return validate(root,json.loads(cfg.read_text(encoding='utf-8')))
