shader_type spatial;
// Own, preview-only implementation inferred from observed EDF6 material inputs.
// NoAO_Dirt: albedo uses UV0; dirt atlas uses the SECOND UV set (Godot UV2).
// Native G-buffer, packed reflection, normal, falloff and sampler state are omitted.
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;

uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_dirt_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_color_mask_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color = vec4(1.0);
uniform bool u_use_color_mask = false;
uniform float u_dirt_adjust : hint_range(0.0, 4.0) = 0.8;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.8;

void fragment() {
    vec4 a = texture(u_albedo_tex, UV);
    vec4 dirt = texture(u_dirt_tex, UV2);
    vec3 tint = u_diffuse.rgb;
    if (u_use_color_mask) {
        // Green mask lane follows the observed NoAO_Dirt change-color contract.
        float mask_green = texture(u_color_mask_tex, UV).g;
        tint = mix(tint, u_change_color.rgb, clamp(mask_green, 0.0, 1.0));
    }
    vec3 base = a.rgb * tint;
    float base_mean = dot(base, vec3(0.3333333));
    // Conservative approximation of the observed dirt-adjust/alpha blend.
    float dirt_blend = clamp(1.0 - base_mean * max(u_dirt_adjust, 0.0), 0.0, 1.0) * dirt.a;
    ALBEDO = mix(base, dirt.rgb * tint, dirt_blend);
    METALLIC = clamp(u_metallic, 0.0, 1.0);
    ROUGHNESS = max(0.04, clamp(u_roughness, 0.0, 1.0));
}
