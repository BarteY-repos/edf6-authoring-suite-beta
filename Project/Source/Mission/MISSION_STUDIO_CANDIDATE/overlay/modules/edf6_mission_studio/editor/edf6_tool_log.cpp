#include "edf6_tool_log.h"

#ifdef TOOLS_ENABLED

#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/os/mutex.h"
#include "editor/file_system/editor_paths.h"

namespace {

Mutex log_mutex;
String session; // path of this session's log
int calls = 0;
struct Started {
    int call = 0;
    String errors; // stderr and traceback of a Python tool
    uint64_t started = 0;
};
HashMap<ProcessID, Started> running;
constexpr int CAP = 65536; // characters of output kept per call: the start and the end

// Runs a Python tool as it would run on its own, and copies what it writes to stderr, with the traceback of an
// error it did not catch, into a file the editor puts in its log: argv = [launcher, errors file, script, args...].
const char *LAUNCHER = R"PY(# Written by the EDF6 editor (edf6_tool_log.cpp); rewritten at each session.
import os
import runpy
import sys
import traceback

errors_path, script = sys.argv[1], sys.argv[2]


class _Tee:
    def __init__(self, *outs):
        self.outs = [o for o in outs if o is not None]

    def write(self, text):
        for out in self.outs:
            try:
                out.write(text)
                out.flush()
            except Exception:
                pass
        return len(text)

    def flush(self):
        for out in self.outs:
            try:
                out.flush()
            except Exception:
                pass

    def isatty(self):
        return False

    def __getattr__(self, name):
        return getattr(self.outs[0], name)


_log = open(errors_path, "a", encoding="utf-8", errors="replace")
sys.stderr = _Tee(sys.stderr, _log)
sys.argv = sys.argv[2:]
sys.path[0] = os.path.dirname(os.path.abspath(script))
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit:
    raise
except BaseException:
    traceback.print_exc()
    sys.exit(1)
)PY";

String _stamp(bool p_date) {
    const OS::DateTime d = OS::get_singleton()->get_datetime();
    return p_date ? vformat("%04d-%02d-%02d_%02d-%02d-%02d", d.year, int(d.month), d.day, d.hour, d.minute, d.second)
                  : vformat("%02d:%02d:%02d", d.hour, d.minute, d.second);
}

String _folder() {
    EditorPaths *paths = EditorPaths::get_singleton();
    return (paths ? paths->get_data_dir() : OS::get_singleton()->get_user_data_dir()).path_join("edf6_logs");
}

void _prune(const String &p_folder) {
    Ref<DirAccess> dir = DirAccess::open(p_folder);
    if (dir.is_null()) return;
    Vector<String> logs;
    for (const String &name : dir->get_files()) {
        if (name.begins_with("session_") && name.ends_with(".log")) logs.push_back(name);
        // stderr of a tool of an editor that was closed while it ran (another open editor may still be using its own)
        if (name.begins_with("call_") && name.ends_with(".txt") &&
                FileAccess::get_modified_time(p_folder.path_join(name)) + 86400 < uint64_t(OS::get_singleton()->get_unix_time())) {
            dir->remove(name);
        }
    }
    logs.sort();
    for (int i = 0; i + EDF6ToolLog::KEEP - 1 < logs.size(); i++) dir->remove(logs[i]); // room for this session
}

// The lock is held.
String _path() {
    if (!session.is_empty()) return session;
    const String folder = _folder();
    DirAccess::make_dir_recursive_absolute(folder);
    _prune(folder);
    session = folder.path_join(vformat("session_%s_%d.log", _stamp(true), OS::get_singleton()->get_process_id()));
    Ref<FileAccess> f = FileAccess::open(session, FileAccess::WRITE);
    if (f.is_valid()) f->store_string("EDF6 tool log: every tool this editor session ran, its exit code, output and errors.\n");
    Ref<FileAccess> launcher = FileAccess::open(folder.path_join("edf6_tool_launch.py"), FileAccess::WRITE);
    if (launcher.is_valid()) launcher->store_string(String::utf8(LAUNCHER));
    return session;
}

void _append(const String &p_text) {
    const String path = _path();
    Ref<FileAccess> f = FileAccess::open(path, FileAccess::READ_WRITE);
    if (f.is_null()) f = FileAccess::open(path, FileAccess::WRITE);
    if (f.is_null()) return;
    f->seek_end();
    f->store_string(p_text);
}

String _clip(const String &p_text) {
    if (p_text.length() <= CAP) return p_text;
    return p_text.substr(0, CAP / 2) + vformat("\n   [... %d characters left out ...]\n", p_text.length() - CAP) + p_text.substr(p_text.length() - CAP / 2);
}

String _indent(const String &p_text) {
    return "   | " + _clip(p_text.strip_edges(false, true)).replace("\r\n", "\n").replace("\n", "\n   | ") + "\n";
}

bool _is_python_script(const String &p_path, const List<String> &p_arguments) {
    return p_path.get_file().to_lower().begins_with("python") && !p_arguments.is_empty() &&
            p_arguments.front()->get().to_lower().ends_with(".py") && FileAccess::exists(p_arguments.front()->get());
}

