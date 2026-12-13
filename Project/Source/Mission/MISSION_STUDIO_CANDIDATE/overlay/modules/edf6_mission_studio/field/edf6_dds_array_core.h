#pragma once

#include "core/io/image.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"
#include "scene/resources/image_texture.h"

namespace EDF6DdsArrayCore {

enum HeaderTransfer {
    HEADER_TRANSFER_LINEAR = 0,
    HEADER_TRANSFER_SRGB = 1,
};

// Exact audited EDF runtime DDS path does not force an SRGB view. Therefore
// explicit UNORM/SRGB DXGI identity is also the native SRV sampling transfer.
using NativeSamplingTransfer = HeaderTransfer;

struct ArrayInfo {
    int width = 0;
    int height = 0;
    int mip_count = 0;
    int array_size = 0;
    uint32_t dxgi_format = 0;
    Image::Format image_format = Image::FORMAT_DXT1;
    int block_bytes = 0;
    int per_layer_bytes = 0;
    int data_offset = 0;
    HeaderTransfer header_transfer = HEADER_TRANSFER_LINEAR;
    NativeSamplingTransfer native_sampling_transfer = HEADER_TRANSFER_LINEAR;
    bool valid = false;
    String error;
};

struct TextureResult {
    Ref<Texture2DArray> texture;
    // Exact derived Image layers used for the GPU upload. Keep the already
    // decoded BC bytes for source-owned scene persistence; headless Godot
    // cannot read them back from Texture2DArray during .tscn serialization.
    Vector<Ref<Image>> cpu_images;
    ArrayInfo info;
    // An incomplete but valid DDS mip chain cannot be passed to Godot Image,
    // which requires all levels down to 1x1. In that case only level 0 is
    // uploaded; native base-resolution BC blocks are preserved exactly.
    bool base_level_only = false;
    bool valid = false;
    String error;
};

ArrayInfo parse(const Vector<uint8_t> &p_data);
TextureResult decode_texture_array(const Vector<uint8_t> &p_data);

} // namespace EDF6DdsArrayCore
