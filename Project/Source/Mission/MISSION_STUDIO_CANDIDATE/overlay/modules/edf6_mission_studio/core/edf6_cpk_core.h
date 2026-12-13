#pragma once

#include "core/string/ustring.h"
#include "core/templates/vector.h"

namespace EDF6CpkCore {

struct Entry {
    String virtual_path;
    uint64_t offset = 0;
    uint64_t packed_size = 0;
    uint64_t extracted_size = 0;
    int64_t id = -1;
    bool compressed = false;
};

struct Index {
    String source_path;
    Vector<Entry> entries;
    uint64_t toc_offset = 0;
    uint64_t content_offset = 0;
    uint64_t declared_files = 0;
    bool cpk_utf_encrypted = false;
    bool toc_utf_encrypted = false;
    bool valid = false;
    String error;
};

struct ReadResult {
    Vector<uint8_t> data;
    bool valid = false;
    String error;
};

static constexpr int FIND_NOT_FOUND = -1;
static constexpr int FIND_AMBIGUOUS = -2;

Index index_file(const String &p_path);
int find_entry_exact(const Index &p_index, const String &p_virtual_path, bool p_case_sensitive = false);
ReadResult read_entry(const Index &p_index, int p_entry_index);

} // namespace EDF6CpkCore
