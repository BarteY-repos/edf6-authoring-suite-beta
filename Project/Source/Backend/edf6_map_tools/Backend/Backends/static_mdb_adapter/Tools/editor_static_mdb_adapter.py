#!/usr/bin/env python3
from __future__ import annotations
import argparse,hashlib,json,math,re,sys
from copy import deepcopy
from pathlib import Path
HERE=Path(__file__).resolve().parent; ROOT=HERE.parent
sys.path.insert(0,str(ROOT/'Core')); sys.path.insert(0,str(ROOT/'Backends'/'static_mdb_v1'))
import edf6_editor_core as core
from static_mesh_ir import StaticMeshIR,IRCorner,IRTriangle
from fbx_static_adapter import load_fbx_static
import generic_static_mdb as v1
from generic_static_mdb_v1_1 import compile_static_ir
from cmpl_tool import compress_literal,decompress

def sha(b): return hashlib.sha256(b).hexdigest()
def slug(s):
 q=re.sub(r'[^A-Za-z0-9_]+','_',s).strip('_').lower()
 return q or 'asset'
def safe_stem(asset_id,requested=None,suffix=''):
 if requested:
  base=requested
  if not re.fullmatch(r'[A-Za-z0-9_]+',base): raise ValueError('edf_stem must be ASCII letters/digits/_')
 else:
  base='ed_'+slug(asset_id)
 if suffix:
  h=hashlib.sha256(suffix.encode()).hexdigest()[:5]; base=(base[:10]+'_'+h)
 if len(base)>16: base=base[:10]+'_'+hashlib.sha256(base.encode()).hexdigest()[:5]
 return base

def _normalize_closed_component_winding(ir:StaticMeshIR)->StaticMeshIR:
 # Restore the runtime-positive Generic V3 OBJ intake semantic: closed, consistently
 # oriented components are normalized outward. Open visual meshes remain untouched.
 # Do this component-wise so generic multi-part OBJ remains supported.
 tris=list(ir.triangles); edge_faces={}
 for ti,t in enumerate(tris):
  ids=[c.v for c in t.corners]
  for a,b in ((ids[0],ids[1]),(ids[1],ids[2]),(ids[2],ids[0])):
   edge_faces.setdefault(tuple(sorted((a,b))),[]).append(ti)
 adj=[set() for _ in tris]
 for fs in edge_faces.values():
  if len(fs)==2:
   adj[fs[0]].add(fs[1]);adj[fs[1]].add(fs[0])
 seen=set(); components=[]
 for i in range(len(tris)):
  if i in seen: continue
  stack=[i];seen.add(i);comp=[]
  while stack:
   j=stack.pop();comp.append(j)
   for k in adj[j]:
    if k not in seen:seen.add(k);stack.append(k)
  components.append(comp)
 flipped=[]; reports=[]
 for ci,comp in enumerate(components):
  cset=set(comp); edges={}
  for ti in comp:
   ids=[c.v for c in tris[ti].corners]
   for a,b in ((ids[0],ids[1]),(ids[1],ids[2]),(ids[2],ids[0])):
    edges[tuple(sorted((a,b)))]=edges.get(tuple(sorted((a,b))),0)+1
  closed=bool(edges) and all(v==2 for v in edges.values())
  vol=0.0
  if closed:
   for ti in comp:
    a,b,c=[ir.positions[x.v] for x in tris[ti].corners]
    vol += (a[0]*(b[1]*c[2]-b[2]*c[1])-a[1]*(b[0]*c[2]-b[2]*c[0])+a[2]*(b[0]*c[1]-b[1]*c[0]))/6.0
   if vol < -1e-8:
    for ti in comp:
     t=tris[ti]; a,b,c=t.corners
     tris[ti]=IRTriangle((a,c,b),t.material,t.group)
    flipped.append(ci);vol=-vol
  reports.append({'component':ci,'triangles':len(comp),'closed_two_manifold':closed,'signed_volume_after':vol,'flipped':ci in flipped})
 out=deepcopy(ir);out.triangles=tris;out.metadata=dict(out.metadata)
 out.metadata.update({'closed_component_winding_policy':'normalize_outward__open_unchanged','winding_components':reports,'winding_flipped_components':flipped})
 return out

