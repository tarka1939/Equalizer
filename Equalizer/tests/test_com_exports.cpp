/*
 * test_com_exports.cpp — Unit tests for the exported COM entry points in
 * ComExports.cpp (DllGetClassObject, DllCanUnloadNow, EqualizerClassFactory)
 * plus a direct test of Equalizer::APOProcess using the real
 * APO_CONNECTION_PROPERTY layout, verified against Microsoft's
 * documentation:
 * https://learn.microsoft.com/windows/win32/api/audioapotypes/ns-audioapotypes-apo_connection_property
 *
 *   typedef struct APO_CONNECTION_PROPERTY {
 *     UINT_PTR         pBuffer;
 *     UINT32           u32ValidFrameCount;
 *     APO_BUFFER_FLAGS u32BufferFlags;
 *     UINT32           u32Signature;
 *   } APO_CONNECTION_PROPERTY;
 *
 * Windows-only (COM, audioenginebaseapo.h) -- builds via
 * EqualizerComExportsTests.vcxproj, not the cross-platform CMake build.
 * An earlier version of this comment said the project could not be compiled
 * or run here; that was wrong, and it is why several real breakages sat
 * unnoticed. It builds and runs with MSVC (see CLAUDE.md for activating the
 * toolchain).
 *
 * Deliberately NOT covered here: DllRegisterServer / DllUnregisterServer.
 * Both write to the real HKEY_LOCAL_MACHINE registration paths and require
 * admin rights -- see LOCAL_TEST_GUIDE.md for the existing manual
 * install/verify/uninstall procedure. The registry logic those two
 * functions call into (RegistryUtil.cpp) IS unit tested, but against a
 * HKEY_CURRENT_USER scratch key -- see test_registry_util.cpp.
 *
 * No external test framework (same hand-rolled pattern as the rest of the
 * project's tests).
 */
#include "../Equalizer.h"
#include "../ApoDsp.h"
#include "../BandEqualizer.h"
#include "../../DSP/Equalizer10Band.h"

#include <array>
#include <atomic>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <thread>
#include <vector>

// Exported from ComExports.cpp; CLSID_Equalizer is defined in Equalizer.cpp.
extern "C" const CLSID CLSID_Equalizer;
STDAPI DllGetClassObject(REFCLSID rclsid, REFIID riid, void** ppv);
STDAPI DllCanUnloadNow(void);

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
#define RUN_TEST(fn) do { g_currentTest = #fn; fn(); } while (0)

// Some unrelated CLSID -- only needs to not equal CLSID_Equalizer.
const CLSID kUnknownClsid = { 0x11111111, 0x2222, 0x3333, { 0x44,0x44,0x44,0x44,0x44,0x44,0x44,0x44 } };

void DllGetClassObject_UnknownClsidFails() {
    IClassFactory* factory = nullptr;
    HRESULT hr = DllGetClassObject(kUnknownClsid, __uuidof(IClassFactory), reinterpret_cast<void**>(&factory));
    CHECK(hr == CLASS_E_CLASSNOTAVAILABLE);
    CHECK(factory == nullptr);
}

void DllGetClassObject_KnownClsidSucceeds() {
    IClassFactory* factory = nullptr;
    HRESULT hr = DllGetClassObject(CLSID_Equalizer, __uuidof(IClassFactory), reinterpret_cast<void**>(&factory));
    CHECK(SUCCEEDED(hr));
    CHECK(factory != nullptr);
    if (factory) factory->Release();
}

void ClassFactory_CreateInstance_AggregationMustAskForIUnknown() {
    IClassFactory* factory = nullptr;
    HRESULT hr = DllGetClassObject(CLSID_Equalizer, __uuidof(IClassFactory), reinterpret_cast<void**>(&factory));
    CHECK(SUCCEEDED(hr) && factory != nullptr);
    if (!factory) return;

    // COM's aggregation rule: an aggregating caller must ask for IUnknown (it
    // needs the inner, non-delegating unknown). Anything else is refused before
    // pUnkOuter is touched, so a non-null sentinel is safe here.
    IUnknown* fakeOuter = reinterpret_cast<IUnknown*>(1);
    IAudioProcessingObject* apo = nullptr;
    HRESULT hr2 = factory->CreateInstance(fakeOuter, __uuidof(IAudioProcessingObject), reinterpret_cast<void**>(&apo));
    CHECK(hr2 == CLASS_E_NOAGGREGATION);
    CHECK(apo == nullptr);
    factory->Release();
}

// A controlling unknown, standing in for the audio engine's own object. It
// counts its references and answers QueryInterface for IUnknown itself, so a
// test can see which calls an aggregated Equalizer delegates to it.
class FakeOuter final : public IUnknown {
public:
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_POINTER;
        ++queries;
        if (IsEqualIID(riid, __uuidof(IUnknown))) { *ppv = this; AddRef(); return S_OK; }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    ULONG STDMETHODCALLTYPE AddRef() override  { return static_cast<ULONG>(++refs); }
    ULONG STDMETHODCALLTYPE Release() override { return static_cast<ULONG>(--refs); }
    long refs = 1;
    int queries = 0;
};

void ClassFactory_CreateInstance_SupportsAggregation() {
    // The regression guard for LIVE_TEST_PLAN.md F17. audiodg creates every
    // APO aggregated -- pUnkOuter set, riid = IID_IUnknown -- and this factory
    // used to answer CLASS_E_NOAGGREGATION, so the engine loaded the DLL and
    // then ran the endpoint without the APO (bit-exact unprocessed audio).
    CHECK(DllCanUnloadNow() == S_OK);

    IClassFactory* factory = nullptr;
    HRESULT hr = DllGetClassObject(CLSID_Equalizer, __uuidof(IClassFactory), reinterpret_cast<void**>(&factory));
    CHECK(SUCCEEDED(hr) && factory != nullptr);
    if (!factory) return;

    FakeOuter outer;
    IUnknown* inner = nullptr;
    hr = factory->CreateInstance(&outer, __uuidof(IUnknown), reinterpret_cast<void**>(&inner));
    CHECK(hr == S_OK);
    CHECK(inner != nullptr);
    if (!inner) { factory->Release(); return; }
    CHECK(outer.refs == 1);  // creating the inner object must not AddRef the outer

    // The engine queries the inner unknown for the APO interfaces. Each one it
    // gets back is AddRef'd on the *outer* -- that is what COM requires of an
    // aggregated object's interfaces.
    IAudioProcessingObjectRT* rt = nullptr;
    CHECK(inner->QueryInterface(__uuidof(IAudioProcessingObjectRT), reinterpret_cast<void**>(&rt)) == S_OK);
    CHECK(rt != nullptr);
    CHECK(outer.refs == 2);

    if (rt) {
        // Identity: QueryInterface on an aggregated interface goes to the outer,
        // so IUnknown from it is the outer's, not ours.
        IUnknown* identity = nullptr;
        CHECK(rt->QueryInterface(__uuidof(IUnknown), reinterpret_cast<void**>(&identity)) == S_OK);
        CHECK(identity == static_cast<IUnknown*>(&outer));
        CHECK(outer.queries == 1);
        if (identity) identity->Release();

        rt->Release();
        CHECK(outer.refs == 1);
    }

    for (const IID& iid : { __uuidof(IAudioProcessingObject), __uuidof(IAudioProcessingObjectConfiguration),
                            __uuidof(IAudioSystemEffects) }) {
        IUnknown* itf = nullptr;
        CHECK(inner->QueryInterface(iid, reinterpret_cast<void**>(&itf)) == S_OK);
        CHECK(itf != nullptr);
        if (itf) itf->Release();
    }
    IUnknown* none = nullptr;
    CHECK(inner->QueryInterface(kUnknownClsid, reinterpret_cast<void**>(&none)) == E_NOINTERFACE);
    CHECK(none == nullptr);
    CHECK(outer.refs == 1);

    // The inner unknown owns the object: releasing it deletes it.
    factory->Release();
    CHECK(DllCanUnloadNow() == S_FALSE);  // the Equalizer is still alive
    inner->Release();
    CHECK(DllCanUnloadNow() == S_OK);
}

