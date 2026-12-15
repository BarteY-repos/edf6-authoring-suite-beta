#include "edf6_native_map_context_3d.h"
#include "../core/edf6_native_map_preview.h"
#include "core/config/engine.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "core/io/json.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/math/triangle_mesh.h"
#include "scene/3d/light_3d.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/3d/world_environment.h"
#include "scene/resources/environment.h"
#include "scene/resources/mesh.h"
#include "scene/resources/sky.h"
#include "scene/resources/3d/sky_material.h"
#include "../core/edf6_map_rotation_math.h"
#include "edf6_native_weather_env.h"
#include "../core/edf6_maptools_workspace.h"
#include "scene/resources/camera_attributes.h"
#include "core/io/image.h"
#include "scene/resources/image_texture.h"
#include "scene/main/scene_tree.h"
#include "scene/main/viewport.h"
#include "scene/resources/material.h"
#include "scene/resources/3d/primitive_meshes.h"
#ifdef TOOLS_ENABLED
#include "editor/scene/3d/node_3d_editor_plugin.h"
#endif

struct _PreviewWeatherLight {
    Color color = Color(1, 1, 1, 1);
    Vector3 to_light_dir = Vector3(-1, 1, 0.3f).normalized();
    Color specular = Color(0, 0, 0, 1);
    bool has_specular = false;
};

struct _PreviewWeatherParsed {
    bool valid = false;
    String preset_name;
    Color ambient = Color(0.2f, 0.2f, 0.2f);
    Color sky_color = Color(0.42f, 0.58f, 0.80f);
    Color fog_color = Color(0.72f, 0.74f, 0.76f);
    float fog_begin = 180.0f;
    float fog_end = 1800.0f;
    float fog_density = 0.70f;
    Vector<_PreviewWeatherLight> lights;
    // Raw MAE values (linear, as stored) for the MAE tone chain.
    Color ambient_raw = Color(0.2f, 0.2f, 0.2f);
    Color sky_mul = Color(1, 1, 1);
    String sky_texture;
    String env_texture;
    bool has_tone = false;
    float tone[5] = { 0, 0, 0, 0, 0 };
    bool has_bloom = false;
    // Raw MAE _fog / _brightnessFog = [start, rgba, exponent, width] for the native chain:
    // amount = pow(saturate((d - start) / width), exponent) * rgba.a (wiki, static).
    bool has_fog_raw = false;
    float fog_raw_begin = 0, fog_raw_end = 0, fog_raw_curve = 1;
    Color fog_raw_color = Color(0.5f, 0.5f, 0.5f, 0.0f);
    bool has_bfog_raw = false;
    float bfog_begin = 0, bfog_width = 1, bfog_curve = 1;
    Color bfog_color = Color(0, 0, 0, 0);
    float low_bloom[4] = { 0, 0, 0, 0 };
    float high_bloom[4] = { 0, 0, 0, 0 };
};

static String _dsgo_string(const Variant &p_node) {
    if (p_node.get_type() != Variant::DICTIONARY) return String();
    const Dictionary d = p_node;
    if (String(d.get("type", "")) != "string") return String();
    return String(d.get("value", ""));
}

static double _dsgo_num(const Variant &p_node, double p_fallback) {
    if (p_node.get_type() == Variant::DICTIONARY) {
        const Dictionary d = p_node;
        return (double)d.get("value", p_fallback);
    }
    if (p_node.get_type() == Variant::FLOAT || p_node.get_type() == Variant::INT) {
        return (double)p_node;
    }
    return p_fallback;
}

static Vector<double> _dsgo_num_array(const Variant &p_node) {
    Vector<double> out;
    if (p_node.get_type() != Variant::DICTIONARY) return out;
    const Dictionary d = p_node;
    if (d.get("value", Variant()).get_type() != Variant::ARRAY) return out;
    const Array arr = d["value"];
    for (int i = 0; i < arr.size(); i++) {
        out.push_back(_dsgo_num(arr[i], 0.0));
    }
    return out;
}

static Dictionary _dsgo_find_var(const Dictionary &p_dsgo, const String &p_name) {
    if (p_dsgo.get("variables", Variant()).get_type() != Variant::ARRAY) return Dictionary();
    const Array vars = p_dsgo["variables"];
    for (int i = 0; i < vars.size(); i++) {
        if (vars[i].get_type() != Variant::DICTIONARY) continue;
        const Dictionary v = vars[i];
        if (String(v.get("name", "")) == p_name) {
            return v;
        }
    }
    return Dictionary();
}

static float _lift_linear_to_preview(float c) {
    const float clamped = MAX(0.0f, c);
    return CLAMP(Math::pow(clamped, 1.0f / 2.2f), 0.0f, 1.0f);
}

static _PreviewWeatherParsed _parse_weather_root(const Dictionary &root, const String &p_variant) {
    _PreviewWeatherParsed out;
    if (root.get("variables", Variant()).get_type() != Variant::ARRAY) return out;
    const Array top_vars = root["variables"];

    Dictionary preset_dsgo;
    Dictionary fallback_dsgo;
    String wanted = p_variant.strip_edges().to_lower();
    if (wanted.is_empty()) wanted = "fine";

    for (int i = 0; i < top_vars.size(); i++) {
        if (top_vars[i].get_type() != Variant::DICTIONARY) continue;
        const Dictionary v = top_vars[i];
        if (String(v.get("type", "")) != "extra") continue;
        if (v.get("value", Variant()).get_type() != Variant::DICTIONARY) continue;
        const String vname = String(v.get("name", "")).to_lower();
        if (fallback_dsgo.is_empty() || vname == "fine") {
            fallback_dsgo = v["value"];
            if (out.preset_name.is_empty() || vname == "fine") out.preset_name = String(v.get("name", ""));
        }
        if (vname == wanted) {
            preset_dsgo = v["value"];
            out.preset_name = String(v.get("name", ""));
            break;
        }
    }
    if (preset_dsgo.is_empty()) preset_dsgo = fallback_dsgo;
    if (preset_dsgo.is_empty()) return out;

    const Vector<double> amb = _dsgo_num_array(_dsgo_find_var(preset_dsgo, "_ambient"));
    if (amb.size() >= 3) {
        out.ambient_raw = Color(MAX(0.0f, (float)amb[0]), MAX(0.0f, (float)amb[1]), MAX(0.0f, (float)amb[2]));
        out.ambient = Color(_lift_linear_to_preview((float)amb[0]), _lift_linear_to_preview((float)amb[1]), _lift_linear_to_preview((float)amb[2]));
    }

    const Dictionary sky_var = _dsgo_find_var(preset_dsgo, "_sky");
    if (sky_var.get("value", Variant()).get_type() == Variant::ARRAY) {
        const Array sv = sky_var["value"];
        if (sv.size() >= 1) {
            const Vector<double> sc = _dsgo_num_array(sv[0]);
            if (sc.size() >= 3) {
                out.sky_color = Color(_lift_linear_to_preview((float)sc[0]), _lift_linear_to_preview((float)sc[1]), _lift_linear_to_preview((float)sc[2]));
                out.sky_mul = Color(MAX(0.0f, (float)sc[0]), MAX(0.0f, (float)sc[1]), MAX(0.0f, (float)sc[2]));
            }
        }
        if (sv.size() >= 2) out.sky_texture = _dsgo_string(sv[1]);
    }

    const Dictionary fog_var = _dsgo_find_var(preset_dsgo, "_fog");
    if (fog_var.get("value", Variant()).get_type() == Variant::ARRAY) {
        const Array fv = fog_var["value"];
        const float start_m = fv.size() >= 1 ? (float)_dsgo_num(fv[0], 1200.0) : 1200.0f;
        const float end_m = fv.size() >= 4 ? (float)_dsgo_num(fv[3], 8000.0) : 8000.0f;
        if (fv.size() >= 4) {
            const Vector<double> rc = _dsgo_num_array(fv[1]);
            // The fourth value is the ramp WIDTH (fog reaches full at start + width).
            if (rc.size() >= 4 && end_m > 0.0f) {
                out.has_fog_raw = true;
                out.fog_raw_begin = MAX(0.0f, start_m);
                out.fog_raw_end = MAX(0.0f, start_m) + end_m;
                out.fog_raw_curve = CLAMP((float)_dsgo_num(fv[2], 1.0), 0.01f, 16.0f);
                out.fog_raw_color = Color(MAX(0.0f, (float)rc[0]), MAX(0.0f, (float)rc[1]), MAX(0.0f, (float)rc[2]), CLAMP((float)rc[3], 0.0f, 1.0f));
            }
        }
        out.fog_begin = CLAMP(start_m * 0.22f, 110.0f, 450.0f);
        out.fog_end = CLAMP(end_m * 0.28f, 1200.0f, 3200.0f);
        if (fv.size() >= 2) {
            const Vector<double> fc = _dsgo_num_array(fv[1]);
            if (fc.size() >= 3) {
                Color base_fog(_lift_linear_to_preview((float)fc[0]), _lift_linear_to_preview((float)fc[1]), _lift_linear_to_preview((float)fc[2]));
                out.fog_color = base_fog.lerp(out.sky_color, 0.45f);
            }
            if (fc.size() >= 4) {
                out.fog_density = CLAMP((float)fc[3] * 0.78f, 0.35f, 0.85f);
            }
        }
    }

    const Dictionary bfog_var = _dsgo_find_var(preset_dsgo, "_brightnessFog");
    if (bfog_var.get("value", Variant()).get_type() == Variant::ARRAY) {
        const Array bv = bfog_var["value"];
        if (bv.size() >= 4) {
            const Vector<double> bc = _dsgo_num_array(bv[1]);
            const float width = (float)_dsgo_num(bv[3], 0.0);
            if (bc.size() >= 4 && width > 0.0f) {
                out.has_bfog_raw = true;
                out.bfog_begin = MAX(0.0f, (float)_dsgo_num(bv[0], 0.0));
                out.bfog_width = width;
                out.bfog_curve = CLAMP((float)_dsgo_num(bv[2], 1.0), 0.01f, 16.0f);
                out.bfog_color = Color(MAX(0.0f, (float)bc[0]), MAX(0.0f, (float)bc[1]), MAX(0.0f, (float)bc[2]), CLAMP((float)bc[3], 0.0f, 1.0f));
            }
        }
    }

    const Dictionary lights_var = _dsgo_find_var(preset_dsgo, "_lights");
    if (lights_var.get("value", Variant()).get_type() == Variant::ARRAY) {
        const Array larr = lights_var["value"];
        for (int li = 0; li < larr.size() && li < 4; li++) {
            if (larr[li].get_type() != Variant::DICTIONARY) continue;
            const Dictionary lnode = larr[li];
            if (lnode.get("value", Variant()).get_type() != Variant::ARRAY) continue;
            const Array parts = lnode["value"];
            if (parts.size() < 3) continue;
            const Vector<double> col = _dsgo_num_array(parts[0]);
            const Vector<double> spec = _dsgo_num_array(parts[1]);
            const Vector<double> dir = _dsgo_num_array(parts[2]);
            if (col.size() >= 3 && dir.size() >= 3) {
                _PreviewWeatherLight pl;
                if (spec.size() >= 3) {
                    pl.specular = Color(MAX(0.0f, (float)spec[0]), MAX(0.0f, (float)spec[1]), MAX(0.0f, (float)spec[2]));
                    pl.has_specular = true;
                }
                pl.color = Color(MAX(0.0f, (float)col[0]), MAX(0.0f, (float)col[1]), MAX(0.0f, (float)col[2]));
                Vector3 v((float)dir[0], (float)dir[1], (float)dir[2]);
                pl.to_light_dir = v.length_squared() > 1e-6f ? v.normalized() : Vector3(0.0f, 1.0f, 0.0f);
                out.lights.push_back(pl);
            }
        }
    }

    const Dictionary env_var = _dsgo_find_var(preset_dsgo, "_envMap");
    if (env_var.get("value", Variant()).get_type() == Variant::ARRAY) {
        const Array ev = env_var["value"];
        if (ev.size() >= 2) out.env_texture = _dsgo_string(ev[1]);
    }
    const Vector<double> tone = _dsgo_num_array(_dsgo_find_var(preset_dsgo, "_tone"));
    if (tone.size() >= 5) {
        out.has_tone = true;
        for (int i = 0; i < 5; i++) out.tone[i] = Math::is_finite(tone[i]) ? (float)tone[i] : 0.0f;
    }
    const Vector<double> lb = _dsgo_num_array(_dsgo_find_var(preset_dsgo, "_lowBloom"));
    const Vector<double> hb = _dsgo_num_array(_dsgo_find_var(preset_dsgo, "_highBloom"));
    if (lb.size() >= 4 && hb.size() >= 4) {
        out.has_bloom = true;
        for (int i = 0; i < 4; i++) {
            out.low_bloom[i] = Math::is_finite(lb[i]) ? (float)lb[i] : 0.0f;
            out.high_bloom[i] = Math::is_finite(hb[i]) ? (float)hb[i] : 0.0f;
        }
    }

    out.valid = true;
    return out;
}

