#include "edf6_packaged_shaders.h"

#include "core/io/file_access.h"
#include "core/templates/hash_map.h"

namespace EDF6PackagedShaders {

static const char *SHADER_COMMON = R"SHADER_CODE(shader_type spatial;
// EDF6 COMMON editable Godot preview. R18 ABI research + 2026-11-13 pipeline guide.
// Not native byte/pixel parity: Godot's lighting/compositor is used in this authoring tier.
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;

uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_color_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_emission_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color0 = vec4(1.0);
uniform vec4 u_change_color1 = vec4(1.0);
uniform bool u_use_color_mask = false;
uniform bool u_use_normal = true;
uniform bool u_use_packed = true;
uniform bool u_high_roughness = false;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.1;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.7;
uniform float u_specular : hint_range(0.0, 1.0) = 0.5;
uniform float u_occlusion : hint_range(0.0, 1.0) = 1.0;
uniform float u_alpha_clip : hint_range(0.0, 1.0) = 0.5;
uniform vec4 u_light_color = vec4(1.0);
uniform float u_emission_power : hint_range(0.0, 16.0) = 2.0;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    
    vec3 tint = u_diffuse.rgb;
    if (u_use_color_mask) {
        vec2 mask_rg = texture(u_color_mask_tex, UV).rg;
        tint = mix(tint, u_change_color0.rgb, mask_rg.r);
        tint = mix(tint, u_change_color1.rgb, mask_rg.g);
    }
    vec3 base_color = albedo_sample.rgb * tint;
    ALBEDO = base_color;
    float metal = clamp(u_metallic, 0.0, 1.0);
    float rough = clamp(u_roughness, 0.0, 1.0);
    if (u_use_packed) {
        vec4 packed_sample = texture(u_packed_tex, UV);
        // EDF6 param_r_m_*: metallic=G*scalar, roughness=R*scalar.
        metal = clamp(packed_sample.g * u_metallic, 0.0, 1.0);
        rough = clamp(packed_sample.r * (u_high_roughness ? packed_sample.a : 1.0) * u_roughness, 0.0, 1.0);
    }
    METALLIC = metal;
    ROUGHNESS = max(0.04, rough);
    SPECULAR = u_specular;
    AO = u_occlusion;
    if (u_use_normal) {
        vec4 nm = texture(u_normal_tex, UV);
        // EDF6 Common/Water packed normal: X=2*R*A-1, Y=2*G-1.
        float raw_nx = nm.r * nm.a * 2.0 - 1.0;
        float raw_ny = nm.g * 2.0 - 1.0;
        float nz = sqrt(max(0.00001, 1.0 - raw_nx * raw_nx - raw_ny * raw_ny));
        NORMAL_MAP = normalize(vec3(raw_nx * u_normal_amount, raw_ny * u_normal_amount, nz)) * 0.5 + 0.5;
        NORMAL_MAP_DEPTH = 1.0;
    }
    EMISSION = vec3(0.0);
}
)SHADER_CODE";

static const char *SHADER_COMMON_CLIP = R"SHADER_CODE(shader_type spatial;
// EDF6 CLIP editable Godot preview. R18 ABI research + 2026-11-13 pipeline guide.
// Not native byte/pixel parity: Godot's lighting/compositor is used in this authoring tier.
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;

uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_color_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_emission_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color0 = vec4(1.0);
uniform vec4 u_change_color1 = vec4(1.0);
uniform bool u_use_color_mask = false;
uniform bool u_use_normal = true;
uniform bool u_use_packed = true;
uniform bool u_high_roughness = false;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.1;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.7;
uniform float u_specular : hint_range(0.0, 1.0) = 0.5;
uniform float u_occlusion : hint_range(0.0, 1.0) = 1.0;
uniform float u_alpha_clip : hint_range(0.0, 1.0) = 0.5;
uniform vec4 u_light_color = vec4(1.0);
uniform float u_emission_power : hint_range(0.0, 16.0) = 2.0;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    if (albedo_sample.a < u_alpha_clip) { discard; }
    vec3 tint = u_diffuse.rgb;
    if (u_use_color_mask) {
        vec2 mask_rg = texture(u_color_mask_tex, UV).rg;
        tint = mix(tint, u_change_color0.rgb, mask_rg.r);
        tint = mix(tint, u_change_color1.rgb, mask_rg.g);
    }
    vec3 base_color = albedo_sample.rgb * tint;
    ALBEDO = base_color;
    float metal = clamp(u_metallic, 0.0, 1.0);
    float rough = clamp(u_roughness, 0.0, 1.0);
    if (u_use_packed) {
        vec4 packed_sample = texture(u_packed_tex, UV);
        // EDF6 param_r_m_*: metallic=G*scalar, roughness=R*scalar.
        metal = clamp(packed_sample.g * u_metallic, 0.0, 1.0);
        rough = clamp(packed_sample.r * (u_high_roughness ? packed_sample.a : 1.0) * u_roughness, 0.0, 1.0);
    }
    METALLIC = metal;
    ROUGHNESS = max(0.04, rough);
    SPECULAR = u_specular;
    AO = u_occlusion;
    if (u_use_normal) {
        vec4 nm = texture(u_normal_tex, UV);
        // EDF6 Common/Water packed normal: X=2*R*A-1, Y=2*G-1.
        float raw_nx = nm.r * nm.a * 2.0 - 1.0;
        float raw_ny = nm.g * 2.0 - 1.0;
        float nz = sqrt(max(0.00001, 1.0 - raw_nx * raw_nx - raw_ny * raw_ny));
        NORMAL_MAP = normalize(vec3(raw_nx * u_normal_amount, raw_ny * u_normal_amount, nz)) * 0.5 + 0.5;
        NORMAL_MAP_DEPTH = 1.0;
    }
    EMISSION = vec3(0.0);
}
)SHADER_CODE";

