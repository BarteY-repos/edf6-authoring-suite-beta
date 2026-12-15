#include "edf6_mission_ac_importer.h"

#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/math/math_funcs.h"
#include "core/string/print_string.h"
#include "core/templates/hash_map.h"
#include "scene/3d/node_3d.h"

#include "edf6_mission_authoring_nodes.h"
#include "edf6_mission_rmpa_importer.h"

namespace {

static String _windows_compare_path(const String &p_path) {
    String out = p_path.replace("\\", "/").simplify_path();
    while (out.length() > 1 && out.ends_with("/")) out = out.left(out.length() - 1);
    return out.to_lower();
}

struct EntitySpec {
    const char *fn;
    const char *type;
    const char *args[8];
    int argc;
};

static const EntitySpec ENTITY_SPECS[] = {
    { "CreateEnemyGroup", "enemy_group", { "name", "radius", "resource", "count", "hp_scale", "active", nullptr }, 6 },
    { "CreateEnemyGroupUG", "enemy_group_ug", { "name", "radius", "resource", "count", "hp_scale", "active", nullptr }, 6 },
    { "CreateEnemyGroup_Spawn", "enemy_group_spawn", { "name", "radius", "resource", "count", "hp_scale", "active", "spawn_delay" }, 7 },
    { "CreateEnemyGroupUG_Spawn", "enemy_group_ug_spawn", { "name", "radius", "resource", "count", "hp_scale", "active", "spawn_delay" }, 7 },
    { "CreateEnemyGroup_Area", "enemy_group_area", { "area", "resource", "count", "hp_scale", "active", nullptr, nullptr }, 5 },
    { "CreateEnemyGroup_Area_Spawn", "enemy_group_area_spawn", { "area", "resource", "count", "hp_scale", "active", "spawn_delay", nullptr }, 6 },
    { "CreateFlyingEnemyGroup_Area", "flying_enemy_group_area", { "area", "resource", "count", "hp_scale", "active", nullptr, nullptr }, 5 },
    { "CreateFlyingEnemyGroup_Area_Route", "flying_enemy_group_area_route", { "area", "route", "resource", "count", "hp_scale", "active", nullptr }, 6 },
    { "CreateFlyingEnemyGroup_OnRoute", "flying_enemy_group_on_route", { "route", "route_distance", "resource", "count", "hp_scale", "active", nullptr }, 6 },
    { "CreateEnemy", "enemy", { "name", "resource", "hp_scale", "active", nullptr, nullptr, nullptr }, 4 },
    { "CreateEnemy_Spawn", "enemy_spawn", { "name", "resource", "hp_scale", "active", "native_arg5", nullptr, nullptr, nullptr }, 5 },
    { "CreateEnemy2", "enemy2", { "name", "resource", "hp_scale", "active", nullptr, nullptr, nullptr, nullptr }, 4 },
    { "GetPartsObject", "parts_object", { "part_group", "part_index", nullptr, nullptr, nullptr, nullptr, nullptr, nullptr }, 2 },
    { "CreateEnemySquad", "enemy_squad", { "name", "radius", "resource", "hp_scale", "secondary_resource", "count", "secondary_hp_scale", "active" }, 8 },
    { "CreateFlyingEnemySquad_Area", "flying_enemy_squad_area", { "area", "resource", "hp_scale", "secondary_resource", "count", "secondary_hp_scale", "active", nullptr }, 7 },
    { "CreateMob_Path", "mob_path", { "route", "count", "spawn_delay", "lifetime", nullptr, nullptr, nullptr, nullptr }, 4 },
    { "CreateFriend", "friend", { "name", "resource", "hp_scale", "active", nullptr, nullptr, nullptr }, 4 },
    { "CreateFriendSquad", "friend_squad", { "name", "radius", "resource", "secondary_resource", "count", "hp_scale", "active" }, 7 },
    { "CreateFriendGroup", "friend_group", { "name", "radius", "resource", "count", "hp_scale", "active", nullptr }, 6 },
    { "CreateNeutral", "neutral", { "name", "resource", "hp_scale", nullptr, nullptr, nullptr, nullptr }, 3 },
    { "CreateVehicle", "vehicle", { "name", "resource", nullptr, nullptr, nullptr, nullptr, nullptr }, 2 },
    { "CreateVehicle2", "vehicle_scaled", { "name", "resource", "hp_scale", nullptr, nullptr, nullptr, nullptr }, 3 },
    { "CreateTransporter", "transporter", { "transporter_start", "transporter_drop", "transporter_resource", "transporter_aux", "transporter_payload", "transporter_level", nullptr, nullptr }, 6 },
    { "CreateFriendTransporter", "friend_transporter", { "transporter_start", "transporter_drop", "transporter_resource", "transporter_aux", "transporter_payload", "transporter_level", nullptr, nullptr }, 6 },
    { "CreateSergent", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateSergentFollower", "story_followers", { "story_point", "story_radius", "story_level", "story_auto_follow", nullptr }, 4 },
    { "CreateSergentFollower2", "story_followers", { "story_point", "story_point2", "story_point3", "story_level", "story_auto_follow", nullptr }, 5 },
    { "CreateSergentSquad", "story_npc", { "story_point", "story_radius", "story_level", "story_auto_follow", nullptr }, 4 },
    { "CreateSergent_n605", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateSergentSquad_n605", "story_npc", { "story_point", "story_radius", "story_level", "story_auto_follow", nullptr }, 4 },
    { "CreateSergentSquad_OMG", "story_npc", { "story_point", "story_radius", "story_level", "story_auto_follow", nullptr }, 4 },
    { "CreateSergentFollower2_n605", "story_followers", { "story_point", "story_point2", "story_point3", "story_level", "story_auto_follow", nullptr }, 5 },
    { "CreateColonel", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateColonel_NoWeapon", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateColonelSquad", "story_npc", { "story_point", "story_radius", "story_member_resource", "story_member_count", "story_level", "story_auto_follow", nullptr }, 6 },
    { "CreateLieutenant", "story_npc", { "story_point", "story_leader_resource", "story_level", "story_auto_follow", nullptr }, 4 },
    { "CreateLieutenantSquad", "story_npc", { "story_point", "story_radius", "story_leader_resource", "story_member_resource", "story_member_count", "story_level", "story_auto_follow", nullptr }, 7 },
    { "CreateProfessor", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateProfessor_NoWeapon", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateProfessor_Brazer", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateProfessorSquad", "story_npc", { "story_point", "story_radius", "story_member_resource", "story_member_count", "story_level", "story_auto_follow", nullptr }, 6 },
    { "CreateCorporal", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateCorporal_n604", "story_npc", { "story_point", "story_level", "story_auto_follow", nullptr }, 3 },
    { "CreateCorporal_n604_Squad", "story_npc", { "story_point", "story_radius", "story_member_resource", "story_member_count", "story_level", "story_auto_follow", nullptr }, 6 },
};

struct FactorSpec {
    const char *fn;
    const char *type;
};

static const FactorSpec FACTOR_SPECS[] = {
    { "Factor_Wait", "wait" }, { "Factor_WaitNC", "wait_nc" }, { "Factor_Timer", "timer" },
    { "Factor_AllEnemyDestroy", "all_enemy_destroyed" }, { "Factor_TeamObjectCount", "team_object_count" },
    { "Factor_AreaTeamObjectCount", "area_team_object_count" }, { "Factor_TeamEncount", "team_encount" },
    { "Factor_TeamNotEncount", "team_not_encount" }, { "Factor_FlagOn", "flag_on" }, { "Factor_FlagOff", "flag_off" },
    { "Factor_PlayerAreaIn", "player_area_in" }, { "Factor_ObjectDurability", "object_durability" },
    { "Factor_ObjectDestroy", "object_destroyed" }, { "Factor_ObjectAlive", "object_alive" },
    { "Factor_ObjectEncount", "object_encount" }, { "Factor_RideVehicle", "ride_vehicle" },
    { "Factor_AiMoveEnd", "ai_move_end" }, { "Factor_AiMoveEndOrDie", "ai_move_end_or_die" }, { "Factor_AiFollow", "ai_follow" },
    { "Factor_GeneratorEnemyCount", "generator_enemy_count" }, { "Factor_WaitGeneratorEnd", "wait_generator_end" },
    { "Factor_GroupObjectCount", "group_object_count" }, { "Factor_GroupObjectEncount", "group_object_encount" },
    { "Factor_GroupObjectDistance", "group_object_distance" }, { "Factor_GroupObjectDurability", "group_object_durability" },
    { "Factor_DifficultyOverEqu", "difficulty_over_equ" }, { "Factor_DifficultyLessEqu", "difficulty_less_equ" },
    { "Factor_IsRetry", "is_retry" }, { "Factor_IsNotRetry", "is_not_retry" }, { "Factor_IsOnlineMode", "is_online_mode" },
    { "Factor_TeamBigObjectCount", "team_big_object_count" }, { "Factor_PlayerObjectDistance", "player_object_distance" },
    { "Factor_ObjectDistance", "object_distance" }, { "Factor_ObjectAreaIn", "object_area_in" }, { "Factor_PlayerAreaIn_Meeting", "player_area_in_meeting" }, { "Factor_PointDistance", "point_distance" },
    { "Factor_ObjectPartsCount", "object_parts_count" }, { "Factor_JormungandFace_WaitPhase3", "jormungand_face_wait_phase3" }, { "Factor_VehicleWeaponAmmoEmpty", "vehicle_weapon_ammo_empty" }, { "Factor_ObjectResurrection", "object_resurrection" },
};

struct ActionSpec {
    const char *fn;
    const char *type;
};

static const ActionSpec ACTION_SPECS[] = {
    { "Wait", "wait" }, { "Bgm", "bgm" }, { "StopBgm", "stop_bgm" }, { "CrossFadeBgm", "crossfade_bgm" }, { "Bgm2", "bgm2" },
    { "Voice", "voice" }, { "WaitVoice", "wait_voice" }, { "Dialog_Message", "dialog_message" }, { "Dialog_Notification", "dialog_notification" },
    { "EnableAiRandomTalk", "enable_ai_random_talk" }, { "DisableAiRandomTalk", "disable_ai_random_talk" }, { "SetEnablePause", "set_enable_pause" },
    { "SendTeamEncount", "send_team_encount" }, { "FlagOn", "set_flag_on" }, { "FlagOff", "set_flag_off" },
    { "MissionClear", "mission_clear" }, { "MissionClear_EDF5", "mission_clear" }, { "MissionClear_MissionPack2", "mission_clear" }, { "internal_Exit", "mission_result_exit" }, { "MissionPack2Startup", "mission_pack2_startup" }, { "MissionClear_Kaihen", "mission_clear" }, { "MissionClear_TimeMachine", "mission_clear" }, { "FinalMissionClear", "mission_clear" }, { "MissionEscapeClear", "mission_escape_clear" }, { "MissionEscapeClear_EDF5", "mission_escape_clear" }, { "ResetTimer", "reset_timer" },
    { "SetMissionLevel", "set_mission_level" }, { "SetMissionLevelFix", "set_mission_level_fix" }, { "SetPlayerControlMaskFlags", "set_player_control_mask" },
    { "WaitPlayerEvent", "wait_player_event" }, { "PlayerIgnoreDamageEventMode", "player_ignore_damage_event" }, { "PlayerStealthMode", "player_stealth_mode" },
    { "PlaySe", "play_se" }, { "RadioVoice", "radio_voice" }, { "RadioBegin", "radio_begin" }, { "RadioEnd", "radio_end" }, { "TalkBegin", "talk_begin" }, { "TalkEnd", "talk_end" }, { "Alert_EnemyIncoming", "alert_enemy_incoming" }, { "Alert_StrongEnemyIncoming", "alert_strong_enemy_incoming" }, { "Speak_Radio", "speak_radio" }, { "Speak_Single", "speak_single" }, { "Voice2", "voice2" }, { "Talk_AddSingleFollower", "talk_single_follower" }, { "SceneEffect_StartFade", "scene_effect_fade" }, { "ResetScene", "reset_scene" }, { "SetUndergroundSoundReverve", "set_underground_sound_reverve" }, { "Merman_FogScene", "merman_fog_scene" }, { "Merman_FogRevert", "merman_fog_revert" }, { "SetAlternateHistorySky", "set_alternate_history_sky" }, { "SetAlternateHistorySky2", "set_alternate_history_sky2" },
    { "EnvFadeAnimation", "event_light_native" }, { "RevertEnvFadeAnimation", "event_light_native" }, { "RevertAllEnvFadeAnimation", "event_light_native" },
    { "RotateLightDirection", "event_light_native" }, { "SetLightGroupColor", "event_light_native" }, { "AddLightGroupAnimation", "event_light_native" },
    { "AddPointLightGroup", "event_light_native" }, { "AddSpotLightGroup", "event_light_native" }, { "EnvMode", "event_light_native" },
    { "EventLightTool_EnvFadeAnimation", "event_light_native" }, { "EventLightTool_RevertEnvFadeAnimation", "event_light_native" },
    { "EventLightTool_RevertAllEnvFadeAnimation", "event_light_native" }, { "EventLightTool_SetLightGroupColor", "event_light_native" },
    { "EventLightTool_AddLightGroupAnimation", "event_light_native" }, { "EventLightTool_AddPointLightGroup", "event_light_native" },
    { "EventLightTool_AddSpotLightGroup", "event_light_native" }, { "EventLightTool_EnvMode", "event_light_native" },
    { "SceneEffect_Rain", "scene_effect_weather" }, { "SceneEffect_Snow", "scene_effect_weather" }, { "SceneEffect_FugitiveDust", "scene_effect_weather" }, { "SceneEffect_Fog", "scene_effect_weather" },
    { "SetFullLightWeightMode", "set_full_light_weight_mode" }, { "EventSe", "event_se" }, { "Explosion", "explosion" }, { "Quake", "quake" },
    { "SetAiFormationRadius", "set_ai_formation_radius" }, { "ClearAiObjectDirection", "clear_ai_direction" },
    { "SetAiEncountRouteCancel", "set_ai_encount_route_cancel" }, { "SetHumanControlMaskFlags", "set_human_control_mask" },
    { "EnableHumanExplosionDown", "enable_human_explosion_down" }, { "SetObjectPosition", "set_object_position" },
    { "SetAiObjectDirection_Point", "set_ai_direction_point" }, { "LookCameraToObject", "look_camera_to_object" }, { "LookCameraToArea", "look_camera_to_area" }, { "LookCameraToArea_Infinit", "look_camera_to_area_infinit" },
    { "LookCameraToJbect_Infnit", "look_camera_to_object_infinit" }, { "EndLookCamera", "end_look_camera" }, { "SetPlayerCameraType", "set_player_camera_type" },
    { "GetFollowerObject", "get_follower_object" }, { "CreateEventObject", "create_event_object" }, { "SetAiNavMesh_IgnoreShutterEdge", "set_ai_navmesh_ignore_shutter_edge" }, { "DispRouteGuideToAreaEX", "route_guide_to_area_ex" }, { "WhiteOutMessage", "story_message_create" }, { "BlackOutMessage", "story_message_create" }, { "AddText", "story_message_add_text" }, { "AddText_Direct", "story_message_add_text" }, { "WaitClose", "ui_wait_close" }, { "Fade_Control", "ui_fade_control" }, { "Fade_WaitComplete", "ui_wait_fade" }, { "DispRouteGuideToObject", "route_guide_to_object" }, { "DispRouteGuideToArea", "route_guide_to_area" }, { "SetPlayerMoveSpeedLimit", "set_player_move_speed_limit" }, { "ResetPlayerMoveSpeedLimit", "reset_player_move_speed_limit" }, { "SetPlayerHudShow", "set_player_hud_show" }, { "CreateUi", "ui_create" }, { "CreateUI", "ui_create" }, { "CreateUI_File", "ui_create" }, { "CloseUi", "ui_close" }, { "FadeUiControl", "ui_fade_control" }, { "WaitFadeUiComplete", "ui_wait_fade" }, { "SetMoveArea", "set_move_area" }, { "SetSoldierBattleMoveSpeelMultiply", "set_soldier_battle_move_speed_multiplier" }, { "Player_CancelSubWeapon", "player_cancel_subweapon" },
    { "SetAiFollow", "set_ai_follow" }, { "SetAiObjectDirection_Object", "set_ai_direction_object" },
    { "AppealAnimation", "appeal_animation" }, { "AppealAnimation_Loop", "appeal_animation_loop" }, { "AppealAnimationEnd", "appeal_animation_end" },
    { "SetCharacterRandomTalk", "set_character_random_talk" }, { "SetAiRoute", "set_ai_route" }, { "SetAiMoveSpeed", "set_ai_move_speed" },
    { "SetAiPath", "set_ai_path" }, { "WaitAiMoveEnd", "wait_ai_move_end" },
    { "Vehicle_SetAiAttack", "vehicle_set_ai_attack" }, { "Vehicle_SetAiTacticsMode", "vehicle_set_ai_tactics_mode" },
    { "SetAiVehicleAttack", "vehicle_set_ai_attack" }, { "SetAiVehicleTacticsMode", "vehicle_set_ai_tactics_mode" },
    // R15H29 evidence-gated boss/special native calls. Exact style/arity is compiler-whitelisted.
    { "EDF6_GrandMother_EnemyWarpIn2", "special_native_call" },
    { "EDF6_TimeShip_CreatePodCrue", "special_native_call" },
    { "EDF6_TimeShip_Warp", "special_native_call" },
    { "MovingFort_Activate", "special_native_call" },
    { "EDF6_TimeShip_Anchor_Falling", "special_native_call" },
    { "EDF6_TimeShip_Warp2", "special_native_call" },
    { "EDF6_TimeShip_SetForceHatchOpen", "special_native_call" },
    { "EDF6_TimeShip_WarpVanish", "special_native_call" },
    { "MovingFortress_Activate", "special_native_call" },
    { "EDF6_TimeShip_DropAnchor", "special_native_call" },
    { "EDF6_TimeShip_DropPod", "special_native_call" },
    { "EDF6_GrandMother_SetEnemyGeneratorArea", "special_native_call" },
    { "EDF6_GrandMother_GateOpen", "special_native_call" },
    { "EDF6_GrandMother_SetRotation", "special_native_call" },
    { "EDF6_GrandMother_SetTransformAnimation", "special_native_call" },
    { "EDF6_GrandMother_WeakParts_SetDestroyEffectLoop", "special_native_call" },
    { "EDF6_TimeShip_CreatePods", "special_native_call" },
    { "EDF6_GrandMother_GateClose", "special_native_call" },
    { "EDF6_TimeShip_Anchor_SetGunBatteryState", "special_native_call" },
    { "EDF6_FlyingDyno_SetAutoDownRatio", "special_native_call" },
    { "EDF6_FlyingDyno_SetForm", "special_native_call" },
    { "EDF6_GrandMother_SetCoreActive", "special_native_call" },
    { "EDF6_FlyingDyno_SetFlyingMode", "special_native_call" },
    { "EDF6_GrandMother_EnemyWarpIn", "special_native_call" },
    { "EDF6_GrandMother_SetPartsAttack", "special_native_call" },
    { "EDF6_TimeShip_DropAnchor2", "special_native_call" },
    { "EDF6_FlyingDyno_ForceDown", "special_native_call" },
    { "EDF6_FlyingDyno_SetAutoWakeup", "special_native_call" },
    { "EDF6_FlyingDyno_Wakeup", "special_native_call" },
    { "EDF6_GrandMother_Arm_AdjustDurability", "special_native_call" },
    { "EDF6_TimeShip_DropAllPods", "special_native_call" },
    { "EDF6_FlyingDyno_SetBuildingDestruction", "special_native_call" },
    { "EDF6_GrandMother_EnableFlayingLimit", "special_native_call" },
    { "EDF6_GrandMother_SetPhase", "special_native_call" },
    // R15H32: broad normal object/combat semantics proven by shipping corpus.
    { "SetTalkVariationID", "special_native_call" },
    { "Unfollow", "special_native_call" },
    { "FixAiDirection", "special_native_call" },
    { "SetAiVehicleIgnoreShutterEdge", "special_native_call" },
    { "SetEncountReEntry", "special_native_call" },
    { "DeleteSquad", "special_native_call" },
    { "SetPositionAndDir", "special_native_call" },
    // Receiver calls of the shipping missions (Spawn: chained after a Create call).
    { "Spawn", "special_native_call" },
    { "SetPosition", "special_native_call" },
    { "Human_SetControlMaskFlags", "special_native_call" },
    { "Human_EnableExplosionDown", "special_native_call" },
    { "Resurrection", "special_native_call" },
    // R15H35: corpus-proven mob/talk/presentation helpers.
    { "CreateMobGroup2", "special_native_call" },
    { "DeleteMob", "special_native_call" },
    { "RegisterDefaultMob", "special_native_call" },
    { "Talk_AddSingleSoldier2", "special_native_call" },
    { "Alert_Reinforce", "alert_reinforce" },
    // R15H41: exact common/presentation helpers. Speak_Multi/WhiteIn/SetDarkEnv are ASCOMMON-proven; TalkCondition is shipping-form proven.
    { "Speak_Multi", "special_native_call" },
    { "WhiteIn", "special_native_call" },
    { "SetDarkEnv", "special_native_call" },
    { "TalkCondition", "special_native_call" },
    // R15H52: active base-EDF6 debug/presentation calls.
    { "TempMessage", "special_native_call" },
    { "TempMessageW", "special_native_call" },
    { "TestDrawText", "special_native_call" },
    // R15H42: shipping receiver controls, including ObjectGroup[index] receivers.
    { "FarObject_PlayAnimation", "special_native_call" },
    { "Vehicle_SetRideEnable", "special_native_call" },
    // R15H55: source-proven DLC mission-local helper calls become bounded compound actions.
    { "CreateNanoEgg", "compound_helper_call" }, { "TimeshipIncoming", "compound_helper_call" }, { "AnkerIncoming", "compound_helper_call" },
    { "StopAllGenerator", "compound_helper_call" }, { "DeleteArm", "compound_helper_call" }, { "AdjustArmDurability", "compound_helper_call" },
    // R15H43: low-frequency residual native forms proven by ASCOMMON/shipping source.
    { "CreateEfs", "special_native_object_return" },
    { "Efs_EndLoop", "special_native_call" },
    { "Vehicle_FortressRobo_SetNoDownMode", "special_native_call" },
    { "CreateEventObject2", "special_native_call" },
    { "nw_Danti01_haikyo_ApplyMaterial", "special_native_call" },
    // R15H37: ordinary gameplay controls proven directly by shipping corpus.
    { "RideVehicle", "special_native_call" },
    { "SetVehicleRide", "special_native_call" },
    { "Capture", "special_native_call" },
    { "CancelAiRoute", "special_native_call" },
    { "SetLightWeightMode", "special_native_call" },
    { "ExcludeTeamManager", "special_native_call" },
    { "CreateEnemy_FollowerGroup", "special_native_call" },
    { "SetTeamDamageAdjust_Squad", "special_native_call" },
    { "SetTeamDamageAdjust", "special_native_call" },
    { "LockAttackTarget", "special_native_call" },
    { "SetupVehicle", "special_native_call" },
    { "SetRagdollManagerAcceptGeneratorObjectMode", "special_native_call" },
    { "Action2", "special_native_call" },
    // R15H31: remaining evidence-gated native calls. Targetless globals use global_direct;
    // receiver families preserve exact shipping method form/arity.
    { "SuicideTeamObject", "special_native_call" },
    { "SetPlayerControlMaskFlags_1P", "special_native_call" },
    { "CreatePlayer_InitWeapon", "special_native_call" },
    { "EDF6_SpiderEggSac_SetScale", "special_native_call" },
    { "EDF6_JormungandHead_SetMeteorInterval", "special_native_call" },
    { "EDF6_Jormungand_ActivateAdditionalParts", "special_native_call" },
    { "EDF6_Jormungand_ActivateNextSection", "special_native_call" },
    { "EDF6_JormungandHead_SetRingState", "special_native_call" },
    // R15H30: proven return-producing GrandMother forms are separate from void/self calls.
    { "EDF6_GrandMother_CreateParts", "special_native_object_return" },
    { "EDF6_GrandMother_EnemyWarpOut", "special_native_object_return" },
    { "EDF6_GrandMother_CreateParts_Circle", "special_native_group_return" },
    { "SetAiAutoFollow", "set_ai_auto_follow" }, { "SetAiChaseLeader", "set_ai_chase_leader" },
    { "SetAiRouteNavigate", "set_ai_route_navigate" }, { "SetAiRoute_DeleteWheneDone", "set_ai_route_delete_when_done" },
    { "FixAiPosition", "fix_ai_position" }, { "FixObjectAiPosition", "fix_ai_position" }, { "SetAiNavMesh_CostModifierEnable", "set_ai_navmesh_cost_modifier_enable" }, { "SetAiNavMesh_StraightMode", "set_ai_navmesh_straight_mode" },
    { "SetAcceptEncount", "set_accept_encount" }, { "SetEncountReportRadius", "set_encount_report_radius" },
    { "MapObjectDestroy", "map_object_destroy" }, { "MapObjectDestroy2", "map_object_destroy2" }, { "MapObjectDestroy3", "map_object_destroy3" }, { "MapObjectDestroy4", "map_object_destroy4" }, { "MapObjectInvincible", "map_object_invincible" },
    { "MapObjectDestroy4_Group", "map_object_destroy4_group" }, { "MapObjectInvincible_Group", "map_object_invincible_group" },
    { "DropBoat_SetCrew", "dropboat_set_crew" }, { "SetDropBoatCrew", "dropboat_set_crew" },
    { "DropBoat_SetAutoCruise", "dropboat_set_auto_cruise" }, { "SetDropBoatAutoCruise", "dropboat_set_auto_cruise" },
    { "DropBoat_Drop", "dropboat_drop" }, { "SetDropBoatDrop", "dropboat_drop" },
    { "AirStrike2", "airstrike_object" }, { "AirStrike", "airstrike_object" }, { "PointAirStrike", "airstrike_point" },
    { "SetAutoResurrection", "set_auto_resurrection" }, { "SetObjectAutoResurrection", "set_auto_resurrection" },
    { "SetAutoResurrectionSquad", "set_auto_resurrection_squad" }, { "ResurrectionSquad", "resurrection_squad" }, { "ResurrectionTeamObject", "resurrection_team_object" },
    { "InstantGenerateEnemy_Area", "instant_generate_enemy_area" }, { "InstantGenerateEnemy_AreaEX", "instant_generate_enemy_area" }, { "SetEnemyGenerator", "set_enemy_generator" }, { "SetInstantEnemyGenerator", "set_instant_enemy_generator" }, { "CancelEnemyGenerator", "cancel_enemy_generator" }, { "SetObjectInvincible", "set_object_invincible" }, { "SetInvincible", "set_object_invincible" }, { "SetObjectDurability", "set_object_durability" }, { "SetDurability", "set_object_durability" },
    { "SetObjectDurabilityMin", "set_object_durability_min" }, { "SetDurabilityMin", "set_object_durability_min" }, { "ObjectAction", "object_action" }, { "SetIgnoreDamageEventMode", "set_ignore_damage_event" },
    { "SetEncount", "set_encount" }, { "SetTeamID", "set_team" }, { "DeleteObject", "delete_object" }, { "Delete", "delete_object" }, { "ObjectSuicide", "object_suicide" }, { "Suicide", "object_suicide" },
    { "Talk_AddSingle", "talk_single" }, { "Talk_AddSingleSoldier", "talk_single_soldier" },
    { "Talk_AddFollowers", "talk_followers" }, { "Talk_AddEnemies", "talk_enemies" },
    { "ToObjectGroup", "object_group_add_entity" },
};

static const EDF6MissionACImporter::Call *_find_call_by_id(const Vector<EDF6MissionACImporter::Call> &p_calls, const String &p_id) {
    for (const EDF6MissionACImporter::Call &c : p_calls) {
        if (c.id == p_id) {
            return &c;
        }
    }
    return nullptr;
}

static int _find_chain_entity_index(const Vector<EDF6MissionACImporter::Call> &p_calls, const Vector<String> &p_entity_call_ids, const String &p_call_id) {
    String id = p_call_id;
    for (int guard = 0; guard < 16 && !id.is_empty(); guard++) {
        const int direct = p_entity_call_ids.find(id); if (direct >= 0) return direct;
        const EDF6MissionACImporter::Call *c = _find_call_by_id(p_calls, id); if (!c) break; id = c->chain_parent_call_id;
    }
    return -1;
}

static EDF6MissionEvent *_find_event_for_body(const Vector<EDF6MissionEvent *> &p_events, const Vector<String> &p_bodies, const String &p_body) {
    for (int i = 0; i < p_events.size() && i < p_bodies.size(); i++) {
        if (p_bodies[i] == p_body) {
            return p_events[i];
        }
    }
    return nullptr;
}

static EDF6MissionEvent *_find_event_by_event_id(const Vector<EDF6MissionEvent *> &p_events, const String &p_event_id) {
    for (EDF6MissionEvent *event : p_events) if (event && event->get_event_id() == p_event_id) return event;
    return nullptr;
}

static EDF6MissionEvent *_find_event_for_source_event(const Vector<EDF6MissionEvent *> &p_events, const Vector<String> &p_source_event_ids, const String &p_source_event_id) {
    for (int i = 0; i < p_events.size() && i < p_source_event_ids.size(); i++) {
        if (p_source_event_ids[i] == p_source_event_id) {
            return p_events[i];
        }
    }
    return nullptr;
}

static String _event_id_from_handler(const String &p_handler) {
    String id = p_handler;
    if (id.begins_with("__") && id.ends_with("_game_event")) {
        id = id.substr(2, id.length() - 2 - String("_game_event").length());
    }
    String out = "event_";
    for (int i = 0; i < id.length(); i++) {
        const char32_t c = id[i];
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_') {
            out += String::chr(c).to_lower();
        } else {
            out += "_";
        }
    }
    return out;
}

static String _arg_text(const EDF6MissionACImporter::Call &p_call, int p_index) {
    return (p_index >= 0 && p_index < p_call.args.size()) ? p_call.args[p_index].text.strip_edges() : String();
}

static void _set_binding_property(Dictionary &r_props, const String &p_name, const EDF6MissionACImporter::Call &p_call, int p_arg_index) {
    Dictionary b;
    b["call_id"] = p_call.id;
    b["arg_index"] = p_arg_index;
    if (p_arg_index == -4 && !p_call.assignment_declaration_type.is_empty() && p_call.assignment_declaration_span.end > p_call.assignment_declaration_span.start) {
        b["source_start"] = p_call.assignment_declaration_span.start; b["source_end"] = p_call.assignment_declaration_span.end; b["original_text"] = p_call.assignment_declaration_type; r_props[p_name] = b; return;
    }
    if (p_arg_index == -2 && !p_call.assignment_target.is_empty() && p_call.assignment_target_span.end > p_call.assignment_target_span.start) {
        b["source_start"] = p_call.assignment_target_span.start; b["source_end"] = p_call.assignment_target_span.end; b["original_text"] = p_call.assignment_target; r_props[p_name] = b; return;
    }
    if (p_arg_index == -1 && !p_call.receiver.is_empty() && p_call.receiver_span.end > p_call.receiver_span.start) {
        b["source_start"] = p_call.receiver_span.start;
        b["source_end"] = p_call.receiver_span.end;
        b["original_text"] = p_call.receiver;
        r_props[p_name] = b;
        return;
    }
    if (p_arg_index == -3 && p_call.function_span.end > p_call.function_span.start) {
        b["source_start"] = p_call.function_span.start;
        b["source_end"] = p_call.function_span.end;
        b["original_text"] = p_call.function;
        r_props[p_name] = b;
        return;
    }
    if (p_arg_index < 0 || p_arg_index >= p_call.args.size()) return;
    b["source_start"] = p_call.args[p_arg_index].span.start;
    b["source_end"] = p_call.args[p_arg_index].span.end;
    b["original_text"] = p_call.args[p_arg_index].text;
    r_props[p_name] = b;
}

static void _set_binding_vector3_property(Dictionary &r_props, const String &p_name, const EDF6MissionACImporter::Call &p_call, int p_x, int p_y, int p_z) {
    const int indices[3] = { p_x, p_y, p_z };
    Array components;
    for (int component = 0; component < 3; component++) {
        const int arg = indices[component];
        if (arg < 0 || arg >= p_call.args.size()) return;
        Dictionary c;
        c["component"] = component;
        c["arg_index"] = arg;
        c["source_start"] = p_call.args[arg].span.start;
        c["source_end"] = p_call.args[arg].span.end;
        c["original_text"] = p_call.args[arg].text;
        components.push_back(c);
    }
    Dictionary b;
    b["call_id"] = p_call.id;
    b["kind"] = "vector3_components";
    b["components"] = components;
    r_props[p_name] = b;
}

static String _node_name_for_entity(const String &p_name, const String &p_fallback) {
    String n = p_name.strip_edges();
    if (n.is_empty()) {
        n = p_fallback;
    }
    n = n.replace("/", "_").replace("\\", "_").replace(":", "_").replace("@", "_");
    return n;
}

static String _source_binding_for_node(Node *p_node) {
    if (EDF6MissionPlayerStart3D *n = Object::cast_to<EDF6MissionPlayerStart3D>(p_node)) return n->get_source_binding_json();
    if (EDF6MissionRoutePoint3D *n = Object::cast_to<EDF6MissionRoutePoint3D>(p_node)) return n->get_source_binding_json();
    if (EDF6MissionRoute3D *n = Object::cast_to<EDF6MissionRoute3D>(p_node)) return n->get_source_binding_json();
    if (EDF6MissionArea3D *n = Object::cast_to<EDF6MissionArea3D>(p_node)) return n->get_source_binding_json();
    if (EDF6MissionEntity3D *n = Object::cast_to<EDF6MissionEntity3D>(p_node)) return n->get_source_binding_json();
    if (EDF6MissionEvent *n = Object::cast_to<EDF6MissionEvent>(p_node)) return n->get_source_binding_json();
    if (EDF6MissionFactor *n = Object::cast_to<EDF6MissionFactor>(p_node)) return n->get_source_binding_json();
    if (EDF6MissionAction *n = Object::cast_to<EDF6MissionAction>(p_node)) return n->get_source_binding_json();
    return String();
}

static void _collect_source_bound_nodes(Node *p_node, Vector<Node *> &r_nodes) {
    if (!p_node) return;
    if (!_source_binding_for_node(p_node).is_empty()) r_nodes.push_back(p_node);
    for (int i = 0; i < p_node->get_child_count(); i++) {
        _collect_source_bound_nodes(p_node->get_child(i), r_nodes);
    }
}

static String _escape_ac_string(const String &p_value) {
    return p_value.replace("\\", "\\\\").replace("\"", "\\\"").replace("\r", "\\r").replace("\n", "\\n");
}

static String _format_float_like_source(double p_value, const String &p_original) {
    String out = String::num(p_value, 9);
    if (out.contains(".") && !p_original.contains(".") && Math::is_equal_approx(p_value, Math::round(p_value))) {
        out = String::num_int64((int64_t)Math::round(p_value));
    }
    const String trimmed = p_original.strip_edges();
    if (trimmed.ends_with("f") || trimmed.ends_with("F")) out += "f";
    return out;
}

static String _condition_term_key(String t) {
    t = t.strip_edges();
    while (t.length() >= 2 && t[0] == '(' && t[t.length() - 1] == ')') t = t.substr(1, t.length() - 2).strip_edges();
    String compact;
    for (int i = 0; i < t.length(); i++) if (t[i] != ' ' && t[i] != '\t' && t[i] != '\r' && t[i] != '\n') compact += String::chr(t[i]);
    if (compact == "IsOnlineMode()") return "IsOnlineMode()==true";
    if (compact == "!IsOnlineMode()") return "IsOnlineMode()==false";
    if (compact == "IsRetry()") return "IsRetry()==true";
    if (compact == "!IsRetry()") return "IsRetry()==false";
    if (compact == "Online_IsClient()") return "Online_IsClient()==true";
    if (compact == "!Online_IsClient()") return "Online_IsClient()==false";
    static const char *ops[] = { "<=", ">=", "==", "!=", "<", ">" };
    int at = -1; String op;
    for (const char *candidate : ops) { const String c = candidate; const int f = compact.find(c); if (f >= 0 && (at < 0 || f < at)) { at = f; op = c; } }
    if (at < 0) return compact;
    String lhs = compact.substr(0, at), rhs = compact.substr(at + op.length());
    auto flip = [](const String &x) -> String { if (x == "<") return ">"; if (x == "<=") return ">="; if (x == ">") return "<"; if (x == ">=") return "<="; return x; };
    if (rhs == "GetDifficulty()" || rhs == "IsOnlineMode()" || rhs == "IsRetry()" || rhs == "Online_IsClient()" || rhs == "PlayerCount()" || rhs.begins_with("GetPlayerSoldierType(")) { const String tmp = lhs; lhs = rhs; rhs = tmp; op = flip(op); }
    if (rhs.to_upper() == "TRUE") rhs = "true"; else if (rhs.to_upper() == "FALSE") rhs = "false";
    return lhs + op + rhs;
}

static String _condition_semantic_key(String c) {
    c = c.strip_edges();
    while (c.length() >= 2 && c[0] == '(' && c[c.length() - 1] == ')') c = c.substr(1, c.length() - 2).strip_edges();
    int depth = 0; int split = -1; String join;
    for (int i = 0; i + 1 < c.length(); i++) {
        if (c[i] == '(') depth++; else if (c[i] == ')') depth--;
        if (depth == 0 && c[i] == '&' && c[i + 1] == '&') { split = i; join = "&&"; break; }
        if (depth == 0 && c[i] == '|' && c[i + 1] == '|') { split = i; join = "||"; break; }
    }
    if (split < 0) return _condition_term_key(c);
    return _condition_term_key(c.substr(0, split)) + join + _condition_term_key(c.substr(split + 2));
}

static bool _parse_player_object_ref(const String &p_text, String &r_mode, int &r_index) {
    const String s=p_text.strip_edges();
    String prefix;
    if (s.begins_with("GetPlayerObjectID(") && s.ends_with(")")) { r_mode="player_object_id"; prefix="GetPlayerObjectID("; }
    else if (s.begins_with("GetPlayerObject(") && s.ends_with(")")) { r_mode="player_object"; prefix="GetPlayerObject("; }
    else return false;
    const String inner=s.substr(prefix.length(), s.length()-prefix.length()-1).strip_edges();
    if (!inner.is_valid_int()) return false; r_index=inner.to_int(); return r_index>=0;
}

static bool _event_control_ref_to_slot(const String &p_ref, int64_t &r_slot) {
    const String ref = p_ref.strip_edges().to_lower();
    if (!ref.begins_with("event_") || ref.length() <= 6) return false;
    int64_t value = 0;
    for (int i = 6; i < ref.length(); i++) {
        const char32_t c = ref[i]; int d = -1;
        if (c >= '0' && c <= '9') d = int(c - '0');
        else if (c >= 'a' && c <= 'f') d = 10 + int(c - 'a');
        else return false;
        value = value * 16 + d;
    }
    r_slot = value; return true;
}

static bool _variant_semantically_matches_original(const Variant &p_value, const String &p_original, const String &p_property) {
    const String original = p_original.strip_edges();
    if (p_property == "condition_serialized" && p_value.get_type() == Variant::STRING) return _condition_semantic_key(String(p_value)) == _condition_semantic_key(original);
    if (p_property == "event_control_target_ref" && p_value.get_type() == Variant::STRING) { int64_t slot = -1; return _event_control_ref_to_slot(String(p_value), slot) && slot == original.to_int(); }
    if (p_property == "event_control_state_expression" && p_value.get_type() == Variant::STRING) return String(p_value).strip_edges() == original;
    if ((p_property == "assignment_expression" || p_property == "assignment_target" || p_property == "assignment_operator" || p_property == "assignment_declaration_type" || p_property == "case_expression" || p_property == "switch_expression" || p_property == "vehicle_ai_enabled_expression" || p_property == "navigation_ai_enabled_expression" || (p_property.begins_with("ai_route_") && p_property.ends_with("_expression")) || (p_property.begins_with("speak_") && p_property.ends_with("_expression")) || ((p_property.begins_with("special_spawn_") || p_property.begins_with("transporter_") || p_property.begins_with("dropboat_") || p_property.begins_with("special_native_arg")) && p_property.ends_with("_expression"))) && p_value.get_type() == Variant::STRING) return String(p_value).strip_edges() == original;
    if (p_property == "case_fallthrough" && p_value.get_type() == Variant::BOOL) return bool(p_value) == (original.is_empty());
    if (p_property == "object_group_mode" && p_value.get_type() == Variant::STRING) {
        const String mode = String(p_value);
        return (mode == "append" && original == "+=") || (mode == "replace" && original == "=");
    }
    if (p_property == "action_type" && p_value.get_type() == Variant::STRING) {
        const String type = String(p_value);
        return (type == "object_group_add_entity" && original == "+=") || (type == "object_group_set_entity" && original == "=");
    }
    switch (p_value.get_type()) {
        case Variant::STRING: {
            String ov = original;
            if (ov.length() >= 2 && ov[0] == '"' && ov[ov.length() - 1] == '"') ov = ov.substr(1, ov.length() - 2).c_unescape();
            return String(p_value) == ov;
        }
        case Variant::BOOL: {
            const String upper = original.to_upper();
            if (upper != "TRUE" && upper != "FALSE" && upper != "0" && upper != "1") return false; // an expression
            const bool ov = upper == "TRUE" || upper == "1";
            return bool(p_value) == ov;
        }
        case Variant::INT: {
            int64_t ov = 0;
            if (p_property == "team") {
                const String upper = original.to_upper();
                if (upper == "TEAM_NEUTRAL") ov = 0;
                else if (upper == "TEAM_ENEMY") ov = 1;
                else if (upper == "TEAM_FRIEND") ov = 2;
                else if (!original.is_valid_int()) return false;
                else ov = original.to_int();
            } else if (p_property == "difficulty") {
                const String upper = original.to_upper();
                if (upper == "MISSION_DIFFICULTY_EASY") ov = 0;
                else if (upper == "MISSION_DIFFICULTY_NORMAL") ov = 1;
                else if (upper == "MISSION_DIFFICULTY_HARD") ov = 2;
                else if (upper == "MISSION_DIFFICULTY_HARDEST") ov = 3;
                else if (upper == "MISSION_DIFFICULTY_INFERNO") ov = 4;
                else if (!original.is_valid_int()) return false;
                else ov = original.to_int();
            } else {
                if (!original.trim_suffix("f").is_valid_float()) return false; // an expression
                ov = original.to_int();
            }
            return int64_t(p_value) == ov;
        }
        case Variant::FLOAT:
            if (!original.trim_suffix("f").trim_suffix("F").is_valid_float()) return false; // an expression
            return float(double(p_value)) == float(original.to_float()); // a tolerance would lose small edits of large numbers
        default:
            return false;
    }
}

static String _format_variant_for_ac(const Variant &p_value, const String &p_original, const String &p_property) {
    const String original = p_original.strip_edges();
    if (p_property == "assignment_declaration_type" && p_value.get_type() == Variant::STRING) { const String v = String(p_value).strip_edges(); return v.is_empty() ? String() : v + " "; }
    if (p_property == "event_control_target_ref" && p_value.get_type() == Variant::STRING) { int64_t slot = -1; return _event_control_ref_to_slot(String(p_value), slot) ? String::num_int64(slot) : original; }
    if (p_property == "event_control_state_expression" && p_value.get_type() == Variant::STRING) return String(p_value);
    if ((p_property == "condition_serialized" || p_property == "assignment_expression" || p_property == "assignment_target" || p_property == "assignment_operator" || p_property == "case_expression" || p_property == "switch_expression" || p_property == "vehicle_ai_enabled_expression" || p_property == "navigation_ai_enabled_expression" || (p_property.begins_with("ai_route_") && p_property.ends_with("_expression")) || (p_property.begins_with("speak_") && p_property.ends_with("_expression")) || ((p_property.begins_with("special_spawn_") || p_property.begins_with("transporter_") || p_property.begins_with("dropboat_") || p_property.begins_with("special_native_arg")) && p_property.ends_with("_expression"))) && p_value.get_type() == Variant::STRING) return String(p_value);
    if (p_property == "case_fallthrough" && p_value.get_type() == Variant::BOOL) return bool(p_value) ? String() : String("break;");
    if (p_property == "object_group_mode" && p_value.get_type() == Variant::STRING) return String(p_value) == "replace" ? "=" : "+=";
    if (p_property == "action_type" && p_value.get_type() == Variant::STRING) return String(p_value) == "object_group_set_entity" ? "=" : "+=";
    switch (p_value.get_type()) {
        case Variant::STRING: {
            const String value = p_value;
            const String literal = value.strip_edges();
            // Expression properties hold a text argument together with its quotes.
            if (p_property.ends_with("_expression") && literal.length() >= 2 && literal[0] == '"' && literal[literal.length() - 1] == '"') return literal;
            if (p_property == "target_ref" && literal.length() >= 2 && literal[0] == '"' && literal[literal.length() - 1] == '"') return literal;
            if (original.length() >= 2 && original[0] == '"' && original[original.length() - 1] == '"') return "\"" + _escape_ac_string(value) + "\"";
            return value;
        }
        case Variant::BOOL:
            return bool(p_value) ? "true" : "false";
        case Variant::INT: {
            const int64_t value = p_value;
            if (p_property == "team" && original.to_upper().begins_with("TEAM_")) {
                if (value == 0) return "TEAM_NEUTRAL";
                if (value == 1) return "TEAM_ENEMY";
                if (value == 2) return "TEAM_FRIEND";
            }
            if (p_property == "difficulty" && original.to_upper().begins_with("MISSION_DIFFICULTY_")) {
                if (value == 0) return "MISSION_DIFFICULTY_EASY";
                if (value == 1) return "MISSION_DIFFICULTY_NORMAL";
                if (value == 2) return "MISSION_DIFFICULTY_HARD";
                if (value == 3) return "MISSION_DIFFICULTY_HARDEST";
                if (value == 4) return "MISSION_DIFFICULTY_INFERNO";
            }
            return String::num_int64(value);
        }
        case Variant::FLOAT:
            return _format_float_like_source(double(p_value), original);
        default:
            return String();
    }
}

struct SourcePatch {
    int start = 0;
    int end = 0;
    String replacement;
    String property;
};

struct ResourceBindingState {
    String source_call_id;
    int arg_index = -1;
    int source_start = -1;
    int source_end = -1;
    String property;
    String original_path;
    String current_path;
    bool changed = false;
};

static String _resource_key(const String &p_path) {
    return p_path.replace("\\", "/").strip_edges().to_lower();
}

static bool _string_vector_has(const Vector<String> &p_values, const String &p_value) {
    for (const String &value : p_values) {
        if (value == p_value) return true;
    }
    return false;
}

static const ResourceBindingState *_find_resource_binding_state(const Vector<ResourceBindingState> &p_states, const String &p_call_id, int p_arg_index) {
    for (const ResourceBindingState &state : p_states) {
        if (state.source_call_id == p_call_id && state.arg_index == p_arg_index) return &state;
    }
    return nullptr;
}

static void _sort_patches_desc(Vector<SourcePatch> &r_patches) {
    for (int i = 0; i < r_patches.size(); i++) {
        for (int j = i + 1; j < r_patches.size(); j++) {
            if (r_patches[j].start > r_patches[i].start) {
                SourcePatch t = r_patches[i];
                r_patches.write[i] = r_patches[j];
                r_patches.write[j] = t;
            }
        }
    }
}

static bool _validate_ac_lexical_structure(const String &p_text, String &r_error) {
    Vector<char32_t> stack;
    const int n = p_text.length();
    int i = 0;
    while (i < n) {
        const char32_t c = p_text[i];
        if (c == '"' || c == '\'') {
            const char32_t quote = c;
            i++;
            bool closed = false;
            while (i < n) {
                if (p_text[i] == '\\') {
                    i += 2;
                    continue;
                }
                if (p_text[i] == quote) {
                    closed = true;
                    i++;
                    break;
                }
                i++;
            }
            if (!closed) {
                r_error = "Unterminated AngelScript string/character literal.";
                return false;
            }
            continue;
        }
        if (i + 1 < n && c == '/' && p_text[i + 1] == '/') {
            const int nl = p_text.find("\n", i + 2);
            i = nl < 0 ? n : nl + 1;
            continue;
        }
        if (i + 1 < n && c == '/' && p_text[i + 1] == '*') {
            const int end = p_text.find("*/", i + 2);
            if (end < 0) {
                r_error = "Unterminated AngelScript block comment.";
                return false;
            }
            i = end + 2;
            continue;
        }
        if (c == '(' || c == '[' || c == '{') {
            stack.push_back(c);
        } else if (c == ')' || c == ']' || c == '}') {
            if (stack.is_empty()) {
                r_error = "Unexpected closing delimiter in MISSION.AC.";
                return false;
            }
            const char32_t open = stack[stack.size() - 1];
            const bool matches = (open == '(' && c == ')') || (open == '[' && c == ']') || (open == '{' && c == '}');
            if (!matches) {
                r_error = "Mismatched delimiter nesting in MISSION.AC.";
                return false;
            }
            stack.remove_at(stack.size() - 1);
        }
        i++;
    }
    if (!stack.is_empty()) {
        r_error = "Unterminated delimiter in MISSION.AC.";
        return false;
    }
    return true;
}

} // namespace

bool EDF6MissionACImporter::_is_ident_start(char32_t p_c) {
    return (p_c >= 'a' && p_c <= 'z') || (p_c >= 'A' && p_c <= 'Z') || p_c == '_';
}

bool EDF6MissionACImporter::_is_ident_char(char32_t p_c) {
    return _is_ident_start(p_c) || (p_c >= '0' && p_c <= '9');
}

bool EDF6MissionACImporter::_is_ws(char32_t p_c) {
    return p_c == ' ' || p_c == '\t' || p_c == '\r' || p_c == '\n' || p_c == '\v' || p_c == '\f';
}

int EDF6MissionACImporter::_skip_ws(const String &p_text, int p_i, int p_end) {
    while (p_i < p_end && _is_ws(p_text[p_i])) {
        p_i++;
    }
    return p_i;
}

int EDF6MissionACImporter::_skip_string_or_comment(const String &p_text, int p_i, int p_end) {
    if (p_i >= p_end) {
        return p_i;
    }
    const char32_t c = p_text[p_i];
    if (c == '"' || c == '\'') {
        const char32_t quote = c;
        p_i++;
        while (p_i < p_end) {
            if (p_text[p_i] == '\\') {
                p_i += 2;
                continue;
            }
            if (p_text[p_i] == quote) {
                return p_i + 1;
            }
            p_i++;
        }
        return p_end;
    }
    if (p_i + 1 < p_end && p_text[p_i] == '/' && p_text[p_i + 1] == '/') {
        int j = p_text.find("\n", p_i + 2);
        if (j < 0 || j >= p_end) {
            return p_end;
        }
        return j + 1;
    }
    if (p_i + 1 < p_end && p_text[p_i] == '/' && p_text[p_i + 1] == '*') {
        int j = p_text.find("*/", p_i + 2);
        if (j < 0 || j + 2 > p_end) {
            return p_end;
        }
        return j + 2;
    }
    return p_i;
}

int EDF6MissionACImporter::_match_balanced(const String &p_text, int p_open, char32_t p_open_ch, char32_t p_close_ch, int p_end, bool &r_ok) {
    r_ok = false;
    if (p_open < 0 || p_open >= p_end || p_text[p_open] != p_open_ch) {
        return -1;
    }
    int depth = 1;
    int i = p_open + 1;
    while (i < p_end) {
        const int next = _skip_string_or_comment(p_text, i, p_end);
        if (next != i) {
            i = next;
            continue;
        }
        const char32_t c = p_text[i];
        if (c == p_open_ch) {
            depth++;
        } else if (c == p_close_ch) {
            depth--;
            if (depth == 0) {
                r_ok = true;
                return i;
            }
        }
        i++;
    }
    return -1;
}

EDF6MissionACImporter::Span EDF6MissionACImporter::_arg_expression_span(const String &p_text, int p_start, int p_end) {
    int i = p_start;
    int expr_start = -1;
    int last_code_end = -1;
    while (i < p_end) {
        if (_is_ws(p_text[i])) {
            i++;
            continue;
        }
        if (i + 1 < p_end && p_text[i] == '/' && p_text[i + 1] == '/') {
            int j = p_text.find("\n", i + 2);
            i = (j < 0 || j >= p_end) ? p_end : j + 1;
            continue;
        }
        if (i + 1 < p_end && p_text[i] == '/' && p_text[i + 1] == '*') {
            int j = p_text.find("*/", i + 2);
            i = (j < 0 || j + 2 > p_end) ? p_end : j + 2;
            continue;
        }
        if (expr_start < 0) {
            expr_start = i;
        }
        if (p_text[i] == '"' || p_text[i] == '\'') {
            const int j = _skip_string_or_comment(p_text, i, p_end);
            last_code_end = j;
            i = j;
            continue;
        }
        last_code_end = i + 1;
        i++;
    }
    if (expr_start < 0 || last_code_end < 0) {
        return { p_end, p_end };
    }
    return { expr_start, last_code_end };
}

Vector<EDF6MissionACImporter::Arg> EDF6MissionACImporter::_split_args(const String &p_text, int p_start, int p_end) {
    Vector<Arg> args;
    int seg = p_start;
    int i = p_start;
    int par = 0;
    int br = 0;
    int sq = 0;
    while (i < p_end) {
        const int next = _skip_string_or_comment(p_text, i, p_end);
        if (next != i) {
            i = next;
            continue;
        }
        const char32_t c = p_text[i];
        if (c == '(') par++;
        else if (c == ')') par--;
        else if (c == '{') br++;
        else if (c == '}') br--;
        else if (c == '[') sq++;
        else if (c == ']') sq--;
        else if (c == ',' && par == 0 && br == 0 && sq == 0) {
            const Span sp = _arg_expression_span(p_text, seg, i);
            Arg a;
            a.span = sp;
            a.text = p_text.substr(sp.start, sp.end - sp.start);
            args.push_back(a);
            seg = i + 1;
        }
        i++;
    }
    const Span sp = _arg_expression_span(p_text, seg, p_end);
    if (sp.start < sp.end) {
        Arg a;
        a.span = sp;
        a.text = p_text.substr(sp.start, sp.end - sp.start);
        args.push_back(a);
    }
    return args;
}

int EDF6MissionACImporter::_statement_start(const String &p_text, int p_pos, int p_floor) {
    int i = p_pos - 1;
    while (i >= p_floor) {
        const char32_t c = p_text[i];
        if (c == ';' || c == '{' || c == '}') {
            return i + 1;
        }
        i--;
    }
    return p_floor;
}

int EDF6MissionACImporter::_statement_end(const String &p_text, int p_pos, int p_ceiling) {
    int i = p_pos;
    int par = 0;
    int br = 0;
    int sq = 0;
    while (i < p_ceiling) {
        const int next = _skip_string_or_comment(p_text, i, p_ceiling);
        if (next != i) {
            i = next;
            continue;
        }
        const char32_t c = p_text[i];
        if (c == '(') par++;
        else if (c == ')') par--;
        else if (c == '{') br++;
        else if (c == '}') {
            if (br == 0 && par == 0 && sq == 0) return i;
            br--;
        } else if (c == '[') sq++;
        else if (c == ']') sq--;
        else if (c == ';' && par == 0 && br == 0 && sq == 0) return i + 1;
        i++;
    }
    return p_ceiling;
}

void EDF6MissionACImporter::_classify(const String &p_function, const String &p_receiver, String &r_classification, String &r_semantic_type, Vector<String> &r_arg_names) {
    if (p_function == "SetBoolState") { r_classification = "action"; r_semantic_type = "event_control"; return; }
    if (p_function == "internal_SyncStateEnable") { r_classification = "event_control_sync"; r_semantic_type = "event_control_sync"; return; }
    if (p_function == "AddGroupObjectBegin" || p_function == "AddGroupObjectEnd" || p_function == "AddGroupObjectEnd_old") {
        r_classification = "object_group_structure";
        r_semantic_type = p_function == "AddGroupObjectBegin" ? "object_group_begin" : "object_group_end";
        return;
    }
    for (const EntitySpec &s : ENTITY_SPECS) {
        if (p_function == s.fn) {
            r_classification = "entity";
            r_semantic_type = s.type;
            for (int i = 0; i < s.argc; i++) {
                r_arg_names.push_back(String::utf8(s.args[i]));
            }
            return;
        }
    }
    if (p_receiver == "e") {
        for (const FactorSpec &s : FACTOR_SPECS) {
            if (p_function == s.fn) {
                r_classification = "factor";
                r_semantic_type = s.type;
                return;
            }
        }
    }
    if (p_function == "internal_CreateEvent") {
        r_classification = "event_registration";
        r_semantic_type = "event";
        const char *names[] = { "handler", "display_name", "delay", "event_type", "check_mode", "factor_count" };
        for (const char *name : names) r_arg_names.push_back(String::utf8(name));
        return;
    }
    for (const ActionSpec &s : ACTION_SPECS) {
        if (p_function == s.fn) {
            r_classification = "action";
            r_semantic_type = s.type;
            return;
        }
    }
    if (!p_receiver.is_empty() && p_function == "Action") {
        r_classification = "action";
        r_semantic_type = "object_action";
        return;
    }
    r_classification = "raw";
    r_semantic_type = String();
}

Vector<EDF6MissionACImporter::FunctionBlock> EDF6MissionACImporter::_find_functions(const String &p_text) {
    Vector<FunctionBlock> out;
    static const char *return_types[] = { "void", "int", "float", "bool", "string", "Object", "ObjectGroup", "UI" };
    const int n = p_text.length();
    int i = 0;
    int brace_depth = 0;
    while (i < n) {
        const int next = _skip_string_or_comment(p_text, i, n);
        if (next != i) {
            i = next;
            continue;
        }
        if (p_text[i] == '{') { brace_depth++; i++; continue; }
        if (p_text[i] == '}') { brace_depth = MAX(0, brace_depth - 1); i++; continue; }
        // R15H5: inline class methods contain shipping special-spawn helpers (for example RM003::FlyingGeneratorControl.Update).
        // Function declarations still require an explicit supported return type, so scanning inside class scope does not turn ordinary calls into functions.
        if (!_is_ident_start(p_text[i])) { i++; continue; }
        const int type_start = i;
        int type_end = i + 1;
        while (type_end < n && _is_ident_char(p_text[type_end])) type_end++;
        const String type = p_text.substr(type_start, type_end - type_start);
        bool type_ok = false;
        for (const char *rt : return_types) if (type == rt) { type_ok = true; break; }
        if (!type_ok) { i = type_end; continue; }
        int p = _skip_ws(p_text, type_end, n);
        if (p >= n || !_is_ident_start(p_text[p])) { i = type_end; continue; }
        const int name_start = p;
        p++;
        while (p < n && _is_ident_char(p_text[p])) p++;
        const String name = p_text.substr(name_start, p - name_start);
        p = _skip_ws(p_text, p, n);
        if (p >= n || p_text[p] != '(') { i = type_end; continue; }
        bool ok = false;
        const int pend = _match_balanced(p_text, p, '(', ')', n, ok);
        if (!ok) { i = p + 1; continue; }
        const int b = _skip_ws(p_text, pend + 1, n);
        if (b >= n || p_text[b] != '{') { i = pend + 1; continue; }
        const int bend = _match_balanced(p_text, b, '{', '}', n, ok);
        if (!ok) { i = b + 1; continue; }
        FunctionBlock fb;
        fb.name = name;
        fb.signature_span = { type_start, b };
        fb.body_span = { b + 1, bend };
        out.push_back(fb);
        i = bend + 1;
    }
    return out;
}

String EDF6MissionACImporter::_assignment_target(const String &p_text, int p_statement_start, int p_call_start, Span &r_span) {
    r_span = Span();
    int eq = -1;
    for (int i = p_call_start - 1; i >= p_statement_start; i--) {
        if (p_text[i] == '=') {
            const char32_t prev = i > p_statement_start ? p_text[i - 1] : 0;
            const char32_t next = i + 1 < p_call_start ? p_text[i + 1] : 0;
            if (prev != '=' && prev != '!' && prev != '<' && prev != '>' && next != '=') { eq = i; break; }
        }
    }
    if (eq < 0) return String();
    int j = eq - 1;
    while (j >= p_statement_start && _is_ws(p_text[j])) j--;
    if (j >= p_statement_start && p_text[j] == '+') { j--; while (j >= p_statement_start && _is_ws(p_text[j])) j--; }
    const int target_end = j + 1;
    while (j >= p_statement_start && _is_ident_char(p_text[j])) j--;
    const int target_start = j + 1;
    if (target_start >= target_end || !_is_ident_start(p_text[target_start])) return String();
    r_span = { target_start, target_end };
    return p_text.substr(target_start, target_end - target_start);
}

String EDF6MissionACImporter::_assignment_operator(const String &p_text, int p_statement_start, int p_call_start, Span &r_span) {
    r_span = Span();
    int eq = -1;
    for (int i = p_call_start - 1; i >= p_statement_start; i--) {
        if (p_text[i] == '=') {
            const char32_t prev = i > p_statement_start ? p_text[i - 1] : 0;
            const char32_t next = i + 1 < p_call_start ? p_text[i + 1] : 0;
            if (prev != '=' && prev != '!' && prev != '<' && prev != '>' && next != '=') { eq = i; break; }
        }
    }
    if (eq < 0) return String();
    int j = eq - 1;
    while (j >= p_statement_start && _is_ws(p_text[j])) j--;
    if (j >= p_statement_start && p_text[j] == '+') { r_span = { j, eq + 1 }; return "+="; }
    r_span = { eq, eq + 1 };
    return "=";
}

Vector<EDF6MissionACImporter::Call> EDF6MissionACImporter::_find_calls(const String &p_text, const Vector<FunctionBlock> &p_functions) {
    Vector<Call> out;
    int late_serial = 0;
    int serial = 0;
    for (const FunctionBlock &fb : p_functions) {
        int i = fb.body_span.start;
        while (i < fb.body_span.end) {
            const int next = _skip_string_or_comment(p_text, i, fb.body_span.end);
            if (next != i) { i = next; continue; }
            if (!_is_ident_start(p_text[i])) { i++; continue; }
            const int ident_start = i;
            int j = i + 1;
            while (j < fb.body_span.end && _is_ident_char(p_text[j])) j++;
            int prev = ident_start - 1;
            while (prev >= fb.body_span.start && _is_ws(p_text[prev])) prev--;
            if (prev >= fb.body_span.start && (p_text[prev] == '.' || p_text[prev] == ':')) { i = j; continue; }
            const String first = p_text.substr(ident_start, j - ident_start);
            int k = _skip_ws(p_text, j, fb.body_span.end);
            String receiver;
            String fn = first;
            int fn_start = ident_start;
            int fn_end = j;
            int receiver_end = j;
            // R15H42: shipping uses ObjectGroup[index].Method(...) receivers. Preserve one
            // balanced index suffix as part of the receiver; semantic validation later
            // restricts it to a known ObjectGroup plus a safe scalar index expression.
            if (k < fb.body_span.end && p_text[k] == '[') {
                bool receiver_index_ok = false;
                const int rb = _match_balanced(p_text, k, '[', ']', fb.body_span.end, receiver_index_ok);
                if (receiver_index_ok) { receiver_end = rb + 1; k = _skip_ws(p_text, rb + 1, fb.body_span.end); }
            }
            if (k < fb.body_span.end && p_text[k] == '.') {
                k = _skip_ws(p_text, k + 1, fb.body_span.end);
                if (k < fb.body_span.end && _is_ident_start(p_text[k])) {
                    const int f0 = k;
                    k++;
                    while (k < fb.body_span.end && _is_ident_char(p_text[k])) k++;
                    receiver = p_text.substr(ident_start, receiver_end - ident_start);
                    fn = p_text.substr(f0, k - f0);
                    fn_start = f0;
                    fn_end = k;
                    k = _skip_ws(p_text, k, fb.body_span.end);
                }
            }
            if (k >= fb.body_span.end || p_text[k] != '(' || fn == "if" || fn == "for" || fn == "while" || fn == "switch" || fn == "return" || fn == "sizeof" || fn == "cast") {
                i = j;
                continue;
            }
            bool ok = false;
            const int p1 = _match_balanced(p_text, k, '(', ')', fb.body_span.end, ok);
            if (!ok) { i = j; continue; }
            const int stmt0 = _statement_start(p_text, ident_start, fb.body_span.start);
            const int stmt1 = _statement_end(p_text, p1 + 1, fb.body_span.end);
            Call c;
            c.id = "call_" + String::num_int64(serial).pad_zeros(5);
            c.function = fn;
            c.function_span = { fn_start, fn_end };
            c.receiver = receiver;
            if (!receiver.is_empty()) c.receiver_span = { ident_start, receiver_end };
            c.assignment_target = _assignment_target(p_text, stmt0, ident_start, c.assignment_target_span);
            c.assignment_operator = _assignment_operator(p_text, stmt0, ident_start, c.assignment_operator_span);
            if (!c.assignment_target.is_empty() && c.assignment_operator == "=") {
                int decl_start = _skip_ws(p_text, stmt0, c.assignment_target_span.start);
                int decl_end = c.assignment_target_span.start;
                while (decl_end > decl_start && _is_ws(p_text[decl_end - 1])) decl_end--;
                const String decl = p_text.substr(decl_start, decl_end - decl_start).strip_edges();
                if (decl == "int" || decl == "uint" || decl == "float" || decl == "double" || decl == "bool" || decl == "string" || decl == "Object" || decl == "ObjectGroup") {
                    c.assignment_declaration_type = decl;
                    c.assignment_declaration_span = { decl_start, decl_end };
                }
            }
            c.span = { ident_start, p1 + 1 };
            c.statement_span = { stmt0, stmt1 };
            c.args = _split_args(p_text, k + 1, p1);
            c.body = fb.name;
            _classify(fn, receiver, c.classification, c.semantic_type, c.arg_names);
            if (c.semantic_type == "scene_effect_weather" && c.args.size() != EDF6MissionWeatherPolicy::arity(fn)) {
                c.classification = "raw";
                c.semantic_type = String();
            }
            if (fn == "SetWeaponCondition" && c.args.size() == 1 && c.args[0].text.strip_edges() == "WEAPON_CONDITION_FORCE_ENABLE") {
                c.classification = "action";
                c.semantic_type = "set_weapon_force_enable";
            }
            if (fn == "internal_Exit" && (c.args.size() != 1 || c.args[0].text.strip_edges() != "MISSION_RESULT_CLEAR")) { c.classification="raw"; c.semantic_type=String(); }
            if (fn == "MissionPack2Startup" && c.args.size() != 1) { c.classification="raw"; c.semantic_type=String(); }
            if (fn == "Alert_Reinforce" && c.args.size() != 0) { c.classification="raw"; c.semantic_type=String(); }
            int dlc_helper_arity=-1;
            if(fn=="CreateNanoEgg")dlc_helper_arity=4; else if(fn=="TimeshipIncoming")dlc_helper_arity=5; else if(fn=="AnkerIncoming")dlc_helper_arity=6; else if(fn=="StopAllGenerator"||fn=="DeleteArm")dlc_helper_arity=1; else if(fn=="AdjustArmDurability")dlc_helper_arity=2;
            if(dlc_helper_arity>=0 && c.args.size()!=dlc_helper_arity){c.classification="raw";c.semantic_type=String();}
            out.push_back(c);
            serial++;

            // R15H4: shipping frequently chains semantic receiver methods after a
            // Create*/SetAiRoute call. The original scanner intentionally skipped
            // identifiers preceded by '.', which made those supported methods vanish
            // from Imported visual semantics. Reconstruct every recognized chained
            // call and retain the parent call identity for unassigned Create*() chains.
            // Only "Call(...).Method(...)" is a chain. The event frame "if (IsBoolState(...)) { ... }" is one statement for
            // the scanner, and every method call inside it was taken for a method of IsBoolState, a second time.
            // Those keep their number, so that call ids stored in older scenes do not move.
            int chain = p1 + 1;
            int chain_end = p1 + 1;
            while (chain < stmt1) {
                const int chain_next = _skip_string_or_comment(p_text, chain, stmt1);
                if (chain_next != chain) { chain = chain_next; continue; }
                if (p_text[chain] != '.') { chain++; continue; }
                bool linked = true;
                for (int z = chain_end; z < chain && linked;) {
                    const int comment_end = _skip_string_or_comment(p_text, z, stmt1);
                    if (comment_end != z) { linked = p_text[z] == '/'; z = comment_end; continue; }
                    linked = _is_ws(p_text[z]);
                    z++;
                }
                int q = _skip_ws(p_text, chain + 1, stmt1);
                if (q >= stmt1 || !_is_ident_start(p_text[q])) { chain++; continue; }
                const int fn0 = q; q++; while (q < stmt1 && _is_ident_char(p_text[q])) q++;
                const String chained_fn = p_text.substr(fn0, q - fn0);
                q = _skip_ws(p_text, q, stmt1);
                if (q >= stmt1 || p_text[q] != '(') { chain++; continue; }
                bool chain_ok = false;
                const int q1 = _match_balanced(p_text, q, '(', ')', stmt1, chain_ok);
                if (!chain_ok) { chain++; continue; }
                Call chained;
                // Calls recognised after the first release of this importer have their own numbers, so that the
                // call ids stored in older mission scenes keep pointing at the same calls.
                const bool late = chained_fn == "Spawn" || chained_fn == "SetPosition" || chained_fn == "Human_SetControlMaskFlags" || chained_fn == "Human_EnableExplosionDown" || chained_fn == "Resurrection";
                chained.id = late ? "late_call_" + String::num_int64(late_serial).pad_zeros(5) : "call_" + String::num_int64(serial).pad_zeros(5);
                chained.function = chained_fn;
                chained.receiver = !c.assignment_target.is_empty() ? c.assignment_target : c.receiver;
                chained.receiver_span = !c.assignment_target.is_empty() ? c.assignment_target_span : c.receiver_span;
                chained.chain_parent_call_id = c.id;
                chained.span = { fn0, q1 + 1 };
                chained.statement_span = { stmt0, stmt1 };
                chained.args = _split_args(p_text, q + 1, q1);
                chained.body = fb.name;
                _classify(chained_fn, chained.receiver, chained.classification, chained.semantic_type, chained.arg_names);
                if (linked) chain_end = q1 + 1;
                if (chained.classification != "raw") { if (linked) out.push_back(chained); if (late) late_serial++; else serial++; }
                chain = q1 + 1;
            }
            i = j;
        }
    }
    return out;
}

String EDF6MissionACImporter::_unquote(const String &p_text) {
    const String s = p_text.strip_edges();
    if (s.length() >= 2 && s[0] == '"' && s[s.length() - 1] == '"') {
        return s.substr(1, s.length() - 2).c_unescape();
    }
    return String();
}

Vector<EDF6MissionACImporter::EventRegistration> EDF6MissionACImporter::_find_events(const String &p_text, const Vector<Call> &p_calls) {
    Vector<EventRegistration> out;
    Vector<int> event_indices;
    for (int i = 0; i < p_calls.size(); i++) {
        if (p_calls[i].function == "internal_CreateEvent" && p_calls[i].args.size() >= 6) event_indices.push_back(i);
    }
    for (int idx = 0; idx < event_indices.size(); idx++) {
        const Call &c = p_calls[event_indices[idx]];
        int ceiling = p_text.length();
        for (int j = idx + 1; j < event_indices.size(); j++) {
            const Call &n = p_calls[event_indices[j]];
            if (n.body == c.body) { ceiling = n.span.start; break; }
        }
        EventRegistration e;
        e.id = "event_" + String::num_int64(idx).pad_zeros(4);
        e.event_call_id = c.id;
        e.handler = _unquote(c.args[0].text);
        e.display_name = _unquote(c.args[1].text);
        e.event_type = c.args[3].text.strip_edges();
        e.check_mode = c.args[4].text.strip_edges();
        e.factor_count_literal = c.args[5].text.strip_edges();
        e.span = c.statement_span;
        for (const Call &factor : p_calls) {
            if (factor.body == c.body && factor.receiver == "e" && factor.classification == "factor" && factor.span.start >= c.statement_span.end && factor.span.start < ceiling) {
                e.factor_call_ids.push_back(factor.id);
                e.span.end = MAX(e.span.end, factor.statement_span.end);
            }
        }
        out.push_back(e);
    }
    return out;
}

EDF6MissionACImporter::ImportResult EDF6MissionACImporter::parse_text(const String &p_text) {
    ImportResult result;
    String lexical_error;
    if (!_validate_ac_lexical_structure(p_text, lexical_error)) {
        result.valid = false;
        result.error = lexical_error;
        return result;
    }
    result.valid = true;
    result.source_text = p_text;
    result.functions = _find_functions(p_text);
    result.calls = _find_calls(p_text, result.functions);
    result.events = _find_events(p_text, result.calls);
    for (const Call &c : result.calls) {
        if (c.classification == "raw") result.raw_call_count++;
        else result.recognized_call_count++;
    }
    if (result.functions.is_empty()) {
        result.valid = false;
        result.error = "No ordinary EDF6 AngelScript function definitions were found.";
    }
    return result;
}

EDF6MissionACImporter::ImportResult EDF6MissionACImporter::parse_file(const String &p_path) {
    ImportResult result;
    result.source_path = p_path;
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::READ);
    if (f.is_null()) {
        result.error = "Cannot open MISSION.AC: " + p_path;
        return result;
    }
    String text = f->get_as_text();
    // Normalize only the UTF-8 BOM marker for source-span accounting. CRLF/LF and all source text remain untouched.
    if (!text.is_empty() && text[0] == 0xFEFF) text = text.substr(1);
    result = parse_text(text);
    result.source_path = p_path;
    result.source_sha256 = FileAccess::get_sha256(p_path).to_lower();
    return result;
}

String EDF6MissionACImporter::_slug(const String &p_text) {
    String out;
    for (int i = 0; i < p_text.length(); i++) {
        const char32_t c = p_text[i];
        if (_is_ident_char(c)) out += String::chr(c).to_lower();
        else if (!out.ends_with("_")) out += "_";
    }
    out = out.trim_prefix("_").trim_suffix("_");
    return out.is_empty() ? "item" : out;
}

String EDF6MissionACImporter::_map_family_from_path(const String &p_path) {
    String leaf = p_path.get_file().get_basename();
    if (leaf.to_lower().ends_with(".mac")) leaf = leaf.get_basename();
    return leaf;
}

bool EDF6MissionACImporter::_parse_bool(const String &p_text, bool p_default) {
    const String s = p_text.strip_edges().to_lower();
    if (s == "true") return true;
    if (s == "false") return false;
    return p_default;
}

int EDF6MissionACImporter::_parse_int(const String &p_text, int p_default) {
    const String s = p_text.strip_edges();
    if (s.is_valid_int()) return s.to_int();
    return p_default;
}

float EDF6MissionACImporter::_parse_float(const String &p_text, float p_default) {
    String s = p_text.strip_edges();
    if (s.ends_with("f") || s.ends_with("F")) s = s.left(s.length() - 1);
    if (s.is_valid_float()) return s.to_float();
    return p_default;
}

int EDF6MissionACImporter::_parse_team(const String &p_text, int p_default) {
    const String s = p_text.strip_edges().to_upper();
    if (s == "TEAM_NEUTRAL" || s == "TEAM_ID_NEUTRAL") return 0;
    if (s == "TEAM_ENEMY" || s == "TEAM_ID_ENEMY") return 1;
    if (s == "TEAM_FRIEND" || s == "TEAM_ID_FRIEND") return 2;
    return _parse_int(p_text, p_default);
}

int EDF6MissionACImporter::_parse_difficulty(const String &p_text, int p_default) {
    const String s = p_text.strip_edges().to_upper();
    if (s == "MISSION_DIFFICULTY_EASY") return 0;
    if (s == "MISSION_DIFFICULTY_NORMAL") return 1;
    if (s == "MISSION_DIFFICULTY_HARD") return 2;
    if (s == "MISSION_DIFFICULTY_HARDEST") return 3;
    if (s == "MISSION_DIFFICULTY_INFERNO") return 4;
    return _parse_int(p_text, p_default);
}

Dictionary EDF6MissionACImporter::make_call_binding(const Call &p_call, const Vector<String> &p_property_names, const Vector<int> &p_arg_indices) {
    Dictionary binding;
    binding["format"] = "edf6-mission-source-binding-v1";
    binding["source_call_id"] = p_call.id;
    binding["source_body"] = p_call.body;
    Dictionary props;
    for (int i = 0; i < p_property_names.size() && i < p_arg_indices.size(); i++) {
        _set_binding_property(props, p_property_names[i], p_call, p_arg_indices[i]);
    }
    binding["property_bindings"] = props;
    return binding;
}

String EDF6MissionACImporter::binding_json(const Dictionary &p_binding) {
    return JSON::stringify(p_binding, String(), false, true);
}

// What the importer itself puts into a bound property. Many native arguments (expressions, native
// identifiers, constants) have no exact value in the typed property, so comparing a property with the
// source text reports edits nobody made. A property is edited only when it differs from a fresh import.
static String _import_baseline_key(const Node *p_node, const String &p_property, int p_start, int p_end) {
    return String(p_node->get_class()) + "|" + p_property + "|" + itos(p_start) + "|" + itos(p_end);
}

static void _import_baseline_build(const EDF6MissionACImporter::ImportResult &p_model, HashMap<String, Array> &r_values) {
    Node3D *root = memnew(Node3D);
    const EDF6MissionACImporter::SceneImportResult fresh = EDF6MissionACImporter::import_into_scene(p_model, root);
    if (fresh.ok && fresh.project) {
        Vector<Node *> nodes;
        _collect_source_bound_nodes(fresh.project, nodes);
        for (Node *node : nodes) {
            const Variant parsed = JSON::parse_string(_source_binding_for_node(node));
            if (parsed.get_type() != Variant::DICTIONARY) continue;
            const Variant pv = Dictionary(parsed).get("property_bindings", Variant());
            if (pv.get_type() != Variant::DICTIONARY) continue;
            const Dictionary props = pv;
            const Array keys = props.keys();
            for (int i = 0; i < keys.size(); i++) {
                const Variant bv = props.get(keys[i], Variant());
                if (bv.get_type() != Variant::DICTIONARY) continue;
                const Dictionary b = bv;
                bool valid = false;
                const Variant value = node->get(StringName(String(keys[i])), &valid);
                if (!valid) continue;
                r_values[_import_baseline_key(node, keys[i], int(b.get("source_start", -1)), int(b.get("source_end", -1)))].push_back(value);
            }
        }
    }
    memdelete(root);
}

static String _entity_location_property(const Dictionary &p_props, String &r_literal) {
    static const char *names[] = { "rmpa_name", "special_spawn_location_expression", "story_point_expression" };
    for (const char *name : names) {
        if (!p_props.has(name)) continue;
        const Variant b = p_props[name];
        const String text = b.get_type() == Variant::DICTIONARY ? String(Dictionary(b).get("original_text", "")).strip_edges() : String();
        if (text.length() < 2 || text[0] != '"' || text[text.length() - 1] != '"' || text.substr(1, text.length() - 2).contains("\"")) return String();
        r_literal = text.substr(1, text.length() - 2);
        return name;
    }
    return String();
}

struct _SceneRow {
    Node *node = nullptr;
    String key;
    String parent;
    bool entity = false;
};

static void _scene_rows(Node *p_node, const String &p_parent, Vector<_SceneRow> &r_rows, HashMap<String, int> &r_unbound) {
    String parent = p_parent;
    const bool entity = Object::cast_to<EDF6MissionEntity3D>(p_node) != nullptr;
    const bool step = Object::cast_to<EDF6MissionAction>(p_node) || Object::cast_to<EDF6MissionFactor>(p_node) || Object::cast_to<EDF6MissionEvent>(p_node);
    if (entity || step || Object::cast_to<EDF6MissionEventRegistration>(p_node)) {
        const String binding = _source_binding_for_node(p_node);
        if (binding.is_empty()) {
            r_unbound[String(p_node->get_class()) + (entity ? "|" + Object::cast_to<EDF6MissionEntity3D>(p_node)->get_entity_type() : String())]++;
        } else {
            _SceneRow row;
            row.node = p_node;
            row.key = String(p_node->get_class()) + "|" + binding;
            row.parent = entity ? String() : p_parent;
            row.entity = entity;
            r_rows.push_back(row);
            parent = row.key;
        }
    }
    for (int i = 0; i < p_node->get_child_count(); i++) _scene_rows(p_node->get_child(i), parent, r_rows, r_unbound);
}

static Dictionary _binding_dictionary(Node *p_node) {
    const Variant parsed = JSON::parse_string(_source_binding_for_node(p_node));
    return parsed.get_type() == Variant::DICTIONARY ? Dictionary(parsed) : Dictionary();
}

static Dictionary _binding_properties(const Dictionary &p_binding) {
    const Variant v = p_binding.get("property_bindings", Variant());
    return v.get_type() == Variant::DICTIONARY ? Dictionary(v) : Dictionary();
}

EDF6MissionACImporter::SceneChanges EDF6MissionACImporter::scene_changes(EDF6MissionProject3D *p_project, const ImportResult &p_source) {
    SceneChanges out;
    Node3D *root = memnew(Node3D);
    const SceneImportResult fresh = import_into_scene(p_source, root);
    if (!fresh.ok || !fresh.project) { memdelete(root); out.error = "The source mission could not be imported again: " + fresh.error; return out; }
    Vector<_SceneRow> base, now;
    HashMap<String, int> base_unbound, now_unbound;
    _scene_rows(fresh.project, String(), base, base_unbound);
    _scene_rows(p_project, String(), now, now_unbound);
    HashMap<String, int> base_count, now_count;
    for (const _SceneRow &row : base) base_count[row.key]++;
    out.known = true;
    for (const _SceneRow &row : now) if (!base_count.has(row.key)) { out.known = false; break; }
    if (!out.known) { memdelete(root); return out; }
    for (const KeyValue<String, int> &kv : now_unbound) {
        const int *had = base_unbound.getptr(kv.key);
        if (kv.value > (had ? *had : 0)) {
            out.error = "This imported mission has a new " + kv.key.get_slicec('|', 0).trim_prefix("EDF6Mission") + " that is not in its MISSION.AC. Copy an existing one (Ctrl+D) and change the copy, or write it in Expert Source.";
            memdelete(root);
            return out;
        }
    }

    // Names that a new spawn point must not take.
    HashSet<String> names;
    const EDF6MissionRMPAImporter::ParseResult rmpa = EDF6MissionRMPAImporter::parse_file(p_project->get_source_rmpa_path());
    for (const EDF6MissionRMPAImporter::Spawn &s : rmpa.spawns) names.insert(s.name);
    for (const EDF6MissionRMPAImporter::Shape &s : rmpa.shapes) names.insert(s.name);
    for (const EDF6MissionRMPAImporter::Route &s : rmpa.routes) names.insert(s.name);
    for (const EDF6MissionRMPAImporter::Waypoint &s : rmpa.waypoints) names.insert(s.name);

    Vector<_SceneRow> kept;
    HashMap<String, String> original_parent;
    HashMap<String, Node *> original_node;
    for (const _SceneRow &row : now) {
        const int count = ++now_count[row.key];
        if (count <= base_count[row.key]) {
            if (!row.entity) kept.push_back(row);
            original_parent[row.key] = row.parent;
            original_node[row.key] = row.node;
            continue;
        }
        const Dictionary binding = _binding_dictionary(row.node);
        EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(row.node);
        if ((!entity && !Object::cast_to<EDF6MissionAction>(row.node)) || !binding.has("source_call_id")) {
            out.error = "'" + String(row.node->get_name()) + "' is a copy of something an imported mission cannot have twice (an event, a condition or a branch). Delete the copy or use Expert Source.";
            break;
        }
        if (original_parent[row.key] != row.parent) {
            out.error = "The copy '" + String(row.node->get_name()) + "' is in another event than its original. In an imported mission a copy runs right after its original; move it back or use Expert Source.";
            break;
        }
        String point;
        bool is_new = false;
        if (entity) {
            String source_name;
            const String prop = _entity_location_property(_binding_properties(binding), source_name);
            const bool on_point = String(entity->get_rmpa_source_binding_json()).contains("\"spawn\"") || String(entity->get_meta(SNAME("rmpa_shared_kind"), String())) == "spawn";
            if (!prop.is_empty() && on_point) {
                String current = String(entity->get(StringName(prop))).strip_edges();
                if (prop != "rmpa_name") current = current.trim_prefix("\"").trim_suffix("\"");
                point = current;
                if (current == source_name || current.is_empty()) {
                    for (int k = 2; point == current || names.has(point); k++) point = source_name + "_copy" + itos(k);
                }
                is_new = !names.has(point);
                if (is_new) names.insert(point);
            } else if (on_point && !entity->get_position().is_equal_approx(Object::cast_to<Node3D>(original_node[row.key])->get_position())) {
                out.error = "The copy '" + String(entity->get_name()) + "' was moved, but the mission works out its place while it runs, so it shares the place of its original. Move it back or use Expert Source.";
                break;
            }
        }
        out.copies.push_back(row.node);
        out.copy_points.push_back(point);
        out.copy_point_is_new.push_back(is_new);
    }

    HashMap<String, int> base_seen;
    int at = 0;
    for (int i = 0; i < base.size() && out.error.is_empty(); i++) {
        const _SceneRow &row = base[i];
        const int have = now_count.has(row.key) ? now_count[row.key] : 0;
        if (++base_seen[row.key] > have) {
            if ((!row.entity && !Object::cast_to<EDF6MissionAction>(row.node)) || !_binding_dictionary(row.node).has("source_call_id")) {
                out.error = "'" + String(row.node->get_name()) + "' was deleted. Events, their conditions and branches of an imported mission cannot be deleted; undo it or use Expert Source.";
                break;
            }
            out.deleted_bindings.push_back(_source_binding_for_node(row.node));
            out.deleted_groups.push_back(row.entity);
            out.deleted_names.push_back(String(row.node->get_name()).trim_suffix(" (RMPA pending)"));
            if (row.entity) out.deleted_points.push_back(Object::cast_to<EDF6MissionEntity3D>(row.node)->get_rmpa_name());
            continue;
        }
        if (row.entity) continue;
        if (at >= kept.size() || kept[at].key != row.key || kept[at].parent != row.parent) {
            out.error = "'" + String(at < kept.size() ? kept[at].node->get_name() : row.node->get_name()) + "' was moved to another place in the mission. Steps of an imported mission keep their order; undo it or use Expert Source.";
            break;
        }
        at++;
    }
    memdelete(root);
    return out;
}

// The statement a call stands in, when it is a plain one: only assignments before the call, nothing around it.
struct _PlainStatement {
    bool ok = false;
    int start = 0; // first token
    int call = 0;
    int end = 0; // after the semicolon
    bool append = false; // "group += Create...();"
    bool several = false; // more than one assignment
    bool chained = false; // ".Call()" after another call: start..end is the link alone
    bool last_in_chain = false;
    bool hands_on = false;
    String target;
};

static int _h2_skip_string_comment(const String &s, int i, int end);

static _PlainStatement _plain_statement(const EDF6MissionACImporter::ImportResult &p_model, const EDF6MissionACImporter::Call &p_call) {
    _PlainStatement out;
    const String &s = p_model.source_text;
    int from = -1, to = -1;
    for (const EDF6MissionACImporter::FunctionBlock &f : p_model.functions) {
        if (f.body_span.start <= p_call.span.start && p_call.span.end <= f.body_span.end) { from = f.body_span.start; to = f.body_span.end; }
    }
    if (from < 0) return out;
    // Main and the event frames are written by the mission tool; the authored script is in *_usercode and helpers.
    if (p_call.body == "Main" || (p_call.body.begins_with("__") && p_call.body.ends_with("_event"))) return out;
    if (!p_call.chain_parent_call_id.is_empty()) {
        int dot = p_call.span.start - 1;
        while (dot > from && (s[dot] == ' ' || s[dot] == '\t' || s[dot] == '\r' || s[dot] == '\n')) dot--;
        if (s[dot] != '.') return out;
        int after = p_call.span.end;
        while (after < to && (s[after] == ' ' || s[after] == '\t' || s[after] == '\r' || s[after] == '\n')) after++;
        out.chained = true;
        out.start = out.call = dot;
        out.end = p_call.span.end;
        out.last_in_chain = after >= to || s[after] != '.';
        // Methods that game missions call further methods on: they hand their object on.
        static const char *hands_on[] = { "SetAiRoute", "SetAiMoveSpeed", "SetAiFollow", "SetAiAutoFollow", "SetAiRouteNavigate", "SetAiRoute_DeleteWheneDone", "SetAutoResurrection",
            "SetAutoResurrectionSquad", "SetDurability", "SetEncountReportRadius", "SetEnemyGenerator", "SetInstantEnemyGenerator", "SetIgnoreDamageEventMode", "SetInvincible",
            "SetPosition", "FixAiPosition", "SetAiPath", "SetAiNavMesh_CostModifierEnable", "SetAiFormationRadius", "SetAcceptEncount", "SetAiEncountRouteCancel", "SetTalkVariationID",
            "Vehicle_SetAiAttack", "Vehicle_SetAiTacticsMode", "ExcludeTeamManager", "LockAttackTarget", "EDF6_TimeShip_Warp", "EDF6_TimeShip_Warp2" };
        for (const char *name : hands_on) out.hands_on = out.hands_on || p_call.function == name;
        static const char *other_object[] = { "Spawn", "ToObjectGroup", "Follower", "GetFollowerObject", "GetFollowerObjects", "GetPartsObject" };
        bool changes_object = false;
        for (const char *name : other_object) changes_object = changes_object || p_call.function == name;
        out.ok = out.hands_on || (out.last_in_chain && !changes_object);
        return out;
    }
    int depth = 0, begin = from;
    String prefix;
    int call_start = p_call.receiver.is_empty() ? p_call.span.start : MIN(p_call.span.start, p_call.receiver_span.start);
    for (int i = from; i < call_start;) {
        const int next = _h2_skip_string_comment(s, i, to);
        if (next != i) { if (s[i] == '"' || s[i] == '\'') prefix += "\""; i = next; continue; }
        const char32_t c = s[i];
        if (c == '(' || c == '[') depth++;
        else if (c == ')' || c == ']') depth--;
        if (depth == 0 && (c == ';' || c == '{' || c == '}')) { begin = i + 1; prefix = String(); }
        else prefix += String::chr(c);
        i++;
    }
    if (depth != 0) return out;
    String rest = prefix.strip_edges();
    if (rest.ends_with("::")) { // Namespace::Call()
        int q = call_start;
        auto part = [&](char32_t c) { return c == ':' || c == '_' || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9'); };
        while (q > begin && part(s[q - 1])) q--;
        rest = rest.substr(0, MAX(0, rest.length() - (call_start - q))).strip_edges();
        call_start = q;
    }
    if (!rest.is_empty()) {
        if (!rest.ends_with("=") || rest.contains("==")) return out;
        for (int i = 0; i < rest.length(); i++) {
            const char32_t c = rest[i];
            if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '=' || c == '+' || c == '@')) return out;
        }
        out.append = rest.ends_with("+=");
        const String left = rest.trim_suffix("=").trim_suffix("+").strip_edges().replace("\t", " ").replace("@", " ");
        out.several = left.contains("=");
        out.target = left.get_slicec(' ', left.get_slice_count(" ") - 1);
    }
    int start = begin;
    while (start < call_start) {
        const int next = _h2_skip_string_comment(s, start, to);
        if (next != start) { start = next; continue; }
        if (s[start] != ' ' && s[start] != '\t' && s[start] != '\r' && s[start] != '\n') break;
        start++;
    }
    out.start = start;
    out.call = call_start;
    out.end = p_call.statement_span.end;
    out.ok = out.end > p_call.span.end && s[out.end - 1] == ';';
    return out;
}

// A name is needed elsewhere when it occurs outside the statement other than as a plain declaration "Type name;".
static bool _name_used_elsewhere(const String &p_text, const String &p_name, int p_start, int p_end) {
    auto ident = [](char32_t c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'; };
    for (int i = 0; i < p_text.length();) {
        if (i == p_start) { i = p_end; continue; }
        const int next = _h2_skip_string_comment(p_text, i, p_text.length());
        if (next != i) { i = next; continue; }
        if (!ident(p_text[i])) { i++; continue; }
        int j = i;
        while (j < p_text.length() && ident(p_text[j])) j++;
        if (p_text.substr(i, j - i) == p_name) {
            int b = i - 1, a = j;
            while (b >= 0 && (p_text[b] == ' ' || p_text[b] == '\t')) b--;
            while (a < p_text.length() && (p_text[a] == ' ' || p_text[a] == '\t')) a++;
            if (!(b >= 0 && ident(p_text[b]) && a < p_text.length() && p_text[a] == ';')) return true;
        }
        i = j;
    }
    return false;
}

static bool _import_baseline_has(const HashMap<String, Array> &p_values, const String &p_key, const Variant &p_value) {
    const Array *found = p_values.getptr(p_key);
    if (!found) return false;
    for (int i = 0; i < found->size(); i++) {
        if ((*found)[i].get_type() == p_value.get_type() && (*found)[i] == p_value) return true;
    }
    return false;
}

EDF6MissionACImporter::PatchExportResult EDF6MissionACImporter::export_patched_file(EDF6MissionProject3D *p_project, const String &p_output_path) {
    PatchExportResult out;
    if (!p_project) { out.error = "No Mission Project V2 supplied."; return out; }
    if (p_project->get_source_mode() != "imported_lossless") { out.error = "Patch export is only valid for imported_lossless missions."; return out; }
    const String source_path = p_project->get_source_ac_path();
    if (source_path.is_empty() || !FileAccess::exists(source_path)) { out.error = "Source MISSION.AC is missing: " + source_path; return out; }
    const String expected_sha = p_project->get_source_ac_sha256().to_lower();
    const String actual_sha = FileAccess::get_sha256(source_path).to_lower();
    if (expected_sha.is_empty() || actual_sha != expected_sha) { out.error = "Source MISSION.AC drifted since import. Refusing patch export. Expected " + expected_sha + ", got " + actual_sha; return out; }
    if (p_output_path.is_empty()) { out.error = "Output path is empty."; return out; }
    if (_windows_compare_path(p_output_path) == _windows_compare_path(source_path)) { out.error = "Refusing to overwrite the imported source. Choose a separate output file."; return out; }

    Ref<FileAccess> src = FileAccess::open(source_path, FileAccess::READ);
    if (src.is_null()) { out.error = "Cannot open source MISSION.AC."; return out; }
    const uint64_t len = src->get_length();
    PackedByteArray bytes;
    bytes.resize(len);
    if (len > 0 && src->get_buffer(bytes.ptrw(), len) != len) { out.error = "Short read from source MISSION.AC."; return out; }
    bool bom = bytes.size() >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF;
    const int byte_offset = bom ? 3 : 0;
    String source_text;
    if (bytes.size() > byte_offset) source_text = String::utf8((const char *)bytes.ptr() + byte_offset, bytes.size() - byte_offset);

    const ImportResult source_model = parse_text(source_text);
    if (!source_model.valid) { out.error = "Imported source MISSION.AC no longer parses before patch export: " + source_model.error; return out; }

    Vector<Node *> nodes;
    _collect_source_bound_nodes(p_project, nodes);
    HashMap<String, Array> baseline;
    _import_baseline_build(source_model, baseline);
    Vector<SourcePatch> patches;
    Vector<ResourceBindingState> resource_states;
    ImportResult full_model = source_model;
    full_model.source_path = source_path;
    full_model.source_sha256 = actual_sha;
    const SceneChanges changes = scene_changes(p_project, full_model);
    if (!changes.error.is_empty()) { out.error = changes.error; return out; }
    Vector<Vector<SourcePatch>> copy_patches;
    copy_patches.resize(changes.copies.size());
    Vector<String> copy_kept_resources;
    for (Node *node : nodes) {
        const String binding_text = _source_binding_for_node(node);
        if (binding_text.is_empty()) continue;
        const int copy_index = changes.copies.find(node);
        Vector<SourcePatch> &target = copy_index >= 0 ? copy_patches.write[copy_index] : patches;
        const Variant parsed = JSON::parse_string(binding_text);
        if (parsed.get_type() != Variant::DICTIONARY) { out.error = "Malformed source_binding_json on node: " + String(node->get_name()); return out; }
        const Dictionary binding = parsed;
        const Variant pv = binding.get("property_bindings", Variant());
        if (pv.get_type() != Variant::DICTIONARY) continue;
        const Dictionary props = pv;
        const Array keys = props.keys();
        for (int i = 0; i < keys.size(); i++) {
            const String prop = keys[i];
            const Variant bv = props.get(prop, Variant());
            if (bv.get_type() != Variant::DICTIONARY) continue;
            const Dictionary b = bv;
            if (String(b.get("kind", "")) == "vector3_components") {
                bool valid = false;
                const Variant current = node->get(StringName(prop), &valid);
                if (!valid || current.get_type() != Variant::VECTOR3) { out.error = "Vector3 bound property is not available on node: " + String(node->get_name()) + "." + prop; return out; }
                const Variant cv = b.get("components", Variant());
                if (cv.get_type() != Variant::ARRAY || Array(cv).size() != 3) { out.error = "Malformed Vector3 source binding on node: " + String(node->get_name()); return out; }
                const Vector3 value = current;
                if (_import_baseline_has(baseline, _import_baseline_key(node, prop, int(b.get("source_start", -1)), int(b.get("source_end", -1))), current)) continue;
                const double values[3] = { value.x, value.y, value.z };
                const Array components = cv;
                for (int component = 0; component < 3; component++) {
                    if (components[component].get_type() != Variant::DICTIONARY) { out.error = "Malformed Vector3 component binding on node: " + String(node->get_name()); return out; }
                    const Dictionary cb = components[component];
                    const int start = int(cb.get("source_start", -1));
                    const int end = int(cb.get("source_end", -1));
                    const String original = cb.get("original_text", "");
                    if (int(cb.get("component", -1)) != component || start < 0 || end < start || end > source_text.length()) { out.error = "Vector3 source binding span is invalid on node: " + String(node->get_name()); return out; }
                    if (source_text.substr(start, end - start) != original) { out.error = "Vector3 source binding no longer matches imported text at " + itos(start) + ".." + itos(end) + ". Refusing export."; return out; }
                    const Variant scalar = values[component];
                    if (_variant_semantically_matches_original(scalar, original, prop)) continue;
                    SourcePatch patch; patch.start = start; patch.end = end; patch.replacement = _format_float_like_source(values[component], original); patch.property = prop + "." + String::num_int64(component); target.push_back(patch);
                }
                continue;
            }
            if (!b.has("source_start") || !b.has("source_end") || !b.has("original_text")) continue;
            const int start = int(b.get("source_start", -1));
            const int end = int(b.get("source_end", -1));
            const String original = b.get("original_text", "");
            if (start < 0 || end < start || end > source_text.length()) { out.error = "Source binding span is out of range on node: " + String(node->get_name()); return out; }
            if (source_text.substr(start, end - start) != original) { out.error = "Source binding no longer matches imported text at " + itos(start) + ".." + itos(end) + ". Refusing export."; return out; }
            bool valid = false;
            const Variant current = node->get(StringName(prop), &valid);
            if (!valid) { out.error = "Bound property is not available on node: " + String(node->get_name()) + "." + prop; return out; }
            if (!_find_call_by_id(source_model.calls, b.get("call_id", "")) && !String(b.get("call_id", "")).is_empty() &&
                    !original.strip_edges().begins_with("\"") && !original.strip_edges().trim_suffix("f").is_valid_float()) continue; // the second node of one call in a scene of an older importer
            const bool untouched = _import_baseline_has(baseline, _import_baseline_key(node, prop, start, end), current);
            const bool is_resource_property = prop == "resource_path" || prop == "secondary_resource_path" || prop == "generator_resource_path" || prop == "generator_area_ex_resource_path";
            if (is_resource_property && copy_index >= 0) {
                if (untouched || _variant_semantically_matches_original(current, original, prop)) copy_kept_resources.push_back(_resource_key(_unquote(original)));
                else if (!original.strip_edges().begins_with("\"")) { out.error = "The unit of '" + String(node->get_name()) + "' is worked out by the mission (" + original.strip_edges() + "), so it cannot be changed here. Use Expert Source."; return out; }
                else if (String(current).strip_edges().is_empty()) { out.error = "The copy '" + String(node->get_name()) + "' has no resource."; return out; }
            } else if (is_resource_property) {
                if (current.get_type() != Variant::STRING) { out.error = "Imported resource binding is not a string on node: " + String(node->get_name()) + "." + prop; return out; }
                const String original_trimmed = original.strip_edges();
                const bool original_is_literal = original_trimmed.length() >= 2 && original_trimmed[0] == '"' && original_trimmed[original_trimmed.length() - 1] == '"';
                const bool changed = !untouched && !_variant_semantically_matches_original(current, original, prop);
                if (changed && !original_is_literal) { out.error = "Cannot reconcile Preload for a changed imported resource whose original argument is not an exact string literal: " + String(node->get_name()) + "." + prop; return out; }
                ResourceBindingState state;
                state.source_call_id = String(b.get("call_id", ""));
                state.arg_index = int(b.get("arg_index", -1));
                state.source_start = start;
                state.source_end = end;
                state.property = prop;
                state.original_path = original_is_literal ? original_trimmed.substr(1, original_trimmed.length() - 2).c_unescape() : String();
                state.current_path = String(current);
                state.changed = changed;
                if (changed && state.current_path.strip_edges().is_empty()) { out.error = "Changed imported resource path is empty; refusing Preload reconciliation for " + String(node->get_name()) + "." + prop; return out; }
                resource_states.push_back(state);
            }
            if (untouched || _variant_semantically_matches_original(current, original, prop)) continue;
            const String replacement = _format_variant_for_ac(current, original, prop);
            if (replacement.is_empty() && current.get_type() != Variant::STRING && prop != "case_fallthrough") { out.error = "Unsupported bound property type for patch export: " + prop; return out; }
            SourcePatch patch; patch.start = start; patch.end = end; patch.replacement = replacement; patch.property = prop; target.push_back(patch);
        }
    }

    // Map and weather of the mission (a mission of the game moved to a copy of its map).
    {
        String source_family, source_weather;
        for (const Call &call : source_model.calls) {
            if (call.function != "Map" || call.args.size() < 2) continue;
            source_family = _map_family_from_path(_unquote(call.args[0].text));
            source_weather = _unquote(call.args[1].text);
            break;
        }
        const String family = p_project->get_map_family().strip_edges();
        const String weather = p_project->get_weather().strip_edges();
        const bool new_family = !source_family.is_empty() && !family.is_empty() && family != source_family;
        const bool new_weather = !source_weather.is_empty() && !weather.is_empty() && weather != source_weather;
        if (new_family || new_weather) {
            for (const Call &call : source_model.calls) {
                if ((call.function != "Map" && call.function != "PreloadMap") || call.args.size() < 2) continue;
                const String path = call.args[0].text.strip_edges();
                if (path.length() < 2 || path[0] != '"' || _map_family_from_path(_unquote(path)).nocasecmp_to(source_family) != 0) continue;
                if (new_family) {
                    SourcePatch patch; patch.start = call.args[0].span.start; patch.end = call.args[0].span.end; patch.property = "map_family";
                    patch.replacement = "\"" + _escape_ac_string(_unquote(path).get_base_dir().path_join(family + ".mac")) + "\"";
                    patches.push_back(patch); out.map_patch_count++;
                }
                if (new_weather && _unquote(call.args[1].text) == source_weather) {
                    SourcePatch patch; patch.start = call.args[1].span.start; patch.end = call.args[1].span.end; patch.property = "weather";
                    patch.replacement = "\"" + _escape_ac_string(weather) + "\"";
                    patches.push_back(patch); out.map_patch_count++;
                }
            }
            if (out.map_patch_count == 0) { out.error = "The map or weather of the mission was changed, but its MISSION.AC does not name the map as plain text."; return out; }
        }
    }

    // Deleted groups and actions: the whole statement goes, when nothing else needs it.
    for (int i = 0; i < changes.deleted_bindings.size(); i++) {
        const Dictionary binding = JSON::parse_string(changes.deleted_bindings[i]);
        const Call *call = _find_call_by_id(source_model.calls, binding.get("source_call_id", ""));
        const _PlainStatement st = call ? _plain_statement(full_model, *call) : _PlainStatement();
        String why;
        bool creates_group = false;
        creates_group = call && call->classification == "entity";
        if (creates_group && !changes.deleted_groups[i]) why = "it creates a group. Delete the group in Entities instead";
        else if (!st.ok || st.several) why = "it is part of a larger statement";
        else if (!st.target.is_empty() && !st.append && _name_used_elsewhere(source_text, st.target, st.start, st.end)) why = "the mission uses '" + st.target + "' elsewhere";
        if (!why.is_empty()) { out.error = "'" + changes.deleted_names[i] + "' cannot be deleted: " + why + ". Undo it, set its count lower, or use Expert Source."; return out; }
        bool inside = false; // a chained step of a deleted group
        for (const SourcePatch &patch : patches) inside = inside || (patch.property.begins_with("deleted ") && patch.start <= st.start && patch.end >= st.end);
        if (inside) continue;
        Vector<SourcePatch> outside;
        for (const SourcePatch &patch : patches) if (patch.end <= st.start || patch.start >= st.end) outside.push_back(patch);
        patches = outside;
        Vector<ResourceBindingState> states;
        for (const ResourceBindingState &state : resource_states) if (state.source_end <= st.start || state.source_start >= st.end) states.push_back(state);
        resource_states = states;
        SourcePatch patch; patch.start = st.start; patch.end = st.end; patch.property = "deleted " + changes.deleted_names[i];
        patches.push_back(patch);
        out.deleted_statements++;
    }

    // Copied groups and actions: the statement again, right after its original.
    const String eol = source_text.contains("\r\n") ? "\r\n" : "\n";
    for (int i = 0; i < changes.copies.size(); i++) {
        Node *node = changes.copies[i];
        const Dictionary binding = _binding_dictionary(node);
        const Call *call = _find_call_by_id(source_model.calls, binding.get("source_call_id", ""));
        const _PlainStatement st = call ? _plain_statement(full_model, *call) : _PlainStatement();
        if (!st.ok) { out.error = "'" + String(node->get_name()) + "' cannot be copied: its original is part of a larger statement. Delete the copy or use Expert Source."; return out; }
        if (st.chained && !st.hands_on) { out.error = "'" + String(node->get_name()) + "' cannot be copied: it ends a chain of calls in one statement. Delete the copy or use Expert Source."; return out; }
        if (call->classification == "entity" && !Object::cast_to<EDF6MissionEntity3D>(node)) { out.error = "'" + String(node->get_name()) + "' creates a group. Copy the group in Entities instead of this action."; return out; }
        const int from = st.append ? st.start : st.call;
        Vector<SourcePatch> local = copy_patches[i];
        if (!changes.copy_points[i].is_empty()) {
            String source_name;
            const String prop = _entity_location_property(_binding_properties(binding), source_name);
            const Dictionary b = _binding_properties(binding)[prop];
            Vector<SourcePatch> others;
            for (const SourcePatch &p : local) if (p.start != int(b["source_start"])) others.push_back(p);
            local = others;
            SourcePatch patch; patch.start = b["source_start"]; patch.end = b["source_end"]; patch.property = prop;
            patch.replacement = "\"" + _escape_ac_string(changes.copy_points[i]) + "\"";
            local.push_back(patch);
        }
        _sort_patches_desc(local);
        String text = source_text.substr(from, st.end - from);
        for (const SourcePatch &p : local) {
            if (p.start < from || p.end > st.end) { out.error = "The copy '" + String(node->get_name()) + "' changes a name its original is assigned to. Delete the copy or use Expert Source."; return out; }
            text = text.substr(0, p.start - from) + p.replacement + text.substr(p.end - from);
        }
        int line = st.start;
        while (line > 0 && (source_text[line - 1] == ' ' || source_text[line - 1] == '\t')) line--;
        if (!st.chained) text = eol + source_text.substr(line, st.start - line) + text;
        bool merged = false;
        for (int k = 0; k < patches.size() && !merged; k++) {
            if (patches[k].start == st.end && patches[k].end == st.end) { patches.write[k].replacement += text; merged = true; }
        }
        if (!merged) { SourcePatch patch; patch.start = st.end; patch.end = st.end; patch.replacement = text; patch.property = "copy"; patches.push_back(patch); }
        copy_patches.write[i] = local;
        out.copied_statements++;
    }

    // R45 / IMP-08: reconcile exact imported resource edits with existing Preload(...) calls.
    // This remains a bounded fixed-span patcher: it never inserts/deletes statements or guesses raw-call semantics.
    Vector<String> changed_old_keys;
    Vector<String> added_preloads;
    auto add_preload = [&](const String &p_path) {
        for (const String &path : added_preloads) if (_resource_key(path) == _resource_key(p_path)) return;
        added_preloads.push_back(p_path);
    };
    bool chained = false;
    for (const ResourceBindingState &state : resource_states) {
        if (!state.changed) continue;
        const String old_key = _resource_key(state.original_path);
        if (old_key.is_empty()) { out.error = "Changed imported resource has no exact original resource literal; refusing Preload reconciliation."; return out; }
        if (!_string_vector_has(changed_old_keys, old_key)) changed_old_keys.push_back(old_key);
    }

    for (const ResourceBindingState &state : resource_states) {
        if (state.changed && _string_vector_has(changed_old_keys, _resource_key(state.current_path))) chained = true;
    }

    for (const String &old_key : changed_old_keys) {
        String new_key;
        String new_path;
        bool several = false;
        for (const ResourceBindingState &state : resource_states) {
            if (!state.changed || _resource_key(state.original_path) != old_key) continue;
            const String candidate_key = _resource_key(state.current_path);
            if (new_key.is_empty()) { new_key = candidate_key; new_path = state.current_path; }
            else if (new_key != candidate_key) several = true;
        }
        if (new_key.is_empty() || new_key == old_key) continue;

        bool old_remains_used = several || chained || _string_vector_has(copy_kept_resources, old_key);
        bool new_is_preloaded = false;
        Vector<Span> old_preload_spans;
        Vector<String> old_preload_originals;
        for (const Call &call : source_model.calls) {
            for (int arg_index = 0; arg_index < call.args.size(); arg_index++) {
                const String arg_text = call.args[arg_index].text.strip_edges();
                if (arg_text.length() < 2 || arg_text[0] != '"' || arg_text[arg_text.length() - 1] != '"') continue;
                const String literal = arg_text.substr(1, arg_text.length() - 2).c_unescape();
                const String literal_key = _resource_key(literal);
                const bool is_main_preload = call.receiver.is_empty() && call.function == "Preload" && call.body == "Main" && arg_index == 0;
                if (is_main_preload) {
                    if (literal_key == old_key) { old_preload_spans.push_back(call.args[arg_index].span); old_preload_originals.push_back(call.args[arg_index].text); }
                    if (literal_key == new_key) new_is_preloaded = true;
                    continue;
                }
                if (literal_key != old_key) continue;
                const ResourceBindingState *bound = _find_resource_binding_state(resource_states, call.id, arg_index);
                if (!bound || _resource_key(bound->current_path) == old_key) old_remains_used = true;
            }
        }

        // Lexical safety net: an old resource literal outside a known editable resource argument
        // or Main() Preload is an unmanaged dependency. Comments/character literals are ignored.
        int literal_i = 0;
        while (literal_i < source_text.length()) {
            const int literal_next = _skip_string_or_comment(source_text, literal_i, source_text.length());
            if (literal_next == literal_i) { literal_i++; continue; }
            if (source_text[literal_i] == '"' && literal_next >= literal_i + 2) {
                const int literal_start = literal_i;
                const int literal_end = literal_next;
                const String literal_value = source_text.substr(literal_start + 1, literal_end - literal_start - 2).c_unescape();
                if (_resource_key(literal_value) == old_key) {
                    bool managed_literal = false;
                    for (const Span &span : old_preload_spans) {
                        if (span.start == literal_start && span.end == literal_end) { managed_literal = true; break; }
                    }
                    if (!managed_literal) {
                        for (const ResourceBindingState &state : resource_states) {
                            if (state.source_start != literal_start || state.source_end != literal_end || _resource_key(state.original_path) != old_key) continue;
                            managed_literal = true;
                            if (_resource_key(state.current_path) == old_key) old_remains_used = true;
                            break;
                        }
                    }
                    if (!managed_literal) old_remains_used = true;
                }
            }
            literal_i = literal_next;
        }

        if (new_is_preloaded && !several) continue;
        if (old_remains_used || old_preload_spans.is_empty()) {
            // The old resource keeps its Preload; each new one gets its own line.
            for (const ResourceBindingState &state : resource_states) {
                if (state.changed && _resource_key(state.original_path) == old_key) add_preload(state.current_path);
            }
            continue;
        }
        for (int i = 0; i < old_preload_spans.size(); i++) {
            SourcePatch patch;
            patch.start = old_preload_spans[i].start;
            patch.end = old_preload_spans[i].end;
            patch.replacement = _format_variant_for_ac(Variant(new_path), old_preload_originals[i], "resource_path");
            patch.property = "preload_reconcile";
            patches.push_back(patch);
            out.preload_patch_count++;
        }
    }

    // Any other resource written as plain text (copies, squads, transports): when the original had a Preload, the new one needs one.
    {
        Vector<String> preloaded;
        int last_preload = -1, last_start = -1;
        for (const Call &call : source_model.calls) {
            if (!call.receiver.is_empty() || call.function != "Preload" || call.body != "Main" || call.args.is_empty()) continue;
            preloaded.push_back(_resource_key(_unquote(call.args[0].text)));
            if (call.statement_span.end > last_preload) { last_preload = call.statement_span.end; last_start = call.span.start; }
        }
        Vector<SourcePatch> all = patches;
        for (const Vector<SourcePatch> &list : copy_patches) all.append_array(list);
        for (const SourcePatch &patch : all) {
            if (patch.end <= patch.start || patch.property == "preload_reconcile") continue;
            const String before = source_text.substr(patch.start, patch.end - patch.start).strip_edges();
            const String after = patch.replacement.strip_edges();
            if (before.length() < 2 || after.length() < 2 || before[0] != '"' || after[0] != '"') continue;
            const String value = _unquote(after);
            if (!value.to_lower().begins_with("app:/") || !_string_vector_has(preloaded, _resource_key(_unquote(before)))) continue;
            bool reconciled = false;
            for (const SourcePatch &p : patches) reconciled = reconciled || (p.property == "preload_reconcile" && _resource_key(_unquote(p.replacement)) == _resource_key(value));
            if (!reconciled) add_preload(value);
        }
        String lines;
        for (const String &path : added_preloads) {
            if (_string_vector_has(preloaded, _resource_key(path))) continue;
            int line = last_start;
            while (line > 0 && (source_text[line - 1] == ' ' || source_text[line - 1] == '\t')) line--;
            lines += eol + (last_start > 0 ? source_text.substr(line, last_start - line) : String()) + "Preload(\"" + _escape_ac_string(path) + "\", -1);";
            out.preload_patch_count++;
        }
        if (!lines.is_empty()) {
            if (last_preload < 0) { out.error = "A new resource needs a Preload line, but this mission has none to follow."; return out; }
            SourcePatch patch; patch.start = last_preload; patch.end = last_preload; patch.replacement = lines; patch.property = "preload_added"; patches.push_back(patch);
        }
    }

    _sort_patches_desc(patches);
    int previous_start = source_text.length() + 1;
    for (const SourcePatch &patch : patches) {
        if (patch.end > previous_start) { out.error = "Overlapping source patches detected; refusing export."; return out; }
        previous_start = patch.start;
    }

    String patched = source_text;
    for (const SourcePatch &patch : patches) {
        patched = patched.substr(0, patch.start) + patch.replacement + patched.substr(patch.end);
    }
    const ImportResult reparsed = parse_text(patched);
    if (!reparsed.valid) { out.error = "Patched MISSION.AC failed structural reparse: " + reparsed.error; return out; }

    Ref<FileAccess> dst = FileAccess::open(p_output_path, FileAccess::WRITE);
    if (dst.is_null()) { out.error = "Cannot create patch-export output: " + p_output_path; return out; }
    if (bom) { dst->store_8(0xEF); dst->store_8(0xBB); dst->store_8(0xBF); }
    const CharString utf8 = patched.utf8();
    PackedByteArray out_bytes;
    out_bytes.resize(utf8.length());
    for (int i = 0; i < utf8.length(); i++) out_bytes.ptrw()[i] = (uint8_t)utf8[i];
    if (!dst->store_buffer(out_bytes) || dst->get_error() != OK) { out.error = "Failed writing patched MISSION.AC."; return out; }
    dst.unref();

    out.ok = true;
    out.output_path = p_output_path;
    out.source_sha256 = actual_sha;
    out.output_sha256 = FileAccess::get_sha256(p_output_path).to_lower();
    out.patch_count = patches.size();
    for (const SourcePatch &patch : patches) out.patch_notes.push_back(patch.property + ": " + source_text.substr(patch.start, patch.end - patch.start) + " -> " + patch.replacement);
    return out;
}

struct _ObjectGroupCapture {
    String body;
    int begin_pos = -1;
    int end_pos = -1;
    String group_ref;
    String mode = "append";
    String begin_expression;
    EDF6MissionACImporter::Span group_span;
    EDF6MissionACImporter::Span operator_span;
    EDF6MissionACImporter::Span begin_expression_span;
    String first_entity_call_id;
};

static Vector<_ObjectGroupCapture> _find_object_group_captures(const Vector<EDF6MissionACImporter::Call> &p_calls) {
    Vector<_ObjectGroupCapture> out;
    for (int i = 0; i < p_calls.size(); i++) {
        const auto &begin = p_calls[i];
        if (begin.function != "AddGroupObjectBegin") continue;
        int end_index = -1;
        for (int j = i + 1; j < p_calls.size(); j++) {
            if (p_calls[j].body != begin.body) continue;
            if (p_calls[j].function == "AddGroupObjectBegin") break; // do not guess nested captures.
            if (p_calls[j].function == "AddGroupObjectEnd" || p_calls[j].function == "AddGroupObjectEnd_old") { end_index = j; break; }
        }
        if (end_index < 0) continue;
        const auto &end = p_calls[end_index];
        if (end.assignment_target.is_empty() || (end.assignment_operator != "=" && end.assignment_operator != "+=")) continue;
        _ObjectGroupCapture cap;
        cap.body = begin.body; cap.begin_pos = begin.statement_span.start; cap.end_pos = end.statement_span.end;
        cap.group_ref = end.assignment_target; cap.mode = end.assignment_operator == "=" ? "replace" : "append";
        cap.group_span = end.assignment_target_span; cap.operator_span = end.assignment_operator_span;
        if (!begin.args.is_empty()) { cap.begin_expression = begin.args[0].text.strip_edges(); cap.begin_expression_span = begin.args[0].span; }
        for (int j = i + 1; j < end_index; j++) if (p_calls[j].body == cap.body && p_calls[j].classification == "entity") { cap.first_entity_call_id = p_calls[j].id; break; }
        out.push_back(cap);
    }
    return out;
}

static const _ObjectGroupCapture *_capture_for_call(const Vector<_ObjectGroupCapture> &p_caps, const EDF6MissionACImporter::Call &p_call) {
    for (const _ObjectGroupCapture &cap : p_caps) if (cap.body == p_call.body && p_call.span.start > cap.begin_pos && p_call.span.end < cap.end_pos) return &cap;
    return nullptr;
}

// R15H30: a few Object-return boss calls use native nested assignment:
//     group += object_handle = receiver.CreateParts(...);
// The generic call scanner correctly captures the nearest (object_handle = ...) assignment.
// Recover only the simple outer ObjectGroup assignment from the statement prefix; fail closed
// for anything more complex rather than guessing source semantics.
struct _SpecialNativeOuterGroup {
    bool valid = false;
    String group_ref;
    String mode = "append";
    EDF6MissionACImporter::Span group_span;
    EDF6MissionACImporter::Span operator_span;
};

static bool _h30_ws(char32_t c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n'; }
static bool _h30_ident_start(char32_t c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_'; }
static bool _h30_ident_char(char32_t c) { return _h30_ident_start(c) || (c >= '0' && c <= '9'); }

static _SpecialNativeOuterGroup _special_native_outer_group(const String &p_source, const EDF6MissionACImporter::Call &p_call) {
    _SpecialNativeOuterGroup out;
    if (p_call.assignment_operator != "=" || p_call.assignment_target_span.start <= p_call.statement_span.start) return out;
    int eq = -1;
    for (int i = p_call.assignment_target_span.start - 1; i >= p_call.statement_span.start; i--) {
        if (p_source[i] != '=') continue;
        const char32_t prev = i > p_call.statement_span.start ? p_source[i - 1] : 0;
        const char32_t next = i + 1 < p_call.assignment_target_span.start ? p_source[i + 1] : 0;
        if (prev != '=' && prev != '!' && prev != '<' && prev != '>' && next != '=') { eq = i; break; }
    }
    if (eq < 0) return out;
    int j = eq - 1; while (j >= p_call.statement_span.start && _h30_ws(p_source[j])) j--;
    bool plus = false; int op_start = eq;
    if (j >= p_call.statement_span.start && p_source[j] == '+') { plus = true; op_start = j; j--; while (j >= p_call.statement_span.start && _h30_ws(p_source[j])) j--; }
    const int end = j + 1; while (j >= p_call.statement_span.start && _h30_ident_char(p_source[j])) j--; const int start = j + 1;
    if (start >= end || !_h30_ident_start(p_source[start])) return out;
    out.valid = true; out.group_ref = p_source.substr(start, end - start); out.mode = plus ? "append" : "replace"; out.group_span = { start, end }; out.operator_span = { op_start, eq + 1 };
    return out;
}

struct _H2ConditionTerm {
    String source;
    String lhs;
    String op;
    String value;
};

struct _H2StatementModel {
    String id;
    String parent_id;
    String body;
    String type;
    EDF6MissionACImporter::Span full_span;
    EDF6MissionACImporter::Span content_span;
    EDF6MissionACImporter::Span property_span;
    String condition_join = "and";
    _H2ConditionTerm term1;
    _H2ConditionTerm term2;
    String switch_expression;
    String case_expression;
    bool case_fallthrough = false;
    String for_init;
    String for_step;
    String assignment_declaration_type;
    String assignment_target;
    String assignment_operator;
    String assignment_expression;
    EDF6MissionACImporter::Span assignment_declaration_span;
    EDF6MissionACImporter::Span assignment_target_span;
    EDF6MissionACImporter::Span assignment_operator_span;
    EDF6MissionACImporter::Span assignment_expression_span;
};

static bool _h2_ident_char(char32_t c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'; }
static bool _h2_ident_start(char32_t c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_'; }
static bool _h2_ws(char32_t c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n'; }

static int _h2_skip_string_comment(const String &s, int i, int end) {
    if (i >= end) return i;
    if (s[i] == '"' || s[i] == '\'') {
        const char32_t q = s[i++]; bool esc = false;
        while (i < end) { const char32_t c = s[i++]; if (esc) { esc = false; continue; } if (c == '\\') { esc = true; continue; } if (c == q) break; }
        return i;
    }
    if (s[i] == '/' && i + 1 < end && s[i + 1] == '/') { i += 2; while (i < end && s[i] != '\n' && s[i] != '\r') i++; return i; }
    if (s[i] == '/' && i + 1 < end && s[i + 1] == '*') { i += 2; while (i + 1 < end && !(s[i] == '*' && s[i + 1] == '/')) i++; return MIN(end, i + 2); }
    return i;
}

static int _h2_skip_ws_comments(const String &s, int i, int end) {
    while (i < end) {
        if (_h2_ws(s[i])) { i++; continue; }
        const int n = _h2_skip_string_comment(s, i, end);
        if (n != i && s[i] == '/') { i = n; continue; }
        break;
    }
    return i;
}

static bool _h2_keyword_at(const String &s, int i, int end, const String &kw) {
    if (i < 0 || i + kw.length() > end || s.substr(i, kw.length()) != kw) return false;
    if (i > 0 && _h2_ident_char(s[i - 1])) return false;
    if (i + kw.length() < end && _h2_ident_char(s[i + kw.length()])) return false;
    return true;
}

static int _h2_match(const String &s, int open, char32_t oc, char32_t cc, int end) {
    if (open < 0 || open >= end || s[open] != oc) return -1;
    int d = 1;
    for (int i = open + 1; i < end; i++) {
        const int n = _h2_skip_string_comment(s, i, end); if (n != i) { i = n - 1; continue; }
        if (s[i] == oc) d++;
        else if (s[i] == cc && --d == 0) return i;
    }
    return -1;
}

static String _h2_strip_outer_parens(String s) {
    s = s.strip_edges();
    bool changed = true;
    while (changed && s.length() >= 2 && s[0] == '(' && s[s.length() - 1] == ')') {
        changed = false; int d = 0; bool wraps = true;
        for (int i = 0; i < s.length(); i++) { if (s[i] == '(') d++; else if (s[i] == ')') d--; if (d == 0 && i != s.length() - 1) { wraps = false; break; } }
        if (wraps) { s = s.substr(1, s.length() - 2).strip_edges(); changed = true; }
    }
    return s;
}

static String _h2_flip_cmp(const String &op) {
    if (op == "<") return ">"; if (op == "<=") return ">="; if (op == ">") return "<"; if (op == ">=") return "<="; return op;
}

static int _h2_find_top_level_bool(const String &s, String &r_join) {
    int d = 0;
    for (int i = 0; i + 1 < s.length(); i++) {
        const int n = _h2_skip_string_comment(s, i, s.length()); if (n != i) { i = n - 1; continue; }
        if (s[i] == '(') d++; else if (s[i] == ')') d--;
        if (d == 0 && s[i] == '&' && s[i + 1] == '&') { r_join = "and"; return i; }
        if (d == 0 && s[i] == '|' && s[i + 1] == '|') { r_join = "or"; return i; }
    }
    return -1;
}

static bool _h16_parse_object_predicate(const String &p_text, String &r_source, String &r_target) {
    const String text = _h2_strip_outer_parens(p_text);
    const String global_prefix = "IsAiMoveEnd(";
    if (text.begins_with(global_prefix) && text.ends_with(")")) {
        const String arg = text.substr(global_prefix.length(), text.length() - global_prefix.length() - 1).strip_edges();
        if (!arg.is_empty()) { r_source = "ai_move_end"; r_target = arg; return true; }
    }
    struct Pred { const char *suffix; const char *source; };
    static const Pred preds[] = { { ".IsAiMoveEnd()", "ai_move_end_receiver" }, { ".IsAlive()", "alive" }, { ".IsValidity()", "validity" } };
    for (const Pred &pred : preds) {
        const String suffix = pred.suffix;
        if (text.ends_with(suffix) && text.length() > suffix.length()) {
            const String target = text.substr(0, text.length() - suffix.length()).strip_edges();
            if (!target.is_empty()) { r_source = pred.source; r_target = target; return true; }
        }
    }
    return false;
}

static bool _h2_parse_cmp_term(String text, _H2ConditionTerm &r) {
    text = _h2_strip_outer_parens(text);
    if (text.begins_with("!")) {
        const String inner = _h2_strip_outer_parens(text.substr(1));
        if (inner == "IsOnlineMode()") { r.source = "online"; r.op = "=="; r.value = "false"; return true; }
        if (inner == "IsRetry()") { r.source = "retry"; r.op = "=="; r.value = "false"; return true; }
        if (inner == "Online_IsClient()") { r.source = "online_client"; r.op = "=="; r.value = "false"; return true; }
        String pred_source, pred_target;
        if (_h16_parse_object_predicate(inner, pred_source, pred_target)) { r.source = pred_source; r.lhs = pred_target; r.op = "=="; r.value = "false"; return true; }
    }
    if (text == "IsOnlineMode()") { r.source = "online"; r.op = "=="; r.value = "true"; return true; }
    if (text == "IsRetry()") { r.source = "retry"; r.op = "=="; r.value = "true"; return true; }
    if (text == "Online_IsClient()") { r.source = "online_client"; r.op = "=="; r.value = "true"; return true; }
    { String pred_source, pred_target; if (_h16_parse_object_predicate(text, pred_source, pred_target)) { r.source = pred_source; r.lhs = pred_target; r.op = "=="; r.value = "true"; return true; } }
    static const char *ops[] = { "<=", ">=", "==", "!=", "<", ">" };
    int d = 0, at = -1; String op;
    for (int i = 0; i < text.length() && at < 0; i++) {
        const int n = _h2_skip_string_comment(text, i, text.length()); if (n != i) { i = n - 1; continue; }
        if (text[i] == '(') { d++; continue; } if (text[i] == ')') { d--; continue; }
        if (d != 0) continue;
        for (const char *candidate : ops) { const String c = candidate; if (i + c.length() <= text.length() && text.substr(i, c.length()) == c) { at = i; op = c; break; } }
    }
    if (at < 0) return false;
    String lhs = text.substr(0, at).strip_edges(); String rhs = text.substr(at + op.length()).strip_edges();
    if (lhs == "GetDifficulty()") { r.source = "difficulty"; r.op = op; r.value = rhs; return !rhs.is_empty(); }
    if (rhs == "GetDifficulty()") { r.source = "difficulty"; r.op = _h2_flip_cmp(op); r.value = lhs; return !lhs.is_empty(); }
    if (lhs == "IsOnlineMode()") { r.source = "online"; r.op = op; r.value = rhs; return !rhs.is_empty(); }
    if (rhs == "IsOnlineMode()") { r.source = "online"; r.op = _h2_flip_cmp(op); r.value = lhs; return !lhs.is_empty(); }
    if (lhs == "IsRetry()") { r.source = "retry"; r.op = op; r.value = rhs; return !rhs.is_empty(); }
    if (rhs == "IsRetry()") { r.source = "retry"; r.op = _h2_flip_cmp(op); r.value = lhs; return !lhs.is_empty(); }
    if (lhs == "Online_IsClient()") { r.source = "online_client"; r.op = op; r.value = rhs; return !rhs.is_empty(); }
    if (rhs == "Online_IsClient()") { r.source = "online_client"; r.op = _h2_flip_cmp(op); r.value = lhs; return !lhs.is_empty(); }
    const String pst_prefix = "GetPlayerSoldierType(";
    if (lhs.begins_with(pst_prefix) && lhs.ends_with(")")) { const String idx = lhs.substr(pst_prefix.length(), lhs.length() - pst_prefix.length() - 1).strip_edges(); if (!idx.is_empty()) { r.source = "player_soldier_type"; r.lhs = idx; r.op = op; r.value = rhs; return !rhs.is_empty(); } }
    if (rhs.begins_with(pst_prefix) && rhs.ends_with(")")) { const String idx = rhs.substr(pst_prefix.length(), rhs.length() - pst_prefix.length() - 1).strip_edges(); if (!idx.is_empty()) { r.source = "player_soldier_type"; r.lhs = idx; r.op = _h2_flip_cmp(op); r.value = lhs; return !lhs.is_empty(); } }
    if (lhs == "PlayerCount()") { r.source = "player_count"; r.op = op; r.value = rhs; return !rhs.is_empty(); }
    if (rhs == "PlayerCount()") { r.source = "player_count"; r.op = _h2_flip_cmp(op); r.value = lhs; return !lhs.is_empty(); }
    String pred_source, pred_target;
    if (_h16_parse_object_predicate(lhs, pred_source, pred_target)) { r.source = pred_source; r.lhs = pred_target; r.op = op; r.value = rhs; return !rhs.is_empty(); }
    if (_h16_parse_object_predicate(rhs, pred_source, pred_target)) { r.source = pred_source; r.lhs = pred_target; r.op = _h2_flip_cmp(op); r.value = lhs; return !lhs.is_empty(); }
    r.source = "expression"; r.lhs = lhs; r.op = op; r.value = rhs; return !lhs.is_empty() && !rhs.is_empty();
}

static bool _h2_parse_condition(const String &condition, String &r_join, _H2ConditionTerm &r1, _H2ConditionTerm &r2) {
    String c = _h2_strip_outer_parens(condition); String join;
    const int split = _h2_find_top_level_bool(c, join);
    if (split >= 0) {
        if (!_h2_parse_cmp_term(c.substr(0, split), r1) || !_h2_parse_cmp_term(c.substr(split + 2), r2)) return false;
        r_join = join;
    } else {
        if (!_h2_parse_cmp_term(c, r1)) return false;
        r2.source = "none"; r_join = "and";
    }
    return true;
}

static bool _h2_condition_has_family(const _H2ConditionTerm &r1, const _H2ConditionTerm &r2) {
    const bool family1 = r1.source == "difficulty" || r1.source == "online" || r1.source == "retry" || r1.source == "player_soldier_type" || r1.source == "online_client" || r1.source == "player_count" || r1.source == "ai_move_end" || r1.source == "ai_move_end_receiver" || r1.source == "alive" || r1.source == "validity";
    const bool family2 = r2.source == "difficulty" || r2.source == "online" || r2.source == "retry" || r2.source == "player_soldier_type" || r2.source == "online_client" || r2.source == "player_count" || r2.source == "ai_move_end" || r2.source == "ai_move_end_receiver" || r2.source == "alive" || r2.source == "validity";
    return family1 || family2;
}

static int _h2_statement_end(const String &s, int start, int end);

static int _h2_if_full_end(const String &s, int start, int end) {
    int p = _h2_skip_ws_comments(s, start + 2, end); if (p >= end || s[p] != '(') return start + 2;
    const int pend = _h2_match(s, p, '(', ')', end); if (pend < 0) return end;
    int q = _h2_skip_ws_comments(s, pend + 1, end); int then_end = _h2_statement_end(s, q, end);
    q = _h2_skip_ws_comments(s, then_end, end);
    if (_h2_keyword_at(s, q, end, "else")) return _h2_statement_end(s, _h2_skip_ws_comments(s, q + 4, end), end);
    return then_end;
}

static int _h2_statement_end(const String &s, int start, int end) {
    int p = _h2_skip_ws_comments(s, start, end); if (p >= end) return end;
    if (s[p] == '{') { const int x = _h2_match(s, p, '{', '}', end); return x < 0 ? end : x + 1; }
    if (_h2_keyword_at(s, p, end, "if")) return _h2_if_full_end(s, p, end);
    if (_h2_keyword_at(s, p, end, "switch")) { int q = _h2_skip_ws_comments(s, p + 6, end); if (q < end && s[q] == '(') { int pe = _h2_match(s,q,'(',')',end); q = pe < 0 ? end : _h2_skip_ws_comments(s,pe+1,end); if (q < end && s[q]=='{') { int be=_h2_match(s,q,'{','}',end); return be<0?end:be+1; } } }
    int pd = 0, bd = 0;
    for (int i = p; i < end; i++) { const int n=_h2_skip_string_comment(s,i,end); if(n!=i){i=n-1;continue;} if(s[i]=='(')pd++; else if(s[i]==')')pd--; else if(s[i]=='[')bd++; else if(s[i]==']')bd--; else if(s[i]==';'&&pd==0&&bd==0)return i+1; }
    return end;
}

static EDF6MissionACImporter::Span _h2_statement_content(const String &s, int start, int end) {
    int p = _h2_skip_ws_comments(s,start,end);
    if (p < end && s[p] == '{') { int be=_h2_match(s,p,'{','}',end); if(be>=0)return {p+1,be}; }
    int se=_h2_statement_end(s,p,end); return {p,se};
}

static bool _h2_has_top_break(const String &s, int start, int end) {
    int depth=0;
    for(int i=start;i<end;i++){int n=_h2_skip_string_comment(s,i,end);if(n!=i){i=n-1;continue;}if(s[i]=='{')depth++;else if(s[i]=='}')depth--;else if(depth==0&&_h2_keyword_at(s,i,end,"break")){int q=_h2_skip_ws_comments(s,i+5,end);if(q<end&&s[q]==';')return true;}}
    return false;
}

static void _h2_parse_region(const String &s, int start, int end, const String &body, const String &parent_id, Vector<_H2StatementModel> &out, int &serial);

static void _h2_parse_switch_cases(const String &s, int start, int end, const String &body, const String &switch_id, Vector<_H2StatementModel> &out, int &serial) {
    struct Label { int start; int colon; String expr; };
    Vector<Label> labels; int depth=0;
    for(int i=start;i<end;i++){
        int n=_h2_skip_string_comment(s,i,end);if(n!=i){i=n-1;continue;}
        if(s[i]=='{'){depth++;continue;} if(s[i]=='}'){depth--;continue;} if(depth!=0)continue;
        bool is_case=_h2_keyword_at(s,i,end,"case"), is_default=_h2_keyword_at(s,i,end,"default"); if(!is_case&&!is_default)continue;
        int q=i+(is_case?4:7), pd=0; int colon=-1;
        for(;q<end;q++){int nn=_h2_skip_string_comment(s,q,end);if(nn!=q){q=nn-1;continue;}if(s[q]=='(')pd++;else if(s[q]==')')pd--;else if(s[q]==':'&&pd==0){colon=q;break;}}
        if(colon<0)continue; Label l; l.start=i;l.colon=colon;l.expr=is_default?"default":s.substr(i+4,colon-(i+4)).strip_edges();labels.push_back(l);i=colon;
    }
    for(int k=0;k<labels.size();k++){
        int cstart=labels[k].colon+1, cend=(k+1<labels.size()?labels[k+1].start:end);
        _H2StatementModel m; m.id="h2_stmt_"+itos(serial++);m.parent_id=switch_id;m.body=body;m.type="switch_case";m.full_span={labels[k].start,cend};m.content_span={cstart,cend};m.property_span={labels[k].start+(labels[k].expr=="default"?0:4),labels[k].colon};m.case_expression=labels[k].expr;m.case_fallthrough=!_h2_has_top_break(s,cstart,cend);out.push_back(m);
        _h2_parse_region(s,cstart,cend,body,m.id,out,serial);
    }
}

static bool _h2_parse_scalar_assignment(const String &s, int start, int end, _H2StatementModel &m) {
    String text=s.substr(start,end-start).strip_edges(); if(!text.ends_with(";"))return false; text=text.substr(0,text.length()-1).strip_edges();
    int eq=-1;String op;int pd=0;
    for(int i=0;i<text.length();i++){int n=_h2_skip_string_comment(text,i,text.length());if(n!=i){i=n-1;continue;}if(text[i]=='(')pd++;else if(text[i]==')')pd--;if(pd!=0)continue;if(text[i]=='='&&!(i+1<text.length()&&text[i+1]=='=')&&!(i>0&&(text[i-1]=='='||text[i-1]=='!'||text[i-1]=='<'||text[i-1]=='>'))){eq=i;op="=";if(i>0&&(text[i-1]=='+'||text[i-1]=='-'||text[i-1]=='*'||text[i-1]=='/')){op=String::chr(text[i-1])+"=";eq=i-1;}break;}}
    if(eq<0)return false; String left=text.substr(0,eq).strip_edges(); String rhs=text.substr(eq+op.length()).strip_edges(); if(rhs.is_empty())return false;
    String decl,target=left; int sp=left.find(" "); if(sp>0){String maybe=left.substr(0,sp).strip_edges();String rest=left.substr(sp+1).strip_edges();if(maybe=="int"||maybe=="uint"||maybe=="float"||maybe=="double"||maybe=="bool"||maybe=="string"||maybe=="Object"||maybe=="ObjectGroup"){decl=maybe;target=rest;}}
    if(target.is_empty()||!_h2_ident_start(target[0]))return false;for(int i=1;i<target.length();i++)if(!_h2_ident_char(target[i]))return false;
    // Do not duplicate object/entity creation or side-effect calls as scalar assignments.
    if(rhs.contains("CreateEnemy(")||rhs.contains("CreateEnemy2(")||rhs.contains("CreateFriend(")||rhs.contains("CreateNeutral(")||rhs.contains("CreateVehicle(")||rhs.contains("SetDropBoatCrew(")||rhs.contains("DropBoat_SetCrew("))return false;
    const String original=s.substr(start,end-start); int target_rel=original.find(target); int op_rel=original.find(op,target_rel+target.length()); int rhs_rel=op_rel<0?-1:original.find(rhs,op_rel+op.length()); if(target_rel<0||op_rel<0||rhs_rel<0)return false;
    m.assignment_declaration_type=decl;m.assignment_target=target;m.assignment_operator=op;m.assignment_expression=rhs;if(!decl.is_empty()){int decl_rel=original.find(decl);if(decl_rel>=0)m.assignment_declaration_span={start+decl_rel,start+decl_rel+decl.length()};}m.assignment_target_span={start+target_rel,start+target_rel+target.length()};m.assignment_operator_span={start+op_rel,start+op_rel+op.length()};m.assignment_expression_span={start+rhs_rel,start+rhs_rel+rhs.length()};return true;
}

static void _h2_parse_region(const String &s, int start, int end, const String &body, const String &parent_id, Vector<_H2StatementModel> &out, int &serial) {
    int i=start;
    while(i<end){i=_h2_skip_ws_comments(s,i,end);if(i>=end)break;
        if(_h2_keyword_at(s,i,end,"if")){
            int po=_h2_skip_ws_comments(s,i+2,end);if(po>=end||s[po]!='('){i++;continue;}int pc=_h2_match(s,po,'(',')',end);if(pc<0)return;String cond=s.substr(po+1,pc-po-1);String join;_H2ConditionTerm t1,t2;
            int then_start=_h2_skip_ws_comments(s,pc+1,end);int then_end=_h2_statement_end(s,then_start,end);auto then_content=_h2_statement_content(s,then_start,end);int full_end=then_end;int ep=_h2_skip_ws_comments(s,then_end,end);bool has_else=_h2_keyword_at(s,ep,end,"else");int else_start=-1,else_end=-1;EDF6MissionACImporter::Span else_content;if(has_else){else_start=_h2_skip_ws_comments(s,ep+4,end);else_end=_h2_statement_end(s,else_start,end);else_content=_h2_statement_content(s,else_start,end);full_end=else_end;}
            const bool condition_parsed = _h2_parse_condition(cond,join,t1,t2);
            if(condition_parsed && (_h2_condition_has_family(t1,t2) || !parent_id.is_empty())){
                _H2StatementModel m;m.id="h2_stmt_"+itos(serial++);m.parent_id=parent_id;m.body=body;m.type="conditional_if";m.full_span={i,full_end};m.content_span=then_content;m.property_span={po+1,pc};m.condition_join=join;m.term1=t1;m.term2=t2;out.push_back(m);_h2_parse_region(s,then_content.start,then_content.end,body,m.id,out,serial);
                if(has_else){_H2StatementModel e;e.id="h2_stmt_"+itos(serial++);e.parent_id=m.id;e.body=body;e.type="conditional_else";e.full_span={ep,else_end};e.content_span=else_content;out.push_back(e);_h2_parse_region(s,else_content.start,else_content.end,body,e.id,out,serial);}
            } else if (body.ends_with("_usercode")) {
                _h2_parse_region(s,then_content.start,then_content.end,body,parent_id,out,serial);
                if(has_else) _h2_parse_region(s,else_content.start,else_content.end,body,parent_id,out,serial);
            }
            i=full_end;continue;
        }
        if(_h2_keyword_at(s,i,end,"while")){
            int po=_h2_skip_ws_comments(s,i+5,end);if(po<end&&s[po]=='('){int pc=_h2_match(s,po,'(',')',end);if(pc>=0){String cond=s.substr(po+1,pc-po-1);String join;_H2ConditionTerm t1,t2;int b_start=_h2_skip_ws_comments(s,pc+1,end);int b_end=_h2_statement_end(s,b_start,end);auto b_content=_h2_statement_content(s,b_start,end);if((body.ends_with("_usercode")||!parent_id.is_empty())&&_h2_parse_condition(cond,join,t1,t2)){_H2StatementModel m;m.id="h2_stmt_"+itos(serial++);m.parent_id=parent_id;m.body=body;m.type="loop_while";m.full_span={i,b_end};m.content_span=b_content;m.property_span={po+1,pc};m.condition_join=join;m.term1=t1;m.term2=t2;out.push_back(m);_h2_parse_region(s,b_content.start,b_content.end,body,m.id,out,serial);}i=b_end;continue;}}
        }
        if(_h2_keyword_at(s,i,end,"for")){
            int po=_h2_skip_ws_comments(s,i+3,end);if(po<end&&s[po]=='('){int pc=_h2_match(s,po,'(',')',end);if(pc>=0){
                Vector<int> semis;int pd=0;for(int k=po+1;k<pc;k++){int nk=_h2_skip_string_comment(s,k,pc);if(nk!=k){k=nk-1;continue;}if(s[k]=='(')pd++;else if(s[k]==')')pd--;else if(s[k]==';'&&pd==0)semis.push_back(k);}
                int b_start=_h2_skip_ws_comments(s,pc+1,end);int b_end=_h2_statement_end(s,b_start,end);auto b_content=_h2_statement_content(s,b_start,end);
                if(semis.size()==2&&(body.ends_with("_usercode")||!parent_id.is_empty())){
                    String f_init=s.substr(po+1,semis[0]-(po+1)).strip_edges();
                    String f_cond=s.substr(semis[0]+1,semis[1]-(semis[0]+1)).strip_edges();
                    String f_step=s.substr(semis[1]+1,pc-(semis[1]+1)).strip_edges();
                    String join;_H2ConditionTerm t1,t2;
                    if(_h2_parse_condition(f_cond,join,t1,t2)){
                        _H2StatementModel m;m.id="h2_stmt_"+itos(serial++);m.parent_id=parent_id;m.body=body;m.type="loop_for";m.for_init=f_init;m.for_step=f_step;m.full_span={i,b_end};m.content_span=b_content;m.property_span={po+1,pc};m.condition_join=join;m.term1=t1;m.term2=t2;out.push_back(m);_h2_parse_region(s,b_content.start,b_content.end,body,m.id,out,serial);
                    }
                }
                i=b_end;continue;
            }}
        }
        if(_h2_keyword_at(s,i,end,"switch")){
            int po=_h2_skip_ws_comments(s,i+6,end);if(po<end&&s[po]=='('){int pc=_h2_match(s,po,'(',')',end);if(pc>=0){String expr=s.substr(po+1,pc-po-1).strip_edges();int bo=_h2_skip_ws_comments(s,pc+1,end);if(!expr.is_empty()&&bo<end&&s[bo]=='{'){int bc=_h2_match(s,bo,'{','}',end);if(bc>=0){_H2StatementModel m;m.id="h2_stmt_"+itos(serial++);m.parent_id=parent_id;m.body=body;m.type="conditional_switch";m.switch_expression=expr;m.full_span={i,bc+1};m.content_span={bo+1,bc};m.property_span={po+1,pc};out.push_back(m);_h2_parse_switch_cases(s,bo+1,bc,body,m.id,out,serial);i=bc+1;continue;}}}}
        }
        int se=_h2_statement_end(s,i,end);if(se<=i){i++;continue;}_H2StatementModel a;a.id="h2_stmt_"+itos(serial++);a.parent_id=parent_id;a.body=body;a.type="scalar_assign";a.full_span={i,se};a.content_span={i,se};if(!parent_id.is_empty()&&_h2_parse_scalar_assignment(s,i,se,a))out.push_back(a);else if(!parent_id.is_empty()){String stmt=s.substr(i,se-i).strip_edges();if(stmt=="return;"){a.type="return_statement";out.push_back(a);}}i=se;
    }
}

static Vector<_H2StatementModel> _h2_find_statement_models(const EDF6MissionACImporter::ImportResult &p_import) {
    Vector<_H2StatementModel> out;
    if (p_import.source_text.is_empty()) return out;
    int serial = 0;
    // Parse every source function. Root statements are emitted only when they are a
    // proven difficulty/online/retry condition or switch(GetDifficulty()), so normal
    // helper functions remain untouched. This matters for shipping helpers such as
    // CreateRush/SetupGenerator that own real difficulty branches outside *_usercode.
    for (const EDF6MissionACImporter::FunctionBlock &fb : p_import.functions) {
        _h2_parse_region(p_import.source_text, fb.body_span.start, fb.body_span.end, fb.name, String(), out, serial);
    }
    return out;
}

static String _h2_condition_term_serialized(const _H2ConditionTerm &t) {
    String lhs=t.source=="difficulty"?"GetDifficulty()":t.source=="online"?"IsOnlineMode()":t.source=="retry"?"IsRetry()":t.source=="player_soldier_type"?("GetPlayerSoldierType("+t.lhs+")"):t.source=="online_client"?"Online_IsClient()":t.source=="player_count"?"PlayerCount()":t.lhs;return lhs+" "+t.op+" "+t.value;
}

static String _h2_condition_serialized(const _H2StatementModel &m) {String x=_h2_condition_term_serialized(m.term1);if(m.term2.source!="none")x+=(m.condition_join=="or"?" || ":" && ")+_h2_condition_term_serialized(m.term2);return x;}

static const _H2StatementModel *_h2_deepest_container_for_span(const Vector<_H2StatementModel> &models, const String &body, int pos) {
    const _H2StatementModel *best=nullptr;int best_len=0x7fffffff;for(const auto &m:models){if(m.body!=body)continue;if(m.type!="conditional_if"&&m.type!="conditional_else"&&m.type!="switch_case"&&m.type!="loop_while"&&m.type!="loop_for")continue;if(pos>=m.content_span.start&&pos<m.content_span.end){int len=m.content_span.end-m.content_span.start;if(len<best_len){best=&m;best_len=len;}}}return best;
}

static bool _story_identifier_char(char32_t c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'; }
static bool _contains_story_identifier(const String &s, const String &id) {
    int from=0; while (true) { const int pos=s.find(id, from); if (pos < 0) return false; const int e=pos+id.length(); const bool left=pos>0 && _story_identifier_char(s[pos-1]); const bool right=e<s.length() && _story_identifier_char(s[e]); if (!left && !right) return true; from=pos+1; }
}
static bool _call_uses_story_handle(const EDF6MissionACImporter::Call &c, const String &id) {
    if (_contains_story_identifier(c.receiver, id) || _contains_story_identifier(c.assignment_target, id)) return true;
    for (const auto &a : c.args) if (_contains_story_identifier(a.text, id)) return true;
    return false;
}

EDF6MissionACImporter::SceneImportResult EDF6MissionACImporter::import_into_scene(const ImportResult &p_import, Node *p_scene_root) {
    SceneImportResult out;
    if (!p_import.valid) { out.error = p_import.error; return out; }
    if (!p_scene_root) { out.error = "No edited scene root is available."; return out; }

    String map_family;
    String weather = "fine";
    for (const Call &c : p_import.calls) {
        if (c.function == "Map" && c.args.size() >= 2) {
            const String path = _unquote(c.args[0].text);
            const String w = _unquote(c.args[1].text);
            if (!path.is_empty()) map_family = _map_family_from_path(path);
            if (!w.is_empty()) weather = w;
            break;
        }
    }

    EDF6MissionProject3D *project = memnew(EDF6MissionProject3D);
    project->set_name("EDF6 Imported Mission");
    project->set_mission_id("IMPORTED_" + p_import.source_path.get_base_dir().get_file() + "_" + p_import.source_path.get_file().get_basename());
    project->set_display_title("Imported " + p_import.source_path.get_file());
    project->set_map_family(map_family);
    project->set_weather(weather);
    project->set_start_event_id("mission_start");
    project->set_source_mode("imported_lossless");
    project->set_source_ac_path(p_import.source_path);
    project->set_source_ac_sha256(p_import.source_sha256);
    p_scene_root->add_child(project);
    project->set_owner(p_scene_root);
    project->set_meta(SNAME("ac_import_format"), "edf6-mission-ac-source-backed-cpp-v1");
    project->set_meta(SNAME("ac_import_recognized_calls"), p_import.recognized_call_count);
    project->set_meta(SNAME("ac_import_raw_calls"), p_import.raw_call_count);

    Node3D *entities_root = memnew(Node3D); entities_root->set_name("Entities"); project->add_child(entities_root); entities_root->set_owner(p_scene_root);
    Node3D *routes_root = memnew(Node3D); routes_root->set_name("Routes"); project->add_child(routes_root); routes_root->set_owner(p_scene_root);
    Node3D *areas_root = memnew(Node3D); areas_root->set_name("Areas"); project->add_child(areas_root); areas_root->set_owner(p_scene_root);
    Node *events_root = memnew(Node); events_root->set_name("Event Graph"); project->add_child(events_root); events_root->set_owner(p_scene_root);

    // Player position belongs to paired RMPA; create a source-bound placeholder until RMPA pairing applies its transform.
    const Call *player_call = nullptr;
    for (const Call &c : p_import.calls) if (c.function == "CreatePlayer" || c.function == "CreatePlayer_NoWeapon") { player_call = &c; break; }
    if (player_call) {
        EDF6MissionPlayerStart3D *player = memnew(EDF6MissionPlayerStart3D);
        player->set_name("Player Start (RMPA pending)");
        if (!player_call->args.is_empty()) {
            const String n = _unquote(player_call->args[0].text);
            if (!n.is_empty()) player->set_rmpa_name(n);
        }
        player->set_create_function(player_call->function);
        Vector<String> names; Vector<int> indices; names.push_back("rmpa_name"); indices.push_back(0); names.push_back("create_function"); indices.push_back(-3);
        player->set_source_binding_json(binding_json(make_call_binding(*player_call, names, indices)));
        project->add_child(player); player->set_owner(p_scene_root);
    }

    Vector<String> entity_call_ids;
    Vector<String> entity_ids;
    for (const Call &c : p_import.calls) {
        if (c.classification != "entity") continue;
        EDF6MissionEntity3D *node = memnew(EDF6MissionEntity3D);
        node->set_entity_type(c.semantic_type);
        String name;
        String resource;
        String secondary;
        String area;
        String route;
        int count = 1;
        float radius = 0.0f;
        float hp = 1.0f;
        float secondary_hp = 1.0f;
        float lifetime = 30.0f;
        bool active = false;
        float spawn_delay = 0.0f;
        float route_distance = 0.0f;
        String parent_entity_ref;
        String part_group_expression = "0";
        String part_index_expression = "0";
        Vector<String> prop_names;
        Vector<int> prop_indices;
        for (int a = 0; a < c.arg_names.size() && a < c.args.size(); a++) {
            const String argn = c.arg_names[a];
            const String txt = c.args[a].text;
            if (argn == "name") { name = _unquote(txt); prop_names.push_back("rmpa_name"); prop_indices.push_back(a); }
            else if (argn == "resource") { resource = _unquote(txt); prop_names.push_back("resource_path"); prop_indices.push_back(a); }
            else if (argn == "secondary_resource") { secondary = _unquote(txt); prop_names.push_back("secondary_resource_path"); prop_indices.push_back(a); }
            else if (argn == "count") { count = _parse_int(txt, count); prop_names.push_back("count"); prop_indices.push_back(a); }
            else if (argn == "radius") { radius = _parse_float(txt, radius); prop_names.push_back("radius"); prop_indices.push_back(a); }
            else if (argn == "hp_scale") { hp = _parse_float(txt, hp); prop_names.push_back("hp_scale"); prop_indices.push_back(a); }
            else if (argn == "secondary_hp_scale") { secondary_hp = _parse_float(txt, secondary_hp); prop_names.push_back("secondary_hp_scale"); prop_indices.push_back(a); }
            else if (argn == "lifetime") { lifetime = _parse_float(txt, lifetime); prop_names.push_back("lifetime"); prop_indices.push_back(a); }
            else if (argn == "active") { active = _parse_bool(txt, active); prop_names.push_back("active"); prop_indices.push_back(a); }
            else if (argn == "area") { area = _unquote(txt); prop_names.push_back("area_id"); prop_indices.push_back(a); }
            else if (argn == "route") { route = _unquote(txt); prop_names.push_back("route_id"); prop_indices.push_back(a); }
            else if (argn == "spawn_delay") { spawn_delay = _parse_float(txt, spawn_delay); prop_names.push_back("spawn_delay"); prop_indices.push_back(a); }
            else if (argn == "native_arg5") { node->set_special_spawn_native_arg5_expression(txt.strip_edges()); prop_names.push_back("special_spawn_native_arg5_expression"); prop_indices.push_back(a); }
            else if (argn == "route_distance") { route_distance = _parse_float(txt, route_distance); prop_names.push_back("route_distance"); prop_indices.push_back(a); }
            else if (argn == "part_group") { part_group_expression = txt.strip_edges(); prop_names.push_back("part_group_expression"); prop_indices.push_back(a); }
            else if (argn == "part_index") { part_index_expression = txt.strip_edges(); prop_names.push_back("part_index_expression"); prop_indices.push_back(a); }
            else if (argn == "story_point") { name = _unquote(txt); node->set_story_point_expression(txt.strip_edges()); prop_names.push_back("story_point_expression"); prop_indices.push_back(a); }
            else if (argn == "story_point2") { node->set_story_point2_expression(txt.strip_edges()); prop_names.push_back("story_point2_expression"); prop_indices.push_back(a); }
            else if (argn == "story_point3") { node->set_story_point3_expression(txt.strip_edges()); prop_names.push_back("story_point3_expression"); prop_indices.push_back(a); }
            else if (argn == "story_radius") { node->set_story_radius_expression(txt.strip_edges()); prop_names.push_back("story_radius_expression"); prop_indices.push_back(a); }
            else if (argn == "story_leader_resource") { node->set_story_leader_resource_expression(txt.strip_edges()); prop_names.push_back("story_leader_resource_expression"); prop_indices.push_back(a); }
            else if (argn == "story_member_resource") { node->set_story_member_resource_expression(txt.strip_edges()); prop_names.push_back("story_member_resource_expression"); prop_indices.push_back(a); }
            else if (argn == "story_member_count") { node->set_story_member_count_expression(txt.strip_edges()); prop_names.push_back("story_member_count_expression"); prop_indices.push_back(a); }
            else if (argn == "story_level") { node->set_story_level_expression(txt.strip_edges()); prop_names.push_back("story_level_expression"); prop_indices.push_back(a); }
            else if (argn == "story_auto_follow") { node->set_story_auto_follow_expression(txt.strip_edges()); prop_names.push_back("story_auto_follow_expression"); prop_indices.push_back(a); }
        }
        if (c.semantic_type == "story_npc" || c.semantic_type == "story_followers") node->set_story_helper(c.function);
        if (c.semantic_type == "enemy_spawn" && c.args.size() == 5) {
            node->set_special_spawn_location_expression(c.args[0].text.strip_edges()); node->set_special_spawn_primary_resource_expression(c.args[1].text.strip_edges()); node->set_special_spawn_primary_level_expression(c.args[2].text.strip_edges()); node->set_special_spawn_active_expression(c.args[3].text.strip_edges()); node->set_special_spawn_native_arg5_expression(c.args[4].text.strip_edges());
            prop_names.clear(); prop_indices.clear(); const char *pp[] = { "special_spawn_location_expression", "special_spawn_primary_resource_expression", "special_spawn_primary_level_expression", "special_spawn_active_expression", "special_spawn_native_arg5_expression" }; for (int z = 0; z < 5; z++) { prop_names.push_back(pp[z]); prop_indices.push_back(z); }
        } else if (c.semantic_type == "enemy2" && c.args.size() >= 4) {
            node->set_special_spawn_location_expression(c.args[0].text.strip_edges()); node->set_special_spawn_primary_resource_expression(c.args[1].text.strip_edges()); node->set_special_spawn_primary_level_expression(c.args[2].text.strip_edges()); node->set_special_spawn_active_expression(c.args[3].text.strip_edges());
            prop_names.clear(); prop_indices.clear(); const char *pp[] = { "special_spawn_location_expression", "special_spawn_primary_resource_expression", "special_spawn_primary_level_expression", "special_spawn_active_expression" }; for (int z = 0; z < 4; z++) { prop_names.push_back(pp[z]); prop_indices.push_back(z); }
        } else if (c.semantic_type == "enemy_squad" && c.args.size() >= 8) {
            node->set_special_spawn_location_expression(c.args[0].text.strip_edges()); node->set_special_spawn_radius_expression(c.args[1].text.strip_edges()); node->set_special_spawn_primary_resource_expression(c.args[2].text.strip_edges()); node->set_special_spawn_primary_level_expression(c.args[3].text.strip_edges()); node->set_special_spawn_secondary_resource_expression(c.args[4].text.strip_edges()); node->set_special_spawn_count_expression(c.args[5].text.strip_edges()); node->set_special_spawn_secondary_level_expression(c.args[6].text.strip_edges()); node->set_special_spawn_active_expression(c.args[7].text.strip_edges());
            prop_names.clear(); prop_indices.clear(); const char *pp[] = { "special_spawn_location_expression", "special_spawn_radius_expression", "special_spawn_primary_resource_expression", "special_spawn_primary_level_expression", "special_spawn_secondary_resource_expression", "special_spawn_count_expression", "special_spawn_secondary_level_expression", "special_spawn_active_expression" }; for (int z = 0; z < 8; z++) { prop_names.push_back(pp[z]); prop_indices.push_back(z); }
        } else if (c.semantic_type == "flying_enemy_squad_area" && c.args.size() >= 7) {
            node->set_special_spawn_location_expression(c.args[0].text.strip_edges()); node->set_special_spawn_primary_resource_expression(c.args[1].text.strip_edges()); node->set_special_spawn_primary_level_expression(c.args[2].text.strip_edges()); node->set_special_spawn_secondary_resource_expression(c.args[3].text.strip_edges()); node->set_special_spawn_count_expression(c.args[4].text.strip_edges()); node->set_special_spawn_secondary_level_expression(c.args[5].text.strip_edges()); node->set_special_spawn_active_expression(c.args[6].text.strip_edges());
            prop_names.clear(); prop_indices.clear(); const char *pp[] = { "special_spawn_location_expression", "special_spawn_primary_resource_expression", "special_spawn_primary_level_expression", "special_spawn_secondary_resource_expression", "special_spawn_count_expression", "special_spawn_secondary_level_expression", "special_spawn_active_expression" }; for (int z = 0; z < 7; z++) { prop_names.push_back(pp[z]); prop_indices.push_back(z); }
        } else if (c.semantic_type == "mob_path" && c.args.size() >= 4) {
            node->set_special_spawn_location_expression(c.args[0].text.strip_edges()); node->set_special_spawn_count_expression(c.args[1].text.strip_edges()); node->set_special_spawn_delay_expression(c.args[2].text.strip_edges()); node->set_special_spawn_lifetime_expression(c.args[3].text.strip_edges());
            prop_names.clear(); prop_indices.clear(); const char *pp[] = { "special_spawn_location_expression", "special_spawn_count_expression", "special_spawn_delay_expression", "special_spawn_lifetime_expression" }; for (int z = 0; z < 4; z++) { prop_names.push_back(pp[z]); prop_indices.push_back(z); }
        }
        else if ((c.semantic_type == "transporter" || c.semantic_type == "friend_transporter") && c.args.size() >= 6) {
            node->set_transporter_start_expression(c.args[0].text.strip_edges()); node->set_transporter_drop_expression(c.args[1].text.strip_edges()); node->set_transporter_resource_expression(c.args[2].text.strip_edges()); node->set_transporter_aux_expression(c.args[3].text.strip_edges()); node->set_transporter_payload_expression(c.args[4].text.strip_edges()); node->set_transporter_level_expression(c.args[5].text.strip_edges());
            prop_names.clear(); prop_indices.clear(); const char *pp[] = { "transporter_start_expression", "transporter_drop_expression", "transporter_resource_expression", "transporter_aux_expression", "transporter_payload_expression", "transporter_level_expression" }; for (int z = 0; z < 6; z++) { prop_names.push_back(pp[z]); prop_indices.push_back(z); }
        }
        const String fallback_id = c.semantic_type + "_" + c.id;
        const String entity_id = c.assignment_target.is_empty() ? (_slug(name) + "_" + c.id) : c.assignment_target;
        node->set_entity_id(entity_id.is_empty() ? fallback_id : entity_id);
        if (!name.is_empty()) node->set_rmpa_name(name);
        if (!resource.is_empty()) node->set_resource_path(resource);
        else if (c.semantic_type == "mob_path" || c.semantic_type == "parts_object" || c.semantic_type == "transporter" || c.semantic_type == "friend_transporter" || c.semantic_type == "story_npc" || c.semantic_type == "story_followers") node->set_resource_path(String());
        if (c.semantic_type == "parts_object" || c.semantic_type == "transporter" || c.semantic_type == "friend_transporter") node->set_rmpa_name(String());
        node->set_secondary_resource_path(secondary);
        node->set_count(count);
        node->set_radius(radius);
        node->set_hp_scale(hp);
        node->set_secondary_hp_scale(secondary_hp);
        node->set_lifetime(lifetime);
        node->set_active(active);
        node->set_area_id(area);
        node->set_route_id(route);
        node->set_spawn_delay(spawn_delay);
        node->set_route_distance(route_distance);
        if (c.semantic_type == "parts_object") {
            parent_entity_ref = c.receiver.strip_edges();
            node->set_parent_entity_ref(parent_entity_ref);
            node->set_part_group_expression(part_group_expression);
            node->set_part_index_expression(part_index_expression);
            prop_names.push_back("parent_entity_ref"); prop_indices.push_back(-1);
        }
        node->set_source_binding_json(binding_json(make_call_binding(c, prop_names, prop_indices)));
        node->set_name(_node_name_for_entity(name, node->get_entity_id()) + " (RMPA pending)");
        entities_root->add_child(node); node->set_owner(p_scene_root);
        entity_call_ids.push_back(c.id); entity_ids.push_back(node->get_entity_id());
        out.entities++;
    }

    // R15H20: ASCOMMON story globals are mutable native slots, not aliases for a particular spawn call.
    // Materialize only slots actually referenced by parsed calls. Entity id equals native token so
    // imported source bindings remain lossless while compiler lowering can resolve a semantic handle.
    static const char *story_handles[] = { "g_sergent","g_sergent_follower1","g_sergent_follower2","g_sergent_follower3","g_colonel","g_colonel_follower1","g_colonel_follower2","g_colonel_follower3","g_colonel_follower4","g_lieutenant","g_lieutenant_follower1","g_lieutenant_follower2","g_lieutenant_follower3","g_lieutenant_follower4","g_professor","g_corporal" };
    for (const char *raw : story_handles) {
        const String h = raw; bool used=false; for (const Call &c : p_import.calls) if (_call_uses_story_handle(c, h)) { used=true; break; }
        if (!used || entity_ids.find(h) >= 0) continue;
        EDF6MissionEntity3D *node=memnew(EDF6MissionEntity3D); node->set_entity_type("story_handle"); node->set_entity_id(h); node->set_story_handle_expression(h); node->set_rmpa_name(String()); node->set_resource_path(String()); node->set_name("Story Handle " + h); entities_root->add_child(node); node->set_owner(p_scene_root); out.entities++; entity_call_ids.push_back("story_handle:"+h); entity_ids.push_back(h);
    }

    // R15H15: route-guide creation returns a first-class handle used by Delete().
    Vector<String> route_guide_result_ids;
    for (const Call &c : p_import.calls) {
        if (c.classification != "action" || (c.semantic_type != "route_guide_to_object" && c.semantic_type != "route_guide_to_area" && c.semantic_type != "route_guide_to_area_ex") || c.assignment_target.strip_edges().is_empty()) continue;
        const String rid=c.assignment_target.strip_edges(); if (route_guide_result_ids.find(rid)>=0 || entity_ids.find(rid)>=0) continue;
        EDF6MissionEntity3D *node=memnew(EDF6MissionEntity3D); node->set_entity_type("route_guide_handle"); node->set_entity_id(rid); node->set_rmpa_name(String()); node->set_resource_path(String()); node->set_name("Route Guide " + rid); entities_root->add_child(node); node->set_owner(p_scene_root); out.entities++; route_guide_result_ids.push_back(rid); entity_call_ids.push_back(c.id); entity_ids.push_back(rid);
    }

    // R15H38: ASCOMMON WhiteOutMessage/BlackOutMessage return StoryMessageWindow handles.
    Vector<String> story_window_ids;
    for (const Call &c : p_import.calls) {
        if (c.classification != "action" || c.semantic_type != "story_message_create" || c.assignment_target.strip_edges().is_empty()) continue;
        const String rid=c.assignment_target.strip_edges(); if(story_window_ids.find(rid)>=0 || entity_ids.find(rid)>=0) continue;
        EDF6MissionEntity3D *node=memnew(EDF6MissionEntity3D); node->set_entity_type("story_message_window"); node->set_entity_id(rid); node->set_rmpa_name(String()); node->set_resource_path(String()); node->set_name("Story Message Window " + rid); entities_root->add_child(node); node->set_owner(p_scene_root); out.entities++; story_window_ids.push_back(rid); entity_call_ids.push_back(c.id); entity_ids.push_back(rid);
    }

    // R15H28: UI-returning calls create typed UI handles. Dialog_Notification is
    // assignment-capable in shipping source even though the bare form is also common.
    Vector<String> ui_handle_ids;
    for (const Call &c : p_import.calls) {
        const bool producer = (c.semantic_type == "ui_create" || c.semantic_type == "dialog_notification");
        if (!producer || c.assignment_target.strip_edges().is_empty()) continue;
        const String rid=c.assignment_target.strip_edges(); if (ui_handle_ids.find(rid)>=0 || entity_ids.find(rid)>=0) continue;
        EDF6MissionEntity3D *node=memnew(EDF6MissionEntity3D); node->set_entity_type("ui_handle"); node->set_entity_id(rid); node->set_rmpa_name(String()); node->set_resource_path(String()); node->set_name("UI Handle " + rid); entities_root->add_child(node); node->set_owner(p_scene_root); out.entities++; ui_handle_ids.push_back(rid); entity_call_ids.push_back(c.id); entity_ids.push_back(rid);
    }
    // Imported UI consumers can legally reference handles whose producer is in a
    // commented/outer source region; preserve those as typed native handles too.
    for (const Call &c : p_import.calls) {
        if (c.semantic_type != "ui_close" && c.semantic_type != "ui_wait_fade" && c.semantic_type != "ui_fade_control" && c.semantic_type != "ui_wait_close") continue;
        String rid; if(!c.receiver.strip_edges().is_empty()) rid=c.receiver.strip_edges(); else { if(c.args.is_empty()) continue; rid=c.args[0].text.strip_edges(); }
        if (rid.is_empty() || ui_handle_ids.find(rid)>=0 || entity_ids.find(rid)>=0) continue;
        EDF6MissionEntity3D *node=memnew(EDF6MissionEntity3D); node->set_entity_type("ui_handle"); node->set_entity_id(rid); node->set_rmpa_name(String()); node->set_resource_path(String()); node->set_name("UI Handle " + rid); entities_root->add_child(node); node->set_owner(p_scene_root); out.entities++; ui_handle_ids.push_back(rid); entity_call_ids.push_back("ui_handle:"+rid); entity_ids.push_back(rid);
    }

    // R15H7: SetDropBoatCrew returns a first-class handle used by later factors/AI.
    // Materialize one derived handle node per assignment target before action import.
    Vector<String> dropboat_result_ids;
    for (const Call &c : p_import.calls) {
        if (c.classification != "action" || c.semantic_type != "dropboat_set_crew" || c.assignment_operator != "=" || c.assignment_target.strip_edges().is_empty()) continue;
        const String rid = c.assignment_target.strip_edges();
        if (dropboat_result_ids.find(rid) >= 0 || entity_ids.find(rid) >= 0) continue;
        EDF6MissionEntity3D *node = memnew(EDF6MissionEntity3D); node->set_entity_type("dropboat_crew"); node->set_entity_id(rid); node->set_rmpa_name(String()); node->set_resource_path(String()); node->set_name("DropBoat Crew " + rid); entities_root->add_child(node); node->set_owner(p_scene_root); out.entities++; dropboat_result_ids.push_back(rid); entity_call_ids.push_back(c.id); entity_ids.push_back(rid);
    }

    // R15H30/H36: Object-return native calls are first-class derived handles.
    // Special-native receiver returns always get a handle; InstantGenerateEnemy_Area/EX
    // materialize one only when shipping source actually assigns the returned Object.
    Vector<String> special_native_result_ids;
    for (const Call &c : p_import.calls) {
        if (c.classification != "action" || (c.semantic_type != "special_native_object_return" && c.semantic_type != "instant_generate_enemy_area" && c.semantic_type != "create_event_object" && !(c.semantic_type == "compound_helper_call" && c.function == "AnkerIncoming"))) continue;
        if ((c.semantic_type == "instant_generate_enemy_area" || (c.semantic_type == "compound_helper_call" && c.function == "AnkerIncoming")) && (c.assignment_operator != "=" || c.assignment_target.strip_edges().is_empty())) continue;
        const bool named_result = c.assignment_operator == "=" && !c.assignment_target.strip_edges().is_empty();
        const String rid = named_result ? c.assignment_target.strip_edges() : ("native_result_" + c.id);
        if (entity_ids.find(rid) < 0) {
            EDF6MissionEntity3D *node = memnew(EDF6MissionEntity3D); node->set_entity_type("special_native_object"); node->set_entity_id(rid); node->set_rmpa_name(String()); node->set_resource_path(String()); node->set_name("Native Object " + rid); entities_root->add_child(node); node->set_owner(p_scene_root); out.entities++; special_native_result_ids.push_back(rid);
        }
        entity_call_ids.push_back(c.id); entity_ids.push_back(rid);
    }

    Vector<EDF6MissionEvent *> event_nodes;
    Vector<String> event_bodies;
    Vector<String> source_event_ids;

    EDF6MissionEvent *start_event = memnew(EDF6MissionEvent);
    start_event->set_name("Mission Start");
    start_event->set_event_id("mission_start");
    start_event->set_display_name("Mission Start");
    start_event->set_event_type("sync");
    start_event->set_check_mode("and");
    start_event->set_editor_graph_position(Vector2(40, 80));
    Dictionary start_binding; start_binding["format"] = "edf6-mission-source-binding-v1"; start_binding["source_body"] = "Main_usercode";
    start_event->set_source_binding_json(binding_json(start_binding));
    events_root->add_child(start_event); start_event->set_owner(p_scene_root);
    event_nodes.push_back(start_event); event_bodies.push_back("Main_usercode"); source_event_ids.push_back(String()); out.events++;

    for (int i = 0; i < p_import.events.size(); i++) {
        const EventRegistration &er = p_import.events[i];
        EDF6MissionEvent *ev = memnew(EDF6MissionEvent);
        const String eid = _event_id_from_handler(er.handler.is_empty() ? er.id : er.handler);
        ev->set_event_id(eid);
        ev->set_name(_node_name_for_entity(er.display_name, eid));
        ev->set_display_name(er.display_name.is_empty() ? eid : er.display_name);
        ev->set_event_type(er.event_type.ends_with("ASYNC") ? "async" : "sync");
        ev->set_check_mode(er.check_mode.ends_with("OR") ? "or" : "and");
        ev->set_editor_graph_position(Vector2(360 + (i % 3) * 300, 80 + (i / 3) * 180));
        const Call *registration_call = _find_call_by_id(p_import.calls, er.event_call_id);
        Dictionary eb; eb["format"] = "edf6-mission-source-binding-v1"; eb["source_event_id"] = er.id; eb["source_body"] = er.handler + "_usercode";
        if (registration_call) { eb["source_call_id"] = registration_call->id; eb["source_start"] = registration_call->span.start; eb["source_end"] = registration_call->span.end; }
        ev->set_source_binding_json(binding_json(eb));
        events_root->add_child(ev); ev->set_owner(p_scene_root);
        event_nodes.push_back(ev); event_bodies.push_back(er.handler + "_usercode"); source_event_ids.push_back(er.id); out.events++;

        for (const String &factor_id : er.factor_call_ids) {
            const Call *fc = _find_call_by_id(p_import.calls, factor_id);
            if (!fc) continue;
            EDF6MissionFactor *factor = memnew(EDF6MissionFactor);
            factor->set_name(fc->semantic_type.is_empty() ? fc->function : fc->semantic_type);
            factor->set_factor_type(fc->semantic_type);
            Vector<String> pn; Vector<int> pi;
            if (fc->semantic_type == "wait" || fc->semantic_type == "wait_nc" || fc->semantic_type == "all_enemy_destroyed") {
                if (!fc->args.is_empty()) { factor->set_seconds(_parse_float(fc->args[0].text)); pn.push_back("seconds"); pi.push_back(0); }
            } else if (fc->semantic_type == "timer") {
                if (fc->args.size() >= 2) { factor->set_timer_id(_parse_int(fc->args[0].text)); factor->set_seconds(_parse_float(fc->args[1].text)); pn.push_back("timer_id"); pi.push_back(0); pn.push_back("seconds"); pi.push_back(1); }
            } else if (fc->semantic_type == "team_object_count") {
                if (fc->args.size() >= 2) { factor->set_team(_parse_team(fc->args[0].text)); factor->set_count(_parse_int(fc->args[1].text)); pn.push_back("team"); pi.push_back(0); pn.push_back("count"); pi.push_back(1); }
            } else if (fc->semantic_type == "area_team_object_count") {
                if (fc->args.size() >= 3) { factor->set_area_ref(_unquote(fc->args[0].text)); factor->set_team(_parse_team(fc->args[1].text)); factor->set_count(_parse_int(fc->args[2].text)); pn.push_back("area_ref"); pi.push_back(0); pn.push_back("team"); pi.push_back(1); pn.push_back("count"); pi.push_back(2); }
            } else if (fc->semantic_type == "team_encount" || fc->semantic_type == "team_not_encount") {
                if (!fc->args.is_empty()) { factor->set_team(_parse_team(fc->args[0].text)); pn.push_back("team"); pi.push_back(0); }
            } else if (fc->semantic_type == "flag_on" || fc->semantic_type == "flag_off") {
                if (!fc->args.is_empty()) { factor->set_flag_name(fc->args[0].text.strip_edges()); pn.push_back("flag_name"); pi.push_back(0); }
            } else if (fc->semantic_type == "player_area_in") {
                if (!fc->args.is_empty()) { factor->set_area_ref(_unquote(fc->args[0].text)); pn.push_back("area_ref"); pi.push_back(0); }
            } else if (fc->semantic_type == "object_durability") {
                if (fc->args.size() >= 2) { factor->set_target_ref(fc->args[0].text.strip_edges()); factor->set_number_value(_parse_float(fc->args[1].text)); pn.push_back("target_ref"); pi.push_back(0); pn.push_back("number_value"); pi.push_back(1); }
            } else if (fc->semantic_type == "generator_enemy_count") {
                if (!fc->args.is_empty()) { factor->set_generator_count_expression(fc->args[0].text.strip_edges()); pn.push_back("generator_count_expression"); pi.push_back(0); }
            } else if (fc->semantic_type == "wait_generator_end") {
                if (fc->args.size() >= 2) { factor->set_target_ref(fc->args[0].text.strip_edges()); factor->set_generator_slot_expression(fc->args[1].text.strip_edges()); pn.push_back("target_ref"); pi.push_back(0); pn.push_back("generator_slot_expression"); pi.push_back(1); }
            } else if (fc->semantic_type == "group_object_count") {
                if (fc->args.size() >= 2) { factor->set_group_ref(fc->args[0].text.strip_edges()); factor->set_group_count_expression(fc->args[1].text.strip_edges()); pn.push_back("group_ref"); pi.push_back(0); pn.push_back("group_count_expression"); pi.push_back(1); }
            } else if (fc->semantic_type == "group_object_encount") {
                if (!fc->args.is_empty()) { factor->set_group_ref(fc->args[0].text.strip_edges()); pn.push_back("group_ref"); pi.push_back(0); }
            } else if (fc->semantic_type == "group_object_distance" || fc->semantic_type == "group_object_durability") {
                if (fc->args.size() >= 2) { factor->set_group_ref(fc->args[0].text.strip_edges()); factor->set_group_value_expression(fc->args[1].text.strip_edges()); pn.push_back("group_ref"); pi.push_back(0); pn.push_back("group_value_expression"); pi.push_back(1); }
            } else if (fc->semantic_type == "difficulty_over_equ" || fc->semantic_type == "difficulty_less_equ") {
                if (!fc->args.is_empty()) { factor->set_difficulty(_parse_difficulty(fc->args[0].text)); pn.push_back("difficulty"); pi.push_back(0); }
            } else if (fc->semantic_type == "is_online_mode") {
                if (!fc->args.is_empty()) { factor->set_condition_value(_parse_bool(fc->args[0].text)); pn.push_back("condition_value"); pi.push_back(0); }
            } else if (fc->semantic_type == "team_big_object_count") {
                if (fc->args.size() >= 2) { factor->set_team(_parse_team(fc->args[0].text)); factor->set_count(_parse_int(fc->args[1].text)); pn.push_back("team"); pi.push_back(0); pn.push_back("count"); pi.push_back(1); }
            } else if (fc->semantic_type == "player_object_distance") {
                if (fc->args.size() >= 2) { factor->set_target_ref(fc->args[0].text.strip_edges()); factor->set_number_value(_parse_float(fc->args[1].text)); pn.push_back("target_ref"); pi.push_back(0); pn.push_back("number_value"); pi.push_back(1); }
            } else if (fc->semantic_type == "object_distance") {
                if (fc->args.size() >= 3) { factor->set_target_ref(fc->args[0].text.strip_edges()); factor->set_secondary_target_ref(fc->args[1].text.strip_edges()); factor->set_number_value(_parse_float(fc->args[2].text)); pn.push_back("target_ref"); pi.push_back(0); pn.push_back("secondary_target_ref"); pi.push_back(1); pn.push_back("number_value"); pi.push_back(2); }
            } else if (fc->semantic_type == "object_area_in") {
                if (fc->args.size() >= 2) { factor->set_target_ref(fc->args[0].text.strip_edges()); factor->set_area_ref(_unquote(fc->args[1].text)); pn.push_back("target_ref"); pi.push_back(0); pn.push_back("area_ref"); pi.push_back(1); }
            } else if (fc->semantic_type == "point_distance") {
                if (fc->args.size() >= 3) { factor->set_target_ref(fc->args[0].text.strip_edges()); factor->set_point_ref(_unquote(fc->args[1].text)); factor->set_number_value(_parse_float(fc->args[2].text)); pn.push_back("target_ref"); pi.push_back(0); pn.push_back("point_ref"); pi.push_back(1); pn.push_back("number_value"); pi.push_back(2); }
            } else if (fc->semantic_type == "object_parts_count") {
                if (fc->args.size() >= 3) { factor->set_target_ref(fc->args[0].text.strip_edges()); factor->set_parts_filter_expression(fc->args[1].text.strip_edges()); factor->set_parts_count_expression(fc->args[2].text.strip_edges()); pn.push_back("target_ref"); pi.push_back(0); pn.push_back("parts_filter_expression"); pi.push_back(1); pn.push_back("parts_count_expression"); pi.push_back(2); }
            } else if (fc->semantic_type == "jormungand_face_wait_phase3" || fc->semantic_type == "vehicle_weapon_ammo_empty") {
                if (!fc->args.is_empty()) { factor->set_target_ref(fc->args[0].text.strip_edges()); pn.push_back("target_ref"); pi.push_back(0); }
            } else if (fc->semantic_type == "object_resurrection") {
                if (!fc->args.is_empty()) { factor->set_resurrection_target_expression(fc->args[0].text.strip_edges()); pn.push_back("resurrection_target_expression"); pi.push_back(0); }
            } else if (fc->semantic_type == "player_area_in_meeting") {
                if (!fc->args.is_empty()) { factor->set_area_ref(_unquote(fc->args[0].text)); pn.push_back("area_ref"); pi.push_back(0); }
            } else if (fc->semantic_type.begins_with("object_") || fc->semantic_type.begins_with("ai_") || fc->semantic_type == "ride_vehicle") {
                if (!fc->args.is_empty()) { factor->set_target_ref(fc->args[0].text.strip_edges()); pn.push_back("target_ref"); pi.push_back(0); }
            }
            factor->set_source_binding_json(binding_json(make_call_binding(*fc, pn, pi)));
            ev->add_child(factor); factor->set_owner(p_scene_root); out.factors++;
        }
    }

    // R15H2: reconstruct first-class difficulty/online/retry conditional statements before
    // attaching ordinary semantic calls, so calls can retain their exact branch ownership.
    const Vector<_H2StatementModel> h2_models = _h2_find_statement_models(p_import);

    // Shipping missions occasionally place supported difficulty/online/retry logic in
    // ordinary helper functions rather than an Event *_usercode body. Imported Lossless
    // must still expose that logic as semantic nodes. A plain scene Node is sufficient as
    // an import-only scope container: generated compilation ignores project-level helper
    // scopes, while save/reopen and source-bound patch export recurse through them.
    Node *h2_helpers_root = nullptr;
    Vector<String> h2_helper_bodies;
    Vector<Node *> h2_helper_nodes;
    for (const _H2StatementModel &m : h2_models) {
        if (_find_event_for_body(event_nodes, event_bodies, m.body)) continue;
        if (h2_helper_bodies.find(m.body) >= 0) continue;
        if (!h2_helpers_root) {
            h2_helpers_root = memnew(Node);
            h2_helpers_root->set_name("Imported Conditional Helpers");
            project->add_child(h2_helpers_root);
            h2_helpers_root->set_owner(p_scene_root);
        }
        Node *helper = memnew(Node);
        helper->set_name("Helper " + m.body);
        h2_helpers_root->add_child(helper);
        helper->set_owner(p_scene_root);
        h2_helper_bodies.push_back(m.body);
        h2_helper_nodes.push_back(helper);
    }
    auto h2_base_owner_for_body = [&](const String &p_body) -> Node * {
        if (EDF6MissionEvent *event_owner = _find_event_for_body(event_nodes, event_bodies, p_body)) return event_owner;
        const int hi = h2_helper_bodies.find(p_body);
        return hi >= 0 ? h2_helper_nodes[hi] : nullptr;
    };

    // R15H3: the exact vehicle combat/tactics corpus contains three helper functions
    // outside Event *_usercode bodies. Expose those calls semantically instead of
    // silently leaving them as raw source. Reuse a conditional helper when the same
    // body is already represented by R15H2.
    Node *h3_vehicle_helpers_root = nullptr;
    Vector<String> h3_vehicle_helper_bodies;
    Vector<Node *> h3_vehicle_helper_nodes;
    for (const Call &vc : p_import.calls) {
        if (vc.classification != "action" || (vc.semantic_type != "vehicle_set_ai_attack" && vc.semantic_type != "vehicle_set_ai_tactics_mode")) continue;
        if (_find_event_for_body(event_nodes, event_bodies, vc.body)) continue;
        if (h2_helper_bodies.find(vc.body) >= 0 || h3_vehicle_helper_bodies.find(vc.body) >= 0) continue;
        if (!h3_vehicle_helpers_root) {
            h3_vehicle_helpers_root = memnew(Node);
            h3_vehicle_helpers_root->set_name("Imported Vehicle AI Helpers");
            project->add_child(h3_vehicle_helpers_root);
            h3_vehicle_helpers_root->set_owner(p_scene_root);
        }
        Node *helper = memnew(Node);
        helper->set_name("Vehicle Helper " + vc.body);
        h3_vehicle_helpers_root->add_child(helper);
        helper->set_owner(p_scene_root);
        h3_vehicle_helper_bodies.push_back(vc.body);
        h3_vehicle_helper_nodes.push_back(helper);
    }
    Node *h4_navigation_helpers_root = nullptr;
    Vector<String> h4_navigation_helper_bodies;
    Vector<Node *> h4_navigation_helper_nodes;
    for (const Call &nc : p_import.calls) {
        if (nc.classification != "action" || (nc.semantic_type != "set_ai_auto_follow" && nc.semantic_type != "set_ai_route_navigate" && nc.semantic_type != "set_ai_navmesh_cost_modifier_enable" && nc.semantic_type != "set_ai_navmesh_straight_mode")) continue;
        if (_find_event_for_body(event_nodes, event_bodies, nc.body)) continue;
        if (h2_helper_bodies.find(nc.body) >= 0 || h3_vehicle_helper_bodies.find(nc.body) >= 0 || h4_navigation_helper_bodies.find(nc.body) >= 0) continue;
        if (!h4_navigation_helpers_root) {
            h4_navigation_helpers_root = memnew(Node);
            h4_navigation_helpers_root->set_name("Imported Navigation AI Helpers");
            project->add_child(h4_navigation_helpers_root);
            h4_navigation_helpers_root->set_owner(p_scene_root);
        }
        Node *helper = memnew(Node);
        helper->set_name("Navigation Helper " + nc.body);
        h4_navigation_helpers_root->add_child(helper);
        helper->set_owner(p_scene_root);
        h4_navigation_helper_bodies.push_back(nc.body);
        h4_navigation_helper_nodes.push_back(helper);
    }
    Node *h5_special_spawn_helpers_root = nullptr;
    Vector<String> h5_special_spawn_helper_bodies;
    Vector<Node *> h5_special_spawn_helper_nodes;
    for (const Call &sc : p_import.calls) {
        if (sc.classification != "entity" || (sc.semantic_type != "enemy_spawn" && sc.semantic_type != "enemy2" && sc.semantic_type != "enemy_squad" && sc.semantic_type != "flying_enemy_squad_area" && sc.semantic_type != "mob_path")) continue;
        if (_find_event_for_body(event_nodes, event_bodies, sc.body)) continue;
        if (h2_helper_bodies.find(sc.body) >= 0 || h3_vehicle_helper_bodies.find(sc.body) >= 0 || h4_navigation_helper_bodies.find(sc.body) >= 0 || h5_special_spawn_helper_bodies.find(sc.body) >= 0) continue;
        if (!h5_special_spawn_helpers_root) { h5_special_spawn_helpers_root = memnew(Node); h5_special_spawn_helpers_root->set_name("Imported Special Spawn Helpers"); project->add_child(h5_special_spawn_helpers_root); h5_special_spawn_helpers_root->set_owner(p_scene_root); }
        Node *helper = memnew(Node); helper->set_name("Special Spawn Helper " + sc.body); h5_special_spawn_helpers_root->add_child(helper); helper->set_owner(p_scene_root); h5_special_spawn_helper_bodies.push_back(sc.body); h5_special_spawn_helper_nodes.push_back(helper);
    }
    auto semantic_base_owner_for_body = [&](const String &p_body) -> Node * {
        if (Node *h2 = h2_base_owner_for_body(p_body)) return h2;
        const int vi = h3_vehicle_helper_bodies.find(p_body); if (vi >= 0) return h3_vehicle_helper_nodes[vi];
        const int ni = h4_navigation_helper_bodies.find(p_body); if (ni >= 0) return h4_navigation_helper_nodes[ni];
        const int si = h5_special_spawn_helper_bodies.find(p_body); return si >= 0 ? h5_special_spawn_helper_nodes[si] : nullptr;
    };

    Vector<String> h2_statement_ids;
    Vector<EDF6MissionAction *> h2_statement_nodes;
    for (const _H2StatementModel &m : h2_models) {
        Node *node_owner = h2_base_owner_for_body(m.body);
        if (!node_owner) continue;
        if (!m.parent_id.is_empty()) {
            const int pi = h2_statement_ids.find(m.parent_id);
            if (pi < 0) continue;
            node_owner = h2_statement_nodes[pi];
        }
        EDF6MissionAction *a = memnew(EDF6MissionAction);
        a->set_statement_id(m.id);
        a->set_action_type(m.type);
        a->set_name(m.type + " " + m.id);
        Dictionary binding;
        binding["format"] = "edf6-mission-source-binding-v1";
        binding["source_body"] = m.body;
        binding["source_start"] = m.full_span.start;
        binding["source_end"] = m.full_span.end;
        Dictionary props;
        if (m.type == "conditional_if" || m.type == "loop_while" || m.type == "loop_for") {
            a->set_condition_join(m.condition_join);
            a->set_condition_term1_source(m.term1.source);
            a->set_condition_term1_lhs_expression(m.term1.lhs);
            a->set_condition_term1_operator(m.term1.op);
            a->set_condition_term1_value(m.term1.value);
            a->set_condition_term2_source(m.term2.source.is_empty() ? "none" : m.term2.source);
            a->set_condition_term2_lhs_expression(m.term2.lhs);
            a->set_condition_term2_operator(m.term2.op.is_empty() ? "==" : m.term2.op);
            a->set_condition_term2_value(m.term2.value);
            if (m.type == "loop_for") {
                a->set_for_init_expression(m.for_init);
                a->set_for_step_expression(m.for_step);
            }
            Dictionary cb; cb["source_start"] = m.property_span.start; cb["source_end"] = m.property_span.end; cb["original_text"] = p_import.source_text.substr(m.property_span.start, m.property_span.end - m.property_span.start); props["condition_serialized"] = cb;
        } else if (m.type == "conditional_switch") {
            a->set_switch_expression(m.switch_expression.is_empty() ? String("GetDifficulty()") : m.switch_expression);
            Dictionary sb; sb["source_start"] = m.property_span.start; sb["source_end"] = m.property_span.end; sb["original_text"] = p_import.source_text.substr(m.property_span.start, m.property_span.end - m.property_span.start); props["switch_expression"] = sb;
        } else if (m.type == "switch_case") {
            a->set_case_expression(m.case_expression);
            a->set_case_fallthrough(m.case_fallthrough);
            if (m.case_expression != "default") {
                int cs = m.property_span.start, ce = m.property_span.end;
                while (cs < ce && _h2_ws(p_import.source_text[cs])) cs++;
                while (ce > cs && _h2_ws(p_import.source_text[ce - 1])) ce--;
                Dictionary cb; cb["source_start"] = cs; cb["source_end"] = ce; cb["original_text"] = p_import.source_text.substr(cs, ce - cs); props["case_expression"] = cb;
            }
            int break_start = -1, break_end = -1;
            int depth = 0;
            for (int bi = m.content_span.start; bi < m.content_span.end; bi++) {
                const int bn = _h2_skip_string_comment(p_import.source_text, bi, m.content_span.end); if (bn != bi) { bi = bn - 1; continue; }
                if (p_import.source_text[bi] == '{') depth++; else if (p_import.source_text[bi] == '}') depth--;
                else if (depth == 0 && _h2_keyword_at(p_import.source_text, bi, m.content_span.end, "break")) {
                    int q = _h2_skip_ws_comments(p_import.source_text, bi + 5, m.content_span.end);
                    if (q < m.content_span.end && p_import.source_text[q] == ';') { break_start = bi; break_end = q + 1; break; }
                }
            }
            Dictionary fb;
            if (break_start >= 0) { fb["source_start"] = break_start; fb["source_end"] = break_end; fb["original_text"] = p_import.source_text.substr(break_start, break_end - break_start); }
            else { fb["source_start"] = m.content_span.end; fb["source_end"] = m.content_span.end; fb["original_text"] = ""; }
            props["case_fallthrough"] = fb;
        } else if (m.type == "scalar_assign") {
            a->set_assignment_declaration_type(m.assignment_declaration_type);
            a->set_assignment_target(m.assignment_target);
            a->set_assignment_operator(m.assignment_operator);
            a->set_assignment_expression(m.assignment_expression);
            { Dictionary b; if (!m.assignment_declaration_type.is_empty() && m.assignment_declaration_span.end > m.assignment_declaration_span.start) { b["source_start"] = m.assignment_declaration_span.start; b["source_end"] = m.assignment_declaration_span.end; b["original_text"] = p_import.source_text.substr(m.assignment_declaration_span.start, m.assignment_declaration_span.end - m.assignment_declaration_span.start); } else { b["source_start"] = m.assignment_target_span.start; b["source_end"] = m.assignment_target_span.start; b["original_text"] = ""; } props["assignment_declaration_type"] = b; }
            Dictionary tb; tb["source_start"] = m.assignment_target_span.start; tb["source_end"] = m.assignment_target_span.end; tb["original_text"] = p_import.source_text.substr(m.assignment_target_span.start, m.assignment_target_span.end - m.assignment_target_span.start); props["assignment_target"] = tb;
            Dictionary ob; ob["source_start"] = m.assignment_operator_span.start; ob["source_end"] = m.assignment_operator_span.end; ob["original_text"] = p_import.source_text.substr(m.assignment_operator_span.start, m.assignment_operator_span.end - m.assignment_operator_span.start); props["assignment_operator"] = ob;
            Dictionary eb; eb["source_start"] = m.assignment_expression_span.start; eb["source_end"] = m.assignment_expression_span.end; eb["original_text"] = p_import.source_text.substr(m.assignment_expression_span.start, m.assignment_expression_span.end - m.assignment_expression_span.start); props["assignment_expression"] = eb;
        }
        if (!props.is_empty()) binding["property_bindings"] = props;
        a->set_source_binding_json(binding_json(binding));
        node_owner->add_child(a); a->set_owner(p_scene_root); out.actions++;
        h2_statement_ids.push_back(m.id);
        h2_statement_nodes.push_back(a);
    }

    auto h2_owner_for_source = [&](Node *fallback, const String &body, int pos) -> Node * {
        const _H2StatementModel *container = _h2_deepest_container_for_span(h2_models, body, pos);
        if (!container) return fallback;
        const int ci = h2_statement_ids.find(container->id);
        return ci >= 0 ? static_cast<Node *>(h2_statement_nodes[ci]) : static_cast<Node *>(fallback);
    };

    // Reconstruct shipping AddGroupObjectBegin/End capture around recognized spawned entities.
    const Vector<_ObjectGroupCapture> object_group_captures = _find_object_group_captures(p_import.calls);

    // Build semantic actions from source bodies. Unknown calls stay represented only by project raw-call metadata.
    for (const Call &c : p_import.calls) {
        if (c.classification == "event_control_sync") continue; // derived exactly from Event Control targets
        if (c.classification == "action" && c.semantic_type == "event_control") {
            if (c.args.size() < 3 || c.args[2].text.strip_edges().to_lower() != "true") continue;
            const String state_expr = c.args[1].text.strip_edges();
            const int marker = state_expr.find("::__");
            const int data_pos = state_expr.find("_data.m_is_");
            if (marker < 0 || data_pos <= marker + 3) continue;
            const String hex_id = state_expr.substr(marker + 3, data_pos - (marker + 3)).to_lower();
            const String mode = state_expr.ends_with("m_is_pass") ? "pass" : (state_expr.ends_with("m_is_break") ? "break" : String());
            if (mode.is_empty()) continue;
            EDF6MissionEvent *source_event = _find_event_by_event_id(event_nodes, _event_id_from_handler(c.body));
            EDF6MissionEvent *target_event = _find_event_by_event_id(event_nodes, "event_" + hex_id);
            if (!source_event || !target_event) continue;
            EDF6MissionAction *a = memnew(EDF6MissionAction);
            a->set_name(mode == "pass" ? "Pass Event" : "Break Event"); a->set_action_type("event_control");
            a->set_event_control_target_ref(target_event->get_event_id()); a->set_event_control_mode(mode); a->set_event_control_state_expression(state_expr);
            Dictionary b; b["format"] = "edf6-mission-source-binding-v1"; b["source_call_id"] = c.id; b["source_body"] = c.body; b["source_start"] = c.span.start; b["source_end"] = c.span.end;
            Dictionary props; _set_binding_property(props, "event_control_target_ref", c, 0); _set_binding_property(props, "event_control_state_expression", c, 1); b["property_bindings"] = props;
            a->set_source_binding_json(binding_json(b)); source_event->add_child(a); a->set_owner(p_scene_root); out.actions++; continue;
        }
        Node *owner = semantic_base_owner_for_body(c.body);
        if (!owner) continue;
        if (c.classification == "entity") {
            int idx = entity_call_ids.find(c.id);
            if (idx >= 0) {
                EDF6MissionAction *a = memnew(EDF6MissionAction);
                a->set_name("Spawn " + entity_ids[idx]);
                a->set_action_type("spawn_entity");
                a->set_entity_ref(entity_ids[idx]);
                Dictionary b; b["format"] = "edf6-mission-source-binding-v1"; b["source_call_id"] = c.id; b["source_body"] = c.body; b["source_start"] = c.span.start; b["source_end"] = c.span.end;
                const _ObjectGroupCapture *cap = _capture_for_call(object_group_captures, c);
                if (cap) {
                    a->set_object_group_ref(cap->group_ref);
                    const bool first = cap->first_entity_call_id == c.id;
                    a->set_object_group_mode(first ? cap->mode : "append");
                    a->set_object_group_begin_expression(cap->begin_expression);
                    if (first) {
                        Dictionary props;
                        Dictionary gb; gb["source_start"] = cap->group_span.start; gb["source_end"] = cap->group_span.end; gb["original_text"] = cap->group_ref; props["object_group_ref"] = gb;
                        Dictionary mb; mb["source_start"] = cap->operator_span.start; mb["source_end"] = cap->operator_span.end; mb["original_text"] = cap->mode == "replace" ? "=" : "+="; props["object_group_mode"] = mb;
                        if (!cap->begin_expression.is_empty()) { Dictionary eb; eb["source_start"] = cap->begin_expression_span.start; eb["source_end"] = cap->begin_expression_span.end; eb["original_text"] = cap->begin_expression; props["object_group_begin_expression"] = eb; }
                        b["property_bindings"] = props;
                    }
                }
                a->set_source_binding_json(binding_json(b));
                Node *semantic_owner = h2_owner_for_source(owner, c.body, c.statement_span.start);
                semantic_owner->add_child(a); a->set_owner(p_scene_root); out.actions++;
            }
            continue;
        }
        if (c.classification != "action") continue;
        EDF6MissionAction *a = memnew(EDF6MissionAction);
        a->set_name(c.semantic_type);
        a->set_action_type(c.semantic_type);
        Vector<String> pn; Vector<int> pi;
        const Call *extra_binding_call = nullptr; String extra_binding_prop; int extra_binding_arg = -999;
        auto bind_one = [&](const String &prop, int arg) { if ((arg == -1 && !c.receiver.is_empty()) || (arg >= 0 && arg < c.args.size())) { pn.push_back(prop); pi.push_back(arg); } };
        auto bind_receiver_or_first_target = [&](int &r_base_arg) -> bool {
            // A mapped chain parent is stronger evidence than the scanner's textual receiver:
            // receiver-return calls such as ring.CreateParts(...).SetEncountReportRadius()
            // otherwise incorrectly bind the chained method back to ring.
            if (!c.chain_parent_call_id.is_empty()) {
                const int parent_entity = _find_chain_entity_index(p_import.calls, entity_call_ids, c.chain_parent_call_id);
                if (parent_entity >= 0) { a->set_target_ref(entity_ids[parent_entity]); r_base_arg = 0; return true; }
            }
            if (!c.receiver.is_empty()) { a->set_target_ref(c.receiver); if (c.chain_parent_call_id.is_empty()) bind_one("target_ref", -1); r_base_arg = 0; return true; }
            if (!c.args.is_empty()) { a->set_target_ref(c.args[0].text.strip_edges()); bind_one("target_ref", 0); r_base_arg = 1; return true; }
            return false;
        };
        if (c.semantic_type == "player_cancel_subweapon") {
            const Call *parent = c.chain_parent_call_id.is_empty() ? nullptr : _find_call_by_id(p_import.calls, c.chain_parent_call_id);
            String mode; int index=0;
            if (!c.receiver.is_empty() && _parse_player_object_ref(c.receiver,mode,index)) { a->set_primary_object_ref_mode(mode); a->set_primary_player_index(index); bind_one("target_ref",-1); }
            else if (parent && parent->function=="GetPlayerObject" && parent->args.size()==1 && _parse_player_object_ref("GetPlayerObject("+parent->args[0].text+")",mode,index)) { a->set_primary_object_ref_mode(mode); a->set_primary_player_index(index); extra_binding_call=parent; extra_binding_prop="primary_player_index"; extra_binding_arg=0; }
        }
        else if (c.semantic_type == "wait") { if (!c.args.is_empty()) a->set_number_value(_parse_float(c.args[0].text)); bind_one("number_value", 0); }
        else if (c.semantic_type == "bgm" || c.semantic_type == "voice" || c.semantic_type == "dialog_message" || c.semantic_type == "play_se") { if (!c.args.is_empty()) a->set_text_value(_unquote(c.args[0].text)); bind_one("text_value", 0); }
        else if (c.semantic_type == "stop_bgm") { if (!c.args.is_empty()) a->set_number_value(_parse_float(c.args[0].text)); bind_one("number_value", 0); }
        else if (c.semantic_type == "crossfade_bgm") { if (c.args.size() >= 2) { a->set_text_value(_unquote(c.args[0].text)); a->set_number_value(_parse_float(c.args[1].text)); bind_one("text_value",0); bind_one("number_value",1); } }
        else if (c.semantic_type == "bgm2") { if (c.args.size() >= 3) { a->set_text_value(_unquote(c.args[0].text)); a->set_number_value(_parse_float(c.args[1].text)); a->set_number_value2(_parse_float(c.args[2].text)); bind_one("text_value",0); bind_one("number_value",1); bind_one("number_value2",2); } }
        else if (c.semantic_type == "talk_single") { if (c.args.size() >= 4) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_text_value(_unquote(c.args[1].text)); a->set_text_value2(_unquote(c.args[2].text)); a->set_number_value(_parse_float(c.args[3].text)); bind_one("target_ref",0); bind_one("text_value",1); bind_one("text_value2",2); bind_one("number_value",3); } }
        else if (c.semantic_type == "talk_single_soldier") { if (c.args.size() >= 4) { a->set_int_value(_parse_int(c.args[0].text)); a->set_text_value(_unquote(c.args[1].text)); a->set_text_value2(_unquote(c.args[2].text)); a->set_number_value(_parse_float(c.args[3].text)); bind_one("int_value",0); bind_one("text_value",1); bind_one("text_value2",2); bind_one("number_value",3); } }
        else if (c.semantic_type == "talk_followers") { if (c.args.size() >= 6) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_int_value(_parse_int(c.args[1].text)); a->set_text_value(_unquote(c.args[2].text)); a->set_text_value2(_unquote(c.args[3].text)); a->set_number_value(_parse_float(c.args[4].text)); a->set_number_value2(_parse_float(c.args[5].text)); bind_one("target_ref",0); bind_one("int_value",1); bind_one("text_value",2); bind_one("text_value2",3); bind_one("number_value",4); bind_one("number_value2",5); } }
        else if (c.semantic_type == "talk_enemies") { if (c.args.size() >= 5) { a->set_int_value(_parse_int(c.args[0].text)); a->set_text_value(_unquote(c.args[1].text)); a->set_text_value2(_unquote(c.args[2].text)); a->set_number_value(_parse_float(c.args[3].text)); a->set_number_value2(_parse_float(c.args[4].text)); bind_one("int_value",0); bind_one("text_value",1); bind_one("text_value2",2); bind_one("number_value",3); bind_one("number_value2",4); } }
        else if (c.semantic_type == "object_action") { int base_arg=0; const bool receiver_style=!c.receiver.is_empty() || !c.chain_parent_call_id.is_empty(); a->set_object_action_call_style(receiver_style ? "receiver" : "global"); if (bind_receiver_or_first_target(base_arg) && c.args.size()>base_arg) { a->set_number_value(_parse_float(c.args[base_arg].text)); bind_one("number_value",base_arg); } }
        else if (c.semantic_type == "instant_generate_enemy_area") {
            a->set_generator_area_function(c.function);
            pn.push_back("generator_area_function"); pi.push_back(-3);
            const int need = c.function == "InstantGenerateEnemy_AreaEX" ? 10 : 6;
            if (c.args.size() >= need) {
                a->set_generator_area_ref(_unquote(c.args[0].text)); bind_one("generator_area_ref",0);
                a->set_generator_resource_path(_unquote(c.args[1].text)); bind_one("generator_resource_path",1);
                a->set_generator_count_expression(c.args[2].text.strip_edges()); bind_one("generator_count_expression",2);
                a->set_generator_level_expression(c.args[3].text.strip_edges()); bind_one("generator_level_expression",3);
                a->set_generator_unit_interval_expression(c.args[4].text.strip_edges()); bind_one("generator_unit_interval_expression",4);
                a->set_generator_encountered(_parse_bool(c.args[5].text)); bind_one("generator_encountered",5);
                if (c.function == "InstantGenerateEnemy_AreaEX") {
                    a->set_generator_area_ex_resource_path(_unquote(c.args[6].text)); bind_one("generator_area_ex_resource_path",6);
                    a->set_generator_area_ex_arg8_text(_unquote(c.args[7].text)); bind_one("generator_area_ex_arg8_text",7);
                    a->set_generator_area_ex_arg9_expression(c.args[8].text.strip_edges()); bind_one("generator_area_ex_arg9_expression",8);
                    a->set_generator_area_ex_arg10_text(_unquote(c.args[9].text)); bind_one("generator_area_ex_arg10_text",9);
                }
            }
            if (c.assignment_operator == "=" && !c.assignment_target.is_empty()) {
                a->set_entity_ref(c.assignment_target.strip_edges()); pn.push_back("entity_ref"); pi.push_back(-2);
            }
        }
        else if (c.semantic_type == "set_enemy_generator" || c.semantic_type == "set_instant_enemy_generator" || c.semantic_type == "cancel_enemy_generator") {
            const bool receiver_style = !c.receiver.is_empty() || !c.chain_parent_call_id.is_empty();
            a->set_generator_call_style(receiver_style ? "receiver" : "global");
            int base_arg = 0;
            if (receiver_style) {
                if (!c.receiver.is_empty()) { a->set_target_ref(c.receiver); if (c.chain_parent_call_id.is_empty()) bind_one("target_ref", -1); }
                else { const int parent_entity = _find_chain_entity_index(p_import.calls, entity_call_ids, c.chain_parent_call_id); if (parent_entity >= 0) a->set_target_ref(entity_ids[parent_entity]); }
            } else if (!c.args.is_empty()) { a->set_target_ref(c.args[0].text.strip_edges()); bind_one("target_ref", 0); base_arg = 1; }
            if (c.args.size() > base_arg) { a->set_generator_slot_expression(c.args[base_arg].text.strip_edges()); bind_one("generator_slot_expression", base_arg); }
            if (c.semantic_type == "cancel_enemy_generator") {
                // Shipping corpus currently proves receiver-only cancellation; preserve it exactly.
                a->set_generator_call_style("receiver");
            } else {
                const int need = c.semantic_type == "set_enemy_generator" ? 7 : 6;
                if (c.args.size() >= base_arg + need) {
                    a->set_generator_resource_path(_unquote(c.args[base_arg + 1].text));
                    a->set_generator_count_expression(c.args[base_arg + 2].text.strip_edges());
                    a->set_generator_level_expression(c.args[base_arg + 3].text.strip_edges());
                    a->set_generator_unit_interval_expression(c.args[base_arg + 4].text.strip_edges());
                    bind_one("generator_resource_path", base_arg + 1); bind_one("generator_count_expression", base_arg + 2); bind_one("generator_level_expression", base_arg + 3); bind_one("generator_unit_interval_expression", base_arg + 4);
                    if (c.semantic_type == "set_enemy_generator") { a->set_generator_wave_interval_expression(c.args[base_arg + 5].text.strip_edges()); a->set_generator_encountered(_parse_bool(c.args[base_arg + 6].text)); bind_one("generator_wave_interval_expression", base_arg + 5); bind_one("generator_encountered", base_arg + 6); }
                    else { a->set_generator_encountered(_parse_bool(c.args[base_arg + 5].text)); bind_one("generator_encountered", base_arg + 5); }
                }
            }
        }
        else if (c.semantic_type == "object_group_add_entity") {
            if (!c.receiver.is_empty() && !c.assignment_target.is_empty()) {
                a->set_target_ref(c.receiver); bind_one("target_ref", -1);
                a->set_object_group_ref(c.assignment_target);
                a->set_action_type(c.assignment_operator == "=" ? "object_group_set_entity" : "object_group_add_entity");
                Dictionary action_binding = make_call_binding(c, pn, pi);
                Dictionary props = action_binding.get("property_bindings", Dictionary());
                Dictionary gb; gb["source_start"] = c.assignment_target_span.start; gb["source_end"] = c.assignment_target_span.end; gb["original_text"] = c.assignment_target; props["object_group_ref"] = gb;
                Dictionary ob; ob["source_start"] = c.assignment_operator_span.start; ob["source_end"] = c.assignment_operator_span.end; ob["original_text"] = c.assignment_operator; props["action_type"] = ob;
                action_binding["property_bindings"] = props;
                a->set_source_binding_json(binding_json(action_binding));
                owner->add_child(a); a->set_owner(p_scene_root); out.actions++;
                continue;
            }
        }
        else if (c.semantic_type == "dropboat_set_crew" || c.semantic_type == "dropboat_set_auto_cruise" || c.semantic_type == "dropboat_drop") {
            const bool receiver_style = !c.receiver.is_empty() || !c.chain_parent_call_id.is_empty(); a->set_dropboat_call_style(receiver_style ? "receiver" : "global"); int base_arg = 0;
            if (bind_receiver_or_first_target(base_arg)) {
                if (c.semantic_type == "dropboat_set_crew" && c.args.size() >= base_arg + 6) {
                    a->set_dropboat_leader_resource_expression(c.args[base_arg+0].text.strip_edges()); a->set_dropboat_leader_level_expression(c.args[base_arg+1].text.strip_edges()); a->set_dropboat_member_resource_expression(c.args[base_arg+2].text.strip_edges()); a->set_dropboat_member_count_expression(c.args[base_arg+3].text.strip_edges()); a->set_dropboat_member_level_expression(c.args[base_arg+4].text.strip_edges()); a->set_dropboat_active_expression(c.args[base_arg+5].text.strip_edges());
                    bind_one("dropboat_leader_resource_expression",base_arg+0); bind_one("dropboat_leader_level_expression",base_arg+1); bind_one("dropboat_member_resource_expression",base_arg+2); bind_one("dropboat_member_count_expression",base_arg+3); bind_one("dropboat_member_level_expression",base_arg+4); bind_one("dropboat_active_expression",base_arg+5);
                    if (c.assignment_operator == "=" && !c.assignment_target.is_empty()) {
                        a->set_entity_ref(c.assignment_target.strip_edges());
                        pn.push_back("entity_ref"); pi.push_back(-2);
                    } else if (c.assignment_operator == "+=" && !c.assignment_target.is_empty()) {
                        a->set_object_group_ref(c.assignment_target.strip_edges());
                        a->set_object_group_mode("append");
                        pn.push_back("object_group_ref"); pi.push_back(-2);
                    }
                } else if (c.semantic_type == "dropboat_set_auto_cruise" && c.args.size() >= base_arg + 2) { a->set_dropboat_drop_point_expression(c.args[base_arg+0].text.strip_edges()); a->set_dropboat_distance_expression(c.args[base_arg+1].text.strip_edges()); bind_one("dropboat_drop_point_expression",base_arg+0); bind_one("dropboat_distance_expression",base_arg+1); }
            }
        }
        else if (c.semantic_type == "airstrike_object") {
            if (c.args.size() >= 4) { const String target=c.args[0].text.strip_edges(); a->set_airstrike_function(c.function == "AirStrike" ? "AirStrike" : "AirStrike2"); a->set_airstrike_target_expression(target); String pm; int pi=0; if (_parse_player_object_ref(target,pm,pi)) { a->set_primary_object_ref_mode(pm); a->set_primary_player_index(pi); } else { a->set_target_ref(target); a->set_primary_object_ref_mode("entity"); } a->set_airstrike_radius_expression(c.args[1].text.strip_edges()); a->set_airstrike_resource_path(_unquote(c.args[2].text)); a->set_airstrike_level_or_angle_expression(c.args[3].text.strip_edges()); bind_one("airstrike_target_expression",0); bind_one("airstrike_radius_expression",1); bind_one("airstrike_resource_path",2); bind_one("airstrike_level_or_angle_expression",3); }
        }
        else if (c.semantic_type == "airstrike_point") {
            if (c.args.size() >= 6) { a->set_airstrike_point_ref(_unquote(c.args[0].text)); a->set_airstrike_radius_expression(c.args[1].text.strip_edges()); a->set_airstrike_resource_path(_unquote(c.args[2].text)); a->set_airstrike_level_or_angle_expression(c.args[3].text.strip_edges()); a->set_airstrike_count_expression(c.args[4].text.strip_edges()); a->set_airstrike_interval_expression(c.args[5].text.strip_edges()); bind_one("airstrike_point_ref",0); bind_one("airstrike_radius_expression",1); bind_one("airstrike_resource_path",2); bind_one("airstrike_level_or_angle_expression",3); bind_one("airstrike_count_expression",4); bind_one("airstrike_interval_expression",5); }
        }
        else if (c.semantic_type == "set_auto_resurrection" || c.semantic_type == "set_auto_resurrection_squad" || c.semantic_type == "resurrection_squad") {
            const bool receiver_style = !c.receiver.is_empty() || !c.chain_parent_call_id.is_empty();
            a->set_resurrection_call_style(receiver_style ? "receiver" : "global");
            int base_arg = 0;
            if (bind_receiver_or_first_target(base_arg)) {
                if (c.semantic_type == "set_auto_resurrection" || c.semantic_type == "set_auto_resurrection_squad") {
                    if (c.args.size() > base_arg) { const String enabled = c.args[base_arg].text.strip_edges(); a->set_resurrection_enabled_expression(enabled); a->set_bool_value(_parse_bool(enabled)); bind_one("resurrection_enabled_expression", base_arg); }
                }
            }
        }
        else if (c.semantic_type == "resurrection_team_object") { if (!c.args.is_empty()) { a->set_team(_parse_team(c.args[0].text)); bind_one("team",0); } }
        else if (c.semantic_type == "event_light_native") {
            a->set_special_native_function(c.function);
            const bool global_wrapper = c.function.begins_with("EventLightTool_") && c.receiver.is_empty() && c.chain_parent_call_id.is_empty();
            a->set_special_native_call_style(global_wrapper ? "global_direct" : "receiver");
            pn.push_back("special_native_function"); pi.push_back(-3);
            const int argc = MIN(8, c.args.size());
            a->set_special_native_arg_count(argc);
            for (int si = 0; si < argc; si++) {
                const String v = c.args[si].text.strip_edges();
                if (si == 0) a->set_special_native_arg1_expression(v); else if (si == 1) a->set_special_native_arg2_expression(v);
                else if (si == 2) a->set_special_native_arg3_expression(v); else if (si == 3) a->set_special_native_arg4_expression(v);
                else if (si == 4) a->set_special_native_arg5_expression(v); else if (si == 5) a->set_special_native_arg6_expression(v);
                else if (si == 6) a->set_special_native_arg7_expression(v); else a->set_special_native_arg8_expression(v);
                bind_one("special_native_arg" + itos(si + 1) + "_expression", si);
            }
        }
        else if (c.semantic_type == "special_native_object_return" || c.semantic_type == "special_native_group_return") {
            a->set_special_native_function(c.function);
            a->set_special_native_call_style("receiver");
            pn.push_back("special_native_function"); pi.push_back(-3);
            int base = 0; bind_receiver_or_first_target(base);
            const int argc = MIN(8, c.args.size() - base);
            a->set_special_native_arg_count(MAX(0, argc));
            for (int si = 0; si < argc; si++) {
                const String v = c.args[base + si].text.strip_edges();
                if (si == 0) a->set_special_native_arg1_expression(v); else if (si == 1) a->set_special_native_arg2_expression(v);
                else if (si == 2) a->set_special_native_arg3_expression(v); else if (si == 3) a->set_special_native_arg4_expression(v);
                else if (si == 4) a->set_special_native_arg5_expression(v); else if (si == 5) a->set_special_native_arg6_expression(v);
                else if (si == 6) a->set_special_native_arg7_expression(v); else if (si == 7) a->set_special_native_arg8_expression(v);
                const String prop = "special_native_arg" + itos(si + 1) + "_expression"; pn.push_back(prop); pi.push_back(base + si);
            }
            if (c.semantic_type == "special_native_object_return") {
                const int ri = entity_call_ids.find(c.id);
                if (ri >= 0) a->set_entity_ref(entity_ids[ri]);
                if (c.assignment_operator == "=" && !c.assignment_target.is_empty()) { pn.push_back("entity_ref"); pi.push_back(-2); }
                if (c.assignment_operator == "+=" && !c.assignment_target.is_empty()) { a->set_object_group_ref(c.assignment_target.strip_edges()); a->set_object_group_mode("append"); }
                else { const _SpecialNativeOuterGroup outer = _special_native_outer_group(p_import.source_text, c); if (outer.valid) { a->set_object_group_ref(outer.group_ref); a->set_object_group_mode(outer.mode); } }
            } else if (!c.assignment_target.is_empty() && (c.assignment_operator == "=" || c.assignment_operator == "+=")) {
                a->set_object_group_ref(c.assignment_target.strip_edges()); a->set_object_group_mode(c.assignment_operator == "=" ? "replace" : "append");
            }
        }
        else if (c.semantic_type == "mission_result_exit") {
            // CLEAR-only was gated during scan; no editable payload is exposed yet.
        }
        else if (c.semantic_type == "mission_pack2_startup") {
            if(c.args.size()==1){a->set_text_value(_unquote(c.args[0].text));bind_one("text_value",0);}
        }
        else if (c.semantic_type == "alert_reinforce") {
            // Parameterless proven ASCOMMON helper.
        }
        else if (c.semantic_type == "compound_helper_call") {
            a->set_compound_helper_name(c.function); pn.push_back("compound_helper_name"); pi.push_back(-3);
            const int argc=MIN(8,c.args.size()); a->set_special_native_arg_count(argc);
            for(int si=0;si<argc;si++){const String v=c.args[si].text.strip_edges(); if(si==0)a->set_special_native_arg1_expression(v);else if(si==1)a->set_special_native_arg2_expression(v);else if(si==2)a->set_special_native_arg3_expression(v);else if(si==3)a->set_special_native_arg4_expression(v);else if(si==4)a->set_special_native_arg5_expression(v);else if(si==5)a->set_special_native_arg6_expression(v);else if(si==6)a->set_special_native_arg7_expression(v);else a->set_special_native_arg8_expression(v);bind_one("special_native_arg"+itos(si+1)+"_expression",si);}
            if(c.function=="AnkerIncoming" && c.assignment_operator=="=" && !c.assignment_target.is_empty()){const int ri=entity_call_ids.find(c.id);if(ri>=0)a->set_entity_ref(entity_ids[ri]);pn.push_back("entity_ref");pi.push_back(-2);}
        }
        else if (c.semantic_type == "special_native_call") {
            a->set_special_native_function(c.function);
            pn.push_back("special_native_function"); pi.push_back(-3);
            int base = 0;
            if (c.function == "MovingFort_Activate") {
                a->set_special_native_call_style("global");
                if (!c.args.is_empty()) { a->set_target_ref(c.args[0].text.strip_edges()); bind_one("target_ref", 0); base = 1; }
            } else if (c.receiver.is_empty() && c.chain_parent_call_id.is_empty()) {
                a->set_special_native_call_style("global_direct");
            } else {
                a->set_special_native_call_style("receiver");
                bind_receiver_or_first_target(base);
            }
            const int argc = MIN(8, c.args.size() - base);
            a->set_special_native_arg_count(MAX(0, argc));
            for (int si = 0; si < argc; si++) {
                const String v = c.args[base + si].text.strip_edges();
                if (si == 0) a->set_special_native_arg1_expression(v); else if (si == 1) a->set_special_native_arg2_expression(v);
                else if (si == 2) a->set_special_native_arg3_expression(v); else if (si == 3) a->set_special_native_arg4_expression(v);
                else if (si == 4) a->set_special_native_arg5_expression(v); else if (si == 5) a->set_special_native_arg6_expression(v);
                else if (si == 6) a->set_special_native_arg7_expression(v); else a->set_special_native_arg8_expression(v);
                bind_one("special_native_arg" + itos(si + 1) + "_expression", base + si);
            }
        }
        else if (c.semantic_type == "vehicle_set_ai_attack" || c.semantic_type == "vehicle_set_ai_tactics_mode") {
            const bool receiver_style = !c.receiver.is_empty();
            a->set_vehicle_ai_call_style(receiver_style ? "receiver" : "global");
            int base_arg = 0;
            if (bind_receiver_or_first_target(base_arg) && c.args.size() > base_arg) {
                const String enabled = c.args[base_arg].text.strip_edges();
                a->set_vehicle_ai_enabled_expression(enabled);
                a->set_bool_value(_parse_bool(enabled)); // legacy mirror only; expression is authoritative.
                bind_one("vehicle_ai_enabled_expression", base_arg);
            }
        }
        else if (c.semantic_type == "set_ai_auto_follow" || c.semantic_type == "set_ai_navmesh_cost_modifier_enable" || c.semantic_type == "set_ai_navmesh_straight_mode") {
            const bool receiver_style = !c.receiver.is_empty() || !c.chain_parent_call_id.is_empty();
            a->set_navigation_ai_call_style(receiver_style ? "receiver" : "global");
            int base_arg = 0;
            if (bind_receiver_or_first_target(base_arg) && c.args.size() > base_arg) {
                const String enabled = c.args[base_arg].text.strip_edges();
                a->set_navigation_ai_enabled_expression(enabled);
                a->set_bool_value(_parse_bool(enabled));
                bind_one("navigation_ai_enabled_expression", base_arg);
            }
        }
        else if (c.semantic_type == "set_ai_chase_leader" || c.semantic_type == "fix_ai_position" || c.semantic_type == "set_accept_encount") {
            int base_arg = 0; if (c.semantic_type == "fix_ai_position") a->set_navigation_ai_call_style((!c.receiver.is_empty() || !c.chain_parent_call_id.is_empty()) ? "receiver" : "global"); if (bind_receiver_or_first_target(base_arg) && c.args.size() > base_arg) { a->set_bool_value(_parse_bool(c.args[base_arg].text)); bind_one("bool_value", base_arg); }
        }
        else if (c.semantic_type == "set_encount_report_radius") {
            int base_arg = 0; if (bind_receiver_or_first_target(base_arg) && c.args.size() > base_arg) { a->set_number_value(_parse_float(c.args[base_arg].text)); bind_one("number_value", base_arg); }
        }
        else if (c.semantic_type == "set_ai_route_delete_when_done") {
            int base_arg = 0; if (bind_receiver_or_first_target(base_arg) && c.args.size() > base_arg) { a->set_route_ref(_unquote(c.args[base_arg].text)); bind_one("route_ref", base_arg); }
        }
        else if (c.semantic_type == "set_ai_route_navigate") {
            int base_arg = 0; if (bind_receiver_or_first_target(base_arg) && c.args.size() >= base_arg + 5) {
                a->set_route_ref(_unquote(c.args[base_arg + 0].text));
                a->set_ai_route_lag_distance(_parse_float(c.args[base_arg + 1].text));
                a->set_ai_route_lag_min_speed(_parse_float(c.args[base_arg + 2].text));
                a->set_ai_route_lead_distance(_parse_float(c.args[base_arg + 3].text));
                a->set_ai_route_lead_max_speed(_parse_float(c.args[base_arg + 4].text));
                a->set_ai_route_lag_distance_expression(c.args[base_arg + 1].text.strip_edges());
                a->set_ai_route_lag_min_speed_expression(c.args[base_arg + 2].text.strip_edges());
                a->set_ai_route_lead_distance_expression(c.args[base_arg + 3].text.strip_edges());
                a->set_ai_route_lead_max_speed_expression(c.args[base_arg + 4].text.strip_edges());
                bind_one("route_ref", base_arg + 0); bind_one("ai_route_lag_distance_expression", base_arg + 1); bind_one("ai_route_lag_min_speed_expression", base_arg + 2); bind_one("ai_route_lead_distance_expression", base_arg + 3); bind_one("ai_route_lead_max_speed_expression", base_arg + 4);
            }
        }
        else if (c.semantic_type == "map_object_destroy" || c.semantic_type == "map_object_destroy2" || c.semantic_type == "map_object_destroy3" || c.semantic_type == "map_object_destroy4" || c.semantic_type == "map_object_invincible") {
            if (!c.args.is_empty()) { a->set_map_object_shape_name(_unquote(c.args[0].text)); bind_one("map_object_shape_name",0); if(c.semantic_type=="map_object_destroy4" && c.args.size()>=2){ a->set_map_object_destroy_flags(c.args[1].text.strip_edges()); bind_one("map_object_destroy_flags",1); } }
        }
        else if (c.semantic_type == "map_object_destroy4_group") {
            if (c.args.size() >= 2) {
                a->set_map_object_group_name(_unquote(c.args[0].text)); bind_one("map_object_group_name", 0);
                const String raw_flags = c.args[1].text.strip_edges();
                if (raw_flags.find("MOD4_FLAG_IGNORE_SMALL") >= 0) a->set_map_object_destroy_flags("MOD4_FLAG_IGNORE_SMALL");
                else if (raw_flags.find("MOD4_FLAG_IGNORE_BUILDING") >= 0) a->set_map_object_destroy_flags("MOD4_FLAG_IGNORE_BUILDING");
                else { const int v = _parse_int(raw_flags, 0); a->set_map_object_destroy_flags(itos(v)); }
                bind_one("map_object_destroy_flags", 1);
            }
        }
        else if (c.semantic_type == "map_object_invincible_group") { if (!c.args.is_empty()) { a->set_map_object_group_name(_unquote(c.args[0].text)); bind_one("map_object_group_name",0); } }
        else if (c.semantic_type == "set_ai_route") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_route_ref(_unquote(c.args[1].text)); bind_one("target_ref",0); bind_one("route_ref",1); } }
        else if (c.semantic_type == "set_ai_path") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_text_value(_unquote(c.args[1].text)); bind_one("target_ref",0); bind_one("text_value",1); } }
        else if (c.semantic_type == "set_object_durability" && !c.chain_parent_call_id.is_empty()) {
            const Call *parent = _find_call_by_id(p_import.calls, c.chain_parent_call_id);
            if (parent && parent->function == "GetFollowerObjects" && !c.receiver.is_empty() && !c.args.is_empty()) {
                // R15H44: preserve the exact shipping chain without guessing the native return type.
                a->set_name("follower_objects_set_durability");
                a->set_action_type("follower_objects_set_durability");
                a->set_target_ref(c.receiver); bind_one("target_ref", -1);
                a->set_special_native_arg1_expression(c.args[0].text.strip_edges()); bind_one("special_native_arg1_expression", 0);
            } else {
                int base_arg=0; const bool receiver_style=true; a->set_object_state_call_style(receiver_style ? "receiver" : "global");
                if (bind_receiver_or_first_target(base_arg) && c.args.size()>base_arg) { a->set_number_value(_parse_float(c.args[base_arg].text)); bind_one("number_value",base_arg); }
            }
        }
        else if (c.semantic_type == "set_object_durability" || c.semantic_type == "set_object_durability_min") { int base_arg=0; const bool receiver_style=!c.receiver.is_empty() || !c.chain_parent_call_id.is_empty(); a->set_object_state_call_style(receiver_style ? "receiver" : "global"); if (bind_receiver_or_first_target(base_arg) && c.args.size()>base_arg) { a->set_number_value(_parse_float(c.args[base_arg].text)); bind_one("number_value",base_arg); } }
        else if (c.semantic_type == "wait_ai_move_end") { int base_arg=0; const bool receiver_style=!c.receiver.is_empty() || !c.chain_parent_call_id.is_empty(); a->set_navigation_ai_call_style(receiver_style ? "receiver" : "global"); bind_receiver_or_first_target(base_arg); }
        else if (c.semantic_type == "set_ai_move_speed" || c.semantic_type == "set_ai_formation_radius") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_number_value(_parse_float(c.args[1].text)); bind_one("target_ref",0); bind_one("number_value",1); } }
        else if (c.semantic_type == "set_object_invincible") { int base_arg=0; const bool receiver_style=!c.receiver.is_empty() || !c.chain_parent_call_id.is_empty(); a->set_object_state_call_style(receiver_style ? "receiver" : "global"); if (bind_receiver_or_first_target(base_arg) && c.args.size()>base_arg) { a->set_bool_value(_parse_bool(c.args[base_arg].text)); bind_one("bool_value",base_arg); } }
        else if (c.semantic_type == "set_ignore_damage_event" || c.semantic_type == "set_character_random_talk" || c.semantic_type == "set_ai_encount_route_cancel" || c.semantic_type == "enable_human_explosion_down") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_bool_value(_parse_bool(c.args[1].text)); bind_one("target_ref",0); bind_one("bool_value",1); } }
        else if (c.semantic_type == "delete_object" || c.semantic_type == "object_suicide") { int base_arg=0; const bool receiver_style=!c.receiver.is_empty() || !c.chain_parent_call_id.is_empty(); a->set_object_state_call_style(receiver_style ? "receiver" : "global"); bind_receiver_or_first_target(base_arg); }
        else if (c.semantic_type == "set_encount" || c.semantic_type == "appeal_animation_end") { if (!c.args.is_empty()) { a->set_target_ref(c.args[0].text.strip_edges()); bind_one("target_ref",0); } }
        else if (c.semantic_type == "set_team") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_team(_parse_team(c.args[1].text)); bind_one("target_ref",0); bind_one("team",1); } }
        else if (c.semantic_type == "mission_clear") { a->set_mission_clear_function(c.function); bind_one("object_mission_clear_function", -3); }
        else if (c.semantic_type == "mission_escape_clear") { a->set_mission_escape_clear_function(c.function == "MissionEscapeClear" ? "MissionEscapeClear" : "MissionEscapeClear_EDF5"); bind_one("object_mission_escape_clear_function", -3); }
        else if (c.semantic_type == "route_guide_to_object") { if (!c.assignment_target.is_empty() && c.args.size()>=2) { a->set_route_guide_result_ref(c.assignment_target.strip_edges()); a->set_target_ref(c.args[0].text.strip_edges()); a->set_route_guide_distance_expression(c.args[1].text.strip_edges()); pn.push_back("route_guide_result_ref"); pi.push_back(-2); bind_one("target_ref",0); bind_one("route_guide_distance_expression",1); } }
        else if (c.semantic_type == "route_guide_to_area") { if (!c.assignment_target.is_empty() && c.args.size()>=2) { a->set_route_guide_result_ref(c.assignment_target.strip_edges()); a->set_route_guide_area_ref(_unquote(c.args[0].text)); a->set_route_guide_distance_expression(c.args[1].text.strip_edges()); pn.push_back("route_guide_result_ref"); pi.push_back(-2); bind_one("route_guide_area_ref",0); bind_one("route_guide_distance_expression",1); } }
        else if (c.semantic_type == "route_guide_to_area_ex") { if (!c.assignment_target.is_empty() && c.args.size()==6) { a->set_route_guide_result_ref(c.assignment_target.strip_edges()); a->set_route_guide_area_ref(_unquote(c.args[0].text)); a->set_route_guide_distance_expression(c.args[1].text.strip_edges()); a->set_route_guide_join_start_expression(c.args[2].text.strip_edges()); a->set_route_guide_join_near_expression(c.args[3].text.strip_edges()); a->set_route_guide_iteration_expression(c.args[4].text.strip_edges()); a->set_route_guide_straight_expression(c.args[5].text.strip_edges()); pn.push_back("route_guide_result_ref");pi.push_back(-2);bind_one("route_guide_area_ref",0);bind_one("route_guide_distance_expression",1);bind_one("route_guide_join_start_expression",2);bind_one("route_guide_join_near_expression",3);bind_one("route_guide_iteration_expression",4);bind_one("route_guide_straight_expression",5); } }
        else if (c.semantic_type == "get_follower_object") { if (!c.assignment_target.is_empty() && c.args.size()==2) { a->set_entity_ref(c.assignment_target.strip_edges()); a->set_target_ref(c.args[0].text.strip_edges()); a->set_int_value(_parse_int(c.args[1].text)); pn.push_back("entity_ref"); pi.push_back(-2); bind_one("target_ref",0); bind_one("int_value",1); } }
        else if (c.semantic_type == "create_event_object") { if (!c.assignment_target.is_empty() && c.args.size()==2) { const int ri=entity_call_ids.find(c.id); if(ri>=0)a->set_entity_ref(entity_ids[ri]); a->set_event_object_point_ref(_unquote(c.args[0].text)); a->set_event_object_resource_path(_unquote(c.args[1].text)); pn.push_back("entity_ref");pi.push_back(-2);bind_one("event_object_point_ref",0);bind_one("event_object_resource_path",1); } }
        else if (c.semantic_type == "set_ai_navmesh_ignore_shutter_edge") { if (c.args.size()==2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_navigation_ai_enabled_expression(c.args[1].text.strip_edges()); bind_one("target_ref",0);bind_one("navigation_ai_enabled_expression",1); } }
        else if (c.semantic_type == "set_player_move_speed_limit") { if (!c.args.is_empty()) { a->set_player_move_speed_expression(c.args[0].text.strip_edges()); bind_one("route_guide_player_move_speed_expression",0); } }
        else if (c.semantic_type == "set_player_hud_show") { if (!c.args.is_empty()) { a->set_bool_value(_parse_bool(c.args[0].text)); bind_one("bool_value",0); } }
        else if (c.semantic_type == "ui_create") { if (!c.assignment_target.is_empty() && !c.args.is_empty()) { a->set_ui_result_ref(c.assignment_target.strip_edges()); a->set_ui_create_function(c.function); a->set_ui_name(_unquote(c.args[0].text)); pn.push_back("ui_result_ref"); pi.push_back(-2); pn.push_back("ui_create_function"); pi.push_back(-3); bind_one("ui_name",0); } }
        else if (c.semantic_type == "ui_close") { if (!c.args.is_empty()) { a->set_ui_handle_ref(c.args[0].text.strip_edges()); a->set_ui_call_style("global"); bind_one("ui_handle_ref",0); } }
        else if (c.semantic_type == "ui_wait_close") { if (!c.receiver.is_empty()) { a->set_ui_handle_ref(c.receiver.strip_edges()); a->set_ui_call_style("receiver"); pn.push_back("ui_handle_ref"); pi.push_back(-1); } }
        else if (c.semantic_type == "ui_wait_fade") { if (!c.receiver.is_empty()) { a->set_ui_handle_ref(c.receiver.strip_edges()); a->set_ui_call_style("receiver"); pn.push_back("ui_handle_ref"); pi.push_back(-1); } else if (!c.args.is_empty()) { a->set_ui_handle_ref(c.args[0].text.strip_edges()); a->set_ui_call_style("global"); bind_one("ui_handle_ref",0); } }
        else if (c.semantic_type == "ui_fade_control") { if (!c.receiver.is_empty() && c.args.size()>=2) { a->set_ui_handle_ref(c.receiver.strip_edges()); a->set_ui_call_style("receiver"); a->set_ui_fade_mode_expression(c.args[0].text.strip_edges()); a->set_ui_fade_duration_expression(c.args[1].text.strip_edges()); pn.push_back("ui_handle_ref"); pi.push_back(-1); bind_one("ui_fade_mode_expression",0); bind_one("ui_fade_duration_expression",1); } else if (c.args.size()>=3) { a->set_ui_handle_ref(c.args[0].text.strip_edges()); a->set_ui_call_style("global"); a->set_ui_fade_mode_expression(c.args[1].text.strip_edges()); a->set_ui_fade_duration_expression(c.args[2].text.strip_edges()); bind_one("ui_handle_ref",0); bind_one("ui_fade_mode_expression",1); bind_one("ui_fade_duration_expression",2); } }
        else if (c.semantic_type == "story_message_create") { if (!c.assignment_target.is_empty() && (c.args.size()==1 || c.args.size()==2)) { a->set_story_window_result_ref(c.assignment_target.strip_edges()); a->set_story_window_function(c.function); a->set_story_window_seconds_expression(c.args[0].text.strip_edges()); a->set_story_window_vertical_expression(c.args.size()==2?c.args[1].text.strip_edges():String("25")); pn.push_back("story_window_result_ref"); pi.push_back(-2); pn.push_back("story_window_function"); pi.push_back(-3); bind_one("story_window_seconds_expression",0); if(c.args.size()==2) bind_one("story_window_vertical_expression",1); } }
        else if (c.semantic_type == "story_message_add_text") { if (!c.receiver.is_empty() && c.args.size()==2) { a->set_story_window_handle_ref(c.receiver.strip_edges()); a->set_story_window_direct(c.function == "AddText_Direct"); a->set_story_window_text_key(_unquote(c.args[0].text)); a->set_story_window_text_duration_expression(c.args[1].text.strip_edges()); a->set_assignment_declaration_type(c.assignment_declaration_type); a->set_assignment_target(c.assignment_target.strip_edges()); pn.push_back("story_window_handle_ref"); pi.push_back(-1); bind_one("story_window_text_key",0); bind_one("story_window_text_duration_expression",1); if(!c.assignment_declaration_type.is_empty()){pn.push_back("assignment_declaration_type");pi.push_back(-4);} if(!c.assignment_target.is_empty()){pn.push_back("assignment_target");pi.push_back(-2);} } }
        else if (c.semantic_type == "set_move_area") { if (!c.args.is_empty()) { a->set_move_area_ref(_unquote(c.args[0].text)); bind_one("movement_area_ref",0); } }
        else if (c.semantic_type == "set_soldier_battle_move_speed_multiplier") { if (c.args.size()>=2) { const String target=c.args[0].text.strip_edges(); a->set_target_ref(target); String pm; int pi=0; if (_parse_player_object_ref(target,pm,pi)) { a->set_primary_object_ref_mode(pm); a->set_primary_player_index(pi); } else a->set_primary_object_ref_mode("entity"); a->set_soldier_battle_move_multiplier_expression(c.args[1].text.strip_edges()); bind_one("target_ref",0); bind_one("movement_soldier_battle_multiplier_expression",1); } }
        else if (c.semantic_type == "set_flag_on" || c.semantic_type == "set_flag_off") { if (!c.args.is_empty()) { a->set_flag_name(c.args[0].text.strip_edges()); bind_one("flag_name",0); } }
        else if (c.semantic_type == "send_team_encount") { if (!c.args.is_empty()) { a->set_team(_parse_team(c.args[0].text)); bind_one("team",0); } }
        else if (c.semantic_type == "set_enable_pause" || c.semantic_type == "player_ignore_damage_event" || c.semantic_type == "player_stealth_mode") { if (!c.args.is_empty()) { a->set_bool_value(_parse_bool(c.args[0].text)); bind_one("bool_value",0); } }
        else if (c.semantic_type == "reset_timer" || c.semantic_type == "set_mission_level") { if (!c.args.is_empty()) { a->set_int_value(_parse_int(c.args[0].text)); bind_one("int_value",0); } }
        else if (c.semantic_type == "set_player_control_mask") { if (c.args.size() >= 2) { a->set_int_value(_parse_int(c.args[0].text)); a->set_int_value2(_parse_int(c.args[1].text)); bind_one("int_value",0); bind_one("int_value2",1); } }
        else if (c.semantic_type == "wait_player_event") { if (c.args.size() >= 3) { a->set_int_value(_parse_int(c.args[0].text)); a->set_int_value2(_parse_int(c.args[1].text)); a->set_number_value(_parse_float(c.args[2].text)); bind_one("int_value",0); bind_one("int_value2",1); bind_one("number_value",2); } }
        else if (c.semantic_type == "dialog_notification") { if (!c.args.is_empty()) { a->set_text_value(_unquote(c.args[0].text)); bind_one("text_value",0); } if(!c.assignment_target.is_empty()){a->set_ui_result_ref(c.assignment_target.strip_edges());pn.push_back("ui_result_ref");pi.push_back(-2);} }
        else if (c.semantic_type == "radio_voice") { if (c.args.size() >= 2) { a->set_text_value(_unquote(c.args[0].text)); a->set_number_value(_parse_float(c.args[1].text)); bind_one("text_value",0); bind_one("number_value",1); } }
        else if (c.semantic_type == "speak_radio") { if (c.args.size() >= 2) { a->set_speak_voice_key(_unquote(c.args[0].text)); a->set_speak_delay_expression(c.args[1].text.strip_edges()); bind_one("speak_voice_key",0); bind_one("speak_delay_expression",1); } }
        else if (c.semantic_type == "speak_single") { if (c.args.size() >= 4) { a->set_speak_target_expression(c.args[0].text.strip_edges()); a->set_speak_voice_key(_unquote(c.args[1].text)); a->set_speak_mode_expression(c.args[2].text.strip_edges()); a->set_speak_delay_expression(c.args[3].text.strip_edges()); bind_one("speak_target_expression",0); bind_one("speak_voice_key",1); bind_one("speak_mode_expression",2); bind_one("speak_delay_expression",3); } }
        else if (c.semantic_type == "voice2") { if (c.args.size() >= 2) { a->set_voice2_key(_unquote(c.args[0].text)); a->set_voice2_delay_expression(c.args[1].text.strip_edges()); bind_one("voice2_key",0); bind_one("voice2_delay_expression",1); } }
        else if (c.semantic_type == "talk_single_follower") { if (c.args.size() >= 5) { a->set_talk_follower_squad_ref(c.args[0].text.strip_edges()); a->set_talk_follower_index(_parse_int(c.args[1].text)); a->set_talk_follower_voice_key(_unquote(c.args[2].text)); a->set_talk_follower_animation(_unquote(c.args[3].text)); a->set_talk_follower_delay_expression(c.args[4].text.strip_edges()); bind_one("talk_follower_squad_ref",0); bind_one("talk_follower_index",1); bind_one("talk_follower_voice_key",2); bind_one("talk_follower_animation",3); bind_one("talk_follower_delay_expression",4); } }
        else if (c.semantic_type == "scene_effect_fade") { if (c.args.size() >= 2) { a->set_number_value(_parse_float(c.args[0].text)); a->set_number_value2(_parse_float(c.args[1].text)); bind_one("number_value",0); bind_one("number_value2",1); } }
        else if (c.semantic_type == "merman_fog_scene") { const int ar=c.args.size(); if (ar==1 || ar==3 || ar==4) { a->set_merman_fog_scene_arity(ar); a->set_scene_helper_arg1_expression(c.args[0].text.strip_edges()); bind_one("scene_helper_arg1_expression",0); if(ar>=3){a->set_scene_helper_arg2_expression(c.args[1].text.strip_edges());a->set_scene_helper_arg3_expression(c.args[2].text.strip_edges());bind_one("scene_helper_arg2_expression",1);bind_one("scene_helper_arg3_expression",2);} if(ar==4){a->set_scene_helper_arg4_expression(c.args[3].text.strip_edges());bind_one("scene_helper_arg4_expression",3);} } }
        else if (c.semantic_type == "merman_fog_revert") { if(c.args.size()>=2){a->set_scene_helper_arg1_expression(c.args[0].text.strip_edges());a->set_scene_helper_arg2_expression(c.args[1].text.strip_edges());bind_one("scene_helper_arg1_expression",0);bind_one("scene_helper_arg2_expression",1);} }
        else if (c.semantic_type == "set_alternate_history_sky" || c.semantic_type == "set_alternate_history_sky2") { if(!c.args.is_empty()){a->set_scene_helper_arg1_expression(c.args[0].text.strip_edges());bind_one("scene_helper_arg1_expression",0);} }
        else if (c.semantic_type == "scene_effect_weather") {
            a->set_weather_function(c.function); const int need=EDF6MissionWeatherPolicy::arity(c.function);
            if (need && c.args.size() == need) {
                a->set_weather_arg1_expression(c.args[0].text.strip_edges()); a->set_weather_arg2_expression(c.args[1].text.strip_edges()); a->set_weather_arg3_expression(c.args[2].text.strip_edges()); a->set_weather_arg4_expression(c.args[3].text.strip_edges());
                bind_one("weather_arg1_expression",0); bind_one("weather_arg2_expression",1); bind_one("weather_arg3_expression",2); bind_one("weather_arg4_expression",3);
                if (need==6) { a->set_weather_arg5_expression(c.args[4].text.strip_edges()); a->set_weather_arg6_expression(c.args[5].text.strip_edges()); bind_one("weather_arg5_expression",4); bind_one("weather_arg6_expression",5); }
            }
        }
        else if (c.semantic_type == "event_se") { if (c.args.size() >= 2) { a->set_text_value(_unquote(c.args[0].text)); a->set_text_value2(_unquote(c.args[1].text)); bind_one("text_value",0); bind_one("text_value2",1); } }
        else if (c.semantic_type == "explosion" || c.semantic_type == "quake") { if (c.args.size() >= 3) { a->set_text_value(_unquote(c.args[0].text)); a->set_number_value(_parse_float(c.args[1].text)); a->set_number_value2(_parse_float(c.args[2].text)); bind_one("text_value",0); bind_one("number_value",1); bind_one("number_value2",2); } }
        else if (c.semantic_type == "set_ai_follow" || c.semantic_type == "set_ai_direction_object") {
            const bool receiver_style=!c.receiver.is_empty() || !c.chain_parent_call_id.is_empty(); a->set_navigation_ai_call_style(receiver_style ? "receiver" : "global");
            int base_arg=0; if (bind_receiver_or_first_target(base_arg)) {
                String pm; int pi=0; if (_parse_player_object_ref(a->get_target_ref(),pm,pi)) { a->set_primary_object_ref_mode(pm); a->set_primary_player_index(pi); }
                if (c.args.size()>base_arg) { const String sec=c.args[base_arg].text.strip_edges(); String sm; int si=0; if (_parse_player_object_ref(sec,sm,si)) { a->set_secondary_object_ref_mode(sm); a->set_secondary_player_index(si); } else { a->set_entity_ref(sec); a->set_secondary_object_ref_mode("entity"); } bind_one("entity_ref",base_arg); }
                if (c.semantic_type=="set_ai_direction_object" && c.args.size()>=base_arg+3) { a->set_number_value(_parse_float(c.args[base_arg+1].text)); a->set_bool_value(_parse_bool(c.args[base_arg+2].text)); bind_one("number_value",base_arg+1); bind_one("bool_value",base_arg+2); }
            }
        }
        else if (c.semantic_type == "appeal_animation" || c.semantic_type == "appeal_animation_loop") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_text_value(_unquote(c.args[1].text)); bind_one("target_ref",0); bind_one("text_value",1); } }
        else if (c.semantic_type == "clear_ai_direction") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_bool_value(_parse_bool(c.args[1].text)); bind_one("target_ref",0); bind_one("bool_value",1); } }
        else if (c.semantic_type == "set_human_control_mask") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_int_value(_parse_int(c.args[1].text)); bind_one("target_ref",0); bind_one("int_value",1); } }
        else if (c.semantic_type == "set_object_position") { if (c.args.size() >= 2) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_text_value(_unquote(c.args[1].text)); bind_one("target_ref",0); bind_one("text_value",1); } }
        else if (c.semantic_type == "set_ai_direction_point") { if (c.args.size() >= 4) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_text_value(_unquote(c.args[1].text)); a->set_number_value(_parse_float(c.args[2].text)); a->set_bool_value(_parse_bool(c.args[3].text)); bind_one("target_ref",0); bind_one("text_value",1); bind_one("number_value",2); bind_one("bool_value",3); } }
        else if (c.semantic_type == "look_camera_to_object") { if (c.args.size() >= 6) { a->set_target_ref(c.args[0].text.strip_edges()); a->set_vector_value(Vector3(_parse_float(c.args[1].text),_parse_float(c.args[2].text),_parse_float(c.args[3].text))); a->set_number_value(_parse_float(c.args[4].text)); a->set_number_value2(_parse_float(c.args[5].text)); bind_one("target_ref",0); bind_one("number_value",4); bind_one("number_value2",5); } }
        else if (c.semantic_type == "look_camera_to_area") { if(c.args.size()>=2){ a->set_camera_area_ref(_unquote(c.args[0].text)); a->set_camera_duration_expression(c.args[1].text.strip_edges()); bind_one("camera_area_ref",0); bind_one("camera_duration_expression",1); } }
        else if (c.semantic_type == "look_camera_to_area_infinit") { if(c.args.size()>=1){ a->set_camera_area_ref(_unquote(c.args[0].text)); bind_one("camera_area_ref",0); } }
        else if (c.semantic_type == "look_camera_to_object_infinit") { if(c.args.size()>=5){ a->set_camera_object_expression(c.args[0].text.strip_edges()); a->set_camera_arg2_expression(c.args[1].text.strip_edges()); a->set_camera_arg3_expression(c.args[2].text.strip_edges()); a->set_camera_arg4_expression(c.args[3].text.strip_edges()); a->set_camera_arg5_expression(c.args[4].text.strip_edges()); bind_one("camera_object_expression",0); bind_one("camera_arg2_expression",1); bind_one("camera_arg3_expression",2); bind_one("camera_arg4_expression",3); bind_one("camera_arg5_expression",4); } }
        else if (c.semantic_type == "set_player_camera_type") { if(c.args.size()>=1){ a->set_camera_type_expression(c.args[0].text.strip_edges()); bind_one("camera_type_expression",0); } }
        Dictionary action_binding = make_call_binding(c, pn, pi);
        if (c.semantic_type == "dropboat_set_crew" && c.assignment_operator == "+=" && !c.assignment_target.is_empty()) {
            Dictionary props = action_binding.get("property_bindings", Dictionary());
            Dictionary ob; ob["source_start"] = c.assignment_operator_span.start; ob["source_end"] = c.assignment_operator_span.end; ob["original_text"] = c.assignment_operator; props["object_group_mode"] = ob;
            action_binding["property_bindings"] = props;
        }
        if (extra_binding_call) { Dictionary props=action_binding.get("property_bindings",Dictionary()); _set_binding_property(props,extra_binding_prop,*extra_binding_call,extra_binding_arg); action_binding["property_bindings"]=props; }
        if (c.semantic_type == "special_native_object_return" || c.semantic_type == "special_native_group_return") {
            Dictionary props = action_binding.get("property_bindings", Dictionary());
            bool direct_group = false;
            if (c.semantic_type == "special_native_group_return") direct_group = !c.assignment_target.is_empty() && (c.assignment_operator == "=" || c.assignment_operator == "+=");
            else direct_group = c.assignment_operator == "+=" && !c.assignment_target.is_empty();
            if (direct_group) {
                _set_binding_property(props, "object_group_ref", c, -2);
                Dictionary ob; ob["source_start"] = c.assignment_operator_span.start; ob["source_end"] = c.assignment_operator_span.end; ob["original_text"] = c.assignment_operator; props["object_group_mode"] = ob;
            } else if (c.semantic_type == "special_native_object_return") {
                const _SpecialNativeOuterGroup outer = _special_native_outer_group(p_import.source_text, c);
                if (outer.valid) {
                    Dictionary gb; gb["source_start"] = outer.group_span.start; gb["source_end"] = outer.group_span.end; gb["original_text"] = outer.group_ref; props["object_group_ref"] = gb;
                    Dictionary ob; ob["source_start"] = outer.operator_span.start; ob["source_end"] = outer.operator_span.end; ob["original_text"] = outer.mode == "replace" ? "=" : "+="; props["object_group_mode"] = ob;
                }
            }
            if (!props.is_empty()) action_binding["property_bindings"] = props;
        }
        if (c.semantic_type == "look_camera_to_object" && c.args.size() >= 4) {
            Dictionary props = action_binding.get("property_bindings", Dictionary());
            _set_binding_vector3_property(props, "vector_value", c, 1, 2, 3);
            action_binding["property_bindings"] = props;
        }
        a->set_source_binding_json(binding_json(action_binding));
        Node *semantic_owner = h2_owner_for_source(owner, c.body, c.statement_span.start);
        semantic_owner->add_child(a); a->set_owner(p_scene_root); out.actions++;
    }

    // Source event registrations define graph edges from the containing usercode body to the registered target handler.
    for (const EventRegistration &er : p_import.events) {
        const Call *reg = _find_call_by_id(p_import.calls, er.event_call_id);
        if (!reg) continue;
        EDF6MissionEvent *owner = _find_event_for_body(event_nodes, event_bodies, reg->body);
        EDF6MissionEvent *target = _find_event_for_source_event(event_nodes, source_event_ids, er.id);
        if (!owner || !target) continue;
        PackedStringArray next = owner->get_next_event_ids();
        if (!next.has(target->get_event_id())) {
            next.push_back(target->get_event_id());
            owner->set_next_event_ids(next);
            out.event_edges++;
        }
    }

    out.ok = true;
    out.project = project;
    out.raw_calls = p_import.raw_call_count;
    return out;
}
