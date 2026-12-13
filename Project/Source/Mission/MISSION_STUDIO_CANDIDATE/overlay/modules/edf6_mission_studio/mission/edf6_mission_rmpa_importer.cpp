#include "edf6_mission_rmpa_importer.h"

#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/math/math_funcs.h"
#include "scene/3d/node_3d.h"

#include "edf6_mission_ac_importer.h"
#include "edf6_mission_authoring_nodes.h"
#include "edf6_mission_rmpa_format.h"

namespace {

static String _windows_compare_path(const String &p_path) {
    String out = p_path.replace("\\", "/").simplify_path();
    while (out.length() > 1 && out.ends_with("/")) out = out.left(out.length() - 1);
    return out.to_lower();
}

static bool _need(const PackedByteArray &p_data, int p_off, int p_size) {
    return p_off >= 0 && p_size >= 0 && p_off <= p_data.size() && p_size <= p_data.size() - p_off;
}

static bool _u32_to_int(uint32_t p_value, int &r_value) {
    if (p_value > uint32_t(0x7fffffff)) return false;
    r_value = int(p_value);
    return true;
}

static bool _add_u32_offset(int p_base, uint32_t p_rel, int &r_value) {
    if (p_base < 0 || p_rel > uint32_t(0x7fffffff) || int64_t(p_base) + int64_t(p_rel) > int64_t(0x7fffffff)) return false;
    r_value = p_base + int(p_rel);
    return true;
}

static bool _add_i32_offset(int p_base, int32_t p_rel, int &r_value) {
    const int64_t value = int64_t(p_base) + int64_t(p_rel);
    if (p_base < 0 || value < 0 || value > int64_t(0x7fffffff)) return false;
    r_value = int(value);
    return true;
}

static bool _table_fits(const PackedByteArray &p_data, int p_base, int p_count, int p_stride) {
    if (p_count < 0 || p_stride <= 0 || !_need(p_data, p_base, 0)) return false;
    const int64_t bytes = int64_t(p_count) * int64_t(p_stride);
    return bytes <= int64_t(p_data.size() - p_base);
}

static uint32_t _be32(const PackedByteArray &p_data, int p_off, bool &r_ok) {
    if (!_need(p_data, p_off, 4)) { r_ok = false; return 0; }
    const uint8_t *p = p_data.ptr() + p_off;
    return (uint32_t(p[0]) << 24) | (uint32_t(p[1]) << 16) | (uint32_t(p[2]) << 8) | uint32_t(p[3]);
}

static int32_t _le_i32(const PackedByteArray &p_data, int p_off, bool &r_ok) {
    if (!_need(p_data, p_off, 4)) { r_ok = false; return 0; }
    const uint8_t *p = p_data.ptr() + p_off;
    const uint32_t u = uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
    return int32_t(u);
}

static float _be_float(const PackedByteArray &p_data, int p_off, bool &r_ok) {
    union { uint32_t u; float f; } v;
    v.u = _be32(p_data, p_off, r_ok);
    return v.f;
}

static String _s16be(const PackedByteArray &p_data, int p_off, bool &r_ok) {
    if (p_off < 0 || p_off >= p_data.size()) { r_ok = false; return String(); }
    String out;
    int i = p_off;
    while (i + 1 < p_data.size()) {
        const uint16_t u = (uint16_t(p_data[i]) << 8) | uint16_t(p_data[i + 1]);
        i += 2;
        if (u == 0) return out;
        char32_t cp = u;
        if (u >= 0xD800 && u <= 0xDBFF) {
            if (i + 1 >= p_data.size()) { r_ok = false; return String(); }
            const uint16_t lo = (uint16_t(p_data[i]) << 8) | uint16_t(p_data[i + 1]);
            if (lo < 0xDC00 || lo > 0xDFFF) { r_ok = false; return String(); }
            i += 2;
            cp = 0x10000 + ((char32_t(u - 0xD800) << 10) | char32_t(lo - 0xDC00));
        } else if (u >= 0xDC00 && u <= 0xDFFF) {
            r_ok = false;
            return String();
        }
        out += String::chr(cp);
    }
    r_ok = false;
    return String();
}

struct Section {
    bool present = false;
    int off = 0;
    int groups = 0;
    uint32_t groups_rel = 0;
    int extra_count = 0;
    uint32_t extra_rel = 0;
};

static Section _section(const PackedByteArray &p_data, int p_ptr_off, bool &r_ok) {
    Section s;
    const uint32_t flag = _be32(p_data, p_ptr_off - 4, r_ok);
    if (!r_ok || flag == 0) return s;
    s.present = true;
    const uint32_t off_u = _be32(p_data, p_ptr_off, r_ok);
    if (!r_ok || !_u32_to_int(off_u, s.off) || !_need(p_data, s.off, 0x20)) { r_ok = false; return s; }
    const uint32_t groups_u = _be32(p_data, s.off + 0x0c, r_ok);
    s.groups_rel = _be32(p_data, s.off + 0x10, r_ok);
    const uint32_t extra_count_u = _be32(p_data, s.off + 0x14, r_ok);
    s.extra_rel = _be32(p_data, s.off + 0x18, r_ok);
    if (!r_ok || !_u32_to_int(groups_u, s.groups) || !_u32_to_int(extra_count_u, s.extra_count)) { r_ok = false; return s; }
    return s;
}

static float _waypoint_width(const PackedByteArray &p_data, int p_wp, bool &r_ok) {
    const uint32_t desc_count = _be32(p_data, p_wp + 0x28, r_ok);
    if (!r_ok || desc_count == 0) return -1.0f;
    const uint32_t rel = _be32(p_data, p_wp + 0x2c, r_ok);
    int desc = 0;
    if (!r_ok || !_add_u32_offset(p_wp + 0x28, rel, desc) || !_need(p_data, desc, 8)) { r_ok = false; return -1.0f; }
    const int32_t value_rel = _le_i32(p_data, desc + 4, r_ok);
    int value_abs = 0;
    if (!r_ok || !_add_i32_offset(desc + 4, value_rel, value_abs)) { r_ok = false; return -1.0f; }
    const String raw = _s16be(p_data, value_abs, r_ok).strip_edges();
    return r_ok && raw.is_valid_float() ? raw.to_float() : -1.0f;
}

static Node *_find_child_named(Node *p_parent, const StringName &p_name) {
    if (!p_parent) return nullptr;
    for (int i = 0; i < p_parent->get_child_count(); i++) {
        Node *child = p_parent->get_child(i);
        if (child->get_name() == p_name) return child;
    }
    return nullptr;
}

static void _collect_entities(Node *p_node, Vector<EDF6MissionEntity3D *> &r_entities) {
    if (!p_node) return;
    if (EDF6MissionEntity3D *e = Object::cast_to<EDF6MissionEntity3D>(p_node)) r_entities.push_back(e);
    for (int i = 0; i < p_node->get_child_count(); i++) _collect_entities(p_node->get_child(i), r_entities);
}

static EDF6MissionPlayerStart3D *_find_player(Node *p_node) {
    if (!p_node) return nullptr;
    if (EDF6MissionPlayerStart3D *p = Object::cast_to<EDF6MissionPlayerStart3D>(p_node)) return p;
    for (int i = 0; i < p_node->get_child_count(); i++) if (EDF6MissionPlayerStart3D *p = _find_player(p_node->get_child(i))) return p;
    return nullptr;
}

static String _safe_node_name(const String &p_name, const String &p_fallback) {
    String n = p_name.strip_edges();
    if (n.is_empty()) n = p_fallback;
    return n.replace("/", "_").replace("\\", "_").replace(":", "_").replace("@", "_");
}

static void _set_rmpa_binding(Node *p_node, const Dictionary &p_binding) {
    const String json = JSON::stringify(p_binding, String(), false, true);
    if (EDF6MissionPlayerStart3D *n = Object::cast_to<EDF6MissionPlayerStart3D>(p_node)) n->set_rmpa_source_binding_json(json);
    else if (EDF6MissionRoutePoint3D *n = Object::cast_to<EDF6MissionRoutePoint3D>(p_node)) n->set_rmpa_source_binding_json(json);
    else if (EDF6MissionRoute3D *n = Object::cast_to<EDF6MissionRoute3D>(p_node)) n->set_rmpa_source_binding_json(json);
    else if (EDF6MissionArea3D *n = Object::cast_to<EDF6MissionArea3D>(p_node)) n->set_rmpa_source_binding_json(json);
    else if (EDF6MissionEntity3D *n = Object::cast_to<EDF6MissionEntity3D>(p_node)) n->set_rmpa_source_binding_json(json);
    else if (EDF6MissionRMPASpawnPoint3D *n = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(p_node)) n->set_rmpa_source_binding_json(json);
    p_node->set_meta(SNAME("rmpa_source_binding_json"), json); // raw Node3D fallback and compatibility.
}

static String _rmpa_binding_text(Node *p_node) {
    if (EDF6MissionPlayerStart3D *n = Object::cast_to<EDF6MissionPlayerStart3D>(p_node)) if (!n->get_rmpa_source_binding_json().is_empty()) return n->get_rmpa_source_binding_json();
    if (EDF6MissionRoutePoint3D *n = Object::cast_to<EDF6MissionRoutePoint3D>(p_node)) if (!n->get_rmpa_source_binding_json().is_empty()) return n->get_rmpa_source_binding_json();
    if (EDF6MissionRoute3D *n = Object::cast_to<EDF6MissionRoute3D>(p_node)) if (!n->get_rmpa_source_binding_json().is_empty()) return n->get_rmpa_source_binding_json();
    if (EDF6MissionArea3D *n = Object::cast_to<EDF6MissionArea3D>(p_node)) if (!n->get_rmpa_source_binding_json().is_empty()) return n->get_rmpa_source_binding_json();
    if (EDF6MissionEntity3D *n = Object::cast_to<EDF6MissionEntity3D>(p_node)) if (!n->get_rmpa_source_binding_json().is_empty()) return n->get_rmpa_source_binding_json();
    if (EDF6MissionRMPASpawnPoint3D *n = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(p_node)) if (!n->get_rmpa_source_binding_json().is_empty()) return n->get_rmpa_source_binding_json();
    return p_node && p_node->has_meta(SNAME("rmpa_source_binding_json")) ? String(p_node->get_meta(SNAME("rmpa_source_binding_json"))) : String();
}

static void _apply_spawn_transform(Node3D *p_node, const EDF6MissionRMPAImporter::Spawn &p_spawn) {
    if (!p_node) return;
    const Vector3 dir = p_spawn.p2 - p_spawn.p1;
    p_node->set_position(p_spawn.p1);
    p_node->set_meta(SNAME("rmpa_forward_vector"), dir);
    if (EDF6MissionPlayerStart3D *n = Object::cast_to<EDF6MissionPlayerStart3D>(p_node)) { n->set_rmpa_group_name(p_spawn.group_name); n->set_rmpa_use_exact_p2_offset(true); n->set_rmpa_p2_offset(dir); }
    else if (EDF6MissionEntity3D *n = Object::cast_to<EDF6MissionEntity3D>(p_node)) { n->set_rmpa_group_name(p_spawn.group_name); n->set_rmpa_use_exact_p2_offset(true); n->set_rmpa_p2_offset(dir); }
    else if (EDF6MissionRMPASpawnPoint3D *n = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(p_node)) { n->set_rmpa_use_exact_p2_offset(true); n->set_rmpa_p2_offset(dir); }
    if (dir.length_squared() > 0.000001f) {
        const Vector3 nd = dir.normalized();
        if (Math::abs(nd.dot(Vector3(0, 1, 0))) < 0.9999f) {
            p_node->look_at_from_position(p_spawn.p1, p_spawn.p2, Vector3(0, 1, 0), false);
        }
    }
}

static bool _contains_index(const Vector<int> &p_values, int p_index) {
    return p_values.find(p_index) >= 0;
}

// Groups copied or deleted in the scene: a copy gets a spawn point of its own, the point of a deleted group stays.
struct _SpawnChanges {
    Vector<Node *> copies;
    Vector<String> points; // empty: no point of its own
    Vector<Node *> own_points;
    Vector<String> kept; // points of deleted groups
};

static bool _spawn_changes(EDF6MissionProject3D *p_project, _SpawnChanges &r_out, String &r_error) {
    const String ac = p_project->get_source_ac_path();
    if (ac.is_empty() || !FileAccess::exists(ac)) return true;
    const EDF6MissionACImporter::ImportResult source = EDF6MissionACImporter::parse_file(ac);
    if (!source.valid || source.source_sha256 != p_project->get_source_ac_sha256().to_lower()) return true; // the AC exporter reports it
    const EDF6MissionACImporter::SceneChanges changes = EDF6MissionACImporter::scene_changes(p_project, source);
    if (!changes.error.is_empty()) { r_error = changes.error; return false; }
    r_out.copies = changes.copies;
    for (int i = 0; i < changes.copies.size(); i++) r_out.points.push_back(changes.copy_point_is_new[i] ? changes.copy_points[i] : String());
    for (int i = 0; i < changes.copies.size(); i++) if (!changes.copy_points[i].is_empty()) r_out.own_points.push_back(changes.copies[i]);
    r_out.kept = changes.deleted_points;
    return true;
}

// A group standing at a point, area or route that another node owns follows that node; moving the group itself does nothing.
static bool _check_shared_positions(Node *p_node, const Vector<Node *> &p_own_points, String &r_error) {
    EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(p_node);
    if (entity && entity->has_meta(SNAME("rmpa_shared_position"))) {
        const bool own_point = p_own_points.find(p_node) >= 0 && String(entity->get_meta(SNAME("rmpa_shared_kind"), String())) == "spawn";
        if (!own_point && !entity->get_position().is_equal_approx(Vector3(entity->get_meta(SNAME("rmpa_shared_position"))))) {
            r_error = "'" + String(entity->get_name()) + "' was moved, but it stands at " + String(entity->get_meta(SNAME("rmpa_shared_text"), String())) + ". Move that instead and undo this move.";
            return false;
        }
    }
    for (int i = 0; i < p_node->get_child_count(); i++) if (!_check_shared_positions(p_node->get_child(i), p_own_points, r_error)) return false;
    return true;
}

struct BinaryPatch {
    int offset = 0;
    PackedByteArray bytes;
    String label;
};

static void _collect_rmpa_bound_nodes(Node *p_node, Vector<Node *> &r_nodes) {
    if (!p_node) return;
    if (!_rmpa_binding_text(p_node).is_empty()) r_nodes.push_back(p_node);
    for (int i = 0; i < p_node->get_child_count(); i++) _collect_rmpa_bound_nodes(p_node->get_child(i), r_nodes);
}

static bool _binding_string_field(const Dictionary &p_binding, const StringName &p_key, String &r_value) {
    if (!p_binding.has(p_key)) return false;
    const Variant value = p_binding[p_key];
    if (value.get_type() != Variant::STRING && value.get_type() != Variant::STRING_NAME) return false;
    r_value = String(value);
    return true;
}

static bool _binding_int_field(const Dictionary &p_binding, const StringName &p_key, int &r_value) {
    if (!p_binding.has(p_key)) return false;
    const Variant value = p_binding[p_key];
    int64_t number = 0;
    if (value.get_type() == Variant::INT) {
        number = int64_t(value);
    } else if (value.get_type() == Variant::FLOAT) {
        const double d = double(value);
        if (!Math::is_finite(d) || d < 0.0 || d > double(0x7fffffff) || Math::floor(d) != d) return false;
        number = int64_t(d);
    } else {
        return false;
    }
    if (number < 0 || number > int64_t(0x7fffffff)) return false;
    r_value = int(number);
    return true;
}

static bool _binding_for_node(Node *p_node, Dictionary &r_binding) {
    const String text = _rmpa_binding_text(p_node);
    if (text.is_empty()) return false;
    const Variant parsed = JSON::parse_string(text);
    if (parsed.get_type() != Variant::DICTIONARY) return false;
    r_binding = parsed;
    String format, kind;
    int record_offset = -1;
    return _binding_string_field(r_binding, SNAME("format"), format) && format == "edf6-mission-rmpa-source-binding-v1" &&
            _binding_string_field(r_binding, SNAME("kind"), kind) && !kind.is_empty() &&
            _binding_int_field(r_binding, SNAME("record_offset"), record_offset);
}

static const EDF6MissionRMPAImporter::Waypoint *_find_waypoint_at(const EDF6MissionRMPAImporter::ParseResult &p_rmpa, int p_offset) {
    for (const auto &x : p_rmpa.waypoints) if (x.record_offset == p_offset) return &x;
    return nullptr;
}
static const EDF6MissionRMPAImporter::Route *_find_route_at(const EDF6MissionRMPAImporter::ParseResult &p_rmpa, int p_offset) {
    for (const auto &x : p_rmpa.routes) if (x.record_offset == p_offset) return &x;
    return nullptr;
}
static const EDF6MissionRMPAImporter::Shape *_find_shape_at(const EDF6MissionRMPAImporter::ParseResult &p_rmpa, int p_offset) {
    for (const auto &x : p_rmpa.shapes) if (x.record_offset == p_offset) return &x;
    return nullptr;
}
static const EDF6MissionRMPAImporter::Spawn *_find_spawn_at(const EDF6MissionRMPAImporter::ParseResult &p_rmpa, int p_offset) {
    for (const auto &x : p_rmpa.spawns) if (x.record_offset == p_offset) return &x;
    return nullptr;
}

static PackedByteArray _be32_bytes(uint32_t p_value) {
    PackedByteArray b; b.resize(4); uint8_t *w = b.ptrw();
    w[0] = uint8_t((p_value >> 24) & 0xff); w[1] = uint8_t((p_value >> 16) & 0xff); w[2] = uint8_t((p_value >> 8) & 0xff); w[3] = uint8_t(p_value & 0xff);
    return b;
}

static PackedByteArray _be_float_bytes(float p_value) {
    union { float f; uint32_t u; } v; v.f = p_value;
    return _be32_bytes(v.u);
}

static bool _bytes_equal_at(const PackedByteArray &p_data, int p_off, const PackedByteArray &p_bytes) {
    if (!_need(p_data, p_off, p_bytes.size())) return false;
    for (int i = 0; i < p_bytes.size(); i++) if (p_data[p_off + i] != p_bytes[i]) return false;
    return true;
}

static bool _add_patch(Vector<BinaryPatch> &r_patches, const PackedByteArray &p_source, int p_off, const PackedByteArray &p_bytes, const String &p_label, String &r_error) {
    if (!_need(p_source, p_off, p_bytes.size())) { r_error = "RMPA patch span is out of bounds: " + p_label; return false; }
    if (_bytes_equal_at(p_source, p_off, p_bytes)) return true;
    BinaryPatch p; p.offset = p_off; p.bytes = p_bytes; p.label = p_label; r_patches.push_back(p); return true;
}

static bool _add_float_patch(Vector<BinaryPatch> &r_patches, const PackedByteArray &p_source, int p_off, float p_value, const String &p_label, String &r_error) {
    if (!Math::is_finite(p_value)) { r_error = "Refusing non-finite RMPA float patch: " + p_label; return false; }
    return _add_patch(r_patches, p_source, p_off, _be_float_bytes(p_value), p_label, r_error);
}

static bool _add_vec3_patch(Vector<BinaryPatch> &r_patches, const PackedByteArray &p_source, int p_off, const Vector3 &p_value, const String &p_label, String &r_error) {
    return _add_float_patch(r_patches, p_source, p_off, p_value.x, p_label + ".x", r_error) &&
            _add_float_patch(r_patches, p_source, p_off + 4, p_value.y, p_label + ".y", r_error) &&
            _add_float_patch(r_patches, p_source, p_off + 8, p_value.z, p_label + ".z", r_error);
}

static Vector3 _node_forward(Node3D *p_node) {
    if (!p_node) return Vector3(0, 0, -1);
    Vector3 f = -p_node->get_global_transform().basis.get_column(2);
    if (f.length_squared() < 0.000001f) return Vector3(0, 0, -1);
    return f.normalized();
}

static void _sort_patches(Vector<BinaryPatch> &r_patches) {
    for (int i = 0; i < r_patches.size(); i++) {
        int best = i;
        for (int j = i + 1; j < r_patches.size(); j++) if (r_patches[j].offset < r_patches[best].offset) best = j;
        if (best != i) { BinaryPatch tmp = r_patches[i]; r_patches.write[i] = r_patches[best]; r_patches.write[best] = tmp; }
    }
}

static bool _same_float(float a, float b) { return Math::is_equal_approx(a, b); }
static bool _same_vec3(const Vector3 &a, const Vector3 &b) { return _same_float(a.x,b.x) && _same_float(a.y,b.y) && _same_float(a.z,b.z); }

static bool _binding_kind_offset(Node *p_node, const String &p_expected_kind, int &r_record_offset, Dictionary *r_binding = nullptr) {
    Dictionary binding;
    String kind;
    int record_offset = -1;
    if (!_binding_for_node(p_node, binding) || !_binding_string_field(binding, SNAME("kind"), kind) ||
            !_binding_int_field(binding, SNAME("record_offset"), record_offset) || kind != p_expected_kind) {
        return false;
    }
    r_record_offset = record_offset;
    if (r_binding) {
        *r_binding = binding;
    }
    return true;
}

static void _collect_rmpa_structural_nodes(Node *p_node, Vector<EDF6MissionRoute3D *> &r_routes,
        Vector<EDF6MissionArea3D *> &r_areas, Vector<EDF6MissionMapObjectReference3D *> &r_map_refs,
        Vector<EDF6MissionRMPASpawnPoint3D *> &r_spawns) {
    if (!p_node) return;
    if (EDF6MissionRoute3D *route = Object::cast_to<EDF6MissionRoute3D>(p_node)) r_routes.push_back(route);
    if (EDF6MissionArea3D *area = Object::cast_to<EDF6MissionArea3D>(p_node)) r_areas.push_back(area);
    if (EDF6MissionMapObjectReference3D *map_ref = Object::cast_to<EDF6MissionMapObjectReference3D>(p_node)) r_map_refs.push_back(map_ref);
    if (EDF6MissionRMPASpawnPoint3D *spawn = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(p_node)) r_spawns.push_back(spawn);
    for (int i = 0; i < p_node->get_child_count(); i++) _collect_rmpa_structural_nodes(p_node->get_child(i), r_routes, r_areas, r_map_refs, r_spawns);
}

static bool _read_source_ac_text(EDF6MissionProject3D *p_project, String &r_text) {
    r_text.clear();
    if (!p_project) return false;
    const String path = p_project->get_source_ac_path();
    if (path.is_empty() || !FileAccess::exists(path)) return false;
    Ref<FileAccess> file = FileAccess::open(path, FileAccess::READ);
    if (file.is_null()) return false;
    r_text = file->get_as_text();
    return true;
}

static bool _source_ac_mentions_rmpa_name(const String &p_source_ac, const String &p_name) {
    if (p_source_ac.is_empty() || p_name.is_empty()) return false;
    // Imported AC preserves exact source string literals. Be deliberately
    // conservative: a source RMPA name present anywhere in AC is treated as a
    // cross-file reference until the paired AC patch/export proves otherwise.
    return p_source_ac.find(p_name) >= 0;
}

static bool _source_route_is_linear(const EDF6MissionRMPAImporter::ParseResult &p_source, const EDF6MissionRMPAImporter::Route &p_route) {
    for (int i = 0; i < p_route.members.size(); i++) {
        const int wi = p_route.members[i];
        if (wi < 0 || wi >= p_source.waypoints.size()) return false;
        const Vector<int> &next = p_source.waypoints[wi].next;
        if (i + 1 < p_route.members.size()) {
            if (next.size() != 1 || next[0] != p_route.members[i + 1]) return false;
        } else if (!next.is_empty()) {
            return false;
        }
    }
    return true;
}

static uint32_t _max_source_gid(const EDF6MissionRMPAImporter::ParseResult &p_source) {
    uint32_t max_gid = 0;
    for (const auto &w : p_source.waypoints) max_gid = MAX(max_gid, w.gid);
    for (const auto &s : p_source.shapes) max_gid = MAX(max_gid, s.gid);
    for (const auto &s : p_source.spawns) max_gid = MAX(max_gid, s.gid);
    return max_gid;
}

static bool _reserve_gid(Vector<uint32_t> &r_used, uint32_t p_gid, String &r_error, const String &p_context) {
    if (p_gid == 0) {
        r_error = p_context + " has invalid zero GID after allocation.";
        return false;
    }
    if (r_used.find(p_gid) >= 0) {
        r_error = p_context + " collides with existing RMPA GID " + itos((int64_t)p_gid) + ".";
        return false;
    }
    r_used.push_back(p_gid);
    return true;
}

static bool _allocate_gid(Vector<uint32_t> &r_used, uint32_t &r_next, int p_requested, uint32_t &r_gid, String &r_error, const String &p_context) {
    if (p_requested > 0) {
        r_gid = uint32_t(p_requested);
        return _reserve_gid(r_used, r_gid, r_error, p_context);
    }
    while (r_next != 0 && r_used.find(r_next) >= 0) r_next++;
    if (r_next == 0) {
        r_error = "RMPA GID space exhausted while allocating " + p_context + ".";
        return false;
    }
    r_gid = r_next++;
    return _reserve_gid(r_used, r_gid, r_error, p_context);
}

static PackedByteArray _vector_to_packed(const Vector<uint8_t> &p_bytes) {
    PackedByteArray out;
    out.resize(p_bytes.size());
    for (int i = 0; i < p_bytes.size(); i++) out.ptrw()[i] = p_bytes[i];
    return out;
}

} // namespace

