#pragma once
#include "../DSP/EqPipeline.h"
#include "../DSP/PresetFile.h"
#include "Diagnostics.h"
#include <audioenginebaseapo.h>
#include <audiopolicy.h>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include <propkey.h>
#include <mmdeviceapi.h>
#include <wrl.h>

// COM CLSID for this APO (defined in `Equalizer.cpp`).
//
// extern "C", matching the definition in Equalizer.cpp and the declaration in
// tests/test_com_exports.cpp. This used to be declared with C++ linkage here
// while being defined with C linkage there, so a translation unit that only
// saw the header (ComExports.cpp) referenced the C++-mangled symbol while
// Equalizer.cpp emitted the C one.
extern "C" const CLSID CLSID_Equalizer;

using namespace Microsoft::WRL;

// COM aggregation is not optional for an APO. The audio engine creates every
// APO *aggregated*: CoCreateInstance with its own controlling IUnknown as
// pUnkOuter and riid = IID_IUnknown, then queries the inner unknown for the
// APO interfaces (seen in the eq-win VM's audiodg, LIVE_TEST_PLAN.md F17).
// This class used to be a WRL RuntimeClass, which cannot be aggregated, so the
// class factory answered CLASS_E_NOAGGREGATION: audiodg loaded the DLL, never
// got an instance, and ran the endpoint without it -- bit-exact unprocessed
// audio as a stream effect, and every stream failing to open (0x80040110) with
// the APO in two slots. Hence the hand-written IUnknown below: the
// interfaces' IUnknown methods delegate to the controlling unknown (the
// engine's, or our own inner one when not aggregated), and InnerUnknown is the
// non-delegating IUnknown that owns the reference count.
class Equalizer final :
    public IAudioProcessingObject,
    public IAudioProcessingObjectRT,
    public IAudioProcessingObjectConfiguration,
    public IAudioSystemEffects
{
public:
    // outer: the aggregating object's controlling IUnknown, or nullptr for a
    // standalone object. Reference counting starts at 0; whoever creates one on
    // the heap takes the first reference through GetInnerUnknown()->AddRef(),
    // and the last Release() deletes it. A stack instance (tests, the
    // registration code) is never AddRef'd and so never deleted that way.
    explicit Equalizer(IUnknown* outer = nullptr) noexcept;
    ~Equalizer();
    Equalizer(const Equalizer&) = delete;
    Equalizer& operator=(const Equalizer&) = delete;

    // The non-delegating IUnknown: what the class factory hands an
    // aggregating caller, and what owns this object's lifetime.
    IUnknown* GetInnerUnknown() noexcept { return &m_inner; }

    // IUnknown, shared by every interface below: delegates to the controlling
    // unknown, as COM requires of an aggregated object's interfaces.
    STDMETHODIMP QueryInterface(REFIID riid, void** ppvObject) override;
    STDMETHODIMP_(ULONG) AddRef() override;
    STDMETHODIMP_(ULONG) Release() override;

    // IAudioProcessingObject. Zero unless the preset has a FIR: then the FIR
    // stage's block latency (EqPipeline::GetLatencySamples, 255 frames).
    STDMETHODIMP GetLatency(HNSTIME* pTime) override;
    STDMETHODIMP Reset() override { return S_OK; }
    STDMETHODIMP GetRegistrationProperties(APO_REG_PROPERTIES** ppRegProps) override;
    STDMETHODIMP Initialize(UINT32 cbDataSize, BYTE* pbyData) override;

    // IAudioProcessingObjectRT
    STDMETHOD_(void) APOProcess(
        UINT32 u32NumInputConnections,
        APO_CONNECTION_PROPERTY** ppInputConnections,
        UINT32 u32NumOutputConnections,
        APO_CONNECTION_PROPERTY** ppOutputConnections
    ) override;

    STDMETHOD_(UINT32) CalcInputFrames(UINT32 u32OutputFrameCount) override { return u32OutputFrameCount; }
    STDMETHOD_(UINT32) CalcOutputFrames(UINT32 u32InputFrameCount) override { return u32InputFrameCount; }

    // STDMETHODIMP, not bare HRESULT: the interface declares these
    // STDMETHODCALLTYPE (__stdcall), and a bare HRESULT is __cdecl on x86.
    // x64 has only one calling convention so the mismatch was invisible
    // there, but every 32-bit build failed with "error C2695: overriding
    // virtual function differs ... only by calling convention" -- and, as a
    // knock-on, left Equalizer abstract so Make<Equalizer>() in
    // ComExports.cpp failed too. The out-of-class definitions in
    // Equalizer.cpp inherit the convention from these declarations, so they
    // need no change (same as LockForProcess/UnlockForProcess already do).
    STDMETHODIMP IsInputFormatSupported(IAudioMediaType* pOppositeFormat, IAudioMediaType* pRequestedInputFormat, IAudioMediaType** ppSupportedInputFormat) override;
    STDMETHODIMP IsOutputFormatSupported(IAudioMediaType* pOppositeFormat, IAudioMediaType* pRequestedOutputFormat, IAudioMediaType** ppSupportedOutputFormat) override;
    STDMETHODIMP GetInputChannelCount(UINT32* pu32ChannelCount) override;

    // IAudioProcessingObjectConfiguration
    STDMETHODIMP LockForProcess(
        UINT32 u32NumInputConnections,
        APO_CONNECTION_DESCRIPTOR** ppInputConnections,
        UINT32 u32NumOutputConnections,
        APO_CONNECTION_DESCRIPTOR** ppOutputConnections) override;
    STDMETHODIMP UnlockForProcess() override;

    // --- The preset file --------------------------------------------------
    //
    // The curve comes from a preset file (shared/preset_schema.json, version
    // 1 or 2: what `eq-curvegen layers --preset` and the GUI write) at
    // DefaultPresetPath(): %ProgramData%\SystemEqualizer\apo_preset.json.
    // ProgramData is readable by LocalService, which audiodg runs as.
    //
    //   - LockForProcess() reads it (non-RT, before APOProcess() may run).
    //     No file: the built-in 10-band default curve, as before.
    //   - While locked, a watcher thread looks at the file's size and write
    //     time every PollInterval() and loads it again when they change. A
    //     deleted file brings back the default curve.
    //   - A file that does not parse, breaks a schema bound, or has a FIR
    //     designed for another sample rate than the stream's is refused
    //     whole: the curve playing stays (never half a new curve). A file
    //     caught mid-write is retried on the next few polls.
    //
    // FENCING: the watcher changes the curve only through EqPipeline's
    // SetFilters / SetBandsPeaking / SetImpulseResponse / ClearImpulseResponse
    // and the atomic preamp, which publish with an atomic store and are
    // documented safe to run alongside Process(). It never calls Prepare():
    // that stays in LockForProcess(), which stops the watcher first, as
    // UnlockForProcess() and the destructor do. Polls are at least
    // kMinPollInterval apart, so two publishes cannot land inside one
    // APOProcess() call (FilterBank.h's double-buffer caveat).

    // Not COM: for tests, and for nothing else. Must be called before
    // LockForProcess(). The default path is fixed per process by
    // SetDefaultPresetPathForTesting (tests point it at a temp folder, so a
    // file on the machine running them cannot leak in).
    void SetPresetPath(const std::wstring& path) { m_presetPath = path; }
    void SetPollInterval(std::chrono::milliseconds ms) { m_pollInterval = ms < kMinPollInterval ? kMinPollInterval : ms; }
    static void SetDefaultPresetPathForTesting(const std::wstring& path);
    static std::wstring DefaultPresetPath();

    // What the curve playing came from, for tests and the diagnostic log.
    enum class CurveSource : int { Default = 0, PresetFile = 1 };
    CurveSource GetCurveSource() const noexcept { return static_cast<CurveSource>(m_source.load()); }
    // Successful preset loads and refused files since construction.
    uint32_t GetPresetLoadCount() const noexcept { return m_loads.load(); }
    uint32_t GetPresetRejectCount() const noexcept { return m_rejects.load(); }
    // The last refusal's reason (empty if none). Not RT; copies under a lock.
    std::string GetLastPresetError() const;

    static constexpr std::chrono::milliseconds kMinPollInterval{ 50 };

private:
    class InnerUnknown final : public IUnknown
    {
    public:
        explicit InnerUnknown(Equalizer& owner) noexcept : m_owner(owner) {}
        STDMETHODIMP QueryInterface(REFIID riid, void** ppvObject) override;
        STDMETHODIMP_(ULONG) AddRef() override;
        STDMETHODIMP_(ULONG) Release() override;
    private:
        Equalizer& m_owner;
    };

    InnerUnknown m_inner{ *this };
    IUnknown* m_outer;          // controlling unknown: the aggregator, or &m_inner
    volatile long m_refs = 0;   // owned by m_inner

    // The preamp, linear. Unity by default; a preset's preamp_db sets it.
    // This was a plain 0.0f behind a "// 80% volume" comment once, so the
    // shipped APO multiplied every sample by zero and output silence. Unity
    // is the right default for an equalizer: a level change should come from
    // the curve or an explicit preamp, not a hardcoded scalar the user cannot
    // see. Atomic because the preset watcher sets it while APOProcess() reads
    // it (once per block).
    std::atomic<float> m_gain{ 1.0f };
    UINT32 m_channels = 0;
    // The output's channel count: the device's, in the stream slot, where the
    // input is the stream's. When the two differ APOProcess() runs the EQ at
    // the input's count into m_mixBuffer (sized in LockForProcess(), never on
    // the audio thread) and ApoDsp::MapChannels() copies it to the output.
    UINT32 m_outChannels = 0;
    std::vector<float> m_mixBuffer;
    UINT32 m_sampleRate = 0;

    // The EQ this APO instance runs audio through: a DSP::EqPipeline, the
    // daemon's engine -- an optional FIR (up to 4096 taps) then a FilterBank
    // (any list of up to 128 biquads, PK, LSC, HSC, LP, HP, BP, NO and AP,
    // with per-channel masks and gains). Without a preset file
    // LockForProcess() gives it the default 10-band curve, the same filters
    // Equalizer10Band ran. The output matched that engine bit for bit until
    // FilterBank went to double coefficients and history; it now differs by
    // the old engine's float rounding only (-60 dB,
    // ApoProcess_OutputMatchesTheTenBandEngineItReplaced).
    //
    // This used to be two *separate* function-local `static
    // DSP::Equalizer10Band s_eq` objects -- one in LockForProcess(), one in
    // APOProcess() -- that merely shared a name. `static` inside a function
    // scopes lifetime, not identity across functions, so the instance
    // configured with the real band curve was never the one that processed
    // audio; the processing one was never Prepare()'d and so degraded to a
    // passthrough copy (silence only once m_gain's 0.0f default was applied
    // on top). That is why the APO never audibly applied its curve
    // (ARCHITECTURE.md section 7.1).
    //
    // A function-local static is also process-wide shared state across every
    // Equalizer instance, which is fragile on its own. That was latent once,
    // and since 2026-12-14 it is live: GetRegistrationProperties() reports no
    // instance limit (one instance per stream in the SFX slot), so each
    // instance must own its DSP state.
    //
    // THREADING: LockForProcess() calls m_eq.Prepare(), which reallocates the
    // filter history and the FIR's buffers, i.e. memory APOProcess() reads.
    // Those two must never overlap. They don't, because the APO contract only
    // permits APOProcess() between LockForProcess() and UnlockForProcess() --
    // the same contract that already lets m_channels/m_maxFrameCount/
    // m_formatLocked be written and read across those calls without
    // synchronisation. The preset watcher reconfigures on the fly, but only
    // through the setters EqPipeline documents as safe alongside Process(),
    // never Prepare() (see "The preset file" above). Keep it that way: any
    // other on-the-fly change needs the RT callback fenced off first; see
    // daemon/pipewire_backend.cpp's Begin/EndReconfigure for how the daemon
    // side does it.
    DSP::EqPipeline m_eq;

    // The preset file and its watcher (see "The preset file" above).
    struct FileStamp
    {
        bool exists = false;
        uint64_t size = 0;
        uint64_t writeTime = 0;
        bool operator==(const FileStamp& o) const noexcept
        {
            return exists == o.exists && size == o.size && writeTime == o.writeTime;
        }
    };
    std::wstring m_presetPath;
    std::chrono::milliseconds m_pollInterval{ 250 };
    FileStamp m_seen{};          // watcher / LockForProcess only
    int m_retries = 0;           // polls left to re-read a file that failed
    std::thread m_watcher;
    std::mutex m_watchMutex;
    std::condition_variable m_watchCv;
    bool m_stopWatch = false;    // under m_watchMutex
    std::atomic<int> m_source{ 0 };
    std::atomic<uint32_t> m_loads{ 0 };
    std::atomic<uint32_t> m_rejects{ 0 };
    mutable std::mutex m_errorMutex;
    std::string m_lastError;

    void ApplyDefaultCurve() noexcept;
    bool ApplyPreset(const DSP::EnginePreset& preset, std::string& why) noexcept;
    // Reads the file if its stamp changed (or a retry is due) and applies it.
    void PollPresetFile();
    void StartWatcher();
    void StopWatcher() noexcept;
    void WatchLoop();
    void NoteReject(const std::string& why);

    // Frame capacity of the locked connections (the smaller of the input and
    // output descriptors' u32MaxFrameCount). APOProcess() clamps the caller's
    // u32ValidFrameCount to this before writing.
    UINT32 m_maxFrameCount = 0;

    // Set by LockForProcess() only once the negotiated format has been
    // verified as 32-bit float. APOProcess() reinterpret_casts the connection
    // buffers as float*, so it must not run at all when this is false.
    bool m_formatLocked = false;

#ifdef EQUALIZER_ENABLE_FILE_LOG
    // Diagnostic builds only: APOProcess() logs its first call, once.
    bool m_tracedProcess = false;
#endif

    HRESULT LockForProcessChecked(
        UINT32 u32NumInputConnections,
        APO_CONNECTION_DESCRIPTOR** ppInputConnections,
        UINT32 u32NumOutputConnections,
        APO_CONNECTION_DESCRIPTOR** ppOutputConnections);
};