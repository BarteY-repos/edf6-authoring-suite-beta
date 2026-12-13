#!/usr/bin/env python3
"""Source-faithful EDF5 NVMD 0x120 -> EDF6 NVMD 0x130 compatibility migration.

Independent format rules established from paired CAVE/HEIGEN/EUROPE files:
- 0x2c-byte little-endian DMVN header (11 u32s).
- section A: u2 * uint16, unchanged.
- section B: u5 records; EDF5 record is uint32, EDF6 record is
  {uint32 state, float32 parameter} (4 -> 8 bytes per record).
- section C: u7 * 6-byte uint16[3] records; preserve the source multiset and
  canonicalize target order descending by (field2, field1, field0).
- section D: u10 * uint32, unchanged.
- target version is 0x130.
- target u3 is normalized to u2 - 1 (or 0 for empty A).

The EDF6-added section-B float is nonzero in some native rebakes, but no exact
source-only derivation has yet been proven.  The compatibility profile writes
0.0 while preserving the entire source record graph.  This is an explicit
behavioral compatibility default, not a native-equivalence claim.
"""
from __future__ import annotations
import argparse, hashlib, json, struct
from pathlib import Path

MAGIC=b'DMVN'; V5=0x120; V6=0x130; HEADER=0x2c

def parse_header(b:bytes):
    if len(b)<HEADER or b[:4]!=MAGIC: raise ValueError('not NVMD/DMVN')
    u=list(struct.unpack_from('<11I',b,0))
    return u

def validate_layout(b:bytes, version:int|None=None):
    u=parse_header(b)
    if version is not None and u[1]!=version: raise ValueError(f'version 0x{u[1]:x} != 0x{version:x}')
    b_stride=4 if u[1]==V5 else 8 if u[1]==V6 else None
    if b_stride is None: raise ValueError(f'unsupported NVMD version 0x{u[1]:x}')
    exp6=u[4]+u[2]*2
    exp8=u[6]+u[5]*b_stride
    exp9=u[8]+u[7]*6
    end=u[9]+u[10]*4
    errs=[]
    if u[4]!=HEADER: errs.append(f'A offset {u[4]} != {HEADER}')
    if u[6]!=exp6: errs.append(f'B offset {u[6]} != A end {exp6}')
    if u[8]!=exp8: errs.append(f'C offset {u[8]} != B end {exp8}')
    if u[9]!=exp9: errs.append(f'D offset {u[9]} != C end {exp9}')
    if end!=len(b): errs.append(f'file end {len(b)} != D end {end}')
    return {'header':u,'b_stride':b_stride,'errors':errs,'pass':not errs}

def canonicalize_section_c(raw: bytes, count: int) -> bytes:
    if len(raw) != count * 6:
        raise ValueError(f'section C size {len(raw)} != count*6 {count*6}')
    rows = [struct.unpack_from('<3H', raw, i * 6) for i in range(count)]
    rows.sort(key=lambda x: (x[2], x[1], x[0]), reverse=True)
    return b''.join(struct.pack('<3H', *row) for row in rows)


def convert_bytes(src:bytes, *, added_float:float=0.0)->bytes:
    chk=validate_layout(src,V5)
    if not chk['pass']: raise ValueError('; '.join(chk['errors']))
    u=chk['header']
    A=src[u[4]:u[6]]
    B=src[u[6]:u[8]]
    C=canonicalize_section_c(src[u[8]:u[9]], u[7])
    D=src[u[9]:]
    if len(B)!=u[5]*4: raise AssertionError('source B size')
    outB=bytearray()
    for i in range(u[5]):
        state=struct.unpack_from('<I',B,i*4)[0]
        outB += struct.pack('<If',state,float(added_float))
    v=u[:]
    v[1]=V6
    v[3]=max(0,v[2]-1)
    v[4]=HEADER
    v[6]=v[4]+v[2]*2
    v[8]=v[6]+v[5]*8
    v[9]=v[8]+v[7]*6
    out=bytearray(struct.pack('<11I',*v))+A+outB+C+D
    ck=validate_layout(out,V6)
    if not ck['pass']: raise AssertionError('; '.join(ck['errors']))
    return bytes(out)

def report(src:bytes,out:bytes):
    s=parse_header(src);t=parse_header(out)
    return {
      'source_size':len(src),'output_size':len(out),
      'source_version':hex(s[1]),'target_version':hex(t[1]),
      'counts':{'A':s[2],'B':s[5],'C':s[7],'D':s[10]},
      'source_u3':s[3],'target_u3':t[3],
      'section_offsets_target':{'A':t[4],'B':t[6],'C':t[8],'D':t[9]},
      'source_sha256':hashlib.sha256(src).hexdigest(),
      'output_sha256':hashlib.sha256(out).hexdigest(),
      'added_b_float_policy':'zero_compatibility_default_unresolved_native_semantics',
      'section_c_policy':'preserve_source_multiset_sort_desc_field2_field1_field0',
      'source_records_preserved':'A/B-state/C-multiset/D preserved; C ordering canonicalized',
    }

def main():
    ap=argparse.ArgumentParser();ap.add_argument('source',type=Path);ap.add_argument('output',type=Path);ap.add_argument('--report',type=Path)
    a=ap.parse_args();src=a.source.read_bytes();out=convert_bytes(src);a.output.write_bytes(out);rep=report(src,out)
    if a.report:a.report.write_text(json.dumps(rep,indent=2)+'\n')
    print(json.dumps(rep,indent=2))
if __name__=='__main__':main()
