#include "edf6_native_material_editor.h"

#include "edf6_folders.h"
#include "../map/edf6_native_scene_transform_export.h"

#ifdef TOOLS_ENABLED

#include "../core/edf6_trb_preview_core.h"
#include "../map/edf6_map_authoring_nodes.h"
#include "core/config/project_settings.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/json.h"
#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "edf6_field_sculpt_plugin.h"
#include "editor/editor_interface.h"
#include "editor/editor_node.h"
#include "editor/editor_undo_redo_manager.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/gui/box_container.h"
#include "scene/gui/button.h"
#include "scene/gui/dialogs.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/option_button.h"
#include "scene/gui/scroll_container.h"
#include "scene/gui/spin_box.h"
#include "scene/gui/texture_rect.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/material.h"

EDF6NativeMaterialEditor *EDF6NativeMaterialEditor::singleton = nullptr;

static const char *META = "edf6_native_material_edits_v1";

void EDF6NativeMaterialEditor::_bind_methods() {
	ClassDB::bind_method(D_METHOD("create_variant", "name", "objects"), &EDF6NativeMaterialEditor::create_variant);
	ClassDB::bind_method(D_METHOD("open_selection"), &EDF6NativeMaterialEditor::open_selection);
	ClassDB::bind_method(D_METHOD("export_edits", "base"), &EDF6NativeMaterialEditor::export_edits);
	ClassDB::bind_method(D_METHOD("set_edits", "root", "edits"), &EDF6NativeMaterialEditor::set_edits);
	ClassDB::bind_method(D_METHOD("open_for_object", "object_id"), &EDF6NativeMaterialEditor::open_for_object);
	ClassDB::bind_method(D_METHOD("list_materials", "object"), &EDF6NativeMaterialEditor::list_materials);
	ClassDB::bind_method(D_METHOD("set_parameter", "model", "material", "name", "values"), &EDF6NativeMaterialEditor::set_parameter);
	ClassDB::bind_method(D_METHOD("replace_texture", "entry", "layer", "image"), &EDF6NativeMaterialEditor::replace_texture);
	ClassDB::bind_method(D_METHOD("reset_texture", "entry", "layer"), &EDF6NativeMaterialEditor::reset_texture);
	ClassDB::bind_method(D_METHOD("save_texture", "entry", "layer", "png"), &EDF6NativeMaterialEditor::save_texture);
}

EDF6NativeMaterialEditor::EDF6NativeMaterialEditor() {
	singleton = this;
	dialog = memnew(AcceptDialog);
	dialog->set_title("Materials");
	dialog->set_ok_button_text("Close");
	dialog->set_auto_translate_mode(Node::AUTO_TRANSLATE_MODE_DISABLED);
	dialog->set_min_size(Size2i(720, 640));
	dialog->set_exclusive(false);
	VBoxContainer *box = memnew(VBoxContainer);
	material_option = memnew(OptionButton);
	material_option->set_tooltip_text("Model and material of the selected object");
	material_option->connect(SNAME("item_selected"), callable_mp(this, &EDF6NativeMaterialEditor::_material_selected));
	box->add_child(material_option);
	HBoxContainer *scope = memnew(HBoxContainer);
	box->add_child(scope);
	variant_name = memnew(LineEdit);
	variant_name->set_placeholder("New variant name");
	variant_name->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	scope->add_child(variant_name);
	for (bool selection : { false, true }) {
		Button *create = memnew(Button);
		create->set_text(selection ? "Variant for selection" : "Variant for this object");
		create->set_tooltip_text("Create a private copy for static MDX objects of one model. Edit the new variant below.");
		create->connect(SNAME("pressed"), callable_mp(this, &EDF6NativeMaterialEditor::_new_variant).bind(selection));
		scope->add_child(create);
	}
	release_variant = memnew(Button);
	release_variant->set_text("Use original");
	release_variant->set_tooltip_text("Detach this object. If it is the last user the variant is removed. Undo restores it.");
	release_variant->connect(SNAME("pressed"), callable_mp(this, &EDF6NativeMaterialEditor::_release_variant));
	scope->add_child(release_variant);
	prune = memnew(Button);
	prune->set_text("Clear missing");
	prune->set_tooltip_text("Remove variant links to deleted or renamed nodes. Undo restores those links.");
	prune->connect(SNAME("pressed"), callable_mp(this, &EDF6NativeMaterialEditor::_clear_missing));
	scope->add_child(prune);
	shared_label = memnew(Label);
	shared_label->set_custom_minimum_size(Size2(600, 0)); // wrapped label: give it a width (the window was 1114 px tall without)
	shared_label->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	box->add_child(shared_label);
	ScrollContainer *scroll = memnew(ScrollContainer);
	scroll->set_v_size_flags(Control::SIZE_EXPAND_FILL);
	scroll->set_horizontal_scroll_mode(ScrollContainer::SCROLL_MODE_DISABLED);
	rows = memnew(VBoxContainer);
	rows->set_h_size_flags(Control::SIZE_EXPAND_FILL);
	scroll->add_child(rows);
	box->add_child(scroll);
	dialog->add_child(box);
	open_dialog = memnew(FileDialog);
	open_dialog->set_file_mode(FileDialog::FILE_MODE_OPEN_FILE);
	open_dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
	open_dialog->set_title("Replace Texture");
	open_dialog->add_filter("*.png, *.jpg, *.jpeg, *.webp, *.tga, *.bmp", "Pictures");
	open_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6NativeMaterialEditor::_open_selected));
	save_dialog = memnew(FileDialog);
	save_dialog->set_file_mode(FileDialog::FILE_MODE_SAVE_FILE);
	save_dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
	save_dialog->set_title("Save Texture as PNG");
	save_dialog->add_filter("*.png", "PNG");
	save_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6NativeMaterialEditor::_save_selected));
	add_child(dialog);
	add_child(open_dialog);
	add_child(save_dialog);
}

EDF6NativeMaterialEditor::~EDF6NativeMaterialEditor() {
	if (singleton == this) {
		singleton = nullptr;
	}
}

EDF6MapProject3D *EDF6NativeMaterialEditor::_edited_root() {
	EditorInterface *editor = EditorInterface::get_singleton();
	EDF6MapProject3D *root = editor ? Object::cast_to<EDF6MapProject3D>(editor->get_edited_scene_root()) : nullptr;
	return root && !root->get_native_source_bindings_path().is_empty() ? root : nullptr;
}

void EDF6NativeMaterialEditor::_close() {
	focused = ObjectID();
	session_root = ObjectID();
	rab.clear();
	info = EDF6RabCore::FileInfo();
	entry_by_name.clear();
	model_by_stem.clear();
	tree_models.clear();
	texture_users.clear();
	users_known = false;
	targets.clear();
	targets_known = false;
	payloads.clear();
	choices.clear();
}

bool EDF6NativeMaterialEditor::_open(EDF6MapProject3D *p_root, String &r_error) {
	if (!p_root) {
		r_error = "open a scene made by Edit Map first";
		return false;
	}
	if (session_root == p_root->get_instance_id() && info.valid) {
		return true;
	}
	_close();
	const String path = p_root->get_meta(SNAME("edf6_native_original_rab_path"), String());
	if (!FileAccess::exists(path) || FileAccess::get_sha256(path).to_lower() != p_root->get_native_source_rab_sha256()) {
		r_error = "the RAB file this scene was made from is missing or changed";
		return false;
	}
	rab = FileAccess::get_file_as_bytes(path);
	info = EDF6RabCore::parse(rab);
	if (!info.valid) {
		r_error = "RAB: " + info.error;
		_close();
		return false;
	}
	for (int i = 0; i < info.entries.size(); i++) {
		const String name = info.entries[i].name.to_lower();
		entry_by_name[name] = entry_by_name.has(name) ? -2 : i;
		if (name.get_extension() == "mdb") {
			const String stem = EDF6StaticMapCore::asset_stem(name).to_lower();
			model_by_stem[stem] = model_by_stem.has(stem) ? -2 : i;
		}
	}
	const String mac = p_root->get_meta(SNAME("edf6_native_original_mac_path"), String());
	if (FileAccess::exists(mac)) {
		const EDF6StaticMapCore::MarcResult marc = EDF6StaticMapCore::parse_marc(FileAccess::get_file_as_bytes(mac));
		for (const EDF6StaticMapCore::MarcBlock &block : marc.blocks) {
			if (block.name.to_lower().get_extension() == "trb") {
				const EDF6TrbPreview::Result rule = EDF6TrbPreview::parse(block.data.ptr(), block.data.size());
				if (rule.valid) {
					tree_models[block.name.to_lower()] = EDF6StaticMapCore::asset_stem(String::utf8(rule.trunk_model.c_str())).to_lower();
				}
			}
		}
	}
	session_root = p_root->get_instance_id();
	return true;
}

