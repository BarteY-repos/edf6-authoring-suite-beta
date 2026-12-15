#include "edf6_native_map_selection_plugin.h"
#include "edf6_tool_log.h"
#include "edf6_native_source_owned_scene_save.h"
#include "edf6_field_sculpt_plugin.h"
#include "edf6_native_material_editor.h"
#include "edf6_native_model_library.h"
#include "edf6_mission_studio_editor_plugin.h"
#include "edf6_progress.h"

#ifdef TOOLS_ENABLED

#include "../map/edf6_native_map_context_3d.h"
#include "../map/edf6_map_authoring_nodes.h"
#include "../map/edf6_native_scene_transform_export.h"
#include "../map/edf6_native_source_binding_store.h"
#include "editor/gui/editor_toaster.h"
#include "editor/themes/editor_scale.h"
#include "core/config/project_settings.h"
#include "core/io/json.h"
#include "core/os/os.h"
#include "scene/gui/dialogs.h"
#include "scene/gui/line_edit.h"
#include "../core/edf6_maptools_workspace.h"
#include "../core/edf6_native_map_preview.h"
#include "core/io/dir_access.h"
#include "core/config/engine.h"
#include "editor/docks/scene_tree_dock.h"
#include "editor/scene/scene_tree_editor.h"
#include "scene/gui/tree.h"
#include "core/io/resource_loader.h"
#include "core/math/triangle_mesh.h"
#include "core/object/class_db.h"
#include "core/object/worker_thread_pool.h"
#include "core/templates/safe_refcount.h"
#include "core/io/file_access.h"
#include "core/io/image.h"
#include "core/io/resource_saver.h"
#include "core/math/math_funcs.h"
#include "core/object/callable_mp.h"
#include "editor/editor_data.h"
#include "editor/editor_interface.h"
#include "editor/editor_node.h"
#include "editor/scene/3d/node_3d_editor_plugin.h"
#include "editor/settings/editor_settings.h"
#include "editor/file_system/editor_file_system.h"
#include "scene/3d/camera_3d.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/gui/box_container.h"
#include "scene/gui/spin_box.h"
#include "scene/gui/option_button.h"
#include "scene/gui/scroll_container.h"
#include "editor/editor_undo_redo_manager.h"
#include "../map/edf6_native_weather_env.h"
#include "scene/gui/button.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/label.h"
#include "scene/gui/check_box.h"
#include "scene/main/scene_tree.h"
#include "scene/gui/option_button.h"
#include "scene/gui/popup.h"
#include "scene/gui/slider.h"
#include "scene/scene_string_names.h"
#include "scene/gui/menu_button.h"
#include "scene/gui/popup_menu.h"
#include "scene/main/node.h"
#include "scene/resources/material.h"
#include "scene/resources/mesh.h"
#include "scene/resources/shader.h"
#include "scene/resources/texture.h"
#include "scene/resources/packed_scene.h"
#include "core/input/input_event.h"
#include "core/object/object.h"

// NAT-09.3 source-only bridge. Reuses the exact existing native preview meshes
// and matrices; never decodes MDB/MAPO/RAB a second time or changes source bytes.
// No imported object can be sent through an authored/native writer by this path.
static bool _nat93_sha256(const String &p_value) {
    return EDF6NativeSourceBindings::valid_sha256(p_value);
}

static bool _nat93_valid_derived_field_layers(const Variant &p_value) {
    if (p_value.get_type() != Variant::ARRAY) return false;
    const Array layers = p_value;
    // Same accepted layer bound as EDF6DdsArrayCore's existing DX10 reader.
    if (layers.is_empty() || layers.size() > 256) return false;
    for (int i = 0; i < layers.size(); i++) {
        if (layers[i].get_type() != Variant::OBJECT) return false;
        const Ref<Image> image = layers[i];
        if (image.is_null() || image->is_empty()) return false;
    }
    return true;
}

static bool _nat93_source_vector(const Variant &p_value, const Vector3 &p_expected) {
    if (p_value.get_type() != Variant::ARRAY) return false;
    const Array numbers = p_value;
    if (numbers.size() != 3) return false;
    Vector3 got;
    for (int axis = 0; axis < 3; axis++) {
        const Variant &value = numbers[axis];
        if (value.get_type() != Variant::FLOAT && value.get_type() != Variant::INT) return false;
        const real_t number = (real_t)(double)value;
        if (!Math::is_finite(number)) return false;
        got[axis] = number;
    }
    return got.is_equal_approx(p_expected);
}

static void _nat93_own_visuals(Node *p_node, Node *p_owner) {
    p_node->set_owner(p_owner);
    // Mesh subnodes are visual output, not independent MAPB placement owners.
    p_node->set_meta(SNAME("_edit_lock_"), true);
    if (p_node->has_meta(SNAME("edf6_mission_transient_preview"))) {
        p_node->remove_meta(SNAME("edf6_mission_transient_preview"));
    }
    for (int i = 0; i < p_node->get_child_count(); i++) {
        _nat93_own_visuals(p_node->get_child(i), p_owner);
    }
}

// GPU Texture2DArray parameters are derived from native RAB DDS layers and
// must not be serialized into a PackedScene. The source CPU Image layers are
// retained on the Field root, and EDF6MapObject3D rebinds the arrays on
// enter_tree. Duplicated preview nodes share material Resources, so every
// touched ShaderMaterial must be restored, including on failed saves.
struct Nat93FieldGpuArraySnapshot {
    Ref<ShaderMaterial> shader;
    Variant color_array;
    Variant normal_array;
};

static void _nat93_suspend_field_gpu_arrays(Node *p_node, bool p_in_field,
        Vector<Nat93FieldGpuArraySnapshot> &r_snapshots) {
    if (p_node->has_meta(SNAME("edf6_native_field_color_cpu_images"))) {
        p_in_field = true;
    }
    if (p_in_field) {
        MeshInstance3D *mesh_instance = Object::cast_to<MeshInstance3D>(p_node);
        if (mesh_instance && mesh_instance->get_mesh().is_valid()) {
            const Ref<Mesh> mesh = mesh_instance->get_mesh();
            for (int s = 0; s < mesh->get_surface_count(); s++) {
                const Ref<ShaderMaterial> shader = mesh->surface_get_material(s);
                if (shader.is_null()) continue;
                bool already_saved = false;
                for (int i = 0; i < r_snapshots.size(); i++) {
                    if (r_snapshots[i].shader == shader) {
                        already_saved = true;
                        break;
                    }
                }
                if (already_saved) continue;
                Nat93FieldGpuArraySnapshot snapshot;
                snapshot.shader = shader;
                snapshot.color_array = shader->get_shader_parameter(SNAME("field_color_array"));
                snapshot.normal_array = shader->get_shader_parameter(SNAME("field_normal_array"));
                r_snapshots.push_back(snapshot);
                shader->set_shader_parameter(SNAME("field_color_array"), Variant());
                shader->set_shader_parameter(SNAME("field_normal_array"), Variant());
            }
        }
    }
    for (int i = 0; i < p_node->get_child_count(); i++) {
        _nat93_suspend_field_gpu_arrays(p_node->get_child(i), p_in_field, r_snapshots);
    }
}

static void _nat93_restore_field_gpu_arrays(const Vector<Nat93FieldGpuArraySnapshot> &p_snapshots) {
    for (int i = 0; i < p_snapshots.size(); i++) {
        p_snapshots[i].shader->set_shader_parameter(SNAME("field_color_array"), p_snapshots[i].color_array);
        p_snapshots[i].shader->set_shader_parameter(SNAME("field_normal_array"), p_snapshots[i].normal_array);
    }
}

// Models, materials, shaders and textures of the placements go to files of their own. Godot counts the uses
// of every resource built into a scene, per node, so a city with 50,000 parts took a minute to open; and
// every Ctrl+S wrote all of them again. The Field keeps its own storage (its GPU arrays are set aside).
static void _nat93_gather_parts(const Variant &p_value, HashSet<Resource *> &r_seen, Vector<Ref<Resource>> &r_ordered) {
    if (p_value.get_type() == Variant::ARRAY) {
        const Array values = p_value;
        for (int i = 0; i < values.size(); i++) _nat93_gather_parts(values[i], r_seen, r_ordered);
        return;
    }
    if (p_value.get_type() == Variant::DICTIONARY) {
        const Array values = Dictionary(p_value).values();
        for (int i = 0; i < values.size(); i++) _nat93_gather_parts(values[i], r_seen, r_ordered);
        return;
    }
    const Ref<Resource> resource = p_value;
    if (resource.is_null() || r_seen.has(resource.ptr())) return;
    r_seen.insert(resource.ptr());
    List<PropertyInfo> properties;
    resource->get_property_list(&properties);
    for (const PropertyInfo &property : properties) {
        if (!(property.usage & PROPERTY_USAGE_STORAGE) || property.name == "script") continue;
        if (property.type == Variant::OBJECT || property.type == Variant::ARRAY || property.type == Variant::DICTIONARY || property.type == Variant::NIL) {
            _nat93_gather_parts(resource->get(property.name), r_seen, r_ordered);
        }
    }
    // Users after what they use, so that every file refers to files that already exist.
    if (Object::cast_to<Mesh>(resource.ptr()) || Object::cast_to<Material>(resource.ptr()) ||
            Object::cast_to<Shader>(resource.ptr()) || Object::cast_to<Texture>(resource.ptr())) {
        r_ordered.push_back(resource);
    }
}

static void _nat93_gather_node_parts(Node *p_node, HashSet<Resource *> &r_seen, Vector<Ref<Resource>> &r_ordered) {
    if (MeshInstance3D *visual = Object::cast_to<MeshInstance3D>(p_node)) {
        _nat93_gather_parts(visual->get_mesh(), r_seen, r_ordered);
        _nat93_gather_parts(visual->get_material_override(), r_seen, r_ordered);
        _nat93_gather_parts(visual->get_material_overlay(), r_seen, r_ordered);
        for (int i = 0; i < visual->get_surface_override_material_count(); i++) {
            _nat93_gather_parts(visual->get_surface_override_material(i), r_seen, r_ordered);
        }
    }
    for (int i = 0; i < p_node->get_child_count(); i++) _nat93_gather_node_parts(p_node->get_child(i), r_seen, r_ordered);
}

// Returns false when a file could not be written; the scene is then saved with everything inside, as before.
static bool _nat93_save_parts(const Vector<Ref<Resource>> &p_ordered, const String &p_res_dir) {
    const String absolute = ProjectSettings::get_singleton()->globalize_path(p_res_dir);
    if (DirAccess::make_dir_recursive_absolute(absolute) != OK) return false;
    // Not assets to browse: keeps thousands of files out of the FileSystem dock and its scans.
    if (Ref<FileAccess> ignore = FileAccess::open(absolute.path_join(".gdignore"), FileAccess::WRITE); ignore.is_null()) return false;
    // Textures, shaders, materials, models: each kind refers only to the kinds before it.
    struct PartSaver {
        Vector<Ref<Resource>> items;
        Vector<String> targets;
        Vector<String> scratch;
        SafeNumeric<int> done;
        SafeFlag failed;
        void save(uint32_t p_index, void *) {
            if (failed.is_set()) return;
            // The editor's save callback must not run here, so the file is written by absolute path. It is
            // written in the project data folder first: files there get no UID. A UID in a folder the
            // editor does not scan is unknown to it, and every load would warn about every reference.
            if (ResourceSaver::save(items[p_index], scratch[p_index], ResourceSaver::FLAG_COMPRESS) != OK) {
                failed.set();
                return;
            }
            if (FileAccess::exists(targets[p_index])) DirAccess::remove_absolute(targets[p_index]);
            if (DirAccess::rename_absolute(scratch[p_index], targets[p_index]) != OK) failed.set();
            done.increment();
        }
    };
    static const char *kinds[4] = { "texture", "shader", "material", "model" };
    const String scratch_dir = ProjectSettings::get_singleton()->globalize_path(ProjectSettings::get_singleton()->get_project_data_path());
    // ClassDB fills its table of default values without a lock, on the first use of a class. The saver asks for
    // them, so several threads saving the first material at once corrupted memory. Fill it here, on one thread.
    HashSet<StringName> classes;
    for (const Ref<Resource> &resource : p_ordered) classes.insert(resource->get_class_name());
    for (const char *name : { "Image", "ImageTexture", "PackedScene", "Shader", "ShaderMaterial", "StandardMaterial3D", "ArrayMesh" }) classes.insert(StringName(name));
    for (const StringName &name : classes) ClassDB::class_get_default_property_value(name, SNAME("resource_name"));
    Vector<Ref<Resource>> named;
    bool ok = true;
    EDF6Progress::run("Saving models and textures", [&]() {
        for (int k = 0; k < 4 && ok; k++) {
            PartSaver saver;
            Vector<String> paths;
            for (int i = 0; i < p_ordered.size(); i++) {
                Resource *resource = p_ordered[i].ptr();
                const int kind = Object::cast_to<Mesh>(resource) ? 3 : (Object::cast_to<Material>(resource) ? 2 : (Object::cast_to<Shader>(resource) ? 1 : 0));
                if (kind != k || !resource->get_path().is_empty()) continue;
                // Colour variants stay in the scene: a city has thousands, each used by a few parts only, so they
                // cost nothing there, while a file each took half of the saving time.
                if (k == 2 && resource->has_meta(SNAME("edf6_slot_colour"))) continue;
                const String file = vformat("%s_%05d.res", kinds[k], i);
                saver.items.push_back(p_ordered[i]);
                saver.targets.push_back(absolute.path_join(file));
                saver.scratch.push_back(scratch_dir.path_join("edf6_part_" + file));
                paths.push_back(p_res_dir.path_join(file));
            }
            if (saver.items.is_empty()) continue;
            const WorkerThreadPool::GroupID group = WorkerThreadPool::get_singleton()->add_template_group_task(
                    &saver, &PartSaver::save, (void *)nullptr, saver.items.size());
            WorkerThreadPool::get_singleton()->wait_for_group_task_completion(group);
            ok = !saver.failed.is_set();
            for (int i = 0; ok && i < saver.items.size(); i++) {
                saver.items[i]->set_path(paths[i], true);
                named.push_back(saver.items[i]);
            }
        }
    });
    if (ok) return true;
    for (const Ref<Resource> &resource : named) resource->set_path(String());
    return false;
}

bool EDF6NativeSourceOwnedSceneSave::save_parts(Node *p_node, const String &p_res_dir) {
    HashSet<Resource *> seen;
    Vector<Ref<Resource>> parts;
    _nat93_gather_node_parts(p_node, seen, parts);
    return _nat93_save_parts(parts, p_res_dir);
}

