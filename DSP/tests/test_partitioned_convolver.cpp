/*
 * test_partitioned_convolver.cpp -- unit tests for DSP::PartitionedConvolver
 * (the FIR stage of EqPipeline), in the style of test_overlap_add.cpp.
 *
 * The central check is the same as OverlapAdd's: whatever the filter length
 * and however the caller chops the input, the output must equal direct
 * time-domain convolution delayed by exactly B - 1 frames. On top of that it
 * must match OverlapAdd itself (the engine it replaced), and a filter much
 * longer than one block -- the reason it exists -- must work.
 *
 * The same file is built twice: partitioned_convolver_tests runs it on
 * PartitionedConvolver (overlap-add, the signal path) and also compares that
 * with the overlap-save proof of concept; partitioned_convolver_ols_tests
 * defines CONVOLVER as PartitionedConvolverOls and runs everything on it.
 */
#include "../PartitionedConvolver.h"
#include "../PartitionedConvolverOls.h"
#include "../OverlapAdd.h"

#ifndef CONVOLVER
#define CONVOLVER PartitionedConvolver
#define CONVOLVER_IS_OLA 1
#endif
#define STR2(x) #x
#define STR(x) STR2(x)

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <limits>
#include <random>
#include <vector>

namespace {

int g_checks = 0;
int g_failures = 0;
const char* g_currentTest = "";

void Check(bool cond, const char* expr, const char* file, int line) {
    ++g_checks;
    if (!cond) {
        ++g_failures;
        std::fprintf(stderr, "[FAIL] %s: %s (%s:%d)\n", g_currentTest, expr, file, line);
    }
}

#define CHECK(cond) Check((cond), #cond, __FILE__, __LINE__)
#define RUN_TEST(fn) do { g_currentTest = #fn; fn(); } while (0)

std::vector<float> Signal(uint32_t n, uint32_t seed) {
    std::vector<float> v(n);
    std::mt19937 rng(seed);
    std::uniform_real_distribution<float> dist(-1.0f, 1.0f);
    for (auto& s : v) s = dist(rng);
    return v;
}

// A decaying random filter, like a real correction FIR: most energy early.
std::vector<float> Filter(uint32_t n, uint32_t seed) {
    auto h = Signal(n, seed);
    for (uint32_t i = 0; i < n; ++i)
        h[i] *= std::exp(-4.0f * static_cast<float>(i) / static_cast<float>(n)) * 0.2f;
    return h;
}

// Direct convolution in double -- the ground truth.
std::vector<double> Direct(const std::vector<float>& x, const std::vector<float>& h) {
    std::vector<double> y(x.size() + h.size() - 1, 0.0);
    for (size_t n = 0; n < x.size(); ++n)
        for (size_t k = 0; k < h.size(); ++k)
            y[n + k] += static_cast<double>(x[n]) * h[k];
    return y;
}

template <class Conv>
std::vector<float> RunChunked(Conv& c, const std::vector<float>& x, const std::vector<uint32_t>& chunks) {
    std::vector<float> out(x.size());
    size_t pos = 0, idx = 0;
    while (pos < x.size()) {
        uint32_t n = chunks.empty() ? static_cast<uint32_t>(x.size()) : chunks[idx++ % chunks.size()];
        n = static_cast<uint32_t>(std::min<size_t>(std::max<uint32_t>(n, 1), x.size() - pos));
        c.Process(x.data() + pos, out.data() + pos, n, 1);
        pos += n;
    }
    return out;
}

// Worst |out[n] - ref[n - latency]| over the whole output, relative to the
// reference's peak (float FFT rounding grows with the partition count).
double WorstRelativeError(const std::vector<float>& out, const std::vector<double>& ref, uint32_t latency) {
    double peak = 1e-12, worst = 0.0;
    for (double v : ref) peak = std::max(peak, std::fabs(v));
    for (size_t n = 0; n < out.size(); ++n) {
        const double want = n >= latency && n - latency < ref.size() ? ref[n - latency] : 0.0;
        worst = std::max(worst, std::fabs(out[n] - want));
    }
    return worst / peak;
}

void PrepareRejectsZeros() {
    DSP::CONVOLVER c;
    CHECK(!c.Prepare(0, 16, 1));
    CHECK(!c.Prepare(16, 0, 1));
    CHECK(!c.Prepare(16, 16, 0));
    CHECK(c.Prepare(256, 65536, 2));
    CHECK(c.Partitions() == 256);
    CHECK(c.FftSize() >= 512);
    CHECK(c.GetLatencySamples() == 255);
}

void IdentityAfterPrepare_IsPureDelay() {
    DSP::CONVOLVER c;
    CHECK(c.Prepare(64, 1000, 1));
    auto x = Signal(1000, 1);
    auto y = RunChunked(c, x, {});
    for (uint32_t n = 0; n < 63; ++n) CHECK(y[n] == 0.0f);
    double worst = 0.0;
    for (size_t n = 63; n < y.size(); ++n) worst = std::max(worst, std::fabs(double(y[n]) - x[n - 63]));
    CHECK(worst < 1e-6);
}

// Lengths around the partition boundaries, a long one, and the irregular
// chunking a real host does.
void MatchesDirectConvolution_AtEveryLength() {
    const uint32_t B = 64;
    const uint32_t lengths[] = {1, B - 1, B, B + 1, 3 * B + 7, 2000};
    const std::vector<std::vector<uint32_t>> chunkings = {{}, {1}, {7, 64, 13, 200, 1}, {64}, {480}};
    for (uint32_t len : lengths) {
        for (const auto& chunks : chunkings) {
            DSP::CONVOLVER c;
            CHECK(c.Prepare(B, 2048, 1));
            auto h = Filter(len, len);
            CHECK(c.SetImpulseResponse(h.data(), len));
            auto x = Signal(6000, 2);
            auto y = RunChunked(c, x, chunks);
            const double err = WorstRelativeError(y, Direct(x, h), B - 1);
            if (err >= 1e-5)
                std::fprintf(stderr, "  len %u chunks %zu: rel err %.3g\n", len, chunks.size(), err);
            CHECK(err < 1e-5);
        }
    }
}

// The point of the class: a filter far longer than a block, at the APO's
// block size. 20000 taps = 79 partitions of 256.
void LongFilter_ManyPartitions() {
    DSP::CONVOLVER c;
    CHECK(c.Prepare(256, 65536, 1));
    auto h = Filter(20000, 9);
    CHECK(c.SetImpulseResponse(h.data(), 20000));
    auto x = Signal(30000, 3);
    auto y = RunChunked(c, x, {441, 480, 1024});
    const double err = WorstRelativeError(y, Direct(x, h), 255);
    std::printf("  20000 taps / B=256: worst relative error %.3g\n", err);
    CHECK(err < 1e-5);
}

// Same output as OverlapAdd at the same block size, so swapping engines in
// EqPipeline changes nothing a listener could hear.
void MatchesOverlapAdd() {
    DSP::CONVOLVER c;
    DSP::OverlapAdd o;
    CHECK(c.Prepare(256, 4096, 1));
    CHECK(o.Prepare(256, 4096, 1));
    auto h = Filter(4096, 5);
    CHECK(c.SetImpulseResponse(h.data(), 4096));
    CHECK(o.SetImpulseResponse(h.data(), 4096));
    auto x = Signal(20000, 4);
    auto yc = RunChunked(c, x, {480});
    auto yo = RunChunked(o, x, {480});
    CHECK(c.GetLatencySamples() == o.GetLatencySamples());
    double worst = 0.0;
    for (size_t n = 0; n < x.size(); ++n) worst = std::max(worst, std::fabs(double(yc[n]) - yo[n]));
    CHECK(worst < 1e-5);
}

#ifdef CONVOLVER_IS_OLA
// Overlap-add (the signal path) and overlap-save (the proof of concept)
// compute the same convolution, so their outputs agree sample for sample
// up to float rounding, with the same latency.
void MatchesOverlapSave() {
    DSP::PartitionedConvolver a;
    DSP::PartitionedConvolverOls s;
    CHECK(a.Prepare(256, 65536, 1));
    CHECK(s.Prepare(256, 65536, 1));
    auto h = Filter(20000, 14);
    CHECK(a.SetImpulseResponse(h.data(), 20000));
    CHECK(s.SetImpulseResponse(h.data(), 20000));
    auto x = Signal(30000, 15);
    auto ya = RunChunked(a, x, {441, 480});
    auto ys = RunChunked(s, x, {1024, 7});
    CHECK(a.GetLatencySamples() == s.GetLatencySamples());
    double peak = 1e-12, worst = 0.0;
    for (size_t n = 0; n < x.size(); ++n) {
        peak = std::max(peak, std::fabs(double(ys[n])));
        worst = std::max(worst, std::fabs(double(ya[n]) - ys[n]));
    }
    std::printf("  overlap-add vs overlap-save, 20000 taps: worst relative difference %.3g\n", worst / peak);
    CHECK(worst / peak < 1e-5);
}
#endif

void Multichannel_SameFilterOnEachChannel() {
    const uint32_t ch = 3, frames = 5000, B = 128;
    DSP::CONVOLVER c;
    CHECK(c.Prepare(B, 1000, ch));
    auto h = Filter(900, 6);
    CHECK(c.SetImpulseResponse(h.data(), 900));
    std::vector<std::vector<float>> xs;
    std::vector<float> inter(frames * ch), out(frames * ch);
    for (uint32_t k = 0; k < ch; ++k) xs.push_back(Signal(frames, 10 + k));
    for (uint32_t n = 0; n < frames; ++n)
        for (uint32_t k = 0; k < ch; ++k) inter[n * ch + k] = xs[k][n];
    // In place, in odd chunks.
    out = inter;
    uint32_t pos = 0, step = 37;
    while (pos < frames) {
        const uint32_t n = std::min(step, frames - pos);
        c.Process(out.data() + pos * ch, out.data() + pos * ch, n, ch);
        pos += n;
        step = step == 37 ? 300 : 37;
    }
    for (uint32_t k = 0; k < ch; ++k) {
        std::vector<float> y(frames);
        for (uint32_t n = 0; n < frames; ++n) y[n] = out[n * ch + k];
        CHECK(WorstRelativeError(y, Direct(xs[k], h), B - 1) < 1e-5);
    }
    // A wrong channel count is a no-op, not a crash.
    std::vector<float> probe(10, 1.0f);
    c.Process(probe.data(), probe.data(), 5, 2);
    CHECK(probe[0] == 1.0f);
}

void RejectsBadFilters_AndKeepsTheOldOne() {
    DSP::CONVOLVER c;
    CHECK(c.Prepare(32, 100, 1));
    std::vector<float> h(101, 0.1f);
    CHECK(!c.SetImpulseResponse(h.data(), 101));   // longer than Prepare()'s max
    CHECK(!c.SetImpulseResponse(h.data(), 0));
    CHECK(!c.SetImpulseResponse(nullptr, 4));
    h[3] = std::numeric_limits<float>::quiet_NaN();
    CHECK(!c.SetImpulseResponse(h.data(), 10));
    h[3] = std::numeric_limits<float>::infinity();
    CHECK(!c.SetImpulseResponse(h.data(), 10));
    // Still the identity.
    auto x = Signal(500, 7);
    auto y = RunChunked(c, x, {});
    double worst = 0.0;
    for (size_t n = 31; n < y.size(); ++n) worst = std::max(worst, std::fabs(double(y[n]) - x[n - 31]));
    CHECK(worst < 1e-6);
}

// A long filter replaced by a short one: the short one must not inherit the
// long one's tail partitions (only `used` partitions are multiplied).
void HotSwap_LongToShort_LeavesNoTail() {
    const uint32_t B = 64;
    DSP::CONVOLVER c;
    CHECK(c.Prepare(B, 4000, 1));
    auto longH = Filter(4000, 8);
    CHECK(c.SetImpulseResponse(longH.data(), 4000));
    auto warm = Signal(3000, 9);
    RunChunked(c, warm, {100});
    const float two = 2.0f;
    CHECK(c.SetImpulseResponse(&two, 1));
    // Feed silence, then an impulse well after the old filter's whole length
    // has passed through: the output is then exactly 2x the impulse.
    std::vector<float> x(12000, 0.0f);
    x[6000] = 1.0f;
    auto y = RunChunked(c, x, {100});
    double tail = 0.0;
    for (size_t n = 6000; n < y.size(); ++n)
        if (n != 6000 + B - 1) tail = std::max(tail, std::fabs(double(y[n])));
    CHECK(std::fabs(y[6000 + B - 1] - 2.0f) < 1e-5f);
    CHECK(tail < 1e-5);
}

void Reset_ClearsHistory_KeepsFilter() {
    const uint32_t B = 64;
    DSP::CONVOLVER c;
    CHECK(c.Prepare(B, 500, 1));
    auto h = Filter(500, 11);
    CHECK(c.SetImpulseResponse(h.data(), 500));
    auto noise = Signal(1000, 12);
    RunChunked(c, noise, {50});
    c.Reset();
    auto x = Signal(3000, 13);
    auto y = RunChunked(c, x, {77});
    CHECK(WorstRelativeError(y, Direct(x, h), B - 1) < 1e-5);
}

} // namespace

int main() {
    RUN_TEST(PrepareRejectsZeros);
    RUN_TEST(IdentityAfterPrepare_IsPureDelay);
    RUN_TEST(MatchesDirectConvolution_AtEveryLength);
    RUN_TEST(LongFilter_ManyPartitions);
    RUN_TEST(MatchesOverlapAdd);
#ifdef CONVOLVER_IS_OLA
    RUN_TEST(MatchesOverlapSave);
#endif
    RUN_TEST(Multichannel_SameFilterOnEachChannel);
    RUN_TEST(RejectsBadFilters_AndKeepsTheOldOne);
    RUN_TEST(HotSwap_LongToShort_LeavesNoTail);
    RUN_TEST(Reset_ClearsHistory_KeepsFilter);
    std::printf("%s tests: %d checks, %d failures\n", STR(CONVOLVER), g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
