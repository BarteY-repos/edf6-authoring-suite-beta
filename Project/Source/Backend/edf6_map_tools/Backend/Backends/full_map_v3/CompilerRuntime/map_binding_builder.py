from pathlib import Path
import struct, hashlib, json, sys
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE/'deps'),str(HERE)]
import mac_tool, mapo_source_only_frozen as mapogen, marc_tool
BASE_T1=27; BASE_T2=35; BASE_SLOT=33
DEFAULT_DONOR_MODEL='sk_base508exit01.mdx'

def u32(b,o): return struct.unpack_from('<I',b,o)[0]
def i32(b,o): return struct.unpack_from('<i',b,o)[0]
def sent(v): return v in (0,-1)
def sha(b): return hashlib.sha256(b).hexdigest()

def extend_source_mapb(b:bytes,specs,old_model=DEFAULT_DONOR_MODEL):
    n=len(specs); assert n>=1
    assert b[:4]==b'MAPB' and u32(b,4)==2
    str_o,str_c=u32(b,8),u32(b,0xc); t1o,t1c,t2o,t2c=struct.unpack_from('<4I',b,0x18)
    assert t1c==40 and t2c==1143 and t2o==t1o+t1c*56
    t1s,t2s=56,68; old_t2_end=t2o+t2c*t2s; assert str_o+str_c*2==len(b)
    starts=[]
    for j in range(t1c):
        o=t1o+j*t1s; v=i32(b,o+4)
        if not sent(v): starts.append(o+4+v)
    starts=sorted(set(starts)); bs=t1o+BASE_T1*t1s+4+i32(b,t1o+BASE_T1*t1s+4); be=min(x for x in starts if x>bs)
    base_sgo=b[bs:be]; old=old_model.encode('utf-16le')
    sgos=[]
    for sp in specs:
        new=sp['model'].encode('utf-16le');
        if len(new)!=len(old): raise ValueError(f"model identity must be {len(old)//2} UTF-16 code units including .mdx; got {sp['model']!r}")
        sgo=bytearray(base_sgo); hits=[];p=0
        while True:
            k=sgo.find(old,p)
            if k<0: break
            hits.append(k);p=k+2
        assert hits==[0x6b8],hits; sgo[hits[0]:hits[0]+len(old)]=new; sgos.append(bytes(sgo))
    sgo_len=len(base_sgo); assert all(len(x)==sgo_len for x in sgos)
    delta=n*(t1s+t2s); new_t2o=t1o+(t1c+n)*t1s
    def move1(a): return a+delta if a>=old_t2_end else a
    hdr=bytearray(b[:t1o]); struct.pack_into('<I',hdr,0x1c,t1c+n); struct.pack_into('<I',hdr,0x20,new_t2o); struct.pack_into('<I',hdr,0x24,t2c+n)
    for off in (0x08,0x10,0x78,0x7c):
        v=u32(b,off)
        if v: struct.pack_into('<I',hdr,off,move1(v))
    for off in (0x70,0x88):
        v=i32(b,off)
        if not sent(v): struct.pack_into('<i',hdr,off,move1(off+v)-off)
    ptr_fields=(0x04,0x0c,0x14,0x20,0x28)
    nt1=bytearray()
    for j in range(t1c):
        oo=t1o+j*t1s; row=bytearray(b[oo:oo+t1s])
        for f in ptr_fields:
            v=i32(b,oo+f)
            if not sent(v): struct.pack_into('<i',row,f,move1(oo+f+v)-(oo+f))
        nt1+=row
    for _ in specs:
        custom=bytearray(b[t1o+BASE_T1*t1s:t1o+(BASE_T1+1)*t1s])
        for f in ptr_fields: struct.pack_into('<i',custom,f,0)
        nt1+=custom
    nt2=bytearray()
    for j in range(t2c):
        oo=t2o+j*t2s; no=new_t2o+j*t2s; row=bytearray(b[oo:oo+t2s]); pa=oo+i32(b,oo)
        pi=(pa-t1o)//t1s; assert t1o+pi*t1s==pa and 0<=pi<t1c
        struct.pack_into('<i',row,0,t1o+pi*t1s-no); nt2+=row
    for k,sp in enumerate(specs):
        bo=t2o+BASE_T2*t2s; no=new_t2o+(t2c+k)*t2s; crow=bytearray(b[bo:bo+t2s])
        pos=tuple(float(x) for x in sp['pos'])
        rot=tuple(float(x) for x in sp.get('rot',(0.0,0.0,0.0)))
        if len(pos)!=3 or len(rot)!=3 or not all(__import__('math').isfinite(x) for x in (*pos,*rot)):
            raise ValueError(f'invalid transform for {sp.get("stem",sp.get("model",k))!r}')
        struct.pack_into('<i',crow,0,t1o+(t1c+k)*t1s-no)
        struct.pack_into('<3f',crow,4,*pos)
        # MAPB T2 native/source census: +0x10/+0x14/+0x18 are Euler XYZ degrees.
        # EDF5->EDF6 structural conversion preserves them at the same offsets.
        struct.pack_into('<3f',crow,16,*rot)
        nt2+=crow
    out=bytearray(hdr+nt1+nt2+b[old_t2_end:]); assert len(out)==len(b)+delta
    pre_str=str_o+delta; assert u32(out,8)==pre_str
    sgo_offsets=[]
    for sgo in sgos:
        sgo_offsets.append(pre_str); out[pre_str:pre_str]=sgo; pre_str += sgo_len
    total_sgo=n*sgo_len; final_str=str_o+delta+total_sgo; struct.pack_into('<I',out,8,final_str)
    insert_base=str_o+delta
    def final_old(a):
        a=move1(a)
        if a>=insert_base: a+=total_sgo
        return a
    for j in range(t1c):
        oo=t1o+j*t1s
        for f in ptr_fields:
            v=i32(b,oo+f)
            if not sent(v): struct.pack_into('<i',out,oo+f,final_old(oo+f+v)-(oo+f))
    for off in (0x70,0x88):
        v=i32(b,off)
        if not sent(v): struct.pack_into('<i',out,off,final_old(off+v)-off)
    p3=move1(u32(b,0x78)); rel1=i32(out,p3);c31=u32(out,p3+4);rel2=i32(out,p3+8);c32=u32(out,p3+0xc);t32=p3+rel2;assert (c31,c32)==(105,13)
    for j in range(c32):
        q=t32+j*12; v=i32(out,q); a=q+v; assert insert_base<=a<insert_base+str_c*2; struct.pack_into('<i',out,q,v+total_sgo)
    p4=move1(u32(b,0x7c));c41=u32(out,p4+4);t42=p4+i32(out,p4+0x10);c42=u32(out,p4+0x14);assert (c41,c42)==(105,1)
    for j in range(c42): q=t42+j*4; struct.pack_into('<i',out,q,i32(out,q)+total_sgo)
    model_abs=[]
    for sp in specs:
        model_abs.append(len(out)); out+=sp['model'].encode('utf-16le')+b'\0\0'
    added_units=sum(len(sp['model'])+1 for sp in specs); struct.pack_into('<I',out,0xc,str_c+added_units)
    for k,sp in enumerate(specs):
        co=t1o+(t1c+k)*t1s; struct.pack_into('<i',out,co+4,sgo_offsets[k]-(co+4)); struct.pack_into('<i',out,co+0xc,model_abs[k]-(co+0xc)); assert all(i32(out,co+f) in (0,-1) for f in (0x14,0x20,0x28))
    assert u32(out,8)+u32(out,0xc)*2==len(out)
    return bytes(out)

