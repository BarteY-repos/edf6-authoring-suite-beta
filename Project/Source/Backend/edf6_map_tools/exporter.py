from __future__ import annotations
import json, math, os, shutil, subprocess, sys
from pathlib import Path
from .r60_obj_writer import serialize_r60_obj
import bpy
from mathutils import Matrix
from . import project_model as pm
from . import native_source_binding as source_binding
from .paint_profile_editor import state_from_object_settings,write_state,resolved_authoring_mode
from .navmesh_preview import PreviewMesh,build_preview_request
from . import workspace_manifest as workspace
from . import water_frontend_r51 as water_r51
from . import grass_frontend_r53 as grass_r53
from . import product_contract_r60 as r60
from .static_scatter import SCHEMA as STATIC_SCATTER_SCHEMA, expand_spec as expand_static_scatter

C = Matrix(((1,0,0,0),(0,0,1,0),(0,-1,0,0),(0,0,0,1)))
CI = C.inverted()

def _safe_name(s):
    return ''.join(c if c.isalnum() or c in '_.-' else '_' for c in s)

def _project_root(scene):
    raw=bpy.path.abspath(scene.edf6_map.project_dir)
    if not raw: raise pm.AddonProjectError('Project directory is not set')
    p=Path(raw).resolve(); p.mkdir(parents=True,exist_ok=True); return p

def _copy_project_input(src, dst:Path):
    p=Path(bpy.path.abspath(src)).expanduser().resolve()
    if not p.is_file(): raise FileNotFoundError(p)
    dst.parent.mkdir(parents=True,exist_ok=True)
    if dst.exists() and dst.read_bytes()!=p.read_bytes():
        raise pm.AddonProjectError(f'project input collision with different bytes: {dst.name}')
    if not dst.exists(): shutil.copy2(p,dst)
    return dst

def _copy_dds(src, dst_dir:Path, resource:str):
    p=Path(bpy.path.abspath(src)).expanduser().resolve()
    if not p.is_file(): raise FileNotFoundError(p)
    dst_dir.mkdir(parents=True,exist_ok=True); q=dst_dir/resource
    if q.exists() and q.read_bytes()!=p.read_bytes(): raise pm.AddonProjectError(f'texture resource collision with different bytes: {resource}')
    if not q.exists(): shutil.copy2(p,q)
    return q

def _evaluated_mesh_copy(obj, context):
    dg=context.evaluated_depsgraph_get(); ev=obj.evaluated_get(dg)
    return bpy.data.meshes.new_from_object(ev,preserve_all_data_layers=True,depsgraph=dg)

def _export_temp_fbx(mesh, out_path:Path, context, transform:Matrix|None=None):
    if transform is not None: mesh.transform(transform)
    temp=bpy.data.objects.new('__EDF6_EXPORT_TEMP__',mesh); context.scene.collection.objects.link(temp)
    old_active=context.view_layer.objects.active; old_sel=list(context.selected_objects)
    try:
        # Export selection isolation should scale with the user's current selection,
        # not with every object in a full EDF-sized ViewLayer.
        for o in old_sel:o.select_set(False)
        temp.hide_set(False);temp.hide_viewport=False;temp.select_set(True);context.view_layer.objects.active=temp
        temp.matrix_world=Matrix.Identity(4);out_path.parent.mkdir(parents=True,exist_ok=True)
        bpy.ops.export_scene.fbx(filepath=str(out_path),use_selection=True,object_types={'MESH'},
            global_scale=1.0,apply_unit_scale=True,apply_scale_options='FBX_SCALE_UNITS',
            use_space_transform=True,axis_forward='-Z',axis_up='Y',bake_space_transform=False,
            use_mesh_modifiers=False,mesh_smooth_type='OFF',use_subsurf=False,use_mesh_edges=False,
            use_tspace=True,add_leaf_bones=False,bake_anim=False,path_mode='AUTO',embed_textures=False)
    finally:
        bpy.data.objects.remove(temp,do_unlink=True)
        bpy.data.meshes.remove(mesh,do_unlink=True)
        for o in old_sel:
            if o.name in context.view_layer.objects:o.select_set(True)
        if old_active and old_active.name in context.view_layer.objects:context.view_layer.objects.active=old_active


def _export_water_obj(obj, out_path:Path, context):
    """Export evaluated local mesh as triangulated EDF Y-up OBJ with UV0.

    Object transform stays an instance transform. R51 validates horizontal
    local geometry and unit instance scale; resizing belongs in the source mesh.
    """
    mesh=_evaluated_mesh_copy(obj,context)
    try:
        mesh.calc_loop_triangles()
        uv=mesh.uv_layers.active
        if uv is None: raise pm.AddonProjectError(f'{obj.name}: Water Surface requires UV0')
        out_path.parent.mkdir(parents=True,exist_ok=True)
        lines=['o '+_safe_name(obj.name)]
        for v in mesh.vertices:
            q=C @ v.co.to_4d()
            lines.append(f'v {float(q.x):.9g} {float(q.y):.9g} {float(q.z):.9g}')
        vt=[];faces=[]
        for tri in mesh.loop_triangles:
            corners=[]
            for li,vi in zip(tri.loops,tri.vertices):
                co=uv.data[li].uv;vt.append((float(co.x),float(co.y)));corners.append((int(vi)+1,len(vt)))
            faces.append(corners)
        for u,v in vt:lines.append(f'vt {u:.9g} {v:.9g}')
        for f in faces:lines.append('f '+' '.join(f'{vi}/{ti}' for vi,ti in f))
        out_path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    finally:
        bpy.data.meshes.remove(mesh,do_unlink=True)

