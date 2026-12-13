#!/usr/bin/env python3
from pathlib import Path
import argparse, collections, hashlib, json
from tagreader2015 import TagReader
from havok2020_serializer import load_mad_payload
from audit_compressed_mesh_broadphase import audit_shape

def main():
    ap=argparse.ArgumentParser(description='Mandatory all-compressed-mesh SIMD/leaf-bound gate')
    ap.add_argument('mad',type=Path); ap.add_argument('--out',type=Path)
    a=ap.parse_args()
    r=TagReader(load_mad_payload(a.mad))
    shapes=[i for i,it in enumerate(r.items) if i and it and it.typ and it.typ.name=='hknpCompressedMeshShape']
    totals=collections.Counter(); failures=[]; worst=0.0; max_sec=0
    rows=[]
    fields=('expectedKeys','reachableUniqueKeys','missingKeys','extraKeys','duplicateLeafKeys','orphanNodes','leafBoundViolationsGt1e4','triangleIsInteriorSet')
    for n,shape in enumerate(shapes):
        s=audit_shape(r,shape)
        for k in fields: totals[k]+=s[k]
        worst=max(worst,float(s['worstLeafUnderbound'])); max_sec=max(max_sec,int(s['maxSectionPrimitives']))
        ok=(s['firstPrimitiveIndexErrors']==0 and s['maxSectionPrimitives']<=127 and s['missingKeys']==0 and s['extraKeys']==0 and s['duplicateLeafKeys']==0 and not s['invalidChildren'] and s['orphanNodes']==1 and s['leafBoundViolationsGt1e4']==0)
        if not ok:
            failures.append({'item':shape,'audit':s})
        rows.append({'item':shape,'ok':ok,'sections':s['sections'],'primitives':s['primitives'],'simdNodes':s['simdNodes'],'orphanNodes':s['orphanNodes'],'worstLeafUnderbound':s['worstLeafUnderbound'],'firstPrimitiveIndexErrors':s['firstPrimitiveIndexErrors'],'missingKeys':s['missingKeys'],'extraKeys':s['extraKeys'],'duplicateLeafKeys':s['duplicateLeafKeys'],'invalidChildren':s['invalidChildren'],'leafBoundViolationsGt1e4':s['leafBoundViolationsGt1e4']})
        if n%50==0: print(f'audited {n+1}/{len(shapes)}')
    report={'file':str(a.mad),'sha256':hashlib.sha256(a.mad.read_bytes()).hexdigest(),'compressedMeshCount':len(shapes),'totals':dict(totals),'maxSectionPrimitives':max_sec,'worstLeafUnderbound':worst,'failureCount':len(failures),'failures':failures,'shapes':rows,'pass':not failures}
    if a.out:a.out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('file','sha256','compressedMeshCount','totals','maxSectionPrimitives','worstLeafUnderbound','failureCount','pass')},indent=2))
    raise SystemExit(0 if report['pass'] else 2)
if __name__=='__main__': main()
