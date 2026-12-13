#!/usr/bin/env python3
from __future__ import annotations
"""Independent classic-SGO migration helpers for EDF map resources.

Includes semantic CrashType normalization for MAPB-linked prop SGOs and the
source-only TRB rules[0] schema migration measured across paired EDF5/EDF6
tree resources.

No native EDF6 payload is required at conversion time. The rewrite is driven by
variable names and the source SGO's own pointer graph. Native paired files are
used only by regression tests.
"""
from dataclasses import dataclass
import struct

SGO_MAGIC=b'SGO\0'

def u32(d,o): return struct.unpack_from('<I',d,o)[0]
def i32(d,o): return struct.unpack_from('<i',d,o)[0]
def utf16z(d,o,limit=None):
    if not 0<=o<len(d): raise ValueError(f'UTF16 target OOB {o:#x}')
    lim=min(len(d),limit if limit is not None else len(d)); e=o
    while e+1<lim and d[e:e+2]!=b'\0\0': e+=2
    if e+1>=lim: raise ValueError(f'unterminated UTF16 {o:#x}')
    return d[o:e].decode('utf-16le','strict')
def align4(n): return (n+3)&~3

@dataclass(frozen=True)
class SgoNode:
    index:int; offset:int; type:int; size:int; raw:int; name:str|None
@dataclass(frozen=True)
class SgoNameRow:
    position:int; offset:int; relative_name:int; index:int; name_offset:int; name:str
@dataclass
class ParsedSgo:
    data:bytes; version:int; num_vars:int; var_offset:int; num_names:int; names_offset:int
    string_count:int; strings_offset:int; nodes:list[SgoNode]; names:list[SgoNameRow]; extent:int

    def node(self,name:str)->SgoNode|None:
        return next((n for n in self.nodes if n.name==name),None)

    def value(self,n:SgoNode):
        if n.type==1: return struct.unpack('<i',struct.pack('<I',n.raw))[0]
        if n.type==2: return struct.unpack('<f',struct.pack('<I',n.raw))[0]
        if n.type==3:
            rel=struct.unpack('<i',struct.pack('<I',n.raw))[0]
            return utf16z(self.data,n.offset+rel)
        return n.raw

    def semantic_rows(self):
        return [(n.name,n.type,n.size,self.value(n)) for n in self.nodes]


def parse_sgo(data:bytes)->ParsedSgo:
    if len(data)<32 or data[:4]!=SGO_MAGIC: raise ValueError('not SGO')
    _,ver,nv,vo,nn,no,sc,so=struct.unpack_from('<8I',data,0)
    if vo<32 or vo+nv*12>len(data): raise ValueError('SGO variable table OOB')
    if no<vo+nv*12 or no+nn*8>len(data): raise ValueError('SGO name/index table OOB')
    names=[]; byidx={}; maxend=max(32,vo+nv*12,no+nn*8,so)
    for j in range(nn):
        ro=no+j*8; rel,idx=struct.unpack_from('<iI',data,ro); target=ro+rel
        name=utf16z(data,target)
        row=SgoNameRow(j,ro,rel,idx,target,name); names.append(row)
        if idx<nv: byidx[idx]=name
        maxend=max(maxend,target+(len(name)+1)*2)
    nodes=[]
    for idx in range(nv):
        o=vo+idx*12; typ,size,raw=struct.unpack_from('<III',data,o)
        node=SgoNode(idx,o,typ,size,raw,byidx.get(idx)); nodes.append(node)
        if typ==3:
            rel=struct.unpack('<i',struct.pack('<I',raw))[0]; target=o+rel
            value=utf16z(data,target)
            maxend=max(maxend,target+(len(value)+1)*2)
    return ParsedSgo(data,ver,nv,vo,nn,no,sc,so,nodes,names,align4(maxend))


def crash_type_state(sgo:ParsedSgo)->str:
    ct=sgo.node('CrashType'); cs=sgo.node('CrashSoundType'); ds=sgo.node('DamageSoundType')
    if ct:
        if ct.type==1 and ct.size==4 and sgo.value(ct)==0 and cs and ds and ct.index==cs.index+1 and ds.index==ct.index+1:
            return 'present-zero-canonical'
        return 'present-noncanonical'
    if cs and ds and ds.index==cs.index+1:
        return 'eligible-missing'
    return 'not-applicable'


