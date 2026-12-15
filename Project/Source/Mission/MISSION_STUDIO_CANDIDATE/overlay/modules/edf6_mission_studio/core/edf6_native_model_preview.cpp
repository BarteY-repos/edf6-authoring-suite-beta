#include "edf6_native_model_preview.h"
#include "edf6_cmpl_codec.h"
#include "edf6_packaged_shaders.h"
#include "edf6_rab_core.h"
#include "edf6_static_map_core.h"

#include "core/object/class_db.h"

void EDF6NativeModelPreview::_bind_methods() {
    ClassDB::bind_static_method("EDF6NativeModelPreview", D_METHOD("load_model_from_files", "model_path", "rab_path"), &EDF6NativeModelPreview::load_model_from_files);
    ClassDB::bind_static_method("EDF6NativeModelPreview", D_METHOD("load_model_from_rab", "rab_path", "entry_name"), &EDF6NativeModelPreview::load_model_from_rab);
    ClassDB::bind_static_method("EDF6NativeModelPreview", D_METHOD("load_unit_model", "sources"), &EDF6NativeModelPreview::load_unit_model);
    ClassDB::bind_method(D_METHOD("is_valid"), &EDF6NativeModelPreview::is_valid);
    ClassDB::bind_method(D_METHOD("get_error"), &EDF6NativeModelPreview::get_error);
    ClassDB::bind_method(D_METHOD("get_mesh"), &EDF6NativeModelPreview::get_mesh);
    ClassDB::bind_method(D_METHOD("get_surface_count"), &EDF6NativeModelPreview::get_surface_count);
    ClassDB::bind_method(D_METHOD("get_vertex_count"), &EDF6NativeModelPreview::get_vertex_count);
    ClassDB::bind_method(D_METHOD("get_index_count"), &EDF6NativeModelPreview::get_index_count);
    ClassDB::bind_method(D_METHOD("get_textured_surface_count"), &EDF6NativeModelPreview::get_textured_surface_count);
    ClassDB::bind_method(D_METHOD("get_fallback_surface_count"), &EDF6NativeModelPreview::get_fallback_surface_count);
    ClassDB::bind_method(D_METHOD("get_surface_material_indices"), &EDF6NativeModelPreview::get_surface_material_indices);
    ClassDB::bind_method(D_METHOD("get_warnings"), &EDF6NativeModelPreview::get_warnings);
    ClassDB::bind_method(D_METHOD("get_surface_material", "surface"), &EDF6NativeModelPreview::get_surface_material);
    ClassDB::bind_method(D_METHOD("get_materials_info"), &EDF6NativeModelPreview::get_materials_info);
    ClassDB::bind_method(D_METHOD("get_sampler_provenance"), &EDF6NativeModelPreview::get_sampler_provenance);
    ClassDB::bind_method(D_METHOD("get_sampler_provenance_entry", "material_index", "slot"), &EDF6NativeModelPreview::get_sampler_provenance_entry);
    ClassDB::bind_method(D_METHOD("get_summary"), &EDF6NativeModelPreview::get_summary);
}

static bool _read_file_bytes(const String &p_path, Vector<uint8_t> &r_bytes, String &r_error) {
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::READ);
    if (f.is_null()) {
        r_error = "Failed to open file: " + p_path;
        return false;
    }
    const uint64_t len = f->get_length();
    if (len > 256 * 1024 * 1024) {
        r_error = "File exceeds 256MB limit: " + p_path;
        return false;
    }
    r_bytes.resize((int64_t)len);
    if (len > 0) {
        const uint64_t read = f->get_buffer(r_bytes.ptrw(), len);
        if (read != len) {
            r_error = "Incomplete read from file: " + p_path;
            return false;
        }
    }
    return true;
}

