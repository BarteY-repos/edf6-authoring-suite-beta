#!/usr/bin/env python3
from pathlib import Path
import hashlib
from map_author_compiler import _make_lod_dds,_insert_into_primary_type_block

ROOT=Path(__file__).resolve().parents[2]
hd=(ROOT/'Project'/'Textures'/'r12_gui_material_albedo.dds').read_bytes()
lod,info=_make_lod_dds(hd)
assert hashlib.sha256(lod).hexdigest()=='5c9d0240f1f12edd664a1f2118837259ed2d91420d21624ca877fd21608d25ad'
assert (info['width'],info['height'],info['mips'],info['source_mip_start'])==(32,32,6,4)

# Synthetic version of the exact bug closed by R12F/R12G: a stale same-tidx
# resource exists after MODEL, but a new texture must be admitted to the first
# canonical contiguous type block, not appended beside the stale resource.
entries=[
 {'name':'a.lod.dds','tidx':0},{'name':'rockparts_00.lod.dds','tidx':0},{'name':'z.lod.dds','tidx':0},
 {'name':'a.dds','tidx':1},{'name':'rockparts_00.dds','tidx':1},{'name':'z.dds','tidx':1},
 {'name':'a.mdb','tidx':2},{'name':'z.mdb','tidx':2},
 {'name':'stale.dds','tidx':1},{'name':'stale.lod.dds','tidx':0},
]
pos=_insert_into_primary_type_block(entries,{'name':'r12_gui_material_albedo.lod.dds','tidx':0})
assert pos==1
pos=_insert_into_primary_type_block(entries,{'name':'r12_gui_material_albedo.dds','tidx':1})
assert pos==5
assert [e['name'] for e in entries[:4]]==['a.lod.dds','r12_gui_material_albedo.lod.dds','rockparts_00.lod.dds','z.lod.dds']
assert [e['name'] for e in entries[4:8]]==['a.dds','r12_gui_material_albedo.dds','rockparts_00.dds','z.dds']
print('PASS: R12F/R12G texture admission + exact R12B LOD contract')
