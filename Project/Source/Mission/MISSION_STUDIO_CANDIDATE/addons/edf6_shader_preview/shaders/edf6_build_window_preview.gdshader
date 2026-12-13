shader_type spatial;
// Building windows. The interior texture holds interior_wrap_count rows; UV1 (UV2 here) covers one row and the
// row is picked per object. Frame alpha 1 is the frame, 0 the glass. Opaque, as in the game's G-buffer pass.
// The game's seed per object is not known: the object's position is used, so the rooms vary but are not the same ones.
render_mode depth_draw_opaque, cull_disabled, diffuse_lambert, specular_schlick_ggx;
uniform sampler2D u_interior_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_window_frame_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_window_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_interior_color = vec4(1.0);
uniform int u_interior_wrap_count = 1;
uniform float u_interior_random_seed = 0.0;
uniform float u_window_normal_uv_scale = 1.0;
uniform float u_roughness : hint_range(0.0, 1.0) = 0.2;
uniform float u_metallic : hint_range(0.0, 1.0) = 0.0;
varying vec2 v_interior_uv;
varying vec2 v_window_normal_uv;
float signed_fract(float x) {
    return sign(x) * fract(abs(x));
}
void vertex() {
    float seed = u_interior_random_seed + floor(dot(MODEL_MATRIX[3].xyz, vec3(1.0, 3.0, 7.0)));
    float a = abs(signed_fract(seed * 0.012) * 64161.308594 + 0.218368);
    float rows = float(max(u_interior_wrap_count, 1));
    v_interior_uv = UV2 + vec2(0.0, u_interior_wrap_count > 0 ? floor(rows * fract(a / rows)) / rows : 0.0);
    v_window_normal_uv = UV * u_window_normal_uv_scale + vec2(fract(a), fract(abs(signed_fract(fract(a) * 0.004) * 64161.308594 + 0.218368)));
}
void fragment() {
    vec3 interior = texture(u_interior_tex, v_interior_uv).rgb * u_interior_color.rgb;
    vec4 frame = texture(u_window_frame_tex, UV);
    vec4 rm = texture(u_packed_tex, UV);
    float frame_mask = clamp(frame.a, 0.0, 1.0);
    ALBEDO = mix(interior, frame.rgb * u_diffuse.rgb, frame_mask);
    METALLIC = clamp(rm.g * u_metallic, 0.0, 1.0) * frame_mask;
    ROUGHNESS = max(0.04, clamp(rm.r * rm.a * u_roughness, 0.0, 1.0));
    vec4 nm = mix(texture(u_window_normal_tex, v_window_normal_uv), texture(u_normal_tex, UV), frame_mask);
    float raw_nx = nm.r * nm.a * 2.0 - 1.0;
    float raw_ny = nm.g * 2.0 - 1.0;
    float nz = sqrt(max(0.00001, 1.0 - raw_nx * raw_nx - raw_ny * raw_ny));
    NORMAL_MAP = normalize(vec3(raw_nx, raw_ny, nz)) * 0.5 + 0.5;
}