void EDF6NativeModelPreview::_populate_preview_result(Ref<EDF6NativeModelPreview> &p_preview, const EDF6StaticMapCore::MdbBuildResult &p_res) {
    p_preview->valid = true;
    p_preview->mesh = p_res.mesh;
    p_preview->surfaces = p_res.surfaces;
    p_preview->vertices = p_res.vertices;
    p_preview->indices = p_res.indices;
    p_preview->textured_surfaces = p_res.textured_surfaces;
    p_preview->fallback_surfaces = p_res.fallback_surfaces;
    p_preview->sampler_provenance = p_res.sampler_provenance;

    PackedInt32Array mat_indices;
    mat_indices.resize(p_res.surface_material_indices.size());
    for (int i = 0; i < p_res.surface_material_indices.size(); i++) {
        mat_indices.set(i, p_res.surface_material_indices[i]);
    }
    p_preview->surface_material_indices = mat_indices;

    PackedStringArray warns;
    for (int i = 0; i < p_res.warnings.size(); i++) {
        warns.append(p_res.warnings[i]);
    }
    p_preview->warnings = warns;

    Array mats_info;
    for (int i = 0; i < p_res.materials.size(); i++) {
        const EDF6StaticMapCore::MdbMaterial &m = p_res.materials[i];
        Dictionary md;
        md["index"] = m.index;
        md["shader_name"] = m.shader_name;
        const bool profile_avail = EDF6PackagedShaders::is_shader_supported(m.shader_name);
        md["profile_available"] = profile_avail;
        md["is_supported"] = profile_avail;

        // Grounded binding derived from actual surface assignments
        bool is_bound = false;
        bool is_shader_bound = false;
        String binding_type = "unbound";
        int bound_surface_idx = -1;
        bool normal_uv_tangent_ready = true;
        for (int s = 0; s < p_res.surface_material_indices.size(); s++) {
            if (p_res.surface_material_indices[s] == m.index) {
                is_bound = true;
                bound_surface_idx = s;
                const bool has_uv0 = s < p_res.surface_has_uv0.size() && p_res.surface_has_uv0[s] != 0;
                const bool has_tangent = s < p_res.surface_has_tangents.size() && p_res.surface_has_tangents[s] != 0;
                normal_uv_tangent_ready = normal_uv_tangent_ready && has_uv0 && has_tangent;
                if (p_res.mesh.is_valid() && s < p_res.mesh->get_surface_count()) {
                    Ref<Material> smat = p_res.mesh->surface_get_material(s);
                    if (smat.is_valid()) {
                        if (Object::cast_to<ShaderMaterial>(smat.ptr())) {
                            if (smat->get_name().begins_with("EDF6 Linear Fallback")) {
                                binding_type = "fallback_standard";
                            } else {
                                is_shader_bound = true;
                                binding_type = "limited_preview";
                            }
                        } else if (Object::cast_to<StandardMaterial3D>(smat.ptr())) {
                            binding_type = "fallback_standard";
                        }
                    }
                }
            }
        }
        md["is_bound"] = is_bound;
        md["is_shader_bound"] = is_shader_bound;
        md["actual_binding"] = binding_type;
        md["bound_surface_index"] = bound_surface_idx;
        md["normal_uv_tangent_ready"] = is_bound && normal_uv_tangent_ready;

        int omissions = 0;
        for (int pi = 0; pi < p_res.sampler_provenance.size(); pi++) {
            if (p_res.sampler_provenance[pi].material_index == m.index && p_res.sampler_provenance[pi].status == "omitted_by_shader") {
                omissions++;
            }
        }
        md["omission_count"] = omissions;
        md["parameter_count"] = m.parameters.size();
        md["sampler_count"] = m.samplers.size();
        md["flags"] = m.flags;
        md["priority"] = m.priority;
        md["layer"] = m.layer;
        mats_info.append(md);
    }
    p_preview->materials_info = mats_info;
}

Ref<EDF6NativeModelPreview> EDF6NativeModelPreview::load_model_from_files(const String &p_model_path, const String &p_rab_path) {
    Ref<EDF6NativeModelPreview> preview;
    preview.instantiate();

    Vector<uint8_t> model_raw;
    String err;
    if (!_read_file_bytes(p_model_path, model_raw, err)) {
        preview->error = err;
        return preview;
    }

    Vector<uint8_t> rab_raw;
    if (!_read_file_bytes(p_rab_path, rab_raw, err)) {
        preview->error = err;
        return preview;
    }

    // CMPL decompress if necessary
    Vector<uint8_t> model_data;
    if (model_raw.size() >= 4 && model_raw[0] == 'C' && model_raw[1] == 'M' && model_raw[2] == 'P' && model_raw[3] == 'L') {
        const EDF6CmplCodec::DecodeResult cmpl = EDF6CmplCodec::decompress(model_raw);
        if (!cmpl.valid) {
            preview->error = "CMPL decompression failed: " + cmpl.error;
            return preview;
        }
        model_data = cmpl.data;
    } else {
        model_data = model_raw;
    }

    const EDF6RabCore::FileInfo rab_info = EDF6RabCore::parse(rab_raw);
    if (!rab_info.valid) {
        preview->error = "RAB header parse failed: " + rab_info.error;
        return preview;
    }

    const EDF6StaticMapCore::MdbBuildResult res = EDF6StaticMapCore::build_mdb(model_data, rab_raw, rab_info);
    if (!res.valid) {
        preview->error = "build_mdb failed: " + res.error;
        return preview;
    }

    _populate_preview_result(preview, res);
    return preview;
}

