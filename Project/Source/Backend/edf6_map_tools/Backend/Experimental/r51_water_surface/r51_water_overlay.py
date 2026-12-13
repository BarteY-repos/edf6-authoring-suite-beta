from __future__ import annotations
from pathlib import Path
import copy, hashlib, json, math, os, shutil, struct, sys, tempfile

HERE=Path(__file__).resolve().parent
_installed_core = HERE.parents[2] if HERE.parent.name == 'Experimental' and HERE.parent.parent.name == 'Backend' else None
CORE=Path(os.environ.get('R51_MAPTOOLS_CORE') or (_installed_core if _installed_core is not None else '')).resolve()
if not (CORE/'Backend/Tools/editor_full_map_adapter.py').is_file():
    raise RuntimeError('R51_MAPTOOLS_CORE must point to a complete Map Tools source root')
CR=CORE/'Backend/Backends/full_map_v3/CompilerRuntime';TOOLS=CORE/'Backend/Backends/full_map_v3/Tools'
sys.path[:0]=[str(HERE),str(CR),str(TOOLS)]

from water_surface_r51 import load_planar_water_obj,build_water_mdb,planar_collision_geometry,make_proxy_project,resolve_water_parameters,WATER_SHADER,WATER_PARAMS,WATER_SAMPLERS
from marc_tool import parse_marc,build_marc,MarcBlock
from source_only_sgo import parse_sgo,insert_crash_type_zero,t1_records,crash_type_state
from rab_tool import parse_ssa_bytes,build_ssa
import cmpl_tool
cmpl_tool.NULL=0x1000;cmpl_tool.MAXC=18
from mdb_tool import MDBModel
from havok2020_serializer import load_mad_payload,build_payload2,build_marc as build_tag_marc
from tagreader2015 import TagReader
from map_author_compiler import serializer_from_schema,split_payload,typ_size
from source_mesh import SourceMesh
from mesh_compound_serializer import serialize_source_mesh
from shape_metadata import body_identity
import V2Core as v2core

SCHEMA=CORE/'Backend/Backends/full_map_v3/Schema/EDF6_HAVOK_2020_COLLISION_SCHEMA.json'
ADAPTER=CORE/'Backend/Tools/editor_full_map_adapter.py'


