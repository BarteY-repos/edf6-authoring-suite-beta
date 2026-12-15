#include "edf6_mission_semantic_gizmo_plugin.h"
#include "edf6_tool_log.h"
#include "edf6_unit_preview.h"
#include "edf6_folders.h"

#include "../mission/edf6_mission_authoring_nodes.h"
#include "../map/edf6_map_authoring_nodes.h"
#include "../core/edf6_native_model_preview.h"
#include "../core/edf6_packaged_shaders.h"
#include "../core/edf6_static_map_core.h"
#include "../field/edf6_dds_array_core.h"

#include "scene/resources/material.h"
#include "core/io/file_access.h"
#include "core/io/image.h"
#include "core/io/json.h"
#include "core/io/resource_loader.h"
#include "core/os/os.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/mesh.h"
#include "scene/resources/packed_scene.h"
#include "core/math/triangle_mesh.h"
#include "core/templates/hash_set.h"
#include "editor/editor_undo_redo_manager.h"

#include <map>

namespace {

static constexpr float EDF6_GIZMO_TAU = 6.28318530717958647692f;

struct MeshPreviewEntry {
    Ref<ArrayMesh> mesh;
    AABB bounds;
    uint64_t modified = 0;

    bool failed = false;
};

static std::map<String, MeshPreviewEntry> mesh_preview_cache;
static constexpr size_t EDF6_PREVIEW_CACHE_LIMIT = 24;
static constexpr int EDF6_COLLISION_PREVIEW_TRIANGLE_LIMIT = 100000;
static constexpr int EDF6_GRASS_OUTLINE_HANDLE_LIMIT = 256;
static constexpr int EDF6_GRASS_INSERT_HANDLE_BASE = 1024;

static String _preview_resource_path(const String &p_source, const String &p_map_dir) {
    String path = p_source.strip_edges();
    if (path.begins_with("res://")) {
        return path;
    }
    // Absolute paths are accepted for portable OBJ files. Godot's importer
    // owns FBX import; those files must be addressed through their res:// path.
    if (path.is_absolute_path()) {
        return path.simplify_path();
    }
    return !path.is_empty() && !p_map_dir.is_empty() ? p_map_dir.path_join(path).simplify_path() : String();
}

static bool _parse_obj(const String &p_path, Ref<ArrayMesh> &r_mesh, AABB &r_bounds) {
    Ref<FileAccess> file = FileAccess::open(p_path, FileAccess::READ);
    if (file.is_null() || file->get_length() > 64 * 1024 * 1024) {
        return false;
    }
    Vector<Vector3> positions;
    PackedVector3Array vertices;
    PackedVector3Array normals;
    while (!file->eof_reached()) {
        const String line = file->get_line().strip_edges();
        if (line.is_empty() || line.begins_with("#")) {
            continue;
        }
        PackedStringArray fields = line.replace("\t", " ").get_slice("#", 0).split(" ", false);
        if (fields.size() < 4) {
            continue;
        }
        if (fields[0] == "v") {
            if (positions.size() >= 2000000) {
                return false;
            }
            if (!fields[1].is_valid_float() || !fields[2].is_valid_float() || !fields[3].is_valid_float()) return false;
            const Vector3 point(fields[1].to_float(), fields[2].to_float(), fields[3].to_float());
            if (!point.is_finite()) return false;
            positions.push_back(point);
        } else if (fields[0] == "f") {
            if (fields.size() != 4 || vertices.size() >= 900000) {
                return false;
            }
            Vector<int> face;
            for (int i = 1; i < fields.size(); i++) {
                PackedStringArray tuple = fields[i].split("/");
                if (tuple.is_empty()) return false;
                int index = tuple[0].to_int();
                index = index > 0 ? index - 1 : positions.size() + index;
                if (index < 0 || index >= positions.size()) return false;
                face.push_back(index);
            }
            for (int i = 1; i + 1 < face.size(); i++) {
                const Vector3 a = positions[face[0]];
                const Vector3 b = positions[face[i]];
                const Vector3 c = positions[face[i + 1]];
                Vector3 n = (b - a).cross(c - a);
                if (n.length_squared() < 1e-16f) continue;
                n.normalize();
                vertices.push_back(a); vertices.push_back(c); vertices.push_back(b);
                normals.push_back(n); normals.push_back(n); normals.push_back(n);
            }
        }
    }
    if (vertices.is_empty()) return false;
    Array arrays;
    arrays.resize(Mesh::ARRAY_MAX);
    arrays[Mesh::ARRAY_VERTEX] = vertices;
    arrays[Mesh::ARRAY_NORMAL] = normals;
    r_mesh.instantiate();
    r_mesh->add_surface_from_arrays(Mesh::PRIMITIVE_TRIANGLES, arrays);
    r_bounds = AABB(positions[0], Vector3());
    for (const Vector3 &point : positions) r_bounds.expand_to(point);
    return true;
}

static void _append_mesh_node(Node *p_node, const Transform3D &p_to_root, Ref<ArrayMesh> &r_mesh, AABB &r_bounds, bool &r_has_bounds) {
    if (!p_node) return;
    Transform3D xform = p_to_root;
    if (Node3D *spatial = Object::cast_to<Node3D>(p_node)) xform = p_to_root * spatial->get_transform();
    MeshInstance3D *instance = Object::cast_to<MeshInstance3D>(p_node);
    if (instance && instance->get_mesh().is_valid()) {
        Ref<Mesh> source = instance->get_mesh();
        for (int surface = 0; surface < source->get_surface_count(); surface++) {
            if (source->surface_get_primitive_type(surface) != Mesh::PRIMITIVE_TRIANGLES) continue;
            Array arrays = source->surface_get_arrays(surface);
            if (arrays.size() <= Mesh::ARRAY_VERTEX || arrays[Mesh::ARRAY_VERTEX].get_type() != Variant::PACKED_VECTOR3_ARRAY) continue;
            PackedVector3Array src_vertices = arrays[Mesh::ARRAY_VERTEX];
            PackedVector3Array src_normals;
            if (arrays.size() > Mesh::ARRAY_NORMAL && arrays[Mesh::ARRAY_NORMAL].get_type() == Variant::PACKED_VECTOR3_ARRAY) src_normals = arrays[Mesh::ARRAY_NORMAL];
            PackedInt32Array indices;
            if (arrays.size() > Mesh::ARRAY_INDEX && arrays[Mesh::ARRAY_INDEX].get_type() == Variant::PACKED_INT32_ARRAY) indices = arrays[Mesh::ARRAY_INDEX];
            PackedVector3Array out_vertices, out_normals;
            const int count = indices.is_empty() ? src_vertices.size() : indices.size();
            if (count < 3 || count > 6000000) continue;
            out_vertices.resize(count);
            const Basis normal_basis = xform.basis.inverse().transposed();
            if (!src_normals.is_empty()) out_normals.resize(count);
            for (int i = 0; i < count; i++) {
                const int vi = indices.is_empty() ? i : indices[i];
                if (vi < 0 || vi >= src_vertices.size()) { out_vertices.clear(); break; }
                out_vertices.set(i, xform.xform(src_vertices[vi]));
                if (!src_normals.is_empty() && vi < src_normals.size()) {
                    Vector3 n = normal_basis.xform(src_normals[vi]).normalized();
                    out_normals.set(i, n);
                }
            }
            if (out_vertices.size() < 3) continue;
            Array out_arrays;
            out_arrays.resize(Mesh::ARRAY_MAX);
            out_arrays[Mesh::ARRAY_VERTEX] = out_vertices;
            if (!out_normals.is_empty()) out_arrays[Mesh::ARRAY_NORMAL] = out_normals;
            r_mesh->add_surface_from_arrays(Mesh::PRIMITIVE_TRIANGLES, out_arrays);
            for (int i = 0; i < out_vertices.size(); i++) {
                const Vector3 point = out_vertices[i];
                if (!r_has_bounds) { r_bounds = AABB(point, Vector3()); r_has_bounds = true; }
                else r_bounds.expand_to(point);
            }
        }
    }
    for (int i = 0; i < p_node->get_child_count(); i++) {
        _append_mesh_node(p_node->get_child(i), xform, r_mesh, r_bounds, r_has_bounds);
    }
}

static Vector3 _anchor_for_bounds(const AABB &p_bounds, const String &p_policy) {
    if (p_policy == "center_aabb") return p_bounds.position + p_bounds.size * 0.5f;
    if (p_policy == "top_center_aabb") return Vector3(p_bounds.position.x + p_bounds.size.x * 0.5f, p_bounds.position.y + p_bounds.size.y, p_bounds.position.z + p_bounds.size.z * 0.5f);
    return Vector3();
}

static Vector3 _preview_bake_offset(const AABB &p_bounds, const EDF6MapAssetDefinition &p_asset, const Transform3D &p_world) {
    const Vector3 anchor = _anchor_for_bounds(p_bounds, p_asset.get_bake_anchor());
    if (p_asset.is_experimental_fmep()) {
        return -anchor;
    }
    // Frozen static meshes scale about the anchor while keeping the original instance origin.
    const Vector3 scale = p_world.basis.get_scale();
    if (scale.x <= 0 || scale.y <= 0 || scale.z <= 0) {
        return Vector3();
    }
    return anchor / scale - anchor;
}

static bool _load_mesh_preview(const String &p_path, MeshPreviewEntry &r_entry) {
    const uint64_t modified = FileAccess::get_modified_time(p_path);
    auto found = mesh_preview_cache.find(p_path);
    if (found != mesh_preview_cache.end() && found->second.modified == modified) {
        r_entry = found->second;
        return !r_entry.failed;
    }
    MeshPreviewEntry entry;
    entry.modified = modified;
    AABB bounds;
    bool loaded = false;
    if (p_path.get_extension().to_lower() == "obj") {
        loaded = _parse_obj(p_path, entry.mesh, bounds);
    } else if (p_path.begins_with("res://") && p_path.get_extension().to_lower() == "fbx") {
        Ref<Resource> resource = ResourceLoader::load(p_path, String(), ResourceFormatLoader::CACHE_MODE_IGNORE);
        const Ref<Mesh> mesh = resource;
        const Ref<PackedScene> scene = resource;
        if (mesh.is_valid()) {
            Ref<ArrayMesh> merged;
            merged.instantiate();
            MeshInstance3D *temporary = memnew(MeshInstance3D);
            temporary->set_mesh(mesh);
            bool has_bounds = false;
            _append_mesh_node(temporary, Transform3D(), merged, bounds, has_bounds);
            memdelete(temporary);
            if (has_bounds) { entry.mesh = merged; loaded = true; }
        } else if (scene.is_valid()) {
            Node *root = scene->instantiate();
            if (root) {
                entry.mesh.instantiate();
                bool has_bounds = false;
                _append_mesh_node(root, Transform3D(), entry.mesh, bounds, has_bounds);
                memdelete(root);
                loaded = has_bounds;
            }
        }
    }
    entry.failed = !loaded;
    entry.bounds = bounds;
    if (found == mesh_preview_cache.end() && mesh_preview_cache.size() >= EDF6_PREVIEW_CACHE_LIMIT) mesh_preview_cache.erase(mesh_preview_cache.begin());
    mesh_preview_cache[p_path] = entry;
    r_entry = entry;
    return loaded;
}

static bool _mesh_within_collision_preview_limit(const Ref<ArrayMesh> &p_mesh) {
    if (p_mesh.is_null() || p_mesh->get_surface_count() <= 0) return false;
    int64_t triangle_count = 0;
    for (int surface = 0; surface < p_mesh->get_surface_count(); surface++) {
        if (p_mesh->surface_get_primitive_type(surface) != Mesh::PRIMITIVE_TRIANGLES) continue;
        const Array arrays = p_mesh->surface_get_arrays(surface);
        if (arrays.size() <= Mesh::ARRAY_VERTEX || arrays[Mesh::ARRAY_VERTEX].get_type() != Variant::PACKED_VECTOR3_ARRAY) continue;
        const PackedVector3Array vertices = arrays[Mesh::ARRAY_VERTEX];
        PackedInt32Array indices;
        if (arrays.size() > Mesh::ARRAY_INDEX && arrays[Mesh::ARRAY_INDEX].get_type() == Variant::PACKED_INT32_ARRAY) indices = arrays[Mesh::ARRAY_INDEX];
        const int count = indices.is_empty() ? vertices.size() : indices.size();
        if (count < 3 || (count % 3) != 0) continue;
        triangle_count += count / 3;
        if (triangle_count > EDF6_COLLISION_PREVIEW_TRIANGLE_LIMIT) return false;
    }
    return triangle_count > 0;
}

static EDF6MapAssetDefinition *_find_direct_asset(EDF6MapObject3D *p_placement) {
    if (!p_placement || p_placement->get_asset_id().is_empty()) return nullptr;
    EDF6MapProject3D *map = nullptr;
    for (Node *ancestor = p_placement->get_parent(); ancestor; ancestor = ancestor->get_parent()) {
        map = Object::cast_to<EDF6MapProject3D>(ancestor);
        if (map) break;
    }
    if (!map) return nullptr;
    EDF6MapAssetDefinition *match = nullptr;
    for (int i = 0; i < map->get_child_count(); i++) {
        EDF6MapAssetDefinition *candidate = Object::cast_to<EDF6MapAssetDefinition>(map->get_child(i));
        if (!candidate || candidate->get_asset_id() != p_placement->get_asset_id()) continue;
        if (match) return nullptr;
        match = candidate;
    }
    return match;
}

static void _add_segment(Vector<Vector3> &r_lines, const Vector3 &p_a, const Vector3 &p_b) {
    r_lines.push_back(p_a);
    r_lines.push_back(p_b);
}

static void _add_cross(Vector<Vector3> &r_lines, const Vector3 &p_center, float p_radius) {
    _add_segment(r_lines, p_center + Vector3(-p_radius, 0, 0), p_center + Vector3(p_radius, 0, 0));
    _add_segment(r_lines, p_center + Vector3(0, 0, -p_radius), p_center + Vector3(0, 0, p_radius));
}

static void _add_arrow(Vector<Vector3> &r_lines, const Vector3 &p_from, const Vector3 &p_to) {
    _add_segment(r_lines, p_from, p_to);
    Vector3 dir = p_to - p_from;
    const float length = dir.length();
    if (length < 0.001f) {
        return;
    }
    dir /= length;
    Vector3 side = dir.cross(Vector3(0, 1, 0));
    if (side.length_squared() < 0.001f) {
        side = Vector3(1, 0, 0);
    }
    side.normalize();
    const float head = MIN(1.4f, MAX(0.3f, length * 0.22f));
    const Vector3 back = p_to - dir * head;
    _add_segment(r_lines, p_to, back + side * (head * 0.45f));
    _add_segment(r_lines, p_to, back - side * (head * 0.45f));
}

static void _add_circle_xz(Vector<Vector3> &r_lines, float p_radius, int p_segments = 24) {
    if (p_radius <= 0.0f || p_segments < 3) {
        return;
    }
    for (int i = 0; i < p_segments; i++) {
        const float a0 = EDF6_GIZMO_TAU * float(i) / float(p_segments);
        const float a1 = EDF6_GIZMO_TAU * float(i + 1) / float(p_segments);
        _add_segment(r_lines,
                Vector3(Math::cos(a0) * p_radius, 0, Math::sin(a0) * p_radius),
                Vector3(Math::cos(a1) * p_radius, 0, Math::sin(a1) * p_radius));
    }
}

static void _add_box(Vector<Vector3> &r_lines, const Vector3 &p_size) {
    const Vector3 h = p_size * 0.5f;
    const Vector3 c[8] = {
        Vector3(-h.x, -h.y, -h.z), Vector3(h.x, -h.y, -h.z), Vector3(h.x, -h.y, h.z), Vector3(-h.x, -h.y, h.z),
        Vector3(-h.x, h.y, -h.z), Vector3(h.x, h.y, -h.z), Vector3(h.x, h.y, h.z), Vector3(-h.x, h.y, h.z),
    };
    const int edges[12][2] = {
        { 0, 1 }, { 1, 2 }, { 2, 3 }, { 3, 0 }, { 4, 5 }, { 5, 6 },
        { 6, 7 }, { 7, 4 }, { 0, 4 }, { 1, 5 }, { 2, 6 }, { 3, 7 },
    };
    for (int i = 0; i < 12; i++) {
        _add_segment(r_lines, c[edges[i][0]], c[edges[i][1]]);
    }
}

static Vector<Face3> _unit_box_faces() {
    static const int triangle_indices[12][3] = {
        { 0, 2, 1 }, { 0, 3, 2 }, { 4, 5, 6 }, { 4, 6, 7 },
        { 0, 1, 5 }, { 0, 5, 4 }, { 1, 2, 6 }, { 1, 6, 5 },
        { 2, 3, 7 }, { 2, 7, 6 }, { 3, 0, 4 }, { 3, 4, 7 },
    };
    const Vector3 corners[8] = {
        Vector3(-0.5f, -0.5f, -0.5f), Vector3(0.5f, -0.5f, -0.5f),
        Vector3(0.5f, -0.5f, 0.5f), Vector3(-0.5f, -0.5f, 0.5f),
        Vector3(-0.5f, 0.5f, -0.5f), Vector3(0.5f, 0.5f, -0.5f),
        Vector3(0.5f, 0.5f, 0.5f), Vector3(-0.5f, 0.5f, 0.5f),
    };
    Vector<Face3> faces;
    faces.resize(12);
    for (int i = 0; i < 12; i++) {
        faces.write[i] = Face3(corners[triangle_indices[i][0]], corners[triangle_indices[i][1]], corners[triangle_indices[i][2]]);
    }
    return faces;
}

static void _add_box_at(Vector<Vector3> &r_lines, const Vector3 &p_center, const Vector3 &p_size) {
    Vector<Vector3> local;
    _add_box(local, p_size);
    for (int i = 0; i < local.size(); i++) {
        local.write[i] += p_center;
    }
    r_lines.append_array(local);
}

static void _add_cylinder(Vector<Vector3> &r_lines, float p_diameter, float p_height) {
    const float radius = MAX(0.01f, p_diameter * 0.5f);
    const float half_height = MAX(0.01f, p_height * 0.5f);
    const int segments = 24;
    for (int i = 0; i < segments; i++) {
        const float a0 = EDF6_GIZMO_TAU * float(i) / float(segments);
        const float a1 = EDF6_GIZMO_TAU * float(i + 1) / float(segments);
        const Vector3 b0(Math::cos(a0) * radius, -half_height, Math::sin(a0) * radius);
        const Vector3 b1(Math::cos(a1) * radius, -half_height, Math::sin(a1) * radius);
        const Vector3 t0(Math::cos(a0) * radius, half_height, Math::sin(a0) * radius);
        const Vector3 t1(Math::cos(a1) * radius, half_height, Math::sin(a1) * radius);
        _add_segment(r_lines, b0, b1);
        _add_segment(r_lines, t0, t1);
        if ((i % 6) == 0) {
            _add_segment(r_lines, b0, t0);
        }
    }
}

static void _add_sphere(Vector<Vector3> &r_lines, float p_diameter) {
    const float radius = MAX(0.01f, p_diameter * 0.5f);
    const int segments = 24;
    for (int i = 0; i < segments; i++) {
        const float a0 = EDF6_GIZMO_TAU * float(i) / float(segments);
        const float a1 = EDF6_GIZMO_TAU * float(i + 1) / float(segments);
        _add_segment(r_lines,
                Vector3(Math::cos(a0) * radius, 0, Math::sin(a0) * radius),
                Vector3(Math::cos(a1) * radius, 0, Math::sin(a1) * radius));
        _add_segment(r_lines,
                Vector3(Math::cos(a0) * radius, Math::sin(a0) * radius, 0),
                Vector3(Math::cos(a1) * radius, Math::sin(a1) * radius, 0));
        _add_segment(r_lines,
                Vector3(0, Math::cos(a0) * radius, Math::sin(a0) * radius),
                Vector3(0, Math::cos(a1) * radius, Math::sin(a1) * radius));
    }
}

static Ref<StandardMaterial3D> _make_material(const Color &p_color) {
    Ref<StandardMaterial3D> material;
    material.instantiate();
    material->set_shading_mode(BaseMaterial3D::SHADING_MODE_UNSHADED);
    material->set_albedo(p_color);
    return material;
}

static HashMap<String, Ref<Material>> preview_material_cache;
static HashMap<String, Ref<ArrayMesh>> native_mesh_preview_cache;

static Ref<ImageTexture> _load_preview_texture_2d(const String &p_path) {
    if (p_path.is_empty() || !FileAccess::exists(p_path)) {
        return Ref<ImageTexture>();
    }
    Ref<Image> img;
    if (p_path.get_extension().to_lower() == "dds") {
        Vector<uint8_t> buf;
        Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::READ);
        if (f.is_valid() && f->get_length() > 0 && f->get_length() <= 64 * 1024 * 1024) {
            buf = f->get_buffer(f->get_length());
        }
        if (!buf.is_empty()) {
            // Try Texture2DArray DX10 first (e.g. FieldRender color/normal arrays), else standard DDS.
            if (buf.size() >= 148 && buf[84] == 'D' && buf[85] == 'X' && buf[86] == '1' && buf[87] == '0') {
                const EDF6DdsArrayCore::TextureResult arr = EDF6DdsArrayCore::decode_texture_array(buf);
                if (arr.valid && arr.texture.is_valid() && arr.texture->get_layers() > 0) {
                    img = arr.texture->get_layer_data(0);
                }
            }
            if (img.is_null() || img->is_empty()) {
                img.instantiate();
                if (img->load_dds_from_buffer(buf) != OK) {
                    img.unref();
                }
            }
        }
    } else {
        img = Image::load_from_file(p_path);
    }
    if (img.is_valid() && !img->is_empty()) {
        EDF6StaticMapCore::decompress_dxt1_punch_through(img);
        return ImageTexture::create_from_image(img);
    }
    return Ref<ImageTexture>();
}

