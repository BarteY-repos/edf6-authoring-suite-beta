from __future__ import annotations
import json, traceback, subprocess
from pathlib import Path
import bpy
from bpy.props import StringProperty
from bpy.types import Operator
from .native_asset_browser import load_or_build as load_or_build_native_asset_index, prepare_v2_profile_cache, load_v2_cache_status, prepare_golden_v2_cache_fast
from .golden_native_v2 import GOLDEN_V2_EXPECTED, resolve_golden_v2_profiles
from .map_deploy import deploy_map_build, deployment_status, restore_map_deployment
from .runtime_test_kit import build_runtime_test_kit
from .test_map_session import activate_runtime_test, check_runtime_test, restore_runtime_test, find_edf6_executable, TestMapSessionError

DIAGNOSTIC_SCHEMA='EDF6_MAP_TOOLS_TECHNICAL_DIAGNOSTIC_V1'

def _set_technical_diagnostic(scene,phase,status,summary,remediation='',exc=None,details=None):
    payload={'schema':DIAGNOSTIC_SCHEMA,'phase':str(phase),'status':str(status),'summary':str(summary),'remediation':str(remediation or ''),'backend_stdout_tail':str(scene.get('edf6_last_backend_stdout','') or '')[-16000:],'backend_stderr_tail':str(scene.get('edf6_last_backend_stderr','') or '')[-8000:],'details':details if isinstance(details,(dict,list,str,int,float,bool,type(None))) else repr(details)}
    if exc is not None:
        payload['exception_type']=type(exc).__name__;payload['exception']=str(exc);payload['traceback']=''.join(traceback.format_exception(type(exc),exc,exc.__traceback__))[-24000:]
    scene['edf6_last_technical_diagnostic']=json.dumps(payload,ensure_ascii=False,sort_keys=True)
    return payload

def _diagnostic_fail(op,context,phase,summary,remediation='',exc=None,details=None):
    _set_technical_diagnostic(context.scene,phase,'FAIL',summary,remediation,exc,details);op.report({'ERROR'},str(summary));return {'CANCELLED'}

def _require_first_save_complete(op,context,phase):
    if str(getattr(bpy.data,'filepath','') or '').strip():return None
    return _diagnostic_fail(op,context,phase,'Save the .blend before this operation','Use Save As once so project-relative recovery/build paths are stable.')

def _runtime_test_kit_from_scene(scene,project_path,out):
    st=scene.edf6_map
    result=build_runtime_test_kit(project_path,out,carrier_pack=st.runtime_test_carrier_pack,carrier_family=st.runtime_test_carrier_family,carrier_profile=st.runtime_test_carrier_profile,addon_version='0.6.8')
    scene['edf6_last_runtime_test_kit']=result['runtime_test_kit']['path'];scene['edf6_last_runtime_test_kit_report']=json.dumps(result,ensure_ascii=False);return result

def _native_asset_index_cache_path(st):
    """Return a project/editor-owned cache path; never fall back to AppData."""
    cache_raw=bpy.path.abspath(st.native_cache_dir) if st.native_cache_dir else ''
    if cache_raw:
        base=Path(cache_raw).expanduser().resolve()
    else:
        project_raw=bpy.path.abspath(st.project_dir) if st.project_dir else ''
        if not project_raw:
            raise ValueError('Set Project Folder or Native Prop Cache first; hidden AppData cache is disabled')
        base=Path(project_raw).expanduser().resolve()/'.edf6_map_tools'/'cache'
    path=base/'AssetIndex'/'EDF6_NATIVE_ASSET_INDEX.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    return path

class EDF6_OT_copy_technical_details(Operator):
    bl_idname='edf6.copy_technical_details';bl_label='Copy Technical Details'
    def execute(self,context):
        raw=str(context.scene.get('edf6_last_technical_diagnostic','') or '')
        if not raw:
            payload=_set_technical_diagnostic(context.scene,'none','INFO','No recorded failure.','Run Validate & Build or the failing action first.')
            raw=json.dumps(payload,indent=2,ensure_ascii=False,sort_keys=True)
        else:
            try:raw=json.dumps(json.loads(raw),indent=2,ensure_ascii=False,sort_keys=True)
            except Exception:pass
        context.window_manager.clipboard=raw
        self.report({'INFO'},'Technical details copied to clipboard')
        return {'FINISHED'}

