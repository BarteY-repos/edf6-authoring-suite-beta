from __future__ import annotations
import json
import bpy
from bpy.types import Panel,UIList,Menu
from . import project_model as pm

class EDF6_PT_project(Panel):
    bl_label='EDF6 Map Project';bl_idname='EDF6_PT_project';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map'
    def draw(self,context):
        l=self.layout;s=context.scene.edf6_map
        l.operator('edf6.setup_scene',icon='SCENE_DATA')
        l.prop(s,'display_name');l.prop(s,'map_family')
        info=l.box();info.label(text='Output family: '+(s.map_family or '<invalid>'),icon='INFO');info.label(text='Weather: '+('Built-in Daylight' if s.weather_mode=='BUILTIN_DAYLIGHT' else ('Fine (Compatibility)' if s.weather_mode=='FROZEN_FINE' else s.weather_profile or 'Source-derived')))
        build=l.box();build.label(text='Build',icon='PACKAGE')
        row=build.row(align=True);row.operator('edf6.validate_scene',text='Validate',icon='CHECKMARK');row.operator('edf6.r5_build_map',text='Validate & Build',icon='PLAY')
        build.label(text='PNG/TGA/Texture Paint sources compile automatically; DDS remains supported.',icon='IMAGE_DATA')
        build.operator('edf6.open_build_folder',text='Open Build Folder',icon='FILE_FOLDER')
        test=l.box();test.label(text='Test Map',icon='PLAY');test.operator('edf6.r5_build_and_test_map',text='Build & Test Map',icon='PLAY')
        row=test.row(align=True);row.operator('edf6.check_test_map_session',text='Check Session',icon='CHECKMARK');row.operator('edf6.restore_test_map_session',text='Restore Test Session',icon='LOOP_BACK')
        test.label(text='Transactional test session; prior runtime bytes are restored after EDF6 exits.',icon='INFO')
        ws=l.box();ws.label(text='Mission Integration Outputs',icon='LINKED')
        ws.label(text='Build publishes read-only Workspace V1 for Mission Studio bundle/map binding.',icon='INFO')
        manifest=context.scene.get('edf6_last_workspace_manifest')
        if manifest:ws.label(text='Workspace V1: PASS',icon='CHECKMARK')
        raw=context.scene.get('edf6_last_map_studio_edit_handoff_status','')
        if raw:
            try:
                r=json.loads(raw);ready=bool((r.get('launch') or {}).get('ready',False));ws.label(text='Mission -> Map edit handoff: '+('READY' if ready else 'SAVE .BLEND TO ENABLE'),icon='CHECKMARK' if ready else 'INFO')
            except Exception:pass
        ws.label(text='Mission Studio owns Mission Bundles, mission membership and map selection. Map Studio does not create/select missions.',icon='INFO')


class EDF6_PT_project_paths(Panel):
    bl_label='Project Paths / Launch';bl_idname='EDF6_PT_project_paths';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_project';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;s=context.scene.edf6_map
        l.prop(s,'project_id');l.prop(s,'project_dir');l.prop(s,'build_dir')
        l.prop(s,'edf6_executable_path',text='EDF6 Executable Override')
        l.label(text='Normally leave the executable override empty and use automatic discovery.',icon='INFO')


class EDF6_PT_developer_qualification(Panel):
    bl_label='Developer / Qualification';bl_idname='EDF6_PT_developer_qualification';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;s=context.scene.edf6_map
        l.label(text='Preserved diagnostics and historical qualification tools; not required for normal authoring.',icon='EXPERIMENTAL')
        l.prop(s,'allow_experimental_fmep')
        if s.allow_experimental_fmep:l.prop(s,'fmep_sgott_path')
        dbg=l.box();dbg.label(text='Qualification Scenes',icon='TOOL_SETTINGS')
        dbg.operator('edf6.create_mapper_starter_scene',text='Create Mapper Starter Scene',icon='FILE_NEW')
        dbg.operator('edf6.create_full_mapper_debug_fixture',text='Create Full Mapper Debug Scene',icon='SCENE_DATA')
        dbg.operator('edf6.create_golden_smoke_fixture',text='Create Golden Native-like Smoke Scene',icon='SOLO_ON')
        dbg.operator('edf6.create_streaming_debug_fixture',text='Create Multi-Tile Navigation Debug Scene',icon='MOD_TRIANGULATE')
        dbg.operator('edf6.run_mapper_workflow',text='Run Full Offline Mapper Workflow',icon='PLAY')
        dbg.prop(s,'native_like_profile_required');dbg.prop(s,'runtime_test_kit_enabled');dbg.prop(s,'project_bundle_enabled')
        row=dbg.row(align=True);row.operator('edf6.validate_native_like_profile',text='Check Native-like Profile',icon='CHECKMARK');row.operator('edf6.production_readiness',text='Production Readiness',icon='INFO')
        dbg.operator('edf6.create_project_bundle',text='Create Project Bundle',icon='PACKAGE')
        kit=dbg.box();kit.label(text='Runtime Handoff Kit',icon='PACKAGE');kit.prop(s,'runtime_test_carrier_pack');kit.prop(s,'runtime_test_carrier_family');kit.prop(s,'runtime_test_carrier_profile');kit.operator('edf6.create_runtime_test_kit',text='Create Runtime Test Kit from Build',icon='PACKAGE')
        legacy=l.box();legacy.label(text='Focused Test Fixtures',icon='EXPERIMENTAL')
        legacy.operator('edf6.create_smoke_fixture',text='Standard PBR Test Fixture',icon='CUBE');legacy.operator('edf6.create_terrain_smoke_fixture',text='Terrain PBR 3-UV Test Fixture',icon='MESH_GRID');legacy.operator('edf6.create_navmesh_stress_fixture',text='Navigation Stress Fixture',icon='OUTLINER_OB_MESH')
        raw=l.box();raw.label(text='Raw Backend / Manual Deployment',icon='CONSOLE')
        row=raw.row(align=True);row.operator('edf6.export_project',text='Export Project JSON',icon='EXPORT');row.operator('edf6.backend_validate',text='Backend Validate',icon='FILE_TICK')
        raw.operator('edf6.build_map',text='Raw Frozen Build (no source compile)',icon='PLAY')
        row=raw.row(align=True);row.operator('edf6.deploy_map_build',text='Deploy MAP',icon='EXPORT');row.operator('edf6.check_map_deployment',text='Check',icon='CHECKMARK');raw.operator('edf6.restore_map_deployment',text='Restore Previous Deployment',icon='LOOP_BACK')
        raw.label(text='Use normal Build/Test above unless diagnosing the frozen backend path.',icon='INFO')


