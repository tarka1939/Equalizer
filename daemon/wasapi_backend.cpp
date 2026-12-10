/*
 * wasapi_backend.cpp  --  see wasapi_backend.h for the design.
 */
#include "wasapi_backend.h"

#include "drift_buffer.h"
#include "EqPipeline.h"

// Not WIN32_LEAN_AND_MEAN: functiondiscoverykeys_devpkey.h needs what it cuts.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <audioclient.h>
#include <avrt.h>
#include <ksmedia.h>
#include <mmdeviceapi.h>
#include <propsys.h>
#include <functiondiscoverykeys_devpkey.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iostream>
#include <memory>

namespace eq {

static constexpr uint32_t kFirBlockSize = 256;
static constexpr uint32_t kMaxChannels = 8;
// What the capture client is asked to buffer: far more than a period, so a
// late audio thread loses nothing.
static constexpr REFERENCE_TIME kCaptureBuffer = 2000000;   // 200 ms
// The render buffer; the engine's period sets the event rate.
static constexpr REFERENCE_TIME kRenderBuffer = 300000;     // 30 ms

static_assert(kMaxFilters == DSP::FilterBank::kMaxFilters,
              "eq::kMaxFilters must equal DSP::FilterBank::kMaxFilters");
static_assert(kMaxChannelGains == DSP::FilterBank::kMaxChannelGains
           && kAllChannels == DSP::kAllChannels,
              "eq_state.h's channel limits must equal DSP::FilterBank's");
static_assert(static_cast<int>(FilterKind::AP) == static_cast<int>(DSP::FilterType::AllPass)
           && static_cast<int>(FilterKind::PK) == static_cast<int>(DSP::FilterType::Peaking),
              "eq::FilterKind must list DSP::FilterType's types in its order");

// ── small COM helpers ─────────────────────────────────────────────────────────

template <class T> struct Com {
    T* p = nullptr;
    ~Com() { if (p) p->Release(); }
    T** operator&() { return &p; }
    T* operator->() const { return p; }
    explicit operator bool() const { return p != nullptr; }
};

static std::string Utf8(const wchar_t* w) {
    if (!w) return {};
    const int n = ::WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    std::string s(n > 0 ? n - 1 : 0, '\0');
    if (n > 1) ::WideCharToMultiByte(CP_UTF8, 0, w, -1, &s[0], n, nullptr, nullptr);
    return s;
}

static std::string Lower(std::string s) {
    for (char& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

static std::string Hr(HRESULT hr) {
    char buf[16];
    std::snprintf(buf, sizeof(buf), "0x%08lX", static_cast<unsigned long>(hr));
    return buf;
}

// ── device list ───────────────────────────────────────────────────────────────

static void AddDevices(IMMDeviceEnumerator* en, EDataFlow flow, std::vector<DeviceInfo>& out) {
    std::wstring defId;
    {
        Com<IMMDevice> def;
        if (SUCCEEDED(en->GetDefaultAudioEndpoint(flow, eConsole, &def))) {
            LPWSTR id = nullptr;
            if (SUCCEEDED(def->GetId(&id))) { defId = id; ::CoTaskMemFree(id); }
        }
    }
    Com<IMMDeviceCollection> list;
    if (FAILED(en->EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, &list))) return;
    UINT n = 0;
    list->GetCount(&n);
    for (UINT i = 0; i < n; ++i) {
        Com<IMMDevice> dev;
        if (FAILED(list->Item(i, &dev))) continue;
        DeviceInfo d;
        d.render = flow == eRender;
        LPWSTR id = nullptr;
        if (SUCCEEDED(dev->GetId(&id))) { d.id = id; ::CoTaskMemFree(id); }
        Com<IPropertyStore> props;
        if (SUCCEEDED(dev->OpenPropertyStore(STGM_READ, &props))) {
            PROPVARIANT v;
            PropVariantInit(&v);
            if (SUCCEEDED(props->GetValue(PKEY_Device_FriendlyName, &v)) && v.vt == VT_LPWSTR)
                d.name = Utf8(v.pwszVal);
            PropVariantClear(&v);
        }
        d.isDefault = !defId.empty() && d.id == defId;
        out.push_back(std::move(d));
    }
}

std::vector<DeviceInfo> ListDevices() {
    std::vector<DeviceInfo> out;
    Com<IMMDeviceEnumerator> en;
    if (FAILED(::CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                                  __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&en))))
        return out;
    AddDevices(en.p, eRender, out);
    AddDevices(en.p, eCapture, out);
    return out;
}

