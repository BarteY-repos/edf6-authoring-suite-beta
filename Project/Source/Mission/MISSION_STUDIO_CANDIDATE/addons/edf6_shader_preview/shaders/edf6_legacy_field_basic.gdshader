shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
// Preview-only native family candidate: snd_Map_Field_Basic.
// Uses explicitly named albedo/diffuse and normal slots only.
// Dirt, packed reflect/specular, two TEXCOORD declarations, and native FieldRender behavior are omitted preview defaults.
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = false;

void fragment() {
    vec4 albedo_sample = texture(u_albedo_tex, UV);
    ALBEDO = albedo_sample.rgb * u_diffuse.rgb;
    ROUGHNESS = 0.9;
    METALLIC = 0.0;
    if (u_use_normal) {
        NORMAL_MAP = texture(u_normal_tex, UV).rgb;
        NORMAL_MAP_DEPTH = u_normal_amount;
    }
}
