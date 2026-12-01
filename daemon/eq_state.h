#pragma once
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <mutex>
#include <string>
#include <vector>

namespace eq {

static constexpr int kBandCount = 10;
static constexpr float kDefaultCentreHz[kBandCount] = {
    31.f, 62.f, 125.f, 250.f, 500.f, 1000.f, 2000.f, 4000.f, 8000.f, 16000.f
};
static constexpr float kDefaultGainDb[kBandCount] = {
    0.f, 0.f, 0.f, 0.f, 0.f, 0.f, 0.f, 0.f, 0.f, 0.f
};

/// Longest filter list `set_filters` takes. Equal to
/// DSP::FilterBank::kMaxFilters (pipewire_backend.cpp static_asserts it);
/// spelled out here so this header stays free of the DSP library, which the
/// header-only eq_state/wasapi tests do not link.
static constexpr uint32_t kMaxFilters = 128;

/// Per-channel gains a `set_filters` curve can carry, and their bound in dB.
/// Equal to DSP::FilterBank::kMaxChannelGains / kMaxChannelGainDb
/// (pipewire_backend.cpp static_asserts both).
static constexpr uint32_t kMaxChannelGains = 8;
static constexpr float    kMaxChannelGainDb = 60.f;

/// Filter::channels meaning "every channel" (DSP::kAllChannels).
static constexpr uint32_t kAllChannels = 0xFFFFFFFFu;

/// Filter types, in DSP::FilterType's order (pipewire_backend.cpp casts one
/// to the other and static_asserts the order). Gain matters to PK, LSC and
/// HSC only.
enum class FilterKind : uint8_t { PK = 0, LSC = 1, HSC = 2, LP = 3, HP = 4, BP = 5, NO = 6, AP = 7 };

/// One filter of a `set_filters` curve, as the IPC layer validated it.
struct Filter {
    FilterKind type    = FilterKind::PK;
    float      fc      = 1000.f;   // Hz
    float      q       = 1.f;
    float      gain_db = 0.f;
    bool       enabled = true;
    /// Channel mask: bit c = channel c (0 = left, 1 = right, ...).
    /// kAllChannels unless the filter came with a "channels" list.
    uint32_t   channels = kAllChannels;
};

/// Shared state between the IPC server and the audio backend.
///
/// Threading model (changed -- read this before adding a caller):
///
///   - `enabled` and `preamp_db` are plain atomics read directly by the RT
///     audio callback every block. Those are the ONLY two members the RT
///     thread touches.
///
///   - Everything else (`pending_gains`, `pending_ir`, the `current_*`
///     mirrors) is handed from the IPC thread to a non-RT *control* thread
///     owned by the audio backend (see daemon/pipewire_backend.cpp). The
///     control thread is what calls DSP::EqPipeline::SetBandsPeaking() /
///     SetImpulseResponse(), both of which run transcendental math and a
///     full FFT and are documented non-RT. The RT callback used to call
///     ConsumePending()/ConsumePendingIr() and then those setters itself,
///     which meant a heap allocation and an FFT inside the audio callback on
///     every set_fir; that is what this split exists to prevent.
///
///     Because both ends of that handoff are now non-RT threads, it is
///     guarded by an ordinary mutex rather than the previous
///     dirty-flag-plus-unsynchronised-array scheme. That earlier scheme was
///     described as a "double buffer" but was a single buffer: the writer
///     could overwrite `pending_gains`/`pending_ir` while the reader was
///     mid-copy, which is a data race (undefined behaviour), not merely a
///     stale read. `ConsumePending*()`'s once-then-false semantics are
///     unchanged.
///
///   - `NotifyUpdate()` / `WaitForUpdate()` let the control thread block
///     until there is something to do instead of polling. Purely a wake-up
///     channel; the data handoff is still the pending_*/dirty pair, so
///     ConsumePending*() work identically whether or not anyone is waiting.
struct EqState {
    // Gains handed to the control thread.
    std::array<float, kBandCount> pending_gains{};   // guarded by `mutex`
    std::atomic<bool>             pending_dirty{false};
    std::atomic<float>            preamp_db{0.f};
    std::atomic<bool>             enabled{true};

