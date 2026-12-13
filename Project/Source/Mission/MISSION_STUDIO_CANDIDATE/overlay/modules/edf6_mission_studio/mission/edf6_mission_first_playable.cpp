#include "edf6_mission_first_playable.h"
#include "edf6_mission_numeric_policy.h"

#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/math/math_funcs.h"
#include "core/os/os.h"
#include "core/variant/array.h"
#include "core/variant/dictionary.h"

#include <cstring>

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

static void _write_be32(Vector<uint8_t> &r_out, int p_offset, uint32_t p_value) {
    uint8_t *w = r_out.ptrw();
    w[p_offset + 0] = uint8_t((p_value >> 24) & 0xff);
    w[p_offset + 1] = uint8_t((p_value >> 16) & 0xff);
    w[p_offset + 2] = uint8_t((p_value >> 8) & 0xff);
    w[p_offset + 3] = uint8_t(p_value & 0xff);
}

static void _write_be_float(Vector<uint8_t> &r_out, int p_offset, float p_value) {
    union {
        float f;
        uint32_t u;
    } bits;
    bits.f = p_value;
    _write_be32(r_out, p_offset, bits.u);
}

static int _align16(int p_value) {
    return (p_value + 15) & ~15;
}

static Vector<uint8_t> _utf16be_z(const String &p_text) {
    Char16String utf16 = p_text.utf16();
    Vector<uint8_t> out;
    const int units = utf16.length();
    out.resize((units + 1) * 2);
    uint8_t *w = out.ptrw();
    for (int i = 0; i < units; i++) {
        const uint16_t c = uint16_t(utf16[i]);
        w[i * 2 + 0] = uint8_t((c >> 8) & 0xff);
        w[i * 2 + 1] = uint8_t(c & 0xff);
    }
    w[units * 2 + 0] = 0;
    w[units * 2 + 1] = 0;
    return out;
}

static Vector3 _safe_forward(const Vector3 &p_forward) {
    if (p_forward.length_squared() < 0.000001) {
        return Vector3(0, 0, -1);
    }
    return p_forward.normalized();
}

static Array _vec3_json(const Vector3 &p_value) {
    Array a;
    a.push_back(p_value.x);
    a.push_back(p_value.y);
    a.push_back(p_value.z);
    return a;
}

static bool _write_text(const String &p_path, const String &p_text, String &r_error) {
    Error err = OK;
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::WRITE, &err);
    if (f.is_null() || err != OK) {
        r_error = "Cannot create text output: " + p_path + " (error " + itos(err) + ")";
        return false;
    }
    if (!f->store_string(p_text)) {
        r_error = "Failed writing text output: " + p_path;
        return false;
    }
    return true;
}

static bool _write_bytes(const String &p_path, const Vector<uint8_t> &p_data, String &r_error) {
    Error err = OK;
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::WRITE, &err);
    if (f.is_null() || err != OK) {
        r_error = "Cannot create binary output: " + p_path + " (error " + itos(err) + ")";
        return false;
    }
    if (!f->store_buffer(p_data)) {
        r_error = "Failed writing binary output: " + p_path;
        return false;
    }
    return true;
}

static bool _first_playable_remove_tree(const String &p_path, String &r_error) {
    if (FileAccess::exists(p_path)) {
        const Error e = DirAccess::remove_absolute(p_path);
        if (e != OK) { r_error = "Cannot remove stale First Playable output file: " + p_path; return false; }
        return true;
    }
    if (!DirAccess::dir_exists_absolute(p_path)) return true;
    Ref<DirAccess> d = DirAccess::open(p_path);
    if (d.is_null()) { r_error = "Cannot open stale First Playable output directory: " + p_path; return false; }
    d->list_dir_begin();
    while (true) {
        const String name = d->get_next();
        if (name.is_empty()) break;
        if (name == "." || name == "..") continue;
        if (!_first_playable_remove_tree(p_path.path_join(name), r_error)) { d->list_dir_end(); return false; }
    }
    d->list_dir_end();
    const Error e = DirAccess::remove_absolute(p_path);
    if (e != OK) { r_error = "Cannot remove stale First Playable output directory: " + p_path; return false; }
    return true;
}

static bool _first_playable_path_exists(const String &p_path) {
    return FileAccess::exists(p_path) || DirAccess::dir_exists_absolute(p_path);
}

static String _first_playable_publish_intent_binding(const String &p_final, bool p_had_final) {
    // Redundant canonical binding for accidental/corruption detection. This is not authentication.
    return String("first-playable-v2\n") + p_final + "\n" + (p_had_final ? "1" : "0");
}

