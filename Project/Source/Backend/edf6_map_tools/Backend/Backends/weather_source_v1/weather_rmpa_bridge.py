#!/usr/bin/env python3
"""EDF5 local-cubemap weather RMPA -> EDF6 weather-profile RMPA bridge.

Research candidate.  This serializer is deliberately separate from the main-map
RMPA converter: native EDF6 MAE weather RMPAs use a local identity namespace and
compact shape layout rather than MAPB-T2-derived global IDs.
"""
from __future__ import annotations
import argparse, json, struct, hashlib
from pathlib import Path

def be32(v): return struct.pack('>I', int(v)&0xffffffff)
def bef(v): return struct.pack('>f', float(v))
def align16(v): return (v+15)&~15

def validate_local_rmpa(raw: bytes) -> None:
    """Bound the native local weather root, section and record pointers.

    This is structural validation, not a conversion or runtime qualification.
    Preserve the original bytes, including native variant-specific payloads.
    """
    if len(raw) < 0x28 or raw[:4] not in (b'\0PMR', b'RMP\0'):
        raise ValueError('invalid local weather RMPA header')
    endian = '>' if raw[:4] == b'\0PMR' else '<'
    def u(at):
        if at < 0 or at + 4 > len(raw):
            raise ValueError('local weather RMPA pointer out of bounds')
        return struct.unpack_from(endian+'I', raw, at)[0]
    # Native roots use one table header per present section. Check the
    # shape and spawn tables needed by local cubemaps, without imposing the
    # authored writer's exactly-one-group or record payload layout.
    for root, required, record_size in ((8, False, 0), (16, True, 0x24), (24, False, 0), (32, True, 0x34)):
        count, section = u(root), u(root+4)
        if not count:
            if required:
                raise ValueError('local weather RMPA missing shape/spawn table')
            continue
        if count != 1 or section < 0x28 or section + 0x20 > len(raw):
            raise ValueError('invalid local weather RMPA section')
        strings, groups, first = u(section+8), u(section+12), u(section+16)
        if section + strings >= len(raw):
            raise ValueError('local weather RMPA string table out of bounds')
        if required and not groups:
            raise ValueError('local weather RMPA contains no cubemap groups')
        if groups and (first < 0x20 or section+first+groups*0x20 > len(raw)):
            raise ValueError('local weather RMPA group table out of bounds')
        if required:
            total = 0
            for i in range(groups):
                group = section + first + i*0x20
                records, offset = u(group+12), u(group+16)
                if records and (offset < 0x20 or group+offset+records*record_size > len(raw)):
                    raise ValueError('local weather RMPA record table out of bounds')
                total += records
            if not total:
                raise ValueError('local weather RMPA has no shapes/spawns')

