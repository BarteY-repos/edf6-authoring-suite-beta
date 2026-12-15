#include "edf6_sound_core.h"

#include "core/math/math_funcs.h"

#include <cstring>

namespace EDF6Sound {

static const int BAND = 128;
static const int HALF = BAND / 2;
static const uint8_t CODE_BITS[16] = { 0, 2, 3, 3, 4, 4, 4, 4, 5, 6, 7, 8, 9, 10, 11, 12 };
// Resolution of a band whose noise level lies this far above it.
static const uint8_t RESOLUTION[66] = {
	14, 14, 14, 14, 14, 14, 13, 13, 13, 13, 13, 13, 12, 12, 12, 12, 12, 12, 11, 11, 11, 11, 11, 11, 10, 10, 10, 10, 10, 10, 10, 9,
	9, 9, 9, 9, 9, 8, 8, 8, 8, 8, 8, 7, 6, 6, 5, 4, 4, 4, 3, 3, 3, 2, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1
};
// The overlap window, measured from decoded recordings; w[i]^2 + w[127-i]^2 = 1.
static const float WINDOW[BAND] = {
	0.000690606f, 0.001976218f, 0.003673847f, 0.005724295f, 0.008096749f, 0.0107732f, 0.01374254f, 0.01699796f,
	0.02053534f, 0.02435289f, 0.02845047f, 0.03282905f, 0.03749054f, 0.04243781f, 0.04767434f, 0.05320427f,
	0.05903207f, 0.06516291f, 0.07160204f, 0.07835521f, 0.0854285f, 0.09282803f, 0.10056f, 0.1086309f,
	0.1170479f, 0.125817f, 0.1349439f, 0.1444369f, 0.1542999f, 0.164539f, 0.1751609f, 0.1861689f,
	0.1975689f, 0.2093629f, 0.2215548f, 0.2341449f, 0.2471359f, 0.2605259f, 0.2743129f, 0.2884929f,
	0.3030619f, 0.3180119f, 0.3333328f, 0.3490149f, 0.3650439f, 0.3814028f, 0.3980728f, 0.4150338f,
	0.4322598f, 0.4497246f, 0.4673996f, 0.4852506f, 0.5032446f, 0.5213436f, 0.5395086f, 0.5576976f,
	0.5758686f, 0.5939775f, 0.6119805f, 0.6298304f, 0.6474853f, 0.6648994f, 0.6820305f, 0.6988375f,
	0.7152797f, 0.7313227f, 0.7469316f, 0.7620763f, 0.7767314f, 0.7908725f, 0.8044805f, 0.8175413f,
	0.8300433f, 0.8419794f, 0.8533464f, 0.8641433f, 0.8743743f, 0.8840453f, 0.8931662f, 0.9017482f,
	0.9098052f, 0.9173532f, 0.9244082f, 0.9309893f, 0.9371163f, 0.9428082f, 0.9480861f, 0.9529702f,
	0.9574812f, 0.9616402f, 0.9654662f, 0.9689803f, 0.9722013f, 0.9751473f, 0.9778373f, 0.9802883f,
	0.9825173f, 0.9845392f, 0.9863702f, 0.9880233f, 0.9895133f, 0.9908523f, 0.9920523f, 0.9931252f,
	0.9940812f, 0.9949302f, 0.9956813f, 0.9963432f, 0.9969252f, 0.9974322f, 0.9978741f, 0.9982552f,
	0.9985831f, 0.998862f, 0.999098f, 0.999296f, 0.9994599f, 0.9995939f, 0.999702f, 0.999788f,
	0.999855f, 0.9999051f, 0.9999411f, 0.9999661f, 0.9999831f, 0.9999921f, 0.999997f, 0.9999991f
};

static uint32_t be16(const uint8_t *p) {
	return (uint32_t(p[0]) << 8) | p[1];
}

static uint32_t be32(const uint8_t *p) {
	return (be16(p) << 16) | be16(p + 2);
}

struct Tables {
	float step[16]; // value of one quantisation step
	float scale[64]; // of a band's scale factor
	float ratio[128]; // of two bands by the difference of their scale factors; [63] is 1
	int8_t value[8][16]; // short codes
	uint8_t bits[8][16];
	float pre_re[HALF], pre_im[HALF], post_re[HALF], post_im[HALF], fft_re[HALF / 2], fft_im[HALF / 2];
	uint8_t reversed[HALF];