Vector<uint8_t> EDF6NativeMaterialEditor::_decode(int p_entry) {
	const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(rab, info, p_entry);
	return decoded.valid ? decoded.data : Vector<uint8_t>();
}

EDF6StaticMapCore::MdbBuildResult EDF6NativeMaterialEditor::_tables(const String &p_stem) {
	const HashMap<String, int>::Iterator found = model_by_stem.find(p_stem);
	if (!found || found->value < 0) {
		return EDF6StaticMapCore::MdbBuildResult();
	}
	return EDF6StaticMapCore::build_mdb(_decode(found->value), rab, info, true);
}

String EDF6NativeMaterialEditor::_model_stem(EDF6MapObject3D *p_object, Node *p_mesh) const {
	const String part = p_mesh->get_meta(SNAME("mapo_model_name"), String());
	if (!part.is_empty()) {
		return EDF6StaticMapCore::asset_stem(part).to_lower();
	}
	const String asset = String(p_object->get_meta(SNAME("edf6_native_asset_name"), String())).to_lower().get_file();
	if (asset.get_extension() == "trb") {
		return tree_models.has(asset) ? tree_models[asset] : String();
	}
	return EDF6StaticMapCore::asset_stem(asset).to_lower();
}

void EDF6NativeMaterialEditor::_find_targets() {
	Node *root = ObjectDB::get_instance<Node>(session_root);
	if (targets_known || !root) {
		return;
	}
	targets_known = true;
	HashSet<String> seen;
	const TypedArray<Node> objects = root->find_children("*", "EDF6MapObject3D", true, false);
	for (int i = 0; i < objects.size(); i++) {
		EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(objects[i]);
		if (!object || object->has_meta(SNAME("edf6_foreign_model_v1")) || String(object->get_meta(SNAME("edf6_native_asset_role"), String())) == "FIELD") {
			continue;
		}
		const TypedArray<Node> meshes = object->find_children("*", "MeshInstance3D", true, false);
		for (int m = 0; m < meshes.size(); m++) {
			MeshInstance3D *mesh = Object::cast_to<MeshInstance3D>(meshes[m]);
			if (!mesh || mesh->get_mesh().is_null()) {
				continue;
			}
			const String stem = _model_stem(object, mesh);
			for (int s = 0; s < mesh->get_mesh()->get_surface_count(); s++) {
				for (const Ref<Material> &any : { mesh->get_mesh()->surface_get_material(s), mesh->get_surface_override_material(s) }) {
					const Ref<ShaderMaterial> material = any;
					const String key = stem + "|" + itos(s) + "|" + (material.is_valid() ? itos(material->get_instance_id()) : String());
					if (material.is_valid() && !material->has_meta("edf6_variant_preview") && !seen.has(key)) {
						seen.insert(key);
						Target target;
						target.material = material;
						target.surface = s;
						targets[stem].push_back(target);
					}
				}
			}
		}
	}
}

void EDF6NativeMaterialEditor::_find_users() {
	if (users_known) {
		return;
	}
	users_known = true;
	for (const KeyValue<String, int> &kv : model_by_stem) {
		const EDF6StaticMapCore::MdbBuildResult tables = _tables(kv.key);
		for (const EDF6StaticMapCore::MdbTextureRecord &record : tables.textures) {
			const String name = record.filename.replace("\\", "/").get_file().to_lower();
			if (!name.is_empty() && texture_users[name].find(kv.key) < 0) {
				texture_users[name].push_back(kv.key);
			}
		}
	}
}

String EDF6NativeMaterialEditor::_parameter_key(const String &p_model, int p_material, const String &p_name) {
	return p_model.to_lower() + "|" + itos(p_material) + "|" + p_name;
}

// Fields whose texture array is this entry; returns its layer count.
int EDF6NativeMaterialEditor::_field_layers(Node *p_root, const String &p_entry, LocalVector<Node3D *> &r_fields, bool &r_normal) {
	int layers = 0;
	const TypedArray<Node> nodes = p_root->find_children("*", "Node3D", true, false);
	for (int i = 0; i < nodes.size(); i++) {
		Node3D *field = Object::cast_to<Node3D>(nodes[i]);
		if (!field || !field->has_meta(SNAME("edf6_native_field_rab_texture_source_receipt_v1"))) {
			continue;
		}
		const Dictionary receipt = field->get_meta(SNAME("edf6_native_field_rab_texture_source_receipt_v1"));
		const bool normal = String(receipt.get("normal_entry_name", "")).to_lower() == p_entry;
		if (normal || String(receipt.get("color_entry_name", "")).to_lower() == p_entry) {
			r_normal = normal;
			r_fields.push_back(field);
			layers = receipt.get(normal ? "normal_slice_count" : "color_slice_count", 0);
		}
	}
	return layers;
}

// The encoded layer for one replaced texture.
Vector<uint8_t> EDF6NativeMaterialEditor::_payload(const String &p_entry, int p_layer, const Dictionary &p_edit, String &r_error) {
	const String path = p_edit.get("image", String());
	const String sha = p_edit.get("sha256", String());
	const String key = p_entry + "|" + itos(p_layer) + "|" + sha;
	if (payloads.has(key)) {
		return payloads[key];
	}
	const HashMap<String, int>::Iterator entry = entry_by_name.find(p_entry);
	if (!entry || entry->value < 0) {
		r_error = "the map has no texture " + p_entry;
		return Vector<uint8_t>();
	}
	if (!FileAccess::exists(path) || FileAccess::get_sha256(path) != sha) {
		r_error = "the picture " + path + " is missing or changed";
		return Vector<uint8_t>();
	}
	const Vector<uint8_t> dds = _decode(entry->value);
	const EDF6TextureEditCore::Info texture = EDF6TextureEditCore::parse(dds);
	if (!texture.valid) {
		r_error = p_entry + ": " + texture.error;
		return Vector<uint8_t>();
	}
	const Vector<uint8_t> payload = EDF6TextureEditCore::encode(Image::load_from_file(ProjectSettings::get_singleton()->globalize_path(path)),
			EDF6TextureEditCore::read_layer(dds, texture, p_layer), texture, r_error);
	if (!payload.is_empty()) {
		payloads[key] = payload;
	} else {
		r_error = p_entry + ": " + r_error;
	}
	return payload;
}

