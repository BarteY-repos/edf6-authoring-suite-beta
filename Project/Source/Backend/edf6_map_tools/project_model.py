from __future__ import annotations
import json, math, re
try:
    from .map_family_identity import ORACLE_FAMILY, validate_map_family, MapFamilyIdentityError
except ImportError:
    from map_family_identity import ORACLE_FAMILY, validate_map_family, MapFamilyIdentityError
from pathlib import Path

SCHEMA = "EDF6_MAP_EDITOR_PROJECT_V0_1"
ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
STEM_RE = re.compile(r"^[a-z0-9_]{16}$")
FMEP_STEM_RE = re.compile(r"^[a-z0-9_]{1,63}$")

NATIVE_PROP_CATALOG = {
    "wooden_box_large": {"display_name": "Wooden Box (Large)"},
    "base_tent": {"display_name": "Base Tent"},
    "forklift": {"display_name": "Forklift"},
}
NATIVE_PROP_IDS = tuple(NATIVE_PROP_CATALOG)

NATIVE_PROP_V2_PROFILES = {
    "eu_signal": {"display_name":"EU Signal (V2)","profile_id":"t1_0014_9e94dbbfd478","model":"eu1_ym_eusignal01.mdx"},
    "eu_dentei": {"display_name":"EU Dentei (V2)","profile_id":"t1_0016_6029d0a8c5f7","model":"eu1_nw_dentei01.mdx"},
    "parkbench": {"display_name":"Park Bench (V2)","profile_id":"t1_0030_6f61e69b47e3","model":"ym_so_sin_parkbench01.mdx"},
    "eu_hasigeta": {"display_name":"EU Bridge Pier (V2)","profile_id":"t1_0001_a2b70428b114","model":"eu1_nw_hasigeta.mdx"},
    "eu_roadsign": {"display_name":"EU Road Sign (V2)","profile_id":"t1_0012_7561fa087fd0","model":"eu1_yy_roadsign01.mdx"},
    "eu_streetlight": {"display_name":"EU Streetlight (V2)","profile_id":"t1_0013_56f0c63ed190","model":"eu1_yy_streetlight01.mdx"},
    "eu_hydrant": {"display_name":"EU Hydrant (V2)","profile_id":"t1_0018_63c699cd84b0","model":"eu1_ym_eusyokasen01.mdx"},
}
NATIVE_PROP_V2_IDS = tuple(NATIVE_PROP_V2_PROFILES)

class AddonProjectError(ValueError):
    pass

MATERIAL_KIND_ALIASES = {
    "standard_pbr_static_v1":"standard_pbr_static_v1",
    "artist_pbr_rmo":"standard_pbr_static_v1",
    "pbr_alpha_cutout_v1":"pbr_alpha_cutout_v1",
    "pbr_emissive_v1":"pbr_emissive_v1",
    "pbr_alpha_blend_v1":"pbr_alpha_blend_v1",
    "glass_v1":"glass_v1",
    "legacy_static_noao_v1":"legacy_static_noao_v1",
    "edf6_static_opaque":"legacy_static_noao_v1",
    "legacy_surface":"legacy_static_noao_v1",
    "terrain_pbr_3uv_v1":"terrain_pbr_3uv_v1",
}

def normalize_material_kind(kind: str) -> str:
    k=(kind or "").strip().lower()
    try:return MATERIAL_KIND_ALIASES[k]
    except KeyError:raise AddonProjectError(f"unsupported material kind {kind}")

def clean_id(text: str, label: str="id") -> str:
    v=(text or "").strip()
    if not v or not ID_RE.fullmatch(v):
        raise AddonProjectError(f"{label} must use letters/digits/_/./- and may not be empty")
    return v

def finite3(v, label):
    if len(v)!=3 or not all(math.isfinite(float(x)) for x in v):
        raise AddonProjectError(f"{label} must contain three finite numbers")
    return [float(x) for x in v]

def rel_or_abs(path: Path, root: Path) -> str:
    p=Path(path).resolve(); r=Path(root).resolve()
    try:return p.relative_to(r).as_posix()
    except ValueError:return str(p)