bool EDF6NativeSourceOwnedSceneSave::save(EDF6NativeMapContext3D *p_context,
        const String &p_bindings_path, const String &p_scene_path, String &r_error) {
    if (!p_context || !p_context->is_transient_preview_built() ||
            !_nat93_sha256(p_context->get_mac_sha256()) ||
            !_nat93_sha256(p_context->get_rab_sha256()) ||
            !p_context->get_placement_edits().is_empty()) {
        r_error = "Native preview must be live and free of older K8 placement overrides.";
        return false;
    }
    if (!p_scene_path.begins_with("res://") ||
            (!p_scene_path.to_lower().ends_with(".tscn") && !p_scene_path.to_lower().ends_with(".scn")) ||
            FileAccess::exists(p_scene_path)) {
        r_error = "Choose a new res:// .scn or .tscn destination; existing scenes are never overwritten.";
        return false;
    }
    // NAT-09.5 source recovery: imported scenes must not serialize a borrowed
    // external JSON path that disappears when the author's workspace moves.
    // The companion contains verified V3 identities/graph, not EDF6 binaries.
    const String companion_path = p_scene_path.get_basename() + ".native_bindings_v3.json";
    if (FileAccess::exists(companion_path)) {
        r_error = "Project-local native V3 metadata companion already exists; choose a new scene name.";
        return false;
    }
    // The preview may have been loaded before external files were replaced.
    // Rehash source containers here; the FMB companions are verified against
    // their V3 inventory below, before creating or writing any scene.
    if (FileAccess::get_sha256(p_context->get_mac_path()).to_lower() != p_context->get_mac_sha256() ||
            FileAccess::get_sha256(p_context->get_rab_path()).to_lower() != p_context->get_rab_sha256()) {
        r_error = "Original MAC/RAB changed on disk since the native preview was loaded.";
        return false;
    }
    Dictionary doc;
    String sidecar_sha;
    if (!EDF6NativeSourceBindings::load_v3(p_bindings_path, String(),
            p_context->get_mac_sha256(), doc, sidecar_sha, r_error)) return false;
    const Dictionary source = doc.get("source", Dictionary());
    const Variant embedded_snapshot = doc.get("binary_source_snapshot_embedded", true);
    const int count = p_context->get_placement_count();
    const Variant raw_rows = doc.get("bindings", Variant());
    int source_count = -1;
    if (doc.get("schema", String()) != "EDF6_NAT092_MAPB_SOURCE_BINDINGS_V3" ||
            doc.get("status", String()) != "SOURCE_RECORDS_BOUND_NOT_EDITABLE_IMPORT_QUALIFICATION" ||
            doc.get("mapo_instance_link_status", String()) != "R82_PER_INSTANCE_MAPO_SLOT_LINKS_VERIFIED" ||
            doc.get("native_source_graph_status", String()) != "SHA_BOUND_T50_P58_MAD_MDB_EVIDENCE" ||
            embedded_snapshot.get_type() != Variant::BOOL || (bool)embedded_snapshot ||
            source.get("mac_name", String()) != p_context->get_mac_path().get_file() ||
            source.get("mac_sha256", String()) != p_context->get_mac_sha256() ||
            !(_nat93_sha256((String)source.get("resource_inventory_sha256", String()))) ||
            raw_rows.get_type() != Variant::ARRAY || count < 1 || count > 20000 ||
            !EDF6NativeSourceBindings::exact_int32(doc.get("binding_count", Variant()), source_count) ||
            source_count != count) {
        r_error = "Source identity, graph proof or V3 binding schema differs from the live native preview.";
        return false;
    }
    const Array rows = raw_rows;
    if (rows.size() != count) {
        r_error = "Native binding record count differs from MAPB placement count.";
        return false;
    }
    const Variant companion_hashes = source.get("resource_sha256_by_name", Variant());
    if (companion_hashes.get_type() == Variant::DICTIONARY) {
        const Dictionary hashes = companion_hashes;
        if (hashes.get(p_context->get_rab_path().get_file(), String()) != p_context->get_rab_sha256()) {
            r_error = "Native V3 RAB companion SHA does not match the live native preview.";
            return false;
        }
        // FMB geometry is part of the live preview and of the source-bound V3
        // graph. A stale, omitted, duplicated, or substituted FMB must never
        // be serialized as though it were the verified original Field.
        const PackedStringArray fmb_paths = p_context->get_fmb_paths();
        const Array inventory_names = hashes.keys();
        int expected_fmb_count = 0;
        for (int i = 0; i < inventory_names.size(); i++) {
            const String name = inventory_names[i];
            if (name.get_extension().to_lower() == "fmb") expected_fmb_count++;
        }
        if (fmb_paths.size() != expected_fmb_count) {
            r_error = "Native FMB companion count differs from the source-bound V3 inventory.";
            return false;
        }
        Dictionary seen_fmb_names;
        for (int i = 0; i < fmb_paths.size(); i++) {
            const String path = fmb_paths[i];
            const String name = path.get_file();
            const String expected_sha = hashes.get(name, String());
            if (name.get_extension().to_lower() != "fmb" ||
                    seen_fmb_names.has(name) || !_nat93_sha256(expected_sha)) {
                r_error = "Native FMB companion is missing, duplicated or absent from the V3 source inventory.";
                return false;
            }
            seen_fmb_names[name] = true;
            if (!FileAccess::exists(path) || FileAccess::get_sha256(path).to_lower() != expected_sha) {
                r_error = vformat("Original FMB changed on disk since preview load: %s", name);
                return false;
            }
        }
    } else if (!p_context->get_fmb_paths().is_empty()) {
        r_error = "Native FMB companions require the V3 source SHA inventory.";
        return false;
    }

    // Verify the *entire* map before creating or writing any imported scene.
    // This is a consumer-side check, not a replacement for the R82/K8 Python
    // source-and-binary validation performed when producing the sidecar.
    const Vector<Node3D *> proxies = p_context->get_preview_proxies();
    if (proxies.size() != count) {
        r_error = "The native preview changed while it was being read.";
        return false;
    }
    for (int i = 0; i < count; i++) {
        if (rows[i].get_type() != Variant::DICTIONARY) {
            r_error = "Invalid native source binding row.";
            return false;
        }
        const Dictionary row = rows[i];
        const Dictionary original = p_context->get_source_placement(i);
        const Dictionary opaque = row.get("opaque_source_record_hashes", Dictionary());
        const Variant ordinal = row.get("mapb_index", Variant());
        const Variant mapo_ordinal = row.get("mapo_object_ordinal", Variant());
        const Variant raw_slot_ids = row.get("mapo_slot_indices", Variant());
        const Variant raw_slot_hashes = opaque.get("mapo_slot_row_sha256", Variant());
        int record_index = -1;
        int mapo_index = -1;
        const String record_id = vformat("MAPB_T2_%08d", i);
        const bool is_field = original.get("is_field", false);
        const bool is_mosb = original.get("is_mosb", false);
        const bool is_tree = original.get("is_tree", false);
        const String expected_role = is_field ? String("FIELD") :
                (is_mosb ? String("STRUCTURE") : (is_tree ? String("TREE_TRUNK") :
                (String(original.get("asset_name", String())).to_lower().ends_with(".efs") ? String("UNKNOWN") : String("MODEL")))); // .efs: effects and lights, read-only
        bool slots_valid = raw_slot_ids.get_type() == Variant::ARRAY &&
                raw_slot_hashes.get_type() == Variant::ARRAY;
        if (slots_valid) {
            const Array slot_ids = raw_slot_ids;
            const Array slot_hashes = raw_slot_hashes;
            slots_valid = slot_ids.size() == slot_hashes.size();
            for (int s = 0; slots_valid && s < slot_ids.size(); s++) {
                int slot_index = -1;
                slots_valid = EDF6NativeSourceBindings::exact_int32(slot_ids[s], slot_index) &&
                        slot_index >= 0 &&
                        _nat93_sha256((String)slot_hashes[s]);
            }
        }
        if (!EDF6NativeSourceBindings::exact_int32(ordinal, record_index) ||
                !EDF6NativeSourceBindings::exact_int32(mapo_ordinal, mapo_index) ||
                record_index != i || mapo_index != i ||
                row.get("record_id", String()) != record_id ||
                row.get("source_mac_sha256", String()) != p_context->get_mac_sha256() ||
                row.get("asset_name", String()) != original.get("asset_name", String()) ||
                row.get("asset_role", String()) != expected_role ||
                !_nat93_source_vector(row.get("original_position", Variant()), original.get("position", Vector3())) ||
                !_nat93_source_vector(row.get("original_rotation_deg", Variant()), original.get("rotation_deg", Vector3())) ||
                !_nat93_sha256((String)opaque.get("mapb_t2_row_sha256", String())) ||
                !_nat93_sha256((String)opaque.get("mapo_object_row_sha256", String())) ||
                !slots_valid ||
                proxies[i] == nullptr) {
            r_error = vformat("Native source MAPB row %d is missing, stale, ambiguous or unverified.", i);
            return false;
        }
    }

    EDF6MapProject3D *root = memnew(EDF6MapProject3D);
    const String family = p_context->get_map_family();
    root->set_name("EDF6ImportedNativeMap");
    root->set_project_id("native_imported_" + family.to_lower());
    root->set_map_family(family);
    root->set_display_name(family + " (Native Imported)");
    root->set_native_source_bindings_path(companion_path);
    root->set_native_source_bindings_sha256(sidecar_sha);
    root->set_native_source_mac_sha256(p_context->get_mac_sha256());
    root->set_native_source_rab_sha256(p_context->get_rab_sha256());
    root->set_meta(SNAME("edf6_native_import_stage"), "NAT_09_3_SOURCE_ONLY");
    root->set_meta(SNAME("edf6_native_source_companion"), "NAT_09_5_PORTABLE_V3_SHA_BOUND");
    root->set_meta(SNAME("edf6_native_rab_companion_provenance"),
            companion_hashes.get_type() == Variant::DICTIONARY ?
                    String("RAB_SHA_BOUND") : String("LEGACY_AGGREGATE_INVENTORY_ONLY"));
    root->set_meta(SNAME("edf6_native_export_capability"), "DISABLED_UNTIL_NAT_10");
    root->set_meta(SNAME("edf6_native_original_mac_path"), p_context->get_mac_path());
    root->set_meta(SNAME("edf6_native_original_rab_path"), p_context->get_rab_path());
    Node3D *groups[3];
    const char *names[] = {"Imported Native Props", "Imported Field (Read Only)", "Imported Unresolved (Read Only)"};
    for (int g = 0; g < 3; g++) {
        groups[g] = memnew(Node3D);
        groups[g]->set_name(names[g]);
        root->add_child(groups[g]);
        groups[g]->set_owner(root);
    }

    for (int i = 0; i < count; i++) {
        const Dictionary row = rows[i];
        const Dictionary original = p_context->get_source_placement(i);
        Node3D *proxy = proxies[i];
        const bool is_field = original.get("is_field", false);
        const bool is_mosb = original.get("is_mosb", false);
        const bool resolved = original.get("resolved", false);
        const bool parts_complete = original.get("parts_complete", false);
        // Trees are placed by their MAPB row alone: their TRB is one rule file shared by every tree of its kind.
        const bool capability = resolved && !is_field &&
                (!is_mosb || parts_complete);
        if (is_field && resolved) {
            // A headless packed scene can silently lose Texture2DArray layers.
            // Require the original Field decoder's derived CPU Image array on
            // the preview subroot before the source-owned scene is written.
            // NAT-14.2L: bind each Field subroot back to the *specific* FMB
            // stem in the verified V3 inventory, plus this exact RAB. A SHA
            // alone is not an owner: a preview must not substitute one Field
            // root for another within an otherwise valid source family.
            bool has_color_cpu_layers = false;
            bool has_invalid_cpu_layers = false;
            const String field_stem = (String)original.get("stem", String());
            String expected_field_sha;
            bool ambiguous_field_source = false;
            if (companion_hashes.get_type() == Variant::DICTIONARY) {
                const Dictionary hashes = companion_hashes;
                const PackedStringArray fmb_paths = p_context->get_fmb_paths();
                for (int f = 0; f < fmb_paths.size(); f++) {
                    const String path = fmb_paths[f];
                    if (path.get_file().get_basename().to_lower() != field_stem.to_lower()) continue;
                    const String source_sha = hashes.get(path.get_file(), String());
                    if (expected_field_sha.is_empty()) {
                        expected_field_sha = source_sha;
                    } else {
                        ambiguous_field_source = true;
                    }
                }
            }
            if (ambiguous_field_source || !_nat93_sha256(expected_field_sha)) {
                memdelete(root);
                r_error = vformat("Resolved Field row %d has missing or ambiguous exact FMB ownership in native V3.", i);
                return false;
            }
            for (int c = 0; c < proxy->get_child_count(); c++) {
                Node *field_root = proxy->get_child(c);
                if (!field_root->has_meta(SNAME("edf6_native_field_color_cpu_images"))) continue;
                has_color_cpu_layers = true;
                const String receipt_fmb_sha = field_root->get_meta(SNAME("edf6_native_field_fmb_source_sha256"), String());
                const Variant texture_source = field_root->get_meta(SNAME("edf6_native_field_rab_texture_source_receipt_v1"), Variant());
                if (receipt_fmb_sha != expected_field_sha || texture_source.get_type() != Variant::DICTIONARY) {
                    has_invalid_cpu_layers = true;
                    break;
                }
                const Dictionary rab_receipt = texture_source;
                if (rab_receipt.get("rab_source_sha256", String()) != p_context->get_rab_sha256()) {
                    has_invalid_cpu_layers = true;
                    break;
                }
                if (!_nat93_valid_derived_field_layers(field_root->get_meta(SNAME("edf6_native_field_color_cpu_images"))) ||
                        (field_root->has_meta(SNAME("edf6_native_field_normal_cpu_images")) &&
                        !_nat93_valid_derived_field_layers(field_root->get_meta(SNAME("edf6_native_field_normal_cpu_images"))))) {
                    has_invalid_cpu_layers = true;
                    break;
                }
            }
            if (!has_color_cpu_layers || has_invalid_cpu_layers) {
                memdelete(root);
                r_error = vformat("Resolved native Field MAPB row %d has missing, stale or mismatched FMB/RAB receipts or CPU texture layers.", i);
                return false;
            }
        }
        const int group = is_field ? 1 : (resolved ? 0 : 2);
        EDF6MapObject3D *object = memnew(EDF6MapObject3D);
        object->set_name(vformat("MAPB_%04d_%s", i, (String)original.get("stem", String("instance"))));
        object->set_instance_id(row["record_id"]);
        object->set_object_kind("native_imported_v1");
        object->set_transform(proxy->get_transform()); // exact Rz*Ry*Rx from existing reader
        object->set_meta(SNAME("edf6_native_source_record_id"), row["record_id"]);
        object->set_meta(SNAME("edf6_native_asset_name"), row["asset_name"]);
        object->set_meta(SNAME("edf6_native_asset_role"), row["asset_role"]);
        object->set_meta(SNAME("edf6_native_transform_capability"),
                capability ? String("TRANSFORM_ONLY_SOURCE_BOUND") : String("READ_ONLY_INCOMPLETE_SOURCE"));
        if (proxy->has_meta(SNAME("edf6_distant_view"))) {
            object->set_meta(SNAME("edf6_distant_view"), true);
        }
        if (!capability) object->set_meta(SNAME("_edit_lock_"), true);
        // Clicking any of its (locked) visual parts selects the placement itself.
        object->set_meta(SNAME("_edit_group_"), true);
        object->set_display_folded(true);
        groups[group]->add_child(object);
        object->set_owner(root);
        for (int c = 0; c < proxy->get_child_count(); c++) {
            Node *copy = proxy->get_child(c)->duplicate(0);
            if (!copy) {
                memdelete(root);
                r_error = "Native visual hierarchy could not be duplicated.";
                return false;
            }
            object->add_child(copy);
            _nat93_own_visuals(copy, root);
        }
    }

    // The live preview shares the materials whose texture arrays are set aside below, so it is
    // hidden while frames are drawn without them.
    const bool threaded = EDF6Progress::is_open();
    const ObjectID context_id = p_context->get_instance_id();
    const bool preview_visible = p_context->is_visible();
    EDF6Progress::phase("Saving the editable scene", 0.25f, 0.55f);
    if (threaded) p_context->set_visible(false);
    auto show_preview = [&]() {
        EDF6NativeMapContext3D *live = ObjectDB::get_instance<EDF6NativeMapContext3D>(context_id);
        if (threaded && live) live->set_visible(preview_visible);
    };
    {
        HashSet<Resource *> seen;
        Vector<Ref<Resource>> parts;
        for (int g = 0; g < 3; g++) {
            if (g == 1) continue; // Field
            _nat93_gather_node_parts(groups[g], seen, parts);
        }
        if (!_nat93_save_parts(parts, p_scene_path.get_basename() + "_parts")) {
            WARN_PRINT("EDF6: models and textures could not be saved beside the scene; they are stored inside it.");
        }
    }
    Vector<Nat93FieldGpuArraySnapshot> field_gpu_arrays;
    _nat93_suspend_field_gpu_arrays(root, false, field_gpu_arrays);
    Ref<PackedScene> packed;
    packed.instantiate();
    const Error pack_error = packed->pack(root);
    if (pack_error != OK) {
        _nat93_restore_field_gpu_arrays(field_gpu_arrays);
        show_preview();
        memdelete(root);
        r_error = vformat("PackedScene refused native source-owned hierarchy: %d", (int)pack_error);
        return false;
    }
    if (!EDF6NativeSourceBindings::copy_verified_v3(
            p_bindings_path, sidecar_sha, companion_path, r_error)) {
        _nat93_restore_field_gpu_arrays(field_gpu_arrays);
        show_preview();
        memdelete(root);
        return false;
    }
    // The editor's own save callback must not run on the worker thread, so the worker gets the
    // absolute path and the editor file system is told afterwards.
    const String save_path = threaded ? ProjectSettings::get_singleton()->globalize_path(p_scene_path) : p_scene_path;
    Error save_error = FAILED;
    EDF6Progress::run("Saving the editable scene", [&]() { save_error = ResourceSaver::save(packed, save_path, ResourceSaver::FLAG_COMPRESS); });
    if (threaded) {
        if (save_error == OK && EditorFileSystem::get_singleton()) EditorFileSystem::get_singleton()->update_file(p_scene_path);
    }
    _nat93_restore_field_gpu_arrays(field_gpu_arrays);
    show_preview();
    memdelete(root);
    if (save_error != OK) {
        // Remove only the companion just created by this operation. We never
        // remove or overwrite the user's pre-existing source/binary files.
        const String absolute_companion = ProjectSettings::get_singleton()->globalize_path(companion_path);
        const Error cleanup = DirAccess::remove_absolute(absolute_companion);
        r_error = vformat("Could not save editable native scene: %d%s", (int)save_error,
                cleanup == OK ? " (new metadata companion cleaned up)" :
                " (new metadata companion could not be cleaned up)");
        return false;
    }
    return true;
}

