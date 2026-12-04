/*
 * ipc_server.cpp
 *
 * JSON-line IPC server for the eq-daemon.
 *
 * On POSIX systems (Linux/Mac) we use a Unix-domain socket.
 * On Windows, a named pipe (\\.\pipe\eq-daemon): byte mode, overlapped
 * I/O so Stop() can interrupt a blocked ConnectNamedPipe / ReadFile, one
 * instance per client, remote clients rejected, and a DACL granting only
 * the daemon's own user and SYSTEM (the default one lets Everyone read).
 *
 * JSON parsing is kept minimal (no external library dependency):
 * we handle the small fixed command set ourselves.
 */
#include "ipc_server.h"
#include "eq_state.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <vector>

#ifdef _WIN32
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#  include <sddl.h>
#else
#  include <sys/socket.h>
#  include <sys/stat.h>
#  include <sys/time.h>
#  include <sys/un.h>
#  include <unistd.h>
#  include <poll.h>
#  include <fcntl.h>
#  include <errno.h>
#endif

namespace eq {

namespace {

// ── Minimal JSON helpers ─────────────────────────────────────────────────────

/// Escape a string for embedding in a JSON string literal. Error responses
/// echo back the client's own `cmd` value; splicing that in raw let a command
/// name containing a quote or backslash produce malformed JSON (or inject
/// extra fields) into the reply, breaking the client's parser.
std::string JsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b";  break;
            case '\f': out += "\\f";  break;
            case '\n': out += "\\n";  break;
            case '\r': out += "\\r";  break;
            case '\t': out += "\\t";  break;
            default:
                if (c < 0x20) {
                    char buf[7];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out += static_cast<char>(c);
                }
        }
    }
    return out;
}

/// Parse a float starting at `pos`, without copying the entire remainder of
/// the line. std::stof takes a std::string, so the old
/// `std::stof(json.substr(pos))` allocated and copied every trailing byte on
/// each of the (up to kMaxFirTaps) numbers in a set_fir array, making parsing
/// quadratic in the request size.
bool ParseFloatAt(const std::string& json, size_t pos, float& out, size_t& consumed) {
    // A numeric literal can't be longer than this; bounding the copy keeps
    // the parse linear overall.
    static constexpr size_t kMaxNumberChars = 64;
    const size_t len = std::min(kMaxNumberChars, json.size() - pos);
    try {
        size_t used = 0;
        out = std::stof(json.substr(pos, len), &used);
        if (used == 0) return false;
        consumed = used;
        return true;
    } catch (...) {
        return false;
    }
}

/// Extract a string value for key in a flat JSON object.
/// Returns "" if not found.
std::string JsonGetString(const std::string& json, const std::string& key) {
    std::string needle = "\"" + key + "\"";
    auto pos = json.find(needle);
    if (pos == std::string::npos) return "";
    pos = json.find(':', pos);
    if (pos == std::string::npos) return "";
    pos = json.find('"', pos);
    if (pos == std::string::npos) return "";
    ++pos;
    auto end = json.find('"', pos);
    if (end == std::string::npos) return "";
    return json.substr(pos, end - pos);
}

/// Extract numeric value for key. Returns `def` on failure.
float JsonGetFloat(const std::string& json, const std::string& key, float def = 0.f) {
    std::string needle = "\"" + key + "\"";
    auto pos = json.find(needle);
    if (pos == std::string::npos) return def;
    pos = json.find(':', pos);
    if (pos == std::string::npos) return def;
    ++pos;
    while (pos < json.size() && (json[pos] == ' ' || json[pos] == '\t')) ++pos;
    float value = def;
    size_t consumed = 0;
    if (!ParseFloatAt(json, pos, value, consumed)) return def;
    return value;
}

/// Extract bool value for key.
bool JsonGetBool(const std::string& json, const std::string& key, bool def = false) {
    std::string needle = "\"" + key + "\"";
    auto pos = json.find(needle);
    if (pos == std::string::npos) return def;
    pos = json.find(':', pos);
    if (pos == std::string::npos) return def;
    ++pos;
    while (pos < json.size() && (json[pos] == ' ' || json[pos] == '\t')) ++pos;
    if (pos < json.size()) {
        if (json[pos] == 't') return true;
        if (json[pos] == 'f') return false;
    }
    return def;
}

/// Extract an array of 10 floats from "gains_db": [...].
bool JsonGetGains(const std::string& json, std::array<float, kBandCount>& out) {
    auto pos = json.find("\"gains_db\"");
    if (pos == std::string::npos) return false;
    pos = json.find('[', pos);
    if (pos == std::string::npos) return false;
    ++pos;
    for (int i = 0; i < kBandCount; ++i) {
        while (pos < json.size() && (json[pos] == ' ' || json[pos] == ',')) ++pos;
        if (pos >= json.size() || json[pos] == ']') return false;
        size_t consumed = 0;
        if (!ParseFloatAt(json, pos, out[i], consumed)) return false;
        pos += consumed;
    }
    return true;
}

