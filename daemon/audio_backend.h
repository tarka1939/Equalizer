#pragma once
#include "eq_state.h"
#include <cstdint>
#include <memory>
#include <string>

namespace eq {

/// What main.cpp's command line says about the audio routing. The PipeWire
/// backend sits in the graph and ignores it; the WASAPI backend needs it:
/// it captures from `source` and renders to `sink`.
struct BackendOptions {
    /// Part of the source endpoint's name (case-insensitive); empty = the
    /// default endpoint of that kind.
    std::string source;
    /// false: `source` is an output endpoint, captured by WASAPI loopback
    /// (whatever Windows plays to it); true: an input (a line in, a mic).
    bool sourceIsCapture = false;
    /// Part of the output endpoint's name; empty = the default output.
    std::string sink;
    /// Latency the clock-drift buffer holds, in ms.
    uint32_t latencyMs = 40;
    /// An endpoint that is not there when the daemon starts: false, an error
    /// (a misspelt name fails at once); true, wait for it (a USB DAC not yet
    /// plugged in at sign-in). Once the streams have run, a missing endpoint
    /// is always waited for: it was unplugged (L7.5).
    bool waitForDevices = false;
};

/// Abstract interface for a platform audio backend.
///
/// Lifecycle:
///   1. Construct with a shared EqState*.
///   2. Call Open() once — sets up audio graph / hook.
///   3. The backend's RT callback reads EqState and applies DSP.
///   4. Call Close() before destruction.
class AudioBackend {
public:
    explicit AudioBackend(EqState* state) : m_state(state) {}
    virtual ~AudioBackend() = default;

    /// Open the audio backend and start processing.
    /// Returns true on success.
    virtual bool Open() = 0;

    /// Stop processing and release audio resources.
    virtual void Close() = 0;

    /// Human-readable name of the backend (e.g. "PipeWire", "WASAPI").
    virtual const char* Name() const = 0;

    /// Routing from the command line; before Open(). Default: ignored.
    virtual void Configure(const BackendOptions&) {}

protected:
    EqState* m_state;  ///< Non-owning pointer — lifetime managed by main().
};

/// Factory function implemented in each platform-specific .cpp.
std::unique_ptr<AudioBackend> CreateAudioBackend(EqState* state);

} // namespace eq
