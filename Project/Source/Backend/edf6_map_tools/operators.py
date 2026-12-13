from __future__ import annotations
import json
import tempfile
import subprocess
from pathlib import Path
import bpy
from bpy.types import Operator
from .validation import validate_scene
from . import project_model as pm
from .exporter import export_project,backend_validate,backend_build,backend_offline_terrain_candidate,backend_native_like_profile,backend_project_bundle,navmesh_preview_request,backend_navmesh_preview,write_mission_studio_workspace
from .smoke_fixture import write_smoke_textures,write_terrain_smoke_textures,make_solid_dxt1_dds
from .stress_fixture import terrain_specs,static_specs
from .debug_scene_fixture import starter_spec,full_mapper_spec,streaming_spec,golden_smoke_spec,validate_fixture_spec
from .mapper_workflow import validate_completed_workflow,write_mapper_workflow_report
from .native_prop_preview import load_native_prop_preview,validate_cache_integrity
from .native_asset_browser import load_or_build as load_or_build_native_asset_index,inspect_object as inspect_native_object,write_portable_census as write_native_asset_census,analyze_candidate as analyze_native_candidate,write_candidate_closure as write_native_candidate_closure,load_v2_cache_status
from .diagnostic_bundle import build_diagnostic_bundle
from .production_readiness import build_production_readiness,write_production_readiness
from .runtime_test_kit import build_runtime_test_kit
from .material_nodes import ensure_standard_pbr_nodes,ensure_terrain_pbr_nodes,sync_edf6_material_from_nodes
from .terrain_audit import audit_object,classify_200m_natural_terrain,collision_comparison,UV_EXPECTED
from .golden_native_v2 import resolve_golden_v2_profiles
from .map_studio_edit_handoff import write_edit_handoff
from .paint_profile_editor import (TOP_DOWN_EULER,default_state,load_sidecar,write_state,state_from_object_settings,remap_layer_order,GridState,PaintProfileState,LayerState,resized_grid,validate_interactive_grid_budget)



class EDF6_OT_setup_scene(Operator):
    bl_idname='edf6.setup_scene';bl_label='EDF6: Setup Map Scene';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        u=context.scene.unit_settings;u.system='METRIC';u.scale_length=1.0;u.length_unit='METERS'
        self.report({'INFO'},'EDF6 scene units set: Metric, 1 BU = 1 metre')
        return {'FINISHED'}

class EDF6_OT_mark_selected(Operator):
    bl_idname='edf6.mark_selected';bl_label='Mark Selected as EDF6 Asset';bl_options={'REGISTER','UNDO'}
    role:bpy.props.EnumProperty(items=[('TERRAIN','Terrain',''),('STATIC','Static',''),('COLLISION','Collision Helper','')],default='STATIC')
    def execute(self,context):
        for o in context.selected_objects:
            p=o.edf6_map;p.enabled=True;p.role=self.role
            base=''.join(c.lower() if c.isalnum() else '_' for c in o.name).strip('_') or 'asset'
            if self.role!='COLLISION':
                if p.asset_id=='asset':p.asset_id=base
                if p.instance_id=='instance':p.instance_id=base+'_01'
            else:p.enabled=False
            if self.role=='TERRAIN' and not (p.navmesh_group or '').strip():p.navmesh_group=base
        return {'FINISHED'}

def _remove_native_preview_children(root,preserve_mesh_key=''):
    for child in list(root.children):
        if child.get('edf6_native_preview'):
            mesh=child.data if getattr(child,'type',None)=='MESH' else None
            bpy.data.objects.remove(child,do_unlink=True)
            # Preview meshes are editor-only. Remove stale cache generations when the
            # last object releases them, but keep the mesh we are about to reattach.
            if mesh and mesh.users==0 and mesh.get('edf6_native_preview_mesh_key','')!=preserve_mesh_key:
                bpy.data.meshes.remove(mesh,do_unlink=True)

def _attach_native_preview(root,cache_dir,catalog_id):
    g=load_native_prop_preview(cache_dir,catalog_id)
    cache_key=str(g.get('cache_key',''))
    mesh_key=f'{cache_key}:{catalog_id}'
    mesh_name=('__EDF6_NATIVE_PREVIEW__'+catalog_id+'__'+cache_key[:16])[:63]
    _remove_native_preview_children(root,mesh_key)
    mesh=bpy.data.meshes.get(mesh_name)
    if mesh is None or mesh.get('edf6_native_preview_mesh_key','')!=mesh_key:
        # MDB is EDF Y-up. Blender authoring is Z-up; inverse of exporter C is (x,-z,y).
        verts=[(x,-z,y) for x,y,z in g['vertices']]
        mesh=bpy.data.meshes.new(mesh_name);mesh.from_pydata(verts,[],g['faces']);mesh.update()
        mesh['edf6_native_preview_mesh_key']=mesh_key
        mesh['edf6_native_preview_catalog_id']=catalog_id
        mesh['edf6_native_preview_cache_key']=cache_key
    child=bpy.data.objects.new(root.name+' Preview',mesh)
    # Link to one of the root's collections (scene collection fallback).
    col=root.users_collection[0] if root.users_collection else bpy.context.scene.collection;col.objects.link(child)
    child.parent=root;child.matrix_parent_inverse=root.matrix_world.inverted();child.matrix_world=root.matrix_world
    child.edf6_map.enabled=False;child['edf6_native_preview']=True;child['edf6_native_preview_catalog_id']=catalog_id;child['edf6_native_preview_source_mdb']=g['source_mdb'];child['edf6_native_preview_mesh_key']=mesh_key
    root['edf6_native_proxy']='cache_geometry_preview__runtime_identity_remains_catalog_id'
    root['edf6_native_preview_source_mdb']=g['source_mdb']
    root['edf6_native_preview_triangles']=g['triangle_count']
    return child,g


class EDF6_OT_refresh_native_asset_index(Operator):
    bl_idname='edf6.refresh_native_asset_index';bl_label='Build / Refresh Native Asset Index';bl_options={'REGISTER'}
    force_index:bpy.props.BoolProperty(name='Force Reindex',default=False)
    def execute(self,context):
        st=context.scene.edf6_map
        try:
            root=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve()
            rep,path,reused=load_or_build_native_asset_index(root,force=self.force_index)
            st.native_asset_browser_items.clear()
            for x in rep.get('browser_items',[]):
                item=st.native_asset_browser_items.add();item.item_id=str(x.get('id',''));item.display_name=str(x.get('display_name',''));item.virtual_path=str(x.get('virtual_path',''));item.resource_kind=str(x.get('resource_kind',''));item.qualification_status=str(x.get('status',''));item.catalog_id=str(x.get('catalog_id',''));item.placeable=bool(x.get('placeable',False));item.structural_profile=str(x.get('structural_profile',''));item.placement_count=int(x.get('placement_count',0) or 0);item.map_families=', '.join(str(v) for v in (x.get('map_families') or []))
                src=x.get('sources') or []
                item.source_label=', '.join(str(y.get('archive','')) for y in src) if src else str(x.get('source_family',''))
                item.search_blob=' '.join((item.display_name,item.virtual_path,item.source_label,item.resource_kind,item.qualification_status,item.catalog_id,item.structural_profile,item.map_families)).casefold()
            st.native_asset_browser_index=min(st.native_asset_browser_index,max(0,len(st.native_asset_browser_items)-1))
            context.scene['edf6_native_asset_index_path']=str(path);context.scene['edf6_native_asset_index_summary']=json.dumps(rep.get('summary',{}),ensure_ascii=False,sort_keys=True);context.scene['edf6_native_asset_index_cache_reused']=bool(reused)
            self.report({'INFO'},f"Native Asset Browser: {len(st.native_asset_browser_items)} items; {rep.get('summary',{}).get('map_model_families',0)} map model families / {rep.get('summary',{}).get('map_self_contained_candidates',0)} strong candidates; {rep.get('summary',{}).get('object_sgo_resources',0)} object SGO; cache {'reused' if reused else 'rebuilt'}")
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_export_native_asset_census(Operator):
    bl_idname='edf6.export_native_asset_census';bl_label='Export Portable Native Asset Census';bl_options={'REGISTER'}
    def execute(self,context):
        st=context.scene.edf6_map
        try:
            root=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve();rep,_,_=load_or_build_native_asset_index(root,force=False)
            base=Path(bpy.path.abspath(st.project_dir)).expanduser().resolve() if st.project_dir else Path(tempfile.gettempdir())/'EDF6_MapTools_NativeAssetCensus'
            out=write_native_asset_census(rep,base/'Diagnostics'/'EDF6_NATIVE_ASSET_CENSUS.json');context.scene['edf6_native_asset_census_path']=str(out)
            self.report({'INFO'},f'Portable Native Asset Census written: {out}')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_add_selected_native_asset(Operator):
    bl_idname='edf6.add_selected_native_asset';bl_label='Add Selected Qualified Native Prop';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        st=context.scene.edf6_map;i=st.native_asset_browser_index
        if not (0<=i<len(st.native_asset_browser_items)):
            self.report({'ERROR'},'Select a Native Asset Browser row first');return {'CANCELLED'}
        item=st.native_asset_browser_items[i]
        if not item.placeable or not item.catalog_id:
            self.report({'ERROR'},'Selected installation resource is discovered but not runtime-qualified as a Map Tools native prop');return {'CANCELLED'}
        return bpy.ops.edf6.add_native_prop(catalog_id=item.catalog_id)