static _PreviewWeatherParsed _parse_weathers_json(const String &p_path, const String &p_variant) {
    _PreviewWeatherParsed out;
    if (p_path.is_empty() || !FileAccess::exists(p_path)) return out;
    const String text = FileAccess::get_file_as_string(p_path);
    if (text.is_empty()) return out;
    const Variant parsed_var = JSON::parse_string(text);
    if (parsed_var.get_type() != Variant::DICTIONARY) return out;
    return _parse_weather_root(parsed_var, p_variant);
}

// Sky preview: background from the MAE sky cubemap (BC7 sRGB) times _sky[0];
// radiance (reflections) from local-environment cube 0 (BC6H). Native forward
// families also read cube 0; the per-fragment local cubemap grid is not modeled.
static const char *EDF6_PREVIEW_SKY_SHADER = R"SKY(shader_type sky;
uniform samplerCube u_sky_cube : source_color, filter_linear;
uniform samplerCube u_env_cube : filter_linear;
uniform vec3 u_sky_mul = vec3(1.0);
uniform bool u_has_sky = false;
uniform bool u_has_env = false;
uniform vec3 u_top_color = vec3(0.42, 0.58, 0.80);
uniform vec3 u_horizon_color = vec3(0.76, 0.80, 0.85);
void sky() {
    vec3 d = EYEDIR;
    vec3 fallback = mix(u_horizon_color, u_top_color, clamp(d.y, 0.0, 1.0));
    if (AT_CUBEMAP_PASS && u_has_env) {
        COLOR = texture(u_env_cube, d).rgb;
    } else if (u_has_sky) {
        COLOR = texture(u_sky_cube, d).rgb * u_sky_mul;
    } else if (u_has_env) {
        COLOR = texture(u_env_cube, d).rgb;
    } else {
        COLOR = fallback;
    }
}
)SKY";

void EDF6NativeMapContext3D::_resolve_weather_sources(String &r_mae, String &r_rab) const {
    r_mae = String();
    r_rab = String();
    // Loose maps and native copies keep their weather (<FAMILY>_<VARIANT>.MAE/.RAB) next to
    // the MAC; an explicit weather folder only overrides that.
    const String weather_dir = preview_weather_source_dir.is_empty() ? mac_path.get_base_dir() : preview_weather_source_dir;
    if (weather_dir.is_empty()) return;
    String family = map_family.strip_edges();
    if (family.is_empty()) family = mac_path.get_file().get_basename();
    if (family.is_empty()) return;
    family = family.to_upper();
    const String variant = (preview_weather_variant.is_empty() ? String("fine") : preview_weather_variant).to_upper();
    const String candidates[2] = { family + "_" + variant, family + "_FINE" };
    for (const String &stem : candidates) {
        const String mae = weather_dir.path_join(stem + ".MAE");
        if (!FileAccess::exists(mae)) continue;
        r_mae = mae;
        const String rab = weather_dir.path_join(stem + ".RAB");
        r_rab = FileAccess::exists(rab) ? rab : String();
        return;
    }
    // No FINE in the folder: any other weather of this map is closer to the game than neutral
    // light. One suffix word only, so NW_DANTI01 never takes NW_DANTI01_HAIKYO_FINE.
    PackedStringArray files = DirAccess::get_files_at(weather_dir);
    files.sort();
    for (const String &file : files) {
        const String stem = file.get_basename().to_upper();
        if (file.get_extension().to_upper() != "MAE" || !stem.begins_with(family + "_") || stem.substr(family.length() + 1).contains("_")) continue;
        r_mae = weather_dir.path_join(file);
        const String rab = weather_dir.path_join(file.get_basename() + ".RAB");
        r_rab = FileAccess::exists(rab) ? rab : String();
        return;
    }
}

void EDF6NativeMapContext3D::_update_native_tone_exposure() {
    if (!native_tone_active || native_tone_env.is_null() || !is_inside_tree()) return;
    Viewport *vp = get_viewport();
#ifdef TOOLS_ENABLED
    // In the editor the edited scene lives in a tiny helper viewport; the image the user
    // sees (and the game's exposure would measure) is the 3D editor viewport.
    if (Engine::get_singleton()->is_editor_hint() && Node3DEditor::get_singleton()) {
        if (Node3DEditorViewport *editor_vp = Node3DEditor::get_singleton()->get_editor_viewport(0)) {
            if (editor_vp->get_viewport_node()) vp = editor_vp->get_viewport_node();
        }
    }
#endif
    if (!vp) return;
    Ref<ViewportTexture> tex = vp->get_texture();
    if (tex.is_null()) return;
    Ref<Image> img = tex->get_image();
    if (img.is_null() || img->is_empty()) return;
    const int w = img->get_width();
    const int h = img->get_height();
    if (w < 8 || h < 8) return;
    // Displayed values are scene * exposure (no output gamma in this chain); undo the
    // current exposure to recover scene values. LDR readback clamps very bright pixels.
    const float applied = MAX(0.0001f, _exposure());
    const float rgb_max = MAX(0.01f, native_tone[1]);
    // Native order (metoxys notes): cap each pixel's RGB length at Mmax, average RGB over the
    // centre crop, then take luminance of the average.
    double sum_r = 0.0, sum_g = 0.0, sum_b = 0.0;
    int count = 0;
    for (int yi = 0; yi < 24; yi++) {
        const int y = h / 4 + (yi * (h / 2)) / 24;
        for (int xi = 0; xi < 32; xi++) {
            const int x = w / 4 + (xi * (w / 2)) / 32;
            const Color c = img->get_pixel(x, y);
            // LDR readback clips: a clipped pixel's scene value is unknown but at least
            // 1/applied. Counting it as RGBLengthMax keeps the loop converging from above
            // instead of feeding clipping back into ever higher exposure.
            const bool clipped = MAX(c.r, MAX(c.g, c.b)) >= 0.985f;
            Color scene(c.r / applied, c.g / applied, c.b / applied);
            if (clipped) scene = Color(rgb_max, rgb_max, rgb_max) * 0.57735f;  // unknown, at least Mmax long
            const float m = Math::sqrt(scene.r * scene.r + scene.g * scene.g + scene.b * scene.b);
            if (m > rgb_max) scene *= rgb_max / m;
            sum_r += scene.r; sum_g += scene.g; sum_b += scene.b;
            count++;
        }
    }
    if (count == 0) return;
    const float L = MAX(0.0001f, float((0.298912 * sum_r + 0.586611 * sum_g + 0.114478 * sum_b) / count));
    const float t = native_tone[0];
    const float c = native_tone[2];
    const float p = CLAMP(native_tone[3], 0.0f, 1.0f);
    const float denom = p * L + (1.0f - p) * 2.0f * c * t;
    if (t <= 0.0f || denom <= 0.000001f) return;
    const float target = CLAMP(t / denom, 0.05f, 16.0f);
    // A few percent come from the sampling itself and must not move the picture.
    if (Math::abs(target - native_tone_target) > 0.03f * native_tone_target) native_tone_target = target;
}

// The game approaches T by lerpRate per frame, but its picture is measured every frame and not every 20th:
// jumping that often made the light pump while the camera moved. One second is slow enough not to be seen.
void EDF6NativeMapContext3D::_approach_native_tone_exposure(double p_delta) {
    if (!native_tone_active || native_tone_env.is_null()) return;
    const float difference = native_tone_target - native_tone_exposure;
    if (Math::abs(difference) < 0.001f * native_tone_exposure) return;
    native_tone_exposure += difference * (1.0f - Math::exp(-float(MIN(p_delta, 0.1)) / 1.0f));
    _apply_fog_and_exposure();
}

void EDF6NativeMapContext3D::_notification(int p_what) {
    switch (p_what) {
        case NOTIFICATION_PROCESS: {
            if (native_tone_active && (native_tone_frame++ % 20) == 0) {
                _update_native_tone_exposure();
            }
            _approach_native_tone_exposure(get_process_delta_time());
            _follow_headlight();
        } break;
        case NOTIFICATION_POST_ENTER_TREE:
        case NOTIFICATION_ENTER_TREE: {
            if (!mac_path.is_empty() && !rab_path.is_empty() && !transient_preview_built) {
                rebuild_transient_preview();
            }
            // The light may have been switched while another scene tab was in front.
            callable_mp(this, &EDF6NativeMapContext3D::_sync_work_light).call_deferred();
        } break;
    }
}

