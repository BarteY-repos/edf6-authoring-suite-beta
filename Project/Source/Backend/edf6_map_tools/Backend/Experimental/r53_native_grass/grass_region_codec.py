#!/usr/bin/env python3
from __future__ import annotations

"""Source-owned EDF6 native-grass region geometry helper.

This module contains no native EDF payload.  It implements the semantic region
geometry recovered from accepted Desert508 evidence:

* MAPB auxiliary vertex table: vec3 float32 rows with index 0 reserved/sentinel.
* Grass region row: rel32 UTF-16 resource name, row-base-relative rel32 to the
  triangle list, u32 triangle count.
* Triangle record: u16 v0, u16 v1, u16 v2, u16 boundary-edge mask.
* Boundary mask bits: 0=(v0,v1), 1=(v1,v2), 2=(v2,v0).

The native triangulator's exact ordering is NOT required by this codec.  The
source-owned compiler uses deterministic ear clipping and validates exact area,
polygon-boundary masks, and topology before emission.  Runtime acceptance of a
newly-authored region remains a separate gate.
"""

from dataclasses import dataclass
from typing import Iterable, Sequence
import hashlib
import json
import math
import struct

EPS = 1e-7


@dataclass(frozen=True)
class Vec3:
    x: float
    y: float
    z: float


@dataclass(frozen=True)
class Triangle:
    v0: int
    v1: int
    v2: int
    boundary_mask: int


@dataclass(frozen=True)
class Region:
    name: str
    points: tuple[Vec3, ...]


def _cross2(a: Vec3, b: Vec3, c: Vec3) -> float:
    return (b.x-a.x)*(c.z-a.z) - (b.z-a.z)*(c.x-a.x)


def signed_area_xz(points: Sequence[Vec3]) -> float:
    if len(points) < 3:
        return 0.0
    s = 0.0
    for i, p in enumerate(points):
        q = points[(i+1) % len(points)]
        s += p.x*q.z - q.x*p.z
    return 0.5*s


def _point_in_triangle_xz(p: Vec3, a: Vec3, b: Vec3, c: Vec3) -> bool:
    c1 = _cross2(a,b,p)
    c2 = _cross2(b,c,p)
    c3 = _cross2(c,a,p)
    has_neg = c1 < -EPS or c2 < -EPS or c3 < -EPS
    has_pos = c1 > EPS or c2 > EPS or c3 > EPS
    return not (has_neg and has_pos)


def validate_simple_polygon(points: Sequence[Vec3]) -> None:
    if len(points) < 3:
        raise ValueError("grass region requires at least 3 points")
    if abs(signed_area_xz(points)) <= EPS:
        raise ValueError("grass region polygon has zero XZ area")
    # Reject duplicate consecutive vertices and exact duplicate positions.
    seen = set()
    for i,p in enumerate(points):
        k = (float(p.x), float(p.y), float(p.z))
        if k in seen:
            raise ValueError(f"duplicate grass region point at index {i}: {k}")
        seen.add(k)
        q = points[(i+1)%len(points)]
        if abs(p.x-q.x)<=EPS and abs(p.z-q.z)<=EPS:
            raise ValueError(f"zero-length grass boundary edge at index {i}")


