#!/usr/bin/env python3
from pathlib import Path
import argparse,json,sys
HERE=Path(__file__).resolve().parent;ROOT=HERE.parent
sys.path.insert(0,str(ROOT))
from native_cache import build_cache

def main():
    ap=argparse.ArgumentParser(description='Build a local EDF6 Map Tools native-prop cache from user-supplied DESERT508 source/reference files. Native game payload is never embedded in the addon package.')
    ap.add_argument('--source-mac',type=Path,required=True);ap.add_argument('--source-mad',type=Path,required=True);ap.add_argument('--source-rab',type=Path,required=True);ap.add_argument('--out',type=Path,required=True)
    a=ap.parse_args();r=build_cache(a.source_mac,a.source_mad,a.source_rab,a.out);print(json.dumps({'status':r['status'],'cache':str(a.out.resolve()),'profiles':sorted(r['profiles']),'native_rab':r['native_rab']},indent=2,ensure_ascii=False))
if __name__=='__main__':main()
