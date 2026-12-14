#include "Equalizer.h"
#include "ApoDsp.h"
#include "BandEqualizer.h"
#include "Diagnostics.h"
#include "../DSP/FilterBank.h"
#include <initguid.h>
#include <ksmedia.h>
#include <mmreg.h>
#include <algorithm>
#include <array>
#include <iostream>
#include <string>
#include <wrl/module.h>

// COM CLSID for this APO: {8E259F55-B32B-4FB8-8995-5965798B2C08}
//
// This replaces a hand-typed placeholder ({12345678-9ABC-4DEF-8011-...})
// that was shipped as-is next to a "generate your own" comment. A CLSID is
// a machine-global registry key; a made-up, obviously-patterned value risks
// colliding with anyone else who typed the same digits.
//
// MIGRATION: any machine where the old CLSID was already registered still
// has those keys. Unregister with the OLD value before installing this
// build, or the stale HKLM\Software\Classes\CLSID and APO-catalog entries
// are orphaned. See LOCAL_TEST_GUIDE.md.
//
// Kept in sync with installer/EqualizerTest.inf and LOCAL_TEST_GUIDE.md.
extern "C" const CLSID CLSID_Equalizer =
{ 0x8e259f55, 0xb32b, 0x4fb8, { 0x89, 0x95, 0x59, 0x65, 0x79, 0x8b, 0x2c, 0x08 } };

namespace
{
    // The processing path in APOProcess() reinterpret_casts the connection
    // buffers as float*. Nothing used to enforce that: IsInputFormatSupported
    // and IsOutputFormatSupported only null-checked their argument and
    // returned S_OK, so a 16-bit endpoint would be read as float -- garbage
    // audio and a 2x buffer over-read. Check the format for real.
    bool IsFloat32Format(const WAVEFORMATEX* wf) noexcept
    {
        if (!wf)
            return false;

        if (wf->wBitsPerSample != 32)
            return false;

        if (wf->wFormatTag == WAVE_FORMAT_IEEE_FLOAT)
            return true;

        if (wf->wFormatTag == WAVE_FORMAT_EXTENSIBLE &&
            wf->cbSize >= sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX))
        {
            const auto* ext = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(wf);
            return IsEqualGUID(ext->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT) != 0;
        }

        return false;
    }

    HRESULT CheckFormatSupported(IAudioMediaType* requested, IAudioMediaType** ppSupported) noexcept
    {
        // Per the IAudioProcessingObject contract this out-parameter must be
        // set (to null) even on the failure paths; it was never touched at
        // all before, leaving the caller's pointer uninitialised.
        if (ppSupported)
            *ppSupported = nullptr;

        if (!requested)
            return E_INVALIDARG;

        const WAVEFORMATEX* wf = requested->GetAudioFormat();
        if (!wf)
            return APOERR_INVALID_CONNECTION_FORMAT;

        if (!IsFloat32Format(wf))
            return APOERR_FORMAT_NOT_SUPPORTED;

        if (ppSupported)
        {
            *ppSupported = requested;
            requested->AddRef();
        }
        return S_OK;
    }
}

Equalizer::Equalizer(IUnknown* outer) noexcept
    : m_outer(outer ? outer : static_cast<IUnknown*>(&m_inner))
{
    try { m_presetPath = DefaultPresetPath(); } catch (...) {}
    // DllCanUnloadNow() asks WRL's module whether any objects are alive. This
    // class is not a WRL RuntimeClass any more (see Equalizer.h), so it keeps
    // that count itself.
    Module<InProc>::GetModule().IncrementObjectCount();
}

Equalizer::~Equalizer()
{
    StopWatcher();
    Module<InProc>::GetModule().DecrementObjectCount();
}

// --- The preset file -------------------------------------------------------
// See "The preset file" in Equalizer.h for the contract and the fencing.

namespace
{
    // The FIR stage's analysis block (the daemon's kFirBlockSize) and its
    // largest impulse response (EnginePreset::kMaxFirTaps). Latency while a
    // FIR is loaded: kFirBlockSize - 1 frames.
    constexpr uint32_t kFirBlockSize = 256;
    constexpr uint32_t kFirMaxTaps = DSP::EnginePreset::kMaxFirTaps;
    // A preset is a few kB, or ~70 kB with a 4096-tap FIR. Anything far
    // bigger is not one, and is not read into audiodg's memory.
    constexpr uint64_t kMaxPresetBytes = 4u * 1024u * 1024u;
    // Polls a failed file is re-read on with an unchanged stamp: a writer
    // may still have been writing it.
    constexpr int kRetriesPerStamp = 3;

