#include "edf6_mission_compiler.h"
#include "edf6_mission_numeric_policy.h"
#include "edf6_mission_rmpa_format.h"

#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/math/math_funcs.h"
#include "core/os/os.h"
#include "core/variant/array.h"

#include <atomic>

namespace {

class _MissionStudioPublishLockGuard {
    String lock_path;
    String owner_token;
    bool held = false;

    static String _new_token() {
        static std::atomic<uint64_t> serial{0};
        const uint64_t seq = serial.fetch_add(1, std::memory_order_relaxed);
        return String::num_int64(OS::get_singleton()->get_process_id()) + "-" +
                String::num_int64((int64_t)OS::get_singleton()->get_ticks_usec()) + "-" +
                String::num_int64((int64_t)seq);
    }

    static bool _write_owner(const String &p_dir, const String &p_token, String &r_error) {
        Dictionary owner;
        owner["schema"] = "EDF6_MISSION_STUDIO_PUBLISH_LOCK_V1";
        owner["pid"] = String::num_int64(OS::get_singleton()->get_process_id());
        owner["token"] = p_token;
        const String owner_path = p_dir.path_join("owner.json");
        Error err = OK;
        Ref<FileAccess> f = FileAccess::open(owner_path, FileAccess::WRITE, &err);
        if (f.is_null() || err != OK) {
            r_error = "Cannot write Mission Studio publish lock owner metadata: " + owner_path;
            return false;
        }
        if (!f->store_string(JSON::stringify(owner, "  ", false, true))) {
            r_error = "Cannot write Mission Studio publish lock owner metadata: " + owner_path;
            return false;
        }
        f->flush();
        if (f->get_error() != OK) {
            r_error = "Cannot flush Mission Studio publish lock owner metadata: " + owner_path;
            return false;
        }
        return true;
    }

    static bool _read_owner(const String &p_dir, int &r_pid, String &r_token, String &r_error) {
        const String owner_path = p_dir.path_join("owner.json");
        Error err = OK;
        Ref<FileAccess> f = FileAccess::open(owner_path, FileAccess::READ, &err);
        if (f.is_null() || err != OK) {
            r_error = "Mission Studio publish lock has no readable owner metadata: " + owner_path;
            return false;
        }
        const Variant parsed = JSON::parse_string(f->get_as_text());
        if (parsed.get_type() != Variant::DICTIONARY) {
            r_error = "Mission Studio publish lock owner metadata is not a JSON object: " + owner_path;
            return false;
        }
        const Dictionary owner = parsed;
        if (!owner.has("schema") || !owner.has("pid") || !owner.has("token")) {
            r_error = "Mission Studio publish lock owner metadata is incomplete: " + owner_path;
            return false;
        }
        const Variant schema_v = owner["schema"];
        const Variant pid_v = owner["pid"];
        const Variant token_v = owner["token"];
        if (schema_v.get_type() != Variant::STRING || pid_v.get_type() != Variant::STRING || token_v.get_type() != Variant::STRING ||
                String(schema_v) != "EDF6_MISSION_STUDIO_PUBLISH_LOCK_V1") {
            r_error = "Mission Studio publish lock owner metadata has invalid schema/types: " + owner_path;
            return false;
        }
        const String pid_text = String(pid_v);
        if (!pid_text.is_valid_int()) {
            r_error = "Mission Studio publish lock owner PID is invalid: " + owner_path;
            return false;
        }
        const int64_t pid64 = pid_text.to_int();
        if (pid64 <= 0 || pid64 > 2147483647LL || String(token_v).is_empty()) {
            r_error = "Mission Studio publish lock owner identity is invalid: " + owner_path;
            return false;
        }
        r_pid = (int)pid64;
        r_token = String(token_v);
        return true;
    }

    static bool _remove_residue(const String &p_dir, String &r_error) {
        const String owner_path = p_dir.path_join("owner.json");
        if (FileAccess::exists(owner_path)) {
            const Error owner_rm = DirAccess::remove_absolute(owner_path);
            if (owner_rm != OK) {
                r_error = "Cannot remove Mission Studio publish lock owner metadata: " + owner_path;
                return false;
            }
        }
        const Error dir_rm = DirAccess::remove_absolute(p_dir);
        if (dir_rm != OK) {
            r_error = "Cannot remove Mission Studio publish lock residue: " + p_dir;
            return false;
        }
        return true;
    }

public:
    bool acquire(const String &p_output_parent, String &r_error) {
        lock_path = p_output_parent.path_join(".edf6_mission_studio_publish.lock-r36r11");
        for (int attempt = 0; attempt < 2; attempt++) {
            owner_token = _new_token();
            const String claim_path = lock_path + ".claim." + owner_token;
            const Error mk = DirAccess::make_dir_absolute(claim_path);
            if (mk != OK) {
                r_error = "Cannot create Mission Studio publish lock claim: " + claim_path;
                return false;
            }
            String claim_error;
            if (!_write_owner(claim_path, owner_token, claim_error)) {
                String ignored;
                _remove_residue(claim_path, ignored);
                r_error = claim_error;
                return false;
            }
            const Error promote = DirAccess::rename_absolute(claim_path, lock_path);
            if (promote == OK) {
                held = true;
                return true;
            }
            String ignored;
            _remove_residue(claim_path, ignored);
            if (!DirAccess::dir_exists_absolute(lock_path)) {
                if (attempt == 0) continue;
                r_error = "Mission Studio publish lock disappeared during acquisition; retry the publish.";
                return false;
            }

            int owner_pid = 0;
            String existing_token;
            String owner_error;
            if (!_read_owner(lock_path, owner_pid, existing_token, owner_error)) {
                r_error = owner_error + " Refusing to guess whether the lock is stale; verify no Mission Studio publish is active before manual cleanup.";
                return false;
            }
            if (OS::get_singleton()->is_process_running(owner_pid)) {
                r_error = "Another Mission Studio publish is already active (PID " + itos(owner_pid) + "): " + lock_path;
                return false;
            }

            const String stale_path = lock_path + ".stale." + owner_token;
            const Error quarantine = DirAccess::rename_absolute(lock_path, stale_path);
            if (quarantine != OK) {
                if (!DirAccess::dir_exists_absolute(lock_path) && attempt == 0) continue;
                r_error = "Detected a stale Mission Studio publish lock but could not quarantine it safely: " + lock_path;
                return false;
            }
            String stale_cleanup_error;
            if (!_remove_residue(stale_path, stale_cleanup_error)) {
                r_error = stale_cleanup_error;
                return false;
            }
        }
        r_error = "Cannot acquire Mission Studio publish lock after stale-lock recovery: " + lock_path;
        return false;
    }

    bool release(String &r_error) {
        if (!held) return true;
        int owner_pid = 0;
        String current_token;
        String owner_error;
        if (!_read_owner(lock_path, owner_pid, current_token, owner_error)) {
            r_error = owner_error;
            return false;
        }
        if (owner_pid != OS::get_singleton()->get_process_id() || current_token != owner_token) {
            r_error = "Mission Studio publish lock ownership changed unexpectedly; refusing to remove another publisher's lock: " + lock_path;
            return false;
        }
        const String released_path = lock_path + ".released." + _new_token();
        const Error quarantine = DirAccess::rename_absolute(lock_path, released_path);
        if (quarantine != OK) {
            r_error = "Mission Studio publish completed but its publish lock could not be released atomically: " + lock_path;
            return false;
        }
        held = false;
        String cleanup_error;
        if (!_remove_residue(released_path, cleanup_error)) {
            r_error = "Mission Studio publish completed and the lock was released, but lock residue cleanup failed: " + cleanup_error;
            return false;
        }
        return true;
    }

    ~_MissionStudioPublishLockGuard() {
        if (held) {
            String ignored;
            release(ignored);
        }
    }
};

static String _escape_as(const String &p_text) {
    return p_text.replace("\\", "\\\\").replace("\"", "\\\"").replace("\r", "\\r").replace("\n", "\\n");
}

static String _q(const String &p_text) { return "\"" + _escape_as(p_text) + "\""; }

static String _f(float p_value) {
    String s = String::num_real(p_value, true);
    if (!s.contains_char('.') && !s.contains_char('e') && !s.contains_char('E')) s += ".0";
    return s + "f";
}

static String _safe_component(const String &p_text) {
    String out;
    for (int i = 0; i < p_text.length(); i++) {
        const char32_t c = p_text[i];
        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-') out += String::chr(c);
        else out += "_";
    }
    return out.is_empty() ? String("Mission") : out;
}

static bool _is_safe_path_component(const String &p_text) {
    if (p_text.is_empty() || p_text != p_text.strip_edges() || p_text == "." || p_text == ".." || p_text.ends_with(".") || p_text.ends_with(" ")) return false;
    for (int i = 0; i < p_text.length(); i++) {
        const char32_t c = p_text[i];
        if (c < 32 || c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' || c == '"' || c == '<' || c == '>' || c == '|') return false;
    }
    const String upper = p_text.to_upper();
    const String base = upper.get_basename();
    if (base == "CON" || base == "PRN" || base == "AUX" || base == "NUL" || base == "CLOCK$") return false;
    if (base.length() == 4 && (base.begins_with("COM") || base.begins_with("LPT")) && base[3] >= '1' && base[3] <= '9') return false;
    return true;
}

static String _safe_symbol(const String &p_text, const String &p_prefix) {
    String out = p_prefix;
    for (int i = 0; i < p_text.length(); i++) {
        const char32_t c = p_text[i];
        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_') out += String::chr(c);
        else out += "_";
    }
    return out;
}

static Vector3 _forward(Node3D *p_node) {
    if (!p_node) return Vector3(0, 0, -1);
    Vector3 f = -p_node->get_global_transform().basis.get_column(2);
    if (!Math::is_finite(f.x) || !Math::is_finite(f.y) || !Math::is_finite(f.z) || f.length_squared() < 0.000001f) return Vector3(0, 0, -1);
    return f.normalized();
}

static bool _is_finite_vec3(const Vector3 &p_v) {
    return Math::is_finite(p_v.x) && Math::is_finite(p_v.y) && Math::is_finite(p_v.z);
}

static Array _vec3_json(const Vector3 &p_v) {
    Array a; a.push_back(p_v.x); a.push_back(p_v.y); a.push_back(p_v.z); return a;
}

static bool _write_text(const String &p_path, const String &p_text, String &r_error) {
    Error err = OK;
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::WRITE, &err);
    if (f.is_null() || err != OK) { r_error = "Cannot create text output: " + p_path + " (error " + itos(err) + ")"; return false; }
    if (!f->store_string(p_text)) { r_error = "Failed writing text output: " + p_path; return false; }
    return true;
}

static bool _write_bytes(const String &p_path, const Vector<uint8_t> &p_data, String &r_error) {
    Error err = OK;
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::WRITE, &err);
    if (f.is_null() || err != OK) { r_error = "Cannot create binary output: " + p_path + " (error " + itos(err) + ")"; return false; }
    if (!f->store_buffer(p_data)) { r_error = "Failed writing binary output: " + p_path; return false; }
    return true;
}

static bool _mission_remove_tree(const String &p_path, String &r_error) {
    if (FileAccess::exists(p_path)) {
        const Error e = DirAccess::remove_absolute(p_path);
        if (e != OK) { r_error = "Cannot remove stale mission output file: " + p_path; return false; }
        return true;
    }
    if (!DirAccess::dir_exists_absolute(p_path)) return true;
    Ref<DirAccess> d = DirAccess::open(p_path);
    if (d.is_null()) { r_error = "Cannot open stale mission output directory: " + p_path; return false; }
    d->list_dir_begin();
    while (true) {
        const String name = d->get_next();
        if (name.is_empty()) break;
        if (name == "." || name == "..") continue;
        if (!_mission_remove_tree(p_path.path_join(name), r_error)) { d->list_dir_end(); return false; }
    }
    d->list_dir_end();
    const Error e = DirAccess::remove_absolute(p_path);
    if (e != OK) { r_error = "Cannot remove stale mission output directory: " + p_path; return false; }
    return true;
}

static bool _mission_copy_file(const String &p_src, const String &p_dst, String &r_error) {
    const Error mk = DirAccess::make_dir_recursive_absolute(p_dst.get_base_dir());
    if (mk != OK && mk != ERR_ALREADY_EXISTS) { r_error = "Cannot create mission workspace directory for: " + p_dst; return false; }
    const Error e = DirAccess::copy_absolute(p_src, p_dst);
    if (e != OK) { r_error = "Cannot copy mission workspace file: " + p_src + " -> " + p_dst; return false; }
    return true;
}

static bool _mission_copy_tree(const String &p_src, const String &p_dst, String &r_error) {
    if (FileAccess::exists(p_src)) return _mission_copy_file(p_src, p_dst, r_error);
    if (!DirAccess::dir_exists_absolute(p_src)) { r_error = "Mission workspace source does not exist: " + p_src; return false; }
    const Error mk = DirAccess::make_dir_recursive_absolute(p_dst);
    if (mk != OK && mk != ERR_ALREADY_EXISTS) { r_error = "Cannot create mission workspace staging directory: " + p_dst; return false; }
    Ref<DirAccess> d = DirAccess::open(p_src);
    if (d.is_null()) { r_error = "Cannot open mission workspace source directory: " + p_src; return false; }
    d->list_dir_begin();
    while (true) {
        const String name = d->get_next();
        if (name.is_empty()) break;
        if (name == "." || name == "..") continue;
        const String src = p_src.path_join(name);
        const String dst = p_dst.path_join(name);
        if (d->current_is_dir()) {
            if (!_mission_copy_tree(src, dst, r_error)) { d->list_dir_end(); return false; }
        } else {
            if (!_mission_copy_file(src, dst, r_error)) { d->list_dir_end(); return false; }
        }
    }
    d->list_dir_end();
    return true;
}

static bool _mission_remove_dir_if_empty(const String &p_path, String &r_error) {
    if (!DirAccess::dir_exists_absolute(p_path)) return true;
    Ref<DirAccess> d = DirAccess::open(p_path);
    if (d.is_null()) { r_error = "Cannot inspect mission workspace directory: " + p_path; return false; }
    d->list_dir_begin();
    while (true) {
        const String name = d->get_next();
        if (name.is_empty()) break;
        if (name == "." || name == "..") continue;
        d->list_dir_end();
        return true;
    }
    d->list_dir_end();
    const Error e = DirAccess::remove_absolute(p_path);
    if (e != OK) { r_error = "Cannot remove empty mission workspace directory: " + p_path; return false; }
    return true;
}


static bool _mission_promote_tree(const String &p_staging, const String &p_final, const String &p_backup, String &r_error) {
    const bool had_final = FileAccess::exists(p_final) || DirAccess::dir_exists_absolute(p_final);
    if (had_final) {
        const Error backup = DirAccess::rename_absolute(p_final, p_backup);
        if (backup != OK) { r_error = "Cannot move previous mission Build aside before promotion: " + p_final; return false; }
    }
    const Error promote = DirAccess::rename_absolute(p_staging, p_final);
    if (promote != OK) {
        String cleanup_error;
        _mission_remove_tree(p_staging, cleanup_error);
        if (had_final) {
            const Error restore = DirAccess::rename_absolute(p_backup, p_final);
            if (restore != OK) r_error = "Cannot promote mission Build and previous output restore also failed: " + p_backup + " -> " + p_final;
            else r_error = "Cannot atomically promote mission Build: " + p_staging + " -> " + p_final;
        } else {
            r_error = "Cannot atomically promote mission Build: " + p_staging + " -> " + p_final;
        }
        return false;
    }
    if (had_final) {
        String cleanup_error;
        _mission_remove_tree(p_backup, cleanup_error);
    }
    return true;
}


static bool _mission_path_exists(const String &p_path) {
    return FileAccess::exists(p_path) || DirAccess::dir_exists_absolute(p_path);
}

static String _mission_publish_intent_binding(const String &p_final_a, const String &p_final_b, bool p_had_a, bool p_had_b) {
    // Redundant canonical binding for accidental/corruption detection. This is not authentication.
    return String("pair-v2\n") + p_final_a + "\n" + p_final_b + "\n" + (p_had_a ? "1" : "0") + "\n" + (p_had_b ? "1" : "0");
}

static bool _mission_find_legacy_publish_journal(const String &p_output_parent, String &r_found, String &r_error) {
    r_found = "";
    Ref<DirAccess> d = DirAccess::open(p_output_parent);
    if (d.is_null()) { r_error = "Cannot inspect Mission Studio output parent for interrupted legacy transactions: " + p_output_parent; return false; }
    d->list_dir_begin();
    while (true) {
        const String name = d->get_next();
        if (name.is_empty()) break;
        if (d->current_is_dir()) continue;
        const String lower = name.to_lower();
        if (lower.ends_with(".txn-r36r7.json") || lower.ends_with(".txn-r36r8.json")) {
            r_found = p_output_parent.path_join(name);
            d->list_dir_end();
            return true;
        }
    }
    d->list_dir_end();
    return true;
}

static bool _mission_write_publish_journal(const String &p_journal, const String &p_final_a, const String &p_final_b, bool p_had_a, bool p_had_b, String &r_error) {
    const String journal_tmp = p_journal + ".tmp";
    String cleanup_error;
    if (!_mission_remove_tree(journal_tmp, cleanup_error)) { r_error = cleanup_error; return false; }
    Dictionary journal;
    journal["schema"] = "EDF6_MISSION_STUDIO_PUBLISH_TXN_V2";
    journal["kind"] = "mission_pair";
    journal["final_build"] = p_final_a;
    journal["final_workspace"] = p_final_b;
    journal["had_build"] = p_had_a;
    journal["had_workspace"] = p_had_b;
    journal["intent_binding"] = _mission_publish_intent_binding(p_final_a, p_final_b, p_had_a, p_had_b);
    if (!_write_text(journal_tmp, JSON::stringify(journal, "  ", false, true), r_error)) return false;
    const Error promote = DirAccess::rename_absolute(journal_tmp, p_journal);
    if (promote != OK) {
        _mission_remove_tree(journal_tmp, cleanup_error);
        r_error = "Cannot publish Mission Studio transaction journal before output promotion: " + p_journal;
        return false;
    }
    return true;
}

static bool _mission_read_publish_journal(const String &p_journal, const String &p_final_a, const String &p_final_b, bool &r_had_a, bool &r_had_b, String &r_error) {
    if (!FileAccess::exists(p_journal)) return false;
    Error err = OK;
    Ref<FileAccess> f = FileAccess::open(p_journal, FileAccess::READ, &err);
    if (f.is_null() || err != OK) { r_error = "Cannot read Mission Studio transaction journal: " + p_journal; return false; }
    Variant parsed = JSON::parse_string(f->get_as_text());
    if (parsed.get_type() != Variant::DICTIONARY) { r_error = "Mission Studio transaction journal is not a JSON object: " + p_journal; return false; }
    const Dictionary journal = parsed;
    if (!journal.has("schema") || !journal.has("kind") || !journal.has("final_build") || !journal.has("final_workspace") || !journal.has("had_build") || !journal.has("had_workspace") || !journal.has("intent_binding")) {
        r_error = "Mission Studio transaction journal is incomplete; refusing recovery without modifying publish outputs: " + p_journal;
        return false;
    }
    const Variant schema_v = journal["schema"];
    const Variant kind_v = journal["kind"];
    const Variant build_v = journal["final_build"];
    const Variant workspace_v = journal["final_workspace"];
    const Variant had_build_v = journal["had_build"];
    const Variant had_workspace_v = journal["had_workspace"];
    const Variant binding_v = journal["intent_binding"];
    if (schema_v.get_type() != Variant::STRING || kind_v.get_type() != Variant::STRING || build_v.get_type() != Variant::STRING || workspace_v.get_type() != Variant::STRING || had_build_v.get_type() != Variant::BOOL || had_workspace_v.get_type() != Variant::BOOL || binding_v.get_type() != Variant::STRING) {
        r_error = "Mission Studio transaction journal has invalid field types; refusing recovery without modifying publish outputs: " + p_journal;
        return false;
    }
    if (String(schema_v) != "EDF6_MISSION_STUDIO_PUBLISH_TXN_V2" || String(kind_v) != "mission_pair") { r_error = "Unknown or incompatible Mission Studio transaction journal schema/kind: " + p_journal; return false; }
    if (String(build_v) != p_final_a || String(workspace_v) != p_final_b) { r_error = "Mission Studio transaction journal targets do not match the requested publish outputs; refusing recovery."; return false; }
    const String expected_binding = _mission_publish_intent_binding(String(build_v), String(workspace_v), bool(had_build_v), bool(had_workspace_v));
    if (String(binding_v) != expected_binding) { r_error = "Mission Studio transaction journal integrity binding mismatch; refusing recovery without modifying publish outputs: " + p_journal; return false; }
    r_had_a = bool(had_build_v);
    r_had_b = bool(had_workspace_v);
    return true;
}

static bool _mission_restore_original_side(const String &p_stage, const String &p_final, const String &p_backup, bool p_had_original, String &r_error) {
    const bool has_backup = _mission_path_exists(p_backup);
    const bool has_final = _mission_path_exists(p_final);
    String cleanup_error;
    if (p_had_original) {
        if (has_backup) {
            if (has_final && !_mission_remove_tree(p_final, cleanup_error)) { r_error = cleanup_error; return false; }
            const Error restore = DirAccess::rename_absolute(p_backup, p_final);
            if (restore != OK) { r_error = "Cannot restore pre-crash Mission Studio output: " + p_backup + " -> " + p_final; return false; }
        } else if (!has_final) {
            r_error = "Interrupted Mission Studio publish lost both the original output and its backup; refusing destructive recovery: " + p_final;
            return false;
        }
    } else {
        if (has_backup) { r_error = "Interrupted Mission Studio publish has an unexpected backup for an output that did not previously exist: " + p_backup; return false; }
        if (has_final && !_mission_remove_tree(p_final, cleanup_error)) { r_error = cleanup_error; return false; }
    }
    if (_mission_path_exists(p_stage) && !_mission_remove_tree(p_stage, cleanup_error)) { r_error = cleanup_error; return false; }
    return true;
}

static bool _mission_recover_publish_pair(const String &p_stage_a, const String &p_final_a, const String &p_backup_a, const String &p_stage_b, const String &p_final_b, const String &p_backup_b, const String &p_journal, String &r_error) {
    const String journal_tmp = p_journal + ".tmp";
    String cleanup_error;
    if (!FileAccess::exists(p_journal)) {
        // A journal temp cannot precede any output rename; discard it safely.
        if (_mission_path_exists(journal_tmp) && !_mission_remove_tree(journal_tmp, cleanup_error)) { r_error = cleanup_error; return false; }
        // Pre-journal releases may leave backups. Never guess their ownership or delete them.
        if (_mission_path_exists(p_backup_a) || _mission_path_exists(p_backup_b)) {
            r_error = "Unjournaled interrupted Mission Studio publish detected. Existing backup output was preserved; manual recovery is required before republish.";
            return false;
        }
        // Staging without a journal means the process died before commit began.
        if (_mission_path_exists(p_stage_a) && !_mission_remove_tree(p_stage_a, cleanup_error)) { r_error = cleanup_error; return false; }
        if (_mission_path_exists(p_stage_b) && !_mission_remove_tree(p_stage_b, cleanup_error)) { r_error = cleanup_error; return false; }
        return true;
    }

    bool had_a = false, had_b = false;
    String journal_error;
    if (!_mission_read_publish_journal(p_journal, p_final_a, p_final_b, had_a, had_b, journal_error)) { r_error = journal_error; return false; }

    const bool stage_a = _mission_path_exists(p_stage_a);
    const bool stage_b = _mission_path_exists(p_stage_b);
    const bool final_a = _mission_path_exists(p_final_a);
    const bool final_b = _mission_path_exists(p_final_b);

    if (!stage_a && !stage_b && final_a && final_b) {
        // Both renames completed. A crash during backup cleanup is finalized forward.
        if (_mission_path_exists(p_backup_a) && !_mission_remove_tree(p_backup_a, cleanup_error)) { r_error = cleanup_error; return false; }
        if (_mission_path_exists(p_backup_b) && !_mission_remove_tree(p_backup_b, cleanup_error)) { r_error = cleanup_error; return false; }
    } else {
        // Any remaining stage means the pair did not commit. Restore the exact pre-transaction state.
        if (!_mission_restore_original_side(p_stage_a, p_final_a, p_backup_a, had_a, r_error)) return false;
        if (!_mission_restore_original_side(p_stage_b, p_final_b, p_backup_b, had_b, r_error)) return false;
    }

    if (_mission_path_exists(journal_tmp) && !_mission_remove_tree(journal_tmp, cleanup_error)) { r_error = cleanup_error; return false; }
    if (FileAccess::exists(p_journal)) {
        const Error e = DirAccess::remove_absolute(p_journal);
        if (e != OK) { r_error = "Recovered Mission Studio outputs but could not remove transaction journal: " + p_journal; return false; }
    }
    return true;
}

static bool _mission_promote_pair(const String &p_stage_a, const String &p_final_a, const String &p_backup_a, const String &p_stage_b, const String &p_final_b, const String &p_backup_b, const String &p_journal, String &r_error) {
    const bool had_a = FileAccess::exists(p_final_a) || DirAccess::dir_exists_absolute(p_final_a);
    const bool had_b = FileAccess::exists(p_final_b) || DirAccess::dir_exists_absolute(p_final_b);
    bool backed_a = false;
    bool backed_b = false;

    if (!_mission_write_publish_journal(p_journal, p_final_a, p_final_b, had_a, had_b, r_error)) return false;

    if (had_a) {
        const Error e = DirAccess::rename_absolute(p_final_a, p_backup_a);
        if (e != OK) { r_error = "Cannot move previous mission Build aside before paired promotion: " + p_final_a; return false; }
        backed_a = true;
    }
    if (had_b) {
        const Error e = DirAccess::rename_absolute(p_final_b, p_backup_b);
        if (e != OK) {
            if (backed_a) {
                const Error restore_a = DirAccess::rename_absolute(p_backup_a, p_final_a);
                if (restore_a != OK) r_error = "Cannot stage paired promotion and restoring previous mission Build also failed: " + p_backup_a + " -> " + p_final_a;
                else r_error = "Cannot move previous MissionPack workspace aside before paired promotion: " + p_final_b;
            } else {
                r_error = "Cannot move previous MissionPack workspace aside before paired promotion: " + p_final_b;
            }
            return false;
        }
        backed_b = true;
    }

    const Error promote_a = DirAccess::rename_absolute(p_stage_a, p_final_a);
    if (promote_a != OK) {
        if (backed_b) DirAccess::rename_absolute(p_backup_b, p_final_b);
        if (backed_a) DirAccess::rename_absolute(p_backup_a, p_final_a);
        String cleanup_error;
        _mission_remove_tree(p_stage_a, cleanup_error);
        _mission_remove_tree(p_stage_b, cleanup_error);
        r_error = "Cannot promote mission Build during paired publish: " + p_stage_a + " -> " + p_final_a;
        return false;
    }

    const Error promote_b = DirAccess::rename_absolute(p_stage_b, p_final_b);
    if (promote_b != OK) {
        String cleanup_error;
        if (!_mission_remove_tree(p_final_a, cleanup_error)) {
            r_error = "MissionPack promotion failed and newly promoted mission Build could not be rolled back: " + cleanup_error;
            return false;
        }
        bool restore_ok = true;
        if (backed_a && DirAccess::rename_absolute(p_backup_a, p_final_a) != OK) restore_ok = false;
        if (backed_b && DirAccess::rename_absolute(p_backup_b, p_final_b) != OK) restore_ok = false;
        _mission_remove_tree(p_stage_b, cleanup_error);
        if (!restore_ok) r_error = "MissionPack promotion failed and restoring one or more previous outputs also failed.";
        else r_error = "Cannot promote MissionPack workspace during paired publish: " + p_stage_b + " -> " + p_final_b;
        return false;
    }

    String cleanup_error;
    if (backed_a && !_mission_remove_tree(p_backup_a, cleanup_error)) { r_error = cleanup_error; return false; }
    if (backed_b && !_mission_remove_tree(p_backup_b, cleanup_error)) { r_error = cleanup_error; return false; }
    if (FileAccess::exists(p_journal)) {
        const Error journal_remove = DirAccess::remove_absolute(p_journal);
        if (journal_remove != OK) { r_error = "Mission Studio outputs were promoted but the transaction journal could not be cleared: " + p_journal; return false; }
    }
    return true;
}


static bool _read_file_bytes(const String &p_path, Vector<uint8_t> &r_data, String &r_error) {
    Error err = OK;
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::READ, &err);
    if (f.is_null() || err != OK) { r_error = "Cannot read binary authoring input: " + p_path + " (error " + itos(err) + ")"; return false; }
    const uint64_t length = f->get_length();
    if (length > 64 * 1024 * 1024) { r_error = "Thumbnail DDS exceeds 64 MiB safety limit: " + p_path; return false; }
    r_data.resize(int(length));
    if (length > 0) { const uint64_t got = f->get_buffer(r_data.ptrw(), length); if (got != length) { r_error = "Short read for thumbnail DDS: " + p_path; return false; } }
    return true;
}

static uint32_t _read_le32_safe(const Vector<uint8_t> &p_data, int p_offset) {
    if (p_offset < 0 || p_offset + 4 > p_data.size()) return 0;
    const uint8_t *r = p_data.ptr();
    return uint32_t(r[p_offset]) | (uint32_t(r[p_offset + 1]) << 8) | (uint32_t(r[p_offset + 2]) << 16) | (uint32_t(r[p_offset + 3]) << 24);
}

static bool _validate_thumbnail_dds(const Vector<uint8_t> &p_data, int &r_width, int &r_height, String &r_error) {
    if (p_data.size() < 128 || p_data[0] != 'D' || p_data[1] != 'D' || p_data[2] != 'S' || p_data[3] != ' ') { r_error = "Thumbnail must be a raw DDS file (DDS magic missing)."; return false; }
    if (_read_le32_safe(p_data, 4) != 124) { r_error = "Thumbnail DDS header size must be 124 bytes."; return false; }
    r_height = int(_read_le32_safe(p_data, 12)); r_width = int(_read_le32_safe(p_data, 16));
    // All 288 mission-list images checked (game archive + EDF5 ports) are 440x220 DXT1, with or without mips.
    if (r_width != 440 || r_height != 220) { r_error = vformat("Thumbnail must be 440x220 pixels like the game's own mission images (this file is %dx%d).", r_width, r_height); return false; }
    if ((_read_le32_safe(p_data, 80) & 4u) == 0 || p_data[84] != 'D' || p_data[85] != 'X' || p_data[86] != 'T' || p_data[87] != '1' || (_read_le32_safe(p_data, 112) & 0xfe00u) != 0) { r_error = "Thumbnail must be saved as DDS DXT1 (BC1), 2D texture."; return false; }
    const uint32_t mips = (_read_le32_safe(p_data, 8) & 0x20000u) ? MAX(1u, uint32_t(_read_le32_safe(p_data, 28))) : 1u;
    if (mips > 9) { r_error = "Thumbnail DDS mip count is invalid."; return false; }
    int64_t need = 128; int w = r_width, h = r_height;
    for (uint32_t i = 0; i < mips; i++) { need += int64_t(MAX(1, (w + 3) / 4)) * MAX(1, (h + 3) / 4) * 8; w = MAX(1, w / 2); h = MAX(1, h / 2); }
    if (p_data.size() < need) { r_error = vformat("Thumbnail DDS is truncated: %d of %d bytes.", int64_t(p_data.size()), need); return false; }
    return true;
}

static bool _read_json_dict(const String &p_path, Dictionary &r_dict, String &r_error) {
    if (!FileAccess::exists(p_path)) { r_dict = Dictionary(); return true; }
    Error err = OK; Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::READ, &err);
    if (f.is_null() || err != OK) { r_error = "Cannot read JSON: " + p_path; return false; }
    Variant parsed = JSON::parse_string(f->get_as_text());
    if (parsed.get_type() != Variant::DICTIONARY) { r_error = "Expected JSON object: " + p_path; return false; }
    r_dict = parsed; return true;
}

static String _donor_pack_hint(const String &p_target_pack) {
    if (p_target_pack == "MissionPack07") return "MissionPack03";
    if (p_target_pack == "MissionPack08") return "MissionPack04";
    return String();
}

static Dictionary _mission_titles(const EDF6MissionCompiler::ProjectIR &p) {
    Dictionary d;
    d["EN"] = p.display_title;
    d["JA"] = p.title_ja.strip_edges().is_empty() ? p.display_title : p.title_ja;
    d["KR"] = p.title_kr.strip_edges().is_empty() ? p.display_title : p.title_kr;
    d["CN"] = p.title_cn.strip_edges().is_empty() ? p.display_title : p.title_cn;
    d["SC"] = p.title_sc.strip_edges().is_empty() ? p.display_title : p.title_sc;
    return d;
}

static Dictionary _mission_descriptions(const EDF6MissionCompiler::ProjectIR &p) {
    Dictionary d;
    d["EN"] = p.display_description;
    d["JA"] = p.description_ja.strip_edges().is_empty() ? p.display_description : p.description_ja;
    d["KR"] = p.description_kr.strip_edges().is_empty() ? p.display_description : p.description_kr;
    d["CN"] = p.description_cn.strip_edges().is_empty() ? p.display_description : p.description_cn;
    d["SC"] = p.description_sc.strip_edges().is_empty() ? p.display_description : p.description_sc;
    return d;
}

static Dictionary _pack_titles(const EDF6MissionCompiler::ProjectIR &p) {
    Dictionary d;
    if (p.pack_title.strip_edges().is_empty()) return d;
    d["EN"] = p.pack_title;
    d["JA"] = p.pack_title_ja.strip_edges().is_empty() ? p.pack_title : p.pack_title_ja;
    d["KR"] = p.pack_title_kr.strip_edges().is_empty() ? p.pack_title : p.pack_title_kr;
    d["CN"] = p.pack_title_cn.strip_edges().is_empty() ? p.pack_title : p.pack_title_cn;
    return d;
}

static bool _prepare_pack_workspace(const EDF6MissionCompiler::ProjectIR &p, const String &p_output_parent, const String &p_project_json, const String &p_ac, const Vector<uint8_t> &p_rmpa, String &r_pack_root, String &r_staging_root, String &r_backup_root, int &r_slot_count, String &r_error) {
    const String final_pack_root = p_output_parent.path_join("EDF6_MissionPack_" + _safe_component(p.target_pack) + "_Workspace");
    const String staging_root = final_pack_root + ".tmp-r36r6";
    const String backup_root = final_pack_root + ".bak-r36r6";
    String cleanup_error;
    if (!_mission_remove_tree(staging_root, cleanup_error)) { r_error = cleanup_error; return false; }
    if (!_mission_remove_tree(backup_root, cleanup_error)) { r_error = cleanup_error; return false; }

    const bool had_workspace = FileAccess::exists(final_pack_root) || DirAccess::dir_exists_absolute(final_pack_root);
    if (had_workspace) {
        if (!_mission_copy_tree(final_pack_root, staging_root, r_error)) { _mission_remove_tree(staging_root, cleanup_error); return false; }
    } else {
        const Error mk = DirAccess::make_dir_recursive_absolute(staging_root);
        if (mk != OK && mk != ERR_ALREADY_EXISTS) { r_error = "Cannot create MissionPack workspace staging directory: " + staging_root; return false; }
    }

    const String slots_root = staging_root.path_join("AuthoringSlots");
    const String slot_root = slots_root.path_join(_safe_component(p.target_slot));
    // The updated slot is canonical: stale/foreign files from an earlier publish must not survive.
    if (!_mission_remove_tree(slot_root, cleanup_error)) { _mission_remove_tree(staging_root, cleanup_error); r_error = cleanup_error; return false; }
    if (DirAccess::make_dir_recursive_absolute(slot_root) != OK) { _mission_remove_tree(staging_root, cleanup_error); r_error = "Cannot create MissionPack authoring slot: " + slot_root; return false; }
    if (!_write_text(slot_root.path_join("MISSION.AC"), p_ac, r_error) || !_write_bytes(slot_root.path_join("MISSION.RMPA"), p_rmpa, r_error) || !_write_text(slot_root.path_join("MISSION_PROJECT.json"), p_project_json, r_error)) { _mission_remove_tree(staging_root, cleanup_error); return false; }

    const String manifest_path = staging_root.path_join("MISSION_PACK_PROJECT.json");
    Dictionary manifest;
    if (!_read_json_dict(manifest_path, manifest, r_error)) { _mission_remove_tree(staging_root, cleanup_error); return false; }
    if (!manifest.is_empty()) {
        const String schema = String(manifest.get("schema", ""));
        if (schema != "EDF6_MISSION_PACK_PROJECT_V1" && schema != "EDF6_MISSION_PACK_PROJECT_V2" && schema != "EDF6_MISSION_PACK_PROJECT_V3") { _mission_remove_tree(staging_root, cleanup_error); r_error = "Existing MissionPack workspace has unknown schema: " + manifest_path; return false; }
        if (String(manifest.get("target_pack", "")) != p.target_pack) { _mission_remove_tree(staging_root, cleanup_error); r_error = "Existing MissionPack workspace targets a different pack."; return false; }
        manifest["schema"] = "EDF6_MISSION_PACK_PROJECT_V3";
    } else {
        manifest["schema"] = "EDF6_MISSION_PACK_PROJECT_V3";
        manifest["authoring"] = "EDF6_NATIVE_MULTI_SLOT_PACK_WITH_METADATA_AND_THUMBNAILS";
        manifest["target_pack"] = p.target_pack;
        manifest["donor_pack_hint"] = _donor_pack_hint(p.target_pack);
        manifest["deployment_model"] = "clone_complete_runtime_qualified_donor__rebase_metadata__overlay_authored_slots";
        manifest["slots"] = Array();
    }

    Array slots = manifest.get("slots", Array());
    Dictionary entry; entry["slot"] = p.target_slot; entry["mission_id"] = p.mission_id; entry["display_title"] = p.display_title; entry["display_description"] = p.display_description; entry["localized_titles"] = _mission_titles(p); entry["localized_descriptions"] = _mission_descriptions(p); entry["metadata_enabled"] = true; entry["map_family"] = p.map_family; entry["weather"] = p.weather;
    entry["payload_rel"] = String("AuthoringSlots/") + _safe_component(p.target_slot);
    entry["mission_ac_sha256"] = FileAccess::get_sha256(slot_root.path_join("MISSION.AC")).to_lower();
    entry["mission_rmpa_sha256"] = FileAccess::get_sha256(slot_root.path_join("MISSION.RMPA")).to_lower();
    entry["mission_rmpa_bytes"] = p_rmpa.size();
    entry["thumbnail_enabled"] = false;
    const String thumb_rel = String("ThumbnailSources/") + _safe_component(p.target_slot) + ".dds";
    const String thumb_dst = staging_root.path_join(thumb_rel);
    // Republish is canonical: clearing a thumbnail removes any stale prior source for this slot.
    if (!_mission_remove_tree(thumb_dst, cleanup_error)) { _mission_remove_tree(staging_root, cleanup_error); r_error = cleanup_error; return false; }
    if (!p.thumbnail_source_path.strip_edges().is_empty()) {
        Vector<uint8_t> thumbnail; int thumb_w = 0; int thumb_h = 0;
        if (!_read_file_bytes(p.thumbnail_source_path, thumbnail, r_error)) { _mission_remove_tree(staging_root, cleanup_error); return false; }
        if (!_validate_thumbnail_dds(thumbnail, thumb_w, thumb_h, r_error)) { _mission_remove_tree(staging_root, cleanup_error); r_error = "Invalid thumbnail for slot " + p.target_slot + ": " + r_error; return false; }
        const String thumb_dir = staging_root.path_join("ThumbnailSources");
        if (DirAccess::make_dir_recursive_absolute(thumb_dir) != OK) { _mission_remove_tree(staging_root, cleanup_error); r_error = "Cannot create MissionPack thumbnail source directory: " + thumb_dir; return false; }
        if (!_write_bytes(thumb_dst, thumbnail, r_error)) { _mission_remove_tree(staging_root, cleanup_error); return false; }
        entry["thumbnail_enabled"] = true; entry["thumbnail_source_rel"] = thumb_rel; entry["thumbnail_sha256"] = FileAccess::get_sha256(thumb_dst).to_lower(); entry["thumbnail_bytes"] = thumbnail.size(); entry["thumbnail_width"] = thumb_w; entry["thumbnail_height"] = thumb_h;
    } else {
        if (!_mission_remove_dir_if_empty(staging_root.path_join("ThumbnailSources"), r_error)) { _mission_remove_tree(staging_root, cleanup_error); return false; }
    }
    bool replaced = false;
    for (int i = 0; i < slots.size(); i++) {
        if (slots[i].get_type() == Variant::DICTIONARY && String(Dictionary(slots[i]).get("slot", "")) == p.target_slot) { slots[i] = entry; replaced = true; break; }
    }
    if (!replaced) slots.push_back(entry);
    // Canonical manifest order makes the same logical workspace byte-stable regardless of authoring order.
    for (int i = 1; i < slots.size(); i++) {
        if (slots[i].get_type() != Variant::DICTIONARY) continue;
        const Variant current = slots[i];
        const String current_slot = String(Dictionary(current).get("slot", ""));
        int j = i - 1;
        while (j >= 0 && slots[j].get_type() == Variant::DICTIONARY && String(Dictionary(slots[j]).get("slot", "")) > current_slot) {
            slots[j + 1] = slots[j];
            j--;
        }
        slots[j + 1] = current;
    }
    Dictionary pack_titles = _pack_titles(p);
    if (!pack_titles.is_empty()) {
        Dictionary metadata;
        const Variant metadata_v = manifest.get("metadata", Variant());
        if (metadata_v.get_type() == Variant::DICTIONARY) metadata = metadata_v;
        metadata["pack_titles"] = pack_titles;
        metadata["last_writer_slot"] = p.target_slot;
        manifest["metadata"] = metadata;
    }
    manifest["slots"] = slots;
    manifest["slot_count"] = slots.size();
    manifest["deployment_status"] = (p.target_pack == "MissionPack07" || p.target_pack == "MissionPack08") ? "SUPPORTED_BY_R29_RUNTIME_QUALIFIED_REBASE_PLUS_METADATA_AND_BASE_IMAGE_RAB_HELPER" : "AUTHORING_ONLY__NO_RUNTIME_QUALIFIED_CUSTOM_NAMESPACE_DEPLOY_HELPER";
    if (!_write_text(manifest_path, JSON::stringify(manifest, "  ", false, true), r_error)) { _mission_remove_tree(staging_root, cleanup_error); return false; }
    const String readme = "EDF6 Mission Studio MissionPack Workspace\n\nThis folder accumulates authored mission slots for one target MissionPack.\nIt is NOT installed directly into EDF6. Use tools/mission_pack/mission_studio_pack_deploy.py with a complete donor provider and SGOTT.\nNamespace deployment is runtime-qualified only for parity-preserving MissionPack03 -> MissionPack07 and MissionPack04 -> MissionPack08 provider rebases.\nOptional raw DDS thumbnail sources are packaged per authored slot. Deploy derives the exact RAB entry name from donor LIST field2 and patches the base MISSIONLIST OFFLINE/ONLINE IMAGE.RAB archives. LIST gameplay fields and CONFIG profiles are retained.\n";
    if (!_write_text(staging_root.path_join("PACK_README.txt"), readme, r_error)) { _mission_remove_tree(staging_root, cleanup_error); return false; }

    r_pack_root = final_pack_root;
    r_staging_root = staging_root;
    r_backup_root = backup_root;
    r_slot_count = slots.size();
    return true;
}