/// Extract a variable-length array of floats for `key`: [...]. Unlike
/// JsonGetGains (fixed at kBandCount), this reads however many comma-
/// separated numbers are present between the brackets -- used for
/// set_fir's "taps" array, whose length varies per impulse response.
/// Returns false on a missing key, missing '[', or an unterminated/
/// malformed array; an empty array ("[]") is valid and yields out.empty().
/// Stops and fails past `maxCount` entries so a hostile array can't force
/// unbounded growth of `out` before the caller gets a chance to reject it.
bool JsonGetFloatArray(const std::string& json, const std::string& key,
                       std::vector<float>& out, size_t maxCount) {
    std::string needle = "\"" + key + "\"";
    auto pos = json.find(needle);
    if (pos == std::string::npos) return false;
    pos = json.find('[', pos);
    if (pos == std::string::npos) return false;
    ++pos;
    out.clear();
    while (true) {
        while (pos < json.size() && (json[pos] == ' ' || json[pos] == ',' || json[pos] == '\t')) ++pos;
        if (pos >= json.size()) return false;  // unterminated array
        if (json[pos] == ']') { ++pos; break; }
        if (out.size() >= maxCount) {
            // Report what we have; the caller's length check rejects it.
            out.push_back(0.0f);
            return true;
        }
        float value = 0.0f;
        size_t consumed = 0;
        if (!ParseFloatAt(json, pos, value, consumed)) return false;
        out.push_back(value);
        pos += consumed;
    }
    return true;
}

/// True if `key` appears in `json` as a quoted key followed by ':'.
bool JsonHasKey(const std::string& json, const std::string& key) {
    const std::string needle = "\"" + key + "\"";
    auto pos = json.find(needle);
    if (pos == std::string::npos) return false;
    pos += needle.size();
    while (pos < json.size() && (json[pos] == ' ' || json[pos] == '\t')) ++pos;
    return pos < json.size() && json[pos] == ':';
}

/// set_filters' type names, indexed by FilterKind.
const char* const kFilterKindNames[] = { "PK", "LSC", "HSC", "LP", "HP", "BP", "NO", "AP" };

const char* FilterKindName(FilterKind k) {
    const auto i = static_cast<size_t>(k);
    return i < sizeof(kFilterKindNames) / sizeof(kFilterKindNames[0]) ? kFilterKindNames[i] : "PK";
}

/// Parse set_filters' "filters": [ {...}, ... ] into `out`. Each object needs
/// "type" (PK, LSC, HSC, LP, HP, BP, NO or AP), "fc", "q" and "gain_db"
/// (which only PK, LSC and HSC use); "enabled" is
/// optional (default true), and so is "channels", a non-empty array of
/// 0-based channel indices below 32 the filter is limited to (default: all
/// channels -- Equalizer APO's Channel: scoping). Values are range-checked against what
/// DSP::FilterBank and CurveGen (curvegen/layers.py::validate_filter) accept:
/// 0 < fc < Nyquist of `sampleRate`, 0 < q <= kMaxFilterQ, |gain_db| <=
/// kMaxFilterGainDb. On failure `error` says which filter and why. Objects
/// must be flat (no nested braces) -- the filter format has none; the
/// "channels" array holds numbers only, so the first '}' still ends one.
bool JsonGetFilters(const std::string& json, float sampleRate,
                    std::vector<Filter>& out, std::string& error) {
    out.clear();
    auto pos = json.find("\"filters\"");
    if (pos == std::string::npos) { error = "missing filters array"; return false; }
    pos = json.find('[', pos);
    if (pos == std::string::npos) { error = "missing filters array"; return false; }
    ++pos;
    const float nyquist = sampleRate * 0.5f;
    while (true) {
        while (pos < json.size() && (json[pos] == ' ' || json[pos] == ',' || json[pos] == '\t')) ++pos;
        if (pos >= json.size()) { error = "unterminated filters array"; return false; }
        if (json[pos] == ']') break;
        if (json[pos] != '{') { error = "filters must be an array of objects"; return false; }
        const auto end = json.find('}', pos);
        if (end == std::string::npos) { error = "unterminated filter object"; return false; }
        const std::string obj = json.substr(pos, end - pos + 1);
        if (obj.find('{', 1) != std::string::npos) { error = "nested object in filters"; return false; }
        const std::string idx = "filter " + std::to_string(out.size()) + ": ";
        if (out.size() >= kMaxFilters) {
            error = "too many filters (max " + std::to_string(kMaxFilters) + ")";
            return false;
        }

        Filter f;
        const std::string type = JsonGetString(obj, "type");
        bool known = false;
        for (size_t k = 0; k < sizeof(kFilterKindNames) / sizeof(kFilterKindNames[0]); ++k) {
            if (type == kFilterKindNames[k]) {
                f.type = static_cast<FilterKind>(k);
                known = true;
                break;
            }
        }
        if (!known) { error = idx + "type must be PK, LSC, HSC, LP, HP, BP, NO or AP"; return false; }
        for (const char* key : { "fc", "q", "gain_db" }) {
            if (!JsonHasKey(obj, key)) { error = idx + "missing " + key; return false; }
        }
        const float nan = std::nanf("");
        f.fc = JsonGetFloat(obj, "fc", nan);
        f.q = JsonGetFloat(obj, "q", nan);
        f.gain_db = JsonGetFloat(obj, "gain_db", nan);
        f.enabled = JsonGetBool(obj, "enabled", true);
        if (JsonHasKey(obj, "channels")) {
            std::vector<float> chans;
            if (!JsonGetFloatArray(obj, "channels", chans, 32) || chans.empty() || chans.size() > 32) {
                error = idx + "channels must be a non-empty array of channel indices";
                return false;
            }
            f.channels = 0;
            for (float c : chans) {
                if (!(c >= 0.f && c < 32.f) || c != std::floor(c)) {
                    error = idx + "channels must hold whole numbers from 0 to 31";
                    return false;
                }
                f.channels |= 1u << static_cast<uint32_t>(c);
            }
        }
        if (!std::isfinite(f.fc) || !std::isfinite(f.q) || !std::isfinite(f.gain_db)) {
            error = idx + "fc, q and gain_db must be finite numbers";
            return false;
        }
        if (!(f.fc > 0.f && f.fc < nyquist)) {
            error = idx + "fc must be between 0 and Nyquist (" + std::to_string(static_cast<int>(nyquist)) + " Hz)";
            return false;
        }
        if (!(f.q > 0.f && f.q <= IpcServer::kMaxFilterQ)) {
            error = idx + "q must be in (0, " + std::to_string(static_cast<int>(IpcServer::kMaxFilterQ)) + "]";
            return false;
        }
        if (std::fabs(f.gain_db) > IpcServer::kMaxFilterGainDb) {
            error = idx + "gain_db must be within +/-" + std::to_string(static_cast<int>(IpcServer::kMaxFilterGainDb)) + " dB";
            return false;
        }
        out.push_back(f);
        pos = end + 1;
    }
    return true;
}