bool EDF6NativeMapContext3D::rebuild_transient_preview() {
    // A failed reload may keep the last-good geometry visible for inspection,
    // but it must never be accepted as the current source for authoring.
    auto fail_rebuild = [&](const String &p_status) -> bool {
        load_status = p_status;
        set_meta(SNAME("load_status"), load_status);
        transient_preview_built = false;
        return false;
    };

    if (mac_path.is_empty() || rab_path.is_empty()) {
        return fail_rebuild("UNINITIALIZED");
    }

    Ref<EDF6NativeMapPreview> preview = EDF6NativeMapPreview::load_map_from_files(mac_path, rab_path, fmb_paths);
    if (preview.is_null() || !preview->is_valid()) {
        return fail_rebuild(preview.is_null() ? String("FAILED") : ("FAILED: " + preview->get_error()));
    }

    // Stage all replacement categories outside the current SceneTree. If any
    // Field/compound placement fails, leave the old groups and authored nodes.
    Node3D *staging_root = memnew(Node3D);
    if (!preview->build_preview_hierarchy(staging_root, nullptr, false)) {
        memdelete(staging_root);
        return fail_rebuild("FAILED: unable to instantiate native map preview hierarchy");
    }

    // Commit the complete candidate. No staged node has a serialized owner.
    clear_transient_preview();
    while (staging_root->get_child_count() > 0) {
        Node *group = staging_root->get_child(0);
        staging_root->remove_child(group);
        add_child(group);
    }
    memdelete(staging_root);

    // Ensure native map previews are well-lit in the 3D editor even when no
    // authored DirectionalLight3D / WorldEnvironment is present in the scene.
    if (Engine::get_singleton() && Engine::get_singleton()->is_editor_hint()) {
        _rebuild_preview_lighting();
    }

    mac_sha256 = preview->get_mac_sha256();
    rab_sha256 = preview->get_rab_sha256();
    map_family = preview->get_map_family();
    load_status = preview->get_load_status();
    placement_count = preview->get_placement_count();
    geometry_resolved = preview->get_geometry_resolved_count();
    field_resolved = preview->get_field_resolved_count();
    field_missing = preview->get_field_missing_count();
    material_fallback = preview->get_material_fallback_count();
    limited_preview = preview->get_limited_preview_count();
    unresolved_count = preview->get_unresolved_count();
    mosb_complete_count = preview->get_mosb_complete_count();
    mosb_partial_count = preview->get_mosb_partial_count();
    mosb_unresolved_count = preview->get_mosb_unresolved_count();
    tree_trunk_count = preview->get_tree_trunk_count();
    tree_limited_count = preview->get_tree_limited_count();
    tree_unresolved_count = preview->get_tree_unresolved_count();
    total_surfaces = preview->get_total_surfaces();
    total_vertices = preview->get_total_vertices();
    total_indices = preview->get_total_indices();

    set_meta(SNAME("edf6_is_native_map_context"), true);
    set_meta(SNAME("mac_path"), mac_path);
    set_meta(SNAME("mac_sha256"), mac_sha256);
    set_meta(SNAME("rab_path"), rab_path);
    set_meta(SNAME("rab_sha256"), rab_sha256);
    set_meta(SNAME("map_family"), map_family);
    set_meta(SNAME("load_status"), load_status);

    source_placements = preview->get_placements_info();
    transient_preview_built = true;
    for (int i = 0; i < placement_edits.size() && placement_edits_source_sha256 == mac_sha256; i++) {
        const Dictionary e = placement_edits[i];
        const int index = e.get("index", -1);
        if (index >= 0 && index < source_placements.size() && e.has("position") && e.has("rotation_deg")) {
            update_preview_placement(index, e["position"], e["rotation_deg"]);
        }
    }
    return true;
}

// Update the temporary parsed copy, never the source MAE or cached assets.
static void _profile_preview(const Dictionary &doc, const String &preset, const Dictionary &values) {
    for (const Dictionary &top : Array(doc.get("variables", Array()))) {
        if (String(top.get("name", "")).nocasecmp_to(preset) || String(top.get("type", "")) != "extra") continue;
        const Dictionary profile = top["value"];
        for (const Dictionary &field : Array(profile.get("variables", Array()))) {
            for (const KeyValue<Variant, Variant> &kv : values) {
                const PackedStringArray path = String(kv.key).split("/");
                if (path.is_empty() || field.get("name", "") != path[0]) continue;
                Dictionary node = field;
                for (int i = 1; i < path.size(); ++i) {
                    if (node.get("type", "") != "ptr") { node = Dictionary(); break; }
                    const Array children = node["value"];
                    const int index = path[i].to_int();
                    if (index < 0 || index >= children.size()) { node = Dictionary(); break; }
                    node = children[index];
                }
                if (node.get("type", "") == "double" && Math::is_finite(double(kv.value))) node["value"] = kv.value;
            }
        }
    }
}

