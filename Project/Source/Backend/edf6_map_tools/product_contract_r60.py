from __future__ import annotations
import json,re
SCHEMA='EDF6_MAP_STUDIO_PRODUCT_FEATURE_CONTRACT_R60'
STEM=re.compile(r'^[a-z0-9_]{16}$')

def manual_lod(asset_id, stem, source_path):
    if not isinstance(asset_id,str) or not asset_id: raise ValueError('asset_id required')
    if not isinstance(stem,str) or not STEM.fullmatch(stem): raise ValueError('Manual LOD requires exact 16-char lowercase EDF stem')
    if not isinstance(source_path,str) or not source_path: raise ValueError('LOD source required')
    return {'schema':'EDF6_MAP_STUDIO_MANUAL_LOD_R60','asset_id':asset_id,'base_stem':stem,'source':{'mode':'mesh_file','path':source_path},'runtime_pending':True}

def destructible(asset_id,destroyed_source):
    if not isinstance(asset_id,str) or not asset_id: raise ValueError('asset_id required')
    if not isinstance(destroyed_source,str) or not destroyed_source: raise ValueError('destroyed source required')
    return {'schema':'EDF6_SIMPLE_DESTRUCTIBLE_AUTHORING_V1_ADAPTER_R60','asset_id':asset_id,'destroyed_source':{'mode':'mesh_file','path':destroyed_source},'physics_profile':'R42_HEIGEN_ONE_PIECE_NATIVE_MASS','raw_physics_knobs_exposed':False,'runtime_pending':True}

def collapse(group_id, modules, links, canonical_links_fn):
    if not isinstance(group_id,str) or not group_id.strip(): raise ValueError('group_id required')
    if not isinstance(modules,list) or len(modules)<2: raise ValueError('Collapse Object requires at least two modules')
    if len(set(modules))!=len(modules): raise ValueError('duplicate module asset')
    pairs=canonical_links_fn(len(modules),links)
    return {'schema':'EDF6_MAP_STUDIO_COLLAPSE_OBJECT_R60','group_id':group_id.strip(),'modules':list(modules),'links':[list(x) for x in pairs],'piece_order':'module_order_then_p58_piece_order','t50_scalar_ui_exposed':False,'runtime_pending':True}

def roundtrip(rec):
    return json.loads(json.dumps(rec,sort_keys=True,separators=(',',':')))
