#include "edf6_mission_rmpa_format.h"

#include "core/math/math_funcs.h"

namespace {

static int _align16(int p_value) { return (p_value + 15) & ~15; }

static void _write_be32(Vector<uint8_t> &r_out, int p_offset, uint32_t p_value) {
    uint8_t *w = r_out.ptrw();
    w[p_offset + 0] = uint8_t((p_value >> 24) & 0xff);
    w[p_offset + 1] = uint8_t((p_value >> 16) & 0xff);
    w[p_offset + 2] = uint8_t((p_value >> 8) & 0xff);
    w[p_offset + 3] = uint8_t(p_value & 0xff);
}

static void _write_le32(Vector<uint8_t> &r_out, int p_offset, uint32_t p_value) {
    uint8_t *w = r_out.ptrw();
    w[p_offset + 0] = uint8_t(p_value & 0xff);
    w[p_offset + 1] = uint8_t((p_value >> 8) & 0xff);
    w[p_offset + 2] = uint8_t((p_value >> 16) & 0xff);
    w[p_offset + 3] = uint8_t((p_value >> 24) & 0xff);
}

static void _write_be_float(Vector<uint8_t> &r_out, int p_offset, float p_value) {
    union {
        float f;
        uint32_t u;
    } v;
    v.f = p_value;
    _write_be32(r_out, p_offset, v.u);
}

static Vector<uint8_t> _utf16be_z(const String &p_text) {
    Char16String utf16 = p_text.utf16();
    Vector<uint8_t> out;
    out.resize((utf16.length() + 1) * 2);
    uint8_t *w = out.ptrw();
    for (int i = 0; i < utf16.length(); i++) {
        const uint16_t c = uint16_t(utf16[i]);
        w[i * 2] = uint8_t((c >> 8) & 0xff);
        w[i * 2 + 1] = uint8_t(c & 0xff);
    }
    w[utf16.length() * 2] = 0;
    w[utf16.length() * 2 + 1] = 0;
    return out;
}

static void _add_unique(Vector<String> &r_strings, const String &p_string) {
    if (r_strings.find(p_string) < 0) {
        r_strings.push_back(p_string);
    }
}

static int _string_offset(const Vector<String> &p_strings, const Vector<int> &p_offsets, const String &p_string) {
    const int index = p_strings.find(p_string);
    return index >= 0 ? p_offsets[index] : -1;
}

static bool _valid_index_vector(const Vector<int> &p_indices, int p_limit, String &r_error, const String &p_context) {
    for (int i = 0; i < p_indices.size(); i++) {
        if (p_indices[i] < 0 || p_indices[i] >= p_limit) {
            r_error = p_context + " references waypoint index outside the rebuilt file: " + itos(p_indices[i]);
            return false;
        }
    }
    return true;
}

} // namespace

String EDF6MissionRMPAFormat::format_width(float p_width) {
    // Keep the existing Mission Studio generated-output formatting stable while
    // remaining semantically equivalent to the independently recovered R1 profile.
    if (p_width < 0.0f) {
        return "-1.000000";
    }
    return String::num(p_width, 6);
}

Vector<uint8_t> EDF6MissionRMPAFormat::make_shape_payload(const Vector3 &p_position, const Vector3 &p_box_size, float p_angle, float p_diameter, float p_height) {
    Vector<uint8_t> payload;
    payload.resize(0x40);
    for (int i = 0; i < payload.size(); i++) {
        payload.write[i] = 0;
    }
    patch_shape_payload(payload, p_position, p_box_size, p_angle, p_diameter, p_height);
    return payload;
}