	Tables() {
		for (int r = 0; r < 16; r++) {
			step[r] = r == 0 ? 0.0f : r < 8 ? 2.0f / (2 * r + 1) : 2.0f / ((1 << (r - 3)) - 1);
		}
		for (int i = 0; i < 64; i++) {
			scale[i] = float(Math::sqrt(128.0) * Math::pow(2.0, 53.0 / 128.0 * (i - 63)));
		}
		for (int i = 0; i < 128; i++) {
			ratio[i] = i == 0 ? 0.0f : float(Math::pow(2.0, 53.0 / 128.0 * (i - 63)));
		}
		memset(value, 0, sizeof(value));
		memset(bits, 0, sizeof(bits));
		// Values go 0, 1, -1, 2, -2...; the first ones have a code one bit shorter.
		for (int r = 1; r < 8; r++) {
			const int width = CODE_BITS[r], values = 2 * r + 1, shorter = (1 << width) - values;
			int at = 0;
			for (int k = 0; k < values; k++) {
				for (int repeat = k < shorter ? 2 : 1; repeat > 0; repeat--, at++) {
					value[r][at] = int8_t((k + 1) / 2 * (k % 2 ? 1 : -1));
					bits[r][at] = uint8_t(k < shorter ? width - 1 : width);
				}
			}
		}
		for (int i = 0; i < HALF; i++) {
			const double pre = -Math::PI * (4 * i + 1) / (4.0 * BAND), post = -Math::PI * i / BAND;
			pre_re[i] = float(Math::cos(pre));
			pre_im[i] = float(Math::sin(pre));
			post_re[i] = float(Math::cos(post));
			post_im[i] = float(Math::sin(post));
			reversed[i] = 0;
			for (int b = 0; b < 6; b++) {
				reversed[i] |= uint8_t(((i >> b) & 1) << (5 - b));
			}
		}
		for (int i = 0; i < HALF / 2; i++) {
			fft_re[i] = float(Math::cos(-Math::TAU * i / HALF));
			fft_im[i] = float(Math::sin(-Math::TAU * i / HALF));
		}
	}

	// DCT-IV of 128 values through a complex FFT of 64.
	void dct(const float *p_in, float *r_out) const {
		float re[HALF], im[HALF];
		for (int i = 0; i < HALF; i++) {
			const float a = p_in[2 * i], b = p_in[BAND - 1 - 2 * i];
			re[reversed[i]] = a * pre_re[i] - b * pre_im[i];
			im[reversed[i]] = a * pre_im[i] + b * pre_re[i];
		}
		for (int half = 1; half < HALF; half *= 2) {
			const int stride = HALF / (2 * half);
			for (int start = 0; start < HALF; start += 2 * half) {
				for (int i = 0; i < half; i++) {
					const int a = start + i, b = a + half;
					const float wr = fft_re[i * stride], wi = fft_im[i * stride];
					const float x = re[b] * wr - im[b] * wi, y = re[b] * wi + im[b] * wr;
					re[b] = re[a] - x;
					im[b] = im[a] - y;
					re[a] += x;
					im[a] += y;
				}
			}
		}
		for (int i = 0; i < HALF; i++) {
			r_out[2 * i] = re[i] * post_re[i] - im[i] * post_im[i];
			r_out[BAND - 1 - 2 * i] = -(re[i] * post_im[i] + im[i] * post_re[i]);
		}
	}
};

// Past the end it gives zeros: the last short code of a block may be read that far.
struct BitReader {
	const uint8_t *data;
	uint32_t bytes;
	uint32_t at = 0;

