#include "edf6_texture_edit_core.h"

#include <cstring>

namespace EDF6TextureEditCore {

static uint32_t _u32(const Vector<uint8_t> &p_data, int p_at) {
	uint32_t v;
	memcpy(&v, p_data.ptr() + p_at, 4);
	return v; // every platform of the editor is little endian
}

static int _block_bytes(Image::Format p_format) {
	return p_format == Image::FORMAT_DXT1 ? 8 : 16;
}

static int _level_bytes(const Info &p_info, int p_level) {
	const int w = MAX(1, (MAX(1, p_info.width >> p_level) + 3) / 4);
	const int h = MAX(1, (MAX(1, p_info.height >> p_level) + 3) / 4);
	return w * h * _block_bytes(p_info.format);
}

String Info::describe() const {
	return vformat("%d x %d, %s", width, height, Image::get_format_name(format));
}

Info parse(const Vector<uint8_t> &p_dds) {
	Info out;
	if (p_dds.size() < 128 || _u32(p_dds, 0) != 0x20534444 || _u32(p_dds, 4) != 124) {
		out.error = "not a DDS texture";
		return out;
	}
	out.height = _u32(p_dds, 12);
	out.width = _u32(p_dds, 16);
	out.mips = MAX(1, (int)_u32(p_dds, 28));
	out.offset = 128;
	const uint32_t kind = _u32(p_dds, 84);
	if (kind == 0x31545844) { // DXT1
		out.format = Image::FORMAT_DXT1;
	} else if (kind == 0x35545844) { // DXT5
		out.format = Image::FORMAT_DXT5;
	} else if (kind == 0x55354342 || kind == 0x32495441) { // BC5U, ATI2
		out.format = Image::FORMAT_RGTC_RG;
	} else if (kind == 0x30315844 && p_dds.size() >= 148) { // DX10
		const uint32_t dxgi = _u32(p_dds, 128);
		out.layers = _u32(p_dds, 140);
		out.offset = 148;
		if (_u32(p_dds, 132) != 3 || (_u32(p_dds, 136) & 4)) {
			out.error = "only 2D textures can be edited";
			return out;
		}
		out.format = dxgi == 71 || dxgi == 72 ? Image::FORMAT_DXT1 : dxgi == 77 || dxgi == 78 ? Image::FORMAT_DXT5 :
				dxgi == 83 ? Image::FORMAT_RGTC_RG : dxgi == 98 || dxgi == 99 ? Image::FORMAT_BPTC_RGBA : Image::FORMAT_MAX;
	}
	if (out.format == Image::FORMAT_MAX) {
		out.error = "textures of this format cannot be replaced";
		return out;
	}
	if (out.width < 4 || out.height < 4 || out.width > 16384 || out.height > 16384 || out.width % 4 || out.height % 4 ||
			out.mips > 16 || out.layers < 1 || out.layers > 256) {
		out.error = "unsupported texture size";
		return out;
	}
	for (int m = 0; m < out.mips; m++) {
		out.layer_bytes += _level_bytes(out, m);
	}
	if ((int64_t)out.offset + (int64_t)out.layer_bytes * out.layers != p_dds.size()) {
		out.error = "DDS size does not match its header";
		return out;
	}
	out.valid = true;
	return out;
}

Ref<Image> read_layer(const Vector<uint8_t> &p_dds, const Info &p_info, int p_layer) {
	if (!p_info.valid || p_layer < 0 || p_layer >= p_info.layers) {
		return Ref<Image>();
	}
	Vector<uint8_t> level;
	level.resize(_level_bytes(p_info, 0));
	memcpy(level.ptrw(), p_dds.ptr() + p_info.offset + (int64_t)p_layer * p_info.layer_bytes, level.size());
	Ref<Image> image = Image::create_from_data(p_info.width, p_info.height, false, p_info.format, level);
	if (image.is_null() || image->decompress() != OK) {
		return Ref<Image>();
	}
	image->convert(p_info.format == Image::FORMAT_RGTC_RG ? Image::FORMAT_RGB8 : Image::FORMAT_RGBA8);
	return image;
}

static uint16_t _rgb565(const uint8_t *p_c) {
	return ((p_c[0] * 31 + 127) / 255) << 11 | ((p_c[1] * 63 + 127) / 255) << 5 | ((p_c[2] * 31 + 127) / 255);
}

// Rewrites a BC1 block that has transparent texels in its three colour form; opaque blocks stay.
static void _cutout_block(const uint8_t *p_rgba, int p_width, int p_height, int p_x, int p_y, uint8_t *r_block) {
	const uint8_t *texel[16];
	const uint8_t *dark = nullptr;
	const uint8_t *light = nullptr;
	int dark_sum = 0, light_sum = 0;
	bool clear = false;
	for (int i = 0; i < 16; i++) {
		texel[i] = p_rgba + (MIN(p_y + i / 4, p_height - 1) * p_width + MIN(p_x + i % 4, p_width - 1)) * 4;
		if (texel[i][3] < 128) {
			clear = true;
			continue;
		}
		const int sum = texel[i][0] * 2 + texel[i][1] * 4 + texel[i][2];
		if (!dark || sum < dark_sum) {
			dark = texel[i];
			dark_sum = sum;
		}
		if (!light || sum > light_sum) {
			light = texel[i];
			light_sum = sum;
		}
	}
	if (!clear) {
		return;
	}
	static const uint8_t black[4] = { 0, 0, 0, 0 };
	dark = dark ? dark : black;
	light = light ? light : black;
	uint16_t a = _rgb565(dark), b = _rgb565(light);
	if (a > b) { // the first colour must not be the larger one in this form
		SWAP(a, b);
		SWAP(dark, light);
	}
	uint32_t bits = 0;
	for (int i = 0; i < 16; i++) {
		int best = 3;
		int error = INT32_MAX;
		for (int k = 0; texel[i][3] >= 128 && k < 3; k++) {
			int d = 0;
			for (int c = 0; c < 3; c++) {
				const int v = k == 0 ? dark[c] : k == 1 ? light[c] : (dark[c] + light[c]) / 2;
				d += (texel[i][c] - v) * (texel[i][c] - v);
			}
			if (d < error) {
				error = d;
				best = k;
			}
		}
		bits |= uint32_t(best) << (i * 2);
	}
	memcpy(r_block, &a, 2);
	memcpy(r_block + 2, &b, 2);
	memcpy(r_block + 4, &bits, 4);
}

Vector<uint8_t> encode(const Ref<Image> &p_picture, const Ref<Image> &p_original, const Info &p_info, String &r_error) {
	Vector<uint8_t> out;
	if (!p_info.valid || p_picture.is_null() || p_picture->is_empty() || p_original.is_null()) {
		r_error = "the picture cannot be read";
		return out;
	}
	Ref<Image> picture = p_picture->duplicate();
	if (picture->is_compressed() && picture->decompress() != OK) {
		r_error = "the picture cannot be read";
		return out;
	}
	picture->clear_mipmaps();
	const bool own_alpha = picture->detect_alpha() != Image::ALPHA_NONE;
	const bool alpha = p_info.format == Image::FORMAT_DXT5 || p_info.format == Image::FORMAT_BPTC_RGBA;
	// Leaves and fences: DXT1 blocks with one transparent entry.
	const bool cutout = p_info.format == Image::FORMAT_DXT1 && p_original->detect_alpha() != Image::ALPHA_NONE;
	picture->convert(Image::FORMAT_RGBA8);
	if (picture->get_width() != p_info.width || picture->get_height() != p_info.height) {
		// Colour must not be weighted by alpha: it often holds gloss, not coverage.
		picture->resize(p_info.width, p_info.height, Image::INTERPOLATE_LANCZOS);
	}
	if ((alpha || cutout) && !own_alpha && p_original->get_format() == Image::FORMAT_RGBA8) {
		Ref<Image> original = p_original;
		if (original->get_width() != p_info.width || original->get_height() != p_info.height) {
			original = p_original->duplicate();
			original->resize(p_info.width, p_info.height, Image::INTERPOLATE_BILINEAR);
		}
		Vector<uint8_t> data = picture->get_data();
		const Vector<uint8_t> kept = original->get_data();
		uint8_t *w = data.ptrw();
		for (int i = 3; i < data.size() && i < kept.size(); i += 4) {
			w[i] = kept[i];
		}
		picture = Image::create_from_data(p_info.width, p_info.height, false, Image::FORMAT_RGBA8, data);
	}
	Ref<Image> coverage;
	if (cutout) {
		coverage = picture->duplicate();
		if (p_info.mips > 1 && coverage->generate_mipmaps() != OK) {
			r_error = "the smaller versions of the picture could not be made";
			return out;
		}
	}
	if (p_info.format == Image::FORMAT_RGTC_RG) {
		picture->convert(Image::FORMAT_RG8);
	} else if (!alpha) {
		picture->convert(Image::FORMAT_RGB8);
	}
	if (p_info.mips > 1 && picture->generate_mipmaps() != OK) {
		r_error = "the smaller versions of the picture could not be made";
		return out;
	}
	const Image::UsedChannels channels = p_info.format == Image::FORMAT_RGTC_RG ? Image::USED_CHANNELS_RG : alpha ? Image::USED_CHANNELS_RGBA : Image::USED_CHANNELS_RGB;
	const Error error = picture->compress_from_channels(p_info.format == Image::FORMAT_BPTC_RGBA ? Image::COMPRESS_BPTC : Image::COMPRESS_S3TC, channels);
	if (error != OK || picture->get_format() != p_info.format) {
		r_error = "this build of the editor cannot encode " + Image::get_format_name(p_info.format);
		return out;
	}
	const Vector<uint8_t> data = picture->get_data();
	if (data.size() < p_info.layer_bytes) {
		r_error = "the encoded picture has the wrong size";
		return out;
	}
	out.resize(p_info.layer_bytes); // a DDS may stop before the 1x1 level
	memcpy(out.ptrw(), data.ptr(), out.size());
	if (cutout) {
		int at = 0;
		for (int m = 0; m < p_info.mips; m++) {
			const Ref<Image> level = m > 0 ? coverage->get_image_from_mipmap(m) : coverage;
			const int w = MAX(1, p_info.width >> m);
			const int h = MAX(1, p_info.height >> m);
			const Vector<uint8_t> texels = level->get_data();
			for (int y = 0; y < h; y += 4) {
				for (int x = 0; x < w; x += 4, at += 8) {
					_cutout_block(texels.ptr(), w, h, x, y, out.ptrw() + at);
				}
			}
		}
	}
	return out;
}

Ref<Image> payload_image(const Vector<uint8_t> &p_payload, const Info &p_info, const Ref<Image> &p_like) {
	if (!p_info.valid || p_like.is_null() || p_like->get_format() != p_info.format || p_payload.size() != p_info.layer_bytes ||
			p_like->get_width() != p_info.width || p_like->get_height() != p_info.height) {
		return Ref<Image>();
	}
	const int bytes = p_like->get_data().size();
	if (bytes > p_payload.size()) {
		return Ref<Image>();
	}
	Vector<uint8_t> data;
	data.resize(bytes);
	memcpy(data.ptrw(), p_payload.ptr(), bytes);
	return Image::create_from_data(p_info.width, p_info.height, p_like->has_mipmaps(), p_info.format, data);
}

} // namespace EDF6TextureEditCore
