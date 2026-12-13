#!/usr/bin/env python3
"""Dedicated source-owned EDF6 Field Terrain family helpers (fmep_v0).

Bounded v0 scope:
- one Field Terrain asset / one scene instance is handled by the full-map adapter;
- MAPB/MAPO/MAC loader structures are generated from the frozen conservative
  source profile, not copied from a previous custom FMEP map;
- the embedded FMEP SGO is compiled from semantic variables with sgott.js;
- externals.sgo is serialized directly because the tiny canonical SGO layout is
  simpler and byte-stable;
- projected texture arrays are supplied through a separate Resource RAB and are
  deliberately not confused with ordinary UV/material-slot resources.

R2G/R2H exact hashes below are regression authorities only.  Their raw bytes are
not bundled by this module.
"""
from __future__ import annotations
import hashlib,json,re,struct,subprocess,sys,tempfile
from pathlib import Path

HERE=Path(__file__).resolve().parent
BACKENDS=HERE.parent
V3TOOLS=BACKENDS/'full_map_v3'/'Tools'
FULLRUNTIME=BACKENDS/'full_map_v3'/'CompilerRuntime'
for p in (V3TOOLS,FULLRUNTIME):
    if str(p) not in sys.path:sys.path.insert(0,str(p))
import V3GenericBackend as v3
import V2Core as v2core
from rab_tool import parse_ssa_bytes,build_ssa
from cmpl_tool import compress_literal

FMEP_STEM_RE=re.compile(r'^[a-z0-9_]{1,63}$')
SUPPORT_STEM_RE=re.compile(r'^[a-z0-9_]{16}$')
R2G_MAPB_BYTES=44686
R2G_MAPB_SHA256='cd5884e1c9ca1840670c28e2f3f546deb2df87543db7a2fb913e42c30d0b824b'
R2G_MAPO_BYTES=536
R2G_MAPO_SHA256='5835fefb3769664f134ef594def46cbaaf64eb6eef0c1b7f9c01a93d63d28c6d'
R2G_EXTERNALS_BYTES=122
R2G_EXTERNALS_SHA256='96700f4d23ba39e8756b5356339fc5aee8418943f654872deb7ed39ffeff4b3d'
R2G_EMBEDDED_SGO_BYTES=1836
R2G_EMBEDDED_SGO_SHA256='44d5d97cf3cff1f0568375eacc51ac35659aa24bf852b663dbae3bfaea35306a'
R2G_MAC_BYTES=45680
R2G_MAC_SHA256='48fb11437060f688ee197c5ea9dc293d3ad15aeaf147bceb05238383cb14ab14'
R2G_FIXED_STEM='ss_island4_fmep'
R2G_FIXED_SUPPORT_STEM='ss_island4_00001'
R2G_FIXED_POS=(400.0,108.35,-134.2688751220703)
R2G_FIXED_ROT=(0.0,0.0,0.0)


def sha256_bytes(data:bytes)->str:return hashlib.sha256(data).hexdigest()


def normalize_stem(stem:str)->str:
    s=str(stem or '').strip().lower()
    if not FMEP_STEM_RE.fullmatch(s):
        raise ValueError('Field Terrain stem must be 1..63 lowercase letters/digits/_ with no extension')
    return s


def normalize_support_stem(stem:str)->str:
    s=str(stem or '').strip().lower()
    if not SUPPORT_STEM_RE.fullmatch(s):raise ValueError('internal FMEP support stem must be exactly 16 lowercase letters/digits/_')
    return s


def deterministic_support_stem(asset_id:str)->str:
    base=re.sub(r'[^a-z0-9_]+','_',str(asset_id).lower()).strip('_') or 'terrain'
    h=hashlib.sha256(('fmep-support|'+str(asset_id)).encode()).hexdigest()[:6]
    return ((('fp_'+base)[:9].ljust(9,'_'))+'_'+h)[:16]


