#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <vector>

// See OverlapAdd.h: KissFFT's C API stays inside the .cpp.
extern "C" {
    struct kiss_fftr_state;
    typedef struct kiss_fftr_state* kiss_fftr_cfg;
}

namespace DSP
{
    // Uniformly partitioned FFT convolution, overlap-save variant ("UPOLS"):
    // a proof of concept, not in the signal path. It was EqPipeline's FIR
    // stage until PartitionedConvolver went to overlap-add (the method the
    // thesis supervisor recommended); the two cost the same -- one forward
    // and one inverse 2B-point FFT and P spectral multiply-adds per block --
    // and give the same output (the PartitionedConvolver tests run on this
    // class too, and compare the two). It differs only in the bookkeeping:
    // it keeps the last N input samples and throws away the start of each
    // inverse FFT, where overlap-add zero-pads the input and adds a tail.
    // A filter swap takes effect on the very next output block here; in the
    // overlap-add version the old filter's tail is still added to that one
    // block.
    //
    // Why not OverlapAdd: OverlapAdd transforms each block with one FFT of
    // at least blockSize + maxImpulseLength - 1 points, so its cost per
    // block grows with the longest filter it may ever hold, and a 65k-tap
    // filter would need a 65k-point FFT per 256-frame block. Here the
    // filter is cut into P = ceil(M / B) partitions of B taps, each
    // transformed once (non-RT) at N >= 2B points. Per block and channel the
    // RT path does one forward FFT, P complex multiply-adds over N/2 + 1
    // bins, and one inverse FFT, so the work grows linearly with the filter
    // instead of with its FFT, and the latency stays B - 1 frames whatever
    // the filter's length -- the same interface, latency and output as
    // OverlapAdd, which is kept for its tests and as the reference.
    //
    // Per block (B new input frames, per channel):
    //   1. The time window holds the last N input samples (newest last); it
    //      is shifted by B and the new block appended.
    //   2. Its forward FFT is written into the delay line's next slot, so
    //      the line holds the spectra of the last P windows.
    //   3. acc = sum over p < P of line[newest - p] * H_p.
    //   4. The inverse FFT of acc; its last B samples are the block's output
    //      (overlap-save: with partitions of B taps and N >= 2B the last
    //      N - B + 1 >= B samples have no circular wraparound).
    // H_p is the FFT of taps [pB, pB + B), zero-padded to N and pre-scaled
    // by 1/N (KissFFT is unnormalised; OverlapAdd.cpp derives the scaling).
    //
    // RT-safety: as OverlapAdd. Prepare() allocates everything; Process()
    // and Reset() never allocate, lock or block; SetImpulseResponse() does
    // not allocate but runs P forward FFTs, so it is non-RT, and it is safe
    // concurrently with Process(): the filter is double-buffered and
    // published with one atomic store of the slot index, the slot's
    // partition count written before it. The same caveat as OverlapAdd's:
    // two SetImpulseResponse() calls inside one block reuse the slot the RT
    // thread may be reading. Every FFT size is from
    // kiss_fftr_next_fast_size_real(), so KissFFT never takes its
    // allocating generic-radix path (see OverlapAdd.h).
    class PartitionedConvolverOls
    {
    public:
        PartitionedConvolverOls() noexcept;
        ~PartitionedConvolverOls();

        PartitionedConvolverOls(const PartitionedConvolverOls&) = delete;
        PartitionedConvolverOls& operator=(const PartitionedConvolverOls&) = delete;

        // Non-RT. blockSize B (the partition length and the latency + 1),
        // maxImpulseLength M (fixes P), channels. False if any is 0.
        // Installs the identity filter on success.
        bool Prepare(uint32_t blockSize, uint32_t maxImpulseLength, uint32_t channels) noexcept;

        // Non-RT (P FFTs). 1 <= length <= maxImpulseLength, every tap finite;
        // otherwise false and the installed filter is unchanged. The same
        // filter runs on every channel. Only ceil(length / B) partitions are
        // multiplied per block, so a short filter costs what it needs.
        bool SetImpulseResponse(const float* taps, uint32_t length) noexcept;

        // Non-RT. The identity ([1]) -- passthrough after the block latency.
        bool SetIdentity() noexcept;

        // RT-safe. Clears the input history, delay line and pending output;
        // keeps the filter.
        void Reset() noexcept;

        // RT-safe. Interleaved; any frame count per call; in-place allowed;
        // `channels` must equal Prepare()'s, otherwise a no-op.
        void Process(const float* input, float* output, uint32_t frames, uint32_t channels) noexcept;

        uint32_t GetLatencySamples() const noexcept { return m_blockSize > 0 ? m_blockSize - 1 : 0; }

        uint32_t BlockSize() const noexcept { return m_blockSize; }
        uint32_t FftSize() const noexcept { return m_fftSize; }
        uint32_t Partitions() const noexcept { return m_partitions; }
        uint32_t MaxImpulseLength() const noexcept { return m_maxImpulseLength; }

    private:
        struct Complex { float r; float i; };   // layout of kiss_fft_cpx; static_assert'd in the .cpp

        struct FilterSlot
        {
            std::vector<Complex> spectra;   // m_partitions * m_numBins, partition-major
            uint32_t used = 0;              // partitions holding nonzero taps
        };

        struct ChannelState
        {
            std::vector<float> window;      // N; the last N input samples, newest last
            std::vector<float> staged;      // B; this block's input as it arrives
            std::vector<Complex> line;      // m_partitions * m_numBins; spectra of the last P windows
            std::vector<Complex> acc;       // m_numBins
            std::vector<float> timeOut;     // N; inverse FFT of acc
            std::vector<float> outputRing;  // kRingBlocks * B
        };

        static constexpr uint32_t kRingBlocks = 4;

        uint32_t m_blockSize = 0;
        uint32_t m_fftSize = 0;
        uint32_t m_numBins = 0;
        uint32_t m_partitions = 0;
        uint32_t m_maxImpulseLength = 0;
        uint32_t m_channels = 0;
        uint32_t m_ringCapacity = 0;

        uint32_t m_lineHead = 0;     // slot of the newest window spectrum
        uint32_t m_stageFill = 0;
        uint32_t m_ringRead = 0;
        uint32_t m_ringWrite = 0;
        uint32_t m_ringCount = 0;

        kiss_fftr_cfg m_fwdRt = nullptr;
        kiss_fftr_cfg m_fwdControl = nullptr;
        kiss_fftr_cfg m_inv = nullptr;

        FilterSlot m_filter[2];
        std::atomic<uint32_t> m_activeFilter{0};
        std::vector<float> m_padScratch;     // N, for SetImpulseResponse()

        std::vector<ChannelState> m_channelStates;

        void ProcessOneBlock(ChannelState& cs, const FilterSlot& h, uint32_t head, uint32_t ringWritePos) noexcept;
        void FreeFft() noexcept;
    };
} // namespace DSP
