#pragma once

#include "core/math/aabb.h"
#include "core/math/vector2i.h"
#include "core/math/vector3i.h"
#include "core/templates/hash_map.h"
#include "core/templates/hash_set.h"
#include "core/templates/local_vector.h"
#include "core/variant/variant.h"
#include "scene/resources/mesh.h"

class Node3D;

// F3: height brush over the *native* Field mesh of an editable imported scene.
// The points are the original FMB vertices; only Y moves and the X/Z float32 bits are the
// identity that F2 (`edf6_native_field_height_points_v1`) addresses. Duplicate vertices at
// one X/Z (seams between leaves) are one point, so a stroke can never split a seam. An X/Z
// with several original heights (cliff/overhang) is locked.
class EDF6FieldSculptCore {
public:
	enum Tool { TOOL_RAISE, TOOL_LOWER, TOOL_SMOOTH, TOOL_FLATTEN, TOOL_WAVES, TOOL_MAX };

	struct Hit {
		Vector3 position; // mesh-local
		Vector3 normal = Vector3(0, 1, 0); // mesh-local
		real_t distance = 0.0;
		bool valid = false;
	};

private:
	struct Key3D {
		uint32_t x = 0;
		uint32_t y = 0;
		uint32_t z = 0;
		bool operator==(const Key3D &p_other) const { return x == p_other.x && y == p_other.y && z == p_other.z; }
		static uint32_t hash(const Key3D &p_k) {
			uint32_t h = hash_murmur3_one_32(p_k.x);
			h = hash_murmur3_one_32(p_k.y, h);
			return hash_fmix32(hash_murmur3_one_32(p_k.z, h));
		}
	};
	struct Surface {
		Ref<ArrayMesh> mesh;
		int index = 0;
		int directory_index = -1; // NAT-14.2I: FMB directory_index from source receipt
		uint32_t first = 0; // in vertex_point
		uint32_t count = 0;
		uint32_t first_tri = 0;
		uint32_t tri_count = 0;
		uint32_t normal_offset = 0;
		uint32_t normal_stride = 0;
		AABB bounds;
	};
	struct Point {
		Vector3 position;
		Vector3 original_position;
		float original_y = 0.0f;
		bool locked = false;
	};
	LocalVector<Surface> surfaces;
	LocalVector<Point> points;
	LocalVector<uint32_t> vertex_point;
	LocalVector<uint32_t> vertex_surface;
	LocalVector<uint32_t> tri_points; // three point ids per triangle
	HashSet<uint32_t> vertical_tris; // walls seen edge-on from above; the FMB writer may refuse to squash them
	LocalVector<uint32_t> adjacency_start, adjacency; // point -> triangles
	LocalVector<uint32_t> use_start, use; // point -> vertices
	HashMap<uint64_t, uint32_t> point_by_xz;
	HashMap<Vector2i, LocalVector<uint32_t>> grid;
	HashMap<Key3D, uint32_t, Key3D> point_by_xyz;
	HashMap<Vector3i, LocalVector<uint32_t>> grid_3d;
	real_t normal_sign = 1.0;
	int locked_count = 0;
	bool cave = false;
	bool mesh_3d = false;

