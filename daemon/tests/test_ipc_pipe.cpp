/*
 * test_ipc_pipe.cpp -- eq::IpcServer over its Windows named pipe.
 *
 * The POSIX socket transport has tests/test_ipc_server.cpp, which also covers
 * the command set itself (shared code). This one covers what is Windows-only:
 * the pipe's lifecycle, several clients at once, a second server on the same
 * name, a client that never sends a newline, CRLF line ends, and Stop() with
 * idle clients still connected (it must return, not hang on a blocked read).
 *
 * Every server here listens on a name of its own (SetEndpoint), so a real
 * eq-daemon running on the machine is never touched. No audio.
 */
#ifndef _WIN32
#error "test_ipc_pipe.cpp is Windows-only"
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

#include "../eq_state.h"
#include "../ipc_server.h"

#include <chrono>
#include <cstdio>
#include <string>
#include <thread>

namespace {

int g_checks = 0, g_failures = 0;
const char* g_test = "";

#define CHECK(c) do { ++g_checks; if (!(c)) { ++g_failures; \
    std::fprintf(stderr, "[FAIL] %s: %s (%s:%d)\n", g_test, #c, __FILE__, __LINE__); } } while (0)

std::string Name() {
    static int n = 0;
    return "\\\\.\\pipe\\eq-daemon-test-" + std::to_string(::GetCurrentProcessId()) + "-" +
           std::to_string(++n);
}

struct Client {
    HANDLE h = INVALID_HANDLE_VALUE;
    explicit Client(const std::string& name) {
        for (int i = 0; i < 50 && h == INVALID_HANDLE_VALUE; ++i) {
            h = ::CreateFileA(name.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                              OPEN_EXISTING, 0, nullptr);
            if (h == INVALID_HANDLE_VALUE) {
                if (::GetLastError() == ERROR_PIPE_BUSY) ::WaitNamedPipeA(name.c_str(), 200);
                else std::this_thread::sleep_for(std::chrono::milliseconds(20));
            }
        }
    }
    ~Client() { if (h != INVALID_HANDLE_VALUE) ::CloseHandle(h); }
    bool ok() const { return h != INVALID_HANDLE_VALUE; }
    bool Send(const std::string& s) {
        DWORD n = 0;
        return ::WriteFile(h, s.data(), static_cast<DWORD>(s.size()), &n, nullptr) &&
               n == s.size();
    }
    /// One reply line ("" if the server closed the pipe).
    std::string Line() {
        std::string out;
        char c;
        DWORD n = 0;
        while (::ReadFile(h, &c, 1, &n, nullptr) && n == 1) {
            if (c == '\n') return out;
            out += c;
        }
        return out;
    }
    std::string Ask(const std::string& cmd) { return Send(cmd) ? Line() : std::string(); }
};

bool Has(const std::string& s, const char* what) { return s.find(what) != std::string::npos; }

void TestRoundTrip() {
    g_test = "round trip";
    eq::EqState state;
    eq::IpcServer server(&state);
    const std::string name = Name();
    server.SetEndpoint(name);
    CHECK(server.Start());
    Client c(name);
    CHECK(c.ok());
    CHECK(Has(c.Ask("{\"cmd\":\"get_state\"}\n"), "\"sample_rate\""));
    CHECK(Has(c.Ask("{\"cmd\":\"set_preamp\",\"gain_db\":-3}\n"), "\"ok\":true"));
    CHECK(state.preamp_db.load() == -3.f);
    // CRLF, as a Windows client may send it.
    CHECK(Has(c.Ask("{\"cmd\":\"set_enabled\",\"enabled\":false}\r\n"), "\"ok\":true"));
    CHECK(!state.enabled.load());
    CHECK(Has(c.Ask("{\"cmd\":\"nonsense\"}\n"), "\"ok\":false"));
    server.Stop();
}

void TestSeveralClients() {
    g_test = "several clients";
    eq::EqState state;
    eq::IpcServer server(&state);
    const std::string name = Name();
    server.SetEndpoint(name);
    CHECK(server.Start());
    Client a(name), b(name), c(name);
    CHECK(a.ok() && b.ok() && c.ok());
    CHECK(Has(b.Ask("{\"cmd\":\"set_preamp\",\"gain_db\":-6}\n"), "\"ok\":true"));
    CHECK(Has(a.Ask("{\"cmd\":\"get_state\"}\n"), "\"preamp_db\":-6"));
    CHECK(Has(c.Ask("{\"cmd\":\"get_state\"}\n"), "\"preamp_db\":-6"));
    server.Stop();
}

void TestSecondServerOnTheSameNameFails() {
    g_test = "second server";
    eq::EqState state;
    eq::IpcServer one(&state), two(&state);
    const std::string name = Name();
    one.SetEndpoint(name);
    two.SetEndpoint(name);
    CHECK(one.Start());
    CHECK(!two.Start());
    one.Stop();
}

void TestStopWithIdleClientsReturns() {
    g_test = "stop with idle clients";
    eq::EqState state;
    auto server = std::make_unique<eq::IpcServer>(&state);
    const std::string name = Name();
    server->SetEndpoint(name);
    CHECK(server->Start());
    Client a(name), b(name);
    CHECK(a.ok() && b.ok());
    CHECK(Has(a.Ask("{\"cmd\":\"get_state\"}\n"), "\"sample_rate\""));
    const auto t0 = std::chrono::steady_clock::now();
    server->Stop();
    const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                        std::chrono::steady_clock::now() - t0).count();
    CHECK(ms < 2000);
    CHECK(a.Line().empty());      // the server closed the pipe
    // And the name is free again.
    eq::IpcServer again(&state);
    again.SetEndpoint(name);
    CHECK(again.Start());
    again.Stop();
}

void TestALineWithoutEndIsCutOff() {
    g_test = "line limit";
    eq::EqState state;
    eq::IpcServer server(&state);
    const std::string name = Name();
    server.SetEndpoint(name);
    CHECK(server.Start());
    Client c(name);
    std::string junk(1 << 20, 'x');
    bool sent = true;
    std::string reply;
    std::thread reader([&] { reply = c.Line(); });
    for (size_t i = 0; sent && i <= eq::IpcServer::kMaxLineBytes / junk.size() + 1; ++i)
        sent = c.Send(junk);
    reader.join();
    CHECK(Has(reply, "too long"));
    server.Stop();
}

void TestAReconnectingClientIsServed() {
    g_test = "reconnect";
    eq::EqState state;
    eq::IpcServer server(&state);
    const std::string name = Name();
    server.SetEndpoint(name);
    CHECK(server.Start());
    for (int i = 0; i < 20; ++i) {
        Client c(name);
        CHECK(c.ok());
        CHECK(Has(c.Ask("{\"cmd\":\"get_state\"}\n"), "\"sample_rate\""));
    }
    server.Stop();
}

}  // namespace

int main() {
    TestRoundTrip();
    TestSeveralClients();
    TestSecondServerOnTheSameNameFails();
    TestStopWithIdleClientsReturns();
    TestALineWithoutEndIsCutOff();
    TestAReconnectingClientIsServed();
    std::printf("%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