// The lock is held. The arguments to run with and the file a Python tool's stderr goes to.
List<String> _prepare(const String &p_path, const List<String> &p_arguments, int p_call, String &r_errors) {
    _path();
    const String launcher = _folder().path_join("edf6_tool_launch.py");
    List<String> args;
    if (_is_python_script(p_path, p_arguments) && FileAccess::exists(launcher)) {
        r_errors = _folder().path_join(vformat("call_%d_%d.txt", p_call, OS::get_singleton()->get_process_id()));
        args.push_back(launcher);
        args.push_back(r_errors);
    }
    for (const String &arg : p_arguments) args.push_back(arg);
    return args;
}

String _command(const String &p_path, const List<String> &p_arguments) {
    String text = p_path.get_file();
    for (const String &arg : p_arguments) text += " " + (arg.contains(" ") ? "\"" + arg + "\"" : arg);
    return text;
}

String _take_errors(const String &p_errors) {
    if (p_errors.is_empty() || !FileAccess::exists(p_errors)) return String();
    const String text = FileAccess::get_file_as_string(p_errors);
    DirAccess::remove_absolute(p_errors);
    return text;
}

} // namespace

namespace EDF6ToolLog {

String folder() {
    return _folder();
}

String path() {
    MutexLock l(log_mutex);
    return _path();
}

Error execute(const String &p_path, const List<String> &p_arguments, String *r_pipe, int *r_exitcode, bool p_read_stderr,
        Mutex *p_pipe_mutex, bool p_open_console) {
    int call = 0;
    String errors;
    List<String> args;
    {
        MutexLock l(log_mutex);
        call = ++calls;
        args = _prepare(p_path, p_arguments, call, errors);
        _append(vformat("\n== %s #%d %s\n", _stamp(false), call, _command(p_path, p_arguments)));
    }
    String own;
    String *pipe = r_pipe ? r_pipe : &own;
    int own_code = -1;
    int *code = r_exitcode ? r_exitcode : &own_code;
    const uint64_t started = OS::get_singleton()->get_ticks_msec();
    const Error err = OS::get_singleton()->execute(p_path, args, pipe, code, p_read_stderr, p_pipe_mutex, p_open_console);
    const uint64_t took = OS::get_singleton()->get_ticks_msec() - started;
    const String stderr_text = _take_errors(errors);
    {
        MutexLock l(log_mutex);
        String text = err != OK ? vformat("   #%d could not be started (error %d) after %d ms\n", call, int(err), int(took))
                                : vformat("   #%d exit %d after %d ms\n", call, *code, int(took));
        if (!pipe->strip_edges().is_empty()) text += String("   -- output") + (p_read_stderr ? " and stderr" : "") + " --\n" + _indent(*pipe);
        if (!p_read_stderr && !stderr_text.strip_edges().is_empty()) text += "   -- stderr --\n" + _indent(stderr_text);
        _append(text);
    }
    return err;
}

Error create_process(const String &p_path, const List<String> &p_arguments, ProcessID *r_child_id, bool p_open_console) {
    Started job;
    List<String> args;
    {
        MutexLock l(log_mutex);
        job.call = ++calls;
        args = _prepare(p_path, p_arguments, job.call, job.errors);
        _append(vformat("\n== %s #%d (in the background) %s\n", _stamp(false), job.call, _command(p_path, p_arguments)));
    }
    job.started = OS::get_singleton()->get_ticks_msec();
    ProcessID pid = 0;
    const Error err = OS::get_singleton()->create_process(p_path, args, &pid, p_open_console);
    if (r_child_id) *r_child_id = pid;
    MutexLock l(log_mutex);
    if (err != OK || pid <= 0) {
        _append(vformat("   #%d could not be started (error %d)\n", job.call, int(err)));
    } else {
        running[pid] = job;
    }
    return err;
}

String finished(ProcessID p_child_id) {
    Started job;
    {
        MutexLock l(log_mutex);
        if (!running.has(p_child_id)) return String();
        job = running[p_child_id];
        running.erase(p_child_id);
    }
    const int code = OS::get_singleton()->get_process_exit_code(p_child_id);
    const String stderr_text = _take_errors(job.errors);
    MutexLock l(log_mutex);
    String text = vformat("   #%d (%s) exit %d after %d ms\n", job.call, _stamp(false), code,
            int(OS::get_singleton()->get_ticks_msec() - job.started));
    if (!stderr_text.strip_edges().is_empty()) text += "   -- stderr --\n" + _indent(stderr_text);
    _append(text);
    return last_lines(stderr_text, 12);
}

void note(const String &p_title, const String &p_text) {
    MutexLock l(log_mutex);
    _append(vformat("-- %s %s\n", _stamp(false), p_title) + _indent(p_text));
}

String last_lines(const String &p_text, int p_lines) {
    const Vector<String> lines = p_text.strip_edges().replace("\r\n", "\n").split("\n");
    String out;
    for (int i = MAX(0, lines.size() - p_lines); i < lines.size(); i++) out += (out.is_empty() ? "" : "\n") + lines[i];
    return out;
}

} // namespace EDF6ToolLog

#endif // TOOLS_ENABLED
