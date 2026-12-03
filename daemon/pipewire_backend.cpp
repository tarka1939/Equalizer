/*
 * pipewire_backend.cpp  —  PipeWire audio backend (Linux)
 *
 * Implements a PipeWire "filter" node that:
 *   1. Receives PCM audio from the graph (any application's output).
 *   2. Applies the FIR + biquad EQ chain (DSP::EqPipeline): either the
 *      10-band set_bands curve or a set_filters list of PK/LSC/HSC/LP/HP/BP/NO/AP filters.
 *   3. Passes the processed audio back out to the hardware sink.
 *
 * See pipewire_backend.h for the three-thread split; the short version is
 * that OnProcess() does audio and nothing else, and ControlLoop() owns every
 * DSP call that allocates or runs an FFT.
 *
 * Build requirements:
 *   pkg-config --cflags --libs libpipewire-0.3
 */
#ifdef BACKEND_PIPEWIRE

#include "pipewire_backend.h"
#include "eq_state.h"
#include "EqPipeline.h"  // from DSP/

#include <pipewire/pipewire.h>
#include <spa/param/audio/format-utils.h>
#include <spa/pod/builder.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace eq {

// FIR engine's internal analysis block size (see DSP::PartitionedConvolver::Prepare) --
// independent of PipeWire's own callback block size, which PartitionedConvolver absorbs
// regardless (DSP/PartitionedConvolver.h). maxImpulseLength is deliberately the *same*
// constant as eq::EqState::kMaxFirTaps (daemon/eq_state.h), not a separately
// chosen number that happens to match: that is the largest impulse response
// the IPC layer will ever hand this engine (see ipc_server.cpp's set_fir
// handler), so reusing the same symbol keeps the two in sync by construction
// rather than by two magic numbers staying accidentally equal.
static constexpr uint32_t kFirBlockSize = 256;
static constexpr uint32_t kFirMaxImpulseLength = EqState::kMaxFirTaps;

// This filter exposes exactly two mono DSP ports in each direction (FL/FR),
// so the interleaved buffer it builds is always stereo. Previously Prepare()
// was called with the channel count parsed out of the negotiated format while
// Process() was hardcoded to 2: whenever those disagreed,
// PartitionedConvolver::Process()'s `channels != m_channels` guard fired and the FIR
// stage silently did nothing at all. One constant now drives both. The sample
// rate comes from the graph clock in OnProcess(); see the note there.
static constexpr uint32_t kFilterChannels = 2;

// eq_state.h spells the set_filters limit out so it needs no DSP header;
// it must be the engine's own.
static_assert(kMaxFilters == DSP::FilterBank::kMaxFilters,
              "eq::kMaxFilters must equal DSP::FilterBank::kMaxFilters");
static_assert(kMaxChannelGains == DSP::FilterBank::kMaxChannelGains
           && kMaxChannelGainDb == DSP::FilterBank::kMaxChannelGainDb
           && kAllChannels == DSP::kAllChannels,
              "eq_state.h's channel limits must equal DSP::FilterBank's");

// FilterKind is cast straight to DSP::FilterType below.
static_assert(static_cast<int>(FilterKind::PK) == static_cast<int>(DSP::FilterType::Peaking)
           && static_cast<int>(FilterKind::LSC) == static_cast<int>(DSP::FilterType::LowShelf)
           && static_cast<int>(FilterKind::HSC) == static_cast<int>(DSP::FilterType::HighShelf)
           && static_cast<int>(FilterKind::LP) == static_cast<int>(DSP::FilterType::LowPass)
           && static_cast<int>(FilterKind::HP) == static_cast<int>(DSP::FilterType::HighPass)
           && static_cast<int>(FilterKind::BP) == static_cast<int>(DSP::FilterType::BandPass)
           && static_cast<int>(FilterKind::NO) == static_cast<int>(DSP::FilterType::Notch)
           && static_cast<int>(FilterKind::AP) == static_cast<int>(DSP::FilterType::AllPass),
              "eq::FilterKind must list DSP::FilterType's types in its order");