def _export_r60_obj(obj,out_path:Path,context,transform:Matrix|None=None):
    """Minimal deterministic triangulated OBJ for R15/R60 destructible authoring."""
    mesh=_evaluated_mesh_copy(obj,context)
    try:
        if transform is not None: mesh.transform(transform)
        mesh.calc_loop_triangles();out_path.parent.mkdir(parents=True,exist_ok=True)
        vertices=[]
        for v in mesh.vertices:
            q=C @ v.co.to_4d();vertices.append((float(q.x),float(q.y),float(q.z)))
        triangles=[tuple(int(x) for x in tri.vertices) for tri in mesh.loop_triangles]
        out_path.write_text(serialize_r60_obj(_safe_name(obj.name),vertices,triangles),encoding='ascii')
    finally:
        bpy.data.meshes.remove(mesh,do_unlink=True)

def _water_spec(op, root:Path):
    if op.role!='STATIC':raise pm.AddonProjectError('Water Surface requires role Static')
    if op.backend=='FMEP':raise pm.AddonProjectError('Water Surface cannot use the FMEP backend')
    if op.collision_mode!='SELF':raise pm.AddonProjectError('Water Surface uses its own planar static collision; Collision must be Render Mesh')
    if op.uv_mode!='PRESERVE':raise pm.AddonProjectError('Water Surface requires Preserve UV0')
    stem=(op.edf_stem or '').strip().lower()
    if len(stem)!=16:raise pm.AddonProjectError('Water Surface requires an explicit 16-character EDF Stem')
    tex=root/'Textures'
    bubble=(op.water_bubble_resource or '').strip();normal=(op.water_normal_resource or '').strip()
    try:bubble_lod=water_r51.lod_resource_name(bubble);normal_lod=water_r51.lod_resource_name(normal)
    except ValueError as e:raise pm.AddonProjectError(str(e)) from e
    _copy_dds(op.water_bubble_source,tex,bubble)
    _copy_dds(op.water_bubble_lod_source,tex,bubble_lod)
    _copy_dds(op.water_normal_source,tex,normal)
    _copy_dds(op.water_normal_lod_source,tex,normal_lod)
    try:params=water_r51.parameters_from_settings(op)
    except ValueError as e:raise pm.AddonProjectError(str(e)) from e
    return {'profile':water_r51.PROFILE,'bubble_texture':bubble,'normal_texture':normal,'parameters':params}

def _project_json_has_water(project_path:Path):
    try:data=json.loads(Path(project_path).read_text(encoding='utf-8'))
    except Exception:return False
    return water_r51.project_has_water(data)

def _matrix_to_edf_trs(obj):
    m=C @ obj.matrix_world @ CI
    loc,rot,scale=m.decompose()
    if any(float(x)<=0 for x in scale): raise pm.AddonProjectError(f'{obj.name}: negative/zero scale unsupported')
    # Reject meaningful shear. Blender decompose can otherwise silently lose it.
    rec=Matrix.Translation(loc) @ rot.to_matrix().to_4x4() @ Matrix.Diagonal((scale.x,scale.y,scale.z,1.0))
    err=max(abs(float(m[r][c]-rec[r][c])) for r in range(4) for c in range(4))
    if err>1e-5: raise pm.AddonProjectError(f'{obj.name}: sheared transform unsupported; apply/bake shear first')
    e=rot.to_euler('XYZ')
    return [float(x) for x in loc],[math.degrees(float(x)) for x in e],[float(x) for x in scale]

R52_PROFILE_SLOTS={
 'brdf_common_clip':['albedo','normal','param_r_m_xxx_hr'],
 'brdf_common_light':['albedo','normal','param_r_m_light_hr'],
 'brdf_build_window':['interior_texture','normal','param_r_m_xxx_hr','window_frame_texture','window_normal'],
 'brdf_parallax':['param_r_m_h','param_occlusion','dirt','albedo','normal'],
 'brdf_dirtscroll':['param_occlusion','dirt','albedo','normal','param_r_m_cm0_hr'],
 'signboard_pattern':['switching_mask','param_r_m_occ_light','albedo','normal'],
 'legacy_build_window_68':['window_frame_texture','interior_texture','normal','window_normal','param_reflect_XXX_spec_hspec'],
 'legacy_build_window_84':['window_frame_texture','interior_texture','normal','window_normal','param_reflect_XXX_spec_hspec'],
 'legacy_build_window_uv_swapped_68':['window_frame_texture','interior_texture','normal','window_normal','param_reflect_XXX_spec_hspec'],
 'object_glass_full_flags2':['albedo','normal','param_reflect_XXX_spec_hspec'],
 'object_glass_light_flags2':['albedo','normal','param_reflect_XXX_spec_hspec'],
 'object_glass_full_flags3':['albedo','normal','param_reflect_XXX_spec_hspec'],
}

def _r52_specialized_material(project,mat,root,mid):
    mp=mat.edf6_map; prof=mp.specialized_profile; slots=R52_PROFILE_SLOTS.get(prof)
    if not slots: raise pm.AddonProjectError(f'unknown R52 specialized profile {prof!r}')
    tex=root/'Textures'; resources={}; source_files={}
    for i,slot in enumerate(slots,1):
        res=getattr(mp,f'specialized_tex{i}_resource'); src=getattr(mp,f'specialized_tex{i}_source')
        q=_copy_dds(src,tex,res); resources[slot]=res; source_files[slot]=pm.rel_or_abs(q,root)
    try: params=json.loads(mp.specialized_parameters_json or '{}')
    except Exception as e: raise pm.AddonProjectError(f'R52 parameter JSON invalid: {e}')
    if not isinstance(params,dict): raise pm.AddonProjectError('R52 parameter overrides must be a JSON object')
    rec={'kind':'specialized_static_r52','profile':prof,'textures':resources,'source_files':source_files,'parameters':params,'qualification':'OFFLINE_NATIVE_ABI_RUNTIME_PENDING'}
    old=project['materials'].get(mid)
    if old is not None and old!=rec: raise pm.AddonProjectError(f'material ID {mid!r} resolves to conflicting definitions')
    project['materials'][mid]=rec; return mid

