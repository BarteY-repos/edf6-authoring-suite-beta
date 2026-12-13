from __future__ import annotations
import base64,copy,hashlib,json,struct

def _canon_hash(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

def canonical_links(piece_count:int, links):
    if isinstance(piece_count,bool) or not isinstance(piece_count,int) or piece_count < 1:
        raise ValueError('piece_count must be positive integer')
    if not isinstance(links,list): raise ValueError('collapse_links must be a list')
    out=[]; seen=set()
    for ix,edge in enumerate(links):
        if not isinstance(edge,(list,tuple)) or len(edge)!=2: raise ValueError(f'link[{ix}] must be pair')
        a,b=edge
        if isinstance(a,bool) or isinstance(b,bool) or not isinstance(a,int) or not isinstance(b,int): raise ValueError(f'link[{ix}] indices must be integers')
        if not (0<=a<piece_count and 0<=b<piece_count): raise ValueError(f'link[{ix}] piece index OOB')
        if a==b: raise ValueError(f'link[{ix}] self-link rejected')
        pair=(min(a,b),max(a,b))
        if pair in seen: raise ValueError(f'link[{ix}] duplicate/reverse duplicate rejected')
        seen.add(pair);out.append(pair)
    out.sort()
    return out

def t50_from_links(piece_count:int,links,*,metadata_bits:int=0):
    if metadata_bits != 0:
        raise ValueError('R59 does not expose raw T50 scalar metadata; only hidden zero metadata is allowed before runtime discriminator')
    pairs=canonical_links(piece_count,links)
    rows=[[] for _ in range(piece_count)]
    for a,b in pairs: rows[a].append({'distance_bits':0,'destination':b})
    sem={'piece_count':piece_count,'rows':rows}
    return {**sem,'template_sha256':_canon_hash(sem),'r59_links':[list(x) for x in pairs],
            'r59_scalar_policy':'HIDDEN_ZERO_METADATA__R58_IDENTIFIED_CRASHMODEL_PATH_DOES_NOT_READ_EDGE_PLUS_0'}

def combine_one_piece_profiles(module_profiles:list[dict],group_id:str,links:list,*,profile_id:str|None=None)->dict:
    if not module_profiles: raise ValueError('collapse group requires at least one module')
    slots=[];groups=[]
    for i,p in enumerate(module_profiles):
        if len(p.get('slots') or [])!=1: raise ValueError(f'module[{i}] must have exactly one slot')
        if len(p.get('p58_groups') or [])!=1: raise ValueError(f'module[{i}] must have exactly one p58 group')
        if len(p['p58_groups'][0].get('pieces') or [])!=1: raise ValueError(f'module[{i}] must have exactly one p58 piece in bounded R59')
        slots.append(copy.deepcopy(p['slots'][0]));groups.append(copy.deepcopy(p['p58_groups'][0]))
    names=[g['name'].casefold() for g in groups]
    if len(names)!=len(set(names)): raise ValueError('collapse group p58 identities must be unique')
    root=copy.deepcopy(module_profiles[0])
    root['slots']=slots;root['p58_groups']=groups;root['t50']=t50_from_links(len(groups),links)
    root['profile_id']=profile_id or ('r59_collapse_'+hashlib.sha256(group_id.encode()).hexdigest()[:12])
    root['r59_collapse']={'group_id':group_id,'module_count':len(groups),'links':root['t50']['r59_links'],
                          'piece_order':'slot_order_then_p58_piece_order','mapper_semantics':'UNDIRECTED_COLLAPSE_LINK'}
    return root

def build_mapo_grouped(base:bytes,profiles:list[dict],nmt)->tuple[bytes,dict]:
    u32=lambda o:struct.unpack_from('<I',base,o)[0]; i32=lambda o:struct.unpack_from('<i',base,o)[0]
    objo,objc=u32(8),u32(12);sloto,slotc=u32(0x20),u32(0x24);refo,refc=u32(0x28),u32(0x2c);stro=u32(0x48)
    if (objc,slotc,refc)!=(3,3,3):raise ValueError('R59 expects canonical clean 3/3/3 MAPO shell')
    stride=(refo-sloto)//slotc
    if stride!=60:raise ValueError('base MAPO slot stride !=60')
    pslots=[s for p in profiles for s in p['slots']]
    M=3+len(pslots);N=3+len(profiles);gap=base[objo+objc*28:stro]
    new_refo=sloto+M*60; new_objo=new_refo+M*4; new_stro=new_objo+N*28+len(gap)
    def ws16(d,o):
        e=o
        while e+1<len(d) and d[e:e+2]!=b'\0\0':e+=2
        if e+1>=len(d):raise ValueError('unterminated UTF16')
        return d[o:e].decode('utf-16le','replace')
    def rel_full(d,f):
        v=struct.unpack_from('<i',d,f)[0]
        if v in (0,-1):return None
        target=f+v;p=target
        while p>=2 and d[p-2:p]!=b'\0\0':p-=2
        return {'full':ws16(d,p),'delta_chars':(target-p)//2}
    base_sp=[]
    for i in range(3):
        ro=sloto+i*60;base_sp.append({k:rel_full(base,ro+x) for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb'))})
    flat_sp=base_sp+[s['strings'] for s in pslots]
    strings=bytearray();spos={}
    for sp in flat_sp:
        for rec in sp.values():
            if rec and rec['full'] not in spos:
                spos[rec['full']]=new_stro+len(strings);strings.extend((rec['full']+'\0').encode('utf-16le'))
    bv=struct.unpack_from('<i',base,sloto+0x0c)[0]
    if bv in (0,-1):raise ValueError('base shared descriptor null')
    base_shared=sloto+0x0c+bv
    slots=bytearray(); slotrep=[]
    for si in range(M):
        gb=sloto+si*60
        if si<3:
            row=bytearray(base[sloto+si*60:sloto+(si+1)*60]);sp=flat_sp[si];policy='AUTHORED_BASE_SHARED_DESCRIPTOR';struct.pack_into('<i',row,0x0c,base_shared-(gb+0x0c))
        else:
            s=pslots[si-3]; row=bytearray(base64.b64decode(s['raw_row_b64'])); sp=s['strings']; policy='AUTHORED_DESTRUCTIBLE_SELF_SLOT_DESCRIPTOR'
            struct.pack_into('<i',row,0x0c,gb-(gb+0x0c))
        for x,k in ((4,'hkt'),(0x14,'hk_mdb'),(0x18,'hk_hkt'),(0x20,'mdb')):
            rec=sp.get(k)
            struct.pack_into('<i',row,x,0 if not rec else (spos[rec['full']]+2*int(rec.get('delta_chars',0)))-(gb+x))
        slots+=row;slotrep.append({'index':si,'policy':policy})
    refs=bytearray(); profile_ref_starts=[]; flat_index=0
    for si in range(3):
        q=new_refo+len(refs);refs+=struct.pack('<i',(sloto+si*60)-q)
    for p in profiles:
        profile_ref_starts.append(new_refo+len(refs))
        for _s in p['slots']:
            si=3+flat_index; q=new_refo+len(refs);refs+=struct.pack('<i',(sloto+si*60)-q);flat_index+=1
    objects=bytearray()
    for i in range(3):
        row=bytearray(base[objo+i*28:objo+i*28+28]);gb=new_objo+len(objects);struct.pack_into('<iI',row,4,(new_refo+i*4)-gb,1);objects+=row
    for k,p in enumerate(profiles):
        row=bytearray(base[objo:objo+28]);gb=new_objo+len(objects);struct.pack_into('<iI',row,4,profile_ref_starts[k]-gb,len(p['slots']));objects+=row
    out=bytearray(base[:sloto]+slots+refs+objects+gap+strings)
    groups=[];seen=set()
    for p in profiles:
        for g in p['p58_groups']:
            key=g['name'].casefold()
            if key in seen:raise ValueError('duplicate p58 group')
            seen.add(key);groups.append(g)
    p58,c58,r58=nmt.append_p58_templates(out,groups)
    t50=[nmt.parse_t50_template(base,i) for i in range(3)]+[p['t50'] for p in profiles]
    p50,c50,r50=nmt.append_t50_templates(out,t50)
    struct.pack_into('<II',out,8,new_objo,N);struct.pack_into('<II',out,0x20,sloto,M);struct.pack_into('<II',out,0x28,new_refo,M);struct.pack_into('<II',out,0x48,new_stro,len(strings)//2);struct.pack_into('<IIII',out,0x50,p50,c50,p58,c58)
    return bytes(out),{'slots':M,'objects':N,'profile_slot_counts':[len(p['slots']) for p in profiles],'p58':r58,'p50':r50,'slot_profiles':slotrep,'sha256':hashlib.sha256(out).hexdigest(),'bytes':len(out)}
