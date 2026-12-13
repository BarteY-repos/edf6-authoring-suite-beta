#!/usr/bin/env python3
"""Source-owned EDF6 FieldRender FMB geometry writer (bounded v0 scope).

This is the productized form of the R2H writer.  It consumes authored static IR
(current public intake: FBX), bakes a uniform positive scale around an explicit
anchor, partitions spatially, emits capacity-1 FieldRender leaves with the
runtime-qualified native-negative winding convention, builds the postorder AABB
tree, and appends source-owned profile sections.

No previous FMB is used as a donor.  ``legacy_untextured_diag_v1`` reproduces
the exact R2H FMB for canonical Island4.  ``engine_resident_cap1_v1`` applies
the separately recovered source-only config bridge and remains direct-runtime
pending for material rendering.
"""
from __future__ import annotations
from pathlib import Path
import concurrent.futures,hashlib,math,os,struct,sys
from typing import Sequence

HERE=Path(__file__).resolve().parent
STATIC=HERE.parent/'static_mdb_adapter'/'Backends'/'static_mdb_v1'
FULL=HERE.parent/'full_map_v3'/'CompilerRuntime'
for p in (STATIC,FULL):
    if str(p) not in sys.path:sys.path.insert(0,str(p))
from fbx_static_adapter import load_fbx_static
from static_mesh_ir import IRCorner, IRTriangle, StaticMeshIR
from cmpl_tool import compress_exact,compress_fast,compress_literal,decompress
from source_profile import build_material_orientation,build_aux,build_source_lut
from field_paint import (PaintGrid,ProjectedMaterial,ProjectedOrientation,pack_paint_grid,
                         pack_material_orientation_section,crop_paint_grid_to_aabb)
from fmb_builder import (FMB_MAGIC,FMB_VERSION,FMB_HEADER_BYTES,build_legacy_cap1_config,
                         build_engine_resident_planar_config,planar_config_index_for_capacity,
                         build_triplanar_config,TRIPLANAR_CONFIG_INDEX_BY_CAPACITY,
                         apply_engine_resident_cap1_bridge,sha256_bytes)

MAX_LEAF_TRIANGLES_DEFAULT=8000
# The retained HEIGEN507 native Field inventory reaches 9,900 Mass cells
# per leaf. Use a rounded spatial partition target for authored planar
# paint, not a purported native decoder limit.
TARGET_PLANAR_LEAF_MASS_CELLS=10_000
MASS_REC=bytes.fromhex('00000000000000000000000000000000ff000000000000000000000000000000ff000000000000000000000000000000ff000000000000000000000000000000ff000000000000000000000000000000')
MAT_IDS=bytes.fromhex('00ffffffffffffffffffffffffffffff')


def _norm(v):
    m=math.sqrt(sum(float(x)*float(x) for x in v))
    if m<=1e-20:return (0.0,1.0,0.0)
    return tuple(float(x)/m for x in v)

def _aabb(pts):
    return (tuple(min(p[k] for p in pts) for k in range(3)),tuple(max(p[k] for p in pts) for k in range(3)))

def _ce(bounds):
    mn,mx=bounds;return tuple((mn[k]+mx[k])*.5 for k in range(3)),tuple((mx[k]-mn[k])*.5 for k in range(3))

def _union(a,b):
    return (tuple(min(a[0][k],b[0][k]) for k in range(3)),tuple(max(a[1][k],b[1][k]) for k in range(3)))

def _sub(a,b):return tuple(a[k]-b[k] for k in range(3))
def _cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def _dot(a,b):return sum(a[k]*b[k] for k in range(3))


def bake_positions(positions:Sequence[tuple[float,float,float]],scale:float,anchor_policy:str):
    if not math.isfinite(float(scale)) or scale<=0:raise ValueError('FMEP scale must be finite and >0')
    bounds=_aabb(positions);mn,mx=bounds
    if anchor_policy=='origin':anchor=(0.0,0.0,0.0)
    elif anchor_policy=='center_aabb':anchor=tuple((mn[k]+mx[k])*.5 for k in range(3))
    elif anchor_policy=='top_center_aabb':anchor=((mn[0]+mx[0])*.5,mx[1],(mn[2]+mx[2])*.5)
    else:raise ValueError(f'unsupported FMEP bake anchor {anchor_policy!r}')
    out=[tuple(anchor[k]+float(scale)*(float(p[k])-anchor[k]) for k in range(3)) for p in positions]
    return out,anchor,bounds,_aabb(out)