class EDF6_PT_environment(Panel):
    bl_label='Environment / Weather';bl_idname='EDF6_PT_environment';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;s=context.scene.edf6_map
        l.prop(s,'weather_mode')
        if s.weather_mode=='BUILTIN_DAYLIGHT':
            l.label(text='Source-owned default; no EDF weather payload required.',icon='CHECKMARK')
            l.label(text='Uses the runtime-positive source-weather application path.',icon='INFO')
        elif s.weather_mode=='FROZEN_FINE':
            l.label(text='Historical compatibility mode; not required for normal projects.',icon='INFO')
        else:
            l.prop(s,'weather_profile');l.prop(s,'weather_profile_json');l.prop(s,'weather_local_rmpa_json');l.prop(s,'weather_resource_rab')
            l.label(text='Source profile -> EDF6 DSGO/RMPA/MAE.',icon='INFO')
            l.label(text='Current Map Tools source-weather path: runtime-qualified.',icon='CHECKMARK')

class EDF6_PT_static_scatter(Panel):
    bl_label='Static Scatter / Foliage';bl_idname='EDF6_PT_static_scatter';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;st=context.scene.edf6_map
        l.prop(st,'static_scatter_enabled')
        l.label(text='Native-like equivalent: expands to ordinary authored-static instances.',icon='INFO')
        l.label(text='Use lightweight static assets for foliage, rocks, debris, signs, etc.',icon='CHECKMARK')
        row=l.row(align=True);row.operator('edf6.add_scatter_set',text='Add Set',icon='ADD');row.operator('edf6.remove_scatter_set',text='Remove Active',icon='REMOVE')
        if not st.static_scatter_sets:return
        for i,x in enumerate(st.static_scatter_sets):
            box=l.box();head=box.row(align=True);head.prop(x,'enabled',text='');head.prop(x,'set_id',text='Set');
            if i==st.static_scatter_index:head.label(text='Active',icon='RADIOBUT_ON')
            op=head.operator('wm.context_set_int',text='',icon='RADIOBUT_OFF');op.data_path='scene.edf6_map.static_scatter_index';op.value=i
            box.prop(x,'asset_id');box.prop(x,'count');box.prop(x,'seed');box.prop(x,'navigation_groups')
            box.prop(x,'min_distance_xz');r=box.row(align=True);r.prop(x,'yaw_min');r.prop(x,'yaw_max');r=box.row(align=True);r.prop(x,'scale_min');r.prop(x,'scale_max');box.prop(x,'surface_offset_y');box.prop(x,'use_bounds')
            if x.use_bounds:box.prop(x,'bounds_xz')


class EDF6_PT_native_grass(Panel):
    bl_label='Native Grass Regions (Experimental)';bl_idname='EDF6_PT_native_grass';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_static_scatter';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;st=context.scene.edf6_map
        l.prop(st,'native_grass_enabled')
        if not st.native_grass_enabled:
            l.label(text='Use Static Scatter for ordinary production foliage.',icon='INFO');return
        l.prop(st,'native_grass_species');l.prop(st,'edf6_install_dir')
        l.label(text='Create mesh helper(s), Role = Ignore, then enable Native Grass Region on each.',icon='INFO')
        if st.native_grass_species=='sk_grassleaf504a':l.label(text='504A uses the exact retained Desert fixed GrassDens2Small profile.',icon='CHECKMARK')
        else:l.label(text='501A is an explicit species-substitution runtime discriminator, not native-exact region semantics.',icon='ERROR')
        l.label(text='Outside explicit region polygons no authored R53 region layer is emitted.',icon='INFO')
        l.label(text='Authored EDF6 runtime/performance acceptance remains pending.',icon='ERROR')


class EDF6_UL_native_asset_browser(UIList):
    bl_idname='EDF6_UL_native_asset_browser'
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):
        status=item.qualification_status
        ico='CHECKMARK' if status=='QUALIFIED_RUNTIME' else ('MESH_CUBE' if status=='MAP_PLACED_SELF_CONTAINED_CANDIDATE' else ('ERROR' if status=='AMBIGUOUS_PATH' else 'FILE'))
        row=layout.row(align=True);row.label(text=item.display_name or item.virtual_path,icon=ico);row.label(text=status.replace('_',' ').title())
    def filter_items(self,context,data,propname):
        items=getattr(data,propname);st=context.scene.edf6_map;q=(st.native_asset_filter or '').strip().casefold();want=st.native_asset_status_filter
        flags=[]
        for x in items:
            hay=x.search_blob or (' '.join((x.display_name,x.virtual_path,x.source_label,x.resource_kind,x.qualification_status,x.catalog_id,x.structural_profile,x.map_families))).casefold()
            ok=(not q or q in hay) and (want=='ALL' or x.qualification_status==want)
            flags.append(self.bitflag_filter_item if ok else 0)
        return flags,[]