static int _find_event_index(const EDF6MissionCompiler::ProjectIR &p, const String &p_id) {
    for (int i = 0; i < p.events.size(); i++) if (p.events[i].id == p_id) return i;
    return -1;
}
static int _find_entity_index(const EDF6MissionCompiler::ProjectIR &p, const String &p_id) {
    for (int i = 0; i < p.entities.size(); i++) if (p.entities[i].id == p_id) return i;
    return -1;
}
static int _find_route_index(const EDF6MissionCompiler::ProjectIR &p, const String &p_id) {
    for (int i = 0; i < p.routes.size(); i++) if (p.routes[i].id == p_id) return i;
    return -1;
}
static int _find_area_index(const EDF6MissionCompiler::ProjectIR &p, const String &p_id) {
    for (int i = 0; i < p.areas.size(); i++) if (p.areas[i].id == p_id) return i;
    return -1;
}
static bool _resolve_explicit_route_target(const EDF6MissionCompiler::ProjectIR &p, int p_source_route, const String &p_target_raw, int &r_route, int &r_point, String &r_reason) {
    r_route = -1; r_point = -1; r_reason = String();
    const String target = p_target_raw.strip_edges();
    if (target.is_empty() || p_source_route < 0 || p_source_route >= p.routes.size()) { r_reason = "empty/invalid target"; return false; }
    // Backward-compatible local point IDs remain the preferred spelling.
    for (int pi = 0; pi < p.routes[p_source_route].points.size(); pi++) {
        if (p.routes[p_source_route].points[pi].id.strip_edges() == target) { r_route = p_source_route; r_point = pi; return true; }
    }
    // Explicit cross-route spelling for authored graphs: route_id::point_id.
    const int sep = target.find("::");
    if (sep >= 0) {
        const String route_id = target.substr(0, sep).strip_edges();
        const String point_id = target.substr(sep + 2).strip_edges();
        const int ri = _find_route_index(p, route_id);
        if (ri < 0) { r_reason = "unknown route_id '" + route_id + "'"; return false; }
        if (p.routes[ri].topology_mode != "explicit") { r_reason = "target route is not Explicit: " + route_id; return false; }
        for (int pi = 0; pi < p.routes[ri].points.size(); pi++) {
            if (p.routes[ri].points[pi].id.strip_edges() == point_id) { r_route = ri; r_point = pi; return true; }
        }
        r_reason = "unknown point_id '" + point_id + "' in route '" + route_id + "'"; return false;
    }
    // Native imports use globally unique wp_<index> IDs. Accept an unqualified
    // cross-route ID only when it resolves to exactly one Explicit-route point.
    int matches = 0;
    for (int ri = 0; ri < p.routes.size(); ri++) {
        if (ri == p_source_route || p.routes[ri].topology_mode != "explicit") continue;
        for (int pi = 0; pi < p.routes[ri].points.size(); pi++) {
            if (p.routes[ri].points[pi].id.strip_edges() == target) { r_route = ri; r_point = pi; matches++; }
        }
    }
    if (matches == 1) return true;
    r_route = -1; r_point = -1;
    r_reason = matches == 0 ? String("missing point_id '") + target + "'" : String("ambiguous cross-route point_id '") + target + "'; use route_id::point_id";
    return false;
}
static int _find_map_object_reference_index(const EDF6MissionCompiler::ProjectIR &p, const String &p_id) {
    for (int i = 0; i < p.map_object_references.size(); i++) if (p.map_object_references[i].id == p_id) return i;
    return -1;
}

static String _team_const(int p_team) {
    if (p_team == 0) return "TEAM_ID_NEUTRAL";
    if (p_team == 2) return "TEAM_ID_FRIEND";
    return "TEAM_ID_ENEMY";
}

static bool _entity_has_handle(const String &p_type) {
    return p_type == "enemy" || p_type == "enemy2" || p_type == "parts_object" || p_type == "enemy_squad" || p_type == "flying_enemy_squad_area" || p_type == "friend" || p_type == "friend_squad" || p_type == "friend_group" || p_type == "neutral" || p_type == "vehicle" || p_type == "vehicle_scaled" || p_type == "transporter" || p_type == "friend_transporter" || p_type == "dropboat_crew" || p_type == "route_guide_handle" || p_type == "special_native_object" || p_type == "story_npc" || p_type == "story_handle";
}

// Groups have no script variable, but the Create call returns the group: the game's own missions chain the route to it,
// CreateEnemyGroup(...).SetAiRoute("route").SetAiMoveSpeed(2.0f) (M006, M018_5, M082, M092), after .Spawn(delay) when there
// is one (M505, M018_5).
static bool _entity_chains_route(const String &p_type) {
    return p_type == "enemy_group" || p_type == "enemy_group_ug" || p_type == "enemy_group_area" || p_type == "flying_enemy_group_area" || p_type == "enemy_group_spawn" || p_type == "enemy_group_ug_spawn" || p_type == "enemy_group_area_spawn";
}

static bool _entity_can_have_route(const String &p_type) {
    return _entity_has_handle(p_type) || _entity_chains_route(p_type) || p_type == "flying_enemy_group_area_route" || p_type == "flying_enemy_group_on_route" || p_type == "mob_path";
}

static bool _entity_needs_spawn_record(const String &p_type) {
    return p_type != "enemy_group_area" && p_type != "enemy_group_area_spawn" && p_type != "flying_enemy_group_area" && p_type != "flying_enemy_group_area_route" && p_type != "flying_enemy_group_on_route" && p_type != "flying_enemy_squad_area" && p_type != "mob_path" && p_type != "parts_object" && p_type != "transporter" && p_type != "friend_transporter" && p_type != "dropboat_crew" && p_type != "route_guide_handle" && p_type != "ui_handle" && p_type != "story_message_window" && p_type != "special_native_object" && p_type != "story_followers" && p_type != "story_handle";
}

static EDF6MissionCompiler::FactorIR _factor_ir_from_node(EDF6MissionFactor *f) {
    EDF6MissionCompiler::FactorIR x;
    if (!f) return x;
    x.type = f->get_factor_type(); x.seconds = f->get_seconds(); x.number_value = f->get_number_value(); x.timer_id = f->get_timer_id();
    x.target_ref = f->get_target_ref(); x.area_ref = f->get_area_ref(); x.team = f->get_team(); x.count = f->get_count(); x.flag_name = f->get_flag_name(); x.generator_index = f->get_generator_index(); x.generator_slot_expression = f->get_generator_slot_expression(); x.generator_count_expression = f->get_generator_count_expression(); x.group_ref = f->get_group_ref(); x.group_count_expression = f->get_group_count_expression(); x.group_value_expression = f->get_group_value_expression(); x.difficulty = f->get_difficulty(); x.condition_value = f->get_condition_value(); x.secondary_target_ref = f->get_secondary_target_ref(); x.parts_filter_expression = f->get_parts_filter_expression(); x.parts_count_expression = f->get_parts_count_expression();
    x.also_when_enemies_dead = f->get_also_when_enemies_dead() && x.type == "player_area_in";
    return x;
}

static EDF6MissionCompiler::ActionIR _action_ir_from_node(EDF6MissionAction *a, const String &p_parent_statement_id, int p_order) {
    EDF6MissionCompiler::ActionIR x;
    if (!a) return x;
    x.type = a->get_action_type(); x.target_ref = a->get_target_ref(); x.entity_ref = a->get_entity_ref(); x.route_ref = a->get_route_ref(); x.flag_name = a->get_flag_name(); x.text_value = a->get_text_value(); x.text_value2 = a->get_text_value2(); x.number_value = a->get_number_value(); x.number_value2 = a->get_number_value2(); x.int_value = a->get_int_value(); x.int_value2 = a->get_int_value2(); x.vector_value = a->get_vector_value(); x.team = a->get_team(); x.bool_value = a->get_bool_value(); x.generator_index = a->get_generator_index(); x.generator_call_style = a->get_generator_call_style(); x.generator_slot_expression = a->get_generator_slot_expression(); x.generator_resource_path = a->get_generator_resource_path(); x.generator_count = a->get_generator_count(); x.generator_level = a->get_generator_level(); x.generator_unit_interval = a->get_generator_unit_interval(); x.generator_wave_interval = a->get_generator_wave_interval(); x.generator_count_expression = a->get_generator_count_expression(); x.generator_level_expression = a->get_generator_level_expression(); x.generator_unit_interval_expression = a->get_generator_unit_interval_expression(); x.generator_wave_interval_expression = a->get_generator_wave_interval_expression(); x.generator_encountered = a->is_generator_encountered(); x.generator_area_function=a->get_generator_area_function(); x.generator_area_ref=a->get_generator_area_ref(); x.generator_area_ex_resource_path=a->get_generator_area_ex_resource_path(); x.generator_area_ex_arg8_text=a->get_generator_area_ex_arg8_text(); x.generator_area_ex_arg9_expression=a->get_generator_area_ex_arg9_expression(); x.generator_area_ex_arg10_text=a->get_generator_area_ex_arg10_text(); x.object_group_ref = a->get_object_group_ref(); x.object_group_mode = a->get_object_group_mode(); x.object_group_begin_expression = a->get_object_group_begin_expression(); x.ai_route_lag_distance = a->get_ai_route_lag_distance(); x.ai_route_lag_min_speed = a->get_ai_route_lag_min_speed(); x.ai_route_lead_distance = a->get_ai_route_lead_distance(); x.ai_route_lead_max_speed = a->get_ai_route_lead_max_speed(); x.ai_route_lag_distance_expression = a->get_ai_route_lag_distance_expression(); x.ai_route_lag_min_speed_expression = a->get_ai_route_lag_min_speed_expression(); x.ai_route_lead_distance_expression = a->get_ai_route_lead_distance_expression(); x.ai_route_lead_max_speed_expression = a->get_ai_route_lead_max_speed_expression(); x.navigation_ai_call_style = a->get_navigation_ai_call_style(); x.navigation_ai_enabled_expression = a->get_navigation_ai_enabled_expression(); x.primary_object_ref_mode=a->get_primary_object_ref_mode(); x.primary_player_index=a->get_primary_player_index(); x.secondary_object_ref_mode=a->get_secondary_object_ref_mode(); x.secondary_player_index=a->get_secondary_player_index(); x.map_object_group_name = a->get_map_object_group_name(); x.map_object_target_mode=a->get_map_object_target_mode(); x.map_object_destroy_flags = a->get_map_object_destroy_flags(); x.vehicle_ai_call_style = a->get_vehicle_ai_call_style(); x.vehicle_ai_enabled_expression = a->get_vehicle_ai_enabled_expression(); x.object_state_call_style = a->get_object_state_call_style(); x.object_action_call_style = a->get_object_action_call_style(); x.mission_clear_function = a->get_mission_clear_function(); x.mission_escape_clear_function = a->get_mission_escape_clear_function(); x.route_guide_result_ref=a->get_route_guide_result_ref(); x.route_guide_area_ref=a->get_route_guide_area_ref(); x.route_guide_distance_expression=a->get_route_guide_distance_expression(); x.route_guide_join_start_expression=a->get_route_guide_join_start_expression(); x.route_guide_join_near_expression=a->get_route_guide_join_near_expression(); x.route_guide_iteration_expression=a->get_route_guide_iteration_expression(); x.route_guide_straight_expression=a->get_route_guide_straight_expression(); x.event_object_point_ref=a->get_event_object_point_ref(); x.event_object_resource_path=a->get_event_object_resource_path(); x.player_move_speed_expression=a->get_player_move_speed_expression(); x.ui_result_ref=a->get_ui_result_ref(); x.ui_handle_ref=a->get_ui_handle_ref(); x.ui_create_function=a->get_ui_create_function(); x.ui_name=a->get_ui_name(); x.ui_fade_mode_expression=a->get_ui_fade_mode_expression(); x.ui_fade_duration_expression=a->get_ui_fade_duration_expression(); x.ui_call_style=a->get_ui_call_style(); x.story_window_result_ref=a->get_story_window_result_ref(); x.story_window_handle_ref=a->get_story_window_handle_ref(); x.story_window_function=a->get_story_window_function(); x.story_window_seconds_expression=a->get_story_window_seconds_expression(); x.story_window_vertical_expression=a->get_story_window_vertical_expression(); x.story_window_direct=a->get_story_window_direct(); x.story_window_text_key=a->get_story_window_text_key(); x.story_window_text_duration_expression=a->get_story_window_text_duration_expression(); x.special_native_function=a->get_special_native_function(); x.special_native_call_style=a->get_special_native_call_style(); x.special_native_arg_count=a->get_special_native_arg_count(); x.special_native_arg1_expression=a->get_special_native_arg1_expression(); x.special_native_arg2_expression=a->get_special_native_arg2_expression(); x.special_native_arg3_expression=a->get_special_native_arg3_expression(); x.special_native_arg4_expression=a->get_special_native_arg4_expression(); x.special_native_arg5_expression=a->get_special_native_arg5_expression(); x.special_native_arg6_expression=a->get_special_native_arg6_expression(); x.special_native_arg7_expression=a->get_special_native_arg7_expression(); x.special_native_arg8_expression=a->get_special_native_arg8_expression(); x.speak_target_expression=a->get_speak_target_expression(); x.speak_voice_key=a->get_speak_voice_key(); x.speak_mode_expression=a->get_speak_mode_expression(); x.speak_delay_expression=a->get_speak_delay_expression(); x.airstrike_function = a->get_airstrike_function(); x.airstrike_target_expression = a->get_airstrike_target_expression(); x.airstrike_point_ref = a->get_airstrike_point_ref(); x.airstrike_radius_expression = a->get_airstrike_radius_expression(); x.airstrike_resource_path = a->get_airstrike_resource_path(); x.airstrike_level_or_angle_expression = a->get_airstrike_level_or_angle_expression(); x.airstrike_count_expression = a->get_airstrike_count_expression(); x.airstrike_interval_expression = a->get_airstrike_interval_expression(); x.weather_function = a->get_weather_function(); x.weather_arg1_expression=a->get_weather_arg1_expression(); x.weather_arg2_expression=a->get_weather_arg2_expression(); x.weather_arg3_expression=a->get_weather_arg3_expression(); x.weather_arg4_expression=a->get_weather_arg4_expression(); x.weather_arg5_expression=a->get_weather_arg5_expression(); x.weather_arg6_expression=a->get_weather_arg6_expression(); x.camera_area_ref=a->get_camera_area_ref(); x.camera_duration_expression=a->get_camera_duration_expression(); x.camera_object_expression=a->get_camera_object_expression(); x.camera_arg2_expression=a->get_camera_arg2_expression(); x.camera_arg3_expression=a->get_camera_arg3_expression(); x.camera_arg4_expression=a->get_camera_arg4_expression(); x.camera_arg5_expression=a->get_camera_arg5_expression(); x.camera_type_expression=a->get_camera_type_expression();
    x.statement_id = a->get_statement_id().strip_edges();
    if (x.statement_id.is_empty()) x.statement_id = "stmt_" + itos(p_order);
    x.parent_statement_id = p_parent_statement_id; x.statement_order = p_order;
    x.condition_join = a->get_condition_join(); x.condition_term1_source = a->get_condition_term1_source(); x.condition_term1_lhs_expression = a->get_condition_term1_lhs_expression(); x.condition_term1_operator = a->get_condition_term1_operator(); x.condition_term1_value = a->get_condition_term1_value(); x.condition_term2_source = a->get_condition_term2_source(); x.condition_term2_lhs_expression = a->get_condition_term2_lhs_expression(); x.condition_term2_operator = a->get_condition_term2_operator(); x.condition_term2_value = a->get_condition_term2_value(); x.switch_expression = a->get_switch_expression(); x.case_expression = a->get_case_expression(); x.case_fallthrough = a->is_case_fallthrough(); x.assignment_declaration_type = a->get_assignment_declaration_type(); x.assignment_target = a->get_assignment_target(); x.assignment_operator = a->get_assignment_operator(); x.assignment_expression = a->get_assignment_expression(); x.for_init_expression = a->get_for_init_expression(); x.for_step_expression = a->get_for_step_expression(); x.controller_state_id=a->get_controller_state_id(); x.controller_spawn_point=a->get_controller_spawn_point(); x.controller_respawn_point=a->get_controller_respawn_point(); x.controller_speed_expression=a->get_controller_speed_expression(); x.controller_create_interval_expression=a->get_controller_create_interval_expression(); x.controller_delete_interval_expression=a->get_controller_delete_interval_expression(); x.controller_enable_variable=a->get_controller_enable_variable();
    return x;
}

static void _collect_action_nodes(Node *p_parent, const String &p_parent_statement_id, Vector<EDF6MissionCompiler::ActionIR> &r_actions, int &r_order) {
    if (!p_parent) return;
    for (int i = 0; i < p_parent->get_child_count(); i++) {
        EDF6MissionAction *a = Object::cast_to<EDF6MissionAction>(p_parent->get_child(i));
        if (!a) continue;
        EDF6MissionCompiler::ActionIR x = _action_ir_from_node(a, p_parent_statement_id, r_order++);
        const String statement_id = x.statement_id;
        r_actions.push_back(x);
        _collect_action_nodes(a, statement_id, r_actions, r_order);
    }
}

static void _collect_nodes(Node *p_node, EDF6MissionCompiler::ProjectIR &r, EDF6MissionPlayerStart3D *&r_player, int &r_entity_order, int &r_event_order) {
    if (EDF6MissionPlayerStart3D *n = Object::cast_to<EDF6MissionPlayerStart3D>(p_node)) {
        if (!r_player) r_player = n;
    } else if (EDF6MissionRoute3D *n = Object::cast_to<EDF6MissionRoute3D>(p_node)) {
        EDF6MissionCompiler::RouteIR route;
        route.id = n->get_route_id(); route.name = n->get_rmpa_name(); route.topology_mode = n->get_topology_mode();
        for (int i = 0; i < n->get_child_count(); i++) {
            EDF6MissionRoutePoint3D *pt = Object::cast_to<EDF6MissionRoutePoint3D>(n->get_child(i));
            if (!pt) continue;
            EDF6MissionCompiler::RoutePointIR q;
            q.id = pt->get_point_id(); q.name = pt->get_rmpa_name(); q.position = pt->get_global_position(); q.width = pt->get_width(); q.kind = pt->get_waypoint_kind(); q.next_point_ids = pt->get_next_point_ids();
            route.points.push_back(q);
        }
        r.routes.push_back(route);
        return; // route points are consumed here; do not recurse into them.
    } else if (EDF6MissionArea3D *n = Object::cast_to<EDF6MissionArea3D>(p_node)) {
        EDF6MissionCompiler::AreaIR a;
        a.id = n->get_area_id(); a.name = n->get_rmpa_name(); a.group_name = n->get_rmpa_group_name(); a.metadata_count = n->get_rmpa_metadata_count(); a.shape_type = n->get_shape_type(); a.position = n->get_global_position();
        a.box_size = n->get_box_size(); a.rectangle_angle = n->get_rectangle_angle(); a.diameter = n->get_diameter(); a.height = n->get_height();
        r.areas.push_back(a);
    } else if (EDF6MissionMapObjectReference3D *n = Object::cast_to<EDF6MissionMapObjectReference3D>(p_node)) {
        EDF6MissionCompiler::MapObjectReferenceIR m;
        m.id = n->get_reference_id(); m.display_name = n->get_display_name(); m.map_family = n->get_map_family(); m.map_instance_id = n->get_map_instance_id();
        m.map_asset_id = n->get_map_asset_id(); m.map_role = n->get_map_role(); m.runtime_asset_name = n->get_runtime_asset_name(); m.runtime_stem = n->get_runtime_stem();
        m.workspace_manifest_sha256 = n->get_workspace_manifest_sha256(); m.name = n->get_rmpa_name(); m.group_name = n->get_rmpa_group_name(); m.metadata_count = n->get_rmpa_metadata_count(); m.shape_type = n->get_shape_type(); m.position = n->get_global_position();
        m.box_size = n->get_box_size(); m.rectangle_angle = n->get_rectangle_angle(); m.diameter = n->get_diameter(); m.height = n->get_height();
        m.bound_source_position = n->get_bound_source_position(); m.bound_source_rotation_deg = n->get_bound_source_rotation_deg(); m.bound_source_scale = n->get_bound_source_scale(); m.binding_source = n->get_binding_source();
        r.map_object_references.push_back(m);
    } else if (EDF6MissionRMPASpawnPoint3D *n = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(p_node)) {
        if (n->is_rmpa_enabled()) {
            EDF6MissionCompiler::SpawnPointIR s;
            s.id = n->get_spawn_id(); s.name = n->get_rmpa_name(); s.group_name = n->get_rmpa_group_name(); s.position = n->get_global_position(); s.forward = _forward(n); s.use_exact_p2_offset = n->is_rmpa_use_exact_p2_offset(); s.p2_offset = n->get_rmpa_p2_offset();
            r.rmpa_spawn_points.push_back(s);
        }
    } else if (EDF6MissionEntity3D *n = Object::cast_to<EDF6MissionEntity3D>(p_node)) {
        EDF6MissionCompiler::EntityIR e;
        e.id = n->get_entity_id(); e.type = n->get_entity_type(); e.name = n->get_rmpa_name(); e.rmpa_group_name = n->get_rmpa_group_name(); e.rmpa_use_exact_p2_offset = n->is_rmpa_use_exact_p2_offset(); e.rmpa_p2_offset = n->get_rmpa_p2_offset(); e.resource_path = n->get_resource_path();
        e.secondary_resource_path = n->get_secondary_resource_path(); e.position = n->get_global_position(); e.forward = _forward(n);
        e.count = n->get_count(); e.radius = n->get_radius(); e.hp_scale = n->get_hp_scale(); e.secondary_hp_scale = n->get_secondary_hp_scale(); e.lifetime = n->get_lifetime(); e.active = n->is_active(); e.area_id = n->get_area_id();
        e.route_id = n->get_route_id(); e.move_speed = n->get_move_speed(); e.spawn_delay = n->get_spawn_delay(); e.route_distance = n->get_route_distance();
        e.generator_profile = n->get_generator_profile(); e.generator_enemy_resource = n->get_generator_enemy_resource(); e.generator_active_slots = n->get_generator_active_slots(); e.generator_enemy_level = n->get_generator_enemy_level(); e.generator_unit_interval = n->get_generator_unit_interval(); e.generator_wave_interval = n->get_generator_wave_interval(); e.generator_encountered = n->is_generator_encountered();
        e.parent_entity_ref = n->get_parent_entity_ref(); e.part_group_expression = n->get_part_group_expression(); e.part_index_expression = n->get_part_index_expression();
        e.special_spawn_location_expression = n->get_special_spawn_location_expression(); e.special_spawn_radius_expression = n->get_special_spawn_radius_expression(); e.special_spawn_primary_resource_expression = n->get_special_spawn_primary_resource_expression(); e.special_spawn_primary_level_expression = n->get_special_spawn_primary_level_expression(); e.special_spawn_secondary_resource_expression = n->get_special_spawn_secondary_resource_expression(); e.special_spawn_count_expression = n->get_special_spawn_count_expression(); e.special_spawn_secondary_level_expression = n->get_special_spawn_secondary_level_expression(); e.special_spawn_active_expression = n->get_special_spawn_active_expression(); e.special_spawn_delay_expression = n->get_special_spawn_delay_expression(); e.special_spawn_lifetime_expression = n->get_special_spawn_lifetime_expression(); e.special_spawn_native_arg5_expression = n->get_special_spawn_native_arg5_expression(); e.story_helper = n->get_story_helper(); e.story_handle_expression = n->get_story_handle_expression(); e.source_order = r_entity_order++;
        r.entities.push_back(e);
        // Native pylon position is the Node3D transform: add a real RMPA point
        // to the ordinary exporter without a second manually maintained marker.
        if (e.generator_profile == "incoming_anchor") {
            EDF6MissionCompiler::SpawnPointIR point;
            point.id = "generator_" + e.id;
            point.name = e.name; point.group_name = e.rmpa_group_name;
            point.position = e.position; point.forward = e.forward;
            point.use_exact_p2_offset = e.rmpa_use_exact_p2_offset;
            point.p2_offset = e.rmpa_p2_offset;
            r.rmpa_spawn_points.push_back(point);
        }
    } else if (EDF6MissionEvent *n = Object::cast_to<EDF6MissionEvent>(p_node)) {
        EDF6MissionCompiler::EventIR e;
        e.id = n->get_event_id(); e.display_name = n->get_display_name(); e.event_type = n->get_event_type(); e.check_mode = n->get_check_mode(); e.invocation_mode = n->get_invocation_mode(); e.invocation_threshold = n->get_invocation_threshold(); e.function_return_type = n->get_function_return_type(); e.function_parameters = n->get_function_parameters(); e.source_order = r_event_order++;
        PackedStringArray next = n->get_next_event_ids(); for (int i = 0; i < next.size(); i++) e.next_event_ids.push_back(next[i]);
        for (int i = 0; i < n->get_child_count(); i++) {
            Node *c = n->get_child(i);
            if (EDF6MissionEventRegistration *registration = Object::cast_to<EDF6MissionEventRegistration>(c)) {
                EDF6MissionCompiler::EventRegistrationIR reg;
                reg.id = registration->get_registration_id(); reg.target_event_id = registration->get_target_event_id(); reg.check_mode = registration->get_check_mode(); reg.delay_seconds = registration->get_delay_seconds(); reg.explicit_registration = true;
                for (int ri = 0; ri < registration->get_child_count(); ri++) {
                    if (EDF6MissionFactor *f = Object::cast_to<EDF6MissionFactor>(registration->get_child(ri))) reg.factors.push_back(_factor_ir_from_node(f));
                }
                e.registrations.push_back(reg);
            } else if (EDF6MissionFactor *f = Object::cast_to<EDF6MissionFactor>(c)) {
                e.factors.push_back(_factor_ir_from_node(f));
            } else if (Object::cast_to<EDF6MissionAction>(c)) {
                // Collected below with hierarchy preservation.
            }
        }
        int action_order = 0;
        _collect_action_nodes(n, String(), e.actions, action_order);
        r.events.push_back(e);
        return; // factor/action children are consumed here.
    }
    for (int i = 0; i < p_node->get_child_count(); i++) _collect_nodes(p_node->get_child(i), r, r_player, r_entity_order, r_event_order);
}

static String _entity_var(int p_index) { return "g_entity_" + itos(p_index); }
static bool _story_handle_known(const String &p_expr) {
    static const char *names[] = { "g_sergent","g_sergent_follower1","g_sergent_follower2","g_sergent_follower3","g_colonel","g_colonel_follower1","g_colonel_follower2","g_colonel_follower3","g_colonel_follower4","g_lieutenant","g_lieutenant_follower1","g_lieutenant_follower2","g_lieutenant_follower3","g_lieutenant_follower4","g_professor","g_corporal" };
    const String s=p_expr.strip_edges(); for (const char *n : names) if (s == n) return true; return false;
}
static String _entity_handle_expr(const EDF6MissionCompiler::ProjectIR &p, int p_index) {
    if (p_index >= 0 && p_index < p.entities.size() && p.entities[p_index].type == "story_handle") return p.entities[p_index].story_handle_expression.strip_edges();
    return _entity_var(p_index);
}

static String _flag_symbol(const String &p_name) { return _safe_symbol(p_name, "MS_FLAG_"); }
static String _object_group_var(const String &p_name) { return _safe_symbol(p_name, "MS_GROUP_"); }
static String _controller_state_var(const EDF6MissionCompiler::ActionIR &a, const String &suffix) { return _safe_symbol(a.controller_state_id, "MS_CTRL_") + "_" + suffix; }

struct _SpecialNativeSignature { const char *name; const char *style; int argc; };
static bool _special_native_signature(const String &fn, const String &style, int argc) {
    static const _SpecialNativeSignature table[] = {
        {"EDF6_GrandMother_EnemyWarpIn2","receiver",2},
        {"EDF6_TimeShip_CreatePodCrue","receiver",5},
        {"EDF6_TimeShip_Warp","receiver",1},
        {"MovingFort_Activate","global",3},
        {"EDF6_TimeShip_Anchor_Falling","receiver",0},
        {"EDF6_TimeShip_Warp2","receiver",1},
        {"EDF6_TimeShip_SetForceHatchOpen","receiver",1},
        {"EDF6_TimeShip_WarpVanish","receiver",0},
        {"MovingFortress_Activate","receiver",3},
        {"EDF6_TimeShip_DropAnchor","receiver",1},
        {"EDF6_TimeShip_DropPod","receiver",2},
        {"EDF6_GrandMother_SetEnemyGeneratorArea","receiver",5},
        {"EDF6_GrandMother_GateOpen","receiver",0},
        {"EDF6_GrandMother_SetRotation","receiver",3},
        {"EDF6_GrandMother_SetTransformAnimation","receiver",6},
        {"EDF6_GrandMother_WeakParts_SetDestroyEffectLoop","receiver",1},
        {"EDF6_TimeShip_CreatePods","receiver",1},
        {"EDF6_GrandMother_GateClose","receiver",0},
        {"EDF6_TimeShip_Anchor_SetGunBatteryState","receiver",1},
        {"EDF6_FlyingDyno_SetAutoDownRatio","receiver",1},
        {"EDF6_FlyingDyno_SetForm","receiver",1},
        {"EDF6_GrandMother_SetCoreActive","receiver",1},
        {"EDF6_FlyingDyno_SetFlyingMode","receiver",0},
        {"EDF6_GrandMother_EnemyWarpIn","receiver",4},
        {"EDF6_GrandMother_SetPartsAttack","receiver",1},
        {"EDF6_TimeShip_DropAnchor2","receiver",0},
        {"EDF6_FlyingDyno_ForceDown","receiver",0},
        {"EDF6_FlyingDyno_SetAutoWakeup","receiver",1},
        {"EDF6_FlyingDyno_Wakeup","receiver",0},
        {"EDF6_GrandMother_Arm_AdjustDurability","receiver",1},
        {"EDF6_TimeShip_DropAllPods","receiver",3},
        {"EDF6_FlyingDyno_SetBuildingDestruction","receiver",1},
        {"EDF6_GrandMother_EnableFlayingLimit","receiver",0},
        {"EDF6_GrandMother_SetPhase","receiver",1},
        {"SuicideTeamObject","global_direct",1},
        {"SetPlayerControlMaskFlags_1P","global_direct",1},
        {"CreatePlayer_InitWeapon","global_direct",1},
        {"EDF6_SpiderEggSac_SetScale","receiver",1},
        {"EDF6_JormungandHead_SetMeteorInterval","receiver",1},
        {"EDF6_Jormungand_ActivateAdditionalParts","receiver",2},
        {"EDF6_Jormungand_ActivateNextSection","receiver",0},
        {"EDF6_JormungandHead_SetRingState","receiver",1},
        {"SetTalkVariationID","receiver",1},
        {"Unfollow","receiver",0},
        {"FixAiDirection","receiver",1},
        {"SetAiVehicleIgnoreShutterEdge","global_direct",2},
        {"SetEncountReEntry","receiver",1},
        {"DeleteSquad","receiver",0},
        {"DeleteSquad","global_direct",1},
        {"SetPositionAndDir","receiver",1},
        {"Spawn","receiver",1},
        {"SetPosition","receiver",1},
        {"Human_SetControlMaskFlags","receiver",1},
        {"Human_EnableExplosionDown","receiver",1},
        {"Resurrection","receiver",0},
        {"CreateMobGroup2","global_direct",4},
        {"DeleteMob","global_direct",0},
        {"RegisterDefaultMob","global_direct",0},
        {"Talk_AddSingleSoldier2","global_direct",5},
        {"Alert_Reinforce","global_direct",0},
        {"Speak_Multi","global_direct",6},
        {"WhiteIn","global_direct",1},
        {"SetDarkEnv","global_direct",5},
        {"TalkCondition","global_direct",1},
        // R15H52: active shipping debug/presentation helpers (base EDF6 corpus).
        {"TempMessage","global_direct",2},
        {"TempMessageW","global_direct",2},
        {"TestDrawText","global_direct",1},
        {"FarObject_PlayAnimation","receiver",2},
        {"Vehicle_SetRideEnable","receiver",1},
        {"Efs_EndLoop","receiver",0},
        {"Vehicle_FortressRobo_SetNoDownMode","receiver",0},
        {"CreateEventObject2","global_direct",2},
        {"nw_Danti01_haikyo_ApplyMaterial","global_direct",0},
        {"RideVehicle","global_direct",1},
        {"SetVehicleRide","global_direct",2},
        {"Capture","receiver",1},
        {"CancelAiRoute","receiver",0},
        {"SetLightWeightMode","global_direct",0},
        {"ExcludeTeamManager","receiver",1},
        {"CreateEnemy_FollowerGroup","global_direct",7},
        {"SetTeamDamageAdjust_Squad","receiver",2},
        {"SetTeamDamageAdjust","receiver",2},
        {"LockAttackTarget","receiver",1},
        {"SetupVehicle","global_direct",1},
        {"SetRagdollManagerAcceptGeneratorObjectMode","global_direct",1},
        {"Action2","receiver",1},
    };
    for (const auto &x : table) if (fn == x.name && style == x.style && argc == x.argc) return true;
    return false;
}

// R15H51: exact EventLight forms used by the 162 direct native EDF6 scripts.
// Receiver forms are methods on a locally-declared EventLightTool; global_direct forms
// are the shipping EventLightTool_* wrappers. Arity is corpus-proven and fail-closed.
static bool _event_light_signature(const String &fn, const String &style, int argc) {
    struct Sig { const char *name; const char *style; int argc; };
    static const Sig table[] = {
        {"EnvFadeAnimation","receiver",6},
        {"RevertEnvFadeAnimation","receiver",3},
        {"RevertAllEnvFadeAnimation","receiver",2},
        {"RotateLightDirection","receiver",3},
        {"SetLightGroupColor","receiver",4},
        {"AddLightGroupAnimation","receiver",6},
        {"AddPointLightGroup","receiver",1},
        {"AddSpotLightGroup","receiver",5},
        {"EnvMode","receiver",1},
        {"EventLightTool_EnvFadeAnimation","global_direct",6},
        {"EventLightTool_RevertEnvFadeAnimation","global_direct",3},
        {"EventLightTool_RevertAllEnvFadeAnimation","global_direct",2},
        {"EventLightTool_SetLightGroupColor","global_direct",4},
        {"EventLightTool_AddLightGroupAnimation","global_direct",6},
        {"EventLightTool_AddPointLightGroup","global_direct",1},
        {"EventLightTool_AddSpotLightGroup","global_direct",5},
        {"EventLightTool_EnvMode","global_direct",1},
    };
    for (const Sig &sig : table) if (fn == sig.name && style == sig.style && argc == sig.argc) return true;
    return false;
}

static bool _special_native_return_signature(const String &fn, const String &kind, int argc) {
    if (fn == "CreateEfs") return kind == "object" && argc == 1;
    if (fn == "EDF6_GrandMother_CreateParts") return kind == "object" && argc == 4;
    if (fn == "EDF6_GrandMother_EnemyWarpOut") return kind == "object" && argc == 6;
    if (fn == "EDF6_GrandMother_CreateParts_Circle") return kind == "group" && argc == 8;
    return false;
}

