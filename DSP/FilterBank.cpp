#include "FilterBank.h"

#include <cmath>

namespace DSP
{
    namespace
    {
        // Spelled out rather than M_PI, which MSVC hides behind
        // _USE_MATH_DEFINES (see Biquad.cpp).
        constexpr double kPi = 3.14159265358979323846;

        bool IsKnownType(FilterType t) noexcept
        {
            switch (t)
            {
            case FilterType::Peaking:
            case FilterType::LowShelf:
            case FilterType::HighShelf:
            case FilterType::LowPass:
            case FilterType::HighPass:
            case FilterType::BandPass:
            case FilterType::Notch:
            case FilterType::AllPass:
                return true;
            }
            return false;
        }

        bool IsFinite(const BiquadCoeffs& c) noexcept
        {
            return std::isfinite(c.b0) && std::isfinite(c.b1) && std::isfinite(c.b2)
                && std::isfinite(c.a1) && std::isfinite(c.a2);
        }

        bool IsValidSpec(const FilterSpec& s) noexcept
        {
            if (!std::isfinite(s.fc) || !std::isfinite(s.q) || !std::isfinite(s.gainDb))
                return false;
            if (s.fc <= 0.0f || s.q <= 0.0f || s.channelMask == 0)
                return false;
            return IsKnownType(s.type);
        }
    }

