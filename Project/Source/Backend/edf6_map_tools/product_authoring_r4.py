from __future__ import annotations
# EDF6_MAP_STUDIO_PRODUCT_AUTHORING_R4
import json, math, re, time
from pathlib import Path
import bpy
from bpy.props import BoolProperty,EnumProperty,FloatProperty,IntProperty
from bpy.types import Operator,Panel
from bpy_extras import view3d_utils
from .material_nodes import ensure_standard_pbr_nodes,ensure_terrain_pbr_nodes,sync_edf6_material_from_nodes
from .terrain_paint_brush_core import apply_brush
from .static_scatter import expand_spec,SCHEMA as SCATTER_SCHEMA

_SOURCE_COMPILER_CAP=None

SLOTS=(
 ('ALBEDO','Base Color','Project-owned base-color paint image'),
 ('NORMAL','Normal','Project-owned tangent-space normal paint image'),
 ('RMO','RMO','Packed Roughness/Metallic/AO paint image'),
 ('OCCLUSION','Occlusion','Terrain UV1 occlusion paint image'),
 ('DIRT','Macro / Dirt','Terrain UV2 macro/dirt paint image'),
)


def _active_material(context):
    o=getattr(context,'object',None)
    if o is not None:
        m=getattr(o,'active_material',None)
        if m is not None:return m
        p=getattr(o,'edf6_map',None);m=getattr(p,'edf_material',None) if p is not None else None
        if m is not None:return m
    return getattr(context,'material',None)


def _project_root(context)->Path:
    st=context.scene.edf6_map;raw=bpy.path.abspath(st.project_dir) if st.project_dir else ''
    if not raw:raise ValueError('Set Project Folder first')
    p=Path(raw).expanduser().resolve();p.mkdir(parents=True,exist_ok=True);return p


def _safe(s:str)->str:
    return re.sub(r'[^A-Za-z0-9_.-]+','_',str(s)).strip('._-').lower() or 'material'


def _slot_node(mat,slot):
    d=ensure_terrain_pbr_nodes(mat) if getattr(mat.edf6_map,'kind','')=='TERRAIN_PBR_3UV' else ensure_standard_pbr_nodes(mat)
    return {'ALBEDO':d.get('albedo'),'NORMAL':d.get('normal'),'RMO':d.get('rmo'),'OCCLUSION':d.get('occlusion'),'DIRT':d.get('dirt')}.get(slot)


def _slot_color(slot):
    return {'ALBEDO':(0.5,0.5,0.5,1.0),'NORMAL':(0.5,0.5,1.0,1.0),'RMO':(0.5,0.0,1.0,1.0),'OCCLUSION':(1.0,1.0,1.0,1.0),'DIRT':(0.5,0.5,0.5,1.0)}[slot]


def _source_compiler_present(core:Path)->bool:
    """Exact capability probe. Do not infer support from unrelated PNG/DXT1 code."""
    global _SOURCE_COMPILER_CAP
    if _SOURCE_COMPILER_CAP is not None:return bool(_SOURCE_COMPILER_CAP)
    p=core/'source_texture_v1_recovered.py'
    ok=False
    if p.is_file():
        try:
            t=p.read_text(encoding='utf-8-sig')
            ok=('# EDF6_MAP_STUDIO_SOURCE_TEXTURE_V1_RECOVERED_R1' in t and 'def compile_source(' in t and 'def decode_source(' in t and 'def validate_image(' in t)
        except Exception:ok=False
    _SOURCE_COMPILER_CAP=ok
    return ok


