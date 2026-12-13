#!/usr/bin/env python3
from __future__ import annotations
"""Experimental native-grass full-map overlay.

This is deliberately outside the frozen Golden writer path.  It takes an already
successful simple static Map Tools build and injects the recovered native grass
subsystem using source-authored polygon regions plus one native-local grass atlas
resource read from the user's EDF6 installation/cache.

Runtime status remains pending.  The overlay is fail-closed and currently only
accepts the conservative MAC block set grass.merge.sgo/map.mapb/map.mapo.
"""
import hashlib, struct, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
BACKEND=HERE.parents[1]
CRT=BACKEND/'Backends'/'full_map_v3'/'CompilerRuntime'
COMMON=BACKEND/'Backends'/'common'
if str(CRT) not in sys.path:sys.path.insert(0,str(CRT))
if str(COMMON) not in sys.path:sys.path.insert(0,str(COMMON))
from marc_tool import parse_marc,build_marc,MarcBlock
from rab_tool import parse_ssa_bytes,build_ssa
from rmpa_source_only import build as build_rmpa
from grass_region_codec import Vec3,Region,build_semantic_regions,rmpa_route_sidecar
from grass_sgo_builders import build_grass_merge_registry,build_grassdens2small_profile
from grass_semantics_policy_r45 import validate_authoring


