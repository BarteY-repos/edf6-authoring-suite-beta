#pragma once

#include "edf6_rab_core.h"

#include "core/math/color.h"
#include "core/math/vector2.h"
#include "core/math/quaternion.h"
#include "core/math/vector3.h"
#include "core/string/ustring.h"
#include "core/templates/hash_map.h"
#include "core/templates/vector.h"
#include "scene/resources/mesh.h"
#include "scene/resources/texture.h"

namespace EDF6StaticMapCore {

struct MarcBlock {
    String name;
    Vector<uint8_t> data;
};

struct MarcResult {
    Vector<MarcBlock> blocks;
    bool valid = false;
    String error;
    int find_block_ci(const String &p_name) const;
};

struct MapbAsset {
    int index = -1;
    int class_id = -1;
    String name;
    bool is_distant_view = false;
};

struct MapbPlacement {
    int index = -1;
    int asset_index = -1;
    String asset_name;
    Vector3 position;
    Vector3 rotation_deg;
    bool is_distant_view = false;
};

struct MapbResult {
    Vector<MapbAsset> assets;
    Vector<MapbPlacement> placements;
    int t1_stride = 0;
    bool valid = false;
    String error;
};

// A static MAPO part describes one MDB and its *local* transform inside a MOSB.
// This is preview data only: no authoring, HKT, LOD/destroyed switching or native export.
struct MapoPart {
    int source_index = -1;
    String model_name;
    String destroyed_model_name;
    String lod1_model_name;
    String lod2_model_name;
    Vector3 local_translation;
    Quaternion local_rotation;
    bool has_local_rotation = false;
    // Slot +16: the part's own change_color (every change_color part of IG_2000MCITY has one).
    Color change_color;
    bool has_change_color = false;
};

struct MapoInfo {
    int object_count = 0;
    int slot_count = 0;
    int reference_count = 0;
    Vector<Vector<MapoPart>> parts_by_placement;
    Vector<MapoPart> colour_by_placement; // only the change_color of the first slot of a single-model placement
    bool part_lists_decoded = false;
    bool valid = false;
    String error;
};

struct MdbTextureRecord {
    int index = -1;
    String name;
    String filename;
};

struct MdbParameter {
    String name;
    float values[6] = { 0, 0, 0, 0, 0, 0 };
    uint32_t raw_words[6] = { 0, 0, 0, 0, 0, 0 };
    uint8_t type = 0;
    uint8_t comp_count = 0;
    int64_t file_offset = 0; // of the first value in the MDB
};

struct MdbSampler {
    int texture_index = -1;
    String slot_name;
    uint16_t sampler_flags = 0;
    uint16_t filter = 0;
    uint8_t address_u = 0;
    uint8_t address_v = 0;
    uint8_t address_w = 0;
    int8_t max_aniso = 0;
    float min_lod = 0.0f;
    float max_lod = 0.0f;
    float lod_bias = 0.0f;
};

struct MdbMaterial {
    int index = -1;
    uint8_t priority = 0;
    uint8_t layer = 0;
    uint8_t flags = 0;
    String shader_name;
    Vector<MdbParameter> parameters;
    Vector<MdbSampler> samplers;
};

struct MdbSamplerProvenance {
    int material_index = -1;
    String slot;
    int texture_index = -1;
    String texture_name;
    String texture_filename;
    String rab_entry_name;
    bool decoded_ok = false;
    int width = 0;
    int height = 0;
    int decoded_bytes = 0;
    String decoded_sha256;
    String status; // "decoded", "omitted_by_shader", "absent_from_rab", "decode_failed", "unsupported_family"
    String uniform_name;
    String error;
};

struct MdbBuildResult {
    Ref<ArrayMesh> mesh;
    Vector<int> surface_material_indices;
    Vector<uint8_t> surface_has_tangents;
    Vector<uint8_t> surface_has_uv0;
    Vector<uint8_t> surface_has_uv1; // native TEXCOORD1 -> Godot UV2, used by NoAO_Dirt
    Vector<uint8_t> surface_has_uv2; // native TEXCOORD2 -> Godot CUSTOM0.xy (RG_FLOAT)
    Vector<MdbMaterial> materials;
    Vector<MdbTextureRecord> textures;
    Vector<MdbSamplerProvenance> sampler_provenance;
    Vector3 bounds_min;
    Vector3 bounds_max;
    int surfaces = 0;
    int vertices = 0;
    int indices = 0;
    int textured_surfaces = 0;
    int fallback_surfaces = 0;
    Vector<String> warnings;
    bool valid = false;
    String error;
};

struct PlacementPreview {
    MapbPlacement placement;
    Ref<ArrayMesh> mesh;
    bool is_field = false;
    bool resolved = false;
    String stem;
    String error;
};

struct StaticMapResult {
    MapbResult mapb;
    MapoInfo mapo;
    EDF6RabCore::FileInfo rab;
    Vector<PlacementPreview> placements;
    int resolved_static = 0;
    int unresolved_static = 0;
    int field_placements = 0;
    int total_surfaces = 0;
    int total_vertices = 0;
    int total_indices = 0;
    bool valid = false;
    String error;
};

MarcResult parse_marc(const Vector<uint8_t> &p_data);
MapbResult parse_mapb(const Vector<uint8_t> &p_data);
MapoInfo parse_mapo(const Vector<uint8_t> &p_data, int p_expected_objects = -1, const MapbResult *p_mapb = nullptr);
// `p_tables_only`: materials and texture names without meshes.
MdbBuildResult build_mdb(const Vector<uint8_t> &p_data, const Vector<uint8_t> &p_rab_data, const EDF6RabCore::FileInfo &p_rab, bool p_tables_only = false);
StaticMapResult build_static_map(const Vector<uint8_t> &p_mac_data, const Vector<uint8_t> &p_rab_data);
String asset_stem(const String &p_name);
bool decompress_dxt1_punch_through(const Ref<Image> &p_image);

} // namespace EDF6StaticMapCore