static const char *SHADER_COMMON_LIGHT = R"SHADER_CODE(shader_type spatial;
// EDF6 LIGHT editable Godot preview. R18 ABI research + 2026-11-13 pipeline guide.
// Not native byte/pixel parity: Godot's lighting/compositor is used in this authoring tier.
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;

uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_color_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_emission_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color0 = vec4(1.0);
uniform vec4 u_change_color1 = vec4(1.0);
uniform bool u_use_color_mask = false;
uniform bool u_use_normal = true;
uniform bool u_use_packed = true;
uniform bool u_high_roughness = false;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.1;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.7;
uniform float u_specular : hint_range(0.0, 1.0) = 0.5;
uniform float u_occlusion : hint_range(0.0, 1.0) = 1.0;
uniform float u_alpha_clip : hint_range(0.0, 1.0) = 0.5;
uniform vec4 u_light_color = vec4(1.0);
uniform float u_emission_power : hint_range(0.0, 16.0) = 2.0;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    
    vec3 tint = u_diffuse.rgb;
    if (u_use_color_mask) {
        vec2 mask_rg = texture(u_color_mask_tex, UV).rg;
        tint = mix(tint, u_change_color0.rgb, mask_rg.r);
        tint = mix(tint, u_change_color1.rgb, mask_rg.g);
    }
    vec3 base_color = albedo_sample.rgb * tint;
    ALBEDO = base_color;
    float metal = clamp(u_metallic, 0.0, 1.0);
    float rough = clamp(u_roughness, 0.0, 1.0);
    if (u_use_packed) {
        vec4 packed_sample = texture(u_packed_tex, UV);
        // EDF6 param_r_m_*: metallic=G*scalar, roughness=R*scalar.
        metal = clamp(packed_sample.g * u_metallic, 0.0, 1.0);
        rough = clamp(packed_sample.r * (u_high_roughness ? packed_sample.a : 1.0) * u_roughness, 0.0, 1.0);
    }
    METALLIC = metal;
    ROUGHNESS = max(0.04, rough);
    SPECULAR = u_specular;
    AO = u_occlusion;
    if (u_use_normal) {
        vec4 nm = texture(u_normal_tex, UV);
        // EDF6 Common/Water packed normal: X=2*R*A-1, Y=2*G-1.
        float raw_nx = nm.r * nm.a * 2.0 - 1.0;
        float raw_ny = nm.g * 2.0 - 1.0;
        float nz = sqrt(max(0.00001, 1.0 - raw_nx * raw_nx - raw_ny * raw_ny));
        NORMAL_MAP = normalize(vec3(raw_nx * u_normal_amount, raw_ny * u_normal_amount, nz)) * 0.5 + 0.5;
        NORMAL_MAP_DEPTH = 1.0;
    }
    // R18 exact Common_Light target6 is mask.B * light_color; no forced albedo factor.
    float emission_mask = clamp(texture(u_emission_mask_tex, UV).b, 0.0, 1.0);
    EMISSION = u_light_color.rgb * emission_mask * u_emission_power;
}
)SHADER_CODE";

static const char *SHADER_WATER = R"SHADER_CODE(shader_type spatial;
// EDF6 Water authoring preview for the bounded snd_BRDF_Map_Water family.
// Animated multi-normal, fresnel, refraction are previews; R18 native capture parity pending.
render_mode blend_mix, depth_draw_always, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_water_normal2_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_water_normal3_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_screen_tex : hint_screen_texture, filter_linear_mipmap_anisotropic;
uniform vec4 u_shallow_color : source_color = vec4(0.04, 0.24, 0.34, 1.0);
uniform vec4 u_deep_color : source_color = vec4(0.01, 0.08, 0.18, 1.0);
uniform vec2 u_speed1 = vec2(0.012, 0.02);
uniform vec2 u_speed2 = vec2(-0.01, 0.017);
uniform vec2 u_speed3 = vec2(0.02, -0.011);
uniform float u_wave_scale : hint_range(0.01, 20.0) = 2.0;
uniform float u_wave_height : hint_range(0.0, 1.0) = 0.07;
uniform float u_opacity : hint_range(0.0, 1.0) = 0.72;
uniform float u_normal_amount : hint_range(0.0, 3.0) = 0.8;
uniform float u_refract_strength : hint_range(0.0, 0.10) = 0.018;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.11;
uniform float u_specular : hint_range(0.0, 1.0) = 0.85;

vec3 decode_ra_g(vec4 v) {
    float x = 2.0 * v.r * v.a - 1.0;
    float y = 2.0 * v.g - 1.0;
    return normalize(vec3(x, y, sqrt(max(0.00001, 1.0 - x*x - y*y))));
}
void vertex() {
    VERTEX.y += u_wave_height * sin(VERTEX.x * 0.26 + TIME * 1.2) * cos(VERTEX.z * 0.23 + TIME * 1.0);
}
void fragment() {
    vec2 p = UV * u_wave_scale;
    vec3 n1 = decode_ra_g(texture(u_normal_tex, p + TIME * u_speed1));
    vec3 n2 = decode_ra_g(texture(u_water_normal2_tex, p * 1.7 + TIME * u_speed2));
    vec3 n3 = decode_ra_g(texture(u_water_normal3_tex, p * 0.6 + TIME * u_speed3));
    vec3 n = normalize(vec3((n1.xy + n2.xy * 0.65 + n3.xy * 0.4) * u_normal_amount, max(0.2, n1.z+n2.z+n3.z)));
    NORMAL_MAP = n * 0.5 + 0.5;
    NORMAL_MAP_DEPTH = 1.0;
    float ripple = clamp(0.5 + n1.x * 0.45 + n2.y * 0.25, 0.0, 1.0);
    vec3 albedo_tint = texture(u_albedo_tex, p * 0.12 + TIME * u_speed1).rgb;
    vec3 refracted = texture(u_screen_tex, clamp(SCREEN_UV + n.xy * u_refract_strength, vec2(0.001), vec2(0.999))).rgb;
    vec3 water = mix(u_deep_color.rgb, u_shallow_color.rgb, ripple);
    // Refraction is an optical preview, not reconstructed EDF6 screen-space compositing.
    ALBEDO = mix(water, refracted, 0.18) * mix(vec3(1.0), albedo_tint, 0.25);
    METALLIC = u_metallic;
    ROUGHNESS = max(0.04, u_roughness);
    SPECULAR = u_specular;
    ALPHA = u_opacity;
}
)SHADER_CODE";

