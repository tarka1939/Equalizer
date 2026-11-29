#pragma once

#include "Equalizer10Band.h"
#include "FilterBank.h"
#include "PartitionedConvolver.h"

#include <atomic>
#include <cstdint>

namespace DSP
{
    // Combines the FIR engine (PartitionedConvolver) and the IIR engine
    // (FilterBank: any list of PK/LSC/HSC/LP/HP/BP/NO/AP biquads) into the single execution pipeline that actually
    // processes audio, deciding at runtime which stage(s) to run:
    //
    //   - Only IIR band gains configured (nonzero)  -> IIR only.
    //   - Only a FIR impulse response configured    -> FIR only.
    //   - Both configured                           -> FIR, then IIR.
    //   - Neither configured                        -> passthrough copy.
    //
    // "Configured" is tracked explicitly, not inferred from whether running
    // the stage would currently be a no-op:
    //   - IIR is "active" iff at least one filter installed by
    //     SetFilters() (or one of the 10 band gains passed to
    //     SetBandsPeaking()) is enabled with a nonzero gain. A flat curve is
    //     skipped outright, so a caller that only wants FIR correction
    //     doesn't pay for biquad evaluations it didn't ask for.
    //   - FIR is "active" iff SetImpulseResponse() has been called
    //     successfully and ClearImpulseResponse() hasn't been called since.
    //     PartitionedConvolver itself defaults to an identity impulse response after
    //     Prepare() (see PartitionedConvolver::Prepare), but this class does NOT
    //     treat that internal default as "active" -- FIR starts inactive
    //     and stays that way until a real impulse response is installed,
    //     so nothing pays PartitionedConvolver's block latency
    //     (GetLatencySamples() == blockSize - 1) unless FIR was actually
    //     requested.
    //
    // Order when both are active: FIR feeds IIR (SetImpulseResponse()'s
    // taps are applied first, then the biquad cascade), not the
    // other way around. This matches the conventional room-correction
    // signal chain -- a linear-phase or measured-impulse correction stage
    // upstream of a parametric tone-shaping stage -- and is a deliberate
    // choice, not an arbitrary one; see EqPipeline.cpp for the one-line
    // rationale kept next to Process().
    //
    // RT-safety: Prepare(), SetBandsPeaking(), SetFilters(),
    // SetImpulseResponse(), and ClearImpulseResponse() are non-RT (they
    // configure FilterBank/PartitionedConvolver,
    // which themselves allocate/compute FFTs on their own non-RT paths).
    // Process() is RT-safe: no allocation, no locks -- it only loads two
    // atomic<bool> flags and forwards to the appropriate sub-engine(s),
    // each of which is independently RT-safe (see FilterBank.h, PartitionedConvolver.h).
    class EqPipeline
    {
    public:
        EqPipeline() noexcept = default;

        // Non-RT. Prepares both sub-engines.
        //   sampleRate        - passed through to FilterBank::Prepare().
        //   channels          - interleaved channel count, shared by both engines.
        //   blockSize         - PartitionedConvolver's internal analysis block size, in
        //                       frames (see PartitionedConvolver::Prepare). Does not
        //                       need to match the audio callback's own block
        //                       size -- PartitionedConvolver absorbs the difference.
        //   maxImpulseLength  - largest FIR length SetImpulseResponse() will
        //                       ever be given; fixes PartitionedConvolver's internal
        //                       FFT size for the lifetime of this instance.
        // FIR always resets to inactive after Prepare() -- PartitionedConvolver
        // itself always reinstalls an identity impulse response when
        // (re)Prepare()'d (see PartitionedConvolver::Prepare), so there is no
        // configured FIR left to keep active across this call. The IIR
        // curve, by contrast, survives Prepare(): FilterBank keeps the filter
        // specs and redesigns every filter for the new sample rate, so a
        // curve stays at the same frequencies across a rate change. (Until
        // FilterBank, the biquads kept the *old* rate's coefficients and the
        // PipeWire backend had to re-send the bands itself.) On a freshly
        // constructed instance both are simply inactive because neither has
        // been configured at all yet.
        // Returns false if PartitionedConvolver::Prepare() rejects blockSize/
        // maxImpulseLength/channels (see PartitionedConvolver::Prepare's contract);
        // FilterBank::Prepare() cannot fail.
        bool Prepare(float sampleRate, uint32_t channels, uint32_t blockSize, uint32_t maxImpulseLength) noexcept;

