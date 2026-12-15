#include "edf6_file_hash.h"

#include "core/io/file_access.h"
#include "core/os/mutex.h"
#include "core/templates/hash_map.h"

#ifdef WINDOWS_ENABLED
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

namespace EDF6FileHash {

struct Stamp {
	uint64_t volume = 0, file = 0, size = 0;
	int64_t changed = 0, written = 0;

	bool operator==(const Stamp &p_other) const {
		return volume == p_other.volume && file == p_other.file && size == p_other.size && changed == p_other.changed && written == p_other.written;
	}
};

struct Known {
	Stamp stamp;
	String sha;
};

static Mutex mutex;
static HashMap<String, Known> known;
static uint64_t read_count = 0;

// False when the stamp cannot vouch for the content.
static bool _stamp(const String &p_path, Stamp &r_stamp) {
#ifdef WINDOWS_ENABLED
	if (p_path.length() < 3 || p_path[1] != ':') {
		return false; // network paths
	}
	const wchar_t drive[] = { wchar_t(p_path[0]), L':', L'\\', 0 };
	if (GetDriveTypeW(drive) != DRIVE_FIXED) {
		return false;
	}
	// Without FILE_SHARE_WRITE this fails while any program can still write to the file.
	const String native = "\\\\?\\" + p_path.replace("/", "\\");
	HANDLE file = CreateFileW((LPCWSTR)(native.utf16().get_data()), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
	if (file == INVALID_HANDLE_VALUE) {
		return false;
	}
	BY_HANDLE_FILE_INFORMATION info;
	FILE_BASIC_INFO basic;
	const bool ok = GetFileInformationByHandle(file, &info) && GetFileInformationByHandleEx(file, FileBasicInfo, &basic, sizeof(basic));
	CloseHandle(file);
	if (!ok || basic.ChangeTime.QuadPart <= 0) {
		return false; // FAT and exFAT have no change stamp
	}
	r_stamp.volume = info.dwVolumeSerialNumber;
	r_stamp.file = (uint64_t(info.nFileIndexHigh) << 32) | info.nFileIndexLow;
	r_stamp.size = (uint64_t(info.nFileSizeHigh) << 32) | info.nFileSizeLow;
	r_stamp.changed = basic.ChangeTime.QuadPart;
	r_stamp.written = basic.LastWriteTime.QuadPart;
	return true;
#else
	return false;
#endif
}

// A file changed just now could change again within the same tick of the clock.
static bool _settled(const Stamp &p_stamp) {
#ifdef WINDOWS_ENABLED
	FILETIME now;
	GetSystemTimeAsFileTime(&now);
	const int64_t ticks = (int64_t(now.dwHighDateTime) << 32) | now.dwLowDateTime;
	return ticks - p_stamp.changed > 2 * 10000000LL;
#else
	return false;
#endif
}

String sha256(const String &p_path) {
	const String path = p_path.replace("\\", "/").simplify_path();
	const String key = path.to_lower();
	Stamp before;
	const bool stamped = _stamp(path, before);
	{
		MutexLock lock(mutex);
		const Known *entry = known.getptr(key);
		if (entry && stamped && entry->stamp == before) {
			return entry->sha;
		}
		known.erase(key);
		read_count++;
	}
	const bool settled = stamped && _settled(before);
	const String sha = FileAccess::get_sha256(path).to_lower();
	Stamp after;
	if (settled && sha.length() == 64 && _stamp(path, after) && after == before) {
		MutexLock lock(mutex);
		if (known.size() >= 65536) {
			known.clear();
		}
		known[key] = { before, sha };
	}
	return sha;
}

uint64_t files_read() {
	MutexLock lock(mutex);
	return read_count;
}

} // namespace EDF6FileHash