void ClassFactory_CreateInstance_ProducesAudioProcessingObjectRT() {
    IClassFactory* factory = nullptr;
    HRESULT hr = DllGetClassObject(CLSID_Equalizer, __uuidof(IClassFactory), reinterpret_cast<void**>(&factory));
    CHECK(SUCCEEDED(hr) && factory != nullptr);
    if (!factory) return;

    IAudioProcessingObjectRT* rt = nullptr;
    HRESULT hr2 = factory->CreateInstance(nullptr, __uuidof(IAudioProcessingObjectRT), reinterpret_cast<void**>(&rt));
    CHECK(SUCCEEDED(hr2));
    CHECK(rt != nullptr);
    if (rt) {
        // Not aggregated: the object is its own controlling unknown, so every
        // interface answers IUnknown with the same pointer.
        IUnknown* a = nullptr;
        IAudioProcessingObject* apo = nullptr;
        CHECK(rt->QueryInterface(__uuidof(IUnknown), reinterpret_cast<void**>(&a)) == S_OK);
        CHECK(rt->QueryInterface(__uuidof(IAudioProcessingObject), reinterpret_cast<void**>(&apo)) == S_OK);
        IUnknown* b = nullptr;
        if (apo) CHECK(apo->QueryInterface(__uuidof(IUnknown), reinterpret_cast<void**>(&b)) == S_OK);
        CHECK(a != nullptr && a == b);
        if (b) b->Release();
        if (apo) apo->Release();
        if (a) a->Release();
        rt->Release();
    }
    factory->Release();
    CHECK(DllCanUnloadNow() == S_OK);  // the last Release deleted the object
}

void DllCanUnloadNow_TracksLocksAndLiveObjects() {
    // DllCanUnloadNow() answers "are there outstanding locks *or* live
    // objects", not just locks. It used to consult only the explicit
    // LockServer() counter, so it reported "safe to unload" while the audio
    // engine still held live Equalizer instances -- unloading under them is a
    // crash in audiodg. It now also consults Module<InProc>::GetObjectCount(),
    // which tracks the class factory (a WRL RuntimeClass) and every Equalizer
    // (which counts itself; it is not a RuntimeClass, see Equalizer.h).
    //
    // This test previously asserted S_OK while still holding a factory
    // reference, which is exactly the unsafe assumption the change removed.
    // Verified against the real object count: it goes 0 -> 1 on
    // DllGetClassObject, 1 -> 2 on CreateInstance, and back down to 0 on the
    // matching Releases -- so the counter is balanced, not leaked.
    CHECK(DllCanUnloadNow() == S_OK);  // nothing outstanding yet

    IClassFactory* factory = nullptr;
    HRESULT hr = DllGetClassObject(CLSID_Equalizer, __uuidof(IClassFactory), reinterpret_cast<void**>(&factory));
    CHECK(SUCCEEDED(hr) && factory != nullptr);
    if (!factory) return;

    // The factory is itself a live RuntimeClass the caller holds a reference
    // to, so the DLL is not unloadable while it is outstanding.
    CHECK(DllCanUnloadNow() == S_FALSE);

    factory->LockServer(TRUE);
    CHECK(DllCanUnloadNow() == S_FALSE);

    factory->LockServer(FALSE);
    CHECK(DllCanUnloadNow() == S_FALSE);  // lock released, but factory still alive

    factory->Release();
    CHECK(DllCanUnloadNow() == S_OK);     // now genuinely unloadable
}

void ApoProcess_WithoutLockForProcessLeavesOutputUntouched() {
    // Builds real APO_CONNECTION_PROPERTY structures and calls APOProcess()
    // directly, bypassing LockForProcess.
    //
    // This test used to assert that APOProcess still wrote a full block (of
    // silence, back when m_gain defaulted to 0.0f). APOProcess now refuses to
    // touch the buffers at all unless LockForProcess has run and accepted the
    // format -- it reports 0 valid frames and returns. That guard is the
    // point: APOProcess reinterpret_casts pBuffer to float*, and without a
    // validated format there is nothing establishing that the buffer really
    // is float32. Writing into it on that assumption is what the guard
    // prevents, so the correct expectation here is "output untouched", not
    // "output zeroed".
    //
    // The locked path -- where the curve actually gets applied -- is covered
    // by ApoProcess_AppliesTheCurveConfiguredByLockForProcess below.
    Equalizer eqObj;

    const UINT32 frames = 4;
    const UINT32 channels = 2;
    std::vector<float> inBuf(static_cast<size_t>(frames) * channels, 0.5f);
    std::vector<float> outBuf(static_cast<size_t>(frames) * channels, -9.0f);  // sentinel

    APO_CONNECTION_PROPERTY inConn{};
    inConn.pBuffer = reinterpret_cast<UINT_PTR>(inBuf.data());
    inConn.u32ValidFrameCount = frames;
    inConn.u32BufferFlags = BUFFER_VALID;

    APO_CONNECTION_PROPERTY outConn{};
    outConn.pBuffer = reinterpret_cast<UINT_PTR>(outBuf.data());
    outConn.u32ValidFrameCount = 0;
    outConn.u32BufferFlags = BUFFER_VALID;

    APO_CONNECTION_PROPERTY* inPtr = &inConn;
    APO_CONNECTION_PROPERTY* outPtr = &outConn;

    eqObj.APOProcess(1, &inPtr, 1, &outPtr);

    CHECK(outConn.u32ValidFrameCount == 0);   // reported no frames produced
    for (float v : outBuf)
        CHECK(v == -9.0f);                    // sentinel intact: never written
}