def clean_map_family(value: str) -> str:
    try:return validate_map_family(value)
    except MapFamilyIdentityError as e:raise AddonProjectError(str(e)) from e

def base_project(project_id: str, display_name: str, allow_experimental_fmep: bool=False, map_family: str=ORACLE_FAMILY) -> dict:
    pid=clean_id(project_id,"project id")
    name=(display_name or pid).strip()
    if not name: raise AddonProjectError("display name may not be empty")
    return {
        "schema":SCHEMA,
        "project":{
            "id":pid,
            "display_name":name,
            "map_family":clean_map_family(map_family),
            "weather":"fine",
            "units":"metres",
            "axis":"Y_UP",
        },
        "materials":{},
        "assets":[],
        "instances":[],
        "build":{
            "backend_policy":{
                "terrain_auto":"prefer_runtime_positive",
                "allow_experimental_fmep":bool(allow_experimental_fmep),
            },
            "shim_policy":"conservative",
        },
    }

def weather_record(profile: str, profile_json: str, local_rmpa_json: str, resource_rab: str) -> dict:
    key=(profile or '').strip().lower()
    if not key or not re.fullmatch(r'[A-Za-z0-9_]+',key):
        raise AddonProjectError('weather profile must use letters/digits/_')
    for label,value in [('profile_json',profile_json),('local_rmpa_json',local_rmpa_json),('resource_rab',resource_rab)]:
        if not isinstance(value,str) or not value.strip():
            raise AddonProjectError(f'weather {label} must be a project-relative path')
    return {'mode':'source_profile','profile':key,'profile_json':profile_json,'local_rmpa_json':local_rmpa_json,'resource_rab':resource_rab}

