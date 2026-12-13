#include "edf6_field_render_bridge.h"
#include "core/crypto/crypto_core.h"
#include "core/templates/hash_map.h"

#include "edf6_field_render_contract.h"

#include "core/io/image.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/shader.h"

#include <climits>
#include <cstring>

namespace EDF6FieldRenderBridge {

static uint32_t _u32le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void _fill(Vector<uint8_t> &r_bytes, uint8_t p_value) {
    if (!r_bytes.is_empty()) {
        memset(r_bytes.ptrw(), p_value, r_bytes.size());
    }
}

LocalSlotTransport build_local_slot_transport(const Vector<uint8_t> &p_mass_records, const Vector<uint8_t> &p_material_id_lists, const Vector2i &p_divisions) {
    LocalSlotTransport out;
    out.divisions = p_divisions;
    if (p_divisions.x <= 0 || p_divisions.y <= 0) {
        out.error = "FieldRender Mass divisions must be positive.";
        return out;
    }

    const int64_t mass_count = (int64_t)p_divisions.x * (int64_t)p_divisions.y;
    // Compare before multiplying by the Mass stride: arbitrary positive
    // int32 dimensions can overflow signed int64_t when scaled by 0x50.
    if (mass_count > p_mass_records.size() / EDF6FieldRenderContract::MASS_STRIDE_BYTES) {
        out.error = "Mass record buffer is smaller than divisions.x * divisions.y * 0x50.";
        return out;
    }
    if (p_material_id_lists.size() == 0 || (p_material_id_lists.size() % EDF6FieldRenderContract::MATERIAL_ID_LIST_STRIDE_BYTES) != 0) {
        out.error = "MaterialIDList buffer must contain whole 0x10-byte records.";
        return out;
    }

    const int material_list_count = p_material_id_lists.size() / EDF6FieldRenderContract::MATERIAL_ID_LIST_STRIDE_BYTES;
    out.id_width = p_divisions.x;
    out.id_height = p_divisions.y;
    out.weight_width = p_divisions.x * 2;
    out.weight_height = p_divisions.y * 2;

    const int id_bytes = out.id_width * out.id_height * 4;
    const int weight_bytes = out.weight_width * out.weight_height * 4;
    for (int layer = 0; layer < 3; layer++) {
        if (out.material_id_rgba[layer].resize(id_bytes) != OK || out.weight_rgba[layer].resize(weight_bytes) != OK) {
            out.error = "FieldRender local-slot ID/weight buffer allocation failed.";
            return out;
        }
        _fill(out.material_id_rgba[layer], 0xff);
        _fill(out.weight_rgba[layer], 0);
    }

    const uint8_t *mass_ptr = p_mass_records.ptr();
    const uint8_t *list_ptr = p_material_id_lists.ptr();
    for (int64_t mass_index = 0; mass_index < mass_count; mass_index++) {
        const int cell_x = (int)(mass_index % p_divisions.x);
        const int cell_z = (int)(mass_index / p_divisions.x);
        const uint8_t *mass = mass_ptr + mass_index * EDF6FieldRenderContract::MASS_STRIDE_BYTES;
        const uint32_t list_index = _u32le(mass);
        if (list_index >= (uint32_t)material_list_count) {
            out.error = "Mass record references a MaterialIDList index outside the supplied buffer.";
            return out;
        }
        const uint8_t *ids = list_ptr + list_index * EDF6FieldRenderContract::MATERIAL_ID_LIST_STRIDE_BYTES;
        const int id_pixel = (cell_z * out.id_width + cell_x) * 4;
        for (int slot = 0; slot < EDF6FieldRenderContract::MAX_LOCAL_MATERIAL_SLOTS; slot++) {
            const int group = slot / 4;
            const int channel = slot & 3;
            out.material_id_rgba[group].write[id_pixel + channel] = ids[slot];
        }

        for (int corner = 0; corner < 4; corner++) {
            const int corner_x = (corner == 1 || corner == 3) ? 1 : 0;
            const int corner_z = corner >= 2 ? 1 : 0;
            const int pixel_x = cell_x * 2 + corner_x;
            const int pixel_z = cell_z * 2 + corner_z;
            const int weight_pixel = (pixel_z * out.weight_width + pixel_x) * 4;
            const uint8_t *weights = mass + 0x10 + corner * 0x10;
            for (int slot = 0; slot < EDF6FieldRenderContract::MAX_LOCAL_MATERIAL_SLOTS; slot++) {
                const int group = slot / 4;
                const int channel = slot & 3;
                out.weight_rgba[group].write[weight_pixel + channel] = weights[slot];
            }
        }
    }

    out.valid = true;
    return out;
}

static String _f(real_t p_v) {
    return String::num_real((double)p_v);
}

static String _v4(const Vector4 &p_v) {
    return "vec4(" + _f(p_v.x) + "," + _f(p_v.y) + "," + _f(p_v.z) + "," + _f(p_v.w) + ")";
}

static String _orientation_fn(int p_index, const OrientationRows &p_o) {
    String s;
    const String n = String::num_int64(p_index);
    s += "vec4 field_o" + n + "_r0(){return " + _v4(p_o.row0) + ";}\n";
    s += "vec4 field_o" + n + "_r1(){return " + _v4(p_o.row1) + ";}\n";
    s += "vec4 field_o" + n + "_r2(){return " + _v4(p_o.row2) + ";}\n";
    return s;
}

static String _sample_color_expr(int p_orientation, int p_row_u, int p_row_v, int p_slice) {
    const String o = String::num_int64(p_orientation);
    const String su = String::num_int64(p_row_u);
    const String sv = String::num_int64(p_row_v);
    const String slice = String::num_int64(p_slice);
    return "texture(field_color_array,vec3(field_uv(field_local_pos,field_o" + o + "_r" + su + "(),field_o" + o + "_r" + sv + "())," + slice + ")).rgb";
}

static String _sample_normal_expr(int p_orientation, int p_row_u, int p_row_v, int p_slice) {
    const String o = String::num_int64(p_orientation);
    const String su = String::num_int64(p_row_u);
    const String sv = String::num_int64(p_row_v);
    const String slice = String::num_int64(p_slice);
    return "field_projected_normal(field_decode_normal(texture(field_normal_array,vec3(field_uv(field_local_pos,field_o" + o + "_r" + su + "(),field_o" + o + "_r" + sv + "())," + slice + "))),field_o" + o + "_r" + su + "().xyz,field_o" + o + "_r" + sv + "().xyz,geom_n)";
}

static bool _valid_orientation(const Vector<OrientationRows> &p_orientations, int p_index) {
    return p_index >= 0 && p_index < p_orientations.size();
}

static String _material_fn(int p_index, const MaterialSpec &m, int p_normal_path_variant) {
    const String i = String::num_int64(p_index);
    const String corr = _f(m.correction);
    String s = "\nvoid field_material_" + i + "(vec3 geom_n,out vec3 c,out vec3 n){\n";
    const int co0 = m.color_orientation[0];
    const int mo0 = m.multiplier_orientation[0];

    if (m.paint_mode == 0) {
        const String base = _sample_color_expr(co0, 0, 1, m.color_slice[0]);
        const String mult = _sample_color_expr(mo0, 0, 1, m.multiplier_slice[0]);
        s += "c=(" + base + ")*(" + mult + ");\n";
        if (p_normal_path_variant == EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
            s += "n=normalize(geom_n);\n";
        } else {
            s += "n=" + _sample_normal_expr(co0, 0, 1, m.normal_slice[0]) + ";\n";
        }
    } else if (m.paint_mode == 1) {
        s += "vec3 N=normalize(geom_n);\n";
        s += "float rw0=pow(max(abs(dot(N,field_o" + String::num_int64(co0) + "_r0().xyz)),1e-5)," + corr + ");\n";
        s += "float rw2=pow(max(abs(dot(N,field_o" + String::num_int64(co0) + "_r2().xyz)),1e-5)," + corr + ");\n";
        s += "float rws=rw0+rw2; float w0=rw0/rws; float w2=rw2/rws;\n";
        const String c_a2 = "(" + _sample_color_expr(co0, 0, 1, m.color_slice[0]) + ")*(" + _sample_color_expr(mo0, 0, 1, m.multiplier_slice[0]) + ")";
        const String c_a0 = "(" + _sample_color_expr(co0, 2, 1, m.color_slice[0]) + ")*(" + _sample_color_expr(mo0, 2, 1, m.multiplier_slice[0]) + ")";
        s += "c=w2*(" + c_a2 + ")+w0*(" + c_a0 + ");\n";
        if (p_normal_path_variant == EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
            s += "n=N;\n";
        } else {
            const String n_a2 = _sample_normal_expr(co0, 0, 1, m.normal_slice[0]);
            const String n_a0 = _sample_normal_expr(co0, 2, 1, m.normal_slice[0]);
            // Keep the per-material blend unnormalized: EDF6 normalizes only
            // after combining the Mass slot contributions.
            s += "n=w2*(" + n_a2 + ")+w0*(" + n_a0 + ");\n";
        }
    } else {
        const int co1 = m.color_orientation[1];
        const int co2 = m.color_orientation[2];
        const int mo1 = m.multiplier_orientation[1];
        const int mo2 = m.multiplier_orientation[2];
        const String o0 = String::num_int64(co0);
        s += "vec3 N=normalize(geom_n);\n";
        s += "float rw0=pow(max(abs(dot(N,field_o" + o0 + "_r0().xyz)),1e-5)," + corr + ");\n";
        s += "float rw1=pow(max(abs(dot(N,field_o" + o0 + "_r1().xyz)),1e-5)," + corr + ");\n";
        s += "float rw2=pow(max(abs(dot(N,field_o" + o0 + "_r2().xyz)),1e-5)," + corr + ");\n";
        s += "float rws=rw0+rw1+rw2; float w0=rw0/rws; float w1=rw1/rws; float w2=rw2/rws;\n";
        const String c0 = "(" + _sample_color_expr(co0, 2, 1, m.color_slice[0]) + ")*(" + _sample_color_expr(mo0, 2, 1, m.multiplier_slice[0]) + ")";
        const String c2 = "(" + _sample_color_expr(co0, 0, 1, m.color_slice[0]) + ")*(" + _sample_color_expr(mo0, 0, 1, m.multiplier_slice[0]) + ")";
        const String c1p = "(" + _sample_color_expr(co1, 0, 2, m.color_slice[1]) + ")*(" + _sample_color_expr(mo1, 0, 2, m.multiplier_slice[1]) + ")";
        const String c1n = "(" + _sample_color_expr(co2, 0, 2, m.color_slice[2]) + ")*(" + _sample_color_expr(mo2, 0, 2, m.multiplier_slice[2]) + ")";
        s += "bool top=dot(N,field_o" + o0 + "_r1().xyz)>0.0;\n";
        s += "vec3 c1=top?(" + c1p + "):(" + c1n + ");\n";
        s += "c=w0*(" + c0 + ")+w1*c1+w2*(" + c2 + ");\n";
        if (p_normal_path_variant == EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
            s += "n=N;\n";
        } else {
            const String n0 = _sample_normal_expr(co0, 2, 1, m.normal_slice[0]);
            const String n2 = _sample_normal_expr(co0, 0, 1, m.normal_slice[0]);
            const String n1p = _sample_normal_expr(co1, 0, 2, m.normal_slice[1]);
            const String n1n = _sample_normal_expr(co2, 0, 2, m.normal_slice[2]);
            s += "vec3 n1=top?(" + n1p + "):(" + n1n + ");\n";
            s += "n=w0*(" + n0 + ")+w1*n1+w2*(" + n2 + ");\n";
        }
    }
    s += "}\n";
    return s;
}

ShaderBuildResult build_shader_source(const Vector<MaterialSpec> &p_materials, const Vector<OrientationRows> &p_orientations, int p_normal_path_variant, ColorTransferMode p_color_transfer) {
    ShaderBuildResult out;
    if (p_materials.is_empty() || p_orientations.is_empty()) {
        out.error = "FieldRender shader requires at least one material and one orientation.";
        return out;
    }
    if (p_materials.size() > 255) {
        out.error = "FieldRender MaterialIDList uses uint8 IDs with 0xFF reserved as sentinel; at most 255 table rows can be addressed.";
        return out;
    }
    if (p_normal_path_variant < EDF6FieldRenderContract::NORMAL_PATH_SAMPLED || p_normal_path_variant > EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
        out.error = "FieldRender normal-path variant must be 0, 1 or 2.";
        return out;
    }
    if (p_color_transfer != COLOR_TRANSFER_LINEAR && p_color_transfer != COLOR_TRANSFER_SRGB) {
        out.error = "FieldRender color transfer must be explicitly resolved as LINEAR or SRGB; UNKNOWN is fail-closed.";
        return out;
    }
    for (int i = 0; i < p_materials.size(); i++) {
        const MaterialSpec &m = p_materials[i];
        if (m.paint_mode < 0 || m.paint_mode > 2) {
            out.error = "FieldRender material paint mode must be 0, 1 or 2.";
            return out;
        }
        const int used_pairs = m.paint_mode == 2 ? 3 : 1;
        for (int pair = 0; pair < used_pairs; pair++) {
            if (!_valid_orientation(p_orientations, m.color_orientation[pair]) || !_valid_orientation(p_orientations, m.multiplier_orientation[pair])) {
                out.error = "FieldRender material references an orientation outside the supplied orientation table.";
                return out;
            }
            // Geometry-only normal path never samples the normal array.
            // Native source records may leave that unused index as -1.
            // Keep strict validation when the shader actually samples it.
            if (m.color_slice[pair] < 0 || m.multiplier_slice[pair] < 0 ||
                    (p_normal_path_variant != EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY && m.normal_slice[pair] < 0)) {
                out.error = "FieldRender material contains a negative required texture-array slice index.";
                return out;
            }
        }
    }

    String s = "shader_type spatial;\nrender_mode cull_back, depth_draw_opaque, diffuse_lambert;\n\n";
    if (p_color_transfer == COLOR_TRANSFER_SRGB) {
        s += "uniform sampler2DArray field_color_array : source_color, filter_linear_mipmap, repeat_enable;\n";
    } else {
        s += "uniform sampler2DArray field_color_array : filter_linear_mipmap, repeat_enable;\n";
    }

    if (p_normal_path_variant != EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
        s += "uniform sampler2DArray field_normal_array : filter_linear_mipmap, repeat_enable;\n";
    }

    s += R"SHADER(uniform sampler2D field_material_ids0 : filter_nearest, repeat_disable;
uniform sampler2D field_material_ids1 : filter_nearest, repeat_disable;
uniform sampler2D field_material_ids2 : filter_nearest, repeat_disable;
uniform sampler2D field_weights0 : filter_nearest, repeat_disable;
uniform sampler2D field_weights1 : filter_nearest, repeat_disable;
uniform sampler2D field_weights2 : filter_nearest, repeat_disable;
uniform vec2 field_mass_size=vec2(1.0);
uniform ivec2 field_mass_divisions=ivec2(1);
uniform vec2 field_mass_origin=vec2(0.0);
// Opt-in diagnostic only: 0=lit EDF6 bridge, 1=emissive albedo,
// 2=emissive local normal encoded as RGB.  Does not change the default path.
// Emissive modes still pass through Godot tone mapping/exposure.
uniform int field_preview_diagnostic_mode=0;
// The real EDF6 DXBC SAMPLE writes r3.xyz from t1.xywz: sampled r3.z is
// texture alpha, NOT blue. The historical R4 R*B summary overlooked the
// resource swizzle. Native R*A is the default; setting false is a legacy
// R*B comparison for Windows diagnostics only.
uniform bool field_normal_x_use_alpha=true;

varying vec3 field_local_pos;
varying vec3 field_geometry_normal;

void vertex(){field_local_pos=VERTEX;field_geometry_normal=NORMAL;}

ivec2 field_mass_cell(vec3 p){
    vec2 q=(p.xz-field_mass_origin)/field_mass_size;
    ivec2 c=ivec2(trunc(q));
    return clamp(c,ivec2(0),field_mass_divisions-ivec2(1));
}
vec2 field_mass_frac(vec3 p){
    vec2 q=(p.xz-field_mass_origin)/field_mass_size;
    // Keep parity with the original native-DXBC-based FieldRender contract:
    // HLSL frac(q) is q-floor(q), even for negative coordinates. Cell lookup
    // above independently truncates toward zero. The later third-party
    // reconstruction uses q-trunc(q); do not silently replace this contract.
    return fract(q);
}
vec4 field_id_group(int g,ivec2 cell){
    if(g==0)return texelFetch(field_material_ids0,cell,0);
    if(g==1)return texelFetch(field_material_ids1,cell,0);
    return texelFetch(field_material_ids2,cell,0);
}
vec4 field_weight_group(int g,ivec2 p){
    if(g==0)return texelFetch(field_weights0,p,0);
    if(g==1)return texelFetch(field_weights1,p,0);
    return texelFetch(field_weights2,p,0);
}
int field_local_id(int slot,ivec2 cell){
    vec4 v=field_id_group(slot/4,cell);
    return int(round(v[slot%4]*255.0));
}
float field_local_weight(int slot,ivec2 cell,vec2 f){
    int g=slot/4; int ch=slot%4; ivec2 b=cell*2;
    vec4 w00=field_weight_group(g,b);
    vec4 w10=field_weight_group(g,b+ivec2(1,0));
    vec4 w01=field_weight_group(g,b+ivec2(0,1));
    vec4 w11=field_weight_group(g,b+ivec2(1,1));
    vec4 w=mix(mix(w00,w10,f.x),mix(w01,w11,f.x),f.y);
    return w[ch];
}
vec2 field_uv(vec3 p,vec4 u,vec4 v){vec4 hp=vec4(p,1.0);return vec2(dot(hp,u),dot(hp,v));}
vec3 field_decode_normal(vec4 t){
    float packed_x = field_normal_x_use_alpha ? t.a : t.b;
    float nx=2.0*(t.r*packed_x-0.5);
    float ny=-2.0*(t.g-0.5);
    float nz=sqrt(max(1.0-nx*nx-ny*ny,1e-5));
    return vec3(nx,ny,nz);
}
vec3 field_projected_normal(vec3 tn,vec3 U,vec3 V,vec3 geom_n){
    vec3 N=normalize(geom_n);
    vec3 Tx=normalize(U-N*(0.98000002*dot(U,N)));
    vec3 Ty=-normalize(V-N*(0.98000002*dot(V,N)));
    return normalize(tn.x*Tx+tn.y*Ty+tn.z*N);
}
)SHADER";