    // Filter list handed to the control thread (set_filters). A curve is
    // either 10 bands (pending_gains) or a filter list (pending_filters):
    // each Set*() clears the other's dirty flag under the same mutex, so
    // whichever was sent last is the one the control thread applies.
    std::array<Filter, kMaxFilters> pending_filters{};         // guarded by `mutex`
    uint32_t                        pending_filter_count{0};   // guarded by `mutex`
    std::atomic<bool>               pending_filters_dirty{false};
    // The list's per-channel gains (set_filters' "channel_gains_db"); they
    // travel with the filters and are replaced with them.
    std::array<float, kMaxChannelGains> pending_channel_gains{};   // guarded by `mutex`
    uint32_t                            pending_channel_gain_count{0};   // guarded by `mutex`

    // For get_state (IPC thread only; ipc_server.cpp keeps them current).
    // current_is_filters says which of current_gains / current_filters is
    // the curve in use.
    std::array<Filter, kMaxFilters> current_filters{};
    uint32_t                        current_filter_count{0};
    bool                            current_is_filters{false};
    std::array<float, kMaxChannelGains> current_channel_gains{};
    uint32_t                            current_channel_gain_count{0};

    // For IPC state queries. current_gains is IPC-thread-only; the format
    // fields are written by the audio backend's format-change callback and
    // read by get_state on the IPC thread, so they are atomic.
    std::array<float, kBandCount> current_gains{};
    std::atomic<float>            sample_rate{48000.f};
    std::atomic<uint32_t>         channels{2};

    // Stream health, written by a backend that bridges two clocks (WASAPI:
    // DriftBuffer's counters), read by get_state. `running`: audio is
    // flowing through the pipeline right now. Zero / false elsewhere.
    std::atomic<bool>     running{false};
    std::atomic<uint64_t> underruns{0};
    std::atomic<uint64_t> overruns{0};
    std::atomic<uint32_t> latency_frames{0};

    EqState() : pending_ir(kMaxFirTaps, 0.0f) {
        pending_gains.fill(0.f);
        current_gains.fill(0.f);
    }

    /// Publish new gains. Called from the IPC handler thread.
    void SetGains(const std::array<float, kBandCount>& g) {
        {
            std::lock_guard<std::mutex> lock(mutex);
            pending_gains = g;
            pending_filters_dirty.store(false, std::memory_order_release);
            pending_dirty.store(true, std::memory_order_release);
        }
        NotifyUpdate();
    }

    /// Publish a filter list (set_filters). Called from the IPC handler
    /// thread; `count` is clamped to kMaxFilters as a backstop -- the IPC
    /// layer rejects longer lists itself.
    /// `channelGains` / `gainCount` (clamped to kMaxChannelGains) are the
    /// list's per-channel gains in dB; none given means none.
    void SetFilters(const Filter* filters, uint32_t count,
                    const float* channelGains = nullptr, uint32_t gainCount = 0) {
        const uint32_t n = count > kMaxFilters ? kMaxFilters : count;
        const uint32_t g = channelGains == nullptr ? 0
                         : (gainCount > kMaxChannelGains ? kMaxChannelGains : gainCount);
        {
            std::lock_guard<std::mutex> lock(mutex);
            if (n > 0 && filters != nullptr)
                std::copy(filters, filters + n, pending_filters.begin());
            pending_filter_count = (filters != nullptr) ? n : 0;
            if (g > 0)
                std::copy(channelGains, channelGains + g, pending_channel_gains.begin());
            pending_channel_gain_count = g;
            pending_dirty.store(false, std::memory_order_release);
            pending_filters_dirty.store(true, std::memory_order_release);
        }
        NotifyUpdate();
    }

    /// Consume a pending filter list if dirty. Same once-then-false contract
    /// as ConsumePending(). Called from the control thread (non-RT).
    bool ConsumePendingFilters(std::array<Filter, kMaxFilters>& out, uint32_t& outCount) {
        std::array<float, kMaxChannelGains> gains{};
        uint32_t gainCount = 0;
        return ConsumePendingFilters(out, outCount, gains, gainCount);
    }