static bool _first_playable_find_legacy_publish_journal(const String &p_output_parent, String &r_found, String &r_error) {
    r_found = "";
    Ref<DirAccess> d = DirAccess::open(p_output_parent);
    if (d.is_null()) { r_error = "Cannot inspect First Playable output parent for interrupted legacy transactions: " + p_output_parent; return false; }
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

static bool _first_playable_write_publish_journal(const String &p_journal, const String &p_final, bool p_had_final, String &r_error) {
    const String journal_tmp = p_journal + ".tmp";
    String cleanup_error;
    if (!_first_playable_remove_tree(journal_tmp, cleanup_error)) { r_error = cleanup_error; return false; }
    Dictionary journal;
    journal["schema"] = "EDF6_MISSION_STUDIO_FIRST_PLAYABLE_TXN_V2";
    journal["kind"] = "first_playable";
    journal["final_build"] = p_final;
    journal["had_build"] = p_had_final;
    journal["intent_binding"] = _first_playable_publish_intent_binding(p_final, p_had_final);
    if (!_write_text(journal_tmp, JSON::stringify(journal, "  ", false, true), r_error)) return false;
    const Error promote = DirAccess::rename_absolute(journal_tmp, p_journal);
    if (promote != OK) {
        _first_playable_remove_tree(journal_tmp, cleanup_error);
        r_error = "Cannot publish First Playable transaction journal before output promotion: " + p_journal;
        return false;
    }
    return true;
}

static bool _first_playable_read_publish_journal(const String &p_journal, const String &p_final, bool &r_had_final, String &r_error) {
    if (!FileAccess::exists(p_journal)) return false;
    Error err = OK;
    Ref<FileAccess> f = FileAccess::open(p_journal, FileAccess::READ, &err);
    if (f.is_null() || err != OK) { r_error = "Cannot read First Playable transaction journal: " + p_journal; return false; }
    Variant parsed = JSON::parse_string(f->get_as_text());
    if (parsed.get_type() != Variant::DICTIONARY) { r_error = "First Playable transaction journal is not a JSON object: " + p_journal; return false; }
    const Dictionary journal = parsed;
    if (!journal.has("schema") || !journal.has("kind") || !journal.has("final_build") || !journal.has("had_build") || !journal.has("intent_binding")) {
        r_error = "First Playable transaction journal is incomplete; refusing recovery without modifying the Build: " + p_journal;
        return false;
    }
    const Variant schema_v = journal["schema"];
    const Variant kind_v = journal["kind"];
    const Variant build_v = journal["final_build"];
    const Variant had_build_v = journal["had_build"];
    const Variant binding_v = journal["intent_binding"];
    if (schema_v.get_type() != Variant::STRING || kind_v.get_type() != Variant::STRING || build_v.get_type() != Variant::STRING || had_build_v.get_type() != Variant::BOOL || binding_v.get_type() != Variant::STRING) {
        r_error = "First Playable transaction journal has invalid field types; refusing recovery without modifying the Build: " + p_journal;
        return false;
    }
    if (String(schema_v) != "EDF6_MISSION_STUDIO_FIRST_PLAYABLE_TXN_V2" || String(kind_v) != "first_playable") { r_error = "Unknown or incompatible First Playable transaction journal schema/kind: " + p_journal; return false; }
    if (String(build_v) != p_final) { r_error = "First Playable transaction journal target does not match the requested output; refusing recovery."; return false; }
    const String expected_binding = _first_playable_publish_intent_binding(String(build_v), bool(had_build_v));
    if (String(binding_v) != expected_binding) { r_error = "First Playable transaction journal integrity binding mismatch; refusing recovery without modifying the Build: " + p_journal; return false; }
    r_had_final = bool(had_build_v);
    return true;
}

static bool _first_playable_recover_publish(const String &p_staging, const String &p_final, const String &p_backup, const String &p_journal, String &r_error) {
    const String journal_tmp = p_journal + ".tmp";
    String cleanup_error;
    if (!FileAccess::exists(p_journal)) {
        // A temporary journal is written before any destructive rename and is safe to discard.
        if (_first_playable_path_exists(journal_tmp) && !_first_playable_remove_tree(journal_tmp, cleanup_error)) { r_error = cleanup_error; return false; }
        // Backups from pre-journal releases are ambiguous. Preserve them and fail closed.
        if (_first_playable_path_exists(p_backup)) {
            r_error = "Unjournaled interrupted First Playable publish detected. Existing backup output was preserved; manual recovery is required before republish.";
            return false;
        }
        // Staging without a durable journal means commit had not started.
        if (_first_playable_path_exists(p_staging) && !_first_playable_remove_tree(p_staging, cleanup_error)) { r_error = cleanup_error; return false; }
        return true;
    }

    bool had_final = false;
    String journal_error;
    if (!_first_playable_read_publish_journal(p_journal, p_final, had_final, journal_error)) { r_error = journal_error; return false; }

    const bool has_stage = _first_playable_path_exists(p_staging);
    const bool has_final = _first_playable_path_exists(p_final);
    const bool has_backup = _first_playable_path_exists(p_backup);

    if (!has_stage && has_final) {
        // Staging was consumed by rename: the new complete tree committed. Finalize forward.
        if (has_backup && !_first_playable_remove_tree(p_backup, cleanup_error)) { r_error = cleanup_error; return false; }
    } else {
        // Commit did not finish. Restore exactly the state that existed before the journal.
        if (had_final) {
            if (has_backup) {
                if (has_final && !_first_playable_remove_tree(p_final, cleanup_error)) { r_error = cleanup_error; return false; }
                const Error restore = DirAccess::rename_absolute(p_backup, p_final);
                if (restore != OK) { r_error = "Cannot restore pre-crash First Playable Build: " + p_backup + " -> " + p_final; return false; }
            } else if (!has_final) {
                r_error = "Interrupted First Playable publish lost both the original output and its backup; refusing destructive recovery: " + p_final;
                return false;
            }
        } else {
            if (has_backup) { r_error = "Interrupted First Playable publish has an unexpected backup for a Build that did not previously exist: " + p_backup; return false; }
            if (has_final && !_first_playable_remove_tree(p_final, cleanup_error)) { r_error = cleanup_error; return false; }
        }
        if (_first_playable_path_exists(p_staging) && !_first_playable_remove_tree(p_staging, cleanup_error)) { r_error = cleanup_error; return false; }
    }

    if (_first_playable_path_exists(journal_tmp) && !_first_playable_remove_tree(journal_tmp, cleanup_error)) { r_error = cleanup_error; return false; }
    if (FileAccess::exists(p_journal)) {
        const Error e = DirAccess::remove_absolute(p_journal);
        if (e != OK) { r_error = "Recovered First Playable Build but could not remove transaction journal: " + p_journal; return false; }
    }
    return true;
}

static bool _first_playable_promote_tree(const String &p_staging, const String &p_final, const String &p_backup, const String &p_journal, String &r_error) {
    const bool had_final = _first_playable_path_exists(p_final);
    if (!_first_playable_write_publish_journal(p_journal, p_final, had_final, r_error)) return false;
    if (had_final) {
        const Error backup = DirAccess::rename_absolute(p_final, p_backup);
        if (backup != OK) { r_error = "Cannot move previous First Playable Build aside before promotion: " + p_final; return false; }
    }
    const Error promote = DirAccess::rename_absolute(p_staging, p_final);
    if (promote != OK) {
        String cleanup_error;
        _first_playable_remove_tree(p_staging, cleanup_error);
        if (had_final) {
            const Error restore = DirAccess::rename_absolute(p_backup, p_final);
            if (restore != OK) r_error = "Cannot promote First Playable Build and previous output restore also failed: " + p_backup + " -> " + p_final;
            else r_error = "Cannot atomically promote First Playable Build: " + p_staging + " -> " + p_final;
        } else {
            r_error = "Cannot atomically promote First Playable Build: " + p_staging + " -> " + p_final;
        }
        return false;
    }
    if (had_final) {
        String cleanup_error;
        if (!_first_playable_remove_tree(p_backup, cleanup_error)) { r_error = cleanup_error; return false; }
    }
    if (FileAccess::exists(p_journal)) {
        const Error journal_remove = DirAccess::remove_absolute(p_journal);
        if (journal_remove != OK) { r_error = "First Playable Build was promoted but the transaction journal could not be cleared: " + p_journal; return false; }
    }
    return true;
}

static String _safe_folder_component(const String &p_value) {
    String out;
    for (int i = 0; i < p_value.length(); i++) {
        const char32_t c = p_value[i];
        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-') {
            out += String::chr(c);
        } else {
            out += "_";
        }
    }
    return out.is_empty() ? String("Mission") : out;
}

