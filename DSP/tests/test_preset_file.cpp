/*
 * test_preset_file.cpp -- Unit tests for DSP::ParsePreset, the reader the
 * Windows APO uses for its preset file (shared/preset_schema.json; what
 * eq-curvegen layers / autoeq / eqapo --preset and the GUI write).
 *
 * Covers: a version-2 preset exactly as curvegen.export.write_filter_preset
 * writes it (indent 2, every key), channels and channel gains, a FIR, a
 * version-1 band preset, every bound the schema sets, malformed JSON, and
 * that a rejected file leaves the output untouched.
 *
 * Same hand-rolled framework as the other DSP tests.
 */
#include "../PresetFile.h"

#include <clocale>
#include <cmath>
#include <cstdio>
#include <string>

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
#define CHECK_NEAR(a, b, tol) Check(std::fabs((a) - (b)) <= (tol), #a " ~= " #b, __FILE__, __LINE__)
#define RUN_TEST(fn) do { g_currentTest = #fn; fn(); } while (0)

using DSP::EnginePreset;
using DSP::FilterType;
using DSP::ParsePreset;

// As curvegen.export.write_filter_preset writes it (json.dump, indent=2).
const char* kV2 = R"({
  "version": 2,
  "name": "room é \"L\"",
  "preamp_db": -6.62,
  "filters": [
    {
      "type": "PK",
      "fc": 62.5,
      "q": 4.3101,
      "gain_db": -7.25,
      "enabled": true,
      "channels": [
        0
      ]
    },
    {
      "type": "HSC",
      "fc": 8000.0,
      "q": 0.7071,
      "gain_db": 2.0,
      "enabled": false
    },
    {
      "type": "HP",
      "fc": 20.0,
      "q": 0.7071,
      "gain_db": 0.0,
      "enabled": true,
      "channels": [
        1,
        0
      ]
    }
  ],
  "channel_gains_db": [
    0.0,
    -2.37
  ],
  "description": "made by a test",
  "fir": {
    "sample_rate": 48000,
    "taps": [
      0.98,
      -0.0125,
      3.5e-05,
      -1e-09
    ]
  }
}
)";

bool Parses(const std::string& json, EnginePreset& p, std::string& err) {
    err.clear();
    return ParsePreset(json, p, err);
}

// The v2 sample with one substring replaced.
std::string V2With(const std::string& from, const std::string& to) {
    std::string s = kV2;
    const auto at = s.find(from);
    if (at == std::string::npos) { std::fprintf(stderr, "fixture has no '%s'\n", from.c_str()); return s; }
    return s.replace(at, from.size(), to);
}

void V2_AsCurveGenWritesIt_ReadsEveryField() {
    EnginePreset p;
    std::string err;
    CHECK(Parses(kV2, p, err));
    CHECK(err.empty());
    CHECK(p.version == 2);
    CHECK(p.name == "room \xC3\xA9 \"L\"");
    CHECK_NEAR(p.preampDb, -6.62f, 1e-6f);
    CHECK(p.filters.size() == 3);
    if (p.filters.size() == 3) {
        CHECK(p.filters[0].type == FilterType::Peaking);
        CHECK_NEAR(p.filters[0].fc, 62.5f, 1e-6f);
        CHECK_NEAR(p.filters[0].q, 4.3101f, 1e-6f);
        CHECK_NEAR(p.filters[0].gainDb, -7.25f, 1e-6f);
        CHECK(p.filters[0].enabled);
        CHECK(p.filters[0].channelMask == 0x1u);
        CHECK(p.filters[1].type == FilterType::HighShelf);
        CHECK(!p.filters[1].enabled);
        CHECK(p.filters[1].channelMask == DSP::kAllChannels);   // no "channels": every channel
        CHECK(p.filters[2].type == FilterType::HighPass);
        CHECK(p.filters[2].channelMask == 0x3u);
    }
    CHECK(p.channelGainsDb.size() == 2);
    if (p.channelGainsDb.size() == 2) CHECK_NEAR(p.channelGainsDb[1], -2.37f, 1e-6f);
    CHECK(p.firSampleRate == 48000);
    CHECK(p.firTaps.size() == 4);
    if (p.firTaps.size() == 4) {
        CHECK_NEAR(p.firTaps[0], 0.98f, 1e-7f);
        CHECK_NEAR(p.firTaps[2], 3.5e-05f, 1e-12f);
    }
}

void V2_Minimal_HasNoFirAndNoChannelGains() {
    EnginePreset p;
    std::string err;
    CHECK(Parses(R"({"version":2,"name":"flat","preamp_db":0,"filters":[]})", p, err));
    CHECK(p.filters.empty());
    CHECK(p.channelGainsDb.empty());
    CHECK(p.firSampleRate == 0);
    CHECK(p.firTaps.empty());
}