def triangulate_polygon(points: Sequence[Vec3]) -> list[tuple[int,int,int]]:
    """Deterministic ear clipping over XZ; output indices are local 0-based."""
    validate_simple_polygon(points)
    verts = list(range(len(points)))
    # Work CCW to make convexity test fixed.
    if signed_area_xz(points) < 0:
        verts.reverse()
    out: list[tuple[int,int,int]] = []
    guard = 0
    while len(verts) > 3:
        n = len(verts)
        ear = None
        for j in range(n):
            ia, ib, ic = verts[(j-1)%n], verts[j], verts[(j+1)%n]
            a,b,c = points[ia], points[ib], points[ic]
            if _cross2(a,b,c) <= EPS:
                continue
            blocked = False
            for q in verts:
                if q in (ia,ib,ic):
                    continue
                if _point_in_triangle_xz(points[q],a,b,c):
                    blocked = True
                    break
            if not blocked:
                ear = (j, ia, ib, ic)
                break
        if ear is None:
            raise ValueError("polygon is self-intersecting/degenerate or ear clipping stalled")
        j,ia,ib,ic = ear
        out.append((ia,ib,ic))
        del verts[j]
        guard += 1
        if guard > 65535:
            raise ValueError("triangulation guard exceeded")
    out.append((verts[0],verts[1],verts[2]))
    if len(out) != len(points)-2:
        raise AssertionError("triangle-count invariant failed")
    return out


def _edge_key(a: int, b: int) -> tuple[int,int]:
    return (a,b) if a < b else (b,a)


def boundary_mask(tri: tuple[int,int,int], polygon_order: Sequence[int]) -> int:
    boundary = {
        _edge_key(polygon_order[i], polygon_order[(i+1)%len(polygon_order)])
        for i in range(len(polygon_order))
    }
    a,b,c = tri
    mask = 0
    for bit,(u,v) in enumerate(((a,b),(b,c),(c,a))):
        if _edge_key(u,v) in boundary:
            mask |= 1 << bit
    return mask


def validate_triangulation(points: Sequence[Vec3], triangles: Sequence[tuple[int,int,int]]) -> dict:
    n = len(points)
    if len(triangles) != n-2:
        raise ValueError(f"expected {n-2} triangles, got {len(triangles)}")
    for tri in triangles:
        if len(set(tri)) != 3 or any(v < 0 or v >= n for v in tri):
            raise ValueError(f"invalid triangle {tri}")
    poly_area = abs(signed_area_xz(points))
    tri_area = 0.0
    for a,b,c in triangles:
        tri_area += abs(_cross2(points[a],points[b],points[c])) * 0.5
    tol = max(1e-5, poly_area * 1e-6)
    if abs(poly_area-tri_area) > tol:
        raise ValueError(f"triangle area mismatch polygon={poly_area} triangles={tri_area}")
    # Internal edges must occur twice, boundary edges once.
    incidence: dict[tuple[int,int],int] = {}
    for a,b,c in triangles:
        for u,v in ((a,b),(b,c),(c,a)):
            k=_edge_key(u,v)
            incidence[k]=incidence.get(k,0)+1
    pboundary={_edge_key(i,(i+1)%n) for i in range(n)}
    bad=[]
    for e,count in incidence.items():
        expected=1 if e in pboundary else 2
        if count!=expected:
            bad.append((e,count,expected))
    missing=sorted(pboundary-set(incidence))
    if bad or missing:
        raise ValueError(f"topology invalid bad={bad[:5]} missing={missing[:5]}")
    return {
        "polygon_area_xz": poly_area,
        "triangle_area_xz": tri_area,
        "triangles": len(triangles),
        "boundary_edges": n,
        "internal_edges": sum(1 for e,c in incidence.items() if c==2),
    }


def build_semantic_regions(regions: Sequence[Region]) -> dict:
    """Build deterministic semantic IR with MAPB-global 1-based vertex indices."""
    vertices: list[Vec3] = [Vec3(0.0,0.0,0.0)]  # native-style reserved index 0
    out_regions=[]
    for region in regions:
        points=list(region.points)
        tris_local=triangulate_polygon(points)
        validation=validate_triangulation(points,tris_local)
        base=len(vertices)
        vertices.extend(points)
        polygon_global=[base+i for i in range(len(points))]
        triangles=[]
        for tri in tris_local:
            g=(base+tri[0],base+tri[1],base+tri[2])
            triangles.append(Triangle(*g,boundary_mask(g,polygon_global)))
        out_regions.append({
            "name":region.name,
            "vertex_base":base,
            "vertex_count":len(points),
            "polygon_vertex_indices":polygon_global,
            "triangles":[t.__dict__ for t in triangles],
            "validation":validation,
        })
    return {
        "schema":"EDF6_NATIVE_GRASS_REGION_IR_V1",
        "vertex_index_zero_reserved":True,
        "vertices":[v.__dict__ for v in vertices],
        "regions":out_regions,
    }


