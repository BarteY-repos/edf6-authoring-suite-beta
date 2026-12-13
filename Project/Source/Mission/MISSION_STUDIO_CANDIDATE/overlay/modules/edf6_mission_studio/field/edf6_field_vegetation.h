#pragma once

#include "core/math/vector3.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"

class Node3D;

// Field vegetation is not placed in the MAPB: the FMB's table 2 says what grows in which cell,
// table 3 holds the jitter, and the MAPO stores one world height per occupied cell (groups in
// order, cells row-major). Trees, shrubs and small objects (kind 1) are read here; grass cards
// (kind 0) retain their species, approximate dimensions and position.
namespace EDF6FieldVegetation {

struct Plant {
	String rule; // "<name>.trb" or "<name>.mlb" block of the MAC
	Vector3 position;
	real_t yaw = 0.0; // radians; the game's sign convention is not verified
	uint32_t seed = 0;
};

struct Grass {
	Plant plant;
	Vector3 size;
};

struct Table {
	Vector<Plant> plants;
	Vector<Grass> grass;
	int grass_cells = 0;
	int occupied_cells = 0;
	bool valid = false;
	String error;
};

Table read(const Vector<uint8_t> &p_fmb, const Vector<uint8_t> &p_mapo);

struct BuildResult {
	Node3D *root = nullptr; // null when nothing could be drawn
	int drawn = 0;
	int unresolved = 0;
	int grass_drawn = 0;
	int grass_cells = 0;
	String error;
};

// Preview only: one MultiMesh per base model, unowned by any scene and never saved. Leaf cards,
// sway, distance billboards and the game's own random choice are not reproduced.
BuildResult build(const Vector<uint8_t> &p_mac, const Vector<uint8_t> &p_rab, const Vector<uint8_t> &p_fmb);

} // namespace EDF6FieldVegetation
