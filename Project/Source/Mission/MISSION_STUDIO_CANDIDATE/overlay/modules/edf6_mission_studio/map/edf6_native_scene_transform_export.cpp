#include "edf6_native_scene_transform_export.h"

#include "edf6_map_authoring_nodes.h"
#include "edf6_native_source_binding_store.h"
#include "../core/edf6_map_rotation_math.h"

#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/math/math_funcs.h"
#include "core/templates/local_vector.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/3d/node_3d.h"
#include "scene/resources/material.h"
#include "scene/resources/mesh.h"

#include <cmath>

namespace {

static bool _source_vec3(const Variant &p_value, double r_out[3]) {
    if (p_value.get_type() != Variant::ARRAY) return false;
    const Array values = p_value;
    if (values.size() != 3) return false;
    for (int k = 0; k < 3; k++) {
        float exact = 0.0f;
        if (!EDF6NativeSourceBindings::source_float32(values[k], exact)) return false;
        r_out[k] = (double)exact;
    }
    return true;
}

static bool _basis_matches(const EDF6MapRotation::Columns &p_expected,
        const EDF6MapRotation::Columns &p_actual) {
    const double *a[3] = {p_expected.x, p_expected.y, p_expected.z};
    const double *b[3] = {p_actual.x, p_actual.y, p_actual.z};
    for (int c = 0; c < 3; c++) for (int k = 0; k < 3; k++) {
        if (!std::isfinite(b[c][k]) || std::fabs(a[c][k] - b[c][k]) > 0.00002) return false;
    }
    return true;
}

static EDF6MapRotation::Columns _columns_from_basis(const Basis &p_basis) {
    const Vector3 x = p_basis.get_column(0);
    const Vector3 y = p_basis.get_column(1);
    const Vector3 z = p_basis.get_column(2);
    return {{(double)x.x, (double)x.y, (double)x.z},
            {(double)y.x, (double)y.y, (double)y.z},
            {(double)z.x, (double)z.y, (double)z.z}};
}

static bool _collect_scene_objects(EDF6MapProject3D *p_root, int p_count,
        Vector<EDF6MapObject3D *> &r_objects, String &r_error) {
    static const char *group_names[3] = {
        "Imported Native Props", "Imported Field (Read Only)", "Imported Unresolved (Read Only)"
    };
    if (p_root->get_child_count(false) != 3 || p_count < 1 || p_count > 20000 ||
            r_objects.resize(p_count) != OK) {
        r_error = "Native scene structure/count changed or exceeds bounded MAPB limit.";
        return false;
    }
    for (int i = 0; i < p_count; i++) r_objects.write[i] = nullptr;
    for (int g = 0; g < 3; g++) {
        Node *group = p_root->get_child(g, false);
        if (group->get_name() != group_names[g] || !Object::cast_to<Node3D>(group)) {
            r_error = "Native imported scene groups were replaced or reordered.";
            return false;
        }
        for (int j = 0; j < group->get_child_count(); j++) {
            EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(group->get_child(j));
            if (!object || object->get_object_kind() != "native_imported_v1") {
                r_error = "Structural edits or authored objects are not supported by the transform-only K8 patch.";
                return false;
            }
            const String id = object->get_instance_id();
            if (!id.begins_with("MAPB_T2_") || id.length() != 16) {
                r_error = "Imported object record ID was changed.";
                return false;
            }
            const String ordinal = id.substr(8);
            for (int k = 0; k < ordinal.length(); k++) {
                if (ordinal[k] < '0' || ordinal[k] > '9') {
                    r_error = "Imported object record ID is not a decimal MAPB index.";
                    return false;
                }
            }
            const int index = ordinal.to_int();
            if (index < 0 || index >= p_count || r_objects[index]) {
                r_error = "Duplicate or out-of-range imported MAPB object.";
                return false;
            }
            r_objects.write[index] = object;
        }
    }
    for (int i = 0; i < p_count; i++) {
        if (!r_objects[i]) {
            r_error = vformat("Missing imported MAPB object #%d.", i);
            return false;
        }
    }
    return true;
}

static bool _collect_noao_scalar(Node *p_node, const StringName &p_uniform,
        bool &r_seen, double &r_scalar, String &r_error) {
    MeshInstance3D *visual = Object::cast_to<MeshInstance3D>(p_node);
    if (visual && visual->get_mesh().is_valid()) {
        const int surfaces = visual->get_mesh()->get_surface_count();
        for (int s = 0; s < surfaces; s++) {
            const Ref<ShaderMaterial> material = visual->get_active_material(s);
            if (material.is_null() || !material->get_name().contains("snd_Map_Object_NoAO")) {
                r_error = "Native material export requires the original snd_Map_Object_NoAO ShaderMaterial.";
                return false;
            }
            const Variant value = material->get_shader_parameter(p_uniform);
            if (value.get_type() != Variant::FLOAT) {
                r_error = "Native NoAO ShaderMaterial scalar is missing or has the wrong type.";
                return false;
            }
            const double scalar = (double)value;
            if (!std::isfinite(scalar) || scalar < 0.0 || scalar > 1.0 ||
                    !std::isfinite((double)(float)scalar)) {
                r_error = "Native material scalar must be finite and within [0,1].";
                return false;
            }
            if (r_seen && std::fabs(r_scalar - scalar) > 0.000001) {
                r_error = "Native model material surfaces have divergent scalar values.";
                return false;
            }
            r_scalar = scalar;
            r_seen = true;
        }
    }
    for (int i = 0; i < p_node->get_child_count(); i++) {
        if (!_collect_noao_scalar(p_node->get_child(i), p_uniform, r_seen, r_scalar, r_error)) {
            return false;
        }
    }
    return true;
}

} // namespace