/// True if every element is finite. A NaN or Inf arriving over IPC otherwise
/// reaches Biquad/PartitionedConvolver and permanently poisons the filter state -- see
/// DSP/Biquad.h's note on SetCoefficients. Those layers reject non-finite
/// values themselves as a backstop; rejecting here means the client gets a
/// real error instead of a silently-ignored command.
template <typename Container>
bool AllFinite(const Container& values) {
    for (float v : values) {
        if (!std::isfinite(v)) return false;
    }
    return true;
}

/// Build a simple JSON-line response.
std::string OkResponse() { return "{\"ok\":true}\n"; }
std::string ErrResponse(const std::string& msg) {
    return "{\"ok\":false,\"error\":\"" + JsonEscape(msg) + "\"}\n";
}

#ifdef _WIN32
std::wstring Widen(const std::string& s) {
    if (s.empty()) return std::wstring();
    const int n = ::MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring w(static_cast<size_t>(n), L'\0');
    ::MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), &w[0], n);
    return w;
}

/// "D:P(A;;GA;;;<this user's SID>)(A;;GA;;;SY)": the pipe is the daemon's
/// user's and SYSTEM's only. The default named-pipe DACL grants Everyone
/// read access; this daemon drives the audio path, so nobody else may talk
/// to it. Empty on failure (the caller then refuses to start).
std::wstring OwnerOnlySddl() {
    HANDLE token = nullptr;
    if (!::OpenProcessToken(::GetCurrentProcess(), TOKEN_QUERY, &token)) return {};
    DWORD len = 0;
    ::GetTokenInformation(token, TokenUser, nullptr, 0, &len);
    std::vector<unsigned char> buf(len);
    std::wstring sddl;
    if (len && ::GetTokenInformation(token, TokenUser, buf.data(), len, &len)) {
        LPWSTR sid = nullptr;
        if (::ConvertSidToStringSidW(reinterpret_cast<TOKEN_USER*>(buf.data())->User.Sid, &sid)) {
            sddl = L"D:P(A;;GA;;;" + std::wstring(sid) + L")(A;;GA;;;SY)";
            ::LocalFree(sid);
        }
    }
    ::CloseHandle(token);
    return sddl;
}

/// One pipe instance, overlapped. `first`: FILE_FLAG_FIRST_PIPE_INSTANCE, so
/// a second daemon (or a test server) on the same name fails instead of
/// silently sharing it.
HANDLE CreatePipeInstance(const std::wstring& name, bool first) {
    const std::wstring sddl = OwnerOnlySddl();
    if (sddl.empty()) return INVALID_HANDLE_VALUE;
    PSECURITY_DESCRIPTOR sd = nullptr;
    if (!::ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl.c_str(), SDDL_REVISION_1, &sd, nullptr))
        return INVALID_HANDLE_VALUE;
    SECURITY_ATTRIBUTES sa{ sizeof(sa), sd, FALSE };
    DWORD open = PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED;
    if (first) open |= FILE_FLAG_FIRST_PIPE_INSTANCE;
    HANDLE h = ::CreateNamedPipeW(name.c_str(), open,
                                  PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT |
                                  PIPE_REJECT_REMOTE_CLIENTS,
                                  PIPE_UNLIMITED_INSTANCES, 64 * 1024, 64 * 1024, 0, &sa);
    ::LocalFree(sd);
    return h;
}

