#pragma once

#ifdef TOOLS_ENABLED

#include "core/string/ustring.h"

class EDF6NativeMapContext3D;
class Node;

// The shipping editor FileDialog and opt-in native integration probes call
// the same source-owned scene writer. Its implementation stays in the native
// selection plugin: all existing fail-closed V3, source SHA and no-clobber
// guards apply identically to both entry points.
namespace EDF6NativeSourceOwnedSceneSave {
bool save(EDF6NativeMapContext3D *p_context, const String &p_bindings_path,
        const String &p_scene_path, String &r_error);
// Models, materials and textures under a node go to files of their own in `p_res_dir`.
bool save_parts(Node *p_node, const String &p_res_dir);
}

#endif // TOOLS_ENABLED
