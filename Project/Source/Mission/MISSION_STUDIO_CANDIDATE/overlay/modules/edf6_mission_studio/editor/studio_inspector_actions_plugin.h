#pragma once

#include "editor/inspector/editor_inspector.h"

class EDF6MissionStudioEditorPlugin;

// GUI refactor Stage 2: compact selection-action bar at the top of the stock
// Inspector, through the documented EditorInspectorPlugin API (no injection
// into InspectorDock internals). Buttons only call existing Mission Studio
// operations via EDF6MissionStudioEditorPlugin::studio_inspector_action().
class EDF6StudioInspectorActionsPlugin : public EditorInspectorPlugin {
    GDCLASS(EDF6StudioInspectorActionsPlugin, EditorInspectorPlugin);

    EDF6MissionStudioEditorPlugin *owner = nullptr;

    void _add_action(Control *p_bar, const String &p_text, const String &p_tooltip, const String &p_action, ObjectID p_target);
    void _run_action(const String &p_action, ObjectID p_target);
    void _toggle_distant_view(bool p_enabled, ObjectID p_target);

protected:
    static void _bind_methods() {}

public:
    void set_owner(EDF6MissionStudioEditorPlugin *p_owner) { owner = p_owner; }
    virtual bool can_handle(Object *p_object) override;
    virtual void parse_begin(Object *p_object) override;
};