def insert_crash_type_zero(data:bytes)->bytes:
    """Normalize one eligible SGO to explicit CrashType=int32(0).

    Three source-relative insertions are made: 12-byte node, 8-byte name/index
    row, and UTF-16 ``CrashType\0``. All existing SGO relative pointers are
    recomputed from old absolute semantic targets; no fixed numeric index is used.
    """
    s=parse_sgo(data)
    state=crash_type_state(s)
    if state=='present-zero-canonical': return data[:s.extent]
    if state!='eligible-missing': raise ValueError(f'SGO not eligible: {state}')
    cs=s.node('CrashSoundType'); ds=s.node('DamageSoundType')
    assert cs and ds
    insert_index=ds.index
    damage_meta=next((r for r in s.names if r.index==ds.index and r.name=='DamageSoundType'),None)
    if damage_meta is None: raise ValueError('DamageSoundType name/index row missing')
    p_node=ds.offset; p_meta=damage_meta.offset; p_name=damage_meta.name_offset
    if not (s.var_offset<=p_node<=s.names_offset<=p_meta<s.strings_offset<=p_name<s.extent):
        raise ValueError('unexpected SGO section ordering')
    inserts=[(p_node,12),(p_meta,8),(p_name,20)]
    def shift_old(pos): return sum(sz for p,sz in inserts if p<=pos)
    def reloc_old(pos): return pos+shift_old(pos)
    def shift_before(pos): return sum(sz for p,sz in inserts if p<pos)
    new_node=p_node+shift_before(p_node)
    new_meta=p_meta+shift_before(p_meta)
    new_name=p_name+shift_before(p_name)

    src=data[:s.extent]
    insertion_bytes={
        p_node: struct.pack('<III',1,4,0),
        p_meta: b'\0'*8,
        p_name: 'CrashType'.encode('utf-16le')+b'\0\0',
    }
    out=bytearray(); cur=0
    for p,_ in inserts:
        out+=src[cur:p]; out+=insertion_bytes[p]; cur=p
    out+=src[cur:]

    struct.pack_into('<I',out,8,s.num_vars+1)
    struct.pack_into('<I',out,16,s.num_names+1)
    struct.pack_into('<I',out,20,reloc_old(s.names_offset))
    struct.pack_into('<I',out,28,reloc_old(s.strings_offset) if s.strings_offset else 0)

    # Existing variables. String/value pointers are relative to node start.
    for n in s.nodes:
        nn=reloc_old(n.offset); raw=n.raw
        if n.type==3:
            old_rel=struct.unpack('<i',struct.pack('<I',n.raw))[0]
            target=n.offset+old_rel
            raw=(reloc_old(target)-nn)&0xffffffff
        struct.pack_into('<III',out,nn,n.type,n.size,raw)
    struct.pack_into('<III',out,new_node,1,4,0)

    # Existing names. Name pointers are relative to the beginning of each 8-byte row.
    for r in s.names:
        nr=reloc_old(r.offset); nt=reloc_old(r.name_offset)
        ni=r.index+(1 if r.index>=insert_index else 0)
        struct.pack_into('<iI',out,nr,nt-nr,ni)
    struct.pack_into('<iI',out,new_meta,new_name-new_meta,insert_index)

    # Self-validate the semantic boundary.
    check=parse_sgo(bytes(out))
    if crash_type_state(check)!='present-zero-canonical': raise AssertionError('post-rewrite SGO invalid')
    return bytes(out)


def mapb_profile(mb:bytes):
    if len(mb)<0x90 or mb[:4]!=b'MAPB':raise ValueError('not MAPB')
    t1o,t1c,t2o=u32(mb,0x18),u32(mb,0x1c),u32(mb,0x20)
    delta=t2o-t1o
    if t1c and delta==t1c*56:return 56,68
    if t1c and delta==t1c*60:return 60,72
    raise ValueError('ambiguous MAPB T1/T2 layout')