int MatchDevice(const std::vector<DeviceInfo>& devices, const std::string& part, bool render,
                std::string* error, bool* missing) {
    if (missing) *missing = false;
    const char* kind = render ? "output" : "input";
    std::vector<int> hits;
    int exact = -1, def = -1;
    const std::string want = Lower(part);
    for (int i = 0; i < static_cast<int>(devices.size()); ++i) {
        const DeviceInfo& d = devices[static_cast<size_t>(i)];
        if (d.render != render) continue;
        if (d.isDefault) def = i;
        const std::string name = Lower(d.name);
        if (!want.empty() && name == want) exact = i;
        if (!want.empty() && name.find(want) != std::string::npos) hits.push_back(i);
    }
    if (want.empty()) {
        if (def < 0 && error) *error = std::string("no default ") + kind + " device";
        if (def < 0 && missing) *missing = true;
        return def;
    }
    if (exact >= 0) return exact;
    if (hits.size() == 1) return hits[0];
    if (missing) *missing = hits.empty();
    if (error) {
        if (hits.empty()) {
            *error = std::string("no ") + kind + " device matches \"" + part + "\"";
        } else {
            *error = std::string("\"") + part + "\" matches several " + kind + " devices:";
            for (int i : hits) *error += " [" + devices[static_cast<size_t>(i)].name + "]";
        }
    }
    return -1;
}

// ── the backend ───────────────────────────────────────────────────────────────

struct WasapiBackend::Impl {
    DSP::EqPipeline eq;
    std::vector<float> lastIr;     // the FIR the control thread installed ...
    float lastIrRate = 0.f;        // ... for this rate
    float rate = 0.f;              // the rate Prepare() ran at (0: never)
    uint32_t channels = 0;
    HANDLE wake = nullptr;         // Close() -> the audio thread's wait
};

WasapiBackend::WasapiBackend(EqState* state) : AudioBackend(state), m_impl(new Impl{}) {
    m_impl->wake = ::CreateEventW(nullptr, TRUE, FALSE, nullptr);
}

WasapiBackend::~WasapiBackend() {
    Close();
    if (m_impl->wake) ::CloseHandle(m_impl->wake);
    delete m_impl;
}

void WasapiBackend::Close() {
    m_running.store(false);
    if (m_impl->wake) ::SetEvent(m_impl->wake);
    if (m_state) m_state->WakeWaiters();
    // While Open() runs it joins the control thread itself (see m_inOpen).
    if (!m_inOpen.load() && m_control.joinable() && m_control.get_id() != std::this_thread::get_id())
        m_control.join();
}

std::unique_ptr<AudioBackend> CreateAudioBackend(EqState* state) {
    return std::make_unique<WasapiBackend>(state);
}