class EDF6_OT_prepare_selected_native_v2(Operator):
    bl_idname='edf6.prepare_selected_native_v2';bl_label='Prepare Native-Reuse V2 Profile';bl_options={'REGISTER'}
    def execute(self,context):
        st=context.scene.edf6_map;i=st.native_asset_browser_index
        if not (0<=i<len(st.native_asset_browser_items)):
            self.report({'ERROR'},'Select a Native Asset Browser row first');return {'CANCELLED'}
        item=st.native_asset_browser_items[i]
        if item.qualification_status not in {'MAP_PLACED_SELF_CONTAINED_CANDIDATE','QUALIFIED_RUNTIME','QUALIFIED_RUNTIME_V2'}:
            self.report({'ERROR'},'V2 preparation is bounded to self-contained map candidates');return {'CANCELLED'}
        cache_raw=bpy.path.abspath(st.native_cache_dir) if st.native_cache_dir else ''
        if not cache_raw:
            self.report({'ERROR'},'Set Native Prop Cache folder first');return {'CANCELLED'}
        try:
            root=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve();rep,_,_=load_or_build_native_asset_index(root,force=False,cache_path=_native_asset_index_cache_path(st))
            authored=Path(__file__).resolve().parent/'Backend'/'Backends'/'clean_p7_profile'/'Profile'/'Collision'/'floatingislands01.mad'
            r=prepare_v2_profile_cache(root,rep,item.item_id or item.display_name,Path(cache_raw).expanduser().resolve(),authored_base_mad=authored)
            item.v2_profile_id=r['profile_id'];item.v2_contract_signature=str(r['qualification'].get('contract_signature',''))
            if r['qualification'].get('runtime_qualified'):
                item.qualification_status='QUALIFIED_RUNTIME_V2';item.placeable=True
                self.report({'INFO'},f"V2 profile ready and runtime-qualified: {r['profile_id']} ({r['qualified_count']}/{r['profile_count']} qualified in cache)")
            else:
                item.placeable=False
                self.report({'WARNING'},f"V2 profile cached but remains offline-only: {r['profile_id']}; Add stays locked")
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_prepare_golden_native_v2_cache(Operator):
    bl_idname='edf6.prepare_golden_native_v2_cache';bl_label='Prepare Golden Native-Reuse V2 Cache';bl_options={'REGISTER'}
    def execute(self,context):
        st=context.scene.edf6_map
        try:
            install_raw=bpy.path.abspath(st.edf6_install_dir) if st.edf6_install_dir else ''
            cache_raw=bpy.path.abspath(st.native_cache_dir) if st.native_cache_dir else ''
            if not install_raw:raise ValueError('Set EDF6 Installation first')
            if not cache_raw:raise ValueError('Set Native Prop Cache folder first')
            game=Path(install_raw).expanduser().resolve();cache=Path(cache_raw).expanduser().resolve()
            authored=Path(__file__).resolve().parent/'Backend'/'Backends'/'clean_p7_profile'/'Profile'/'Collision'/'floatingislands01.mad'
            fast=prepare_golden_v2_cache_fast(game,cache,[x['model'] for x in GOLDEN_V2_EXPECTED],authored_base_mad=authored)
            cx,cq=load_v2_cache_status(cache);resolved=resolve_golden_v2_profiles(cx,cq)
            rows=[{'model':r['model'],'profile_id':r['profile_id'],'authority':(r.get('qualification') or {}).get('authority')} for r in resolved]
            context.scene['edf6_golden_native_v2_cache']=json.dumps({'status':'PASS_GOLDEN_NATIVE_V2_CACHE','cache':str(cache),'profiles':rows,'prepare':'TARGETED_NW_EUROPE01','progress_log':fast.get('progress_log')},ensure_ascii=False,sort_keys=True)
            self.report({'INFO'},f'Golden Native-Reuse V2 cache PASS: {len(resolved)}/3 runtime-qualified profiles ready')
            return {'FINISHED'}
        except Exception as e:self.report({'ERROR'},str(e));return {'CANCELLED'}

