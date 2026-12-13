#!/usr/bin/env python3
from pathlib import Path
import argparse,json,hashlib,sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import rab_tool

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--root',type=Path,default=HERE.parent.parent);a=ap.parse_args();root=a.root.resolve();build=root/'Build';project=json.loads((root/'Project/project.json').read_text(encoding="utf-8"));rep=json.loads((build/'BUILD_REPORT.json').read_text(encoding="utf-8"))
    assert rep['status']=='PASS' and rep['format']=='EDF6_MAP_AUTHOR_PROJECT_V0_3'
    assert project['format'] in ('EDF6_MAP_AUTHOR_PROJECT_V0_1','EDF6_MAP_AUTHOR_PROJECT_V0_2','EDF6_MAP_AUTHOR_PROJECT_V0_3')
    for name,key in [('IG_DESERT508.MAC','mac'),('IG_DESERT508.MAD','mad'),('IG_DESERT508.RAB','rab')]:
        assert sha(build/name)==rep['outputs'][key]['sha256'],(name,sha(build/name),rep['outputs'][key]['sha256'])
    cr={x['stem']:x for x in rep['compiled_objects']}; assert len(cr)==len(project['objects'])
    for e in project['objects']:
        c=cr[e['stem']];u=c['uv'];mode=e.get('uv',project.get('defaults',{}).get('uv',{'mode':'auto'})).get('mode','auto')
        exp_scale=e.get('scale',project.get('defaults',{}).get('scale',[1.0,1.0,1.0]))
        exp_scale=[float(x) for x in exp_scale];assert c.get('scale')==exp_scale,(e['stem'],c.get('scale'),exp_scale)
        assert c.get('scale_semantics')=='baked_local_geometry_shared_by_visual_and_collision'
        assert u['requested_mode']==mode
        if mode=='preserve_obj': assert u['resolved_mode']=='preserve_obj' and u['source_uv_complete']
        if mode=='world_box': assert u['resolved_mode']=='world_box' and u['meters_per_tile']>0
        mdb=build/'assets'/(e['stem']+'.mdb');cmpl=build/'assets'/(e['stem']+'.mdb.cmpl')
        assert sha(mdb)==c['mdb_sha256'] and sha(cmpl)==c['cmpl_sha256']
    rab=rab_tool.parse_ssa(build/'IG_DESERT508.RAB'); names={e['name'].lower() for e in rab['entries']}
    for e in project['objects']:
        assert (e['stem']+'.mdb').lower() in names
        c=cr[e['stem']]
        for slot,tr in c.get('material',{}).get('textures',{}).items():
            if tr.get('mode')=='custom': assert tr['resource'].lower() in names,(slot,tr['resource'])
    out={'status':'PASS','project_format':project['format'],'compiler_report_format':rep['format'],'objects':[{ 'stem':e['stem'],'uv':cr[e['stem']]['uv'],'scale':cr[e['stem']]['scale']} for e in project['objects']], 'output_hashes':{k:sha(build/k) for k in ('IG_DESERT508.MAC','IG_DESERT508.MAD','IG_DESERT508.RAB')}}
    (build/'VALIDATION_REPORT.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out,indent=2))
if __name__=='__main__':main()