bool EDF6NativeSceneTransformExport::write_k8_patch(EDF6MapProject3D *p_root,
        const String &p_new_json_path, String &r_error) {
    r_error = String();
    if (!p_root || !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_bindings_sha256()) ||
            !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_mac_sha256()) ||
            !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_rab_sha256()) ||
            p_root->get_native_source_bindings_path().is_empty()) {
        r_error = "Only a NAT-09.3 imported scene with intact source SHA bindings is exportable.";
        return false;
    }
    if (!p_new_json_path.to_lower().ends_with(".json") || p_new_json_path.is_empty() ||
            FileAccess::exists(p_new_json_path)) {
        r_error = "Choose a new .json destination; existing patch files are never overwritten.";
        return false;
    }
    Dictionary doc;
    String sidecar_sha;
    if (!EDF6NativeSourceBindings::load_v3(p_root->get_native_source_bindings_path(),
            p_root->get_native_source_bindings_sha256(), p_root->get_native_source_mac_sha256(),
            doc, sidecar_sha, r_error)) return false;
    // NAT-09.2e: reopening an imported scene need not keep the original RAB
    // on disk, but a newer V3 pins that companion by filename and SHA.
    // Reject relabeled scene metadata instead of silently downgrading the
    // stronger import-time RAB provenance when exporting a K8 patch.
    const Dictionary source = doc.get("source", Dictionary());
    const Variant raw_companions = source.get("resource_sha256_by_name", Variant());
    if (raw_companions.get_type() == Variant::DICTIONARY) {
        const String rab_path = p_root->get_meta(SNAME("edf6_native_original_rab_path"), String());
        const Dictionary companions = raw_companions;
        if (rab_path.is_empty() ||
                companions.get(rab_path.get_file(), String()) != p_root->get_native_source_rab_sha256()) {
            r_error = "Imported scene RAB SHA metadata no longer matches its source-bound V3 companion.";
            return false;
        }
    }
    const Variant source_rows = doc.get("bindings", Variant());
    const Variant source_count = doc.get("binding_count", Variant());
    int count = -1;
    if (source_rows.get_type() != Variant::ARRAY ||
            !EDF6NativeSourceBindings::exact_int32(source_count, count)) {
        r_error = "NAT-09.2 V3 source has no valid ordered MAPB bindings.";
        return false;
    }
    const Array rows = source_rows;
    if (count != rows.size()) {
        r_error = "V3 binding count does not match source rows.";
        return false;
    }
    Vector<EDF6MapObject3D *> objects;
    if (!_collect_scene_objects(p_root, count, objects, r_error)) return false;

    // Scene transforms, including any parent group changes, are the ONLY
    // mutable placement values. No secondary translation/rotation state.
    const Transform3D root_to_map = p_root->get_global_transform().affine_inverse();
    Array edits;
    for (int i = 0; i < count; i++) {
        if (rows[i].get_type() != Variant::DICTIONARY) {
            r_error = vformat("Invalid source MAPB binding row #%d.", i);
            return false;
        }
        const Dictionary row = rows[i];
        EDF6MapObject3D *object = objects[i];
        const String id = vformat("MAPB_T2_%08d", i);
        const Dictionary opaque = row.get("opaque_source_record_hashes", Dictionary());
        const String capability = object->get_meta(SNAME("edf6_native_transform_capability"), String());
        int row_index = -1;
        if (!EDF6NativeSourceBindings::exact_int32(row.get("mapb_index", Variant()), row_index) ||
                row_index != i ||
                row.get("record_id", String()) != id ||
                row.get("source_mac_sha256", String()) != p_root->get_native_source_mac_sha256() ||
                object->get_meta(SNAME("edf6_native_source_record_id"), String()) != id ||
                object->get_meta(SNAME("edf6_native_asset_name"), String()) != row.get("asset_name", String()) ||
                object->get_meta(SNAME("edf6_native_asset_role"), String()) != row.get("asset_role", String()) ||
                !EDF6NativeSourceBindings::valid_sha256((String)opaque.get("mapb_t2_row_sha256", String())) ||
                !EDF6NativeSourceBindings::valid_sha256((String)opaque.get("mapo_object_row_sha256", String())) ||
                (capability != "TRANSFORM_ONLY_SOURCE_BOUND" && capability != "READ_ONLY_INCOMPLETE_SOURCE")) {
            r_error = vformat("Imported MAPB source record #%d is incomplete or relabeled.", i);
            return false;
        }
        double old_pos[3];
        double old_rot[3];
        const Array original_position = row.get("original_position", Array());
        const Array original_rotation = row.get("original_rotation_deg", Array());
        if (!_source_vec3(original_position, old_pos) || !_source_vec3(original_rotation, old_rot)) {
            r_error = vformat("Invalid exact float32 source transform at MAPB #%d.", i);
            return false;
        }
        Array canonical_position;
        Array canonical_rotation;
        for (int k = 0; k < 3; k++) {
            canonical_position.push_back(old_pos[k]);
            canonical_rotation.push_back(old_rot[k]);
        }
        const Transform3D in_map = root_to_map * object->get_global_transform();
        const EDF6MapRotation::Columns actual = _columns_from_basis(in_map.basis);
        if (!EDF6MapRotation::is_rigid_basis(actual)) {
            r_error = vformat("MAPB #%d has unsupported non-rigid scale/shear/reflection.", i);
            return false;
        }
        const EDF6MapRotation::Columns original_basis =
                EDF6MapRotation::columns_from_degrees(old_rot[0], old_rot[1], old_rot[2]);
        const bool orientation_changed = !_basis_matches(original_basis, actual);
        EDF6MapRotation::Degrees projected = {old_rot[0], old_rot[1], old_rot[2]};
        if (orientation_changed && !EDF6MapRotation::degrees_from_columns_near(
                actual, {old_rot[0], old_rot[1], old_rot[2]}, projected)) {
            r_error = vformat("MAPB #%d has scaling, shearing, reflection or ambiguous singular rotation; K8 only supports position and rotation.", i);
            return false;
        }
        Array new_pos;
        bool position_changed = false;
        for (int k = 0; k < 3; k++) {
            const double coordinate = (double)in_map.origin[k];
            if (!std::isfinite(coordinate) || !std::isfinite((double)(float)coordinate)) {
                r_error = vformat("MAPB #%d position cannot be represented as a float32 XYZ.", i);
                return false;
            }
            const float quantized = (float)coordinate;
            const bool changed = quantized != (float)old_pos[k];
            new_pos.push_back(changed ? Variant((double)quantized) : Variant(old_pos[k]));
            position_changed |= changed;
        }
        // Godot Array is shared on copy. Clearing the edited Euler array must
        // never overwrite the original source angles in the K8 precondition.
        Array new_rot = canonical_rotation.duplicate();
        if (orientation_changed) {
            const double new_angles[3] = {projected.rx, projected.ry, projected.rz};
            new_rot.clear();
            for (int k = 0; k < 3; k++) {
                if (!std::isfinite(new_angles[k]) || !std::isfinite((double)(float)new_angles[k])) {
                    r_error = vformat("MAPB #%d rotation cannot be represented as float32 degrees.", i);
                    return false;
                }
                new_rot.push_back((double)(float)new_angles[k]);
            }
        }
        if (!position_changed && !orientation_changed) continue;
        const String role = row.get("asset_role", String());
        const bool unverified_group = object->get_parent()->get_name() == StringName("Imported Unresolved (Read Only)");
        if (capability != "TRANSFORM_ONLY_SOURCE_BOUND" || object->has_meta(SNAME("_edit_lock_")) ||
                role == "FIELD" || unverified_group) {
            r_error = vformat("MAPB #%d is read-only: its source model graph is incomplete.", i);
            return false;
        }
        Dictionary edit;
        edit["index"] = i;
        edit["asset_name"] = row["asset_name"];
        edit["original_position"] = canonical_position;
        edit["original_rotation_deg"] = canonical_rotation;
        edit["position"] = new_pos;
        edit["rotation_deg"] = new_rot;
        edits.push_back(edit);
    }

    Dictionary patch;
    patch["schema"] = "edf6-native-mapb-transform-edits-v1";
    patch["source_mac_sha256"] = p_root->get_native_source_mac_sha256();
    patch["source_placement_count"] = count;
    patch["edits"] = edits;
    // K8 compares the original float32 values exactly. Godot's JSON full
    // precision flag is required; ordinary shortest formatting loses digits.
    const String serialized = JSON::stringify(patch, "  ", true, true) + "\n";
    Ref<FileAccess> output = FileAccess::open(p_new_json_path, FileAccess::WRITE);
    if (output.is_null()) {
        r_error = "Cannot create the requested new K8 transform patch file.";
        return false;
    }
    output->store_string(serialized);
    const Error write_error = output->get_error();
    output->close();
    if (write_error != OK) {
        r_error = "K8 JSON patch write failed; do not use the partial file.";
        return false;
    }
    return true;
}

