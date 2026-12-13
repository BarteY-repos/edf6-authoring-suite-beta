from __future__ import annotations
import argparse, json, struct, hashlib
from pathlib import Path

def be32(v): return struct.pack('>I', int(v)&0xffffffff)
def bei32(v): return struct.pack('>i', int(v))
def bef(v): return struct.pack('>f', float(v))
def align(v,a=16): return (v+a-1)&~(a-1)

def build(js:dict, *, mapb_t2_count:int):
    routes=js.get('route',{}).get('sub Enum Groups',[]) or []
    shape_groups=js.get('shape',{}).get('sub Enum Groups',[]) or []
    spawn_groups=js.get('SpawnPoint',{}).get('sub Enum Groups',[]) or []
    flat=[]; group_ranges=[]
    base=0
    for g in routes:
        rows=[]
        for wp in g.get('base Data',[]) or []:
            rows.append({
                'local_no':int(wp.get('WayPoint Number',0)),
                'name':wp.get('name') or '名無し',
                'pos':tuple(float(x) for x in wp.get('positions',[0,0,0])[:3]),
                'width':float(wp.get('rmpa_float_WayPointWidth',-1)),
                'nexts':[int(x) for x in wp.get('next WayPoint Number List',[]) or []],
                'group_base':base,
            })
        group_ranges.append((base,len(rows)))
        flat.extend(rows); base+=len(rows)
    nw=len(flat); gid_base=int(mapb_t2_count)+3
    wp_gids=[gid_base+i for i in range(nw)]
    route_identity_gid=gid_base+nw
    all_shapes=[]
    for g in shape_groups:
        for s in g.get('base Data',[]) or []:
            all_shapes.append((g,s))
    first_shape_gid=route_identity_gid+1
    camera_gid=first_shape_gid+len(all_shapes)
    spawn_group_gid=camera_gid+1
    all_spawns=[]
    for g in spawn_groups:
        for s in g.get('base Data',[]) or []: all_spawns.append((g,s))
    first_spawn_gid=spawn_group_gid+1

    # native-like string order; correctness uses relative refs, not absolute order.
    strings=[]
    def add(s):
        s=str(s)
        if s not in strings: strings.append(s)
    add('-1')
    for g in routes: add(g.get('sub Enum Group Name',''))
    for g,s in all_shapes: add(s.get('shape type name') or 'Rectangle')
    add('Usage')
    for g in spawn_groups: add(g.get('sub Enum Group Name',''))
    for g,s in all_spawns: add(s.get('name') or '名無し')
    for g in shape_groups: add(g.get('sub Enum Group Name',''))
    add('rmpa_float_WayPointWidth')
    for wp in flat: add(wp['name'])
    for g,s in all_shapes: add(s.get('name') or '名無し')
    add('通常')

    out=bytearray(b'\0'*0x30)
    # ---- routes TH + wp records ----
    routes_th=len(out); out += b'\0'*0x20
    wp_base=len(out); assert wp_base==0x50
    wp_pos=[]
    for i,wp in enumerate(flat):
        w=len(out); wp_pos.append(w); rec=bytearray()
        rec+=be32(i); rec+=be32(len(wp['nexts'])); rec+=be32(0)
        rec+=be32(wp_gids[i]); rec+=be32(3); rec+=be32(0)
        rec+=b''.join(bef(x) for x in wp['pos']); rec+=be32(0); rec+=be32(1); rec+=be32(0)
        assert len(rec)==0x30; out+=rec
    # per-waypoint next-list + descriptor bundles
    bundle_info=[]
    for i,wp in enumerate(flat):
        next_start=len(out)
        next_global=[wp['group_base']+n for n in wp['nexts']]
        for n in next_global: out+=be32(n)
        if next_global:
            out += b'\0' * (align(len(out),16)-len(out))
        desc=len(out); out+=b'\0'*0x10
        bundle_info.append((next_start,desc,next_global))
    # route groups logical 0x18 contiguous
    out += b'\0'*(align(len(out),16)-len(out))
    grp_base=len(out); grp_pos=[]
    for gi,g in enumerate(routes):
        gp=len(out);grp_pos.append(gp); start,cnt=group_ranges[gi]
        out += be32(0xffffffff)+be32(len(g.get('sub Enum Group Name','')))+be32(0)+be32(cnt)+be32(0)+bei32(wp_base-gp)
    # EDF6 group-member arrays start after an 8-byte zero anchor.  Each
    # group's flattened waypoint-index list is 8-byte aligned.  This is
    # observed in CAVE/HEIGEN and independently in the three-group EUROPE
    # target; omitting it was the source of the stale Desert 10,386-byte
    # packing.
    out += b'\0'*8
    id_starts=[]
    for gi,(start,cnt) in enumerate(group_ranges):
        out += b'\0'*((8-len(out)%8)%8)
        id_starts.append(len(out))
        for x in range(start,start+cnt): out+=be32(x)
    out += b'\0'*(align(len(out),16)-len(out))

    # ---- shapes ----
    shapes_th=len(out); out+=b'\0'*0x20
    shape_grp_pos=[]; group_shape_items=[]
    for g in shape_groups:
        gp=len(out); shape_grp_pos.append(gp)
        rows=g.get('base Data',[]) or []
        out += be32(0)+be32(len(g.get('sub Enum Group Name','')))+be32(0)+be32(len(rows))+be32(0)
        group_shape_items.append([])
    out += b'\0'*(align(len(out),16)-len(out))
    shape_seq=0
    for gi,g in enumerate(shape_groups):
        for s in g.get('base Data',[]) or []:
            rec=len(out); group_shape_items[gi].append(rec)
            typ=s.get('shape type name') or 'Rectangle'; name=s.get('name') or '名無し'
            # logical 0x24 rec then pad to 0x30
            out += be32(len(typ))+be32(0)+be32(len(name))+be32(0)+be32(first_shape_gid+shape_seq)+be32(1)+be32(0x30)+be32(1)+be32(0x54)
            out += b'\0'*(0x30-0x24)
            pos=tuple(float(x) for x in s.get('shape center position',[0,0,0])[:3])
            rect=tuple(float(x) for x in s.get('Rectangle size_XYZ',[0,0,0])[:3])
            angle=float(s.get('Rectangle angle',0)); diam=float(s.get('Sphere OR Cylinder diameter',0)); hgt=float(s.get('Cylinder height',0))
            payload=(b''.join(bef(x) for x in pos)+be32(0)+
                     b''.join(bef(x) for x in rect)+be32(0)+be32(0)+bef(angle)+be32(0)+be32(0)+
                     bef(diam)+bef(hgt)+be32(0)+be32(0))
            assert len(payload)==0x40; out+=payload
            desc=len(out); out+=b'\0'*0x10
            shape_seq+=1
    out += b'\0'*(align(len(out),16)-len(out))

    # ---- camera empty TH ----
    camera_th=len(out); out+=b'\0'*0x20

    # ---- spawns ----
    spawns_th=len(out); out+=b'\0'*0x20
    spawn_grp_pos=[]; group_spawn_items=[]
    for g in spawn_groups:
        gp=len(out); spawn_grp_pos.append(gp); rows=g.get('base Data',[]) or []
        out += be32(0xffffffff)+be32(len(g.get('sub Enum Group Name','')))+be32(0)+be32(len(rows))+be32(0)
        group_spawn_items.append([])
    out += b'\0'*(align(len(out),16)-len(out))
    si=0; spawn_positions=[]
    for gi,g in enumerate(spawn_groups):
        for s in g.get('base Data',[]) or []:
            rec=len(out); group_spawn_items[gi].append(rec); spawn_positions.append(rec)
            p1=tuple(float(x) for x in s.get('positions_1',[0,0,0])[:3]); p2=tuple(float(x) for x in s.get('positions_2',[0,0,0])[:3]); name=s.get('name') or '名無し'
            out += be32(first_spawn_gid+si)+b''.join(bef(x) for x in p1)+be32(0)+b''.join(bef(x) for x in p2)+be32(0)+be32(len(name))+be32(0)+be32(0)+be32(0)
            assert len(out)-rec==0x34; si+=1
    out += b'\0'*(align(len(out),16)-len(out))

    # string table has two-byte zero prefix in native files
    strtab=len(out); out+=b'\0\0'; str_abs={}
    for s in strings:
        str_abs[s]=len(out); out += s.encode('utf-16-be')+b'\0\0'
    def rel32(field_base,target): struct.pack_into('>i',out,field_base,int(target-field_base))
    def relu32(field_base,target): struct.pack_into('>I',out,field_base,int(target-field_base)&0xffffffff)

    # headers: +8 relative to TH start
    def th(pos,count,first,count2=0,first2=0):
        struct.pack_into('>IIiIIIII',out,pos,0xffffffff,0,strtab-pos,count,first-pos if first else 0,count2,first2-pos if first2 else 0,0)
    th(routes_th,len(routes),grp_base,nw,wp_base)
    first_sgrp=shape_grp_pos[0] if shape_grp_pos else shapes_th+0x20
    th(shapes_th,len(shape_groups),first_sgrp,0,0)
    th(camera_th,0,camera_th+0x20,0,0)
    first_spgrp=spawn_grp_pos[0] if spawn_grp_pos else spawns_th+0x20
    th(spawns_th,len(spawn_groups),first_spgrp,0,0)

    # waypoint refs + descriptors
    for i,wp in enumerate(flat):
        w=wp_pos[i]; ns,desc,ng=bundle_info[i]
        struct.pack_into('>i',out,w+8,ns-w)
        struct.pack_into('>i',out,w+0x14,str_abs[wp['name']]-w)
        struct.pack_into('>i',out,w+0x2c,desc-(w+0x28))
        struct.pack_into('<I',out,desc+0,str_abs['rmpa_float_WayPointWidth']-desc)
        struct.pack_into('<I',out,desc+4,str_abs['-1']-desc)
    # groups
    for gi,g in enumerate(routes):
        gp=grp_pos[gi]; struct.pack_into('>i',out,gp+8,str_abs[g.get('sub Enum Group Name','')]-gp); struct.pack_into('>i',out,gp+0x10,id_starts[gi]-gp)
    # shape groups + items
    shape_seq=0
    for gi,g in enumerate(shape_groups):
        gp=shape_grp_pos[gi]; struct.pack_into('>i',out,gp+8,str_abs[g.get('sub Enum Group Name','')]-gp)
        if group_shape_items[gi]: struct.pack_into('>i',out,gp+0x10,group_shape_items[gi][0]-gp)
        for s,rec in zip(g.get('base Data',[]) or [],group_shape_items[gi]):
            typ=s.get('shape type name') or 'Rectangle'; name=s.get('name') or '名無し'
            struct.pack_into('>i',out,rec+4,str_abs[typ]-rec); struct.pack_into('>i',out,rec+0xc,str_abs[name]-rec)
            desc=rec+0x70
            struct.pack_into('<I',out,desc+0,str_abs['Usage']-desc)
            struct.pack_into('<I',out,desc+4,str_abs['通常']-desc)
            shape_seq+=1
    # spawn groups + records
    for gi,g in enumerate(spawn_groups):
        gp=spawn_grp_pos[gi]; struct.pack_into('>i',out,gp+8,str_abs[g.get('sub Enum Group Name','')]-gp)
        if group_spawn_items[gi]: struct.pack_into('>i',out,gp+0x10,group_spawn_items[gi][0]-gp)
    anchor=(spawn_positions[-1]+0x10) if spawn_positions else 0
    si=0
    for gi,g in enumerate(spawn_groups):
        for s,rec in zip(g.get('base Data',[]) or [],group_spawn_items[gi]):
            name=s.get('name') or '名無し'; struct.pack_into('>i',out,rec+0x28,str_abs[name]-rec); struct.pack_into('>i',out,rec+0x30,anchor-rec if anchor else 0); si+=1

    # file header section offsets absolute
    struct.pack_into('>IIIIIIIIIIII',out,0,0x00504d52,1,1,routes_th,1,shapes_th,1,camera_th,1,spawns_th,0,0)
    report={
      'size':len(out),'sha256':hashlib.sha256(out).hexdigest(),'mapb_t2_count':mapb_t2_count,
      'gid_base':gid_base,'waypoints':nw,'route_groups':len(routes),'shapes':len(all_shapes),'spawns':len(all_spawns),
      'gids':{'first_waypoint':gid_base,'route_identity':route_identity_gid,'first_shape':first_shape_gid,'camera':camera_gid,'spawn_group':spawn_group_gid,'first_spawn':first_spawn_gid},
      'sections':{'routes':routes_th,'shapes':shapes_th,'camera':camera_th,'spawns':spawns_th,'strings':strtab}
    }
    return bytes(out),report

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('json'); ap.add_argument('output'); ap.add_argument('--mapb-t2-count',type=int,required=True); ap.add_argument('--report'); a=ap.parse_args()
    js=json.load(open(a.json,encoding='utf-8')); b,r=build(js,mapb_t2_count=a.mapb_t2_count); Path(a.output).write_bytes(b)
    if a.report: Path(a.report).write_text(json.dumps(r,indent=2,ensure_ascii=False),encoding='utf8')
    print(json.dumps(r,indent=2,ensure_ascii=False))
if __name__=='__main__': main()