    std::mutex g_defaultPathMutex;
    std::wstring g_defaultPathOverride;

    std::wstring Widen(const std::string& s)
    {
        std::wstring w;
        for (char c : s) w += static_cast<wchar_t>(static_cast<unsigned char>(c));
        return w;
    }

    void LogLine(const std::wstring& line) noexcept
    {
        Diagnostics::DebugLog(line.c_str());
        Diagnostics::AppendFileLine(Diagnostics::kDefaultLogPath, line.c_str());
    }

    bool ReadWholeFile(const std::wstring& path, std::string& out, std::string& why)
    {
        // Share everything: the writer (CurveGen, the GUI, an editor) may
        // hold it open, or replace it, while this reads.
        HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                               nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (h == INVALID_HANDLE_VALUE)
        {
            why = "cannot open the file (error " + std::to_string(GetLastError()) + ")";
            return false;
        }
        LARGE_INTEGER size{};
        bool ok = GetFileSizeEx(h, &size) != 0;
        if (ok && static_cast<uint64_t>(size.QuadPart) > kMaxPresetBytes)
        {
            why = "the file is larger than 4 MiB; not a preset";
            ok = false;
        }
        if (ok)
        {
            out.assign(static_cast<size_t>(size.QuadPart), '\0');
            size_t done = 0;
            while (ok && done < out.size())
            {
                DWORD got = 0;
                ok = ReadFile(h, &out[done], static_cast<DWORD>(out.size() - done), &got, nullptr) != 0;
                if (ok && got == 0) out.resize(done);   // shrank while reading
                done += got;
            }
            if (!ok) why = "cannot read the file (error " + std::to_string(GetLastError()) + ")";
        }
        CloseHandle(h);
        return ok;
    }
}

void Equalizer::SetDefaultPresetPathForTesting(const std::wstring& path)
{
    std::lock_guard<std::mutex> lock(g_defaultPathMutex);
    g_defaultPathOverride = path;
}

std::wstring Equalizer::DefaultPresetPath()
{
    {
        std::lock_guard<std::mutex> lock(g_defaultPathMutex);
        if (!g_defaultPathOverride.empty())
            return g_defaultPathOverride;
    }
    wchar_t dir[MAX_PATH]{};
    const DWORD n = GetEnvironmentVariableW(L"ProgramData", dir, MAX_PATH);
    std::wstring base = (n > 0 && n < MAX_PATH) ? std::wstring(dir, n) : std::wstring(L"C:\\ProgramData");
    return base + L"\\SystemEqualizer\\apo_preset.json";
}

std::string Equalizer::GetLastPresetError() const
{
    std::lock_guard<std::mutex> lock(m_errorMutex);
    return m_lastError;
}

void Equalizer::NoteReject(const std::string& why)
{
    {
        std::lock_guard<std::mutex> lock(m_errorMutex);
        m_lastError = why;
    }
    m_rejects.fetch_add(1);
    LogLine(L"Preset refused, the curve playing stays: " + Widen(why));
}

STDMETHODIMP Equalizer::GetLatency(HNSTIME* pTime)
{
    if (!pTime) return E_POINTER;
    const uint32_t frames = m_eq.GetLatencySamples();
    *pTime = (m_sampleRate != 0 && frames != 0)
        ? static_cast<HNSTIME>((static_cast<uint64_t>(frames) * 10000000ull) / m_sampleRate)
        : 0;
    return S_OK;
}

void Equalizer::ApplyDefaultCurve() noexcept
{
    BandEqualizer bands;
    std::array<float, BandEqualizer::BandCount> centers{};
    std::array<float, BandEqualizer::BandCount> gains{};
    const auto& b = bands.GetBands();
    for (size_t i = 0; i < BandEqualizer::BandCount; ++i)
    {
        centers[i] = b[i].centerHz;
        gains[i] = b[i].gainDb;
    }
    m_eq.SetBandsPeaking(centers, gains, 1.0f);
    m_eq.ClearImpulseResponse();
    m_gain.store(1.0f);
    m_source.store(static_cast<int>(CurveSource::Default));
}