// The DDS of an entry with its replaced layers; empty when none is replaced.
Vector<uint8_t> EDF6NativeMaterialEditor::_texture_bytes(const String &p_entry, const Dictionary &p_textures, String &r_error) {
	Vector<uint8_t> dds;
	EDF6TextureEditCore::Info texture;
	for (const KeyValue<Variant, Variant> &kv : p_textures) {
		const String key = kv.key;
		const String name = key.get_slicec('|', 0);
		// A picture replaces the texture and its small version together.
		const bool small = p_entry == name.get_basename() + ".lod.dds" && p_entry != name;
		if (name != p_entry && !small) {
			continue;
		}
		const int layer = key.get_slicec('|', 1).to_int();
		const Vector<uint8_t> payload = _payload(p_entry, layer, kv.value, r_error);
		if (payload.is_empty()) {
			return Vector<uint8_t>();
		}
		if (dds.is_empty()) {
			dds = _decode(entry_by_name[p_entry]);
			texture = EDF6TextureEditCore::parse(dds);
		}
		if (layer < 0 || layer >= texture.layers || payload.size() != texture.layer_bytes) {
			r_error = p_entry + ": wrong layer";
			return Vector<uint8_t>();
		}
		memcpy(dds.ptrw() + texture.offset + (int64_t)layer * texture.layer_bytes, payload.ptr(), payload.size());
	}
	return dds;
}

// Rebuilds the model's materials from the map files and the edits, and copies every value to the materials of the scene.
void EDF6NativeMaterialEditor::_refresh_model(const String &p_stem, const Dictionary &p_edits, bool p_textures, const LocalVector<Target> *p_local) {
	const HashMap<String, int>::Iterator found = model_by_stem.find(p_stem);
	_find_targets();
	if (!found || found->value < 0 || (!p_local && !targets.has(p_stem))) {
		return;
	}
	Vector<uint8_t> mdb = _decode(found->value);
	const EDF6StaticMapCore::MdbBuildResult tables = EDF6StaticMapCore::build_mdb(mdb, rab, info, true);
	const String model = info.entries[found->value].name.to_lower();
	const Dictionary parameters = p_edits.get("parameters", Dictionary());
	for (int m = 0; m < tables.materials.size(); m++) {
		const EDF6StaticMapCore::MdbMaterial &material = tables.materials[m];
		for (int p = 0; p < material.parameters.size(); p++) {
			const PackedFloat32Array values = parameters.get(_parameter_key(model, m, material.parameters[p].name), PackedFloat32Array());
			if (!values.is_empty() && values.size() == material.parameters[p].comp_count) {
				memcpy(mdb.ptrw() + material.parameters[p].file_offset, values.ptr(), values.size() * sizeof(float));
			}
		}
	}
	EDF6RabCore::FileInfo source = info;
	source.shared_textures.clear();
	const Dictionary textures = p_edits.get("textures", Dictionary());
	for (const EDF6StaticMapCore::MdbTextureRecord &record : tables.textures) {
		const String name = record.filename.replace("\\", "/").get_file().to_lower();
		for (const String &entry : { name, name.get_basename() + ".lod.dds" }) {
			const HashMap<String, int>::Iterator at = entry_by_name.find(entry);
			if (!at || at->value < 0) {
				continue;
			}
			if (!p_textures) {
				// Only numbers are wanted; a 4x4 texture keeps the rest cheap.
				static Vector<uint8_t> tiny;
				if (tiny.is_empty()) {
					tiny.resize_initialized(136);
					const uint32_t words[7] = { 0x20534444, 124, 0x1007, 4, 4, 8, 0 };
					memcpy(tiny.ptrw(), words, sizeof(words));
					const uint32_t one = 1, size = 32, fourcc_flag = 4, dxt1 = 0x31545844;
					memcpy(tiny.ptrw() + 28, &one, 4);
					memcpy(tiny.ptrw() + 76, &size, 4);
					memcpy(tiny.ptrw() + 80, &fourcc_flag, 4);
					memcpy(tiny.ptrw() + 84, &dxt1, 4);
				}
				source.decode_overrides[at->value] = tiny;
				continue;
			}
			String error;
			const Vector<uint8_t> dds = _texture_bytes(entry, textures, error);
			if (!error.is_empty()) {
				ERR_PRINT("EDF6 materials: " + error);
			} else if (!dds.is_empty()) {
				source.decode_overrides[at->value] = dds;
			}
		}
	}
	const EDF6StaticMapCore::MdbBuildResult built = EDF6StaticMapCore::build_mdb(mdb, rab, source);
	if (!built.valid || built.mesh.is_null()) {
		ERR_PRINT("EDF6 materials: " + built.error);
		return;
	}
	for (const Target &target : (p_local ? *p_local : targets[p_stem])) {
		const Ref<ShaderMaterial> made = target.surface < built.mesh->get_surface_count() ? Ref<ShaderMaterial>(built.mesh->surface_get_material(target.surface)) : Ref<ShaderMaterial>();
		if (made.is_null() || made->get_shader().is_null()) {
			continue;
		}
		const bool coloured = target.material->has_meta(SNAME("edf6_slot_colour"));
		List<PropertyInfo> uniforms;
		made->get_shader()->get_shader_uniform_list(&uniforms);
		for (const PropertyInfo &uniform : uniforms) {
			if (coloured && uniform.name == "u_change_color") {
				continue; // the colour of this one part, from the map
			}
			const Variant value = made->get_shader_parameter(uniform.name);
			if (value.get_type() == Variant::NIL || (value.get_type() == Variant::OBJECT && !p_textures)) {
				continue;
			}
			target.material->set_shader_parameter(uniform.name, value);
		}
	}
}

void EDF6NativeMaterialEditor::_refresh_field(Node *p_root, const String &p_entry, int p_layer, const Dictionary &p_textures) {
	LocalVector<Node3D *> fields;
	bool normal = false;
	_field_layers(p_root, p_entry, fields, normal);
	const HashMap<String, int>::Iterator found = entry_by_name.find(p_entry);
	if (fields.is_empty() || !found || found->value < 0) {
		return;
	}
	const Vector<uint8_t> dds = _decode(found->value);
	const EDF6TextureEditCore::Info texture = EDF6TextureEditCore::parse(dds);
	if (!texture.valid || p_layer < 0 || p_layer >= texture.layers) {
		return;
	}
	const Variant edit = p_textures.get(p_entry + "|" + itos(p_layer), Variant());
	Vector<uint8_t> layer;
	if (edit.get_type() == Variant::DICTIONARY) {
		String error;
		layer = _payload(p_entry, p_layer, edit, error);
		if (layer.is_empty()) {
			ERR_PRINT("EDF6 materials: " + error);
			return;
		}
	} else {
		layer.resize(texture.layer_bytes);
		memcpy(layer.ptrw(), dds.ptr() + texture.offset + (int64_t)p_layer * texture.layer_bytes, layer.size());
	}
	HashSet<ObjectID> uploaded;
	for (Node3D *field : fields) {
		// The layer image is what a saved scene keeps; its identity is shared by the Fields of the map.
		const Array images = field->get_meta(normal ? SNAME("edf6_native_field_normal_cpu_images") : SNAME("edf6_native_field_color_cpu_images"), Array());
		const Ref<Image> kept = p_layer < images.size() ? Ref<Image>(images[p_layer]) : Ref<Image>();
		const Ref<Image> image = EDF6TextureEditCore::payload_image(layer, texture, kept);
		if (image.is_null()) {
			ERR_PRINT("EDF6 materials: the terrain texture of the scene has another layout");
			return;
		}
		kept->set_data(image->get_width(), image->get_height(), image->has_mipmaps(), image->get_format(), image->get_data());
		for (int c = 0; c < field->get_child_count(); c++) {
			MeshInstance3D *mesh = Object::cast_to<MeshInstance3D>(field->get_child(c));
			for (int s = 0; mesh && mesh->get_mesh().is_valid() && s < mesh->get_mesh()->get_surface_count(); s++) {
				const Ref<ShaderMaterial> material = mesh->get_mesh()->surface_get_material(s);
				const Ref<Texture2DArray> array = material.is_valid() ? material->get_shader_parameter(normal ? SNAME("field_normal_array") : SNAME("field_color_array")) : Variant();
				if (array.is_valid() && p_layer < array->get_layers() && !uploaded.has(array->get_instance_id())) {
					uploaded.insert(array->get_instance_id());
					array->update_layer(kept, p_layer);
				}
			}
		}
	}
	EDF6FieldSculptPlugin::refresh_material_icons();
}

