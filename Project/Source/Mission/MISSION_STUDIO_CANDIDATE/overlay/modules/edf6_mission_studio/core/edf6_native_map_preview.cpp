#include "edf6_native_map_preview.h"
#include "edf6_map_rotation_math.h"
#include "edf6_progress_hook.h"
#include "edf6_trb_preview_core.h"
#include "../field/edf6_field_vegetation.h"

#include "core/crypto/crypto_core.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/object/class_db.h"
#include "scene/resources/shader.h"
#include "scene/resources/material.h"
#include "scene/3d/mesh_instance_3d.h"

#include <thread>

static String _clean_node_label(String p_name) {
    if (p_name.is_empty()) {
        return "Unnamed";
    }
    static const char *bad[] = { "/", "\\", ":", "@", "\"", "%", "." };
    for (const char *b : bad) {
        p_name = p_name.replace(String::utf8(b), "_");
    }
    return p_name;
}

static Node3D *_get_or_create_group(Node *p_parent, Node *p_scene_root, const String &p_name, bool p_create_descriptor) {
    for (int i = 0; i < p_parent->get_child_count(); i++) {
        Node *c = p_parent->get_child(i);
        // A user-authored sibling may have the same display name (or even a
        // different node type). Never adopt or mark it as transient preview.
        if (c && c->get_name() == p_name && c->has_meta(SNAME("edf6_mission_transient_group")) &&
                (bool)c->get_meta(SNAME("edf6_mission_transient_group"))) {
            Node3D *group = Object::cast_to<Node3D>(c);
            if (group) {
                return group;
            }
        }
    }
    Node3D *grp = memnew(Node3D);
    grp->set_name(p_name);
    p_parent->add_child(grp);
    if (p_create_descriptor && p_scene_root) {
        grp->set_owner(p_scene_root);
    }
    return grp;
}

static Node3D *_find_proxy_by_index(Node *p_group, int p_index) {
    if (!p_group) return nullptr;
    for (int i = 0; i < p_group->get_child_count(); i++) {
        Node *c = p_group->get_child(i);
        if (c && c->has_meta(SNAME("edf6_mission_transient_preview")) &&
                (bool)c->get_meta(SNAME("edf6_mission_transient_preview")) &&
                c->has_meta(SNAME("edf6_placement_index")) &&
                (int)c->get_meta(SNAME("edf6_placement_index")) == p_index) {
            return Object::cast_to<Node3D>(c);
        }
    }
    return nullptr;
}

EDF6NativeMapPreview::~EDF6NativeMapPreview() {
    for (KeyValue<String, Node3D *> &kv : vegetation) memdelete(kv.value);
    vegetation.clear();
    for (int i = 0; i < placements.size(); i++) {
        Node3D *fr = placements[i].field_root;
        if (fr) {
            memdelete(fr);
            placements.write[i].field_root = nullptr;
        }
    }
}

Ref<EDF6NativeMapPreview> EDF6NativeMapPreview::load_map_from_files(const String &p_mac_path, const String &p_rab_path, const PackedStringArray &p_fmb_paths) {
    Ref<EDF6NativeMapPreview> preview;
    preview.instantiate();

    if (!FileAccess::exists(p_mac_path)) {
        preview->error = "MAC container file not found: " + p_mac_path;
        preview->load_status = "FILE_NOT_FOUND";
        return preview;
    }
    if (!FileAccess::exists(p_rab_path)) {
        preview->error = "RAB resource file not found: " + p_rab_path;
        preview->load_status = "FILE_NOT_FOUND";
        return preview;
    }

    Ref<FileAccess> f_mac = FileAccess::open(p_mac_path, FileAccess::READ);
    if (f_mac.is_null()) {
        preview->error = "Failed to open MAC file: " + p_mac_path;
        preview->load_status = "IO_ERROR";
        return preview;
    }
    const int64_t mac_len = f_mac->get_length();
    // Vector<uint8_t> uses a bounded int-sized allocation. Never narrow an
    // unchecked 64-bit file length, even when the input is a corrupt MAC.
    constexpr int64_t MAX_NATIVE_CONTAINER_BYTES = 0x7fffffffLL;
    if (mac_len < 0 || mac_len > MAX_NATIVE_CONTAINER_BYTES) {
        preview->error = "MAC file exceeds the bounded in-memory decoder limit.";
        preview->load_status = "IO_ERROR";
        return preview;
    }
    Vector<uint8_t> mac_data;
    if (mac_data.resize((int)mac_len) != OK) {
        preview->error = "Unable to allocate memory for MAC container.";
        preview->load_status = "IO_ERROR";
        return preview;
    }
    if (mac_len > 0 && f_mac->get_buffer(mac_data.ptrw(), mac_len) != mac_len) {
        preview->error = "Failed reading MAC file bytes: " + p_mac_path;
        preview->load_status = "IO_ERROR";
        return preview;
    }

    Ref<FileAccess> f_rab = FileAccess::open(p_rab_path, FileAccess::READ);
    if (f_rab.is_null()) {
        preview->error = "Failed to open RAB file: " + p_rab_path;
        preview->load_status = "IO_ERROR";
        return preview;
    }
    const int64_t rab_len = f_rab->get_length();
    if (rab_len < 0 || rab_len > MAX_NATIVE_CONTAINER_BYTES) {
        preview->error = "RAB file exceeds the bounded in-memory decoder limit.";
        preview->load_status = "IO_ERROR";
        return preview;
    }
    Vector<uint8_t> rab_data;
    if (rab_data.resize((int)rab_len) != OK) {
        preview->error = "Unable to allocate memory for RAB container.";
        preview->load_status = "IO_ERROR";
        return preview;
    }
    if (rab_len > 0 && f_rab->get_buffer(rab_data.ptrw(), rab_len) != rab_len) {
        preview->error = "Failed reading RAB file bytes: " + p_rab_path;
        preview->load_status = "IO_ERROR";
        return preview;
    }

    return load_map_from_bytes(mac_data, rab_data, Dictionary(), p_mac_path, p_rab_path, p_fmb_paths);
}