static const char *SHADER_NATIVE_CUTOUT_LIMITED = R"SHADER_CODE(shader_type spatial;
// Limited preview for exact native families snd_Map_Object_NoAO_Clip and
// snd_Map_Simple_Clip. Alpha uses the sampled albedo alpha and typed alpha_clip;
// diffuse.a is deliberately ignored. Other native effects are omitted.
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_alpha_clip : hint_range(0.0, 1.0) = 0.5;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    ALPHA = albedo_sample.a;
    ALPHA_SCISSOR_THRESHOLD = clamp(u_alpha_clip, 0.0, 1.0);
}
)SHADER_CODE";

static const char *SHADER_ACTUAL_BUILDING_LIMITED = R"SHADER_CODE(shader_type spatial;
// Preview-only shared body for exact native families snd_Map_Build_NoOcc,
// snd_Map_Build_Basic_NC, and snd_Map_Build_Basic. Legacy Blinn-Phong families:
// the MDB roughness is only a floor. Native deferred graph (as for snd_Map_LOD_CC):
// mask = param_reflect_*_spec_hspec (R reflect, B spec, A hspec), specular strength
// spec*hspec, roughness = max(param, clamp((1 - spec*hspec*specular_pow/150)^(3 + 2*reflect), 0.1, 1)).
// Without a mask the surface is matte (spec 0), never a 0.04 mirror.
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform bool u_use_mask = false;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.8;
uniform float u_specular_pow : hint_range(0.0, 256.0) = 0.0;

void fragment() {
    ALBEDO = texture(u_albedo_tex, UV).rgb * u_diffuse.rgb;
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    vec4 m = u_use_mask ? texture(u_mask_tex, UV) : vec4(0.0);
    float spec = clamp(m.b * m.a, 0.0, 1.0);
    float gloss = pow(max(1.0 - spec * u_specular_pow * 0.006667, 0.0), 3.0 + 2.0 * clamp(m.r, 0.0, 1.0));
    ROUGHNESS = max(clamp(gloss, 0.1, 1.0), clamp(u_roughness, 0.0, 1.0));
    SPECULAR = 0.5 * spec;
}
)SHADER_CODE";

static const char *SHADER_BUILD_BASIC_NC = R"SHADER_CODE(shader_type spatial;
// Sampled native BRDF Build_Basic / Build_Basic_NC: 5 samplers;
// UV0 albedo/normal/RMO, UV1(Godot UV2) occlusion, UV2(Godot CUSTOM0.xy) dirt.
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_occlusion_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_dirt_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color = vec4(1.0);
uniform bool u_use_change_color = false;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.85;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.25;
uniform bool u_high_roughness = true;
uniform bool u_use_custom0_uv3 = false;
uniform float u_dirt_scale : hint_range(0.01, 10.0) = 0.33;
uniform float u_dirt_strength : hint_range(0.0, 1.0) = 0.35;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = true;
uniform bool u_use_packed = true;
varying vec3 v_world_position;
varying vec2 v_dirt_uv;
void vertex() {
    v_world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
    v_dirt_uv = u_use_custom0_uv3 ? CUSTOM0.xy : (v_world_position.xz * u_dirt_scale);
}
void fragment() {
    vec4 alb = texture(u_albedo_tex, UV);
    vec4 rm = u_use_packed ? texture(u_packed_tex, UV) : vec4(1.0, 0.0, 0.0, 1.0);
    vec3 tint = u_diffuse.rgb;
    if (u_use_change_color) {
        tint = mix(tint, u_change_color.rgb, clamp(rm.b, 0.0, 1.0));
    }
    vec3 base = alb.rgb * tint;
    vec4 occ = texture(u_occlusion_tex, UV2);
    vec4 dirt = texture(u_dirt_tex, v_dirt_uv);
    ALBEDO = mix(base, base * dirt.rgb, clamp(dirt.a * u_dirt_strength, 0.0, 1.0));
    AO = occ.r;
    float metallic = clamp(u_metallic, 0.0, 1.0);
    float roughness = clamp(u_roughness, 0.0, 1.0);
    if (u_use_packed) {
        metallic = clamp(rm.g * u_metallic, 0.0, 1.0);
        roughness = clamp(rm.r * (u_high_roughness ? rm.a : 1.0) * u_roughness, 0.0, 1.0);
    }
    METALLIC = metallic;
    ROUGHNESS = max(0.04, roughness);
    if (u_use_normal) {
        vec4 nm = texture(u_normal_tex, UV);
        float raw_nx = nm.r * nm.a * 2.0 - 1.0;
        float raw_ny = nm.g * 2.0 - 1.0;
        float nz = sqrt(max(0.00001, 1.0 - raw_nx * raw_nx - raw_ny * raw_ny));
        NORMAL_MAP = normalize(vec3(raw_nx * u_normal_amount, raw_ny * u_normal_amount, nz)) * 0.5 + 0.5;
    }
}
)SHADER_CODE";