class EDF6_OT_inspect_selected_native_asset(Operator):
    bl_idname='edf6.inspect_selected_native_asset';bl_label='Inspect Selected Native Resource';bl_options={'REGISTER'}
    def execute(self,context):
        st=context.scene.edf6_map;i=st.native_asset_browser_index
        if not (0<=i<len(st.native_asset_browser_items)):
            self.report({'ERROR'},'Select a Native Asset Browser row first');return {'CANCELLED'}
        item=st.native_asset_browser_items[i]
        if item.resource_kind!='object_sgo' or not item.virtual_path:
            self.report({'INFO'},'Qualified catalog props use retained runtime authority; object-resource inspection applies to indexed object/*.sgo rows');return {'FINISHED'}
        try:
            root=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve();rep,path,_=load_or_build_native_asset_index(root,force=False);info=inspect_native_object(root,rep,item.virtual_path);context.scene['edf6_native_asset_inspection']=json.dumps(info,ensure_ascii=False,sort_keys=True)
            self.report({'INFO'},f"Read-only inspect: {item.virtual_path} / {info['bytes']} bytes / SGO magic={info['sgo_magic']}; still unqualified for map placement")
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_analyze_selected_native_candidate(Operator):
    bl_idname='edf6.analyze_selected_native_candidate';bl_label='Analyze Candidate Closure';bl_options={'REGISTER'}
    def execute(self,context):
        st=context.scene.edf6_map;i=st.native_asset_browser_index
        if not (0<=i<len(st.native_asset_browser_items)):
            self.report({'ERROR'},'Select a Native Asset Browser row first');return {'CANCELLED'}
        item=st.native_asset_browser_items[i]
        if item.qualification_status not in {'MAP_PLACED_SELF_CONTAINED_CANDIDATE','QUALIFIED_RUNTIME'}:
            self.report({'ERROR'},'Deep closure analysis is bounded to Strong Candidates and retained Qualified controls');return {'CANCELLED'}
        key=item.catalog_id or item.item_id or item.display_name
        try:
            root=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve();rep,_,_=load_or_build_native_asset_index(root,force=False)
            report=analyze_native_candidate(root,rep,key)
            base=Path(bpy.path.abspath(st.project_dir)).expanduser().resolve() if st.project_dir else Path(tempfile.gettempdir())/'EDF6_MapTools_NativeAssetCensus'
            safe=''.join(c if c.isalnum() or c in ('_','-') else '_' for c in (item.catalog_id or item.display_name or 'candidate'))
            out=write_native_candidate_closure(report,base/'Diagnostics'/f'EDF6_NATIVE_PROP_CANDIDATE_CLOSURE_{safe}.json')
            item.closure_status=str(report.get('status',''));item.closure_complete=bool(report.get('complete',False));item.closure_report_path=str(out)
            context.scene['edf6_native_candidate_closure_path']=str(out);context.scene['edf6_native_candidate_closure_status']=str(report.get('status',''));context.scene['edf6_native_candidate_closure_model']=str(report.get('model',''))
            if item.placeable:
                msg=f"Closure diagnostic: {report.get('status')} across {report.get('complete_map_count',0)}/{report.get('source_map_count',0)} native map(s); runtime qualification already comes from retained authority"
            else:
                msg=f"Candidate closure: {report.get('status')} across {report.get('complete_map_count',0)}/{report.get('source_map_count',0)} native map(s); Add remains locked pending runtime qualification"
            self.report({'INFO'},msg)
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_refresh_native_prop_previews(Operator):
    bl_idname='edf6.refresh_native_prop_previews';bl_label='Refresh Native Prop Geometry Previews';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        st=context.scene.edf6_map
        try:
            cache=Path(bpy.path.abspath(st.native_cache_dir)).expanduser().resolve()
            validate_cache_integrity(cache)
            roots=[o for o in context.scene.objects if getattr(o,'edf6_map',None) and o.edf6_map.enabled and o.edf6_map.role=='NATIVE_PROP']
            done=0
            for o in roots:
                _attach_native_preview(o,cache,o.edf6_map.native_catalog_id);done+=1
            self.report({'INFO'},f'Refreshed {done} Native Prop geometry preview(s); runtime export identity unchanged')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_add_native_prop(Operator):
    bl_idname='edf6.add_native_prop';bl_label='Add Native EDF6 Prop';bl_options={'REGISTER','UNDO'}
    catalog_id:bpy.props.StringProperty(default='wooden_box_large')
    def execute(self,context):
        cid=(self.catalog_id or '').strip()
        if cid not in pm.NATIVE_PROP_CATALOG:
            self.report({'ERROR'},f'Unsupported native prop catalog ID: {cid!r}')
            return {'CANCELLED'}
        display=pm.NATIVE_PROP_CATALOG[cid]['display_name']
        base='native_'+cid
        used={getattr(getattr(o,'edf6_map',None),'instance_id','').casefold() for o in context.scene.objects}
        n=1
        while f'{base}_{n:02d}'.casefold() in used:n+=1
        bpy.ops.object.empty_add(type='CUBE',location=context.scene.cursor.location)
        o=context.object;o.name=f'EDF6 Native - {display} {n:02d}';o.empty_display_size=1.0;o.show_name=True
        p=o.edf6_map;p.enabled=True;p.role='NATIVE_PROP';p.native_catalog_id=cid;p.asset_id=pm.native_prop_asset_id(cid);p.instance_id=f'{base}_{n:02d}'
        o['edf6_native_proxy']='marker_only__game_native_geometry_is_built_from_local_cache'
        cache_raw=context.scene.edf6_map.native_cache_dir
        if cache_raw:
            try:
                cache=Path(bpy.path.abspath(cache_raw)).expanduser().resolve();_attach_native_preview(o,cache,cid)
                self.report({'INFO'},f'Added {display} with cache-backed MDB geometry preview at 3D Cursor')
                return {'FINISHED'}
            except Exception as e:self.report({'WARNING'},f'Added runtime placement marker; preview unavailable: {e}')
        else:self.report({'INFO'},f'Added {display} placement marker at 3D Cursor; set Native Prop Cache for real geometry preview')
        return {'FINISHED'}


class EDF6_OT_add_native_prop_v2(Operator):
    bl_idname='edf6.add_native_prop_v2';bl_label='Add Native-Reuse V2 Prop';bl_options={'REGISTER','UNDO'}
    profile_key:bpy.props.StringProperty(default='eu_signal')
    def execute(self,context):
        key=(self.profile_key or '').strip();meta=pm.NATIVE_PROP_V2_PROFILES.get(key)
        if meta is None:
            self.report({'ERROR'},f'Unsupported Native-Reuse V2 profile: {key!r}');return {'CANCELLED'}
        base='native_v2_'+key;used={getattr(getattr(o,'edf6_map',None),'instance_id','').casefold() for o in context.scene.objects};n=1
        while f'{base}_{n:02d}'.casefold() in used:n+=1
        bpy.ops.object.empty_add(type='CUBE',location=context.scene.cursor.location)
        o=context.object;o.name=f"EDF6 Native V2 - {meta['display_name']} {n:02d}";o.empty_display_size=1.0;o.show_name=True
        ps=o.edf6_map;ps.enabled=True;ps.role='NATIVE_PROP';ps.native_v2_profile_key=key;ps.asset_id=pm.native_prop_v2_asset_id(key);ps.instance_id=f'{base}_{n:02d}'
        o['edf6_native_proxy']='native_reuse_v2_runtime_placement__marker_only';o['edf6_native_v2_profile_id']=meta['profile_id'];o['edf6_native_v2_model']=meta['model']
        self.report({'INFO'},f"Added runtime-qualified V2 placement: {meta['display_name']} ({meta['model']})")
        return {'FINISHED'}


def _stress_mesh_object(name,spec,material,role,group=None):
    old=bpy.data.objects.get(name)
    if old is not None:bpy.data.objects.remove(old,do_unlink=True)
    mesh=bpy.data.meshes.new(name+' Mesh');mesh.from_pydata(spec['vertices'],[],spec['faces']);mesh.update()
    if len(mesh.uv_layers)==0:mesh.uv_layers.new(name='UVMap')
    obj=bpy.data.objects.new(name,mesh);bpy.context.scene.collection.objects.link(obj)
    mesh.materials.append(material)
    p=obj.edf6_map;p.enabled=True;p.role=role;p.asset_id=spec['asset_id'];p.instance_id=spec['asset_id']+'_01';p.backend='STATIC';p.uv_mode='WORLD_BOX';p.meters_per_tile=4.0;p.collision_mode='SELF';p.edf_material=material
    if role=='TERRAIN':p.navmesh_group=group or spec['asset_id'];p.terrain_profile='GENERIC'
    return obj

class EDF6_OT_create_navmesh_stress_fixture(Operator):
    bl_idname='edf6.create_navmesh_stress_fixture';bl_label='Create Two Islands + Dojo Stress Fixture';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            u=context.scene.unit_settings;u.system='METRIC';u.scale_length=1.0;u.length_unit='METERS'
            base=Path(tempfile.gettempdir())/'EDF6_MapTools_TwoIslandsDojo';tex=write_smoke_textures(base/'Textures')
            mat=bpy.data.materials.get('EDF6_Stress_StandardPBR') or bpy.data.materials.new('EDF6_Stress_StandardPBR')
            mp=mat.edf6_map;mp.enabled=True;mp.material_id='stress_standard_pbr';mp.kind='ARTIST_RMO';mp.normal_convention='DIRECTX'
            mp.albedo_resource='stress-df.dds';mp.albedo_source=str(tex['albedo']);mp.normal_resource='stress-nm.dds';mp.normal_source=str(tex['normal']);mp.third_resource='stress-rmo.dds';mp.third_source=str(tex['packed'])
            ensure_standard_pbr_nodes(mat)
            created=[]
            for spec in terrain_specs():created.append(_stress_mesh_object('EDF6 Stress - '+spec['name'],spec,mat,'TERRAIN',spec['group']))
            for spec in static_specs():created.append(_stress_mesh_object('EDF6 Stress - '+spec['name'],spec,mat,'STATIC'))
            sp=context.scene.edf6_map;sp.project_id='edf6_two_islands_dojo';sp.display_name='EDF6 Map Tools Two Islands + Dojo Stress';sp.project_dir=str(base/'Project');sp.build_dir=str(base/'Build');sp.weather_mode='BUILTIN_DAYLIGHT';sp.navmesh_expected_components=1;sp.navmesh_require_group_connectivity=True
            for o in context.view_layer.objects:o.select_set(False)
            for o in created:o.select_set(True)
            if created:context.view_layer.objects.active=created[0]
            self.report({'INFO'},f'Created {len(created)} real Blender mesh objects. Run Analyze Navigation Preview, then Build EDF6 Map.')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}



def _replace_debug_collection(scene,name):
    old=bpy.data.collections.get(name)
    if old is not None:
        for o in list(old.objects):bpy.data.objects.remove(o,do_unlink=True)
        try:bpy.data.collections.remove(old)
        except Exception:pass
    col=bpy.data.collections.new(name);scene.collection.children.link(col);return col

def _debug_write_material_textures(folder:Path,prefix:str,base_rgb):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    specs={
        'albedo':(f'{prefix}-df.dds',base_rgb),
        'normal':(f'{prefix}-nm.dds',(128,128,255)),
        'packed':(f'{prefix}-rmo.dds',(196,0,255)),
    }
    out={}
    for k,(name,rgb) in specs.items():
        q=folder/name;q.write_bytes(make_solid_dxt1_dds(64,64,rgb));out[k]=q
    return out

def _debug_standard_material(name,material_id,folder,prefix,rgb):
    tex=_debug_write_material_textures(folder,prefix,rgb)
    mat=bpy.data.materials.get(name) or bpy.data.materials.new(name)
    p=mat.edf6_map;p.enabled=True;p.material_id=material_id;p.kind='ARTIST_RMO';p.normal_convention='DIRECTX'
    p.albedo_resource=tex['albedo'].name;p.albedo_source=str(tex['albedo'])
    p.normal_resource=tex['normal'].name;p.normal_source=str(tex['normal'])
    p.third_resource=tex['packed'].name;p.third_source=str(tex['packed'])
    nodes=ensure_standard_pbr_nodes(mat)
    for key,node in (('albedo',nodes['albedo']),('normal',nodes['normal']),('packed',nodes['rmo'])):
        try:node.image=bpy.data.images.load(str(tex[key]),check_existing=True)
        except Exception:pass
    return mat