EDF6MissionRMPAImporter::ParseResult EDF6MissionRMPAImporter::parse_file(const String &p_path) {
    ParseResult out;
    out.source_path = p_path;
    Ref<FileAccess> f = FileAccess::open(p_path, FileAccess::READ);
    if (f.is_null()) { out.error = "Cannot open MISSION.RMPA: " + p_path; return out; }
    const uint64_t len = f->get_length();
    if (len > uint64_t(0x7fffffff)) { out.error = "MISSION.RMPA is unreasonably large for the current importer."; return out; }
    PackedByteArray data; data.resize((int64_t)len);
    if (len > 0 && f->get_buffer(data.ptrw(), len) != len) { out.error = "Short read from MISSION.RMPA."; return out; }
    out = parse_bytes(data, p_path);
    if (out.valid) out.source_sha256 = FileAccess::get_sha256(p_path).to_lower();
    return out;
}

// NB-7.5: the same reader for an RMPA held in memory (e.g. the map.rmpa block of a native MAC).
EDF6MissionRMPAImporter::ParseResult EDF6MissionRMPAImporter::parse_bytes(const PackedByteArray &data, const String &p_source) {
    ParseResult out;
    out.source_path = p_source;
    bool ok = data.size() >= 0x30 && data[0] == 0 && data[1] == 'P' && data[2] == 'M' && data[3] == 'R';
    if (!ok) { out.error = "Not an EDF MISSION.RMPA file."; return out; }
    if (_be32(data, 4, ok) != 1 || !ok) { out.error = "Unsupported MISSION.RMPA version."; return out; }

    const Section route = _section(data, 0x0c, ok);
    const Section shape = _section(data, 0x14, ok);
    const Section camera = _section(data, 0x1c, ok);
    const Section spawn = _section(data, 0x24, ok);
    if (!ok) { out.error = "Malformed MISSION.RMPA section table."; return out; }

    if (route.present) {
        int wp_base = 0;
        if (!_add_u32_offset(route.off, route.extra_rel, wp_base) || !_table_fits(data, wp_base, route.extra_count, 0x30)) ok = false;
        for (int i = 0; i < route.extra_count && ok; i++) {
            const int w = wp_base + i * 0x30;
            Waypoint x; x.record_offset = w; x.no = _be32(data, w, ok); x.gid = _be32(data, w + 0x0c, ok); x.kind = _be32(data, w + 0x10, ok);
            const uint32_t name_rel = _be32(data, w + 0x14, ok);
            int name_abs = 0;
            if (!ok || !_add_u32_offset(w, name_rel, name_abs)) { ok = false; break; }
            x.name = _s16be(data, name_abs, ok);
            x.position = Vector3(_be_float(data, w + 0x18, ok), _be_float(data, w + 0x1c, ok), _be_float(data, w + 0x20, ok));
            x.width = _waypoint_width(data, w, ok);
            const uint32_t next_count_u = _be32(data, w + 4, ok); const uint32_t next_rel = _be32(data, w + 8, ok);
            int next_count = 0, next_base = 0;
            if (!ok || !_u32_to_int(next_count_u, next_count) || !_add_u32_offset(w, next_rel, next_base) || !_table_fits(data, next_base, next_count, 4)) { ok = false; break; }
            for (int k = 0; k < next_count; k++) {
                const uint32_t idx_u = _be32(data, next_base + k * 4, ok);
                int idx = 0;
                if (!ok || !_u32_to_int(idx_u, idx)) { ok = false; break; }
                x.next.push_back(idx);
            }
            out.waypoints.push_back(x);
        }
        int group_base = 0;
        if (ok && (!_add_u32_offset(route.off, route.groups_rel, group_base) || !_table_fits(data, group_base, route.groups, 0x18))) ok = false;
        for (int i = 0; i < route.groups && ok; i++) {
            const int g = group_base + i * 0x18;
            const uint32_t name_rel = _be32(data, g + 8, ok);
            int name_abs = 0;
            if (!ok || !_add_u32_offset(g, name_rel, name_abs)) { ok = false; break; }
            Route x; x.record_offset = g; x.name = _s16be(data, name_abs, ok);
            const uint32_t count_u = _be32(data, g + 0x0c, ok); const uint32_t members_rel = _be32(data, g + 0x10, ok);
            int count = 0, members = 0;
            if (!ok || !_u32_to_int(count_u, count) || !_add_u32_offset(g, members_rel, members) || !_table_fits(data, members, count, 4)) { ok = false; break; }
            for (int k = 0; k < count; k++) {
                const uint32_t idx_u = _be32(data, members + k * 4, ok);
                int idx = 0;
                if (!ok || !_u32_to_int(idx_u, idx) || idx < 0 || idx >= out.waypoints.size()) { ok = false; break; }
                x.members.push_back(idx);
            }
            out.routes.push_back(x);
        }
    }

    if (shape.present && ok) {
        int group_base = 0;
        if (!_add_u32_offset(shape.off, shape.groups_rel, group_base) || !_table_fits(data, group_base, shape.groups, 0x14)) ok = false;
        for (int gi = 0; gi < shape.groups && ok; gi++) {
            const int g = group_base + gi * 0x14;
            const uint32_t group_name_rel = _be32(data, g + 8, ok);
            int group_name_abs = 0;
            if (!ok || !_add_u32_offset(g, group_name_rel, group_name_abs)) { ok = false; break; }
            const String group_name = _s16be(data, group_name_abs, ok);
            out.shape_group_names.push_back(group_name);
            const uint32_t count_u = _be32(data, g + 0x0c, ok); const uint32_t headers_rel = _be32(data, g + 0x10, ok);
            int count = 0, headers = 0;
            if (!ok || !_u32_to_int(count_u, count) || !_add_u32_offset(g, headers_rel, headers) || !_table_fits(data, headers, count, 0x24)) { ok = false; break; }
            for (int i = 0; i < count && ok; i++) {
                const int h = headers + i * 0x24;
                const uint32_t type_rel = _be32(data, h + 4, ok);
                const uint32_t name_rel = _be32(data, h + 0x0c, ok);
                const uint32_t payload_rel = _be32(data, h + 0x18, ok);
                int type_abs = 0, name_abs = 0, payload_abs = 0;
                if (!ok || !_add_u32_offset(h, type_rel, type_abs) || !_add_u32_offset(h, name_rel, name_abs) || !_add_u32_offset(h, payload_rel, payload_abs) || !_need(data, payload_abs, 0x40)) { ok = false; break; }
                Shape x; x.record_offset = h; x.group_index = gi; x.group_name = group_name; x.type = _s16be(data, type_abs, ok); x.name = _s16be(data, name_abs, ok); x.gid = _be32(data, h + 0x10, ok); x.payload_offset = payload_abs;
                const uint32_t metadata_count_u = _be32(data, h + 0x1c, ok);
                if (!ok || metadata_count_u > 1) { ok = false; break; }
                x.metadata_count = int(metadata_count_u);
                x.payload.resize(0x40); for (int pb = 0; pb < 0x40; pb++) x.payload.write[pb] = data[payload_abs + pb];
                const int p = x.payload_offset; x.position = Vector3(_be_float(data,p,ok),_be_float(data,p+4,ok),_be_float(data,p+8,ok)); x.box_size = Vector3(_be_float(data,p+0x10,ok),_be_float(data,p+0x14,ok),_be_float(data,p+0x18,ok)); x.angle = _be_float(data,p+0x24,ok); x.diameter = _be_float(data,p+0x30,ok); x.height = _be_float(data,p+0x34,ok);
                out.shapes.push_back(x);
            }
        }
    }

    if (camera.present && ok) out.camera_group_count = camera.groups;

    if (spawn.present && ok) {
        int group_base = 0;
        if (!_add_u32_offset(spawn.off, spawn.groups_rel, group_base) || !_table_fits(data, group_base, spawn.groups, 0x14)) ok = false;
        for (int gi = 0; gi < spawn.groups && ok; gi++) {
            const int g = group_base + gi * 0x14;
            const uint32_t group_name_rel = _be32(data, g + 8, ok);
            int group_name_abs = 0;
            if (!ok || !_add_u32_offset(g, group_name_rel, group_name_abs)) { ok = false; break; }
            const String group_name = _s16be(data, group_name_abs, ok);
            out.spawn_group_names.push_back(group_name);
            const uint32_t count_u = _be32(data, g + 0x0c, ok); const uint32_t records_rel = _be32(data, g + 0x10, ok);
            int count = 0, records = 0;
            if (!ok || !_u32_to_int(count_u, count) || !_add_u32_offset(g, records_rel, records) || !_table_fits(data, records, count, 0x34)) { ok = false; break; }
            for (int i = 0; i < count && ok; i++) {
                const int q = records + i * 0x34;
                const uint32_t name_rel = _be32(data, q + 0x28, ok);
                int name_abs = 0;
                if (!ok || !_add_u32_offset(q, name_rel, name_abs)) { ok = false; break; }
                Spawn x; x.record_offset = q; x.group_index = gi; x.group_name = group_name; x.gid = _be32(data,q,ok); x.p1 = Vector3(_be_float(data,q+4,ok),_be_float(data,q+8,ok),_be_float(data,q+0x0c,ok)); x.p2 = Vector3(_be_float(data,q+0x14,ok),_be_float(data,q+0x18,ok),_be_float(data,q+0x1c,ok)); x.name = _s16be(data,name_abs,ok); out.spawns.push_back(x);
            }
        }
    }

    if (!ok) { out.error = "Malformed or out-of-bounds MISSION.RMPA structure."; return out; }
    out.valid = true;
    return out;
}

