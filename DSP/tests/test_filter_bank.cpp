/*
 * test_filter_bank.cpp -- Unit tests for DSP::FilterBank, the arbitrary
 * biquad list (PK, LSC, HSC, LP, HP, BP, NO, AP) that replaced the fixed
 * 10-band cascade.
 *
 * Three kinds of check:
 *   - sample by sample against a double-precision reference written out
 *     here from Equalizer APO's BiQuad.cpp, for every type and at 48, 96 and
 *     192 kHz, so the engine is Equalizer APO's biquad;
 *   - close to Equalizer10Band for a 10-band peaking curve: not bit-exact
 *     any more, since FilterBank went to double coefficients and history
 *     and the old engine is float, but within float rounding;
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
// used here) against the input's. `sr` must be the rate the bank was
// prepared at.
double MeasureDb(FilterBank& bank, double hz, float sr = kSr) {
    const uint32_t frames = static_cast<uint32_t>(sr);
    std::vector<float> buf(static_cast<size_t>(frames) * kCh);
    const double pi = 3.14159265358979323846;
    for (uint32_t i = 0; i < frames; ++i) {
        const float x = static_cast<float>(0.25 * std::sin(2.0 * pi * hz * i / sr));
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

// Equalizer APO's BiQuad (filters/BiQuad.cpp, GPL v2+, Jonas Thedering),
// written out independently of FilterBank.cpp: double coefficients, Direct
// Form I in double, the Q form of alpha. One channel.
struct RefBiquad {
    double b0, b1, b2, a1, a2, x1 = 0, x2 = 0, y1 = 0, y2 = 0;
    RefBiquad(FilterType type, double dbGain, double freq, double srate, double q) {
        const double pi = 3.14159265358979323846;
        const bool shelfOrPeak = type == FilterType::Peaking || type == FilterType::LowShelf
                              || type == FilterType::HighShelf;
        const double A = std::pow(10.0, dbGain / (shelfOrPeak ? 40.0 : 20.0));
        const double omega = 2 * pi * freq / srate;
        const double sn = std::sin(omega), cs = std::cos(omega);
        const double alpha = sn / (2 * q);
        const double beta = 2 * std::sqrt(A) * alpha;
        double B0 = 1, B1 = 0, B2 = 0, A0 = 1, A1 = 0, A2 = 0;
        switch (type) {
        case FilterType::LowPass:
            B0 = (1 - cs) / 2; B1 = 1 - cs; B2 = (1 - cs) / 2; A0 = 1 + alpha; A1 = -2 * cs; A2 = 1 - alpha; break;
        case FilterType::HighPass:
            B0 = (1 + cs) / 2; B1 = -(1 + cs); B2 = (1 + cs) / 2; A0 = 1 + alpha; A1 = -2 * cs; A2 = 1 - alpha; break;
        case FilterType::BandPass:
            B0 = alpha; B1 = 0; B2 = -alpha; A0 = 1 + alpha; A1 = -2 * cs; A2 = 1 - alpha; break;
        case FilterType::Notch:
            B0 = 1; B1 = -2 * cs; B2 = 1; A0 = 1 + alpha; A1 = -2 * cs; A2 = 1 - alpha; break;
        case FilterType::AllPass:
            B0 = 1 - alpha; B1 = -2 * cs; B2 = 1 + alpha; A0 = 1 + alpha; A1 = -2 * cs; A2 = 1 - alpha; break;
        case FilterType::Peaking:
            B0 = 1 + alpha * A; B1 = -2 * cs; B2 = 1 - alpha * A;
            A0 = 1 + alpha / A; A1 = -2 * cs; A2 = 1 - alpha / A; break;
        case FilterType::LowShelf:
            B0 = A * ((A + 1) - (A - 1) * cs + beta); B1 = 2 * A * ((A - 1) - (A + 1) * cs);
            B2 = A * ((A + 1) - (A - 1) * cs - beta); A0 = (A + 1) + (A - 1) * cs + beta;
            A1 = -2 * ((A - 1) + (A + 1) * cs); A2 = (A + 1) + (A - 1) * cs - beta; break;
        case FilterType::HighShelf:
            B0 = A * ((A + 1) + (A - 1) * cs + beta); B1 = -2 * A * ((A - 1) + (A + 1) * cs);
            B2 = A * ((A + 1) + (A - 1) * cs - beta); A0 = (A + 1) - (A - 1) * cs + beta;
            A1 = 2 * ((A - 1) - (A + 1) * cs); A2 = (A + 1) - (A - 1) * cs - beta; break;
        }
        b0 = B0 / A0; b1 = B1 / A0; b2 = B2 / A0; a1 = A1 / A0; a2 = A2 / A0;
    }
    float Process(float in) {
        const double x = in;
        const double y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
        x2 = x1; x1 = x; y2 = y1; y1 = y;
        return static_cast<float>(y);
    }
};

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

void PeakingBands_MatchEqualizer10BandWithinFloatRounding() {
    const std::array<float, 10> centres = { 31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000 };
    const std::array<float, 10> gains = { 3, -2, 1.5f, 0, -4, 2, 0.5f, -1, 6, -3 };

    FilterBank bank;
    bank.Prepare(kSr, kCh);
    CHECK(bank.SetPeakingBands(centres.data(), gains.data(), 10, 0.9f));

    DSP::Equalizer10Band ref;
    ref.Prepare(kSr, kCh);
    ref.SetBandsPeaking(centres, gains, 0.9f);

    // FilterBank is double inside, Equalizer10Band float. On +/-0.5 noise
    // they differ by about 1.3e-4 (-72 dB), and that difference is the old
    // engine's float error: against a double cascade of the same ten
    // filters, FilterBank is far closer.
    auto in = Noise(777, kCh, 3);
    std::vector<float> a(in.size()), b(in.size());
    bank.Process(in.data(), a.data(), 777, kCh);
    ref.Process(in.data(), b.data(), 777, kCh);

    std::vector<RefBiquad> exact;
    for (uint32_t ch = 0; ch < kCh; ++ch)
        for (size_t k = 0; k < centres.size(); ++k)
            exact.emplace_back(FilterType::Peaking, gains[k], centres[k], kSr, 0.9);
    double vsOld = 0.0, bankErr = 0.0, oldErr = 0.0;
    for (size_t i = 0; i < in.size(); ++i) {
        float x = in[i];
        const size_t ch = i % kCh;
        for (size_t k = 0; k < centres.size(); ++k)
            x = exact[ch * centres.size() + k].Process(x);
        vsOld = std::fmax(vsOld, std::fabs(a[i] - b[i]));
        bankErr = std::fmax(bankErr, std::fabs(a[i] - x));
        oldErr = std::fmax(oldErr, std::fabs(b[i] - x));
    }
    CHECK(vsOld < 5e-4);
    CHECK(bankErr < 1e-6);
    CHECK(bankErr * 10.0 < oldErr);
}

void EveryType_IsEqualizerApoBiquad_AtEveryRate() {
    // Sample by sample against RefBiquad. The engine rounds to float only at
    // its output, as the reference does, so the two agree to float rounding.
    struct Case { FilterType t; float fc, q, g; };
    const Case cases[] = {
        { FilterType::Peaking, 31, 4, 6 },      { FilterType::LowShelf, 25, 0.7f, -6 },
        { FilterType::HighShelf, 9000, 0.7f, 4 }, { FilterType::LowPass, 20, 0.7071f, 0 },
        { FilterType::LowPass, 8000, 2, 5 },     { FilterType::HighPass, 20, 0.7071f, 0 },
        { FilterType::HighPass, 80, 0.5f, -3 },  { FilterType::BandPass, 1000, 0.1f, 0 },
        { FilterType::Notch, 800, 30, 0 },       { FilterType::AllPass, 900, 0.707f, 0 },
    };
    for (float sr : { 48000.0f, 96000.0f, 192000.0f }) {
        for (const auto& c : cases) {
            FilterBank bank;
            bank.Prepare(sr, 1);
            const FilterSpec s = Spec(c.t, c.fc, c.q, c.g);
            CHECK(bank.SetFilters(&s, 1));
            RefBiquad ref(c.t, c.g, c.fc, sr, c.q);
            auto in = Noise(2000, 1, 11);
            std::vector<float> out(in.size());
            bank.Process(in.data(), out.data(), 2000, 1);
            double worst = 0.0;
            for (size_t i = 0; i < in.size(); ++i)
                worst = std::fmax(worst, std::fabs(out[i] - ref.Process(in[i])));
            CHECK(worst < 1e-6);
        }
    }
}

void NewTypes_HaveTheirShape() {
    FilterBank lp, hp, bp, no, ap;
    for (FilterBank* b : { &lp, &hp, &bp, &no, &ap }) b->Prepare(kSr, kCh);
    const FilterSpec l = Spec(FilterType::LowPass, 1000, 0.70710678f, 0);
    const FilterSpec h = Spec(FilterType::HighPass, 1000, 0.70710678f, 0);
    const FilterSpec p = Spec(FilterType::BandPass, 1000, 2, 0);
    const FilterSpec n = Spec(FilterType::Notch, 1000, 30, 0);
    const FilterSpec a = Spec(FilterType::AllPass, 1000, 0.7f, 0);
    CHECK(lp.SetFilters(&l, 1)); CHECK(hp.SetFilters(&h, 1)); CHECK(bp.SetFilters(&p, 1));
    CHECK(no.SetFilters(&n, 1)); CHECK(ap.SetFilters(&a, 1));
    // Butterworth: -3.01 dB at Fc, 12 dB/oct beyond it.
    CHECK_NEAR(MeasureDb(lp, 1000), -3.0103, 0.01);
    CHECK_NEAR(MeasureDb(lp, 100), 0.0, 0.01);
    CHECK_NEAR(MeasureDb(lp, 8000) - MeasureDb(lp, 4000), -12.0, 1.5);   // bilinear warp steepens it
    CHECK_NEAR(MeasureDb(hp, 1000), -3.0103, 0.01);
    CHECK_NEAR(MeasureDb(hp, 10000), 0.0, 0.01);
    CHECK_NEAR(MeasureDb(hp, 125) - MeasureDb(hp, 250), -12.0, 0.2);
    // Band-pass: 0 dB at Fc, falling either side.
    CHECK_NEAR(MeasureDb(bp, 1000), 0.0, 0.01);
    CHECK(MeasureDb(bp, 250) < -10.0);
    CHECK(MeasureDb(bp, 4000) < -10.0);
    // Notch: deep at Fc, flat an octave away.
    CHECK(MeasureDb(no, 1000) < -40.0);
    CHECK_NEAR(MeasureDb(no, 500), 0.0, 0.05);
    CHECK_NEAR(MeasureDb(no, 2000), 0.0, 0.05);
    // All-pass: flat everywhere.
    for (double hz : { 50.0, 500.0, 1000.0, 2000.0, 12000.0 })
        CHECK_NEAR(MeasureDb(ap, hz), 0.0, 0.01);
}

void PassFilters_IgnoreTheGain() {
    // As in Equalizer APO: only PK and the shelves use Gain.
    for (FilterType t : { FilterType::LowPass, FilterType::HighPass, FilterType::BandPass,
                          FilterType::Notch, FilterType::AllPass }) {
        FilterBank a, b;
        a.Prepare(kSr, 1); b.Prepare(kSr, 1);
        const FilterSpec s0 = Spec(t, 700, 0.9f, 0), s1 = Spec(t, 700, 0.9f, 12);
        CHECK(a.SetFilters(&s0, 1)); CHECK(b.SetFilters(&s1, 1));
        auto in = Noise(300, 1, 12);
        std::vector<float> x(in.size()), y(in.size());
        a.Process(in.data(), x.data(), 300, 1);
        b.Process(in.data(), y.data(), 300, 1);
        for (size_t i = 0; i < in.size(); ++i) CHECK(x[i] == y[i]);
    }
}

void LowCornerAtHighRate_IsAccurate() {
    // The reason the coefficients are double: a 20 Hz Butterworth high-pass
    // at 192 kHz. With float coefficients it was 0.7 dB off.
    const float sr = 192000.0f;
    FilterBank bank;
    bank.Prepare(sr, kCh);
    const FilterSpec s = Spec(FilterType::HighPass, 20, 0.70710678f, 0);
    CHECK(bank.SetFilters(&s, 1));
    CHECK_NEAR(MeasureDb(bank, 20, sr), -3.0103, 0.02);
    CHECK_NEAR(MeasureDb(bank, 1000, sr), 0.0, 0.01);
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
        Spec(static_cast<FilterType>(99), 100, 1, 1),
        Spec(FilterType::Notch, 100, 0, 0),
        Spec(FilterType::LowPass, nan, 0.7f, 0),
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
    // Same filter as Biquad::SetPeaking, including its clamps: probe
    // through a one-filter bank against a Biquad at an Fc past Nyquist and
    // a tiny Q. Biquad is float and FilterBank double, so they agree to
    // rounding rather than bit for bit.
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
        for (int i = 0; i < 100; ++i) CHECK(std::fabs(a[i] - b[i]) < 1e-4f);
    }
}

} // namespace

// Level change (dB) of channel `ch` for a sine at `hz` played on both channels.
double MeasureChannelDb(FilterBank& bank, double hz, uint32_t ch) {
    const uint32_t frames = static_cast<uint32_t>(kSr);
    std::vector<float> buf(static_cast<size_t>(frames) * kCh);
    const double pi = 3.14159265358979323846;
    for (uint32_t i = 0; i < frames; ++i)
        buf[i * kCh] = buf[i * kCh + 1] = static_cast<float>(0.25 * std::sin(2.0 * pi * hz * i / kSr));
    std::vector<float> in = buf;
    bank.Reset();
    bank.Process(buf.data(), buf.data(), frames, kCh);
    double eIn = 0.0, eOut = 0.0;
    for (uint32_t i = frames / 2; i < frames; ++i) {
        eIn += static_cast<double>(in[i * kCh + ch]) * in[i * kCh + ch];
        eOut += static_cast<double>(buf[i * kCh + ch]) * buf[i * kCh + ch];
    }
    return 10.0 * std::log10(eOut / eIn);
}

void ChannelMask_ScopesAFilterToItsChannels() {
    // Equalizer APO's "Channel: L" then a filter: the right channel passes
    // through it bit for bit.
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    FilterSpec specs[2] = { Spec(FilterType::Peaking, 1000.0f, 2.0f, 6.0f),
                            Spec(FilterType::Peaking, 100.0f, 1.0f, -4.0f) };
    specs[0].channelMask = 1u;        // L only
    specs[1].channelMask = 2u;        // R only
    CHECK(bank.SetFilters(specs, 2));
    CHECK_NEAR(MeasureChannelDb(bank, 1000.0, 0), 6.0, 0.02);
    CHECK_NEAR(MeasureChannelDb(bank, 1000.0, 1), 0.0, 0.05);
    CHECK_NEAR(MeasureChannelDb(bank, 100.0, 1), -4.0, 0.02);
    CHECK_NEAR(MeasureChannelDb(bank, 100.0, 0), 0.0, 0.05);

    specs[1].channelMask = 1u;        // both on L: R is now untouched exactly
    CHECK(bank.SetFilters(specs, 2));
    std::vector<float> in = Noise(512, kCh, 7), out(in.size());
    bank.Reset();
    bank.Process(in.data(), out.data(), 512, kCh);
    bool rightExact = true, leftChanged = false;
    for (uint32_t i = 0; i < 512; ++i) {
        rightExact = rightExact && out[i * kCh + 1] == in[i * kCh + 1];
        leftChanged = leftChanged || out[i * kCh] != in[i * kCh];
    }
    CHECK(rightExact);
    CHECK(leftChanged);
    CHECK(bank.GetFilters()[0].channelMask == 1u);
}

void ChannelGains_FollowTheFilters_AndAreReplacedWithThem() {
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    const FilterSpec pk = Spec(FilterType::Peaking, 1000.0f, 2.0f, 6.0f);
    const float gains[2] = { -3.0f, 0.0f };
    CHECK(bank.SetFilters(&pk, 1, gains, 2));
    CHECK(bank.GetChannelGainCount() == 2 && bank.GetChannelGainsDb()[0] == -3.0f);
    CHECK_NEAR(MeasureChannelDb(bank, 1000.0, 0), 3.0, 0.02);    // +6 then -3
    CHECK_NEAR(MeasureChannelDb(bank, 1000.0, 1), 6.0, 0.02);
    CHECK_NEAR(MeasureChannelDb(bank, 100.0, 0), -3.0 + 0.0, 0.1);

    // Gains alone, no filters, out of place: a channel past the list is copied.
    const float one[1] = { -6.0f };
    CHECK(bank.SetFilters(nullptr, 0, one, 1));
    std::vector<float> in = Noise(256, kCh, 3), out(in.size(), 99.0f);
    bank.Process(in.data(), out.data(), 256, kCh);
    const float g = static_cast<float>(std::pow(10.0, -6.0 / 20.0));
    bool ok = true;
    for (uint32_t i = 0; i < 256; ++i)
        ok = ok && out[i * kCh] == in[i * kCh] * g && out[i * kCh + 1] == in[i * kCh + 1];
    CHECK(ok);

    // The next list without gains has none; so does SetPeakingBands.
    CHECK(bank.SetFilters(&pk, 1));
    CHECK(bank.GetChannelGainCount() == 0);
    CHECK_NEAR(MeasureChannelDb(bank, 1000.0, 0), 6.0, 0.02);
    CHECK(bank.SetFilters(&pk, 1, gains, 2));
    const float c[1] = { 1000.0f }, gg[1] = { 0.0f };
    CHECK(bank.SetPeakingBands(c, gg, 1, 1.0f));
    CHECK(bank.GetChannelGainCount() == 0);
}

void ChannelGains_AllZero_AreNoStage() {
    // 0 dB everywhere costs nothing and changes nothing.
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    const float zero[2] = { 0.0f, 0.0f };
    CHECK(bank.SetFilters(nullptr, 0, zero, 2));
    std::vector<float> in = Noise(64, kCh, 5), out(in.size());
    bank.Process(in.data(), out.data(), 64, kCh);
    CHECK(out == in);
}

void ChannelScoping_BadValues_AreRejectedAndChangeNothing() {
    FilterBank bank;
    bank.Prepare(kSr, kCh);
    const FilterSpec pk = Spec(FilterType::Peaking, 1000.0f, 2.0f, 6.0f);
    CHECK(bank.SetFilters(&pk, 1));
    FilterSpec none = pk;
    none.channelMask = 0u;
    CHECK(!bank.SetFilters(&none, 1));
    const float nan[1] = { std::nanf("") }, big[1] = { 61.0f };
    const float nine[9] = {};
    CHECK(!bank.SetFilters(&pk, 1, nan, 1));
    CHECK(!bank.SetFilters(&pk, 1, big, 1));
    CHECK(!bank.SetFilters(&pk, 1, nine, 9));
    CHECK(!bank.SetFilters(&pk, 1, nullptr, 1));
    CHECK(bank.GetFilterCount() == 1 && bank.GetChannelGainCount() == 0);
    CHECK_NEAR(MeasureChannelDb(bank, 1000.0, 1), 6.0, 0.02);
}

int main() {
    RUN_TEST(Unprepared_IsPassthrough);
    RUN_TEST(Empty_IsPassthrough);
    RUN_TEST(PeakingBands_MatchEqualizer10BandWithinFloatRounding);
    RUN_TEST(EveryType_IsEqualizerApoBiquad_AtEveryRate);
    RUN_TEST(NewTypes_HaveTheirShape);
    RUN_TEST(PassFilters_IgnoreTheGain);
    RUN_TEST(LowCornerAtHighRate_IsAccurate);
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
    RUN_TEST(ChannelMask_ScopesAFilterToItsChannels);
    RUN_TEST(ChannelGains_FollowTheFilters_AndAreReplacedWithThem);
    RUN_TEST(ChannelGains_AllZero_AreNoStage);
    RUN_TEST(ChannelScoping_BadValues_AreRejectedAndChangeNothing);

    std::printf("%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