// NAT-13.6: preserve Godot's ordinary SceneTree Duplicate/Delete UX. A
// source-owned scene is allowed to differ in exactly ONE record count, with
// every surviving source record otherwise byte-transform-identical to V3.
// This emits an intent JSON for the existing R82 Python structural builders;
// it never writes, moves, deletes or encodes EDF6 binary resources.
bool EDF6NativeSceneTransformExport::write_structural_action(EDF6MapProject3D *p_root,
        const String &p_new_json_path, String &r_error) {
    r_error = String();
    if (!p_root || !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_bindings_sha256()) ||
            !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_mac_sha256()) ||
            !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_rab_sha256()) ||
            p_root->get_native_source_bindings_path().is_empty()) {
        r_error = "NAT-13 needs an intact native source-bound V3 imported scene.";
        return false;
    }
    if (p_new_json_path.is_empty() || !p_new_json_path.to_lower().ends_with(".json") ||
            FileAccess::exists(p_new_json_path)) {
        r_error = "Choose a new .json action destination; never overwrite an existing file.";
        return false;
    }
    Dictionary doc;
    String actual_v3_sha;
    if (!EDF6NativeSourceBindings::load_v3(
            p_root->get_native_source_bindings_path(), p_root->get_native_source_bindings_sha256(),
            p_root->get_native_source_mac_sha256(), doc, actual_v3_sha, r_error)) {
        return false;
    }
    // Match the existing K8 provenance contract: the scene and source V3
    // must also agree on the immutable RAB companion, even when the original
    // compiled family is no longer present beside the imported scene.
    const Dictionary source = doc.get("source", Dictionary());
    const Variant raw_companions = source.get("resource_sha256_by_name", Variant());
    if (raw_companions.get_type() == Variant::DICTIONARY) {
        const String rab_path = p_root->get_meta(SNAME("edf6_native_original_rab_path"), String());
        const Dictionary companions = raw_companions;
        if (rab_path.is_empty() ||
                companions.get(rab_path.get_file(), String()) != p_root->get_native_source_rab_sha256()) {
            r_error = "Imported native structural scene RAB SHA metadata no longer matches its source V3.";
            return false;
        }
    }
    const Variant raw_count = doc.get("binding_count", Variant());
    const Variant raw_bindings = doc.get("bindings", Variant());
    int source_count = -1;
    if (raw_bindings.get_type() != Variant::ARRAY ||
            !EDF6NativeSourceBindings::exact_int32(raw_count, source_count)) {
        r_error = "Invalid native V3 ordered source record count.";
        return false;
    }
    const Array bindings = raw_bindings;
    if (source_count < 2 || source_count > 4096 || bindings.size() != source_count ||
            p_root->get_child_count(false) != 3) {
        r_error = "Native scene structure and V3 source cardinality are not bounded.";
        return false;
    }

    static const char *group_names[3] = {
        "Imported Native Props", "Imported Field (Read Only)", "Imported Unresolved (Read Only)"
    };
    Vector<EDF6MapObject3D *> first;
    Vector<EDF6MapObject3D *> second;
    Vector<int> additional_indices;
    Vector<EDF6MapObject3D *> additional_nodes;
    if (first.resize(source_count) != OK || second.resize(source_count) != OK) {
        r_error = "Unable to allocate native source record identity table.";
        return false;
    }
    for (int i = 0; i < source_count; i++) {
        first.write[i] = nullptr;
        second.write[i] = nullptr;
    }
    int actual_count = 0;
    for (int g = 0; g < 3; g++) {
        Node *group = p_root->get_child(g, false);
        if (group->get_name() != group_names[g] || !Object::cast_to<Node3D>(group)) {
            r_error = "Native imported SceneTree groups were changed.";
            return false;
        }
        for (int j = 0; j < group->get_child_count(); j++) {
            EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(group->get_child(j));
            if (!object || object->get_object_kind() != "native_imported_v1") {
                r_error = "NAT-13 accepts only existing native imported EDF6MapObject3D children.";
                return false;
            }
            const String id = object->get_instance_id();
            if (!id.begins_with("MAPB_T2_") || id.length() != 16) {
                r_error = "Native scene has an added object without source MAPB identity.";
                return false;
            }
            const String ordinal = id.substr(8);
            for (int k = 0; k < ordinal.length(); k++) {
                if (ordinal[k] < '0' || ordinal[k] > '9') {
                    r_error = "Native source ordinal is not an exact decimal identifier.";
                    return false;
                }
            }
            const int index = ordinal.to_int();
            if (index < 0 || index >= source_count || bindings[index].get_type() != Variant::DICTIONARY) {
                r_error = "Native object identity is outside the verified V3 MAPB source.";
                return false;
            }
            const Dictionary row = bindings[index];
            int bound_index = -1;
            if (!EDF6NativeSourceBindings::exact_int32(row.get("mapb_index", Variant()), bound_index) ||
                    bound_index != index || row.get("record_id", String()) != id ||
                    row.get("source_mac_sha256", String()) != p_root->get_native_source_mac_sha256() ||
                    object->get_meta(SNAME("edf6_native_source_record_id"), String()) != id ||
                    object->get_meta(SNAME("edf6_native_asset_name"), String()) != row.get("asset_name", String()) ||
                    object->get_meta(SNAME("edf6_native_asset_role"), String()) != row.get("asset_role", String())) {
                r_error = vformat("MAPB source record %d metadata does not match V3.", index);
                return false;
            }
            // The NAT-09.3 importer deliberately leaves these authored-only
            // properties at EDF6MapObject3D defaults. NAT-13 writes native
            // placement structure, not an asset/profile/collision/nav update.
            // Reject any such inspector edits rather than silently dropping
            // them from the resulting compiled family.
            if (!object->get_asset_id().is_empty() ||
                    object->get_native_profile_key() != "parkbench" ||
                    object->get_collision_mode() != "render_mesh" ||
                    object->get_navigation_group() != "ground") {
                r_error = vformat("Native MAPB source record %d has an authored asset/profile/collision/navigation edit that NAT-13 cannot serialize.", index);
                return false;
            }
            if (!first[index]) {
                first.write[index] = object;
            } else if (!second[index]) {
                second.write[index] = object;
            } else {
                if (additional_nodes.size() >= 32) {
                    r_error = "Native scene has more than 32 repeated-source Duplicates.";
                    return false;
                }
                additional_indices.push_back(index);
                additional_nodes.push_back(object);
            }
            actual_count++;
        }
    }
    // Either 1–32 removed originals or 1–32 clones. Never combine both.
    // The already existing R82 writer handles all native pointer reconstruction.
    const bool deleting = actual_count < source_count;
    if (actual_count < 2 ||
            actual_count < source_count - 32 ||
            actual_count > source_count + 32 || actual_count > 4096) {
        r_error = "NAT-13 requires 1–32 native source Deletes or Duplicates, with at least two surviving sources.";
        return false;
    }
    const Transform3D root_to_map = p_root->get_global_transform().affine_inverse();
    Vector<int> deleted_indices;
    Vector<int> relink_targets;
    Vector<int> relink_donors;
    Vector<int> duplicate_indices;
    Vector<EDF6MapObject3D *> duplicate_nodes;
    for (int i = 0; i < source_count; i++) {
        if (bindings[i].get_type() != Variant::DICTIONARY) {
            r_error = "Native V3 source binding row is not a dictionary.";
            return false;
        }
        const Dictionary row = bindings[i];
        double old_pos[3];
        double old_rot[3];
        if (!_source_vec3(row.get("original_position", Variant()), old_pos) ||
                !_source_vec3(row.get("original_rotation_deg", Variant()), old_rot)) {
            r_error = vformat("Invalid native float32 source transform #%d.", i);
            return false;
        }
        const EDF6MapRotation::Columns original_basis =
                EDF6MapRotation::columns_from_degrees(old_rot[0], old_rot[1], old_rot[2]);
        auto matches_original = [&](EDF6MapObject3D *p_object) -> bool {
            if (!p_object) return false;
            const Transform3D local = root_to_map * p_object->get_global_transform();
            if (!_basis_matches(original_basis, _columns_from_basis(local.basis))) return false;
            for (int k = 0; k < 3; k++) {
                if (!std::isfinite((double)local.origin[k]) ||
                        (float)local.origin[k] != (float)old_pos[k]) return false;
            }
            return true;
        };
        if (deleting && !first[i]) {
            if (deleted_indices.size() >= 32 || row.get("asset_role", String()) != "MODEL") {
                r_error = "Batch Delete permits only 1–32 native MODEL source placements.";
                return false;
            }
            deleted_indices.push_back(i);
            continue;
        }
        if (!first[i]) {
            r_error = "One or more original native source objects are missing from the scene.";
            return false;
        }
        if (second[i]) {
            if (actual_count <= source_count ||
                    // NB-3.3: STRUCTURE (.mosb) donors are exported too; the native
                    // publisher (native_retail_duplicate) or the compiled R82 gate
                    // decides whether the donor's MAPO graph can be copied.
                    (row.get("asset_role", String()) != "MODEL" && row.get("asset_role", String()) != "STRUCTURE" && row.get("asset_role", String()) != "TREE_TRUNK") ||
                    first[i]->get_parent()->get_name() != StringName("Imported Native Props") ||
                    second[i]->get_parent()->get_name() != StringName("Imported Native Props") ||
                    first[i]->get_meta(SNAME("edf6_native_transform_capability"), String()) != "TRANSFORM_ONLY_SOURCE_BOUND" ||
                    second[i]->get_meta(SNAME("edf6_native_transform_capability"), String()) != "TRANSFORM_ONLY_SOURCE_BOUND" ||
                    first[i]->has_meta(SNAME("_edit_lock_")) ||
                    second[i]->has_meta(SNAME("_edit_lock_")) ||
                    !first[i]->get_native_model_relink_donor_record_id().is_empty() ||
                    !second[i]->get_native_model_relink_donor_record_id().is_empty()) {
                r_error = "Native Duplicate donor is incomplete, locked or not an editable MODEL/STRUCTURE/TREE.";
                return false;
            }
            const bool a_original = matches_original(first[i]);
            const bool b_original = matches_original(second[i]);
            if (!a_original && !b_original) {
                r_error = "Duplicate cannot identify an unchanged original source placement.";
                return false;
            }
            duplicate_indices.push_back(i);
            duplicate_nodes.push_back(a_original ? second[i] : first[i]);
            for (int extra = 0; extra < additional_nodes.size(); extra++) {
                if (additional_indices[extra] != i) continue;
                EDF6MapObject3D *additional = additional_nodes[extra];
                if (additional->get_parent()->get_name() != StringName("Imported Native Props") ||
                        additional->get_meta(SNAME("edf6_native_transform_capability"), String()) != "TRANSFORM_ONLY_SOURCE_BOUND" ||
                        additional->has_meta(SNAME("_edit_lock_")) ||
                        !additional->get_native_model_relink_donor_record_id().is_empty()) {
                    r_error = "Repeated native source Duplicate is read-only, moved or mixed with Model Relink.";
                    return false;
                }
                duplicate_indices.push_back(i);
                duplicate_nodes.push_back(additional);
            }
        } else if (!matches_original(first[i])) {
            r_error = vformat("Source placement #%d has an additional transform edit; NAT-13 accepts only structural actions.", i);
            return false;
        }
        if (first[i]) {
            const String donor_id = first[i]->get_native_model_relink_donor_record_id();
            if (!donor_id.is_empty()) {
                if (row.get("asset_role", String()) != "MODEL" ||
                        first[i]->get_parent()->get_name() != StringName("Imported Native Props") ||
                        first[i]->get_meta(SNAME("edf6_native_transform_capability"), String()) != "TRANSFORM_ONLY_SOURCE_BOUND" ||
                        first[i]->has_meta(SNAME("_edit_lock_")) ||
                        !donor_id.begins_with("MAPB_T2_") || donor_id.length() != 16) {
                    r_error = "Native model Relink requires an editable MODEL and exact donor MAPB_T2_XXXXXXXX ID.";
                    return false;
                }
                const String ordinal = donor_id.substr(8);
                for (int k = 0; k < ordinal.length(); k++) {
                    if (ordinal[k] < '0' || ordinal[k] > '9') {
                        r_error = "Native model Relink donor ID must have eight decimal digits.";
                        return false;
                    }
                }
                const int donor_index = ordinal.to_int();
                if (donor_index == i || donor_index < 0 || donor_index >= source_count ||
                        bindings[donor_index].get_type() != Variant::DICTIONARY ||
                        !first[donor_index]) {
                    r_error = "Native model Relink donor is self-linked, missing or outside source V3.";
                    return false;
                }
                const Dictionary donor_row = bindings[donor_index];
                int donor_bound_index = -1;
                if (!EDF6NativeSourceBindings::exact_int32(donor_row.get("mapb_index", Variant()), donor_bound_index) ||
                        donor_bound_index != donor_index || donor_row.get("record_id", String()) != donor_id ||
                        donor_row.get("source_mac_sha256", String()) != p_root->get_native_source_mac_sha256() ||
                        donor_row.get("asset_role", String()) != "MODEL" ||
                        first[donor_index]->get_parent()->get_name() != StringName("Imported Native Props") ||
                        first[donor_index]->get_meta(SNAME("edf6_native_transform_capability"), String()) != "TRANSFORM_ONLY_SOURCE_BOUND" ||
                        first[donor_index]->has_meta(SNAME("_edit_lock_"))) {
                    r_error = "Native model Relink donor lacks exact editable original MODEL source binding.";
                    return false;
                }
                relink_targets.push_back(i);
                relink_donors.push_back(donor_index);
            }
        }
    }
    if (deleting && (deleted_indices.size() != source_count - actual_count ||
            !duplicate_nodes.is_empty())) {
        r_error = "Native batch Delete has missing ownership, added clones or mixed edits.";
        return false;
    }
    if (!deleting &&
            duplicate_nodes.size() != actual_count - source_count) {
        r_error = "Native batch has missing originals, excess Duplicates or mixed structural edits.";
        return false;
    }
    if (!relink_targets.is_empty() && (actual_count != source_count ||
            !deleted_indices.is_empty() || !duplicate_nodes.is_empty())) {
        r_error = "Native MODEL Relink cannot be combined with Delete or Duplicate.";
        return false;
    }
    if (actual_count == source_count && relink_targets.is_empty()) {
        r_error = "No native structural edit was found; use the existing K8 action for transforms.";
        return false;
    }
    Dictionary action;
    action["source_mac_sha256"] = p_root->get_native_source_mac_sha256();
    action["source_bindings_sha256"] = p_root->get_native_source_bindings_sha256();
    action["source_placement_count"] = source_count;
    if (!relink_targets.is_empty()) {
        Array replacements;
        for (int n = 0; n < relink_targets.size(); n++) {
            const int target_index = relink_targets[n];
            const int donor_index = relink_donors[n];
            const Dictionary target_row = bindings[target_index];
            const Dictionary donor_row = bindings[donor_index];
            Dictionary replacement;
            replacement["operation"] = "relink_model";
            replacement["source_index"] = target_index;
            replacement["source_record_id"] = target_row["record_id"];
            replacement["asset_name"] = target_row["asset_name"];
            replacement["asset_role"] = "MODEL";
            replacement["donor_source_index"] = donor_index;
            replacement["donor_source_record_id"] = donor_row["record_id"];
            replacement["donor_asset_name"] = donor_row["asset_name"];
            replacements.push_back(replacement);
        }
        action["schema"] = "EDF6_NAT13_SOURCE_SCENE_RELINK_MODELS_V1";
        action["status"] = "SOURCE_BOUND_MODEL_RELINK_NOT_BINARY_OUTPUT";
        action["operations"] = replacements;
    } else if (deleting) {
        if (deleted_indices.size() == 1) {
            const int deleted_index = deleted_indices[0];
            const Dictionary source_row = bindings[deleted_index];
            action["schema"] = "EDF6_NAT13_SOURCE_SCENE_STRUCTURAL_V1";
            action["status"] = "SOURCE_BOUND_SINGLE_OPERATION_NOT_BINARY_OUTPUT";
            action["operation"] = "delete_shared";
            action["source_index"] = deleted_index;
            action["source_record_id"] = source_row["record_id"];
            action["asset_name"] = source_row["asset_name"];
            action["asset_role"] = source_row["asset_role"];
        } else {
            Array removals;
            for (int n = 0; n < deleted_indices.size(); n++) {
                const int deleted_index = deleted_indices[n];
                const Dictionary source_row = bindings[deleted_index];
                Dictionary removal;
                removal["operation"] = "delete_shared";
                removal["source_index"] = deleted_index;
                removal["source_record_id"] = source_row["record_id"];
                removal["asset_name"] = source_row["asset_name"];
                removal["asset_role"] = source_row["asset_role"];
                removals.push_back(removal);
            }
            action["schema"] = "EDF6_NAT13_SOURCE_SCENE_DELETE_BATCH_V1";
            action["status"] = "SOURCE_BOUND_BATCH_DELETE_NOT_BINARY_OUTPUT";
            action["operations"] = removals;
        }
    } else {
        Array additions;
        for (int n = 0; n < duplicate_nodes.size(); n++) {
            const int index = duplicate_indices[n];
            EDF6MapObject3D *clone = duplicate_nodes[n];
            const Dictionary source_row = bindings[index];
            double old_angles[3];
            if (!_source_vec3(source_row.get("original_rotation_deg", Variant()), old_angles)) {
                r_error = "Native source Duplicate has invalid exact float32 rotation.";
                return false;
            }
            const Transform3D new_local = root_to_map * clone->get_global_transform();
            const EDF6MapRotation::Columns actual = _columns_from_basis(new_local.basis);
            if (!EDF6MapRotation::is_rigid_basis(actual)) {
                r_error = "Native Duplicate has unsupported scale, reflection or shear.";
                return false;
            }
            const EDF6MapRotation::Columns original = EDF6MapRotation::columns_from_degrees(
                    old_angles[0], old_angles[1], old_angles[2]);
            EDF6MapRotation::Degrees projected = {old_angles[0], old_angles[1], old_angles[2]};
            if (!_basis_matches(original, actual) && !EDF6MapRotation::degrees_from_columns_near(
                    actual, {old_angles[0], old_angles[1], old_angles[2]}, projected)) {
                r_error = "Native Duplicate rotation cannot be projected as unambiguous EDF6 XYZ degrees.";
                return false;
            }
            const double degrees[3] = {projected.rx, projected.ry, projected.rz};
            Array position;
            Array rotation;
            for (int k = 0; k < 3; k++) {
                const double pos = (double)new_local.origin[k];
                if (!std::isfinite(pos) || !std::isfinite((double)(float)pos) ||
                        !std::isfinite(degrees[k]) || !std::isfinite((double)(float)degrees[k])) {
                    r_error = "Native Duplicate position/rotation cannot be represented as float32.";
                    return false;
                }
                position.push_back((double)(float)pos);
                rotation.push_back((double)(float)degrees[k]);
            }
            Dictionary addition;
            addition["operation"] = "duplicate";
            addition["source_index"] = index;
            addition["source_record_id"] = source_row["record_id"];
            addition["asset_name"] = source_row["asset_name"];
            addition["asset_role"] = source_row["asset_role"];
            addition["position"] = position;
            addition["rotation_deg"] = rotation;
            addition["instance_id"] = vformat("godot_%d_%s", index,
                    String(clone->get_name()).sha256_text().substr(0, 12));
            additions.push_back(addition);
        }
        if (additions.size() == 1) {
            const Dictionary addition = additions[0];
            action["schema"] = "EDF6_NAT13_SOURCE_SCENE_STRUCTURAL_V1";
            action["status"] = "SOURCE_BOUND_SINGLE_OPERATION_NOT_BINARY_OUTPUT";
            action["operation"] = addition["operation"];
            action["source_index"] = addition["source_index"];
            action["source_record_id"] = addition["source_record_id"];
            action["asset_name"] = addition["asset_name"];
            action["asset_role"] = addition["asset_role"];
            action["position"] = addition["position"];
            action["rotation_deg"] = addition["rotation_deg"];
            action["instance_id"] = addition["instance_id"];
        } else {
            action["schema"] = "EDF6_NAT13_SOURCE_SCENE_DUPLICATE_BATCH_V1";
            action["status"] = "SOURCE_BOUND_BATCH_DUPLICATE_NOT_BINARY_OUTPUT";
            action["operations"] = additions;
        }
    }
    const String serialized = JSON::stringify(action, "  ", true, true) + "\n";
    Ref<FileAccess> output = FileAccess::open(p_new_json_path, FileAccess::WRITE);
    if (output.is_null()) {
        r_error = "Cannot create new native structural action JSON.";
        return false;
    }
    output->store_string(serialized);
    const Error err = output->get_error();
    output->close();
    if (err != OK) {
        r_error = "Native structural action JSON write failed; do not use incomplete file.";
        return false;
    }
    return true;
}