def sha_bytes(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def sha(p:Path)->str:return sha_bytes(Path(p).read_bytes())

def _i32(d,o):return struct.unpack_from('<i',d,o)[0]
def _u32(d,o):return struct.unpack_from('<I',d,o)[0]
def _ws16(d,o):
    e=o
    while e+1<len(d) and d[e:e+2]!=b'\0\0':e+=2
    if e+1>=len(d):raise ValueError('unterminated utf16')
    return d[o:e].decode('utf-16le')

def _validate_project(project:dict,project_dir:Path):
    waters=[]
    byid={a['id']:a for a in project.get('assets',[])}
    for a in project.get('assets',[]):
        spec=a.get('water_surface_r51')
        if spec is None:continue
        if a.get('kind')!='authored_static' or a.get('backend') not in (None,'auto','static_mdb_v1'):
            raise ValueError(f"{a.get('id')}: R51 water must use authored_static/static_mdb_v1")
        if (a.get('collision') or {}).get('mode')!='render_mesh':raise ValueError(f"{a['id']}: R51 water requires collision.mode=render_mesh")
        if (a.get('uv') or {}).get('mode')!='preserve_obj':raise ValueError(f"{a['id']}: R51 water requires uv.mode=preserve_obj")
        if spec.get('profile')!='static_water_v1':raise ValueError(f"{a['id']}: unsupported water profile")
        stem=a.get('edf_stem')
        if not isinstance(stem,str) or len(stem)!=16:raise ValueError(f"{a['id']}: bounded R51 requires explicit 16-char edf_stem")
        src=(project_dir/a['source']['path']).resolve();mesh=load_planar_water_obj(src)
        params=resolve_water_parameters(spec.get('parameters'))
        bubble=spec.get('bubble_texture','water-bubble.dds');normal=spec.get('normal_texture','water-n.dds')
        waters.append({'asset':a,'mesh':mesh,'stem':stem,'source':src,'bubble':bubble,'normal':normal,'params':dict(spec.get('parameters') or {})})
    if not waters:raise ValueError('project has no water_surface_r51 asset')
    if len(waters)!=1:raise ValueError('R51 bounded authoring currently supports exactly one distinct water asset; it may have multiple instances')
    wid=waters[0]['asset']['id'];instances=[x for x in project.get('instances',[]) if x.get('asset_ref')==wid]
    if not instances:raise ValueError('water asset has no instance')
    for ins in instances:
        r=[float(x) for x in ins.get('rotation_deg',[0,0,0])];s=[float(x) for x in ins.get('scale',[1,1,1])]
        if abs(r[0])>1e-6 or abs(r[2])>1e-6:raise ValueError(f"{ins.get('id')}: water allows yaw only; pitch/roll must be 0")
        if any(abs(x-1.0)>1e-6 for x in s):raise ValueError(f"{ins.get('id')}: R51 bounded water requires unit instance scale; resize source mesh instead")
    return waters


def _patch_one_water_sgo(sgo:bytes)->bytes:
    p=parse_sgo(sgo);state=crash_type_state(p)
    if state=='eligible-missing':out=bytearray(insert_crash_type_zero(sgo))
    elif state=='present-zero-canonical':out=bytearray(sgo[:p.extent])
    else:raise ValueError(f'water base SGO CrashType state {state}')
    q=parse_sgo(bytes(out))
    fence=q.node('FenceType');typ=q.node('Type')
    if fence is None or fence.type!=1:raise ValueError('base SGO lacks int FenceType')
    struct.pack_into('<I',out,fence.offset+8,0xffffffff)
    if typ is None or typ.type!=3:raise ValueError('base SGO lacks string Type')
    old=q.value(typ);rel=struct.unpack('<i',struct.pack('<I',typ.raw))[0];to=typ.offset+rel
    oldbytes=(old+'\0').encode('utf-16le');out[to:to+len(oldbytes)]=b'\0'*len(oldbytes);out[to:to+4]='水\0'.encode('utf-16le');struct.pack_into('<I',out,typ.offset+4,1)
    chk=parse_sgo(bytes(out))
    want={'CrashType':0,'FenceType':-1,'Type':'水'}
    for name,val in want.items():
        n=chk.node(name)
        if n is None or chk.value(n)!=val:raise AssertionError((name,chk.value(n) if n else None,val))
    return bytes(out[:chk.extent])


def patch_mapb_water(mapb:bytes, stem:str)->tuple[bytes,dict]:
    recs=t1_records(mapb);hits=[r for r in recs if r[3].casefold()==(stem+'.mdx').casefold()]
    if len(hits)!=1:raise ValueError(f'water T1 identity match count {len(hits)}')
    idx,eo,vals,model,so=hits[0]
    if so is None:raise ValueError('water T1 has no SGO')
    base=parse_sgo(mapb[so:]);old_end=so+base.extent;new=_patch_one_water_sgo(mapb[so:]);delta=len(new)-base.extent
    # One semantic SGO replacement. Rebase documented MAPB pointers outside its interior.
    def reloc(pos:int)->int:
        if so < pos < old_end: raise ValueError(f'external MAPB pointer enters rewritten SGO {pos:#x}')
        return pos+delta if pos>=old_end else pos
    out=bytearray(mapb[:so]+new+mapb[old_end:])
    # header absolute targets
    for off in (0x08,0x10,0x78,0x7c):
        if off+4<=len(mapb):
            v=_u32(mapb,off)
            if v:struct.pack_into('<I',out,off,reloc(v))
    # header relative targets
    for off in (0x70,0x88):
        if off+4<=len(mapb):
            v=_i32(mapb,off)
            if v not in (0,-1):struct.pack_into('<i',out,off,reloc(off+v)-off)
    # all T1 pointer-bearing fields; rewritten target SGO stays at same start.
    t1s=(struct.unpack_from('<I',mapb,0x20)[0]-struct.unpack_from('<I',mapb,0x18)[0])//struct.unpack_from('<I',mapb,0x1c)[0]
    fields=(0x04,0x0c,0x14,0x24,0x2c) if t1s==60 else (0x04,0x0c,0x14,0x20,0x28)
    for _,rowoff,_,_,_ in recs:
        for f in fields:
            v=_i32(mapb,rowoff+f)
            if v in (0,-1):continue
            target=rowoff+f+v
            nt=target if target==so else reloc(target)
            struct.pack_into('<i',out,rowoff+f,nt-(rowoff+f))
    # Water class is T1=10; source semantic role remains hidden from generic mapper UI.
    struct.pack_into('<I',out,eo,10)
    post=[r for r in t1_records(bytes(out)) if r[3].casefold()==(stem+'.mdx').casefold()]
    if len(post)!=1 or post[0][4] is None:raise AssertionError('post water T1 missing')
    ps=parse_sgo(bytes(out)[post[0][4]:]);sem={x.name:ps.value(x) for x in ps.nodes}
    if post[0][2][0] != 10 or sem.get('Type')!='水' or sem.get('FenceType')!=-1 or sem.get('CrashType')!=0 or sem.get('filename')!=stem+'.mdx':
        raise AssertionError('post water MAPB semantic validation failed')
    return bytes(out),{'t1_index':post[0][0],'class_id':10,'sgo_vars':ps.num_vars,'sgo_extent':ps.extent,'type':sem['Type'],'fence_type':sem['FenceType'],'crash_type':sem['CrashType'],'filename':sem['filename'],'delta_bytes':delta}


def patch_mac_water(mac:bytes,stem:str)->tuple[bytes,dict]:
    hdr,blocks=parse_marc(mac);found=0;rep=None;out=[]
    for b in blocks:
        if b.name=='map.mapb':
            mb,rep=patch_mapb_water(b.payload,stem);out.append(MarcBlock(b.name,mb,b.u1,b.u2,b.u3));found+=1
        else:out.append(MarcBlock(b.name,b.payload,b.u1,b.u2,b.u3))
    if found!=1:raise ValueError(f'MAC map.mapb block count {found}')
    built=build_marc(out);_,chk=parse_marc(built)
    if [x.name for x in chk]!=[x.name for x in blocks]:raise AssertionError('MAC block order changed')
    return built,rep


def _insert_sorted_primary(entries:list[dict],entry:dict):
    tidx=int(entry['tidx']);inds=[i for i,e in enumerate(entries) if int(e['tidx'])==tidx]
    if not inds:raise ValueError(f'RAB missing type block {tidx}')
    # Primary block is first contiguous run for tidx.
    first=inds[0];end=first
    while end<len(entries) and int(entries[end]['tidx'])==tidx:end+=1
    names=[entries[i]['name'] for i in range(first,end)]
    if names!=sorted(names):raise ValueError(f'RAB type block {tidx} not sorted')
    pos=end
    for i in range(first,end):
        if entry['name']<entries[i]['name']:pos=i;break
    entries.insert(pos,entry)


def patch_rab_water(rab:bytes,stem:str,water_mdb:bytes,texture_dir:Path,bubble:str,normal:str)->tuple[bytes,dict]:
    p=parse_ssa_bytes(rab);types=p['types'];entries=[dict(e) for e in p['entries']]
    model_idx=types.index('MODEL');tex_idx=types.index('TEXTURE');hd_idx=types.index('HD-TEXTURE')
    model_name=stem+'.mdb';hits=[i for i,e in enumerate(entries) if e['name'].casefold()==model_name.casefold() and e['tidx']==model_idx]
    if len(hits)!=1:raise ValueError(f'water MODEL entry match count {len(hits)}')
    mblob=cmpl_tool.compress_literal(water_mdb);entries[hits[0]]['blob']=mblob
    added=[]
    for name,tidx in ((bubble,hd_idx),(bubble[:-4]+'.lod.dds',tex_idx),(normal,hd_idx),(normal[:-4]+'.lod.dds',tex_idx)):
        raw=(Path(texture_dir)/name).read_bytes();blob=cmpl_tool.compress_literal(raw)
        existing=[e for e in entries if e['name'].casefold()==name.casefold()]
        if existing:
            # Existing source-owned water resource may be reused only when exact.
            if len(existing)!=1:raise ValueError(f'duplicate RAB resource {name}')
            old=cmpl_tool.decompress(existing[0]['blob']) if existing[0]['blob'][:4]==b'CMPL' else existing[0]['blob']
            if old!=raw:raise ValueError(f'conflicting existing RAB resource {name}')
            continue
        tmpl=next((e for e in entries if int(e['tidx'])==tidx),None)
        if tmpl is None:raise ValueError('no RAB type template')
        ne=dict(tmpl);ne['name']=name;ne['blob']=blob;_insert_sorted_primary(entries,ne);added.append({'name':name,'type':types[tidx],'raw_sha256':sha_bytes(raw),'bytes':len(raw)})
    out=build_ssa(entries,p['ver'],types,preserve_order=True);q=parse_ssa_bytes(out)
    mh=[e for e in q['entries'] if e['name'].casefold()==model_name.casefold()]
    if len(mh)!=1:raise AssertionError('post RAB water model missing')
    raw=cmpl_tool.decompress(mh[0]['blob']) if mh[0]['blob'][:4]==b'CMPL' else mh[0]['blob'];m=MDBModel(raw);mat=m.materials[0]
    if mat['shader_name']!=WATER_SHADER or len(mat['parameters'])!=26 or [s['slot_name'] for s in mat['samplers']]!=list(WATER_SAMPLERS):raise AssertionError('post RAB water ABI bad')
    return out,{'model':model_name,'mdb_sha256':sha_bytes(raw),'shader':mat['shader_name'],'params':len(mat['parameters']),'samplers':[s['slot_name'] for s in mat['samplers']],'added_resources':added,'entry_count':len(q['entries'])}


def _eff_size(t):
    seen=set();q=t
    while q is not None and int(getattr(q,'byteSize',0) or 0)==0:
        if id(q) in seen:return 0
        seen.add(id(q));q=q.parent
    return int(getattr(q,'byteSize',0) or 0) if q else 0

def _item_str(r:TagReader,payload:bytes,item:int)->str:
    if not item:return ''
    it=r.items[item];o=r.dataStart+it.offset;n=it.count*_eff_size(it.typ) or it.count
    return payload[o:o+n].split(b'\0',1)[0].decode('utf8','replace')


def patch_mad_water(mad_path:Path,out:Path,stem:str,mesh)->dict:
    payload=load_mad_payload(mad_path);parts=split_payload(payload);r=TagReader(payload)
    systems=[i for i,it in enumerate(r.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1]
    if len(systems)!=1:raise ValueError('MAD system count')
    sy=systems[0];so=r.items[sy].offset;body_old=struct.unpack_from('<I',parts['data_content'],so+8)[0];bi=r.items[body_old];bsz=typ_size(bi.typ)
    if bsz!=160:raise ValueError('body size')
    rows=[bytearray(parts['data_content'][bi.offset+i*160:bi.offset+(i+1)*160]) for i in range(bi.count)]
    hits=[]
    for i,row in enumerate(rows):
        name=_item_str(r,payload,struct.unpack_from('<I',row,20)[0])
        if name.casefold()==(stem+'.polymsh').casefold():hits.append((i,name))
    if len(hits)!=1:raise ValueError(f'water MAD body match count {len(hits)}')
    ordinal=hits[0][0]
    schema=json.loads(SCHEMA.read_text(encoding='utf-8'));s,_=serializer_from_schema(schema)
    verts,tris=planar_collision_geometry(mesh);sm=SourceMesh(tuple(verts),tuple(tris),(0xFFFF,)*len(tris),0.0,'R51_PLANAR_STATIC_WATER')
    newname=stem+'.water';mb=serialize_source_mesh(s,sm,identity=body_identity(newname,ordinal),preserve_material_tags=False);name_local=s.str_item(newname)
    olditems=[struct.unpack_from('<3I',parts['item_table'],i*12) for i in range(len(r.items))];first=len(olditems);mapping={i:first+i-1 for i in range(1,len(s.items))};gdata=bytearray(s.data)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li];typ=r.types[flag&0xffffff];es=typ_size(typ)
        if not es:raise ValueError('generated zero type size')
        for n in range(cnt):v2core._translate_refs(gdata,typ,off+n*es,mapping)
    data=bytearray(parts['data_content'])
    while len(data)%16:data.append(0)
    gb=len(data);data+=gdata;newitems=list(olditems)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li];newitems.append((flag,gb+off,cnt))
    row=rows[ordinal];struct.pack_into('<I',row,0,mapping[mb.shape_item]);struct.pack_into('<I',row,20,mapping[name_local])
    # Preserve existing static-body system fields; assert bounded static contract.
    if row[32]!=0 or struct.unpack_from('<f',row,112)[0] not in (-1.0,0.0):raise ValueError('proxy water body is not static')
    bodies=b''.join(rows)
    while len(data)%16:data.append(0)
    bo=len(data);data+=bodies;body_new=len(newitems);newitems.append((olditems[body_old][0],bo,len(rows)));struct.pack_into('<I',data,so+8,body_new)
    tmp=out.with_suffix(out.suffix+'.r51tmp');tmp.write_bytes(build_tag_marc(build_payload2(bytes(data),parts['type_scope'],newitems)));comp=v2core._compact_mad(tmp,out);tmp.unlink(missing_ok=True)
    # Validate body identity/static fields after compaction.
    op=load_mad_payload(out);rr=TagReader(op);systems=[i for i,it in enumerate(rr.items) if it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1];so2=rr.dataStart+rr.items[systems[0]].offset;ba=struct.unpack_from('<I',op,so2+8)[0];bitem=rr.items[ba];base=rr.dataStart+bitem.offset;found=[]
    for i in range(bitem.count):
        q=base+i*160;nm=_item_str(rr,op,struct.unpack_from('<I',op,q+20)[0])
        if nm.casefold()==newname.casefold():
            found.append({'ordinal':i,'name':nm,'shape_item':struct.unpack_from('<I',op,q)[0],'shape_type':rr.items[struct.unpack_from('<I',op,q)[0]].typ.name,'motion_type':op[q+32],'mass':struct.unpack_from('<f',op,q+112)[0],'mass_distribution':struct.unpack_from('<I',op,q+116)[0],'motion_properties_id':struct.unpack_from('<H',op,q+124)[0]})
    if len(found)!=1:raise AssertionError('post MAD water body missing')
    f=found[0]
    if f['shape_type']!='hknpCompressedMeshShape' or f['motion_type']!=0 or f['mass_distribution']!=0 or f['motion_properties_id']!=0xffff:raise AssertionError('post MAD water static contract mismatch')
    return {'water_body':f,'triangles':len(tris),'aabb':list(sm.aabb),'f100_model':mb.f100.model,'f100_volume':mb.f100.volume,'compaction':comp,'sha256':sha(out),'bytes':out.stat().st_size}


