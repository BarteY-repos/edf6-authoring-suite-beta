#!/usr/bin/env python3
from pathlib import Path
import os,sys
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
os.environ['R51_MAPTOOLS_CORE']=str(ROOT)
sys.path.insert(0,str(HERE))
from r51_water_overlay import build_r51
def main():
    if len(sys.argv)!=3:
        print('usage: editor_full_map_adapter_r51.py <project.json> <output_dir>');return 2
    project=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();tex=project.parent/'Textures'
    try:
        build_r51(project,out,tex,determinism=True);return 0
    except Exception as e:
        print('R51 WATER BUILD FAIL:',e,file=sys.stderr);return 2
if __name__=='__main__':raise SystemExit(main())
