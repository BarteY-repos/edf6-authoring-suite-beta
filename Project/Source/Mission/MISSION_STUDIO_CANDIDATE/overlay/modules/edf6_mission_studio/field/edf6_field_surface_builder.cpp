#include "edf6_field_surface_builder.h"
#include "../core/edf6_progress_hook.h"

#include "edf6_field_render_contract.h"
#include "core/variant/array.h"
#include "core/os/os.h"
#include "core/string/print_string.h"

namespace EDF6FieldSurfaceBuilder {

GeometryResult build_geometry(const Vector<EDF6FmbCore::DecodedLeaf> &p_leaves) {
    GeometryResult out;
    if (p_leaves.is_empty()) {
        out.error = "No decoded FMB leaves were supplied.";
        return out;
    }
    Ref<ArrayMesh> current;
    current.instantiate();
    int current_surface = 0;
    int current_chunk = 0;
    if (out.locations.resize(p_leaves.size()) != OK) {
        out.error = "Field ArrayMesh surface-location allocation failed.";
        return out;
    }

    for (int i = 0; i < p_leaves.size(); i++) {
        edf6_progress(vformat("Terrain: geometry %d of %d", i + 1, p_leaves.size()), 0.0f);
        const EDF6FmbCore::DecodedLeaf &leaf = p_leaves[i];
        if (!leaf.valid || leaf.vertices.is_empty() || leaf.normals.size() != leaf.vertices.size() || leaf.indices.is_empty()) {
            out.error = "Cannot build ArrayMesh from an invalid FMB leaf.";
            return out;
        }
        if (current_surface >= MAX_SURFACES_PER_ARRAY_MESH) {
            out.meshes.push_back(current);
            current.instantiate();
            current_surface = 0;
            current_chunk++;
        }
        Array arrays;
        if (arrays.resize(Mesh::ARRAY_MAX) != OK) {
            out.error = "Field ArrayMesh surface-array allocation failed.";
            return out;
        }
        arrays[Mesh::ARRAY_VERTEX] = leaf.vertices;
        arrays[Mesh::ARRAY_NORMAL] = leaf.normals;
        arrays[Mesh::ARRAY_INDEX] = leaf.indices;
        current->add_surface_from_arrays(Mesh::PRIMITIVE_TRIANGLES, arrays);
        SurfaceLocation loc;
        loc.chunk = current_chunk;
        loc.surface = current_surface;
        out.locations.write[i] = loc;
        current_surface++;
    }
    if (current_surface > 0) {
        out.meshes.push_back(current);
    }
    out.valid = true;
    return out;
}

MaterialAttachResult attach_materials(
        GeometryResult &r_geometry,
        const Vector<EDF6FmbCore::DecodedLeaf> &p_leaves,
        const EDF6FmbCore::FileInfo &p_file,
        const EDF6DdsArrayCore::TextureResult &p_color_array,
        const EDF6DdsArrayCore::TextureResult &p_normal_array) {
    MaterialAttachResult out;
    if (!r_geometry.valid || r_geometry.locations.size() != p_leaves.size() || !p_file.valid) {
        out.error = "Field surface geometry/file metadata are invalid.";
        return out;
    }
    // Opt-in visibility/normal parity probes for native EDF6 Field maps.
    // Unset normal mode uses the corrected native R*A Shader default.
    OS *os = OS::get_singleton();
    const String preview_mode = os != nullptr ? os->get_environment("EDF6_FIELD_PREVIEW_MODE") : String();
    int diagnostic_mode = 0;
    if (preview_mode == "albedo") {
        diagnostic_mode = 1;
    } else if (preview_mode == "normals") {
        diagnostic_mode = 2;
    } else if (!preview_mode.is_empty() && preview_mode != "lit") {
        out.error = "EDF6_FIELD_PREVIEW_MODE must be lit, albedo or normals.";
        return out;
    }
    const String normal_x_mode = os != nullptr ? os->get_environment("EDF6_FIELD_NORMAL_X") : String();
    const bool normal_x_alpha = normal_x_mode == "alpha";
    if (!normal_x_mode.is_empty() && normal_x_mode != "blue" && !normal_x_alpha) {
        out.error = "EDF6_FIELD_NORMAL_X must be blue or alpha.";
        return out;
    }
    const Vector<EDF6FieldRenderBridge::MaterialSpec> material_specs = EDF6FmbCore::build_material_specs(p_file);
    if (material_specs.is_empty() || p_file.orientations.is_empty()) {
        out.error = "Field material attachment requires materials and source Orientation records.";
        return out;
    }
    const EDF6FieldOrientation::BuildResult orientation_build = EDF6FieldOrientation::build_gpu_rows(p_file.orientations);
    if (!orientation_build.valid) {
        out.error = orientation_build.error;
        return out;
    }
    const Vector<EDF6FieldRenderBridge::OrientationRows> &orientation_rows = orientation_build.rows;
    if (!p_color_array.valid || p_color_array.texture.is_null() || !p_color_array.info.valid) {
        out.error = "Field material attachment requires a decoded native color Texture2DArray with valid DDS metadata.";
        return out;
    }
    EDF6FieldRenderBridge::ColorTransferMode color_transfer = EDF6FieldRenderBridge::COLOR_TRANSFER_UNKNOWN;
    if (p_color_array.info.native_sampling_transfer == EDF6DdsArrayCore::HEADER_TRANSFER_LINEAR) {
        color_transfer = EDF6FieldRenderBridge::COLOR_TRANSFER_LINEAR;
    } else if (p_color_array.info.native_sampling_transfer == EDF6DdsArrayCore::HEADER_TRANSFER_SRGB) {
        color_transfer = EDF6FieldRenderBridge::COLOR_TRANSFER_SRGB;
    } else {
        out.error = "Native Field color DDS has an unresolved sampling transfer.";
        return out;
    }
    const int color_layers = p_color_array.texture->get_layers();
    bool requires_normal_array = false;
    for (int i = 0; i < p_leaves.size(); i++) {
        String axis_error;
        const int normal_variant = EDF6FmbCore::get_normal_path_variant(p_file, p_leaves[i], &axis_error);
        if (normal_variant < EDF6FieldRenderContract::NORMAL_PATH_SAMPLED || normal_variant > EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
            out.error = axis_error.is_empty() ? "Field normal-path variant is outside the supported shader set." : axis_error;
            return out;
        }
        if (normal_variant != EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
            requires_normal_array = true;
        }
    }
    if (requires_normal_array && (!p_normal_array.valid || p_normal_array.texture.is_null())) {
        out.error = "At least one Field leaf uses sampled normals but no decoded normal Texture2DArray was supplied.";
        return out;
    }
    const int normal_layers = p_normal_array.texture.is_valid() ? p_normal_array.texture->get_layers() : 0;
    for (int mi = 0; mi < material_specs.size(); mi++) {
        const EDF6FieldRenderBridge::MaterialSpec &m = material_specs[mi];
        const int used_pairs = m.paint_mode == 2 ? 3 : 1;
        for (int pair = 0; pair < used_pairs; pair++) {
            if (m.color_slice[pair] < 0 || m.color_slice[pair] >= color_layers || m.multiplier_slice[pair] < 0 || m.multiplier_slice[pair] >= color_layers) {
                out.error = "Field material references a color/multiplier slice outside the supplied Texture2DArray.";
                return out;
            }
            if (requires_normal_array && (m.normal_slice[pair] < 0 || m.normal_slice[pair] >= normal_layers)) {
                out.error = "Field material references a normal slice outside the supplied Texture2DArray.";
                return out;
            }
        }
    }
    for (int li = 0; li < p_leaves.size(); li++) {
        const Vector<uint8_t> &lists = p_leaves[li].material_id_lists;
        if ((lists.size() % EDF6FieldRenderContract::MATERIAL_ID_LIST_STRIDE_BYTES) != 0) {
            out.error = "Field leaf MaterialIDList buffer is not stride-aligned.";
            return out;
        }
        for (int o = 0; o < lists.size(); o += EDF6FieldRenderContract::MATERIAL_ID_LIST_STRIDE_BYTES) {
            for (int slot = 0; slot < EDF6FieldRenderContract::MAX_LOCAL_MATERIAL_SLOTS; slot++) {
                const uint8_t id = lists[o + slot];
                if (id != 0xff && id >= material_specs.size()) {
                    out.error = "Field leaf MaterialIDList references a material outside the FMB material table.";
                    return out;
                }
            }
        }
    }
    if (out.materials.resize(p_leaves.size()) != OK) {
        out.error = "Field surface-material reference allocation failed.";
        return out;
    }
    // All leaves share the same FMB material and orientation tables. Only the
    // native normal-path variant differs, so compile at most three shader
    // programs per attachment instead of one enormous program per FMB leaf.
    EDF6FieldRenderBridge::ShaderBuildResult shader_cache[3];
    Ref<Shader> shared_shaders[3];
    const bool trace_enabled = os != nullptr && os->get_environment("EDF6_FIELD_TRACE") == "1";
    uint64_t shader_usec = 0;
    uint64_t material_usec = 0;
    int shaders_created = 0;
    const int material_progress_step = MAX(1, p_leaves.size() / 8);
    for (int i = 0; i < p_leaves.size(); i++) {
        edf6_progress(vformat("Terrain: material %d of %d", i + 1, p_leaves.size()), 0.0f);
        const EDF6FmbCore::DecodedLeaf &leaf = p_leaves[i];
        String axis_error;
        const int normal_variant = EDF6FmbCore::get_normal_path_variant(p_file, leaf, &axis_error);
        if (normal_variant < EDF6FieldRenderContract::NORMAL_PATH_SAMPLED || normal_variant > EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
            out.error = axis_error.is_empty() ? "Field normal-path variant is outside the supported shader set." : axis_error;
            return out;
        }
        EDF6FieldRenderBridge::LocalSlotTransport transport = EDF6FieldRenderBridge::build_local_slot_transport(leaf.mass_records, leaf.material_id_lists, leaf.mass_divisions);
        if (!transport.valid) {
            out.error = transport.error;
            return out;
        }
        if (shared_shaders[normal_variant].is_null()) {
            const uint64_t started = trace_enabled ? os->get_ticks_usec() : 0;
            shader_cache[normal_variant] = EDF6FieldRenderBridge::build_shader_source(material_specs, orientation_rows, normal_variant, color_transfer);
            if (!shader_cache[normal_variant].valid) {
                out.error = shader_cache[normal_variant].error;
                return out;
            }
            shared_shaders[normal_variant].instantiate();
            shared_shaders[normal_variant]->set_code(shader_cache[normal_variant].source);
            shaders_created++;
            if (trace_enabled) {
                shader_usec += os->get_ticks_usec() - started;
            }
        }
        const uint64_t material_started = trace_enabled ? os->get_ticks_usec() : 0;
        EDF6FieldRenderBridge::MaterialBuildResult material = EDF6FieldRenderBridge::build_shader_material(transport, shader_cache[normal_variant], p_color_array.texture, p_normal_array.texture, leaf.mass_size, leaf.mass_origin, shared_shaders[normal_variant]);
        if (trace_enabled) {
            material_usec += os->get_ticks_usec() - material_started;
        }
        if (!material.valid) {
            out.error = material.error;
            return out;
        }
        if (diagnostic_mode != 0) {
            material.material->set_shader_parameter(StringName("field_preview_diagnostic_mode"), diagnostic_mode);
        }
        if (!normal_x_mode.is_empty()) {
            // Explicit blue must override the shader's native-alpha default.
            material.material->set_shader_parameter(StringName("field_normal_x_use_alpha"), normal_x_alpha);
        }
        const SurfaceLocation loc = r_geometry.locations[i];
        if (loc.chunk < 0 || loc.chunk >= r_geometry.meshes.size() || loc.surface < 0 || loc.surface >= r_geometry.meshes[loc.chunk]->get_surface_count()) {
            out.error = "Field surface location is outside the built ArrayMesh chunks.";
            return out;
        }
        r_geometry.meshes.write[loc.chunk]->surface_set_material(loc.surface, material.material);
        out.materials.write[i] = material.material;
        if (trace_enabled && ((i + 1) % material_progress_step == 0) && (i + 1 < p_leaves.size())) {
            print_line("EDF6_FIELD_TRACE progress=attach_materials done=" + itos(i + 1) +
                    " total=" + itos(p_leaves.size()));
        }
    }
    if (trace_enabled) {
        print_line("EDF6_FIELD_TRACE detail=materials leaves=" + itos(p_leaves.size()) +
                " unique_shaders=" + itos(shaders_created) +
                " shader_build_ms=" + String::num_uint64(shader_usec / 1000) +
                " per_leaf_material_ms=" + String::num_uint64(material_usec / 1000));
    }
    out.valid = true;
    return out;
}

} // namespace EDF6FieldSurfaceBuilder
