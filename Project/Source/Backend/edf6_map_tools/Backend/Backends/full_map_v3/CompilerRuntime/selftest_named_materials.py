#!/usr/bin/env python3
from pathlib import Path
import copy, tempfile, sys, hashlib
HERE=Path(__file__).resolve().parent; sys.path.insert(0,str(HERE))
from map_author_compiler import _resolve_named_material, compile_obj
ROOT=HERE.parent.parent
OBJ=ROOT/'Project/sk_objstairs0001.obj'
SCAFFOLD=ROOT/'Template/sk_obj_sikiita01.mdb'
DDS=ROOT/'Project/Textures/r12_gui_material_albedo.dds'

CFG={
  'profile':'native_scaffold',
  'textures':{
    'albedo':{'file':str(DDS),'resource':'shared_named_albedo.dds'},
    'normal':'inherit','mask':'inherit'
  },
  'parameters':{'roughness':0.5}
}

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
    project={'materials':{'shared':copy.deepcopy(CFG)},'defaults':{}}
    cfg,ref=_resolve_named_material(project,{'stem':'sk_objstairs0001','material_ref':'shared'})
    assert ref=='shared' and cfg==CFG and cfg is not project['materials']['shared']
    cfg['textures']['normal']='changed-only-local-copy'
    assert project['materials']['shared']['textures']['normal']=='inherit'
    inline,ref=_resolve_named_material(project,{'stem':'sk_objstairs0001','material':copy.deepcopy(CFG)})
    assert ref is None and inline==CFG
    project2={'materials':{'shared':copy.deepcopy(CFG)},'defaults':{'material_ref':'shared'}}
    defaulted,ref=_resolve_named_material(project2,{'stem':'sk_objstairs0001'})
    assert ref=='shared' and defaulted==CFG
    for bad in [
      ({'materials':{}},{'stem':'x','material_ref':'missing'}),
      ({'materials':{'shared':CFG}},{'stem':'x','material_ref':'shared','material':CFG}),
      ({'materials':['bad']},{'stem':'x','material_ref':'shared'}),
    ]:
      try:_resolve_named_material(*bad)
      except ValueError: pass
      else: raise AssertionError('invalid named-material state must fail closed')
    # Named vs inline must compile to byte-exact MDB/CMPL and identical resource bytes.
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
      A=Path(a);B=Path(b)
      _,ra,ta=compile_obj(OBJ,'sk_objstairs0001',SCAFFOLD,A,{'mode':'world_box','meters_per_tile':4.0},copy.deepcopy(CFG),lambda x:Path(x))
      resolved,_=_resolve_named_material({'materials':{'shared':copy.deepcopy(CFG)}},{'stem':'sk_objstairs0001','material_ref':'shared'})
      _,rb,tb=compile_obj(OBJ,'sk_objstairs0001',SCAFFOLD,B,{'mode':'world_box','meters_per_tile':4.0},resolved,lambda x:Path(x))
      assert sha(A/'sk_objstairs0001.mdb')==sha(B/'sk_objstairs0001.mdb')
      assert sha(A/'sk_objstairs0001.mdb.cmpl')==sha(B/'sk_objstairs0001.mdb.cmpl')
      assert [(x['resource'],hashlib.sha256(x['raw']).hexdigest()) for x in ta]==[(x['resource'],hashlib.sha256(x['raw']).hexdigest()) for x in tb]
      assert ra['material']==rb['material']
    print('PASS: v0.3.3 named material_ref resolves byte-exact to inline material contract')
if __name__=='__main__':main()