void EDF6NativeMapSelectionPlugin::_bind_methods() {
    ClassDB::bind_method(D_METHOD("_weather_apply", "root", "state"), &EDF6NativeMapSelectionPlugin::_weather_apply);
    ClassDB::bind_method(D_METHOD("begin_edit_map"), &EDF6NativeMapSelectionPlugin::begin_edit_map);
    ClassDB::bind_method(D_METHOD("select_editable_by_ray", "origin", "direction"), &EDF6NativeMapSelectionPlugin::select_editable_by_ray);
}

// Editable imported native scenes keep their visual parts locked (_edit_lock_) so a part
// can never be moved apart from its placement; Godot's click selection skips locked
// nodes, so a click would select nothing. This ray pick selects the placement
// (EDF6MapObject3D) whose mesh was hit. Locked (read-only) placements are not selected.
Node *EDF6NativeMapSelectionPlugin::_pick_editable_object(Node *p_root, const Vector3 &p_origin, const Vector3 &p_direction) const {
    if (!p_root) return nullptr;
    TypedArray<Node> objects = p_root->find_children("*", "EDF6MapObject3D", true, false);
    Node *best = nullptr;
    real_t best_distance = 1e20;
    for (int i = 0; i < objects.size(); i++) {
        Node3D *object = Object::cast_to<Node3D>(objects[i]);
        if (!object || !object->is_visible_in_tree() || object->has_meta(SNAME("_edit_lock_"))) continue;
        // Distant-view backdrops (MAPB distant flag) are drawn only beyond 500 m;
        // their geometry closer than 500 m (under the streets) is discarded and must not catch clicks.
        const bool is_distant = object->has_meta(SNAME("edf6_distant_view"));
        TypedArray<Node> parts = object->find_children("*", "MeshInstance3D", true, false);
        for (int p = 0; p < parts.size(); p++) {
            MeshInstance3D *mi = Object::cast_to<MeshInstance3D>(parts[p]);
            if (!mi || mi->get_mesh().is_null() || !mi->is_visible_in_tree()) continue;
            const bool part_distant = is_distant || mi->has_meta(SNAME("edf6_distant_view"));
            // Map-wide ground/water models (hundreds of metres) would grab every click on the
            // street and are easy to drag by accident; they stay selectable in the tree.
            if (!part_distant && mi->get_global_transform().xform(mi->get_mesh()->get_aabb()).get_longest_axis_size() > 400.0) continue;
            const Transform3D inv = mi->get_global_transform().affine_inverse();
            const Vector3 lo = inv.xform(p_origin);
            const Vector3 ld = inv.basis.xform(p_direction).normalized();
            if (!EDF6FieldSculptCore::mesh_bounds(mi->get_mesh()).intersects_ray(lo, ld)) continue;
            Ref<TriangleMesh> tri = mi->get_mesh()->generate_triangle_mesh();
            Vector3 point, normal;
            if (tri.is_null() || !tri->intersect_ray(lo, ld, point, normal)) continue;
            const real_t distance = p_origin.distance_to(mi->get_global_transform().xform(point));
            if (part_distant && distance < 500.0) continue;
            if (distance < best_distance) {
                best_distance = distance;
                best = object;
            }
        }
    }
    return best;
}

void EDF6NativeMapSelectionPlugin::_select_editable_deferred(ObjectID p_object) {
    Node *object = Object::cast_to<Node>(ObjectDB::get_instance(p_object));
    EditorInterface *editor = get_editor_interface();
    if (!object || !editor) return;
    if (EditorSelection *selection = editor->get_selection()) {
        selection->clear();
        selection->add_node(object);
    }
    editor->edit_node(object);
    const String asset = String(object->get_meta(SNAME("edf6_native_asset_name"), String(object->get_name())));
    if (selection_label) _set_status("Selected: " + asset.substr(0, 60) + "  (move/rotate with the gizmo; Build Map Copy saves it)");
}

String EDF6NativeMapSelectionPlugin::select_editable_by_ray(const Vector3 &p_origin, const Vector3 &p_direction) {
    EditorInterface *editor = get_editor_interface();
    Node *object = _pick_editable_object(editor ? editor->get_edited_scene_root() : nullptr, p_origin, p_direction.normalized());
    if (!object) return String();
    _select_editable_deferred(object->get_instance_id());
    return object->get_name();
}

// An editable imported native scene holds the placements but not the map's weather, so
// Godot's default light made it look washed out. Add the same native lighting chain (MAE
// weather, fog, exposure, bloom) as an unowned helper: it is never saved with the scene,
// loads no placements (no RAB path) and is ignored by the exporters.
static void _set_weather_preview(EDF6NativeMapContext3D *lighting, const Dictionary &item) {
    const String preset = item.get("preset", lighting->get_meta("edf6_default_preset", "fine"));
    lighting->set_meta("edf6_profile_preview", item.get("values", Dictionary()));
    lighting->set_preview_weather_variant(preset.to_lower());
}

static Dictionary _active_profile(const Dictionary &state) {
    const Dictionary saved = state.get("saved", Dictionary());
    return saved.get(state.get("active", ""), Dictionary());
}

// Project-local, keyed by source map so a Save As keeps the working view.
// No editor profile or pointer to it is serialized in the scene or build job.
static String _view_key(Node *root) {
    String mac = root->get_meta("edf6_native_original_mac_path", "");
    if (mac.is_empty()) {
        auto *project = Object::cast_to<EDF6MapProject3D>(root);
        if (project) mac = project->get_native_source_bindings_path();
    }
    return "view_" + mac.simplify_path().to_lower().sha256_text();
}

static Dictionary _view_state(Node *root) {
    auto *settings = EditorSettings::get_singleton();
    return settings ? Dictionary(settings->get_project_metadata("edf6_environment", _view_key(root), Dictionary())) : Dictionary();
}

static void _restore_environment(Node *root, EDF6NativeMapContext3D *lighting) {
    const Dictionary view = _active_profile(_view_state(root));
    if (!view.is_empty()) {
        const String mac = lighting->get_mac_path();
        const String path = mac.get_basename() + "_" + String(view.get("preset", "")) + ".MAE";
        if (FileAccess::exists(path) && FileAccess::get_sha256(path) == String(view.get("sha256", ""))) {
            _set_weather_preview(lighting, view);
            return;
        }
        WARN_PRINT("Editor environment source changed. Using the map environment.");
    }
    _set_weather_preview(lighting, _active_profile(root->get_meta("edf6_weather_profiles_v1", Dictionary())));
}

void EDF6NativeMapSelectionPlugin::_ensure_editable_lighting(Node *p_scene_root) {
    if (weather_dialog && weather_dialog->is_visible() && ObjectDB::get_instance<Node>(weather_root) != p_scene_root) {
        weather_dialog->hide();
    }
    EDF6MapProject3D *root = Object::cast_to<EDF6MapProject3D>(p_scene_root);
    if (!root || root->get_native_source_bindings_path().is_empty() || !Engine::get_singleton()->is_editor_hint()) return;
    // The tree lists placements, not their thousands of locked visual parts.
    {
        TypedArray<Node> objects = root->find_children("*", "EDF6MapObject3D", true, false);
        bool changed = false;
        for (int i = 0; i < objects.size(); i++) {
            Node *object = Object::cast_to<Node>(objects[i]);
            if (object && !object->is_displayed_folded()) {
                object->set_display_folded(true);
                changed = true;
            }
        }
        (void)changed;
        // The tree may already be built: collapse the existing items after this frame too.
        callable_mp(this, &EDF6NativeMapSelectionPlugin::_fold_editable_tree).call_deferred();
    }
    if (root->get_node_or_null(NodePath("EDF6NativeLighting"))) return;
    String mac = String(root->get_meta(SNAME("edf6_native_original_mac_path"), String()));
    if (mac.is_empty() || !FileAccess::exists(mac)) {
        // Fall back to the MAC next to the V3 bindings (native copies and cached retail maps).
        const String bindings = root->get_native_source_bindings_path();
        const String dir = (bindings.begins_with("res://") || bindings.begins_with("user://")) ?
                ProjectSettings::get_singleton()->globalize_path(bindings).get_base_dir() : bindings.get_base_dir();
        const String candidate = dir.path_join(root->get_map_family() + ".MAC");
        if (FileAccess::exists(candidate)) mac = candidate;
    }
    if (mac.is_empty()) return;
    EDF6NativeMapContext3D *lighting = memnew(EDF6NativeMapContext3D);
    lighting->set_name("EDF6NativeLighting");
    lighting->set_map_family(root->get_map_family());
    lighting->set_mac_path(mac);
    const String workspace = mac.get_base_dir().path_join("EDF6_MAP_TOOLS_WORKSPACE.json");
    if (FileAccess::exists(workspace)) {
        const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(workspace));
        if (parsed.get_type() == Variant::DICTIONARY) {
            const Dictionary project = Dictionary(parsed).get("project", Dictionary());
            if (String(project.get("map_family", "")).nocasecmp_to(root->get_map_family()) == 0) {
                const String preset = project.get("weather", String());
                if (!preset.is_empty()) lighting->set_preview_weather_variant(preset);
            }
        }
    }
    lighting->set_meta("edf6_default_preset", lighting->get_preview_weather_variant());
    _restore_environment(root, lighting);
    lighting->set_meta(SNAME("edf6_lighting_only"), true);
    // Internal and without an owner: not saved, not exported, not one of the three import groups.
    root->add_child(lighting, false, Node::INTERNAL_MODE_BACK);
    lighting->apply_preview_weather();
}

// The map's own light is right for judging the look, but too dark for work in caves and at night.
void EDF6NativeMapSelectionPlugin::_make_light_button(Control *p_bar) {
    light_button = memnew(Button);
    light_button->set_text("View Light");
    light_button->set_flat(true);
    light_button->set_tooltip_text("Light for working in dark maps and caves: headlight, full light, fog and brightness.\nOnly for this editor. The map and its weather stay as they are.");
    light_button->connect(SceneStringName(pressed), callable_mp(this, &EDF6NativeMapSelectionPlugin::_show_light_panel));
    p_bar->add_child(light_button);

    light_panel = memnew(PopupPanel);
    light_panel->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
    VBoxContainer *box = memnew(VBoxContainer);
    light_panel->add_child(box);
    light_option = memnew(OptionButton);
    light_option->add_item("Light of the map", EDF6NativeMapContext3D::WORK_LIGHT_GAME);
    light_option->add_item("Headlight", EDF6NativeMapContext3D::WORK_LIGHT_HEAD);
    light_option->add_item("Full light", EDF6NativeMapContext3D::WORK_LIGHT_FULL);
    box->add_child(light_option);
    light_fog = memnew(CheckBox);
    light_fog->set_text("Fog");
    box->add_child(light_fog);
    HBoxContainer *row = memnew(HBoxContainer);
    Label *label = memnew(Label);
    label->set_text("Brightness");
    row->add_child(label);
    light_brightness = memnew(HSlider);
    light_brightness->set_min(0.25);
    light_brightness->set_max(8.0);
    light_brightness->set_step(0.05);
    light_brightness->set_exp_ratio(true);
    light_brightness->set_custom_minimum_size(Size2(160, 0) * EDSCALE);
    light_brightness->set_v_size_flags(Control::SIZE_SHRINK_CENTER);
    row->add_child(light_brightness);
    box->add_child(row);
    light_note = memnew(Label);
    box->add_child(light_note);
    add_child(light_panel);

    if (EditorSettings *settings = EditorSettings::get_singleton()) {
        const Dictionary saved = settings->get_project_metadata("edf6_studio", "view_light", Dictionary());
        EDF6NativeMapContext3D::set_work_light(saved.get("light", 0), saved.get("fog", true), saved.get("brightness", 1.0));
    }
    light_option->select(light_option->get_item_index(EDF6NativeMapContext3D::get_work_light()));
    light_fog->set_pressed_no_signal(EDF6NativeMapContext3D::is_work_fog());
    light_brightness->set_value_no_signal(EDF6NativeMapContext3D::get_work_brightness());
    light_option->connect(SceneStringName(item_selected), callable_mp(this, &EDF6NativeMapSelectionPlugin::_light_changed).unbind(1));
    light_fog->connect(SceneStringName(toggled), callable_mp(this, &EDF6NativeMapSelectionPlugin::_light_changed).unbind(1));
    light_brightness->connect(SceneStringName(value_changed), callable_mp(this, &EDF6NativeMapSelectionPlugin::_light_changed).unbind(1));
}

void EDF6NativeMapSelectionPlugin::_sync_light_panel() {
    const bool lit = get_tree()->has_group(SNAME("_edf6_map_light"));
    light_option->set_disabled(!lit);
    light_fog->set_disabled(!lit);
    // With the light of the map the slider shows the level of the game; the chosen one comes back with a working light.
    const bool game = EDF6NativeMapContext3D::get_work_light() == EDF6NativeMapContext3D::WORK_LIGHT_GAME;
    light_brightness->set_editable(lit && !game);
    light_brightness->set_value_no_signal(game ? 1.0 : EDF6NativeMapContext3D::get_work_brightness());
    light_brightness->set_tooltip_text(game ? "The map's own light has the brightness of the game. Choose Headlight or Full light to change it." : "");
    light_note->set_text(lit ? "Only in the editor. Nothing is saved to the map." : "Open a map of the game or its copy first.");
}

void EDF6NativeMapSelectionPlugin::_show_light_panel() {
    _sync_light_panel();
    if (weather_dialog && weather_dialog->is_visible()) {
        weather_dialog->grab_focus();
        light_option->grab_focus();
        return;
    }
    light_panel->reset_size();
    light_panel->set_position(light_button->get_screen_position() + Vector2(0, light_button->get_size().y));
    light_panel->popup();
}

void EDF6NativeMapSelectionPlugin::_light_changed() {
    EDF6NativeMapContext3D::set_work_light(light_option->get_selected_id(), light_fog->is_pressed(),
            light_brightness->is_editable() ? light_brightness->get_value() : EDF6NativeMapContext3D::get_work_brightness());
    _sync_light_panel();
    if (EditorSettings *settings = EditorSettings::get_singleton()) {
        Dictionary saved;
        saved["light"] = EDF6NativeMapContext3D::get_work_light();
        saved["fog"] = EDF6NativeMapContext3D::is_work_fog();
        saved["brightness"] = EDF6NativeMapContext3D::get_work_brightness();
        settings->set_project_metadata("edf6_studio", "view_light", saved);
    }
}

static void _edf6_collapse_placement_items(TreeItem *p_item, Node *p_root) {
    for (TreeItem *item = p_item; item; item = item->get_next()) {
        const Variant meta = item->get_metadata(0);
        if (meta.get_type() == Variant::NODE_PATH) {
            Node *node = p_root->get_node_or_null(NodePath(meta));
            if (node && node->is_class("EDF6MapObject3D")) {
                item->set_collapsed(true);
                continue; // its children are visual parts
            }
        }
        if (item->get_first_child()) _edf6_collapse_placement_items(item->get_first_child(), p_root);
    }
}