static bool _is_safe_path_component(const String &p_text) {
    if (p_text.is_empty() || p_text != p_text.strip_edges() || p_text == "." || p_text == ".." || p_text.ends_with(".") || p_text.ends_with(" ")) return false;
    for (int i = 0; i < p_text.length(); i++) {
        const char32_t c = p_text[i];
        if (c < 32 || c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' || c == '"' || c == '<' || c == '>' || c == '|') return false;
    }
    const String base = p_text.to_upper().get_basename();
    if (base == "CON" || base == "PRN" || base == "AUX" || base == "NUL" || base == "CLOCK$") return false;
    if (base.length() == 4 && (base.begins_with("COM") || base.begins_with("LPT")) && base[3] >= '1' && base[3] <= '9') return false;
    return true;
}

static String _f(float p_value) {
    String text = String::num_real(p_value, true);
    if (!text.contains_char('.') && !text.contains_char('e') && !text.contains_char('E')) {
        text += ".0";
    }
    return text + "f";
}

} // namespace

bool EDF6MissionFirstPlayable::validate(const Project &p_project, String &r_error) {
    if (!_is_safe_path_component(p_project.mission_id) || p_project.mission_id.length() > 128) {
        r_error = "Mission id must be a canonical Windows-safe component no longer than 128 characters.";
        return false;
    }
    if (!_is_safe_path_component(p_project.map_family) || p_project.map_family.length() > 128 || p_project.map_family.contains("..")) {
        r_error = "Map family is not a canonical Windows-safe EDF resource stem: " + p_project.map_family;
        return false;
    }
    if (p_project.weather.strip_edges().is_empty()) {
        r_error = "Mission weather is empty.";
        return false;
    }
    if (!_is_safe_path_component(p_project.target_pack) || !_is_safe_path_component(p_project.target_slot)) {
        r_error = "Mission target pack/slot must be safe single Windows path components.";
        return false;
    }
    if (!edf6_mission_numeric_policy::valid_spawn_count(p_project.enemy_count)) {
        r_error = "First-playable enemy count must be positive.";
        return false;
    }
    if (!Math::is_finite(p_project.player_position.x) || !Math::is_finite(p_project.player_position.y) || !Math::is_finite(p_project.player_position.z) ||
            !Math::is_finite(p_project.enemy_position.x) || !Math::is_finite(p_project.enemy_position.y) || !Math::is_finite(p_project.enemy_position.z)) {
        r_error = "Mission spawn coordinates contain a non-finite value.";
        return false;
    }
    if (p_project.enemy_radius <= 0.0f || !Math::is_finite(p_project.enemy_radius)) {
        r_error = "Enemy group radius must be finite and positive.";
        return false;
    }
    if (p_project.enemy_scale <= 0.0f || !Math::is_finite(p_project.enemy_scale)) {
        r_error = "Enemy scale must be finite and positive.";
        return false;
    }
    return true;
}

