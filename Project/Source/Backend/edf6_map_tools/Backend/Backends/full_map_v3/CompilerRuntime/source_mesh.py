"""Source-only EDF5 mesh extraction for MAD conversion.

This module decodes geometry/material information from EDF5 hkp mesh shapes
using only reflected tagfile values.  It is intentionally independent of the
historical reference-assisted MAD engine.
"""
from __future__ import annotations
from dataclasses import dataclass
import math
from typing import Sequence

INVALID_REF = 0xFFFF
DEFAULT_TRIANGLE_TAG = 0xFFFF


@dataclass(frozen=True)
class SourceMesh:
    vertices: tuple[tuple[float, float, float], ...]
    triangles: tuple[tuple[int, int, int], ...]
    triangle_materials: tuple[int, ...]
    radius: float
    source_kind: str

    @property
    def aabb(self):
        if not self.vertices:
            raise ValueError('empty mesh')
        xs=[v[0] for v in self.vertices]; ys=[v[1] for v in self.vertices]; zs=[v[2] for v in self.vertices]
        return (min(xs),min(ys),min(zs),max(xs),max(ys),max(zs))


def _as_list(v):
    if v is None: return []
    if isinstance(v, list): return v
    if isinstance(v, tuple): return list(v)
    return [v]


def _apply_qs(vertices, tr):
    if not tr:
        return [tuple(map(float,v[:3])) for v in vertices]
    t=tr.get('translation') or (0.0,0.0,0.0,0.0)
    q=tr.get('rotation') or (0.0,0.0,0.0,1.0)
    sc=tr.get('scale') or (1.0,1.0,1.0,1.0)
    qx,qy,qz,qw=map(float,q[:4])
    out=[]
    for vv in vertices:
        x,y,z=(float(vv[i])*float(sc[i]) for i in range(3))
        nx=(1-2*(qy*qy+qz*qz))*x + 2*(qx*qy-qz*qw)*y + 2*(qx*qz+qy*qw)*z
        ny=2*(qx*qy+qz*qw)*x + (1-2*(qx*qx+qz*qz))*y + 2*(qy*qz-qx*qw)*z
        nz=2*(qx*qz-qy*qw)*x + 2*(qy*qz+qx*qw)*y + (1-2*(qx*qx+qy*qy))*z
        out.append((nx+float(t[0]),ny+float(t[1]),nz+float(t[2])))
    return out


def _compose_qs(a,b):
    """Compose transforms approximately as a(b(p)); adequate for source static-mesh wrappers."""
    if not a: return b
    if not b: return a
    # Apply b's origin and basis vectors through a, then reconstruct rotation/scale.
    # Current Desert static-compound transforms are identity; this generic path is
    # kept for holdouts and fails if shear would be introduced.
    at=a.get('translation') or (0,0,0,0); aq=a.get('rotation') or (0,0,0,1); asc=a.get('scale') or (1,1,1,1)
    bt=b.get('translation') or (0,0,0,0); bq=b.get('rotation') or (0,0,0,1); bsc=b.get('scale') or (1,1,1,1)
    def qmul(x,y):
        ax,ay,az,aw=x; bx,by,bz,bw=y
        return (aw*bx+ax*bw+ay*bz-az*by,
                aw*by-ax*bz+ay*bw+az*bx,
                aw*bz+ax*by-ay*bx+az*bw,
                aw*bw-ax*bx-ay*by-az*bz)
    bto=_apply_qs([bt],a)[0]
    return {'translation':bto+(0.0,), 'rotation':qmul(tuple(map(float,aq[:4])),tuple(map(float,bq[:4]))),
            'scale':tuple(float(asc[i])*float(bsc[i]) for i in range(3))+(1.0,)}


def extract_storage_extended_mesh(shape: dict, outer_transform=None) -> SourceMesh:
    ms=shape.get('meshstorage') or {}
    if isinstance(ms,list):
        if len(ms)!=1: raise ValueError('multiple meshstorage records are not supported')
        ms=ms[0]
    verts=[tuple(map(float,v[:3])) for v in (ms.get('vertices') or [])]
    idx=ms.get('indices32') or ms.get('indices16') or ms.get('indices8') or []
    tris=[]
    # StorageExtendedMesh index storage in this corpus is a 4-stride record
    # (a,b,c,pad/shape-info) per triangle.
    for k in range(0,len(idx)-2,4):
        a,b,c=map(int,idx[k:k+3])
        if max(a,b,c)>=len(verts) or min(a,b,c)<0: raise ValueError('storage mesh index OOB')
        tris.append((a,b,c))
    mats=list(ms.get('materialIndices') or ms.get('materialIndices16') or [])
    if mats:
        if len(mats)<len(tris): raise ValueError('storage mesh material index count is shorter than triangle count')
        mats=[int(x)&0xFFFF for x in mats[:len(tris)]]
    else:
        mats=[DEFAULT_TRIANGLE_TAG]*len(tris)
    sub=shape.get('trianglesSubparts') or shape.get('embeddedTrianglesSubpart') or {}
    if isinstance(sub,list): sub=sub[0] if sub else {}
    tr=sub.get('transform') if isinstance(sub,dict) else None
    if tr: verts=_apply_qs(verts,tr)
    if outer_transform: verts=_apply_qs(verts,outer_transform)
    return SourceMesh(tuple(verts),tuple(tris),tuple(mats),float(shape.get('triangleRadius') or 0.0),'hkpStorageExtendedMeshShape')