class EDF6_PT_native_props(Panel):
    bl_label='Assets / Native Reuse';bl_idname='EDF6_PT_native_props';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;s=context.scene.edf6_map
        v2=l.box();v2.label(text='Runtime-qualified Native Props',icon='CHECKMARK');v2.prop(s,'native_cache_v2_dir')
        if s.native_cache_v2_dir:v2.label(text='User-local V2 cache configured; native EDF6 payload is not bundled.',icon='CHECKMARK')
        else:v2.label(text='Set Native Prop Cache V2 to place the qualified V26.5 profiles.',icon='INFO')
        for key,meta in pm.NATIVE_PROP_V2_PROFILES.items():
            op=v2.operator('edf6.add_native_prop_v2',text=meta['display_name'],icon='CUBE');op.profile_key=key
        v2.label(text='Place, move and rotate normally. Native prop scale must remain 1,1,1.',icon='INFO')
        v2.label(text='Player collision/physics are runtime-positive for this bounded catalog.',icon='CHECKMARK')
        l.label(text='Use the discovery section only when qualifying additional assets from your own EDF6 install.',icon='INFO')


class EDF6_PT_native_asset_discovery(Panel):
    bl_label='Native Asset Discovery / Qualification';bl_idname='EDF6_PT_native_asset_discovery';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_native_props';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;s=context.scene.edf6_map
        l.label(text='Advanced: indexes the local EDF6 installation read-only; candidates are not auto-promoted.',icon='EXPERIMENTAL')
        l.prop(s,'edf6_install_dir')
        row=l.row(align=True);op=row.operator('edf6.refresh_native_asset_index',text='Build / Refresh Index',icon='FILE_REFRESH');op.force_index=False;op=row.operator('edf6.refresh_native_asset_index',text='Force Reindex',icon='RECOVER_LAST');op.force_index=True
        l.prop(s,'native_asset_filter');l.prop(s,'native_asset_status_filter')
        l.template_list('EDF6_UL_native_asset_browser','',s,'native_asset_browser_items',s,'native_asset_browser_index',rows=7)
        if s.native_asset_browser_items and 0<=s.native_asset_browser_index<len(s.native_asset_browser_items):
            it=s.native_asset_browser_items[s.native_asset_browser_index];info=l.box();info.label(text=it.display_name or '<unnamed>');info.label(text='Status: '+it.qualification_status,icon='CHECKMARK' if it.placeable else 'INFO')
            if it.virtual_path:info.label(text=it.virtual_path)
            if it.source_label:info.label(text='Source: '+it.source_label)
            if it.placement_count:info.label(text=f'Native placements: {it.placement_count}')
            if it.map_families:info.label(text='Maps: '+it.map_families)
            if it.structural_profile:info.label(text='Profile: '+it.structural_profile)
            if it.qualification_status in {'MAP_PLACED_SELF_CONTAINED_CANDIDATE','QUALIFIED_RUNTIME'}:
                info.operator('edf6.analyze_selected_native_candidate',text='Analyze Candidate Closure',icon='VIEWZOOM')
                info.operator('edf6.prepare_selected_native_v2',text='Prepare / Refresh Native-Reuse V2 Profile',icon='PACKAGE')
            if it.closure_status:
                info.label(text='Closure: '+it.closure_status,icon='CHECKMARK' if it.closure_complete else 'ERROR')
                if it.closure_report_path:info.label(text='Report: '+it.closure_report_path,icon='FILE_TICK')
            if it.placeable:info.operator('edf6.add_selected_native_asset',text='Add Selected Qualified Native Prop',icon='ADD')
            elif it.resource_kind=='object_sgo':info.operator('edf6.inspect_selected_native_asset',text='Read-only Inspect Resource',icon='VIEWZOOM')
        l.operator('edf6.export_native_asset_census',text='Export Portable Census',icon='EXPORT')
        if s.native_cache_dir and s.edf6_install_dir:l.operator('edf6.prepare_golden_native_v2_cache',text='Prepare Golden V2 Cache (3 Props)',icon='PACKAGE')
        if context.scene.get('edf6_native_asset_census_path'):l.label(text='Census: '+str(context.scene.get('edf6_native_asset_census_path')),icon='FILE_TICK')
        l.label(text='Closure Complete are offline structural evidence only; Add remains locked.',icon='LOCKED')


class EDF6_PT_native_v1_compat(Panel):
    bl_label='Retained Native-Reuse V1 Compatibility';bl_idname='EDF6_PT_native_v1_compat';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_native_props';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;s=context.scene.edf6_map
        l.prop(s,'native_cache_dir')
        if s.native_cache_dir:l.label(text='User-local V1 qualified-prop cache configured.',icon='CHECKMARK')
        else:l.label(text='Set only for older projects using the retained V1 catalog.',icon='INFO')
        for cid,meta in pm.NATIVE_PROP_CATALOG.items():
            op=l.operator('edf6.add_native_prop',text=meta['display_name'],icon='CUBE');op.catalog_id=cid
        if s.native_cache_dir:l.operator('edf6.refresh_native_prop_previews',text='Refresh Real Geometry Previews',icon='FILE_REFRESH')
        l.label(text='Compatibility path only; prefer Native-Reuse V2 for new work.',icon='INFO')