// Brings the scene from one edit state to another. `p_fields`: the terrain too (a saved scene already holds it).

static int placement_index(EDF6MapObject3D *obj) {
	if (!obj || obj->has_meta("edf6_foreign_model_v1")) return -1;
	const String id = obj->get_meta("edf6_native_source_record_id", String());
	const int index = id.trim_prefix("MAPB_T2_").to_int();
	return id == vformat("MAPB_T2_%08d", index) && obj->get_instance_id() == id ? index : -1;
}

static String placement_key(EDF6MapProject3D *root, EDF6MapObject3D *obj) {
	if (placement_index(obj) < 0 || !root->is_ancestor_of(obj)) return String();
	return String(root->get_path_to(obj));
}

static String variant_for(const Dictionary &variants, const String &index) {
	if (!index.is_empty()) {
		for (const KeyValue<Variant, Variant> &kv : variants) {
			const Dictionary v = kv.value;
			if (Array(v.get("paths", Array())).has(index)) return kv.key;
		}
	}
	return String();
}

String EDF6NativeMaterialEditor::_scope(EDF6MapProject3D *root) const {
	const Dictionary edits = root->get_meta(META, Dictionary());
	return variant_for(edits.get("variants", Dictionary()), placement_key(root, ObjectDB::get_instance<EDF6MapObject3D>(focused)));
}

Dictionary EDF6NativeMaterialEditor::_current(EDF6MapProject3D *root) const {
	const Dictionary edits = root->get_meta(META, Dictionary());
	const String key = _scope(root);
	return key.is_empty() ? edits : Dictionary(Dictionary(edits["variants"])[key]);
}

void EDF6NativeMaterialEditor::open_selection() {
	for (Node *node : EditorInterface::get_singleton()->get_selection()->get_full_selected_node_list()) {
		if (Object::cast_to<EDF6MapObject3D>(node)) {
			open_for_object(node->get_instance_id());
			return;
		}
	}
	_report("Select one or more local static map objects.");
}

void EDF6NativeMaterialEditor::_new_variant(bool selection) {
	Array objects;
	if (selection) {
		for (Node *node : EditorInterface::get_singleton()->get_selection()->get_full_selected_node_list()) objects.push_back(node);
	} else {
		objects.push_back(ObjectDB::get_instance<EDF6MapObject3D>(focused));
	}
	if (!objects.has(ObjectDB::get_instance<EDF6MapObject3D>(focused)) || !create_variant(variant_name->get_text(), objects)) {
		_report("Choose a unique name and unassigned static MDX objects of one model including this object. Use original first to detach a variant.");
	} else {
		variant_name->clear();
	}
}

bool EDF6NativeMaterialEditor::create_variant(const String &p_name, const Array &p_objects) {
	auto *root = _edited_root();
	String error;
	const String label = p_name.strip_edges();
	if (!root || !_open(root, error) || !label.is_valid_filename() || label.is_empty() || label.length() > 48 || p_objects.is_empty()) return false;
	Dictionary edits = Dictionary(root->get_meta(META, Dictionary())).duplicate(true);
	Dictionary variants = edits.get("variants", Dictionary());
	for (const KeyValue<Variant, Variant> &kv : variants) {
		if (String(kv.key).nocasecmp_to(label) == 0) return false;
	}
	Array indices;
	String model;
	for (const Variant &item : p_objects) {
		EDF6MapObject3D *obj = Object::cast_to<EDF6MapObject3D>((Object *)item);
		const String index = placement_key(root, obj);
		if (index.is_empty() || !root->is_ancestor_of(obj) || indices.has(index) || !variant_for(variants, index).is_empty()) return false;
		const String asset = String(obj->get_meta("edf6_native_asset_name", String())).to_lower();
		if (!asset.ends_with(".mdx") || asset.get_file() != asset || String(obj->get_meta("edf6_native_asset_role", String())) != "MODEL") return false;
		const String name = asset.get_basename() + ".mdb";
		if (!model.is_empty() && name != model) return false;
		model = name;
		indices.push_back(index);
	}
	const String stem = EDF6StaticMapCore::asset_stem(model).to_lower();
	if (!model_by_stem.has(stem) || model_by_stem[stem] < 0 || info.entries[model_by_stem[stem]].name.to_lower() != model) return false;
	const auto tables = _tables(stem);
	if (!tables.valid) return false;
	Dictionary v, parameters, textures;
	for (const KeyValue<Variant, Variant> &kv : Dictionary(edits.get("parameters", Dictionary()))) {
		if (String(kv.key).begins_with(model + "|")) parameters[kv.key] = kv.value;
	}
	for (const KeyValue<Variant, Variant> &kv : Dictionary(edits.get("textures", Dictionary()))) {
		for (const auto &t : tables.textures) {
			if (String(kv.key).get_slicec('|', 0) == t.filename.to_lower()) textures[kv.key] = kv.value;
		}
	}
	v["paths"] = indices;
	v["model"] = model;
	v["parameters"] = parameters;
	v["textures"] = textures;
	variants[label] = v;
	edits["variants"] = variants;
	focused = ((Object *)p_objects[0])->get_instance_id();
	_commit(root, "Create model variant " + label, edits, false);
	return true;
}

bool EDF6NativeMaterialEditor::_missing(bool apply) {
	auto *root = _edited_root();
	if (!root) return false;
	Dictionary edits = Dictionary(root->get_meta(META, Dictionary())).duplicate(true);
	Dictionary variants = edits.get("variants", Dictionary());
	bool changed = false;
	for (const Variant &key : variants.keys()) {
		const Dictionary v = variants[key];
		Array paths = v["paths"];
		for (int i = paths.size() - 1; i >= 0; --i) {
			auto *obj = Object::cast_to<EDF6MapObject3D>(root->get_node_or_null(NodePath(String(paths[i]))));
			if (!obj || placement_key(root, obj) != String(paths[i])) {
				if (!apply) return true;
				paths.remove_at(i);
				changed = true;
			}
		}
		if (paths.is_empty()) variants.erase(key);
	}
	if (changed) _commit(root, "Clear missing model variant links", edits, false);
	return changed;
}

void EDF6NativeMaterialEditor::_clear_missing() {
	_missing(true);
}

void EDF6NativeMaterialEditor::_release_variant() {
	auto *root = _edited_root();
	if (!root) return;
	const String label = _scope(root);
	if (label.is_empty()) return;
	Dictionary edits = Dictionary(root->get_meta(META, Dictionary())).duplicate(true);
	Dictionary variants = edits["variants"];
	Dictionary current = variants[label];
	Array indices = current["paths"];
	indices.erase(placement_key(root, ObjectDB::get_instance<EDF6MapObject3D>(focused)));
	if (indices.is_empty()) variants.erase(label);
	_commit(root, "Detach model variant", edits, false);
}

