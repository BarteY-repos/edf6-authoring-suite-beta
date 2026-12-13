shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
// Preview-only native family candidate: snd_Map_Object_NoAO_Light.
// Preview binds observed albedo, diffuse, metallic, roughness.
// Native lightmask texture (param_reflect_spec_lightmask_hlightmask) channel packing is unvalidated.
// Whole-surface emission is disabled by default to avoid unmasked glow; retains base lit albedo shading.
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_light_color = vec4(0.0);
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.8;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = false;
uniform bool u_use_emission = false;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, clamp(u_roughness, 0.0, 1.0));
    if (u_use_normal) {
        NORMAL_MAP = texture(u_normal_tex, UV).rgb;
        NORMAL_MAP_DEPTH = u_normal_amount;
    }
    if (u_use_emission) {
        EMISSION = u_light_color.rgb;
    }
}