def _partition_triangles_spatial(tris, positions, cap, paint_grid=None, mass_target=None):
    if cap < 1:
        raise ValueError('leaf triangle cap must be positive')
    out = []

    def bounds(seq):
        return _aabb([positions[c.v] for t in seq for c in t.corners])

    def centroid(t):
        ps = [positions[c.v] for c in t.corners]
        return tuple(sum(q[k] for q in ps) / 3.0 for k in range(3))

    def cells(grid):
        return grid.divide_x * grid.divide_z if grid is not None else 0

    def rec(seq, path, paint):
        count_excess = len(seq) > cap
        mass_excess = mass_target is not None and cells(paint) > mass_target
        if not (count_excess or mass_excess) or len(seq) == 1:
            out.append((path, seq, paint))
            return
        cs = [centroid(t) for t in seq]
        spans = [max(c[k] for c in cs) - min(c[k] for c in cs) for k in range(3)]
        if mass_excess:
            # Large planar paint is an XZ cost even when the mesh is a tall
            # solid. Keep the existing geometry; split spatial ownership.
            axes = sorted((0, 2), key=lambda k: (paint.divide_x if k == 0 else paint.divide_z, -k),
                          reverse=True)
        else:
            axes = [max(range(3), key=lambda k: (spans[k], -k))]

        for axis in axes:
            ordered = sorted(zip(seq, cs), key=lambda x: (x[1][axis], x[1][(axis+1)%3], x[1][(axis+2)%3]))
            mid = len(ordered) // 2
            if mass_excess:
                # A cut at a real source-grid coordinate keeps complete
                # terrain cells together and avoids median-split overlap.
                lo, hi = bounds(seq)
                coords = {positions[c.v][axis] for t in seq for c in t.corners
                          if lo[axis] < positions[c.v][axis] < hi[axis]}
                if coords:
                    center = (lo[axis] + hi[axis]) * .5
                    split = min(coords, key=lambda x: (abs(x-center), x))
                    candidate = sum(c[axis] < split for _, c in ordered)
                    if 0 < candidate < len(ordered):
                        mid = candidate
            left = [x[0] for x in ordered[:mid]]
            right = [x[0] for x in ordered[mid:]]
            # Crop children from their already bounded parent grid using the
            # existing lattice crop. Avoid revalidating the full map per leaf.
            lp = crop_paint_grid_to_aabb(paint, bounds(left)) if paint is not None else None
            rp = crop_paint_grid_to_aabb(paint, bounds(right)) if paint is not None else None
            if mass_excess and not count_excess and min(cells(lp), cells(rp)) >= cells(paint):
                continue
            rec(left, path+'L', lp)
            rec(right, path+'R', rp)
            return
        # A single indivisible/overlapping source footprint can exceed the
        # observed target. Keep the valid geometry and report that outcome.
        out.append((path, seq, paint))

    seq = list(tris)
    initial_paint = crop_paint_grid_to_aabb(paint_grid, bounds(seq)) if paint_grid is not None else None
    rec(seq, '', initial_paint)
    if sum(len(q) for _, q, _ in out) != len(tris) or any(len(q)>cap for _, q, _ in out):
        raise AssertionError('partition coverage')
    return out


