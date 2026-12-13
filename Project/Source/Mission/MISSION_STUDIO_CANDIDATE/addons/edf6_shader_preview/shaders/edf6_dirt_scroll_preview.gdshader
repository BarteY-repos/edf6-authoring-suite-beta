shader_type spatial;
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