class EDF6_PT_object(Panel):
    bl_label='Selection / EDF6 Object';bl_idname='EDF6_PT_object';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map'
    @classmethod
    def poll(cls,context):return context.object is not None
    def draw(self,context):
        l=self.layout;o=context.object;p=o.edf6_map
        head=l.row(align=True);head.label(text=o.name,icon='OBJECT_DATA');head.label(text=p.role.replace('_',' ').title())
        r=l.row(align=True);op=r.operator('edf6.mark_selected',text='Terrain');op.role='TERRAIN';op=r.operator('edf6.mark_selected',text='Static');op.role='STATIC';op=r.operator('edf6.mark_selected',text='Collision');op.role='COLLISION'
        l.prop(p,'enabled');l.prop(p,'role')
        grass=l.box();grass.prop(p,'native_grass_region_r53',text='Native Grass Region Helper')
        if p.native_grass_region_r53:
            grass.prop(p,'native_grass_region_name');grass.label(text='Helper only: Role = Ignore; outer mesh boundary becomes the grass region.',icon='INFO')
        if p.role=='NATIVE_PROP':
            l.prop(p,'native_catalog_id');l.prop(p,'instance_id');l.label(text='Asset: '+pm.native_prop_asset_id(p.native_catalog_id),icon='LINKED');l.label(text='Native geometry/material/collision come from the qualified local cache.',icon='INFO');l.label(text='Scale must remain exactly 1,1,1.',icon='ERROR')
            return
        if p.role not in {'TERRAIN','STATIC'}:return
        l.prop(p,'asset_id');l.prop(p,'place_instance')
        if p.place_instance:l.prop(p,'instance_id')
        else:l.label(text='Prototype-only asset: reusable by Static Scatter, no direct placement.',icon='INFO')
        l.prop(p,'backend')
        if p.backend=='FMEP':
            l.label(text='Configure projected Field Terrain in the contextual Field Terrain panels.',icon='INFO')
        else:
            l.prop(p,'edf_stem');l.prop(p,'bake_anchor');l.prop(p,'uv_mode')
            if p.uv_mode=='WORLD_BOX':l.prop(p,'meters_per_tile')
            slots=[m for m in o.data.materials] if o.type=='MESH' else []
            if not p.water_surface_r51:
                if len(slots)>1:l.label(text=f'{len(slots)} Blender material slots -> EDF6 submeshes',icon='MATERIAL')
                elif len(slots)==0:l.prop(p,'edf_material')
        if p.role=='TERRAIN':
            l.separator();l.prop(p,'terrain_profile');l.prop(p,'navmesh_group');l.label(text='Navigation Group is explicit; geometry/name inference is never used.',icon='INFO')


class EDF6_PT_field_terrain_setup(Panel):
    bl_label='Field Terrain (Experimental)';bl_idname='EDF6_PT_field_terrain_setup';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=context.object;return o is not None and getattr(o,'edf6_map',None) is not None and o.edf6_map.enabled and o.edf6_map.backend=='FMEP'
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map
        l.label(text='Geometry/collision path is runtime-positive; projected material rendering remains pending.',icon='ERROR')
        l.prop(p,'fmep_stem');l.prop(p,'fmep_resource_mode')
        if p.fmep_resource_mode=='RAB':l.prop(p,'fmep_resource_rab')
        else:
            l.prop(p,'fmep_color_array');l.prop(p,'fmep_color_lod_array');l.prop(p,'fmep_normal_array');l.prop(p,'fmep_normal_lod_array')
        l.prop(p,'fmep_material_profile')
        if p.fmep_material_profile=='PLANAR_PAINT':
            l.prop(p,'fmep_paint_authoring')
            if p.fmep_paint_authoring=='SIDECAR':l.prop(p,'fmep_paint_profile_json',text='Field Terrain Paint Profile JSON')
            l.label(text='Planar Paint supports the current offline-qualified 1-4 layer subset.',icon='INFO')
        l.prop(p,'bake_anchor')


class EDF6_PT_collision(Panel):
    bl_label='Collision';bl_idname='EDF6_PT_collision';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=context.object;p=getattr(o,'edf6_map',None) if o is not None else None;return p is not None and p.enabled and p.role in {'TERRAIN','STATIC'}
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map;l.prop(p,'collision_mode')
        if p.collision_mode=='OBJECT':
            l.prop(p,'collision_object');l.operator('edf6.assign_collision_from_selection',text='Assign Collision Mesh from Selection',icon='EYEDROPPER')
            l.label(text='Active = authored object; exactly one other selected mesh = collision mesh.',icon='INFO')
        row=l.row(align=True);row.operator('edf6.toggle_collision_debug',text='Toggle Debug View',icon='HIDE_OFF');row.operator('edf6.collision_audit',text='Audit',icon='CHECKMARK')
        l.label(text='Use render mesh for simple cases or a dedicated simplified collision mesh.',icon='INFO')