	uint32_t peek(int p_bits) const {
		const uint32_t byte = at >> 3;
		uint32_t v = 0;
		for (uint32_t i = 0; i < 4; i++) {
			v = (v << 8) | (byte + i < bytes ? data[byte + i] : 0);
		}
		return (v << (at & 7)) >> (32 - p_bits);
	}
	uint32_t get(int p_bits) {
		const uint32_t v = peek(p_bits);
		at += p_bits;
		return v;
	}
};

struct Channel {
	int scale[BAND];
	int high[BAND];
	int resolution[BAND];
	int silent[BAND];
	int heard[BAND];
	int silent_count;
	int heard_count;
	float bands[8][BAND];
	float previous[BAND];
};

bool decode_hca(const Vector<uint8_t> &p_data, Pcm &r_pcm, String &r_error) {
	static const Tables T;
	const uint8_t *d = p_data.ptr();
	const uint64_t size = p_data.size();
	auto tag = [&](uint32_t p_at, const char *p_name) {
		for (int i = 0; i < 4; i++) {
			if ((d[p_at + i] & 0x7F) != uint8_t(p_name[i])) {
				return false;
			}
		}
		return true;
	};
	auto damaged = [&]() {
		r_error = "The recording is damaged.";
		return false;
	};
	if (size < 8 || !tag(0, "HCA\0")) {
		r_error = "This is not a recording the editor knows.";
		return false;
	}
	const uint32_t version = be16(d + 4), header = be16(d + 6);
	if (version != 0x200 && version != 0x300) {
		r_error = "Recordings of version " + itos(version >> 8) + " are not supported.";
		return false;
	}
	if (header > size) {
		return damaged();
	}
	uint32_t channels = 0, rate = 0, blocks = 0, delay = 0, padding = 0, block_size = 0;
	int min_resolution = 0, max_resolution = 0, total = 0, base = 0, stereo = 0, group = 0, joint = 0;
	bool loop = false;
	uint32_t loop_from = 0, loop_to = 0, loop_delay = 0, loop_padding = 0;
	for (uint32_t at = 8; at + 16 <= header;) {
		if (tag(at, "fmt\0")) {
			channels = d[at + 4];
			rate = be32(d + at + 4) & 0xFFFFFF;
			blocks = be32(d + at + 8);
			delay = be16(d + at + 12);
			padding = be16(d + at + 14);
			at += 16;
		} else if (tag(at, "comp")) {
			block_size = be16(d + at + 4);
			min_resolution = d[at + 6];
			max_resolution = d[at + 7];
			total = d[at + 10];
			base = d[at + 11];
			stereo = d[at + 12];
			group = d[at + 13];
			joint = d[at + 14];
			at += 16;
		} else if (tag(at, "loop")) {
			loop = true;
			loop_from = be32(d + at + 4);
			loop_to = be32(d + at + 8);
			loop_delay = be16(d + at + 12);
			loop_padding = be16(d + at + 14);
			at += 16;
		} else if (tag(at, "ciph")) {
			if (be16(d + at + 4) != 0) {
				r_error = "This recording is encrypted.";
				return false;
			}
			at += 6;
		} else if (tag(at, "rva\0")) {
			at += 8;
		} else {
			break; // a comment or padding, always last
		}
	}
	if (channels < 1 || channels > 2 || rate < 1000 || rate > 192000 || block_size < 8 || blocks == 0 || max_resolution > 15 || min_resolution > max_resolution ||
			base < 1 || base > total || total > BAND || header + uint64_t(blocks) * block_size > size) {
		return damaged();
	}
	if (stereo || joint) {
		r_error = "Recordings with joint stereo are not supported.";
		return false;
	}
	const int groups = group ? (total - base + group - 1) / group : 0;
	const uint64_t whole = uint64_t(blocks) * 8 * BAND;
	if (base + groups > BAND || uint64_t(delay) + padding >= whole || whole * channels > 0x10000000) {
		return damaged();
	}

	Vector<float> all;
	all.resize(whole * channels);
	float *out = all.ptrw();
	Vector<Channel> store;
	store.resize(channels);
	Channel *channel = store.ptrw();
	memset(channel, 0, sizeof(Channel) * channels);
	uint32_t random = 1;
	for (uint32_t b = 0; b < blocks; b++) {
		BitReader bits{ d + header + uint64_t(b) * block_size, block_size - 2 }; // the last two bytes are a checksum
		if (bits.get(16) != 0xFFFF) {
			return damaged();
		}
		const int noise = int(bits.get(9)) << 8;
		const int level = noise - int(bits.get(7));
		for (uint32_t c = 0; c < channels; c++) {
			Channel &ch = channel[c];
			const int count = base + (version == 0x300 ? groups : 0);
			int raw[BAND] = {};
			const int width = bits.get(3);
			if (width >= 6) {
				for (int i = 0; i < count; i++) {
					raw[i] = bits.get(6);
				}
			} else if (width > 0) {
				const int escape = (1 << width) - 1;
				int v = bits.get(6);
				raw[0] = v;
				for (int i = 1; i < count; i++) {
					const int delta = bits.get(width);
					v = delta == escape ? int(bits.get(6)) : v + delta - (escape >> 1);
					if (v < 0 || v > 63) {
						return damaged();
					}
					raw[i] = v;
				}
			}
			for (int g = 0; g < groups; g++) {
				ch.high[g] = version == 0x300 ? raw[base + g] : int(bits.get(6));
			}
			ch.silent_count = ch.heard_count = 0;
			for (int i = 0; i < base; i++) {
				ch.scale[i] = raw[i];
				ch.resolution[i] = 0;
				if (raw[i] == 0) {
					continue;
				}
				const int above = ((level + i) >> 8) + 1 - ((5 * raw[i]) >> 1);
				ch.resolution[i] = CLAMP(above < 0 ? 15 : above < 66 ? int(RESOLUTION[above]) : 0, min_resolution, max_resolution);
				if (ch.resolution[i] == 0) {
					ch.silent[ch.silent_count++] = i;
				} else {
					ch.heard[ch.heard_count++] = i;
				}
			}
		}
		for (int s = 0; s < 8; s++) {
			for (uint32_t c = 0; c < channels; c++) {
				Channel &ch = channel[c];
				memset(ch.bands[s], 0, sizeof(ch.bands[s]));
				for (int i = 0; i < base; i++) {
					const int r = ch.resolution[i];
					if (r == 0) {
						continue;
					}
					const int width = CODE_BITS[r];
					const uint32_t code = bits.peek(width);
					int v;
					if (r < 8) {
						v = T.value[r][code];
						bits.at += T.bits[r][code];
					} else {
						v = int(code >> 1) * (code & 1 ? -1 : 1);
						bits.at += v ? width : width - 1;
					}
					ch.bands[s][i] = v * T.step[r] * T.scale[ch.scale[i]];
				}
			}
		}
		for (int s = 0; s < 8; s++) {
			for (uint32_t c = 0; c < channels; c++) {
				Channel &ch = channel[c];
				float *x = ch.bands[s];
				// Bands too quiet to be stored are filled from a stored one.
				if (ch.heard_count) {
					for (int k = 0; k < ch.silent_count; k++) {
						random = random * 0x343FD + 0x269EC3;
						const int i = ch.silent[k];
						const int j = ch.heard[ch.heard_count - 1 - int(((random & 0x7FFF) * uint32_t(ch.heard_count)) >> 15)];
						x[i] = x[j] * T.ratio[MAX(ch.scale[i] - ch.scale[j] + 62, 0)];
					}
				}
				// High bands are a mirrored copy of the low ones.
				if (groups) {
					int high = base, low = base - 1;
					const int falling = version == 0x300 ? groups >> 1 : groups;
					for (int g = 0; g < groups; g++) {
						for (int i = 0; i < group && high < total && low >= 0; i++, high++) {
							x[high] = x[low] * T.ratio[MAX(ch.high[g] - ch.scale[low] + 63, 0)];
							low -= g < falling ? 1 : 0;
						}
					}
					x[high - 1] = 0.0f;
				}
				float y[BAND];
				T.dct(x, y);
				float *o = out + (uint64_t(b) * 8 + s) * BAND * channels + c;
				for (int i = 0; i < HALF; i++) {
					o[i * channels] = -0.125f * (WINDOW[i] * y[HALF + i] - WINDOW[BAND - 1 - i] * ch.previous[HALF - 1 - i]);
					o[(HALF + i) * channels] = 0.125f * (WINDOW[HALF + i] * y[BAND - 1 - i] + WINDOW[HALF - 1 - i] * ch.previous[i]);
				}
				memcpy(ch.previous, y, sizeof(y));
			}
		}
	}
	r_pcm = Pcm();
	r_pcm.channels = channels;
	r_pcm.rate = rate;
	r_pcm.samples = all.slice(int64_t(delay) * channels, int64_t(whole - padding) * channels);
	if (loop && loop_from <= loop_to && loop_to < blocks) {
		r_pcm.loop_begin = MAX(int64_t(loop_from) * 8 * BAND + loop_delay - delay, int64_t(0));
		r_pcm.loop_end = MIN((int64_t(loop_to) + 1) * 8 * BAND - loop_padding - delay, r_pcm.frames());
		if (r_pcm.loop_end - r_pcm.loop_begin < 2) {
			r_pcm.loop_begin = r_pcm.loop_end = -1;
		}
	}
	return true;
}

} // namespace EDF6Sound
