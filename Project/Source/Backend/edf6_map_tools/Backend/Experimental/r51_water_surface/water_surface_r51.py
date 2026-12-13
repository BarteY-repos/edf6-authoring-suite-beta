from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence
import copy, hashlib, json, math, struct

# Exact retained NW_EUROPE01 snd_BRDF_Map_Water contract.
# Scalar values are source-owned observations; no native payload bytes are embedded.

@dataclass(frozen=True)
class ParamSpec:
    name: str
    type_id: int
    components: int
    default: tuple[float, ...]

@dataclass(frozen=True)
class DeclSpec:
    semantic: str
    fmt: int
    byte_offset: int
    stream: int
    width: int

WATER_DECLS=(
    DeclSpec('BINORMAL',7,0,0,8), DeclSpec('TANGENT',7,8,0,8),
    DeclSpec('NORMAL',7,16,0,8), DeclSpec('POSITION',7,24,0,8),
    DeclSpec('TEXCOORD',12,32,0,8), DeclSpec('BLENDWEIGHT',1,40,0,16),
    DeclSpec('BLENDINDICES',21,56,0,4),
)
WATER_PARAMS=(
    ParamSpec('all_scroll_angle',0,1,(0.0,)),
    ParamSpec('all_scroll_speed',0,1,(1.0,)),
    ParamSpec('all_uv_scale',0,1,(1.0,)),
    ParamSpec('blend_curve',0,1,(0.5,)),
    ParamSpec('blend_depth',0,1,(1.0,)),
    ParamSpec('bubble1_scroll_speed',1,2,(0.003000000026077032,-0.006000000052154064)),
    ParamSpec('bubble1_uv_scale',0,1,(10.0,)),
    ParamSpec('bubble2_scroll_speed',1,2,(0.004999999888241291,-0.0010000000474974513)),
    ParamSpec('bubble2_uv_scale',0,1,(15.0,)),
    ParamSpec('bubble_curve',0,1,(0.5,)),
    ParamSpec('bubble_depth',0,1,(0.5,)),
    ParamSpec('bubble_diffuse',2,3,(0.6010000109672546,)*3),
    ParamSpec('metallic',0,1,(0.0,)),
    ParamSpec('near_fade',0,1,(0.10000000149011612,)),
    ParamSpec('normal1_amount',0,1,(0.8999999761581421,)),
    ParamSpec('normal1_scroll_speed',1,2,(-0.0010000000474974513,0.014999999664723873)),
    ParamSpec('normal1_uv_scale',0,1,(8.0,)),
    ParamSpec('normal2_amount',0,1,(1.5,)),
    ParamSpec('normal2_scroll_speed',1,2,(0.0020000000949949026,0.019999999552965164)),
    ParamSpec('normal2_uv_scale',0,1,(1.0,)),
    ParamSpec('normal3_amount',0,1,(2.0,)),
    ParamSpec('normal3_scroll_speed',1,2,(0.009999999776482582,0.019999999552965164)),
    ParamSpec('normal3_uv_scale',0,1,(0.5,)),
    ParamSpec('roughness',0,1,(0.0,)),
    ParamSpec('specular_color',2,3,(1.0,1.0,1.0)),
    ParamSpec('water_color',2,3,(0.05900000035762787,)*3),
)
WATER_SAMPLERS=('bubble_albedo','normal_map1','normal_map2','normal_map3')
WATER_SHADER='snd_BRDF_Map_Water'
WATER_STRIDE=60

@dataclass(frozen=True)
class WaterMesh:
    positions: tuple[tuple[float,float,float],...]
    uvs: tuple[tuple[float,float],...]
    faces: tuple[tuple[tuple[int,int],tuple[int,int],tuple[int,int]],...]
    source_sha256: str
    y: float
    bounds: tuple[float,float,float,float,float,float]


