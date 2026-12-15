#ifdef TOOLS_ENABLED

#include "edf6_progress.h"

#include "../core/edf6_progress_hook.h"
#include "core/io/resource_loader.h"
#include "core/object/message_queue.h"
#include "core/os/os.h"
#include "core/os/thread.h"
#include "core/templates/safe_refcount.h"
#include "editor/editor_node.h"
#include "editor/gui/progress_dialog.h"
#include "servers/rendering/rendering_server.h"

#include <thread>

namespace EDF6Progress {

static EditorProgress *window = nullptr;
static bool paused = false;
static float bar_from = 0.0f;
static float bar_to = 1.0f;
static uint64_t last_draw_usec = 0;

static bool _can_draw() {
    return window && !paused && Thread::is_main_thread() && !MessageQueue::get_singleton()->is_flushing();
}

static void _draw(const String &p_state, float p_fraction) {
    const float at = bar_from + (bar_to - bar_from) * CLAMP(p_fraction, 0.0f, 1.0f);
    window->step(p_state, int(at * 1000.0f), true);
    last_draw_usec = OS::get_singleton()->get_ticks_usec();
}

Scope::Scope(const String &p_label) {
    if (window || paused || !EditorNode::get_singleton() || !Thread::is_main_thread() ||
            MessageQueue::get_singleton()->is_flushing()) {
        return;
    }
    active = true;
    bar_from = 0.0f;
    bar_to = 1.0f;
    window = memnew(EditorProgress("edf6_native_map", p_label, 1000));
    edf6_progress_hook = &report;
}

Scope::~Scope() {
    if (active) {
        edf6_progress_hook = nullptr;
        memdelete(window);
        window = nullptr;
        // Godot moves its only progress dialog into the front window and leaves it there.
        // A window that deletes itself would take it along, and the next save would crash.
        ProgressDialog *dialog = ProgressDialog::get_singleton();
        if (dialog && !dialog->is_visible() && dialog->get_parent() && dialog->get_parent() != EditorNode::get_singleton()) {
            dialog->reparent(EditorNode::get_singleton());
        }
    }
}

Pause::Pause() {
    before = paused;
    paused = true;
}

Pause::~Pause() {
    paused = before;
}

bool is_open() {
    return _can_draw();
}

void phase(const String &p_state, float p_from, float p_to) {
    bar_from = p_from;
    bar_to = p_to;
    if (_can_draw()) {
        _draw(p_state, 0.0f);
    }
}

void report(const String &p_state, float p_fraction) {
    if (_can_draw() && OS::get_singleton()->get_ticks_usec() - last_draw_usec >= 200000) {
        _draw(p_state, p_fraction);
    }
}

void run(const String &p_state, const std::function<void()> &p_job) {
    if (!_can_draw()) {
        p_job();
        return;
    }
    struct Work {
        const std::function<void()> *job = nullptr;
        SafeFlag done;
    } work;
    work.job = &p_job;
    const uint64_t started = OS::get_singleton()->get_ticks_usec();
    Thread thread;
    thread.start([](void *p_work) {
        Work *w = static_cast<Work *>(p_work);
        (*w->job)();
        w->done.set();
    },
            &work);
    while (!work.done.is_set()) {
        // The worker's rendering-server calls wait for this thread.
        RenderingServer::get_singleton()->sync();
        std::this_thread::yield(); // sleeping would delay every one of those calls
        const float seconds = float(OS::get_singleton()->get_ticks_usec() - started) / 1000000.0f;
        // The total is unknown: the bar only shows that work goes on.
        report(p_state + vformat(" (%d s)", int(seconds)), seconds / (seconds + 8.0f));
    }
    thread.wait_to_finish();
}

void preload_scene(const String &p_path, const String &p_state) {
    if (!_can_draw() || ResourceLoader::load_threaded_request(p_path, "", true, ResourceLoader::CACHE_MODE_REPLACE) != OK) {
        return;
    }
    float fraction = 0.0f;
    while (ResourceLoader::load_threaded_get_status(p_path, &fraction) == ResourceLoader::THREAD_LOAD_IN_PROGRESS) {
        RenderingServer::get_singleton()->sync();
        std::this_thread::yield(); // sleeping would delay every one of those calls
        report(p_state + vformat(" (%d%%)", int(fraction * 100.0f)), fraction);
    }
}

void release_preloaded(const String &p_path) {
    const ResourceLoader::ThreadLoadStatus status = ResourceLoader::load_threaded_get_status(p_path);
    if (status != ResourceLoader::THREAD_LOAD_INVALID_RESOURCE) {
        ResourceLoader::load_threaded_get(p_path);
    }
}

} // namespace EDF6Progress

#endif // TOOLS_ENABLED
