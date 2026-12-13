#pragma once

#include "core/object/ref_counted.h"
#include "core/string/ustring.h"
#include "core/templates/hash_map.h"
#include "core/templates/vector.h"

namespace EDF6RabCore {

static constexpr int FIND_NOT_FOUND = -1;
static constexpr int FIND_AMBIGUOUS = -2;

static constexpr uint32_t SSA_HEADER_BYTES = 0x28;
static constexpr uint32_t SSA_ENTRY_BYTES = 0x20;

struct Entry {
    String name;
    String type_name;
    uint32_t compressed_size = 0;
    uint32_t type_index = 0;
    uint32_t hd = 0;
    uint32_t ft1 = 0;
    uint32_t ft2 = 0;
    uint32_t data_offset = 0;
    uint32_t z = 0;
};

// A texture decoded from one RAB entry, shared by every model read from that RAB.
struct SharedTexture {
    Ref<RefCounted> texture;
    int width = 0;
    int height = 0;
    int decoded_bytes = 0;
    String decoded_sha256;
};

struct FileInfo {
    mutable HashMap<int, SharedTexture> shared_textures;
    HashMap<int, Vector<uint8_t>> decode_overrides; // entries a preview shows with other contents
    uint32_t version = 0;
    uint32_t content_start = 0;
    uint32_t max_compressed_size = 0;
    uint32_t max_decompressed_size = 0;
    uint32_t info_offset = 0;
    uint32_t names_offset = 0;
    uint32_t type_table_offset = 0;
    Vector<String> types;
    Vector<Entry> entries;
    bool valid = false;
    String error;
};

struct DecodeResult {
    Vector<uint8_t> data;
    bool valid = false;
    String error;
};

FileInfo parse(const Vector<uint8_t> &p_data);
int find_entry_exact(const FileInfo &p_file, const String &p_name, bool p_case_sensitive = true);
Vector<int> find_entries_suffix(const FileInfo &p_file, const String &p_suffix, bool p_case_sensitive = false);
DecodeResult decode_entry(const Vector<uint8_t> &p_rab_data, const FileInfo &p_file, int p_entry_index);

} // namespace EDF6RabCore
