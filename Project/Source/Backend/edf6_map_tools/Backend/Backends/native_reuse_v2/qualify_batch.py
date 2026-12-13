#!/usr/bin/env python3
from __future__ import annotations

import argparse, hashlib, json, struct, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CR = HERE.parent/'full_map_v3'/'CompilerRuntime'
TOOLS = HERE.parent/'full_map_v3'/'Tools'
sys.path[:0] = [str(HERE), str(CR), str(TOOLS)]

from tagreader2015 import TagReader
from havok2020_serializer import load_mad_payload
from map_author_compiler import typ_size
from mad_import import import_native_bodies


def _off(r, i): return r.dataStart + r.items[i].offset

def _name(r, idx):
    if not idx: return ''
    it=r.items[idx]; raw=r.d[_off(r,idx):_off(r,idx)+it.count]
    return bytes(raw).split(b'\0',1)[0].decode('utf-8','replace')

def resolve_exact_body_indices(native: Path, exact_names: list[str]) -> list[int]:
    r=TagReader(load_mad_payload(native))
    sy=next(i for i,it in enumerate(r.items) if i and it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1)
    ba=struct.unpack_from('<I',r.d,_off(r,sy)+8)[0]; stride=typ_size(r.items[ba].typ)
    found={}
    for i in range(r.items[ba].count):
        p=_off(r,ba)+i*stride; n=_name(r,struct.unpack_from('<I',r.d,p+20)[0])
        if n in exact_names:
            if n in found: raise ValueError(f'duplicate body identity {n}')
            found[n]=i
    missing=[n for n in exact_names if n not in found]
    if missing: raise ValueError(f'missing exact body identities {missing}')
    return [found[n] for n in exact_names]

def inspect(path: Path) -> dict:
    r=TagReader(load_mad_payload(path))
    sy=next(i for i,it in enumerate(r.items) if i and it.typ and it.typ.name=='hknpPhysicsSystemData' and it.count==1)
    so=_off(r,sy); ma,mo,ba=struct.unpack_from('<III',r.d,so)
    ml=next(i for i,it in enumerate(r.items) if i and it.typ and it.typ.name=='hknpMotionPropertiesLibrary' and it.count==1)
    mlo=_off(r,ml); pool,head,alloc,peak=struct.unpack_from('<4I',r.d,mlo)
    mstride=typ_size(r.items[mo].typ); mraw=r.d[_off(r,mo):_off(r,mo)+r.items[mo].count*mstride]
    pstride=typ_size(r.items[pool].typ); praw=r.d[_off(r,pool):_off(r,pool)+r.items[pool].count*pstride]
    body_stride=typ_size(r.items[ba].typ); bodies=[]
    for i in range(r.items[ba].count):
        p=_off(r,ba)+i*body_stride
        bodies.append({'i':i,'name':_name(r,struct.unpack_from('<I',r.d,p+20)[0]),
                       'material_id':struct.unpack_from('<H',r.d,p+16)[0], 'quality_id':r.d[p+18],
                       'motion_type':r.d[p+32], 'motion_properties_id':struct.unpack_from('<H',r.d,p+124)[0]})
    return {
        'motion_count':r.items[mo].count,
        'motion_sha256':[hashlib.sha256(bytes(mraw[i*mstride:(i+1)*mstride])).hexdigest() for i in range(r.items[mo].count)],
        'motion_pool':{'capacity':r.items[pool].count,'allocated':alloc,'peak':peak,'head':head,'head_hex':f'0x{head:08x}',
                       'slot_sha256':[hashlib.sha256(bytes(praw[i*pstride:(i+1)*pstride])).hexdigest() for i in range(min(r.items[pool].count,4))]},
        'body_count':r.items[ba].count,'bodies':bodies,
    }