def _crop_paint_prevalidated(q: PaintGrid, bounds, eps: float = 1e-6) -> PaintGrid:
    mn, mx = bounds
    minx, maxx = float(mn[0]), float(mx[0])
    minz, maxz = float(mn[2]), float(mx[2])
    gx0, gz0 = q.origin_x, q.origin_z
    gx1 = gx0 + q.divide_x * q.cell_size_x
    gz1 = gz0 + q.divide_z * q.cell_size_z
    if minx < gx0 - eps or maxx > gx1 + eps or minz < gz0 - eps or maxz > gz1 + eps:
        raise ValueError(f'leaf AABB {bounds!r} lies outside authored paint grid x=[{gx0},{gx1}] z=[{gz0},{gz1}]')
    def span(lo, hi, origin, size, divide):
        a = (lo - origin) / size; b = (hi - origin) / size
        i0 = max(0, min(divide - 1, int(math.floor(a + eps))))
        i1 = int(math.ceil(b - eps)) - 1
        if i1 < i0: i1 = i0
        return i0, max(0, min(divide - 1, i1))
    x0, x1 = span(minx, maxx, gx0, q.cell_size_x, q.divide_x)
    z0, z1 = span(minz, maxz, gz0, q.cell_size_z, q.divide_z)
    rows = tuple(tuple(q.point_rows[z][x] for x in range(x0, x1 + 2)) for z in range(z0, z1 + 2))
    return PaintGrid(x1 - x0 + 1, z1 - z0 + 1, q.cell_size_x, q.cell_size_z,
                     gx0 + x0 * q.cell_size_x, gz0 + z0 * q.cell_size_z, rows)


def _compress_by_mode(item: tuple[bytes, str]) -> bytes:
    decoded, cmpl_mode = item
    if cmpl_mode == 'fast':
        return compress_fast(decoded)
    if cmpl_mode == 'literal':
        return compress_literal(decoded)
    return compress_exact(decoded)


def partition_triangles_spatial(tris, positions, cap: int=MAX_LEAF_TRIANGLES_DEFAULT):
    return [(path, seq) for path, seq, _ in _partition_triangles_spatial(tris, positions, cap)]


