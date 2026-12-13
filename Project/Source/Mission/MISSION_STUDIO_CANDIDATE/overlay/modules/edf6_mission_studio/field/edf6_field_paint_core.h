#pragma once

#include "core/templates/hash_map.h"
#include "core/templates/hash_set.h"
#include "core/templates/local_vector.h"
#include "core/variant/variant.h"
#include "edf6_fmb_core.h"
#include "scene/resources/material.h"

class Node3D;

// P3b: material brush over the Mass grid of a native Field FMB. A point is one corner of the grid
// of one geometry leaf (`iz * (nx + 1) + ix`); all cells around it and the same place in a
// neighbouring leaf carry the same weights. The rules a leaf must keep are the ones the writer
// (native_field_paint.py) enforces; a leaf whose shader row cannot take one more material is
// skipped and counted.
class EDF6FieldPaintCore {
public:
	static constexpr int SLOTS = 12;
	struct Weights {
		uint8_t material[SLOTS];
		uint8_t weight[SLOTS];
		int count = 0;
		int find(int p_material) const;
		bool operator==(const Weights &p_other) const;
	};
	typedef HashMap<uint64_t, Weights> Points; // leaf << 32 | point

private:
	struct Leaf {
		EDF6FmbCore::DecodedLeaf data;
		Ref<ShaderMaterial> material;
		Vector3 center, extents;
		HashSet<int> materials;
		int active = 0;
		bool loaded = false;
	};
	Vector<uint8_t> fmb;
	EDF6FmbCore::FileInfo file;
	LocalVector<Leaf> leaves;
	Points originals; // of every point that was ever set
	int next_layer[2] = { -1, -1 }; // colour, normal
	bool cave = false;
	int own_materials = 0;

	bool _load(uint32_t p_leaf);
	bool _accepts(const Leaf &p_leaf, int p_material) const;
	bool _fits(const Leaf &p_leaf, const HashSet<int> &p_materials, int p_active, int p_material) const;
	bool _make_room(uint32_t p_leaf, int p_material, HashSet<uint32_t> &r_leaves, Points &r_before);
	Weights _point(const Leaf &p_leaf, uint32_t p_point) const;
	bool _set(uint32_t p_leaf, uint32_t p_point, const Weights &p_weights);

public:
	void clear();
	bool is_open() const { return !leaves.is_empty(); }
	bool open(const Vector<uint8_t> &p_fmb, Node3D *p_field_root, bool p_cave, String &r_error);
	int get_material_count() const { return file.materials.size(); }
	// Materials of the FMB itself; the ones behind them were added from other maps.
	int get_own_count() const { return own_materials; }
	// A material read by native_field_materials.py (`material.json`) and its layers in `p_dir`. New layers go behind
	// `p_field`'s saved ones; a scene that was saved with them keeps them and needs no files.
	bool add_material(const Dictionary &p_doc, const String &p_dir, Node3D *p_field, String &r_error);
	// Shows the added materials: the shaders and the texture arrays of every leaf.
	bool refresh_surface(Node3D *p_field, String &r_error);
	int get_color_slice(int p_material) const { return file.materials[p_material].color_indices[0]; }
	int get_normal_slice(int p_material) const { return file.materials[p_material].normal_indices[0]; }
	Ref<ShaderMaterial> get_surface_material() const { return leaves.is_empty() ? Ref<ShaderMaterial>() : leaves[0].material; }
	// The strongest material at a place, -1 when there is none.
	int pick(const Vector3 &p_at);
	// Blends `p_material` in by `p_amount` (0..1 at the centre). Returns how many leaves cannot take it.
	int dab(const Vector3 &p_center, real_t p_radius, int p_material, real_t p_amount, HashSet<uint32_t> &r_leaves, Points &r_before);
	void upload(const HashSet<uint32_t> &p_leaves);
	Weights get(uint64_t p_key);
	// [leaf, point] pairs and 24 bytes (12 materials, 12 weights; weight 0 = unused) each; false when one is not a point.
	bool apply(const PackedInt32Array &p_points, const PackedByteArray &p_weights, HashSet<uint32_t> &r_leaves);
	static void append(uint64_t p_key, const Weights &p_weights, PackedInt32Array &r_points, PackedByteArray &r_weights);
	// Every point that differs from the file.
	void collect(PackedInt32Array &r_points, PackedByteArray &r_weights);
	const Points &get_originals() const { return originals; }
};
