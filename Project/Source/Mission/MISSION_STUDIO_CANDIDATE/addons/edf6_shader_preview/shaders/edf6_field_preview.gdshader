shader_type spatial;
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