static bool _valid_special_native_expression(const String &p_expr) {
    const String s=p_expr.strip_edges(); if(s.is_empty()) return false;
    bool in_string=false, escape=false; int paren=0, bracket=0;
    for(int i=0;i<s.length();i++){ const char32_t c=s[i];
        if(in_string){ if(escape){escape=false;continue;} if(c=='\\'){escape=true;continue;} if(c=='"')in_string=false; continue; }
        if(c=='"'){in_string=true;continue;} if(c==';'||c=='{'||c=='}'||c=='\n'||c=='\r') return false;
        if(c=='(')paren++; else if(c==')'){if(--paren<0)return false;} else if(c=='[')bracket++; else if(c==']'){if(--bracket<0)return false;}
    }
    return !in_string && paren==0 && bracket==0;
}

static bool _project_has_object_group_ref(const EDF6MissionCompiler::ProjectIR &p, const String &ref) {
    if(ref.strip_edges().is_empty()) return false;
    for(int ei=0;ei<p.events.size();ei++){
        const auto &e=p.events[ei];
        for(int fi=0;fi<e.factors.size();fi++) if(e.factors[fi].group_ref==ref) return true;
        for(int ai=0;ai<e.actions.size();ai++) {
            const auto &a=e.actions[ai];
            if(a.object_group_ref==ref) return true;
            if(a.type=="compound_helper_call" && (a.special_native_function=="DeleteArm" || a.special_native_function=="AdjustArmDurability") && a.special_native_arg1_expression.strip_edges()==ref) return true;
        }
    }
    return false;
}

static String _special_native_arg_expression(const EDF6MissionCompiler::ProjectIR &p, const String &raw, String &r_error) {
    const String s=raw.strip_edges(); const int ei=_find_entity_index(p,s);
    if(ei>=0 && _entity_has_handle(p.entities[ei].type)) return _entity_handle_expr(p,ei);
    if(_project_has_object_group_ref(p,s)) return _object_group_var(s);
    if(!_valid_special_native_expression(s)){r_error="Special native argument is unsafe/empty: "+s;return String();}
    return s;
}


// R15H55: DLC helper recipes are bounded source-proven compound semantics, not arbitrary calls.
// They expand to already-qualified Mission Studio primitives/native methods so Generated projects
// do not depend on mission-local helper function definitions being present in MISSION.AC.
static bool _compound_helper_signature(const String &fn, int argc) {
    if (fn == "CreateNanoEgg") return argc == 4;
    if (fn == "TimeshipIncoming") return argc == 5;
    if (fn == "AnkerIncoming") return argc == 6;
    if (fn == "AnkerIncomingConfigured") return argc == 0;
    if (fn == "StopAllGenerator") return argc == 1;
    if (fn == "DeleteArm") return argc == 1;
    if (fn == "AdjustArmDurability") return argc == 2;
    return false;
}

static String _compound_helper_lines(const EDF6MissionCompiler::ProjectIR &p, const EDF6MissionCompiler::ActionIR &a, String &r_error) {
    if (!_compound_helper_signature(a.special_native_function, a.special_native_arg_count)) { r_error = "Unsupported DLC compound helper/signature: " + a.special_native_function; return String(); }
    const String raw[8]={a.special_native_arg1_expression,a.special_native_arg2_expression,a.special_native_arg3_expression,a.special_native_arg4_expression,a.special_native_arg5_expression,a.special_native_arg6_expression,a.special_native_arg7_expression,a.special_native_arg8_expression};
    String arg[8];
    for (int i=0;i<a.special_native_arg_count;i++) { String err; arg[i]=_special_native_arg_expression(p,raw[i],err); if(!err.is_empty()){r_error=err;return String();} }
    const String fn=a.special_native_function;
    if (fn == "CreateNanoEgg") {
        return "{\n"
               "    Object __ms_egg = CreateEnemy2("+arg[0]+", \"app:/object/e663_spider_egg_sac_small.sgo\", 0.2, false);\n"
               "    __ms_egg.EDF6_SpiderEggSac_SetScale("+arg[1]+");\n"
               "    __ms_egg.SetEnemyGenerator(0, \"app:/object/e651_spider01.sgo\", "+arg[2]+", 1, 1, 60, false);\n"
               "    __ms_egg.SetEnemyGenerator(1, \"app:/object/e651_spider01.sgo\", "+arg[3]+", 1, 1, 60, false);\n"
               "    if(GetDifficulty() >= MISSION_DIFFICULTY_HARDEST){ __ms_egg.SetEncountReportRadius(150); }\n"
               "}";
    }
    if (fn == "TimeshipIncoming") {
        return "{\n"
               "    float __ms_timeship_level = 0.25;\n"
               "    if(GetDifficulty() <= MISSION_DIFFICULTY_HARD) __ms_timeship_level = 0.18;\n"
               "    Object __ms_timeship = CreateEnemy("+arg[0]+", \"app:/object/e611_timeship_full_light.sgo\", __ms_timeship_level, false);\n"
               "    __ms_timeship.EDF6_TimeShip_Warp(0);\n"
               "    __ms_timeship.SetAiMoveSpeed(3.0f);\n"
               "    __ms_timeship.SetAcceptEncount(false);\n"
               "    __ms_timeship.SetInstantEnemyGenerator(0, "+arg[1]+", "+arg[2]+", "+arg[3]+", "+arg[4]+", true);\n"
               "    Wait(5+"+arg[2]+"+"+arg[4]+");\n"
               "    __ms_timeship.EDF6_TimeShip_WarpVanish();\n"
               "}";
    }
    if (fn == "AnkerIncomingConfigured") {
        const int ri = _find_entity_index(p, a.entity_ref);
        if (ri < 0 || p.entities[ri].type != "special_native_object" || p.entities[ri].generator_profile != "incoming_anchor") {
            r_error = "Configured incoming anchor requires a dedicated generator handle: " + a.entity_ref;
            return String();
        }
        const auto &g = p.entities[ri];
        const String target = _entity_handle_expr(p, ri);
        return target + " = CreateEnemy(" + _q(g.name) + ", \"app:/object/e505_generator.sgo\", 0.125, true).SetEnemyGenerator(0, "
             + _q(g.generator_enemy_resource) + ", " + itos(g.generator_active_slots) + ", " + _f(g.generator_enemy_level)
             + ", " + _f(g.generator_unit_interval) + ", " + _f(g.generator_wave_interval) + ", "
             + String(g.generator_encountered ? "true" : "false") + ");\n" + target + ".Action(E505_GENERATOR_ACTION_FALL);";
    }
    if (fn == "AnkerIncoming") {
        String target="__ms_anker";
        String create="CreateEnemy("+arg[0]+", \"app:/object/e505_generator.sgo\", 0.125, true).SetEnemyGenerator(0, "+arg[1]+", "+arg[2]+", "+arg[3]+", "+arg[4]+", "+arg[5]+", true)";
        String first="    Object __ms_anker = "+create+";";
        if(!a.entity_ref.strip_edges().is_empty()) {
            const int ri=_find_entity_index(p,a.entity_ref); if(ri<0 || p.entities[ri].type!="special_native_object"){r_error="AnkerIncoming result requires special_native_object entity_ref: "+a.entity_ref;return String();}
            target=_entity_handle_expr(p,ri); first="    "+target+" = "+create+";";
        }
        return "{\n"+first+"\n"
               "    "+target+".Action(E505_GENERATOR_ACTION_FALL);\n"
               "}";
    }
    if (fn == "StopAllGenerator") return "{ for(int __ms_i=0; __ms_i!=8; __ms_i++){ "+arg[0]+".CancelEnemyGenerator(__ms_i); } }";
    if (fn == "DeleteArm") return "{ for(uint __ms_i=0; __ms_i!="+arg[0]+".Count(); __ms_i++){ "+arg[0]+"[__ms_i].Delete(); } "+arg[0]+" = ObjectGroup(); }";
    if (fn == "AdjustArmDurability") return "{ for(uint __ms_i=0; __ms_i!="+arg[0]+".Count(); __ms_i++){ "+arg[0]+"[__ms_i].EDF6_GrandMother_Arm_AdjustDurability("+arg[1]+"); } }";
    r_error="Unsupported DLC compound helper: "+fn; return String();
}

static bool _expr_ident_char(char32_t p_c) {
    return (p_c >= 'a' && p_c <= 'z') || (p_c >= 'A' && p_c <= 'Z') || (p_c >= '0' && p_c <= '9') || p_c == '_';
}

// Group threshold expressions in shipping source frequently refer back to the source
// ObjectGroup variable itself (enemy_group.Count()*0.5). Generated missions use a
// collision-safe MS_GROUP_* symbol, so remap only exact identifier tokens here.
static String _rewrite_group_expression(const String &p_expr, const String &p_group_ref) {
    const String expr = p_expr.strip_edges();
    const String ref = p_group_ref.strip_edges();
    if (expr.is_empty() || ref.is_empty()) return expr;
    const String replacement = _object_group_var(ref);
    String out;
    int i = 0;
    while (i < expr.length()) {
        const bool match = i + ref.length() <= expr.length() && expr.substr(i, ref.length()) == ref;
        const bool left_ok = i == 0 || !_expr_ident_char(expr[i - 1]);
        const bool right_ok = i + ref.length() >= expr.length() || !_expr_ident_char(expr[i + ref.length()]);
        if (match && left_ok && right_ok) { out += replacement; i += ref.length(); }
        else { out += String::chr(expr[i]); i++; }
    }
    return out;
}

// Shipping generator/ObjectGroup thresholds routinely contain variables and arithmetic
// (for example count/2, level, MOVINGFORTRESS_GENERATOR, group.Count()*0.5).
// Preserve those scalar expressions while rejecting statement/string injection.
static bool _valid_scalar_expression(const String &p_expr) {
    const String s = p_expr.strip_edges();
    if (s.is_empty()) return false;
    int paren = 0;
    for (int i = 0; i < s.length(); i++) {
        const char32_t c = s[i];
        if (c == '/' && i + 1 < s.length() && s[i + 1] == '*') {
            const int end = s.find("*/", i + 2);
            if (end < 0) return false;
            i = end + 1;
            continue;
        }
        if (c == '/' && i + 1 < s.length() && s[i + 1] == '/') {
            while (i + 1 < s.length() && s[i + 1] != '\n' && s[i + 1] != '\r') i++;
            continue;
        }
        const bool ident = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
        const bool op = c == '+' || c == '-' || c == '*' || c == '/' || c == '%' || c == '.' || c == ' ' || c == '\t' || c == '\n' || c == '\r';
        if (c == '(') { paren++; continue; }
        if (c == ')') { if (--paren < 0) return false; continue; }
        if (!ident && !op) return false;
    }
    return paren == 0;
}


// R15H42: resolve either a normal first-class entity handle or the strict shipping
// ObjectGroup[index] receiver form. This is deliberately not a generic raw expression.
static String _object_target_expression(const EDF6MissionCompiler::ProjectIR &p, const String &p_ref, String &r_error, const String &p_label) {
    const String s=p_ref.strip_edges();
    const int ei=_find_entity_index(p,s);
    if(ei>=0 && _entity_has_handle(p.entities[ei].type)) return _entity_handle_expr(p,ei);
    const int lb=s.find("[");
    if(lb>0 && s.ends_with("]")) {
        const String group=s.substr(0,lb).strip_edges();
        const String index=s.substr(lb+1,s.length()-lb-2).strip_edges();
        if(_project_has_object_group_ref(p,group) && _valid_scalar_expression(index)) return _object_group_var(group)+"["+index+"]";
    }
    r_error=p_label+" requires a known Object handle or ObjectGroup[index]: "+s;
    return String();
}

static bool _valid_assignment_target(const String &p_target) {
    const String s = p_target.strip_edges();
    if (s.is_empty()) return false;
    const char32_t first = s[0];
    if (!((first >= 'a' && first <= 'z') || (first >= 'A' && first <= 'Z') || first == '_')) return false;
    for (int i = 1; i < s.length(); i++) if (!_expr_ident_char(s[i])) return false;
    return true;
}

static bool _valid_vehicle_ai_bool_expression(const String &p_expr) {
    String s = p_expr.strip_edges();
    if (s.is_empty()) return false;
    const String upper = s.to_upper();
    if (upper == "TRUE" || upper == "FALSE") return true;
    bool negated = false;
    if (s.begins_with("!")) { negated = true; s = s.substr(1).strip_edges(); }
    if (s.is_empty() || !_expr_ident_char(s[0]) || (s[0] >= '0' && s[0] <= '9')) return false;
    for (int i = 1; i < s.length(); i++) if (!_expr_ident_char(s[i])) return false;
    return true;
}

static bool _valid_assignment_expression(const String &p_expr) {
    const String s = p_expr.strip_edges();
    if (_valid_scalar_expression(s)) return true;
    if (s.length() >= 2 && s[0] == '"' && s[s.length() - 1] == '"') {
        bool escape = false;
        for (int i = 1; i < s.length() - 1; i++) {
            const char32_t c = s[i];
            if (c == '\n' || c == '\r') return false;
            if (!escape && c == '"') return false;
            if (!escape && c == '\\') { escape = true; continue; }
            escape = false;
        }
        return !escape;
    }
    return false;
}

static String _difficulty_const(int p_value) {
    switch (p_value) {
        case 0: return "MISSION_DIFFICULTY_EASY";
        case 1: return "MISSION_DIFFICULTY_NORMAL";
        case 2: return "MISSION_DIFFICULTY_HARD";
        case 3: return "MISSION_DIFFICULTY_HARDEST";
        case 4: return "MISSION_DIFFICULTY_INFERNO";
        default: return "MISSION_DIFFICULTY_NORMAL";
    }
}

// The game finds a route by the name of one of its POINTS, never by the name of the group: so do all SetAiRoute, flying group
// and CreateMob_Path calls of its own missions. An unnamed first point takes the name of the route, a name the user gave stays.
static String _first_point_name(const EDF6MissionCompiler::RouteIR &p_route) {
    if (p_route.points.is_empty() || p_route.points[0].name.begins_with(String::utf8("名無し"))) return p_route.name; // "no name", also its "_copy"
    return p_route.points[0].name;
}
static String _route_name(const EDF6MissionCompiler::ProjectIR &p, const String &p_id) {
    int i = _find_route_index(p, p_id); return i >= 0 ? _first_point_name(p.routes[i]) : String();
}
static String _area_name(const EDF6MissionCompiler::ProjectIR &p, const String &p_id) {
    int i = _find_area_index(p, p_id); return i >= 0 ? p.areas[i].name : String();
}
static String _map_object_reference_name(const EDF6MissionCompiler::ProjectIR &p, const String &p_id) {
    int i = _find_map_object_reference_index(p, p_id); return i >= 0 ? p.map_object_references[i].name : String();
}

static String _event_slot(int p_index) {
    String digits = itos(p_index);
    while (digits.length() < 4) digits = "0" + digits;
    return "__" + digits;
}

static String _resurrection_target_expression(const EDF6MissionCompiler::ProjectIR &p, const String &p_expr, String &r_error) {
    const String s = p_expr.strip_edges();
    if (s.is_empty()) { r_error = "ObjectResurrection target expression is empty."; return String(); }
    const String marker = ".Follower("; const int pos = s.find(marker);
    String base = s; String suffix;
    if (pos >= 0) {
        if (!s.ends_with(")") || pos == 0) { r_error = "ObjectResurrection supports only entity or entity.Follower(index_expr)."; return String(); }
        base = s.substr(0, pos).strip_edges(); const String idx = s.substr(pos + marker.length(), s.length() - (pos + marker.length()) - 1).strip_edges();
        if (!_valid_scalar_expression(idx)) { r_error = "ObjectResurrection follower index is not a safe scalar expression: " + idx; return String(); }
        suffix = ".Follower(" + idx + ")";
    }
    const int ent = _find_entity_index(p, base);
    if (ent < 0 || !_entity_has_handle(p.entities[ent].type)) { r_error = "ObjectResurrection references unknown/non-handle entity: " + base; return String(); }
    return _entity_handle_expr(p, ent) + suffix;
}

static String _speak_target_expression(const EDF6MissionCompiler::ProjectIR &p, const String &p_expr, String &r_error) {
    const String s = p_expr.strip_edges();
    if (s.is_empty()) { r_error = "Speak_Single target expression is empty."; return String(); }
    const String follower = ".Follower(";
    const int fp = s.find(follower);
    if (fp >= 0) {
        if (!s.ends_with(")") || fp == 0) { r_error = "Speak_Single follower target must be entity.Follower(index_expr)."; return String(); }
        const String base = s.substr(0, fp).strip_edges();
        const String idx = s.substr(fp + follower.length(), s.length() - (fp + follower.length()) - 1).strip_edges();
        if (!_valid_scalar_expression(idx)) { r_error = "Speak_Single follower index is not a safe scalar expression: " + idx; return String(); }
        const int ent = _find_entity_index(p, base);
        if (ent < 0 || !_entity_has_handle(p.entities[ent].type)) { r_error = "Speak_Single follower base is unknown/non-handle: " + base; return String(); }
        return _entity_handle_expr(p, ent) + ".Follower(" + idx + ")";
    }
    const int ent = _find_entity_index(p, s);
    if (ent >= 0 && _entity_has_handle(p.entities[ent].type)) return _entity_handle_expr(p, ent);
    const String near_prefix = "g_soldiers.Near(TALK_DEFAULT)[";
    const String far_prefix = "g_soldiers.Far(TALK_DEFAULT)[";
    String prefix;
    if (s.begins_with(near_prefix)) prefix = near_prefix;
    else if (s.begins_with(far_prefix)) prefix = far_prefix;
    else { r_error = "Speak_Single target must be entity, entity.Follower(index), or g_soldiers.Near/Far(TALK_DEFAULT)[index]."; return String(); }
    if (!s.ends_with("]")) { r_error = "Speak_Single soldier selector is malformed: " + s; return String(); }
    const String idx = s.substr(prefix.length(), s.length() - prefix.length() - 1).strip_edges();
    if (!_valid_scalar_expression(idx)) { r_error = "Speak_Single soldier selector index is not a safe scalar expression: " + idx; return String(); }
    return prefix + idx + "]";
}

static String _object_reference_expression(const EDF6MissionCompiler::ProjectIR &p, const String &mode, int player_index, const String &entity_ref, String &r_error, const String &label) {
    if (player_index < 0) { r_error = label + " player index cannot be negative."; return String(); }
    if (mode == "player_object") return "GetPlayerObject(" + itos(player_index) + ")";
    if (mode == "player_object_id") return "GetPlayerObjectID(" + itos(player_index) + ")";
    if (mode != "entity") { r_error = label + " has unsupported object reference mode: " + mode; return String(); }
    const int ent = _find_entity_index(p, entity_ref);
    if (ent < 0 || !_entity_has_handle(p.entities[ent].type)) { r_error = label + " references unknown/non-handle entity: " + entity_ref; return String(); }
    return _entity_handle_expr(p, ent);
}

static String _factor_line(const EDF6MissionCompiler::ProjectIR &p, const EDF6MissionCompiler::FactorIR &f, String &r_error) {
    if (f.type == "wait") return "e.Factor_Wait(" + _f(f.seconds) + ");";
    if (f.type == "wait_nc") return "e.Factor_WaitNC(" + _f(f.seconds) + ");";
    if (f.type == "timer") return "e.Factor_Timer(" + itos(f.timer_id) + ", " + _f(f.seconds) + ");";
    if (f.type == "all_enemy_destroyed") return "e.Factor_AllEnemyDestroy(" + _f(f.seconds) + ");";
    if (f.type == "team_object_count") return "e.Factor_TeamObjectCount(" + _team_const(f.team) + ", " + itos(f.count) + ");";
    if (f.type == "area_team_object_count") return "e.Factor_AreaTeamObjectCount(" + _q(_area_name(p, f.area_ref)) + ", " + _team_const(f.team) + ", " + itos(f.count) + ");";
    if (f.type == "team_encount") return "e.Factor_TeamEncount(" + _team_const(f.team) + ");";
    if (f.type == "team_not_encount") return "e.Factor_TeamNotEncount(" + _team_const(f.team) + ");";
    if (f.type == "flag_on") return "e.Factor_FlagOn(" + _flag_symbol(f.flag_name) + ");";
    if (f.type == "flag_off") return "e.Factor_FlagOff(" + _flag_symbol(f.flag_name) + ");";
    if (f.type == "player_area_in") return "e.Factor_PlayerAreaIn(" + _q(_area_name(p, f.area_ref)) + ");";
    if (f.type == "player_area_in_meeting") return "e.Factor_PlayerAreaIn_Meeting(" + _q(_area_name(p, f.area_ref)) + ");";
    if (f.type == "generator_enemy_count") return "e.Factor_GeneratorEnemyCount(" + f.generator_count_expression.strip_edges() + ");";
    if (f.type == "object_resurrection") { const String target = _resurrection_target_expression(p, f.secondary_target_ref, r_error); if (!r_error.is_empty()) return String(); return "e.Factor_ObjectResurrection(" + target + ");"; }
    if (f.type == "group_object_count") return "e.Factor_GroupObjectCount(" + _object_group_var(f.group_ref) + ", " + _rewrite_group_expression(f.group_count_expression, f.group_ref) + ");";
    if (f.type == "group_object_encount") return "e.Factor_GroupObjectEncount(" + _object_group_var(f.group_ref) + ");";
    if (f.type == "group_object_distance") return "e.Factor_GroupObjectDistance(" + _object_group_var(f.group_ref) + ", " + _rewrite_group_expression(f.group_value_expression, f.group_ref) + ");";
    if (f.type == "group_object_durability") return "e.Factor_GroupObjectDurability(" + _object_group_var(f.group_ref) + ", " + _rewrite_group_expression(f.group_value_expression, f.group_ref) + ");";
    if (f.type == "difficulty_over_equ") return "e.Factor_DifficultyOverEqu(" + _difficulty_const(f.difficulty) + ");";
    if (f.type == "difficulty_less_equ") return "e.Factor_DifficultyLessEqu(" + _difficulty_const(f.difficulty) + ");";
    if (f.type == "is_retry") return "e.Factor_IsRetry();";
    if (f.type == "is_not_retry") return "e.Factor_IsNotRetry();";
    if (f.type == "is_online_mode") return "e.Factor_IsOnlineMode(" + String(f.condition_value ? "true" : "false") + ");";
    if (f.type == "team_big_object_count") return "e.Factor_TeamBigObjectCount(" + _team_const(f.team) + ", " + itos(f.count) + ");";
    const int ent = _find_entity_index(p, f.target_ref);
    if (ent < 0) { r_error = "Factor references unknown entity: " + f.target_ref; return String(); }
    const String v = _entity_handle_expr(p, ent);
    if (f.type == "object_durability") return "e.Factor_ObjectDurability(" + v + ", " + _f(f.number_value) + ");";
    if (f.type == "object_destroyed") return "e.Factor_ObjectDestroy(" + v + ");";
    if (f.type == "object_alive") return "e.Factor_ObjectAlive(" + v + ");";
    if (f.type == "object_encount") return "e.Factor_ObjectEncount(" + v + ");";
    if (f.type == "ride_vehicle") return "e.Factor_RideVehicle(" + v + ");";
    if (f.type == "ai_move_end") return "e.Factor_AiMoveEnd(" + v + ");";
    if (f.type == "ai_move_end_or_die") return "e.Factor_AiMoveEndOrDie(" + v + ");";
    if (f.type == "ai_follow") return "e.Factor_AiFollow(" + v + ");";
    if (f.type == "player_object_distance") return "e.Factor_PlayerObjectDistance(" + v + ", " + _f(f.number_value) + ");";
    if (f.type == "point_distance") return "e.Factor_PointDistance(" + v + ", " + _q(f.area_ref) + ", " + _f(f.number_value) + ");";
    if (f.type == "object_area_in") return "e.Factor_ObjectAreaIn(" + v + ", " + _q(_area_name(p, f.area_ref)) + ");";
    if (f.type == "object_distance") { const int ent2 = _find_entity_index(p, f.secondary_target_ref); if (ent2 < 0) { r_error = "Object-distance factor references unknown secondary entity: " + f.secondary_target_ref; return String(); } return "e.Factor_ObjectDistance(" + v + ", " + _entity_handle_expr(p, ent2) + ", " + _f(f.number_value) + ");"; }
    if (f.type == "object_parts_count") return "e.Factor_ObjectPartsCount(" + v + ", " + f.parts_filter_expression.strip_edges() + ", " + f.parts_count_expression.strip_edges() + ");";
    if (f.type == "jormungand_face_wait_phase3") return "e.Factor_JormungandFace_WaitPhase3(" + v + ");";
    if (f.type == "vehicle_weapon_ammo_empty") return "e.Factor_VehicleWeaponAmmoEmpty(" + v + ");";
    if (f.type == "wait_generator_end") return "e.Factor_WaitGeneratorEnd(" + v + ", " + f.generator_slot_expression.strip_edges() + ");";
    r_error = "Unsupported common factor type: " + f.type;
    return String();
}

static bool _special_spawn_type(const String &p_type) {
    return p_type == "enemy_spawn" || p_type == "enemy2" || p_type == "enemy_squad" || p_type == "flying_enemy_squad_area" || p_type == "mob_path";
}

static String _special_or(const String &p_expr, const String &p_fallback) {
    const String s = p_expr.strip_edges();
    return s.is_empty() ? p_fallback : s;
}

static bool _quoted_string_expression(const String &p_expr) {
    const String s = p_expr.strip_edges();
    return s.length() >= 2 && s[0] == '"' && s[s.length() - 1] == '"';
}

static bool _dynamic_special_spawn_location(const EDF6MissionCompiler::EntityIR &p_e) {
    const bool dynamic_special = _special_spawn_type(p_e.type) && !p_e.special_spawn_location_expression.strip_edges().is_empty() && !_quoted_string_expression(p_e.special_spawn_location_expression);
    const bool dynamic_story = p_e.type == "story_npc" && !p_e.special_spawn_location_expression.strip_edges().is_empty() && !_quoted_string_expression(p_e.special_spawn_location_expression);
    return dynamic_special || dynamic_story;
}


static bool _story_void_helper(const String &h) {
    return h == "CreateSergentFollower" || h == "CreateSergentFollower2" || h == "CreateSergentFollower2_n605";
}
static bool _story_helper_known(const String &h) {
    static const char *names[] = { "CreateSergent","CreateSergentFollower","CreateSergentFollower2","CreateSergentSquad","CreateSergent_n605","CreateSergentSquad_n605","CreateSergentSquad_OMG","CreateSergentFollower2_n605","CreateColonel","CreateColonel_NoWeapon","CreateColonelSquad","CreateLieutenant","CreateLieutenantSquad","CreateProfessor","CreateProfessor_NoWeapon","CreateProfessor_Brazer","CreateProfessorSquad","CreateCorporal","CreateCorporal_n604","CreateCorporal_n604_Squad" };
    for (const char *n : names) if (h == n) return true; return false;
}
static bool _story_helper_has_radius(const String &h) { return h.contains("Squad") || h == "CreateSergentFollower"; }
static bool _story_helper_has_leader_resource(const String &h) { return h == "CreateLieutenant" || h == "CreateLieutenantSquad"; }
static bool _story_helper_has_member_resource(const String &h) { return h == "CreateColonelSquad" || h == "CreateLieutenantSquad" || h == "CreateProfessorSquad" || h == "CreateCorporal_n604_Squad"; }
static bool _story_helper_has_member_count(const String &h) { return _story_helper_has_member_resource(h); }
static bool _story_helper_three_points(const String &h) { return h == "CreateSergentFollower2" || h == "CreateSergentFollower2_n605"; }

static String _story_call(const EDF6MissionCompiler::EntityIR &e, const String &fallback_point, String &r_error) {
    const String h=e.story_helper.strip_edges(); if (!_story_helper_known(h)) { r_error="Unsupported ASCOMMON story helper: "+h; return String(); }
    const String p1=_special_or(e.special_spawn_location_expression, fallback_point);
    const String level=_special_or(e.special_spawn_primary_level_expression, _f(e.hp_scale));
    const String follow=_special_or(e.special_spawn_active_expression, String(e.active ? "true" : "false"));
    Vector<String> a; a.push_back(p1);
    if (_story_helper_three_points(h)) { a.push_back(e.special_spawn_primary_resource_expression.strip_edges()); a.push_back(e.special_spawn_secondary_resource_expression.strip_edges()); a.push_back(level); a.push_back(follow); }
    else if (h == "CreateSergentFollower") { a.push_back(_special_or(e.special_spawn_radius_expression, _f(e.radius))); a.push_back(level); a.push_back(follow); }
    else if (h == "CreateLieutenant") { a.push_back(e.special_spawn_primary_resource_expression.strip_edges()); a.push_back(level); a.push_back(follow); }
    else if (h == "CreateLieutenantSquad") { a.push_back(_special_or(e.special_spawn_radius_expression, _f(e.radius))); a.push_back(e.special_spawn_primary_resource_expression.strip_edges()); a.push_back(e.special_spawn_secondary_resource_expression.strip_edges()); a.push_back(e.special_spawn_count_expression.strip_edges()); a.push_back(level); a.push_back(follow); }
    else if (_story_helper_has_member_resource(h)) { a.push_back(_special_or(e.special_spawn_radius_expression, _f(e.radius))); a.push_back(e.special_spawn_secondary_resource_expression.strip_edges()); a.push_back(e.special_spawn_count_expression.strip_edges()); a.push_back(level); a.push_back(follow); }
    else if (_story_helper_has_radius(h)) { a.push_back(_special_or(e.special_spawn_radius_expression, _f(e.radius))); a.push_back(level); a.push_back(follow); }
    else { a.push_back(level); a.push_back(follow); }
    String out=h+"("; for(int i=0;i<a.size();i++){ if(i) out+=", "; out+=a[i]; } out+=")"; return out;
}

