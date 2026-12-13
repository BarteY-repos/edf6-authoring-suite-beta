#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
import workspace_manifest as wm

def main(argv=None)->int:
    ap=argparse.ArgumentParser(description='Validate EDF6 Map Tools -> Mission Studio Workspace V1 without mutating it.')
    ap.add_argument('path',help='Build directory or EDF6_MAP_TOOLS_WORKSPACE.json')
    ap.add_argument('--no-resource-bytes',action='store_true',help='Validate structure only; do not read/hash resource bytes')
    ns=ap.parse_args(argv)
    p=Path(ns.path).expanduser().resolve()
    if p.is_dir():p=p/wm.FILENAME
    try:
        m=wm.validate_workspace_manifest(p,verify_resources=not ns.no_resource_bytes)
    except Exception as e:
        print(json.dumps({'status':'FAIL','schema':'EDF6_MAP_TOOLS_WORKSPACE_VALIDATION_V1','error':str(e)},ensure_ascii=False,indent=2))
        return 1
    roles={}
    for r in m['build']['resources']:roles[r['role']]=roles.get(r['role'],0)+1
    print(json.dumps({
        'status':'PASS','schema':'EDF6_MAP_TOOLS_WORKSPACE_VALIDATION_V1',
        'workspace_schema':m['schema'],'project_id':m['project'].get('id'),'map_family':m['project'].get('map_family'),
        'resources':len(m['build']['resources']),'roles':roles,
        'assets':len(m['scene']['assets']),'instances':len(m['scene']['instances']),
        'navigation_runtime_files':m['navigation']['runtime_files'],
        'resource_bytes_verified':not ns.no_resource_bytes,
    },ensure_ascii=False,indent=2,sort_keys=True))
    return 0

if __name__=='__main__':raise SystemExit(main())
