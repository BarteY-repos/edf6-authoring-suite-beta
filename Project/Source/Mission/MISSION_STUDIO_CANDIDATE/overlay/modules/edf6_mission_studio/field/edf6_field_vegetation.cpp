#include "edf6_field_vegetation.h"

#include "edf6_dds_array_core.h"
#include "../core/edf6_progress_hook.h"
#include "../core/edf6_rab_core.h"
#include "../core/edf6_static_map_core.h"
#include "../core/edf6_trb_preview_core.h"
#include "core/templates/hash_map.h"
#include "core/templates/hash_set.h"
#include "scene/3d/multimesh_instance_3d.h"
#include "scene/3d/node_3d.h"
#include "scene/resources/multimesh.h"
#include "scene/resources/mesh.h"
#include "scene/resources/material.h"

#include <cstring>

namespace EDF6FieldVegetation {

static constexpr int GROUP_BYTES = 0x28;
static constexpr int TYPE_BYTES = 0x40;
static constexpr int JITTERS = 256;

static bool _range(const Vector<uint8_t> &p_data, int64_t p_at, int64_t p_size) {
	return p_at >= 0 && p_size >= 0 && p_at <= p_data.size() && p_size <= p_data.size() - p_at;
}

static uint32_t _u32(const Vector<uint8_t> &p_data, int64_t p_at) {
	uint32_t v = 0;
	memcpy(&v, p_data.ptr() + p_at, 4);
	return v;
}

static float _f32(const Vector<uint8_t> &p_data, int64_t p_at) {
	float v = 0.0f;
	memcpy(&v, p_data.ptr() + p_at, 4);
	return v;
}

static String _utf16(const Vector<uint8_t> &p_data, int64_t p_at) {
	String out;
	for (int i = 0; i < 512 && _range(p_data, p_at, 2); i++, p_at += 2) {
		const uint16_t c = p_data[p_at] | (p_data[p_at + 1] << 8);
		if (!c) {
			return out;
		}
		out += char32_t(c);
	}
	return String();
}

Table read(const Vector<uint8_t> &p_fmb, const Vector<uint8_t> &p_mapo) {
	Table out;
	if (!_range(p_fmb, 0, 44)) {
		out.error = "FMB header missing";
		return out;
	}
	const int64_t table = _u32(p_fmb, 0x14);
	const int64_t jitter_table = _u32(p_fmb, 0x18);
	const uint32_t jitter_count = _u32(p_fmb, 0x1C);
	if (!_range(p_fmb, table, 8)) {
		out.error = "FMB vegetation table outside the file";
		return out;
	}
	const uint32_t groups = _u32(p_fmb, table);
	if (groups == 0) {
		out.valid = true;
		return out;
	}
	if (groups > 64 || _u32(p_fmb, table + 4) != 8 || jitter_count != JITTERS ||
			!_range(p_fmb, table + 8, int64_t(groups) * GROUP_BYTES) || !_range(p_fmb, jitter_table, JITTERS * 16)) {
		out.error = "unsupported FMB vegetation table";
		return out;
	}
	Vector<int> grass_height_index;
	Vector<int> height_index; // for every plant: its cell's ordinal among all occupied cells
	for (uint32_t g = 0; g < groups; g++) {
		const int64_t at = table + 8 + int64_t(g) * GROUP_BYTES;
		const float cell = _f32(p_fmb, at + 4);
		const uint32_t cols = _u32(p_fmb, at + 8), rows = _u32(p_fmb, at + 12);
		const float ox = _f32(p_fmb, at + 16), oz = _f32(p_fmb, at + 20);
		const uint32_t types = _u32(p_fmb, at + 24);
		const int64_t kinds = at + (int32_t)_u32(p_fmb, at + 28);
		const int64_t jitters = at + (int32_t)_u32(p_fmb, at + 32);
		const int64_t records = at + (int32_t)_u32(p_fmb, at + 36);
		if (!cols || !rows || cols > 8192 || rows > 8192 || types > 254 || !Math::is_finite(cell) || cell <= 0.0f ||
				!Math::is_finite(ox) || !Math::is_finite(oz) || !_range(p_fmb, kinds, int64_t(cols) * rows) ||
				!_range(p_fmb, jitters, int64_t(cols) * rows) || !_range(p_fmb, records, int64_t(types) * TYPE_BYTES)) {
			out.error = "unsupported FMB vegetation grid";
			return out;
		}
		Vector<String> rules;
		Vector<uint32_t> type_kind;
		Vector<Vector3> min_sizes, max_sizes;
		for (uint32_t t = 0; t < types; t++) {
			const int64_t record = records + int64_t(t) * TYPE_BYTES;
			type_kind.push_back(_u32(p_fmb, record));
			min_sizes.push_back(Vector3(_f32(p_fmb, record + 36), _f32(p_fmb, record + 40), _f32(p_fmb, record + 44)));
			max_sizes.push_back(Vector3(_f32(p_fmb, record + 48), _f32(p_fmb, record + 52), _f32(p_fmb, record + 56)));
			const String file = _utf16(p_fmb, record + (int32_t)_u32(p_fmb, record + 8)).to_lower();
			const String ext = file.get_extension();
			rules.push_back(ext == "tree" ? file.get_basename() + ".trb" : (ext == "mls" ? file.get_basename() + ".mlb" : file));
		}
		for (uint32_t i = 0; i < cols * rows; i++) {
			const uint8_t type = p_fmb[kinds + i];
			if (type == 0xFF) {
				continue;
			}
			if (type >= types) {
				out.error = "FMB vegetation cell names an unknown type";
				return out;
			}
			const int ordinal = out.occupied_cells++;
			if (type_kind[type] == 0) {
				out.grass_cells++;
			} else if (type_kind[type] != 1) {
				continue;
			}
			const int64_t jitter = jitter_table + int64_t(p_fmb[jitters + i]) * 16;
			Plant plant;
			plant.rule = rules[type];
			plant.yaw = _f32(p_fmb, jitter);
			plant.position.x = (float(i % cols) + _f32(p_fmb, jitter + 4)) * cell + ox;
			plant.position.z = (float(i / cols) + _f32(p_fmb, jitter + 8)) * cell + oz;
			plant.seed = (g + 1) * 0x9E3779B1u ^ i * 0x85EBCA77u;
			if (!plant.position.is_finite() || !Math::is_finite(plant.yaw)) {
				out.error = "FMB vegetation placement is not finite";
				return out;
			}
			if (type_kind[type] == 0) {
				const float scale = _f32(p_fmb, jitter + 12);
				const Vector3 size = min_sizes[type].lerp(max_sizes[type], scale);
				if (!Math::is_finite(scale) || scale < 0 || scale > 1 || !size.is_finite() ||
						size.x <= 0 || size.y <= 0 || size.z <= 0) {
					continue;
				}
				out.grass.push_back({ plant, size });
				grass_height_index.push_back(ordinal);
			} else {
				out.plants.push_back(plant);
				height_index.push_back(ordinal);
			}
		}
	}
	if (out.occupied_cells == 0) {
		out.valid = true;
		return out;
	}
	// The one {count, 8} block of this size in the MAPO; two would be a guess.
	int64_t base = -1;
	const uint32_t count = out.occupied_cells;
	for (int64_t at = 0; _range(p_mapo, at, 8 + int64_t(count) * 4); at += 4) {
		if (_u32(p_mapo, at) == count && _u32(p_mapo, at + 4) == 8) {
			if (base >= 0) {
				out.error = "MAPO has more than one plant height table for this Field";
				return out;
			}
			base = at + 8;
		}
	}
	if (base < 0) {
		out.error = "MAPO has no plant height table for this Field";
		return out;
	}
	for (int i = 0; i < out.plants.size(); i++) {
		const float y = _f32(p_mapo, base + int64_t(height_index[i]) * 4);
		if (!Math::is_finite(y)) {
			out.error = "MAPO plant height is not finite";
			return out;
		}
		out.plants.write[i].position.y = y;
	}
	for (int i = 0; i < out.grass.size(); i++) {
		const float y = _f32(p_mapo, base + int64_t(grass_height_index[i]) * 4);
		if (!Math::is_finite(y)) {
			out.error = "MAPO grass height is not finite";
			return out;
		}
		out.grass.write[i].plant.position.y = y;
	}
	out.valid = true;
	return out;
}

static Ref<ArrayMesh> _grass_mesh(const Ref<Image> &p_image) {
	Ref<Image> image = p_image;
	if (image.is_valid() && image->get_format() == Image::FORMAT_DXT1) {
		image = image->duplicate();
		EDF6StaticMapCore::decompress_dxt1_punch_through(image);
	}
	Ref<Shader> grass_shader;
	grass_shader.instantiate();
	grass_shader->set_code(
				"shader_type spatial;\n"
				"render_mode cull_disabled, diffuse_lambert, specular_disabled;\n"
				"uniform sampler2D u_albedo : filter_linear_mipmap_anisotropic;\n"
				"void fragment() {\n"
				"\tvec4 tex = texture(u_albedo, UV);\n"
				"\tif (tex.a < 0.8) { discard; }\n"
				"\tALBEDO = tex.rgb * 0.75;\n"
				"\tROUGHNESS = 1.0;\n"
				"}\n");
	Ref<ShaderMaterial> material;
	material.instantiate();
	material->set_shader(grass_shader);
	material->set_shader_parameter(SNAME("u_albedo"), ImageTexture::create_from_image(image));
	PackedVector3Array vertices, normals;
	PackedVector2Array uv;
	PackedInt32Array indices;
	for (int card = 0; card < 2; card++) {
		const Vector3 side = card == 0 ? Vector3(0.5, 0, 0) : Vector3(0, 0, 0.5);
		const Vector3 normal = side.cross(Vector3(0, 1, 0)).normalized();
		vertices.push_back(-side);
		vertices.push_back(side);
		vertices.push_back(side + Vector3(0, 1, 0));
		vertices.push_back(-side + Vector3(0, 1, 0));
		for (int i = 0; i < 4; i++) normals.push_back(normal);
		uv.push_back(Vector2(0, 1));
		uv.push_back(Vector2(1, 1));
		uv.push_back(Vector2(1, 0));
		uv.push_back(Vector2(0, 0));
		for (int i : { 0, 2, 1, 0, 3, 2 }) indices.push_back(card * 4 + i);
	}
	Array arrays;
	arrays.resize(Mesh::ARRAY_MAX);
	arrays[Mesh::ARRAY_VERTEX] = vertices;
	arrays[Mesh::ARRAY_NORMAL] = normals;
	arrays[Mesh::ARRAY_TEX_UV] = uv;
	arrays[Mesh::ARRAY_INDEX] = indices;
	Ref<ArrayMesh> mesh;
	mesh.instantiate();
	mesh->add_surface_from_arrays(Mesh::PRIMITIVE_TRIANGLES, arrays);
	mesh->surface_set_material(0, material);
	return mesh;
}

static void _build_grass(BuildResult &out, const Table &table, const EDF6StaticMapCore::MarcResult &marc,
		const Vector<uint8_t> &p_rab, const EDF6RabCore::FileInfo &rab) {
	if (table.grass.is_empty()) return;
	const int registry = marc.find_block_ci("grass.merge.sgo");
	const int atlas = EDF6RabCore::find_entry_exact(rab, "grass.merge.dds", false);
	if (registry < 0 || atlas < 0) return;
	const Vector<uint8_t> &bytes = marc.blocks[registry].data;
	std::vector<std::pair<std::string, int>> slots;
	if (!EDF6TrbPreview::parse_grass_registry(bytes.ptr(), bytes.size(), slots)) return;
	const auto decoded = EDF6RabCore::decode_entry(p_rab, rab, atlas);
	if (!decoded.valid) return;
	const auto textures = EDF6DdsArrayCore::decode_texture_array(decoded.data);
	if (!textures.valid) return;
	HashMap<String, int> slot_by_name;
	for (const auto &slot : slots) slot_by_name.insert(String::utf8(slot.first.c_str()), slot.second);
	HashMap<int, Ref<ArrayMesh>> meshes;
	struct Batch {
		int slot = -1;
		Vector<Transform3D> transforms;
	};
	HashMap<String, Batch> batches;
	for (const Grass &grass : table.grass) {
		const String name = grass.plant.rule.get_basename();
		if (!slot_by_name.has(name)) continue;
		const int slot = slot_by_name[name];
		if (slot >= textures.cpu_images.size()) continue;
		const Vector3 &pos = grass.plant.position;
		const String key = vformat("Grass_%d_%d_%d", slot, int(Math::floor(pos.x / 32.0)), int(Math::floor(pos.z / 32.0)));
		Batch &batch = batches[key];
		batch.slot = slot;
		batch.transforms.push_back(Transform3D(Basis(Vector3(0, 1, 0), grass.plant.yaw).scaled_local(grass.size), pos));
	}
	for (const KeyValue<String, Batch> &kv : batches) {
		const Batch &batch = kv.value;
		if (!meshes.has(batch.slot)) meshes.insert(batch.slot, _grass_mesh(textures.cpu_images[batch.slot]));
		Ref<MultiMesh> multi;
		multi.instantiate();
		multi->set_transform_format(MultiMesh::TRANSFORM_3D);
		multi->set_mesh(meshes[batch.slot]);
		multi->set_instance_count(batch.transforms.size());
		PackedFloat32Array heights;
		for (int i = 0; i < batch.transforms.size(); i++) {
			multi->set_instance_transform(i, batch.transforms[i]);
			heights.push_back(batch.transforms[i].origin.y);
		}
		auto *node = memnew(MultiMeshInstance3D);
		node->set_name(kv.key);
		node->set_multimesh(multi);
		node->set_visibility_range_end(96.0);
		node->set_meta(SNAME("edf6_grass_batch_center"), batch.transforms[0].origin);
		node->set_meta(SNAME("_edit_lock_"), true);
		node->set_meta(SNAME("edf6_plant_heights"), heights);
		if (!out.root) {
			out.root = memnew(Node3D);
			out.root->set_name("EDF6FieldVegetation");
			out.root->set_meta(SNAME("_edit_lock_"), true);
		}
		out.root->add_child(node);
		out.grass_drawn += batch.transforms.size();
	}
}

BuildResult build(const Vector<uint8_t> &p_mac, const Vector<uint8_t> &p_rab, const Vector<uint8_t> &p_fmb) {
	BuildResult out;
	const EDF6StaticMapCore::MarcResult marc = EDF6StaticMapCore::parse_marc(p_mac);
	const int mapo = marc.valid ? marc.find_block_ci("map.mapo") : -1;
	if (mapo < 0) {
		out.error = "MAC has no map.mapo";
		return out;
	}
	const Table table = read(p_fmb, marc.blocks[mapo].data);
	out.grass_cells = table.grass_cells;
	if (!table.valid) {
		out.error = table.error;
		return out;
	}
	if (table.plants.is_empty() && table.grass.is_empty()) {
		return out;
	}
	const EDF6RabCore::FileInfo rab = EDF6RabCore::parse(p_rab);
	if (!rab.valid) {
		out.error = "RAB: " + rab.error;
		return out;
	}
	HashMap<String, int> entry_by_model;
	for (int i = 0; i < rab.entries.size(); i++) {
		const EDF6RabCore::Entry &e = rab.entries[i];
		if (e.type_name.to_upper() == "MODEL" || e.name.get_extension().to_lower() == "mdb") {
			const String key = EDF6StaticMapCore::asset_stem(e.name).to_lower();
			entry_by_model[key] = entry_by_model.has(key) ? -2 : i;
		}
	}
	struct Choice {
		String model;
		double weight = 0.0;
	};
	HashMap<String, Vector<Choice>> choices_by_rule;
	HashMap<String, Vector<Transform3D>> instances;
	HashMap<String, String> root_by_rule; // the stump every standing tree of this rule has
	for (const Plant &plant : table.plants) {
		if (!choices_by_rule.has(plant.rule)) {
			Vector<Choice> choices;
			const int block = marc.find_block_ci(plant.rule);
			if (block >= 0) {
				const Vector<uint8_t> &bytes = marc.blocks[block].data;
				const EDF6TrbPreview::Result rule = EDF6TrbPreview::parse(bytes.ptr(), bytes.size(), plant.rule.ends_with(".mlb"));
				for (const std::pair<std::string, double> &choice : rule.choices) {
					const String key = EDF6StaticMapCore::asset_stem(String::utf8(choice.first.c_str())).to_lower();
					if (rule.valid && entry_by_model.has(key) && entry_by_model[key] >= 0) {
						choices.push_back({ key, choice.second });
					}
				}
				const String stump = EDF6StaticMapCore::asset_stem(String::utf8(rule.root_model.c_str())).to_lower();
				if (rule.valid && !stump.is_empty() && entry_by_model.has(stump) && entry_by_model[stump] >= 0) {
					root_by_rule.insert(plant.rule, stump);
				}
			}
			choices_by_rule.insert(plant.rule, choices);
		}
		const Vector<Choice> &choices = choices_by_rule[plant.rule];
		double total = 0.0;
		for (const Choice &choice : choices) {
			total += choice.weight;
		}
		if (total <= 0.0) {
			out.unresolved++;
			continue;
		}
		// Stable from run to run, but not the game's own random sequence.
		uint32_t h = plant.seed;
		h ^= h >> 15;
		h *= 0x2C1B3C6Du;
		h ^= h >> 12;
		double pick = double(h) / 4294967296.0 * total;
		int chosen = choices.size() - 1;
		for (int i = 0; i < choices.size(); i++) {
			pick -= choices[i].weight;
			if (pick < 0.0) {
				chosen = i;
				break;
			}
		}
		const Transform3D at(Basis(Vector3(0, 1, 0), plant.yaw), plant.position);
		instances[choices[chosen].model].push_back(at);
		if (root_by_rule.has(plant.rule)) {
			instances[root_by_rule[plant.rule]].push_back(at);
		}
	}
	int built = 0;
	HashSet<String> stumps;
	for (const KeyValue<String, String> &kv : root_by_rule) {
		stumps.insert(kv.value);
	}
	for (const KeyValue<String, Vector<Transform3D>> &kv : instances) {
		edf6_progress(vformat("Plants %d of %d: %s", built + 1, instances.size(), kv.key), float(built) / float(instances.size()));
		built++;
		const EDF6RabCore::DecodeResult decoded = EDF6RabCore::decode_entry(p_rab, rab, entry_by_model[kv.key]);
		EDF6StaticMapCore::MdbBuildResult model;
		if (decoded.valid) {
			model = EDF6StaticMapCore::build_mdb(decoded.data, p_rab, rab);
		}
		if (!model.valid || model.mesh.is_null() || model.surfaces <= 0) {
			out.unresolved += stumps.has(kv.key) ? 0 : kv.value.size();
			continue;
		}
		Ref<MultiMesh> multi;
		multi.instantiate();
		multi->set_transform_format(MultiMesh::TRANSFORM_3D);
		multi->set_mesh(model.mesh);
		multi->set_instance_count(kv.value.size());
		PackedFloat32Array heights;
		for (int i = 0; i < kv.value.size(); i++) {
			multi->set_instance_transform(i, kv.value[i]);
			heights.push_back(kv.value[i].origin.y);
		}
		MultiMeshInstance3D *node = memnew(MultiMeshInstance3D);
		node->set_name(kv.key);
		node->set_multimesh(multi);
		node->set_meta(SNAME("_edit_lock_"), true);
		node->set_meta(SNAME("edf6_plant_heights"), heights);
		if (!out.root) {
			out.root = memnew(Node3D);
			out.root->set_name("EDF6FieldVegetation");
			out.root->set_meta(SNAME("_edit_lock_"), true);
		}
		out.root->add_child(node);
		out.drawn += stumps.has(kv.key) ? 0 : kv.value.size();
	}
	_build_grass(out, table, marc, p_rab, rab);
	if (out.root) {
		out.root->set_meta(SNAME("edf6_vegetation_grass_drawn"), out.grass_drawn);
		out.root->set_meta(SNAME("edf6_vegetation_drawn"), out.drawn);
		out.root->set_meta(SNAME("edf6_vegetation_unresolved"), out.unresolved);
		out.root->set_meta(SNAME("edf6_vegetation_grass_cells"), out.grass_cells);
	}
	return out;
}

} // namespace EDF6FieldVegetation