// Minimal IAudioMediaType so LockForProcess() can be driven from a test.
// Only GetAudioFormat() is ever called on this path; the rest satisfy the
// vtable. Stack-allocated in the test, so the ref count is deliberately inert.
class FakeMediaType final : public IAudioMediaType {
public:
    explicit FakeMediaType(WORD channels, DWORD sampleRate) {
        m_fmt.wFormatTag      = WAVE_FORMAT_IEEE_FLOAT;
        m_fmt.nChannels       = channels;
        m_fmt.nSamplesPerSec  = sampleRate;
        m_fmt.wBitsPerSample  = 32;
        m_fmt.nBlockAlign     = static_cast<WORD>(channels * 4);
        m_fmt.nAvgBytesPerSec = sampleRate * m_fmt.nBlockAlign;
        m_fmt.cbSize          = 0;
    }

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_POINTER;
        if (IsEqualIID(riid, __uuidof(IUnknown)) || IsEqualIID(riid, __uuidof(IAudioMediaType))) {
            *ppv = this;
            return S_OK;
        }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    ULONG STDMETHODCALLTYPE AddRef() override  { return 2; }
    ULONG STDMETHODCALLTYPE Release() override { return 1; }

    HRESULT STDMETHODCALLTYPE IsCompressedFormat(BOOL* pfCompressed) override {
        if (pfCompressed) *pfCompressed = FALSE;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE IsEqual(IAudioMediaType*, DWORD* pdwFlags) override {
        if (pdwFlags) *pdwFlags = 0;
        return S_OK;
    }
    const WAVEFORMATEX* STDMETHODCALLTYPE GetAudioFormat() override { return &m_fmt; }
    HRESULT STDMETHODCALLTYPE GetUncompressedAudioFormat(UNCOMPRESSEDAUDIOFORMAT*) override {
        return E_NOTIMPL;
    }

private:
    WAVEFORMATEX m_fmt{};
};

void ApoProcess_AppliesTheCurveConfiguredByLockForProcess() {
    // The regression guard for ARCHITECTURE.md section 7.1 and 7.6.
    //
    // LockForProcess() and APOProcess() used to declare their own
    // function-local `static DSP::Equalizer10Band s_eq` -- two separate
    // objects sharing a name. The one configured with the band curve was
    // never the one that processed audio, and the processing one was never
    // Prepare()'d, so it degraded to a passthrough copy. Separately, m_gain
    // defaulted to 0.0f, which zeroed every sample. Together those meant the
    // shipped APO could not audibly apply its curve at all.
    //
    // This test drives the real path -- LockForProcess() with a real float32
    // format, then APOProcess() -- and asserts the default curve is actually
    // audible. BandEqualizer's default is a "smiley": +3 dB at 62 Hz, 0 dB at
    // 1 kHz. So a 62 Hz tone must come out louder than it went in, while a
    // 1 kHz tone must come out at roughly unity. Under the old code the 62 Hz
    // case produced silence (m_gain == 0.0f), and with gain alone fixed it
    // would produce unity -- so this distinguishes the curve actually being
    // applied from both prior states.
    const DWORD  sr       = 48000;
    const WORD   channels = 1;
    const UINT32 frames   = 4096;

    FakeMediaType mediaType(channels, sr);

    APO_CONNECTION_DESCRIPTOR inDesc{};
    inDesc.Type             = APO_CONNECTION_BUFFER_TYPE_ALLOCATED;
    inDesc.u32MaxFrameCount = frames;
    inDesc.pFormat          = &mediaType;

    APO_CONNECTION_DESCRIPTOR outDesc = inDesc;

    APO_CONNECTION_DESCRIPTOR* inDescPtr  = &inDesc;
    APO_CONNECTION_DESCRIPTOR* outDescPtr = &outDesc;

    auto peakOf = [&](double toneHz) -> float {
        Equalizer eqObj;
        HRESULT hr = eqObj.LockForProcess(1, &inDescPtr, 1, &outDescPtr);
        CHECK(SUCCEEDED(hr));
        if (FAILED(hr)) return 0.0f;

        std::vector<float> in(frames), out(frames, 0.0f);
        for (UINT32 i = 0; i < frames; ++i)
            in[i] = 0.25f * static_cast<float>(std::sin(2.0 * 3.14159265358979 * toneHz * i / sr));

        APO_CONNECTION_PROPERTY inConn{};
        inConn.pBuffer            = reinterpret_cast<UINT_PTR>(in.data());
        inConn.u32ValidFrameCount = frames;
        inConn.u32BufferFlags     = BUFFER_VALID;

        APO_CONNECTION_PROPERTY outConn{};
        outConn.pBuffer            = reinterpret_cast<UINT_PTR>(out.data());
        outConn.u32ValidFrameCount = 0;
        outConn.u32BufferFlags     = BUFFER_VALID;

        APO_CONNECTION_PROPERTY* inPtr  = &inConn;
        APO_CONNECTION_PROPERTY* outPtr = &outConn;
        eqObj.APOProcess(1, &inPtr, 1, &outPtr);
        CHECK(outConn.u32ValidFrameCount == frames);

        // Skip the filter's settling transient before measuring.
        float peak = 0.0f;
        for (UINT32 i = frames / 2; i < frames; ++i)
            peak = (std::fabs(out[i]) > peak) ? std::fabs(out[i]) : peak;
        return peak;
    };

    const float bassPeak = peakOf(62.0);
    const float midPeak  = peakOf(1000.0);

    // Not silence -- this alone fails against the old m_gain == 0.0f default.
    CHECK(bassPeak > 0.01f);
    CHECK(midPeak  > 0.01f);

    // 1 kHz sits on a 0 dB band, so it passes through at roughly unity.
    CHECK(midPeak > 0.20f && midPeak < 0.30f);

    // 62 Hz sits on a +3 dB band (~1.41x). Passthrough would leave it at
    // 0.25, so requiring a clear boost is what pins the curve being applied.
    CHECK(bassPeak > 0.30f);
}

void ApoProcess_OutputMatchesTheTenBandEngineItReplaced() {
    // Equalizer::m_eq became a DSP::FilterBank (was DSP::Equalizer10Band).
    // Drive the real LockForProcess() -> APOProcess() path on a stereo
    // chirp and compare with the old engine set to the same default curve.
    // Every sample was identical until FilterBank went to double
    // coefficients and history; now they agree to the old engine's float
    // rounding (well under the 0.25 dB L4 judged by), so the L4 results on
    // real hardware (LIVE_TEST_PLAN.md) still describe this DLL.
    const DWORD  sr       = 48000;
    const WORD   channels = 2;
    const UINT32 frames   = 4096;

    FakeMediaType mediaType(channels, sr);
    APO_CONNECTION_DESCRIPTOR inDesc{};
    inDesc.Type             = APO_CONNECTION_BUFFER_TYPE_ALLOCATED;
    inDesc.u32MaxFrameCount = frames;
    inDesc.pFormat          = &mediaType;
    APO_CONNECTION_DESCRIPTOR outDesc = inDesc;
    APO_CONNECTION_DESCRIPTOR* inDescPtr  = &inDesc;
    APO_CONNECTION_DESCRIPTOR* outDescPtr = &outDesc;

    std::vector<float> in(frames * channels), out(frames * channels, 0.0f);
    for (UINT32 i = 0; i < frames; ++i) {
        const double t = static_cast<double>(i) / sr;
        in[2 * i]     = 0.3f * static_cast<float>(std::sin(2.0 * 3.14159265358979 * (30.0 + 3000.0 * t) * t));
        in[2 * i + 1] = 0.3f * static_cast<float>(std::sin(2.0 * 3.14159265358979 * 62.0 * t));
    }

    Equalizer eqObj;
    CHECK(SUCCEEDED(eqObj.LockForProcess(1, &inDescPtr, 1, &outDescPtr)));
    APO_CONNECTION_PROPERTY inConn{};
    inConn.pBuffer            = reinterpret_cast<UINT_PTR>(in.data());
    inConn.u32ValidFrameCount = frames;
    inConn.u32BufferFlags     = BUFFER_VALID;
    APO_CONNECTION_PROPERTY outConn{};
    outConn.pBuffer        = reinterpret_cast<UINT_PTR>(out.data());
    outConn.u32BufferFlags = BUFFER_VALID;
    APO_CONNECTION_PROPERTY* inPtr  = &inConn;
    APO_CONNECTION_PROPERTY* outPtr = &outConn;
    eqObj.APOProcess(1, &inPtr, 1, &outPtr);
    CHECK(outConn.u32ValidFrameCount == frames);

    // The old engine: Equalizer10Band with BandEqualizer's default curve, Q 1.
    BandEqualizer bands;
    std::array<float, 10> centres{}, gains{};
    for (size_t i = 0; i < 10; ++i) {
        centres[i] = bands.GetBands()[i].centerHz;
        gains[i]   = bands.GetBands()[i].gainDb;
    }
    DSP::Equalizer10Band ten;
    ten.Prepare(static_cast<float>(sr), channels);
    ten.SetBandsPeaking(centres, gains, 1.0f);
    ten.Reset();
    std::vector<float> ref(in.size());
    ApoDsp::ProcessBlock(in.data(), ref.data(), frames, channels, 1.0f, ten);

    float worst = 0.0f;
    for (size_t i = 0; i < ref.size(); ++i)
        worst = std::fmax(worst, std::fabs(out[i] - ref[i]));
    CHECK(worst < 1e-3f);   // -60 dB below full scale; the signal is 0.3
    CHECK(out[2 * (frames - 1) + 1] != in[2 * (frames - 1) + 1]);   // and the curve is not flat
}

// --- The preset file (Equalizer.h, "The preset file") ----------------------
//
// Every test writes its preset into its own folder under %TEMP%; main()
// points the default path at a folder that never exists, so no test (and
// none of the ones above) can pick up a file on the machine running them.

std::wstring g_tempRoot;

std::wstring TempPresetPath(const wchar_t* name) {
    if (g_tempRoot.empty()) {
        wchar_t tmp[MAX_PATH]{};
        GetTempPathW(MAX_PATH, tmp);
        g_tempRoot = std::wstring(tmp) + L"eq_apo_preset_tests_" + std::to_wstring(GetCurrentProcessId());
        CreateDirectoryW(g_tempRoot.c_str(), nullptr);
    }
    return g_tempRoot + L"\\" + name + L".json";
}

void WriteText(const std::wstring& path, const std::string& text) {
    // Write a sibling and move it over the old one, as a careful writer does;
    // the watcher must also cope with a plain overwrite (see the bad-file case).
    const std::wstring tmp = path + L".part";
    HANDLE h = CreateFileW(tmp.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    CHECK(h != INVALID_HANDLE_VALUE);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD wrote = 0;
    WriteFile(h, text.data(), static_cast<DWORD>(text.size()), &wrote, nullptr);
    CloseHandle(h);
    CHECK(MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING) != 0);
}

// Waits (up to 3 s) for `cond`; the watcher polls every 50 ms in these tests.
template <class F>
bool WaitFor(F cond) {
    for (int i = 0; i < 300; ++i) {
        if (cond()) return true;
        Sleep(10);
    }
    return cond();
}

std::string PkPreset(const char* name, float fc, float gainDb, float preampDb, const char* extra = "") {
    char buf[512];
    std::snprintf(buf, sizeof buf,
        "{\n  \"version\": 2,\n  \"name\": \"%s\",\n  \"preamp_db\": %.2f,\n  \"filters\": [\n"
        "    {\"type\": \"PK\", \"fc\": %.2f, \"q\": 1.0, \"gain_db\": %.2f, \"enabled\": true}\n  ]%s\n}\n",
        name, preampDb, fc, gainDb, extra);
    return buf;
}

// One locked APO instance at 48 kHz with `channels` channels.
struct LockedApo {
    static constexpr DWORD kSr = 48000;
    static constexpr UINT32 kFrames = 4096;
    FakeMediaType media;
    APO_CONNECTION_DESCRIPTOR inDesc{}, outDesc{};
    APO_CONNECTION_DESCRIPTOR* inDescPtr = &inDesc;
    APO_CONNECTION_DESCRIPTOR* outDescPtr = &outDesc;
    Equalizer apo;
    WORD channels;