def dump_project(project: dict, path: Path) -> None:
    Path(path).write_text(json.dumps(project,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")

def material_record(kind: str, albedo_resource: str, normal_resource: str, third_resource: str,
                    albedo_source: str, normal_source: str, third_source: str,
                    occlusion_resource: str|None=None, dirt_resource: str|None=None,
                    occlusion_source: str|None=None, dirt_source: str|None=None) -> dict:
    k=normalize_material_kind(kind)
    resources=[("albedo",albedo_resource),("normal",normal_resource),("third",third_resource)]
    if k=="terrain_pbr_3uv_v1":
        resources += [("occlusion",occlusion_resource),("dirt",dirt_resource)]
    for label,v in resources:
        if not isinstance(v,str) or not v.lower().endswith('.dds') or '/' in v or '\\' in v:
            raise AddonProjectError(f"{label} resource must be a DDS basename")
    d={"kind":k,"albedo":albedo_resource,"normal":normal_resource}
    src={"albedo":albedo_source,"normal":normal_source}
    if k=="legacy_static_noao_v1":
        d["mask"]=third_resource;src["mask"]=third_source
    else:
        d["packed"]=third_resource;src["packed"]=third_source
        d["packed_channels"]={"R":"roughness","G":"metallic","B":"ao"}
    if k=="terrain_pbr_3uv_v1":
        d["occlusion"]=occlusion_resource;d["dirt"]=dirt_resource
        src["occlusion"]=occlusion_source;src["dirt"]=dirt_source
        d["uv_contract"]={"UV0":"base","UV1":"occlusion","UV2":"macro_dirt"}
        d["qualification"]="runtime_qualified"
    d["source_files"]=src
    return d

def asset_record(asset_id: str, kind: str, source_rel: str, material_ref: str|None,
                 backend: str, collision: dict, bake_anchor: str, uv_mode: str,
                 meters_per_tile: float|None, edf_stem: str|None=None, material_bindings: dict[str,str]|None=None,
                 fmep: dict|None=None) -> dict:
    aid=clean_id(asset_id,"asset id")
    if kind not in ("terrain","authored_static"): raise AddonProjectError("unsupported authored asset kind")
    if backend not in ("auto","static_mdb_v1","fmep_v0"): raise AddonProjectError("unsupported backend")
    if bake_anchor not in ("origin","center_aabb","top_center_aabb"): raise AddonProjectError("unsupported bake anchor")
    if uv_mode not in ("auto","preserve_obj","world_box"): raise AddonProjectError("unsupported UV mode")
    d={"id":aid,"kind":kind,"backend":backend,"source":{"mode":"mesh_file","path":source_rel},
       "collision":collision,"bake_anchor":bake_anchor,"uv":{"mode":uv_mode}}
    if uv_mode=="world_box":
        m=float(meters_per_tile or 0)
        if not math.isfinite(m) or m<=0: raise AddonProjectError("meters_per_tile must be > 0")
        d["uv"]["meters_per_tile"]=m
    if material_ref and material_bindings:
        raise AddonProjectError('use either material_ref or material_bindings, not both')
    if material_ref:d["material_ref"]=clean_id(material_ref,"material id")
    if material_bindings:
        mb={}
        for source_name,target_id in material_bindings.items():
            sn=(source_name or '').strip()
            if not sn:raise AddonProjectError('material binding source name may not be empty')
            if sn.casefold() in {x.casefold() for x in mb}:raise AddonProjectError(f'duplicate source material binding {sn!r}')
            mb[sn]=clean_id(target_id,'material id')
        d["material_bindings"]=mb
    if edf_stem:
        if not STEM_RE.fullmatch(edf_stem): raise AddonProjectError("explicit EDF stem must be exactly 16 lowercase letters/digits/_")
        d["edf_stem"]=edf_stem
    if fmep is not None:
        if backend != 'fmep_v0': raise AddonProjectError('fmep contract is valid only for fmep_v0 assets')
        if material_ref or material_bindings: raise AddonProjectError('fmep_v0 uses projected Resource RAB, not material_ref/material_bindings')
        stem=str(fmep.get('stem','')).strip().lower() if isinstance(fmep,dict) else ''
        resource_rab=fmep.get('resource_rab') if isinstance(fmep,dict) else None
        projected_arrays=fmep.get('projected_arrays') if isinstance(fmep,dict) else None
        profile=str(fmep.get('material_profile','')).strip().lower() if isinstance(fmep,dict) else ''
        paint_profile_json=fmep.get('paint_profile_json') if isinstance(fmep,dict) else None
        if not FMEP_STEM_RE.fullmatch(stem): raise AddonProjectError('Field Terrain stem must be 1..63 lowercase letters/digits/_')
        if bool(resource_rab) == bool(projected_arrays): raise AddonProjectError('Field Terrain requires exactly one of resource_rab or projected_arrays')
        outfm={'stem':stem,'material_profile':profile}
        if resource_rab:
            if not isinstance(resource_rab,str) or not resource_rab.strip(): raise AddonProjectError('Field Terrain Resource RAB path is invalid')
            outfm['resource_rab']=resource_rab
        else:
            if not isinstance(projected_arrays,dict) or set(projected_arrays)!={'color','color_lod','normal','normal_lod'}: raise AddonProjectError('Field Terrain projected_arrays requires color/color_lod/normal/normal_lod')
            if not all(isinstance(v,str) and v.strip() for v in projected_arrays.values()): raise AddonProjectError('Field Terrain projected array paths must be non-empty')
            outfm['projected_arrays']=dict(projected_arrays)
        if not profile: raise AddonProjectError('Field Terrain material_profile is required explicitly; historical cap1 is runtime-negative and is never an implicit default')
        if profile not in ('engine_resident_cap1_v1','engine_resident_planar_paint_v1','legacy_untextured_diag_v1'): raise AddonProjectError('unsupported Field Terrain material profile')
        if profile=='engine_resident_planar_paint_v1':
            if not projected_arrays: raise AddonProjectError('planar Field Terrain paint requires projected_arrays')
            if not isinstance(paint_profile_json,str) or not paint_profile_json.strip(): raise AddonProjectError('planar Field Terrain paint requires paint_profile_json')
            outfm['paint_profile_json']=paint_profile_json
        elif paint_profile_json is not None:
            raise AddonProjectError('paint_profile_json is only valid for planar Field Terrain paint')
        d['fmep']=outfm
    elif backend == 'fmep_v0':
        raise AddonProjectError('fmep_v0 asset requires fmep contract')
    return d

def native_prop_asset_id(catalog_id: str) -> str:
    cid=(catalog_id or "").strip()
    if cid not in NATIVE_PROP_CATALOG:
        raise AddonProjectError(f"unsupported native prop catalog id {catalog_id!r}; known={list(NATIVE_PROP_IDS)}")
    return f"native_{cid}"

def native_prop_asset_record(catalog_id: str) -> dict:
    cid=(catalog_id or "").strip()
    return {
        "id":native_prop_asset_id(cid),
        "kind":"native_prop",
        "backend":"native_reuse_v1",
        "source":{"mode":"native_catalog","catalog_id":cid},
    }

def native_prop_v2_asset_id(profile_key: str) -> str:
    key=(profile_key or "").strip()
    if key in NATIVE_PROP_V2_PROFILES: return f"native_v2_{key}"
    if re.fullmatch(r"t1_[0-9]+_[a-f0-9]+", key): return f"native_v2_{key}"
    raise AddonProjectError(f"unsupported native V2 profile {profile_key!r}")

def native_prop_v2_asset_record(profile_key: str, native_cache_v2: Path | None = None) -> dict:
    key=(profile_key or "").strip();meta=NATIVE_PROP_V2_PROFILES.get(key)
    if meta is not None:
        return {"id":native_prop_v2_asset_id(key),"kind":"native_prop","backend":"native_reuse_v2",
                "source":{"mode":"native_profile_v2","profile_key":key,"profile_id":meta["profile_id"],"model":meta["model"]}}
    if re.fullmatch(r"t1_[0-9]+_[a-f0-9]+", key) and native_cache_v2 is not None:
        manifest = Path(native_cache_v2) / "NATIVE_PROP_CACHE_V2.json"
        if manifest.is_file():
            data = json.loads(manifest.read_text(encoding="utf-8"))
            prof = (data.get("profiles") or {}).get(key)
            if isinstance(prof, dict):
                model = str(((prof.get("t1") or {}).get("strings") or {}).get("model") or "")
                return {"id":native_prop_v2_asset_id(key),"kind":"native_prop","backend":"native_reuse_v2",
                        "source":{"mode":"native_profile_v2","profile_key":key,"profile_id":key,"model":model}}
    raise AddonProjectError(f"unsupported native V2 profile {profile_key!r}")

def instance_record(instance_id: str, asset_id: str, position, rotation_deg, scale) -> dict:
    sc=finite3(scale,"scale")
    if any(x<=0 for x in sc): raise AddonProjectError("scale components must be positive")
    return {"id":clean_id(instance_id,"instance id"),"asset_ref":clean_id(asset_id,"asset id"),
            "position":finite3(position,"position"),"rotation_deg":finite3(rotation_deg,"rotation"),"scale":sc}

# R73 recovered from retained R6 release-hardening authority.
def load_project(path: Path) -> dict:
    """Load current project JSON or explicitly migrate retained Blank V1."""
    p=Path(path)
    try:data=json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:raise AddonProjectError(f"project JSON could not be read: {e}") from e
    if not isinstance(data,dict):raise AddonProjectError("project root must be an object")
    if data.get("schema")!=SCHEMA:
        if data.get("schema")!="EDF6_BLANK_MAP_PROJECT_V1":
            raise AddonProjectError(f"unsupported project schema {data.get('schema')!r}; expected {SCHEMA!r}")
        core_path=Path(__file__).resolve().parent/'Backend'/'Core'/'edf6_editor_core.py'
        spec=importlib.util.spec_from_file_location('edf6_maptools_project_migration_core',core_path)
        if spec is None or spec.loader is None:raise AddonProjectError('legacy project migration backend is unavailable')
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        try:data=mod.migrate_blank_v1(data)
        except Exception as e:raise AddonProjectError(f'legacy project migration failed: {e}') from e
    if not isinstance(data.get("project"),dict):raise AddonProjectError("project metadata object is missing")
    return data