def build_leaf(tris,positions,normals,legacy_config_index:int=2, *, paint_grid:PaintGrid|None=None, shader_capacity:int=1, engine_planar_auto:bool=False, triplanar:bool=False, prevalidated_paint:bool=False, compress:bool=True, _paint_grid_is_leaf:bool=False):
    keys={};verts=[];inds=[];signs=[];auto_flips=0
    for t in tris:
        local=[]
        for c in t.corners:
            if c.vn is None:raise ValueError('Field Terrain source requires vertex normals')
            key=(c.v,c.vn);idx=keys.get(key)
            if idx is None:
                idx=len(verts);keys[key]=idx;verts.append((positions[c.v],_norm(normals[c.vn])))
            local.append(idx)
        emit=[local[0],local[2],local[1]]
        def wd(order):
            p0,p1,p2=(verts[i][0] for i in order)
            av=_norm(tuple(sum(verts[i][1][k] for i in order) for k in range(3)))
            return _dot(_cross(_sub(p1,p0),_sub(p2,p0)),av)
        x=wd(emit)
        if x>0:
            emit[1],emit[2]=emit[2],emit[1];auto_flips+=1;x=wd(emit)
        if not x<0:raise ValueError(f'non-native FieldRender winding after correction: {x}')
        inds.extend(emit);signs.append(x)
    if not verts or not tris:raise ValueError('empty FMEP leaf')
    if len(verts)>65535 or max(inds)>65535:raise ValueError('FMEP leaf uint16 overflow')
    pts=[p for p,n in verts];bounds=_aabb(pts);mn,mx=bounds;center,extent=_ce(bounds)
    idx_bytes=struct.pack('<'+'H'*len(inds),*inds)
    effective_paint=paint_grid if _paint_grid_is_leaf else ((_crop_paint_prevalidated(paint_grid,bounds) if prevalidated_paint else crop_paint_grid_to_aabb(paint_grid,bounds)) if paint_grid is not None else None)

    if effective_paint is None:
        mass_bytes=MASS_REC;mat_ids_bytes=MAT_IDS
        mass_size=(float(mx[0]-mn[0]),float(mx[2]-mn[2]));divide=(1,1);origin=(float(mn[0]),float(mn[2]))
        mass_count=1;material_list_count=1;actual_arity=1;max_point_active=1
        paint_report={'mode':'compat_uniform_one_material','weight_sum_histogram':[(255,4)],'material_lists':[[0]]}
    else:
        q=effective_paint;packed=pack_paint_grid(q)
        if not (engine_planar_auto or triplanar):
            if int(shader_capacity)<packed.max_list_arity:
                raise ValueError(f'FMEP shader capacity {shader_capacity} is below packed material-list arity {packed.max_list_arity}')
            if not (1<=int(shader_capacity)<=255):raise ValueError('FMEP shader capacity must fit uint8 and be >=1')
        mass_bytes=packed.mass_bytes;mat_ids_bytes=packed.material_id_list_bytes
        mass_size=(q.cell_size_x,q.cell_size_z);divide=(q.divide_x,q.divide_z);origin=(q.origin_x,q.origin_z)
        mass_count=packed.mass_count;material_list_count=packed.material_list_count;actual_arity=packed.max_list_arity;max_point_active=packed.max_point_active
        paint_report={'mode':'semantic_paint_grid','weight_sum_histogram':[list(x) for x in packed.weight_sum_histogram],
                      'material_lists':[list(x) for x in packed.material_lists],'corner_order':list(packed.corner_order)}

    dec=bytearray(0x6c)
    struct.pack_into('<I6fIII',dec,0,1,*center,*extent,len(tris),len(verts),0)
    struct.pack_into('<II',dec,0x28,1,0x30)
    desc=0x30
    local_width=max(1,int(actual_arity))
    struct.pack_into('<III',dec,desc,local_width,len(inds),0x3c)
    struct.pack_into('<ffIIff',dec,desc+0x0c,*mass_size,*divide,*origin)
    if triplanar:
        # shader_capacity 1 = the one-material table; otherwise every leaf uses a 2..4 row of the other table
        selected_capacity=1 if int(shader_capacity)==1 else max(2,local_width)
        if not local_width<=selected_capacity<=4:raise ValueError(f'triplanar profile cannot pack {local_width} local materials')
        config_index=TRIPLANAR_CONFIG_INDEX_BY_CAPACITY[selected_capacity]
    elif engine_planar_auto:
        selected_capacity=max(2,local_width)
        if selected_capacity>4:raise ValueError(f'engine-resident planar paint supports at most 4 local materials, got {local_width}')
        config_index=planar_config_index_for_capacity(selected_capacity)
    else:
        selected_capacity=int(shader_capacity);config_index=int(legacy_config_index)
        if selected_capacity<local_width:raise ValueError(f'FMEP shader capacity {selected_capacity} is below packed material-list arity {local_width}')
    capacity_word=(local_width&0xff)|((selected_capacity&0xff)<<8)
    struct.pack_into('<IIII',dec,desc+0x24,capacity_word,config_index,mass_count,material_list_count)
    dec+=idx_bytes
    while len(dec)%4:dec.append(0)
    mass_off=len(dec);dec+=mass_bytes;mat_off=len(dec);dec+=mat_ids_bytes;vertex_off=len(dec)
    for p,n in verts:dec+=struct.pack('<6f',*p,*n)
    struct.pack_into('<I',dec,0x24,vertex_off);struct.pack_into('<II',dec,desc+0x34,mass_off-desc,mat_off-desc)
    if len(dec)!=vertex_off+24*len(verts):raise AssertionError('leaf layout closure')
    decoded=bytes(dec)
    # Large authored planar Mass grids can contain megabytes of repeated
    # control weights. The existing literal CMPL mode is bounded and retains
    # exact decoded bytes; preserve the historical fixed points elsewhere.
    use_literal=engine_planar_auto and len(decoded)>=256*1024
    if _paint_grid_is_leaf:
        # Keep large authored leaves compressed with the already retained
        # faster CMPL encoder. The structural payload is verified bytewise.
        cmpl_mode='fast'
    elif use_literal:
        cmpl_mode='literal'
    else:
        cmpl_mode='exact'
    if compress:
        blob=_compress_by_mode((decoded,cmpl_mode))
        assert decompress(blob)==decoded
    else:
        blob=b''
    rec=bytearray(36);struct.pack_into('<I6fII',rec,0,2,*center,*extent,36,len(blob));rec+=blob
    return bytes(rec),bytes(dec),bounds,{
        'triangles':len(tris),'vertices':len(verts),'indices':len(inds),'decoded_bytes':len(dec),'cmpl_bytes':len(blob),'cmpl_mode':cmpl_mode,
        'aabb_min':mn,'aabb_max':mx,'center':center,'extent':extent,'max_index':max(inds),
        'winding_negative':sum(x<0 for x in signs),'winding_positive':sum(x>0 for x in signs),'winding_zero':sum(x==0 for x in signs),
        'winding_auto_flips_from_initial_reverse':auto_flips,
        'paint':paint_report,'mass_size_xz':mass_size,'mass_divide_xz':divide,'mass_origin_xz':origin,
        'mass_count':mass_count,'material_list_count':material_list_count,'material_list_arity':actual_arity,
        'max_point_active':max_point_active,'shader_capacity':selected_capacity,'config_index':config_index,'capacity_word':capacity_word,
    }