class EDF6_OT_toggle_collision_debug(Operator):
    bl_idname='edf6.toggle_collision_debug';bl_label='Toggle Collision Debug View';bl_options={'REGISTER'}
    def execute(self,context):
        o=context.object
        if o is None or getattr(o,'edf6_map',None) is None:
            self.report({'ERROR'},'Select an authored object');return {'CANCELLED'}
        p=o.edf6_map
        if p.collision_mode!='OBJECT' or p.collision_object is None:
            self.report({'ERROR'},'Selected object must use Dedicated Object collision');return {'CANCELLED'}
        c=p.collision_object;active=bool(c.get('edf6_collision_debug_active',False))
        try:
            if not active:
                c['edf6_collision_debug_prev_display_type']=str(getattr(c,'display_type','SOLID'))
                c['edf6_collision_debug_prev_show_in_front']=bool(getattr(c,'show_in_front',False))
                c['edf6_collision_debug_prev_hidden']=bool(c.hide_get())
                c.hide_set(False);c.display_type='WIRE';c.show_in_front=True;c['edf6_collision_debug_active']=True
                self.report({'INFO'},f'Collision debug visible: {c.name}')
            else:
                prev=str(c.get('edf6_collision_debug_prev_display_type','SOLID'))
                if prev not in {'BOUNDS','WIRE','SOLID','TEXTURED'}:prev='SOLID'
                c.display_type=prev;c.show_in_front=bool(c.get('edf6_collision_debug_prev_show_in_front',False));c.hide_set(bool(c.get('edf6_collision_debug_prev_hidden',False)));c['edf6_collision_debug_active']=False
                self.report({'INFO'},f'Collision debug restored: {c.name}')
            return {'FINISHED'}
        except Exception as e:return _diagnostic_fail(self,context,'collision.debug','Could not toggle collision debug view','Check that the dedicated collision object still exists and is editable.',e)

class EDF6_OT_open_build_folder(Operator):
    bl_idname='edf6.open_build_folder';bl_label='Open Build Folder'
    def execute(self,context):
        path=Path(bpy.path.abspath(context.scene.edf6_map.build_dir or '//Build')).resolve();path.mkdir(parents=True,exist_ok=True)
        try:bpy.ops.wm.path_open(filepath=str(path))
        except Exception as e:return _diagnostic_fail(self,context,'build.open_folder','Could not open Build folder','Open the path manually from the project settings.',e,{'build_dir':str(path)})
        self.report({'INFO'},f'Build folder: {path}');return {'FINISHED'}

class EDF6_OT_deploy_map_build(Operator):
    bl_idname='edf6.deploy_map_build';bl_label='Deploy MAP Build to EDF6';bl_options={'REGISTER'}
    def invoke(self,context,event):return context.window_manager.invoke_confirm(self,event)
    def execute(self,context):
        st=context.scene.edf6_map;build=Path(bpy.path.abspath(st.build_dir or '//Build')).resolve();game=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve() if st.edf6_install_dir else None
        if game is None:return _diagnostic_fail(self,context,'deploy','EDF6 installation path is not configured','Set EDF6 Installation first. Deployment changes only hash-bound Mods/MAP resources; it never edits CPK or Mods/MISSION.')
        try:rep=deploy_map_build(build,game)
        except Exception as e:return _diagnostic_fail(self,context,'deploy','MAP deployment failed','Close EDF6, verify the game path and current deployment state, then retry. Restore is fail-closed on drift.',e)
        context.scene['edf6_last_map_deployment']=json.dumps(rep,ensure_ascii=False,sort_keys=True);_set_technical_diagnostic(context.scene,'deploy','PASS','MAP deployment ACTIVE_PASS','Close EDF6 before Restore Previous. Mission files were not modified.',details=rep)
        self.report({'INFO'},f"Deploy PASS: {rep.get('resource_count',0)} MAP resources active; Mods/MISSION untouched");return {'FINISHED'}

class EDF6_OT_check_map_deployment(Operator):
    bl_idname='edf6.check_map_deployment';bl_label='Check MAP Deployment'
    def execute(self,context):
        build=Path(bpy.path.abspath(context.scene.edf6_map.build_dir or '//Build')).resolve()
        try:rep=deployment_status(build)
        except Exception as e:return _diagnostic_fail(self,context,'deploy.status','Could not inspect deployment state','Copy Technical Details and inspect the project Build/.edf6_map_deploy state.',e)
        context.scene['edf6_last_map_deployment']=json.dumps(rep,ensure_ascii=False,sort_keys=True);ok=rep.get('status') in {'INACTIVE','ACTIVE_PASS'};_set_technical_diagnostic(context.scene,'deploy.status','PASS' if ok else 'FAIL',f"Deployment status: {rep.get('status')}",'Restore is intentionally blocked if active bytes drift.',details=rep)
        self.report({'INFO'} if ok else {'ERROR'},f"Deployment status: {rep.get('status')}");return {'FINISHED'} if ok else {'CANCELLED'}

