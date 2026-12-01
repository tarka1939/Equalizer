/*
 * test_drift_buffer.cpp -- eq::DriftBuffer, the FIFO between the WASAPI
 * backend's capture and render clocks (drift_buffer.h). Header-only and
 * platform-free, so it runs everywhere. Pins: data in order across the wrap,
 * priming to the target, a source running fast (drop, counted once per
 * correction), one running slow (silence, an underrun), and a stream that
 * simply ends (idle, not an underrun).
 */
#include "../drift_buffer.h"

#include <cstdio>
#include <vector>

namespace {
int g_checks = 0, g_failures = 0;
const char* g_test = "";
#define CHECK(c) do { ++g_checks; if (!(c)) { ++g_failures; \
    std::fprintf(stderr, "[FAIL] %s: %s (line %d)\n", g_test, #c, __LINE__); } } while (0)

std::vector<float> Ramp(float& next, uint32_t frames, uint32_t ch) {
    std::vector<float> v(frames * ch);
    for (uint32_t i = 0; i < frames; ++i, next += 1.f)
        for (uint32_t c = 0; c < ch; ++c) v[i * ch + c] = next + 0.1f * c;
    return v;
}

void TestOrderAndPriming() {
    g_test = "order and priming";
    eq::DriftBuffer b(2, 1000, 300, 200);
    float next = 1.f, want = 1.f;
    std::vector<float> out(100 * 2);
    b.Read(out.data(), 100);                     // nothing yet: silence, idle
    CHECK(out[0] == 0.f && b.IdleFrames() == 100 && b.Underruns() == 0);
    auto in = Ramp(next, 250, 2);
    b.Write(in.data(), 250);                     // below target: still priming
    b.Read(out.data(), 100);
    CHECK(out[0] == 0.f && b.Fill() == 250);
    for (int round = 0; round < 40; ++round) {   // steady state, wrapping many times
        auto chunk = Ramp(next, 100, 2);
        b.Write(chunk.data(), 100);
        b.Read(out.data(), 100);
        bool inOrder = true;
        for (uint32_t i = 0; i < 100; ++i)
            inOrder = inOrder && out[i * 2] == want + i && out[i * 2 + 1] == want + i + 0.1f;
        CHECK(inOrder);
        want += 100;
    }
    CHECK(b.Underruns() == 0 && b.Overruns() == 0 && b.DroppedFrames() == 0);
}

void TestFastSourceDropsToTarget() {
    g_test = "fast source";
    eq::DriftBuffer b(1, 2000, 400, 200);
    std::vector<float> in(100, 1.f), out(100);
    for (int i = 0; i < 4; ++i) b.Write(in.data(), 100);   // primed at 400
    for (int i = 0; i < 100; ++i) {                        // 101 in for 100 out
        b.Write(in.data(), 100);
        b.Write(in.data(), 1);
        b.Read(out.data(), 100);
    }
    CHECK(b.Overruns() == 0);                              // drift of 100: inside the slack
    for (int i = 0; i < 200; ++i) {
        b.Write(in.data(), 100);
        b.Write(in.data(), 1);
        b.Read(out.data(), 100);
    }
    CHECK(b.Overruns() == 1);                              // one correction ...
    CHECK(b.Fill() <= 400 + 200);
    CHECK(b.Underruns() == 0);                             // ... and no gap
}

void TestSlowSourceUnderruns() {
    g_test = "slow source";
    eq::DriftBuffer b(1, 2000, 300, 200);
    std::vector<float> in(100, 1.f), out(100);
    for (int i = 0; i < 3; ++i) b.Write(in.data(), 100);
    for (int i = 0; i < 400; ++i) {                        // 99 in for 100 out
        b.Write(in.data(), 99);
        b.Read(out.data(), 100);
    }
    CHECK(b.Underruns() == 1);
    CHECK(b.InsertedFrames() > 0);
}

void TestAStreamThatEndsIsIdleNotAnUnderrun() {
    g_test = "stream ends";
    eq::DriftBuffer b(1, 2000, 300, 200);
    std::vector<float> in(100, 1.f), out(100);
    for (int i = 0; i < 20; ++i) { b.Write(in.data(), 100); b.Read(out.data(), 100); }
    for (int i = 0; i < 20; ++i) b.Read(out.data(), 100);   // the take ended
    CHECK(b.Underruns() == 0);
    CHECK(b.IdleFrames() >= 1500);
    for (int i = 0; i < 10; ++i) { b.Write(in.data(), 100); b.Read(out.data(), 100); }
    CHECK(b.Underruns() == 0);                             // the next take starts cleanly
}

void TestAStallMidStreamIsAnUnderrun() {
    g_test = "stall";
    eq::DriftBuffer b(1, 2000, 300, 200);
    std::vector<float> in(100, 1.f), out(100);
    for (int i = 0; i < 20; ++i) { b.Write(in.data(), 100); b.Read(out.data(), 100); }
    for (int i = 0; i < 4; ++i) b.Read(out.data(), 100);     // 4 periods without data
    b.Write(in.data(), 400);                               // then it comes back
    b.Read(out.data(), 100);
    CHECK(b.Underruns() == 1);
}

void TestOversizedWriteKeepsTheNewest() {
    g_test = "oversized write";
    eq::DriftBuffer b(1, 100, 20, 10);
    float next = 0.f;
    auto in = Ramp(next, 500, 1);
    b.Write(in.data(), 500);
    std::vector<float> out(20);
    b.Read(out.data(), 20);
    CHECK(out[19] == 499.f);
}
}  // namespace

int main() {
    TestOrderAndPriming();
    TestFastSourceDropsToTarget();
    TestSlowSourceUnderruns();
    TestAStreamThatEndsIsIdleNotAnUnderrun();
    TestAStallMidStreamIsAnUnderrun();
    TestOversizedWriteKeepsTheNewest();
    std::printf("%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
