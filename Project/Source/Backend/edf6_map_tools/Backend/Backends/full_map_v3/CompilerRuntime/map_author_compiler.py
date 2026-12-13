#!/usr/bin/env python3
from __future__ import annotations
from pathlib import Path
import argparse,sys,struct,copy,hashlib,json,math,shutil
HERE=Path(__file__).resolve().parent;sys.path.insert(0,str(HERE));sys.path.insert(0,str(HERE/'deps'))
from obj_contract import load_obj,to_ir,sub,dot,cross,norm,ir_collision
from mdb_tool import MDBModel,convert_model_to_edf6,encode_lane
import cmpl_tool as cmpl
import rab_tool, map_binding_builder
from tagreader2015 import TagReader,KIND_VOID,KIND_OPAQUE,KIND_BOOL,KIND_STRING,KIND_INT,KIND_FLOAT,KIND_POINTER,KIND_RECORD,KIND_ARRAY
from havok2020_serializer import load_mad_payload,build_payload2,build_marc
from build_r4_custom_mad import serializer_from_schema
from source_mesh import SourceMesh
from mesh_compound_serializer import serialize_source_mesh
from shape_metadata import body_identity
cmpl.NULL=0x1000;cmpl.MAXC=18

def sha_bytes(b): return hashlib.sha256(b).hexdigest()
def sha_path(p): return sha_bytes(Path(p).read_bytes())
def mul(a,s):return tuple(x*s for x in a)
def tangent_space(a,b,c,ua,ub,uc,n):
    e1=sub(b,a);e2=sub(c,a);du1=ub[0]-ua[0];dv1=ub[1]-ua[1];du2=uc[0]-ua[0];dv2=uc[1]-ua[1];det=du1*dv2-dv1*du2
    if abs(det)<1e-10:
        t=norm(e1);t=norm(tuple(t[i]-n[i]*dot(n,t) for i in range(3)));bn=norm(cross(n,t));return t,bn
    r=1.0/det;t=mul(tuple(e1[i]*dv2-e2[i]*dv1 for i in range(3)),r);bv=mul(tuple(e2[i]*du1-e1[i]*du2 for i in range(3)),r)
    t=norm(tuple(t[i]-n[i]*dot(n,t) for i in range(3)));bn=norm(cross(n,t))
    if dot(bn,bv)<0:bn=mul(bn,-1)
    return t,bn

def _uv_corner_coverage(ir:dict):
    total=sum(len(f['vt']) for f in ir['faces'])
    present=sum(1 for f in ir['faces'] for x in f['vt'] if x is not None)
    return present,total

def _world_box_uv(p,n,meters_per_tile:float):
    x,y,z=p; ax=[abs(q) for q in n]; s=meters_per_tile
    # Orientation is selected so cross(dP/dU,dP/dV) follows the dominant
    # outward normal. Opposite faces therefore do not silently mirror the
    # tangent-space handedness used by the native normal-mapped material.
    if ax[0]>=ax[1] and ax[0]>=ax[2]:
        return ((-z if n[0]>=0 else z)/s, y/s)
    if ax[1]>=ax[0] and ax[1]>=ax[2]:
        return (x/s, (-z if n[1]>=0 else z)/s)
    return ((x if n[2]>=0 else -x)/s, y/s)

def _resolve_uv_policy(ir:dict,cfg:dict|None):
    cfg=dict(cfg or {})
    mode=str(cfg.get('mode','auto')).lower()
    if mode not in ('auto','preserve_obj','world_box'):
        raise ValueError(f'unsupported uv.mode {mode!r}; expected auto, preserve_obj, or world_box')
    present,total=_uv_corner_coverage(ir)
    complete=(present==total)
    none=(present==0)
    if mode=='preserve_obj':
        if not complete:
            raise ValueError(f'uv.mode=preserve_obj requires vt on every OBJ face corner; coverage={present}/{total}')
        resolved='preserve_obj'
    elif mode=='world_box':
        resolved='world_box'
    else:
        if complete: resolved='preserve_obj'
        elif none: resolved='world_box'
        else: raise ValueError(f'uv.mode=auto refuses partial OBJ UV coverage {present}/{total}; provide complete vt or none')
    meters=float(cfg.get('meters_per_tile',4.0))
    if resolved=='world_box' and (not math.isfinite(meters) or meters<=0):
        raise ValueError(f'world_box meters_per_tile must be finite and >0; got {meters!r}')
    return {'requested_mode':mode,'resolved_mode':resolved,'meters_per_tile':meters,'source_uv_corners_present':present,'source_uv_corners_total':total,'source_uv_complete':complete}