static bool _write_new_json(const String &p_path, const Dictionary &p_document, String &r_error) {
    Ref<FileAccess> output = FileAccess::open(p_path, FileAccess::WRITE);
    if (output.is_valid()) {
        // K8 compares the original float32 values exactly: full precision.
        output->store_string(JSON::stringify(p_document, "  ", true, true) + "\n");
        if (output->get_error() == OK) return true;
    }
    r_error = "Cannot write the map edit file " + p_path.get_file() + ".";
    return false;
}

// The object's transform as EDF6 position + degrees, keeping the original numbers where nothing changed.
static bool _project_transform(const Transform3D &p_in_map, const double p_old_pos[3], const double p_old_rot[3], int p_index,
        Array &r_position, Array &r_rotation, bool &r_changed, String &r_error) {
    r_position.clear();
    r_rotation.clear();
    r_changed = false;
    const EDF6MapRotation::Columns actual = _columns_from_basis(p_in_map.basis);
    if (!EDF6MapRotation::is_rigid_basis(actual)) {
        r_error = vformat("MAPB #%d is scaled, sheared or mirrored; native maps support position and rotation only.", p_index);
        return false;
    }
    const bool turned = !_basis_matches(EDF6MapRotation::columns_from_degrees(p_old_rot[0], p_old_rot[1], p_old_rot[2]), actual);
    EDF6MapRotation::Degrees projected = { p_old_rot[0], p_old_rot[1], p_old_rot[2] };
    if (turned && !EDF6MapRotation::degrees_from_columns_near(actual, { p_old_rot[0], p_old_rot[1], p_old_rot[2] }, projected)) {
        r_error = vformat("MAPB #%d has a rotation that cannot be written as EDF6 degrees.", p_index);
        return false;
    }
    const double angles[3] = { projected.rx, projected.ry, projected.rz };
    for (int k = 0; k < 3; k++) {
        const double coordinate = (double)p_in_map.origin[k];
        const double angle = turned ? angles[k] : p_old_rot[k];
        if (!std::isfinite(coordinate) || !std::isfinite((double)(float)coordinate) || !std::isfinite((double)(float)angle)) {
            r_error = vformat("MAPB #%d position or rotation cannot be represented.", p_index);
            return false;
        }
        const bool moved = (float)coordinate != (float)p_old_pos[k];
        r_position.push_back(moved ? Variant((double)(float)coordinate) : Variant(p_old_pos[k]));
        r_rotation.push_back(turned ? Variant((double)(float)angle) : Variant(p_old_rot[k]));
        r_changed |= moved;
    }
    r_changed |= turned;
    return true;
}

