#pragma once

#include "core/io/image.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"

// NB-3.4: one layer of a block compressed DDS of a map RAB. Size, format and mip count are fixed;
// an ordinary picture is encoded to exactly the bytes the original layer takes.
namespace EDF6TextureEditCore {

struct Info {
	int width = 0;
	int height = 0;
	int mips = 1;
	int layers = 1;
	int offset = 0; // of layer 0
	int layer_bytes = 0;
	Image::Format format = Image::FORMAT_MAX;
	bool valid = false;
	String error;
	String describe() const;
};

Info parse(const Vector<uint8_t> &p_dds);
// The largest mip of a layer as RGBA8 (RGB8 for formats without alpha); null when it cannot be decoded.
Ref<Image> read_layer(const Vector<uint8_t> &p_dds, const Info &p_info, int p_layer);
// A picture without its own alpha keeps the alpha channel of `p_original` (gloss and masks live there).
Vector<uint8_t> encode(const Ref<Image> &p_picture, const Ref<Image> &p_original, const Info &p_info, String &r_error);
// `p_payload` as an Image of the same kind as `p_like` (with all mips or only the first).
Ref<Image> payload_image(const Vector<uint8_t> &p_payload, const Info &p_info, const Ref<Image> &p_like);

} // namespace EDF6TextureEditCore
