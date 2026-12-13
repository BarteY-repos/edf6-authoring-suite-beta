from __future__ import annotations
# EDF6_MAP_STUDIO_PRODUCT_AUTHORING_R7_HARDENED_PREFAB_V1
# EDF6_MAP_STUDIO_PRODUCT_AUTHORING_R6
import re
import bpy
from bpy.types import Operator, Panel

_PREFAB_KEY='_edf6_prefab_key'
_PREFAB_INSTANCE='_edf6_prefab_instance'
_PREFAB_ROOT='_edf6_prefab_root'
_DETACHED='_edf6_prefab_detached'
_PREFAB_KEYS=(_PREFAB_KEY,_PREFAB_INSTANCE,_PREFAB_ROOT,_DETACHED)


def _slug(value:str)->str:
    s=re.sub(r'[^A-Za-z0-9_]+','_',str(value or '')).strip('_').lower()
    return s or 'prefab'


def _unique_token(scene,key:str)->str:
    stem=_slug(key)
    used={str(o.get(_PREFAB_INSTANCE,'') or '') for o in scene.objects}
    i=1
    while True:
        token=f'{stem}__{i:04d}'
        if token not in used:return token
        i+=1


def _closure(scene,token:str):
    return [o for o in scene.objects if str(o.get(_PREFAB_INSTANCE,'') or '')==token]


def _root_for_object(scene,obj):
    token=str(obj.get(_PREFAB_INSTANCE,'') or '') if obj is not None else ''
    if not token:return None,[]
    rows=_closure(scene,token)
    roots=[o for o in rows if bool(o.get(_PREFAB_ROOT,False))]
    if len(roots)!=1:return None,rows
    return roots[0],rows


def _asset_key(obj)->str:
    p=getattr(obj,'edf6_map',None)
    aid=str(getattr(p,'asset_id','') or '').strip() if p is not None else ''
    return 'plugin:'+_slug(aid or obj.name)


def _used_prop(scene,attr:str)->set[str]:
    out=set()
    for o in scene.objects:
        p=getattr(o,'edf6_map',None)
        if p is not None:out.add(str(getattr(p,attr,'') or ''))
    return out


def _reserve_unique(used:set[str],base:str)->str:
    stem=_slug(base);candidate=stem;i=2
    while candidate in used:
        candidate=f'{stem}_{i}';i+=1
    used.add(candidate);return candidate


def _unique_prop(scene,attr:str,base:str)->str:
    return _reserve_unique(_used_prop(scene,attr),base)


def _custom_snapshot(obj):
    out={}
    for k in _PREFAB_KEYS:
        present=k in obj
        out[k]=(present,obj.get(k) if present else None)
    return out


def _restore_custom(obj,snap):
    for k,(present,value) in snap.items():
        if present:obj[k]=value
        else:
            try:del obj[k]
            except Exception:pass


def _validate_closure(scene,root,objects,existing:bool=False):
    rows=list(dict.fromkeys(objects))
    if not rows:raise ValueError('Prefab closure is empty')
    if root not in rows:raise ValueError('Active object must be inside the prefab closure')
    for o in rows:
        if o.type not in {'MESH','EMPTY'}:raise ValueError(f'Prefab closure contains unsupported object type {o.type}: {o.name}')
        if getattr(o,'library',None) is not None or getattr(o,'override_library',None) is not None:
            raise ValueError(f'Linked/override-library object is not supported: {o.name}')
        parent=getattr(o,'parent',None)
        if parent is not None and parent not in rows:raise ValueError(f'{o.name}: parent escapes prefab closure')
        p=getattr(o,'edf6_map',None)
        col=getattr(p,'collision_object',None) if p is not None else None
        if col is not None and col not in rows:raise ValueError(f'{o.name}: collision object escapes prefab closure')
    if existing:
        tokens={str(o.get(_PREFAB_INSTANCE,'') or '') for o in rows}
        keys={str(o.get(_PREFAB_KEY,'') or '') for o in rows}
        roots=[o for o in rows if bool(o.get(_PREFAB_ROOT,False))]
        if len(tokens)!=1 or '' in tokens:raise ValueError('Corrupt prefab metadata: mixed or empty instance token')
        if len(keys)!=1 or '' in keys:raise ValueError('Corrupt prefab metadata: mixed or empty prefab key')
        if len(roots)!=1 or roots[0] is not root:raise ValueError('Corrupt prefab metadata: expected exactly one root')
    return rows


def _tag_source(context,objects,root,key:str|None=None):
    rows=_validate_closure(context.scene,root,objects,existing=False)
    key=str(key or _asset_key(root));token=_unique_token(context.scene,key)
    for o in rows:
        o[_PREFAB_KEY]=key;o[_PREFAB_INSTANCE]=token;o[_PREFAB_ROOT]=bool(o is root)
        try:del o[_DETACHED]
        except Exception:pass
    return key,token