EDF6MissionRMPAImporter::ApplyResult EDF6MissionRMPAImporter::apply_to_scene(const ParseResult &p_rmpa, EDF6MissionProject3D *p_project) {
    ApplyResult out;
    if (!p_rmpa.valid) { out.error = p_rmpa.error; return out; }
    if (!p_project) { out.error = "No imported Mission Project V2 to receive RMPA data."; return out; }
    if (p_project->get_source_mode() != "imported_lossless") { out.error = "RMPA pairing is currently limited to imported_lossless missions."; return out; }
    if (p_rmpa.camera_group_count != 0) { out.error = "Non-empty MISSION.RMPA camera section is not qualified by the current EDF6 corpus."; return out; }

    Node *routes_root = _find_child_named(p_project, SNAME("Routes"));
    Node *areas_root = _find_child_named(p_project, SNAME("Areas"));
    if (!routes_root || !areas_root) { out.error = "Imported mission is missing Routes/Areas roots."; return out; }
    if (routes_root->get_child_count() != 0 || areas_root->get_child_count() != 0) { out.error = "Routes/Areas already contain nodes. Refusing destructive RMPA rebind."; return out; }

    Node *scene_owner = p_project->get_owner();
    if (!scene_owner) scene_owner = p_project;

    for (int ri = 0; ri < p_rmpa.routes.size(); ri++) {
        const Route &src = p_rmpa.routes[ri];
        EDF6MissionRoute3D *route = memnew(EDF6MissionRoute3D);
        route->set_name(_safe_node_name(src.name, "Route " + itos(ri + 1)));
        route->set_route_id(src.name);
        route->set_rmpa_name(src.name);
        route->set_rmpa_enabled(true);
        // Some native routes link to waypoints of another route; only the source topology can express that.
        bool links_stay_inside = true;
        for (int mi = 0; links_stay_inside && mi < src.members.size(); mi++) {
            const int wi = src.members[mi];
            if (wi < 0 || wi >= p_rmpa.waypoints.size()) continue;
            for (int next : p_rmpa.waypoints[wi].next) {
                if (src.members.find(next) < 0) { links_stay_inside = false; break; }
            }
        }
        route->set_topology_mode(links_stay_inside ? "explicit" : "source");
        Dictionary rb; rb["format"]="edf6-mission-rmpa-source-binding-v1"; rb["kind"]="route"; rb["record_offset"]=src.record_offset; rb["source_name"]=src.name; _set_rmpa_binding(route,rb);
        route->set_meta(SNAME("rmpa_imported"), true);
        routes_root->add_child(route); route->set_owner(scene_owner); out.routes++;
        for (int mi = 0; mi < src.members.size(); mi++) {
            const int wi = src.members[mi];
            if (wi < 0 || wi >= p_rmpa.waypoints.size()) continue;
            const Waypoint &wp = p_rmpa.waypoints[wi];
            EDF6MissionRoutePoint3D *pt = memnew(EDF6MissionRoutePoint3D);
            pt->set_name(_safe_node_name(wp.name, "Point " + itos(mi + 1)));
            pt->set_rmpa_name(wp.name); pt->set_rmpa_gid(int(wp.gid)); pt->set_rmpa_enabled(true); pt->set_width(wp.width); pt->set_waypoint_kind(wp.kind); pt->set_position(wp.position);
            pt->set_point_id("wp_" + itos(wi));
            PackedStringArray next_ids; for (int k = 0; k < wp.next.size(); k++) next_ids.push_back("wp_" + itos(wp.next[k])); pt->set_next_point_ids(next_ids);
            Dictionary pb; pb["format"]="edf6-mission-rmpa-source-binding-v1"; pb["kind"]="waypoint"; pb["record_offset"]=wp.record_offset; pb["global_index"]=wi; Array next; for (int k=0;k<wp.next.size();k++) next.push_back(wp.next[k]); pb["next_global"]=next; _set_rmpa_binding(pt,pb);
            pt->set_meta(SNAME("rmpa_imported"), true);
            route->add_child(pt); pt->set_owner(scene_owner); out.route_points++;
        }
    }

    for (int i = 0; i < p_rmpa.shapes.size(); i++) {
        const Shape &src = p_rmpa.shapes[i];
        EDF6MissionArea3D *area = memnew(EDF6MissionArea3D);
        area->set_name(_safe_node_name(src.name, "Area " + itos(i + 1))); area->set_area_id(src.name); area->set_rmpa_name(src.name); area->set_rmpa_group_name(src.group_name); area->set_rmpa_gid(int(src.gid)); area->set_rmpa_enabled(true); area->set_rmpa_metadata_count(src.metadata_count); area->set_shape_type(src.type); area->set_position(src.position); area->set_box_size(src.box_size); area->set_rectangle_angle(src.angle); area->set_diameter(src.diameter); area->set_height(src.height);
        Dictionary ab; ab["format"]="edf6-mission-rmpa-source-binding-v1"; ab["kind"]="shape"; ab["record_offset"]=src.record_offset; ab["payload_offset"]=src.payload_offset; ab["gid"]=src.gid; ab["group_index"]=src.group_index; ab["group_name"]=src.group_name; ab["metadata_count"]=src.metadata_count; _set_rmpa_binding(area,ab); area->set_meta(SNAME("rmpa_imported"), true);
        areas_root->add_child(area); area->set_owner(scene_owner); out.areas++;
    }

    EDF6MissionPlayerStart3D *player = _find_player(p_project);
    Vector<EDF6MissionEntity3D *> entities; _collect_entities(p_project, entities); Vector<int> matched_entities; bool player_matched=false;
    Node3D *raw_root = memnew(Node3D); raw_root->set_name("RMPA Raw Points"); raw_root->set_meta(SNAME("rmpa_imported"),true); p_project->add_child(raw_root); raw_root->set_owner(scene_owner);
    for (int si = 0; si < p_rmpa.spawns.size(); si++) {
        const Spawn &src = p_rmpa.spawns[si]; Node3D *target = nullptr;
        if (player && !player_matched && player->get_rmpa_name() == src.name) { target=player; player_matched=true; }
        if (!target) {
            for (int ei=0; ei<entities.size(); ei++) if (!_contains_index(matched_entities,ei) && entities[ei]->get_rmpa_name()==src.name) { target=entities[ei]; matched_entities.push_back(ei); break; }
        }
        Dictionary sb; sb["format"]="edf6-mission-rmpa-source-binding-v1"; sb["kind"]="spawn"; sb["record_offset"]=src.record_offset; sb["gid"]=src.gid; sb["source_name"]=src.name; sb["group_index"]=src.group_index; sb["group_name"]=src.group_name;
        if (target) {
            _apply_spawn_transform(target,src); _set_rmpa_binding(target,sb); target->set_meta(SNAME("rmpa_matched_spawn"),true);
            const String pending_suffix = " (RMPA pending)";
            if (String(target->get_name()).ends_with(pending_suffix)) target->set_name(String(target->get_name()).trim_suffix(pending_suffix));
            out.matched_spawns++;
        }
        else {
            EDF6MissionRMPASpawnPoint3D *raw = memnew(EDF6MissionRMPASpawnPoint3D); raw->set_name("RMPA Spawn - " + _safe_node_name(src.name,itos(si+1))); raw->set_spawn_id("rmpa_spawn_" + itos(si + 1)); raw->set_rmpa_name(src.name); raw->set_rmpa_group_name(src.group_name); raw->set_rmpa_gid(int(src.gid)); raw->set_rmpa_enabled(true); _apply_spawn_transform(raw,src); _set_rmpa_binding(raw,sb); raw->set_meta(SNAME("rmpa_imported"),true); raw_root->add_child(raw); raw->set_owner(scene_owner); out.raw_spawns++;
        }
    }
    // Groups whose place another node owns: several groups at one point, groups in an area or on a route.
    for (int ei = 0; ei < entities.size(); ei++) {
        EDF6MissionEntity3D *entity = entities[ei];
        if (entity->has_meta(SNAME("rmpa_matched_spawn"))) continue;
        const String names[5] = { entity->get_rmpa_name(), entity->get_area_id(), entity->get_route_id(), entity->get_special_spawn_location_expression(), entity->get_story_point_expression() };
        for (int k = 0; k < 5 && !entity->has_meta(SNAME("rmpa_shared_position")); k++) {
            const String name = names[k].strip_edges().trim_prefix("\"").trim_suffix("\"");
            if (name.is_empty()) continue;
            for (const Spawn &s : p_rmpa.spawns) {
                if (s.name != name) continue;
                _apply_spawn_transform(entity, s);
                entity->set_meta(SNAME("rmpa_shared_kind"), "spawn"); entity->set_meta(SNAME("rmpa_shared_text"), "the spawn point '" + name + "', which another group or point in the scene owns");
                entity->set_meta(SNAME("rmpa_shared_position"), entity->get_position());
                break;
            }
            for (int i = 0; i < p_rmpa.shapes.size() && !entity->has_meta(SNAME("rmpa_shared_position")); i++) {
                if (p_rmpa.shapes[i].name != name) continue;
                entity->set_position(p_rmpa.shapes[i].position);
                entity->set_meta(SNAME("rmpa_shared_kind"), "area"); entity->set_meta(SNAME("rmpa_shared_text"), "the area '" + name + "'");
                entity->set_meta(SNAME("rmpa_shared_position"), entity->get_position());
            }
            for (int i = 0; i < p_rmpa.routes.size() && !entity->has_meta(SNAME("rmpa_shared_position")); i++) {
                if (p_rmpa.routes[i].name != name || p_rmpa.routes[i].members.is_empty()) continue;
                const int wi = p_rmpa.routes[i].members[0];
                if (wi < 0 || wi >= p_rmpa.waypoints.size()) continue;
                entity->set_position(p_rmpa.waypoints[wi].position);
                entity->set_meta(SNAME("rmpa_shared_kind"), "route"); entity->set_meta(SNAME("rmpa_shared_text"), "the start of the route '" + name + "'");
                entity->set_meta(SNAME("rmpa_shared_position"), entity->get_position());
            }
            for (int i = 0; i < p_rmpa.waypoints.size() && !entity->has_meta(SNAME("rmpa_shared_position")); i++) { // scripts also name a route by its first point
                if (p_rmpa.waypoints[i].name != name) continue;
                entity->set_position(p_rmpa.waypoints[i].position);
                entity->set_meta(SNAME("rmpa_shared_kind"), "route"); entity->set_meta(SNAME("rmpa_shared_text"), "the route point '" + name + "'");
                entity->set_meta(SNAME("rmpa_shared_position"), entity->get_position());
            }
        }
        if (entity->has_meta(SNAME("rmpa_shared_position"))) {
            out.shared_groups++;
            if (String(entity->get_name()).ends_with(" (RMPA pending)")) entity->set_name(String(entity->get_name()).trim_suffix(" (RMPA pending)"));
        } else {
            out.unplaced_groups++;
        }
    }
    if (out.raw_spawns == 0) { p_project->remove_child(raw_root); memdelete(raw_root); }

    p_project->set_source_rmpa_path(p_rmpa.source_path); p_project->set_source_rmpa_sha256(p_rmpa.source_sha256);
    p_project->set_meta(SNAME("rmpa_import_route_count"), out.routes); p_project->set_meta(SNAME("rmpa_import_waypoint_count"), out.route_points); p_project->set_meta(SNAME("rmpa_import_shape_count"), out.areas); p_project->set_meta(SNAME("rmpa_import_matched_spawn_count"), out.matched_spawns); p_project->set_meta(SNAME("rmpa_import_raw_spawn_count"), out.raw_spawns);
    out.ok = true;
    return out;
}

