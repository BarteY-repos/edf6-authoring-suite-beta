#!/usr/bin/env python3
from pathlib import Path
import tempfile,sys
HERE=Path(__file__).resolve().parent;sys.path.insert(0,str(HERE))
from mdb_tool import MDBModel
from map_author_compiler import _apply_material_contract
ROOT=HERE.parent.parent
scaffold=ROOT/'Template/sk_obj_sikiita01.mdb'
dds=ROOT/'Project/Textures/r12_gui_material_albedo.dds'

def main():
    src=MDBModel(scaffold.read_bytes())
    res,rep=_apply_material_contract(src,{'profile':'native_scaffold','textures':{'albedo':{'file':str(dds),'resource':'test_custom.dds'},'normal':'inherit','mask':'inherit'}},lambda x:Path(x))
    assert len(res)==2 and [x['resource'] for x in res]==['test_custom.dds','test_custom.lod.dds']
    assert src.textures[0]['filename']=='test_custom.dds' and src.textures[0]['name']=='test_custom_dds'
    assert src.textures[1]['filename']=='sk_Sikiita01-nm.dds' and src.textures[2]['filename']=='sk_Sikiita01-msk.dds'
    assert rep['textures']['albedo']['mode']=='custom' and rep['textures']['albedo']['lod_resource']=='test_custom.lod.dds'
    src=MDBModel(scaffold.read_bytes())
    _apply_material_contract(src,{'parameters':{'roughness':0.5}},lambda x:Path(x))
    assert abs(next(x for x in src.materials[0]['parameters'] if x['name']=='roughness')['values'][0]-0.5)<1e-9
    try:
        _apply_material_contract(MDBModel(scaffold.read_bytes()),{'parameters':{'not_a_real_param':1}},lambda x:Path(x))
    except ValueError: pass
    else: raise AssertionError('unknown material parameter must fail')
    with tempfile.TemporaryDirectory() as td:
        p=Path(td)/'bad.dds';p.write_bytes(b'notdds')
        try:_apply_material_contract(MDBModel(scaffold.read_bytes()),{'textures':{'albedo':str(p)}},lambda x:Path(x))
        except ValueError: pass
        else:raise AssertionError('invalid DDS must fail')
    print('PASS: R12G material/texture HD+LOD contract selftest')
if __name__=='__main__':main()