// The control thread: everything non-RT, exactly as in the PipeWire backend.
void WasapiBackend::ControlLoop() {
    std::vector<float> irBuf(EqState::kMaxFirTaps, 0.0f);
    std::array<Filter, kMaxFilters> filterBuf{};
    while (m_running.load()) {
        {
            std::lock_guard<std::mutex> lock(m_dspMutex);
            std::array<float, kBandCount> gains{};
            if (m_state->ConsumePending(gains)) {
                std::array<float, kBandCount> centres{};
                for (int i = 0; i < kBandCount; ++i) centres[i] = kDefaultCentreHz[i];
                m_impl->eq.SetBandsPeaking(centres, gains, 1.0f);
            }
            uint32_t count = 0, gainCount = 0;
            std::array<float, kMaxChannelGains> channelGains{};
            if (m_state->ConsumePendingFilters(filterBuf, count, channelGains, gainCount)) {
                std::array<DSP::FilterSpec, kMaxFilters> specs{};
                for (uint32_t i = 0; i < count; ++i) {
                    specs[i].type = static_cast<DSP::FilterType>(filterBuf[i].type);
                    specs[i].fc = filterBuf[i].fc;
                    specs[i].q = filterBuf[i].q;
                    specs[i].gainDb = filterBuf[i].gain_db;
                    specs[i].enabled = filterBuf[i].enabled;
                    specs[i].channelMask = filterBuf[i].channels;
                }
                if (!m_impl->eq.SetFilters(specs.data(), count, channelGains.data(), gainCount))
                    std::cerr << "[WASAPI] Rejected filter list (" << count << " filters)\n";
            }
            uint32_t irLen = 0;
            float irRate = 0.f;   // the rate set_fir recorded for the taps (0 = not stated)
            if (m_state->ConsumePendingIr(irBuf, irLen, irRate)) {
                if (irLen == 0) {
                    m_impl->eq.ClearImpulseResponse();
                    m_impl->lastIr.clear();
                } else if (m_impl->rate <= 0.f) {
                    // Not prepared yet: keep it for the first stream, which
                    // checks it against its own rate.
                    m_impl->lastIr.assign(irBuf.begin(), irBuf.begin() + irLen);
                    m_impl->lastIrRate = irRate;
                } else if (EqState::FirRateConflicts(irRate, m_impl->rate)) {
                    // The stream moved to another rate between set_fir and
                    // here: taps for the old rate are never run.
                    std::cerr << "[WASAPI] FIR designed for " << irRate << " Hz; the stream runs at "
                              << m_impl->rate << " Hz, so it is dropped. Send it again for this rate.\n";
                    m_impl->eq.ClearImpulseResponse();
                    m_impl->lastIr.clear();
                    m_state->NoteFirDropped(irRate);
                } else if (m_impl->eq.SetImpulseResponse(irBuf.data(), irLen)) {
                    m_impl->lastIr.assign(irBuf.begin(), irBuf.begin() + irLen);
                    m_impl->lastIrRate = m_impl->rate;
                    m_state->NoteFirInstalled(irLen, m_impl->rate);
                } else {
                    std::cerr << "[WASAPI] Rejected FIR impulse response (" << irLen << " taps)\n";
                }
            }
        }
        m_state->WaitForUpdate(200);
    }
}

bool WasapiBackend::Open() {
    if (FAILED(::CoInitializeEx(nullptr, COINIT_MULTITHREADED))) {
        std::cerr << "[WASAPI] CoInitializeEx failed\n";
        return false;
    }
    m_inOpen.store(true);
    m_running.store(true);
    ::ResetEvent(m_impl->wake);
    m_control = std::thread(&WasapiBackend::ControlLoop, this);

    bool everRan = false, waiting = false;
    while (m_running.load()) {
        bool fatal = false, missing = false;
        std::string why;
        const bool ran = RunStreams(fatal, missing, why);
        everRan = everRan || ran;
        if (ran) waiting = false;
        m_state->running.store(false);
        // An endpoint that is not there after the streams have run was
        // unplugged: wait for it, as for one that comes back. Treating it as
        // fatal ended the audio loop for good while the process and its pipe
        // lived on, silent, until restarted by hand (L7.5, an iBasso DC04U
        // unplugged and plugged back).
        if (fatal && missing && (everRan || m_opt.waitForDevices)) {
            if (!waiting)
                std::cerr << "[WASAPI] " << why << "; waiting for it (checked every 1 s)\n";
            waiting = true;
            fatal = false;
        } else if (!why.empty()) {
            std::cerr << "[WASAPI] " << why << "\n";
        }
        if (fatal) { m_running.store(false); break; }
        if (!m_running.load()) break;
        if (!waiting) std::cerr << "[WASAPI] Stream stopped; opening the devices again in 1 s\n";
        ::WaitForSingleObject(m_impl->wake, 1000);
    }
    m_running.store(false);
    m_state->WakeWaiters();
    if (m_control.joinable()) m_control.join();
    ::CoUninitialize();
    m_inOpen.store(false);
    return everRan;
}

