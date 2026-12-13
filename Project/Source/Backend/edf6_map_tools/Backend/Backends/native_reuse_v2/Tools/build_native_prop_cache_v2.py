#!/usr/bin/env python3
from pathlib import Path
import argparse,json,sys
HERE=Path(__file__).resolve().parent;ROOT=HERE.parent
sys.path.insert(0,str(ROOT))
from native_cache_v2 import build_cache

def main():
    ap=argparse.ArgumentParser(description='Build user-local EDF6 Native Prop Cache V2 from native EDF6 map sources. Native payloads stay local and are never bundled with Map Tools.')
    ap.add_argument('--source-mac',type=Path,required=True);ap.add_argument('--source-mad',type=Path,required=True);ap.add_argument('--source-rab',type=Path,required=True)
    ap.add_argument('--t1-index',type=int,action='append',required=True);ap.add_argument('--authored-base-mad',type=Path);ap.add_argument('--source-virtual-path',default='MAP/UNKNOWN.MAC');ap.add_argument('--out',type=Path,required=True)
    a=ap.parse_args();r=build_cache(source_mac=a.source_mac,source_mad=a.source_mad,source_rab=a.source_rab,t1_indices=a.t1_index,outdir=a.out,authored_base_mad=a.authored_base_mad,source_virtual_path=a.source_virtual_path)
    print(json.dumps({'status':r['status'],'profiles':r['profile_ids'],'union':r['union'],'cache':str(a.out.resolve())},indent=2,ensure_ascii=False))
if __name__=='__main__':main()
