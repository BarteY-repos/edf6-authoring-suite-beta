#pragma once

// Read-only native EDF6 weather environment for the editor preview:
// - weathers.dsgo (inside <MAP>_<PRESET>.MAE) parsed to the same Dictionary
//   schema the preview already consumes from extracted .weathers.json files;
// - one cube of a DX10 DDS cube array (BC6H local environment, BC7 sky) loaded
//   from the matching weather RAB as a Godot Cubemap (top mip only).
// Ported from this repository's own weather_source_v1/weather_dsgo.py parser;
// format facts from the project's knowledge sources. No third-party code.
// Never writes or mutates native files.

#include "core/string/ustring.h"
#include "core/templates/vector.h"
#include "core/variant/dictionary.h"
#include "scene/resources/image_texture.h"

namespace EDF6NativeWeatherEnv {

// Parses a DSGO/OGSD blob into {"format":"DSGO","variables":[...]} nodes with
// {"type": double|string|ptr|extra, "value": ..., "name"?: ...}. Bounded.
Dictionary parse_dsgo(const Vector<uint8_t> &p_data, String &r_error);

// Reads a MAE (MARC) file and returns the parsed weathers.dsgo root.
Dictionary load_weathers_from_mae(const String &p_mae_path, String &r_error);

// Loads cube p_cube_index (0-based) of a DX10 cube-array DDS entry in a RAB.
// Supports BC6H (DXGI 95/96) and BC7 (DXGI 98/99). Top mip only.
Ref<Cubemap> load_cubemap_from_rab(const String &p_rab_path, const String &p_entry_name, int p_cube_index, int &r_cube_count, String &r_error);

} // namespace EDF6NativeWeatherEnv