Ref<EDF6NativeMapPreview> EDF6NativeMapPreview::load_map_from_bytes(const Vector<uint8_t> &p_mac_data, const Vector<uint8_t> &p_rab_data, const Dictionary &p_fmb_bytes_by_stem, const String &p_mac_source, const String &p_rab_source, const PackedStringArray &p_fmb_paths) {
    Ref<EDF6NativeMapPreview> preview;
    preview.instantiate();

    preview->mac_path = p_mac_source;
    preview->rab_path = p_rab_source;
    preview->fmb_paths = p_fmb_paths;
    if (!p_mac_source.is_empty()) {
        preview->map_family = EDF6StaticMapCore::asset_stem(p_mac_source.get_file());
    } else {
        preview->map_family = "NATIVE_MAP";
    }

    if (p_mac_data.size() > 0) {
        unsigned char hash[32];
        CryptoCore::sha256(p_mac_data.ptr(), p_mac_data.size(), hash);
        preview->mac_sha256 = String::hex_encode_buffer(hash, 32).to_lower();
    }
    // SHA-256 of a 300 MB RAB takes 0.8 s: it is worked out on a second thread while the map is read, and
    // joined on every return (nothing below reads rab_sha256).
    struct RabHash {
        std::thread thread;
        unsigned char hash[32] = {};
        EDF6NativeMapPreview *preview = nullptr;
        ~RabHash() {
            if (thread.joinable()) {
                thread.join();
                preview->rab_sha256 = String::hex_encode_buffer(hash, 32).to_lower();
            }
        }
    } rab_hash;
    if (p_rab_data.size() > 0) {
        rab_hash.preview = preview.ptr();
        rab_hash.thread = std::thread([&p_rab_data, &rab_hash]() {
            CryptoCore::sha256(p_rab_data.ptr(), p_rab_data.size(), rab_hash.hash);
        });
    }

    const EDF6StaticMapCore::MarcResult marc = EDF6StaticMapCore::parse_marc(p_mac_data);
    if (!marc.valid) {
        preview->error = "MAC/MARC: " + marc.error;
        preview->load_status = "DECODE_ERROR";
        return preview;
    }
    const int mapb_index = marc.find_block_ci("map.mapb");
    if (mapb_index < 0) {
        preview->error = mapb_index == -2 ? "MAC contains ambiguous map.mapb blocks." : "MAC contains no map.mapb block.";
        preview->load_status = "DECODE_ERROR";
        return preview;
    }
    const EDF6StaticMapCore::MapbResult mapb = EDF6StaticMapCore::parse_mapb(marc.blocks[mapb_index].data);
    if (!mapb.valid) {
        preview->error = "MAPB: " + mapb.error;
        preview->load_status = "DECODE_ERROR";
        return preview;
    }

    const int mapo_index = marc.find_block_ci("map.mapo");
    EDF6StaticMapCore::MapoInfo mapo;
    if (mapo_index >= 0) {
        mapo = EDF6StaticMapCore::parse_mapo(marc.blocks[mapo_index].data, mapb.placements.size(), &mapb);
        if (!mapo.valid) {
            preview->error = "MAPO: " + mapo.error;
            preview->load_status = "DECODE_ERROR";
            return preview;
        }
    } else {
        preview->error = mapo_index == -2 ? "MAC contains ambiguous map.mapo blocks." : "MAC contains no map.mapo block.";
        preview->load_status = "DECODE_ERROR";
        return preview;
    }

    const EDF6RabCore::FileInfo rab = EDF6RabCore::parse(p_rab_data);
    if (!rab.valid) {
        preview->error = "RAB: " + rab.error;
        preview->load_status = "DECODE_ERROR";
        return preview;
    }

    HashMap<String, int> model_by_stem;
    for (int i = 0; i < rab.entries.size(); i++) {
        const EDF6RabCore::Entry &e = rab.entries[i];
        if (e.type_name.to_upper() == "MODEL" || e.name.get_extension().to_lower() == "mdb") {
            const String key = EDF6StaticMapCore::asset_stem(e.name).to_lower();
            if (!model_by_stem.has(key)) {
                model_by_stem.insert(key, i);
            } else {
                model_by_stem[key] = -2;
            }
        }
    }

    HashMap<String, EDF6StaticMapCore::MdbBuildResult> model_cache;
    // Scoped to this single map open. Identical Field placements must have
    // separate nodes/transforms, but may share immutable meshes and materials.
    HashMap<String, EDF6FieldSceneLoader::BuildResult> field_cache;
    preview->placement_count = mapb.placements.size();

    // Directory for local companion FMB lookup if mac path is known
    const String mac_dir = !p_mac_source.is_empty() ? p_mac_source.get_base_dir() : String();

    for (int i = 0; i < mapb.placements.size(); i++) {
        PlacementInfo info;
        const EDF6StaticMapCore::MapbPlacement &pp = mapb.placements[i];
        info.index = pp.index;
        info.asset_index = pp.asset_index;
        info.asset_name = pp.asset_name;
        info.stem = EDF6StaticMapCore::asset_stem(pp.asset_name);
        info.position = pp.position;
        info.rotation_deg = pp.rotation_deg;
        if (i < mapo.colour_by_placement.size()) {
            info.change_color = mapo.colour_by_placement[i].change_color;
            info.has_change_color = mapo.colour_by_placement[i].has_change_color;
        }
        edf6_progress(vformat("Object %d of %d: %s", i + 1, mapb.placements.size(), info.stem), float(i) / float(mapb.placements.size()));
        const String ext = pp.asset_name.get_extension().to_lower();
        info.is_field = (ext == "fmep");
        info.is_mosb = (ext == "mosb");
        info.is_tree = (ext == "trb");
        info.is_distant_view = pp.is_distant_view;

        if (info.is_field) {
            // Trees, shrubs and small objects grown by the FMB; missing ones never fail the Field.
            auto grow_vegetation = [&](const Vector<uint8_t> &p_fmb) {
                const EDF6FieldVegetation::BuildResult grown = EDF6FieldVegetation::build(p_mac_data, p_rab_data, p_fmb);
                if (!grown.error.is_empty()) WARN_PRINT("EDF6 Field vegetation (" + info.stem + "): " + grown.error);
                preview->vegetation_drawn += grown.drawn;
                preview->vegetation_unresolved += grown.unresolved;
                preview->vegetation_grass_cells += grown.grass_cells;
                preview->vegetation_grass_drawn += grown.grass_drawn;
                if (grown.root) preview->vegetation.insert(info.stem, grown.root);
            };
            auto accept_field = [&](Node3D *p_root, int p_surfaces) {
                info.resolved = true;
                info.field_root = p_root;
                info.surfaces = p_surfaces;
                preview->field_resolved_count++;
                preview->geometry_resolved_count++;
                preview->total_surfaces += p_surfaces;
            };

            // Exact-case stem is the cache key. Different source identities
            // must still resolve independently and retain their own errors.
            if (field_cache.has(info.stem)) {
                const EDF6FieldSceneLoader::BuildResult &cached = field_cache[info.stem];
                Node *duplicate = cached.root->duplicate(0);
                Node3D *field_instance = Object::cast_to<Node3D>(duplicate);
                if (field_instance) {
                    accept_field(field_instance, cached.surface_count);
                } else {
                    if (duplicate) {
                        memdelete(duplicate);
                    }
                    info.error = "Field placement node duplication failed: " + pp.asset_name;
                    preview->field_missing_count++;
                }
            } else {
                // First occurrence: resolve this Field's FMB without silently
                // selecting one of multiple user-supplied matching sources.
                String found_fmb_path;
                bool ambiguous_explicit_fmb = false;
                const String target_stem = info.stem.to_lower();

                // Priority 1: Explicit FMB paths override all other sources.
                // Repeated copies of the same path are harmless; conflicting
                // paths with the same stem require an explicit user decision.
                for (int fi = 0; fi < p_fmb_paths.size(); fi++) {
                    const String p = p_fmb_paths[fi];
                    if (p.get_file().get_basename().to_lower() == target_stem) {
                        if (!found_fmb_path.is_empty() && found_fmb_path != p) {
                            ambiguous_explicit_fmb = true;
                            break;
                        }
                        found_fmb_path = p;
                    }
                }
                // Priority 2: Caller-provided FMB bytes belong to the supplied
                // MAC/RAB payload. A coincidentally named loose file alongside
                // the MAC source must never shadow those in-memory bytes.
                const bool has_exact_bytes = p_fmb_bytes_by_stem.has(info.stem);

                // Priority 3: Only the file-backed fallback searches the local
                // MAC directory. Keep exact-case stem lookup in the byte map.
                if (!ambiguous_explicit_fmb && found_fmb_path.is_empty() && !has_exact_bytes && !mac_dir.is_empty()) {
                    const String loose_stem = mac_dir.path_join(info.stem + ".fmb");
                    const String loose_stem_upper = mac_dir.path_join(info.stem + ".FMB");
                    if (FileAccess::exists(loose_stem)) {
                        found_fmb_path = loose_stem;
                    } else if (FileAccess::exists(loose_stem_upper)) {
                        found_fmb_path = loose_stem_upper;
                    }
                }

                if (ambiguous_explicit_fmb) {
                    info.resolved = false;
                    info.error = "Ambiguous explicit Field terrain geometry (.fmb) paths for placement: " + pp.asset_name;
                    preview->field_missing_count++;
                } else if (!found_fmb_path.is_empty()) {
                    EDF6FieldSceneLoader::ResourceNames names;
                    names.source_stem = info.stem;
                    names.field_stem = !preview->map_family.is_empty() ? preview->map_family : info.stem;
                    // The RAB was already read (or supplied in-memory) for MAPB
                    // model resolution. Do not read it again for Field preview.
                    const EDF6FieldSceneLoader::BuildResult field = EDF6FieldSceneLoader::build_from_fmb_file_and_rab_bytes(found_fmb_path, p_rab_data, names);
                    if (field.valid && field.root) {
                        field_cache.insert(info.stem, field);
                        accept_field(field.root, field.surface_count);
                        grow_vegetation(FileAccess::get_file_as_bytes(found_fmb_path));
                    } else {
                        info.resolved = false;
                        info.error = "Field decode failed: " + field.error;
                        WARN_PRINT("EDF6 terrain " + info.stem + " cannot be shown: " + field.error);
                        preview->field_missing_count++;
                    }
                } else if (has_exact_bytes) {
                    const Vector<uint8_t> fmb_bytes = p_fmb_bytes_by_stem[info.stem];
                    EDF6FieldSceneLoader::ResourceNames names;
                    names.source_stem = info.stem;
                    names.field_stem = !preview->map_family.is_empty() ? preview->map_family : info.stem;
                    const EDF6FieldSceneLoader::BuildResult field = EDF6FieldSceneLoader::build_from_bytes(fmb_bytes, p_rab_data, names);
                    if (field.valid && field.root) {
                        field_cache.insert(info.stem, field);
                        accept_field(field.root, field.surface_count);
                        grow_vegetation(fmb_bytes);
                    } else {
                        info.resolved = false;
                        info.error = "Field decode failed from bytes: " + field.error;
                        WARN_PRINT("EDF6 terrain " + info.stem + " cannot be shown: " + field.error);
                        preview->field_missing_count++;
                    }
                } else {
                    info.resolved = false;
                    info.error = "Missing required Field terrain geometry (.fmb) for placement: " + pp.asset_name;
                    preview->field_missing_count++;
                }
            }
        } else if (info.is_mosb) {
            // MOSB is a compound placement. Resolve its MAPO parts individually,
            // while keeping the original MAPB parent transform on the placement node.
            const Vector<EDF6StaticMapCore::MapoPart> &source_parts = mapo.parts_by_placement[i];
            if (!mapo.part_lists_decoded || source_parts.is_empty()) {
                info.error = "MOSB has no decoded MAPO part list: " + pp.asset_name;
                preview->mosb_unresolved_count++;
                preview->unresolved_count++;
            } else {
                int resolved_parts = 0;
                for (int j = 0; j < source_parts.size(); j++) {
                    const EDF6StaticMapCore::MapoPart &src = source_parts[j];
                    PartInfo part;
                    part.source_index = src.source_index;
                    part.model_name = src.model_name;
                    part.destroyed_model_name = src.destroyed_model_name;
                    part.lod1_model_name = src.lod1_model_name;
                    part.lod2_model_name = src.lod2_model_name;
                    part.local_translation = src.local_translation;
                    part.local_rotation = src.local_rotation;
                    part.has_local_rotation = src.has_local_rotation;
                    part.change_color = src.change_color;
                    part.has_change_color = src.has_change_color;
                    const String key = EDF6StaticMapCore::asset_stem(src.model_name).to_lower();
                    if (key.is_empty()) {
                        part.error = "MAPO part has no base MDB model name";
                    } else if (!model_by_stem.has(key)) {
                        part.error = "MAPO part MODEL absent from supplied RAB: " + src.model_name;
                    } else if (model_by_stem[key] < 0) {
                        part.error = "MAPO part MODEL basename ambiguous in RAB: " + src.model_name;
                    } else {
                        if (!model_cache.has(key)) {
                            const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(p_rab_data, rab, model_by_stem[key]);
                            EDF6StaticMapCore::MdbBuildResult model;
                            if (!decoded.valid) model.error = decoded.error;
                            else model = EDF6StaticMapCore::build_mdb(decoded.data, p_rab_data, rab);
                            model_cache.insert(key, model);
                        }
                        const EDF6StaticMapCore::MdbBuildResult &model = model_cache[key];
                        if (!model.valid || model.mesh.is_null() || model.surfaces <= 0) {
                            part.error = model.error.is_empty() ? String("MAPO part has no preview mesh") : model.error;
                        } else {
                            part.resolved = true;
                            part.mesh = model.mesh;
                            part.surfaces = model.surfaces;
                            resolved_parts++;
                            info.surfaces += model.surfaces;
                            info.textured_surfaces += model.textured_surfaces;
                            info.fallback_surfaces += model.fallback_surfaces;
                            preview->total_surfaces += model.surfaces;
                            preview->total_vertices += model.vertices;
                            preview->total_indices += model.indices;
                            preview->limited_preview_count += model.textured_surfaces;
                            preview->material_fallback_count += model.fallback_surfaces;
                        }
                    }
                    if (!part.resolved) {
                        if (!info.error.is_empty()) info.error += "; ";
                        info.error += "part " + itos(j) + ": " + part.error;
                    }
                    info.parts.push_back(part);
                }
                info.resolved = resolved_parts > 0;
                info.parts_complete = resolved_parts == source_parts.size();
                if (info.resolved) preview->geometry_resolved_count++;
                if (info.parts_complete) {
                    preview->mosb_complete_count++;
                } else {
                    preview->unresolved_count++; // Partial MOSB must never count as a complete map.
                    if (info.resolved) preview->mosb_partial_count++;
                    else preview->mosb_unresolved_count++;
                }
            }
        } else if (info.is_tree) {
            // Classic TRB SGO is a rule asset, not a model. Resolve a
            // deterministic representative trunk MDB for a LIMITED viewport
            // preview. Procedural leaves, weighted distributions, billboard
            // and distance LOD are NOT reconstructed here.
            const int trb_index = marc.find_block_ci(pp.asset_name);
            if (trb_index < 0) {
                info.error = trb_index == -2 ? "Ambiguous TRB block in MAC: " + pp.asset_name
                                             : "Missing TRB rule block in MAC: " + pp.asset_name;
            } else {
                const Vector<uint8_t> &bytes = marc.blocks[trb_index].data;
                const EDF6TrbPreview::Result rule = EDF6TrbPreview::parse(bytes.ptr(), bytes.size());
                if (!rule.valid) {
                    info.error = "TRB decode failed: " + String::utf8(rule.error.c_str());
                } else {
                    info.tree_source_model = String::utf8(rule.trunk_model.c_str());
                    info.tree_root_model = String::utf8(rule.root_model.c_str());
                    const String key = EDF6StaticMapCore::asset_stem(info.tree_source_model).to_lower();
                    if (!model_by_stem.has(key)) {
                        info.error = "TRB trunk MDB missing from RAB: " + info.tree_source_model;
                    } else if (model_by_stem[key] < 0) {
                        info.error = "TRB trunk MDB basename ambiguous in RAB: " + info.tree_source_model;
                    } else {
                        if (!model_cache.has(key)) {
                            const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(p_rab_data, rab, model_by_stem[key]);
                            EDF6StaticMapCore::MdbBuildResult model;
                            if (!decoded.valid) model.error = decoded.error;
                            else model = EDF6StaticMapCore::build_mdb(decoded.data, p_rab_data, rab);
                            model_cache.insert(key, model);
                        }
                        const EDF6StaticMapCore::MdbBuildResult &model = model_cache[key];
                        if (!model.valid || model.mesh.is_null() || model.surfaces <= 0) {
                            info.error = model.error.is_empty() ? String("TRB trunk has no preview mesh") : model.error;
                        } else {
                            info.resolved = true;
                            info.tree_limited = true;
                            info.mesh = model.mesh;
                            info.surfaces = model.surfaces;
                            info.textured_surfaces = model.textured_surfaces;
                            info.fallback_surfaces = model.fallback_surfaces;
                            preview->geometry_resolved_count++;
                            preview->tree_trunk_count++;
                            preview->tree_limited_count++;
                            preview->limited_preview_count += model.textured_surfaces;
                            preview->material_fallback_count += model.fallback_surfaces;
                            preview->total_surfaces += model.surfaces;
                            preview->total_vertices += model.vertices;
                            preview->total_indices += model.indices;
                        }
                    }
                }
            }
            if (info.resolved && !info.tree_root_model.is_empty()) {
                const String key = EDF6StaticMapCore::asset_stem(info.tree_root_model).to_lower();
                if (model_by_stem.has(key) && model_by_stem[key] >= 0) {
                    if (!model_cache.has(key)) {
                        const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(p_rab_data, rab, model_by_stem[key]);
                        EDF6StaticMapCore::MdbBuildResult model;
                        if (!decoded.valid) model.error = decoded.error;
                        else model = EDF6StaticMapCore::build_mdb(decoded.data, p_rab_data, rab);
                        model_cache.insert(key, model);
                    }
                    if (model_cache[key].valid && model_cache[key].surfaces > 0) info.tree_root_mesh = model_cache[key].mesh;
                }
            }
            if (!info.resolved) {
                preview->tree_unresolved_count++;
                preview->unresolved_count++;
            }
        } else {
            // Static model
            const String key = info.stem.to_lower();
            if (!model_by_stem.has(key)) {
                info.resolved = false;
                info.error = "MODEL entry not present in map RAB for runtime asset: " + pp.asset_name;
                preview->unresolved_count++;
            } else {
                const int entry_idx = model_by_stem[key];
                if (entry_idx < 0) {
                    info.resolved = false;
                    info.error = "MODEL basename is ambiguous in map RAB: " + info.stem;
                    preview->unresolved_count++;
                } else {
                    if (!model_cache.has(key)) {
                        const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(p_rab_data, rab, entry_idx);
                        EDF6StaticMapCore::MdbBuildResult model;
                        if (!decoded.valid) {
                            model.error = decoded.error;
                        } else {
                            model = EDF6StaticMapCore::build_mdb(decoded.data, p_rab_data, rab);
                        }
                        model_cache.insert(key, model);
                    }
                    const EDF6StaticMapCore::MdbBuildResult &model = model_cache[key];
                    if (!model.valid) {
                        info.resolved = false;
                        info.error = model.error;
                        preview->unresolved_count++;
                    } else {
                        info.resolved = true;
                        info.mesh = model.mesh;
                        info.surfaces = model.surfaces;
                        info.textured_surfaces = model.textured_surfaces;
                        info.fallback_surfaces = model.fallback_surfaces;
                        preview->geometry_resolved_count++;
                        preview->limited_preview_count += model.textured_surfaces;
                        preview->material_fallback_count += model.fallback_surfaces;
                        preview->total_surfaces += model.surfaces;
                        preview->total_vertices += model.vertices;
                        preview->total_indices += model.indices;
                    }
                }
            }
        }
        preview->placements.push_back(info);
    }

    if (preview->field_missing_count > 0) {
        preview->load_status = "INCOMPLETE_MISSING_FIELD";
    } else if (preview->mosb_partial_count > 0) {
        preview->load_status = "INCOMPLETE_PARTIAL_MOSB_PREVIEW";
    } else if (preview->unresolved_count > 0) {
        preview->load_status = "INCOMPLETE_UNRESOLVED_MODELS";
    } else if (preview->tree_limited_count > 0) {
        preview->load_status = "INCOMPLETE_TRB_TRUNK_ONLY_PREVIEW";
    } else if (preview->geometry_resolved_count > 0) {
        preview->load_status = "GEOMETRY_COMPLETE_PREVIEW_SHADERS";
    } else {
        preview->load_status = "EMPTY";
    }

    preview->valid = true;
    return preview;
}