String EDF6MissionFirstPlayable::build_ac(const Project &p_project) {
    const String map_path = "app:/Map/" + p_project.map_family + ".mac";
    const String ant_path = "app:/object/GiantAnt01.sgo";
    String out;
    out += "// EDF6 Mission Studio - First Playable Mission\n";
    out += "// Generated from EDF6_MISSION_PROJECT_V1. Do not hand-edit this runtime artifact.\n\n";
    out += "#include \"app:/Mission/AsCommon.h\"\n\n";
    out += "Talkers g_soldiers;\n\n";
    out += "class __EventData {\n";
    out += "    uint m_counter = 0;\n";
    out += "    bool m_is_break = false;\n";
    out += "    bool m_is_pass = false;\n";
    out += "    internal_SyncCounter m_game_thread_sync;\n";
    out += "    internal_SyncCounter m_voice_thread_sync;\n";
    out += "    Mutex m_mutex;\n";
    out += "};\n\n";
    out += "__EventData __0000_data;\n";
    out += "__EventData __0001_data;\n";
    out += "const uint __END_SYNC = 0x7fffffff;\n\n";
    out += "void Main()\n{\n";
    out += "    if( IsBoolState(0,::__0000_data.m_is_break,::__0000_data.m_is_break) ) return;\n";
    out += "    ::__0000_data.m_counter++;\n";
    out += "    const uint32 MAX_EVENT_ID = 1;\n";
    out += "    internal_Initialize(MAX_EVENT_ID);\n";
    out += String::utf8("    internal_GetEventState(0).SetName(\"開始\");\n");
    out += String::utf8("    internal_GetEventState(1).SetName(\"終了\");\n");
    out += "    Mutex_LockObject@ __internal_thread_lock = ::__0000_data.m_mutex.Lock();\n";
    out += String::utf8("    internal_InitEventThread(0, ::__0000_data.m_counter, \"Main\", \"開始\");\n\n");
    out += "    BeginLoading();\n";
    out += "    PreloadMap(\"" + map_path + "\", \"" + p_project.weather + "\", -1);\n";
    out += "    Preload(\"app:/ui/UiResourceGroup_InMission.sgo\", -1);\n";
    out += "    Preload(\"app:/ui/UiResourceGroup_MissionCleared.sgo\", -1);\n";
    out += "    Preload(\"app:/ui/UiResourceGroup_MissionFailed.sgo\", -1);\n";
    out += "    Preload(\"" + ant_path + "\", -1);\n";
    out += "    PreloadPlayerResource();\n";
    out += "    WaitPreload();\n";
    out += "    Online_WaitStart();\n";
    out += "    EndLoading();\n\n";
    out += "    WaitVoice();\n";
    out += "    g_soldiers = GetTalkers();\n";
    out += "    ::__0000_data.m_game_thread_sync.Reset();\n";
    out += "    ::__0000_data.m_voice_thread_sync.Reset();\n";
    out += "    ::internal_CreateThread(\"__0000_voice_event\");\n";
    out += "    Main_usercode();\n";
    out += "    ::__0000_data.m_game_thread_sync.Update(__END_SYNC);\n";
    out += "    ::__0000_data.m_voice_thread_sync.Wait(__END_SYNC);\n";
    out += "}\n\n";
    out += "void Main_usercode()\n{\n";
    out += "    if( IsBoolState(0,::__0000_data.m_is_pass,::__0000_data.m_is_pass) == false){\n";
    out += "        Map(\"" + map_path + "\", \"" + p_project.weather + "\");\n";
    out += String::utf8("        CreatePlayer(\"プレイヤー\");\n");
    out += String::utf8("        CreateEnemyGroup(\"敵01\", ") + _f(p_project.enemy_radius) + ", \"" + ant_path + "\", " + itos(p_project.enemy_count) + ", " + _f(p_project.enemy_scale) + ", false);\n";
    out += "    }\n";
    out += "    {\n";
    out += String::utf8("        internal_EventFactorRegister@ e = internal_CreateEvent(\"__0001_game_event\", \"終了\", 100000000.00, EVENT_TYPE_SYNC, EVENT_CHECK_AND, 1);\n");
    out += "        e.Factor_AllEnemyDestroy(0.0f);\n";
    out += "    }\n";
    out += "    ::__0000_data.m_game_thread_sync.Update(__END_SYNC);\n";
    out += "    ::__0000_data.m_voice_thread_sync.Wait(__END_SYNC);\n";
    out += "}\n\n";
    out += "void __0000_voice_event()\n{\n";
    out += "    ::__0000_data.m_voice_thread_sync.Update(__END_SYNC);\n";
    out += "    ::__0000_data.m_game_thread_sync.Wait(__END_SYNC);\n";
    out += "}\n\n";
    out += "void __0001_game_event()\n{\n";
    out += "    if( IsBoolState(1,::__0001_data.m_is_break,::__0001_data.m_is_break) ) return;\n";
    out += "    ::__0001_data.m_counter++;\n";
    out += "    if( ::__0001_data.m_counter != 1 ) return;\n";
    out += "    if( internal_BeginFinishing() == false ) return;\n";
    out += "    Mutex_LockObject@ __internal_thread_lock = ::__0001_data.m_mutex.Lock();\n";
    out += String::utf8("    internal_InitEventThread(1, ::__0001_data.m_counter, \"__0001_game_event\", \"終了\");\n");
    out += "    WaitVoice();\n";
    out += "    g_soldiers = GetTalkers();\n";
    out += "    ::__0001_data.m_game_thread_sync.Reset();\n";
    out += "    ::__0001_data.m_voice_thread_sync.Reset();\n";
    out += "    ::internal_CreateThread(\"__0001_voice_event\");\n";
    out += "    __0001_game_event_usercode();\n";
    out += "    ::__0001_data.m_game_thread_sync.Update(__END_SYNC);\n";
    out += "    ::__0001_data.m_voice_thread_sync.Wait(__END_SYNC);\n";
    out += "    while(true) sys_Yield();\n";
    out += "}\n\n";
    out += "void __0001_game_event_usercode()\n{\n";
    out += "    if( IsBoolState(1,::__0001_data.m_is_pass,::__0001_data.m_is_pass) == false){\n";
    out += "        MissionClear_EDF5();\n";
    out += "    }\n";
    out += "    ::__0001_data.m_game_thread_sync.Update(__END_SYNC);\n";
    out += "    ::__0001_data.m_voice_thread_sync.Wait(__END_SYNC);\n";
    out += "}\n\n";
    out += "void __0001_voice_event()\n{\n";
    out += "    ::__0001_data.m_voice_thread_sync.Update(__END_SYNC);\n";
    out += "    ::__0001_data.m_game_thread_sync.Wait(__END_SYNC);\n";
    out += "}\n";
    return out;
}