def _debug_terrain_material(name,material_id,folder,prefix):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    specs={
        'albedo':(f'{prefix}-df.dds',(92,73,48)), 'normal':(f'{prefix}-nm.dds',(128,128,255)),
        'packed':(f'{prefix}-rmo.dds',(196,0,255)), 'occlusion':(f'{prefix}-occ.dds',(220,220,220)),
        'dirt':(f'{prefix}-dirt.dds',(66,54,40)),
    }
    tex={}
    for k,(fn,rgb) in specs.items():q=folder/fn;q.write_bytes(make_solid_dxt1_dds(64,64,rgb));tex[k]=q
    mat=bpy.data.materials.get(name) or bpy.data.materials.new(name)
    p=mat.edf6_map;p.enabled=True;p.material_id=material_id;p.kind='TERRAIN_PBR_3UV';p.normal_convention='DIRECTX'
    p.albedo_resource=tex['albedo'].name;p.albedo_source=str(tex['albedo']);p.normal_resource=tex['normal'].name;p.normal_source=str(tex['normal'])
    p.third_resource=tex['packed'].name;p.third_source=str(tex['packed']);p.occlusion_resource=tex['occlusion'].name;p.occlusion_source=str(tex['occlusion']);p.dirt_resource=tex['dirt'].name;p.dirt_source=str(tex['dirt'])
    try:ensure_terrain_pbr_nodes(mat)
    except Exception:pass
    return mat

def _debug_uv_layers(mesh,names):
    for name in names:
        layer=mesh.uv_layers.get(name) or mesh.uv_layers.new(name=name)
        for poly in mesh.polygons:
            for li in poly.loop_indices:
                co=mesh.vertices[mesh.loops[li].vertex_index].co
                scale=16.0 if name=='UV0_BASE' else (64.0 if name=='UV1_OCCLUSION' else 128.0)
                layer.data[li].uv=(float(co.x)/scale,float(co.y)/scale)

def _debug_mesh(col,name,spec,materials,role,group=None,instance_id=None):
    mesh=bpy.data.meshes.new(name+' Mesh');mesh.from_pydata(spec['vertices'],[],spec['faces']);mesh.update()
    uvnames=('UV0_BASE','UV1_OCCLUSION','UV2_MACRO') if role=='TERRAIN' else ('UVMap',)
    _debug_uv_layers(mesh,uvnames)
    for mat in materials:mesh.materials.append(mat)
    for i,mi in enumerate(spec.get('face_materials') or []):
        if i<len(mesh.polygons):mesh.polygons[i].material_index=int(mi)
    obj=bpy.data.objects.new(name,mesh);col.objects.link(obj)
    p=obj.edf6_map;p.enabled=True;p.role=role;p.asset_id=spec['asset_id'];p.instance_id=instance_id or spec['asset_id']+'_01';p.backend='STATIC';p.uv_mode='PRESERVE';p.collision_mode='SELF';p.edf_material=materials[0] if len(materials)==1 else None;p.terrain_profile='GENERIC'
    if role=='TERRAIN':p.navmesh_group=group or spec.get('group') or spec['asset_id']
    return obj

def _debug_native_marker(col,cid,instance_id,location,rotation_z=0.0):
    meta=pm.NATIVE_PROP_CATALOG[cid];o=bpy.data.objects.new('EDF6 Debug Native - '+meta['display_name'],None);col.objects.link(o);o.empty_display_type='CUBE';o.empty_display_size=1.0;o.show_name=True;o.location=location;o.rotation_euler[2]=float(rotation_z)
    p=o.edf6_map;p.enabled=True;p.role='NATIVE_PROP';p.native_catalog_id=cid;p.asset_id=pm.native_prop_asset_id(cid);p.instance_id=instance_id;o['edf6_native_proxy']='marker_only__game_native_geometry_is_built_from_local_cache';return o


def _debug_native_v2_marker(col,key,instance_id,location,rotation_z=0.0):
    meta=pm.NATIVE_PROP_V2_PROFILES[key];o=bpy.data.objects.new('EDF6 Debug Native V2 - '+meta['display_name'],None);col.objects.link(o);o.empty_display_type='CUBE';o.empty_display_size=1.0;o.location=location;o.rotation_euler[2]=rotation_z;o.show_name=True
    ps=o.edf6_map;ps.enabled=True;ps.role='NATIVE_PROP';ps.native_v2_profile_key=key;ps.asset_id=pm.native_prop_v2_asset_id(key);ps.instance_id=instance_id
    o['edf6_native_proxy']='native_reuse_v2_runtime_placement__marker_only';o['edf6_native_v2_profile_id']=meta['profile_id'];o['edf6_native_v2_model']=meta['model'];return o

