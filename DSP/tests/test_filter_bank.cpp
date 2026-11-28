/*
 * test_filter_bank.cpp -- Unit tests for DSP::FilterBank, the arbitrary
 * PK/LSC/HSC biquad list that replaces the fixed 10-band cascade.
 *
 * Two kinds of check:
 *   - bit-exact against Equalizer10Band for a 10-band peaking curve, so the
 *     legacy path is unchanged by the switch;
 *   - measured with sines against the magnitudes CurveGen's own model
 *     (curvegen/layers.py::filter_response_db) predicts, so the engine and
 *     the EQ project agree on what a filter list sounds like.
 *
 * Same hand-rolled framework as the other DSP tests.
 */
#include "../FilterBank.h"
#include "../Equalizer10Band.h"

#include <array>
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
#define CHECK_NEAR(a, b, tol) Check(std::fabs((a) - (b)) <= (tol), \
    #a " ~= " #b, __FILE__, __LINE__)
#define RUN_TEST(fn) do { g_currentTest = #fn; fn(); } while (0)

constexpr float kSr = 48000.0f;
constexpr uint32_t kCh = 2;

using DSP::FilterBank;
using DSP::FilterSpec;
using DSP::FilterType;

FilterSpec Spec(FilterType t, float fc, float q, float g, bool on = true) {
    FilterSpec s;
    s.type = t; s.fc = fc; s.q = q; s.gainDb = g; s.enabled = on;
    return s;
}

std::vector<float> Noise(uint32_t frames, uint32_t channels, uint32_t seed) {
    std::vector<float> v(static_cast<size_t>(frames) * channels);
    std::mt19937 rng(seed);
    std::uniform_real_distribution<float> d(-0.5f, 0.5f);
    for (auto& s : v) s = d(rng);
    return v;
}

// Gain in dB the bank applies to a sine at `hz`: one second of stereo sine,
// RMS of the second half (an integer number of cycles for the frequencies
// used here) against the input's.
double MeasureDb(FilterBank& bank, double hz) {
    const uint32_t frames = static_cast<uint32_t>(kSr);
    std::vector<float> buf(static_cast<size_t>(frames) * kCh);
    const double pi = 3.14159265358979323846;
    for (uint32_t i = 0; i < frames; ++i) {
        const float x = static_cast<float>(0.25 * std::sin(2.0 * pi * hz * i / kSr));
        buf[i * kCh] = x;
        buf[i * kCh + 1] = x;
    }
    std::vector<float> in = buf;
    bank.Reset();
    bank.Process(buf.data(), buf.data(), frames, kCh);
    double eIn = 0.0, eOut = 0.0;
    for (uint32_t i = frames / 2; i < frames; ++i) {
        eIn += static_cast<double>(in[i * kCh]) * in[i * kCh];
        eOut += static_cast<double>(buf[i * kCh]) * buf[i * kCh];
    }
    return 10.0 * std::log10(eOut / eIn);
}

// ── Tests ─────────────────────────────────────────────────────────────────

void Unprepared_IsPassthrough() {
    FilterBank bank;
    const FilterSpec s = Spec(FilterType::Peaking, 1000, 1, 6);
    CHECK(bank.SetFilters(&s, 1));
    auto in = Noise(64, kCh, 1);
    std::vector<float> out(in.size(), 99.0f);
    bank.Process(in.data(), out.data(), 64, kCh);
    for (size_t i = 0; i < in.size(); ++i) CHECK(out[i] == in[i]);
}

void Empty_IsPassthrough() {
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    CHECK(bank.GetActiveCount() == 0);
    auto in = Noise(64, kCh, 2);
    std::vector<float> out(in.size(), 99.0f);
    bank.Process(in.data(), out.data(), 64, kCh);
    for (size_t i = 0; i < in.size(); ++i) CHECK(out[i] == in[i]);
}

void PeakingBands_BitIdenticalToEqualizer10Band() {
    const std::array<float, 10> centres = { 31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000 };
    const std::array<float, 10> gains = { 3, -2, 1.5f, 0, -4, 2, 0.5f, -1, 6, -3 };

    FilterBank bank;
    bank.Prepare(kSr, kCh);
    CHECK(bank.SetPeakingBands(centres.data(), gains.data(), 10, 0.9f));

    DSP::Equalizer10Band ref;
    ref.Prepare(kSr, kCh);
    ref.SetBandsPeaking(centres, gains, 0.9f);

    auto in = Noise(777, kCh, 3);
    std::vector<float> a(in.size()), b(in.size());
    bank.Process(in.data(), a.data(), 777, kCh);
    ref.Process(in.data(), b.data(), 777, kCh);
    for (size_t i = 0; i < in.size(); ++i) CHECK(a[i] == b[i]);
}