static String _resolve_native_profile_id(const String &p_key) {
    const String k = p_key.strip_edges().to_lower();
    if (k == "eu_signal") return "t1_0014_9e94dbbfd478";
    if (k == "eu_dentei") return "t1_0016_6029d0a8c5f7";
    if (k == "parkbench") return "t1_0030_6f61e69b47e3";
    if (k == "eu_hasigeta") return "t1_0001_a2b70428b114";
    if (k == "eu_roadsign") return "t1_0012_7561fa087fd0";
    if (k == "eu_streetlight") return "t1_0013_56f0c63ed190";
    if (k == "eu_hydrant") return "t1_0018_63c699cd84b0";
    return k;
}

static bool _try_materialize_native_profile_on_demand(const String &p_cache_dir, const String &p_profile_id) {
    static HashSet<String> attempted_failed;
    const String attempt_key = p_cache_dir + "|" + p_profile_id;
    if (attempted_failed.has(attempt_key)) {
        return false;
    }
    if (!p_profile_id.begins_with("t1_") || !FileAccess::exists(p_cache_dir.path_join("NATIVE_GAME_CATALOG_V1.json"))) {
        return false;
    }
    const String python = OS::get_singleton()->get_environment("EDF6_AUTHORING_SUITE_PYTHON").strip_edges();
    const String backend = OS::get_singleton()->get_environment("EDF6_AUTHORING_SUITE_BACKEND").strip_edges();
    const String game_dir = OS::get_singleton()->get_environment("EDF6_GAME_DIR").strip_edges();
    const String script = backend.path_join("edf6_map_tools/Backend/Backends/native_reuse_v2/native_game_catalog.py");
    if (python.is_empty() || backend.is_empty() || game_dir.is_empty() || !FileAccess::exists(python) || !FileAccess::exists(script)) {
        return false;
    }
    List<String> args;
    args.push_back(script);
    args.push_back("ensure-profile");
    args.push_back("--game-dir");
    args.push_back(game_dir);
    args.push_back("--cache-dir");
    args.push_back(p_cache_dir);
    args.push_back("--profile-id");
    args.push_back(p_profile_id);
    String output;
    int exit_code = -1;
    const Error err = EDF6ToolLog::execute(python, args, &output, &exit_code, true);
    if (err != OK || exit_code != 0) {
        attempted_failed.insert(attempt_key);
        return false;
    }
    return true;
}