    bool DesignBiquad(const FilterSpec& spec, float sampleRate, BiquadCoeffs& out) noexcept
    {
        if (!std::isfinite(spec.fc) || !std::isfinite(spec.q) || !std::isfinite(spec.gainDb))
            return false;

        // Same clamps as Biquad::SetPeaking; the arithmetic is double, as in
        // Equalizer APO's BiQuad.cpp.
        const double sr = sampleRate > 0.0f ? sampleRate : 48000.0;
        const double nyquist = sr * 0.5;
        const double fc = spec.fc < 1.0f ? 1.0
                        : (spec.fc > nyquist * 0.99 ? nyquist * 0.99 : static_cast<double>(spec.fc));
        const double q = spec.q > 0.001f ? static_cast<double>(spec.q) : 0.001;

        const double omega = 2.0 * kPi * fc / sr;
        const double sinw = std::sin(omega);
        const double cosw = std::cos(omega);
        const double A = std::pow(10.0, static_cast<double>(spec.gainDb) / 40.0);
        const double alpha = sinw / (2.0 * q);

        double b0, b1, b2, a0, a1, a2;
        switch (spec.type)
        {
        case FilterType::Peaking:
            b0 = 1.0 + alpha * A;
            b1 = -2.0 * cosw;
            b2 = 1.0 - alpha * A;
            a0 = 1.0 + alpha / A;
            a1 = -2.0 * cosw;
            a2 = 1.0 - alpha / A;
            break;
        case FilterType::LowShelf:
        {
            const double s = 2.0 * std::sqrt(A) * alpha;
            b0 = A * ((A + 1.0) - (A - 1.0) * cosw + s);
            b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cosw);
            b2 = A * ((A + 1.0) - (A - 1.0) * cosw - s);
            a0 = (A + 1.0) + (A - 1.0) * cosw + s;
            a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cosw);
            a2 = (A + 1.0) + (A - 1.0) * cosw - s;
            break;
        }
        case FilterType::HighShelf:
        {
            const double s = 2.0 * std::sqrt(A) * alpha;
            b0 = A * ((A + 1.0) + (A - 1.0) * cosw + s);
            b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cosw);
            b2 = A * ((A + 1.0) + (A - 1.0) * cosw - s);
            a0 = (A + 1.0) - (A - 1.0) * cosw + s;
            a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cosw);
            a2 = (A + 1.0) - (A - 1.0) * cosw - s;
            break;
        }
        // The rest ignore the gain, as Equalizer APO's do.
        case FilterType::LowPass:
            b0 = (1.0 - cosw) / 2.0;
            b1 = 1.0 - cosw;
            b2 = (1.0 - cosw) / 2.0;
            a0 = 1.0 + alpha;
            a1 = -2.0 * cosw;
            a2 = 1.0 - alpha;
            break;
        case FilterType::HighPass:
            b0 = (1.0 + cosw) / 2.0;
            b1 = -(1.0 + cosw);
            b2 = (1.0 + cosw) / 2.0;
            a0 = 1.0 + alpha;
            a1 = -2.0 * cosw;
            a2 = 1.0 - alpha;
            break;
        case FilterType::BandPass:
            b0 = alpha;
            b1 = 0.0;
            b2 = -alpha;
            a0 = 1.0 + alpha;
            a1 = -2.0 * cosw;
            a2 = 1.0 - alpha;
            break;
        case FilterType::Notch:
            b0 = 1.0;
            b1 = -2.0 * cosw;
            b2 = 1.0;
            a0 = 1.0 + alpha;
            a1 = -2.0 * cosw;
            a2 = 1.0 - alpha;
            break;
        case FilterType::AllPass:
            b0 = 1.0 - alpha;
            b1 = -2.0 * cosw;
            b2 = 1.0 + alpha;
            a0 = 1.0 + alpha;
            a1 = -2.0 * cosw;
            a2 = 1.0 - alpha;
            break;
        default:
            return false;
        }

        BiquadCoeffs c;
        c.b0 = b0 / a0;
        c.b1 = b1 / a0;
        c.b2 = b2 / a0;
        c.a1 = a1 / a0;
        c.a2 = a2 / a0;
        if (!IsFinite(c))
            return false;
        out = c;
        return true;
    }

    FilterBank::FilterBank() noexcept
    {
        m_tables[0].count = 0;
        m_tables[1].count = 0;
        m_tables[0].gainCount = 0;
        m_tables[1].gainCount = 0;
    }

    void FilterBank::Prepare(float sampleRate, uint32_t channels) noexcept
    {
        m_sampleRate = sampleRate > 0.0f ? sampleRate : 48000.0f;
        m_channels = channels;
        m_states.assign(static_cast<size_t>(kMaxFilters) * channels, ChannelState{0.0, 0.0, 0.0, 0.0});
        // The coefficients depend on the rate: redesign for the new one.
        Publish();
    }

    void FilterBank::Reset() noexcept
    {
        for (auto& s : m_states)
            s.x1 = s.x2 = s.y1 = s.y2 = 0.0;
    }

    bool FilterBank::SetFilters(const FilterSpec* specs, uint32_t count,
                                const float* channelGainsDb, uint32_t gainCount) noexcept
    {
        if (count > kMaxFilters || (count > 0 && specs == nullptr))
            return false;
        if (gainCount > kMaxChannelGains || (gainCount > 0 && channelGainsDb == nullptr))
            return false;
        for (uint32_t c = 0; c < gainCount; ++c)
            if (!std::isfinite(channelGainsDb[c]) || std::fabs(channelGainsDb[c]) > kMaxChannelGainDb)
                return false;
        for (uint32_t i = 0; i < count; ++i)
        {
            if (!IsValidSpec(specs[i]))
                return false;
            // A spec can be valid yet design to non-finite coefficients
            // (e.g. an absurd gain overflowing pow): reject that too, before
            // anything is changed.
            BiquadCoeffs probe;
            if (specs[i].enabled && !DesignBiquad(specs[i], m_sampleRate, probe))
                return false;
        }

        for (uint32_t i = 0; i < count; ++i)
            m_specs[i] = specs[i];
        m_specCount = count;
        for (uint32_t c = 0; c < gainCount; ++c)
            m_gainsDb[c] = channelGainsDb[c];
        m_gainCount = gainCount;
        Publish();
        return true;
    }

    bool FilterBank::SetPeakingBands(const float* centersHz, const float* gainsDb,
                                     uint32_t count, float q) noexcept
    {
        if (count > kMaxFilters || (count > 0 && (centersHz == nullptr || gainsDb == nullptr)))
            return false;
        const float safeQ = (q > 0.001f) ? q : 1.0f;
        std::array<FilterSpec, kMaxFilters> specs{};
        for (uint32_t i = 0; i < count; ++i)
        {
            specs[i].type = FilterType::Peaking;
            specs[i].fc = centersHz[i];
            specs[i].q = safeQ;
            specs[i].gainDb = gainsDb[i];
            specs[i].enabled = true;
        }
        return SetFilters(specs.data(), count);
    }

    uint32_t FilterBank::GetActiveCount() const noexcept
    {
        return m_tables[m_active.load(std::memory_order_acquire)].count;
    }

    void FilterBank::Publish() noexcept
    {
        const uint32_t inactive = m_active.load(std::memory_order_relaxed) ^ 1u;
        Table& t = m_tables[inactive];
        uint32_t n = 0;
        for (uint32_t i = 0; i < m_specCount; ++i)
        {
            if (!m_specs[i].enabled)
                continue;
            BiquadCoeffs c;
            if (DesignBiquad(m_specs[i], m_sampleRate, c))
            {
                t.masks[n] = m_specs[i].channelMask;
                t.coeffs[n++] = c;
            }
        }
        t.count = n;
        // A gain stage only if some channel's gain is not 0 dB.
        uint32_t g = 0;
        for (uint32_t c = 0; c < m_gainCount; ++c)
        {
            t.gains[c] = static_cast<float>(std::pow(10.0, m_gainsDb[c] / 20.0));
            if (m_gainsDb[c] != 0.0f)
                g = m_gainCount;
        }
        t.gainCount = g;
        m_active.store(inactive, std::memory_order_release);
    }

    void FilterBank::Process(const float* input, float* output, uint32_t frames, uint32_t channels) noexcept
    {
        if (frames == 0 || channels == 0 || !input || !output)
            return;

        const Table& t = m_tables[m_active.load(std::memory_order_acquire)];
        const uint32_t n = t.count;

        if (m_channels == 0 || (n == 0 && t.gainCount == 0))
        {
            if (output != input)
            {
                const uint32_t samples = frames * channels;
                for (uint32_t i = 0; i < samples; ++i)
                    output[i] = input[i];
            }
            return;
        }

        // Filter-major, then frame, then channel: Direct Form I in double,
        // the sample rounded to float between filters (as Equalizer APO does
        // between its BiQuadFilters). A channel count above the prepared one
        // wraps onto the prepared histories, as Biquad did. A channel outside
        // a filter's mask passes through it, its history untouched.
        const float* src = input;
        for (uint32_t f = 0; f < n; ++f)
        {
            const BiquadCoeffs c = t.coeffs[f];
            const uint32_t mask = t.masks[f];
            ChannelState* states = &m_states[static_cast<size_t>(f) * m_channels];
            for (uint32_t frame = 0; frame < frames; ++frame)
            {
                for (uint32_t ch = 0; ch < channels; ++ch)
                {
                    const uint32_t pos = frame * channels + ch;
                    if (mask != kAllChannels && (ch >= 32 || !((mask >> ch) & 1u)))
                    {
                        output[pos] = src[pos];
                        continue;
                    }
                    ChannelState& st = states[ch < m_channels ? ch : ch % m_channels];
                    const double x = src[pos];
                    const double y = c.b0 * x
                        + c.b1 * st.x1
                        + c.b2 * st.x2
                        - c.a1 * st.y1
                        - c.a2 * st.y2;
                    st.x2 = st.x1;
                    st.x1 = x;
                    st.y2 = st.y1;
                    st.y1 = y;
                    output[pos] = static_cast<float>(y);
                }
            }
            src = output;
        }

        // Per-channel gains (Equalizer APO's Preamp under a Channel: line).
        if (t.gainCount > 0)
        {
            for (uint32_t frame = 0; frame < frames; ++frame)
            {
                for (uint32_t ch = 0; ch < channels && ch < t.gainCount; ++ch)
                {
                    const uint32_t pos = frame * channels + ch;
                    output[pos] = src[pos] * t.gains[ch];
                }
                if (src != output)   // no filters ran: copy the channels without a gain
                    for (uint32_t ch = t.gainCount; ch < channels; ++ch)
                        output[frame * channels + ch] = src[frame * channels + ch];
            }
        }
    }
} // namespace DSP