namespace {
// A float32 format at the source's rate and (at most kMaxChannels) channels.
WAVEFORMATEXTENSIBLE FloatFormat(const WAVEFORMATEX* mix) {
    WAVEFORMATEXTENSIBLE f{};
    const WORD ch = static_cast<WORD>(std::min<uint32_t>(mix->nChannels, kMaxChannels));
    f.Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE;
    f.Format.nChannels = ch;
    f.Format.nSamplesPerSec = mix->nSamplesPerSec;
    f.Format.wBitsPerSample = 32;
    f.Format.nBlockAlign = static_cast<WORD>(4 * ch);
    f.Format.nAvgBytesPerSec = f.Format.nSamplesPerSec * f.Format.nBlockAlign;
    f.Format.cbSize = sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX);
    f.Samples.wValidBitsPerSample = 32;
    DWORD mask = 0;
    if (mix->wFormatTag == WAVE_FORMAT_EXTENSIBLE && mix->nChannels == ch)
        mask = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(mix)->dwChannelMask;
    if (!mask) mask = ch == 1 ? SPEAKER_FRONT_CENTER : ch == 2 ? KSAUDIO_SPEAKER_STEREO
                    : ch == 4 ? KSAUDIO_SPEAKER_QUAD : ch == 6 ? KSAUDIO_SPEAKER_5POINT1
                    : ch == 8 ? KSAUDIO_SPEAKER_7POINT1_SURROUND : 0;
    f.dwChannelMask = mask;
    f.SubFormat = KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
    return f;
}

bool IsStreamGone(HRESULT hr) {
    return hr == AUDCLNT_E_DEVICE_INVALIDATED || hr == AUDCLNT_E_SERVICE_NOT_RUNNING ||
           hr == AUDCLNT_E_RESOURCES_INVALIDATED;
}
}  // namespace

