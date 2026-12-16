// The loopback endpoint checks the accountless host's per-session hash.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <bcrypt.h>

#include "neutral_zaap_stub.h"
#include "neutral_zaap_protocol.h"

#include <atomic>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

namespace shared_engine::neutral_zaap {
namespace {

constexpr std::uint8_t kTypeStop = 0;
constexpr std::uint8_t kTypeBool = 2;
constexpr std::uint8_t kTypeByte = 3;
constexpr std::uint8_t kTypeDouble = 4;
constexpr std::uint8_t kTypeI16 = 6;
constexpr std::uint8_t kTypeI32 = 8;
constexpr std::uint8_t kTypeI64 = 10;
constexpr std::uint8_t kTypeString = 11;
constexpr std::uint8_t kTypeStruct = 12;
constexpr std::uint8_t kTypeMap = 13;
constexpr std::uint8_t kTypeSet = 14;
constexpr std::uint8_t kTypeList = 15;

constexpr std::int32_t kMsgReply = 2;
constexpr std::int32_t kMsgException = 3;

constexpr std::int32_t kErrInvalidGameSession = 3;
constexpr std::int32_t kErrInvalidCredentials = 1002;
constexpr std::int32_t kErrSettingsKeyNotFound = 4001;
constexpr std::int32_t kErrUserInfoUnavailable = 5001;

SOCKET g_listenSock = INVALID_SOCKET;
HANDLE g_thread = nullptr;
std::atomic<bool> g_stop{false};
std::string g_expectedHash;
DisplaySettings g_display{};

class Writer {
public:
    void writeByte(std::uint8_t v) { buf_.push_back(v); }
    void writeI16(std::int16_t v) {
        const auto u = static_cast<std::uint16_t>(v);
        buf_.push_back(static_cast<std::uint8_t>((u >> 8) & 0xFF));
        buf_.push_back(static_cast<std::uint8_t>(u & 0xFF));
    }
    void writeI32(std::int32_t v) {
        const auto u = static_cast<std::uint32_t>(v);
        buf_.push_back(static_cast<std::uint8_t>((u >> 24) & 0xFF));
        buf_.push_back(static_cast<std::uint8_t>((u >> 16) & 0xFF));
        buf_.push_back(static_cast<std::uint8_t>((u >> 8) & 0xFF));
        buf_.push_back(static_cast<std::uint8_t>(u & 0xFF));
    }
    void writeString(const std::string& s) {
        writeI32(static_cast<std::int32_t>(s.size()));
        buf_.insert(buf_.end(), s.begin(), s.end());
    }
    void writeMessageBegin(const std::string& name, std::int32_t type, std::int32_t seqId) {
        writeI32(static_cast<std::int32_t>(0x80010000u | static_cast<std::uint32_t>(type & 0xFF)));
        writeString(name);
        writeI32(seqId);
    }
    void writeFieldBegin(std::uint8_t type, std::int16_t id) {
        writeByte(type);
        writeI16(id);
    }
    void writeStop() { writeByte(kTypeStop); }
    const std::vector<std::uint8_t>& bytes() const { return buf_; }

private:
    std::vector<std::uint8_t> buf_;
};

void WriteZaapErrorReply(Writer& w, const std::string& name, std::int32_t seqId, std::int32_t code) {
    w.writeMessageBegin(name, kMsgReply, seqId);
    w.writeFieldBegin(kTypeStruct, 1);
    w.writeFieldBegin(kTypeI32, 1);
    w.writeI32(code);
    w.writeStop();
    w.writeStop();
}

void WriteAppException(Writer& w, const std::string& name, std::int32_t seqId, std::int32_t type, const std::string& msg) {
    w.writeMessageBegin(name, kMsgException, seqId);
    if (!msg.empty()) {
        w.writeFieldBegin(kTypeString, 1);
        w.writeString(msg);
    }
    if (type != 0) {
        w.writeFieldBegin(kTypeI32, 2);
        w.writeI32(type);
    }
    w.writeStop();
}

bool ConstantTimeEquals(const std::string& left, const std::string& right) {
    if (left.size() != right.size()) return false;
    volatile unsigned char diff = 0;
    for (std::size_t i = 0; i < left.size(); ++i) {
        diff = static_cast<unsigned char>(diff | (static_cast<unsigned char>(left[i]) ^ static_cast<unsigned char>(right[i])));
    }
    return diff == 0;
}

bool HandleRpc(const std::string& method, std::int32_t seqId,
               const std::string& arg1, const std::string& arg2, const std::string& arg4,
               Writer& w, bool& authenticated) {
    if (method == "connect") {
        if (!ConstantTimeEquals(arg4, g_expectedHash)) {
            WriteZaapErrorReply(w, method, seqId, kErrInvalidCredentials);
            return false;
        }
        authenticated = true;
        w.writeMessageBegin(method, kMsgReply, seqId);
        w.writeFieldBegin(kTypeString, 0);
        w.writeString(g_expectedHash);
        w.writeStop();
        return true;
    }

    const bool validSession = ConstantTimeEquals(arg1, g_expectedHash);
    if (method == "hasGameAccess" || method == "hasPremiumAccess") {
        if (!validSession) {
            WriteAppException(w, method, seqId, 0, "Invalid session");
            return false;
        }
        authenticated = true;
        w.writeMessageBegin(method, kMsgReply, seqId);
        w.writeFieldBegin(kTypeBool, 0);
        w.writeByte(0);
        w.writeStop();
        return true;
    }

    if (!validSession) {
        WriteZaapErrorReply(w, method, seqId, kErrInvalidGameSession);
        return false;
    }
    authenticated = true;

    if (method == "updater_isUpdateAvailable" || method == "zaapMustUpdate_get") {
        w.writeMessageBegin(method, kMsgReply, seqId);
        w.writeFieldBegin(kTypeBool, 0);
        w.writeByte(0);
        w.writeStop();
    } else if (method == "zaapVersion_get") {
        w.writeMessageBegin(method, kMsgReply, seqId);
        w.writeFieldBegin(kTypeString, 0);
        w.writeString("\"3.15.5\"");
        w.writeStop();
    } else if (method == "settings_get") {
        std::string val;
        if (arg2 == "language") val = "\"" + g_display.language + "\"";
        else if (arg2 == "autoConnectType") val = "1";
        else if (arg2 == "connectionPort") val = "\"" + std::to_string(g_display.connectionPort) + "\"";
        else if (arg2 == "hdReady") val = g_display.hd ? "true" : "false";
        else if (arg2 == "4kReady") val = g_display.ultraHd ? "true" : "false";
        if (val.empty()) {
            WriteZaapErrorReply(w, method, seqId, kErrSettingsKeyNotFound);
        } else {
            w.writeMessageBegin(method, kMsgReply, seqId);
            w.writeFieldBegin(kTypeString, 0);
            w.writeString(val);
            w.writeStop();
        }
    } else if (method == "userInfo_get" || method == "askForGuestComplete") {
        WriteZaapErrorReply(w, method, seqId, kErrUserInfoUnavailable);
    } else if (method == "auth_getGameToken" || method == "auth_getGameTokenWithWindowId") {
        WriteAppException(w, method, seqId, 0, "");
    } else if (method == "settings_set" || method == "release_restartOnExit" || method == "release_exitAndRepair") {
        w.writeMessageBegin(method, kMsgReply, seqId);
        w.writeStop();
    } else if (method == "system_addNotification") {
        w.writeMessageBegin(method, kMsgReply, seqId);
        w.writeFieldBegin(kTypeString, 0);
        w.writeString("close");
        w.writeStop();
    } else {
        WriteAppException(w, method, seqId, 1, "Unknown function " + method);
    }
    return true;
}

int WaitForSocket(SOCKET socket, bool writing = false) {
    fd_set available;
    FD_ZERO(&available);
    FD_SET(socket, &available);
    timeval interval{0, 200000};
    return select(0, writing ? nullptr : &available, writing ? &available : nullptr, nullptr, &interval);
}

bool SendAll(SOCKET s, const std::uint8_t* data, std::size_t len) {
    const auto deadline = GetTickCount64() + 2000;
    std::size_t sent = 0;
    while (sent < len) {
        if (g_stop.load(std::memory_order_acquire) || GetTickCount64() >= deadline) return false;
        const int n = send(s, reinterpret_cast<const char*>(data + sent), static_cast<int>(len - sent), 0);
        if (n == SOCKET_ERROR && WSAGetLastError() == WSAEWOULDBLOCK) {
            if (WaitForSocket(s, true) == SOCKET_ERROR) return false;
            continue;
        }
        if (n <= 0) return false;
        sent += static_cast<std::size_t>(n);
    }
    return true;
}

struct ClientSession {
    SOCKET sock = INVALID_SOCKET;
    std::vector<std::uint8_t> buf;
    ULONGLONG lastActivity = 0;
    bool authenticated = false;
};

constexpr std::size_t kMaxClients = 8;
constexpr ULONGLONG kUnauthIdleTimeoutMs = 3000;

bool ProcessClientReadable(ClientSession& session) {
    std::uint8_t tmp[2048];
    const int n = recv(session.sock, reinterpret_cast<char*>(tmp), static_cast<int>(sizeof(tmp)), 0);
    if (n <= 0) {
        return n == SOCKET_ERROR && WSAGetLastError() == WSAEWOULDBLOCK;
    }
    session.lastActivity = GetTickCount64();
    session.buf.insert(session.buf.end(), tmp, tmp + n);
    if (session.buf.size() > 262144) return false;

    while (!session.buf.empty()) {
        RpcRequest request;
        std::size_t consumed = 0;
        const auto result = ParseRpcRequest(session.buf.data(), session.buf.size(), request, consumed);
        if (result == RpcParseResult::Incomplete) break;
        if (result == RpcParseResult::Invalid) return false;
        session.buf.erase(session.buf.begin(), session.buf.begin() + static_cast<std::ptrdiff_t>(consumed));
        Writer w;
        const bool keepOpen = HandleRpc(request.method, request.sequence, request.session, request.setting,
                                        request.credential, w, session.authenticated);
        if (!SendAll(session.sock, w.bytes().data(), w.bytes().size()) || !keepOpen) return false;
    }
    return true;
}

DWORD WINAPI ServerThread(LPVOID) {
    std::vector<ClientSession> clients;
    clients.reserve(kMaxClients);

    while (!g_stop.load(std::memory_order_acquire)) {
        fd_set readable;
        FD_ZERO(&readable);
        FD_SET(g_listenSock, &readable);
        for (const auto& client : clients) {
            FD_SET(client.sock, &readable);
        }
        timeval interval{0, 200000};
        const int ready = select(0, &readable, nullptr, nullptr, &interval);
        if (ready == SOCKET_ERROR) break;

        const ULONGLONG now = GetTickCount64();
        if (ready > 0 && FD_ISSET(g_listenSock, &readable)) {
            const SOCKET c = accept(g_listenSock, nullptr, nullptr);
            if (c != INVALID_SOCKET) {
                u_long nonBlocking = 1;
                if (ioctlsocket(c, FIONBIO, &nonBlocking) != 0) {
                    closesocket(c);
                } else {
                    if (clients.size() >= kMaxClients) {
                        // Evict the oldest unauthenticated peer so silent local sockets cannot starve the host.
                        std::size_t evict = clients.size();
                        for (std::size_t i = 0; i < clients.size(); ++i) {
                            if (!clients[i].authenticated) { evict = i; break; }
                        }
                        if (evict < clients.size()) {
                            closesocket(clients[evict].sock);
                            clients.erase(clients.begin() + static_cast<std::ptrdiff_t>(evict));
                        } else {
                            closesocket(c);
                            goto prune_clients;
                        }
                    }
                    ClientSession session{};
                    session.sock = c;
                    session.buf.reserve(4096);
                    session.lastActivity = now;
                    clients.push_back(std::move(session));
                }
            } else if (WSAGetLastError() != WSAEWOULDBLOCK) {
                break;
            }
        }

    prune_clients:
        for (std::size_t i = 0; i < clients.size(); ) {
            bool alive = true;
            if (ready > 0 && FD_ISSET(clients[i].sock, &readable)) {
                alive = ProcessClientReadable(clients[i]);
            }
            if (alive && !clients[i].authenticated && now - clients[i].lastActivity >= kUnauthIdleTimeoutMs) {
                alive = false;
            }
            if (!alive) {
                closesocket(clients[i].sock);
                clients.erase(clients.begin() + static_cast<std::ptrdiff_t>(i));
            } else {
                ++i;
            }
        }
    }

    for (auto& client : clients) {
        closesocket(client.sock);
    }
    return 0;
}

} // namespace

bool GenerateRandomHexHash(char outHex[33]) {
    std::uint8_t raw[16]{};
    if (BCryptGenRandom(nullptr, raw, sizeof(raw), BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0) {
        SecureZeroMemory(raw, sizeof(raw));
        return false;
    }
    constexpr char kHex[] = "0123456789abcdef";
    for (int i = 0; i < 16; ++i) {
        outHex[i * 2] = kHex[raw[i] >> 4];
        outHex[i * 2 + 1] = kHex[raw[i] & 0x0F];
    }
    SecureZeroMemory(raw, sizeof(raw));
    outHex[32] = '\0';
    return true;
}

std::uint16_t Start(std::string expectedHash, const DisplaySettings& settings) {
    if (expectedHash.empty() || g_listenSock != INVALID_SOCKET) return 0;
    DisplaySettings display = settings;
    WSADATA wsa{};
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return 0;

    const SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) {
        WSACleanup();
        return 0;
    }
    const BOOL exclusive = TRUE;
    u_long nonBlocking = 1;

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    int addressSize = sizeof(addr);
    if (setsockopt(s, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, reinterpret_cast<const char*>(&exclusive), sizeof(exclusive)) != 0
        || ioctlsocket(s, FIONBIO, &nonBlocking) != 0
        || bind(s, reinterpret_cast<const sockaddr*>(&addr), sizeof(addr)) != 0
        || listen(s, 4) != 0
        || getsockname(s, reinterpret_cast<sockaddr*>(&addr), &addressSize) != 0) {
        closesocket(s);
        WSACleanup();
        return 0;
    }
    g_expectedHash = std::move(expectedHash);
    g_display = std::move(display);
    g_listenSock = s;
    g_stop.store(false, std::memory_order_release);
    g_thread = CreateThread(nullptr, 0, ServerThread, nullptr, 0, nullptr);
    if (!g_thread) {
        Stop();
        return 0;
    }
    return ntohs(addr.sin_port);
}

void Stop() {
    g_stop.store(true, std::memory_order_release);
    // The listener and client operations time out, so the worker can finish before its state is cleared.
    if (g_thread) {
        WaitForSingleObject(g_thread, INFINITE);
        CloseHandle(g_thread);
        g_thread = nullptr;
    }
    if (g_listenSock != INVALID_SOCKET) {
        closesocket(g_listenSock);
        g_listenSock = INVALID_SOCKET;
        WSACleanup();
    }
    if (!g_expectedHash.empty()) {
        SecureZeroMemory(g_expectedHash.data(), g_expectedHash.size());
        g_expectedHash.clear();
    }
}

} // namespace shared_engine::neutral_zaap
