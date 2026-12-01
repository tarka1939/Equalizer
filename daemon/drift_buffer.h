#pragma once
/*
 * drift_buffer.h -- the FIFO between two audio clocks (WASAPI backend).
 *
 * The Windows daemon captures from one endpoint (a loopback of an output, or
 * an input) and renders to another. Two devices run on two clocks: even
 * 50 ppm apart is 2.4 samples a second at 48 kHz, so a plain FIFO slowly
 * fills up or runs dry. This one holds `target` frames (the latency the
 * operator asked for) and corrects only when the fill leaves a window:
 *
 *   - above target + slack: the oldest frames are dropped back to target
 *     ("overrun" -- the source runs fast). One glitch, then minutes clean.
 *   - below what a read needs: the read is completed with silence and the
 *     buffer waits until it holds target again before playing on
 *     ("underrun" -- the source runs slow, stalled, or stopped).
 *
 * Silence because nothing is playing (a loopback source delivers no packets
 * while its endpoint is idle) is not an underrun. Running dry is judged
 * afterwards: if data comes back within kResumeReads reads it was a real
 * underrun (the source stalled mid-stream); if not, the stream just ended
 * (the end of a take) and the silence counts as idle. The counters are
 * what get_state reports, so a live test can tell a clean take from one with
 * a glitch in it.
 *
 * Single-threaded by design: the WASAPI backend's one audio thread both
 * writes (capture) and reads (render). No locks, no allocation after
 * construction; interleaved float.
 */
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <vector>

namespace eq {

class DriftBuffer {
public:
    /// `capacity` and `target` in frames; `slack`: how far above target the
    /// fill may drift before frames are dropped.
    DriftBuffer(uint32_t channels, uint32_t capacity, uint32_t target, uint32_t slack)
        : m_ch(channels ? channels : 1),
          m_cap(std::max<uint32_t>(capacity, target + slack + 1)),
          m_target(target), m_slack(slack),
          m_data(static_cast<size_t>(m_cap) * m_ch, 0.0f) {}

    uint32_t Channels() const { return m_ch; }
    uint32_t Fill() const { return m_fill; }
    uint32_t Target() const { return m_target; }

    uint64_t Underruns() const { return m_underruns; }
    uint64_t Overruns() const { return m_overruns; }
    uint64_t DroppedFrames() const { return m_dropped; }
    uint64_t InsertedFrames() const { return m_inserted; }
    uint64_t IdleFrames() const { return m_idle; }

    /// Append `frames` frames (nullptr = silence).
    void Write(const float* src, uint32_t frames) {
        if (m_dry && frames > 0) {                // back within kResumeReads: a real underrun
            ++m_underruns;
            m_inserted += m_dryFrames;
            m_dry = false;
        }
        if (frames >= m_cap) {                    // more than fits: keep the newest
            if (src) src += static_cast<size_t>(frames - (m_cap - 1)) * m_ch;
            m_dropped += frames - (m_cap - 1);
            frames = m_cap - 1;
        }
        if (m_fill + frames > m_cap - 1)          // no room: make some (counted below)
            Drop(m_fill + frames - (m_cap - 1));
        for (uint32_t done = 0; done < frames;) {
            const uint32_t pos = (m_head + m_fill) % m_cap;
            const uint32_t n = std::min(frames - done, m_cap - pos);
            float* dst = &m_data[static_cast<size_t>(pos) * m_ch];
            if (src) std::memcpy(dst, src + static_cast<size_t>(done) * m_ch,
                                 sizeof(float) * n * m_ch);
            else std::memset(dst, 0, sizeof(float) * n * m_ch);
            m_fill += n;
            done += n;
        }
        if (m_fill > m_target + m_slack) {        // source running fast
            Drop(m_fill - m_target);
            ++m_overruns;
        }
        if (m_priming && m_fill >= m_target) m_priming = false;
    }

    /// Reads after running dry within which returning data makes it an underrun.
    static constexpr uint32_t kResumeReads = 5;

    /// Take `frames` frames into `dst`; what is missing is silence.
    void Read(float* dst, uint32_t frames) {
        if (m_priming) {                          // (re)filling to target: play silence
            std::memset(dst, 0, sizeof(float) * frames * m_ch);
            if (m_dry) {
                if (++m_dryReads > kResumeReads) {
                    m_idle += m_dryFrames + frames;   // the stream ended
                    m_dry = false;
                } else {
                    m_dryFrames += frames;
                }
                return;
            }
            if (m_fill == 0) m_idle += frames; else m_inserted += frames;
            return;
        }
        const uint32_t take = std::min(frames, m_fill);
        for (uint32_t done = 0; done < take;) {
            const uint32_t n = std::min(take - done, m_cap - m_head);
            std::memcpy(dst + static_cast<size_t>(done) * m_ch,
                        &m_data[static_cast<size_t>(m_head) * m_ch], sizeof(float) * n * m_ch);
            m_head = (m_head + n) % m_cap;
            m_fill -= n;
            done += n;
        }
        if (take < frames) {                      // ran dry mid-read: judged later
            std::memset(dst + static_cast<size_t>(take) * m_ch, 0,
                        sizeof(float) * (frames - take) * m_ch);
            m_priming = true;
            m_dry = true;
            m_dryReads = 0;
            m_dryFrames = frames - take;
        }
    }

    /// Back to empty and priming (a stream restart); counters are kept.
    void Clear() {
        m_head = m_fill = 0;
        m_priming = true;
        m_dry = false;
    }

private:
    void Drop(uint32_t frames) {
        frames = std::min(frames, m_fill);
        m_head = (m_head + frames) % m_cap;
        m_fill -= frames;
        m_dropped += frames;
    }

    uint32_t m_ch, m_cap, m_target, m_slack;
    std::vector<float> m_data;
    uint32_t m_head = 0, m_fill = 0;
    bool m_priming = true;
    bool m_dry = false;
    uint32_t m_dryReads = 0;
    uint64_t m_dryFrames = 0;
    uint64_t m_underruns = 0, m_overruns = 0, m_dropped = 0, m_inserted = 0, m_idle = 0;
};

}  // namespace eq