Vector<uint8_t> EDF6MissionFirstPlayable::build_rmpa(const Project &p_project) {
    const String group_name = "Mission Studio";
    const String player_name = String::utf8("プレイヤー");
    const String enemy_name = String::utf8("敵01");
    const Vector<uint8_t> group_s = _utf16be_z(group_name);
    const Vector<uint8_t> player_s = _utf16be_z(player_name);
    const Vector<uint8_t> enemy_s = _utf16be_z(enemy_name);

    const int route_th = 0x30;
    const int wp_base = 0x50;
    const int route_group_base = 0x50;
    const int shape_th = 0x50;
    const int shape_group_base = 0x70;
    const int camera_th = 0x70;
    const int spawn_th = 0x90;
    const int spawn_group_base = 0xB0;
    const int spawn_rows = 0xD0;
    const int spawn_end = _align16(spawn_rows + 2 * 0x34);
    const int anchor = spawn_end - 0x2c;
    const int strtab = spawn_end;
    const int group_abs = strtab + 2;
    const int player_abs = group_abs + group_s.size();
    const int enemy_abs = player_abs + player_s.size();
    const int total = enemy_abs + enemy_s.size();

    Vector<uint8_t> out;
    out.resize(total);
    memset(out.ptrw(), 0, out.size());
    uint8_t *w = out.ptrw();
    w[0] = 0;
    w[1] = 'P';
    w[2] = 'M';
    w[3] = 'R';
    _write_be32(out, 0x04, 1);

    auto write_header = [&](int off, int count, int rel, int extra_count = 0, int extra_rel = 0) {
        _write_be32(out, off + 0x00, 0xffffffff);
        _write_be32(out, off + 0x04, 0);
        _write_be32(out, off + 0x08, strtab - off);
        _write_be32(out, off + 0x0c, count);
        _write_be32(out, off + 0x10, rel);
        _write_be32(out, off + 0x14, extra_count);
        _write_be32(out, off + 0x18, extra_rel);
        _write_be32(out, off + 0x1c, 0);
    };

    _write_be32(out, 0x08, 1); _write_be32(out, 0x0c, route_th);
    _write_be32(out, 0x10, 1); _write_be32(out, 0x14, shape_th);
    _write_be32(out, 0x18, 1); _write_be32(out, 0x1c, camera_th);
    _write_be32(out, 0x20, 1); _write_be32(out, 0x24, spawn_th);

    write_header(route_th, 0, route_group_base - route_th, 0, wp_base - route_th);
    write_header(shape_th, 0, shape_group_base - shape_th);
    write_header(camera_th, 0, 0x20);
    write_header(spawn_th, 1, spawn_group_base - spawn_th);

    _write_be32(out, spawn_group_base + 0x00, 0xffffffff);
    _write_be32(out, spawn_group_base + 0x04, group_name.length());
    _write_be32(out, spawn_group_base + 0x08, group_abs - spawn_group_base);
    _write_be32(out, spawn_group_base + 0x0c, 2);
    _write_be32(out, spawn_group_base + 0x10, spawn_rows - spawn_group_base);

    const Vector3 player_forward = _safe_forward(p_project.player_forward);
    const Vector3 enemy_forward = _safe_forward(p_project.enemy_forward);
    const Vector3 player_p2 = p_project.player_position + player_forward * 10.0f;
    const Vector3 enemy_p2 = p_project.enemy_position + enemy_forward * 10.0f;

    auto write_spawn = [&](int p, uint32_t gid, const Vector3 &p1, const Vector3 &p2, const String &name, int name_abs) {
        _write_be32(out, p + 0x00, gid);
        _write_be_float(out, p + 0x04, p1.x);
        _write_be_float(out, p + 0x08, p1.y);
        _write_be_float(out, p + 0x0c, p1.z);
        _write_be32(out, p + 0x10, 0);
        _write_be_float(out, p + 0x14, p2.x);
        _write_be_float(out, p + 0x18, p2.y);
        _write_be_float(out, p + 0x1c, p2.z);
        _write_be32(out, p + 0x20, 0);
        _write_be32(out, p + 0x24, name.length());
        _write_be32(out, p + 0x28, name_abs - p);
        _write_be32(out, p + 0x2c, 0);
        _write_be32(out, p + 0x30, anchor - p);
    };

    write_spawn(spawn_rows + 0x00, 1, p_project.player_position, player_p2, player_name, player_abs);
    write_spawn(spawn_rows + 0x34, 2, p_project.enemy_position, enemy_p2, enemy_name, enemy_abs);

    memcpy(out.ptrw() + group_abs, group_s.ptr(), group_s.size());
    memcpy(out.ptrw() + player_abs, player_s.ptr(), player_s.size());
    memcpy(out.ptrw() + enemy_abs, enemy_s.ptr(), enemy_s.size());
    return out;
}