def _ensure_paint_image(context,mat,slot,width,height):
    root=_project_root(context);mid=_safe(getattr(mat.edf6_map,'material_id','') or mat.name);folder=root/'SourceTextures'/mid;folder.mkdir(parents=True,exist_ok=True)
    stem={'ALBEDO':'albedo','NORMAL':'normal','RMO':'rmo','OCCLUSION':'occlusion','DIRT':'dirt'}[slot];path=folder/(stem+'.png')
    name=f'EDF6::{mid}::{stem}'
    img=bpy.data.images.get(name)
    if img is None:
        img=bpy.data.images.new(name,width=int(width),height=int(height),alpha=True,float_buffer=False)
        img.generated_color=_slot_color(slot)
    elif tuple(img.size)!=(int(width),int(height)):
        raise ValueError(f'Existing paint image {name!r} is {img.size[0]}x{img.size[1]}; choose matching size or remove it explicitly')
    img.filepath_raw=str(path);img.file_format='PNG';img['edf6_project_texture']=True;img['edf6_material_id']=mid;img['edf6_slot']=slot
    if not path.exists():img.save()
    node=_slot_node(mat,slot)
    if node is None:raise ValueError(f'{slot}: this material type does not expose that texture slot')
    node.image=img
    if slot in {'NORMAL','RMO','OCCLUSION'}:
        try:img.colorspace_settings.name='Non-Color'
        except Exception:pass
    sync_edf6_material_from_nodes(mat)
    return img,path


class EDF6_OT_r4_create_paint_image(Operator):
    bl_idname='edf6.r4_create_paint_image';bl_label='Create Project Paint Image';bl_options={'REGISTER','UNDO'}
    slot:EnumProperty(name='Slot',items=SLOTS,default='ALBEDO')
    size:IntProperty(name='Size',default=1024,min=32,max=4096)
    def execute(self,context):
        try:
            mat=_active_material(context)
            if mat is None:raise ValueError('Select an object with an active material')
            if self.size&(self.size-1):raise ValueError('Paint image size must be a power of two')
            img,path=_ensure_paint_image(context,mat,self.slot,self.size,self.size)
            self.report({'INFO'},f'{self.slot} paint image ready: {path}')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_r4_save_paint_images(Operator):
    bl_idname='edf6.r4_save_paint_images';bl_label='Save EDF6 Paint Images';bl_options={'REGISTER'}
    def execute(self,context):
        try:
            root=_project_root(context);saved=0
            for img in bpy.data.images:
                if not bool(img.get('edf6_project_texture',False)):continue
                p=Path(bpy.path.abspath(img.filepath_raw)).expanduser().resolve()
                try:p.relative_to(root)
                except ValueError:raise ValueError(f'Project paint image escapes Project Folder: {p}')
                p.parent.mkdir(parents=True,exist_ok=True);img.file_format='PNG';img.save();saved+=1
            mat=_active_material(context)
            if mat is not None:sync_edf6_material_from_nodes(mat)
            context.scene['edf6_r4_texture_paint_status']=json.dumps({'status':'PASS','saved':saved,'project_root':str(root)},sort_keys=True)
            self.report({'INFO'},f'Saved {saved} project-owned paint image(s)')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_r4_validate_paint_sources(Operator):
    bl_idname='edf6.r4_validate_paint_sources';bl_label='Validate Paint Sources';bl_options={'REGISTER'}
    def execute(self,context):
        try:
            root=_project_root(context);rows=[]
            for img in bpy.data.images:
                if not bool(img.get('edf6_project_texture',False)):continue
                p=Path(bpy.path.abspath(img.filepath_raw)).expanduser().resolve();inside=True
                try:p.relative_to(root)
                except ValueError:inside=False
                w,h=map(int,img.size);pot=(w>0 and h>0 and not(w&(w-1)) and not(h&(h-1)))
                ok=inside and p.suffix.casefold() in {'.png','.tga'} and 32<=w<=4096 and 32<=h<=4096 and pot and p.is_file()
                rows.append({'image':img.name,'path':str(p),'size':[w,h],'inside_project':inside,'saved':p.is_file(),'status':'PASS' if ok else 'FAIL'})
            core=Path(__file__).resolve().parent;cap=_source_compiler_present(core)
            status='PASS' if rows and all(r['status']=='PASS' for r in rows) else 'FAIL'
            rep={'schema':'EDF6_MAP_STUDIO_TEXTURE_PAINT_R4','status':status,'images':rows,'source_compiler_detected':cap}
            context.scene['edf6_r4_texture_paint_status']=json.dumps(rep,sort_keys=True)
            if status!='PASS':raise ValueError('One or more project paint images are missing/invalid; see panel status')
            self.report({'INFO'},f'{len(rows)} paint source(s) valid; source compiler '+('detected' if cap else 'not detected in this shared-core tree'))
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