static const char *SHADER_LOD_CC = R"SHADER_CODE(shader_type spatial;
// Preview of legacy snd_Map_LOD_CC (distant enkei buildings). Follows the native
// deferred graph: albedo * mix(diffuse, change_color, mask.g) with mask =
// param_reflect_cm0_spec_hspec (R reflect, G cm0, B spec, A hspec), specular
// strength spec*hspec, and roughness = max(param roughness,
// clamp((1 - spec*hspec*specular_pow/150)^(3 + 2*reflect), 0.1, 1)).
// The native reflect lift of the G-buffer albedo is omitted (no metal/mirror).
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform bool u_use_mask = false;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color = vec4(1.0);
uniform float u_specular_pow : hint_range(0.0, 256.0) = 100.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.0;
uniform float u_alpha_clip : hint_range(0.0, 1.0) = 0.0;
void fragment() {
    vec4 tex = texture(u_albedo_tex, UV);
    if (tex.a < u_alpha_clip) { discard; }
    vec4 m = u_use_mask ? texture(u_mask_tex, UV) : vec4(0.0);
    vec3 tint = mix(u_diffuse.rgb, u_change_color.rgb, clamp(m.g, 0.0, 1.0));
    ALBEDO = tex.rgb * tint;
    float spec = clamp(m.b * m.a, 0.0, 1.0);
    float gloss = pow(max(1.0 - spec * u_specular_pow * 0.006667, 0.0), 3.0 + 2.0 * clamp(m.r, 0.0, 1.0));
    ROUGHNESS = max(clamp(gloss, 0.1, 1.0), clamp(u_roughness, 0.0, 1.0));
    METALLIC = 0.0;
    SPECULAR = 0.5 * spec;
}
)SHADER_CODE";

static const char *SHADER_FARMAP = R"SHADER_CODE(shader_type spatial;
// FarMap Simple preview, independent from near-model shader. No universal LOD swap.
render_mode blend_mix, depth_draw_opaque, cull_back, unshaded;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_fog_color : source_color = vec4(0.42,0.52,0.62,1.0);
uniform float u_fog_near : hint_range(0.0, 10000.0) = 150.0;
uniform float u_fog_far : hint_range(0.0, 20000.0) = 1600.0;
varying vec3 v_world_position;
void vertex() { v_world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz; }
void fragment() {
    float d = distance(v_world_position,CAMERA_POSITION_WORLD);
    float fog = clamp((d-u_fog_near)/max(1.0,u_fog_far-u_fog_near),0.0,1.0);
    ALBEDO = mix(texture(u_albedo_tex,UV).rgb*u_diffuse.rgb,u_fog_color.rgb,fog*u_fog_color.a);
}
)SHADER_CODE";

static const char *SHADER_PARALLAX = R"SHADER_CODE(shader_type spatial;
// Bounded view-dependent UV displacement preview only; native Para_NC exact offsets unknown.
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_height_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform float u_height_scale : hint_range(0.0, 0.15) = 0.035;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.8;
void fragment() {
    vec3 view_dir = normalize(VIEW);
    float h = texture(u_height_tex, UV).r - 0.5;
    vec2 offset = -view_dir.xy / max(0.2, abs(view_dir.z)) * h * u_height_scale;
    vec2 uv = UV + offset;
    ALBEDO = texture(u_albedo_tex, uv).rgb;
    vec3 normal_sample = texture(u_normal_tex, uv).xyz;
    NORMAL_MAP = normal_sample;
    ROUGHNESS = u_roughness;
}
)SHADER_CODE";

static const char *SHADER_DIRT_SCROLL = R"SHADER_CODE(shader_type spatial;
// Explicit approximation for DirtScroll family; no modification to MDB serializer.
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_dirt_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec2 u_scroll = vec2(0.03, -0.02);
uniform float u_dirt_strength : hint_range(0.0, 1.0) = 0.55;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.85;
void fragment() {
    vec3 base = texture(u_albedo_tex, UV).rgb * u_diffuse.rgb;
    vec4 dirt = texture(u_dirt_tex, UV + TIME * u_scroll);
    ALBEDO = mix(base, base * dirt.rgb, clamp(dirt.a * u_dirt_strength, 0.0, 1.0));
    ROUGHNESS = u_roughness;
}
)SHADER_CODE";

static const char *SHADER_SIGNBOARD = R"SHADER_CODE(shader_type spatial;
// Animated UV atlas display preview. Native type-4 packed integers must remain raw u32.
render_mode blend_mix, depth_draw_opaque, cull_disabled, unshaded;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic;
uniform vec4 u_diffuse = vec4(1.0);
uniform int u_frame_count : hint_range(1, 64) = 4;
uniform float u_frames_per_second : hint_range(0.0, 30.0) = 2.0;
uniform float u_emission_power : hint_range(0.0, 8.0) = 1.7;
void fragment() {
    float n = float(max(1, u_frame_count));
    float frame = floor(mod(TIME * u_frames_per_second, n));
    vec2 coords = vec2(UV.x, (UV.y + frame) / n);
    vec4 c = texture(u_albedo_tex, coords) * u_diffuse;
    ALBEDO = c.rgb * u_emission_power;
    if (c.a < 0.1) { discard; }
}
)SHADER_CODE";

