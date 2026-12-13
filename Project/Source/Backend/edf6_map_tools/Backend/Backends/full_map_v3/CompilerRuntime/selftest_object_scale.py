#!/usr/bin/env python3
from pathlib import Path
import tempfile, json, math, sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from map_author_compiler import compile_obj,_apply_ir_scale,_positive_scale3

root=HERE.parent.parent
obj=root/'Project'/'sk_objstairs0001.obj'
sc=root/'Template'/'sk_obj_sikiita01.mdb'
with tempfile.TemporaryDirectory() as td:
    ir,rep,res=compile_obj(obj,'sk_scaleprobe001',sc,Path(td),{'mode':'world_box','meters_per_tile':4.0},None,lambda x:Path(x),scale=(2.0,2.0,2.0))
    assert rep['scale']==[2.0,2.0,2.0]
    assert ir['bounds']['min']==[-15.0,0.0,-12.0],ir['bounds']
    assert ir['bounds']['max']==[15.0,10.0,12.0],ir['bounds']
    assert abs(ir['signed_volume']-4320.0)<1e-5,ir['signed_volume']
    assert res==[]
# non-uniform inverse-transpose normal sanity
x={'positions':[[1,2,3],[-1,0,2],[0,1,-2]],'normals':[[1,1,0]],'bounds':{'min':[-1,0,-2],'max':[1,2,3]},'signed_volume':1.0,'contract':{}}
y=_apply_ir_scale(x,(2.0,1.0,0.5))
n=y['normals'][0]
want=(0.5,1.0,0.0);l=math.sqrt(want[0]**2+want[1]**2);want=(want[0]/l,want[1]/l,0.0)
assert max(abs(n[i]-want[i]) for i in range(3))<1e-8,(n,want)
for bad in [(0,1,1),(-1,1,1),(1,float('nan'),1)]:
    try:_positive_scale3(bad,'bad')
    except ValueError:pass
    else:raise AssertionError(bad)
print('PASS: positive XYZ object scale is baked into shared visual/collision IR; uniform 2x stairs bounds/volume exact')