bool Equalizer::ApplyPreset(const DSP::EnginePreset& preset, std::string& why) noexcept
{
    // Everything that can refuse the file is checked before anything changes.
    if (!preset.firTaps.empty() && preset.firSampleRate != m_sampleRate)
    {
        why = "its FIR was designed for " + std::to_string(preset.firSampleRate) +
              " Hz and the stream runs at " + std::to_string(m_sampleRate) +
              " Hz; make the preset again at this rate";
        return false;
    }
    if (!m_eq.SetFilters(preset.filters.data(), static_cast<uint32_t>(preset.filters.size()),
                         preset.channelGainsDb.empty() ? nullptr : preset.channelGainsDb.data(),
                         static_cast<uint32_t>(preset.channelGainsDb.size())))
    {
        why = "the engine refused the filter list";
        return false;
    }
    // Cannot fail now: ParsePreset bounds the taps to 1..4096 finite values,
    // and Prepare() sized the FIR stage for 4096.
    if (preset.firTaps.empty())
        m_eq.ClearImpulseResponse();
    else
        m_eq.SetImpulseResponse(preset.firTaps.data(), static_cast<uint32_t>(preset.firTaps.size()));
    m_gain.store(std::pow(10.0f, preset.preampDb / 20.0f));
    m_source.store(static_cast<int>(CurveSource::PresetFile));
    m_loads.fetch_add(1);
    return true;
}

void Equalizer::PollPresetFile()
{
    FileStamp now{};
    WIN32_FILE_ATTRIBUTE_DATA attrs{};
    if (GetFileAttributesExW(m_presetPath.c_str(), GetFileExInfoStandard, &attrs) &&
        !(attrs.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY))
    {
        now.exists = true;
        now.size = (static_cast<uint64_t>(attrs.nFileSizeHigh) << 32) | attrs.nFileSizeLow;
        now.writeTime = (static_cast<uint64_t>(attrs.ftLastWriteTime.dwHighDateTime) << 32) |
                        attrs.ftLastWriteTime.dwLowDateTime;
    }

    if (now == m_seen && m_retries == 0)
        return;
    const bool changed = !(now == m_seen);
    m_seen = now;
    if (changed)
        m_retries = kRetriesPerStamp;
    else
        --m_retries;

    if (!now.exists)
    {
        m_retries = 0;
        if (GetCurveSource() != CurveSource::Default)
        {
            ApplyDefaultCurve();
            LogLine(L"Preset file gone; back to the built-in default curve");
        }
        return;
    }

    std::string text, why;
    DSP::EnginePreset preset;
    if (!ReadWholeFile(m_presetPath, text, why) || !DSP::ParsePreset(text, preset, why) ||
        !ApplyPreset(preset, why))
    {
        // Count and log a refusal once per stamp, when its retries run out.
        if (m_retries == 0)
            NoteReject(why);
        return;
    }
    m_retries = 0;
    LogLine(L"Preset loaded: " + Widen(preset.name) + L" (" + std::to_wstring(preset.filters.size()) +
            L" filters, " + std::to_wstring(preset.firTaps.size()) + L" FIR taps)");
}

void Equalizer::WatchLoop()
{
    std::unique_lock<std::mutex> lock(m_watchMutex);
    while (!m_stopWatch)
    {
        m_watchCv.wait_for(lock, m_pollInterval, [this] { return m_stopWatch; });
        if (m_stopWatch)
            break;
        lock.unlock();
        PollPresetFile();
        lock.lock();
    }
}

void Equalizer::StartWatcher()
{
    StopWatcher();
    {
        std::lock_guard<std::mutex> lock(m_watchMutex);
        m_stopWatch = false;
    }
    try
    {
        m_watcher = std::thread([this] { WatchLoop(); });
    }
    catch (...)
    {
        // No thread, no live reload: the curve loaded at lock time stays.
        LogLine(L"Preset watcher could not start; the file is read at stream start only");
    }
}