def tree_postorder(leaves):
    records=[];meta=[]
    def emit(seq):
        start=len(records)
        if len(seq)==1:
            q=seq[0];idx=len(records);records.append(q['rec']);meta.append({'type':'leaf','leaf_index':q['leaf_index'],'aabb':q['aabb']});return start,idx,q['aabb']
        mid=len(seq)//2;ls,lr,la=emit(seq[:mid]);rs,rr,ra=emit(seq[mid:]);ua=_union(la,ra);c,e=_ce(ua);idx=len(records)
        records.append(struct.pack('<I6fII',0,*c,*e,ls,rs));meta.append({'type':'tree','anchors':[ls,rs],'left_root':lr,'right_root':rr,'aabb':ua})
        return start,idx,ua
    s,r,a=emit(leaves)
    if s!=0 or r!=len(records)-1 or len(records)!=2*len(leaves)-1:raise AssertionError('tree shape')
    return records,meta,a


def build_fmb_from_ir(ir, *, scale:float=1.0, anchor_policy:str='origin', max_leaf_triangles:int=MAX_LEAF_TRIANGLES_DEFAULT,
                      material_profile:str='legacy_untextured_diag_v1',
                      projected_materials:Sequence[ProjectedMaterial]|None=None,
                      projected_orientations:Sequence[ProjectedOrientation]|None=None,
                      paint_grid:PaintGrid|None=None):
    v=ir.validate()
    if v['status']!='PASS':raise ValueError('invalid source IR: '+repr(v['errors'][:10]))
    if not ir.normals:raise ValueError('FMEP requires authored/source normals')
    positions,anchor,source_bounds,scaled_bounds=bake_positions(ir.positions,scale,anchor_policy)
    if (projected_materials is None)!=(projected_orientations is None):
        raise ValueError('projected_materials and projected_orientations must be supplied together')
    if paint_grid is not None and material_profile not in ('legacy_untextured_diag_v1','engine_resident_cap1_v1','engine_resident_planar_paint_v1','native_triplanar_v1'):
        raise ValueError('semantic paint grid is not supported by this FMEP profile')
    groups={}
    for t in ir.triangles:groups.setdefault(t.group,[]).append(t)
    partitions=[];preport=[]
    mass_target = (TARGET_PLANAR_LEAF_MASS_CELLS
                   if paint_grid is not None and material_profile=='engine_resident_planar_paint_v1'
                   and paint_grid.divide_x * paint_grid.divide_z > TARGET_PLANAR_LEAF_MASS_CELLS else None)
    for g,tris in sorted(groups.items()):
        ps=_partition_triangles_spatial(tris,positions,max_leaf_triangles,
            paint_grid=paint_grid if mass_target is not None else None,mass_target=mass_target)
        preport.append({'group':g,'source_triangles':len(tris),'leaf_count':len(ps),'leaf_triangles':[len(q) for _,q,_ in ps]})
        for path,q,leaf_paint in ps:partitions.append((g,path,q,leaf_paint))
    if paint_grid is not None:
        paint_grid=paint_grid.validated()
        pp=pack_paint_grid(paint_grid)
        if projected_materials is not None and pp.material_lists:
            max_mid=max((max(ids) for ids in pp.material_lists if ids),default=-1)
            if max_mid>=len(projected_materials):raise ValueError(f'paint grid references material id {max_mid}, but only {len(projected_materials)} projected materials are defined')
        if material_profile in ('legacy_untextured_diag_v1','engine_resident_cap1_v1') and pp.max_list_arity>1:
            raise ValueError('current integrated FMEP shader-config profile is capacity=1; use engine_resident_planar_paint_v1 for offline-qualified 2..4 planar-layer packing')
        if material_profile=='engine_resident_planar_paint_v1' and pp.max_list_arity>4:
            raise ValueError('engine_resident_planar_paint_v1 supports at most 4 local materials')
        if material_profile=='engine_resident_planar_paint_v1' and pp.max_list_arity<2:
            raise ValueError('engine_resident_planar_paint_v1 currently requires at least 2 locally active materials; Gate 05 FIX2 falsified cap1/cfg6 and the synthetic width1/cap2 (0x0201) path is not native-qualified. Keep one-layer authoring semantic-only until the cap2/cfg4 discriminator passes runtime.')
    if material_profile=='engine_resident_planar_paint_v1':
        if projected_materials is not None and any(m.paint_mode!=0 for m in projected_materials):
            raise ValueError('engine_resident_planar_paint_v1 currently supports planar paint_mode=0 materials only')
    triplanar=material_profile=='native_triplanar_v1';tri_arity=1
    if triplanar:
        if not projected_materials or any(m.paint_mode!=2 for m in projected_materials):
            raise ValueError('native_triplanar_v1 needs explicit materials, all with paint_mode=2')
        if paint_grid is not None:tri_arity=pp.max_list_arity
        if tri_arity>4:raise ValueError('native_triplanar_v1 supports at most 4 local materials')
    leaves=[];lmeta=[];maxdec=0;raw_decs=[];use_parallel=len(partitions)>=8
    for li,(g,path,tris,leaf_paint) in enumerate(partitions):
        rec,dec,bounds,m=build_leaf(tris,positions,ir.normals,2,paint_grid=leaf_paint if mass_target is not None else paint_grid,
                                    _paint_grid_is_leaf=mass_target is not None,shader_capacity=(max(2,tri_arity) if triplanar and tri_arity>1 else 1),triplanar=triplanar,
                                    engine_planar_auto=(material_profile=='engine_resident_planar_paint_v1'),prevalidated_paint=True,compress=not use_parallel)
        maxdec=max(maxdec,len(dec));m.update(group=g,partition_path=path,leaf_index=li)
        leaves.append({'leaf_index':li,'rec':rec,'aabb':bounds});lmeta.append(m);raw_decs.append((dec,m['cmpl_mode']))
    if use_parallel:
        workers=min(len(raw_decs),max(1,(os.cpu_count() or 2)-2),12)
        try:
            with concurrent.futures.ProcessPoolExecutor(workers) as pool:
                blobs=list(pool.map(_compress_by_mode,raw_decs))
        except (concurrent.futures.process.BrokenProcessPool,OSError,RuntimeError):
            blobs=[_compress_by_mode(item) for item in raw_decs]
        for li,(leaf,(dec,_mode),blob) in enumerate(zip(leaves,raw_decs,blobs)):
            assert decompress(blob)==dec
            hdr=bytearray(leaf['rec'][:36]);struct.pack_into('<I',hdr,0x20,len(blob))
            leaf['rec']=bytes(hdr)+blob;lmeta[li]['cmpl_bytes']=len(blob)
    records,tmeta,root=tree_postorder(leaves)
    out=bytearray(b'\0'*(FMB_HEADER_BYTES+4*len(records)));offs=[]
    for rec in records:
        while len(out)%4:out.append(0)
        offs.append(len(out));out+=rec
    # Sections start 4-aligned, as in every game FMB and the canonical writer; a single-leaf FMB
    # (no tree record last) used to leave them unaligned, and native edits then refused the file.
    while len(out)%4:out.append(0)
    material_off=len(out)
    if projected_materials is None:
        material=build_material_orientation()
    else:
        material=pack_material_orientation_section(tuple(projected_materials),tuple(projected_orientations or ()))
    out+=material
    aux_off=len(out);aux=build_aux();out+=aux
    lut_off=len(out);lut=build_source_lut();out+=lut
    config_off=len(out)
    if material_profile=='engine_resident_planar_paint_v1':
        cfg=build_engine_resident_planar_config();config_count=21
    elif triplanar:
        cfg=build_triplanar_config(tri_arity);config_count=len(cfg)//28
    else:
        cfg=build_legacy_cap1_config();config_count=9
    out+=cfg
    struct.pack_into('<11I',out,0,FMB_MAGIC,FMB_VERSION,len(records),FMB_HEADER_BYTES,material_off,aux_off,lut_off,256,config_off,config_count,maxdec)
    struct.pack_into('<'+'I'*len(records),out,FMB_HEADER_BYTES,*offs)
    legacy=bytes(out)
    report={
        'status':'PASS','source_only':True,'profile':material_profile,'bytes':len(legacy),'sha256':sha256_bytes(legacy),
        'source':v,'scale':{'uniform':float(scale),'anchor_policy':anchor_policy,'anchor':anchor,'source_bounds':source_bounds,'scaled_bounds':scaled_bounds},
        'leaf_partition':{'max_leaf_triangles':max_leaf_triangles,'source_components':preport,'final_leaf_count':len(partitions),'observed_max_leaf_triangles':max(len(q) for _,_,q,_ in partitions)},
        'leaves':lmeta,'tree':{'records':tmeta,'root_aabb':root},
        'profile_sections':{'material_orientation_sha256':sha256_bytes(material),'aux_sha256':sha256_bytes(aux),'lut_sha256':sha256_bytes(lut),'config_sha256':sha256_bytes(cfg)},
        'provenance':'authored mesh IR + source-owned profile sections; no prior/native FMB donor',
        'semantic_materials':{'enabled':projected_materials is not None,'material_count':(len(projected_materials) if projected_materials is not None else 1),
                              'orientation_count':(len(projected_orientations or ()) if projected_materials is not None else 2)},
        'semantic_paint':{'enabled':paint_grid is not None,'integrated_capacity':(max((x['shader_capacity'] for x in lmeta),default=None) if paint_grid is not None else None),
                          'required_max_local_arity':(max((x['material_list_arity'] for x in lmeta),default=None) if paint_grid is not None else None)},
    }
    if mass_target is not None:
        report['leaf_partition'].update(target_mass_cells=mass_target,
            observed_max_mass_cells=max(row['mass_count'] for row in lmeta),
            oversized_mass_leaf_count=sum(row['mass_count']>mass_target for row in lmeta),
            total_mass_cells=sum(row['mass_count'] for row in lmeta))
    if material_profile in ('legacy_untextured_diag_v1','engine_resident_planar_paint_v1','native_triplanar_v1'):return legacy,report
    if material_profile=='engine_resident_cap1_v1':
        result,bridge=apply_engine_resident_cap1_bridge(legacy)
        report=dict(report);report.update(profile='engine_resident_cap1_v1',bytes=len(result),sha256=sha256_bytes(result),bridge=bridge)
        return result,report
    raise ValueError(f'unsupported FMEP material profile {material_profile!r}')


