from __future__ import annotations
"""Mapper-facing model for the existing EDF6_FIELD_TERRAIN_PAINT_V1 sidecar.

This module deliberately owns *frontend state only*. It does not define a second
paint schema and it does not encode FMB/Mass/MaterialIDList binary policy.
The backend remains the authority for compilation into native-shaped data.
"""
from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA='EDF6_FIELD_TERRAIN_PAINT_V1'
MAX_PLANAR_LAYERS=4
# Blender CollectionProperty points are convenient for interactive editing but very
# expensive at multi-million-point scales. Keep the external sidecar format
# unrestricted; this budget only protects the in-Blender interactive representation.
MAX_INTERACTIVE_GRID_POINTS=262_144
TOP_DOWN_EULER=(90.0,0.0,0.0)

@dataclass(frozen=True)
class OrientationState:
    id:str
    euler_deg:tuple[float,float,float]=TOP_DOWN_EULER
    scale_xyz:tuple[float,float,float]=(20.0,20.0,20.0)
    offset_uv:tuple[float,float]=(0.0,0.0)

@dataclass(frozen=True)
class LayerState:
    id:str
    color_orientation:str='base'
    detail_orientation:str='detail'
    color_slice:int=0
    detail_slice:int=1
    normal_slice:int=0
    correction:float=6.0

@dataclass(frozen=True)
class GridState:
    origin_xz:tuple[float,float]=(0.0,0.0)
    cell_size_xz:tuple[float,float]=(10.0,10.0)
    divide_xz:tuple[int,int]=(1,1)
    # rows[z][x][layer_index]
    points:tuple[tuple[tuple[float,...],...],...]=()

@dataclass(frozen=True)
class PaintProfileState:
    orientations:tuple[OrientationState,...]
    layers:tuple[LayerState,...]
    grid:GridState


def _finite(v:Any,what:str)->float:
    try:x=float(v)
    except (TypeError,ValueError) as e:raise ValueError(f'{what} must be numeric') from e
    if not math.isfinite(x):raise ValueError(f'{what} must be finite')
    return x


def _name(v:Any,what:str)->str:
    if not isinstance(v,str) or not v.strip():raise ValueError(f'{what} must be a non-empty string')
    return v.strip()


def _vec(v:Any,n:int,what:str)->tuple[float,...]:
    if not isinstance(v,(tuple,list)) or len(v)!=n:raise ValueError(f'{what} must contain exactly {n} values')
    return tuple(_finite(x,f'{what}[{i}]') for i,x in enumerate(v))


def _int(v:Any,what:str,min_value:int|None=None)->int:
    if isinstance(v,bool):raise ValueError(f'{what} must be an integer')
    try:
        i=int(v)
        if float(v)!=i:raise ValueError
    except (TypeError,ValueError) as e:raise ValueError(f'{what} must be an integer') from e
    if min_value is not None and i<min_value:raise ValueError(f'{what} must be >= {min_value}')
    return i


def _unique_ids(values:Iterable[str],what:str)->tuple[str,...]:
    out=[];seen=set()
    for i,v in enumerate(values):
        n=_name(v,f'{what}[{i}]');cf=n.casefold()
        if cf in seen:raise ValueError(f'case-insensitive duplicate {what} id {n!r}')
        seen.add(cf);out.append(n)
    return tuple(out)


def _default_points(dx:int,dz:int,layers:int,fill_layer:int=0)->tuple[tuple[tuple[float,...],...],...]:
    rows=[]
    for _z in range(dz+1):
        row=[]
        for _x in range(dx+1):
            w=[0.0]*layers
            if layers and 0<=fill_layer<layers:w[fill_layer]=1.0
            row.append(tuple(w))
        rows.append(tuple(row))
    return tuple(rows)


