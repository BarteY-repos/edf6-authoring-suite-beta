shader_type spatial;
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