class EDF6_OT_create_mapper_starter_scene(Operator):
    bl_idname='edf6.create_mapper_starter_scene';bl_label='Create Mapper Starter Scene';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            spec=starter_spec();validate_fixture_spec(spec);scene=context.scene;u=scene.unit_settings;u.system='METRIC';u.scale_length=1.0;u.length_unit='METERS'
            col=_replace_debug_collection(scene,'EDF6 Mapper Starter');base=Path(tempfile.gettempdir())/'EDF6_MapTools_MapperStarter';mat=_debug_terrain_material('EDF6_Starter_TerrainPBR','starter_terrain_pbr',base/'Textures','starter-terrain')
            row=spec['terrain'][0];obj=_debug_mesh(col,'EDF6 Starter - Terrain',row,[mat],'TERRAIN',row['group'])
            st=scene.edf6_map;st.project_id='edf6_new_map';st.display_name='My EDF6 Map';st.map_family=spec['map_family'];st.project_dir=str(base/'Project');st.build_dir=str(base/'Build');st.weather_mode='BUILTIN_DAYLIGHT';st.navmesh_expected_components=1;st.navmesh_require_group_connectivity=True;st.navmesh_build_mode='SINGLE_TILE';st.runtime_move_limit_enabled=True
            for o in context.view_layer.objects:o.select_set(False)
            obj.select_set(True);context.view_layer.objects.active=obj;scene['edf6_debug_fixture']='MAPPER_STARTER'
            self.report({'INFO'},'Mapper Starter ready: valid 200x200 Terrain PBR 3-UV + navigation + move_limit defaults. Rename project/family and start authoring.')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_create_full_mapper_debug_fixture(Operator):
    bl_idname='edf6.create_full_mapper_debug_fixture';bl_label='Create Full Mapper Debug Scene';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            spec=full_mapper_spec();validate_fixture_spec(spec);scene=context.scene;u=scene.unit_settings;u.system='METRIC';u.scale_length=1.0;u.length_unit='METERS'
            col=_replace_debug_collection(scene,'EDF6 Mapper Debug - Full Workflow');base=Path(tempfile.gettempdir())/'EDF6_MapTools_FullMapperDebug';texdir=base/'Textures'
            terrain_mat=_debug_terrain_material('EDF6_Debug_TerrainPBR','debug_terrain_pbr',texdir,'debug-terrain')
            red=_debug_standard_material('EDF6_Debug_Red','debug_red',texdir,'debug-red',(150,48,35));blue=_debug_standard_material('EDF6_Debug_Blue','debug_blue',texdir,'debug-blue',(38,72,150))
            created=[]
            for row in spec['terrain']:created.append(_debug_mesh(col,'EDF6 Debug - '+row['name'],row,[terrain_mat],'TERRAIN',row['group']))
            for row in spec['static']:created.append(_debug_mesh(col,'EDF6 Debug - '+row['name'],row,[red],'STATIC'))
            mm=spec['multi_material'];created.append(_debug_mesh(col,'EDF6 Debug - '+mm['name'],mm,[red,blue],'STATIC'))
            shared=spec['shared'];mesh_obj=_debug_mesh(col,'EDF6 Debug - Shared Marker 01',shared,[blue],'STATIC',instance_id=shared['instances'][0]['id']);created.append(mesh_obj)
            loc=shared['instances'][0]['location'];mesh_obj.location=loc
            mesh_obj.edf6_map.place_instance=False  # prototype-only asset; scatter exercises ordinary static instances
            second=bpy.data.objects.new('EDF6 Debug - Shared Marker 02',mesh_obj.data);col.objects.link(second);second.location=shared['instances'][1]['location'];second.rotation_euler[2]=shared['instances'][1]['rotation_deg']*3.141592653589793/180.0
            sp=second.edf6_map;sp.enabled=True;sp.role='STATIC';sp.asset_id=shared['asset_id'];sp.instance_id=shared['instances'][1]['id'];sp.backend='STATIC';sp.uv_mode='PRESERVE';sp.collision_mode='SELF';sp.edf_material=blue;sp.terrain_profile='GENERIC';created.append(second)
            st=scene.edf6_map;st.project_id='edf6_mapper_debug_full';st.display_name='EDF6 Map Tools Full Mapper Debug';st.map_family=spec['map_family'];st.project_dir=str(base/'Project');st.build_dir=str(base/'Build');st.weather_mode='BUILTIN_DAYLIGHT';st.navmesh_expected_components=spec['expected_components'];st.navmesh_require_group_connectivity=True;st.navmesh_build_mode=spec['navmesh_mode'];st.runtime_move_limit_enabled=True
            st.static_scatter_sets.clear();st.static_scatter_enabled=True;sc=st.static_scatter_sets.add();sc.set_id='debug_debris';sc.asset_id=shared['asset_id'];sc.count=16;sc.seed=260;sc.navigation_groups='island_A,bridge,island_B,dojo';sc.min_distance_xz=3.0;sc.yaw_min=0.0;sc.yaw_max=360.0;sc.scale_min=0.65;sc.scale_max=1.25;sc.surface_offset_y=0.25
            cache=Path(bpy.path.abspath(st.native_cache_dir)).expanduser() if st.native_cache_dir else None;native_added=0
            if cache is not None and (cache/'NATIVE_PROP_CACHE.json').is_file():
                for cid,iid,loc,rz in [('wooden_box_large','debug_native_box_01',(4.0,9.0,1.0),0.0),('base_tent','debug_native_tent_01',(16.0,9.0,1.0),0.25),('forklift','debug_native_forklift_01',(29.0,9.0,1.0),-0.35)]:
                    root=_debug_native_marker(col,cid,iid,loc,rz);created.append(root);_attach_native_preview(root,cache,cid);native_added+=1
            for o in context.view_layer.objects:o.select_set(False)
            for o in created:o.select_set(True)
            if created:context.view_layer.objects.active=created[0]
            scene['edf6_debug_fixture']='FULL_MAPPER';scene['edf6_debug_native_props_added']=native_added
            msg=f'Full Mapper Debug ready: {len(created)} objects, terrain 3-UV + statics + multi-material + linked instances'
            if native_added:msg+=f' + {native_added} Native Props'
            else:msg+='; Native Props skipped because no valid local cache is configured'
            self.report({'INFO'},msg);return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_create_golden_smoke_fixture(Operator):
    bl_idname='edf6.create_golden_smoke_fixture';bl_label='Create Golden Native-like Smoke Scene';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            spec=golden_smoke_spec();validate_fixture_spec(spec);scene=context.scene;u=scene.unit_settings;u.system='METRIC';u.scale_length=1.0;u.length_unit='METERS'
            col=_replace_debug_collection(scene,'EDF6 Golden Native-like Smoke');base=Path(tempfile.gettempdir())/'EDF6_MapTools_GoldenSmoke';texdir=base/'Textures'
            terrain_mat=_debug_terrain_material('EDF6_Golden_TerrainPBR','gold_terrain_pbr',texdir,'gold-terrain')
            red=_debug_standard_material('EDF6_Golden_Red','gold_red',texdir,'gold-red',(150,48,35));blue=_debug_standard_material('EDF6_Golden_Blue','gold_blue',texdir,'gold-blue',(38,72,150))
            created=[]
            for row in spec['terrain']:created.append(_debug_mesh(col,'EDF6 Golden - '+row['name'],row,[terrain_mat],'TERRAIN',row['group']))
            for row in spec['static']:created.append(_debug_mesh(col,'EDF6 Golden - '+row['name'],row,[red],'STATIC'))
            mm=spec['multi_material'];created.append(_debug_mesh(col,'EDF6 Golden - '+mm['name'],mm,[red,blue],'STATIC'))
            shared=spec['shared'];proto=_debug_mesh(col,'EDF6 Golden - Shared Prototype',shared,[blue],'STATIC',instance_id=shared['instances'][0]['id']);created.append(proto)
            proto.location=shared['instances'][0]['location'];proto.edf6_map.place_instance=False
            second=bpy.data.objects.new('EDF6 Golden - Shared Instance',proto.data);col.objects.link(second);second.location=shared['instances'][1]['location'];second.rotation_euler[2]=shared['instances'][1]['rotation_deg']*3.141592653589793/180.0
            sp=second.edf6_map;sp.enabled=True;sp.role='STATIC';sp.asset_id=shared['asset_id'];sp.instance_id=shared['instances'][1]['id'];sp.backend='STATIC';sp.uv_mode='PRESERVE';sp.collision_mode='SELF';sp.edf_material=blue;sp.terrain_profile='GENERIC';created.append(second)
            st=scene.edf6_map;st.project_id='edf6_golden_native_like';st.display_name='EDF6 Map Tools Golden Native-like Smoke';st.map_family=spec['map_family'];st.project_dir=str(base/'Project');st.build_dir=str(base/'Build');st.weather_mode='BUILTIN_DAYLIGHT';st.navmesh_expected_components=1;st.navmesh_require_group_connectivity=True;st.navmesh_build_mode='MULTI_TILE';st.runtime_move_limit_enabled=True;st.native_like_profile_required=True;st.runtime_test_kit_enabled=True;st.project_bundle_enabled=True
            st.static_scatter_sets.clear();st.static_scatter_enabled=True;sc=st.static_scatter_sets.add();sc.set_id='golden_debris';sc.asset_id=shared['asset_id'];sc.count=int(spec['scatter_count']);sc.seed=261;sc.navigation_groups='stream_sw,stream_se,stream_nw,stream_ne';sc.min_distance_xz=12.0;sc.yaw_min=0.0;sc.yaw_max=360.0;sc.scale_min=0.7;sc.scale_max=1.2;sc.surface_offset_y=0.15
            cache_raw=bpy.path.abspath(st.native_cache_v2_dir or st.native_cache_dir) if (st.native_cache_v2_dir or st.native_cache_dir) else ''
            if not cache_raw:raise ValueError('Golden Native-like Smoke requires Native Prop Cache V2; run Prepare Golden Native-Reuse V2 Cache first')
            cache=Path(cache_raw).expanduser().resolve()
            if not (cache/'NATIVE_PROP_CACHE_V2.json').is_file():raise ValueError(f'Golden Native-like Smoke requires NATIVE_PROP_CACHE_V2.json: {cache}')
            cx,cq=load_v2_cache_status(cache);resolved_v2=resolve_golden_v2_profiles(cx,cq);native_added=0
            key_by_model={str(v.get('model','')).casefold():k for k,v in pm.NATIVE_PROP_V2_PROFILES.items()}
            resolved_rows=[]
            for row in resolved_v2:
                key=key_by_model.get(str(row['model']).casefold())
                if not key:raise ValueError(f"Golden V2 model has no current Map Tools profile key: {row['model']}")
                meta=pm.NATIVE_PROP_V2_PROFILES[key]
                if str(meta.get('profile_id'))!=str(row['profile_id']):raise ValueError(f"Golden V2 profile id mismatch for {row['model']}: current={meta.get('profile_id')} cache={row['profile_id']}")
                root=_debug_native_v2_marker(col,key,row['instance_id'],row['location'],row['rotation_z']);created.append(root);native_added+=1
                resolved_rows.append({'profile_key':key,'profile_id':row['profile_id'],'model':row['model'],'authority':(row.get('qualification') or {}).get('authority')})
            for o in context.view_layer.objects:o.select_set(False)
            for o in created:o.select_set(True)
            if created:context.view_layer.objects.active=created[0]
            scene['edf6_debug_fixture']='GOLDEN_NATIVE_LIKE_SMOKE';scene['edf6_require_golden_smoke_coverage']=True;scene['edf6_require_golden_native_v2']=True;scene['edf6_debug_native_props_added']=native_added;scene['edf6_golden_native_v2_profiles']=json.dumps(resolved_rows,ensure_ascii=False,sort_keys=True)
            msg='Golden Native-like Smoke ready: 400x400 multi-tile terrain + 3UV/Standard PBR + multi-material + shared static + scatter + 3 Native Props V2'
            self.report({'INFO'},msg);return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_create_streaming_debug_fixture(Operator):
    bl_idname='edf6.create_streaming_debug_fixture';bl_label='Create Multi-Tile Navigation Debug Scene';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            spec=streaming_spec();validate_fixture_spec(spec);scene=context.scene;u=scene.unit_settings;u.system='METRIC';u.scale_length=1.0;u.length_unit='METERS'
            col=_replace_debug_collection(scene,'EDF6 Mapper Debug - Multi-Tile Navigation');base=Path(tempfile.gettempdir())/'EDF6_MapTools_NavStreamingDebug';mat=_debug_terrain_material('EDF6_Debug_StreamTerrain','debug_stream_terrain',base/'Textures','debug-stream')
            created=[]
            for row in spec['terrain']:created.append(_debug_mesh(col,'EDF6 Debug - '+row['name'],row,[mat],'TERRAIN',row['group']))
            st=scene.edf6_map;st.project_id='edf6_navstream_debug';st.display_name='EDF6 Map Tools Multi-Tile Navigation Debug';st.map_family=spec['map_family'];st.project_dir=str(base/'Project');st.build_dir=str(base/'Build');st.weather_mode='BUILTIN_DAYLIGHT';st.navmesh_expected_components=1;st.navmesh_require_group_connectivity=True;st.navmesh_build_mode='MULTI_TILE';st.runtime_move_limit_enabled=True
            for o in context.view_layer.objects:o.select_set(False)
            for o in created:o.select_set(True)
            if created:context.view_layer.objects.active=created[0]
            scene['edf6_debug_fixture']='NAV_STREAMING';self.report({'INFO'},'Multi-Tile Navigation Debug ready: 400x400 m connected terrain split into four explicit Navigation Groups.');return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

def _json_stdout(cp,label):
    if cp.returncode!=0:
        raise RuntimeError(f'{label} failed: '+((cp.stderr or cp.stdout).strip()[-1200:] or f'exit {cp.returncode}'))
    try:
        x=json.loads(cp.stdout)
    except Exception as e:
        raise RuntimeError(f'{label} returned unreadable JSON: {e}') from e
    if not isinstance(x,dict):raise RuntimeError(f'{label} result root is not an object')
    return x

class EDF6_OT_add_scatter_set(Operator):
    bl_idname='edf6.add_scatter_set';bl_label='Add Static Scatter Set';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        st=context.scene.edf6_map;row=st.static_scatter_sets.add();n=len(st.static_scatter_sets);row.set_id=f'scatter_{n:02d}';row.seed=n
        obj=context.object
        if obj is not None and getattr(obj,'edf6_map',None) is not None and obj.edf6_map.enabled and obj.edf6_map.role=='STATIC':row.asset_id=obj.edf6_map.asset_id
        st.static_scatter_index=max(0,n-1);st.static_scatter_enabled=True
        return {'FINISHED'}

class EDF6_OT_remove_scatter_set(Operator):
    bl_idname='edf6.remove_scatter_set';bl_label='Remove Static Scatter Set';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        st=context.scene.edf6_map
        if st.static_scatter_sets:
            i=min(max(int(st.static_scatter_index),0),len(st.static_scatter_sets)-1);st.static_scatter_sets.remove(i);st.static_scatter_index=max(0,min(i,len(st.static_scatter_sets)-1))
        return {'FINISHED'}

def _native_like_profile_from_scene(scene,project_path):
    cp=backend_native_like_profile(project_path)
    report=_json_stdout(cp,'Native-like Production Profile')
    scene['edf6_last_native_like_profile']=json.dumps(report,ensure_ascii=False)
    return report

def _project_bundle_from_scene(scene,project_path):
    project_path=Path(project_path).resolve()
    pid=pm.clean_id(scene.edf6_map.project_id,'project id')
    dest=project_path.parent.parent/f'EDF6_MAP_PROJECT_BUNDLE_{pid}.zip'
    cp=backend_project_bundle(project_path,dest)
    report=_json_stdout(cp,'Portable Project Bundle')
    scene['edf6_last_project_bundle']=str(dest)
    scene['edf6_last_project_bundle_report']=json.dumps(report,ensure_ascii=False)
    return report

class EDF6_OT_validate_native_like_profile(Operator):
    bl_idname='edf6.validate_native_like_profile';bl_label='Validate Native-like Production Profile'
    def execute(self,context):
        try:
            path,_=export_project(context);report=_native_like_profile_from_scene(context.scene,path)
            if not str(report.get('status','')).startswith('PASS'):
                raise RuntimeError('; '.join((report.get('errors') or [])[:5]) or 'Native-like production profile failed')
            self.report({'INFO'},'Native-like Production Profile PASS')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_production_readiness(Operator):
    bl_idname='edf6.production_readiness';bl_label='Check Production Readiness'
    def execute(self,context):
        try:
            scene=context.scene;st=scene.edf6_map
            project_dir=Path(bpy.path.abspath(st.project_dir or '//EDF6_MapProject')).resolve();project_path=project_dir/'project.json'
            out=Path(bpy.path.abspath(st.build_dir or '//Build')).resolve();workspace_path=out/'EDF6_MAP_TOOLS_WORKSPACE.json'
            report=build_production_readiness(project_path,out,workspace_path,require_golden_coverage=bool(scene.get('edf6_require_golden_smoke_coverage',False)),require_golden_native_v2=bool(scene.get('edf6_require_golden_native_v2',False)))
            rp=write_production_readiness(out/'EDF6_MAP_TOOLS_PRODUCTION_READINESS.json',report);scene['edf6_last_production_readiness']=json.dumps(report,ensure_ascii=False);scene['edf6_last_production_readiness_path']=str(rp)
            if not str(report.get('status','')).startswith('PASS'):raise RuntimeError('; '.join((report.get('errors') or [])[:6]) or 'Production Readiness failed')
            self.report({'INFO'},f'Production Readiness PASS; golden coverage: {report["golden_smoke_coverage"]["status"]}')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_create_project_bundle(Operator):
    bl_idname='edf6.create_project_bundle';bl_label='Create Portable Project Bundle'
    def execute(self,context):
        try:
            path,_=export_project(context);report=_project_bundle_from_scene(context.scene,path)
            self.report({'INFO'},f'Portable Project Bundle PASS: {report["bundle"]["path"]}')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

