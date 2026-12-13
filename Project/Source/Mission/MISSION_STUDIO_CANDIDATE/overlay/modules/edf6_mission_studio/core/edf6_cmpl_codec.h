#pragma once

#include "core/string/ustring.h"
#include "core/templates/vector.h"

namespace EDF6CmplCodec {

struct DecodeResult {
    Vector<uint8_t> data;
    bool valid = false;
    String error;
};

// Exact read-only decoder for the CMPL wrapper used by EDF6 FMB leaves.
DecodeResult decompress(const Vector<uint8_t> &p_payload);

} // namespace EDF6CmplCodec