bool EDF6NativeSceneTransformExport::write_copy_edits(EDF6MapProject3D *p_root, const String &p_k8_json_path,
        const String &p_duplicates_json_path, CopyEdits &r_edits, String &r_error) {
    r_error = String();
    r_edits = CopyEdits();
    if (!p_root || !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_bindings_sha256()) ||
            !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_mac_sha256()) ||
            FileAccess::exists(p_k8_json_path) || FileAccess::exists(p_duplicates_json_path)) {
        r_error = "Only an Edit Map scene with intact source bindings can be built.";
        return false;
    }
    Dictionary doc;
    String sidecar_sha;
    if (!EDF6NativeSourceBindings::load_v3(p_root->get_native_source_bindings_path(), p_root->get_native_source_bindings_sha256(),
            p_root->get_native_source_mac_sha256(), doc, sidecar_sha, r_error)) return false;
    const Dictionary source = doc.get("source", Dictionary());
    const Variant companions = source.get("resource_sha256_by_name", Variant());
    if (companions.get_type() == Variant::DICTIONARY) {
        const String rab_path = p_root->get_meta(SNAME("edf6_native_original_rab_path"), String());
        if (rab_path.is_empty() || Dictionary(companions).get(rab_path.get_file(), String()) != p_root->get_native_source_rab_sha256()) {
            r_error = "Imported scene RAB SHA metadata no longer matches its source-bound V3 companion.";
            return false;
        }
    }
    int count = -1;
    if (doc.get("bindings", Variant()).get_type() != Variant::ARRAY ||
            !EDF6NativeSourceBindings::exact_int32(doc.get("binding_count", Variant()), count) || count < 1 || count > 20000) {
        r_error = "The source bindings have no valid list of placements.";
        return false;
    }
    const Array rows = doc["bindings"];
    if (rows.size() != count) {
        r_error = "The source bindings count does not match their rows.";
        return false;
    }
    static const char *group_names[3] = { "Imported Native Props", "Imported Field (Read Only)", "Imported Unresolved (Read Only)" };
    LocalVector<LocalVector<EDF6MapObject3D *>> nodes;
    nodes.resize(count);
    if (p_root->get_child_count(false) != 3) {
        r_error = "Native scene groups were added or removed.";
        return false;
    }
    for (int g = 0; g < 3; g++) {
        Node *group = p_root->get_child(g, false);
        if (group->get_name() != group_names[g] || !Object::cast_to<Node3D>(group)) {
            r_error = "Native imported scene groups were replaced or reordered.";
            return false;
        }
        for (int j = 0; j < group->get_child_count(); j++) {
            EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(group->get_child(j));
            const String id = object ? object->get_instance_id() : String();
            const Variant foreign = object && object->has_meta(SNAME("edf6_foreign_model_v1")) ? object->get_meta(SNAME("edf6_foreign_model_v1")) : Variant();
            if (foreign.get_type() == Variant::DICTIONARY && g == 0 && object->get_object_kind() == "native_imported_v1") {
                const Dictionary model = foreign;
                const double zero[3] = { 0, 0, 0 };
                Dictionary row;
                Array position;
                Array rotation;
                bool changed = false;
                if (!_project_transform(p_root->get_global_transform().affine_inverse() * object->get_global_transform(), zero, zero, -1, position, rotation, changed, r_error)) {
                    r_error = vformat("%s: it is scaled or cannot be written; objects can only be moved and turned.", object->get_name());
                    return false;
                }
                row["family"] = model.get("family", String());
                row["source_index"] = int(model.get("index", -1));
                if (model.has("local_source")) row["local_source"] = model["local_source"];
                row["asset_name"] = model.get("asset_name", String());
                row["position"] = position;
                row["rotation_deg"] = rotation;
                if (object->has_meta(SNAME("edf6_distant_view"))) {
                    row["distant"] = bool(object->get_meta(SNAME("edf6_distant_view")));
                }
                r_edits.foreign.push_back(row);
                continue;
            }
            if (!object || object->get_object_kind() != "native_imported_v1" || !id.begins_with("MAPB_T2_") || id.length() != 16 ||
                    !id.substr(8).is_valid_int()) {
                r_error = "The scene holds an object that is not part of this native map; add it to an authored map instead.";
                return false;
            }
            const int index = id.substr(8).to_int();
            if (index < 0 || index >= count || !object->get_native_model_relink_donor_record_id().is_empty() ||
                    !object->get_asset_id().is_empty() || object->get_native_profile_key() != "parkbench" ||
                    object->get_collision_mode() != "render_mesh" || object->get_navigation_group() != "ground") {
                r_error = vformat("%s has an edit (model, collision, navigation) that a native map copy cannot hold.", object->get_name());
                return false;
            }
            nodes[index].push_back(object);
        }
    }
    const Transform3D root_to_map = p_root->get_global_transform().affine_inverse();
    Array edits;
    Array additions;
    for (int i = 0; i < count; i++) {
        if (rows[i].get_type() != Variant::DICTIONARY) {
            r_error = vformat("Invalid source row #%d.", i);
            return false;
        }
        const Dictionary row = rows[i];
        const String id = vformat("MAPB_T2_%08d", i);
        const String asset = row.get("asset_name", String());
        const String role = row.get("asset_role", String());
        double old_pos[3];
        double old_rot[3];
        if (row.get("record_id", String()) != id || row.get("source_mac_sha256", String()) != p_root->get_native_source_mac_sha256() ||
                !_source_vec3(row.get("original_position", Variant()), old_pos) ||
                !_source_vec3(row.get("original_rotation_deg", Variant()), old_rot)) {
            r_error = vformat("Invalid source row #%d.", i);
            return false;
        }
        Array source_position;
        Array source_rotation;
        for (int k = 0; k < 3; k++) {
            source_position.push_back(old_pos[k]);
            source_rotation.push_back(old_rot[k]);
        }
        auto add_edit = [&](const Array &p_position, const Array &p_rotation) {
            Dictionary edit;
            edit["index"] = i;
            edit["asset_name"] = asset;
            edit["original_position"] = source_position;
            edit["original_rotation_deg"] = source_rotation;
            edit["position"] = p_position;
            edit["rotation_deg"] = p_rotation;
            edits.push_back(edit);
        };
        const LocalVector<EDF6MapObject3D *> &present = nodes[i];
        if (present.is_empty()) {
            if (role == "FIELD") {
                r_error = vformat("Terrain placement #%d (%s) cannot be deleted from a native map.", i, asset);
                return false;
            }
            if (old_pos[1] <= -2000.0) continue; // deleted in an earlier copy already
            Array below = source_position.duplicate();
            below[1] = -2000.0;
            add_edit(below, source_rotation);
            r_edits.hidden++;
            continue;
        }
        // Which node is the original: the one that kept the imported name, else one that did not move, else the first.
        const String imported_prefix = vformat("MAPB_%04d_", i);
        uint32_t original = 0;
        int best = -1;
        for (uint32_t n = 0; n < present.size(); n++) {
            EDF6MapObject3D *object = present[n];
            if (object->get_meta(SNAME("edf6_native_source_record_id"), String()) != id ||
                    object->get_meta(SNAME("edf6_native_asset_name"), String()) != asset ||
                    object->get_meta(SNAME("edf6_native_asset_role"), String()) != role) {
                r_error = vformat("Imported placement #%d was relabeled.", i);
                return false;
            }
            Array position;
            Array rotation;
            bool changed = false;
            if (!_project_transform(root_to_map * object->get_global_transform(), old_pos, old_rot, i, position, rotation, changed, r_error)) return false;
            const String stem = String(object->get_name()).trim_prefix(imported_prefix);
            const int score = (String(object->get_name()) == imported_prefix + stem && asset.get_basename().to_lower() == stem.to_lower() ? 2 : 0) + (changed ? 0 : 1);
            if (score > best) {
                best = score;
                original = n;
            }
        }
        for (uint32_t n = 0; n < present.size(); n++) {
            EDF6MapObject3D *object = present[n];
            Array position;
            Array rotation;
            bool changed = false;
            if (!_project_transform(root_to_map * object->get_global_transform(), old_pos, old_rot, i, position, rotation, changed, r_error)) return false;
            const bool editable = object->get_meta(SNAME("edf6_native_transform_capability"), String()) == "TRANSFORM_ONLY_SOURCE_BOUND" &&
                    !object->has_meta(SNAME("_edit_lock_")) && object->get_parent() == p_root->get_child(0, false) &&
                    (role == "MODEL" || role == "STRUCTURE" || role == "TREE_TRUNK");
            r_edits.placement_indices[String(p_root->get_path_to(object))] = n == original ? i : count + r_edits.added;
            if (n == original && !changed) continue;
            if (!editable) {
                r_error = vformat("MAPB #%d (%s) is read-only: it can be deleted, but not moved or copied.", i, asset);
                return false;
            }
            if (n == original) {
                add_edit(position, rotation);
                r_edits.moved++;
                continue;
            }
            Dictionary addition;
            addition["source_index"] = i;
            addition["asset_name"] = asset;
            addition["position"] = position;
            addition["rotation_deg"] = rotation;
            additions.push_back(addition);
            r_edits.added++;
        }
    }
    Dictionary patch;
    patch["schema"] = "edf6-native-mapb-transform-edits-v1";
    patch["source_mac_sha256"] = p_root->get_native_source_mac_sha256();
    patch["source_placement_count"] = count;
    patch["edits"] = edits;
    if (!_write_new_json(p_k8_json_path, patch, r_error)) return false;
    if (additions.is_empty()) return true;
    Dictionary intents;
    intents["schema"] = "edf6-native-duplicate-intents-v1";
    intents["source_mac_sha256"] = p_root->get_native_source_mac_sha256();
    intents["additions"] = additions;
    return _write_new_json(p_duplicates_json_path, intents, r_error);
}