def inspect_mapo_water(mac:bytes,stem:str,*,allow_native_p58:bool=False)->dict:
    _,blocks=parse_marc(mac);mo=next(b.payload for b in blocks if b.name=='map.mapo')
    # Search exact UTF16 names and global T50 counts. Generic direct-body graph must remain p58=0 unless native_reuse_v2 is present.
    names=[stem+'.hkt',stem+'_hk.mdb',stem+'.mdb'];counts={n:mo.count((n+'\0').encode('utf-16le')) for n in names}
    p50,c50,p58,c58=struct.unpack_from('<IIII',mo,0x50)
    if counts!={n:1 for n in names}:raise ValueError(f'water MAPO companion identity mismatch {counts}')
    if c58!=0 and not allow_native_p58:raise ValueError('water MAPO unexpectedly has p58 destruction groups')
    # Find at least one zero-edge T50 row; generic direct-body path has all rows zero unless native_reuse_v2 is present.
    nonzero=0
    for i in range(c50):
        ro=p50+i*12;n=struct.unpack_from('<I',mo,ro+8)[0]
        if n:nonzero+=1
    if nonzero and not allow_native_p58:raise ValueError('water/direct MAPO has nonzero T50 edge rows')
    return {'companions':counts,'t50_rows':c50,'nonzero_t50_rows':nonzero,'p58_groups':c58}