    for (int i = 0; i < p_orientations.size(); i++) {
        s += _orientation_fn(i, p_orientations[i]);
    }
    for (int i = 0; i < p_materials.size(); i++) {
        s += _material_fn(i, p_materials[i], p_normal_path_variant);
    }

    s += "\nvoid field_eval_material(int id,vec3 geom_n,out vec3 c,out vec3 n){\n";
    s += "c=vec3(0.0);n=normalize(geom_n);\n";
    for (int i = 0; i < p_materials.size(); i++) {
        const String ii = String::num_int64(i);
        s += "if(id==" + ii + "){field_material_" + ii + "(geom_n,c,n);return;}\n";
    }
    s += "}\n";

    s += "\nvoid fragment(){\n";
    s += "ivec2 cell=field_mass_cell(field_local_pos); vec2 f=field_mass_frac(field_local_pos);\n";
    s += "vec3 geom_n=normalize(field_geometry_normal); vec3 color_sum=vec3(0.0); vec3 normal_sum=vec3(0.0); float total_weight=0.0;\n";
    s += "for(int slot=0;slot<12;slot++){int id=field_local_id(slot,cell);float mw=field_local_weight(slot,cell,f);if(id!=255&&mw>0.0){vec3 mc;vec3 mn;field_eval_material(id,geom_n,mc,mn);color_sum+=mw*mc;normal_sum+=mw*mn;total_weight+=mw;}}\n";
    s += "vec3 field_albedo=color_sum/(total_weight+1e-7);\n";
    // Native MAP_FIELD_RENDER writes G-buffer metallic/roughness/specular as
    // constants for every one of the 315 primary pixel shaders. Preserve the
    // material semantics explicitly instead of inheriting Godot defaults.
    s += "METALLIC=0.0; ROUGHNESS=0.980133057; SPECULAR=0.0;\n";
    if (p_normal_path_variant == EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY) {
        s += "vec3 local_n=geom_n;\n";
    } else {
        // Native Field falls back to the geometry normal when every slot's
        // normal contribution is exactly zero; adding epsilon alone would
        // incorrectly force an upward normal in that case.
        s += "vec3 sampled_n=all(equal(normal_sum,vec3(0.0)))?geom_n:normalize(normal_sum+vec3(0.0,1e-5,0.0));\n";
        if (p_normal_path_variant == EDF6FieldRenderContract::NORMAL_PATH_DISTANCE_TO_GEOMETRY) {
            // R14 primary native PS: axis3=1 factor is unbounded; the
            // reconstructed terrain.hlsl uses saturate, a real discrepancy.
            s += "float nf=(abs(VERTEX.z)-100.0)/100.0; vec3 local_n=sampled_n+nf*(geom_n-sampled_n);\n";
        } else {
            s += "vec3 local_n=sampled_n;\n";
        }
    }
    // Native axis3=1 intentionally has no final renormalization before the
    // world transform. Do not insert one here. Godot's lighting pipeline may
    // normalize its incoming NORMAL internally; the bridge itself does not.
    s += "NORMAL=mat3(VIEW_MATRIX)*(MODEL_NORMAL_MATRIX*local_n);\n";
    s += "if(field_preview_diagnostic_mode==1){ALBEDO=vec3(0.0);EMISSION=field_albedo;}\n";
    s += "else if(field_preview_diagnostic_mode==2){ALBEDO=vec3(0.0);EMISSION=normalize(local_n)*0.5+vec3(0.5);}\n";
    s += "else{ALBEDO=field_albedo;}\n";
    s += "}\n";