static String _spawn_action(const EDF6MissionCompiler::ProjectIR &p, int p_ent, String &r_error) {
    const auto &e = p.entities[p_ent];
    const String v = _entity_var(p_ent);
    String s;
    if (e.type == "enemy_group") {
        s = "CreateEnemyGroup(" + _q(e.name) + ", " + _f(e.radius) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "enemy_group_ug") {
        s = "CreateEnemyGroupUG(" + _q(e.name) + ", " + _f(e.radius) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "enemy_group_spawn") {
        s = "CreateEnemyGroup_Spawn(" + _q(e.name) + ", " + _f(e.radius) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ", " + _f(e.spawn_delay) + ");";
    } else if (e.type == "enemy_group_ug_spawn") {
        s = "CreateEnemyGroupUG_Spawn(" + _q(e.name) + ", " + _f(e.radius) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ", " + _f(e.spawn_delay) + ");";
    } else if (e.type == "enemy_group_area") {
        s = "CreateEnemyGroup_Area(" + _q(_area_name(p, e.area_id)) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "enemy_group_area_spawn") {
        s = "CreateEnemyGroup_Area_Spawn(" + _q(_area_name(p, e.area_id)) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ", " + _f(e.spawn_delay) + ");";
    } else if (e.type == "flying_enemy_group_area") {
        s = "CreateFlyingEnemyGroup_Area(" + _q(_area_name(p, e.area_id)) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "flying_enemy_group_area_route") {
        s = "CreateFlyingEnemyGroup_Area_Route(" + _q(_area_name(p, e.area_id)) + ", " + _q(_route_name(p, e.route_id)) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "flying_enemy_group_on_route") {
        s = "CreateFlyingEnemyGroup_OnRoute(" + _q(_route_name(p, e.route_id)) + ", " + _f(e.route_distance) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "flying_enemy_squad_area") {
        const String loc = _special_or(e.special_spawn_location_expression, _q(_area_name(p, e.area_id)));
        const String primary = _special_or(e.special_spawn_primary_resource_expression, _q(e.resource_path));
        const String primary_level = _special_or(e.special_spawn_primary_level_expression, _f(e.hp_scale));
        const String secondary = _special_or(e.special_spawn_secondary_resource_expression, _q(e.secondary_resource_path));
        const String count = _special_or(e.special_spawn_count_expression, itos(e.count));
        const String secondary_level = _special_or(e.special_spawn_secondary_level_expression, _f(e.secondary_hp_scale));
        const String active = _special_or(e.special_spawn_active_expression, String(e.active ? "true" : "false"));
        s = v + " = CreateFlyingEnemySquad_Area(" + loc + ", " + primary + ", " + primary_level + ", " + secondary + ", " + count + ", " + secondary_level + ", " + active + ");";
    } else if (e.type == "enemy_squad") {
        const String loc = _special_or(e.special_spawn_location_expression, _q(e.name));
        const String radius = _special_or(e.special_spawn_radius_expression, _f(e.radius));
        const String primary = _special_or(e.special_spawn_primary_resource_expression, _q(e.resource_path));
        const String primary_level = _special_or(e.special_spawn_primary_level_expression, _f(e.hp_scale));
        const String secondary = _special_or(e.special_spawn_secondary_resource_expression, _q(e.secondary_resource_path));
        const String count = _special_or(e.special_spawn_count_expression, itos(e.count));
        const String secondary_level = _special_or(e.special_spawn_secondary_level_expression, _f(e.secondary_hp_scale));
        const String active = _special_or(e.special_spawn_active_expression, String(e.active ? "true" : "false"));
        s = v + " = CreateEnemySquad(" + loc + ", " + radius + ", " + primary + ", " + primary_level + ", " + secondary + ", " + count + ", " + secondary_level + ", " + active + ");";
    } else if (e.type == "mob_path") {
        const String loc = _special_or(e.special_spawn_location_expression, _q(_route_name(p, e.route_id)));
        const String count = _special_or(e.special_spawn_count_expression, itos(e.count));
        const String delay = _special_or(e.special_spawn_delay_expression, _f(e.spawn_delay));
        const String lifetime = _special_or(e.special_spawn_lifetime_expression, _f(e.lifetime));
        s = "CreateMob_Path(" + loc + ", " + count + ", " + delay + ", " + lifetime + ");";
    } else if (e.type == "enemy") {
        s = v + " = CreateEnemy(" + _q(e.name) + ", " + _q(e.resource_path) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "enemy_spawn") {
        const String loc = _special_or(e.special_spawn_location_expression, _q(e.name));
        const String primary = _special_or(e.special_spawn_primary_resource_expression, _q(e.resource_path));
        const String level = _special_or(e.special_spawn_primary_level_expression, _f(e.hp_scale));
        const String active = _special_or(e.special_spawn_active_expression, String(e.active ? "true" : "false"));
        const String arg5 = e.special_spawn_native_arg5_expression.strip_edges();
        if (arg5.is_empty()) { r_error = "CreateEnemy_Spawn requires its shipping-proven fifth native argument"; return String(); }
        s = "CreateEnemy_Spawn(" + loc + ", " + primary + ", " + level + ", " + active + ", " + arg5 + ");";
    } else if (e.type == "enemy2") {
        const String loc = _special_or(e.special_spawn_location_expression, _q(e.name));
        const String primary = _special_or(e.special_spawn_primary_resource_expression, _q(e.resource_path));
        const String level = _special_or(e.special_spawn_primary_level_expression, _f(e.hp_scale));
        const String active = _special_or(e.special_spawn_active_expression, String(e.active ? "true" : "false"));
        s = v + " = CreateEnemy2(" + loc + ", " + primary + ", " + level + ", " + active + ");";
    } else if (e.type == "story_npc" || e.type == "story_followers") {
        const String call=_story_call(e, _q(e.name), r_error); if (call.is_empty()) return String();
        s = e.type == "story_npc" ? (v + " = " + call + ";") : (call + ";");
    } else if (e.type == "transporter" || e.type == "friend_transporter") {
        const String fn = e.type == "friend_transporter" ? String("CreateFriendTransporter") : String("CreateTransporter");
        s = v + " = " + fn + "(" + e.special_spawn_location_expression.strip_edges() + ", " + e.special_spawn_radius_expression.strip_edges() + ", " + e.special_spawn_primary_resource_expression.strip_edges() + ", " + e.special_spawn_secondary_resource_expression.strip_edges() + ", " + e.special_spawn_count_expression.strip_edges() + ", " + e.special_spawn_primary_level_expression.strip_edges() + ");";
    } else if (e.type == "dropboat_crew" || e.type == "route_guide_handle" || e.type == "ui_handle") {
        // Derived handle: declaration is emitted globally; owning action writes the assignment.
        return String();
    } else if (e.type == "parts_object") {
        const int parent = _find_entity_index(p, e.parent_entity_ref);
        if (parent < 0 || !_entity_has_handle(p.entities[parent].type)) { r_error = "Parts object requires a handle-producing parent: " + e.parent_entity_ref; return String(); }
        s = v + " = " + _entity_handle_expr(p, parent) + ".GetPartsObject(" + e.part_group_expression.strip_edges() + ", " + e.part_index_expression.strip_edges() + ");";
    } else if (e.type == "friend") {
        s = v + " = CreateFriend(" + _q(e.name) + ", " + _q(e.resource_path) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "friend_squad") {
        s = v + " = CreateFriendSquad(" + _q(e.name) + ", " + _f(e.radius) + ", " + _q(e.resource_path) + ", " + _q(e.secondary_resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "friend_group") {
        s = v + " = CreateFriendGroup(" + _q(e.name) + ", " + _f(e.radius) + ", " + _q(e.resource_path) + ", " + itos(e.count) + ", " + _f(e.hp_scale) + ", " + String(e.active ? "true" : "false") + ");";
    } else if (e.type == "neutral") {
        s = v + " = CreateNeutral(" + _q(e.name) + ", " + _q(e.resource_path) + ", " + _f(e.hp_scale) + ");";
    } else if (e.type == "vehicle") {
        s = v + " = CreateVehicle(" + _q(e.name) + ", " + _q(e.resource_path) + ");";
    } else if (e.type == "vehicle_scaled") {
        s = v + " = CreateVehicle2(" + _q(e.name) + ", " + _q(e.resource_path) + ", " + _f(e.hp_scale) + ");";
    } else {
        r_error = "Unsupported common entity type: " + e.type;
        return String();
    }
    const bool chain_speed = e.move_speed >= 0.0f && (_entity_chains_route(e.type) || e.type == "flying_enemy_group_on_route" || e.type == "flying_enemy_group_area_route");
    if (_entity_chains_route(e.type) && (!e.route_id.is_empty() || chain_speed) && e.type.ends_with("_spawn")) {
        // CreateEnemyGroup_Spawn(..., delay); -> CreateEnemyGroup(...).Spawn(delay); the form the game follows with a route.
        s = s.replace_first("_Spawn(", "(").trim_suffix(", " + _f(e.spawn_delay) + ");") + ").Spawn(" + _f(e.spawn_delay) + ");";
    }
    if (_entity_chains_route(e.type) && !e.route_id.is_empty()) s = s.trim_suffix(";") + ".SetAiRoute(" + _q(_route_name(p, e.route_id)) + ");";
    if (chain_speed) s = s.trim_suffix(";") + ".SetAiMoveSpeed(" + _f(e.move_speed) + ");";
    if (_entity_has_handle(e.type) && !e.route_id.is_empty()) s += "\n        SetAiRoute(" + v + ", " + _q(_route_name(p, e.route_id)) + ");";
    if (_entity_has_handle(e.type) && e.move_speed >= 0.0f) s += "\n        SetAiMoveSpeed(" + v + ", " + _f(e.move_speed) + ");";
    return s;
}

static bool _valid_condition_operator(const String &p_op) {
    const String op = p_op.strip_edges();
    return op == "==" || op == "!=" || op == "<" || op == "<=" || op == ">" || op == ">=";
}

static String _condition_term_line(const EDF6MissionCompiler::ProjectIR &p, const EDF6MissionCompiler::ActionIR &a, bool p_second, String &r_error) {
    const String source = (p_second ? a.condition_term2_source : a.condition_term1_source).strip_edges();
    const String lhs_expr = (p_second ? a.condition_term2_lhs_expression : a.condition_term1_lhs_expression).strip_edges();
    const String op = (p_second ? a.condition_term2_operator : a.condition_term1_operator).strip_edges();
    const String value = (p_second ? a.condition_term2_value : a.condition_term1_value).strip_edges();
    String lhs;
    if (source == "difficulty") lhs = "GetDifficulty()";
    else if (source == "online") lhs = "IsOnlineMode()";
    else if (source == "retry") lhs = "IsRetry()";
    else if (source == "player_soldier_type") {
        if (!_valid_scalar_expression(lhs_expr)) { r_error = "Player soldier-type condition requires a safe player index expression: " + lhs_expr; return String(); }
        lhs = "GetPlayerSoldierType(" + lhs_expr + ")";
    }
    else if (source == "online_client") lhs = "Online_IsClient()";
    else if (source == "player_count") lhs = "PlayerCount()";
    else if (source == "ai_move_end" || source == "ai_move_end_receiver" || source == "alive" || source == "validity") {
        String target = lhs_expr;
        const int ent = _find_entity_index(p, target);
        if (ent >= 0 && _entity_has_handle(p.entities[ent].type)) target = _entity_handle_expr(p, ent);
        else if (!_valid_scalar_expression(target)) { r_error = "Object predicate target is not a known entity or safe native expression: " + lhs_expr; return String(); }
        if (source == "ai_move_end") lhs = "IsAiMoveEnd(" + target + ")";
        else if (source == "ai_move_end_receiver") lhs = target + ".IsAiMoveEnd()";
        else if (source == "alive") lhs = target + ".IsAlive()";
        else lhs = target + ".IsValidity()";
    }
    else if (source == "expression") {
        if (!_valid_scalar_expression(lhs_expr)) { r_error = "Conditional expression lhs is not a safe scalar/native expression: " + lhs_expr; return String(); }
        lhs = lhs_expr;
    } else { r_error = "Unsupported conditional term source: " + source; return String(); }
    if (!_valid_condition_operator(op)) { r_error = "Unsupported conditional comparison operator: " + op; return String(); }
    if (source == "online" || source == "retry" || source == "online_client" || source == "ai_move_end" || source == "ai_move_end_receiver" || source == "alive" || source == "validity") {
        const String v = value.to_lower();
        if (v != "true" && v != "false" && v != "0" && v != "1") { r_error = "Boolean condition rhs must be true/false (or 0/1): " + value; return String(); }
        if ((source == "online_client" || source == "ai_move_end" || source == "ai_move_end_receiver" || source == "alive" || source == "validity") && op != "==" && op != "!=") { r_error = "Boolean/object predicate conditions support only == or !=."; return String(); }
    } else if (!_valid_scalar_expression(value)) { r_error = "Conditional rhs is not a safe scalar/native expression: " + value; return String(); }
    if (source == "player_soldier_type" && op != "==" && op != "!=") { r_error = "Player soldier-type conditions support only == or !=."; return String(); }
    return lhs + " " + op + " " + value;
}

static String _condition_expression(const EDF6MissionCompiler::ProjectIR &p, const EDF6MissionCompiler::ActionIR &a, String &r_error) {
    String out = _condition_term_line(p, a, false, r_error); if (!r_error.is_empty()) return String();
    if (a.condition_term2_source != "none") {
        const String second = _condition_term_line(p, a, true, r_error); if (!r_error.is_empty()) return String();
        if (a.condition_join != "and" && a.condition_join != "or") { r_error = "Conditional join must be and/or."; return String(); }
        out += a.condition_join == "or" ? " || " + second : " && " + second;
    }
    return out;
}

static String _action_lines(const EDF6MissionCompiler::ProjectIR &p, const EDF6MissionCompiler::ActionIR &a, String &r_error) {
    if (a.type == "carrier_respawn_tick") {
        const int ti=_find_entity_index(p,a.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type)){r_error="Carrier respawn tick requires assignable Object entity: "+a.target_ref;return String();}
        const String h=_entity_handle_expr(p,ti), speed=a.controller_speed_expression.strip_edges(), route=_route_name(p,a.route_ref);
        String out="if( IsAiMoveEnd("+h+") == true ){\n    DeleteObject("+h+");\n";
        const String gate=a.controller_enable_variable.strip_edges(); if(!gate.is_empty()) out += "    if( "+gate+" ){\n        "; else out += "    ";
        out += h+" = _InheritHashCode("+h+",CreateNeutral("+_q(a.controller_spawn_point)+", \"app:/object/e508_carrier.sgo\", 1.0f ));\n";
        out += gate.is_empty()?"    ":"        "; out += "SetAiMoveSpeed("+h+", "+speed+");\n";
        out += gate.is_empty()?"    ":"        "; out += "SetAiRoute("+h+", "+_q(route)+");\n";
        if(!gate.is_empty()) out += "    }\n"; out += "}"; return out;
    }
    if (a.type == "timeship_flying_loop_tick") {
        const int ti=_find_entity_index(p,a.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type)){r_error="TimeShip flying-loop tick requires assignable Object entity: "+a.target_ref;return String();}
        const String h=_entity_handle_expr(p,ti), speed=a.controller_speed_expression.strip_edges(), route=_route_name(p,a.route_ref);
        String out="if( "+h+".IsAiMoveEnd() == true )\n    "+h+".Delete();\n\nif( !"+h+".IsAlive() ){\n";
        out += "    string point = "+h+".IsInitialized()?"+_q(a.controller_respawn_point)+":"+_q(a.controller_spawn_point)+";\n";
        out += "    "+h+" = CreateNeutral(point, \"app:/object/e611_timeship_light.sgo\", 1);\n";
        out += "    "+h+".SetAiMoveSpeed("+speed+");\n    "+h+".SetAiRoute("+_q(route)+");\n}"; return out;
    }
    if (a.type == "move_end_delete_squad_tick") {
        const String h=_object_target_expression(p,a.target_ref,r_error,"MoveEndAndDeleteSquad target"); if(!r_error.is_empty())return String();
        return "if( "+h+".IsValidity() && IsAiMoveEnd("+h+") ){ DeleteSquad("+h+"); }";
    }
    if (a.type == "flying_generator_tick") {
        const String cv=_controller_state_var(a,"create"), dv=_controller_state_var(a,"delete"), ov=_controller_state_var(a,"object");
        String out="if("+cv+"-- == 0 ){\n    "+ov+" = CreateEnemy2("+_q(a.controller_spawn_point)+", \"app:/object/e505_generator.sgo\", 1.0f, FALSE);\n    "+ov+".Action(E505_GENERATOR_ACTION_FALL3000);\n}\n";
        out += "if("+cv+" < 0 ){\n    if( "+dv+"-- == 0 ) "+ov+".Delete();\n}"; return out;
    }
    if (a.type == "persistent_variable") { return String(); } // declaration is hoisted to mission scope by build_ac
    if (a.type == "capture_parts_count") {
        const String target = _object_target_expression(p, a.target_ref, r_error, "GetPartsObjectCount target");
        if (!r_error.is_empty()) return String();
        const String var = a.assignment_target.strip_edges();
        const String filter = a.special_native_arg1_expression.strip_edges();
        if (!_valid_assignment_target(var) || !_valid_special_native_expression(filter)) { r_error = "GetPartsObjectCount capture requires a persistent scalar target and safe parts-filter expression."; return String(); }
        return var + " = GetPartsObjectCount(" + target + ", " + filter + ");";
    }
    if (a.type == "scalar_assign") {
        const String target = a.assignment_target.strip_edges();
        const String expr = a.assignment_expression.strip_edges();
        const String op = a.assignment_operator.strip_edges();
        const String decl = a.assignment_declaration_type.strip_edges();
        if (!_valid_assignment_target(target) || expr.is_empty() || !_valid_assignment_expression(expr)) { r_error = "Scalar assignment requires a simple identifier target and safe scalar/string expression."; return String(); }
        if (op != "=" && op != "+=" && op != "-=" && op != "*=" && op != "/=") { r_error = "Unsupported scalar assignment operator: " + op; return String(); }
        if (!decl.is_empty() && decl != "int" && decl != "uint" && decl != "float" && decl != "double" && decl != "bool" && decl != "string" && decl != "Object" && decl != "ObjectGroup") { r_error = "Unsupported scalar declaration type: " + decl; return String(); }
        return (decl.is_empty() ? String() : decl + " ") + target + " " + op + " " + expr + ";";
    }
    if (a.type == "custom_call") {
        const String fn = a.text_value.strip_edges();
        const String args = a.text_value2.strip_edges();
        const String target = a.assignment_target.strip_edges();
        if (target.is_empty()) return fn + "(" + args + ");";
        return target + " = " + fn + "(" + args + ");";
    }
    if (a.type == "return_statement") {
        const String expr = a.assignment_expression.strip_edges();
        return expr.is_empty() ? String("return;") : ("return " + expr + ";");
    }
    if (a.type == "conditional_if" || a.type == "conditional_else" || a.type == "conditional_switch" || a.type == "switch_case" || a.type == "loop_while" || a.type == "loop_for") { r_error = "Structural action reached leaf lowering unexpectedly: " + a.type; return String(); }
    if (a.type == "spawn_entity") {
        int i = _find_entity_index(p, a.entity_ref); if (i < 0) { r_error = "Spawn action references unknown entity: " + a.entity_ref; return String(); }
        String spawned = _spawn_action(p, i, r_error); if (!r_error.is_empty()) return String();
        if (a.object_group_ref.strip_edges().is_empty()) return spawned;
        const String op = a.object_group_mode == "replace" ? " = " : " += ";
        const String begin_args = a.object_group_begin_expression.strip_edges();
        return "AddGroupObjectBegin(" + begin_args + ");\n" + spawned + "\n" + _object_group_var(a.object_group_ref) + op + "AddGroupObjectEnd();";
    }
    if (a.type == "object_group_add_entity" || a.type == "object_group_set_entity") {
        const int ent = _find_entity_index(p, a.target_ref);
        if (ent < 0 || !_entity_has_handle(p.entities[ent].type)) { r_error = "ObjectGroup member action requires a handle-producing entity: " + a.target_ref; return String(); }
        const String op = a.type == "object_group_set_entity" ? " = " : " += ";
        return _object_group_var(a.object_group_ref) + op + _entity_handle_expr(p, ent) + ".ToObjectGroup();";
    }
    if (a.type == "instant_generate_enemy_area") {
        const String fn=a.generator_area_function;
        String args=_q(a.generator_area_ref)+", "+_q(a.generator_resource_path)+", "+a.generator_count_expression.strip_edges()+", "+a.generator_level_expression.strip_edges()+", "+a.generator_unit_interval_expression.strip_edges()+", "+String(a.generator_encountered?"true":"false");
        if(fn=="InstantGenerateEnemy_AreaEX") args += ", "+_q(a.generator_area_ex_resource_path)+", "+_q(a.generator_area_ex_arg8_text)+", "+a.generator_area_ex_arg9_expression.strip_edges()+", "+_q(a.generator_area_ex_arg10_text);
        const String call=fn+"("+args+")";
        if(a.entity_ref.strip_edges().is_empty()) return call+";";
        const int ri=_find_entity_index(p,a.entity_ref); if(ri<0 || p.entities[ri].type!="special_native_object"){r_error="InstantGenerateEnemy_Area result must be a derived Object handle: "+a.entity_ref;return String();}
        return _entity_var(ri)+" = "+call+";";
    }
    if (a.type == "set_enemy_generator" || a.type == "set_instant_enemy_generator" || a.type == "cancel_enemy_generator") {
        const String target = _object_target_expression(p, a.target_ref, r_error, "Generator action target");
        if (!r_error.is_empty()) return String();
        const String slot = a.generator_slot_expression.strip_edges();
        if (a.type == "cancel_enemy_generator") return target + ".CancelEnemyGenerator(" + slot + ");";
        const String args = slot + ", " + _q(a.generator_resource_path) + ", " + a.generator_count_expression.strip_edges() + ", " + a.generator_level_expression.strip_edges() + ", " + a.generator_unit_interval_expression.strip_edges();
        if (a.type == "set_instant_enemy_generator") {
            if (a.generator_call_style == "global") return "SetInstantEnemyGenerator(" + target + ", " + args + ", " + String(a.generator_encountered ? "true" : "false") + ");";
            return target + ".SetInstantEnemyGenerator(" + args + ", " + String(a.generator_encountered ? "true" : "false") + ");";
        }
        if (a.generator_call_style == "global") return "SetEnemyGenerator(" + target + ", " + args + ", " + a.generator_wave_interval_expression.strip_edges() + ", " + String(a.generator_encountered ? "true" : "false") + ");";
        return target + ".SetEnemyGenerator(" + args + ", " + a.generator_wave_interval_expression.strip_edges() + ", " + String(a.generator_encountered ? "true" : "false") + ");";
    }
    if (a.type == "wait") return "Wait(" + _f(a.number_value) + ");";
    if (a.type == "bgm") return "Bgm(" + _q(a.text_value) + ");";
    if (a.type == "stop_bgm") return "StopBgm(" + _f(a.number_value) + ");";
    if (a.type == "crossfade_bgm") return "CrossFadeBgm(" + _q(a.text_value) + ", " + _f(a.number_value) + ");";
    if (a.type == "bgm2") return "Bgm2(" + _q(a.text_value) + ", " + _f(a.number_value) + ", " + _f(a.number_value2) + ");";
    if (a.type == "voice") return "Voice(" + _q(a.text_value) + ");";
    if (a.type == "wait_voice") return "WaitVoice();";
    if (a.type == "dialog_message") return "Dialog_Message(" + _q(a.text_value) + ");";
    if (a.type == "dialog_notification") {
        const String call = "Dialog_Notification(" + _q(a.text_value) + ")";
        if (a.ui_result_ref.strip_edges().is_empty()) return call + ";";
        const int ui=_find_entity_index(p,a.ui_result_ref); if(ui<0 || p.entities[ui].type!="ui_handle"){r_error="Dialog notification result requires ui_handle: "+a.ui_result_ref;return String();}
        return _entity_var(ui) + " = " + call + ";";
    }
    if (a.type == "enable_ai_random_talk") return "EnableAiRandomTalk();";
    if (a.type == "disable_ai_random_talk") return "DisableAiRandomTalk();";
    if (a.type == "set_enable_pause") return String("SetEnablePause(") + (a.bool_value ? "true" : "false") + ");";
    if (a.type == "send_team_encount") return "SendTeamEncount(" + _team_const(a.team) + ");";
    if (a.type == "set_flag_on") return "FlagOn(" + _flag_symbol(a.flag_name) + ");";
    if (a.type == "set_flag_off") return "FlagOff(" + _flag_symbol(a.flag_name) + ");";
    if (a.type == "mission_clear") { if(a.mission_clear_function=="MissionClear") return "MissionClear();"; if(a.mission_clear_function=="MissionClear_MissionPack2") return "MissionClear_MissionPack2();"; if(a.mission_clear_function=="MissionClear_Kaihen") return "MissionClear_Kaihen();"; if(a.mission_clear_function=="MissionClear_TimeMachine") return "MissionClear_TimeMachine();"; if(a.mission_clear_function=="FinalMissionClear") return "FinalMissionClear();"; return "MissionClear_EDF5();"; }
    if (a.type == "mission_result_exit") return "internal_Exit(MISSION_RESULT_CLEAR);";
    if (a.type == "mission_pack2_startup") { if(a.text_value.strip_edges().is_empty()){r_error="MissionPack2Startup requires a non-empty point name";return String();} return "MissionPack2Startup("+_q(a.text_value)+");"; }
    if (a.type == "mission_escape_clear") return a.mission_escape_clear_function == "MissionEscapeClear" ? "MissionEscapeClear();" : "MissionEscapeClear_EDF5();";
    if (a.type == "wait_ai_move_end") {
        const int ent = _find_entity_index(p, a.target_ref);
        if (ent < 0 || !_entity_has_handle(p.entities[ent].type)) { r_error = "WaitAiMoveEnd requires a handle-producing entity: " + a.target_ref; return String(); }
        const String v = _entity_handle_expr(p, ent);
        return a.navigation_ai_call_style == "receiver" ? (v + ".WaitAiMoveEnd();") : ("WaitAiMoveEnd(" + v + ");");
    }
    if (a.type == "set_player_move_speed_limit") return "SetPlayerMoveSpeedLimit(" + a.player_move_speed_expression.strip_edges() + ");";
    if (a.type == "reset_player_move_speed_limit") return "ResetPlayerMoveSpeedLimit();";
    if (a.type == "set_player_hud_show") return String("SetPlayerHudShow(") + (a.bool_value ? "true" : "false") + ");";
    if (a.type == "ui_create") { const int ui=_find_entity_index(p,a.ui_result_ref); if(ui<0 || p.entities[ui].type!="ui_handle"){r_error="UI create requires ui_handle result: "+a.ui_result_ref;return String();} String call; if(a.ui_create_function=="CreateUI_File") call="CreateUI_File("+_q(a.ui_name)+")"; else if(a.ui_create_function=="CreateUI") call="CreateUI("+_q(a.ui_name)+")"; else call="CreateUi("+_q(a.ui_name)+")"; return _entity_var(ui)+" = "+call+";"; }
    if (a.type == "ui_close" || a.type == "ui_wait_fade" || a.type == "ui_fade_control" || a.type == "ui_wait_close") { const int ui=_find_entity_index(p,a.ui_handle_ref); if(ui<0 || p.entities[ui].type!="ui_handle"){r_error="UI action requires ui_handle: "+a.ui_handle_ref;return String();} const String h=_entity_var(ui); if(a.type=="ui_close") return "CloseUi("+h+");"; if(a.type=="ui_wait_close") return h+".WaitClose();"; if(a.type=="ui_wait_fade") return a.ui_call_style=="receiver" ? h+".Fade_WaitComplete();" : "WaitFadeUiComplete("+h+");"; return a.ui_call_style=="receiver" ? h+".Fade_Control("+a.ui_fade_mode_expression.strip_edges()+", "+a.ui_fade_duration_expression.strip_edges()+");" : "FadeUiControl("+h+", "+a.ui_fade_mode_expression.strip_edges()+", "+a.ui_fade_duration_expression.strip_edges()+");"; }
    if (a.type == "story_message_create") { const int wi=_find_entity_index(p,a.story_window_result_ref); if(wi<0 || p.entities[wi].type!="story_message_window"){r_error="Story message create requires StoryMessageWindow result: "+a.story_window_result_ref;return String();} const String fn=(a.story_window_function=="BlackOutMessage")?String("BlackOutMessage"):String("WhiteOutMessage"); String args=a.story_window_seconds_expression.strip_edges(); if(!a.story_window_vertical_expression.strip_edges().is_empty() && a.story_window_vertical_expression.strip_edges()!="25") args += ", " + a.story_window_vertical_expression.strip_edges(); return "@"+_entity_var(wi)+" = "+fn+"("+args+");"; }
    if (a.type == "story_message_add_text") { const int wi=_find_entity_index(p,a.story_window_handle_ref); if(wi<0 || p.entities[wi].type!="story_message_window"){r_error="Story AddText requires StoryMessageWindow handle: "+a.story_window_handle_ref;return String();} String lhs; if(!a.assignment_target.strip_edges().is_empty()){ lhs=(a.assignment_declaration_type.strip_edges().is_empty()?String():a.assignment_declaration_type.strip_edges()+" ")+a.assignment_target.strip_edges()+" = "; } if(a.story_window_direct && lhs.is_empty()){ /* Beta 0.9 P1-N: each AddText_Direct is one row at once; rows of one line come in one go, the next line after its time. */ const String d=a.story_window_text_duration_expression.strip_edges(); String out; const PackedStringArray rows=a.story_window_text_key.replace("\r\n","\n").split("\n"); for(int r=0;r<rows.size();r++){ if(rows[r].strip_edges().is_empty()) continue; out += _entity_var(wi)+".AddText_Direct("+_q(rows[r])+", "+d+");\n"; } String w=d.trim_suffix("f"); if(w.is_valid_float()){ w=String::num(w.to_float(),6); if(w.find(".")<0) w+=".0"; w+="f"; } else w="("+d+")"; return out+"Wait("+w+");"; } return lhs+_entity_var(wi)+(a.story_window_direct ? ".AddText_Direct(" : ".AddText(")+_q(a.story_window_text_key)+", "+a.story_window_text_duration_expression.strip_edges()+");"; }
    if (a.type == "special_native_object_return" || a.type == "special_native_group_return") {
        const String kind = a.type == "special_native_object_return" ? String("object") : String("group");
        if (!_special_native_return_signature(a.special_native_function, kind, a.special_native_arg_count)) { r_error="Special native return signature mismatch: "+a.special_native_function; return String(); }
        const int ti=_find_entity_index(p,a.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type)){r_error="Special native return target is not a handle: "+a.target_ref;return String();}
        const String target=_entity_handle_expr(p,ti); const String raw[8]={a.special_native_arg1_expression,a.special_native_arg2_expression,a.special_native_arg3_expression,a.special_native_arg4_expression,a.special_native_arg5_expression,a.special_native_arg6_expression,a.special_native_arg7_expression,a.special_native_arg8_expression}; String joined;
        for(int si=0;si<a.special_native_arg_count;si++){String err; const String v=_special_native_arg_expression(p,raw[si],err); if(!err.is_empty()){r_error=err;return String();} if(si)joined+=", "; joined+=v;}
        const String call=target+"."+a.special_native_function+"("+joined+")";
        if (a.type == "special_native_group_return") { if(a.object_group_ref.strip_edges().is_empty()){r_error="Special native ObjectGroup return requires object_group_ref";return String();} const String op=a.object_group_mode=="replace"?" = ":" += "; return _object_group_var(a.object_group_ref)+op+call+";"; }
        const int ri=_find_entity_index(p,a.entity_ref); if(ri<0 || p.entities[ri].type!="special_native_object"){r_error="Special native Object return requires special_native_object result: "+a.entity_ref;return String();}
        const String assign=_entity_var(ri)+" = "+call;
        if(!a.object_group_ref.strip_edges().is_empty()){ if(a.object_group_mode!="append"){r_error="Special native Object return supports only proven ObjectGroup append semantics";return String();} return _object_group_var(a.object_group_ref)+" += "+assign+";"; }
        return assign+";";
    }
    if (a.type == "event_light_native") {
        if (!_event_light_signature(a.special_native_function, a.special_native_call_style, a.special_native_arg_count)) { r_error="EventLight signature/style mismatch: "+a.special_native_function; return String(); }
        const String raw[8]={a.special_native_arg1_expression,a.special_native_arg2_expression,a.special_native_arg3_expression,a.special_native_arg4_expression,a.special_native_arg5_expression,a.special_native_arg6_expression,a.special_native_arg7_expression,a.special_native_arg8_expression}; String joined;
        for(int si=0;si<a.special_native_arg_count;si++){String err; const String v=_special_native_arg_expression(p,raw[si],err); if(!err.is_empty()){r_error=err;return String();} if(si)joined+=", "; joined+=v;}
        if(a.special_native_call_style=="global_direct") return a.special_native_function+"("+joined+");";
        return "{ EventLightTool __ms_event_light; __ms_event_light."+a.special_native_function+"("+joined+"); }";
    }
    if (a.type == "alert_reinforce") return "Alert_Reinforce();";
    if (a.type == "compound_helper_call") return _compound_helper_lines(p, a, r_error);
    if (a.type == "special_native_call") {
        if (!_special_native_signature(a.special_native_function, a.special_native_call_style, a.special_native_arg_count)) { r_error="Special native signature/style mismatch: "+a.special_native_function; return String(); }
        String target;
        if(a.special_native_call_style!="global_direct"){ target=_object_target_expression(p,a.target_ref,r_error,"Special native target"); if(!r_error.is_empty()) return String(); }
        const String raw[8]={a.special_native_arg1_expression,a.special_native_arg2_expression,a.special_native_arg3_expression,a.special_native_arg4_expression,a.special_native_arg5_expression,a.special_native_arg6_expression,a.special_native_arg7_expression,a.special_native_arg8_expression}; String joined;
        for(int si=0;si<a.special_native_arg_count;si++){String err; const String v=_special_native_arg_expression(p,raw[si],err); if(!err.is_empty()){r_error=err;return String();} if(si)joined+=", "; joined+=v;}
        if(a.special_native_call_style=="receiver") return target+"."+a.special_native_function+"("+joined+");";
        if(a.special_native_call_style=="global_direct") return a.special_native_function+"("+joined+");";
        const bool expected=a.special_native_arg_count>0; return a.special_native_function+"("+target+(expected?", ":"")+joined+");";
    }
    if (a.type == "set_move_area") return "SetMoveArea(" + _q(a.route_guide_area_ref) + ");";
    if (a.type == "set_soldier_battle_move_speed_multiplier") { String err; const String target=_object_reference_expression(p,a.primary_object_ref_mode,a.primary_player_index,a.target_ref,err,"Soldier battle move target"); if(!err.is_empty()){r_error=err;return String();} return "SetSoldierBattleMoveSpeelMultiply(" + target + ", " + a.player_move_speed_expression.strip_edges() + ");"; }
    if (a.type == "route_guide_to_object" || a.type == "route_guide_to_area" || a.type == "route_guide_to_area_ex") {
        const int ri=_find_entity_index(p,a.route_guide_result_ref); if (ri<0 || p.entities[ri].type!="route_guide_handle") { r_error="Route-guide action requires route_guide_handle result: "+a.route_guide_result_ref; return String(); }
        String call;
        if (a.type=="route_guide_to_object") { const int ti=_find_entity_index(p,a.target_ref); if (ti<0 || !_entity_has_handle(p.entities[ti].type)) { r_error="Route-guide object action requires handle target: "+a.target_ref; return String(); } call="DispRouteGuideToObject("+_entity_handle_expr(p, ti)+", "+a.route_guide_distance_expression.strip_edges()+")"; }
        else if (a.type=="route_guide_to_area_ex") { call="DispRouteGuideToAreaEX("+_q(a.route_guide_area_ref)+", "+a.route_guide_distance_expression.strip_edges()+", "+a.route_guide_join_start_expression.strip_edges()+", "+a.route_guide_join_near_expression.strip_edges()+", "+a.route_guide_iteration_expression.strip_edges()+", "+a.route_guide_straight_expression.strip_edges()+")"; }
        else { call="DispRouteGuideToArea("+_q(a.route_guide_area_ref)+", "+a.route_guide_distance_expression.strip_edges()+")"; }
        return _entity_var(ri)+" = "+call+";";
    }
    if (a.type == "get_follower_object") { const int pi=_find_entity_index(p,a.target_ref); const int ri=_find_entity_index(p,a.entity_ref); if(pi<0 || !_entity_has_handle(p.entities[pi].type) || ri<0 || !_entity_has_handle(p.entities[ri].type)){r_error="GetFollowerObject requires known parent/result Object handles";return String();} return _entity_handle_expr(p,ri)+" = GetFollowerObject("+_entity_handle_expr(p,pi)+", "+itos(a.int_value)+");"; }
    if (a.type == "create_event_object") { const int ri=_find_entity_index(p,a.entity_ref); if(ri<0 || p.entities[ri].type!="special_native_object"){r_error="CreateEventObject requires derived Object result: "+a.entity_ref;return String();} return _entity_var(ri)+" = CreateEventObject("+_q(a.event_object_point_ref)+", "+_q(a.event_object_resource_path)+");"; }
    if (a.type == "set_ai_navmesh_ignore_shutter_edge") { const int ti=_find_entity_index(p,a.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type)){r_error="SetAiNavMesh_IgnoreShutterEdge requires Object target: "+a.target_ref;return String();} return "SetAiNavMesh_IgnoreShutterEdge("+_entity_handle_expr(p,ti)+", "+a.navigation_ai_enabled_expression.strip_edges()+");"; }
    if (a.type == "reset_timer") return "ResetTimer(" + itos(a.int_value) + ");";
    if (a.type == "set_mission_level") return "SetMissionLevel(" + itos(a.int_value) + ");";
    if (a.type == "set_mission_level_fix") return "SetMissionLevelFix();";
    if (a.type == "set_player_control_mask") return "SetPlayerControlMaskFlags(" + itos(a.int_value) + ", " + itos(a.int_value2) + ");";
    if (a.type == "wait_player_event") return "WaitPlayerEvent(" + itos(a.int_value) + ", " + itos(a.int_value2) + ", " + _f(a.number_value) + ");";
    if (a.type == "player_ignore_damage_event") return String("PlayerIgnoreDamageEventMode(") + (a.bool_value ? "true" : "false") + ");";
    if (a.type == "player_stealth_mode") return String("PlayerStealthMode(") + (a.bool_value ? "true" : "false") + ");";
    if (a.type == "play_se") return "PlaySe(" + _q(a.text_value) + ");";
    if (a.type == "radio_voice") return "RadioVoice(" + _q(a.text_value) + ", " + _f(a.number_value) + ");";
    if (a.type == "radio_begin") return "RadioBegin();";
    if (a.type == "radio_end") return "RadioEnd();";
    if (a.type == "talk_begin") return "TalkBegin();";
    if (a.type == "talk_end") return "TalkEnd();";
    if (a.type == "alert_enemy_incoming") return "Alert_EnemyIncoming();";
    if (a.type == "alert_strong_enemy_incoming") return "Alert_StrongEnemyIncoming();";
    if (a.type == "speak_radio") return "Speak_Radio(" + _q(a.speak_voice_key) + ", " + a.speak_delay_expression.strip_edges() + ");";
    if (a.type == "speak_single") { String speak_error; const String target = _speak_target_expression(p, a.speak_target_expression, speak_error); if (!speak_error.is_empty()) { r_error=speak_error; return String(); } return "Speak_Single(" + target + ", " + _q(a.speak_voice_key) + ", " + a.speak_mode_expression.strip_edges() + ", " + a.speak_delay_expression.strip_edges() + ");"; }
    if (a.type == "voice2") return "Voice2(" + _q(a.speak_voice_key) + ", " + a.speak_delay_expression.strip_edges() + ");";
    if (a.type == "talk_single_follower") { const int ti = _find_entity_index(p, a.target_ref); if (ti < 0 || !_entity_has_handle(p.entities[ti].type)) { r_error = "Talk_AddSingleFollower requires a handle-producing squad target: " + a.target_ref; return String(); } return "Talk_AddSingleFollower(" + _entity_handle_expr(p, ti) + ", " + itos(a.int_value) + ", " + _q(a.speak_voice_key) + ", " + _q(a.text_value2) + ", " + a.speak_delay_expression.strip_edges() + ");"; }
    if (a.type == "scene_effect_fade") return "SceneEffect_StartFade(" + _f(a.number_value) + ", " + _f(a.number_value2) + ");";
    if (a.type == "reset_scene") return "ResetScene();";
    if (a.type == "set_underground_sound_reverve") return "SetUndergroundSoundReverve();";
    if (a.type == "merman_fog_scene") { if (a.int_value==1) return "Merman_FogScene("+a.weather_arg1_expression.strip_edges()+");"; if (a.int_value==3) return "Merman_FogScene("+a.weather_arg1_expression.strip_edges()+", "+a.weather_arg2_expression.strip_edges()+", "+a.weather_arg3_expression.strip_edges()+");"; if (a.int_value==4) return "Merman_FogScene("+a.weather_arg1_expression.strip_edges()+", "+a.weather_arg2_expression.strip_edges()+", "+a.weather_arg3_expression.strip_edges()+", "+a.weather_arg4_expression.strip_edges()+");"; r_error="Merman_FogScene requires arity 1, 3, or 4."; return String(); }
    if (a.type == "merman_fog_revert") return "Merman_FogRevert("+a.weather_arg1_expression.strip_edges()+", "+a.weather_arg2_expression.strip_edges()+");";
    if (a.type == "set_alternate_history_sky") return "SetAlternateHistorySky("+a.weather_arg1_expression.strip_edges()+");";
    if (a.type == "set_alternate_history_sky2") return "SetAlternateHistorySky2("+a.weather_arg1_expression.strip_edges()+");";
    if (a.type == "scene_effect_weather") {
        const String fn = a.weather_function;
        const int need = EDF6MissionWeatherPolicy::arity(fn);
        if (!need) { r_error = "Unsupported native weather function: " + fn; return String(); }
        String out=fn+"("+a.weather_arg1_expression+", "+a.weather_arg2_expression+", "+a.weather_arg3_expression+", "+a.weather_arg4_expression;
        if (need == 6) out += ", "+a.weather_arg5_expression+", "+a.weather_arg6_expression;
        return out+");";
    }
    if (a.type == "set_weapon_force_enable") return "SetWeaponCondition(WEAPON_CONDITION_FORCE_ENABLE);";
    if (a.type == "set_full_light_weight_mode") return "SetFullLightWeightMode();";
    if (a.type == "event_se") return "EventSe(" + _q(a.text_value) + ", " + _q(a.text_value2) + ");";
    if (a.type == "explosion") return "Explosion(" + _q(a.text_value) + ", " + _f(a.number_value) + ", " + _f(a.number_value2) + ");";
    if (a.type == "quake") return "Quake(" + _q(a.text_value) + ", " + _f(a.number_value) + ", " + _f(a.number_value2) + ");";
    if (a.type == "talk_single_soldier") return "TalkBegin();\n        Talk_AddSingleSoldier(" + itos(a.int_value) + ", " + _q(a.text_value) + ", " + _q(a.text_value2) + ", " + _f(a.number_value) + ");\n        TalkEnd();";
    if (a.type == "talk_enemies") return "TalkBegin();\n        Talk_AddEnemies(" + itos(a.int_value) + ", " + _q(a.text_value) + ", " + _q(a.text_value2) + ", " + _f(a.number_value) + ", " + _f(a.number_value2) + ");\n        TalkEnd();";
    if (a.type == "airstrike_object") {
        String target;
        if (a.primary_object_ref_mode != "entity") target = _object_reference_expression(p, a.primary_object_ref_mode, a.primary_player_index, a.target_ref, r_error, "AirStrike target");
        else { target = a.airstrike_target_expression.strip_edges(); const int target_i = _find_entity_index(p, a.target_ref.strip_edges().is_empty() ? target : a.target_ref); if (target_i >= 0 && _entity_has_handle(p.entities[target_i].type)) target = _entity_handle_expr(p, target_i); }
        if (!r_error.is_empty()) return String();
        const String fn = a.airstrike_function == "AirStrike" ? String("AirStrike") : String("AirStrike2");
        return fn + "(" + target + ", " + a.airstrike_radius_expression.strip_edges() + ", " + _q(a.airstrike_resource_path) + ", " + a.airstrike_level_or_angle_expression.strip_edges() + ");";
    }
    if (a.type == "airstrike_point") return "PointAirStrike(" + _q(a.airstrike_point_ref) + ", " + a.airstrike_radius_expression.strip_edges() + ", " + _q(a.airstrike_resource_path) + ", " + a.airstrike_level_or_angle_expression.strip_edges() + ", " + a.airstrike_count_expression.strip_edges() + ", " + a.airstrike_interval_expression.strip_edges() + ");";
    if (a.type == "map_object_destroy4_group") return "MapObjectDestroy4_Group(" + _q(a.map_object_group_name) + ", " + a.map_object_destroy_flags + ");";
    if (a.type == "dropboat_set_crew" || a.type == "dropboat_set_auto_cruise" || a.type == "dropboat_drop") {
        const int boat_i = _find_entity_index(p, a.target_ref);
        if (boat_i < 0 || !_entity_has_handle(p.entities[boat_i].type)) { r_error = "DropBoat action requires a handle-producing carrier: " + a.target_ref; return String(); }
        const String boat = _entity_handle_expr(p, boat_i);
        const bool global_style = a.generator_call_style == "global";
        String call;
        if (a.type == "dropboat_set_crew") {
            const String args = a.generator_slot_expression.strip_edges() + ", " + a.generator_level_expression.strip_edges() + ", " + a.generator_count_expression.strip_edges() + ", " + a.generator_unit_interval_expression.strip_edges() + ", " + a.generator_wave_interval_expression.strip_edges() + ", " + a.vehicle_ai_enabled_expression.strip_edges();
            call = global_style ? "SetDropBoatCrew(" + boat + ", " + args + ")" : boat + ".DropBoat_SetCrew(" + args + ")";
            if (!a.entity_ref.strip_edges().is_empty()) { const int ri = _find_entity_index(p, a.entity_ref); if (ri < 0 || p.entities[ri].type != "dropboat_crew") { r_error = "DropBoat crew result must reference a dropboat_crew entity: " + a.entity_ref; return String(); } return _entity_var(ri) + " = " + call + ";"; }
            if (!a.object_group_ref.strip_edges().is_empty()) { const String op = a.object_group_mode == "replace" ? " = " : " += "; return _object_group_var(a.object_group_ref) + op + call + ";"; }
            return call + ";";
        }
        if (a.type == "dropboat_set_auto_cruise") { const String args = a.ai_route_lag_distance_expression.strip_edges() + ", " + a.ai_route_lag_min_speed_expression.strip_edges(); return global_style ? "SetDropBoatAutoCruise(" + boat + ", " + args + ");" : boat + ".DropBoat_SetAutoCruise(" + args + ");"; }
        return global_style ? "SetDropBoatDrop(" + boat + ");" : boat + ".DropBoat_Drop();";
    }
    if (a.type == "map_object_invincible_group") return "MapObjectInvincible_Group(" + _q(a.map_object_group_name) + ");";
    if (a.type == "resurrection_team_object") return "ResurrectionTeamObject(" + _team_const(a.team) + ");";
    if (a.type == "map_object_destroy" || a.type == "map_object_destroy2" || a.type == "map_object_destroy3" || a.type == "map_object_destroy4" || a.type == "map_object_invincible") {
        String shape;
        if (a.map_object_target_mode == "native_shape") shape=_q(a.target_ref);
        else { const int map_ref=_find_map_object_reference_index(p,a.target_ref); if(map_ref<0){ r_error="Map-object action references unknown map object reference: "+a.target_ref; return String(); } shape=_q(p.map_object_references[map_ref].name); }
        if (a.type == "map_object_destroy") return "MapObjectDestroy(" + shape + ");";
        if (a.type == "map_object_destroy2") return "MapObjectDestroy2(" + shape + ");";
        if (a.type == "map_object_destroy3") return "MapObjectDestroy3(" + shape + ");";
        if (a.type == "map_object_destroy4") return "MapObjectDestroy4(" + shape + ", " + a.map_object_destroy_flags.strip_edges() + ");";
        return "MapObjectInvincible(" + shape + ");";
    }
    if (a.type == "set_ai_follow" || a.type == "set_ai_direction_object") {
        String primary = _object_reference_expression(p, a.primary_object_ref_mode, a.primary_player_index, a.target_ref, r_error, "AI primary target"); if (!r_error.is_empty()) return String();
        String secondary = _object_reference_expression(p, a.secondary_object_ref_mode, a.secondary_player_index, a.entity_ref, r_error, "AI secondary target"); if (!r_error.is_empty()) return String();
        const bool recv = a.navigation_ai_call_style == "receiver";
        if (a.type == "set_ai_follow") return recv ? (primary + ".SetAiFollow(" + secondary + ");") : ("SetAiFollow(" + primary + ", " + secondary + ");");
        const String tail = secondary + ", " + _f(a.number_value) + ", " + String(a.bool_value ? "true" : "false");
        return recv ? (primary + ".SetAiObjectDirection_Object(" + tail + ");") : ("SetAiObjectDirection_Object(" + primary + ", " + tail + ");");
    }
    if (a.type == "player_cancel_subweapon") {
        if (a.primary_object_ref_mode != "player_object" || a.primary_player_index < 0) { r_error = "Player_CancelSubWeapon requires GetPlayerObject(index)."; return String(); }
        return "GetPlayerObject(" + itos(a.primary_player_index) + ").Player_CancelSubWeapon();";
    }
    String v = _object_target_expression(p, a.target_ref, r_error, "Action target");
    if (!r_error.is_empty()) return String();
    if (a.type == "set_auto_resurrection" || a.type == "set_auto_resurrection_squad" || a.type == "resurrection_squad") {
        if (a.type == "resurrection_squad") return v + ".ResurrectionSquad();";
        const String enabled = a.vehicle_ai_enabled_expression.strip_edges().is_empty() ? String(a.bool_value ? "true" : "false") : a.vehicle_ai_enabled_expression.strip_edges();
        if (a.type == "set_auto_resurrection_squad") return v + ".SetAutoResurrectionSquad(" + enabled + ");";
        if (a.vehicle_ai_call_style == "global") return "SetObjectAutoResurrection(" + v + ", " + enabled + ");";
        return v + ".SetAutoResurrection(" + enabled + ");";
    }
    if (a.type == "vehicle_set_ai_attack" || a.type == "vehicle_set_ai_tactics_mode") {
        const String enabled = a.vehicle_ai_enabled_expression.strip_edges().is_empty() ? String(a.bool_value ? "true" : "false") : a.vehicle_ai_enabled_expression.strip_edges();
        if (a.vehicle_ai_call_style == "global") {
            return String(a.type == "vehicle_set_ai_attack" ? "SetAiVehicleAttack(" : "SetAiVehicleTacticsMode(") + v + ", " + enabled + ");";
        }
        return v + String(a.type == "vehicle_set_ai_attack" ? ".Vehicle_SetAiAttack(" : ".Vehicle_SetAiTacticsMode(") + enabled + ");";
    }
    if (a.type == "set_ai_auto_follow" || a.type == "set_ai_navmesh_cost_modifier_enable" || a.type == "set_ai_navmesh_straight_mode") {
        const String enabled = a.navigation_ai_enabled_expression.strip_edges().is_empty() ? String(a.bool_value ? "true" : "false") : a.navigation_ai_enabled_expression.strip_edges();
        const String fn = a.type == "set_ai_auto_follow" ? String("SetAiAutoFollow") : (a.type == "set_ai_navmesh_cost_modifier_enable" ? String("SetAiNavMesh_CostModifierEnable") : String("SetAiNavMesh_StraightMode"));
        if (a.navigation_ai_call_style == "global") return fn + "(" + v + ", " + enabled + ");";
        return v + "." + fn + "(" + enabled + ");";
    }
    if (a.type == "set_ai_chase_leader") return v + ".SetAiChaseLeader(" + String(a.bool_value ? "true" : "false") + ");";
    if (a.type == "fix_ai_position") return a.navigation_ai_call_style == "global" ? ("FixObjectAiPosition(" + v + ", " + String(a.bool_value ? "true" : "false") + ");") : (v + ".FixAiPosition(" + String(a.bool_value ? "true" : "false") + ");");
    if (a.type == "set_accept_encount") return v + ".SetAcceptEncount(" + String(a.bool_value ? "true" : "false") + ");";
    if (a.type == "set_encount_report_radius") return v + ".SetEncountReportRadius(" + _f(a.number_value) + ");";
    if (a.type == "set_ai_route_delete_when_done") return v + ".SetAiRoute_DeleteWheneDone(" + _q(_route_name(p, a.route_ref)) + ");";
    if (a.type == "set_ai_route_navigate") return v + ".SetAiRouteNavigate(" + _q(_route_name(p, a.route_ref)) + ", " + a.ai_route_lag_distance_expression + ", " + a.ai_route_lag_min_speed_expression + ", " + a.ai_route_lead_distance_expression + ", " + a.ai_route_lead_max_speed_expression + ");";
    if (a.type == "set_ai_formation_radius") return "SetAiFormationRadius(" + v + ", " + _f(a.number_value) + ");";
    if (a.type == "clear_ai_direction") return "ClearAiObjectDirection(" + v + ", " + String(a.bool_value ? "true" : "false") + ");";
    if (a.type == "set_ai_encount_route_cancel") return "SetAiEncountRouteCancel(" + v + ", " + String(a.bool_value ? "true" : "false") + ");";
    if (a.type == "set_human_control_mask") return "SetHumanControlMaskFlags(" + v + ", " + itos(a.int_value) + ");";
    if (a.type == "enable_human_explosion_down") return "EnableHumanExplosionDown(" + v + ", " + String(a.bool_value ? "true" : "false") + ");";
    if (a.type == "set_object_position") return "SetObjectPosition(" + v + ", " + _q(a.text_value) + ");";
    if (a.type == "set_ai_direction_point") return "SetAiObjectDirection_Point(" + v + ", " + _q(a.text_value) + ", " + _f(a.number_value) + ", " + String(a.bool_value ? "true" : "false") + ");";
    if (a.type == "look_camera_to_object") return "LookCameraToObject(" + v + ", " + _f(a.vector_value.x) + ", " + _f(a.vector_value.y) + ", " + _f(a.vector_value.z) + ", " + _f(a.number_value) + ", " + _f(a.number_value2) + ");";
    if (a.type == "look_camera_to_area") return "LookCameraToArea(" + _q(a.camera_area_ref) + ", " + a.camera_duration_expression + ");";
    if (a.type == "look_camera_to_area_infinit") return "LookCameraToArea_Infinit(" + _q(a.camera_area_ref) + ");";
    if (a.type == "look_camera_to_object_infinit") return "LookCameraToJbect_Infnit(" + a.camera_object_expression + ", " + a.camera_arg2_expression + ", " + a.camera_arg3_expression + ", " + a.camera_arg4_expression + ", " + a.camera_arg5_expression + ");";
    if (a.type == "end_look_camera") return "EndLookCamera();";
    if (a.type == "set_player_camera_type") return "SetPlayerCameraType(" + a.camera_type_expression + ");";
    if (a.type == "talk_single") return "TalkBegin();\n        Talk_AddSingle(" + v + ", " + _q(a.text_value) + ", " + _q(a.text_value2) + ", " + _f(a.number_value) + ");\n        TalkEnd();";
    if (a.type == "talk_followers") return "TalkBegin();\n        Talk_AddFollowers(" + v + ", " + itos(a.int_value) + ", " + _q(a.text_value) + ", " + _q(a.text_value2) + ", " + _f(a.number_value) + ", " + _f(a.number_value2) + ");\n        TalkEnd();";
    if (a.type == "appeal_animation") return "AppealAnimation(" + v + ", " + _q(a.text_value) + ");";
    if (a.type == "appeal_animation_loop") return "AppealAnimation_Loop(" + v + ", " + _q(a.text_value) + ");";
    if (a.type == "appeal_animation_end") return "AppealAnimationEnd(" + v + ");";
    if (a.type == "set_character_random_talk") return "SetCharacterRandomTalk(" + v + ", " + String(a.bool_value ? "true" : "false") + ");";
    if (a.type == "set_ai_route") return "SetAiRoute(" + v + ", " + _q(_route_name(p, a.route_ref)) + ");";
    if (a.type == "set_ai_move_speed") return "SetAiMoveSpeed(" + v + ", " + _f(a.number_value) + ");";
    if (a.type == "set_ai_path") return "SetAiPath(" + v + ", " + _q(a.text_value) + ");";
    if (a.type == "set_object_invincible") return a.object_state_call_style == "receiver" ? (v + ".SetInvincible(" + String(a.bool_value ? "true" : "false") + ");") : ("SetObjectInvincible(" + v + ", " + String(a.bool_value ? "true" : "false") + ");");
    if (a.type == "follower_objects_set_durability") return v + ".GetFollowerObjects().SetDurability(" + a.special_native_arg1_expression.strip_edges() + ");";
    if (a.type == "set_object_durability") return a.object_state_call_style == "receiver" ? (v + ".SetDurability(" + _f(a.number_value) + ");") : ("SetObjectDurability(" + v + ", " + _f(a.number_value) + ");");
    if (a.type == "set_object_durability_min") return a.object_state_call_style == "receiver" ? (v + ".SetDurabilityMin(" + _f(a.number_value) + ");") : ("SetObjectDurabilityMin(" + v + ", " + _f(a.number_value) + ");");
    if (a.type == "set_ignore_damage_event") return "SetIgnoreDamageEventMode(" + v + ", " + String(a.bool_value ? "true" : "false") + ");";
    if (a.type == "set_encount") return "SetEncount(" + v + ");";
    if (a.type == "set_team") return "SetTeamID(" + v + ", " + _team_const(a.team) + ");";
    if (a.type == "object_action") return a.object_action_call_style == "global" ? ("ObjectAction(" + v + ", " + itos(int(a.number_value)) + ");") : (v + ".Action(" + itos(int(a.number_value)) + ");");
    if (a.type == "delete_object") return a.object_state_call_style == "receiver" ? (v + ".Delete();") : ("DeleteObject(" + v + ");");
    if (a.type == "object_suicide") return a.object_state_call_style == "receiver" ? (v + ".Suicide();") : ("ObjectSuicide(" + v + ");");
    r_error = "Unsupported common action type: " + a.type;
    return String();
}


