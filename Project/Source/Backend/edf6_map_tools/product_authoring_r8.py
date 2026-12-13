from __future__ import annotations
# EDF6_MAP_STUDIO_PRODUCT_AUTHORING_R8_BUILDING_STACK_V1
# EDF6_MAP_STUDIO_R8_BUILDING_STACK_NATIVE_PRESERVATION_HF1
import math,re,uuid
import bpy
from mathutils import Matrix,Vector
from bpy.props import BoolProperty,EnumProperty,FloatProperty,IntProperty,PointerProperty
from bpy.types import Operator,Panel,PropertyGroup
from .building_stack_core import build_stack_plan

_STACK_ID='_edf6_building_stack_id'
_STACK_ROOT='_edf6_building_stack_root'
_STACK_GENERATED='_edf6_building_stack_generated'
_STACK_ROLE='_edf6_building_stack_role'
_STACK_LEVEL='_edf6_building_stack_level'
_STACK_SOURCE='_edf6_building_stack_source'
_PREFAB_KEY='_edf6_prefab_key'
_PREFAB_INSTANCE='_edf6_prefab_instance'
_PREFAB_ROOT='_edf6_prefab_root'


def _slug(v):
    s=re.sub(r'[^A-Za-z0-9_]+','_',str(v or '')).strip('_').lower()
    return s or 'building'


def _settings_for_context(context):
    obj=getattr(context,'object',None)
    if obj is not None and bool(obj.get(_STACK_ROOT,False)):
        return obj.edf6_building_stack,obj
    return context.scene.edf6_building_stack,None


def _stack_root_for_object(scene,obj):
    if obj is None:return None
    if bool(obj.get(_STACK_ROOT,False)):return obj
    sid=str(obj.get(_STACK_ID,'') or '')
    if not sid:return None
    roots=[o for o in scene.objects if bool(o.get(_STACK_ROOT,False)) and str(o.get(_STACK_ID,'') or '')==sid]
    return roots[0] if len(roots)==1 else None


def _used_prop(scene,attr):
    out=set()
    for o in scene.objects:
        p=getattr(o,'edf6_map',None)
        if p is not None:out.add(str(getattr(p,attr,'') or ''))
    return out


def _reserve_unique(used,base):
    stem=_slug(base);candidate=stem;i=2
    while candidate in used:
        candidate=f'{stem}_{i}';i+=1
    used.add(candidate);return candidate


def _unique_prefab_token(scene,key):
    used={str(o.get(_PREFAB_INSTANCE,'') or '') for o in scene.objects}
    stem=_slug(key);i=1
    while True:
        token=f'{stem}__stack_{i:04d}'
        if token not in used:return token
        i+=1


def _native_semantic_snapshot(obj):
    p=getattr(obj,'edf6_map',None)
    if p is None or not bool(getattr(p,'enabled',False)) or str(getattr(p,'role',''))!='NATIVE_PROP':return None
    return {
        'role':str(getattr(p,'role','')),
        'native_profile_id':str(getattr(p,'native_profile_id','') or ''),
        'native_catalog_id':str(getattr(p,'native_catalog_id','') or ''),
        'native_model':str(getattr(p,'native_model','') or ''),
        'asset_id':str(getattr(p,'asset_id','') or ''),
        'place_instance':bool(getattr(p,'place_instance',True)),
    }


def _assert_native_semantics_preserved(src,dup):
    expected=_native_semantic_snapshot(src)
    if expected is None:return
    actual=_native_semantic_snapshot(dup)
    if actual!=expected:
        raise ValueError(f'{src.name}: Native EDF6 identity/profile metadata changed while cloning Building Stack module')
    sc=dup.matrix_world.to_scale()
    if any(abs(abs(float(v))-1.0)>1e-6 for v in sc):
        raise ValueError(f'{src.name}: Native EDF6 Building Stack modules must keep world scale 1,1,1')