def _field_target(context):
    o=getattr(context,'object',None)
    if o is None or getattr(o,'edf6_map',None) is None:raise ValueError('Select an EDF6 Field Terrain object')
    p=o.edf6_map
    if getattr(p,'backend','')!='FMEP' or getattr(p,'fmep_material_profile','')!='PLANAR_PAINT':raise ValueError('Selected object must use Experimental Field Terrain > Planar Paint')
    if not getattr(p,'fmep_paint_layers',None) or len(p.fmep_paint_layers)<1:raise ValueError('Initialize the Field Terrain Paint Profile first')
    expected=(int(p.fmep_paint_divide_x)+1)*(int(p.fmep_paint_divide_z)+1)
    if len(p.fmep_paint_points)!=expected:raise ValueError('Paint grid cardinality mismatch; use Rebuild / Resize first')
    return o,p


def _paint_at(p,edf_x,edf_z,erase=False):
    pts=[tuple(float(x) for x in q.weights) for q in p.fmep_paint_points]
    new,touched=apply_brush(pts,int(p.fmep_paint_divide_x),int(p.fmep_paint_divide_z),(float(p.fmep_paint_origin_x),float(p.fmep_paint_origin_z)),(float(p.fmep_paint_cell_x),float(p.fmep_paint_cell_z)),len(p.fmep_paint_layers),int(p.fmep_paint_layer_index),(float(edf_x),float(edf_z)),float(getattr(p,'r4_brush_radius',10.0)),float(getattr(p,'r4_brush_strength',0.35)),bool(erase))
    for q,w in zip(p.fmep_paint_points,new):q.weights=tuple(list(w)+[0.0]*(4-len(w)))[:4]
    return touched


