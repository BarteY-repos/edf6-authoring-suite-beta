#include "edf6_cmpl_codec.h"

#include <cstring>

namespace EDF6CmplCodec {

DecodeResult decompress(const Vector<uint8_t> &p_payload) {
    DecodeResult out;
    if (p_payload.size() < 8 || p_payload[0] != 'C' || p_payload[1] != 'M' || p_payload[2] != 'P' || p_payload[3] != 'L') {
        out.error = "Not a CMPL payload.";
        return out;
    }

    const uint32_t output_size = ((uint32_t)p_payload[4] << 24) | ((uint32_t)p_payload[5] << 16) | ((uint32_t)p_payload[6] << 8) | (uint32_t)p_payload[7];
    if (output_size == 0 || output_size > 0x40000000U) {
        out.error = "CMPL output size is zero or unreasonable.";
        return out;
    }

    Vector<uint8_t> ring;
    if (ring.resize(4096) != OK) {
        out.error = "CMPL sliding-window allocation failed.";
        return out;
    }
    uint8_t *ring_bytes = ring.ptrw();
    memset(ring_bytes, 0, 4096);
    uint32_t ring_pos = 0xFEE;
    if (out.data.resize((int)output_size) != OK) {
        out.error = "CMPL output allocation failed.";
        return out;
    }
    // The output and 4-KiB sliding window have fixed sizes until return.
    // Accessing their writable spans directly avoids per-byte Vector proxies
    // in the native Field/RAB hot decompression loops.
    uint8_t *output_bytes = out.data.ptrw();
    const uint8_t *source_bytes = p_payload.ptr();
    uint32_t out_pos = 0;
    uint32_t source_index = 8;
    uint32_t bit_buffer = 0;
    int bits_left = 0;

    while (source_index < (uint32_t)p_payload.size() && out_pos < output_size) {
        if (bits_left == 0) {
            bit_buffer = source_bytes[source_index++];
            bits_left = 8;
        }
        if ((bit_buffer & 1U) != 0) {
            if (source_index >= (uint32_t)p_payload.size()) {
                out.data.clear();
                out.error = "CMPL literal token is truncated.";
                return out;
            }
            const uint8_t value = source_bytes[source_index++];
            output_bytes[out_pos++] = value;
            ring_bytes[ring_pos] = value;
            ring_pos = (ring_pos + 1) & 0xFFF;
        } else {
            if (source_index + 1 >= (uint32_t)p_payload.size()) {
                out.data.clear();
                out.error = "CMPL copy token is truncated.";
                return out;
            }
            const uint32_t token = ((uint32_t)source_bytes[source_index] << 8) | (uint32_t)source_bytes[source_index + 1];
            source_index += 2;
            const uint32_t copy_length = (token & 0xF) + 3;
            uint32_t copy_pos = token >> 4;
            for (uint32_t i = 0; i < copy_length && out_pos < output_size; i++) {
                const uint8_t value = ring_bytes[copy_pos];
                copy_pos = (copy_pos + 1) & 0xFFF;
                output_bytes[out_pos++] = value;
                ring_bytes[ring_pos] = value;
                ring_pos = (ring_pos + 1) & 0xFFF;
            }
        }
        bit_buffer >>= 1;
        bits_left--;
    }

    if (out_pos != output_size) {
        out.data.clear();
        out.error = "CMPL stream ended before the declared output size.";
        return out;
    }
    out.valid = true;
    return out;
}

} // namespace EDF6CmplCodec