// Override the selected surface only. Do not edit the shared mesh or its material.
void EDF6NativeMaterialEditor::_preview_variants(EDF6MapProject3D *root, const Dictionary &before, const Dictionary &after) {
	const Dictionary old = before.get("variants", Dictionary());
	const Dictionary next = after.get("variants", Dictionary());
	if (old == next) return;
	HashMap<String, LocalVector<Target>> local;
	const TypedArray<Node> objects = root->find_children("*", "EDF6MapObject3D", true, false);
	for (int i = 0; i < objects.size(); i++) {
		auto *obj = Object::cast_to<EDF6MapObject3D>(objects[i]);
		const String index = placement_key(root, obj);
		const String prior = variant_for(old, index);
		const String key = variant_for(next, index);
		if (key == prior && !key.is_empty() && old[key] == next[key]) continue;
		const Dictionary v = next.get(key, Dictionary());
		const String stem = key.is_empty() ? String() : EDF6StaticMapCore::asset_stem(v["model"]).to_lower();
		const TypedArray<Node> meshes = obj->find_children("*", "MeshInstance3D", true, false);
		for (int j = 0; j < meshes.size(); j++) {
			auto *mesh = Object::cast_to<MeshInstance3D>(meshes[j]);
			if (!mesh || mesh->get_mesh().is_null()) continue;
			for (int s = 0; s < mesh->get_mesh()->get_surface_count(); s++) {
				Ref<Material> original = mesh->get_surface_override_material(s);
				if (original.is_valid() && original->has_meta("edf6_variant_preview")) {
					original = original->has_meta("edf6_variant_original") ? Ref<Material>(original->get_meta("edf6_variant_original")) : Ref<Material>();
					mesh->set_surface_override_material(s, original);
				}
				if (key.is_empty() || _model_stem(obj, mesh) != stem) continue;
				Ref<ShaderMaterial> source = mesh->get_active_material(s);
				if (source.is_null()) continue;
				Ref<ShaderMaterial> copy = source->duplicate();
				copy->set_meta("edf6_variant_preview", true);
				if (original.is_valid()) copy->set_meta("edf6_variant_original", original);
				mesh->set_surface_override_material(s, copy);
				Target target;
				target.surface = s;
				target.material = copy;
				local[key].push_back(target);
			}
		}
	}
	for (const KeyValue<String, LocalVector<Target>> &kv : local) {
		const Dictionary v = next[kv.key];
		_refresh_model(EDF6StaticMapCore::asset_stem(v["model"]).to_lower(), v, true, &kv.value);
	}
}

bool EDF6NativeMaterialEditor::export_edits(const String &p_base) {
	List<String> args;
	String error;
	EDF6NativeSceneTransformExport::CopyEdits edits;
	if (!_edited_root() || !p_base.begins_with("user://") || p_base.contains("..")) return false;
	const String base = ProjectSettings::get_singleton()->globalize_path(p_base);
	if (!EDF6NativeSceneTransformExport::write_copy_edits(_edited_root(), base + ".k8.json", base + ".duplicates.json", edits, error)) {
		_report(error);
		return false;
	}
	return write_edits(_edited_root(), base, args, error, edits.placement_indices) && !args.is_empty();
}

void EDF6NativeMaterialEditor::_refresh(EDF6MapProject3D *p_root, const Dictionary &p_before, const Dictionary &p_after, bool p_fields) {
	HashMap<String, bool> models; // stem -> textures as well
	const Dictionary old_parameters = p_before.get("parameters", Dictionary());
	const Dictionary new_parameters = p_after.get("parameters", Dictionary());
	for (const Dictionary &side : { old_parameters, new_parameters }) {
		for (const KeyValue<Variant, Variant> &kv : side) {
			if (old_parameters.get(kv.key, Variant()) != new_parameters.get(kv.key, Variant())) {
				const String stem = EDF6StaticMapCore::asset_stem(String(kv.key).get_slicec('|', 0)).to_lower();
				if (!models.has(stem)) {
					models.insert(stem, false);
				}
			}
		}
	}
	const Dictionary old_textures = p_before.get("textures", Dictionary());
	const Dictionary new_textures = p_after.get("textures", Dictionary());
	HashSet<String> done;
	for (const Dictionary &side : { old_textures, new_textures }) {
		for (const KeyValue<Variant, Variant> &kv : side) {
			const String key = kv.key;
			if (done.has(key) || old_textures.get(key, Variant()) == new_textures.get(key, Variant())) {
				continue;
			}
			done.insert(key);
			const String entry = key.get_slicec('|', 0);
			LocalVector<Node3D *> fields;
			bool normal = false;
			if (_field_layers(p_root, entry, fields, normal) > 0) {
				if (p_fields) {
					_refresh_field(p_root, entry, key.get_slicec('|', 1).to_int(), new_textures);
				}
				continue;
			}
			_find_users();
			if (texture_users.has(entry)) {
				for (const String &stem : texture_users[entry]) {
					models[stem] = true;
				}
			}
		}
	}
	for (const KeyValue<String, bool> &kv : models) {
		_refresh_model(kv.key, p_after, kv.value);
	}
}

void EDF6NativeMaterialEditor::set_edits(Object *p_root, const Dictionary &p_edits) {
	EDF6MapProject3D *root = Object::cast_to<EDF6MapProject3D>(p_root);
	String error;
	if (!root || !_open(root, error)) {
		ERR_PRINT("EDF6 materials: " + error);
		return;
	}
	const Dictionary before = root->get_meta(META, Dictionary());
	const bool empty = Dictionary(p_edits.get("variants", Dictionary())).is_empty() && Dictionary(p_edits.get("parameters", Dictionary())).is_empty() && Dictionary(p_edits.get("textures", Dictionary())).is_empty();
	if (empty) {
		root->remove_meta(META);
	} else {
		root->set_meta(META, p_edits);
	}
	_refresh(root, before, p_edits, true);
	_preview_variants(root, before, p_edits);
	if (dialog->is_visible()) {
		callable_mp(this, &EDF6NativeMaterialEditor::_fill_rows).call_deferred();
	}
}

void EDF6NativeMaterialEditor::_commit(EDF6MapProject3D *p_root, const String &p_name, const Dictionary &p_edits, bool p_merge) {
	EditorUndoRedoManager *undo = get_undo_redo();
	const Dictionary before = Dictionary(p_root->get_meta(META, Dictionary())).duplicate(true);
	Dictionary next = p_edits;
	const String scope = _scope(p_root);
	if (p_edits.has("paths") && scope.is_empty()) {
		_report("The target variant changed. Reopen Materials.");
		return;
	}
	if (p_edits.has("paths")) {
		next = before.duplicate(true);
		Dictionary variants = next["variants"];
		variants[scope] = p_edits;
	}
	undo->create_action(p_name + " / " + scope, p_merge ? UndoRedo::MERGE_ENDS : UndoRedo::MERGE_DISABLE, p_root);
	undo->add_do_method(this, "set_edits", p_root, next);
	undo->add_undo_method(this, "set_edits", p_root, before);
	undo->commit_action();
}

void EDF6NativeMaterialEditor::edited_scene_changed() {
	_close();
	dialog->hide();
	EDF6MapProject3D *root = _edited_root();
	if (root && root->has_meta(META)) {
		callable_mp(this, &EDF6NativeMaterialEditor::_apply_saved).call_deferred(root->get_instance_id());
	}
}

void EDF6NativeMaterialEditor::_apply_saved(ObjectID p_root) {
	EDF6MapProject3D *root = ObjectDB::get_instance<EDF6MapProject3D>(p_root);
	String error;
	if (!root || !root->is_inside_tree() || root != _edited_root()) {
		return;
	}
	if (!_open(root, error)) {
		WARN_PRINT("EDF6 materials: the saved material changes are not shown: " + error);
		return;
	}
	_refresh(root, Dictionary(), root->get_meta(META, Dictionary()), false);
	_preview_variants(root, Dictionary(), root->get_meta(META, Dictionary()));
}