def build(js:dict)->bytes:
    routes=js.get('route',{}).get('sub Enum Groups',[]) or []
    if routes:
        raise ValueError('weather RMPA bridge currently requires empty route section')
    shape_groups=js.get('shape',{}).get('sub Enum Groups',[]) or []
    spawn_groups=js.get('SpawnPoint',{}).get('sub Enum Groups',[]) or []
    if len(shape_groups)!=1 or len(spawn_groups)!=1:
        raise ValueError(f'weather RMPA currently requires exactly one shape and one spawn group, got {len(shape_groups)}/{len(spawn_groups)}')
    sg=shape_groups[0]; pg=spawn_groups[0]
    shapes=sg.get('base Data',[]) or []; spawns=pg.get('base Data',[]) or []
    if len(shapes)!=len(spawns):
        raise ValueError(f'local-cubemap shape/spawn count mismatch {len(shapes)} != {len(spawns)}')
    n=len(shapes)
    # This is the native local weather namespace: shape records begin at 3;
    # camera and spawn-group identities consume the next two slots; spawn rows follow.
    first_shape_gid=3
    camera_gid=first_shape_gid+n
    spawn_group_gid=camera_gid+1
    first_spawn_gid=spawn_group_gid+1

    routes_th=0x30
    shapes_th=0x50
    shape_grp=0x70
    shape_rec=0x90
    shape_rec_end=shape_rec+n*0x24
    payload_base=align16(shape_rec_end)
    camera_th=payload_base+n*0x50
    spawns_th=camera_th+0x20
    spawn_grp=spawns_th+0x20
    spawn_rec=spawn_grp+0x20
    spawn_end=spawn_rec+n*0x34
    strtab=align16(spawn_end)

    # Native weather RMPAs use a compact two-byte-zero-prefixed, lexically sorted table.
    strings={'Usage','通常',str(sg.get('sub Enum Group Name','')),str(pg.get('sub Enum Group Name',''))}
    for s in shapes:
        strings.add(str(s.get('shape type name') or 'Rectangle'))
        strings.add(str(s.get('name') or '名無し'))
    for s in spawns: strings.add(str(s.get('name') or '名無し'))
    strings.discard('')
    ordered=sorted(strings)
    out=bytearray(strtab+2)
    str_abs={}
    pos=strtab+2
    for s in ordered:
        str_abs[s]=pos
        blob=s.encode('utf-16-be')+b'\0\0'
        out.extend(blob) if pos==len(out) else None
        if pos < len(out): out[pos:pos+len(blob)]=blob
        pos+=len(blob)
    if len(out)<pos: out.extend(b'\0'*(pos-len(out)))
    out=out[:pos]

    def U(o,v): struct.pack_into('>I',out,o,int(v)&0xffffffff)
    def F(o,v): struct.pack_into('>f',out,o,float(v))
    def rel(base,target): return (target-base)&0xffffffff
    def th(o,count,first):
        U(o+0x00,0xffffffff); U(o+0x04,0); U(o+0x08,rel(o,strtab)); U(o+0x0c,count)
        U(o+0x10,rel(o,first)); U(o+0x14,0); U(o+0x18,0); U(o+0x1c,0)

    # Header
    out[0:4]=b'\0PMR'; U(4,1)
    U(8,1); U(0x0c,routes_th); U(0x10,1); U(0x14,shapes_th)
    U(0x18,1); U(0x1c,camera_th); U(0x20,1); U(0x24,spawns_th)
    # Empty route TH. Native local-weather files retain +0x20 placeholder in both pointer slots.
    U(routes_th+0x00,0xffffffff); U(routes_th+0x04,0); U(routes_th+0x08,rel(routes_th,strtab)); U(routes_th+0x0c,0)
    U(routes_th+0x10,0x20); U(routes_th+0x14,0); U(routes_th+0x18,0x20); U(routes_th+0x1c,0)
    # Shapes TH/group
    th(shapes_th,1,shape_grp)
    gname=str(sg.get('sub Enum Group Name',''))
    U(shape_grp+0x00,0); U(shape_grp+0x04,len(gname)); U(shape_grp+0x08,rel(shape_grp,str_abs[gname])); U(shape_grp+0x0c,n)
    U(shape_grp+0x10,0x20); U(shape_grp+0x14,0); U(shape_grp+0x18,0); U(shape_grp+0x1c,0)
    # Shape records, then compact payload+descriptor blocks.
    for i,s in enumerate(shapes):
        r=shape_rec+i*0x24; p=payload_base+i*0x50; desc=p+0x40
        typ=str(s.get('shape type name') or 'Rectangle'); name=str(s.get('name') or '名無し')
        U(r+0x00,len(typ)); U(r+0x04,rel(r,str_abs[typ])); U(r+0x08,len(name)); U(r+0x0c,rel(r,str_abs[name]))
        U(r+0x10,first_shape_gid+i); U(r+0x14,1); U(r+0x18,rel(r,p)); U(r+0x1c,1); U(r+0x20,rel(r,p+0x24))
        center=[float(x) for x in s.get('shape center position',[0,0,0])[:3]]
        rect=[float(x) for x in s.get('Rectangle size_XYZ',[0,0,0])[:3]]
        for k,v in enumerate(center): F(p+k*4,v)
        U(p+0x0c,0)
        for k,v in enumerate(rect): F(p+0x10+k*4,v)
        U(p+0x1c,0); U(p+0x20,0); F(p+0x24,s.get('Rectangle angle',0)); U(p+0x28,0); U(p+0x2c,0)
        F(p+0x30,s.get('Sphere OR Cylinder diameter',0)); F(p+0x34,s.get('Cylinder height',0)); U(p+0x38,0); U(p+0x3c,0)
        # Descriptor offsets are little-endian and relative to descriptor base.
        struct.pack_into('<I',out,desc+0x00,rel(desc,str_abs['Usage']))
        struct.pack_into('<I',out,desc+0x04,rel(desc,str_abs['通常']))
        U(desc+0x08,0); U(desc+0x0c,0)
    # Camera empty TH (camera_gid is semantic namespace only; no record is serialized).
    U(camera_th+0x00,0xffffffff); U(camera_th+0x04,0); U(camera_th+0x08,rel(camera_th,strtab)); U(camera_th+0x0c,0)
    U(camera_th+0x10,0x20); U(camera_th+0x14,0); U(camera_th+0x18,0); U(camera_th+0x1c,0)
    # Spawn TH/group
    th(spawns_th,1,spawn_grp)
    pname=str(pg.get('sub Enum Group Name',''))
    U(spawn_grp+0x00,0xffffffff); U(spawn_grp+0x04,len(pname)); U(spawn_grp+0x08,rel(spawn_grp,str_abs[pname])); U(spawn_grp+0x0c,n)
    U(spawn_grp+0x10,0x20); U(spawn_grp+0x14,0); U(spawn_grp+0x18,0); U(spawn_grp+0x1c,0)
    last=spawn_rec+(n-1)*0x34 if n else spawn_rec
    for i,s in enumerate(spawns):
        r=spawn_rec+i*0x34; name=str(s.get('name') or '名無し')
        U(r,first_spawn_gid+i)
        p1=[float(x) for x in s.get('positions_1',[0,0,0])[:3]]; p2=[float(x) for x in s.get('positions_2',[0,0,0])[:3]]
        for k,v in enumerate(p1): F(r+0x04+k*4,v)
        U(r+0x10,0)
        for k,v in enumerate(p2): F(r+0x14+k*4,v)
        U(r+0x20,0); U(r+0x24,len(name)); U(r+0x28,rel(r,str_abs[name])); U(r+0x2c,0); U(r+0x30,rel(r,last+0x10))
    return bytes(out)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('source_json',type=Path); ap.add_argument('output',type=Path); a=ap.parse_args()
    out=build(json.loads(a.source_json.read_text(encoding='utf-8'))); a.output.write_bytes(out)
    print(json.dumps({'size':len(out),'sha256':hashlib.sha256(out).hexdigest()},indent=2))
if __name__=='__main__': main()
