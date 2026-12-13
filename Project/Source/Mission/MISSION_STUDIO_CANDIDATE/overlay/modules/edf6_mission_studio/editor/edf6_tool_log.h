#pragma once

#ifdef TOOLS_ENABLED

#include "core/os/os.h"
#include "core/string/ustring.h"
#include "core/templates/list.h"
#include "core/templates/hash_map.h"

// One log file per editor session with every tool the editor runs: the command, how long it took, its exit code,
// what it printed and, for Python tools, everything they wrote to stderr (also when the caller reads only stdout)
// and the traceback of an error they did not catch. Kept in the editor's data folder, the newest KEEP sessions.
namespace EDF6ToolLog {

constexpr int KEEP = 20;

String path(); // The log of this session (created on first use).
String folder();

// OS::execute with the same arguments and result, written to the log.
Error execute(const String &p_path, const List<String> &p_arguments, String *r_pipe = nullptr, int *r_exitcode = nullptr,
        bool p_read_stderr = false, Mutex *p_pipe_mutex = nullptr, bool p_open_console = false);

// OS::create_process with the same arguments and result; `finished` writes what the tool left in the log once it
// has ended and returns the end of what it wrote to stderr (the traceback of a crash), empty when nothing.
Error create_process(const String &p_path, const List<String> &p_arguments, ProcessID *r_child_id = nullptr, bool p_open_console = false);
String finished(ProcessID p_child_id);

void note(const String &p_title, const String &p_text); // A line of the editor's own about a tool (a refusal, an error).
String last_lines(const String &p_text, int p_lines);

} // namespace EDF6ToolLog

#endif // TOOLS_ENABLED
