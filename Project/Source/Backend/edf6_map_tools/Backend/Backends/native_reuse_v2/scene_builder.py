from __future__ import annotations

import base64
import hashlib
import json
import struct
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
FULL=HERE.parent/'full_map_v3';CR=FULL/'CompilerRuntime';TOOLS=FULL/'Tools';COMMON=HERE.parent/'common'
sys.path[:0]=[str(HERE),str(CR),str(TOOLS),str(COMMON)]

from rab_tool import parse_ssa_bytes,build_ssa
from marc_tool import MarcBlock, build_marc, parse_marc
import V2Core as v2core
from mad_import import import_native_bodies
from native_cache_v2 import load_cache,sha_bytes
from native_mapo_templates import append_p58_templates,append_t50_templates,parse_t50_template,parse_p58_groups
from terrain_collision_profile import apply_project_t1_profile, iter_t1_rows


def _i32(b,o):return struct.unpack_from('<i',b,o)[0]
def _u32(b,o):return struct.unpack_from('<I',b,o)[0]
def _put_rel(b,f,target):struct.pack_into('<i',b,f,target-f)
def _align_mod(x,mod,a=16):return x+((mod-x)%a)
def _ws16(b,o):
    e=o
    while e+1<len(b) and b[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(b):raise ValueError(f'unterminated UTF16 @{o:#x}')
    return bytes(b[o:e]).decode('utf-16le','replace')
def _full_delta(b,target):
    p=target
    while p>=2 and b[p-2:p]!=b'\0\0':p-=2
    return _ws16(b,p),(target-p)//2
def _rel_full(b,f):
    v=_i32(b,f)
    if v in (0,-1):
        return None
    full, delta = _full_delta(b,f+v)
    return {'full': full, 'delta_chars': delta}
def _append_pool_string(pool,positions,start,s):
    if s not in positions:
        positions[s]=start+len(pool);pool.extend((s+'\0').encode('utf-16le'))



def _load_authored_t1_semantics(profile_root:Path)->dict:
    p=Path(profile_root)/'T1_SEMANTICS.json'
    if not p.is_file():
        raise ValueError(f'authored profile lacks T1 semantic roles: {p}')
    doc=json.loads(p.read_text(encoding='utf-8-sig'))
    if doc.get('schema')!='EDF6_MAP_TOOLS_CLEAN_P7_T1_SEMANTICS_V1':
        raise ValueError(f'unsupported authored T1 semantics schema: {doc.get("schema")}')
    assets=doc.get('assets')
    if not isinstance(assets,list) or not assets:
        raise ValueError('authored T1 semantics has no assets')
    return {'schema':'EDF6_MAP_EDITOR_PROJECT_V0_1','assets':assets}

def authored_runtime_mapb(profile_root:Path)->tuple[bytes,dict]:
    profile_root=Path(profile_root)
    raw=(profile_root/'Map/mapb.bin').read_bytes()
    project=_load_authored_t1_semantics(profile_root)
    out,patches=apply_project_t1_profile(raw,project,require_all_authored_assets=True)
    rows=iter_t1_rows(out)
    return out,{
        'semantic_source':'T1_SEMANTICS.json',
        'runtime_authority':'V16_RC3_FULL_RUNTIME_PASS_2026-09-16',
        'patches':[{'identity':x.identity,'index':x.index,'mapb_offset':x.mapb_offset,'old_class':x.old_class,'new_class':x.new_class} for x in patches],
        'final_rows':[{'identity':x.identity,'class_id':x.class_id} for x in rows],
    }

def _base_sgo_spans(base:bytes)->dict[int,bytes]:
    t1o,t1c,t2o,t2c=struct.unpack_from('<4I',base,0x18);t1s=(t2o-t1o)//t1c;pool=_u32(base,8)
    starts=[]
    for i in range(t1c):
        f=t1o+i*t1s+4;v=_i32(base,f)
        if v not in (0,-1):starts.append((i,f+v))
    positions=sorted({x for _,x in starts})
    out={}
    for i,s in starts:
        e=min([x for x in positions if x>s]+[pool]);out[i]=bytes(base[s:e])
    return out

def _pool_target_map(base:bytes,new_positions:dict[str,int])->dict[int,int]:
    start=_u32(base,8); chars=_u32(base,0x0c);end=start+chars*2;out={};p=start
    while p<end:
        s=_ws16(base,p); raw=(s+'\0').encode('utf-16le')
        if s not in new_positions:raise ValueError(f'base pool string not re-emitted: {s!r}')
        for delta in range(0,len(raw)-1,2):out[p+delta]=new_positions[s]+delta
        p+=len(raw)
    if p!=end:raise ValueError('base MAPB string pool parse mismatch')
    return out

def _token(project_id:str,instance_id:str,profile_id:str,reserved:set[bytes],used:set[bytes])->bytes:
    for counter in range(1_000_000):
        h=hashlib.sha256(f'EDF6_MAPTOOLS_NATIVE_T2_V2\0{project_id}\0{instance_id}\0{profile_id}\0{counter}'.encode()).digest()[:16]
        if h not in reserved and h not in used:used.add(h);return h
    raise ValueError('native V2 token allocation exhausted')

def build_mapb(base:bytes,cache:dict,profile_ids:list[str],transforms:list[dict],project_id:str)->tuple[bytes,dict]:
    t1o,t1c,t2o,t2c=struct.unpack_from('<4I',base,0x18);t1s=(t2o-t1o)//t1c
    if (t1c,t2c,t1s)!=(3,3,60):raise ValueError('V2 authored source shell expects canonical clean 3/3 MAPB')
    if len(profile_ids)!=len(transforms):raise ValueError('profile/transform cardinality mismatch')
    native_profiles=[cache['profiles'][x] for x in profile_ids]
    base_sgos=_base_sgo_spans(base); old_table_end=t2o+t2c*72;old_live=min((t1o+i*60+4)+_i32(base,t1o+i*60+4) for i in range(3));old_pool=_u32(base,8);global_region=base[old_table_end:old_live]
    assets=[('base',i,None) for i in range(3)]+[('native',None,p) for p in native_profiles];M=len(assets);N=3+len(native_profiles)
    new_t2o=t1o+M*60;new_table_end=new_t2o+N*72;new_global=_align_mod(new_table_end,old_table_end%16,16);delta_global=new_global-old_table_end;new_live=old_live+delta_global
    sgos=[]
    for kind,bi,p in assets:sgos.append(base_sgos[bi] if kind=='base' else base64.b64decode(p['t1']['sgo_b64']))
    spos=[];cur=new_live
    for s in sgos:spos.append(cur);cur+=len(s)
    new_pool=cur
    # Every original string is retained plus all native semantic T1 strings.
    names=[];p0=old_pool;pend=old_pool+_u32(base,0x0c)*2
    while p0<pend:
        s=_ws16(base,p0);names.append(s);p0+=len((s+'\0').encode('utf-16le'))
    for p in native_profiles:
        for k in ('model','aux_14','lod_model','aux_2c'):
            s=p['t1']['strings'].get(k)
            if s and s not in names:names.append(s)
    pool=bytearray();poolpos={}
    for s in names:_append_pool_string(pool,poolpos,new_pool,s)
    hdr=bytearray(base[:t1o]);struct.pack_into('<I',hdr,8,new_pool);struct.pack_into('<I',hdr,0x0c,len(pool)//2);struct.pack_into('<4I',hdr,0x18,t1o,M,new_t2o,N)
    for f in (0x70,0x78,0x7c,0x88):
        v=_i32(base,f)
        if v not in (0,-1):_put_rel(hdr,f,f+v+delta_global)
    rows=bytearray();t1_report=[]
    for i,(kind,bi,p) in enumerate(assets):
        gb=t1o+i*60
        if kind=='base':
            oldro=t1o+bi*60;row=bytearray(base[oldro:oldro+60]);strings={}
            for x,k in ((0x0c,'model'),(0x14,'aux_14'),(0x24,'lod_model'),(0x2c,'aux_2c')):strings[k]=_rel_full(base,oldro+x)
        else:
            row=bytearray(base64.b64decode(p['t1']['raw_row_b64']));strings={k:({'full':v,'delta_chars':0} if v else None) for k,v in p['t1']['strings'].items()}
        struct.pack_into('<i',row,4,spos[i]-(gb+4))
        for x,k in ((0x0c,'model'),(0x14,'aux_14'),(0x24,'lod_model'),(0x2c,'aux_2c')):
            rec=strings.get(k);old=_i32(row,x)
            if not rec:struct.pack_into('<i',row,x,old if old in (0,-1) else 0)
            else:struct.pack_into('<i',row,x,(poolpos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+x))
        rows+=row;t1_report.append({'index':i,'kind':kind,'profile_id':p.get('profile_id') if p else None,'model':p['t1']['strings'].get('model') if p else _rel_full(base,t1o+bi*60+12)['full']})
    t2=bytearray();t2_report=[]
    for i in range(3):
        row=bytearray(base[t2o+i*72:t2o+(i+1)*72]);gb=new_t2o+len(t2);struct.pack_into('<i',row,0,(t1o+i*60)-gb);t2+=row;t2_report.append({'index':i,'kind':'base','parent':i})
    reserved={bytes.fromhex(x) for x in cache['reserved_native_t2_tokens']};used=set()
    for k,(pid,p,tr) in enumerate(zip(profile_ids,native_profiles,transforms)):
        row=bytearray(base64.b64decode(p['t2']['raw_row_b64']));gb=new_t2o+len(t2);parent=3+k;struct.pack_into('<i',row,0,(t1o+parent*60)-gb)
        vals=[float(x) for x in tr['position']+tr.get('rotation_deg',[0,0,0])];struct.pack_into('<6f',row,4,*vals)
        tok=_token(project_id,str(tr.get('id',f'native_{k}')),pid,reserved,used);row[0x34:0x44]=tok;t2+=row;t2_report.append({'index':3+k,'kind':'native','profile_id':pid,'parent':parent,'transform':vals,'token':tok.hex()})
    out=bytearray(hdr+rows+t2+b'\0'*(new_global-new_table_end)+global_region+b''.join(sgos)+pool)
    # Rehome any original global-region relative pointer whose target was in the old string pool.
    target_map=_pool_target_map(base,poolpos);hits=0
    for oldf in range(old_table_end,old_live,4):
        oldv=_i32(base,oldf);oldt=oldf+oldv
        if oldt in target_map:
            nf=oldf+delta_global;_put_rel(out,nf,target_map[oldt]);hits+=1
    return bytes(out),{'t1_count':M,'t2_count':N,'t1':t1_report,'t2':t2_report,'global_pool_pointer_rehomes':hits,'sha256':sha_bytes(out),'bytes':len(out)}

def _slot_string_profile(buf:bytes,ro:int)->dict:
    return {k:_rel_full(buf,ro+x) for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb'))}
def _base_shared_target(base:bytes)->int:
    sloto,slotc=struct.unpack_from('<II',base,0x20);refo=_u32(base,0x28);stride=(refo-sloto)//slotc;ro=sloto;v=_i32(base,ro+0x0c)
    if v in (0,-1):raise ValueError('base slot shared descriptor null')
    return ro+0x0c+v

def build_mapo(base:bytes,cache:dict,profile_ids:list[str])->tuple[bytes,dict]:
    objo,objc=struct.unpack_from('<II',base,8);sloto,slotc=struct.unpack_from('<II',base,0x20);refo,refc=struct.unpack_from('<II',base,0x28);stro,strc=struct.unpack_from('<II',base,0x48)
    if (objc,slotc,refc)!=(3,3,3):raise ValueError('canonical source-owned MAPO shell must be 3/3/3')
    stride=(refo-sloto)//slotc
    if stride!=60:raise ValueError('base MAPO slot stride !=60')
    profiles=[cache['profiles'][x] for x in profile_ids]
    native_slot_count=sum(len(p['slots']) for p in profiles)
    M=3+native_slot_count;N=3+len(profiles);gap=base[objo+objc*28:stro];new_refo=sloto+M*60;new_objo=new_refo+M*4;new_stro=new_objo+N*28+len(gap);shared=_base_shared_target(base)
    string_profiles=[]
    for i in range(3):string_profiles.append(_slot_string_profile(base,sloto+i*60))
    for p in profiles:
        for s in p['slots']:string_profiles.append(s['strings'])
    strings=bytearray();spos={}
    for sp in string_profiles:
        for rec in sp.values():
            if rec and rec['full'] not in spos:
                spos[rec['full']]=new_stro+len(strings);strings.extend((rec['full']+'\0').encode('utf-16le'))
    slots=bytearray();slotrep=[];profile_slot_ranges=[]
    for i in range(3):
        gb=sloto+i*60
        row=bytearray(base[sloto+i*60:sloto+(i+1)*60]);sp=string_profiles[i]
        struct.pack_into('<i',row,0x0c,shared-(gb+0x0c))
        for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
            rec=sp.get(k)
            if not rec:struct.pack_into('<i',row,x,0)
            else:struct.pack_into('<i',row,x,(spos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+x))
        slots+=row;slotrep.append({'index':i,'kind':'base','profile_id':None,'template_sha256':None})
    cur_slot=3
    for pid,p in zip(profile_ids,profiles):
        start_slot=cur_slot;pslots=p['slots']
        for s in pslots:
            gb=sloto+cur_slot*60
            row=bytearray(base64.b64decode(s['raw_row_b64']));sp=s['strings']
            struct.pack_into('<i',row,0x0c,shared-(gb+0x0c))
            for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
                rec=sp.get(k)
                if not rec:struct.pack_into('<i',row,x,0)
                else:struct.pack_into('<i',row,x,(spos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+x))
            slots+=row;slotrep.append({'index':cur_slot,'kind':'native','profile_id':pid,'template_sha256':s['template_sha256']})
            cur_slot+=1
        profile_slot_ranges.append((start_slot,len(pslots)))
    refs=bytearray()
    for i in range(M):rb=new_refo+i*4;refs+=struct.pack('<i',(sloto+i*60)-rb)
    objects=bytearray()
    for i in range(N):
        row=bytearray(base[objo+(i if i<3 else 0)*28:objo+(i if i<3 else 0)*28+28]);gb=new_objo+i*28
        if i<3:struct.pack_into('<iI',row,4,(new_refo+i*4)-gb,1)
        else:
            start_slot,sc=profile_slot_ranges[i-3]
            if sc==0:struct.pack_into('<iI',row,4,0,0)
            else:struct.pack_into('<iI',row,4,(new_refo+start_slot*4)-gb,sc)
        objects+=row
    out=bytearray(base[:sloto]+slots+refs+objects+gap+strings)
    if len(out)!=new_stro+len(strings):raise ValueError('MAPO string rebuild mismatch')
    groups=[];seen=set()
    for p in profiles:
        for g in p['p58_groups']:
            if g['template_sha256'] not in seen:seen.add(g['template_sha256']);groups.append(g)
    p58,c58,r58=append_p58_templates(out,groups)
    t50=[parse_t50_template(base,i) for i in range(3)]+[p['t50'] for p in profiles]
    p50,c50,r50=append_t50_templates(out,t50)
    struct.pack_into('<II',out,8,new_objo,N);struct.pack_into('<II',out,0x20,sloto,M);struct.pack_into('<II',out,0x28,new_refo,M);struct.pack_into('<II',out,0x48,new_stro,len(strings)//2);struct.pack_into('<IIII',out,0x50,p50,c50,p58,c58)
    return bytes(out),{'slots':M,'objects':N,'p58':r58,'p50':r50,'slot_profiles':slotrep,'descriptor_policy':'SOURCE_OWNED_AUTHORED_BASE_SHARED_DESCRIPTOR','sha256':sha_bytes(out),'bytes':len(out)}

def merge_rab(authored:bytes,native:bytes)->tuple[bytes,dict]:
    a=parse_ssa_bytes(authored);n=parse_ssa_bytes(native)
    if a['ver']!=n['ver']:raise ValueError(f'RAB version mismatch: authored={a["ver"]} native={n["ver"]}')
    # Type-table ordering is not semantic. Keep the source-owned authored order and remap
    # native entry type IDs by exact type-name identity.
    types=list(a['types']);type_index={x.casefold():i for i,x in enumerate(types)}
    for t in n['types']:
        if t.casefold() not in type_index:
            type_index[t.casefold()]=len(types);types.append(t)
    by={}
    for src,label in ((a,'authored'),(n,'native')):
        for e0 in src['entries']:
            e=dict(e0);tname=src['types'][e['tidx']];e['tidx']=type_index[tname.casefold()]
            k=e['name'].casefold();old=by.get(k)
            if old and (old['entry']['blob']!=e['blob'] or old['entry']['tidx']!=e['tidx']):raise ValueError(f'RAB byte/type collision {e["name"]}')
            if not old:by[k]={'entry':e,'source':label}
    phase={'texture':0,'hd-texture':1,'model':2};vals=sorted(by.values(),key=lambda x:(phase.get(types[x['entry']['tidx']].casefold(),99),x['entry']['name'].casefold()))
    blob=build_ssa([x['entry'] for x in vals],a['ver'],types,preserve_order=True)
    return blob,{'entries':len(vals),'authored_entries':sum(x['source']=='authored' for x in vals),'native_entries':sum(x['source']=='native' for x in vals),'types':types,'native_type_order_remapped':a['types']!=n['types'],'sha256':sha_bytes(blob),'bytes':len(blob)}



def build_mapb_product(base:bytes,cache:dict,profile_ids:list[str],transforms:list[dict],project_id:str)->tuple[bytes,dict]:
    """Append runtime-qualified V2 native placements to an ordinary authored Map Tools MAPB."""
    t1o,t1c,t2o,t2c=struct.unpack_from('<4I',base,0x18);t1s=(t2o-t1o)//t1c if t1c else 0
    if t1s!=60:raise ValueError(f'ordinary product MAPB T1 stride {t1s}, expected 60')
    if len(profile_ids)!=len(transforms):raise ValueError('profile/transform cardinality mismatch')
    native_profiles=[cache['profiles'][x] for x in profile_ids]
    base_sgos=_base_sgo_spans(base);old_table_end=t2o+t2c*72;old_live=min(base_sgos and [min((_u32(base,0),))] or [len(base)])
    # derive live SGO start from T1 relative pointers, not from string pool/header guesses
    sgo_starts=[]
    for i in range(t1c):
        f=t1o+i*60+4;v=_i32(base,f)
        if v not in (0,-1):sgo_starts.append(f+v)
    if not sgo_starts:raise ValueError('ordinary product MAPB has no T1 SGO pointers')
    old_live=min(sgo_starts);old_pool=_u32(base,8);global_region=base[old_table_end:old_live]
    M=t1c+len(native_profiles);N=t2c+len(native_profiles);new_t2o=t1o+M*60;new_table_end=new_t2o+N*72
    new_global=_align_mod(new_table_end,old_table_end%16,16);delta_global=new_global-old_table_end;new_live=old_live+delta_global
    sgos=[base_sgos[i] for i in range(t1c)]+[base64.b64decode(p['t1']['sgo_b64']) for p in native_profiles]
    spos=[];cur=new_live
    for z in sgos:spos.append(cur);cur+=len(z)
    new_pool=cur
    names=[];p0=old_pool;pend=old_pool+_u32(base,0x0c)*2
    while p0<pend:
        z=_ws16(base,p0);names.append(z);p0+=len((z+'\0').encode('utf-16le'))
    for np in native_profiles:
        for k in ('model','aux_14','lod_model','aux_2c'):
            z=np['t1']['strings'].get(k)
            if z and z not in names:names.append(z)
    pool=bytearray();poolpos={}
    for z in names:_append_pool_string(pool,poolpos,new_pool,z)
    hdr=bytearray(base[:t1o]);struct.pack_into('<I',hdr,8,new_pool);struct.pack_into('<I',hdr,0x0c,len(pool)//2);struct.pack_into('<4I',hdr,0x18,t1o,M,new_t2o,N)
    for f in (0x70,0x78,0x7c,0x88):
        v=_i32(base,f)
        if v not in (0,-1):
            oldt=f+v;_put_rel(hdr,f,oldt+(delta_global if oldt>=old_table_end else 0))
    rows=bytearray();t1rep=[]
    for i in range(t1c):
        oldro=t1o+i*60;gb=t1o+i*60;row=bytearray(base[oldro:oldro+60]);struct.pack_into('<i',row,4,spos[i]-(gb+4))
        for off in (0x0c,0x14,0x24,0x2c):
            rec=_rel_full(base,oldro+off)
            if rec:struct.pack_into('<i',row,off,(poolpos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+off))
        rows+=row;t1rep.append({'index':i,'kind':'authored'})
    for k,np in enumerate(native_profiles):
        i=t1c+k;gb=t1o+i*60;row=bytearray(base64.b64decode(np['t1']['raw_row_b64']));struct.pack_into('<i',row,4,spos[i]-(gb+4))
        for off,key in ((0x0c,'model'),(0x14,'aux_14'),(0x24,'lod_model'),(0x2c,'aux_2c')):
            rec=np['t1']['strings'].get(key);old=_i32(row,off)
            if not rec:struct.pack_into('<i',row,off,old if old in (0,-1) else 0)
            else:struct.pack_into('<i',row,off,poolpos[rec]-(gb+off))
        rows+=row;t1rep.append({'index':i,'kind':'native_v2','profile_id':profile_ids[k],'model':np['display_model']})
    t2=bytearray();t2rep=[]
    for i in range(t2c):
        oldgb=t2o+i*72;row=bytearray(base[oldgb:oldgb+72]);oldt=oldgb+_i32(row,0)
        if oldt<t1o or oldt>=t2o or (oldt-t1o)%60:raise ValueError(f'base T2[{i}] parent is not a T1 row')
        parent=(oldt-t1o)//60;gb=new_t2o+len(t2);struct.pack_into('<i',row,0,(t1o+parent*60)-gb);t2+=row;t2rep.append({'index':i,'kind':'authored','parent':parent})
    reserved={bytes.fromhex(x) for x in cache['reserved_native_t2_tokens']};used=set()
    for k,(pid,np,tr) in enumerate(zip(profile_ids,native_profiles,transforms)):
        row=bytearray(base64.b64decode(np['t2']['raw_row_b64']));gb=new_t2o+len(t2);parent=t1c+k;struct.pack_into('<i',row,0,(t1o+parent*60)-gb)
        vals=[float(x) for x in tr['position']+tr.get('rotation_deg',[0,0,0])];struct.pack_into('<6f',row,4,*vals)
        tok=_token(project_id,str(tr.get('id',f'native_{k}')),pid,reserved,used);row[0x34:0x44]=tok;t2+=row;t2rep.append({'index':t2c+k,'kind':'native_v2','profile_id':pid,'parent':parent,'token':tok.hex()})
    out=bytearray(hdr+rows+t2+b'\0'*(new_global-new_table_end)+global_region+b''.join(sgos)+pool)
    target_map=_pool_target_map(base,poolpos);hits=0
    for oldf in range(old_table_end,old_live,4):
        oldv=_i32(base,oldf);oldt=oldf+oldv
        if oldt in target_map:
            nf=oldf+delta_global;_put_rel(out,nf,target_map[oldt]);hits+=1
    return bytes(out),{'base_t1_count':t1c,'base_t2_count':t2c,'t1_count':M,'t2_count':N,'native_count':len(profile_ids),'t1':t1rep,'t2':t2rep,'global_pool_pointer_rehomes':hits,'sha256':sha_bytes(out),'bytes':len(out)}


def build_mapo_product(base:bytes,cache:dict,profile_ids:list[str])->tuple[bytes,dict]:
    """Append V2 slot/object/T50/p58 profiles while preserving ordinary authored MAPO topology."""
    objo,objc=struct.unpack_from('<II',base,8);sloto,slotc=struct.unpack_from('<II',base,0x20);refo,refc=struct.unpack_from('<II',base,0x28);stro,strc=struct.unpack_from('<II',base,0x48);p50,c50,p58,c58=struct.unpack_from('<4I',base,0x50)
    if refc!=slotc or slotc<=0:raise ValueError('ordinary product MAPO requires 1:1 slot/ref table')
    if c58!=0:raise ValueError('ordinary V2 product append currently requires authored base p58 count=0')
    stride=(refo-sloto)//slotc
    if stride!=60:raise ValueError('ordinary product MAPO slot stride !=60')
    profiles=[cache['profiles'][x] for x in profile_ids]
    native_slot_count=sum(len(p['slots']) for p in profiles)
    M=slotc+native_slot_count;N=objc+len(profiles);gap=base[objo+objc*28:stro];new_refo=sloto+M*60;new_objo=new_refo+M*4;new_stro=new_objo+N*28+len(gap);shared=_base_shared_target(base)
    base_sp=[_slot_string_profile(base,sloto+i*60) for i in range(slotc)]
    all_sp=base_sp+[s['strings'] for p in profiles for s in p['slots']]
    strings=bytearray();spos={}
    for sp in all_sp:
        for rec in sp.values():
            if rec and rec['full'] not in spos:spos[rec['full']]=new_stro+len(strings);strings.extend((rec['full']+'\0').encode('utf-16le'))
    slots=bytearray();slotrep=[];profile_slot_ranges=[]
    for i in range(slotc):
        gb=sloto+i*60;row=bytearray(base[gb:gb+60]);sp=base_sp[i];struct.pack_into('<i',row,0x0c,shared-(gb+0x0c))
        for off,key in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
            rec=sp.get(key)
            if rec:struct.pack_into('<i',row,off,(spos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+off))
        slots+=row;slotrep.append({'index':i,'kind':'authored'})
    cur_slot=slotc
    for k,p in enumerate(profiles):
        start_slot=cur_slot;pslots=p['slots']
        for s in pslots:
            gb=sloto+cur_slot*60;row=bytearray(base64.b64decode(s['raw_row_b64']));sp=s['strings'];struct.pack_into('<i',row,0x0c,shared-(gb+0x0c))
            for off,key in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
                rec=sp.get(key)
                if not rec:struct.pack_into('<i',row,off,0)
                else:struct.pack_into('<i',row,off,(spos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+off))
            slots+=row;slotrep.append({'index':cur_slot,'kind':'native_v2','profile_id':profile_ids[k]})
            cur_slot+=1
        profile_slot_ranges.append((start_slot,len(pslots)))
    refs=bytearray()
    for i in range(M):
        rb=new_refo+i*4;refs+=struct.pack('<i',(sloto+i*60)-rb)
    objects=bytearray();objrep=[]
    for i in range(objc):
        oldgb=objo+i*28;row=bytearray(base[oldgb:oldgb+28]);rel=_i32(row,4);cnt=struct.unpack_from('<I',row,8)[0]
        if cnt==0 and rel==0:
            v=_i32(row,0)  # Field data behind the objects moves with them
            if v:struct.pack_into('<i',row,0,oldgb+v-(objo+objc*28)+new_objo+N*28-(new_objo+len(objects)))
            objects+=row;objrep.append({'index':i,'kind':'authored','ref':None})
            continue
        oldt=oldgb+rel
        if oldt<refo or oldt>=refo+refc*4 or (oldt-refo)%4:raise ValueError(f'base MAPO object[{i}] ref target invalid')
        ri=(oldt-refo)//4;gb=new_objo+len(objects);struct.pack_into('<i',row,4,(new_refo+ri*4)-gb);objects+=row;objrep.append({'index':i,'kind':'authored','ref':ri})
    obj_template=bytearray(base[objo:objo+28])
    for k,p in enumerate(profiles):
        i=objc+k;row=bytearray(obj_template);gb=new_objo+len(objects);ri,sc=profile_slot_ranges[k]
        if sc==0:
            struct.pack_into('<iI',row,4,0,0);objects+=row;objrep.append({'index':i,'kind':'native_v2','ref':None,'slot_count':0,'profile_id':profile_ids[k]})
        else:
            struct.pack_into('<iI',row,4,(new_refo+ri*4)-gb,sc);objects+=row;objrep.append({'index':i,'kind':'native_v2','ref':ri,'slot_count':sc,'profile_id':profile_ids[k]})
    out=bytearray(base[:sloto]+slots+refs+objects+gap+strings)
    groups=[];seen=set()
    for p in profiles:
        for g in p['p58_groups']:
            if g['template_sha256'] not in seen:seen.add(g['template_sha256']);groups.append(g)
    np58,nc58,r58=append_p58_templates(out,groups)
    base_t50=[parse_t50_template(base,i) for i in range(objc)]
    nt50=base_t50+[p['t50'] for p in profiles];np50,nc50,r50=append_t50_templates(out,nt50)
    struct.pack_into('<II',out,8,new_objo,N);struct.pack_into('<II',out,0x20,sloto,M);struct.pack_into('<II',out,0x28,new_refo,M);struct.pack_into('<II',out,0x48,new_stro,len(strings)//2);struct.pack_into('<IIII',out,0x50,np50,nc50,np58,nc58)
    return bytes(out),{'base_slots':slotc,'base_objects':objc,'slots':M,'objects':N,'native_count':len(profile_ids),'p58':r58,'p50':r50,'slot_profiles':slotrep,'object_profiles':objrep,'sha256':sha_bytes(out),'bytes':len(out)}



# Appending copies of placements to an ORIGINAL (retail) MAPO / MAPB.
#
# Pointer map of EDF6 MAPO/MAPB, read-only census of all 50 game maps (docs/evidence/p2_duplicate_2026-11-29):
# every pointer is relative to the START OF ITS ROW (not to its field).
#   slot (60 bytes)   +4 +20 +24 +32 +40 +48 strings; +8 quaternions (header table 0x38), +12 translations (0x30),
#                     +16 colours (0x40); the last three never move.
#   ref               one slot each, 1:1
#   object (28 bytes) +0 Field data (gap), +4/+8 its own run of refs, +16 +20 strings, +24 one row of table 0x10
#   table 0x10        {rel to a second run of refs, count, distance}: the far (LOD) slots of that object
#   T50 row           name (the decimal T2 index), sub table, piece count; edges name pieces of the same object
#   MAPB T2 (72)      +0 parent T1, +0x2c {rel, count} of linked T2 indices between T1 and T2
#   MAPB T1 (60)      +4 SGO, +0xc +0x14 +0x24 +0x2c strings; several T2 share one T1 and the order is free
# Only header tables, slots, refs and objects grow in place. The new T50 and 0x10 tables follow the objects.
# Everything else (p58, T50 data, Field data, strings) keeps its bytes and moves as one block; the names of the new
# placements are added to the strings, so the strings stay the file tail and the output can be copied from again.
_SLOT_STRINGS = (4, 20, 24, 32, 40, 48)
_SLOT_HEADER = (8, 12, 16)


class _NativeMapo:
    def __init__(self, data: bytes):
        if len(data) < 0x60 or data[:4] != b'MAPO':
            raise ValueError('not EDF6 MAPO')
        h = struct.unpack_from('<24I', data, 0)
        self.data = data
        self.objo, self.objc = h[2], h[3]
        self.t10, self.c10 = h[4], h[5]
        self.so, self.sc = h[8], h[9]
        self.ro, self.rc = h[10], h[11]
        self.sides = ((h[12], h[13], 12), (h[14], h[15], 16), (h[16], h[17], 16))
        self.st, self.stc = h[18], h[19]
        self.p50, self.c50, self.p58, self.c58 = h[20:24]
        if (h[6], h[7]) != (0, 0):
            raise ValueError('native MAPO header has an unsupported table at 0x18')
        if self.sc == self.rc == 0 and (self.so, self.ro) == (0, 0):
            self.so = self.ro = self.objo  # a map without models has no such tables (5 caves)
        if (self.rc != self.sc or self.ro != self.so + self.sc * 60 or
                self.objo != self.ro + self.rc * 4 or self.c50 != self.objc):
            raise ValueError('native MAPO slot/ref/object tables are not contiguous 1:1')
        self.gap = self.objo + self.objc * 28
        if self.st + self.stc * 2 != len(data):
            raise ValueError('native MAPO string table is not the file tail')
        if not self.gap <= self.p50 <= self.st - 12 * self.c50 or (self.c58 and not self.gap <= self.p58 <= self.st):
            raise ValueError('native MAPO p58/T50 graph is outside the object/string gap')
        if self.c10 and not self.gap <= self.t10 <= self.st - 12 * self.c10:
            raise ValueError('native MAPO table 0x10 is outside the object/string gap')
        if any(c and not 0x60 <= o <= o + c * w <= self.so for o, c, w in self.sides):
            raise ValueError('native MAPO side table outside its header area')

    def text(self, at: int, what: str) -> str:
        if not self.st <= at < len(self.data) or (at - self.st) % 2 or (at != self.st and self.data[at - 2:at] != b'\0\0'):
            raise ValueError(f'native MAPO {what} does not point at a string')
        return _ws16(self.data, at)

    def slot_row(self, i: int) -> dict:
        """The slot with every pointer replaced by what it points at."""
        row = self.so + 60 * i
        raw = bytearray(self.data[row:row + 60])
        out = {}
        for off in _SLOT_STRINGS:
            v = _i32(self.data, row + off)
            out[off] = v if v in (0, -1) else self.text(row + v, f'slot {i} +{off}')
            raw[off:off + 4] = bytes(4)
        for off, (base, count, width) in zip((12, 8, 16), self.sides):
            v = _i32(self.data, row + off)
            if v in (0, -1):
                out[off] = v
            else:
                at = row + v - base
                if not count or at % width or not 0 <= at < count * width:
                    raise ValueError(f'slot {i} +{off} does not point at a row of its table')
                out[off] = ('row', at // width)
            raw[off:off + 4] = bytes(4)
        out['raw'] = bytes(raw)
        return out

    def ref_run(self, first_at: int, count: int, what: str) -> list[int]:
        """Slot indices of a run of refs; the refs must be whole and inside the table."""
        if (first_at - self.ro) % 4 or not self.ro <= first_at <= first_at + 4 * count <= self.objo:
            raise ValueError(f'{what}: slot references outside the ref table')
        out = []
        for k in range(count):
            at = first_at + 4 * k + _i32(self.data, first_at + 4 * k) - self.so
            if at % 60 or not 0 <= at < 60 * self.sc:
                raise ValueError(f'{what}: reference is not a slot')
            out.append(at // 60)
        return out

    def object_row(self, i: int) -> dict:
        row = self.objo + 28 * i
        raw = bytearray(self.data[row:row + 28])
        rel, count = struct.unpack_from('<iI', self.data, row + 4)
        out = {'count': count, 'slots': self.ref_run(row + rel, count, f'object {i}') if count else [],
               'ref': (row + rel - self.ro) // 4 if count else None}
        v = _i32(self.data, row)
        out['field'] = None
        if v:
            if not self.gap <= row + v < self.st:
                raise ValueError(f'object {i} Field data is outside the gap')
            out['field'] = row + v - self.st  # the strings keep their distance to it
        for off in (16, 20):
            v = _i32(self.data, row + off)
            out[off] = v if v in (0, -1) else self.text(row + v, f'object {i} +{off}')
        v = _i32(self.data, row + 24)
        out['far'] = None
        if v not in (0, -1):
            at = row + v - self.t10
            if at % 12 or not 0 <= at < 12 * self.c10:
                raise ValueError(f'object {i} +24 does not point at table 0x10')
            frow = self.t10 + at
            frel, fcount, dist = struct.unpack_from('<iII', self.data, frow)
            out['far'] = {'row': at // 12, 'ref': (frow + frel - self.ro) // 4, 'distance_bits': dist,
                          'slots': self.ref_run(frow + frel, fcount, f'object {i} far list')}
        for off in (0, 4, 16, 20, 24):
            raw[off:off + 4] = bytes(4)
        out['raw'] = bytes(raw)
        return out


def build_mapo_native_append(base: bytes, donor_t2_indices: list[int]) -> tuple[bytes, dict]:
    m = _NativeMapo(base)
    if not donor_t2_indices or any(type(d) is not int or not 0 <= d < m.objc for d in donor_t2_indices):
        raise ValueError('invalid native MAPO donor indices')
    objects = [m.object_row(i) for i in range(m.objc)]
    for i in range(m.sc):
        m.slot_row(i)  # every pointer of every existing slot must be understood before anything moves
    new_slots, new_lists = [], []
    for d in donor_t2_indices:
        o = objects[d]
        if o['field'] is not None:
            raise ValueError(f'object {d} owns Field data and cannot be copied')
        far = o['far']['slots'] if o['far'] else []
        new_lists.append((m.sc + len(new_slots), len(o['slots']), len(far)))
        new_slots += o['slots'] + far
    M, N = m.sc + len(new_slots), m.objc + len(donor_t2_indices)
    new_ro = m.so + 60 * M
    new_objo = new_ro + 4 * M
    far_rows = [list(struct.unpack_from('<iII', base, m.t10 + 12 * k)) for k in range(m.c10)]
    far_refs = [(m.t10 + 12 * k + r[0] - m.ro) // 4 for k, r in enumerate(far_rows)]
    new_far = {}
    for j, d in enumerate(donor_t2_indices):
        if objects[d]['far']:
            first, near, count = new_lists[j]
            new_far[j] = len(far_refs)
            far_refs.append(first + near)
            far_rows.append([0, count, objects[d]['far']['distance_bits']])
    new_p50 = new_objo + 28 * N
    new_t10 = new_p50 + 12 * N
    extra_at = new_t10 + (12 * len(far_rows) if new_far else 0)
    graph_bytes = 0
    for d in donor_t2_indices:
        src = m.p50 + 12 * d
        _nrel, srel, count = struct.unpack_from('<iiI', base, src)
        graph_bytes += sum(8 + 8 * _u32(base, src + srel + 8 * p) for p in range(count))
        if graph_bytes > 64 << 20:
            raise ValueError('native MAPO T50 graph is too large')
    shift = extra_at + graph_bytes - m.gap
    if not new_far:
        new_t10 = m.t10 + shift if m.c10 else 0

    def moved(at: int) -> int:
        """New address of something that was not in a grown table."""
        return at + shift if at >= m.gap else at

    out = bytearray(base[:m.so])
    for k, i in enumerate(list(range(m.sc)) + new_slots):
        src, dst = m.so + 60 * i, m.so + 60 * k
        row = bytearray(base[src:src + 60])
        for off in _SLOT_STRINGS + _SLOT_HEADER:
            v = _i32(base, src + off)
            if v not in (0, -1):
                struct.pack_into('<i', row, off, moved(src + v) - dst)
        out += row
    targets = [(_i32(base, m.ro + 4 * k) + m.ro + 4 * k - m.so) // 60 for k in range(m.rc)] + list(range(m.sc, M))
    for k, s in enumerate(targets):
        out += struct.pack('<i', m.so + 60 * s - (new_ro + 4 * k))
    names = b''.join((str(m.objc + j) + '\0').encode('utf-16-le') for j in range(len(donor_t2_indices)))
    for k in range(N):
        i = k if k < m.objc else donor_t2_indices[k - m.objc]
        src, dst = m.objo + 28 * i, new_objo + 28 * k
        row = bytearray(base[src:src + 28])
        o = objects[i]
        if o['count']:
            ref = o['ref'] if k < m.objc else new_lists[k - m.objc][0]
            struct.pack_into('<i', row, 4, new_ro + 4 * ref - dst)
        if o['field'] is not None:
            struct.pack_into('<i', row, 0, m.st + shift + o['field'] - dst)
        for off in (16, 20):
            v = _i32(base, src + off)
            if v not in (0, -1):
                struct.pack_into('<i', row, off, moved(src + v) - dst)
        if o['far']:
            fr = o['far']['row'] if k < m.objc else new_far[k - m.objc]
            struct.pack_into('<i', row, 24, new_t10 + 12 * fr - dst)
        out += row
    if len(out) != new_p50:
        raise ValueError('native MAPO append layout mismatch')
    t50 = bytearray()
    extra = bytearray()
    name_at = len(base) + shift
    for k in range(N):
        i = k if k < m.objc else donor_t2_indices[k - m.objc]
        src, dst = m.p50 + 12 * i, new_p50 + 12 * k
        nrel, srel, count = struct.unpack_from('<iiI', base, src)
        sub = src + srel
        if count and not m.gap <= sub <= sub + 8 * count <= m.st:
            raise ValueError(f'T50[{i}] sub table is outside the gap')
        if k < m.objc:
            if m.text(src + nrel, f'T50[{i}] name') != str(i):
                raise ValueError(f'T50[{i}] is not named after its index')
            t50 += struct.pack('<iiI', moved(src + nrel) - dst, (moved(sub) - dst) if count or srel else srel, count)
            continue
        sub_at = extra_at + len(extra)
        rows, edges = bytearray(), bytearray()
        for p in range(count):
            at = sub + 8 * p
            edge_count, edge_rel = struct.unpack_from('<Ii', base, at)
            first = at + edge_rel
            if edge_count and not m.gap <= first <= first + 8 * edge_count <= m.st:
                raise ValueError(f'T50[{i}] edges are outside the gap')
            blob = base[first:first + 8 * edge_count]
            if any(struct.unpack_from('<I', blob, 8 * e + 4)[0] >= count for e in range(edge_count)):
                raise ValueError(f'T50[{i}] has an edge to another object')
            row_at = sub_at + 8 * p
            rows += struct.pack('<Ii', edge_count, sub_at + 8 * count + len(edges) - row_at)
            edges += blob
        extra += rows + edges
        t50 += struct.pack('<iiI', name_at - dst, sub_at - dst, count)
        name_at += 2 * (len(str(k)) + 1)
    out += t50
    if new_far:
        for k, (_rel, count, dist) in enumerate(far_rows):
            at = new_t10 + 12 * k
            out += struct.pack('<iII', new_ro + 4 * far_refs[k] - at, count, dist)
    out += extra
    if len(out) != m.gap + shift:
        raise ValueError('native MAPO append layout mismatch')
    out += base[m.gap:]
    for k in range(m.c10):  # in place as well, so that no stale pointer is left behind
        at = m.t10 + shift + 12 * k
        struct.pack_into('<i', out, at, new_ro + 4 * far_refs[k] - at)
    out += names
    struct.pack_into('<II', out, 8, new_objo, N)
    struct.pack_into('<II', out, 0x10, new_t10, len(far_rows) if new_far else m.c10)
    struct.pack_into('<II', out, 0x20, m.so, M)
    struct.pack_into('<II', out, 0x28, new_ro, M)
    struct.pack_into('<II', out, 0x48, m.st + shift, m.stc + len(names) // 2)
    struct.pack_into('<IIII', out, 0x50, new_p50, N, m.p58 + shift if m.p58 >= m.gap else m.p58, m.c58)
    return bytes(out), {'base_slots': m.sc, 'base_objects': m.objc, 'slots': M, 'objects': N,
                        'donors': list(donor_t2_indices), 'far_lists_added': len(new_far),
                        'block_shift': shift, 'sha256': sha_bytes(out), 'bytes': len(out)}


def build_mapb_native_append(base: bytes, additions: list[tuple[int, list[float], list[float]]], seed: str) -> tuple[bytes, dict]:
    """Append T2 rows that share their donor's T1. T1, the link lists and every existing T2 keep their place."""
    if len(base) < 0x90 or base[:4] != b'MAPB' or _u32(base, 4) != 2:
        raise ValueError('not an EDF6 MAPB')
    t1o, t1c, t2o, t2c = struct.unpack_from('<4I', base, 0x18)
    end = t2o + 72 * t2c
    pool = _u32(base, 8)
    if not 0x90 <= t1o < t2o < end <= pool or pool + 2 * _u32(base, 0x0c) != len(base):
        raise ValueError('unsupported MAPB layout')
    grow = 72 * len(additions)
    grow += -grow % 16  # the block after the table keeps its alignment
    out = bytearray(base[:end])
    used = set()
    reserved = set()
    for i in range(t2c):
        row = t2o + 72 * i
        parent = row + _i32(base, row) - t1o
        if parent % 60 or not 0 <= parent < 60 * t1c:
            raise ValueError(f'T2[{i}] parent is not a T1 row')
        reserved.add(bytes(base[row + 0x34:row + 0x44]))
    links_dropped = 0
    for k, (d, position, rotation) in enumerate(additions):
        if type(d) is not int or not 0 <= d < t2c:
            raise ValueError('MAPB donor index out of range')
        src, dst = t2o + 72 * d, end + 72 * k
        row = bytearray(base[src:src + 72])
        struct.pack_into('<i', row, 0, src + _i32(base, src) - dst)
        struct.pack_into('<6f', row, 4, *position, *rotation)
        if _i32(row, 0x2c):
            links_dropped += 1  # the list names other placements of the donor; the copy has none
            struct.pack_into('<i', row, 0x2c, 0)
        row[0x34:0x44] = _token(seed, f'nb3dup{k:02d}', str(d), reserved, used)
        out += row
    out += bytes(grow - 72 * len(additions))
    out += base[end:]
    for i in range(t1c):
        row = t1o + 60 * i
        for off in (4, 0x0c, 0x14, 0x24, 0x2c):
            v = _i32(base, row + off)
            if v in (0, -1):
                continue
            if not end <= row + off + v < len(base):
                raise ValueError(f'T1[{i}] +{off:#x} points in front of the string area')
            struct.pack_into('<i', out, row + off, v + grow)
    for off in (0x70, 0x78, 0x7c, 0x88):
        v = _i32(base, off)
        if v not in (0, -1):
            if not end <= off + v <= len(base):
                raise ValueError(f'MAPB header pointer {off:#x} is unsupported')
            struct.pack_into('<i', out, off, v + grow)
    struct.pack_into('<I', out, 8, pool + grow)
    struct.pack_into('<I', out, 0x24, t2c + len(additions))
    return bytes(out), {'t2_count': t2c + len(additions), 'links_dropped': links_dropped, 'bytes': len(out)}

def _filter_native_rab_for_profiles(nr: bytes, cache: dict, pids: list[str]) -> bytes:
    """Keep only resources needed by the placed native profiles so multi-map caches never bloat authored maps."""
    needed = set()
    for pid in pids:
        for res in (cache['profiles'][pid].get('rab_resources') or []):
            name = res.get('name') if isinstance(res, dict) else res
            if name:
                needed.add(str(name).casefold())
    if not needed:
        return nr
    parsed = parse_ssa_bytes(nr)
    kept = [e for e in parsed['entries'] if e['name'].casefold() in needed]
    if len(kept) == len(parsed['entries']):
        return nr
    return build_ssa(kept, parsed['ver'], parsed['types'], preserve_order=True)


def _import_native_bodies_for_profiles(*, authored_mad: Path, cache_dir: Path, cache: dict, pids: list[str], out_mad: Path) -> dict:
    """Import native collision bodies grouped by each profile's source_collision_file."""
    default_mad = cache['files']['source_collision']
    groups: list[tuple[str, list[int]]] = []
    by_file: dict[str, list[int]] = {}
    for pid in pids:
        prof = cache['profiles'][pid]
        mad_rel = str(prof.get('source_collision_file') or default_mad)
        if mad_rel not in by_file:
            by_file[mad_rel] = []
            groups.append((mad_rel, by_file[mad_rel]))
        for b in (prof.get('native_bodies') or []):
            bi = int(b['source_body_index'])
            if bi not in by_file[mad_rel]:
                by_file[mad_rel].append(bi)
    if not groups:
        return {
            'schema': 'EDF6_NATIVE_REUSE_V2_AUTHORED_MAD_IMPORT_V1',
            'authored_base_sha256': sha_bytes(authored_mad.read_bytes()),
            'imported_body_count': 0,
            'skipped': 'NO_NATIVE_BODIES_FOR_PLACED_PROFILES',
            'output_sha256': sha_bytes(out_mad),
        }
    non_empty_groups = [(mr, idxs) for mr, idxs in groups if idxs]
    if not non_empty_groups:
        if authored_mad.resolve() != out_mad.resolve():
            import shutil
            shutil.copy2(authored_mad, out_mad)
        return {
            'schema': 'EDF6_NATIVE_REUSE_V2_AUTHORED_MAD_IMPORT_V1',
            'authored_base_sha256': sha_bytes(authored_mad.read_bytes()),
            'imported_body_count': 0,
            'skipped': 'NO_NATIVE_BODIES_FOR_PLACED_PROFILES',
            'output_sha256': sha_bytes(out_mad),
        }
    reports = []
    current_src = authored_mad
    for idx, (mad_rel, b_idxs) in enumerate(non_empty_groups):
        tmp = out_mad.with_suffix(f'.MAD.v2tmp_{idx}')
        rep = import_native_bodies(
            authored_mad=current_src,
            native_mad=cache_dir / mad_rel,
            source_body_indices=b_idxs,
            out=tmp,
        )
        rep['source_collision_file'] = mad_rel
        reports.append(rep)
        if idx > 0 and current_src != out_mad:
            current_src.unlink(missing_ok=True)
        current_src = tmp
    current_src.replace(out_mad)
    last = dict(reports[-1])
    if len(reports) > 1:
        last['multi_source_mad_imports'] = reports
        last['imported_body_count'] = sum(int(r.get('imported_body_count', 0)) for r in reports)
    return last


def append_product_build(*,outdir:Path,family:str,cache_dir:Path,placements:list[dict],project_id:str)->dict:
    """Ordinary product path: authored Map Tools build -> V2 append. No synthetic authored scene builder."""
    outdir=Path(outdir);cache_dir=Path(cache_dir);cache=load_cache(cache_dir)
    pids=[str(x['profile_id']) for x in placements]
    for pid in pids:
        if pid not in cache['profiles']:raise ValueError(f'V2 cache lacks profile {pid}')
    macp=outdir/f'{family}.MAC';madp=outdir/f'{family}.MAD';rabp=outdir/f'{family}.RAB'
    _h,blocks=parse_marc(macp.read_bytes());by={b.name.casefold():b for b in blocks}
    if 'map.mapb' not in by or 'map.mapo' not in by:raise ValueError('ordinary product MAC lacks map.mapb/map.mapo')
    transforms=[{'id':x['id'],'position':[float(v) for v in x['position']],'rotation_deg':[float(v) for v in x.get('rotation_deg',[0,0,0])]} for x in placements]
    mb,mbrep=build_mapb_product(by['map.mapb'].payload,cache,pids,transforms,project_id);mo,morep=build_mapo_product(by['map.mapo'].payload,cache,pids)
    rebuilt=[]
    for b in blocks:
        payload=mb if b.name.casefold()=='map.mapb' else (mo if b.name.casefold()=='map.mapo' else b.payload);rebuilt.append(MarcBlock(b.name,payload,b.u1,b.u2,b.u3))
    mac=build_marc(rebuilt);macp.write_bytes(mac)
    nr=_filter_native_rab_for_profiles((cache_dir/cache['files']['native_resources']).read_bytes(),cache,pids);rab,rabrep=merge_rab(rabp.read_bytes(),nr);rabp.write_bytes(rab)
    madrep=_import_native_bodies_for_profiles(authored_mad=madp,cache_dir=cache_dir,cache=cache,pids=pids,out_mad=madp)
    return {'schema':'EDF6_MAP_TOOLS_NATIVE_REUSE_V2_PRODUCT_APPEND_V1','status':'PASS','profile_ids':pids,'placements':transforms,'mapb':mbrep,'mapo':morep,'rab':rabrep,'mad':madrep,'files':{p.name:{'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size} for p in (macp,madp,rabp)},'content_policy':cache.get('content_policy')}

def build_scene(*,profile_root:Path,cache_dir:Path,outdir:Path,profile_ids:list[str],transforms:list[dict],family:str='IG_NATIVE_REUSE_V2_BATCH',project_id:str='native_reuse_v2_batch')->dict:
    profile_root=Path(profile_root);cache_dir=Path(cache_dir);outdir=Path(outdir);outdir.mkdir(parents=True,exist_ok=True);cache=load_cache(cache_dir)
    mb0,terrainrep=authored_runtime_mapb(profile_root);mo0=(profile_root/'Map/mapo.bin').read_bytes();mad0=profile_root/'Collision/floatingislands01.mad';arab=v2core.rebuild_profile_rab(profile_root)
    mb,mbrep=build_mapb(mb0,cache,profile_ids,transforms,project_id);mo,morep=build_mapo(mo0,cache,profile_ids)
    # Build the MARC/MAC envelope from the actual payload lengths. The legacy
    # source-owned V1 helper bakes two header fields from the original 3-slot
    # MAPO layout; once MAPO grows those stale values make the archive header
    # internally inconsistent even though the embedded blocks themselves parse.
    mac=build_marc([
        MarcBlock('grass.merge.sgo', bytes(v2core.GRASS_BYTES), 0, 0, 0),
        MarcBlock('map.mapb', mb, 0, 0, 0),
        MarcBlock('map.mapo', mo, 0, 0, 0),
    ])
    nr=_filter_native_rab_for_profiles((cache_dir/cache['files']['native_resources']).read_bytes(),cache,profile_ids);rab,rabrep=merge_rab(arab,nr)
    mad_path=outdir/f'{family}.MAD';madrep=_import_native_bodies_for_profiles(authored_mad=mad0,cache_dir=cache_dir,cache=cache,pids=profile_ids,out_mad=mad_path)
    paths={'MAC':outdir/f'{family}.MAC','MAPB':outdir/f'{family}.MAPB','MAPO':outdir/f'{family}.MAPO','RAB':outdir/f'{family}.RAB','MAD':mad_path,
           'FINE_MAE':outdir/f'{family}_FINE.MAE','FINE_RAB':outdir/f'{family}_FINE.RAB'}
    paths['MAC'].write_bytes(mac);paths['MAPB'].write_bytes(mb);paths['MAPO'].write_bytes(mo);paths['RAB'].write_bytes(rab)
    paths['FINE_MAE'].write_bytes((profile_root/'Weather/fine.mae').read_bytes())
    paths['FINE_RAB'].write_bytes((profile_root/'Weather/fine.rab').read_bytes())
    files={k:{'name':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size} for k,p in paths.items()}
    runtime_keys=('MAC','MAD','RAB','FINE_MAE','FINE_RAB')
    runtime_resources={files[k]['name']:{'sha256':files[k]['sha256'],'bytes':files[k]['bytes']} for k in runtime_keys}
    rep={'schema':'EDF6_NATIVE_REUSE_V2_SOURCE_OWNED_SCENE_V1','status':'BUILT_OFFLINE_UNQUALIFIED','family':family,'project_id':project_id,'profile_ids':profile_ids,'transforms':transforms,'authored_terrain_profile':terrainrep,'mapb':mbrep,'mapo':morep,'rab':rabrep,'mad':madrep,'files':files,'runtime_resources':runtime_resources,'weather_profile':'fine','content_policy':'OUTPUT_CONTAINS_USER_LOCAL_NATIVE_DERIVATIVES__RUNTIME_BATCH_ONLY__NOT_DISTRIBUTABLE_RELEASE'}
    (outdir/'BUILD_REPORT.json').write_text(json.dumps(rep,indent=2,ensure_ascii=False)+'\n',encoding='utf-8');return rep
