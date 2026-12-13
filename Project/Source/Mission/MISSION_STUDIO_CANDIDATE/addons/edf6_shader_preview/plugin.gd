@tool
extends EditorPlugin

const FACTORY = preload("res://addons/edf6_shader_preview/material_factory.gd")
const BRIDGE = preload("res://addons/edf6_shader_preview/material_bridge.gd")
const WORKFLOW = preload("res://addons/edf6_shader_preview/material_workflow.gd")
var panel: VBoxContainer
var descriptor_path: LineEdit
var sidecar_path: LineEdit
var preset_menu: OptionButton
var surface_choice: SpinBox
var feedback: RichTextLabel

func _enter_tree() -> void:
    panel = VBoxContainer.new()
    panel.name = "EDF6 Materials"
    var heading := Label.new()
    heading.text = "EDF6 material preview"
    panel.add_child(heading)
    var hint := Label.new()
    hint.text = "Select one or more MeshInstance3D nodes."
    panel.add_child(hint)
    preset_menu = OptionButton.new()
    preset_menu.add_item("Common - rough surface")
    preset_menu.add_item("Common Clip - cutout")
    preset_menu.add_item("Common Light - emissive")
    preset_menu.add_item("Water - animated")
    preset_menu.add_item("Object Glass - transparent")
    preset_menu.add_item("FieldRender - approximation only (native: Map preview)")
    preset_menu.add_item("Foliage array - research only")
    preset_menu.add_item("Water depth + foam - research only")
    preset_menu.add_item("Water simple - research only")
    panel.add_child(preset_menu)
    preset_menu.item_selected.connect(_preset_selected)
    descriptor_path = LineEdit.new()
    descriptor_path.text = "res://addons/edf6_shader_preview/presets/common.json"
    descriptor_path.placeholder_text = "res://path/to/native-material.json"
    panel.add_child(descriptor_path)
    surface_choice = SpinBox.new()
    surface_choice.min_value = -1
    surface_choice.max_value = 128
    surface_choice.step = 1
    surface_choice.value = -1
    surface_choice.tooltip_text = "-1: entire mesh; 0..N: individual surface. Uses editor undo/redo."
    var surface_caption := Label.new()
    surface_caption.text = "Surface index (-1 = entire mesh)"
    panel.add_child(surface_caption)
    panel.add_child(surface_choice)
    var apply_button := Button.new()
    apply_button.text = "Apply EDF6 material to selection"
    panel.add_child(apply_button)
    apply_button.pressed.connect(_apply_material)
    var refresh_button := Button.new()
    refresh_button.text = "Refresh selected from descriptor"
    panel.add_child(refresh_button)
    refresh_button.pressed.connect(_apply_material)
    var persist_heading := Label.new()
    persist_heading.text = "Scene-safe research bindings (explicit sidecar)"
    panel.add_child(persist_heading)
    sidecar_path = LineEdit.new()
    sidecar_path.text = "res://edf6_preview_bindings.json"
    sidecar_path.tooltip_text = "Owned project-local JSON. Choose a new name if the file already exists."
    panel.add_child(sidecar_path)
    var export_button := Button.new()
    export_button.text = "1. Export scene bindings (new JSON only)"
    panel.add_child(export_button)
    export_button.pressed.connect(_export_sidecar)
    var prepare_button := Button.new()
    prepare_button.text = "2. Prepare foliage scene for Save (Ctrl+Z reversible)"
    panel.add_child(prepare_button)
    prepare_button.pressed.connect(_prepare_for_scene_save)
    var reapply_button := Button.new()
    reapply_button.text = "3. Reapply sidecar after reopening (Undo/Redo)"
    panel.add_child(reapply_button)
    reapply_button.pressed.connect(_reapply_sidecar)
    feedback = RichTextLabel.new()
    feedback.custom_minimum_size = Vector2(350, 135)
    feedback.bbcode_enabled = true
    feedback.text = "Research profiles are opt-in previews, not verified native shader variants.\nFor foliage Texture2DArray: export sidecar, prepare, SAVE SCENE, then reapply after reopening. No native MDB writes."
    panel.add_child(feedback)
    add_control_to_bottom_panel(panel, "EDF6 Preview")

