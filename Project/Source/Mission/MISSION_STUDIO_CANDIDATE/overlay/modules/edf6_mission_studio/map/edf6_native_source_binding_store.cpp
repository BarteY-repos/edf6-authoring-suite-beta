#include "edf6_native_source_binding_store.h"

#include "core/crypto/crypto_core.h"
#include "core/config/project_settings.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"

#ifdef TOOLS_ENABLED
#include "../editor/edf6_progress.h"
#endif

#include <cmath>
#include <limits>

bool EDF6NativeSourceBindings::exact_int32(const Variant &p_value, int &r_value) {
    if (p_value.get_type() != Variant::INT && p_value.get_type() != Variant::FLOAT) return false;
    const double number = (double)p_value;
    if (!std::isfinite(number) ||
            number < (double)std::numeric_limits<int>::min() ||
            number > (double)std::numeric_limits<int>::max() ||
            std::trunc(number) != number) return false;
    r_value = (int)number;
    return true;
}

bool EDF6NativeSourceBindings::source_float32(const Variant &p_value, float &r_value) {
    if (p_value.get_type() != Variant::INT && p_value.get_type() != Variant::FLOAT) return false;
    const double parsed = (double)p_value;
    if (!std::isfinite(parsed)) return false;
    const float original = (float)parsed;
    if (!std::isfinite(original)) return false;
    const float neighbor = std::nextafter(original, original == 0.0f ? 1.0f : 0.0f);
    const double ulp = std::fabs((double)neighbor - (double)original);
    // Decimal-JSON parsers may differ by a handful of binary64 ULPs. A
    // 1/10000 binary32 ULP bound admits that rounding, but still rejects
    // ordinary non-float32 source transforms such as the decimal 0.1.
    if (std::fabs(parsed - (double)original) > ulp * 0.0001) return false;
    r_value = original;
    return true;
}

