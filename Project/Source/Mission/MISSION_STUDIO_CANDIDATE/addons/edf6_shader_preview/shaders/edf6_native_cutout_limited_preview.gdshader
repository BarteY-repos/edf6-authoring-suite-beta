shader_type spatial;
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
