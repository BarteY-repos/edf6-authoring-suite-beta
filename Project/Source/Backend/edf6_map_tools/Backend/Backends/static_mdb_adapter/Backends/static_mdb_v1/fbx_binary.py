#!/usr/bin/env python3
"""Small fail-closed binary FBX 7.x reader used by the static adapter.
Not a general FBX SDK replacement. It parses the records needed by our static-mesh intake.
"""
from __future__ import annotations
import struct,zlib
from pathlib import Path

class Node:
    __slots__=('name','props','children')
    def __init__(self,name,props,children): self.name=name; self.props=props; self.children=children
    def child(self,n): return next((c for c in self.children if c.name==n),None)
    def childs(self,n): return [c for c in self.children if c.name==n]

def _prop(buf,o):
    t=chr(buf[o]); o+=1
    if t=='Y': return struct.unpack_from('<h',buf,o)[0],o+2
    if t=='C': return bool(buf[o]),o+1
    if t=='I': return struct.unpack_from('<i',buf,o)[0],o+4
    if t=='F': return struct.unpack_from('<f',buf,o)[0],o+4
    if t=='D': return struct.unpack_from('<d',buf,o)[0],o+8
    if t=='L': return struct.unpack_from('<q',buf,o)[0],o+8
    if t in ('S','R'):
        n=struct.unpack_from('<I',buf,o)[0]; o+=4; d=buf[o:o+n]; o+=n
        return (d.decode('utf-8','replace') if t=='S' else bytes(d)),o
    if t in ('f','d','l','i','b','c'):
        n,enc,cl=struct.unpack_from('<III',buf,o); o+=12; d=buf[o:o+cl]; o+=cl
        if enc==1: d=zlib.decompress(d)
        elif enc!=0: raise ValueError(f'unsupported FBX array encoding {enc}')
        fm={'f':'f','d':'d','l':'q','i':'i','b':'?','c':'b'}[t]; sz=struct.calcsize('<'+fm)
        if len(d)!=n*sz: raise ValueError(f'FBX array size mismatch {t}: {len(d)} != {n*sz}')
        return list(struct.unpack('<'+fm*n,d)),o
    raise ValueError(f'unsupported FBX property type {t!r}')

def _nodes(buf,o,end,ver):
    out=[]; hdr=13 if ver<7500 else 25
    while o+hdr<=end:
        if ver<7500: e,np,pl,nl=struct.unpack_from('<IIIB',buf,o)
        else: e,np,pl,nl=struct.unpack_from('<QQQB',buf,o)
        if e==0: return out,o+hdr
        if e>len(buf) or e<=o: raise ValueError('FBX node end offset invalid')
        name=buf[o+hdr:o+hdr+nl].decode('utf-8','replace'); p=o+hdr+nl; props=[]
        for _ in range(np): x,p=_prop(buf,p); props.append(x)
        children=[]
        if p<e: children,_=_nodes(buf,p,e,ver)
        out.append(Node(name,props,children)); o=e
    return out,o

def read_fbx(path):
    b=Path(path).read_bytes()
    if not b.startswith(b'Kaydara FBX Binary  \x00\x1a\x00'): raise ValueError('only binary FBX is supported in this checkpoint')
    ver=struct.unpack_from('<I',b,23)[0]
    if not 7000<=ver<=7700: raise ValueError(f'unsupported FBX version {ver}')
    nodes,_=_nodes(b,27,len(b),ver)
    return b,ver,nodes

def top(nodes,n): return next((x for x in nodes if x.name==n),None)
def node_value(n): return n.props[0] if n and n.props else None

def properties70(node):
    d={}; p70=node.child('Properties70') if node else None
    if p70:
        for p in p70.childs('P'):
            if p.props: d[str(p.props[0])]=p.props[4:] if len(p.props)>=5 else p.props[1:]
    return d
