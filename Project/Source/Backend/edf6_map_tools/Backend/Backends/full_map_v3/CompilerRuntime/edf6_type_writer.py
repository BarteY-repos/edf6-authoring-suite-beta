"""Source-only EDF6 Havok 2020 TYPE-section writer from a symbolic schema JSON."""
from __future__ import annotations
from pathlib import Path
import json,struct
import sys
_HERE=Path(__file__).resolve().parent
if str(_HERE) not in sys.path: sys.path.insert(0,str(_HERE))
from hkvle import vle_write
from tagreader2015 import (OPT_FORMAT,OPT_SUBTYPE,OPT_VERSION,OPT_SIZE_ALIGN,OPT_FLAGS,
    OPT_DECLS,OPT_INTERFACES,OPT_ATTRIBUTE_STRING)

def leaf(sig:bytes, content:bytes)->bytes:
    return struct.pack('>I',0x40000000|(8+len(content)))+sig+content

def load_schema(path='/mnt/data/EDF6_HAVOK_2020_COLLISION_SCHEMA.json'):
    return json.loads(Path(path).read_text(encoding='utf-8'))

def build_type_section(schema)->bytes:
    types=sorted(schema['types'],key=lambda x:x['id'])
    assert [x['id'] for x in types]==list(range(1,len(types)+1))
    type_strings=[]; tix={}
    def ts(s):
        if s not in tix: tix[s]=len(type_strings);type_strings.append(s)
        return tix[s]
    field_strings=[]; fix={}
    def fs(s):
        if s not in fix: fix[s]=len(field_strings);field_strings.append(s)
        return fix[s]
    for t in types:
        ts(t['name'])
        for x in t['templates']: ts(x['name'])
        for m in t['members']: fs(m['name'])
    tst=b''.join(s.encode('utf-8')+b'\0' for s in type_strings)
    tna=bytearray(vle_write(len(types)+1))
    for t in types:
        tna+=vle_write(ts(t['name'])); tna+=vle_write(len(t['templates']))
        for x in t['templates']:
            tna+=vle_write(ts(x['name']))
            tna+=vle_write(x['type_id'] if x['value_kind']=='type' else x['value'])
    fst=b''.join(s.encode('utf-8')+b'\0' for s in field_strings)
    tbd=bytearray()
    for t in types:
        opt=t['optbits']; parent=t['parent_id']
        if not opt and not parent: continue
        tbd+=vle_write(t['id'])+vle_write(parent)+vle_write(opt)
        if opt&OPT_FORMAT:tbd+=vle_write(t['format'])
        if opt&OPT_SUBTYPE:tbd+=vle_write(t['subtype_id'])
        if opt&OPT_VERSION:tbd+=vle_write(t['version'])
        if opt&OPT_SIZE_ALIGN:tbd+=vle_write(t['byte_size'])+vle_write(t['alignment'])
        if opt&OPT_FLAGS:tbd+=vle_write(t['flags'])
        if opt&OPT_DECLS:
            tbd+=vle_write(len(t['members']) | (int(t.get('num_properties',0))<<16))
            for m in t['members']:
                tbd+=vle_write(fs(m['name']))+vle_write(m['flags'])
                if m['flags']&0x80:
                    # Schema extractor currently has no alignReq-bearing members in this corpus.
                    # Fail rather than silently emit an unknown value.
                    raise ValueError(f"member alignReq not captured: {t['name']}.{m['name']}")
                tbd+=vle_write(m['byte_offset'])+vle_write(m['type_id'])
        if opt&OPT_INTERFACES:
            tbd+=vle_write(len(t['interfaces']))
            for it in t['interfaces']:tbd+=vle_write(it['type_id'])+vle_write(it['offset'])
        if opt&OPT_ATTRIBUTE_STRING:tbd+=vle_write(t.get('attribute_id',0))
    children=leaf(b'TST1',tst)+leaf(b'TNA1',bytes(tna))+leaf(b'FST1',fst)+leaf(b'TBDY',bytes(tbd))+leaf(b'TPAD',b'')
    return struct.pack('>I',8+len(children))+b'TYPE'+children

if __name__=='__main__':
 import argparse,hashlib
 ap=argparse.ArgumentParser();ap.add_argument('-s','--schema',default='/mnt/data/EDF6_HAVOK_2020_COLLISION_SCHEMA.json');ap.add_argument('-o','--output',required=True);a=ap.parse_args()
 b=build_type_section(load_schema(a.schema));Path(a.output).write_bytes(b);print(len(b),hashlib.sha256(b).hexdigest())