    out.source = s;
    out.requires_normal_array = p_normal_path_variant != EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY;
    out.valid = true;
    return out;
}


static Ref<ImageTexture> _rgba8_texture(int p_width, int p_height, const Vector<uint8_t> &p_bytes) {
    if (p_width <= 0 || p_height <= 0) {
        return Ref<ImageTexture>();
    }
    const int64_t pixel_count = (int64_t)p_width * p_height;
    if (pixel_count > INT_MAX / 4 || p_bytes.size() != pixel_count * 4) {
        return Ref<ImageTexture>();
    }
    // Most cells of a Field carry the same few layers (often empty ones): equal ones are shared.
    static HashMap<String, ObjectID> known;
    unsigned char digest[32] = {};
    String key;
    if (CryptoCore::sha256(p_bytes.ptr(), p_bytes.size(), digest) == OK) {
        key = vformat("%dx%d:", p_width, p_height) + String::hex_encode_buffer(digest, 32);
        if (known.has(key)) {
            const Ref<ImageTexture> live = Ref<ImageTexture>(ObjectDB::get_instance<ImageTexture>(known[key]));
            if (live.is_valid()) {
                return live;
            }
        }
    }
    Ref<Image> image = Image::create_from_data(p_width, p_height, false, Image::FORMAT_RGBA8, p_bytes);
    if (image.is_null() || image->is_empty()) {
        return Ref<ImageTexture>();
    }
    Ref<ImageTexture> texture;
    texture.instantiate();
    texture->set_image(image);
    if (!key.is_empty()) {
        known[key] = texture->get_instance_id();
    }
    return texture;
}

