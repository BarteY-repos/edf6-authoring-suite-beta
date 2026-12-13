bl_info={
    'name':'EDF6 Map Tools','author':'Community / OpenAI-assisted research toolchain','version':(0,6,8),
    'blender':(3,6,0),'location':'3D View > Sidebar > EDF6 Map','description':'EDF6 custom-map authoring frontend over the source-owned compiler backend','category':'Object'}

# Blender can retain package submodules when an older EDF6 Map Tools build
# is replaced in-place. Reload local modules before binding classes so this
# package root cannot pair with stale properties/operators/panels code.
import importlib
import sys

_submodule_names=('map_family_identity','native_source_binding','project_model','properties','navmesh_preview','stress_fixture','debug_scene_fixture','mapper_workflow','native_prop_preview','native_asset_browser','diagnostic_bundle','production_readiness','runtime_test_kit','static_scatter','workspace_manifest','map_studio_edit_handoff','terrain_paint_brush_core','product_authoring_r4','source_texture_v1_recovered','product_authoring_r5','product_authoring_r6','building_stack_core','product_authoring_r8','test_map_session','product_recovery_r73','exporter','operators','panels')
_had_cached_submodules=any(f'{__package__}.{name}' in sys.modules for name in _submodule_names)
from . import map_family_identity as _map_family_identity
from . import native_source_binding as _native_source_binding
from . import project_model as _project_model
from . import properties as _properties
from . import navmesh_preview as _navmesh_preview
from . import stress_fixture as _stress_fixture
from . import debug_scene_fixture as _debug_scene_fixture
from . import mapper_workflow as _mapper_workflow
from . import native_prop_preview as _native_prop_preview
from . import native_asset_browser as _native_asset_browser
from . import diagnostic_bundle as _diagnostic_bundle
from . import production_readiness as _production_readiness
from . import runtime_test_kit as _runtime_test_kit
from . import static_scatter as _static_scatter
from . import workspace_manifest as _workspace_manifest
from . import map_studio_edit_handoff as _map_studio_edit_handoff
from . import terrain_paint_brush_core as _terrain_paint_brush_core
from . import product_authoring_r4 as _product_authoring_r4
from . import source_texture_v1_recovered as _source_texture_v1_recovered
from . import product_authoring_r5 as _product_authoring_r5
from . import product_authoring_r6 as _product_authoring_r6
from . import building_stack_core as _building_stack_core
from . import product_authoring_r8 as _product_authoring_r8
from . import test_map_session as _test_map_session
from . import product_recovery_r73 as _product_recovery_r73
from . import exporter as _exporter
from . import operators as _operators
from . import panels as _panels
if _had_cached_submodules:
    _map_family_identity=importlib.reload(_map_family_identity)
    _native_source_binding=importlib.reload(_native_source_binding)
    _project_model=importlib.reload(_project_model)
    _properties=importlib.reload(_properties)
    _navmesh_preview=importlib.reload(_navmesh_preview)
    _stress_fixture=importlib.reload(_stress_fixture)
    _debug_scene_fixture=importlib.reload(_debug_scene_fixture)
    _mapper_workflow=importlib.reload(_mapper_workflow)
    _native_prop_preview=importlib.reload(_native_prop_preview)
    _native_asset_browser=importlib.reload(_native_asset_browser)
    _diagnostic_bundle=importlib.reload(_diagnostic_bundle)
    _production_readiness=importlib.reload(_production_readiness)
    _runtime_test_kit=importlib.reload(_runtime_test_kit)
    _static_scatter=importlib.reload(_static_scatter)
    _workspace_manifest=importlib.reload(_workspace_manifest)
    _map_studio_edit_handoff=importlib.reload(_map_studio_edit_handoff)
    _terrain_paint_brush_core=importlib.reload(_terrain_paint_brush_core)
    _product_authoring_r4=importlib.reload(_product_authoring_r4)
    _source_texture_v1_recovered=importlib.reload(_source_texture_v1_recovered)
    _product_authoring_r5=importlib.reload(_product_authoring_r5)
    _product_authoring_r6=importlib.reload(_product_authoring_r6)
    _building_stack_core=importlib.reload(_building_stack_core)
    _product_authoring_r8=importlib.reload(_product_authoring_r8)
    _test_map_session=importlib.reload(_test_map_session)
    _product_recovery_r73=importlib.reload(_product_recovery_r73)
    _exporter=importlib.reload(_exporter)
    _operators=importlib.reload(_operators)
    _panels=importlib.reload(_panels)