func _exit_tree() -> void:
    if is_instance_valid(panel):
        remove_control_from_bottom_panel(panel)
        panel.queue_free()

func _preset_selected(index: int) -> void:
    var presets := ["common", "clip", "light", "water", "glass", "field",
                    "foliage_research", "water_depth_foam_research", "water_simple_research"]
    if index >= 0 and index < presets.size():
        descriptor_path.text = "res://addons/edf6_shader_preview/presets/" + presets[index] + ".json"
        if presets[index] == "field":
            feedback.text = "FieldRender preset here is an authoring approximation only. For source-bound native FieldRender/Mass/MaterialIDList/Texture2DArray preview, use Map > Preview Latest Built Map on a verified Workspace V1."

func _stage_surface_change(undo_redo: EditorUndoRedoManager, mesh_node: MeshInstance3D, surface: int, material: Material) -> void:
    if surface < 0:
        undo_redo.add_do_property(mesh_node, "material_override", material)
        undo_redo.add_undo_property(mesh_node, "material_override", mesh_node.material_override)
    else:
        undo_redo.add_do_method(mesh_node, "set_surface_override_material", surface, material)
        undo_redo.add_undo_method(mesh_node, "set_surface_override_material", surface, mesh_node.get_surface_override_material(surface))

func _stage_metadata_change(undo_redo: EditorUndoRedoManager, mesh_node: MeshInstance3D, updated: Dictionary) -> void:
    var had: bool = mesh_node.has_meta(WORKFLOW.META_KEY)
    var previous: Variant = mesh_node.get_meta(WORKFLOW.META_KEY, {})
    undo_redo.add_do_method(mesh_node, "set_meta", WORKFLOW.META_KEY, updated)
    if had:
        undo_redo.add_undo_method(mesh_node, "set_meta", WORKFLOW.META_KEY, previous)
    else:
        undo_redo.add_undo_method(mesh_node, "remove_meta", WORKFLOW.META_KEY)

func _export_sidecar() -> void:
    var scene_root: Node = get_editor_interface().get_edited_scene_root()
    var collected: Dictionary = WORKFLOW.collect_recorded_bindings(scene_root)
    if not collected.get("ok", false):
        feedback.text = "Export refused: " + str(collected.get("error", "Invalid scene"))
        return
    var path: String = sidecar_path.text.strip_edges()
    if FileAccess.file_exists(path):
        feedback.text = "Sidecar already exists; choose a NEW filename to preserve the previous revision."
        return
    var saved: Dictionary = BRIDGE.save_bindings_sidecar(path, collected["bindings"])
    feedback.text = "Saved %d scene bindings to %s. Next: Prepare, save the scene, reopen, Reapply." % [saved.get("count", 0), path] if saved.get("ok", false) else "Sidecar export failed: " + str(saved.get("error", "Unknown error"))

func _prepare_for_scene_save() -> void:
    var scene_root: Node = get_editor_interface().get_edited_scene_root()
    var collected: Dictionary = WORKFLOW.collect_recorded_bindings(scene_root)
    if not collected.get("ok", false):
        feedback.text = "Prepare refused: " + str(collected.get("error", "No material bindings"))
        return
    var parsed: Dictionary = BRIDGE.read_bindings_sidecar(sidecar_path.text.strip_edges())
    if not parsed.get("ok", false) or parsed.get("bindings", []) != collected["bindings"]:
        feedback.text = "Prepare refused: sidecar missing or STALE. Export matching NEW JSON before preparing."
        return
    var dry_run: Dictionary = WORKFLOW.prepare_transient_foliage_detach(scene_root)
    if not dry_run.get("ok", false):
        feedback.text = "Prepare refused: " + str(dry_run.get("error", "Invalid foliage state"))
        return
    var undo_redo: EditorUndoRedoManager = get_undo_redo()
    undo_redo.create_action("Prepare EDF6 foliage array scene for save")
    for row in dry_run["staged"]:
        _stage_surface_change(undo_redo, row["node"], row["surface"], null)
    undo_redo.commit_action()
    feedback.text = "Detached %d transient foliage arrays. SAVE SCENE NOW. Reopen and Reapply sidecar. Ctrl+Z restores before save." % dry_run["staged"].size()