// NAT-12.3: the same 12-field NAT-12.2 JSON contract, now reachable from
// the built-in native editor toolbar. It does not encode MDB/RAB here.
static bool _verified_material_scene_source(EDF6MapProject3D *p_root,
        EDF6MapObject3D *p_selected, const String &p_new_json_path,
        int &r_count, int &r_source_index, Dictionary &r_row,
        String &r_actual_sha, String &r_error) {
    r_error = String();
    if (!p_root || !p_selected ||
            !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_bindings_sha256()) ||
            !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_mac_sha256()) ||
            !EDF6NativeSourceBindings::valid_sha256(p_root->get_native_source_rab_sha256()) ||
            p_root->get_native_source_bindings_path().is_empty()) {
        r_error = "Open an intact NAT-09.3 imported scene and select one native MODEL.";
        return false;
    }
    if (p_new_json_path.is_empty() || !p_new_json_path.to_lower().ends_with(".json") ||
            FileAccess::exists(p_new_json_path)) {
        r_error = "Choose a new .json source action file; never overwrite an existing file.";
        return false;
    }
    Dictionary doc;
    String actual_sha;
    if (!EDF6NativeSourceBindings::load_v3(p_root->get_native_source_bindings_path(),
            p_root->get_native_source_bindings_sha256(), p_root->get_native_source_mac_sha256(),
            doc, actual_sha, r_error)) return false;
    const Dictionary source = doc.get("source", Dictionary());
    const Variant raw_companions = source.get("resource_sha256_by_name", Variant());
    if (raw_companions.get_type() != Variant::DICTIONARY) {
        r_error = "Native material action requires a SHA-bound RAB companion in V3.";
        return false;
    }
    const String rab_path = p_root->get_meta(SNAME("edf6_native_original_rab_path"), String());
    const Dictionary companions = raw_companions;
    if (rab_path.is_empty() ||
            companions.get(rab_path.get_file(), String()) != p_root->get_native_source_rab_sha256() ||
            source.get("mac_sha256", String()) != p_root->get_native_source_mac_sha256()) {
        r_error = "Scene MAC/RAB source identities differ from the saved native V3.";
        return false;
    }
    int count = -1;
    if (!EDF6NativeSourceBindings::exact_int32(doc.get("binding_count", Variant()), count) ||
            doc.get("bindings", Variant()).get_type() != Variant::ARRAY ||
            count < 1 || count > 4096) {
        r_error = "Invalid native V3 source placement count.";
        return false;
    }
    const Array rows = doc["bindings"];
    if (rows.size() != count) {
        r_error = "Native V3 binding count changed.";
        return false;
    }
    Vector<EDF6MapObject3D *> objects;
    if (!_collect_scene_objects(p_root, count, objects, r_error)) return false;
    const Transform3D root_to_map = p_root->get_global_transform().affine_inverse();
    int source_index = -1;
    for (int i = 0; i < count; i++) {
        if (rows[i].get_type() != Variant::DICTIONARY) {
            r_error = "Native source V3 contains a non-object binding row.";
            return false;
        }
        const Dictionary row = rows[i];
        EDF6MapObject3D *object = objects[i];
        const String id = vformat("MAPB_T2_%08d", i);
        int mapped_index = -1;
        if (!EDF6NativeSourceBindings::exact_int32(row.get("mapb_index", Variant()), mapped_index) ||
                mapped_index != i || row.get("record_id", String()) != id ||
                row.get("source_mac_sha256", String()) != p_root->get_native_source_mac_sha256() ||
                object->get_meta(SNAME("edf6_native_source_record_id"), String()) != id ||
                object->get_meta(SNAME("edf6_native_asset_name"), String()) != row.get("asset_name", String()) ||
                object->get_meta(SNAME("edf6_native_asset_role"), String()) != row.get("asset_role", String()) ||
                !object->get_native_model_relink_donor_record_id().is_empty()) {
            r_error = vformat("MAPB source object #%d was relabeled or has an unexported MODEL Relink.", i);
            return false;
        }
        double old_pos[3], old_rot[3];
        if (!_source_vec3(row.get("original_position", Variant()), old_pos) ||
                !_source_vec3(row.get("original_rotation_deg", Variant()), old_rot)) {
            r_error = "Invalid original MAPB source transform.";
            return false;
        }
        const Transform3D local = root_to_map * object->get_global_transform();
        const EDF6MapRotation::Columns original_basis =
                EDF6MapRotation::columns_from_degrees(old_rot[0], old_rot[1], old_rot[2]);
        if (!_basis_matches(original_basis, _columns_from_basis(local.basis))) {
            r_error = "Material-only action cannot silently omit a SceneTree rotation or scale edit.";
            return false;
        }
        for (int k = 0; k < 3; k++) {
            if (!std::isfinite((double)local.origin[k]) ||
                    (float)local.origin[k] != (float)old_pos[k]) {
                r_error = "Material-only action cannot silently omit a SceneTree position edit.";
                return false;
            }
        }
        if (object == p_selected) source_index = i;
    }
    if (source_index < 0 || p_selected->get_object_kind() != "native_imported_v1" ||
            p_selected->get_parent()->get_name() != StringName("Imported Native Props") ||
            p_selected->has_meta(SNAME("_edit_lock_")) ||
            p_selected->get_meta(SNAME("edf6_native_transform_capability"), String()) !=
                    "TRANSFORM_ONLY_SOURCE_BOUND" ||
            !p_selected->get_asset_id().is_empty() ||
            p_selected->get_native_profile_key() != "parkbench" ||
            p_selected->get_collision_mode() != "render_mesh" ||
            p_selected->get_navigation_group() != "ground") {
        r_error = "Select an original, editable, unchanged native MODEL placement.";
        return false;
    }
    const Dictionary row = rows[source_index];
    if (row.get("asset_role", String()) != "MODEL") {
        r_error = "Only imported native MODEL material scalars are exportable.";
        return false;
    }
    r_count = count;
    r_source_index = source_index;
    r_row = row;
    r_actual_sha = actual_sha;
    return true;
}

