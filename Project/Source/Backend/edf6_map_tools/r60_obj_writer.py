from __future__ import annotations


def serialize_r60_obj(name: str, vertices, triangles) -> str:
    verts=[tuple(map(float,v)) for v in vertices]
    tris=[tuple(map(int,t)) for t in triangles]
    if not verts or not tris:
        raise ValueError(f"{name}: R60 OBJ export requires geometry; vertices={len(verts)} triangles={len(tris)}")
    n=len(verts)
    for t in tris:
        if len(t)!=3:
            raise ValueError(f"{name}: R60 OBJ requires triangles; got {len(t)} indices")
        if any(i<0 or i>=n for i in t):
            raise ValueError(f"{name}: R60 OBJ triangle index out of range: {t} for {n} vertices")
    lines=["o "+str(name)]
    lines += [f"v {x:.9g} {y:.9g} {z:.9g}" for x,y,z in verts]
    lines += ["f "+" ".join(str(i+1) for i in t) for t in tris]
    return "\n".join(lines)+"\n"