func _reapply_sidecar() -> void:
    var scene_root: Node = get_editor_interface().get_edited_scene_root()
    var parsed: Dictionary = BRIDGE.read_bindings_sidecar(sidecar_path.text.strip_edges())
    if not parsed.get("ok", false):
        feedback.text = "Reapply refused: " + str(parsed.get("error", "Bad sidecar"))
        return
    var staged: Dictionary = BRIDGE.prepare_scene_bindings(scene_root, parsed["bindings"])
    if not staged.get("ok", false):
        feedback.text = "Nothing changed: " + str(staged.get("error", "Invalid scene or materials"))
        return
    if staged["staged"].is_empty():
        feedback.text = "Empty sidecar; nothing changed."
        return
    var undo_redo: EditorUndoRedoManager = get_undo_redo()
    var metadata_by_id: Dictionary = {}
    var nodes_by_id: Dictionary = {}
    for i in range(staged["staged"].size()):
        var row: Dictionary = staged["staged"][i]
        var mesh_node: MeshInstance3D = row["node"]
        var key: int = mesh_node.get_instance_id()
        if not metadata_by_id.has(key):
            var previous: Variant = mesh_node.get_meta(WORKFLOW.META_KEY, {})
            metadata_by_id[key] = previous.duplicate(true) if previous is Dictionary else {}
            nodes_by_id[key] = mesh_node
        var records: Dictionary = metadata_by_id[key]
        if int(row["surface"]) == -1:
            records.clear()
        else:
            records.erase("-1")
        records[str(row["surface"])] = parsed["bindings"][i]["descriptor"].duplicate(true)
        metadata_by_id[key] = records
    undo_redo.create_action("Reapply EDF6 material sidecar")
    for row in staged["staged"]:
        _stage_surface_change(undo_redo, row["node"], row["surface"], row["material"])
    for key in metadata_by_id:
        _stage_metadata_change(undo_redo, nodes_by_id[key], metadata_by_id[key])
    undo_redo.commit_action()
    feedback.text = "Reapplied %d preview surfaces with Undo/Redo. Generated arrays remain transient: export a NEW sidecar before the next save." % staged["staged"].size()

func _apply_material() -> void:
    var desc: Dictionary = FACTORY.load_descriptor(descriptor_path.text.strip_edges())
    if desc.is_empty():
        feedback.text = "Descriptor invalid or unavailable."
        return
    var mat: ShaderMaterial = FACTORY.create_from_descriptor(desc)
    if mat == null:
        feedback.text = "Failed to build material. Check Output panel."
        return
    var selection: EditorSelection = get_editor_interface().get_selection()
    var nodes: Array[Node] = selection.get_selected_nodes()
    var undo_redo: EditorUndoRedoManager = get_undo_redo()
    var surface_index: int = int(surface_choice.value)
    var targets: Array[MeshInstance3D] = []
    for node in nodes:
        if node is MeshInstance3D:
            var mesh_node := node as MeshInstance3D
            if surface_index >= 0 and (mesh_node.mesh == null or surface_index >= mesh_node.mesh.get_surface_count()):
                feedback.text = "Selected mesh does not have surface %d. Nothing changed." % surface_index
                return
            targets.append(mesh_node)
    if targets.is_empty():
        feedback.text = "No MeshInstance3D selected. Nothing changed."
        return
    undo_redo.create_action("Apply EDF6 shader preview")
    for mesh_node in targets:
        _stage_surface_change(undo_redo, mesh_node, surface_index, mat)
        _stage_metadata_change(undo_redo, mesh_node, WORKFLOW.updated_records(mesh_node, surface_index, desc))
    undo_redo.commit_action()
    var applied: int = targets.size()
    var native_name: String = str(desc.get("shader_name", ""))
    var warning: String = "Preview approximation; NOT native GPU parity." if FACTORY.is_preview_only(native_name) else "Fast Godot material: EDF6 channels, Godot lighting."
    feedback.text = "Applied to %d node(s), surface %d. Ctrl+Z to restore.\nNative shader: %s\n%s\nNative MDB/output files untouched." % [applied, surface_index, native_name, warning]
