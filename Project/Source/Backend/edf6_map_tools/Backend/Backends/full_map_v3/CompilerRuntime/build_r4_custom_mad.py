#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, hashlib, struct, sys, time
from pathlib import Path
_HERE=Path(__file__).resolve().parent
_COMMON=_HERE.parent/'navmesh'
# Insert helper path first so MAD-local modules remain authoritative.
for _p in (_COMMON,_HERE):
    if _p.exists(): sys.path.insert(0,str(_p))

from source_mad_reader import e5_bodies
from source_collision import list_child_items
from source_mesh import (_as_list, SourceMesh, extract_mopp_child, extract_static_compound_instances,
                         static_compound_instance_refs, decode_static_instance_mesh, extract_storage_extended_mesh, TrackedTagReader)
from compact_list_serializer import serialize_compact_list_shape
from mesh_compound_serializer import serialize_source_mesh, serialize_mesh_compound, serialize_mesh_compound_streaming
from shape_metadata import body_identity
from material_palette import palette_spec_from_storage,palette_spec_from_named,serialize_material_palette
from scene_serializer import (allocate_scene_scaffold,bind_material_palettes,finalize_scene,
                              build_system_material,serializer_type_overrides)
from havok2020_serializer import Ser,build_payload2,build_marc
from edf6_type_writer import build_type_section
from compressed_mesh import (COMPRESSED_MESH_POLICY_VERSION, FLAT_CONVEX_POLICY,
                             TRIANGLE_INTERIOR_POLICY)

DEFAULT_SOURCE=None
DEFAULT_SCHEMA=_HERE/'EDF6_HAVOK_2020_COLLISION_SCHEMA.json'


def mopp_child_item(r, item:int)->int:
    o=r.dataStart+r.items[item].offset
    return struct.unpack_from('<I',r.d,o+20)[0]


def mopp_child_decoded(d:dict):
    c=(d.get('child') or {}) if isinstance(d,dict) else {}
    s=c.get('childShape') if isinstance(c,dict) else None
    if not isinstance(s,dict): s=d.get('childShape') if isinstance(d,dict) else None
    return s if isinstance(s,dict) else None


def storage_material_defs(shape:dict):
    ms=shape.get('meshstorage') or {}
    if isinstance(ms,list):
        if len(ms)!=1: raise ValueError(f'unresolved meshstorage count {len(ms)}')
        ms=ms[0]
    return _as_list(ms.get('materials')) if isinstance(ms,dict) else []


def named_material_spec(body_name:str, static_shape:dict):
    ins=_as_list(static_shape.get('instances'))
    if not ins: raise ValueError(f'{body_name}: empty static compound')
    specs=[]
    for x in ins:
        if not isinstance(x,dict): raise ValueError(f'{body_name}: malformed static instance')
        mopp=x.get('shape') or {}
        child=mopp_child_decoded(mopp)
        if not isinstance(child,dict): raise ValueError(f'{body_name}: static instance missing MOPP child')
        specs.append(palette_spec_from_named(body_name,_as_list(child.get('namedMaterials'))))
    first=specs[0]
    if any(s.configs!=first.configs for s in specs[1:]):
        raise ValueError(f'{body_name}: material palette varies between static-compound children')
    return first


def _readstr(r, idx:int)->str:
    if not idx: return ''
    it=r.items[idx]; q=r.dataStart+it.offset
    return r.d[q:q+it.count].split(b'\0')[0].decode('utf-8','replace')


def read_body_minimal(r, body_item:int):
    """Decode only source body fields needed by target body/library synthesis.

    Crucially this does not traverse collidable.shape, so large static-compound
    terrain is never materialized through hkpRigidBody decoding.
    """
    o=r.dataStart+r.items[body_item].offset
    by={t.name:t for t in r.types if t}
    material=r.readObject(by['hkpMaterial'],o+52)
    motion=r.readObject(by['hkpMaxSizeMotion'],o+96)
    return {
      'userData':struct.unpack_from('<Q',r.d,o)[0],
      'name':_readstr(r,struct.unpack_from('<I',r.d,o+36)[0]),
      'material':material,
      'motion':motion,
      'collidable':{'broadPhaseHandle':{
          'objectQualityType':struct.unpack_from('<b',r.d,o+21)[0],
          'collisionFilterInfo':struct.unpack_from('<I',r.d,o+24)[0],
      }},
    }


def named_material_spec_item(r, static_item:int, body_name:str):
    refs=static_compound_instance_refs(r,static_item)
    if not refs: raise ValueError(f'{body_name}: empty static compound')
    # Use a disposable reader so the main source reader never caches a terrain tile.
    from tagreader2015 import TagReader
    rr=TagReader(r.d); d=rr.readItemValue(refs[0].shape_item)
    child=mopp_child_decoded(d)
    if not isinstance(child,dict): raise ValueError(f'{body_name}: first static child missing MOPP child')
    return palette_spec_from_named(body_name,_as_list(child.get('namedMaterials')))


