#!/usr/bin/env python3
from __future__ import annotations
import argparse, base64, hashlib, json, struct, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
FULL=HERE.parent/'full_map_v3';TOOLS=FULL/'Tools';CR=FULL/'CompilerRuntime'
sys.path[:0]=[str(HERE),str(TOOLS),str(CR)]
import V2Core
from rab_tool import parse_ssa_bytes
from marc_tool import parse_marc as parse_marc_canonical
from native_cache_v2 import load_cache
from native_mapo_templates import (_mapb_shape,_mapo_shape,_t1_profile,_normalized_t2,
    parse_p58_groups,parse_t50_template,_rel_full_string,_descriptor_table)
from scene_builder import _base_shared_target, authored_runtime_mapb
from havok2020_serializer import load_mad_payload
from tagreader2015 import TagReader


def sha(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def i32(b,o):return struct.unpack_from('<i',b,o)[0]
def u32(b,o):return struct.unpack_from('<I',b,o)[0]
def slot_semantic(mapo:bytes, idx:int)->dict:
    sh=_mapo_shape(mapo);ro=sh['slot_offset']+idx*sh['slot_stride'];raw=bytes(mapo[ro:ro+sh['slot_stride']]);norm=bytearray(raw)
    strings={}
    for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
        strings[k]=_rel_full_string(mapo,ro+x);norm[x:x+4]=b'\0'*4
    do,dc,ds=_descriptor_table(mapo);v=i32(mapo,ro+0x0c);desc=None
    if v not in (0,-1):
        da=ro+0x0c+v
        if not(do<=da<do+dc*ds) or (da-do)%ds:raise ValueError(f'slot {idx} descriptor OOB')
        desc={'index':(da-do)//ds,'sha256':sha(bytes(mapo[da:da+ds])),'bytes':ds}
    norm[0x0c:0x10]=b'\0'*4
    return {'scalar_hex':bytes(norm).hex(),'strings':strings,'descriptor':desc}

def system_body_names(mad:Path)->list[str]:
    r=TagReader(load_mad_payload(mad));hits=[i for i,it in enumerate(r.items) if i and it.typ and it.typ.name=='hknpPhysicsSystemData']
    if len(hits)!=1:raise ValueError(f'PhysicsSystemData count {len(hits)}')
    off=r.dataStart+r.items[hits[0]].offset;body=struct.unpack_from('<III',r.d,off)[2]
    if not body:return []
    it=r.items[body];stride=160;o=r.dataStart+it.offset;out=[]
    for i in range(it.count):
        ni=struct.unpack_from('<I',r.d,o+i*stride+20)[0]
        if not ni:out.append('');continue
        nit=r.items[ni];raw=r.d[r.dataStart+nit.offset:r.dataStart+nit.offset+nit.count]
        out.append(bytes(raw).split(b'\0',1)[0].decode('utf-8','replace'))
    return out

def system_body_count(mad:Path)->int:return len(system_body_names(mad))

def audit(profile_root:Path,cache_dir:Path,batch_dir:Path,family:str)->dict:
    cache=load_cache(cache_dir);pids=cache['profile_ids']
    paths={k:batch_dir/f'{family}.{k}' for k in ('MAC','MAPB','MAPO','RAB','MAD')}
    checks={};details={}
    for k,p in paths.items():checks[f'{k.lower()}_exists_nonempty']=p.is_file() and p.stat().st_size>0
    if not all(checks.values()):return {'schema':'EDF6_NATIVE_REUSE_V2_FULL_SCENE_AUDIT_V1','status':'FAIL','checks':checks,'details':details}
    mac,mb,mo,rab=(paths[k].read_bytes() for k in ('MAC','MAPB','MAPO','RAB'))
    base_mb,terrainrep=authored_runtime_mapb(profile_root);base_mo=(profile_root/'Map/mapo.bin').read_bytes()
    checks['authored_terrain_profile_runtime_authority']=terrainrep.get('runtime_authority')=='V16_RC3_FULL_RUNTIME_PASS_2026-09-16'
    checks['authored_terrain_profile_three_rows_class3']=len(terrainrep.get('final_rows',[]))==3 and all(x.get('class_id')==3 for x in terrainrep['final_rows'])
    details['authored_terrain_profile']=terrainrep
    blocks,desc=V2Core.parse_marc(mac)
    # Validate the complete MARC envelope, not only the embedded payloads.
    # h3 is the string-table distance from 0x24; h4 is the exact sum of payload bytes.
    mh,mblocks=parse_marc_canonical(mac)
    checks['mac_header_string_table_distance_exact']=mh[3]==mh[7]-0x24
    checks['mac_header_payload_byte_sum_exact']=mh[4]==sum(len(b.payload) for b in mblocks)
    checks['mac_canonical_block_count_exact']=mh[6]==len(mblocks)==3
    checks['mac_exact_block_set']=set(blocks)=={'grass.merge.sgo','map.mapb','map.mapo'}
    checks['mac_embedded_mapb_exact']=blocks.get('map.mapb')==mb
    checks['mac_embedded_mapo_exact']=blocks.get('map.mapo')==mo
    checks['mac_grass_source_owned_exact']=blocks.get('grass.merge.sgo')==V2Core.GRASS_BYTES
    details['mac_blocks']=[x[0] for x in desc]

    t1o,t1c,t2o,t2c,t1s,t2s=_mapb_shape(mb);bt1o,bt1c,bt2o,bt2c,_,_=_mapb_shape(base_mb)
    expected_t1=bt1c+len(pids); expected_t2=bt2c+len(pids)
    checks['mapb_cardinality_expected']=(t1c,t2c)==(expected_t1,expected_t2)
    checks['mapb_authored_baseline_cardinality_sane']=bt1c==bt2c and bt1c>0
    for i in range(bt1c):
        a=_t1_profile(base_mb,i);o=_t1_profile(mb,i)
        checks[f'mapb_authored_t1_{i}_semantic_exact']=o['template_sha256']==a['template_sha256']
        _,ah=_normalized_t2(base_mb,i);_,oh=_normalized_t2(mb,i)
        checks[f'mapb_authored_t2_{i}_template_exact']=oh==ah
    reserved={bytes.fromhex(x) for x in cache['reserved_native_t2_tokens']};tokens=[]
    for j,pid in enumerate(pids):
        ti=bt1c+j;p=cache['profiles'][pid];o=_t1_profile(mb,ti)
        checks[f'mapb_native_{j}_t1_template_exact']=o['template_sha256']==p['t1']['template_sha256']
        raw,th=_normalized_t2(mb,ti);checks[f'mapb_native_{j}_t2_template_exact']=th==p['t2']['template_sha256']
        parent=t1o+ti*t1s;actual=(t2o+ti*t2s)+i32(mb,t2o+ti*t2s)
        checks[f'mapb_native_{j}_parent_exact']=actual==parent
        tok=raw[0x34:0x44];tokens.append(tok);checks[f'mapb_native_{j}_token_not_reserved']=tok not in reserved
    checks['mapb_native_tokens_unique']=len(tokens)==len(set(tokens))
    details['native_tokens']=[x.hex() for x in tokens]

    sh=_mapo_shape(mo);bsh=_mapo_shape(base_mo)
    expected_objects=bsh['object_count']+len(pids); expected_slots=bsh['slot_count']+len(pids); expected_refs=bsh['ref_count']+len(pids)
    checks['mapo_cardinality_expected']=(sh['object_count'],sh['slot_count'],sh['ref_count'])==(expected_objects,expected_slots,expected_refs)
    checks['mapo_t50_count_expected']=sh['c50']==bsh['c50']+len(pids)
    # Every object must point to exactly its corresponding single slot through its ref row.
    objlinks=[]
    for i in range(expected_objects):
        oo=sh['object_offset']+i*28;rel,count=struct.unpack_from('<iI',mo,oo+4);ok=count==1
        if ok:
            rf=oo+rel;slotaddr=rf+i32(mo,rf);idx=(slotaddr-sh['slot_offset'])//sh['slot_stride'];ok=(slotaddr-sh['slot_offset'])%sh['slot_stride']==0 and idx==i
        objlinks.append(ok)
    checks['mapo_object_slot_bijection']=all(objlinks)
    # Authored three slot semantics and T50 remain exact despite table relocation.
    for i in range(bsh['object_count']):
        checks[f'mapo_authored_slot_{i}_semantic_exact']=slot_semantic(mo,i)==slot_semantic(base_mo,i)
        checks[f'mapo_authored_t50_{i}_exact']=parse_t50_template(mo,i)['template_sha256']==parse_t50_template(base_mo,i)['template_sha256']
    # Current controlled batch intentionally retains the source-owned shared descriptor.
    bdo,bdc,bds=_descriptor_table(base_mo);bda=_base_shared_target(base_mo);auth_desc=sha(base_mo[bda:bda+bds])
    out_p58=parse_p58_groups(mo)
    expected_groups={g['name'].casefold():g for pid in pids for g in cache['profiles'][pid]['p58_groups']}
    checks['mapo_p58_count_expected']=sh['c58']==len(expected_groups)
    checks['mapo_p58_group_identity_set_exact']=set(out_p58)==set(expected_groups)
    for name,g in expected_groups.items():
        checks[f'mapo_p58_{name}_template_exact']=name in out_p58 and out_p58[name]['template_sha256']==g['template_sha256']
    for j,pid in enumerate(pids):
        p=cache['profiles'][pid];sout=slot_semantic(mo,bsh['slot_count']+j);sraw=bytearray(base64.b64decode(p['slots'][0]['raw_row_b64']))
        for x in (4,0x0c,0x14,0x18,0x20):sraw[x:x+4]=b'\0'*4
        checks[f'mapo_native_{j}_slot_scalar_exact']=sout['scalar_hex']==bytes(sraw).hex()
        checks[f'mapo_native_{j}_slot_strings_exact']=sout['strings']==p['slots'][0]['strings']
        checks[f'mapo_native_{j}_descriptor_authored_policy']=bool(sout['descriptor']) and sout['descriptor']['sha256']==auth_desc
        checks[f'mapo_native_{j}_t50_template_exact']=parse_t50_template(mo,bsh['c50']+j)['template_sha256']==p['t50']['template_sha256']
    details['descriptor_policy']={'policy':'SOURCE_OWNED_AUTHORED_BASE_SHARED_DESCRIPTOR','authored_descriptor_sha256':auth_desc,
      'native_descriptor_sha256_by_profile':{pid:cache['profiles'][pid]['slots'][0]['descriptor']['sha256'] for pid in pids}}

    # RAB exact set/bytes = authored baseline + cache closure; reconcile type-table ordering by names.
    ao=parse_ssa_bytes(V2Core.rebuild_profile_rab(profile_root));ro=parse_ssa_bytes(rab)
    expected={}
    for e in ao['entries']:expected[e['name'].casefold()]={'name':e['name'],'type':ao['types'][e['tidx']],'sha256':sha(e['blob'])}
    for pid in pids:
        for e in cache['profiles'][pid]['rab_resources']:
            k=e['name'].casefold();rec={'name':e['name'],'type':e['type'],'sha256':e['blob_sha256']}
            if k in expected and expected[k]!=rec:raise ValueError(f'expected RAB collision {e["name"]}')
            expected[k]=rec
    actual={e['name'].casefold():{'name':e['name'],'type':ro['types'][e['tidx']],'sha256':sha(e['blob'])} for e in ro['entries']}
    checks['rab_entry_set_exact']=set(actual)==set(expected)
    checks['rab_all_resource_bytes_and_types_exact']=all(actual.get(k)==v for k,v in expected.items())
    checks['rab_entry_count_expected']=len(actual)==len(expected)
    checks['rab_authored_type_order_preserved']=ro['types']==ao['types']
    details['rab']={'entries':len(actual),'types':ro['types'],'sha256':sha(rab)}

    base_body_names=system_body_names(profile_root/'Collision/floatingislands01.mad')
    final_body_names=system_body_names(paths['MAD'])
    base_body_count=len(base_body_names);imported_body_count=len(cache['union']['native_body_indices'])
    checks['mad_body_count_expected']=len(final_body_names)==base_body_count+imported_body_count
    expected_native=[b['identity'] for pid in pids for b in cache['profiles'][pid]['native_bodies']]
    checks['mad_authored_body_prefix_exact']=final_body_names[:base_body_count]==base_body_names
    checks['mad_native_body_roster_exact']=final_body_names[base_body_count:]==expected_native
    primary=[];p58=[]
    for pid in pids:
        p=cache['profiles'][pid]
        slot_hkts={s['strings']['hkt']['full'].casefold() for s in p['slots'] if s.get('strings',{}).get('hkt')}
        for b in p['native_bodies']:
            if b.get('binding_role')=='primary_hkt':
                reg=(b['identity'].split('.',1)[0]+'.hkt').casefold() if '.' in b['identity'] else ''
                primary.append(reg in slot_hkts and str(b.get('binding_identity','')).casefold()==reg)
            elif b.get('binding_role')=='p58_piece':p58.append(True)
    checks['mad_primary_hkt_registry_bindings_exact']=bool(primary) and all(primary)
    checks['mad_p58_body_bindings_present']=bool(p58) and len(p58)==sum(len(g['pieces']) for pid in pids for g in cache['profiles'][pid]['p58_groups'])
    details['mad_body_roster']={'authored':base_body_names,'native':expected_native,'primary_count':len(primary),'p58_count':len(p58)}
    weather={'FINE_MAE':batch_dir/f'{family}_FINE.MAE','FINE_RAB':batch_dir/f'{family}_FINE.RAB'}
    authored_weather={'FINE_MAE':profile_root/'Weather/fine.mae','FINE_RAB':profile_root/'Weather/fine.rab'}
    for k,p in weather.items():
        checks[f'{k.lower()}_exists_nonempty']=p.is_file() and p.stat().st_size>0
        checks[f'{k.lower()}_source_owned_exact']=checks[f'{k.lower()}_exists_nonempty'] and p.read_bytes()==authored_weather[k].read_bytes()
    details['payload_hashes']={k:sha(p.read_bytes()) for k,p in paths.items()}
    details['runtime_resource_hashes']={p.name:sha(p.read_bytes()) for p in [paths['MAC'],paths['MAD'],paths['RAB'],weather['FINE_MAE'],weather['FINE_RAB']] if p.is_file()}
    status='PASS' if all(checks.values()) else 'FAIL'
    return {'schema':'EDF6_NATIVE_REUSE_V2_FULL_SCENE_AUDIT_V1','status':status,'checks':checks,'details':details}

def main()->int:
    ap=argparse.ArgumentParser();ap.add_argument('--profile-root',type=Path,required=True);ap.add_argument('--cache',type=Path,required=True);ap.add_argument('--batch',type=Path,required=True);ap.add_argument('--family',default='IG_NATIVE_REUSE_V2_BATCH');ap.add_argument('--report',type=Path,required=True);a=ap.parse_args()
    rep=audit(a.profile_root,a.cache,a.batch,a.family);a.report.write_text(json.dumps(rep,indent=2,ensure_ascii=False)+'\n',encoding='utf-8');print(json.dumps({'status':rep['status'],'failed':[k for k,v in rep['checks'].items() if not v],'payload_hashes':rep['details'].get('payload_hashes')},indent=2));return 0 if rep['status']=='PASS' else 2
if __name__=='__main__':raise SystemExit(main())