Dictionary EDF6NativeMapPreview::get_summary() const {
    Dictionary d;
    d["valid"] = valid;
    d["error"] = error;
    d["mac_path"] = mac_path;
    d["mac_sha256"] = mac_sha256;
    d["rab_path"] = rab_path;
    d["rab_sha256"] = rab_sha256;
    d["map_family"] = map_family;
    d["fmb_paths"] = fmb_paths;
    d["vegetation_drawn"] = vegetation_drawn;
    d["vegetation_unresolved"] = vegetation_unresolved;
    d["vegetation_grass_cells"] = vegetation_grass_cells;
    d["vegetation_grass_drawn"] = vegetation_grass_drawn;
    d["load_status"] = load_status;
    d["is_complete"] = is_complete();
    d["placement_count"] = placement_count;
    d["geometry_resolved_count"] = geometry_resolved_count;
    d["field_resolved_count"] = field_resolved_count;
    d["field_missing_count"] = field_missing_count;
    d["material_fallback_count"] = material_fallback_count;
    d["limited_preview_count"] = limited_preview_count;
    d["unresolved_count"] = unresolved_count;
    d["mosb_complete_count"] = mosb_complete_count;
    d["mosb_partial_count"] = mosb_partial_count;
    d["mosb_unresolved_count"] = mosb_unresolved_count;
    d["tree_trunk_count"] = tree_trunk_count;
    d["tree_limited_count"] = tree_limited_count;
    d["tree_unresolved_count"] = tree_unresolved_count;
    d["total_surfaces"] = total_surfaces;
    d["total_vertices"] = total_vertices;
    d["total_indices"] = total_indices;
    d["appearance_notice"] = "Preview appearance approximation using packaged shaders (honest vertex normal shading, conservative culling, decoded DDS albedo). EDF6 native deferred G-buffer / full pixel parity is not claimed.";
    return d;
}

