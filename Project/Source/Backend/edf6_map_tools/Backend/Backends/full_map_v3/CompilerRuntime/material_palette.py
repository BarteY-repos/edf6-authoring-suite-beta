"""Source-derived hknpMaterialPalette synthesis for EDF5->EDF6 MAD conversion.

The mapping is derived from paired EDF5/EDF6 mesh resources.  Storage-mesh
``Material.userData`` is a packed compatibility field in the retained corpus:
* low byte -> ``p_material`` (0 means omitted),
* bit/byte 8 value 1 -> ``p_penetration=1``,
* high word -> ``ai_cost`` (0 means omitted).

The composite cases are confirmed directly by the matched EDFROOM5 ->
EDFROOM601 pair: 0x10001/0x10002 map to material 1/2 plus ai_cost 1,
while 0x10000 and 0x20000 map to ai_cost 1/2.  Unknown reserved bits and
unsupported penetration values fail closed.
* hkpCompressedMeshShape::namedMaterials strings in this corpus encode the
  material class as a trailing _N token (e.g. \x04_3 -> p_material=3).
Static-compound palette entry names preserve the local palette index in the
JSON ``name`` member, matching paired CAVE/HEIGEN exports.
"""
from __future__ import annotations
from dataclasses import dataclass
import re, struct
from typing import Sequence

from scene_serializer import _material_common

@dataclass(frozen=True)
class PaletteSpec:
    variant_name: str
    configs: tuple[str, ...]

@dataclass(frozen=True)
class PaletteBuild:
    palette_item: int
    descriptor_item: int
    material_items: tuple[int, ...]
    configs: tuple[str, ...]


def storage_userdata_config(user_data: int) -> str:
    """Decode the independently reconstructed storage-material compatibility word.

    Observed/paired layout:
      bits  0..7   material class (0 = none)
      bits  8..15  penetration flag/value (only 0/1 currently evidenced)
      bits 16..31  AI traversal cost (0 = none)

    The function deliberately fails closed for a penetration value other than
    0/1 instead of inventing semantics.
    """
    u=int(user_data)
    if not 0 <= u <= 0xFFFFFFFF:
        raise ValueError(f'storage mesh material userData outside uint32: {u}')
    material=u & 0xFF
    penetration=(u >> 8) & 0xFF
    ai_cost=(u >> 16) & 0xFFFF
    if penetration not in (0,1):
        raise ValueError(f'unresolved storage mesh penetration field in userData=0x{u:08X}')
    terms=[]
    if material:
        terms.append(f'p_material={material};')
    if penetration:
        terms.append('p_penetration=1;')
    if ai_cost:
        terms.append(f'ai_cost={ai_cost};')
    return '{"hkConfig": "' + ''.join(terms) + '", "name": ""}'


def named_material_config(encoded_name: str, local_index: int) -> str:
    text=str(encoded_name).rstrip('\0')
    m=re.search(r'_(\d+)$', text)
    if not m:
        raise ValueError(f'unresolved hkpNamedMeshMaterial name {text!r}')
    value=int(m.group(1))
    # The leading control byte in paired files is value+1.  Validate it when
    # present so a different source naming grammar fails closed.
    if text and ord(text[0]) < 0x20 and ord(text[0]) != value + 1:
        raise ValueError(f'inconsistent named-material code {text!r}')
    return f'{{"hkConfig": "p_material={value};", "name": "{int(local_index)}"}}'


def palette_spec_from_storage(body_name: str, material_defs: Sequence[dict]) -> PaletteSpec | None:
    defs=[x for x in material_defs if isinstance(x,dict)]
    if not defs:
        return None
    # Paired direct MOPP meshes with no semantic material variation are
    # exported without a palette/PDR tags. Keep that compact neutral path.
    uds=[int(x.get('userData') or 0) for x in defs]
    if all(u == 0 for u in uds):
        return None
    return PaletteSpec(str(body_name), tuple(storage_userdata_config(u) for u in uds))


def palette_spec_from_named(body_name: str, named_materials: Sequence[dict]) -> PaletteSpec:
    defs=[x for x in named_materials if isinstance(x,dict)]
    if not defs:
        raise ValueError('static/compressed source palette has no named materials')
    return PaletteSpec(str(body_name), tuple(named_material_config(x.get('name') or '',i) for i,x in enumerate(defs)))


def serialize_material_palette(serializer, spec: PaletteSpec) -> PaletteBuild:
    if not spec.configs:
        raise ValueError('material palette needs at least one entry')
    mats=[]
    for cfg in spec.configs:
        rec=bytearray(60)
        _material_common(rec,friction=0.5,restitution=0.0,flags=0,is_exclusive=0,
                         name_item=serializer.str_item(cfg))
        mats.append(serializer.allocate_object('hknpRefMaterial',rec))
    raw=bytearray(12*len(mats))
    for i,item in enumerate(mats):
        struct.pack_into('<IIH2x',raw,i*12,0,item,0xFFFF)
    desc=serializer.allocate_array('hknpMaterialDescriptor',len(mats),raw,alignment=4)
    pal=serializer.allocate_object('hknpMaterialPalette',struct.pack('<I',desc))
    return PaletteBuild(pal,desc,tuple(mats),tuple(spec.configs))