class EDF6_PT_water_surface(Panel):
    bl_label='Water Surface';bl_idname='EDF6_PT_water_surface';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=context.object;p=getattr(o,'edf6_map',None) if o is not None else None;return p is not None and p.enabled and p.role in {'TERRAIN','STATIC'} and p.backend!='FMEP'
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map;l.prop(p,'water_surface_r51',text='Water Surface (Runtime Pending)')
        if not p.water_surface_r51:
            l.label(text='Enable only for the bounded static Water Surface profile.',icon='INFO');return
        l.label(text='Offline-qualified static profile; EDF6 appearance/scroll/depth still requires runtime PASS.',icon='ERROR')
        src=l.box();src.label(text='Authoring Sources',icon='IMAGE_DATA');src.prop(p,'water_bubble_source',text='Bubble Source');src.prop(p,'water_bubble_lod_source',text='Bubble LOD Source');src.prop(p,'water_normal_source',text='Normal Source');src.prop(p,'water_normal_lod_source',text='Normal LOD Source')
        look=l.box();look.label(text='Common Surface Controls');look.prop(p,'water_color');look.prop(p,'water_roughness');look.prop(p,'water_metallic');look.prop(p,'water_all_scroll_angle');look.prop(p,'water_all_scroll_speed');look.prop(p,'water_all_uv_scale')
        l.label(text='Detailed shader-layer controls are kept in Water Advanced below.',icon='INFO')


class EDF6_PT_water_advanced(Panel):
    bl_label='Water Advanced';bl_idname='EDF6_PT_water_advanced';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_water_surface';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=context.object;p=getattr(o,'edf6_map',None) if o is not None else None;return p is not None and p.enabled and p.water_surface_r51 and p.backend!='FMEP'
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map
        runtime=l.box();runtime.label(text='Runtime Resource Names',icon='PACKAGE');runtime.prop(p,'water_bubble_resource',text='Bubble');runtime.prop(p,'water_normal_resource',text='Normal')
        look=l.box();look.label(text='Blend / Specular');look.prop(p,'water_specular_color');look.prop(p,'water_near_fade');look.prop(p,'water_blend_curve');look.prop(p,'water_blend_depth')
        b=l.box();b.label(text='Bubbles');b.prop(p,'water_bubble_diffuse');b.prop(p,'water_bubble_curve');b.prop(p,'water_bubble_depth');b.prop(p,'water_bubble1_scroll_speed');b.prop(p,'water_bubble1_uv_scale');b.prop(p,'water_bubble2_scroll_speed');b.prop(p,'water_bubble2_uv_scale')
        n=l.box();n.label(text='Normal Layers');n.prop(p,'water_normal1_amount');n.prop(p,'water_normal1_scroll_speed');n.prop(p,'water_normal1_uv_scale');n.prop(p,'water_normal2_amount');n.prop(p,'water_normal2_scroll_speed');n.prop(p,'water_normal2_uv_scale');n.prop(p,'water_normal3_amount');n.prop(p,'water_normal3_scroll_speed');n.prop(p,'water_normal3_uv_scale')
        l.label(text='These fields expose the bounded recovered R51 shader contract; they are not generic EDF6 water semantics.',icon='INFO')


class EDF6_PT_manual_lod(Panel):
    bl_label='Manual LOD';bl_idname='EDF6_PT_manual_lod';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=context.object;p=getattr(o,'edf6_map',None) if o is not None else None;return p is not None and p.enabled and p.role in {'TERRAIN','STATIC'} and p.backend!='FMEP'
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map;l.prop(p,'manual_lod_r60')
        if p.manual_lod_r60:l.prop(p,'manual_lod_object')
        l.operator('edf6.assign_manual_lod_from_selection',text='Assign from Selection',icon='EYEDROPPER')
        l.label(text='Active object = base; exactly one other selected mesh = reduced LOD.',icon='INFO')
        l.label(text='Bounded offline contract closed; EDF6 switching remains Runtime Pending.',icon='ERROR')


class EDF6_PT_destructible(Panel):
    bl_label='Destructible Prop';bl_idname='EDF6_PT_destructible';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=context.object;p=getattr(o,'edf6_map',None) if o is not None else None;return p is not None and p.enabled and p.role=='STATIC' and p.backend!='FMEP'
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map;l.prop(p,'destructible_prop_r60')
        if p.destructible_prop_r60:
            l.prop(p,'destroyed_object_r60');l.prop(p,'collapse_module_order_r60')
        l.operator('edf6.assign_destroyed_from_selection',text='Assign Destroyed Mesh from Selection',icon='EYEDROPPER')
        l.label(text='Active = intact prop; exactly one other selected mesh = destroyed/debris state.',icon='INFO')
        l.label(text='Fixed bounded physics profile; raw Havok internals remain intentionally hidden.',icon='INFO')
        l.label(text='Authored EDF6 runtime acceptance remains pending.',icon='ERROR')


class EDF6_PT_collapse_links(Panel):
    bl_label='Collapse Links';bl_idname='EDF6_PT_collapse_links';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=context.object;p=getattr(o,'edf6_map',None) if o is not None else None;return p is not None and p.enabled and p.role=='STATIC'
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map;l.prop(p,'collapse_object_r60')
        if not p.collapse_object_r60:
            l.label(text='Enable on a root whose direct child modules are Destructible Props.',icon='INFO');return
        l.prop(p,'collapse_group_id_r60');l.label(text='Direct child Destructible Props become ordered collapse modules.',icon='INFO')
        for i,row in enumerate(p.collapse_links_r60):
            rr=l.row(align=True);rr.prop(row,'source_object',text='A');rr.prop(row,'target_object',text='B')
        rr=l.row(align=True);rr.operator('edf6.add_collapse_link_from_selection',text='Add from Selection',icon='EYEDROPPER');rr.operator('edf6.add_collapse_link',text='',icon='ADD');rr.operator('edf6.remove_collapse_link',text='',icon='REMOVE')
        l.prop(p,'collapse_link_index_r60');l.label(text='Selection picker: active root + exactly two direct destructible children.',icon='INFO');l.label(text='Links are canonical undirected edges; raw T50 scalar is intentionally hidden.',icon='INFO');l.label(text='Authored runtime acceptance remains pending.',icon='ERROR')