// Upper bound on frames per callback that the interleave buffer is sized for.
// The buffer is allocated once (non-RT) at this size and the RT path clamps
// to it, replacing a fixed `static float interleaved[8192*2]` that was
// indexed with an unchecked frame count straight out of the buffer's chunk
// size -- i.e. an out-of-bounds write for any larger quantum.
static constexpr uint32_t kMaxFramesPerCallback = 16384;

// ── Internal DSP state ───────────────────────────────────────────────────────
struct PipeWireBackend::EqCore {
    DSP::EqPipeline eq;
    std::array<float, kBandCount> gains{};
    float sample_rate = 48000.f;
    uint32_t channels = kFilterChannels;

    // Interleave scratch, allocated once by the control thread.
    std::vector<float> interleaved;

    // Last impulse response the control thread installed. EqPipeline::Prepare()
    // resets FIR to inactive (PartitionedConvolver has to reallocate its FFT buffers, so
    // the installed taps cannot survive), and the IIR curve does survive -- so
    // after a format change only the FIR needs replaying, and this is where it
    // is kept to replay it from.
    std::vector<float> lastIr;
    // The rate those taps were designed for (0 = not stated). They are
    // replayed only at that rate: taps carry none, so at another rate they
    // would be a different filter (frequencies scaled by new/old).
    float lastIrRate = 0.f;
};

// ── Port descriptors ──────────────────────────────────────────────────────────
// Zero-initialised, then filled: designated initializers are not C++17, and
// GCC's extension still wants every member named (flags, position).
static const struct spa_audio_info_raw s_audioInfo = [] {
    struct spa_audio_info_raw i{};
    i.format   = SPA_AUDIO_FORMAT_F32P;   // planar float
    i.rate     = 48000;
    i.channels = kFilterChannels;
    return i;
}();

// ── Constructor / Destructor ──────────────────────────────────────────────────
PipeWireBackend::PipeWireBackend(EqState* state)
    : AudioBackend(state), m_eq(new EqCore{})
{}

PipeWireBackend::~PipeWireBackend() {
    // Close() only asks the main loop to quit; Open() is what tears the
    // PipeWire objects down, after pw_main_loop_run() has actually returned.
    // If Open() was never called (or failed before run()), clean up here.
    StopControlThread();
    if (m_filter) { pw_filter_destroy(m_filter); m_filter = nullptr; }
    if (m_loop)   { pw_main_loop_destroy(m_loop); m_loop = nullptr; }
    delete m_eq;
}

// ── Reconfiguration handshake ────────────────────────────────────────────────
//
// EqPipeline::Prepare() frees and reallocates every buffer OnProcess() reads.
// Running it concurrently with the RT callback is a use-after-free, so the RT
// thread has to be fenced off first -- without ever blocking it.
//
// Correctness (Dekker's algorithm): all four operations below are seq_cst, so
// they take a single total order. The RT thread stores m_rtInProcess=true and
// then loads m_reconfigPending; this thread stores m_reconfigPending=true and
// then loads m_rtInProcess. In any interleaving at least one of the two loads
// must observe the other's store -- both loads returning "clear" would require
// both stores to come after both loads in the total order, which is
// impossible. So either the RT thread sees the pending flag and bails out to
// passthrough for that block, or this thread sees rtInProcess and waits. Both
// happening at once is fine (the RT thread bails, then clears rtInProcess, and
// the wait below ends). Only the non-RT side ever spins.
void PipeWireBackend::BeginReconfigure() {
    m_reconfigPending.store(true);
    while (m_rtInProcess.load())
        std::this_thread::yield();
}

void PipeWireBackend::EndReconfigure() {
    m_reconfigPending.store(false);
}

// ── Control thread ───────────────────────────────────────────────────────────
void PipeWireBackend::StartControlThread() {
    if (m_controlRunning.exchange(true))
        return;
    m_controlThread = std::thread(&PipeWireBackend::ControlLoop, this);
}

