// Runtime version-agnostic standalone memory patcher.
// Loads verified `profile.json` + `symbols.json` from cache (or spawns
// `shared-engine-migrator.exe` on the fly when Dofus 3 updates), assembles the
// trampoline block in memory directly against the live `GameAssembly.dll`, and
// leaves all game files unchanged on disk.
#include "client_symbols_generated.h"
#include "runtime/runtime_state.h"
#include "session_abi.h"
#include "standalone/bootstrap/runtime_patch_assembler.h"
#include "standalone/loading/startup_loading_resource.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <bcrypt.h>
#include <climits>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <string>
#include <thread>
#include <vector>

extern "C" {
void SharedEngineStart(HMODULE game, shared_engine::OptionsSecondaires* options);
void SharedEngineTick(void* compositor);
std::uintptr_t SharedEngineScopedCall(
    void* argument, std::uintptr_t suivant, void* proprietaire, unsigned appel,
    const void* original, const void* methode, void* progression);
}

namespace shared_engine {

namespace {

std::uint8_t* g_trampolineMem = nullptr;
std::vector<RUNTIME_FUNCTION> g_unwindTable;
bool g_unwindRegistered = false;

runtime_patch::RuntimeProfile g_runtimeProfile{};
bool g_runtimeProfileLoaded = false;

bool ComputeFileSha256(BCRYPT_ALG_HANDLE sha256, const std::wstring& file, std::array<std::uint8_t, 32>& outDigest) {
    const HANDLE input = CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                     OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (input == INVALID_HANDLE_VALUE) return false;
    BCRYPT_HASH_HANDLE hash = nullptr;
    bool ok = BCryptCreateHash(sha256, &hash, nullptr, 0, nullptr, 0, 0) >= 0;
    std::uint8_t buffer[65536];
    while (ok) {
        DWORD count = 0;
        ok = ReadFile(input, buffer, sizeof(buffer), &count, nullptr) != FALSE;
        if (!ok || !count) break;
        ok = BCryptHashData(hash, buffer, count, 0) >= 0;
    }
    ok = ok && BCryptFinishHash(hash, outDigest.data(), static_cast<ULONG>(outDigest.size()), 0) >= 0;
    if (hash) BCryptDestroyHash(hash);
    CloseHandle(input);
    return ok;
}

std::wstring ToHexW(const std::array<std::uint8_t, 32>& digest) {
    static constexpr wchar_t kHex[] = L"0123456789abcdef";
    std::wstring out;
    out.reserve(64);
    for (std::uint8_t b : digest) {
        out.push_back(kHex[b >> 4]);
        out.push_back(kHex[b & 0x0Fu]);
    }
    return out;
}

bool ReadTextFile(const std::wstring& path, std::string& out) {
    const HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                 OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER sz{};
    if (!GetFileSizeEx(h, &sz) || sz.QuadPart <= 0 || sz.QuadPart > 16 * 1024 * 1024) {
        CloseHandle(h);
        return false;
    }
    out.resize(static_cast<std::size_t>(sz.QuadPart));
    DWORD totalRead = 0;
    while (totalRead < out.size()) {
        DWORD chunk = 0;
        if (!ReadFile(h, out.data() + totalRead, static_cast<DWORD>(out.size() - totalRead), &chunk, nullptr) || chunk == 0) {
            CloseHandle(h);
            out.clear();
            return false;
        }
        totalRead += chunk;
    }
    CloseHandle(h);
    return true;
}

std::wstring GetLocalCacheProfileDir(const std::wstring& asmHex) {
    wchar_t localApp[MAX_PATH]{};
    const DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", localApp, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return L"";
    return std::wstring(localApp) + L"\\DofusSharedEngine\\profiles\\" + asmHex;
}

std::wstring GetModuleDir() {
    wchar_t buf[MAX_PATH]{};
    const DWORD n = GetModuleFileNameW(reinterpret_cast<HMODULE>(moduleHandle), buf, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return L"";
    std::wstring s(buf, n);
    const auto sep = s.find_last_of(L"\\/");
    return sep == std::wstring::npos ? L"" : s.substr(0, sep);
}

bool TryLoadVerifiedBundle(
    const std::wstring& dir,
    const std::array<std::uint8_t, 32>& asmSha,
    const std::array<std::uint8_t, 32>& unitySha,
    const std::array<std::uint8_t, 32>& metaSha) {
    if (dir.empty()) return false;
    std::string profText, symText;
    if (!ReadTextFile(dir + L"\\profile.json", profText) || !ReadTextFile(dir + L"\\symbols.json", symText)) {
        return false;
    }
    runtime_patch::RuntimeProfile parsed{};
    std::string err;
    if (!runtime_patch::ParseProfileJson(profText, parsed, err)) {
        Log(("profile=parse_failed " + err).c_str());
        return false;
    }
    if (parsed.assemblySha256 != asmSha || parsed.unityPlayerSha256 != unitySha || parsed.metadataSha256 != metaSha) {
        return false;
    }
    if (!symbols::LoadRuntimeSymbols(symText, parsed.populationNoEntitySite, err)) {
        Log(("symbols=load_failed " + err).c_str());
        return false;
    }
    g_runtimeProfile = std::move(parsed);
    g_runtimeProfileLoaded = true;
    Log(("profile=loaded version=" + g_runtimeProfile.version).c_str());
    return true;
}

void EnsureDirectoryTree(const std::wstring& path) {
    if (path.empty()) return;
    std::size_t pos = 0;
    if (path.size() >= 2 && path[1] == L':') pos = 3;
    while (pos < path.size()) {
        const std::size_t sep = path.find_first_of(L"\\/", pos);
        const std::wstring sub = (sep == std::wstring::npos) ? path : path.substr(0, sep);
        if (!sub.empty()) {
            CreateDirectoryW(sub.c_str(), nullptr);
        }
        if (sep == std::wstring::npos) break;
        pos = sep + 1;
    }
}

std::wstring GetLocalBaseDir() {
    wchar_t localApp[MAX_PATH]{};
    const DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", localApp, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return L"";
    return std::wstring(localApp) + L"\\DofusSharedEngine";
}

void CleanupStaleMigrators(const std::wstring& binDir, const std::wstring& keepFileName) {
    WIN32_FIND_DATAW fd{};
    const HANDLE h = FindFirstFileW((binDir + L"\\shared-engine-migrator-*.exe").c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        if ((fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) == 0
            && _wcsicmp(fd.cFileName, keepFileName.c_str()) != 0) {
            DeleteFileW((binDir + L"\\" + fd.cFileName).c_str());
        }
    } while (FindNextFileW(h, &fd));
    FindClose(h);
}

std::wstring ExtractEmbeddedMigrator() {
    const HMODULE selfMod = reinterpret_cast<HMODULE>(moduleHandle);
    const HRSRC res = FindResourceW(selfMod, MAKEINTRESOURCEW(SHARED_MIGRATOR_RESOURCE), RT_RCDATA);
    if (!res) return L"";
    const DWORD size = SizeofResource(selfMod, res);
    if (!size) return L"";
    const HGLOBAL hData = LoadResource(selfMod, res);
    if (!hData) return L"";
    const auto* bytes = static_cast<const std::uint8_t*>(LockResource(hData));
    if (!bytes) return L"";

    const std::wstring baseDir = GetLocalBaseDir();
    if (baseDir.empty()) return L"";
    const std::wstring binDir = baseDir + L"\\bin";
    EnsureDirectoryTree(binDir);

    // Key cached binary filename by embedded resource size + FNV-1a digest so updates overwrite cleanly.
    std::uint64_t fnv = 14695981039346656037ull;
    for (DWORD i = 0; i < size; ++i) {
        fnv ^= bytes[i];
        fnv *= 1099511628211ull;
    }
    wchar_t fileName[96]{};
    _snwprintf_s(fileName, std::size(fileName), _TRUNCATE, L"shared-engine-migrator-%016llx.exe",
                 static_cast<unsigned long long>(fnv));
    const std::wstring target = binDir + L"\\" + fileName;

    WIN32_FILE_ATTRIBUTE_DATA attrs{};
    if (GetFileAttributesExW(target.c_str(), GetFileExInfoStandard, &attrs)
        && (attrs.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) == 0
        && attrs.nFileSizeHigh == 0 && attrs.nFileSizeLow == size) {
        CleanupStaleMigrators(binDir, fileName);
        return target;
    }

    const std::wstring tmpPath = target + L".tmp";
    const HANDLE out = CreateFileW(tmpPath.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                                   FILE_ATTRIBUTE_NORMAL, nullptr);
    if (out == INVALID_HANDLE_VALUE) return L"";

    DWORD writtenTotal = 0;
    bool ok = true;
    while (writtenTotal < size) {
        DWORD chunk = 0;
        if (!WriteFile(out, bytes + writtenTotal, size - writtenTotal, &chunk, nullptr) || chunk == 0) {
            ok = false;
            break;
        }
        writtenTotal += chunk;
    }
    CloseHandle(out);
    if (!ok) {
        DeleteFileW(tmpPath.c_str());
        return L"";
    }
    if (!MoveFileExW(tmpPath.c_str(), target.c_str(), MOVEFILE_REPLACE_EXISTING)) {
        // Another instance may have extracted it concurrently; accept if final file matches size.
        DeleteFileW(tmpPath.c_str());
        if (GetFileAttributesExW(target.c_str(), GetFileExInfoStandard, &attrs)
            && attrs.nFileSizeHigh == 0 && attrs.nFileSizeLow == size) {
            return target;
        }
        return L"";
    }
    CleanupStaleMigrators(binDir, fileName);
    return target;
}

class MigrationProgressDialog {
public:
    MigrationProgressDialog() {
        thread_ = std::thread([this]() { RunUi(); });
    }

    ~MigrationProgressDialog() {
        stop_.store(true, std::memory_order_release);
        const HWND w = hwnd_.load(std::memory_order_acquire);
        if (w) PostMessageW(w, WM_CLOSE, 0, 0);
        if (thread_.joinable()) thread_.join();
    }

private:
    static LRESULT CALLBACK WndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
        auto* self = reinterpret_cast<MigrationProgressDialog*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        switch (msg) {
        case WM_CREATE: {
            const auto* cs = reinterpret_cast<const CREATESTRUCTW*>(lp);
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(cs->lpCreateParams));
            SetTimer(hwnd, 1, 30, nullptr);
            return 0;
        }
        case WM_TIMER:
            if (self) {
                self->tick_ = (self->tick_ + 6) % 360;
                InvalidateRect(hwnd, nullptr, FALSE);
            }
            return 0;
        case WM_PAINT: {
            PAINTSTRUCT ps{};
            HDC dc = BeginPaint(hwnd, &ps);
            RECT rc{};
            GetClientRect(hwnd, &rc);

            HBRUSH bg = CreateSolidBrush(RGB(24, 26, 32));
            FillRect(dc, &rc, bg);
            DeleteObject(bg);

            HBRUSH border = CreateSolidBrush(RGB(68, 76, 92));
            FrameRect(dc, &rc, border);
            DeleteObject(border);

            SetBkMode(dc, TRANSPARENT);
            HFONT titleFont = CreateFontW(-16, 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE,
                                          DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                          CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
            HFONT bodyFont = CreateFontW(-13, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
                                         DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                         CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
            HGDIOBJ oldFont = SelectObject(dc, titleFont);
            SetTextColor(dc, RGB(240, 244, 248));
            RECT titleRc{20, 14, rc.right - 20, 36};
            DrawTextW(dc, L"Shared-Engine", -1, &titleRc, DT_LEFT | DT_SINGLELINE);

            SelectObject(dc, bodyFont);
            SetTextColor(dc, RGB(175, 184, 198));
            RECT subRc{20, 38, rc.right - 20, 58};
            const ULONGLONG elapsedSec = self ? ((GetTickCount64() - self->startTick_) / 1000ULL) : 0ULL;
            wchar_t subText[128]{};
            if (elapsedSec >= 1ULL) {
                _snwprintf_s(subText, std::size(subText), _TRUNCATE,
                             L"Adaptation automatique à Dofus (%llu s)...",
                             static_cast<unsigned long long>(elapsedSec));
            } else {
                _snwprintf_s(subText, std::size(subText), _TRUNCATE,
                             L"Adaptation automatique à Dofus (une seule fois)...");
            }
            DrawTextW(dc, subText, -1, &subRc, DT_LEFT | DT_SINGLELINE);

            RECT track{20, 68, rc.right - 20, 76};
            HBRUSH trackBrush = CreateSolidBrush(RGB(44, 48, 58));
            FillRect(dc, &track, trackBrush);
            DeleteObject(trackBrush);

            const int trackW = track.right - track.left;
            const int barW = 96;
            const int span = trackW + barW;
            const int pos = self ? (self->tick_ * span) / 360 : 0;
            RECT bar{
                (std::max)(track.left, track.left + pos - barW),
                track.top,
                (std::min)(track.right, track.left + pos),
                track.bottom,
            };
            if (bar.right > bar.left) {
                HBRUSH accent = CreateSolidBrush(RGB(118, 194, 72));
                FillRect(dc, &bar, accent);
                DeleteObject(accent);
            }

            SelectObject(dc, oldFont);
            DeleteObject(titleFont);
            DeleteObject(bodyFont);
            EndPaint(hwnd, &ps);
            return 0;
        }
        case WM_CLOSE:
            KillTimer(hwnd, 1);
            DestroyWindow(hwnd);
            return 0;
        case WM_DESTROY:
            PostQuitMessage(0);
            return 0;
        default:
            return DefWindowProcW(hwnd, msg, wp, lp);
        }
    }

    void RunUi() {
        static constexpr wchar_t kClassName[] = L"DofusSharedEngineMigrationProgress";
        WNDCLASSW wc{};
        wc.lpfnWndProc = &WndProc;
        wc.hInstance = reinterpret_cast<HINSTANCE>(moduleHandle);
        wc.lpszClassName = kClassName;
        wc.hCursor = LoadCursorW(nullptr, IDC_WAIT);
        RegisterClassW(&wc);

        constexpr int kWidth = 420;
        constexpr int kHeight = 96;
        const int x = (GetSystemMetrics(SM_CXSCREEN) - kWidth) / 2;
        const int y = (GetSystemMetrics(SM_CYSCREEN) - kHeight) / 2;

        HWND w = CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
            kClassName,
            L"Shared-Engine",
            WS_POPUP,
            x, y, kWidth, kHeight,
            nullptr, nullptr, wc.hInstance, this);
        if (!w) return;
        hwnd_.store(w, std::memory_order_release);
        if (stop_.load(std::memory_order_acquire)) {
            DestroyWindow(w);
            return;
        }
        ShowWindow(w, SW_SHOWNOACTIVATE);
        UpdateWindow(w);

        MSG msg{};
        while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        hwnd_.store(nullptr, std::memory_order_release);
    }

    std::atomic<bool> stop_{false};
    std::atomic<HWND> hwnd_{nullptr};
    ULONGLONG startTick_ = GetTickCount64();
    int tick_ = 0;
    std::thread thread_;
};

struct MigrationSignalGuard {
    HANDLE handle = CreateEventW(nullptr, TRUE, FALSE, L"Local\\DofusSharedEngineMigrating");
    ~MigrationSignalGuard() {
        if (handle) CloseHandle(handle);
    }
};

bool RunOnTheFlyMigrator(const std::wstring& dofusDir, const std::wstring& outDir) {
    MigrationSignalGuard migrationSignal;
    // 1. Prefer embedded single-file migrator resource inside version.dll.
    std::wstring migratorPath = ExtractEmbeddedMigrator();

    // 2. Fallback: external shared-engine-migrator.exe next to version.dll or Dofus.exe.
    if (migratorPath.empty()) {
        const std::wstring modDir = GetModuleDir();
        const std::array<std::wstring, 2> candidates{
            modDir.empty() ? L"" : (modDir + L"\\shared-engine-migrator.exe"),
            dofusDir + L"\\shared-engine-migrator.exe",
        };
        for (const auto& cand : candidates) {
            if (!cand.empty() && GetFileAttributesW(cand.c_str()) != INVALID_FILE_ATTRIBUTES) {
                migratorPath = cand;
                break;
            }
        }
    }
    if (migratorPath.empty()) {
        Log("migrator=not_found");
        return false;
    }

    EnsureDirectoryTree(outDir);
    std::wstring cmd = L"\"" + migratorPath + L"\" --dofus-dir \"" + dofusDir + L"\" --out-dir \"" + outDir + L"\"";
    std::vector<wchar_t> cmdBuf(cmd.begin(), cmd.end());
    cmdBuf.push_back(L'\0');

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    PROCESS_INFORMATION pi{};

    MigrationProgressDialog progressUi;
    Log("migrator=starting");
    if (!CreateProcessW(migratorPath.c_str(), cmdBuf.data(), nullptr, nullptr, FALSE,
                        CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi)) {
        Log("migrator=spawn_failed");
        return false;
    }
    const DWORD waitRc = WaitForSingleObject(pi.hProcess, 240000);
    DWORD exitCode = 1;
    const bool gotExit = (waitRc == WAIT_OBJECT_0) && GetExitCodeProcess(pi.hProcess, &exitCode);
    if (waitRc == WAIT_TIMEOUT) {
        TerminateProcess(pi.hProcess, 1);
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    if (!gotExit || exitCode != 0) {
        char msg[96]{};
        _snprintf_s(msg, sizeof(msg), _TRUNCATE, "migrator=failed wait=%lu exit=%lu", waitRc, exitCode);
        Log(msg);
        return false;
    }
    Log("migrator=succeeded");
    return true;
}

[[noreturn]] void ArretePatchNonRestaurable() {
    Log("patch=restore_failed");
    RaiseFailFastException(nullptr, nullptr, 0);
    std::abort();
}

void LibereRessourcesPatch(std::uint8_t* mem) {
    g_trampolineMem = mem;
    if (g_unwindRegistered) {
        if (!RtlDeleteFunctionTable(g_unwindTable.data())) {
            Log("patch=unwind_unregister_failed");
            return;
        }
        g_unwindRegistered = false;
    }
    g_unwindTable.clear();
    if (mem && !VirtualFree(mem, 0, MEM_RELEASE)) {
        Log("patch=memory_free_failed");
        return;
    }
    g_trampolineMem = nullptr;
}

bool CompareSiteBytesSafe(const std::uint8_t* ptr, const std::uint8_t* expected, std::size_t len) {
    __try {
        return std::memcmp(ptr, expected, len) == 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

bool EcritOctetsSite(std::uint8_t* dst, const std::uint8_t* octets, std::size_t longueur) {
    __try {
        std::memcpy(dst, octets, longueur);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

bool TermineEcritureSite(std::uint8_t* dst, std::size_t longueur, DWORD protection) {
    DWORD ignored = 0;
    const bool restauree = VirtualProtect(dst, longueur, protection, &ignored) != FALSE;
    const bool cacheVide = FlushInstructionCache(GetCurrentProcess(), dst, longueur) != FALSE;
    return restauree && cacheVide;
}

void RestaureSites(
    std::uint8_t* gameBase,
    const std::vector<runtime_patch::SitePatch>& sites,
    const std::vector<DWORD>& protections,
    std::size_t nombre) {
    while (nombre != 0) {
        const auto i = --nombre;
        const auto& site = sites[i];
        auto* dst = gameBase + site.siteRva;
        DWORD ignored = 0;
        if (!VirtualProtect(dst, site.totalLen, PAGE_EXECUTE_READWRITE, &ignored)
            || !EcritOctetsSite(dst, site.expected, site.totalLen)
            || !TermineEcritureSite(dst, site.totalLen, protections[i])) {
            ArretePatchNonRestaurable();
        }
    }
}

std::uintptr_t AlignUp(std::uintptr_t value, std::uintptr_t alignment) {
    return (value + alignment - 1) & ~(alignment - 1);
}

std::uintptr_t AlignDown(std::uintptr_t value, std::uintptr_t alignment) {
    return value & ~(alignment - 1);
}

bool ReadModuleImageBounds(HMODULE mod, std::uint8_t*& outBase, std::size_t& outSizeOfImage) {
    outBase = nullptr;
    outSizeOfImage = 0;
    if (!mod) return false;
    auto* base = reinterpret_cast<std::uint8_t*>(mod);
    __try {
        const auto* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(base);
        if (dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew < 0 || dos->e_lfanew > 0x1000) return false;
        const auto* nt = reinterpret_cast<const IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
        if (nt->Signature != IMAGE_NT_SIGNATURE || nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC) return false;
        outBase = base;
        outSizeOfImage = nt->OptionalHeader.SizeOfImage;
        return outSizeOfImage >= 0x1000;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

std::uint8_t* AllocNearModule(std::uintptr_t moduleBase, std::size_t moduleSize, std::size_t allocSize) {
    constexpr std::uintptr_t GRAN = 0x10000;
    constexpr std::uintptr_t MAX_RANGE = 0x70000000ULL;
    const std::size_t alignedAlloc = AlignUp(allocSize, GRAN);

    const std::uintptr_t highStart = AlignUp(moduleBase + moduleSize, GRAN);
    const std::uintptr_t highLimit = moduleBase + moduleSize + MAX_RANGE;
    for (std::uintptr_t cursor = highStart; cursor < highLimit; ) {
        MEMORY_BASIC_INFORMATION mbi{};
        if (!VirtualQuery(reinterpret_cast<LPCVOID>(cursor), &mbi, sizeof(mbi))) break;
        const auto regionBase = reinterpret_cast<std::uintptr_t>(mbi.BaseAddress);
        const auto regionEnd = regionBase + mbi.RegionSize;
        if (mbi.State == MEM_FREE) {
            const std::uintptr_t candidate = AlignUp(cursor, GRAN);
            if (candidate + alignedAlloc <= regionEnd) {
                void* p = VirtualAlloc(reinterpret_cast<LPVOID>(candidate), alignedAlloc,
                                       MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
                if (p) return static_cast<std::uint8_t*>(p);
            }
        }
        cursor = regionEnd > cursor ? regionEnd : cursor + GRAN;
    }

    if (moduleBase > alignedAlloc + GRAN) {
        const std::uintptr_t lowLimit = moduleBase > MAX_RANGE ? (moduleBase - MAX_RANGE) : GRAN;
        std::uintptr_t cursor = AlignDown(moduleBase - alignedAlloc, GRAN);
        while (cursor >= lowLimit) {
            MEMORY_BASIC_INFORMATION mbi{};
            if (!VirtualQuery(reinterpret_cast<LPCVOID>(cursor), &mbi, sizeof(mbi))) break;
            const auto regionBase = reinterpret_cast<std::uintptr_t>(mbi.BaseAddress);
            const auto regionEnd = regionBase + mbi.RegionSize;
            if (mbi.State == MEM_FREE && regionEnd >= regionBase + alignedAlloc) {
                const std::uintptr_t maxCandidate = AlignDown(regionEnd - alignedAlloc, GRAN);
                const std::uintptr_t candidate = cursor < maxCandidate ? cursor : maxCandidate;
                if (candidate >= regionBase && candidate >= lowLimit && candidate + alignedAlloc <= regionEnd) {
                    void* p = VirtualAlloc(reinterpret_cast<LPVOID>(candidate), alignedAlloc,
                                           MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
                    if (p) return static_cast<std::uint8_t*>(p);
                }
            }
            if (regionBase <= lowLimit + alignedAlloc) break;
            cursor = AlignDown(regionBase - alignedAlloc, GRAN);
        }
    }
    return nullptr;
}

bool FitsRel32(std::int64_t value) {
    return value >= static_cast<std::int64_t>(INT32_MIN) && value <= static_cast<std::int64_t>(INT32_MAX);
}

bool ProtectionSiteUniforme(const std::uint8_t* adresse, std::size_t longueur) {
    MEMORY_BASIC_INFORMATION region{};
    if (!VirtualQuery(adresse, &region, sizeof(region)) || region.State != MEM_COMMIT
        || (region.Protect & (PAGE_GUARD | PAGE_NOACCESS)) != 0 || longueur > region.RegionSize) return false;
    const auto offset = reinterpret_cast<std::uintptr_t>(adresse) - reinterpret_cast<std::uintptr_t>(region.BaseAddress);
    return offset <= region.RegionSize - longueur;
}

} // namespace

bool CanStartStandaloneHost(std::wstring_view executable) {
    const auto separator = executable.find_last_of(L"\\/");
    if (separator == executable.npos) return false;
    const std::wstring dofusDir(executable.substr(0, separator));
    const std::wstring root = dofusDir + L"\\";

    std::array<std::uint8_t, 32> asmSha{}, unitySha{}, metaSha{};
    BCRYPT_ALG_HANDLE sha256 = nullptr;
    if (BCryptOpenAlgorithmProvider(&sha256, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0) return false;
    const bool hashed = ComputeFileSha256(sha256, root + L"GameAssembly.dll", asmSha)
        && ComputeFileSha256(sha256, root + L"UnityPlayer.dll", unitySha)
        && ComputeFileSha256(sha256, root + L"Dofus_Data\\il2cpp_data\\Metadata\\global-metadata.dat", metaSha);
    BCryptCloseAlgorithmProvider(sha256, 0);
    if (!hashed) return false;

    const std::wstring asmHex = ToHexW(asmSha);
    const std::wstring cacheDir = GetLocalCacheProfileDir(asmHex);
    const std::wstring modDir = GetModuleDir();

    // 1. Check cached or local bundles first (instant <15ms path).
    const std::array<std::wstring, 4> searchDirs{
        cacheDir,
        dofusDir + L"\\shared-engine-profiles\\" + asmHex,
        modDir.empty() ? L"" : (modDir + L"\\profiles\\" + asmHex),
        dofusDir,
    };
    for (const auto& dir : searchDirs) {
        if (TryLoadVerifiedBundle(dir, asmSha, unitySha, metaSha)) {
            return true;
        }
    }

    // 2. Cache miss (Dofus updated!): generate verified JSON bundle on the fly.
    if (!cacheDir.empty() && RunOnTheFlyMigrator(dofusDir, cacheDir)) {
        return TryLoadVerifiedBundle(cacheDir, asmSha, unitySha, metaSha);
    }
    return false;
}

bool AppliquePatchMemoireGameAssembly(HMODULE gameAssembly, OptionsSecondaires*& outOptions) {
    outOptions = nullptr;
    if (g_trampolineMem || !g_runtimeProfileLoaded || !symbols::AreRuntimeSymbolsLoaded()) return false;

    std::uint8_t* gameBase = nullptr;
    std::size_t imageSize = 0;
    if (!ReadModuleImageBounds(gameAssembly, gameBase, imageSize)) {
        Log("patch=invalid_pe_header");
        return false;
    }

    runtime_patch::AssembledPatch assembled{};
    std::string asmErr;
    if (!runtime_patch::AssembleRuntimePatch(g_runtimeProfile, gameBase, imageSize, assembled, asmErr)) {
        Log(("patch=runtime_assemble_failed " + asmErr).c_str());
        return false;
    }

    // Validate every site before modifying any of them.
    for (std::size_t i = 0; i < assembled.sites.size(); ++i) {
        const auto& site = assembled.sites[i];
        if (site.totalLen == 0 || site.totalLen > sizeof(site.expected)
            || site.opcodeLen == 0 || site.opcodeLen > 2
            || static_cast<std::size_t>(site.opcodeLen) + 4 > site.totalLen
            || static_cast<std::size_t>(site.siteRva) + site.totalLen > imageSize) {
            Log("patch=invalid_site_descriptor");
            return false;
        }
        if (!ProtectionSiteUniforme(gameBase + site.siteRva, site.totalLen)) {
            Log("patch=site_protection_incompatible");
            return false;
        }
        const bool match = CompareSiteBytesSafe(gameBase + site.siteRva, site.expected, site.totalLen);
        if (!match) {
            char msg[128]{};
            _snprintf_s(msg, sizeof(msg), _TRUNCATE,
                        "patch=version_incompatible site_idx=%zu rva=0x%x",
                        i, site.siteRva);
            Log(msg);
            return false;
        }
    }

    const auto gameAddr = reinterpret_cast<std::uintptr_t>(gameBase);
    std::uint8_t* mem = AllocNearModule(gameAddr, imageSize, assembled.totalSize);
    if (!mem) {
        Log("patch=near_alloc_unavailable");
        return false;
    }

    const auto memAddr = reinterpret_cast<std::uintptr_t>(mem);
    const std::int64_t delta = static_cast<std::int64_t>(memAddr - gameAddr)
                             - static_cast<std::int64_t>(assembled.expectedCodeRva);

    std::memcpy(mem, assembled.codeBytes.data(), assembled.codeBytes.size());
    std::memcpy(mem + assembled.dataOffset, assembled.dataBytes.data(), assembled.dataBytes.size());

    // Relocate references from the generated block to GameAssembly.
    for (const std::uint32_t off : assembled.fixups) {
        if (static_cast<std::size_t>(off) + 4 > assembled.codeBytes.size()) {
            VirtualFree(mem, 0, MEM_RELEASE);
            Log("patch=fixup_out_of_bounds");
            return false;
        }
        std::int32_t disp = 0;
        std::memcpy(&disp, mem + off, sizeof(disp));
        const std::int64_t adjusted = static_cast<std::int64_t>(disp) - delta;
        if (!FitsRel32(adjusted)) {
            VirtualFree(mem, 0, MEM_RELEASE);
            Log("patch=fixup_rel32_out_of_range");
            return false;
        }
        const auto rel32 = static_cast<std::int32_t>(adjusted);
        std::memcpy(mem + off, &rel32, sizeof(rel32));
    }

    // Check branch ranges before modifying any site.
    for (const auto& site : assembled.sites) {
        const std::int64_t targetAddr = static_cast<std::int64_t>(memAddr + site.targetCodeOffset);
        const std::int64_t nextIp = static_cast<std::int64_t>(gameAddr + site.siteRva + site.opcodeLen + 4);
        if (!FitsRel32(targetAddr - nextIp)) {
            VirtualFree(mem, 0, MEM_RELEASE);
            Log("patch=site_rel32_out_of_range");
            return false;
        }
    }

    void* callbacks[3]{
        reinterpret_cast<void*>(&SharedEngineStart),
        reinterpret_cast<void*>(&SharedEngineTick),
        reinterpret_cast<void*>(&SharedEngineScopedCall),
    };
    std::memcpy(mem + assembled.iatOffset, callbacks, sizeof(callbacks));

    DWORD oldCodeProt = 0;
    if (!VirtualProtect(mem, assembled.dataOffset, PAGE_EXECUTE_READ, &oldCodeProt)) {
        VirtualFree(mem, 0, MEM_RELEASE);
        Log("patch=code_rx_protect_failed");
        return false;
    }
    if (assembled.rodataSize > 0) {
        DWORD oldRoProt = 0;
        if (!VirtualProtect(mem + assembled.dataOffset, assembled.rodataSize, PAGE_READONLY, &oldRoProt)) {
            VirtualFree(mem, 0, MEM_RELEASE);
            Log("patch=rodata_protect_failed");
            return false;
        }
    }
    if (!FlushInstructionCache(GetCurrentProcess(), mem, assembled.dataOffset)) {
        LibereRessourcesPatch(mem);
        Log("patch=icache_flush_failed");
        return false;
    }

    g_unwindTable.resize(assembled.unwinds.size());
    for (std::size_t i = 0; i < assembled.unwinds.size(); ++i) {
        g_unwindTable[i].BeginAddress = assembled.unwinds[i].beginOffset;
        g_unwindTable[i].EndAddress = assembled.unwinds[i].endOffset;
        g_unwindTable[i].UnwindData = assembled.unwinds[i].unwindInfoOffset;
    }
    if (!g_unwindTable.empty()) {
        g_unwindRegistered = RtlAddFunctionTable(
            g_unwindTable.data(),
            static_cast<DWORD>(g_unwindTable.size()),
            static_cast<DWORD64>(memAddr)) != FALSE;
        if (!g_unwindRegistered) {
            LibereRessourcesPatch(mem);
            Log("patch=unwind_register_failed");
            return false;
        }
    }

    std::vector<DWORD> protections(assembled.sites.size(), 0);
    std::size_t sitesTouches = 0;
    const auto refusePatch = [&](const char* raison) {
        Log(raison);
        RestaureSites(gameBase, assembled.sites, protections, sitesTouches);
        LibereRessourcesPatch(mem);
        return false;
    };
    for (std::size_t i = 0; i < assembled.sites.size(); ++i) {
        const auto& site = assembled.sites[i];
        std::uint8_t* dst = gameBase + site.siteRva;
        const std::int64_t targetAddr = static_cast<std::int64_t>(memAddr + site.targetCodeOffset);
        const std::int64_t nextIp = static_cast<std::int64_t>(gameAddr + site.siteRva + site.opcodeLen + 4);
        const auto rel32 = static_cast<std::int32_t>(targetAddr - nextIp);
        std::uint8_t patch[24]{};
        for (std::uint8_t k = 0; k < site.opcodeLen; ++k) patch[k] = site.opcode[k];
        std::memcpy(patch + site.opcodeLen, &rel32, sizeof(rel32));
        for (std::uint8_t k = static_cast<std::uint8_t>(site.opcodeLen + 4); k < site.totalLen; ++k) {
            patch[k] = 0x90;
        }
        if (!VirtualProtect(dst, site.totalLen, PAGE_EXECUTE_READWRITE, &protections[i])) {
            return refusePatch("patch=virtual_protect_failed");
        }
        ++sitesTouches;
        const bool copie = EcritOctetsSite(dst, patch, site.totalLen);
        const bool termine = TermineEcritureSite(dst, site.totalLen, protections[i]);
        if (!copie || !termine) return refusePatch("patch=site_write_failed");
    }

    g_trampolineMem = mem;
    outOptions = assembled.optionsOffset
        ? reinterpret_cast<OptionsSecondaires*>(mem + assembled.optionsOffset)
        : nullptr;
    char msg[128]{};
    _snprintf_s(msg, sizeof(msg), _TRUNCATE,
                "patch=applied sites=%zu fixups=%zu unwind=%zu",
                assembled.sites.size(), assembled.fixups.size(), assembled.unwinds.size());
    Log(msg);
    return true;
}

void LiberePatchMemoireGameAssembly() {
    LibereRessourcesPatch(g_trampolineMem);
}

} // namespace shared_engine
