shader_type spatial;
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
