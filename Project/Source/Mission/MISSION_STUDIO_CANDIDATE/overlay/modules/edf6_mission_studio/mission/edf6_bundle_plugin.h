#pragma once

#include "core/string/ustring.h"
#include "core/variant/variant.h"

// A DLL that Mod Platform runs for a Bundle ("runtime_plugins" in bundle.json). The file is only read here, never run.
class EDF6BundlePlugin {
public:
	static constexpr int MAX_PLUGINS = 64;

	struct Info {
		int64_t size = 0;
		PackedStringArray needs; // DLLs it loads
		String debug_library; // one that only development PCs have
	};

	// Mod Platform takes only DLLs for 64-bit Windows that have the function EML6_Load. It stops the start of the game for any other.
	static bool inspect(const String &p_path, Info &r_info, String &r_error);
};