static const char *SHADER_BUILD_WINDOW = R"SHADER_CODE(shader_type spatial;
// Building windows. The interior texture holds interior_wrap_count rows; UV1 (UV2 here) covers one row and the
// row is picked per object. Frame alpha 1 is the frame, 0 the glass. Opaque, as in the game's G-buffer pass.
// The game's seed per object is not known: the object's position is used, so the rooms vary but are not the same ones.
render_mode depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_interior_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_window_frame_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_window_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_interior_color = vec4(1.0);
uniform int u_interior_wrap_count = 1;
uniform float u_interior_random_seed = 0.0;
uniform float u_window_normal_uv_scale = 1.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.2;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
varying vec2 v_interior_uv;
varying vec2 v_window_normal_uv;
float signed_fract(float x) {
    return sign(x) * fract(abs(x));
}
void vertex() {
    float seed = u_interior_random_seed + floor(dot(MODEL_MATRIX[3].xyz, vec3(1.0, 3.0, 7.0)));
    float a = abs(signed_fract(seed * 0.012) * 64161.308594 + 0.218368);
    float rows = float(max(u_interior_wrap_count, 1));
    v_interior_uv = UV2 + vec2(0.0, u_interior_wrap_count > 0 ? floor(rows * fract(a / rows)) / rows : 0.0);
    v_window_normal_uv = UV * u_window_normal_uv_scale + vec2(fract(a), fract(abs(signed_fract(fract(a) * 0.004) * 64161.308594 + 0.218368)));
}
void fragment() {
    vec3 interior = texture(u_interior_tex, v_interior_uv).rgb * u_interior_color.rgb;
    vec4 frame = texture(u_window_frame_tex, UV);
    vec4 rm = texture(u_packed_tex, UV);
    float frame_mask = clamp(frame.a, 0.0, 1.0);
    ALBEDO = mix(interior, frame.rgb * u_diffuse.rgb, frame_mask);
    METALLIC = clamp(rm.g * u_metallic, 0.0, 1.0) * frame_mask;
    ROUGHNESS = max(0.04, clamp(rm.r * rm.a * u_roughness, 0.0, 1.0));
    vec4 nm = mix(texture(u_window_normal_tex, v_window_normal_uv), texture(u_normal_tex, UV), frame_mask);
    float raw_nx = nm.r * nm.a * 2.0 - 1.0;
    float raw_ny = nm.g * 2.0 - 1.0;
    float nz = sqrt(max(0.00001, 1.0 - raw_nx * raw_nx - raw_ny * raw_ny));
    NORMAL_MAP = normalize(vec3(raw_nx, raw_ny, nz)) * 0.5 + 0.5;
}
)SHADER_CODE";

static const char *SHADER_GLASS = R"SHADER_CODE(shader_type spatial;
// Transparent glass visual approximation; not a universal native Glass-family ABI.
render_mode blend_mix, depth_draw_always, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic;
uniform vec4 u_diffuse = vec4(0.4, 0.7, 0.8, 1.0);
uniform float u_opacity : hint_range(0.0, 1.0) = 0.33;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.07;
uniform float u_reflection : hint_range(0.0, 1.0) = 0.45;
void fragment() {
    vec3 c = texture(u_albedo_tex, UV).rgb * u_diffuse.rgb;
    float facing = clamp(dot(normalize(NORMAL), normalize(VIEW)), 0.0, 1.0);
    float fresnel = pow(1.0 - abs(facing), 4.0);
    ALBEDO = mix(c, vec3(0.9, 0.95, 1.0), fresnel * u_reflection);
    METALLIC = 0.0;
    ROUGHNESS = u_roughness;
    SPECULAR = 0.85;
    ALPHA = clamp(u_opacity + fresnel * 0.25, 0.01, 0.95);
}
)SHADER_CODE";

static const char *SHADER_LEGACY_BUILD_SIMPLE = R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
// Preview-only native family candidate: snd_Map_Build_Simple.
// Never treat packed reflection texture, falloff controls, culling or UV ABI as resolved here.
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 1.0;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = false;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, clamp(u_roughness, 0.0, 1.0));
    if (u_use_normal) {
        NORMAL_MAP = texture(u_normal_tex, UV).rgb;
        NORMAL_MAP_DEPTH = u_normal_amount;
    }
}
)SHADER_CODE";

static const char *SHADER_LEGACY_BUILD_SIMPLE_ALPHA = R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_always, cull_disabled, diffuse_lambert, specular_schlick_ggx;
// Preview-only native family candidate: snd_Map_Build_Simple_Alpha.
// Alpha is a deliberate Godot preview approximation of the sampled Alpha family plus 4-lane diffuse.
// Native alpha test/blend/depth/cull state is not asserted; packed/occlusion channels are omitted.
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 1.0;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = false;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    ALPHA = clamp(albedo_sample.a * u_diffuse.a, 0.0, 1.0);
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, clamp(u_roughness, 0.0, 1.0));
    if (u_use_normal) {
        NORMAL_MAP = texture(u_normal_tex, UV).rgb;
        NORMAL_MAP_DEPTH = u_normal_amount;
    }
}
)SHADER_CODE";

static const char *SHADER_LEGACY_FIELD_BASIC = R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
// Preview-only native family candidate: snd_Map_Field_Basic.
// Uses explicitly named albedo/diffuse and normal slots only.
// Dirt, packed reflect/specular, two TEXCOORD declarations, and native FieldRender behavior are omitted preview defaults.
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = false;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    ROUGHNESS = 0.9;
    METALLIC = 0.0;
    if (u_use_normal) {
        NORMAL_MAP = texture(u_normal_tex, UV).rgb;
        NORMAL_MAP_DEPTH = u_normal_amount;
    }
}
)SHADER_CODE";

static const char *SHADER_LEGACY_OBJECT_NOAO = R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
// Preview-only native family candidate: snd_Map_Object_NoAO.
// Validated legacy profile; binds observed albedo, diffuse, normal, roughness, metallic.
// Packed reflection/specular mask and falloff controls are omitted in this preview slice.
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.8;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = false;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, clamp(u_roughness, 0.0, 1.0));
    if (u_use_normal) {
        NORMAL_MAP = texture(u_normal_tex, UV).rgb;
        NORMAL_MAP_DEPTH = u_normal_amount;
    }
}
)SHADER_CODE";