def extend_source_mapo(mo:bytes,specs):
    n=len(specs); o8,c8=struct.unpack_from('<II',mo,8);o20,c20=struct.unpack_from('<II',mo,0x20);o28,c28=struct.unpack_from('<II',mo,0x28);o48,c48=struct.unpack_from('<II',mo,0x48)
    assert (c8,c20,c28)==(1143,932,932); obj_end=o8+c8*28; opaque_gap=mo[obj_end:o48]; assert 0<=len(opaque_gap)<=0x100
    SLOT,REF,OBJ=60,4,28; new_o28=o28+n*SLOT;new_o8=o8+n*(SLOT+REF);new_o48=o48+n*(SLOT+REF+OBJ)
    def move(a):
        if a<o28:return a
        if a<o8:return a+n*SLOT
        if a<o48:return a+n*(SLOT+REF)
        return a+n*(SLOT+REF+OBJ)
    hdr=bytearray(mo[:o20]);struct.pack_into('<II',hdr,0x20,o20,c20+n);struct.pack_into('<II',hdr,0x28,new_o28,c28+n);struct.pack_into('<II',hdr,8,new_o8,c8+n);struct.pack_into('<II',hdr,0x48,new_o48,c48)
    slots=bytearray()
    for j in range(c20):
        oo=o20+j*SLOT;row=bytearray(mo[oo:oo+SLOT])
        for f in range(4,SLOT,4):
            v=i32(mo,oo+f)
            if sent(v):continue
            a=oo+f+v
            if 0<=a<len(mo):
                na=move(a)
                if na!=a:struct.pack_into('<i',row,f,na-(oo+f))
        slots+=row
    base_slot_off=o20+BASE_SLOT*SLOT; shared_off,shared_count=struct.unpack_from('<II',mo,0x30);assert shared_count==2
    assert base_slot_off+i32(mo,base_slot_off+0xc)==shared_off
    custom_slot_offs=[]
    for k,_ in enumerate(specs):
        co=o20+(c20+k)*SLOT; row=bytearray(mo[base_slot_off:base_slot_off+SLOT]); struct.pack_into('<i',row,0xc,shared_off-co); slots+=row; custom_slot_offs.append(co)
    refs=bytearray()
    for j in range(c28):
        oo=o28+j*REF;no=new_o28+j*REF;v=i32(mo,oo);a=oo+v;assert o20<=a<o28 and (a-o20)%SLOT==0;refs+=struct.pack('<i',move(a)-no)
    custom_ref_offs=[]
    for k,co in enumerate(custom_slot_offs):
        ro=new_o28+(c28+k)*REF; refs+=struct.pack('<i',co-ro); custom_ref_offs.append(ro)
    objs=bytearray()
    for j in range(c8):
        oo=o8+j*OBJ;no=new_o8+j*OBJ;row=bytearray(mo[oo:oo+OBJ]);rel,c=struct.unpack_from('<iI',mo,oo+4)
        if c:
            a=oo+rel;assert o28<=a<o8 and (a-o28)%REF==0;struct.pack_into('<i',row,4,move(a)-no)
        objs+=row
    base_obj=mo[o8+BASE_T2*OBJ:o8+(BASE_T2+1)*OBJ]
    for k,ro in enumerate(custom_ref_offs):
        oo=new_o8+(c8+k)*OBJ; row=bytearray(base_obj);struct.pack_into('<i',row,4,ro-oo);struct.pack_into('<I',row,8,1);objs+=row
    old_strings=mo[o48:];out=bytearray(hdr+slots+refs+objs+opaque_gap+old_strings);assert len(out)==new_o48+c48*2
    string_starts=[]
    for sp in specs:
        d={}
        for key,s in [('hkt',sp['stem']+'.hkt'),('mdb',sp['stem']+'.mdb'),('hk_mdb',sp['stem']+'_hk.mdb')]: d[key]=len(out); out+=s.encode('utf-16le')+b'\0\0'
        string_starts.append(d)
    added_units=(len(out)-(new_o48+c48*2))//2;struct.pack_into('<I',out,0x4c,c48+added_units);assert new_o48+u32(out,0x4c)*2==len(out)
    bo=o20+BASE_SLOT*SLOT
    def find_full_start(target):
        p=target
        while p>=o48+2 and mo[p-2:p]!=b'\0\0':p-=2
        return p
    deltas={}
    for f,key in [(4,'hkt'),(0x20,'mdb'),(0x14,'hk_mdb')]:
        target=bo+f+i32(mo,bo+f);deltas[key]=(target-find_full_start(target))//2
    assert (deltas['hkt'],deltas['mdb'],deltas['hk_mdb'])==(2,16,10),deltas
    for k,co in enumerate(custom_slot_offs):
        for f,key in [(4,'hkt'),(0x20,'mdb'),(0x14,'hk_mdb')]:
            target=string_starts[k][key]+deltas[key]*2;struct.pack_into('<i',out,co+f,target-(co+f))
    return bytes(out)

