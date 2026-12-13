from __future__ import annotations
from collections import Counter,defaultdict
import math
CANONICAL='sk_grassleaf504a'
EXPERIMENTAL='sk_grassleaf501a'
SOURCE_MAP={CANONICAL:'MAP/IG_DESERT508.RAB',EXPERIMENTAL:'MAP/IG_HEIGEN507.RAB'}

def boundary_loop(vertices,faces):
    if not vertices or not faces:raise ValueError('grass region mesh must contain vertices and faces')
    edge_count=Counter()
    for fi,face in enumerate(faces):
        ids=list(map(int,face))
        if len(ids)<3:raise ValueError(f'face[{fi}] has <3 vertices')
        if len(set(ids))!=len(ids):raise ValueError(f'face[{fi}] repeats a vertex')
        for i,a in enumerate(ids):
            b=ids[(i+1)%len(ids)]
            if not (0<=a<len(vertices) and 0<=b<len(vertices)):raise ValueError('face index OOB')
            edge_count[tuple(sorted((a,b)))]+=1
    if any(n>2 for n in edge_count.values()):raise ValueError('non-manifold region mesh edge')
    boundary=[e for e,n in edge_count.items() if n==1]
    if len(boundary)<3:raise ValueError('grass region mesh has no simple outer boundary')
    adj=defaultdict(list)
    for a,b in boundary:adj[a].append(b);adj[b].append(a)
    if any(len(v)!=2 for v in adj.values()):raise ValueError('grass region boundary must be a single non-branching loop')
    start=min(adj);loop=[start];prev=None;cur=start
    while True:
        nxts=adj[cur];nxt=nxts[0] if nxts[0]!=prev else nxts[1]
        if nxt==start:break
        if nxt in loop:raise ValueError('grass region boundary self-revisits')
        loop.append(nxt);prev,cur=cur,nxt
        if len(loop)>len(boundary):raise ValueError('grass boundary traversal overflow')
    if len(loop)!=len(boundary):raise ValueError('grass region mesh has holes or multiple boundary loops')
    pts=[tuple(map(float,vertices[i])) for i in loop]
    if any(len(p)!=3 or not all(math.isfinite(x) for x in p) for p in pts):raise ValueError('invalid grass point')
    area=sum(pts[i][0]*pts[(i+1)%len(pts)][2]-pts[(i+1)%len(pts)][0]*pts[i][2] for i in range(len(pts)))*0.5
    if abs(area)<1e-6:raise ValueError('grass region has zero XZ projected area')
    if area<0:pts=list(reversed(pts))
    return pts

def build_spec(region_rows,species=CANONICAL):
    if species not in SOURCE_MAP:raise ValueError(f'unsupported bounded native grass species {species!r}')
    if not region_rows:raise ValueError('at least one native grass region is required')
    regs=[]
    for i,row in enumerate(region_rows):
        name=str(row.get('name') or f'grass_{i+1:02d}')
        pts=boundary_loop(row['vertices'],row['faces'])
        regs.append({'name':name,'points':[list(p) for p in pts]})
    out={'schema':'EDF6_NATIVE_GRASS_AUTHORING_V1_DRAFT','species':[{'asset':species,'slot':0}],
         'exclusion_mode':'explicit_region_geometry','regions':regs}
    if species!=CANONICAL:out['experimental_species_substitution']=True
    return out