void V2_EveryTypeName() {
    const char* names[] = { "PK", "LSC", "HSC", "LP", "HP", "BP", "NO", "AP" };
    for (int i = 0; i < 8; ++i) {
        EnginePreset p;
        std::string err;
        const std::string json = std::string(R"({"version":2,"name":"t","preamp_db":0,"filters":[{"type":")") +
                                 names[i] + R"(","fc":1000,"q":1,"gain_db":3}]})";
        CHECK(Parses(json, p, err));
        CHECK(p.filters.size() == 1 && static_cast<int>(p.filters[0].type) == i);
    }
}

void V1_TenBands_BecomeTenPeakingFilters() {
    std::string json = R"({"version":1,"name":"ten","preamp_db":-3,"bands":[)";
    const int hz[] = { 31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000 };
    for (int i = 0; i < 10; ++i) {
        json += "{\"hz\":" + std::to_string(hz[i]) + ",\"gain_db\":" + std::to_string(i - 5);
        if (i == 3) json += ",\"q\":2.5";
        json += i < 9 ? "}," : "}";
    }
    json += "]}";
    EnginePreset p;
    std::string err;
    CHECK(Parses(json, p, err));
    CHECK(p.version == 1);
    CHECK(p.filters.size() == 10);
    if (p.filters.size() == 10) {
        CHECK(p.filters[0].type == FilterType::Peaking);
        CHECK_NEAR(p.filters[9].fc, 16000.0f, 1e-3f);
        CHECK_NEAR(p.filters[0].gainDb, -5.0f, 1e-6f);
        CHECK_NEAR(p.filters[0].q, 1.0f, 1e-6f);    // default Q
        CHECK_NEAR(p.filters[3].q, 2.5f, 1e-6f);
    }
    // Nine bands is not a version-1 preset.
    const auto cut = json.find(",{\"hz\":16000");
    CHECK(!Parses(json.substr(0, cut) + "]}", p, err));
}

void OutOfRange_IsRejected_WithThePath() {
    struct Case { const char* from; const char* to; const char* path; };
    const Case cases[] = {
        { "\"preamp_db\": -6.62", "\"preamp_db\": -31", "preamp_db" },
        { "\"gain_db\": -7.25", "\"gain_db\": 30.5", "filters[0].gain_db" },
        { "\"fc\": 62.5", "\"fc\": 0", "filters[0].fc" },
        { "\"fc\": 62.5", "\"fc\": \"62.5\"", "filters[0].fc" },
        { "\"q\": 4.3101", "\"q\": 100.5", "filters[0].q" },
        { "\"q\": 4.3101", "\"q\": 0", "filters[0].q" },
        { "\"type\": \"PK\"", "\"type\": \"LS\"", "filters[0].type" },     // a project type, not an engine type
        { "\"enabled\": true", "\"enabled\": 1", "filters[0].enabled" },
        { "\"channels\": [\n        0\n      ]", "\"channels\": []", "filters[0].channels" },
        { "\"channels\": [\n        0\n      ]", "\"channels\": [32]", "filters[0].channels" },
        { "\"channels\": [\n        0\n      ]", "\"channels\": [0.5]", "filters[0].channels" },
        { "-2.37", "-61", "channel_gains_db" },
        { "\"sample_rate\": 48000", "\"sample_rate\": 4000", "fir.sample_rate" },
        { "\"sample_rate\": 48000", "\"sample_rate\": 48000.5", "fir.sample_rate" },
        { "\"taps\": [", "\"taps\": [\"x\", ", "fir.taps" },
        { "\"taps\": [", "\"taps\": [1e39, ", "fir.taps" },
        { "\"version\": 2", "\"version\": 3", "version" },
        { "\"version\": 2", "\"version\": 1.5", "version" },
        { R"("name": "room é \"L\"")", "\"name\": 7", "name" },
    };
    for (const Case& c : cases) {
        EnginePreset p;
        std::string err;
        const bool ok = Parses(V2With(c.from, c.to), p, err);
        CHECK(!ok);
        if (ok || err.find(c.path) != 0)
            std::fprintf(stderr, "  case %s -> ok=%d err='%s'\n", c.to, ok ? 1 : 0, err.c_str());
        CHECK(err.find(c.path) == 0);
    }
}