MaterialBuildResult build_shader_material(const LocalSlotTransport &p_transport, const ShaderBuildResult &p_shader, const Ref<Texture2DArray> &p_color_array, const Ref<Texture2DArray> &p_normal_array, const Vector2 &p_mass_size, const Vector2 &p_mass_origin, const Ref<Shader> &p_shared_shader) {
    MaterialBuildResult out;
    if (!p_transport.valid) {
        out.error = "Cannot build FieldRender material from an invalid local-slot transport: " + p_transport.error;
        return out;
    }
    if (!p_shader.valid || p_shader.source.is_empty()) {
        out.error = "Cannot build FieldRender material from an invalid shader source.";
        return out;
    }
    if (p_color_array.is_null()) {
        out.error = "FieldRender color Texture2DArray is required.";
        return out;
    }
    if (p_shader.requires_normal_array && p_normal_array.is_null()) {
        out.error = "FieldRender sampled-normal variants require a normal Texture2DArray.";
        return out;
    }
    if (p_mass_size.x == 0.0 || p_mass_size.y == 0.0) {
        out.error = "FieldRender mass_size components must be non-zero.";
        return out;
    }

    if (out.id_textures.resize(3) != OK || out.weight_textures.resize(3) != OK) {
        out.error = "FieldRender local-slot texture-reference allocation failed.";
        return out;
    }
    for (int layer = 0; layer < 3; layer++) {
        out.id_textures.write[layer] = _rgba8_texture(p_transport.id_width, p_transport.id_height, p_transport.material_id_rgba[layer]);
        out.weight_textures.write[layer] = _rgba8_texture(p_transport.weight_width, p_transport.weight_height, p_transport.weight_rgba[layer]);
        if (out.id_textures[layer].is_null() || out.weight_textures[layer].is_null()) {
            out.error = "Failed to create FieldRender local-slot ID/weight ImageTexture layer.";
            return out;
        }
    }

    Ref<Shader> shader = p_shared_shader;
    if (shader.is_null()) {
        shader.instantiate();
        shader->set_code(p_shader.source);
    }

    Ref<ShaderMaterial> material;
    material.instantiate();
    material->set_shader(shader);
    material->set_shader_parameter(StringName("field_color_array"), p_color_array);
    if (p_shader.requires_normal_array) {
        material->set_shader_parameter(StringName("field_normal_array"), p_normal_array);
    }
    for (int layer = 0; layer < 3; layer++) {
        const String id_name = "field_material_ids" + String::num_int64(layer);
        const String weight_name = "field_weights" + String::num_int64(layer);
        material->set_shader_parameter(StringName(id_name), out.id_textures[layer]);
        material->set_shader_parameter(StringName(weight_name), out.weight_textures[layer]);
    }
    material->set_shader_parameter(StringName("field_mass_size"), p_mass_size);
    material->set_shader_parameter(StringName("field_mass_divisions"), p_transport.divisions);
    material->set_shader_parameter(StringName("field_mass_origin"), p_mass_origin);

    out.material = material;
    out.valid = true;
    return out;
}

bool update_shader_material(const Ref<ShaderMaterial> &p_material, const LocalSlotTransport &p_transport) {
    if (p_material.is_null() || !p_transport.valid) {
        return false;
    }
    for (int layer = 0; layer < 3; layer++) {
        const Ref<Image> ids = Image::create_from_data(p_transport.id_width, p_transport.id_height, false, Image::FORMAT_RGBA8, p_transport.material_id_rgba[layer]);
        const Ref<Image> weights = Image::create_from_data(p_transport.weight_width, p_transport.weight_height, false, Image::FORMAT_RGBA8, p_transport.weight_rgba[layer]);
        if (ids.is_null() || ids->is_empty() || weights.is_null() || weights->is_empty()) {
            return false;
        }
        // New textures: the loaded ones are shared with other leaves.
        p_material->set_shader_parameter(StringName("field_material_ids" + itos(layer)), ImageTexture::create_from_image(ids));
        p_material->set_shader_parameter(StringName("field_weights" + itos(layer)), ImageTexture::create_from_image(weights));
    }
    return true;
}

} // namespace EDF6FieldRenderBridge
