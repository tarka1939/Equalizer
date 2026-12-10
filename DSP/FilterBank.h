#pragma once

#include "Biquad.h"

#include <array>
#include <atomic>
#include <cstdint>
#include <vector>

namespace DSP
{
    // The filter types the engine carries: every biquad Equalizer APO's
    // "Filter:" command has (its BiQuad.cpp), so a CurveGen EQ project
    // (curvegen/layers.py) means the same thing on both hosts. All are RBJ
    // Audio EQ Cookbook biquads with a Q. Equalizer APO's other spellings
    // (corner-frequency "LS 12dB" shelves, "LSC x dB" slopes, "BW Oct") are
    // the same biquads with a converted Fc or Q; CurveGen converts them
    // before they reach the engine. Gain matters only to PK, LSC and HSC.
    enum class FilterType : uint8_t
    {
        Peaking = 0,   // "PK"
        LowShelf = 1,  // "LSC"
        HighShelf = 2, // "HSC"
        LowPass = 3,   // "LP"  (12 dB/oct; Q 0.7071 is Butterworth)
        HighPass = 4,  // "HP"
        BandPass = 5,  // "BP"  (0 dB at Fc, constant peak gain)
        Notch = 6,     // "NO"
        AllPass = 7,   // "AP"  (flat magnitude, phase turns 360 degrees at Fc)
    };

    // Biquad coefficients, normalised to a0 = 1, in double. Single precision
    // is not enough for a low corner at a high rate: a 20 Hz high-pass with
    // float coefficients is 0.15 dB off at 96 kHz and 0.7 dB at 192 kHz,
    // because its poles sit that close to z = 1. Equalizer APO designs and
    // runs its biquads in double for the same reason.
    struct BiquadCoeffs
    {
        double b0 = 1.0, b1 = 0.0, b2 = 0.0, a1 = 0.0, a2 = 0.0;
    };

    // FilterSpec::channelMask meaning "every channel". Bit c selects channel
    // c (0 = left, 1 = right, then Equalizer APO's order); channels from 32
    // up are only reached by this value.
    constexpr uint32_t kAllChannels = 0xFFFFFFFFu;

    // One filter as the user (or CurveGen) specifies it.
    struct FilterSpec
    {
        FilterType type = FilterType::Peaking;
        float fc = 1000.0f;   // Hz
        float q = 1.0f;
        float gainDb = 0.0f;
        bool enabled = true;
        // The channels it applies to: Equalizer APO's "Channel:" scoping,
        // which a filter inherits from the selection it was written under.
        // Other channels pass through it untouched. 0 is invalid.
        uint32_t channelMask = kAllChannels;
    };

    // RBJ cookbook coefficients for `spec` at `sampleRate`, in double. The
    // formulas are Equalizer APO's (BiQuad.cpp) and the ones
    // curvegen/filters.py::coeffs uses, so the engine, Equalizer APO and
    // CurveGen's prediction agree. Fc is clamped to [1 Hz, 0.99 * Nyquist]
    // and Q to >= 0.001, as Biquad::SetPeaking does. Returns false (and
    // leaves `out` untouched) if an argument or a result is non-finite or the
    // type is unknown. Non-RT (sin/cos/pow).
    bool DesignBiquad(const FilterSpec& spec, float sampleRate, BiquadCoeffs& out) noexcept;

    // An arbitrary list of up to kMaxFilters biquads, cascaded: the engine
    // that replaced the fixed 10-band Equalizer10Band. Coefficients and
    // filter history are double; samples go in and out as float.
    //
    // RT-safety:
    //   - Prepare() is non-RT (allocates the per-channel filter history) and
    //     must not run concurrently with Process(); callers fence the RT
    //     thread off around it, as they already do for EqPipeline.
    //   - SetFilters() is non-RT (designs coefficients) but may run
    //     concurrently with Process(): it writes the coefficient table
    //     Process() is not reading and publishes it with one atomic store.
    //     Process() reads the active table index once per call, so a block is
    //     never processed with half an old curve and half a new one. The same
    //     caveat as Biquad's double buffer applies: two SetFilters() calls
    //     inside one Process() call can reuse the slot being read. The
    //     control side is rate-limited in practice (GUI throttle, command-
    //     driven IPC); see Biquad.h.
    //   - Process() and Reset() are RT-safe: no allocation, no locks.
    //
    // Filter history: slot i keeps its history when a new list is published,
    // so changing the curve while audio plays gives at most a brief transient
    // rather than a click from cleared state.
    //
    // The specs are kept (control-thread side only), so a Prepare() at a new
    // sample rate redesigns every filter for that rate by itself.
    class FilterBank
    {
    public:
        static constexpr uint32_t kMaxFilters = 128;
        // Channels a per-channel gain can be given for (7.1).
        static constexpr uint32_t kMaxChannelGains = 8;
        // Largest per-channel gain magnitude SetFilters() accepts, in dB.
        static constexpr float kMaxChannelGainDb = 60.0f;