def default_state()->PaintProfileState:
    ors=(
        OrientationState('detail',TOP_DOWN_EULER,(5.0,5.0,5.0),(0.0,0.0)),
        OrientationState('base',TOP_DOWN_EULER,(20.0,20.0,20.0),(0.0,0.0)),
    )
    layers=(LayerState('ground',color_orientation='base',detail_orientation='detail',color_slice=0,detail_slice=1,normal_slice=0,correction=6.0),)
    grid=GridState((0.0,0.0),(10.0,10.0),(1,1),_default_points(1,1,1))
    return PaintProfileState(ors,layers,grid)


def validate_state(state:PaintProfileState)->PaintProfileState:
    if not isinstance(state,PaintProfileState):raise ValueError('paint editor state has invalid type')
    if not state.orientations:raise ValueError('Field Terrain Paint Profile needs at least one orientation')
    orientation_ids=_unique_ids((x.id for x in state.orientations),'orientation')
    orientation_cf={x.casefold() for x in orientation_ids}
    for i,o in enumerate(state.orientations):
        _vec(o.euler_deg,3,f'orientation {o.id!r} Euler')
        s=_vec(o.scale_xyz,3,f'orientation {o.id!r} scale')
        if any(abs(x)<1e-12 for x in s):raise ValueError(f'orientation {o.id!r} scale components must be non-zero')
        _vec(o.offset_uv,2,f'orientation {o.id!r} offset')
    if not state.layers:raise ValueError('Field Terrain Paint Profile needs at least one layer')
    if len(state.layers)>MAX_PLANAR_LAYERS:raise ValueError(f'Blender planar editor supports at most {MAX_PLANAR_LAYERS} layers in the current offline-qualified subset')
    layer_ids=_unique_ids((x.id for x in state.layers),'layer')
    for i,l in enumerate(state.layers):
        co=_name(l.color_orientation,f'layer {l.id!r} color orientation')
        do=_name(l.detail_orientation,f'layer {l.id!r} detail orientation')
        if co.casefold() not in orientation_cf:raise ValueError(f'layer {l.id!r}: unknown color orientation {co!r}')
        if do.casefold() not in orientation_cf:raise ValueError(f'layer {l.id!r}: unknown detail orientation {do!r}')
        _int(l.color_slice,f'layer {l.id!r} color slice',0)
        _int(l.detail_slice,f'layer {l.id!r} detail slice',0)
        _int(l.normal_slice,f'layer {l.id!r} normal slice',0)
        _finite(l.correction,f'layer {l.id!r} correction')
    dx=_int(state.grid.divide_xz[0],'grid X divisions',1);dz=_int(state.grid.divide_xz[1],'grid Z divisions',1)
    origin=_vec(state.grid.origin_xz,2,'grid origin')
    cell=_vec(state.grid.cell_size_xz,2,'grid cell size')
    if any(x<=0 for x in cell):raise ValueError('grid cell sizes must be > 0')
    if len(state.grid.points)!=dz+1:raise ValueError(f'grid needs {dz+1} point rows')
    for z,row in enumerate(state.grid.points):
        if len(row)!=dx+1:raise ValueError(f'grid row {z} needs {dx+1} points')
        for x,weights in enumerate(row):
            if len(weights)!=len(layer_ids):raise ValueError(f'grid point ({x},{z}) needs {len(layer_ids)} layer weights')
            for li,w in enumerate(weights):
                q=_finite(w,f'grid point ({x},{z}) layer {layer_ids[li]!r} weight')
                if q<0:raise ValueError(f'grid point ({x},{z}) layer {layer_ids[li]!r} weight must be >= 0')
    return state


