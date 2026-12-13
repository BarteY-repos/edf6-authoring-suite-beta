#include "edf6_dds_array_core.h"

#include "core/error/error_macros.h"
#include <cstring>

namespace EDF6DdsArrayCore {

static constexpr uint32_t DDS_MAGIC = 0x20534444;
static constexpr int DDS_DX10_DATA_OFFSET = 148;
static constexpr int DDS_DATA_OFFSET = 128;
static constexpr uint32_t DXGI_BC1_UNORM = 71;
static constexpr uint32_t DXGI_BC1_UNORM_SRGB = 72;
static constexpr uint32_t DXGI_BC3_UNORM = 77;
static constexpr uint32_t DXGI_BC3_UNORM_SRGB = 78;
static constexpr uint32_t DXGI_BC5_UNORM = 83;
static constexpr uint32_t DXGI_BC7_UNORM = 98;
static constexpr uint32_t DXGI_BC7_UNORM_SRGB = 99;

static uint32_t _u32le(const Vector<uint8_t> &p, int o) {
    return (uint32_t)p[o] | ((uint32_t)p[o + 1] << 8) | ((uint32_t)p[o + 2] << 16) | ((uint32_t)p[o + 3] << 24);
}

static int _mip_level_size(int p_width, int p_height, int p_block_bytes) {
    const int bx = MAX(1, (p_width + 3) >> 2);
    const int by = MAX(1, (p_height + 3) >> 2);
    return bx * by * p_block_bytes;
}

static int _layer_size(int p_width, int p_height, int p_mips, int p_block_bytes) {
    int total = 0;
    int w = p_width;
    int h = p_height;
    for (int i = 0; i < p_mips; i++) {
        total += _mip_level_size(w, h, p_block_bytes);
        w = MAX(1, w >> 1);
        h = MAX(1, h >> 1);
    }
    return total;
}

static int _full_mip_count(int p_width, int p_height) {
    int count = 1;
    while (p_width > 1 || p_height > 1) {
        p_width = MAX(1, p_width >> 1);
        p_height = MAX(1, p_height >> 1);
        count++;
    }
    return count;
}

ArrayInfo parse(const Vector<uint8_t> &p_data) {
    ArrayInfo out;
    if (p_data.size() < DDS_DX10_DATA_OFFSET || _u32le(p_data, 0) != DDS_MAGIC || _u32le(p_data, 4) != 124) {
        out.error = "DDS payload is not a supported DX10 array header.";
        return out;
    }
    const bool dx10 = p_data[84] == 'D' && p_data[85] == 'X' && p_data[86] == '1' && p_data[87] == '0';
    // NW_HAIKYO602 stores its terrain normals as one plain DXT1 picture: an array of one layer.
    const bool dxt1 = p_data[84] == 'D' && p_data[85] == 'X' && p_data[86] == 'T' && p_data[87] == '1';
    const bool dxt5 = p_data[84] == 'D' && p_data[85] == 'X' && p_data[86] == 'T' && p_data[87] == '5';
    const uint32_t caps2 = _u32le(p_data, 112);
    if (!dx10 && !((dxt1 || dxt5) && caps2 == 0)) {
        out.error = "Field Terrain DDS is neither a DX10 array nor a plain DXT1/DXT5 picture.";
        return out;
    }
    out.height = (int)_u32le(p_data, 12);
    out.width = (int)_u32le(p_data, 16);
    const uint32_t raw_mip_count = _u32le(p_data, 28);
    if (raw_mip_count > 32) {
        out.error = "DDS DX10 array mip count is outside the supported range.";
        return out;
    }
    // The DDS mip-count flag is optional: zero means a single base level.
    // Validate before signed conversion so 0xffffffff cannot wrap to -1
    // and accidentally be accepted by MAX(1, ...).
    out.mip_count = raw_mip_count == 0 ? 1 : (int)raw_mip_count;
    out.dxgi_format = dx10 ? _u32le(p_data, 128) : (dxt1 ? DXGI_BC1_UNORM : DXGI_BC3_UNORM);
    const uint32_t resource_dimension = dx10 ? _u32le(p_data, 132) : 3;
    out.array_size = dx10 ? (int)_u32le(p_data, 140) : 1;
    out.data_offset = dx10 ? DDS_DX10_DATA_OFFSET : DDS_DATA_OFFSET;
    if (out.width <= 0 || out.height <= 0 || out.width > 32768 || out.height > 32768 || out.mip_count <= 0 || out.mip_count > 32 || resource_dimension != 3 || out.array_size <= 0 || out.array_size > 256) {
        out.error = "DDS DX10 array dimensions/resource metadata are invalid.";
        return out;
    }
    if (out.mip_count > _full_mip_count(out.width, out.height)) {
        out.error = "DDS DX10 array mip count exceeds the complete dimension-derived chain.";
        return out;
    }

    switch (out.dxgi_format) {
        case DXGI_BC1_UNORM:
            out.image_format = Image::FORMAT_DXT1; out.block_bytes = 8; out.header_transfer = HEADER_TRANSFER_LINEAR; break;
        case DXGI_BC1_UNORM_SRGB:
            out.image_format = Image::FORMAT_DXT1; out.block_bytes = 8; out.header_transfer = HEADER_TRANSFER_SRGB; break;
        case DXGI_BC3_UNORM:
            out.image_format = Image::FORMAT_DXT5; out.block_bytes = 16; out.header_transfer = HEADER_TRANSFER_LINEAR; break;
        case DXGI_BC3_UNORM_SRGB:
            out.image_format = Image::FORMAT_DXT5; out.block_bytes = 16; out.header_transfer = HEADER_TRANSFER_SRGB; break;
        case DXGI_BC5_UNORM:
            out.image_format = Image::FORMAT_RGTC_RG; out.block_bytes = 16; out.header_transfer = HEADER_TRANSFER_LINEAR; break;
        case DXGI_BC7_UNORM:
            out.image_format = Image::FORMAT_BPTC_RGBA; out.block_bytes = 16; out.header_transfer = HEADER_TRANSFER_LINEAR; break;
        case DXGI_BC7_UNORM_SRGB:
            out.image_format = Image::FORMAT_BPTC_RGBA; out.block_bytes = 16; out.header_transfer = HEADER_TRANSFER_SRGB; break;
        default:
            out.error = "Unsupported Field Terrain DDS DXGI format.";
            return out;
    }
    // Canonical EDF DDS memory loader uses forceSRGB=false and writes the same
    // post-selection DXGI format into the texture and SRV descriptors. Thus
    // the explicit DDS UNORM/SRGB identity is the native sampling transfer.
    out.native_sampling_transfer = out.header_transfer;
    out.per_layer_bytes = _layer_size(out.width, out.height, out.mip_count, out.block_bytes);
    const int64_t expected = (int64_t)out.data_offset + (int64_t)out.per_layer_bytes * out.array_size;
    if (expected != p_data.size()) {
        out.error = "DDS array payload size does not match its header.";
        return out;
    }
    out.valid = true;
    return out;
}

TextureResult decode_texture_array(const Vector<uint8_t> &p_data) {
    TextureResult out;
    out.info = parse(p_data);
    if (!out.info.valid) {
        out.error = out.info.error;
        return out;
    }
    // DDS allows an incomplete mip chain, but Godot Image::initialize_data
    // expects the FULL chain when use_mipmaps=true. Forwarding partial bytes
    // would silently pass our parser and then fail image creation. Use only
    // the unchanged highest-resolution BC blocks for this preview fallback;
    // do not fabricate lower-resolution texture data.
    out.base_level_only = out.info.mip_count > 1 &&
            out.info.mip_count < _full_mip_count(out.info.width, out.info.height);
    const int upload_layer_bytes = out.base_level_only ?
            _mip_level_size(out.info.width, out.info.height, out.info.block_bytes) : out.info.per_layer_bytes;
    if (out.base_level_only) {
        WARN_PRINT("Field DDS has a partial mip chain: preview preserves level 0 only (no generated lower mips).");
    }
    Vector<Ref<Image>> images;
    if (images.resize(out.info.array_size) != OK) {
        out.error = "DDS Texture2DArray layer-reference allocation failed.";
        return out;
    }
    for (int layer = 0; layer < out.info.array_size; layer++) {
        Vector<uint8_t> bytes;
        if (bytes.resize(upload_layer_bytes) != OK) {
            out.error = "DDS compressed layer allocation failed.";
            return out;
        }
        const int source_offset = out.info.data_offset + layer * out.info.per_layer_bytes;
        memcpy(bytes.ptrw(), p_data.ptr() + source_offset, upload_layer_bytes);
        Ref<Image> image = Image::create_from_data(out.info.width, out.info.height, out.info.mip_count > 1 && !out.base_level_only, out.info.image_format, bytes);
        if (image.is_null() || image->is_empty()) {
            out.error = "Godot rejected a decoded DDS array layer.";
            return out;
        }
        images.write[layer] = image;
    }
    out.texture.instantiate();
    const Error err = out.texture->create_from_images(images);
    if (err != OK) {
        out.texture.unref();
        out.error = "Texture2DArray::create_from_images failed.";
        return out;
    }
    out.cpu_images = images;
    out.valid = true;
    return out;
}

} // namespace EDF6DdsArrayCore