void EDF6NativeMapContext3D::_rebuild_preview_lighting() {
    Node *old_light_group = get_node_or_null(NodePath("PreviewLighting_Transient"));
    if (old_light_group) {
        remove_child(old_light_group);
        memdelete(old_light_group);
    }

    built_work_light = work_light;
    String weather_mae;
    String weather_rab;
    _resolve_weather_sources(weather_mae, weather_rab);
    String env_status;
    _PreviewWeatherParsed weather;
    if (!weather_mae.is_empty()) {
        String mae_error;
        const Dictionary mae_root = EDF6NativeWeatherEnv::load_weathers_from_mae(weather_mae, mae_error);
        if (!mae_root.is_empty()) {
            if (has_meta("edf6_profile_preview")) {
                _profile_preview(mae_root, preview_weather_variant, get_meta("edf6_profile_preview"));
            }
            weather = _parse_weather_root(mae_root, preview_weather_variant);
            env_status += "Weather: " + weather_mae.get_file() + " preset '" + weather.preset_name + "'. ";
        } else {
            env_status += "MAE refused: " + mae_error + ". ";
        }
    }
    if (!weather.valid && !preview_weather_json_path.is_empty()) {
        weather = _parse_weathers_json(preview_weather_json_path, preview_weather_variant);
        if (weather.valid) env_status += "Weather: " + preview_weather_json_path.get_file() + ". ";
    }
    if (!weather.valid) env_status += "No native weather loaded; neutral preview lighting. ";
    preview_weather_loaded = weather.valid;
    const bool native_chain = preview_tone_chain == 0 && weather.valid && weather.has_tone;

    Node3D *light_group = memnew(Node3D);
    light_group->set_name("PreviewLighting_Transient");
    light_group->set_meta(SNAME("edf6_mission_transient_group"), true);
    light_group->set_meta(SNAME("edf6_mission_transient_preview"), true);

    if (weather.valid && !weather.lights.is_empty()) {
        for (int li = 0; li < weather.lights.size(); li++) {
            const _PreviewWeatherLight &src_l = weather.lights[li];
            DirectionalLight3D *dl = memnew(DirectionalLight3D);
            if (li == 0) dl->set_name("PreviewKeySun");
            else if (li == 1) dl->set_name("PreviewFillLight");
            else dl->set_name("PreviewBounceLight" + itos(li));

            const Vector3 aim = -src_l.to_light_dir;
            const Vector3 up = Math::abs(aim.y) > 0.96f ? Vector3(0.0f, 0.0f, 1.0f) : Vector3(0.0f, 1.0f, 0.0f);
            dl->set_transform(Transform3D(Basis::looking_at(aim, up), Vector3()));

            const float max_c = MAX(0.001f, MAX(src_l.color.r, MAX(src_l.color.g, src_l.color.b)));
            const Color norm_col(src_l.color.r / max_c, src_l.color.g / max_c, src_l.color.b / max_c);
            // Native chain: Godot multiplies light energy by pi and Lambert divides by pi, so energy 1.0 with the
            // raw MAE colour reproduces the game's NdotL * lightDiffuseColor (metoxys notes, addon v1.9.4).
            const float energy_scale = native_chain ? 1.0f : (li == 0 ? preview_sun_energy_scale : (li == 1 ? 2.2f : 1.15f));
            dl->set_color(norm_col);
            dl->set_param(Light3D::PARAM_ENERGY, max_c * energy_scale);
            if (native_chain && src_l.has_specular) {
                const float spec_max = MAX(src_l.specular.r, MAX(src_l.specular.g, src_l.specular.b));
                dl->set_param(Light3D::PARAM_SPECULAR, CLAMP(spec_max / max_c, 0.0f, 1.0f));
            }

            if (li == 0) {
                dl->set_shadow(preview_shadow_enabled);
                dl->set_shadow_mode(native_chain ? DirectionalLight3D::SHADOW_PARALLEL_2_SPLITS : DirectionalLight3D::SHADOW_PARALLEL_4_SPLITS);
                // Native sun shadow: two cascades to 120 m, faded out from 70 m (static engine facts).
                dl->set_param(Light3D::PARAM_SHADOW_MAX_DISTANCE, native_chain ? 120.0f : 900.0f);
                if (native_chain) {
                    dl->set_param(Light3D::PARAM_SHADOW_FADE_START, 70.0f / 120.0f);
                    // Native cascades: 0.1-27.5 m and 27.5-120 m (wiki, static).
                    dl->set_param(Light3D::PARAM_SHADOW_SPLIT_1_OFFSET, 27.5f / 120.0f);
                }
                dl->set_param(Light3D::PARAM_SHADOW_BIAS, 0.04f);
                dl->set_param(Light3D::PARAM_SHADOW_NORMAL_BIAS, 1.5f);
            } else {
                dl->set_shadow(false);
            }
            dl->set_meta(SNAME("edf6_mission_transient_preview"), true);
            light_group->add_child(dl);
        }
    } else {
        DirectionalLight3D *key_light = memnew(DirectionalLight3D);
        key_light->set_name("PreviewKeySun");
        key_light->set_rotation_degrees(Vector3(-45.0f, 38.0f, 0.0f));
        // Godot's light energy already includes the 1/PI of its diffuse term (see the native chain above).
        key_light->set_param(Light3D::PARAM_ENERGY, 1.1f);
        key_light->set_color(Color(1.0f, 0.97f, 0.92f));
        key_light->set_shadow(preview_shadow_enabled);
        key_light->set_shadow_mode(DirectionalLight3D::SHADOW_PARALLEL_4_SPLITS);
        key_light->set_param(Light3D::PARAM_SHADOW_MAX_DISTANCE, 900.0f);
        key_light->set_param(Light3D::PARAM_SHADOW_BIAS, 0.04f);
        key_light->set_param(Light3D::PARAM_SHADOW_NORMAL_BIAS, 1.5f);
        key_light->set_meta(SNAME("edf6_mission_transient_preview"), true);
        light_group->add_child(key_light);

        DirectionalLight3D *fill_light = memnew(DirectionalLight3D);
        fill_light->set_name("PreviewFillLight");
        fill_light->set_rotation_degrees(Vector3(-30.0f, -142.0f, 0.0f));
        fill_light->set_param(Light3D::PARAM_ENERGY, 0.3f);
        fill_light->set_color(Color(0.86f, 0.91f, 1.0f));
        fill_light->set_shadow(false);
        fill_light->set_meta(SNAME("edf6_mission_transient_preview"), true);
        light_group->add_child(fill_light);
    }

    Ref<ProceduralSkyMaterial> sky_mat;
    sky_mat.instantiate();
    if (weather.valid) {
        const Color key_c = !weather.lights.is_empty() ? weather.lights[0].color : Color(0.9f, 0.9f, 0.9f);
        const Color horizon = weather.sky_color.lerp(key_c, 0.35f);
        sky_mat->set_sky_top_color(weather.sky_color * Color(0.78f, 0.85f, 1.02f));
        sky_mat->set_sky_horizon_color(horizon * 1.15f);
        sky_mat->set_ground_bottom_color(weather.ambient * 0.9f);
        sky_mat->set_ground_horizon_color(horizon * 0.95f);
    } else {
        sky_mat->set_sky_top_color(Color(0.42f, 0.58f, 0.80f));
        sky_mat->set_sky_horizon_color(Color(0.76f, 0.80f, 0.85f));
        sky_mat->set_ground_bottom_color(Color(0.48f, 0.46f, 0.42f));
        sky_mat->set_ground_horizon_color(Color(0.68f, 0.70f, 0.72f));
    }

    Ref<Cubemap> sky_cube;
    Ref<Cubemap> env_cube;
    if (weather.valid && !weather_rab.is_empty()) {
        int cube_count = 0;
        String cube_error;
        if (!weather.sky_texture.is_empty()) {
            sky_cube = EDF6NativeWeatherEnv::load_cubemap_from_rab(weather_rab, weather.sky_texture, 0, cube_count, cube_error);
            env_status += sky_cube.is_valid() ? "Sky cubemap " + weather.sky_texture + ". " : "Sky cubemap unavailable: " + cube_error + ". ";
        }
        if (!weather.env_texture.is_empty()) {
            cube_error = String();
            env_cube = EDF6NativeWeatherEnv::load_cubemap_from_rab(weather_rab, weather.env_texture, 0, cube_count, cube_error);
            env_status += env_cube.is_valid() ? vformat("Reflections from local environment cube 0 of %d (%s); per-fragment local cubemap grid not modeled. ", cube_count, weather.env_texture) : "Environment cubemap unavailable: " + cube_error + ". ";
        }
    }
    Ref<Sky> sky;
    sky.instantiate();
    if (sky_cube.is_valid() || env_cube.is_valid()) {
        Ref<Shader> sky_shader;
        sky_shader.instantiate();
        sky_shader->set_code(EDF6_PREVIEW_SKY_SHADER);
        Ref<ShaderMaterial> sky_shader_mat;
        sky_shader_mat.instantiate();
        sky_shader_mat->set_shader(sky_shader);
        sky_shader_mat->set_shader_parameter(StringName("u_has_sky"), sky_cube.is_valid());
        sky_shader_mat->set_shader_parameter(StringName("u_has_env"), env_cube.is_valid());
        if (sky_cube.is_valid()) sky_shader_mat->set_shader_parameter(StringName("u_sky_cube"), sky_cube);
        if (env_cube.is_valid()) sky_shader_mat->set_shader_parameter(StringName("u_env_cube"), env_cube);
        sky_shader_mat->set_shader_parameter(StringName("u_sky_mul"), Vector3(weather.sky_mul.r, weather.sky_mul.g, weather.sky_mul.b));
        sky->set_material(sky_shader_mat);
    } else {
        sky->set_material(sky_mat);
    }

    Ref<Environment> env;
    env.instantiate();
    env->set_background(Environment::BG_SKY);
    env->set_sky(sky);
    env->set_ambient_source(Environment::AMBIENT_SOURCE_SKY);
    if (weather.valid) {
        env->set_ambient_light_color(weather.ambient);
        env->set_ambient_light_sky_contribution(0.50f);
        env->set_ambient_light_energy(1.85f);
    } else {
        env->set_ambient_light_energy(0.8f);
    }
    Ref<CameraAttributesPractical> camera_attributes;
    if (native_chain) {
        // MAE chain: the native final combine is linear (scene * tone + blooms);
        // _tone[0] (target) drives Godot auto exposure, _tone[4] (per-frame lerp)
        // its speed at 60 fps. center/power/RGBLengthMax are not modeled.
        env->set_ambient_source(Environment::AMBIENT_SOURCE_COLOR);
        env->set_ambient_light_color(weather.ambient_raw);
        env->set_ambient_light_energy(1.0f);
        env->set_reflection_source(env_cube.is_valid() ? Environment::REFLECTION_SOURCE_SKY : Environment::REFLECTION_SOURCE_DISABLED);
        env->set_tonemapper(Environment::TONE_MAPPER_LINEAR);
        // The native sky is drawn in the distant pass after deferred fog; fog does not cover it.
        env->set_fog_sky_affect(0.0f);
        // EDF6 shaders perform no gamma conversion and present into a non-sRGB UNORM target
        // (textures are mostly non-sRGB, sky BC7 is sRGB-decoded). Godot always encodes its
        // output linear->sRGB; this 1D colour-correction LUT applies the exact inverse so the
        // preview shows the same values the game would, without per-shader changes.
        {
            Ref<Image> lut = Image::create_empty(256, 1, false, Image::FORMAT_RGBF);
            for (int i = 0; i < 256; i++) {
                const float x = float(i) / 255.0f;
                const float lin = x <= 0.04045f ? x / 12.92f : Math::pow((x + 0.055f) / 1.055f, 2.4f);
                lut->set_pixel(i, 0, Color(lin, lin, lin));
            }
            env->set_adjustment_enabled(true);
            env->set_adjustment_color_correction(ImageTexture::create_from_image(lut));
        }
        // Exposure: the game's T = t / (p*L + (1-p)*2*c*t) with L = mean RGB length
        // (clamped to RGBLengthMax) over the central quarter, approached by lerpRate
        // per frame. Measured from the rendered view in NOTIFICATION_PROCESS.
        for (int i = 0; i < 5; i++) native_tone[i] = weather.tone[i];
        native_tone_active = work_light == WORK_LIGHT_GAME;
        native_tone_env = env;
        native_tone_frame = 0;
        set_process(true);
        // Native bloom (_highBloom: strength above cutoff, luminance capped) is not modeled:
        // Godot glow over-amplifies a few HDR-bright surfaces into white blobs that the
        // native high-pass + small Gaussian does not produce. Glow stays off in this chain.
        env->set_glow_enabled(false);
        env_status += vformat("Tone chain: linear, no output gamma (game-like), exposure T = t/(p*L+(1-p)*2ct) with t %.3f c %.3f p %.2f. ",
                weather.tone[0], weather.tone[2], weather.tone[3]);
    } else {
        native_tone_active = false;
        native_tone_env.unref();
        native_tone_exposure = 1.0f;
        set_process(work_light == WORK_LIGHT_HEAD);
        env->set_tonemapper(Environment::TONE_MAPPER_ACES);
        env_status += "Tone chain: legacy ACES preview. ";
    }
    env->set_fog_mode(Environment::FOG_MODE_DEPTH);
    env->set_fog_light_color(weather.valid ? weather.fog_color : Color(0.72f, 0.74f, 0.76f));
    // Without weather data the neutral fog only hints depth; the old 140-1400 m / 0.85 fog
    // turned a map seen from its framing distance (~1 km) almost white.
    env->set_fog_depth_begin(weather.valid ? weather.fog_begin : 500.0f);
    env->set_fog_depth_end(weather.valid ? weather.fog_end : 3500.0f);
    env->set_fog_density(weather.valid ? weather.fog_density : 0.45f);
    native_post_material.unref();
    if (native_chain && (weather.has_fog_raw || weather.has_bfog_raw || weather.has_bloom)) {
        // Native fog order (wiki, static): RGB raised to at least _brightnessFog colour x
        // amount (max-blend), then lerped toward _fog colour; the sky (distant pass) is not
        // fogged. Godot has no max-blend fog, so both run in one full-screen pass drawn
        // first among transparents (water/glass draw over it unfogged).
        static const char *fog_code = R"FOG(shader_type spatial;
render_mode unshaded, cull_disabled, depth_test_disabled, depth_draw_never, shadows_disabled, fog_disabled;
uniform sampler2D screen_tex : hint_screen_texture, filter_nearest;
uniform sampler2D depth_tex : hint_depth_texture, filter_nearest;
uniform vec4 fog_color = vec4(0.0);
uniform vec3 fog_params = vec3(0.0, 1.0, 1.0);
uniform vec4 bfog_color = vec4(0.0);
uniform vec3 bfog_params = vec3(0.0, 1.0, 1.0);
uniform bool fog_on = true;
// Native bloom (wiki, ktaro static): input = image * exposure T; high-pass factor
// saturate(L/width + 1 - cutoff/width) with an Lmax/L cap; 15-tap Gaussian sigma 3 texels;
// B1 at 1/8, B2 at 1/32 (the 1/8 image averaged 4x4); final saturate(T*scene + s1*B1 + s2*B2).
// Approximation: screen mip levels 3 and 5, 5x5 taps at 3-texel spacing.
uniform sampler2D bloom_tex : hint_screen_texture, filter_linear_mipmap;
uniform vec4 high_bloom = vec4(0.0);
uniform vec4 low_bloom = vec4(0.0);
uniform float exposure = 1.0;
vec3 bloom_level(vec2 uv, float lod, vec4 b) {
    if (b.x <= 0.0) return vec3(0.0);
    vec2 texel = exp2(lod) / vec2(textureSize(bloom_tex, 0));
    vec3 acc = vec3(0.0);
    float wsum = 0.0;
    for (int j = -2; j <= 2; j++) {
        for (int i = -2; i <= 2; i++) {
            vec2 o = vec2(float(i), float(j)) * 3.0;
            float w = exp(-dot(o, o) / 18.0);
            vec3 c = textureLod(bloom_tex, uv + o * texel, lod).rgb * exposure;
            float L = dot(c, vec3(0.298912, 0.586611, 0.114478));
            float width = max(b.w, 0.0001);
            float k = clamp(L / width + 1.0 - b.z / width, 0.0, 1.0);
            float cap = (b.y > 0.0 && L > b.y) ? b.y / L : 1.0;
            acc += c * k * cap * w;
            wsum += w;
        }
    }
    return acc / max(wsum, 0.0001) * b.x;
}
void vertex() {
    POSITION = vec4(VERTEX.xy, 1.0, 1.0);
}
void fragment() {
    vec3 base = texture(screen_tex, SCREEN_UV).rgb;
    float depth = texture(depth_tex, SCREEN_UV).r;
    if (fog_on && depth > 0.0000001) {
        vec4 view = INV_PROJECTION_MATRIX * vec4(SCREEN_UV * 2.0 - 1.0, depth, 1.0);
        float d = length(view.xyz / view.w);
        float b = pow(clamp((d - bfog_params.x) / bfog_params.y, 0.0, 1.0), bfog_params.z) * bfog_color.a;
        base = max(base, bfog_color.rgb * b);
        float f = pow(clamp((d - fog_params.x) / fog_params.y, 0.0, 1.0), fog_params.z) * fog_color.a;
        base = mix(base, fog_color.rgb, f);
    }
    // Displayed = T * (this output); add the blooms in post-exposure units.
    vec3 bloom = bloom_level(SCREEN_UV, 3.0, high_bloom) + bloom_level(SCREEN_UV, 5.0, low_bloom);
    ALBEDO = base + bloom / max(exposure, 0.0001);
}
)FOG";
        Ref<Shader> fog_shader;
        fog_shader.instantiate();
        fog_shader->set_code(fog_code);
        Ref<ShaderMaterial> fog_mat;
        fog_mat.instantiate();
        fog_mat->set_shader(fog_shader);
        fog_mat->set_render_priority(Material::RENDER_PRIORITY_MIN);
        if (weather.has_fog_raw) {
            fog_mat->set_shader_parameter("fog_color", weather.fog_raw_color);
            fog_mat->set_shader_parameter("fog_params", Vector3(weather.fog_raw_begin, MAX(1.0f, weather.fog_raw_end - weather.fog_raw_begin), weather.fog_raw_curve));
        }
        if (weather.has_bloom && work_light == WORK_LIGHT_GAME) {
            fog_mat->set_shader_parameter("high_bloom", Vector4(weather.high_bloom[0], weather.high_bloom[1], weather.high_bloom[2], weather.high_bloom[3]));
            fog_mat->set_shader_parameter("low_bloom", Vector4(weather.low_bloom[0], weather.low_bloom[1], weather.low_bloom[2], weather.low_bloom[3]));
        }
        native_post_material = fog_mat;
        if (weather.has_bfog_raw) {
            fog_mat->set_shader_parameter("bfog_color", weather.bfog_color);
            fog_mat->set_shader_parameter("bfog_params", Vector3(weather.bfog_begin, weather.bfog_width, weather.bfog_curve));
        }
        Ref<QuadMesh> quad;
        quad.instantiate();
        quad->set_size(Size2(2, 2));
        quad->set_material(fog_mat);
        MeshInstance3D *fog_quad = memnew(MeshInstance3D);
        fog_quad->set_name("PreviewNativeFogPass");
        fog_quad->set_mesh(quad);
        fog_quad->set_extra_cull_margin(16384.0f);
        fog_quad->set_cast_shadows_setting(GeometryInstance3D::SHADOW_CASTING_SETTING_OFF);
        fog_quad->set_meta(SNAME("edf6_mission_transient_preview"), true);
        light_group->add_child(fog_quad);
        env_status += vformat("Fog: MAE _fog %.0f+%.0f m and _brightnessFog %.0f+%.0f m (max-blend) in one screen pass. ",
                weather.fog_raw_begin, weather.fog_raw_end - weather.fog_raw_begin, weather.bfog_begin, weather.bfog_width);
        if (weather.has_bloom) {
            env_status += vformat("Bloom: native high-pass x exposure, high %.2f @1/8 (cut %.2f), low %.2f @1/32 (cut %.2f), mip approximation. ",
                    weather.high_bloom[0], weather.high_bloom[2], weather.low_bloom[0], weather.low_bloom[2]);
        }
    }

    if (work_light != WORK_LIGHT_GAME) {
        // The same light everywhere, so a cave shows its walls. The headlight adds the shape: it shines where the view looks.
        for (int i = 0; i < light_group->get_child_count(); i++) {
            if (Light3D *light = Object::cast_to<Light3D>(light_group->get_child(i))) light->set_visible(false);
        }
        env->set_ambient_source(Environment::AMBIENT_SOURCE_COLOR);
        env->set_ambient_light_color(Color(1, 1, 1));
        env->set_ambient_light_energy(work_light == WORK_LIGHT_HEAD ? 0.35f : 1.0f);
        env->set_reflection_source(Environment::REFLECTION_SOURCE_DISABLED);
        // Without the correction to the game's output the dark rock textures get brighter and bright ones do not burn out.
        env->set_adjustment_enabled(false);
        if (work_light == WORK_LIGHT_HEAD) {
            DirectionalLight3D *headlight = memnew(DirectionalLight3D);
            headlight->set_name("PreviewHeadlight");
            headlight->set_param(Light3D::PARAM_ENERGY, 1.0f);
            headlight->set_param(Light3D::PARAM_SPECULAR, 0.0f);
            headlight->set_sky_mode(DirectionalLight3D::SKY_MODE_LIGHT_ONLY);
            light_group->add_child(headlight);
        }
        env_status += "Working light of the editor, not the map's light. ";
    }

    WorldEnvironment *world_env = memnew(WorldEnvironment);
    world_env->set_name("PreviewWorldEnvironment");
    world_env->set_environment(env);
    if (camera_attributes.is_valid()) world_env->set_camera_attributes(camera_attributes);
    world_env->set_meta(SNAME("edf6_mission_transient_preview"), true);
    light_group->add_child(world_env);

    add_child(light_group);
    add_to_group(SNAME("_edf6_map_light"));
    _apply_fog_and_exposure();
    _follow_headlight();
    preview_environment_status = env_status.strip_edges() + " Preview approximation, not EDF6 pixel parity.";
}