String EDF6MissionFirstPlayable::build_project_json(const Project &p_project) {
    Dictionary root;
    root["schema"] = "EDF6_MISSION_PROJECT_V1";
    root["mission_id"] = p_project.mission_id;
    root["target_pack"] = p_project.target_pack;
    root["target_slot"] = p_project.target_slot;

    Dictionary map;
    map["family"] = p_project.map_family;
    map["resource"] = "app:/Map/" + p_project.map_family + ".mac";
    map["weather"] = p_project.weather;
    root["map"] = map;

    Dictionary player;
    player["id"] = "player_start";
    player["rmpa_name"] = String::utf8("プレイヤー");
    player["position"] = _vec3_json(p_project.player_position);
    player["forward"] = _vec3_json(_safe_forward(p_project.player_forward));
    root["player_start"] = player;

    Dictionary wave;
    wave["id"] = "wave_01";
    wave["rmpa_name"] = String::utf8("敵01");
    wave["enemy_resource"] = "app:/object/GiantAnt01.sgo";
    wave["count"] = p_project.enemy_count;
    wave["radius"] = p_project.enemy_radius;
    wave["scale"] = p_project.enemy_scale;
    wave["position"] = _vec3_json(p_project.enemy_position);
    wave["forward"] = _vec3_json(_safe_forward(p_project.enemy_forward));
    Array waves;
    waves.push_back(wave);
    root["waves"] = waves;

    Array graph;
    Dictionary n0; n0["id"] = "start"; n0["type"] = "mission_start"; n0["next"] = "spawn_wave_01"; graph.push_back(n0);
    Dictionary n1; n1["id"] = "spawn_wave_01"; n1["type"] = "spawn_wave"; n1["wave"] = "wave_01"; n1["next"] = "wait_all_dead"; graph.push_back(n1);
    Dictionary n2; n2["id"] = "wait_all_dead"; n2["type"] = "all_enemy_destroy"; n2["factor_seconds"] = 0.0; n2["next"] = "clear"; graph.push_back(n2);
    Dictionary n3; n3["id"] = "clear"; n3["type"] = "mission_clear"; graph.push_back(n3);
    root["event_graph"] = graph;

    Dictionary policy;
    policy["build_runtime_files"] = true;
    policy["provider_overlay_only"] = true;
    policy["mutate_vanilla"] = false;
    policy["mutate_maptools_build"] = false;
    root["output_policy"] = policy;
    return JSON::stringify(root, "  ", false, true);
}

