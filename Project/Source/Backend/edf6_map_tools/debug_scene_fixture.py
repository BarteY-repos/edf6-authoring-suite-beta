from __future__ import annotations
try:
    from .stress_fixture import terrain_specs,static_specs
except ImportError:
    from stress_fixture import terrain_specs,static_specs

SCHEMA='EDF6_MAP_TOOLS_DEBUG_SCENE_FIXTURE_V1'

def _box(cx,cy,cz,sx,sy,sz):
    x0,x1=cx-sx/2,cx+sx/2;y0,y1=cy-sy/2,cy+sy/2;z0,z1=cz-sz/2,cz+sz/2
    v=[(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),(x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1)]
    f=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
    return {'vertices':v,'faces':f}

def starter_spec()->dict:
    # Minimal valid mapper-owned starting scene: 200x200 m authored terrain,
    # explicit navigation group, Terrain PBR 3-UV, normal Build defaults.
    row={'name':'Starter Terrain','asset_id':'starter_terrain','group':'main','debug_role':'terrain',
         'vertices':[(-100,-100,0),(100,-100,0),(100,100,0),(-100,100,0)],
         'faces':[(0,1,2),(0,2,3)]}
    return {'schema':SCHEMA,'id':'MAPPER_STARTER','terrain':[row],'static':[],
            'map_family':'IG_NEWMAP01','navmesh_mode':'SINGLE_TILE','expected_components':1}

def full_mapper_spec()->dict:
    terr=[]
    for x in terrain_specs():
        row=dict(x);row['debug_role']='terrain';terr.append(row)
    stat=[]
    for x in static_specs():
        row=dict(x);row['debug_role']='static';stat.append(row)
    mm={'name':'Multi Material Block','asset_id':'debug_mm_block','debug_role':'multi_material',**_box(0,0,1.5,3,3,3),'face_materials':[0,1,0,1,0,1]}
    shared={'name':'Shared Marker','asset_id':'debug_shared_block','debug_role':'shared_static',**_box(0,0,1.0,2,2,2),
            'instances':[{'id':'debug_shared_block_01','location':(6.0,2.0,1.0),'rotation_deg':0.0},{'id':'debug_shared_block_02','location':(10.0,2.0,1.0),'rotation_deg':35.0}]}
    return {'schema':SCHEMA,'id':'FULL_MAPPER','terrain':terr,'static':stat,'multi_material':mm,'shared':shared,
            'map_family':'IG_DEBUGMAP01','navmesh_mode':'SINGLE_TILE','expected_components':1}

def streaming_spec()->dict:
    # Four adjacent authored quads. The product autotiler starts from a 2x2 grid,
    # so this deterministically exercises multiple final tiles and reciprocal seams.
    verts=[(0,0,0),(200,0,0),(400,0,0),(0,200,0),(200,200,0),(400,200,0),(0,400,0),(200,400,0),(400,400,0)]
    quads=[(0,1,4,3),(1,2,5,4),(3,4,7,6),(4,5,8,7)]
    groups=['stream_sw','stream_se','stream_nw','stream_ne']
    rows=[]
    for i,(face,group) in enumerate(zip(quads,groups)):
        local=[];idx={}
        for vi in face:
            idx[vi]=len(local);local.append(verts[vi])
        rows.append({'name':group,'asset_id':'debug_'+group,'group':group,'debug_role':'terrain','vertices':local,'faces':[tuple(idx[x] for x in face)]})
    return {'schema':SCHEMA,'id':'NAV_STREAMING','terrain':rows,'static':[],'map_family':'IG_NAVSTREAM01','navmesh_mode':'MULTI_TILE','expected_components':1}

def validate_fixture_spec(spec:dict)->dict:
    if spec.get('schema')!=SCHEMA:raise ValueError('debug fixture schema mismatch')
    terrain=spec.get('terrain') or []
    if not terrain:raise ValueError('debug fixture requires terrain')
    ids=[]
    for row in terrain+(spec.get('static') or []):
        if not row.get('asset_id'):raise ValueError('debug fixture asset_id missing')
        ids.append(row['asset_id'].casefold())
        if len(row.get('vertices') or [])<3 or not row.get('faces'):raise ValueError(f"debug fixture geometry missing for {row.get('asset_id')}")
    if len(ids)!=len(set(ids)):raise ValueError('debug fixture duplicate asset id')
    return {'status':'PASS','id':spec['id'],'terrain_assets':len(terrain),'static_assets':len(spec.get('static') or []),'map_family':spec['map_family'],'navmesh_mode':spec['navmesh_mode']}

def golden_smoke_spec()->dict:
    """Portable all-core native-like smoke scene for the first real Blender/EDF6 gate."""
    base=streaming_spec()
    # Project-owned static objects placed inside the 400x400 connected terrain.
    ordinary={'name':'Golden Standard PBR Block','asset_id':'gold_static_block','debug_role':'static',**_box(100,4,100,12,8,12)}
    mm={'name':'Golden Multi Material Pad','asset_id':'gold_multi_pad','debug_role':'multi_material',**_box(200,1,200,20,2,20),'face_materials':[0,1,0,1,0,1]}
    shared={'name':'Golden Shared Debris','asset_id':'gold_shared_debris','debug_role':'shared_static',**_box(0,1.5,0,4,3,4),
            'instances':[{'id':'gold_shared_a','location':(80.0,1.5,120.0),'rotation_deg':0.0},{'id':'gold_shared_b','location':(120.0,1.5,120.0),'rotation_deg':45.0}]}
    return {'schema':SCHEMA,'id':'GOLDEN_NATIVE_LIKE_SMOKE','terrain':base['terrain'],'static':[ordinary],'multi_material':mm,'shared':shared,
            'map_family':'IG_GOLDEN01','navmesh_mode':'MULTI_TILE','expected_components':1,'scatter_count':24}