    LockedApo(WORD ch, const std::wstring& presetPath, DWORD sr = kSr) : media(ch, sr), channels(ch) {
        inDesc.Type = APO_CONNECTION_BUFFER_TYPE_ALLOCATED;
        inDesc.u32MaxFrameCount = kFrames;
        inDesc.pFormat = &media;
        outDesc = inDesc;
        apo.SetPresetPath(presetPath);
        apo.SetPollInterval(Equalizer::kMinPollInterval);
    }
    bool Lock() { return SUCCEEDED(apo.LockForProcess(1, &inDescPtr, 1, &outDescPtr)); }

    std::vector<float> Run(const std::vector<float>& in) {
        std::vector<float> out(in.size(), -9.0f);
        APO_CONNECTION_PROPERTY inConn{};
        inConn.pBuffer = reinterpret_cast<UINT_PTR>(in.data());
        inConn.u32ValidFrameCount = static_cast<UINT32>(in.size() / channels);
        inConn.u32BufferFlags = BUFFER_VALID;
        APO_CONNECTION_PROPERTY outConn{};
        outConn.pBuffer = reinterpret_cast<UINT_PTR>(out.data());
        outConn.u32BufferFlags = BUFFER_VALID;
        APO_CONNECTION_PROPERTY* inPtr = &inConn;
        APO_CONNECTION_PROPERTY* outPtr = &outConn;
        apo.APOProcess(1, &inPtr, 1, &outPtr);
        CHECK(outConn.u32ValidFrameCount == inConn.u32ValidFrameCount);
        return out;
    }
};

std::vector<float> Chirp(WORD channels, UINT32 frames) {
    std::vector<float> in(static_cast<size_t>(frames) * channels);
    for (UINT32 i = 0; i < frames; ++i) {
        const double t = static_cast<double>(i) / LockedApo::kSr;
        for (WORD c = 0; c < channels; ++c)
            in[static_cast<size_t>(i) * channels + c] =
                0.2f * static_cast<float>(std::sin(2.0 * 3.14159265358979 * (40.0 + 4000.0 * t) * t + c));
    }
    return in;
}

// What the APO should output for `specs` / gains / preamp: the same block on
// a fresh engine (ApoDsp::ProcessBlock, FilterBank).
std::vector<float> Expected(const std::vector<float>& in, WORD channels, const std::vector<DSP::FilterSpec>& specs,
                            const std::vector<float>& gainsDb, float preampDb) {
    DSP::FilterBank bank;
    bank.Prepare(static_cast<float>(LockedApo::kSr), channels);
    bank.SetFilters(specs.data(), static_cast<uint32_t>(specs.size()),
                    gainsDb.empty() ? nullptr : gainsDb.data(), static_cast<uint32_t>(gainsDb.size()));
    std::vector<float> out(in.size());
    ApoDsp::ProcessBlock(in.data(), out.data(), static_cast<uint32_t>(in.size() / channels), channels,
                         std::pow(10.0f, preampDb / 20.0f), bank);
    return out;
}

float WorstDiff(const std::vector<float>& a, const std::vector<float>& b) {
    float worst = a.size() == b.size() ? 0.0f : 1e9f;
    for (size_t i = 0; i < a.size() && i < b.size(); ++i) worst = std::fmax(worst, std::fabs(a[i] - b[i]));
    return worst;
}

DSP::FilterSpec Pk(float fc, float gainDb, uint32_t mask = DSP::kAllChannels) {
    DSP::FilterSpec s;
    s.type = DSP::FilterType::Peaking; s.fc = fc; s.q = 1.0f; s.gainDb = gainDb; s.channelMask = mask;
    return s;
}

void PresetFile_AtLock_ReplacesTheDefaultCurve() {
    const std::wstring path = TempPresetPath(L"at_lock");
    WriteText(path, PkPreset("at lock", 1000.0f, 6.0f, -6.0f));
    LockedApo a(2, path);
    CHECK(a.Lock());
    CHECK(a.apo.GetCurveSource() == Equalizer::CurveSource::PresetFile);
    CHECK(a.apo.GetPresetLoadCount() == 1);
    const auto in = Chirp(2, LockedApo::kFrames);
    CHECK(WorstDiff(a.Run(in), Expected(in, 2, { Pk(1000.0f, 6.0f) }, {}, -6.0f)) < 1e-6f);
    HNSTIME latency = -1;
    CHECK(SUCCEEDED(a.apo.GetLatency(&latency)) && latency == 0);   // no FIR, no latency
    a.apo.UnlockForProcess();
    DeleteFileW(path.c_str());
}

void PresetFile_Absent_KeepsTheDefaultCurve() {
    LockedApo a(1, TempPresetPath(L"never_written"));
    CHECK(a.Lock());
    CHECK(a.apo.GetCurveSource() == Equalizer::CurveSource::Default);
    CHECK(a.apo.GetPresetLoadCount() == 0);
    CHECK(a.apo.GetPresetRejectCount() == 0);
}

void PresetFile_ChangesWhileLocked_AreAppliedWithoutAnotherLock() {
    const std::wstring path = TempPresetPath(L"live");
    DeleteFileW(path.c_str());
    LockedApo a(2, path);
    CHECK(a.Lock());
    CHECK(a.apo.GetCurveSource() == Equalizer::CurveSource::Default);
    const auto in = Chirp(2, LockedApo::kFrames);

    WriteText(path, PkPreset("first", 250.0f, -8.0f, 0.0f));
    CHECK(WaitFor([&] { return a.apo.GetPresetLoadCount() == 1; }));
    CHECK(WorstDiff(a.Run(in), Expected(in, 2, { Pk(250.0f, -8.0f) }, {}, 0.0f)) < 1e-3f);

    WriteText(path, PkPreset("second, louder name", 3000.0f, 4.0f, -4.0f));
    CHECK(WaitFor([&] { return a.apo.GetPresetLoadCount() == 2; }));
    // The filter history carries over from the first curve (FilterBank keeps
    // slot 0's state), so judge the second half of a block.
    const auto got = a.Run(in), want = Expected(in, 2, { Pk(3000.0f, 4.0f) }, {}, -4.0f);
    CHECK(WorstDiff(std::vector<float>(got.begin() + got.size() / 2, got.end()),
                    std::vector<float>(want.begin() + want.size() / 2, want.end())) < 1e-3f);

    // A broken file is refused whole and the second curve keeps playing.
    const uint32_t rejects = a.apo.GetPresetRejectCount();
    WriteText(path, PkPreset("broken", 3000.0f, 45.0f, 0.0f));        // gain past 30 dB
    CHECK(WaitFor([&] { return a.apo.GetPresetRejectCount() == rejects + 1; }));
    CHECK(a.apo.GetLastPresetError().find("filters[0].gain_db") == 0);
    CHECK(a.apo.GetPresetLoadCount() == 2);
    CHECK(a.apo.GetCurveSource() == Equalizer::CurveSource::PresetFile);
    const auto still = a.Run(in);
    CHECK(WorstDiff(std::vector<float>(still.begin() + still.size() / 2, still.end()),
                    std::vector<float>(want.begin() + want.size() / 2, want.end())) < 1e-3f);

    // Deleting the file brings back the built-in default curve.
    DeleteFileW(path.c_str());
    CHECK(WaitFor([&] { return a.apo.GetCurveSource() == Equalizer::CurveSource::Default; }));

    // Unlocked: the watcher is stopped, a new file is not read.
    a.apo.UnlockForProcess();
    WriteText(path, PkPreset("after unlock", 500.0f, 3.0f, 0.0f));
    Sleep(300);
    CHECK(a.apo.GetPresetLoadCount() == 2);
    DeleteFileW(path.c_str());
}

void PresetFile_PerChannelFiltersAndGains() {
    const std::wstring path = TempPresetPath(L"channels");
    WriteText(path,
        "{\"version\":2,\"name\":\"per speaker\",\"preamp_db\":-3,\"filters\":["
        "{\"type\":\"PK\",\"fc\":120,\"q\":1,\"gain_db\":-9,\"channels\":[0]},"
        "{\"type\":\"PK\",\"fc\":2500,\"q\":1,\"gain_db\":5,\"channels\":[1]}],"
        "\"channel_gains_db\":[0,-2.5]}");
    LockedApo a(2, path);
    CHECK(a.Lock());
    const auto in = Chirp(2, LockedApo::kFrames);
    const auto want = Expected(in, 2, { Pk(120.0f, -9.0f, 0x1u), Pk(2500.0f, 5.0f, 0x2u) }, { 0.0f, -2.5f }, -3.0f);
    CHECK(WorstDiff(a.Run(in), want) < 1e-6f);
    DeleteFileW(path.c_str());
}

void PresetFile_Version1Bands() {
    const std::wstring path = TempPresetPath(L"v1");
    std::string json = "{\"version\":1,\"name\":\"ten\",\"preamp_db\":0,\"bands\":[";
    const float hz[] = { 31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000 };
    std::vector<DSP::FilterSpec> specs;
    for (int i = 0; i < 10; ++i) {
        char b[96];
        std::snprintf(b, sizeof b, "%s{\"hz\":%g,\"gain_db\":%d}", i ? "," : "", hz[i], (i % 3) - 1);
        json += b;
        specs.push_back(Pk(hz[i], static_cast<float>((i % 3) - 1)));
    }
    WriteText(path, json + "]}");
    LockedApo a(1, path);
    CHECK(a.Lock());
    CHECK(a.apo.GetCurveSource() == Equalizer::CurveSource::PresetFile);
    const auto in = Chirp(1, LockedApo::kFrames);
    CHECK(WorstDiff(a.Run(in), Expected(in, 1, specs, {}, 0.0f)) < 1e-6f);
    DeleteFileW(path.c_str());
}

void PresetFile_Fir_RunsAtItsRate_AndIsRefusedAtAnother() {
    const std::wstring path = TempPresetPath(L"fir");
    // A pure delay-free gain of 0.5 as a 1-tap FIR, plus a flat filter list:
    // the output is the input at -6 dB, delayed by the FIR stage's block.
    WriteText(path, "{\"version\":2,\"name\":\"fir\",\"preamp_db\":0,\"filters\":[],"
                    "\"fir\":{\"sample_rate\":48000,\"taps\":[0.5]}}");
    {
        LockedApo a(2, path);
        CHECK(a.Lock());
        CHECK(a.apo.GetCurveSource() == Equalizer::CurveSource::PresetFile);
        HNSTIME latency = 0;
        CHECK(SUCCEEDED(a.apo.GetLatency(&latency)));
        const UINT32 delay = 255;                                   // kFirBlockSize - 1
        CHECK(latency == static_cast<HNSTIME>(delay * 10000000ull / 48000));
        const auto in = Chirp(2, LockedApo::kFrames);
        const auto out = a.Run(in);
        float worst = 0.0f;
        for (size_t i = static_cast<size_t>(delay) * 2; i < out.size(); ++i)
            worst = std::fmax(worst, std::fabs(out[i] - 0.5f * in[i - static_cast<size_t>(delay) * 2]));
        CHECK(worst < 1e-5f);
    }
    {
        // The same file on a 44.1 kHz stream: refused, the default curve plays.
        LockedApo b(2, path, 44100);
        CHECK(b.Lock());
        CHECK(b.apo.GetCurveSource() == Equalizer::CurveSource::Default);
        CHECK(WaitFor([&] { return b.apo.GetPresetRejectCount() == 1; }));
        CHECK(b.apo.GetLastPresetError().find("48000 Hz") != std::string::npos);
        CHECK(b.apo.GetLastPresetError().find("44100 Hz") != std::string::npos);
        HNSTIME latency = -1;
        CHECK(SUCCEEDED(b.apo.GetLatency(&latency)) && latency == 0);
    }
    DeleteFileW(path.c_str());
}

// The FIR stage is a partitioned convolver, so a filter far longer than one
// block plays: 20000 taps (79 partitions of 256) from the preset file, judged
// against direct convolution over eight consecutive APOProcess() calls.
void PresetFile_LongFir_20000Taps_IsDirectConvolution() {
    const std::wstring path = TempPresetPath(L"long_fir");
    const size_t taps = 20000;
    std::vector<float> h(taps);
    uint32_t seed = 12345;
    for (size_t i = 0; i < taps; ++i) {
        seed = seed * 1664525u + 1013904223u;
        const float r = static_cast<float>(seed >> 8) / 16777216.0f - 0.5f;
        h[i] = 0.01f * r * std::exp(-4.0f * static_cast<float>(i) / static_cast<float>(taps));
    }
    h[0] = 0.5f;
    std::string json = "{\"version\":2,\"name\":\"long fir\",\"preamp_db\":0,\"filters\":[],"
                       "\"fir\":{\"sample_rate\":48000,\"taps\":[";
    char num[32];
    for (size_t i = 0; i < taps; ++i) {
        std::snprintf(num, sizeof num, "%s%.9g", i ? "," : "", h[i]);
        json += num;
    }
    WriteText(path, json + "]}}");
    // The taps as the APO read them: the same %.9g text, back to float.
    for (size_t i = 0; i < taps; ++i) {
        std::snprintf(num, sizeof num, "%.9g", h[i]);
        h[i] = std::strtof(num, nullptr);
    }

    LockedApo a(1, path);
    CHECK(a.Lock());
    CHECK(a.apo.GetCurveSource() == Equalizer::CurveSource::PresetFile);
    const UINT32 delay = 255;
    const int blocks = 8;
    const auto chirp = Chirp(1, LockedApo::kFrames * blocks);
    std::vector<float> out;
    for (int b = 0; b < blocks; ++b) {
        const std::vector<float> in(chirp.begin() + static_cast<size_t>(b) * LockedApo::kFrames,
                                    chirp.begin() + static_cast<size_t>(b + 1) * LockedApo::kFrames);
        const auto o = a.Run(in);
        out.insert(out.end(), o.begin(), o.end());
    }
    double worst = 0.0, peak = 1e-9;
    for (size_t n = delay; n < out.size(); ++n) {
        const size_t m = n - delay;
        double want = 0.0;
        for (size_t k = 0; k < taps && k <= m; ++k) want += static_cast<double>(h[k]) * chirp[m - k];
        peak = std::fmax(peak, std::fabs(want));
        worst = std::fmax(worst, std::fabs(out[n] - want));
    }
    std::printf("  20000-tap FIR through the APO: worst error %.3g (peak %.3g)\n", worst, peak);
    CHECK(peak < 0.9);          // below the APO's [-1, 1] clamp, so the clamp plays no part
    CHECK(worst < 1e-5);
    a.apo.UnlockForProcess();
    DeleteFileW(path.c_str());
}

void PresetFile_ReloadsWhileAudioRuns_StayBounded() {
    // The fencing claim, exercised: one thread runs APOProcess() back to back
    // (the audio engine's role) while this one rewrites the file 40 times.
    // Every block must come out finite, within the clamp, and full length.
    const std::wstring path = TempPresetPath(L"stress");
    WriteText(path, PkPreset("start", 1000.0f, 0.0f, 0.0f));
    LockedApo a(2, path);
    CHECK(a.Lock());
    std::atomic<bool> stop{ false };
    std::atomic<int> blocks{ 0 }, bad{ 0 };
    std::thread audio([&] {
        std::vector<float> in = Chirp(2, 480), out(in.size());
        APO_CONNECTION_PROPERTY inConn{}, outConn{};
        inConn.pBuffer = reinterpret_cast<UINT_PTR>(in.data());
        inConn.u32BufferFlags = BUFFER_VALID;
        outConn.pBuffer = reinterpret_cast<UINT_PTR>(out.data());
        APO_CONNECTION_PROPERTY* inPtr = &inConn;
        APO_CONNECTION_PROPERTY* outPtr = &outConn;
        while (!stop.load()) {
            inConn.u32ValidFrameCount = 480;
            a.apo.APOProcess(1, &inPtr, 1, &outPtr);
            if (outConn.u32ValidFrameCount != 480) ++bad;
            for (float v : out)
                if (!std::isfinite(v) || std::fabs(v) > 1.0f) { ++bad; break; }
            ++blocks;
        }
    });
    for (int i = 0; i < 40; ++i) {
        const std::string extra = (i % 4 == 3)
            ? ",\n  \"fir\": {\"sample_rate\": 48000, \"taps\": [0.9, 0.05, -0.02]}" : "";
        WriteText(path, PkPreset("step", 100.0f + 200.0f * i, (i % 2) ? 12.0f : -12.0f, -6.0f, extra.c_str()));
        const uint32_t target = static_cast<uint32_t>(i) + 2;
        WaitFor([&] { return a.apo.GetPresetLoadCount() >= target; });
    }
    stop.store(true);
    audio.join();
    CHECK(bad.load() == 0);
    CHECK(blocks.load() > 40);
    CHECK(a.apo.GetPresetLoadCount() == 41);
    CHECK(a.apo.GetPresetRejectCount() == 0);
    a.apo.UnlockForProcess();
    DeleteFileW(path.c_str());
}

void ApoProcess_ZeroInputConnectionsIsNoOp() {
    Equalizer eqObj;

    APO_CONNECTION_PROPERTY outConn{};
    std::vector<float> outBuf(4, -9.0f);
    outConn.pBuffer = reinterpret_cast<UINT_PTR>(outBuf.data());
    outConn.u32ValidFrameCount = 123;  // sentinel, must be untouched
    APO_CONNECTION_PROPERTY* outPtr = &outConn;

    eqObj.APOProcess(0, nullptr, 1, &outPtr);

    CHECK(outConn.u32ValidFrameCount == 123);  // untouched
    for (float v : outBuf)
        CHECK(v == -9.0f);  // untouched
}

// One instance per stream, and input = output. With u32MaxInstances = 1 in
// the SFX slot only the first stream got an instance (Spotify could not play
// beside another stream on the MAYA44, 2026-12-14); with APO_FLAG_NONE the
// engine may hand a 44.1 kHz input a 48 kHz output and expect us to resample
// (notification sounds crackled). Both values are what Equalizer APO and
// Windows' own APOs on that endpoint register.
void Registration_AllowsAnInstancePerStream_AndRequiresMatchingRateAndSampleSize() {
    Equalizer eqObj;
    APO_REG_PROPERTIES* props = nullptr;
    CHECK(SUCCEEDED(eqObj.GetRegistrationProperties(&props)));
    if (!props) return;
    CHECK(props->u32MaxInstances == 0xFFFFFFFFu);
    CHECK((props->Flags & APO_FLAG_FRAMESPERSECOND_MUST_MATCH) != 0);
    // The channel count may differ: in the stream slot it is the stream's in
    // and the device's out, and with this flag every stereo stream on a
    // 4-channel device failed to open (Spotify on the MAYA44, 2026-12-14).
    CHECK((props->Flags & APO_FLAG_SAMPLESPERFRAME_MUST_MATCH) == 0);
    CHECK((props->Flags & APO_FLAG_BITSPERSAMPLE_MUST_MATCH) != 0);
    CHECK((props->Flags & APO_FLAG_INPLACE) == 0);   // APOProcess() writes a separate buffer
    CoTaskMemFree(props);
}

void LockForProcess_RefusesAnOutputAtAnotherRate_ButNotAnotherChannelCount() {
    FakeMediaType in48(2, 48000), out44(2, 44100), out1ch(1, 48000), out48(2, 48000);
    auto lock = [&](FakeMediaType& in, FakeMediaType& out) {
        APO_CONNECTION_DESCRIPTOR inDesc{};
        inDesc.Type = APO_CONNECTION_BUFFER_TYPE_ALLOCATED;
        inDesc.u32MaxFrameCount = 480;
        inDesc.pFormat = &in;
        APO_CONNECTION_DESCRIPTOR outDesc = inDesc;
        outDesc.pFormat = &out;
        APO_CONNECTION_DESCRIPTOR* i = &inDesc;
        APO_CONNECTION_DESCRIPTOR* o = &outDesc;
        Equalizer eqObj;
        const HRESULT hr = eqObj.LockForProcess(1, &i, 1, &o);
        if (SUCCEEDED(hr)) eqObj.UnlockForProcess();
        return hr;
    };
    CHECK(lock(in48, out44) == APOERR_FORMAT_NOT_SUPPORTED);
    CHECK(SUCCEEDED(lock(in48, out1ch)));
    CHECK(SUCCEEDED(lock(in48, out48)));
}

void ApoProcess_StereoIntoFourChannels_EqualisesTheFrontPair_AndSilencesTheRest() {
    // The stream slot on the 4-channel MAYA44: Spotify's stereo in, the
    // device's four channels out. The default curve's +3 dB at 62 Hz must
    // reach both front channels, and the two the stream does not have must
    // be silent, not garbage from an unwritten buffer.
    const DWORD sr = 48000;
    const UINT32 frames = 4096;
    FakeMediaType in2(2, sr), out4(4, sr);
    APO_CONNECTION_DESCRIPTOR inDesc{};
    inDesc.Type = APO_CONNECTION_BUFFER_TYPE_ALLOCATED;
    inDesc.u32MaxFrameCount = frames;
    inDesc.pFormat = &in2;
    APO_CONNECTION_DESCRIPTOR outDesc = inDesc;
    outDesc.pFormat = &out4;
    APO_CONNECTION_DESCRIPTOR* i = &inDesc;
    APO_CONNECTION_DESCRIPTOR* o = &outDesc;
    Equalizer eqObj;
    CHECK(SUCCEEDED(eqObj.LockForProcess(1, &i, 1, &o)));

    std::vector<float> in(frames * 2), out(frames * 4, 7.0f);
    for (UINT32 f = 0; f < frames; ++f)
    {
        const float s = 0.25f * static_cast<float>(std::sin(2.0 * 3.14159265358979 * 62.0 * f / sr));
        in[f * 2] = s;
        in[f * 2 + 1] = s;
    }
    APO_CONNECTION_PROPERTY inConn{};
    inConn.pBuffer = reinterpret_cast<UINT_PTR>(in.data());
    inConn.u32ValidFrameCount = frames;
    inConn.u32BufferFlags = BUFFER_VALID;
    APO_CONNECTION_PROPERTY outConn{};
    outConn.pBuffer = reinterpret_cast<UINT_PTR>(out.data());
    outConn.u32BufferFlags = BUFFER_VALID;
    APO_CONNECTION_PROPERTY* ip = &inConn;
    APO_CONNECTION_PROPERTY* op = &outConn;
    eqObj.APOProcess(1, &ip, 1, &op);
    CHECK(outConn.u32ValidFrameCount == frames);

    float peak[4] = {};
    for (UINT32 f = frames / 2; f < frames; ++f)
        for (int c = 0; c < 4; ++c)
            peak[c] = (std::max)(peak[c], std::fabs(out[f * 4 + c]));
    CHECK(peak[0] > 0.25f * 1.2f);            // +3 dB at 62 Hz is ~1.41x
    CHECK(std::fabs(peak[0] - peak[1]) < 1e-6f);
    CHECK(peak[2] == 0.0f);
    CHECK(peak[3] == 0.0f);

    // A silent block keeps the rear pair silent too.
    inConn.u32BufferFlags = BUFFER_SILENT;
    std::fill(out.begin(), out.end(), 7.0f);
    eqObj.APOProcess(1, &ip, 1, &op);
    for (UINT32 f = 0; f < frames; ++f)
        CHECK(out[f * 4 + 2] == 0.0f && out[f * 4 + 3] == 0.0f);
    eqObj.UnlockForProcess();
}

void ApoProcess_ZeroFrameCountSetsOutputFrameCountToZero() {
    Equalizer eqObj;

    std::vector<float> inBuf(2, 0.5f);
    std::vector<float> outBuf(2, -9.0f);

    APO_CONNECTION_PROPERTY inConn{};
    inConn.pBuffer = reinterpret_cast<UINT_PTR>(inBuf.data());
    inConn.u32ValidFrameCount = 0;
    inConn.u32BufferFlags = BUFFER_VALID;

    APO_CONNECTION_PROPERTY outConn{};
    outConn.pBuffer = reinterpret_cast<UINT_PTR>(outBuf.data());
    outConn.u32ValidFrameCount = 55;  // sentinel
    outConn.u32BufferFlags = BUFFER_VALID;

    APO_CONNECTION_PROPERTY* inPtr = &inConn;
    APO_CONNECTION_PROPERTY* outPtr = &outConn;

    eqObj.APOProcess(1, &inPtr, 1, &outPtr);

    CHECK(outConn.u32ValidFrameCount == 0);
    for (float v : outBuf)
        CHECK(v == -9.0f);  // untouched -- zero frames means no writes
}

}  // namespace

