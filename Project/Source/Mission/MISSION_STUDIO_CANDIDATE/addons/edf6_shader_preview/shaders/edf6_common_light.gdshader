shader_type spatial;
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
