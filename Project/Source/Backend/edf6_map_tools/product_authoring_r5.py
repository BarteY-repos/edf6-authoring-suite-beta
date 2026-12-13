from __future__ import annotations
# EDF6_MAP_STUDIO_PRODUCT_AUTHORING_R5
import json,re
from pathlib import Path
import bpy
from bpy.types import Operator,Panel
from .material_nodes import discover_texture_nodes,sync_edf6_material_from_nodes
from .source_texture_v1_recovered import compile_source,decode_source,validate_image,SourceTextureError

_SLOT_SPEC=(
    ('ALBEDO','albedo_source','albedo_resource','color'),
    ('NORMAL','normal_source','normal_resource','normal'),
    ('RMO','third_source','third_resource','mask'),
    ('OCCLUSION','occlusion_source','occlusion_resource','mask'),
    ('DIRT','dirt_source','dirt_resource','color'),
)

def _project_root(context)->Path:
    raw=bpy.path.abspath(context.scene.edf6_map.project_dir) if context.scene.edf6_map.project_dir else ''
    if not raw:raise ValueError('Set Project Folder first')
    p=Path(raw).expanduser().resolve();p.mkdir(parents=True,exist_ok=True);return p

def _safe(s:str)->str:
    return re.sub(r'[^A-Za-z0-9_.-]+','_',str(s)).strip('._-').lower() or 'material'

def _inside(path:Path,root:Path)->bool:
    try:path.relative_to(root);return True
    except ValueError:return False

def _source_path(raw:str)->Path|None:
    if not str(raw or '').strip():return None
    return Path(bpy.path.abspath(raw)).expanduser().resolve()

def _image_slot_source(mat,slot:str)->Path|None:
    found=discover_texture_nodes(mat)
    key={'ALBEDO':'albedo','NORMAL':'normal','RMO':'rmo','OCCLUSION':'occlusion','DIRT':'dirt'}[slot]
    node=found.get(key);img=getattr(node,'image',None) if node is not None else None
    if img is None:return None
    raw=getattr(img,'filepath_raw','') or getattr(img,'filepath','') or ''
    return _source_path(raw)

def _compile_material_sources(context,mat,root:Path,rows:list):
    mp=mat.edf6_map
    if not getattr(mp,'enabled',False):return 0
    # Node images are source authority for normal R5 authoring; sync may temporarily
    # place PNG/TGA paths into the legacy DDS fields, which are replaced below by
    # deterministic compiled DDS paths before the frozen exporter runs.
    if getattr(mat,'use_nodes',False):
        try:sync_edf6_material_from_nodes(mat)
        except Exception:pass
    mid=_safe(getattr(mp,'material_id','') or mat.name)
    out_dir=root/'.edf6_map_tools'/'compiled_source_textures'/mid
    compiled=0
    is_terrain=getattr(mp,'kind','')=='TERRAIN_PBR_3UV'
    for slot,src_attr,res_attr,role in _SLOT_SPEC:
        if slot in {'OCCLUSION','DIRT'} and not is_terrain:continue
        raw=getattr(mp,src_attr,'')
        src=_source_path(raw)
        node_src=_image_slot_source(mat,slot)
        # Prefer an assigned node source when it is PNG/TGA; this is what R4 paint creates.
        if node_src is not None and node_src.suffix.casefold() in {'.png','.tga'}:src=node_src
        if src is None:continue
        ext=src.suffix.casefold()
        if ext=='.dds':
            rows.append({'material':mid,'slot':slot,'source':str(src),'status':'EXISTING_DDS'})
            continue
        if ext not in {'.png','.tga'}:
            raise ValueError(f'{mat.name} {slot}: source must be DDS, PNG or TGA: {src}')
        if not src.is_file():raise FileNotFoundError(src)
        # Normal product flow keeps editable images project-owned so portable projects
        # do not silently depend on arbitrary external image paths.
        if not _inside(src,root):
            raise ValueError(f'{mat.name} {slot}: PNG/TGA source must live inside Project Folder. Use Create Project Paint Image or copy the source into the project: {src}')
        resource=str(getattr(mp,res_attr,'') or '').strip()
        if not resource:resource=f'{mid}_{slot.lower()}.dds';setattr(mp,res_attr,resource)
        if not resource.casefold().endswith('.dds'):resource=resource+'.dds';setattr(mp,res_attr,resource)
        dst=out_dir/resource
        rep=compile_source(src,dst,role=role,allow_alpha=False)
        setattr(mp,src_attr,str(dst));compiled+=1
        rows.append({'material':mid,'slot':slot,'source':str(src),'resource':resource,'compiled':str(dst),'dds_sha256':rep['sha256'],'bytes':rep['bytes'],'mips':rep['mips'],'status':'COMPILED'})
    return compiled