def _closure_for_prototype(scene,obj):
    if obj is None:return None,[]
    if bool(obj.get(_STACK_GENERATED,False)) or bool(obj.get(_STACK_ROOT,False)):
        raise ValueError('A Building Stack output cannot be used recursively as a prototype; detach it first')
    token=str(obj.get(_PREFAB_INSTANCE,'') or '')
    if token:
        rows=[o for o in scene.objects if str(o.get(_PREFAB_INSTANCE,'') or '')==token]
        roots=[o for o in rows if bool(o.get(_PREFAB_ROOT,False))]
        if len(roots)!=1:raise ValueError('Prototype linked-prefab metadata is corrupt')
        root=roots[0]
    else:
        root=obj;rows=[];seen=set()
        def add(o):
            if o is None or o in seen:return
            seen.add(o);rows.append(o)
            for ch in list(getattr(o,'children',[]) or []):add(ch)
            p=getattr(o,'edf6_map',None)
            col=getattr(p,'collision_object',None) if p is not None else None
            if col is not None:add(col)
        add(root)
    if not rows:raise ValueError('Prototype closure is empty')
    rowset=set(rows)
    for o in rows:
        if o.type not in {'MESH','EMPTY'}:raise ValueError(f'Unsupported prototype object type {o.type}: {o.name}')
        if getattr(o,'library',None) is not None or getattr(o,'override_library',None) is not None:
            raise ValueError(f'Linked/override-library prototype is not supported: {o.name}')
        par=getattr(o,'parent',None)
        if par is not None and par not in rowset and o is not root:raise ValueError(f'{o.name}: prototype parent escapes closure')
        p=getattr(o,'edf6_map',None);col=getattr(p,'collision_object',None) if p is not None else None
        if col is not None and col not in rowset:raise ValueError(f'{o.name}: collision object escapes prototype closure')
    return root,rows


def _clone_segment(context,stack_root,prototype,target_world,role,level):
    src_root,rows=_closure_for_prototype(context.scene,prototype);mapping={};created=[]
    target_collection=getattr(context,'collection',None) or context.scene.collection
    try:
        src_world={o:o.matrix_world.copy() for o in rows}
        for src in rows:
            dup=src.copy();target_collection.objects.link(dup);mapping[src]=dup;created.append(dup)
        for src,dup in mapping.items():
            par=getattr(src,'parent',None)
            dup.parent=mapping.get(par) if par in mapping else stack_root
            sp=getattr(src,'edf6_map',None);dp=getattr(dup,'edf6_map',None)
            if sp is not None and dp is not None:
                col=getattr(sp,'collision_object',None)
                if col in mapping:dp.collision_object=mapping[col]
                elif col is not None:raise ValueError(f'{src.name}: collision closure escaped while cloning')
        delta=target_world @ src_world[src_root].inverted()
        for src,dup in mapping.items():dup.matrix_world=delta @ src_world[src]
        for src,dup in mapping.items():_assert_native_semantics_preserved(src,dup)
        sid=str(stack_root.get(_STACK_ID,''));key=str(src_root.get(_PREFAB_KEY,'') or '')
        prefab_token=_unique_prefab_token(context.scene,key) if key else ''
        used_instances=_used_prop(context.scene,'instance_id')
        for src,dup in mapping.items():
            dup[_STACK_ID]=sid;dup[_STACK_GENERATED]=True;dup[_STACK_ROLE]=role;dup[_STACK_LEVEL]=int(level);dup[_STACK_SOURCE]=src.name
            if key:
                dup[_PREFAB_KEY]=key;dup[_PREFAB_INSTANCE]=prefab_token;dup[_PREFAB_ROOT]=bool(src is src_root)
            else:
                for k in (_PREFAB_KEY,_PREFAB_INSTANCE,_PREFAB_ROOT):
                    try:del dup[k]
                    except Exception:pass
            p=getattr(dup,'edf6_map',None)
            if p is not None and bool(getattr(p,'enabled',False)):
                base=str(getattr(p,'instance_id','') or getattr(p,'asset_id','') or dup.name)
                p.instance_id=_reserve_unique(used_instances,base)
        return mapping[src_root],created
    except Exception:
        for dup in reversed(created):
            try:bpy.data.objects.remove(dup,do_unlink=True)
            except Exception:pass
        raise


def _copy_settings(src,dst):
    for n in ('base','middle_a','middle_b','middle_c','top','levels','level_height','pattern','seed','yaw_step_degrees'):
        try:setattr(dst,n,getattr(src,n))
        except Exception:pass


def _middle_variants(s):return [o for o in (s.middle_a,s.middle_b,s.middle_c) if o is not None]


def _remove_generated(scene,stack_root):
    sid=str(stack_root.get(_STACK_ID,'') or '');rows=[o for o in list(scene.objects) if o is not stack_root and bool(o.get(_STACK_GENERATED,False)) and str(o.get(_STACK_ID,'') or '')==sid]
    for o in reversed(rows):
        try:bpy.data.objects.remove(o,do_unlink=True)
        except Exception:pass
    return len(rows)


