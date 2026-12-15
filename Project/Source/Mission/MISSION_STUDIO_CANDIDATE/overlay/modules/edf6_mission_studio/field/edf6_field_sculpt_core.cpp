#include "edf6_field_sculpt_core.h"

#include "core/math/geometry_3d.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/3d/node_3d.h"
#include "servers/rendering/rendering_server.h"

#include <cstring>

static constexpr real_t GRID_CELL = 16.0;

uint64_t EDF6FieldSculptCore::_key(float p_x, float p_z) {
	// +0.0 and -0.0 are the same place but different bits; keep the bits (F2 does too).
	uint32_t x, z;
	memcpy(&x, &p_x, 4);
	memcpy(&z, &p_z, 4);
	return (uint64_t(x) << 32) | z;
}

EDF6FieldSculptCore::Key3D EDF6FieldSculptCore::_key3d(float p_x, float p_y, float p_z) {
	Key3D k;
	memcpy(&k.x, &p_x, 4);
	memcpy(&k.y, &p_y, 4);
	memcpy(&k.z, &p_z, 4);
	return k;
}

static Vector2i _cell(real_t p_x, real_t p_z) {
	return Vector2i((int)Math::floor(p_x / GRID_CELL), (int)Math::floor(p_z / GRID_CELL));
}

static Vector3i _cell3d(real_t p_x, real_t p_y, real_t p_z) {
	return Vector3i((int)Math::floor(p_x / GRID_CELL), (int)Math::floor(p_y / GRID_CELL), (int)Math::floor(p_z / GRID_CELL));
}

void EDF6FieldSculptCore::clear() {
	surfaces.clear();
	points.clear();
	vertex_point.clear();
	vertex_surface.clear();
	tri_points.clear();
	vertical_tris.clear();
	adjacency_start.clear();
	adjacency.clear();
	use_start.clear();
	use.clear();
	point_by_xz.clear();
	grid.clear();
	point_by_xyz.clear();
	grid_3d.clear();
	locked_count = 0;
	cave = false;
	mesh_3d = false;
}

