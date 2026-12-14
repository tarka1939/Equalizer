#include "ApoDsp.h"

namespace ApoDsp
{
    namespace
    {
        template <class Eq>
        uint32_t Run(const float* in, float* out, uint32_t frameCount,
                     uint32_t channels, float gain, Eq& eq) noexcept
        {
            if (frameCount == 0)
                return 0;

            const uint32_t samples = frameCount * channels;

            // Basic gain (preamp).
            for (uint32_t i = 0; i < samples; ++i)
                out[i] = in[i] * gain;

            // EQ chain (in-place).
            eq.Process(out, out, frameCount, channels);

            // Safety clamp to avoid runaway clipping for boosted EQ settings.
            for (uint32_t i = 0; i < samples; ++i)
            {
                if (out[i] > 1.0f) out[i] = 1.0f;
                else if (out[i] < -1.0f) out[i] = -1.0f;
            }

            return frameCount;
        }
    }

    uint32_t ProcessBlock(const float* in, float* out, uint32_t frameCount,
                           uint32_t channels, float gain, DSP::EqPipeline& eq) noexcept
    {
        return Run(in, out, frameCount, channels, gain, eq);
    }

    uint32_t ProcessBlock(const float* in, float* out, uint32_t frameCount,
                           uint32_t channels, float gain, DSP::FilterBank& eq) noexcept
    {
        return Run(in, out, frameCount, channels, gain, eq);
    }

    uint32_t ProcessBlock(const float* in, float* out, uint32_t frameCount,
                           uint32_t channels, float gain, DSP::Equalizer10Band& eq) noexcept
    {
        return Run(in, out, frameCount, channels, gain, eq);
    }

    void MapChannels(const float* in, uint32_t inChannels, float* out, uint32_t outChannels,
                     uint32_t frameCount) noexcept
    {
        for (uint32_t f = 0; f < frameCount; ++f)
        {
            const float* src = in + static_cast<size_t>(f) * inChannels;
            float* dst = out + static_cast<size_t>(f) * outChannels;
            for (uint32_t c = 0; c < outChannels; ++c)
                dst[c] = c < inChannels ? src[c] : 0.0f;
        }
    }
}