Array EDF6NativeMaterialEditor::list_materials(Object *p_object) {
	Array out;
	EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(p_object);
	EDF6MapProject3D *root = _edited_root();
	String error;
	if (!object || !_open(root, error)) {
		_report(error);
		return out;
	}
	focused = object->Object::get_instance_id();
	const Dictionary edits = _current(root);
	const Dictionary parameters = edits.get("parameters", Dictionary());
	const Dictionary textures = edits.get("textures", Dictionary());
	HashSet<String> seen;
	const TypedArray<Node> meshes = object->find_children("*", "MeshInstance3D", true, false);
	for (int i = 0; i < meshes.size(); i++) {
		const String stem = _model_stem(object, Object::cast_to<Node>(meshes[i]));
		if (seen.has(stem) || !model_by_stem.has(stem) || model_by_stem[stem] < 0) {
			continue;
		}
		seen.insert(stem);
		const String model = info.entries[model_by_stem[stem]].name.to_lower();
		const EDF6StaticMapCore::MdbBuildResult tables = _tables(stem);
		for (int m = 0; m < tables.materials.size(); m++) {
			const EDF6StaticMapCore::MdbMaterial &material = tables.materials[m];
			Dictionary row;
			row["model"] = model;
			row["material"] = m;
			row["shader"] = material.shader_name;
			Array values;
			for (const EDF6StaticMapCore::MdbParameter &p : material.parameters) {
				const int most = p.type == 0 ? 1 : p.type == 1 ? 2 : 4;
				if (p.type > 2 || p.comp_count < 1 || p.comp_count > most) {
					continue;
				}
				Dictionary value;
				value["name"] = p.name;
				value["colour"] = p.type == 2;
				PackedFloat32Array original;
				for (int k = 0; k < p.comp_count; k++) {
					original.push_back(p.values[k]);
				}
				const PackedFloat32Array edited = parameters.get(_parameter_key(model, m, p.name), PackedFloat32Array());
				value["original"] = original;
				value["values"] = edited.size() == original.size() ? edited : original;
				values.push_back(value);
			}
			row["parameters"] = values;
			Array pictures;
			for (const EDF6StaticMapCore::MdbSampler &sampler : material.samplers) {
				for (const EDF6StaticMapCore::MdbTextureRecord &record : tables.textures) {
					const String name = record.filename.replace("\\", "/").get_file().to_lower();
					if (record.index != sampler.texture_index || name.is_empty()) {
						continue;
					}
					Dictionary picture;
					picture["slot"] = sampler.slot_name;
					picture["entry"] = name;
					picture["present"] = entry_by_name.has(name) && entry_by_name[name] >= 0;
					picture["replaced"] = textures.has(name + "|0");
					pictures.push_back(picture);
				}
			}
			row["textures"] = pictures;
			out.push_back(row);
		}
	}
	return out;
}

bool EDF6NativeMaterialEditor::set_parameter(const String &p_model, int p_material, const String &p_name, const PackedFloat32Array &p_values) {
	EDF6MapProject3D *root = _edited_root();
	String error;
	if (!_open(root, error)) {
		_report(error);
		return false;
	}
	const EDF6StaticMapCore::MdbBuildResult tables = _tables(EDF6StaticMapCore::asset_stem(p_model).to_lower());
	if (p_material < 0 || p_material >= tables.materials.size()) {
		return false;
	}
	for (const EDF6StaticMapCore::MdbParameter &p : tables.materials[p_material].parameters) {
		if (p.name != p_name || p.type > 2 || p.comp_count != p_values.size()) {
			continue;
		}
		Dictionary edits = _current(root).duplicate(true);
		Dictionary parameters = edits.get("parameters", Dictionary());
		bool original = true;
		for (int k = 0; k < p_values.size(); k++) {
			if (!Math::is_finite(p_values[k]) || Math::abs(p_values[k]) > 1e4) {
				return false;
			}
			original = original && p_values[k] == p.values[k];
		}
		const String key = _parameter_key(p_model, p_material, p_name);
		if (original) {
			parameters.erase(key);
		} else {
			parameters[key] = p_values;
		}
		edits["parameters"] = parameters;
		_commit(root, "Change Material: " + p_name, edits, true);
		return true;
	}
	return false;
}

bool EDF6NativeMaterialEditor::replace_texture(const String &p_entry, int p_layer, const String &p_image) {
	EDF6MapProject3D *root = _edited_root();
	const String entry = p_entry.to_lower();
	String error;
	if (!_open(root, error)) {
		_report(error);
		return false;
	}
	if (!entry_by_name.has(entry) || entry_by_name[entry] < 0) {
		_report("the map has no texture " + entry);
		return false;
	}
	// The scene must not depend on a file outside the project.
	const String sha = FileAccess::get_sha256(p_image);
	const String folder = root->get_scene_file_path().get_base_dir().path_join("textures");
	const String copy = folder.path_join(sha.substr(0, 16) + "." + p_image.get_extension().to_lower());
	if (sha.is_empty() || !root->get_scene_file_path().begins_with("res://") || DirAccess::make_dir_recursive_absolute(ProjectSettings::get_singleton()->globalize_path(folder)) != OK) {
		_report("the picture cannot be read, or the scene is not saved in the project");
		return false;
	}
	if (!FileAccess::exists(folder.path_join(".gdignore"))) {
		FileAccess::open(folder.path_join(".gdignore"), FileAccess::WRITE); // not a game resource
	}
	if (!FileAccess::exists(copy) && DirAccess::copy_absolute(p_image, ProjectSettings::get_singleton()->globalize_path(copy)) != OK) {
		_report("the picture could not be copied to the project");
		return false;
	}
	Dictionary edit;
	edit["image"] = copy;
	edit["sha256"] = sha;
	if (_payload(entry, p_layer, edit, error).is_empty()) {
		_report(error);
		return false;
	}
	const String small = entry.get_basename() + ".lod.dds";
	if (entry_by_name.has(small) && entry_by_name[small] >= 0 && _payload(small, p_layer, edit, error).is_empty()) {
		_report(error);
		return false;
	}
	Dictionary edits = _current(root).duplicate(true);
	Dictionary textures = edits.get("textures", Dictionary());
	textures[entry + "|" + itos(p_layer)] = edit;
	edits["textures"] = textures;
	_commit(root, "Replace Texture", edits, false);
	return true;
}

bool EDF6NativeMaterialEditor::reset_texture(const String &p_entry, int p_layer) {
	EDF6MapProject3D *root = _edited_root();
	const String key = p_entry.to_lower() + "|" + itos(p_layer);
	if (!root) {
		return false;
	}
	Dictionary edits = _current(root).duplicate(true);
	Dictionary textures = edits.get("textures", Dictionary());
	if (!textures.has(key)) {
		return false;
	}
	textures.erase(key);
	edits["textures"] = textures;
	_commit(root, "Reset Texture", edits, false);
	return true;
}

bool EDF6NativeMaterialEditor::save_texture(const String &p_entry, int p_layer, const String &p_png) {
	EDF6MapProject3D *root = _edited_root();
	const String entry = p_entry.to_lower();
	String error;
	if (!_open(root, error) || !entry_by_name.has(entry) || entry_by_name[entry] < 0) {
		_report(error.is_empty() ? "the map has no texture " + entry : error);
		return false;
	}
	const Dictionary edits = _current(root);
	Vector<uint8_t> dds = _texture_bytes(entry, edits.get("textures", Dictionary()), error);
	if (dds.is_empty()) {
		dds = _decode(entry_by_name[entry]);
	}
	const EDF6TextureEditCore::Info texture = EDF6TextureEditCore::parse(dds);
	const Ref<Image> image = EDF6TextureEditCore::read_layer(dds, texture, p_layer);
	if (image.is_null() || image->save_png(p_png) != OK) {
		_report(entry + ": " + (texture.valid ? String("the picture could not be saved") : texture.error));
		return false;
	}
	return true;
}

static String _field_entry(Node3D *p_field, bool p_normal) {
	const Dictionary receipt = p_field ? Dictionary(p_field->get_meta(SNAME("edf6_native_field_rab_texture_source_receipt_v1"), Dictionary())) : Dictionary();
	return String(receipt.get(p_normal ? "normal_entry_name" : "color_entry_name", "")).to_lower();
}

void EDF6NativeMaterialEditor::replace_field_texture(Node3D *p_field, int p_layer, bool p_normal) {
	focused = ObjectID();
	dialog->hide();
	_replace_pressed(_field_entry(p_field, p_normal), p_layer);
}