def run_audits(mad: Path, outdir: Path) -> dict:
    cmds=[
        [sys.executable,str(CR/'audit_mad_wire.py'),str(mad),'--report',str(outdir/'MAD_WIRE.json')],
        [sys.executable,str(CR/'audit_first_primitive_index.py'),str(mad),'--module-dir',str(CR),'--json',str(outdir/'MAD_FPI.json')],
        [sys.executable,str(CR/'audit_all_compressed_mesh_broadphase.py'),str(mad),'--out',str(outdir/'MAD_BROADPHASE.json')],
    ]
    rows=[]
    for cmd in cmds:
        cp=subprocess.run(cmd,capture_output=True,text=True)
        rows.append({'tool':Path(cmd[1]).name,'returncode':cp.returncode,'stdout_tail':cp.stdout[-2000:],'stderr_tail':cp.stderr[-2000:]})
        if cp.returncode: raise RuntimeError(f'{Path(cmd[1]).name} failed\n{cp.stdout}\n{cp.stderr}')
    return {'status':'PASS','runs':rows}

def main():
    ap=argparse.ArgumentParser();ap.add_argument('authored',type=Path);ap.add_argument('native',type=Path);ap.add_argument('out',type=Path);ap.add_argument('--report',type=Path,required=True)
    a=ap.parse_args(); a.out.parent.mkdir(parents=True,exist_ok=True)
    names=[
      'eu1_nw_dentei01.polymsh',
      'eu1_nw_dentei01_hk.polymsh','eu1_nw_dentei01_hk.polymsh_detached','eu1_nw_dentei01_hk.polymsh_detached1','eu1_nw_dentei01_hk.polymsh_detached2',
      'eu1_ym_eusignal01.cylinder',
      'eu1_ym_eusignal01_hk.polymsh','eu1_ym_eusignal01_hk.polymsh_detached','eu1_ym_eusignal01_hk.polymsh_detached1','eu1_ym_eusignal01_hk.polymsh_detached2','eu1_ym_eusignal01_hk.polymsh_detached3',
      'ym_so_sin_parkbench01.ym_so_sin_ParkBench01',
      'ym_so_sin_parkbench01_hk.ym_so_sin_ParkBench01']
    indices=resolve_exact_body_indices(a.native,names)
    base=inspect(a.authored); rep=import_native_bodies(authored_mad=a.authored,native_mad=a.native,source_body_indices=indices,out=a.out); final=inspect(a.out)
    rep['qualification']={'source_body_names':names,'base':base,'final':final}
    expected='72c23de89fd300b7d0aaf9903fed8ec0ba2a6cf5c97efe8bd69b5acb9dff6f02'
    checks={
      'motion_count_3':final['motion_count']==3,
      'motion0_unchanged':final['motion_sha256'][0]==base['motion_sha256'][0],
      'motion1_unchanged':final['motion_sha256'][1]==base['motion_sha256'][1],
      'motion2_exact_native':final['motion_sha256'][2]==expected,
      'pool_slot2_exact_native':final['motion_pool']['slot_sha256'][2]==expected,
      'pool_allocated_3':final['motion_pool']['allocated']==3,
      'pool_peak_2':final['motion_pool']['peak']==2,
      'pool_head_exact':final['motion_pool']['head']==0x02000003,
      'authored_rows_unchanged':bool(rep['authored_body_rows_byte_identical_in_new_array']),
    }
    imported=final['bodies'][-13:]
    checks['all_imported_body_ids_valid']=all(
      0 <= b['material_id'] < 1 and 0 <= b['quality_id'] < 32 and
      (b['motion_properties_id']==0xffff if b['motion_type']!=2 else 0 < b['motion_properties_id'] < final['motion_count'])
      for b in imported)
    rep['qualification']['checks']=checks
    if not all(checks.values()): raise RuntimeError('qualification checks failed: '+json.dumps(checks,indent=2))
    rep['qualification']['audits']=run_audits(a.out,a.out.parent)
    rep['qualification']['status']='PASS'
    a.report.write_text(json.dumps(rep,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps({'status':'PASS','output_sha256':rep['output_sha256'],'checks':checks},indent=2))
if __name__=='__main__': raise SystemExit(main())
