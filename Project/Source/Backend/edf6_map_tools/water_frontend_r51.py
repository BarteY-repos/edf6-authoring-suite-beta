from __future__ import annotations
import math

PROFILE = 'static_water_v1'
DEFAULT_BUBBLE_RESOURCE = 'water-bubble.dds'
DEFAULT_NORMAL_RESOURCE = 'water-n.dds'

PARAM_FIELDS = (
    ('all_scroll_angle','water_all_scroll_angle',1),
    ('all_scroll_speed','water_all_scroll_speed',1),
    ('all_uv_scale','water_all_uv_scale',1),
    ('blend_curve','water_blend_curve',1),
    ('blend_depth','water_blend_depth',1),
    ('bubble1_scroll_speed','water_bubble1_scroll_speed',2),
    ('bubble1_uv_scale','water_bubble1_uv_scale',1),
    ('bubble2_scroll_speed','water_bubble2_scroll_speed',2),
    ('bubble2_uv_scale','water_bubble2_uv_scale',1),
    ('bubble_curve','water_bubble_curve',1),
    ('bubble_depth','water_bubble_depth',1),
    ('bubble_diffuse','water_bubble_diffuse',3),
    ('metallic','water_metallic',1),
    ('near_fade','water_near_fade',1),
    ('normal1_amount','water_normal1_amount',1),
    ('normal1_scroll_speed','water_normal1_scroll_speed',2),
    ('normal1_uv_scale','water_normal1_uv_scale',1),
    ('normal2_amount','water_normal2_amount',1),
    ('normal2_scroll_speed','water_normal2_scroll_speed',2),
    ('normal2_uv_scale','water_normal2_uv_scale',1),
    ('normal3_amount','water_normal3_amount',1),
    ('normal3_scroll_speed','water_normal3_scroll_speed',2),
    ('normal3_uv_scale','water_normal3_uv_scale',1),
    ('roughness','water_roughness',1),
    ('specular_color','water_specular_color',3),
    ('water_color','water_color',3),
)

def lod_resource_name(resource: str) -> str:
    r=(resource or '').strip()
    if not r.lower().endswith('.dds'):
        raise ValueError('Water texture resource must end in .dds')
    return r[:-4]+'.lod.dds'

def parameters_from_settings(settings) -> dict:
    out={}
    for pname,attr,n in PARAM_FIELDS:
        value=getattr(settings,attr)
        if n == 1:
            v=float(value)
            if not math.isfinite(v): raise ValueError(f'{pname} must be finite')
            out[pname]=v
        else:
            vals=[float(x) for x in value]
            if len(vals)!=n or any(not math.isfinite(x) for x in vals):
                raise ValueError(f'{pname} must have {n} finite values')
            out[pname]=vals
    return out

def project_has_water(project: dict) -> bool:
    return any(isinstance(a,dict) and isinstance(a.get('water_surface_r51'),dict) for a in project.get('assets',[]))