void Equalizer::StopWatcher() noexcept
{
    {
        std::lock_guard<std::mutex> lock(m_watchMutex);
        m_stopWatch = true;
    }
    m_watchCv.notify_all();
    if (m_watcher.joinable())
        m_watcher.join();
}

// --- IUnknown --------------------------------------------------------------
// Every APO interface's IUnknown methods delegate to the controlling unknown.

STDMETHODIMP Equalizer::QueryInterface(REFIID riid, void** ppvObject)
{
    return m_outer->QueryInterface(riid, ppvObject);
}

STDMETHODIMP_(ULONG) Equalizer::AddRef()
{
    return m_outer->AddRef();
}

STDMETHODIMP_(ULONG) Equalizer::Release()
{
    return m_outer->Release();
}

// The non-delegating IUnknown. Its QueryInterface is the object's real one:
// IID_IUnknown answers with this inner unknown (so an aggregator gets the
// pointer it must hold), every APO interface with the object itself, AddRef'd
// through that interface -- i.e. on the controlling unknown, as COM's
// aggregation rules require.
STDMETHODIMP Equalizer::InnerUnknown::QueryInterface(REFIID riid, void** ppvObject)
{
    if (!ppvObject)
        return E_POINTER;
    *ppvObject = nullptr;

    IUnknown* itf = nullptr;
    if (IsEqualIID(riid, __uuidof(IUnknown)))
        itf = this;
    else if (IsEqualIID(riid, __uuidof(IAudioProcessingObject)))
        itf = static_cast<IAudioProcessingObject*>(&m_owner);
    else if (IsEqualIID(riid, __uuidof(IAudioProcessingObjectRT)))
        itf = static_cast<IAudioProcessingObjectRT*>(&m_owner);
    else if (IsEqualIID(riid, __uuidof(IAudioProcessingObjectConfiguration)))
        itf = static_cast<IAudioProcessingObjectConfiguration*>(&m_owner);
    else if (IsEqualIID(riid, __uuidof(IAudioSystemEffects)))
        itf = static_cast<IAudioSystemEffects*>(&m_owner);

    const HRESULT hr = itf ? S_OK : E_NOINTERFACE;
    Diagnostics::TraceIid(L"QueryInterface", riid, hr);
    if (!itf)
        return hr;

    itf->AddRef();
    *ppvObject = itf;
    return S_OK;
}

STDMETHODIMP_(ULONG) Equalizer::InnerUnknown::AddRef()
{
    return static_cast<ULONG>(InterlockedIncrement(&m_owner.m_refs));
}

STDMETHODIMP_(ULONG) Equalizer::InnerUnknown::Release()
{
    const long refs = InterlockedDecrement(&m_owner.m_refs);
    if (refs == 0)
        delete &m_owner;
    return static_cast<ULONG>(refs);
}

STDMETHODIMP Equalizer::Initialize(UINT32 cbDataSize, BYTE* /*pbyData*/)
{
#ifdef EQUALIZER_ENABLE_FILE_LOG
    wchar_t buf[96]{};
    swprintf_s(buf, L"Initialize: cbDataSize=%u", cbDataSize);
    Diagnostics::AppendFileLine(Diagnostics::kDefaultLogPath, buf);
#else
    (void)cbDataSize;
#endif
    return S_OK;
}

