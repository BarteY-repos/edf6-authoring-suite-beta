shader_type spatial;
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