static Ref<ArrayMesh> _native_mesh_for_profile(const String &p_profile_key) {
    const String cache_dir = OS::get_singleton()->get_environment("EDF6_AUTHORING_SUITE_NATIVE_CACHE_V2").strip_edges();
    if (cache_dir.is_empty()) {
        return Ref<ArrayMesh>();
    }
    const String key = p_profile_key.strip_edges().to_lower();
    const String cache_key = cache_dir + "|" + key;
    if (native_mesh_preview_cache.has(cache_key)) {
        return native_mesh_preview_cache[cache_key];
    }
    const String pid = _resolve_native_profile_id(key);
    const String manifest_path = cache_dir.path_join("NATIVE_PROP_CACHE_V2.json");
    const String rab_path = cache_dir.path_join("native_resources.rab");
    if (!FileAccess::exists(manifest_path) || !FileAccess::exists(rab_path)) {
        if (!_try_materialize_native_profile_on_demand(cache_dir, pid) || !FileAccess::exists(manifest_path) || !FileAccess::exists(rab_path)) {
            WARN_PRINT(vformat("EDF6 native preview: missing NativeCacheV2 manifest or RAB at %s", cache_dir));
            native_mesh_preview_cache[cache_key] = Ref<ArrayMesh>();
            return Ref<ArrayMesh>();
        }
    }
    auto load_manifest_dict = [&]() -> Dictionary {
        Ref<JSON> json;
        json.instantiate();
        if (json->parse(FileAccess::get_file_as_string(manifest_path)) != OK || json->get_data().get_type() != Variant::DICTIONARY) {
            return Dictionary();
        }
        return json->get_data();
    };
    Dictionary root = load_manifest_dict();
    if (root.is_empty()) {
        WARN_PRINT("EDF6 native preview: failed to parse NATIVE_PROP_CACHE_V2.json");
        native_mesh_preview_cache[cache_key] = Ref<ArrayMesh>();
        return Ref<ArrayMesh>();
    }
    Dictionary profiles = root.get("profiles", Dictionary());
    if (!profiles.has(pid)) {
        if (_try_materialize_native_profile_on_demand(cache_dir, pid)) {
            root = load_manifest_dict();
            profiles = root.get("profiles", Dictionary());
        }
    }
    if (!profiles.has(pid)) {
        WARN_PRINT(vformat("EDF6 native preview: profile '%s' (%s) not found in NATIVE_PROP_CACHE_V2.json", key, pid));
        native_mesh_preview_cache[cache_key] = Ref<ArrayMesh>();
        return Ref<ArrayMesh>();
    }
    Dictionary prof = profiles[pid];
    Vector<String> mdb_names;
    HashSet<String> seen_mdbs;
    Array slots = prof.get("slots", Array());
    for (int si = 0; si < slots.size(); si++) {
        if (slots[si].get_type() != Variant::DICTIONARY) continue;
        Dictionary slot = slots[si];
        Dictionary s_strs = slot.get("strings", Dictionary());
        Dictionary mdb_rec = s_strs.get("mdb", Dictionary());
        String smdb = String(mdb_rec.get("full", "")).strip_edges();
        if (!smdb.is_empty() && !seen_mdbs.has(smdb.to_lower())) {
            seen_mdbs.insert(smdb.to_lower());
            mdb_names.push_back(smdb);
        }
    }
    if (mdb_names.is_empty()) {
        Dictionary t1 = prof.get("t1", Dictionary());
        Dictionary strs = t1.get("strings", Dictionary());
        String model_name = String(strs.get("model", "")).strip_edges();
        const String low = model_name.to_lower();
        if (low.ends_with(".mdx") || low.ends_with(".trb")) {
            model_name = model_name.substr(0, model_name.length() - 4) + ".mdb";
        }
        if (!model_name.is_empty()) {
            mdb_names.push_back(model_name);
        }
    }
    if (mdb_names.is_empty()) {
        WARN_PRINT(vformat("EDF6 native preview: profile '%s' has empty model name", key));
        native_mesh_preview_cache[cache_key] = Ref<ArrayMesh>();
        return Ref<ArrayMesh>();
    }
    if (mdb_names.size() == 1) {
        Ref<EDF6NativeModelPreview> prev = EDF6NativeModelPreview::load_model_from_rab(rab_path, mdb_names[0]);
        if ((prev.is_null() || !prev->is_valid() || prev->get_mesh().is_null()) && mdb_names[0].to_lower().ends_with("_dai.mdb")) {
            const String fallback_mdb = mdb_names[0].substr(0, mdb_names[0].length() - 8) + ".mdb";
            Ref<EDF6NativeModelPreview> fb = EDF6NativeModelPreview::load_model_from_rab(rab_path, fallback_mdb);
            if (fb.is_valid() && fb->is_valid() && fb->get_mesh().is_valid()) {
                prev = fb;
            }
        }
        if (prev.is_null() || !prev->is_valid() || prev->get_mesh().is_null()) {
            const String err = prev.is_valid() ? prev->get_error() : String("null preview");
            WARN_PRINT(vformat("EDF6 native preview: failed to load '%s' from %s: %s", mdb_names[0], rab_path, err));
            native_mesh_preview_cache[cache_key] = Ref<ArrayMesh>();
            return Ref<ArrayMesh>();
        }
        Ref<ArrayMesh> mesh = prev->get_mesh();
        native_mesh_preview_cache[cache_key] = mesh;
        return mesh;
    }
    Ref<ArrayMesh> combined;
    combined.instantiate();
    for (int mi = 0; mi < mdb_names.size(); mi++) {
        Ref<EDF6NativeModelPreview> prev = EDF6NativeModelPreview::load_model_from_rab(rab_path, mdb_names[mi]);
        if (prev.is_null() || !prev->is_valid() || prev->get_mesh().is_null()) continue;
        Ref<ArrayMesh> part = prev->get_mesh();
        for (int sf = 0; sf < part->get_surface_count(); sf++) {
            const int dst_sf = combined->get_surface_count();
            combined->add_surface_from_arrays(part->surface_get_primitive_type(sf), part->surface_get_arrays(sf));
            combined->surface_set_material(dst_sf, part->surface_get_material(sf));
        }
    }
    if (combined->get_surface_count() == 0) {
        WARN_PRINT(vformat("EDF6 native preview: multi-slot profile '%s' produced 0 renderable surfaces", key));
        native_mesh_preview_cache[cache_key] = Ref<ArrayMesh>();
        return Ref<ArrayMesh>();
    }
    native_mesh_preview_cache[cache_key] = combined;
    return combined;
}