def encode_mapb_section(ir: dict, resource_name: str = "ig_grassdens_custom") -> tuple[bytes,dict]:
    """Emit a relocatable demonstration section.

    Layout: vertex array -> rows -> triangles -> descriptor -> UTF-16 name.
    Pointers follow the recovered native relative-base rules.  A full MAPB builder
    may place these components elsewhere and reuse the same pointer formulas.
    """
    vertices=ir["vertices"]
    regions=ir["regions"]
    vertex_blob=b''.join(struct.pack('<3f',float(v['x']),float(v['y']),float(v['z'])) for v in vertices)
    table_off=len(vertex_blob)
    rows=bytearray(12*len(regions))
    tri_blob=bytearray()
    tri_offsets=[]
    for reg in regions:
        tri_offsets.append(table_off+len(rows)+len(tri_blob))
        for t in reg['triangles']:
            vals=(int(t['v0']),int(t['v1']),int(t['v2']),int(t['boundary_mask']))
            if any(x<0 or x>0xffff for x in vals):
                raise ValueError("grass triangle u16 overflow")
            tri_blob += struct.pack('<4H',*vals)
    descriptor_off=table_off+len(rows)+len(tri_blob)
    descriptor=bytearray(24)
    # first descriptor pair: vertex table pointer/count, base-relative to descriptor
    struct.pack_into('<iI',descriptor,0,0-descriptor_off,len(vertices))
    # second descriptor pair: grass row table pointer/count
    struct.pack_into('<iI',descriptor,8,table_off-descriptor_off,len(regions))
    # third pair remains zero/zero.
    name_off=descriptor_off+len(descriptor)
    name_blob=(resource_name+'\0').encode('utf-16le')
    for i,reg in enumerate(regions):
        row=table_off+i*12
        # resource pointer is field-relative from row+0
        struct.pack_into('<i',rows,i*12,name_off-row)
        # triangle pointer is row-base-relative even though stored at row+4
        struct.pack_into('<i',rows,i*12+4,tri_offsets[i]-row)
        struct.pack_into('<I',rows,i*12+8,len(reg['triangles']))
    blob=vertex_blob+bytes(rows)+bytes(tri_blob)+bytes(descriptor)+name_blob
    report={
        "schema":"EDF6_NATIVE_GRASS_MAPB_SECTION_V1",
        "bytes":len(blob),
        "sha256":hashlib.sha256(blob).hexdigest(),
        "vertex_table":{"offset":0,"count":len(vertices),"bytes":len(vertex_blob)},
        "region_table":{"offset":table_off,"count":len(regions),"bytes":len(rows)},
        "triangle_payload":{"offset":table_off+len(rows),"bytes":len(tri_blob),"records":sum(len(r['triangles']) for r in regions)},
        "descriptor":{"offset":descriptor_off,"bytes":24},
        "resource_name":{"offset":name_off,"value":resource_name},
    }
    validate_encoded_section(blob,report)
    return blob,report


def _utf16z(data: bytes, off: int) -> str:
    end=off
    while end+1 < len(data) and data[end:end+2]!=b'\0\0':
        end += 2
    if end+1 >= len(data):
        raise ValueError("unterminated UTF-16")
    return data[off:end].decode('utf-16le')