def _chunk_source(shape, chunk, chunks):
    ref=int(chunk.get('reference',INVALID_REF))
    if ref!=INVALID_REF:
        if not (0<=ref<len(chunks)): raise ValueError(f'chunk reference OOB: {ref}')
        return chunks[ref]
    return chunk


def _chunk_vertices(src, error: float):
    vals=src.get('vertices') or []
    if len(vals)%3: raise ValueError('compressed chunk vertex u16 array is not xyz-triplet aligned')
    off=src.get('offset') or (0.0,0.0,0.0,0.0)
    return [(float(off[0])+int(vals[i])*error,
             float(off[1])+int(vals[i+1])*error,
             float(off[2])+int(vals[i+2])*error)
            for i in range(0,len(vals),3)]


def _material_at(shape, src, key_index: int):
    mt=int(shape.get('materialType') or 0); base=int(src.get('materialInfo') or 0)
    if mt==0: return DEFAULT_TRIANGLE_TAG
    if mt==1: return base & 0xFFFF
    table={2:shape.get('materials8') or [],3:shape.get('materials16') or [],4:shape.get('materials') or []}.get(mt)
    if table is None: raise ValueError(f'unknown compressed mesh materialType={mt}')
    p=base+int(key_index)
    if not (0<=p<len(table)): raise ValueError(f'compressed material lookup OOB: {p}/{len(table)}')
    return int(table[p]) & 0xFFFF


def extract_compressed_mesh(shape: dict, outer_transform=None) -> SourceMesh:
    error=float(shape.get('error') or 0.0)
    if not (error>0.0 and math.isfinite(error)): raise ValueError(f'invalid compressed mesh quantization error {error}')
    chunks=_as_list(shape.get('chunks'))
    transforms=_as_list(shape.get('transforms'))
    verts=[]; tris=[]; mats=[]
    for ci,ch in enumerate(chunks):
        if not isinstance(ch,dict): continue
        src=_chunk_source(shape,ch,chunks)
        local=_chunk_vertices(src,error)
        ti=int(ch.get('transformIndex',INVALID_REF))
        tr=transforms[ti] if ti!=INVALID_REF and 0<=ti<len(transforms) else None
        if tr: local=_apply_qs(local,tr)
        if outer_transform: local=_apply_qs(local,outer_transform)
        base_v=len(verts); verts.extend(local)
        indices=[int(x) for x in _as_list(src.get('indices'))]
        strips=[int(x) for x in _as_list(src.get('stripLengths'))]
        top=sum(strips)
        cursor=0
        # The valid triangle key index is the start position in m_indices.
        for sl in strips:
            if sl<0 or cursor+sl>len(indices): raise ValueError('compressed strip length OOB')
            for k in range(max(0,sl-2)):
                key_index=cursor+k
                a,b,c=indices[key_index:key_index+3]
                if k&1: a,c=c,a
                if max(a,b,c)>=len(local): raise ValueError('compressed strip vertex index OOB')
                tris.append((base_v+a,base_v+b,base_v+c));mats.append(_material_at(shape,src,key_index))
            cursor+=sl
        # Any tail after the strips is a triangle list, one key every 3 indices.
        for key_index in range(top,len(indices)-2,3):
            a,b,c=indices[key_index:key_index+3]
            if max(a,b,c)>=len(local): raise ValueError('compressed list vertex index OOB')
            tris.append((base_v+a,base_v+b,base_v+c));mats.append(_material_at(shape,src,key_index))
    # Big triangles use an independent unquantized vertex pool.
    bverts=[tuple(map(float,v[:3])) for v in _as_list(shape.get('bigVertices'))]
    if bverts:
        base_v=len(verts)
        # big-triangle transform is per triangle; duplicate the pool only when transforms differ.
        bigs=_as_list(shape.get('bigTriangles'))
        for bt in bigs:
            ti=int(bt.get('transformIndex',INVALID_REF)) if isinstance(bt,dict) else INVALID_REF
            tr=transforms[ti] if ti!=INVALID_REF and 0<=ti<len(transforms) else None
            vv=_apply_qs(bverts,tr) if tr else list(bverts)
            if outer_transform: vv=_apply_qs(vv,outer_transform)
            # Simplicity/correctness over dedupe: append a transformed copy per big triangle.
            b=len(verts);verts.extend(vv)
            a,c1,c2=int(bt['a']),int(bt['b']),int(bt['c'])
            if max(a,c1,c2)>=len(vv): raise ValueError('big triangle index OOB')
            tris.append((b+a,b+c1,b+c2));mats.append(int(bt.get('material',DEFAULT_TRIANGLE_TAG))&0xFFFF)
    if len(tris)!=len(mats): raise AssertionError('material/triangle mismatch')
    return SourceMesh(tuple(verts),tuple(tris),tuple(mats),float(shape.get('radius') or 0.0),'hkpCompressedMeshShape')


