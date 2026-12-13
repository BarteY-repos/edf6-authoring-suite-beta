#!/usr/bin/env python3
from __future__ import annotations
import argparse, collections, hashlib, json, math, struct
from pathlib import Path
from tagreader2015 import TagReader
from havok2020_serializer import load_mad_payload

def off(r,i): return r.dataStart+r.items[i].offset
def readstr(r,i):
    if not i:return ''
    it=r.items[i];b=r.d[off(r,i):off(r,i)+it.count]
    return b.split(b"\0")[0].decode("utf-8","replace")
def target_bodies(r):
    ro=off(r,1);nv=struct.unpack_from("<I",r.d,ro)[0];q=off(r,nv);scene=struct.unpack_from("<I",r.d,q+8)[0]
    so=off(r,scene);sysrefs=struct.unpack_from("<I",r.d,so)[0];system=struct.unpack_from("<I",r.d,off(r,sysrefs))[0]
    sy=off(r,system);ba=struct.unpack_from("<I",r.d,sy+8)[0];it=r.items[ba];bq=off(r,ba);out=[]
    for i in range(it.count):
        p=bq+i*160;sh=struct.unpack_from("<I",r.d,p)[0];name=readstr(r,struct.unpack_from("<I",r.d,p+20)[0]);out.append((name,sh,p))
    return out

SENT_KEY=0xffffffff

def item_raw(r, idx, elem_size=None):
    it=r.items[idx]
    bs=elem_size if elem_size is not None else ((it.typ.superType.byteSize or 1) if it.typ else 1)
    q=off(r,idx); return memoryview(r.d)[q:q+it.count*bs]

def decode_shared(q, mn, mx):
    masks=((1<<21)-1,(1<<21)-1,(1<<22)-1)
    vals=(q&masks[0],(q>>21)&masks[1],(q>>42)&masks[2])
    return tuple(mn[i]+(mx[i]-mn[i])*vals[i]/masks[i] for i in range(3))

def section_decode_packed(q, codec):
    x=q&2047; y=(q>>11)&2047; z=(q>>22)&1023
    return (codec[0]+codec[3]*x, codec[1]+codec[4]*y, codec[2]+codec[5]*z)

def union(a,b):
    if a is None:return b
    return (min(a[0],b[0]),min(a[1],b[1]),min(a[2],b[2]),max(a[3],b[3]),max(a[4],b[4]),max(a[5],b[5]))

def paabb(points, inds):
    a=None
    for i in inds:
        p=points[i]; a=union(a,(p[0],p[1],p[2],p[0],p[1],p[2]))
    return a

def shape_props(r, shape):
    q=off(r,shape); arr=struct.unpack_from('<I',r.d,q+20)[0]
    out={}
    if arr:
        aq=off(r,arr); it=r.items[arr]
        for i in range(it.count):
            obj,key=struct.unpack_from('<IH',r.d,aq+i*8); out[f'{key:04x}']=obj
    return out

def body_meta(r, bp):
    return {
      'collisionFilterInfo':struct.unpack_from('<I',r.d,bp+12)[0],
      'materialId':struct.unpack_from('<H',r.d,bp+16)[0],
      'qualityId':r.d[bp+18],
      'userData':struct.unpack_from('<Q',r.d,bp+24)[0],
      'motionType':r.d[bp+32],
      'position':struct.unpack_from('<4f',r.d,bp+48),
      'orientation':struct.unpack_from('<4f',r.d,bp+64),
    }