def _resolve(idx:int,n:int)->int:
    if idx>0: out=idx-1
    elif idx<0: out=n+idx
    else: raise ValueError('OBJ index 0 invalid')
    if not 0<=out<n: raise ValueError('OBJ index out of bounds')
    return out


def load_planar_water_obj(path:Path, *, y_tolerance:float=1e-5)->WaterMesh:
    data=Path(path).read_bytes(); text=data.decode('utf-8-sig')
    pos=[];uv=[];faces=[];mats=[];curmat=None
    for ln,line in enumerate(text.splitlines(),1):
        s=line.strip()
        if not s or s.startswith('#'): continue
        p=s.split(); tag=p[0]
        if tag=='v':
            if len(p)<4: raise ValueError(f'{path}:{ln}: malformed v')
            q=tuple(float(x) for x in p[1:4])
            if not all(math.isfinite(x) for x in q): raise ValueError('non-finite position')
            pos.append(q)
        elif tag=='vt':
            if len(p)<3: raise ValueError(f'{path}:{ln}: malformed vt')
            q=(float(p[1]),float(p[2]))
            if not all(math.isfinite(x) for x in q): raise ValueError('non-finite uv')
            uv.append(q)
        elif tag=='usemtl':
            curmat=' '.join(p[1:]);
            if curmat not in mats:mats.append(curmat)
        elif tag=='f':
            if len(p)!=4: raise ValueError(f'{path}:{ln}: water profile requires triangulated faces')
            f=[]
            for tok in p[1:]:
                q=tok.split('/')
                vi=_resolve(int(q[0]),len(pos))
                if len(q)<2 or not q[1]: raise ValueError(f'{path}:{ln}: water requires UV on every corner')
                ti=_resolve(int(q[1]),len(uv));f.append((vi,ti))
            if len({x[0] for x in f})<3: raise ValueError('degenerate triangle')
            faces.append(tuple(f))
        elif tag in ('vn','o','g','s','mtllib'):
            continue
        else: raise ValueError(f'{path}:{ln}: unsupported OBJ record {tag!r}')
    if not pos or not faces: raise ValueError('water OBJ has no geometry')
    if len(mats)>1: raise ValueError('water profile supports at most one OBJ material')
    y0=sum(p[1] for p in pos)/len(pos)
    max_dev=max(abs(p[1]-y0) for p in pos)
    if max_dev>y_tolerance: raise ValueError(f'water surface must be horizontal/planar; max Y deviation {max_dev:g} > {y_tolerance:g}')
    # Connectivity by shared undirected edges or vertices. One region only for bounded profile.
    vfaces=[set() for _ in pos]
    for fi,f in enumerate(faces):
        for vi,_ in f:vfaces[vi].add(fi)
    adj=[set() for _ in faces]
    for fs in vfaces:
        for a in fs:
            adj[a].update(fs-{a})
    seen={0};stack=[0]
    while stack:
        a=stack.pop()
        for b in adj[a]:
            if b not in seen:seen.add(b);stack.append(b)
    if len(seen)!=len(faces): raise ValueError('bounded water profile requires one connected surface')
    area=0.0;normsign=0
    nf=[]
    for f in faces:
        (ia,ua),(ib,ub),(ic,uc)=f;a,b,c=pos[ia],pos[ib],pos[ic]
        x1,z1=b[0]-a[0],b[2]-a[2];x2,z2=c[0]-a[0],c[2]-a[2]
        cross_y=z1*x2-x1*z2 # Y component of (b-a)x(c-a)
        if abs(cross_y)<1e-12: raise ValueError('degenerate XZ water triangle')
        area+=abs(cross_y)*0.5
        # Normalize winding to +Y while preserving corner UV pairing.
        if cross_y<0: f=((ia,ua),(ic,uc),(ib,ub))
        nf.append(f)
    if area<=1e-8: raise ValueError('water surface area is zero')
    mn=[min(p[k] for p in pos) for k in range(3)];mx=[max(p[k] for p in pos) for k in range(3)]
    return WaterMesh(tuple(pos),tuple(uv),tuple(nf),hashlib.sha256(data).hexdigest(),float(y0),tuple(mn+mx))


