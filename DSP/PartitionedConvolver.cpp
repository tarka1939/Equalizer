#include "PartitionedConvolver.h"

#include "kiss_fftr.h"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace DSP
{
    PartitionedConvolver::PartitionedConvolver() noexcept = default;

    PartitionedConvolver::~PartitionedConvolver()
    {
        FreeFft();
    }

    void PartitionedConvolver::FreeFft() noexcept
    {
        if (m_fwdRt) { kiss_fftr_free(m_fwdRt); m_fwdRt = nullptr; }
        if (m_fwdControl) { kiss_fftr_free(m_fwdControl); m_fwdControl = nullptr; }
        if (m_inv) { kiss_fftr_free(m_inv); m_inv = nullptr; }
    }

    bool PartitionedConvolver::Prepare(uint32_t blockSize, uint32_t maxImpulseLength, uint32_t channels) noexcept
    {
        static_assert(sizeof(Complex) == sizeof(kiss_fft_cpx), "Complex/kiss_fft_cpx size mismatch");
        static_assert(alignof(Complex) <= alignof(kiss_fft_cpx), "Complex/kiss_fft_cpx alignment mismatch");

        if (blockSize == 0 || maxImpulseLength == 0 || channels == 0)
            return false;

        FreeFft();

        m_blockSize = blockSize;
        m_maxImpulseLength = maxImpulseLength;
        m_channels = channels;
        m_partitions = (maxImpulseLength + blockSize - 1) / blockSize;
        // N >= 2B holds a B-sample block convolved with a B-tap partition
        // (2B - 1 samples) without circular wraparound.
        m_fftSize = static_cast<uint32_t>(kiss_fftr_next_fast_size_real(static_cast<int>(2 * blockSize)));
        m_numBins = m_fftSize / 2 + 1;
        m_ringCapacity = kRingBlocks * blockSize;

        m_fwdRt = kiss_fftr_alloc(static_cast<int>(m_fftSize), 0, nullptr, nullptr);
        m_fwdControl = kiss_fftr_alloc(static_cast<int>(m_fftSize), 0, nullptr, nullptr);
        m_inv = kiss_fftr_alloc(static_cast<int>(m_fftSize), 1, nullptr, nullptr);
        if (!m_fwdRt || !m_fwdControl || !m_inv)
        {
            FreeFft();
            return false;
        }

        const size_t lineLen = static_cast<size_t>(m_partitions) * m_numBins;
        for (auto& slot : m_filter)
        {
            slot.spectra.assign(lineLen, Complex{0.0f, 0.0f});
            slot.used = 0;
        }
        m_activeFilter.store(0, std::memory_order_relaxed);
        m_padScratch.assign(m_fftSize, 0.0f);

        m_channelStates.clear();
        m_channelStates.resize(m_channels);
        for (auto& cs : m_channelStates)
        {
            cs.padded.assign(m_fftSize, 0.0f);
            cs.tail.assign(m_fftSize - m_blockSize, 0.0f);
            cs.staged.assign(m_blockSize, 0.0f);
            cs.line.assign(lineLen, Complex{0.0f, 0.0f});
            cs.acc.assign(m_numBins, Complex{0.0f, 0.0f});
            cs.timeOut.assign(m_fftSize, 0.0f);
            cs.outputRing.assign(m_ringCapacity, 0.0f);
        }
        m_lineHead = 0;
        m_stageFill = 0;
        m_ringRead = 0;
        m_ringWrite = 0;
        m_ringCount = 0;

        return SetIdentity();
    }

    bool PartitionedConvolver::SetImpulseResponse(const float* taps, uint32_t length) noexcept
    {
        if (!m_fwdControl || taps == nullptr || length == 0 || length > m_maxImpulseLength)
            return false;
        for (uint32_t i = 0; i < length; ++i)
            if (!std::isfinite(taps[i]))
                return false;

        const uint32_t inactive = 1u - m_activeFilter.load(std::memory_order_relaxed);
        FilterSlot& dst = m_filter[inactive];
        const uint32_t used = (length + m_blockSize - 1) / m_blockSize;
        const float scale = 1.0f / static_cast<float>(m_fftSize);

        for (uint32_t p = 0; p < used; ++p)
        {
            const uint32_t first = p * m_blockSize;
            const uint32_t n = std::min(m_blockSize, length - first);
            std::fill(m_padScratch.begin(), m_padScratch.end(), 0.0f);
            std::copy(taps + first, taps + first + n, m_padScratch.begin());
            Complex* spec = dst.spectra.data() + static_cast<size_t>(p) * m_numBins;
            kiss_fftr(m_fwdControl, m_padScratch.data(), reinterpret_cast<kiss_fft_cpx*>(spec));
            for (uint32_t k = 0; k < m_numBins; ++k)
            {
                spec[k].r *= scale;
                spec[k].i *= scale;
            }
        }
        // Partitions past `used` are never read while this slot is active.
        dst.used = used;

        m_activeFilter.store(inactive, std::memory_order_release);
        return true;
    }

    bool PartitionedConvolver::SetIdentity() noexcept
    {
        const float one = 1.0f;
        return SetImpulseResponse(&one, 1);
    }

    void PartitionedConvolver::Reset() noexcept
    {
        m_lineHead = 0;
        m_stageFill = 0;
        m_ringRead = 0;
        m_ringWrite = 0;
        m_ringCount = 0;
        for (auto& cs : m_channelStates)
        {
            std::fill(cs.padded.begin(), cs.padded.end(), 0.0f);
            std::fill(cs.tail.begin(), cs.tail.end(), 0.0f);
            std::fill(cs.staged.begin(), cs.staged.end(), 0.0f);
            std::fill(cs.line.begin(), cs.line.end(), Complex{0.0f, 0.0f});
            std::fill(cs.outputRing.begin(), cs.outputRing.end(), 0.0f);
        }
    }

    void PartitionedConvolver::ProcessOneBlock(ChannelState& cs, const FilterSlot& h, uint32_t head,
                                               uint32_t ringWritePos) noexcept
    {
        // 1. The new block, zero-padded to N (the zeros past B are written
        //    once, in Prepare(), and nothing else touches them).
        std::memcpy(cs.padded.data(), cs.staged.data(), m_blockSize * sizeof(float));

        // 2. Its spectrum into the delay line's newest slot.
        Complex* newest = cs.line.data() + static_cast<size_t>(head) * m_numBins;
        kiss_fftr(m_fwdRt, cs.padded.data(), reinterpret_cast<kiss_fft_cpx*>(newest));

        // 3. acc = sum_p line[head - p] * H_p.
        Complex* acc = cs.acc.data();
        std::fill(cs.acc.begin(), cs.acc.end(), Complex{0.0f, 0.0f});
        for (uint32_t p = 0; p < h.used; ++p)
        {
            const uint32_t slot = (head + m_partitions - p) % m_partitions;
            const Complex* x = cs.line.data() + static_cast<size_t>(slot) * m_numBins;
            const Complex* f = h.spectra.data() + static_cast<size_t>(p) * m_numBins;
            for (uint32_t k = 0; k < m_numBins; ++k)
            {
                acc[k].r += x[k].r * f[k].r - x[k].i * f[k].i;
                acc[k].i += x[k].r * f[k].i + x[k].i * f[k].r;
            }
        }

        // 4. Back to time. Every product is a B-sample block convolved with a
        //    B-tap partition, at most 2B - 1 <= N samples long, so nothing
        //    wraps around. The first B samples plus the tail carried from the
        //    previous blocks are this block's output; the rest is added to
        //    the tail for the next ones (overlap-add).
        kiss_fftri(m_inv, reinterpret_cast<const kiss_fft_cpx*>(acc), cs.timeOut.data());
        for (uint32_t i = 0; i < m_blockSize; ++i)
            cs.outputRing[(ringWritePos + i) % m_ringCapacity] = cs.timeOut[i] + cs.tail[i];
        // tail[j] <- timeOut[B + j] + tail[B + j]; reading ahead of the write
        // index, so in place is safe.
        const uint32_t tailLen = m_fftSize - m_blockSize;
        for (uint32_t j = 0; j < tailLen; ++j)
        {
            const float carried = (m_blockSize + j < tailLen) ? cs.tail[m_blockSize + j] : 0.0f;
            cs.tail[j] = cs.timeOut[m_blockSize + j] + carried;
        }
    }

    void PartitionedConvolver::Process(const float* input, float* output, uint32_t frames, uint32_t channels) noexcept
    {
        if (channels != m_channels || m_channelStates.empty())
            return;

        // Same staging as OverlapAdd::Process() (see the occupancy argument
        // there): one output frame per input frame, B - 1 leading zeros.
        for (uint32_t i = 0; i < frames; ++i)
        {
            for (uint32_t ch = 0; ch < channels; ++ch)
                m_channelStates[ch].staged[m_stageFill] = input[i * channels + ch];
            ++m_stageFill;

            if (m_stageFill == m_blockSize)
            {
                // One filter for the whole block on every channel, read once.
                const FilterSlot& h = m_filter[m_activeFilter.load(std::memory_order_acquire)];
                for (uint32_t ch = 0; ch < channels; ++ch)
                    ProcessOneBlock(m_channelStates[ch], h, m_lineHead, m_ringWrite);
                m_lineHead = (m_lineHead + 1) % m_partitions;
                m_ringWrite = (m_ringWrite + m_blockSize) % m_ringCapacity;
                m_ringCount += m_blockSize;
                m_stageFill = 0;
            }

            if (m_ringCount > 0)
            {
                for (uint32_t ch = 0; ch < channels; ++ch)
                    output[i * channels + ch] = m_channelStates[ch].outputRing[m_ringRead];
                m_ringRead = (m_ringRead + 1) % m_ringCapacity;
                --m_ringCount;
            }
            else
            {
                for (uint32_t ch = 0; ch < channels; ++ch)
                    output[i * channels + ch] = 0.0f;
            }
        }
    }
} // namespace DSP