/// Wait for an overlapped operation, or for `stop` / `timeoutMs`. On a stop
/// or a timeout the I/O is cancelled and false returned; `bytes` gets the
/// count on success.
bool WaitIo(HANDLE h, OVERLAPPED& ov, HANDLE stop, DWORD timeoutMs, DWORD& bytes) {
    HANDLE events[2] = { ov.hEvent, stop };
    const DWORD r = ::WaitForMultipleObjects(2, events, FALSE, timeoutMs);
    if (r == WAIT_OBJECT_0)
        return ::GetOverlappedResult(h, &ov, &bytes, FALSE) != FALSE;
    ::CancelIoEx(h, &ov);
    ::GetOverlappedResult(h, &ov, &bytes, TRUE);   // let the cancel finish before `ov` goes away
    return false;
}

/// Write it all; false if the client went away or stopped reading for 2 s
/// (it would otherwise wedge this thread, and Stop()'s join with it).
bool PipeWriteAll(HANDLE h, HANDLE stop, const std::string& s) {
    OVERLAPPED ov{};
    ov.hEvent = ::CreateEventW(nullptr, TRUE, FALSE, nullptr);
    size_t sent = 0;
    bool ok = true;
    while (ok && sent < s.size()) {
        ::ResetEvent(ov.hEvent);
        DWORD n = 0;
        const DWORD chunk = static_cast<DWORD>(std::min<size_t>(s.size() - sent, 1u << 20));
        if (!::WriteFile(h, s.data() + sent, chunk, nullptr, &ov) &&
            ::GetLastError() != ERROR_IO_PENDING) { ok = false; break; }
        ok = WaitIo(h, ov, stop, 2000, n) && n > 0;
        sent += n;
    }
    ::CloseHandle(ov.hEvent);
    return ok;
}
#endif

#ifndef _WIN32
/// Write the whole buffer, looping over partial writes. Returns false if the
/// peer went away or stopped reading. ::write() on a socket is permitted to
/// accept fewer bytes than requested; the previous code only checked for < 0
/// and so could silently truncate a response (get_state's is the longest).
///
/// EAGAIN here means the SO_SNDTIMEO set in HandleClient() expired, i.e. the
/// peer isn't draining its receive buffer. That is treated as a dead
/// connection rather than retried: blocking here would hold up Stop(), which
/// now joins client threads instead of detaching them.
bool WriteAll(int fd, const char* data, size_t len) {
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = ::write(fd, data + sent, len - sent);
        if (n > 0) {
            sent += static_cast<size_t>(n);
            continue;
        }
        if (n < 0 && errno == EINTR)
            continue;
        return false;
    }
    return true;
}
#endif

} // anonymous namespace

// ── IpcServer ────────────────────────────────────────────────────────────────

IpcServer::IpcServer(EqState* state)
#ifdef _WIN32
    : m_state(state), m_endpoint(kPipeName) {}
#else
    : m_state(state), m_endpoint(kSocketPath) {}
#endif

IpcServer::~IpcServer() { Stop(); }

