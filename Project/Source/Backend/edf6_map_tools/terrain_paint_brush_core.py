from __future__ import annotations
import math

SCHEMA='EDF6_MAP_STUDIO_TERRAIN_PAINT_BRUSH_R4'


def _clamp01(v:float)->float:
    return 0.0 if v<=0.0 else 1.0 if v>=1.0 else float(v)


def _normalize(weights:list[float],layer_count:int,fallback:int=0)->tuple[float,...]:
    vals=[max(0.0,float(x)) for x in weights[:layer_count]]
    if len(vals)<layer_count:vals += [0.0]*(layer_count-len(vals))
    s=sum(vals)
    if s<=1e-15:
        vals=[0.0]*layer_count
        if layer_count:vals[max(0,min(int(fallback),layer_count-1))]=1.0
    else:
        vals=[x/s for x in vals]
    return tuple(vals)


def _paint_one(old:tuple[float,...],layer_count:int,layer_index:int,amount:float,erase:bool)->tuple[float,...]:
    li=int(layer_index);n=int(layer_count)
    if not (1<=n<=4):raise ValueError('layer_count must be 1..4')
    if not (0<=li<n):raise ValueError('layer_index out of range')
    a=_clamp01(amount);vals=list(_normalize(list(old),n,li))
    current=vals[li]
    if erase:
        target=current*(1.0-a)
        released=current-target
        vals[li]=target
        others=[i for i in range(n) if i!=li]
        if others:
            os=sum(vals[i] for i in others)
            if os>1e-15:
                for i in others:vals[i]+=released*(vals[i]/os)
            else:
                share=released/len(others)
                for i in others:vals[i]+=share
        else:vals[li]=1.0
    else:
        target=current+(1.0-current)*a
        remain=max(0.0,1.0-target)
        vals[li]=target
        others=[i for i in range(n) if i!=li]
        os=sum(vals[i] for i in others)
        if others:
            if os>1e-15:
                for i in others:vals[i]=remain*(vals[i]/os)
            else:
                for i in others:vals[i]=0.0
    return _normalize(vals,n,li)


def apply_brush(points,divide_x:int,divide_z:int,origin_xz,cell_size_xz,layer_count:int,layer_index:int,center_xz,radius:float,strength:float,erase:bool=False):
    """Return (new_points, touched_count).

    points is flat row-major lattice data. Brush coordinates are EDF X/Z metres.
    A quadratic radial falloff is used. Weight vectors remain normalized.
    """
    dx,dz=int(divide_x),int(divide_z);expected=(dx+1)*(dz+1)
    if len(points)!=expected:raise ValueError(f'paint grid has {len(points)} points; expected {expected}')
    ox,oz=float(origin_xz[0]),float(origin_xz[1]);cx,cz=float(cell_size_xz[0]),float(cell_size_xz[1])
    if cx<=0 or cz<=0:raise ValueError('cell size must be positive')
    px,pz=float(center_xz[0]),float(center_xz[1]);r=float(radius);s=_clamp01(float(strength))
    if r<=0:raise ValueError('brush radius must be positive')
    out=[tuple(float(x) for x in row) for row in points];touched=0;r2=r*r
    for z in range(dz+1):
        wz=oz+z*cz
        for x in range(dx+1):
            wx=ox+x*cx;dd=(wx-px)*(wx-px)+(wz-pz)*(wz-pz)
            if dd>r2:continue
            d=math.sqrt(dd);u=max(0.0,1.0-d/r);amount=s*u*u
            if amount<=0:continue
            k=z*(dx+1)+x
            out[k]=_paint_one(out[k],layer_count,layer_index,amount,bool(erase));touched+=1
    return out,touched


def sample_layer(points,divide_x:int,divide_z:int,origin_xz,cell_size_xz,layer_index:int,position_xz)->float:
    """Bilinear sample of a layer for preview/diagnostics."""
    dx,dz=int(divide_x),int(divide_z);ox,oz=map(float,origin_xz);cx,cz=map(float,cell_size_xz);x,z=map(float,position_xz)
    if len(points)!=(dx+1)*(dz+1):raise ValueError('paint grid cardinality mismatch')
    fx=(x-ox)/cx;fz=(z-oz)/cz
    ix=max(0,min(dx-1,int(math.floor(fx)))) if dx>0 else 0;iz=max(0,min(dz-1,int(math.floor(fz)))) if dz>0 else 0
    tx=_clamp01(fx-ix);tz=_clamp01(fz-iz)
    def w(xx,zz):
        row=points[zz*(dx+1)+xx];return float(row[layer_index]) if layer_index<len(row) else 0.0
    a=w(ix,iz);b=w(min(ix+1,dx),iz);c=w(ix,min(iz+1,dz));d=w(min(ix+1,dx),min(iz+1,dz))
    return (a*(1-tx)+b*tx)*(1-tz)+(c*(1-tx)+d*tx)*tz