EDF6MissionRMPAImporter::PatchExportResult EDF6MissionRMPAImporter::export_patched_file(EDF6MissionProject3D *p_project, const String &p_output_path) {
    PatchExportResult out;
    if (!p_project) { out.error = "No Mission Project V2 supplied."; return out; }
    if (p_project->get_source_mode() != "imported_lossless") { out.error = "RMPA patch export is only valid for imported_lossless missions."; return out; }
    const String source_path = p_project->get_source_rmpa_path();
    if (source_path.is_empty() || !FileAccess::exists(source_path)) { out.error = "Source MISSION.RMPA is missing: " + source_path; return out; }
    const String expected_sha = p_project->get_source_rmpa_sha256().to_lower();
    const String actual_sha = FileAccess::get_sha256(source_path).to_lower();
    if (expected_sha.is_empty() || actual_sha != expected_sha) { out.error = "Source MISSION.RMPA drifted since import. Refusing patch export. Expected " + expected_sha + ", got " + actual_sha; return out; }
    if (p_output_path.is_empty()) { out.error = "Output path is empty."; return out; }
    if (_windows_compare_path(p_output_path) == _windows_compare_path(source_path)) { out.error = "Refusing to overwrite the imported MISSION.RMPA source. Choose a separate output file."; return out; }

    const ParseResult source = parse_file(source_path);
    if (!source.valid) { out.error = "Source MISSION.RMPA no longer parses: " + source.error; return out; }
    if (source.camera_group_count != 0) { out.error = "Non-empty MISSION.RMPA camera section is not qualified for patch export."; return out; }

    Ref<FileAccess> f = FileAccess::open(source_path, FileAccess::READ);
    if (f.is_null()) { out.error = "Cannot open source MISSION.RMPA."; return out; }
    const uint64_t len = f->get_length();
    if (len > uint64_t(0x7fffffff)) { out.error = "MISSION.RMPA is unreasonably large for patch export."; return out; }
    PackedByteArray bytes; bytes.resize((int64_t)len);
    if (len > 0 && f->get_buffer(bytes.ptrw(), len) != len) { out.error = "Short read from source MISSION.RMPA."; return out; }

    _SpawnChanges changes;
    if (!_spawn_changes(p_project, changes, out.error)) return out;
    Vector<Node *> nodes; _collect_rmpa_bound_nodes(p_project, nodes);
    int bound_routes = 0, bound_waypoints = 0, bound_shapes = 0, bound_spawns = 0;
    Vector<int> seen_route_offsets, seen_waypoint_offsets, seen_shape_offsets, seen_spawn_offsets;
    Vector<BinaryPatch> patches;

    // New structural route/area nodes cannot be represented by fixed-width lossless patching.
    Node *routes_root = _find_child_named(p_project, SNAME("Routes"));
    Node *areas_root = _find_child_named(p_project, SNAME("Areas"));
    if (!routes_root || !areas_root) { out.error = "Imported mission is missing Routes/Areas roots."; return out; }
    for (int i = 0; i < routes_root->get_child_count(); i++) {
        EDF6MissionRoute3D *route = Object::cast_to<EDF6MissionRoute3D>(routes_root->get_child(i));
        Dictionary rb; if (route && !_binding_for_node(route, rb)) { out.error = "A new/unbound Route cannot be encoded by lossless fixed-width RMPA patch export yet."; return out; }
    }
    for (int i = 0; i < areas_root->get_child_count(); i++) {
        EDF6MissionArea3D *area = Object::cast_to<EDF6MissionArea3D>(areas_root->get_child(i));
        Dictionary ab; if (area && !_binding_for_node(area, ab)) { out.error = "A new/unbound Area cannot be encoded by lossless fixed-width RMPA patch export yet."; return out; }
    }

    for (Node *node : nodes) {
        if (changes.copies.find(node) >= 0) continue; // a copy at a point that is already there
        Dictionary binding;
        if (!_binding_for_node(node, binding)) { out.error = "Malformed rmpa_source_binding_json on node: " + String(node->get_name()); return out; }
        String kind;
        int record_offset = -1;
        if (!_binding_string_field(binding, SNAME("kind"), kind) || !_binding_int_field(binding, SNAME("record_offset"), record_offset)) { out.error = "RMPA source binding has invalid kind/record_offset types on node: " + String(node->get_name()); return out; }

        if (kind == "route") {
            if (seen_route_offsets.find(record_offset) >= 0) { out.error = "Duplicate imported RMPA route binding for record offset " + itos(record_offset) + "."; return out; }
            seen_route_offsets.push_back(record_offset);
            bound_routes++;
            EDF6MissionRoute3D *route = Object::cast_to<EDF6MissionRoute3D>(node);
            const Route *src = _find_route_at(source, record_offset);
            if (!route || !src) { out.error = "Route source binding does not resolve to the imported RMPA record."; return out; }
            if (route->get_rmpa_name() != src->name) { out.error = "Changing an imported route RMPA name requires string-table rebuild and is not lossless-patchable yet: " + src->name; return out; }
            Vector<int> current_members;
            for (int ci = 0; ci < route->get_child_count(); ci++) {
                EDF6MissionRoutePoint3D *pt = Object::cast_to<EDF6MissionRoutePoint3D>(route->get_child(ci));
                if (!pt) continue;
                Dictionary pb;
                String point_kind;
                int point_record_offset = -1, global_index = -1;
                if (!_binding_for_node(pt, pb) || !_binding_string_field(pb, SNAME("kind"), point_kind) || point_kind != "waypoint" ||
                        !_binding_int_field(pb, SNAME("record_offset"), point_record_offset) || !_binding_int_field(pb, SNAME("global_index"), global_index) ||
                        global_index < 0 || global_index >= source.waypoints.size() || source.waypoints[global_index].record_offset != point_record_offset) {
                    out.error = "A Route Point has an invalid/non-bijective imported waypoint binding; fixed-width export refuses structural ambiguity."; return out;
                }
                current_members.push_back(global_index);
            }
            if (current_members.size() != src->members.size()) { out.error = "Imported route membership count changed; structural RMPA rewrite is not enabled yet."; return out; }
            for (int i = 0; i < current_members.size(); i++) if (current_members[i] != src->members[i]) { out.error = "Imported route membership/order changed; structural RMPA rewrite is not enabled yet."; return out; }
            continue;
        }

        if (kind == "waypoint") {
            if (seen_waypoint_offsets.find(record_offset) >= 0) { out.error = "Duplicate imported RMPA waypoint binding for record offset " + itos(record_offset) + "."; return out; }
            seen_waypoint_offsets.push_back(record_offset);
            bound_waypoints++;
            EDF6MissionRoutePoint3D *pt = Object::cast_to<EDF6MissionRoutePoint3D>(node);
            const Waypoint *src = _find_waypoint_at(source, record_offset);
            if (!pt || !src) { out.error = "Waypoint source binding does not resolve to the imported RMPA record."; return out; }
            if (pt->get_rmpa_name() != src->name) { out.error = "Changing an imported waypoint RMPA name requires string-table rebuild and is not lossless-patchable yet: " + src->name; return out; }
            if (!_same_float(pt->get_width(), src->width)) { out.error = "Changing imported waypoint width requires string-table rewrite and is not lossless-patchable yet: " + src->name; return out; }
            String err;
            const Vector3 pos = pt->get_global_position();
            if (!_same_vec3(pos, src->position)) {
                const int before = patches.size(); if (!_add_vec3_patch(patches, bytes, record_offset + 0x18, pos, "waypoint.position", err)) { out.error = err; return out; }
                if (patches.size() > before) out.waypoint_patch_count++;
            }
            continue;
        }

        if (kind == "shape") {
            if (seen_shape_offsets.find(record_offset) >= 0) { out.error = "Duplicate imported RMPA shape binding for record offset " + itos(record_offset) + "."; return out; }
            seen_shape_offsets.push_back(record_offset);
            bound_shapes++;
            EDF6MissionArea3D *area = Object::cast_to<EDF6MissionArea3D>(node);
            const Shape *src = _find_shape_at(source, record_offset);
            if (!area || !src) { out.error = "Shape source binding does not resolve to the imported RMPA record."; return out; }
            if (area->get_rmpa_name() != src->name || area->get_shape_type() != src->type) { out.error = "Changing imported shape name/type requires string-table rebuild and is not lossless-patchable yet: " + src->name; return out; }
            String err; const int p = src->payload_offset; const int before = patches.size();
            const Vector3 pos = area->get_global_position();
            if (!_same_vec3(pos,src->position) && !_add_vec3_patch(patches,bytes,p,pos,"shape.position",err)) { out.error=err; return out; }
            if (!_same_vec3(area->get_box_size(),src->box_size) && !_add_vec3_patch(patches,bytes,p+0x10,area->get_box_size(),"shape.box_size",err)) { out.error=err; return out; }
            if (!_same_float(area->get_rectangle_angle(),src->angle) && !_add_float_patch(patches,bytes,p+0x24,area->get_rectangle_angle(),"shape.angle",err)) { out.error=err; return out; }
            if (!_same_float(area->get_diameter(),src->diameter) && !_add_float_patch(patches,bytes,p+0x30,area->get_diameter(),"shape.diameter",err)) { out.error=err; return out; }
            if (!_same_float(area->get_height(),src->height) && !_add_float_patch(patches,bytes,p+0x34,area->get_height(),"shape.height",err)) { out.error=err; return out; }
            if (patches.size() > before) out.shape_patch_count++;
            continue;
        }

        if (kind == "spawn") {
            if (seen_spawn_offsets.find(record_offset) >= 0) { out.error = "Duplicate imported RMPA spawn binding for record offset " + itos(record_offset) + "."; return out; }
            seen_spawn_offsets.push_back(record_offset);
            bound_spawns++;
            Node3D *spatial = Object::cast_to<Node3D>(node);
            const Spawn *src = _find_spawn_at(source, record_offset);
            if (!spatial || !src) { out.error = "Spawn source binding does not resolve to the imported RMPA record."; return out; }
            if (EDF6MissionPlayerStart3D *player = Object::cast_to<EDF6MissionPlayerStart3D>(node)) {
                if (player->get_rmpa_name() != src->name) { out.error = "Changing imported player spawn name requires string-table rebuild and is not lossless-patchable yet."; return out; }
            }
            if (EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(node)) {
                if (entity->get_rmpa_name() != src->name) { out.error = "Changing imported entity spawn name requires string-table rebuild and is not lossless-patchable yet: " + src->name; return out; }
            }
            const Vector3 pos = spatial->get_global_position();
            const Vector3 original_dir = src->p2 - src->p1;
            Vector3 p2 = pos;
            bool exact = false; Vector3 exact_offset;
            if (EDF6MissionPlayerStart3D *n = Object::cast_to<EDF6MissionPlayerStart3D>(node)) { exact=n->is_rmpa_use_exact_p2_offset(); exact_offset=n->get_rmpa_p2_offset(); }
            else if (EDF6MissionEntity3D *n = Object::cast_to<EDF6MissionEntity3D>(node)) { exact=n->is_rmpa_use_exact_p2_offset(); exact_offset=n->get_rmpa_p2_offset(); }
            else if (EDF6MissionRMPASpawnPoint3D *n = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(node)) { exact=n->is_rmpa_use_exact_p2_offset(); exact_offset=n->get_rmpa_p2_offset(); }
            // p1 + (p2 - p1) is not always p2 in 32-bit floats.
            if (exact && pos == src->p1 && exact_offset == original_dir) p2 = src->p2;
            else if (exact) p2 += exact_offset;
            else if (original_dir.length_squared() > 0.000001f) p2 += _node_forward(spatial) * original_dir.length();
            String err; const int before = patches.size();
            if (!_same_vec3(pos,src->p1) && !_add_vec3_patch(patches,bytes,record_offset+4,pos,"spawn.position",err)) { out.error=err; return out; }
            if (!_same_vec3(p2,src->p2) && !_add_vec3_patch(patches,bytes,record_offset+0x14,p2,"spawn.direction_point",err)) { out.error=err; return out; }
            if (patches.size() > before) out.spawn_patch_count++;
            continue;
        }

        out.error = "Unknown RMPA source binding kind on node: " + String(node->get_name()) + " (" + kind + ")"; return out;
    }

    for (const Spawn &s : source.spawns) if (seen_spawn_offsets.find(s.record_offset) < 0 && changes.kept.find(s.name) >= 0) bound_spawns++;
    if (bound_routes != source.routes.size() || bound_waypoints != source.waypoints.size() || bound_shapes != source.shapes.size() || bound_spawns != source.spawns.size()) {
        out.error = "Imported RMPA structure changed (deleted/unbound records). Lossless fixed-width export refuses structural edits. Source routes/points/shapes/spawns=" + itos(source.routes.size()) + "/" + itos(source.waypoints.size()) + "/" + itos(source.shapes.size()) + "/" + itos(source.spawns.size()) + ", bound=" + itos(bound_routes) + "/" + itos(bound_waypoints) + "/" + itos(bound_shapes) + "/" + itos(bound_spawns) + ".";
        return out;
    }

    _sort_patches(patches);
    int previous_end = -1;
    for (const BinaryPatch &patch : patches) {
        if (patch.offset < previous_end) { out.error = "Overlapping RMPA binary patches detected; refusing export."; return out; }
        previous_end = patch.offset + patch.bytes.size();
        for (int i = 0; i < patch.bytes.size(); i++) bytes.ptrw()[patch.offset + i] = patch.bytes[i];
    }

    Ref<FileAccess> dst = FileAccess::open(p_output_path, FileAccess::WRITE);
    if (dst.is_null()) { out.error = "Cannot create patched MISSION.RMPA output: " + p_output_path; return out; }
    if (!dst->store_buffer(bytes) || dst->get_error() != OK) { out.error = "Failed writing patched MISSION.RMPA."; return out; }
    dst.unref();

    // Fixed-width numeric patches cannot alter any pointer/count topology; still reparse the final file as a corruption guard.
    const ParseResult reparsed = parse_file(p_output_path);
    if (!reparsed.valid) { out.error = "Patched MISSION.RMPA failed structural reparse: " + reparsed.error; return out; }

    out.ok = true;
    out.output_path = p_output_path;
    out.source_sha256 = actual_sha;
    out.output_sha256 = FileAccess::get_sha256(p_output_path).to_lower();
    out.patch_count = patches.size();
    return out;
}