void EDF6NativeMaterialEditor::save_field_texture(Node3D *p_field, int p_layer, bool p_normal) {
	focused = ObjectID();
	dialog->hide();
	_save_pressed(_field_entry(p_field, p_normal), p_layer);
}

void EDF6NativeMaterialEditor::reset_field_texture(Node3D *p_field, int p_layer, bool p_normal) {
	focused = ObjectID();
	dialog->hide();
	reset_texture(_field_entry(p_field, p_normal), p_layer);
}

void EDF6NativeMaterialEditor::open_for_object(ObjectID p_object) {
	EDF6MapObject3D *object = ObjectDB::get_instance<EDF6MapObject3D>(p_object);
	const Array materials = list_materials(object);
	choices.clear();
	material_option->clear();
	for (int i = 0; i < materials.size(); i++) {
		const Dictionary row = materials[i];
		Choice choice;
		choice.model = row["model"];
		choice.material = row["material"];
		choices.push_back(choice);
		material_option->add_item(vformat("%s: material %d (%s)", choice.model, choice.material, String(row["shader"])));
	}
	if (choices.is_empty()) {
		_report("this object has no model in the map file that can be edited");
		return;
	}
	_fill_rows();
	// At the left edge, over the tree: the centre of the 3D view, where the object is, stays free.
	const Window *main = EditorNode::get_singleton()->get_window();
	const Size2i size = Size2(760, 680).max(dialog->get_contents_minimum_size());
	const Point2i corner(16, MAX(0, (main->get_size().y - size.y) / 2));
	dialog->popup(Rect2i(dialog->is_embedded() ? corner : main->get_position() + corner, size));
}

void EDF6NativeMaterialEditor::_material_selected(int p_index) {
	_fill_rows();
}

void EDF6NativeMaterialEditor::_fill_rows() {
	while (rows->get_child_count() > 0) {
		Node *child = rows->get_child(0);
		rows->remove_child(child);
		child->queue_free();
	}
	EDF6MapProject3D *root = _edited_root();
	const int at = material_option->get_selected();
	String error;
	if (at < 0 || at >= (int)choices.size() || !_open(root, error)) {
		return;
	}
	const Choice choice = choices[at];
	const String stem = EDF6StaticMapCore::asset_stem(choice.model).to_lower();
	int users = 0;
	const TypedArray<Node> objects = root->find_children("*", "EDF6MapObject3D", true, false);
	for (int i = 0; i < objects.size(); i++) {
		EDF6MapObject3D *object = Object::cast_to<EDF6MapObject3D>(objects[i]);
		for (int c = 0; object && c < object->get_child_count(); c++) {
			if (Object::cast_to<MeshInstance3D>(object->get_child(c)) && _model_stem(object, object->get_child(c)) == stem) {
				users++;
				break;
			}
		}
	}
	const String scope = _scope(root);
	prune->set_visible(_missing(false));
	release_variant->set_disabled(scope.is_empty());
	if (scope.is_empty()) {
		shared_label->set_text(vformat("Original model (%d placements). Edits affect shared resources. Create a variant first to isolate changes.", users));
	} else {
		const Dictionary active = _current(root);
		shared_label->set_text(vformat("Variant %s  /  %d objects  /  Only this variant changes.", scope, Array(active["paths"]).size()));
	}
	const EDF6StaticMapCore::MdbBuildResult tables = _tables(stem);
	if (choice.material >= tables.materials.size()) {
		return;
	}
	const EDF6StaticMapCore::MdbMaterial &material = tables.materials[choice.material];
	const Dictionary edits = _current(root);
	const Dictionary parameters = edits.get("parameters", Dictionary());
	const Dictionary textures = edits.get("textures", Dictionary());
	for (const EDF6StaticMapCore::MdbParameter &p : material.parameters) {
		const int most = p.type == 0 ? 1 : p.type == 1 ? 2 : 4;
		if (p.type > 2 || p.comp_count < 1 || p.comp_count > most) {
			continue;
		}
		const PackedFloat32Array edited = parameters.get(_parameter_key(choice.model, choice.material, p.name), PackedFloat32Array());
		HBoxContainer *row = memnew(HBoxContainer);
		Label *label = memnew(Label);
		label->set_text(p.name);
		label->set_custom_minimum_size(Size2(210, 0));
		if (p.name == "change_color") {
			label->set_tooltip_text("Parts that have their own colour in the map keep it.");
			label->set_mouse_filter(Control::MOUSE_FILTER_STOP);
		}
		row->add_child(label);
		for (int k = 0; k < p.comp_count; k++) {
			SpinBox *spin = memnew(SpinBox);
			spin->set_min(-100.0);
			spin->set_max(1000.0);
			spin->set_allow_greater(true);
			spin->set_allow_lesser(true);
			spin->set_step(0.001);
			spin->set_custom_arrow_step(0.05);
			spin->set_value_no_signal(edited.size() == p.comp_count ? edited[k] : p.values[k]);
			spin->connect(SceneStringName(value_changed), callable_mp(this, &EDF6NativeMaterialEditor::_value_changed).bind(p.name, k));
			row->add_child(spin);
		}
		if (!edited.is_empty()) {
			Button *reset = memnew(Button);
			reset->set_text("Reset");
			reset->connect(SceneStringName(pressed), callable_mp(this, &EDF6NativeMaterialEditor::_reset_parameter).bind(p.name));
			row->add_child(reset);
		}
		rows->add_child(row);
	}
	_find_users();
	for (const EDF6StaticMapCore::MdbSampler &sampler : material.samplers) {
		for (const EDF6StaticMapCore::MdbTextureRecord &record : tables.textures) {
			const String name = record.filename.replace("\\", "/").get_file().to_lower();
			if (record.index != sampler.texture_index || name.is_empty()) {
				continue;
			}
			HBoxContainer *row = memnew(HBoxContainer);
			TextureRect *icon = memnew(TextureRect);
			icon->set_custom_minimum_size(Size2(64, 64));
			icon->set_expand_mode(TextureRect::EXPAND_IGNORE_SIZE);
			Label *label = memnew(Label);
			label->set_h_size_flags(Control::SIZE_EXPAND_FILL);
			label->set_clip_text(true);
			String text = sampler.slot_name + "\n" + name;
			const bool present = entry_by_name.has(name) && entry_by_name[name] >= 0;
			bool editable = false;
			if (present) {
				Vector<uint8_t> dds = _texture_bytes(name, textures, error);
				if (dds.is_empty()) {
					dds = _decode(entry_by_name[name]);
				}
				const EDF6TextureEditCore::Info texture = EDF6TextureEditCore::parse(dds);
				editable = texture.valid;
				text += "\n" + (texture.valid ? texture.describe() : texture.error) + (scope.is_empty() ? vformat(", %d models", texture_users.has(name) ? texture_users[name].size() : 0) : String(", private copy"));
				const Ref<Image> image = EDF6TextureEditCore::read_layer(dds, texture, 0);
				if (image.is_valid()) {
					image->resize(64, 64, Image::INTERPOLATE_BILINEAR);
					image->convert(Image::FORMAT_RGB8);
					icon->set_texture(ImageTexture::create_from_image(image));
				}
			} else {
				text += "\nnot in this map's RAB";
			}
			label->set_text(text);
			row->add_child(icon);
			row->add_child(label);
			if (editable) {
				Button *replace = memnew(Button);
				replace->set_text("Replace...");
				replace->set_tooltip_text("Use a picture instead. It is scaled to the size of the texture; a picture without alpha keeps the alpha of the original.");
				replace->connect(SceneStringName(pressed), callable_mp(this, &EDF6NativeMaterialEditor::_replace_pressed).bind(name, 0));
				row->add_child(replace);
				Button *save = memnew(Button);
				save->set_text("Save PNG...");
				save->connect(SceneStringName(pressed), callable_mp(this, &EDF6NativeMaterialEditor::_save_pressed).bind(name, 0));
				row->add_child(save);
			}
			if (textures.has(name + "|0")) {
				Button *reset = memnew(Button);
				reset->set_text("Reset");
				reset->connect(SceneStringName(pressed), callable_mp(this, &EDF6NativeMaterialEditor::_reset_texture).bind(name, 0));
				row->add_child(reset);
			}
			rows->add_child(row);
		}
	}
}