bool IpcServer::Start() {
#ifdef _WIN32
    if (m_running.load()) return true;
    // The first instance is created here, not in the accept thread, so a
    // name already taken (another daemon) fails Start() itself.
    HANDLE first = CreatePipeInstance(Widen(m_endpoint), true);
    if (first == INVALID_HANDLE_VALUE) {
        std::cerr << "[IPC] CreateNamedPipe " << m_endpoint << " failed (error "
                  << ::GetLastError() << "): is another eq-daemon running?\n";
        return false;
    }
    m_stopEvent = ::CreateEventW(nullptr, TRUE, FALSE, nullptr);
    if (!m_stopEvent) {
        ::CloseHandle(first);
        return false;
    }
    m_nextPipe = first;
    m_running = true;
    m_thread  = std::thread(&IpcServer::AcceptLoop, this);
    std::cout << "[IPC] Listening on " << m_endpoint << "\n";
    return true;
#else
    const char* path = m_endpoint.c_str();
    // Remove stale socket file.
    ::unlink(path);

    m_listenFd = ::socket(AF_UNIX, SOCK_STREAM, 0);
    if (m_listenFd < 0) {
        std::perror("[IPC] socket");
        return false;
    }

    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;
    std::strncpy(addr.sun_path, path, sizeof(addr.sun_path) - 1);

    if (::bind(m_listenFd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
        std::perror("[IPC] bind");
        ::close(m_listenFd);
        m_listenFd = -1;
        return false;
    }

    // Restrict the socket to the owning user. A Unix socket created under the
    // process umask is commonly world-writable, which would let any local
    // account drive this daemon's audio processing.
    if (::chmod(path, S_IRUSR | S_IWUSR) < 0)
        std::perror("[IPC] chmod (continuing)");

    if (::listen(m_listenFd, 8) < 0) {
        std::perror("[IPC] listen");
        ::close(m_listenFd);
        m_listenFd = -1;
        return false;
    }

    // Make listen socket non-blocking so accept() never stalls the loop.
    int flags = ::fcntl(m_listenFd, F_GETFL, 0);
    ::fcntl(m_listenFd, F_SETFL, flags | O_NONBLOCK);

    // Self-pipe so Stop() can wake the accept loop immediately instead of
    // waiting out a poll timeout -- and, more importantly, without closing
    // the listening descriptor while the accept thread is still using it.
    if (::pipe(m_wakePipe) < 0) {
        std::perror("[IPC] pipe");
        ::close(m_listenFd);
        m_listenFd = -1;
        return false;
    }
    ::fcntl(m_wakePipe[0], F_SETFL, O_NONBLOCK);

    m_running = true;
    m_thread  = std::thread(&IpcServer::AcceptLoop, this);
    std::cout << "[IPC] Listening on " << m_endpoint << "\n";
    return true;
#endif
}

void IpcServer::Stop() {
    if (!m_running.exchange(false) && !m_thread.joinable())
        return;  // never started, or already stopped

#ifdef _WIN32
    // 1. Wake the accept loop and every client: all of them wait on this
    //    event beside their own I/O, and cancel that I/O when it fires.
    if (m_stopEvent) ::SetEvent(static_cast<HANDLE>(m_stopEvent));
#else
    // 1. Wake the accept loop. Note we do NOT close m_listenFd yet: the
    //    accept thread is still polling it, and closing a descriptor another
    //    thread is using is a use-after-free in disguise (the number can be
    //    handed straight back out by a concurrent open()).
    if (m_wakePipe[1] >= 0) {
        const char byte = 1;
        ssize_t ignored = ::write(m_wakePipe[1], &byte, 1);
        (void)ignored;
    }
#endif

    // 2. Join the accept thread, so nothing new is spawned from here on.
    if (m_thread.joinable())
        m_thread.join();

    // 3. Join every live client thread. These used to be detached, which let
    //    them keep using `this` and `m_state` after the server (and, via
    //    ~IpcServer, often the whole daemon) was gone.
    std::vector<std::unique_ptr<ClientThread>> clients;
    {
        std::lock_guard<std::mutex> lock(m_clientsMutex);
        clients.swap(m_clients);
    }
    for (auto& c : clients) {
        if (c->thread.joinable())
            c->thread.join();
    }

#ifndef _WIN32
    // 4. Only now is it safe to release the descriptors.
    if (m_listenFd >= 0) {
        ::close(m_listenFd);
        m_listenFd = -1;
        ::unlink(m_endpoint.c_str());
    }
    for (int& fd : m_wakePipe) {
        if (fd >= 0) { ::close(fd); fd = -1; }
    }
#else
    if (m_nextPipe) { ::CloseHandle(static_cast<HANDLE>(m_nextPipe)); m_nextPipe = nullptr; }
    if (m_stopEvent) { ::CloseHandle(static_cast<HANDLE>(m_stopEvent)); m_stopEvent = nullptr; }
#endif
}

void IpcServer::ReapFinishedClients() {
    std::lock_guard<std::mutex> lock(m_clientsMutex);
    for (auto it = m_clients.begin(); it != m_clients.end();) {
        if ((*it)->done.load(std::memory_order_acquire)) {
            if ((*it)->thread.joinable())
                (*it)->thread.join();
            it = m_clients.erase(it);
        } else {
            ++it;
        }
    }
}

void IpcServer::AcceptLoop() {
#ifndef _WIN32
    while (m_running.load()) {
        pollfd pfds[2];
        pfds[0] = pollfd{ m_listenFd,   POLLIN, 0 };
        pfds[1] = pollfd{ m_wakePipe[0], POLLIN, 0 };

        int r = ::poll(pfds, 2, 200 /*ms*/);
        if (r < 0 && errno == EINTR) continue;

        // Stop() wrote to the wake pipe.
        if (r > 0 && (pfds[1].revents & POLLIN))
            break;

        ReapFinishedClients();

        if (r <= 0 || !(pfds[0].revents & POLLIN)) continue;

        int clientFd = ::accept(m_listenFd, nullptr, nullptr);
        if (clientFd < 0) continue;

        if (!m_running.load()) { ::close(clientFd); break; }

        auto entry = std::make_unique<ClientThread>();
        ClientThread* raw = entry.get();
        raw->thread = std::thread([this, clientFd, raw]() {
            HandleClient(clientFd);
            raw->done.store(true, std::memory_order_release);
        });
        {
            std::lock_guard<std::mutex> lock(m_clientsMutex);
            m_clients.push_back(std::move(entry));
        }
    }
#else
    const std::wstring name = Widen(m_endpoint);
    HANDLE stop = static_cast<HANDLE>(m_stopEvent);
    OVERLAPPED ov{};
    ov.hEvent = ::CreateEventW(nullptr, TRUE, FALSE, nullptr);
    while (m_running.load()) {
        HANDLE pipe = static_cast<HANDLE>(m_nextPipe);
        if (!pipe || pipe == INVALID_HANDLE_VALUE) {
            // Creating the next instance failed (out of handles?): retry
            // rather than spin, and never stop listening for good.
            if (::WaitForSingleObject(stop, 500) == WAIT_OBJECT_0) break;
            HANDLE h = CreatePipeInstance(name, false);
            m_nextPipe = (h == INVALID_HANDLE_VALUE) ? nullptr : h;
            continue;
        }
        ::ResetEvent(ov.hEvent);
        bool connected = false;
        if (::ConnectNamedPipe(pipe, &ov)) {
            connected = true;
        } else {
            const DWORD err = ::GetLastError();
            if (err == ERROR_PIPE_CONNECTED) {
                connected = true;               // the client was quicker than us
            } else if (err == ERROR_IO_PENDING) {
                DWORD ignored = 0;
                HANDLE events[2] = { ov.hEvent, stop };
                const DWORD r = ::WaitForMultipleObjects(2, events, FALSE, 200);
                ReapFinishedClients();
                if (r == WAIT_OBJECT_0) {
                    connected = ::GetOverlappedResult(pipe, &ov, &ignored, FALSE) != FALSE;
                } else if (r == WAIT_TIMEOUT) {
                    // Keep the pending connect: a later wait picks it up.
                    // (Re-issuing ConnectNamedPipe on a pending instance is
                    // an error, so wait on the same OVERLAPPED again.)
                    while (m_running.load()) {
                        const DWORD r2 = ::WaitForMultipleObjects(2, events, FALSE, 200);
                        ReapFinishedClients();
                        if (r2 == WAIT_TIMEOUT) continue;
                        if (r2 == WAIT_OBJECT_0)
                            connected = ::GetOverlappedResult(pipe, &ov, &ignored, FALSE) != FALSE;
                        break;
                    }
                }
                if (!connected) {
                    ::CancelIoEx(pipe, &ov);
                    ::GetOverlappedResult(pipe, &ov, &ignored, TRUE);
                }
            }
        }
        if (!m_running.load()) break;
        if (!connected) {
            // A client that connected and left before we saw it, or an
            // error: recycle the instance.
            ::DisconnectNamedPipe(pipe);
            continue;
        }
        // Hand this instance to a client thread; listen on a fresh one.
        HANDLE h = CreatePipeInstance(name, false);
        m_nextPipe = (h == INVALID_HANDLE_VALUE) ? nullptr : h;
        auto entry = std::make_unique<ClientThread>();
        ClientThread* raw = entry.get();
        raw->thread = std::thread([this, pipe, raw]() {
            HandleClient(reinterpret_cast<intptr_t>(pipe));
            raw->done.store(true, std::memory_order_release);
        });
        {
            std::lock_guard<std::mutex> lock(m_clientsMutex);
            m_clients.push_back(std::move(entry));
        }
    }
    ::CloseHandle(ov.hEvent);
#endif
}

bool IpcServer::DrainLines(std::string& buf,
                           const std::function<bool(const std::string&)>& write) {
    size_t pos;
    while ((pos = buf.find('\n')) != std::string::npos) {
        std::string line = buf.substr(0, pos);
        buf.erase(0, pos + 1);
        if (!line.empty() && line.back() == '\r') line.pop_back();   // a CRLF client
        if (!write(ProcessCommand(line)))
            return false;  // client likely gone
    }
    // A client that never sends a newline would otherwise grow `buf`
    // without limit -- an unauthenticated local memory-exhaustion DoS.
    if (buf.size() > kMaxLineBytes) {
        write(ErrResponse("command line too long"));
        return false;
    }
    return true;
}

void IpcServer::HandleClient(intptr_t handle) {
#ifndef _WIN32
    const int fd = static_cast<int>(handle);
    // Bounded blocking reads so this thread notices Stop() and can be joined
    // instead of sitting in read() forever on an idle connection. The send
    // timeout matters for the same reason: a peer that connects and then never
    // reads would otherwise wedge this thread inside write() and, with it,
    // Stop()'s join.
    timeval tv{};
    tv.tv_sec  = 0;
    tv.tv_usec = 200 * 1000;
    ::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    std::string buf;
    buf.reserve(256);
    char tmp[256];

    while (m_running.load()) {
        ssize_t n = ::read(fd, tmp, sizeof(tmp) - 1);
        if (n < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)
                continue;  // read timeout -- re-check m_running
            break;
        }
        if (n == 0) break;  // peer closed
        buf.append(tmp, static_cast<size_t>(n));

        // Process complete newline-delimited lines.
        if (!DrainLines(buf, [fd](const std::string& resp) {
                return WriteAll(fd, resp.c_str(), resp.size());
            }))
            break;
    }
    ::close(fd);
#else
    HANDLE pipe = reinterpret_cast<HANDLE>(handle);
    HANDLE stop = static_cast<HANDLE>(m_stopEvent);
    OVERLAPPED ov{};
    ov.hEvent = ::CreateEventW(nullptr, TRUE, FALSE, nullptr);
    std::string buf;
    std::vector<char> tmp(64 * 1024);
    while (m_running.load()) {
        ::ResetEvent(ov.hEvent);
        DWORD n = 0;
        if (!::ReadFile(pipe, tmp.data(), static_cast<DWORD>(tmp.size()), nullptr, &ov) &&
            ::GetLastError() != ERROR_IO_PENDING)
            break;                                   // client closed (ERROR_BROKEN_PIPE)
        if (!WaitIo(pipe, ov, stop, INFINITE, n) || n == 0)
            break;                                   // stopping, or the client went away
        buf.append(tmp.data(), n);
        if (!DrainLines(buf, [pipe, stop](const std::string& resp) {
                return PipeWriteAll(pipe, stop, resp);
            }))
            break;
    }
    ::CloseHandle(ov.hEvent);
    // Close, not DisconnectNamedPipe: that discards replies the client has
    // not read yet (the "command line too long" one, say); after a plain
    // close the client reads them, then gets ERROR_BROKEN_PIPE.
    ::CloseHandle(pipe);
#endif
}