void InPlace_MatchesOutOfPlace() {
    const FilterSpec specs[] = {
        Spec(FilterType::LowShelf, 100, 0.7f, 5),
        Spec(FilterType::Peaking, 2500, 3, -6),
    };
    FilterBank x, y;
    x.Prepare(kSr, kCh); y.Prepare(kSr, kCh);
    CHECK(x.SetFilters(specs, 2)); CHECK(y.SetFilters(specs, 2));
    auto in = Noise(300, kCh, 4);
    std::vector<float> out(in.size());
    std::vector<float> inplace = in;
    x.Process(in.data(), out.data(), 300, kCh);
    y.Process(inplace.data(), inplace.data(), 300, kCh);
    for (size_t i = 0; i < in.size(); ++i) CHECK(out[i] == inplace[i]);
}

void Response_MatchesCurveGenModel() {
    // PK 1 kHz +6 dB Q 2, LSC 80 Hz +4 dB Q 0.7, HSC 8 kHz -3 dB Q 0.7 at
    // 48 kHz. Expected values from curvegen.layers.filter_response_db,
    // summed over the three filters.
    const FilterSpec specs[] = {
        Spec(FilterType::Peaking, 1000, 2, 6),
        Spec(FilterType::LowShelf, 80, 0.7f, 4),
        Spec(FilterType::HighShelf, 8000, 0.7f, -3),
    };
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    CHECK(bank.SetFilters(specs, 3));
    CHECK(bank.GetActiveCount() == 3);
    CHECK_NEAR(MeasureDb(bank, 50), 3.4429, 0.02);
    CHECK_NEAR(MeasureDb(bank, 200), 0.1844, 0.02);
    CHECK_NEAR(MeasureDb(bank, 1000), 5.9994, 0.02);
    CHECK_NEAR(MeasureDb(bank, 3000), 0.1632, 0.02);
    CHECK_NEAR(MeasureDb(bank, 12000), -2.6743, 0.02);
}

void Shelves_ReachTheirGainAwayFromFc() {
    FilterBank lo, hi;
    lo.Prepare(kSr, kCh); hi.Prepare(kSr, kCh);
    const FilterSpec l = Spec(FilterType::LowShelf, 200, 0.707f, 6);
    const FilterSpec h = Spec(FilterType::HighShelf, 2000, 0.707f, -6);
    CHECK(lo.SetFilters(&l, 1));
    CHECK(hi.SetFilters(&h, 1));
    CHECK_NEAR(MeasureDb(lo, 20), 6.0, 0.1);
    CHECK_NEAR(MeasureDb(lo, 6000), 0.0, 0.05);
    CHECK_NEAR(MeasureDb(hi, 20000), -6.0, 0.15);
    CHECK_NEAR(MeasureDb(hi, 100), 0.0, 0.05);
}

void DisabledFilters_AreKeptButNotRun() {
    const FilterSpec specs[] = {
        Spec(FilterType::Peaking, 1000, 2, 6, false),
        Spec(FilterType::Peaking, 4000, 2, -6, true),
    };
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    CHECK(bank.SetFilters(specs, 2));
    CHECK(bank.GetFilterCount() == 2);
    CHECK(bank.GetActiveCount() == 1);
    CHECK(bank.GetFilters()[0].enabled == false);
    CHECK_NEAR(MeasureDb(bank, 1000), 0.0, 0.3);   // only the 4 kHz skirt
    CHECK_NEAR(MeasureDb(bank, 4000), -6.0, 0.02);
}

void InvalidLists_AreRejectedAndChangeNothing() {
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    const FilterSpec good = Spec(FilterType::Peaking, 1000, 2, 6);
    CHECK(bank.SetFilters(&good, 1));

    const float nan = std::numeric_limits<float>::quiet_NaN();
    const float inf = std::numeric_limits<float>::infinity();
    const FilterSpec bad[] = {
        Spec(FilterType::Peaking, nan, 1, 1),
        Spec(FilterType::Peaking, 100, nan, 1),
        Spec(FilterType::Peaking, 100, 1, inf),
        Spec(FilterType::Peaking, 0, 1, 1),
        Spec(FilterType::Peaking, -5, 1, 1),
        Spec(FilterType::LowShelf, 100, 0, 1),
        Spec(FilterType::HighShelf, 100, -1, 1),
        Spec(static_cast<FilterType>(7), 100, 1, 1),
        Spec(FilterType::Peaking, 100, 1, 1e6f),   // pow overflows
    };
    for (const auto& b : bad) {
        const FilterSpec list[] = { Spec(FilterType::Peaking, 500, 1, 1), b };
        CHECK(!bank.SetFilters(list, 2));
    }
    CHECK(!bank.SetFilters(nullptr, 1));
    std::vector<FilterSpec> tooMany(FilterBank::kMaxFilters + 1, good);
    CHECK(!bank.SetFilters(tooMany.data(), static_cast<uint32_t>(tooMany.size())));

    CHECK(bank.GetFilterCount() == 1);
    CHECK(bank.GetActiveCount() == 1);
    CHECK_NEAR(MeasureDb(bank, 1000), 6.0, 0.02);
}

