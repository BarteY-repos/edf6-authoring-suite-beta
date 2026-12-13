@tool
extends RefCounted
## Material-only adapter. No modification of MDB data, compilers, map writers or game files.
## Native MDB records must be normalized by an existing importer into the JSON schema.

const BASE = "res://addons/edf6_shader_preview/shaders/"
const PROFILES = {
    "snd_BRDF_Map_Common": "edf6_common.gdshader",
    "snd_BRDF_Map_Common_Clip": "edf6_common_clip.gdshader",
    "snd_BRDF_Map_Common_Light": "edf6_common_light.gdshader",
    "snd_BRDF_Map_Water": "edf6_water.gdshader",
    # Research-only aliases; never guessed from native MDB shader_name.
    "EDF6_FOLIAGE_ARRAY_RESEARCH": "edf6_foliage_utility_experimental.gdshader",
    "EDF6_WATER_DEPTH_FOAM_RESEARCH": "edf6_water_depth_foam_experimental.gdshader",
    "EDF6_WATER_SIMPLE_RESEARCH": "edf6_water_simple_experimental.gdshader",
    "snd_BRDF_Map_Build_Basic": "edf6_build_basic_nc_preview.gdshader",
    "snd_BRDF_Map_Build_Basic_NC": "edf6_build_basic_nc_preview.gdshader",
    "snd_Map_Build_NoOcc": "edf6_actual_building_limited_preview.gdshader",
    "snd_Map_Build_Basic_NC": "edf6_actual_building_limited_preview.gdshader",
    "snd_Map_Build_Basic": "edf6_actual_building_limited_preview.gdshader",
    "snd_Map_Build_Simple_Clip": "edf6_native_cutout_limited_preview.gdshader",
    "snd_Map_Object_NoAO_Clip": "edf6_native_cutout_limited_preview.gdshader",
    "snd_Map_Simple_Clip": "edf6_native_cutout_limited_preview.gdshader",
    "snd_BRDF_Map_LOD_CC": "edf6_lod_cc_preview.gdshader",
    "snd_FarMap_Simple": "edf6_farmap_preview.gdshader",
    "snd_BRDF_Map_Build_Para_NC": "edf6_parallax_preview.gdshader",
    "snd_BRDF_Map_Build_DirtScroll": "edf6_dirt_scroll_preview.gdshader",
    "snd_BRDF_Map_Signboard_Pattern": "edf6_signboard_preview.gdshader",
    "snd_BRDF_Map_Build_Window": "edf6_build_window_preview.gdshader",
    "snd_Map_Build_Window": "edf6_glass_preview.gdshader",
    "snd_Map_Object_Glass": "edf6_glass_preview.gdshader",
    "snd_Map_Build_Simple": "edf6_legacy_build_simple.gdshader",
    "snd_Map_Build_Simple_Alpha": "edf6_legacy_build_simple_alpha.gdshader",
    "snd_Map_Field_Basic": "edf6_legacy_field_basic.gdshader",
    "snd_Map_Object_NoAO": "edf6_legacy_object_noao.gdshader",
    "snd_Map_Object_NoAO_Dirt": "edf6_noao_dirt_limited_preview.gdshader",
    "snd_Map_Tree": "edf6_tree_cutout_limited_preview.gdshader",
    "snd_Map_Object_NoAO_Light": "edf6_legacy_object_noao_light.gdshader",
    "snd_Map_Object_NoCCAO": "edf6_legacy_object_noccao.gdshader",
    "EDF6_FIELD_PREVIEW": "edf6_field_preview.gdshader",
    "EDF6_COMMON_RESEARCH_PREVIEW": "edf6_research_common.gdshader"
}
const PREVIEW_ONLY = [
    "snd_BRDF_Map_Build_Window", "snd_Map_Build_Window", "snd_Map_Object_Glass",
    "snd_BRDF_Map_Build_Basic", "snd_BRDF_Map_Build_Basic_NC", "snd_BRDF_Map_LOD_CC", "snd_FarMap_Simple",
    "snd_BRDF_Map_Build_Para_NC", "snd_BRDF_Map_Build_DirtScroll",
    "snd_BRDF_Map_Signboard_Pattern", "EDF6_FIELD_PREVIEW",
    "EDF6_COMMON_RESEARCH_PREVIEW", "snd_BRDF_Map_Water",
    "EDF6_FOLIAGE_ARRAY_RESEARCH", "EDF6_WATER_DEPTH_FOAM_RESEARCH",
    "EDF6_WATER_SIMPLE_RESEARCH",
    "snd_Map_Build_Simple", "snd_Map_Build_Simple_Alpha", "snd_Map_Field_Basic",
    "snd_Map_Object_NoAO", "snd_Map_Object_NoAO_Dirt", "snd_Map_Tree",
    "snd_Map_Object_NoAO_Light", "snd_Map_Object_NoCCAO",
    "snd_Map_Build_NoOcc", "snd_Map_Build_Basic_NC", "snd_Map_Build_Basic",
    "snd_Map_Object_NoAO_Clip", "snd_Map_Simple_Clip", "snd_Map_Build_Simple_Clip"
]
const TEXTURE_UNIFORMS = {
    "albedo": "u_albedo_tex", "bubble_albedo": "u_albedo_tex",
    "bubble": "u_bubble_tex",
    "normal": "u_normal_tex", "normal_map1": "u_normal_tex",
    "normal_map2": "u_water_normal2_tex", "normal_map3": "u_water_normal3_tex",
    "packed": "u_packed_tex", "param_r_m": "u_packed_tex", "param_r_m_hr": "u_packed_tex",
    "color_mask": "u_color_mask_tex", "switching_mask": "u_color_mask_tex", "param_cm0_cm1": "u_color_mask_tex",
    "light_mask": "u_emission_mask_tex", "emission_mask": "u_emission_mask_tex",
    "height": "u_height_tex", "dirt": "u_dirt_tex",
    "interior_texture": "u_interior_tex",
    "window_frame_texture": "u_window_frame_tex",
    "window_normal": "u_window_normal_tex",
    "param_occlusion": "u_occlusion_tex",
    "occlusion": "u_occlusion_tex",
    "layer_weights": "u_layer_weights_tex",
    "layer1": "u_layer1_tex", "layer2": "u_layer2_tex",
    "layer3": "u_layer3_tex", "layer4": "u_layer4_tex"
}
const TINT_UNIFORMS = ["u_diffuse", "u_change_color0", "u_change_color1", "u_light_color", "u_shallow_color", "u_deep_color", "u_water_color", "u_bubble_diffuse", "u_fog_color", "u_brightness_fog_color"]
const RESEARCH_PROFILES = [
    "EDF6_FOLIAGE_ARRAY_RESEARCH", "EDF6_WATER_DEPTH_FOAM_RESEARCH",
    "EDF6_WATER_SIMPLE_RESEARCH"
]