STDMETHODIMP Equalizer::GetRegistrationProperties(APO_REG_PROPERTIES** ppRegProps)
{
    APO_REG_PROPERTIES* props = (APO_REG_PROPERTIES*)CoTaskMemAlloc(sizeof(APO_REG_PROPERTIES));
    if (!props) return E_OUTOFMEMORY;

    props->clsid = CLSID_Equalizer;
    wcscpy_s(props->szFriendlyName, L"Equalizer");
    wcscpy_s(props->szCopyrightInfo, L"(c) Krzysztof Tarka");
    props->u32NumAPOInterfaces = 1;
    // No limit. In the SFX slot the engine makes one instance per stream
    // (each app's stream is processed before the mix), so with 1 only the
    // first stream got one: on the MAYA44 (2026-12-14) Spotify could not play
    // while another stream ran. Every other APO on that endpoint registers
    // 0xFFFFFFFF; each instance has its own m_eq and preset watcher.
    props->u32MaxInstances = 0xFFFFFFFFu;
    props->iidAPOInterfaceList[0] = __uuidof(IAudioProcessingObjectRT);
    props->u32MajorVersion = 1;
    props->u32MinorVersion = 0;
    props->u32MinInputConnections = 1;
    props->u32MaxInputConnections = 1;
    props->u32MinOutputConnections = 1;
    props->u32MaxOutputConnections = 1;
    // Input and output must share rate and sample size: this APO filters, it
    // does not resample, and APOProcess() writes as many frames as it reads.
    // With APO_FLAG_NONE the engine may connect a 44.1 kHz input to a 48 kHz
    // output, expecting the APO to resample; the copy then runs at the wrong
    // rate and the stream crackles (Windows' notification sounds on the
    // MAYA44, 2026-12-14). The channel count may differ, and must be allowed
    // to: in the stream slot the input is the stream's and the output the
    // device's, so with SAMPLESPERFRAME_MUST_MATCH every stereo stream on the
    // 4-channel MAYA44 failed to open (Spotify, the same day); APOProcess()
    // maps the channels instead. Equalizer APO registers 0xD (in place + rate
    // + sample size, no channel flag); not in place here (see APOProcess).
    props->Flags = static_cast<APO_FLAG>(APO_FLAG_FRAMESPERSECOND_MUST_MATCH |
                                         APO_FLAG_BITSPERSAMPLE_MUST_MATCH);

    *ppRegProps = props;
    Diagnostics::TraceHr(L"GetRegistrationProperties", S_OK);
    return S_OK;
}

// Real-time processing function
void Equalizer::APOProcess(
    UINT32 u32NumInputConnections,
    APO_CONNECTION_PROPERTY** ppInputConnections,
    UINT32 u32NumOutputConnections,
    APO_CONNECTION_PROPERTY** ppOutputConnections)
{
    if (u32NumInputConnections == 0 || u32NumOutputConnections == 0)
        return;

    APO_CONNECTION_PROPERTY* inConn = ppInputConnections[0];
    APO_CONNECTION_PROPERTY* outConn = ppOutputConnections[0];
    if (!inConn || !outConn)
        return;

    // Never process more frames than LockForProcess() said the connections
    // can hold. u32ValidFrameCount is supplied by the caller each block and
    // was previously used unchecked to drive writes into outConn->pBuffer.
    UINT32 frameCount = inConn->u32ValidFrameCount;
    if (m_maxFrameCount != 0 && frameCount > m_maxFrameCount)
        frameCount = m_maxFrameCount;

    const float* in = reinterpret_cast<const float*>(inConn->pBuffer);
    float* out = reinterpret_cast<float*>(outConn->pBuffer);

#ifdef EQUALIZER_ENABLE_FILE_LOG
    // File I/O on the audio thread: tolerable once, in a diagnostic build only.
    if (!m_tracedProcess)
    {
        m_tracedProcess = true;
        wchar_t buf[160]{};
        swprintf_s(buf, L"APOProcess: first call frames=%u locked=%d in=%p out=%p flags=%d",
            frameCount, m_formatLocked ? 1 : 0, in, out, static_cast<int>(inConn->u32BufferFlags));
        Diagnostics::AppendFileLine(Diagnostics::kDefaultLogPath, buf);
    }
#endif

    if (frameCount == 0 || !in || !out)
    {
        outConn->u32ValidFrameCount = 0;
        return;
    }

    // LockForProcess() rejects any format we can't safely reinterpret as
    // float32; if it never ran (or rejected), don't touch the buffers.
    if (!m_formatLocked)
    {
        outConn->u32ValidFrameCount = 0;
        return;
    }

    const UINT32 channels = (m_channels != 0) ? m_channels : 2;
    const UINT32 outChannels = (m_outChannels != 0) ? m_outChannels : channels;
    // With the channel counts different, the EQ runs at the input's count into
    // m_mixBuffer and is mapped to the output afterwards.
    const bool mapped = outChannels != channels;
    float* work = out;
    if (mapped)
    {
        if (m_mixBuffer.size() < static_cast<size_t>(frameCount) * channels)
        {
            outConn->u32ValidFrameCount = 0;
            return;
        }
        work = m_mixBuffer.data();
    }

    // A BUFFER_SILENT input carries no samples to read: its contents are
    // undefined. Run silence through the EQ instead, so the filters' tail still
    // rings out rather than stopping dead.
    const bool silentIn = inConn->u32BufferFlags == BUFFER_SILENT;
    if (silentIn)
    {
        std::fill(work, work + static_cast<size_t>(frameCount) * channels, 0.0f);
        in = work;
    }

    // m_eq is the same instance LockForProcess() prepared and configured --
    // see the note on its declaration in Equalizer.h for why this used to be
    // a function-local static and what that broke.
    const UINT32 written = ApoDsp::ProcessBlock(in, work, frameCount, channels,
                                                m_gain.load(std::memory_order_relaxed), m_eq);
    if (mapped)
        ApoDsp::MapChannels(work, channels, out, outChannels, written);

    outConn->u32ValidFrameCount = written;
    // This APO does not process in place (Flags = APO_FLAG_NONE), so the output
    // connection's flags are ours to set, and the engine reads them: they were
    // never set before. BUFFER_VALID because even silent input leaves the
    // filters' tail in the output.
    outConn->u32BufferFlags = BUFFER_VALID;
}

