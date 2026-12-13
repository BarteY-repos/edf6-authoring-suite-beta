shader_type spatial;
// EXTERNAL_UNVERIFIED forward water/depth/foam; R12 R*A normal channel retained exactly in principle.
// Godot PBR/reflection/fog are preview approximations, not native SV_TARGET0/blend-state parity.
render_mode blend_mix, depth_draw_never, cull_disabled, diffuse_lambert, specular_schlick_ggx;

uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_water_normal2_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_water_normal3_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_bubble_tex : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_scene_depth : hint_depth_texture, filter_nearest;
uniform vec4 u_water_color : source_color = vec4(0.03, 0.22, 0.32, 0.8);
uniform vec4 u_bubble_diffuse : source_color = vec4(0.92, 0.97, 1.0, 1.0);
uniform vec2 u_speed1 = vec2(0.012, 0.020);
uniform vec2 u_speed2 = vec2(-0.010, 0.017);
uniform vec2 u_speed3 = vec2(0.020, -0.011);
uniform vec2 u_bubble_speed1 = vec2(0.005, 0.0);
uniform vec2 u_bubble_speed2 = vec2(-0.004, 0.002);
uniform float u_normal1_amount : hint_range(0.0, 3.0) = 1.0;
uniform float u_normal2_amount : hint_range(0.0, 3.0) = 1.0;
uniform float u_normal3_amount : hint_range(0.0, 3.0) = 1.0;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.14;
uniform float u_specular : hint_range(0.0, 1.0) = 0.7;
uniform float u_blend_depth : hint_range(0.001, 50.0) = 2.0;
uniform float u_blend_curve : hint_range(0.1, 8.0) = 1.0;
uniform float u_bubble_depth : hint_range(0.001, 50.0) = 1.0;
uniform float u_bubble_curve : hint_range(0.1, 8.0) = 1.0;
uniform float u_near_fade : hint_range(0.001, 50.0) = 1.0;
uniform float u_vertex_fade : hint_range(0.0, 1.0) = 1.0;
uniform vec4 u_fog_color : source_color = vec4(0.3, 0.5, 0.6, 0.0);
uniform vec4 u_brightness_fog_color : source_color = vec4(0.5, 0.6, 0.7, 0.0);
uniform float u_fog_factor : hint_range(0.0, 1.0) = 0.0;
uniform float u_brightness_fog_factor : hint_range(0.0, 1.0) = 0.0;
uniform float u_fog_curve : hint_range(0.01, 8.0) = 1.0;
uniform float u_brightness_fog_curve : hint_range(0.01, 8.0) = 1.0;

vec3 decode_r12_ra(vec4 texel, float amount) {
    // Pinned Water R12: sample swizzle R,G,A,B; X=2*(R*A-0.5), NOT R*B.
    vec2 xy = vec2(2.0 * (texel.r * texel.a - 0.5), 2.0 * (texel.g - 0.5));
    float z = sqrt(max(1.0 - dot(xy, xy), 1e-5));
    return normalize(vec3(xy * amount, z));
}

void fragment() {
    // UV scroll/scales approximate EDF6 vertex UVs (v8.xy, v8.zw, v9.xy).
    vec3 l1 = decode_r12_ra(texture(u_normal_tex, UV + TIME * u_speed1), u_normal1_amount);
    vec3 l2 = decode_r12_ra(texture(u_water_normal2_tex, UV * 1.7 + TIME * u_speed2), u_normal2_amount);
    vec3 l3 = decode_r12_ra(texture(u_water_normal3_tex, UV * 0.6 + TIME * u_speed3), u_normal3_amount);
    vec3 local_n = normalize(l2 + l1 + l3);
    NORMAL_MAP = local_n * 0.5 + 0.5;
    NORMAL_MAP_DEPTH = 1.0;

    // Godot Forward+ depth reconstructs scene view position from depth, not EDF6 viewXYZ_id.
    float raw_depth = texture(u_scene_depth, SCREEN_UV).r;
    vec3 ndc = vec3(SCREEN_UV * 2.0 - 1.0, raw_depth);
    vec4 reconstructed = INV_PROJECTION_MATRIX * vec4(ndc, 1.0);
    float safe_w = abs(reconstructed.w) > 1e-6 ? reconstructed.w : 1.0;
    float scene_z = reconstructed.z / safe_w;
    float water_z = VERTEX.z;
    float depth_gap = abs(scene_z - water_z);
    float depth_blend = min(pow(depth_gap / max(u_blend_depth, 1e-4), u_blend_curve), 1.0);
    float bubble_depth_fade = min(pow(depth_gap / max(u_bubble_depth, 1e-4), u_bubble_curve), 1.0);
    // Normalized verbal interpretation; native nearFade parentheses are not verified.
    float near_fade = clamp((abs(water_z) - u_near_fade) / max(u_near_fade, 1e-4), 0.0, 1.0);
    depth_blend *= near_fade;

    vec4 bubble = texture(u_bubble_tex, UV * 1.3 + TIME * u_bubble_speed1)
                + texture(u_bubble_tex, UV * 0.9 + TIME * u_bubble_speed2);
    float foam = clamp(bubble.a * 0.5 - bubble_depth_fade, 0.0, 1.0);
    vec3 foam_color = bubble.rgb * u_bubble_diffuse.rgb * 0.5;
    vec3 surface_color = mix(u_water_color.rgb, foam_color, foam);
    float fog_brightness = pow(clamp(u_brightness_fog_factor, 0.0, 1.0),
                               u_brightness_fog_curve) * u_brightness_fog_color.a;
    float fog = pow(clamp(u_fog_factor, 0.0, 1.0), u_fog_curve) * u_fog_color.a;
    surface_color = max(surface_color, u_brightness_fog_color.rgb * fog_brightness);
    surface_color = mix(surface_color, u_fog_color.rgb, clamp(fog, 0.0, 1.0));
    ALBEDO = surface_color;
    METALLIC = clamp(u_metallic, 0.0, 1.0) * (1.0 - foam);
    ROUGHNESS = mix(clamp(u_roughness, 0.04, 1.0), 1.0, foam);
    SPECULAR = u_specular;
    ALPHA = max(foam, depth_blend) * clamp(u_vertex_fade, 0.0, 1.0);
}