void PipeWireBackend::StopControlThread() {
    m_controlRunning.store(false);
    // Wake it unconditionally: Close() may already have cleared the flag
    // without joining, in which case the thread is sitting in WaitForUpdate()
    // and would otherwise take up to its full timeout to notice.
    if (m_state) m_state->WakeWaiters();
    if (m_controlThread.joinable()) m_controlThread.join();
}

static std::array<float, kBandCount> CentreFrequencies() {
    std::array<float, kBandCount> centres{};
    for (int i = 0; i < kBandCount; ++i)
        centres[i] = kDefaultCentreHz[i];
    return centres;
}

void PipeWireBackend::ControlLoop() {
    // Everything in this loop is non-RT: it may allocate, lock, and run FFTs.
    std::vector<float> irBuf(EqState::kMaxFirTaps, 0.0f);   // heap: 256 KB at the limit
    std::array<Filter, kMaxFilters> filterBuf{};

    while (m_controlRunning.load()) {
        // 1. Format change (published by OnParamChanged). Handled here rather
        //    than in the callback itself so that all reconfiguration -- the
        //    one thing that must not race the RT thread -- happens on a
        //    single thread and behind a single handshake.
        if (m_formatChanged.exchange(false)) {
            const float sr = static_cast<float>(m_pendingRate.load());
            float firDroppedRate = 0.f;

            BeginReconfigure();
            const bool ok = m_eq->eq.Prepare(sr, kFilterChannels,
                                             kFirBlockSize, kFirMaxImpulseLength);
            if (ok) {
                m_eq->interleaved.assign(
                    static_cast<size_t>(kMaxFramesPerCallback) * kFilterChannels, 0.0f);

                // Prepare() redesigns the IIR curve (bands or filter list)
                // for the new rate by itself: DSP::FilterBank keeps the
                // specs. Before it did, the biquads kept the old rate's
                // coefficients -- a 48 kHz design run at 44.1 kHz lands
                // every band 8.8% low (F9) -- and this had to re-send them.

                // Prepare() preserves the IIR curve but drops the FIR (see
                // EqPipeline::Prepare's contract), so replay the taps. Done
                // inside the fence: doing it after EndReconfigure() would
                // leave a window where the RT thread runs IIR-only audio
                // despite a FIR being configured. SetImpulseResponse() does
                // not allocate (PartitionedConvolver::Prepare preallocates its padding
                // scratch), so this doesn't lengthen the fence meaningfully.
                //
                // Not when the graph moved to another rate than the one the
                // taps were designed for: then the FIR stays cleared (what
                // Prepare() left) and get_state reports it dropped.
                if (!m_eq->lastIr.empty()) {
                    if (EqState::FirRateConflicts(m_eq->lastIrRate, sr)) {
                        firDroppedRate = m_eq->lastIrRate;
                        m_eq->lastIr.clear();
                        m_eq->lastIrRate = 0.f;
                    } else {
                        m_eq->eq.SetImpulseResponse(
                            m_eq->lastIr.data(), static_cast<uint32_t>(m_eq->lastIr.size()));
                    }
                }
            }
            EndReconfigure();

            if (ok && firDroppedRate > 0.f) {
                m_state->NoteFirDropped(firDroppedRate);
                std::cerr << "[PipeWire] FIR dropped: designed for " << firDroppedRate
                          << " Hz, graph now runs at " << sr
                          << " Hz (send it again, designed for the new rate)\n";
            }

            if (!ok) {
                std::cerr << "[PipeWire] EqPipeline::Prepare failed for "
                          << sr << " Hz -- audio will pass through unfiltered\n";
            } else {
                m_eq->sample_rate = sr;
                m_eq->channels    = kFilterChannels;
                m_state->sample_rate.store(sr);
                m_state->channels.store(kFilterChannels);
                std::cout << "[PipeWire] Rate applied: " << sr << " Hz, "
                          << kFilterChannels << "ch" << std::endl;
            }
        }

        // 2. The curve: 10 band gains (set_bands) or a filter list
        //    (set_filters); EqState hands over whichever came last. Both
        //    publish through FilterBank's atomic table swap, so they are
        //    safe to run while OnProcess() is mid-block -- no handshake
        //    needed, unlike Prepare() above.
        std::array<float, kBandCount> newGains{};
        if (m_state->ConsumePending(newGains)) {
            m_eq->eq.SetBandsPeaking(CentreFrequencies(), newGains, 1.0f);
            m_eq->gains = newGains;
        }
        uint32_t filterCount = 0;
        std::array<float, kMaxChannelGains> channelGains{};
        uint32_t channelGainCount = 0;
        if (m_state->ConsumePendingFilters(filterBuf, filterCount, channelGains, channelGainCount)) {
            std::array<DSP::FilterSpec, kMaxFilters> specs{};
            for (uint32_t i = 0; i < filterCount; ++i) {
                specs[i].type    = static_cast<DSP::FilterType>(filterBuf[i].type);
                specs[i].fc      = filterBuf[i].fc;
                specs[i].q       = filterBuf[i].q;
                specs[i].gainDb  = filterBuf[i].gain_db;
                specs[i].enabled = filterBuf[i].enabled;
                specs[i].channelMask = filterBuf[i].channels;
            }
            if (!m_eq->eq.SetFilters(specs.data(), filterCount,
                                     channelGains.data(), channelGainCount)) {
                std::cerr << "[PipeWire] Rejected filter list ("
                          << filterCount << " filters)\n";
            }
        }

        // 3. FIR impulse response. Same story: PartitionedConvolver publishes the new
        //    spectrum through its own atomic slot swap. This is the call that
        //    used to run inside the audio callback, FFT and all.
        uint32_t irLen = 0;
        float irRate = 0.f;
        if (m_state->ConsumePendingIr(irBuf, irLen, irRate)) {
            if (irLen > 0 && EqState::FirRateConflicts(irRate, m_eq->sample_rate)) {
                // Sent for a rate the graph has already left (set_fir records
                // the rate it saw; a format change came in between). It
                // replaces whatever FIR was running, so that goes too.
                m_eq->eq.ClearImpulseResponse();
                m_eq->lastIr.clear();
                m_eq->lastIrRate = 0.f;
                m_state->NoteFirDropped(irRate);
                std::cerr << "[PipeWire] FIR dropped: designed for " << irRate
                          << " Hz, graph runs at " << m_eq->sample_rate << " Hz\n";
            } else if (irLen > 0) {
                if (m_eq->eq.SetImpulseResponse(irBuf.data(), irLen)) {
                    m_eq->lastIr.assign(irBuf.begin(), irBuf.begin() + irLen);
                    m_eq->lastIrRate = irRate;
                    m_state->NoteFirInstalled(irLen, irRate > 0.f ? irRate : m_eq->sample_rate);
                } else {
                    std::cerr << "[PipeWire] Rejected FIR impulse response ("
                              << irLen << " taps)\n";
                }
            } else {
                m_eq->eq.ClearImpulseResponse();
                m_eq->lastIr.clear();
                m_eq->lastIrRate = 0.f;
            }
        }

        // Block until the IPC thread publishes something (or we're stopping).
        // The timeout is a backstop, not the normal path.
        m_state->WaitForUpdate(200);
    }
}