def _norm(v):
    l=math.sqrt(sum(x*x for x in v))
    if l<1e-12:raise ValueError('zero vector')
    return tuple(x/l for x in v)
def _sub(a,b):return tuple(a[i]-b[i] for i in range(3))
def _dot(a,b):return sum(a[i]*b[i] for i in range(3))
def _cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])

def _tangent(a,b,c,ua,ub,uc):
    n=(0.0,1.0,0.0);e1=_sub(b,a);e2=_sub(c,a);du1=ub[0]-ua[0];dv1=ub[1]-ua[1];du2=uc[0]-ua[0];dv2=uc[1]-ua[1];det=du1*dv2-dv1*du2
    if abs(det)<1e-10:
        t=_norm((e1[0],0.0,e1[2]));bn=_norm(_cross(n,t));return t,bn
    r=1.0/det;t=tuple((e1[i]*dv2-e2[i]*dv1)*r for i in range(3));t=_norm(tuple(t[i]-n[i]*_dot(n,t) for i in range(3)));bn=_norm(_cross(n,t))
    bv=tuple((e2[i]*du1-e1[i]*du2)*r for i in range(3))
    if _dot(bn,bv)<0:bn=tuple(-x for x in bn)
    return t,bn


def _f32_tuple(vals,n):
    if not isinstance(vals,(list,tuple)):vals=(vals,)
    if len(vals)!=n:raise ValueError(f'expected {n} values')
    out=[]
    for x in vals:
        x=float(x)
        if not math.isfinite(x):raise ValueError('non-finite material parameter')
        out.append(struct.unpack('<f',struct.pack('<f',x))[0])
    return tuple(out)

def resolve_water_parameters(overrides:Mapping[str,Any]|None=None):
    ov=dict(overrides or {});valid={x.name for x in WATER_PARAMS};bad=sorted(set(ov)-valid)
    if bad:raise ValueError('unknown water parameter(s): '+', '.join(bad))
    return tuple((s,_f32_tuple(ov[s.name],s.components) if s.name in ov else s.default) for s in WATER_PARAMS)


def _identity_bone(index:int,parent:int,child:int,name_index:int,flags:int=0x100)->bytes:
    b=bytearray(192);struct.pack_into('<7I',b,0,index,parent&0xffffffff,0xffffffff,child&0xffffffff,name_index,1,flags)
    ident=(1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.);struct.pack_into('<16f',b,0x20,*ident);struct.pack_into('<16f',b,0x80,*ident);return bytes(b)
def _align(v,a):return (v+a-1)//a*a