def audit_shape(r, shape):
    so=off(r,shape); md=struct.unpack_from('<I',r.d,so+28)[0]; mo=off(r,md)
    sec_i,prim_i,shared_idx_i,packed_i,shared_i,runs_i=struct.unpack_from('<6I',r.d,mo+64)
    simd_i=struct.unpack_from('<I',r.d,mo+96)[0]
    mn=struct.unpack_from('<3f',r.d,mo+16); mx=struct.unpack_from('<3f',r.d,mo+32)
    sit=r.items[sec_i]; pit=r.items[prim_i]
    sq=off(r,sec_i); pq=off(r,prim_i)
    packed_raw=item_raw(r,packed_i,4) if packed_i else memoryview(b'')
    shared_idx_raw=item_raw(r,shared_idx_i,2) if shared_idx_i else memoryview(b'')
    shared_raw=item_raw(r,shared_i,8) if shared_i else memoryview(b'')
    expected={}; section_rows=[]; first_errors=[]; max_nprim=0
    pcursor=0
    for si in range(sit.count):
        q=sq+si*96
        codec=struct.unpack_from('<6f',r.d,q+48)
        first_packed=struct.unpack_from('<I',r.d,q+72)[0]
        first_shared=struct.unpack_from('<I',r.d,q+76)[0]
        first_prim=struct.unpack_from('<I',r.d,q+80)[0]
        npacked=r.d[q+88]; nprim=r.d[q+89]; max_nprim=max(max_nprim,nprim)
        if first_prim!=pcursor:first_errors.append((si,first_prim,pcursor))
        prims=[]; max_vi=-1
        for pi in range(nprim):
            # Physical primitive arrays are section-concatenated.  Use the
            # independent prefix cursor for geometry/reachability diagnostics;
            # the serialized firstPrimitiveIndex is audited separately above.
            p=bytes(r.d[pq+(pcursor+pi)*4:pq+(pcursor+pi+1)*4])
            if len(p)!=4: continue
            inds=tuple(p); max_vi=max(max_vi,*inds); prims.append(inds)
        nshared=max(0,max_vi+1-npacked)
        points=[]
        for li in range(npacked):
            qv=struct.unpack_from('<I',packed_raw,4*(first_packed+li))[0]
            points.append(section_decode_packed(qv,codec))
        for li in range(nshared):
            sid=struct.unpack_from('<H',shared_idx_raw,2*(first_shared+li))[0]
            qv=struct.unpack_from('<Q',shared_raw,8*sid)[0]
            points.append(decode_shared(qv,mn,mx))
        for pi,inds in enumerate(prims):
            key=(si<<8)|(pi<<1)
            if max(inds)>=len(points):
                expected[key]=None
            else:
                expected[key]=paabb(points,inds)
        section_rows.append({'section':si,'firstPrimitiveIndex':first_prim,'nprim':nprim,'npacked':npacked,'nshared_used':nshared})
        pcursor += nprim
    bitfield_i=struct.unpack_from('<I',r.d,so+32)[0]
    num_bits=struct.unpack_from('<I',r.d,so+36)[0]
    words=[]
    if bitfield_i:
        raw=item_raw(r,bitfield_i,4); words=[struct.unpack_from('<I',raw,i*4)[0] for i in range(len(raw)//4)]
    interior_count=sum(w.bit_count() for w in words)

    visited=set(); leaf_keys=[]; leaf_record_keys=[]; lane_bounds={}; invalid_children=[]; cycles=[]; key_low_bits=collections.Counter()
    node_count=0
    if simd_i:
        nit=r.items[simd_i]; node_count=nit.count; nq=off(r,simd_i)
        stack=[1] if node_count>1 else []
        active=set()
        while stack:
            ni=stack.pop()
            if ni in visited: continue
            if ni<=0 or ni>=node_count:
                invalid_children.append(ni); continue
            visited.add(ni); b=nq+ni*128; leaf=r.d[b+112]
            data=struct.unpack_from('<4I',r.d,b+96)
            if leaf:
                for lane,key in enumerate(data):
                    if key==SENT_KEY:continue
                    leaf_keys.append(key)
                    key_low_bits[key & 1] += 1
                    record_key = key & ~1
                    leaf_record_keys.append(record_key)
                    lane_bounds.setdefault(record_key,[]).append((
                        struct.unpack_from('<f',r.d,b+lane*4)[0],
                        struct.unpack_from('<f',r.d,b+32+lane*4)[0],
                        struct.unpack_from('<f',r.d,b+64+lane*4)[0],
                        struct.unpack_from('<f',r.d,b+16+lane*4)[0],
                        struct.unpack_from('<f',r.d,b+48+lane*4)[0],
                        struct.unpack_from('<f',r.d,b+80+lane*4)[0]))
            else:
                for child in data:
                    if child: stack.append(child)
    exp_keys=set(expected); seen=set(leaf_record_keys)
    missing=sorted(exp_keys-seen); extra=sorted(seen-exp_keys)
    dup=sum(c-1 for c in collections.Counter(leaf_record_keys).values() if c>1)
    orphan=[i for i in range(node_count) if i not in visited]
    bound_viol=[]; worst=0.0
    for key,a in expected.items():
        if a is None or key not in lane_bounds:continue
        for b in lane_bounds[key]:
            under=max(b[0]-a[0],b[1]-a[1],b[2]-a[2],a[3]-b[3],a[4]-b[4],a[5]-b[5],0.0)
            worst=max(worst,under)
            if under>1e-4: bound_viol.append((key,under))
    return {
      'triangles':struct.unpack_from('<I',r.d,so+40)[0],
      'numShapeKeyBits':struct.unpack_from('<I',r.d,so+4)[0],
      'sections':sit.count,'primitives':pit.count,'maxSectionPrimitives':max_nprim,
      'firstPrimitiveIndexErrors':len(first_errors),'firstPrimitiveIndexExamples':first_errors[:5],
      'expectedKeys':len(exp_keys),'reachableUniqueKeys':len(seen),'missingKeys':len(missing),'extraKeys':len(extra),'duplicateLeafKeys':dup,
      'missingExamples':missing[:8],'extraExamples':extra[:8],
      'leafKeyLowBit0':key_low_bits[0],'leafKeyLowBit1':key_low_bits[1],
      'simdNodes':node_count,'visitedNodes':len(visited),'orphanNodes':len(orphan),'orphanExamples':orphan[:8],'invalidChildren':invalid_children[:8],
      'leafBoundViolationsGt1e4':len(bound_viol),'worstLeafUnderbound':worst,'leafBoundExamples':bound_viol[:8],
      'triangleIsInteriorBits':num_bits,'triangleIsInteriorSet':interior_count,
      'shapeProperties':shape_props(r,shape),
      'meshAabb':mn+mx,
      'sectionsDetail':section_rows,
    }

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('mad',type=Path); ap.add_argument('--names',nargs='*'); ap.add_argument('--out',type=Path)
    a=ap.parse_args(); r=TagReader(load_mad_payload(a.mad)); rows=target_bodies(r)
    wanted=[x.casefold() for x in (a.names or [])]
    out={'file':str(a.mad),'sha256':hashlib.sha256(a.mad.read_bytes()).hexdigest(),'bodyCount':len(rows),'bodies':{}}
    totals=collections.Counter()
    for name,shape,bp in rows:
        if wanted and not any(x in name.casefold() for x in wanted):continue
        if r.items[shape].typ.name!='hknpCompressedMeshShape':continue
        s=audit_shape(r,shape); s['body']=body_meta(r,bp); s['shapeType']=r.items[shape].typ.name
        out['bodies'][name]=s
        for k in ('expectedKeys','reachableUniqueKeys','missingKeys','extraKeys','duplicateLeafKeys','orphanNodes','leafBoundViolationsGt1e4','triangleIsInteriorSet'):
            totals[k]+=s[k]
    out['totals']=dict(totals)
    text=json.dumps(out,indent=2,ensure_ascii=False)
    if a.out:a.out.write_text(text,encoding='utf-8')
    print(json.dumps({'file':out['file'],'sha256':out['sha256'],'bodyCount':out['bodyCount'],'selectedBodies':len(out['bodies']),'totals':out['totals']},indent=2))
if __name__=='__main__':main()