bool EDF6NativeSourceBindings::valid_sha256(const String &p_value) {
    if (p_value.length() != 64) return false;
    for (int i = 0; i < p_value.length(); i++) {
        const char32_t c = p_value[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    }
    return true;
}

bool EDF6NativeSourceBindings::load_v3(const String &p_path, const String &p_expected_sidecar_sha,
        const String &p_expected_mac_sha, Dictionary &r_doc, String &r_sidecar_sha,
        String &r_error) {
    Ref<FileAccess> file = FileAccess::open(p_path, FileAccess::READ);
    if (file.is_null()) {
        r_error = "Cannot read NAT-09.2 V3 binding file.";
        return false;
    }
    const int64_t size = file->get_length();
    if (size <= 0 || size > 128 * 1024 * 1024) {
        r_error = "Binding file exceeds the bounded 128 MiB limit.";
        return false;
    }
    Vector<uint8_t> bytes;
    if (bytes.resize((int)size) != OK || file->get_buffer(bytes.ptrw(), size) != size) {
        r_error = "Could not read the complete binding file.";
        return false;
    }
    uint8_t digest[32];
    CryptoCore::sha256(bytes.ptr(), bytes.size(), digest);
    r_sidecar_sha = String::hex_encode_buffer(digest, 32).to_lower();
    if (!p_expected_sidecar_sha.is_empty() && r_sidecar_sha != p_expected_sidecar_sha) {
        r_error = "Native V3 sidecar bytes changed since scene import.";
        return false;
    }
    Variant parsed;
    const auto parse = [&]() { parsed = JSON::parse_string(String::utf8((const char *)bytes.ptr(), bytes.size())); };
#ifdef TOOLS_ENABLED
    EDF6Progress::run("Checking the list of map objects", parse);
#else
    parse();
#endif
    if (parsed.get_type() != Variant::DICTIONARY) {
        r_error = "NAT-09.2 binding JSON must be an object.";
        return false;
    }
    r_doc = parsed;
    const Dictionary source = r_doc.get("source", Dictionary());
    const Variant embedded_snapshot = r_doc.get("binary_source_snapshot_embedded", true);
    if (r_doc.get("schema", String()) != "EDF6_NAT092_MAPB_SOURCE_BINDINGS_V3" ||
            r_doc.get("status", String()) != "SOURCE_RECORDS_BOUND_NOT_EDITABLE_IMPORT_QUALIFICATION" ||
            r_doc.get("mapo_instance_link_status", String()) != "R82_PER_INSTANCE_MAPO_SLOT_LINKS_VERIFIED" ||
            r_doc.get("native_source_graph_status", String()) != "SHA_BOUND_T50_P58_MAD_MDB_EVIDENCE" ||
            embedded_snapshot.get_type() != Variant::BOOL || (bool)embedded_snapshot ||
            !valid_sha256((String)source.get("resource_inventory_sha256", String())) ||
            !valid_sha256((String)source.get("mac_sha256", String())) ||
            (!p_expected_mac_sha.is_empty() && source.get("mac_sha256", String()) != p_expected_mac_sha)) {
        r_error = "Native V3 sidecar schema/graph/source identity invalid.";
        return false;
    }
    // Newer V3 documents also pin individual binary companions. Older
    // already-generated V3 sidecars may contain only the aggregate inventory
    // digest; never interpret an invalid *present* map as valid provenance.
    const Variant raw_hashes = source.get("resource_sha256_by_name", Variant());
    if (raw_hashes.get_type() != Variant::NIL) {
        const Variant raw_names = source.get("resource_names", Variant());
        if (raw_hashes.get_type() != Variant::DICTIONARY ||
                raw_names.get_type() != Variant::ARRAY) {
            r_error = "Native V3 per-companion SHA provenance must be a typed name/hash map.";
            return false;
        }
        const Dictionary hashes = raw_hashes;
        const Array names = raw_names;
        if (names.is_empty() || names.size() > 2048 || hashes.size() != names.size() ||
                hashes.get(source.get("mac_name", String()), String()) != source.get("mac_sha256", String())) {
            r_error = "Native V3 per-companion SHA inventory is incomplete or inconsistent.";
            return false;
        }
        for (int i = 0; i < names.size(); i++) {
            if (names[i].get_type() != Variant::STRING ||
                    !valid_sha256((String)hashes.get(names[i], String()))) {
                r_error = "Native V3 per-companion SHA entry is missing or invalid.";
                return false;
            }
        }
    }
    return true;
}

bool EDF6NativeSourceBindings::copy_verified_v3(const String &p_source_path,
        const String &p_expected_sha, const String &p_new_res_json_path, String &r_error) {
    if (!valid_sha256(p_expected_sha) || !p_new_res_json_path.begins_with("res://") ||
            !p_new_res_json_path.to_lower().ends_with(".json") ||
            FileAccess::exists(p_new_res_json_path)) {
        r_error = "Native source metadata companion must be a fresh res:// .json path.";
        return false;
    }
    Ref<FileAccess> source = FileAccess::open(p_source_path, FileAccess::READ);
    if (source.is_null() || source->get_length() <= 0 ||
            source->get_length() > 128LL * 1024 * 1024 ||
            FileAccess::get_sha256(p_source_path).to_lower() != p_expected_sha) {
        r_error = "Original V3 source metadata is missing, oversized or changed since validation.";
        return false;
    }
    Ref<FileAccess> destination = FileAccess::open(p_new_res_json_path, FileAccess::WRITE);
    if (destination.is_null()) {
        r_error = "Could not create the new project-local native V3 metadata companion.";
        return false;
    }
    Vector<uint8_t> buffer;
    const Error alloc_error = buffer.resize(64 * 1024);
    bool valid = alloc_error == OK;
    int64_t remaining = source->get_length();
    while (valid && remaining > 0) {
        const int chunk = (int)MIN(remaining, (int64_t)buffer.size());
        if (source->get_buffer(buffer.ptrw(), chunk) != (uint64_t)chunk) {
            valid = false;
            break;
        }
        destination->store_buffer(buffer.ptr(), chunk);
        if (destination->get_error() != OK) {
            valid = false;
            break;
        }
        remaining -= chunk;
    }
    destination->close();
    source->close();
    if (valid) valid = FileAccess::get_sha256(p_new_res_json_path).to_lower() == p_expected_sha;
    if (!valid) {
        const String absolute_path = ProjectSettings::get_singleton()->globalize_path(p_new_res_json_path);
        const Error cleanup = DirAccess::remove_absolute(absolute_path);
        r_error = cleanup == OK ?
                "Native source metadata copy failed SHA/IO verification; incomplete companion removed." :
                "Native source metadata copy failed and its incomplete companion could not be removed.";
        return false;
    }
    return true;
}