namespace {

static bool _rmpa_scene_requires_structural_rebuild(EDF6MissionProject3D *p_project, const EDF6MissionRMPAImporter::ParseResult &p_source, bool &r_required, String &r_error) {
    r_required = false;
    Vector<EDF6MissionRoute3D *> routes;
    Vector<EDF6MissionArea3D *> areas;
    Vector<EDF6MissionMapObjectReference3D *> map_refs;
    Vector<EDF6MissionRMPASpawnPoint3D *> raw_spawns;
    _collect_rmpa_structural_nodes(p_project, routes, areas, map_refs, raw_spawns);

    int bound_routes = 0;
    int bound_waypoints = 0;
    int bound_shapes = 0;
    int bound_spawns = 0;

    for (EDF6MissionRoute3D *route : routes) {
        int route_offset = -1;
        const bool bound = _binding_kind_offset(route, "route", route_offset);
        if (!bound || !route->is_rmpa_enabled()) { r_required = true; }
        const EDF6MissionRMPAImporter::Route *src = bound ? _find_route_at(p_source, route_offset) : nullptr;
        if (bound && !src) { r_error = "Imported route binding no longer resolves to source RMPA."; return false; }
        if (src) {
            bound_routes++;
            if (route->get_rmpa_name() != src->name) r_required = true;
        }
        Vector<int> current_members;
        Vector<EDF6MissionRoutePoint3D *> enabled_points;
        bool route_topology_comparable = bound && route->is_rmpa_enabled();
        for (int ci = 0; ci < route->get_child_count(); ci++) {
            EDF6MissionRoutePoint3D *point = Object::cast_to<EDF6MissionRoutePoint3D>(route->get_child(ci));
            if (!point) continue;
            int point_offset = -1;
            Dictionary binding;
            const bool point_bound = _binding_kind_offset(point, "waypoint", point_offset, &binding);
            if (!point_bound || !point->is_rmpa_enabled()) { r_required = true; route_topology_comparable = false; }
            if (point_bound) {
                const EDF6MissionRMPAImporter::Waypoint *wp = _find_waypoint_at(p_source, point_offset);
                int global_index = -1;
                if (!wp || !_binding_int_field(binding, SNAME("global_index"), global_index) || global_index < 0 || global_index >= p_source.waypoints.size()) {
                    r_error = "Imported waypoint binding no longer resolves bijectively to source RMPA.";
                    return false;
                }
                bound_waypoints++;
                if (point->get_rmpa_name() != wp->name || !_same_float(point->get_width(), wp->width) || point->get_rmpa_gid() != int(wp->gid)) r_required = true;
                if (point->is_rmpa_enabled()) { current_members.push_back(global_index); enabled_points.push_back(point); }
            }
        }
        if (src && current_members != src->members) r_required = true;
        if (src && route_topology_comparable && current_members == src->members) {
            const String mode = route->get_topology_mode();
            if (mode == "linear") {
                for (int i = 0; i < current_members.size(); i++) {
                    Vector<int> desired;
                    if (i + 1 < current_members.size()) desired.push_back(current_members[i + 1]);
                    if (p_source.waypoints[current_members[i]].next != desired) { r_required = true; break; }
                }
            } else if (mode == "explicit") {
                Vector<String> point_ids;
                for (EDF6MissionRoutePoint3D *point : enabled_points) {
                    const String point_id = point->get_point_id().strip_edges();
                    if (point_id.is_empty() || point_ids.find(point_id) >= 0) { r_error = "Explicit route '" + route->get_rmpa_name() + "' has duplicate/empty point_id."; return false; }
                    point_ids.push_back(point_id);
                }
                for (int i = 0; i < enabled_points.size(); i++) {
                    Vector<int> desired; Vector<String> seen_next; const PackedStringArray next_ids = enabled_points[i]->get_next_point_ids();
                    for (int k = 0; k < next_ids.size(); k++) {
                        const String target_id = next_ids[k].strip_edges();
                        const int local_target = point_ids.find(target_id);
                        if (local_target < 0) { r_error = "Explicit route point '" + point_ids[i] + "' references missing next point '" + target_id + "'."; return false; }
                        if (seen_next.find(target_id) >= 0) { r_error = "Explicit route point '" + point_ids[i] + "' contains duplicate next reference '" + target_id + "'."; return false; }
                        seen_next.push_back(target_id); desired.push_back(current_members[local_target]);
                    }
                    if (p_source.waypoints[current_members[i]].next != desired) { r_required = true; break; }
                }
            } else if (mode != "source") {
                r_error = "Route has unsupported topology mode: " + mode; return false;
            }
        }
    }

    Vector<String> active_shape_names;
    for (EDF6MissionArea3D *area : areas) {
        int offset = -1;
        const bool bound = _binding_kind_offset(area, "shape", offset);
        if (!bound || !area->is_rmpa_enabled()) { r_required = true; }
        if (bound) {
            const EDF6MissionRMPAImporter::Shape *src = _find_shape_at(p_source, offset);
            if (!src) { r_error = "Imported shape binding no longer resolves to source RMPA."; return false; }
            bound_shapes++;
            if (area->get_rmpa_name() != src->name || area->get_shape_type() != src->type || area->get_rmpa_group_name() != src->group_name || area->get_rmpa_gid() != int(src->gid)) r_required = true;
        }
        if (area->is_rmpa_enabled()) active_shape_names.push_back(area->get_rmpa_name().strip_edges());
    }

    // Map Object References are mission-owned RMPA shapes derived from a
    // verified Map Studio placement. They never patch an opaque source row in
    // place: adding one to Imported Lossless (or imported-origin Expert) is an
    // explicit structural RMPA edit, so force the qualified structural writer.
    Vector<String> map_ref_names;
    for (EDF6MissionMapObjectReference3D *map_ref : map_refs) {
        r_required = true;
        const String name = map_ref->get_rmpa_name().strip_edges();
        const String group_name = map_ref->get_rmpa_group_name().strip_edges();
        const String shape_type = map_ref->get_shape_type();
        if (map_ref->get_map_family() != p_project->get_map_family()) { r_error = "Map object reference belongs to a different map_family: " + map_ref->get_reference_id(); return false; }
        if (map_ref->get_map_role() != "authored_static" && map_ref->get_map_role() != "native_prop") { r_error = "Map object reference does not target a scriptable Map Studio prop role: " + map_ref->get_reference_id(); return false; }
        if (map_ref->get_map_instance_id().strip_edges().is_empty() || map_ref->get_map_asset_id().strip_edges().is_empty() || map_ref->get_workspace_manifest_sha256().length() != 64) { r_error = "Map object reference has incomplete verified Map Studio binding: " + map_ref->get_reference_id(); return false; }
        if (name.is_empty() || group_name.is_empty() || active_shape_names.find(name) >= 0 || map_ref_names.find(name) >= 0) { r_error = "Map object reference has empty/duplicate RMPA shape name/group: " + map_ref->get_reference_id(); return false; }
        if (shape_type != "Rectangle" && shape_type != "Cylinder" && shape_type != "Sphere") { r_error = "Map object reference has unsupported RMPA shape type: " + map_ref->get_reference_id(); return false; }
        const Vector3 position = map_ref->get_global_position();
        const Vector3 size = map_ref->get_box_size();
        if (!Math::is_finite(position.x) || !Math::is_finite(position.y) || !Math::is_finite(position.z) ||
                !Math::is_finite(size.x) || !Math::is_finite(size.y) || !Math::is_finite(size.z) ||
                !Math::is_finite(map_ref->get_rectangle_angle()) || !Math::is_finite(map_ref->get_diameter()) || !Math::is_finite(map_ref->get_height())) {
            r_error = "Map object reference contains non-finite RMPA geometry: " + map_ref->get_reference_id(); return false;
        }
        if (shape_type == "Rectangle" && (size.x <= 0.0f || size.y <= 0.0f || size.z <= 0.0f)) { r_error = "Map object Rectangle reference requires positive dimensions: " + map_ref->get_reference_id(); return false; }
        if ((shape_type == "Cylinder" || shape_type == "Sphere") && (map_ref->get_diameter() <= 0.0f || map_ref->get_height() <= 0.0f)) { r_error = "Map object Cylinder/Sphere reference requires positive dimensions: " + map_ref->get_reference_id(); return false; }
        map_ref_names.push_back(name);
    }

    _SpawnChanges changes;
    if (!_spawn_changes(p_project, changes, r_error) || !_check_shared_positions(p_project, changes.own_points, r_error)) return false;
    for (const String &point : changes.points) if (!point.is_empty()) r_required = true;
    Vector<int> seen_spawns;
    Vector<Node *> bound_nodes;
    _collect_rmpa_bound_nodes(p_project, bound_nodes);
    for (Node *node : bound_nodes) {
        int offset = -1;
        if (changes.copies.find(node) >= 0 || !_binding_kind_offset(node, "spawn", offset)) continue;
        seen_spawns.push_back(offset);
        const EDF6MissionRMPAImporter::Spawn *src = _find_spawn_at(p_source, offset);
        if (!src) { r_error = "Imported spawn binding no longer resolves to source RMPA."; return false; }
        bound_spawns++;
        if (EDF6MissionRMPASpawnPoint3D *raw = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(node)) {
            if (!raw->is_rmpa_enabled() || raw->get_rmpa_name() != src->name || raw->get_rmpa_group_name() != src->group_name || raw->get_rmpa_gid() != int(src->gid)) r_required = true;
        } else if (EDF6MissionPlayerStart3D *player = Object::cast_to<EDF6MissionPlayerStart3D>(node)) {
            if (player->get_rmpa_name() != src->name || player->get_rmpa_group_name() != src->group_name) r_required = true;
        } else if (EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(node)) {
            if (entity->get_rmpa_name() != src->name || entity->get_rmpa_group_name() != src->group_name) r_required = true;
        }
    }

    for (const EDF6MissionRMPAImporter::Spawn &s : p_source.spawns) if (seen_spawns.find(s.record_offset) < 0 && changes.kept.find(s.name) >= 0) bound_spawns++;
    if (bound_routes != p_source.routes.size() || bound_waypoints != p_source.waypoints.size() ||
            bound_shapes != p_source.shapes.size() || bound_spawns != p_source.spawns.size()) {
        r_required = true;
    }
    return true;
}

struct _PendingStructuralRoute {
    bool source_bound = false;
    bool preserve_source_topology = false;
    int source_route_index = -1;
    String route_id;
    String topology_mode = "source";
    Vector<int> old_indices;
    Vector<int> new_indices;
    Vector<String> point_ids;
    Vector<PackedStringArray> next_point_ids;
};

static int _find_source_route_index(const EDF6MissionRMPAImporter::ParseResult &p_source, int p_record_offset) {
    for (int i = 0; i < p_source.routes.size(); i++) if (p_source.routes[i].record_offset == p_record_offset) return i;
    return -1;
}

static int _find_source_waypoint_index(const EDF6MissionRMPAImporter::ParseResult &p_source, int p_record_offset) {
    for (int i = 0; i < p_source.waypoints.size(); i++) if (p_source.waypoints[i].record_offset == p_record_offset) return i;
    return -1;
}

static int _find_or_add_shape_group(EDF6MissionRMPAFormat::Model &r_model, const String &p_name) {
    for (int i = 0; i < r_model.shape_groups.size(); i++) if (r_model.shape_groups[i].name == p_name) return i;
    EDF6MissionRMPAFormat::ShapeGroup g; g.name = p_name; r_model.shape_groups.push_back(g); return r_model.shape_groups.size() - 1;
}

static int _find_or_add_spawn_group(EDF6MissionRMPAFormat::Model &r_model, const String &p_name) {
    for (int i = 0; i < r_model.spawn_groups.size(); i++) if (r_model.spawn_groups[i].name == p_name) return i;
    EDF6MissionRMPAFormat::SpawnGroup g; g.name = p_name; r_model.spawn_groups.push_back(g); return r_model.spawn_groups.size() - 1;
}

static bool _structural_rebuild_rmpa(EDF6MissionProject3D *p_project, const EDF6MissionRMPAImporter::ParseResult &p_source,
        const String &p_output_path, EDF6MissionRMPAImporter::PatchExportResult &r_out) {
    String source_ac;
    _read_source_ac_text(p_project, source_ac);

    EDF6MissionRMPAFormat::Model model;
    for (const String &name : p_source.shape_group_names) { EDF6MissionRMPAFormat::ShapeGroup g; g.name = name; model.shape_groups.push_back(g); }
    for (const String &name : p_source.spawn_group_names) { EDF6MissionRMPAFormat::SpawnGroup g; g.name = name; model.spawn_groups.push_back(g); }

    uint32_t next_gid = _max_source_gid(p_source) + 1;
    if (next_gid == 0) { r_out.error = "Source RMPA already consumes the maximum GID; cannot allocate structural records."; return false; }
    Vector<uint32_t> new_gids;
    auto alloc_new_gid = [&](int requested, uint32_t &gid, const String &context) -> bool {
        return _allocate_gid(new_gids, next_gid, requested, gid, r_out.error, context);
    };

    Vector<EDF6MissionRoute3D *> routes;
    Vector<EDF6MissionArea3D *> areas;
    Vector<EDF6MissionMapObjectReference3D *> map_refs;
    Vector<EDF6MissionRMPASpawnPoint3D *> raw_spawns;
    _collect_rmpa_structural_nodes(p_project, routes, areas, map_refs, raw_spawns);

    Vector<int> old_to_new;
    old_to_new.resize(p_source.waypoints.size());
    for (int i = 0; i < old_to_new.size(); i++) old_to_new.write[i] = -1;
    Vector<uint8_t> old_waypoint_was_member;
    old_waypoint_was_member.resize(p_source.waypoints.size());
    for (int i = 0; i < old_waypoint_was_member.size(); i++) old_waypoint_was_member.write[i] = 0;
    for (const auto &route : p_source.routes) for (int wi : route.members) if (wi >= 0 && wi < old_waypoint_was_member.size()) old_waypoint_was_member.write[wi] = 1;

    Vector<_PendingStructuralRoute> pending_routes;
    Vector<int> seen_source_routes;
    Vector<int> seen_source_waypoints;

    for (EDF6MissionRoute3D *route_node : routes) {
        int source_route_offset = -1;
        const bool route_bound = _binding_kind_offset(route_node, "route", source_route_offset);
        const int source_route_index = route_bound ? _find_source_route_index(p_source, source_route_offset) : -1;
        if (route_bound && source_route_index < 0) { r_out.error = "Route binding is stale during structural rebuild."; return false; }
        if (!route_node->is_rmpa_enabled()) {
            if (route_bound) {
                seen_source_routes.push_back(source_route_index);
                const auto &src = p_source.routes[source_route_index];
                if (_source_ac_mentions_rmpa_name(source_ac, src.name)) { r_out.error = "Cannot disable imported route '" + src.name + "' because source MISSION.AC still references that RMPA name."; return false; }
            }
            continue;
        }

        EDF6MissionRMPAFormat::RouteGroup route;
        route.name = route_node->get_rmpa_name().strip_edges();
        if (route.name.is_empty()) { r_out.error = "Enabled RMPA route has an empty name."; return false; }
        _PendingStructuralRoute pending;
        pending.source_bound = route_bound;
        pending.source_route_index = source_route_index;
        pending.route_id = route_node->get_route_id().strip_edges();
        if (pending.route_id.is_empty()) pending.route_id = route.name;
        pending.topology_mode = route_node->get_topology_mode();
        if (pending.topology_mode != "source" && pending.topology_mode != "linear" && pending.topology_mode != "explicit") { r_out.error = "Route '" + route.name + "' has unsupported topology mode."; return false; }
        if (!route_bound && pending.topology_mode == "source") { r_out.error = "New/unbound route '" + route.name + "' must choose Linear or Explicit topology before structural export."; return false; }
        if (route_bound) {
            seen_source_routes.push_back(source_route_index);
            const auto &src = p_source.routes[source_route_index];
            if (route.name != src.name && _source_ac_mentions_rmpa_name(source_ac, src.name)) { r_out.error = "Cannot rename imported route '" + src.name + "' because source MISSION.AC still references that RMPA name."; return false; }
        }

        for (int ci = 0; ci < route_node->get_child_count(); ci++) {
            EDF6MissionRoutePoint3D *point = Object::cast_to<EDF6MissionRoutePoint3D>(route_node->get_child(ci));
            if (!point) continue;
            int source_point_offset = -1;
            Dictionary point_binding;
            const bool point_bound = _binding_kind_offset(point, "waypoint", source_point_offset, &point_binding);
            const int old_index = point_bound ? _find_source_waypoint_index(p_source, source_point_offset) : -1;
            if (point_bound && old_index < 0) { r_out.error = "Waypoint binding is stale during structural rebuild."; return false; }
            if (!point->is_rmpa_enabled()) {
                if (point_bound) {
                    seen_source_waypoints.push_back(old_index);
                    const auto &src = p_source.waypoints[old_index];
                    if (_source_ac_mentions_rmpa_name(source_ac, src.name)) { r_out.error = "Cannot disable imported waypoint '" + src.name + "' because source MISSION.AC still references that RMPA name."; return false; }
                }
                continue;
            }

            EDF6MissionRMPAFormat::Waypoint waypoint;
            waypoint.name = point->get_rmpa_name().strip_edges();
            waypoint.position = point->get_global_position();
            waypoint.width = point->get_width();
            if (waypoint.name.is_empty() && !(point_bound && p_source.waypoints[old_index].name.is_empty())) { r_out.error = "Enabled RMPA waypoint has an empty name."; return false; }
            if (point_bound) {
                const auto &src = p_source.waypoints[old_index];
                seen_source_waypoints.push_back(old_index);
                if (point->get_rmpa_gid() != 0 && point->get_rmpa_gid() != int(src.gid)) { r_out.error = "Changing GID on an imported waypoint is not qualified; duplicate it to create a new record instead."; return false; }
                if (waypoint.name != src.name && _source_ac_mentions_rmpa_name(source_ac, src.name)) { r_out.error = "Cannot rename imported waypoint '" + src.name + "' because source MISSION.AC still references that RMPA name."; return false; }
                if (old_to_new[old_index] >= 0) { r_out.error = "A source waypoint is represented more than once in the structural scene; shared route membership editing is not qualified yet."; return false; }
                waypoint.gid = src.gid;
            } else {
                if (!alloc_new_gid(point->get_rmpa_gid(), waypoint.gid, "new waypoint '" + waypoint.name + "'")) return false;
            }
            const int new_index = model.waypoints.size();
            model.waypoints.push_back(waypoint);
            route.members.push_back(new_index);
            pending.old_indices.push_back(old_index);
            pending.new_indices.push_back(new_index);
            pending.point_ids.push_back(point->get_point_id().strip_edges());
            pending.next_point_ids.push_back(point->get_next_point_ids());
            if (point_bound) old_to_new.write[old_index] = new_index;
        }

        if (route_bound) {
            const auto &src = p_source.routes[source_route_index];
            bool unchanged = pending.old_indices.size() == src.members.size();
            if (unchanged) for (int i = 0; i < src.members.size(); i++) if (pending.old_indices[i] != src.members[i]) { unchanged = false; break; }
            pending.preserve_source_topology = pending.topology_mode == "source" && unchanged;
            if (pending.topology_mode == "source" && !unchanged && !_source_route_is_linear(p_source, src)) {
                r_out.error = "Route '" + src.name + "' has non-linear source topology. Materialize Explicit topology before changing membership/order so Mission Studio can preserve branches and loops by stable point ID.";
                return false;
            }
        }
        model.route_groups.push_back(route);
        pending_routes.push_back(pending);
    }

    // Preserve source waypoints that were never surfaced through a route group.
    for (int old_index = 0; old_index < p_source.waypoints.size(); old_index++) {
        if (old_to_new[old_index] >= 0 || seen_source_waypoints.find(old_index) >= 0 || old_waypoint_was_member[old_index]) continue;
        const auto &src = p_source.waypoints[old_index];
        EDF6MissionRMPAFormat::Waypoint waypoint;
        waypoint.gid = src.gid; waypoint.name = src.name; waypoint.position = src.position; waypoint.width = src.width;
        old_to_new.write[old_index] = model.waypoints.size(); model.waypoints.push_back(waypoint);
    }

    // Resolve route topology only after every retained source waypoint has a new global index.
    // Explicit topology may connect across route groups. Local IDs remain backward-compatible;
    // authored cross-route references may use route_id::point_id, while native imported wp_<index>
    // IDs resolve globally when unique.
    auto resolve_structural_target = [&](int p_source_route, const String &p_target_raw, int &r_route, int &r_point, String &r_reason) -> bool {
        r_route = -1; r_point = -1; r_reason = String();
        const String target = p_target_raw.strip_edges();
        if (target.is_empty() || p_source_route < 0 || p_source_route >= pending_routes.size()) { r_reason = "empty/invalid target"; return false; }
        const _PendingStructuralRoute &source = pending_routes[p_source_route];
        const int local = source.point_ids.find(target);
        if (local >= 0) { r_route = p_source_route; r_point = local; return true; }
        const int sep = target.find("::");
        if (sep >= 0) {
            const String route_id = target.substr(0, sep).strip_edges();
            const String point_id = target.substr(sep + 2).strip_edges();
            int route_matches = 0;
            for (int ri = 0; ri < pending_routes.size(); ri++) {
                if (pending_routes[ri].route_id != route_id || pending_routes[ri].topology_mode != "explicit") continue;
                route_matches++;
                const int pi = pending_routes[ri].point_ids.find(point_id);
                if (pi >= 0) { r_route = ri; r_point = pi; }
            }
            if (route_matches == 1 && r_point >= 0) return true;
            r_route = -1; r_point = -1; r_reason = route_matches == 0 ? String("unknown route_id '") + route_id + "'" : String("unknown/ambiguous point_id '") + point_id + "' in route '" + route_id + "'"; return false;
        }
        int matches = 0;
        for (int ri = 0; ri < pending_routes.size(); ri++) {
            if (ri == p_source_route || pending_routes[ri].topology_mode != "explicit") continue;
            const int pi = pending_routes[ri].point_ids.find(target);
            if (pi >= 0) { r_route = ri; r_point = pi; matches++; }
        }
        if (matches == 1) return true;
        r_route = -1; r_point = -1; r_reason = matches == 0 ? String("missing point_id '") + target + "'" : String("ambiguous cross-route point_id '") + target + "'; use route_id::point_id"; return false;
    };
    for (int pi = 0; pi < pending_routes.size(); pi++) {
        const _PendingStructuralRoute &pending = pending_routes[pi];
        if (pending.preserve_source_topology) {
            for (int i = 0; i < pending.old_indices.size(); i++) {
                const int old_index = pending.old_indices[i];
                const int new_index = pending.new_indices[i];
                if (old_index < 0) { r_out.error = "Internal structural route mapping error."; return false; }
                for (int old_next : p_source.waypoints[old_index].next) {
                    if (old_next < 0 || old_next >= old_to_new.size() || old_to_new[old_next] < 0) {
                        r_out.error = "Preserved source topology points to a waypoint removed by structural edits. Materialize Explicit topology and reconnect the route first.";
                        return false;
                    }
                    model.waypoints.write[new_index].next_global.push_back(old_to_new[old_next]);
                }
            }
        } else if (pending.topology_mode == "explicit") {
            Vector<String> seen_ids;
            for (int i = 0; i < pending.point_ids.size(); i++) {
                const String point_id = pending.point_ids[i];
                if (point_id.is_empty() || seen_ids.find(point_id) >= 0) { r_out.error = "Explicit route has duplicate/empty point_id '" + point_id + "'."; return false; }
                seen_ids.push_back(point_id);
            }
            for (int i = 0; i < pending.new_indices.size(); i++) {
                Vector<String> seen_next;
                for (int k = 0; k < pending.next_point_ids[i].size(); k++) {
                    const String target_id = pending.next_point_ids[i][k].strip_edges();
                    int target_route = -1, target_point = -1; String target_reason;
                    if (!resolve_structural_target(pi, target_id, target_route, target_point, target_reason)) { r_out.error = "Explicit route point '" + pending.point_ids[i] + "' references invalid next point '" + target_id + "' (" + target_reason + ")."; return false; }
                    const int target_global = pending_routes[target_route].new_indices[target_point];
                    const String canonical_target = itos(target_global);
                    if (seen_next.find(canonical_target) >= 0) { r_out.error = "Explicit route point '" + pending.point_ids[i] + "' contains duplicate next reference '" + target_id + "'."; return false; }
                    seen_next.push_back(canonical_target);
                    model.waypoints.write[pending.new_indices[i]].next_global.push_back(target_global);
                }
            }
        } else {
            for (int i = 0; i + 1 < pending.new_indices.size(); i++) model.waypoints.write[pending.new_indices[i]].next_global.push_back(pending.new_indices[i + 1]);
        }
    }
    // Preserve topology for unsurfaced orphan source waypoints.
    for (int old_index = 0; old_index < p_source.waypoints.size(); old_index++) {
        if (old_waypoint_was_member[old_index] || old_to_new[old_index] < 0 || seen_source_waypoints.find(old_index) >= 0) continue;
        const int new_index = old_to_new[old_index];
        for (int old_next : p_source.waypoints[old_index].next) {
            if (old_next < 0 || old_next >= old_to_new.size() || old_to_new[old_next] < 0) { r_out.error = "Unsufaced source waypoint topology points to a removed waypoint."; return false; }
            model.waypoints.write[new_index].next_global.push_back(old_to_new[old_next]);
        }
    }

    // Source route nodes not represented in the scene are explicit deletions.
    for (int ri = 0; ri < p_source.routes.size(); ri++) {
        if (seen_source_routes.find(ri) >= 0) continue;
        if (_source_ac_mentions_rmpa_name(source_ac, p_source.routes[ri].name)) { r_out.error = "Imported route '" + p_source.routes[ri].name + "' is missing from the scene but source MISSION.AC still references it."; return false; }
    }

    Vector<int> seen_shape_offsets;
    for (EDF6MissionArea3D *area : areas) {
        int offset = -1;
        const bool bound = _binding_kind_offset(area, "shape", offset);
        const EDF6MissionRMPAImporter::Shape *src = bound ? _find_shape_at(p_source, offset) : nullptr;
        if (bound && !src) { r_out.error = "Shape binding is stale during structural rebuild."; return false; }
        if (bound) seen_shape_offsets.push_back(offset);
        if (!area->is_rmpa_enabled()) {
            if (src && _source_ac_mentions_rmpa_name(source_ac, src->name)) { r_out.error = "Cannot disable imported area '" + src->name + "' because source MISSION.AC still references it."; return false; }
            continue;
        }
        String group_name = area->get_rmpa_group_name().strip_edges();
        if (group_name.is_empty()) group_name = src ? src->group_name : "Mission Studio Areas";
        const int group_index = _find_or_add_shape_group(model, group_name);
        EDF6MissionRMPAFormat::Shape shape;
        shape.type = area->get_shape_type(); shape.name = area->get_rmpa_name().strip_edges();
        if (shape.type.is_empty() || (shape.name.is_empty() && !(src && src->name.is_empty()))) { r_out.error = "Enabled RMPA area requires non-empty type and name."; return false; }
        if (src) {
            if (area->get_rmpa_gid() != 0 && area->get_rmpa_gid() != int(src->gid)) { r_out.error = "Changing GID on an imported area is not qualified; duplicate it to create a new record instead."; return false; }
            if (shape.name != src->name && _source_ac_mentions_rmpa_name(source_ac, src->name)) { r_out.error = "Cannot rename imported area '" + src->name + "' because source MISSION.AC still references it."; return false; }
            shape.gid = src->gid; shape.payload = src->payload; shape.metadata_count = src->metadata_count;
        } else {
            if (!alloc_new_gid(area->get_rmpa_gid(), shape.gid, "new area '" + shape.name + "'")) return false;
            shape.metadata_count = 1;
            shape.payload = EDF6MissionRMPAFormat::make_shape_payload(area->get_global_position(), area->get_box_size(), area->get_rectangle_angle(), area->get_diameter(), area->get_height());
        }
        if (!EDF6MissionRMPAFormat::patch_shape_payload(shape.payload, area->get_global_position(), area->get_box_size(), area->get_rectangle_angle(), area->get_diameter(), area->get_height())) {
            r_out.error = "Area '" + shape.name + "' has invalid payload/numeric fields."; return false;
        }
        model.shape_groups.write[group_index].rows.push_back(shape);
    }

    Vector<String> emitted_shape_names;
    for (EDF6MissionArea3D *area : areas) if (area->is_rmpa_enabled()) emitted_shape_names.push_back(area->get_rmpa_name().strip_edges());
    for (EDF6MissionMapObjectReference3D *map_ref : map_refs) {
        EDF6MissionRMPAFormat::Shape shape;
        shape.type = map_ref->get_shape_type();
        shape.name = map_ref->get_rmpa_name().strip_edges();
        String group_name = map_ref->get_rmpa_group_name().strip_edges();
        if (group_name.is_empty()) group_name = "Mission Studio Areas";
        if (shape.name.is_empty() || emitted_shape_names.find(shape.name) >= 0) { r_out.error = "Map object reference has empty/duplicate RMPA shape name: " + map_ref->get_reference_id(); return false; }
        if (shape.type != "Rectangle" && shape.type != "Cylinder" && shape.type != "Sphere") { r_out.error = "Map object reference has unsupported RMPA shape type: " + map_ref->get_reference_id(); return false; }
        if (!alloc_new_gid(0, shape.gid, "map object reference '" + shape.name + "'")) return false;
        shape.metadata_count = map_ref->get_rmpa_metadata_count();
        shape.payload = EDF6MissionRMPAFormat::make_shape_payload(map_ref->get_global_position(), map_ref->get_box_size(), map_ref->get_rectangle_angle(), map_ref->get_diameter(), map_ref->get_height());
        if (!EDF6MissionRMPAFormat::patch_shape_payload(shape.payload, map_ref->get_global_position(), map_ref->get_box_size(), map_ref->get_rectangle_angle(), map_ref->get_diameter(), map_ref->get_height())) {
            r_out.error = "Map object reference '" + shape.name + "' has invalid RMPA shape geometry."; return false;
        }
        const int group_index = _find_or_add_shape_group(model, group_name);
        model.shape_groups.write[group_index].rows.push_back(shape);
        emitted_shape_names.push_back(shape.name);
    }

    for (const auto &src : p_source.shapes) {
        if (seen_shape_offsets.find(src.record_offset) >= 0) continue;
        if (_source_ac_mentions_rmpa_name(source_ac, src.name)) { r_out.error = "Imported area '" + src.name + "' is missing from the scene but source MISSION.AC still references it."; return false; }
    }

    Vector<int> seen_spawn_offsets;
    auto append_spawn = [&](Node3D *node, const String &name, const String &group_name, int requested_gid,
                                const EDF6MissionRMPAImporter::Spawn *src, int source_offset) -> bool {
        if (src) seen_spawn_offsets.push_back(source_offset);
        EDF6MissionRMPAFormat::Spawn spawn;
        spawn.name = name.strip_edges();
        if (spawn.name.is_empty()) { r_out.error = "Enabled RMPA spawn has an empty name."; return false; }
        if (src) {
            if (requested_gid != 0 && requested_gid != int(src->gid)) { r_out.error = "Changing GID on an imported spawn is not qualified; duplicate it to create a new record instead."; return false; }
            if (spawn.name != src->name && _source_ac_mentions_rmpa_name(source_ac, src->name)) { r_out.error = "Cannot rename imported spawn '" + src->name + "' because source MISSION.AC still references it."; return false; }
            spawn.gid = src->gid;
        } else if (!alloc_new_gid(requested_gid, spawn.gid, "new spawn '" + spawn.name + "'")) return false;
        spawn.p1 = node->get_global_position();
        bool exact = false; Vector3 exact_offset;
        if (EDF6MissionPlayerStart3D *n = Object::cast_to<EDF6MissionPlayerStart3D>(node)) { exact=n->is_rmpa_use_exact_p2_offset(); exact_offset=n->get_rmpa_p2_offset(); }
        else if (EDF6MissionEntity3D *n = Object::cast_to<EDF6MissionEntity3D>(node)) { exact=n->is_rmpa_use_exact_p2_offset(); exact_offset=n->get_rmpa_p2_offset(); }
        else if (EDF6MissionRMPASpawnPoint3D *n = Object::cast_to<EDF6MissionRMPASpawnPoint3D>(node)) { exact=n->is_rmpa_use_exact_p2_offset(); exact_offset=n->get_rmpa_p2_offset(); }
        if (exact) { spawn.p2 = spawn.p1 + exact_offset; }
        else {
            float length = 10.0f;
            if (src) { const float source_length = (src->p2 - src->p1).length(); if (source_length > 0.000001f) length = source_length; }
            else if (node->has_meta(SNAME("rmpa_forward_vector"))) { const Variant v = node->get_meta(SNAME("rmpa_forward_vector")); if (v.get_type() == Variant::VECTOR3) { const float stored = Vector3(v).length(); if (stored > 0.000001f) length = stored; } }
            spawn.p2 = spawn.p1 + _node_forward(node) * length;
        }
        const String final_group = group_name.strip_edges().is_empty() ? (src ? src->group_name : "Mission Studio Spawns") : group_name.strip_edges();
        const int gi = _find_or_add_spawn_group(model, final_group);
        model.spawn_groups.write[gi].rows.push_back(spawn);
        return true;
    };

    _SpawnChanges changes;
    if (!_spawn_changes(p_project, changes, r_out.error)) return false;
    Vector<Node *> bound_nodes;
    _collect_rmpa_bound_nodes(p_project, bound_nodes);
    for (Node *node : bound_nodes) {
        if (changes.copies.find(node) >= 0) continue; // its own point follows below
        if (Object::cast_to<EDF6MissionRMPASpawnPoint3D>(node)) continue; // handled below, including disabled state.
        int offset = -1;
        if (!_binding_kind_offset(node, "spawn", offset)) continue;
        const auto *src = _find_spawn_at(p_source, offset);
        if (!src) { r_out.error = "Spawn binding is stale during structural rebuild."; return false; }
        Node3D *spatial = Object::cast_to<Node3D>(node);
        if (!spatial) { r_out.error = "Bound RMPA spawn is not spatial."; return false; }
        String name = src->name; String group_name = src->group_name;
        if (EDF6MissionPlayerStart3D *player = Object::cast_to<EDF6MissionPlayerStart3D>(node)) { name = player->get_rmpa_name(); group_name = player->get_rmpa_group_name(); }
        else if (EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(node)) { name = entity->get_rmpa_name(); group_name = entity->get_rmpa_group_name(); }
        if (!append_spawn(spatial, name, group_name, int(src->gid), src, offset)) return false;
    }
    for (EDF6MissionRMPASpawnPoint3D *raw : raw_spawns) {
        int offset = -1;
        const bool bound = _binding_kind_offset(raw, "spawn", offset);
        const auto *src = bound ? _find_spawn_at(p_source, offset) : nullptr;
        if (bound && !src) { r_out.error = "RMPA-only spawn binding is stale during structural rebuild."; return false; }
        if (!raw->is_rmpa_enabled()) {
            if (src) {
                seen_spawn_offsets.push_back(offset);
                if (_source_ac_mentions_rmpa_name(source_ac, src->name)) { r_out.error = "Cannot disable imported spawn '" + src->name + "' because source MISSION.AC still references it."; return false; }
            }
            continue;
        }
        if (!append_spawn(raw, raw->get_rmpa_name(), raw->get_rmpa_group_name(), raw->get_rmpa_gid(), src, offset)) return false;
    }
    for (int i = 0; i < changes.copies.size(); i++) {
        EDF6MissionEntity3D *entity = Object::cast_to<EDF6MissionEntity3D>(changes.copies[i]);
        if (!entity || changes.points[i].is_empty()) continue;
        if (!append_spawn(entity, changes.points[i], entity->get_rmpa_group_name(), 0, nullptr, -1)) return false;
    }
    for (const auto &src : p_source.spawns) {
        if (seen_spawn_offsets.find(src.record_offset) >= 0) continue;
        if (changes.kept.find(src.name) >= 0) {
            EDF6MissionRMPAFormat::Spawn spawn;
            spawn.name = src.name; spawn.gid = src.gid; spawn.p1 = src.p1; spawn.p2 = src.p2;
            const int gi = _find_or_add_spawn_group(model, src.group_name);
            model.spawn_groups.write[gi].rows.push_back(spawn);
            continue;
        }
        if (_source_ac_mentions_rmpa_name(source_ac, src.name)) { r_out.error = "Imported spawn '" + src.name + "' is missing from the scene but source MISSION.AC still references it."; return false; }
    }

    const EDF6MissionRMPAFormat::BuildResult built = EDF6MissionRMPAFormat::build(model);
    if (!built.ok) { r_out.error = "Structural MISSION.RMPA rebuild failed: " + built.error; return false; }
    const PackedByteArray bytes = _vector_to_packed(built.bytes);
    Ref<FileAccess> dst = FileAccess::open(p_output_path, FileAccess::WRITE);
    if (dst.is_null()) { r_out.error = "Cannot create structurally rebuilt MISSION.RMPA output: " + p_output_path; return false; }
    if (!dst->store_buffer(bytes) || dst->get_error() != OK) { r_out.error = "Failed writing structurally rebuilt MISSION.RMPA."; return false; }
    dst.unref();

    const EDF6MissionRMPAImporter::ParseResult reparsed = EDF6MissionRMPAImporter::parse_file(p_output_path);
    if (!reparsed.valid) { r_out.error = "Structurally rebuilt MISSION.RMPA failed independent parser reparse: " + reparsed.error; return false; }
    r_out.ok = true;
    r_out.output_path = p_output_path;
    r_out.source_sha256 = p_source.source_sha256;
    r_out.output_sha256 = FileAccess::get_sha256(p_output_path).to_lower();
    r_out.structural_rebuild = true;
    r_out.export_mode = "structural_rebuild";
    r_out.rebuilt_routes = model.route_groups.size();
    r_out.rebuilt_waypoints = model.waypoints.size();
    int shape_count = 0; for (const auto &g : model.shape_groups) shape_count += g.rows.size();
    int spawn_count = 0; for (const auto &g : model.spawn_groups) spawn_count += g.rows.size();
    r_out.rebuilt_shapes = shape_count;
    r_out.rebuilt_spawns = spawn_count;
    return true;
}

} // namespace

