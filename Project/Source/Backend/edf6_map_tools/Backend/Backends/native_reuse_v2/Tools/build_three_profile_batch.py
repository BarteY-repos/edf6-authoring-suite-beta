#!/usr/bin/env python3
from pathlib import Path
import argparse,json,sys
HERE=Path(__file__).resolve().parent;ROOT=HERE.parent;sys.path.insert(0,str(ROOT))
from native_cache_v2 import load_cache
from scene_builder import build_scene

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--profile-root',type=Path,required=True);ap.add_argument('--cache',type=Path,required=True);ap.add_argument('--out',type=Path,required=True);ap.add_argument('--family',default='IG_NATIVE_REUSE_V2_BATCH')
 a=ap.parse_args();c=load_cache(a.cache);ids=c['profile_ids']
 # One native candidate per existing authored island, deliberately separated in Z.
 pos=[[424.0,110.0,-134.2688751220703],[424.0,110.0,-54.26887512207031],[424.0,110.0,25.731124877929688]]
 transforms=[{'id':f'candidate_{i}','position':p,'rotation_deg':[0.0,0.0,0.0]} for i,p in enumerate(pos)]
 r=build_scene(profile_root=a.profile_root,cache_dir=a.cache,outdir=a.out,profile_ids=ids,transforms=transforms,family=a.family)
 print(json.dumps({'status':r['status'],'profiles':ids,'files':r['files']},indent=2))
if __name__=='__main__':main()
