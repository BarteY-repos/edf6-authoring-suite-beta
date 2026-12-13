#!/usr/bin/env python3
from __future__ import annotations
from pathlib import Path
import sys,struct,json,hashlib,shutil,subprocess,os,re,math

HERE=Path(__file__).resolve().parent
PACK=HERE.parent
GAME=PACK.parent
CR=PACK/'CompilerRuntime'
sys.path.insert(0,str(HERE))
sys.path.insert(0,str(CR))
import V2Core as core
from mdb_tool import MDBModel
from cmpl_tool import decompress
from rab_tool import parse_ssa_bytes,build_ssa
from source_mesh import SourceMesh
from mesh_compound_serializer import serialize_source_mesh
from shape_metadata import body_identity
from mesh_compound_serializer import serialize_mesh_compound_streaming
from tagreader2015 import TagReader
from map_author_compiler import compile_obj,serializer_from_schema,split_payload,typ_size
from havok2020_serializer import load_mad_payload,build_payload2,build_marc

ORACLE_FAMILY=core.ORACLE_FAMILY
# V3 is a frozen oracle/profile compiler; V25.6 product publication is handled by editor_full_map_adapter.
FAMILY=ORACLE_FAMILY
TEXTURES=core.TEXTURES
PROJECT=PACK/'Project'/'GenericV3'/'project.json'
SCHEMA=PACK/'Schema'/'EDF6_HAVOK_2020_COLLISION_SCHEMA.json'
STATE=PACK/'State'; PREP=STATE/'Prepared'; BACK=STATE/'Backup'; ACTIVE=STATE/'ACTIVE_GENERIC_V3.json'; PREPJSON=STATE/'PRECHECK_GENERIC_V3.json'
MAPDIR=GAME/'Mods'/'MAP'