static const char *SHADER_NOAO_DIRT_LIMITED = R"SHADER_CODE(shader_type spatial;
// Own, preview-only implementation inferred from observed EDF6 material inputs.
// NoAO_Dirt: albedo uses UV0; dirt atlas uses the SECOND UV set (Godot UV2).
// Native G-buffer, packed reflection, normal, falloff and sampler state are omitted.
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;

uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_dirt_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_color_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color = vec4(1.0);
uniform bool u_use_color_mask = false;
uniform float u_dirt_adjust : hint_range(0.0, 4.0) = 0.8;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.8;

void fragment() {
    vec4 a = texture(u_albedo_tex, UV);
    vec4 dirt = texture(u_dirt_tex, UV2);
    vec3 tint = u_diffuse.rgb;
    if (u_use_color_mask) {
        // Green mask lane follows the observed NoAO_Dirt change-color contract.
        float mask_green = texture(u_color_mask_tex, UV).g;
        tint = mix(tint, u_change_color.rgb, clamp(mask_green, 0.0, 1.0));
    }
    vec3 base = a.rgb * tint;
    float base_mean = dot(base, vec3(0.3333333));
    // Conservative approximation of the observed dirt-adjust/alpha blend.
    float dirt_blend = clamp(1.0 - base_mean * max(u_dirt_adjust, 0.0), 0.0, 1.0) * dirt.a;
    ALBEDO = mix(base, dirt.rgb * tint, dirt_blend);
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, clamp(u_roughness, 0.0, 1.0));
}
)SHADER_CODE";

static const char *SHADER_TREE_CUTOUT_LIMITED = R"SHADER_CODE(shader_type spatial;
// Own, conservative preview for snd_Map_Tree MDB surfaces only.
// Two-sided alpha-cutout leaves; not a .trb procedural placement/LOD/foliage implementation.
// No native wind animation, G-buffer, normal packing or reflect/specular parity.
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;

uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_alpha_clip : hint_range(0.0, 1.0) = 0.5;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.9;

void fragment() {
    vec4 a = texture(u_albedo_tex, UV);
    if (a.a * u_diffuse.a < u_alpha_clip) {
        discard;
    }
    ALBEDO = a.rgb * u_diffuse.rgb;
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, clamp(u_roughness, 0.0, 1.0));
}
)SHADER_CODE";

static const char *SHADER_LEGACY_OBJECT_NOAO_LIGHT = R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
// Preview-only native family candidate: snd_Map_Object_NoAO_Light.
// Preview binds observed albedo, diffuse, metallic, roughness.
// Native lightmask texture (param_reflect_spec_lightmask_hlightmask) channel packing is unvalidated.
// Whole-surface emission is disabled by default to avoid unmasked glow; retains base lit albedo shading.
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_light_color = vec4(0.0);
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.8;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = false;
uniform bool u_use_emission = false;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, clamp(u_roughness, 0.0, 1.0));
    if (u_use_normal) {
        NORMAL_MAP = texture(u_normal_tex, UV).rgb;
        NORMAL_MAP_DEPTH = u_normal_amount;
    }
    if (u_use_emission) {
        EMISSION = u_light_color.rgb;
    }
}
)SHADER_CODE";

static const char *SHADER_LEGACY_OBJECT_NOCCAO = R"SHADER_CODE(shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
// Preview-only native family candidate: snd_Map_Object_NoCCAO.
// Preview binds observed albedo, normal, diffuse.
// Packed reflect/specular texture and falloff controls are omitted in this preview tier.
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = false;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    METALLIC = 0.0;
    ROUGHNESS = 0.8;
    if (u_use_normal) {
        NORMAL_MAP = texture(u_normal_tex, UV).rgb;
        NORMAL_MAP_DEPTH = u_normal_amount;
    }
}
)SHADER_CODE";

static const char *SHADER_FIELD = R"SHADER_CODE(shader_type spatial;
// FieldRender / FMEP 1..4 layer authoring approximation ONLY.
// Do not replace the existing exact native EDF6 FieldRender bridge or writers.
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_layer1_tex : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_layer2_tex : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_layer3_tex : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_layer4_tex : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_layer_weights_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform float u_uv_scale = 4.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.9;
uniform bool u_use_normal = false;
void fragment() {
    vec4 weights = max(texture(u_layer_weights_tex, UV), vec4(0.0));
    weights /= max(dot(weights, vec4(1.0)), 0.00001);
    vec2 uv = UV * u_uv_scale;
    vec3 color = texture(u_layer1_tex, uv).rgb * weights.r;
    color += texture(u_layer2_tex, uv).rgb * weights.g;
    color += texture(u_layer3_tex, uv).rgb * weights.b;
    color += texture(u_layer4_tex, uv).rgb * weights.a;
    ALBEDO = color * texture(u_albedo_tex, UV).rgb;
    METALLIC = 0.0;
    ROUGHNESS = u_roughness;
    if (u_use_normal) {
        vec4 sample_normal = texture(u_normal_tex, uv);
        // Native EDF6 FieldRender uses R*A (SAMPLE t1.xywz) and inverted G.
        float nx = 2.0 * sample_normal.r * sample_normal.a - 1.0;
        float ny = 1.0 - 2.0 * sample_normal.g;
        float nz = sqrt(max(0.00001, 1.0 - nx * nx - ny * ny));
        NORMAL_MAP = vec3(nx, ny, nz) * 0.5 + 0.5;
    }
}
)SHADER_CODE";