String EDF6NativeMapPreview::get_summary_text() const {
    String txt;
    txt += vformat("Native Map: %s (Family: %s)\n", mac_path.get_file(), map_family);
    txt += vformat("Status: %s (Complete: %s)\n", load_status, is_complete() ? "YES" : "NO (Incomplete)");
    txt += vformat("Placements: %d total; Geometry resolved: %d; Field resolved: %d\n", placement_count, geometry_resolved_count, field_resolved_count);
    txt += vformat("Field missing: %d; Unresolved static: %d\n", field_missing_count, unresolved_count);
    txt += vformat("MOSB: %d complete, %d partial, %d unresolved\n", mosb_complete_count, mosb_partial_count, mosb_unresolved_count);
    txt += vformat("TRB: %d trunk meshes, %d incomplete visual previews, %d unresolved\n", tree_trunk_count, tree_limited_count, tree_unresolved_count);
    txt += vformat("Surfaces: %d limited preview shaders; %d fallback materials (%d verts, %d indices)\n", limited_preview_count, material_fallback_count, total_vertices, total_indices);
    txt += "Notice: Preview appearance approximation using packaged shaders. EDF6 native deferred G-buffer/parity not claimed.";
    return txt;
}

Array EDF6NativeMapPreview::get_placements_info() const {
    Array arr;
    for (int i = 0; i < placements.size(); i++) {
        const PlacementInfo &p = placements[i];
        Dictionary d;
        d["index"] = p.index;
        d["asset_index"] = p.asset_index;
        d["asset_name"] = p.asset_name;
        d["stem"] = p.stem;
        d["position"] = p.position;
        d["rotation_deg"] = p.rotation_deg;
        d["is_field"] = p.is_field;
        d["is_mosb"] = p.is_mosb;
        d["is_tree"] = p.is_tree;
        d["is_distant_view"] = p.is_distant_view;
        d["tree_limited"] = p.tree_limited;
        d["tree_source_model"] = p.tree_source_model;
        d["parts_complete"] = p.parts_complete;
        Array part_info;
        for (int j = 0; j < p.parts.size(); j++) {
            const PartInfo &q = p.parts[j];
            Dictionary pd;
            pd["source_index"] = q.source_index;
            pd["model_name"] = q.model_name;
            pd["destroyed_model_name"] = q.destroyed_model_name;
            pd["lod1_model_name"] = q.lod1_model_name;
            pd["lod2_model_name"] = q.lod2_model_name;
            pd["local_translation"] = q.local_translation;
            pd["local_rotation_xyzw"] = q.local_rotation;
            pd["has_local_rotation"] = q.has_local_rotation;
            pd["resolved"] = q.resolved;
            pd["surfaces"] = q.surfaces;
            pd["error"] = q.error;
            part_info.push_back(pd);
        }
        d["parts"] = part_info;
        d["resolved"] = p.resolved;
        d["surfaces"] = p.surfaces;
        d["textured_surfaces"] = p.textured_surfaces;
        d["fallback_surfaces"] = p.fallback_surfaces;
        d["error"] = p.error;
        arr.push_back(d);
    }
    return arr;
}