class EDF6_OT_r4_paint_at_cursor(Operator):
    bl_idname='edf6.r4_paint_at_cursor';bl_label='Paint at 3D Cursor';bl_options={'REGISTER','UNDO'}
    erase:BoolProperty(default=False)
    def execute(self,context):
        try:
            _o,p=_field_target(context);c=context.scene.cursor.location;t=_paint_at(p,float(c.x),-float(c.y),self.erase)
            self.report({'INFO'},f'Painted {t} lattice point(s) at 3D Cursor')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_r4_terrain_paint_brush(Operator):
    bl_idname='edf6.r4_terrain_paint_brush';bl_label='Terrain Paint Brush';bl_options={'REGISTER','UNDO','BLOCKING'}
    _painting=False
    def _hit(self,context,event):
        region=context.region;rv3d=context.region_data
        if region is None or rv3d is None:return None
        coord=(event.mouse_region_x,event.mouse_region_y)
        origin=view3d_utils.region_2d_to_origin_3d(region,rv3d,coord);direction=view3d_utils.region_2d_to_vector_3d(region,rv3d,coord)
        hit,loc,_normal,_index,obj,_matrix=context.scene.ray_cast(context.evaluated_depsgraph_get(),origin,direction,distance=1.0e7)
        return loc if hit and obj is not None else None
    def invoke(self,context,event):
        try:_field_target(context)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
        if context.area is None or context.area.type!='VIEW_3D':self.report({'ERROR'},'Start the brush from a 3D View');return {'CANCELLED'}
        context.window_manager.modal_handler_add(self);context.area.header_text_set('EDF6 Terrain Paint: LMB drag paint | Shift+LMB erase | Wheel radius | Enter/RMB finish | Esc cancel')
        return {'RUNNING_MODAL'}
    def modal(self,context,event):
        try:
            _o,p=_field_target(context)
            if event.type=='ESC':
                context.area.header_text_set(None);return {'CANCELLED'}
            if event.type in {'RET','NUMPAD_ENTER','RIGHTMOUSE'} and event.value=='PRESS':
                context.area.header_text_set(None);return {'FINISHED'}
            if event.type in {'WHEELUPMOUSE','WHEELDOWNMOUSE'} and event.value=='PRESS':
                fac=1.15 if event.type=='WHEELUPMOUSE' else 1/1.15;p.r4_brush_radius=max(0.1,min(10000.0,float(p.r4_brush_radius)*fac));context.area.tag_redraw();return {'RUNNING_MODAL'}
            if event.type=='LEFTMOUSE':
                self._painting=(event.value=='PRESS') if event.value in {'PRESS','RELEASE'} else self._painting
            if (event.type=='MOUSEMOVE' and self._painting) or (event.type=='LEFTMOUSE' and event.value=='PRESS'):
                loc=self._hit(context,event)
                if loc is not None:
                    _paint_at(p,float(loc.x),-float(loc.y),bool(event.shift));context.area.tag_redraw()
            return {'RUNNING_MODAL'}
        except Exception as e:
            try:context.area.header_text_set(None)
            except Exception:pass
            self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_OT_r4_scatter_benchmark(Operator):
    bl_idname='edf6.r4_scatter_benchmark';bl_label='Run Vegetation Capacity Benchmark';bl_options={'REGISTER'}
    count:IntProperty(name='Instances',default=5000,min=100,max=10000)
    def execute(self,context):
        try:
            size=500.0;nav={'schema':'EDF6_FRESH_NAVMESH_EDITOR_BRIDGE_REQUEST_V1','geometry':{'vertices':[[0,0,0],[size,0,0],[size,0,size],[0,0,size]],'faces':[[0,1,2],[0,2,3]],'semantic_groups':['terrain','terrain']}}
            spec={'schema':SCATTER_SCHEMA,'sets':[{'id':'r4_benchmark','asset_ref':'benchmark_asset','count':int(self.count),'seed':12345,'navigation_groups':['terrain'],'min_distance_xz':0.5,'yaw_deg':[0,360],'uniform_scale':[0.8,1.2],'surface_offset_y':0.0}]}
            t=time.perf_counter();rep=expand_spec(spec,nav);elapsed=time.perf_counter()-t;rate=rep['instance_count']/max(elapsed,1e-9)
            out={'schema':'EDF6_MAP_STUDIO_VEGETATION_BENCHMARK_R4','status':'PASS','instances':rep['instance_count'],'seconds':elapsed,'instances_per_second':rate,'placements_sha256':rep['placements_sha256'],'scope':'scatter_generation_only__not_edf6_runtime_render_perf'}
            context.scene['edf6_r4_scatter_benchmark']=json.dumps(out,sort_keys=True)
            self.report({'INFO'},f"Scatter generation: {rep['instance_count']} instances in {elapsed:.3f}s ({rate:,.0f}/s)")
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}


class EDF6_PT_r4_texture_paint(Panel):
    bl_label='Texture Paint Workflow';bl_idname='EDF6_PT_r4_texture_paint';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):return _active_material(context) is not None
    def draw(self,context):
        l=self.layout;mat=_active_material(context);mp=mat.edf6_map
        box=l.box();box.label(text='Project-owned Source Images',icon='IMAGE_DATA')
        box.label(text=f'Material: {mat.name}')
        row=box.row(align=True)
        for slot,label,_ in SLOTS[:3]:
            op=row.operator('edf6.r4_create_paint_image',text=label);op.slot=slot;op.size=1024
        if getattr(mp,'kind','')=='TERRAIN_PBR_3UV':
            row=box.row(align=True)
            for slot,label,_ in SLOTS[3:]:op=row.operator('edf6.r4_create_paint_image',text=label);op.slot=slot;op.size=1024
        row=box.row(align=True);row.operator('edf6.r4_save_paint_images',text='Save Paint Images',icon='FILE_TICK');row.operator('edf6.r4_validate_paint_sources',text='Validate Sources',icon='CHECKMARK')
        box.label(text='Images live under Project/SourceTextures and remain ordinary PNG authoring files.',icon='INFO')
        cap=_source_compiler_present(Path(__file__).resolve().parent)
        box.label(text='Runtime-qualified PNG/TGA compiler detected in this tree.' if cap else 'Source-image compiler integration is not present in this preserved core; DDS build path remains authoritative.',icon='CHECKMARK' if cap else 'ERROR')
        raw=context.scene.get('edf6_r4_texture_paint_status','')
        if raw:
            try:
                r=json.loads(raw);box.label(text='Last source validation: '+r.get('status','?'),icon='CHECKMARK' if r.get('status')=='PASS' else 'ERROR')
            except Exception:pass