        // RT-safe. Clears buffered state in both sub-engines (see
        // Biquad::Reset()/PartitionedConvolver::Reset()) without changing which
        // stage(s) are active or their configured coefficients/taps.
        void Reset() noexcept;

        // Non-RT -- 10 x sin/cos/pow; call from a control thread, never from
        // an audio callback. The legacy 10-band curve: installs 10 peaking
        // filters sharing one Q as the IIR stage (FilterBank::SetPeakingBands).
        // IIR becomes active iff at least one entry of bandsGainDb is
        // nonzero. A non-finite gain or centre rejects the whole update (the
        // previous curve stays). Safe to call concurrently with Process().
        void SetBandsPeaking(const std::array<float, Equalizer10Band::BandCount>& bandsCenterHz,
            const std::array<float, Equalizer10Band::BandCount>& bandsGainDb,
            float Q) noexcept;

        // Non-RT. Installs an arbitrary filter list (up to
        // FilterBank::kMaxFilters biquads (PK/LSC/HSC/LP/HP/BP/NO/AP), each with its own Fc,
        // Q and gain) as the IIR stage, replacing whatever SetBandsPeaking()
        // or an earlier SetFilters() installed. `channelGainsDb` /
        // `gainCount` are FilterBank's per-channel gains (see there). IIR
        // becomes active iff some enabled filter changes the signal -- a
        // PK / LSC / HSC with a nonzero gain, or any LP / HP / BP / NO / AP,
        // whose gain is unused -- or some channel gain is nonzero. Returns
        // false, and changes nothing, if FilterBank::SetFilters() rejects the
        // list. Safe to call concurrently with Process().
        bool SetFilters(const FilterSpec* specs, uint32_t count,
                        const float* channelGainsDb = nullptr, uint32_t gainCount = 0) noexcept;

        // Control-thread side: the IIR filter list currently installed
        // (SetBandsPeaking() shows up here as 10 peaking filters).
        uint32_t GetFilterCount() const noexcept { return m_iir.GetFilterCount(); }
        const FilterSpec* GetFilters() const noexcept { return m_iir.GetFilters(); }

        // Non-RT -- runs a full FFT; call from a control thread, never from
        // an audio callback. Installs a new FIR impulse response and marks
        // FIR active. See PartitionedConvolver::SetImpulseResponse() for the length and
        // finiteness contract. Returns false (and leaves FIR's
        // active/inactive state unchanged) if PartitionedConvolver rejects the taps.
        // Safe to call concurrently with Process().
        bool SetImpulseResponse(const float* taps, uint32_t length) noexcept;

        // Non-RT. Marks FIR inactive -- Process() stops calling into
        // PartitionedConvolver until SetImpulseResponse() is called again. Resets
        // PartitionedConvolver's installed filter to identity so it stays internally
        // well-defined even though nothing will call it meanwhile.
        void ClearImpulseResponse() noexcept;

        // RT-safe. See class comment for which stage(s) run.
        // `channels` must equal the value given to Prepare(); a mismatch (or
        // a null buffer, or an unprepared instance) degrades to a passthrough
        // copy rather than leaving `output` unwritten.
        //
        // NOT safe to call concurrently with Prepare(), which reallocates
        // PartitionedConvolver's buffers underneath it. The other configuration methods
        // (SetBandsPeaking/SetImpulseResponse/ClearImpulseResponse) *are*
        // safe to call concurrently -- they publish through atomics. Callers
        // that can re-Prepare() on a format change must fence the RT thread
        // off first; see daemon/pipewire_backend.cpp's Begin/EndReconfigure.
        void Process(const float* input, float* output, uint32_t frames, uint32_t channels) noexcept;

        bool IsFirActive() const noexcept { return m_firActive.load(std::memory_order_acquire); }
        bool IsIirActive() const noexcept { return m_iirActive.load(std::memory_order_acquire); }

        // Algorithmic latency in samples: PartitionedConvolver's block latency while
        // FIR is active, 0 otherwise (the biquads introduce no
        // algorithmic latency of its own).
        uint32_t GetLatencySamples() const noexcept;

    private:
        FilterBank m_iir;
        PartitionedConvolver m_fir;
        std::atomic<bool> m_firActive{false};
        std::atomic<bool> m_iirActive{false};
        uint32_t m_channels = 0;
    };
} // namespace DSP