        FilterBank() noexcept;

        // Non-RT. Allocates history for `channels` channels and redesigns the
        // current filter list for `sampleRate`. A sampleRate <= 0 means 48 kHz.
        void Prepare(float sampleRate, uint32_t channels) noexcept;

        // RT-safe. Clears filter history; keeps the curve.
        void Reset() noexcept;

        // Non-RT. Installs `count` filters. Disabled filters are kept in the
        // spec list (GetFilters() returns them) but not processed. Rejects
        // the whole list -- and changes nothing -- if count > kMaxFilters,
        // specs is null with count > 0, or any spec has a non-finite field,
        // a non-positive Fc or Q, an unknown type or an empty channel mask.
        //
        // `channelGainsDb` (optional, `gainCount` <= kMaxChannelGains values)
        // is a gain per channel applied after the filters -- Equalizer APO's
        // "Preamp:" under a "Channel:" selection, e.g. CurveGen's
        // --match-channels trim. Channels past `gainCount` get 0 dB. It is
        // part of the curve: published with the filters in the same table,
        // replaced by the next SetFilters() (none given means none), and
        // rejected with them if any value is non-finite or beyond
        // +/-kMaxChannelGainDb.
        bool SetFilters(const FilterSpec* specs, uint32_t count,
                        const float* channelGainsDb = nullptr, uint32_t gainCount = 0) noexcept;

        // Non-RT convenience for the legacy 10-band curve: `count` peaking
        // filters at the given centres and gains, all with the same Q (a
        // Q <= 0.001 means 1.0, as Equalizer10Band did).
        bool SetPeakingBands(const float* centersHz, const float* gainsDb,
                             uint32_t count, float q) noexcept;

        // Control-thread side: the spec list last installed.
        uint32_t GetFilterCount() const noexcept { return m_specCount; }
        const FilterSpec* GetFilters() const noexcept { return m_specs.data(); }
        // Control-thread side: the per-channel gains last installed.
        uint32_t GetChannelGainCount() const noexcept { return m_gainCount; }
        const float* GetChannelGainsDb() const noexcept { return m_gainsDb.data(); }

        // Number of biquads Process() currently runs (enabled filters).
        uint32_t GetActiveCount() const noexcept;

        float GetSampleRate() const noexcept { return m_sampleRate; }

        // RT-safe. Interleaved, in-place allowed. An unprepared instance (or
        // one with no enabled filters) copies input to output.
        void Process(const float* input, float* output, uint32_t frames, uint32_t channels) noexcept;

    private:
        struct ChannelState
        {
            double x1, x2, y1, y2;
        };

        struct Table
        {
            std::array<BiquadCoeffs, kMaxFilters> coeffs;
            std::array<uint32_t, kMaxFilters> masks;
            uint32_t count;
            std::array<float, kMaxChannelGains> gains;   // linear
            uint32_t gainCount;                          // 0: no gain stage
        };

        // Designs m_specs into the inactive table and publishes it.
        void Publish() noexcept;

        float m_sampleRate = 48000.0f;
        uint32_t m_channels = 0;

        // Control-thread side.
        std::array<FilterSpec, kMaxFilters> m_specs{};
        uint32_t m_specCount = 0;
        std::array<float, kMaxChannelGains> m_gainsDb{};
        uint32_t m_gainCount = 0;

        // Shared with the RT thread.
        Table m_tables[2];
        std::atomic<uint32_t> m_active{0};

        // kMaxFilters * channels entries, allocated in Prepare().
        std::vector<ChannelState> m_states;
    };
} // namespace DSP