void IpcServer::InstallFilters(const std::vector<Filter>& filters, const std::vector<float>& channelGains)
{
    const uint32_t n = static_cast<uint32_t>(std::min<size_t>(filters.size(), kMaxFilters));
    const uint32_t g = static_cast<uint32_t>(std::min<size_t>(channelGains.size(), kMaxChannelGains));
    m_state->SetFilters(filters.data(), n, channelGains.data(), g);
    std::copy(filters.begin(), filters.begin() + n, m_state->current_filters.begin());
    m_state->current_filter_count = n;
    std::copy(channelGains.begin(), channelGains.begin() + g, m_state->current_channel_gains.begin());
    m_state->current_channel_gain_count = g;
    m_state->current_is_filters = true;
}

void IpcServer::InstallPreamp(float db)
{
    m_state->preamp_db.store(db, std::memory_order_relaxed);
}

void IpcServer::InstallFir(const std::vector<float>& taps, float rate)
{
    m_state->SetImpulseResponse(taps.data(), static_cast<uint32_t>(taps.size()), rate);
    m_state->current_fir_length = static_cast<uint32_t>(taps.size());
    m_state->fir_rate.store(rate);
    m_state->fir_dropped_for_rate.store(0.f);
}

void IpcServer::ClearFir()
{
    m_state->ClearImpulseResponse();
    m_state->current_fir_length = 0;
    m_state->fir_rate.store(0.f);
    m_state->fir_dropped_for_rate.store(0.f);
}