def static_mesh_factory(payload:bytes, refs, *, palette_size:int|None=None):
    def factory():
        # Reuse one canonical decoder and release only ITEM values touched by the
        # current tile.  This is a cache-lifetime optimization only: SourceMesh
        # has already copied vertices/indices/materials into immutable tuples.
        rr=TrackedTagReader(payload)
        for ref in refs:
            d=rr.readItemValue(ref.shape_item)
            mesh=extract_mopp_child(d,ref.transform)
            if palette_size is not None and mesh.triangle_materials:
                mx=max(mesh.triangle_materials)
                if mx>=palette_size:
                    raise ValueError(f'static mesh material tag {mx} exceeds palette size {palette_size}')
            yield mesh
            rr.release_touched()
    return factory


def precompute_palette_specs(r, ordered_rows):
    out={}
    for ordinal,(name,shape,body_item) in enumerate(ordered_rows):
        typ=r.items[shape].typ.name
        spec=None
        if typ=='hkpMoppBvTreeShape':
            d=r.readItemValue(shape); child=mopp_child_decoded(d)
            if isinstance(child,dict) and 'meshstorage' in child:
                spec=palette_spec_from_storage(name,storage_material_defs(child))
        elif typ=='hkpStaticCompoundShape':
            spec=named_material_spec_item(r,shape,name)
        elif typ=='hkpListShape':
            sc=[c for c in list_child_items(r,shape) if r.items[c].typ.name=='hkpStaticCompoundShape']
            if sc:
                specs=[named_material_spec_item(r,c,name) for c in sc]
                if any(x.configs!=specs[0].configs for x in specs[1:]):
                    raise ValueError(f'{name}: nested static palettes differ')
                spec=specs[0]
        elif typ=='hkpStorageExtendedMeshShape':
            d=r.readItemValue(shape)
            spec=palette_spec_from_storage(name,storage_material_defs(d))
        if spec is not None: out[name]=spec
    return out


def material_table_from_bodies(body_dicts):
    records=[]; ids=[]
    for b in body_dicts:
        m=b.get('material') or {}
        rec=build_system_material(float(m.get('friction') or 0),float(m.get('restitution') or 0),int(m.get('responseType') or 0))
        try: mid=records.index(rec)
        except ValueError: mid=len(records);records.append(rec)
        ids.append(mid)
    return records,ids


def static_meshes(r, static_item:int, body_name:str, expected_spec, limit=None):
    d=r.readItemValue(static_item)
    spec=named_material_spec(body_name,d)
    if expected_spec is not None and spec.configs!=expected_spec.configs:
        raise ValueError(f'{body_name}: static palette changed between prepass/build')
    pairs=extract_static_compound_instances(d)
    meshes=[m for m,x in pairs]
    if limit is not None: meshes=meshes[:limit]
    if not meshes: raise ValueError(f'{body_name}: no static meshes after limit')
    max_tag=max((max(m.triangle_materials) for m in meshes if m.triangle_materials),default=0)
    if max_tag>=len(spec.configs): raise ValueError(f'{body_name}: triangle material {max_tag} exceeds palette size {len(spec.configs)}')
    return meshes


def serializer_from_schema(schema):
    rows={int(x['id']):x for x in schema['types']}
    types={x['name']:int(x['id']) for x in schema['types']}
    cache={}
    def physical_align(tid):
        tid=int(tid)
        if tid in cache:return cache[tid]
        row=rows[tid]
        # High bits encode requested alignment metadata; low 12 bits are the
        # physical alignment. Zero-local aliases inherit from their parent.
        raw=int(row.get('alignment') or 0); local=raw & 0xFFF
        if local:
            a=local
        else:
            pid=int(row.get('parent_id') or 0)
            a=physical_align(pid) if pid else 1
        cache[tid]=a;return a
    aligns={x['name']:physical_align(int(x['id'])) for x in schema['types']}
    # Zero-local-size free-list alias physically stores inherited 64-byte instances.
    aligns['hkFreeListArrayElement']=max(16,aligns.get('hkFreeListArrayElement',1))
    ov=serializer_type_overrides()
    return Ser(types,type_overrides=ov,type_alignments=aligns),types