static const char *SHADER_RESEARCH_COMMON = R"SHADER_CODE(shader_type spatial;
// Research-grade EDF6-inspired GGX + fog preview; exact GPU compositor parity NOT established.
// Separate from the fast authoring shader; never alters native writer/compiler semantics.
render_mode blend_mix, depth_draw_opaque, cull_back;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_fog_color : source_color = vec4(0.10, 0.1159, 0.1294, 0.8);
uniform vec4 u_brightness_fog_color : source_color = vec4(0.06133, 0.07071, 0.092, 0.89804);
uniform vec3 u_ambient_color : source_color = vec3(0.2);
uniform vec3 u_specular_color : source_color = vec3(1.0);
uniform float u_fog_mul = 0.00007;
uniform float u_fog_add = -0.1;
uniform float u_fog_curve = 0.47153;
uniform float u_brightness_fog_mul = 0.00033333;
uniform float u_brightness_fog_add = -0.0333333;
uniform float u_brightness_fog_curve = 0.3;
uniform float u_normal_amount = 1.0;
uniform float u_metallic = 0.3;
uniform float u_roughness = 0.7;
uniform bool u_use_normal = true;
uniform bool u_use_packed = true;
varying vec3 v_world_position;
void vertex() {
    v_world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}
void fragment() {
    vec3 base = texture(u_albedo_tex, UV).rgb * u_diffuse.rgb;
    float m = u_metallic;
    float r = u_roughness;
    if (u_use_packed) {
        vec4 packed = texture(u_packed_tex, UV);
        m = clamp(packed.g * m, 0.0, 1.0);
        r = clamp(packed.r * r, 0.0, 1.0);
    }
    ALBEDO = base;
    METALLIC = m;
    ROUGHNESS = max(0.04, r);
    if (u_use_normal) {
        vec4 tex = texture(u_normal_tex, UV);
        float raw_x = tex.r * tex.a * 2.0 - 1.0;
        float raw_y = tex.g * 2.0 - 1.0;
        float z = sqrt(max(0.00001, 1.0-raw_x*raw_x-raw_y*raw_y));
        NORMAL_MAP = normalize(vec3(raw_x*u_normal_amount,raw_y*u_normal_amount,z)) * 0.5 + 0.5;
    }
    float d = distance(v_world_position, CAMERA_POSITION_WORLD);
    float bright = pow(clamp(d*u_brightness_fog_mul + u_brightness_fog_add, 0.0, 1.0), max(0.001, u_brightness_fog_curve)) * u_brightness_fog_color.a;
    float fog = pow(clamp(d*u_fog_mul + u_fog_add, 0.0, 1.0), max(0.001, u_fog_curve)) * u_fog_color.a;
    // FOG blends after lighting rather than changing ALBEDO before BRDF.
    // R1's compositing order is still native-capture pending, so this is opt-in.
    vec3 fogged = max(base, u_brightness_fog_color.rgb * bright);
    FOG = vec4(mix(fogged, u_fog_color.rgb, fog), fog);
    // Ambient is an approximation; the full native indirect-light G-buffer is unavailable.
    EMISSION = base * u_ambient_color * 0.16;
}
void light() {
    vec3 N = normalize(NORMAL);
    vec3 V = normalize(VIEW);
    vec3 L = normalize(LIGHT);
    float nv = clamp(dot(N,V), 0.0, 1.0);
    float nl = clamp(dot(N,L), 0.0, 1.0);
    if (nv > 0.0 && nl > 0.0) {
    vec3 H = normalize(V+L);
    float nh = clamp(dot(N,H), 0.0, 1.0);
    float vh = clamp(dot(V,H), 0.0, 1.0);
    float r = max(ROUGHNESS, 0.04);
    float a2 = r*r*r*r;
    float den = nh*nh*(a2-1.0)+1.0;
    float D = a2 / (3.141593*den*den + 0.000001);
    float k = 0.5*a2+0.000001;
    float gv = nv / (nv*(1.0-k)+k);
    float gl = nl / (nl*(1.0-k)+k);
    vec3 f0 = u_specular_color * (0.04 + 0.96*METALLIC);
    vec3 F = f0 + (vec3(1.0)-f0)*pow(1.0-vh,5.0);
    vec3 spec = F * (D*gv*gl / (4.0*nv*nl + 0.000001) * (3.141593*nl));
    DIFFUSE_LIGHT += ALBEDO * (1.0-METALLIC) * LIGHT_COLOR * nl * ATTENUATION;
    SPECULAR_LIGHT += spec * LIGHT_COLOR * ATTENUATION;
    }
}
)SHADER_CODE";

