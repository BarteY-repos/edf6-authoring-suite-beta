#pragma once

#include <cstdint>

namespace edf6_mission_numeric_policy {

// Native mission count fields are positive integer quantities. Mission Studio must
// not invent a gameplay upper bound where the native/compiler contract has none.
inline constexpr bool valid_spawn_count(std::int64_t p_count) {
    return p_count >= 1;
}

} // namespace edf6_mission_numeric_policy