def build_r51(project_path:Path,outdir:Path,texture_dir:Path,*,determinism:bool=True)->dict:
    project_path=Path(project_path).resolve();outdir=Path(outdir).resolve();project=json.loads(project_path.read_text(encoding='utf-8'));waters=_validate_project(project,project_path.parent);w=waters[0]
    work=outdir.parent/(outdir.name+'__r51work');shutil.rmtree(work,ignore_errors=True);work.mkdir(parents=True)
    proxy_path,_=make_proxy_project(project,project_path.parent,work/'proxy_project')
    # R61 unified-build closure: proxy project must preserve project-owned resource folders
    # referenced by ordinary authored materials. R51 previously copied only mesh sources,
    # causing mixed Water + ordinary-material builds to fail validation before compilation.
    for depdir in ('Textures','Materials','FieldTerrain','Weather','Tools','Authoring'):
        srcdir=project_path.parent/depdir
        if srcdir.exists():
            shutil.copytree(srcdir,proxy_path.parent/depdir,dirs_exist_ok=True)
    proxy_out=work/'proxy_build'
    import subprocess
    cmd=[sys.executable,str(ADAPTER),'--determinism',str(proxy_path),str(proxy_out)] if determinism else [sys.executable,str(ADAPTER),str(proxy_path),str(proxy_out)]
    cp=subprocess.run(cmd,capture_output=True,text=True)
    if cp.returncode!=0:raise RuntimeError('proxy base build failed\n'+cp.stdout[-5000:]+'\n'+cp.stderr[-2000:])
    shutil.rmtree(outdir,ignore_errors=True);shutil.copytree(proxy_out,outdir)
    family=project['project']['map_family'];stem=w['stem']
    # Source-owned final visual water MDB.
    mdb=build_water_mdb(w['mesh'],name=stem,bubble_texture=w['bubble'],normal_texture=w['normal'],param_overrides=w['params'])
    # RAB / MAD / MAC replacement.
    rp=outdir/f'{family}.RAB';rb,rabrep=patch_rab_water(rp.read_bytes(),stem,mdb,Path(texture_dir),w['bubble'],w['normal']);rp.write_bytes(rb)
    mp=outdir/f'{family}.MAD';madrep=patch_mad_water(mp,mp,stem,w['mesh'])
    cp0=outdir/f'{family}.MAC';mac,mbrep=patch_mac_water(cp0.read_bytes(),stem);cp0.write_bytes(mac);has_native_v2=any(a.get('backend')=='native_reuse_v2' for a in project.get('assets',[]));maporep=inspect_mapo_water(mac,stem,allow_native_p58=has_native_v2)
    # Run maintained independent structural audits on final MAD.
    audits=v2core.run_mad_audits(mp,outdir)
    if audits.get('status')!='PASS':raise ValueError('final MAD audit failed: '+json.dumps(audits,ensure_ascii=False))
    files={q.name:{'sha256':sha(q),'bytes':q.stat().st_size} for q in sorted(outdir.glob(family+'*')) if q.is_file()}
    report={'schema':'EDF6_MAP_STUDIO_R51_WATER_SURFACE_BUILD','status':'OFFLINE_PASS__EDF6_RUNTIME_PENDING','project':project['project']['id'],'water':{'asset_id':w['asset']['id'],'stem':stem,'source_sha256':w['mesh'].source_sha256,'triangles':len(w['mesh'].faces),'bounds':list(w['mesh'].bounds),'material':{'shader':WATER_SHADER,'parameter_count':26,'samplers':list(WATER_SAMPLERS),'overrides':w['params']},'mapb':mbrep,'mapo':maporep,'rab':rabrep,'mad':madrep},'mad_audits':audits,'proxy_scaffold_only':True,'proxy_not_present_in_final_water_visual_or_collision':True,'runtime_promoted':False,'files':files}
    (outdir/'BUILD_REPORT_R51.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    shutil.rmtree(work,ignore_errors=True)
    return report


def main():
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument('project',type=Path);ap.add_argument('output',type=Path);ap.add_argument('--texture-dir',type=Path,required=True);ap.add_argument('--no-determinism',action='store_true');a=ap.parse_args()
    try:
        r=build_r51(a.project,a.output,a.texture_dir,determinism=not a.no_determinism);print(json.dumps({'status':'PASS','water':r['water'],'files':r['files']},indent=2,ensure_ascii=False));return 0
    except Exception as e:
        print(json.dumps({'status':'FAIL','error':str(e)},ensure_ascii=False));return 2
if __name__=='__main__':raise SystemExit(main())
