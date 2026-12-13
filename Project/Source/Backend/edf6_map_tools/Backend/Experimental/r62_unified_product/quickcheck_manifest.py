from __future__ import annotations
import copy, json, tempfile
from pathlib import Path
from destructible_spec_v1 import load, validate


def run(root: Path) -> dict:
    original=json.loads((root/'Authoring'/'destructible_props.json').read_text(encoding='utf-8'))
    checks={}
    ok=validate(root,original)
    checks['valid_config_count']=1<=len(ok['props'])<=8
    sample=copy.deepcopy(original)
    sample['props']=[dict(original['props'][0],id='test_a'),dict(original['props'][0],id='test_b')]
    for n in (1,2,8):
        trial=copy.deepcopy(sample)
        trial['props']=[dict(sample['props'][i%2],id='test_'+str(i+1)) for i in range(n)]
        checks['valid_count_'+str(n)]=len(validate(root,trial)['props'])==n
    cases={
      'empty_list':lambda x:x.update(props=[]),
      'too_many':lambda x:x.update(props=[dict(x['props'][0],id='test_'+str(i)) for i in range(9)]),
      'duplicate_id':lambda x:x['props'][1].update(id=x['props'][0]['id']),
      'uppercase_id':lambda x:x['props'][0].update(id='BadName'),
      'path_escape':lambda x:x['props'][0].update(intact_obj='Sources/../../etc/passwd.obj'),
      'foreign_file':lambda x:x['props'][0].update(intact_obj='Authoring/destructible_props.json'),
      'win_abs_path':lambda x:x['props'][0].update(intact_obj='C:\\evil.obj'),
      'nonzero_rotation':lambda x:x['props'][0].update(rotation_deg=[1,0,0]),
      'null_position':lambda x:x['props'][0].update(position=[None,0,0]),
      'infinite_position':lambda x:x['props'][0].update(position=[float('inf'),0,0]),
      'unknown_keys':lambda x:x['props'][0].update(mass=500),
      'missing_obj':lambda x:x['props'][0].update(destroyed_obj='Sources/missing.obj'),
    }
    for name,change in cases.items():
        x=copy.deepcopy(sample);change(x)
        try: validate(root,x)
        except (ValueError,OSError,FileNotFoundError):checks['reject_'+name]=True
        else:checks['reject_'+name]=False
    with tempfile.TemporaryDirectory() as t:
        td=Path(t);(td/'Sources').mkdir()
        (td/'Sources'/'small.obj').write_text('o Foo\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n')
        x={'schema':original['schema'],'props':[dict(sample['props'][0],intact_obj='Sources/small.obj',destroyed_obj='Sources/small.obj')]}
        checks['synthetic_obj_accept']=len(validate(td,x)['props'])==1
        outside=td/'outside.obj';outside.write_text('o Outside\n')
        try:
            (td/'Sources'/'shortcut.obj').symlink_to(outside)
            x['props'][0]['intact_obj']='Sources/shortcut.obj'
            try:validate(td,x)
            except ValueError:checks['reject_symlink_escape']=True
            else:checks['reject_symlink_escape']=False
        except (OSError,NotImplementedError):checks['reject_symlink_escape']=None
    if any(v is False for v in checks.values()):raise AssertionError(checks)
    return {'status':'PASS','checks':checks,'count':len(checks)}

if __name__=='__main__':
    import sys
    root=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[1]
    print(json.dumps(run(root),indent=2,sort_keys=True))