std::string IpcServer::ProcessCommand(const std::string& line) {
    if (line.empty()) return ErrResponse("empty command");

    std::string cmd = JsonGetString(line, "cmd");

    if (cmd == "set_bands") {
        std::array<float, kBandCount> gains{};
        if (!JsonGetGains(line, gains))
            return ErrResponse("invalid gains_db array");
        if (!AllFinite(gains))
            return ErrResponse("gains_db contains a non-finite value");
        m_state->SetGains(gains);
        m_state->current_gains = gains;
        m_state->current_is_filters = false;
        std::cout << "[IPC] set_bands applied\n";
        return OkResponse();
    }

    if (cmd == "set_filters") {
        std::vector<Filter> filters;
        std::string error;
        if (!JsonGetFilters(line, m_state->sample_rate.load(), filters, error))
            return ErrResponse(error);
        std::vector<float> gains;
        if (JsonHasKey(line, "channel_gains_db")) {
            if (!JsonGetFloatArray(line, "channel_gains_db", gains, kMaxChannelGains)
                || gains.size() > kMaxChannelGains)
                return ErrResponse("channel_gains_db must be an array of at most "
                                   + std::to_string(kMaxChannelGains) + " numbers");
            for (float g : gains)
                if (!std::isfinite(g) || std::fabs(g) > kMaxChannelGainDb)
                    return ErrResponse("channel_gains_db values must be finite and within +/-"
                                       + std::to_string(static_cast<int>(kMaxChannelGainDb)) + " dB");
        }
        InstallFilters(filters, gains);
        std::cout << "[IPC] set_filters applied (" << filters.size() << " filters)\n";
        return OkResponse();
    }

    if (cmd == "set_preamp") {
        float db = JsonGetFloat(line, "gain_db");
        if (!std::isfinite(db))
            return ErrResponse("gain_db must be a finite number");
        // Bound the range before it becomes a linear multiplier: the audio
        // path computes pow(10, db/20), and a large enough db yields +Inf,
        // which turns any silent sample into Inf*0 == NaN.
        if (db < kMinPreampDb || db > kMaxPreampDb) {
            return ErrResponse("gain_db out of range ["
                               + std::to_string(static_cast<int>(kMinPreampDb)) + ", "
                               + std::to_string(static_cast<int>(kMaxPreampDb)) + "] dB");
        }
        InstallPreamp(db);
        std::cout << "[IPC] set_preamp " << db << " dB\n";
        return OkResponse();
    }

    if (cmd == "set_enabled") {
        bool en = JsonGetBool(line, "enabled", true);
        m_state->enabled.store(en, std::memory_order_relaxed);
        std::cout << "[IPC] set_enabled " << (en ? "true" : "false") << "\n";
        return OkResponse();
    }

    if (cmd == "set_fir") {
        std::vector<float> taps;
        if (!JsonGetFloatArray(line, "taps", taps, EqState::kMaxFirTaps + 1))
            return ErrResponse("invalid taps array");
        if (taps.empty())
            return ErrResponse("taps array must not be empty (use clear_fir to disable FIR)");
        if (taps.size() > EqState::kMaxFirTaps)
            return ErrResponse("taps array exceeds max length (" + std::to_string(EqState::kMaxFirTaps) + ")");
        if (!AllFinite(taps))
            return ErrResponse("taps contains a non-finite value");
        // Taps carry no rate: record the one they were designed for. A sender
        // that states it ("sample_rate") is refused on a mismatch; otherwise
        // the graph's current rate is assumed. The backend drops the FIR if
        // the graph has moved to another rate by the time it installs it.
        const float graphRate = m_state->sample_rate.load();
        float firRate = graphRate;
        if (line.find("\"sample_rate\"") != std::string::npos) {
            const float stated = JsonGetFloat(line, "sample_rate", -1.f);
            if (!(stated > 0.f) || !std::isfinite(stated))
                return ErrResponse("invalid sample_rate");
            if (EqState::FirRateConflicts(stated, graphRate))
                return ErrResponse("FIR designed for " + std::to_string(static_cast<long>(stated)) +
                                   " Hz, graph runs at " + std::to_string(static_cast<long>(graphRate)) + " Hz");
            firRate = stated;
        }
        InstallFir(taps, firRate);
        std::cout << "[IPC] set_fir applied (" << taps.size() << " taps, designed for "
                  << firRate << " Hz)\n";
        return OkResponse();
    }

    if (cmd == "clear_fir") {
        ClearFir();
        std::cout << "[IPC] clear_fir applied\n";
        return OkResponse();
    }

    if (cmd == "get_state") {
        std::ostringstream ss;
        ss << "{\"gains_db\":[";
        for (int i = 0; i < kBandCount; ++i) {
            ss << m_state->current_gains[i];
            if (i + 1 < kBandCount) ss << ",";
        }
        ss << "],\"preamp_db\":" << m_state->preamp_db.load()
           << ",\"enabled\":"   << (m_state->enabled.load() ? "true" : "false")
           << ",\"sample_rate\":" << m_state->sample_rate.load()
           << ",\"channels\":"  << m_state->channels.load()
           << ",\"fir_length\":" << m_state->current_fir_length.load()
           << ",\"fir\":{\"taps\":" << m_state->current_fir_length.load()
           << ",\"sample_rate\":" << m_state->fir_rate.load()
           << ",\"dropped_for_rate\":" << m_state->fir_dropped_for_rate.load() << "}"
           << ",\"running\":" << (m_state->running.load() ? "true" : "false")
           << ",\"underruns\":" << m_state->underruns.load()
           << ",\"overruns\":" << m_state->overruns.load()
           << ",\"latency_frames\":" << m_state->latency_frames.load()
           << ",\"curve\":\"" << (m_state->current_is_filters ? "filters" : "bands") << "\""
           << ",\"filters\":[";
        if (m_state->current_is_filters) {
            for (uint32_t i = 0; i < m_state->current_filter_count; ++i) {
                const Filter& f = m_state->current_filters[i];
                if (i) ss << ",";
                ss << "{\"type\":\"" << FilterKindName(f.type) << "\""
                   << ",\"fc\":" << f.fc << ",\"q\":" << f.q
                   << ",\"gain_db\":" << f.gain_db
                   << ",\"enabled\":" << (f.enabled ? "true" : "false");
                if (f.channels != kAllChannels) {
                    ss << ",\"channels\":[";
                    bool first = true;
                    for (uint32_t c = 0; c < 32; ++c) {
                        if (!((f.channels >> c) & 1u)) continue;
                        if (!first) ss << ",";
                        ss << c;
                        first = false;
                    }
                    ss << "]";
                }
                ss << "}";
            }
        }
        ss << "],\"channel_gains_db\":[";
        if (m_state->current_is_filters) {
            for (uint32_t c = 0; c < m_state->current_channel_gain_count; ++c) {
                if (c) ss << ",";
                ss << m_state->current_channel_gains[c];
            }
        }
        ss << "]}\n";
        return ss.str();
    }

    if (cmd == "load_preset") {
        // The path is readable; actual file parsing happens here.
        std::string path = JsonGetString(line, "path");
        if (path.empty())
            return ErrResponse("missing path");
        // TODO: read file, parse JSON preset, call SetGains().
        std::cout << "[IPC] load_preset: " << path << " (not yet implemented)\n";
        return ErrResponse("load_preset not yet implemented");
    }

    return ErrResponse("unknown command: " + cmd);
}

} // namespace eq