static const HashMap<String, String> &get_profiles() {
    static HashMap<String, String> profiles;
    if (profiles.is_empty()) {
        profiles["snd_BRDF_Map_Common"] = "edf6_common.gdshader";
        profiles["snd_BRDF_Map_Common_Clip"] = "edf6_common_clip.gdshader";
        profiles["snd_BRDF_Map_Common_Light"] = "edf6_common_light.gdshader";
        profiles["snd_BRDF_Map_Water"] = "edf6_water.gdshader";
        profiles["snd_BRDF_Map_Build_Basic"] = "edf6_build_basic_nc_preview.gdshader";
        profiles["snd_BRDF_Map_Build_Basic_NC"] = "edf6_build_basic_nc_preview.gdshader";
        profiles["snd_Map_Build_NoOcc"] = "edf6_actual_building_limited_preview.gdshader";
        profiles["snd_Map_Build_Basic_NC"] = "edf6_actual_building_limited_preview.gdshader";
        profiles["snd_Map_Build_Basic"] = "edf6_actual_building_limited_preview.gdshader";
        profiles["snd_Map_Build_Simple_Clip"] = "edf6_native_cutout_limited_preview.gdshader";
        profiles["snd_Map_Object_NoAO_Clip"] = "edf6_native_cutout_limited_preview.gdshader";
        profiles["snd_Map_Simple_Clip"] = "edf6_native_cutout_limited_preview.gdshader";
        profiles["snd_BRDF_Map_LOD_CC"] = "edf6_lod_cc_preview.gdshader";
        profiles["snd_FarMap_Simple"] = "edf6_farmap_preview.gdshader";
        profiles["snd_BRDF_Map_Build_Para_NC"] = "edf6_parallax_preview.gdshader";
        profiles["snd_BRDF_Map_Build_DirtScroll"] = "edf6_dirt_scroll_preview.gdshader";
        profiles["snd_BRDF_Map_Signboard_Pattern"] = "edf6_signboard_preview.gdshader";
        profiles["snd_BRDF_Map_Build_Window"] = "edf6_build_window_preview.gdshader";
        profiles["snd_Map_Build_Window"] = "edf6_glass_preview.gdshader";
        profiles["snd_Map_Object_Glass"] = "edf6_glass_preview.gdshader";
        profiles["snd_Map_Build_Simple"] = "edf6_legacy_build_simple.gdshader";
        profiles["snd_Map_Build_Simple_Alpha"] = "edf6_legacy_build_simple_alpha.gdshader";
        profiles["snd_Map_Field_Basic"] = "edf6_legacy_field_basic.gdshader";
        profiles["snd_Map_Object_NoAO"] = "edf6_legacy_object_noao.gdshader";
        profiles["snd_Map_Object_NoAO_Dirt"] = "edf6_noao_dirt_limited_preview.gdshader";
        profiles["snd_Map_Tree"] = "edf6_tree_cutout_limited_preview.gdshader";
        profiles["snd_Map_Object_NoAO_Light"] = "edf6_legacy_object_noao_light.gdshader";
        profiles["snd_Map_Object_NoCCAO"] = "edf6_legacy_object_noccao.gdshader";
        profiles["EDF6_FIELD_PREVIEW"] = "edf6_field_preview.gdshader";
        profiles["EDF6_COMMON_RESEARCH_PREVIEW"] = "edf6_research_common.gdshader";
    }
    return profiles;
}

String profile_for_shader(const String &p_native_shader_name) {
    const HashMap<String, String> &profiles = get_profiles();
    if (profiles.has(p_native_shader_name)) {
        return profiles[p_native_shader_name];
    }
    return String();
}

bool is_shader_supported(const String &p_native_shader_name) {
    return !profile_for_shader(p_native_shader_name).is_empty();
}

String get_shader_source(const String &p_shader_or_profile_name) {
    String filename = p_shader_or_profile_name;
    if (!filename.ends_with(".gdshader")) {
        filename = profile_for_shader(p_shader_or_profile_name);
    }
    if (filename.is_empty()) {
        return String();
    }

    // Check if an unpacked/installed addon shader exists in the project
    const String res_path = "res://addons/edf6_shader_preview/shaders/" + filename;
    if (FileAccess::exists(res_path)) {
        Ref<FileAccess> fa = FileAccess::open(res_path, FileAccess::READ);
        if (fa.is_valid()) {
            return fa->get_as_text();
        }
    }

    // Default compiled-in shader authority
    if (filename == "edf6_common.gdshader") return String(SHADER_COMMON);
    if (filename == "edf6_common_clip.gdshader") return String(SHADER_COMMON_CLIP);
    if (filename == "edf6_common_light.gdshader") return String(SHADER_COMMON_LIGHT);
    if (filename == "edf6_water.gdshader") return String(SHADER_WATER);
    if (filename == "edf6_native_cutout_limited_preview.gdshader") return String(SHADER_NATIVE_CUTOUT_LIMITED);
    if (filename == "edf6_actual_building_limited_preview.gdshader") return String(SHADER_ACTUAL_BUILDING_LIMITED);
    if (filename == "edf6_build_basic_nc_preview.gdshader") return String(SHADER_BUILD_BASIC_NC);
    if (filename == "edf6_lod_cc_preview.gdshader") return String(SHADER_LOD_CC);
    if (filename == "edf6_farmap_preview.gdshader") return String(SHADER_FARMAP);
    if (filename == "edf6_parallax_preview.gdshader") return String(SHADER_PARALLAX);
    if (filename == "edf6_dirt_scroll_preview.gdshader") return String(SHADER_DIRT_SCROLL);
    if (filename == "edf6_signboard_preview.gdshader") return String(SHADER_SIGNBOARD);
    if (filename == "edf6_build_window_preview.gdshader") return String(SHADER_BUILD_WINDOW);
    if (filename == "edf6_glass_preview.gdshader") return String(SHADER_GLASS);
    if (filename == "edf6_legacy_build_simple.gdshader") return String(SHADER_LEGACY_BUILD_SIMPLE);
    if (filename == "edf6_legacy_build_simple_alpha.gdshader") return String(SHADER_LEGACY_BUILD_SIMPLE_ALPHA);
    if (filename == "edf6_legacy_field_basic.gdshader") return String(SHADER_LEGACY_FIELD_BASIC);
    if (filename == "edf6_legacy_object_noao.gdshader") return String(SHADER_LEGACY_OBJECT_NOAO);
    if (filename == "edf6_noao_dirt_limited_preview.gdshader") return String(SHADER_NOAO_DIRT_LIMITED);
    if (filename == "edf6_tree_cutout_limited_preview.gdshader") return String(SHADER_TREE_CUTOUT_LIMITED);
    if (filename == "edf6_legacy_object_noao_light.gdshader") return String(SHADER_LEGACY_OBJECT_NOAO_LIGHT);
    if (filename == "edf6_legacy_object_noccao.gdshader") return String(SHADER_LEGACY_OBJECT_NOCCAO);
    if (filename == "edf6_field_preview.gdshader") return String(SHADER_FIELD);
    if (filename == "edf6_research_common.gdshader") return String(SHADER_RESEARCH_COMMON);

    return String();
}

} // namespace EDF6PackagedShaders