static bool _write_noao_source_action_json(const Dictionary &p_action,
        const String &p_path, String &r_error) {
    const String serialized = JSON::stringify(p_action, "  ", true, true) + "\n";
    Ref<FileAccess> output = FileAccess::open(p_path, FileAccess::WRITE);
    if (output.is_null()) {
        r_error = "Cannot create new source-bound NoAO action JSON.";
        return false;
    }
    output->store_string(serialized);
    const Error err = output->get_error();
    output->close();
    if (err != OK) {
        r_error = "Source-bound NoAO action JSON write failed; do not use incomplete file.";
        return false;
    }
    return true;
}

bool EDF6NativeSceneTransformExport::write_material_scalar_action(
        EDF6MapProject3D *p_root, EDF6MapObject3D *p_selected,
        const String &p_parameter, const String &p_new_json_path, String &r_error) {
    if (p_parameter != "roughness" && p_parameter != "metallic") {
        r_error = "Only NoAO roughness and metallic source actions are supported.";
        return false;
    }
    int count = -1;
    int source_index = -1;
    Dictionary row;
    String actual_sha;
    if (!_verified_material_scene_source(p_root, p_selected, p_new_json_path,
            count, source_index, row, actual_sha, r_error)) return false;
    bool saw_surface = false;
    double scalar = 0.0;
    if (!_collect_noao_scalar(p_selected, StringName("u_" + p_parameter),
            saw_surface, scalar, r_error)) return false;
    if (!saw_surface) {
        r_error = "Selected native MODEL has no editable NoAO shader surfaces.";
        return false;
    }
    Dictionary action;
    action["schema"] = "EDF6_NAT12_SOURCE_SCENE_MATERIAL_SCALAR_V1";
    action["status"] = "SOURCE_BOUND_MATERIAL_SCALAR_NOT_BINARY_OUTPUT";
    action["source_mac_sha256"] = p_root->get_native_source_mac_sha256();
    action["source_bindings_sha256"] = actual_sha;
    action["source_placement_count"] = count;
    action["source_index"] = source_index;
    action["source_record_id"] = row["record_id"];
    action["asset_name"] = row["asset_name"];
    action["asset_role"] = "MODEL";
    action["material_index"] = 0;
    action["parameter_name"] = p_parameter;
    action["value_float32"] = (double)(float)scalar;
    return _write_noao_source_action_json(action, p_new_json_path, r_error);
}