def obj_to_ir(path:Path)->StaticMeshIR:
 o=v1.load_visual_obj(path)
 tris=[]
 for f in o.faces: tris.append(IRTriangle(tuple(IRCorner(c.v,c.vt,c.vn) for c in f.corners),f.material,f.group))
 ir=StaticMeshIR(list(o.positions),list(o.uvs),list(o.normals),tris,list(o.materials),list(o.groups),{'source_format':'OBJ','source_file':path.name,'source_sha256':o.source_sha256})
 return _normalize_closed_component_winding(ir)

def _v_from_the_top(ir:StaticMeshIR)->StaticMeshIR:
 """OBJ and FBX count V from the bottom of the picture, an EDF6 MDB from the top (as in every game MDB)."""
 flip=lambda uvs:[(u,1.0-v) for u,v in uvs]
 ir.uvs=flip(ir.uvs);ir.extra_uvs=[flip(x) for x in ir.extra_uvs]
 ir.metadata['uv_v_origin']='top'
 return ir

def load_ir(path:Path,material_name='EditorMaterial',preserve_materials=False)->StaticMeshIR:
 ext=path.suffix.lower()
 if ext=='.fbx': return _v_from_the_top(load_fbx_static(path,material_name,component_groups=True,normalize_closed_winding=True,preserve_materials=preserve_materials))
 if ext=='.obj': return _v_from_the_top(obj_to_ir(path))
 raise ValueError(f'static_mdb_v1 adapter v0.1 supports FBX/OBJ now, not {ext}')

def bounds(pos):
 return tuple(min(p[k] for p in pos) for k in range(3)),tuple(max(p[k] for p in pos) for k in range(3))
def anchor_for(ir,policy):
 mn,mx=bounds(ir.positions)
 if policy=='origin': return (0.,0.,0.)
 if policy=='center_aabb': return tuple((mn[k]+mx[k])*0.5 for k in range(3))
 if policy=='top_center_aabb': return ((mn[0]+mx[0])*0.5,mx[1],(mn[2]+mx[2])*0.5)
 raise ValueError(f'unsupported bake_anchor {policy!r}')
def bake_scale(ir:StaticMeshIR,scale,anchor_policy):
 sx,sy,sz=map(float,scale); a=anchor_for(ir,anchor_policy)
 out=deepcopy(ir)
 out.positions=[(a[0]+sx*(p[0]-a[0]),a[1]+sy*(p[1]-a[1]),a[2]+sz*(p[2]-a[2])) for p in ir.positions]
 # inverse-transpose for diagonal positive scale
 nn=[]
 for n in ir.normals:
  q=(n[0]/sx,n[1]/sy,n[2]/sz); l=math.sqrt(sum(x*x for x in q)); nn.append(tuple(x/l for x in q) if l else q)
 out.normals=nn
 out.metadata=dict(out.metadata);out.metadata.update({'editor_baked_scale':list(scale),'editor_bake_anchor':anchor_policy,'editor_bake_anchor_local_m':list(a)})
 return out

