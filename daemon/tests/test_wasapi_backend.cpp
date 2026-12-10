/*
 * test_wasapi_backend.cpp -- eq::WasapiBackend (Windows only).
 *
 * What can be checked without playing or recording anything: how a --source
 * / --sink name picks an endpoint (MatchDevice, on a made-up list), that
 * ListDevices() runs, and that Open() on a name no endpoint has fails cleanly
 * -- it lists the endpoints and stops before activating any of them. No test
 * here opens an audio stream; the live path is LIVE_TEST_PLAN.md's.
 */
#ifndef BACKEND_WASAPI
#define BACKEND_WASAPI
#endif
#include "../wasapi_backend.h"

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <objbase.h>

#include <atomic>
#include <chrono>
#include <cstdio>
#include <string>
#include <thread>
#include <vector>

namespace {
int g_checks = 0, g_failures = 0;
const char* g_test = "";
#define CHECK(c) do { ++g_checks; if (!(c)) { ++g_failures; \
    std::fprintf(stderr, "[FAIL] %s: %s (line %d)\n", g_test, #c, __LINE__); } } while (0)

std::vector<eq::DeviceInfo> Fake() {
    return {
        {L"r1", "Speakers (Realtek(R) Audio)", true, true},
        {L"r2", "Speakers (MAYA44 USB)", true, false},
        {L"r3", "Line 3/4 (MAYA44 USB)", true, false},
        {L"r4", "Speakers", true, false},
        {L"c1", "Line (MAYA44 USB)", false, true},
        {L"c2", "Microphone (UMIK-1)", false, false},
    };
}

void TestMatching() {
    g_test = "match";
    const auto d = Fake();
    std::string err;
    CHECK(eq::MatchDevice(d, "umik", false, &err) == 5);
    CHECK(eq::MatchDevice(d, "realtek", true, &err) == 0);
    CHECK(eq::MatchDevice(d, "", true, &err) == 0);          // default output
    CHECK(eq::MatchDevice(d, "", false, &err) == 4);         // default input
    CHECK(eq::MatchDevice(d, "speakers", true, &err) == 3);  // exact name wins
    err.clear();
    CHECK(eq::MatchDevice(d, "MAYA44", true, &err) == -1);   // two outputs
    CHECK(err.find("several") != std::string::npos && err.find("Line 3/4") != std::string::npos);
    CHECK(eq::MatchDevice(d, "maya44", false, &err) == 4);   // one input
    err.clear();
    CHECK(eq::MatchDevice(d, "umik", true, &err) == -1);     // inputs are not outputs
    CHECK(err.find("no output") != std::string::npos);
    std::vector<eq::DeviceInfo> none{{L"x", "A", true, false}};
    err.clear();
    CHECK(eq::MatchDevice(none, "", true, &err) == -1 && !err.empty());
}

void TestListDevicesRuns() {
    g_test = "list";
    ::CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const auto devices = eq::ListDevices();         // may be empty on a VM; must not throw
    for (const auto& dev : devices) CHECK(!dev.id.empty());
    ::CoUninitialize();
}

void TestOpenOnAMissingDeviceFailsWithoutPlaying() {
    g_test = "open missing";
    eq::EqState state;
    eq::WasapiBackend b(&state);
    eq::BackendOptions o;
    o.source = "no endpoint has this name 7f3a";
    o.sink = "nor this one 7f3a";
    b.Configure(o);
    CHECK(!b.Open());
    CHECK(!state.running.load());
    b.Close();
    b.Close();                                       // twice is fine
}

// L7.5: an endpoint that is not there is waited for (with waitForDevices, as
// at sign-in; after the streams ran, always): Open() keeps trying until
// Close(), instead of returning and leaving a daemon with no audio loop.
void TestAMissingDeviceIsWaitedFor_UntilClose() {
    g_test = "wait for devices";
    eq::EqState state;
    eq::WasapiBackend b(&state);
    eq::BackendOptions o;
    o.source = "no endpoint has this name 7f3a";
    o.sink = "nor this one 7f3a";
    o.waitForDevices = true;
    b.Configure(o);
    std::atomic<bool> returned{false};
    std::thread t([&] { b.Open(); returned.store(true); });
    std::this_thread::sleep_for(std::chrono::milliseconds(1500));   // past one retry
    CHECK(!returned.load());
    CHECK(!state.running.load());
    b.Close();
    t.join();
    CHECK(returned.load());
}

void TestAnAmbiguousNameIsNeverWaitedFor() {
    g_test = "ambiguous";
    std::vector<eq::DeviceInfo> devs = {
        {L"a", "Speakers (DAC one)", true, false}, {L"b", "Speakers (DAC two)", true, false}};
    std::string err;
    bool missing = true;
    CHECK(eq::MatchDevice(devs, "Speakers", true, &err, &missing) < 0);
    CHECK(!missing);
    CHECK(eq::MatchDevice(devs, "iBasso", true, &err, &missing) < 0);
    CHECK(missing);
    CHECK(eq::MatchDevice(devs, "DAC two", true, &err, &missing) == 1);
    CHECK(!missing);
}

void TestCloseWithoutOpen() {
    g_test = "close without open";
    eq::EqState state;
    eq::WasapiBackend b(&state);
    b.Close();
    CHECK(std::string(b.Name()) == "WASAPI");
}
}  // namespace

int main() {
    TestMatching();
    TestListDevicesRuns();
    TestOpenOnAMissingDeviceFailsWithoutPlaying();
    TestAMissingDeviceIsWaitedFor_UntilClose();
    TestAnAmbiguousNameIsNeverWaitedFor();
    TestCloseWithoutOpen();
    std::printf("%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
