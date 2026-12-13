#pragma once

#include "core/string/ustring.h"
#include "core/variant/dictionary.h"

// Shared, bounded NAT-09.2 V3 sidecar intake for both scene materialization and
// post-Undo read-only transform projection. No binary decode or mutation.
namespace EDF6NativeSourceBindings {
bool valid_sha256(const String &p_sha);
// Godot's JSON parser represents numeric literals as FLOAT. Accept only
// exactly integral, bounded INT/FLOAT values for V3 record indices/counts.
bool exact_int32(const Variant &p_value, int &r_value);
// Check canonical source float32 literals despite Godot's finite decimal-JSON
// parse rounding, then return the exact binary32 value for K8 serialization.
bool source_float32(const Variant &p_value, float &r_value);
bool load_v3(const String &p_path, const String &p_expected_sidecar_sha,
        const String &p_expected_mac_sha, Dictionary &r_doc,
        String &r_sidecar_sha, String &r_error);

// NAT-09.5: preserve the validated metadata beside the owned Godot scene.
// This copies no EDF6 binary and refuses existing destinations. Original
// .MAC/.RAB inputs are not needed merely to reopen the saved scene.
bool copy_verified_v3(const String &p_source_path, const String &p_expected_sha,
        const String &p_new_res_json_path, String &r_error);
}
