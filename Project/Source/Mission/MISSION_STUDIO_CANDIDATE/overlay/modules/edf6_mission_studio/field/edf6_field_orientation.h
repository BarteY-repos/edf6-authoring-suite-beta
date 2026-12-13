#pragma once

#include "core/string/ustring.h"
#include "core/templates/vector.h"

#include "edf6_field_render_bridge.h"
#include "edf6_fmb_core.h"

namespace EDF6FieldOrientation {

struct BuildResult {
    Vector<EDF6FieldRenderBridge::OrientationRows> rows;
    bool valid = false;
    String error;
};

// Exact translation of the canonical EDF6 FieldRender source-Orientation
// loader (EDF.dll SHA-256 0d509239...d0916, loop 0x18010D150).
// Source record: Euler XYZ degrees, Scale XYZ, Offset XY.
BuildResult build_gpu_rows(const Vector<EDF6FmbCore::SourceOrientation> &p_source);

} // namespace EDF6FieldOrientation