def _ensure_smooth_normals(ir):
    if ir.normals and all(c.vn is not None for t in ir.triangles for c in t.corners):
        return ir
    # Compute area-weighted smooth vertex normals when OBJ source (e.g. Terrain3D
    # terrain_solid.obj) omits explicit vn records.
    acc = [(0.0, 0.0, 0.0) for _ in ir.positions]
    for t in ir.triangles:
        p0, p1, p2 = (ir.positions[t.corners[k].v] for k in range(3))
        fn = _cross(_sub(p1, p0), _sub(p2, p0))
        for c in t.corners:
            cur = acc[c.v]
            acc[c.v] = (cur[0] + fn[0], cur[1] + fn[1], cur[2] + fn[2])
    normals = [_norm(v) for v in acc]
    from static_mesh_ir import IRCorner, IRTriangle, StaticMeshIR
    tris = [
        IRTriangle(
            corners=tuple(IRCorner(v=c.v, vt=c.vt, vn=c.v, vt1=c.vt1, vt2=c.vt2) for c in t.corners),
            material=t.material,
            group=t.group,
        )
        for t in ir.triangles
    ]
    return StaticMeshIR(
        positions=list(ir.positions),
        uvs=list(ir.uvs),
        normals=normals,
        triangles=tris,
        materials=list(ir.materials),
        groups=list(ir.groups),
        metadata=dict(ir.metadata),
        extra_uvs=list(ir.extra_uvs),
    )