def _public_material_spec(asset_id,mat,ir,allow_unqualified=False):
 kind=(mat.get('kind') or '').lower(); warnings=[]
 aliases={'artist_pbr_rmo':'standard_pbr_static_v1','edf6_static_opaque':'legacy_static_noao_v1','legacy_surface':'legacy_static_noao_v1'}
 kind=aliases.get(kind,kind)
 albedo=mat.get('albedo'); normal=mat.get('normal')
 if kind=='standard_pbr_static_v1':
  packed=mat.get('packed')
  if mat.get('packed_channels') != {'R':'roughness','G':'metallic','B':'ao'}:
   raise ValueError(f"asset {asset_id}: Standard PBR requires canonical packed channels R=roughness/G=metallic/B=ao")
  if not all(isinstance(x,str) and x.lower().endswith('.dds') for x in (albedo,normal,packed)):
   raise ValueError(f"asset {asset_id}: Standard PBR needs DDS base color/normal/packed RMO")
  return {'profile':'edf6_brdf_map_common_rmo','textures':{'albedo':albedo,'normal':normal,'packed':packed}},warnings
 _PBR_3SLOT_PROFILES = {
  'pbr_alpha_cutout_v1': ('edf6_brdf_map_common_clip_rmo', 'PBR Alpha Cutout'),
  'pbr_emissive_v1': ('edf6_brdf_map_common_light_rmo', 'PBR Emissive'),
  'pbr_alpha_blend_v1': ('edf6_brdf_map_common_alpha_rmo', 'PBR Alpha Blend'),
  'glass_v1': ('edf6_map_object_glass', 'Glass'),
 }
 if kind in _PBR_3SLOT_PROFILES:
  prof, label = _PBR_3SLOT_PROFILES[kind]
  packed=mat.get('packed')
  if not all(isinstance(x,str) and x.lower().endswith('.dds') for x in (albedo,normal,packed)):
   raise ValueError(f"asset {asset_id}: {label} needs DDS albedo/normal/packed")
  return {'profile':prof,'textures':{'albedo':albedo,'normal':normal,'packed':packed}},warnings
 if kind=='legacy_static_noao_v1':
  mask=mat.get('mask')
  if not all(isinstance(x,str) and x.lower().endswith('.dds') for x in (albedo,normal,mask)):
   raise ValueError(f"asset {asset_id}: Legacy Static Material needs DDS albedo/normal/mask")
  return {'profile':'legacy_noao','textures':{'albedo':albedo,'normal':normal,'mask':mask}},warnings
 if kind=='terrain_pbr_3uv_v1':
  packed=mat.get('packed');occ=mat.get('occlusion');dirt=mat.get('dirt')
  if mat.get('packed_channels') != {'R':'roughness','G':'metallic','B':'ao'}:
   raise ValueError(f"asset {asset_id}: Terrain PBR (3 UV) requires canonical packed channels")
  if mat.get('uv_contract') != {'UV0':'base','UV1':'occlusion','UV2':'macro_dirt'}:
   raise ValueError(f"asset {asset_id}: Terrain PBR (3 UV) requires canonical UV contract")
  if ir.uv_set_count()!=3:
   raise ValueError(f"asset {asset_id}: Terrain PBR (3 UV) requires exactly 3 imported UV sets, got {ir.uv_set_count()}")
  uv_names=(ir.metadata or {}).get('uv_layer_names'); uv_indices=(ir.metadata or {}).get('uv_layer_indices')
  if uv_names is not None and list(uv_names)!=['UV0_BASE','UV1_OCCLUSION','UV2_MACRO']:
   raise ValueError(f"asset {asset_id}: Terrain PBR (3 UV) FBX UV layers must be ordered/named UV0_BASE, UV1_OCCLUSION, UV2_MACRO; got {uv_names!r}")
  if uv_indices is not None and list(uv_indices)!=[0,1,2]:
   raise ValueError(f"asset {asset_id}: Terrain PBR (3 UV) FBX LayerElementUV indices must be 0,1,2; got {uv_indices!r}")
  if not all(isinstance(x,str) and x.lower().endswith('.dds') for x in (occ,dirt,albedo,normal,packed)):
   raise ValueError(f"asset {asset_id}: Terrain PBR (3 UV) needs DDS occlusion/dirt/base color/normal/packed RMO")
  warnings.append('Terrain PBR (3 UV) uses the runtime-qualified Build_Basic_NC 3-UV profile')
  return {'profile':'edf6_brdf_map_build_basic_nc_3uv_candidate','textures':{'occlusion':occ,'dirt':dirt,'albedo':albedo,'normal':normal,'packed':packed}},warnings
 raise ValueError(f"asset {asset_id}: unsupported material kind {kind!r}")

def mat_config(asset,project,ir,allow_unqualified=False):
 mats_project=project.get('materials') or {}; names=ir.validate()['materials']; warnings=[]
 bindings=asset.get('material_bindings')
 mr=asset.get('material_ref')
 if bindings is not None and mr is not None:
  raise ValueError(f"asset {asset['id']}: use either material_ref or material_bindings, not both")
 mats={}
 if bindings is not None:
  if not isinstance(bindings,dict) or not bindings:
   raise ValueError(f"asset {asset['id']}: material_bindings must be a non-empty object")
  cf={str(k).casefold():(k,v) for k,v in bindings.items()}
  for source_name in names:
   row=bindings.get(source_name)
   if row is None:
    hit=cf.get(source_name.casefold()); row=hit[1] if hit else None
   if row is None:
    raise ValueError(f"asset {asset['id']}: no project material binding for imported source material {source_name!r}")
   mat=mats_project.get(row)
   if not isinstance(mat,dict):raise ValueError(f"asset {asset['id']}: material binding {source_name!r} -> unknown material {row!r}")
   spec,w=_public_material_spec(asset['id'],mat,ir,allow_unqualified);mats[source_name]=spec
   warnings.extend(f"material {source_name}: {x}" for x in w)
 elif mr:
  mat=mats_project.get(mr)
  if not isinstance(mat,dict): raise ValueError(f"asset {asset['id']}: unknown material {mr!r}")
  spec,w=_public_material_spec(asset['id'],mat,ir,allow_unqualified); warnings.extend(w)
  mats={n:deepcopy(spec) for n in names}
 else:
  return {'uv':asset.get('uv') or {'mode':'auto'}},[]
 return {'materials':mats,'uv':asset.get('uv') or {'mode':'auto'}},warnings

