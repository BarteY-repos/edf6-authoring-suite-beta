from __future__ import annotations
from pathlib import Path
import re
import bpy

ALBEDO_NODE = 'EDF6_Albedo'
NORMAL_NODE = 'EDF6_Normal'
RMO_NODE = 'EDF6_RMO'
NORMALMAP_NODE = 'EDF6_NormalMap'
SEPARATE_NODE = 'EDF6_RMO_Channels'
OCCLUSION_NODE = 'EDF6_Occlusion'
DIRT_NODE = 'EDF6_Dirt'
UV0_NODE = 'EDF6_UV0_BASE'
UV1_NODE = 'EDF6_UV1_OCCLUSION'
UV2_NODE = 'EDF6_UV2_MACRO'


def _safe_resource_name(path: str) -> str:
    stem = Path(path).stem or 'texture'
    stem = re.sub(r'[^A-Za-z0-9_.-]+', '_', stem).strip('._-') or 'texture'
    return stem + '.dds'


def _socket(node, name, fallback_index=None):
    s = node.inputs.get(name) if hasattr(node, 'inputs') else None
    if s is not None:
        return s
    if fallback_index is not None and hasattr(node, 'inputs') and len(node.inputs) > fallback_index:
        return node.inputs[fallback_index]
    return None


def _find_or_new(nodes, bl_idname: str, name: str):
    n = nodes.get(name)
    if n is not None and n.bl_idname == bl_idname:
        return n
    if n is not None:
        n.name = name + '_old'
    n = nodes.new(bl_idname)
    n.name = name
    n.label = name
    return n


def ensure_standard_pbr_nodes(mat):
    """Create a non-destructive Standard PBR authoring scaffold.

    Existing user links are not replaced. The helper creates named image nodes so the
    EDF6 path sync can discover files deterministically.
    """
    mat.use_nodes = True
    nt = mat.node_tree
    nodes, links = nt.nodes, nt.links

    out = next((n for n in nodes if n.bl_idname == 'ShaderNodeOutputMaterial'), None)
    if out is None:
        out = nodes.new('ShaderNodeOutputMaterial')
    bsdf = next((n for n in nodes if n.bl_idname == 'ShaderNodeBsdfPrincipled'), None)
    if bsdf is None:
        bsdf = nodes.new('ShaderNodeBsdfPrincipled')
    if not _socket(out, 'Surface').is_linked:
        links.new(bsdf.outputs.get('BSDF'), _socket(out, 'Surface'))

    al = _find_or_new(nodes, 'ShaderNodeTexImage', ALBEDO_NODE)
    no = _find_or_new(nodes, 'ShaderNodeTexImage', NORMAL_NODE)
    rm = _find_or_new(nodes, 'ShaderNodeTexImage', RMO_NODE)
    nm = _find_or_new(nodes, 'ShaderNodeNormalMap', NORMALMAP_NODE)
    sep = _find_or_new(nodes, 'ShaderNodeSeparateColor', SEPARATE_NODE)
    try:
        sep.mode = 'RGB'
    except Exception:
        pass

    al.location = (-700, 250)
    no.location = (-700, -100)
    rm.location = (-700, -420)
    nm.location = (-420, -100)
    sep.location = (-420, -420)
    bsdf.location = (-80, 100)
    out.location = (260, 100)
    rm.label = 'EDF6 RMO: R=Roughness / G=Metallic / B=AO'

    base = _socket(bsdf, 'Base Color')
    rough = _socket(bsdf, 'Roughness')
    metal = _socket(bsdf, 'Metallic')
    normal = _socket(bsdf, 'Normal')
    nm_color = _socket(nm, 'Color')
    sep_in = _socket(sep, 'Color')
    if base is not None and not base.is_linked:
        links.new(al.outputs.get('Color'), base)
    if nm_color is not None and not nm_color.is_linked:
        links.new(no.outputs.get('Color'), nm_color)
    if normal is not None and not normal.is_linked:
        links.new(nm.outputs.get('Normal'), normal)
    if sep_in is not None and not sep_in.is_linked:
        links.new(rm.outputs.get('Color'), sep_in)
    if rough is not None and not rough.is_linked and len(sep.outputs) >= 1:
        links.new(sep.outputs[0], rough)
    if metal is not None and not metal.is_linked and len(sep.outputs) >= 2:
        links.new(sep.outputs[1], metal)

    # Keep non-color semantics correct when images are already assigned.
    for node in (no, rm):
        if getattr(node, 'image', None) is not None:
            try:
                node.image.colorspace_settings.name = 'Non-Color'
            except Exception:
                pass
    conv=getattr(mat.edf6_map, 'normal_convention', 'UNKNOWN')
    if hasattr(nm, 'convention') and conv in {'DIRECTX','OPENGL'}:
        try:nm.convention=conv
        except Exception:pass
    return {'albedo': al, 'normal': no, 'rmo': rm, 'bsdf': bsdf, 'normal_map': nm, 'separate': sep}