void Counts_AreBounded() {
    std::string many = R"({"version":2,"name":"n","preamp_db":0,"filters":[)";
    for (int i = 0; i < 129; ++i)
        many += std::string(i ? "," : "") + R"({"type":"PK","fc":1000,"q":1,"gain_db":1})";
    many += "]}";
    EnginePreset p;
    std::string err;
    CHECK(!Parses(many, p, err));
    CHECK(err.find("filters") == 0);

    std::string gains = R"({"version":2,"name":"n","preamp_db":0,"filters":[],"channel_gains_db":[0,0,0,0,0,0,0,0,0]})";
    CHECK(!Parses(gains, p, err));

    std::string taps = R"({"version":2,"name":"n","preamp_db":0,"filters":[],"fir":{"sample_rate":48000,"taps":[)";
    for (uint32_t i = 0; i < EnginePreset::kMaxFirTaps; ++i) taps += i ? ",0" : "1";
    CHECK(Parses(taps + "]}}", p, err));                       // exactly the limit: fine
    CHECK(p.firTaps.size() == EnginePreset::kMaxFirTaps);
    CHECK(!Parses(taps + ",0]}}", p, err));                    // 4097: refused
    CHECK(!Parses(R"({"version":2,"name":"n","preamp_db":0,"filters":[],"fir":{"sample_rate":48000,"taps":[]}})", p, err));
}

void MalformedJson_IsRejected() {
    const char* bad[] = {
        "",
        "[]",
        R"({"version":2,"name":"n","preamp_db":0,"filters":[],})",          // trailing comma
        R"({"version":2,"name":"n","preamp_db":0,"filters":[]} x)",         // trailing text
        R"({"version":2,"name":"n","preamp_db":NaN,"filters":[]})",
        R"({"version":2,"name":"n","preamp_db":+1,"filters":[]})",
        R"({"version":2,"name":"n","preamp_db":01,"filters":[]})",
        R"({"version":2,"name":"n","preamp_db":.5,"filters":[]})",
        R"({"version":2,"name":"n","preamp_db":1.,"filters":[]})",
        R"({"version":2,"name":"n\x","preamp_db":0,"filters":[]})",
        R"({"version":2,"name":"\ud800","preamp_db":0,"filters":[]})",
        R"({"version":2,"version":2,"name":"n","preamp_db":0,"filters":[]})",  // duplicate key
        R"({"version":2,"name":"n","preamp_db":0,"filters":[)",
        R"({"version":2,"name":"n","preamp_db":0)",
        R"({"version":2,"name":"n","preamp_db":0,"filters":[[[[[[[[[[[[[[[[[[[[]]]]]]]]]]]]]]]]]]]]})",
        R"({"version":2,"name":"n","preamp_db":0})",                        // no filters
        R"({"version":2,"name":"n","filters":[]})",                         // no preamp
    };
    for (const char* json : bad) {
        EnginePreset p;
        std::string err;
        CHECK(!Parses(json, p, err));
        CHECK(!err.empty());
    }
}

void Rejected_LeavesTheOutputUntouched() {
    EnginePreset p;
    std::string err;
    CHECK(Parses(kV2, p, err));
    CHECK(!Parses(V2With("\"gain_db\": 2.0", "\"gain_db\": 99"), p, err));
    CHECK(p.filters.size() == 3);        // still the first preset
    CHECK(p.firTaps.size() == 4);
    CHECK_NEAR(p.preampDb, -6.62f, 1e-6f);
}

void Bom_UnknownKeysAndCrlf_AreAccepted() {
    EnginePreset p;
    std::string err;
    std::string s = "\xEF\xBB\xBF";
    for (const char* c = kV2; *c; ++c) { if (*c == '\n') s += '\r'; s += *c; }
    CHECK(Parses(s, p, err));
    CHECK(Parses(V2With("\"description\"", "\"from_the_future\": {\"x\": [1, null]}, \"description\""), p, err));
    CHECK(p.filters.size() == 3);
}

void Numbers_IgnoreTheCLocale() {
    // A decimal-comma locale must not turn 62.5 into 62. setlocale may not
    // find the locale on a minimal machine; then this checks the C locale.
    const char* old = std::setlocale(LC_NUMERIC, nullptr);
    const std::string saved = old ? old : "C";
    if (!std::setlocale(LC_NUMERIC, "de_DE.UTF-8")) std::setlocale(LC_NUMERIC, "German_Germany.1252");
    EnginePreset p;
    std::string err;
    CHECK(Parses(kV2, p, err));
    if (!p.filters.empty()) CHECK_NEAR(p.filters[0].fc, 62.5f, 1e-6f);
    std::setlocale(LC_NUMERIC, saved.c_str());
}

} // namespace

int main() {
    RUN_TEST(V2_AsCurveGenWritesIt_ReadsEveryField);
    RUN_TEST(V2_Minimal_HasNoFirAndNoChannelGains);
    RUN_TEST(V2_EveryTypeName);
    RUN_TEST(V1_TenBands_BecomeTenPeakingFilters);
    RUN_TEST(OutOfRange_IsRejected_WithThePath);
    RUN_TEST(Counts_AreBounded);
    RUN_TEST(MalformedJson_IsRejected);
    RUN_TEST(Rejected_LeavesTheOutputUntouched);
    RUN_TEST(Bom_UnknownKeysAndCrlf_AreAccepted);
    RUN_TEST(Numbers_IgnoreTheCLocale);
    std::printf("%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
