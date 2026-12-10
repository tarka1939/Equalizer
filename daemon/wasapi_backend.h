#pragma once
/*
 * wasapi_backend.h  --  Windows audio backend for eq-daemon
 *
 * The daemon captures one endpoint, runs it through DSP::EqPipeline (FIR,
 * then the IIR filter bank) and renders it to another:
 *
 *   source (loopback of an output, or an input)  -->  EqPipeline  -->  sink
 *
 * With a loopback source, whatever Windows (or a test tool) plays to that
 * output is what gets equalised; the processed audio comes out of the sink,
 * the real DAC. Pointing the source at the sink would feed the daemon's own
 * output back into it, so Open() refuses that.
 *
 * Shared mode, float32 at the source's mix rate and channel count (at most
 * 8); the render stream asks for the same format with AUTOCONVERTPCM, so
 * Windows converts rate and channel layout to the DAC's mix format if they
 * differ. The two endpoints run on two clocks: a DriftBuffer (drift_buffer.h)
 * holds BackendOptions::latencyMs between them and counts every correction,
 * which get_state reports (underruns / overruns).
 *
 * Threads:
 *   audio thread   -- event-driven by the render endpoint. Each period it
 *                     drains the capture packets (preamp, EqPipeline::Process,
 *                     clamp, into the DriftBuffer) and fills the render
 *                     buffer from it. MMCSS "Pro Audio". Never allocates or
 *                     locks while streaming; it owns the streams and, between
 *                     streams, the one EqPipeline::Prepare().
 *   control thread -- the non-RT DSP calls (SetBandsPeaking / SetFilters /
 *                     SetImpulseResponse), woken by EqState::WaitForUpdate(),
 *                     like the PipeWire backend's. Those publish through
 *                     atomics, so they are safe beside Process(); Prepare()
 *                     is not, so it and they share m_dspMutex and Prepare()
 *                     runs only while no stream is running.
 *
 * A stream that fails (the device was unplugged, its format changed) is
 * torn down and opened again after a second, until Close(). A FIR is
 * replayed after that only if the new stream runs at the rate it was sent
 * for; taps carry no rate, so at another rate they would be wrong.
 */
#ifdef BACKEND_WASAPI
#include "audio_backend.h"

#include <atomic>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace eq {

/// One audio endpoint as Windows lists it.
struct DeviceInfo {
    std::wstring id;        // IMMDevice id
    std::string  name;      // friendly name, UTF-8
    bool         render = true;
    bool         isDefault = false;
};

/// Every active endpoint (outputs, then inputs). COM must be initialised.
std::vector<DeviceInfo> ListDevices();

/// The index in `devices` of the one `render` endpoint whose name contains
/// `part` (case-insensitive); an empty `part` picks the default endpoint.
/// An exact name wins over partial matches. -1 with `error` set when there
/// is none, or more than one and none exact; `missing` tells the first
/// (nothing matches: unplugged, or a typo) from the second (ambiguous: a
/// configuration error whatever happens next).
int MatchDevice(const std::vector<DeviceInfo>& devices, const std::string& part, bool render,
                std::string* error, bool* missing = nullptr);

class WasapiBackend final : public AudioBackend {
public:
    explicit WasapiBackend(EqState* state);
    ~WasapiBackend() override;

    void Configure(const BackendOptions& options) override { m_opt = options; }
    /// Runs until Close(): opens the streams (again after a failure) and
    /// processes. False if the devices cannot be found or opened at all.
    bool Open() override;
    void Close() override;
    const char* Name() const override { return "WASAPI"; }

private:
    struct Impl;
    Impl*             m_impl;
    BackendOptions    m_opt;
    std::atomic<bool> m_running{false};
    /// Open() is running: it owns m_control and joins it on the way out, so
    /// Close() (another thread) only signals. Both joining the one
    /// std::thread aborted the process at shutdown.
    std::atomic<bool> m_inOpen{false};
    std::mutex        m_dspMutex;     // Prepare() vs the control thread's setters
    std::thread       m_control;

    void ControlLoop();
    /// One session on the two streams; returns when a stream fails or on
    /// Close(). `fatal`: the devices themselves are wrong, do not retry;
    /// `missing` (with fatal): an endpoint is not there at all, which Open()
    /// waits out once the streams have run, or with waitForDevices. `why`:
    /// the reason, for Open() to print (once, not on every retry).
    bool RunStreams(bool& fatal, bool& missing, std::string& why);
};

std::unique_ptr<AudioBackend> CreateAudioBackend(EqState* state);

}  // namespace eq
#endif  // BACKEND_WASAPI
