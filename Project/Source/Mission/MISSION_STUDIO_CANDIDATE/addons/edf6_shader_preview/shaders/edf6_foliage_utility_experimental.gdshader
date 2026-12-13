shader_type spatial;
// EXTERNAL_UNVERIFIED foliage utility PS; NOT snd_Map_Tree/Common_Clip or native MRT output.
// Native TEXID is a flat integer interpolant; per-surface u_texid is the bounded Godot adapter.
render_mode blend_mix, depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;

uniform sampler2DArray u_foliage_array_tex : source_color, filter_linear_mipmap_anisotropic, repeat_disable;
uniform int u_texid = 0;
uniform vec4 u_diffuse : source_color = vec4(1.0);
uniform float u_alpha_scale : hint_range(0.0, 1.0) = 1.0;
// Godot FRAGCOORD is not necessarily EDF6's SV_Position convention. Disabled by default.
uniform bool u_use_reported_depth_formula = false;
uniform float u_preview_density : hint_range(0.0, 1.0) = 1.0;

bool retain_reported_pattern(float density, uint pattern) {
    // Preserve nonmonotonic 100% -> 75% -> 100%; exact boundary operators pending DXBC.
    if (density <= 0.05) { return false; }
    if (density <= 0.10) { return (pattern & 3u) == 0u; }
    if (density <= 0.20) { return (pattern & 2u) == 0u; }
    if (density <= 0.30) { return (pattern & 1u) == 0u; }
    if (density <= 0.50) { return true; }
    if (density <= 0.75) { return (pattern & 3u) != 1u; }
    return true;
}

void fragment() {
    float density = u_preview_density;
    if (u_use_reported_depth_formula) {
        density = clamp(0.7 * (FRAGCOORD.z * FRAGCOORD.w) - 2.0, 0.0, 1.0)
                * COLOR.a * u_alpha_scale;
    }
    uint pixel_pattern = uint(FRAGCOORD.x + FRAGCOORD.y);
    if (!retain_reported_pattern(density, pixel_pattern)) {
        discard;
    }
    vec4 texel = texture(u_foliage_array_tex, vec3(UV, float(u_texid)));
    // This fixed 0.8 cutout is specific to the reported utility/array path.
    if (texel.a < 0.8) {
        discard;
    }
    ALBEDO = texel.rgb * COLOR.rgb * u_diffuse.rgb;
    NORMAL = normalize(NORMAL);
    METALLIC = 0.0;
    ROUGHNESS = 1.0;
    SPECULAR = 0.0;
    // Native viewXYZ_id and deferred MRT write masks cannot be authored in this Godot shader.
}