def _remove_created_objects(rows):
    for dup in reversed(list(rows)):
        try:bpy.data.objects.remove(dup,do_unlink=True)
        except Exception:pass


def _duplicate(context,root,objects,key):
    rows=_validate_closure(context.scene,root,objects,existing=bool(str(root.get(_PREFAB_INSTANCE,'') or '')))
    mapping={};created=[];target=getattr(context,'collection',None) or context.scene.collection
    try:
        for src in rows:
            dup=src.copy()  # Deliberately shares mesh/material datablocks: linked prefab semantics.
            target.objects.link(dup);mapping[src]=dup;created.append(dup)
        for src,dup in mapping.items():
            par=getattr(src,'parent',None);dup.parent=mapping.get(par) if par in mapping else None
            sp=getattr(src,'edf6_map',None);dp=getattr(dup,'edf6_map',None)
            if sp is not None and dp is not None:
                col=getattr(sp,'collision_object',None)
                if col in mapping:dp.collision_object=mapping[col]
                elif col is not None:raise ValueError(f'{src.name}: collision object escaped prefab closure during duplicate')
        dup_root=mapping[root]
        delta=context.scene.cursor.location.copy()-dup_root.matrix_world.translation
        for src,dup in mapping.items():
            if getattr(src,'parent',None) not in mapping:dup.matrix_world.translation=dup.matrix_world.translation+delta
        token=_unique_token(context.scene,key)
        used_instances=_used_prop(context.scene,'instance_id')
        for src,dup in mapping.items():
            dup[_PREFAB_KEY]=key;dup[_PREFAB_INSTANCE]=token;dup[_PREFAB_ROOT]=bool(src is root)
            try:del dup[_DETACHED]
            except Exception:pass
            p=getattr(dup,'edf6_map',None)
            if p is not None and bool(getattr(p,'enabled',False)):
                base=str(getattr(p,'instance_id','') or getattr(p,'asset_id','') or dup.name)
                p.instance_id=_reserve_unique(used_instances,base)
        for o in list(context.selected_objects):o.select_set(False)
        dup_root.select_set(True);context.view_layer.objects.active=dup_root
        return dup_root,created
    except Exception:
        _remove_created_objects(created)
        raise


def _remove_id_best_effort(block):
    if block is None or getattr(block,'users',1):return
    for name in ('materials','meshes','curves','metaballs','armatures','lattices','grease_pencils','pointclouds','volumes'):
        coll=getattr(bpy.data,name,None)
        if coll is None:continue
        try:
            if block in coll:coll.remove(block)
            return
        except Exception:continue


class EDF6_OT_r6_duplicate_linked_prefab(Operator):
    bl_idname='edf6.r6_duplicate_linked_prefab';bl_label='Create / Duplicate Linked Prefab';bl_options={'REGISTER','UNDO'}
    bl_description='Turn the current selected closure into a linked prefab source if needed, then place a linked instance at the 3D cursor'
    def execute(self,context):
        root=getattr(context,'object',None)
        if root is None:
            self.report({'ERROR'},'Select the prefab objects and make the intended root active');return {'CANCELLED'}
        created=[];source_snap={}
        try:
            token=str(root.get(_PREFAB_INSTANCE,'') or '')
            existing_root,objects=_root_for_object(context.scene,root)
            if token and (existing_root is None or not objects):
                raise ValueError('Corrupt prefab metadata on selected object; refusing to retag implicitly')
            if existing_root is not None and objects:
                root=existing_root;objects=_validate_closure(context.scene,root,objects,existing=True);key=str(root.get(_PREFAB_KEY,'') or '')
                new_root,created=_duplicate(context,root,objects,key)
            else:
                objects=_validate_closure(context.scene,root,list(context.selected_objects),existing=False)
                key=_asset_key(root);source_snap={o:_custom_snapshot(o) for o in objects}
                new_root,created=_duplicate(context,root,objects,key)
                try:_tag_source(context,objects,root,key)
                except Exception:
                    _remove_created_objects(created)
                    for o,snap in source_snap.items():_restore_custom(o,snap)
                    raise
            self.report({'INFO'},f'Linked prefab instance placed: {new_root.name}');return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}


