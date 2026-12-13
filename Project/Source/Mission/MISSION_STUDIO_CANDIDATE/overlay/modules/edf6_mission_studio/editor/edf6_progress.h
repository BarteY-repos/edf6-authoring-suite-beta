#pragma once

#ifdef TOOLS_ENABLED

#include "core/string/ustring.h"

#include <functional>

// Godot's own progress window around slow native-map work.
namespace EDF6Progress {

// One open window at a time: a Scope inside a Scope, off the main thread or while deferred
// calls are being flushed does nothing, and every step below is then silent.
class Scope {
    bool active = false;

public:
    explicit Scope(const String &p_label);
    ~Scope();
};

// No frames may be drawn while a scene is being swapped.
class Pause {
    bool before = false;

public:
    Pause();
    ~Pause();
};

bool is_open();
// Later reports are drawn between these two points of the bar.
void phase(const String &p_state, float p_from, float p_to);
// Redraws at most every 200 ms.
void report(const String &p_state, float p_fraction);
// Runs the job on its own thread and keeps the window alive; inline without an open window.
void run(const String &p_state, const std::function<void()> &p_job);
// Loads a scene on the loader threads, so that the editor's own open reuses the result.
void preload_scene(const String &p_path, const String &p_state);
void release_preloaded(const String &p_path);

} // namespace EDF6Progress

#endif // TOOLS_ENABLED