def state_to_sidecar(state:PaintProfileState)->dict[str,Any]:
    state=validate_state(state)
    layers=tuple(x.id.strip() for x in state.layers)
    doc={
        'schema':SCHEMA,
        'orientations':[
            {'id':o.id.strip(),'euler_deg':[float(x) for x in o.euler_deg],'scale_xyz':[float(x) for x in o.scale_xyz],'offset_uv':[float(x) for x in o.offset_uv]}
            for o in state.orientations
        ],
        'layers':[
            {'id':l.id.strip(),'paint_mode':'planar','projections':[{
                'color_orientation':l.color_orientation.strip(),
                'detail_orientation':l.detail_orientation.strip(),
                'color_slice':int(l.color_slice),'detail_slice':int(l.detail_slice),'normal_slice':int(l.normal_slice),
            }],'correction':float(l.correction)}
            for l in state.layers
        ],
        'grid':{
            'origin_xz':[float(x) for x in state.grid.origin_xz],
            'cell_size_xz':[float(x) for x in state.grid.cell_size_xz],
            'divide_xz':[int(x) for x in state.grid.divide_xz],
            'points':[]
        }
    }
    rows=[]
    for row in state.grid.points:
        rr=[]
        for weights in row:
            # V1 uses named weights; omit zeroes but preserve layer-order insertion.
            rr.append({layers[i]:float(w) for i,w in enumerate(weights) if float(w)>0.0})
        rows.append(rr)
    doc['grid']['points']=rows
    return doc


def sidecar_to_state(doc:Mapping[str,Any])->PaintProfileState:
    if not isinstance(doc,Mapping):raise ValueError('paint sidecar root must be an object')
    if doc.get('schema')!=SCHEMA:raise ValueError(f'paint sidecar schema must be {SCHEMA!r}')
    raw_o=doc.get('orientations')
    if isinstance(raw_o,Mapping):
        converted=[]
        for k,v in raw_o.items():
            if not isinstance(v,Mapping):raise ValueError(f'orientations[{k!r}] must be an object')
            if 'id' in v and str(v['id']).casefold()!=str(k).casefold():raise ValueError(f'orientation key/id mismatch for {k!r}')
            item=dict(v);item['id']=str(k);converted.append(item)
        raw_o=converted
    if not isinstance(raw_o,list) or not raw_o:raise ValueError('orientations must be a non-empty list or object')
    ors=[]
    for i,o in enumerate(raw_o):
        if not isinstance(o,Mapping):raise ValueError(f'orientations[{i}] must be an object')
        ors.append(OrientationState(
            _name(o.get('id'),f'orientations[{i}].id'),
            _vec(o.get('euler_deg',(0,0,0)),3,f'orientations[{i}].euler_deg'),
            _vec(o.get('scale_xyz'),3,f'orientations[{i}].scale_xyz'),
            _vec(o.get('offset_uv',(0,0)),2,f'orientations[{i}].offset_uv')))
    raw_l=doc.get('layers')
    if not isinstance(raw_l,list) or not raw_l:raise ValueError('layers must be a non-empty list')
    if len(raw_l)>MAX_PLANAR_LAYERS:raise ValueError(f'Blender planar editor supports at most {MAX_PLANAR_LAYERS} layers in the current offline-qualified subset')
    layers=[]
    for i,l in enumerate(raw_l):
        if not isinstance(l,Mapping):raise ValueError(f'layers[{i}] must be an object')
        mode=l.get('paint_mode','planar')
        if mode not in ('planar',0):raise ValueError(f'layers[{i}]: Blender editor currently supports planar layers only; {mode!r} remains evidence-gated')
        projs=l.get('projections')
        if not isinstance(projs,list) or len(projs)!=1:raise ValueError(f'layers[{i}].projections must contain exactly one planar projection')
        p=projs[0]
        if not isinstance(p,Mapping):raise ValueError(f'layers[{i}].projections[0] must be an object')
        layers.append(LayerState(
            _name(l.get('id'),f'layers[{i}].id'),
            _name(p.get('color_orientation'),f'layers[{i}] color orientation'),
            _name(p.get('detail_orientation'),f'layers[{i}] detail orientation'),
            _int(p.get('color_slice'),f'layers[{i}] color slice',0),
            _int(p.get('detail_slice'),f'layers[{i}] detail slice',0),
            _int(p.get('normal_slice'),f'layers[{i}] normal slice',0),
            _finite(l.get('correction',6.0),f'layers[{i}].correction')))
    grid=doc.get('grid')
    if not isinstance(grid,Mapping):raise ValueError('grid must be an object')
    div=grid.get('divide_xz')
    if not isinstance(div,(list,tuple)) or len(div)!=2:raise ValueError('grid.divide_xz must contain [x,z]')
    dx=_int(div[0],'grid.divide_xz[0]',1);dz=_int(div[1],'grid.divide_xz[1]',1)
    pts=grid.get('points')
    if not isinstance(pts,list) or len(pts)!=dz+1:raise ValueError(f'grid.points must contain exactly {dz+1} rows')
    layer_by_cf={l.id.casefold():i for i,l in enumerate(layers)}
    rows=[]
    for z,row in enumerate(pts):
        if not isinstance(row,list) or len(row)!=dx+1:raise ValueError(f'grid.points[{z}] must contain exactly {dx+1} points')
        rr=[]
        for x,p in enumerate(row):
            if not isinstance(p,Mapping):raise ValueError(f'grid.points[{z}][{x}] must map layer names to weights')
            weights=[0.0]*len(layers);seen=set()
            for k,v in p.items():
                n=_name(k,f'grid.points[{z}][{x}] layer');cf=n.casefold()
                if cf in seen:raise ValueError(f'grid.points[{z}][{x}]: duplicate layer {n!r}')
                seen.add(cf)
                if cf not in layer_by_cf:raise ValueError(f'grid.points[{z}][{x}]: unknown layer {n!r}')
                q=_finite(v,f'grid.points[{z}][{x}][{n!r}]')
                if q<0:raise ValueError(f'grid.points[{z}][{x}][{n!r}] must be >= 0')
                weights[layer_by_cf[cf]]=q
            rr.append(tuple(weights))
        rows.append(tuple(rr))
    state=PaintProfileState(tuple(ors),tuple(layers),GridState(
        _vec(grid.get('origin_xz'),2,'grid.origin_xz'),
        _vec(grid.get('cell_size_xz'),2,'grid.cell_size_xz'),
        (dx,dz),tuple(rows)))
    return validate_state(state)