bool EDF6MissionRMPAFormat::patch_shape_payload(Vector<uint8_t> &r_payload, const Vector3 &p_position, const Vector3 &p_box_size, float p_angle, float p_diameter, float p_height) {
    if (r_payload.size() != 0x40 ||
            !Math::is_finite(p_position.x) || !Math::is_finite(p_position.y) || !Math::is_finite(p_position.z) ||
            !Math::is_finite(p_box_size.x) || !Math::is_finite(p_box_size.y) || !Math::is_finite(p_box_size.z) ||
            !Math::is_finite(p_angle) || !Math::is_finite(p_diameter) || !Math::is_finite(p_height)) {
        return false;
    }
    _write_be_float(r_payload, 0x00, p_position.x);
    _write_be_float(r_payload, 0x04, p_position.y);
    _write_be_float(r_payload, 0x08, p_position.z);
    _write_be_float(r_payload, 0x10, p_box_size.x);
    _write_be_float(r_payload, 0x14, p_box_size.y);
    _write_be_float(r_payload, 0x18, p_box_size.z);
    _write_be_float(r_payload, 0x24, p_angle);
    _write_be_float(r_payload, 0x30, p_diameter);
    _write_be_float(r_payload, 0x34, p_height);
    return true;
}

EDF6MissionRMPAFormat::BuildResult EDF6MissionRMPAFormat::build(const Model &p_model) {
    BuildResult result;

    for (int i = 0; i < p_model.waypoints.size(); i++) {
        const Waypoint &w = p_model.waypoints[i];
        if (!Math::is_finite(w.position.x) || !Math::is_finite(w.position.y) || !Math::is_finite(w.position.z) || !Math::is_finite(w.width)) {
            result.error = "MISSION.RMPA waypoint contains a non-finite numeric value.";
            return result;
        }
        if (!_valid_index_vector(w.next_global, p_model.waypoints.size(), result.error, "MISSION.RMPA waypoint '" + w.name + "'")) {
            return result;
        }
    }
    for (int i = 0; i < p_model.route_groups.size(); i++) {
        if (!_valid_index_vector(p_model.route_groups[i].members, p_model.waypoints.size(), result.error, "MISSION.RMPA route group '" + p_model.route_groups[i].name + "'")) {
            return result;
        }
    }
    for (int gi = 0; gi < p_model.shape_groups.size(); gi++) {
        for (int ri = 0; ri < p_model.shape_groups[gi].rows.size(); ri++) {
            const Shape &s = p_model.shape_groups[gi].rows[ri];
            if (!s.payload.is_empty() && s.payload.size() != 0x40) {
                result.error = "MISSION.RMPA shape payload must be exactly 0x40 bytes when supplied.";
                return result;
            }
            if (s.metadata_count != 0 && s.metadata_count != 1) {
                result.error = "MISSION.RMPA shape metadata_count outside proven 0/1 profile.";
                return result;
            }
        }
    }
    for (int gi = 0; gi < p_model.spawn_groups.size(); gi++) {
        for (int ri = 0; ri < p_model.spawn_groups[gi].rows.size(); ri++) {
            const Spawn &s = p_model.spawn_groups[gi].rows[ri];
            if (!Math::is_finite(s.p1.x) || !Math::is_finite(s.p1.y) || !Math::is_finite(s.p1.z) ||
                    !Math::is_finite(s.p2.x) || !Math::is_finite(s.p2.y) || !Math::is_finite(s.p2.z)) {
                result.error = "MISSION.RMPA spawn contains a non-finite numeric value.";
                return result;
            }
        }
    }

    Vector<String> strings;
    for (int i = 0; i < p_model.waypoints.size(); i++) {
        _add_unique(strings, format_width(p_model.waypoints[i].width));
    }
    bool has_shape_metadata = false;
    for (int gi = 0; gi < p_model.shape_groups.size(); gi++) {
        const ShapeGroup &g = p_model.shape_groups[gi];
        for (int ri = 0; ri < g.rows.size(); ri++) {
            _add_unique(strings, g.rows[ri].type);
            has_shape_metadata = has_shape_metadata || g.rows[ri].metadata_count == 1;
        }
    }
    if (has_shape_metadata) {
        _add_unique(strings, "Usage");
    }
    if (!p_model.waypoints.is_empty()) {
        _add_unique(strings, "rmpa_float_WayPointWidth");
    }
    for (int i = 0; i < p_model.route_groups.size(); i++) {
        _add_unique(strings, p_model.route_groups[i].name);
    }
    for (int i = 0; i < p_model.waypoints.size(); i++) {
        _add_unique(strings, p_model.waypoints[i].name);
    }
    for (int gi = 0; gi < p_model.shape_groups.size(); gi++) {
        _add_unique(strings, p_model.shape_groups[gi].name);
        for (int ri = 0; ri < p_model.shape_groups[gi].rows.size(); ri++) {
            _add_unique(strings, p_model.shape_groups[gi].rows[ri].name);
        }
    }
    for (int gi = 0; gi < p_model.spawn_groups.size(); gi++) {
        _add_unique(strings, p_model.spawn_groups[gi].name);
        for (int ri = 0; ri < p_model.spawn_groups[gi].rows.size(); ri++) {
            _add_unique(strings, p_model.spawn_groups[gi].rows[ri].name);
        }
    }
    if (has_shape_metadata) {
        _add_unique(strings, String::utf8("通常"));
    }

    const int route_th = 0x30;
    const int wp_base = 0x50;
    int cur = wp_base + p_model.waypoints.size() * 0x30;

    Vector<int> next_base;
    Vector<int> desc_base;
    for (int i = 0; i < p_model.waypoints.size(); i++) {
        const int ns = cur;
        cur += p_model.waypoints[i].next_global.size() * 4;
        if (!p_model.waypoints[i].next_global.is_empty()) {
            cur = _align16(cur);
        }
        const int ds = cur;
        cur += 0x10;
        next_base.push_back(ns);
        desc_base.push_back(ds);
    }

    cur = _align16(cur);
    const int route_group_base = cur;
    cur += p_model.route_groups.size() * 0x18;
    Vector<int> route_lists;
    for (int i = 0; i < p_model.route_groups.size(); i++) {
        cur = _align16(cur);
        route_lists.push_back(cur);
        cur += p_model.route_groups[i].members.size() * 4;
    }
    cur = _align16(cur);

    const int shape_th = cur;
    cur += 0x20;
    const int shape_group_base = cur;
    cur += p_model.shape_groups.size() * 0x14;
    cur = _align16(cur);
    Vector<int> shape_header_base;
    Vector<Vector<int>> shape_payload;
    Vector<Vector<int>> shape_desc;
    for (int gi = 0; gi < p_model.shape_groups.size(); gi++) {
        shape_header_base.push_back(cur);
        cur += p_model.shape_groups[gi].rows.size() * 0x24;
        cur = _align16(cur);
        Vector<int> group_payload;
        Vector<int> group_desc;
        for (int ri = 0; ri < p_model.shape_groups[gi].rows.size(); ri++) {
            group_payload.push_back(cur);
            cur += 0x40;
            if (p_model.shape_groups[gi].rows[ri].metadata_count == 1) {
                group_desc.push_back(cur);
                cur += 0x10;
            } else {
                group_desc.push_back(-1);
            }
        }
        shape_payload.push_back(group_payload);
        shape_desc.push_back(group_desc);
    }
    cur = _align16(cur);

    const int camera_th = cur;
    cur += 0x20;
    const int spawn_th = cur;
    cur += 0x20;
    const int spawn_group_base = cur;
    cur += p_model.spawn_groups.size() * 0x14;
    Vector<int> spawn_records;
    Vector<int> spawn_anchor;
    for (int gi = 0; gi < p_model.spawn_groups.size(); gi++) {
        cur = _align16(cur);
        const int records = cur;
        spawn_records.push_back(records);
        cur += p_model.spawn_groups[gi].rows.size() * 0x34;
        const int end = _align16(cur);
        spawn_anchor.push_back(end - 0x2c);
        cur = end;
    }
    const int strtab = _align16(cur);

    Vector<int> offsets;
    int spos = strtab + 2;
    for (int i = 0; i < strings.size(); i++) {
        offsets.push_back(spos);
        spos += _utf16be_z(strings[i]).size();
    }

    Vector<uint8_t> out;
    out.resize(spos);
    for (int i = 0; i < out.size(); i++) {
        out.write[i] = 0;
    }
    uint8_t *ow = out.ptrw();
    ow[0] = 0;
    ow[1] = 'P';
    ow[2] = 'M';
    ow[3] = 'R';
    _write_be32(out, 4, 1);

    auto type_header = [&](int p_offset, int p_count, int p_rel, int p_extra_count = 0, int p_extra_rel = 0) {
        _write_be32(out, p_offset, 0xffffffff);
        _write_be32(out, p_offset + 4, 0);
        _write_be32(out, p_offset + 8, strtab - p_offset);
        _write_be32(out, p_offset + 0x0c, p_count);
        _write_be32(out, p_offset + 0x10, p_rel);
        _write_be32(out, p_offset + 0x14, p_extra_count);
        _write_be32(out, p_offset + 0x18, p_extra_rel);
        _write_be32(out, p_offset + 0x1c, 0);
    };

    const int flag_off[4] = { 0x08, 0x10, 0x18, 0x20 };
    const int ptr_off[4] = { 0x0c, 0x14, 0x1c, 0x24 };
    const int section_ptrs[4] = { route_th, shape_th, camera_th, spawn_th };
    for (int i = 0; i < 4; i++) {
        _write_be32(out, flag_off[i], 1);
        _write_be32(out, ptr_off[i], section_ptrs[i]);
    }

    type_header(route_th, p_model.route_groups.size(), route_group_base - route_th, p_model.waypoints.size(), wp_base - route_th);
    const int waypoint_width_key = p_model.waypoints.is_empty() ? -1 : _string_offset(strings, offsets, "rmpa_float_WayPointWidth");
    for (int i = 0; i < p_model.waypoints.size(); i++) {
        const Waypoint &row = p_model.waypoints[i];
        const int w = wp_base + i * 0x30;
        const int ns = next_base[i];
        const int ds = desc_base[i];
        _write_be32(out, w, i); // EDF6 MISSION.RMPA waypoint.no is global file index.
        _write_be32(out, w + 4, row.next_global.size());
        _write_be32(out, w + 8, ns - w);
        _write_be32(out, w + 0x0c, row.gid);
        _write_be32(out, w + 0x10, row.name.utf16().length());
        _write_be32(out, w + 0x14, _string_offset(strings, offsets, row.name) - w);
        _write_be_float(out, w + 0x18, row.position.x);
        _write_be_float(out, w + 0x1c, row.position.y);
        _write_be_float(out, w + 0x20, row.position.z);
        _write_be32(out, w + 0x24, 0);
        _write_be32(out, w + 0x28, 1);
        _write_be32(out, w + 0x2c, (ds + 4) - (w + 0x2c));
        for (int k = 0; k < row.next_global.size(); k++) {
            _write_be32(out, ns + k * 4, row.next_global[k]);
        }
        _write_le32(out, ds, waypoint_width_key - ds);
        _write_le32(out, ds + 4, _string_offset(strings, offsets, format_width(row.width)) - ds);
    }

    for (int gi = 0; gi < p_model.route_groups.size(); gi++) {
        const RouteGroup &g = p_model.route_groups[gi];
        const int q = route_group_base + gi * 0x18;
        _write_be32(out, q, 0xffffffff);
        _write_be32(out, q + 4, g.name.length());
        _write_be32(out, q + 8, _string_offset(strings, offsets, g.name) - q);
        _write_be32(out, q + 0x0c, g.members.size());
        _write_be32(out, q + 0x10, route_lists[gi] - q);
        _write_be32(out, q + 0x14, uint32_t(int32_t(wp_base - q)));
        for (int k = 0; k < g.members.size(); k++) {
            _write_be32(out, route_lists[gi] + k * 4, g.members[k]);
        }
    }

    type_header(shape_th, p_model.shape_groups.size(), shape_group_base - shape_th);
    for (int gi = 0; gi < p_model.shape_groups.size(); gi++) {
        const ShapeGroup &g = p_model.shape_groups[gi];
        const int gh = shape_group_base + gi * 0x14;
        _write_be32(out, gh, 0);
        _write_be32(out, gh + 4, g.name.length());
        _write_be32(out, gh + 8, _string_offset(strings, offsets, g.name) - gh);
        _write_be32(out, gh + 0x0c, g.rows.size());
        _write_be32(out, gh + 0x10, shape_header_base[gi] - gh);
        for (int ri = 0; ri < g.rows.size(); ri++) {
            const Shape &s = g.rows[ri];
            const int h = shape_header_base[gi] + ri * 0x24;
            const int payload = shape_payload[gi][ri];
            _write_be32(out, h, s.type.length());
            _write_be32(out, h + 4, _string_offset(strings, offsets, s.type) - h);
            _write_be32(out, h + 8, s.name.length());
            _write_be32(out, h + 0x0c, _string_offset(strings, offsets, s.name) - h);
            _write_be32(out, h + 0x10, s.gid);
            _write_be32(out, h + 0x14, 1);
            _write_be32(out, h + 0x18, payload - h);
            _write_be32(out, h + 0x1c, s.metadata_count);
            _write_be32(out, h + 0x20, (payload + 0x24) - h);
            if (!s.payload.is_empty()) {
                for (int k = 0; k < 0x40; k++) {
                    out.write[payload + k] = s.payload[k];
                }
            }
            if (s.metadata_count == 1) {
                const int desc = shape_desc[gi][ri];
                _write_le32(out, desc, _string_offset(strings, offsets, "Usage") - desc);
                _write_le32(out, desc + 4, _string_offset(strings, offsets, String::utf8("通常")) - desc);
            }
        }
    }

    type_header(camera_th, 0, 0x20);
    type_header(spawn_th, p_model.spawn_groups.size(), spawn_group_base - spawn_th);
    for (int gi = 0; gi < p_model.spawn_groups.size(); gi++) {
        const SpawnGroup &g = p_model.spawn_groups[gi];
        const int gh = spawn_group_base + gi * 0x14;
        _write_be32(out, gh, 0xffffffff);
        _write_be32(out, gh + 4, g.name.length());
        _write_be32(out, gh + 8, _string_offset(strings, offsets, g.name) - gh);
        _write_be32(out, gh + 0x0c, g.rows.size());
        _write_be32(out, gh + 0x10, spawn_records[gi] - gh);
        for (int ri = 0; ri < g.rows.size(); ri++) {
            const Spawn &s = g.rows[ri];
            const int q = spawn_records[gi] + ri * 0x34;
            _write_be32(out, q, s.gid);
            _write_be_float(out, q + 4, s.p1.x);
            _write_be_float(out, q + 8, s.p1.y);
            _write_be_float(out, q + 0x0c, s.p1.z);
            _write_be32(out, q + 0x10, 0);
            _write_be_float(out, q + 0x14, s.p2.x);
            _write_be_float(out, q + 0x18, s.p2.y);
            _write_be_float(out, q + 0x1c, s.p2.z);
            _write_be32(out, q + 0x20, 0);
            _write_be32(out, q + 0x24, s.name.length());
            _write_be32(out, q + 0x28, _string_offset(strings, offsets, s.name) - q);
            _write_be32(out, q + 0x2c, 0);
            _write_be32(out, q + 0x30, spawn_anchor[gi] - q);
        }
    }

    int pos = strtab + 2;
    for (int i = 0; i < strings.size(); i++) {
        const Vector<uint8_t> blob = _utf16be_z(strings[i]);
        for (int k = 0; k < blob.size(); k++) {
            out.write[pos + k] = blob[k];
        }
        pos += blob.size();
    }

    result.ok = true;
    result.bytes = out;
    return result;
}
