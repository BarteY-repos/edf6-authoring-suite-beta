#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, math, struct, hashlib
from pathlib import Path

TYPE_DOUBLE=0
TYPE_STRING=1
TYPE_EXTRA=2
TYPE_PTR=3
TYPE_CALC=4


def align(x,a): return (x + a-1)//a*a

def compile_dsgo(obj:dict)->bytes:
    if str(obj.get('format','')).upper()!='DSGO': raise ValueError('format must be DSGO')
    endian=obj.get('endian','LE').upper()
    if endian not in ('LE','BE'): raise ValueError(endian)
    heap=obj.get('heap') or {}
    traversed=set()
    json_nodes=[]
    root={'type':'ptr','value':obj.get('variables',[])}
    def each(nodes):
        for node in nodes:
            t=node['type']
            if t=='ptr':
                yield node
                yield from each(node.get('value',[]))
            elif t=='extra':
                yield node
            elif t=='heap':
                key=node['value']; hn=heap.get(key)
                if hn is None: raise ValueError(f'heap node not found {key}')
                marker=id(hn)
                if marker not in traversed:
                    traversed.add(marker); yield from each([hn])
            else:
                yield node
    json_nodes=list(each([root]))
    index_by_id={id(n):i for i,n in enumerate(json_nodes)}
    address=0x10+len(json_nodes)*0x10
    blocks=[] # (address,type,content,size)
    deferred=[] # (string, target_obj, key)
    block_nodes=[None]*len(json_nodes)
    def addblock(size,t,c):
        nonlocal address
        a=address; blocks.append((a,t,c,size)); address += size; return a
    def do_align(a):
        nonlocal address
        address=align(address,a)
    def defer(s,o,k): deferred.append((str(s),o,k))
    for i,node in enumerate(json_nodes):
        t=node['type']
        if t=='double':
            block_nodes[i]={'type':TYPE_DOUBLE,'double':float(node['value'])}
        elif t=='string':
            bn={'type':TYPE_STRING}; defer(node.get('value',''),bn,'ptr'); block_nodes[i]=bn
        elif t=='extra':
            nested_obj=node.get('value')
            if not isinstance(nested_obj, dict):
                raise ValueError('extra node value must be nested DSGO JSON object')
            nested=compile_dsgo(nested_obj)
            do_align(4)
            payload_off=align(address+8,16)-address
            ptr=addblock(payload_off+len(nested),'extra',{'payload':nested,'payload_off':payload_off})
            block_nodes[i]={'type':TYPE_EXTRA,'ptr':ptr}
        elif t=='ptr':
            val=node.get('value',[])
            table=[]
            for child in val:
                actual=heap.get(child['value']) if child.get('type')=='heap' else child
                if actual is None: raise ValueError('heap child missing')
                idx=index_by_id.get(id(actual))
                if idx is None: raise ValueError('child not in node list')
                table.append(idx)
            named=[(ch,idx) for idx,ch in enumerate(val) if ch.get('name') is not None]
            named.sort(key=lambda x:x[0]['name'])
            names=[]
            for ch,idx in named:
                ent={'tableIndex':idx}; defer(ch['name'],ent,'nameAddress'); names.append(ent)
            size=0x10+len(table)*4+len(names)*8
            do_align(8); ptr=addblock(size,'table',{'table':table,'names':names})
            block_nodes[i]={'type':TYPE_PTR,'ptr':ptr}
        else:
            raise NotImplementedError(f'weather minimal compiler does not support node type {t}')
    strings={}
    for s,o,k in deferred:
        if s not in strings:
            # JS string.length is UTF-16 code units. Weather strings are ASCII, but handle general BMP/non-BMP correctly.
            units=len(s.encode('utf-16le'))//2
            strings[s]=addblock(units*2+2,'string',s)
        o[k]=strings[s]
    end=address
    prefix='<' if endian=='LE' else '>'
    out=bytearray(end)
    def u32(pos,v): struct.pack_into(prefix+'I',out,pos,int(v)&0xffffffff)
    def i64(pos,v): struct.pack_into(prefix+'q',out,pos,int(v))
    def dbl(pos,v): struct.pack_into(prefix+'d',out,pos,float(v))
    def rel32(pos,target): u32(pos,target-pos)
    out[0:4]=b'DSGO' if endian=='LE' else b'OGSD'
    # DSGO header pointers are relative to the header base (writer.address == 0 in SGOTT),
    # not relative to each pointer field. This distinction is byte-significant.
    u32(4,0x10); u32(8,len(block_nodes)); u32(0xC,0x10)
    for i,n in enumerate(block_nodes):
        pos=0x10+i*0x10
        if n['type']==TYPE_DOUBLE: dbl(pos,n['double'])
        else: rel32(pos,n['ptr'])
        i64(pos+8,n['type'])
    for a,t,c,size in blocks:
        if t=='table':
            table=c['table']; names=c['names']
            if names: u32(a,0x10+len(table)*4)
            u32(a+4,len(names))
            if table: u32(a+8,0x10)
            u32(a+0xC,len(table))
            p=a+0x10
            for idx in table: u32(p,idx); p+=4
            for ent in names:
                rel32(p,ent['nameAddress']); u32(p+4,ent['tableIndex']); p+=8
        elif t=='string':
            enc=c.encode('utf-16le' if endian=='LE' else 'utf-16be')+b'\0\0'
            out[a:a+len(enc)]=enc
        elif t=='extra':
            payload=c['payload']; payload_off=c['payload_off']
            u32(a,len(payload)); u32(a+4,payload_off)
            out[a+payload_off:a+payload_off+len(payload)]=payload
        else: raise AssertionError(t)
    return bytes(out)


