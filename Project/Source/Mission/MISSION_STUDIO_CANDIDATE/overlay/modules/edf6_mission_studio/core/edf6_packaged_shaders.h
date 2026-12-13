#pragma once

#include "core/string/ustring.h"

namespace EDF6PackagedShaders {

String profile_for_shader(const String &p_native_shader_name);
bool is_shader_supported(const String &p_native_shader_name);
String get_shader_source(const String &p_shader_or_profile_name);

} // namespace EDF6PackagedShaders