void EDF6NativeMapContext3D::set_preview_fog_enabled(bool p_enabled) {
    preview_fog_enabled = p_enabled;
    _apply_fog_and_exposure();
}

void EDF6NativeMapContext3D::_apply_fog_and_exposure() {
    Node *light_group = get_node_or_null(NodePath("PreviewLighting_Transient"));
    if (!light_group) return;
    if (native_post_material.is_valid()) {
        native_post_material->set_shader_parameter("fog_on", _fog_on());  // fog term of the native screen pass
        native_post_material->set_shader_parameter("exposure", _exposure());
    }
    WorldEnvironment *world_env = Object::cast_to<WorldEnvironment>(light_group->get_node_or_null(NodePath("PreviewWorldEnvironment")));
    if (world_env && world_env->get_environment().is_valid()) {
        world_env->get_environment()->set_fog_enabled(_fog_on() && native_post_material.is_null());
        world_env->get_environment()->set_tonemap_exposure(_exposure());
    }
}

int EDF6NativeMapContext3D::work_light = EDF6NativeMapContext3D::WORK_LIGHT_GAME;
bool EDF6NativeMapContext3D::work_fog = true;
float EDF6NativeMapContext3D::work_brightness = 1.0f;

void EDF6NativeMapContext3D::set_work_light(int p_light, bool p_fog, float p_brightness) {
    work_light = CLAMP(p_light, (int)WORK_LIGHT_GAME, (int)WORK_LIGHT_FULL);
    work_fog = p_fog;
    work_brightness = Math::is_finite(p_brightness) ? CLAMP(p_brightness, 0.25f, 8.0f) : 1.0f;
    SceneTree *tree = SceneTree::get_singleton();
    if (!tree) return;
    for (Node *node : tree->get_nodes_in_group(SNAME("_edf6_map_light"))) {
        EDF6NativeMapContext3D *context = Object::cast_to<EDF6NativeMapContext3D>(node);
        if (context) context->_sync_work_light();
    }
}

void EDF6NativeMapContext3D::_sync_work_light() {
    if (!is_inside_tree() || !has_node(NodePath("PreviewLighting_Transient"))) return;
    if (built_work_light != work_light) _rebuild_preview_lighting();
    else _apply_fog_and_exposure();
}

void EDF6NativeMapContext3D::_follow_headlight() {
#ifdef TOOLS_ENABLED
    if (!is_inside_tree()) return;
    Node3D *light = Object::cast_to<Node3D>(get_node_or_null(NodePath("PreviewLighting_Transient/PreviewHeadlight")));
    Node3DEditorViewport *view = light && Node3DEditor::get_singleton() ? Node3DEditor::get_singleton()->get_last_used_viewport() : nullptr;
    if (view && view->get_camera_3d()) light->set_global_basis(view->get_camera_3d()->get_global_basis().orthonormalized());
#endif
}

void EDF6NativeMapContext3D::set_preview_shadow_enabled(bool p_enabled) {
    preview_shadow_enabled = p_enabled;
    Node *light_group = get_node_or_null(NodePath("PreviewLighting_Transient"));
    if (!light_group) return;
    DirectionalLight3D *key_sun = Object::cast_to<DirectionalLight3D>(light_group->get_node_or_null(NodePath("PreviewKeySun")));
    if (key_sun) {
        key_sun->set_shadow(p_enabled);
    }
}

void EDF6NativeMapContext3D::set_preview_weather_json_path(const String &p_path) {
    preview_weather_json_path = p_path;
    if (is_inside_tree() && Engine::get_singleton() && Engine::get_singleton()->is_editor_hint()) {
        _rebuild_preview_lighting();
    }
}

void EDF6NativeMapContext3D::set_preview_sun_energy_scale(float p_scale) {
    preview_sun_energy_scale = CLAMP(p_scale, 0.25f, 8.0f);
    if (is_inside_tree() && Engine::get_singleton() && Engine::get_singleton()->is_editor_hint()) {
        _rebuild_preview_lighting();
    }
}

void EDF6NativeMapContext3D::set_preview_exposure(float p_exposure) {
    preview_exposure = CLAMP(p_exposure, 0.1f, 4.0f);
    if (is_inside_tree() && Engine::get_singleton() && Engine::get_singleton()->is_editor_hint()) {
        _rebuild_preview_lighting();
    }
}

Dictionary EDF6NativeMapContext3D::verify_map_workspace(const String &p_manifest_or_dir) {
    const EDF6MapToolsWorkspace::Workspace ws = EDF6MapToolsWorkspace::load_and_verify(p_manifest_or_dir);
    Dictionary d;
    d["valid"] = ws.valid;
    d["error"] = ws.error;
    d["map_family"] = ws.map_family;
    d["build_mode"] = ws.build_mode;
    d["resources"] = ws.resources.size();
    d["assets"] = ws.assets.size();
    d["instances"] = ws.instances.size();
    d["navigation_runtime_files"] = ws.navigation_runtime_files;
    return d;
}

void EDF6NativeMapContext3D::set_preview_weather_source_dir(const String &p_dir) {
    preview_weather_source_dir = p_dir.strip_edges();
    if (is_inside_tree() && Engine::get_singleton() && Engine::get_singleton()->is_editor_hint()) {
        _rebuild_preview_lighting();
    }
}

void EDF6NativeMapContext3D::set_preview_tone_chain(int p_mode) {
    preview_tone_chain = CLAMP(p_mode, 0, 1);
    if (is_inside_tree() && Engine::get_singleton() && Engine::get_singleton()->is_editor_hint()) {
        _rebuild_preview_lighting();
    }
    notify_property_list_changed();
}

void EDF6NativeMapContext3D::_validate_property(PropertyInfo &p_property) const {
    // The MAE chain uses the raw weather light colours (game diffuse); the sun scale only
    // applies to the legacy ACES preview, so it is shown read-only there.
    if (p_property.name == "preview_sun_energy_scale" && preview_tone_chain == 0) {
        p_property.usage |= PROPERTY_USAGE_READ_ONLY;
    }
}

void EDF6NativeMapContext3D::set_preview_weather_variant(const String &p_variant) {
    preview_weather_variant = p_variant.is_empty() ? String("fine") : p_variant;
    if (is_inside_tree() && Engine::get_singleton() && Engine::get_singleton()->is_editor_hint()) {
        _rebuild_preview_lighting();
    }
}

bool EDF6NativeMapContext3D::apply_preview_weather() {
    if (!is_inside_tree()) return false;
    _rebuild_preview_lighting();
    return (preview_weather_json_path.is_empty() && preview_weather_source_dir.is_empty()) || preview_weather_loaded;
}

void EDF6NativeMapContext3D::clear_transient_preview() {
    EDF6NativeMapPreview::clear_transient_preview(this);
    transient_preview_built = false;
}

// Only source MAPB placement transforms are editable in K7; this does NOT edit
// child MOSB models, TRB procedural rules, or field geometry.
static Array _native_vec3_array(const Vector3 &p_vec) {
    Array a;
    a.push_back((double)p_vec.x);
    a.push_back((double)p_vec.y);
    a.push_back((double)p_vec.z);
    return a;
}

