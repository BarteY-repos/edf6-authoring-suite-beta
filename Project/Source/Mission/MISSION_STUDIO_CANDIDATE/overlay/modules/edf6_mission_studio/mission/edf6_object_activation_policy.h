#pragma once

// Small, engine-independent decision policy used by the Mission Studio object
// activation editor. It prevents an object-panel Disconnect from erasing
// registrations (and Factors) owned by Event Graph or legacy imports.
// This is authoring data ownership, not an EDF6 runtime/event scheduler.
namespace edf6_authoring {

struct ActivationRemovalPolicy {
    int owned_count = 0;
    int external_count = 0;

    void observe(bool created_by_object_panel) {
        if (created_by_object_panel) ++owned_count;
        else ++external_count;
    }

    // Zero -> no managed edge to remove; more than one -> ambiguous clone.
    bool can_remove_single_owned() const { return owned_count == 1; }

    // next_event_ids is a legacy graph projection, not ownership authority.
    // Keep it if another independent/manual registration remains for target.
    bool keep_legacy_link() const { return external_count > 0; }
};

} // namespace edf6_authoring