static bool _is_structural_statement(const String &p_type) {
    return p_type == "conditional_if" || p_type == "conditional_else" || p_type == "conditional_switch" || p_type == "switch_case" || p_type == "loop_while" || p_type == "loop_for";
}

static Vector<int> _statement_children(const Vector<EDF6MissionCompiler::ActionIR> &p_actions, const String &p_parent_statement_id) {
    Vector<int> out;
    for (int i = 0; i < p_actions.size(); i++) {
        if (p_actions[i].parent_statement_id == p_parent_statement_id) out.push_back(i);
    }
    return out;
}

static String _indent_string(int p_depth) {
    String out;
    for (int i = 0; i < p_depth; i++) out += "    ";
    return out;
}

// Beta 0.9 P1-N: a window opened for direct subtitles stays on screen until the
// script closes it. Every direct line already waits for its own time, so after the
// last direct line of a window in one block the window is closed.
static String _story_window_close_lines(const EDF6MissionCompiler::ProjectIR &p, const Vector<EDF6MissionCompiler::ActionIR> &p_actions, const Vector<int> &p_children, int p_index, const String &p_indent) {
    const EDF6MissionCompiler::ActionIR &a = p_actions[p_children[p_index]];
    const String handle = a.story_window_handle_ref;
    for (int k = p_index + 1; k < p_children.size(); k++) {
        const EDF6MissionCompiler::ActionIR &b = p_actions[p_children[k]];
        if (b.type == "story_message_add_text" && b.story_window_handle_ref == handle) return String();
        if (b.type == "story_message_create" && b.story_window_result_ref == handle) break;
    }
    const int wi = _find_entity_index(p, handle);
    return p_indent + _entity_var(wi) + ".Close();\n";
}

static void _emit_statement_tree(const EDF6MissionCompiler::ProjectIR &p, const Vector<EDF6MissionCompiler::ActionIR> &p_actions, const String &p_parent_statement_id, int p_depth, String &r_out, String &r_error) {
    const Vector<int> children = _statement_children(p_actions, p_parent_statement_id);
    const String indent = _indent_string(p_depth);
    for (int ci = 0; ci < children.size(); ci++) {
        const EDF6MissionCompiler::ActionIR &a = p_actions[children[ci]];
        if (a.type == "conditional_else" || a.type == "switch_case") continue; // emitted by their owning structural statement
        if (a.type == "event_control") continue; // scheduler-phase edge, emitted by the owning *_game_event wrapper
        if (a.type == "persistent_variable" || a.type == "persistent_array") continue; // hoisted to mission scope
        if (a.type == "conditional_if") {
            const String condition = _condition_expression(p, a, r_error);
            if (!r_error.is_empty()) return;
            r_out += indent + "if(" + condition + "){\n";
            _emit_statement_tree(p, p_actions, a.statement_id, p_depth + 1, r_out, r_error);
            if (!r_error.is_empty()) return;
            r_out += indent + "}";
            int else_index = -1;
            for (int j = 0; j < p_actions.size(); j++) {
                if (p_actions[j].parent_statement_id == a.statement_id && p_actions[j].type == "conditional_else") {
                    if (else_index >= 0) { r_error = "Conditional if has more than one else arm: " + a.statement_id; return; }
                    else_index = j;
                }
            }
            if (else_index >= 0) {
                r_out += " else {\n";
                _emit_statement_tree(p, p_actions, p_actions[else_index].statement_id, p_depth + 1, r_out, r_error);
                if (!r_error.is_empty()) return;
                r_out += indent + "}";
            }
            r_out += "\n";
            continue;
        }
        if (a.type == "loop_while") {
            const String condition = _condition_expression(p, a, r_error);
            if (!r_error.is_empty()) return;
            r_out += indent + "while(" + condition + "){\n";
            _emit_statement_tree(p, p_actions, a.statement_id, p_depth + 1, r_out, r_error);
            if (!r_error.is_empty()) return;
            r_out += indent + "    yield();\n";
            r_out += indent + "}\n";
            continue;
        }
        if (a.type == "loop_for") {
            const String condition = _condition_expression(p, a, r_error);
            if (!r_error.is_empty()) return;
            r_out += indent + "for(" + a.for_init_expression.strip_edges() + "; " + condition + "; " + a.for_step_expression.strip_edges() + "){\n";
            _emit_statement_tree(p, p_actions, a.statement_id, p_depth + 1, r_out, r_error);
            if (!r_error.is_empty()) return;
            r_out += indent + "}\n";
            continue;
        }
        if (a.type == "conditional_switch") {
            const String switch_expr = a.switch_expression.strip_edges();
            if (!_valid_scalar_expression(switch_expr)) { r_error = "Switch expression is not a safe scalar/native expression: " + switch_expr; return; }
            r_out += indent + "switch(" + switch_expr + "){\n";
            const Vector<int> cases = _statement_children(p_actions, a.statement_id);
            bool emitted_case = false;
            for (int cj = 0; cj < cases.size(); cj++) {
                const EDF6MissionCompiler::ActionIR &c = p_actions[cases[cj]];
                if (c.type != "switch_case") continue;
                emitted_case = true;
                const String expr = c.case_expression.strip_edges();
                if (expr == "default") r_out += indent + "    default:\n";
                else r_out += indent + "    case " + expr + ":\n";
                _emit_statement_tree(p, p_actions, c.statement_id, p_depth + 2, r_out, r_error);
                if (!r_error.is_empty()) return;
                if (!c.case_fallthrough) r_out += indent + "        break;\n";
            }
            if (!emitted_case) { r_error = "Conditional switch has no case/default arms: " + a.statement_id; return; }
            r_out += indent + "}\n";
            continue;
        }
        String lines = _action_lines(p, a, r_error);
        if (!r_error.is_empty()) return;
        PackedStringArray ls = lines.split("\n");
        for (int j = 0; j < ls.size(); j++) r_out += indent + ls[j] + "\n";
        if (a.type == "story_message_add_text" && a.story_window_direct) {
            r_out += _story_window_close_lines(p, p_actions, children, ci, indent);
        }
    }
}

static void _append_registration(String &r_out, const EDF6MissionCompiler::ProjectIR &p, const EDF6MissionCompiler::EventRegistrationIR &registration, const Vector<int> &p_slot_index, const String &p_indent, String &r_error) {
    const int p_target_index = _find_event_index(p, registration.target_event_id);
    if (p_target_index < 0) { r_error = "Registration points to unknown event: " + registration.target_event_id; return; }
    const auto &target = p.events[p_target_index];
    const int slot = p_slot_index[p_target_index];
    bool enemies_dead = false;
    for (int f = 0; f < registration.factors.size(); f++) enemies_dead = enemies_dead || registration.factors[f].also_when_enemies_dead;
    // "Enter the area OR all enemies dead": one registration when nothing else is required (game: M007 Wait OR AllEnemyDestroy).
    const bool any_of = registration.check_mode == "or" || (enemies_dead && registration.factors.size() == 1);
    const bool in_one = enemies_dead && any_of;
    r_out += p_indent + "{\n";
    r_out += p_indent + "    // EDF6_MISSION_REGISTRATION: " + registration.id + " -> " + registration.target_event_id + "\n";
    r_out += p_indent + "    internal_EventFactorRegister@ e = internal_CreateEvent(" + _q(_event_slot(slot) + "_game_event") + ", " + _q(target.display_name) + ", " + _f(registration.delay_seconds) + ", " + (target.event_type == "async" ? "EVENT_TYPE_ASYNC" : "EVENT_TYPE_SYNC") + ", " + (any_of ? "EVENT_CHECK_OR" : "EVENT_CHECK_AND") + ", " + itos(registration.factors.size() + (in_one ? 1 : 0)) + ");\n";
    for (int f = 0; f < registration.factors.size(); f++) {
        String line = _factor_line(p, registration.factors[f], r_error); if (!r_error.is_empty()) return;
        r_out += p_indent + "    " + line + "\n";
    }
    if (in_one) r_out += p_indent + "    e.Factor_AllEnemyDestroy(0.0f);\n";
    r_out += p_indent + "}\n";
    if (!enemies_dead || in_one) return;
    // Other conditions stay required, so the second way in is a second registration of the same event (game: RM009, event 9).
    if (target.invocation_mode != "once") { r_error = "Registration " + registration.id + ": \"Also When Enemies Dead\" together with other AND conditions needs an event that runs once. Turn the option off or set the event's Invocation Mode to once."; return; }
    EDF6MissionCompiler::EventRegistrationIR other_way = registration;
    other_way.id = registration.id + " (all enemies dead)";
    other_way.factors.clear();
    for (int f = 0; f < registration.factors.size(); f++) if (!registration.factors[f].also_when_enemies_dead) other_way.factors.push_back(registration.factors[f]);
    EDF6MissionCompiler::FactorIR dead;
    dead.type = "all_enemy_destroyed";
    other_way.factors.push_back(dead);
    _append_registration(r_out, p, other_way, p_slot_index, p_indent, r_error);
}

static bool _validate_factor_ir(const EDF6MissionCompiler::ProjectIR &p, const EDF6MissionCompiler::FactorIR &x, const String &context, String &r_error) {
    static const char *factor_types[] = { "wait", "wait_nc", "timer", "all_enemy_destroyed", "team_object_count", "team_big_object_count", "area_team_object_count", "team_encount", "team_not_encount", "flag_on", "flag_off", "object_durability", "object_destroyed", "object_alive", "object_encount", "ride_vehicle", "ai_move_end", "ai_move_end_or_die", "ai_follow", "player_area_in", "player_area_in_meeting", "player_object_distance", "object_distance", "object_area_in", "point_distance", "object_parts_count", "jormungand_face_wait_phase3", "vehicle_weapon_ammo_empty", "object_resurrection", "generator_enemy_count", "wait_generator_end", "group_object_count", "group_object_encount", "group_object_distance", "group_object_durability", "difficulty_over_equ", "difficulty_less_equ", "is_retry", "is_not_retry", "is_online_mode" };
    bool factor_ok = false; for (const char *t : factor_types) if (x.type == t) factor_ok = true;
    if (!factor_ok) { r_error = "Unsupported common factor type in " + context + ": " + x.type; return false; }
    if (!Math::is_finite(x.seconds) || !Math::is_finite(x.number_value)) { r_error = "Factor has non-finite numeric value in " + context; return false; }
    if ((x.type == "wait" || x.type == "wait_nc" || x.type == "timer" || x.type == "all_enemy_destroyed") && x.seconds < 0.0f) { r_error = "Timed factor cannot use a negative duration in " + context; return false; }
    if (x.type == "timer" && x.timer_id < 0) { r_error = "Timer factor id cannot be negative in " + context; return false; }
    if (x.type == "object_durability" && x.number_value < 0.0f) { r_error = "Object durability factor threshold cannot be negative in " + context; return false; }
    if ((x.type == "team_object_count" || x.type == "team_big_object_count" || x.type == "area_team_object_count") && x.count < 0) { r_error = "Object-count factor cannot use a negative count in " + context; return false; }
    if (x.type == "generator_enemy_count" && !_valid_scalar_expression(x.generator_count_expression)) { r_error = "GeneratorEnemyCount requires a scalar expression in " + context; return false; }
    if ((x.type == "group_object_count" || x.type == "group_object_encount" || x.type == "group_object_distance" || x.type == "group_object_durability") && x.group_ref.strip_edges().is_empty()) { r_error = "ObjectGroup factor requires a group_ref in " + context; return false; }
    if (x.type == "group_object_count" && !_valid_scalar_expression(x.group_count_expression)) { r_error = "GroupObjectCount requires a scalar threshold expression in " + context; return false; }
    if ((x.type == "group_object_distance" || x.type == "group_object_durability") && !_valid_scalar_expression(x.group_value_expression)) { r_error = "ObjectGroup distance/durability requires a scalar expression in " + context; return false; }
    if ((x.type == "group_object_distance" || x.type == "group_object_durability" || x.type == "player_object_distance" || x.type == "object_distance" || x.type == "point_distance") && x.number_value < 0.0f) { r_error = "Distance/durability factor threshold cannot be negative in " + context; return false; }
    if ((x.type == "difficulty_over_equ" || x.type == "difficulty_less_equ") && (x.difficulty < 0 || x.difficulty > 4)) { r_error = "Difficulty factor must be Easy..Inferno (0..4) in " + context; return false; }
    if (x.type == "wait_generator_end" && !_valid_scalar_expression(x.generator_slot_expression)) { r_error = "WaitGeneratorEnd requires a scalar slot expression in " + context; return false; }
    if ((x.type == "team_object_count" || x.type == "team_big_object_count" || x.type == "area_team_object_count" || x.type == "team_encount" || x.type == "team_not_encount") && (x.team < 0 || x.team > 2)) { r_error = "Factor team must be Neutral/Enemy/Friend (0..2) in " + context; return false; }
    if ((x.type == "area_team_object_count" || x.type == "player_area_in" || x.type == "player_area_in_meeting" || x.type == "object_area_in") && _find_area_index(p, x.area_ref) < 0) { r_error = "Factor references unknown area in " + context + ": " + x.area_ref; return false; }
    if ((x.type == "object_durability" || x.type == "object_destroyed" || x.type == "object_alive" || x.type == "object_encount" || x.type == "ride_vehicle" || x.type == "ai_move_end" || x.type == "ai_move_end_or_die" || x.type == "ai_follow" || x.type == "wait_generator_end" || x.type == "player_object_distance" || x.type == "object_distance" || x.type == "object_area_in" || x.type == "point_distance" || x.type == "object_parts_count" || x.type == "jormungand_face_wait_phase3" || x.type == "vehicle_weapon_ammo_empty")) {
        const int en = _find_entity_index(p, x.target_ref); if (en < 0 || !_entity_has_handle(p.entities[en].type)) { r_error = "Object/AI factor requires a handle-producing entity in " + context + ": " + x.target_ref; return false; }
    }
    if (x.type == "point_distance" && x.area_ref.strip_edges().is_empty()) { r_error = "Point-distance factor requires a point_ref in " + context; return false; }
    if (x.type == "object_parts_count" && (!_valid_scalar_expression(x.parts_filter_expression) || !_valid_scalar_expression(x.parts_count_expression))) { r_error = "ObjectPartsCount requires valid parts_filter_expression and parts_count_expression in " + context; return false; }
    if (x.type == "object_resurrection") { String resurrection_error; _resurrection_target_expression(p, x.secondary_target_ref, resurrection_error); if (!resurrection_error.is_empty()) { r_error = resurrection_error + " in " + context; return false; } }
    if (x.type == "object_distance") { const int en2 = _find_entity_index(p, x.secondary_target_ref); if (en2 < 0 || !_entity_has_handle(p.entities[en2].type)) { r_error = "Object-distance factor requires a handle-producing secondary entity in " + context + ": " + x.secondary_target_ref; return false; } }
    if ((x.type == "flag_on" || x.type == "flag_off") && x.flag_name.strip_edges().is_empty()) { r_error = "Flag factor has empty flag name in " + context; return false; }
    return true;
}

static void _add_unique(Vector<String> &r, const String &s) { if (r.find(s) < 0) r.push_back(s); }

} // namespace

bool EDF6MissionCompiler::read_scene(EDF6MissionProject3D *p_project, ProjectIR &r_project, String &r_error) {
    if (!p_project) { r_error = "No EDF6MissionProject3D selected."; return false; }
    r_project = ProjectIR();
    r_project.mission_id = p_project->get_mission_id(); r_project.display_title = p_project->get_display_title(); r_project.display_description = p_project->get_display_description();
    r_project.title_ja = p_project->get_title_ja(); r_project.description_ja = p_project->get_description_ja(); r_project.title_kr = p_project->get_title_kr(); r_project.description_kr = p_project->get_description_kr(); r_project.title_cn = p_project->get_title_cn(); r_project.description_cn = p_project->get_description_cn(); r_project.title_sc = p_project->get_title_sc(); r_project.description_sc = p_project->get_description_sc();
    r_project.pack_title = p_project->get_pack_title(); r_project.pack_title_ja = p_project->get_pack_title_ja(); r_project.pack_title_kr = p_project->get_pack_title_kr(); r_project.pack_title_cn = p_project->get_pack_title_cn(); r_project.thumbnail_source_path = p_project->get_thumbnail_source_path();
    r_project.target_pack = p_project->get_target_pack(); r_project.target_slot = p_project->get_target_slot();
    r_project.map_family = p_project->get_map_family(); r_project.weather = p_project->get_weather(); r_project.start_event_id = p_project->get_start_event_id();
    EDF6MissionPlayerStart3D *player = nullptr; int eo = 0, vo = 0;
    _collect_nodes(p_project, r_project, player, eo, vo);
    if (!player) { r_error = "Mission project has no EDF6MissionPlayerStart3D."; return false; }
    // R36R39 migration bridge: older projects stored only source.next_event_ids
    // and target-owned factors.  Preserve them byte-for-semantics by synthesizing
    // one legacy registration per missing visual edge.  Explicit Registration
    // child nodes take precedence and own their factor sets independently.
    for (int ei = 0; ei < r_project.events.size(); ei++) {
        EventIR &source = r_project.events.write[ei];
        for (int ni = 0; ni < source.next_event_ids.size(); ni++) {
            const String target_id = source.next_event_ids[ni];
            bool explicit_for_target = false;
            for (int ri = 0; ri < source.registrations.size(); ri++) {
                if (source.registrations[ri].target_event_id == target_id) { explicit_for_target = true; break; }
            }
            if (explicit_for_target) continue;
            const int target_index = _find_event_index(r_project, target_id);
            if (target_index < 0) continue; // validator reports the stale target.
            EventRegistrationIR legacy;
            legacy.id = "legacy_" + source.id + "__" + target_id;
            legacy.target_event_id = target_id;
            legacy.check_mode = r_project.events[target_index].check_mode;
            legacy.delay_seconds = 0.0f;
            legacy.factors = r_project.events[target_index].factors;
            legacy.explicit_registration = false;
            source.registrations.push_back(legacy);
        }
    }
    r_project.player_spawn_name = player->get_rmpa_name(); r_project.player_create_function = player->get_create_function(); r_project.player_rmpa_group_name = player->get_rmpa_group_name(); r_project.player_rmpa_use_exact_p2_offset = player->is_rmpa_use_exact_p2_offset(); r_project.player_rmpa_p2_offset = player->get_rmpa_p2_offset(); r_project.player_position = player->get_global_position(); r_project.player_forward = _forward(player);
    return validate(r_project, r_error);
}

bool EDF6MissionCompiler::read_thumbnail_dds(const String &p_path, Vector<uint8_t> &r_data, int &r_width, int &r_height, String &r_error) {
    return _read_file_bytes(p_path, r_data, r_error) && _validate_thumbnail_dds(r_data, r_width, r_height, r_error);
}

