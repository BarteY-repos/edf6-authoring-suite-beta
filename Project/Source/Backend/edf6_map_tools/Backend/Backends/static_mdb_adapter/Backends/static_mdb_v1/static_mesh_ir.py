#!/usr/bin/env python3
from __future__ import annotations
from dataclasses import dataclass, field
import math

@dataclass(frozen=True)
class IRCorner:
    v:int
    vt:int|None=None
    vn:int|None=None
    vt1:int|None=None
    vt2:int|None=None

@dataclass(frozen=True)
class IRTriangle:
    corners:tuple[IRCorner,IRCorner,IRCorner]
    material:str='__default__'
    group:str='default'

@dataclass
class StaticMeshIR:
    positions:list[tuple[float,float,float]]
    uvs:list[tuple[float,float]]=field(default_factory=list)
    normals:list[tuple[float,float,float]]=field(default_factory=list)
    triangles:list[IRTriangle]=field(default_factory=list)
    materials:list[str]=field(default_factory=lambda:['__default__'])
    groups:list[str]=field(default_factory=lambda:['default'])
    metadata:dict=field(default_factory=dict)
    # Additional authored UV sets. Index 0 here is TEXCOORD1, index 1 is TEXCOORD2.
    # UV0 remains in `uvs` for backwards compatibility with the runtime-qualified writer.
    extra_uvs:list[list[tuple[float,float]]]=field(default_factory=list)

    def uv_set_count(self)->int:
        return (1 if self.uvs else 0) + len(self.extra_uvs)

    def validate(self)->dict:
        errors=[]
        if not self.positions: errors.append('no positions')
        if not self.triangles: errors.append('no triangles')
        if len(self.extra_uvs)>2: errors.append('authored static intake supports at most three UV sets total')
        for i,p in enumerate(self.positions):
            if len(p)!=3 or not all(math.isfinite(float(x)) for x in p): errors.append(f'position[{i}] invalid')
        for i,u in enumerate(self.uvs):
            if len(u)!=2 or not all(math.isfinite(float(x)) for x in u): errors.append(f'uv0[{i}] invalid')
        for si,uvset in enumerate(self.extra_uvs,1):
            for i,u in enumerate(uvset):
                if len(u)!=2 or not all(math.isfinite(float(x)) for x in u): errors.append(f'uv{si}[{i}] invalid')
        for i,n in enumerate(self.normals):
            if len(n)!=3 or not all(math.isfinite(float(x)) for x in n): errors.append(f'normal[{i}] invalid')
        for fi,f in enumerate(self.triangles):
            if len(f.corners)!=3: errors.append(f'triangle[{fi}] not 3 corners'); continue
            vis=[c.v for c in f.corners]
            if len(set(vis))<3: errors.append(f'triangle[{fi}] duplicate vertex')
            for c in f.corners:
                if not 0<=c.v<len(self.positions): errors.append(f'triangle[{fi}] v OOB')
                if c.vt is not None and not 0<=c.vt<len(self.uvs): errors.append(f'triangle[{fi}] vt0 OOB')
                if c.vt1 is not None:
                    if len(self.extra_uvs)<1 or not 0<=c.vt1<len(self.extra_uvs[0]): errors.append(f'triangle[{fi}] vt1 OOB')
                if c.vt2 is not None:
                    if len(self.extra_uvs)<2 or not 0<=c.vt2<len(self.extra_uvs[1]): errors.append(f'triangle[{fi}] vt2 OOB')
                if c.vn is not None and not 0<=c.vn<len(self.normals): errors.append(f'triangle[{fi}] vn OOB')
        used_m=[]; used_g=[]
        for f in self.triangles:
            if f.material not in used_m: used_m.append(f.material)
            if f.group not in used_g: used_g.append(f.group)
        return {'status':'PASS' if not errors else 'FAIL','errors':errors[:100],
                'positions':len(self.positions),'uvs':len(self.uvs),'uv_sets':self.uv_set_count(),
                'uv_set_sizes':[len(self.uvs)]+[len(x) for x in self.extra_uvs] if self.uvs else [],
                'normals':len(self.normals),'triangles':len(self.triangles),'materials':used_m,'groups':used_g,
                'metadata':self.metadata}