	static uint64_t _key(float p_x, float p_z);
	static Key3D _key3d(float p_x, float p_y, float p_z);
	void _points_in_radius(const Vector3 &p_center, real_t p_radius, LocalVector<uint32_t> &r_ids) const;
	void _points_in_radius_3d(const Vector3 &p_center, real_t p_radius, LocalVector<uint32_t> &r_ids) const;
	// The points of the surface under the brush: joined to `p_center` inside the ball and facing the same way. The opposite
	// wall, the ceiling and a tunnel behind thin rock are in the ball too, but the brush must not move them.
	// Returns the way they face.
	Vector3 _brush_points_3d(const Vector3 &p_center, const Vector3 &p_normal, real_t p_radius, LocalVector<uint32_t> &r_ids, LocalVector<real_t> &r_facing) const;
	static real_t _waves(const Vector3 &p_at, real_t p_length);
	Vector3 _point_normal(uint32_t p_point) const;
	// The same for the 3D brush: no triangle may collapse or turn over against the original terrain.
	void _keep_faces_3d(const LocalVector<uint32_t> &p_ids, LocalVector<Vector3> &r_next) const;
	void _keep_walls(const LocalVector<uint32_t> &p_ids, LocalVector<float> &r_next) const;

public:
	void clear();
	// Mesh::get_aabb() keeps the size the ground had before it was sculpted.
	static AABB mesh_bounds(const Ref<Mesh> &p_mesh);
	bool build(Node3D *p_field_root, String &r_error, bool p_force_3d = false);
	int get_point_count() const { return points.size(); }
	int get_locked_count() const { return locked_count; }
	int get_surface_count() const { return surfaces.size(); }
	int get_surface_directory_index(int p_surface) const { return (p_surface >= 0 && p_surface < (int)surfaces.size()) ? surfaces[p_surface].directory_index : -1; }
	// A height brush would move the floor and the ceiling of a cave together; 3D mesh mode sculpts along normals.
	bool is_cave() const { return cave; }
	bool is_mesh_3d() const { return mesh_3d; }
	Hit raycast(const Vector3 &p_origin, const Vector3 &p_direction) const;
	bool height_at(real_t p_x, real_t p_z, real_t p_search, real_t &r_y) const;
	// The ground over X/Z that was nearest to height `p_y` on the original terrain: how far it was and how it has moved since.
	bool ground_delta(real_t p_x, real_t p_z, real_t p_y, real_t &r_gap, real_t &r_delta) const;
	// Ground height and its change under X/Z for a set of point changes (after - before).
	bool ground_change(real_t p_x, real_t p_z, const HashMap<uint32_t, float> &p_changes, real_t &r_height, real_t &r_change) const;
	bool find_point(float p_x, float p_z, uint32_t &r_id) const;
	AABB get_bounds() const;
	// Heights seen from above on a grid over the bounds: row 0 = lowest Z, column 0 = lowest X, NaN = no ground.
	void raster(int p_width, int p_height, LocalVector<float> &r_heights) const;
	// The [x, z, y] triples that moving the ground by such a grid changes. Locked points and walls are kept.
	void offset_by_raster(const LocalVector<float> &p_delta, int p_width, int p_height, PackedFloat32Array &r_before, PackedFloat32Array &r_after) const;
	// One dab. `p_amount` is metres at the centre for raise/lower and a 0..1 blend for the
	// others. `r_before` receives the height each changed point had before this dab.
	void dab(Tool p_tool, const Vector3 &p_center, real_t p_radius, real_t p_amount, real_t p_flatten_y,
			HashSet<uint32_t> &r_changed, HashMap<uint32_t, float> &r_before, real_t p_wave = 12.0);
	// 3D mesh dab (caves and non-FMB model ground): displaces along vertex normal and preserves exact XYZ seams.
	// `p_stroke_start` holds where the points of this stroke began; Waves stops at a sixth of the wave length from there.
	void dab_3d(Tool p_tool, const Vector3 &p_center, const Vector3 &p_normal, const Vector3 &p_flatten_pos, const Vector3 &p_flatten_normal,
			real_t p_radius, real_t p_amount, HashSet<uint32_t> &r_changed, HashMap<uint32_t, Vector3> &r_before,
			real_t p_wave = 12.0, const HashMap<uint32_t, Vector3> *p_stroke_start = nullptr);
	void upload(const HashSet<uint32_t> &p_changed);

	Vector3 get_position(uint32_t p_id) const { return points[p_id].position; }
	Vector3 get_original_position(uint32_t p_id) const { return points[p_id].original_position; }
	bool set_original(float p_x, float p_z, float p_original_y);
	// [x, z, y] triples; returns how many do not name an editable point (never guessed).
	int apply_heights(const PackedFloat32Array &p_xzy, HashSet<uint32_t> &r_changed);
	// [x, z, original_y, y] for every point that differs from the original.
	PackedFloat32Array collect_edits() const;
	// The saved mesh may already hold the moved point: then it is found at `p_now` and gets its original place back.
	bool set_original_xyz(const Vector3 &p_orig, const Vector3 &p_now);
	// Pairs of [orig_xyz, new_xyz]; returns how many do not name a point in 3D mode.
	int apply_xyz(const PackedVector3Array &p_orig_and_new, HashSet<uint32_t> &r_changed);
	// Pairs of [orig_xyz, cur_xyz] for every point that differs from the original.
	PackedVector3Array collect_xyz_edits() const;
};
