"""Source-only EDF5 -> EDF6 MAPO cache builder.

Preserves the EDF5 payload tables verbatim after the 0x58->0x60 header shift and
appends EDF6 +0x58 support caches plus +0x50 collision-piece separation graphs.
Collision geometry is normalized with the same source_collision module used by
MAD. Native EDF6 maps are not inputs to conversion.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import collections, math, re, struct, sys, hashlib, json

# Resolve persisted converter dependencies relative to this tool; never rely on
# ephemeral /mnt/data research paths.
_HERE=Path(__file__).resolve().parent
_MAD_DIR=_HERE.parent/'mad'
_NAV_DIR=_HERE.parent/'navmesh'
for _p in (_MAD_DIR,_NAV_DIR,_HERE):
    if str(_p) not in sys.path: sys.path.insert(0,str(_p))
from tagreader2015 import TagReader, load_mad_payload
from source_collision import list_child_items, normalize_primitive_item, NormalizedPrimitive

@dataclass(frozen=True)
class Piece:
    name: str
    prim: NormalizedPrimitive
    aabb: tuple[float,float,float,float,float,float]
    bound_radius: float

@dataclass(frozen=True)
class Group:
    name: str
    pieces: tuple[Piece,...]

@dataclass(frozen=True)
class PlacementBinding:
    t2_index: int
    groups: tuple[str,...]


def _ws(buf: bytes, a: int) -> str:
    if not (0 <= a < len(buf)): return ''
    e=a
    while e+1<len(buf) and buf[e:e+2] != b'\0\0': e+=2
    try: return buf[a:e].decode('utf-16-le')
    except UnicodeDecodeError: return ''

def _relstr(buf: bytes, field: int) -> str:
    if not (0 <= field <= len(buf)-4): return ''
    v=struct.unpack_from('<i',buf,field)[0]
    if v in (0,-1): return ''
    return _ws(buf,field+v)

def _expand_aabb(prim: NormalizedPrimitive):
    xs=[v[0] for v in prim.hull.vertices];ys=[v[1] for v in prim.hull.vertices];zs=[v[2] for v in prim.hull.vertices];r=float(prim.convex_radius)
    return (min(xs)-r,min(ys)-r,min(zs)-r,max(xs)+r,max(ys)+r,max(zs)+r)

def _bound_radius(a):
    return 0.5*math.sqrt((a[3]-a[0])**2+(a[4]-a[1])**2+(a[5]-a[2])**2)

def _read_e5_bodies(source_mad: str|Path):
    payload=load_mad_payload(Path(source_mad)); r=TagReader(payload)
    systems=[i for i,it in enumerate(r.items) if i and it.typ and it.typ.name=='hkpPhysicsSystem']
    if not systems: raise ValueError('EDF5 MAD has no hkpPhysicsSystem')
    rows=[]
    for si in systems:
        o=r.dataStart+r.items[si].offset
        arr=struct.unpack_from('<I',r.d,o)[0]
        if not arr: continue
        ai=r.items[arr]
        for j in range(ai.count):
            bi=struct.unpack_from('<I',r.d,r.dataStart+ai.offset+j*4)[0]
            bo=r.dataStart+r.items[bi].offset
            sh=struct.unpack_from('<I',r.d,bo+8)[0]
            ni=struct.unpack_from('<I',r.d,bo+36)[0]
            name=''
            if ni:
                it=r.items[ni]; raw=r.d[r.dataStart+it.offset:r.dataStart+it.offset+it.count]
                name=raw.split(b'\0',1)[0].decode('latin1','replace')
            rows.append((name,sh,bi))
    return r,rows

def extract_compact_groups(source_mad: str|Path) -> collections.OrderedDict[str,Group]:
    r,rows=_read_e5_bodies(source_mad)
    temp=collections.OrderedDict()
    for name,shape,_ in rows:
        if '_hk.' not in name or not shape or not r.items[shape].typ or r.items[shape].typ.name!='hkpListShape': continue
        gname=name.split('_hk.',1)[0]+'_hk'; suffix=name.split('.',1)[1] if '.' in name else name
        for child in list_child_items(r,shape):
            prim=normalize_primitive_item(r,child)
            a=_expand_aabb(prim)
            temp.setdefault(gname,[]).append(Piece(suffix,prim,a,_bound_radius(a)))
    return collections.OrderedDict((k,Group(k,tuple(v))) for k,v in temp.items())

def _mapb_header(mb: bytes):
    if len(mb)<0x28: raise ValueError('MAPB too short')
    return struct.unpack_from('<4I',mb,0x18)  # t1off,t1cnt,t2off,t2cnt

def _t1_name(mb: bytes, t1o: int, i: int): return _relstr(mb,t1o+i*56+12)

def derive_placement_bindings(source_mapb: bytes, source_mapo: bytes, groups: collections.OrderedDict[str,Group]):
    t1o,t1c,t2o,t2c=_mapb_header(source_mapb)
    o8,c8=struct.unpack_from('<2I',source_mapo,8); o20,c20=struct.unpack_from('<2I',source_mapo,0x20); o28,c28=struct.unpack_from('<2I',source_mapo,0x28)
    if c8!=t2c: raise ValueError(f'MAPO object count {c8} != MAPB T2 {t2c}')
    nexts=[x for x in (o28,o8,len(source_mapo)) if x>o20]
    span=min(nexts)-o20
    if c20<=0 or span%c20: raise ValueError('cannot infer MAPO slot stride')
    stride=span//c20
    if stride!=60: raise ValueError(f'unexpected EDF5 MAPO slot stride {stride}')
    names=[_t1_name(source_mapb,t1o,i) for i in range(t1c)]
    def parent(i):
        o=t2o+i*68; rel=struct.unpack_from('<i',source_mapb,o)[0]; a=o+rel
        if not(t1o<=a<t1o+t1c*56) or (a-t1o)%56: raise ValueError(f'T2[{i}] invalid parent')
        return (a-t1o)//56
    def slots(i):
        t=o8+i*28; rel,n=struct.unpack_from('<iI',source_mapo,t+4)
        if n==0:return []
        if rel==0:raise ValueError(f'object {i} has count {n} but null slot list')
        q=t+rel;out=[]
        for k in range(n):
            qq=q+4*k; rr=struct.unpack_from('<i',source_mapo,qq)[0]; a=qq+rr
            if not(o20<=a<o20+c20*stride) or (a-o20)%stride: raise ValueError(f'object {i} slot {k} target invalid')
            out.append((a-o20)//stride)
        return out
    def group_for(slot, t1_name):
        row=o20+slot*stride; s=_relstr(source_mapo,row+0x18).lower()
        if not s:return None
        cand=[g for g in groups if (g+'.hkt').lower().endswith(s)]
        stem=re.sub(r'\.(?:mdx|mosb|fmep|trb)$','',t1_name,flags=re.I)+'_hk'
        if stem in cand:return stem
        if len(cand)==1:return cand[0]
        raise ValueError(f'ambiguous compact collider slot {slot} {s!r} for {t1_name}: {cand}')
    result=[]; seen=[]
    for i in range(t2c):
        ti=parent(i); gs=[]
        for s in slots(i):
            g=group_for(s,names[ti])
            if g:
                gs.append(g)
                if g not in seen:seen.append(g)
        result.append(PlacementBinding(i,tuple(gs)))
    # append any unbound collision group deterministically to +58 later
    group_order=seen+[g for g in groups if g not in seen]
    return result,group_order,{'slot_stride':stride,'slot_count':c20,'object_count':c8,'bound_group_count':len(seen)}

# ----- SAT separation -----
def _norm(v):
    l=math.sqrt(v[0]*v[0]+v[1]*v[1]+v[2]*v[2])
    if l<1e-10:return None
    return (v[0]/l,v[1]/l,v[2]/l)
def _canon_axis(v):
    n=_norm(v)
    if n is None:return None
    k=max(range(3),key=lambda i:abs(n[i]))
    if n[k]<0:n=(-n[0],-n[1],-n[2])
    return tuple(round(x,9) for x in n)
def _edge_dirs(piece: Piece):
    # SAT needs geometric polyhedron edges, not triangulation diagonals between
    # coplanar faces.  Dropping those is mathematically equivalent and avoids
    # an O(Ea*Eb) explosion on Qhull-triangulated convexes.
    h=piece.prim.hull; seen=set();out=[];cursor=0
    for fi,f in enumerate(h.faces):
        ids=f.indices
        for k,a in enumerate(ids):
            b=ids[(k+1)%len(ids)]; key=(a,b) if a<b else (b,a)
            link=h.face_links[cursor]; cursor+=1
            if key in seen: continue
            seen.add(key)
            n1=h.faces[fi].normal; n2=h.faces[link.face_index].normal
            cr=(n1[1]*n2[2]-n1[2]*n2[1],n1[2]*n2[0]-n1[0]*n2[2],n1[0]*n2[1]-n1[1]*n2[0])
            if cr[0]*cr[0]+cr[1]*cr[1]+cr[2]*cr[2] <= 1e-16:
                continue
            va=h.vertices[a];vb=h.vertices[b]
            d=_norm((vb[0]-va[0],vb[1]-va[1],vb[2]-va[2]))
            if d:out.append(d)
    return out
def signed_separation(a: Piece,b: Piece) -> float:
    axes={}
    for p in (a,b):
        for pl in p.prim.hull.planes:
            q=_canon_axis(pl[:3])
            if q:axes[q]=q
    ea=_edge_dirs(a); eb=_edge_dirs(b)
    if ea and eb:
        try:
            import numpy as np
            A=np.asarray(ea,dtype=float);B=np.asarray(eb,dtype=float)
            C=np.cross(A[:,None,:],B[None,:,:]).reshape((-1,3))
            L=np.linalg.norm(C,axis=1);C=C[L>=1e-10];L=L[L>=1e-10]
            if len(C):
                C=C/L[:,None]
                k=np.argmax(np.abs(C),axis=1);sg=C[np.arange(len(C)),k]<0;C[sg]*=-1
                C=np.round(C,9)
                for row in np.unique(C,axis=0):
                    q=(float(row[0]),float(row[1]),float(row[2]));axes[q]=q
        except ImportError:
            for x in ea:
                for y in eb:
                    q=_canon_axis((x[1]*y[2]-x[2]*y[1],x[2]*y[0]-x[0]*y[2],x[0]*y[1]-x[1]*y[0]))
                    if q:axes[q]=q
    best=-float('inf')
    ra=float(a.prim.convex_radius); rb=float(b.prim.convex_radius)
    for n in axes.values():
        pa=[v[0]*n[0]+v[1]*n[1]+v[2]*n[2] for v in a.prim.hull.vertices]
        pb=[v[0]*n[0]+v[1]*n[1]+v[2]*n[2] for v in b.prim.hull.vertices]
        d=max((min(pb)-rb)-(max(pa)+ra),(min(pa)-ra)-(max(pb)+rb))
        if d>best:best=d
    if best == -float('inf'): raise ValueError('no SAT axes')
    return float(best)

def build_piece_graph(pieces: tuple[Piece,...]):
    rows=[[] for _ in pieces]
    for i in range(len(pieces)):
        for j in range(i+1,len(pieces)):
            d=signed_separation(pieces[i],pieces[j])
            if d < min(pieces[i].bound_radius,pieces[j].bound_radius):
                rows[i].append((float(d),j))
    # native ordering observed by increasing separation, then destination
    for row in rows: row.sort(key=lambda x:(x[0],x[1]))
    return tuple(tuple(x) for x in rows)

# ----- truncating binary16 used by MAPO support cache -----
def half_trunc(value: float) -> int:
    bits=struct.unpack('<I',struct.pack('<f',float(value)))[0]
    sign=(bits>>31)&1; exp=(bits>>23)&0xff; mant=bits&0x7fffff
    if exp==0xff:
        return (sign<<15)|0x7c00|(0x200 if mant else 0)
    e=exp-127+15
    if e>=31:return (sign<<15)|0x7c00
    if e<=0:
        if e < -10:return sign<<15
        m=mant|0x800000
        shift=(1-e)+13
        return (sign<<15)|((m>>shift)&0x3ff)
    return (sign<<15)|(e<<10)|(mant>>13)

def support_points(piece: Piece):
    axes=((-1.,0.,0.),(0.,-1.,0.),(0.,0.,-1.),(1.,0.,0.),(0.,1.,0.),(0.,0.,1.))
    out=[];verts=piece.prim.hull.vertices;r=float(piece.prim.convex_radius)
    for ax in axes:
        vals=[v[0]*ax[0]+v[1]*ax[1]+v[2]*ax[2] for v in verts]
        idx=max(range(len(vals)),key=lambda i:vals[i]);v=verts[idx]
        out.append((v[0]+r*ax[0],v[1]+r*ax[1],v[2]+r*ax[2],0.0))
    return tuple(out)
def support_block(piece: Piece):
    raw=bytearray()
    for v in support_points(piece): raw += struct.pack('<4H',*(half_trunc(x) for x in v))
    return bytes(raw)

# ----- binary emission -----
def shift_edf5_mapo_header(source: bytes) -> bytearray:
    if len(source)<0x58 or source[:4]!=b'MAPO':raise ValueError('not EDF5 MAPO')
    h5=list(struct.unpack_from('<22I',source,0)); h6=[0]*24
    h6[:20]=h5[:20]
    # absolute table offsets in the pre-existing payload move +8; counts/unknowns don't
    for ix in (2,4,8,10,12,14,16,18):
        if h6[ix]: h6[ix]+=8
    h6[20:24]=[0,0,0,0]
    return bytearray(struct.pack('<24I',*h6)+source[0x58:])

def _append_u16z(out: bytearray,s: str) -> int:
    p=len(out);out += s.encode('utf-16-le')+b'\0\0';return p

def _align(out: bytearray,n=4):
    while len(out)%n:out.append(0)

def append_t58(out: bytearray, groups: collections.OrderedDict[str,Group], order: list[str]):
    _align(out,4); base=len(out); count=len(order); out += b'\0'*(count*12)
    group_item_starts={}; item_positions=[]
    # contiguous item arrays by group
    for gname in order:
        g=groups[gname]; group_item_starts[gname]=len(out)
        for p in g.pieces:
            q=len(out); item_positions.append((q,gname,p));out += b'\0'*20
    # supports contiguous
    support_pos={}
    for q,gname,p in item_positions:
        support_pos[q]=len(out); out += support_block(p)
    # strings
    group_str={g:_append_u16z(out,g+'.hkt') for g in order}
    piece_str={}
    for q,gname,p in item_positions: piece_str[q]=_append_u16z(out,p.name)
    _align(out,4)
    # patch outer rows
    for i,gname in enumerate(order):
        ro=base+i*12; g=groups[gname]
        struct.pack_into('<iIi',out,ro,group_str[gname]-ro,len(g.pieces),group_item_starts[gname]-ro)
    for q,gname,p in item_positions:
        struct.pack_into('<IIIff',out,q,piece_str[q]-q,6,support_pos[q]-q,float(p.bound_radius),float(p.bound_radius))
    return base,count,{'groups':count,'pieces':len(item_positions)}

def append_t50(out: bytearray, bindings: list[PlacementBinding], groups: collections.OrderedDict[str,Group]):
    _align(out,4);base=len(out); out += b'\0'*(len(bindings)*12)
    # Cache graph per exact group tuple; concatenated slots can have cross-group edges.
    graph_cache={}; piece_cache={}
    def pieces_for(gs):
        if gs not in piece_cache: piece_cache[gs]=tuple(p for g in gs for p in groups[g].pieces)
        return piece_cache[gs]
    def graph_for(gs):
        if gs not in graph_cache:graph_cache[gs]=build_piece_graph(pieces_for(gs))
        return graph_cache[gs]
    substarts=[]; graphs=[]; sub_count=0
    for b in bindings:
        pieces=pieces_for(b.groups); gr=graph_for(b.groups) if pieces else tuple()
        substarts.append(len(out));graphs.append(gr);out += b'\0'*(len(pieces)*8);sub_count+=len(pieces)
    edge_count=0
    # Edges emitted per subrecord. Patch even zero-count ptr to current edge cursor.
    for bi,b in enumerate(bindings):
        gr=graphs[bi]; so=substarts[bi]
        for i,row in enumerate(gr):
            sr=so+i*8; ep=len(out);struct.pack_into('<Ii',out,sr,len(row),ep-sr)
            for d,j in row: out += struct.pack('<fI',float(d),j);edge_count+=1
    # decimal T2 strings
    strpos=[_append_u16z(out,str(i)) for i in range(len(bindings))]
    _align(out,4)
    for i,b in enumerate(bindings):
        ro=base+i*12; n=len(pieces_for(b.groups));struct.pack_into('<iiI',out,ro,strpos[i]-ro,substarts[i]-ro,n)
    return base,len(bindings),{'outer':len(bindings),'subrecords':sub_count,'edges':edge_count,'graph_variants':len(graph_cache)}

def build(source_mapo: bytes, source_mapb: bytes, source_mad: str|Path):
    groups=extract_compact_groups(source_mad)
    bindings,order,brep=derive_placement_bindings(source_mapb,source_mapo,groups)
    out=shift_edf5_mapo_header(source_mapo)
    original_shifted_len=len(out)
    p58,c58,r58=append_t58(out,groups,order)
    p50,c50,r50=append_t50(out,bindings,groups)
    struct.pack_into('<IIII',out,0x50,p50,c50,p58,c58)
    # conservation: old payload is byte-identical at +8
    if bytes(out[0x60:0x60+len(source_mapo)-0x58]) != source_mapo[0x58:]:
        raise AssertionError('legacy MAPO payload changed')
    rep={'source_size':len(source_mapo),'target_size':len(out),'sha256':hashlib.sha256(out).hexdigest(),
         'legacy_payload_bytes_preserved':len(source_mapo)-0x58,'legacy_payload_exact':True,
         'binding':brep,'t58':r58,'t50':r50,'group_order':order,
         'piece_population':sum(len(g.pieces) for g in groups.values()),'original_shifted_size':original_shifted_len}
    return bytes(out),rep

def main():
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument('source_mapo');ap.add_argument('source_mapb');ap.add_argument('source_mad');ap.add_argument('output');ap.add_argument('--report')
    a=ap.parse_args();data,rep=build(Path(a.source_mapo).read_bytes(),Path(a.source_mapb).read_bytes(),a.source_mad);Path(a.output).write_bytes(data)
    if a.report:Path(a.report).write_text(json.dumps(rep,indent=2),encoding='utf-8')
    print(json.dumps(rep,indent=2))
if __name__=='__main__':main()
