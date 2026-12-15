#include "edf6_maptools_workspace.h"
#include "edf6_file_hash.h"

#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/math/math_funcs.h"
#include "core/string/string_name.h"
#include "core/variant/array.h"
#include "core/variant/dictionary.h"

namespace EDF6MapToolsWorkspace {

static bool _finite_number(const Variant &p_value, double &r_value) {
    if (p_value.get_type() != Variant::INT && p_value.get_type() != Variant::FLOAT) {
        return false;
    }
    r_value = (double)p_value;
    return Math::is_finite(r_value);
}

static bool _vec2(const Variant &p_value, Vector2 &r_value) {
    if (p_value.get_type() != Variant::ARRAY) {
        return false;
    }
    const Array a = p_value;
    if (a.size() != 2) {
        return false;
    }
    double x = 0.0;
    double y = 0.0;
    if (!_finite_number(a[0], x) || !_finite_number(a[1], y)) {
        return false;
    }
    r_value = Vector2((real_t)x, (real_t)y);
    return true;
}

static bool _vec3(const Variant &p_value, Vector3 &r_value) {
    if (p_value.get_type() != Variant::ARRAY) {
        return false;
    }
    const Array a = p_value;
    if (a.size() != 3) {
        return false;
    }
    double x = 0.0;
    double y = 0.0;
    double z = 0.0;
    if (!_finite_number(a[0], x) || !_finite_number(a[1], y) || !_finite_number(a[2], z)) {
        return false;
    }
    r_value = Vector3((real_t)x, (real_t)y, (real_t)z);
    return true;
}

static String _s(const Dictionary &p_dict, const StringName &p_key) {
    if (!p_dict.has(p_key) || p_dict[p_key].get_type() != Variant::STRING) {
        return String();
    }
    return String(p_dict[p_key]);
}

static bool _is_sha256(const String &p_value) {
    if (p_value.length() != 64) {
        return false;
    }
    for (int i = 0; i < p_value.length(); i++) {
        const char32_t c = p_value[i];
        const bool digit = c >= U'0' && c <= U'9';
        const bool lower_hex = c >= U'a' && c <= U'f';
        const bool upper_hex = c >= U'A' && c <= U'F';
        if (!digit && !lower_hex && !upper_hex) {
            return false;
        }
    }
    return true;
}

static bool _allowed_semantic_role(const String &p_role) {
    return p_role == "terrain" || p_role == "authored_static" || p_role == "native_prop";
}

static bool _valid_map_family(const String &p_value) {
    // Mirror Map Studio map_family_identity.py: ^IG_[A-Z0-9][A-Z0-9_]*$
    // Keep this local to the frozen Workspace V1 consumer rather than inventing
    // another shared schema/runtime dependency.
    if (p_value.length() < 4 || p_value != p_value.strip_edges() || !p_value.begins_with("IG_")) {
        return false;
    }
    const char32_t first = p_value[3];
    if (!((first >= U'A' && first <= U'Z') || (first >= U'0' && first <= U'9'))) {
        return false;
    }
    for (int i = 4; i < p_value.length(); i++) {
        const char32_t c = p_value[i];
        if (!((c >= U'A' && c <= U'Z') || (c >= U'0' && c <= U'9') || c == U'_')) {
            return false;
        }
    }
    return true;
}

static bool _resource_family_matches(const String &p_path, const String &p_role, const String &p_family) {
    const String name = p_path.get_file();
    if (p_role == "map_container") return name == p_family + ".MAC";
    if (p_role == "collision_world") return name == p_family + ".MAD";
    if (p_role == "map_resources") return name == p_family + ".RAB";
    if (p_role == "weather_archive" || p_role == "weather_resources") return name.begins_with(p_family + "_");
    if (p_role == "navmesh") return name == p_family + ".NAVMESH.HKT" || name == p_family + ".NAVMESH_H.HKT";
    if (p_role == "navmesh_metadata") return name == p_family + ".NAVMESH.NVMD" || name == p_family + ".NAVMESH_H.NVMD";
    return true;
}

static bool _is_known_role(const String &p_role) {
    static const char *roles[] = {
        "map_container", "collision_world", "map_resources", "field_terrain",
        "weather_archive", "weather_resources", "navmesh", "navmesh_metadata",
        "havok_resource", "model", "build_report", "other"
    };
    const String needle = p_role.to_lower();
    for (const char *role : roles) {
        if (needle == String::utf8(role)) {
            return true;
        }
    }
    return false;
}

bool is_safe_relative_path(const String &p_path) {
    // Workspace V1 canonical paths are POSIX-relative even on Windows.
    const bool windows_drive = p_path.length() >= 2 && p_path[1] == U':' && ((p_path[0] >= U'A' && p_path[0] <= U'Z') || (p_path[0] >= U'a' && p_path[0] <= U'z'));
    if (p_path.is_empty() || p_path.is_absolute_path() || p_path.find("\\") >= 0 || p_path.begins_with("/") || windows_drive) {
        return false;
    }
    const PackedStringArray parts = p_path.split("/", true);
    if (parts.is_empty()) {
        return false;
    }
    for (int i = 0; i < parts.size(); i++) {
        if (parts[i].is_empty() || parts[i] == "." || parts[i] == "..") {
            return false;
        }
    }
    return true;
}

static bool _verify_file(const String &p_build_dir, const String &p_rel, int64_t p_bytes, const String &p_sha256, String &r_abs, String &r_error) {
    if (!is_safe_relative_path(p_rel)) {
        r_error = "Unsafe workspace relative path: " + p_rel;
        return false;
    }
    const String abs = p_build_dir.path_join(p_rel);
    if (!FileAccess::exists(abs)) {
        r_error = "Workspace resource is missing: " + p_rel;
        return false;
    }
    Ref<FileAccess> f = FileAccess::open(abs, FileAccess::READ);
    if (f.is_null()) {
        r_error = "Workspace resource cannot be opened read-only: " + p_rel;
        return false;
    }
    const int64_t actual_bytes = f->get_length();
    f.unref();
    if (p_bytes < 0 || actual_bytes != p_bytes) {
        r_error = vformat("Workspace resource byte count mismatch for %s: expected %d, got %d.", p_rel, p_bytes, actual_bytes);
        return false;
    }
    const String actual_sha = EDF6FileHash::sha256(abs);
    if (!_is_sha256(p_sha256) || actual_sha != p_sha256.to_lower()) {
        r_error = "Workspace resource SHA-256 mismatch: " + p_rel;
        return false;
    }
    r_abs = abs;
    return true;
}

int Workspace::find_unique_resource_role(const String &p_role) const {
    const String needle = p_role.to_lower();
    int found = -1;
    for (int i = 0; i < resources.size(); i++) {
        if (resources[i].role.to_lower() != needle) {
            continue;
        }
        if (found >= 0) {
            return -2;
        }
        found = i;
    }
    return found;
}

int Workspace::find_asset(const String &p_id) const {
    for (int i = 0; i < assets.size(); i++) {
        if (assets[i].id.nocasecmp_to(p_id) == 0) {
            return i;
        }
    }
    return -1;
}

int Workspace::find_instance(const String &p_id) const {
    for (int i = 0; i < instances.size(); i++) {
        if (instances[i].id.nocasecmp_to(p_id) == 0) {
            return i;
        }
    }
    return -1;
}

int Workspace::find_semantic(const String &p_instance_id) const {
    for (int i = 0; i < semantic_instances.size(); i++) {
        if (semantic_instances[i].instance_id.nocasecmp_to(p_instance_id) == 0) {
            return i;
        }
    }
    return -1;
}

Workspace load_and_verify(const String &p_manifest_or_build_dir) {
    Workspace out;
    String manifest_path = p_manifest_or_build_dir;
    Ref<DirAccess> maybe_dir = DirAccess::open(manifest_path);
    if (!maybe_dir.is_null()) {
        manifest_path = manifest_path.path_join("EDF6_MAP_TOOLS_WORKSPACE.json");
    }
    if (!FileAccess::exists(manifest_path)) {
        out.error = "EDF6_MAP_TOOLS_WORKSPACE.json was not found.";
        return out;
    }
    const String text = FileAccess::get_file_as_string(manifest_path);
    if (text.is_empty()) {
        out.error = "Workspace manifest is empty or unreadable.";
        return out;
    }
    const Variant parsed = JSON::parse_string(text);
    if (parsed.get_type() != Variant::DICTIONARY) {
        out.error = "Workspace manifest is not valid JSON object data.";
        return out;
    }
    const Dictionary root = parsed;
    if (_s(root, SNAME("schema")) != "EDF6_MAP_TOOLS_WORKSPACE_V1") {
        out.error = "Unsupported Map Tools workspace schema; expected EDF6_MAP_TOOLS_WORKSPACE_V1.";
        return out;
    }
    if (!root.has(SNAME("project")) || root[SNAME("project")].get_type() != Variant::DICTIONARY ||
            !root.has(SNAME("build")) || root[SNAME("build")].get_type() != Variant::DICTIONARY ||
            !root.has(SNAME("scene")) || root[SNAME("scene")].get_type() != Variant::DICTIONARY ||
            !root.has(SNAME("navigation")) || root[SNAME("navigation")].get_type() != Variant::DICTIONARY ||
            !root.has(SNAME("authoring")) || root[SNAME("authoring")].get_type() != Variant::DICTIONARY ||
            !root.has(SNAME("consumer_contract")) || root[SNAME("consumer_contract")].get_type() != Variant::DICTIONARY) {
        out.error = "Workspace manifest is missing required V1 sections.";
        return out;
    }

    out.manifest_path = manifest_path;
    out.build_dir = manifest_path.get_base_dir();
    if (root.has(SNAME("producer")) && root[SNAME("producer")].get_type() == Variant::DICTIONARY) {
        const Dictionary producer = root[SNAME("producer")];
        out.producer_name = _s(producer, SNAME("name"));
        out.producer_addon_version = _s(producer, SNAME("addon_version"));
        out.producer_frontend = _s(producer, SNAME("frontend"));
    }
    const Dictionary project = root[SNAME("project")];
    out.project_id = _s(project, SNAME("id"));
    out.display_name = _s(project, SNAME("display_name"));
    out.map_family = _s(project, SNAME("map_family"));
    out.weather = _s(project, SNAME("weather"));
    out.units = _s(project, SNAME("units"));
    out.axis = _s(project, SNAME("axis"));
    if (!_valid_map_family(out.map_family)) {
        out.error = "Workspace project.map_family must match IG_[A-Z0-9][A-Z0-9_]*.";
        return out;
    }
    if (out.units != "metres" || out.axis != "Y_UP") {
        out.error = "Workspace V1 requires project units=metres and axis=Y_UP.";
        return out;
    }

    const Dictionary contract = root[SNAME("consumer_contract")];
    // Mirror the V25.4 reference validator: these two values must be JSON booleans
    // exactly false, not merely values that coerce to false.
    if (!contract.has(SNAME("source_mutation_allowed")) || contract[SNAME("source_mutation_allowed")].get_type() != Variant::BOOL ||
            (bool)contract[SNAME("source_mutation_allowed")] ||
            !contract.has(SNAME("cpk_repack_required")) || contract[SNAME("cpk_repack_required")].get_type() != Variant::BOOL ||
            (bool)contract[SNAME("cpk_repack_required")]) {
        out.error = "Workspace consumer contract must be read-only and must not require CPK repacking.";
        return out;
    }
    if (_s(contract, SNAME("unknown_schema_policy")) != "fail_closed") {
        out.error = "Workspace consumer contract must fail closed on unknown schema.";
        return out;
    }
    // V25.4 documents preserve-and-ignore behavior for unknown resource roles, but
    // its reference validator does not require a policy field. The consumer itself
    // implements that behavior below, so do not reject otherwise-valid V1 manifests
    // solely because this informational field is omitted.

    const Dictionary build = root[SNAME("build")];
    if (_s(build, SNAME("status")) != "PASS") {
        out.error = "Map Tools workspace build status is not PASS.";
        return out;
    }
    out.build_mode = _s(build, SNAME("mode"));
    const String report_rel = _s(build, SNAME("report"));
    const String report_sha = _s(build, SNAME("report_sha256"));
    if (!is_safe_relative_path(report_rel) || !_is_sha256(report_sha)) {
        out.error = "Workspace build report path/hash is invalid.";
        return out;
    }
    out.build_report_path = out.build_dir.path_join(report_rel);
    if (!FileAccess::exists(out.build_report_path) || FileAccess::get_sha256(out.build_report_path).to_lower() != report_sha.to_lower()) {
        out.error = "BUILD_REPORT.json is missing or its SHA-256 does not match the workspace manifest.";
        return out;
    }
    if (!build.has(SNAME("resources")) || build[SNAME("resources")].get_type() != Variant::ARRAY) {
        out.error = "Workspace build.resources is missing.";
        return out;
    }
    const Array resources = build[SNAME("resources")];
    if (resources.size() > 100000) {
        out.error = "Workspace resource count is unreasonable.";
        return out;
    }
    Vector<String> seen_resource_paths;
    int map_container_count = 0;
    int map_resources_count = 0;
    int navmesh_count = 0;
    int navmesh_metadata_count = 0;
    for (int i = 0; i < resources.size(); i++) {
        if (resources[i].get_type() != Variant::DICTIONARY) {
            out.error = "Workspace resource row is not an object.";
            return out;
        }
        const Dictionary row = resources[i];
        Resource res;
        res.path = _s(row, SNAME("path"));
        res.role = _s(row, SNAME("role"));
        res.sha256 = _s(row, SNAME("sha256"));
        if (!is_safe_relative_path(res.path) || !_is_sha256(res.sha256)) {
            out.error = "Workspace resource path/SHA-256 is invalid: " + res.path;
            return out;
        }
        for (int pi = 0; pi < seen_resource_paths.size(); pi++) {
            if (seen_resource_paths[pi].nocasecmp_to(res.path) == 0) {
                out.error = "Workspace resource path is duplicated: " + res.path;
                return out;
            }
        }
        seen_resource_paths.push_back(res.path);
        if (!row.has(SNAME("bytes")) || (row[SNAME("bytes")].get_type() != Variant::INT && row[SNAME("bytes")].get_type() != Variant::FLOAT)) {
            out.error = "Workspace resource byte count is missing/invalid.";
            return out;
        }
        res.bytes = (int64_t)row[SNAME("bytes")];
        if (res.role.is_empty()) {
            out.error = "Workspace resource role is empty.";
            return out;
        }
        if (res.role == "map_container") map_container_count++;
        if (res.role == "map_resources") map_resources_count++;
        if (res.role == "navmesh") navmesh_count++;
        if (res.role == "navmesh_metadata") navmesh_metadata_count++;
        if (!_resource_family_matches(res.path, res.role, out.map_family)) {
            out.error = "Workspace resource does not use project.map_family " + out.map_family + ": " + res.path;
            return out;
        }
        String verify_error;
        if (!_verify_file(out.build_dir, res.path, res.bytes, res.sha256, res.absolute_path, verify_error)) {
            out.error = verify_error;
            return out;
        }
        res.supported_role = _is_known_role(res.role);
        if (!res.supported_role && out.unknown_roles.find(res.role) < 0) {
            out.unknown_roles.push_back(res.role);
        }
        out.resources.push_back(res);
    }
    if (map_container_count != 1) {
        out.error = "Workspace V1 requires exactly one map_container resource.";
        return out;
    }
    if (map_resources_count != 1) {
        out.error = "Workspace V1 requires exactly one map_resources resource.";
        return out;
    }

    const Dictionary scene = root[SNAME("scene")];
    if (!scene.has(SNAME("assets")) || scene[SNAME("assets")].get_type() != Variant::ARRAY ||
            !scene.has(SNAME("instances")) || scene[SNAME("instances")].get_type() != Variant::ARRAY) {
        out.error = "Workspace scene assets/instances are missing.";
        return out;
    }
    const Array assets = scene[SNAME("assets")];
    const Array instances = scene[SNAME("instances")];
    if (assets.size() > 100000 || instances.size() > 1000000) {
        out.error = "Workspace scene asset/instance count is unreasonable.";
        return out;
    }
    for (int i = 0; i < assets.size(); i++) {
        if (assets[i].get_type() != Variant::DICTIONARY) {
            out.error = "Workspace scene asset row is invalid.";
            return out;
        }
        const Dictionary row = assets[i];
        Asset asset;
        asset.id = _s(row, SNAME("id"));
        asset.kind = _s(row, SNAME("kind"));
        asset.backend = _s(row, SNAME("backend"));
        asset.edf_stem = _s(row, SNAME("edf_stem"));
        asset.source_mode = _s(row, SNAME("source_mode"));
        asset.native_catalog_id = _s(row, SNAME("native_catalog_id"));
        asset.native_profile_id = _s(row, SNAME("native_profile_id"));
        asset.native_model = _s(row, SNAME("native_model"));
        if (asset.id.is_empty()) {
            out.error = "Workspace scene asset is missing a valid id.";
            return out;
        }
        if (row.has(SNAME("field_terrain")) && row[SNAME("field_terrain")].get_type() == Variant::DICTIONARY) {
            const Dictionary ft = row[SNAME("field_terrain")];
            asset.field_stem = _s(ft, SNAME("stem"));
            asset.field_material_profile = _s(ft, SNAME("material_profile"));
        }
        if (out.find_asset(asset.id) >= 0) {
            out.error = "Workspace scene asset id is duplicated: " + asset.id;
            return out;
        }
        out.assets.push_back(asset);
    }
    for (int i = 0; i < instances.size(); i++) {
        if (instances[i].get_type() != Variant::DICTIONARY) {
            out.error = "Workspace scene instance row is invalid.";
            return out;
        }
        const Dictionary row = instances[i];
        Instance inst;
        inst.id = _s(row, SNAME("id"));
        inst.asset_ref = _s(row, SNAME("asset_ref"));
        if (inst.id.is_empty() || inst.asset_ref.is_empty() || !_vec3(row.get(SNAME("position"), Variant()), inst.position) ||
                !_vec3(row.get(SNAME("rotation_deg"), Variant()), inst.rotation_deg) || !_vec3(row.get(SNAME("scale"), Variant()), inst.scale)) {
            out.error = "Workspace scene instance is missing valid id/asset_ref/transform.";
            return out;
        }
        if (out.find_instance(inst.id) >= 0 || out.find_asset(inst.asset_ref) < 0) {
            out.error = "Workspace instance id is duplicated or asset_ref is unknown: " + inst.id;
            return out;
        }
        out.instances.push_back(inst);
    }

    // Workspace V1 hash-binds BUILD_REPORT.json. Older producer fixtures stored
    // a single edf_stem directly on scene.assets; current Map Tools can instead
    // materialize scale-specific runtime assets and records the exact mapping in
    // BUILD_REPORT assets[] + instances[]. Consume that mapping when present.
    //
    // This is intentionally per-instance: one authored asset such as static
    // scatter may expand into many runtime stems, so reducing the report back to
    // one scene-asset stem would be ambiguous and incorrect.
    const String report_text = FileAccess::get_file_as_string(out.build_report_path);
    const Variant report_parsed = JSON::parse_string(report_text);
    if (report_parsed.get_type() != Variant::DICTIONARY) {
        out.error = "BUILD_REPORT.json is not valid JSON object data.";
        return out;
    }
    const Dictionary report = report_parsed;
    if (_s(report, SNAME("status")) != "PASS") {
        out.error = "Referenced BUILD_REPORT.json status is not PASS.";
        return out;
    }
    const String report_mode = _s(report, SNAME("mode"));
    if (!out.build_mode.is_empty() && !report_mode.is_empty() && report_mode != out.build_mode) {
        out.error = "Workspace build.mode disagrees with BUILD_REPORT.json mode.";
        return out;
    }
    Dictionary report_runtime_authoring;
    if (report.has(SNAME("runtime_authoring")) && report[SNAME("runtime_authoring")].get_type() != Variant::NIL) {
        if (report[SNAME("runtime_authoring")].get_type() != Variant::DICTIONARY) {
            out.error = "BUILD_REPORT.json runtime_authoring must be an object when present.";
            return out;
        }
        report_runtime_authoring = report[SNAME("runtime_authoring")];
    }

    if (report.has(SNAME("family_identity")) && report[SNAME("family_identity")].get_type() != Variant::NIL) {
        if (report[SNAME("family_identity")].get_type() != Variant::DICTIONARY) {
            out.error = "BUILD_REPORT.json family_identity must be an object when present.";
            return out;
        }
        const Dictionary family_identity = report[SNAME("family_identity")];
        if (_s(family_identity, SNAME("status")) != "PASS" || _s(family_identity, SNAME("product_family")) != out.map_family) {
            out.error = "BUILD_REPORT.json family_identity disagrees with workspace project.map_family.";
            return out;
        }
    }

    if (!report.has(SNAME("files")) || report[SNAME("files")].get_type() != Variant::DICTIONARY) {
        out.error = "BUILD_REPORT.json files must be an object.";
        return out;
    }
    const Dictionary report_files = report[SNAME("files")];
    if (report_files.size() != out.resources.size()) {
        out.error = "Workspace resource table disagrees with BUILD_REPORT.json files.";
        return out;
    }
    for (int i = 0; i < out.resources.size(); i++) {
        const Resource &res = out.resources[i];
        if (!report_files.has(res.path)) {
            out.error = "Workspace resource table is missing from BUILD_REPORT.json files: " + res.path;
            return out;
        }
        const Variant meta_value = report_files[res.path];
        if (meta_value.get_type() != Variant::DICTIONARY) {
            continue;
        }
        const Dictionary meta = meta_value;
        if (meta.has(SNAME("bytes"))) {
            if (meta[SNAME("bytes")].get_type() != Variant::INT && meta[SNAME("bytes")].get_type() != Variant::FLOAT) {
                out.error = "BUILD_REPORT.json file byte count is invalid: " + res.path;
                return out;
            }
            if ((int64_t)meta[SNAME("bytes")] != res.bytes) {
                out.error = "Workspace resource bytes disagree with BUILD_REPORT.json: " + res.path;
                return out;
            }
        }
        if (meta.has(SNAME("sha256"))) {
            const String report_file_sha = _s(meta, SNAME("sha256"));
            if (!report_file_sha.is_empty() && report_file_sha.to_lower() != res.sha256.to_lower()) {
                out.error = "Workspace resource SHA-256 disagrees with BUILD_REPORT.json: " + res.path;
                return out;
            }
        }
    }
    const bool report_has_assets = report.has(SNAME("assets"));
    const bool report_has_instances = report.has(SNAME("instances"));
    if (report_has_assets != report_has_instances) {
        out.error = "BUILD_REPORT.json must provide assets[] and instances[] together.";
        return out;
    }
    if (report_has_assets) {
        if (report[SNAME("assets")].get_type() != Variant::ARRAY || report[SNAME("instances")].get_type() != Variant::ARRAY) {
            out.error = "BUILD_REPORT.json assets/instances must be arrays.";
            return out;
        }
        const Array report_assets = report[SNAME("assets")];
        const Array report_instances = report[SNAME("instances")];
        if (report_assets.size() > 100000 || report_instances.size() > 1000000) {
            out.error = "BUILD_REPORT.json asset/instance count is unreasonable.";
            return out;
        }

        Vector<String> seen_report_asset_ids;
        for (int ai = 0; ai < report_assets.size(); ai++) {
            if (report_assets[ai].get_type() != Variant::DICTIONARY) {
                out.error = "BUILD_REPORT.json asset row is not an object.";
                return out;
            }
            const Dictionary ra = report_assets[ai];
            const String rid = _s(ra, SNAME("id"));
            const String rstem = _s(ra, SNAME("stem"));
            if (rid.is_empty() || rstem.is_empty()) {
                out.error = "BUILD_REPORT.json asset row is missing id/stem.";
                return out;
            }
            for (int si = 0; si < seen_report_asset_ids.size(); si++) {
                if (seen_report_asset_ids[si].nocasecmp_to(rid) == 0) {
                    out.error = "BUILD_REPORT.json asset id is duplicated: " + rid;
                    return out;
                }
            }
            seen_report_asset_ids.push_back(rid);
        }

        Vector<String> seen_report_instance_ids;
        for (int ri = 0; ri < report_instances.size(); ri++) {
            if (report_instances[ri].get_type() != Variant::DICTIONARY) {
                out.error = "BUILD_REPORT.json instance row is not an object.";
                return out;
            }
            const Dictionary rr = report_instances[ri];
            const String iid = _s(rr, SNAME("id"));
            const String aid = _s(rr, SNAME("asset"));
            Vector3 pos;
            Vector3 rot;
            if (iid.is_empty() || aid.is_empty() || !_vec3(rr.get(SNAME("position"), Variant()), pos) ||
                    !_vec3(rr.get(SNAME("rotation_deg"), Variant()), rot)) {
                out.error = "BUILD_REPORT.json instance row is missing valid id/asset/transform.";
                return out;
            }
            for (int si = 0; si < seen_report_instance_ids.size(); si++) {
                if (seen_report_instance_ids[si].nocasecmp_to(iid) == 0) {
                    out.error = "BUILD_REPORT.json instance id is duplicated: " + iid;
                    return out;
                }
            }
            seen_report_instance_ids.push_back(iid);
        }

        for (int wi = 0; wi < out.instances.size(); wi++) {
            Instance &inst = out.instances.write[wi];
            Dictionary report_instance;
            bool found_report_instance = false;
            for (int ri = 0; ri < report_instances.size(); ri++) {
                const Dictionary rr = report_instances[ri];
                if (_s(rr, SNAME("id")).nocasecmp_to(inst.id) == 0) {
                    report_instance = rr;
                    found_report_instance = true;
                    break;
                }
            }
            if (!found_report_instance) {
                // Backward compatibility: some older Workspace V1 producers wrote
                // assets[]/instances[] into BUILD_REPORT for ordinary authored
                // geometry but omitted rows that were still resolved through the
                // legacy scene.assets edf_stem/native-catalog contract.  Missing
                // report coverage is therefore not itself a workspace validation
                // failure.  Leave the per-instance runtime binding empty and let
                // the existing legacy resolver handle that instance fail-closed.
                continue;
            }

            const String report_asset_id = _s(report_instance, SNAME("asset"));
            Dictionary report_asset;
            bool found_report_asset = false;
            for (int ai = 0; ai < report_assets.size(); ai++) {
                const Dictionary ra = report_assets[ai];
                if (_s(ra, SNAME("id")).nocasecmp_to(report_asset_id) == 0) {
                    report_asset = ra;
                    found_report_asset = true;
                    break;
                }
            }
            if (!found_report_asset) {
                out.error = "BUILD_REPORT.json instance references unknown report asset: " + report_asset_id;
                return out;
            }

            const int workspace_asset_i = out.find_asset(inst.asset_ref);
            if (workspace_asset_i < 0) {
                out.error = "Workspace instance lost its scene asset during BUILD_REPORT binding: " + inst.id;
                return out;
            }
            const Asset &workspace_asset = out.assets[workspace_asset_i];
            String report_source_asset = _s(report_asset, SNAME("source_asset"));
            if (report_source_asset.is_empty()) {
                report_source_asset = report_asset_id;
            }
            if (report_source_asset.nocasecmp_to(inst.asset_ref) != 0) {
                out.error = "BUILD_REPORT.json runtime asset source disagrees with workspace asset_ref for instance: " + inst.id;
                return out;
            }
            const String report_backend = _s(report_asset, SNAME("backend"));
            if (!workspace_asset.backend.is_empty() && !report_backend.is_empty() && report_backend != workspace_asset.backend) {
                out.error = "BUILD_REPORT.json backend disagrees with workspace scene asset for instance: " + inst.id;
                return out;
            }
            Vector3 report_pos;
            Vector3 report_rot;
            if (!_vec3(report_instance.get(SNAME("position"), Variant()), report_pos) ||
                    !_vec3(report_instance.get(SNAME("rotation_deg"), Variant()), report_rot)) {
                out.error = "BUILD_REPORT.json instance transform became invalid during binding.";
                return out;
            }
            if (report_pos.distance_to(inst.position) > (real_t)0.0001 ||
                    report_rot.distance_to(inst.rotation_deg) > (real_t)0.0001) {
                out.error = "BUILD_REPORT.json instance transform disagrees with workspace scene instance: " + inst.id;
                return out;
            }

            inst.runtime_asset_id = report_asset_id;
            inst.runtime_stem = _s(report_asset, SNAME("stem"));
            inst.runtime_binding_source = "BUILD_REPORT";
            if (inst.runtime_stem.is_empty()) {
                out.error = "BUILD_REPORT.json runtime asset stem is empty for instance: " + inst.id;
                return out;
            }
        }
    }

    const Dictionary authoring = root[SNAME("authoring")];
    out.authoring_available = authoring.has(SNAME("available")) && authoring[SNAME("available")].get_type() == Variant::BOOL && (bool)authoring[SNAME("available")];
    const Variant semantic_value = authoring.get(SNAME("semantic_instances"), Array());
    if (semantic_value.get_type() != Variant::ARRAY) {
        out.error = "Workspace authoring.semantic_instances must be an array.";
        return out;
    }
    const Array semantics = semantic_value;
    for (int i = 0; i < semantics.size(); i++) {
        if (semantics[i].get_type() != Variant::DICTIONARY) {
            out.error = "Workspace semantic instance row is invalid.";
            return out;
        }
        const Dictionary row = semantics[i];
        SemanticInstance sem;
        sem.object_name = _s(row, SNAME("object_name"));
        sem.instance_id = _s(row, SNAME("instance_id"));
        sem.asset_id = _s(row, SNAME("asset_id"));
        sem.role = _s(row, SNAME("role"));
        sem.navigation_group = _s(row, SNAME("navigation_group"));
        if (sem.instance_id.is_empty() || sem.asset_id.is_empty() || out.find_instance(sem.instance_id) < 0 || out.find_asset(sem.asset_id) < 0) {
            out.error = "Workspace semantic instance references an unknown scene instance/asset.";
            return out;
        }
        if (!_allowed_semantic_role(sem.role)) {
            out.error = "Workspace semantic instance has unsupported role: " + sem.role;
            return out;
        }
        if (out.find_semantic(sem.instance_id) >= 0) {
            out.error = "Workspace semantic instance is duplicated: " + sem.instance_id;
            return out;
        }
        if (sem.role == "terrain" && sem.navigation_group.strip_edges().is_empty()) {
            out.error = "Workspace Terrain semantic instance has no Navigation Group: " + sem.instance_id;
            return out;
        }
        out.semantic_instances.push_back(sem);
    }
    if (out.authoring_available && out.semantic_instances.size() != out.instances.size()) {
        out.error = "Workspace authoring semantic instance coverage does not match scene instances.";
        return out;
    }
    if (authoring.has(SNAME("authored_bounds"))) {
        if (authoring[SNAME("authored_bounds")].get_type() != Variant::DICTIONARY) {
            out.error = "Workspace authoring.authored_bounds must be an object when present.";
            return out;
        }
        const Dictionary b = authoring[SNAME("authored_bounds")];
        Vector3 mn;
        Vector3 mx;
        if (_s(b, SNAME("units")) != "metres" || _s(b, SNAME("axis")) != "Y_UP" || !_vec3(b.get(SNAME("min"), Variant()), mn) || !_vec3(b.get(SNAME("max"), Variant()), mx) || mn.x > mx.x || mn.y > mx.y || mn.z > mx.z) {
            out.error = "Workspace authored_bounds is invalid.";
            return out;
        }
        out.authored_bounds.valid = true;
        out.authored_bounds.min = mn;
        out.authored_bounds.max = mx;
    }
    if (authoring.has(SNAME("recommended_move_limit"))) {
        if (authoring[SNAME("recommended_move_limit")].get_type() != Variant::DICTIONARY) {
            out.error = "Workspace authoring.recommended_move_limit must be an object when present.";
            return out;
        }
        const Dictionary m = authoring[SNAME("recommended_move_limit")];
        Vector2 center;
        Vector2 half;
        if (_s(m, SNAME("units")) != "metres" || !_vec2(m.get(SNAME("center_xz"), Variant()), center) || !_vec2(m.get(SNAME("half_extents_xz"), Variant()), half) ||
                half.x <= 0 || half.y <= 0) {
            out.error = "Workspace recommended_move_limit is invalid.";
            return out;
        }
        const String runtime_packaging = _s(m, SNAME("runtime_packaging"));
        if (!runtime_packaging.is_empty() && runtime_packaging != "packaged" && runtime_packaging != "not_packaged") {
            out.error = "Workspace recommended_move_limit.runtime_packaging is invalid.";
            return out;
        }
        const Dictionary &runtime_authoring = report_runtime_authoring;
        const bool has_runtime_move = runtime_authoring.has(SNAME("move_limit")) && runtime_authoring[SNAME("move_limit")].get_type() == Variant::DICTIONARY;
        const String expected_runtime_packaging = has_runtime_move ? String("packaged") : String("not_packaged");
        if (!runtime_packaging.is_empty() && runtime_packaging != expected_runtime_packaging) {
            out.error = "Workspace recommended_move_limit.runtime_packaging disagrees with BUILD_REPORT runtime_authoring.";
            return out;
        }
        if (has_runtime_move) {
            const Dictionary runtime_move = runtime_authoring[SNAME("move_limit")];
            Vector3 runtime_center;
            Vector3 runtime_half;
            if (!_vec3(runtime_move.get(SNAME("center"), Variant()), runtime_center) || !_vec3(runtime_move.get(SNAME("half_extents"), Variant()), runtime_half) ||
                    runtime_center.x != center.x || runtime_center.z != center.y || runtime_half.x != half.x || runtime_half.z != half.y) {
                out.error = "Workspace recommended_move_limit disagrees with packaged map.rmpa authority.";
                return out;
            }
        }
        out.recommended_move_limit.valid = true;
        out.recommended_move_limit.center_xz = center;
        out.recommended_move_limit.half_extents_xz = half;
        double margin = 0.0;
        if (m.has(SNAME("margin")) && _finite_number(m.get(SNAME("margin"), Variant()), margin)) {
            out.recommended_move_limit.margin = margin;
        }
        out.recommended_move_limit.source = _s(m, SNAME("source"));
    }

    const Dictionary nav = root[SNAME("navigation")];
    out.navigation_runtime_files = _s(nav, SNAME("runtime_files"));
    if (nav.has(SNAME("authoring_preview"))) {
        out.navigation_authoring_preview = nav[SNAME("authoring_preview")];
    }
    const String expected_navigation_state = (navmesh_count > 0 || navmesh_metadata_count > 0) ? String("packaged") : String("not_packaged");
    if (out.navigation_runtime_files != expected_navigation_state) {
        out.error = "Workspace navigation.runtime_files disagrees with build resource roles.";
        return out;
    }
    const Variant runtime_product_value = nav.get(SNAME("runtime_product"), Variant());
    if (expected_navigation_state == "packaged") {
        if (navmesh_count != 2 || navmesh_metadata_count != 2) {
            out.error = "Packaged runtime navigation requires exactly LOW/HIGH HKT and LOW/HIGH NVMD resources.";
            return out;
        }
        if (runtime_product_value.get_type() != Variant::NIL) {
            if (runtime_product_value.get_type() != Variant::DICTIONARY) {
                out.error = "Workspace navigation.runtime_product must be an object or null.";
                return out;
            }
            const Dictionary runtime_product = runtime_product_value;
            const String mode = _s(runtime_product, SNAME("mode"));
            if (mode != "single_tile_active_clearance_v1" && mode != "automatic_multitile_active_clearance_v1") {
                out.error = "Workspace navigation.runtime_product.mode is invalid.";
                return out;
            }
            // Godot JSON parses numbers as floats, including integral counts.
            double tile_count = 0.0;
            if (!_finite_number(runtime_product.get(SNAME("tile_count"), Variant()), tile_count) ||
                    tile_count < 1.0 || Math::floor(tile_count) != tile_count) {
                out.error = "Workspace navigation.runtime_product.tile_count is invalid.";
                return out;
            }
            const Dictionary &runtime_authoring = report_runtime_authoring;
            if (!runtime_authoring.has(SNAME("fresh_navmesh")) || runtime_authoring[SNAME("fresh_navmesh")].get_type() != Variant::DICTIONARY) {
                out.error = "Workspace navigation.runtime_product has no BUILD_REPORT fresh_navmesh authority.";
                return out;
            }
            const Dictionary fresh_navmesh = runtime_authoring[SNAME("fresh_navmesh")];
            if (!fresh_navmesh.has(SNAME("detail")) || fresh_navmesh[SNAME("detail")].get_type() != Variant::DICTIONARY) {
                out.error = "BUILD_REPORT fresh_navmesh detail is missing.";
                return out;
            }
            const Dictionary detail = fresh_navmesh[SNAME("detail")];
            double report_tile_count = 0.0;
            if (_s(detail, SNAME("mode")) != mode ||
                    !_finite_number(detail.get(SNAME("tile_count"), Variant()), report_tile_count) ||
                    report_tile_count != tile_count ||
                    _s(fresh_navmesh, SNAME("source")) != _s(runtime_product, SNAME("source"))) {
                out.error = "Workspace navigation.runtime_product disagrees with BUILD_REPORT fresh_navmesh authority.";
                return out;
            }
        }
    } else if (runtime_product_value.get_type() != Variant::NIL) {
        out.error = "Workspace navigation.runtime_product is present while runtime_files is not_packaged.";
        return out;
    }

    out.valid = true;
    return out;
}

} // namespace EDF6MapToolsWorkspace
