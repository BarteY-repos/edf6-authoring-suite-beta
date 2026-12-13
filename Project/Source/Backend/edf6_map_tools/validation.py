from __future__ import annotations
import re
from pathlib import Path
import bpy
from . import project_model as pm
from .paint_profile_editor import state_from_object_settings,resolved_authoring_mode

STEM_RE=re.compile(r'^[a-z0-9_]{16}$')
FMEP_STEM_RE=re.compile(r'^[a-z0-9_]{1,63}$')

def tri_count(obj, depsgraph=None):
    try:
        ev=obj.evaluated_get(depsgraph) if depsgraph else obj
        mesh=ev.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph) if depsgraph else obj.data
        n=sum(max(0,len(p.vertices)-2) for p in mesh.polygons)
        if depsgraph: ev.to_mesh_clear()
        return n
    except Exception:return -1

def validate_scene(context):
    scene=context.scene; s=scene.edf6_map;errs=[];warns=[];infos=[]
    if scene.unit_settings.system!='METRIC' or abs(scene.unit_settings.scale_length-1.0)>1e-9:errs.append('Scene units must be Metric with Unit Scale 1.0 (1 Blender unit = 1 metre).')
    if not s.project_id.strip():errs.append('Project ID is empty.')
    try:pm.clean_map_family(s.map_family)
    except pm.AddonProjectError as e:errs.append(str(e))
    if s.weather_mode=='SOURCE_PROFILE':
        if not s.weather_profile.strip() or not all(c.isalnum() or c=='_' for c in s.weather_profile.strip()):errs.append('Weather Profile Name must use letters/digits/_ only.')
        for label,raw,ext in [('Source Weather Profile JSON',s.weather_profile_json,'.json'),('Local Weather RMPA JSON',s.weather_local_rmpa_json,'.json'),('Weather Resource RAB',s.weather_resource_rab,'.rab')]:
            if not raw:errs.append(f'{label} is not set.');continue
            fp=Path(bpy.path.abspath(raw)).expanduser()
            if not fp.is_file():errs.append(f'{label} not found: {raw}')
            elif fp.suffix.casefold()!=ext:warns.append(f'{label}: expected {ext} file; got {fp.suffix or "extensionless"}.')
        infos.append('Source-derived Weather: current Map Tools path is runtime-qualified.')
    elif s.weather_mode=='BUILTIN_DAYLIGHT':
        infos.append('Built-in Daylight: source-owned default; no EDF weather payload or external weather oracle required.')
    else:infos.append('Weather: Fine compatibility mode; historical exact-pair compatibility may require a user-local source.')

    objs=[o for o in scene.objects if getattr(o,'edf6_map',None) and o.edf6_map.enabled and o.edf6_map.role in {'TERRAIN','STATIC','NATIVE_PROP'}]
    authored=[o for o in objs if o.edf6_map.role in {'TERRAIN','STATIC'}]
    native=[o for o in objs if o.edf6_map.role=='NATIVE_PROP']
    fmep=[o for o in authored if o.edf6_map.backend=='FMEP']
    if getattr(s,'static_scatter_enabled',False):
        if s.navmesh_build_mode=='DISABLED':errs.append('Static Scatter requires Runtime NavMesh; scatter placement is grounded on explicit Terrain/navigation geometry.')
        static_ids={o.edf6_map.asset_id.strip().casefold() for o in authored if o.edf6_map.role=='STATIC' and o.edf6_map.asset_id.strip()}
        enabled_sets=[x for x in s.static_scatter_sets if x.enabled]
        if not enabled_sets:errs.append('Static Scatter is enabled but no enabled scatter sets exist.')
        seen_scatter=set()
        for i,row in enumerate(enabled_sets):
            sid=row.set_id.strip();aid=row.asset_id.strip();pfx=f'Static Scatter set {i+1}'
            if not sid:errs.append(pfx+': Scatter Set ID is empty.')
            elif sid.casefold() in seen_scatter:errs.append(pfx+f': duplicate Scatter Set ID {sid!r}.')
            else:seen_scatter.add(sid.casefold())
            if aid.casefold() not in static_ids:errs.append(pfx+f': Static Asset ID {aid!r} does not match an enabled authored Static asset.')
            if row.yaw_min>row.yaw_max:errs.append(pfx+': Yaw Min must be <= Yaw Max.')
            if row.scale_min<=0 or row.scale_min>row.scale_max:errs.append(pfx+': Scale range must be positive and Min <= Max.')
            if row.use_bounds and (row.bounds_xz[0]>=row.bounds_xz[2] or row.bounds_xz[1]>=row.bounds_xz[3]):errs.append(pfx+': X/Z bounds must have positive extents.')
        infos.append(f'Static Scatter: {len(enabled_sets)} set(s) will deterministically expand to ordinary authored-static instances; no special runtime scatter ABI is used.')
    if not objs:errs.append('No EDF6 terrain/static/native-prop objects are enabled.')

    if fmep:
        if not s.allow_experimental_fmep:errs.append('Experimental Field Terrain must be enabled for an FMEP object.')
        if len(fmep)!=1 or len(objs)!=1:errs.append('Field Terrain V0 dedicated build currently requires exactly one FMEP asset and one instance, with no static/native objects in the same project.')
        sg=Path(bpy.path.abspath(s.fmep_sgott_path)).expanduser() if s.fmep_sgott_path else None
        if sg is None:errs.append('SGO Compiler (sgott.js) is not set for Field Terrain.')
        else:
            if sg.is_dir():sg=sg/'sgott.js'
            if not sg.is_file():errs.append(f'SGO Compiler not found: {s.fmep_sgott_path}')
        warns.append('Field Terrain material profile is offline-qualified only; geometry/collision are runtime-positive, authored projected material rendering still requires direct EDF6 qualification.')

    inst={}
    for o in objs:
        p=o.edf6_map;placed=(p.role=='NATIVE_PROP' or getattr(p,'place_instance',True))
        if placed:
            iid=p.instance_id.strip()
            if not iid:errs.append(f'{o.name}: Instance ID is empty.')
            elif iid.casefold() in inst:errs.append(f'{o.name}: duplicate instance ID {iid!r}.')
            else:inst[iid.casefold()]=o
        elif p.role in {'TERRAIN','STATIC'}:
            infos.append(f'{o.name}: asset prototype only; no direct runtime instance will be emitted.')
        if o.matrix_world.determinant()<=0:errs.append(f'{o.name}: mirrored/negative-determinant transform is unsupported.')

    ids={}
    for o in authored:
        p=o.edf6_map;aid=p.asset_id.strip()
        if not aid:errs.append(f'{o.name}: Asset ID is empty.');continue
        cf=aid.casefold();ids.setdefault(cf,[]).append(o)
        if o.type!='MESH':errs.append(f'{o.name}: authored EDF6 object must be a mesh.')
        if any(abs(x)<1e-12 for x in o.scale):errs.append(f'{o.name}: zero scale is unsupported.')
        if p.backend=='FMEP':
            if p.role!='TERRAIN':errs.append(f'{o.name}: Field Terrain backend is terrain-only.')
            stem=p.fmep_stem.strip().lower()
            if not FMEP_STEM_RE.fullmatch(stem):errs.append(f'{o.name}: Field Terrain Stem must be 1..63 lowercase letters/digits/_.')
            if p.fmep_resource_mode=='RAB':
                if not p.fmep_resource_rab:errs.append(f'{o.name}: Projected Material Resource RAB is not set.')
                else:
                    rr=Path(bpy.path.abspath(p.fmep_resource_rab)).expanduser()
                    if not rr.is_file():errs.append(f'{o.name}: Projected Material Resource RAB not found: {p.fmep_resource_rab}')
            else:
                for label,value in [('Color Array',p.fmep_color_array),('Color LOD Array',p.fmep_color_lod_array),('Normal Array',p.fmep_normal_array),('Normal LOD Array',p.fmep_normal_lod_array)]:
                    if not value: errs.append(f'{o.name}: {label} DDS is not set.')
                    elif not Path(bpy.path.abspath(value)).expanduser().is_file(): errs.append(f'{o.name}: {label} DDS not found: {value}')
            if p.fmep_material_profile=='PLANAR_PAINT':
                if p.fmep_resource_mode!='ARRAYS':errs.append(f'{o.name}: Planar Paint requires Four DDS Arrays so layer slice indices can be validated.')
                if resolved_authoring_mode(p)=='EDITOR':
                    try:
                        state=state_from_object_settings(p)
                        infos.append(f'{o.name}: Field Terrain Paint Profile editor -> EDF6_FIELD_TERRAIN_PAINT_V1 ({len(state.layers)} layer(s), {state.grid.divide_xz[0]}x{state.grid.divide_xz[1]} cells).')
                    except ValueError as e:errs.append(f'{o.name}: Field Terrain Paint Profile editor: {e}')
                else:
                    if not p.fmep_paint_profile_json:errs.append(f'{o.name}: Field Terrain Paint Profile JSON is not set.')
                    else:
                        pj=Path(bpy.path.abspath(p.fmep_paint_profile_json)).expanduser()
                        if not pj.is_file():errs.append(f'{o.name}: Field Terrain Paint Profile JSON not found: {p.fmep_paint_profile_json}')
                        elif pj.suffix.casefold()!='.json':warns.append(f'{o.name}: Field Terrain Paint Profile sidecar is expected to use .json.')
                warns.append(f'{o.name}: Planar Paint (1-4 Layers) is full-map offline-qualified only; direct EDF6 rendering is not yet qualified.')
            sc=o.matrix_world.decompose()[2]
            if max(abs(float(sc[i])-float(sc[0])) for i in range(1,3))>1e-6:errs.append(f'{o.name}: Field Terrain V0 requires uniform world scale; apply non-uniform scale before export.')
            if p.collision_mode=='NONE':errs.append(f'{o.name}: Field Terrain V0 requires collision (Render Mesh or Dedicated Object).')
            infos.append(f'{o.name}: Field Terrain uses projected texture arrays; Blender UV material slots are ignored by this backend.')
        elif p.edf_stem and not STEM_RE.fullmatch(p.edf_stem):errs.append(f'{o.name}: explicit EDF stem must be exactly 16 lowercase [a-z0-9_].')
        if p.collision_mode=='OBJECT':
            c=p.collision_object
            if c is None:errs.append(f'{o.name}: dedicated collision object is not assigned.')
            elif c.type!='MESH':errs.append(f'{o.name}: collision object must be a mesh.')
        if p.role=='TERRAIN':
            if not (p.navmesh_group or '').strip():errs.append(f'{o.name}: Navigation Group is empty; navmesh preview requires explicit mapper semantics.')
            else:infos.append(f'{o.name}: navigation group = {p.navmesh_group.strip()!r} (explicit mapper semantic; not inferred).')
            infos.append(f'{o.name}: runtime-qualified terrain collision profile is selected internally; class/group IDs stay hidden from mapper UI.')
            dims=tuple(float(x) for x in o.dimensions);infos.append(f'{o.name}: terrain dimensions {dims[0]:.1f} x {dims[1]:.1f} x {dims[2]:.1f} m')
            if p.terrain_profile=='NATURAL_200M' and max(dims)<50:warns.append(f'{o.name}: Natural ~200 m terrain profile selected but largest dimension is only {max(dims):.1f} m.')
            if p.backend!='FMEP' and len(o.data.uv_layers)<3:warns.append(f'{o.name}: native-like terrain authoring target expects UV0/UV1/UV2 for Terrain PBR (3 UV).')
        if p.backend!='FMEP' and len(o.data.materials)>1:
            slots=[m for m in o.data.materials]
            if any(m is None for m in slots):errs.append(f'{o.name}: multi-material asset has an empty Blender material slot.')
            names=[m.name for m in slots if m is not None]
            if len({x.casefold() for x in names})!=len(names):errs.append(f'{o.name}: multi-material asset requires unique Blender material names (case-insensitive).')
            for mat in slots:
                if mat is not None and not mat.edf6_map.enabled:errs.append(f'{o.name}: Blender material {mat.name!r} is not enabled/configured as an EDF6 material.')
            if slots:infos.append(f'{o.name}: {len(slots)} Blender material slots will be preserved as EDF6 material/submesh bindings.')
        if p.backend!='FMEP' and len(o.data.uv_layers)==0:errs.append(f'{o.name}: current FBX static intake requires UV0.')

    for cf,group in ids.items():
        if len(group)>1:
            first=group[0]
            if any(o.data is not first.data for o in group[1:]):errs.append(f"Asset ID {first.edf6_map.asset_id!r}: shared instances must use the same Blender mesh datablock in the current authored-static workflow.")
            if any(len(o.modifiers) for o in group):errs.append(f"Asset ID {first.edf6_map.asset_id!r}: shared instances with modifiers are not accepted in the current authored-static workflow; apply modifiers or use unique asset IDs.")

    if native:
        native_v2=[o for o in native if (getattr(o.edf6_map,'native_v2_profile_key','') or '').strip()]
        native_v1=[o for o in native if o not in native_v2]
        derived_ids=set()
        for o in native_v1:
            p=o.edf6_map;cid=p.native_catalog_id
            if cid not in pm.NATIVE_PROP_CATALOG:errs.append(f'{o.name}: unsupported Native Prop catalog ID {cid!r}.');continue
            aid=pm.native_prop_asset_id(cid);derived_ids.add(aid.casefold())
            scale=o.matrix_world.decompose()[2]
            if any(abs(float(x)-1.0)>1e-6 for x in scale):errs.append(f'{o.name}: Native EDF6 props do not support scaling; world scale must remain 1,1,1.')
        for o in native_v2:
            p=o.edf6_map;key=(p.native_v2_profile_key or '').strip()
            if key not in pm.NATIVE_PROP_V2_PROFILES:errs.append(f'{o.name}: unsupported Native-Reuse V2 profile {key!r}.');continue
            aid=pm.native_prop_v2_asset_id(key);derived_ids.add(aid.casefold())
            scale=o.matrix_world.decompose()[2]
            if any(abs(float(x)-1.0)>1e-6 for x in scale):errs.append(f'{o.name}: Native-Reuse V2 props do not support scaling; world scale must remain 1,1,1.')
        authored_cf=set(ids)
        for aid in sorted(derived_ids & authored_cf):errs.append(f'Native prop derived asset ID {aid!r} conflicts with an authored Asset ID; rename the authored asset.')
        if native_v1:
            if not s.native_cache_dir:
                errs.append('Native Prop Cache (V1) is not set; choose the user-local derived cache folder containing NATIVE_PROP_CACHE.json.')
            else:
                cp=Path(bpy.path.abspath(s.native_cache_dir)).expanduser()
                if not (cp/'NATIVE_PROP_CACHE.json').is_file():errs.append(f'Native Prop Cache (V1) does not contain NATIVE_PROP_CACHE.json: {s.native_cache_dir}')
                else:infos.append('Native Props V1: retained runtime-qualified mixed product path; payload comes from the configured user-local cache.')
        if native_v2:
            if not s.native_cache_v2_dir:
                errs.append('Native Prop Cache V2 is not set; choose the user-local cache folder containing NATIVE_PROP_CACHE_V2.json.')
            else:
                cp=Path(bpy.path.abspath(s.native_cache_v2_dir)).expanduser()
                if not (cp/'NATIVE_PROP_CACHE_V2.json').is_file():errs.append(f'Native Prop Cache V2 does not contain NATIVE_PROP_CACHE_V2.json: {s.native_cache_v2_dir}')
                else:infos.append('Native-Reuse V2: FIX4 profile contracts are runtime-qualified; exact ordinary Blender product bytes remain the next EDF6 smoke gate.')

    mat_users={}
    for o in authored:
        if o.edf6_map.backend=='FMEP':continue
        slots=[m for m in o.data.materials]
        if len(slots)>1:
            mats=[m for m in slots if m is not None]
        else:
            mat=o.edf6_map.edf_material
            if mat is None and slots:mat=slots[0]
            mats=[mat] if mat is not None else []
            if not mats:errs.append(f'{o.name}: EDF6 Material is not assigned.')
        for mat in mats:
            mat_users.setdefault(mat,[]).append(o)

    seen=set()
    for mat,users in mat_users.items():
        m=mat.edf6_map
        if not m.enabled:
            for o in users:errs.append(f'{o.name}: assigned material {mat.name!r} is not enabled as EDF6 material.')
            continue
        if mat.name in seen:continue
        seen.add(mat.name)
        if not m.material_id.strip():errs.append(f'{mat.name}: Material ID is empty.')
        req=[('Base Color',m.albedo_source,m.albedo_resource),('Normal',m.normal_source,m.normal_resource),('Packed RMO' if m.kind!='STATIC_OPAQUE' else 'Legacy Mask',m.third_source,m.third_resource)]
        if m.kind=='TERRAIN_PBR_3UV':
            req += [('Occlusion',m.occlusion_source,m.occlusion_resource),('Macro / Dirt',m.dirt_source,m.dirt_resource)]
        for label,path,res in req:
            if not path:errs.append(f'{mat.name}: {label} DDS source is not set.')
            else:
                p=Path(bpy.path.abspath(path)).expanduser()
                if not p.is_file():errs.append(f'{mat.name}: {label} source not found: {path}')
                elif p.suffix.casefold()!='.dds':errs.append(f'{mat.name}: {label} source is {p.suffix or "extensionless"}; build accepts real DDS source files only.')
            if not res.lower().endswith('.dds') or '/' in res or '\\' in res:errs.append(f'{mat.name}: {label} resource must be a DDS basename.')
        if m.kind=='ARTIST_RMO':
            infos.append(f'{mat.name}: Standard PBR (Static) uses the runtime-qualified static PBR backend profile.')
        elif m.kind=='TERRAIN_PBR_3UV':
            infos.append(f'{mat.name}: Terrain PBR (3 UV) authoring contract selected; current Build_Basic_NC path is runtime-qualified.')
            for o2 in users:
                names=[u.name for u in o2.data.uv_layers]
                expected=['UV0_BASE','UV1_OCCLUSION','UV2_MACRO']
                if len(names)<3:errs.append(f'{o2.name}: Terrain PBR (3 UV) requires three UV sets.')
                elif names[:3]!=expected:errs.append(f'{o2.name}: first three UV sets must be {expected!r}; got {names[:3]!r}.')
            infos.append(f'{mat.name}: Terrain PBR (3 UV) normal Build path is enabled and runtime-qualified.')
        if m.kind in {'ARTIST_RMO','TERRAIN_PBR_3UV'} and m.normal_convention=='UNKNOWN':warns.append(f'{mat.name}: normal map convention is not declared; set DirectX/-Y or OpenGL/+Y for art handoff clarity.')
    return {'status':'PASS' if not errs else 'FAIL','errors':errs,'warnings':warns,'info':infos}