class EDF6_PT_field_paint_profile(Panel):
    bl_label='Field Terrain Paint Profile';bl_idname='EDF6_PT_field_paint_profile';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_field_terrain_setup';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=context.object
        return o is not None and getattr(o,'edf6_map',None) is not None and o.edf6_map.backend=='FMEP' and o.edf6_map.fmep_material_profile=='PLANAR_PAINT'
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map
        l.prop(p,'fmep_paint_authoring')
        if p.fmep_paint_authoring=='SIDECAR':
            l.prop(p,'fmep_paint_profile_json',text='Profile JSON')
            row=l.row(align=True);row.operator('edf6.paint_import',text='Import JSON into Editor',icon='IMPORT')
            l.label(text='Advanced compatibility path; backend schema is unchanged.',icon='INFO')
            return
        if not p.fmep_paint_orientations or not p.fmep_paint_layers:
            if p.fmep_paint_profile_json:
                l.label(text='Existing JSON detected from an older project.',icon='INFO')
                l.operator('edf6.paint_import',text='Import Existing JSON into Editor',icon='IMPORT')
            l.operator('edf6.paint_initialize',text='Create New Default Paint Profile',icon='ADD')
            l.label(text='Creates Base + Detail projections, one layer and a 1x1 grid.',icon='INFO');return
        row=l.row(align=True);row.operator('edf6.paint_validate',icon='CHECKMARK');row.operator('edf6.paint_import',text='Import JSON',icon='IMPORT');row.operator('edf6.paint_export',text='Export JSON',icon='EXPORT')
        box=l.box();head=box.row(align=True);head.label(text='Projection Orientations',icon='INFO');head.operator('edf6.paint_add_orientation',text='',icon='ADD')
        for i,o in enumerate(p.fmep_paint_orientations):
            sub=box.box();r=sub.row(align=True);r.prop(o,'orientation_id',text='Name');rm=r.operator('edf6.paint_remove_orientation',text='',icon='X');rm.index=i
            sub.prop(o,'preset')
            if o.preset=='CUSTOM':sub.prop(o,'euler_deg')
            else:sub.label(text='Top-down projection (known planar preset)',icon='CHECKMARK')
            sub.prop(o,'scale_xyz');sub.prop(o,'offset_uv')
        box=l.box();head=box.row(align=True);head.label(text='Paint Layers (order = stable layer IDs)',icon='MATERIAL');head.operator('edf6.paint_add_layer',text='',icon='ADD')
        known=', '.join(x.orientation_id for x in p.fmep_paint_orientations)
        for i,layer in enumerate(p.fmep_paint_layers):
            sub=box.box();r=sub.row(align=True);r.prop(layer,'layer_id',text=f'Layer {i+1}')
            up=r.operator('edf6.paint_move_layer',text='',icon='TRIA_UP');up.index=i;up.direction=-1
            dn=r.operator('edf6.paint_move_layer',text='',icon='TRIA_DOWN');dn.index=i;dn.direction=1
            rm=r.operator('edf6.paint_remove_layer',text='',icon='X');rm.index=i
            sub.label(text='Available projections: '+known,icon='INFO')
            sub.prop(layer,'color_orientation');sub.prop(layer,'detail_orientation')
            r=sub.row(align=True);r.prop(layer,'color_slice');r.prop(layer,'detail_slice');r.prop(layer,'normal_slice')
            sub.prop(layer,'correction')
            fill=sub.operator('edf6.paint_fill_layer',text='Fill Entire Grid with This Layer');fill.index=i
        box=l.box();box.label(text='Regular X/Z Paint Grid',icon='INFO')
        r=box.row(align=True);r.prop(p,'fmep_paint_origin_x');r.prop(p,'fmep_paint_origin_z')
        r=box.row(align=True);r.prop(p,'fmep_paint_cell_x');r.prop(p,'fmep_paint_cell_z')
        r=box.row(align=True);r.prop(p,'fmep_paint_divide_x');r.prop(p,'fmep_paint_divide_z');r.operator('edf6.paint_rebuild_grid',text='Rebuild / Resize',icon='FILE_REFRESH')
        expected=(p.fmep_paint_divide_x+1)*(p.fmep_paint_divide_z+1)
        if len(p.fmep_paint_points)!=expected:
            box.label(text=f'Grid needs rebuild: {len(p.fmep_paint_points)} / {expected} lattice points.',icon='ERROR');return
        box.label(text=f'{p.fmep_paint_divide_x} x {p.fmep_paint_divide_z} cells / {expected} lattice points',icon='CHECKMARK')
        r=box.row(align=True);r.prop(p,'fmep_paint_point_x');r.prop(p,'fmep_paint_point_z')
        x=min(p.fmep_paint_point_x,p.fmep_paint_divide_x);z=min(p.fmep_paint_point_z,p.fmep_paint_divide_z);q=p.fmep_paint_points[z*(p.fmep_paint_divide_x+1)+x]
        sub=box.box();sub.label(text=f'Weights at lattice point X={x}, Z={z}')
        for i,layer in enumerate(p.fmep_paint_layers):sub.prop(q,'weights',index=i,text=layer.layer_id)
        sub.label(text='Weights are ratios; backend performs the frozen native-shaped normalization.',icon='INFO')
        l.label(text='Projected paint rendering still awaits direct EDF6 qualification.',icon='ERROR')


