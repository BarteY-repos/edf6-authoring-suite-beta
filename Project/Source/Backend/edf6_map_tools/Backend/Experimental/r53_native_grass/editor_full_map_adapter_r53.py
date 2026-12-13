#!/usr/bin/env python3
from pathlib import Path
import sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from grass_build_r53 import build_r53
def main():
    if len(sys.argv)!=3:
        print('usage: editor_full_map_adapter_r53.py <project.json> <output_dir>');return 2
    try:build_r53(Path(sys.argv[1]),Path(sys.argv[2]));return 0
    except Exception as e:print('R53 NATIVE GRASS BUILD FAIL:',e,file=sys.stderr);return 2
if __name__=='__main__':raise SystemExit(main())