int main() {
    const HRESULT hrInit = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    CHECK(SUCCEEDED(hrInit));

    // No Equalizer in this process reads %ProgramData%'s preset: a file
    // there would change what the curve tests above measure.
    Equalizer::SetDefaultPresetPathForTesting(TempPresetPath(L"no_such_dir\\never"));

    RUN_TEST(DllGetClassObject_UnknownClsidFails);
    RUN_TEST(DllGetClassObject_KnownClsidSucceeds);
    RUN_TEST(ClassFactory_CreateInstance_AggregationMustAskForIUnknown);
    RUN_TEST(ClassFactory_CreateInstance_SupportsAggregation);
    RUN_TEST(ClassFactory_CreateInstance_ProducesAudioProcessingObjectRT);
    RUN_TEST(DllCanUnloadNow_TracksLocksAndLiveObjects);
    RUN_TEST(ApoProcess_WithoutLockForProcessLeavesOutputUntouched);
    RUN_TEST(ApoProcess_AppliesTheCurveConfiguredByLockForProcess);
    RUN_TEST(ApoProcess_OutputMatchesTheTenBandEngineItReplaced);
    RUN_TEST(ApoProcess_ZeroInputConnectionsIsNoOp);
    RUN_TEST(ApoProcess_ZeroFrameCountSetsOutputFrameCountToZero);
    RUN_TEST(Registration_AllowsAnInstancePerStream_AndRequiresMatchingRateAndSampleSize);
    RUN_TEST(LockForProcess_RefusesAnOutputAtAnotherRate_ButNotAnotherChannelCount);
    RUN_TEST(ApoProcess_StereoIntoFourChannels_EqualisesTheFrontPair_AndSilencesTheRest);
    RUN_TEST(PresetFile_AtLock_ReplacesTheDefaultCurve);
    RUN_TEST(PresetFile_Absent_KeepsTheDefaultCurve);
    RUN_TEST(PresetFile_ChangesWhileLocked_AreAppliedWithoutAnotherLock);
    RUN_TEST(PresetFile_PerChannelFiltersAndGains);
    RUN_TEST(PresetFile_Version1Bands);
    RUN_TEST(PresetFile_Fir_RunsAtItsRate_AndIsRefusedAtAnother);
    RUN_TEST(PresetFile_LongFir_20000Taps_IsDirectConvolution);
    RUN_TEST(PresetFile_ReloadsWhileAudioRuns_StayBounded);
    RemoveDirectoryW(g_tempRoot.c_str());   // empty by now: each test deletes its file

    if (SUCCEEDED(hrInit))
        CoUninitialize();

    std::printf("\n%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