def _dds_info(path:Path):
    d=path.read_bytes()
    if len(d)<128 or d[:4]!=b"DDS " or struct.unpack_from("<I",d,4)[0]!=124:
        raise ValueError(f"{path}: material texture must be a valid DDS file")
    h=struct.unpack_from("<I",d,12)[0];w=struct.unpack_from("<I",d,16)[0];mips=struct.unpack_from("<I",d,28)[0]
    pfsize,pfflags,fourcc=struct.unpack_from("<III",d,76)
    if pfsize!=32 or w<=0 or h<=0:
        raise ValueError(f"{path}: malformed DDS header")
    fcc=struct.pack("<I",fourcc).decode("latin1","replace") if (pfflags&4) else "RGB"
    return d,{"bytes":len(d),"sha256":sha_bytes(d),"width":w,"height":h,"mips":mips or 1,"fourcc":fcc}

_DDS_BLOCK_BYTES={b'DXT1':8,b'DXT3':16,b'DXT5':16,b'ATI1':8,b'ATI2':16,b'BC4U':8,b'BC5U':16}

def _dds_mip_layout(raw:bytes):
    if len(raw)<128 or raw[:4]!=b'DDS ' or struct.unpack_from('<I',raw,4)[0]!=124:
        raise ValueError('custom material texture is not a classic DDS')
    flags,h,w,pitch,depth,mips=struct.unpack_from('<6I',raw,8)
    pfsize,pfflags=struct.unpack_from('<II',raw,76)
    fourcc=raw[84:88]
    if pfsize!=32 or not (pfflags&4) or fourcc not in _DDS_BLOCK_BYTES:
        raise ValueError(f'custom DDS must use supported block-compressed FourCC; got {fourcc!r}')
    mips=mips or 1
    block=_DDS_BLOCK_BYTES[fourcc]
    off=128; out=[]; cw=w; ch=h
    for level in range(mips):
        bw=max(1,(cw+3)//4); bh=max(1,(ch+3)//4); size=bw*bh*block
        if off+size>len(raw):
            raise ValueError(f'DDS mip chain truncated at level {level}: need {size} bytes')
        out.append({'level':level,'width':cw,'height':ch,'offset':off,'size':size})
        off+=size; cw=max(1,cw//2); ch=max(1,ch//2)
    if off!=len(raw):
        raise ValueError(f'DDS contains unsupported trailing bytes: parsed={off} total={len(raw)}')
    return {'flags':flags,'width':w,'height':h,'mips':mips,'fourcc':fourcc,'levels':out}

def _make_lod_dds(raw:bytes,mip_start:int=4):
    """Build EDF6 low-resolution companion DDS from an authored HD DDS.

    R12B/R12E runtime-positive evidence establishes that the LOD resource is the
    byte-exact low-mip tail of the HD DDS with a rewritten classic DDS header.
    We therefore never resample/recompress here: the source DDS must already
    contain the required mip chain.
    """
    layout=_dds_mip_layout(raw)
    levels=layout['levels']
    # R12B runtime-positive custom 512px texture used mip level 4 (32px) as
    # LOD root. Native Sikiita 2048px companions likewise begin at 128px,
    # i.e. the same level-4 split. Treat the split ordinal, not an absolute
    # pixel dimension, as the current authoring contract.
    if mip_start<0 or mip_start>=len(levels):
        raise ValueError(f'custom DDS must contain at least {mip_start+1} mip levels for EDF6 HD/LOD split')
    start=mip_start
    tail=levels[start:]
    if tail[-1]['width']!=1 or tail[-1]['height']!=1:
        raise ValueError('custom DDS must contain a complete mip chain through 1x1 so EDF6 LOD can be emitted losslessly')
    hdr=bytearray(raw[:128])
    # Measured runtime-positive R12B contract: LOD drops DDSD_LINEARSIZE and
    # stores zero in dwPitchOrLinearSize while retaining MIPMAPCOUNT/CAPS.
    flags=struct.unpack_from('<I',hdr,8)[0] & ~0x80000
    struct.pack_into('<I',hdr,8,flags)
    struct.pack_into('<I',hdr,12,tail[0]['height'])
    struct.pack_into('<I',hdr,16,tail[0]['width'])
    struct.pack_into('<I',hdr,20,0)
    struct.pack_into('<I',hdr,28,len(tail))
    lod=bytes(hdr)+raw[tail[0]['offset']:]
    # Parse our own output so malformed header/tail logic fails closed now.
    chk=_dds_mip_layout(lod)
    if chk['width']!=tail[0]['width'] or chk['height']!=tail[0]['height'] or chk['mips']!=len(tail):
        raise AssertionError('generated LOD DDS self-check failed')
    return lod,{'width':chk['width'],'height':chk['height'],'mips':chk['mips'],'fourcc':chk['fourcc'].decode('latin1'),'bytes':len(lod),'sha256':sha_bytes(lod),'source_mip_start':start}

def _lod_resource_name(resource:str):
    if not resource.lower().endswith('.dds'):
        raise ValueError(f'invalid DDS resource name {resource!r}')
    if resource.lower().endswith('.lod.dds'):
        raise ValueError(f'custom material resource must name the HD texture, not a .lod.dds companion: {resource!r}')
    return resource[:-4]+'.lod.dds'

def _material_texture_name(resource:str):
    # Native Sikiita uses filename `foo.dds` and logical MDB texture name `foo_dds`.
    return resource.replace(".","_")

def _apply_material_contract(src:MDBModel,cfg:dict|None,resolve_path):
    cfg=dict(cfg or {})
    profile=str(cfg.get("profile","scaffold")).lower()
    if profile not in ("scaffold","native_scaffold"):
        raise ValueError(f"unsupported material.profile {profile!r}; R12 supports scaffold/native_scaffold")
    if src.material_count!=1:
        raise ValueError("R12 material contract currently requires one scaffold material")
    mat=src.materials[0]
    slot_alias={"albedo":"albedo","normal":"normal","mask":"param_reflect_cm0_spec_hspec"}
    sampler_by_name={x["slot_name"]:x for x in mat["samplers"]}
    resources=[]; texture_report={}
    tex_cfg=cfg.get("textures",{}) or {}
    unknown=set(tex_cfg)-set(slot_alias)
    if unknown: raise ValueError(f"unsupported material texture slots: {sorted(unknown)}")
    for alias,slot_name in slot_alias.items():
        smp=sampler_by_name.get(slot_name)
        if smp is None: raise ValueError(f"scaffold material missing sampler {slot_name!r}")
        ti=int(smp["texture_index"]); old=src.textures[ti]["filename"]
        spec=tex_cfg.get(alias,None)
        if spec is None or spec=="inherit":
            texture_report[alias]={"mode":"inherit","resource":old}
            continue
        if isinstance(spec,str): spec={"file":spec}
        if not isinstance(spec,dict) or not spec.get("file"):
            raise ValueError(f"material.textures.{alias} must be 'inherit', a DDS path, or an object with file/resource")
        fp=resolve_path(str(spec["file"])); raw,info=_dds_info(fp)
        resource=str(spec.get("resource") or fp.name)
        if not resource.lower().endswith(".dds") or "/" in resource or "\\" in resource:
            raise ValueError(f"invalid DDS resource name {resource!r}")
        src.textures[ti]["filename"]=resource
        src.textures[ti]["name"]=_material_texture_name(resource)
        lod_raw,lod_info=_make_lod_dds(raw)
        lod_resource=_lod_resource_name(resource)
        lod_template=_lod_resource_name(old)
        resources.append({"resource":resource,"raw":raw,"source_path":str(fp),"template_resource":old,"semantic":alias,"resource_role":"HD-TEXTURE","info":info})
        resources.append({"resource":lod_resource,"raw":lod_raw,"source_path":str(fp),"template_resource":lod_template,"semantic":alias+':lod',"resource_role":"TEXTURE","info":lod_info})
        texture_report[alias]={"mode":"custom","resource":resource,"lod_resource":lod_resource,"source":str(fp),**info,"lod":lod_info}
    param_cfg=cfg.get("parameters",{}) or {}
    params={x["name"]:x for x in mat["parameters"]}
    unknown=set(param_cfg)-set(params)
    if unknown: raise ValueError(f"unknown scaffold material parameters: {sorted(unknown)}")
    param_report={}
    for name,val in param_cfg.items():
        p=params[name]
        vals=list(p["values"])
        if isinstance(val,(int,float)): newvals=[float(val)]
        elif isinstance(val,list) and val and len(val)<=6: newvals=[float(x) for x in val]
        else: raise ValueError(f"material parameter {name!r} must be a number or 1..6 number list")
        for i,x in enumerate(newvals): vals[i]=x
        p["values"]=vals
        param_report[name]=newvals
    return resources,{"profile":profile,"shader":mat["shader_name"],"textures":texture_report,"parameter_overrides":param_report}

def _resolve_named_material(project:dict,obj:dict):
    """Resolve one object's material from inline config or a named reusable definition.

    R13C closes the three custom texture slots individually/in combination.  The
    editor-facing project model therefore promotes materials to named resources:
    top-level ``materials`` stores reusable definitions and objects refer to them
    with ``material_ref``.  Inline ``material`` remains supported for backward
    compatibility, but using both forms on one object fails closed.
    """
    defaults=project.get('defaults',{}) or {}
    has_inline='material' in obj
    has_ref='material_ref' in obj
    if has_inline and has_ref:
        raise ValueError(f"{obj.get('stem','<object>')}: use either material or material_ref, not both")
    if has_ref:
        ref=str(obj['material_ref'])
    elif has_inline:
        return copy.deepcopy(obj.get('material')),None
    elif 'material_ref' in defaults:
        ref=str(defaults['material_ref'])
    elif 'material' in defaults:
        return copy.deepcopy(defaults.get('material')),None
    else:
        return None,None
    materials=project.get('materials',{}) or {}
    if not isinstance(materials,dict):
        raise ValueError('top-level materials must be an object keyed by material id')
    if ref not in materials:
        raise ValueError(f"{obj.get('stem','<object>')}: unknown material_ref {ref!r}")
    cfg=materials[ref]
    if not isinstance(cfg,dict):
        raise ValueError(f"material {ref!r} must be an object")
    return copy.deepcopy(cfg),ref


def _positive_scale3(value,name,default=(1.0,1.0,1.0)):
    v=default if value is None else value
    if not isinstance(v,(list,tuple)) or len(v)!=3:
        raise ValueError(f"{name} must be a 3-number array")
    out=tuple(float(x) for x in v)
    if not all(math.isfinite(x) and x>0.0 for x in out):
        raise ValueError(f"{name} must contain finite positive numbers; got {out!r}")
    return out

def _apply_ir_scale(ir:dict,scale:tuple[float,float,float]):
    """Bake positive XYZ object scale into the authored mesh IR.

    MAPB T2 carries position + Euler rotation but the audited source corpus has no
    native nonzero placement-scale lanes. For custom assets the editor-facing
    scale is therefore compiled into geometry. The resulting IR is consumed by
    both MDB and Havok collision, preserving visual/collision parity.

    Positive non-uniform scales are supported. Imported normals are transformed
    with the inverse-transpose of the diagonal scale and renormalized. UVs and
    topology/indexing are preserved. world_box UV is evaluated after scaling.
    """
    sx,sy,sz=scale
    out=copy.deepcopy(ir)
    out['positions']=[[float(x)*sx,float(y)*sy,float(z)*sz] for x,y,z in ir['positions']]
    nout=[]
    for x,y,z in ir.get('normals',[]):
        q=(float(x)/sx,float(y)/sy,float(z)/sz)
        nout.append(list(norm(q)))
    out['normals']=nout
    mins=[min(p[k] for p in out['positions']) for k in range(3)]
    maxs=[max(p[k] for p in out['positions']) for k in range(3)]
    out['bounds']={'min':mins,'max':maxs}
    out['signed_volume']=float(ir['signed_volume'])*sx*sy*sz
    out['authoring_scale']=[sx,sy,sz]
    out.setdefault('contract',{})['scale_semantics']='baked_local_geometry_shared_by_visual_and_collision'
    return out

def compile_obj(obj_path:Path,stem:str,scaffold:Path,outdir:Path,uv_cfg:dict|None=None,material_cfg:dict|None=None,resolve_path=None,scale=(1.0,1.0,1.0)):
    obj=load_obj(obj_path);ir0=to_ir(obj,stem);scale=_positive_scale3(scale,f"{stem}.scale");ir=_apply_ir_scale(ir0,scale);pos=[tuple(x) for x in ir['positions']];uvs=[tuple(x) for x in ir['uvs']];nrms=[tuple(x) for x in ir['normals']]
    uvpol=_resolve_uv_policy(ir,uv_cfg)
    src=MDBModel(scaffold.read_bytes());assert src.version==0x20 and src.object_count==1 and src.material_count==1 and src.texture_count==3 and src.bone_count==3
    material_resources,material_report=_apply_material_contract(src,material_cfg,resolve_path or (lambda x:Path(x)))
    template=src.objects[0]['meshes'][0];decls=copy.deepcopy(template['declarations']);assert template['stride']==60
    mins=ir['bounds']['min'];maxs=ir['bounds']['max'];center=[(mins[k]+maxs[k])/2 for k in range(3)];half=[(maxs[k]-mins[k])/2 for k in range(3)]
    bones=[bytearray(b) for b in src.bones];struct.pack_into('<4f',bones[2],0xA0,*half,1.0);struct.pack_into('<4f',bones[2],0xB0,*center,1.0);src.bones=[bytes(b) for b in bones]
    vdata=bytearray();inds=[]; uv_samples=[]
    for face in ir['faces']:
        ids=face['v'];a0,b0,c0=[pos[i] for i in ids];gn=norm(cross(sub(b0,a0),sub(c0,a0)))
        if uvpol['resolved_mode']=='preserve_obj':
            faceuv=[uvs[ti] for ti in face['vt']]
        else:
            faceuv=[_world_box_uv(pos[vi],gn,uvpol['meters_per_tile']) for vi in ids]
        t,bn=tangent_space(a0,b0,c0,*faceuv,gn)
        for ci,(vi,u) in enumerate(zip(ids,faceuv)):
            ni=face['vn'][ci];n=gn if ni is None else norm(nrms[ni]);tt=norm(tuple(t[i]-n[i]*dot(n,t) for i in range(3)));bb=norm(cross(n,tt))
            # Preserve the UV derivative handedness for corner normals too.
            if dot(bb,bn)<0: bb=mul(bb,-1)
            lanes={'POSITION':(*pos[vi],1.0),'NORMAL':(*n,1.0),'BINORMAL':(*bb,1.0),'TANGENT':(*tt,1.0),'TEXCOORD':u,'BLENDWEIGHT':(1,0,0,0),'BLENDINDICES':(2,0,0,0)}
            row=bytearray(60)
            for d in decls:row[d['byte_offset']:d['byte_offset']+d['width']]=encode_lane(d['format'],lanes[d['semantic_name']])
            vdata+=row;inds.append(len(inds));
            if len(uv_samples)<24: uv_samples.append([float(u[0]),float(u[1])])
    idata=struct.pack('<'+'H'*len(inds),*inds);mesh={'topology':0,'skinned':1,'bones_per_vertex':1,'material_index':0,'stride':60,'vertex_count':len(inds),'mesh_index':0,'index_count':len(inds),'declarations':decls,'vertex_data':bytes(vdata),'index_data':idata}
    src.objects=[{'index':0,'name_ref':2,'meshes':[mesh]}];src.object_count=1;raw=convert_model_to_edf6(src);blob=cmpl.compress_exact(raw);assert cmpl.decompress(blob)==raw
    mdb=outdir/(stem+'.mdb');cmp=outdir/(stem+'.mdb.cmpl');irp=outdir/(stem+'.ir.json');mdb.write_bytes(raw);cmp.write_bytes(blob);irp.write_text(json.dumps(ir,indent=2)+'\n')
    return ir,{'stem':stem,'obj_sha256':ir['source_obj_sha256'],'triangles':len(ir['faces']),'logical_vertices':len(pos),'render_vertices':len(inds),'mdb_sha256':sha_bytes(raw),'cmpl_sha256':sha_bytes(blob),'closed_two_manifold':ir['topology']['closed_two_manifold'],'signed_volume':ir['signed_volume'],'scale':list(scale),'scale_semantics':'baked_local_geometry_shared_by_visual_and_collision','bounds':ir['bounds'],'uv':uvpol,'material':material_report,'uv_sample_first_corners':uv_samples},material_resources

def scope_at(buf,pos,sig=None):
    x=struct.unpack_from('>I',buf,pos)[0];size=x&0x3fffffff;s=buf[pos+4:pos+8]
    if sig is not None and s!=sig:raise RuntimeError((hex(pos),s,sig))
    if size<8 or pos+size>len(buf):raise RuntimeError(('bad scope',hex(pos),size,len(buf)))
    return size,s

def split_payload(payload):
    assert payload[4:8]==b'TAG0';p=0x18;ds,_=scope_at(payload,p,b'DATA');data_scope=p;p+=ds;ts,_=scope_at(payload,p,b'TYPE');type_scope=p;p+=ts;ins,_=scope_at(payload,p,b'INDX');indx_scope=p;assert p+ins==len(payload)
    q=indx_scope+8;end=indx_scope+ins;item_scope=None
    while q+8<=end:
        ss,sg=scope_at(payload,q)
        if sg==b'ITEM':item_scope=q;break
        q+=ss
    assert item_scope is not None
    return {'data_content':payload[data_scope+8:data_scope+ds],'type_scope':payload[type_scope:type_scope+ts],'item_table':payload[item_scope+8:item_scope+scope_at(payload,item_scope,b'ITEM')[0]]}
def sem_type(t):
    seen=set();q=t
    while q is not None and id(q) not in seen:
        seen.add(id(q))
        if getattr(q,'kind',None) is not None:return q
        q=q.parent
    return t
def typ_size(t):
    seen=set();q=t
    while q is not None and id(q) not in seen:
        seen.add(id(q))
        if getattr(q,'byteSize',0):return q.byteSize
        q=q.parent
    return 0
def subtype_of(t):
    seen=set();q=t
    while q is not None and id(q) not in seen:
        seen.add(id(q))
        if getattr(q,'subtype',None) is not None:return q.subtype
        q=q.parent
    return None
def translate_refs(buf,typ,base,mapping,path=''):
    st=sem_type(typ);k=getattr(st,'kind',None)
    if k in (KIND_VOID,KIND_OPAQUE,KIND_BOOL,KIND_INT,KIND_FLOAT,None):return
    if k in (KIND_STRING,KIND_POINTER):
        old=struct.unpack_from('<I',buf,base)[0]
        if old in mapping:struct.pack_into('<I',buf,base,mapping[old])
        return
    if k==KIND_ARRAY:
        fixed=st.format>>8;sub=subtype_of(st)
        if fixed:
            es=typ_size(sub);assert sub and es
            for i in range(fixed):translate_refs(buf,sub,base+i*es,mapping,f'{path}[{i}]')
        else:
            old=struct.unpack_from('<I',buf,base)[0]
            if old in mapping:struct.pack_into('<I',buf,base,mapping[old])
        return
    if k==KIND_RECORD:
        for m in typ.allMembers:translate_refs(buf,m.typ,base+m.byteOffset,mapping,f'{path}.{m.name}' if path else m.name)
        return
    raise RuntimeError((k,typ.name,path))

def append_mad(base_mad:Path,objects:list[dict],schema_path:Path,out:Path,template_body_ordinal:int):
    payload=load_mad_payload(base_mad);parts=split_payload(payload);r=TagReader(payload);assert r.sdkVersion=='20200100';SYSTEM_ITEM=20400
    old_items=[struct.unpack_from('<3I',parts['item_table'],i*12) for i in range(len(r.items))];sys_off=r.items[SYSTEM_ITEM].offset;body_old=struct.unpack_from('<I',parts['data_content'],sys_off+8)[0];bi=r.items[body_old];bsz=typ_size(bi.typ);assert bsz==160
    base_count=bi.count;old_bodies=parts['data_content'][bi.offset:bi.offset+base_count*bsz];template=old_bodies[template_body_ordinal*bsz:(template_body_ordinal+1)*bsz]
    schema=json.loads(schema_path.read_text(encoding="utf-8"));s,_=serializer_from_schema(schema);local=[]
    for k,obj in enumerate(objects):
        ir=obj['ir'];verts,tris=ir_collision(ir);ordinal=base_count+k;name=obj['stem']+'.polymsh';mesh=SourceMesh(tuple(verts),tuple(tris),(0xFFFF,)*len(tris),0.0,'R10_OBJ_IR');mb=serialize_source_mesh(s,mesh,identity=body_identity(name,ordinal),preserve_material_tags=False);nitem=s.str_item(name);local.append((mb.shape_item,nitem,name,len(tris)))
    first_new=len(old_items);mapping={i:first_new+i-1 for i in range(1,len(s.items))};gdata=bytearray(s.data)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li];typ=r.types[flag&0xffffff];es=typ_size(typ);assert es
        for n in range(cnt):translate_refs(gdata,typ,off+n*es,mapping,f'item{li}[{n}]')
    data=bytearray(parts['data_content'])
    while len(data)%16:data.append(0)
    generated_base=len(data);data+=gdata;new_items=list(old_items)
    for li in range(1,len(s.items)):
        flag,off,cnt=s.items[li];new_items.append((flag,generated_base+off,cnt))
    bodies=bytearray(old_bodies);body_reps=[]
    for k,(shape_local,name_local,name,ntris) in enumerate(local):
        t=bytearray(template);shape_global=mapping[shape_local];name_global=mapping[name_local];struct.pack_into('<I',t,0,shape_global);struct.pack_into('<I',t,20,name_global);bodies+=t;body_reps.append({'ordinal':base_count+k,'name':name,'shape_item':shape_global,'triangles':ntris})
    while len(data)%16:data.append(0)
    body_off=len(data);data+=bodies;body_new=len(new_items);new_items.append((old_items[body_old][0],body_off,base_count+len(objects)));struct.pack_into('<I',data,sys_off+8,body_new)
    outb=build_marc(build_payload2(bytes(data),parts['type_scope'],new_items));out.write_bytes(outb);rr=TagReader(load_mad_payload(out));sy=rr.dataStart+rr.items[SYSTEM_ITEM].offset;ba=struct.unpack_from('<I',rr.d,sy+8)[0];assert rr.items[ba].count==base_count+len(objects)
    return {'base_bodies':base_count,'candidate_bodies':base_count+len(objects),'sha256':sha_bytes(outb),'bytes':len(outb),'added':body_reps}

def _insert_into_primary_type_block(entries:list[dict],entry:dict):
    """Insert a new RAB resource into the canonical contiguous block for its tidx.

    R12C failed when custom texture entries were appended after MODEL. R12F/R12G
    passed when those same resources were inserted name-sorted inside the primary
    TEXTURE/HD-TEXTURE blocks. Historical out-of-block entries in a research base
    are left untouched; only the newly admitted entry is placed canonically.
    """
    tidx=int(entry['tidx'])
    first=next((i for i,e in enumerate(entries) if int(e['tidx'])==tidx),None)
    if first is None:
        raise ValueError(f'RAB has no primary block for type index {tidx}')
    end=first
    while end<len(entries) and int(entries[end]['tidx'])==tidx:
        end+=1
    names=[entries[i]['name'] for i in range(first,end)]
    if names!=sorted(names):
        raise ValueError(f'RAB primary type block {tidx} is not name-sorted; refusing ambiguous resource admission')
    pos=end
    for i in range(first,end):
        if entry['name'] < entries[i]['name']:
            pos=i;break
    entries.insert(pos,entry)
    return pos

def append_rab(base_rab:Path,objects:list[dict],texture_resources:list[dict],out:Path):
    p=rab_tool.parse_ssa(base_rab);new=list(p['entries']);added=[]
    model_type_index=p['types'].index('MODEL') if 'MODEL' in p['types'] else None
    model_templates=[e for e in p['entries'] if model_type_index is not None and int(e['tidx'])==model_type_index]
    if not model_templates: raise ValueError('RAB contains no MODEL resource template')
    preferred=[e for e in model_templates if e['name'].lower()=='sk_customplat001.mdb']
    model_template=preferred[0] if len(preferred)==1 else model_templates[0]
    existing={e['name']:e for e in new}
    for obj in objects:
        blob=Path(obj['cmpl']).read_bytes();name=obj['stem']+'.mdb'
        if name in existing: raise ValueError(f'RAB already contains model resource {name!r}')
        ne=dict(model_template);ne['name']=name;ne['blob']=blob;ne['csize']=len(blob);new.append(ne);existing[name]=ne;added.append({'kind':'MODEL','name':name,'sha256':sha_bytes(blob),'bytes':len(blob),'insertion':'append_model_legacy_runtime_positive'})
    dedup={}
    for tr in texture_resources:
        name=tr['resource'];raw=tr['raw'];rsha=sha_bytes(raw)
        if name in dedup:
            if dedup[name]!=rsha: raise ValueError(f'conflicting custom texture resources named {name!r}')
            continue
        dedup[name]=rsha
        if name in existing:
            e=existing[name];oldraw=cmpl.decompress(e['blob']) if e['blob'][:4]==b'CMPL' else e['blob']
            if sha_bytes(oldraw)!=rsha: raise ValueError(f'RAB already contains different resource {name!r}')
            continue
        templates=[e for e in p['entries'] if e['name'].lower()==tr['template_resource'].lower()]
        if len(templates)!=1: raise ValueError(f"cannot find unique RAB texture template {tr['template_resource']!r}")
        blob=cmpl.compress_exact(raw);assert cmpl.decompress(blob)==raw
        ne=dict(templates[0]);ne['name']=name;ne['blob']=blob;ne['csize']=len(blob)
        insertion_index=_insert_into_primary_type_block(new,ne);existing[name]=ne
        kind=p['types'][int(ne['tidx'])]
        expected_role=tr.get('resource_role')
        if expected_role and kind!=expected_role:
            raise ValueError(f'{name}: template {tr["template_resource"]!r} has RAB type {kind!r}, expected {expected_role!r}')
        added.append({'kind':kind,'semantic':tr['semantic'],'name':name,'sha256':sha_bytes(blob),'raw_sha256':rsha,'bytes':len(blob),'raw_bytes':len(raw),'template_resource':tr['template_resource'],'canonical_insertion_index':insertion_index})
    outb=rab_tool.build_ssa(new,p['ver'],p['types'],preserve_order=True);out.write_bytes(outb);q=rab_tool.parse_ssa_bytes(outb)
    assert len(q['entries'])==len(new)
    # Admission gate: every newly-added custom texture must still reside inside
    # the first contiguous block of its type after the final SSA rebuild.
    qentries=q['entries']
    for a in added:
        if a['kind'] not in ('TEXTURE','HD-TEXTURE'): continue
        idx=next(i for i,e in enumerate(qentries) if e['name']==a['name'])
        tidx=int(qentries[idx]['tidx']); first=next(i for i,e in enumerate(qentries) if int(e['tidx'])==tidx); last=first
        while last<len(qentries) and int(qentries[last]['tidx'])==tidx:last+=1
        if not (first<=idx<last): raise AssertionError(f'{a["name"]}: custom texture escaped primary type block')
        a['final_index']=idx
    return {'base_entries':len(p['entries']),'candidate_entries':len(q['entries']),'sha256':sha_bytes(outb),'bytes':len(outb),'added':added,'texture_admission_contract':'R12F_R12G_RUNTIME_POSITIVE_PRIMARY_TYPE_BLOCK_NAME_ORDER'}

def _vec3_finite(value,name,default):
    v=default if value is None else value
    if not isinstance(v,(list,tuple)) or len(v)!=3:
        raise ValueError(f"{name} must be a 3-number array")
    out=tuple(float(x) for x in v)
    if not all(math.isfinite(x) for x in out):
        raise ValueError(f"{name} must contain finite numbers")
    return out

def _resolve_placement_transform(project:dict,obj:dict):
    defaults=project.get('defaults',{}) or {}
    pos=_vec3_finite(obj.get('position',defaults.get('position')),f"{obj.get('stem','<object>')}.position",(0.0,0.0,0.0))
    rot=_vec3_finite(obj.get('rotation_deg',defaults.get('rotation_deg')),f"{obj.get('stem','<object>')}.rotation_deg",(0.0,0.0,0.0))
    return pos,rot

def _resolve_object_scale(project:dict,obj:dict):
    defaults=project.get('defaults',{}) or {}
    return _positive_scale3(obj.get('scale',defaults.get('scale')),f"{obj.get('stem','<object>')}.scale")

def main():
    ap=argparse.ArgumentParser(description='EDF6 custom-map authoring compiler R14 frontend v0.3.5');ap.add_argument('manifest',type=Path);ap.add_argument('--outdir',type=Path,default=Path('build'));ap.add_argument('--game-dir',type=Path,default=None);a=ap.parse_args();m=json.loads(a.manifest.read_text(encoding="utf-8"));
    if m.get('format') not in ('EDF6_MAP_AUTHOR_PROJECT_V0_1','EDF6_MAP_AUTHOR_PROJECT_V0_2','EDF6_MAP_AUTHOR_PROJECT_V0_3'):
        raise ValueError(f"unsupported project format {m.get('format')!r}")
    root=a.manifest.parent.resolve();game=a.game_dir.resolve() if a.game_dir else None;out=a.outdir.resolve();out.mkdir(parents=True,exist_ok=True);assets=out/'assets';assets.mkdir(exist_ok=True)
    def P(s):
        if s.startswith('@GAME/'):
            if game is None: raise ValueError('manifest uses @GAME but --game-dir was not provided')
            return (game/s[len('@GAME/'):]).resolve()
        return (root/s).resolve()
    required=['source_mapb','source_mapo','source_mad','template_mac','base_mad','base_rab','scaffold_mdb','schema']
    for k in required:
        if k not in m['inputs']:raise ValueError('missing input '+k)
    exp=m.get('expected_base',{})
    if exp.get('mad_sha256') and sha_path(P(m['inputs']['base_mad']))!=str(exp['mad_sha256']).lower():
        raise ValueError('base MAD hash does not match project expected_base; restore/select the intended base before building')
    if exp.get('rab_sha256') and sha_path(P(m['inputs']['base_rab']))!=str(exp['rab_sha256']).lower():
        raise ValueError('base RAB hash does not match project expected_base; restore/select the intended base before building')
    # Binding list includes already-present custom identities plus newly imported objects.
    bindings=[]
    for e in m.get('existing_bindings',[]):
        stem=e['stem'];
        if len(stem)!=16:raise ValueError(f'{stem}: current target MAPB oracle requires a 16-char stem')
        pos,rot=_resolve_placement_transform(m,e)
        esc=_resolve_object_scale(m,e)
        if esc!=(1.0,1.0,1.0):
            raise ValueError(f'{stem}: existing_bindings cannot use scale; EDF6 placement has no proven scale lane. Recompile/derive a custom asset instead.')
        bindings.append({'stem':stem,'model':stem+'.mdx','pos':pos,'rot':rot})
    objects=[];compile_reps=[];texture_resources=[]
    seen={x['stem'] for x in bindings}
    for e in m['objects']:
        stem=e['stem'];
        if len(stem)!=16:raise ValueError(f'{stem}: current target MAPB oracle requires a 16-char stem')
        if stem in seen:raise ValueError('duplicate stem '+stem)
        seen.add(stem);objp=P(e['obj']);uvcfg=e.get('uv',m.get('defaults',{}).get('uv',{'mode':'auto'}));material_cfg,material_ref=_resolve_named_material(m,e);scale=_resolve_object_scale(m,e);ir,rep,texres=compile_obj(objp,stem,P(m['inputs']['scaffold_mdb']),assets,uvcfg,material_cfg,P,scale=scale);rep['material_ref']=material_ref;pos,rot=_resolve_placement_transform(m,e);rep['placement']={'position':list(pos),'rotation_deg':list(rot),'scale':list(scale),'scale_semantics':'baked_local_geometry'};objects.append({'stem':stem,'ir':ir,'cmpl':str(assets/(stem+'.mdb.cmpl'))});compile_reps.append(rep);texture_resources.extend(texres);bindings.append({'stem':stem,'model':stem+'.mdx','pos':pos,'rot':rot})
    macd=out/'mac';_,_,mac,macrep=map_binding_builder.build(bindings,macd,P(m['inputs']['source_mapb']),P(m['inputs']['source_mapo']),P(m['inputs']['source_mad']),P(m['inputs']['template_mac']))
    madrep=append_mad(P(m['inputs']['base_mad']),objects,P(m['inputs']['schema']),out/'IG_DESERT508.MAD',int(m['template_body_ordinal']))
    rabrep=append_rab(P(m['inputs']['base_rab']),objects,texture_resources,out/'IG_DESERT508.RAB');shutil.copy2(macd/'IG_DESERT508.MAC',out/'IG_DESERT508.MAC')
    report={'status':'PASS','format':'EDF6_MAP_AUTHOR_PROJECT_V0_3','manifest_sha256':sha_path(a.manifest),'existing_bindings':m.get('existing_bindings',[]),'compiled_objects':compile_reps,'outputs':{'mac':{'sha256':sha_path(out/'IG_DESERT508.MAC'),'bytes':(out/'IG_DESERT508.MAC').stat().st_size},'mad':madrep,'rab':rabrep},'binding':macrep}
    (out/'BUILD_REPORT.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
if __name__=='__main__':main()