bool EDF6MissionCompiler::validate(const ProjectIR &p, String &r_error) {
    if (!_is_safe_path_component(p.mission_id) || p.mission_id.length() > 128) { r_error = "Mission id must be a canonical Windows-safe component no longer than 128 characters."; return false; }
    if (!_is_safe_path_component(p.map_family) || p.map_family.length() > 128 || p.map_family.contains("..")) { r_error = "Map family must be a canonical Windows-safe EDF resource stem no longer than 128 characters."; return false; }
    if (p.weather.strip_edges().is_empty()) { r_error = "Mission weather/profile is empty."; return false; }
    if (!_is_safe_path_component(p.target_pack) || !_is_safe_path_component(p.target_slot)) { r_error = "Mission target pack/slot must be safe single Windows path components (no separators, traversal, reserved names or trailing dot/space)."; return false; }
    if (p.player_spawn_name.strip_edges().is_empty()) { r_error = "Player start RMPA name is empty."; return false; }
    if (p.player_rmpa_group_name.strip_edges().is_empty()) { r_error = "Player start RMPA spawn group is empty."; return false; }
    if (p.player_rmpa_use_exact_p2_offset && !_is_finite_vec3(p.player_rmpa_p2_offset)) { r_error = "Player start exact RMPA p2 offset is non-finite."; return false; }
    if (p.player_create_function != "CreatePlayer" && p.player_create_function != "CreatePlayer_NoWeapon") { r_error = "Unsupported player create function: " + p.player_create_function; return false; }
    if (!_is_finite_vec3(p.player_position) || !_is_finite_vec3(p.player_forward) || p.player_forward.length_squared() < 0.000001f) { r_error = "Player start contains invalid position/forward coordinates."; return false; }
    Vector<String> ids;
    Vector<String> route_names;
    Vector<String> area_names;
    Vector<String> spawn_names;
    spawn_names.push_back(p.player_spawn_name);
    for (int i = 0; i < p.routes.size(); i++) {
        if (p.routes[i].id.is_empty() || ids.find("R:" + p.routes[i].id) >= 0) { r_error = "Duplicate/empty route id: " + p.routes[i].id; return false; }
        ids.push_back("R:" + p.routes[i].id); if (p.routes[i].name.is_empty() || p.routes[i].points.size() < 2) { r_error = "Route must have a name and at least 2 points: " + p.routes[i].id; return false; }
        if (route_names.find(p.routes[i].name) >= 0) { r_error = "Duplicate lowered RMPA route name: " + p.routes[i].name; return false; }
        route_names.push_back(p.routes[i].name);
        const String topology_mode = p.routes[i].topology_mode;
        if (topology_mode != "source" && topology_mode != "linear" && topology_mode != "explicit") { r_error = "Route has unsupported topology mode: " + p.routes[i].id; return false; }
        Vector<String> point_ids;
        for (int j = 0; j < p.routes[i].points.size(); j++) {
            const auto &pt = p.routes[i].points[j];
            if (pt.name.strip_edges().is_empty()) { r_error = "Route contains an empty waypoint name: " + p.routes[i].id; return false; }
            if (!_is_finite_vec3(pt.position) || !Math::is_finite(pt.width) || pt.width < -1.0f) { r_error = "Route contains invalid point/width: " + p.routes[i].id; return false; }
            if (topology_mode == "explicit") {
                const String point_id = pt.id.strip_edges();
                if (point_id.is_empty() || point_ids.find(point_id) >= 0) { r_error = "Explicit route contains duplicate/empty point_id: " + p.routes[i].id; return false; }
                point_ids.push_back(point_id);
            }
        }
        if (topology_mode == "explicit") {
            for (int j = 0; j < p.routes[i].points.size(); j++) {
                Vector<String> seen_next;
                for (int k = 0; k < p.routes[i].points[j].next_point_ids.size(); k++) {
                    const String target = p.routes[i].points[j].next_point_ids[k].strip_edges();
                    int target_route = -1, target_point = -1; String target_reason;
                    if (!_resolve_explicit_route_target(p, i, target, target_route, target_point, target_reason)) { r_error = "Explicit route point references invalid next point '" + target + "': " + p.routes[i].id + " (" + target_reason + ")"; return false; }
                    const String canonical_target = itos(target_route) + ":" + itos(target_point);
                    if (seen_next.find(canonical_target) >= 0) { r_error = "Explicit route point contains duplicate next reference '" + target + "': " + p.routes[i].id; return false; }
                    seen_next.push_back(canonical_target);
                }
            }
        }
    }
    for (int i = 0; i < p.routes.size(); i++) { // the script calls this name, the game must find one point with it
        const String called = _first_point_name(p.routes[i]);
        for (int ri = 0; ri < p.routes.size(); ri++) for (int j = 0; j < p.routes[ri].points.size(); j++) {
            if ((ri == i && j == 0) || (j == 0 ? _first_point_name(p.routes[ri]) : p.routes[ri].points[j].name) != called) continue;
            r_error = "Two route points have the name '" + called + "': point 1 of " + p.routes[i].id + " and point " + itos(j + 1) + " of " + p.routes[ri].id + ". Enemies find their route by this name. Rename one of them."; return false;
        }
    }
    for (int i = 0; i < p.areas.size(); i++) {
        const auto &a = p.areas[i]; if (a.id.is_empty() || ids.find("A:" + a.id) >= 0) { r_error = "Duplicate/empty area id: " + a.id; return false; } ids.push_back("A:" + a.id);
        if (a.name.is_empty() || a.group_name.strip_edges().is_empty() || (a.shape_type != "Rectangle" && a.shape_type != "Cylinder" && a.shape_type != "Sphere")) { r_error = "Area has unsupported shape type/name/group: " + a.id; return false; }
        if (a.metadata_count != 0 && a.metadata_count != 1) { r_error = "Area metadata_count must be 0 or 1: " + a.id; return false; }
        if (area_names.find(a.name) >= 0) { r_error = "Duplicate lowered RMPA area name: " + a.name; return false; }
        area_names.push_back(a.name);
        if (!_is_finite_vec3(a.position) || !_is_finite_vec3(a.box_size) || !Math::is_finite(a.rectangle_angle) || !Math::is_finite(a.diameter) || !Math::is_finite(a.height)) { r_error = "Area has non-finite geometry: " + a.id; return false; }
    }
    Vector<String> raw_spawn_ids;
    for (int i = 0; i < p.rmpa_spawn_points.size(); i++) {
        const auto &s = p.rmpa_spawn_points[i];
        if (s.id.strip_edges().is_empty() || raw_spawn_ids.find(s.id) >= 0) { r_error = "Duplicate/empty RMPA-only spawn id: " + s.id; return false; }
        raw_spawn_ids.push_back(s.id);
        if (s.name.strip_edges().is_empty() || s.group_name.strip_edges().is_empty()) { r_error = "RMPA-only spawn requires non-empty name/group: " + s.id; return false; }
        if (!_is_finite_vec3(s.position) || !_is_finite_vec3(s.forward) || s.forward.length_squared() < 0.000001f || (s.use_exact_p2_offset && !_is_finite_vec3(s.p2_offset))) { r_error = "RMPA-only spawn has invalid spatial/p2 data: " + s.id; return false; }
    }
    static const char *entity_types[] = { "enemy_group", "enemy_group_ug", "enemy_group_spawn", "enemy_group_ug_spawn", "enemy_group_area", "enemy_group_area_spawn", "flying_enemy_group_area", "flying_enemy_group_area_route", "flying_enemy_group_on_route", "flying_enemy_squad_area", "enemy", "enemy_spawn", "enemy2", "parts_object", "enemy_squad", "friend", "friend_squad", "friend_group", "mob_path", "neutral", "vehicle", "vehicle_scaled", "transporter", "friend_transporter", "dropboat_crew", "route_guide_handle", "ui_handle", "story_message_window", "special_native_object", "story_npc", "story_followers", "story_handle" };
    Vector<String> map_ref_names;
    Vector<String> map_instance_ids;
    for (int i = 0; i < p.map_object_references.size(); i++) {
        const auto &m = p.map_object_references[i];
        if (m.id.strip_edges().is_empty() || ids.find("M:" + m.id) >= 0) { r_error = "Duplicate/empty map object reference id: " + m.id; return false; }
        ids.push_back("M:" + m.id);
        if (m.map_family != p.map_family) { r_error = "Map object reference belongs to a different map family: " + m.id; return false; }
        if (m.map_instance_id.strip_edges().is_empty() || m.map_asset_id.strip_edges().is_empty()) { r_error = "Map object reference has incomplete map binding: " + m.id; return false; }
        if (m.map_role != "authored_static" && m.map_role != "native_prop") { r_error = "Map object reference is not a scriptable map prop role: " + m.id + " (" + m.map_role + ")"; return false; }
        if (map_instance_ids.find(m.map_instance_id) >= 0) { r_error = "Two mission map references point at the same map instance: " + m.map_instance_id; return false; }
        map_instance_ids.push_back(m.map_instance_id);
        if (m.name.strip_edges().is_empty() || m.group_name.strip_edges().is_empty() || map_ref_names.find(m.name) >= 0 || area_names.find(m.name) >= 0) { r_error = "Map object reference has empty/duplicate lowered RMPA shape name/group: " + m.id; return false; }
        if (m.metadata_count != 0 && m.metadata_count != 1) { r_error = "Map object reference metadata_count must be 0 or 1: " + m.id; return false; }
        map_ref_names.push_back(m.name);
        if (m.shape_type != "Rectangle" && m.shape_type != "Cylinder" && m.shape_type != "Sphere") { r_error = "Map object reference has unsupported shape type: " + m.id; return false; }
        if (!_is_finite_vec3(m.position) || !_is_finite_vec3(m.box_size) || !_is_finite_vec3(m.bound_source_position) || !_is_finite_vec3(m.bound_source_rotation_deg) || !_is_finite_vec3(m.bound_source_scale) || !Math::is_finite(m.rectangle_angle) || !Math::is_finite(m.diameter) || !Math::is_finite(m.height)) { r_error = "Map object reference contains non-finite binding/shape data: " + m.id; return false; }
        if (m.shape_type == "Rectangle" && (m.box_size.x <= 0.0f || m.box_size.y <= 0.0f || m.box_size.z <= 0.0f)) { r_error = "Map object Rectangle reference must have positive box dimensions: " + m.id; return false; }
        if ((m.shape_type == "Cylinder" || m.shape_type == "Sphere") && (m.diameter <= 0.0f || m.height <= 0.0f)) { r_error = "Map object Cylinder/Sphere reference must have positive dimensions: " + m.id; return false; }
        if (m.workspace_manifest_sha256.length() != 64) { r_error = "Map object reference is missing its workspace manifest SHA-256 snapshot: " + m.id; return false; }
    }
    for (int i = 0; i < p.entities.size(); i++) {
        const auto &e = p.entities[i]; if (e.id.is_empty() || ids.find("E:" + e.id) >= 0) { r_error = "Duplicate/empty entity id: " + e.id; return false; } ids.push_back("E:" + e.id);
        bool type_ok = false; for (const char *t : entity_types) if (e.type == t) type_ok = true; if (!type_ok) { r_error = "Unsupported practical entity type: " + e.type; return false; }
        const bool special_spawn = _special_spawn_type(e.type);
        const bool transporter = e.type == "transporter" || e.type == "friend_transporter";
        const bool story = e.type == "story_npc" || e.type == "story_followers";
        const bool story_handle = e.type == "story_handle";
        const bool derived_dropboat = e.type == "dropboat_crew";
        const bool derived_handle = derived_dropboat || e.type == "route_guide_handle" || e.type == "ui_handle" || e.type == "story_message_window" || e.type == "special_native_object" || story_handle;
        if (!special_spawn && !transporter && !story && !derived_handle && e.type != "mob_path" && e.type != "parts_object" && (e.name.is_empty() || e.resource_path.is_empty() || !e.resource_path.begins_with("app:/"))) { r_error = "Entity needs RMPA name and app:/ resource: " + e.id; return false; }
        if (e.generator_profile != "none") {
            if (e.generator_profile != "incoming_anchor" || e.type != "special_native_object" ||
                e.name.strip_edges().is_empty() || e.rmpa_group_name.strip_edges().is_empty() ||
                !e.generator_enemy_resource.begins_with("app:/object/") ||
                e.generator_enemy_resource.find("\"") >= 0 || e.generator_enemy_resource.find(";") >= 0 ||
                e.generator_enemy_resource.find("\n") >= 0 ||
                e.generator_active_slots < 1 ||
                !Math::is_finite(e.generator_enemy_level) || e.generator_enemy_level <= 0.0f ||
                !Math::is_finite(e.generator_unit_interval) || e.generator_unit_interval < 0.0f ||
                !Math::is_finite(e.generator_wave_interval) || e.generator_wave_interval < 0.0f) {
                r_error = "Configured native generator has invalid host, point, resource, count, or timing: " + e.id;
                return false;
            }
        }
        if (story_handle && !_story_handle_known(e.story_handle_expression)) { r_error="Story native handle is not an authoritative ASCOMMON global: "+e.id; return false; }
        if (story) {
            const String h=e.story_helper.strip_edges(); if (!_story_helper_known(h)) { r_error="Story NPC uses unsupported ASCOMMON helper: "+e.id; return false; }
            if ((e.type=="story_followers") != _story_void_helper(h)) { r_error="Story helper return type does not match entity type: "+e.id; return false; }
            const String p1=_special_or(e.special_spawn_location_expression,_q(e.name)); const String level=_special_or(e.special_spawn_primary_level_expression,_f(e.hp_scale)); const String follow=_special_or(e.special_spawn_active_expression,String(e.active?"true":"false"));
            if (!_valid_assignment_expression(p1) || !_valid_scalar_expression(level) || !_valid_vehicle_ai_bool_expression(follow)) { r_error="Story NPC point/level/auto-follow expressions are invalid: "+e.id; return false; }
            if (_story_helper_has_radius(h) && !_valid_scalar_expression(_special_or(e.special_spawn_radius_expression,_f(e.radius)))) { r_error="Story NPC radius expression is invalid: "+e.id; return false; }
            if (_story_helper_three_points(h) && (!_valid_assignment_expression(e.special_spawn_primary_resource_expression) || !_valid_assignment_expression(e.special_spawn_secondary_resource_expression))) { r_error="Story follower helper requires safe point2/point3 expressions: "+e.id; return false; }
            if (_story_helper_has_leader_resource(h) && !_valid_assignment_expression(e.special_spawn_primary_resource_expression)) { r_error="Story Lieutenant helper requires safe leader resource expression: "+e.id; return false; }
            if (_story_helper_has_member_resource(h) && !_valid_assignment_expression(e.special_spawn_secondary_resource_expression)) { r_error="Story squad helper requires safe member resource expression: "+e.id; return false; }
            if (_story_helper_has_member_count(h) && !_valid_scalar_expression(e.special_spawn_count_expression)) { r_error="Story squad helper requires safe member count expression: "+e.id; return false; }
        }
        if (transporter) { if (!_valid_assignment_expression(e.special_spawn_location_expression) || !_valid_assignment_expression(e.special_spawn_radius_expression) || !_valid_assignment_expression(e.special_spawn_primary_resource_expression) || !_valid_assignment_expression(e.special_spawn_secondary_resource_expression) || !_valid_assignment_expression(e.special_spawn_count_expression) || !_valid_scalar_expression(e.special_spawn_primary_level_expression)) { r_error = "Transporter requires safe start/drop/resource/payload/level expressions: " + e.id; return false; } }
        if (e.type == "friend_squad" && (e.secondary_resource_path.is_empty() || !e.secondary_resource_path.begins_with("app:/"))) { r_error = "Squad entity needs leader + member resources: " + e.id; return false; }
        if (special_spawn) {
            const String loc_fallback = e.type == "flying_enemy_squad_area" ? _q(e.area_id) : (e.type == "mob_path" ? _q(e.route_id) : _q(e.name));
            const String loc = _special_or(e.special_spawn_location_expression, loc_fallback);
            if (!_valid_assignment_expression(loc)) { r_error = "Special spawn location/area/route expression is invalid: " + e.id; return false; }
            if (e.type != "mob_path") {
                const String primary = _special_or(e.special_spawn_primary_resource_expression, _q(e.resource_path));
                const String level = _special_or(e.special_spawn_primary_level_expression, _f(e.hp_scale));
                const String active = _special_or(e.special_spawn_active_expression, String(e.active ? "true" : "false"));
                if (!_valid_assignment_expression(primary) || !_valid_scalar_expression(level) || !_valid_vehicle_ai_bool_expression(active)) { r_error = "Special spawn primary resource/level/active expression is invalid: " + e.id; return false; }
            }
            if (e.type == "enemy_spawn" && !_valid_scalar_expression(e.special_spawn_native_arg5_expression)) { r_error = "CreateEnemy_Spawn fifth native argument expression is invalid: " + e.id; return false; }
            if (e.type == "enemy_squad" || e.type == "flying_enemy_squad_area") {
                const String secondary = _special_or(e.special_spawn_secondary_resource_expression, _q(e.secondary_resource_path));
                const String count = _special_or(e.special_spawn_count_expression, itos(e.count));
                const String secondary_level = _special_or(e.special_spawn_secondary_level_expression, _f(e.secondary_hp_scale));
                if (!_valid_assignment_expression(secondary) || !_valid_scalar_expression(count) || !_valid_scalar_expression(secondary_level)) { r_error = "Special squad member resource/count/level expression is invalid: " + e.id; return false; }
            }
            if (e.type == "enemy_squad" && !_valid_scalar_expression(_special_or(e.special_spawn_radius_expression, _f(e.radius)))) { r_error = "CreateEnemySquad radius expression is invalid: " + e.id; return false; }
            if (e.type == "mob_path" && (!_valid_scalar_expression(_special_or(e.special_spawn_count_expression, itos(e.count))) || !_valid_scalar_expression(_special_or(e.special_spawn_delay_expression, _f(e.spawn_delay))) || !_valid_scalar_expression(_special_or(e.special_spawn_lifetime_expression, _f(e.lifetime))))) { r_error = "CreateMob_Path count/delay/lifetime expression is invalid: " + e.id; return false; }
        }
        bool numeric_bad = false;
        if (special_spawn) {
            if (e.type == "enemy_spawn" || e.type == "enemy2") numeric_bad = e.special_spawn_primary_level_expression.strip_edges().is_empty() && e.hp_scale <= 0.0f;
            else if (e.type == "enemy_squad") numeric_bad = (e.special_spawn_radius_expression.strip_edges().is_empty() && e.radius <= 0.0f) || (e.special_spawn_primary_level_expression.strip_edges().is_empty() && e.hp_scale <= 0.0f) || (e.special_spawn_count_expression.strip_edges().is_empty() && !edf6_mission_numeric_policy::valid_spawn_count(e.count)) || (e.special_spawn_secondary_level_expression.strip_edges().is_empty() && e.secondary_hp_scale <= 0.0f);
            else if (e.type == "flying_enemy_squad_area") numeric_bad = (e.special_spawn_primary_level_expression.strip_edges().is_empty() && e.hp_scale <= 0.0f) || (e.special_spawn_count_expression.strip_edges().is_empty() && !edf6_mission_numeric_policy::valid_spawn_count(e.count)) || (e.special_spawn_secondary_level_expression.strip_edges().is_empty() && e.secondary_hp_scale <= 0.0f);
            else if (e.type == "mob_path") numeric_bad = (e.special_spawn_count_expression.strip_edges().is_empty() && !edf6_mission_numeric_policy::valid_spawn_count(e.count)) || (e.special_spawn_delay_expression.strip_edges().is_empty() && e.spawn_delay < 0.0f) || (e.special_spawn_lifetime_expression.strip_edges().is_empty() && e.lifetime < 0.0f);
            numeric_bad = numeric_bad || !Math::is_finite(e.radius) || !Math::is_finite(e.hp_scale) || !Math::is_finite(e.secondary_hp_scale) || !Math::is_finite(e.lifetime) || !Math::is_finite(e.spawn_delay);
        } else if (e.type != "parts_object" && !transporter && !story && !derived_handle) {
            numeric_bad = !edf6_mission_numeric_policy::valid_spawn_count(e.count) || e.radius <= 0 || e.hp_scale <= 0 || e.secondary_hp_scale <= 0 || e.lifetime < 0.0f || !Math::is_finite(e.radius) || !Math::is_finite(e.hp_scale) || !Math::is_finite(e.secondary_hp_scale) || !Math::is_finite(e.lifetime) || !Math::is_finite(e.spawn_delay);
        }
        if (e.type != "parts_object" && !transporter && !story && !derived_handle && (numeric_bad || !Math::is_finite(e.move_speed) || !Math::is_finite(e.route_distance) || !_is_finite_vec3(e.position) || !_is_finite_vec3(e.forward))) { r_error = "Entity has invalid numeric/spatial value: " + e.id; return false; }
        if (story && (!_is_finite_vec3(e.position) || !_is_finite_vec3(e.forward))) { r_error = "Story NPC has invalid spatial value: " + e.id; return false; }
        if (e.type == "parts_object") { const int parent = _find_entity_index(p, e.parent_entity_ref); if (parent < 0 || !_entity_has_handle(p.entities[parent].type) || !_valid_scalar_expression(e.part_group_expression) || !_valid_scalar_expression(e.part_index_expression)) { r_error = "Parts object requires a known handle parent and valid part expressions: " + e.id; return false; } }
        if (e.move_speed < 0.0f && !Math::is_equal_approx(e.move_speed, -1.0f)) { r_error = "Entity move speed must be -1 (unset) or non-negative: " + e.id; return false; }
        if ((e.type == "enemy_group_spawn" || e.type == "enemy_group_ug_spawn" || e.type == "enemy_group_area_spawn") && e.spawn_delay < 0.0f) { r_error = "Spawn-delay entity cannot use a negative delay: " + e.id; return false; }
        if (e.type == "flying_enemy_group_on_route" && e.route_distance < 0.0f) { r_error = "Route-distance entity cannot use a negative distance: " + e.id; return false; }
        if (_entity_needs_spawn_record(e.type) && !_dynamic_special_spawn_location(e)) {
            if (e.rmpa_group_name.strip_edges().is_empty()) { r_error = "RMPA-spawn entity has an empty spawn group: " + e.id; return false; }
            if (e.rmpa_use_exact_p2_offset && !_is_finite_vec3(e.rmpa_p2_offset)) { r_error = "RMPA-spawn entity has a non-finite exact p2 offset: " + e.id; return false; }
            if (e.forward.length_squared() < 0.000001f) { r_error = "RMPA-spawn entity has an invalid forward vector: " + e.id; return false; }
            if (spawn_names.find(e.name) >= 0) { r_error = "Duplicate lowered RMPA spawn name: " + e.name; return false; }
            spawn_names.push_back(e.name);
        }
        const bool raw_special_location = special_spawn && !e.special_spawn_location_expression.strip_edges().is_empty();
        if ((e.type == "enemy_group_area" || e.type == "enemy_group_area_spawn" || e.type == "flying_enemy_group_area" || e.type == "flying_enemy_group_area_route" || e.type == "flying_enemy_squad_area") && !raw_special_location && _find_area_index(p, e.area_id) < 0) { r_error = "Area-spawn entity references unknown area: " + e.id + " -> " + e.area_id; return false; }
        if ((e.type == "flying_enemy_group_area_route" || e.type == "flying_enemy_group_on_route" || e.type == "mob_path") && !raw_special_location && e.route_id.is_empty()) { r_error = "Route-driven flying group has no route: " + e.id; return false; }
        if (!e.route_id.is_empty() && !_entity_can_have_route(e.type)) { r_error = "Entity type " + e.type + " cannot follow a route: " + e.id + ". Clear its route or use an enemy group."; return false; }
        if (!e.route_id.is_empty() && !(special_spawn && raw_special_location) && _find_route_index(p, e.route_id) < 0) { r_error = "Entity references unknown route: " + e.id + " -> " + e.route_id; return false; }
    }
    if (p.events.is_empty()) { r_error = "Mission has no events."; return false; }
    Vector<String> event_ids; Vector<String> registration_ids; Vector<int> incoming; incoming.resize(p.events.size()); for (int i = 0; i < incoming.size(); i++) incoming.write[i] = 0;
    const int start = _find_event_index(p, p.start_event_id); if (start < 0) { r_error = "start_event_id does not exist: " + p.start_event_id; return false; }
    for (int i = 0; i < p.events.size(); i++) {
        const auto &e = p.events[i]; if (e.id.is_empty() || event_ids.find(e.id) >= 0) { r_error = "Duplicate/empty event id: " + e.id; return false; } event_ids.push_back(e.id);
        if (e.event_type != "sync" && e.event_type != "async" && e.event_type != "helper_function") { r_error = "Event type must be sync/async/helper_function: " + e.id; return false; }
        if (e.event_type == "helper_function") {
            if (i == start) { r_error = "Mission start event cannot be a helper_function: " + e.id; return false; }
            if (!e.registrations.is_empty() || !e.factors.is_empty()) { r_error = "Helper function cannot own registrations or factors: " + e.id; return false; }
            if (!_valid_assignment_target(e.id)) { r_error = "Helper function id must be a valid identifier: " + e.id; return false; }
            const String rt = e.function_return_type.strip_edges().is_empty() ? String("void") : e.function_return_type.strip_edges();
            if (rt != "void" && rt != "int" && rt != "uint" && rt != "float" && rt != "double" && rt != "bool" && rt != "string" && rt != "Object" && rt != "ObjectGroup") {
                r_error = "Unsupported helper function return type in " + e.id + ": " + rt; return false;
            }
            const String fp = e.function_parameters.strip_edges();
            if (fp.contains(";") || fp.contains("{") || fp.contains("}") || fp.contains("\n") || fp.contains("\r")) {
                r_error = "Helper function parameters must be a comma-separated parameter list: " + e.id; return false;
            }
        }
        if (e.check_mode != "and" && e.check_mode != "or") { r_error = "Event check mode must be and/or: " + e.id; return false; }
        if (e.invocation_mode != "once" && e.invocation_mode != "repeat" && e.invocation_mode != "nth") { r_error = "Event invocation mode must be once/repeat/nth: " + e.id; return false; }
        if (e.invocation_threshold < 1) { r_error = "Event invocation threshold must be at least 1: " + e.id; return false; }
        if (i == start && (e.invocation_mode != "once" || e.invocation_threshold != 1)) { r_error = "Mission start/Main is initialized once and cannot use repeat/nth invocation semantics: " + e.id; return false; }
        if (i == start && !e.factors.is_empty()) { r_error = "Mission start is immediate and must not contain legacy target-owned factors; put conditions on outgoing Registration nodes: " + e.id; return false; }
        int terminal_actions = 0;
        int terminal_root_order = -1;
        int last_root_order = -1;
        for (int a = 0; a < e.actions.size(); a++) {
            if (!e.actions[a].parent_statement_id.is_empty()) continue;
            last_root_order = MAX(last_root_order, e.actions[a].statement_order);
            if (e.actions[a].type == "mission_clear" || e.actions[a].type == "mission_escape_clear") { terminal_actions++; terminal_root_order = e.actions[a].statement_order; }
        }
        if (terminal_actions > 1) { r_error = "Event has more than one root terminal mission-clear action: " + e.id; return false; }
        if (terminal_actions == 1 && terminal_root_order != last_root_order) { r_error = "Root mission-clear action must be the final root statement in its event: " + e.id; return false; }
        if (terminal_actions == 1 && !e.registrations.is_empty()) { r_error = "Terminal mission-clear event cannot own outgoing registrations: " + e.id; return false; }
        for (int n = 0; n < e.registrations.size(); n++) {
            const auto &registration = e.registrations[n];
            if (registration.id.strip_edges().is_empty() || registration_ids.find(registration.id) >= 0) { r_error = "Duplicate/empty event registration id: " + registration.id; return false; }
            registration_ids.push_back(registration.id);
            if (registration.check_mode != "and" && registration.check_mode != "or") { r_error = "Registration check mode must be and/or: " + registration.id; return false; }
            if (!Math::is_finite(registration.delay_seconds) || registration.delay_seconds < 0.0f) { r_error = "Registration delay must be finite and non-negative: " + registration.id; return false; }
            const int k = _find_event_index(p, registration.target_event_id);
            if (k < 0) { r_error = "Registration points to unknown event: " + registration.id + " -> " + registration.target_event_id; return false; }
            if (k == i) { r_error = "Direct self-registration is not exposed until that exact source/runtime shape is separately qualified: " + e.id; return false; }
            if (k == start) { r_error = "Mission start/Main cannot be registered or re-entered from the generated event graph."; return false; }
            if (p.events[k].event_type == "helper_function") { r_error = "Event registration cannot target a helper_function: " + registration.id + " -> " + registration.target_event_id; return false; }
            incoming.write[k]++;
            for (int rf = 0; rf < registration.factors.size(); rf++) {
                if (!_validate_factor_ir(p, registration.factors[rf], "registration " + registration.id, r_error)) return false;
            }
        }
        // Legacy target-owned factors are retained only for migration of old next_event_ids projects.
        for (int f = 0; f < e.factors.size(); f++) {
            if (!_validate_factor_ir(p, e.factors[f], "legacy event factor set " + e.id, r_error)) return false;
        }
        Vector<String> statement_ids;
        for (int a = 0; a < e.actions.size(); a++) {
            const String sid = e.actions[a].statement_id.strip_edges();
            if (sid.is_empty() || statement_ids.find(sid) >= 0) { r_error = "Action statement_id is empty/duplicate in event " + e.id + ": " + sid; return false; }
            statement_ids.push_back(sid);
        }
        for (int a = 0; a < e.actions.size(); a++) {
            const auto &x = e.actions[a];
            if (x.type == "event_control" && !x.parent_statement_id.is_empty()) { r_error = "Event Control must be a root scheduler edge, not a conditional/usercode child: " + e.id; return false; }
            if (!x.parent_statement_id.is_empty()) {
                const int pi = statement_ids.find(x.parent_statement_id);
                if (pi < 0) { r_error = "Action references missing parent_statement_id in event " + e.id + ": " + x.parent_statement_id; return false; }
                const String pt = e.actions[pi].type;
                const bool controller_tick = x.type=="carrier_respawn_tick" || x.type=="timeship_flying_loop_tick" || x.type=="move_end_delete_squad_tick" || x.type=="flying_generator_tick";
                if (controller_tick && pt != "loop_while") { r_error = "Recurring controller tick must be a direct child of loop_while: " + e.id; return false; }
                if (x.type == "conditional_else" && pt != "conditional_if") { r_error = "conditional_else must be a direct child of conditional_if: " + e.id; return false; }
                if (x.type == "switch_case" && pt != "conditional_switch") { r_error = "switch_case must be a direct child of conditional_switch: " + e.id; return false; }
                if (pt == "conditional_switch" && x.type != "switch_case") { r_error = "conditional_switch may contain only switch_case arms directly: " + e.id; return false; }
            } else if (x.type == "conditional_else" || x.type == "switch_case") { r_error = "Else/case arm cannot be a root statement: " + e.id; return false; }
            else if (x.type=="carrier_respawn_tick" || x.type=="timeship_flying_loop_tick" || x.type=="move_end_delete_squad_tick" || x.type=="flying_generator_tick") { r_error = "Recurring controller tick cannot be a root statement: " + e.id; return false; }
        }
        for (int a = 0; a < e.actions.size(); a++) {
            if (e.actions[a].type != "conditional_if") continue;
            int else_count = 0;
            for (int b = 0; b < e.actions.size(); b++) if (e.actions[b].parent_statement_id == e.actions[a].statement_id && e.actions[b].type == "conditional_else") else_count++;
            if (else_count > 1) { r_error = "conditional_if has more than one else arm: " + e.id; return false; }
        }
        for (int a = 0; a < e.actions.size(); a++) {
            const auto &x = e.actions[a];
            static const char *action_types[] = { "spawn_entity", "object_group_add_entity", "object_group_set_entity", "instant_generate_enemy_area", "set_enemy_generator", "set_instant_enemy_generator", "cancel_enemy_generator", "set_ai_route", "set_ai_path", "set_ai_move_speed", "wait_ai_move_end", "set_object_invincible", "follower_objects_set_durability", "set_object_durability", "set_object_durability_min", "set_ignore_damage_event", "set_encount", "set_team", "wait", "set_flag_on", "set_flag_off", "send_team_encount", "bgm", "object_action", "delete_object", "object_suicide", "mission_clear", "mission_result_exit", "mission_pack2_startup", "mission_escape_clear", "stop_bgm", "crossfade_bgm", "bgm2", "voice", "wait_voice", "dialog_message", "dialog_notification", "talk_single", "talk_single_soldier", "talk_followers", "talk_enemies", "appeal_animation", "appeal_animation_loop", "appeal_animation_end", "enable_ai_random_talk", "disable_ai_random_talk", "set_character_random_talk", "set_enable_pause", "reset_timer", "set_mission_level", "set_mission_level_fix", "set_player_control_mask", "wait_player_event", "player_ignore_damage_event", "player_stealth_mode", "play_se", "radio_voice", "radio_begin", "radio_end", "talk_begin", "talk_end", "alert_enemy_incoming", "alert_strong_enemy_incoming", "alert_reinforce", "speak_radio", "speak_single", "voice2", "talk_single_follower", "event_control", "scene_effect_fade", "scene_effect_weather", "reset_scene", "set_underground_sound_reverve", "merman_fog_scene", "merman_fog_revert", "set_alternate_history_sky", "set_alternate_history_sky2", "set_weapon_force_enable", "set_full_light_weight_mode", "set_ai_follow", "set_ai_auto_follow", "set_ai_chase_leader", "set_ai_route_navigate", "set_ai_route_delete_when_done", "fix_ai_position", "set_ai_navmesh_cost_modifier_enable", "set_ai_navmesh_straight_mode", "set_accept_encount", "set_encount_report_radius", "vehicle_set_ai_attack", "vehicle_set_ai_tactics_mode", "set_ai_formation_radius", "clear_ai_direction", "set_ai_direction_object", "set_ai_encount_route_cancel", "set_human_control_mask", "enable_human_explosion_down", "set_object_position", "set_ai_direction_point", "event_se", "explosion", "quake", "look_camera_to_object", "look_camera_to_area", "look_camera_to_area_infinit", "look_camera_to_object_infinit", "end_look_camera", "set_player_camera_type", "route_guide_to_object", "route_guide_to_area", "route_guide_to_area_ex", "get_follower_object", "create_event_object", "set_ai_navmesh_ignore_shutter_edge", "set_player_move_speed_limit", "reset_player_move_speed_limit", "set_move_area", "set_soldier_battle_move_speed_multiplier", "player_cancel_subweapon", "set_player_hud_show", "ui_create", "ui_close", "ui_fade_control", "ui_wait_fade", "ui_wait_close", "story_message_create", "story_message_add_text", "event_light_native", "compound_helper_call", "special_native_call", "special_native_object_return", "special_native_group_return", "map_object_destroy", "map_object_destroy2", "map_object_destroy3", "map_object_destroy4", "map_object_invincible", "map_object_destroy4_group", "map_object_invincible_group", "dropboat_set_crew", "dropboat_set_auto_cruise", "dropboat_drop", "airstrike_object", "airstrike_point", "set_auto_resurrection", "set_auto_resurrection_squad", "resurrection_squad", "resurrection_team_object", "conditional_if", "conditional_else", "conditional_switch", "switch_case", "loop_while", "loop_for", "persistent_variable", "persistent_array", "capture_parts_count", "carrier_respawn_tick", "timeship_flying_loop_tick", "move_end_delete_squad_tick", "flying_generator_tick", "scalar_assign", "custom_call", "return_statement" };
            bool action_ok = false; for (const char *t : action_types) if (x.type == t) action_ok = true; if (!action_ok) { r_error = "Unsupported common action type: " + x.type; return false; }
            if (!Math::is_finite(x.number_value) || !Math::is_finite(x.number_value2) || !Math::is_finite(x.ai_route_lag_distance) || !Math::is_finite(x.ai_route_lag_min_speed) || !Math::is_finite(x.ai_route_lead_distance) || !Math::is_finite(x.ai_route_lead_max_speed)) { r_error = "Action has non-finite numeric value in event: " + e.id; return false; }
            if (x.type == "conditional_if" || x.type == "loop_while" || x.type == "loop_for") {
                String conditional_error;
                _condition_expression(p, x, conditional_error);
                if (!conditional_error.is_empty()) { r_error = "Invalid conditional/loop in event " + e.id + ": " + conditional_error; return false; }
                if (x.type == "loop_for") {
                    const String init = x.for_init_expression.strip_edges();
                    const String step = x.for_step_expression.strip_edges();
                    for (const String &clause : { init, step }) {
                        if (clause.contains(";") || clause.contains("{") || clause.contains("}") || clause.contains("\n") || clause.contains("\r")) {
                            r_error = "For-loop header clause must be a single safe expression in event " + e.id; return false;
                        }
                    }
                }
            }
            if (x.type == "conditional_switch" && !_valid_scalar_expression(x.switch_expression.strip_edges())) { r_error = "Switch requires a safe scalar/native expression: " + e.id; return false; }
            if (x.type == "switch_case") {
                const String ce = x.case_expression.strip_edges();
                if (ce != "default" && !_valid_scalar_expression(ce)) { r_error = "Switch case expression is not a safe difficulty/native constant: " + e.id; return false; }
            }
            if (x.type == "persistent_array") {
                if (!x.parent_statement_id.is_empty()) { r_error = "Persistent mission arrays must be root actions: " + e.id; return false; }
                const String decl = x.assignment_declaration_type.strip_edges();
                if (decl != "int" && decl != "uint" && decl != "float" && decl != "double" && decl != "bool" && decl != "string" && decl != "Object" && decl != "ObjectGroup") { r_error = "Persistent array requires element type in event " + e.id + ": " + decl; return false; }
                if (!_valid_assignment_target(x.assignment_target)) { r_error = "Persistent array requires identifier target: " + e.id; return false; }
                if (x.int_value < 0) { r_error = "Persistent array size cannot be negative: " + e.id; return false; }
                const String init = x.assignment_expression.strip_edges();
                if (init.contains(";") || init.contains("\n") || init.contains("\r")) { r_error = "Persistent array initializer cannot contain semicolons or newlines: " + e.id; return false; }
            }
            if (x.type == "custom_call") {
                if (!_valid_assignment_target(x.text_value.strip_edges())) { r_error = "Custom call requires a valid function identifier in text_value: " + e.id; return false; }
                const String args = x.text_value2.strip_edges();
                if (args.contains(";") || args.contains("{") || args.contains("}") || args.contains("\n") || args.contains("\r")) { r_error = "Custom call arguments cannot contain semicolons or braces: " + e.id; return false; }
                if (!x.assignment_target.strip_edges().is_empty() && !_valid_assignment_target(x.assignment_target)) { r_error = "Custom call assignment target must be a simple identifier: " + e.id; return false; }
            }
            if (x.type == "return_statement" && !x.assignment_expression.strip_edges().is_empty()) {
                const String rexpr = x.assignment_expression.strip_edges();
                if (rexpr.contains(";") || rexpr.contains("{") || rexpr.contains("}") || rexpr.contains("\n") || rexpr.contains("\r")) {
                    r_error = "Return expression cannot contain semicolons or braces: " + e.id; return false;
                }
            }
            if (x.type == "persistent_variable") {
                if (!x.parent_statement_id.is_empty()) { r_error = "Persistent mission variables must be root actions: " + e.id; return false; }
                const String decl = x.assignment_declaration_type.strip_edges();
                if (decl != "int" && decl != "uint" && decl != "float" && decl != "double" && decl != "bool" && decl != "string") { r_error = "Persistent variable requires scalar declaration type in event " + e.id + ": " + decl; return false; }
                if (!_valid_assignment_target(x.assignment_target) || !_valid_assignment_expression(x.assignment_expression) || x.assignment_operator.strip_edges() != "=") { r_error = "Persistent variable requires identifier, safe initializer and '=' operator: " + e.id; return false; }
            }
            if (x.type == "capture_parts_count") {
                if (!_valid_assignment_target(x.assignment_target) || !_valid_special_native_expression(x.special_native_arg1_expression)) { r_error = "GetPartsObjectCount capture requires persistent target and safe filter: " + e.id; return false; }
                String target_error; _object_target_expression(p, x.target_ref, target_error, "GetPartsObjectCount target"); if (!target_error.is_empty()) { r_error = target_error + " in " + e.id; return false; }
            }
            if (x.type == "scalar_assign") {
                if (!_valid_assignment_target(x.assignment_target) || !_valid_assignment_expression(x.assignment_expression)) { r_error = "Scalar assignment requires a simple identifier target and safe scalar/string expression: " + e.id; return false; }
                const String op = x.assignment_operator.strip_edges();
                if (op != "=" && op != "+=" && op != "-=" && op != "*=" && op != "/=") { r_error = "Unsupported scalar assignment operator in event " + e.id + ": " + op; return false; }
                const String decl = x.assignment_declaration_type.strip_edges();
                if (!decl.is_empty() && decl != "int" && decl != "uint" && decl != "float" && decl != "double" && decl != "bool" && decl != "string" && decl != "Object" && decl != "ObjectGroup") { r_error = "Unsupported scalar declaration type in event " + e.id + ": " + decl; return false; }
            }
            if (x.type == "carrier_respawn_tick" || x.type == "timeship_flying_loop_tick") {
                const int ti=_find_entity_index(p,x.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type)){r_error="Recurring flight controller requires Object entity target: "+e.id;return false;}
                if(_find_route_index(p,x.route_ref)<0){r_error="Recurring flight controller requires existing route: "+e.id;return false;}
                if(x.controller_spawn_point.strip_edges().is_empty() || !_valid_scalar_expression(x.controller_speed_expression)){r_error="Recurring flight controller requires spawn point and scalar speed: "+e.id;return false;}
                if(x.type=="timeship_flying_loop_tick" && x.controller_respawn_point.strip_edges().is_empty()){r_error="TimeShip controller requires respawn point: "+e.id;return false;}
                if(x.type=="carrier_respawn_tick" && !x.controller_enable_variable.strip_edges().is_empty() && !_valid_assignment_target(x.controller_enable_variable)){r_error="Carrier controller enable variable is invalid: "+e.id;return false;}
            }
            if (x.type == "move_end_delete_squad_tick") { String te; _object_target_expression(p,x.target_ref,te,"MoveEndAndDeleteSquad target"); if(!te.is_empty()){r_error=te+" in "+e.id;return false;} }
            if (x.type == "flying_generator_tick") {
                if(!_valid_assignment_target(x.controller_state_id) || x.controller_spawn_point.strip_edges().is_empty() || !_valid_scalar_expression(x.controller_create_interval_expression) || !_valid_scalar_expression(x.controller_delete_interval_expression)){r_error="FlyingGenerator controller state/spawn/interval is invalid: "+e.id;return false;}
            }
            if (x.type == "event_control") {
                if (i == start) { r_error = "Event Control is corpus-proven only in non-Main event wrappers; Mission Start cannot own one: " + e.id; return false; }
                const int control_target = _find_event_index(p, x.target_ref);
                if (control_target < 0 || control_target == start) { r_error = "Event Control requires a non-Main target event: " + e.id + " -> " + x.target_ref; return false; }
                if (x.text_value != "break" && x.text_value != "pass") { r_error = "Event Control mode must be break or pass: " + e.id; return false; }
            }
            if (x.type == "wait" && x.number_value < 0.0f) { r_error = "Wait action cannot use a negative duration: " + e.id; return false; }
            if (x.type == "reset_timer" && x.int_value < 0) { r_error = "ResetTimer id cannot be negative: " + e.id; return false; }
            if (x.type == "set_ai_move_speed" && x.number_value < 0.0f) { r_error = "AI move speed cannot be negative: " + e.id; return false; }
            if ((x.type == "route_guide_to_object" || x.type == "route_guide_to_area") && (x.route_guide_result_ref.strip_edges().is_empty() || !_valid_scalar_expression(x.route_guide_distance_expression))) { r_error = "Route-guide action requires result handle and valid distance expression: " + e.id; return false; }
            if (x.type == "route_guide_to_object") { const int ti=_find_entity_index(p,x.target_ref); if (ti<0 || !_entity_has_handle(p.entities[ti].type)) { r_error="Route-guide object action requires handle target: "+e.id; return false; } }
            if ((x.type == "route_guide_to_area" || x.type == "route_guide_to_area_ex") && x.route_guide_area_ref.strip_edges().is_empty()) { r_error="Route-guide area action requires area name: "+e.id; return false; }
            if (x.type == "route_guide_to_area_ex" && (!_valid_scalar_expression(x.route_guide_join_start_expression) || !_valid_scalar_expression(x.route_guide_join_near_expression) || !_valid_scalar_expression(x.route_guide_iteration_expression) || !_valid_scalar_expression(x.route_guide_straight_expression))) { r_error="Route-guide AreaEX expressions are invalid: "+e.id; return false; }
            if (x.type == "get_follower_object") { const int pi=_find_entity_index(p,x.target_ref); const int ri=_find_entity_index(p,x.entity_ref); if(pi<0 || !_entity_has_handle(p.entities[pi].type) || ri<0 || !_entity_has_handle(p.entities[ri].type) || x.int_value<0){r_error="GetFollowerObject action is invalid: "+e.id;return false;} }
            if (x.type == "create_event_object") { const int ri=_find_entity_index(p,x.entity_ref); if(ri<0 || p.entities[ri].type!="special_native_object" || x.event_object_point_ref.strip_edges().is_empty() || !x.event_object_resource_path.begins_with("app:/")){r_error="CreateEventObject action is invalid: "+e.id;return false;} }
            if (x.type == "set_ai_navmesh_ignore_shutter_edge") { const int ti=_find_entity_index(p,x.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type) || !_valid_scalar_expression(x.navigation_ai_enabled_expression)){r_error="SetAiNavMesh_IgnoreShutterEdge action is invalid: "+e.id;return false;} }
            if (x.type == "set_player_move_speed_limit" && !_valid_scalar_expression(x.player_move_speed_expression)) { r_error="Player move speed limit requires scalar expression: "+e.id; return false; }
            if (x.type == "set_move_area" && x.route_guide_area_ref.strip_edges().is_empty()) { r_error="SetMoveArea requires an area reference: "+e.id; return false; }
            if (x.type == "set_soldier_battle_move_speed_multiplier") { if (!_valid_scalar_expression(x.player_move_speed_expression)) { r_error="Soldier battle move multiplier requires scalar expression: "+e.id; return false; } if (x.primary_object_ref_mode=="entity") { const int ti=_find_entity_index(p,x.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type)){ r_error="Soldier battle move multiplier requires handle target: "+e.id; return false; } } else if (x.primary_object_ref_mode!="player_object" && x.primary_object_ref_mode!="player_object_id") { r_error="Unsupported soldier battle move target mode: "+e.id; return false; } }
            if (x.type == "speak_radio" || x.type == "speak_single") {
                if (x.speak_voice_key.strip_edges().is_empty() || !_valid_scalar_expression(x.speak_delay_expression)) { r_error="Native Speak requires a voice key and safe delay expression: "+e.id; return false; }
                if (x.type == "speak_single") {
                    const String mode=x.speak_mode_expression.strip_edges();
                    if (mode!="SPK_DEFAULT" && mode!="SPK_VEHICLE" && mode!="SPK_FAR_AUTO_RADIO" && mode!="SPK_AUTO_RADIO") { r_error="Speak_Single mode is not corpus-proven: "+mode; return false; }
                    String speak_error; _speak_target_expression(p,x.speak_target_expression,speak_error); if(!speak_error.is_empty()){ r_error=speak_error+" in "+e.id; return false; }
                }
            }
            if (x.type == "voice2") { if (x.speak_voice_key.strip_edges().is_empty() || !_valid_scalar_expression(x.speak_delay_expression)) { r_error="Voice2 requires a voice key and safe delay expression: "+e.id; return false; } }
            if (x.type == "talk_single_follower") { const int ti=_find_entity_index(p,x.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type) || x.int_value<0 || x.speak_voice_key.strip_edges().is_empty() || !_valid_scalar_expression(x.speak_delay_expression)) { r_error="Talk_AddSingleFollower requires squad handle, follower index, voice key and safe delay: "+e.id; return false; } }
            if (x.type == "follower_objects_set_durability" && !_valid_scalar_expression(x.special_native_arg1_expression)) { r_error = "Follower durability requires a safe scalar expression: " + e.id; return false; }
            if ((x.type == "set_object_durability" || x.type == "set_object_durability_min") && x.number_value < 0.0f) { r_error = "Object durability action cannot use a negative value: " + e.id; return false; }
            if (x.type == "object_action" && !Math::is_equal_approx(x.number_value, Math::round(x.number_value))) { r_error = "Object Action requires an integral action id: " + e.id; return false; }
            if (x.type == "set_team" && (x.team < 0 || x.team > 2)) { r_error = "Set Team requires Neutral/Enemy/Friend (0..2): " + e.id; return false; }
            if (x.type == "send_team_encount" && x.team != 1) { r_error = "SendTeamEncount is currently exposed only for the verified Enemy team in common-core authoring: " + e.id; return false; }
            if (x.type == "spawn_entity" && _find_entity_index(p, x.entity_ref) < 0) { r_error = "Spawn action references unknown entity: " + e.id + " -> " + x.entity_ref; return false; }
            if (x.type == "spawn_entity" && !x.object_group_ref.strip_edges().is_empty() && x.object_group_mode != "append" && x.object_group_mode != "replace") { r_error = "Spawn ObjectGroup mode must be append or replace: " + e.id; return false; }
            if (x.type == "spawn_entity" && !x.object_group_begin_expression.strip_edges().is_empty() && !_valid_scalar_expression(x.object_group_begin_expression)) { r_error = "AddGroupObjectBegin argument must be a scalar/native constant expression: " + e.id; return false; }
            if (x.type == "object_group_add_entity" || x.type == "object_group_set_entity") { const int member = _find_entity_index(p, x.target_ref); if (member < 0 || !_entity_has_handle(p.entities[member].type) || x.object_group_ref.strip_edges().is_empty()) { r_error = "ObjectGroup member action requires a group and handle-producing entity: " + e.id; return false; } }
            if (x.type == "spawn_entity") { const int si = _find_entity_index(p, x.entity_ref); if (si >= 0 && (p.entities[si].type == "dropboat_crew" || p.entities[si].type == "route_guide_handle" || p.entities[si].type == "ui_handle" || p.entities[si].type == "story_message_window" || p.entities[si].type == "story_handle")) { r_error = "Derived/native handle entity cannot be spawned directly: " + e.id; return false; } }
            if (x.type == "instant_generate_enemy_area") {
                if(x.generator_area_function!="InstantGenerateEnemy_Area" && x.generator_area_function!="InstantGenerateEnemy_AreaEX"){r_error="Unsupported InstantGenerateEnemy_Area function: "+e.id;return false;}
                if(x.generator_area_ref.strip_edges().is_empty()){r_error="InstantGenerateEnemy_Area requires an area reference: "+e.id;return false;}
                if(x.generator_resource_path.strip_edges().is_empty() || !x.generator_resource_path.begins_with("app:/")){r_error="InstantGenerateEnemy_Area requires an app:/ enemy resource: "+e.id;return false;}
                if(!_valid_scalar_expression(x.generator_count_expression) || !_valid_scalar_expression(x.generator_level_expression) || !_valid_scalar_expression(x.generator_unit_interval_expression)){r_error="InstantGenerateEnemy_Area count/level/interval expressions are invalid: "+e.id;return false;}
                if(x.generator_area_function=="InstantGenerateEnemy_AreaEX"){ if(x.generator_area_ex_resource_path.strip_edges().is_empty() || !x.generator_area_ex_resource_path.begins_with("app:/") || x.generator_area_ex_arg8_text.strip_edges().is_empty() || !_valid_scalar_expression(x.generator_area_ex_arg9_expression) || x.generator_area_ex_arg10_text.strip_edges().is_empty()){r_error="InstantGenerateEnemy_AreaEX exact extra arguments are incomplete/invalid: "+e.id;return false;} }
                if(!x.entity_ref.strip_edges().is_empty()){const int ri=_find_entity_index(p,x.entity_ref);if(ri<0 || p.entities[ri].type!="special_native_object"){r_error="InstantGenerateEnemy_Area result ref is not a derived Object handle: "+e.id;return false;}}
            }
            if (x.type == "set_enemy_generator" || x.type == "set_instant_enemy_generator" || x.type == "cancel_enemy_generator") {
                String target_error; _object_target_expression(p,x.target_ref,target_error,"Generator action target");
                if (!target_error.is_empty()) { r_error = target_error + " in " + e.id; return false; }
                if (!_valid_scalar_expression(x.generator_slot_expression)) { r_error = "Generator action slot requires a scalar expression: " + e.id; return false; }
                if (x.type == "cancel_enemy_generator" && x.generator_call_style != "receiver") { r_error = "CancelEnemyGenerator is receiver-style in the shipping corpus; global form is not proven: " + e.id; return false; }
                if (x.type != "cancel_enemy_generator") {
                    if (x.generator_call_style != "receiver" && x.generator_call_style != "global") { r_error = "Generator call style must be receiver or global: " + e.id; return false; }
                    if (x.generator_resource_path.strip_edges().is_empty() || !x.generator_resource_path.begins_with("app:/")) { r_error = "Generator action requires an app:/ enemy resource: " + e.id; return false; }
                    if (!_valid_scalar_expression(x.generator_count_expression) || !_valid_scalar_expression(x.generator_level_expression) || !_valid_scalar_expression(x.generator_unit_interval_expression)) { r_error = "Generator count/level/per-unit timing requires scalar expressions: " + e.id; return false; }
                    if (x.type == "set_enemy_generator" && !_valid_scalar_expression(x.generator_wave_interval_expression)) { r_error = "Periodic generator next-wave timing requires a scalar expression: " + e.id; return false; }
                }
            }
            if (x.type == "set_auto_resurrection" || x.type == "set_auto_resurrection_squad" || x.type == "resurrection_squad") {
                const int resurrection_target = _find_entity_index(p, x.target_ref);
                if (resurrection_target < 0 || !_entity_has_handle(p.entities[resurrection_target].type)) { r_error = "Resurrection action requires a handle-producing target entity: " + e.id + " -> " + x.target_ref; return false; }
            }
            if (x.type == "set_auto_resurrection" || x.type == "set_auto_resurrection_squad") {
                if (x.type == "set_auto_resurrection" && x.vehicle_ai_call_style != "receiver" && x.vehicle_ai_call_style != "global") { r_error = "Auto-resurrection call style must be receiver or global: " + e.id; return false; }
                if (x.type == "set_auto_resurrection_squad" && x.vehicle_ai_call_style != "receiver") { r_error = "SetAutoResurrectionSquad is receiver-style in the shipping corpus: " + e.id; return false; }
                if (!_valid_vehicle_ai_bool_expression(x.vehicle_ai_enabled_expression)) { r_error = "Resurrection enabled value must be true/false or a simple bool symbol: " + e.id; return false; }
            }
            if (x.type == "airstrike_object" || x.type == "airstrike_point") {
                if (x.airstrike_resource_path.strip_edges().is_empty() || !_valid_scalar_expression(x.airstrike_radius_expression) || !_valid_scalar_expression(x.airstrike_level_or_angle_expression)) { r_error = "Airstrike requires resource and safe radius/level-or-angle expressions: " + e.id; return false; }
                if (x.type == "airstrike_object") { if (x.primary_object_ref_mode == "entity" && (x.airstrike_target_expression.strip_edges().is_empty() || !_valid_assignment_expression(x.airstrike_target_expression))) { r_error = "Object airstrike requires a safe target expression/entity id: " + e.id; return false; } if (x.primary_object_ref_mode != "entity" && x.primary_object_ref_mode != "player_object" && x.primary_object_ref_mode != "player_object_id") { r_error = "Unsupported AirStrike object reference mode: " + e.id; return false; } if (x.primary_player_index < 0) { r_error = "AirStrike player index cannot be negative: " + e.id; return false; } if (x.airstrike_function != "AirStrike" && x.airstrike_function != "AirStrike2") { r_error = "Unsupported object airstrike native function: " + e.id; return false; } }
                else { if (x.airstrike_point_ref.strip_edges().is_empty() || !_valid_scalar_expression(x.airstrike_count_expression) || !_valid_scalar_expression(x.airstrike_interval_expression)) { r_error = "Point airstrike requires point/count/interval: " + e.id; return false; } }
            }
            if (x.type == "resurrection_team_object" && (x.team < 0 || x.team > 2)) { r_error = "ResurrectionTeamObject team must be Neutral/Enemy/Friend: " + e.id; return false; }
            if (x.type == "set_ai_auto_follow" || x.type == "set_ai_navmesh_cost_modifier_enable" || x.type == "set_ai_navmesh_straight_mode") {
                if (x.navigation_ai_call_style != "receiver" && x.navigation_ai_call_style != "global") { r_error = "Navigation AI call style must be receiver or global: " + e.id; return false; }
                if (!_valid_vehicle_ai_bool_expression(x.navigation_ai_enabled_expression)) { r_error = "Navigation AI enabled value must be true/false or a simple bool symbol: " + e.id; return false; }
            }
            if (x.type == "set_ai_route_navigate") {
                if (!_valid_scalar_expression(x.ai_route_lag_distance_expression) || !_valid_scalar_expression(x.ai_route_lag_min_speed_expression) || !_valid_scalar_expression(x.ai_route_lead_distance_expression) || !_valid_scalar_expression(x.ai_route_lead_max_speed_expression)) { r_error = "SetAiRouteNavigate requires safe scalar expressions for all four distance/speed arguments: " + e.id; return false; }
            }
            if (x.type == "vehicle_set_ai_attack" || x.type == "vehicle_set_ai_tactics_mode") {
                if (x.vehicle_ai_call_style != "receiver" && x.vehicle_ai_call_style != "global") { r_error = "Vehicle AI call style must be receiver or global: " + e.id; return false; }
                if (!_valid_vehicle_ai_bool_expression(x.vehicle_ai_enabled_expression)) { r_error = "Vehicle AI enabled value must be true/false or a simple bool symbol: " + e.id; return false; }
            }
            if (x.type == "dropboat_set_crew" || x.type == "dropboat_set_auto_cruise" || x.type == "dropboat_drop") {
                if (x.generator_call_style != "receiver" && x.generator_call_style != "global") { r_error = "DropBoat call style must be receiver or global: " + e.id; return false; }
                const int boat = _find_entity_index(p, x.target_ref); if (boat < 0 || !_entity_has_handle(p.entities[boat].type)) { r_error = "DropBoat action requires a carrier handle: " + e.id; return false; }
                if (x.type == "dropboat_set_crew") { if (!_valid_assignment_expression(x.generator_slot_expression) || !_valid_scalar_expression(x.generator_level_expression) || !_valid_assignment_expression(x.generator_count_expression) || !_valid_scalar_expression(x.generator_unit_interval_expression) || !_valid_scalar_expression(x.generator_wave_interval_expression) || !_valid_vehicle_ai_bool_expression(x.vehicle_ai_enabled_expression)) { r_error = "DropBoat crew expressions are invalid: " + e.id; return false; } if (!x.entity_ref.strip_edges().is_empty()) { const int ri = _find_entity_index(p, x.entity_ref); if (ri < 0 || p.entities[ri].type != "dropboat_crew") { r_error = "DropBoat crew result ref must be dropboat_crew: " + e.id; return false; } } }
                if (x.type == "dropboat_set_auto_cruise" && (!_valid_assignment_expression(x.ai_route_lag_distance_expression) || !_valid_scalar_expression(x.ai_route_lag_min_speed_expression))) { r_error = "DropBoat auto-cruise expressions are invalid: " + e.id; return false; }
            }
            if (x.type == "ui_create") { const int ui=_find_entity_index(p,x.ui_result_ref); if(ui<0 || p.entities[ui].type!="ui_handle" || x.ui_name.strip_edges().is_empty()){r_error="UI create action requires a ui_handle result and UI name: "+e.id;return false;} if(x.ui_create_function!="CreateUi"&&x.ui_create_function!="CreateUI"&&x.ui_create_function!="CreateUI_File"){r_error="Unsupported UI create function: "+e.id;return false;} }
            if (x.type == "dialog_notification" && !x.ui_result_ref.strip_edges().is_empty()) { const int ui=_find_entity_index(p,x.ui_result_ref); if(ui<0 || p.entities[ui].type!="ui_handle"){r_error="Dialog_Notification result is not a ui_handle: "+e.id;return false;} }
            if (x.type == "ui_close" || x.type == "ui_wait_fade" || x.type == "ui_fade_control" || x.type == "ui_wait_close") { const int ui=_find_entity_index(p,x.ui_handle_ref); if(ui<0 || p.entities[ui].type!="ui_handle"){r_error="UI action references unknown ui_handle: "+e.id;return false;} if(x.ui_call_style!="global"&&x.ui_call_style!="receiver"){r_error="Unsupported UI call style: "+e.id;return false;} if(x.type=="ui_fade_control" && (!_valid_scalar_expression(x.ui_fade_mode_expression) || !_valid_scalar_expression(x.ui_fade_duration_expression))){r_error="Fade UI expressions are invalid: "+e.id;return false;} }
            if (x.type == "story_message_create") { const int wi=_find_entity_index(p,x.story_window_result_ref); if(wi<0 || p.entities[wi].type!="story_message_window" || (x.story_window_function!="WhiteOutMessage"&&x.story_window_function!="BlackOutMessage") || !_valid_scalar_expression(x.story_window_seconds_expression) || (!x.story_window_vertical_expression.strip_edges().is_empty()&&!_valid_scalar_expression(x.story_window_vertical_expression))){r_error="StoryMessageWindow create action is invalid: "+e.id;return false;} }
            if (x.type == "story_message_add_text") { const int wi=_find_entity_index(p,x.story_window_handle_ref); if(wi<0 || p.entities[wi].type!="story_message_window" || x.story_window_text_key.strip_edges().is_empty() || !_valid_scalar_expression(x.story_window_text_duration_expression) || (!x.assignment_target.strip_edges().is_empty()&&!_valid_assignment_target(x.assignment_target))){r_error="StoryMessageWindow AddText action is invalid: "+e.id;return false;} }
            if (x.type == "special_native_object_return" || x.type == "special_native_group_return") {
                const String kind=x.type=="special_native_object_return"?String("object"):String("group");
                if (!_special_native_return_signature(x.special_native_function,kind,x.special_native_arg_count)) { r_error="Special native return signature mismatch: "+e.id+" / "+x.special_native_function; return false; }
                const int ti=_find_entity_index(p,x.target_ref); if(ti<0 || !_entity_has_handle(p.entities[ti].type)){r_error="Special native return target is not a known handle: "+e.id;return false;}
                const String raw[8]={x.special_native_arg1_expression,x.special_native_arg2_expression,x.special_native_arg3_expression,x.special_native_arg4_expression,x.special_native_arg5_expression,x.special_native_arg6_expression,x.special_native_arg7_expression,x.special_native_arg8_expression};
                for(int si=0;si<x.special_native_arg_count;si++){String err;_special_native_arg_expression(p,raw[si],err);if(!err.is_empty()){r_error=err+" in "+e.id;return false;}}
                if(x.type=="special_native_object_return"){const int ri=_find_entity_index(p,x.entity_ref);if(ri<0||p.entities[ri].type!="special_native_object"){r_error="Special native Object return has invalid result handle: "+e.id;return false;} if(!x.object_group_ref.strip_edges().is_empty()&&x.object_group_mode!="append"){r_error="Special native Object return has unsupported ObjectGroup mode: "+e.id;return false;}}
                else if(x.object_group_ref.strip_edges().is_empty()||(x.object_group_mode!="append"&&x.object_group_mode!="replace")){r_error="Special native ObjectGroup return needs replace/append group target: "+e.id;return false;}
            }
            if (x.type == "event_light_native") {
                if (!_event_light_signature(x.special_native_function,x.special_native_call_style,x.special_native_arg_count)) { r_error="EventLight signature/style mismatch: "+e.id+" / "+x.special_native_function; return false; }
                const String raw[8]={x.special_native_arg1_expression,x.special_native_arg2_expression,x.special_native_arg3_expression,x.special_native_arg4_expression,x.special_native_arg5_expression,x.special_native_arg6_expression,x.special_native_arg7_expression,x.special_native_arg8_expression};
                for(int si=0;si<x.special_native_arg_count;si++){ String err; _special_native_arg_expression(p,raw[si],err); if(!err.is_empty()){r_error="EventLight argument invalid in "+e.id+": "+err;return false;} }
            }
            if (x.type == "mission_pack2_startup" && x.text_value.strip_edges().is_empty()) { r_error="MissionPack2Startup requires a non-empty point name: "+e.id; return false; }
            if (x.type == "compound_helper_call") {
                if (!_compound_helper_signature(x.special_native_function,x.special_native_arg_count)) { r_error="DLC compound helper signature mismatch: "+e.id+" / "+x.special_native_function; return false; }
                const String raw[8]={x.special_native_arg1_expression,x.special_native_arg2_expression,x.special_native_arg3_expression,x.special_native_arg4_expression,x.special_native_arg5_expression,x.special_native_arg6_expression,x.special_native_arg7_expression,x.special_native_arg8_expression};
                for(int si=0;si<x.special_native_arg_count;si++){String err;_special_native_arg_expression(p,raw[si],err);if(!err.is_empty()){r_error=err+" in "+e.id;return false;}}
                if(x.special_native_function=="AnkerIncomingConfigured") {
                    const int ri=_find_entity_index(p,x.entity_ref);
                    if(ri<0 || p.entities[ri].type!="special_native_object" || p.entities[ri].generator_profile!="incoming_anchor") {
                        r_error="Configured incoming anchor action requires an incoming_anchor generator handle: "+e.id;return false;
                    }
                }
                if(x.special_native_function=="AnkerIncoming" && !x.entity_ref.strip_edges().is_empty()){const int ri=_find_entity_index(p,x.entity_ref);if(ri<0||p.entities[ri].type!="special_native_object"){r_error="AnkerIncoming result requires special_native_object entity_ref: "+e.id;return false;}}
            }
            if (x.type == "special_native_call") {
                if (!_special_native_signature(x.special_native_function,x.special_native_call_style,x.special_native_arg_count)) { r_error="Special native signature/style mismatch: "+e.id+" / "+x.special_native_function; return false; }
                if(x.special_native_call_style!="global_direct"){ String target_error; _object_target_expression(p,x.target_ref,target_error,"Special native target"); if(!target_error.is_empty()){r_error=target_error+" in "+e.id;return false;} }
                const String raw[8]={x.special_native_arg1_expression,x.special_native_arg2_expression,x.special_native_arg3_expression,x.special_native_arg4_expression,x.special_native_arg5_expression,x.special_native_arg6_expression,x.special_native_arg7_expression,x.special_native_arg8_expression};
                for(int si=0;si<x.special_native_arg_count;si++){String err;_special_native_arg_expression(p,raw[si],err);if(!err.is_empty()){r_error=err+" in "+e.id;return false;}}
            }
            if (x.type == "map_object_destroy" || x.type == "map_object_destroy2" || x.type == "map_object_destroy3" || x.type == "map_object_destroy4" || x.type == "map_object_invincible") { if (x.map_object_target_mode=="native_shape") { if(x.target_ref.strip_edges().is_empty()){ r_error="Native MapObject action requires a shape name: "+e.id; return false; } } else if (x.map_object_target_mode=="map_reference") { if(_find_map_object_reference_index(p,x.target_ref)<0){ r_error="Map-object action references unknown map object reference: "+e.id+" -> "+x.target_ref; return false; } } else { r_error="Unsupported MapObject target mode: "+e.id; return false; } if(x.type=="map_object_destroy4" && !_valid_scalar_expression(x.map_object_destroy_flags)){ r_error="MapObjectDestroy4 flags must be a safe scalar expression: "+e.id; return false; } }
            if ((x.type == "map_object_destroy4_group" || x.type == "map_object_invincible_group") && x.map_object_group_name.strip_edges().is_empty()) { r_error = "Map-object group action requires a non-empty native area-group name: " + e.id; return false; }
            if (x.type == "map_object_destroy4_group" && x.map_object_destroy_flags != "0" && x.map_object_destroy_flags != "2" && x.map_object_destroy_flags != "4" && x.map_object_destroy_flags != "MOD4_FLAG_IGNORE_SMALL" && x.map_object_destroy_flags != "MOD4_FLAG_IGNORE_BUILDING") { r_error = "MapObjectDestroy4_Group flags must be 0/2/4 or a proven MOD4 flag constant: " + e.id; return false; }
            if (x.type == "wait_ai_move_end" && x.navigation_ai_call_style != "receiver" && x.navigation_ai_call_style != "global") { r_error = "WaitAiMoveEnd call style must be receiver or global: " + e.id; return false; }
            if ((x.type == "set_ai_route" || x.type == "set_ai_route_navigate" || x.type == "set_ai_route_delete_when_done" || x.type == "set_ai_move_speed" || x.type == "wait_ai_move_end" || x.type == "set_ai_path" || x.type == "set_ai_auto_follow" || x.type == "set_ai_chase_leader" || x.type == "fix_ai_position" || x.type == "set_ai_navmesh_cost_modifier_enable" || x.type == "set_ai_navmesh_straight_mode" || x.type == "set_accept_encount" || x.type == "set_encount_report_radius" || x.type == "vehicle_set_ai_attack" || x.type == "vehicle_set_ai_tactics_mode" || x.type == "set_object_invincible" || x.type == "follower_objects_set_durability" || x.type == "set_object_durability" || x.type == "set_object_durability_min" || x.type == "set_ignore_damage_event" || x.type == "set_encount" || x.type == "set_team" || x.type == "object_action" || x.type == "delete_object" || x.type == "object_suicide" || x.type == "talk_single" || x.type == "talk_followers" || x.type == "appeal_animation" || x.type == "appeal_animation_loop" || x.type == "appeal_animation_end" || x.type == "set_character_random_talk" || x.type == "set_ai_formation_radius" || x.type == "clear_ai_direction" || x.type == "set_ai_encount_route_cancel" || x.type == "set_human_control_mask" || x.type == "enable_human_explosion_down" || x.type == "set_object_position" || x.type == "set_ai_direction_point" || x.type == "look_camera_to_object")) {
                String target_error; _object_target_expression(p,x.target_ref,target_error,"AI/object action target"); if(!target_error.is_empty()){r_error=target_error+" in "+e.id;return false;}
            }
            if (x.type == "player_cancel_subweapon" && (x.primary_object_ref_mode != "player_object" || x.primary_player_index < 0)) { r_error="Player_CancelSubWeapon requires a valid player object reference: "+e.id; return false; }
            if (x.type == "set_ai_follow" || x.type == "set_ai_direction_object") { const auto mode_ok=[](const String &m){ return m=="entity" || m=="player_object" || m=="player_object_id"; }; if (!mode_ok(x.primary_object_ref_mode) || !mode_ok(x.secondary_object_ref_mode) || x.primary_player_index<0 || x.secondary_player_index<0) { r_error="AI/object action has invalid object reference mode/index: "+e.id; return false; } if (x.primary_object_ref_mode=="entity") { int en=_find_entity_index(p,x.target_ref); if(en<0 || !_entity_has_handle(p.entities[en].type)){ r_error="AI/object action requires primary handle-producing entity: "+e.id+" -> "+x.target_ref; return false; } } if (x.secondary_object_ref_mode=="entity") { int en2=_find_entity_index(p,x.entity_ref); if(en2<0 || !_entity_has_handle(p.entities[en2].type)){ r_error="AI/object action requires secondary handle-producing entity: "+e.id+" -> "+x.entity_ref; return false; } } }
            if ((x.type == "set_ai_route" || x.type == "set_ai_route_navigate" || x.type == "set_ai_route_delete_when_done") && _find_route_index(p, x.route_ref) < 0) { r_error = "AI route action references unknown route: " + e.id + " -> " + x.route_ref; return false; }
            if (x.type == "set_encount_report_radius" && x.number_value < 0.0f) { r_error = "SetEncountReportRadius cannot use a negative radius: " + e.id; return false; }
            if (x.type == "set_ai_path" && x.text_value.strip_edges().is_empty()) { r_error = "Set AI Path requires a non-empty navigation path name: " + e.id; return false; }
            if (x.type == "bgm" && x.text_value.strip_edges().is_empty()) { r_error = "BGM action requires a non-empty BGM id: " + e.id; return false; }
            if ((x.type == "bgm2" || x.type == "crossfade_bgm") && x.text_value.strip_edges().is_empty()) { r_error = "BGM presentation action requires a non-empty BGM id: " + e.id; return false; }
            if ((x.type == "stop_bgm" || x.type == "crossfade_bgm" || x.type == "bgm2") && x.number_value < 0.0f) { r_error = "BGM fade/time cannot be negative: " + e.id; return false; }
            if (x.type == "bgm2" && x.number_value2 < 0.0f) { r_error = "Bgm2 start offset cannot be negative: " + e.id; return false; }
            if ((x.type == "voice" || x.type == "dialog_message" || x.type == "dialog_notification") && x.text_value.strip_edges().is_empty()) { r_error = "Voice/dialog action requires non-empty text/key: " + e.id; return false; }
            if ((x.type == "talk_single" || x.type == "talk_single_soldier" || x.type == "talk_followers" || x.type == "talk_enemies") && (x.text_value.strip_edges().is_empty() || x.text_value2.strip_edges().is_empty() || x.number_value < 0.0f)) { r_error = "Talk action requires voice key, animation and non-negative delay: " + e.id; return false; }
            if ((x.type == "talk_single_soldier" || x.type == "talk_followers" || x.type == "talk_enemies") && x.int_value < 0) { r_error = "Talk soldier/count index cannot be negative: " + e.id; return false; }
            if ((x.type == "talk_followers" || x.type == "talk_enemies") && x.number_value2 < 0.0f) { r_error = "Talk spread cannot be negative: " + e.id; return false; }
            if ((x.type == "appeal_animation" || x.type == "appeal_animation_loop") && x.text_value.strip_edges().is_empty()) { r_error = "Appeal animation action requires animation id: " + e.id; return false; }
            if (x.type == "set_mission_level" && x.int_value < 0) { r_error = "Mission level cannot be negative: " + e.id; return false; }
            if ((x.type == "set_player_control_mask" || x.type == "wait_player_event") && x.int_value < 0) { r_error = "Player index cannot be negative: " + e.id; return false; }
            if (x.type == "set_player_control_mask" && x.int_value2 < 0) { r_error = "Player control mask cannot be negative: " + e.id; return false; }
            if (x.type == "wait_player_event" && (x.int_value2 < 0 || x.number_value < 0.0f)) { r_error = "WaitPlayerEvent requires non-negative event id and timeout: " + e.id; return false; }
            if ((x.type == "radio_voice" || x.type == "play_se") && x.text_value.strip_edges().is_empty()) { r_error = "Common audio action requires non-empty sound/voice id: " + e.id; return false; }
            if (x.type == "radio_voice" && x.number_value < 0.0f) { r_error = "RadioVoice delay cannot be negative: " + e.id; return false; }
            if (x.type == "scene_effect_fade" && (x.number_value < 0.0f || x.number_value2 < 0.0f)) { r_error = "Scene fade weight/duration cannot be negative: " + e.id; return false; }
            if (x.type == "merman_fog_scene") { if (x.int_value!=1 && x.int_value!=3 && x.int_value!=4) { r_error="Merman_FogScene requires arity 1,3,4: "+e.id; return false; } if (!_valid_scalar_expression(x.weather_arg1_expression) || (x.int_value>=3 && (!_valid_scalar_expression(x.weather_arg2_expression) || !_valid_scalar_expression(x.weather_arg3_expression))) || (x.int_value==4 && !_valid_scalar_expression(x.weather_arg4_expression))) { r_error="Merman_FogScene requires safe scalar expressions: "+e.id; return false; } }
            if (x.type == "merman_fog_revert" && (!_valid_scalar_expression(x.weather_arg1_expression) || !_valid_scalar_expression(x.weather_arg2_expression))) { r_error="Merman_FogRevert requires safe scalar expressions: "+e.id; return false; }
            if ((x.type == "set_alternate_history_sky" || x.type == "set_alternate_history_sky2") && !_valid_scalar_expression(x.weather_arg1_expression)) { r_error="Alternate-history sky helper requires safe fade expression: "+e.id; return false; }
            if (x.type == "scene_effect_weather") {
                const int need = EDF6MissionWeatherPolicy::arity(x.weather_function);
                if (!need) { r_error="Unsupported native weather function: "+e.id; return false; }
                const String args[6]={x.weather_arg1_expression,x.weather_arg2_expression,x.weather_arg3_expression,x.weather_arg4_expression,x.weather_arg5_expression,x.weather_arg6_expression};
                for (int wi=0; wi<need; wi++) if (!_valid_scalar_expression(args[wi])) { r_error="Native weather requires safe scalar expressions: "+e.id; return false; }
            }
            if ((x.type == "set_ai_formation_radius" || x.type == "set_ai_direction_object") && x.number_value < 0.0f) { r_error = "AI radius/direction distance cannot be negative: " + e.id; return false; }
            if (x.type == "set_human_control_mask" && x.int_value < 0) { r_error = "Human control mask cannot be negative: " + e.id; return false; }
            if ((x.type == "look_camera_to_area" || x.type == "look_camera_to_area_infinit") && x.camera_area_ref.strip_edges().is_empty()) { r_error="Area camera requires a non-empty area name: "+e.id; return false; }
            if (x.type == "look_camera_to_area" && !_valid_scalar_expression(x.camera_duration_expression)) { r_error="Area camera requires safe duration expression: "+e.id; return false; }
            if (x.type == "look_camera_to_object_infinit") { const String ca[5]={x.camera_object_expression,x.camera_arg2_expression,x.camera_arg3_expression,x.camera_arg4_expression,x.camera_arg5_expression}; if (!_valid_assignment_expression(ca[0])) { r_error="Persistent object camera requires safe object expression: "+e.id; return false; } for(int ci=1;ci<5;ci++) if(!_valid_scalar_expression(ca[ci])) { r_error="Persistent object camera requires safe scalar expressions: "+e.id; return false; } }
            if (x.type == "set_player_camera_type" && !_valid_scalar_expression(x.camera_type_expression)) { r_error="Player camera type requires safe expression: "+e.id; return false; }
            if ((x.type == "set_object_position" || x.type == "set_ai_direction_point") && x.text_value.strip_edges().is_empty()) { r_error = "RMPA point action requires a non-empty point name: " + e.id; return false; }
            if (x.type == "set_ai_direction_point" && x.number_value < 0.0f) { r_error = "AI point-direction distance cannot be negative: " + e.id; return false; }
            if (x.type == "event_se" && (x.text_value.strip_edges().is_empty() || x.text_value2.strip_edges().is_empty())) { r_error = "EventSe requires spawn/point and sound ids: " + e.id; return false; }
            if ((x.type == "explosion" || x.type == "quake") && (x.text_value.strip_edges().is_empty() || x.number_value < 0.0f || x.number_value2 < 0.0f)) { r_error = "Explosion/Quake requires point and non-negative size/scale: " + e.id; return false; }
            if (x.type == "look_camera_to_object" && (x.number_value < 0.0f || x.number_value2 < 0.0f || !Math::is_finite(x.vector_value.x) || !Math::is_finite(x.vector_value.y) || !Math::is_finite(x.vector_value.z))) { r_error = "Camera look action requires finite offset and non-negative distance/time: " + e.id; return false; }
            if ((x.type == "set_flag_on" || x.type == "set_flag_off") && x.flag_name.strip_edges().is_empty()) { r_error = "Flag action has empty flag name in event: " + e.id; return false; }
        }
    }
    Vector<String> flag_names;
    Vector<String> flag_symbols;
    for (int i = 0; i < p.events.size(); i++) {
        for (int f = 0; f < p.events[i].factors.size(); f++) {
            const auto &x = p.events[i].factors[f];
            if (x.type != "flag_on" && x.type != "flag_off") continue;
            const String sym = _flag_symbol(x.flag_name);
            const int existing = flag_symbols.find(sym);
            if (existing >= 0 && flag_names[existing] != x.flag_name) { r_error = "Distinct flag names lower to the same AngelScript symbol: " + flag_names[existing] + " / " + x.flag_name; return false; }
            if (existing < 0) { flag_symbols.push_back(sym); flag_names.push_back(x.flag_name); }
        }
        for (int r = 0; r < p.events[i].registrations.size(); r++) {
            for (int f = 0; f < p.events[i].registrations[r].factors.size(); f++) {
                const auto &x = p.events[i].registrations[r].factors[f];
                if (x.type != "flag_on" && x.type != "flag_off") continue;
                const String sym = _flag_symbol(x.flag_name);
                const int existing = flag_symbols.find(sym);
                if (existing >= 0 && flag_names[existing] != x.flag_name) { r_error = "Distinct flag names lower to the same AngelScript symbol: " + flag_names[existing] + " / " + x.flag_name; return false; }
                if (existing < 0) { flag_symbols.push_back(sym); flag_names.push_back(x.flag_name); }
            }
        }
        for (int a = 0; a < p.events[i].actions.size(); a++) {
            const auto &x = p.events[i].actions[a];
            if (x.type != "set_flag_on" && x.type != "set_flag_off") continue;
            const String sym = _flag_symbol(x.flag_name);
            const int existing = flag_symbols.find(sym);
            if (existing >= 0 && flag_names[existing] != x.flag_name) { r_error = "Distinct flag names lower to the same AngelScript symbol: " + flag_names[existing] + " / " + x.flag_name; return false; }
            if (existing < 0) { flag_symbols.push_back(sym); flag_names.push_back(x.flag_name); }
        }
    }
    // Multiple registrations are source-proven independent trigger transactions.
    // A once target therefore implements OR fan-in (first eligible registration wins),
    // repeat executes on every invocation, and nth executes on invocation N.  This is
    // not an implicit AND across factor sets on different registrations.
    // Cycles are valid once re-entry is made explicit through the target event's
    // repeat/nth invocation policy.  Reachability remains mandatory and is
    // checked independently of DAG topology.
    Vector<uint8_t> reachable; reachable.resize(p.events.size()); for (int i = 0; i < reachable.size(); i++) reachable.write[i] = 0;
    Vector<int> stack; stack.push_back(start); int seen = 0;
    while (!stack.is_empty()) {
        const int i = stack[stack.size() - 1]; stack.resize(stack.size() - 1);
        if (reachable[i]) continue;
        reachable.write[i] = 1; seen++;
        for (int n = 0; n < p.events[i].registrations.size(); n++) { const int k = _find_event_index(p, p.events[i].registrations[n].target_event_id); if (k >= 0 && !reachable[k]) stack.push_back(k); }
    }
    for (int i = 0; i < p.events.size(); i++) {
        if (p.events[i].event_type == "helper_function" && !reachable[i]) { reachable.write[i] = 1; seen++; }
    }
    if (seen != p.events.size()) { r_error = "The generated event graph contains one or more events unreachable from mission start."; return false; }
    Vector<String> persistent_names;
    Vector<String> persistent_types;
    Vector<String> controller_state_ids;
    for (int ei = 0; ei < p.events.size(); ei++) {
        for (int ai = 0; ai < p.events[ei].actions.size(); ai++) {
            const ActionIR &a = p.events[ei].actions[ai];
            if (a.type == "flying_generator_tick") { const String cid=a.controller_state_id.strip_edges(); if(controller_state_ids.find(cid)>=0){r_error="Duplicate recurring controller state id: "+cid;return false;} controller_state_ids.push_back(cid); }
            if (a.type != "persistent_variable" && a.type != "persistent_array") continue;
            const String name = a.assignment_target.strip_edges();
            if (persistent_names.find(name) >= 0) { r_error = "Duplicate persistent mission variable: " + name; return false; }
            persistent_names.push_back(name);
            persistent_types.push_back(a.assignment_declaration_type.strip_edges());
        }
    }
    for (int ei = 0; ei < p.events.size(); ei++) {
        for (int ai = 0; ai < p.events[ei].actions.size(); ai++) {
            const ActionIR &a = p.events[ei].actions[ai];
            if (a.type == "carrier_respawn_tick" && !a.controller_enable_variable.strip_edges().is_empty()) {
                const int bi=persistent_names.find(a.controller_enable_variable.strip_edges());
                if(bi<0 || persistent_types[bi]!="bool"){r_error="Carrier respawn enable variable must be a declared persistent bool: "+a.controller_enable_variable;return false;}
            }
            if (a.type != "capture_parts_count") continue;
            const int vi = persistent_names.find(a.assignment_target.strip_edges());
            if (vi < 0) { r_error = "GetPartsObjectCount capture target is not a declared persistent variable: " + a.assignment_target; return false; }
            if (persistent_types[vi] != "int" && persistent_types[vi] != "uint") { r_error = "GetPartsObjectCount capture target must be persistent int/uint: " + a.assignment_target; return false; }
        }
    }
    return true;
}

