shader_type spatial;
// EXTERNAL_UNVERIFIED simple forward water; not identified with R18's second small PS.
render_mode blend_mix, depth_draw_never, cull_disabled, diffuse_lambert, specular_schlick_ggx;

uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_water_normal2_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_water_normal3_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_water_color : source_color = vec4(0.03, 0.22, 0.32, 0.65);
uniform vec2 u_speed1 = vec2(0.012, 0.020);
uniform vec2 u_speed2 = vec2(-0.010, 0.017);
uniform vec2 u_speed3 = vec2(0.020, -0.011);
uniform float u_normal1_amount : hint_range(0.0, 3.0) = 1.0;
uniform float u_normal2_amount : hint_range(0.0, 3.0) = 1.0;
uniform float u_normal3_amount : hint_range(0.0, 3.0) = 1.0;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.12;
uniform float u_specular : hint_range(0.0, 1.0) = 0.8;
uniform float u_near_fade : hint_range(0.001, 50.0) = 1.0;
uniform float u_vertex_fade : hint_range(0.0, 1.0) = 1.0;
uniform vec4 u_fog_color : source_color = vec4(0.3, 0.5, 0.6, 0.0);
uniform vec4 u_brightness_fog_color : source_color = vec4(0.5, 0.6, 0.7, 0.0);
uniform float u_fog_factor : hint_range(0.0, 1.0) = 0.0;
uniform float u_brightness_fog_factor : hint_range(0.0, 1.0) = 0.0;
uniform float u_fog_curve : hint_range(0.01, 8.0) = 1.0;
uniform float u_brightness_fog_curve : hint_range(0.01, 8.0) = 1.0;

vec3 decode_r12_ra(vec4 texel, float amount) {
    vec2 xy = vec2(2.0 * (texel.r * texel.a - 0.5), 2.0 * (texel.g - 0.5));
    float z = sqrt(max(1.0 - dot(xy, xy), 1e-5));
    return normalize(vec3(xy * amount, z));
}

void fragment() {
    vec3 l1 = decode_r12_ra(texture(u_normal_tex, UV + TIME * u_speed1), u_normal1_amount);
    vec3 l2 = decode_r12_ra(texture(u_water_normal2_tex, UV * 1.7 + TIME * u_speed2), u_normal2_amount);
    vec3 l3 = decode_r12_ra(texture(u_water_normal3_tex, UV * 0.6 + TIME * u_speed3), u_normal3_amount);
    vec3 local_n = normalize(l2 + l1 + l3);
    NORMAL_MAP = local_n * 0.5 + 0.5;
    NORMAL_MAP_DEPTH = 1.0;
    // No scene-depth texture and no bubble texture in this reported variant.
    float near_fade = clamp((abs(VERTEX.z) - u_near_fade) / max(u_near_fade, 1e-4), 0.0, 1.0);
    float fog_brightness = pow(clamp(u_brightness_fog_factor, 0.0, 1.0),
                               u_brightness_fog_curve) * u_brightness_fog_color.a;
    float fog = pow(clamp(u_fog_factor, 0.0, 1.0), u_fog_curve) * u_fog_color.a;
    vec3 color = max(u_water_color.rgb, u_brightness_fog_color.rgb * fog_brightness);
    color = mix(color, u_fog_color.rgb, clamp(fog, 0.0, 1.0));
    ALBEDO = color;
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, u_roughness);
    SPECULAR = u_specular;
    ALPHA = clamp(near_fade * u_water_color.a, 0.0, 1.0) * clamp(u_vertex_fade, 0.0, 1.0);
}