Ref<EDF6NativeModelPreview> EDF6NativeModelPreview::load_unit_model(const Dictionary &p_sources) {
    Ref<EDF6NativeModelPreview> preview;
    preview.instantiate();
    const String model_path = p_sources.get("model", String());
    const String rab_path = p_sources.get("rab", String());
    Vector<uint8_t> model, rab_raw;
    EDF6RabCore::FileInfo rab;
    rab.valid = true;
    if (p_sources.has("archive_bytes")) rab_raw = p_sources["archive_bytes"];
    if (!rab_path.is_empty() || !rab_raw.is_empty()) {
        if (rab_raw.is_empty() && !_read_file_bytes(rab_path, rab_raw, preview->error)) return preview;
        rab = EDF6RabCore::parse(rab_raw);
        if (!rab.valid) { preview->error = rab.error; return preview; }
    }
    if (model_path.is_empty()) {
        if (rab_raw.is_empty()) return preview;
        const String hint = p_sources.get("rab_entry", String());
        int model_index = -1;
        if (!hint.is_empty()) model_index = EDF6RabCore::find_entry_exact(rab, hint, false);
        else {
            const Vector<int> models = EDF6RabCore::find_entries_suffix(rab, ".mdb");
            if (models.size() == 1) model_index = models[0];
        }
        if (model_index < 0) return preview;
        const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(rab_raw, rab, model_index);
        if (!decoded.valid) return preview;
        model = decoded.data;
    } else {
        if (!_read_file_bytes(model_path, model, preview->error)) return preview;
        if (model.size() >= 4 && model[0] == 'C' && model[1] == 'M' && model[2] == 'P' && model[3] == 'L') {
            const EDF6CmplCodec::DecodeResult decoded = EDF6CmplCodec::decompress(model);
            if (!decoded.valid) return preview;
            model = decoded.data;
        }
    }
    // A model stored in a RAB may refer to a loose DDS just as a loose MDB
    // can. Use one texture-resolution path for both storage layouts.
    const Dictionary textures = p_sources.get("textures", Dictionary());
    const EDF6StaticMapCore::MdbBuildResult tables = EDF6StaticMapCore::build_mdb(model, rab_raw, rab, true);
    if (!tables.valid) { preview->error = tables.error; return preview; }
    for (const EDF6StaticMapCore::MdbTextureRecord &record : tables.textures) {
        const String runtime_texture = record.filename.replace("\\", "/").to_lower().trim_prefix("app:/").trim_prefix("/");
        const String name = record.filename.replace("\\", "/").get_file();
        if (name.is_empty() || EDF6RabCore::find_entry_exact(rab, name, false) != EDF6RabCore::FIND_NOT_FOUND) continue;
        String chosen_name = name;
        String source;
        auto find_loose = [&](const String &p_name) {
            const String model_runtime = p_sources.get("model_runtime", String());
            const String sibling = model_runtime.get_base_dir().path_join(p_name).to_lower();
            if (textures.has(sibling)) return String(textures[sibling]);
            String found;
            int matches = 0;
            for (const Variant &v : textures.keys()) {
                const String key = v;
                if (key.get_file().to_lower() != p_name.to_lower()) continue;
                found = textures[key];
                ++matches;
            }
            return matches == 1 ? found : String();
        };
        source = textures.has(runtime_texture) ? String(textures[runtime_texture]) : find_loose(name);
        if (source.is_empty() && name.to_lower().ends_with(".dds") && !name.to_lower().ends_with(".lod.dds")) {
            chosen_name = name.get_basename() + ".lod.dds";
            if (EDF6RabCore::find_entry_exact(rab, chosen_name, false) != EDF6RabCore::FIND_NOT_FOUND) continue;
            source = find_loose(chosen_name);
        }
        if (source.is_empty()) continue;
        Vector<uint8_t> data;
        String error;
        if (!_read_file_bytes(source, data, error)) continue;
        if (data.size() >= 4 && data[0] == 'C' && data[1] == 'M' && data[2] == 'P' && data[3] == 'L') {
            const EDF6CmplCodec::DecodeResult decoded = EDF6CmplCodec::decompress(data);
            if (!decoded.valid) continue;
            data = decoded.data;
        }
        EDF6RabCore::Entry entry;
        entry.name = chosen_name;
        entry.type_name = "TEXTURE";
        const int index = rab.entries.size();
        rab.entries.push_back(entry);
        rab.decode_overrides.insert(index, data);
    }
    const EDF6StaticMapCore::MdbBuildResult result = EDF6StaticMapCore::build_mdb(model, rab_raw, rab);
    if (result.valid) _populate_preview_result(preview, result);
    else preview->error = result.error;
    return preview;
}