def resolve_sgott(path:Path|str)->Path:
    p=Path(path).expanduser().resolve()
    if p.is_dir():p=p/'sgott.js'
    if not p.is_file():raise ValueError(f'sgott.js not found: {p}')
    return p


def fmep_sgo_document(stem:str)->dict:
    s=normalize_stem(stem)
    vals=[
        ('Action_00_LOD_Level_00','string','なし'),('Action_00_LOD_Level_01','string','なし'),('Action_00_Name','string',''),('Action_00_Speed','float',1),
        ('Action_01_LOD_Level_00','string','なし'),('Action_01_LOD_Level_01','string','なし'),('Action_01_Name','string',''),('Action_01_Speed','float',1),
        ('Action_02_LOD_Level_00','string','なし'),('Action_02_LOD_Level_01','string','なし'),('Action_02_Name','string',''),('Action_02_Speed','float',1),
        ('Action_03_LOD_Level_00','string','なし'),('Action_03_LOD_Level_01','string','なし'),('Action_03_Name','string',''),('Action_03_Speed','float',1),
        ('CasterShadow_Enable','int',-1),('Collision_Enable','int',-1),('CrashEffectType','string','汎用崩壊'),('CrashHolderType','int',1),
        ('CrashSoundType','string','なし'),('DamageSoundType','string','なし'),('DefaultAction','int',-1),('Disappear','int',0),('DivideRenderType','int',0),
        ('Durability','int',0),('FenceType','int',0),('QuakeScale','float',1),('Shadow_Enable','int',-1),('Type','string','地形パーツ'),
        ('filename','string',s+'.fmep'),('xgs_scene_object_class','string','MapObject_***'),
    ]
    return {'format':'SGO','endian':'LE','version':258,'variables':[{'name':n,'type':t,'value':v} for n,t,v in vals]}


def build_fmep_profile_sgo(stem:str)->bytes:
    """Compile the 32-variable FMEP MAPB profile SGO directly without external sgott.js."""
    doc=fmep_sgo_document(stem)
    vars_list=doc['variables']
    nv=len(vars_list)
    vo=0x20
    no=vo+nv*12
    so=no+nv*8
    pool=bytearray()
    str_cache:dict[str,int]={}

    def add_str(text:str)->int:
        if text not in str_cache:
            str_cache[text]=so+len(pool)
            pool.extend((text+'\0').encode('utf-16le'))
        return str_cache[text]

    var_bytes=bytearray()
    name_bytes=bytearray()
    for i,v in enumerate(vars_list):
        var_off=vo+i*12
        name_off=no+i*8
        n_abs=add_str(v['name'])
        name_bytes+=struct.pack('<iI',n_abs-name_off,i)
        t=v['type'];val=v['value']
        if t=='int':
            var_bytes+=struct.pack('<IIi',1,4,int(val))
        elif t=='float':
            var_bytes+=struct.pack('<IIf',2,4,float(val))
        elif t=='string':
            s_val=str(val)
            v_abs=add_str(s_val)
            var_bytes+=struct.pack('<IIi',3,len(s_val),v_abs-var_off)
        else:
            raise ValueError(f'unsupported SGO variable type {t!r}')
    while (so+len(pool))%4:
        pool.append(0)
    hdr=struct.pack('<4s7I',b'SGO\0',258,nv,vo,nv,no,0,so)
    return bytes(hdr+var_bytes+name_bytes+pool)