def build_water_mdb(mesh:WaterMesh, *, name:str, bubble_texture:str='water-bubble.dds', normal_texture:str='water-n.dds', param_overrides:Mapping[str,Any]|None=None)->bytes:
    if any(c in bubble_texture+normal_texture for c in '\\/:*?"<>|'):raise ValueError('invalid texture filename')
    params=resolve_water_parameters(param_overrides)
    tex=[('bubble_albedo',bubble_texture),('normal_map1',normal_texture),('normal_map2',normal_texture),('normal_map3',normal_texture)]
    names=['mdl',name,'polymsh','Mat','polymsh','polymsh'];bones=[_identity_bone(0,0xffffffff,1,0,0x100),_identity_bone(1,0,2,1,0x100),_identity_bone(2,1,0xffffffff,2,0x10202)]
    # Duplicate corners as maintained authored MDB path does; sequential U16 indices.
    vdata=bytearray();inds=[]
    for f in mesh.faces:
        pts=[mesh.positions[v] for v,_ in f];uvs=[mesh.uvs[t] for _,t in f];t,bn=_tangent(*pts,*uvs)
        for (vi,ti) in f:
            p=mesh.positions[vi];uv=mesh.uvs[ti];row=bytearray(60)
            row[0:8]=struct.pack('<4e',bn[0],bn[1],bn[2],1.0)
            row[8:16]=struct.pack('<4e',t[0],t[1],t[2],1.0)
            row[16:24]=struct.pack('<4e',0.0,1.0,0.0,1.0)
            row[24:32]=struct.pack('<4e',p[0],p[1],p[2],1.0)
            row[32:40]=struct.pack('<2f',*uv)
            row[40:56]=struct.pack('<4f',1.0,0.0,0.0,0.0)
            row[56:60]=struct.pack('<4B',0,0,0,0)
            vdata+=row;inds.append(len(inds))
    if len(inds)>65535:raise ValueError('bounded water profile exceeds U16 render index capacity')
    idata=struct.pack('<'+'H'*len(inds),*inds)
    header=0x30;names_off=header;bones_off=names_off+len(names)*4;textures_off=bones_off+len(bones)*192;mats_off=textures_off+len(tex)*16;params_off=mats_off+32;samplers_off=params_off+len(params)*32;objects_off=samplers_off+len(tex)*28;mesh_off=objects_off+16;decl_off=mesh_off+40;index_off=_align(decl_off+len(WATER_DECLS)*16,4);vertex_off=_align(index_off+len(idata),16);pool_off=_align(vertex_off+len(vdata),16)
    ascii_strings={s.name for s,_ in params}|set(WATER_SAMPLERS)|{d.semantic for d in WATER_DECLS};utf16_strings=set(names)|{WATER_SHADER}|{x for _,x in tex}|{s for s,_ in tex};blob=bytearray();aa={};uu={}
    for s in sorted(ascii_strings):aa[s]=pool_off+len(blob);blob+=s.encode('latin1')+b'\0'
    if len(blob)&1:blob.append(0)
    for s in sorted(utf16_strings):uu[s]=pool_off+len(blob);blob+=(s+'\0').encode('utf-16le')
    while len(blob)%16:blob.append(0)
    out=bytearray(struct.pack('<12I',0x3042444d,0x20,len(names),names_off,len(bones),bones_off,1,objects_off,1,mats_off,len(tex),textures_off))
    for i,s in enumerate(names):eo=names_off+i*4;out+=struct.pack('<I',uu[s]-eo)
    for b in bones:out+=b
    for i,(slot,fn) in enumerate(tex):to=textures_off+i*16;out+=struct.pack('<4I',i,uu[slot]-to,uu[fn]-to,0)
    out+=struct.pack('<HBBiIIIIIB3x',0,0,2,3,uu[WATER_SHADER]-mats_off,params_off-mats_off,len(params),samplers_off-mats_off,len(tex),3)
    for i,(spec,vals) in enumerate(params):
        po=params_off+i*32;v=bytearray(24)
        for j,x in enumerate(vals):struct.pack_into('<f',v,j*4,float(x))
        out+=v+struct.pack('<IBBH',aa[spec.name]-po,spec.type_id,spec.components,0)
    for i,(slot,fn) in enumerate(tex):so=samplers_off+i*28;out+=struct.pack('<IIHHBBBbfff',i,aa[slot]-so,0,0,0,0,0,0,0.0,0.0,0.0)
    out+=struct.pack('<4I',5,2,1,mesh_off-objects_off)
    out+=struct.pack('<BBBbiIIHHIIIII',0,1,1,0,0,0,decl_off-mesh_off,60,len(WATER_DECLS),len(inds),0,vertex_off-mesh_off,len(inds),index_off-mesh_off)
    for i,d in enumerate(WATER_DECLS):do=decl_off+i*16;out+=struct.pack('<4I',d.fmt,d.byte_offset,d.stream,aa[d.semantic]-do)
    while len(out)<index_off:out.append(0)
    out+=idata
    while len(out)<vertex_off:out.append(0)
    out+=vdata
    while len(out)<pool_off:out.append(0)
    out+=blob
    return bytes(out)


