@tool
extends RefCounted
## Editor-facing, explicit workflow for research materials with transient arrays.
## Only Node metadata and surface overrides are touched; never native MDB/MAP.

const BRIDGE = preload("res://addons/edf6_shader_preview/material_bridge.gd")
const META_KEY = "edf6_shader_preview_bindings"
const FOLIAGE_RESEARCH = "EDF6_FOLIAGE_ARRAY_RESEARCH"
const FOLIAGE_SHADER = "edf6_foliage_utility_experimental.gdshader"

static func updated_records(mesh_node: MeshInstance3D, surface: int, descriptor: Dictionary) -> Dictionary:
    # This object is used by EditorUndoRedo to preserve previous metadata.
    var previous: Variant = mesh_node.get_meta(META_KEY, {})
    var records: Dictionary = previous.duplicate(true) if previous is Dictionary else {}
    if surface == -1:
        records.clear()
    else:
        records.erase("-1")
    records[str(surface)] = descriptor.duplicate(true)
    return records

static func _collect(node: Node, scene_root: Node, bindings: Array) -> String:
    if node is MeshInstance3D and node.has_meta(META_KEY):
        var stored: Variant = node.get_meta(META_KEY)
        if not stored is Dictionary:
            return "Malformed metadata at " + str(scene_root.get_path_to(node))
        for key in stored.keys():
            var surface_str: String = str(key)
            if not surface_str.is_valid_int() or str(int(surface_str)) != surface_str:
                return "Invalid stored surface key " + surface_str
            if not stored[key] is Dictionary:
                return "Missing stored descriptor at " + str(scene_root.get_path_to(node))
            bindings.append({
                "node_path": str(scene_root.get_path_to(node)),
                "surface_index": int(surface_str),
                "descriptor": stored[key].duplicate(true)
            })
    for child in node.get_children():
        var error: String = _collect(child, scene_root, bindings)
        if not error.is_empty():
            return error
    return ""

static func collect_recorded_bindings(scene_root: Node) -> Dictionary:
    if scene_root == null:
        return {"ok": false, "error": "No open scene", "bindings": []}
    var bindings: Array = []
    var error: String = _collect(scene_root, scene_root, bindings)
    if not error.is_empty():
        return {"ok": false, "error": error, "bindings": []}
    if bindings.is_empty():
        return {"ok": false, "error": "No recorded material bindings", "bindings": []}
    var preflight: Dictionary = BRIDGE.prepare_scene_bindings(scene_root, bindings)
    if not preflight.get("ok", false):
        return {"ok": false, "error": preflight.get("error", "Invalid binding"), "bindings": []}
    return {"ok": true, "error": "", "bindings": bindings}

static func prepare_transient_foliage_detach(scene_root: Node) -> Dictionary:
    # Dry-run only: never remove unknown user materials. Caller stages returned
    # records in EditorUndoRedo before saving a clean PackedScene.
    var collected: Dictionary = collect_recorded_bindings(scene_root)
    if not collected.get("ok", false):
        return {"ok": false, "error": collected.get("error", "No records"), "staged": []}
    var staged: Array = []
    for row in collected["bindings"]:
        var descriptor: Dictionary = row["descriptor"]
        if str(descriptor.get("shader_name", "")) != FOLIAGE_RESEARCH:
            continue
        var mesh_node: MeshInstance3D = scene_root.get_node(NodePath(row["node_path"]))
        var surface: int = row["surface_index"]
        var current: Material = mesh_node.material_override if surface < 0 else mesh_node.get_surface_override_material(surface)
        if current == null:
            continue
        if not current is ShaderMaterial:
            return {"ok": false, "error": "Non-shader material at " + str(row["node_path"]), "staged": []}
        var typed: ShaderMaterial = current
        if typed.shader == null or typed.shader.resource_path.get_file() != FOLIAGE_SHADER:
            return {"ok": false, "error": "Foliage material changed externally at " + str(row["node_path"]), "staged": []}
        staged.append({"node": mesh_node, "surface": surface, "material": current})
    if staged.is_empty():
        return {"ok": false, "error": "No transient foliage array overrides to detach", "staged": []}
    return {"ok": true, "error": "", "staged": staged}
