#pragma once
/*
 * pipewire_backend.h  —  PipeWire audio backend for eq-daemon (Linux)
 *
 * Registers a "filter" node in the PipeWire graph. All audio routed through
 * the node is processed by the DSP::EqPipeline chain (FIR then IIR) and
 * forwarded to the default hardware sink.
 *
 * Threading (three threads, and the split matters):
 *
 *   RT thread      — OnProcess(). Does interleave / preamp / EqPipeline::Process
 *                    / clamp / deinterleave and nothing else. Never allocates,
 *                    never locks, never calls a DSP configuration method.
 *
 *   Control thread — ControlLoop(). Owns every non-RT DSP call:
 *                    EqPipeline::Prepare / SetBandsPeaking / SetImpulseResponse.
 *                    Wakes on EqState::WaitForUpdate(). This thread exists
 *                    because those calls run transcendental math and a full
 *                    FFT; OnProcess() used to make them inline, which meant a
 *                    heap allocation and an FFT inside the audio callback on
 *                    every set_fir command.
 *
 *   PipeWire main  — Open()/Close()/OnParamChanged(). OnParamChanged only
 *                    records the new format and hands the actual re-Prepare()
 *                    to the control thread, so reconfiguration always happens
 *                    on exactly one thread.
 *
 * Prepare() reallocates the buffers Process() reads, so it is the one
 * configuration call that cannot simply run concurrently with the RT thread.
 * BeginReconfigure()/EndReconfigure() fence it off; see the .cpp for the
 * handshake and why it is correct.
 *
 * BUILD AND RUN HISTORY
 *
 * For a long time no machine that touched this repo had libpipewire-0.3 dev
 * headers, so this file was reviewed against the PipeWire API but never
 * compiled. That review fixed both event-callback signatures and a mix-up
 * between pw_filter_get_dsp_buffer() and the pw_filter_dequeue_buffer() API.
 *
 * The first real compile (Ubuntu 24.04, PipeWire 1.0.5, GCC 13, in the
 * eq-linux test VM -- see vm/README.md) still failed, on three things a
 * reading had missed:
 *   - `struct spa_pod` was forward-declared *inside* namespace eq, which
 *     declares a new type eq::spa_pod, so OnParamChanged's signature matched
 *     nothing PipeWire declares;
 *   - designated initializers for pw_filter_events out of declaration order
 *     (an error in C++; and C++17 has no designated initializers at all);
 *   - spa_format_audio_raw_build() takes a non-const info in 1.0.x.
 *
 * Its first run then showed the daemon never learned the graph's sample
 * rate: the DSP ports' format carries none, so OnParamChanged() never fired
 * with one, and the curve stayed designed for 48 kHz on any graph (0.9 dB of
 * error at 44.1 kHz). OnProcess() now reads position->clock.rate instead,
 * and the control thread redesigns the bands after re-preparing.
 *
 * And it crashed on the way out (SIGSEGV, about every second run).
 * Close() runs pw_main_loop_quit() on the main thread, which executes code
 * inside the SPA loop plugin; the loop thread could wake on that quit, tear
 * down and pw_deinit() -- unloading the plugin -- before the main thread had
 * returned through it. Close() and TearDown() now share m_lifecycleMutex.
 *
 * LIVE_TEST_PLAN.md L5.3/L5.4 are the regression test: bypass bit-exact, and
 * the IIR, preamp, FIR and rate-change paths within 0.05 dB of CurveGen's
 * model in a live graph. Proven on PipeWire 1.0.5 only.
 */
#include "audio_backend.h"

#include <atomic>
#include <cstdint>
#include <mutex>
#include <thread>

// Forward-declare PipeWire types so the header stays lean. These must stay at
// global scope: declared inside `namespace eq` they would name new types
// (`eq::spa_pod`), and the callback signatures below would then match nothing
// PipeWire declares -- which is how this file first failed to compile.
struct pw_main_loop;
struct pw_filter;
struct pw_stream;
struct spa_io_position;
struct spa_pod;

namespace eq {

class PipeWireBackend final : public AudioBackend {
public:
    explicit PipeWireBackend(EqState* state);
    ~PipeWireBackend() override;

    bool       Open()  override;
    void       Close() override;
    const char* Name() const override { return "PipeWire"; }

private:
    // PipeWire opaque handles
    pw_main_loop* m_loop   = nullptr;   // written under m_lifecycleMutex
    pw_filter*    m_filter = nullptr;

    // Serialises Close() (main thread) against Open()'s teardown (loop
    // thread). Close() calls pw_main_loop_quit(), which executes code inside
    // the SPA loop plugin on the caller's thread; teardown ends in
    // pw_deinit(), which unloads that plugin. See Close().
    std::mutex m_lifecycleMutex;
    void TearDown();

    // Audio ports (stereo in + out)
    void* m_in_L  = nullptr;
    void* m_in_R  = nullptr;
    void* m_out_L = nullptr;
    void* m_out_R = nullptr;

    // DSP state. Configured by the control thread, read by the RT thread.
    struct EqCore;
    EqCore* m_eq = nullptr;

    // ── Control thread ────────────────────────────────────────────────────
    std::thread       m_controlThread;
    std::atomic<bool> m_controlRunning{false};

    void ControlLoop();
    void StartControlThread();
    void StopControlThread();

    // ── RT <-> reconfiguration handshake ──────────────────────────────────
    // m_reconfigPending: a non-RT thread wants exclusive access to the DSP
    //                    objects (it is about to reallocate them).
    // m_rtInProcess:     the RT thread is inside the DSP section of OnProcess.
    // Both are seq_cst; see BeginReconfigure() for why that ordering is what
    // makes the handshake correct rather than merely likely to work.
    std::atomic<bool> m_reconfigPending{false};
    std::atomic<bool> m_rtInProcess{false};

    void BeginReconfigure();
    void EndReconfigure();

    // ── Pending rate change ───────────────────────────────────────────────
    // Published by OnProcess() from position->clock.rate (the graph rate),
    // consumed by ControlLoop(). Atomics only: the RT side may not lock, so it
    // does not wake the control thread either -- ControlLoop()'s 200 ms wait
    // backstop picks the change up. m_pendingRate starts at the rate Open()
    // prepares for, so a graph already running at 48 kHz causes no re-Prepare.
    std::atomic<bool>     m_formatChanged{false};
    std::atomic<uint32_t> m_pendingRate{48000};

    // PipeWire event callbacks (static -> instance dispatch).
    // Signatures must match struct pw_filter_events exactly; see the warning
    // at the top of this header.
    static void OnProcess(void* userdata, struct spa_io_position* position);
    static void OnParamChanged(void* userdata, void* port_data, uint32_t id,
                               const struct spa_pod* param);
};

} // namespace eq
