shader_type spatial;
// Preview of legacy snd_Map_LOD_CC (distant enkei buildings). Follows the native
// deferred graph: albedo * mix(diffuse, change_color, mask.g) with mask =
// param_reflect_cm0_spec_hspec (R reflect, G cm0, B spec, A hspec), specular
// strength spec*hspec, and roughness = max(param roughness,
// clamp((1 - spec*hspec*specular_pow/150)^(3 + 2*reflect), 0.1, 1)).
// The native reflect lift of the G-buffer albedo is omitted (no metal/mirror).
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform bool u_use_mask = false;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color = vec4(1.0);
uniform float u_specular_pow : hint_range(0.0, 256.0) = 100.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.0;
uniform float u_alpha_clip : hint_range(0.0, 1.0) = 0.0;
void fragment() {
    vec4 tex = texture(u_albedo_tex, UV);
    if (tex.a < u_alpha_clip) { discard; }
    vec4 m = u_use_mask ? texture(u_mask_tex, UV) : vec4(0.0);
    vec3 tint = mix(u_diffuse.rgb, u_change_color.rgb, clamp(m.g, 0.0, 1.0));
    ALBEDO = tex.rgb * tint;
    float spec = clamp(m.b * m.a, 0.0, 1.0);
    float gloss = pow(max(1.0 - spec * u_specular_pow * 0.006667, 0.0), 3.0 + 2.0 * clamp(m.r, 0.0, 1.0));
    ROUGHNESS = max(clamp(gloss, 0.1, 1.0), clamp(u_roughness, 0.0, 1.0));
    METALLIC = 0.0;
    SPECULAR = 0.5 * spec;
}