static func _finite_numbers(values: Array, count: int) -> bool:
    if values.size() != count:
        return false
    for item in values:
        if typeof(item) not in [TYPE_INT, TYPE_FLOAT] or not is_finite(float(item)):
            return false
    return true

static func _research_scalar_valid(name: String, value: Variant, uniform_type: int) -> bool:
    # Research inputs remain typed rather than relying on silent Godot casts.
    if uniform_type == TYPE_BOOL:
        return typeof(value) == TYPE_BOOL
    if uniform_type == TYPE_INT:
        return typeof(value) == TYPE_INT
    if uniform_type != TYPE_FLOAT:
        return true
    if typeof(value) not in [TYPE_INT, TYPE_FLOAT] or not is_finite(float(value)):
        return false
    if name in ["u_near_fade", "u_blend_depth", "u_blend_curve", "u_bubble_depth", "u_bubble_curve", "u_fog_curve", "u_brightness_fog_curve"]:
        return float(value) > 0.0
    if name in ["u_normal1_amount", "u_normal2_amount", "u_normal3_amount"]:
        return float(value) >= 0.0
    if name in ["u_vertex_fade", "u_alpha_scale", "u_preview_density", "u_fog_factor", "u_brightness_fog_factor", "u_metallic", "u_roughness", "u_specular"]:
        return float(value) >= 0.0 and float(value) <= 1.0
    return true

static func normalize_json_descriptor_numbers(desc: Dictionary) -> Dictionary:
    # Godot JSON.parse_string may materialize JSON integers as float Variants.
    # Only the explicitly known integer controls are narrowed, and only when
    # losslessly integral; direct GDScript descriptors remain strictly typed.
    var normalized: Dictionary = desc.duplicate(true)
    if not normalized.get("params", null) is Dictionary:
        return normalized
    var params: Dictionary = normalized["params"]
    for field in ["u_texid", "u_interior_wrap_count", "u_frame_count"]:
        if params.has(field) and typeof(params[field]) == TYPE_FLOAT:
            var numeric: float = float(params[field])
            if is_finite(numeric) and numeric == floor(numeric) and abs(numeric) <= 2147483647.0:
                params[field] = int(numeric)
    return normalized