Ref<EDF6NativeModelPreview> EDF6NativeModelPreview::load_model_from_rab(const String &p_rab_path, const String &p_entry_name) {
    Ref<EDF6NativeModelPreview> preview;
    preview.instantiate();

    Vector<uint8_t> rab_raw;
    String err;
    if (!_read_file_bytes(p_rab_path, rab_raw, err)) {
        preview->error = err;
        return preview;
    }

    const EDF6RabCore::FileInfo rab_info = EDF6RabCore::parse(rab_raw);
    if (!rab_info.valid) {
        preview->error = "RAB header parse failed: " + rab_info.error;
        return preview;
    }

    int entry_idx = EDF6RabCore::find_entry_exact(rab_info, p_entry_name, false);
    if (entry_idx == EDF6RabCore::FIND_NOT_FOUND) {
        if (p_entry_name.to_lower().ends_with(".mdb")) {
            entry_idx = EDF6RabCore::find_entry_exact(rab_info, p_entry_name.substr(0, p_entry_name.length() - 4), false);
        } else {
            entry_idx = EDF6RabCore::find_entry_exact(rab_info, p_entry_name + ".mdb", false);
        }
    }
    if (entry_idx < 0) {
        preview->error = "Model entry not found in RAB: " + p_entry_name;
        return preview;
    }

    const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(rab_raw, rab_info, entry_idx);
    if (!decoded.valid) {
        preview->error = "RAB decode_entry failed: " + decoded.error;
        return preview;
    }

    const EDF6StaticMapCore::MdbBuildResult res = EDF6StaticMapCore::build_mdb(decoded.data, rab_raw, rab_info);
    if (!res.valid) {
        preview->error = "build_mdb failed: " + res.error;
        return preview;
    }

    _populate_preview_result(preview, res);
    return preview;
}

Ref<Material> EDF6NativeModelPreview::get_surface_material(int p_surface) const {
    if (mesh.is_null() || p_surface < 0 || p_surface >= mesh->get_surface_count()) {
        return Ref<Material>();
    }
    return mesh->surface_get_material(p_surface);
}

Array EDF6NativeModelPreview::get_sampler_provenance() const {
    Array arr;
    for (int i = 0; i < sampler_provenance.size(); i++) {
        const EDF6StaticMapCore::MdbSamplerProvenance &p = sampler_provenance[i];
        Dictionary d;
        d["material_index"] = p.material_index;
        d["slot"] = p.slot;
        d["texture_index"] = p.texture_index;
        d["texture_name"] = p.texture_name;
        d["texture_filename"] = p.texture_filename;
        d["rab_entry_name"] = p.rab_entry_name;
        d["decoded_ok"] = p.decoded_ok;
        d["width"] = p.width;
        d["height"] = p.height;
        d["decoded_bytes"] = p.decoded_bytes;
        d["decoded_sha256"] = p.decoded_sha256;
        d["status"] = p.status;
        d["uniform_name"] = p.uniform_name;
        d["error"] = p.error;
        arr.append(d);
    }
    return arr;
}

Dictionary EDF6NativeModelPreview::get_sampler_provenance_entry(int p_material_index, const String &p_slot) const {
    for (int i = 0; i < sampler_provenance.size(); i++) {
        const EDF6StaticMapCore::MdbSamplerProvenance &p = sampler_provenance[i];
        if (p.material_index == p_material_index && p.slot.nocasecmp_to(p_slot) == 0) {
            Dictionary d;
            d["material_index"] = p.material_index;
            d["slot"] = p.slot;
            d["texture_index"] = p.texture_index;
            d["texture_name"] = p.texture_name;
            d["texture_filename"] = p.texture_filename;
            d["rab_entry_name"] = p.rab_entry_name;
            d["decoded_ok"] = p.decoded_ok;
            d["width"] = p.width;
            d["height"] = p.height;
            d["decoded_bytes"] = p.decoded_bytes;
            d["decoded_sha256"] = p.decoded_sha256;
            d["status"] = p.status;
            d["uniform_name"] = p.uniform_name;
            d["error"] = p.error;
            return d;
        }
    }
    return Dictionary();
}

Dictionary EDF6NativeModelPreview::get_summary() const {
    Dictionary d;
    d["valid"] = valid;
    d["error"] = error;
    d["surface_count"] = surfaces;
    d["vertex_count"] = vertices;
    d["index_count"] = indices;
    d["textured_surface_count"] = textured_surfaces;
    d["fallback_surface_count"] = fallback_surfaces;
    d["surface_material_indices"] = surface_material_indices;
    d["materials"] = materials_info;
    d["sampler_provenance"] = get_sampler_provenance();
    d["warnings"] = warnings;
    return d;
}