void EDF6NativeMapSelectionPlugin::_fold_editable_tree() {
    SceneTreeDock *dock = SceneTreeDock::get_singleton();
    EditorInterface *editor = get_editor_interface();
    Node *root = editor ? editor->get_edited_scene_root() : nullptr;
    if (!dock || !dock->get_tree_editor() || !root) return;
    Tree *tree = dock->get_tree_editor()->get_scene_tree();
    if (tree && tree->get_root()) _edf6_collapse_placement_items(tree->get_root(), root);
}

void EDF6NativeMapSelectionPlugin::_advanced_export_pressed(int p_id) {
    if (p_id == 10) {
        pick_button->set_pressed(!pick_button->is_pressed());
    } else if (p_id == 11) {
        _begin_import_editable();
    } else if (p_id == 0) {
        _begin_export_patch();
    } else if (p_id == 1) {
        _begin_export_structural_action();
    }
}

void EDF6NativeMapSelectionPlugin::_sync_advanced_menu(PopupMenu *p_menu) {
    p_menu->set_item_checked(p_menu->get_item_index(10), pick_button && pick_button->is_pressed());
}

void EDF6NativeMapSelectionPlugin::_set_status(const String &p_text) {
    if (!selection_label) {
        return;
    }
    selection_label->set_text(p_text);
    selection_label->set_tooltip_text(p_text);
}

// A refused Edit Map / Build Map Copy / Import is started from the top bar or a dialog, far from
// this label: say it where the user looks as well.
void EDF6NativeMapSelectionPlugin::_refuse(const String &p_text) {
    _set_status(p_text);
    if (EditorToaster::get_singleton()) {
        EditorToaster::get_singleton()->popup_str(p_text, EditorToaster::SEVERITY_WARNING);
    }
}

EDF6NativeMapSelectionPlugin *EDF6NativeMapSelectionPlugin::singleton = nullptr;