    /// The same, with the list's per-channel gains.
    bool ConsumePendingFilters(std::array<Filter, kMaxFilters>& out, uint32_t& outCount,
                               std::array<float, kMaxChannelGains>& gainsOut, uint32_t& gainCount) {
        if (!pending_filters_dirty.load(std::memory_order_acquire))
            return false;
        std::lock_guard<std::mutex> lock(mutex);
        // Re-check under the lock: a SetGains() may have superseded it.
        if (!pending_filters_dirty.load(std::memory_order_acquire))
            return false;
        pending_filters_dirty.store(false, std::memory_order_release);
        out = pending_filters;
        outCount = pending_filter_count;
        gainsOut = pending_channel_gains;
        gainCount = pending_channel_gain_count;
        return true;
    }

    /// Consume pending gains if dirty. Returns true if gains were updated.
    /// Called from the backend's control thread (non-RT).
    bool ConsumePending(std::array<float, kBandCount>& out) {
        if (!pending_dirty.load(std::memory_order_acquire))
            return false;
        {
            std::lock_guard<std::mutex> lock(mutex);
            // Re-check under the lock: a SetFilters() may have superseded it.
            if (!pending_dirty.load(std::memory_order_acquire))
                return false;
            // Clear the flag while holding the lock, so a SetGains() that
            // lands between the copy and the clear is not swallowed: it
            // blocks on the mutex, then sets the flag again afterwards.
            pending_dirty.store(false, std::memory_order_release);
            out = pending_gains;
        }
        return true;
    }

    // ── FIR impulse response (room-correction / linear-phase filter) ──────
    // Handed to the control thread the same way pending_gains is above. A
    // buffer of kMaxFirTaps allocated once, in the constructor, so its
    // address and size never change once EqState exists. A vector, not a
    // std::array: at 65536 taps an array is 256 KB, and EqState (main.cpp,
    // the tests) and the consumers' buffers live on stacks -- Windows gives
    // a thread 1 MB. kMaxFirTaps is a deliberate cap -- ipc_server.cpp's
    // set_fir handler rejects anything longer before it ever reaches here.
    // The same number is in four other places (CLAUDE.md lists them); it
    // is the length PartitionedConvolver is Prepare()'d for, which costs
    // RT time only for the partitions a filter actually fills.
    static constexpr uint32_t kMaxFirTaps = 65536;

    std::vector<float>             pending_ir;                  // kMaxFirTaps; guarded by `mutex`
    uint32_t                       pending_ir_length{0};        // guarded by `mutex`
    std::atomic<bool>              pending_ir_dirty{false};

    // For IPC state queries (IPC thread only) -- EqState does not keep this
    // in sync with pending_ir_length; ipc_server.cpp updates it explicitly
    // after a successful set_fir/clear_fir.
    // Atomic since the control thread also writes it, when it drops a FIR
    // for a rate change (NoteFirDropped).
    std::atomic<uint32_t> current_fir_length{0};

    // The sample rate the FIR was designed for. Taps carry none, so the
    // daemon records it: set_fir's optional "sample_rate", else the rate the
    // graph ran at when the command arrived. The control thread compares it
    // with the rate it is applying; a FIR for another rate is never run.
    //   fir_rate              rate of the installed FIR, 0 if none.
    //   fir_dropped_for_rate  rate of the FIR the backend dropped because
    //                         the graph moved to another one, 0 if none
    //                         since the last set_fir / clear_fir.
    std::atomic<float> fir_rate{0.f};
    std::atomic<float> fir_dropped_for_rate{0.f};
    float              pending_ir_rate{0.f};   // 0 = not stated; guarded by `mutex`

    /// True when taps designed for `firRate` are wrong at `engineRate`.
    /// A rate of 0 means "not stated" and never conflicts.
    static bool FirRateConflicts(float firRate, float engineRate) {
        if (firRate <= 0.f || engineRate <= 0.f) return false;
        return std::fabs(firRate - engineRate) >= 0.5f;
    }

    /// Control thread: a FIR for `rate` is now running.
    void NoteFirInstalled(uint32_t length, float rate) {
        current_fir_length.store(length);
        fir_rate.store(rate);
        fir_dropped_for_rate.store(0.f);
    }

