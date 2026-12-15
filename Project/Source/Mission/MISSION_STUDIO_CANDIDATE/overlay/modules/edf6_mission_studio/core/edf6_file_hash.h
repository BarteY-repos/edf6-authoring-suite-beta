#pragma once

#include "core/string/ustring.h"

// SHA-256 of a file, remembered for this session as long as the file did not change. Validate, Build and Publish ask for
// the same map files many times. The file system's own change stamp decides, not the date that programs can set; where
// there is none, or a program has the file open for writing, the file is read every time.
namespace EDF6FileHash {

String sha256(const String &p_path); // lower case; empty when the file cannot be read
uint64_t files_read(); // how many times a file was really read

} // namespace EDF6FileHash