bool EDF6FieldSculptCore::build(Node3D *p_field_root, String &r_error, bool p_force_3d) {
	clear();
	if (!p_field_root) {
		r_error = "no Field mesh";
		return false;
	}
	HashMap<Vector2i, int> receipt_dir_by_loc;
	const Array receipt = p_field_root->get_meta(SNAME("edf6_native_field_surface_source_receipt_v1"), Array());
	for (int i = 0; i < receipt.size(); i++) {
		const Dictionary entry = receipt[i];
		if (entry.has("chunk") && entry.has("surface") && entry.has("fmb_directory_index")) {
			receipt_dir_by_loc.insert(Vector2i(int(entry["chunk"]), int(entry["surface"])), int(entry["fmb_directory_index"]));
		}
	}
	real_t orientation = 0.0;
	int chunk_index = 0;
	for (int c = 0; c < p_field_root->get_child_count(); c++) {
		MeshInstance3D *mi = Object::cast_to<MeshInstance3D>(p_field_root->get_child(c));
		const Ref<ArrayMesh> mesh = mi ? Ref<ArrayMesh>(mi->get_mesh()) : Ref<ArrayMesh>();
		if (mesh.is_null()) {
			continue;
		}
		const int current_chunk = chunk_index++;
		for (int s = 0; s < mesh->get_surface_count(); s++) {
			const uint64_t format = mesh->surface_get_format(s);
			if (format & (Mesh::ARRAY_FLAG_COMPRESS_ATTRIBUTES | Mesh::ARRAY_FLAG_USE_2D_VERTICES)) {
				r_error = "Field mesh does not keep exact vertex positions";
				return false;
			}
			const Array arrays = mesh->surface_get_arrays(s);
			const PackedVector3Array verts = arrays[Mesh::ARRAY_VERTEX];
			const PackedVector3Array normals = arrays[Mesh::ARRAY_NORMAL];
			const PackedInt32Array indices = arrays[Mesh::ARRAY_INDEX];
			if (verts.is_empty() || normals.size() != verts.size() || indices.is_empty() || indices.size() % 3 != 0) {
				r_error = "unsupported Field mesh surface";
				return false;
			}
			Surface surface;
			surface.mesh = mesh;
			surface.index = s;
			HashMap<Vector2i, int>::ConstIterator dir_it = receipt_dir_by_loc.find(Vector2i(current_chunk, s));
			if (dir_it) {
				surface.directory_index = dir_it->value;
			}
			surface.first = vertex_point.size();
			surface.count = verts.size();
			surface.first_tri = tri_points.size() / 3;
			surface.tri_count = indices.size() / 3;
			uint32_t offsets[RSE::ARRAY_MAX];
			uint32_t vertex_stride = 0, attrib_stride = 0, skin_stride = 0;
			RS::get_singleton()->mesh_surface_make_offsets_from_format(format, verts.size(), indices.size(), offsets,
					vertex_stride, surface.normal_stride, attrib_stride, skin_stride);
			// Godot always adds a tangent to a normal, so one record is normal + tangent.
			if (vertex_stride != 12 || surface.normal_stride != 8 || offsets[RSE::ARRAY_TANGENT] != offsets[RSE::ARRAY_NORMAL] + 4) {
				r_error = "unexpected Field vertex layout";
				return false;
			}
			surface.normal_offset = offsets[RSE::ARRAY_NORMAL];
			if (surface.normal_offset != uint32_t(verts.size()) * 12) {
				r_error = "unexpected Field normal layout";
				return false;
			}
			for (int v = 0; v < verts.size(); v++) {
				const Vector3 &p = verts[v];
				const uint64_t key = _key(p.x, p.z);
				HashMap<uint64_t, uint32_t>::Iterator found = point_by_xz.find(key);
				uint32_t id;
				if (found) {
					id = found->value;
					if (points[id].position.y != p.y && !points[id].locked) {
						points[id].locked = true;
						locked_count++;
					}
				} else {
					id = points.size();
					Point point;
					point.position = p;
					point.original_position = p;
					point.original_y = p.y;
					points.push_back(point);
					point_by_xz.insert(key, id);
					grid[_cell(p.x, p.z)].push_back(id);
				}
				vertex_point.push_back(id);
				vertex_surface.push_back(surfaces.size());
				if (v == 0) {
					surface.bounds.position = p;
				} else {
					surface.bounds.expand_to(p);
				}
			}
			for (int i = 0; i < indices.size(); i += 3) {
				for (int k = 0; k < 3; k++) {
					if (indices[i + k] < 0 || indices[i + k] >= verts.size()) {
						r_error = "Field index outside its surface";
						return false;
					}
					tri_points.push_back(vertex_point[surface.first + indices[i + k]]);
				}
				const Vector3 n = (verts[indices[i + 1]] - verts[indices[i]]).cross(verts[indices[i + 2]] - verts[indices[i]]);
				orientation += n.dot(normals[indices[i]]);
			}
			surfaces.push_back(surface);
		}
	}
	if (points.is_empty()) {
		r_error = "the Field has no mesh";
		return false;
	}
	normal_sign = orientation >= 0.0 ? 1.0 : -1.0;
	uint32_t down = 0;
	for (uint32_t t = 0; t < tri_points.size() / 3; t++) {
		const Vector3 &p0 = points[tri_points[t * 3]].position;
		const Vector3 n = (points[tri_points[t * 3 + 1]].position - p0).cross(points[tri_points[t * 3 + 2]].position - p0) * normal_sign;
		const real_t size = n.length_squared();
		if (n.y < 0.0) {
			down++;
		}
		if (size > 1e-12 && n.y * n.y <= (real_t)2e-4 * size) {
			vertical_tris.insert(t);
		}
	}
	// Every open terrain of the game has under 0.5% of such triangles, every cave over 30%.
	cave = down * 10 > tri_points.size() / 3;
	mesh_3d = p_force_3d || cave;
	if (mesh_3d) {
		points.clear();
		vertex_point.clear();
		vertex_surface.clear();
		tri_points.clear();
		vertical_tris.clear();
		point_by_xz.clear();
		grid.clear();
		locked_count = 0;
		for (uint32_t si = 0; si < surfaces.size(); si++) {
			Surface &s = surfaces[si];
			const Array arrays = s.mesh->surface_get_arrays(s.index);
			const PackedVector3Array verts = arrays[Mesh::ARRAY_VERTEX];
			const PackedInt32Array indices = arrays[Mesh::ARRAY_INDEX];
			s.first = vertex_point.size();
			s.first_tri = tri_points.size() / 3;
			for (int v = 0; v < verts.size(); v++) {
				const Vector3 &p = verts[v];
				const Key3D key = _key3d(p.x, p.y, p.z);
				HashMap<Key3D, uint32_t, Key3D>::Iterator found = point_by_xyz.find(key);
				uint32_t id;
				if (found) {
					id = found->value;
				} else {
					id = points.size();
					Point point;
					point.position = p;
					point.original_position = p;
					point.original_y = p.y;
					points.push_back(point);
					point_by_xyz.insert(key, id);
					grid_3d[_cell3d(p.x, p.y, p.z)].push_back(id);
				}
				vertex_point.push_back(id);
				vertex_surface.push_back(si);
			}
			for (int i = 0; i < indices.size(); i++) {
				tri_points.push_back(vertex_point[s.first + indices[i]]);
			}
		}
	}

	const uint32_t n = points.size();
	adjacency_start.resize(n + 1);
	use_start.resize(n + 1);
	memset(adjacency_start.ptr(), 0, sizeof(uint32_t) * (n + 1));
	memset(use_start.ptr(), 0, sizeof(uint32_t) * (n + 1));
	for (uint32_t id : tri_points) {
		adjacency_start[id + 1]++;
	}
	for (uint32_t id : vertex_point) {
		use_start[id + 1]++;
	}
	for (uint32_t i = 0; i < n; i++) {
		adjacency_start[i + 1] += adjacency_start[i];
		use_start[i + 1] += use_start[i];
	}
	adjacency.resize(tri_points.size());
	use.resize(vertex_point.size());
	LocalVector<uint32_t> cursor;
	cursor.resize(n);
	memcpy(cursor.ptr(), adjacency_start.ptr(), sizeof(uint32_t) * n);
	for (uint32_t i = 0; i < tri_points.size(); i++) {
		adjacency[cursor[tri_points[i]]++] = i / 3;
	}
	memcpy(cursor.ptr(), use_start.ptr(), sizeof(uint32_t) * n);
	for (uint32_t i = 0; i < vertex_point.size(); i++) {
		use[cursor[vertex_point[i]]++] = i;
	}
	return true;
}

