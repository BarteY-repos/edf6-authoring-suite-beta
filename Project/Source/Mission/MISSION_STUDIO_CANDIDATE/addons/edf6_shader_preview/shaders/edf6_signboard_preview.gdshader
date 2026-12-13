shader_type spatial;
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
