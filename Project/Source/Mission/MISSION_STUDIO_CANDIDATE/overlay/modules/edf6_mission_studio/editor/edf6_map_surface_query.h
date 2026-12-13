#pragma once

#include "core/math/aabb.h"
#include "core/math/face3.h"
#include "core/math/geometry_3d.h"
#include "core/math/transform_3d.h"
#include "core/templates/vector.h"

#include <cmath>
#include <limits>

// Internal, authoring-only geometry query shared by Map viewport tools.
// Uses the editor's existing mesh faces and cached local AABB; no physics
// nodes, runtime data, or compiler contracts are involved. Godot's shared
// Geometry3D ray test is double-sided and rejects intersections behind the ray.
namespace EDF6MapSurfaceQuery {

struct Hit {
	Vector3 position;
	Vector3 normal;
	real_t distance = 0.0;
	int triangle_index = -1;
};

static bool raycast_faces(const Vector<Face3> &p_local_faces, const AABB &p_local_bounds,
		const Transform3D &p_world_transform, const Vector3 &p_ray_origin,
		const Vector3 &p_ray_direction, Hit &r_hit) {
	if (p_local_faces.is_empty() || !p_ray_origin.is_finite() || !p_ray_direction.is_finite()) {
		return false;
	}
	const real_t direction_length = p_ray_direction.length();
	if (!std::isfinite((double)direction_length) || direction_length <= CMP_EPSILON ||
			Math::is_zero_approx(p_world_transform.basis.determinant())) {
		return false;
	}
	const Vector3 direction = p_ray_direction / direction_length;
	const Transform3D inverse = p_world_transform.affine_inverse();
	const Vector3 local_origin = inverse.xform(p_ray_origin);
	const Vector3 local_direction = inverse.basis.xform(direction);
	if (!local_origin.is_finite() || !local_direction.is_finite() ||
			!p_local_bounds.intersects_ray(local_origin, local_direction)) {
		return false;
	}
	bool found = false;
	Hit nearest;
	nearest.distance = std::numeric_limits<real_t>::infinity();
	const Basis normal_transform = inverse.basis.transposed();
	for (int i = 0; i < p_local_faces.size(); i++) {
		const Face3 &face = p_local_faces[i];
		const Vector3 &a = face.vertex[0];
		const Vector3 &b = face.vertex[1];
		const Vector3 &c = face.vertex[2];
		if (!a.is_finite() || !b.is_finite() || !c.is_finite()) {
			continue;
		}
		Vector3 local_point;
		if (!Geometry3D::ray_intersects_triangle(local_origin, local_direction, a, b, c, &local_point)) {
			continue;
		}
		const Vector3 world_point = p_world_transform.xform(local_point);
		const real_t distance = (world_point - p_ray_origin).dot(direction);
		if (!world_point.is_finite() || !std::isfinite((double)distance) || distance < 0.0 || distance >= nearest.distance) {
			continue;
		}
		Vector3 normal = normal_transform.xform((b - a).cross(c - a));
		const real_t normal_length = normal.length();
		if (!std::isfinite((double)normal_length) || normal_length <= CMP_EPSILON) {
			continue;
		}
		normal /= normal_length;
		nearest.position = world_point;
		nearest.normal = normal;
		nearest.distance = distance;
		nearest.triangle_index = i;
		found = true;
	}
	if (found) {
		r_hit = nearest;
	}
	return found;
}

} // namespace EDF6MapSurfaceQuery
