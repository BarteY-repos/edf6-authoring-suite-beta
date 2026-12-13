#pragma once

#include "core/io/file_access.h"
#include "core/object/ref_counted.h"
#include "core/string/ustring.h"
#include "core/variant/dictionary.h"
#include "scene/resources/material.h"
#include "scene/resources/mesh.h"

#include "edf6_static_map_core.h"

class EDF6NativeModelPreview : public RefCounted {
    GDCLASS(EDF6NativeModelPreview, RefCounted);

    bool valid = false;
    String error;
    Ref<ArrayMesh> mesh;
    int surfaces = 0;
    int vertices = 0;
    int indices = 0;
    int textured_surfaces = 0;
    int fallback_surfaces = 0;
    PackedInt32Array surface_material_indices;
    PackedStringArray warnings;
    Array materials_info;
    Vector<EDF6StaticMapCore::MdbSamplerProvenance> sampler_provenance;

    static void _populate_preview_result(Ref<EDF6NativeModelPreview> &p_preview, const EDF6StaticMapCore::MdbBuildResult &p_res);

protected:
    static void _bind_methods();

public:
    static Ref<EDF6NativeModelPreview> load_model_from_files(const String &p_model_path, const String &p_rab_path);
    static Ref<EDF6NativeModelPreview> load_unit_model(const Dictionary &p_sources);
    static Ref<EDF6NativeModelPreview> load_model_from_rab(const String &p_rab_path, const String &p_entry_name);

    bool is_valid() const { return valid; }
    String get_error() const { return error; }
    Ref<ArrayMesh> get_mesh() const { return mesh; }
    int get_surface_count() const { return surfaces; }
    int get_vertex_count() const { return vertices; }
    int get_index_count() const { return indices; }
    int get_textured_surface_count() const { return textured_surfaces; }
    int get_fallback_surface_count() const { return fallback_surfaces; }
    PackedInt32Array get_surface_material_indices() const { return surface_material_indices; }
    PackedStringArray get_warnings() const { return warnings; }
    Ref<Material> get_surface_material(int p_surface) const;
    Array get_materials_info() const { return materials_info; }
    Array get_sampler_provenance() const;
    Dictionary get_sampler_provenance_entry(int p_material_index, const String &p_slot) const;
    Dictionary get_summary() const;
};

