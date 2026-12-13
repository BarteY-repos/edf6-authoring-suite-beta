#!/usr/bin/env python3
from __future__ import annotations
import argparse, hashlib, json, struct
from pathlib import Path

R45_SCHEMA='EDF6_MAP_STUDIO_GRASS_SEMANTICS_R45'
AUTHORING_SCHEMA='EDF6_NATIVE_GRASS_AUTHORING_V1_DRAFT'
CANONICAL_SPECIES='sk_grassleaf504a'
CANONICAL_SLOT=0
KNOWN_HEIGEN_REGISTRY={
    'sk_flower501':1,
    'sk_flower502':4,
    'sk_grassleaf501a':0,
    'sk_grassleaf502a':2,
    'sk_grassleaf503a':3,
}

def sha(b:bytes)->str: return hashlib.sha256(b).hexdigest()
def i32(b,o): return struct.unpack_from('<i',b,o)[0]
def u32(b,o): return struct.unpack_from('<I',b,o)[0]
def utf16z(b,o):
    if o<0 or o>=len(b) or o&1: raise ValueError(f'bad utf16 offset 0x{o:X}')
    e=o
    while e+2<=len(b) and b[e:e+2]!=b'\0\0': e+=2
    if e+2>len(b): raise ValueError('unterminated utf16')
    return b[o:e].decode('utf-16le')

def parse_marc_blocks(mac:bytes)->dict[str,bytes]:
    if len(mac)<0x24 or mac[:4]!=b'MARC': raise ValueError('not MARC')
    count=u32(mac,0x18)
    if not 0<count<128: raise ValueError(f'bad block count {count}')
    desc=len(mac)-count*24
    out={}
    for n in range(count):
        o=desc+n*24
        rel,data_off,size=struct.unpack_from('<iII',mac,o)
        name=utf16z(mac,o+rel)
        if data_off+size>len(mac): raise ValueError(f'block OOB {name}')
        if name.casefold() in out: raise ValueError(f'duplicate block {name}')
        out[name.casefold()]=mac[data_off:data_off+size]
    return out

def parse_grass_merge(sgo:bytes)->dict[str,int]:
    if len(sgo)<32 or sgo[:4]!=b'SGO\0': raise ValueError('not classic SGO')
    _magic,version,var_count,var_off,name_count,names_off,_z,_strings=struct.unpack_from('<8I',sgo,0)
    if version!=258 or var_count!=name_count: raise ValueError('unexpected grass.merge header')
    vals=[]
    for i in range(var_count):
        typ,size,raw=struct.unpack_from('<III',sgo,var_off+i*12)
        if (typ,size)!=(1,4): raise ValueError(f'row {i} not int32')
        vals.append(struct.unpack('<i',struct.pack('<I',raw))[0])
    names=[]
    for i in range(name_count):
        o=names_off+i*8; rel,idx=struct.unpack_from('<iI',sgo,o)
        if idx!=i: raise ValueError('non-canonical name index')
        names.append(utf16z(sgo,o+rel))
    return dict(zip(names,vals))

def t1_rows(mapb:bytes):
    if len(mapb)<0x28 or mapb[:4]!=b'MAPB': raise ValueError('not MAPB')
    t1_off,t1_count,t2_off,_=struct.unpack_from('<4I',mapb,0x18)
    if not t1_count: return []
    span=t2_off-t1_off
    if span<=0 or span%t1_count: raise ValueError('bad T1 span')
    stride=span//t1_count
    rows=[]
    for idx in range(t1_count):
        o=t1_off+idx*stride
        rel=i32(mapb,o+0x0c)
        name='' if rel in (0,-1) else utf16z(mapb,o+0x0c+rel)
        rows.append({'index':idx,'class':u32(mapb,o),'identity':name})
    return rows

def class_census(mac_path:Path):
    mac=mac_path.read_bytes(); blocks=parse_marc_blocks(mac)
    mapb=blocks.get('map.mapb')
    if mapb is None: raise ValueError(f'{mac_path.name}: no map.mapb')
    rows=t1_rows(mapb)
    hist={}
    examples={}
    for r in rows:
        k=str(r['class']); hist[k]=hist.get(k,0)+1
        examples.setdefault(k,[])
        if len(examples[k])<12: examples[k].append(r['identity'])
    merge=blocks.get('grass.merge.sgo')
    return {
        'file':mac_path.name,'bytes':len(mac),'sha256':sha(mac),
        't1_count':len(rows),'class_histogram':hist,'class_examples':examples,
        'has_grass_merge':merge is not None,
        'grass_merge':parse_grass_merge(merge) if merge else None,
        'has_grb_block':any(n.endswith('.grb') for n in blocks),
        'grb_blocks':[n for n in blocks if n.endswith('.grb')],
        'block_names':sorted(blocks),
    }

def validate_authoring(obj:dict)->list[str]:
    issues=[]
    if obj.get('schema') not in (None,AUTHORING_SCHEMA): issues.append('unsupported schema')
    species=obj.get('species') or [{'asset':CANONICAL_SPECIES,'slot':CANONICAL_SLOT}]
    if len(species)!=1: issues.append('region GrassDens2Small profile supports exactly one species; native HEIGEN multi-species registry is a distinct pathway')
    elif species:
        asset=str(species[0].get('asset','')); slot=int(species[0].get('slot',-999))
        if slot!=0: issues.append('region GrassDens2Small V1 requires slot 0')
        if asset!=CANONICAL_SPECIES and not bool(obj.get('experimental_species_substitution',False)):
            issues.append(f'only {CANONICAL_SPECIES} has an exact native GrassDens2Small GRB oracle; alternate species requires explicit experimental_species_substitution=true and remains runtime-pending')
    mode=str(obj.get('exclusion_mode','explicit_region_geometry'))
    if mode!='explicit_region_geometry': issues.append('unsupported exclusion_mode; T1 class rewriting is object-role dispatch, not a generic grass mask')
    if any(k in obj for k in ('grass_class','exclude_t1_class','surface_class_mask')):
        issues.append('class-based grass exclusion is forbidden by R45 policy')
    regions=obj.get('regions')
    if not isinstance(regions,list) or not regions: issues.append('at least one explicit grass region is required')
    else:
        for i,r in enumerate(regions):
            pts=r.get('points') if isinstance(r,dict) else None
            if not isinstance(pts,list) or len(pts)<3: issues.append(f'region[{i}] must contain >=3 points')
    return issues