def _runtime_test_kit_from_scene(scene,project_path,out):
    st=scene.edf6_map
    result=build_runtime_test_kit(
        project_path,out,
        carrier_pack=st.runtime_test_carrier_pack,
        carrier_family=st.runtime_test_carrier_family,
        carrier_profile=st.runtime_test_carrier_profile,
        addon_version='0.6.8')
    scene['edf6_last_runtime_test_kit']=result['runtime_test_kit']['path']
    scene['edf6_last_runtime_test_kit_report']=json.dumps(result,ensure_ascii=False)
    return result

class EDF6_OT_create_runtime_test_kit(Operator):
    bl_idname='edf6.create_runtime_test_kit';bl_label='Create Runtime Test Kit from Build'
    def execute(self,context):
        scene=context.scene;st=scene.edf6_map
        try:
            project_dir=Path(bpy.path.abspath(st.project_dir or '//EDF6_MapProject')).resolve()
            project_path=project_dir/'project.json'
            out=Path(bpy.path.abspath(st.build_dir or '//Build')).resolve()
            result=_runtime_test_kit_from_scene(scene,project_path,out)
            self.report({'INFO'},f'Runtime Test Kit PASS: {result["runtime_test_kit"]["path"]}')
            return {'FINISHED'}
        except Exception as e:
            self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_run_mapper_workflow(Operator):
    bl_idname='edf6.run_mapper_workflow';bl_label='Run Full Offline Mapper Workflow'
    def execute(self,context):
        scene=context.scene;steps=[]
        source_dirty_at_workflow_start=bool(getattr(bpy.data,'is_dirty',False))
        def step(name,status,detail=None):
            row={'name':name,'status':status}
            if detail is not None:row['detail']=detail
            steps.append(row)
        try:
            front=validate_scene(context);scene['edf6_last_validation']=json.dumps(front,ensure_ascii=False);step('frontend_validation',front['status'],{'errors':front['errors'],'warnings':front['warnings']})
            if front['status']!='PASS':raise RuntimeError('Frontend validation failed: '+('; '.join(front['errors'][:4]) or 'unknown error'))
            terrain=[o for o in scene.objects if getattr(o,'type',None)=='MESH' and o.edf6_map.enabled and o.edf6_map.role=='TERRAIN']
            nav_response=None
            if terrain:
                req=navmesh_preview_request(context);cp,nav_response=backend_navmesh_preview(req);scene['edf6_last_navmesh_request']=json.dumps(req,ensure_ascii=False);scene['edf6_last_navmesh_response']=json.dumps(nav_response,ensure_ascii=False) if nav_response else '';scene['edf6_last_backend_stdout']=cp.stdout[-16000:];scene['edf6_last_backend_stderr']=cp.stderr[-8000:]
                nstatus=(nav_response or {}).get('status','FAIL') if cp.returncode==0 else 'FAIL';step('navigation_preview',nstatus)
                if nstatus!='PASS':raise RuntimeError('Navigation Preview failed before build')
            else:step('navigation_preview','SKIPPED_NO_TERRAIN')
            path,project=export_project(context);step('project_export','PASS',{'path':str(path),'map_family':project['project']['map_family']})
            cp=backend_validate(path);scene['edf6_last_backend_stdout']=cp.stdout[-16000:];scene['edf6_last_backend_stderr']=cp.stderr[-8000:];step('backend_validation','PASS' if cp.returncode==0 else 'FAIL')
            if cp.returncode:raise RuntimeError('Backend project validation failed')
            production_profile=None
            if scene.edf6_map.native_like_profile_required:
                production_profile=_native_like_profile_from_scene(scene,path)
                pstatus=production_profile.get('status','FAIL');step('native_like_production_profile','PASS' if str(pstatus).startswith('PASS') else 'FAIL',{'status':pstatus,'errors':production_profile.get('errors',[])})
                if not str(pstatus).startswith('PASS'):raise RuntimeError('Native-like Production Profile failed: '+('; '.join((production_profile.get('errors') or [])[:5]) or 'unknown error'))
            else:step('native_like_production_profile','SKIPPED_BY_USER')
            out=Path(bpy.path.abspath(scene.edf6_map.build_dir or '//Build')).resolve();cp=backend_build(path,out);scene['edf6_last_backend_stdout']=cp.stdout[-16000:];scene['edf6_last_backend_stderr']=cp.stderr[-8000:];step('normal_build','PASS' if cp.returncode==0 else 'FAIL',{'output':str(out)})
            if cp.returncode:raise RuntimeError('Normal Build failed')
            workspace_path,_=write_mission_studio_workspace(context,path,out);scene['edf6_last_workspace_manifest']=str(workspace_path);step('workspace_v1','PASS',{'path':str(workspace_path)})
            handoff_path,handoff=write_edit_handoff(context,workspace_path,source_dirty=source_dirty_at_workflow_start);scene['edf6_last_map_studio_edit_handoff']=str(handoff_path);step('map_studio_edit_handoff_v1',handoff.get('status','PASS'),{'path':str(handoff_path),'launch_ready':bool((handoff.get('launch') or {}).get('ready',False))})
            report=validate_completed_workflow(path,out,workspace_path,frontend_validation=front,navmesh_preview=nav_response);step('cross_file_product_audit','PASS')
            report_path=write_mapper_workflow_report(out/'EDF6_MAPPER_WORKFLOW_REPORT.json',report,steps);scene['edf6_last_mapper_workflow']=json.dumps(report,ensure_ascii=False);scene['edf6_last_mapper_workflow_report']=str(report_path)
            if production_profile is not None:
                (out/'EDF6_NATIVE_LIKE_PRODUCTION_PROFILE.json').write_text(json.dumps(production_profile,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8')
            readiness=build_production_readiness(path,out,workspace_path,require_golden_coverage=bool(scene.get('edf6_require_golden_smoke_coverage',False)),require_golden_native_v2=bool(scene.get('edf6_require_golden_native_v2',False)))
            readiness_path=write_production_readiness(out/'EDF6_MAP_TOOLS_PRODUCTION_READINESS.json',readiness);scene['edf6_last_production_readiness']=json.dumps(readiness,ensure_ascii=False);scene['edf6_last_production_readiness_path']=str(readiness_path)
            step('production_readiness','PASS' if str(readiness.get('status','')).startswith('PASS') else 'FAIL',{'status':readiness.get('status'),'golden':readiness.get('golden_smoke_coverage',{}).get('status')})
            if not str(readiness.get('status','')).startswith('PASS'):raise RuntimeError('Production Readiness failed: '+('; '.join((readiness.get('errors') or [])[:5]) or 'unknown error'))
            kit=None
            if scene.edf6_map.runtime_test_kit_enabled:
                kit=_runtime_test_kit_from_scene(scene,path,out)
            project_bundle=None
            if scene.edf6_map.project_bundle_enabled:
                project_bundle=_project_bundle_from_scene(scene,path);step('portable_project_bundle','PASS',project_bundle.get('bundle'))
                (out/'EDF6_PROJECT_BUNDLE_REPORT.json').write_text(json.dumps(project_bundle,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8')
            bundle=build_diagnostic_bundle(path,out);scene['edf6_last_diagnostic_bundle']=bundle['path'];step('diagnostic_bundle','PASS',bundle)
            msg=f'Full Offline Mapper Workflow PASS; diagnostic bundle: {bundle["path"]}'
            if kit is not None:msg+=f'; runtime-test kit: {kit["runtime_test_kit"]["path"]}'
            if project_bundle is not None:msg+=f'; project bundle: {project_bundle["bundle"]["path"]}'
            self.report({'INFO'},msg);return {'FINISHED'}
        except Exception as e:
            step('workflow_terminal','FAIL',str(e));scene['edf6_last_mapper_workflow']=json.dumps({'schema':'EDF6_MAP_TOOLS_MAPPER_WORKFLOW_REPORT_V1','status':'FAIL','steps':steps,'error':str(e)},ensure_ascii=False)
            self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_create_smoke_fixture(Operator):
    bl_idname='edf6.create_smoke_fixture';bl_label='Create Standard PBR Test Fixture';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            u=context.scene.unit_settings;u.system='METRIC';u.scale_length=1.0;u.length_unit='METERS'
            base=Path(tempfile.gettempdir())/'EDF6_MapTools_Smoke';tex=write_smoke_textures(base/'Textures')
            old=bpy.data.objects.get('EDF6_SmokeCube')
            if old is not None:bpy.data.objects.remove(old,do_unlink=True)
            bpy.ops.mesh.primitive_cube_add(size=20.0,location=(0.0,0.0,0.0))
            o=context.object;o.name='EDF6_SmokeCube'
            if len(o.data.uv_layers)==0:o.data.uv_layers.new(name='UVMap')
            mat=bpy.data.materials.get('EDF6_Smoke_StandardPBR') or bpy.data.materials.new('EDF6_Smoke_StandardPBR')
            if len(o.data.materials):o.data.materials[0]=mat
            else:o.data.materials.append(mat)
            mp=mat.edf6_map;mp.enabled=True;mp.material_id='smoke_standard_pbr';mp.kind='ARTIST_RMO';mp.normal_convention='DIRECTX'
            mp.albedo_resource='smoke-df.dds';mp.albedo_source=str(tex['albedo'])
            mp.normal_resource='smoke-nm.dds';mp.normal_source=str(tex['normal'])
            mp.third_resource='smoke-rmo.dds';mp.third_source=str(tex['packed'])
            nodes=ensure_standard_pbr_nodes(mat)
            for key,node in (('albedo',nodes['albedo']),('normal',nodes['normal']),('packed',nodes['rmo'])):
                try:node.image=bpy.data.images.load(str(tex[key]),check_existing=True)
                except Exception:pass
            op=o.edf6_map;op.enabled=True;op.role='STATIC';op.asset_id='smoke_cube';op.instance_id='smoke_cube_01';op.edf_stem='ss_smokecube0001';op.backend='STATIC';op.bake_anchor='ORIGIN';op.uv_mode='PRESERVE';op.collision_mode='SELF';op.edf_material=mat
            sp=context.scene.edf6_map;sp.project_id='edf6_smoke_standard_pbr';sp.display_name='EDF6 Map Tools Standard PBR Smoke';sp.project_dir=str(base/'Project');sp.build_dir=str(base/'Build');sp.weather_mode='BUILTIN_DAYLIGHT'
            self.report({'INFO'},f'Standard PBR test fixture ready: {base}');return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_create_terrain_smoke_fixture(Operator):
    bl_idname='edf6.create_terrain_smoke_fixture';bl_label='Create Terrain PBR 3-UV Test Fixture';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            u=context.scene.unit_settings;u.system='METRIC';u.scale_length=1.0;u.length_unit='METERS'
            base=Path(tempfile.gettempdir())/'EDF6_MapTools_Terrain3UV_Smoke';tex=write_terrain_smoke_textures(base/'Textures')
            old=bpy.data.objects.get('EDF6_Terrain3UV_Test')
            if old is not None:bpy.data.objects.remove(old,do_unlink=True)
            bpy.ops.mesh.primitive_cube_add(size=200.0,location=(0.0,0.0,0.0))
            o=context.object;o.name='EDF6_Terrain3UV_Test'
            if len(o.data.uv_layers)==0:o.data.uv_layers.new(name='UV0_BASE')
            while len(o.data.uv_layers)<3:o.data.uv_layers.new(name=f'UV{len(o.data.uv_layers)}',do_init=True)
            for i,name in enumerate(UV_EXPECTED):o.data.uv_layers[i].name=name
            mat=bpy.data.materials.get('EDF6_TerrainPBR_Test') or bpy.data.materials.new('EDF6_TerrainPBR_Test')
            if len(o.data.materials):o.data.materials[0]=mat
            else:o.data.materials.append(mat)
            mp=mat.edf6_map;mp.enabled=True;mp.material_id='terrain_pbr_test';mp.kind='TERRAIN_PBR_3UV';mp.normal_convention='DIRECTX'
            mp.albedo_resource=tex['albedo'].name;mp.albedo_source=str(tex['albedo'])
            mp.normal_resource=tex['normal'].name;mp.normal_source=str(tex['normal'])
            mp.third_resource=tex['packed'].name;mp.third_source=str(tex['packed'])
            mp.occlusion_resource=tex['occlusion'].name;mp.occlusion_source=str(tex['occlusion'])
            mp.dirt_resource=tex['dirt'].name;mp.dirt_source=str(tex['dirt'])
            nodes=ensure_terrain_pbr_nodes(mat)
            for key,node_key in (('albedo','albedo'),('normal','normal'),('packed','rmo'),('occlusion','occlusion'),('dirt','dirt')):
                try:nodes[node_key].image=bpy.data.images.load(str(tex[key]),check_existing=True)
                except Exception:pass
            op=o.edf6_map;op.enabled=True;op.role='TERRAIN';op.asset_id='terrain_3uv_test';op.instance_id='terrain_3uv_test_01';op.edf_stem='ss_terrain3uv001';op.backend='STATIC';op.bake_anchor='ORIGIN';op.uv_mode='PRESERVE';op.collision_mode='SELF';op.edf_material=mat
            sp=context.scene.edf6_map;sp.project_id='edf6_terrain_3uv_smoke';sp.display_name='EDF6 Map Tools Terrain PBR 3-UV Smoke';sp.project_dir=str(base/'Project');sp.build_dir=str(base/'Build');sp.weather_mode='BUILTIN_DAYLIGHT'
            self.report({'INFO'},f'Terrain PBR (3 UV) test fixture ready: {base}');return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_setup_standard_pbr_nodes(Operator):
    bl_idname='edf6.setup_standard_pbr_nodes';bl_label='Setup Standard PBR Nodes';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        mat=context.material
        if mat is None:self.report({'ERROR'},'No active material');return {'CANCELLED'}
        ensure_standard_pbr_nodes(mat);mp=mat.edf6_map;mp.enabled=True;mp.kind='ARTIST_RMO'
        self.report({'INFO'},'Standard PBR authoring nodes ready; existing user links were not replaced.')
        return {'FINISHED'}

class EDF6_OT_setup_terrain_pbr_nodes(Operator):
    bl_idname='edf6.setup_terrain_pbr_nodes';bl_label='Setup Terrain PBR (3 UV) Nodes';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        mat=context.material
        if mat is None:self.report({'ERROR'},'No active material');return {'CANCELLED'}
        ensure_terrain_pbr_nodes(mat);mp=mat.edf6_map;mp.enabled=True;mp.kind='TERRAIN_PBR_3UV'
        self.report({'INFO'},'Terrain PBR (3 UV) authoring nodes ready. Current Build_Basic_NC path is runtime-qualified.')
        return {'FINISHED'}

class EDF6_OT_sync_material_nodes(Operator):
    bl_idname='edf6.sync_material_nodes';bl_label='Sync EDF6 Paths from Nodes';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        mat=context.material
        if mat is None:self.report({'ERROR'},'No active material');return {'CANCELLED'}
        paths=sync_edf6_material_from_nodes(mat)
        required=('albedo','normal','rmo','occlusion','dirt') if mat.edf6_map.kind=='TERRAIN_PBR_3UV' else ('albedo','normal','rmo')
        missing=[k for k in required if not paths.get(k)]
        nondds=[f'{k}: {paths[k]}' for k in required if paths.get(k) and Path(paths[k]).suffix.casefold()!='.dds']
        if missing:self.report({'WARNING'},'No image assigned/found for: '+', '.join(missing))
        if nondds:self.report({'WARNING'},'Backend currently requires DDS; conversion still needed for '+', '.join(nondds))
        self.report({'INFO'},'EDF6 material fields synchronized from named/recognized image nodes.')
        return {'FINISHED'}

class EDF6_OT_apply_terrain_uv_names(Operator):
    bl_idname='edf6.apply_terrain_uv_names';bl_label='Apply Terrain UV Names';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        o=context.object
        if o is None or o.type!='MESH':self.report({'ERROR'},'Select a mesh terrain object');return {'CANCELLED'}
        for i,u in enumerate(list(o.data.uv_layers)[:3]):u.name=UV_EXPECTED[i]
        if len(o.data.uv_layers)<3:self.report({'WARNING'},f'Renamed {len(o.data.uv_layers)} UV set(s); no fake UV sets were created.')
        else:self.report({'INFO'},'UV0/UV1/UV2 names set to EDF6 terrain authoring convention.')
        return {'FINISHED'}

class EDF6_OT_terrain_audit(Operator):
    bl_idname='edf6.terrain_audit';bl_label='EDF6: Audit Selected Terrain'
    def execute(self,context):
        o=context.object
        if o is None or o.type!='MESH':self.report({'ERROR'},'Select a terrain mesh');return {'CANCELLED'}
        try:r=audit_object(o,context.evaluated_depsgraph_get())
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        policy={'notes':[],'warnings':[]}
        if o.edf6_map.terrain_profile=='NATURAL_200M':policy=classify_200m_natural_terrain(r)
        r['policy']=policy;context.scene['edf6_last_terrain_audit']=json.dumps(r,ensure_ascii=False)
        for x in policy['warnings']:self.report({'WARNING'},x)
        self.report({'INFO'},f"Terrain audit: {r['triangles']:,} tris, {len(r['uv_layers'])} UV set(s), {r['boundary_edges']} boundary edges")
        return {'FINISHED'}

class EDF6_OT_collision_audit(Operator):
    bl_idname='edf6.collision_audit';bl_label='EDF6: Audit Visual + Collision'
    def execute(self,context):
        o=context.object
        if o is None or o.type!='MESH':self.report({'ERROR'},'Select an authored mesh');return {'CANCELLED'}
        p=o.edf6_map
        if p.collision_mode!='OBJECT' or p.collision_object is None:self.report({'ERROR'},'Selected object must use Dedicated Object collision');return {'CANCELLED'}
        try:
            dg=context.evaluated_depsgraph_get();vr=audit_object(o,dg);cr=audit_object(p.collision_object,dg);cmp=collision_comparison(vr,cr)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        r={'visual':vr,'collision':cr,'comparison':cmp};context.scene['edf6_last_collision_audit']=json.dumps(r,ensure_ascii=False)
        for x in cmp['warnings']:self.report({'WARNING'},x)
        self.report({'INFO'},f"Collision audit: visual {vr['triangles']:,} tris -> collision {cr['triangles']:,} tris; AABB delta {cmp['max_aabb_face_delta_m']:.3f} m")
        return {'FINISHED'}


def _object_edf_materials(o):
    if getattr(o,'type',None)!='MESH':return []
    slots=[m for m in o.data.materials]
    if len(slots)>1:return [m for m in slots if m is not None]
    mat=o.edf6_map.edf_material
    if mat is None and slots:mat=slots[0]
    return [mat] if mat is not None else []

def _terrain_pbr_objects(scene):
    return [o for o in scene.objects if getattr(o,'edf6_map',None) and o.edf6_map.enabled and o.edf6_map.role in {'TERRAIN','STATIC'} and any(m.edf6_map.kind=='TERRAIN_PBR_3UV' for m in _object_edf_materials(o))]

class EDF6_OT_offline_terrain_compile(Operator):
    bl_idname='edf6.offline_terrain_compile';bl_label='Run Terrain 3-UV Offline Compile Test'
    def execute(self,context):
        r=validate_scene(context)
        if r['status']!='PASS':
            for x in r['errors']:self.report({'ERROR'},x)
            return {'CANCELLED'}
        mats=_terrain_pbr_objects(context.scene)
        if not mats:self.report({'ERROR'},'No Terrain PBR (3 UV) material is active in the project');return {'CANCELLED'}
        try:
            path,_=export_project(context);out=Path(tempfile.gettempdir())/'EDF6_MapTools_Terrain3UV_OfflineCompile';cp=backend_offline_terrain_candidate(path,out)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        context.scene['edf6_last_backend_stdout']=cp.stdout[-16000:];context.scene['edf6_last_backend_stderr']=cp.stderr[-8000:]
        if cp.returncode:self.report({'ERROR'},'Terrain 3-UV offline compile failed; see EDF6 Status');return {'CANCELLED'}
        self.report({'INFO'},f'Terrain 3-UV OFFLINE compile PASS (not EDF6 runtime-qualified): {out}');return {'FINISHED'}


def _paint_apply_state(p,state):
    validate_interactive_grid_budget(state.grid.divide_xz[0],state.grid.divide_xz[1])
    p.fmep_paint_orientations.clear()
    for src in state.orientations:
        o=p.fmep_paint_orientations.add();o.orientation_id=src.id
        o.preset='TOP_DOWN' if all(abs(float(src.euler_deg[i])-TOP_DOWN_EULER[i])<1e-6 for i in range(3)) else 'CUSTOM'
        o.euler_deg=src.euler_deg;o.scale_xyz=src.scale_xyz;o.offset_uv=src.offset_uv
    p.fmep_paint_layers.clear()
    for src in state.layers:
        l=p.fmep_paint_layers.add();l.layer_id=src.id;l.color_orientation=src.color_orientation;l.detail_orientation=src.detail_orientation
        l.color_slice=src.color_slice;l.detail_slice=src.detail_slice;l.normal_slice=src.normal_slice;l.correction=src.correction
    p.fmep_paint_origin_x=state.grid.origin_xz[0];p.fmep_paint_origin_z=state.grid.origin_xz[1]
    p.fmep_paint_cell_x=state.grid.cell_size_xz[0];p.fmep_paint_cell_z=state.grid.cell_size_xz[1]
    p.fmep_paint_divide_x=state.grid.divide_xz[0];p.fmep_paint_divide_z=state.grid.divide_xz[1]
    p.fmep_paint_points.clear()
    for row in state.grid.points:
        for weights in row:
            q=p.fmep_paint_points.add();w=list(weights)+[0.0]*4;q.weights=tuple(w[:4])
    p.fmep_paint_orientation_index=min(max(0,p.fmep_paint_orientation_index),max(0,len(p.fmep_paint_orientations)-1))
    p.fmep_paint_layer_index=min(max(0,p.fmep_paint_layer_index),max(0,len(p.fmep_paint_layers)-1))
    p.fmep_paint_point_x=min(p.fmep_paint_point_x,p.fmep_paint_divide_x);p.fmep_paint_point_z=min(p.fmep_paint_point_z,p.fmep_paint_divide_z)


def _paint_target(context):
    o=context.object
    if o is None or getattr(o,'edf6_map',None) is None:raise ValueError('Select an EDF6 Field Terrain object')
    p=o.edf6_map
    if p.backend!='FMEP' or p.fmep_material_profile!='PLANAR_PAINT':raise ValueError('Selected object is not using Experimental Field Terrain > Planar Paint')
    return o,p


class EDF6_OT_paint_initialize(Operator):
    bl_idname='edf6.paint_initialize';bl_label='Create Field Terrain Paint Profile';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:o,p=_paint_target(context);_paint_apply_state(p,default_state());p.fmep_paint_authoring='EDITOR'
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        self.report({'INFO'},'Field Terrain Paint Profile initialized with one planar layer and a 1x1 grid.');return {'FINISHED'}


class EDF6_OT_paint_add_orientation(Operator):
    bl_idname='edf6.paint_add_orientation';bl_label='Add Projection Orientation';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:o,p=_paint_target(context)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        used={x.orientation_id.casefold() for x in p.fmep_paint_orientations};n=1
        while f'projection_{n}'.casefold() in used:n+=1
        q=p.fmep_paint_orientations.add();q.orientation_id=f'projection_{n}';q.preset='TOP_DOWN';q.euler_deg=TOP_DOWN_EULER;q.scale_xyz=(20,20,20);q.offset_uv=(0,0)
        p.fmep_paint_orientation_index=len(p.fmep_paint_orientations)-1;return {'FINISHED'}


class EDF6_OT_paint_remove_orientation(Operator):
    bl_idname='edf6.paint_remove_orientation';bl_label='Remove Projection Orientation';bl_options={'REGISTER','UNDO'}
    index:bpy.props.IntProperty(default=-1)
    def execute(self,context):
        try:o,p=_paint_target(context);i=self.index if self.index>=0 else p.fmep_paint_orientation_index
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        if not (0<=i<len(p.fmep_paint_orientations)):return {'CANCELLED'}
        name=p.fmep_paint_orientations[i].orientation_id
        if any(x.color_orientation.casefold()==name.casefold() or x.detail_orientation.casefold()==name.casefold() for x in p.fmep_paint_layers):
            self.report({'ERROR'},f'Projection {name!r} is referenced by a paint layer. Reassign the layer first.');return {'CANCELLED'}
        if len(p.fmep_paint_orientations)<=1:self.report({'ERROR'},'At least one projection orientation is required.');return {'CANCELLED'}
        p.fmep_paint_orientations.remove(i);p.fmep_paint_orientation_index=max(0,min(i,len(p.fmep_paint_orientations)-1));return {'FINISHED'}


class EDF6_OT_paint_add_layer(Operator):
    bl_idname='edf6.paint_add_layer';bl_label='Add Paint Layer';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:o,p=_paint_target(context)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        if not p.fmep_paint_orientations:_paint_apply_state(p,default_state())
        if len(p.fmep_paint_layers)>=4:self.report({'ERROR'},'Current offline-qualified planar editor supports at most 4 layers.');return {'CANCELLED'}
        used={x.layer_id.casefold() for x in p.fmep_paint_layers};n=len(p.fmep_paint_layers)+1
        while f'layer_{n}'.casefold() in used:n+=1
        q=p.fmep_paint_layers.add();q.layer_id=f'layer_{n}'
        ids=[x.orientation_id for x in p.fmep_paint_orientations]
        q.color_orientation='base' if any(x.casefold()=='base' for x in ids) else ids[0]
        q.detail_orientation='detail' if any(x.casefold()=='detail' for x in ids) else ids[0]
        li=len(p.fmep_paint_layers)-1;q.color_slice=li*2;q.detail_slice=li*2+1;q.normal_slice=li;q.correction=6.0
        p.fmep_paint_layer_index=li
        return {'FINISHED'}


class EDF6_OT_paint_remove_layer(Operator):
    bl_idname='edf6.paint_remove_layer';bl_label='Remove Paint Layer';bl_options={'REGISTER','UNDO'}
    index:bpy.props.IntProperty(default=-1)
    def execute(self,context):
        try:o,p=_paint_target(context);old=state_from_object_settings(p);i=self.index if self.index>=0 else p.fmep_paint_layer_index
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        if len(old.layers)<=1:self.report({'ERROR'},'At least one paint layer is required.');return {'CANCELLED'}
        if not (0<=i<len(old.layers)):return {'CANCELLED'}
        nl=old.layers[:i]+old.layers[i+1:];ng=remap_layer_order(old.grid,[x.id for x in old.layers],[x.id for x in nl])
        _paint_apply_state(p,PaintProfileState(old.orientations,nl,ng));p.fmep_paint_layer_index=max(0,min(i,len(nl)-1));return {'FINISHED'}


class EDF6_OT_paint_move_layer(Operator):
    bl_idname='edf6.paint_move_layer';bl_label='Move Paint Layer';bl_options={'REGISTER','UNDO'}
    index:bpy.props.IntProperty(default=-1);direction:bpy.props.IntProperty(default=0)
    def execute(self,context):
        try:o,p=_paint_target(context);old=state_from_object_settings(p);i=self.index if self.index>=0 else p.fmep_paint_layer_index;j=i+self.direction
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        if not (0<=i<len(old.layers) and 0<=j<len(old.layers)):return {'CANCELLED'}
        nl=list(old.layers);nl[i],nl[j]=nl[j],nl[i];nl=tuple(nl);ng=remap_layer_order(old.grid,[x.id for x in old.layers],[x.id for x in nl])
        _paint_apply_state(p,PaintProfileState(old.orientations,nl,ng));p.fmep_paint_layer_index=j;return {'FINISHED'}


class EDF6_OT_paint_rebuild_grid(Operator):
    bl_idname='edf6.paint_rebuild_grid';bl_label='Rebuild / Resize Paint Grid';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            o,p=_paint_target(context)
            if not p.fmep_paint_layers:_paint_apply_state(p,default_state())
            try:old=state_from_object_settings(p);grid=old.grid
            except Exception:
                grid=GridState((p.fmep_paint_origin_x,p.fmep_paint_origin_z),(p.fmep_paint_cell_x,p.fmep_paint_cell_z),(1,1),())
            grid=GridState((p.fmep_paint_origin_x,p.fmep_paint_origin_z),(p.fmep_paint_cell_x,p.fmep_paint_cell_z),grid.divide_xz,grid.points)
            validate_interactive_grid_budget(p.fmep_paint_divide_x,p.fmep_paint_divide_z)
            ng=resized_grid(grid,p.fmep_paint_divide_x,p.fmep_paint_divide_z,len(p.fmep_paint_layers),0)
            # Apply points/grid only; layer/orientation edits may currently be mid-entry and should remain intact.
            p.fmep_paint_points.clear()
            for row in ng.points:
                for weights in row:
                    q=p.fmep_paint_points.add();w=list(weights)+[0.0]*4;q.weights=tuple(w[:4])
            p.fmep_paint_point_x=min(p.fmep_paint_point_x,p.fmep_paint_divide_x);p.fmep_paint_point_z=min(p.fmep_paint_point_z,p.fmep_paint_divide_z)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        self.report({'INFO'},f'Paint grid ready: {p.fmep_paint_divide_x} x {p.fmep_paint_divide_z} cells / {len(p.fmep_paint_points)} lattice points');return {'FINISHED'}


class EDF6_OT_paint_fill_layer(Operator):
    bl_idname='edf6.paint_fill_layer';bl_label='Fill Grid with Layer';bl_options={'REGISTER','UNDO'}
    index:bpy.props.IntProperty(default=-1)
    def execute(self,context):
        try:o,p=_paint_target(context);i=self.index if self.index>=0 else p.fmep_paint_layer_index
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        if not (0<=i<len(p.fmep_paint_layers)):return {'CANCELLED'}
        for q in p.fmep_paint_points:q.weights=tuple(1.0 if k==i else 0.0 for k in range(4))
        self.report({'INFO'},f'Filled paint grid with {p.fmep_paint_layers[i].layer_id!r}.');return {'FINISHED'}


class EDF6_OT_paint_validate(Operator):
    bl_idname='edf6.paint_validate';bl_label='Validate Paint Profile'
    def execute(self,context):
        try:o,p=_paint_target(context);state=state_from_object_settings(p)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        active=max(sum(1 for w in point.weights[:len(state.layers)] if float(w)>0) for point in p.fmep_paint_points) if p.fmep_paint_points else 0
        self.report({'INFO'},f'Field Terrain Paint Profile valid: {len(state.layers)} layer(s), {len(state.orientations)} projection(s), max {active} active layer(s) at a point.');return {'FINISHED'}


class EDF6_OT_paint_import(Operator):
    bl_idname='edf6.paint_import';bl_label='Import Paint Profile JSON';bl_options={'REGISTER','UNDO'}
    filepath:bpy.props.StringProperty(subtype='FILE_PATH');filter_glob:bpy.props.StringProperty(default='*.json',options={'HIDDEN'})
    def invoke(self,context,event):context.window_manager.fileselect_add(self);return {'RUNNING_MODAL'}
    def execute(self,context):
        try:o,p=_paint_target(context);state=load_sidecar(self.filepath);_paint_apply_state(p,state);p.fmep_paint_authoring='EDITOR';p.fmep_paint_profile_json=self.filepath
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        self.report({'INFO'},f'Imported {len(state.layers)} planar paint layer(s) into Blender editor.');return {'FINISHED'}


class EDF6_OT_paint_export(Operator):
    bl_idname='edf6.paint_export';bl_label='Export Paint Profile JSON'
    filepath:bpy.props.StringProperty(subtype='FILE_PATH');filter_glob:bpy.props.StringProperty(default='*.json',options={'HIDDEN'});filename_ext='.json'
    def invoke(self,context,event):
        if not self.filepath:self.filepath='field_terrain_paint.json'
        context.window_manager.fileselect_add(self);return {'RUNNING_MODAL'}
    def execute(self,context):
        try:o,p=_paint_target(context);state=state_from_object_settings(p);path=Path(self.filepath);path=path if path.suffix.casefold()=='.json' else path.with_suffix('.json');write_state(path,state);p.fmep_paint_profile_json=str(path)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        self.report({'INFO'},f'Exported {path} as EDF6_FIELD_TERRAIN_PAINT_V1.');return {'FINISHED'}


class EDF6_OT_validate_scene(Operator):
    bl_idname='edf6.validate_scene';bl_label='EDF6: Validate Map'
    def execute(self,context):
        r=validate_scene(context)
        for s in r['errors']:self.report({'ERROR'},s)
        for s in r['warnings']:self.report({'WARNING'},s)
        for s in r['info']:self.report({'INFO'},s)
        context.scene['edf6_last_validation']=json.dumps(r,ensure_ascii=False)
        return {'FINISHED'} if r['status']=='PASS' else {'CANCELLED'}

class EDF6_OT_export_project(Operator):
    bl_idname='edf6.export_project';bl_label='Export EDF6 Project'
    def execute(self,context):
        r=validate_scene(context)
        if r['status']!='PASS':
            for s in r['errors']:self.report({'ERROR'},s)
            return {'CANCELLED'}
        try:path,_=export_project(context)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        self.report({'INFO'},f'Exported {path}');return {'FINISHED'}


class EDF6_OT_navmesh_preview(Operator):
    bl_idname='edf6.navmesh_preview';bl_label='EDF6: Analyze Navigation Preview'
    def execute(self,context):
        try:
            request=navmesh_preview_request(context)
            cp,response=backend_navmesh_preview(request)
        except Exception as e:
            self.report({'ERROR'},str(e));return {'CANCELLED'}
        context.scene['edf6_last_navmesh_request']=json.dumps(request,ensure_ascii=False)
        context.scene['edf6_last_navmesh_response']=json.dumps(response,ensure_ascii=False) if response is not None else ''
        context.scene['edf6_last_backend_stdout']=cp.stdout[-16000:]
        context.scene['edf6_last_backend_stderr']=cp.stderr[-8000:]
        if cp.returncode or not isinstance(response,dict):
            msg='Navigation preview backend failed'
            if isinstance(response,dict):
                err=response.get('error',{});msg=err.get('message') or err.get('code') or msg
            self.report({'ERROR'},str(msg));return {'CANCELLED'}
        facts=response.get('preview',{}).get('diagnostics',{}).get('facts',{})
        status=response.get('status','?')
        text=f"NavMesh {status}: {facts.get('components','?')} component(s), {facts.get('polygon_faces','?')} polygons, {facts.get('clusters','?')} clusters"
        self.report({'INFO'} if status=='PASS' else {'WARNING'},text)
        return {'FINISHED'} if status=='PASS' else {'CANCELLED'}

class EDF6_OT_backend_validate(Operator):
    bl_idname='edf6.backend_validate';bl_label='Export + Backend Validate'
    def execute(self,context):
        r=validate_scene(context)
        if r['status']!='PASS':
            for s in r['errors']:self.report({'ERROR'},s)
            return {'CANCELLED'}
        try:path,_=export_project(context);cp=backend_validate(path)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        context.scene['edf6_last_backend_stdout']=cp.stdout[-16000:];context.scene['edf6_last_backend_stderr']=cp.stderr[-8000:]
        if cp.returncode:
            detail=((cp.stderr or '')+'\n'+(cp.stdout or '')).strip()[-1800:] or f'backend exit {cp.returncode}'
            self.report({'ERROR'},'Backend validation failed: '+detail);return {'CANCELLED'}
        self.report({'INFO'},'Backend validation PASS');return {'FINISHED'}

class EDF6_OT_build_map(Operator):
    bl_idname='edf6.build_map';bl_label='Build EDF6 Map'
    source_dirty_override:bpy.props.IntProperty(default=-1,min=-1,max=1,options={'HIDDEN'})
    def execute(self,context):
        source_dirty_at_build_start=bool(getattr(bpy.data,'is_dirty',False)) if self.source_dirty_override < 0 else bool(self.source_dirty_override)
        r=validate_scene(context)
        if r['status']!='PASS':
            for s in r['errors']:self.report({'ERROR'},s)
            return {'CANCELLED'}
        try:
            path,_=export_project(context);out=Path(bpy.path.abspath(context.scene.edf6_map.build_dir or '//Build')).resolve();cp=backend_build(path,out)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        context.scene['edf6_last_backend_stdout']=cp.stdout[-16000:];context.scene['edf6_last_backend_stderr']=cp.stderr[-8000:]
        if cp.returncode:
            detail=((cp.stderr or '')+'\n'+(cp.stdout or '')).strip()[-1800:] or f'backend exit {cp.returncode}'
            self.report({'ERROR'},'Build failed: '+detail);return {'CANCELLED'}
        try:
            workspace_path,_=write_mission_studio_workspace(context,path,out)
        except Exception as e:
            self.report({'ERROR'},f'Build resources PASS but Mission Studio workspace export failed: {e}');return {'CANCELLED'}
        context.scene['edf6_last_workspace_manifest']=str(workspace_path)
        try:
            handoff_path,handoff=write_edit_handoff(context,workspace_path,source_dirty=source_dirty_at_build_start)
            context.scene['edf6_last_map_studio_edit_handoff']=str(handoff_path)
            context.scene['edf6_last_map_studio_edit_handoff_status']=json.dumps(handoff,ensure_ascii=False,sort_keys=True)
        except Exception as e:
            self.report({'WARNING'},f'Build/workspace PASS; optional Map Studio edit handoff was not written: {e}')
        self.report({'INFO'},f'Build + Mission Studio Workspace PASS: {out}');return {'FINISHED'}



def _active_with_one_other_selected(context, purpose:str):
    active=getattr(context,'object',None)
    if active is None:
        raise ValueError(f'{purpose}: select the base object and exactly one companion mesh')
    others=[o for o in getattr(context,'selected_objects',[]) if o is not active]
    if len(others)!=1:
        raise ValueError(f'{purpose}: select the active base object and exactly one other object')
    other=others[0]
    if getattr(active,'type',None)!='MESH' or getattr(other,'type',None)!='MESH':
        raise ValueError(f'{purpose}: both objects must be meshes')
    return active,other


def _selection_pair_ready(context, roles):
    active=getattr(context,'object',None)
    if active is None or getattr(active,'type',None)!='MESH':return False
    p=getattr(active,'edf6_map',None)
    if p is None or not p.enabled or p.role not in roles:return False
    others=[o for o in getattr(context,'selected_objects',[]) if o is not active]
    return len(others)==1 and getattr(others[0],'type',None)=='MESH'


class EDF6_OT_assign_collision_from_selection(Operator):
    bl_idname='edf6.assign_collision_from_selection';bl_label='EDF6: Assign Collision Mesh from Selection';bl_options={'REGISTER','UNDO'}
    @classmethod
    def poll(cls,context):return _selection_pair_ready(context,{'STATIC','TERRAIN'})
    def execute(self,context):
        try:
            base,collision=_active_with_one_other_selected(context,'Collision')
            p=base.edf6_map
            if not p.enabled or p.role not in {'STATIC','TERRAIN'}:raise ValueError('Collision: active base must be an enabled EDF6 Static or Terrain object')
            p.collision_mode='OBJECT';p.collision_object=collision
            self.report({'INFO'},f'Collision mesh assigned: {base.name} -> {collision.name}')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_assign_manual_lod_from_selection(Operator):
    bl_idname='edf6.assign_manual_lod_from_selection';bl_label='EDF6: Assign Manual LOD from Selection';bl_options={'REGISTER','UNDO'}
    @classmethod
    def poll(cls,context):return _selection_pair_ready(context,{'STATIC','TERRAIN'})
    def execute(self,context):
        try:
            base,lod=_active_with_one_other_selected(context,'Manual LOD')
            p=base.edf6_map
            if not p.enabled or p.role not in {'STATIC','TERRAIN'}:raise ValueError('Manual LOD: active base must be an enabled EDF6 Static or Terrain object')
            p.manual_lod_r60=True;p.manual_lod_object=lod
            self.report({'INFO'},f'Manual LOD assigned: {base.name} -> {lod.name}')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_assign_destroyed_from_selection(Operator):
    bl_idname='edf6.assign_destroyed_from_selection';bl_label='EDF6: Assign Destroyed Mesh from Selection';bl_options={'REGISTER','UNDO'}
    @classmethod
    def poll(cls,context):return _selection_pair_ready(context,{'STATIC'})
    def execute(self,context):
        try:
            base,destroyed=_active_with_one_other_selected(context,'Destructible Prop')
            p=base.edf6_map
            if not p.enabled or p.role!='STATIC':raise ValueError('Destructible Prop: active base must be an enabled EDF6 Static object')
            p.destructible_prop_r60=True;p.destroyed_object_r60=destroyed
            self.report({'INFO'},f'Destroyed/debris mesh assigned: {base.name} -> {destroyed.name}')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_add_collapse_link_from_selection(Operator):
    bl_idname='edf6.add_collapse_link_from_selection';bl_label='EDF6: Add Collapse Link from Selection';bl_options={'REGISTER','UNDO'}
    @classmethod
    def poll(cls,context):
        root=getattr(context,'object',None)
        if root is None:return False
        p=getattr(root,'edf6_map',None)
        if p is None or not p.collapse_object_r60:return False
        others=[o for o in getattr(context,'selected_objects',[]) if o is not root]
        return len(others)==2
    def execute(self,context):
        try:
            root=getattr(context,'object',None)
            if root is None:raise ValueError('Collapse Link: make the Collapse Object root active')
            rp=root.edf6_map
            if not rp.collapse_object_r60:raise ValueError('Collapse Link: active object must have Collapse Object enabled')
            others=[o for o in getattr(context,'selected_objects',[]) if o is not root]
            if len(others)!=2:raise ValueError('Collapse Link: select the active collapse root plus exactly two module objects')
            a,b=others
            for mod in (a,b):
                if mod.parent is not root:raise ValueError(f'Collapse Link: {mod.name} must be a direct child of the active collapse root')
                mp=mod.edf6_map
                if not mp.enabled or mp.role!='STATIC' or not mp.destructible_prop_r60:
                    raise ValueError(f'Collapse Link: {mod.name} must be an enabled Static Destructible Prop')
            for row in rp.collapse_links_r60:
                src=getattr(row,'source_object',None);dst=getattr(row,'target_object',None)
                if (src is a and dst is b) or (src is b and dst is a):raise ValueError('Collapse Link: this module pair already exists')
            row=rp.collapse_links_r60.add();row.source_object=a;row.target_object=b
            rp.collapse_link_index_r60=max(0,len(rp.collapse_links_r60)-1)
            self.report({'INFO'},f'Collapse link added: {a.name} <-> {b.name}')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_add_collapse_link(Operator):
    bl_idname='edf6.add_collapse_link';bl_label='Add Collapse Link';bl_options={'UNDO'}
    def execute(self,context):
        o=context.object
        if o is None:return {'CANCELLED'}
        o.edf6_map.collapse_links_r60.add();o.edf6_map.collapse_link_index_r60=max(0,len(o.edf6_map.collapse_links_r60)-1);return {'FINISHED'}

class EDF6_OT_remove_collapse_link(Operator):
    bl_idname='edf6.remove_collapse_link';bl_label='Remove Collapse Link';bl_options={'UNDO'}
    def execute(self,context):
        o=context.object
        if o is None:return {'CANCELLED'}
        p=o.edf6_map;i=int(p.collapse_link_index_r60)
        if 0<=i<len(p.collapse_links_r60):p.collapse_links_r60.remove(i);p.collapse_link_index_r60=max(0,min(i,len(p.collapse_links_r60)-1))
        return {'FINISHED'}
