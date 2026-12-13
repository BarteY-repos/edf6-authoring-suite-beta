#!/usr/bin/env python3
from __future__ import annotations
from pathlib import Path
import sys,struct,json,hashlib,shutil,tempfile,subprocess,os,re

HERE=Path(__file__).resolve().parent
PACK=HERE.parent
GAME=PACK.parent
CR=PACK/'CompilerRuntime'
sys.path.insert(0,str(CR))

from obj_contract import load_obj,to_ir,ir_collision
from map_author_compiler import compile_obj, serializer_from_schema, split_payload, sem_type, typ_size, subtype_of
from mdb_tool import MDBModel
from cmpl_tool import decompress
from rab_tool import parse_ssa_bytes,build_ssa
from source_mesh import SourceMesh
from mesh_compound_serializer import serialize_source_mesh
from shape_metadata import body_identity
from tagreader2015 import TagReader,KIND_VOID,KIND_OPAQUE,KIND_BOOL,KIND_INT,KIND_FLOAT,KIND_STRING,KIND_POINTER,KIND_ARRAY,KIND_RECORD
from havok2020_serializer import load_mad_payload,build_payload2,build_marc

ORACLE_FAMILY='IG_FLOATINGISLANDS01'
# Historical runtime-positive profile identity. Product output family belongs to the V25.6 adapter layer.
FAMILY=ORACLE_FAMILY
STEMS=['fi_island_a00001','fi_bridge_000001','fi_island_b00001']
TEXTURES=['fi_surface01-df.dds','fi_surface01-nm.dds','fi_surface01-msk.dds']
GRASS_SHA='5203620371650496f62fe3d8aaaee029c6b9ced2d148fb273fbd2e2a8c9af158'
# NOTE: checksum spelling above is historical typo in one old note; bytes below are authority.
GRASS_HEX='53474f00020100000100000020000000010000002c0000000000000034000000010000000400000000000000080000000000000073006b005f00670072006100730073006c0065006100660035003000340061000000'
PROJECT=PACK/'Project'/'GenericV2'/'project.json'
SCHEMA=PACK/'Schema'/'EDF6_HAVOK_2020_COLLISION_SCHEMA.json'
STATE=PACK/'State'; PREP=STATE/'Prepared'; BACK=STATE/'Backup'; ACTIVE=STATE/'ACTIVE_GENERIC_V2.json'; PREPJSON=STATE/'PRECHECK_GENERIC_V2.json'
MAPDIR=GAME/'Mods'/'MAP'; MIS=GAME/'Mods'/'MISSION'/'MissionPack09'