def canonical_sidecar(doc:Mapping[str,Any])->dict[str,Any]:
    """Import then emit the planar subset in the stable V1 frontend form."""
    return state_to_sidecar(sidecar_to_state(doc))


def dumps_state(state:PaintProfileState)->str:
    return json.dumps(state_to_sidecar(state),ensure_ascii=False,indent=2,separators=(',', ': '))+'\n'


def dumps_sidecar(doc:Mapping[str,Any])->str:
    return json.dumps(canonical_sidecar(doc),ensure_ascii=False,indent=2,separators=(',', ': '))+'\n'


def load_sidecar(path:Path|str)->PaintProfileState:
    p=Path(path)
    try:doc=json.loads(p.read_text(encoding='utf-8-sig'))
    except json.JSONDecodeError as e:raise ValueError(f'invalid Field Terrain Paint Profile JSON {p}: {e}') from e
    return sidecar_to_state(doc)


def write_state(path:Path|str,state:PaintProfileState)->Path:
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(dumps_state(state),encoding='utf-8',newline='\n');return p


def interactive_grid_point_count(divide_x:int,divide_z:int)->int:
    dx=_int(divide_x,'grid X divisions',1);dz=_int(divide_z,'grid Z divisions',1)
    return (dx+1)*(dz+1)


def validate_interactive_grid_budget(divide_x:int,divide_z:int,max_points:int=MAX_INTERACTIVE_GRID_POINTS)->int:
    points=interactive_grid_point_count(divide_x,divide_z)
    if points>int(max_points):
        raise ValueError(
            f'interactive Field Terrain paint grid would allocate {points:,} Blender point records; '
            f'the community-safe editor budget is {int(max_points):,}. Reduce X/Z Divisions or keep a large profile as JSON Sidecar.'
        )
    return points