static func profile_for_shader(shader_name: String) -> String:
    # Deliberately exact, case-sensitive. Unsupported native profile => visible refusal.
    return str(PROFILES.get(shader_name, ""))

static func is_preview_only(shader_name: String) -> bool:
    return shader_name in PREVIEW_ONLY

static func _solid(color: Color) -> Texture2D:
    var image: Image = Image.create(2, 2, false, Image.FORMAT_RGBA8)
    image.fill(color)
    return ImageTexture.create_from_image(image)

static func _default_texture(uniform_name: String) -> Texture2D:
    if uniform_name in ["u_normal_tex", "u_water_normal2_tex", "u_water_normal3_tex", "u_window_normal_tex"]:
        return _solid(Color(0.5, 0.5, 1.0, 1.0))
    if uniform_name == "u_packed_tex":
        return _solid(Color(1.0, 1.0, 0.0, 1.0))
    if uniform_name == "u_layer_weights_tex":
        return _solid(Color(1.0, 0.0, 0.0, 0.0))
    if uniform_name in ["u_emission_mask_tex", "u_color_mask_tex"]:
        return _solid(Color(0.0, 0.0, 0.0, 1.0))
    if uniform_name == "u_window_frame_tex":
        return _solid(Color(0.0,0.0,0.0,0.0))
    return _solid(Color.WHITE)

static func _texture_array_from_paths(paths: Array) -> Texture2DArray:
    if paths.is_empty():
        push_error("EDF6 Preview: albedo_array needs at least one texture slice")
        return null
    var images: Array[Image] = []
    var width: int = -1
    var height: int = -1
    for entry in paths:
        if not entry is String or not str(entry).begins_with("res://"):
            push_error("EDF6 Preview: array slice requires an imported res:// texture")
            return null
        var path: String = str(entry)
        var img := Image.new()
        if img.load(ProjectSettings.globalize_path(path)) != OK:
            push_error("EDF6 Preview: array slice cannot be decoded: " + path)
            return null
        if width == -1:
            width = img.get_width()
            height = img.get_height()
        if img.get_width() != width or img.get_height() != height:
            push_error("EDF6 Preview: all array slices must have identical dimensions")
            return null
        if img.get_format() != Image.FORMAT_RGBA8:
            img.convert(Image.FORMAT_RGBA8)
        if not img.has_mipmaps():
            img.generate_mipmaps()
        images.append(img)
    var texture_array := Texture2DArray.new()
    if texture_array.create_from_images(images) != OK:
        push_error("EDF6 Preview: Texture2DArray construction failed")
        return null
    return texture_array

static func _default_texture_array() -> Texture2DArray:
    var img := Image.create(2, 2, false, Image.FORMAT_RGBA8)
    img.fill(Color.WHITE)
    img.generate_mipmaps()
    var texture_array := Texture2DArray.new()
    var images: Array[Image] = [img]
    if texture_array.create_from_images(images) != OK:
        return null
    return texture_array

static func _read_image_lossless(resource_path: String) -> Texture2D:
    # For decoded preview PNG assets use raw RGBA ImageTexture rather than the
    # editor's compression/normal detection path. The shader's source_color
    # qualifier still determines the sampled color-space interpretation.
    # Fallback to load() for resources not supported by Image.load().
    if not resource_path.begins_with("res://"):
        return null
    var absolute_path: String = ProjectSettings.globalize_path(resource_path)
    if resource_path.get_extension().to_lower() in ["png", "webp", "jpg", "jpeg", "bmp", "tga", "exr", "hdr"]:
        var img: Image = Image.new()
        if img.load(absolute_path) == OK:
            if img.get_format() not in [Image.FORMAT_RGBA8, Image.FORMAT_RGBAF, Image.FORMAT_RGBAH]:
                img.convert(Image.FORMAT_RGBA8)
            if not img.has_mipmaps():
                img.generate_mipmaps()
            return ImageTexture.create_from_image(img)
    return load(resource_path) as Texture2D