EDF6FieldSculptCore::Hit EDF6FieldSculptCore::raycast(const Vector3 &p_origin, const Vector3 &p_direction) const {
	Hit best;
	best.distance = 1e20;
	const Vector3 dir = p_direction.normalized();
	for (const Surface &s : surfaces) {
		AABB bounds = s.bounds;
		bounds.grow_by(0.01);
		if (!bounds.has_point(p_origin) && !bounds.intersects_ray(p_origin, dir)) {
			continue;
		}
		for (uint32_t t = s.first_tri; t < s.first_tri + s.tri_count; t++) {
			Vector3 at;
			const Vector3 &p0 = points[tri_points[t * 3]].position;
			const Vector3 &p1 = points[tri_points[t * 3 + 1]].position;
			const Vector3 &p2 = points[tri_points[t * 3 + 2]].position;
			if (!Geometry3D::ray_intersects_triangle(p_origin, dir, p0, p1, p2, &at)) {
				continue;
			}
			const real_t d = p_origin.distance_to(at);
			if (d < best.distance) {
				const Vector3 n = (p1 - p0).cross(p2 - p0) * normal_sign;
				// A cave seen from outside shows its floor through the ceiling, which is drawn from below only.
				// The brush must land on what is seen, not on the unseen side of the ceiling.
				if (mesh_3d && n.dot(dir) > 0.0) {
					continue;
				}
				best.distance = d;
				best.position = at;
				best.normal = n.is_zero_approx() ? Vector3(0, 1, 0) : n.normalized();
				best.valid = true;
			}
		}
	}
	return best;
}

void EDF6FieldSculptCore::_points_in_radius(const Vector3 &p_center, real_t p_radius, LocalVector<uint32_t> &r_ids) const {
	const Vector2i lo = _cell(p_center.x - p_radius, p_center.z - p_radius);
	const Vector2i hi = _cell(p_center.x + p_radius, p_center.z + p_radius);
	const real_t r2 = p_radius * p_radius;
	for (int x = lo.x; x <= hi.x; x++) {
		for (int z = lo.y; z <= hi.y; z++) {
			HashMap<Vector2i, LocalVector<uint32_t>>::ConstIterator cell = grid.find(Vector2i(x, z));
			if (!cell) {
				continue;
			}
			for (uint32_t id : cell->value) {
				const real_t dx = points[id].position.x - p_center.x;
				const real_t dz = points[id].position.z - p_center.z;
				if (dx * dx + dz * dz < r2) {
					r_ids.push_back(id);
				}
			}
		}
	}
}

void EDF6FieldSculptCore::_points_in_radius_3d(const Vector3 &p_center, real_t p_radius, LocalVector<uint32_t> &r_ids) const {
	const Vector3i lo = _cell3d(p_center.x - p_radius, p_center.y - p_radius, p_center.z - p_radius);
	const Vector3i hi = _cell3d(p_center.x + p_radius, p_center.y + p_radius, p_center.z + p_radius);
	const real_t r2 = p_radius * p_radius;
	for (int x = lo.x; x <= hi.x; x++) {
		for (int y = lo.y; y <= hi.y; y++) {
			for (int z = lo.z; z <= hi.z; z++) {
				HashMap<Vector3i, LocalVector<uint32_t>>::ConstIterator cell = grid_3d.find(Vector3i(x, y, z));
				if (!cell) {
					continue;
				}
				for (uint32_t id : cell->value) {
					if (points[id].position.distance_squared_to(p_center) < r2) {
						r_ids.push_back(id);
					}
				}
			}
		}
	}
}

bool EDF6FieldSculptCore::height_at(real_t p_x, real_t p_z, real_t p_search, real_t &r_y) const {
	LocalVector<uint32_t> ids;
	_points_in_radius(Vector3(p_x, 0, p_z), p_search, ids);
	real_t best = 1e20;
	for (uint32_t id : ids) {
		const real_t d = Vector2(points[id].position.x - p_x, points[id].position.z - p_z).length_squared();
		if (d < best) {
			best = d;
			r_y = points[id].position.y;
		}
	}
	return best < 1e20;
}

bool EDF6FieldSculptCore::ground_delta(real_t p_x, real_t p_z, real_t p_y, real_t &r_gap, real_t &r_delta) const {
	bool found = false;
	// Triangles of the small parks have corners 40 m apart; on the other terrains the first circle is enough.
	for (real_t radius = 8.0; !found && radius <= 64.0; radius *= 2.0) {
		LocalVector<uint32_t> ids;
		_points_in_radius(Vector3(p_x, 0, p_z), radius, ids);
		for (uint32_t id : ids) {
			for (uint32_t a = adjacency_start[id]; a < adjacency_start[id + 1]; a++) {
				const Point &p0 = points[tri_points[adjacency[a] * 3]];
				const Point &p1 = points[tri_points[adjacency[a] * 3 + 1]];
				const Point &p2 = points[tri_points[adjacency[a] * 3 + 2]];
				const real_t det = (p1.position.z - p2.position.z) * (p0.position.x - p2.position.x) + (p2.position.x - p1.position.x) * (p0.position.z - p2.position.z);
				if (Math::abs(det) < (real_t)1e-6) {
					continue;
				}
				const real_t u = ((p1.position.z - p2.position.z) * (p_x - p2.position.x) + (p2.position.x - p1.position.x) * (p_z - p2.position.z)) / det;
				const real_t v = ((p2.position.z - p0.position.z) * (p_x - p2.position.x) + (p0.position.x - p2.position.x) * (p_z - p2.position.z)) / det;
				const real_t w = 1.0 - u - v;
				if (MIN(u, MIN(v, w)) < (real_t)-1e-4) {
					continue;
				}
				const real_t gap = Math::abs(u * p0.original_y + v * p1.original_y + w * p2.original_y - p_y);
				if (!found || gap < r_gap) {
					found = true;
					r_gap = gap;
					r_delta = u * (p0.position.y - p0.original_y) + v * (p1.position.y - p1.original_y) + w * (p2.position.y - p2.original_y);
				}
			}
		}
	}
	return found;
}