def validate_encoded_section(blob: bytes, report: dict) -> dict:
    d=report['descriptor']['offset']
    vrel,vcount,rrel,rcount,zrel,zcount=struct.unpack_from('<iIiIiI',blob,d)
    voff=d+vrel; roff=d+rrel
    if voff != report['vertex_table']['offset'] or vcount != report['vertex_table']['count']:
        raise ValueError("descriptor vertex pointer/count mismatch")
    if roff != report['region_table']['offset'] or rcount != report['region_table']['count']:
        raise ValueError("descriptor region pointer/count mismatch")
    if (zrel,zcount)!=(0,0):
        raise ValueError("descriptor third pair must be zero")
    total_tri=0
    names=set()
    for i in range(rcount):
        row=roff+i*12
        nrel,trel,tcnt=struct.unpack_from('<iiI',blob,row)
        name=_utf16z(blob,row+nrel)
        names.add(name)
        toff=row+trel
        if toff < 0 or toff+tcnt*8 > len(blob):
            raise ValueError("triangle list OOB")
        for k in range(tcnt):
            v0,v1,v2,mask=struct.unpack_from('<4H',blob,toff+k*8)
            if min(v0,v1,v2) <= 0 or max(v0,v1,v2) >= vcount:
                raise ValueError("triangle vertex outside reserved-index vertex table")
            if mask & ~0x7:
                raise ValueError("unknown boundary mask bits")
        total_tri += tcnt
    return {"pass":True,"region_count":rcount,"triangle_count":total_tri,"resource_names":sorted(names)}


def rmpa_route_sidecar(ir: dict, group_prefix: str = "grass_custom") -> dict:
    """Return semantic RMPA-compatible route JSON for the source RMPA builder.

    The existing source-only RMPA builder can consume this shape.  Each authored
    polygon is emitted as one closed route cycle.  MAPB may internally reorder
    its own vertex table; correspondence is by coordinates, not by index identity.
    """
    groups=[]
    for ri,reg in enumerate(ir['regions'],1):
        base=[]
        verts=reg['polygon_vertex_indices']
        for local_i,gidx in enumerate(verts):
            v=ir['vertices'][gidx]
            n=len(verts)
            base.append({
                "WayPoint Number":local_i,
                "name":f"{group_prefix}_{ri:02d}_{local_i:03d}",
                "positions":[v['x'],v['y'],v['z']],
                "rmpa_float_WayPointWidth":-1.0,
                "next WayPoint Number List":[(local_i-1)%n,(local_i+1)%n],
            })
        groups.append({"sub Enum Group Name":f"{group_prefix}_{ri:02d}","base Data":base})
    return {"route":{"sub Enum Groups":groups},"shape":{"sub Enum Groups":[]},"SpawnPoint":{"sub Enum Groups":[]}}


def main() -> int:
    import argparse
    from pathlib import Path
    ap=argparse.ArgumentParser()
    ap.add_argument('input_json',type=Path)
    ap.add_argument('output_dir',type=Path)
    a=ap.parse_args()
    src=json.loads(a.input_json.read_text(encoding='utf-8'))
    regions=[]
    for r in src['regions']:
        regions.append(Region(r['name'],tuple(Vec3(*map(float,p)) for p in r['points'])))
    ir=build_semantic_regions(regions)
    blob,rep=encode_mapb_section(ir,src.get('resource_name','ig_grassdens_custom'))
    side=rmpa_route_sidecar(ir,src.get('group_prefix','grass_custom'))
    a.output_dir.mkdir(parents=True,exist_ok=True)
    (a.output_dir/'GRASS_REGION_IR.json').write_text(json.dumps(ir,indent=2),encoding='utf-8')
    (a.output_dir/'GRASS_MAPB_SECTION.bin').write_bytes(blob)
    (a.output_dir/'GRASS_MAPB_SECTION_REPORT.json').write_text(json.dumps(rep,indent=2),encoding='utf-8')
    (a.output_dir/'GRASS_RMPA_ROUTES.json').write_text(json.dumps(side,indent=2),encoding='utf-8')
    print(json.dumps(rep,indent=2))
    return 0

if __name__=='__main__':
    raise SystemExit(main())