void EDF6NativeMaterialEditor::_value_changed(double p_value, const String &p_name, int p_component) {
	EDF6MapProject3D *root = _edited_root();
	const int at = material_option->get_selected();
	if (!root || at < 0 || at >= (int)choices.size()) {
		return;
	}
	const Choice choice = choices[at];
	const EDF6StaticMapCore::MdbBuildResult tables = _tables(EDF6StaticMapCore::asset_stem(choice.model).to_lower());
	const Dictionary parameters = _current(root).get("parameters", Dictionary());
	PackedFloat32Array values = parameters.get(_parameter_key(choice.model, choice.material, p_name), PackedFloat32Array());
	for (int i = 0; values.is_empty() && choice.material < tables.materials.size() && i < tables.materials[choice.material].parameters.size(); i++) {
		const EDF6StaticMapCore::MdbParameter &p = tables.materials[choice.material].parameters[i];
		for (int k = 0; p.name == p_name && k < p.comp_count; k++) {
			values.push_back(p.values[k]);
		}
	}
	if (p_component < values.size()) {
		values.set(p_component, p_value);
		set_parameter(choice.model, choice.material, p_name, values);
	}
}

void EDF6NativeMaterialEditor::_reset_parameter(const String &p_name) {
	EDF6MapProject3D *root = _edited_root();
	const int at = material_option->get_selected();
	if (!root || at < 0 || at >= (int)choices.size()) {
		return;
	}
	Dictionary edits = _current(root).duplicate(true);
	Dictionary parameters = edits.get("parameters", Dictionary());
	parameters.erase(_parameter_key(choices[at].model, choices[at].material, p_name));
	edits["parameters"] = parameters;
	_commit(root, "Reset Material: " + p_name, edits, false);
}

void EDF6NativeMaterialEditor::_replace_pressed(const String &p_entry, int p_layer) {
	pending_entry = p_entry;
	pending_layer = p_layer;
	EDF6Folders::seed(open_dialog, EDF6Folders::ASSETS);
	open_dialog->popup_centered_ratio(0.6);
}

void EDF6NativeMaterialEditor::_save_pressed(const String &p_entry, int p_layer) {
	pending_entry = p_entry;
	pending_layer = p_layer;
	EDF6Folders::seed(save_dialog, EDF6Folders::ASSETS);
	save_dialog->set_current_file(p_entry.get_basename() + (p_layer > 0 ? "_" + itos(p_layer) : String()) + ".png");
	save_dialog->popup_centered_ratio(0.6);
}

void EDF6NativeMaterialEditor::_reset_texture(const String &p_entry, int p_layer) {
	reset_texture(p_entry, p_layer);
}

void EDF6NativeMaterialEditor::_open_selected(const String &p_path) {
	replace_texture(pending_entry, pending_layer, p_path);
}

void EDF6NativeMaterialEditor::_save_selected(const String &p_path) {
	save_texture(pending_entry, pending_layer, p_path);
}

void EDF6NativeMaterialEditor::_report(const String &p_error) {
	if (p_error.is_empty()) {
		return;
	}
	ERR_PRINT("EDF6 materials: " + p_error);
	AcceptDialog *message = memnew(AcceptDialog);
	message->set_title("Materials");
	message->set_text(p_error);
	message->connect(SceneStringName(confirmed), callable_mp((Node *)message, &Node::queue_free));
	message->connect(SNAME("canceled"), callable_mp((Node *)message, &Node::queue_free));
	add_child(message);
	message->popup_centered();
}

bool EDF6NativeMaterialEditor::write_edits(Node *p_root, const String &p_base, List<String> &r_args, String &r_error, const Dictionary &p_placements) {
	EDF6MapProject3D *root = Object::cast_to<EDF6MapProject3D>(p_root);
	if (!root || !root->has_meta(META) || !singleton) {
		return true;
	}
	if (!singleton->_open(root, r_error)) {
		return false;
	}
	const Dictionary all = root->get_meta(META);
	const Dictionary variants = all.get("variants", Dictionary());
	Dictionary bindings;
	Array parameters, textures;
	Array scopes = variants.keys();
	scopes.push_front(String());
	for (const Variant &key : scopes) {
		const String scope = key;
		const Dictionary edits = scope.is_empty() ? all : Dictionary(variants[scope]);
		if (!scope.is_empty()) {
			Dictionary binding;
			Array ids;
			for (const Variant &path : Array(edits["paths"])) {
				if (!p_placements.has(path)) {
					r_error = "Variant " + scope + " lost its placement " + String(path) + ". Restore it or choose Clear missing in Materials for Selection.";
					return false;
				}
				ids.push_back(p_placements[path]);
			}
			binding["indices"] = ids;
			binding["model"] = edits["model"];
			bindings[scope] = binding;
		}
		for (const KeyValue<Variant, Variant> &kv : Dictionary(edits.get("parameters", Dictionary()))) {
			const PackedStringArray key = String(kv.key).split("|");
			if (key.size() != 3) {
				r_error = "stored material changes are damaged";
				return false;
			}
			Dictionary row;
			row["mdb"] = key[0];
			row["material"] = key[1].to_int();
			row["name"] = key[2];
			Array values;
			for (const float value : PackedFloat32Array(kv.value)) {
				values.push_back((double)value);
			}
			row["values"] = values;
			if (!scope.is_empty()) row["variant"] = scope;
			parameters.push_back(row);
		}
		for (const KeyValue<Variant, Variant> &kv : Dictionary(edits.get("textures", Dictionary()))) {
			const String entry = String(kv.key).get_slicec('|', 0);
			const int layer = String(kv.key).get_slicec('|', 1).to_int();
			for (const String &name : { entry, entry.get_basename() + ".lod.dds" }) {
				if (name != entry && (!singleton->entry_by_name.has(name) || singleton->entry_by_name[name] < 0)) {
					continue; // a texture without a small version
				}
				const Vector<uint8_t> payload = singleton->_payload(name, layer, kv.value, r_error);
				if (payload.is_empty()) {
					return false;
				}
				const String path = p_base + vformat(".texture%d.bin", textures.size());
				Ref<FileAccess> file = FileAccess::open(path, FileAccess::WRITE);
				if (file.is_null() || !file->store_buffer(payload.ptr(), payload.size())) {
					r_error = "could not write " + path;
					return false;
				}
				file->close();
				Dictionary row;
				row["entry"] = name;
				row["layer"] = layer;
				row["file"] = path.get_file();
				row["sha256"] = FileAccess::get_sha256(path);
				if (!scope.is_empty()) row["variant"] = scope;
				textures.push_back(row);
			}
		}
	}
	Dictionary document;
	document["format"] = bindings.is_empty() ? "edf6_native_rab_edits_v1" : "edf6_native_rab_edits_v2";
	document["source_rab_sha256"] = root->get_native_source_rab_sha256();
	document["variants"] = bindings;
	document["source_mac_sha256"] = root->get_native_source_mac_sha256();
	document["parameters"] = parameters;
	document["textures"] = textures;
	const String path = p_base + ".rab_edits.json";
	Ref<FileAccess> file = FileAccess::open(path, FileAccess::WRITE);
	if (file.is_null() || !file->store_string(JSON::stringify(document, " ", true, true))) {
		r_error = "could not write " + path;
		return false;
	}
	file->close();
	r_args.push_back("--rab-edits");
	r_args.push_back(path);
	return true;
}

#endif // TOOLS_ENABLED
