#pragma once

#include <cstdint>

namespace EDF6NativePackagePolicy {

// "SGO\0" (both byte orders), and "DSGO", which EDF6 uses for its own units.
constexpr bool sgo_header(uint32_t magic, uint64_t size) {
    return size >= 32 && (magic == 0x004f4753 || magic == 0x53474f00 || magic == 0x4f475344);
}

template <typename Name>
constexpr bool resource_extension(const Name &extension) {
    return extension != "exe" && extension != "dll" && extension != "bat" &&
           extension != "cmd" && extension != "ps1" && extension != "sh" &&
           extension != "msi";
}

template <typename Name>
constexpr bool resource_root(const Name &root) {
    return root != "map" && root != "mission";
}

} // namespace EDF6NativePackagePolicy

// Reuse the classic SGO reader used for native vegetation. Dependency discovery
// reads reachable string nodes and never interprets arbitrary bytes as paths.
#include "../core/edf6_trb_preview_core.h"
#include <set>

namespace EDF6NativePackagePolicy {

inline std::string explicit_resource_path(std::string text) {
    for (char &c : text) {
        if (c == '\\') c = '/';
        if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
    }
    const bool app = text.compare(0, 5, "app:/") == 0;
    if (app) text.erase(0, 5);
    const auto slash = text.find('/');
    const auto dot = text.rfind('.');
    if (slash == std::string::npos || dot == std::string::npos || dot <= text.rfind('/') || dot + 1 == text.size()) return {};
    if (!app) {
        const auto root = text.substr(0, slash);
        if (root != "object" && root != "model" && root != "animation" && root != "motion" &&
                root != "sound" && root != "effect" && root != "texture" && root != "weapon") return {};
    }
    if (text.front() == '/' || text.find("//") != std::string::npos || text.find(':') != std::string::npos ||
            text.find_first_of("*?\"<>|\r\n\t") != std::string::npos) return {};
    size_t start = 0;
    while (start < text.size()) {
        const auto end = text.find('/', start);
        const auto part = text.substr(start, end == std::string::npos ? end : end - start);
        if (part == "." || part == ".." || part.empty()) return {};
        if (end == std::string::npos) break;
        start = end + 1;
    }
    return text;
}

struct ReferenceScan {
    std::set<std::string> paths;
    bool complete = false;
};

inline void collect_string_paths(const EDF6TrbPreview::Detail::Value &value, std::set<std::string> &paths) {
    if (value.kind == EDF6TrbPreview::Detail::Value::STRING) {
        const std::string path = explicit_resource_path(value.text);
        if (!path.empty()) paths.insert(path);
    }
    for (const auto &child : value.items) collect_string_paths(child, paths);
}

// DSGO: one flat list of 16-byte nodes (8 bytes value, 8 bytes type); a string
// node holds an offset from itself. Embedded files and expressions stay opaque.
inline ReferenceScan inspect_dsgo(const uint8_t *data, size_t length) {
    ReferenceScan scan;
    EDF6TrbPreview::Detail::Reader reader(data, length, false);
    const uint32_t nodes = reader.u32(4), count = reader.u32(8);
    if (nodes < 16 || count == 0 || count > 1000000 || !reader.range(nodes, size_t(count) * 16)) return scan;
    scan.complete = true;
    for (uint32_t i = 0; i < count; ++i) {
        const size_t at = size_t(nodes) + size_t(i) * 16;
        const uint32_t type = reader.u32(at + 12) ? 0xffffffffu : reader.u32(at + 8);
        if (type == 0 || type == 3) continue; // Number or structure.
        size_t target;
        std::string text;
        if (type != 1 || !reader.relative(at, reader.i32(at), 2, target) || !reader.utf16(target, text)) {
            scan.complete = false;
            continue;
        }
        const std::string path = explicit_resource_path(text);
        if (!path.empty()) scan.paths.insert(path);
    }
    return scan;
}

inline ReferenceScan inspect_sgo(const uint8_t *data, size_t length) {
    ReferenceScan scan;
    if (!data || length < 32) return scan;
    if (std::memcmp(data, "DSGO", 4) == 0) return inspect_dsgo(data, length);
    const bool le = std::memcmp(data, "SGO\0", 4) == 0;
    const bool be = std::memcmp(data, "\0OGS", 4) == 0;
    if (!le && !be) return scan;
    EDF6TrbPreview::Detail::Reader reader(data, length, be);
    const uint32_t roots = reader.u32(8), offset = reader.u32(12);
    if (roots > 10000 || offset < 32 || !reader.range(offset, size_t(roots) * 12)) return scan;
    scan.complete = true;
    for (uint32_t i = 0; i < roots; ++i) {
        EDF6TrbPreview::Detail::Value value;
        if (!reader.node(size_t(offset) + size_t(i) * 12, value, 0, true)) {
            scan.complete = false;
            break;
        }
        collect_string_paths(value, scan.paths);
    }
    if (reader.opaque_seen) scan.complete = false;
    return scan;
}

enum class ResourceOrigin { MISSING, BUNDLE, GAME, PACK_ONLY };

struct ResourceInspection {
    ResourceOrigin origin = ResourceOrigin::MISSING;
    ReferenceScan scan;
    bool inspected = false;
};

struct DependencyReport {
    std::set<std::string> bundle, game, missing, pack_only, uninspected;
};

// Lookup is supplied by the existing Bundle registry and read-only CPK index.
template <typename Lookup>
DependencyReport resolve_dependencies(const std::vector<std::string> &roots, Lookup lookup) {
    DependencyReport report;
    std::set<std::string> visited;
    std::vector<std::string> pending = roots;
    while (!pending.empty()) {
        const std::string path = pending.back();
        pending.pop_back();
        if (!visited.insert(path).second) continue;
        if (visited.size() > 16384) {
            report.uninspected.insert("Dependency traversal limit reached");
            break;
        }
        const ResourceInspection resource = lookup(path);
        switch (resource.origin) {
            case ResourceOrigin::MISSING: report.missing.insert(path); break;
            case ResourceOrigin::PACK_ONLY: report.pack_only.insert(path); break;
            case ResourceOrigin::GAME: report.game.insert(path); break;
            case ResourceOrigin::BUNDLE:
                report.bundle.insert(path);
                if (path.size() >= 4 && path.compare(path.size() - 4, 4, ".sgo") == 0) {
                    if (!resource.inspected || !resource.scan.complete) report.uninspected.insert(path);
                    pending.insert(pending.end(), resource.scan.paths.begin(), resource.scan.paths.end());
                }
                break;
        }
    }
    return report;
}

// A unit with several models needs an explicit Inspector hint. Never pick
// the first attachment/weapon/LOD simply because it sorts first.
struct PreviewCandidate {
    std::string model;
    std::string archive;
    bool ambiguous = false;
};

inline PreviewCandidate select_unit_preview(const std::set<std::string> &paths) {
    PreviewCandidate result;
    size_t models = 0, archives = 0;
    for (const std::string &path : paths) {
        const auto dot = path.rfind('.');
        if (dot == std::string::npos) continue;
        const auto ext = path.substr(dot);
        if (ext == ".mdb") { result.model = path; ++models; }
        if (ext == ".rab") { result.archive = path; ++archives; }
    }
    if (models > 1 || (models == 0 && archives > 1)) {
        result = {};
        result.ambiguous = true;
        return result;
    }
    if (archives != 1) result.archive.clear();
    return result;
}

} // namespace EDF6NativePackagePolicy