// NB-6: EDF6 draws distant-view models (MAPB T1 +0x20 != 0 or T2 +0x44 != 0) in a separate
// distant pass behind the main view. Depth is pushed back and never written, so main-view geometry always wins,
// with no shadow casting. Flat street-level enkei_plane backdrops keep the 500 m near clip
// so they never poke through street gaps, while distant mountains/terrain stay visible up close.
// r_cache must hold variants of one clip mode only: the caller keeps one cache per mode, so a
// material shared by an enkei_plane and a mountain gets the right variant in each.
static Ref<Material> _distant_variant(const Ref<Material> &p_material, bool p_near_clip_500, HashMap<ObjectID, Ref<Material>> &r_cache, HashMap<String, Ref<Shader>> &r_shaders) {
    Ref<ShaderMaterial> sm = p_material;
    if (sm.is_null() || sm->get_shader().is_null()) return p_material;
    if (r_cache.has(sm->get_instance_id())) return r_cache[sm->get_instance_id()];
    String code = sm->get_shader()->get_code();
    const int at = code.find("void fragment()");
    const int brace = at >= 0 ? code.find("{", at) : -1;
    if (brace < 0 || code.contains("DEPTH =")) {
        r_cache.insert(sm->get_instance_id(), p_material);
        return p_material;
    }
    const String inject = p_near_clip_500
            ? String("\n    if (length(VERTEX) < 500.0) { discard; }\n    DEPTH = FRAGCOORD.z * 0.25;\n")
            : String("\n    DEPTH = FRAGCOORD.z * 0.25;\n");
    code = code.insert(brace + 1, inject);
    // A backdrop never writes depth. Writing it still put the model's real depth into the depth buffer,
    // so a far copy of the whole terrain (IG_HEIGEN507 ig_far_heigen507, 3.5 km wide, a few metres off the
    // field) cut black holes into the ground near the camera once the 500 m clip was limited to enkei_plane.
    code = code.replace("depth_draw_opaque", "depth_draw_never").replace("depth_draw_always", "depth_draw_never");
    if (!code.contains("depth_draw_never")) {
        const int rm = code.find("render_mode ");
        if (rm >= 0) {
            code = code.insert(rm + String("render_mode ").length(), "depth_draw_never, ");
        } else {
            const int end = code.find(";");
            code = code.insert(end + 1, "\nrender_mode depth_draw_never;");
        }
    }
    Ref<Shader> &shader = r_shaders[code];
    if (shader.is_null()) {
        shader.instantiate();
        shader->set_code(code);
    }
    Ref<ShaderMaterial> variant = sm->duplicate();
    variant->set_shader(shader);
    variant->set_name(sm->get_name() + " (distant view)");
    r_cache.insert(sm->get_instance_id(), variant);
    return variant;
}

