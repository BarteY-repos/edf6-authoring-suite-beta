#include "edf6_field_scene_loader.h"
#include "../core/edf6_progress_hook.h"

#include "edf6_field_render_contract.h"
#include "core/crypto/crypto_core.h"
#include "core/object/object.h"
#include "core/templates/hash_map.h"
#include "core/io/file_access.h"
#include "../core/edf6_cpk_core.h"
#include "../core/edf6_rab_core.h"
#include "edf6_dds_array_core.h"
#include "edf6_field_surface_builder.h"
#include "edf6_fmb_core.h"
#include "core/os/os.h"
#include "core/string/print_string.h"
#include "core/variant/array.h"
#include "core/variant/dictionary.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/3d/node_3d.h"

namespace EDF6FieldSceneLoader {

// Every Field of a map (the ground and its distant backdrops) names the same RAB arrays. The
// decoded layers and the GPU array are shared while something still uses them.
static EDF6DdsArrayCore::TextureResult _shared_texture_array(const Vector<uint8_t> &p_dds) {
    struct Entry {
        EDF6DdsArrayCore::TextureResult result; // without references
        ObjectID texture;
        Vector<ObjectID> images;
    };
    static HashMap<String, Entry> known;
    unsigned char digest[32] = {};
    if (CryptoCore::sha256(p_dds.ptr(), p_dds.size(), digest) != OK) {
        return EDF6DdsArrayCore::decode_texture_array(p_dds);
    }
    const String key = String::hex_encode_buffer(digest, 32);
    if (known.has(key)) {
        const Entry &entry = known[key];
        EDF6DdsArrayCore::TextureResult live = entry.result;
        live.texture = Ref<Texture2DArray>(ObjectDB::get_instance<Texture2DArray>(entry.texture));
        bool alive = live.texture.is_valid();
        for (const ObjectID &id : entry.images) {
            const Ref<Image> image = Ref<Image>(ObjectDB::get_instance<Image>(id));
            alive = alive && image.is_valid();
            live.cpu_images.push_back(image);
        }
        if (alive) {
            return live;
        }
        known.erase(key);
    }
    const EDF6DdsArrayCore::TextureResult decoded = EDF6DdsArrayCore::decode_texture_array(p_dds);
    if (decoded.valid) {
        Entry entry;
        entry.result = decoded;
        entry.result.texture.unref();
        entry.result.cpu_images.clear();
        entry.texture = decoded.texture->get_instance_id();
        for (const Ref<Image> &image : decoded.cpu_images) {
            entry.images.push_back(image->get_instance_id());
        }
        known.insert(key, entry);
    }
    return decoded;
}
namespace {

static bool _read_whole_file(const String &p_path, Vector<uint8_t> &r_data, String &r_error) {
    Error err = OK;
    Ref<FileAccess> file = FileAccess::open(p_path, FileAccess::READ, &err);
    if (file.is_null() || err != OK) {
        r_error = "Unable to open file: " + p_path;
        return false;
    }
    const uint64_t length = file->get_length();
    if (length == 0 || length > 0x7fffffffULL) {
        r_error = "File is empty or too large for the bounded in-memory decoder: " + p_path;
        return false;
    }
    if (r_data.resize((int)length) != OK) {
        r_error = "Unable to allocate bounded file buffer: " + p_path;
        return false;
    }
    file->seek(0);
    if (file->get_buffer(r_data.ptrw(), length) != length) {
        r_data.clear();
        r_error = "Short file read: " + p_path;
        return false;
    }
    return true;
}

static int _resolve_array_entry(const EDF6RabCore::FileInfo &p_rab, const String &p_explicit_name, const String &p_stem, const String &p_kind, String &r_name, String &r_error) {
    if (!p_explicit_name.is_empty()) {
        const int index = EDF6RabCore::find_entry_exact(p_rab, p_explicit_name, false);
        if (index == EDF6RabCore::FIND_AMBIGUOUS) {
            r_error = "Requested RAB entry is ambiguous under case-insensitive lookup: " + p_explicit_name;
            return -1;
        }
        if (index == EDF6RabCore::FIND_NOT_FOUND) {
            r_error = "Requested RAB entry was not found: " + p_explicit_name;
            return -1;
        }
        r_name = p_rab.entries[index].name;
        return index;
    }

    if (!p_stem.is_empty()) {
        const String exact_full = p_stem + "_" + p_kind + ".dds";
        const int full_index = EDF6RabCore::find_entry_exact(p_rab, exact_full, false);
        if (full_index == EDF6RabCore::FIND_AMBIGUOUS) {
            r_error = "Exact full-resolution Field " + p_kind + " DDS array name is ambiguous under case-insensitive RAB lookup: " + exact_full;
            return -1;
        }
        if (full_index >= 0) {
            r_name = p_rab.entries[full_index].name;
            return full_index;
        }

        const String exact_lod = p_stem + "_" + p_kind + ".lod.dds";
        const int lod_index = EDF6RabCore::find_entry_exact(p_rab, exact_lod, false);
        if (lod_index == EDF6RabCore::FIND_AMBIGUOUS) {
            r_error = "Exact LOD Field " + p_kind + " DDS array name is ambiguous under case-insensitive RAB lookup: " + exact_lod;
            return -1;
        }
        if (lod_index >= 0) {
            r_name = p_rab.entries[lod_index].name;
            return lod_index;
        }
    }

    // Preserve the runtime-hardened editor policy: full-resolution arrays are
    // preferred, but one unambiguous .lod.dds array is an allowed fallback.
    // Never choose among multiple candidates.
    const Vector<int> full_candidates = EDF6RabCore::find_entries_suffix(p_rab, "_" + p_kind + ".dds", false);
    if (full_candidates.size() == 1) {
        r_name = p_rab.entries[full_candidates[0]].name;
        return full_candidates[0];
    }
    if (full_candidates.size() > 1) {
        r_error = "Full-resolution Field " + p_kind + " DDS array is ambiguous; supply its exact RAB entry name.";
        return -1;
    }

    const Vector<int> lod_candidates = EDF6RabCore::find_entries_suffix(p_rab, "_" + p_kind + ".lod.dds", false);
    if (lod_candidates.size() == 1) {
        r_name = p_rab.entries[lod_candidates[0]].name;
        return lod_candidates[0];
    }
    if (lod_candidates.is_empty()) {
        r_error = "No full-resolution or LOD Field " + p_kind + " DDS array exists in the supplied RAB.";
    } else {
        r_error = "LOD Field " + p_kind + " DDS array is ambiguous; supply its exact RAB entry name.";
    }
    return -1;
}

} // namespace

BuildResult build_from_bytes(const Vector<uint8_t> &p_fmb_data, const Vector<uint8_t> &p_rab_data, const ResourceNames &p_names) {
    BuildResult out;
    // Field preview is built synchronously. Opt-in phase timestamps distinguish
    // CPU decoding, Godot resource creation and later renderer/GPU stalls.
    // Do not log retail paths or source bytes, and keep the default silent.
    OS *os = OS::get_singleton();
    const bool trace_enabled = os != nullptr && os->get_environment("EDF6_FIELD_TRACE") == "1";
    const uint64_t start_usec = trace_enabled ? os->get_ticks_usec() : 0;
    uint64_t last_usec = start_usec;
    auto trace_phase = [&](const String &p_stage, int p_count) {
        if (!trace_enabled) {
            return;
        }
        const uint64_t now = os->get_ticks_usec();
        print_line("EDF6_FIELD_TRACE stage=" + p_stage +
                " phase_ms=" + String::num_uint64((now - last_usec) / 1000) +
                " total_ms=" + String::num_uint64((now - start_usec) / 1000) +
                " count=" + itos(p_count));
        last_usec = now;
    };
    const EDF6FmbCore::FileInfo fmb = EDF6FmbCore::parse_file(p_fmb_data);
    trace_phase("fmb_parse", fmb.wrappers.size());
    if (!fmb.valid) {
        out.error = "FMB parse failed: " + fmb.error;
        return out;
    }
    if (fmb.wrappers.is_empty()) {
        out.error = "FMB contains no Field wrappers.";
        return out;
    }

    Vector<EDF6FmbCore::DecodedLeaf> leaves;
    if (leaves.resize(fmb.wrappers.size()) != OK) {
        out.error = "Unable to allocate the Field wrapper decode table.";
        return out;
    }
    bool requires_normal_array = false;
    const int wrapper_progress_step = MAX(1, fmb.wrappers.size() / 8);
    for (int i = 0; i < fmb.wrappers.size(); i++) {
        EDF6FmbCore::DecodedLeaf leaf = EDF6FmbCore::decode_wrapper(p_fmb_data, fmb.wrappers[i]);
        if (!leaf.valid) {
            out.error = "FMB wrapper " + itos(i) + " decode failed: " + leaf.error;
            return out;
        }
        String axis_error;
        const int normal_variant = EDF6FmbCore::get_normal_path_variant(fmb, leaf, &axis_error);
        if (normal_variant < 0) {
            out.error = "FMB wrapper " + itos(i) + " has invalid normal-path config: " + axis_error;
            return out;
        }
        if (normal_variant != EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
            requires_normal_array = true;
        }
        leaves.write[i] = leaf;
        edf6_progress(vformat("Terrain %s: reading part %d of %d", p_names.source_stem, i + 1, fmb.wrappers.size()), 0.0f);
        if (trace_enabled && ((i + 1) % wrapper_progress_step == 0) && (i + 1 < fmb.wrappers.size())) {
            print_line("EDF6_FIELD_TRACE progress=fmb_decode_wrappers done=" + itos(i + 1) +
                    " total=" + itos(fmb.wrappers.size()) +
                    " elapsed_ms=" + String::num_uint64((os->get_ticks_usec() - start_usec) / 1000));
        }
    }
    trace_phase("fmb_decode_wrappers", leaves.size());
    edf6_progress(vformat("Terrain %s: textures", p_names.source_stem), 0.0f);

    const EDF6RabCore::FileInfo rab = EDF6RabCore::parse(p_rab_data);
    trace_phase("rab_parse", rab.entries.size());
    if (!rab.valid) {
        out.error = "RAB parse failed: " + rab.error;
        return out;
    }

    String resolve_error;
    const int color_index = _resolve_array_entry(rab, p_names.color_entry_name, p_names.field_stem, "color", out.resolved_color_entry, resolve_error);
    if (color_index < 0) {
        out.error = resolve_error;
        return out;
    }
    const EDF6RabCore::DecodeResult color_blob = EDF6RabCore::decode_entry(p_rab_data, rab, color_index);
    trace_phase("rab_decode_color", color_blob.data.size());
    if (!color_blob.valid) {
        out.error = "Field color RAB entry decode failed: " + color_blob.error;
        return out;
    }
    const EDF6DdsArrayCore::TextureResult color_array = _shared_texture_array(color_blob.data);
    trace_phase("dds_create_color_array", color_array.info.array_size);
    if (!color_array.valid) {
        out.error = "Field color DDS array decode failed: " + color_array.error;
        return out;
    }

    EDF6DdsArrayCore::TextureResult normal_array;
    int normal_index = -1;
    if (requires_normal_array || !p_names.normal_entry_name.is_empty()) {
        normal_index = _resolve_array_entry(rab, p_names.normal_entry_name, p_names.field_stem, "normal", out.resolved_normal_entry, resolve_error);
        if (normal_index < 0) {
            out.error = resolve_error;
            return out;
        }
        const EDF6RabCore::DecodeResult normal_blob = EDF6RabCore::decode_entry(p_rab_data, rab, normal_index);
        trace_phase("rab_decode_normal", normal_blob.data.size());
        if (!normal_blob.valid) {
            out.error = "Field normal RAB entry decode failed: " + normal_blob.error;
            return out;
        }
        normal_array = _shared_texture_array(normal_blob.data);
        trace_phase("dds_create_normal_array", normal_array.info.array_size);
        if (!normal_array.valid) {
            out.error = "Field normal DDS array decode failed: " + normal_array.error;
            return out;
        }
    }

    EDF6FieldSurfaceBuilder::GeometryResult geometry = EDF6FieldSurfaceBuilder::build_geometry(leaves);
    trace_phase("build_geometry", geometry.meshes.size());
    if (!geometry.valid) {
        out.error = "Field ArrayMesh construction failed: " + geometry.error;
        return out;
    }
    const EDF6FieldSurfaceBuilder::MaterialAttachResult materials = EDF6FieldSurfaceBuilder::attach_materials(geometry, leaves, fmb, color_array, normal_array);
    trace_phase("attach_materials", materials.materials.size());
    if (!materials.valid) {
        out.error = "Field material attachment failed: " + materials.error;
        return out;
    }

    // Keep each preview ArrayMesh surface tied to its *original* FMB wrapper
    // directory record. A surface ordinal is NOT the directory index: the
    // native FMB directory interleaves geometry leaves and tree nodes.
    // This is a read-only source receipt, not an FMB writer or paint action.
    if (geometry.locations.size() != fmb.wrappers.size()) {
        out.error = "Field surface-source receipt count does not match FMB wrappers.";
        return out;
    }
    unsigned char fmb_source_sha[32] = {};
    if (CryptoCore::sha256(p_fmb_data.ptr(), p_fmb_data.size(), fmb_source_sha) != OK) {
        out.error = "Unable to compute native Field FMB source identity digest.";
        return out;
    }
    unsigned char rab_source_sha[32] = {};
    if (CryptoCore::sha256(p_rab_data.ptr(), p_rab_data.size(), rab_source_sha) != OK) {
        out.error = "Unable to compute native Field RAB source identity digest.";
        return out;
    }
    Array surface_source_receipt;
    for (int i = 0; i < fmb.wrappers.size(); i++) {
        const EDF6FieldSurfaceBuilder::SurfaceLocation loc = geometry.locations[i];
        if (loc.chunk < 0 || loc.chunk >= geometry.meshes.size() ||
                loc.surface < 0 || loc.surface >= geometry.meshes[loc.chunk]->get_surface_count() ||
                fmb.wrappers[i].directory_index < 0 ||
                fmb.wrappers[i].directory_index >= (int)fmb.directory_count) {
            out.error = "Field source surface location or FMB directory index is invalid.";
            return out;
        }
        Dictionary entry;
        entry["wrapper_ordinal"] = i;
        entry["fmb_directory_index"] = fmb.wrappers[i].directory_index;
        entry["chunk"] = loc.chunk;
        entry["surface"] = loc.surface;
        surface_source_receipt.push_back(entry);
    }

    Node3D *root = memnew(Node3D);
    const String display_stem = !p_names.source_stem.is_empty() ? p_names.source_stem : p_names.field_stem;
    root->set_name(display_stem.is_empty() ? String("EDF6_FieldTerrain") : String("EDF6_FieldTerrain_") + display_stem);
    root->set_meta(SNAME("edf6_native_field_surface_source_receipt_v1"), surface_source_receipt);
    root->set_meta(SNAME("edf6_native_field_fmb_source_sha256"), String::hex_encode_buffer(fmb_source_sha, 32));
    // Texture paint/export will need the exact RAB container and source entry
    // ordinals, not only the preview's decoded ImageTexture arrays. Keep this
    // read-only source identity alongside the FMB receipt; do not normalize
    // the archive or infer original DDS entries from shader resource order.
    Dictionary rab_texture_source_receipt;
    rab_texture_source_receipt["rab_source_sha256"] = String::hex_encode_buffer(rab_source_sha, 32);
    rab_texture_source_receipt["color_entry_name"] = out.resolved_color_entry;
    rab_texture_source_receipt["color_entry_index"] = color_index;
    rab_texture_source_receipt["color_slice_count"] = color_array.info.array_size;
    rab_texture_source_receipt["normal_entry_name"] = out.resolved_normal_entry;
    rab_texture_source_receipt["normal_entry_index"] = normal_index;
    rab_texture_source_receipt["normal_slice_count"] = normal_array.info.array_size;
    root->set_meta(SNAME("edf6_native_field_rab_texture_source_receipt_v1"), rab_texture_source_receipt);
    // Do not try to serialize GPU-backed Texture2DArray readback in headless
    // Godot: it can report success while silently saving zero image layers.
    // These are derived Image resources (not original FMB/RAB file snapshots),
    // kept once on the Field subroot for the existing map object's rebind.
    Array color_cpu_images;
    for (int i = 0; i < color_array.cpu_images.size(); i++) {
        color_cpu_images.push_back(color_array.cpu_images[i]);
    }
    root->set_meta(SNAME("edf6_native_field_color_cpu_images"), color_cpu_images);
    if (!normal_array.cpu_images.is_empty()) {
        Array normal_cpu_images;
        for (int i = 0; i < normal_array.cpu_images.size(); i++) {
            normal_cpu_images.push_back(normal_array.cpu_images[i]);
        }
        root->set_meta(SNAME("edf6_native_field_normal_cpu_images"), normal_cpu_images);
    }
    for (int i = 0; i < geometry.meshes.size(); i++) {
        MeshInstance3D *mesh_instance = memnew(MeshInstance3D);
        mesh_instance->set_name(vformat("FieldChunk_%03d", i));
        mesh_instance->set_mesh(geometry.meshes[i]);
        root->add_child(mesh_instance);
    }
    trace_phase("create_nodes", geometry.meshes.size());

    out.root = root;
    out.wrapper_count = leaves.size();
    out.mesh_chunk_count = geometry.meshes.size();
    out.surface_count = leaves.size();
    out.valid = true;
    return out;
}

BuildResult build_from_files(const String &p_fmb_path, const String &p_rab_path, const ResourceNames &p_names) {
    BuildResult out;
    Vector<uint8_t> fmb_data;
    Vector<uint8_t> rab_data;
    if (!_read_whole_file(p_fmb_path, fmb_data, out.error)) {
        return out;
    }
    if (!_read_whole_file(p_rab_path, rab_data, out.error)) {
        return out;
    }
    ResourceNames resolved_names = p_names;
    if (resolved_names.source_stem.is_empty()) {
        resolved_names.source_stem = p_fmb_path.get_file().get_basename();
    }
    if (resolved_names.field_stem.is_empty()) {
        resolved_names.field_stem = resolved_names.source_stem;
    }
    return build_from_bytes(fmb_data, rab_data, resolved_names);
}

bool validate_loose_source_receipts(const Node3D *p_field_root, const String &p_fmb_path, const String &p_rab_path, String &r_error) {
    r_error.clear();
    if (p_field_root == nullptr ||
            !p_field_root->has_meta(SNAME("edf6_native_field_fmb_source_sha256")) ||
            !p_field_root->has_meta(SNAME("edf6_native_field_surface_source_receipt_v1")) ||
            !p_field_root->has_meta(SNAME("edf6_native_field_rab_texture_source_receipt_v1"))) {
        r_error = "Field preview lacks the original FMB/RAB source receipts.";
        return false;
    }
    const Variant fmb_id = p_field_root->get_meta(SNAME("edf6_native_field_fmb_source_sha256"));
    const Variant surface_id = p_field_root->get_meta(SNAME("edf6_native_field_surface_source_receipt_v1"));
    const Variant rab_id = p_field_root->get_meta(SNAME("edf6_native_field_rab_texture_source_receipt_v1"));
    if (fmb_id.get_type() != Variant::STRING || surface_id.get_type() != Variant::ARRAY ||
            rab_id.get_type() != Variant::DICTIONARY || ((Array)surface_id).is_empty()) {
        r_error = "Field source receipts have invalid types or an empty surface table.";
        return false;
    }
    const Dictionary rab_receipt = rab_id;
    if (!rab_receipt.has("rab_source_sha256") ||
            rab_receipt["rab_source_sha256"].get_type() != Variant::STRING) {
        r_error = "Field RAB source receipt is missing its original digest.";
        return false;
    }
    const String expected_fmb = fmb_id;
    const String expected_rab = rab_receipt["rab_source_sha256"];
    if (expected_fmb.length() != 64 || expected_rab.length() != 64) {
        r_error = "Field source digest length is invalid.";
        return false;
    }
    const String fmb_sha = FileAccess::get_sha256(p_fmb_path);
    const String rab_sha = FileAccess::get_sha256(p_rab_path);
    if (fmb_sha.is_empty() || rab_sha.is_empty()) {
        r_error = "Original Field FMB/RAB file is missing or unreadable.";
        return false;
    }
    if (fmb_sha != expected_fmb || rab_sha != expected_rab) {
        r_error = "Original Field FMB/RAB source changed since the scene was imported (SHA-256 mismatch).";
        return false;
    }
    return true;
}

BuildResult build_from_fmb_file_and_rab_bytes(const String &p_fmb_path, const Vector<uint8_t> &p_rab_data, const ResourceNames &p_names) {
    BuildResult out;
    Vector<uint8_t> fmb_data;
    if (!_read_whole_file(p_fmb_path, fmb_data, out.error)) {
        return out;
    }
    ResourceNames resolved_names = p_names;
    if (resolved_names.source_stem.is_empty()) {
        resolved_names.source_stem = p_fmb_path.get_file().get_basename();
    }
    if (resolved_names.field_stem.is_empty()) {
        resolved_names.field_stem = resolved_names.source_stem;
    }
    return build_from_bytes(fmb_data, p_rab_data, resolved_names);
}

BuildResult build_from_two_cpks_exact_paths(const String &p_fmb_cpk_path, const String &p_fmb_virtual_path, const String &p_rab_cpk_path, const String &p_rab_virtual_path, const ResourceNames &p_names) {
    BuildResult out;
    if (p_fmb_cpk_path.is_empty() || p_rab_cpk_path.is_empty()) {
        out.error = "Both exact CPK filesystem paths are required.";
        return out;
    }

    const EDF6CpkCore::Index fmb_cpk = EDF6CpkCore::index_file(p_fmb_cpk_path);
    if (!fmb_cpk.valid) {
        out.error = "FMB CPK index failed: " + fmb_cpk.error;
        return out;
    }
    const int fmb_index = EDF6CpkCore::find_entry_exact(fmb_cpk, p_fmb_virtual_path, false);
    if (fmb_index == EDF6CpkCore::FIND_AMBIGUOUS) {
        out.error = "Exact FMB virtual path is ambiguous under case-insensitive CPK lookup.";
        return out;
    }
    if (fmb_index == EDF6CpkCore::FIND_NOT_FOUND) {
        out.error = "Exact FMB virtual path was not found in the selected FMB CPK.";
        return out;
    }
    const EDF6CpkCore::ReadResult fmb_data = EDF6CpkCore::read_entry(fmb_cpk, fmb_index);
    if (!fmb_data.valid) {
        out.error = "CPK FMB extraction failed: " + fmb_data.error;
        return out;
    }

    EDF6CpkCore::ReadResult rab_data;
    if (p_rab_cpk_path == p_fmb_cpk_path) {
        const int rab_index = EDF6CpkCore::find_entry_exact(fmb_cpk, p_rab_virtual_path, false);
        if (rab_index == EDF6CpkCore::FIND_AMBIGUOUS) {
            out.error = "Exact RAB virtual path is ambiguous under case-insensitive CPK lookup.";
            return out;
        }
        if (rab_index == EDF6CpkCore::FIND_NOT_FOUND) {
            out.error = "Exact RAB virtual path was not found in the selected CPK.";
            return out;
        }
        rab_data = EDF6CpkCore::read_entry(fmb_cpk, rab_index);
    } else {
        const EDF6CpkCore::Index rab_cpk = EDF6CpkCore::index_file(p_rab_cpk_path);
        if (!rab_cpk.valid) {
            out.error = "RAB CPK index failed: " + rab_cpk.error;
            return out;
        }
        const int rab_index = EDF6CpkCore::find_entry_exact(rab_cpk, p_rab_virtual_path, false);
        if (rab_index == EDF6CpkCore::FIND_AMBIGUOUS) {
            out.error = "Exact RAB virtual path is ambiguous under case-insensitive CPK lookup.";
            return out;
        }
        if (rab_index == EDF6CpkCore::FIND_NOT_FOUND) {
            out.error = "Exact RAB virtual path was not found in the selected RAB CPK.";
            return out;
        }
        rab_data = EDF6CpkCore::read_entry(rab_cpk, rab_index);
    }
    if (!rab_data.valid) {
        out.error = "CPK RAB extraction failed: " + rab_data.error;
        return out;
    }
    ResourceNames resolved_names = p_names;
    if (resolved_names.source_stem.is_empty()) {
        resolved_names.source_stem = p_fmb_virtual_path.get_file().get_basename();
    }
    if (resolved_names.field_stem.is_empty()) {
        resolved_names.field_stem = resolved_names.source_stem;
    }
    return build_from_bytes(fmb_data.data, rab_data.data, resolved_names);
}

BuildResult build_from_cpk_exact_paths(const String &p_cpk_path, const String &p_fmb_virtual_path, const String &p_rab_virtual_path, const ResourceNames &p_names) {
    return build_from_two_cpks_exact_paths(p_cpk_path, p_fmb_virtual_path, p_cpk_path, p_rab_virtual_path, p_names);
}

} // namespace EDF6FieldSceneLoader