def _build(context,stack_root,settings):
    variants=_middle_variants(settings)
    plan=build_stack_plan(levels=settings.levels,level_height=settings.level_height,has_base=settings.base is not None,middle_variants=len(variants),has_top=settings.top is not None,pattern=settings.pattern,seed=settings.seed,yaw_step_degrees=settings.yaw_step_degrees)
    prototypes=[]
    for o in [settings.base,*variants,settings.top]:
        if o is not None and o not in prototypes:prototypes.append(o)
    for p in prototypes:_closure_for_prototype(context.scene,p)
    created=[]
    try:
        for entry in plan:
            proto=settings.base if entry.role=='BASE' else settings.top if entry.role=='TOP' else variants[entry.variant]
            local=Matrix.Translation((0.0,0.0,entry.z)) @ Matrix.Rotation(math.radians(entry.yaw_degrees),4,'Z')
            _,rows=_clone_segment(context,stack_root,proto,stack_root.matrix_world @ local,entry.role,entry.level);created.extend(rows)
        stack_root['edf6_building_stack_plan_count']=len(plan)
        return plan,created
    except Exception:
        for o in reversed(created):
            try:bpy.data.objects.remove(o,do_unlink=True)
            except Exception:pass
        raise


class EDF6BuildingStackSettings(PropertyGroup):
    base:PointerProperty(name='Base',type=bpy.types.Object,description='Optional ground/base module placed at level 0')
    middle_a:PointerProperty(name='Middle A',type=bpy.types.Object,description='Primary repeatable floor/segment module')
    middle_b:PointerProperty(name='Middle B',type=bpy.types.Object,description='Optional second middle variant')
    middle_c:PointerProperty(name='Middle C',type=bpy.types.Object,description='Optional third middle variant')
    top:PointerProperty(name='Top / Roof',type=bpy.types.Object,description='Optional top/roof module placed above the last level')
    levels:IntProperty(name='Levels',default=4,min=1,max=256,description='Number of stacked building levels before the optional Top/Roof module')
    level_height:FloatProperty(name='Level Height',default=3.0,min=0.01,soft_max=20.0,unit='LENGTH',description='Vertical spacing between consecutive modules')
    pattern:EnumProperty(name='Middle Pattern',items=[('A_ONLY','A only','Use Middle A for every repeated level'),('CYCLE','Cycle A/B/C','Cycle deterministically through the configured middle variants'),('RANDOM_SEEDED','Seeded A/B/C','Deterministic seeded variation across configured middle variants')],default='A_ONLY')
    seed:IntProperty(name='Seed',default=1,min=0,max=2147483647)
    yaw_step_degrees:FloatProperty(name='Yaw per Level',default=0.0,soft_min=-180.0,soft_max=180.0,description='Optional deterministic rotation added per vertical level')


class EDF6_OT_r8_assign_selected_building_module(Operator):
    bl_idname='edf6.r8_assign_selected_building_module';bl_label='Use Active as Building Module';bl_options={'REGISTER','UNDO'}
    slot:EnumProperty(name='Slot',items=[('base','Base',''),('middle_a','Middle A',''),('middle_b','Middle B',''),('middle_c','Middle C',''),('top','Top / Roof','')],default='middle_a')
    def execute(self,context):
        obj=getattr(context,'object',None)
        if obj is None:self.report({'ERROR'},'Select a module object first');return {'CANCELLED'}
        if bool(obj.get(_STACK_GENERATED,False)) or bool(obj.get(_STACK_ROOT,False)):
            self.report({'ERROR'},'Building Stack outputs cannot be assigned recursively; detach first');return {'CANCELLED'}
        settings,root=_settings_for_context(context)
        setattr(settings,self.slot,obj)
        self.report({'INFO'},f'Assigned {obj.name} as {self.slot.replace("_"," ").title()}');return {'FINISHED'}


class EDF6_OT_r8_measure_building_level(Operator):
    bl_idname='edf6.r8_measure_building_level';bl_label='Measure Level Height';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        s,_=_settings_for_context(context);proto=s.middle_a or s.base
        if proto is None:self.report({'ERROR'},'Assign Middle A or Base first');return {'CANCELLED'}
        root,rows=_closure_for_prototype(context.scene,proto)
        meshes=[o for o in rows if o.type=='MESH']
        if not meshes:self.report({'ERROR'},'Prototype closure has no mesh geometry');return {'CANCELLED'}
        zs=[]
        for o in meshes:
            for corner in o.bound_box:zs.append((o.matrix_world @ Vector(corner)).z)
        h=max(zs)-min(zs) if zs else 0.0
        if h<=1e-5:self.report({'ERROR'},'Prototype world-space height is zero');return {'CANCELLED'}
        s.level_height=h;self.report({'INFO'},f'Level Height = {h:.3f} m');return {'FINISHED'}


