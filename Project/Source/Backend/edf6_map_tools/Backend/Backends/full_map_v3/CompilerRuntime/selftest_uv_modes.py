#!/usr/bin/env python3
from pathlib import Path
import tempfile, json, copy, sys, hashlib
HERE=Path(__file__).resolve().parent; ROOT=HERE.parent.parent; sys.path.insert(0,str(HERE))
from obj_contract import load_obj,to_ir
from map_author_compiler import _resolve_uv_policy,compile_obj

def main():
    obj=ROOT/'Project/sk_objstairs0001.obj'; scaffold=ROOT/'Template/sk_obj_sikiita01.mdb'
    ir=to_ir(load_obj(obj),'sk_objstairs0001')
    a=_resolve_uv_policy(ir,{'mode':'preserve_obj'}); assert a['resolved_mode']=='preserve_obj' and a['source_uv_complete']
    b=_resolve_uv_policy(ir,{'mode':'world_box','meters_per_tile':4}); assert b['resolved_mode']=='world_box' and b['meters_per_tile']==4
    c=_resolve_uv_policy(ir,{'mode':'auto'}); assert c['resolved_mode']=='preserve_obj'
    no=copy.deepcopy(ir)
    for f in no['faces']: f['vt']=[None,None,None]
    assert _resolve_uv_policy(no,{'mode':'auto'})['resolved_mode']=='world_box'
    try:_resolve_uv_policy(no,{'mode':'preserve_obj'});raise AssertionError('preserve_obj accepted missing vt')
    except ValueError:pass
    partial=copy.deepcopy(ir);partial['faces'][0]['vt'][0]=None
    try:_resolve_uv_policy(partial,{'mode':'auto'});raise AssertionError('auto accepted partial vt')
    except ValueError:pass
    print(json.dumps({'status':'PASS','preserve_obj':'strict-complete','world_box':'dominant-axis/configurable-scale','auto':'complete-preserve_or_none-world-box','partial_uv':'fail-closed'},indent=2))
if __name__=='__main__':main()