EDF6MissionRMPAImporter::PatchExportResult EDF6MissionRMPAImporter::export_edited_file(EDF6MissionProject3D *p_project, const String &p_output_path) {
    PatchExportResult out;
    if (!p_project) { out.error = "No Mission Project V2 supplied."; return out; }
    if (p_project->get_source_mode() != "imported_lossless") { out.error = "RMPA edited export is only valid for imported_lossless missions."; return out; }
    const String source_path = p_project->get_source_rmpa_path();
    if (source_path.is_empty() || !FileAccess::exists(source_path)) { out.error = "Source MISSION.RMPA is missing: " + source_path; return out; }
    const String expected_sha = p_project->get_source_rmpa_sha256().to_lower();
    const String actual_sha = FileAccess::get_sha256(source_path).to_lower();
    if (expected_sha.is_empty() || actual_sha != expected_sha) { out.error = "Source MISSION.RMPA drifted since import. Refusing edited export. Expected " + expected_sha + ", got " + actual_sha; return out; }
    if (p_output_path.is_empty()) { out.error = "Output path is empty."; return out; }
    if (_windows_compare_path(p_output_path) == _windows_compare_path(source_path)) { out.error = "Refusing to overwrite the imported MISSION.RMPA source. Choose a separate output file."; return out; }
    const ParseResult source = parse_file(source_path);
    if (!source.valid) { out.error = "Source MISSION.RMPA no longer parses: " + source.error; return out; }
    if (source.camera_group_count != 0) { out.error = "Non-empty MISSION.RMPA camera section is not qualified for edited export."; return out; }

    bool structural = false;
    if (!_rmpa_scene_requires_structural_rebuild(p_project, source, structural, out.error)) return out;
    if (!structural) {
        out = export_patched_file(p_project, p_output_path);
        if (out.ok) out.export_mode = "fixed_width_patch";
        return out;
    }
    _structural_rebuild_rmpa(p_project, source, p_output_path, out);
    return out;
}
