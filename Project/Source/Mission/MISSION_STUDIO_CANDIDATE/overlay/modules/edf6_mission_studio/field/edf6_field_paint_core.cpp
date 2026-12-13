#include "edf6_field_paint_core.h"

#include "core/io/file_access.h"
#include "edf6_field_orientation.h"
#include "edf6_field_render_bridge.h"
#include "edf6_field_render_contract.h"
#include "core/templates/pair.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/3d/node_3d.h"
#include "scene/resources/image_texture.h"
#include "scene/resources/mesh.h"

#include <cstring>

static constexpr int MASS = EDF6FieldRenderContract::MASS_STRIDE_BYTES;
static constexpr int LIST = EDF6FieldRenderContract::MATERIAL_ID_LIST_STRIDE_BYTES;

static uint32_t _u32(const uint8_t *p) {
	return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

static void _put_u32(uint8_t *p, uint32_t v) {
	for (int i = 0; i < 4; i++) {
		p[i] = uint8_t(v >> (8 * i));
	}
}

int EDF6FieldPaintCore::Weights::find(int p_material) const {
	for (int i = 0; i < count; i++) {
		if (material[i] == p_material) {
			return i;
		}
	}
	return -1;
}

bool EDF6FieldPaintCore::Weights::operator==(const Weights &p_other) const {
	if (count != p_other.count) {
		return false;
	}
	for (int i = 0; i < count; i++) {
		const int j = p_other.find(material[i]);
		if (j < 0 || p_other.weight[j] != weight[i]) {
			return false;
		}
	}
	return true;
}

void EDF6FieldPaintCore::clear() {
	fmb.clear();
	file = EDF6FmbCore::FileInfo();
	leaves.clear();
	originals.clear();
	own_materials = 0;
	next_layer[0] = next_layer[1] = -1;
}

bool EDF6FieldPaintCore::open(const Vector<uint8_t> &p_fmb, Node3D *p_field_root, bool p_cave, String &r_error) {
	clear();
	const EDF6FmbCore::FileInfo info = EDF6FmbCore::parse_file(p_fmb);
	if (!info.valid || info.materials.is_empty()) {
		r_error = info.valid ? String("the terrain has no materials") : info.error;
		return false;
	}
	LocalVector<Leaf> found;
	for (int c = 0; p_field_root && c < p_field_root->get_child_count(); c++) {
		MeshInstance3D *mi = Object::cast_to<MeshInstance3D>(p_field_root->get_child(c));
		const Ref<Mesh> mesh = mi ? mi->get_mesh() : Ref<Mesh>();
		for (int s = 0; mesh.is_valid() && s < mesh->get_surface_count(); s++) {
			Leaf leaf;
			leaf.material = mesh->surface_get_material(s);
			if (leaf.material.is_null() || leaf.material->get_shader_parameter(SNAME("field_weights0")).get_type() == Variant::NIL) {
				r_error = "the terrain is shown without its materials";
				return false;
			}
			found.push_back(leaf);
		}
	}
	if (found.size() != uint32_t(info.wrappers.size())) {
		r_error = "the shown terrain does not match its FMB";
		return false;
	}
	for (uint32_t i = 0; i < found.size(); i++) {
		found[i].center = info.wrappers[i].center;
		found[i].extents = info.wrappers[i].extents;
	}
	fmb = p_fmb;
	file = info;
	leaves = found;
	cave = p_cave;
	own_materials = file.materials.size();
	return true;
}

bool EDF6FieldPaintCore::_load(uint32_t p_leaf) {
	if (p_leaf >= leaves.size()) {
		return false;
	}
	Leaf &leaf = leaves[p_leaf];
	if (leaf.loaded) {
		return leaf.data.valid;
	}
	leaf.loaded = true;
	leaf.data = EDF6FmbCore::decode_wrapper(fmb, file.wrappers[p_leaf]);
	if (!leaf.data.valid) {
		ERR_PRINT("EDF6 paint: " + leaf.data.error);
		return false;
	}
	leaf.data.vertices.clear();
	leaf.data.normals.clear();
	leaf.data.indices.clear();
	for (int at = 0; at < leaf.data.material_id_lists.size(); at += LIST) {
		int active = 0;
		for (int slot = 0; slot < SLOTS; slot++) {
			const int m = leaf.data.material_id_lists[at + slot];
			if (m != 0xff) {
				leaf.materials.insert(m);
				active++;
			}
		}
		leaf.active = MAX(leaf.active, active);
	}
	const int cells = leaf.data.mass_records.size() / MASS;
	const uint32_t lists = leaf.data.material_id_lists.size() / LIST;
	for (int c = 0; c < cells; c++) {
		if (_u32(leaf.data.mass_records.ptr() + c * MASS) >= lists) {
			leaf.data.valid = false;
			return false;
		}
	}
	return true;
}

static const StringName &_images_meta(int p_kind) {
	static const StringName names[2] = { StringName("edf6_native_field_color_cpu_images"), StringName("edf6_native_field_normal_cpu_images") };
	return names[p_kind];
}

bool EDF6FieldPaintCore::add_material(const Dictionary &p_doc, const String &p_dir, Node3D *p_field, String &r_error) {
	if (!is_open() || !p_field || file.materials.size() >= 255) {
		r_error = "a terrain can name 255 materials at most";
		return false;
	}
	const Dictionary receipt = p_field->get_meta(SNAME("edf6_native_field_rab_texture_source_receipt_v1"), Dictionary());
	Array images[2];
	for (int kind = 0; kind < 2; kind++) {
		images[kind] = Array(p_field->get_meta(_images_meta(kind), Array())).duplicate(false);
		if (next_layer[kind] < 0) {
			next_layer[kind] = receipt.get(kind ? "normal_slice_count" : "color_slice_count", 0);
		}
		if (images[kind].size() < next_layer[kind] || (kind == 0 && images[kind].is_empty())) {
			r_error = "the terrain was loaded without its textures";
			return false;
		}
	}
	int next[2] = { next_layer[0], next_layer[1] };
	HashMap<String, int> layers;
	auto layer = [&](const String &p_name, int p_kind) -> int {
		if (p_name.is_empty() || images[p_kind].is_empty()) {
			return -1;
		}
		if (layers.has(p_name)) {
			return layers[p_name];
		}
		const Ref<Image> like = images[p_kind][0];
		if (next[p_kind] >= images[p_kind].size()) {
			const Vector<uint8_t> data = FileAccess::get_file_as_bytes(p_dir.path_join(p_name.get_file()));
			if (like.is_null() || data.size() != like->get_data().size()) {
				r_error = "a texture of the material has another size";
				return -2;
			}
			images[p_kind].push_back(Image::create_from_data(like->get_width(), like->get_height(), like->has_mipmaps(), like->get_format(), data));
		}
		layers.insert(p_name, next[p_kind]);
		return next[p_kind]++;
	};
	EDF6FmbCore::SourceMaterial material;
	material.raw_paint_mode = MIN((int)p_doc.get("mode", 0), 3);
	material.correction = p_doc.get("correction", 6.0);
	const int first = file.orientations.size();
	Vector<EDF6FmbCore::SourceOrientation> orientations = file.orientations;
	const Array rows = p_doc.get("orientations", Array());
	for (int i = 0; i < rows.size(); i++) {
		const Array v = rows[i];
		if (v.size() != 8) {
			r_error = "the material is damaged";
			return false;
		}
		EDF6FmbCore::SourceOrientation o;
		o.euler_degrees = Vector3(v[0], v[1], v[2]);
		o.scale = Vector3(v[3], v[4], v[5]);
		o.offset = Vector2(v[6], v[7]);
		orientations.push_back(o);
	}
	const Array sets = p_doc.get("sets", Array());
	for (int s = 0; s < 3; s++) {
		material.orientation_pairs[s] = Vector2i(-1, -1);
		material.color_indices[s] = material.multiplier_indices[s] = material.normal_indices[s] = -1;
		if (s >= sets.size() || sets[s].get_type() != Variant::DICTIONARY) {
			continue;
		}
		const Dictionary set = sets[s];
		const Array pair = set.get("pair", Array());
		if (pair.size() != 2) {
			r_error = "the material is damaged";
			return false;
		}
		material.orientation_pairs[s] = Vector2i((int)pair[0] < 0 ? -1 : first + (int)pair[0], (int)pair[1] < 0 ? -1 : first + (int)pair[1]);
		material.color_indices[s] = layer(set.get("color", ""), 0);
		material.multiplier_indices[s] = layer(set.get("multiplier", ""), 0);
		material.normal_indices[s] = layer(set.get("normal", ""), 1);
		if (material.color_indices[s] == -2 || material.multiplier_indices[s] == -2 || material.normal_indices[s] == -2) {
			return false;
		}
	}
	file.orientations = orientations;
	file.materials.push_back(material);
	for (int kind = 0; kind < 2; kind++) {
		next_layer[kind] = next[kind];
		if (!images[kind].is_empty()) {
			p_field->set_meta(_images_meta(kind), images[kind]);
		}
	}
	return true;
}

bool EDF6FieldPaintCore::refresh_surface(Node3D *p_field, String &r_error) {
	const EDF6FieldOrientation::BuildResult rows = EDF6FieldOrientation::build_gpu_rows(file.orientations);
	if (!rows.valid) {
		r_error = rows.error;
		return false;
	}
	const Vector<EDF6FieldRenderBridge::MaterialSpec> specs = EDF6FmbCore::build_material_specs(file);
	HashMap<Ref<Shader>, String> codes;
	for (const Leaf &leaf : leaves) {
		const Ref<Shader> shader = leaf.material->get_shader();
		if (shader.is_null() || codes.has(shader)) {
			continue;
		}
		// What the shader was built for shows in its source.
		const String code = shader->get_code();
		const int variant = !code.contains("field_normal_array") ? EDF6FieldRenderContract::NORMAL_PATH_GEOMETRY
																 : (code.contains("float nf=") ? EDF6FieldRenderContract::NORMAL_PATH_DISTANCE_TO_GEOMETRY : EDF6FieldRenderContract::NORMAL_PATH_SAMPLED);
		const EDF6FieldRenderBridge::ShaderBuildResult built = EDF6FieldRenderBridge::build_shader_source(specs, rows.rows, variant,
				code.contains("source_color") ? EDF6FieldRenderBridge::COLOR_TRANSFER_SRGB : EDF6FieldRenderBridge::COLOR_TRANSFER_LINEAR);
		if (!built.valid) {
			r_error = built.error;
			return false;
		}
		codes.insert(shader, built.source);
	}
	Ref<Texture2DArray> arrays[2];
	for (int kind = 0; kind < 2; kind++) {
		const Array saved = p_field->get_meta(_images_meta(kind), Array());
		Vector<Ref<Image>> images;
		for (int i = 0; i < saved.size(); i++) {
			images.push_back(saved[i]);
		}
		if (images.is_empty()) {
			continue;
		}
		arrays[kind].instantiate();
		if (arrays[kind]->create_from_images(images) != OK) {
			r_error = "the terrain textures could not be shown";
			return false;
		}
	}
	for (KeyValue<Ref<Shader>, String> &kv : codes) {
		if (kv.key->get_code() != kv.value) {
			Ref<Shader>(kv.key)->set_code(kv.value);
		}
	}
	for (Leaf &leaf : leaves) {
		leaf.material->set_shader_parameter(SNAME("field_color_array"), arrays[0]);
		if (arrays[1].is_valid()) {
			leaf.material->set_shader_parameter(SNAME("field_normal_array"), arrays[1]);
		}
	}
	return true;
}

// The writer's rule (choose_row, widen): the leaf's own shader row, another of the same variant with room, or a wider one.
bool EDF6FieldPaintCore::_accepts(const Leaf &p_leaf, int p_material) const {
	return p_leaf.materials.has(p_material) || _fits(p_leaf, p_leaf.materials, p_leaf.active, p_material);
}

bool EDF6FieldPaintCore::_fits(const Leaf &p_leaf, const HashSet<int> &p_materials, int p_active, int p_material) const {
	const uint32_t needed = MAX((uint32_t)p_materials.size() + (p_materials.has(p_material) ? 0 : 1), (uint32_t)p_active);
	uint32_t mask = 1u << MIN(file.materials[p_material].raw_paint_mode, 2u);
	for (int m : p_materials) {
		if (m < file.materials.size()) {
			mask |= 1u << MIN(file.materials[m].raw_paint_mode, 2u);
		}
	}
	if (needed > uint32_t(SLOTS) || p_leaf.data.config_index >= uint32_t(file.shader_configs.size())) {
		return false;
	}
	bool widens = true;
	for (const EDF6FmbCore::ShaderConfigRow &row : file.shader_configs) {
		widens = widens && row.value[4] == 0 && row.value[5] == 0 && row.value[6] == 0;
	}
	if (widens) {
		return true;
	}
	const EDF6FmbCore::ShaderConfigRow &own = file.shader_configs[p_leaf.data.config_index];
	for (const EDF6FmbCore::ShaderConfigRow &row : file.shader_configs) {
		if (row.value[0] < needed || ((mask | own.value[1]) & ~row.value[1]) != 0) {
			continue;
		}
		bool same = true;
		for (int k = 2; k < EDF6FmbCore::SHADER_CONFIG_DWORDS; k++) {
			same = same && row.value[k] == own.value[k];
		}
		if (same) {
			return true;
		}
	}
	return false;
}

static bool _over(const Vector3 &p_center, const Vector3 &p_extents, const Vector3 &p_at, real_t p_radius, bool p_cave) {
	return Math::abs(p_at.x - p_center.x) <= p_extents.x + p_radius && Math::abs(p_at.z - p_center.z) <= p_extents.z + p_radius &&
			(!p_cave || Math::abs(p_at.y - p_center.y) <= p_extents.y + p_radius);
}

// A tile holds only as many materials as its shader row. When it is full, the one that shows least in it gives way
// to the others there, also along the edge it shares with the next tiles.
bool EDF6FieldPaintCore::_make_room(uint32_t p_leaf, int p_material, HashSet<uint32_t> &r_leaves, Points &r_before) {
	Leaf &leaf = leaves[p_leaf];
	const int nx = leaf.data.mass_divisions.x;
	const int nz = leaf.data.mass_divisions.y;
	const uint32_t points = (nx + 1) * (nz + 1);
	HashMap<int, int> shown;
	HashSet<int> used;
	for (uint32_t i = 0; i < points; i++) {
		const Weights w = _point(leaf, i);
		for (int k = 0; k < w.count; k++) {
			shown[w.material[k]] += w.weight[k];
			used.insert(w.material[k]);
		}
	}
	if (_fits(leaf, used, 0, p_material)) {
		leaf.materials = used; // Lists name more than is shown; the writer drops that as well.
		leaf.active = 0;
		return true;
	}
	Vector<Pair<int, int>> order;
	for (const KeyValue<int, int> &kv : shown) {
		if (kv.key != p_material) {
			order.push_back(Pair<int, int>(kv.value, kv.key));
		}
	}
	order.sort_custom<PairSort<int, int>>();
	for (const Pair<int, int> &candidate : order) {
		const int victim = candidate.second;
		HashSet<int> rest(used);
		rest.erase(victim);
		if (!_fits(leaf, rest, 0, p_material)) {
			continue;
		}
		struct Change {
			uint32_t leaf = 0;
			uint32_t point = 0;
			Weights old, next;
		};
		LocalVector<Change> changes;
		bool possible = true;
		for (uint32_t i = 0; i < points && possible; i++) {
			Change change;
			change.leaf = p_leaf;
			change.point = i;
			change.old = _point(leaf, i);
			if (change.old.find(victim) < 0) {
				continue;
			}
			int sum = 0;
			for (int k = 0; k < change.old.count; k++) {
				sum += change.old.material[k] == victim ? 0 : change.old.weight[k];
			}
			int left = 255;
			int largest = 0;
			for (int k = 0; k < change.old.count; k++) {
				const int weight = change.old.material[k] == victim || sum == 0 ? 0 : 255 * change.old.weight[k] / sum;
				if (weight > 0) {
					change.next.material[change.next.count] = change.old.material[k];
					change.next.weight[change.next.count] = weight;
					largest = weight > change.next.weight[largest] ? change.next.count : largest;
					change.next.count++;
					left -= weight;
				}
			}
			if (change.next.count == 0) {
				change.next.material[change.next.count++] = p_material;
				change.next.weight[0] = 255;
			} else {
				change.next.weight[largest] += left;
			}
			changes.push_back(change);
			const int ix = i % (nx + 1);
			const int iz = i / (nx + 1);
			if (ix > 0 && iz > 0 && ix < nx && iz < nz) {
				continue;
			}
			// The same point of the neighbours.
			const real_t x = leaf.data.mass_origin.x + ix * leaf.data.mass_size.x;
			const real_t z = leaf.data.mass_origin.y + iz * leaf.data.mass_size.y;
			for (uint32_t n = 0; n < leaves.size() && possible; n++) {
				if (n == p_leaf || !_over(leaves[n].center, leaves[n].extents, Vector3(x, leaf.center.y, z), 0.05, cave) || !_load(n)) {
					continue;
				}
				const Leaf &other = leaves[n];
				const real_t ox = (x - other.data.mass_origin.x) / other.data.mass_size.x;
				const real_t oz = (z - other.data.mass_origin.y) / other.data.mass_size.y;
				const int jx = (int)Math::round(ox);
				const int jz = (int)Math::round(oz);
				if (Math::abs(ox - jx) > 0.02 || Math::abs(oz - jz) > 0.02 || jx < 0 || jz < 0 || jx > other.data.mass_divisions.x || jz > other.data.mass_divisions.y) {
					continue;
				}
				Change same = change;
				same.leaf = n;
				same.point = jz * (other.data.mass_divisions.x + 1) + jx;
				same.old = _point(other, same.point);
				if (same.old == change.old) {
					for (int k = 0; k < same.next.count; k++) {
						possible = possible && _accepts(other, same.next.material[k]);
					}
					changes.push_back(same);
				}
			}
		}
		if (!possible) {
			continue;
		}
		for (const Change &change : changes) {
			const uint64_t key = (uint64_t(change.leaf) << 32) | change.point;
			if (_set(change.leaf, change.point, change.next)) {
				if (!r_before.has(key)) {
					r_before.insert(key, change.old);
				}
				r_leaves.insert(change.leaf);
			}
		}
		leaf.materials = rest;
		leaf.active = 0;
		return true;
	}
	return false;
}

EDF6FieldPaintCore::Weights EDF6FieldPaintCore::_point(const Leaf &p_leaf, uint32_t p_point) const {
	Weights out;
	const int nx = p_leaf.data.mass_divisions.x;
	const int nz = p_leaf.data.mass_divisions.y;
	const int ix = p_point % (nx + 1);
	const int iz = p_point / (nx + 1);
	if (iz > nz) {
		return out;
	}
	const int cx = MIN(ix, nx - 1);
	const int cz = MIN(iz, nz - 1);
	const uint8_t *mass = p_leaf.data.mass_records.ptr() + (cz * nx + cx) * MASS;
	const uint8_t *ids = p_leaf.data.material_id_lists.ptr() + _u32(mass) * LIST;
	const uint8_t *weights = mass + 16 + 16 * ((iz - cz) * 2 + (ix - cx));
	for (int slot = 0; slot < SLOTS; slot++) {
		if (weights[slot] == 0 || ids[slot] == 0xff) {
			continue;
		}
		const int at = out.find(ids[slot]);
		if (at >= 0) {
			out.weight[at] = MIN(255, int(out.weight[at]) + weights[slot]);
		} else {
			out.material[out.count] = ids[slot];
			out.weight[out.count++] = weights[slot];
		}
	}
	return out;
}

bool EDF6FieldPaintCore::_set(uint32_t p_leaf, uint32_t p_point, const Weights &p_weights) {
	Leaf &leaf = leaves[p_leaf];
	const int nx = leaf.data.mass_divisions.x;
	const int nz = leaf.data.mass_divisions.y;
	if (p_point >= uint32_t((nx + 1) * (nz + 1)) || p_weights.count == 0) {
		return false;
	}
	const int ix = p_point % (nx + 1);
	const int iz = p_point / (nx + 1);
	struct Cell {
		int index = 0;
		Weights corners[4];
	};
	LocalVector<Cell> cells;
	for (int z = MAX(0, iz - 1); z <= MIN(nz - 1, iz); z++) {
		for (int x = MAX(0, ix - 1); x <= MIN(nx - 1, ix); x++) {
			Cell cell;
			cell.index = z * nx + x;
			HashSet<int> needed;
			for (int k = 0; k < 4; k++) {
				const uint32_t point = (z + k / 2) * (nx + 1) + x + (k & 1);
				cell.corners[k] = point == p_point ? p_weights : _point(leaf, point);
				for (int i = 0; i < cell.corners[k].count; i++) {
					needed.insert(cell.corners[k].material[i]);
				}
			}
			if (needed.size() > uint32_t(SLOTS)) {
				return false; // before anything is written
			}
			cells.push_back(cell);
		}
	}
	const uint64_t key = (uint64_t(p_leaf) << 32) | p_point;
	if (!originals.has(key)) {
		originals.insert(key, _point(leaf, p_point));
	}
	for (int i = 0; i < p_weights.count; i++) {
		leaf.materials.insert(p_weights.material[i]);
	}
	for (const Cell &cell : cells) {
		uint8_t row[LIST];
		memcpy(row, leaf.data.material_id_lists.ptr() + _u32(leaf.data.mass_records.ptr() + cell.index * MASS) * LIST, LIST);
		// Keep the cell's list when it has every material, else the materials in use, in the list's order.
		bool enough = true;
		Weights all;
		for (const Weights &corner : cell.corners) {
			for (int i = 0; i < corner.count; i++) {
				if (all.find(corner.material[i]) < 0) {
					all.material[all.count++] = corner.material[i];
				}
				enough = enough && memchr(row, corner.material[i], SLOTS) != nullptr;
			}
		}
		if (!enough) {
			uint8_t next[LIST];
			memset(next, 0xff, LIST);
			int n = 0;
			for (int slot = 0; slot < SLOTS; slot++) {
				if (row[slot] != 0xff && all.find(row[slot]) >= 0 && !memchr(next, row[slot], n)) {
					next[n++] = row[slot];
				}
			}
			for (int i = 0; i < all.count; i++) {
				if (!memchr(next, all.material[i], n)) {
					next[n++] = all.material[i];
				}
			}
			memcpy(row, next, LIST);
		}
		int index = -1;
		for (int at = 0; at < leaf.data.material_id_lists.size() && index < 0; at += LIST) {
			if (memcmp(leaf.data.material_id_lists.ptr() + at, row, LIST) == 0) {
				index = at / LIST;
			}
		}
		if (index < 0) {
			index = leaf.data.material_id_lists.size() / LIST;
			leaf.data.material_id_lists.resize((index + 1) * LIST);
			memcpy(leaf.data.material_id_lists.ptrw() + index * LIST, row, LIST);
		}
		uint8_t *mass = leaf.data.mass_records.ptrw() + cell.index * MASS;
		_put_u32(mass, index);
		memset(mass + 16, 0, 64);
		for (int k = 0; k < 4; k++) {
			for (int i = 0; i < cell.corners[k].count; i++) {
				const uint8_t *slot = (const uint8_t *)memchr(row, cell.corners[k].material[i], SLOTS);
				mass[16 + 16 * k + int(slot - row)] = cell.corners[k].weight[i];
			}
		}
	}
	return true;
}

int EDF6FieldPaintCore::pick(const Vector3 &p_at) {
	for (uint32_t i = 0; i < leaves.size(); i++) {
		if (!_over(leaves[i].center, leaves[i].extents, p_at, 0.01, cave) || !_load(i)) {
			continue;
		}
		const Leaf &leaf = leaves[i];
		const int ix = (int)Math::round((p_at.x - leaf.data.mass_origin.x) / leaf.data.mass_size.x);
		const int iz = (int)Math::round((p_at.z - leaf.data.mass_origin.y) / leaf.data.mass_size.y);
		if (ix < 0 || iz < 0 || ix > leaf.data.mass_divisions.x || iz > leaf.data.mass_divisions.y) {
			continue;
		}
		const Weights w = _point(leaf, iz * (leaf.data.mass_divisions.x + 1) + ix);
		int best = -1;
		for (int k = 0; k < w.count; k++) {
			best = best < 0 || w.weight[k] > w.weight[best] ? k : best;
		}
		if (best >= 0) {
			return w.material[best];
		}
	}
	return -1;
}

int EDF6FieldPaintCore::dab(const Vector3 &p_center, real_t p_radius, int p_material, real_t p_amount, HashSet<uint32_t> &r_leaves, Points &r_before) {
	int refused = 0;
	if (p_material < 0 || p_material >= file.materials.size() || p_radius <= 0.0 || !Math::is_finite(p_amount)) {
		return refused;
	}
	for (uint32_t i = 0; i < leaves.size(); i++) {
		if (!_over(leaves[i].center, leaves[i].extents, p_center, p_radius, cave) || !_load(i)) {
			continue;
		}
		Leaf &leaf = leaves[i];
		const int nx = leaf.data.mass_divisions.x;
		const int nz = leaf.data.mass_divisions.y;
		const int x0 = MAX(0, (int)Math::ceil((p_center.x - p_radius - leaf.data.mass_origin.x) / leaf.data.mass_size.x));
		const int x1 = MIN(nx, (int)Math::floor((p_center.x + p_radius - leaf.data.mass_origin.x) / leaf.data.mass_size.x));
		const int z0 = MAX(0, (int)Math::ceil((p_center.z - p_radius - leaf.data.mass_origin.y) / leaf.data.mass_size.y));
		const int z1 = MIN(nz, (int)Math::floor((p_center.z + p_radius - leaf.data.mass_origin.y) / leaf.data.mass_size.y));
		if (x0 > x1 || z0 > z1) {
			continue;
		}
		if (!_accepts(leaf, p_material) && !_make_room(i, p_material, r_leaves, r_before)) {
			refused++;
			continue;
		}
		for (int iz = z0; iz <= z1; iz++) {
			for (int ix = x0; ix <= x1; ix++) {
				const real_t dx = leaf.data.mass_origin.x + ix * leaf.data.mass_size.x - p_center.x;
				const real_t dz = leaf.data.mass_origin.y + iz * leaf.data.mass_size.y - p_center.z;
				const real_t d = Math::sqrt(dx * dx + dz * dz) / p_radius;
				if (d >= 1.0) {
					continue;
				}
				// Full strength in the inner half, then a smooth edge.
				const real_t edge = CLAMP((real_t)((1.0 - d) * 2.0), (real_t)0.0, (real_t)1.0);
				const real_t t = CLAMP((real_t)(p_amount * edge * edge * (3.0 - 2.0 * edge)), (real_t)0.0, (real_t)1.0);
				const uint32_t point = iz * (nx + 1) + ix;
				const Weights old = _point(leaf, point);
				int sum = 0;
				for (int k = 0; k < old.count; k++) {
					sum += old.weight[k];
				}
				Weights next;
				real_t kept[SLOTS];
				for (int k = 0; k < old.count; k++) {
					next.material[k] = old.material[k];
					kept[k] = sum > 0 ? (real_t)((1.0 - t) * old.weight[k] / sum) : (real_t)0.0;
				}
				next.count = old.count;
				int target = next.find(p_material);
				if (target < 0) {
					if (next.count == SLOTS) {
						continue;
					}
					target = next.count++;
					next.material[target] = p_material;
					kept[target] = 0.0;
				}
				if (t * 255.0 < 0.5 && sum > 0) {
					continue; // the far edge: nothing visible, and rounding must not add up
				}
				// The game's quantization is floor(w * 255); what it loses goes to the painted material,
				// so that repeated dabs converge and small weights disappear.
				int rest = 255;
				for (int k = 0; k < next.count; k++) {
					next.weight[k] = k == target ? 0 : (uint8_t)Math::floor(kept[k] * 255.0);
					rest -= next.weight[k];
				}
				next.weight[target] = rest;
				Weights packed;
				for (int k = 0; k < next.count; k++) {
					if (next.weight[k] > 0) {
						packed.material[packed.count] = next.material[k];
						packed.weight[packed.count++] = next.weight[k];
					}
				}
				if (packed == old) {
					continue;
				}
				const uint64_t key = (uint64_t(i) << 32) | point;
				if (_set(i, point, packed)) {
					if (!r_before.has(key)) {
						r_before.insert(key, old);
					}
					r_leaves.insert(i);
				}
			}
		}
	}
	return refused;
}

void EDF6FieldPaintCore::upload(const HashSet<uint32_t> &p_leaves) {
	for (uint32_t i : p_leaves) {
		Leaf &leaf = leaves[i];
		const EDF6FieldRenderBridge::LocalSlotTransport transport = EDF6FieldRenderBridge::build_local_slot_transport(
				leaf.data.mass_records, leaf.data.material_id_lists, leaf.data.mass_divisions);
		if (!transport.valid || !EDF6FieldRenderBridge::update_shader_material(leaf.material, transport)) {
			ERR_PRINT("EDF6 paint: the terrain preview could not be updated. " + transport.error);
		}
	}
}

EDF6FieldPaintCore::Weights EDF6FieldPaintCore::get(uint64_t p_key) {
	const uint32_t leaf = p_key >> 32;
	return _load(leaf) ? _point(leaves[leaf], uint32_t(p_key)) : Weights();
}

bool EDF6FieldPaintCore::apply(const PackedInt32Array &p_points, const PackedByteArray &p_weights, HashSet<uint32_t> &r_leaves) {
	if (p_points.size() % 2 != 0 || p_points.size() / 2 * SLOTS * 2 != p_weights.size()) {
		return false;
	}
	bool ok = true;
	for (int i = 0; i < p_points.size() / 2; i++) {
		Weights w;
		const uint8_t *row = p_weights.ptr() + i * SLOTS * 2;
		for (int k = 0; k < SLOTS; k++) {
			if (row[SLOTS + k] == 0) {
				continue;
			}
			if (row[k] >= file.materials.size()) {
				w.count = 0;
				break;
			}
			w.material[w.count] = row[k];
			w.weight[w.count++] = row[SLOTS + k];
		}
		if (p_points[i * 2] < 0 || p_points[i * 2 + 1] < 0 || !_load(p_points[i * 2]) || !_set(p_points[i * 2], p_points[i * 2 + 1], w)) {
			ok = false;
			continue;
		}
		r_leaves.insert(p_points[i * 2]);
	}
	return ok;
}

void EDF6FieldPaintCore::append(uint64_t p_key, const Weights &p_weights, PackedInt32Array &r_points, PackedByteArray &r_weights) {
	r_points.push_back(int32_t(p_key >> 32));
	r_points.push_back(int32_t(uint32_t(p_key)));
	const int at = r_weights.size();
	r_weights.resize(at + SLOTS * 2);
	uint8_t *row = r_weights.ptrw() + at;
	memset(row, 0, SLOTS * 2);
	for (int i = 0; i < p_weights.count; i++) {
		row[i] = p_weights.material[i];
		row[SLOTS + i] = p_weights.weight[i];
	}
}

void EDF6FieldPaintCore::collect(PackedInt32Array &r_points, PackedByteArray &r_weights) {
	for (const KeyValue<uint64_t, Weights> &kv : originals) {
		const Weights now = get(kv.key);
		if (!(now == kv.value)) {
			append(kv.key, now, r_points, r_weights);
		}
	}
}