class EDF6_PT_r4_field_brush(Panel):
    bl_label='Field Terrain Brush';bl_idname='EDF6_PT_r4_field_brush';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_field_terrain_setup';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        o=getattr(context,'object',None);p=getattr(o,'edf6_map',None) if o is not None else None
        return p is not None and getattr(p,'backend','')=='FMEP' and getattr(p,'fmep_material_profile','')=='PLANAR_PAINT'
    def draw(self,context):
        l=self.layout;p=context.object.edf6_map
        if not p.fmep_paint_layers:l.operator('edf6.paint_initialize',text='Initialize Paint Profile',icon='ADD');return
        l.prop(p,'fmep_paint_layer_index',text='Active Layer Index');idx=min(int(p.fmep_paint_layer_index),len(p.fmep_paint_layers)-1);l.label(text='Layer: '+p.fmep_paint_layers[idx].layer_id,icon='MATERIAL')
        l.prop(p,'r4_brush_radius',text='Radius (m)');l.prop(p,'r4_brush_strength',text='Strength')
        l.operator('edf6.r4_terrain_paint_brush',text='Start 3D Paint Brush',icon='BRUSH_DATA')
        row=l.row(align=True);op=row.operator('edf6.r4_paint_at_cursor',text='Paint at Cursor');op.erase=False;op=row.operator('edf6.r4_paint_at_cursor',text='Erase at Cursor');op.erase=True
        l.label(text='Brush edits the existing EDF6_FIELD_TERRAIN_PAINT_V1 lattice; backend schema is unchanged.',icon='INFO')
        l.label(text='Projected terrain material runtime qualification is still pending.',icon='ERROR')


class EDF6_PT_r4_vegetation_perf(Panel):
    bl_label='Vegetation Capacity';bl_idname='EDF6_PT_r4_vegetation_perf';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_static_scatter';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;op=l.operator('edf6.r4_scatter_benchmark',text='Benchmark 5,000 Placements',icon='TIME');op.count=5000
        raw=context.scene.get('edf6_r4_scatter_benchmark','')
        if raw:
            try:
                r=json.loads(raw);l.label(text=f"{r.get('instances',0):,} placements / {r.get('seconds',0):.3f}s",icon='CHECKMARK');l.label(text=f"{r.get('instances_per_second',0):,.0f} placements/s")
            except Exception:pass
        l.label(text='Measures deterministic authoring expansion only, not EDF6 render/runtime FPS.',icon='INFO')


CLASSES=(EDF6_OT_r4_create_paint_image,EDF6_OT_r4_save_paint_images,EDF6_OT_r4_validate_paint_sources,EDF6_OT_r4_paint_at_cursor,EDF6_OT_r4_terrain_paint_brush,EDF6_OT_r4_scatter_benchmark,EDF6_PT_r4_texture_paint,EDF6_PT_r4_field_brush,EDF6_PT_r4_vegetation_perf)


def register():
    # Properties live on the existing shared Object PropertyGroup so both standalone and plugin see identical state.
    PG=getattr(bpy.types,'EDF6ObjectSettings',None)
    if PG is None:
        try:from .properties import EDF6ObjectSettings as PG
        except Exception:PG=None
    if PG is not None:
        if not hasattr(PG,'r4_brush_radius'):PG.r4_brush_radius=FloatProperty(name='Brush Radius',default=10.0,min=0.1,max=10000.0)
        if not hasattr(PG,'r4_brush_strength'):PG.r4_brush_strength=FloatProperty(name='Brush Strength',default=0.35,min=0.0,max=1.0)
    for c in CLASSES:
        try:bpy.utils.register_class(c)
        except ValueError:pass


def unregister():
    for c in reversed(CLASSES):
        try:bpy.utils.unregister_class(c)
        except Exception:pass
    PG=getattr(bpy.types,'EDF6ObjectSettings',None)
    if PG is not None:
        for name in ('r4_brush_strength','r4_brush_radius'):
            if hasattr(PG,name):delattr(PG,name)