String EDF6MissionCompiler::build_ac(const ProjectIR &p, String &r_error) {
    if (!validate(p, r_error)) return String();
    const int start = _find_event_index(p, p.start_event_id);
    Vector<int> slot; slot.resize(p.events.size()); for (int i = 0; i < slot.size(); i++) slot.write[i] = -1; int next_slot = 1;
    int event_count = 0;
    for (int i = 0; i < p.events.size(); i++) {
        if (p.events[i].event_type == "helper_function") continue;
        event_count++;
        if (i != start) slot.write[i] = next_slot++;
    }
    Vector<String> flags;
    for (int i = 0; i < p.events.size(); i++) {
        for (int f = 0; f < p.events[i].factors.size(); f++) if ((p.events[i].factors[f].type == "flag_on" || p.events[i].factors[f].type == "flag_off")) _add_unique(flags, p.events[i].factors[f].flag_name);
        for (int r = 0; r < p.events[i].registrations.size(); r++) for (int f = 0; f < p.events[i].registrations[r].factors.size(); f++) if ((p.events[i].registrations[r].factors[f].type == "flag_on" || p.events[i].registrations[r].factors[f].type == "flag_off")) _add_unique(flags, p.events[i].registrations[r].factors[f].flag_name);
        for (int a = 0; a < p.events[i].actions.size(); a++) if ((p.events[i].actions[a].type == "set_flag_on" || p.events[i].actions[a].type == "set_flag_off")) _add_unique(flags, p.events[i].actions[a].flag_name);
    }
    Vector<String> resources;
    for (int i = 0; i < p.entities.size(); i++) { const EntityIR &ent = p.entities[i]; if (ent.type != "mob_path" && ent.type != "parts_object" && ent.resource_path.begins_with("app:/")) _add_unique(resources, ent.resource_path);
        if (ent.generator_profile == "incoming_anchor") _add_unique(resources, ent.generator_enemy_resource); if (ent.secondary_resource_path.begins_with("app:/")) _add_unique(resources, ent.secondary_resource_path); if (ent.type == "transporter" || ent.type == "friend_transporter") { const String rr[] = { ent.special_spawn_primary_resource_expression, ent.special_spawn_secondary_resource_expression, ent.special_spawn_count_expression }; for (const String &raw : rr) { const String q = raw.strip_edges(); if (_quoted_string_expression(q)) { const String u = q.substr(1, q.length()-2); if (u.begins_with("app:/")) _add_unique(resources, u); } } } }
    Vector<String> object_groups;
    for (int i = 0; i < p.events.size(); i++) {
        for (int f = 0; f < p.events[i].factors.size(); f++) if (!p.events[i].factors[f].group_ref.strip_edges().is_empty()) _add_unique(object_groups, p.events[i].factors[f].group_ref);
        for (int r = 0; r < p.events[i].registrations.size(); r++) for (int f = 0; f < p.events[i].registrations[r].factors.size(); f++) if (!p.events[i].registrations[r].factors[f].group_ref.strip_edges().is_empty()) _add_unique(object_groups, p.events[i].registrations[r].factors[f].group_ref);
        for (int a = 0; a < p.events[i].actions.size(); a++) {
            const ActionIR &x = p.events[i].actions[a];
            if (!x.object_group_ref.strip_edges().is_empty()) _add_unique(object_groups, x.object_group_ref);
            if ((x.type == "set_enemy_generator" || x.type == "set_instant_enemy_generator" || x.type == "instant_generate_enemy_area") && !x.generator_resource_path.strip_edges().is_empty()) _add_unique(resources, x.generator_resource_path); if (x.type == "instant_generate_enemy_area" && x.generator_area_function == "InstantGenerateEnemy_AreaEX" && x.generator_area_ex_resource_path.begins_with("app:/")) _add_unique(resources, x.generator_area_ex_resource_path);
            if ((x.type == "airstrike_object" || x.type == "airstrike_point") && !x.airstrike_resource_path.strip_edges().is_empty()) _add_unique(resources, x.airstrike_resource_path);
            if (x.type == "ui_create" && x.ui_create_function == "CreateUI_File" && x.ui_name.begins_with("app:/")) _add_unique(resources, x.ui_name);
            if (x.type == "carrier_respawn_tick") _add_unique(resources, "app:/object/e508_carrier.sgo");
            if (x.type == "timeship_flying_loop_tick") _add_unique(resources, "app:/object/e611_timeship_light.sgo");
            if (x.type == "flying_generator_tick") _add_unique(resources, "app:/object/e505_generator.sgo");
            if (x.type == "create_event_object" && x.event_object_resource_path.begins_with("app:/")) _add_unique(resources, x.event_object_resource_path);
            if (x.type == "compound_helper_call") {
                if((x.special_native_function=="DeleteArm" || x.special_native_function=="AdjustArmDurability") && !x.special_native_arg1_expression.strip_edges().is_empty()) _add_unique(object_groups,x.special_native_arg1_expression.strip_edges());
                if(x.special_native_function=="CreateNanoEgg"){_add_unique(resources,"app:/object/e663_spider_egg_sac_small.sgo");_add_unique(resources,"app:/object/e651_spider01.sgo");}
                else if(x.special_native_function=="TimeshipIncoming") _add_unique(resources,"app:/object/e611_timeship_full_light.sgo");
                else if(x.special_native_function=="AnkerIncoming" || x.special_native_function=="AnkerIncomingConfigured") _add_unique(resources,"app:/object/e505_generator.sgo");
                const String raw[8]={x.special_native_arg1_expression,x.special_native_arg2_expression,x.special_native_arg3_expression,x.special_native_arg4_expression,x.special_native_arg5_expression,x.special_native_arg6_expression,x.special_native_arg7_expression,x.special_native_arg8_expression};
                for(int si=0;si<x.special_native_arg_count;si++){const String q=raw[si].strip_edges();if(_quoted_string_expression(q)){const String u=q.substr(1,q.length()-2);if(u.begins_with("app:/"))_add_unique(resources,u);}}
            }
            if (x.type == "special_native_call" || x.type == "special_native_object_return" || x.type == "special_native_group_return") {
                const String raw[8]={x.special_native_arg1_expression,x.special_native_arg2_expression,x.special_native_arg3_expression,x.special_native_arg4_expression,x.special_native_arg5_expression,x.special_native_arg6_expression,x.special_native_arg7_expression,x.special_native_arg8_expression};
                for(int si=0;si<x.special_native_arg_count;si++){const String q=raw[si].strip_edges();if(_quoted_string_expression(q)){const String u=q.substr(1,q.length()-2);if(u.begins_with("app:/"))_add_unique(resources,u);}}
            }
        }
    }
    String out;
    out += "// EDF6 Mission Studio R36R39 - Edge-owned Event Registration Core\n// Generated from EDF6_MISSION_PROJECT_V2. EDF6-native authoring; no EDF5 input is required.\n\n#include \"app:/Mission/AsCommon.h\"\n\nTalkers g_soldiers;\n\n";
    out += "class __EventData {\n    uint m_counter = 0;\n    bool m_is_break = false;\n    bool m_is_pass = false;\n    internal_SyncCounter m_game_thread_sync;\n    internal_SyncCounter m_voice_thread_sync;\n    Mutex m_mutex;\n};\n\n";
    for (int i = 0; i <= event_count - 1; i++) out += "__EventData " + _event_slot(i) + "_data;\n";
    out += "\nconst uint __END_SYNC = 0x7fffffff;\n";
    for (int ei = 0; ei < p.events.size(); ei++) {
        for (int ai = 0; ai < p.events[ei].actions.size(); ai++) {
            const ActionIR &a = p.events[ei].actions[ai];
            if (a.type == "persistent_variable") {
                out += a.assignment_declaration_type.strip_edges() + " " + a.assignment_target.strip_edges() + " = " + a.assignment_expression.strip_edges() + ";\n";
            } else if (a.type == "persistent_array") {
                const String dt = a.assignment_declaration_type.strip_edges();
                const String nm = a.assignment_target.strip_edges();
                const String init = a.assignment_expression.strip_edges();
                if (!init.is_empty()) out += dt + "[] " + nm + " = " + init + ";\n";
                else if (a.int_value > 0) out += dt + "[] " + nm + "(" + itos(a.int_value) + ");\n";
                else out += dt + "[] " + nm + ";\n";
            }
        }
    }
    for (int ei = 0; ei < p.events.size(); ei++) {
        for (int ai = 0; ai < p.events[ei].actions.size(); ai++) {
            const ActionIR &a=p.events[ei].actions[ai]; if(a.type!="flying_generator_tick") continue;
            out += "int " + _controller_state_var(a,"create") + " = " + a.controller_create_interval_expression.strip_edges() + ";\n";
            out += "int " + _controller_state_var(a,"delete") + " = " + a.controller_delete_interval_expression.strip_edges() + ";\n";
            out += "Object " + _controller_state_var(a,"object") + ";\n";
        }
    }
    if (!flags.is_empty()) { out += "\nenum Flag {\n"; for (int i = 0; i < flags.size(); i++) out += "    " + _flag_symbol(flags[i]) + " = " + itos(i) + (i + 1 < flags.size() ? "," : "") + "\n"; out += "};\n"; }
    for (int i = 0; i < p.entities.size(); i++) { if (p.entities[i].type == "story_message_window") out += "StoryMessageWindow @" + _entity_var(i) + ";\n"; else if (_entity_has_handle(p.entities[i].type) && p.entities[i].type != "story_handle") out += "Object " + _entity_var(i) + ";\n"; else if (p.entities[i].type == "ui_handle") out += "UI " + _entity_var(i) + ";\n"; }
    for (int i = 0; i < object_groups.size(); i++) out += "ObjectGroup " + _object_group_var(object_groups[i]) + ";\n";
    out += "\nvoid Main()\n{\n    if( IsBoolState(0,::__0000_data.m_is_break,::__0000_data.m_is_break) ) return;\n    ::__0000_data.m_counter++;\n    const uint32 MAX_EVENT_ID = " + itos(event_count - 1) + ";\n    internal_Initialize(MAX_EVENT_ID);\n    internal_GetEventState(0).SetName(" + _q(p.events[start].display_name) + ");\n";
    for (int i = 0; i < p.events.size(); i++) if (i != start && p.events[i].event_type != "helper_function") out += "    internal_GetEventState(" + itos(slot[i]) + ").SetName(" + _q(p.events[i].display_name) + ");\n";
    Vector<int> event_control_sync_slots;
    for (int i = 0; i < p.events.size(); i++) {
        for (int a = 0; a < p.events[i].actions.size(); a++) {
            const ActionIR &control = p.events[i].actions[a];
            if (control.type != "event_control" || !control.parent_statement_id.is_empty()) continue;
            const int ti = _find_event_index(p, control.target_ref);
            if (ti >= 0 && slot[ti] > 0 && event_control_sync_slots.find(slot[ti]) < 0) event_control_sync_slots.push_back(slot[ti]);
        }
    }
    for (int i = 0; i < event_control_sync_slots.size(); i++) out += "    internal_SyncStateEnable(" + itos(event_control_sync_slots[i]) + ");\n";
    out += "    Mutex_LockObject@ __internal_thread_lock = ::__0000_data.m_mutex.Lock();\n    internal_InitEventThread(0, ::__0000_data.m_counter, \"Main\", " + _q(p.events[start].display_name) + ");\n\n";
    const String map_path = "app:/Map/" + p.map_family + ".mac";
    out += "    BeginLoading();\n    PreloadMap(" + _q(map_path) + ", " + _q(p.weather) + ", -1);\n    Preload(\"app:/ui/UiResourceGroup_InMission.sgo\", -1);\n    Preload(\"app:/ui/UiResourceGroup_MissionCleared.sgo\", -1);\n    Preload(\"app:/ui/UiResourceGroup_MissionFailed.sgo\", -1);\n";
    for (int i = 0; i < resources.size(); i++) out += "    Preload(" + _q(resources[i]) + ", -1);\n";
    out += "    PreloadPlayerResource();\n    WaitPreload();\n    Online_WaitStart();\n    EndLoading();\n\n    WaitVoice();\n    g_soldiers = GetTalkers();\n    ::__0000_data.m_game_thread_sync.Reset();\n    ::__0000_data.m_voice_thread_sync.Reset();\n    ::internal_CreateThread(\"__0000_voice_event\");\n    Main_usercode();\n    ::__0000_data.m_game_thread_sync.Update(__END_SYNC);\n    ::__0000_data.m_voice_thread_sync.Wait(__END_SYNC);\n}\n\n";
    out += "void Main_usercode()\n{\n    if( IsBoolState(0,::__0000_data.m_is_pass,::__0000_data.m_is_pass) == false){\n        Map(" + _q(map_path) + ", " + _q(p.weather) + ");\n        " + p.player_create_function + "(" + _q(p.player_spawn_name) + ");\n";
    _emit_statement_tree(p, p.events[start].actions, String(), 2, out, r_error); if (!r_error.is_empty()) return String();
    out += "    }\n";
    for (int n = 0; n < p.events[start].registrations.size(); n++) { _append_registration(out, p, p.events[start].registrations[n], slot, "    ", r_error); if (!r_error.is_empty()) return String(); }
    out += "    ::__0000_data.m_game_thread_sync.Update(__END_SYNC);\n    ::__0000_data.m_voice_thread_sync.Wait(__END_SYNC);\n}\n\nvoid __0000_voice_event()\n{\n    ::__0000_data.m_voice_thread_sync.Update(__END_SYNC);\n    ::__0000_data.m_game_thread_sync.Wait(__END_SYNC);\n}\n\n";
    for (int i = 0; i < p.events.size(); i++) {
        if (i == start || p.events[i].event_type == "helper_function") continue; const int s = slot[i]; const String sn = _event_slot(s); const String dn = p.events[i].display_name;
        bool is_end = false; for (int a = 0; a < p.events[i].actions.size(); a++) if (p.events[i].actions[a].parent_statement_id.is_empty() && (p.events[i].actions[a].type == "mission_clear" || p.events[i].actions[a].type == "mission_escape_clear")) is_end = true;
        out += "void " + sn + "_game_event()\n{\n    if( IsBoolState(" + itos(s) + ",::" + sn + "_data.m_is_break,::" + sn + "_data.m_is_break) ) return;\n";
        for (int a = 0; a < p.events[i].actions.size(); a++) {
            const ActionIR &control = p.events[i].actions[a];
            if (control.type != "event_control" || !control.parent_statement_id.is_empty()) continue;
            const int ti = _find_event_index(p, control.target_ref);
            const int ts = ti >= 0 ? slot[ti] : -1;
            if (ts > 0) out += "    SetBoolState(" + itos(ts) + ",::" + _event_slot(ts) + "_data.m_is_" + control.text_value + ",true);\n";
        }
        out += "    ::" + sn + "_data.m_counter++;\n";
        if (p.events[i].invocation_mode == "once") out += "    if( ::" + sn + "_data.m_counter != 1 ) return;\n";
        else if (p.events[i].invocation_mode == "nth") out += "    if( ::" + sn + "_data.m_counter != " + itos(p.events[i].invocation_threshold) + " ) return;\n";
        // repeat intentionally has no threshold guard: this matches the R37
        // source counter scaffold with ENABLED=0.
        if (is_end) out += "    if( internal_BeginFinishing() == false ) return;\n";
        out += "    Mutex_LockObject@ __internal_thread_lock = ::" + sn + "_data.m_mutex.Lock();\n    internal_InitEventThread(" + itos(s) + ", ::" + sn + "_data.m_counter, " + _q(sn + "_game_event") + ", " + _q(dn) + ");\n";
        if (p.events[i].event_type == "sync") {
            out += "    WaitVoice();\n    g_soldiers = GetTalkers();\n    ::" + sn + "_data.m_game_thread_sync.Reset();\n    ::" + sn + "_data.m_voice_thread_sync.Reset();\n    ::internal_CreateThread(" + _q(sn + "_voice_event") + ");\n";
        }
        out += "    " + sn + "_game_event_usercode();\n";
        if (p.events[i].event_type == "sync") {
            out += "    ::" + sn + "_data.m_game_thread_sync.Update(__END_SYNC);\n    ::" + sn + "_data.m_voice_thread_sync.Wait(__END_SYNC);\n";
        }
        if (is_end) out += "    while(true) sys_Yield();\n";
        out += "}\n\nvoid " + sn + "_game_event_usercode()\n{\n    if( IsBoolState(" + itos(s) + ",::" + sn + "_data.m_is_pass,::" + sn + "_data.m_is_pass) == false){\n";
        _emit_statement_tree(p, p.events[i].actions, String(), 2, out, r_error); if (!r_error.is_empty()) return String();
        out += "    }\n";
        for (int n = 0; n < p.events[i].registrations.size(); n++) { _append_registration(out, p, p.events[i].registrations[n], slot, "    ", r_error); if (!r_error.is_empty()) return String(); }
        if (p.events[i].event_type == "sync") out += "    ::" + sn + "_data.m_game_thread_sync.Update(__END_SYNC);\n    ::" + sn + "_data.m_voice_thread_sync.Wait(__END_SYNC);\n";
        out += "}\n\n";
        out += "void " + sn + "_voice_event()\n{\n    ::" + sn + "_data.m_voice_thread_sync.Update(__END_SYNC);\n    ::" + sn + "_data.m_game_thread_sync.Wait(__END_SYNC);\n}\n\n";
    }
    for (int i = 0; i < p.events.size(); i++) {
        const EventIR &hf = p.events[i];
        if (hf.event_type != "helper_function") continue;
        const String rt = hf.function_return_type.strip_edges().is_empty() ? String("void") : hf.function_return_type.strip_edges();
        out += rt + " " + hf.id + "(" + hf.function_parameters.strip_edges() + ")\n{\n";
        _emit_statement_tree(p, hf.actions, String(), 1, out, r_error);
        if (!r_error.is_empty()) return String();
        out += "}\n\n";
    }
    return out;
}

