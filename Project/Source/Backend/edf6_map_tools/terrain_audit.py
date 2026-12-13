from __future__ import annotations
import math
from statistics import median

UV_EXPECTED = ('UV0_BASE', 'UV1_OCCLUSION', 'UV2_MACRO')


def _pct(values, q):
    if not values:
        return None
    v = sorted(values)
    if len(v) == 1:
        return float(v[0])
    x = (len(v)-1) * q
    lo = int(math.floor(x)); hi = int(math.ceil(x)); t = x-lo
    return float(v[lo]*(1-t)+v[hi]*t)


def _uv_tri_area(a,b,c):
    return abs((b.x-a.x)*(c.y-a.y) - (b.y-a.y)*(c.x-a.x)) * 0.5


def _world_tri_area(a,b,c):
    return ((b-a).cross(c-a)).length * 0.5


def _bounds_world(obj):
    pts=[obj.matrix_world @ __import__('mathutils').Vector(c) for c in obj.bound_box]
    return {
        'min':[min(p[i] for p in pts) for i in range(3)],
        'max':[max(p[i] for p in pts) for i in range(3)],
    }


def _mesh_topology(mesh):
    counts={}
    for p in mesh.polygons:
        vs=list(p.vertices)
        for i,a in enumerate(vs):
            b=vs[(i+1)%len(vs)]; k=(a,b) if a<b else (b,a); counts[k]=counts.get(k,0)+1
    return {
        'boundary_edges':sum(v==1 for v in counts.values()),
        'nonmanifold_edges':sum(v>2 for v in counts.values()),
        'edge_count':len(counts),
    }


def audit_object(obj, depsgraph):
    ev=obj.evaluated_get(depsgraph)
    mesh=ev.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
    try:
        mesh.calc_loop_triangles()
        tris=list(mesh.loop_triangles)
        result={
            'object':obj.name,
            'dimensions_m':[float(x) for x in obj.dimensions],
            'triangles':len(tris),
            'vertices':len(mesh.vertices),
            'materials':len(mesh.materials),
            'uv_layers':[u.name for u in mesh.uv_layers],
            'bounds_world':_bounds_world(obj),
        }
        result.update(_mesh_topology(mesh))
        uv_reports=[]
        mw=obj.matrix_world
        for layer in mesh.uv_layers:
            reps=[]; us=[]; vs=[]; valid=0
            data=layer.data
            for t in tris:
                li=t.loops
                if len(li)!=3: continue
                uv=[data[i].uv for i in li]
                for q in uv: us.append(float(q.x));vs.append(float(q.y))
                ua=_uv_tri_area(*uv)
                if ua<=1e-16: continue
                wp=[mw @ mesh.vertices[i].co for i in t.vertices]
                wa=_world_tri_area(*wp)
                if wa<=1e-16: continue
                reps.append(math.sqrt(wa/ua));valid+=1
            uv_reports.append({
                'name':layer.name,
                'bounds':[min(us) if us else None,min(vs) if vs else None,max(us) if us else None,max(vs) if vs else None],
                'valid_triangles':valid,
                'meters_per_uv_unit_p10':_pct(reps,.10),
                'meters_per_uv_unit_p50':_pct(reps,.50),
                'meters_per_uv_unit_p90':_pct(reps,.90),
            })
        result['uv_report']=uv_reports
        # Signed volume is meaningful only as a winding diagnostic on a closed mesh.
        vol=0.0
        for t in tris:
            a,b,c=[mw @ mesh.vertices[i].co for i in t.vertices]
            vol += a.dot(b.cross(c))/6.0
        result['signed_volume_m3']=float(vol)
        return result
    finally:
        ev.to_mesh_clear()


def classify_200m_natural_terrain(report):
    notes=[]; warnings=[]
    dims=report['dimensions_m']; longest=max(dims) if dims else 0.0
    if 150.0 <= longest <= 300.0: notes.append(f'Longest dimension {longest:.1f} m is within the current ~200 m terrain target.')
    else: warnings.append(f'Longest dimension {longest:.1f} m is outside the current 150-300 m terrain target.')
    tri=report['triangles']
    if 80000 <= tri <= 150000: notes.append(f'Visual triangle count {tri:,} is within the first-pass 80k-150k target.')
    else: warnings.append(f'Visual triangle count {tri:,} is outside the first-pass 80k-150k recommendation (not an engine hard limit).')
    uvs=report['uv_layers']
    if len(uvs)<3: warnings.append(f'Only {len(uvs)} UV set(s); native-like static terrain authoring target is three UV sets.')
    for i,name in enumerate(UV_EXPECTED):
        if len(uvs)>i and uvs[i]!=name:
            warnings.append(f'UV{i} is named {uvs[i]!r}; recommended name is {name!r}.')
    if report['boundary_edges'] or report['nonmanifold_edges']:
        warnings.append(f"Visual mesh topology: {report['boundary_edges']} boundary edges, {report['nonmanifold_edges']} non-manifold edges.")
    # UV policy recommendations from the frozen art contract.
    if report['uv_report']:
        r0=report['uv_report'][0]; p=r0['meters_per_uv_unit_p50']
        if p is not None:
            notes.append(f'UV0 median physical repeat estimate: {p:.2f} m / UV unit.')
            if not 5.0 <= p <= 15.0:
                warnings.append('UV0 physical repeat is far from the current close-detail target (~7-10 m/repeat).')
    if len(report['uv_report'])>=2:
        b=report['uv_report'][1]['bounds']
        if b[0] is not None and not (b[0]>=-0.02 and b[1]>=-0.02 and b[2]<=1.02 and b[3]<=1.02):
            warnings.append('UV1_OCCLUSION is not bounded approximately within 0..1.')
    if len(report['uv_report'])>=3:
        r2=report['uv_report'][2]; b=r2['bounds']; p=r2['meters_per_uv_unit_p50']
        unique=(b[0] is not None and b[0]>=-0.02 and b[1]>=-0.02 and b[2]<=1.02 and b[3]<=1.02)
        if p is not None: notes.append(f'UV2 median physical repeat estimate: {p:.2f} m / UV unit.')
        if not unique and p is not None and not 50.0 <= p <= 180.0:
            warnings.append('UV2 macro scale is outside the broad ~80-120 m/repeat authoring target.')
    return {'notes':notes,'warnings':warnings}


def collision_comparison(visual_report, collision_report):
    notes=[]; warnings=[]
    tri=collision_report['triangles']
    if 2000 <= tri <= 10000: notes.append(f'Collision triangle count {tri:,} is within the current 2k-10k first-pass target.')
    else: warnings.append(f'Collision triangle count {tri:,} is outside the current 2k-10k recommendation (not an engine hard limit).')
    if collision_report['boundary_edges'] or collision_report['nonmanifold_edges']:
        warnings.append(f"Collision topology: {collision_report['boundary_edges']} boundary edges, {collision_report['nonmanifold_edges']} non-manifold edges.")
    elif collision_report['signed_volume_m3'] < 0:
        warnings.append('Collision is closed but has negative signed volume; winding appears inward in Blender space.')
    else:
        notes.append('Collision topology is closed 2-manifold by edge incidence.')
    vb=visual_report['bounds_world']; cb=collision_report['bounds_world']
    diff=max(abs(vb[k][i]-cb[k][i]) for k in ('min','max') for i in range(3))
    notes.append(f'Max visual/collision world-AABB face delta: {diff:.3f} m.')
    if diff>5.0: warnings.append('Visual and collision AABBs differ by more than 5 m; verify intended alignment/simplification.')
    return {'notes':notes,'warnings':warnings,'max_aabb_face_delta_m':diff}