class EDF6_OT_r8_create_building_stack(Operator):
    bl_idname='edf6.r8_create_building_stack';bl_label='Create Building Stack';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        s=context.scene.edf6_building_stack;root=None
        try:
            plan=build_stack_plan(levels=s.levels,level_height=s.level_height,has_base=s.base is not None,middle_variants=len(_middle_variants(s)),has_top=s.top is not None,pattern=s.pattern,seed=s.seed,yaw_step_degrees=s.yaw_step_degrees)
            root=bpy.data.objects.new(f'EDF6_BuildingStack_{len([o for o in context.scene.objects if bool(o.get(_STACK_ROOT,False))])+1:03d}',None)
            (getattr(context,'collection',None) or context.scene.collection).objects.link(root);root.empty_display_type='CUBE';root.empty_display_size=max(0.5,min(2.0,s.level_height*0.25));root.location=context.scene.cursor.location
            root[_STACK_ROOT]=True;root[_STACK_ID]=uuid.uuid4().hex;_copy_settings(s,root.edf6_building_stack)
            _build(context,root,root.edf6_building_stack)
            for o in context.selected_objects:o.select_set(False)
            root.select_set(True);context.view_layer.objects.active=root
            self.report({'INFO'},f'Building Stack created: {len(plan)} modules');return {'FINISHED'}
        except Exception as exc:
            if root is not None:
                try:_remove_generated(context.scene,root);bpy.data.objects.remove(root,do_unlink=True)
                except Exception:pass
            self.report({'ERROR'},str(exc));return {'CANCELLED'}


class EDF6_OT_r8_rebuild_building_stack(Operator):
    bl_idname='edf6.r8_rebuild_building_stack';bl_label='Rebuild Stack';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        root=_stack_root_for_object(context.scene,getattr(context,'object',None))
        if root is None:self.report({'ERROR'},'Select a Building Stack root or one of its generated modules');return {'CANCELLED'}
        original_sid=str(root.get(_STACK_ID,''))
        old=[o for o in context.scene.objects if bool(o.get(_STACK_GENERATED,False)) and str(o.get(_STACK_ID,'') or '')==original_sid]
        # Validate/build under a unique temporary stack ID. A failed rebuild must never match or delete the last-good rows.
        temp=bpy.data.objects.new(root.name+'_rebuild_tmp',None);(getattr(context,'collection',None) or context.scene.collection).objects.link(temp);temp.matrix_world=root.matrix_world.copy();temp[_STACK_ROOT]=True;temp[_STACK_ID]=uuid.uuid4().hex;_copy_settings(root.edf6_building_stack,temp.edf6_building_stack)
        try:
            plan,newrows=_build(context,temp,temp.edf6_building_stack)
            # Reparent the verified replacement first while the old stack is still intact.
            for o in newrows:
                if o.parent is temp:
                    world=o.matrix_world.copy();o.parent=root;o.matrix_world=world
            # Commit: remove the captured old rows, then transfer replacement rows to the stable stack identity.
            for o in old:
                try:bpy.data.objects.remove(o,do_unlink=True)
                except Exception:pass
            for o in newrows:o[_STACK_ID]=original_sid
            try:bpy.data.objects.remove(temp,do_unlink=True)
            except Exception:pass
            root['edf6_building_stack_plan_count']=len(plan)
            self.report({'INFO'},f'Building Stack rebuilt: {len(plan)} modules');return {'FINISHED'}
        except Exception as exc:
            try:_remove_generated(context.scene,temp);bpy.data.objects.remove(temp,do_unlink=True)
            except Exception:pass
            self.report({'ERROR'},str(exc));return {'CANCELLED'}


class EDF6_OT_r8_detach_building_stack(Operator):
    bl_idname='edf6.r8_detach_building_stack';bl_label='Detach Stack to Objects';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        root=_stack_root_for_object(context.scene,getattr(context,'object',None))
        if root is None:self.report({'ERROR'},'Select a Building Stack');return {'CANCELLED'}
        sid=str(root.get(_STACK_ID,'') or '');rows=[o for o in context.scene.objects if bool(o.get(_STACK_GENERATED,False)) and str(o.get(_STACK_ID,'') or '')==sid]
        for o in rows:
            world=o.matrix_world.copy()
            if o.parent is root:o.parent=None;o.matrix_world=world
            for k in (_STACK_ID,_STACK_GENERATED,_STACK_ROLE,_STACK_LEVEL,_STACK_SOURCE):
                try:del o[k]
                except Exception:pass
        try:bpy.data.objects.remove(root,do_unlink=True)
        except Exception:pass
        self.report({'INFO'},f'Detached {len(rows)} generated objects; linked mesh/material sharing is preserved');return {'FINISHED'}