// ── Open ──────────────────────────────────────────────────────────────────────
bool PipeWireBackend::Open() {
    pw_init(nullptr, nullptr);

    {
        pw_main_loop* loop = pw_main_loop_new(nullptr);
        std::lock_guard<std::mutex> lock(m_lifecycleMutex);
        m_loop = loop;
    }
    if (!m_loop) {
        std::cerr << "[PipeWire] pw_main_loop_new failed\n";
        TearDown();
        return false;
    }

    // Filter events. Assigned field by field rather than with designated
    // initializers: C++ requires those in declaration order (param_changed
    // comes before process in pw_filter_events), and C++17 doesn't have them.
    static const pw_filter_events filter_events = [] {
        pw_filter_events e{};
        e.version       = PW_VERSION_FILTER_EVENTS;
        e.param_changed = OnParamChanged;
        e.process       = OnProcess;
        return e;
    }();

    m_filter = pw_filter_new_simple(
        pw_main_loop_get_loop(m_loop),
        "eq-daemon",
        pw_properties_new(
            PW_KEY_MEDIA_TYPE,     "Audio",
            PW_KEY_MEDIA_CATEGORY, "Filter",
            PW_KEY_MEDIA_ROLE,     "DSP",
            nullptr),
        &filter_events,
        this);

    if (!m_filter) {
        std::cerr << "[PipeWire] pw_filter_new_simple failed\n";
        TearDown();
        return false;
    }

    // Add stereo ports
    auto make_port = [&](const char* name, uint32_t channel, bool is_output) -> void* {
        (void)channel;
        return pw_filter_add_port(
            m_filter,
            is_output ? PW_DIRECTION_OUTPUT : PW_DIRECTION_INPUT,
            PW_FILTER_PORT_FLAG_MAP_BUFFERS,
            0, // port data size (no extra per-port data)
            pw_properties_new(
                PW_KEY_FORMAT_DSP, "32 bit float mono audio",
                PW_KEY_AUDIO_CHANNEL, name,
                nullptr),
            nullptr, 0);
    };

    m_in_L  = make_port("FL", 0, false);
    m_in_R  = make_port("FR", 1, false);
    m_out_L = make_port("FL", 0, true);
    m_out_R = make_port("FR", 1, true);

    if (!m_in_L || !m_in_R || !m_out_L || !m_out_R) {
        std::cerr << "[PipeWire] Failed to add audio ports\n";
        TearDown();
        return false;
    }

    // Prepare the DSP chain (default flat curve, FIR inactive) before any
    // callback can fire. This is on the caller's thread, pre-run(), so the
    // reconfiguration handshake isn't needed yet.
    if (!m_eq->eq.Prepare(48000.f, kFilterChannels, kFirBlockSize, kFirMaxImpulseLength)) {
        std::cerr << "[PipeWire] EqPipeline::Prepare failed\n";
        TearDown();
        return false;
    }
    m_eq->interleaved.assign(
        static_cast<size_t>(kMaxFramesPerCallback) * kFilterChannels, 0.0f);
    m_eq->gains.fill(0.f);
    m_eq->sample_rate = 48000.f;
    m_eq->channels    = kFilterChannels;

    StartControlThread();

    // Connect and run
    uint8_t          buffer[1024];
    struct spa_pod_builder b = SPA_POD_BUILDER_INIT(buffer, sizeof(buffer));
    const struct spa_pod* params[1];
    // PipeWire 1.0's spa_format_audio_raw_build() takes a non-const info
    // (later releases made it const), so hand it a copy.
    struct spa_audio_info_raw info = s_audioInfo;
    params[0] = spa_format_audio_raw_build(&b, SPA_PARAM_EnumFormat, &info);

    if (pw_filter_connect(m_filter, PW_FILTER_FLAG_RT_PROCESS, params, 1) < 0) {
        std::cerr << "[PipeWire] pw_filter_connect failed\n";
        TearDown();
        return false;
    }

    std::cout << "[PipeWire] Filter connected — running main loop\n";
    if (m_state) m_state->running.store(true);   // get_state "running"
    pw_main_loop_run(m_loop);  // blocks until Close() calls pw_main_loop_quit
    if (m_state) m_state->running.store(false);

    // Teardown happens *here*, on the thread that ran the loop, only after
    // run() has returned. Close() used to destroy the filter and loop
    // directly from the caller's thread while this call was still executing.
    TearDown();
    return true;
}