static Ref<Material> _preview_material_for_asset(EDF6MapAssetDefinition *p_asset, const String &p_map_dir, const Ref<Material> &p_fallback) {
    if (!p_asset) {
        return p_fallback;
    }
    const bool is_water = p_asset->is_water_surface_r51();
    const bool is_fmep = p_asset->is_experimental_fmep();
    const String mode = p_asset->get_material_mode();
    const String tex_src = is_water ? p_asset->get_water_bubble_source() : (is_fmep ? p_asset->get_fmep_color_array() : p_asset->get_albedo_path());
    const String norm_src = is_water ? p_asset->get_water_normal_source() : (is_fmep ? p_asset->get_fmep_normal_array() : p_asset->get_normal_path());
    const String key = String(is_water ? "W|" : is_fmep ? "F|" : ("S|" + mode + "|")) + _preview_resource_path(tex_src, p_map_dir) + "|" + _preview_resource_path(norm_src, p_map_dir);
    const String resolved_tex = _preview_resource_path(tex_src, p_map_dir);
    const String resolved_norm = _preview_resource_path(norm_src, p_map_dir);
    if (preview_material_cache.has(key)) {
        return preview_material_cache[key];
    }
    if (is_water) {
        Ref<ImageTexture> water_albedo = _load_preview_texture_2d(resolved_tex);
        Ref<ImageTexture> water_norm = _load_preview_texture_2d(resolved_norm);
        const String water_code = EDF6PackagedShaders::get_shader_source("edf6_water.gdshader");
        if (!water_code.is_empty() && (water_norm.is_valid() || water_albedo.is_valid())) {
            Ref<Shader> shader;
            shader.instantiate();
            shader->set_code(water_code);
            Ref<ShaderMaterial> wmat;
            wmat.instantiate();
            wmat->set_shader(shader);
            Ref<ImageTexture> norm_bind = water_norm.is_valid() ? water_norm : water_albedo;
            Ref<ImageTexture> alb_bind = water_albedo.is_valid() ? water_albedo : water_norm;
            wmat->set_shader_parameter(StringName("u_albedo_tex"), alb_bind);
            wmat->set_shader_parameter(StringName("u_normal_tex"), norm_bind);
            wmat->set_shader_parameter(StringName("u_water_normal2_tex"), norm_bind);
            wmat->set_shader_parameter(StringName("u_water_normal3_tex"), norm_bind);
            wmat->set_shader_parameter(StringName("u_opacity"), 0.72f);
            preview_material_cache[key] = wmat;
            return wmat;
        }
    }
    Ref<StandardMaterial3D> mat;
    mat.instantiate();
    mat->set_shading_mode(BaseMaterial3D::SHADING_MODE_PER_PIXEL);
    if (is_water) {
        mat->set_albedo(Color(0.20f, 0.56f, 0.84f, 0.72f));
        mat->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA);
        mat->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
        mat->set_roughness(0.15f);
    } else if (is_fmep) {
        mat->set_albedo(Color(0.42f, 0.52f, 0.34f, 1.0f));
        mat->set_roughness(0.85f);
    } else if (mode == "pbr_alpha_cutout_v1") {
        mat->set_albedo(Color(1.0f, 1.0f, 1.0f, 1.0f));
        mat->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA_SCISSOR);
        mat->set_alpha_scissor_threshold(0.5f);
        mat->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
        mat->set_roughness(0.8f);
    } else if (mode == "pbr_alpha_blend_v1") {
        mat->set_albedo(Color(1.0f, 1.0f, 1.0f, 0.85f));
        mat->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA);
        mat->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
        mat->set_roughness(0.75f);
    } else if (mode == "glass_v1") {
        mat->set_albedo(Color(0.78f, 0.90f, 0.96f, 0.45f));
        mat->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA);
        mat->set_roughness(0.10f);
    } else if (mode == "pbr_emissive_v1") {
        mat->set_albedo(Color(1.0f, 1.0f, 1.0f, 1.0f));
        mat->set_feature(BaseMaterial3D::FEATURE_EMISSION, true);
        mat->set_emission(Color(1.0f, 1.0f, 1.0f));
        mat->set_emission_energy_multiplier(2.0f);
        mat->set_roughness(0.8f);
    } else {
        mat->set_albedo(Color(1.0f, 1.0f, 1.0f, 1.0f));
        mat->set_roughness(0.8f);
    }
    Ref<ImageTexture> alb_tex = _load_preview_texture_2d(resolved_tex);
    Ref<ImageTexture> norm_tex = _load_preview_texture_2d(resolved_norm);
    if (alb_tex.is_valid()) {
        mat->set_texture(BaseMaterial3D::TEXTURE_ALBEDO, alb_tex);
        if (mode == "pbr_emissive_v1") {
            mat->set_texture(BaseMaterial3D::TEXTURE_EMISSION, alb_tex);
        }
        if (is_fmep) {
            mat->set_albedo(Color(1.0f, 1.0f, 1.0f, 1.0f));
            mat->set("uv1_triplanar", true);
            mat->set("uv1_world_triplanar", true);
            mat->set("uv1_scale", Vector3(0.08f, 0.08f, 0.08f));
        }
    } else if (!is_water && !is_fmep && mode != "glass_v1" && mode != "pbr_alpha_blend_v1" && mode != "pbr_emissive_v1") {
        return p_fallback;
    }
    if (norm_tex.is_valid() && !is_water) {
        mat->set("normal_enabled", true);
        mat->set("normal_texture", norm_tex);
    }
    preview_material_cache[key] = mat;
    return mat;
}

static EDF6MissionRoutePoint3D *_next_linear_route_point(EDF6MissionRoute3D *p_route, EDF6MissionRoutePoint3D *p_point) {
    if (!p_route || !p_point) {
        return nullptr;
    }
    bool found = false;
    for (int i = 0; i < p_route->get_child_count(); i++) {
        EDF6MissionRoutePoint3D *candidate = Object::cast_to<EDF6MissionRoutePoint3D>(p_route->get_child(i));
        if (!candidate) {
            continue;
        }
        if (found) {
            return candidate;
        }
        if (candidate == p_point) {
            found = true;
        }
    }
    return nullptr;
}

static EDF6MissionRoutePoint3D *_route_point_by_id(EDF6MissionRoute3D *p_route, const String &p_id) {
    if (!p_route || p_id.is_empty()) {
        return nullptr;
    }
    EDF6MissionRoutePoint3D *match = nullptr;
    for (int i = 0; i < p_route->get_child_count(); i++) {
        EDF6MissionRoutePoint3D *candidate = Object::cast_to<EDF6MissionRoutePoint3D>(p_route->get_child(i));
        if (!candidate || candidate->get_point_id() != p_id) {
            continue;
        }
        if (match) {
            return nullptr; // ambiguous IDs stay fail-closed.
        }
        match = candidate;
    }
    return match;
}

} // namespace