bool EDF6FieldSculptCore::find_point(float p_x, float p_z, uint32_t &r_id) const {
	HashMap<uint64_t, uint32_t>::ConstIterator found = point_by_xz.find(_key(p_x, p_z));
	if (!found) {
		return false;
	}
	r_id = found->value;
	return true;
}

bool EDF6FieldSculptCore::ground_change(real_t p_x, real_t p_z, const HashMap<uint32_t, float> &p_changes, real_t &r_height, real_t &r_change) const {
	LocalVector<uint32_t> ids;
	for (real_t radius = 4.0; ids.is_empty() && radius <= 64.0; radius *= 2.0) {
		_points_in_radius(Vector3(p_x, 0, p_z), radius, ids);
	}
	HashSet<uint32_t> seen;
	for (uint32_t id : ids) {
		for (uint32_t a = adjacency_start[id]; a < adjacency_start[id + 1]; a++) {
			if (seen.has(adjacency[a])) {
				continue;
			}
			seen.insert(adjacency[a]);
			const uint32_t *tri = &tri_points[adjacency[a] * 3];
			const Vector3 &p0 = points[tri[0]].position;
			const Vector3 &p1 = points[tri[1]].position;
			const Vector3 &p2 = points[tri[2]].position;
			const real_t det = (p1.z - p2.z) * (p0.x - p2.x) + (p2.x - p1.x) * (p0.z - p2.z);
			if (Math::abs(det) < (real_t)1e-6) {
				continue;
			}
			const real_t u = ((p1.z - p2.z) * (p_x - p2.x) + (p2.x - p1.x) * (p_z - p2.z)) / det;
			const real_t v = ((p2.z - p0.z) * (p_x - p2.x) + (p0.x - p2.x) * (p_z - p2.z)) / det;
			const real_t w = 1.0 - u - v;
			if (MIN(u, MIN(v, w)) < (real_t)-1e-4) {
				continue;
			}
			const real_t weight[3] = { u, v, w };
			r_height = u * p0.y + v * p1.y + w * p2.y;
			r_change = 0.0;
			for (int k = 0; k < 3; k++) {
				if (HashMap<uint32_t, float>::ConstIterator c = p_changes.find(tri[k])) {
					r_change += weight[k] * c->value;
				}
			}
			return true;
		}
	}
	return false;
}

// Keeps the corners of a wall together when moving them would squash or fold it.
void EDF6FieldSculptCore::_keep_walls(const LocalVector<uint32_t> &p_ids, LocalVector<float> &r_next) const {
	if (!vertical_tris.is_empty()) {
		HashMap<uint32_t, uint32_t> slot;
		HashSet<uint32_t> walls;
		for (uint32_t i = 0; i < p_ids.size(); i++) {
			slot.insert(p_ids[i], i);
			for (uint32_t a = adjacency_start[p_ids[i]]; a < adjacency_start[p_ids[i] + 1]; a++) {
				if (vertical_tris.has(adjacency[a])) {
					walls.insert(adjacency[a]);
				}
			}
		}
		for (bool again = !walls.is_empty(); again;) {
			again = false;
			for (uint32_t t : walls) {
				Vector3 old_p[3], new_p[3];
				for (int k = 0; k < 3; k++) {
					const uint32_t id = tri_points[t * 3 + k];
					old_p[k] = new_p[k] = points[id].position;
					old_p[k].y = points[id].original_y;
					if (HashMap<uint32_t, uint32_t>::ConstIterator s = slot.find(id)) {
						new_p[k].y = r_next[s->value];
					}
				}
				const Vector3 before = (old_p[1] - old_p[0]).cross(old_p[2] - old_p[0]);
				const Vector3 after = (new_p[1] - new_p[0]).cross(new_p[2] - new_p[0]);
				// Same rule as the FMB writer, with a margin.
				if (after.length_squared() >= before.length_squared() * (real_t)0.06 && before.dot(after) > 0.0) {
					continue;
				}
				for (int k = 0; k < 3; k++) {
					const uint32_t id = tri_points[t * 3 + k];
					HashMap<uint32_t, uint32_t>::ConstIterator s = slot.find(id);
					if (s && r_next[s->value] != points[id].position.y) {
						r_next[s->value] = points[id].position.y;
						again = true;
					}
				}
			}
		}
	}
}

AABB EDF6FieldSculptCore::get_bounds() const {
	AABB box;
	for (uint32_t i = 0; i < points.size(); i++) {
		if (i == 0) {
			box.position = points[i].position;
		} else {
			box.expand_to(points[i].position);
		}
	}
	return box;
}

