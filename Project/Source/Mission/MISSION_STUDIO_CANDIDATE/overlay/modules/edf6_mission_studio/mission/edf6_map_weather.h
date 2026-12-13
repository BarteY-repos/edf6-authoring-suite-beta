#pragma once

#include "core/string/ustring.h"
#include "core/templates/hash_set.h"
#include "core/templates/vector.h"

// A mission names a weather and the game loads MAP/<family>_<weather>.MAE for
// it. When that file does not exist the game crashes while loading the mission.
// Map copies keep only the weathers chosen at their build, and one game map
// (NW_SEIYU_NIGHT) has no FINE at all.
class EDF6MapWeather {
public:
	// "ig_map01_cloudy.mae" of "IG_MAP01" -> "cloudy"; empty for any other file.
	static String of_file(const String &p_file, const String &p_family) {
		const String file = p_file.replace("\\", "/").get_file().to_lower();
		const String prefix = p_family.to_lower() + "_";
		if (p_family.is_empty() || !file.begins_with(prefix) || !file.ends_with(".mae")) {
			return String();
		}
		const String weather = file.substr(prefix.length(), file.length() - prefix.length() - 4);
		return weather.contains("_") ? String() : weather; // NW_SEIYU must not take the files of NW_SEIYU_NIGHT.
	}

	static Vector<String> available(const Vector<String> &p_files, const String &p_family) {
		HashSet<String> seen;
		Vector<String> names;
		for (const String &file : p_files) {
			const String weather = of_file(file, p_family);
			if (!weather.is_empty() && !seen.has(weather)) {
				seen.insert(weather);
				names.push_back(weather);
			}
		}
		names.sort();
		return names;
	}

	// The weather of a new mission: FINE when the map has it.
	static String for_new_mission(const Vector<String> &p_files, const String &p_family) {
		const Vector<String> names = available(p_files, p_family);
		return names.is_empty() || names.has("fine") ? String("fine") : names[0];
	}
};