import bpy
from bpy.props import PointerProperty
from .properties import EDF6NativeAssetBrowserItem,EDF6ScatterSetSettings,EDF6SceneSettings,EDF6PaintOrientationSettings,EDF6PaintLayerSettings,EDF6PaintPointSettings,EDF6CollapseLinkSettings,EDF6ObjectSettings,EDF6MaterialSettings
from .operators import (EDF6_OT_setup_scene,EDF6_OT_mark_selected,EDF6_OT_add_scatter_set,EDF6_OT_remove_scatter_set,EDF6_OT_add_native_prop,EDF6_OT_add_native_prop_v2,EDF6_OT_refresh_native_asset_index,EDF6_OT_export_native_asset_census,EDF6_OT_add_selected_native_asset,EDF6_OT_inspect_selected_native_asset,EDF6_OT_analyze_selected_native_candidate,EDF6_OT_refresh_native_prop_previews,EDF6_OT_create_mapper_starter_scene,EDF6_OT_create_navmesh_stress_fixture,EDF6_OT_create_full_mapper_debug_fixture,EDF6_OT_create_golden_smoke_fixture,EDF6_OT_create_streaming_debug_fixture,EDF6_OT_validate_native_like_profile,EDF6_OT_production_readiness,EDF6_OT_create_project_bundle,EDF6_OT_create_runtime_test_kit,EDF6_OT_run_mapper_workflow,EDF6_OT_create_smoke_fixture,EDF6_OT_create_terrain_smoke_fixture,EDF6_OT_setup_standard_pbr_nodes,EDF6_OT_setup_terrain_pbr_nodes,
    EDF6_OT_sync_material_nodes,EDF6_OT_apply_terrain_uv_names,EDF6_OT_terrain_audit,EDF6_OT_collision_audit,EDF6_OT_offline_terrain_compile,
    EDF6_OT_paint_initialize,EDF6_OT_paint_add_orientation,EDF6_OT_paint_remove_orientation,EDF6_OT_paint_add_layer,EDF6_OT_paint_remove_layer,EDF6_OT_paint_move_layer,EDF6_OT_paint_rebuild_grid,EDF6_OT_paint_fill_layer,EDF6_OT_paint_validate,EDF6_OT_paint_import,EDF6_OT_paint_export,
    EDF6_OT_validate_scene,EDF6_OT_export_project,EDF6_OT_navmesh_preview,EDF6_OT_backend_validate,EDF6_OT_build_map,EDF6_OT_assign_collision_from_selection,EDF6_OT_assign_manual_lod_from_selection,EDF6_OT_assign_destroyed_from_selection,EDF6_OT_add_collapse_link_from_selection,EDF6_OT_add_collapse_link,EDF6_OT_remove_collapse_link)
from .panels import EDF6_UL_native_asset_browser,EDF6_MT_object_context,EDF6_PT_project,EDF6_PT_project_paths,EDF6_PT_developer_qualification,EDF6_PT_environment,EDF6_PT_static_scatter,EDF6_PT_native_grass,EDF6_PT_native_props,EDF6_PT_native_asset_discovery,EDF6_PT_native_v1_compat,EDF6_PT_object,EDF6_PT_field_terrain_setup,EDF6_PT_collision,EDF6_PT_water_surface,EDF6_PT_water_advanced,EDF6_PT_manual_lod,EDF6_PT_destructible,EDF6_PT_collapse_links,EDF6_PT_field_paint_profile,EDF6_PT_terrain_tools,EDF6_PT_material,EDF6_PT_material_runtime_names,EDF6_PT_status