namespace
{
    void TraceFormat([[maybe_unused]] const wchar_t* what, [[maybe_unused]] IAudioMediaType* type,
                     [[maybe_unused]] HRESULT hr) noexcept
    {
#ifdef EQUALIZER_ENABLE_FILE_LOG
        const WAVEFORMATEX* wf = type ? type->GetAudioFormat() : nullptr;
        wchar_t buf[192]{};
        if (wf)
            swprintf_s(buf, L"%s: tag=0x%04X sr=%lu ch=%hu bits=%hu cb=%hu -> 0x%08lX", what,
                wf->wFormatTag, wf->nSamplesPerSec, wf->nChannels, wf->wBitsPerSample, wf->cbSize,
                static_cast<unsigned long>(hr));
        else
            swprintf_s(buf, L"%s: (no format) -> 0x%08lX", what, static_cast<unsigned long>(hr));
        Diagnostics::AppendFileLine(Diagnostics::kDefaultLogPath, buf);
#endif
    }
}

HRESULT Equalizer::IsInputFormatSupported(IAudioMediaType* /*pOppositeFormat*/, IAudioMediaType* pRequestedInputFormat,
	IAudioMediaType** ppSupportedInputFormat)
{
	const HRESULT hr = CheckFormatSupported(pRequestedInputFormat, ppSupportedInputFormat);
	TraceFormat(L"IsInputFormatSupported", pRequestedInputFormat, hr);
	return hr;
}

HRESULT Equalizer::IsOutputFormatSupported(IAudioMediaType* /*pOppositeFormat*/, IAudioMediaType* pRequestedOutputFormat,
	IAudioMediaType** ppSupportedOutputFormat)
{
	const HRESULT hr = CheckFormatSupported(pRequestedOutputFormat, ppSupportedOutputFormat);
	TraceFormat(L"IsOutputFormatSupported", pRequestedOutputFormat, hr);
	return hr;
}

HRESULT Equalizer::GetInputChannelCount(UINT32* pu32ChannelCount)
{
	if (pu32ChannelCount == nullptr)
		return E_POINTER;
	*pu32ChannelCount = 2; // Stereo
	return S_OK;
}

HRESULT Equalizer::LockForProcess(UINT32 u32NumInputConnections, APO_CONNECTION_DESCRIPTOR** ppInputConnections,
	UINT32 u32NumOutputConnections, APO_CONNECTION_DESCRIPTOR** ppOutputConnections)
{
    Diagnostics::DebugLog(L"LockForProcess: entered");
    Diagnostics::AppendFileLine(Diagnostics::kDefaultLogPath, L"LockForProcess: entered");
    const HRESULT hr = LockForProcessChecked(u32NumInputConnections, ppInputConnections,
        u32NumOutputConnections, ppOutputConnections);
    Diagnostics::TraceHr(L"LockForProcess", hr);
    return hr;
}