def planar_collision_geometry(mesh:WaterMesh):
    verts=mesh.positions;tris=tuple(tuple(v for v,_ in f) for f in mesh.faces)
    return verts,tris


def water_contract_summary(mesh:WaterMesh, mdb:bytes)->dict:
    return {'schema':'EDF6_MAP_STUDIO_R51_WATER_SURFACE_CONTRACT_V1','source_sha256':mesh.source_sha256,'triangles':len(mesh.faces),'logical_vertices':len(mesh.positions),'y':mesh.y,'bounds':list(mesh.bounds),'shader':WATER_SHADER,'params':len(WATER_PARAMS),'samplers':list(WATER_SAMPLERS),'stride':60,'mdb_bytes':len(mdb),'mdb_sha256':hashlib.sha256(mdb).hexdigest()}

def write_closed_proxy_for_water(mesh:WaterMesh,out:Path,*,half_thickness:float=0.05)->None:
    # Internal scaffold only. Final render and MAD shapes are replaced by the true planar mesh.
    x0,y0,z0,x1,y1,z1=mesh.bounds;y=mesh.y;h=float(half_thickness)
    if not (h>0 and math.isfinite(h)):raise ValueError('proxy thickness must be positive')
    v=[(x0,y-h,z0),(x1,y-h,z0),(x1,y-h,z1),(x0,y-h,z1),(x0,y+h,z0),(x1,y+h,z0),(x1,y+h,z1),(x0,y+h,z1)]
    faces=[(1,3,2),(1,4,3),(5,6,7),(5,7,8),(1,2,6),(1,6,5),(4,8,7),(4,7,3),(1,5,8),(1,8,4),(2,3,7),(2,7,6)]
    lines=['o R51_INTERNAL_WATER_PROXY','usemtl EditorMaterial']+[f'v {a:.9g} {b:.9g} {c:.9g}' for a,b,c in v]
    # Simple UVs per vertex; only scaffold builder consumes these bytes.
    lines += ['vt 0 0','vt 1 0','vt 1 1','vt 0 1','vt 0 0','vt 1 0','vt 1 1','vt 0 1']
    lines += [f'f {a}/{a} {b}/{b} {c}/{c}' for a,b,c in faces]
    Path(out).write_text('\n'.join(lines)+'\n',encoding='utf-8')


def make_proxy_project(project:dict,project_dir:Path,out_dir:Path)->tuple[Path,list[dict]]:
    p=copy.deepcopy(project);out_dir=Path(out_dir);(out_dir/'Assets').mkdir(parents=True,exist_ok=True);water=[]
    mats=p.get('materials') if isinstance(p.get('materials'),dict) else {}
    scaffold_material=sorted(mats)[0] if mats else None
    for a in p.get('assets',[]):
        if 'path' not in (a.get('source') or {}):
            continue
        src=(Path(project_dir)/a['source']['path']).resolve();dst=out_dir/'Assets'/Path(a['source']['path']).name
        if 'water_surface_r51' in a:
            if not a.get('material_ref') and not a.get('material_bindings'):
                if scaffold_material is None:
                    raise ValueError('R51 water scaffold requires at least one ordinary authored material elsewhere in the project; Blank Map supplies one')
                a['material_ref']=scaffold_material
            wm=load_planar_water_obj(src);write_closed_proxy_for_water(wm,dst);water.append({'asset_id':a['id'],'stem':a['edf_stem'],'source':str(src),'mesh':wm,'spec':copy.deepcopy(a['water_surface_r51'])})
        else:
            dst.write_bytes(src.read_bytes())
        a['source']['path']='Assets/'+dst.name
    pp=out_dir/'project_proxy.json';pp.write_text(json.dumps(p,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    return pp,water
