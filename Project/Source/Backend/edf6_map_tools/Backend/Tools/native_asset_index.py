#!/usr/bin/env python3
from pathlib import Path
import argparse, json, sys
HERE=Path(__file__).resolve().parent
NR=HERE.parent/'Backends'/'native_reuse_v1'
sys.path.insert(0,str(NR))
from installation_index import load_or_build_index, filter_browser_items

def main():
    ap=argparse.ArgumentParser(description='Read-only EDF6 installation index for Map Tools Native Asset Browser. Does not extract or modify the game.')
    ap.add_argument('edf6_installation',type=Path)
    ap.add_argument('--output',type=Path)
    ap.add_argument('--force',action='store_true')
    ap.add_argument('--filter',default='')
    ap.add_argument('--status',default='ALL',choices=['ALL','QUALIFIED_RUNTIME','DISCOVERED_UNQUALIFIED','AMBIGUOUS_PATH'])
    a=ap.parse_args()
    rep,path,reused=load_or_build_index(a.edf6_installation,a.output,force=a.force)
    shown=filter_browser_items(rep,a.filter,a.status)
    print(json.dumps({'status':rep['status'],'index':str(path),'cache_reused':reused,'summary':rep['summary'],'shown':len(shown),'sample':shown[:20]},indent=2,ensure_ascii=False))
if __name__=='__main__':main()
