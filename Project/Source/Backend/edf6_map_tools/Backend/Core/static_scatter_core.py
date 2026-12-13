from __future__ import annotations
import hashlib,json,math,re
from pathlib import Path

SCHEMA='EDF6_MAP_TOOLS_STATIC_SCATTER_V1'
ID_RE=re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.-]*$')
MASK64=(1<<64)-1

class ScatterError(ValueError): pass

class _Rng:
    def __init__(self,seed:int): self.state=int(seed)&MASK64
    def u64(self):
        self.state=(self.state+0x9E3779B97F4A7C15)&MASK64
        z=self.state
        z=((z^(z>>30))*0xBF58476D1CE4E5B9)&MASK64
        z=((z^(z>>27))*0x94D049BB133111EB)&MASK64
        return (z^(z>>31))&MASK64
    def unit(self): return ((self.u64()>>11)&((1<<53)-1))/float(1<<53)
    def range(self,a,b): return float(a)+(float(b)-float(a))*self.unit()

def _finite(v): return isinstance(v,(int,float)) and math.isfinite(float(v))
def _v3(v,label):
    if not isinstance(v,(list,tuple)) or len(v)!=3 or not all(_finite(x) for x in v): raise ScatterError(f'{label}: expected 3 finite numbers')
    return tuple(float(x) for x in v)
def _area3(a,b,c):
    ux,uy,uz=b[0]-a[0],b[1]-a[1],b[2]-a[2];vx,vy,vz=c[0]-a[0],c[1]-a[1],c[2]-a[2]
    cx,cy,cz=uy*vz-uz*vy,uz*vx-ux*vz,ux*vy-uy*vx
    return 0.5*math.sqrt(cx*cx+cy*cy+cz*cz)
def _canonical(obj): return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8')
def placements_sha256(rows): return hashlib.sha256(_canonical(rows)).hexdigest()

def validate_spec(spec:dict)->dict:
    errors=[]
    if not isinstance(spec,dict) or spec.get('schema')!=SCHEMA: errors.append('scatter schema mismatch')
    sets=spec.get('sets') if isinstance(spec,dict) else None
    if not isinstance(sets,list) or not sets: errors.append('sets: expected non-empty array'); sets=[]
    seen=set()
    for i,s in enumerate(sets):
        p=f'sets[{i}]'
        if not isinstance(s,dict): errors.append(p+': expected object'); continue
        sid=s.get('id');asset=s.get('asset_ref');prefix=s.get('instance_prefix') or sid
        for label,v in [('id',sid),('asset_ref',asset),('instance_prefix',prefix)]:
            if not isinstance(v,str) or not ID_RE.fullmatch(v): errors.append(f'{p}.{label}: invalid identifier')
        if isinstance(sid,str) and sid.casefold() in seen: errors.append(f'{p}.id: duplicate');
        if isinstance(sid,str):seen.add(sid.casefold())
        count=s.get('count');
        if not isinstance(count,int) or not (1<=count<=10000): errors.append(f'{p}.count: expected integer 1..10000')
        seed=s.get('seed',0)
        if not isinstance(seed,int) or not (0<=seed<=0x7fffffff): errors.append(f'{p}.seed: expected integer 0..2147483647')
        groups=s.get('navigation_groups',['*'])
        if not isinstance(groups,list) or not groups or not all(isinstance(x,str) and x.strip() for x in groups): errors.append(f'{p}.navigation_groups: expected non-empty string array')
        bounds=s.get('bounds_xz')
        if bounds is not None:
            if not isinstance(bounds,(list,tuple)) or len(bounds)!=4 or not all(_finite(x) for x in bounds): errors.append(f'{p}.bounds_xz: expected [min_x,min_z,max_x,max_z]')
            elif float(bounds[0])>=float(bounds[2]) or float(bounds[1])>=float(bounds[3]): errors.append(f'{p}.bounds_xz: invalid extent')
        for key,default in [('yaw_deg',[0,360]),('uniform_scale',[1,1])]:
            v=s.get(key,default)
            if not isinstance(v,(list,tuple)) or len(v)!=2 or not all(_finite(x) for x in v) or float(v[0])>float(v[1]): errors.append(f'{p}.{key}: invalid range')
        us=s.get('uniform_scale',[1,1])
        if isinstance(us,(list,tuple)) and len(us)==2 and all(_finite(x) for x in us) and float(us[0])<=0: errors.append(f'{p}.uniform_scale: scale must be positive')
        md=s.get('min_distance_xz',0.0);off=s.get('surface_offset_y',0.0)
        if not _finite(md) or float(md)<0: errors.append(f'{p}.min_distance_xz: expected >=0')
        if not _finite(off): errors.append(f'{p}.surface_offset_y: finite number required')
    return {'status':'PASS' if not errors else 'FAIL','errors':errors,'set_count':len(sets)}