# Internal compatibility alias for old scripts; not exposed in mapper-facing UI.
ensure_r7b_nodes = ensure_standard_pbr_nodes

def ensure_terrain_pbr_nodes(mat):
    """Create authoring nodes for Terrain PBR (3 UV).

    This is a Blender preview/scaffold, not an EDF6 shader emulator. UV Map nodes
    make the intended stream ownership explicit without destructively rewiring
    existing user links.
    """
    d=ensure_standard_pbr_nodes(mat);nt=mat.node_tree;nodes,links=nt.nodes,nt.links
    occ=_find_or_new(nodes,'ShaderNodeTexImage',OCCLUSION_NODE)
    dirt=_find_or_new(nodes,'ShaderNodeTexImage',DIRT_NODE)
    uv0=_find_or_new(nodes,'ShaderNodeUVMap',UV0_NODE);uv0.uv_map='UV0_BASE'
    uv1=_find_or_new(nodes,'ShaderNodeUVMap',UV1_NODE);uv1.uv_map='UV1_OCCLUSION'
    uv2=_find_or_new(nodes,'ShaderNodeUVMap',UV2_NODE);uv2.uv_map='UV2_MACRO'
    uv0.location=(-980,260);uv1.location=(-980,-520);uv2.location=(-980,-700)
    occ.location=(-700,-620);dirt.location=(-700,-800)
    for tex,uv in ((d['albedo'],uv0),(d['normal'],uv0),(d['rmo'],uv0),(occ,uv1),(dirt,uv2)):
        vin=tex.inputs.get('Vector')
        if vin is not None and not vin.is_linked:links.new(uv.outputs.get('UV'),vin)
    if getattr(occ,'image',None) is not None:
        try:occ.image.colorspace_settings.name='Non-Color'
        except Exception:pass
    d.update({'occlusion':occ,'dirt':dirt,'uv0':uv0,'uv1':uv1,'uv2':uv2})
    return d

def _image_path(node) -> str:
    img = getattr(node, 'image', None)
    if img is None:
        return ''
    raw = getattr(img, 'filepath', '') or ''
    if not raw:
        return ''
    try:
        return str(Path(bpy.path.abspath(raw)).expanduser().resolve())
    except Exception:
        return bpy.path.abspath(raw)


def _heuristic_image_node(nodes, tokens):
    low = tuple(t.casefold() for t in tokens)
    for n in nodes:
        if n.bl_idname != 'ShaderNodeTexImage' or getattr(n, 'image', None) is None:
            continue
        hay = ' '.join((n.name or '', n.label or '', getattr(n.image, 'name', '') or '')).casefold()
        if any(t in hay for t in low):
            return n
    return None


def discover_texture_nodes(mat):
    if not mat.use_nodes or mat.node_tree is None:
        return {'albedo': None, 'normal': None, 'rmo': None, 'occlusion': None, 'dirt': None}
    nodes = mat.node_tree.nodes
    al = nodes.get(ALBEDO_NODE) or _heuristic_image_node(nodes, ('albedo', 'basecolor', 'base_color', 'diffuse', '_df'))
    no = nodes.get(NORMAL_NODE) or _heuristic_image_node(nodes, ('normal', '_nm'))
    rm = nodes.get(RMO_NODE) or _heuristic_image_node(nodes, ('rmo', 'orm', 'packed', 'roughmetal', 'roughness_metallic'))
    oc = nodes.get(OCCLUSION_NODE) or _heuristic_image_node(nodes, ('occlusion', '_occ', 'ao_map'))
    di = nodes.get(DIRT_NODE) or _heuristic_image_node(nodes, ('dirt', 'macro'))
    return {'albedo': al, 'normal': no, 'rmo': rm, 'occlusion': oc, 'dirt': di}


def sync_edf6_material_from_nodes(mat):
    found = discover_texture_nodes(mat)
    paths = {k: _image_path(n) if n is not None else '' for k, n in found.items()}
    mp = mat.edf6_map
    mp.enabled = True
    if mp.kind not in {'ARTIST_RMO','TERRAIN_PBR_3UV'}:
        mp.kind = 'ARTIST_RMO'
    if not mp.material_id or mp.material_id == 'material':
        base = re.sub(r'[^A-Za-z0-9_.-]+', '_', mat.name).strip('._-').lower() or 'material'
        mp.material_id = base
    if paths['albedo']:
        mp.albedo_source = paths['albedo']; mp.albedo_resource = _safe_resource_name(paths['albedo'])
    if paths['normal']:
        mp.normal_source = paths['normal']; mp.normal_resource = _safe_resource_name(paths['normal'])
    if paths['rmo']:
        mp.third_source = paths['rmo']; mp.third_resource = _safe_resource_name(paths['rmo'])
    if paths['occlusion']:
        mp.occlusion_source = paths['occlusion']; mp.occlusion_resource = _safe_resource_name(paths['occlusion'])
    if paths['dirt']:
        mp.dirt_source = paths['dirt']; mp.dirt_resource = _safe_resource_name(paths['dirt'])
    return paths
