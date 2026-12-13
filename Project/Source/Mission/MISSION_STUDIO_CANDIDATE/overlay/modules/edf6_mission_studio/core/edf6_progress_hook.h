#pragma once

#include "core/string/ustring.h"

// Long decoders report where they are. The editor installs the hook only while its progress
// window is open, so every other caller pays one null check.
inline void (*edf6_progress_hook)(const String &p_state, float p_fraction) = nullptr;

inline void edf6_progress(const String &p_state, float p_fraction) {
    if (edf6_progress_hook) {
        edf6_progress_hook(p_state, p_fraction);
    }
}
