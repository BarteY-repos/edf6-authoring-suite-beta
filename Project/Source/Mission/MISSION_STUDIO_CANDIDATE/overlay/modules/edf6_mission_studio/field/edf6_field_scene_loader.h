#pragma once

#include "core/string/ustring.h"
#include "core/templates/vector.h"

class Node3D;

namespace EDF6FieldSceneLoader {

struct ResourceNames {
    // Source FMB identity used only for preview/root naming. Keep separate from
    // field_stem because sub-FMB assets may intentionally sample map-level
    // texture arrays with a different stem.
    String source_stem;
    String field_stem;
    String color_entry_name;
    String normal_entry_name;
};

struct BuildResult {
    Node3D *root = nullptr;
    int wrapper_count = 0;
    int mesh_chunk_count = 0;
    int surface_count = 0;
    String resolved_color_entry;
    String resolved_normal_entry;
    bool valid = false;
    String error;
};

BuildResult build_from_bytes(
        const Vector<uint8_t> &p_fmb_data,
        const Vector<uint8_t> &p_rab_data,
        const ResourceNames &p_names);

BuildResult build_from_files(
        const String &p_fmb_path,
        const String &p_rab_path,
        const ResourceNames &p_names);

// Fail closed before interpreting an imported Field scene's native receipts.
// The caller supplies the loose FMB/RAB; retail paths are not serialized.
bool validate_loose_source_receipts(
        const Node3D *p_field_root,
        const String &p_fmb_path,
        const String &p_rab_path,
        String &r_error);

// Use an already-loaded RAB when a native MAC preview resolves a loose FMB.
// Avoids reopening and duplicating the map's large RAB for each Field placement.
BuildResult build_from_fmb_file_and_rab_bytes(
        const String &p_fmb_path,
        const Vector<uint8_t> &p_rab_data,
        const ResourceNames &p_names);

BuildResult build_from_cpk_exact_paths(
        const String &p_cpk_path,
        const String &p_fmb_virtual_path,
        const String &p_rab_virtual_path,
        const ResourceNames &p_names);

BuildResult build_from_two_cpks_exact_paths(
        const String &p_fmb_cpk_path,
        const String &p_fmb_virtual_path,
        const String &p_rab_cpk_path,
        const String &p_rab_virtual_path,
        const ResourceNames &p_names);

} // namespace EDF6FieldSceneLoader