def build_assets(project_path:Path,outdir:Path,source_root:Path|None,allow_unqualified=False):
 p=json.loads(project_path.read_text(encoding='utf-8')); plan=core.make_plan(p,project_path,False)
 if plan['status']!='PASS': raise ValueError(json.dumps(plan,ensure_ascii=False))
 outdir.mkdir(parents=True,exist_ok=True); reports=[]; warnings=list(plan.get('warnings',[]))
 inst_by={a['id']:[] for a in p['assets']}
 for inst in p['instances']: inst_by[inst['asset_ref']].append(inst)
 resolved={x['asset_id']:x['resolved_backend'] for x in plan['assets']}
 for asset in p['assets']:
  aid=asset['id']; backend=resolved[aid]
  if backend!='static_mdb_v1':
   reports.append({'asset_id':aid,'backend':backend,'status':'SKIPPED_BY_STATIC_ADAPTER'});continue
  src=asset['source']
  if src.get('mode')!='mesh_file': reports.append({'asset_id':aid,'backend':backend,'status':'LEGACY_COMPILED_NO_REBUILD'});continue
  base=(source_root if source_root else project_path.parent); path=(base/src['path']).resolve()
  if not path.is_file(): raise FileNotFoundError(path)
  ir0=load_ir(path,asset.get('source_material_name','EditorMaterial'),preserve_materials=bool(asset.get('material_bindings')))
  cfg0,w=mat_config(asset,p,ir0,allow_unqualified); warnings.extend(f'asset {aid}: {x}' for x in w)
  scales=[]
  for inst in inst_by[aid]:
   s=tuple(float(x) for x in inst.get('scale',[1,1,1]))
   if s not in scales: scales.append(s)
  anchor=asset.get('bake_anchor', 'top_center_aabb' if asset['kind']=='terrain' else 'origin')
  for s in scales:
   ir=bake_scale(ir0,s,anchor)
   suff='' if len(scales)==1 else repr(s)
   stem=safe_stem(aid,asset.get('edf_stem'),suff)
   target=outdir/(stem+'.mdb')
   rep=compile_static_ir(ir,stem,target,cfg0,'none',indexed=True)
   raw=target.read_bytes(); cmpl=compress_literal(raw); (outdir/(stem+'.mdb.cmpl')).write_bytes(cmpl)
   if decompress(cmpl)!=raw: raise AssertionError('literal CMPL roundtrip')
   reports.append({'asset_id':aid,'backend':backend,'status':'PASS','source':str(path),'scale':list(s),'bake_anchor':anchor,'stem':stem,'mdb_bytes':len(raw),'mdb_sha256':sha(raw),'cmpl_bytes':len(cmpl),'cmpl_sha256':sha(cmpl),'compiler':rep})
 report={'schema':'EDF6_MAP_EDITOR_STATIC_MDB_ADAPTER_V0_1_BUILD','status':'PASS','project':p['project']['id'],'assets':reports,'warnings':sorted(set(warnings))}
 (outdir/'ASSET_BUILD_REPORT.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
 return report

def main():
 ap=argparse.ArgumentParser();ap.add_argument('project');ap.add_argument('output');ap.add_argument('--source-root');ap.add_argument('--allow-unqualified-material-mapping',action='store_true',help='developer-only: allow offline/native-ABI material candidates that are not EDF6 runtime-qualified');ns=ap.parse_args()
 try:
  r=build_assets(Path(ns.project),Path(ns.output),Path(ns.source_root) if ns.source_root else None,ns.allow_unqualified_material_mapping);print(json.dumps(r,indent=2,ensure_ascii=False));return 0
 except Exception as e:
  print(json.dumps({'status':'FAIL','error':str(e)},ensure_ascii=False));return 2
if __name__=='__main__':raise SystemExit(main())
