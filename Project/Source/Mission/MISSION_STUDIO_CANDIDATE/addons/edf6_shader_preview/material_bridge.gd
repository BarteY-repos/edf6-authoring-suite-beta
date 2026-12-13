@tool
extends RefCounted
## Read-only native-material scene adapter for an already-loaded Godot map/model scene.
## No native EDF6 serialization, no modification of shared Mesh resources.
## The current importer must supply exact native shader names and surface IDs.

const FACTORY = preload("res://addons/edf6_shader_preview/material_factory.gd")
const SIDECAR_SCHEMA = "EDF6_GODOT_MATERIAL_BINDINGS_V1"

static func save_bindings_sidecar(path: String, bindings: Array) -> Dictionary:
    # Opt-in, portable source-of-truth for research Texture2DArray materials.
    # Godot 4.6.3 cannot reliably serialize generated array image layers inside
    # PackedScene. Saving descriptors instead allows a safe manual rehydrate.
    if not (path.begins_with("res://") or path.begins_with("user://")) or path.get_extension().to_lower() != "json":
        return {"ok": false, "error": "Sidecar must be an owned res:// or user:// JSON path"}
    for i in range(bindings.size()):
        if not bindings[i] is Dictionary:
            return {"ok": false, "error": "Invalid binding at %d" % i}
        var row: Dictionary = bindings[i]
        if not row.get("descriptor", null) is Dictionary or not row.get("node_path", null) is String:
            return {"ok": false, "error": "Missing node_path or descriptor at %d" % i}
        if typeof(row.get("surface_index", -1)) != TYPE_INT:
            return {"ok": false, "error": "Noninteger surface_index at %d" % i}
    var payload: String = JSON.stringify({"schema": SIDECAR_SCHEMA, "bindings": bindings}, "  ") + "\n"
    var file: FileAccess = FileAccess.open(path, FileAccess.WRITE)
    if file == null:
        return {"ok": false, "error": "Cannot open sidecar for writing"}
    file.store_string(payload)
    file.flush()
    return {"ok": true, "count": bindings.size(), "path": path}

static func load_bindings_sidecar(scene_root: Node, path: String) -> Dictionary:
    var parsed: Dictionary = read_bindings_sidecar(path)
    if not parsed.get("ok", false):
        return {"ok": false, "error": parsed.get("error", "Invalid sidecar"), "applied": 0}
    return apply_scene_bindings(scene_root, parsed["bindings"])

static func read_bindings_sidecar(path: String) -> Dictionary:
    # Parses and normalizes without mutating the scene. Editor plugin stages
    # these rows into its UndoRedo transaction before applying them.
    if not (path.begins_with("res://") or path.begins_with("user://")) or path.get_extension().to_lower() != "json":
        return {"ok": false, "error": "Sidecar path invalid", "applied": 0}
    if not FileAccess.file_exists(path):
        return {"ok": false, "error": "Sidecar not found", "applied": 0}
    var file: FileAccess = FileAccess.open(path, FileAccess.READ)
    if file == null:
        return {"ok": false, "error": "Cannot read sidecar", "applied": 0}
    var payload: Variant = JSON.parse_string(file.get_as_text())
    if not payload is Dictionary or str(payload.get("schema", "")) != SIDECAR_SCHEMA:
        return {"ok": false, "error": "Unknown sidecar schema", "applied": 0}
    if not payload.get("bindings", null) is Array:
        return {"ok": false, "error": "Sidecar bindings must be a list", "applied": 0}
    var normalized: Array = []
    for i in range(payload["bindings"].size()):
        var value: Variant = payload["bindings"][i]
        if not value is Dictionary:
            return {"ok": false, "error": "Invalid JSON binding %d" % i, "applied": 0}
        var row: Dictionary = value.duplicate(true)
        if typeof(row.get("surface_index", -1)) == TYPE_FLOAT:
            var surface_number: float = float(row["surface_index"])
            if is_finite(surface_number) and surface_number == floor(surface_number) and abs(surface_number) <= 2147483647.0:
                row["surface_index"] = int(surface_number)
        if row.get("descriptor", null) is Dictionary:
            row["descriptor"] = FACTORY.normalize_json_descriptor_numbers(row["descriptor"])
        normalized.append(row)
    return {"ok": true, "bindings": normalized, "error": ""}