static void _apply_distant_view(Node *p_node, bool p_near_clip_500, HashMap<ObjectID, Ref<Material>> &r_cache, HashMap<String, Ref<Shader>> &r_shaders) {
    MeshInstance3D *mi = Object::cast_to<MeshInstance3D>(p_node);
    if (mi && mi->get_mesh().is_valid()) {
        mi->set_cast_shadows_setting(GeometryInstance3D::SHADOW_CASTING_SETTING_OFF);
        mi->set_meta(SNAME("edf6_distant_view"), true);
        for (int s = 0; s < mi->get_mesh()->get_surface_count(); s++) {
            const Ref<Material> m = mi->get_surface_override_material(s).is_valid() ? mi->get_surface_override_material(s) : mi->get_mesh()->surface_get_material(s);
            const Ref<Material> v = _distant_variant(m, p_near_clip_500, r_cache, r_shaders);
            if (v != m) mi->set_surface_override_material(s, v);
        }
    }
    for (int i = 0; i < p_node->get_child_count(); i++) _apply_distant_view(p_node->get_child(i), p_near_clip_500, r_cache, r_shaders);
}

// A MAPO slot replaces the change_color of its materials. Materials are shared by (material, colour); instance
// uniforms are not used because Godot's buffer holds about 4,000 instances and a city has 25,000 parts.
static void _apply_change_color(MeshInstance3D *p_mesh, const Color &p_color, HashMap<String, Ref<Material>> &r_cache) {
    const Vector3 value(p_color.r, p_color.g, p_color.b);
    for (int s = 0; s < p_mesh->get_mesh()->get_surface_count(); s++) {
        const Ref<ShaderMaterial> m = p_mesh->get_mesh()->surface_get_material(s);
        if (m.is_null()) continue;
        if (!bool(m->get_shader_parameter(SNAME("u_use_change_color"))) && !bool(m->get_shader_parameter(SNAME("u_mask_cm0")))) continue;
        const Variant current = m->get_shader_parameter(SNAME("u_change_color"));
        if (current.get_type() == Variant::VECTOR3 && Vector3(current).is_equal_approx(value)) continue;
        const String key = itos(m->get_instance_id()) + vformat("_%f_%f_%f", value.x, value.y, value.z);
        if (!r_cache.has(key)) {
            Ref<ShaderMaterial> variant = m->duplicate();
            variant->set_shader_parameter(SNAME("u_change_color"), value);
            variant->set_meta(SNAME("edf6_slot_colour"), true);
            r_cache.insert(key, variant);
        }
        p_mesh->set_surface_override_material(s, r_cache[key]);
    }
}

