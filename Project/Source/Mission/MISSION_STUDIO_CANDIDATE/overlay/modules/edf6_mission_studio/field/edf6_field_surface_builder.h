#pragma once

#include "core/math/vector2i.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"
#include "scene/resources/mesh.h"

#include "edf6_fmb_core.h"
#include "edf6_field_orientation.h"
#include "edf6_dds_array_core.h"

namespace EDF6FieldSurfaceBuilder {

static constexpr int MAX_SURFACES_PER_ARRAY_MESH = 128;

struct SurfaceLocation {
    int chunk = -1;
    int surface = -1;
};

struct GeometryResult {
    Vector<Ref<ArrayMesh>> meshes;
    Vector<SurfaceLocation> locations;
    bool valid = false;
    String error;
};

struct MaterialAttachResult {
    Vector<Ref<ShaderMaterial>> materials;
    bool valid = false;
    String error;
};

GeometryResult build_geometry(const Vector<EDF6FmbCore::DecodedLeaf> &p_leaves);

// Converts raw FMB source Orientation records through the exact canonical EDF6
// Orientation loader contract before building each Field ShaderMaterial.
MaterialAttachResult attach_materials(
        GeometryResult &r_geometry,
        const Vector<EDF6FmbCore::DecodedLeaf> &p_leaves,
        const EDF6FmbCore::FileInfo &p_file,
        const EDF6DdsArrayCore::TextureResult &p_color_array,
        const EDF6DdsArrayCore::TextureResult &p_normal_array);

} // namespace EDF6FieldSurfaceBuilder