EDF6MissionFirstPlayable::BuildResult EDF6MissionFirstPlayable::build_to_directory(const Project &p_project, const String &p_output_parent) {
    BuildResult result;
    String validation_error;
    if (!validate(p_project, validation_error)) {
        result.error = validation_error;
        return result;
    }
    if (p_output_parent.strip_edges().is_empty()) {
        result.error = "No mission build output directory selected.";
        return result;
    }

    const String build_name = "EDF6_Mission_" + _safe_folder_component(p_project.mission_id) + "_Build";
    const String final_root = p_output_parent.path_join(build_name);
    const String root = final_root + ".tmp-r36r5";
    const String backup_root = final_root + ".bak-r36r5";
    const String publish_journal = p_output_parent.path_join(".edf6_mission_studio_publish.txn-r36r10.json");
    String cleanup_error;
    _MissionStudioPublishLockGuard publish_lock;
    if (!publish_lock.acquire(p_output_parent, cleanup_error)) { result.error = cleanup_error; return result; }
    String legacy_journal;
    if (!_first_playable_find_legacy_publish_journal(p_output_parent, legacy_journal, cleanup_error)) { result.error = cleanup_error; return result; }
    if (!legacy_journal.is_empty()) { result.error = "Interrupted pre-R36R10 Mission Studio transaction journal detected and preserved: " + legacy_journal + ". Recover it with the matching older identity/build before publishing again."; return result; }
    if (!_first_playable_recover_publish(root, final_root, backup_root, publish_journal, cleanup_error)) { result.error = cleanup_error; return result; }
    const String payload = root.path_join("MissionPayload");
    const String deploy = root.path_join("DeployOverlay").path_join("Mods").path_join("MISSION").path_join(p_project.target_pack).path_join(p_project.target_slot);
    if (DirAccess::make_dir_recursive_absolute(payload) != OK || DirAccess::make_dir_recursive_absolute(deploy) != OK) {
        _first_playable_remove_tree(root, cleanup_error);
        result.error = "Cannot create First Playable Build staging directories under: " + root;
        return result;
    }

    const String ac = build_ac(p_project);
    const Vector<uint8_t> rmpa = build_rmpa(p_project);
    const String project_json = build_project_json(p_project);
    const String ac_path = payload.path_join("MISSION.AC");
    const String rmpa_path = payload.path_join("MISSION.RMPA");
    const String project_path = root.path_join("MISSION_PROJECT.json");
    const String deploy_ac = deploy.path_join("MISSION.AC");
    const String deploy_rmpa = deploy.path_join("MISSION.RMPA");
    String io_error;
    if (!_write_text(ac_path, ac, io_error) || !_write_bytes(rmpa_path, rmpa, io_error) || !_write_text(project_path, project_json, io_error) ||
            !_write_text(deploy_ac, ac, io_error) || !_write_bytes(deploy_rmpa, rmpa, io_error)) {
        _first_playable_remove_tree(root, cleanup_error);
        result.error = io_error;
        return result;
    }

    const String ac_sha = FileAccess::get_sha256(ac_path).to_lower();
    const String rmpa_sha = FileAccess::get_sha256(rmpa_path).to_lower();
    Dictionary report;
    report["schema"] = "EDF6_MISSION_STUDIO_R24_FIRST_PLAYABLE_BUILD_V1";
    report["status"] = "PASS_OFFLINE_BUILD__GAME_RUNTIME_PENDING";
    report["project"] = final_root.path_join("MISSION_PROJECT.json");
    report["map_family"] = p_project.map_family;
    report["enemy_count"] = p_project.enemy_count;
    report["mission_ac_sha256"] = ac_sha;
    report["mission_rmpa_sha256"] = rmpa_sha;
    report["mission_rmpa_bytes"] = rmpa.size();
    report["target_overlay"] = final_root.path_join("DeployOverlay").path_join("Mods").path_join("MISSION").path_join(p_project.target_pack).path_join(p_project.target_slot);
    report["provider_requirement"] = "Apply only over a complete runtime-qualified MissionPack07 provider tree; this overlay intentionally contains only R24-owned MISSION.AC/RMPA.";
    const String report_path = root.path_join("BUILD_REPORT.json");
    if (!_write_text(report_path, JSON::stringify(report, "  ", false, true), io_error)) {
        _first_playable_remove_tree(root, cleanup_error);
        result.error = io_error;
        return result;
    }
    const String deploy_readme = "EDF6 Mission Studio First Playable Mission\n\nThis directory is an OVERLAY, not a complete MissionPack provider.\nApply DeployOverlay over an existing full runtime-qualified MissionPack07 provider tree.\nThe custom Map Tools map resources must also be installed through the normal Map Tools deployment path.\nDo not overwrite vanilla EDF6 files.\n";
    if (!_write_text(root.path_join("DEPLOY_README.txt"), deploy_readme, io_error)) {
        _first_playable_remove_tree(root, cleanup_error);
        result.error = io_error;
        return result;
    }
    if (!_first_playable_promote_tree(root, final_root, backup_root, publish_journal, io_error)) {
        result.error = io_error;
        return result;
    }
    if (!publish_lock.release(io_error)) {
        result.error = io_error;
        return result;
    }

    result.valid = true;
    result.build_root = final_root;
    result.ac_path = final_root.path_join("MissionPayload").path_join("MISSION.AC");
    result.rmpa_path = final_root.path_join("MissionPayload").path_join("MISSION.RMPA");
    result.project_path = final_root.path_join("MISSION_PROJECT.json");
    result.report_path = final_root.path_join("BUILD_REPORT.json");
    result.deploy_overlay_root = final_root.path_join("DeployOverlay");
    result.ac_sha256 = ac_sha;
    result.rmpa_sha256 = rmpa_sha;
    result.rmpa_bytes = rmpa.size();
    return result;
}