bool EDF6NativeMapPreview::build_preview_hierarchy(Node3D *p_parent_context, Node *p_scene_root, bool p_create_descriptor) {
    if (!p_parent_context) {
        return false;
    }

    clear_transient_preview(p_parent_context);

    Node3D *props_group = _get_or_create_group(p_parent_context, p_scene_root, "Native Props", p_create_descriptor);
    Node3D *field_group = _get_or_create_group(p_parent_context, p_scene_root, "Field Terrain", p_create_descriptor);
    Node3D *unresolved_group = _get_or_create_group(p_parent_context, p_scene_root, "Unresolved", p_create_descriptor);
    props_group->set_meta(SNAME("edf6_mission_transient_group"), true);
    field_group->set_meta(SNAME("edf6_mission_transient_group"), true);
    unresolved_group->set_meta(SNAME("edf6_mission_transient_group"), true);

    HashMap<ObjectID, Ref<Material>> distant_cache;
    HashMap<ObjectID, Ref<Material>> distant_cache_near_clip;
    HashMap<String, Ref<Shader>> distant_shaders;
    HashMap<String, Ref<Material>> colour_cache;
    for (int i = 0; i < placements.size(); i++) {
        const PlacementInfo &rp = placements[i];
        Node3D *category = rp.is_field ? field_group : (rp.resolved ? props_group : unresolved_group);
        Node3D *proxy = nullptr;
        if (!p_create_descriptor) {
            proxy = _find_proxy_by_index(category, rp.index);
        }
        if (!proxy) {
            proxy = memnew(Node3D);
            proxy->set_name(vformat("Placement_%04d_%s", rp.index, _clean_node_label(rp.stem)));
            category->add_child(proxy);
            if (p_create_descriptor && p_scene_root) {
                proxy->set_owner(p_scene_root);
            }
        }
        proxy->set_position(rp.position);
        // EDF MAPB uses row vectors with Rx/Ry/Rz parameters; when read as
        // Godot column vectors this is Rz * Ry * Rx, not the default Godot
        // Node3D YXZ Euler convention. Preserve this exact matrix for both
        // static and compound placements (including transient scene rebuilds).
        const EDF6MapRotation::Columns axes = EDF6MapRotation::columns_from_degrees(
                rp.rotation_deg.x, rp.rotation_deg.y, rp.rotation_deg.z);
        proxy->set_basis(Basis(
                Vector3(axes.x[0], axes.x[1], axes.x[2]),
                Vector3(axes.y[0], axes.y[1], axes.y[2]),
                Vector3(axes.z[0], axes.z[1], axes.z[2])));
        proxy->set_meta(SNAME("edf6_mission_transient_preview"), true);
        proxy->set_meta(SNAME("edf6_placement_index"), rp.index);
        proxy->set_meta(SNAME("asset_name"), rp.asset_name);
        proxy->set_meta(SNAME("stem"), rp.stem);
        proxy->set_meta(SNAME("is_field"), rp.is_field);
        proxy->set_meta(SNAME("resolved"), rp.resolved);
        proxy->set_meta(SNAME("is_mosb"), rp.is_mosb);
        proxy->set_meta(SNAME("is_tree"), rp.is_tree);
        proxy->set_meta(SNAME("tree_trunk_only_preview"), rp.tree_limited);
        proxy->set_meta(SNAME("tree_source_model"), rp.tree_source_model);
        proxy->set_meta(SNAME("mosb_parts_complete"), rp.parts_complete);
        proxy->set_meta(SNAME("_edit_lock_"), true);

        if (rp.resolved) {
            if (rp.is_field) {
                // Keep the decoded Field root owned by this preview. Moving
                // it into the scene made a second hierarchy build silently
                // lose terrain after the first transient group was cleared.
                Node *copy = rp.field_root ? rp.field_root->duplicate(0) : nullptr;
                Node3D *field_instance = Object::cast_to<Node3D>(copy);
                if (!field_instance) {
                    if (copy) {
                        memdelete(copy);
                    }
                    clear_transient_preview(p_parent_context);
                    return false;
                }
                field_instance->set_meta(SNAME("edf6_mission_transient_preview"), true);
                proxy->add_child(field_instance);
                if (vegetation.has(rp.stem)) {
                    Node3D *plants = Object::cast_to<Node3D>(vegetation[rp.stem]->duplicate(0));
                    if (plants) {
                        // Stored plant heights are world heights; the Field placement adds its own (+80 m on IG_PLATEAU).
                        plants->set_position(Vector3(0, -rp.position.y, 0));
                        field_instance->add_child(plants, false, Node::INTERNAL_MODE_BACK);
                    }
                }
            } else if (rp.is_mosb) {
                for (int pi = 0; pi < rp.parts.size(); pi++) {
                    const PartInfo &part = rp.parts[pi];
                    if (!part.resolved || part.mesh.is_null()) continue;
                    MeshInstance3D *mesh = memnew(MeshInstance3D);
                    mesh->set_name(vformat("Part_%03d_%s", pi, _clean_node_label(EDF6StaticMapCore::asset_stem(part.model_name))));
                    mesh->set_mesh(part.mesh);
                    if (part.has_change_color) _apply_change_color(mesh, part.change_color, colour_cache);
                    mesh->set_position(part.local_translation);
                    if (part.has_local_rotation) mesh->set_quaternion(part.local_rotation.normalized());
                    mesh->set_meta(SNAME("edf6_mission_transient_preview"), true);
                    mesh->set_meta(SNAME("mapo_part_index"), part.source_index);
                    mesh->set_meta(SNAME("mapo_model_name"), part.model_name);
                    mesh->set_meta(SNAME("mapo_destroyed_name"), part.destroyed_model_name);
                    mesh->set_meta(SNAME("mapo_lod1_name"), part.lod1_model_name);
                    mesh->set_meta(SNAME("mapo_lod2_name"), part.lod2_model_name);
                    proxy->add_child(mesh);
                }
            } else if (!rp.mesh.is_null()) {
                MeshInstance3D *mesh = memnew(MeshInstance3D);
                mesh->set_name("PreviewMesh");
                mesh->set_mesh(rp.mesh);
                if (rp.has_change_color) _apply_change_color(mesh, rp.change_color, colour_cache);
                mesh->set_meta(SNAME("edf6_mission_transient_preview"), true);
                proxy->add_child(mesh);
                if (rp.tree_root_mesh.is_valid()) {
                    MeshInstance3D *stump = memnew(MeshInstance3D);
                    stump->set_name("PreviewRoots");
                    stump->set_mesh(rp.tree_root_mesh);
                    stump->set_meta(SNAME("edf6_mission_transient_preview"), true);
                    proxy->add_child(stump);
                }
            }
            if (!rp.is_field && rp.is_distant_view) {
                const bool near_clip_500 = rp.stem.to_lower().contains("enkei_plane");
                _apply_distant_view(proxy, near_clip_500, near_clip_500 ? distant_cache_near_clip : distant_cache, distant_shaders);
                proxy->set_meta(SNAME("edf6_distant_view"), true);
            }
            proxy->set_meta(SNAME("preview_state"), rp.is_field ? String("field_ready") :
                    (rp.is_mosb ? (rp.parts_complete ? String("mosb_ready") : String("mosb_partial")) :
                    (rp.is_tree ? String("trb_trunk_only") : String("static_ready"))));
            if (!rp.parts_complete && rp.is_mosb) proxy->set_meta(SNAME("unresolved_reason"), rp.error);
        } else {
            proxy->set_meta(SNAME("preview_state"), rp.is_field ? String("field_missing") :
                    (rp.is_mosb ? String("mosb_missing") :
                    (rp.is_tree ? String("trb_missing") : String("unresolved_model"))));
            proxy->set_meta(SNAME("unresolved_reason"), rp.error);
        }
    }

    return true;
}