def extract_mopp_child(mopp: dict, outer_transform=None) -> SourceMesh:
    child=(mopp.get('child') or {}) if isinstance(mopp,dict) else {}
    shape=child.get('childShape') if isinstance(child,dict) else None
    if not isinstance(shape,dict):
        shape=mopp.get('childShape') if isinstance(mopp,dict) else None
    if not isinstance(shape,dict): raise ValueError('MOPP child shape is missing')
    keys=set(shape)
    if 'meshstorage' in keys: return extract_storage_extended_mesh(shape,outer_transform)
    if 'chunks' in keys or 'bigTriangles' in keys: return extract_compressed_mesh(shape,outer_transform)
    raise ValueError(f'unsupported MOPP child shape keys: {sorted(keys)}')


def extract_static_compound_instances(shape: dict):
    inst=_as_list(shape.get('instances'))
    out=[]
    for i,x in enumerate(inst):
        if not isinstance(x,dict): raise ValueError(f'static compound instance {i} is not a record')
        sh=x.get('shape')
        if not isinstance(sh,dict): raise ValueError(f'static compound instance {i} missing shape')
        out.append((extract_mopp_child(sh,x.get('transform') or None), x))
    return out



class TrackedTagReader:
    """Cache-lifetime wrapper around the canonical EDF5 ``TagReader``.

    Decode semantics are *not* reimplemented here.  The wrapped reader's own
    ``TagReader.readItemValue`` method performs every decode; this wrapper only
    records ITEM indices requested by that method and releases those cached
    values after a tile has been copied into immutable ``SourceMesh`` tuples.
    """
    def __init__(self, payload: bytes):
        from tagreader2015 import TagReader
        self._reader = TagReader(payload)
        self._canonical_read_item = TagReader.readItemValue.__get__(self._reader, TagReader)
        self._touched = set()
        # Install the proxy on the concrete reader so recursive pointer/array
        # traversal performed by TagReader.readObject is tracked too.
        self._reader.readItemValue = self._tracked_read_item

    def __getattr__(self, name):
        return getattr(self._reader, name)

    def _tracked_read_item(self, index):
        self._touched.add(int(index))
        return self._canonical_read_item(index)

    def readItemValue(self, index):
        return self._tracked_read_item(index)

    def release_touched(self):
        touched=tuple(self._touched)
        for idx in touched:
            self._reader.items[idx].value=None
        self._touched.clear()
        return touched

    @property
    def touched_count(self):
        return len(self._touched)


@dataclass(frozen=True)
class StaticInstanceRef:
    shape_item: int
    transform: dict


def static_compound_instance_refs(reader, static_item: int) -> tuple[StaticInstanceRef, ...]:
    """Read hkpStaticCompoundShape instance refs/transforms without decoding child meshes."""
    import struct
    it = reader.items[int(static_item)]
    if not it.typ or it.typ.name != 'hkpStaticCompoundShape':
        raise ValueError(f'ITEM {static_item} is not hkpStaticCompoundShape')
    o = reader.dataStart + it.offset
    arr = struct.unpack_from('<I', reader.d, o + 16)[0]
    if not arr:
        return ()
    ait = reader.items[arr]
    stride = int(ait.typ.superType.byteSize or 80)
    if stride < 64:
        raise ValueError(f'unexpected static-instance stride {stride}')
    out=[]
    base=reader.dataStart+ait.offset
    for i in range(ait.count):
        q=base+i*stride
        vals=struct.unpack_from('<12f',reader.d,q)
        tr={'translation':tuple(vals[0:4]),'rotation':tuple(vals[4:8]),'scale':tuple(vals[8:12])}
        sh=struct.unpack_from('<I',reader.d,q+48)[0]
        if not sh:
            raise ValueError(f'static compound instance {i} has null shape')
        out.append(StaticInstanceRef(int(sh),tr))
    return tuple(out)


def decode_static_instance_mesh(payload: bytes, ref: StaticInstanceRef) -> SourceMesh:
    """Decode exactly one static-compound MOPP child with a disposable reader."""
    from tagreader2015 import TagReader
    rr=TagReader(payload)
    d=rr.readItemValue(int(ref.shape_item))
    return extract_mopp_child(d, ref.transform)