def _material(project, mat, root:Path):
    mp=mat.edf6_map; mid=pm.clean_id(mp.material_id,'material id'); tex=root/'Textures'
    if mp.kind=='SPECIALIZED_R52': return _r52_specialized_material(project,mat,root,mid)
    al=_copy_dds(mp.albedo_source,tex,mp.albedo_resource)
    no=_copy_dds(mp.normal_source,tex,mp.normal_resource)
    th=_copy_dds(mp.third_source,tex,mp.third_resource)
    if mp.kind=='ARTIST_RMO': kind='standard_pbr_static_v1'
    elif mp.kind=='TERRAIN_PBR_3UV': kind='terrain_pbr_3uv_v1'
    else: kind='legacy_static_noao_v1'
    occ=dirt=None
    if mp.kind=='TERRAIN_PBR_3UV':
        occ=_copy_dds(mp.occlusion_source,tex,mp.occlusion_resource)
        dirt=_copy_dds(mp.dirt_source,tex,mp.dirt_resource)
    rec=pm.material_record(kind,mp.albedo_resource,mp.normal_resource,mp.third_resource,
        pm.rel_or_abs(al,root),pm.rel_or_abs(no,root),pm.rel_or_abs(th,root),
        mp.occlusion_resource if occ else None,mp.dirt_resource if dirt else None,
        pm.rel_or_abs(occ,root) if occ else None,pm.rel_or_abs(dirt,root) if dirt else None)
    old=project['materials'].get(mid)
    if old is not None and old!=rec: raise pm.AddonProjectError(f'material ID {mid!r} resolves to conflicting definitions')
    project['materials'][mid]=rec; return mid

def _asset_material_assignment(project, rep, op, root:Path):
    slots=[m for m in rep.data.materials]
    if len(slots)>1:
        if any(m is None for m in slots):
            raise pm.AddonProjectError(f'{rep.name}: multi-material asset has an empty Blender material slot')
        names=[m.name for m in slots]
        if len({x.casefold() for x in names})!=len(names):
            raise pm.AddonProjectError(f'{rep.name}: multi-material source requires unique material names (case-insensitive)')
        bindings={}
        for mat in slots:
            if not mat.edf6_map.enabled:
                raise pm.AddonProjectError(f'{rep.name}: Blender material {mat.name!r} is not enabled/configured as an EDF6 material')
            bindings[mat.name]=_material(project,mat,root)
        return None,bindings
    mat=op.edf_material
    if mat is None and slots:
        mat=slots[0]
    if mat is None:
        raise pm.AddonProjectError(f'{rep.name}: EDF6 Material is not assigned')
    if not mat.edf6_map.enabled:
        raise pm.AddonProjectError(f'{rep.name}: material {mat.name!r} is not enabled as an EDF6 material')
    return _material(project,mat,root),None



def _native_grass_contract(context):
    scene=context.scene;st=scene.edf6_map
    if not getattr(st,'native_grass_enabled',False):return None
    species=str(st.native_grass_species)
    game=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve()
    if not game.is_dir():raise pm.AddonProjectError('Native Grass requires a valid EDF6 Installation folder so grass.merge.dds can be read locally at build time')
    rows=[]
    for obj in sorted(scene.objects,key=lambda x:x.name.casefold()):
        p=getattr(obj,'edf6_map',None)
        if p is None or not bool(getattr(p,'native_grass_region_r53',False)):continue
        if obj.type!='MESH':raise pm.AddonProjectError(f'{obj.name}: Native Grass Region must be a mesh')
        if p.role!='IGNORE':raise pm.AddonProjectError(f'{obj.name}: Native Grass Region is a helper and must keep Role = Ignore (it is not runtime static geometry)')
        mesh=_evaluated_mesh_copy(obj,context)
        try:
            verts=[]
            for v in mesh.vertices:
                w=obj.matrix_world @ v.co; q=C @ w.to_4d();verts.append((float(q.x),float(q.y),float(q.z)))
            faces=[tuple(int(i) for i in poly.vertices) for poly in mesh.polygons]
        finally:bpy.data.meshes.remove(mesh,do_unlink=True)
        rows.append({'name':(p.native_grass_region_name or obj.name),'vertices':verts,'faces':faces})
    try:spec=grass_r53.build_spec(rows,species)
    except ValueError as e:raise pm.AddonProjectError('Native Grass Region: '+str(e)) from e
    return {'schema':'EDF6_MAP_STUDIO_NATIVE_GRASS_R53_V1','spec':spec,
            'source':{'mode':'edf6_install','game_dir':str(game),'virtual_path':grass_r53.SOURCE_MAP[species]},
            'qualification':'OFFLINE_FULL_MAP_PRODUCTIZATION__EDF6_RUNTIME_PENDING'}

def _project_json_has_grass(project_path:Path):
    try:data=json.loads(Path(project_path).read_text(encoding='utf-8'))
    except Exception:return False
    return isinstance((data.get('build') or {}).get('native_grass_r53'),dict)

def _scene_static_scatter_spec(scene):
    st=scene.edf6_map
    if not getattr(st,'static_scatter_enabled',False):return None
    sets=[]
    for row in st.static_scatter_sets:
        if not row.enabled:continue
        groups=[x.strip() for x in (row.navigation_groups or '*').split(',') if x.strip()] or ['*']
        rec={'id':row.set_id.strip(),'asset_ref':row.asset_id.strip(),'instance_prefix':row.set_id.strip(),'count':int(row.count),'seed':int(row.seed),'navigation_groups':groups,'min_distance_xz':float(row.min_distance_xz),'yaw_deg':[float(row.yaw_min),float(row.yaw_max)],'uniform_scale':[float(row.scale_min),float(row.scale_max)],'surface_offset_y':float(row.surface_offset_y)}
        if row.use_bounds:rec['bounds_xz']=[float(x) for x in row.bounds_xz]
        sets.append(rec)
    if not sets:raise pm.AddonProjectError('Static Scatter is enabled but no enabled scatter sets exist')
    return {'schema':STATIC_SCATTER_SCHEMA,'sets':sets}