void EDF6FieldSculptCore::raster(int p_width, int p_height, LocalVector<float> &r_heights) const {
	r_heights.resize(uint32_t(p_width) * p_height);
	for (float &h : r_heights) {
		h = NAN;
	}
	const AABB box = get_bounds();
	const double sx = (p_width - 1) / double(box.size.x), sz = (p_height - 1) / double(box.size.z);
	for (uint32_t t = 0; t + 2 < tri_points.size(); t += 3) {
		double x[3], z[3], y[3];
		for (int k = 0; k < 3; k++) {
			const Vector3 &p = points[tri_points[t + k]].position;
			x[k] = (double(p.x) - box.position.x) * sx;
			z[k] = (double(p.z) - box.position.z) * sz;
			y[k] = p.y;
		}
		const double det = (z[1] - z[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (z[0] - z[2]);
		if (Math::abs(det) < 1e-9) {
			continue; // a wall has no area from above
		}
		const int x1 = MIN(p_width - 1, int(Math::floor(MAX(x[0], MAX(x[1], x[2])) + 1e-4)));
		const int z1 = MIN(p_height - 1, int(Math::floor(MAX(z[0], MAX(z[1], z[2])) + 1e-4)));
		for (int row = MAX(0, int(Math::ceil(MIN(z[0], MIN(z[1], z[2])) - 1e-4))); row <= z1; row++) {
			for (int col = MAX(0, int(Math::ceil(MIN(x[0], MIN(x[1], x[2])) - 1e-4))); col <= x1; col++) {
				const double u = ((z[1] - z[2]) * (col - x[2]) + (x[2] - x[1]) * (row - z[2])) / det;
				const double v = ((z[2] - z[0]) * (col - x[2]) + (x[0] - x[2]) * (row - z[2])) / det;
				const double w = 1.0 - u - v;
				if (MIN(u, MIN(v, w)) < -1e-3) {
					continue;
				}
				const float height = u * y[0] + v * y[1] + w * y[2];
				float &cell = r_heights[uint32_t(row) * p_width + col];
				if (Math::is_nan(cell) || height > cell) {
					cell = height;
				}
			}
		}
	}
}

void EDF6FieldSculptCore::offset_by_raster(const LocalVector<float> &p_delta, int p_width, int p_height, PackedFloat32Array &r_before, PackedFloat32Array &r_after) const {
	const AABB box = get_bounds();
	const double sx = (p_width - 1) / double(box.size.x), sz = (p_height - 1) / double(box.size.z);
	LocalVector<uint32_t> ids;
	LocalVector<float> next;
	for (uint32_t id = 0; id < points.size(); id++) {
		const Vector3 &p = points[id].position;
		if (points[id].locked) {
			continue;
		}
		const double x = (double(p.x) - box.position.x) * sx, z = (double(p.z) - box.position.z) * sz;
		const int x0 = CLAMP(int(x), 0, p_width - 2), z0 = CLAMP(int(z), 0, p_height - 2);
		double sum = 0.0, weight = 0.0;
		for (int k = 0; k < 4; k++) {
			const int cx = x0 + (k & 1), cz = z0 + (k >> 1);
			const float value = p_delta[uint32_t(cz) * p_width + cx];
			const double share = (1.0 - Math::abs(x - cx)) * (1.0 - Math::abs(z - cz));
			if (!Math::is_nan(value) && share > 0.0) { // no ground in this cell
				sum += value * share;
				weight += share;
			}
		}
		if (weight > 0.0 && sum != 0.0) {
			ids.push_back(id);
			next.push_back(p.y + sum / weight);
		}
	}
	_keep_walls(ids, next);
	for (uint32_t i = 0; i < ids.size(); i++) {
		const Vector3 &p = points[ids[i]].position;
		if (next[i] != p.y) {
			r_before.append_array({ p.x, p.z, p.y });
			r_after.append_array({ p.x, p.z, next[i] });
		}
	}
}

Vector3 EDF6FieldSculptCore::_brush_points_3d(const Vector3 &p_center, const Vector3 &p_normal, real_t p_radius, LocalVector<uint32_t> &r_ids, LocalVector<real_t> &r_facing) const {
	LocalVector<uint32_t> ball;
	_points_in_radius_3d(p_center, p_radius, ball);
	HashMap<uint32_t, Vector3> normals;
	const real_t near = p_radius * (real_t)0.35;
	Vector3 facing = p_normal.normalized() * (real_t)0.001;
	for (uint32_t id : ball) {
		const Vector3 n = _point_normal(id);
		normals.insert(id, n);
		if (points[id].position.distance_to(p_center) < near && n.dot(p_normal) > 0.0) {
			facing += n; // one triangle of rough rock says little about the wall
		}
	}
	facing.normalize();
	auto weight = [&](uint32_t p_id) -> real_t {
		HashMap<uint32_t, Vector3>::ConstIterator n = normals.find(p_id);
		return n ? CLAMP((n->value.dot(facing) + (real_t)0.2) / (real_t)0.7, (real_t)0.0, (real_t)1.0) : (real_t)0.0;
	};
	uint32_t first = 0;
	real_t best = 1e20;
	for (uint32_t id : ball) {
		const real_t d = points[id].position.distance_squared_to(p_center);
		if (d < best && weight(id) > 0.0) {
			best = d;
			first = id;
		}
	}
	if (best == (real_t)1e20) {
		return facing;
	}
	HashSet<uint32_t> seen;
	seen.insert(first);
	r_ids.push_back(first);
	for (uint32_t i = 0; i < r_ids.size(); i++) {
		const uint32_t id = r_ids[i];
		r_facing.push_back(weight(id));
		for (uint32_t a = adjacency_start[id]; a < adjacency_start[id + 1]; a++) {
			for (int k = 0; k < 3; k++) {
				const uint32_t other = tri_points[adjacency[a] * 3 + k];
				if (!seen.has(other) && weight(other) > 0.0) {
					seen.insert(other);
					r_ids.push_back(other);
				}
			}
		}
	}
	return facing;
}

// Smooth noise, about -1..1. It hangs on the place, so a second stroke makes the same folds deeper.
real_t EDF6FieldSculptCore::_waves(const Vector3 &p_at, real_t p_length) {
	real_t sum = 0.0;
	const real_t lengths[2] = { p_length, p_length * (real_t)0.45 }, shares[2] = { 1.1, 0.4 };
	for (int octave = 0; octave < 2; octave++) {
		const Vector3 q = p_at / lengths[octave];
		const Vector3 base = q.floor();
		Vector3 t = q - base;
		t = t * t * (Vector3(3, 3, 3) - t * 2.0);
		for (int corner = 0; corner < 8; corner++) {
			const Vector3i o(corner & 1, (corner >> 1) & 1, corner >> 2);
			const uint32_t h = HashMapHasherDefault::hash(Vector3i(base) + o + Vector3i(0, octave * 7919, 0));
			const real_t value = real_t(hash_murmur3_one_32(h) & 0xFFFF) / (real_t)32767.5 - (real_t)1.0;
			sum += shares[octave] * value * (o.x ? t.x : 1.0 - t.x) * (o.y ? t.y : 1.0 - t.y) * (o.z ? t.z : 1.0 - t.z);
		}
	}
	return sum;
}

void EDF6FieldSculptCore::dab(Tool p_tool, const Vector3 &p_center, real_t p_radius, real_t p_amount, real_t p_flatten_y,
		HashSet<uint32_t> &r_changed, HashMap<uint32_t, float> &r_before, real_t p_wave) {
	if (p_radius <= 0.0 || !Math::is_finite(p_amount)) {
		return;
	}
	LocalVector<uint32_t> ids;
	_points_in_radius(p_center, p_radius, ids);
	LocalVector<float> next;
	next.resize(ids.size());
	for (uint32_t i = 0; i < ids.size(); i++) {
		const Point &p = points[ids[i]];
		next[i] = p.position.y;
		if (p.locked) {
			continue;
		}
		const real_t d = Vector2(p.position.x - p_center.x, p.position.z - p_center.z).length() / p_radius;
		const real_t t = 1.0 - d;
		const real_t weight = t * t * (3.0 - 2.0 * t);
		const real_t blend = CLAMP(weight * p_amount, (real_t)0.0, (real_t)1.0);
		switch (p_tool) {
			case TOOL_RAISE:
				next[i] += weight * p_amount;
				break;
			case TOOL_LOWER:
				next[i] -= weight * p_amount;
				break;
			case TOOL_WAVES:
				next[i] += weight * p_amount * _waves(Vector3(p.position.x, 0, p.position.z), p_wave);
				break;
			case TOOL_FLATTEN:
				next[i] = Math::lerp((real_t)next[i], p_flatten_y, blend);
				break;
			case TOOL_SMOOTH: {
				real_t sum = 0.0;
				int count = 0;
				for (uint32_t a = adjacency_start[ids[i]]; a < adjacency_start[ids[i] + 1]; a++) {
					for (int k = 0; k < 3; k++) {
						const uint32_t other = tri_points[adjacency[a] * 3 + k];
						if (other != ids[i]) {
							sum += points[other].position.y;
							count++;
						}
					}
				}
				if (count > 0) {
					next[i] = Math::lerp((real_t)next[i], sum / count, blend);
				}
			} break;
			default:
				break;
		}
	}
	_keep_walls(ids, next);
	for (uint32_t i = 0; i < ids.size(); i++) {
		Point &p = points[ids[i]];
		if (next[i] != p.position.y && Math::is_finite(next[i])) {
			r_before.insert(ids[i], p.position.y);
			p.position.y = next[i];
			r_changed.insert(ids[i]);
		}
	}
}

void EDF6FieldSculptCore::_keep_faces_3d(const LocalVector<uint32_t> &p_ids, LocalVector<Vector3> &r_next) const {
	HashMap<uint32_t, uint32_t> slot;
	HashSet<uint32_t> check;
	for (uint32_t i = 0; i < p_ids.size(); i++) {
		slot.insert(p_ids[i], i);
		if (r_next[i] != points[p_ids[i]].position) {
			for (uint32_t a = adjacency_start[p_ids[i]]; a < adjacency_start[p_ids[i] + 1]; a++) {
				check.insert(adjacency[a]);
			}
		}
	}
	while (!check.is_empty()) {
		HashSet<uint32_t> again;
		for (uint32_t t : check) {
			Vector3 old_p[3], new_p[3];
			for (int k = 0; k < 3; k++) {
				const uint32_t id = tri_points[t * 3 + k];
				HashMap<uint32_t, uint32_t>::ConstIterator s = slot.find(id);
				old_p[k] = points[id].original_position;
				new_p[k] = s ? r_next[s->value] : points[id].position;
			}
			const Vector3 before = (old_p[1] - old_p[0]).cross(old_p[2] - old_p[0]);
			const Vector3 after = (new_p[1] - new_p[0]).cross(new_p[2] - new_p[0]);
			// Same rule as the FMB writer, with a margin.
			if (after.length_squared() >= before.length_squared() * (real_t)0.06 && before.dot(after) > before.length() * after.length() * (real_t)0.02) {
				continue;
			}
			for (int k = 0; k < 3; k++) {
				const uint32_t id = tri_points[t * 3 + k];
				HashMap<uint32_t, uint32_t>::ConstIterator s = slot.find(id);
				if (s && r_next[s->value] != points[id].position) {
					r_next[s->value] = points[id].position;
					for (uint32_t a = adjacency_start[id]; a < adjacency_start[id + 1]; a++) {
						again.insert(adjacency[a]);
					}
				}
			}
		}
		check = again;
	}
}

void EDF6FieldSculptCore::dab_3d(Tool p_tool, const Vector3 &p_center, const Vector3 &p_normal, const Vector3 &p_flatten_pos, const Vector3 &p_flatten_normal,
		real_t p_radius, real_t p_amount, HashSet<uint32_t> &r_changed, HashMap<uint32_t, Vector3> &r_before,
		real_t p_wave, const HashMap<uint32_t, Vector3> *p_stroke_start) {
	if (p_radius <= 0.0 || !Math::is_finite(p_amount)) {
		return;
	}
	LocalVector<uint32_t> ids;
	LocalVector<real_t> facing;
	const Vector3 wall = _brush_points_3d(p_center, p_normal, p_radius, ids, facing);
	LocalVector<Vector3> next;
	next.resize(ids.size());
	const Vector3 flat_n = p_flatten_normal.is_zero_approx() ? Vector3(0, 1, 0) : p_flatten_normal.normalized();
	for (uint32_t i = 0; i < ids.size(); i++) {
		const Point &p = points[ids[i]];
		next[i] = p.position;
		if (p.locked) {
			continue;
		}
		const real_t d = p.position.distance_to(p_center) / p_radius;
		const real_t t = MAX((real_t)0.0, (real_t)1.0 - d);
		const real_t weight = t * t * (3.0 - 2.0 * t) * facing[i];
		const real_t blend = CLAMP(weight * p_amount, (real_t)0.0, (real_t)1.0);
		const Vector3 n = _point_normal(ids[i]);
		switch (p_tool) {
			case TOOL_RAISE:
				next[i] += n * (weight * p_amount);
				break;
			case TOOL_LOWER:
				next[i] -= n * (weight * p_amount);
				break;
			case TOOL_WAVES: {
				const Vector3 to = p.position + wall * (weight * p_amount * _waves(p.original_position, p_wave)); // one way for all points: no bubbles
				HashMap<uint32_t, Vector3>::ConstIterator start = p_stroke_start ? p_stroke_start->find(ids[i]) : HashMap<uint32_t, Vector3>::ConstIterator();
				if (!start || to.distance_to(start->value) <= p_wave / 6.0) { // the folds of the game's caves are not deeper
					next[i] = to;
				}
			} break;
			case TOOL_FLATTEN: {
				const real_t dist = (p.position - p_flatten_pos).dot(flat_n);
				next[i] -= flat_n * (dist * blend);
			} break;
			case TOOL_SMOOTH: {
				Vector3 sum;
				int count = 0;
				for (uint32_t a = adjacency_start[ids[i]]; a < adjacency_start[ids[i] + 1]; a++) {
					for (int k = 0; k < 3; k++) {
						const uint32_t other = tri_points[adjacency[a] * 3 + k];
						if (other != ids[i]) {
							sum += points[other].position;
							count++;
						}
					}
				}
				if (count > 0) {
					const Vector3 avg = sum / count;
					next[i] += n * ((avg - p.position).dot(n) * blend);
				}
			} break;
			default:
				break;
		}
	}
	_keep_faces_3d(ids, next);
	for (uint32_t i = 0; i < ids.size(); i++) {
		Point &p = points[ids[i]];
		if (next[i] != p.position && next[i].is_finite()) {
			r_before.insert(ids[i], p.position);
			p.position = next[i];
			r_changed.insert(ids[i]);
		}
	}
}

Vector3 EDF6FieldSculptCore::_point_normal(uint32_t p_point) const {
	Vector3 sum;
	for (uint32_t a = adjacency_start[p_point]; a < adjacency_start[p_point + 1]; a++) {
		const uint32_t t = adjacency[a] * 3;
		const Vector3 &p0 = points[tri_points[t]].position;
		sum += (points[tri_points[t + 1]].position - p0).cross(points[tri_points[t + 2]].position - p0).normalized();
	}
	sum *= normal_sign;
	return sum.is_zero_approx() ? Vector3(0, 1, 0) : sum.normalized();
}

void EDF6FieldSculptCore::upload(const HashSet<uint32_t> &p_changed) {
	// Normals change for every point sharing a triangle with a moved one.
	HashSet<uint32_t> affected;
	for (uint32_t id : p_changed) {
		for (uint32_t a = adjacency_start[id]; a < adjacency_start[id + 1]; a++) {
			for (int k = 0; k < 3; k++) {
				affected.insert(tri_points[adjacency[a] * 3 + k]);
			}
		}
	}
	HashMap<uint32_t, Vector2i> ranges; // surface -> first/last vertex
	for (uint32_t id : affected) {
		for (uint32_t u = use_start[id]; u < use_start[id + 1]; u++) {
			const uint32_t s = vertex_surface[use[u]];
			const int local = int(use[u] - surfaces[s].first);
			HashMap<uint32_t, Vector2i>::Iterator r = ranges.find(s);
			if (!r) {
				ranges.insert(s, Vector2i(local, local));
			} else {
				r->value.x = MIN(r->value.x, local);
				r->value.y = MAX(r->value.y, local);
			}
		}
	}
	LocalVector<Ref<ArrayMesh>> meshes;
	for (const KeyValue<uint32_t, Vector2i> &kv : ranges) {
		Surface &s = surfaces[kv.key];
		const int first = kv.value.x;
		const int n = kv.value.y - kv.value.x + 1;
		Vector<uint8_t> position_bytes, normal_bytes;
		position_bytes.resize(n * 12);
		normal_bytes.resize(n * 8);
		uint8_t *pw = position_bytes.ptrw();
		uint8_t *nw = normal_bytes.ptrw();
		for (int i = 0; i < n; i++) {
			const uint32_t id = vertex_point[s.first + first + i];
			const Point &point = points[id];
			if (!point.locked) {
				s.bounds.expand_to(point.position);
			}
			const float xyz[3] = { (float)point.position.x, (float)point.position.y, (float)point.position.z };
			memcpy(pw + i * 12, xyz, 12);
			const Vector3 normal = _point_normal(id);
			const Vector2 oct = normal.octahedron_encode();
			// Any vector across the normal will do: Field shaders do not use the tangent.
			const Vector3 tangent = Vector3(normal.z, -normal.x, normal.y).cross(normal).normalized();
			const Vector2 tan = tangent.octahedron_tangent_encode(1.0);
			uint16_t packed[4] = { (uint16_t)CLAMP(oct.x * 65535, 0, 65535), (uint16_t)CLAMP(oct.y * 65535, 0, 65535),
				(uint16_t)CLAMP(tan.x * 65535, 0, 65535), (uint16_t)CLAMP(tan.y * 65535, 0, 65535) };
			if (packed[2] == 0 && packed[3] == 65535) {
				packed[2] = 65535; // same direction; (0, 1) would look like a compressed surface
			}
			memcpy(nw + i * 8, packed, 8);
		}
		// Locked points keep their own per-vertex heights; split the write around them.
		int run = 0;
		for (int i = 0; i <= n; i++) {
			const bool stop = i == n || points[vertex_point[s.first + first + i]].locked;
			if (!stop) {
				continue;
			}
			if (i > run) {
				s.mesh->surface_update_vertex_region(s.index, (first + run) * 12, position_bytes.slice(run * 12, i * 12));
			}
			run = i + 1;
		}
		s.mesh->surface_update_vertex_region(s.index, s.normal_offset + first * 8, normal_bytes);
		if (!meshes.has(s.mesh)) {
			meshes.push_back(s.mesh);
		}
	}
	// Raised ground must not be culled by the stored mesh bounds.
	for (Ref<ArrayMesh> &mesh : meshes) {
		AABB total;
		bool any = false;
		for (const Surface &s : surfaces) {
			if (s.mesh == mesh) {
				total = any ? total.merge(s.bounds) : s.bounds;
				any = true;
			}
		}
		mesh->set_custom_aabb(total);
		mesh->clear_cache(); // the triangles used to find the ground under an object
	}
}

AABB EDF6FieldSculptCore::mesh_bounds(const Ref<Mesh> &p_mesh) {
	const Ref<ArrayMesh> array = p_mesh;
	if (array.is_valid() && array->get_custom_aabb().has_surface()) {
		return array->get_custom_aabb();
	}
	return p_mesh.is_valid() ? p_mesh->get_aabb() : AABB();
}

bool EDF6FieldSculptCore::set_original(float p_x, float p_z, float p_original_y) {
	HashMap<uint64_t, uint32_t>::Iterator found = point_by_xz.find(_key(p_x, p_z));
	if (!found) {
		return false;
	}
	points[found->value].original_y = p_original_y;
	return true;
}

int EDF6FieldSculptCore::apply_heights(const PackedFloat32Array &p_xzy, HashSet<uint32_t> &r_changed) {
	int unknown = 0;
	for (int i = 0; i + 2 < p_xzy.size(); i += 3) {
		HashMap<uint64_t, uint32_t>::Iterator found = point_by_xz.find(_key(p_xzy[i], p_xzy[i + 1]));
		if (!found || points[found->value].locked) {
			unknown++;
			continue;
		}
		if (points[found->value].position.y != p_xzy[i + 2]) {
			points[found->value].position.y = p_xzy[i + 2];
			r_changed.insert(found->value);
		}
	}
	return unknown;
}

PackedFloat32Array EDF6FieldSculptCore::collect_edits() const {
	PackedFloat32Array out;
	for (const Point &p : points) {
		if (!p.locked && p.position.y != p.original_y) {
			out.push_back(p.position.x);
			out.push_back(p.position.z);
			out.push_back(p.original_y);
			out.push_back(p.position.y);
		}
	}
	return out;
}

bool EDF6FieldSculptCore::set_original_xyz(const Vector3 &p_orig, const Vector3 &p_now) {
	HashMap<Key3D, uint32_t, Key3D>::Iterator found = point_by_xyz.find(_key3d(p_orig.x, p_orig.y, p_orig.z));
	if (!found) {
		found = point_by_xyz.find(_key3d(p_now.x, p_now.y, p_now.z));
		if (!found) {
			return false;
		}
		const uint32_t id = found->value;
		point_by_xyz.remove(found);
		found = point_by_xyz.insert(_key3d(p_orig.x, p_orig.y, p_orig.z), id);
	}
	points[found->value].original_position = p_orig;
	points[found->value].original_y = p_orig.y;
	return true;
}

int EDF6FieldSculptCore::apply_xyz(const PackedVector3Array &p_orig_and_new, HashSet<uint32_t> &r_changed) {
	int unknown = 0;
	for (int i = 0; i + 1 < p_orig_and_new.size(); i += 2) {
		const Vector3 &orig = p_orig_and_new[i];
		const Vector3 &target = p_orig_and_new[i + 1];
		HashMap<Key3D, uint32_t, Key3D>::Iterator found = point_by_xyz.find(_key3d(orig.x, orig.y, orig.z));
		if (!found || points[found->value].locked) {
			unknown++;
			continue;
		}
		if (points[found->value].position != target) {
			points[found->value].position = target;
			r_changed.insert(found->value);
		}
	}
	return unknown;
}

PackedVector3Array EDF6FieldSculptCore::collect_xyz_edits() const {
	PackedVector3Array out;
	for (const Point &p : points) {
		if (!p.locked && p.position != p.original_position) {
			out.push_back(p.original_position);
			out.push_back(p.position);
		}
	}
	return out;
}