def parse_dsgo(data:bytes, *, number_base=None)->dict:
    if data[:4]==b'DSGO': prefix='<'; endian='LE'; enc='utf-16le'
    elif data[:4]==b'OGSD': prefix='>'; endian='BE'; enc='utf-16be'
    else: raise ValueError('not DSGO')
    def u32(p): return struct.unpack_from(prefix+'I',data,p)[0]
    def i64(p): return struct.unpack_from(prefix+'q',data,p)[0]
    def dbl(p): return struct.unpack_from(prefix+'d',data,p)[0]
    n=u32(8); first=0+u32(4); root_addr=0+u32(0xC); root=(root_addr-first)//0x10
    nodes=[]
    for i in range(n):
        p=first+i*0x10; typ=i64(p+8)
        nodes.append({'addr':p,'type':typ,'double':dbl(p) if typ==0 else None,'ptr':None if typ==0 else p+u32(p)})
    # count refs and names
    table_cache={}
    refs=[0]*n
    def readstr(p):
        q=p
        while q+1<len(data) and data[q:q+2]!=b'\0\0': q+=2
        return data[p:q].decode(enc)
    def table_at(p):
        if p in table_cache:return table_cache[p]
        nameoff=u32(p); namecount=u32(p+4); varoff=u32(p+8); varcount=u32(p+0xC)
        idxs=[u32(p+varoff+4*i) for i in range(varcount)] if varoff else []
        names={}
        q=p+nameoff if nameoff else 0
        for _ in range(namecount):
            sp=q+u32(q); ti=u32(q+4); names[ti]=readstr(sp); q+=8
        table_cache[p]=(idxs,names)
        for j in idxs:
            if j<n: refs[j]+=1
        return idxs,names
    for nd in nodes:
        if nd['type']==TYPE_PTR: table_at(nd['ptr'])
    seen=set()
    def build(i):
        nd=nodes[i]; typ=nd['type']
        if typ==TYPE_DOUBLE:
            value={'type':'double','value':nd['double']}
            if number_base is not None:
                value['number_offset']=number_base+nd['addr']
            return value
        if typ==TYPE_STRING: return {'type':'string','value':readstr(nd['ptr'])}
        if typ==TYPE_EXTRA:
            ep=nd['ptr']; size=u32(ep); off=u32(ep+4)
            if off < 8 or ep+off+size > len(data):
                raise ValueError(f'bad extra wrapper at 0x{ep:X}: size={size} off={off}')
            nested_data=data[ep+off:ep+off+size]
            nested_obj,_nested_meta=parse_dsgo(nested_data, number_base=None if number_base is None else number_base+ep+off)
            return {'type':'extra','value':nested_obj}
        if typ==TYPE_PTR:
            idxs,names=table_at(nd['ptr']); vals=[]
            for k,j in enumerate(idxs):
                ch=build(j)
                if k in names: ch=dict(ch); ch['name']=names[k]
                vals.append(ch)
            return {'type':'ptr','value':vals}
        raise NotImplementedError(typ)
    rootnode=build(root)
    return {'format':'DSGO','sgott':'minimal','endian':endian,'variables':rootnode['value'],'heap':{}}, {'node_count':n,'root':root,'ref_counts':refs,'shared_nodes':[i for i,c in enumerate(refs) if c>1]}


def sha(b):return hashlib.sha256(b).hexdigest()

def main():
    ap=argparse.ArgumentParser(); sp=ap.add_subparsers(dest='cmd',required=True)
    p=sp.add_parser('compile');p.add_argument('json');p.add_argument('out')
    p=sp.add_parser('decompile');p.add_argument('dsgo');p.add_argument('out')
    p=sp.add_parser('roundtrip');p.add_argument('dsgo');p.add_argument('--out')
    a=ap.parse_args()
    if a.cmd=='compile':
        o=json.load(open(a.json,encoding='utf-8-sig')); b=compile_dsgo(o); Path(a.out).write_bytes(b); print(len(b),sha(b))
    elif a.cmd=='decompile':
        b=Path(a.dsgo).read_bytes(); o,meta=parse_dsgo(b); Path(a.out).write_text(json.dumps(o,ensure_ascii=False,indent=2),encoding='utf-8'); print(json.dumps(meta))
    else:
        b=Path(a.dsgo).read_bytes(); o,meta=parse_dsgo(b); c=compile_dsgo(o)
        if a.out: Path(a.out).write_bytes(c)
        print(json.dumps({'input_bytes':len(b),'input_sha':sha(b),'output_bytes':len(c),'output_sha':sha(c),'byte_identical':b==c,**meta},indent=2))
if __name__=='__main__': main()