HRESULT Equalizer::LockForProcessChecked(UINT32 u32NumInputConnections, APO_CONNECTION_DESCRIPTOR** ppInputConnections,
	UINT32 u32NumOutputConnections, APO_CONNECTION_DESCRIPTOR** ppOutputConnections)
{

    if (u32NumInputConnections != 1 || u32NumOutputConnections != 1)
        return APOERR_NUM_CONNECTIONS_INVALID;

    if (!ppInputConnections || !ppOutputConnections || !ppInputConnections[0] || !ppOutputConnections[0])
        return E_INVALIDARG;

    // Prepare() below reallocates what the watcher's setters publish into;
    // a second LockForProcess() without an Unlock must not race it.
    StopWatcher();

    IAudioMediaType* fmt = ppInputConnections[0]->pFormat;
    if (!fmt)
        return APOERR_INVALID_CONNECTION_FORMAT;

    WAVEFORMATEX const* wf = fmt->GetAudioFormat();
    if (!wf)
        return APOERR_INVALID_CONNECTION_FORMAT;

    // APOProcess() reinterprets the connection buffers as float*, so refuse
    // to lock onto anything else rather than producing noise from a 16-bit
    // stream (and over-reading its buffer by 2x while doing so).
    if (!IsFloat32Format(wf))
    {
        Diagnostics::DebugLog(L"LockForProcess: rejected non-float32 format");
        return APOERR_FORMAT_NOT_SUPPORTED;
    }

    m_channels = wf->nChannels;
    if (m_channels == 0)
        return APOERR_INVALID_CONNECTION_FORMAT;

    // The output must be at the input's rate: APOProcess() writes frame for
    // frame. The registration flags ask the engine for that; refuse a lock
    // that does not keep to it rather than play at the wrong rate. The channel
    // count may differ (the stream's in, the device's out): mapped per block.
    IAudioMediaType* outFmt = ppOutputConnections[0]->pFormat;
    const WAVEFORMATEX* owf = outFmt ? outFmt->GetAudioFormat() : nullptr;
    if (!owf || !IsFloat32Format(owf) || owf->nSamplesPerSec != wf->nSamplesPerSec ||
        owf->nChannels == 0)
    {
        Diagnostics::DebugLog(L"LockForProcess: output format differs from the input");
        return APOERR_FORMAT_NOT_SUPPORTED;
    }
    m_outChannels = owf->nChannels;

    // Remember the frame capacity so APOProcess() can clamp to it.
    m_maxFrameCount = ppInputConnections[0]->u32MaxFrameCount;
    const UINT32 outMaxFrames = ppOutputConnections[0]->u32MaxFrameCount;
    if (outMaxFrames < m_maxFrameCount)
        m_maxFrameCount = outMaxFrames;

    if (m_outChannels != m_channels)
    {
        try { m_mixBuffer.assign(static_cast<size_t>(m_maxFrameCount) * m_channels, 0.0f); }
        catch (...) { return E_OUTOFMEMORY; }
    }
    else
        m_mixBuffer.clear();

    m_sampleRate = wf->nSamplesPerSec;
    m_formatLocked = true;

    {
        wchar_t buf[256]{};
        swprintf_s(buf, L"LockForProcess: sr=%lu ch=%hu out ch=%hu bits=%hu", wf->nSamplesPerSec, wf->nChannels,
                   owf->nChannels, wf->wBitsPerSample);
        Diagnostics::DebugLog(buf);
        Diagnostics::AppendFileLine(Diagnostics::kDefaultLogPath, buf);
    }

    // Prepare the instance APOProcess() actually runs audio through, give it
    // the default 10-band curve, then the preset file's if there is a valid
    // one, and start watching the file.
    if (!m_eq.Prepare(static_cast<float>(wf->nSamplesPerSec), static_cast<uint32_t>(wf->nChannels),
                      kFirBlockSize, kFirMaxTaps))
    {
        m_formatLocked = false;
        return E_OUTOFMEMORY;
    }
    ApplyDefaultCurve();
    m_seen = FileStamp{};
    m_retries = 0;
    PollPresetFile();
    m_eq.Reset();
    StartWatcher();

    return S_OK;
}

HRESULT Equalizer::UnlockForProcess()
{
	Diagnostics::TraceHr(L"UnlockForProcess", S_OK);
	StopWatcher();
	m_formatLocked = false;
	m_maxFrameCount = 0;
	m_channels = 0;
	m_outChannels = 0;
	return S_OK;
}