class EDF6_PT_terrain_tools(Panel):
    bl_label='Terrain Authoring';bl_idname='EDF6_PT_terrain_tools';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):return context.object is not None and context.object.type=='MESH'
    def draw(self,context):
        l=self.layout;o=context.object;p=o.edf6_map
        if p.backend=='FMEP':
            l.label(text='Field Terrain uses projected arrays; UV tools below target static terrain.',icon='INFO')
        else:l.label(text='Author-side checks only; no fake UVs are generated.',icon='INFO')
        if p.backend!='FMEP':l.operator('edf6.apply_terrain_uv_names')
        l.operator('edf6.terrain_audit')
        nav=l.box();nav.label(text='Navigation Preview / Runtime Build',icon='MOD_TRIANGULATE');nav.operator('edf6.navmesh_preview',icon='VIEWZOOM')
        st=context.scene.edf6_map;nav.prop(st,'navmesh_expected_components');nav.prop(st,'navmesh_require_group_connectivity');nav.prop(st,'navmesh_max_polygon_arity');nav.prop(st,'navmesh_build_mode');nav.prop(st,'runtime_move_limit_enabled');nav.prop(st,'mission_studio_boundary_margin')
        nav.label(text='Uses all enabled Terrain meshes and explicit Navigation Groups.',icon='INFO')
        slots=[m for m in o.data.materials if m is not None]
        mats=slots if len(o.data.materials)>1 else ([p.edf_material] if p.edf_material is not None else slots[:1])
        if any(m.edf6_map.kind=='TERRAIN_PBR_3UV' for m in mats):l.operator('edf6.offline_terrain_compile',icon='CHECKMARK')
        if p.collision_mode=='OBJECT' and p.collision_object is not None:l.operator('edf6.collision_audit')
        raw=context.scene.get('edf6_last_terrain_audit')
        if raw:
            try:
                r=json.loads(raw);box=l.box();box.label(text=f"Last audit: {r.get('triangles',0):,} tris / {len(r.get('uv_layers',[]))} UV")
                for x in r.get('policy',{}).get('warnings',[])[:5]:box.label(text=x[:105],icon='ERROR')
                for x in r.get('policy',{}).get('notes',[])[:4]:box.label(text=x[:105],icon='CHECKMARK')
            except Exception:pass

class EDF6_PT_material(Panel):
    bl_label='EDF6 Material';bl_idname='EDF6_PT_material';bl_space_type='PROPERTIES';bl_region_type='WINDOW';bl_context='material'
    @classmethod
    def poll(cls,context):return context.material is not None
    def draw(self,context):
        l=self.layout;m=context.material.edf6_map
        row=l.row(align=True);row.operator('edf6.setup_standard_pbr_nodes',text='Setup Standard PBR');row.operator('edf6.setup_terrain_pbr_nodes',text='Setup Terrain PBR')
        l.operator('edf6.sync_material_nodes',text='Sync from Material Nodes',icon='FILE_REFRESH');l.prop(m,'enabled')
        if not m.enabled:return
        l.prop(m,'material_id');l.prop(m,'kind');l.prop(m,'normal_convention');l.prop(m,'base_meters_per_tile')
        if m.kind=='TERRAIN_PBR_3UV':l.prop(m,'macro_meters_per_tile')
        if m.kind=='SPECIALIZED_R52':
            l.prop(m,'specialized_profile');l.label(text='Specialized native ABI: offline authority only; runtime promotion pending.',icon='ERROR')
            _slots={
             'brdf_common_clip':['Albedo (BC1 alpha)','Normal','Packed R/M'],'brdf_common_light':['Albedo','Normal','Packed R/M/Light'],'brdf_build_window':['Interior','Normal','Packed R/M','Window Frame','Window Normal'],'brdf_parallax':['Param R/M/Height','Occlusion','Dirt','Albedo','Normal'],'brdf_dirtscroll':['Occlusion','Dirt','Albedo','Normal','Param R/M/Color'],'signboard_pattern':['Switching Mask','Packed R/M/Occlusion/Light','Albedo','Normal'],'legacy_build_window_68':['Window Frame','Interior','Normal','Window Normal','Reflect/Spec'],'legacy_build_window_84':['Window Frame','Interior','Normal','Window Normal','Reflect/Spec'],'legacy_build_window_uv_swapped_68':['Window Frame','Interior','Normal','Window Normal','Reflect/Spec'],'object_glass_full_flags2':['Albedo','Normal','Reflect/Spec'],'object_glass_light_flags2':['Albedo','Normal','Reflect/Spec'],'object_glass_full_flags3':['Albedo','Normal','Reflect/Spec']}
            for i,label in enumerate(_slots[m.specialized_profile],1):
                box=l.box();box.label(text=label);box.prop(m,f'specialized_tex{i}_source',text='DDS Source');box.prop(m,f'specialized_tex{i}_resource',text='Runtime Name')
            l.prop(m,'specialized_parameters_json');l.label(text='Empty JSON = exact native-observed defaults.',icon='INFO');return
        src=l.box();src.label(text='Authoring Sources',icon='IMAGE_DATA');src.prop(m,'albedo_source',text='Base Color Source');src.prop(m,'normal_source',text='Normal Source');src.prop(m,'third_source',text='RMO / Packed Source')
        if m.kind=='TERRAIN_PBR_3UV':src.prop(m,'occlusion_source',text='Occlusion Source');src.prop(m,'dirt_source',text='Macro / Dirt Source')
        src.label(text='Use ordinary PNG/TGA project images or existing DDS. Texture Paint can create project-owned PNGs.',icon='INFO')
        l.label(text='Runtime resource naming is automatic for normal authoring; overrides are in Runtime Names below.',icon='INFO')
        if m.kind=='TERRAIN_PBR_3UV':
            l.label(text='UV0: close detail / UV1: occlusion / UV2: macro',icon='INFO');l.label(text='Runtime-qualified Terrain PBR 3-UV path.',icon='CHECKMARK')
        elif m.kind=='ARTIST_RMO':
            l.label(text='Packed RMO: R=roughness / G=metallic / B=AO',icon='INFO');l.label(text='Runtime-qualified Standard PBR profile.',icon='CHECKMARK')
        else:l.label(text='Compatibility material; prefer Standard PBR for new assets.',icon='INFO')


