#!/usr/bin/env python3
from __future__ import annotations
import argparse, hashlib, json, struct, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
CR=HERE.parent/'full_map_v3'/'CompilerRuntime'
sys.path[:0]=[str(HERE),str(CR)]
from native_mapo_templates import extract_profile, append_p58_templates, append_t50_templates, parse_p58_groups, parse_t50_template


def sha(b): return hashlib.sha256(b).hexdigest()

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('mapb',type=Path);ap.add_argument('mapo',type=Path);ap.add_argument('--t1',type=int,action='append',required=True);ap.add_argument('--base-mapo',type=Path,required=True);ap.add_argument('--report',type=Path,required=True)
    a=ap.parse_args();mb=a.mapb.read_bytes();mo=a.mapo.read_bytes();profiles=[extract_profile(mb,mo,t1_index=i) for i in a.t1]
    # Re-emit only the native support semantics into the ordinary source-owned clean MAPO shell.
    base=a.base_mapo.read_bytes(); old_p50=struct.unpack_from('<I',base,0x50)[0]; out=bytearray(base[:old_p50])
    groups=[];seen=set()
    for p in profiles:
        for g in p['p58_groups']:
            k=g['template_sha256']
            if k not in seen:seen.add(k);groups.append(g)
    p58,c58,r58=append_p58_templates(out,groups)
    p50,c50,r50=append_t50_templates(out,[p['t50'] for p in profiles])
    struct.pack_into('<IIII',out,0x50,p50,c50,p58,c58)
    # Clean shell has three objects, matching this qualification batch.
    parsed_groups=parse_p58_groups(bytes(out))
    emitted_group_hashes=[parsed_groups[g['name'].casefold()]['template_sha256'] for g in groups]
    emitted_t50=[parse_t50_template(bytes(out),i)['template_sha256'] for i in range(len(profiles))]
    checks={
      'three_profiles':len(profiles)==3,
      'single_t2_template_each':all(p['proof']['single_t2_template'] for p in profiles),
      'single_slot_pattern_each':all(p['proof']['single_slot_pattern'] for p in profiles),
      'single_t50_template_each':all(p['proof']['single_t50_template'] for p in profiles),
      'p58_piece_counts':[sum(len(g['pieces']) for g in p['p58_groups']) for p in profiles]==[5,4,1] if a.t1==[14,16,30] else True,
      'emitted_p58_semantic_exact':emitted_group_hashes==[g['template_sha256'] for g in groups],
      'emitted_t50_semantic_exact':emitted_t50==[p['t50']['template_sha256'] for p in profiles],
    }
    rep={'schema':'EDF6_NATIVE_REUSE_V2_MAPO_TEMPLATE_QUALIFICATION_V1','status':'PASS' if all(checks.values()) else 'FAIL',
         'source':{'mapb':{'sha256':sha(mb),'bytes':len(mb)},'mapo':{'sha256':sha(mo),'bytes':len(mo)}},
         't1_indices':a.t1,'profiles':profiles,'emission':{'base_mapo_sha256':sha(base),'output_sha256':sha(bytes(out)),'bytes':len(out),'p58':r58,'p50':r50},'checks':checks}
    a.report.parent.mkdir(parents=True,exist_ok=True);a.report.write_text(json.dumps(rep,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps({'status':rep['status'],'checks':checks,'profiles':[{'t1':p['source_t1_index'],'placements':p['source_placement_count'],'profile':p['profile_template_sha256'],'p58':[g['template_sha256'] for g in p['p58_groups']],'t50':p['t50']['template_sha256']} for p in profiles]},indent=2))
    return 0 if rep['status']=='PASS' else 1
if __name__=='__main__': raise SystemExit(main())