// Everything Open() created, in reverse, ending in pw_deinit(). Every exit
// path of Open() after pw_init() comes through here. The filter and loop are
// destroyed under the lifecycle lock, so a concurrent Close() has either
// finished with the loop before it is destroyed, or sees m_loop == nullptr
// and leaves it alone.
void PipeWireBackend::TearDown() {
    StopControlThread();
    std::lock_guard<std::mutex> lock(m_lifecycleMutex);
    if (m_filter) { pw_filter_destroy(m_filter); m_filter = nullptr; }
    if (m_loop)   { pw_main_loop_destroy(m_loop); m_loop = nullptr; }
    pw_deinit();
}

void PipeWireBackend::Close() {
    // Ask the loop to return; do NOT destroy anything here. pw_main_loop_quit
    // is asynchronous, and Open() is still inside pw_main_loop_run() on
    // another thread (main.cpp runs Open() on a dedicated thread and calls
    // Close() from main). Destroying the filter/loop from here raced that.
    m_controlRunning.store(false);
    if (m_state) m_state->WakeWaiters();

    // Even asking is not free: pw_main_loop_quit() queues the quit through the
    // SPA loop plugin and runs that plugin's code on *this* thread. Without
    // the lock, the loop thread could wake on this very quit, tear down and
    // pw_deinit() -- unloading the plugin -- while this thread was still
    // returning through it. That was a SIGSEGV at shutdown in about half the
    // runs in the eq-linux VM (core: main thread in unmapped code, loop
    // thread already gone). TearDown() takes the same lock.
    std::lock_guard<std::mutex> lock(m_lifecycleMutex);
    if (m_loop) pw_main_loop_quit(m_loop);
}

