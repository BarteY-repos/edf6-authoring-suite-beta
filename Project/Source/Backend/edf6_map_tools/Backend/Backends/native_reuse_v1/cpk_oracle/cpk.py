from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from . import cri_utf, cri_layla

@dataclass(frozen=True)
class Entry:
    path:str; offset:int; packed_size:int; extracted_size:int; compressed:bool; id:int=-1

def _packet(f,offset:int,expected:bytes):
    f.seek(offset); h=f.read(16)
    if len(h)!=16 or h[:4]!=expected: raise ValueError(f'expected {expected!r} at 0x{offset:X}')
    size=int.from_bytes(h[8:16],'little')
    if not 8<=size<=256*1024*1024: raise ValueError('unreasonable CPK packet size')
    b=f.read(size)
    if len(b)!=size: raise ValueError('short CPK packet read')
    return cri_utf.parse(b)

def index(path:str|Path):
    path=Path(path)
    with path.open('rb') as f:
        length=path.stat().st_size
        cpk=_packet(f,0,b'CPK ')
        if not cpk['rows']: raise ValueError('CPK header has no rows')
        h=cpk['rows'][0]
        toc_off=int(h.get('TocOffset',-1) if h.get('TocOffset') is not None else -1)
        content_off=int(h.get('ContentOffset',-1) if h.get('ContentOffset') is not None else -1)
        if toc_off<0: raise ValueError('TOC-less CPK not supported by this bounded oracle extractor')
        if content_off<0: raise ValueError('invalid ContentOffset')
        toc=_packet(f,toc_off,b'TOC '); out=[]
        valid_rows=[r for r in toc['rows'] if (r.get('FileName') or '') and r.get('FileOffset') is not None]
        if not valid_rows: raise ValueError('CPK TOC has no file rows')
        min_ro=min(int(r.get('FileOffset')) for r in valid_rows)
        baseline=content_off-min_ro
        for row in toc['rows']:
            fn=row.get('FileName') or ''
            if not fn: continue
            dn=(row.get('DirName') or '').replace('\\','/').strip().strip('/')
            fn=str(fn).replace('\\','/').strip().lstrip('/')
            rel=fn if not dn else dn+'/'+fn
            ps=int(row.get('FileSize') or 0); es=int(row.get('ExtractSize') or ps); ro=int(row.get('FileOffset') if row.get('FileOffset') is not None else -1)
            ao=baseline+ro
            if ro<0 or ao<0 or ao+ps>length: raise ValueError(f'entry outside CPK: {rel}')
            out.append(Entry(rel,ao,ps,es,ps!=es,int(row.get('ID') if row.get('ID') is not None else -1)))
        return {'path':str(path),'entries':out,'declared_files':int(h.get('Files') or 0),'toc_offset':toc_off,'content_offset':content_off,
                'cpk_utf_encrypted':cpk['encrypted'],'toc_utf_encrypted':toc['encrypted']}

def read_entry(index_info,entry:Entry)->bytes:
    with Path(index_info['path']).open('rb') as f:
        f.seek(entry.offset); b=f.read(entry.packed_size)
    if len(b)!=entry.packed_size: raise ValueError('short entry read')
    if not entry.compressed: return b
    return cri_layla.decompress(b,entry.extracted_size)