def build_fmb_from_mesh(path:Path, *, scale:float=1.0, anchor_policy:str='origin',max_leaf_triangles:int=MAX_LEAF_TRIANGLES_DEFAULT,
                        material_profile:str='legacy_untextured_diag_v1',
                        projected_materials:Sequence[ProjectedMaterial]|None=None,
                        projected_orientations:Sequence[ProjectedOrientation]|None=None,
                        paint_grid:PaintGrid|None=None):
    mesh_path = Path(path)
    ext = mesh_path.suffix.casefold()
    if ext == '.fbx':
        ir = load_fbx_static(mesh_path,'FieldTerrain',component_groups=True,normalize_closed_winding=True)
    elif ext == '.obj':
        if str(FULL) not in sys.path:
            sys.path.insert(0, str(FULL))
        from obj_contract import load_obj, to_ir
        obj_ir = to_ir(load_obj(mesh_path), mesh_path.stem)
        raw_ir = StaticMeshIR(
            positions=[tuple(float(x) for x in p) for p in obj_ir['positions']],
            uvs=[tuple(float(x) for x in u) for u in obj_ir['uvs']],
            normals=[tuple(float(x) for x in n) for n in obj_ir['normals']],
            triangles=[
                IRTriangle(
                    corners=(
                        IRCorner(v=f['v'][0], vt=f['vt'][0], vn=f['vn'][0]),
                        IRCorner(v=f['v'][1], vt=f['vt'][1], vn=f['vn'][1]),
                        IRCorner(v=f['v'][2], vt=f['vt'][2], vn=f['vn'][2]),
                    ),
                    group='FieldTerrain',
                )
                for f in obj_ir['faces']
            ],
            groups=['FieldTerrain'],
            metadata={'source_sha256': obj_ir.get('source_obj_sha256', '')},
        )
        ir = _ensure_smooth_normals(raw_ir)
    else:
        raise ValueError(f'Field Terrain source mesh must be FBX or OBJ, not {ext}')
    return build_fmb_from_ir(ir,scale=scale,anchor_policy=anchor_policy,max_leaf_triangles=max_leaf_triangles,material_profile=material_profile,
                             projected_materials=projected_materials,projected_orientations=projected_orientations,paint_grid=paint_grid)


def build_fmb_from_fbx(path:Path, *, scale:float=1.0, anchor_policy:str='origin',max_leaf_triangles:int=MAX_LEAF_TRIANGLES_DEFAULT,
                       material_profile:str='legacy_untextured_diag_v1',
                       projected_materials:Sequence[ProjectedMaterial]|None=None,
                       projected_orientations:Sequence[ProjectedOrientation]|None=None,
                       paint_grid:PaintGrid|None=None):
    return build_fmb_from_mesh(path,scale=scale,anchor_policy=anchor_policy,max_leaf_triangles=max_leaf_triangles,material_profile=material_profile,
                               projected_materials=projected_materials,projected_orientations=projected_orientations,paint_grid=paint_grid)