# authoritative actual digest of the synthesized bytes; do not trust historical comment typo.
def sha_bytes(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def sha(p:Path)->str:return sha_bytes(Path(p).read_bytes())
GRASS_BYTES=bytes.fromhex(GRASS_HEX)
GRASS_SHA_ACTUAL=sha_bytes(GRASS_BYTES)

def fail(s): print('ERROR:',s,file=sys.stderr); raise SystemExit(1)
def writej(p,x):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(x,indent=2)+'\n',encoding='utf-8')
def loadj(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def align(x,a=16):return (x+a-1)&~(a-1)
def u32(b,o):return struct.unpack_from('<I',b,o)[0]
def i32(b,o):return struct.unpack_from('<i',b,o)[0]
def ws16(b,o):
    e=o
    while e+1<len(b) and b[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(b):raise ValueError(f'unterminated UTF16 @{o:#x}')
    return b[o:e].decode('utf-16le')
def relstr_field(b,f):
    v=i32(b,f);return '' if v in (0,-1) else ws16(b,f+v)
def relstr_base(b,base,f):
    v=i32(b,base+f);return '' if v in (0,-1) else ws16(b,base+v)

def parse_marc(b):
    if len(b)<0x24 or b[:4]!=b'MARC':raise ValueError('not MARC')
    c=u32(b,0x18)
    if not 0<c<32:raise ValueError(f'bad MARC count {c}')
    doff=len(b)-c*24;out={};desc=[]
    for i in range(c):
        o=doff+i*24;r,d,s=struct.unpack_from('<iII',b,o);n=ws16(b,o+r)
        if d+s>len(b):raise ValueError('MARC block OOB')
        if n in out:raise ValueError('duplicate MARC block '+n)
        out[n]=b[d:d+s];desc.append((n,d,s))
    return out,desc

def build_mac_conservative(mapb:bytes,mapo:bytes)->bytes:
    grass=GRASS_BYTES
    blocks=[('grass.merge.sgo',grass),('map.mapb',mapb),('map.mapo',mapo)]
    offsets=[];cur=0x24
    for idx,(n,b) in enumerate(blocks):
        if idx:cur=align(cur,16)
        offsets.append(cur);cur+=len(b)
    names_off=align(cur,16); names=b''.join((n+'\0').encode('utf-16le') for n,_ in blocks);desc_off=align(names_off+len(names),16);total=desc_off+24*len(blocks)
    out=bytearray(total);mapo_off=offsets[2];mapo_name_off=names_off+len(('grass.merge.sgo\0'+'map.mapb\0').encode('utf-16le'));vals=[0x4352414d,5,0x24,mapo_off+0x3dc,mapo_off+0x3c4,mapo_name_off+10,len(blocks),names_off,len(names)//2];struct.pack_into('<9I',out,0,*vals)
    for (_,blob),off in zip(blocks,offsets):out[off:off+len(blob)]=blob
    p=names_off;namepos=[]
    for n,_ in blocks:
        raw=(n+'\0').encode('utf-16le');namepos.append(p);out[p:p+len(raw)]=raw;p+=len(raw)
    for i,((n,blob),off,np) in enumerate(zip(blocks,offsets,namepos)):
        ro=desc_off+i*24;struct.pack_into('<iIIIII',out,ro,np-ro,off,len(blob),0,0,0)
    return bytes(out)

def find_v1_root()->Path:
    env=os.environ.get('EDF6_BLANK_PROFILE_ROOT','').strip()
    candidates=[]
    if env:candidates.append(Path(env))
    candidates.append(GAME/'_EDF6_MAP_AUTHOR_BLANK_BACKEND_V1_CONSERVATIVE')
    if GAME.is_dir():
        candidates += sorted([p for p in GAME.glob('_EDF6_MAP_AUTHOR_BLANK_BACKEND_V1_CONSERVATIVE*') if p.is_dir()])
    seen=set()
    for p in candidates:
        try:q=p.resolve()
        except:q=p
        if str(q).lower() in seen:continue
        seen.add(str(q).lower())
        lock=q/'Profile'/'PROFILE_LOCK.json'
        if lock.is_file():return q
    fail('Frozen Conservative V1 profile not found. Expected sibling _EDF6_MAP_AUTHOR_BLANK_BACKEND_V1_CONSERVATIVE with Profile/PROFILE_LOCK.json. Run FREEZE_PROFILE_FROM_P7.cmd there first.')

def load_profile()->dict:
    root=find_v1_root();prof=root/'Profile';lock=loadj(prof/'PROFILE_LOCK.json')
    if lock.get('schema')!='EDF6_BLANK_BACKEND_PROFILE_LOCK_V1':fail('Unsupported V1 profile lock schema')
    for rel,rec in lock.get('components',{}).items():
        p=root/rel
        if not p.is_file():fail(f'Frozen profile component missing: {p}')
        got=sha(p)
        if got!=rec.get('sha256') or p.stat().st_size!=int(rec.get('bytes',-1)):fail(f'Frozen profile component drift: {rel}')
    return {'root':root,'profile':prof,'lock':lock}

def rebuild_profile_rab(prof:Path)->bytes:
    meta=loadj(prof/'RAB'/'rab_profile.json');entries=[]
    for m in meta['entries']:
        # A release carries no textures of the profile map (not cleared for redistribution). A build
        # needs only their entry headers, so a missing one becomes an empty entry.
        path=prof/'RAB'/m['blob'];blob=path.read_bytes() if path.is_file() else b''
        if blob and sha_bytes(blob)!=m['blob_sha256']:raise ValueError(f'RAB profile blob drift {m["name"]}')
        entries.append({'name':m['name'],'tidx':m['tidx'],'hd':m.get('hd',0),'ft':tuple(m.get('ft',[0,0])),'z':m.get('z',0),'blob':blob})
    return build_ssa(entries,int(meta['ver']),list(meta['types']),preserve_order=True)

def baseline_bytes(profile:dict)->dict[str,bytes]:
    prof=profile['profile'];lock=profile['lock']
    mb=(prof/'Map'/'mapb.bin').read_bytes();mo=(prof/'Map'/'mapo.bin').read_bytes();mad=(prof/'Collision'/'floatingislands01.mad').read_bytes();rab=rebuild_profile_rab(prof);mae=(prof/'Weather'/'fine.mae').read_bytes();wrab=(prof/'Weather'/'fine.rab').read_bytes();mac=build_mac_conservative(mb,mo)
    out={f'{FAMILY}.MAC':mac,f'{FAMILY}.MAD':mad,f'{FAMILY}.RAB':rab,f'{FAMILY}_FINE.MAE':mae,f'{FAMILY}_FINE.RAB':wrab}
    exp=lock.get('expected_outputs',{})
    for n,b in out.items():
        r=exp.get(n)
        if not r or sha_bytes(b)!=r.get('sha256') or len(b)!=int(r.get('bytes',-1)):fail(f'Frozen V1 profile does not reproduce its runtime-positive output: {n}')
    return out

def project_data()->dict:
    if not PROJECT.is_file():fail(f'Project missing: {PROJECT}')
    p=loadj(PROJECT)
    if p.get('schema')!='EDF6_GENERIC_BLANK_PROJECT_V2_3SLOT':fail('Unsupported V2 project schema')
    if p.get('map_family')!=FAMILY:fail('V2 milestone keeps map family IG_FLOATINGISLANDS01')
    objs=p.get('objects')
    if not isinstance(objs,list) or len(objs)!=3:fail('V2 3-slot milestone requires exactly three objects')
    stems=[str(x.get('stem','')) for x in objs]
    if set(stems)!=set(STEMS) or len(set(stems))!=3:fail(f'V2 object stem set mismatch: {stems}')
    return p

def patch_mapb_transforms(base:bytes,project:dict)->tuple[bytes,dict]:
    b=bytearray(base);t1o,t1c,t2o,t2c=struct.unpack_from('<4I',b,0x18)
    if t1c!=3 or t2c!=3 or (t2o-t1o)%3:raise ValueError(f'base MAPB not minimal 3/3: {t1c}/{t2c}')
    t1s=(t2o-t1o)//3;t1names=[relstr_field(b,t1o+i*t1s+12) for i in range(3)]
    if set(t1names)!=set(s+'.mdx' for s in STEMS):raise ValueError(f'base T1 identities unexpected {t1names}')
    bystem={x['stem']:x for x in project['objects']};rows=[]
    for i in range(3):
        ro=t2o+i*72;parent=ro+i32(b,ro)
        if not(t1o<=parent<t1o+3*t1s) or (parent-t1o)%t1s:raise ValueError(f'T2[{i}] bad parent')
        ti=(parent-t1o)//t1s;stem=t1names[ti].removesuffix('.mdx');o=bystem[stem]
        pos=o.get('position');rot=o.get('rotation_deg',[0,0,0])
        if not(isinstance(pos,list) and len(pos)==3 and isinstance(rot,list) and len(rot)==3):raise ValueError(f'{stem}: position/rotation malformed')
        vals=[float(x) for x in pos+rot]
        if not all(__import__('math').isfinite(x) for x in vals):raise ValueError(f'{stem}: non-finite transform')
        before=list(struct.unpack_from('<6f',b,ro+4));struct.pack_into('<6f',b,ro+4,*vals);rows.append({'t2_index':i,'stem':stem,'before':before,'after':vals})
    return bytes(b),{'t1_names':t1names,'rows':rows}

def _item_str(r,payload,idx):
    it=r.items[idx];start=r.dataStart+it.offset
    return payload[start:start+it.count].split(b'\0',1)[0].decode('utf-8')

def _translate_refs(buf,typ,base,mapping,path=''):
    st=sem_type(typ);k=getattr(st,'kind',None)
    if k in (KIND_VOID,KIND_OPAQUE,KIND_BOOL,KIND_INT,KIND_FLOAT,None):return
    if k in (KIND_STRING,KIND_POINTER):
        old=struct.unpack_from('<I',buf,base)[0]
        if old in mapping:struct.pack_into('<I',buf,base,mapping[old])
        return
    if k==KIND_ARRAY:
        fixed=st.format>>8;sub=subtype_of(st)
        if fixed:
            es=typ_size(sub)
            if not sub or not es:raise ValueError(f'bad fixed array type {path}')
            for i in range(fixed):_translate_refs(buf,sub,base+i*es,mapping,f'{path}[{i}]')
        else:
            old=struct.unpack_from('<I',buf,base)[0]
            if old in mapping:struct.pack_into('<I',buf,base,mapping[old])
        return
    if k==KIND_RECORD:
        for m in typ.allMembers:_translate_refs(buf,m.typ,base+m.byteOffset,mapping,f'{path}.{m.name}' if path else m.name)
        return
    raise ValueError((k,typ.name,path))

def _compact_mad(path:Path,out:Path)->dict:
    payload=load_mad_payload(path);r=TagReader(payload);parts=split_payload(payload)
    if not r.items[1].typ or r.items[1].typ.name!='hkRootLevelContainer':raise ValueError('MAD item1 root mismatch')
    _scan_cache={}
    def scan_class(typ):
        # 0=no references, 1=contains references, -1=opaque/unsupported reachable bytes.
        key=id(typ)
        if key in _scan_cache:return _scan_cache[key]
        st=sem_type(typ);k=getattr(st,'kind',None)
        if k in (KIND_VOID,KIND_BOOL,KIND_INT,KIND_FLOAT,None):q=0
        elif k==KIND_OPAQUE:q=-1
        elif k in (KIND_STRING,KIND_POINTER):q=1
        elif k==KIND_ARRAY:
            fixed=st.format>>8;sub=subtype_of(st);q=scan_class(sub) if fixed else 1
        elif k==KIND_RECORD:
            vals=[scan_class(m.typ) for m in typ.allMembers];q=-1 if -1 in vals else (1 if 1 in vals else 0)
        else:raise ValueError((k,typ.name,'scan_class'))
        _scan_cache[key]=q;return q
    def refs_for(idx):
        it=r.items[idx]
        if not it.typ or not it.count:return set()
        es=typ_size(it.typ)
        if not es:raise ValueError(f'zero type size {idx}')
        cls=scan_class(it.typ)
        if cls<0:raise ValueError(f'opaque reachable field item={idx} {it.typ.name}')
        if cls==0:return set()
        refs=set()
        def walk(typ,base,path=''):
            st=sem_type(typ);k=getattr(st,'kind',None)
            if k in (KIND_VOID,KIND_BOOL,KIND_INT,KIND_FLOAT,None):return
            if k==KIND_OPAQUE:raise ValueError(f'opaque reachable field item={idx} {path}')
            if k in (KIND_STRING,KIND_POINTER):
                v=struct.unpack_from('<I',payload,base)[0]
                if v:
                    if v>=len(r.items):raise ValueError(f'bad ref {v}')
                    refs.add(v)
                return
            if k==KIND_ARRAY:
                fixed=st.format>>8;sub=subtype_of(st)
                if fixed:
                    sc=scan_class(sub)
                    if sc<0:raise ValueError(f'opaque reachable fixed-array subtype item={idx} {path}')
                    if sc==0:return
                    sz=typ_size(sub)
                    if not sz:raise ValueError('zero subtype size')
                    for j in range(fixed):walk(sub,base+j*sz,f'{path}[{j}]')
                else:
                    v=struct.unpack_from('<I',payload,base)[0]
                    if v:
                        if v>=len(r.items):raise ValueError(f'bad array ref {v}')
                        refs.add(v)
                return
            if k==KIND_RECORD:
                for m in typ.allMembers:
                    sc=scan_class(m.typ)
                    if sc<0:raise ValueError(f'opaque reachable field item={idx} '+(f'{path}.{m.name}' if path else m.name))
                    if sc==1:walk(m.typ,base+m.byteOffset,f'{path}.{m.name}' if path else m.name)
                return
            raise ValueError((k,typ.name,path))
        for n in range(it.count):walk(it.typ,r.dataStart+it.offset+n*es)
        return refs
    seen=set();stack=[1]
    while stack:
        i=stack.pop()
        if i in seen:continue
        if not 0<i<len(r.items):raise ValueError(f'root closure bad item {i}')
        seen.add(i);stack.extend(refs_for(i))
    reachable=sorted(seen);mapping={old:new for new,old in enumerate(reachable,start=1)};newdata=bytearray();newitems=[(0,0,0)]
    def remap(raw,typ,base,path=''):
        cls=scan_class(typ)
        if cls<0:raise ValueError(f'opaque reachable remap field {path}')
        if cls==0:return
        st=sem_type(typ);k=getattr(st,'kind',None)
        if k in (KIND_VOID,KIND_OPAQUE,KIND_BOOL,KIND_INT,KIND_FLOAT,None):return
        if k in (KIND_STRING,KIND_POINTER):
            old=struct.unpack_from('<I',raw,base)[0]
            if old:
                if old not in mapping:raise ValueError(f'unreachable ref {old}')
                struct.pack_into('<I',raw,base,mapping[old])
            return
        if k==KIND_ARRAY:
            fixed=st.format>>8;sub=subtype_of(st)
            if fixed:
                sc=scan_class(sub)
                if sc<0:raise ValueError(f'opaque reachable fixed-array remap {path}')
                if sc==0:return
                sz=typ_size(sub)
                for j in range(fixed):remap(raw,sub,base+j*sz)
            else:
                old=struct.unpack_from('<I',raw,base)[0]
                if old:
                    if old not in mapping:raise ValueError(f'unreachable array ref {old}')
                    struct.pack_into('<I',raw,base,mapping[old])
            return
        if k==KIND_RECORD:
            for m in typ.allMembers:
                sc=scan_class(m.typ)
                if sc<0:raise ValueError(f'opaque reachable remap member {m.name}')
                if sc==1:remap(raw,m.typ,base+m.byteOffset)
            return
        raise ValueError((k,typ.name,path))
    for old in reachable:
        it=r.items[old];es=typ_size(it.typ);size=it.count*es;want=it.offset%16
        while len(newdata)%16!=want:newdata.append(0)
        off=len(newdata);raw=bytearray(payload[r.dataStart+it.offset:r.dataStart+it.offset+size])
        cls=scan_class(it.typ)
        if cls<0:raise ValueError(f'opaque reachable compact item {old} {it.typ.name}')
        if cls==1:
            for n in range(it.count):remap(raw,it.typ,n*es)
        newdata+=raw;flag=struct.unpack_from('<I',parts['item_table'],old*12)[0];newitems.append((flag,off,it.count))
    ob=build_marc(build_payload2(bytes(newdata),parts['type_scope'],newitems));out.write_bytes(ob)
    return {'source_items':len(r.items)-1,'reachable_items':len(reachable),'removed_items':len(r.items)-1-len(reachable),'output_items':len(newitems)-1,'bytes':len(ob),'sha256':sha_bytes(ob)}

def replace_mad_geometry(base_mad:Path,compiled:list[dict],out:Path)->dict:
    payload=load_mad_payload(base_mad);parts=split_payload(payload);r=TagReader(payload)
    if r.sdkVersion!='20200100':raise ValueError(f'base MAD SDK {r.sdkVersion}')
    systems=[i for i,it in enumerate(r.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1]
    if len(systems)!=1:raise ValueError(f'expected one PhysicsSystemData, got {systems}')
    sy=systems[0];so=r.items[sy].offset;body_old=struct.unpack_from('<I',parts['data_content'],so+8)[0];bi=r.items[body_old];bsz=typ_size(bi.typ)
    if bi.count!=3 or bsz!=160:raise ValueError(f'V2 base MAD body array not 3x160: {bi.count}x{bsz}')
    oldb=parts['data_content'][bi.offset:bi.offset+3*160];body_stems=[]
    for i in range(3):
        ni=struct.unpack_from('<I',oldb,i*160+20)[0];n=_item_str(r,payload,ni)
        if not n.endswith('.polymsh'):raise ValueError('unexpected body name '+n)
        body_stems.append(n[:-8])
    if set(body_stems)!=set(STEMS):raise ValueError(f'base MAD body identity set mismatch {body_stems}')
    bystem={x['stem']:x for x in compiled};schema=json.loads(SCHEMA.read_text(encoding='utf-8'));s,_=serializer_from_schema(schema);local=[]
    for ordinal,stem in enumerate(body_stems):
        ir=bystem[stem]['ir'];verts,tris=ir_collision(ir);mesh=SourceMesh(tuple(verts),tuple(tris),(0xFFFF,)*len(tris),0.0,'GENERIC_BLANK_V2_OBJ_IR')
        mb=serialize_source_mesh(s,mesh,identity=body_identity(stem+'.polymsh',ordinal),preserve_material_tags=False);local.append({'stem':stem,'shape_local':mb.shape_item,'triangles':len(tris),'volume':float(mb.f100.volume)})
    olditems=[struct.unpack_from('<3I',parts['item_table'],i*12) for i in range(len(r.items))];first=len(olditems);mapping={i:first+i-1 for i in range(1,len(s.items))};gdata=bytearray(s.data)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li];tid=flag&0xffffff
        if tid>=len(r.types):raise ValueError(f'generated type id {tid} beyond base TYPE table')
        typ=r.types[tid];es=typ_size(typ)
        if not es:raise ValueError(f'zero generated type size {li} {typ.name}')
        for n in range(cnt):_translate_refs(gdata,typ,off+n*es,mapping)
    data=bytearray(parts['data_content'])
    while len(data)%16:data.append(0)
    gb=len(data);data+=gdata;newitems=list(olditems)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li];newitems.append((flag,gb+off,cnt))
    bodies=bytearray(oldb)
    for i,x in enumerate(local):struct.pack_into('<I',bodies,i*160,mapping[x['shape_local']])
    while len(data)%16:data.append(0)
    bo=len(data);data+=bodies;body_new=len(newitems);newitems.append((olditems[body_old][0],bo,3));struct.pack_into('<I',data,so+8,body_new)
    tmp=out.with_name(out.name+'.precompact.tmp');tmp.write_bytes(build_marc(build_payload2(bytes(data),parts['type_scope'],newitems)))
    comp=_compact_mad(tmp,out);tmp.unlink(missing_ok=True)
    # reopen semantic gate
    op=load_mad_payload(out);rr=TagReader(op);sys2=[i for i,it in enumerate(rr.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1]
    if len(sys2)!=1:raise ValueError('candidate system count mismatch')
    sa=rr.dataStart+rr.items[sys2[0]].offset;ba=struct.unpack_from('<I',op,sa+8)[0]
    if rr.items[ba].count!=3 or typ_size(rr.items[ba].typ)!=160:raise ValueError('candidate body array mismatch')
    raw=out.read_bytes()
    for stem in STEMS:
        if raw.count((stem+'.polymsh').encode('ascii'))!=2:raise ValueError(f'candidate MAD identity count !=2 for {stem}')
    return {'base_body_order':body_stems,'generated_shapes':local,'compaction':comp,'sha256':sha(out),'bytes':out.stat().st_size}

def run_mad_audits(mad:Path,outdir:Path)->dict:
    cmds=[
      [sys.executable,str(CR/'audit_mad_wire.py'),str(mad),'--report',str(outdir/'MAD_WIRE.json')],
      [sys.executable,str(CR/'audit_first_primitive_index.py'),str(mad),'--module-dir',str(CR),'--json',str(outdir/'MAD_FPI.json')],
      [sys.executable,str(CR/'audit_all_compressed_mesh_broadphase.py'),str(mad),'--out',str(outdir/'MAD_BROADPHASE.json')],
    ]
    logs=[]
    for cmd in cmds:
        cp=subprocess.run(cmd,capture_output=True,text=True)
        logs.append({'cmd':[Path(x).name if i<2 else x for i,x in enumerate(cmd)],'returncode':cp.returncode,'stdout_tail':cp.stdout[-2000:],'stderr_tail':cp.stderr[-2000:]})
        if cp.returncode!=0:raise ValueError(f'MAD audit failed: {Path(cmd[1]).name}\n{cp.stdout}\n{cp.stderr}')
    return {'status':'PASS','runs':logs}

def compile_candidate(profile:dict,outdir:Path)->dict:
    if outdir.exists():shutil.rmtree(outdir)
    outdir.mkdir(parents=True);assetout=outdir/'CompiledAssets';assetout.mkdir()
    p=project_data();base=baseline_bytes(profile);prof=profile['profile']
    # Validate and obtain current runtime-positive material scaffold from frozen RAB.
    rp=parse_ssa_bytes(base[f'{FAMILY}.RAB']);by={e['name'].casefold():e for e in rp['entries']}
    expected={s+'.mdb' for s in STEMS}|set(TEXTURES)|{x[:-4]+'.lod.dds' for x in TEXTURES}
    if set(e['name'] for e in rp['entries'])!=expected:raise ValueError('V1 profile RAB is not exact P7 project-owned 9-entry roster')
    first=by[(STEMS[0]+'.mdb').casefold()];raw=decompress(first['blob']) if first['blob'][:4]==b'CMPL' else first['blob'];scaffold=assetout/'_material_scaffold.mdb';scaffold.write_bytes(raw);sm=MDBModel(raw)
    if [x['filename'].casefold() for x in sm.textures]!=[x.casefold() for x in TEXTURES]:raise ValueError(f'P7 scaffold texture table unexpected {[x["filename"] for x in sm.textures]}')
    compiled=[];reports=[]
    for obj in p['objects']:
        stem=obj['stem'];src=PACK/obj['obj'];scale=obj.get('scale',[1,1,1]);uv=obj.get('uv',{'mode':'world_box','meters_per_tile':6.0})
        if not src.is_file():raise ValueError(f'OBJ missing {src}')
        ir,rep,resources=compile_obj(src,stem,scaffold,assetout,uv_cfg=uv,material_cfg=None,resolve_path=lambda x:PACK/x,scale=scale)
        if resources:raise ValueError(f'V2 geometry milestone should inherit frozen P7 textures, got new resources for {stem}')
        compiled.append({'stem':stem,'ir':ir,'rep':rep});reports.append(rep)
    # Candidate RAB: same exact 9 resource identities/order; replace only three MODEL blobs.
    entries=[]
    for e in rp['entries']:
        ne=dict(e)
        if e['name'].casefold() in {(s+'.mdb').casefold() for s in STEMS}:
            stem=e['name'][:-4];ne['blob']=(assetout/(stem+'.mdb.cmpl')).read_bytes()
        entries.append(ne)
    rab=build_ssa(entries,rp['ver'],rp['types'],preserve_order=True);(outdir/f'{FAMILY}.RAB').write_bytes(rab)
    # Candidate MAPB transforms + conservative MAC, MAPO byte-exact profile.
    mapb0=(prof/'Map'/'mapb.bin').read_bytes();mapo=(prof/'Map'/'mapo.bin').read_bytes();mapb,trep=patch_mapb_transforms(mapb0,p);mac=build_mac_conservative(mapb,mapo);(outdir/f'{FAMILY}.MAC').write_bytes(mac)
    # Candidate collision: same three body identities/metadata, replace shape graph from OBJ IR, compact root closure.
    madrep=replace_mad_geometry(prof/'Collision'/'floatingislands01.mad',compiled,outdir/f'{FAMILY}.MAD')
    shutil.copy2(prof/'Weather'/'fine.mae',outdir/f'{FAMILY}_FINE.MAE');shutil.copy2(prof/'Weather'/'fine.rab',outdir/f'{FAMILY}_FINE.RAB')
    audits=run_mad_audits(outdir/f'{FAMILY}.MAD',outdir)
    graph=validate_candidate(outdir,p,base,compiled)
    if graph['status']!='PASS':raise ValueError('candidate graph closure FAIL: '+json.dumps(graph['dangling'],indent=2))
    files={q.name:{'sha256':sha(q),'bytes':q.stat().st_size} for q in sorted(outdir.glob(f'{FAMILY}*')) if q.is_file()}
    rep={'schema':'EDF6_GENERIC_BLANK_BACKEND_V2_BUILD_REPORT','project':p,'base_profile_lock_sha256':sha(profile['profile']/'PROFILE_LOCK.json'),'compiled_objects':reports,'transform_patch':trep,'mad':madrep,'mad_audits':audits,'graph':graph,'files':files}
    writej(outdir/'BUILD_REPORT.json',rep);scaffold.unlink(missing_ok=True)
    return rep

def validate_candidate(outdir:Path,p:dict,base:dict,compiled:list[dict])->dict:
    edges=[];bad=[]
    mac=(outdir/f'{FAMILY}.MAC').read_bytes();blocks,_=parse_marc(mac);want={'grass.merge.sgo','map.mapb','map.mapo'}
    st='resolved' if set(blocks)==want else 'mismatch';edges.append({'from':'MAC','rel':'block-set','to':sorted(blocks),'status':st});bad += [] if st=='resolved' else [edges[-1]]
    if blocks.get('grass.merge.sgo')!=GRASS_BYTES:bad.append({'from':'MAC','rel':'grass-shim','status':'mismatch'})
    mb=blocks['map.mapb'];mo=blocks['map.mapo'];t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb,0x18);t1s=(t2o-t1o)//t1c
    t1names=[relstr_field(mb,t1o+i*t1s+12) for i in range(t1c)]
    counts={'t1':t1c,'t2':t2c,'slots':u32(mo,0x24),'refs':u32(mo,0x2c),'objects':u32(mo,0x0c)};st='resolved' if counts=={'t1':3,'t2':3,'slots':3,'refs':3,'objects':3} else 'mismatch';edges.append({'from':'MAPB/MAPO','rel':'cardinality','to':counts,'status':st});bad += [] if st=='resolved' else [edges[-1]]
    # manifest transform closure via T2 parent identity
    exp={x['stem']:x for x in p['objects']};seen=[]
    for i in range(t2c):
        ro=t2o+i*72;parent=ro+i32(mb,ro);ti=(parent-t1o)//t1s if t1o<=parent<t1o+t1c*t1s else -1;stem=t1names[ti][:-4] if 0<=ti<len(t1names) else '?';vals=list(struct.unpack_from('<6f',mb,ro+4));o=exp.get(stem);wantv=[float(x) for x in (o['position']+o.get('rotation_deg',[0,0,0]))] if o else []
        ok=len(wantv)==6 and all(abs(a-b)<1e-4 for a,b in zip(vals,wantv));e={'from':f'T2[{i}]','rel':'manifest-transform','to':stem,'actual':vals,'expected':wantv,'status':'resolved' if ok else 'mismatch'};edges.append(e);seen.append(stem);bad += [] if ok else [e]
    rp=parse_ssa_bytes((outdir/f'{FAMILY}.RAB').read_bytes());actual={e['name'] for e in rp['entries']};expected=set(s+'.mdb' for s in STEMS)|set(TEXTURES)|set(x[:-4]+'.lod.dds' for x in TEXTURES);st='resolved' if actual==expected else 'mismatch';e={'from':'RAB','rel':'exact-9-resource-roster','to':sorted(actual),'status':st};edges.append(e);bad += [] if st=='resolved' else [e]
    by={e['name'].casefold():e for e in rp['entries']};oslot,cslot=u32(mo,0x20),u32(mo,0x24);oref=u32(mo,0x28);stride=(oref-oslot)//cslot if cslot else 0
    for i,s in enumerate(STEMS):
        bo=oslot+i*stride;slot={'hkt':relstr_base(mo,bo,4),'hk_mdb':relstr_base(mo,bo,0x14),'hk_hkt':relstr_base(mo,bo,0x18),'mdb':relstr_base(mo,bo,0x20)};wantslot={'hkt':s+'.hkt','hk_mdb':s+'_hk.mdb','hk_hkt':'','mdb':s+'.mdb'};ok=slot==wantslot;e={'from':s+'.mdx','rel':'MAPO.slot','to':slot,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad += [] if ok else [e]
        me=by.get((s+'.mdb').casefold());ok=bool(me);e={'from':s,'rel':'RAB.MODEL','to':s+'.mdb','status':'resolved' if ok else 'dangling'};edges.append(e);bad += [] if ok else [e]
        if me:
            raw=decompress(me['blob']) if me['blob'][:4]==b'CMPL' else me['blob'];m=MDBModel(raw);got=[x['filename'].casefold() for x in m.textures];ok=got==[x.casefold() for x in TEXTURES];e={'from':s+'.mdb','rel':'texture-table','to':got,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad += [] if ok else [e]
            for mat in m.materials:
                for sm in mat['samplers']:
                    ix=sm['texture_index'];fn=m.textures[ix]['filename'] if ix<len(m.textures) else '';lod=fn[:-4]+'.lod.dds' if fn.lower().endswith('.dds') else '';hd=by.get(fn.casefold());le=by.get(lod.casefold());ok=bool(hd and le and rp['types'][hd['tidx']].casefold()=='hd-texture' and rp['types'][le['tidx']].casefold()=='texture');e={'from':s+'.mdb:'+sm['slot_name'],'rel':'sampler->HD+LOD','to':fn,'status':'resolved' if ok else 'dangling'};edges.append(e);bad += [] if ok else [e]
    mad=(outdir/f'{FAMILY}.MAD').read_bytes()
    for s in STEMS:
        n=mad.count((s+'.polymsh').encode());ok=n==2;e={'from':s+'.hkt','rel':'MAD.body','to':s+'.polymsh','occurrences':n,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad += [] if ok else [e]
    # Weather must be byte-exact passthrough from frozen runtime-positive profile.
    for n in [f'{FAMILY}_FINE.MAE',f'{FAMILY}_FINE.RAB']:
        ok=(outdir/n).read_bytes()==base[n];e={'from':'weather','rel':'byte-exact-passthrough','to':n,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad += [] if ok else [e]
    return {'status':'PASS' if not bad else 'FAIL','edges':edges,'dangling':bad}

def build_twice(profile:dict,target:Path)->dict:
    a=target/'A';b=target/'B';ra=compile_candidate(profile,a);rb=compile_candidate(profile,b)
    fa=ra['files'];fb=rb['files'];
    if fa!=fb:raise ValueError('V2 deterministic double-build mismatch')
    return {'A':ra,'B':rb,'files':fa}

def active_base_gate(profile:dict,base:dict):
    exp=profile['lock']['expected_outputs']
    for n in [f'{FAMILY}.MAC',f'{FAMILY}.MAD',f'{FAMILY}.RAB',f'{FAMILY}_FINE.MAE',f'{FAMILY}_FINE.RAB']:
        p=MAPDIR/n;r=exp[n]
        if not p.is_file():fail(f'Active P7 base file missing: {p}')
        if sha(p)!=r['sha256'] or p.stat().st_size!=int(r['bytes']):fail(f'Active P7 base drift: {n} got={sha(p)} want={r["sha256"]}')
    # mission-side map reference should already target project family; lock hash if available.
    recs=profile['lock'].get('source_provenance',{}).get('mission_ac',[])
    for r in recs:
        p=GAME/r['rel']
        if not p.is_file() or sha(p)!=r['after_sha256']:fail(f'MissionPack09 carrier drift: {p}')
        raw=p.read_bytes().lower()
        if b'app:/map/ig_floatingislands01.mac' not in raw:fail(f'Mission carrier no longer references FloatingIslands01: {p}')

def precheck():
    if ACTIVE.exists():fail('Generic V2 is already active; restore first.')
    profile=load_profile();base=baseline_bytes(profile);active_base_gate(profile,base)
    if PREP.exists():shutil.rmtree(PREP)
    PREP.mkdir(parents=True)
    tmp=STATE/'DoubleBuild'
    if tmp.exists():shutil.rmtree(tmp)
    rr=build_twice(profile,tmp);shutil.copytree(tmp/'A',PREP,dirs_exist_ok=True);shutil.rmtree(tmp)
    manifest={'artifact':'GENERIC_BLANK_BACKEND_V2_3SLOT','profile_root':str(profile['root']),'profile_lock_sha256':sha(profile['profile']/'PROFILE_LOCK.json'),'base_files':{n:{'sha256':sha_bytes(b),'bytes':len(b)} for n,b in base.items()},'candidate_files':rr['files'],'project_sha256':sha(PROJECT),'status':'PRECHECK_PASS'};writej(PREPJSON,manifest)
    print('PRECHECK PASS: Generic Blank Backend V2 candidate built twice deterministically.')
    print('Full graph closure PASS; MAD wire/FPI/broadphase PASS.')
    for n,r in rr['files'].items():print(' ',n,r['bytes'],r['sha256'])
    print('No game file changed.')

def install():
    if ACTIVE.exists():fail('Generic V2 already active.')
    if not PREPJSON.is_file():fail('Run PRECHECK_GENERIC_V2.cmd first.')
    q=loadj(PREPJSON);profile=load_profile();base=baseline_bytes(profile);active_base_gate(profile,base)
    if sha(profile['profile']/'PROFILE_LOCK.json')!=q['profile_lock_sha256']:fail('Frozen V1 profile lock changed after PRECHECK')
    if sha(PROJECT)!=q['project_sha256']:fail('V2 project changed after PRECHECK')
    for n,r in q['candidate_files'].items():
        p=PREP/n
        if not p.is_file() or sha(p)!=r['sha256'] or p.stat().st_size!=r['bytes']:fail(f'Prepared candidate drift: {n}')
    if BACK.exists():fail('Stale Generic V2 backup exists; restore/clean State first.')
    BACK.mkdir(parents=True)
    changed=[f'{FAMILY}.MAC',f'{FAMILY}.MAD',f'{FAMILY}.RAB']
    for n in changed:
        shutil.copy2(MAPDIR/n,BACK/n)
        if sha(BACK/n)!=q['base_files'][n]['sha256']:fail('Backup verification failed '+n)
    try:
        for n in changed:shutil.copy2(PREP/n,MAPDIR/n)
        for n in changed:
            if sha(MAPDIR/n)!=q['candidate_files'][n]['sha256']:raise RuntimeError('publish hash mismatch '+n)
        # weather remains exact base and is deliberately not rewritten
        for n in [f'{FAMILY}_FINE.MAE',f'{FAMILY}_FINE.RAB']:
            if sha(MAPDIR/n)!=q['base_files'][n]['sha256']:raise RuntimeError('weather changed during install '+n)
        writej(ACTIVE,{'artifact':'GENERIC_BLANK_BACKEND_V2_3SLOT','candidate_files':q['candidate_files'],'base_files':q['base_files'],'changed':changed,'profile_lock_sha256':q['profile_lock_sha256'],'project_sha256':q['project_sha256']})
    except Exception:
        for n in changed:
            if (BACK/n).is_file():shutil.copy2(BACK/n,MAPDIR/n)
        raise
    print('INSTALL PASS: Generic Blank Backend V2 is active.')
    print('Scene: octagonal lower platform -> rising ramp -> elevated rotated platform.')

def status():
    if ACTIVE.is_file():
        s=loadj(ACTIVE)
        for n in s['changed']:
            if not (MAPDIR/n).is_file() or sha(MAPDIR/n)!=s['candidate_files'][n]['sha256']:fail('Active V2 drift: '+n)
        for n in [f'{FAMILY}_FINE.MAE',f'{FAMILY}_FINE.RAB']:
            if not (MAPDIR/n).is_file() or sha(MAPDIR/n)!=s['base_files'][n]['sha256']:fail('Active weather drift: '+n)
        print('ACTIVE PASS: Generic Blank Backend V2 installed; candidate hashes and weather passthrough verified.');return
    profile=load_profile();base=baseline_bytes(profile)
    try:active_base_gate(profile,base);print('NOT ACTIVE: exact runtime-positive P7 base is active.');return
    except SystemExit:pass
    fail('UNKNOWN STATE')

def restore():
    if not ACTIVE.is_file() or not BACK.is_dir():fail('Generic V2 active marker/backup missing.')
    s=loadj(ACTIVE)
    for n in s['changed']:
        if not (MAPDIR/n).is_file() or sha(MAPDIR/n)!=s['candidate_files'][n]['sha256']:fail('Active V2 drift; refusing restore: '+n)
        if not (BACK/n).is_file() or sha(BACK/n)!=s['base_files'][n]['sha256']:fail('Backup drift; refusing restore: '+n)
    for n in s['changed']:shutil.copy2(BACK/n,MAPDIR/n)
    for n in s['changed']:
        if sha(MAPDIR/n)!=s['base_files'][n]['sha256']:fail('Restore verification failed '+n)
    shutil.rmtree(STATE)
    print('RESTORE PASS: exact runtime-positive P7 base restored.')

def build_offline():
    profile=load_profile();out=PACK/'Build'
    if out.exists():shutil.rmtree(out)
    tmp=PACK/'_determinism_tmp'
    if tmp.exists():shutil.rmtree(tmp)
    rr=build_twice(profile,tmp);shutil.copytree(tmp/'A',out);shutil.rmtree(tmp)
    print('BUILD PASS: Generic V2 built from frozen V1 profile only.')
    for n,r in rr['files'].items():print(' ',n,r['bytes'],r['sha256'])

def main():
    if len(sys.argv)!=2 or sys.argv[1] not in {'build','precheck','install','status','restore'}:fail('Usage: V2GenericBackend.py build|precheck|install|status|restore')
    {'build':build_offline,'precheck':precheck,'install':install,'status':status,'restore':restore}[sys.argv[1]]()
if __name__=='__main__':main()