def build_report(args):
    maps=[class_census(Path(p)) for p in (args.desert_mac,args.heigen_mac,args.nw_mac)]
    by={x['file']:x for x in maps}
    heigen=next(x for x in maps if 'HEIGEN' in x['file'].upper())
    desert=next(x for x in maps if 'DESERT' in x['file'].upper())
    assertions={
      'heigen_registry_exact': heigen['grass_merge']==KNOWN_HEIGEN_REGISTRY,
      'heigen_has_no_grb_block': not heigen['has_grb_block'],
      'desert_has_region_grb': desert['has_grb_block'],
      'class6_is_broad_object_class': all('6' in x['class_histogram'] for x in maps),
      'class3_and_class6_coexist': all(('3' in x['class_histogram'] and '6' in x['class_histogram']) for x in maps),
    }
    # Class 6 diversity guard: require at least one obviously non-terrain identity in >=2 maps.
    diversity=0
    for x in maps:
        ex=[n.casefold() for n in x['class_examples'].get('6',[]) if n]
        if any(tok in n for n in ex for tok in ('light','bench','tank','cone','exit','sign','bus','drum','rock')): diversity+=1
    assertions['class6_diverse_nonterrain_examples']=diversity>=2
    status='PASS' if all(assertions.values()) else 'FAIL'
    return {
      'schema':R45_SCHEMA,'date':'2026-10-16','status':status,
      'native_maps':maps,'assertions':assertions,
      'evidence_classes':{
        'desert_region_grb':{
          'classification':'NATIVE_EXACT_FIXED_PROFILE__SOURCE_OWNED_OFFLINE_CLOSED__RUNTIME_PENDING',
          'canonical_species':CANONICAL_SPECIES,'slot':0,
          'semantics':'explicit polygon region -> MAPB/RMPA + fixed GrassDens2Small GRB'
        },
        'heigen_registry_only':{
          'classification':'NATIVE_EXACT_GLOBAL_REGISTRY__SPECIES_SELECTION_CONSUMER_UNPROVEN',
          'registry':KNOWN_HEIGEN_REGISTRY,
          'semantics':'five-name global registry exists without an explicit .grb MAC block; do not infer Desert multi-species region semantics'
        }
      },
      'product_policy':{
        'supported_offline':'explicit inclusion regions with fixed GrassDens2Small profile and exact canonical species',
        'experimental_only':'alternate single species with same recovered fixed rules; explicit opt-in; runtime pending',
        'rejected':'multi-species region-GRB authoring or T1-class grass exclusion',
        'reason':'class 3/6 encode terrain/authored-static object roles in maintained core and are not generic grass-mask bits'
      }
    }

def selftest():
    base={'schema':AUTHORING_SCHEMA,'species':[{'asset':CANONICAL_SPECIES,'slot':0}], 'regions':[{'name':'r','points':[[0,0,0],[0,0,10],[10,0,0]]}]}
    tests=[]
    def t(name,obj,want_ok):
        issues=validate_authoring(obj); ok=not issues
        tests.append({'name':name,'pass':ok==want_ok,'issues':issues})
    t('canonical_exact',dict(base),True)
    x=json.loads(json.dumps(base)); x['species']=[{'asset':'sk_grassleaf501a','slot':0}]; t('alternate_without_optin_rejected',x,False)
    x['experimental_species_substitution']=True; t('alternate_explicit_experimental',x,True)
    x=json.loads(json.dumps(base)); x['species']=[{'asset':CANONICAL_SPECIES,'slot':0},{'asset':'sk_grassleaf501a','slot':1}]; t('multispecies_rejected',x,False)
    x=json.loads(json.dumps(base)); x['exclusion_mode']='t1_class'; x['exclude_t1_class']=6; t('class_exclusion_rejected',x,False)
    x=json.loads(json.dumps(base)); x['species'][0]['slot']=2; t('nonzero_slot_rejected',x,False)
    x=json.loads(json.dumps(base)); x['regions']=[]; t('empty_regions_rejected',x,False)
    return {'status':'PASS' if all(v['pass'] for v in tests) else 'FAIL','tests':tests,'count':len(tests)}

def main():
    ap=argparse.ArgumentParser()
    sub=ap.add_subparsers(dest='cmd',required=True)
    c=sub.add_parser('census'); c.add_argument('--desert-mac',required=True); c.add_argument('--heigen-mac',required=True); c.add_argument('--nw-mac',required=True); c.add_argument('--out')
    v=sub.add_parser('validate'); v.add_argument('json_file')
    sub.add_parser('selftest')
    a=ap.parse_args()
    if a.cmd=='selftest': out=selftest()
    elif a.cmd=='validate':
        obj=json.loads(Path(a.json_file).read_text(encoding='utf-8')); issues=validate_authoring(obj); out={'status':'PASS' if not issues else 'REJECT','issues':issues}
    else:
        out=build_report(a)
        if a.out: Path(a.out).write_text(json.dumps(out,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps(out,indent=2,ensure_ascii=False))
    return 0 if out['status']=='PASS' else 2
if __name__=='__main__': raise SystemExit(main())