CLASSES=(EDF6NativeAssetBrowserItem,EDF6ScatterSetSettings,EDF6SceneSettings,EDF6PaintOrientationSettings,EDF6PaintLayerSettings,EDF6PaintPointSettings,EDF6CollapseLinkSettings,EDF6ObjectSettings,EDF6MaterialSettings,EDF6_OT_setup_scene,EDF6_OT_mark_selected,EDF6_OT_add_scatter_set,EDF6_OT_remove_scatter_set,EDF6_OT_add_native_prop,EDF6_OT_add_native_prop_v2,EDF6_OT_refresh_native_asset_index,EDF6_OT_export_native_asset_census,EDF6_OT_add_selected_native_asset,EDF6_OT_inspect_selected_native_asset,EDF6_OT_analyze_selected_native_candidate,EDF6_OT_refresh_native_prop_previews,EDF6_OT_create_mapper_starter_scene,EDF6_OT_create_navmesh_stress_fixture,EDF6_OT_create_full_mapper_debug_fixture,EDF6_OT_create_golden_smoke_fixture,EDF6_OT_create_streaming_debug_fixture,EDF6_OT_validate_native_like_profile,EDF6_OT_production_readiness,EDF6_OT_create_project_bundle,EDF6_OT_create_runtime_test_kit,EDF6_OT_run_mapper_workflow,
    EDF6_OT_create_smoke_fixture,EDF6_OT_create_terrain_smoke_fixture,EDF6_OT_setup_standard_pbr_nodes,EDF6_OT_setup_terrain_pbr_nodes,EDF6_OT_sync_material_nodes,EDF6_OT_apply_terrain_uv_names,
    EDF6_OT_terrain_audit,EDF6_OT_collision_audit,EDF6_OT_offline_terrain_compile,EDF6_OT_paint_initialize,EDF6_OT_paint_add_orientation,EDF6_OT_paint_remove_orientation,EDF6_OT_paint_add_layer,EDF6_OT_paint_remove_layer,EDF6_OT_paint_move_layer,EDF6_OT_paint_rebuild_grid,EDF6_OT_paint_fill_layer,EDF6_OT_paint_validate,EDF6_OT_paint_import,EDF6_OT_paint_export,EDF6_OT_validate_scene,EDF6_OT_export_project,EDF6_OT_navmesh_preview,EDF6_OT_backend_validate,
    EDF6_OT_build_map,EDF6_OT_assign_collision_from_selection,EDF6_OT_assign_manual_lod_from_selection,EDF6_OT_assign_destroyed_from_selection,EDF6_OT_add_collapse_link_from_selection,EDF6_OT_add_collapse_link,EDF6_OT_remove_collapse_link,EDF6_UL_native_asset_browser,EDF6_MT_object_context,EDF6_PT_project,EDF6_PT_project_paths,EDF6_PT_object,EDF6_PT_field_terrain_setup,EDF6_PT_field_paint_profile,EDF6_PT_collision,EDF6_PT_water_surface,EDF6_PT_water_advanced,EDF6_PT_manual_lod,EDF6_PT_destructible,EDF6_PT_collapse_links,EDF6_PT_terrain_tools,EDF6_PT_native_props,EDF6_PT_native_asset_discovery,EDF6_PT_native_v1_compat,EDF6_PT_static_scatter,EDF6_PT_native_grass,EDF6_PT_environment,EDF6_PT_material,EDF6_PT_material_runtime_names,EDF6_PT_status,EDF6_PT_developer_qualification)

def _draw_edf6_object_context(self,context):
    self.layout.separator()
    self.layout.menu('EDF6_MT_object_context',icon='TOOL_SETTINGS')

def register():
    for c in CLASSES:bpy.utils.register_class(c)
    bpy.types.Scene.edf6_map=PointerProperty(type=EDF6SceneSettings)
    bpy.types.Object.edf6_map=PointerProperty(type=EDF6ObjectSettings)
    bpy.types.Material.edf6_map=PointerProperty(type=EDF6MaterialSettings)
    _product_authoring_r4.register()
    _product_authoring_r5.register()
    _product_authoring_r6.register()
    _product_authoring_r8.register()
    _product_recovery_r73.register()
    try:bpy.types.VIEW3D_MT_object_context_menu.append(_draw_edf6_object_context)
    except Exception:pass

def unregister():
    try:bpy.types.VIEW3D_MT_object_context_menu.remove(_draw_edf6_object_context)
    except Exception:pass
    _product_recovery_r73.unregister()
    _product_authoring_r8.unregister()
    _product_authoring_r6.unregister()
    _product_authoring_r5.unregister()
    _product_authoring_r4.unregister()
    for t,n in ((bpy.types.Material,'edf6_map'),(bpy.types.Object,'edf6_map'),(bpy.types.Scene,'edf6_map')):
        if hasattr(t,n):delattr(t,n)
    for c in reversed(CLASSES):bpy.utils.unregister_class(c)