class EDF6_OT_r8_select_building_stack_root(Operator):
    bl_idname='edf6.r8_select_building_stack_root';bl_label='Select Stack Root';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        root=_stack_root_for_object(context.scene,getattr(context,'object',None))
        if root is None:self.report({'ERROR'},'Selected object is not part of a Building Stack');return {'CANCELLED'}
        for o in context.selected_objects:o.select_set(False)
        root.select_set(True);context.view_layer.objects.active=root;return {'FINISHED'}


class EDF6_PT_r8_building_stack(Panel):
    bl_label='Building / Floor Stack';bl_idname='EDF6_PT_r8_building_stack';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;active=getattr(context,'object',None);root=_stack_root_for_object(context.scene,active)
        if root is not None and active is not root:
            box=l.box();box.label(text='Selected object belongs to a Building Stack',icon='OUTLINER_OB_GROUP_INSTANCE');box.operator('edf6.r8_select_building_stack_root',icon='RESTRICT_SELECT_OFF');return
        s=root.edf6_building_stack if root is not None else context.scene.edf6_building_stack
        box=l.box();box.label(text='Modular EDF6 building authoring',icon='MOD_ARRAY')
        row=box.row(align=True);row.prop(s,'base');op=row.operator('edf6.r8_assign_selected_building_module',text='',icon='EYEDROPPER');op.slot='base'
        row=box.row(align=True);row.prop(s,'middle_a');op=row.operator('edf6.r8_assign_selected_building_module',text='',icon='EYEDROPPER');op.slot='middle_a'
        row=box.row(align=True);row.prop(s,'middle_b');op=row.operator('edf6.r8_assign_selected_building_module',text='',icon='EYEDROPPER');op.slot='middle_b'
        row=box.row(align=True);row.prop(s,'middle_c');op=row.operator('edf6.r8_assign_selected_building_module',text='',icon='EYEDROPPER');op.slot='middle_c'
        row=box.row(align=True);row.prop(s,'top');op=row.operator('edf6.r8_assign_selected_building_module',text='',icon='EYEDROPPER');op.slot='top'
        row=box.row(align=True);row.prop(s,'levels');row.prop(s,'level_height')
        box.operator('edf6.r8_measure_building_level',text='Measure from Middle/Base',icon='DRIVER_DISTANCE')
        box.prop(s,'pattern')
        if s.pattern=='RANDOM_SEEDED':box.prop(s,'seed')
        box.prop(s,'yaw_step_degrees')
        if root is None:
            box.operator('edf6.r8_create_building_stack',text='Create Building Stack at 3D Cursor',icon='ADD')
        else:
            row=box.row(align=True);row.operator('edf6.r8_rebuild_building_stack',text='Rebuild',icon='FILE_REFRESH');row.operator('edf6.r8_detach_building_stack',text='Detach to Objects',icon='UNLINKED')
            box.label(text=f"Generated modules: {int(root.get('edf6_building_stack_plan_count',0))}",icon='INFO')
        box.label(text='Outputs ordinary authored/native instances; no new EDF6 writer semantics.',icon='CHECKMARK')
        box.label(text='Linked mesh/material data is preserved; use Make Prefab Unique when needed.',icon='LINKED')


CLASSES=(EDF6BuildingStackSettings,EDF6_OT_r8_assign_selected_building_module,EDF6_OT_r8_measure_building_level,EDF6_OT_r8_create_building_stack,EDF6_OT_r8_rebuild_building_stack,EDF6_OT_r8_detach_building_stack,EDF6_OT_r8_select_building_stack_root,EDF6_PT_r8_building_stack)

def register():
    for c in CLASSES:
        try:bpy.utils.register_class(c)
        except ValueError:pass
    bpy.types.Scene.edf6_building_stack=PointerProperty(type=EDF6BuildingStackSettings)
    bpy.types.Object.edf6_building_stack=PointerProperty(type=EDF6BuildingStackSettings)

def unregister():
    for t in (bpy.types.Object,bpy.types.Scene):
        if hasattr(t,'edf6_building_stack'):delattr(t,'edf6_building_stack')
    for c in reversed(CLASSES):
        try:bpy.utils.unregister_class(c)
        except Exception:pass