static func apply_scene_bindings(scene_root: Node, bindings: Array) -> Dictionary:
    var planned: Dictionary = prepare_scene_bindings(scene_root, bindings)
    if not planned.get("ok", false):
        return {"ok": false, "error": planned.get("error", "Preflight failed"), "applied": 0}
    for row in planned["staged"]:
        var mesh_node: MeshInstance3D = row["node"]
        var surface: int = row["surface"]
        var mat: ShaderMaterial = row["material"]
        if surface < 0:
            mesh_node.material_override = mat
        else:
            mesh_node.set_surface_override_material(surface, mat)
    return {"ok": true, "applied": planned["staged"].size(), "error": ""}

static func prepare_scene_bindings(scene_root: Node, bindings: Array) -> Dictionary:
    # Atomic all-or-nothing preflight: unknown families, invalid paths, missing
    # textures or surfaces do not leave a partially retextured scene.
    if scene_root == null:
        return {"ok": false, "error": "Scene root missing", "applied": 0}
    var staged: Array[Dictionary] = []
    var seen: Dictionary = {}
    for i in range(bindings.size()):
        if not bindings[i] is Dictionary:
            return {"ok": false, "error": "Binding %d must be an object" % i, "applied": 0}
        var binding: Dictionary = bindings[i]
        var path_string: String = str(binding.get("node_path", ""))
        if path_string.is_empty() or path_string.begins_with("/"):
            return {"ok": false, "error": "Binding %d requires relative node_path" % i, "applied": 0}
        var target: Node = scene_root.get_node_or_null(NodePath(path_string))
        if target == null or (target != scene_root and not scene_root.is_ancestor_of(target)):
            return {"ok": false, "error": "Node path escapes scene root: " + path_string, "applied": 0}
        if not target is MeshInstance3D:
            return {"ok": false, "error": "Missing MeshInstance3D at " + path_string, "applied": 0}
        var mesh_node: MeshInstance3D = target as MeshInstance3D
        var surface_value: Variant = binding.get("surface_index", -1)
        if typeof(surface_value) != TYPE_INT:
            return {"ok": false, "error": "surface_index must be an exact integer at " + path_string, "applied": 0}
        var surface: int = surface_value
        if surface < -1 or (surface >= 0 and (mesh_node.mesh == null or surface >= mesh_node.mesh.get_surface_count())):
            return {"ok": false, "error": "Invalid surface %d for %s" % [surface, path_string], "applied": 0}
        var node_id: int = mesh_node.get_instance_id()
        var node_key: String = str(node_id)
        var surfaces: Dictionary = seen.get(node_key, {})
        if surface >= 0 and surfaces.has(-1):
            return {"ok": false, "error": "Surface/global override conflict on " + path_string, "applied": 0}
        if surface == -1 and not surfaces.is_empty():
            return {"ok": false, "error": "Global/surface override conflict on " + path_string, "applied": 0}
        if surfaces.has(surface):
            return {"ok": false, "error": "Duplicate binding for node %d surface %d" % [node_id, surface], "applied": 0}
        surfaces[surface] = true
        seen[node_key] = surfaces
        var desc: Variant = binding.get("descriptor", null)
        if not desc is Dictionary:
            return {"ok": false, "error": "Binding %d missing descriptor" % i, "applied": 0}
        var mat: ShaderMaterial = FACTORY.create_from_descriptor(desc)
        if mat == null:
            return {"ok": false, "error": "Unsupported/invalid material at " + path_string, "applied": 0}
        staged.append({"node": mesh_node, "surface": surface, "material": mat})
    return {"ok": true, "staged": staged, "error": ""}
