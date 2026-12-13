#pragma once

#include <cmath>

// Where a new mission stands its player: on the ground, under the open sky and
// with a way out. The map's own player points can lie inside a building
// (NW_EUROPE01) and some maps have none (NW_RINKAI01: the origin is inside a
// tower). The geometry comes in through the three functions, so the rule can be
// tested without the engine.
namespace EDF6MissionStartSpot {

struct Spot {
	double x = 0, y = 0, z = 0;
	bool moved = false;
	bool open = true; // false: nothing better was found, the caller should say so.
};

constexpr double BODY_RADIUS = 3.0;
constexpr double MAX_STEP = 1.5; // Ground around the player may rise or fall by this.
constexpr double SEARCH_STEP = 4.0;
constexpr double SEARCH_RADIUS = 80.0;
constexpr int MIN_WAYS_OUT = 4; // Of the directions ways_out() looks in. A closed courtyard has none.

// floor(x, z, from_y, y): the highest ground at or under from_y.
// covered(x, z, y): something of the map stands on or hangs over this point.
// ways_out(x, z, y): in how many directions the player can walk away.
template <class Floor, class Covered, class WaysOut>
Spot settle(double p_x, double p_y, double p_z, Floor floor, Covered covered, WaysOut ways_out) {
	Spot spot;
	spot.x = p_x;
	spot.y = p_y;
	spot.z = p_z;
	double ground = 0;
	// The ground just under the point first: in a cave the highest surface is its ceiling.
	if (!(floor(p_x, p_z, p_y + 2.0, ground) && p_y - ground <= 5.0) && !floor(p_x, p_z, 1e6, ground)) {
		return spot; // No ground is known here: leave the point alone.
	}
	auto open = [&](double x, double z, double y) {
		if (covered(x, z, y)) {
			return false;
		}
		for (int i = 0; i < 8; i++) {
			const double a = i * 3.14159265358979 / 4.0;
			const double rx = x + std::cos(a) * BODY_RADIUS;
			const double rz = z + std::sin(a) * BODY_RADIUS;
			double ry = 0;
			if (!floor(rx, rz, y + 3.0, ry) || std::fabs(ry - y) > MAX_STEP || covered(rx, rz, y)) {
				return false;
			}
		}
		return true;
	};
	const bool stands = std::fabs(ground - p_y) <= 0.5;
	if (!stands) {
		spot.y = ground;
		spot.moved = true;
	}
	// Uneven ground alone is no reason to leave the map's own point.
	bool blocked = covered(p_x, p_z, ground);
	for (int i = 0; i < 8 && !blocked; i++) {
		const double a = i * 3.14159265358979 / 4.0;
		blocked = covered(p_x + std::cos(a) * BODY_RADIUS * 0.5, p_z + std::sin(a) * BODY_RADIUS * 0.5, ground);
	}
	if (!blocked) {
		return spot;
	}
	for (double r = SEARCH_STEP; r <= SEARCH_RADIUS; r += SEARCH_STEP) {
		const int steps = r < 20.0 ? 16 : 32;
		for (int i = 0; i < steps; i++) {
			const double a = i * 2.0 * 3.14159265358979 / steps;
			const double x = p_x + std::cos(a) * r;
			const double z = p_z + std::sin(a) * r;
			double y = 0;
			if (floor(x, z, ground + 3.0, y) && std::fabs(y - ground) <= 3.0 && open(x, z, y) && ways_out(x, z, y) >= MIN_WAYS_OUT) {
				spot.x = x;
				spot.y = y;
				spot.z = z;
				spot.moved = true;
				return spot;
			}
		}
	}
	spot.open = false;
	return spot;
}

} // namespace EDF6MissionStartSpot