static EDF6MissionSemanticGizmoPlugin *semantic_gizmo_singleton = nullptr;

EDF6MissionSemanticGizmoPlugin *EDF6MissionSemanticGizmoPlugin::get_singleton() {
    return semantic_gizmo_singleton;
}

EDF6MissionSemanticGizmoPlugin::EDF6MissionSemanticGizmoPlugin() {
    semantic_gizmo_singleton = this;
    create_handle_material("grass_outline_handles", true);
    spawn_material = _make_material(Color(0.35f, 1.0f, 0.45f));
    route_material = _make_material(Color(0.20f, 0.85f, 1.0f));
    area_material = _make_material(Color(1.0f, 0.82f, 0.25f));
    map_ref_material = _make_material(Color(0.78f, 0.45f, 1.0f));
    generator_material = _make_material(Color(1.0f, 0.55f, 0.20f));
    map_terrain_material = _make_material(Color(0.35f, 0.85f, 0.35f));
    grass_disabled_material = _make_material(Color(0.38f, 0.46f, 0.38f, 0.72f));
    map_static_material = _make_material(Color(0.45f, 0.72f, 1.0f));
    map_native_material = _make_material(Color(1.0f, 0.72f, 0.28f));
    map_preview_material.instantiate();
    map_preview_material->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
    map_preview_material->set_albedo(Color(0.66f, 0.71f, 0.76f));
    collision_preview_material.instantiate();
    collision_preview_material->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
    collision_preview_material->set_shading_mode(BaseMaterial3D::SHADING_MODE_UNSHADED);
    collision_preview_material->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA);
    collision_preview_material->set_albedo(Color(1.0f, 0.36f, 0.08f, 0.62f));
    map_bounds_material = _make_material(Color(0.70f, 0.70f, 0.70f));
    navmesh_preview_material = _make_material(Color(0.18f, 0.78f, 1.0f));
    scatter_preview_material = _make_material(Color(0.95f, 0.66f, 0.22f));
}

EDF6MissionSemanticGizmoPlugin::~EDF6MissionSemanticGizmoPlugin() {
    if (semantic_gizmo_singleton == this) semantic_gizmo_singleton = nullptr;
    preview_material_cache.clear();
    native_mesh_preview_cache.clear();
}

String EDF6MissionSemanticGizmoPlugin::get_handle_name(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary) const {
    const EDF6MapGrassRegion *region = p_gizmo ? Object::cast_to<EDF6MapGrassRegion>(p_gizmo->get_node_3d()) : nullptr;
    if (!region || p_id < 0) {
        return String();
    }
    if (p_secondary) {
        if (p_id >= region->get_outline().size() || region->get_outline().size() <= 3) return String();
        return vformat("Delete grass outline vertex %d (Shift-click)", p_id + 1);
    }
    if (p_id >= EDF6_GRASS_INSERT_HANDLE_BASE) {
        const int edge = p_id - EDF6_GRASS_INSERT_HANDLE_BASE;
        if (edge >= region->get_outline().size()) return String();
        return vformat("Insert grass outline vertex after %d", edge + 1);
    }
    if (p_id >= region->get_outline().size()) return String();
    return vformat("Grass outline vertex %d", p_id + 1);
}

Variant EDF6MissionSemanticGizmoPlugin::get_handle_value(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary) const {
    const EDF6MapGrassRegion *region = p_gizmo ? Object::cast_to<EDF6MapGrassRegion>(p_gizmo->get_node_3d()) : nullptr;
    if (!region || p_id < 0 || (p_secondary && (p_id >= region->get_outline().size() || region->get_outline().size() <= 3)) || (!p_secondary && p_id < EDF6_GRASS_INSERT_HANDLE_BASE && p_id >= region->get_outline().size()) || (!p_secondary && p_id >= EDF6_GRASS_INSERT_HANDLE_BASE && p_id - EDF6_GRASS_INSERT_HANDLE_BASE >= region->get_outline().size())) {
        return Variant();
    }
    // Retain the full outline for the undo record while the indexed handle is dragged.
    return region->get_outline();
}

void EDF6MissionSemanticGizmoPlugin::begin_handle_action(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary) {
    EDF6MapGrassRegion *region = p_gizmo ? Object::cast_to<EDF6MapGrassRegion>(p_gizmo->get_node_3d()) : nullptr;
    if (!region) return;
    grass_edit_region_id = region->get_instance_id();
    grass_edit_restore = region->get_outline();
}

void EDF6MissionSemanticGizmoPlugin::set_handle(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary, Camera3D *p_camera, const Point2 &p_point) {
    EDF6MapGrassRegion *region = p_gizmo ? Object::cast_to<EDF6MapGrassRegion>(p_gizmo->get_node_3d()) : nullptr;
    if (!region || !p_camera || p_secondary) {
        return;
    }
    const bool inserting = p_id >= EDF6_GRASS_INSERT_HANDLE_BASE;
    const int index = inserting ? p_id - EDF6_GRASS_INSERT_HANDLE_BASE : p_id;
    const PackedVector3Array original = inserting && grass_edit_region_id == region->get_instance_id() ? grass_edit_restore : region->get_outline();
    if (index < 0 || index >= original.size() || original.size() > EDF6_GRASS_OUTLINE_HANDLE_LIMIT || (inserting && grass_edit_region_id != region->get_instance_id())) {
        return;
    }

    const Transform3D inverse = region->get_global_transform().affine_inverse();
    const Vector3 world_origin = p_camera->project_ray_origin(p_point);
    const Vector3 world_direction = p_camera->project_ray_normal(p_point);
    const Vector3 ray_origin = inverse.xform(world_origin);
    const Vector3 ray_direction = inverse.xform(world_origin + world_direction) - ray_origin;
    if (Math::abs(ray_direction.y) < 0.00001f) {
        return;
    }

    const Vector3 old_point = inserting ? (original[index] + original[(index + 1) % original.size()]) * 0.5f : original[index];
    const float distance = (old_point.y - ray_origin.y) / ray_direction.y;
    if (!Math::is_finite(distance) || distance < 0.0f) {
        return;
    }
    Vector3 point = ray_origin + ray_direction * distance;
    point.y = old_point.y;
    PackedVector3Array outline = original;
    if (inserting) outline.insert(index + 1, point);
    else outline.set(index, point);
    region->set_outline(outline);
}

void EDF6MissionSemanticGizmoPlugin::commit_handle(const EditorNode3DGizmo *p_gizmo, int p_id, bool p_secondary, const Variant &p_restore, bool p_cancel) {
    EDF6MapGrassRegion *region = p_gizmo ? Object::cast_to<EDF6MapGrassRegion>(p_gizmo->get_node_3d()) : nullptr;
    if (!region || p_id < 0) {
        return;
    }
    const PackedVector3Array restore = p_restore;
    const bool inserting = !p_secondary && p_id >= EDF6_GRASS_INSERT_HANDLE_BASE;
    const int index = inserting ? p_id - EDF6_GRASS_INSERT_HANDLE_BASE : p_id;
    if (restore.size() > EDF6_GRASS_OUTLINE_HANDLE_LIMIT || index >= restore.size()) {
        return;
    }
    if (p_cancel) {
        region->set_outline(restore);
        grass_edit_region_id = ObjectID();
        grass_edit_restore.clear();
        return;
    }
    EditorUndoRedoManager *undo_redo = EditorUndoRedoManager::get_singleton();
    if (!undo_redo) return;
    PackedVector3Array current = region->get_outline();
    if (p_secondary) {
        if (restore.size() <= 3 || p_id >= restore.size()) return;
        PackedVector3Array deleted = restore;
        deleted.remove_at(p_id);
        region->set_outline(deleted);
        current = deleted;
    }
    if (inserting && current == restore && restore.size() < EDF6_GRASS_OUTLINE_HANDLE_LIMIT) {
        // A click commits the handle without calling set_handle for a drag.
        current.insert(index + 1, (restore[index] + restore[(index + 1) % restore.size()]) * 0.5f);
    }
    if (current == restore) {
        grass_edit_region_id = ObjectID();
        grass_edit_restore.clear();
        return;
    }
    if ((inserting && current.size() != restore.size() + 1) || (!inserting && !p_secondary && current.size() != restore.size())) return;
    undo_redo->create_action(p_secondary ? TTR("Delete Grass Outline Vertex") : (inserting ? TTR("Insert Grass Outline Vertex") : TTR("Move Grass Outline Vertex")));
    undo_redo->add_do_method(region, "set_outline", current);
    undo_redo->add_undo_method(region, "set_outline", restore);
    undo_redo->commit_action();
    grass_edit_region_id = ObjectID();
    grass_edit_restore.clear();
}

static String _unit_key(const String &p_value) {
    return p_value.strip_edges().replace("\\", "/").to_lower().trim_prefix("app:/").trim_prefix("/");
}

void EDF6MissionSemanticGizmoPlugin::set_unit_preview_bundle(const EDF6BundleProject::Project &p_bundle, const String &p_game_dir) {
    unit_preview_bundle = p_bundle;
    const String folder = p_game_dir.is_empty() ? EDF6Folders::get(EDF6Folders::GAME) : p_game_dir;
    if (unit_game_dir != folder || !unit_cpk.valid || !FileAccess::exists(unit_cpk.source_path)) {
        unit_entries.clear();
        unit_cpk = EDF6CpkCore::Index();
        unit_game_dir = folder;
    }
    unit_preview_cache.clear();
    unit_models.clear();
}