// ── RT callback ───────────────────────────────────────────────────────────────
//
// Signature note: pw_filter_events::process is
//     void (*process)(void *data, struct spa_io_position *position)
// and the frame count for the cycle comes from position->clock.duration.
// This used to be declared as `void OnProcess(void*)` and assigned straight
// into the events struct, which is a function-pointer type mismatch -- see the
// warning at the top of pipewire_backend.h.
//
// Buffer access note: for a MAP_BUFFERS DSP port,
//     void *pw_filter_get_dsp_buffer(void *port_data, uint32_t n_samples)
// returns the sample array itself. The previous code cast that return value to
// `struct pw_buffer *` and dereferenced `->buffer->datas[0]`, mixing it with
// the pw_filter_dequeue_buffer() API, which returns a different type entirely.
void PipeWireBackend::OnProcess(void* userdata, struct spa_io_position* position) {
    auto* self = static_cast<PipeWireBackend*>(userdata);
    EqCore* core = self->m_eq;
    EqState* state = self->m_state;

    if (!position) return;

    // Clamp to the capacity the control thread allocated for the interleave
    // buffer. The old code took an unchecked frame count and indexed a fixed
    // `static float interleaved[8192*2]` with it.
    // The graph rate. A pw_filter's DSP ports negotiate PipeWire's DSP format,
    // which carries no rate at all -- they simply run at whatever rate the
    // graph's driver runs -- so OnParamChanged() never learns it, and the
    // daemon used to stay designed for 48 kHz whatever the graph did. The
    // clock is the authoritative source. Publishing is two atomic stores; the
    // control thread does the re-Prepare. Checked before the bypass branch so
    // a change made while bypassed is not missed.
    const uint32_t graphRate = position->clock.rate.denom;   // clock.rate = 1/rate
    if (graphRate != 0 &&
        graphRate != self->m_pendingRate.load(std::memory_order_relaxed)) {
        self->m_pendingRate.store(graphRate);
        self->m_formatChanged.store(true);
    }

    uint64_t requested = position->clock.duration;
    if (requested == 0) return;
    const uint32_t frames = static_cast<uint32_t>(
        std::min<uint64_t>(requested, kMaxFramesPerCallback));

    auto* inL  = static_cast<const float*>(pw_filter_get_dsp_buffer(self->m_in_L,  frames));
    auto* inR  = static_cast<const float*>(pw_filter_get_dsp_buffer(self->m_in_R,  frames));
    auto* outL = static_cast<float*>(pw_filter_get_dsp_buffer(self->m_out_L, frames));
    auto* outR = static_cast<float*>(pw_filter_get_dsp_buffer(self->m_out_R, frames));

    if (!outL || !outR) return;

    const size_t outBytes = static_cast<size_t>(frames) * sizeof(float);

    // An input port with nothing connected yields no buffer. Emit silence
    // rather than dereferencing null (the old code returned early and left the
    // output buffer holding whatever was in it).
    if (!inL || !inR) {
        std::memset(outL, 0, outBytes);
        std::memset(outR, 0, outBytes);
        return;
    }

    if (!state->enabled.load(std::memory_order_relaxed)) {
        // Bypass — copy through.
        std::memcpy(outL, inL, outBytes);
        std::memcpy(outR, inR, outBytes);
        return;
    }

    // Announce we're entering the DSP section, then check whether a
    // reconfiguration is in flight. See BeginReconfigure() for why this pair
    // of seq_cst operations is what makes the handshake sound.
    self->m_rtInProcess.store(true);
    if (self->m_reconfigPending.load()) {
        // EqPipeline's buffers are being reallocated right now. Pass audio
        // through untouched for this block rather than reading freed memory.
        self->m_rtInProcess.store(false);
        std::memcpy(outL, inL, outBytes);
        std::memcpy(outR, inR, outBytes);
        return;
    }

    // Interleave → preamp → process → clamp → deinterleave.
    // (EqPipeline/Equalizer10Band/PartitionedConvolver all expect interleaved float.)
    float* interleaved = core->interleaved.data();
    for (uint32_t i = 0; i < frames; ++i) {
        interleaved[i * kFilterChannels]     = inL[i];
        interleaved[i * kFilterChannels + 1] = inR[i];
    }

    const float preampDb = state->preamp_db.load(std::memory_order_relaxed);
    const float preamp = std::pow(10.f, preampDb / 20.f);
    if (std::isfinite(preamp) && preamp != 1.0f) {
        for (uint32_t i = 0; i < frames * kFilterChannels; ++i)
            interleaved[i] *= preamp;
    }

    core->eq.Process(interleaved, interleaved, frames, kFilterChannels);

    for (uint32_t i = 0; i < frames; ++i) {
        auto clamp = [](float v) -> float {
            // Also folds NaN to silence: every comparison against a NaN is
            // false, so the bare min/max form below would pass it straight
            // through to the sound card.
            if (!(v == v)) return 0.f;
            return v < -1.f ? -1.f : (v > 1.f ? 1.f : v);
        };
        outL[i] = clamp(interleaved[i * kFilterChannels]);
        outR[i] = clamp(interleaved[i * kFilterChannels + 1]);
    }

    // Released only after the last read of `interleaved`: the deinterleave
    // loop above still touches the buffer the control thread may reallocate.
    self->m_rtInProcess.store(false);
}