def t1_records(mb:bytes):
    t1s,_=mapb_profile(mb);t1o,t1c=u32(mb,0x18),u32(mb,0x1c)
    out=[]
    for i in range(t1c):
        eo=t1o+i*t1s; vals=struct.unpack_from('<%di'%(t1s//4),mb,eo)
        so=None
        if vals[1] not in (0,-1):
            p=eo+4+vals[1]
            if mb[p:p+4]==SGO_MAGIC:so=p
        model=''
        if vals[3] not in (0,-1): model=utf16z(mb,eo+12+vals[3])
        out.append((i,eo,vals,model,so))
    return out


def normalize_mapb_crash_type(mb:bytes, *, policy='normalize-all-eligible'):
    """Rewrite T1-linked SGOs in-place with global MAPB relocation.

    policy:
      normalize-all-eligible: explicit CrashType=0 for every semantic
        CrashSoundType -> DamageSoundType boundary that lacks it.
      preserve: no changes (useful for comparison).
    """
    if policy not in {'normalize-all-eligible','preserve'}:raise ValueError(policy)
    if policy=='preserve': return mb,{'upgraded':0,'eligible':0,'policy':policy,'entries':[]}
    t1s,_=mapb_profile(mb); recs=t1_records(mb)
    starts=sorted(set(so for *_,so in recs if so is not None))
    replacements=[]; reports=[]
    for so in starts:
        s=parse_sgo(mb[so:])
        state=crash_type_state(s)
        entry={'old_offset':so,'old_vars':s.num_vars,'state':state}
        if state=='eligible-missing':
            nb=insert_crash_type_zero(mb[so:])
            replacements.append((so,so+s.extent,nb))
            entry.update({'new_vars':s.num_vars+1,'delta':len(nb)-s.extent})
        else: entry.update({'new_vars':s.num_vars,'delta':0})
        reports.append(entry)
    if not replacements:
        return mb,{'upgraded':0,'eligible':0,'policy':policy,'entries':reports}
    # Replacements are non-overlapping logical SGO extents.
    for (a,b,_),(c,d,_) in zip(replacements,replacements[1:]):
        if b>c: raise ValueError('overlapping SGO extents')
    def delta_before(pos):
        # old byte at replacement start belongs after new expansion when mapping
        # generic old content, but callers targeting SGO start need new_start().
        return sum(len(nb)-(b-a) for a,b,nb in replacements if b<=pos)
    def relocate_external(pos):
        # External documented targets should not point into the middle of a rewritten SGO.
        for a,b,nb in replacements:
            if a<pos<b: raise ValueError(f'external target enters rewritten SGO {pos:#x}')
            if pos==a: return a+sum(len(n2)-(b2-a2) for a2,b2,n2 in replacements if b2<=a)
        return pos+delta_before(pos)
    out=bytearray();cur=0
    for a,b,nb in replacements:
        out+=mb[cur:a];out+=nb;cur=b
    out+=mb[cur:]

    # Rebase documented absolute MAPB header targets.
    for off in (0x08,0x10,0x78,0x7c):
        if off+4<=len(mb):
            v=u32(mb,off)
            if v: struct.pack_into('<I',out,off,relocate_external(v))
    # Rebase documented header-relative SGO pointers.
    for off in (0x70,0x88):
        if off+4<=len(mb):
            v=i32(mb,off)
            if v not in (0,-1):struct.pack_into('<i',out,off,relocate_external(off+v)-off)
    # T1 pointer-bearing fields. T1 table itself precedes all observed SGO pool insertions.
    fields=(0x04,0x0c,0x14,0x24,0x2c) if t1s==60 else (0x04,0x0c,0x14,0x20,0x28)
    for _,eo,vals,model,so in recs:
        for foff in fields:
            if foff>=t1s:continue
            v=i32(mb,eo+foff)
            if v in (0,-1):continue
            target=eo+foff+v
            struct.pack_into('<i',out,eo+foff,relocate_external(target)-(eo+foff))
    # Validate all T1 SGO references and canonical state in the result.
    post=t1_records(bytes(out)); post_states=[]
    for i,eo,vals,model,so in post:
        if so is None:continue
        s=parse_sgo(out[so:]);post_states.append((model,crash_type_state(s)))
    upgraded=sum(1 for e in reports if e['delta'])
    return bytes(out),{'upgraded':upgraded,'eligible':upgraded,'policy':policy,'delta':len(out)-len(mb),'entries':reports,'post_states':post_states}

# ---------------------------------------------------------------------------
# Classic TRB SGO schema migration (EDF5 -> EDF6)
# ---------------------------------------------------------------------------
def _collect_reachable_sgo_nodes(data: bytes, root_offsets: list[int]) -> list[int]:
    """Return reachable classic-SGO node offsets without decoding semantics.

    Classic SGO pointer nodes (type 0) point, relative to their own 12-byte
    record, at an array of ``size`` child nodes.  String nodes (type 3) are
    leaves.  This is deliberately limited to the classic SGO node grammar and
    does not interpret the application-level meaning of TRB rules.
    """
    seen=set(); stack=list(root_offsets)
    while stack:
        o=stack.pop()
        if o in seen: continue
        if not (0 <= o <= len(data)-12): raise ValueError(f'SGO node OOB {o:#x}')
        seen.add(o)
        typ,size,raw=struct.unpack_from('<III',data,o)
        if typ==0:
            rel=struct.unpack('<i',struct.pack('<I',raw))[0]
            target=o+rel
            if size and not (0 <= target <= len(data)-size*12):
                raise ValueError(f'SGO child array OOB node={o:#x} target={target:#x} count={size}')
            stack.extend(target+i*12 for i in range(size))
        elif typ not in (1,2,3,4,5):
            raise ValueError(f'unsupported classic SGO node type {typ} @ {o:#x}')
    return sorted(seen)


def trb_rules0_state(data: bytes) -> str:
    """Classify the measured TRB rules[0] ABI boundary.

    Across the paired HEIGEN/EUROPE EDF5/EDF6 corpus, the root variable ``rules`` is a
    pointer array and its first rule grows from seven to eight fields in EDF6;
    the appended field is int32(0).  Other LOD/rule-value differences are not
    generalized because they vary by asset and are consistent with exporter
    rebake/content tuning.
    """
    s=parse_sgo(data)
    rules=s.node('rules')
    if rules is None or rules.type!=0 or rules.size<1:
        return 'not-applicable'
    rel=struct.unpack('<i',struct.pack('<I',rules.raw))[0]
    first=rules.offset+rel
    typ,n,raw=struct.unpack_from('<III',data,first)
    if typ!=0: return 'not-applicable'
    rel2=struct.unpack('<i',struct.pack('<I',raw))[0]
    children=first+rel2
    if n==8:
        t,sz,val=struct.unpack_from('<III',data,children+7*12)
        if (t,sz,val)==(1,4,0): return 'edf6-canonical'
        return 'eight-noncanonical'
    if n==7: return 'edf5-seven-field'
    return f'unexpected-count-{n}'


def upgrade_trb_rules0_source_only(data: bytes) -> bytes:
    """Apply only the cross-map-proven EDF5->EDF6 TRB SGO schema insertion.

    Measured on 25/25 paired HEIGEN/EUROPE tree/bush TRB blocks: the first child of
    the top-level ``rules`` array has 7 fields in EDF5 and 8 in EDF6, with a
    trailing ``int32(0)`` in EDF6.  This function inserts that node and
    relocates every reachable classic-SGO relative pointer plus the header/name
    table pointers.  It intentionally preserves all source LOD/content values.
    """
    s=parse_sgo(data)
    state=trb_rules0_state(data)
    if state=='edf6-canonical': return data
    if state!='edf5-seven-field': raise ValueError(f'TRB SGO not eligible: {state}')
    rules=s.node('rules'); assert rules is not None
    rel=struct.unpack('<i',struct.pack('<I',rules.raw))[0]
    first=rules.offset+rel
    typ,n,raw=struct.unpack_from('<III',data,first); assert typ==0 and n==7
    rel2=struct.unpack('<i',struct.pack('<I',raw))[0]
    children=first+rel2
    insert_pos=children+n*12

    roots=[s.var_offset+i*12 for i in range(s.num_vars)]
    node_offsets=_collect_reachable_sgo_nodes(data,roots)
    src=data
    out=bytearray(src[:insert_pos] + struct.pack('<III',1,4,0) + src[insert_pos:])

    def reloc(pos:int)->int:
        return pos+12 if pos>=insert_pos else pos

    # Header absolute section offsets within the SGO.
    for hoff in (12,20,28):
        old=u32(src,hoff)
        if old: struct.pack_into('<I',out,hoff,reloc(old))

    # Rewrite all old reachable relative pointers at their relocated records.
    for old_o in node_offsets:
        typ,size,raw=struct.unpack_from('<III',src,old_o)
        new_o=reloc(old_o)
        if typ in (0,3):
            old_rel=struct.unpack('<i',struct.pack('<I',raw))[0]
            old_target=old_o+old_rel
            new_rel=reloc(old_target)-new_o
            struct.pack_into('<i',out,new_o+8,new_rel)

    # The first rule is an existing pointer node; increment its child count.
    struct.pack_into('<I',out,reloc(first)+4,8)

    # Name-table rows carry relative UTF-16 pointers and their rows may move.
    for r in s.names:
        nr=reloc(r.offset); nt=reloc(r.name_offset)
        struct.pack_into('<i',out,nr,nt-nr)

    chk=parse_sgo(bytes(out))
    if trb_rules0_state(bytes(out))!='edf6-canonical':
        raise AssertionError('TRB post-rewrite schema is not EDF6-canonical')
    return bytes(out)