EDF6MissionSemanticGizmoPlugin::UnitPreview EDF6MissionSemanticGizmoPlugin::_load_unit_preview(const String &p_resource, const String &p_hint) {
    const String key = _unit_key(p_resource);
    if (!key.begins_with("object/") || !key.ends_with(".sgo")) return { {}, "No object SGO selected." };
    bool custom = !p_hint.is_empty();
    for (const auto &asset : unit_preview_bundle.assets) {
        if (_unit_key(asset.runtime_path) == key) custom = true;
    }
    Dictionary sources;
    String description, id;
    if (custom) {
        sources = EDF6BundleProject::native_unit_preview_sources(unit_preview_bundle, p_resource, p_hint);
        if (sources.is_empty()) return { {}, "No unique Bundle model. Check Preview Model Path." };
        description = "Bundle: " + String(sources.get("model_runtime", key));
    } else {
        if (unit_game_dir.is_empty()) unit_game_dir = EDF6Folders::get(EDF6Folders::GAME);
        if (unit_game_dir.is_empty()) return { {}, "Choose the EDF6 installation first." };
        if (unit_cpk.source_path.is_empty()) {
            const String path = unit_game_dir.path_join("Root.cpk");
            unit_cpk = EDF6CpkCore::index_file(path);
            unit_cpk.source_path = path;
            if (unit_cpk.valid) {
                for (int i = 0; i < unit_cpk.entries.size(); i++) {
                    const String item_path = _unit_key(unit_cpk.entries[i].virtual_path);
                    if (!item_path.begins_with("object/") || !(item_path.ends_with(".sgo") || item_path.ends_with(".mrab"))) continue;
                    if (unit_entries.has(item_path)) unit_entries[item_path] = -1;
                    else unit_entries.insert(item_path, i);
                }
            }
        }
        if (!unit_cpk.valid) return { {}, "Cannot index Root.cpk." };
        const int *sgo = unit_entries.getptr(key);
        if (!sgo || *sgo < 0) return { {}, "Missing or ambiguous object in Root.cpk." };
        if (unit_cpk.entries[*sgo].extracted_size > 16 * 1024 * 1024) return { {}, "Unit definition exceeds preview limit." };
        const auto definition = EDF6CpkCore::read_entry(unit_cpk, *sgo);
        if (!definition.valid) return { {}, definition.error };
        const auto match = EDF6UnitPreview::resolve(definition.data.ptr(), definition.data.size());
        const String archive = _unit_key(String::utf8(match.archive.c_str()));
        const String entry = String::utf8(match.entry.c_str());
        if (!archive.ends_with(".mrab") || !entry.to_lower().ends_with(".mdb") || entry.get_file() != entry)
            return { {}, "No supported model tuple in this SGO." };
        const int *rab = unit_entries.getptr(archive);
        if (!rab || *rab < 0) return { {}, "Missing or ambiguous archive: " + archive };
        id = archive + "#" + entry.to_lower();
        description = entry + (match.body_only ? " (body only)" : "") + " | " + archive;
        if (const auto *loaded = unit_models.getptr(id)) return { *loaded, description };
        if (unit_cpk.entries[*rab].extracted_size > 384 * 1024 * 1024) return { {}, "Model archive exceeds preview limit." };
        const auto bytes = EDF6CpkCore::read_entry(unit_cpk, *rab);
        if (!bytes.valid) return { {}, bytes.error };
        sources["archive_bytes"] = bytes.data;
        sources["rab_entry"] = entry;
    }
    const auto model = EDF6NativeModelPreview::load_unit_model(sources);
    if (!model->is_valid() || model->get_mesh().is_null())
        return { {}, "Cannot decode " + description + " " + model->get_error() };
    if (!id.is_empty()) unit_models.insert(id, model->get_mesh());
    return { model->get_mesh(), description };
}

Ref<ArrayMesh> EDF6MissionSemanticGizmoPlugin::unit_mesh(const String &p_resource, const String &p_hint, String &r_description) {
    const String key = _unit_key(p_resource) + "\n" + p_hint.to_lower();
    if (!unit_preview_cache.has(key)) {
        if (unit_preview_cache.size() >= 128 || unit_models.size() >= 32) {
            unit_preview_cache.clear();
            unit_models.clear();
        }
        unit_preview_cache.insert(key, _load_unit_preview(p_resource, p_hint));
    }
    r_description = unit_preview_cache[key].description;
    return unit_preview_cache[key].mesh;
}

void EDF6MissionSemanticGizmoPlugin::clear_mesh_preview_cache() {
    unit_preview_cache.clear();
    unit_models.clear();
    unit_entries.clear();
    unit_cpk = EDF6CpkCore::Index();
    mesh_preview_cache.clear();
    preview_material_cache.clear();
    native_mesh_preview_cache.clear();
}

bool EDF6MissionSemanticGizmoPlugin::raycast_map_surface(EDF6MapProject3D *p_map_root, const Vector3 &p_origin, const Vector3 &p_direction, EDF6MapSurfaceQuery::Hit &r_hit) const {
    if (!p_map_root || !p_origin.is_finite() || !p_direction.is_finite() || p_direction.length_squared() < 1e-12f) {
        return false;
    }
    bool found = false;
    EDF6MapSurfaceQuery::Hit nearest;
    nearest.distance = std::numeric_limits<real_t>::infinity();
    Vector<Node *> pending;
    pending.push_back(p_map_root);
    while (!pending.is_empty()) {
        Node *node = pending[pending.size() - 1];
        pending.resize(pending.size() - 1);
        if (!node) continue;
        if (node != p_map_root && Object::cast_to<EDF6MapProject3D>(node)) continue;
        for (int child = 0; child < node->get_child_count(); child++) pending.push_back(node->get_child(child));

        EDF6MapObject3D *placement = Object::cast_to<EDF6MapObject3D>(node);
        if (!placement) continue;
        const String kind = placement->get_object_kind();
        if (kind == "authored_terrain_box" || kind == "authored_static_box") {
            const Vector<Face3> box_faces = _unit_box_faces();
            EDF6MapSurfaceQuery::Hit candidate;
            if (EDF6MapSurfaceQuery::raycast_faces(box_faces, AABB(Vector3(-0.5f, -0.5f, -0.5f), Vector3(1.0f, 1.0f, 1.0f)), placement->get_global_transform(), p_origin, p_direction, candidate) && candidate.distance < nearest.distance) {
                nearest = candidate;
                found = true;
            }
            continue;
        }
        if (kind != "authored_terrain_mesh" && kind != "authored_static_mesh") continue;
        EDF6MapAssetDefinition *asset = _find_direct_asset(placement);
        if (!asset) continue;
        const String path = _preview_resource_path(asset->get_source_mesh_path(), preview_map_dir);
        MeshPreviewEntry preview;
        if (path.is_empty() || !_load_mesh_preview(path, preview) || preview.mesh.is_null()) continue;

        const Vector<Face3> faces = preview.mesh->get_faces();
        if (faces.is_empty() || faces.size() > 500000) continue;
        const Vector3 offset = _preview_bake_offset(preview.bounds, *asset, placement->get_global_transform());
        AABB local_bounds = preview.bounds;
        const Transform3D world = placement->get_global_transform() * Transform3D(Basis(), offset);
        EDF6MapSurfaceQuery::Hit candidate;
        if (EDF6MapSurfaceQuery::raycast_faces(faces, local_bounds, world, p_origin, p_direction, candidate) && candidate.distance < nearest.distance) {
            nearest = candidate;
            found = true;
        }
    }
    if (found) r_hit = nearest;
    return found;
}

String EDF6MissionSemanticGizmoPlugin::get_gizmo_name() const {
    return "EDF6 Authoring Semantics";
}

bool EDF6MissionSemanticGizmoPlugin::has_gizmo(Node3D *p_node) {
    // NAT-09.3: imported placements use the stock Godot Node3D gizmo.
    // Drawing the authored native_prop box/arrow here would be a second proxy.
    if (EDF6MapObject3D *placement = Object::cast_to<EDF6MapObject3D>(p_node)) {
        if (placement->get_object_kind() == "native_imported_v1") return false;
    }
    if (EDF6MapProject3D *project = Object::cast_to<EDF6MapProject3D>(p_node)) {
        if (!project->get_native_source_bindings_path().is_empty()) return false;
    }
    return Object::cast_to<EDF6MapProject3D>(p_node) ||
            Object::cast_to<EDF6MapObject3D>(p_node) ||
            Object::cast_to<EDF6MapGrassRegion>(p_node) ||
            Object::cast_to<EDF6MapStaticScatter>(p_node) ||
            Object::cast_to<EDF6MapBuildingStack>(p_node) ||
            Object::cast_to<EDF6MissionPlayerStart3D>(p_node) ||
            Object::cast_to<EDF6MissionEntity3D>(p_node) ||
            Object::cast_to<EDF6MissionRoutePoint3D>(p_node) ||
            Object::cast_to<EDF6MissionArea3D>(p_node) ||
            Object::cast_to<EDF6MissionRMPASpawnPoint3D>(p_node) ||
            Object::cast_to<EDF6MissionMapObjectReference3D>(p_node);
}