class EDF6_OT_r6_make_prefab_unique(Operator):
    bl_idname='edf6.r6_make_prefab_unique';bl_label='Make Prefab Unique';bl_options={'REGISTER','UNDO'}
    bl_description='Detach the selected linked prefab instance by copying its mesh/material data and assigning local authored asset IDs'
    def execute(self,context):
        obj=getattr(context,'object',None);root,objects=_root_for_object(context.scene,obj)
        if root is None or not objects:
            self.report({'ERROR'},'Selected object is not part of a valid linked prefab instance');return {'CANCELLED'}
        created_data=[];created_mats=[];snap={}
        try:
            objects=_validate_closure(context.scene,root,objects,existing=True)
            for o in objects:
                p=getattr(o,'edf6_map',None)
                snap[o]={
                    'data':getattr(o,'data',None),
                    'custom':_custom_snapshot(o),
                    'asset_id':str(getattr(p,'asset_id','') or '') if p is not None else None,
                    'instance_id':str(getattr(p,'instance_id','') or '') if p is not None else None,
                    'edf_material':getattr(p,'edf_material',None) if p is not None else None,
                }
            data_map={};mat_map={};explicit_map={}
            for o in objects:
                data=snap[o]['data']
                if data is not None and hasattr(data,'copy') and data not in data_map:
                    nd=data.copy();data_map[data]=nd;created_data.append(nd)
                    mats=getattr(nd,'materials',None)
                    orig_mats=list(getattr(data,'materials',[]) or [])
                    if mats is not None:
                        for i,mat in enumerate(orig_mats):
                            if mat is None:continue
                            if mat not in mat_map:
                                nm=mat.copy();mat_map[mat]=nm;created_mats.append(nm)
                            mats[i]=mat_map[mat]
            for o in objects:
                p=getattr(o,'edf6_map',None);explicit=snap[o]['edf_material']
                if p is not None and explicit is not None and explicit not in explicit_map:
                    if explicit in mat_map:explicit_map[explicit]=mat_map[explicit]
                    else:
                        nm=explicit.copy();explicit_map[explicit]=nm;created_mats.append(nm)
            used_assets=_used_prop(context.scene,'asset_id');used_instances=_used_prop(context.scene,'instance_id');asset_map={};planned={}
            for o in objects:
                p=getattr(o,'edf6_map',None)
                if p is not None and bool(getattr(p,'enabled',False)):
                    old=str(snap[o]['asset_id'] or o.name)
                    if old not in asset_map:asset_map[old]=_reserve_unique(used_assets,old+'_variant')
                    aid=asset_map[old];iid=_reserve_unique(used_instances,aid)
                    planned[o]=(aid,iid)
            for o in objects:
                old_data=snap[o]['data']
                if old_data in data_map:o.data=data_map[old_data]
                p=getattr(o,'edf6_map',None)
                if p is not None:
                    explicit=snap[o]['edf_material']
                    if explicit in explicit_map:p.edf_material=explicit_map[explicit]
                    if o in planned:p.asset_id,p.instance_id=planned[o]
                for k in (_PREFAB_KEY,_PREFAB_INSTANCE,_PREFAB_ROOT):
                    try:del o[k]
                    except Exception:pass
                o[_DETACHED]=True
            self.report({'INFO'},'Prefab instance detached as a unique editable authored variant');return {'FINISHED'}
        except Exception as exc:
            for o,row in snap.items():
                try:o.data=row['data']
                except Exception:pass
                p=getattr(o,'edf6_map',None)
                if p is not None:
                    try:p.asset_id=row['asset_id']
                    except Exception:pass
                    try:p.instance_id=row['instance_id']
                    except Exception:pass
                    try:p.edf_material=row['edf_material']
                    except Exception:pass
                try:_restore_custom(o,row['custom'])
                except Exception:pass
            for block in reversed(created_mats+created_data):_remove_id_best_effort(block)
            self.report({'ERROR'},str(exc));return {'CANCELLED'}


class EDF6_PT_r6_linked_prefabs(Panel):
    bl_label='Linked Prefabs';bl_idname='EDF6_PT_r6_linked_prefabs';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='EDF6 Map';bl_parent_id='EDF6_PT_object';bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        l=self.layout;box=l.box();box.label(text='Shared authored-instance workflow',icon='LINKED')
        box.label(text='Select prefab objects, make the intended root active, then place a linked copy at the 3D cursor.')
        row=box.row(align=True);row.operator('edf6.r6_duplicate_linked_prefab',text='Create / Duplicate Linked',icon='DUPLICATE')
        if getattr(context,'object',None) is None:row.enabled=False
        row=box.row(align=True);row.operator('edf6.r6_make_prefab_unique',text='Make Selected Unique',icon='UNLINKED')
        if getattr(context,'object',None) is None or not str(context.object.get(_PREFAB_INSTANCE,'') or ''):row.enabled=False
        box.label(text='Linked copies share mesh/material datablocks but keep independent transforms and EDF6 instance IDs.',icon='INFO')
        box.label(text='Selection closure, collision links and mutations are validated fail-closed.',icon='CHECKMARK')
        box.label(text='No new export/backend semantics are introduced.',icon='CHECKMARK')


CLASSES=(EDF6_OT_r6_duplicate_linked_prefab,EDF6_OT_r6_make_prefab_unique,EDF6_PT_r6_linked_prefabs)

def register():
    for c in CLASSES:
        try:bpy.utils.register_class(c)
        except ValueError:pass

def unregister():
    for c in reversed(CLASSES):
        try:bpy.utils.unregister_class(c)
        except Exception:pass