def resized_grid(grid:GridState,new_divide_x:int,new_divide_z:int,layer_count:int,fill_layer:int=0)->GridState:
    dx=_int(new_divide_x,'grid X divisions',1);dz=_int(new_divide_z,'grid Z divisions',1)
    old=grid.points;rows=[]
    for z in range(dz+1):
        rr=[]
        for x in range(dx+1):
            if z<len(old) and x<len(old[z]):
                w=list(old[z][x][:layer_count])+[0.0]*max(0,layer_count-len(old[z][x]))
                rr.append(tuple(w[:layer_count]))
            else:
                w=[0.0]*layer_count
                if layer_count and 0<=fill_layer<layer_count:w[fill_layer]=1.0
                rr.append(tuple(w))
        rows.append(tuple(rr))
    return GridState(tuple(grid.origin_xz),tuple(grid.cell_size_xz),(dx,dz),tuple(rows))


def remap_layer_order(grid:GridState,old_ids:Sequence[str],new_ids:Sequence[str])->GridState:
    old_cf=[x.casefold() for x in old_ids];idx={x:i for i,x in enumerate(old_cf)}
    rows=[]
    for row in grid.points:
        rr=[]
        for weights in row:
            rr.append(tuple(float(weights[idx[n.casefold()]]) if n.casefold() in idx and idx[n.casefold()]<len(weights) else 0.0 for n in new_ids))
        rows.append(tuple(rr))
    return GridState(grid.origin_xz,grid.cell_size_xz,grid.divide_xz,tuple(rows))


def state_from_object_settings(p:Any)->PaintProfileState:
    """Read the Blender PropertyGroup by duck typing; kept bpy-free for regression tests."""
    ors=[]
    for o in p.fmep_paint_orientations:
        e=TOP_DOWN_EULER if getattr(o,'preset','CUSTOM')=='TOP_DOWN' else tuple(float(x) for x in o.euler_deg)
        ors.append(OrientationState(str(o.orientation_id),tuple(e),tuple(float(x) for x in o.scale_xyz),tuple(float(x) for x in o.offset_uv)))
    layers=[]
    for l in p.fmep_paint_layers:
        layers.append(LayerState(str(l.layer_id),str(l.color_orientation),str(l.detail_orientation),int(l.color_slice),int(l.detail_slice),int(l.normal_slice),float(l.correction)))
    dx=int(p.fmep_paint_divide_x);dz=int(p.fmep_paint_divide_z)
    expected=(dx+1)*(dz+1)
    if len(p.fmep_paint_points)!=expected:
        raise ValueError(f'Blender paint grid has {len(p.fmep_paint_points)} points; expected {expected}. Use Rebuild Grid.')
    rows=[];k=0
    for z in range(dz+1):
        rr=[]
        for x in range(dx+1):
            point=p.fmep_paint_points[k];k+=1
            rr.append(tuple(float(point.weights[i]) for i in range(len(layers))))
        rows.append(tuple(rr))
    return validate_state(PaintProfileState(tuple(ors),tuple(layers),GridState(
        (float(p.fmep_paint_origin_x),float(p.fmep_paint_origin_z)),
        (float(p.fmep_paint_cell_x),float(p.fmep_paint_cell_z)),(dx,dz),tuple(rows))))


def sidecar_from_object_settings(p:Any)->dict[str,Any]:
    return state_to_sidecar(state_from_object_settings(p))


def resolved_authoring_mode(p:Any)->str:
    """Preserve old sidecar-only .blend files while making the editor the new default."""
    mode=str(getattr(p,'fmep_paint_authoring','EDITOR'))
    if mode=='SIDECAR':return 'SIDECAR'
    has_editor=bool(getattr(p,'fmep_paint_layers',())) and bool(getattr(p,'fmep_paint_orientations',()))
    if not has_editor and str(getattr(p,'fmep_paint_profile_json','')).strip():return 'SIDECAR'
    return 'EDITOR'
