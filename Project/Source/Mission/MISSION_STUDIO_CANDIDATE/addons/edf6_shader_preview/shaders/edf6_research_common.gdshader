shader_type spatial;
// Research-grade EDF6-inspired GGX + fog preview; exact GPU compositor parity NOT established.
// Separate from the fast authoring shader; never alters native writer/compiler semantics.
render_mode blend_mix, depth_draw_opaque, cull_back;
uniform sampler2D u_albedo_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_normal_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D u_packed_tex : filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 u_diffuse = vec4(1.0);
uniform vec4 u_fog_color : source_color = vec4(0.10, 0.1159, 0.1294, 0.8);
uniform vec4 u_brightness_fog_color : source_color = vec4(0.06133, 0.07071, 0.092, 0.89804);
uniform vec3 u_ambient_color : source_color = vec3(0.2);
uniform vec3 u_specular_color : source_color = vec3(1.0);
uniform float u_fog_mul = 0.00007;
uniform float u_fog_add = -0.1;
uniform float u_fog_curve = 0.47153;
uniform float u_brightness_fog_mul = 0.00033333;
uniform float u_brightness_fog_add = -0.0333333;
uniform float u_brightness_fog_curve = 0.3;
uniform float u_normal_amount = 1.0;
uniform float u_metallic = 0.3;
uniform float u_roughness = 0.7;
uniform bool u_use_normal = true;
uniform bool u_use_packed = true;
varying vec3 v_world_position;
void vertex() {
    v_world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}
void fragment() {
    vec3 base = texture(u_albedo_tex, UV).rgb * u_diffuse.rgb;
    float m = u_metallic;
    float r = u_roughness;
    if (u_use_packed) {
        vec4 packed = texture(u_packed_tex, UV);
        m = clamp(packed.g * m, 0.0, 1.0);
        r = clamp(packed.r * r, 0.0, 1.0);
    }
    ALBEDO = base;
    METALLIC = m;
    ROUGHNESS = max(0.04, r);
    if (u_use_normal) {
        vec4 tex = texture(u_normal_tex, UV);
        float raw_x = tex.r * tex.a * 2.0 - 1.0;
        float raw_y = tex.g * 2.0 - 1.0;
        float z = sqrt(max(0.00001, 1.0-raw_x*raw_x-raw_y*raw_y));
        NORMAL_MAP = normalize(vec3(raw_x*u_normal_amount,raw_y*u_normal_amount,z)) * 0.5 + 0.5;
    }
    float d = distance(v_world_position, CAMERA_POSITION_WORLD);
    float bright = pow(clamp(d*u_brightness_fog_mul + u_brightness_fog_add, 0.0, 1.0), max(0.001, u_brightness_fog_curve)) * u_brightness_fog_color.a;
    float fog = pow(clamp(d*u_fog_mul + u_fog_add, 0.0, 1.0), max(0.001, u_fog_curve)) * u_fog_color.a;
    // FOG blends after lighting rather than changing ALBEDO before BRDF.
    // R1's compositing order is still native-capture pending, so this is opt-in.
    vec3 fogged = max(base, u_brightness_fog_color.rgb * bright);
    FOG = vec4(mix(fogged, u_fog_color.rgb, fog), fog);
    // Ambient is an approximation; the full native indirect-light G-buffer is unavailable.
    EMISSION = base * u_ambient_color * 0.16;
}
void light() {
    vec3 N = normalize(NORMAL);
    vec3 V = normalize(VIEW);
    vec3 L = normalize(LIGHT);
    float nv = clamp(dot(N,V), 0.0, 1.0);
    float nl = clamp(dot(N,L), 0.0, 1.0);
    if (nv > 0.0 && nl > 0.0) {
    vec3 H = normalize(V+L);
    float nh = clamp(dot(N,H), 0.0, 1.0);
    float vh = clamp(dot(V,H), 0.0, 1.0);
    float r = max(ROUGHNESS, 0.04);
    float a2 = r*r*r*r;
    float den = nh*nh*(a2-1.0)+1.0;
    float D = a2 / (3.141593*den*den + 0.000001);
    float k = 0.5*a2+0.000001;
    float gv = nv / (nv*(1.0-k)+k);
    float gl = nl / (nl*(1.0-k)+k);
    vec3 f0 = u_specular_color * (0.04 + 0.96*METALLIC);
    vec3 F = f0 + (vec3(1.0)-f0)*pow(1.0-vh,5.0);
    vec3 spec = F * (D*gv*gl / (4.0*nv*nl + 0.000001) * (3.141593*nl));
    DIFFUSE_LIGHT += ALBEDO * (1.0-METALLIC) * LIGHT_COLOR * nl * ATTENUATION;
    SPECULAR_LIGHT += spec * LIGHT_COLOR * ATTENUATION;
    }
}
