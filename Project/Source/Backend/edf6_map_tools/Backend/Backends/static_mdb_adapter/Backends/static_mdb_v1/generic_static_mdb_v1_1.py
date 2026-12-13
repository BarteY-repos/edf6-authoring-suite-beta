#!/usr/bin/env python3
"""V1.1 in-memory StaticMeshIR front door over persisted donor-free v1 writer.

v0.4 extension:
- preserves authored UV0/UV1/UV2 in StaticMeshIR;
- emits three TEXCOORD streams for the offline Terrain PBR (3 UV) candidate;
- retains byte-compatible one-UV layouts for qualified legacy/Standard PBR profiles.
"""
from __future__ import annotations
import copy,json,struct
from pathlib import Path
from static_mesh_ir import StaticMeshIR
import generic_static_mdb as v1


def ir_to_visualobj(ir:StaticMeshIR):
    vr=ir.validate()
    if vr['status']!='PASS': raise ValueError(vr['errors'])
    faces=[v1.Face(tuple(v1.Corner(c.v,c.vt,c.vn,c.vt1,c.vt2) for c in t.corners),t.material,t.group) for t in ir.triangles]
    return v1.VisualOBJ(ir.positions,ir.uvs,ir.normals,faces,list(ir.materials),list(ir.groups),ir.metadata.get('source_sha256','IR'),copy.deepcopy(ir.extra_uvs))


def _add(a,b): return tuple(a[i]+b[i] for i in range(3))
def _raw_tangent(a,b,c,ua,ub,uc):
    e1=v1._vsub(b,a);e2=v1._vsub(c,a)
    du1=ub[0]-ua[0];dv1=ub[1]-ua[1];du2=uc[0]-ua[0];dv2=uc[1]-ua[1]
    det=du1*dv2-dv1*du2
    if abs(det)<1e-12:return e1,v1._cross(e1,e2)
    inv=1.0/det
    return (tuple((e1[i]*dv2-e2[i]*dv1)*inv for i in range(3)),tuple((e2[i]*du1-e1[i]*du2)*inv for i in range(3)))

def _safe_tangent(n,t):
    q=tuple(t[i]-n[i]*v1._dot(n,t) for i in range(3))
    if v1._dot(q,q)<1e-18:
        ax=min(((abs(n[i]),i) for i in range(3)))[1];base=[0.,0.,0.];base[ax]=1.;q=v1._cross(tuple(base),n)
    return v1._norm(q)


