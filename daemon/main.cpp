/*
 * main.cpp  —  eq-daemon entry point
 *
 * Usage:
 *   eq-daemon [--no-audio] [--ipc ENDPOINT] [--preset FILE] [--log FILE] [--detach]
 *             [--source NAME] [--source-input] [--sink NAME] [--latency-ms N]
 *             [--wait-for-devices]
 *   eq-daemon --list-devices
 *
 *   --no-audio       Start the IPC server only (no audio device is touched).
 *   --ipc ENDPOINT   Another socket path / pipe name (tests run their own).
 *   --preset FILE    Start with this curve (shared/preset_schema.json, v1 or
 *                    v2: filters, channel gains, preamp, FIR), as if a client
 *                    had sent it; the GUI keeps the last one it applied for
 *                    "Start eq-daemon at sign-in". A file that cannot be read
 *                    or parsed is logged and the daemon starts flat anyway:
 *                    when the Windows default output is the daemon's source,
 *                    a daemon that refused to start would be silence.
 *   --log FILE       Append everything it prints to FILE (started at sign-in
 *                    it has no console to print to).
 *   --detach         Windows: let go of the console window (sign-in start).
 *   Windows (WASAPI) routing, see wasapi_backend.h:
 *   --source NAME    The endpoint to equalise: an output, captured by
 *                    loopback (whatever is played to it). Part of its name;
 *                    default: the default output -- which is refused if the
 *                    sink is the same device.
 *   --source-input   --source is an input (line in, mic) instead.
 *   --sink NAME      The output the processed audio goes to (default: the
 *                    default output).
 *   --latency-ms N   The clock-drift buffer between the two (default 40).
 *   --wait-for-devices  A source or sink that is not there yet is waited for
 *                    (a USB DAC plugged in after sign-in) instead of an error.
 *                    One unplugged after the streams ran is always waited for.
 *   --list-devices   Print the endpoints those names are matched against.
 */
#include "audio_backend.h"
#include "eq_state.h"
#include "ipc_server.h"
#include "PresetFile.h"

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
#include <fstream>
#include <iostream>
#include <sstream>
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
                 "usage: eq-daemon [--no-audio] [--ipc ENDPOINT] [--preset FILE] [--log FILE] [--detach]\n"
                 "                 [--source NAME] [--source-input] [--sink NAME] [--latency-ms N]\n"
                 "                 [--wait-for-devices]\n"
                 "       eq-daemon --list-devices\n";
    return 2;
}

// --preset: the curve a client would have sent, installed through the same
// IpcServer calls as set_filters / set_preamp / set_fir. False, with the
// reason, if the file cannot be read or is not a valid preset; then nothing
// is installed.
static bool LoadPreset(const std::string& path, eq::IpcServer& ipc, std::string& error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) { error = "cannot open " + path; return false; }
    std::ostringstream text;
    text << in.rdbuf();
    DSP::EnginePreset preset;
    if (!DSP::ParsePreset(text.str(), preset, error)) return false;
    if (preset.preampDb < eq::IpcServer::kMinPreampDb || preset.preampDb > eq::IpcServer::kMaxPreampDb) {
        error = "preamp_db outside the daemon's range";
        return false;
    }
    std::vector<eq::Filter> filters;
    for (const auto& f : preset.filters) {
        eq::Filter g;
        g.type = static_cast<eq::FilterKind>(f.type);   // same order: see pipewire_backend.cpp's static_assert
        g.fc = f.fc;
        g.q = f.q;
        g.gain_db = f.gainDb;
        g.enabled = f.enabled;
        g.channels = f.channelMask;
        filters.push_back(g);
    }
    ipc.InstallFilters(filters, preset.channelGainsDb);
    ipc.InstallPreamp(preset.preampDb);
    if (preset.firTaps.empty()) ipc.ClearFir();
    else ipc.InstallFir(preset.firTaps, static_cast<float>(preset.firSampleRate));
    std::cout << "[main] preset " << path << ": " << filters.size() << " filters, preamp "
              << preset.preampDb << " dB";
    if (!preset.firTaps.empty())
        std::cout << ", FIR " << preset.firTaps.size() << " taps at " << preset.firSampleRate << " Hz";
    std::cout << "\n";
    return true;
}

// ── Main ──────────────────────────────────────────────────────────────────────
int main(int argc, char* argv[]) {
    bool no_audio = false, detach = false;
    std::string ipcEndpoint, presetPath, logPath;
    eq::BackendOptions options;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        const bool hasValue = i + 1 < argc;
        if (a == "--no-audio") no_audio = true;
        else if (a == "--ipc" && hasValue) ipcEndpoint = argv[++i];
        else if (a == "--preset" && hasValue) presetPath = argv[++i];
        else if (a == "--log" && hasValue) logPath = argv[++i];
        else if (a == "--detach") detach = true;
        else if (a == "--source" && hasValue) options.source = argv[++i];
        else if (a == "--source-input") options.sourceIsCapture = true;
        else if (a == "--wait-for-devices") options.waitForDevices = true;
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

    if (!logPath.empty()) {
        // Both streams, appended, so a sign-in start leaves a trail.
        if (!std::freopen(logPath.c_str(), "a", stdout) || !std::freopen(logPath.c_str(), "a", stderr)) {
            std::cerr << "eq-daemon: cannot write " << logPath << "\n";
            return 2;
        }
        // Unbuffered: MSVC takes _IOLBF as full buffering, and a daemon that is
        // stopped (killed at sign-out, by the GUI) would lose its last lines.
        std::setvbuf(stdout, nullptr, _IONBF, 0);
        std::setvbuf(stderr, nullptr, _IONBF, 0);
    }
#ifdef BACKEND_WASAPI
    if (detach) ::FreeConsole();
#else
    (void)detach;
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
    if (!presetPath.empty()) {
        std::string error;
        if (!LoadPreset(presetPath, ipc, error))
            std::cerr << "[main] --preset not applied, starting flat: " << error << "\n";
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