class EDF6_OT_restore_map_deployment(Operator):
    bl_idname='edf6.restore_map_deployment';bl_label='Restore Previous MAP Files';bl_options={'REGISTER'}
    def invoke(self,context,event):return context.window_manager.invoke_confirm(self,event)
    def execute(self,context):
        build=Path(bpy.path.abspath(context.scene.edf6_map.build_dir or '//Build')).resolve()
        try:rep=restore_map_deployment(build)
        except Exception as e:return _diagnostic_fail(self,context,'deploy.restore','Restore refused or failed','Do not manually delete deployment state. Copy Technical Details; restore fails closed when active or backup bytes drift.',e)
        context.scene['edf6_last_map_deployment']=json.dumps(rep,ensure_ascii=False,sort_keys=True);_set_technical_diagnostic(context.scene,'deploy.restore','PASS','Previous MAP state restored byte-exact','',details=rep)
        self.report({'INFO'},'Restore PASS: previous Mods/MAP state restored byte-exact');return {'FINISHED'}

class EDF6_OT_check_test_map_session(Operator):
    bl_idname='edf6.check_test_map_session';bl_label='Check Test Map Session'
    def execute(self,context):
        try:
            st=context.scene.edf6_map
            if not str(st.edf6_install_dir or '').strip():raise TestMapSessionError('EDF6 Installation is not configured')
            game=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve()
            rep=check_runtime_test(game);context.scene['edf6_last_test_map_session']=json.dumps(rep,ensure_ascii=False,sort_keys=True)
            self.report({'INFO'},'Test Map session: '+rep.get('status','?'));return {'FINISHED'}
        except Exception as e:return _diagnostic_fail(self,context,'test_map.status','Test Map session check failed','Use Restore Test Session if a previous test was interrupted; otherwise verify the EDF6 installation path.',e)

class EDF6_OT_restore_test_map_session(Operator):
    bl_idname='edf6.restore_test_map_session';bl_label='Restore Test Session';bl_options={'REGISTER'}
    def execute(self,context):
        try:
            st=context.scene.edf6_map
            if not str(st.edf6_install_dir or '').strip():raise TestMapSessionError('EDF6 Installation is not configured')
            game=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve()
            rep=restore_runtime_test(game);context.scene['edf6_last_test_map_session']=json.dumps(rep,ensure_ascii=False,sort_keys=True)
            _set_technical_diagnostic(context.scene,'test_map.restore','PASS','Test Map session restored byte-exact',details=rep)
            self.report({'INFO'},'Test Map restore: '+rep.get('status','?'));return {'FINISHED'}
        except Exception as e:return _diagnostic_fail(self,context,'test_map.restore','Test Map restore refused or failed','Do not manually delete the recovery marker or backups. Copy Technical Details.',e)