def _sha(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def _i32(d,o):return struct.unpack_from('<i',d,o)[0]
def _u32(d,o):return struct.unpack_from('<I',d,o)[0]
def _ws16(d,o):
    if not 0<=o<len(d):raise ValueError('UTF16 pointer OOB')
    e=o
    while e+1<len(d) and d[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(d):raise ValueError('unterminated UTF16')
    return d[o:e].decode('utf-16le')
def _relstr(d,field):
    v=_i32(d,field)
    if v in (0,-1):return ''
    return _ws16(d,field+v)

def _pool_starts(d:bytes,pool:int,chars:int):
    end=pool+chars*2
    if end!=len(d):raise ValueError('MAPB string pool is not terminal')
    out={};p=pool
    while p<end:
        s=_ws16(d,p);out[p]=s;p+=len((s+'\0').encode('utf-16le'))
    if p!=end:raise ValueError('MAPB string pool parse mismatch')
    return out

def _regions_ir(spec:dict):
    issues=validate_authoring(spec)
    if issues: raise ValueError('R45 grass authoring policy rejected input: ' + '; '.join(issues))
    species=spec.get('species') or [{'asset':'sk_grassleaf504a','slot':0}]
    if len(species)!=1 or int(species[0].get('slot',0))!=0:
        raise ValueError('native grass V1 is fail-closed to one GrassDens2Small species at slot 0')
    regs=[]
    for i,r in enumerate(spec.get('regions') or []):
        pts=tuple(Vec3(*map(float,p)) for p in r.get('points') or [])
        regs.append(Region(str(r.get('name') or f'grass_{i+1:02d}'),pts))
    if not regs:raise ValueError('at least one grass polygon region is required')
    return species,build_semantic_regions(regs)

def patch_mapb_native_grass(mapb:bytes,spec:dict)->tuple[bytes,dict,dict]:
    if mapb[:4]!=b'MAPB' or _u32(mapb,4)!=2:raise ValueError('unsupported MAPB')
    t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mapb,0x18)
    if not t1c:raise ValueError('MAPB has no T1 rows')
    t1s=(t2o-t1o)//t1c
    if t1s!=60:raise ValueError(f'native grass overlay requires EDF6 T1 stride 60, got {t1s}')
    # Current product T2 is 72 B. Derive from first global structure only by
    # requiring the known current writer family rather than guessing a stride.
    t2s=72; table_end=t2o+t2c*t2s
    if not 0<table_end<len(mapb):raise ValueError('MAPB T2 extent invalid')
    sgo_starts=[]
    for i in range(t1c):
        f=t1o+i*t1s+4;v=_i32(mapb,f)
        if v not in (0,-1):sgo_starts.append(f+v)
    if not sgo_starts:raise ValueError('MAPB has no live T1 SGO payloads')
    insert_at=min(sgo_starts)
    if insert_at<=table_end:raise ValueError('MAPB live-SGO boundary invalid')
    pool=_u32(mapb,8);chars=_u32(mapb,0x0c);pool_names=_pool_starts(mapb,pool,chars)
    resource_name=str(spec.get('density_resource') or 'ig_grassdens2small')
    resource_old=next((o for o,n in pool_names.items() if n.casefold()==resource_name.casefold()),None)
    if resource_old is None:
        raise ValueError(f'MAPB final pool lacks required recovered grass resource identity {resource_name!r}; V1 refuses pool rewrite')
    p3=_u32(mapb,0x78)
    if not 0<p3<insert_at or p3+24>insert_at:raise ValueError('MAPB grass descriptor location invalid')
    old_vrel,old_vcount,old_rrel,old_rcount,zrel,zcount=struct.unpack_from('<iIiIiI',mapb,p3)
    if old_vcount or old_rcount:raise ValueError('MAPB already has active grass regions; merge semantics are not V1')
    if (zrel,zcount)!=(0,0):raise ValueError('MAPB grass descriptor third pair is not zero/zero')

    species,ir=_regions_ir(spec)
    verts=ir['vertices'];regions=ir['regions']
    vertex_blob=b''.join(struct.pack('<3f',float(v['x']),float(v['y']),float(v['z'])) for v in verts)
    rows=bytearray(12*len(regions));tri=bytearray();tri_abs_rel=[]
    payload_base=insert_at;vertex_abs=payload_base;rows_abs=vertex_abs+len(vertex_blob);tri_abs=rows_abs+len(rows)
    cursor=tri_abs
    for reg in regions:
        tri_abs_rel.append(cursor)
        for t in reg['triangles']:
            vals=(int(t['v0']),int(t['v1']),int(t['v2']),int(t['boundary_mask']))
            if any(x<0 or x>0xffff for x in vals):raise ValueError('grass u16 index overflow')
            tri+=struct.pack('<4H',*vals);cursor+=8
    payload=vertex_blob+bytes(rows)+bytes(tri);delta=len(payload)
    new_pool=pool+delta;resource_new=resource_old+delta
    # Fill rows now that target locations and the shifted pool address are known.
    for i,reg in enumerate(regions):
        ro=rows_abs+i*12
        struct.pack_into('<i',rows,i*12,resource_new-ro)          # field-relative name ptr
        struct.pack_into('<i',rows,i*12+4,tri_abs_rel[i]-ro)      # row-base-relative triangle ptr
        struct.pack_into('<I',rows,i*12+8,len(reg['triangles']))
    payload=vertex_blob+bytes(rows)+bytes(tri)

    out=bytearray(mapb[:insert_at]+payload+mapb[insert_at:])
    struct.pack_into('<I',out,8,new_pool)
    # Rebase header relative/absolute pointers only if their target crosses insertion.
    for f in (0x70,0x88):
        v=_i32(mapb,f)
        if v not in (0,-1):
            tgt=f+v
            if tgt>=insert_at:struct.pack_into('<i',out,f,tgt+delta-f)
    for f in (0x78,0x7c):
        tgt=_u32(mapb,f)
        if tgt>=insert_at:struct.pack_into('<I',out,f,tgt+delta)
    # Rebase all known T1 relative pointer fields crossing insertion.
    for i in range(t1c):
        ro=t1o+i*t1s
        for pf in (0x04,0x0c,0x14,0x20,0x28):
            fld=ro+pf;v=_i32(mapb,fld)
            if v in (0,-1):continue
            tgt=fld+v
            if tgt>=insert_at:struct.pack_into('<i',out,fld,tgt+delta-fld)
    # Conservative current profile has exactly two global aligned rel32 fields
    # targeting final-pool string starts. Discover and rebase rather than hardcode.
    rebased=[]
    pool_targets=set(pool_names)
    for off in range(table_end,insert_at,4):
        v=_i32(mapb,off);tgt=off+v
        if tgt in pool_targets:
            struct.pack_into('<i',out,off,tgt+delta-off);rebased.append((off,pool_names[tgt]))
    # The historical clean-P7 scaffold has two such global references, while
    # newer source-owned layouts (for example the R51 Water Surface graph) can
    # have none.  Preserve only the two recovered semantic identities and fail
    # closed on any new/ambiguous target instead of requiring historical count.
    allowed_global_refs={'elec_wire_default.elec','ig_grassdens2small'}
    seen_names=[n for _,n in rebased]
    if len(seen_names)!=len(set(seen_names)) or any(n not in allowed_global_refs for n in seen_names):
        raise ValueError(f'unexpected global string-pointer closure: {rebased!r}')
    # Prove every discovered old rel32 still resolves to the exact same string.
    for off,name in rebased:
        if _relstr(out,off)!=name:
            raise AssertionError(f'global string-pointer relocation mismatch at {off:#x}: {_relstr(out,off)!r} != {name!r}')
    # Activate descriptor at its unchanged location.
    struct.pack_into('<iI',out,p3,vertex_abs-p3,len(verts))
    struct.pack_into('<iI',out,p3+8,rows_abs-p3,len(regions))
    # Validate active rows through the serialized pointers.
    vrel,vcount,rrel,rcount,zrel,zcount=struct.unpack_from('<iIiIiI',out,p3)
    if (vcount,rcount,zrel,zcount)!=(len(verts),len(regions),0,0):raise AssertionError('grass descriptor activation failed')
    rv=p3+rrel
    total_tri=0
    for i,reg in enumerate(regions):
        ro=rv+i*12;nrel,trel,tc=struct.unpack_from('<iiI',out,ro)
        if _ws16(out,ro+nrel)!=resource_name:raise AssertionError('grass resource pointer mismatch')
        ta=ro+trel
        if tc!=len(reg['triangles']):raise AssertionError('grass triangle count mismatch')
        for k in range(tc):
            a,b,c,m=struct.unpack_from('<4H',out,ta+k*8)
            if min(a,b,c)<=0 or max(a,b,c)>=vcount or m&~7:raise AssertionError('grass triangle invalid')
        total_tri+=tc
    # String pool still terminal and text bytes unchanged.
    if _u32(out,8)+_u32(out,0x0c)*2!=len(out):raise AssertionError('MAPB terminal string pool lost')
    if out[new_pool:]!=mapb[pool:]:raise AssertionError('MAPB final string pool bytes changed')
    rep={'status':'PASS','old_bytes':len(mapb),'new_bytes':len(out),'insert_at':insert_at,'inserted_bytes':delta,
         'descriptor_offset':p3,'vertices':len(verts),'regions':len(regions),'triangles':total_tri,
         'resource_name':resource_name,'global_pool_refs_rebased':rebased,'sha256':_sha(out)}
    return bytes(out),rep,ir

def _add_native_grass_texture(target_rab:bytes,native_rab:bytes)->tuple[bytes,dict]:
    t=parse_ssa_bytes(target_rab);n=parse_ssa_bytes(native_rab)
    tex_ix=next((i for i,x in enumerate(t['types']) if x.casefold()=='texture'),None)
    if tex_ix is None:raise ValueError('target RAB lacks TEXTURE type')
    hits=[e for e in n['entries'] if e['name'].casefold()=='grass.merge.dds']
    if len(hits)!=1:raise ValueError(f'native EDF6 RAB must contain exactly one grass.merge.dds, got {len(hits)}')
    src=hits[0]
    entries=[dict(e) for e in t['entries'] if e['name'].casefold()!='grass.merge.dds']
    tmpl=next((e for e in t['entries'] if e['tidx']==tex_ix),None)
    if tmpl is None:raise ValueError('target RAB has no TEXTURE template')
    add=dict(tmpl);add['name']='grass.merge.dds';add['blob']=bytes(src['blob']);add['tidx']=tex_ix;add['hd']=0
    entries.append(add)
    out=build_ssa(entries,t['ver'],t['types'],preserve_order=False);q=parse_ssa_bytes(out)
    got=[e for e in q['entries'] if e['name'].casefold()=='grass.merge.dds']
    if len(got)!=1 or got[0]['blob']!=src['blob']:raise AssertionError('grass.merge.dds RAB transfer mismatch')
    return out,{'status':'PASS','resource':'grass.merge.dds','native_blob_sha256':_sha(src['blob']),'entries':len(q['entries']),'bytes':len(out),'sha256':_sha(out),'distributed_native_payload':False}

def _merge_rmpa_semantic(grass_semantic:dict,extra_semantic:dict|None)->dict:
    out={'route':{'sub Enum Groups':list((grass_semantic.get('route') or {}).get('sub Enum Groups') or [])},
         'shape':{'sub Enum Groups':[]},'SpawnPoint':{'sub Enum Groups':[]}}
    if extra_semantic is None:return out
    if not isinstance(extra_semantic,dict):raise ValueError('extra RMPA semantic must be an object')
    # Preserve current normal Map Studio source-owned semantic sections.  Grass
    # owns its route groups; existing source-owned routes/shapes/spawns append.
    for sec in ('route','shape','SpawnPoint'):
        rows=((extra_semantic.get(sec) or {}).get('sub Enum Groups') or [])
        if not isinstance(rows,list):raise ValueError(f'extra RMPA {sec} groups must be a list')
        out[sec]['sub Enum Groups'].extend(rows)
    return out

def overlay_native_grass(mac:bytes,rab:bytes,native_grass_rab:bytes,spec:dict,*,extra_rmpa_semantic:dict|None=None)->tuple[bytes,bytes,dict]:
    hdr,blocks=parse_marc(mac)
    names=[b.name for b in blocks]
    required={'grass.merge.sgo','map.mapb','map.mapo'}
    if set(names)-required-{'map.rmpa','externals.sgo'} or not required.issubset(names):
        raise ValueError(f'native grass V1 only supports current source-owned static MAC blocks plus optional map.rmpa/externals.sgo, got {names!r}')
    has_existing_rmpa='map.rmpa' in names
    if has_existing_rmpa and extra_rmpa_semantic is None:
        raise ValueError('existing map.rmpa would be overwritten without source semantic; fail closed')
    if extra_rmpa_semantic is not None and not has_existing_rmpa:
        raise ValueError('extra RMPA semantic supplied but input MAC has no source-owned map.rmpa provenance')
    bmap={b.name:b for b in blocks}
    new_mapb,mrep,ir=patch_mapb_native_grass(bmap['map.mapb'].payload,spec)
    t2c=struct.unpack_from('<I',new_mapb,0x24)[0]
    prefix=str(spec.get('group_prefix') or 'grass_ig_GrassDens2small')
    grass_routes=rmpa_route_sidecar(ir,prefix)
    combined_semantic=_merge_rmpa_semantic(grass_routes,extra_rmpa_semantic)
    rmpa,rrep=build_rmpa(combined_semantic,mapb_t2_count=t2c)
    species=spec.get('species') or [{'asset':'sk_grassleaf504a','slot':0}]
    asset=str(species[0]['asset']);slot=int(species[0].get('slot',0))
    merge=build_grass_merge_registry([(asset,slot)])
    grb=build_grassdens2small_profile(asset)
    resource=str(spec.get('density_resource') or 'ig_grassdens2small')
    out_blocks=[MarcBlock('grass.merge.sgo',merge,0,0,0),MarcBlock('map.mapb',new_mapb,0,0,0),MarcBlock(resource+'.grb',grb,0,0,0),MarcBlock('map.rmpa',rmpa,0,0,0)]
    if 'externals.sgo' in bmap:
        out_blocks.append(MarcBlock('externals.sgo',bmap['externals.sgo'].payload,bmap['externals.sgo'].u1,bmap['externals.sgo'].u2,bmap['externals.sgo'].u3))
    out_blocks.append(MarcBlock('map.mapo',bmap['map.mapo'].payload,0,0,0))
    new_mac=build_marc(out_blocks)
    _,chk=parse_marc(new_mac)
    if [b.name for b in chk]!=[b.name for b in out_blocks]:raise AssertionError('MARC block order mismatch')
    new_rab,rabrep=_add_native_grass_texture(rab,native_grass_rab)
    rep={'status':'PASS','runtime_status':'PENDING_CONTROLLED_EDF6','mapb':mrep,'rmpa':rrep,
         'rmpa_merge':{'input_had_rmpa':has_existing_rmpa,'extra_semantic_supplied':extra_rmpa_semantic is not None,
                       'grass_route_groups':len((grass_routes.get('route') or {}).get('sub Enum Groups') or []),
                       'combined_route_groups':len((combined_semantic.get('route') or {}).get('sub Enum Groups') or []),
                       'combined_shape_groups':len((combined_semantic.get('shape') or {}).get('sub Enum Groups') or []),
                       'combined_spawn_groups':len((combined_semantic.get('SpawnPoint') or {}).get('sub Enum Groups') or [])},
         'mac':{'bytes':len(new_mac),'sha256':_sha(new_mac),'blocks':[b.name for b in out_blocks]},'rab':rabrep,
         'species':species,'native_dependency':'grass.merge.dds read from local EDF6/native cache at build time; never bundled by tooling'}
    return new_mac,new_rab,rep
