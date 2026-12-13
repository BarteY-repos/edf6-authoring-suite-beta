#!/usr/bin/env python3
from __future__ import annotations
import argparse, hashlib, json, math
from collections import Counter, defaultdict
from pathlib import Path
from static_mesh_ir import StaticMeshIR,IRCorner,IRTriangle
import fbx_binary as fb

def vsub(a,b): return (a[0]-b[0],a[1]-b[1],a[2]-b[2])
def cross(a,b): return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def dot(a,b): return sum(x*y for x,y in zip(a,b))
def norm(a):
    q=math.sqrt(dot(a,a))
    if q<1e-20: raise ValueError('zero vector')
    return tuple(x/q for x in a)

def mm(a,b): return [[sum(a[r][k]*b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]
def ident(): return [[1.,0.,0.,0.],[0.,1.,0.,0.],[0.,0.,1.,0.],[0.,0.,0.,1.]]
def trans(v):
    m=ident();m[0][3],m[1][3],m[2][3]=v;return m
def scale(v):
    m=ident();m[0][0],m[1][1],m[2][2]=v;return m
def rotx(a):
    c=math.cos(a);s=math.sin(a);return [[1,0,0,0],[0,c,-s,0],[0,s,c,0],[0,0,0,1]]
def roty(a):
    c=math.cos(a);s=math.sin(a);return [[c,0,s,0],[0,1,0,0],[-s,0,c,0],[0,0,0,1]]
def rotz(a):
    c=math.cos(a);s=math.sin(a);return [[c,-s,0,0],[s,c,0,0],[0,0,1,0],[0,0,0,1]]
def trs(t,rdeg,s):
    r=[math.radians(x) for x in rdeg]
    # FBX default RotationOrder=XYZ. Fail-closed adapter only accepts that default.
    return mm(trans(t),mm(rotz(r[2]),mm(roty(r[1]),mm(rotx(r[0]),scale(s)))))
def point(m,p):
    q=[p[0],p[1],p[2],1.0]; return tuple(sum(m[r][k]*q[k] for k in range(4)) for r in range(3))
def inv3(a):
    A=a[0][0];B=a[0][1];C=a[0][2];D=a[1][0];E=a[1][1];F=a[1][2];G=a[2][0];H=a[2][1];I=a[2][2]
    det=A*(E*I-F*H)-B*(D*I-F*G)+C*(D*H-E*G)
    if abs(det)<1e-20: raise ValueError('singular FBX transform')
    return [[(E*I-F*H)/det,(C*H-B*I)/det,(B*F-C*E)/det],[(F*G-D*I)/det,(A*I-C*G)/det,(C*D-A*F)/det],[(D*H-E*G)/det,(B*G-A*H)/det,(A*E-B*D)/det]]
def normal_matrix(m):
    inv=inv3(m); return [[inv[c][r] for c in range(3)] for r in range(3)]
def npoint(nm,n): return norm(tuple(sum(nm[r][k]*n[k] for k in range(3)) for r in range(3)))

def split_polygons(pvi):
    out=[];cur=[];starts=[];start=0
    for i,x in enumerate(pvi):
        cur.append(-x-1 if x<0 else x)
        if x<0: out.append(cur); starts.append(start); cur=[]; start=i+1
    if cur: raise ValueError('unterminated PolygonVertexIndex')
    return out,starts

def layer_info(g,name):
    le=next((x for x in g.children if x.name==name),None)
    if not le:return None
    d={x.name:fb.node_value(x) for x in le.children}
    return d

def layer_infos(g,name):
    """Return all layer elements of one semantic in deterministic layer-index order."""
    out=[]
    for seq,le in enumerate(x for x in g.children if x.name==name):
        d={x.name:fb.node_value(x) for x in le.children}
        idx=seq
        if le.props and isinstance(le.props[0],int): idx=int(le.props[0])
        out.append((idx,d))
    out.sort(key=lambda x:x[0])
    return out

def indexed_layer_value(layer,arrname,indexname,poly_i,corner_global,vertex_i):
    if not layer:return None
    direct=layer.get(arrname) or []; indices=layer.get(indexname) or []
    mapping=layer.get('MappingInformationType'); ref=layer.get('ReferenceInformationType')
    if mapping in ('ByPolygonVertex',): base=corner_global
    elif mapping in ('ByVertice','ByVertex'): base=vertex_i
    elif mapping=='ByPolygon': base=poly_i
    elif mapping=='AllSame': base=0
    else: raise ValueError(f'unsupported FBX mapping {mapping!r} for {arrname}')
    if ref=='Direct': di=base
    elif ref=='IndexToDirect':
        if not 0<=base<len(indices): raise ValueError(f'{indexname} OOB')
        di=int(indices[base])
    else: raise ValueError(f'unsupported FBX reference {ref!r} for {arrname}')
    stride=3 if arrname in ('Normals','Tangents','Binormals') else 2
    if not 0<=di*stride+stride<=len(direct): raise ValueError(f'{arrname} direct OOB')
    return tuple(float(x) for x in direct[di*stride:di*stride+stride]),di

def project2(pts):
    nx=ny=nz=0.0
    for i,p in enumerate(pts):
        q=pts[(i+1)%len(pts)]; nx+=(p[1]-q[1])*(p[2]+q[2]); ny+=(p[2]-q[2])*(p[0]+q[0]); nz+=(p[0]-q[0])*(p[1]+q[1])
    ax=max(range(3),key=lambda i:abs((nx,ny,nz)[i]))
    if ax==0:return [(p[1],p[2]) for p in pts]
    if ax==1:return [(p[0],p[2]) for p in pts]
    return [(p[0],p[1]) for p in pts]
def area2(p): return sum(p[i][0]*p[(i+1)%len(p)][1]-p[(i+1)%len(p)][0]*p[i][1] for i in range(len(p)))
def c2(a,b,c): return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
def inside(p,a,b,c,sgn,eps=1e-12):
    # Strict interior test: boundary/collinear polygon vertices must not block an ear.
    return c2(a,b,p)*sgn>eps and c2(b,c,p)*sgn>eps and c2(c,a,p)*sgn>eps

def triangulate(poly_pts):
    n=len(poly_pts)
    if n<3: raise ValueError('polygon <3')
    if n==3:return [(0,1,2)]
    p=project2(poly_pts); ar=area2(p)
    if abs(ar)<1e-16: raise ValueError('zero-area projected polygon')
    sgn=1.0 if ar>0 else -1.0; idx=list(range(n)); out=[]; guard=0
    while len(idx)>3:
        found=False;m=len(idx)
        for ii in range(m):
            a,b,c=idx[ii-1],idx[ii],idx[(ii+1)%m]
            if c2(p[a],p[b],p[c])*sgn<=1e-13: continue
            if any(inside(p[j],p[a],p[b],p[c],sgn) for j in idx if j not in (a,b,c)): continue
            out.append((a,b,c));del idx[ii];found=True;break
        if not found:
            score,ii=min((abs(c2(p[idx[k-1]],p[idx[k]],p[idx[(k+1)%len(idx)]])),k) for k in range(len(idx)))
            if score<1e-9: del idx[ii]; continue
            raise ValueError(f'ear clipping failed for {n}-gon with {len(idx)} corners left')
        guard+=1
        if guard>n*n: raise ValueError('ear clipping guard')
    out.append(tuple(idx)); return out

def _fbx_object_name(raw,kind):
    name=str(raw or '')
    # Binary FBX stores object display name and class as
    #   <name> \x00\x01 <class>
    # (Blender's FBX_NAME_CLASS_SEP).  Retain support for the older/alternate
    # `Class::Name` spelling as well, but fail closed if a binary class suffix
    # is present and does not match the object kind we are decoding.
    sep='\x00\x01'
    if sep in name:
        parts=name.split(sep)
        if len(parts)!=2 or not parts[0] or not parts[1]:
            raise ValueError(f'malformed FBX name/class field {name!r}')
        base,cls=parts
        if cls!=kind:
            raise ValueError(f'FBX name/class mismatch: expected {kind!r}, got {cls!r} in {name!r}')
        return base
    prefix=kind+'::'
    return name[len(prefix):] if name.startswith(prefix) else name

def _material_slots_for_model(objs,conns,model):
    mats={int(x.props[0]):_fbx_object_name(x.props[1] if len(x.props)>1 else '', 'Material') for x in objs.children if x.name=='Material' and x.props}
    if not mats:return []
    if not conns:return []
    mid=int(model.props[0]); out=[]
    for c in conns.children:
        if c.name!='C' or len(c.props)<3:continue
        if str(c.props[0])!='OO':continue
        child,parent=int(c.props[1]),int(c.props[2])
        if parent==mid and child in mats:out.append(mats[child])
    return out

def _polygon_material_indices(g,poly_count,slots):
    layer=layer_info(g,'LayerElementMaterial')
    if not layer:return None
    mapping=layer.get('MappingInformationType'); ref=layer.get('ReferenceInformationType'); vals=layer.get('Materials') or []
    if ref not in ('IndexToDirect','Direct'):
        raise ValueError(f'unsupported FBX material reference {ref!r}')
    if mapping=='AllSame':
        if not vals: raise ValueError('FBX LayerElementMaterial AllSame has no Materials value')
        idx=[int(vals[0])]*poly_count
    elif mapping=='ByPolygon':
        if len(vals)<poly_count: raise ValueError(f'FBX LayerElementMaterial ByPolygon too short: {len(vals)} < {poly_count}')
        idx=[int(vals[i]) for i in range(poly_count)]
    else:
        raise ValueError(f'unsupported FBX material mapping {mapping!r}')
    if not slots:
        raise ValueError('FBX has LayerElementMaterial but no Material -> Model slot connections')
    for i,x in enumerate(idx):
        if not 0<=x<len(slots):raise ValueError(f'FBX polygon material slot {x} OOB for {len(slots)} slots at polygon {i}')
    return idx

def load_fbx_static(path:Path,material_override:str='__default__',component_groups:bool=True,normalize_closed_winding:bool=False,preserve_materials:bool=False)->StaticMeshIR:
    raw,ver,nodes=fb.read_fbx(path); objs=fb.top(nodes,'Objects'); conns=fb.top(nodes,'Connections'); gs=fb.top(nodes,'GlobalSettings')
    if not objs: raise ValueError('FBX has no Objects')
    geoms=[x for x in objs.children if x.name=='Geometry' and len(x.props)>2 and x.props[2]=='Mesh']
    models=[x for x in objs.children if x.name=='Model' and len(x.props)>2 and x.props[2]=='Mesh']
    deform=[x for x in objs.children if x.name=='Deformer']
    if deform: raise ValueError('skinning/deformers are not supported by static FBX adapter')
    if len(geoms)!=1 or len(models)!=1: raise ValueError(f'checkpoint expects one static Geometry+Model, got {len(geoms)}/{len(models)}')
    g,model=geoms[0],models[0]
    gp=fb.properties70(gs)
    expected={'UpAxis':1,'UpAxisSign':1,'CoordAxis':0,'CoordAxisSign':1}
    for k,v in expected.items():
        got=(gp.get(k) or [None])[0]
        if got!=v: raise ValueError(f'FBX axis {k}={got}; current adapter requires {v}')
    unit=float((gp.get('UnitScaleFactor') or [1.0])[0]); unit_m=unit/100.0
    mp=fb.properties70(model)
    rot=tuple(float(x) for x in (mp.get('Lcl Rotation') or [0,0,0]))
    scl=tuple(float(x) for x in (mp.get('Lcl Scaling') or [1,1,1]))
    trn=tuple(float(x) for x in (mp.get('Lcl Translation') or [0,0,0]))
    ro=(mp.get('RotationOrder') or [0])[0]
    if ro not in (0,None): raise ValueError(f'unsupported RotationOrder {ro}')
    if any(x<=0 or not math.isfinite(x) for x in scl): raise ValueError('negative/zero/nonfinite FBX scale unsupported')
    M=trs(trn,rot,scl); NM=normal_matrix(M)
    verts=fb.node_value(g.child('Vertices')) or []; pvi=fb.node_value(g.child('PolygonVertexIndex')) or []
    if len(verts)%3: raise ValueError('Vertices length not /3')
    srcpos=[tuple(float(x) for x in verts[i:i+3]) for i in range(0,len(verts),3)]
    pos=[tuple(x*unit_m for x in point(M,p)) for p in srcpos]
    polys,starts=split_polygons(pvi)
    source_material_slots=_material_slots_for_model(objs,conns,model)
    source_polygon_materials=_polygon_material_indices(g,len(polys),source_material_slots) if layer_info(g,'LayerElementMaterial') else None
    material_slots=source_material_slots if preserve_materials else []
    polygon_materials=source_polygon_materials if preserve_materials else None
    nlay=layer_info(g,'LayerElementNormal'); uv_layers=layer_infos(g,'LayerElementUV')
    if not uv_layers: raise ValueError('real-art FBX requires UV0 in this intake')
    if len(uv_layers)>3: raise ValueError(f'authored static intake supports up to 3 UV sets, got {len(uv_layers)}')
    ulays=[x[1] for x in uv_layers]
    # Build topology and connected components on control points.
    edges=Counter();adj=defaultdict(set)
    for p in polys:
        for i,a in enumerate(p):
            b=p[(i+1)%len(p)]; key=(a,b) if a<b else (b,a); edges[key]+=1; adj[a].add(b);adj[b].add(a)
    manifold=bool(edges) and all(v==2 for v in edges.values())
    comp={};compverts=[]
    for v in range(len(pos)):
        if v in comp:continue
        ci=len(compverts);stack=[v];comp[v]=ci;arr=[]
        while stack:
            x=stack.pop();arr.append(x)
            for y in adj.get(x,()):
                if y not in comp:comp[y]=ci;stack.append(y)
        compverts.append(arr)
    vols=[0.0]*len(compverts)
    for p in polys:
        ci=comp[p[0]];a=pos[p[0]]
        for j in range(1,len(p)-1): vols[ci]+=dot(a,cross(pos[p[j]],pos[p[j+1]]))/6.0
    flips=[normalize_closed_winding and manifold and v<0 for v in vols]
    out_uv_sets=[[] for _ in ulays]; uvkeys=[{} for _ in ulays]; out_n=[]; nkey={}
    def getuv(layer_i,poly_i,cg,vi):
        layer=ulays[layer_i]
        val,di=indexed_layer_value(layer,'UV','UVIndex',poly_i,cg,vi); key=(di,val)
        uvkey=uvkeys[layer_i]; out_uv=out_uv_sets[layer_i]
        if key not in uvkey:uvkey[key]=len(out_uv);out_uv.append(val)
        return uvkey[key]
    def getn(poly_i,cg,vi,flip):
        if not nlay:return None
        val,di=indexed_layer_value(nlay,'Normals','NormalsIndex',poly_i,cg,vi); val=npoint(NM,val)
        if flip:val=tuple(-x for x in val)
        key=(di,flip,val)
        if key not in nkey:nkey[key]=len(out_n);out_n.append(val)
        return nkey[key]
    tris=[]; poly_hist=Counter(map(len,polys)); tri_per_comp=Counter(); nontri=0; fan_fallback=[]
    for pi,p in enumerate(polys):
        ci=comp[p[0]]; ids=list(range(len(p))); flip=flips[ci]
        if flip:ids.reverse()
        pp=[p[j] for j in ids]; cglobals=[starts[pi]+j for j in ids]
        try:
            local=triangulate([pos[v] for v in pp])
        except ValueError as ex:
            # Some Blender FBX exports retain a self-intersecting ngon boundary. The
            # source face has no unique polygon interior; preserve its loop order with
            # a deterministic triangle-fan fallback and record it prominently.
            if len(pp)<=3: raise
            local=[(0,j,j+1) for j in range(1,len(pp)-1)]
            fan_fallback.append({'polygon':pi,'corners':len(pp),'reason':str(ex)})
        nontri+=len(p)!=3
        for aa,bb,cc in local:
            cs=[]
            for q in (aa,bb,cc):
                vi=pp[q]; cg=cglobals[q]
                uv_ids=[getuv(li,pi,cg,vi) for li in range(len(ulays))]
                cs.append(IRCorner(vi,uv_ids[0],getn(pi,cg,vi,flip),uv_ids[1] if len(uv_ids)>1 else None,uv_ids[2] if len(uv_ids)>2 else None))
            group=f'component_{ci:02d}' if component_groups else 'fbx_mesh'
            material=(material_slots[polygon_materials[pi]] if polygon_materials is not None else material_override)
            tris.append(IRTriangle(tuple(cs),material,group));tri_per_comp[ci]+=1
    mats=[]
    for t in tris:
        if t.material not in mats:mats.append(t.material)
    groups=[]
    for t in tris:
        if t.group not in groups:groups.append(t.group)
    md={'source_format':'FBX','source_file':path.name,'source_sha256':hashlib.sha256(raw).hexdigest(),'fbx_version':ver,
        'axis_contract':'FBX +Y up, +X right; model transform baked; units converted to metres','unit_scale_factor_cm':unit,
        'model_rotation_deg':rot,'model_scale':scl,'model_translation':trn,'source_polygons':len(polys),
        'polygon_size_histogram':dict(sorted(poly_hist.items())),'nontri_source_polygons':nontri,
        'connected_components':len(compverts),'closed_two_manifold':manifold,'boundary_edges':sum(v==1 for v in edges.values()),
        'nonmanifold_edges':sum(v>2 for v in edges.values()),'component_signed_volumes_before_normalization':vols,
        'component_winding_flipped':flips,'triangles_per_component':[tri_per_comp[i] for i in range(len(compverts))],
        'triangulation':{'ear_clip_or_triangle':True,'fan_fallback_polygons':fan_fallback},
        'uv_layer_count':len(uv_layers),'uv_layer_indices':[x[0] for x in uv_layers],
        'uv_layer_names':[str(x[1].get('Name') or f'UVSet_{i}') for i,x in enumerate(uv_layers)],
        'source_material_slots':source_material_slots,'source_polygon_material_indices':source_polygon_materials,
        'material_slots':material_slots,'polygon_material_indices':polygon_materials,'preserve_materials':bool(preserve_materials)}
    ir=StaticMeshIR(pos,out_uv_sets[0],out_n,tris,mats,groups,md,out_uv_sets[1:]); vr=ir.validate()
    if vr['status']!='PASS': raise ValueError(vr['errors'])
    return ir

def save_ir_summary(ir,path):
    r=ir.validate(); Path(path).write_text(json.dumps(r,indent=2)+'\n',encoding='utf-8');return r

def write_obj(ir,path,include_normals=True):
    p=Path(path);lines=['# StaticMeshIR normalized OBJ']
    for v in ir.positions:lines.append('v %.9g %.9g %.9g'%v)
    for u in ir.uvs:lines.append('vt %.9g %.9g'%u)
    if include_normals:
        for n in ir.normals:lines.append('vn %.9g %.9g %.9g'%n)
    lm=lg=None
    for t in ir.triangles:
        if t.group!=lg:lines.append('g '+t.group);lg=t.group
        if t.material!=lm:lines.append('usemtl '+t.material);lm=t.material
        q=[]
        for c in t.corners:
            if include_normals and c.vn is not None:q.append(f'{c.v+1}/{c.vt+1 if c.vt is not None else ""}/{c.vn+1}')
            elif c.vt is not None:q.append(f'{c.v+1}/{c.vt+1}')
            else:q.append(str(c.v+1))
        lines.append('f '+' '.join(q))
    p.write_text('\n'.join(lines)+'\n',encoding='ascii')

def main():
    ap=argparse.ArgumentParser();ap.add_argument('fbx',type=Path);ap.add_argument('--material',default='__default__');ap.add_argument('--out-obj',type=Path);ap.add_argument('--report',type=Path);ap.add_argument('--normalize-closed-winding',action='store_true')
    a=ap.parse_args();ir=load_fbx_static(a.fbx,a.material,True,a.normalize_closed_winding)
    if a.out_obj:write_obj(ir,a.out_obj)
    r=ir.validate()
    if a.report:a.report.write_text(json.dumps(r,indent=2)+'\n')
    print(json.dumps(r,indent=2))
if __name__=='__main__':main()