def _build_mesh_indexed(obj,faces,material_index,mesh_index,uv_mode,meters):
    if len(faces)>v1.MAX_TRIANGLES_PER_MESH: raise AssertionError('mesh chunk too large')
    profile_name=v1._mesh_profile(obj,material_index); profile=v1.MATERIAL_PROFILES[profile_name]
    decls,stride=v1._layout_for_profile(profile_name); need_uvs=int(profile.get('uv_sets',1)); extra=obj.extra_uvs or []
    if need_uvs==3:
        if uv_mode!='preserve_obj': raise ValueError('Terrain PBR (3 UV) requires preserved authored UV sets')
        if len(extra)<2: raise ValueError('Terrain PBR (3 UV) requires UV0 + UV1 + UV2')
    keys=[];key_to_i={};accum_t=[];accum_b=[];normals=[];positions=[];uvvals=[];tri_keys=[]
    for fi,face in enumerate(faces):
        a,b,c=[obj.positions[q.v] for q in face.corners]
        gn=v1._norm(v1._cross(v1._vsub(b,a),v1._vsub(c,a)))
        uv0=[obj.uvs[q.vt] for q in face.corners] if uv_mode=='preserve_obj' else [v1._world_box_uv(obj.positions[q.v],gn,meters) for q in face.corners]
        rt,rb=_raw_tangent(a,b,c,*uv0);rowkeys=[]
        for corner,u0 in zip(face.corners,uv0):
            n=gn if corner.vn is None else v1._norm(obj.normals[corner.vn])
            uvset=[u0]
            if need_uvs==3:
                if corner.vt1 is None or corner.vt2 is None: raise ValueError('Terrain PBR (3 UV) has incomplete UV1/UV2 corner coverage')
                uvset.extend((extra[0][corner.vt1],extra[1][corner.vt2]))
            key=(corner.v,tuple(uvset),corner.vn if corner.vn is not None else ('face',fi))
            qi=key_to_i.get(key)
            if qi is None:
                qi=len(keys);key_to_i[key]=qi;keys.append(key);accum_t.append((0.,0.,0.));accum_b.append((0.,0.,0.));normals.append(n);positions.append(obj.positions[corner.v]);uvvals.append(tuple(uvset))
            accum_t[qi]=_add(accum_t[qi],rt);accum_b[qi]=_add(accum_b[qi],rb);rowkeys.append(qi)
        tri_keys.extend(rowkeys)
    if len(keys)>v1.MAX_MESH_VERTICES: raise AssertionError(f'indexed mesh still exceeds uint16 vertex limit: {len(keys)}')
    vdata=bytearray()
    for i in range(len(keys)):
        n=normals[i];tt=_safe_tangent(n,accum_t[i]);bn=v1._norm(v1._cross(n,tt))
        if v1._dot(bn,accum_b[i])<0:bn=v1._mul(bn,-1)
        lanes={'POSITION':(*positions[i],1.0),'NORMAL':(*n,1.0),'BINORMAL':(*bn,1.0),'TANGENT':(*tt,1.0),'BLENDWEIGHT':(1.0,0.0,0.0,0.0),'BLENDINDICES':(2,0,0,0)}
        row=bytearray(stride)
        for d in decls:
            val=uvvals[i][d['stream']] if d['semantic_name']=='TEXCOORD' else lanes[d['semantic_name']]
            row[d['byte_offset']:d['byte_offset']+d['width']]=v1.encode_lane(d['format'],val)
        vdata+=row
    idata=struct.pack('<'+'H'*len(tri_keys),*tri_keys)
    return {'topology':0,'skinned':1,'bones_per_vertex':1,'material_index':material_index,'stride':stride,'vertex_count':len(keys),'mesh_index':mesh_index,'index_count':len(tri_keys),'declarations':copy.deepcopy(decls),'vertex_data':bytes(vdata),'index_data':idata}


def compile_static_ir(ir:StaticMeshIR,stem:str,out_path:Path,config=None,compression='none',indexed=True):
    obj=ir_to_visualobj(ir)
    old=v1._build_mesh
    if indexed:v1._build_mesh=_build_mesh_indexed
    try:doc,meta=v1.build_document(obj,stem,config)
    finally:v1._build_mesh=old
    raw,serialization=v1.serialize_profiled_document(doc,meta['material_profiles']);meta['profile_serialization']=serialization
    audit=v1.audit_mdb(raw,{'mesh_count':len(doc.objects[0]['meshes']),'material_count':len(doc.materials),'material_profiles':meta['material_profiles']})
    if audit['status']!='PASS': raise ValueError('MDB self-audit failed: '+repr(audit['errors']))
    blob=None
    if compression!='none':
        if compression not in ('exact','fast'):raise ValueError('compression exact|fast|none')
        blob=(v1.cmpl.compress_exact(raw) if compression=='exact' else v1.cmpl.compress_fast(raw))
        if v1.cmpl.decompress(blob)!=raw:raise AssertionError('CMPL roundtrip mismatch')
    out_path.parent.mkdir(parents=True,exist_ok=True);out_path.write_bytes(raw)
    if blob is not None:out_path.with_suffix(out_path.suffix+'.cmpl').write_bytes(blob)
    rep={'status':'PASS','schema':'EDF6_GENERIC_STATIC_MDB_V1_1','source_ir':ir.validate(),'stem':stem,'indexed_vertex_reuse':indexed,'meta':meta,'audit':audit,'cmpl':{'mode':compression,'bytes':len(blob) if blob else None,'sha256':v1.sha(blob) if blob else None,'roundtrip':blob is not None}}
    out_path.with_suffix('.audit.json').write_text(json.dumps(rep,indent=2)+'\n')
    return rep
