/*
 * main.cpp  —  eq-daemon entry point
 *
 * Usage:
 *   eq-daemon [--no-audio] [--ipc ENDPOINT]
 *             [--source NAME] [--source-input] [--sink NAME] [--latency-ms N]
 *   eq-daemon --list-devices
 *
 *   --no-audio       Start the IPC server only (no audio device is touched).
 *   --ipc ENDPOINT   Another socket path / pipe name (tests run their own).
 *   Windows (WASAPI) routing, see wasapi_backend.h:
 *   --source NAME    The endpoint to equalise: an output, captured by
 *                    loopback (whatever is played to it). Part of its name;
 *                    default: the default output -- which is refused if the
 *                    sink is the same device.
 *   --source-input   --source is an input (line in, mic) instead.
 *   --sink NAME      The output the processed audio goes to (default: the
 *                    default output).
 *   --latency-ms N   The clock-drift buffer between the two (default 40).
 *   --list-devices   Print the endpoints those names are matched against.
 */
#include "audio_backend.h"
#include "eq_state.h"
#include "ipc_server.h"

#ifdef BACKEND_WASAPI
#  include "wasapi_backend.h"
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <windows.h>
#  include <objbase.h>
#endif

#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>
#include <thread>

// ── Signal handling ───────────────────────────────────────────────────────────
static volatile sig_atomic_t g_quit = 0;
static void OnSignal(int) { g_quit = 1; }

#ifdef BACKEND_WASAPI
// Ctrl+C, closing the console window, logoff and shutdown all end up here,
// so the streams are stopped rather than cut off.
static BOOL WINAPI OnConsoleEvent(DWORD) {
    g_quit = 1;
    return TRUE;
}

static int ListDevicesAndExit() {
    ::CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const auto devices = eq::ListDevices();
    for (int render = 1; render >= 0; --render) {
        std::cout << (render ? "Outputs (--sink, or --source to equalise what plays to it):\n"
                             : "Inputs (--source NAME --source-input):\n");
        for (const auto& d : devices)
            if (d.render == (render == 1))
                std::cout << "  " << (d.isDefault ? "* " : "  ") << d.name << "\n";
    }
    std::cout << "(* = Windows default)\n";
    ::CoUninitialize();
    return 0;
}
#endif

static int Usage(const char* bad) {
    std::cerr << "eq-daemon: unknown or incomplete option " << bad << "\n"
                 "usage: eq-daemon [--no-audio] [--ipc ENDPOINT] [--source NAME] [--source-input]\n"
                 "                 [--sink NAME] [--latency-ms N] | --list-devices\n";
    return 2;
}

// ── Main ──────────────────────────────────────────────────────────────────────
int main(int argc, char* argv[]) {
    bool no_audio = false;
    std::string ipcEndpoint;
    eq::BackendOptions options;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        const bool hasValue = i + 1 < argc;
        if (a == "--no-audio") no_audio = true;
        else if (a == "--ipc" && hasValue) ipcEndpoint = argv[++i];
        else if (a == "--source" && hasValue) options.source = argv[++i];
        else if (a == "--source-input") options.sourceIsCapture = true;
        else if (a == "--sink" && hasValue) options.sink = argv[++i];
        else if (a == "--latency-ms" && hasValue) {
            const long ms = std::strtol(argv[++i], nullptr, 10);
            if (ms < 5 || ms > 2000) {
                std::cerr << "eq-daemon: --latency-ms must be 5..2000\n";
                return 2;
            }
            options.latencyMs = static_cast<uint32_t>(ms);
        }
#ifdef BACKEND_WASAPI
        else if (a == "--list-devices") return ListDevicesAndExit();
#endif
        else return Usage(argv[i]);
    }

    std::signal(SIGINT,  OnSignal);
    std::signal(SIGTERM, OnSignal);
#ifdef BACKEND_WASAPI
    ::SetConsoleCtrlHandler(OnConsoleEvent, TRUE);
#endif

    std::cout << "eq-daemon v1.0 starting\n";

    // Shared state (owned here, borrowed by IPC + audio backend).
    eq::EqState state;

    // ── IPC server ─────────────────────────────────────────────────────────
    eq::IpcServer ipc(&state);
    if (!ipcEndpoint.empty()) ipc.SetEndpoint(ipcEndpoint);
    if (!ipc.Start()) {
        std::cerr << "Failed to start IPC server — aborting.\n";
        return 1;
    }

    int rc = 0;
    // ── Audio backend ──────────────────────────────────────────────────────
    if (!no_audio) {
        auto backend = eq::CreateAudioBackend(&state);
        backend->Configure(options);
        std::cout << "Audio backend: " << backend->Name() << "\n";

        // Open() blocks (PipeWire main loop, WASAPI stream loop) so run it on a thread.
        std::thread audio_thread([&]() {
            if (!backend->Open()) {
                std::cerr << "[Audio] Backend failed to open.\n";
                rc = 1;
                g_quit = 1;
            }
        });

        // Wait for quit signal.
        while (!g_quit)
            std::this_thread::sleep_for(std::chrono::milliseconds(100));

        backend->Close();
        if (audio_thread.joinable()) audio_thread.join();
    } else {
        std::cout << "[main] Running in --no-audio mode (IPC only).\n";
        while (!g_quit)
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }

    ipc.Stop();
    std::cout << "eq-daemon stopped.\n";
    return rc;
}