void EDF6MissionSemanticGizmoPlugin::redraw(EditorNode3DGizmo *p_gizmo) {
    if (!p_gizmo) {
        return;
    }
    p_gizmo->clear();
    Node3D *node = p_gizmo->get_node_3d();
    if (!node) {
        return;
    }
    const bool map_authoring_node = Object::cast_to<EDF6MapProject3D>(node) || Object::cast_to<EDF6MapObject3D>(node) || Object::cast_to<EDF6MapGrassRegion>(node) || Object::cast_to<EDF6MapStaticScatter>(node) || Object::cast_to<EDF6MapBuildingStack>(node);
    if (EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(node)) {
        const String resource = entity->get_resource_path();
        const String hint = entity->get_preview_model_path();
        String description;
        const Ref<ArrayMesh> mesh = unit_mesh(resource, hint, description);
        if (mesh.is_valid()) {
            p_gizmo->add_mesh(mesh);
            if (entity->get_entity_type() == "friend_squad" && !entity->get_secondary_resource_path().is_empty()) {
                const Ref<ArrayMesh> follower = unit_mesh(entity->get_secondary_resource_path(), String(), description);
                if (follower.is_valid()) {
                    // One representative follower; actual formation is owned by the game.
                    const float gap = MAX(1.5f, (mesh->get_aabb().size.x + follower->get_aabb().size.x) * 0.6f);
                    p_gizmo->add_mesh(follower, Ref<Material>(), Transform3D(Basis(), Vector3(gap, 0, 0.7f)));
                }
            }
            // Bound picking cost for skeletal assets with many triangles.
            const AABB bounds = mesh->get_aabb();
            Vector<Vector3> pick;
            _add_box_at(pick, bounds.get_center(), bounds.size);
            p_gizmo->add_collision_segments(pick);
        } else if (!p_gizmo->is_selected()) {
            Vector<Vector3> marker;
            _add_cross(marker, Vector3(), 0.9f);
            p_gizmo->add_lines(marker, spawn_material);
            p_gizmo->add_collision_segments(marker);
        }
    }
    if (!p_gizmo->is_selected() && !map_authoring_node) {
        return; // Mission semantics stay selection-only; map source geometry remains visible as level-authoring wireframes.
    }

    Vector<Vector3> lines;
    Ref<Material> material = spawn_material;
    bool add_collision = true;

    if (EDF6MapBuildingStack *stack = Object::cast_to<EDF6MapBuildingStack>(node)) {
        const PackedFloat32Array offsets = stack->get_preview_module_offsets_y();
        if (offsets.is_empty()) return;
        material = generator_material;
        bool have_previous = false;
        Vector3 previous;
        for (int i = 0; i < offsets.size(); i++) {
            const float y = offsets[i];
            if (!Math::is_finite(y)) continue;
            const Vector3 center(0, y, 0);
            // Compact floor ticks and rings communicate the planner's derived
            // elevations without inventing a footprint for unknown modules.
            const int ring_start = lines.size();
            _add_circle_xz(lines, 0.48f, 16);
            for (int j = ring_start; j < lines.size(); j++) lines.write[j].y += y;
            _add_cross(lines, center, 0.30f);
            if (have_previous) _add_segment(lines, previous, center);
            previous = center;
            have_previous = true;
        }
        add_collision = false;
    } else if (EDF6MapStaticScatter *scatter = Object::cast_to<EDF6MapStaticScatter>(node)) {
        const PackedVector3Array preview_points = scatter->get_preview_points();
        Vector<Vector3> scatter_preview_lines;
        const int preview_count = MIN(preview_points.size(), 100000);
        for (int i = 0; i < preview_count; i++) {
            if (preview_points[i].is_finite()) _add_cross(scatter_preview_lines, preview_points[i], 0.22f);
        }
        if (!scatter_preview_lines.is_empty()) p_gizmo->add_lines(scatter_preview_lines, scatter_preview_material, false);

        if (scatter->is_limit_to_bounds()) {
            const Vector2 min_xz = scatter->get_bounds_min_xz();
            const Vector2 max_xz = scatter->get_bounds_max_xz();
            if (min_xz.is_finite() && max_xz.is_finite() && min_xz.x < max_xz.x && min_xz.y < max_xz.y) {
                const Vector3 corners[] = {
                    Vector3(min_xz.x, 0, min_xz.y),
                    Vector3(max_xz.x, 0, min_xz.y),
                    Vector3(max_xz.x, 0, max_xz.y),
                    Vector3(min_xz.x, 0, max_xz.y),
                };
                material = generator_material;
                for (int i = 0; i < 4; i++) _add_segment(lines, corners[i], corners[(i + 1) % 4]);
            }
        }
        add_collision = false;
    } else if (EDF6MapGrassRegion *region = Object::cast_to<EDF6MapGrassRegion>(node)) {
        material = region->is_enabled() ? map_terrain_material : grass_disabled_material;
        const PackedVector3Array outline = region->get_outline();
        Vector<Vector3> handles;
        Vector<int> handle_ids;
        Vector<Vector3> insert_handles;
        Vector<int> insert_handle_ids;
        Vector<Vector3> delete_handles;
        Vector<int> delete_handle_ids;
        const bool editable_outline = outline.size() >= 3 && outline.size() <= EDF6_GRASS_OUTLINE_HANDLE_LIMIT;
        Vector3 centroid;
        int valid_pts = 0;
        for (int i = 0; i < outline.size(); i++) {
            if (!outline[i].is_finite()) continue;
            centroid += outline[i];
            valid_pts++;
        }
        if (valid_pts > 0) centroid /= (float)valid_pts;
        for (int i = 0; i < outline.size(); i++) {
            if (!outline[i].is_finite() || !outline[(i + 1) % outline.size()].is_finite()) {
                continue;
            }
            const Vector3 a = outline[i];
            const Vector3 b = outline[(i + 1) % outline.size()];
            _add_segment(lines, a, b);
            const Vector3 mid = (a + b) * 0.5f;
            _add_segment(lines, a, a + Vector3(0.0f, 0.75f, 0.0f));
            _add_segment(lines, mid, mid + Vector3(0.0f, 0.65f, 0.0f));
            if (editable_outline) {
                handles.push_back(outline[i]);
                handle_ids.push_back(i);
                insert_handles.push_back(mid);
                insert_handle_ids.push_back(EDF6_GRASS_INSERT_HANDLE_BASE + i);
                if (outline.size() > 3) {
                    delete_handles.push_back(outline[i]);
                    delete_handle_ids.push_back(i);
                }
            }
        }
        if (valid_pts >= 3) {
            _add_segment(lines, centroid, centroid + Vector3(0.0f, 1.15f, 0.0f));
            PackedVector3Array fill_verts;
            for (int i = 0; i < outline.size(); i++) {
                const Vector3 a = outline[i];
                const Vector3 b = outline[(i + 1) % outline.size()];
                if (!a.is_finite() || !b.is_finite()) continue;
                fill_verts.push_back(centroid + Vector3(0, 0.06f, 0));
                fill_verts.push_back(a + Vector3(0, 0.06f, 0));
                fill_verts.push_back(b + Vector3(0, 0.06f, 0));
            }
            if (fill_verts.size() >= 3) {
                Ref<ArrayMesh> fill_mesh;
                fill_mesh.instantiate();
                Array arr;
                arr.resize(Mesh::ARRAY_MAX);
                arr[Mesh::ARRAY_VERTEX] = fill_verts;
                fill_mesh->add_surface_from_arrays(Mesh::PRIMITIVE_TRIANGLES, arr);
                const String gkey = region->is_enabled() ? "GRASS_FILL|ON" : "GRASS_FILL|OFF";
                if (!preview_material_cache.has(gkey)) {
                    Ref<StandardMaterial3D> gm = _make_material(region->is_enabled() ? Color(0.28f, 0.85f, 0.34f, 0.24f) : Color(0.42f, 0.48f, 0.42f, 0.14f));
                    gm->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA);
                    gm->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
                    preview_material_cache[gkey] = gm;
                }
                p_gizmo->add_mesh(fill_mesh, preview_material_cache[gkey]);
            }
        }
        if (editable_outline && p_gizmo->is_selected() && !handles.is_empty()) {
            p_gizmo->add_handles(handles, get_material("grass_outline_handles", p_gizmo), handle_ids, false);
            if (outline.size() < EDF6_GRASS_OUTLINE_HANDLE_LIMIT) {
                p_gizmo->add_handles(insert_handles, get_material("grass_outline_handles", p_gizmo), insert_handle_ids, false);
            }
            if (!delete_handles.is_empty()) {
                p_gizmo->add_handles(delete_handles, get_material("grass_outline_handles", p_gizmo), delete_handle_ids, false, true);
            }
        }
    } else if (EDF6MapProject3D *map_project = Object::cast_to<EDF6MapProject3D>(node)) {
        material = map_bounds_material;
        const Vector2 center = map_project->get_gameplay_center_xz();
        const Vector2 half = map_project->get_gameplay_half_extents_xz();
        _add_box_at(lines, Vector3(center.x, map_project->get_gameplay_vertical_center(), center.y), Vector3(half.x * 2.0f, map_project->get_gameplay_vertical_half_extent() * 2.0f, half.y * 2.0f));
        const PackedVector3Array nav_edges = map_project->get_navmesh_preview_triangle_edges();
        if (!nav_edges.is_empty() && (nav_edges.size() % 2) == 0 && nav_edges.size() <= 3000000) {
            Vector<Vector3> nav_lines;
            nav_lines.resize(nav_edges.size());
            for (int i = 0; i < nav_edges.size(); i++) nav_lines.write[i] = nav_edges[i];
            p_gizmo->add_lines(nav_lines, navmesh_preview_material, false);
        }
        add_collision = false; // Bounds are contextual guides, not a giant selection target.
    } else if (EDF6MapObject3D *map_object = Object::cast_to<EDF6MapObject3D>(node)) {
        const String kind = map_object->get_object_kind();
        if (kind == "authored_terrain_mesh" || kind == "authored_static_mesh") {
            if (EDF6MapAssetDefinition *asset = _find_direct_asset(map_object)) {
                const String path = _preview_resource_path(asset->get_source_mesh_path(), preview_map_dir);
                MeshPreviewEntry preview;
                if (!path.is_empty() && _load_mesh_preview(path, preview)) {
                    const Vector3 offset = _preview_bake_offset(preview.bounds, *asset, map_object->get_global_transform());
                    const Ref<Material> asset_mat = _preview_material_for_asset(asset, preview_map_dir, map_preview_material);
                    p_gizmo->add_mesh(preview.mesh, asset_mat, Transform3D(Basis(), offset));
                    // The authored collision source is a contextual visual only. Keep it
                    // on the placement's selected gizmo and never add it as pick geometry.
                    if (p_gizmo->is_selected() && asset->get_collision_mode() == "source_mesh") {
                        const String collision_path = _preview_resource_path(asset->get_collision_mesh_path(), preview_map_dir);
                        MeshPreviewEntry collision_preview;
                        if (!collision_path.is_empty() && _load_mesh_preview(collision_path, collision_preview) &&
                                _mesh_within_collision_preview_limit(collision_preview.mesh)) {
                            p_gizmo->add_mesh(collision_preview.mesh, collision_preview_material, Transform3D(Basis(), offset));
                        }
                    }
                    if (p_gizmo->is_selected() && asset->is_manual_lod_r60() && !asset->get_manual_lod_source_path().is_empty()) {
                        const String lod_path = _preview_resource_path(asset->get_manual_lod_source_path(), preview_map_dir);
                        MeshPreviewEntry lod_preview;
                        if (!lod_path.is_empty() && _load_mesh_preview(lod_path, lod_preview) &&
                                _mesh_within_collision_preview_limit(lod_preview.mesh)) {
                            if (!preview_material_cache.has("LOD_OVERLAY")) {
                                Ref<StandardMaterial3D> lm = _make_material(Color(0.20f, 0.85f, 1.0f, 0.35f));
                                lm->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA);
                                lm->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
                                preview_material_cache["LOD_OVERLAY"] = lm;
                            }
                            p_gizmo->add_mesh(lod_preview.mesh, preview_material_cache["LOD_OVERLAY"], Transform3D(Basis(), offset));
                        }
                    }
                    if (p_gizmo->is_selected() && asset->is_destructible_prop_r60() && !asset->get_destroyed_mesh_path().is_empty()) {
                        const String destr_path = _preview_resource_path(asset->get_destroyed_mesh_path(), preview_map_dir);
                        MeshPreviewEntry destr_preview;
                        if (!destr_path.is_empty() && _load_mesh_preview(destr_path, destr_preview) &&
                                _mesh_within_collision_preview_limit(destr_preview.mesh)) {
                            if (!preview_material_cache.has("DESTR_OVERLAY")) {
                                Ref<StandardMaterial3D> dm = _make_material(Color(1.0f, 0.55f, 0.12f, 0.38f));
                                dm->set_transparency(BaseMaterial3D::TRANSPARENCY_ALPHA);
                                dm->set_cull_mode(BaseMaterial3D::CULL_DISABLED);
                                preview_material_cache["DESTR_OVERLAY"] = dm;
                            }
                            p_gizmo->add_mesh(destr_preview.mesh, preview_material_cache["DESTR_OVERLAY"], Transform3D(Basis(), offset));
                        }
                    }
                    const Vector<Face3> faces = preview.mesh->get_faces();
                    if (!faces.is_empty()) {
                        Vector<Vector3> vertices;
                        vertices.resize(faces.size() * 3);
                        for (int i = 0; i < faces.size(); i++) {
                            for (int corner = 0; corner < 3; corner++) {
                                vertices.write[i * 3 + corner] = faces[i].vertex[corner] + offset;
                            }
                        }
                        Ref<TriangleMesh> triangles;
                        triangles.instantiate();
                        triangles->create(vertices);
                        p_gizmo->add_collision_triangles(triangles);
                    }
                    return;
                }
            }
        }
        if (kind == "authored_terrain_box" || kind == "authored_terrain_mesh") {
            material = map_terrain_material;
            _add_box(lines, Vector3(1.0f, 1.0f, 1.0f));
        } else if (kind == "authored_static_box" || kind == "authored_static_mesh") {
            material = map_static_material;
            _add_box(lines, Vector3(1.0f, 1.0f, 1.0f));
        } else {
            Ref<ArrayMesh> native_mesh = _native_mesh_for_profile(map_object->get_native_profile_key());
            if (native_mesh.is_valid()) {
                p_gizmo->add_mesh(native_mesh);
                const Vector<Face3> faces = native_mesh->get_faces();
                if (!faces.is_empty()) {
                    Vector<Vector3> vertices;
                    vertices.resize(faces.size() * 3);
                    for (int i = 0; i < faces.size(); i++) {
                        for (int corner = 0; corner < 3; corner++) {
                            vertices.write[i * 3 + corner] = faces[i].vertex[corner];
                        }
                    }
                    Ref<TriangleMesh> triangles;
                    triangles.instantiate();
                    triangles->create(vertices);
                    p_gizmo->add_collision_triangles(triangles);
                }
                if (!p_gizmo->is_selected()) {
                    return;
                }
                material = map_native_material;
                _add_box(lines, Vector3(1.4f, 1.4f, 1.4f));
            } else {
                material = (kind == "native_prop_v2") ? map_mesh_error_material : map_native_material;
                _add_box(lines, Vector3(1.4f, 1.4f, 1.4f));
                _add_arrow(lines, Vector3(), Vector3(0, 0, -2.2f));
            }
        }
    } else if (Object::cast_to<EDF6MissionPlayerStart3D>(node)) {
        _add_cross(lines, Vector3(), 1.25f);
        _add_arrow(lines, Vector3(), Vector3(0, 0, -4.0f));
    } else if (EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(node)) {
        _add_cross(lines, Vector3(), 1.0f);
        _add_arrow(lines, Vector3(), Vector3(0, 0, -3.5f));
        if (entity->get_radius() > 0.0f) {
            _add_circle_xz(lines, entity->get_radius());
        }
        if (entity->get_generator_profile() != "none") {
            material = generator_material;
            const float badge_radius = MAX(1.4f, MIN(4.0f, entity->get_radius() > 0.0f ? entity->get_radius() * 0.2f : 2.0f));
            _add_circle_xz(lines, badge_radius, 12);
        }
    } else if (EDF6MissionRMPASpawnPoint3D *spawn = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(node)) {
        _add_cross(lines, Vector3(), 0.9f);
        const Vector3 forward = spawn->is_rmpa_use_exact_p2_offset() ? spawn->get_rmpa_p2_offset() : Vector3(0, 0, -3.0f);
        _add_arrow(lines, Vector3(), forward.length() > 0.001f ? forward : Vector3(0, 0, -3.0f));
    } else if (EDF6MissionRoutePoint3D *point = Object::cast_to<EDF6MissionRoutePoint3D>(node)) {
        material = route_material;
        _add_cross(lines, Vector3(), 0.55f);
        EDF6MissionRoute3D *route = Object::cast_to<EDF6MissionRoute3D>(point->get_parent());
        if (route) {
            if (route->get_topology_mode() == "explicit") {
                const PackedStringArray next_ids = point->get_next_point_ids();
                for (int i = 0; i < next_ids.size(); i++) {
                    EDF6MissionRoutePoint3D *target = _route_point_by_id(route, next_ids[i]);
                    if (target) {
                        _add_arrow(lines, Vector3(), point->to_local(target->get_global_position()));
                    }
                }
            } else if (route->get_topology_mode() == "linear") {
                if (EDF6MissionRoutePoint3D *target = _next_linear_route_point(route, point)) {
                    _add_arrow(lines, Vector3(), point->to_local(target->get_global_position()));
                }
            }
        }
    } else if (EDF6MissionArea3D *area = Object::cast_to<EDF6MissionArea3D>(node)) {
        material = area_material;
        if (area->get_shape_type() == "Rectangle") {
            _add_box(lines, area->get_box_size());
        } else if (area->get_shape_type() == "Cylinder") {
            _add_cylinder(lines, area->get_diameter(), area->get_height());
        } else if (area->get_shape_type() == "Sphere") {
            _add_sphere(lines, area->get_diameter());
        }
    } else if (EDF6MissionMapObjectReference3D *map_ref = Object::cast_to<EDF6MissionMapObjectReference3D>(node)) {
        material = map_ref_material;
        if (map_ref->get_shape_type() == "Rectangle") {
            _add_box(lines, map_ref->get_box_size());
        } else if (map_ref->get_shape_type() == "Cylinder") {
            _add_cylinder(lines, map_ref->get_diameter(), map_ref->get_height());
        } else if (map_ref->get_shape_type() == "Sphere") {
            _add_sphere(lines, map_ref->get_diameter());
        }
    }

    if (!lines.is_empty()) {
        p_gizmo->add_lines(lines, material, false);
        if (add_collision) {
            p_gizmo->add_collision_segments(lines);
        }
    }
}