def compile_fmep_profile_sgo(stem:str,sgott:Path|str)->tuple[bytes,dict]:
    sg=resolve_sgott(sgott);doc=fmep_sgo_document(stem)
    with tempfile.TemporaryDirectory(prefix='edf6_fmep_sgo_') as td:
        td=Path(td);j=td/'profile.blocks.json';o=td/'profile.sgo'
        j.write_text(json.dumps(doc,ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf-8')
        cp=subprocess.run(['node',str(sg),str(j),'--compile',str(o)],capture_output=True,text=True)
        if cp.returncode:raise ValueError('SGOTT FMEP profile compile failed: '+(cp.stderr or cp.stdout)[-3000:])
        if not o.is_file():raise ValueError('SGOTT did not produce FMEP profile SGO')
        raw=o.read_bytes()
    rep={'status':'PASS','stem':normalize_stem(stem),'bytes':len(raw),'sha256':sha256_bytes(raw),'sgott':str(sg),'semantic_variable_count':len(doc['variables'])}
    return raw,rep


def build_externals_sgo(stem:str)->bytes:
    """Exact one-variable SGO: resource=["<stem>.fmb"]."""
    name=normalize_stem(stem)+'.fmb';value=(name+'\0').encode('utf-16le');key=('resource\0').encode('utf-16le')
    # Canonical version-258 one-variable/one-string-child layout recovered from R2G.
    out=bytearray(0x40+len(value)+len(key))
    # SGO\0, version, counts/offsets.  Field layout is shared by the maintained SGO tooling.
    struct.pack_into('<4s7I',out,0,b'SGO\0',258,1,0x20,1,0x38,0,0x40)
    # variable at 0x20: type0 array, count1, relative child pointer +12
    struct.pack_into('<III',out,0x20,0,1,12)
    # child at 0x2c: type3 UTF16 string, character count excluding NUL, relative value pointer +20
    struct.pack_into('<III',out,0x2c,3,len(name),20)
    # name table at 0x38: rel pointer from row start to resource string after value string
    resource_pos=0x40+len(value)
    struct.pack_into('<ii',out,0x38,resource_pos-0x38,0)
    out[0x40:0x40+len(value)]=value;out[resource_pos:resource_pos+len(key)]=key
    return bytes(out)


def build_mapb_fmep(base:bytes,stem:str,profile_sgo:bytes,position,rotation_deg)->bytes:
    s=normalize_stem(stem)
    if len(position)!=3 or len(rotation_deg)!=3:raise ValueError('FMEP position/rotation must be vec3')
    t1o,t1c,t2o,t2c,t1s,t2s=v3._profile_base_mapb_shape(base)
    old_table_end=t2o+t2c*t2s;old_sgo_starts=[v3.reltarget_field(base,t1o+i*t1s+4) for i in range(t1c)];old_live=min(old_sgo_starts);old_pool=v3.u32(base,8)
    global_region=base[old_table_end:old_live]
    new_t2o=t1o+t1s;new_table_end=new_t2o+t2s
    new_global=v3.align_mod(new_table_end,old_table_end%16,16);delta_global=new_global-old_table_end;new_live=old_live+delta_global;new_pool=new_live+len(profile_sgo)
    pool_names=['elec_wire_default.elec','ig_grassdens2small',s+'.fmep'];pool=bytearray();pool_pos={}
    for name in pool_names:pool_pos[name]=new_pool+len(pool);pool+=(name+'\0').encode('utf-16le')
    hdr=bytearray(base[:t1o]);struct.pack_into('<I',hdr,8,new_pool);struct.pack_into('<I',hdr,0x0c,len(pool)//2);struct.pack_into('<4I',hdr,0x18,t1o,1,new_t2o,1)
    for f in (0x70,0x78,0x7c,0x88):v3.put_rel_field(hdr,f,v3.reltarget_field(base,f)+delta_global)
    row=bytearray(base[t1o:t1o+t1s]);struct.pack_into('<I',row,0,3);struct.pack_into('<i',row,4,new_live-(t1o+4));struct.pack_into('<i',row,12,pool_pos[s+'.fmep']-(t1o+12));struct.pack_into('<f',row,0x1c,0.0)
    t2=bytearray(base[t2o:t2o+t2s]);struct.pack_into('<i',t2,0,t1o-new_t2o);struct.pack_into('<6f',t2,4,*[float(x) for x in position],*[float(x) for x in rotation_deg])
    out=bytearray(hdr+row+t2+b'\0'*(new_global-new_table_end)+global_region+profile_sgo+pool)
    old_targets={};cur=old_pool
    for _ in range(2):
        name=v3.ws16(base,cur);old_targets[cur]=name;cur+=len((name+'\0').encode('utf-16le'))
    hits=[]
    for off in range(old_table_end,old_live,4):
        t=off+v3.i32(base,off)
        if t in old_targets:
            nf=off+delta_global;v3.put_rel_field(out,nf,pool_pos[old_targets[t]]);hits.append((off,old_targets[t]))
    if sorted(x[1] for x in hits)!=sorted(old_targets.values()):raise ValueError(f'FMEP MAPB global pool-key closure mismatch: {hits}')
    if len(out)!=new_pool+len(pool):raise ValueError('FMEP MAPB output size mismatch')
    return bytes(out)


def build_mapo_fmep(base:bytes,support_stem:str)->bytes:
    support=normalize_support_stem(support_stem)
    p={'assets':[{'id':'fmep','stem':support}],'instances':[{'id':'fmep_instance','asset':'fmep','position':[0,0,0],'rotation_deg':[0,0,0]}]}
    out=bytearray(v3.build_mapo_generic(base,p));objo,objc=struct.unpack_from('<II',out,8)
    if objc!=1:raise AssertionError('FMEP MAPO dedicated scope expects one object')
    # Neutral direct-FMEP descriptor: first word 28, all remaining six words zero.
    struct.pack_into('<7I',out,objo,28,0,0,0,0,0,0)
    if out[objo+28:objo+44]!=struct.pack('<4I',0,8,0,8):raise ValueError('FMEP MAPO neutral descriptor drift')
    return bytes(out)


def build_mixed_map_structures(base_mapb:bytes,base_mapo:bytes,assets:list[dict],instances:list[dict],*,
                               field_asset_id:str,field_profile_sgo:bytes,field_support_stem:str)->tuple[bytes,bytes,dict]:
    """P1-03 typed MAPB/MAPO only: one Field plus ordinary authored assets.

    Reuse the conservative V3 emitters. A Field MAPB entry references the
    authored ``.fmep`` stem, while its neutral MAPO slot uses the separate
    deterministic 16-char support stem, as in the retained dedicated product.
    This does NOT build FMB, resources, collision, MAC, or a playable map.
    """
    support=normalize_support_stem(field_support_stem)
    if support!=field_support_stem:
        raise ValueError('mixed Field support stem must be canonical lowercase')
    if not isinstance(assets,list) or not assets or not isinstance(instances,list) or not instances:
        raise ValueError('mixed Field requires non-empty assets and instances')
    if len(assets)>128 or len(instances)>4096:
        raise ValueError('mixed Field exceeds V3 M/N caps')
    if not all(isinstance(a,dict) and isinstance(a.get('id'),str) and a['id']
               and isinstance(a.get('stem'),str) for a in assets):
        raise ValueError('mixed Field assets require non-empty IDs and explicit stems')
    ids=[a['id'] for a in assets]
    if not isinstance(field_asset_id,str) or ids.count(field_asset_id)!=1 or len(set(ids))!=len(ids):
        raise ValueError('mixed Field requires one unique Field asset ID and no duplicate asset IDs')
    by={a['id']:a for a in assets}
    field_stem=by[field_asset_id]['stem']
    if normalize_stem(field_stem)!=field_stem:
        raise ValueError('mixed Field stem must be canonical lowercase')
    ordinary=[a['stem'] for a in assets if a['id']!=field_asset_id]
    if (any(not re.fullmatch(r'[a-z0-9_]{16}',s) for s in ordinary)
            or len(set(ordinary+[field_stem]))!=len(assets)
            or support in ordinary or support==field_stem):
        raise ValueError('mixed Field static/support stems must be unique canonical 16-char identifiers')
    if (any(not isinstance(i,dict) or i.get('asset') not in by for i in instances)
            or sum(i['asset']==field_asset_id for i in instances)!=1):
        raise ValueError('mixed Field requires exactly one Field placement and resolved ordinary placements')
    # The retained dedicated FMEP MAPO checks a neutral 0,8,0,8 descriptor
    # immediately after its 28-byte Field object row. The conservative V3
    # MAPO puts that descriptor in the tail following *all* object rows.
    # A Field row in the middle would point into the next ordinary row.
    # Keep the ordinary object order stable, and put the single Field last.
    ordered_instances=[i for i in instances if i['asset']!=field_asset_id]
    ordered_instances.extend(i for i in instances if i['asset']==field_asset_id)
    source={'assets':assets,'instances':ordered_instances}
    mb=v3.build_mapb_generic(base_mapb,source,field_sgos={field_asset_id:field_profile_sgo})
    # MAPO carries a support/collision identity, never the .fmep model stem.
    mapo_assets=[{**a,'stem':support} if a['id']==field_asset_id else a for a in assets]
    mo=v3.build_mapo_generic(base_mapo,{'assets':mapo_assets,'instances':ordered_instances},
                             neutral_asset_ids={field_asset_id})
    objo,objc=struct.unpack_from('<II',mo,8)
    field_after=objo+objc*28
    if mo[field_after:field_after+16]!=struct.pack('<4I',0,8,0,8):
        raise ValueError('mixed Field MAPO neutral tail descriptor drift (0,8,0,8 required after last Field row)')
    report={'status':'PASS_OFFLINE_MAP_STRUCTURES_ONLY','field_asset_id':field_asset_id,
            'field_stem':field_stem,'support_stem':support,'ordinary_assets':len(assets)-1,
            'instances':len(instances),'ordered_instance_ids':[i['id'] for i in ordered_instances],
            'field_last_reordered':ordered_instances!=instances,
            'mapb_sha256':sha256_bytes(mb),'mapo_sha256':sha256_bytes(mo)}
    return mb,mo,report


def _align(x,a=16):return (x+a-1)&~(a-1)


def build_mac_fmep(mapb:bytes,externals:bytes,mapo:bytes)->bytes:
    blocks=[('grass.merge.sgo',v2core.GRASS_BYTES),('map.mapb',mapb),('externals.sgo',externals),('map.mapo',mapo)]
    offsets=[];cur=0x24
    for idx,(n,b) in enumerate(blocks):
        if idx:cur=_align(cur,16)
        offsets.append(cur);cur+=len(b)
    # R2G uses a canonical alphabetic name pool while block/directory order remains
    # grass -> mapb -> externals -> mapo. Descriptor rel32 pointers bridge the two.
    name_order=sorted(n for n,_ in blocks)
    names_off=_align(cur,16);names=bytearray();namepos={}
    for n in name_order:
        namepos[n]=names_off+len(names);names+=(n+'\0').encode('utf-16le')
    desc_off=_align(names_off+len(names),16);total=desc_off+24*len(blocks)
    out=bytearray(total);mapo_off=offsets[3]
    # +0x14 is a signed rel32 from the header field itself to the first directory row.
    vals=[0x4352414d,5,0x24,mapo_off+0x3dc,mapo_off+0x3c4,desc_off-0x14,len(blocks),names_off,len(names)//2];struct.pack_into('<9I',out,0,*vals)
    for (_,blob),off in zip(blocks,offsets):out[off:off+len(blob)]=blob
    out[names_off:names_off+len(names)]=names
    for i,((n,blob),off) in enumerate(zip(blocks,offsets)):
        ro=desc_off+i*24;struct.pack_into('<iIIIII',out,ro,namepos[n]-ro,off,len(blob),0,0,0)
    return bytes(out)


def required_projected_resources(stem:str)->list[str]:
    s=normalize_stem(stem)
    return [s+'_color.dds',s+'_color.lod.dds',s+'_normal.dds',s+'_normal.lod.dds']


def validate_resource_rab(data:bytes,stem:str)->dict:
    rp=parse_ssa_bytes(data);names=[e['name'] for e in rp['entries']];cf=[x.casefold() for x in names]
    if len(cf)!=len(set(cf)):raise ValueError('Field Terrain Resource RAB has case-insensitive duplicate resource names')
    req=required_projected_resources(stem);missing=[x for x in req if x.casefold() not in set(cf)]
    if missing:raise ValueError('Field Terrain Resource RAB is missing projected texture resources: '+', '.join(missing))
    return {'status':'PASS','entries':len(names),'required':req,'missing':[],'sha256':sha256_bytes(data),'bytes':len(data)}



def validate_projected_array_set(resources:dict[str,bytes])->dict:
    """Validate the bounded one-material projected-array ABI used by fmep_v0."""
    import field_texture_array as fta
    need=('color','color_lod','normal','normal_lod')
    if set(resources)!=set(need):raise ValueError(f'projected array set requires exactly {need}')
    info={k:fta.inspect_field_array(resources[k]) for k in need}
    c,cl,n,nl=info['color'],info['color_lod'],info['normal'],info['normal_lod']
    if (c.width,c.height,c.mips,c.dxgi)!=(2048,2048,12,fta.DXGI_BC1_UNORM_SRGB):raise ValueError('Field Terrain color array must be 2048x2048/12 BC1 UNORM')
    if (cl.width,cl.height,cl.mips,cl.dxgi)!=(512,512,10,fta.DXGI_BC1_UNORM_SRGB):raise ValueError('Field Terrain color LOD array must be 512x512/10 BC1 UNORM')
    if c.array_size!=cl.array_size or c.array_size<2:raise ValueError('Field Terrain color full/LOD array cardinality must match and be >=2 for cap1 profile')
    if (n.width,n.height,n.mips,n.dxgi)!=(2048,2048,12,fta.DXGI_BC3_UNORM):raise ValueError('bounded cap1 normal array must be 2048x2048/12 BC3')
    if (nl.width,nl.height,nl.mips,nl.dxgi)!=(128,128,8,fta.DXGI_BC3_UNORM):raise ValueError('bounded cap1 normal LOD array must be 128x128/8 BC3')
    if n.array_size!=nl.array_size or n.array_size<1:raise ValueError('Field Terrain normal full/LOD array cardinality must match and be >=1')
    return {'status':'PASS','color_slices':c.array_size,'normal_slices':n.array_size,'resources':{k:{**v.__dict__,'bytes':len(resources[k]),'sha256':sha256_bytes(resources[k])} for k,v in info.items()}}

def build_projected_resource_rab(resources:dict[str,bytes],stem:str)->tuple[bytes,dict]:
    """Build a source-owned four-entry FMEP RAB from explicit projected arrays.

    No native/map donor RAB is required.  SSA/RAB and CMPL are already closed
    infrastructure; this function only supplies Field Terrain resource identity.
    """
    s=normalize_stem(stem);vr=validate_projected_array_set(resources)
    types=['TEXTURE','HD-TEXTURE','MODEL']
    rows=[]
    for key,name,tidx,hd in [
        ('color_lod',s+'_color.lod.dds',0,0),('normal_lod',s+'_normal.lod.dds',0,0),
        ('color',s+'_color.dds',1,1),('normal',s+'_normal.dds',1,1)]:
        rows.append({'name':name,'tidx':tidx,'hd':hd,'blob':compress_literal(resources[key])})
    out=build_ssa(rows,272,types,preserve_order=True)
    check=validate_resource_rab(out,s)
    if check['entries']!=4:raise AssertionError(check)
    return out,{**check,'status':'PASS_SOURCE_PROJECTED_ARRAY_RAB','array_validation':vr}


def merge_mixed_field_resources(ordinary_rab:bytes,field_rab:bytes,field_stem:str)->tuple[bytes,dict]:
    """P1-03: combine authored MODEL/texture resources and Field arrays.

    Reuse the native-mixed SSA merger; do not duplicate its serializer. Check
    the Field's identity and source header metadata before combining. This
    does not qualify projected DDS content or the resulting game runtime.
    """
    field_check=validate_resource_rab(field_rab,field_stem)
    ordinary=parse_ssa_bytes(ordinary_rab);field=parse_ssa_bytes(field_rab)
    if ordinary['ver']!=field['ver'] or ordinary['types']!=field['types']:
        raise ValueError('mixed Field RAB SSA version/type table mismatch')
    def indexed(parsed,label):
        out={}
        for entry in parsed['entries']:
            key=entry['name'].casefold()
            if key in out:raise ValueError(f'mixed Field RAB duplicate {label} resource: {entry["name"]}')
            out[key]=entry
        return out
    authored_by=indexed(ordinary,'ordinary');field_by=indexed(field,'Field')
    for key in authored_by.keys()&field_by.keys():
        a=authored_by[key];f=field_by[key]
        if (a['blob'],a['tidx'],a['hd'])!=(f['blob'],f['tidx'],f['hd']):
            raise ValueError(f'mixed Field RAB resource collision with different bytes/type/HD: {a["name"]}')
    # Lazy dependency: the dedicated Field-only product must remain importable
    # without loading the separate native-reuse compiler.
    native_backend=BACKENDS/'native_reuse_v1'
    if str(native_backend) not in sys.path:sys.path.insert(0,str(native_backend))
    from mixed_scene import merge_rab
    merged,merge_report=merge_rab(ordinary_rab,field_rab)
    final=parse_ssa_bytes(merged);final_by=indexed(final,'merged')
    if set(final_by)!=set(authored_by)|set(field_by):
        raise ValueError('mixed Field RAB resource identity closure mismatch')
    for key,entry in authored_by.items():
        got=final_by[key]
        if (entry['blob'],entry['tidx'],entry['hd'])!=(got['blob'],got['tidx'],got['hd']):
            raise ValueError(f'mixed Field RAB ordinary source drift: {entry["name"]}')
    merged_field=validate_resource_rab(merged,field_stem)
    return merged,{'status':'PASS_OFFLINE_RAB_COMPOSITION_ONLY','field_required':field_check['required'],
                   'field_entries':len(field['entries']),'ordinary_entries':len(ordinary['entries']),
                   'merged_field_required':merged_field['required'],'sha256':sha256_bytes(merged),
                   'bytes':len(merged),'reuse':'native_reuse_v1.mixed_scene.merge_rab',
                   'merge':merge_report}


def fixed_point_loader_regression(profile_root:Path,sgott:Path|str)->dict:
    prof=Path(profile_root);mapb_base=(prof/'Map'/'mapb.bin').read_bytes();mapo_base=(prof/'Map'/'mapo.bin').read_bytes()
    sgo,srep=compile_fmep_profile_sgo(R2G_FIXED_STEM,sgott);ext=build_externals_sgo(R2G_FIXED_STEM)
    mb=build_mapb_fmep(mapb_base,R2G_FIXED_STEM,sgo,R2G_FIXED_POS,R2G_FIXED_ROT);mo=build_mapo_fmep(mapo_base,R2G_FIXED_SUPPORT_STEM);mac=build_mac_fmep(mb,ext,mo)
    checks={
        'profile_sgo':(len(sgo),sha256_bytes(sgo),R2G_EMBEDDED_SGO_BYTES,R2G_EMBEDDED_SGO_SHA256),
        'externals_sgo':(len(ext),sha256_bytes(ext),R2G_EXTERNALS_BYTES,R2G_EXTERNALS_SHA256),
        'mapb':(len(mb),sha256_bytes(mb),R2G_MAPB_BYTES,R2G_MAPB_SHA256),
        'mapo':(len(mo),sha256_bytes(mo),R2G_MAPO_BYTES,R2G_MAPO_SHA256),
        'mac':(len(mac),sha256_bytes(mac),R2G_MAC_BYTES,R2G_MAC_SHA256),
    }
    bad={k:v for k,v in checks.items() if (v[0],v[1])!=(v[2],v[3])}
    if bad:raise AssertionError(bad)
    return {'status':'PASS_EXACT_R2G_LOADER_FIXED_POINT','checks':{k:{'bytes':v[0],'sha256':v[1]} for k,v in checks.items()},'profile_sgo':srep}
