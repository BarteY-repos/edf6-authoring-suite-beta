#!/usr/bin/env python3
from __future__ import annotations
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from runtime_test_kit import build_runtime_test_kit

def main(argv=None)->int:
    ap=argparse.ArgumentParser(description='Create a fail-closed transactional EDF6 runtime-test kit from an already-PASS Map Tools Build.')
    ap.add_argument('project',help='project.json produced by Map Tools')
    ap.add_argument('build',help='Build directory containing BUILD_REPORT.json and runtime resources')
    ap.add_argument('--output',help='Destination ZIP; default: <Build>/EDF6_RUNTIME_TEST_KIT_<family>.zip')
    ap.add_argument('--carrier-pack',default='MissionPack09')
    ap.add_argument('--carrier-family',default='IG_FLOATINGISLANDS01')
    ap.add_argument('--carrier-profile',default='fine')
    ns=ap.parse_args(argv)
    try:
        r=build_runtime_test_kit(Path(ns.project),Path(ns.build),Path(ns.output) if ns.output else None,
                                 carrier_pack=ns.carrier_pack,carrier_family=ns.carrier_family,carrier_profile=ns.carrier_profile,addon_version='0.6.8')
    except Exception as e:
        print(json.dumps({'status':'FAIL','schema':'EDF6_MAP_TOOLS_RUNTIME_TEST_KIT_V1','error':str(e)},ensure_ascii=False,indent=2));return 1
    print(json.dumps(r,ensure_ascii=False,indent=2,sort_keys=True));return 0
if __name__=='__main__':raise SystemExit(main())
