shader_type spatial;
// FarMap Simple preview, independent from near-model shader. No universal LOD swap.
render_mode blend_mix, depth_draw_opaque, cull_back, unshaded;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_fog_color : source_color = vec4(0.42,0.52,0.62,1.0);
uniform float u_fog_near : hint_range(0.0, 10000.0) = 150.0;
uniform float u_fog_far : hint_range(0.0, 20000.0) = 1600.0;
varying vec3 v_world_position;
void vertex() { v_world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz; }
void fragment() {
    float d = distance(v_world_position,CAMERA_POSITION_WORLD);
    float fog = clamp((d-u_fog_near)/max(1.0,u_fog_far-u_fog_near),0.0,1.0);
    ALBEDO = mix(texture(u_albedo_tex,UV).rgb*u_diffuse.rgb,u_fog_color.rgb,fog*u_fog_color.a);
}