class EDF6_OT_build_and_test_map(Operator):
    bl_idname='edf6.build_and_test_map';bl_label='Build & Test Map';bl_options={'REGISTER'}
    source_dirty_override:bpy.props.IntProperty(default=-1,min=-1,max=1,options={'HIDDEN'})
    _timer=None;_proc=None;_game_root=None
    def invoke(self,context,event):
        try:return context.window_manager.invoke_confirm(self,event)
        except Exception as exc:return _diagnostic_fail(self,context,'test_map.confirm','Could not open Build & Test confirmation','Run Validate & Build instead and Copy Technical Details.',exc)
    def _finish_restore(self,context,*,launch_error=None):
        wm=context.window_manager
        if self._timer is not None:
            try:wm.event_timer_remove(self._timer)
            except Exception:pass
            self._timer=None
        try:
            rep=restore_runtime_test(self._game_root);context.scene['edf6_last_test_map_session']=json.dumps(rep,ensure_ascii=False,sort_keys=True)
        except Exception as restore_exc:
            return _diagnostic_fail(self,context,'test_map.auto_restore','EDF6 exited but automatic Test Map restore failed','Use Restore Test Session immediately. Do not manually alter deployed MAP/carrier files.',restore_exc,{'launch_error':str(launch_error or '')})
        if launch_error is not None:
            return _diagnostic_fail(self,context,'test_map.launch','EDF6 launch failed; the test deployment was restored automatically','Check EDF6 Executable Override and installation path.',launch_error,{'restore':rep})
        _set_technical_diagnostic(context.scene,'test_map','PASS','EDF6 test process exited; exact previous map/carrier state restored',details=rep)
        self.report({'INFO'},'Test Map finished; previous EDF6 files restored byte-exact')
        return {'FINISHED'}
    def execute(self,context):
        blocked=_require_first_save_complete(self,context,'test_map')
        if blocked:return blocked
        st=context.scene.edf6_map
        try:
            if not str(st.edf6_install_dir or '').strip():raise TestMapSessionError('Set EDF6 Installation before Build & Test Map')
            game=Path(bpy.path.abspath(st.edf6_install_dir)).expanduser().resolve()
            if check_runtime_test(game).get('status')!='INACTIVE':raise TestMapSessionError('A Test Map session is already active; restore it first')
            build_result=bpy.ops.edf6.build_map(source_dirty_override=self.source_dirty_override)
            if 'CANCELLED' in build_result:raise TestMapSessionError('Validate & Build did not complete; Test Map was not installed')
            project_dir=Path(bpy.path.abspath(st.project_dir or '//EDF6_MapProject')).resolve();project_path=project_dir/'project.json'
            out=Path(bpy.path.abspath(st.build_dir or '//Build')).resolve()
            kit=_runtime_test_kit_from_scene(context.scene,project_path,out);zip_path=Path(kit['runtime_test_kit']['path']).resolve()
            session=activate_runtime_test(zip_path,game,project_dir);context.scene['edf6_last_test_map_session']=json.dumps(session,ensure_ascii=False,sort_keys=True)
            exe=find_edf6_executable(game,str(st.edf6_executable_path or '').strip())
            try:self._proc=subprocess.Popen([str(exe)],cwd=str(game))
            except Exception as launch_exc:
                self._game_root=game
                return self._finish_restore(context,launch_error=launch_exc)
            self._game_root=game
            self._timer=context.window_manager.event_timer_add(1.0,window=context.window)
            context.window_manager.modal_handler_add(self)
            _set_technical_diagnostic(context.scene,'test_map','ACTIVE',f'EDF6 launched for Test Map: {exe.name}','The temporary Build will be restored automatically after this EDF6 process exits. If Blender closes unexpectedly, use Restore Test Session on next launch.',details=session)
            self.report({'INFO'},f'Test Map active. In EDF6 open Offline -> {st.runtime_test_carrier_pack} -> mission 1. Restore is automatic after EDF6 exits.')
            return {'RUNNING_MODAL'}
        except Exception as e:return _diagnostic_fail(self,context,'test_map','Build & Test Map could not start','Check Build, EDF6 Installation, carrier MissionPack and EDF6 executable. No untracked deployment is allowed.',e)
    def modal(self,context,event):
        if event.type=='TIMER':
            if self._proc is None:return self._finish_restore(context,launch_error=RuntimeError('EDF6 process handle is unavailable'))
            if self._proc.poll() is not None:return self._finish_restore(context)
            return {'PASS_THROUGH'}
        # Deliberately do not cancel the restore watcher with ESC while EDF6 is running.
        return {'PASS_THROUGH'}

CLASSES=(EDF6_OT_build_and_test_map,EDF6_OT_check_map_deployment,EDF6_OT_check_test_map_session,EDF6_OT_copy_technical_details,EDF6_OT_deploy_map_build,EDF6_OT_open_build_folder,EDF6_OT_prepare_golden_native_v2_cache,EDF6_OT_prepare_selected_native_v2,EDF6_OT_restore_map_deployment,EDF6_OT_restore_test_map_session,EDF6_OT_toggle_collision_debug,)

def register():
    PG=getattr(bpy.types,'EDF6SceneSettings',None)
    if PG is not None and not hasattr(PG,'edf6_executable_path'):
        PG.edf6_executable_path=StringProperty(name='EDF6 Executable Override',subtype='FILE_PATH',description='Optional explicit EDF6.exe path used only by Build & Test Map. Leave empty to use EDF6.exe at the configured installation root')
    for c in CLASSES:
        try:bpy.utils.register_class(c)
        except ValueError:pass

def unregister():
    for c in reversed(CLASSES):
        try:bpy.utils.unregister_class(c)
        except Exception:pass
    PG=getattr(bpy.types,'EDF6SceneSettings',None)
    if PG is not None and hasattr(PG,'edf6_executable_path'):delattr(PG,'edf6_executable_path')
