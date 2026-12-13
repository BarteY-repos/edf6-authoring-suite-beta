from __future__ import annotations

"""Deterministic Blender-side product stress fixture specification.

Coordinates are Blender XYZ (Z-up).  The add-on operator turns these records
into real Blender mesh datablocks; pure tests can transform the same geometry to
EDF Y-up and exercise the exact navmesh preview backend without requiring bpy.
"""


def _quad(x0, x1, y0, y1, z00, z10, z11, z01):
    return {
        "vertices": [(x0,y0,z00),(x1,y0,z10),(x1,y1,z11),(x0,y1,z01)],
        "faces": [(0,1,2,3)],  # +Z/upward for flat surfaces
    }


def _grid_surface(name, asset_id, group, xs, ys, z, *, skip=None):
    vertices=[]; ids={}; faces=[]
    def vid(x,y):
        key=(float(x),float(y),float(z))
        if key not in ids:ids[key]=len(vertices);vertices.append(key)
        return ids[key]
    skip=skip or (lambda _x0,_x1,_y0,_y1: False)
    for yi in range(len(ys)-1):
        for xi in range(len(xs)-1):
            x0,x1=xs[xi],xs[xi+1];y0,y1=ys[yi],ys[yi+1]
            if skip(x0,x1,y0,y1):continue
            a=vid(x0,y0);b=vid(x1,y0);c=vid(x1,y1);d=vid(x0,y1)
            faces.append((a,b,c,d))
    return {"name":name,"asset_id":asset_id,"group":group,"vertices":vertices,"faces":faces}


def terrain_specs():
    # Exact edge subdivisions are deliberate.  The preview/backend does not
    # invent T-junction connectivity: bridge/dojo boundaries must share actual
    # source edge vertices with their neighbouring terrain.
    island_a=_grid_surface("Island A","stress_island_a","island_A",[0,12],[0,5,7,12],0)
    bridge={"name":"Rising Bridge","asset_id":"stress_bridge","group":"bridge",**_quad(12,20,5,7,0,2,2,0)}
    def dojo_hole(x0,x1,y0,y1):
        return x0>=24 and x1<=28 and y0>=4 and y1<=8
    island_b=_grid_surface(
        "Island B","stress_island_b","island_B",
        [20,24,28,32],[0,4,5,7,8,12],2,skip=dojo_hole,
    )
    dojo=_grid_surface("Dojo Floor","stress_dojo_floor","dojo",[24,28],[4,5,7,8],2)
    return [island_a,bridge,island_b,dojo]


def _box(cx,cy,cz,sx,sy,sz):
    x0,x1=cx-sx/2,cx+sx/2; y0,y1=cy-sy/2,cy+sy/2; z0,z1=cz-sz/2,cz+sz/2
    v=[(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),(x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1)]
    # Outward Blender winding.
    f=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
    return {"vertices":v,"faces":f}


def static_specs():
    specs=[]
    for i,(x,y) in enumerate(((24.5,4.5),(27.5,4.5),(24.5,7.5),(27.5,7.5)),1):
        specs.append({"name":f"Dojo Pillar {i}","asset_id":f"stress_dojo_pillar_{i}",**_box(x,y,3.5,0.35,0.35,3.0)})
    specs.append({"name":"Dojo Roof","asset_id":"stress_dojo_roof",**_box(26,6,5.15,4.8,4.8,0.3)})
    return specs


def blender_to_edf(v):
    x,y,z=map(float,v)
    return (x,z,-y)