bool EDF6NativeMapContext3D::update_preview_placement(int p_index, const Vector3 &p_position, const Vector3 &p_rotation_deg, bool p_is_override) {
    if (!transient_preview_built) return false;
    for (int g = 0; g < get_child_count(); g++) {
        Node *group = get_child(g);
        if (!group || !group->has_meta(SNAME("edf6_mission_transient_group")) ||
                !(bool)group->get_meta(SNAME("edf6_mission_transient_group"))) continue;
        for (int n = 0; n < group->get_child_count(); n++) {
            Node3D *node = Object::cast_to<Node3D>(group->get_child(n));
            if (!node || !node->has_meta(SNAME("edf6_mission_transient_preview")) ||
                    !(bool)node->get_meta(SNAME("edf6_mission_transient_preview")) ||
                    !node->has_meta(SNAME("edf6_placement_index")) ||
                    (int)node->get_meta(SNAME("edf6_placement_index")) != p_index) continue;
            node->set_position(p_position);
            const EDF6MapRotation::Columns a = EDF6MapRotation::columns_from_degrees(
                    p_rotation_deg.x, p_rotation_deg.y, p_rotation_deg.z);
            node->set_basis(Basis(Vector3(a.x[0], a.x[1], a.x[2]),
                    Vector3(a.y[0], a.y[1], a.y[2]),
                    Vector3(a.z[0], a.z[1], a.z[2])));
            if (p_is_override) node->set_meta(SNAME("edf6_transform_override"), true);
            else if (node->has_meta(SNAME("edf6_transform_override"))) node->remove_meta(SNAME("edf6_transform_override"));
            return true;
        }
    }
    return false;
}

void EDF6NativeMapContext3D::set_placement_edits(const Array &p_edits) {
    // Can be called by scene deserialization before native source is available.
    for (int i = 0; i < p_edits.size(); i++) {
        if (p_edits[i].get_type() != Variant::DICTIONARY) {
            ERR_PRINT("Invalid native placement override item");
            return;
        }
        const Dictionary d = p_edits[i];
        if (!d.has("index") || !d.has("position") || !d.has("rotation_deg") ||
                d["index"].get_type() != Variant::INT ||
                d["position"].get_type() != Variant::VECTOR3 ||
                d["rotation_deg"].get_type() != Variant::VECTOR3) {
            ERR_PRINT("Invalid native placement override shape");
            return;
        }
        const int index = d["index"];
        const Vector3 pos = d["position"];
        const Vector3 rot = d["rotation_deg"];
        if (index < 0 || !pos.is_finite() || !rot.is_finite()) {
            ERR_PRINT("Invalid native placement override values");
            return;
        }
        for (int j = 0; j < i; j++) {
            const Dictionary prev = p_edits[j];
            if ((int)prev["index"] == index) {
                ERR_PRINT("Duplicate native placement override index");
                return;
            }
        }
        if (!source_placements.is_empty() && index >= source_placements.size()) {
            ERR_PRINT("Native placement override index exceeds source placement count");
            return;
        }
    }
    const Array old_edits = placement_edits;
    placement_edits = p_edits.duplicate(true);
    if (placement_edits.is_empty()) placement_edits_source_sha256 = String();
    if (transient_preview_built) {
        // Reset only previously edited placements; never touch unrelated native nodes.
        for (int i = 0; i < old_edits.size(); i++) {
            const Dictionary old = old_edits[i];
            const int index = old["index"];
            if (index < 0 || index >= source_placements.size()) continue;
            const Dictionary p = source_placements[index];
            update_preview_placement(index, p["position"], p["rotation_deg"], false);
        }
        for (int i = 0; i < placement_edits.size() && placement_edits_source_sha256 == mac_sha256; i++) {
            const Dictionary d = placement_edits[i];
            update_preview_placement(d["index"], d["position"], d["rotation_deg"]);
        }
    }
}

Dictionary EDF6NativeMapContext3D::get_source_placement(int p_index) const {
    if (p_index < 0 || p_index >= source_placements.size()) return Dictionary();
    const Dictionary d = source_placements[p_index];
    return d.duplicate(true);
}

// The same rule as get_preview_proxy_for_placement, for all placements in one pass.
Vector<Node3D *> EDF6NativeMapContext3D::get_preview_proxies() const {
    Vector<Node3D *> out;
    if (!transient_preview_built || mac_sha256.length() != 64 || source_placements.size() != placement_count) return out;
    out.resize(placement_count);
    Node3D **write = out.ptrw();
    Vector<bool> ambiguous;
    ambiguous.resize(placement_count);
    for (int i = 0; i < placement_count; i++) {
        write[i] = nullptr;
        ambiguous.write[i] = false;
    }
    for (int g = 0; g < get_child_count(); g++) {
        Node *group = get_child(g);
        if (!group || !(bool)group->get_meta(SNAME("edf6_mission_transient_group"), false)) continue;
        for (int n = 0; n < group->get_child_count(); n++) {
            Node3D *proxy = Object::cast_to<Node3D>(group->get_child(n));
            if (!proxy || !proxy->has_meta(SNAME("edf6_placement_index")) || !(bool)proxy->get_meta(SNAME("edf6_mission_transient_preview"), false)) continue;
            const Variant raw_index = proxy->get_meta(SNAME("edf6_placement_index"));
            if (raw_index.get_type() != Variant::INT || (int64_t)raw_index < 0 || (int64_t)raw_index >= placement_count) continue;
            const int index = (int)raw_index;
            if (write[index]) ambiguous.write[index] = true;
            write[index] = proxy;
        }
    }
    for (int i = 0; i < placement_count; i++) {
        if (ambiguous[i]) write[i] = nullptr;
    }
    return out;
}

Node3D *EDF6NativeMapContext3D::get_preview_proxy_for_placement(int p_index) const {
    // The old last-good hierarchy can remain visible after a failed reload.
    // It is not eligible for selection/editing until the current source builds.
    if (!transient_preview_built || mac_sha256.length() != 64 ||
            source_placements.size() != placement_count ||
            p_index < 0 || p_index >= source_placements.size()) {
        return nullptr;
    }

    Node3D *found = nullptr;
    for (int g = 0; g < get_child_count(); g++) {
        Node *group = get_child(g);
        if (!group || !group->has_meta(SNAME("edf6_mission_transient_group")) ||
                !(bool)group->get_meta(SNAME("edf6_mission_transient_group"))) {
            continue;
        }
        for (int n = 0; n < group->get_child_count(); n++) {
            Node3D *proxy = Object::cast_to<Node3D>(group->get_child(n));
            if (!proxy || !proxy->has_meta(SNAME("edf6_mission_transient_preview")) ||
                    !(bool)proxy->get_meta(SNAME("edf6_mission_transient_preview")) ||
                    !proxy->has_meta(SNAME("edf6_placement_index"))) {
                continue;
            }
            const Variant raw_index = proxy->get_meta(SNAME("edf6_placement_index"));
            if (raw_index.get_type() != Variant::INT || (int64_t)raw_index != p_index) {
                continue;
            }
            // Ambiguous duplicate proxies are not an authoritative selection.
            if (found != nullptr) {
                return nullptr;
            }
            found = proxy;
        }
    }
    return found;
}

int EDF6NativeMapContext3D::get_placement_index_for_preview_node(Node *p_node) const {
    if (!transient_preview_built || p_node == nullptr) {
        return -1;
    }
    // Walk from a selected MOSB part/mesh to its MAPB parent proxy. Every
    // traversed descendant must be transient-owned; a user-authored child
    // under an otherwise valid preview is not a MAPB placement selection.
    for (Node *cursor = p_node; cursor != nullptr && cursor != this; cursor = cursor->get_parent()) {
        if (!cursor->has_meta(SNAME("edf6_mission_transient_preview")) ||
                !(bool)cursor->get_meta(SNAME("edf6_mission_transient_preview"))) {
            return -1;
        }
        Node *parent = cursor->get_parent();
        if (!parent) {
            return -1;
        }
        if (parent->get_parent() != this) {
            continue;
        }
        if (!parent->has_meta(SNAME("edf6_mission_transient_group")) ||
                !(bool)parent->get_meta(SNAME("edf6_mission_transient_group")) ||
                !cursor->has_meta(SNAME("edf6_placement_index"))) {
            return -1;
        }
        const Variant raw_index = cursor->get_meta(SNAME("edf6_placement_index"));
        if (raw_index.get_type() != Variant::INT) {
            return -1;
        }
        const int64_t index = raw_index;
        if (index < 0 || index >= source_placements.size()) {
            return -1;
        }
        return get_preview_proxy_for_placement((int)index) == cursor ? (int)index : -1;
    }
    return -1;
}

// The transient preview has no physics colliders or serialized mesh owners.
// A viewport picker therefore uses broadphase AABBs and mesh triangle BVHs,
// and only promotes a hit after NAT-08's ownership/uniqueness verification.
// Non-transient author nodes below a preview are never traversed.
static void _pick_native_preview_meshes(const EDF6NativeMapContext3D *p_context, Node *p_node,
        const Vector3 &p_start, const Vector3 &p_end, const Vector3 &p_world_origin,
        real_t &r_best_distance, int &r_best_index, Vector3 &r_best_point) {
    if (!p_node->has_meta(SNAME("edf6_mission_transient_preview")) ||
            !(bool)p_node->get_meta(SNAME("edf6_mission_transient_preview"))) {
        return;
    }

    MeshInstance3D *instance = Object::cast_to<MeshInstance3D>(p_node);
    if (instance && instance->is_visible_in_tree()) {
        const Ref<Mesh> mesh = instance->get_mesh();
        if (mesh.is_valid() && mesh->get_surface_count() > 0) {
            const Transform3D transform = instance->get_global_transform();
            if (!Math::is_zero_approx(transform.basis.determinant())) {
                const Transform3D inverse = transform.affine_inverse();
                const Vector3 local_start = inverse.xform(p_start);
                const Vector3 local_end = inverse.xform(p_end);
                if (mesh->get_aabb().intersects_segment(local_start, local_end)) {
                    const Ref<TriangleMesh> triangles = mesh->generate_triangle_mesh();
                    Vector3 local_hit;
                    Vector3 local_normal;
                    if (triangles.is_valid() && triangles->intersect_segment(
                            local_start, local_end, local_hit, local_normal)) {
                        const Vector3 world_hit = transform.xform(local_hit);
                        const real_t distance = world_hit.distance_to(p_world_origin);
                        if (distance < r_best_distance) {
                            const int index = p_context->get_placement_index_for_preview_node(instance);
                            if (index >= 0) {
                                r_best_distance = distance;
                                r_best_index = index;
                                r_best_point = world_hit;
                            }
                        }
                    }
                }
            }
        }
    }
    for (int i = 0; i < p_node->get_child_count(); i++) {
        _pick_native_preview_meshes(p_context, p_node->get_child(i), p_start, p_end,
                p_world_origin, r_best_distance, r_best_index, r_best_point);
    }
}

Dictionary EDF6NativeMapContext3D::pick_preview_placement_ray(const Vector3 &p_world_origin,
        const Vector3 &p_world_direction, real_t p_max_distance) const {
    Dictionary result;
    if (!transient_preview_built || mac_sha256.length() != 64 ||
            source_placements.size() != placement_count ||
            !p_world_origin.is_finite() || !p_world_direction.is_finite() ||
            !Math::is_finite(p_max_distance) || p_max_distance <= 0 ||
            p_world_direction.length_squared() < (real_t)1e-12) {
        return result;
    }

    const Vector3 end = p_world_origin + p_world_direction.normalized() * p_max_distance;
    if (!end.is_finite()) return result;
    real_t best_distance = p_max_distance;
    int best_index = -1;
    Vector3 best_point;
    for (int g = 0; g < get_child_count(); g++) {
        Node *group = get_child(g);
        if (!group || !group->has_meta(SNAME("edf6_mission_transient_group")) ||
                !(bool)group->get_meta(SNAME("edf6_mission_transient_group"))) {
            continue;
        }
        for (int n = 0; n < group->get_child_count(); n++) {
            _pick_native_preview_meshes(this, group->get_child(n), p_world_origin, end,
                    p_world_origin, best_distance, best_index, best_point);
        }
    }
    if (best_index < 0) return result;
    result["index"] = best_index;
    result["distance"] = best_distance;
    result["hit_position"] = best_point;
    return result;
}