EDF6NativeMapSelectionPlugin::EDF6NativeMapSelectionPlugin() {
    singleton = this;
    HBoxContainer *bar = memnew(HBoxContainer);
    toolbar = bar;
    pick_button = memnew(Button);
    pick_button->set_text("Pick native MAPB");
    pick_button->set_tooltip_text("Enable to select the nearest visible native placement by left-clicking a 3D mesh. Disable for normal Godot tools.");
    pick_button->set_toggle_mode(true);
    bar->add_child(pick_button);
    import_button = memnew(Button);
    import_button->set_text("Import editable native scene");
    import_button->set_tooltip_text("Create a new scene with source-bound EDF6MapObject3D placements from the existing native preview and NAT-09.2 V3 bindings. Does not export EDF6 binary.");
    import_button->connect(SNAME("pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_begin_import_editable));
    bar->add_child(import_button);
    export_patch_button = memnew(Button);
    export_patch_button->set_text("Export K8 transform patch");
    export_patch_button->set_tooltip_text("Project Godot's stock Node3D transforms in an imported native scene into a new source-bound K8 JSON patch. Never rewrites MAC/RAB.");
    export_patch_button->connect(SNAME("pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_begin_export_patch));
    bar->add_child(export_patch_button);
    export_structural_action_button = memnew(Button);
    export_structural_action_button->set_text("Export native Duplicate/Delete");
    export_structural_action_button->set_tooltip_text("Export one native Delete, one Duplicate or 2-32 Duplicates of source-bound native objects (including repeated donors) using stock SceneTree controls. Produces SHA-bound JSON intent; the existing R82 writer builds binaries separately.");
    export_structural_action_button->connect(SNAME("pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_begin_export_structural_action));
    bar->add_child(export_structural_action_button);
    export_material_button = memnew(MenuButton);
    export_material_button->set_text("Export native material");
    export_material_button->set_tooltip_text("Select one original MODEL and edit its existing NoAO ShaderMaterial in the Inspector. Export roughness/metallic as SHA-bound JSON intent; shared native model owners are changed only when the existing offline R82 writer is run with explicit acknowledgment.");
    export_material_button->get_popup()->add_item("Roughness", 0);
    export_material_button->get_popup()->add_item("Metallic", 1);
    export_material_button->get_popup()->connect(SNAME("id_pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_begin_export_material));
    bar->add_child(export_material_button);
    export_dds_button = memnew(MenuButton);
    export_dds_button->set_text("Export native DDS pair");
    export_dds_button->set_tooltip_text("Select one original native MODEL, then explicitly choose independent classic DXT1 HD and LOD files. Export only a SHA-bound source intent: the existing offline R82 writer validates both files and requires shared-resource acknowledgment.");
    export_dds_button->get_popup()->add_item("Albedo HD + LOD", 0);
    export_dds_button->get_popup()->add_item("Normal HD + LOD", 1);
    export_dds_button->get_popup()->add_item("Mask HD + LOD", 2);
    export_dds_button->get_popup()->connect(SNAME("id_pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_begin_export_dds_pair));
    bar->add_child(export_dds_button);
    edit_map_button = memnew(Button);
    edit_map_button->set_text("Edit Native Map");
    edit_map_button->set_tooltip_text("Turn the read-only preview into an editable map scene (or reopen the one made earlier).");
    edit_map_button->connect(SNAME("pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::begin_edit_map));
    edit_map_button->set_visible(false); // pressed from the top-bar "Edit Map" button
    bar->add_child(edit_map_button);
    build_copy_button = memnew(Button);
    build_copy_button->set_text("Build Native Map Copy...");
    build_copy_button->set_tooltip_text("Build an edited copy of the open native map as a new IG_* map family (Map Workspace V1) from the current transform edits. Original game files are never written; the copy is verified and reloaded.");
    build_copy_button->connect(SNAME("pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_begin_build_native_copy));
    bar->add_child(build_copy_button);
    // Build lives in the top bar ("Build Map Copy..." presses this button); one home.
    build_copy_button->set_visible(false);
    // The four source-intent exports are expert steps (Build Native Map Copy runs the
    // normal path). They stay as the same buttons, hidden, behind one Advanced menu.
    for (Control *expert : { (Control *)export_patch_button, (Control *)export_structural_action_button, (Control *)export_material_button, (Control *)export_dds_button }) {
        expert->set_visible(false);
    }
    MenuButton *advanced = memnew(MenuButton);
    advanced->set_text("Advanced");
    advanced->set_tooltip_text("Expert tools: pick mode, the two-step scene import and the exports of source-bound edit intents (transform patch, Duplicate/Delete, material, DDS). Edit Map and Build Map Copy do not need them.");
    advanced->set_flat(false);
    advanced->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
    bar->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
    PopupMenu *advanced_menu = advanced->get_popup();
    // A click selects native objects by itself (preview and Edit Map), and Edit Map replaced the
    // two-step import: both stay, hidden with their text, one level down (UI rules 4 and 5).
    pick_button->set_visible(false);
    import_button->set_visible(false);
    advanced_menu->add_check_item(pick_button->get_text(), 10);
    advanced_menu->set_item_tooltip(advanced_menu->get_item_index(10), pick_button->get_tooltip_text());
    advanced_menu->add_item(import_button->get_text(), 11);
    advanced_menu->set_item_tooltip(advanced_menu->get_item_index(11), import_button->get_tooltip_text());
    advanced_menu->add_separator();
    advanced_menu->connect(SNAME("about_to_popup"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_sync_advanced_menu).bind(advanced_menu));
    advanced_menu->add_item("Export K8 transform patch", 0);
    advanced_menu->set_item_tooltip(advanced_menu->get_item_index(0), export_patch_button->get_tooltip_text());
    advanced_menu->add_item("Export native Duplicate/Delete", 1);
    advanced_menu->set_item_tooltip(advanced_menu->get_item_index(1), export_structural_action_button->get_tooltip_text());
    PopupMenu *material_menu = memnew(PopupMenu);
    material_menu->add_item("Roughness", 0);
    material_menu->add_item("Metallic", 1);
    material_menu->connect(SNAME("id_pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_begin_export_material));
    advanced_menu->add_submenu_node_item("Export native material", material_menu);
    PopupMenu *dds_menu = memnew(PopupMenu);
    dds_menu->add_item("Albedo HD + LOD", 0);
    dds_menu->add_item("Normal HD + LOD", 1);
    dds_menu->add_item("Mask HD + LOD", 2);
    dds_menu->connect(SNAME("id_pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_begin_export_dds_pair));
    advanced_menu->add_submenu_node_item("Export native DDS pair", dds_menu);
    advanced_menu->connect(SNAME("id_pressed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_advanced_export_pressed));
    bar->add_child(advanced);
    _make_light_button(bar);
    selection_label = memnew(Label);
    // Long results trim with "..." and keep the whole text as the tooltip (UI rule 6: fit the panel).
    selection_label->set_text_overrun_behavior(TextServer::OVERRUN_TRIM_ELLIPSIS);
    selection_label->set_custom_minimum_size(Size2(180, 0) * EDSCALE);
    selection_label->set_mouse_filter(Control::MOUSE_FILTER_PASS);
    _set_status("Click an object to select it");
    bar->add_child(selection_label);
    add_control_to_container(CONTAINER_SPATIAL_EDITOR_MENU, bar);

    bindings_dialog = memnew(FileDialog);
    bindings_dialog->set_file_mode(FileDialog::FILE_MODE_OPEN_FILE);
    bindings_dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
    bindings_dialog->set_title("Select validated NAT-09.2 V3 source bindings");
    bindings_dialog->add_filter("*.json", "EDF6 Native Source Bindings V3");
    add_child(bindings_dialog);
    bindings_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_bindings_selected));

    scene_dialog = memnew(FileDialog);
    scene_dialog->set_file_mode(FileDialog::FILE_MODE_SAVE_FILE);
    scene_dialog->set_access(FileDialog::ACCESS_RESOURCES);
    scene_dialog->set_title("Save a new source-owned EDF6 map scene");
    scene_dialog->add_filter("*.scn", "Godot Binary Scene (fast)");
    scene_dialog->add_filter("*.tscn", "Godot Text Scene");
    add_child(scene_dialog);
    scene_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_scene_target_selected));

    fork_dialog = memnew(ConfirmationDialog);
    fork_dialog->set_title("Build Map Copy");
    {
        VBoxContainer *box = memnew(VBoxContainer);
        Label *info = memnew(Label);
        info->set_text("New map family name (IG_ followed by A-Z, 0-9, _).\nThe copy is written to res://native_forks/<name>/ and can be added to a Bundle as a Map Workspace.");
        box->add_child(info);
        fork_name_edit = memnew(LineEdit);
        fork_name_edit->set_custom_minimum_size(Size2(420, 0));
        box->add_child(fork_name_edit);
        fork_dialog->add_child(box);
    }
    fork_dialog->connect(SNAME("confirmed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_fork_confirmed));
    add_child(fork_dialog);
    patch_dialog = memnew(FileDialog);
    patch_dialog->set_file_mode(FileDialog::FILE_MODE_SAVE_FILE);
    patch_dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
    patch_dialog->set_title("Export a new K8 native MAPB transform patch (JSON only)");
    patch_dialog->add_filter("*.json", "K8 Transform Patch");
    add_child(patch_dialog);
    patch_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_patch_target_selected));
}

void EDF6NativeMapSelectionPlugin::_notification(int p_what) {
    if (p_what == NOTIFICATION_ENTER_TREE) {
        // EditorNode creates its forwarding list after constructing built-in plugins.
        set_input_event_forwarding_always_enabled();
        if (!is_connected(SNAME("scene_changed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_ensure_editable_lighting))) {
            connect(SNAME("scene_changed"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_ensure_editable_lighting));
        }
    }
}

bool EDF6NativeMapSelectionPlugin::_native_tools(String &r_python, String &r_tools, String &r_error) const {
    OS *os = OS::get_singleton();
    r_python = os->get_environment("EDF6_AUTHORING_SUITE_PYTHON").strip_edges();
    if (r_python.is_empty()) r_python = "python";
    r_tools = os->get_environment("EDF6_AUTHORING_SUITE_NATIVE_TOOLS").strip_edges();
    if (r_tools.is_empty()) {
        const String backend = os->get_environment("EDF6_AUTHORING_SUITE_BACKEND").strip_edges();
        if (!backend.is_empty()) {
            const String derived = backend.path_join("../../Automation/knowledge_integration").simplify_path();
            if (FileAccess::exists(derived.path_join("native_map_fork_build.py"))) r_tools = derived;
        }
    }
    if (r_tools.is_empty() || !FileAccess::exists(r_tools.path_join("native_map_fork_build.py"))) {
        r_error = "Native tools not found. Set the Native tools folder (Project/Automation/knowledge_integration) in EDF6 > Shared Folders...";
        return false;
    }
    return true;
}

// The bindings pin the SHA of every file they were made from. Set Vegetation, Paint
// Vegetation and Expand rewrite the MAC and the terrain of a generated map; bindings
// (and an editable scene) made before that belong to the old map.
static bool _bindings_match_files(const String &p_bindings, EDF6NativeMapContext3D *p_context) {
    const Variant parsed = JSON::parse_string(FileAccess::get_file_as_string(p_bindings));
    if (parsed.get_type() != Variant::DICTIONARY) return false;
    const Dictionary source = Dictionary(parsed).get("source", Dictionary());
    if (String(source.get("mac_sha256", String())).to_lower() != p_context->get_mac_sha256().to_lower()) return false;
    const Dictionary hashes = source.get("resource_sha256_by_name", Dictionary());
    // A second Set Vegetation changes only the RAB.
    const String rab = hashes.get(p_context->get_rab_path().get_file(), String());
    if (!rab.is_empty() && rab.to_lower() != p_context->get_rab_sha256().to_lower()) return false;
    const PackedStringArray fmbs = p_context->get_fmb_paths();
    for (int i = 0; i < fmbs.size(); i++) {
        const String want = hashes.get(fmbs[i].get_file(), String());
        if (!want.is_empty() && want.to_lower() != FileAccess::get_sha256(fmbs[i]).to_lower()) return false;
    }
    return true;
}

bool EDF6NativeMapSelectionPlugin::_auto_build_v3(EDF6NativeMapContext3D *p_context, String &r_v3, String &r_error) {
    const String mac = p_context->get_mac_path();
    const String dir = mac.get_base_dir();
    const String stem = mac.get_file().get_basename();
    const String mad = dir.path_join(stem + ".MAD");
    r_v3 = dir.path_join(stem + ".V3.json");
    if (FileAccess::exists(r_v3)) {
        if (_bindings_match_files(r_v3, p_context)) return true;
        DirAccess::remove_absolute(r_v3); // a generated cache of the old files; built again below
    }
    if (!FileAccess::exists(mad)) {
        r_error = "no MAD next to the cached MAC (reopen the map from the game index)";
        return false;
    }
    String python, tools;
    if (!_native_tools(python, tools, r_error)) return false;
    List<String> args;
    args.push_back(tools.path_join("build_nat093_v3_source_sidecar.py"));
    args.push_back("--mac"); args.push_back(mac);
    args.push_back("--mad"); args.push_back(mad);
    args.push_back("--rab"); args.push_back(p_context->get_rab_path());
    const PackedStringArray fmbs = p_context->get_fmb_paths();
    for (int i = 0; i < fmbs.size(); i++) { args.push_back("--fmb"); args.push_back(fmbs[i]); }
    args.push_back("--output"); args.push_back(r_v3);
    args.push_back("--provenance"); args.push_back("UNVERIFIED_USER_SUPPLIED");
    String output;
    int exit_code = -1;
    Error err = FAILED;
    EDF6Progress::run("Reading every object of the map files", [&]() { err = EDF6ToolLog::execute(python, args, &output, &exit_code, true); });
    if (err != OK || exit_code != 0 || !FileAccess::exists(r_v3)) {
        // The last line of a Python failure is its message; the whole output is in the tool log.
        String last;
        const PackedStringArray lines = output.strip_edges().split("\n");
        for (int i = lines.size() - 1; i >= 0 && last.is_empty(); i--) last = lines[i].strip_edges();
        r_error = "V3 source bindings build failed: " + (last.is_empty() ? String("no output") : last) + " (full text: EDF6 > Open Tool Log)";
        return false;
    }
    return true;
}


namespace {
const char *WEATHER_META = "edf6_weather_profiles_v1";

struct ProfileField {
    String key;
    String title;
    double minimum;
    double maximum;
};

static Vector<ProfileField> profile_fields() {
    Vector<ProfileField> fields;
    fields.push_back({"_wind", "Wind", 0, 1000});
    fields.push_back({"_farClipZ", "View distance (m)", 1, 1000000});
    fields.push_back({"_distantFarClipZ", "Distant view (m)", 1, 1000000});
    const String channel[] = {"Red", "Green", "Blue", "Alpha"};
    for (const String &fog : { String("_fog"), String("_brightnessFog") }) {
        const String prefix = fog == "_fog" ? "Fog  /  " : "Brightness fog  /  ";
        fields.push_back({fog + "/0", prefix + "Start (m)", 0, 1000000});
        fields.push_back({fog + "/3", prefix + "Width (m)", 0.001, 1000000});
        fields.push_back({fog + "/2", prefix + "Curve", 0.01, 16});
        for (int c = 0; c < 4; ++c) {
            fields.push_back({fog + "/1/" + itos(c), prefix + channel[c], 0, c == 3 ? 1.0 : 16.0});
        }
    }
    for (int c = 0; c < 3; ++c) fields.push_back({"_ambient/" + itos(c), "Ambient  /  " + channel[c], 0, 16});
    for (int c = 0; c < 3; ++c) {
        fields.push_back({"_sky/0/" + itos(c), "Sky tint  /  " + channel[c], 0, 16});
    }
    for (int i = 0; i < 4; ++i) {
        const String prefix = "Light " + itos(i + 1) + "  /  ";
        const String axis[] = {"X", "Y", "Z"};
        for (int c = 0; c < 3; ++c) {
            fields.push_back({"_lights/" + itos(i) + "/0/" + itos(c), prefix + channel[c], 0, 16});
            fields.push_back({"_lights/" + itos(i) + "/1/" + itos(c), prefix + "Specular " + channel[c], 0, 16});
            fields.push_back({"_lights/" + itos(i) + "/2/" + itos(c), prefix + "Direction " + axis[c], -16, 16});
        }
    }
    return fields;
}

static Dictionary profile_values(const Dictionary &doc, const String &preset) {
    Dictionary fields;
    for (const Dictionary &entry : Array(doc.get("variables", Array()))) {
        if (String(entry.get("name", "")).to_upper() != preset || String(entry.get("type", "")) != "extra") continue;
        const Dictionary profile = entry["value"];
        for (const Dictionary &v : Array(profile.get("variables", Array()))) {
            const String key = v.get("name", "");
            if (fields.has(key)) return Dictionary();
            fields[key] = v;
        }
    }
    return fields;
}
}

void EDF6NativeMapSelectionPlugin::open_weather_profiles() {
    auto *root = Object::cast_to<EDF6MapProject3D>(get_editor_interface()->get_edited_scene_root());
    if (!root || root->get_native_source_bindings_path().is_empty()) {
        _refuse("Open an editable native map to edit its weather profiles.");
        return;
    }
    if (weather_dialog && weather_dialog->is_visible()) {
        weather_dialog->grab_focus();
        return;
    }
    if (!weather_dialog) {
        weather_dialog = memnew(ConfirmationDialog);
        weather_dialog->set_title("Weather profiles");
        weather_dialog->set_wrap_controls(false);
        weather_dialog->set_hide_on_ok(false);
        weather_dialog->set_ok_button_text("Save and activate");
        weather_dialog->set_exclusive(false);
        weather_dialog->add_button("Preview", false, "preview");
        weather_dialog->connect("visibility_changed", callable_mp(this, &EDF6NativeMapSelectionPlugin::_weather_closed));
        weather_reset = weather_dialog->add_button("Use originals", false, "original");
        auto *box = memnew(VBoxContainer);
        weather_dialog->add_child(box);
        auto *tabs = memnew(HBoxContainer);
        box->add_child(tabs);
        weather_map_tab = memnew(Button);
        weather_editor_tab = memnew(Button);
        weather_copy = memnew(Button);
        for (auto *button : {weather_map_tab, weather_editor_tab, weather_copy}) {
            button->set_h_size_flags(Control::SIZE_EXPAND_FILL);
            tabs->add_child(button);
        }
        weather_map_tab->set_text("Map Environment");
        weather_editor_tab->set_text("Editor Environment");
        weather_map_tab->set_toggle_mode(true);
        weather_editor_tab->set_toggle_mode(true);
        weather_map_tab->connect("pressed", callable_mp(this, &EDF6NativeMapSelectionPlugin::_weather_mode).bind(false, false));
        weather_editor_tab->connect("pressed", callable_mp(this, &EDF6NativeMapSelectionPlugin::_weather_mode).bind(true, false));
        weather_copy->connect("pressed", callable_mp(this, &EDF6NativeMapSelectionPlugin::_weather_mode).bind(false, true));
        weather_copy->set_tooltip_text("Copy these fields into the other tab as a new draft. Save there to activate it.");
        weather_source = memnew(OptionButton);
        box->add_child(weather_source);
        weather_name = memnew(LineEdit);
        weather_name->set_placeholder("Variant name in this scene");
        weather_name->set_max_length(48);
        box->add_child(weather_name);
        weather_status = memnew(Label);
        weather_status->set_size(Size2(560, 62));
        weather_status->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
        weather_status->set_max_lines_visible(3);
        box->add_child(weather_status);
        auto *scroll = memnew(ScrollContainer);
        scroll->set_v_size_flags(Control::SIZE_EXPAND_FILL);
        scroll->set_horizontal_scroll_mode(ScrollContainer::SCROLL_MODE_DISABLED);
        box->add_child(scroll);
        weather_rows = memnew(VBoxContainer);
        weather_rows->set_h_size_flags(Control::SIZE_EXPAND_FILL);
        scroll->add_child(weather_rows);
        weather_light = memnew(VBoxContainer);
        box->add_child(weather_light);
        weather_source->connect("item_selected", callable_mp(this, &EDF6NativeMapSelectionPlugin::_weather_selected));
        weather_dialog->connect("confirmed", callable_mp(this, &EDF6NativeMapSelectionPlugin::_weather_save));
        weather_dialog->connect("custom_action", callable_mp(this, &EDF6NativeMapSelectionPlugin::_weather_original));
        add_child(weather_dialog);
    }
    weather_root = root->get_instance_id();
    weather_drafts[0] = Dictionary();
    weather_drafts[1] = Dictionary();
    _weather_mode(false, false);
    if (!weather_source->get_item_count()) return;
    if (light_panel && light_option) {
        light_panel->hide();
        light_option->get_parent()->reparent(weather_light, false);
        _sync_light_panel();
    }
    weather_dialog->popup_centered_clamped(Size2i(640, 720));
    const auto *main = EditorNode::get_singleton()->get_window();
    const Point2i corner(12, MAX(0, (main->get_size().y - weather_dialog->get_size().y) / 2));
    weather_dialog->set_position(weather_dialog->is_embedded() ? corner : main->get_position() + corner);
}

void EDF6NativeMapSelectionPlugin::_weather_mode(bool editor, bool copy) {
    auto *root = ObjectDB::get_instance<EDF6MapProject3D>(weather_root);
    if (!root || root != get_editor_interface()->get_edited_scene_root()) return;
    if (copy) editor = !weather_editor;
    weather_map_tab->set_pressed_no_signal(!editor);
    weather_editor_tab->set_pressed_no_signal(editor);
    if (weather_dialog->is_visible()) {
        if (editor == weather_editor) return;
        if (weather_rows->get_child_count()) {
            Dictionary draft = Dictionary(weather_source->get_item_metadata(weather_source->get_selected())).duplicate(true);
            draft["values"] = _weather_changes();
            draft["typed"] = weather_name->get_text();
            draft["hash"] = weather_rows->get_meta("sha256");
            weather_drafts[weather_editor] = draft;
            if (copy) {
                Dictionary transferred = draft.duplicate(true);
                transferred["name"] = "";
                const Dictionary destination = editor ? _view_state(root) : Dictionary(root->get_meta(WEATHER_META, Dictionary()));
                const Dictionary existing = destination.get("saved", Dictionary());
                String base = String(draft["typed"]).strip_edges();
                if (base.is_empty()) base = draft["preset"];
                base = base.left(32) + (editor ? " (view)" : " (map)");
                String name = base;
                for (int n = 2; existing.has(name); ++n) name = base + " " + itos(n);
                transferred["typed"] = name;
                weather_drafts[editor] = transferred;
            }
        }
        if (weather_testing) {
            weather_testing = false;
            auto *lighting = Object::cast_to<EDF6NativeMapContext3D>(root->get_node_or_null(NodePath("EDF6NativeLighting")));
            if (lighting) _restore_environment(root, lighting);
        }
    }
    weather_editor = editor;
    weather_copy->set_text(editor ? "Copy to Map" : "Copy to Editor");
    weather_reset->set_text(editor ? "Use Map Environment" : "Use originals");
    weather_dialog->set_ok_button_text(editor ? "Save editor view" : "Save and activate");
    weather_name->set_placeholder(editor ? "Editor profile name (local to this map)" : "Variant name in this scene");
    const Dictionary draft = weather_drafts[editor];
    const auto *lighting = Object::cast_to<EDF6NativeMapContext3D>(root->get_node_or_null(NodePath("EDF6NativeLighting")));
    const String mac = lighting ? lighting->get_mac_path() : String(root->get_meta("edf6_native_original_mac_path", String()));
    const String prefix = mac.get_file().get_basename().to_upper() + "_";
    const Dictionary state = editor ? _view_state(root) : Dictionary(root->get_meta(WEATHER_META, Dictionary()));
    const Dictionary saved = state.get("saved", Dictionary());
    const String active = state.get("active", "");
    weather_source->clear();
    int selected = 0;
    for (const String &file : DirAccess::get_files_at(mac.get_base_dir())) {
        if (!file.to_upper().begins_with(prefix) || file.get_extension().to_upper() != "MAE") continue;
        const String preset = file.get_basename().to_upper().substr(prefix.length());
        Dictionary source;
        source["path"] = mac.get_base_dir().path_join(file);
        source["preset"] = preset;
        const String default_preset = lighting ? String(lighting->get_meta("edf6_default_preset", "fine")).to_upper() : String("FINE");
        if (preset == default_preset && active.is_empty()) selected = weather_source->get_item_count();
        weather_source->add_item("Original  /  " + preset);
        weather_source->set_item_metadata(-1, source);
        for (const KeyValue<Variant, Variant> &kv : saved) {
            const Dictionary variant = kv.value;
            if (variant.get("preset", "") != preset) continue;
            Dictionary item = source.duplicate();
            item["name"] = kv.key;
            item["variant"] = variant;
            if (String(kv.key) == active) selected = weather_source->get_item_count();
            weather_source->add_item("Saved  /  " + preset + "  /  " + String(kv.key));
            weather_source->set_item_metadata(-1, item);
        }
    }
    if (!weather_source->get_item_count()) {
        weather_dialog->hide();
        _refuse("No weather MAE files found next to the map MAC.");
        return;
    }
    if (!draft.is_empty()) {
        for (int i = 0; i < weather_source->get_item_count(); ++i) {
            const Dictionary option = weather_source->get_item_metadata(i);
            if (option.get("preset", "") == draft.get("preset", "") && option.get("name", "") == draft.get("name", "")) {
                selected = i;
                break;
            }
        }
    }
    weather_source->select(selected);
    _weather_selected(selected);
    if (!draft.is_empty() && weather_rows->get_child_count() && draft.get("hash", "") == weather_rows->get_meta("sha256")) {
        const Dictionary values = draft["values"];
        weather_name->set_text(draft["typed"]);
        for (int i = 0; i < weather_rows->get_child_count(); ++i) {
            auto *spin = Object::cast_to<SpinBox>(weather_rows->get_child(i)->get_child(1));
            spin->set_value(values.get(spin->get_meta("field"), spin->get_meta("baseline")));
        }
        if (copy) weather_status->set_text(editor ? "Copied from Map. Save editor view to use it locally." :
                "Copied from Editor. Save and activate to change the map export.");
    }
}

void EDF6NativeMapSelectionPlugin::_weather_selected(int index) {
    while (weather_rows->get_child_count()) {
        Node *node = weather_rows->get_child(0);
        weather_rows->remove_child(node);
        node->queue_free();
    }
    const Dictionary item = weather_source->get_item_metadata(index);
    const String path = item["path"];
    const Dictionary variant = item.get("variant", Dictionary());
    const Dictionary edits = variant.get("values", Dictionary());
    weather_name->set_text(item.get("name", ""));
    weather_copy->set_disabled(true);
    weather_dialog->get_ok_button()->set_disabled(true);
    String error;
    const String hash = FileAccess::get_sha256(path);
    const Dictionary doc = EDF6NativeWeatherEnv::load_weathers_from_mae(path, error);
    if (doc.is_empty() || hash.is_empty() || (!variant.is_empty() && variant.get("sha256", "") != hash)) {
        weather_status->set_text(error.is_empty() ? String("Source changed. Start from the original profile.") : error);
        return;
    }
    weather_rows->set_meta("sha256", hash);
    const Dictionary fields = profile_values(doc, item["preset"]);
    for (const ProfileField &field : profile_fields()) {
        const PackedStringArray steps = field.key.split("/");
        Dictionary node = fields.get(steps[0], Dictionary());
        for (int i = 1; i < steps.size(); ++i) {
            if (String(node.get("type", "")) != "ptr") { node = Dictionary(); break; }
            const Array children = node["value"];
            const int pos = steps[i].to_int();
            if (pos >= children.size()) { node = Dictionary(); break; }
            node = children[pos];
        }
        if (String(node.get("type", "")) != "double") continue;
        const double original = node["value"];
        if (!Math::is_finite(original) || original < field.minimum || original > field.maximum) continue;
        auto *row = memnew(HBoxContainer);
        auto *label = memnew(Label);
        const bool game_only = field.key == "_wind" || field.key.ends_with("ClipZ");
        label->set_text(field.title + (game_only ? "  (game only)" : ""));
        label->set_h_size_flags(Control::SIZE_EXPAND_FILL);
        label->set_tooltip_text("Original: " + rtos(original));
        row->add_child(label);
        auto *spin = memnew(SpinBox);
        spin->set_min(field.minimum);
        spin->set_max(field.maximum);
        spin->set_step(0.000001);
        spin->set_value(original);
        spin->set_meta("baseline", spin->get_value());
        spin->set_meta("field", field.key);
        spin->set_value(edits.get(field.key, original));
        spin->set_custom_minimum_size(Size2(195, 0));
        row->add_child(spin);
        weather_rows->add_child(row);
    }
    const bool empty = !weather_rows->get_child_count();
    weather_copy->set_disabled(empty);
    weather_dialog->get_ok_button()->set_disabled(empty);
    if (!empty) {
        Node *root = ObjectDB::get_instance<Node>(weather_root);
        if (!root) return;
        const String view = _view_state(root).get("active", "");
        const String map = Dictionary(root->get_meta(WEATHER_META, Dictionary())).get("active", "");
        const String current = "Map: " + (map.is_empty() ? String("originals") : map) +
                "    |    Editor: " + (view.is_empty() ? String("follows map") : view) + "\n";
        weather_status->set_text(current + (weather_editor ?
                "Local only. Use Map Environment restores the map and keeps saved views." :
                "Build Map Copy uses the active map profile. Save the scene to keep it."));
        return;
    }
    weather_status->set_text("No recognized numeric profile in this MAE.");
}

void EDF6NativeMapSelectionPlugin::_weather_commit(const Dictionary &state) {
    auto *root = ObjectDB::get_instance<EDF6MapProject3D>(weather_root);
    if (!root || root != get_editor_interface()->get_edited_scene_root()) return;
    if (weather_editor) {
        auto *settings = EditorSettings::get_singleton();
        if (!settings) return;
        settings->set_project_metadata("edf6_environment", _view_key(root), state);
        weather_testing = false;
        auto *lighting = Object::cast_to<EDF6NativeMapContext3D>(root->get_node_or_null(NodePath("EDF6NativeLighting")));
        if (lighting) _restore_environment(root, lighting);
        weather_dialog->hide();
        _set_status(String(state.get("active", "")).is_empty() ? "View follows the map." : "Editor view saved locally. Map export unchanged.");
        return;
    }
    auto *undo = get_undo_redo();
    undo->create_action("Select map weather profile", UndoRedo::MERGE_DISABLE, root);
    undo->add_do_method(this, "_weather_apply", root, state);
    undo->add_undo_method(this, "_weather_apply", root, root->get_meta(WEATHER_META, Dictionary()));
    undo->commit_action();
    weather_dialog->hide();
    _set_status("Weather settings updated. Save the scene and build a map copy.");
}

Dictionary EDF6NativeMapSelectionPlugin::_weather_changes() {
    Dictionary changes;
    for (int i = 0; i < weather_rows->get_child_count(); ++i) {
        auto *spin = Object::cast_to<SpinBox>(weather_rows->get_child(i)->get_child(1));
        if (spin->get_line_edit()->has_focus()) spin->apply();
        if (spin->get_value() != double(spin->get_meta("baseline"))) changes[spin->get_meta("field")] = spin->get_value();
    }
    return changes;
}

void EDF6NativeMapSelectionPlugin::_weather_apply(Node *root, const Dictionary &state) {
    if (!root) return;
    root->set_meta(WEATHER_META, state);
    weather_testing = false;
    auto *lighting = Object::cast_to<EDF6NativeMapContext3D>(root->get_node_or_null(NodePath("EDF6NativeLighting")));
    if (lighting) _restore_environment(root, lighting);
}

void EDF6NativeMapSelectionPlugin::_weather_closed() {
    if (weather_dialog->is_visible()) return;
    if (weather_light && weather_light->get_child_count() && light_panel) {
        weather_light->get_child(0)->reparent(light_panel, false);
    }
    if (!weather_testing) return;
    weather_testing = false;
    auto *root = ObjectDB::get_instance<EDF6MapProject3D>(weather_root);
    if (!root) return;
    auto *lighting = Object::cast_to<EDF6NativeMapContext3D>(root->get_node_or_null(NodePath("EDF6NativeLighting")));
    if (lighting) _restore_environment(root, lighting);
}

void EDF6NativeMapSelectionPlugin::_weather_original(const StringName &action) {
    auto *root = ObjectDB::get_instance<EDF6MapProject3D>(weather_root);
    if (!root || root != get_editor_interface()->get_edited_scene_root()) return;
    if (action == StringName("preview") && weather_rows->get_child_count()) {
        auto *lighting = Object::cast_to<EDF6NativeMapContext3D>(root->get_node_or_null(NodePath("EDF6NativeLighting")));
        if (!lighting) {
            weather_status->set_text("Lighting is unavailable in this scene.");
            return;
        }
        Dictionary preview = Dictionary(weather_source->get_item_metadata(weather_source->get_selected())).duplicate();
        preview["values"] = _weather_changes();
        weather_testing = true;
        _set_weather_preview(lighting, preview);
        weather_status->set_text("Previewing sky, light and fog. Cancel restores the active profile. Wind and clipping require a game test.");
        return;
    }
    if (action != StringName("original")) return;
    Dictionary state = (weather_editor ? _view_state(root) : Dictionary(root->get_meta(WEATHER_META, Dictionary()))).duplicate(true);
    state["active"] = "";
    _weather_commit(state);
}

void EDF6NativeMapSelectionPlugin::_weather_save() {
    auto *root = ObjectDB::get_instance<EDF6MapProject3D>(weather_root);
    if (!root || !weather_rows->get_child_count()) return;
    Dictionary state = (weather_editor ? _view_state(root) : Dictionary(root->get_meta(WEATHER_META, Dictionary()))).duplicate(true);
    Dictionary saved = state.get("saved", Dictionary());
    const String name = weather_name->get_text().strip_edges();
    const Dictionary item = weather_source->get_item_metadata(weather_source->get_selected());
    if (name.is_empty() || !name.is_valid_filename() || (saved.has(name) && item.get("name", "") != name)) {
        weather_status->set_text("Choose an unused name, or select the saved variant to update it.");
        return;
    }
    const Dictionary changes = _weather_changes();
    if (!weather_editor && changes.is_empty()) {
        weather_status->set_text("Change at least one value or select Use originals.");
        return;
    }
    if (FileAccess::get_sha256(item["path"]) != String(weather_rows->get_meta("sha256"))) {
        weather_status->set_text("Source changed. Reopen this profile.");
        return;
    }
    Dictionary variant;
    variant["name"] = name;
    variant["preset"] = item["preset"];
    variant["sha256"] = weather_rows->get_meta("sha256");
    variant["values"] = changes;
    saved[name] = variant;
    state["saved"] = saved;
    state["active"] = name;
    _weather_commit(state);
}

void EDF6NativeMapSelectionPlugin::_begin_build_native_copy() {
    if (fork_pid > 0) {
        _refuse("Native copy build already running");
        return;
    }
    EditorInterface *editor = get_editor_interface();
    EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
    if (!root || root->get_native_source_bindings_path().is_empty()) {
        _refuse("Native copy: open an imported native map scene (Import editable native scene) first");
        return;
    }
    const String bindings = root->get_native_source_bindings_path();
    const String dir = (bindings.begins_with("res://") || bindings.begins_with("user://")) ?
            ProjectSettings::get_singleton()->globalize_path(bindings).get_base_dir() : bindings.get_base_dir();
    const String want_sha = root->get_native_source_mac_sha256();
    String family;
    Ref<DirAccess> da = DirAccess::open(dir);
    if (da.is_valid()) {
        da->list_dir_begin();
        for (String f = da->get_next(); !f.is_empty(); f = da->get_next()) {
            if (da->current_is_dir() || f.get_extension().to_lower() != "mac") continue;
            if (FileAccess::get_sha256(dir.path_join(f)).to_lower() == want_sha) { family = f.get_basename().to_upper(); break; }
        }
        da->list_dir_end();
    }
    String source_dir = dir;
    if (family.is_empty()) {
        // Edit Map keeps the bindings next to the scene; the map files stay where they were opened.
        const String original = root->get_meta(SNAME("edf6_native_original_mac_path"), String());
        if (!original.is_empty() && FileAccess::exists(original) && FileAccess::get_sha256(original).to_lower() == want_sha) {
            family = original.get_file().get_basename().to_upper();
            source_dir = original.get_base_dir();
        }
    }
    if (family.is_empty()) {
        _refuse("Native copy: the source MAC matching this scene was not found next to its V3 bindings");
        return;
    }
    fork_source_dir = source_dir;
    fork_source_family = family;
    const String base = family.begins_with("IG_") ? family.substr(3) : family;
    fork_name_edit->set_text("IG_" + base + "_EDIT1");
    fork_dialog->popup_centered();
}

// NB-2.5: the objects an editor-side refusal names ("MAPB_T2_00000012", "record 12", "placement 12").
static Array _nb25_targets_from_text(const String &p_error) {
    Array targets;
    const int token = p_error.find("MAPB_T2_");
    if (token >= 0 && p_error.substr(token + 8, 8).is_valid_int()) {
        Dictionary t;
        t["ref"] = p_error.substr(token, 16);
        t["label"] = "object " + itos(p_error.substr(token + 8, 8).to_int());
        targets.push_back(t);
        return targets;
    }
    for (const char *word : { "record ", "placement " }) {
        const int at = p_error.find(word);
        if (at < 0) continue;
        int end = at + String(word).length();
        const int begin = end;
        while (end < p_error.length() && is_digit(p_error[end])) end++;
        if (end == begin) continue;
        Dictionary t;
        t["ref"] = vformat("MAPB_T2_%08d", p_error.substr(begin, end - begin).to_int());
        t["label"] = "object " + p_error.substr(begin, end - begin);
        targets.push_back(t);
        return targets;
    }
    return targets;
}

// NB-2.5: a refused or failed Build Map Copy becomes PROBLEMS rows; one row per named object, so a click selects it.
static void _nb25_report_problems(const String &p_stage_label, const String &p_error, const Array &p_targets, bool p_written = false) {
    if (!EDF6MissionStudioEditorPlugin::active) return;
    const String first_line = p_error.get_slicec('\n', 0).strip_edges();
    const String verb = p_written ? "failed" : "refused";
    const String remediation = p_written ?
            String("The copy was written but did not verify: do not use it. Delete its folder in res://native_forks, then build again.") :
            p_targets.is_empty() ?
            String("Correct the reported edit or setting, then run Build Map Copy again. No files were written.") :
            String("Click the row to select the object, undo or change its edit, then run Build Map Copy again. No files were written.");
    Array rows;
    const int shown = MIN(p_targets.size(), 20);
    for (int i = 0; i < MAX(shown, 1); i++) {
        Dictionary row;
        row["severity"] = "error";
        row["phase"] = "native-copy-build";
        row["remediation"] = remediation;
        row["details"] = p_error;
        if (i < shown && p_targets[i].get_type() == Variant::DICTIONARY) {
            const Dictionary target = p_targets[i];
            row["target_ref"] = String(target.get("ref", ""));
            row["message"] = "Build Map Copy " + verb + " (" + p_stage_label + ", " + String(target.get("label", target.get("ref", ""))) + "): " + first_line;
        } else {
            row["message"] = "Build Map Copy " + verb + " (" + p_stage_label + "): " + first_line;
        }
        rows.push_back(row);
    }
    EDF6MissionStudioEditorPlugin::active->report_native_build_problems(rows);
}

static void _nb25_report_editor_refusal(const String &p_error) {
    _nb25_report_problems("Collecting your changes", p_error, _nb25_targets_from_text(p_error));
}

void EDF6NativeMapSelectionPlugin::_fork_confirmed() {
    const String name = fork_name_edit->get_text().strip_edges().to_upper();
    bool ok = name.begins_with("IG_") && name.length() > 3 && name.length() <= 64;
    for (int i = 0; ok && i < name.length(); i++) {
        const char32_t ch = name[i];
        ok = (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9') || ch == '_';
    }
    if (!ok) {
        _refuse("Native copy: invalid name; use IG_ followed by A-Z, 0-9 and _");
        return;
    }
    EditorInterface *editor = get_editor_interface();
    EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
    if (!root) return;
    String python, tools, error;
    if (!_native_tools(python, tools, error)) {
        _refuse("Native copy: tools missing (see Output)");
        ERR_PRINT("EDF6 NB-2: " + error);
        _nb25_report_problems("Native tools", error, Array());
        return;
    }
    const String forks = ProjectSettings::get_singleton()->globalize_path("res://native_forks");
    DirAccess::make_dir_recursive_absolute(forks);
    fork_output_dir = forks.path_join(name);
    fork_result_path = forks.path_join("." + name + ".result.json");
    const String k8 = forks.path_join("." + name + ".k8.json");
    if (DirAccess::dir_exists_absolute(fork_output_dir)) {
        _refuse("Native copy: res://native_forks/" + name + " already exists; choose another name");
        return;
    }
    EDF6Progress::Scope progress("Build Map Copy: " + name);
    EDF6Progress::phase("Collecting your changes", 0.0f, 1.0f);
    if (FileAccess::exists(k8)) DirAccess::remove_absolute(k8);
    if (FileAccess::exists(fork_result_path)) DirAccess::remove_absolute(fork_result_path);
    const String dup = forks.path_join("." + name + ".duplicates.json");
    if (FileAccess::exists(dup)) DirAccess::remove_absolute(dup);
    EDF6NativeSceneTransformExport::CopyEdits edits;
    if (!EDF6NativeSceneTransformExport::write_copy_edits(root, k8, dup, edits, error)) {
        _refuse("Native copy: " + error.substr(0, 140));
        ERR_PRINT("EDF6 NB-2 native copy: " + error);
        _nb25_report_editor_refusal(error);
        return;
    }
    fork_hidden = edits.hidden;
    List<String> model_args;
    if (!EDF6NativeModelLibrary::write_edits(root, edits.foreign, forks.path_join("." + name), model_args, error)) {
        _refuse("Native copy: " + error.substr(0, 140));
        _fork_report("Build Map Copy: refused", "No files were written.\n\n" + error);
        _nb25_report_editor_refusal(error);
        return;
    }
    // F3: sculpted terrain goes through F2 (FMB) and F4 (collision) in the builder.
    List<String> field_args;
    if (!EDF6FieldSculptPlugin::write_edits(root, forks.path_join("." + name), field_args, error)) {
        _refuse("Native copy: " + error);
        _nb25_report_problems("Terrain", error, Array());
        return;
    }
    List<String> material_args;
    if (!EDF6NativeMaterialEditor::write_edits(root, forks.path_join("." + name), material_args, error, edits.placement_indices)) {
        _refuse("Native copy: " + error.substr(0, 140));
        _fork_report("Build Map Copy: refused", "No files were written.\n\n" + error);
        _nb25_report_editor_refusal(error);
        return;
    }
    String fmb_tools;
    if (!field_args.is_empty()) {
        fmb_tools = OS::get_singleton()->get_environment("EDF6_AUTHORING_SUITE_FMB_TOOL_ROOT").strip_edges();
        if (fmb_tools.is_empty()) fmb_tools = tools.path_join("fmb_tools"); // local copy, not in Git
        if (fmb_tools.is_empty() || !FileAccess::exists(fmb_tools.path_join("fmb_tool.py"))) {
            _refuse("Native copy: terrain edits need fmb_tool.py and cmpl_tool.py in " + fmb_tools + " (or EDF6_AUTHORING_SUITE_FMB_TOOL_ROOT)");
            _nb25_report_problems("Native tools", "Terrain edits need fmb_tool.py and cmpl_tool.py in " + fmb_tools + " (or EDF6_AUTHORING_SUITE_FMB_TOOL_ROOT).", Array());
            return;
        }
    }
    List<String> args;
    args.push_back(tools.path_join("native_map_fork_build.py"));
    args.push_back("--source-dir"); args.push_back(fork_source_dir);
    args.push_back("--source-family"); args.push_back(fork_source_family);
    args.push_back("--fork-family"); args.push_back(name);
    args.push_back("--output-dir"); args.push_back(fork_output_dir);
    args.push_back("--k8-patch"); args.push_back(k8);
    const Dictionary weather_state = root->get_meta(WEATHER_META, Dictionary());
    const String active_weather = weather_state.get("active", "");
    if (!active_weather.is_empty()) {
        const Dictionary saved = weather_state.get("saved", Dictionary());
        const String path = forks.path_join("." + name + ".weather.json");
        Ref<FileAccess> file = FileAccess::open(path, FileAccess::WRITE);
        if (!saved.has(active_weather) || file.is_null() || !file->store_string(JSON::stringify(saved[active_weather], " ", true, true))) {
            _refuse("Could not export the active weather variant.");
            _nb25_report_problems("Weather", "Could not export the active weather variant.", Array());
            return;
        }
        file->close();
        args.push_back("--weather-variant");
        args.push_back(path);
    }
    if (edits.added > 0) { args.push_back("--duplicates"); args.push_back(dup); }
    if (!field_args.is_empty()) {
        for (const String &arg : field_args) args.push_back(arg);
        args.push_back("--fmb-tool-root"); args.push_back(fmb_tools);
    }
    for (const String &arg : material_args) args.push_back(arg);
    for (const String &arg : model_args) args.push_back(arg);
    args.push_back("--result-json"); args.push_back(fork_result_path);
    const String reserved = fork_source_dir.path_join("reserved_families.txt");
    if (FileAccess::exists(reserved)) { args.push_back("--reserved-families-file"); args.push_back(reserved); }
    ProcessID pid = 0;
    if (EDF6ToolLog::create_process(python, args, &pid) != OK || pid <= 0) {
        _refuse("Native copy: could not start the build process");
        _nb25_report_problems("Building the copy", "Could not start the build process: " + python, Array());
        return;
    }
    fork_pid = int(pid);
    fork_family = name;
    _set_status("Building native copy " + name + "...");
    const String stage_path = fork_result_path.get_basename() + ".stage";
    const uint64_t started = OS::get_singleton()->get_ticks_msec();
    while (OS::get_singleton()->is_process_running(fork_pid)) {
        // The worker replaces this optional progress file while we poll it.
        Error stage_error;
        const String stage = FileAccess::get_file_as_string(stage_path, &stage_error);
        EDF6Progress::report(vformat("%s (%d s)", stage.is_empty() ? String("Starting") : stage.substr(stage.find_char(32) + 1),
                int((OS::get_singleton()->get_ticks_msec() - started) / 1000)), stage.to_float());
        OS::get_singleton()->delay_usec(50000);
    }
    if (FileAccess::exists(stage_path)) DirAccess::remove_absolute(stage_path);
    fork_crash = EDF6ToolLog::finished(pid);
    _fork_finished();
}

// The toolbar label is short; the result of a build is said in full.
void EDF6NativeMapSelectionPlugin::_fork_report(const String &p_title, const String &p_text, const String &p_copy_dir) {
    AcceptDialog *dialog = memnew(AcceptDialog);
    dialog->set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
    if (!p_copy_dir.is_empty()) {
        Button *mission = dialog->add_button("Create Mission on It", true, "mission");
        mission->set_tooltip_text("A new mission scene on this map copy, in a Bundle ready to publish and test.");
        mission->connect(SceneStringName(pressed), callable_mp(this, &EDF6NativeMapSelectionPlugin::_mission_on_copy).bind(dialog, p_copy_dir));
    }
    if (p_copy_dir.is_empty()) { // a refusal or an error: what the tools did is in the log
        Button *log = dialog->add_button("Open Log", false, "log");
        log->set_tooltip_text(EDF6ToolLog::path());
        log->connect(SceneStringName(pressed), callable_mp_static(&EDF6NativeMapSelectionPlugin::_open_tool_log));
    }
    dialog->set_title(p_title);
    dialog->set_text(p_text);
    dialog->set_autowrap(true);
    dialog->set_min_size(Size2i(620, 0));
    dialog->connect(SceneStringName(confirmed), callable_mp((Node *)dialog, &Node::queue_free));
    dialog->connect(SNAME("canceled"), callable_mp((Node *)dialog, &Node::queue_free));
    add_child(dialog);
    callable_mp((Window *)dialog, &Window::popup_centered).call_deferred(Size2i()); // The progress window may still be open.
}

void EDF6NativeMapSelectionPlugin::_open_tool_log() {
    OS::get_singleton()->shell_open(EDF6ToolLog::path());
}

void EDF6NativeMapSelectionPlugin::_mission_on_copy(Node *p_dialog, const String &p_copy_dir) {
    Object::cast_to<AcceptDialog>(p_dialog)->hide();
    p_dialog->queue_free();
    if (EDF6MissionStudioEditorPlugin::active) EDF6MissionStudioEditorPlugin::active->studio_new_mission_on_copy(p_copy_dir, true);
}

void EDF6NativeMapSelectionPlugin::_fork_finished() {
    fork_pid = -1;
    const Variant parsed = FileAccess::exists(fork_result_path) ?
            JSON::parse_string(FileAccess::get_file_as_string(fork_result_path)) : Variant();
    if (parsed.get_type() != Variant::DICTIONARY) {
        const String text = "The build process ended without a result. No files were written." +
                (fork_crash.is_empty() ? String() : "\n\nIt ended with:\n" + fork_crash) + "\n\nFull log: " + EDF6ToolLog::path();
        EDF6ToolLog::note("Build Map Copy ended without a result", fork_result_path);
        _refuse("Native copy: build process ended without a result (see the log)");
        _fork_report("Build Map Copy: failed", text);
        _nb25_report_problems("Building the copy", text, Array());
        return;
    }
    const Dictionary result = parsed;
    if (String(result.get("status", "")) != "PASS") {
        const bool error = String(result.get("status", "")) == "ERROR"; // not a refusal: a fault of the tools
        String text = String(error ? "The build stopped on an error of the tools. " : "") + "No files were written.\n\n" + String(result.get("error", ""));
        if (!String(result.get("where", "")).is_empty()) text += "\n\nWhere: " + String(result.get("where", ""));
        text += "\n\nFull log: " + EDF6ToolLog::path();
        EDF6ToolLog::note(error ? "Build Map Copy failed" : "Build Map Copy refused", text);
        _refuse(String(error ? "Native copy failed: " : "Native copy refused: ") + String(result.get("error", "")).substr(0, 110));
        _fork_report(error ? "Build Map Copy: failed" : "Build Map Copy: refused", text);
        ERR_PRINT("EDF6 NB-2 native copy refused: " + String(result.get("error", "")));
        const Variant targets = result.get("targets", Array());
        _nb25_report_problems(String(result.get("stage_label", "Building the copy")), String(result.get("error", "")),
                targets.get_type() == Variant::ARRAY ? Array(targets) : Array());
        return;
    }
    EDF6MapToolsWorkspace::Workspace ws;
    int got = -1;
    {
        EDF6Progress::phase("Checking the new map", 0.0f, 1.0f);
        EDF6Progress::run("Checking the new map", [&]() {
            ws = EDF6MapToolsWorkspace::load_and_verify(fork_output_dir);
            // The count needs the object tables only, not the decoded models and textures.
            const EDF6StaticMapCore::MarcResult marc = EDF6StaticMapCore::parse_marc(FileAccess::get_file_as_bytes(fork_output_dir.path_join(fork_family + ".MAC")));
            const int mapb_block = marc.valid ? marc.find_block_ci("map.mapb") : -1;
            const int mapo_block = marc.valid ? marc.find_block_ci("map.mapo") : -1;
            if (mapb_block < 0 || mapo_block < 0) return;
            const EDF6StaticMapCore::MapbResult mapb = EDF6StaticMapCore::parse_mapb(marc.blocks[mapb_block].data);
            if (!mapb.valid || !EDF6StaticMapCore::parse_mapo(marc.blocks[mapo_block].data, mapb.placements.size(), &mapb).valid) return;
            if (!EDF6RabCore::parse(FileAccess::get_file_as_bytes(fork_output_dir.path_join(fork_family + ".RAB"))).valid) return;
            got = mapb.placements.size();
        });
    }
    if (!ws.valid) {
        _refuse("Native copy built but Map Workspace verification failed: " + ws.error.substr(0, 90));
        ERR_PRINT("EDF6 NB-2 workspace verification: " + ws.error);
        _nb25_report_problems("Checking the new map", "The copy was written to " + fork_output_dir + " but its Map Workspace does not verify: " + ws.error, Array(), true);
        return;
    }
    const int expected = int(result.get("placements", -1));
    if (got != expected) {
        _refuse(vformat("Native copy reload mismatch: %d placements, expected %d", got, expected));
        _nb25_report_problems("Checking the new map", vformat("The copy in %s reloads with %d placements, expected %d.", fork_output_dir, got, expected), Array(), true);
        return;
    }
    // A good copy clears the rows of the previous refusal; NB-8.2: a copy whose NAV may not ship says so at once.
    const bool nav_shippable = result.get("navigation_shippable", true) == Variant(true);
    const String nav_blocked = result.get("navigation_ship_blocked", String());
    if (EDF6MissionStudioEditorPlugin::active) {
        Array rows;
        if (!nav_shippable) {
            Dictionary row;
            row["severity"] = "warning";
            row["phase"] = "map-navigation";
            row["message"] = fork_family + ": " + nav_blocked;
            row["remediation"] = "The copy can be opened and edited. Publish and Stage Test refuse it until its NAV is built from scratch, or until the NAV-changing edits are dropped.";
            row["details"] = "navigation_state: " + String(result.get("navigation_state", "")) + "\n" + fork_output_dir;
            rows.push_back(row);
        }
        EDF6MissionStudioEditorPlugin::active->report_native_build_problems(rows);
    }
    _set_status(vformat("Native copy %s ready: %d moved, %d hidden, %d copied, %d placements reloaded, workspace verified (res://native_forks/%s)",
            fork_family, int(result.get("k8_changes", 0)) - fork_hidden, fork_hidden, int(result.get("duplicates", 0)), got, fork_family));
    const String nav_note = result.get("navigation_note", String());
    if (!nav_note.is_empty()) {
        _set_status(selection_label->get_text() + "  " + nav_note);
        WARN_PRINT("EDF6 native copy: " + nav_note);
    }
    const Dictionary terrain = result.get("field_terrain", Dictionary());
    String summary = vformat("%s is ready: res://native_forks/%s\n\nMoved or turned: %d, deleted: %d, copied: %d, objects in the map: %d.", fork_family, fork_family,
            int(result.get("k8_changes", 0)) - fork_hidden, fork_hidden, int(result.get("duplicates", 0)), got);
    if (!terrain.is_empty()) {
        summary += vformat("\nTerrain points: %d sculpted, %d painted.", int(terrain.get("height_points", 0)), int(terrain.get("paint_points", 0)));
    }
    const Variant materials = result.get("materials", Variant());
    if (materials.get_type() == Variant::DICTIONARY) {
        summary += vformat("\nMaterial values: %d, texture files: %d.", int(Dictionary(materials).get("parameters", 0)), int(Dictionary(materials).get("textures", 0)));
    }
    const Variant foreign = result.get("foreign_models", Variant());
    if (foreign.get_type() == Variant::DICTIONARY) {
        const Dictionary added = foreign;
        summary += vformat("\nObjects from other maps: %d (%d models, %d files added).", int(added.get("added", 0)), int(added.get("models", 0)), int(added.get("files_added", 0)));
    }
    if (!nav_note.is_empty()) summary += "\n\n" + nav_note;
    if (!nav_shippable) summary += "\n\n" + nav_blocked;
    _fork_report("Build Map Copy", summary, fork_output_dir);
    print_line("EDF6 NB-2 native copy PASS: " + fork_output_dir);
}

EDF6NativeMapSelectionPlugin::~EDF6NativeMapSelectionPlugin() {
    if (singleton == this) singleton = nullptr;
    if (toolbar) {
        remove_control_from_container(CONTAINER_SPATIAL_EDITOR_MENU, toolbar);
        memdelete(toolbar);
    }
}

void EDF6NativeMapSelectionPlugin::clear() {
    if (selection_label) _set_status("Click an object to select it");
}

void EDF6NativeMapSelectionPlugin::edited_scene_changed() {
    clear();
}

void EDF6NativeMapSelectionPlugin::_find_native_contexts(Node *p_node,
        EDF6NativeMapContext3D *&r_found, int &r_count) {
    if (!p_node || r_count > 1) return;
    if (EDF6NativeMapContext3D *ctx = Object::cast_to<EDF6NativeMapContext3D>(p_node)) {
        if (ctx->has_meta(SNAME("edf6_lighting_only"))) return; // lighting helper, not a preview
        r_found = ctx;
        r_count++;
        return; // transient visual children are never context authorities
    }
    for (int i = 0; i < p_node->get_child_count(); i++) {
        _find_native_contexts(p_node->get_child(i), r_found, r_count);
    }
}

// Opens an editable native scene with the progress window kept alive.
static void _open_editable_scene(EditorInterface *p_editor, const String &p_path, float p_from) {
    EDF6Progress::phase("Loading the editable scene", p_from, 0.85f);
    const bool already_open = p_editor->get_open_scenes().has(p_path);
    if (!already_open) EDF6Progress::preload_scene(p_path, "Loading the editable scene");
    EDF6Progress::phase("Opening the scene in the editor", 0.85f, 1.0f);
    // A new tab starts at the world origin, which is under the ground of most maps: keep the
    // view the user had in the preview.
    const Dictionary view = Node3DEditor::get_singleton() ? Node3DEditor::get_singleton()->get_state() : Dictionary();
    {
        EDF6Progress::Pause pause; // scene swap: no frames from notifications
        p_editor->open_scene_from_path(p_path);
    }
    if (!already_open) EDF6Progress::release_preloaded(p_path);
    // Before any frame is drawn: the plugin would grow them in a deferred call, without progress.
    EDF6FieldSculptPlugin::grow_plants_now(p_editor->get_edited_scene_root());
    if (!already_open && !view.is_empty()) Node3DEditor::get_singleton()->set_state(view);
}

// Default home of the editable scene for a native map family; reopening it keeps the
// earlier edits. Original game files are never written.
static String _native_edit_scene_path(const String &p_family) {
    const String family = p_family.is_empty() ? String("native_map") : p_family;
    const String path = "res://native_maps/" + family + "/" + family + "_edit";
    // Binary: the text form of the same scene takes about 30 times longer to load. Scenes
    // made before this change keep their text file.
    return ResourceLoader::exists(path + ".tscn") ? path + ".tscn" : path + ".scn";
}

void EDF6NativeMapSelectionPlugin::begin_edit_map() {
    EditorInterface *editor = get_editor_interface();
    Node *scene = editor ? editor->get_edited_scene_root() : nullptr;
    EDF6NativeMapContext3D *context = nullptr;
    int contexts = 0;
    _find_native_contexts(scene, context, contexts);
    if (contexts != 1 || !context || !context->is_transient_preview_built()) {
        _refuse("Edit Map: open a native map first (EDF6 > Open Native Map)");
        return;
    }
    const String path = _native_edit_scene_path(context->get_map_family());
    const String bindings_file = path.get_basename() + ".native_bindings_v3.json";
    bool cached_matches = false;
    if (ResourceLoader::exists(path) && FileAccess::exists(bindings_file)) {
        cached_matches = _bindings_match_files(bindings_file, context);
    }
    if (cached_matches) {
        if (pick_button) pick_button->set_pressed(false);
        _set_status("Reopening the editable scene with your earlier edits");
        EDF6Progress::Scope progress("Edit Map: " + context->get_map_family());
        _open_editable_scene(editor, path, 0.0f);
        return;
    }
    if (FileAccess::exists(path)) {
        DirAccess::remove_absolute(ProjectSettings::get_singleton()->globalize_path(path));
    }
    if (FileAccess::exists(bindings_file)) {
        DirAccess::remove_absolute(ProjectSettings::get_singleton()->globalize_path(bindings_file));
    }
    if (!context->get_placement_edits().is_empty()) {
        _refuse("Edit Map: clear old K8 placement overrides first");
        return;
    }
    String v3, v3_error;
    _set_status("Edit Map: preparing native source bindings...");
    EDF6Progress::Scope progress("Edit Map: " + context->get_map_family());
    EDF6Progress::phase("Reading every object of the map files", 0.0f, 0.2f);
    const ObjectID context_id = context->get_instance_id();
    if (!_auto_build_v3(context, v3, v3_error)) {
        _refuse("Edit Map: " + v3_error);
        return;
    }
    // Frames were drawn while the sidecar was built.
    context = ObjectDB::get_instance<EDF6NativeMapContext3D>(context_id);
    if (!context) {
        _refuse("Edit Map cancelled: the native preview was closed");
        return;
    }
    DirAccess::make_dir_recursive_absolute(ProjectSettings::get_singleton()->globalize_path(path.get_base_dir()));
    pending_mac_sha256 = context->get_mac_sha256();
    pending_bindings_path = v3;
    _scene_target_selected(path);
}

void EDF6NativeMapSelectionPlugin::_begin_import_editable() {
    EditorInterface *editor = get_editor_interface();
    Node *scene = editor ? editor->get_edited_scene_root() : nullptr;
    EDF6NativeMapContext3D *context = nullptr;
    int contexts = 0;
    _find_native_contexts(scene, context, contexts);
    if (contexts != 1 || !context || !context->is_transient_preview_built()) {
        _refuse("Import: open exactly one live native preview first");
        return;
    }
    if (!context->get_placement_edits().is_empty()) {
        _refuse("Import: clear old K8 placement overrides first");
        return;
    }
    pending_mac_sha256 = context->get_mac_sha256();
    pending_bindings_path = String();
    // NB-2: build the V3 source bindings automatically from the cached MAC/MAD/RAB;
    // the manual bindings file picker remains the fallback.
    String v3, v3_error;
    _set_status("Import: preparing native source bindings...");
    bool v3_ready = false;
    {
        EDF6Progress::Scope progress("Import: " + context->get_map_family());
        v3_ready = _auto_build_v3(context, v3, v3_error);
    }
    if (v3_ready) {
        pending_bindings_path = v3;
        scene_dialog->popup_centered_ratio(0.75);
        return;
    }
    _set_status("Import: choose V3 bindings (" + v3_error.substr(0, 60) + ")");
    bindings_dialog->popup_centered_ratio(0.75);
}

void EDF6NativeMapSelectionPlugin::_bindings_selected(const String &p_path) {
    pending_bindings_path = p_path;
    scene_dialog->popup_centered_ratio(0.75);
}

void EDF6NativeMapSelectionPlugin::_scene_target_selected(const String &p_path) {
    EditorInterface *editor = get_editor_interface();
    Node *scene = editor ? editor->get_edited_scene_root() : nullptr;
    EDF6NativeMapContext3D *context = nullptr;
    int contexts = 0;
    _find_native_contexts(scene, context, contexts);
    if (contexts != 1 || !context || context->get_mac_sha256() != pending_mac_sha256 ||
            pending_bindings_path.is_empty()) {
        _refuse("Import cancelled: native preview identity changed");
        return;
    }
    String error;
    EDF6Progress::Scope progress("Edit Map: " + context->get_map_family());
    EDF6Progress::phase("Checking the map files and copying the objects", 0.2f, 0.25f);
    if (!EDF6NativeSourceOwnedSceneSave::save(context, pending_bindings_path, p_path, error)) {
        _refuse("Import: " + error.substr(0, 100));
        ERR_PRINT("EDF6 NAT-09.3 scene import: " + error);
        return;
    }
    pending_bindings_path = String();
    pending_mac_sha256 = String();
    // The new scene selects real owned Node3D placements with Godot's tools.
    // Do not leave the legacy transient-preview click interceptor enabled.
    if (pick_button) pick_button->set_pressed(false);
    _set_status("Native scene saved; opening in Godot");
    // A tab opened before the files changed still holds the old map; opening the same path
    // would only switch to it.
    if (editor->get_open_scenes().has(p_path)) {
        EDF6Progress::Pause pause;
        editor->reload_scene_from_path(p_path);
    }
    _open_editable_scene(editor, p_path, 0.55f);
}

void EDF6NativeMapSelectionPlugin::_begin_export_patch() {
    EditorInterface *editor = get_editor_interface();
    EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
    if (!root || root->get_native_source_bindings_path().is_empty()) {
        _set_status("K8 patch: open a NAT-09.3 imported map scene");
        return;
    }
    pending_export_action = EXPORT_K8;
    patch_dialog->set_title("Export a new K8 native MAPB transform patch (JSON only)");
    patch_dialog->clear_filters();
    patch_dialog->add_filter("*.json", "K8 Transform Patch");
    patch_dialog->popup_centered_ratio(0.75);
}

void EDF6NativeMapSelectionPlugin::_begin_export_structural_action() {
    EditorInterface *editor = get_editor_interface();
    EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
    if (!root || root->get_native_source_bindings_path().is_empty()) {
        _set_status("NAT-13 action: open a NAT-09.3 imported map scene");
        return;
    }
    pending_export_action = EXPORT_STRUCTURAL;
    // Reuse the existing JSON-only FileDialog. Keep the established three
    // dialogs and their callback order unchanged for import/K8 workflows.
    patch_dialog->set_title("Export one native SceneTree Duplicate/Delete action (JSON only)");
    patch_dialog->clear_filters();
    patch_dialog->add_filter("*.json", "NAT-13 Source-Bound Structural Action");
    patch_dialog->popup_centered_ratio(0.75);
}

void EDF6NativeMapSelectionPlugin::_begin_export_material(int p_parameter_id) {
    EditorInterface *editor = get_editor_interface();
    EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
    if (!root || root->get_native_source_bindings_path().is_empty() ||
            !editor->get_selection() || editor->get_selection()->get_full_selected_node_list().size() != 1 ||
            !Object::cast_to<EDF6MapObject3D>(editor->get_selection()->get_full_selected_node_list().front()->get())) {
        _set_status("NAT-12 material: select one imported native MODEL in SceneTree");
        return;
    }
    if (p_parameter_id != 0 && p_parameter_id != 1) return;
    pending_export_action = p_parameter_id == 0 ? EXPORT_MATERIAL_ROUGHNESS : EXPORT_MATERIAL_METALLIC;
    patch_dialog->set_title(p_parameter_id == 0 ?
            "Export native NoAO roughness action (JSON only)" :
            "Export native NoAO metallic action (JSON only)");
    patch_dialog->clear_filters();
    patch_dialog->add_filter("*.json", "NAT-12 Source-Bound Material Scalar Action");
    patch_dialog->popup_centered_ratio(0.75);
}

void EDF6NativeMapSelectionPlugin::_begin_export_dds_pair(int p_slot_id) {
    if (p_slot_id < 0 || p_slot_id > 2) return;
    EditorInterface *editor = get_editor_interface();
    EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
    if (!root || root->get_native_source_bindings_path().is_empty() ||
            !editor->get_selection() || editor->get_selection()->get_full_selected_node_list().size() != 1 ||
            !Object::cast_to<EDF6MapObject3D>(editor->get_selection()->get_full_selected_node_list().front()->get())) {
        _set_status("NAT-12 DDS: select one imported native MODEL in SceneTree");
        return;
    }
    if (!dds_input_dialog) {
        dds_input_dialog = memnew(FileDialog);
        dds_input_dialog->set_file_mode(FileDialog::FILE_MODE_OPEN_FILE);
        dds_input_dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
        dds_input_dialog->add_filter("*.dds", "Classic DXT1 DDS");
        add_child(dds_input_dialog);
        dds_input_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_dds_input_selected));
        dds_input_dialog->connect(SNAME("canceled"), callable_mp(this, &EDF6NativeMapSelectionPlugin::_dds_input_cancelled));
    }
    pending_dds_slot = p_slot_id;
    pending_dds_hd_path = String();
    pending_dds_lod_path = String();
    dds_input_stage = 1;
    dds_input_dialog->set_title("Select explicit replacement HD DDS (2048x2048, DXT1)");
    dds_input_dialog->popup_centered_ratio(0.75);
}

void EDF6NativeMapSelectionPlugin::_dds_input_selected(const String &p_path) {
    if (!dds_input_dialog || p_path.is_empty()) {
        _dds_input_cancelled();
        return;
    }
    if (dds_input_stage == 1) {
        pending_dds_hd_path = p_path;
        dds_input_stage = 2;
        dds_input_dialog->set_title("Select separately authored replacement LOD DDS (128x128, DXT1)");
        dds_input_dialog->call_deferred(SNAME("popup_centered_ratio"), 0.75);
        return;
    }
    if (dds_input_stage != 2 || pending_dds_hd_path.is_empty() ||
            pending_dds_hd_path == p_path || pending_dds_slot < 0 || pending_dds_slot > 2) {
        _dds_input_cancelled();
        _set_status("NAT-12 DDS: HD and LOD must be two distinct files");
        return;
    }
    pending_dds_lod_path = p_path;
    dds_input_stage = 0;
    pending_export_action = pending_dds_slot == 0 ? EXPORT_DDS_ALBEDO :
            (pending_dds_slot == 1 ? EXPORT_DDS_NORMAL : EXPORT_DDS_MASK);
    patch_dialog->set_title("Export source-bound native DDS HD+LOD action (JSON only)");
    patch_dialog->clear_filters();
    patch_dialog->add_filter("*.json", "NAT-12 Source-Bound DDS Pair Action");
    patch_dialog->popup_centered_ratio(0.75);
}

void EDF6NativeMapSelectionPlugin::_dds_input_cancelled() {
    dds_input_stage = 0;
    pending_dds_slot = -1;
    pending_dds_hd_path = String();
    pending_dds_lod_path = String();
    _set_status("NAT-12 DDS pair input cancelled");
}

void EDF6NativeMapSelectionPlugin::_patch_target_selected(const String &p_path) {
    const ExportAction action = pending_export_action;
    pending_export_action = EXPORT_K8;
    const bool structural = action == EXPORT_STRUCTURAL;
    const bool material = action == EXPORT_MATERIAL_ROUGHNESS || action == EXPORT_MATERIAL_METALLIC;
    const bool dds = action == EXPORT_DDS_ALBEDO || action == EXPORT_DDS_NORMAL || action == EXPORT_DDS_MASK;
    const String dds_hd = pending_dds_hd_path;
    const String dds_lod = pending_dds_lod_path;
    pending_dds_hd_path = String();
    pending_dds_lod_path = String();
    pending_dds_slot = -1;
    EditorInterface *editor = get_editor_interface();
    EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
    if (!root || root->get_native_source_bindings_path().is_empty()) {
        _set_status(dds ? "NAT-12 DDS cancelled: source scene changed" :
                (material ? "NAT-12 material cancelled: source scene changed" :
                (structural ? "NAT-13 action cancelled: imported scene identity changed" :
                "K8 patch cancelled: imported scene identity changed")));
        return;
    }
    bool success = false;
    if (material) {
        const List<Node *> selected = editor->get_selection()->get_full_selected_node_list();
        EDF6MapObject3D *object = selected.size() == 1 ?
                Object::cast_to<EDF6MapObject3D>(selected.front()->get()) : nullptr;
        success = root->export_native_material_scalar_action(object,
                action == EXPORT_MATERIAL_ROUGHNESS ? "roughness" : "metallic", p_path);
    } else if (dds) {
        const List<Node *> selected = editor->get_selection()->get_full_selected_node_list();
        EDF6MapObject3D *object = selected.size() == 1 ?
                Object::cast_to<EDF6MapObject3D>(selected.front()->get()) : nullptr;
        const String slot = action == EXPORT_DDS_ALBEDO ? "albedo" :
                (action == EXPORT_DDS_NORMAL ? "normal" : "mask");
        success = root->export_native_dds_pair_action(object, slot, dds_hd, dds_lod, p_path);
    } else {
        success = structural ? root->export_native_structural_action(p_path) :
                root->export_native_transform_patch(p_path);
    }
    if (!success) {
        const String error = root->get_last_native_transform_projection_error();
        _set_status((dds ? String("NAT-12 DDS: ") :
                (material ? String("NAT-12 material: ") :
                (structural ? String("NAT-13 action: ") : String("K8 patch: ")))) + error.substr(0, 100));
        ERR_PRINT((dds ? String("EDF6 NAT-12 DDS pair action: ") :
                (material ? String("EDF6 NAT-12 material action: ") :
                (structural ? String("EDF6 NAT-13 structural action: ") :
                String("EDF6 NAT-09.4 transform patch projection: ")))) + error);
        return;
    }
    _set_status(dds ?
            "NAT-12 DDS source JSON saved; run the shared R82 HD/LOD exporter separately" : (material ?
            "NAT-12 material JSON saved; existing R82 exporter writes binaries separately" : (structural ?
            "NAT-13 action JSON saved; run the source-bound exporter for new binaries" :
            "K8 JSON patch saved; original MAC/RAB unchanged")));
}

void EDF6NativeMapSelectionPlugin::_pick_context_tree(Node *p_node,
        const Vector3 &p_origin, const Vector3 &p_direction, real_t p_max_distance,
        EDF6NativeMapContext3D *&r_context, int &r_index, real_t &r_distance) {
    if (!p_node) return;
    EDF6NativeMapContext3D *ctx = Object::cast_to<EDF6NativeMapContext3D>(p_node);
    if (ctx) {
        const Dictionary hit = ctx->pick_preview_placement_ray(p_origin, p_direction, p_max_distance);
        if (hit.has("index") && hit.has("distance")) {
            const real_t distance = hit["distance"];
            if (distance < r_distance) {
                r_context = ctx;
                r_index = hit["index"];
                r_distance = distance;
            }
        }
        return;
    }
    for (int i = 0; i < p_node->get_child_count(); i++) {
        _pick_context_tree(p_node->get_child(i), p_origin, p_direction,
                p_max_distance, r_context, r_index, r_distance);
    }
}

EditorPlugin::AfterGUIInput EDF6NativeMapSelectionPlugin::forward_3d_gui_input(
        Camera3D *p_camera, const Ref<InputEvent> &p_event) {
    const Ref<InputEventKey> key = p_event;
    if (key.is_valid() && key->is_pressed() && !key->is_echo() && p_camera && ED_IS_SHORTCUT("spatial_editor/focus_selection", p_event)) {
        // After Godot has moved the view.
        callable_mp_static(&EDF6MissionStudioEditorPlugin::clear_view_of_ground).call_deferred(p_camera->get_instance_id());
    }
    if (EDF6NativeModelLibrary::get_singleton() && EDF6NativeModelLibrary::get_singleton()->is_placing()) {
        editable_press_tracking = false;
        return EditorPlugin::AFTER_GUI_INPUT_PASS;
    }
    if (EDF6FieldSculptPlugin::is_sculpting()) return AFTER_GUI_INPUT_PASS; // the brush owns the mouse
    bool preview_scene = false;
    {
        // Editable imported native scene: select the clicked placement on a plain click
        // (press and release without dragging, so gizmo drags are untouched). Applied
        // after Godot's own click handling, which finds only locked parts.
        EditorInterface *ed = get_editor_interface();
        EDF6MapProject3D *edit_root = ed ? Object::cast_to<EDF6MapProject3D>(ed->get_edited_scene_root()) : nullptr;
        const Ref<InputEventMouseButton> mb = p_event;
        if (edit_root && !edit_root->get_native_source_bindings_path().is_empty() && mb.is_valid() && p_camera &&
                mb->get_button_index() == MouseButton::LEFT && !mb->is_alt_pressed() && !mb->is_shift_pressed() &&
                !mb->is_command_or_control_pressed()) {
            if (mb->is_pressed()) {
                editable_press_position = mb->get_position();
                editable_press_tracking = true;
            } else if (editable_press_tracking) {
                editable_press_tracking = false;
                if (mb->get_position().distance_to(editable_press_position) < 5.0) {
                    const Vector3 origin = p_camera->project_ray_origin(mb->get_position());
                    const Vector3 direction = p_camera->project_ray_normal(mb->get_position());
                    if (Node *object = _pick_editable_object(edit_root, origin, direction)) {
                        callable_mp(this, &EDF6NativeMapSelectionPlugin::_select_editable_deferred).call_deferred(object->get_instance_id());
                    }
                }
            }
            return AFTER_GUI_INPUT_PASS;
        }
    }
    if (!pick_button || !pick_button->is_pressed()) {
        // A read-only preview has no editable placements: Godot would select the whole
        // map. Identify the clicked object instead and point to Edit Map.
        EditorInterface *ed = get_editor_interface();
        Node *scene_root = ed ? ed->get_edited_scene_root() : nullptr;
        if (!scene_root || Object::cast_to<EDF6MapProject3D>(scene_root)) return AFTER_GUI_INPUT_PASS;
        EDF6NativeMapContext3D *ctx = nullptr;
        int ctx_count = 0;
        _find_native_contexts(scene_root, ctx, ctx_count);
        if (ctx_count != 1 || !ctx || !ctx->is_transient_preview_built()) return AFTER_GUI_INPUT_PASS;
        preview_scene = true;
    }
    if (!p_camera) {
        return AFTER_GUI_INPUT_PASS;
    }
    const Ref<InputEventMouseButton> click = p_event;
    if (click.is_null() || !click->is_pressed() || click->get_button_index() != MouseButton::LEFT ||
            click->is_alt_pressed() || click->is_shift_pressed() ||
            click->is_command_or_control_pressed()) {
        return AFTER_GUI_INPUT_PASS;
    }
    EditorInterface *editor = get_editor_interface();
    Node *root = editor ? editor->get_edited_scene_root() : nullptr;
    if (!root) return AFTER_GUI_INPUT_PASS;

    const Vector3 origin = p_camera->project_ray_origin(click->get_position());
    const Vector3 direction = p_camera->project_ray_normal(click->get_position());
    const real_t max_distance = p_camera->get_far();
    EDF6NativeMapContext3D *selected_context = nullptr;
    int selected_index = -1;
    real_t selected_distance = max_distance;
    _pick_context_tree(root, origin, direction, max_distance,
            selected_context, selected_index, selected_distance);
    if (!selected_context || selected_index < 0) {
        _set_status("Native placement: no mesh hit");
        return AFTER_GUI_INPUT_PASS;
    }

    // Select the serialized scene-owned context, never the transient proxy.
    // The index is displayed separately because selecting the proxy in Godot's
    // scene tree would tempt the user to edit geometry that is not persisted.
    EditorSelection *selection = editor->get_selection();
    if (selection) {
        selection->clear();
        selection->add_node(selected_context);
    }
    const Dictionary original = selected_context->get_source_placement(selected_index);
    const String asset = original.get("asset_name", String("unknown"));
    _set_status(vformat("Native #%d: %s", selected_index, asset.substr(0, 60)) +
            (preview_scene ? String("  (read-only preview: press Edit Map, top right, to move it)") : String()));
    // The K8 transform-only panel may be present in a separate editor plugin.
    // Notify it of the exact live context/index, never of the preview proxy.
    selected_context->emit_signal(SNAME("preview_placement_picked"), selected_context, selected_index);
    return AFTER_GUI_INPUT_STOP;
}

#endif // TOOLS_ENABLED