void EDF6NativeMapPreview::clear_transient_preview(Node *p_parent_context) {
    if (!p_parent_context) return;
    // build_preview_hierarchy creates its three category groups directly below
    // the native context. Never recurse into user-authored subtrees: they may
    // independently use placement-index metadata for their own objects.
    for (int i = p_parent_context->get_child_count() - 1; i >= 0; i--) {
        Node *child = p_parent_context->get_child(i);
        if (!child || !child->has_meta(SNAME("edf6_mission_transient_group")) ||
                !(bool)child->get_meta(SNAME("edf6_mission_transient_group"))) {
            continue;
        }
        p_parent_context->remove_child(child);
        memdelete(child);
    }
}

void EDF6NativeMapPreview::_bind_methods() {
    ClassDB::bind_static_method("EDF6NativeMapPreview", D_METHOD("load_map_from_files", "mac_path", "rab_path", "fmb_paths"), &EDF6NativeMapPreview::load_map_from_files, DEFVAL(PackedStringArray()));
    ClassDB::bind_static_method("EDF6NativeMapPreview", D_METHOD("load_map_from_bytes", "mac_data", "rab_data", "fmb_bytes_by_stem", "mac_source", "rab_source", "fmb_paths"), &EDF6NativeMapPreview::load_map_from_bytes, DEFVAL(Dictionary()), DEFVAL(String()), DEFVAL(String()), DEFVAL(PackedStringArray()));
    ClassDB::bind_static_method("EDF6NativeMapPreview", D_METHOD("clear_transient_preview", "parent_context"), &EDF6NativeMapPreview::clear_transient_preview);

    ClassDB::bind_method(D_METHOD("is_valid"), &EDF6NativeMapPreview::is_valid);
    ClassDB::bind_method(D_METHOD("get_error"), &EDF6NativeMapPreview::get_error);
    ClassDB::bind_method(D_METHOD("get_mac_path"), &EDF6NativeMapPreview::get_mac_path);
    ClassDB::bind_method(D_METHOD("get_mac_sha256"), &EDF6NativeMapPreview::get_mac_sha256);
    ClassDB::bind_method(D_METHOD("get_rab_path"), &EDF6NativeMapPreview::get_rab_path);
    ClassDB::bind_method(D_METHOD("get_rab_sha256"), &EDF6NativeMapPreview::get_rab_sha256);
    ClassDB::bind_method(D_METHOD("get_map_family"), &EDF6NativeMapPreview::get_map_family);
    ClassDB::bind_method(D_METHOD("get_fmb_paths"), &EDF6NativeMapPreview::get_fmb_paths);
    ClassDB::bind_method(D_METHOD("get_load_status"), &EDF6NativeMapPreview::get_load_status);
    ClassDB::bind_method(D_METHOD("is_complete"), &EDF6NativeMapPreview::is_complete);

    ClassDB::bind_method(D_METHOD("get_placement_count"), &EDF6NativeMapPreview::get_placement_count);
    ClassDB::bind_method(D_METHOD("get_geometry_resolved_count"), &EDF6NativeMapPreview::get_geometry_resolved_count);
    ClassDB::bind_method(D_METHOD("get_field_resolved_count"), &EDF6NativeMapPreview::get_field_resolved_count);
    ClassDB::bind_method(D_METHOD("get_field_missing_count"), &EDF6NativeMapPreview::get_field_missing_count);
    ClassDB::bind_method(D_METHOD("get_material_fallback_count"), &EDF6NativeMapPreview::get_material_fallback_count);
    ClassDB::bind_method(D_METHOD("get_limited_preview_count"), &EDF6NativeMapPreview::get_limited_preview_count);
    ClassDB::bind_method(D_METHOD("get_unresolved_count"), &EDF6NativeMapPreview::get_unresolved_count);
    ClassDB::bind_method(D_METHOD("get_mosb_complete_count"), &EDF6NativeMapPreview::get_mosb_complete_count);
    ClassDB::bind_method(D_METHOD("get_mosb_partial_count"), &EDF6NativeMapPreview::get_mosb_partial_count);
    ClassDB::bind_method(D_METHOD("get_mosb_unresolved_count"), &EDF6NativeMapPreview::get_mosb_unresolved_count);
    ClassDB::bind_method(D_METHOD("get_tree_trunk_count"), &EDF6NativeMapPreview::get_tree_trunk_count);
    ClassDB::bind_method(D_METHOD("get_tree_limited_count"), &EDF6NativeMapPreview::get_tree_limited_count);
    ClassDB::bind_method(D_METHOD("get_tree_unresolved_count"), &EDF6NativeMapPreview::get_tree_unresolved_count);
    ClassDB::bind_method(D_METHOD("get_total_surfaces"), &EDF6NativeMapPreview::get_total_surfaces);
    ClassDB::bind_method(D_METHOD("get_total_vertices"), &EDF6NativeMapPreview::get_total_vertices);
    ClassDB::bind_method(D_METHOD("get_total_indices"), &EDF6NativeMapPreview::get_total_indices);

    ClassDB::bind_method(D_METHOD("get_summary"), &EDF6NativeMapPreview::get_summary);
    ClassDB::bind_method(D_METHOD("get_summary_text"), &EDF6NativeMapPreview::get_summary_text);
    ClassDB::bind_method(D_METHOD("get_placements_info"), &EDF6NativeMapPreview::get_placements_info);
    ClassDB::bind_method(D_METHOD("build_preview_hierarchy", "parent_context", "scene_root", "create_descriptor"), &EDF6NativeMapPreview::build_preview_hierarchy, DEFVAL(true));
}