// Signature note: pw_filter_events::param_changed is
//     void (*param_changed)(void *data, void *port_data, uint32_t id,
//                           const struct spa_pod *param)
// -- four parameters. This was declared with three.
void PipeWireBackend::OnParamChanged(void* userdata, void* /*port_data*/, uint32_t id,
                                     const struct spa_pod* param) {
    if (!param || id != SPA_PARAM_Format) return;
    auto* self = static_cast<PipeWireBackend*>(userdata);

    struct spa_audio_info info{};
    if (spa_format_audio_raw_parse(param, &info.info.raw) != 0) return;

    const uint32_t rate = info.info.raw.rate;
    if (rate == 0) return;

    // Only reached for a raw-audio format. This filter's ports are DSP ports,
    // whose format has no rate, so in practice OnProcess()'s graph-clock check
    // is what tracks the rate; this stays for a raw negotiation, should one
    // ever happen. Either way the control thread does the actual re-Prepare()
    // (never inline here: that would reallocate PartitionedConvolver's buffers under a
    // running RT callback) and publishes the applied rate to EqState.
    self->m_pendingRate.store(rate);
    self->m_formatChanged.store(true);
    self->m_state->NotifyUpdate();

    std::cout << "[PipeWire] Format negotiated: " << rate << " Hz, "
              << kFilterChannels << "ch (applying on control thread)\n";
}

// ── Factory ───────────────────────────────────────────────────────────────────
std::unique_ptr<AudioBackend> CreateAudioBackend(EqState* state) {
    return std::make_unique<PipeWireBackend>(state);
}

} // namespace eq

#endif // BACKEND_PIPEWIRE