static func load_descriptor(path: String) -> Dictionary:
    if not path.begins_with("res://") and not path.begins_with("user://"):
        push_error("EDF6 Preview: descriptor must be a Godot resource path (res:// or user://).")
        return {}
    if not FileAccess.file_exists(path):
        push_error("EDF6 Preview: descriptor missing: " + path)
        return {}
    var file: FileAccess = FileAccess.open(path, FileAccess.READ)
    if file == null:
        return {}
    var obj: Variant = JSON.parse_string(file.get_as_text())
    if not obj is Dictionary:
        push_error("EDF6 Preview: descriptor is not a JSON object.")
        return {}
    return normalize_json_descriptor_numbers(obj)

static func create_from_descriptor(desc: Dictionary) -> ShaderMaterial:
    # Preserve hand-written presets, but reject an explicitly incompatible data contract.
    var schema: String = str(desc.get("schema", ""))
    if not schema.is_empty() and schema != "EDF6_GODOT_MATERIAL_PREVIEW_V1":
        push_error("EDF6 Preview: unknown descriptor schema: " + schema)
        return null
    var shader_name: String = str(desc.get("shader_name", ""))
    var shader_file: String = profile_for_shader(shader_name)
    if shader_file.is_empty():
        push_error("EDF6 Preview: unsupported exact shader name: " + shader_name)
        return null
    var shader: Shader = load(BASE + shader_file) as Shader
    if shader == null:
        push_error("EDF6 Preview: missing shader resource " + shader_file)
        return null
    var result: ShaderMaterial = ShaderMaterial.new()
    result.shader = shader
    result.resource_name = "EDF6 Preview " + shader_name
    # Only write actual shader uniforms. Avoid unsupported Godot parameter assignments.
    var actual_uniforms: Array[String] = []
    var actual_types: Dictionary = {}
    for entry in shader.get_shader_uniform_list():
        var uniform_name: String = str(entry.get("name", ""))
        actual_uniforms.append(uniform_name)
        actual_types[uniform_name] = int(entry.get("type", TYPE_NIL))
    for name in TEXTURE_UNIFORMS.values():
        if name in actual_uniforms:
            result.set_shader_parameter(name, _default_texture(name))
    var slice_count: int = 1
    if "u_foliage_array_tex" in actual_uniforms:
        var default_array: Texture2DArray = _default_texture_array()
        if default_array == null:
            push_error("EDF6 Preview: cannot initialize foliage Texture2DArray")
            return null
        result.set_shader_parameter("u_foliage_array_tex", default_array)
    var textures: Variant = desc.get("textures", {})
    if not textures is Dictionary:
        push_error("EDF6 Preview: textures must be an object mapping native semantic role to res:// path")
        return null
    var seen_uniform_paths: Dictionary = {}
    for role in textures:
        var key: String = str(role)
        if key == "albedo_array":
            if "u_foliage_array_tex" not in actual_uniforms:
                push_error("EDF6 Preview: albedo_array is valid only for foliage array profile")
                return null
            if not textures[role] is Array:
                push_error("EDF6 Preview: albedo_array must be a list of res:// image paths")
                return null
            var slices: Array = textures[role]
            var array_tex: Texture2DArray = _texture_array_from_paths(slices)
            if array_tex == null:
                return null
            slice_count = slices.size()
            result.set_shader_parameter("u_foliage_array_tex", array_tex)
            continue
        if not TEXTURE_UNIFORMS.has(key):
            push_warning("EDF6 Preview: unknown texture role " + key + " (unchanged native data)")
            continue
        var resource_path: String = str(textures[role])
        if not resource_path.begins_with("res://"):
            push_error("EDF6 Preview: import DDS/external texture to project first: " + resource_path)
            return null
        var image: Texture2D = _read_image_lossless(resource_path)
        if image == null:
            push_error("EDF6 Preview: texture not importable: " + resource_path)
            return null
        var uniform_name: String = str(TEXTURE_UNIFORMS[key])
        if key == "bubble_albedo" and shader_name == "EDF6_WATER_DEPTH_FOAM_RESEARCH":
            uniform_name = "u_bubble_tex"
        if uniform_name in actual_uniforms:
            # Example: normal and normal_map1 both map to u_normal_tex.
            # Never arbitrarily pick the last binding when two distinct resources
            # target the same Godot sampler. Native sampler order is evidence.
            if seen_uniform_paths.has(uniform_name) and str(seen_uniform_paths[uniform_name]) != resource_path:
                push_error("EDF6 Preview: conflicting semantic bindings to " + uniform_name)
                return null
            seen_uniform_paths[uniform_name] = resource_path
            result.set_shader_parameter(uniform_name, image)
        else:
            push_warning("EDF6 Preview: known semantic " + key + " not used by this shader")
    var params: Variant = desc.get("params", {})
    if not params is Dictionary:
        push_error("EDF6 Preview: params must be a JSON object")
        return null
    for param in params:
        var name: String = str(param)
        var value: Variant = params[param]
        if name not in actual_uniforms:
            push_warning("EDF6 Preview: parameter absent from this preview profile: " + name)
            continue
        if shader_name in RESEARCH_PROFILES:
            var kind: int = int(actual_types.get(name, TYPE_NIL))
            if kind in [TYPE_BOOL, TYPE_INT, TYPE_FLOAT] and not _research_scalar_valid(name, value, kind):
                push_error("EDF6 Preview: invalid typed research parameter " + name)
                return null
        if name in TINT_UNIFORMS:
            if value is Array and _finite_numbers(value, 4):
                result.set_shader_parameter(name, Color(float(value[0]), float(value[1]), float(value[2]), float(value[3])))
            else:
                push_error("EDF6 Preview: invalid RGBA value for " + name)
                return null
        elif name in ["u_ambient_color", "u_specular_color"]:
            if value is Array and _finite_numbers(value, 3):
                result.set_shader_parameter(name, Vector3(float(value[0]), float(value[1]), float(value[2])))
            else:
                push_error("EDF6 Preview: invalid Vector3 value for " + name)
                return null
        elif name in ["u_speed1", "u_speed2", "u_speed3", "u_scroll", "u_bubble_speed1", "u_bubble_speed2"]:
            if value is Array and _finite_numbers(value, 2):
                result.set_shader_parameter(name, Vector2(float(value[0]), float(value[1])))
            else:
                push_error("EDF6 Preview: invalid Vector2 value for " + name)
                return null
        elif name == "u_texid":
            if typeof(value) != TYPE_INT or int(value) < 0 or int(value) >= slice_count:
                push_error("EDF6 Preview: u_texid must select an existing Texture2DArray slice")
                return null
            result.set_shader_parameter(name, int(value))
        elif name in ["u_interior_wrap_count", "u_frame_count"]:
            # Known native type-4 controls require exact INTEGER values.
            if typeof(value) != TYPE_INT or int(value) < 1:
                push_error("EDF6 Preview: native integer control required for " + name)
                return null
            result.set_shader_parameter(name, int(value))
        elif name.begins_with("u_"):
            # Native type-4 raw u32 fields must NOT be reinterpreted as float here.
            if typeof(value) in [TYPE_FLOAT, TYPE_INT, TYPE_BOOL]:
                result.set_shader_parameter(name, value)
            else:
                push_error("EDF6 Preview: unrecognized uniform value " + name)
                return null
        else:
            push_warning("EDF6 Preview: native metadata preserved, not treated as a Godot uniform: " + name)
    if "u_use_normal" in actual_uniforms:
        result.set_shader_parameter("u_use_normal", textures.has("normal") or textures.has("normal_map1"))
    if "u_use_packed" in actual_uniforms:
        result.set_shader_parameter("u_use_packed", textures.has("packed") or textures.has("param_r_m") or textures.has("param_r_m_hr"))
    if "u_use_color_mask" in actual_uniforms:
        result.set_shader_parameter("u_use_color_mask", textures.has("color_mask") or textures.has("param_cm0_cm1"))
    if "u_high_roughness" in actual_uniforms:
        result.set_shader_parameter("u_high_roughness", textures.has("param_r_m_hr"))
    return result


static func apply_to_mesh_instance(mesh_node: MeshInstance3D, desc: Dictionary, surface_index: int = -1) -> bool:
    # For automatic scene integration, use the editor's UndoRedo manager at the caller.
    # Per-surface override avoids modifying a shared Mesh resource or unrelated surfaces.
    if mesh_node == null:
        return false
    var material: ShaderMaterial = create_from_descriptor(desc)
    if material == null:
        return false
    if surface_index == -1:
        mesh_node.material_override = material
        return true
    if mesh_node.mesh == null or surface_index < 0 or surface_index >= mesh_node.mesh.get_surface_count():
        push_error("EDF6 Preview: requested surface index does not exist")
        return false
    mesh_node.set_surface_override_material(surface_index, material)
    return true