def export_project(context):
    scene=context.scene; st=scene.edf6_map; root=_project_root(scene)
    project=pm.base_project(st.project_id,st.display_name,st.allow_experimental_fmep,st.map_family)
    game_raw=bpy.path.abspath(st.edf6_install_dir) if st.edf6_install_dir else ''
    if not game_raw: raise pm.AddonProjectError('EDF6 Installation is required; Map Tools reads native compatibility resources directly from the local CPK archives')
    game_dir=Path(game_raw).expanduser().resolve()
    if not game_dir.is_dir(): raise pm.AddonProjectError(f'EDF6 Installation folder not found: {game_dir}')
    cache_root=root/'.edf6_map_tools'/'cache'
    try: binding=source_binding.installation_binding_cached(game_dir,cache_root)
    except Exception as e: raise pm.AddonProjectError(f'EDF6 source binding failed: {e}') from e
    project['edf6_source']=binding
    # Backend subprocesses inherit these local-only bindings; absolute paths are not serialized into project source identity.
    os.environ['EDF6_GAME_DIR']=str(game_dir)
    os.environ['EDF6_MAPTOOLS_CACHE_DIR']=str(cache_root)
    if st.weather_mode=='BUILTIN_DAYLIGHT':
        project['environment']={'weather':{'mode':'builtin_daylight_v1'}}
    elif st.weather_mode=='SOURCE_PROFILE':
        wdir=root/'Weather'/'Source'
        prof=_copy_project_input(st.weather_profile_json,wdir/'profile.json')
        rmpa=_copy_project_input(st.weather_local_rmpa_json,wdir/'local_weather.rmpa.json')
        rab=_copy_project_input(st.weather_resource_rab,wdir/'resources.rab')
        project['environment']={'weather':pm.weather_record(st.weather_profile,pm.rel_or_abs(prof,root),pm.rel_or_abs(rmpa,root),pm.rel_or_abs(rab,root))}
    authored=[o for o in scene.objects if o.edf6_map.enabled and o.edf6_map.role in {'TERRAIN','STATIC'}]
    native=[o for o in scene.objects if o.edf6_map.enabled and o.edf6_map.role=='NATIVE_PROP']
    native_v2=[o for o in native if (getattr(o.edf6_map,'native_v2_profile_key','') or '').strip()]
    native_v1=[o for o in native if o not in native_v2]
    groups={}
    r60_destructible_props=[]
    for o in authored:groups.setdefault(pm.clean_id(o.edf6_map.asset_id,'asset id'),[]).append(o)
    srcdir=root/'Source'
    for aid,objs in sorted(groups.items()):
        rep=objs[0]; op=rep.edf6_map
        is_water=bool(getattr(op,'water_surface_r51',False))
        if any(bool(getattr(x.edf6_map,'water_surface_r51',False))!=is_water for x in objs):raise pm.AddonProjectError(f'{aid}: all instances sharing one asset_id must agree on Water Surface')
        source=srcdir/(_safe_name(aid)+('.obj' if is_water else '.fbx'))
        if is_water:_export_water_obj(rep,source,context)
        else:_export_temp_fbx(_evaluated_mesh_copy(rep,context),source,context)
        is_fmep=(op.backend=='FMEP')
        if is_water and is_fmep:raise pm.AddonProjectError(f'{aid}: Water Surface cannot use FMEP')
        if is_fmep:
            matid=material_bindings=None
            profile_map={'ENGINE_RESIDENT_CAP1':'engine_resident_cap1_v1','PLANAR_PAINT':'engine_resident_planar_paint_v1','LEGACY_DIAGNOSTIC':'legacy_untextured_diag_v1'}
            fmep_contract={'stem':op.fmep_stem.strip().lower(),'material_profile':profile_map[op.fmep_material_profile]}
            froot=root/'FieldTerrain'/_safe_name(aid)
            if op.fmep_resource_mode=='RAB':
                frab=_copy_project_input(op.fmep_resource_rab,froot/'resources.rab')
                fmep_contract['resource_rab']=pm.rel_or_abs(frab,root)
            else:
                vals={'color':op.fmep_color_array,'color_lod':op.fmep_color_lod_array,'normal':op.fmep_normal_array,'normal_lod':op.fmep_normal_lod_array}
                copied={}
                for key,value in vals.items(): copied[key]=pm.rel_or_abs(_copy_project_input(value,froot/(key+'.dds')),root)
                fmep_contract['projected_arrays']=copied
            if op.fmep_material_profile=='PLANAR_PAINT':
                if op.fmep_resource_mode!='ARRAYS': raise pm.AddonProjectError('Planar Paint requires Four DDS Arrays')
                if resolved_authoring_mode(op)=='EDITOR':
                    paint=froot/'paint_layers.json'
                    try:write_state(paint,state_from_object_settings(op))
                    except ValueError as e:raise pm.AddonProjectError(f'Field Terrain Paint Profile editor: {e}') from e
                else:
                    paint=_copy_project_input(op.fmep_paint_profile_json,froot/'paint_layers.json')
                fmep_contract['paint_profile_json']=pm.rel_or_abs(paint,root)
            sgraw=bpy.path.abspath(st.fmep_sgott_path)
            if not sgraw:raise pm.AddonProjectError('SGO Compiler (sgott.js) is not set for Field Terrain')
            sg=Path(sgraw).expanduser().resolve()
            if sg.is_dir():sg=sg/'sgott.js'
            if not sg.is_file():raise pm.AddonProjectError(f'SGO Compiler not found: {sg}')
            project['build']['fmep']={'sgott_path':pm.rel_or_abs(sg,root)}
        elif is_water:
            matid=material_bindings=None;fmep_contract=None
        else:
            matid,material_bindings=_asset_material_assignment(project,rep,op,root);fmep_contract=None
        if op.collision_mode=='SELF': col={'mode':'render_mesh'}
        elif op.collision_mode=='NONE': col={'mode':'none'}
        else:
            c=op.collision_object
            if c is None: raise pm.AddonProjectError(f'{rep.name}: collision object missing')
            cp=srcdir/(_safe_name(aid)+'__collision.fbx')
            rel=rep.matrix_world.inverted_safe() @ c.matrix_world
            _export_temp_fbx(_evaluated_mesh_copy(c,context),cp,context,rel)
            col={'mode':'source_mesh','source':pm.rel_or_abs(cp,root)}
        backend='static_mdb_v1' if is_water else {'AUTO':'auto','STATIC':'static_mdb_v1','FMEP':'fmep_v0'}[op.backend]
        kind='terrain' if op.role=='TERRAIN' else 'authored_static'
        uv='preserve_obj' if is_water else ('auto' if is_fmep else {'AUTO':'auto','PRESERVE':'preserve_obj','WORLD_BOX':'world_box'}[op.uv_mode])
        water_spec=_water_spec(op,root) if is_water else None
        asset=pm.asset_record(aid,kind,pm.rel_or_abs(source,root),matid,backend,col,op.bake_anchor.lower(),uv,op.meters_per_tile,None if is_fmep else (op.edf_stem or None),material_bindings=material_bindings,fmep=fmep_contract)
        if water_spec is not None:asset['water_surface_r51']=water_spec
        if getattr(op,'manual_lod_r60',False):
            if is_water or is_fmep or op.role!='STATIC':raise pm.AddonProjectError(f'{aid}: Manual LOD R60 supports authored STATIC only')
            if not op.edf_stem or len(op.edf_stem.strip())!=16:raise pm.AddonProjectError(f'{aid}: Manual LOD requires explicit exact 16-char EDF stem')
            lo=op.manual_lod_object
            if lo is None or lo.type!='MESH':raise pm.AddonProjectError(f'{aid}: Manual LOD Mesh missing')
            lp=srcdir/(_safe_name(aid)+'__lod.fbx');rel=rep.matrix_world.inverted_safe() @ lo.matrix_world
            _export_temp_fbx(_evaluated_mesh_copy(lo,context),lp,context,rel)
            asset['manual_lod_r60']=r60.manual_lod(aid,op.edf_stem.strip().lower(),pm.rel_or_abs(lp,root))
        if getattr(op,'destructible_prop_r60',False):
            if is_water or is_fmep or op.role!='STATIC':raise pm.AddonProjectError(f'{aid}: Destructible Prop R60 supports authored STATIC only')
            placed=[x for x in objs if getattr(x.edf6_map,'place_instance',True)]
            if len(objs)!=1 or len(placed)!=1:raise pm.AddonProjectError(f'{aid}: bounded R60 Destructible Prop requires exactly one source object and one placement per asset_id')
            do=op.destroyed_object_r60
            if do is None or do.type!='MESH':raise pm.AddonProjectError(f'{aid}: Destroyed / Debris Mesh missing')
            droot=root/'Destructible';intact=droot/'Sources'/(_safe_name(aid)+'__intact.obj');destroyed=droot/'Sources'/(_safe_name(aid)+'__destroyed.obj')
            _export_r60_obj(rep,intact,context)
            rel=rep.matrix_world.inverted_safe() @ do.matrix_world;_export_r60_obj(do,destroyed,context,rel)
            pos,rot,scale=_matrix_to_edf_trs(rep)
            if any(abs(float(x))>1e-6 for x in rot):raise pm.AddonProjectError(f'{aid}: bounded destructible runtime profile requires zero rotation')
            if any(abs(float(x)-1.0)>1e-6 for x in scale):raise pm.AddonProjectError(f'{aid}: bounded destructible runtime profile requires unit scale')
            irel='Sources/'+intact.name;drel='Sources/'+destroyed.name
            asset['destructible_prop_r60']=r60.destructible(aid,pm.rel_or_abs(destroyed,root))
            r60_destructible_props.append({'id':aid,'intact_obj':irel,'destroyed_obj':drel,'position':[float(x) for x in pos],'rotation_deg':[0.0,0.0,0.0]})
        project['assets'].append(asset)
        for o in sorted(objs,key=lambda x:x.name.casefold()):
            if not getattr(o.edf6_map,'place_instance',True):continue
            p,r,s=_matrix_to_edf_trs(o)
            if is_water:
                if abs(float(r[0]))>1e-6 or abs(float(r[2]))>1e-6:raise pm.AddonProjectError(f'{o.name}: Water Surface allows yaw only; pitch/roll must be 0')
                if any(abs(float(x)-1.0)>1e-6 for x in s):raise pm.AddonProjectError(f'{o.name}: Water Surface requires unit object scale; resize/apply scale to the source mesh')
            project['instances'].append(pm.instance_record(o.edf6_map.instance_id,aid,p,r,s))
    if r60_destructible_props:
        project.setdefault('build',{})['destructible_props_r60']={'schema':'EDF6_SIMPLE_DESTRUCTIBLE_AUTHORING_V1','root':'Destructible','props':r60_destructible_props,'runtime_pending':True}
    collapse_specs=[]
    for root_obj in sorted([o for o in scene.objects if getattr(o.edf6_map,'collapse_object_r60',False)],key=lambda x:x.name.casefold()):
        rp=root_obj.edf6_map
        mods=sorted([x for x in root_obj.children if getattr(x.edf6_map,'destructible_prop_r60',False)],key=lambda x:(int(x.edf6_map.collapse_module_order_r60),x.name.casefold()))
        if len(mods)<2:raise pm.AddonProjectError(f'{root_obj.name}: Collapse Object needs at least two direct Destructible Prop children')
        aids=[pm.clean_id(x.edf6_map.asset_id,'asset id') for x in mods];index={id(x):i for i,x in enumerate(mods)};links=[]
        for row in rp.collapse_links_r60:
            a=row.source_object;b=row.target_object
            if a is None or b is None or id(a) not in index or id(b) not in index:raise pm.AddonProjectError(f'{root_obj.name}: every Collapse Link endpoint must be a direct module child')
            links.append([index[id(a)],index[id(b)]])
        from .Backend.Experimental.r62_unified_product import collapse_links_r59 as _r59
        collapse_specs.append(r60.collapse(rp.collapse_group_id_r60,aids,links,_r59.canonical_links))
    if collapse_specs: project.setdefault('build',{})['collapse_objects_r60']=collapse_specs

    if native_v1:
        cache_raw=bpy.path.abspath(st.native_cache_dir)
        if not cache_raw: raise pm.AddonProjectError('Native Prop Cache (V1) is not set')
        cache=Path(cache_raw).expanduser().resolve()
        if not (cache/'NATIVE_PROP_CACHE.json').is_file(): raise pm.AddonProjectError(f'Native Prop Cache missing NATIVE_PROP_CACHE.json: {cache}')
        project['build']['native_reuse']={'cache_dir':pm.rel_or_abs(cache,root)}
        catalog_ids=sorted({o.edf6_map.native_catalog_id for o in native_v1})
        for cid in catalog_ids: project['assets'].append(pm.native_prop_asset_record(cid))
        for o in sorted(native_v1,key=lambda x:x.name.casefold()):
            cid=o.edf6_map.native_catalog_id; p0,r0,s0=_matrix_to_edf_trs(o)
            if any(abs(float(x)-1.0)>1e-6 for x in s0): raise pm.AddonProjectError(f'{o.name}: Native EDF6 props do not support scaling; world scale must remain 1,1,1')
            project['instances'].append(pm.instance_record(o.edf6_map.instance_id,pm.native_prop_asset_id(cid),p0,r0,[1.0,1.0,1.0]))
    if native_v2:
        cache_raw=bpy.path.abspath(st.native_cache_v2_dir)
        if not cache_raw: raise pm.AddonProjectError('Native Prop Cache V2 is not set')
        cache=Path(cache_raw).expanduser().resolve()
        if not (cache/'NATIVE_PROP_CACHE_V2.json').is_file(): raise pm.AddonProjectError(f'Native Prop Cache V2 missing NATIVE_PROP_CACHE_V2.json: {cache}')
        project['build']['native_reuse_v2']={'cache_dir':pm.rel_or_abs(cache,root)}
        keys=sorted({o.edf6_map.native_v2_profile_key for o in native_v2})
        for key in keys: project['assets'].append(pm.native_prop_v2_asset_record(key))
        for o in sorted(native_v2,key=lambda x:x.name.casefold()):
            key=o.edf6_map.native_v2_profile_key;p0,r0,s0=_matrix_to_edf_trs(o)
            if any(abs(float(x)-1.0)>1e-6 for x in s0): raise pm.AddonProjectError(f'{o.name}: Native-Reuse V2 props do not support scaling; world scale must remain 1,1,1')
            project['instances'].append(pm.instance_record(o.edf6_map.instance_id,pm.native_prop_v2_asset_id(key),p0,r0,[1.0,1.0,1.0]))
    # Product-owned runtime authoring inputs. Blender supplies explicit geometry/semantics;
    # the backend remains responsible for runtime serialization and fail-closed validation.
    authoring_meta=_workspace_authoring_metadata(context)
    if bool(st.runtime_move_limit_enabled) and authoring_meta.get('recommended_move_limit'):
        ml=authoring_meta['recommended_move_limit']
        project['build']['runtime_move_limit']={
            'mode':'authored_scene_bounds_v1',
            'center_xz':[float(x) for x in ml['center_xz']],
            'half_extents_xz':[float(x) for x in ml['half_extents_xz']],
            'vertical_center':0.0,
            'vertical_half_extent':200.0,
            'margin':float(ml['margin']),
        }
    terrain_objs=[o for o in scene.objects if getattr(o,'type',None)=='MESH' and o.edf6_map.enabled and o.edf6_map.role=='TERRAIN']
    if st.navmesh_build_mode!='DISABLED' and terrain_objs:
        request=navmesh_preview_request(context)
        navpath=root/'Navigation'/'fresh_navmesh_request.json';navpath.parent.mkdir(parents=True,exist_ok=True)
        navpath.write_text(json.dumps(request,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8')
        project['build']['fresh_navmesh']={
            'mode':'single_tile_active_clearance_v1' if st.navmesh_build_mode=='SINGLE_TILE' else 'automatic_multitile_active_clearance_v1',
            'source':pm.rel_or_abs(navpath,root),
            'variants':['low','high'],
            'semantic_groups':'explicit_from_blender_navigation_groups',
        }
    scatter_spec=_scene_static_scatter_spec(scene)
    if scatter_spec is not None:
        if 'fresh_navmesh' not in project.get('build',{}):raise pm.AddonProjectError('Static Scatter requires Runtime NavMesh so placement surfaces are explicit and portable')
        assets={a.get('id'):a for a in project.get('assets',[]) if isinstance(a,dict)}
        for row in scatter_spec['sets']:
            a=assets.get(row['asset_ref'])
            if not a or a.get('kind')!='authored_static':raise pm.AddonProjectError(f"Static Scatter set {row['id']!r}: asset_ref must name an authored Static asset; got {row['asset_ref']!r}")
        scatdir=root/'Authoring';scatdir.mkdir(parents=True,exist_ok=True);scatpath=scatdir/'static_scatter.json'
        scatpath.write_text(json.dumps(scatter_spec,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8')
        expanded=expand_static_scatter(scatter_spec,request)
        existing={str(x.get('id','')).casefold() for x in project.get('instances',[]) if isinstance(x,dict)}
        coll=[x['id'] for x in expanded['instances'] if x['id'].casefold() in existing]
        if coll:raise pm.AddonProjectError('Static Scatter generated instance ID collision(s): '+', '.join(coll[:8]))
        project['instances'].extend(expanded['instances'])
        project.setdefault('authoring',{})['static_scatter']={'schema':STATIC_SCATTER_SCHEMA,'source':pm.rel_or_abs(scatpath,root),'expanded_instance_count':expanded['instance_count'],'expanded_instances_sha256':expanded['placements_sha256'],'runtime_semantics':'expanded_to_ordinary_authored_static_instances'}
    grass_contract=_native_grass_contract(context)
    if grass_contract is not None:project.setdefault('build',{})['native_grass_r53']=grass_contract
    path=root/'project.json'; pm.dump_project(project,path)
    return path,project



def _workspace_object_edf_bounds(obj, context, placement_only=False):
    """Return EDF-space AABB. Native Prop viewport preview never expands runtime/workspace bounds."""
    ev=obj.evaluated_get(context.evaluated_depsgraph_get())
    if placement_only:
        v=C @ ev.matrix_world.translation.to_4d();q=[float(v.x),float(v.y),float(v.z)];return q[:],q[:]
    corners=getattr(ev,'bound_box',None) or getattr(obj,'bound_box',None)
    points=[]
    if corners:
        for co in corners:
            v=C @ (ev.matrix_world @ Matrix.Translation(co)).translation.to_4d()
            points.append([float(v.x),float(v.y),float(v.z)])
    if not points:
        v=C @ ev.matrix_world.translation.to_4d();points=[[float(v.x),float(v.y),float(v.z)]]
    return [min(p[k] for p in points) for k in range(3)],[max(p[k] for p in points) for k in range(3)]

def _workspace_authoring_metadata(context, project_path=None):
    scene=context.scene;st=scene.edf6_map
    semantic=[];mins=None;maxs=None
    for o in sorted(scene.objects,key=lambda x:x.name.casefold()):
        p=o.edf6_map
        if not p.enabled or p.role not in {'TERRAIN','STATIC','NATIVE_PROP'}:continue
        if p.role in {'TERRAIN','STATIC'} and not getattr(p,'place_instance',True):continue
        role={'TERRAIN':'terrain','STATIC':'authored_static','NATIVE_PROP':'native_prop'}[p.role]
        asset_id=(pm.native_prop_v2_asset_id(p.native_v2_profile_key) if p.role=='NATIVE_PROP' and (getattr(p,'native_v2_profile_key','') or '').strip() else (pm.native_prop_asset_id(p.native_catalog_id) if p.role=='NATIVE_PROP' else pm.clean_id(p.asset_id,'asset id')))
        row={'object_name':o.name,'instance_id':pm.clean_id(p.instance_id,'instance id'),'asset_id':asset_id,'role':role}
        if p.role=='TERRAIN':
            group=(p.navmesh_group or '').strip()
            if not group:raise pm.AddonProjectError(f'{o.name}: Navigation Group is required for Mission Studio workspace export')
            row['navigation_group']=group
        semantic.append(row)
        mn,mx=_workspace_object_edf_bounds(o,context,placement_only=(p.role=='NATIVE_PROP'))
        if mins is None:mins=mn[:];maxs=mx[:]
        else:
            mins=[min(mins[k],mn[k]) for k in range(3)];maxs=[max(maxs[k],mx[k]) for k in range(3)]
    if project_path is not None:
        semantic.extend(workspace.static_scatter_semantic_rows(project_path))
    authoring={'available':True,'semantic_instances':semantic}
    if mins is not None:
        authoring['authored_bounds']={'min':mins,'max':maxs,'units':'metres','axis':'Y_UP'}
        margin=float(st.mission_studio_boundary_margin)
        cx=(mins[0]+maxs[0])*0.5;cz=(mins[2]+maxs[2])*0.5
        hx=(maxs[0]-mins[0])*0.5+margin;hz=(maxs[2]-mins[2])*0.5+margin
        authoring['recommended_move_limit']={
            'source':'authored_scene_bounds_plus_margin','center_xz':[cx,cz],
            'half_extents_xz':[hx,hz],'margin':margin,'units':'metres',
            'note':'Authored gameplay-boundary recommendation; normal V25.5+ builds package the same values into runtime map.rmpa when Build Runtime Move Limit is enabled.'}
    raw=scene.get('edf6_last_navmesh_response')
    if raw:
        try:
            response=json.loads(raw) if isinstance(raw,str) else raw
            if isinstance(response,dict):
                prev=response.get('preview') or {};diag=prev.get('diagnostics') or {}
                authoring['navigation_preview']={
                    'status':response.get('status'),
                    'facts':diag.get('facts'),
                    'semantic_interfaces':prev.get('semantic_interfaces'),
                }
        except Exception:
            authoring['navigation_preview']={'status':'UNREADABLE_STALE_PREVIEW'}
    return authoring

def write_mission_studio_workspace(context, project_path:Path, output_dir:Path):
    return workspace.write_workspace_manifest(
        project_path,output_dir,authoring=_workspace_authoring_metadata(context,project_path),addon_version='0.6.8')

def _python_executable():
    candidates=[]
    for base in (Path(sys.prefix),Path(sys.base_prefix)):
        candidates += [base/'python.exe',base/'bin'/'python.exe',base/'bin'/'python3',base/'python']
    for p in candidates:
        if p.exists():return p
    raise RuntimeError('Could not locate Blender embedded Python executable')

def backend_validate(project_path:Path):
    script=Path(__file__).resolve().parent/'Backend'/'Core'/'edf6_editor_core.py'
    cp=subprocess.run([str(_python_executable()),str(script),'validate',str(project_path),'--check-files'],capture_output=True,text=True)
    return cp

def _project_json_has_r62_product_features(project_path:Path):
    try:
        doc=json.loads(Path(project_path).read_text(encoding='utf-8'))
        assets=doc.get('assets') or []
        build=doc.get('build') or {}
        return (
            any(isinstance(a,dict) and (isinstance(a.get('manual_lod_r60'),dict) or isinstance(a.get('destructible_prop_r60'),dict)) for a in assets)
            or isinstance(build.get('destructible_props_r60'),dict)
            or bool(build.get('collapse_objects_r60'))
        )
    except Exception:
        return False

def backend_build(project_path:Path, output_dir:Path):
    base=Path(__file__).resolve().parent
    # R62 is the unified normal-product route for R60 Manual LOD / Destructible / Collapse.
    # It internally composes Water and the retained working Grass path when present.
    # Grass provenance/native-1:1 is intentionally deferred and does not block this normal Build.
    if _project_json_has_r62_product_features(project_path):script=base/'Backend'/'Experimental'/'r62_unified_product'/'editor_unified_product_r62.py'
    elif _project_json_has_grass(project_path):script=base/'Backend'/'Experimental'/'r53_native_grass'/'editor_full_map_adapter_r53.py'
    elif _project_json_has_water(project_path):script=base/'Backend'/'Experimental'/'r51_water_surface'/'editor_full_map_adapter_r51.py'
    else:script=base/'Backend'/'Tools'/'editor_full_map_adapter.py'
    output_dir=Path(output_dir);output_dir.mkdir(parents=True,exist_ok=True)
    return subprocess.run([str(_python_executable()),str(script),str(project_path),str(output_dir)],capture_output=True,text=True)

def backend_native_like_profile(project_path:Path):
    script=Path(__file__).resolve().parent/'Backend'/'Tools'/'native_like_production_profile.py'
    return subprocess.run([str(_python_executable()),str(script),str(Path(project_path).resolve())],capture_output=True,text=True)

def backend_project_bundle(project_path:Path, output_zip:Path|None=None):
    script=Path(__file__).resolve().parent/'Backend'/'Tools'/'project_bundle.py'
    cmd=[str(_python_executable()),str(script),'pack',str(Path(project_path).resolve())]
    if output_zip is not None:cmd.append(str(Path(output_zip).resolve()))
    return subprocess.run(cmd,capture_output=True,text=True)

def backend_offline_terrain_candidate(project_path:Path, output_dir:Path):
    """Developer/offline-only 3-UV terrain compile smoke.

    This deliberately bypasses full map packaging and enables only the static adapter's
    explicit unqualified material-candidate flag. It never installs anything into EDF6.
    """
    script=Path(__file__).resolve().parent/'Backend'/'Backends'/'static_mdb_adapter'/'Tools'/'editor_static_mdb_adapter.py'
    output_dir=Path(output_dir);output_dir.mkdir(parents=True,exist_ok=True)
    return subprocess.run([str(_python_executable()),str(script),str(project_path),str(output_dir),'--allow-unqualified-material-mapping'],capture_output=True,text=True)


def navmesh_preview_request(context):
    """Build V24 bridge input from explicit Blender Terrain objects.

    Geometry is transformed to the same EDF Y-up coordinate frame used by the
    project exporter.  Triangle winding is preserved; downward authored faces
    fail closed in the backend instead of being silently repaired.
    """
    scene=context.scene; st=scene.edf6_map
    terrain=[o for o in scene.objects if getattr(o,'type',None)=='MESH' and o.edf6_map.enabled and o.edf6_map.role=='TERRAIN']
    meshes=[]
    for obj in sorted(terrain,key=lambda x:x.name.casefold()):
        group=(obj.edf6_map.navmesh_group or '').strip()
        if not group: raise pm.AddonProjectError(f'{obj.name}: Navigation Group is required for navmesh preview')
        mesh=_evaluated_mesh_copy(obj,context)
        try:
            mesh.calc_loop_triangles()
            verts=[]
            for v in mesh.vertices:
                world=obj.matrix_world @ v.co
                edf=C @ world.to_4d()
                verts.append([float(edf.x),float(edf.y),float(edf.z)])
            tris=[list(map(int,tri.vertices)) for tri in mesh.loop_triangles]
        finally:
            bpy.data.meshes.remove(mesh,do_unlink=True)
        meshes.append(PreviewMesh(group=group,vertices=verts,triangles=tris,source_name=obj.name))
    return build_preview_request(
        meshes,request_id=st.project_id+'-blender-preview',
        expected_component_count=int(st.navmesh_expected_components),
        require_group_connectivity=bool(st.navmesh_require_group_connectivity),
        max_polygon_arity=int(st.navmesh_max_polygon_arity),
    )

def backend_navmesh_preview(request:dict):
    script=Path(__file__).resolve().parent/'Backend'/'Tools'/'fresh_navmesh_editor_bridge.py'
    cp=subprocess.run(
        [str(_python_executable()),str(script),'--input','-','--output','-'],
        input=json.dumps(request,ensure_ascii=False),capture_output=True,text=True,
    )
    response=None
    try: response=json.loads(cp.stdout) if cp.stdout.strip() else None
    except json.JSONDecodeError: pass
    return cp,response