bool EDF6NativeMapContext3D::set_placement_edit(int p_index, const Vector3 &p_position, const Vector3 &p_rotation_deg) {
    if (!transient_preview_built || p_index < 0 || source_placements.is_empty() || p_index >= source_placements.size() ||
            mac_sha256.is_empty() || (!placement_edits_source_sha256.is_empty() && placement_edits_source_sha256 != mac_sha256) ||
            !p_position.is_finite() || !p_rotation_deg.is_finite()) return false;
    // A panel or future viewport gizmo must never author a patch for a
    // missing, ambiguous or last-good-only native preview proxy.
    if (get_preview_proxy_for_placement(p_index) == nullptr) return false;
    if (placement_edits_source_sha256.is_empty()) placement_edits_source_sha256 = mac_sha256;
    Dictionary d;
    d["index"] = p_index;
    d["position"] = p_position;
    d["rotation_deg"] = p_rotation_deg;
    Array updated = placement_edits.duplicate(true);
    bool replaced = false;
    for (int i = 0; i < updated.size(); i++) {
        const Dictionary old = updated[i];
        if ((int)old["index"] == p_index) {
            updated[i] = d;
            replaced = true;
            break;
        }
    }
    if (!replaced) updated.push_back(d);
    set_placement_edits(updated);
    return true;
}

bool EDF6NativeMapContext3D::remove_placement_edit(int p_index) {
    Array updated;
    bool found = false;
    for (int i = 0; i < placement_edits.size(); i++) {
        const Dictionary d = placement_edits[i];
        if ((int)d["index"] == p_index) {
            found = true;
        } else {
            updated.push_back(d);
        }
    }
    if (found) set_placement_edits(updated);
    return found;
}

bool EDF6NativeMapContext3D::export_placement_patch(const String &p_output_json) const {
    if (!transient_preview_built || source_placements.size() != placement_count ||
            (!placement_edits.is_empty() && placement_edits_source_sha256 != mac_sha256) ||
            mac_sha256.length() != 64 || p_output_json == mac_path ||
            FileAccess::exists(p_output_json)) return false;
    Dictionary doc;
    doc["schema"] = "edf6-native-mapb-transform-edits-v1";
    doc["source_mac_sha256"] = mac_sha256;
    doc["source_placement_count"] = placement_count;
    Array edits;
    for (int i = 0; i < placement_edits.size(); i++) {
        const Dictionary e = placement_edits[i];
        const int index = e["index"];
        if (index < 0 || index >= source_placements.size()) return false;
        const Dictionary p = source_placements[index];
        const Vector3 original_pos = p["position"];
        const Vector3 original_rot = p["rotation_deg"];
        const Vector3 edited_pos = e["position"];
        const Vector3 edited_rot = e["rotation_deg"];
        if (!edited_pos.is_finite() || !edited_rot.is_finite()) return false;
        Dictionary rec;
        rec["index"] = index;
        rec["asset_name"] = p["asset_name"];
        rec["original_position"] = _native_vec3_array(original_pos);
        rec["original_rotation_deg"] = _native_vec3_array(original_rot);
        rec["position"] = _native_vec3_array(edited_pos);
        rec["rotation_deg"] = _native_vec3_array(edited_rot);
        edits.push_back(rec);
    }
    doc["edits"] = edits;
    Ref<FileAccess> f = FileAccess::open(p_output_json, FileAccess::WRITE);
    if (f.is_null()) return false;
    // The Python MAC patcher compares original float32 transforms exactly.
    // Default JSON serialization rounds some float32 values (e.g.
    // 1.2345678806304932 -> 1.23456788063049), making a valid Godot sidecar
    // fail the source-transform identity check. Preserve round-trip precision.
    f->store_string(JSON::stringify(doc, "  ", true, true));
    f->store_string("\n");
    f->close();
    return true;
}

Dictionary EDF6NativeMapContext3D::get_summary() const {
    Dictionary d;
    d["mac_path"] = mac_path;
    d["mac_sha256"] = mac_sha256;
    d["rab_path"] = rab_path;
    d["rab_sha256"] = rab_sha256;
    d["map_family"] = map_family;
    d["fmb_paths"] = fmb_paths;
    d["load_status"] = load_status;
    d["is_complete"] = is_complete();
    d["placement_count"] = placement_count;
    d["geometry_resolved"] = geometry_resolved;
    d["field_resolved"] = field_resolved;
    d["field_missing"] = field_missing;
    d["material_fallback"] = material_fallback;
    d["limited_preview"] = limited_preview;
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
    d["appearance_notice"] = appearance_notice;
    d["placement_edit_count"] = placement_edits.size();
    d["placement_edits_stale"] = !placement_edits.is_empty() && placement_edits_source_sha256 != mac_sha256;
    return d;
}

String EDF6NativeMapContext3D::get_summary_text() const {
    String txt;
    txt += vformat("Native Map: %s (Family: %s)\n", mac_path.get_file(), map_family);
    txt += vformat("Status: %s (Complete: %s)\n", load_status, is_complete() ? "YES" : "NO (Incomplete)");
    if (!transient_preview_built && geometry_resolved > 0) {
        txt += "WARNING: previous preview geometry retained for inspection only; current source is not qualified.\n";
    }
    txt += vformat("Placements: %d total; Geometry resolved: %d; Field resolved: %d\n", placement_count, geometry_resolved, field_resolved);
    txt += vformat("Field missing: %d; Unresolved static: %d\n", field_missing, unresolved_count);
    txt += vformat("MOSB: %d complete, %d partial, %d unresolved\n", mosb_complete_count, mosb_partial_count, mosb_unresolved_count);
    txt += vformat("TRB: %d trunk meshes, %d limited visual previews, %d unresolved\n", tree_trunk_count, tree_limited_count, tree_unresolved_count);
    txt += vformat("Surfaces: %d limited preview shaders; %d fallback materials (%d verts, %d indices)\n", limited_preview, material_fallback, total_vertices, total_indices);
    txt += "Notice: " + appearance_notice;
    return txt;
}

