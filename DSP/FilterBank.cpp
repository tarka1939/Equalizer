#include "FilterBank.h"

#include <cmath>

namespace DSP
{
    namespace
    {
        // Spelled out rather than M_PI, which MSVC hides behind
        // _USE_MATH_DEFINES (see Biquad.cpp).
        constexpr float kPi = 3.14159265358979323846f;

        bool IsFinite(const Biquad::Coeffs& c) noexcept
        {
            return std::isfinite(c.b0) && std::isfinite(c.b1) && std::isfinite(c.b2)
                && std::isfinite(c.a1) && std::isfinite(c.a2);
        }

        bool IsValidSpec(const FilterSpec& s) noexcept
        {
            if (!std::isfinite(s.fc) || !std::isfinite(s.q) || !std::isfinite(s.gainDb))
                return false;
            if (s.fc <= 0.0f || s.q <= 0.0f)
                return false;
            return s.type == FilterType::Peaking || s.type == FilterType::LowShelf
                || s.type == FilterType::HighShelf;
        }
    }

    bool DesignBiquad(const FilterSpec& spec, float sampleRate, Biquad::Coeffs& out) noexcept
    {
        if (!std::isfinite(spec.fc) || !std::isfinite(spec.q) || !std::isfinite(spec.gainDb))
            return false;

        // Same clamps, types and operation order as Biquad::SetPeaking, so a
        // peaking spec designs bit-identical coefficients to it (the
        // EqPipeline tests compare against Equalizer10Band exactly).
        const float sr = sampleRate > 0.0f ? sampleRate : 48000.0f;
        const float nyquist = sr * 0.5f;
        const float fc = spec.fc < 1.0f ? 1.0f
                       : (spec.fc > nyquist * 0.99f ? nyquist * 0.99f : spec.fc);
        const float q = spec.q > 0.001f ? spec.q : 0.001f;

        const float omega = 2.0f * kPi * fc / sr;
        const float sinw = std::sin(omega);
        const float cosw = std::cos(omega);
        const float A = std::pow(10.0f, spec.gainDb / 40.0f);
        const float alpha = sinw / (2.0f * q);

        float b0, b1, b2, a0, a1, a2;
        switch (spec.type)
        {
        case FilterType::Peaking:
            b0 = 1.0f + alpha * A;
            b1 = -2.0f * cosw;
            b2 = 1.0f - alpha * A;
            a0 = 1.0f + alpha / A;
            a1 = -2.0f * cosw;
            a2 = 1.0f - alpha / A;
            break;
        case FilterType::LowShelf:
        {
            const float s = 2.0f * std::sqrt(A) * alpha;
            b0 = A * ((A + 1.0f) - (A - 1.0f) * cosw + s);
            b1 = 2.0f * A * ((A - 1.0f) - (A + 1.0f) * cosw);
            b2 = A * ((A + 1.0f) - (A - 1.0f) * cosw - s);
            a0 = (A + 1.0f) + (A - 1.0f) * cosw + s;
            a1 = -2.0f * ((A - 1.0f) + (A + 1.0f) * cosw);
            a2 = (A + 1.0f) + (A - 1.0f) * cosw - s;
            break;
        }
        case FilterType::HighShelf:
        {
            const float s = 2.0f * std::sqrt(A) * alpha;
            b0 = A * ((A + 1.0f) + (A - 1.0f) * cosw + s);
            b1 = -2.0f * A * ((A - 1.0f) + (A + 1.0f) * cosw);
            b2 = A * ((A + 1.0f) + (A - 1.0f) * cosw - s);
            a0 = (A + 1.0f) - (A - 1.0f) * cosw + s;
            a1 = 2.0f * ((A - 1.0f) - (A + 1.0f) * cosw);
            a2 = (A + 1.0f) - (A - 1.0f) * cosw - s;
            break;
        }
        default:
            return false;
        }

        Biquad::Coeffs c;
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
    }

    void FilterBank::Prepare(float sampleRate, uint32_t channels) noexcept
    {
        m_sampleRate = sampleRate > 0.0f ? sampleRate : 48000.0f;
        m_channels = channels;
        m_states.assign(static_cast<size_t>(kMaxFilters) * channels, ChannelState{0.0f, 0.0f, 0.0f, 0.0f});
        // The coefficients depend on the rate: redesign for the new one.
        Publish();
    }

    void FilterBank::Reset() noexcept
    {
        for (auto& s : m_states)
            s.x1 = s.x2 = s.y1 = s.y2 = 0.0f;
    }

    bool FilterBank::SetFilters(const FilterSpec* specs, uint32_t count) noexcept
    {
        if (count > kMaxFilters || (count > 0 && specs == nullptr))
            return false;
        for (uint32_t i = 0; i < count; ++i)
        {
            if (!IsValidSpec(specs[i]))
                return false;
            // A spec can be valid yet design to non-finite coefficients
            // (e.g. an absurd gain overflowing pow): reject that too, before
            // anything is changed.
            Biquad::Coeffs probe;
            if (specs[i].enabled && !DesignBiquad(specs[i], m_sampleRate, probe))
                return false;
        }

        for (uint32_t i = 0; i < count; ++i)
            m_specs[i] = specs[i];
        m_specCount = count;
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
            Biquad::Coeffs c;
            if (DesignBiquad(m_specs[i], m_sampleRate, c))
                t.coeffs[n++] = c;
        }
        t.count = n;
        m_active.store(inactive, std::memory_order_release);
    }

    void FilterBank::Process(const float* input, float* output, uint32_t frames, uint32_t channels) noexcept
    {
        if (frames == 0 || channels == 0 || !input || !output)
            return;

        const Table& t = m_tables[m_active.load(std::memory_order_acquire)];
        const uint32_t n = t.count;

        if (m_channels == 0 || n == 0)
        {
            if (output != input)
            {
                const uint32_t samples = frames * channels;
                for (uint32_t i = 0; i < samples; ++i)
                    output[i] = input[i];
            }
            return;
        }

        // Filter-major, then frame, then channel, with the same Direct Form I
        // expression as Biquad::Process -- so a list of peaking filters gives
        // bit-identical output to the old Equalizer10Band cascade. A channel
        // count above the prepared one wraps onto the prepared histories, as
        // Biquad did.
        const float* src = input;
        for (uint32_t f = 0; f < n; ++f)
        {
            const Biquad::Coeffs c = t.coeffs[f];
            ChannelState* states = &m_states[static_cast<size_t>(f) * m_channels];
            for (uint32_t frame = 0; frame < frames; ++frame)
            {
                for (uint32_t ch = 0; ch < channels; ++ch)
                {
                    ChannelState& st = states[ch < m_channels ? ch : ch % m_channels];
                    const uint32_t pos = frame * channels + ch;
                    const float x = src[pos];
                    const float y = c.b0 * x
                        + c.b1 * st.x1
                        + c.b2 * st.x2
                        - c.a1 * st.y1
                        - c.a2 * st.y2;
                    st.x2 = st.x1;
                    st.x1 = x;
                    st.y2 = st.y1;
                    st.y1 = y;
                    output[pos] = y;
                }
            }
            src = output;
        }
    }
} // namespace DSP