class EDF6_PT_material_runtime_names(Panel):
    bl_label='EDF6 Runtime Names';bl_idname='EDF6_PT_material_runtime_names';bl_space_type='PROPERTIES';bl_region_type='WINDOW';bl_context='material';bl_parent_id='EDF6_PT_material';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        if context.material is None:return False
        m=context.material.edf6_map
        return bool(m.enabled and m.kind!='SPECIALIZED_R52')
    def draw(self,context):
        l=self.layout;m=context.material.edf6_map
        l.label(text='Advanced compatibility overrides. Source images remain the normal authoring surface.',icon='INFO')
        l.prop(m,'albedo_resource',text='Base Color');l.prop(m,'normal_resource',text='Normal');l.prop(m,'third_resource',text='RMO / Packed')
        if m.kind=='TERRAIN_PBR_3UV':l.prop(m,'occlusion_resource',text='Occlusion');l.prop(m,'dirt_resource',text='Macro / Dirt')


class EDF6_MT_object_context(Menu):
    bl_label='EDF6 Map';bl_idname='EDF6_MT_object_context'
    def draw(self,context):
        l=self.layout;o=getattr(context,'object',None)
        row=l.row(align=True);op=row.operator('edf6.mark_selected',text='Terrain');op.role='TERRAIN';op=row.operator('edf6.mark_selected',text='Static');op.role='STATIC';op=row.operator('edf6.mark_selected',text='Collision');op.role='COLLISION'
        if o is None:return
        p=getattr(o,'edf6_map',None)
        if p is None:return
        l.separator()
        if p.enabled and p.role in {'TERRAIN','STATIC'}:
            l.operator('edf6.assign_collision_from_selection',text='Assign Collision Mesh from Selection',icon='EYEDROPPER')
            l.operator('edf6.assign_manual_lod_from_selection',text='Assign Manual LOD from Selection',icon='EYEDROPPER')
            l.operator('edf6.toggle_collision_debug',text='Toggle Collision Debug',icon='HIDE_OFF')
        if p.enabled and p.role=='STATIC':l.operator('edf6.assign_destroyed_from_selection',text='Assign Destroyed Mesh from Selection',icon='EYEDROPPER')
        if p.collapse_object_r60:l.operator('edf6.add_collapse_link_from_selection',text='Add Collapse Link from Selection',icon='EYEDROPPER')
        l.separator();l.operator('edf6.validate_scene',text='Validate EDF6 Map',icon='CHECKMARK')

class EDF6_PT_status(Panel):
    bl_label='EDF6 Status';bl_idname='EDF6_PT_status';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;raw=context.scene.get('edf6_last_validation')
        if raw:
            try:r=json.loads(raw);l.label(text='Validation: '+r.get('status','?'))
            except Exception:pass
        nraw=context.scene.get('edf6_last_navmesh_response','')
        if nraw:
            try:
                nr=json.loads(nraw);diag=nr.get('preview',{}).get('diagnostics',{});facts=diag.get('facts',{})
                box=l.box();box.label(text='Navigation: '+nr.get('status','?'),icon='CHECKMARK' if nr.get('status')=='PASS' else 'ERROR')
                box.label(text=f"{facts.get('components','?')} components / {facts.get('polygon_faces','?')} polygons / {facts.get('clusters','?')} clusters")
                for issue in diag.get('issues',[])[:6]:box.label(text=(issue.get('code','?')+': '+issue.get('severity','?'))[:110],icon='ERROR' if issue.get('severity')=='ERROR' else 'INFO')
            except Exception:pass
        wraw=context.scene.get('edf6_last_mapper_workflow','')
        if wraw:
            try:
                wr=json.loads(wraw);box=l.box();ok=wr.get('status','').startswith('PASS');box.label(text='Mapper Workflow: '+wr.get('status','?'),icon='CHECKMARK' if ok else 'ERROR')
                if ok:
                    nav=wr.get('runtime_navmesh') or {};box.label(text=f"{wr.get('resource_count','?')} resources / nav={nav.get('workspace_state','?')} / tiles={nav.get('tile_count','?')}")
                    if context.scene.get('edf6_last_mapper_workflow_report'):box.label(text='Report: '+context.scene.get('edf6_last_mapper_workflow_report')[-100:])
                else:
                    for st in wr.get('steps',[])[-4:]:box.label(text=(st.get('name','?')+': '+st.get('status','?'))[:110])
            except Exception:pass
        out=context.scene.get('edf6_last_backend_stdout','');err=context.scene.get('edf6_last_backend_stderr','')
        if out:
            box=l.box();box.label(text='Backend stdout (tail)')
            for line in out.splitlines()[-8:]:box.label(text=line[:110])
        if err:
            box=l.box();box.label(text='Backend stderr (tail)')
            for line in err.splitlines()[-8:]:box.label(text=line[:110])