def compile_scene_sources(context)->dict:
    root=_project_root(context)
    # Save tagged project images first. This keeps Texture Paint -> Build one action.
    saved=0
    for img in bpy.data.images:
        if not bool(img.get('edf6_project_texture',False)):continue
        p=_source_path(getattr(img,'filepath_raw','') or getattr(img,'filepath',''))
        if p is None:raise ValueError(f'{img.name}: project paint image has no path')
        if not _inside(p,root):raise ValueError(f'{img.name}: project paint image escapes Project Folder: {p}')
        p.parent.mkdir(parents=True,exist_ok=True);img.file_format='PNG';img.save();saved+=1
    rows=[];compiled=0;seen=set()
    # Compile only enabled EDF6 materials actually present in the file; conflicting
    # material IDs are still rejected later by the frozen exporter/project model.
    for mat in bpy.data.materials:
        if mat is None or not hasattr(mat,'edf6_map') or not mat.edf6_map.enabled:continue
        compiled+=_compile_material_sources(context,mat,root,rows);seen.add(mat.name)
    manifest={'schema':'EDF6_MAP_STUDIO_SOURCE_TEXTURE_BUILD_R5','status':'PASS','project_root':str(root),'saved_project_images':saved,'materials_seen':len(seen),'compiled_sources':compiled,'rows':rows,'contract':'RECOVERED_SOURCE_TEXTURE_V1__FROZEN_EXPORTER_UNCHANGED'}
    mpath=root/'.edf6_map_tools'/'SOURCE_TEXTURE_BUILD_R5.json';mpath.parent.mkdir(parents=True,exist_ok=True);mpath.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    context.scene['edf6_r5_source_texture_status']=json.dumps(manifest,ensure_ascii=False,sort_keys=True)
    return manifest

class EDF6_OT_r5_compile_sources(Operator):
    bl_idname='edf6.r5_compile_sources';bl_label='EDF6: Compile Source Images';bl_options={'REGISTER'}
    def execute(self,context):
        try:
            r=compile_scene_sources(context);self.report({'INFO'},f"Source images compiled: {r['compiled_sources']} ({r['saved_project_images']} paint image(s) saved)");return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_r5_build_map(Operator):
    bl_idname='edf6.r5_build_map';bl_label='EDF6: Validate & Build Map';bl_options={'REGISTER'}
    def execute(self,context):
        source_dirty_before_r5=bool(getattr(bpy.data,'is_dirty',False))
        try:compile_scene_sources(context)
        except Exception as e:self.report({'ERROR'},'Source image compile failed: '+str(e));return {'CANCELLED'}
        return bpy.ops.edf6.build_map(source_dirty_override=1 if source_dirty_before_r5 else 0)

class EDF6_OT_r5_build_and_test_map(Operator):
    bl_idname='edf6.r5_build_and_test_map';bl_label='EDF6: Build & Test Map';bl_options={'REGISTER'}
    def invoke(self,context,event):
        source_dirty_before_r5=bool(getattr(bpy.data,'is_dirty',False))
        try:compile_scene_sources(context)
        except Exception as e:self.report({'ERROR'},'Source image compile failed: '+str(e));return {'CANCELLED'}
        try:return bpy.ops.edf6.build_and_test_map('INVOKE_DEFAULT',source_dirty_override=1 if source_dirty_before_r5 else 0)
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}
    def execute(self,context):
        source_dirty_before_r5=bool(getattr(bpy.data,'is_dirty',False))
        try:compile_scene_sources(context)
        except Exception as e:self.report({'ERROR'},'Source image compile failed: '+str(e));return {'CANCELLED'}
        return bpy.ops.edf6.build_and_test_map('INVOKE_DEFAULT',source_dirty_override=1 if source_dirty_before_r5 else 0)

class EDF6_PT_r5_source_build(Panel):
    bl_label='Source Images / Build Details';bl_idname='EDF6_PT_r5_source_build';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_project';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;box=l.box();box.label(text='Source-aware Build',icon='IMAGE_DATA')
        box.label(text='PNG/TGA paint sources are compiled automatically to runtime DXT1 DDS.');box.label(text='Existing DDS sources remain supported unchanged.')
        row=box.row(align=True);row.operator('edf6.r5_compile_sources',text='Compile Sources',icon='FILE_REFRESH');row.operator('edf6.r5_build_map',text='Validate & Build',icon='PLAY')
        box.operator('edf6.r5_build_and_test_map',text='Build & Test Map',icon='PLAY')
        raw=context.scene.get('edf6_r5_source_texture_status','')
        if raw:
            try:
                r=json.loads(raw);box.label(text=f"Last compile: {r.get('compiled_sources',0)} source image(s), {r.get('saved_project_images',0)} paint image(s) saved",icon='CHECKMARK')
            except Exception:pass
        box.label(text='Opaque Source Texture V1 is runtime-qualified historically; this recovered current integration still requires one direct current-tree smoke.',icon='INFO')

CLASSES=(EDF6_OT_r5_compile_sources,EDF6_OT_r5_build_map,EDF6_OT_r5_build_and_test_map,EDF6_PT_r5_source_build)

def register():
    for c in CLASSES:
        try:bpy.utils.register_class(c)
        except ValueError:pass

def unregister():
    for c in reversed(CLASSES):
        try:bpy.utils.unregister_class(c)
        except Exception:pass
