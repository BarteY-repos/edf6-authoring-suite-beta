shader_type spatial;
// Sampled native BRDF Build_Basic / Build_Basic_NC: 5 samplers;
// UV0 albedo/normal/RMO, UV1(Godot UV2) occlusion, UV2(Godot CUSTOM0.xy) dirt.
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_occlusion_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_dirt_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_change_color = vec4(1.0);
uniform bool u_use_change_color = false;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.85;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.25;
uniform bool u_high_roughness = true;
uniform bool u_use_custom0_uv3 = false;
uniform float u_dirt_scale : hint_range(0.01, 10.0) = 0.33;
uniform float u_dirt_strength : hint_range(0.0, 1.0) = 0.35;
uniform float u_normal_amount : hint_range(-3.0, 3.0) = 1.0;
uniform bool u_use_normal = true;
uniform bool u_use_packed = true;
varying vec3 v_world_position;
varying vec2 v_dirt_uv;
void vertex() {
    v_world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
    v_dirt_uv = u_use_custom0_uv3 ? CUSTOM0.xy : (v_world_position.xz * u_dirt_scale);
}
void fragment() {
    vec4 alb = texture(u_albedo_tex, UV);
    vec4 rm = u_use_packed ? texture(u_packed_tex, UV) : vec4(1.0, 0.0, 0.0, 1.0);
    vec3 tint = u_diffuse.rgb;
    if (u_use_change_color) {
        tint = mix(tint, u_change_color.rgb, clamp(rm.b, 0.0, 1.0));
    }
    vec3 base = alb.rgb * tint;
    vec4 occ = texture(u_occlusion_tex, UV2);
    vec4 dirt = texture(u_dirt_tex, v_dirt_uv);
    ALBEDO = mix(base, base * dirt.rgb, clamp(dirt.a * u_dirt_strength, 0.0, 1.0));
    AO = occ.r;
    float metallic = clamp(u_metallic, 0.0, 1.0);
    float roughness = clamp(u_roughness, 0.0, 1.0);
    if (u_use_packed) {
        metallic = clamp(rm.g * u_metallic, 0.0, 1.0);
        roughness = clamp(rm.r * (u_high_roughness ? rm.a : 1.0) * u_roughness, 0.0, 1.0);
    }
    METALLIC = metallic;
    ROUGHNESS = max(0.04, roughness);
    if (u_use_normal) {
        vec4 nm = texture(u_normal_tex, UV);
        float raw_nx = nm.r * nm.a * 2.0 - 1.0;
        float raw_ny = nm.g * 2.0 - 1.0;
        float nz = sqrt(max(0.00001, 1.0 - raw_nx * raw_nx - raw_ny * raw_ny));
        NORMAL_MAP = normalize(vec3(raw_nx * u_normal_amount, raw_ny * u_normal_amount, nz)) * 0.5 + 0.5;
    }
}