def build(specs,outdir:Path,src_mapb:Path,src_mapo:Path,src_mad:Path,base_mac:Path,old_model=DEFAULT_DONOR_MODEL):
    outdir.mkdir(parents=True,exist_ok=True)
    mb5=extend_source_mapb(src_mapb.read_bytes(),specs,old_model); mo5=extend_source_mapo(src_mapo.read_bytes(),specs)
    assert struct.unpack_from('<I',mb5,0x24)[0]==struct.unpack_from('<I',mo5,0x0c)[0]==1143+len(specs)
    mb6=mac_tool.convert_mapb_structural(mb5); mb6,_=mac_tool.patch_t1_class_by_model(mb6,old_model,6)
    for sp in specs: mb6,_=mac_tool.patch_t1_class_by_model(mb6,sp['model'],6)
    mo6,mrep=mapogen.build(mo5,mb5,src_mad)
    _,blocks=marc_tool.parse_marc(base_mac.read_bytes());nblocks=[]
    for b in blocks:
        if b.name=='map.mapb': b=marc_tool.MarcBlock(b.name,mb6,b.u1,b.u2,b.u3)
        elif b.name=='map.mapo': b=marc_tool.MarcBlock(b.name,mo6,b.u1,b.u2,b.u3)
        nblocks.append(b)
    mac=marc_tool.build_marc(nblocks)
    (outdir/'map.mapb').write_bytes(mb6);(outdir/'map.mapo').write_bytes(mo6);(outdir/'IG_DESERT508.MAC').write_bytes(mac)
    return mb6,mo6,mac,{'specs':specs,'mapb':{'bytes':len(mb6),'sha256':sha(mb6),'t1':40+len(specs),'t2':1143+len(specs)},'mapo':{'bytes':len(mo6),'sha256':sha(mo6),'slots':932+len(specs),'objects':1143+len(specs)},'mac':{'bytes':len(mac),'sha256':sha(mac)},'mapo_report':mrep}