    /// Control thread: the FIR designed for `oldRate` was removed because the
    /// engine now runs at another rate.
    void NoteFirDropped(float oldRate) {
        current_fir_length.store(0);
        fir_rate.store(0.f);
        fir_dropped_for_rate.store(oldRate);
    }

    /// Publish a new FIR impulse response (length == 0 clears it).
    /// Truncates to kMaxFirTaps if length is larger -- callers are expected
    /// to validate and reject oversized requests themselves (see
    /// ipc_server.cpp's set_fir handler); this is a defense-in-depth
    /// backstop, not the primary validation path.
    /// `designedRate` is the rate the taps were designed for (0 = not stated).
    void SetImpulseResponse(const float* taps, uint32_t length, float designedRate = 0.f) {
        const uint32_t clamped = length > kMaxFirTaps ? kMaxFirTaps : length;
        {
            std::lock_guard<std::mutex> lock(mutex);
            if (clamped > 0 && taps != nullptr)
                std::copy(taps, taps + clamped, pending_ir.begin());
            pending_ir_length = clamped;
            pending_ir_rate = designedRate;
        }
        pending_ir_dirty.store(true, std::memory_order_release);
        NotifyUpdate();
    }

    /// Explicitly clear FIR (equivalent to SetImpulseResponse(nullptr, 0)).
    void ClearImpulseResponse() {
        SetImpulseResponse(nullptr, 0);
    }

    /// Consume a pending impulse response if dirty. Returns true if
    /// something was published since the last consume; `outLength == 0`
    /// means "clear FIR" and the caller should deactivate it rather than
    /// reading `out`'s contents. Only the first `outLength` entries of `out`
    /// are written; it is grown to kMaxFirTaps if smaller (a one-time
    /// allocation, on this non-RT thread). Called from the control thread.
    bool ConsumePendingIr(std::vector<float>& out, uint32_t& outLength) {
        float rate = 0.f;
        return ConsumePendingIr(out, outLength, rate);
    }

    /// The same, with the rate the taps were designed for (0 = not stated).
    bool ConsumePendingIr(std::vector<float>& out, uint32_t& outLength, float& outRate) {
        if (!pending_ir_dirty.load(std::memory_order_acquire))
            return false;
        if (out.size() < kMaxFirTaps)
            out.resize(kMaxFirTaps, 0.0f);
        {
            std::lock_guard<std::mutex> lock(mutex);
            pending_ir_dirty.store(false, std::memory_order_release);
            std::copy(pending_ir.begin(), pending_ir.begin() + pending_ir_length, out.begin());
            outLength = pending_ir_length;
            outRate = pending_ir_rate;
        }
        return true;
    }

    // ── Control-thread wake-up channel ────────────────────────────────────

    /// Bump the update sequence and wake anyone in WaitForUpdate(). Called
    /// automatically by SetGains()/SetImpulseResponse().
    void NotifyUpdate() {
        {
            std::lock_guard<std::mutex> lock(notify_mutex);
            ++notify_seq;
        }
        notify_cv.notify_all();
    }

    /// Block until NotifyUpdate() is called or `timeoutMs` elapses. Returns
    /// immediately if an update arrived since the caller's last wait. Never
    /// call this from the RT thread.
    void WaitForUpdate(int timeoutMs) {
        std::unique_lock<std::mutex> lock(notify_mutex);
        const uint64_t seen = last_seen_seq;
        notify_cv.wait_for(lock, std::chrono::milliseconds(timeoutMs),
                           [&] { return notify_seq != seen; });
        last_seen_seq = notify_seq;
    }

    /// Wake any waiter unconditionally (used on shutdown so the control
    /// thread's wait returns promptly instead of running out its timeout).
    void WakeWaiters() { NotifyUpdate(); }

private:
    std::mutex              mutex;         // guards pending_gains / pending_filters / pending_ir(_length)
    std::mutex              notify_mutex;  // guards notify_seq / last_seen_seq
    std::condition_variable notify_cv;
    uint64_t                notify_seq{0};
    uint64_t                last_seen_seq{0};
};

} // namespace eq