void MaxFilters_AllRun() {
    // kMaxFilters filters of +0.1 dB at 1 kHz add up to +12.8 dB there.
    std::vector<FilterSpec> list(FilterBank::kMaxFilters, Spec(FilterType::Peaking, 1000, 1, 0.1f));
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    CHECK(bank.SetFilters(list.data(), static_cast<uint32_t>(list.size())));
    CHECK(bank.GetActiveCount() == FilterBank::kMaxFilters);
    CHECK_NEAR(MeasureDb(bank, 1000), 0.1 * FilterBank::kMaxFilters, 0.05);
}

void EmptyList_ClearsTheCurve() {
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    const FilterSpec s = Spec(FilterType::Peaking, 1000, 2, 6);
    CHECK(bank.SetFilters(&s, 1));
    CHECK(bank.SetFilters(nullptr, 0));
    CHECK(bank.GetFilterCount() == 0);
    CHECK(bank.GetActiveCount() == 0);
    auto in = Noise(32, kCh, 5);
    std::vector<float> out(in.size());
    bank.Process(in.data(), out.data(), 32, kCh);
    for (size_t i = 0; i < in.size(); ++i) CHECK(out[i] == in[i]);
}

void RePrepare_RedesignsForTheNewRate() {
    const FilterSpec specs[] = {
        Spec(FilterType::Peaking, 3000, 4, 8),
        Spec(FilterType::HighShelf, 9000, 0.7f, -4),
    };
    FilterBank moved, fresh;
    moved.Prepare(48000.0f, kCh);
    CHECK(moved.SetFilters(specs, 2));
    moved.Prepare(44100.0f, kCh);

    fresh.Prepare(44100.0f, kCh);
    CHECK(fresh.SetFilters(specs, 2));

    auto in = Noise(500, kCh, 6);
    std::vector<float> a(in.size()), b(in.size());
    moved.Process(in.data(), a.data(), 500, kCh);
    fresh.Process(in.data(), b.data(), 500, kCh);
    for (size_t i = 0; i < in.size(); ++i) CHECK(a[i] == b[i]);
}

void Channels_AreFilteredIndependently() {
    // A different signal in each channel must come out as if each had been
    // filtered alone: no shared history across channels.
    const FilterSpec s = Spec(FilterType::Peaking, 700, 1.5f, 5);
    FilterBank stereo, monoL, monoR;
    stereo.Prepare(kSr, 2); monoL.Prepare(kSr, 1); monoR.Prepare(kSr, 1);
    CHECK(stereo.SetFilters(&s, 1)); CHECK(monoL.SetFilters(&s, 1)); CHECK(monoR.SetFilters(&s, 1));
    auto l = Noise(200, 1, 7), r = Noise(200, 1, 8);
    std::vector<float> st(400);
    for (int i = 0; i < 200; ++i) { st[2 * i] = l[i]; st[2 * i + 1] = r[i]; }
    stereo.Process(st.data(), st.data(), 200, 2);
    monoL.Process(l.data(), l.data(), 200, 1);
    monoR.Process(r.data(), r.data(), 200, 1);
    for (int i = 0; i < 200; ++i) {
        CHECK(st[2 * i] == l[i]);
        CHECK(st[2 * i + 1] == r[i]);
    }
}

void DesignBiquad_PeakingMatchesBiquadSetPeaking() {
    // Same coefficients as Biquad::SetPeaking, including its clamps: probe
    // through a one-filter bank against a Biquad at an Fc past Nyquist and
    // a tiny Q.
    const float cases[][3] = { { 1000, 1, 6 }, { 30000, 2, -3 }, { 0.5f, 0.0001f, 2 } };
    for (const auto& c : cases) {
        DSP::Biquad bq;
        bq.Prepare(kSr, 1);
        bq.SetPeaking(c[0], c[1], c[2]);
        FilterBank bank;
        bank.Prepare(kSr, 1);
        const FilterSpec s = Spec(FilterType::Peaking, c[0], c[1], c[2]);
        CHECK(bank.SetFilters(&s, 1));
        auto in = Noise(100, 1, 9);
        std::vector<float> a(100), b(100);
        bank.Process(in.data(), a.data(), 100, 1);
        bq.Process(in.data(), b.data(), 100, 1);
        for (int i = 0; i < 100; ++i) CHECK(a[i] == b[i]);
    }
}

} // namespace

int main() {
    RUN_TEST(Unprepared_IsPassthrough);
    RUN_TEST(Empty_IsPassthrough);
    RUN_TEST(PeakingBands_BitIdenticalToEqualizer10Band);
    RUN_TEST(InPlace_MatchesOutOfPlace);
    RUN_TEST(Response_MatchesCurveGenModel);
    RUN_TEST(Shelves_ReachTheirGainAwayFromFc);
    RUN_TEST(DisabledFilters_AreKeptButNotRun);
    RUN_TEST(InvalidLists_AreRejectedAndChangeNothing);
    RUN_TEST(MaxFilters_AllRun);
    RUN_TEST(EmptyList_ClearsTheCurve);
    RUN_TEST(RePrepare_RedesignsForTheNewRate);
    RUN_TEST(Channels_AreFilteredIndependently);
    RUN_TEST(DesignBiquad_PeakingMatchesBiquadSetPeaking);

    std::printf("%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
