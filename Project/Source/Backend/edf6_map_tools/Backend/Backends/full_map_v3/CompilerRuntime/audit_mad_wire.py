#!/usr/bin/env python3
"""Independent physical/wire audit for generated EDF6 MAD tagfiles.

This deliberately does not import the MAD serializer or shape builders.  It
checks properties that a semantic source-conservation audit can miss: physical
DATA alignment, ITEM spans/kinds, root/system/world references, object-pool
free-list state, and bodyCinfo index/reference invariants.
"""
from __future__ import annotations
import argparse, collections, json, math, struct
from pathlib import Path
from source_mad_reader import load_mad_payload
from tagreader2015 import TagReader


def _off(r,i):
    if not (0 < i < len(r.items)): raise ValueError(f'ITEM ref OOB {i}')
    return r.dataStart+r.items[i].offset

def _eff_size(t):
    seen=set()
    while t is not None and int(t.byteSize or 0)==0:
        if id(t) in seen: return 0
        seen.add(id(t)); t=t.parent
    return int(t.byteSize or 0) if t is not None else 0

def _eff_align(t):
    """Return physical alignment, not tagged reflection alignment metadata.

    Havok-2020 TYPE alignment values may carry metadata in their high bits
    (e.g. 0x4010).  The low 12 bits are the physical alignment.  A zero local
    alignment inherits from the parent, matching the maintained serializer.
    """
    seen=set()
    while t is not None:
        raw=int(t.alignment or 0)
        local=raw & 0xFFF
        if local: return local
        if id(t) in seen: return 1
        seen.add(id(t)); t=t.parent
    return 1

def _readstr(r,i):
    if not i:return ''
    it=r.items[i]; o=_off(r,i); n=it.count*_eff_size(it.typ)
    if not n: n=it.count
    return r.d[o:o+n].split(b'\0',1)[0].decode('utf-8','replace')

def _u32(r,i,rel=0): return struct.unpack_from('<I',r.d,_off(r,i)+rel)[0]

def _expected_motion_free(next_index:int)->bytes:
    out=bytearray(104)
    struct.pack_into('<I',out,0,next_index&0xffffffff)
    struct.pack_into('<4f',out,8,1.0,1.0,200.0,100.0)
    struct.pack_into('<II f',out,40,0x3B23D70B,0x3B23D70B,1.0)
    struct.pack_into('<hhBBBBB',out,52,26623,-26213,4,0x73,0x75,0x06,0x73)
    out[56]=0xFF  # pool-free marker overlays one deactivation byte
    struct.pack_into('<9fI',out,64,-0.5,-0.125,-0.25,-0.0875,0.01,0.025,0.000025,0.05,0.05,5)
    return bytes(out)

def _native_kind_oracle(paths):
    out=collections.defaultdict(set)
    for p in paths:
        r=TagReader(load_mad_payload(p))
        for it in r.items[1:]:
            if it.typ: out[(it.typ.name,it.count)].add(bool(it.isPtr))
    return out