bool EDF6NativeSceneTransformExport::write_dds_pair_action(
        EDF6MapProject3D *p_root, EDF6MapObject3D *p_selected,
        const String &p_slot, const String &p_hd_file, const String &p_lod_file,
        const String &p_new_json_path, String &r_error) {
    String resource;
    if (p_slot == "albedo") resource = "fi_surface01-df.dds";
    else if (p_slot == "normal") resource = "fi_surface01-nm.dds";
    else if (p_slot == "mask") resource = "fi_surface01-msk.dds";
    else {
        r_error = "Only source-bound R82 albedo, normal or mask DDS pairs are supported.";
        return false;
    }
    if (p_hd_file.is_empty() || p_lod_file.is_empty() ||
            !p_hd_file.is_absolute_path() || !p_lod_file.is_absolute_path() ||
            !p_hd_file.to_lower().ends_with(".dds") ||
            !p_lod_file.to_lower().ends_with(".dds") ||
            p_hd_file == p_lod_file ||
            p_hd_file.length() > 4096 || p_lod_file.length() > 4096 ||
            !FileAccess::exists(p_hd_file) || !FileAccess::exists(p_lod_file)) {
        r_error = "Choose two distinct existing absolute HD and LOD DDS files.";
        return false;
    }
    int count = -1;
    int source_index = -1;
    Dictionary row;
    String actual_sha;
    if (!_verified_material_scene_source(p_root, p_selected, p_new_json_path,
            count, source_index, row, actual_sha, r_error)) return false;
    // Reuse the existing NoAO shader/surface contract. Texture bitstream and
    // source-model sampler ownership are independently verified by the Python
    // bridge and sealed NAT-12.4 binary writer; no C++ DDS encoder is added.
    bool saw_surface = false;
    double roughness = 0.0;
    if (!_collect_noao_scalar(p_selected, SNAME("u_roughness"),
            saw_surface, roughness, r_error)) return false;
    if (!saw_surface) {
        r_error = "Selected native MODEL has no original NoAO shader surfaces.";
        return false;
    }
    Dictionary action;
    action["schema"] = "EDF6_NAT12_SOURCE_SCENE_DDS_PAIR_V1";
    action["status"] = "SOURCE_BOUND_DDS_PAIR_NOT_BINARY_OUTPUT";
    action["source_mac_sha256"] = p_root->get_native_source_mac_sha256();
    action["source_bindings_sha256"] = actual_sha;
    action["source_placement_count"] = count;
    action["source_index"] = source_index;
    action["source_record_id"] = row["record_id"];
    action["asset_name"] = row["asset_name"];
    action["asset_role"] = "MODEL";
    action["material_index"] = 0;
    action["texture_slot"] = p_slot;
    action["resource_name"] = resource;
    action["replacement_hd_path"] = p_hd_file;
    action["replacement_lod_path"] = p_lod_file;
    return _write_noao_source_action_json(action, p_new_json_path, r_error);
}
