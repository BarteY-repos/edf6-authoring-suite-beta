#include "studio_inspector_actions_plugin.h"

#include "edf6_mission_studio_editor_plugin.h"
#include "edf6_native_material_editor.h"

#include "core/object/callable_mp.h"
#include "editor/editor_undo_redo_manager.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/flow_container.h"
#include "scene/gui/label.h"

namespace {

struct StudioActionClassSet {
    const char *class_name;
    const char *kind;
};

// Exact EDF6 node classes; anything else keeps the stock Inspector unchanged.
const StudioActionClassSet STUDIO_ACTION_CLASSES[] = {
    { "EDF6MissionEntity3D", "entity" },
    { "EDF6MissionRoute3D", "route" },
    { "EDF6MissionRoutePoint3D", "route" },
    { "EDF6MissionArea3D", "spatial" },
    { "EDF6MissionPlayerStart3D", "spatial" },
    { "EDF6MissionRMPASpawnPoint3D", "spatial" },
    { "EDF6MissionMapObjectReference3D", "spatial" },
    { "EDF6MissionEvent", "event" },
    { "EDF6MissionEventRegistration", "event" },
    { "EDF6MissionFactor", "event" },
    { "EDF6MissionAction", "event" },
    { "EDF6MissionProject3D", "mission_project" },
    { "EDF6MapProject3D", "map_project" },
    { "EDF6MapObject3D", "map_object" },
    { "EDF6MapAssetDefinition", "map_object" },
    { "EDF6MapStaticScatter", "map_object" },
    { "EDF6MapBuildingStack", "map_object" },
    { "EDF6MapCollapseGroup", "map_object" },
    { "EDF6MapGrassRegion", "map_object" },
};

String _studio_kind_for(Object *p_object) {
    if (!p_object) {
        return String();
    }
    for (const StudioActionClassSet &entry : STUDIO_ACTION_CLASSES) {
        if (p_object->get_class() == entry.class_name) {
            return entry.kind;
        }
    }
    return String();
}

} // namespace

bool EDF6StudioInspectorActionsPlugin::can_handle(Object *p_object) {
    return owner && !_studio_kind_for(p_object).is_empty();
}

void EDF6StudioInspectorActionsPlugin::_run_action(const String &p_action, ObjectID p_target) {
    if (owner) {
        owner->studio_inspector_action(p_action, p_target);
    }
}

void EDF6StudioInspectorActionsPlugin::_add_action(Control *p_bar, const String &p_text, const String &p_tooltip, const String &p_action, ObjectID p_target) {
    Button *button = memnew(Button);
    button->set_text(p_text);
    button->set_tooltip_text(p_tooltip);
    button->set_theme_type_variation(SNAME("FlatButton"));
    button->connect(SNAME("pressed"), callable_mp(this, &EDF6StudioInspectorActionsPlugin::_run_action).bind(p_action, p_target));
    p_bar->add_child(button);
}

