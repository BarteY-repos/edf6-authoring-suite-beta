#pragma once

#include "core/string/ustring.h"
#include "core/variant/array.h"
#include "core/variant/dictionary.h"

class EDF6MapProject3D;
class EDF6MapObject3D;

// NAT-09.4: projection from ordinary Node3D transforms to the existing K8
// JSON patch format. The binary MAC writer stays in native_mac_transform_patch.py.
namespace EDF6NativeSceneTransformExport {
bool write_k8_patch(EDF6MapProject3D *p_root, const String &p_new_json_path, String &r_error);
// NAT-13.6: a scene-side single Duplicate/Delete intent for the already
// existing bounded compiled MAPB/MAPO structural builders. JSON only.
bool write_structural_action(EDF6MapProject3D *p_root, const String &p_new_json_path, String &r_error);
// NAT-12.3: emit the already supported NAT-12.2 source-bound material JSON
// from an existing imported ShaderMaterial. The binary writer stays in Python.
struct CopyEdits {
    int moved = 0;
    int hidden = 0;
    int added = 0;
    Dictionary placement_indices; // scene path -> final MAPB placement, including duplicates
    Array foreign; // models of other maps: rows of edf6-native-foreign-intents-v1
};
// Everything Build Map Copy can write, from one scene: moved placements and deleted ones (K8 patch; a
// deleted placement keeps its record and goes far below the map, because other native tables name
// placements by index) and copies (duplicate intents, written only when there are any).
bool write_copy_edits(EDF6MapProject3D *p_root, const String &p_k8_json_path, const String &p_duplicates_json_path,
        CopyEdits &r_edits, String &r_error);
bool write_material_scalar_action(EDF6MapProject3D *p_root, EDF6MapObject3D *p_selected,
        const String &p_parameter, const String &p_new_json_path, String &r_error);
// NAT-12.5: source-only HD/LOD texture intent, never a second DDS/RAB writer.
bool write_dds_pair_action(EDF6MapProject3D *p_root, EDF6MapObject3D *p_selected,
        const String &p_slot, const String &p_hd_file, const String &p_lod_file,
        const String &p_new_json_path, String &r_error);
}