def audit(path:Path,native_oracles=()):
    r=TagReader(load_mad_payload(path)); errors=[]; warnings=[]
    rep={'file':str(path),'size':path.stat().st_size,'sdk':r.sdkVersion,'items':len(r.items)-1,'types':len(r.types)-1}
    # DATA scope size from tagfile leaf header (total section size includes 8-byte header).
    if len(r.d)<32 or r.d[28:32]!=b'DATA': errors.append('DATA section header missing')
    data_total=(struct.unpack_from('>I',r.d,24)[0]&0x3fffffff) if len(r.d)>=32 else 0
    data_len=max(0,data_total-8); rep['data_len']=data_len

    spans=[]; align_bad=[]; zero_phys=[]
    for i,it in enumerate(r.items[1:],1):
        if not it.typ: continue
        size=_eff_size(it.typ); align=_eff_align(it.typ)
        if size<=0:
            zero_phys.append({'item':i,'type':it.typ.name,'count':it.count}); continue
        start=it.offset; end=start+it.count*size
        if start<0 or end>data_len: errors.append(f'ITEM {i} {it.typ.name} span {start}:{end} outside DATA {data_len}')
        if align>1 and start%align:
            align_bad.append({'item':i,'type':it.typ.name,'count':it.count,'offset':start,'required':align})
        if end>start: spans.append((start,end,i,it.typ.name))
    spans.sort(); overlaps=[]
    for a,b in zip(spans,spans[1:]):
        if b[0]<a[1]: overlaps.append({'a':a,'b':b})
    if zero_phys: errors.append(f'{len(zero_phys)} ITEMs have unresolved zero physical size')
    if align_bad: errors.append(f'{len(align_bad)} ITEM alignment violations')
    if overlaps: errors.append(f'{len(overlaps)} ITEM span overlaps')
    max_end=max((x[1] for x in spans),default=0)
    if max_end!=data_len: warnings.append(f'max ITEM end {max_end} != DATA length {data_len}')
    rep['wire']={'alignment_violations':align_bad,'zero_physical_items':zero_phys,'overlaps':overlaps,'max_item_end':max_end}

    # Optional paired-native ITEM-kind sanity.
    if native_oracles:
        oracle=_native_kind_oracle(native_oracles); conflicts=[]; unknown=[]
        for i,it in enumerate(r.items[1:],1):
            if not it.typ: continue
            k=(it.typ.name,it.count); kinds=oracle.get(k)
            if kinds is None: unknown.append((i,*k,bool(it.isPtr)))
            elif bool(it.isPtr) not in kinds: conflicts.append((i,*k,bool(it.isPtr),sorted(kinds)))
        if conflicts: errors.append(f'{len(conflicts)} ITEM-kind conflicts with paired native oracle')
        rep['item_kind_oracle']={'conflicts':conflicts[:100],'unknown_count':len(unknown),'unknown_sample':unknown[:30]}

    # Root -> NamedVariant -> PhysicsScene.
    try:
        root=1; rit=r.items[root]
        if not rit.typ or rit.typ.name!='hkRootLevelContainer' or not rit.isPtr or rit.count!=1: errors.append('ITEM1 is not PTR hkRootLevelContainer[1]')
        nv=_u32(r,root,0); nit=r.items[nv]
        if not nit.typ or nit.typ.name!='hkRootLevelContainer::NamedVariant' or nit.isPtr: errors.append('root variants is not VARN NamedVariant')
        nvo=_off(r,nv); nname=_readstr(r,struct.unpack_from('<I',r.d,nvo)[0]); nclass=_readstr(r,struct.unpack_from('<I',r.d,nvo+4)[0]); scene=struct.unpack_from('<I',r.d,nvo+8)[0]
        if (nname,nclass)!=('Physics Scene Data','hknpPhysicsSceneData'): errors.append(f'first NamedVariant is {(nname,nclass)}')
        if r.items[scene].typ.name!='hknpPhysicsSceneData' or not r.items[scene].isPtr: errors.append('scene ref not PTR hknpPhysicsSceneData')
        sysrefs,world=struct.unpack_from('<II',r.d,_off(r,scene));
        if not sysrefs or r.items[sysrefs].isPtr or r.items[sysrefs].count<1: errors.append('scene.systemDatas is not nonempty VARN ref array')
        system=_u32(r,sysrefs,0)
        if r.items[system].typ.name!='hknpPhysicsSystemData' or not r.items[system].isPtr: errors.append('system ref not PTR hknpPhysicsSystemData')
        if r.items[world].typ.name!='hknpRefWorldCinfo' or not r.items[world].isPtr: errors.append('world ref not PTR hknpRefWorldCinfo')
        rep['root']={'named_variants_item':nv,'named_variant_count':nit.count,'scene_item':scene,'system_refs_item':sysrefs,'system_item':system,'world_item':world}
    except Exception as e:
        errors.append(f'root graph audit exception: {e}'); rep['root']={}; system=world=0

    # World libraries and pools.
    poolrep={}
    try:
        wo=_off(r,world)
        refs={'material':struct.unpack_from('<I',r.d,wo+24)[0], 'motion':struct.unpack_from('<I',r.d,wo+28)[0], 'quality':struct.unpack_from('<I',r.d,wo+32)[0]}
        expected={'material':'hknpMaterialLibrary','motion':'hknpMotionPropertiesLibrary','quality':'hknpBodyQualityLibrary'}
        for k,i in refs.items():
            if not i or r.items[i].typ.name!=expected[k]: errors.append(f'world {k} library ref invalid: {i}')
        for k in ('material','motion'):
            li=refs[k]; lo=_off(r,li); pool,head,allocated,peak=struct.unpack_from('<4I',r.d,lo)
            cap=r.items[pool].count; psz=_eff_size(r.items[pool].typ); po=_off(r,pool)
            idx=head&0xffffff; serial=(head>>24)&0xff
            expected_serial=(allocated-1)&0xff
            expected_idx=allocated if allocated<cap else 0xffffff
            if (serial,idx)!=(expected_serial,expected_idx): errors.append(f'{k} pool head {(serial,idx)} != expected {(expected_serial,expected_idx)}')
            # Verify linked free list by first dword of each free physical record.
            chain=[]; q=idx; seen=set()
            while q!=0xffffff and q!=0xffffffff:
                if q>=cap or q in seen: errors.append(f'{k} free-list invalid/cycle at {q}'); break
                seen.add(q); chain.append(q); link_off=8 if k=='material' else 0
                q=struct.unpack_from('<I',r.d,po+q*psz+link_off)[0]
            expected_chain=list(range(allocated,cap))
            if chain!=expected_chain: errors.append(f'{k} free-list chain differs: {chain[:20]} vs {expected_chain[:20]}')
            if k=='motion' and psz==104:
                bad=[]
                for q in range(allocated,cap):
                    nxt=q+1 if q+1<cap else 0xffffffff
                    got=bytes(r.d[po+q*psz:po+(q+1)*psz]); exp=_expected_motion_free(nxt)
                    if got!=exp: bad.append(q)
                if bad: errors.append(f'motion free records non-native default at slots {bad}')
                poolrep[k+'_free_record_mismatches']=bad
            poolrep[k]={'library_item':li,'pool_item':pool,'capacity':cap,'allocated':allocated,'peak':peak,'head':head,'physical_size':psz}
        rep['pools']=poolrep
    except Exception as e: errors.append(f'pool audit exception: {e}')

    # System arrays and bodyCinfo records.
    try:
        sy=_off(r,system); matarr,motarr,bodyarr=struct.unpack_from('<III',r.d,sy)
        for i,name in ((matarr,'hknpMaterial'),(motarr,'hknpMotionProperties'),(bodyarr,'hknpPhysicsSystemData::bodyCinfoWithAttachment')):
            if i and r.items[i].isPtr: errors.append(f'system {name} array is PTR not VARN')
            if i and r.items[i].typ.name!=name: errors.append(f'system array {i} type {r.items[i].typ.name} != {name}')
        bo=_off(r,bodyarr); n=r.items[bodyarr].count; bsz=_eff_size(r.items[bodyarr].typ)
        static=dynamic=0; body_bad=[]
        mat_count=r.items[matarr].count if matarr else 0; mot_count=r.items[motarr].count if motarr else 0
        for j in range(n):
            p=bo+j*bsz; shape=struct.unpack_from('<I',r.d,p)[0]; material=struct.unpack_from('<H',r.d,p+16)[0]; quality=r.d[p+18]; mt=r.d[p+32]
            mass=struct.unpack_from('<f',r.d,p+112)[0]; md=struct.unpack_from('<I',r.d,p+116)[0]; drag=struct.unpack_from('<I',r.d,p+120)[0]; mpid=struct.unpack_from('<H',r.d,p+124)[0]
            desired=struct.unpack_from('<I',r.d,p+128)[0]; motionid=struct.unpack_from('<I',r.d,p+132)[0]; attached=struct.unpack_from('<i',r.d,p+148)[0]
            probs=[]
            if not (0<shape<len(r.items)): probs.append('shape ref')
            if material>=mat_count: probs.append(f'materialId {material}>={mat_count}')
            if desired!=0x00ffffff: probs.append(f'desiredBodyId={desired:#x}')
            if motionid!=0x7fffffff: probs.append(f'motionId={motionid:#x}')
            if attached!=-1: probs.append(f'attachedBody={attached}')
            if mt==0:
                static+=1
                if drag:
                    if not (0<=mpid<mot_count): probs.append(f'static-drag motionPropertiesId={mpid}/{mot_count}')
                    if mass!=0.0: probs.append(f'static-drag mass={mass}')
                else:
                    if mpid!=0xffff: probs.append(f'static motionPropertiesId={mpid}')
                    if mass!=-1.0: probs.append(f'static mass={mass}')
                if not drag and md!=0: probs.append(f'static massDistribution={md}')
                if drag and md and (not (0<md<len(r.items)) or r.items[md].typ.name!='hknpRefMassDistribution'): probs.append(f'static-drag massDistribution={md}')
            elif mt==2:
                dynamic+=1
                if not (0<mpid<mot_count): probs.append(f'dynamic motionPropertiesId={mpid}/{mot_count}')
                if not (mass>0 and math.isfinite(mass)): probs.append(f'dynamic mass={mass}')
                if not (0<md<len(r.items)) or r.items[md].typ.name!='hknpRefMassDistribution': probs.append(f'dynamic massDistribution={md}')
            else: probs.append(f'unexpected motionType={mt}')
            if probs: body_bad.append({'index':j,'problems':probs})
        if body_bad: errors.append(f'{len(body_bad)} bodyCinfo records violate wire invariants')
        rep['system']={'material_array':matarr,'material_count':mat_count,'motion_array':motarr,'motion_count':mot_count,'body_array':bodyarr,'body_count':n,'body_stride':bsz,'static':static,'dynamic':dynamic,'bad_bodies':body_bad[:100]}
    except Exception as e: errors.append(f'body/system audit exception: {e}')

    rep['errors']=errors; rep['warnings']=warnings; rep['ok']=not errors
    return rep


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('input',type=Path); ap.add_argument('--native-oracle',action='append',default=[]); ap.add_argument('--report',type=Path); a=ap.parse_args()
    rep=audit(a.input,[Path(x) for x in a.native_oracle])
    text=json.dumps(rep,indent=2,ensure_ascii=False)
    if a.report:a.report.write_text(text,encoding='utf-8')
    print(text); return 0 if rep['ok'] else 2
if __name__=='__main__': raise SystemExit(main())
