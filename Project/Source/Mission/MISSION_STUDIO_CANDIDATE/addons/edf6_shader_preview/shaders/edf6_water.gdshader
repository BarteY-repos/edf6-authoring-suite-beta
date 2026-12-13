shader_type spatial;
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