bool WasapiBackend::RunStreams(bool& fatal, bool& missing, std::string& why) {
    // ── the two endpoints ──
    std::vector<DeviceInfo> devices = ListDevices();
    std::string err;
    const int src = MatchDevice(devices, m_opt.source, !m_opt.sourceIsCapture, &err, &missing);
    if (src < 0) { why = "Source: " + err; fatal = true; return false; }
    const int snk = MatchDevice(devices, m_opt.sink, true, &err, &missing);
    if (snk < 0) { why = "Sink: " + err; fatal = true; return false; }
    const DeviceInfo& srcDev = devices[static_cast<size_t>(src)];
    const DeviceInfo& snkDev = devices[static_cast<size_t>(snk)];
    if (!m_opt.sourceIsCapture && srcDev.id == snkDev.id) {
        std::cerr << "[WASAPI] The source would be the loopback of the sink itself ("
                  << snkDev.name << "): the daemon would equalise its own output again and "
                     "again. Pick another --source.\n";
        fatal = true;
        return false;
    }

    Com<IMMDeviceEnumerator> en;
    Com<IMMDevice> srcImm, snkImm;
    Com<IAudioClient> capClient, renClient;
    HRESULT hr = ::CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                                    __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&en));
    if (SUCCEEDED(hr)) hr = en->GetDevice(srcDev.id.c_str(), &srcImm);
    if (SUCCEEDED(hr)) hr = en->GetDevice(snkDev.id.c_str(), &snkImm);
    if (SUCCEEDED(hr))
        hr = srcImm->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr,
                              reinterpret_cast<void**>(&capClient));
    if (SUCCEEDED(hr))
        hr = snkImm->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr,
                              reinterpret_cast<void**>(&renClient));
    if (FAILED(hr)) { std::cerr << "[WASAPI] Cannot open the devices: " << Hr(hr) << "\n"; return false; }

    WAVEFORMATEX* mix = nullptr;
    hr = capClient->GetMixFormat(&mix);
    if (FAILED(hr)) { std::cerr << "[WASAPI] GetMixFormat: " << Hr(hr) << "\n"; return false; }
    WAVEFORMATEXTENSIBLE fmt = FloatFormat(mix);
    ::CoTaskMemFree(mix);
    const uint32_t ch = fmt.Format.nChannels;
    const uint32_t sr = fmt.Format.nSamplesPerSec;

    const DWORD convert = AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
    hr = capClient->Initialize(AUDCLNT_SHAREMODE_SHARED,
                               convert | (m_opt.sourceIsCapture ? 0 : AUDCLNT_STREAMFLAGS_LOOPBACK),
                               kCaptureBuffer, 0, &fmt.Format, nullptr);
    if (FAILED(hr)) { std::cerr << "[WASAPI] Capture Initialize: " << Hr(hr) << "\n"; return false; }
    hr = renClient->Initialize(AUDCLNT_SHAREMODE_SHARED, convert | AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                               kRenderBuffer, 0, &fmt.Format, nullptr);
    if (FAILED(hr)) { std::cerr << "[WASAPI] Render Initialize: " << Hr(hr) << "\n"; return false; }

    HANDLE renderEvent = ::CreateEventW(nullptr, FALSE, FALSE, nullptr);
    std::unique_ptr<void, decltype(&::CloseHandle)> eventGuard(renderEvent, &::CloseHandle);
    renClient->SetEventHandle(renderEvent);
    UINT32 renderFrames = 0, captureFrames = 0;
    renClient->GetBufferSize(&renderFrames);
    capClient->GetBufferSize(&captureFrames);
    Com<IAudioCaptureClient> cap;
    Com<IAudioRenderClient> ren;
    hr = capClient->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(&cap));
    if (SUCCEEDED(hr))
        hr = renClient->GetService(__uuidof(IAudioRenderClient), reinterpret_cast<void**>(&ren));
    if (FAILED(hr)) { std::cerr << "[WASAPI] GetService: " << Hr(hr) << "\n"; return false; }

    // ── the pipeline, for this format (no stream is running yet) ──
    {
        std::lock_guard<std::mutex> lock(m_dspMutex);
        if (m_impl->rate != static_cast<float>(sr) || m_impl->channels != ch) {
            if (!m_impl->eq.Prepare(static_cast<float>(sr), ch, kFirBlockSize, EqState::kMaxFirTaps)) {
                std::cerr << "[WASAPI] EqPipeline::Prepare failed\n";
                fatal = true;
                return false;
            }
            m_impl->rate = static_cast<float>(sr);
            m_impl->channels = ch;
            if (!m_impl->lastIr.empty()) {
                if (!EqState::FirRateConflicts(m_impl->lastIrRate, m_impl->rate)) {
                    m_impl->eq.SetImpulseResponse(m_impl->lastIr.data(),
                                                  static_cast<uint32_t>(m_impl->lastIr.size()));
                    m_impl->lastIrRate = m_impl->rate;
                    m_state->NoteFirInstalled(static_cast<uint32_t>(m_impl->lastIr.size()), m_impl->rate);
                } else {
                    m_state->NoteFirDropped(m_impl->lastIrRate);
                    std::cerr << "[WASAPI] The FIR was sent for " << m_impl->lastIrRate
                              << " Hz; the stream now runs at " << sr
                              << " Hz, so it is dropped. Send it again for this rate.\n";
                    m_impl->lastIr.clear();
                }
            }
        }
    }
    m_state->sample_rate.store(static_cast<float>(sr));
    m_state->channels.store(ch);

    const uint32_t target = std::max<uint32_t>(sr * m_opt.latencyMs / 1000, renderFrames);
    DriftBuffer fifo(ch, sr, target, std::max<uint32_t>(target / 2, sr / 50));
    std::vector<float> scratch(static_cast<size_t>(std::max(captureFrames, renderFrames)) * ch);
    m_state->latency_frames.store(target + m_impl->eq.GetLatencySamples());
    const uint64_t under0 = m_state->underruns.load(), over0 = m_state->overruns.load();

    std::cout << "[WASAPI] " << (m_opt.sourceIsCapture ? "Input " : "Loopback of ") << "["
              << srcDev.name << "] -> EQ -> [" << snkDev.name << "], " << sr << " Hz, " << ch
              << " ch, buffer " << (1000.0 * target / sr) << " ms" << std::endl;

    // Silence first, so the render stream starts with something queued.
    BYTE* out = nullptr;
    if (SUCCEEDED(ren->GetBuffer(renderFrames, &out)))
        ren->ReleaseBuffer(renderFrames, AUDCLNT_BUFFERFLAGS_SILENT);

    DWORD task = 0;
    HANDLE mmcss = ::AvSetMmThreadCharacteristicsW(L"Pro Audio", &task);
    hr = capClient->Start();
    if (SUCCEEDED(hr)) hr = renClient->Start();
    if (FAILED(hr)) {
        std::cerr << "[WASAPI] Start: " << Hr(hr) << "\n";
        if (mmcss) ::AvRevertMmThreadCharacteristics(mmcss);
        return false;
    }
    m_state->running.store(true);

    HANDLE waits[2] = { renderEvent, m_impl->wake };
    while (m_running.load()) {
        const DWORD w = ::WaitForMultipleObjects(2, waits, FALSE, 500);
        if (w == WAIT_OBJECT_0 + 1) break;            // Close()

        // 1. Everything captured since last time: EQ, then into the FIFO.
        for (;;) {
            UINT32 packet = 0;
            hr = cap->GetNextPacketSize(&packet);
            if (FAILED(hr) || packet == 0) break;
            BYTE* data = nullptr;
            UINT32 frames = 0;
            DWORD flags = 0;
            hr = cap->GetBuffer(&data, &frames, &flags, nullptr, nullptr);
            if (FAILED(hr)) break;
            const uint32_t n = std::min<uint32_t>(frames, static_cast<uint32_t>(scratch.size() / ch));
            float* buf = scratch.data();
            if (flags & AUDCLNT_BUFFERFLAGS_SILENT)
                std::fill(buf, buf + static_cast<size_t>(n) * ch, 0.0f);
            else
                std::memcpy(buf, data, sizeof(float) * n * ch);
            cap->ReleaseBuffer(frames);
            if (m_state->enabled.load(std::memory_order_relaxed)) {
                const float pre = std::pow(10.f, m_state->preamp_db.load(std::memory_order_relaxed) / 20.f);
                if (std::isfinite(pre) && pre != 1.0f)
                    for (size_t i = 0; i < static_cast<size_t>(n) * ch; ++i) buf[i] *= pre;
                m_impl->eq.Process(buf, buf, n, ch);
                for (size_t i = 0; i < static_cast<size_t>(n) * ch; ++i) {
                    const float v = buf[i];
                    buf[i] = !(v == v) ? 0.f : (v < -1.f ? -1.f : (v > 1.f ? 1.f : v));
                }
            }
            fifo.Write(buf, n);
        }
        if (FAILED(hr)) {
            if (IsStreamGone(hr)) std::cerr << "[WASAPI] The source went away (" << Hr(hr) << ")\n";
            else std::cerr << "[WASAPI] Capture: " << Hr(hr) << "\n";
            break;
        }

        // 2. Fill what the render buffer has room for.
        UINT32 padding = 0;
        hr = renClient->GetCurrentPadding(&padding);
        if (FAILED(hr)) { std::cerr << "[WASAPI] Render: " << Hr(hr) << "\n"; break; }
        const UINT32 room = renderFrames - padding;
        if (room > 0) {
            hr = ren->GetBuffer(room, &out);
            if (FAILED(hr)) { std::cerr << "[WASAPI] Render GetBuffer: " << Hr(hr) << "\n"; break; }
            fifo.Read(reinterpret_cast<float*>(out), room);
            ren->ReleaseBuffer(room, 0);
        }
        m_state->underruns.store(under0 + fifo.Underruns(), std::memory_order_relaxed);
        m_state->overruns.store(over0 + fifo.Overruns(), std::memory_order_relaxed);
    }

    m_state->running.store(false);
    capClient->Stop();
    renClient->Stop();
    if (mmcss) ::AvRevertMmThreadCharacteristics(mmcss);
    return true;
}

}  // namespace eq