def build(source:Path,schema_path:Path,out_path:Path,report_path:Path,terrain_limit=None):
    t0=time.time(); schema=json.loads(schema_path.read_text(encoding='utf-8'))
    type_branch=build_type_section(schema)
    r,rows=e5_bodies(source)
    ordered=sorted(rows,key=lambda x:x[0].casefold())
    if not ordered: raise ValueError('source MAD contains no rigid bodies')
    palettes=precompute_palette_specs(r,ordered)
    palette_names=[name for name,sh,bi in ordered if name in palettes]
    s,types=serializer_from_schema(schema)
    scaffold=allocate_scene_scaffold(s,palette_names)
    palette_builds=[]
    for name in palette_names:
        palette_builds.append(serialize_material_palette(s,palettes[name]))
    bind_material_palettes(s,scaffold,[x.palette_item for x in palette_builds])
    print(f'[scaffold] items={len(s.items)-1} palettes={len(palette_names)} data={len(s.data):,}',flush=True)

    shape_items=[];shape_f100s=[];body_dicts=[];routes=[]
    target_types={}
    terrain_children=0; direct_meshes=0; compact_bodies=0

    def progress(name):
        last=[0]
        def cb(i,n,data_size):
            if i==1 or i==n or i-last[0]>=16:
                last[0]=i; print(f'  [{name}] mesh {i}/{n} DATA={data_size/1024/1024:.2f} MiB',flush=True)
        return cb

    for ordinal,(name,shape,body_item) in enumerate(ordered):
        typ=r.items[shape].typ.name
        b=read_body_minimal(r,body_item);body_dicts.append(b)
        route=''; f100=None; target_item=None
        if typ=='hkpListShape':
            cs=list_child_items(r,shape); stat=[c for c in cs if r.items[c].typ.name=='hkpStaticCompoundShape']
            if stat:
                if len(stat)!=len(cs): raise ValueError(f'{name}: mixed static/primitive list unresolved')
                refs=[]
                for c in stat: refs.extend(static_compound_instance_refs(r,c))
                if terrain_limit is not None: refs=refs[:terrain_limit]
                spec=palettes.get(name); factory=static_mesh_factory(r.d,tuple(refs),palette_size=len(spec.configs) if spec else None)
                print(f'[body {ordinal:03d}] {name}: terrain compound meshes={len(refs)} (streaming)',flush=True)
                mb=serialize_mesh_compound_streaming(s,factory,len(refs),body_name=name,body_ordinal=ordinal,preserve_material_tags=True,progress=progress(name))
                target_item=mb.compound_item;f100=mb.parent_f100;route='list-static->mesh-compound';terrain_children+=len(refs)
            else:
                cb=serialize_compact_list_shape(s,r,shape,body_name=name,body_ordinal=ordinal)
                target_item=cb.compound.shape;f100=cb.parent_f100;route='list->compact-compound';compact_bodies+=1
        elif typ=='hkpMoppBvTreeShape':
            ci=mopp_child_item(r,shape);ct=r.items[ci].typ.name
            if ct=='hkpListShape':
                cb=serialize_compact_list_shape(s,r,ci,body_name=name,body_ordinal=ordinal)
                target_item=cb.compound.shape;f100=cb.parent_f100;route='mopp-list->compact-compound';compact_bodies+=1
            else:
                d=r.readItemValue(shape);mesh=extract_mopp_child(d);spec=palettes.get(name);preserve=spec is not None
                if preserve:
                    max_tag=max(mesh.triangle_materials,default=0)
                    if max_tag>=len(spec.configs): raise ValueError(f'{name}: material tag {max_tag} exceeds palette {len(spec.configs)}')
                mb=serialize_source_mesh(s,mesh,identity=body_identity(name,ordinal),preserve_material_tags=preserve)
                target_item=mb.shape_item;f100=mb.f100;route='mopp->compressed-mesh';direct_meshes+=1
        elif typ=='hkpStaticCompoundShape':
            refs=list(static_compound_instance_refs(r,shape))
            if terrain_limit is not None: refs=refs[:terrain_limit]
            spec=palettes.get(name); factory=static_mesh_factory(r.d,tuple(refs),palette_size=len(spec.configs) if spec else None)
            print(f'[body {ordinal:03d}] {name}: top static compound meshes={len(refs)} (streaming)',flush=True)
            mb=serialize_mesh_compound_streaming(s,factory,len(refs),body_name=name,body_ordinal=ordinal,preserve_material_tags=True,progress=progress(name))
            target_item=mb.compound_item;f100=mb.parent_f100;route='static->mesh-compound';terrain_children+=len(refs)
        elif typ=='hkpStorageExtendedMeshShape':
            d=r.readItemValue(shape); mesh=extract_storage_extended_mesh(d); spec=palettes.get(name); preserve=spec is not None
            if preserve:
                max_tag=max(mesh.triangle_materials,default=0)
                if max_tag>=len(spec.configs): raise ValueError(f'{name}: material tag {max_tag} exceeds palette {len(spec.configs)}')
            mb=serialize_source_mesh(s,mesh,identity=body_identity(name,ordinal),preserve_material_tags=preserve)
            target_item=mb.shape_item;f100=mb.f100;route='storage->compressed-mesh';direct_meshes+=1
        else:
            raise ValueError(f'{name}: unsupported top shape {typ}')
        shape_items.append(target_item);shape_f100s.append(f100)
        target_types[r.items[shape].typ.name]=target_types.get(r.items[shape].typ.name,0)+1
        routes.append({'ordinal':ordinal,'name':name,'source_type':typ,'route':route,'target_item':target_item,'volume':float(f100.volume)})
        if ordinal%20==0 or ordinal==len(ordered)-1:
            print(f'[body {ordinal:03d}/{len(ordered)-1:03d}] {name} route={route} DATA={len(s.data)/1024/1024:.2f} MiB items={len(s.items)-1}',flush=True)

    # R4 map-authoring proof: append one genuinely new local collision body from authored geometry.
    # No source MAD mutation and no target/native donor: the new body reuses only source-derived
    # material/filter/static-body semantics from the one-placement exit01 oracle.
    custom_name='sk_customplat001.polymsh'
    base_body=next((dict(x) for x in body_dicts if str(x.get('name') or '').rstrip('\0')=='sk_base508exit01.polymsh'),None)
    if base_body is None: raise ValueError('R4 custom body oracle missing')
    base_body['name']=custom_name
    hx,hy,hz=30.0,2.0,20.0
    verts=(( -hx,-hy,-hz),( hx,-hy,-hz),( hx,-hy,hz),( -hx,-hy,hz),
           ( -hx, hy,-hz),( hx, hy,-hz),( hx, hy,hz),( -hx, hy,hz))
    tris=((0,1,2),(0,2,3),        # bottom -Y
          (4,6,5),(4,7,6),        # top +Y
          (0,4,5),(0,5,1),        # -Z
          (3,2,6),(3,6,7),        # +Z
          (0,3,7),(0,7,4),        # -X
          (1,5,6),(1,6,2))        # +X
    mesh=SourceMesh(tuple(verts),tuple(tris),(0xFFFF,)*len(tris),0.0,'R4_AUTHORED_BOX')
    custom_ordinal=len(body_dicts)
    mb=serialize_source_mesh(s,mesh,identity=body_identity(custom_name,custom_ordinal),preserve_material_tags=False)
    body_dicts.append(base_body); shape_items.append(mb.shape_item); shape_f100s.append(mb.f100)
    routes.append({'ordinal':custom_ordinal,'name':custom_name,'source_type':'AUTHORED_BOX','route':'authored->compressed-mesh','target_item':mb.shape_item,'volume':float(mb.f100.volume)})
    direct_meshes+=1

    mats,mat_ids=material_table_from_bodies(body_dicts)
    scene=finalize_scene(s,scaffold,body_dicts,shape_items,shape_f100s,mats,mat_ids)
    payload=build_payload2(bytes(s.data),type_branch,s.items)
    mad=build_marc(payload)
    out_path.parent.mkdir(parents=True,exist_ok=True);out_path.write_bytes(mad)
    src_size=source.stat().st_size
    report={
      'source':str(source),'output':str(out_path),'source_size':src_size,'output_size':len(mad),'size_ratio':len(mad)/src_size,
      'sha256':hashlib.sha256(mad).hexdigest(),'payload_size':len(payload),'data_size':len(s.data),'type_size':len(type_branch),
      'item_count':len(s.items)-1,'body_count':len(body_dicts),'palette_count':len(palette_names),'palette_names':palette_names,
      'system_material_count':len(mats),'compact_body_count':compact_bodies,'direct_mesh_body_count':direct_meshes,'terrain_mesh_child_count':terrain_children,
      'terrain_limit':terrain_limit,'elapsed_seconds':time.time()-t0,'routes':routes,
      'provenance':'SOURCE_PLUS_AUTHORED_GEOMETRY_NO_TARGET_DONOR','runtime_status':'NOT_TESTED',
      'custom_body':{'name':'sk_customplat001.polymsh','ordinal':len(body_dicts)-1,'half_extents':[30.0,2.0,20.0],'local_pose':'origin_identity'},
      'compressed_mesh_policy_version':COMPRESSED_MESH_POLICY_VERSION,
      'flat_convex_policy':FLAT_CONVEX_POLICY,
      'triangle_is_interior_policy':TRIANGLE_INTERIOR_POLICY
    }
    report_path.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='routes'},indent=2,ensure_ascii=False),flush=True)
    return report

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--source',type=Path,default=DEFAULT_SOURCE);ap.add_argument('--schema',type=Path,default=DEFAULT_SCHEMA)
    ap.add_argument('--output',type=Path,required=True);ap.add_argument('--report',type=Path,required=True);ap.add_argument('--terrain-limit',type=int)
    a=ap.parse_args();build(a.source,a.schema,a.output,a.report,a.terrain_limit)