def _load_nav(nav:dict):
    if not isinstance(nav,dict) or nav.get('schema')!='EDF6_FRESH_NAVMESH_EDITOR_BRIDGE_REQUEST_V1': raise ScatterError('navigation request schema mismatch')
    g=nav.get('geometry') or {};verts=g.get('vertices') or [];faces=g.get('faces') or [];groups=g.get('semantic_groups') or []
    if len(groups)!=len(faces): raise ScatterError('navigation semantic_groups cardinality mismatch')
    vv=[_v3(v,f'navigation vertex {i}') for i,v in enumerate(verts)]
    rows=[]
    for i,f in enumerate(faces):
        if not isinstance(f,(list,tuple)) or len(f)!=3: raise ScatterError(f'navigation face {i}: scatter V1 requires triangles')
        try:a,b,c=(vv[int(x)] for x in f)
        except Exception as e: raise ScatterError(f'navigation face {i}: invalid indices') from e
        area=_area3(a,b,c)
        if area>1e-10: rows.append((a,b,c,str(groups[i]),area))
    if not rows: raise ScatterError('navigation geometry contains no nondegenerate triangles')
    return rows

def expand_set(set_spec:dict,nav:dict)->list[dict]:
    vr=validate_spec({'schema':SCHEMA,'sets':[set_spec]})
    if vr['status']!='PASS': raise ScatterError('; '.join(vr['errors']))
    tris=_load_nav(nav);wanted={x.casefold() for x in set_spec.get('navigation_groups',['*'])}
    if '*' not in wanted: tris=[t for t in tris if t[3].casefold() in wanted]
    if not tris: raise ScatterError(f"scatter {set_spec['id']}: no navigation triangles match requested groups")
    cumulative=[];total=0.0
    for t in tris: total+=t[4];cumulative.append(total)
    rng=_Rng(set_spec.get('seed',0));count=int(set_spec['count']);bounds=set_spec.get('bounds_xz');md=float(set_spec.get('min_distance_xz',0));off=float(set_spec.get('surface_offset_y',0));yr=set_spec.get('yaw_deg',[0,360]);sr=set_spec.get('uniform_scale',[1,1]);prefix=set_spec.get('instance_prefix') or set_spec['id'];asset=set_spec['asset_ref']
    out=[];attempts=0;max_attempts=max(1000,count*200);md2=md*md
    while len(out)<count and attempts<max_attempts:
        attempts+=1;r=rng.unit()*total;ti=0
        lo,hi=0,len(cumulative)-1
        while lo<hi:
            m=(lo+hi)//2
            if r<cumulative[m]:hi=m
            else:lo=m+1
        ti=lo;a,b,c,group,_=tris[ti]
        u=rng.unit();v=rng.unit();su=math.sqrt(u);w0=1-su;w1=su*(1-v);w2=su*v
        x=w0*a[0]+w1*b[0]+w2*c[0];y=w0*a[1]+w1*b[1]+w2*c[1]+off;z=w0*a[2]+w1*b[2]+w2*c[2]
        if bounds is not None and not (float(bounds[0])<=x<=float(bounds[2]) and float(bounds[1])<=z<=float(bounds[3])): continue
        if md2 and any((x-q['position'][0])**2+(z-q['position'][2])**2 < md2 for q in out): continue
        yaw=rng.range(yr[0],yr[1]);sc=rng.range(sr[0],sr[1]);n=len(out)+1
        out.append({'id':f'{prefix}_{n:05d}','asset_ref':asset,'position':[x,y,z],'rotation_deg':[0.0,yaw,0.0],'scale':[sc,sc,sc],'scatter_set':set_spec['id'],'navigation_group':group})
    if len(out)!=count: raise ScatterError(f"scatter {set_spec['id']}: could place only {len(out)}/{count} instances after {attempts} attempts; reduce count/min distance or expand bounds/groups")
    return out