def fail(s): print('ERROR:',s,file=sys.stderr); raise SystemExit(1)
def sha_bytes(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def sha(p:Path)->str:return sha_bytes(Path(p).read_bytes())
def loadj(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def writej(p,x):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(x,indent=2)+'\n',encoding='utf-8')
def u32(b,o):return struct.unpack_from('<I',b,o)[0]
def i32(b,o):return struct.unpack_from('<i',b,o)[0]
def put_rel_field(b,f,target):struct.pack_into('<i',b,f,target-f)
def ws16(b,o):
    e=o
    while e+1<len(b) and b[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(b):raise ValueError(f'unterminated UTF16 @{o:#x}')
    return b[o:e].decode('utf-16le')
def relstr_field(b,f):
    v=i32(b,f);return '' if v in (0,-1) else ws16(b,f+v)
def relstr_base(b,base,f):
    v=i32(b,base+f);return '' if v in (0,-1) else ws16(b,base+v)
def reltarget_field(b,f):return f+i32(b,f)
def align_mod(x,mod,a=16):return x+((mod-x)%a)
def align(x,a=4):return (x+a-1)&~(a-1)


def project_data()->dict:
    if not PROJECT.is_file():fail(f'Project missing: {PROJECT}')
    p=loadj(PROJECT)
    if p.get('schema')!='EDF6_GENERIC_BLANK_PROJECT_V3':fail('Unsupported V3 project schema')
    if p.get('map_family')!=ORACLE_FAMILY:fail(f'Historical V3 oracle profile targets {ORACLE_FAMILY}')
    assets=p.get('assets');instances=p.get('instances')
    if not isinstance(assets,list) or not assets:fail('Project assets[] must be non-empty')
    if not isinstance(instances,list) or not instances:fail('Project instances[] must be non-empty')
    if len(assets)>128 or len(instances)>4096:fail('V3 safety cap exceeded (assets<=128, instances<=4096)')
    ids=set();stems=set()
    for a in assets:
        aid=str(a.get('id',''));stem=str(a.get('stem',''))
        if not aid or aid in ids:fail(f'duplicate/empty asset id {aid!r}')
        ids.add(aid)
        if not re.fullmatch(r'[a-z0-9_]{16}',stem):fail(f'asset {aid}: V3 stem must be exactly 16 lowercase ASCII [a-z0-9_]: {stem!r}')
        if stem in stems:fail(f'duplicate asset stem {stem}')
        stems.add(stem)
        src=PACK/str(a.get('obj',''))
        if not src.is_file():fail(f'asset {aid}: OBJ missing {src}')
        sc=a.get('scale',[1,1,1]);
        if not isinstance(sc,list) or len(sc)!=3 or not all(math.isfinite(float(x)) and float(x)>0 for x in sc):fail(f'asset {aid}: scale must be finite positive vec3')
    instids=set()
    for ins in instances:
        iid=str(ins.get('id','')); aid=str(ins.get('asset',''))
        if not iid or iid in instids:fail(f'duplicate/empty instance id {iid!r}')
        instids.add(iid)
        if aid not in ids:fail(f'instance {iid}: unknown asset {aid!r}')
        pos=ins.get('position');rot=ins.get('rotation_deg',[0,0,0])
        if not isinstance(pos,list) or len(pos)!=3 or not isinstance(rot,list) or len(rot)!=3:fail(f'instance {iid}: position/rotation must be vec3')
        if not all(math.isfinite(float(x)) for x in pos+rot):fail(f'instance {iid}: non-finite transform')
    return p


def _profile_base_mapb_shape(base:bytes):
    if base[:4]!=b'MAPB':raise ValueError('profile mapb not MAPB')
    t1o,t1c,t2o,t2c=struct.unpack_from('<4I',base,0x18)
    if (t1o,t1c,t2o,t2c)!=(144,3,324,3):raise ValueError(f'V3 Conservative profile expects canonical 3/3 MAPB, got {(t1o,t1c,t2o,t2c)}')
    t1s=(t2o-t1o)//t1c
    if t1s!=60:raise ValueError('profile T1 stride !=60')
    return t1o,t1c,t2o,t2c,t1s,72


def build_mapb_generic(base:bytes,p:dict,*,field_sgos:dict[str,bytes]|None=None)->bytes:
    t1o,t1c,t2o,t2c,t1s,t2s=_profile_base_mapb_shape(base)
    old_table_end=t2o+t2c*t2s
    old_sgo_starts=[reltarget_field(base,t1o+i*t1s+4) for i in range(t1c)]
    old_live=min(old_sgo_starts);old_pool=u32(base,8)
    if old_sgo_starts[1]-old_sgo_starts[0]!=old_sgo_starts[2]-old_sgo_starts[1]:raise ValueError('profile live T1 SGO stride mismatch')
    sgo_len=old_sgo_starts[1]-old_sgo_starts[0]
    if old_live+3*sgo_len!=old_pool:raise ValueError('profile live SGOs not contiguous to pool')
    global_region=base[old_table_end:old_live]
    assets=p['assets'];instances=p['instances'];M=len(assets);N=len(instances)
    stems=[a['stem'] for a in assets];aidx={a['id']:i for i,a in enumerate(assets)}
    # P1-03: use the same conservative MAPB T1/T2 writer for normal MDX and
    # source-owned Field/FMEP assets. The default all-MDX path stays byte-exact.
    # Field profile bytes come from the retained FMEP semantic SGO compiler;
    # this writer only places them and patches their T1 reference/type.
    field_sgos={} if field_sgos is None else dict(field_sgos)
    if len(field_sgos)>1:
        raise ValueError('MAPB mixed Field V0 supports at most one Field asset pending native runtime qualification')
    unknown=set(field_sgos)-set(aidx)
    if unknown:raise ValueError(f'MAPB Field profile references unknown assets: {sorted(unknown)}')
    for aid,raw in field_sgos.items():
        if not isinstance(raw,bytes) or not raw.startswith(b'SGO\0'):
            raise ValueError(f'MAPB Field profile for {aid!r} must be SGO bytes')
    new_t2o=t1o+M*t1s;new_table_end=new_t2o+N*t2s
    new_global=align_mod(new_table_end,old_table_end%16,16);delta_global=new_global-old_table_end;new_live=old_live+delta_global
    # One known-good authored static-map T1 SGO profile; identity is the sole per-asset payload difference.
    tmpl_sgo=bytearray(base[old_live:old_live+sgo_len]);old_model=relstr_field(base,t1o+12)
    if not old_model.endswith('.mdx'):raise ValueError('profile T1 model identity malformed')
    old_stem=old_model[:-4]
    pat=(old_stem+'.mdx').encode('utf-16le');hits=[];q=0
    while True:
        j=tmpl_sgo.find(pat,q)
        if j<0:break
        hits.append(j);q=j+2
    if len(hits)!=1:raise ValueError(f'profile T1 SGO expected one identity occurrence, got {hits}')
    sgos=[];asset_names=[];sgo_offsets=[];sgo_cursor=new_live
    for a in assets:
        stem=a['stem'];aid=a['id']
        if aid in field_sgos:
            payload=field_sgos[aid];name=stem+'.fmep'
        else:
            if len(stem)!=len(old_stem):raise ValueError('V3 fixed-width SGO identity invariant violated')
            z=bytearray(tmpl_sgo);z[hits[0]:hits[0]+len(pat)]=(stem+'.mdx').encode('utf-16le')
            payload=bytes(z);name=stem+'.mdx'
        sgo_offsets.append(sgo_cursor);sgo_cursor+=len(payload);sgos.append(payload);asset_names.append(name)
    new_pool=sgo_cursor
    pool_names=['elec_wire_default.elec','ig_grassdens2small']+asset_names
    pool=bytearray();pool_pos={}
    for name in pool_names:
        pool_pos[name]=new_pool+len(pool);pool+=(name+'\0').encode('utf-16le')
    hdr=bytearray(base[:t1o]);struct.pack_into('<I',hdr,8,new_pool);struct.pack_into('<I',hdr,0x0c,len(pool)//2);struct.pack_into('<4I',hdr,0x18,t1o,M,new_t2o,N)
    for f in (0x70,0x78,0x7c,0x88):put_rel_field(hdr,f,reltarget_field(base,f)+delta_global)
    t1=bytearray();row0=bytearray(base[t1o:t1o+t1s])
    for i,a in enumerate(assets):
        row=bytearray(row0);gb=t1o+i*t1s
        struct.pack_into('<i',row,4,sgo_offsets[i]-(gb+4));struct.pack_into('<i',row,12,pool_pos[asset_names[i]]-(gb+12))
        if a['id'] in field_sgos:
            struct.pack_into('<I',row,0,3);struct.pack_into('<f',row,0x1c,0.0)
        t1+=row
    t2=bytearray();t2tmpl=bytearray(base[t2o:t2o+t2s])
    for ins in instances:
        row=bytearray(t2tmpl);gb=new_t2o+len(t2);ai=aidx[ins['asset']]
        struct.pack_into('<i',row,0,(t1o+ai*t1s)-gb)
        struct.pack_into('<6f',row,4,*[float(x) for x in ins['position']],*[float(x) for x in ins.get('rotation_deg',[0,0,0])])
        t2+=row
    out=bytearray(hdr+t1+t2+b'\0'*(new_global-new_table_end)+global_region+b''.join(sgos)+pool)
    # Only two global scaffold rel32 keys target the final pool in the conservative profile.
    old_targets={};cur=old_pool
    for _ in range(2):
        name=ws16(base,cur);old_targets[cur]=name;cur+=len((name+'\0').encode('utf-16le'))
    hit_fields=[]
    for off in range(old_table_end,old_live,4):
        t=off+i32(base,off)
        if t in old_targets:
            nf=off+delta_global;put_rel_field(out,nf,pool_pos[old_targets[t]]);hit_fields.append((off,old_targets[t]))
    if sorted(n for _,n in hit_fields)!=sorted(old_targets.values()):raise ValueError(f'global MAPB pool-key closure mismatch: {hit_fields}')
    if len(out)!=new_pool+len(pool):raise ValueError('MAPB output size mismatch')
    return bytes(out)


def _append_t50_zero(out:bytearray,N:int)->tuple[int,int]:
    while len(out)%4:out.append(0)
    base=len(out);out+=b'\0'*(N*12);substart=len(out);strpos=[]
    for i in range(N):strpos.append(len(out));out+=(str(i)+'\0').encode('utf-16le')
    while len(out)%4:out.append(0)
    for i in range(N):
        ro=base+i*12;struct.pack_into('<iiI',out,ro,strpos[i]-ro,substart-ro,0)
    return base,N


def build_mapo_generic(base:bytes,p:dict,*,neutral_asset_ids:set[str]|None=None)->bytes:
    if base[:4]!=b'MAPO':raise ValueError('profile mapo not MAPO')
    objo,objc=struct.unpack_from('<II',base,8);sloto,slotc=struct.unpack_from('<II',base,0x20);refo,refc=struct.unpack_from('<II',base,0x28);stro,strc=struct.unpack_from('<II',base,0x48);p50,c50,p58,c58=struct.unpack_from('<IIII',base,0x50)
    if (slotc,refc,objc,c50,c58)!=(3,3,3,3,0):raise ValueError(f'canonical MAPO profile mismatch {(slotc,refc,objc,c50,c58)}')
    slotstride=(refo-sloto)//slotc
    if slotstride!=60:raise ValueError('MAPO slot stride !=60')
    objstride=28;gap=base[objo+objc*objstride:stro]
    assets=p['assets'];instances=p['instances'];M=len(assets);N=len(instances);stems=[a['stem'] for a in assets];aidx={a['id']:i for i,a in enumerate(assets)}
    neutral_asset_ids=set() if neutral_asset_ids is None else set(neutral_asset_ids)
    if len(neutral_asset_ids)>1:
        raise ValueError('MAPO mixed Field V0 supports at most one neutral Field asset pending native runtime qualification')
    unknown=neutral_asset_ids-set(aidx)
    if unknown:raise ValueError(f'MAPO neutral descriptor references unknown assets: {sorted(unknown)}')
    new_refo=sloto+M*60;new_objo=new_refo+M*4;new_stro=new_objo+N*28+len(gap)
    slot_t=bytearray(base[sloto:sloto+60]);slots=bytearray()
    for _ in stems:
        row=bytearray(slot_t)
        for f in (4,0x14,0x18,0x20):struct.pack_into('<i',row,f,0)
        slots+=row
    refs=bytearray()
    for i in range(M):
        rb=new_refo+i*4;refs+=struct.pack('<i',(sloto+i*60)-rb)
    obj_t=bytearray(base[objo:objo+objstride]);objects=bytearray()
    for ins in instances:
        ai=aidx[ins['asset']];row=bytearray(obj_t);gb=new_objo+len(objects)
        if ins['asset'] in neutral_asset_ids:
            # Retained FMEP neutral direct-object descriptor; the normal
            # per-asset slot/ref tables remain generated by this same writer.
            struct.pack_into('<7I',row,0,28,0,0,0,0,0,0)
        else:
            struct.pack_into('<i',row,4,(new_refo+ai*4)-gb);struct.pack_into('<I',row,8,1)
        objects+=row
    strings=bytearray();pos=[]
    for stem in stems:
        d={}
        for key,name in [('hkt',stem+'.hkt'),('mdb',stem+'.mdb'),('hk_mdb',stem+'_hk.mdb')]:d[key]=new_stro+len(strings);strings+=(name+'\0').encode('utf-16le')
        pos.append(d)
    for i,d in enumerate(pos):
        gb=sloto+i*60
        struct.pack_into('<i',slots,i*60+4,d['hkt']-gb);struct.pack_into('<i',slots,i*60+0x14,d['hk_mdb']-gb);struct.pack_into('<i',slots,i*60+0x18,0);struct.pack_into('<i',slots,i*60+0x20,d['mdb']-gb);struct.pack_into('<i',slots,i*60+0x0c,0x60-gb)
    out=bytearray(base[:sloto]+slots+refs+objects+gap+strings)
    if len(out)!=new_stro+len(strings):raise ValueError('MAPO pool placement mismatch')
    while len(out)%4:out.append(0)
    new_p58=len(out);new_p50,_=_append_t50_zero(out,N)
    if new_p50!=new_p58:raise ValueError('direct-body project expects p58=count0 and p50 same start')
    struct.pack_into('<II',out,8,new_objo,N);struct.pack_into('<II',out,0x20,sloto,M);struct.pack_into('<II',out,0x28,new_refo,M);struct.pack_into('<II',out,0x48,new_stro,len(strings)//2);struct.pack_into('<IIII',out,0x50,new_p50,N,new_p58,0)
    return bytes(out)


def selftest_emitters(profile:dict):
    prof=profile['profile'];mb=(prof/'Map'/'mapb.bin').read_bytes();mo=(prof/'Map'/'mapo.bin').read_bytes();t1o,t1c,t2o,t2c,t1s,t2s=_profile_base_mapb_shape(mb)
    stems=[relstr_field(mb,t1o+i*t1s+12)[:-4] for i in range(3)];assets=[{'id':f'a{i}','stem':s} for i,s in enumerate(stems)];instances=[]
    names=[a['id'] for a in assets]
    for i in range(3):
        ro=t2o+i*t2s;parent=ro+i32(mb,ro);ai=(parent-t1o)//t1s;vals=list(struct.unpack_from('<6f',mb,ro+4));instances.append({'id':f'i{i}','asset':names[ai],'position':vals[:3],'rotation_deg':vals[3:]})
    p={'assets':assets,'instances':instances}
    rb=build_mapb_generic(mb,p);ro=build_mapo_generic(mo,p)
    if rb!=mb:raise ValueError('generic MAPB emitter fails byte-exact 3/3 conservative fixed-point')
    if ro!=mo:raise ValueError('generic MAPO emitter fails byte-exact 3/3 conservative fixed-point')
    return {'mapb_fixed_point':True,'mapo_fixed_point':True,'base_mapb_sha256':sha_bytes(mb),'base_mapo_sha256':sha_bytes(mo)}


def replace_mad_assets(base_mad:Path,compiled:list[dict],out:Path)->dict:
    payload=load_mad_payload(base_mad);parts=split_payload(payload);r=TagReader(payload)
    if r.sdkVersion!='20200100':raise ValueError(f'base MAD SDK {r.sdkVersion}')
    systems=[i for i,it in enumerate(r.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1]
    if len(systems)!=1:raise ValueError(f'expected one PhysicsSystemData, got {systems}')
    sy=systems[0];so=r.items[sy].offset;body_old=struct.unpack_from('<I',parts['data_content'],so+8)[0];bi=r.items[body_old];bsz=typ_size(bi.typ)
    if bi.count!=3 or bsz!=160:raise ValueError(f'V3 profile MAD body array not canonical 3x160: {bi.count}x{bsz}')
    oldrows=[parts['data_content'][bi.offset+i*160:bi.offset+(i+1)*160] for i in range(3)]
    old_body_names=[]
    for row in oldrows:
        ni=struct.unpack_from('<I',row,20)[0];name=core._item_str(r,payload,ni)
        if not name.endswith('.polymsh'):raise ValueError('unexpected frozen body name '+name)
        old_body_names.append(name[:-8])
    if len(set(old_body_names))!=3:raise ValueError('frozen body identities are not unique')
    old_by_stem={stem:row for stem,row in zip(old_body_names,oldrows)}
    # Preserve each already-runtime-positive body row for assets whose identity already exists in
    # the frozen profile. New asset identities clone row0 as the known-good authored-static ABI
    # profile, changing only shape/name references.
    schema=json.loads(SCHEMA.read_text(encoding='utf-8'));s,_=serializer_from_schema(schema);local=[]
    for ordinal,x in enumerate(compiled):
        stem=x['stem']
        if x.get('leaf_irs'):
            body_name=x.get('body_name') or (stem+'.'+stem)
            leaf_irs=x['leaf_irs']
            def _leaf_factory(items=leaf_irs):
                for lir in items:
                    verts,tris=core.ir_collision(lir)
                    yield SourceMesh(tuple(verts),tuple(tris),(0xFFFF,)*len(tris),0.0,'FMB_LEAF_IR')
            mb=serialize_mesh_compound_streaming(s,_leaf_factory,len(leaf_irs),body_name=body_name,body_ordinal=ordinal,preserve_material_tags=False)
            name_local=s.str_item(body_name)
            total_tris=sum(len(lir['faces']) for lir in leaf_irs)
            local.append({'stem':stem,'body_name':body_name,'shape_local':mb.compound_item,'name_local':name_local,'triangles':total_tris,'volume':float(mb.parent_f100.volume)})
        else:
            body_name=x.get('body_name') or (stem+'.polymsh')
            ir=x['ir'];verts,tris=core.ir_collision(ir);mesh=SourceMesh(tuple(verts),tuple(tris),(0xFFFF,)*len(tris),0.0,'GENERIC_BLANK_V3_OBJ_IR')
            mb=serialize_source_mesh(s,mesh,identity=body_identity(body_name,ordinal),preserve_material_tags=False);name_local=s.str_item(body_name);local.append({'stem':stem,'body_name':body_name,'shape_local':mb.shape_item,'name_local':name_local,'triangles':len(tris),'volume':float(mb.f100.volume)})
    olditems=[struct.unpack_from('<3I',parts['item_table'],i*12) for i in range(len(r.items))];first=len(olditems);mapping={i:first+i-1 for i in range(1,len(s.items))};gdata=bytearray(s.data)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li];tid=flag&0xffffff
        if tid>=len(r.types):raise ValueError(f'generated type id {tid} beyond profile TYPE table')
        typ=r.types[tid];es=typ_size(typ)
        if not es:raise ValueError(f'zero generated type size {li} {typ.name}')
        for n in range(cnt):core._translate_refs(gdata,typ,off+n*es,mapping)
    data=bytearray(parts['data_content'])
    while len(data)%16:data.append(0)
    gb=len(data);data+=gdata;newitems=list(olditems)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li];newitems.append((flag,gb+off,cnt))
    bodies=bytearray()
    for x in local:
        existed=x['stem'] in old_by_stem;row=bytearray(old_by_stem[x['stem']] if existed else oldrows[0])
        struct.pack_into('<I',row,0,mapping[x['shape_local']])
        if not existed:struct.pack_into('<I',row,20,mapping[x['name_local']])
        bodies+=row
    while len(data)%16:data.append(0)
    bo=len(data);data+=bodies;body_new=len(newitems);newitems.append((olditems[body_old][0],bo,len(local)));struct.pack_into('<I',data,so+8,body_new)
    tmp=out.with_name(out.name+'.precompact.tmp');tmp.write_bytes(build_marc(build_payload2(bytes(data),parts['type_scope'],newitems)));comp=core._compact_mad(tmp,out);tmp.unlink(missing_ok=True)
    op=load_mad_payload(out);rr=TagReader(op);sys2=[i for i,it in enumerate(rr.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1]
    if len(sys2)!=1:raise ValueError('candidate system count mismatch')
    sa=rr.dataStart+rr.items[sys2[0]].offset;ba=struct.unpack_from('<I',op,sa+8)[0]
    if rr.items[ba].count!=len(local) or typ_size(rr.items[ba].typ)!=160:raise ValueError('candidate body array cardinality mismatch')
    raw=out.read_bytes()
    for x in local:
        bname=x['body_name'].encode('ascii')
        if raw.count(bname)!=2:raise ValueError(f'MAD identity occurrence mismatch {x["body_name"]}')
    return {'generated_shapes':local,'compaction':comp,'body_count':len(local),'sha256':sha(out),'bytes':out.stat().st_size}


def _parse_t50_zero(mo:bytes,N:int)->bool:
    p50,c50,p58,c58=struct.unpack_from('<IIII',mo,0x50)
    if (c50,c58)!=(N,0) or p50!=p58:return False
    for i in range(N):
        ro=p50+i*12;sr,sub,n=struct.unpack_from('<iiI',mo,ro)
        if n!=0:return False
        try:name=ws16(mo,ro+sr)
        except:return False
        if name!=str(i):return False
        if ro+sub < p50+N*12:return False
    return True


def compile_candidate(profile:dict,outdir:Path)->dict:
    if outdir.exists():shutil.rmtree(outdir)
    outdir.mkdir(parents=True);assetout=outdir/'CompiledAssets';assetout.mkdir()
    p=project_data();base=core.baseline_bytes(profile);fixed=selftest_emitters(profile);prof=profile['profile']
    rp=parse_ssa_bytes(base[f'{FAMILY}.RAB']);types=rp['types'];models=[e for e in rp['entries'] if types[e['tidx']].casefold()=='model'];textures=[e for e in rp['entries'] if types[e['tidx']].casefold()!='model']
    if len(models)!=3 or {e['name'].casefold() for e in textures}!={x.casefold() for x in TEXTURES}|{(x[:-4]+'.lod.dds').casefold() for x in TEXTURES}:raise ValueError('frozen P7 RAB profile unexpected')
    scaffold_entry=models[0];raw=decompress(scaffold_entry['blob']) if scaffold_entry['blob'][:4]==b'CMPL' else scaffold_entry['blob'];scaffold=assetout/'_material_scaffold.mdb';scaffold.write_bytes(raw);sm=MDBModel(raw)
    if [x['filename'].casefold() for x in sm.textures]!=[x.casefold() for x in TEXTURES]:raise ValueError('profile material scaffold texture table mismatch')
    compiled=[];reports=[]
    for a in p['assets']:
        src=PACK/a['obj'];ir,rep,resources=compile_obj(src,a['stem'],scaffold,assetout,uv_cfg=a.get('uv',{'mode':'world_box','meters_per_tile':6.0}),material_cfg=None,resolve_path=lambda x:PACK/x,scale=a.get('scale',[1,1,1]))
        if resources:raise ValueError(f'V3 uses frozen project texture family; unexpected new resources for {a["id"]}')
        compiled.append({'id':a['id'],'stem':a['stem'],'ir':ir,'rep':rep});reports.append(rep)
    # Preserve the exact runtime-positive P7 resource block ordering. Replace its one contiguous
    # 3-entry MODEL block with an M-entry MODEL block; every non-MODEL entry keeps its relative order
    # and metadata. This avoids assuming whether a particular user's frozen P7 has MODEL before or
    # after the TEXTURE/HD-TEXTURE blocks.
    model_ix=[i for i,e in enumerate(rp['entries']) if types[e['tidx']].casefold()=='model']
    if model_ix!=list(range(model_ix[0],model_ix[0]+len(model_ix))):raise ValueError('frozen P7 MODEL resources are not one contiguous block')
    entries=[]
    for i,e in enumerate(rp['entries']):
        if i==model_ix[0]:
            for x in compiled:
                ne=dict(scaffold_entry);ne['name']=x['stem']+'.mdb';ne['blob']=(assetout/(x['stem']+'.mdb.cmpl')).read_bytes();entries.append(ne)
        if i not in model_ix:entries.append(dict(e))
    rab=build_ssa(entries,rp['ver'],rp['types'],preserve_order=True);(outdir/f'{FAMILY}.RAB').write_bytes(rab)
    mb=build_mapb_generic((prof/'Map'/'mapb.bin').read_bytes(),p);mo=build_mapo_generic((prof/'Map'/'mapo.bin').read_bytes(),p);mac=core.build_mac_conservative(mb,mo);(outdir/f'{FAMILY}.MAC').write_bytes(mac)
    madrep=replace_mad_assets(prof/'Collision'/'floatingislands01.mad',compiled,outdir/f'{FAMILY}.MAD')
    shutil.copy2(prof/'Weather'/'fine.mae',outdir/f'{FAMILY}_FINE.MAE');shutil.copy2(prof/'Weather'/'fine.rab',outdir/f'{FAMILY}_FINE.RAB')
    audits=core.run_mad_audits(outdir/f'{FAMILY}.MAD',outdir);graph=validate_candidate(outdir,p,base)
    if graph['status']!='PASS':raise ValueError('V3 graph closure FAIL: '+json.dumps(graph['dangling'],indent=2))
    files={q.name:{'sha256':sha(q),'bytes':q.stat().st_size} for q in sorted(outdir.glob(f'{FAMILY}*')) if q.is_file()}
    rep={'schema':'EDF6_GENERIC_BLANK_BACKEND_V3_BUILD_REPORT','project':p,'fixed_point':fixed,'compiled_assets':reports,'mad':madrep,'mad_audits':audits,'graph':graph,'files':files,'profile_lock_sha256':sha(profile['profile']/'PROFILE_LOCK.json')};writej(outdir/'BUILD_REPORT.json',rep);scaffold.unlink(missing_ok=True);return rep


def validate_candidate(outdir:Path,p:dict,base:dict)->dict:
    edges=[];bad=[];assets=p['assets'];instances=p['instances'];M=len(assets);N=len(instances);stems=[a['stem'] for a in assets];aidx={a['id']:i for i,a in enumerate(assets)}
    mac=(outdir/f'{FAMILY}.MAC').read_bytes();blocks,_=core.parse_marc(mac);ok=set(blocks)=={'grass.merge.sgo','map.mapb','map.mapo'} and blocks.get('grass.merge.sgo')==core.GRASS_BYTES;e={'from':'MAC','rel':'conservative-block-profile','status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    mb=blocks['map.mapb'];mo=blocks['map.mapo'];t1o,t1c,t2o,t2c=struct.unpack_from('<4I',mb,0x18);t1s=(t2o-t1o)//t1c if t1c else 0
    counts={'t1_assets':t1c,'t2_instances':t2c,'mapo_slots':u32(mo,0x24),'mapo_refs':u32(mo,0x2c),'mapo_objects':u32(mo,0x0c),'t50':u32(mo,0x54),'t58':u32(mo,0x5c)};want={'t1_assets':M,'t2_instances':N,'mapo_slots':M,'mapo_refs':M,'mapo_objects':N,'t50':N,'t58':0};ok=counts==want;e={'from':'scene','rel':'M-assets/N-instances-cardinality','actual':counts,'expected':want,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    t1names=[relstr_field(mb,t1o+i*t1s+12) for i in range(t1c)];wantnames=[s+'.mdx' for s in stems];ok=t1names==wantnames;e={'from':'MAPB.T1','rel':'asset-order','actual':t1names,'expected':wantnames,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    for i,ins in enumerate(instances):
        ro=t2o+i*72;parent=ro+i32(mb,ro);ai=(parent-t1o)//t1s if t1s and t1o<=parent<t1o+t1c*t1s else -1;vals=list(struct.unpack_from('<6f',mb,ro+4));wantv=[float(x) for x in ins['position']+ins.get('rotation_deg',[0,0,0])];ok=ai==aidx[ins['asset']] and all(abs(a-b)<1e-4 for a,b in zip(vals,wantv));e={'from':f'instance:{ins["id"]}','rel':'T2-parent+transform','asset_index':ai,'actual':vals,'expected':wantv,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    sloto,slotc=struct.unpack_from('<II',mo,0x20);refo,refc=struct.unpack_from('<II',mo,0x28);objo,objc=struct.unpack_from('<II',mo,8);stride=(refo-sloto)//slotc if slotc else 0
    for i,s in enumerate(stems):
        bo=sloto+i*stride;slot={'hkt':relstr_base(mo,bo,4),'hk_mdb':relstr_base(mo,bo,0x14),'hk_hkt':relstr_base(mo,bo,0x18),'mdb':relstr_base(mo,bo,0x20)};wantslot={'hkt':s+'.hkt','hk_mdb':s+'_hk.mdb','hk_hkt':'','mdb':s+'.mdb'};ok=slot==wantslot;e={'from':s+'.mdx','rel':'MAPO.slot','actual':slot,'expected':wantslot,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
        rrbase=refo+i*4;rt=rrbase+i32(mo,rrbase);ok=rt==bo;e={'from':f'MAPO.ref[{i}]','rel':'slot','status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    for i,ins in enumerate(instances):
        ob=objo+i*28;rt=ob+i32(mo,ob+4);wantref=refo+aidx[ins['asset']]*4;ok=rt==wantref and u32(mo,ob+8)==1;e={'from':f'MAPO.object[{i}]','rel':'asset-ref','actual':rt,'expected':wantref,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    ok=_parse_t50_zero(mo,N);e={'from':'MAPO.+0x50','rel':'direct-body-zero-piece-T50','status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    rp=parse_ssa_bytes((outdir/f'{FAMILY}.RAB').read_bytes());actual=[e['name'] for e in rp['entries']]
    brp=parse_ssa_bytes(base[f'{FAMILY}.RAB']);btypes=brp['types'];mix=[i for i,e in enumerate(brp['entries']) if btypes[e['tidx']].casefold()=='model']
    expected=[]
    for i,e0 in enumerate(brp['entries']):
        if i==mix[0]:expected.extend([s+'.mdb' for s in stems])
        if i not in mix:expected.append(e0['name'])
    ok=actual==expected;e={'from':'RAB','rel':'M-models+frozen-resource-order','actual':actual,'expected':expected,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    by={e['name'].casefold():e for e in rp['entries']}
    for s in stems:
        me=by.get((s+'.mdb').casefold());ok=bool(me);e={'from':s,'rel':'RAB.MODEL','status':'resolved' if ok else 'dangling'};edges.append(e);bad+=[] if ok else [e]
        if me:
            raw=decompress(me['blob']) if me['blob'][:4]==b'CMPL' else me['blob'];m=MDBModel(raw);got=[t['filename'].casefold() for t in m.textures];ok=got==[x.casefold() for x in TEXTURES];e={'from':s+'.mdb','rel':'project-texture-family','actual':got,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    mad=(outdir/f'{FAMILY}.MAD').read_bytes()
    try:
        payload=load_mad_payload(outdir/f'{FAMILY}.MAD');r=TagReader(payload);sysi=[i for i,it in enumerate(r.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1][0];sa=r.dataStart+r.items[sysi].offset;ba=struct.unpack_from('<I',payload,sa+8)[0];bodycount=r.items[ba].count
    except Exception:bodycount=-1
    ok=bodycount==M;e={'from':'MAD','rel':'unique-asset-body-count','actual':bodycount,'expected':M,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    for s in stems:
        n=mad.count((s+'.polymsh').encode('ascii'));ok=n==2;e={'from':s+'.hkt','rel':'MAD.body','occurrences':n,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    for n in [f'{FAMILY}_FINE.MAE',f'{FAMILY}_FINE.RAB']:
        ok=(outdir/n).read_bytes()==base[n];e={'from':'weather','rel':'byte-exact-passthrough','to':n,'status':'resolved' if ok else 'mismatch'};edges.append(e);bad+=[] if ok else [e]
    return {'status':'PASS' if not bad else 'FAIL','assets':M,'instances':N,'edges':edges,'dangling':bad}


def build_twice(profile:dict,target:Path)->dict:
    a=target/'A';b=target/'B';ra=compile_candidate(profile,a);rb=compile_candidate(profile,b)
    if ra['files']!=rb['files']:raise ValueError('V3 deterministic double-build mismatch')
    return {'A':ra,'B':rb,'files':ra['files']}


def find_active_v2()->tuple[Path,dict]|None:
    cands=[GAME/'_EDF6_MAP_AUTHOR_GENERIC_BLANK_BACKEND_V2']
    if GAME.is_dir():cands+=sorted(GAME.glob('_EDF6_MAP_AUTHOR_GENERIC_BLANK_BACKEND_V2*'))
    seen=set()
    for root in cands:
        try:k=str(root.resolve()).lower()
        except:k=str(root).lower()
        if k in seen:continue
        seen.add(k);m=root/'State'/'ACTIVE_GENERIC_V2.json'
        if m.is_file():
            q=loadj(m)
            if q.get('artifact')=='GENERIC_BLANK_BACKEND_V2_3SLOT':return root,q
    return None


def active_base_snapshot(profile:dict,base:dict)->dict:
    v2=find_active_v2();names=[f'{FAMILY}.MAC',f'{FAMILY}.MAD',f'{FAMILY}.RAB']
    if v2:
        root,q=v2
        for n in names:
            r=q['candidate_files'][n];p=MAPDIR/n
            if not p.is_file() or sha(p)!=r['sha256'] or p.stat().st_size!=r['bytes']:fail(f'Active V2 drift: {n}')
        for n in [f'{FAMILY}_FINE.MAE',f'{FAMILY}_FINE.RAB']:
            r=q['base_files'][n];p=MAPDIR/n
            if not p.is_file() or sha(p)!=r['sha256'] or p.stat().st_size!=r['bytes']:fail(f'Active V2 weather drift: {n}')
        return {'provenance':'ACTIVE_GENERIC_V2','v2_root':str(root),'files':{n:{'sha256':sha(MAPDIR/n),'bytes':(MAPDIR/n).stat().st_size} for n in names}}
    # Fallback allows a clean P7 base if V2 was restored; this does not weaken build provenance.
    exp=profile['lock']['expected_outputs']
    for n in names:
        p=MAPDIR/n;r=exp[n]
        if not p.is_file() or sha(p)!=r['sha256'] or p.stat().st_size!=int(r['bytes']):fail('Neither exact active V2 nor exact runtime-positive frozen P7 base is present: '+n)
    return {'provenance':'FROZEN_P7_BASE','files':{n:{'sha256':sha(MAPDIR/n),'bytes':(MAPDIR/n).stat().st_size} for n in names}}


def precheck():
    if ACTIVE.exists():fail('Generic V3 already active; restore first.')
    profile=core.load_profile();base=core.baseline_bytes(profile);snap=active_base_snapshot(profile,base);p=project_data()
    if PREP.exists():shutil.rmtree(PREP)
    PREP.mkdir(parents=True);tmp=STATE/'DoubleBuild'
    if tmp.exists():shutil.rmtree(tmp)
    rr=build_twice(profile,tmp);shutil.copytree(tmp/'A',PREP,dirs_exist_ok=True);shutil.rmtree(tmp)
    q={'artifact':'GENERIC_BLANK_BACKEND_V3_ARBITRARY_M_N','profile_lock_sha256':sha(profile['profile']/'PROFILE_LOCK.json'),'project_sha256':sha(PROJECT),'base_snapshot':snap,'candidate_files':rr['files'],'assets':len(p['assets']),'instances':len(p['instances']),'status':'PRECHECK_PASS'};writej(PREPJSON,q)
    print(f'PRECHECK PASS: Generic V3 built deterministically with M={q["assets"]} unique assets and N={q["instances"]} instances.')
    print('MAPB/MAPO conservative fixed-point PASS; full graph closure PASS; MAD wire/FPI/broadphase PASS.')
    print('No game file changed.')


def install():
    if ACTIVE.exists():fail('Generic V3 already active.')
    if not PREPJSON.is_file():fail('Run PRECHECK_GENERIC_V3.cmd first.')
    q=loadj(PREPJSON);profile=core.load_profile();base=core.baseline_bytes(profile);snap=active_base_snapshot(profile,base)
    if sha(profile['profile']/'PROFILE_LOCK.json')!=q['profile_lock_sha256']:fail('Frozen V1 profile changed after PRECHECK')
    if sha(PROJECT)!=q['project_sha256']:fail('V3 project changed after PRECHECK')
    if snap['files']!=q['base_snapshot']['files']:fail('Active base changed after PRECHECK')
    for n,r in q['candidate_files'].items():
        p=PREP/n
        if not p.is_file() or sha(p)!=r['sha256'] or p.stat().st_size!=r['bytes']:fail('Prepared candidate drift: '+n)
    if BACK.exists():fail('Stale V3 backup exists')
    BACK.mkdir(parents=True);changed=[f'{FAMILY}.MAC',f'{FAMILY}.MAD',f'{FAMILY}.RAB']
    for n in changed:shutil.copy2(MAPDIR/n,BACK/n)
    try:
        for n in changed:shutil.copy2(PREP/n,MAPDIR/n)
        for n in changed:
            if sha(MAPDIR/n)!=q['candidate_files'][n]['sha256']:raise RuntimeError('publish mismatch '+n)
        writej(ACTIVE,{'artifact':'GENERIC_BLANK_BACKEND_V3_ARBITRARY_M_N','candidate_files':q['candidate_files'],'base_snapshot':q['base_snapshot'],'changed':changed,'profile_lock_sha256':q['profile_lock_sha256'],'project_sha256':q['project_sha256'],'assets':q['assets'],'instances':q['instances']})
    except Exception:
        for n in changed:
            if (BACK/n).is_file():shutil.copy2(BACK/n,MAPDIR/n)
        raise
    print(f'INSTALL PASS: Generic V3 active (M={q["assets"]} assets, N={q["instances"]} instances).')


def status():
    if ACTIVE.is_file():
        q=loadj(ACTIVE)
        for n in q['changed']:
            if not (MAPDIR/n).is_file() or sha(MAPDIR/n)!=q['candidate_files'][n]['sha256']:fail('Active V3 drift: '+n)
        print(f'ACTIVE PASS: Generic V3 hashes verified; M={q["assets"]}, N={q["instances"]}.');return
    profile=core.load_profile();base=core.baseline_bytes(profile);snap=active_base_snapshot(profile,base);print('NOT ACTIVE: valid base detected:',snap['provenance'])


def restore():
    if not ACTIVE.is_file() or not BACK.is_dir():fail('V3 active marker/backup missing')
    q=loadj(ACTIVE)
    for n in q['changed']:
        if not (MAPDIR/n).is_file() or sha(MAPDIR/n)!=q['candidate_files'][n]['sha256']:fail('Active V3 drift; refusing restore: '+n)
        br=q['base_snapshot']['files'][n]
        if not (BACK/n).is_file() or sha(BACK/n)!=br['sha256'] or (BACK/n).stat().st_size!=br['bytes']:fail('V3 backup drift: '+n)
    for n in q['changed']:shutil.copy2(BACK/n,MAPDIR/n)
    for n in q['changed']:
        if sha(MAPDIR/n)!=q['base_snapshot']['files'][n]['sha256']:fail('Restore verification failed '+n)
    shutil.rmtree(STATE);print('RESTORE PASS: exact pre-V3 base restored ('+q['base_snapshot']['provenance']+').')


def build_offline():
    profile=core.load_profile();out=PACK/'Build';tmp=PACK/'_determinism_tmp'
    if out.exists():shutil.rmtree(out)
    if tmp.exists():shutil.rmtree(tmp)
    rr=build_twice(profile,tmp);shutil.copytree(tmp/'A',out);shutil.rmtree(tmp)
    print('BUILD PASS: Generic V3 built from frozen profile + project assets only.')
    print(f'Project cardinality: M={rr["A"]["graph"]["assets"]}, N={rr["A"]["graph"]["instances"]}')


def main():
    if len(sys.argv)!=2 or sys.argv[1] not in {'build','precheck','install','status','restore'}:fail('Usage: V3GenericBackend.py build|precheck|install|status|restore')
    {'build':build_offline,'precheck':precheck,'install':install,'status':status,'restore':restore}[sys.argv[1]]()
if __name__=='__main__':main()