void EDF6StudioInspectorActionsPlugin::parse_begin(Object *p_object) {
    const String kind = _studio_kind_for(p_object);
    if (kind.is_empty()) {
        return;
    }
    const ObjectID target = p_object->get_instance_id();
    HFlowContainer *bar = memnew(HFlowContainer);
    bar->set_name("EDF6StudioSelectionActions");
    // Product language policy: action labels stay in canonical English.
    bar->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
    const bool spatial = kind == "entity" || kind == "route" || kind == "spatial" || kind == "map_object";
    if (spatial) {
        _add_action(bar, "Focus 3D", "Select this object and show it in the 3D workspace.", "focus_3d", target);
    }
    if (kind == "entity" || kind == "spatial") {
        _add_action(bar, "Related Events", "Open the Events workspace for the Event that owns or references this object.", "related_events", target);
    }
    if (kind == "event") {
        _add_action(bar, "Open in Events", "Show this Event / Registration / Factor / Action in the Events graph.", "related_events", target);
    }
    String sound;
    if (!EDF6MissionStudioEditorPlugin::action_sound(p_object, sound).is_empty()) {
        _add_action(bar, "Play Sound", "Play what this action plays, from the game's sound banks.", "play_sound", target);
        _add_action(bar, "Stop", "Stop the sound.", "stop_sound", target);
    }
    if (kind == "route") {
        _add_action(bar, "Add Point After", "Insert a Route Point after the selected point (existing undoable operation).", "add_point_after", target);
    }
    if (kind == "entity" || kind == "route" || kind == "spatial" || kind == "event") {
        _add_action(bar, "Find Refs", "Find every mission reference to this object (Global Search).", "find_refs", target);
        _add_action(bar, "Configure", "Open the Mission page for selection-first configuration.", "configure", target);
    }
    if (kind == "mission_project") {
        _add_action(bar, "Preflight", "Run the existing mission preflight and show Problems.", "mission_preflight", target);
        if (String(p_object->get("source_mode")) == "imported_lossless") {
            _add_action(bar, "Use Map Copy...", "Play this mission of the game on a copy of its map (Build Map Copy).", "mission_map_copy", target);
        }
        _add_action(bar, "Add to Bundle", "Put this mission, and its map copy if it has one, in the Bundle.", "mission_add_to_bundle", target);
    }
    if (kind == "map_project") {
        _add_action(bar, "Validate Map", "Run the existing canonical Map Source validation.", "map_validate", target);
    }
    // NB-7.2: what a native map copy can keep of this object, before the user tries.
    const String capability = p_object->get_meta(SNAME("edf6_native_transform_capability"), String());
    const bool editable = capability == "TRANSFORM_ONLY_SOURCE_BOUND";
    const String role = p_object->get_meta(SNAME("edf6_native_asset_role"), String());
    const Dictionary foreign = p_object->get_meta(SNAME("edf6_foreign_model_v1"), Dictionary());
    // Per-object actions share the one action row at the top of the Inspector (UI rule 2).
    if (!capability.is_empty() && role != "FIELD" && foreign.is_empty() && EDF6NativeMaterialEditor::get_singleton()) {
        Button *materials = memnew(Button);
        materials->set_name("EDF6NativeMaterials");
        materials->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
        materials->set_theme_type_variation(SNAME("FlatButton"));
        materials->set_text("Materials and Textures...");
        materials->set_tooltip_text("Change colours, roughness and textures of this model. Create a private variant first to change only this object or the selection.");
        materials->connect(SNAME("pressed"), callable_mp(EDF6NativeMaterialEditor::get_singleton(), &EDF6NativeMaterialEditor::open_for_object).bind(target));
        bar->add_child(materials);
    }
    if (!capability.is_empty() && !foreign.is_empty()) {
        Button *distant_btn = memnew(Button);
        distant_btn->set_name("EDF6DistantViewToggle");
        distant_btn->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
        distant_btn->set_theme_type_variation(SNAME("FlatButton"));
        distant_btn->set_toggle_mode(true);
        distant_btn->set_pressed_no_signal(p_object->has_meta(SNAME("edf6_distant_view")) && bool(p_object->get_meta(SNAME("edf6_distant_view"))));
        distant_btn->set_text("Distant View (500 m - 20 km)");
        distant_btn->set_tooltip_text("Use this added model as a far backdrop, like the horizon models of the game maps (drawn 500 m to 20 km away).");
        distant_btn->connect(SNAME("toggled"), callable_mp(this, &EDF6StudioInspectorActionsPlugin::_toggle_distant_view).bind(target));
        bar->add_child(distant_btn);
    }
    add_custom_control(bar);
    if (p_object->has_meta(SNAME("rmpa_shared_text"))) {
        Label *place = memnew(Label);
        place->set_name("EDF6SharedPlace");
        place->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
        place->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
        place->set_text("Stands at " + String(p_object->get_meta(SNAME("rmpa_shared_text"))) + ". Move that to move the group.");
        place->add_theme_color_override(SceneStringName(font_color), Color(0.95, 0.75, 0.4));
        add_custom_control(place);
    }
    if (capability.is_empty()) {
        return;
    }
    String text = "Native object: move, turn, duplicate or delete it. Its size is fixed.";
    if (!foreign.is_empty()) text = vformat("Model of %s: Build Map (or Build Map Copy) adds it with its textures, collision and NAV. Its size is fixed.", String(foreign.get("family", String())));
    if (!editable) {
        text = role == "FIELD" ? "Terrain: cannot be moved. Use Sculpt Terrain and Paint Terrain." :
                String(p_object->get_meta(SNAME("edf6_native_asset_name"), String())).get_extension().to_lower() == "trb" ? "Read-only in this scene: it was made before trees could be moved, or the tree model was not found. Run Edit Map again on a fresh copy." :
                                 "Read-only: the map files do not describe every part of this object.";
    }
    Label *badge = memnew(Label);
    badge->set_name("EDF6NativeCapability");
    badge->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
    badge->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
    badge->set_text(text);
    badge->add_theme_color_override(SceneStringName(font_color), editable ? Color(0.55, 0.85, 0.6) : Color(0.95, 0.75, 0.4));
    add_custom_control(badge);
}

void EDF6StudioInspectorActionsPlugin::_toggle_distant_view(bool p_enabled, ObjectID p_target) {
    Node *node = Object::cast_to<Node>(ObjectDB::get_instance(p_target));
    if (!node) return;
    // One Undo step that also marks the scene changed, so Save keeps it.
    const Variant before = node->has_meta(SNAME("edf6_distant_view")) ? node->get_meta(SNAME("edf6_distant_view")) : Variant();
    EditorUndoRedoManager *undo_redo = EditorUndoRedoManager::get_singleton();
    undo_redo->create_action(p_enabled ? "Mark as Distant View" : "Unmark Distant View", UndoRedo::MERGE_DISABLE, node);
    undo_redo->add_do_method(node, "set_meta", "edf6_distant_view", p_enabled ? Variant(true) : Variant());
    undo_redo->add_undo_method(node, "set_meta", "edf6_distant_view", before);
    undo_redo->commit_action();
}