def expand_spec(spec:dict,nav:dict)->dict:
    vr=validate_spec(spec)
    if vr['status']!='PASS': raise ScatterError('; '.join(vr['errors']))
    rows=[]
    for s in spec['sets']: rows.extend(expand_set(s,nav))
    ids=[r['id'].casefold() for r in rows]
    if len(ids)!=len(set(ids)): raise ScatterError('scatter instance IDs collide across sets')
    # Strip diagnostics before comparison/export; placement rows are ordinary project instances.
    instances=[{k:r[k] for k in ('id','asset_ref','position','rotation_deg','scale')} for r in rows]
    return {'schema':SCHEMA,'status':'PASS','set_count':len(spec['sets']),'instance_count':len(instances),'placements_sha256':placements_sha256(instances),'instances':instances,'diagnostics':[{'id':r['id'],'scatter_set':r['scatter_set'],'navigation_group':r['navigation_group']} for r in rows]}

def load_and_expand(spec_path:Path,nav_path:Path)->dict:
    return expand_spec(json.loads(Path(spec_path).read_text(encoding='utf-8')),json.loads(Path(nav_path).read_text(encoding='utf-8')))

def verify_project_static_scatter(project:dict,project_path:Path)->dict:
    a=(project.get('authoring') or {}).get('static_scatter')
    if not a:return {'status':'NOT_CONFIGURED','set_count':0,'instance_count':0}
    if not isinstance(a,dict) or a.get('schema')!=SCHEMA: raise ScatterError('project authoring.static_scatter schema mismatch')
    src=a.get('source');nav=((project.get('build') or {}).get('fresh_navmesh') or {}).get('source')
    if not isinstance(src,str) or not src: raise ScatterError('project authoring.static_scatter.source missing')
    if not isinstance(nav,str) or not nav: raise ScatterError('static scatter requires build.fresh_navmesh.source')
    root=Path(project_path).resolve().parent;sp=(root/src).resolve();np=(root/nav).resolve()
    try:sp.relative_to(root);np.relative_to(root)
    except ValueError as e: raise ScatterError('static scatter inputs escape project root') from e
    if not sp.is_file() or not np.is_file(): raise ScatterError('static scatter source/navigation request missing')
    exp=load_and_expand(sp,np);project_instances={str(x.get('id')):x for x in project.get('instances',[])}
    missing=[];mismatch=[]
    for want in exp['instances']:
        got=project_instances.get(want['id'])
        if got is None:missing.append(want['id']);continue
        core={k:got.get(k) for k in ('id','asset_ref','position','rotation_deg','scale')}
        if _canonical(core)!=_canonical(want):mismatch.append(want['id'])
    declared=a.get('expanded_instances_sha256')
    if declared!=exp['placements_sha256']: raise ScatterError(f'static scatter declared placement hash mismatch: got {declared!r} expected {exp["placements_sha256"]}')
    if int(a.get('expanded_instance_count',-1))!=exp['instance_count']: raise ScatterError('static scatter declared instance count mismatch')
    if missing or mismatch: raise ScatterError(f'static scatter expanded project instances drifted: missing={missing[:8]} mismatch={mismatch[:8]}')
    return {'status':'PASS','schema':SCHEMA,'source':src,'set_count':exp['set_count'],'instance_count':exp['instance_count'],'placements_sha256':exp['placements_sha256']}