Vector<uint8_t> EDF6MissionCompiler::build_rmpa(const ProjectIR &p, String &r_error) {
    if (!validate(p, r_error)) {
        return Vector<uint8_t>();
    }

    // R36R40: Generated and Imported Structural Rebuild share the exact same
    // independently recovered EDF6 MISSION.RMPA target-profile writer.  This
    // function only lowers generated Mission Studio IR into that wire model.
    EDF6MissionRMPAFormat::Model model;
    uint32_t gid = 1;

    Vector<int> route_bases;
    for (int ri = 0; ri < p.routes.size(); ri++) {
        EDF6MissionRMPAFormat::RouteGroup route;
        route.name = p.routes[ri].name;
        route_bases.push_back(model.waypoints.size());
        for (int j = 0; j < p.routes[ri].points.size(); j++) {
            EDF6MissionRMPAFormat::Waypoint waypoint;
            waypoint.gid = gid++;
            waypoint.name = j == 0 ? _first_point_name(p.routes[ri]) : p.routes[ri].points[j].name;
            waypoint.position = p.routes[ri].points[j].position;
            waypoint.width = p.routes[ri].points[j].width;
            const int global_index = model.waypoints.size();
            model.waypoints.push_back(waypoint);
            route.members.push_back(global_index);
        }
        model.route_groups.push_back(route);
    }
    // Resolve Explicit topology only after every route has a global waypoint index,
    // allowing native cross-route edges without flattening route-group membership.
    for (int ri = 0; ri < p.routes.size(); ri++) {
        const int base = route_bases[ri];
        if (p.routes[ri].topology_mode == "explicit") {
            for (int j = 0; j < p.routes[ri].points.size(); j++) {
                Vector<int> seen_targets;
                for (int k = 0; k < p.routes[ri].points[j].next_point_ids.size(); k++) {
                    int target_route = -1, target_point = -1; String target_reason;
                    const String target = p.routes[ri].points[j].next_point_ids[k];
                    if (!_resolve_explicit_route_target(p, ri, target, target_route, target_point, target_reason)) {
                        r_error = "Explicit route topology resolution failed for '" + p.routes[ri].id + "' -> '" + target + "' (" + target_reason + ")";
                        return Vector<uint8_t>();
                    }
                    const int global_target = route_bases[target_route] + target_point;
                    if (seen_targets.find(global_target) < 0) {
                        model.waypoints.write[base + j].next_global.push_back(global_target);
                        seen_targets.push_back(global_target);
                    }
                }
            }
        } else {
            // Generated legacy/source topology remains linear by child order.
            for (int j = 0; j + 1 < p.routes[ri].points.size(); j++) model.waypoints.write[base + j].next_global.push_back(base + j + 1);
        }
    }

    auto find_or_add_shape_group = [&](const String &p_group_name) -> int {
        const String group_name = p_group_name.strip_edges().is_empty() ? String("Mission Studio Areas") : p_group_name;
        for (int gi = 0; gi < model.shape_groups.size(); gi++) {
            if (model.shape_groups[gi].name == group_name) return gi;
        }
        EDF6MissionRMPAFormat::ShapeGroup group;
        group.name = group_name;
        model.shape_groups.push_back(group);
        return model.shape_groups.size() - 1;
    };
    for (int i = 0; i < p.areas.size(); i++) {
        EDF6MissionRMPAFormat::Shape shape;
        shape.type = p.areas[i].shape_type;
        shape.name = p.areas[i].name;
        shape.gid = gid++;
        shape.metadata_count = p.areas[i].metadata_count;
        shape.payload = EDF6MissionRMPAFormat::make_shape_payload(
                p.areas[i].position, p.areas[i].box_size, p.areas[i].rectangle_angle,
                p.areas[i].diameter, p.areas[i].height);
        const int group_index = find_or_add_shape_group(p.areas[i].group_name);
        model.shape_groups.write[group_index].rows.push_back(shape);
    }
    for (int i = 0; i < p.map_object_references.size(); i++) {
        EDF6MissionRMPAFormat::Shape shape;
        shape.type = p.map_object_references[i].shape_type;
        shape.name = p.map_object_references[i].name;
        shape.gid = gid++;
        shape.metadata_count = p.map_object_references[i].metadata_count;
        shape.payload = EDF6MissionRMPAFormat::make_shape_payload(
                p.map_object_references[i].position, p.map_object_references[i].box_size,
                p.map_object_references[i].rectangle_angle, p.map_object_references[i].diameter,
                p.map_object_references[i].height);
        const int group_index = find_or_add_shape_group(p.map_object_references[i].group_name);
        model.shape_groups.write[group_index].rows.push_back(shape);
    }

    auto find_or_add_spawn_group = [&](const String &p_group_name) -> int {
        const String group_name = p_group_name.strip_edges().is_empty() ? String("Mission Studio Spawns") : p_group_name;
        for (int gi = 0; gi < model.spawn_groups.size(); gi++) if (model.spawn_groups[gi].name == group_name) return gi;
        EDF6MissionRMPAFormat::SpawnGroup group; group.name = group_name; model.spawn_groups.push_back(group); return model.spawn_groups.size() - 1;
    };
    auto native_p2 = [&](const Vector3 &p_position, const Vector3 &p_forward, bool p_exact, const Vector3 &p_offset) -> Vector3 {
        if (p_exact) return p_position + p_offset;
        return p_position + p_forward.normalized() * 10.0f;
    };
    EDF6MissionRMPAFormat::Spawn player_spawn;
    player_spawn.name = p.player_spawn_name;
    player_spawn.gid = gid++;
    player_spawn.p1 = p.player_position;
    player_spawn.p2 = native_p2(p.player_position, p.player_forward, p.player_rmpa_use_exact_p2_offset, p.player_rmpa_p2_offset);
    model.spawn_groups.write[find_or_add_spawn_group(p.player_rmpa_group_name)].rows.push_back(player_spawn);
    for (int i = 0; i < p.entities.size(); i++) {
        if (!_entity_needs_spawn_record(p.entities[i].type) || _dynamic_special_spawn_location(p.entities[i])) continue;
        EDF6MissionRMPAFormat::Spawn spawn;
        spawn.name = p.entities[i].name;
        spawn.gid = gid++;
        spawn.p1 = p.entities[i].position;
        spawn.p2 = native_p2(p.entities[i].position, p.entities[i].forward, p.entities[i].rmpa_use_exact_p2_offset, p.entities[i].rmpa_p2_offset);
        model.spawn_groups.write[find_or_add_spawn_group(p.entities[i].rmpa_group_name)].rows.push_back(spawn);
    }
    for (int i = 0; i < p.rmpa_spawn_points.size(); i++) {
        EDF6MissionRMPAFormat::Spawn spawn;
        spawn.name = p.rmpa_spawn_points[i].name;
        spawn.gid = gid++;
        spawn.p1 = p.rmpa_spawn_points[i].position;
        spawn.p2 = native_p2(p.rmpa_spawn_points[i].position, p.rmpa_spawn_points[i].forward, p.rmpa_spawn_points[i].use_exact_p2_offset, p.rmpa_spawn_points[i].p2_offset);
        model.spawn_groups.write[find_or_add_spawn_group(p.rmpa_spawn_points[i].group_name)].rows.push_back(spawn);
    }

    const EDF6MissionRMPAFormat::BuildResult built = EDF6MissionRMPAFormat::build(model);
    if (!built.ok) {
        r_error = built.error;
        return Vector<uint8_t>();
    }
    return built.bytes;
}

String EDF6MissionCompiler::build_project_json(const ProjectIR &p) {
    Dictionary root; root["schema"] = "EDF6_MISSION_PROJECT_V2"; root["authoring"] = "EDF6_NATIVE_COMMON_CORE"; root["mission_id"] = p.mission_id; root["display_title"] = p.display_title; root["display_description"] = p.display_description; root["localized_titles"] = _mission_titles(p); root["localized_descriptions"] = _mission_descriptions(p); root["pack_titles"] = _pack_titles(p); root["thumbnail_source_path"] = p.thumbnail_source_path; root["target_pack"] = p.target_pack; root["target_slot"] = p.target_slot; root["map_family"] = p.map_family; root["weather"] = p.weather; root["start_event_id"] = p.start_event_id;
    Dictionary player; player["name"] = p.player_spawn_name; player["create_function"] = p.player_create_function; player["rmpa_group_name"] = p.player_rmpa_group_name; player["rmpa_use_exact_p2_offset"] = p.player_rmpa_use_exact_p2_offset; player["rmpa_p2_offset"] = _vec3_json(p.player_rmpa_p2_offset); player["position"] = _vec3_json(p.player_position); player["forward"] = _vec3_json(p.player_forward); root["player_start"] = player;
    Array routes; for (int i = 0; i < p.routes.size(); i++) { Dictionary d; d["id"] = p.routes[i].id; d["name"] = p.routes[i].name; d["topology_mode"] = p.routes[i].topology_mode; Array pts; for (int j = 0; j < p.routes[i].points.size(); j++) { Dictionary q; q["id"] = p.routes[i].points[j].id; q["name"] = p.routes[i].points[j].name; q["position"] = _vec3_json(p.routes[i].points[j].position); q["width"] = p.routes[i].points[j].width; q["kind"] = p.routes[i].points[j].kind; Array next_ids; for (int k = 0; k < p.routes[i].points[j].next_point_ids.size(); k++) next_ids.push_back(p.routes[i].points[j].next_point_ids[k]); q["next_point_ids"] = next_ids; pts.push_back(q); } d["points"] = pts; routes.push_back(d); } root["routes"] = routes;
    Array areas; for (int i = 0; i < p.areas.size(); i++) { Dictionary d; d["id"] = p.areas[i].id; d["name"] = p.areas[i].name; d["group_name"] = p.areas[i].group_name; d["metadata_count"] = p.areas[i].metadata_count; d["shape_type"] = p.areas[i].shape_type; d["position"] = _vec3_json(p.areas[i].position); d["box_size"] = _vec3_json(p.areas[i].box_size); d["rectangle_angle"] = p.areas[i].rectangle_angle; d["diameter"] = p.areas[i].diameter; d["height"] = p.areas[i].height; areas.push_back(d); } root["areas"] = areas;
    Array map_refs; for (int i = 0; i < p.map_object_references.size(); i++) { const auto &m = p.map_object_references[i]; Dictionary d; d["id"] = m.id; d["display_name"] = m.display_name; d["map_family"] = m.map_family; d["map_instance_id"] = m.map_instance_id; d["map_asset_id"] = m.map_asset_id; d["map_role"] = m.map_role; d["runtime_asset_name"] = m.runtime_asset_name; d["runtime_stem"] = m.runtime_stem; d["workspace_manifest_sha256"] = m.workspace_manifest_sha256; d["name"] = m.name; d["group_name"] = m.group_name; d["metadata_count"] = m.metadata_count; d["shape_type"] = m.shape_type; d["position"] = _vec3_json(m.position); d["box_size"] = _vec3_json(m.box_size); d["rectangle_angle"] = m.rectangle_angle; d["diameter"] = m.diameter; d["height"] = m.height; d["bound_source_position"] = _vec3_json(m.bound_source_position); d["bound_source_rotation_deg"] = _vec3_json(m.bound_source_rotation_deg); d["bound_source_scale"] = _vec3_json(m.bound_source_scale); d["binding_source"] = m.binding_source; map_refs.push_back(d); } root["map_object_references"] = map_refs;
    Array rmpa_spawns; for (int i = 0; i < p.rmpa_spawn_points.size(); i++) { Dictionary s; s["id"]=p.rmpa_spawn_points[i].id; s["name"]=p.rmpa_spawn_points[i].name; s["group_name"]=p.rmpa_spawn_points[i].group_name; s["position"]=_vec3_json(p.rmpa_spawn_points[i].position); s["forward"]=_vec3_json(p.rmpa_spawn_points[i].forward); s["use_exact_p2_offset"]=p.rmpa_spawn_points[i].use_exact_p2_offset; s["p2_offset"]=_vec3_json(p.rmpa_spawn_points[i].p2_offset); rmpa_spawns.push_back(s); } root["rmpa_spawn_points"] = rmpa_spawns;
    Array entities; for (int i = 0; i < p.entities.size(); i++) { const auto &e = p.entities[i]; Dictionary d; d["id"] = e.id; d["type"] = e.type; d["name"] = e.name; d["rmpa_group_name"] = e.rmpa_group_name; d["rmpa_use_exact_p2_offset"] = e.rmpa_use_exact_p2_offset; d["rmpa_p2_offset"] = _vec3_json(e.rmpa_p2_offset); d["resource"] = e.resource_path; d["secondary_resource"] = e.secondary_resource_path; d["position"] = _vec3_json(e.position); d["forward"] = _vec3_json(e.forward); d["count"] = e.count; d["radius"] = e.radius; d["hp_scale"] = e.hp_scale; d["secondary_hp_scale"] = e.secondary_hp_scale; d["lifetime"] = e.lifetime; d["active"] = e.active; d["area_id"] = e.area_id; d["route_id"] = e.route_id; d["move_speed"] = e.move_speed; d["spawn_delay"] = e.spawn_delay; d["route_distance"] = e.route_distance; d["generator_profile"] = e.generator_profile; d["generator_enemy_resource"] = e.generator_enemy_resource; d["generator_active_slots"] = e.generator_active_slots; d["generator_enemy_level"] = e.generator_enemy_level; d["generator_unit_interval"] = e.generator_unit_interval; d["generator_wave_interval"] = e.generator_wave_interval; d["generator_encountered"] = e.generator_encountered; d["parent_entity_ref"] = e.parent_entity_ref; d["part_group_expression"] = e.part_group_expression; d["part_index_expression"] = e.part_index_expression; d["special_spawn_location_expression"] = e.special_spawn_location_expression; d["special_spawn_radius_expression"] = e.special_spawn_radius_expression; d["special_spawn_primary_resource_expression"] = e.special_spawn_primary_resource_expression; d["special_spawn_primary_level_expression"] = e.special_spawn_primary_level_expression; d["special_spawn_secondary_resource_expression"] = e.special_spawn_secondary_resource_expression; d["special_spawn_count_expression"] = e.special_spawn_count_expression; d["special_spawn_secondary_level_expression"] = e.special_spawn_secondary_level_expression; d["special_spawn_active_expression"] = e.special_spawn_active_expression; d["special_spawn_delay_expression"] = e.special_spawn_delay_expression; d["special_spawn_lifetime_expression"] = e.special_spawn_lifetime_expression; d["special_spawn_native_arg5_expression"] = e.special_spawn_native_arg5_expression; d["story_helper"] = e.story_helper; d["story_handle_expression"] = e.story_handle_expression; entities.push_back(d); } root["entities"] = entities;
    auto factor_json = [](const FactorIR &f) { Dictionary x; x["type"] = f.type; x["seconds"] = f.seconds; x["number_value"] = f.number_value; x["timer_id"] = f.timer_id; x["target_ref"] = f.target_ref; x["area_ref"] = f.area_ref; x["team"] = f.team; x["count"] = f.count; x["flag_name"] = f.flag_name; x["generator_index"] = f.generator_index; x["generator_slot_expression"] = f.generator_slot_expression; x["generator_count_expression"] = f.generator_count_expression; x["group_ref"] = f.group_ref; x["group_count_expression"] = f.group_count_expression; x["group_value_expression"] = f.group_value_expression; x["difficulty"] = f.difficulty; x["condition_value"] = f.condition_value; x["secondary_target_ref"] = f.secondary_target_ref; if (f.also_when_enemies_dead) x["also_when_enemies_dead"] = true; return x; };
    Array events;
    for (int i = 0; i < p.events.size(); i++) {
        const auto &e = p.events[i]; Dictionary d;
        d["id"] = e.id; d["name"] = e.display_name; d["event_type"] = e.event_type; d["check_mode"] = e.check_mode; d["invocation_mode"] = e.invocation_mode; d["invocation_threshold"] = e.invocation_threshold;
        Array legacy_factors; for (int j = 0; j < e.factors.size(); j++) legacy_factors.push_back(factor_json(e.factors[j]));
        Array actions; for (int j = 0; j < e.actions.size(); j++) { const auto &a = e.actions[j]; Dictionary x; x["type"] = a.type; x["target_ref"] = a.target_ref; x["entity_ref"] = a.entity_ref; x["route_ref"] = a.route_ref; x["flag_name"] = a.flag_name; x["text_value"] = a.text_value; x["text_value2"] = a.text_value2; x["number_value"] = a.number_value; x["number_value2"] = a.number_value2; x["int_value"] = a.int_value; x["int_value2"] = a.int_value2; x["vector_value"] = _vec3_json(a.vector_value); x["team"] = a.team; x["bool_value"] = a.bool_value; x["generator_index"] = a.generator_index; x["generator_call_style"] = a.generator_call_style; x["generator_slot_expression"] = a.generator_slot_expression; x["generator_resource_path"] = a.generator_resource_path; x["generator_count"] = a.generator_count; x["generator_level"] = a.generator_level; x["generator_unit_interval"] = a.generator_unit_interval; x["generator_wave_interval"] = a.generator_wave_interval; x["generator_count_expression"] = a.generator_count_expression; x["generator_level_expression"] = a.generator_level_expression; x["generator_unit_interval_expression"] = a.generator_unit_interval_expression; x["generator_wave_interval_expression"] = a.generator_wave_interval_expression; x["generator_encountered"] = a.generator_encountered; x["object_group_ref"] = a.object_group_ref; x["object_group_mode"] = a.object_group_mode; x["object_group_begin_expression"] = a.object_group_begin_expression; x["ai_route_lag_distance"] = a.ai_route_lag_distance; x["ai_route_lag_min_speed"] = a.ai_route_lag_min_speed; x["ai_route_lead_distance"] = a.ai_route_lead_distance; x["ai_route_lead_max_speed"] = a.ai_route_lead_max_speed; x["primary_object_ref_mode"] = a.primary_object_ref_mode; x["primary_player_index"] = a.primary_player_index; x["secondary_object_ref_mode"] = a.secondary_object_ref_mode; x["secondary_player_index"] = a.secondary_player_index; x["map_object_group_name"] = a.map_object_group_name; x["map_object_target_mode"] = a.map_object_target_mode; x["map_object_destroy_flags"] = a.map_object_destroy_flags; x["mission_escape_clear_function"] = a.mission_escape_clear_function; x["controller_state_id"]=a.controller_state_id; x["controller_spawn_point"]=a.controller_spawn_point; x["controller_respawn_point"]=a.controller_respawn_point; x["controller_speed_expression"]=a.controller_speed_expression; x["controller_create_interval_expression"]=a.controller_create_interval_expression; x["controller_delete_interval_expression"]=a.controller_delete_interval_expression; x["controller_enable_variable"]=a.controller_enable_variable; actions.push_back(x); }
        Array registrations;
        for (int j = 0; j < e.registrations.size(); j++) {
            const auto &r = e.registrations[j]; Dictionary x; x["id"] = r.id; x["target_event_id"] = r.target_event_id; x["check_mode"] = r.check_mode; x["delay_seconds"] = r.delay_seconds; x["explicit"] = r.explicit_registration;
            Array rf; for (int f = 0; f < r.factors.size(); f++) rf.push_back(factor_json(r.factors[f])); x["factors"] = rf; registrations.push_back(x);
        }
        Array next; for (int j = 0; j < e.next_event_ids.size(); j++) next.push_back(e.next_event_ids[j]);
        d["legacy_target_factors"] = legacy_factors; d["actions"] = actions; d["registrations"] = registrations; d["next"] = next; events.push_back(d);
    }
    root["events"] = events;
    Array deferred; deferred.push_back("EventLight authoring (accepted narrow exception)"); deferred.push_back("genuinely unresolved cuscalls (accepted narrow exception)"); root["deferred_by_design"] = deferred;
    return JSON::stringify(root, "  ", false, true);
}

EDF6MissionCompiler::BuildResult EDF6MissionCompiler::build_to_directory(const ProjectIR &p, const String &p_output_parent) {
    BuildResult result; String err; if (!validate(p, err)) { result.error = err; return result; } if (p_output_parent.strip_edges().is_empty()) { result.error = "No mission build output directory selected."; return result; }
    const String final_root = p_output_parent.path_join("EDF6_Mission_" + _safe_component(p.mission_id) + "_Build");
    const String root = final_root + ".tmp-r36r5";
    const String backup_root = final_root + ".bak-r36r5";
    const String expected_pack_workspace = p_output_parent.path_join("EDF6_MissionPack_" + _safe_component(p.target_pack) + "_Workspace");
    const String expected_pack_staging = expected_pack_workspace + ".tmp-r36r6";
    const String expected_pack_backup = expected_pack_workspace + ".bak-r36r6";
    const String publish_journal = p_output_parent.path_join(".edf6_mission_studio_publish.txn-r36r10.json");
    String cleanup_error;
    _MissionStudioPublishLockGuard publish_lock;
    if (!publish_lock.acquire(p_output_parent, cleanup_error)) { result.error = cleanup_error; return result; }
    String legacy_journal;
    if (!_mission_find_legacy_publish_journal(p_output_parent, legacy_journal, cleanup_error)) { result.error = cleanup_error; return result; }
    if (!legacy_journal.is_empty()) { result.error = "Interrupted pre-R36R10 Mission Studio transaction journal detected and preserved: " + legacy_journal + ". Recover it with the matching older identity/build before publishing again."; return result; }
    if (!_mission_recover_publish_pair(root, final_root, backup_root, expected_pack_staging, expected_pack_workspace, expected_pack_backup, publish_journal, cleanup_error)) { result.error = cleanup_error; return result; }
    if (!_mission_remove_tree(root, cleanup_error)) { result.error = cleanup_error; return result; }
    if (!_mission_remove_tree(backup_root, cleanup_error)) { result.error = cleanup_error; return result; }
    String payload = root.path_join("MissionPayload"); String deploy = root.path_join("DeployOverlay").path_join("Mods").path_join("MISSION").path_join(p.target_pack).path_join(p.target_slot);
    if (DirAccess::make_dir_recursive_absolute(payload) != OK || DirAccess::make_dir_recursive_absolute(deploy) != OK) { _mission_remove_tree(root, cleanup_error); result.error = "Cannot create mission Build staging directories under: " + root; return result; }
    String ac = build_ac(p, err); if (!err.is_empty()) { _mission_remove_tree(root, cleanup_error); result.error = err; return result; } Vector<uint8_t> rmpa = build_rmpa(p, err); if (!err.is_empty()) { _mission_remove_tree(root, cleanup_error); result.error = err; return result; } String project = build_project_json(p);
    String io; String acp = payload.path_join("MISSION.AC"), rp = payload.path_join("MISSION.RMPA"), jp = root.path_join("MISSION_PROJECT.json"); if (!_write_text(acp, ac, io) || !_write_bytes(rp, rmpa, io) || !_write_text(jp, project, io) || !_write_text(deploy.path_join("MISSION.AC"), ac, io) || !_write_bytes(deploy.path_join("MISSION.RMPA"), rmpa, io)) { _mission_remove_tree(root, cleanup_error); result.error = io; return result; }
    String pack_workspace, pack_staging, pack_backup; int pack_slots = 0; if (!_prepare_pack_workspace(p, p_output_parent, project, ac, rmpa, pack_workspace, pack_staging, pack_backup, pack_slots, io)) { _mission_remove_tree(root, cleanup_error); result.error = io; return result; }
    int factors = 0, actions = 0, points = 0; for (int i = 0; i < p.events.size(); i++) { for (int r = 0; r < p.events[i].registrations.size(); r++) factors += p.events[i].registrations[r].factors.size(); actions += p.events[i].actions.size(); } for (int i = 0; i < p.routes.size(); i++) points += p.routes[i].points.size();
    Dictionary report; report["schema"] = "EDF6_MISSION_STUDIO_R29_THUMBNAIL_AUTHORING_BUILD_V1"; report["status"] = "PASS_OFFLINE_BUILD__GAME_RUNTIME_PENDING"; report["mission_project_schema"] = "EDF6_MISSION_PROJECT_V2"; report["map_family"] = p.map_family; report["routes"] = p.routes.size(); report["route_points"] = points; report["areas"] = p.areas.size(); report["map_object_references"] = p.map_object_references.size(); report["entities"] = p.entities.size(); report["events"] = p.events.size(); report["factors"] = factors; report["actions"] = actions; report["mission_ac_sha256"] = FileAccess::get_sha256(acp).to_lower(); report["mission_rmpa_sha256"] = FileAccess::get_sha256(rp).to_lower(); report["mission_rmpa_bytes"] = rmpa.size(); report["target_overlay"] = final_root.path_join("DeployOverlay").path_join("Mods").path_join("MISSION").path_join(p.target_pack).path_join(p.target_slot); report["provider_requirement"] = "The pack workspace accumulates authored slots, localized metadata and optional raw DDS thumbnail sources; deployment clones a complete runtime-qualified donor before semantic metadata/base IMAGE.RAB patching. No vanilla file is modified."; report["mission_pack_workspace"] = pack_workspace; report["pack_slot_count"] = pack_slots; report["pack_project_schema"] = "EDF6_MISSION_PACK_PROJECT_V3"; report["metadata_authoring"] = "MISSION_TXT_EN_JA_KR_CN_SC__PACK_NAME_EN_JA_KR_CN"; report["thumbnail_authoring"] = "RAW_DDS_TO_CANONICAL_CMPL__BASE_MISSIONLIST_IMAGE_RAB";
    if (!_write_text(root.path_join("BUILD_REPORT.json"), JSON::stringify(report, "  ", false, true), io)) { _mission_remove_tree(root, cleanup_error); _mission_remove_tree(pack_staging, cleanup_error); result.error = io; return result; }
    String readme = "EDF6 Mission Studio MissionPack Thumbnail + Metadata Authoring\n\nMissionPayload is the standalone authored mission payload.\nDeployOverlay remains a single-slot developer overlay.\nThe sibling EDF6_MissionPack_<pack>_Workspace accumulates all authored slots and is the preferred pack-authoring output.\nUse the included deploy helper with a COMPLETE donor provider; never deploy AuthoringSlots directly.\nInstall custom Map Tools map resources through the normal Map Tools deployment path.\nDo not overwrite vanilla EDF6 files.\n"; if (!_write_text(root.path_join("DEPLOY_README.txt"), readme, io)) { _mission_remove_tree(root, cleanup_error); _mission_remove_tree(pack_staging, cleanup_error); result.error = io; return result; }
    if (!_mission_promote_pair(root, final_root, backup_root, pack_staging, pack_workspace, pack_backup, publish_journal, io)) { result.error = io; return result; }
    if (!publish_lock.release(io)) { result.error = io; return result; }
    result.ok = true; result.output_root = final_root; result.overlay_mission_dir = final_root.path_join("DeployOverlay").path_join("Mods").path_join("MISSION").path_join(p.target_pack).path_join(p.target_slot); result.pack_workspace_root = pack_workspace; result.pack_slot_count = pack_slots; result.route_points = points; result.areas = p.areas.size(); int spawn_count = 1 + p.rmpa_spawn_points.size(); for (int i = 0; i < p.entities.size(); i++) if (_entity_needs_spawn_record(p.entities[i].type) && !_dynamic_special_spawn_location(p.entities[i])) spawn_count++; result.spawns = spawn_count; result.events = p.events.size(); result.factors = factors; result.actions = actions; return result;
}