void EDF6NativeMapContext3D::_bind_methods() {
    ClassDB::bind_method(D_METHOD("set_mac_path", "path"), &EDF6NativeMapContext3D::set_mac_path);
    ClassDB::bind_method(D_METHOD("get_mac_path"), &EDF6NativeMapContext3D::get_mac_path);
    ClassDB::bind_method(D_METHOD("set_mac_sha256", "sha"), &EDF6NativeMapContext3D::set_mac_sha256);
    ClassDB::bind_method(D_METHOD("get_mac_sha256"), &EDF6NativeMapContext3D::get_mac_sha256);
    ClassDB::bind_method(D_METHOD("set_rab_path", "path"), &EDF6NativeMapContext3D::set_rab_path);
    ClassDB::bind_method(D_METHOD("get_rab_path"), &EDF6NativeMapContext3D::get_rab_path);
    ClassDB::bind_method(D_METHOD("set_rab_sha256", "sha"), &EDF6NativeMapContext3D::set_rab_sha256);
    ClassDB::bind_method(D_METHOD("get_rab_sha256"), &EDF6NativeMapContext3D::get_rab_sha256);
    ClassDB::bind_method(D_METHOD("set_map_family", "family"), &EDF6NativeMapContext3D::set_map_family);
    ClassDB::bind_method(D_METHOD("get_map_family"), &EDF6NativeMapContext3D::get_map_family);
    ClassDB::bind_method(D_METHOD("set_fmb_paths", "paths"), &EDF6NativeMapContext3D::set_fmb_paths);
    ClassDB::bind_method(D_METHOD("get_fmb_paths"), &EDF6NativeMapContext3D::get_fmb_paths);
    ClassDB::bind_method(D_METHOD("set_preview_fog_enabled", "enabled"), &EDF6NativeMapContext3D::set_preview_fog_enabled);
    ClassDB::bind_method(D_METHOD("is_preview_fog_enabled"), &EDF6NativeMapContext3D::is_preview_fog_enabled);
    ClassDB::bind_method(D_METHOD("set_preview_shadow_enabled", "enabled"), &EDF6NativeMapContext3D::set_preview_shadow_enabled);
    ClassDB::bind_method(D_METHOD("is_preview_shadow_enabled"), &EDF6NativeMapContext3D::is_preview_shadow_enabled);
    ClassDB::bind_method(D_METHOD("set_preview_sun_energy_scale", "scale"), &EDF6NativeMapContext3D::set_preview_sun_energy_scale);
    ClassDB::bind_method(D_METHOD("get_preview_sun_energy_scale"), &EDF6NativeMapContext3D::get_preview_sun_energy_scale);
    ClassDB::bind_method(D_METHOD("set_preview_exposure", "exposure"), &EDF6NativeMapContext3D::set_preview_exposure);
    ClassDB::bind_method(D_METHOD("set_preview_weather_source_dir", "dir"), &EDF6NativeMapContext3D::set_preview_weather_source_dir);
    ClassDB::bind_method(D_METHOD("get_preview_weather_source_dir"), &EDF6NativeMapContext3D::get_preview_weather_source_dir);
    ClassDB::bind_method(D_METHOD("set_preview_tone_chain", "mode"), &EDF6NativeMapContext3D::set_preview_tone_chain);
    ClassDB::bind_method(D_METHOD("get_preview_tone_chain"), &EDF6NativeMapContext3D::get_preview_tone_chain);
    ClassDB::bind_method(D_METHOD("get_preview_environment_status"), &EDF6NativeMapContext3D::get_preview_environment_status);
    ClassDB::bind_static_method("EDF6NativeMapContext3D", D_METHOD("verify_map_workspace", "manifest_or_dir"), &EDF6NativeMapContext3D::verify_map_workspace);
    ClassDB::bind_method(D_METHOD("get_preview_exposure"), &EDF6NativeMapContext3D::get_preview_exposure);
    ClassDB::bind_method(D_METHOD("set_preview_weather_json_path", "path"), &EDF6NativeMapContext3D::set_preview_weather_json_path);
    ClassDB::bind_method(D_METHOD("get_preview_weather_json_path"), &EDF6NativeMapContext3D::get_preview_weather_json_path);
    ClassDB::bind_method(D_METHOD("set_preview_weather_variant", "variant"), &EDF6NativeMapContext3D::set_preview_weather_variant);
    ClassDB::bind_method(D_METHOD("get_preview_weather_variant"), &EDF6NativeMapContext3D::get_preview_weather_variant);
    ClassDB::bind_method(D_METHOD("apply_preview_weather"), &EDF6NativeMapContext3D::apply_preview_weather);

    ClassDB::bind_method(D_METHOD("set_load_status", "status"), &EDF6NativeMapContext3D::set_load_status);
    ClassDB::bind_method(D_METHOD("get_load_status"), &EDF6NativeMapContext3D::get_load_status);

    ClassDB::bind_method(D_METHOD("set_placement_count", "val"), &EDF6NativeMapContext3D::set_placement_count);
    ClassDB::bind_method(D_METHOD("get_placement_count"), &EDF6NativeMapContext3D::get_placement_count);
    ClassDB::bind_method(D_METHOD("set_geometry_resolved", "val"), &EDF6NativeMapContext3D::set_geometry_resolved);
    ClassDB::bind_method(D_METHOD("get_geometry_resolved"), &EDF6NativeMapContext3D::get_geometry_resolved);
    ClassDB::bind_method(D_METHOD("set_field_resolved", "val"), &EDF6NativeMapContext3D::set_field_resolved);
    ClassDB::bind_method(D_METHOD("get_field_resolved"), &EDF6NativeMapContext3D::get_field_resolved);
    ClassDB::bind_method(D_METHOD("set_field_missing", "val"), &EDF6NativeMapContext3D::set_field_missing);
    ClassDB::bind_method(D_METHOD("get_field_missing"), &EDF6NativeMapContext3D::get_field_missing);
    ClassDB::bind_method(D_METHOD("set_material_fallback", "val"), &EDF6NativeMapContext3D::set_material_fallback);
    ClassDB::bind_method(D_METHOD("get_material_fallback"), &EDF6NativeMapContext3D::get_material_fallback);
    ClassDB::bind_method(D_METHOD("set_limited_preview", "val"), &EDF6NativeMapContext3D::set_limited_preview);
    ClassDB::bind_method(D_METHOD("get_limited_preview"), &EDF6NativeMapContext3D::get_limited_preview);
    ClassDB::bind_method(D_METHOD("set_unresolved_count", "val"), &EDF6NativeMapContext3D::set_unresolved_count);
    ClassDB::bind_method(D_METHOD("get_unresolved_count"), &EDF6NativeMapContext3D::get_unresolved_count);
    ClassDB::bind_method(D_METHOD("set_mosb_complete_count", "val"), &EDF6NativeMapContext3D::set_mosb_complete_count);
    ClassDB::bind_method(D_METHOD("get_mosb_complete_count"), &EDF6NativeMapContext3D::get_mosb_complete_count);
    ClassDB::bind_method(D_METHOD("set_mosb_partial_count", "val"), &EDF6NativeMapContext3D::set_mosb_partial_count);
    ClassDB::bind_method(D_METHOD("get_mosb_partial_count"), &EDF6NativeMapContext3D::get_mosb_partial_count);
    ClassDB::bind_method(D_METHOD("set_mosb_unresolved_count", "val"), &EDF6NativeMapContext3D::set_mosb_unresolved_count);
    ClassDB::bind_method(D_METHOD("get_mosb_unresolved_count"), &EDF6NativeMapContext3D::get_mosb_unresolved_count);
    ClassDB::bind_method(D_METHOD("set_tree_trunk_count", "val"), &EDF6NativeMapContext3D::set_tree_trunk_count);
    ClassDB::bind_method(D_METHOD("get_tree_trunk_count"), &EDF6NativeMapContext3D::get_tree_trunk_count);
    ClassDB::bind_method(D_METHOD("set_tree_limited_count", "val"), &EDF6NativeMapContext3D::set_tree_limited_count);
    ClassDB::bind_method(D_METHOD("get_tree_limited_count"), &EDF6NativeMapContext3D::get_tree_limited_count);
    ClassDB::bind_method(D_METHOD("set_tree_unresolved_count", "val"), &EDF6NativeMapContext3D::set_tree_unresolved_count);
    ClassDB::bind_method(D_METHOD("get_tree_unresolved_count"), &EDF6NativeMapContext3D::get_tree_unresolved_count);
    ClassDB::bind_method(D_METHOD("set_total_surfaces", "val"), &EDF6NativeMapContext3D::set_total_surfaces);
    ClassDB::bind_method(D_METHOD("get_total_surfaces"), &EDF6NativeMapContext3D::get_total_surfaces);
    ClassDB::bind_method(D_METHOD("set_total_vertices", "val"), &EDF6NativeMapContext3D::set_total_vertices);
    ClassDB::bind_method(D_METHOD("get_total_vertices"), &EDF6NativeMapContext3D::get_total_vertices);
    ClassDB::bind_method(D_METHOD("set_total_indices", "val"), &EDF6NativeMapContext3D::set_total_indices);
    ClassDB::bind_method(D_METHOD("get_total_indices"), &EDF6NativeMapContext3D::get_total_indices);
    ClassDB::bind_method(D_METHOD("set_appearance_notice", "val"), &EDF6NativeMapContext3D::set_appearance_notice);
    ClassDB::bind_method(D_METHOD("get_appearance_notice"), &EDF6NativeMapContext3D::get_appearance_notice);

    ClassDB::bind_method(D_METHOD("set_placement_edits_source_sha256", "sha"), &EDF6NativeMapContext3D::set_placement_edits_source_sha256);
    ClassDB::bind_method(D_METHOD("get_placement_edits_source_sha256"), &EDF6NativeMapContext3D::get_placement_edits_source_sha256);
    ClassDB::bind_method(D_METHOD("set_placement_edits", "edits"), &EDF6NativeMapContext3D::set_placement_edits);
    ClassDB::bind_method(D_METHOD("get_placement_edits"), &EDF6NativeMapContext3D::get_placement_edits);
    ClassDB::bind_method(D_METHOD("get_source_placement", "index"), &EDF6NativeMapContext3D::get_source_placement);
    ClassDB::bind_method(D_METHOD("get_preview_proxy_for_placement", "index"), &EDF6NativeMapContext3D::get_preview_proxy_for_placement);
    ClassDB::bind_method(D_METHOD("get_placement_index_for_preview_node", "node"), &EDF6NativeMapContext3D::get_placement_index_for_preview_node);
    ClassDB::bind_method(D_METHOD("pick_preview_placement_ray", "world_origin", "world_direction", "max_distance"), &EDF6NativeMapContext3D::pick_preview_placement_ray);
    ClassDB::bind_method(D_METHOD("set_placement_edit", "index", "position", "rotation_deg"), &EDF6NativeMapContext3D::set_placement_edit);
    ClassDB::bind_method(D_METHOD("remove_placement_edit", "index"), &EDF6NativeMapContext3D::remove_placement_edit);
    ClassDB::bind_method(D_METHOD("export_placement_patch", "output_json"), &EDF6NativeMapContext3D::export_placement_patch);
    ClassDB::bind_method(D_METHOD("is_complete"), &EDF6NativeMapContext3D::is_complete);
    ClassDB::bind_method(D_METHOD("is_transient_preview_built"), &EDF6NativeMapContext3D::is_transient_preview_built);
    ClassDB::bind_method(D_METHOD("rebuild_transient_preview"), &EDF6NativeMapContext3D::rebuild_transient_preview);
    ClassDB::bind_method(D_METHOD("clear_transient_preview"), &EDF6NativeMapContext3D::clear_transient_preview);
    ClassDB::bind_method(D_METHOD("get_summary"), &EDF6NativeMapContext3D::get_summary);
    ClassDB::bind_method(D_METHOD("get_summary_text"), &EDF6NativeMapContext3D::get_summary_text);

    // Transient editor-only selection intent. Never persisted in the native
    // context or used as an implicit placement edit.
    ADD_SIGNAL(MethodInfo("preview_placement_picked",
            PropertyInfo(Variant::OBJECT, "context"),
            PropertyInfo(Variant::INT, "index")));

    ADD_PROPERTY(PropertyInfo(Variant::STRING, "placement_edits_source_sha256", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_STORAGE), "set_placement_edits_source_sha256", "get_placement_edits_source_sha256");
    ADD_PROPERTY(PropertyInfo(Variant::ARRAY, "placement_edits", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_STORAGE), "set_placement_edits", "get_placement_edits");
    ADD_GROUP("Preview", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "preview_weather_variant"), "set_preview_weather_variant", "get_preview_weather_variant");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "preview_tone_chain", PROPERTY_HINT_ENUM, "MAE (linear + auto exposure + bloom),Legacy ACES preview"), "set_preview_tone_chain", "get_preview_tone_chain");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "preview_fog_enabled"), "set_preview_fog_enabled", "is_preview_fog_enabled");
    ADD_PROPERTY(PropertyInfo(Variant::BOOL, "preview_shadow_enabled"), "set_preview_shadow_enabled", "is_preview_shadow_enabled");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "preview_exposure", PROPERTY_HINT_RANGE, "0.1,4,0.01"), "set_preview_exposure", "get_preview_exposure");
    ADD_PROPERTY(PropertyInfo(Variant::FLOAT, "preview_sun_energy_scale", PROPERTY_HINT_RANGE, "0.25,8,0.05"), "set_preview_sun_energy_scale", "get_preview_sun_energy_scale");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "preview_environment_status", PROPERTY_HINT_MULTILINE_TEXT, "", PROPERTY_USAGE_EDITOR | PROPERTY_USAGE_READ_ONLY), "", "get_preview_environment_status");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "appearance_notice"), "set_appearance_notice", "get_appearance_notice");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "preview_weather_source_dir", PROPERTY_HINT_GLOBAL_DIR), "set_preview_weather_source_dir", "get_preview_weather_source_dir");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "preview_weather_json_path"), "set_preview_weather_json_path", "get_preview_weather_json_path");
    ADD_GROUP("Source (read-only)", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "map_family", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_map_family", "get_map_family");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "mac_path", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_mac_path", "get_mac_path");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "rab_path", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_rab_path", "get_rab_path");
    ADD_PROPERTY(PropertyInfo(Variant::PACKED_STRING_ARRAY, "fmb_paths", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_fmb_paths", "get_fmb_paths");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "mac_sha256", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_mac_sha256", "get_mac_sha256");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "rab_sha256", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_rab_sha256", "get_rab_sha256");
    ADD_GROUP("Load report (read-only)", "");
    ADD_PROPERTY(PropertyInfo(Variant::STRING, "load_status", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_load_status", "get_load_status");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "placement_count", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_placement_count", "get_placement_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "geometry_resolved", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_geometry_resolved", "get_geometry_resolved");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "field_resolved", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_field_resolved", "get_field_resolved");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "field_missing", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_field_missing", "get_field_missing");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "material_fallback", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_material_fallback", "get_material_fallback");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "limited_preview", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_limited_preview", "get_limited_preview");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "unresolved_count", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_unresolved_count", "get_unresolved_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "mosb_complete_count", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_mosb_complete_count", "get_mosb_complete_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "mosb_partial_count", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_mosb_partial_count", "get_mosb_partial_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "mosb_unresolved_count", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_mosb_unresolved_count", "get_mosb_unresolved_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "tree_trunk_count", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_tree_trunk_count", "get_tree_trunk_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "tree_limited_count", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_tree_limited_count", "get_tree_limited_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "tree_unresolved_count", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_tree_unresolved_count", "get_tree_unresolved_count");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "total_surfaces", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_total_surfaces", "get_total_surfaces");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "total_vertices", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_total_vertices", "get_total_vertices");
    ADD_PROPERTY(PropertyInfo(Variant::INT, "total_indices", PROPERTY_HINT_NONE, "", PROPERTY_USAGE_DEFAULT | PROPERTY_USAGE_READ_ONLY), "set_total_indices", "get_total_indices");
    ADD_GROUP("", "");
}


