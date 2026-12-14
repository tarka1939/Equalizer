#pragma once
/*
 * ApoDsp.h — platform-agnostic per-block DSP for the Windows APO.
 *
 * Pulled out of Equalizer::APOProcess (Equalizer.cpp) so the gain/EQ/clamp
 * math can be unit tested without the Windows APO_CONNECTION_PROPERTY /
 * COM plumbing. This header has no Windows dependencies, so it also builds
 * and runs under the cross-platform CMake build (see Equalizer/tests/).
 */
#include "../DSP/EqPipeline.h"
#include "../DSP/Equalizer10Band.h"
#include "../DSP/FilterBank.h"
#include <cstdint>

namespace ApoDsp
{
    // Runs one processing block:
    //   1. out[i] = in[i] * gain            (preamp)
    //   2. eq.Process(out, out, frameCount, channels)   (in-place EQ)
    //   3. clamp out to [-1.0, 1.0]          (safety limiter for boosted EQ)
    //
    // `in` and `out` may point at the same buffer (in-place). Both must be
    // able to hold frameCount * channels floats. If frameCount == 0, `out`
    // is left untouched and 0 is returned.
    //
    // RT-safe: no allocation, no locking, no blocking calls.
    //
    // The APO runs a DSP::EqPipeline (an optional FIR, then a FilterBank:
    // any list of PK, LSC, HSC, LP, HP, BP, NO and AP biquads -- the engine
    // the daemon runs). The FilterBank and Equalizer10Band overloads are the
    // same block for the bare IIR engines, which tests compare it with.
    uint32_t ProcessBlock(const float* in, float* out, uint32_t frameCount,
                           uint32_t channels, float gain, DSP::EqPipeline& eq) noexcept;
    uint32_t ProcessBlock(const float* in, float* out, uint32_t frameCount,
                           uint32_t channels, float gain, DSP::FilterBank& eq) noexcept;
    uint32_t ProcessBlock(const float* in, float* out, uint32_t frameCount,
                           uint32_t channels, float gain, DSP::Equalizer10Band& eq) noexcept;

    // Copies frameCount interleaved frames of inChannels into outChannels:
    // channel c of the output is channel c of the input, and an output
    // channel the input does not have is silent (a stereo stream on a 4-channel
    // device plays on the front pair, as Windows' own upmix does without
    // speaker fill); input channels past outChannels are dropped. In the
    // stream slot the engine gives the APO the stream's channels in and the
    // device's out (Spotify's stereo on the MAYA44, 2026-12-14).
    // RT-safe. `in` and `out` must not overlap.
    void MapChannels(const float* in, uint32_t inChannels, float* out, uint32_t outChannels,
                     uint32_t frameCount) noexcept;
}
