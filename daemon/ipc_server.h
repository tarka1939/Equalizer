#pragma once
#include "eq_state.h"
#include <atomic>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace eq {

/// JSON-line IPC server.
///
/// - Linux/Mac: Unix domain socket at /tmp/eq-daemon.sock
/// - Windows:   Named pipe \\.\pipe\eq-daemon (overlapped I/O, one
///              instance per client, local clients only, owner + SYSTEM
///              only; a second daemon's Start() fails on the first instance)
///
/// Each connection is handled in a separate thread.  Commands are
/// processed synchronously; the response is written before the next
/// command is read.
///
/// Shutdown ordering matters here and is not obvious: Stop() signals the
/// accept loop, shuts down (but does not close) the listening socket to
/// break it out of poll(), joins the accept thread AND every live client
/// thread, and only then closes the descriptor. Closing first -- as this
/// used to -- races the accept thread still using that fd, and can hand it
/// a descriptor number that has since been recycled by another thread.
/// Client threads are joined rather than detached because they hold raw
/// `this`/`m_state` pointers and would otherwise outlive both.
class IpcServer {
public:
    explicit IpcServer(EqState* state);
    ~IpcServer();

    IpcServer(const IpcServer&) = delete;
    IpcServer& operator=(const IpcServer&) = delete;

    /// Start listening.  Spawns an accept loop in a background thread.
    bool Start();

    /// Signal the accept loop to stop, join all worker threads, and release
    /// the socket. Safe to call more than once.
    void Stop();

    static constexpr const char* kSocketPath  = "/tmp/eq-daemon.sock";
    static constexpr const char* kPipeName    = R"(\\.\pipe\eq-daemon)";

    /// Use another name (tests run a server of their own beside a real
    /// daemon). POSIX: a socket path; Windows: a pipe name. Before Start().
    void SetEndpoint(const std::string& endpoint) { m_endpoint = endpoint; }
    const std::string& Endpoint() const { return m_endpoint; }

    /// Longest single command line accepted from a client. A client that
    /// never sends a newline would otherwise grow the per-connection buffer
    /// without bound. Sized to comfortably hold the largest legitimate
    /// command -- a set_fir with kMaxFirTaps float literals -- plus slack.
    /// 65536 taps as CurveGen writes them (9 significant digits) are about
    /// 1.1 MB; 4 MiB leaves room for any other formatting of the same list.
    static constexpr size_t kMaxLineBytes = 4u << 20;  // 4 MiB

    /// Accepted range for set_preamp, in dB. Bounded because the audio path
    /// turns this into pow(10, db/20): a large enough value overflows to
    /// +Inf, and Inf * 0 (a silent sample) is NaN, which then propagates.
    static constexpr float kMinPreampDb = -60.f;
    static constexpr float kMaxPreampDb =  20.f;

    /// Accepted ranges for each set_filters filter. The gain limit matches
    /// CurveGen's EQ project (curvegen/layers.py::validate_filter, +/-30 dB).
    /// Q is capped too: the RBJ design is fine far beyond it, but nothing a
    /// room or a listener needs is narrower than Q 100.
    static constexpr float kMaxFilterGainDb = 30.f;
    static constexpr float kMaxFilterQ      = 100.f;

    /// Install a curve exactly as set_filters / set_preamp / set_fir /
    /// clear_fir do, get_state's record included; the commands call these
    /// after validating. Public for main.cpp's --preset, which loads the
    /// curve a GUI saved before the first client connects. Non-RT. A FIR's
    /// `rate` is its design rate; the backend drops it (fir.dropped_for_rate)
    /// if the stream runs at another, as after a graph rate change.
    void InstallFilters(const std::vector<Filter>& filters, const std::vector<float>& channelGains);
    void InstallPreamp(float db);
    void InstallFir(const std::vector<float>& taps, float rate);
    void ClearFir();

private:
    void AcceptLoop();
    void HandleClient(intptr_t fd);   // POSIX: a socket fd; Windows: a pipe HANDLE
    std::string ProcessCommand(const std::string& line);

    /// Run every complete line in `buf` through ProcessCommand and hand each
    /// reply to `write`. False: disconnect (a write failed or the line limit
    /// was passed). Shared by both transports.
    bool DrainLines(std::string& buf, const std::function<bool(const std::string&)>& write);

    std::string m_endpoint;
#ifdef _WIN32
    void* m_stopEvent = nullptr;    // manual-reset; set by Stop()
    void* m_nextPipe  = nullptr;    // the instance AcceptLoop waits on
#endif

    /// Join any client threads that have finished, so a long-lived server
    /// doesn't accumulate thread objects for connections that already ended.
    void ReapFinishedClients();

    EqState*    m_state;
    int         m_listenFd = -1;
    /// Self-pipe used to wake AcceptLoop()'s poll() from Stop() without
    /// closing m_listenFd out from under it. [0] = read end, [1] = write end.
    int         m_wakePipe[2] = { -1, -1 };
    std::atomic<bool> m_running{false};
    std::thread m_thread;

    struct ClientThread {
        std::thread       thread;
        std::atomic<bool> done{false};
    };
    std::mutex m_clientsMutex;
    std::vector<std::unique_ptr<ClientThread>> m_clients;
};

} // namespace eq
