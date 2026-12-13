shader_type spatial;
// Preview-only shared body for exact native families snd_Map_Build_NoOcc,
// snd_Map_Build_Basic_NC, and snd_Map_Build_Basic. Legacy Blinn-Phong families:
// the MDB roughness is only a floor. Native deferred graph (as for snd_Map_LOD_CC):
// mask = param_reflect_*_spec_hspec (R reflect, B spec, A hspec), specular strength
// spec*hspec, roughness = max(param, clamp((1 - spec*hspec*specular_pow/150)^(3 + 2*reflect), 0.1, 1)).
// Without a mask the surface is matte (spec 0), never a 0.04 mirror.
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform bool u_use_mask = false;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.8;
uniform float u_specular_pow : hint_range(0.0, 256.0) = 0.0;

void fragment() {
    ALBEDO = texture(u_albedo_tex, UV).rgb * u_diffuse.rgb;
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    vec4 m = u_use_mask ? texture(u_mask_tex, UV) : vec4(0.0);
    float spec = clamp(m.b * m.a, 0.0, 1.0);
    float gloss = pow(max(1.0 - spec * u_specular_pow * 0.006667, 0.0), 3.0 + 2.0 * clamp(m.r, 0.0, 1.0));
    ROUGHNESS = max(clamp(gloss, 0.1, 1.0), clamp(u_roughness, 0.0, 1.0));
    SPECULAR = 0.5 * spec;
}
