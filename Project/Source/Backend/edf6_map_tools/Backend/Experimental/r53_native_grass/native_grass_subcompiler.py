#!/usr/bin/env python3
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path
from grass_region_codec import Vec3,Region,build_semantic_regions,encode_mapb_section,rmpa_route_sidecar
from grass_sgo_builders import build_grass_merge_registry,build_grassdens2small_profile,canonical_selftest

SCHEMA='EDF6_NATIVE_GRASS_AUTHORING_V1_DRAFT'

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('project',type=Path); ap.add_argument('output_dir',type=Path); a=ap.parse_args()
    src=json.loads(a.project.read_text(encoding='utf-8'))
    if src.get('schema') not in (None,SCHEMA): raise ValueError('unsupported schema')
    species=src.get('species') or [{'asset':'sk_grassleaf504a','slot':0}]
    if len(species)!=1:
        raise ValueError('GrassDens2Small V1 is intentionally fail-closed to one GRB species pending multi-species rule semantics')
    asset=str(species[0]['asset']); slot=int(species[0].get('slot',0))
    if slot!=0:
        raise ValueError('GrassDens2Small V1 requires the sole GRB species at slot 0')
    regions=[Region(str(r.get('name',f'region_{i+1:02d}')),tuple(Vec3(*map(float,p)) for p in r['points'])) for i,r in enumerate(src['regions'])]
    ir=build_semantic_regions(regions)
    resource_name=str(src.get('density_resource','ig_grassdens_custom'))
    mapb_blob,mapb_rep=encode_mapb_section(ir,resource_name)
    rmpa=rmpa_route_sidecar(ir,str(src.get('group_prefix','grass_custom')))
    merge=build_grass_merge_registry([(asset,slot)])
    grb=build_grassdens2small_profile(asset)
    out=a.output_dir; out.mkdir(parents=True,exist_ok=True)
    files={
      'grass.merge.sgo':merge,
      f'{resource_name}.grb':grb,
      'GRASS_MAPB_REGION_SECTION.bin':mapb_blob,
    }
    for n,b in files.items(): (out/n).write_bytes(b)
    (out/'GRASS_REGION_IR.json').write_text(json.dumps(ir,indent=2),encoding='utf-8')
    (out/'GRASS_RMPA_ROUTES.json').write_text(json.dumps(rmpa,indent=2),encoding='utf-8')
    manifest={
      'schema':'EDF6_NATIVE_GRASS_SUBCOMPILER_OUTPUT_V1',
      'status':'OFFLINE_SOURCE_OWNED_SUBSYSTEM_PASS__FULL_MAP_INTEGRATION_AND_RUNTIME_PENDING',
      'input_schema':SCHEMA,
      'profile':'grassdens2small_fixed_v1',
      'species':species,
      'regions':len(regions),
      'vertices_excluding_reserved_zero':sum(len(r.points) for r in regions),
      'triangles':sum(len(r['triangles']) for r in ir['regions']),
      'files':{n:{'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()} for n,b in files.items()},
      'mapb_section':mapb_rep,
      'canonical_sgo_selftest':canonical_selftest(),
      'boundaries':[
        'This emits the recovered grass subsystem components, not a complete MAPB/MAC map.',
        'GRB numeric parameter names are not promoted; the fixed recovered GrassDens2Small profile is used.',
        'Newly-authored native-grass runtime acceptance is pending.',
        'Surface-class/exclusion authoring remains separate from region geometry.',
      ]
    }
    (out/'NATIVE_GRASS_BUILD_MANIFEST.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(json.dumps(manifest,indent=2))
if __name__=='__main__': main()
