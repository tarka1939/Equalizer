#include "Equalizer.h"
#include "Diagnostics.h"
#include "RegistryUtil.h"

#include <windows.h>
#include <new>
#include <combaseapi.h>
#include <objbase.h>
#include <strsafe.h>
#include <wrl.h>
#include <wrl/module.h>

using namespace Microsoft::WRL;

namespace
{
    // Production always targets the real catalog (RegistryUtil::kApoCatalogKey
    // under HKLM); RegistryUtil's functions take the root/prefix as arguments
    // so Equalizer/tests/test_registry_util.cpp can run them on a scratch key.
    constexpr const wchar_t* kApoCatalogKeyPrefix = RegistryUtil::kApoCatalogKey;

    // Explicit LockServer() holds only. Live object instances are counted
    // separately by WRL's module (see DllCanUnloadNow) -- this counter alone
    // is NOT sufficient to answer that question.
    volatile long g_serverLocks = 0;

    HMODULE GetThisModule() noexcept
    {
        HMODULE hm = nullptr;
        GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
            reinterpret_cast<LPCWSTR>(&GetThisModule),
            &hm);
        return hm;
    }

    HRESULT GetModulePath(_Out_writes_(cch) wchar_t* path, size_t cch) noexcept
    {
        if (!path || cch == 0)
            return E_INVALIDARG;

        const HMODULE hm = GetThisModule();
        if (!hm)
            return E_FAIL;

        const DWORD n = GetModuleFileNameW(hm, path, static_cast<DWORD>(cch));
        if (n == 0 || n >= cch)
            return HRESULT_FROM_WIN32(GetLastError());

        return S_OK;
    }

    HRESULT RegisterAsAudioProcessingObject(const wchar_t* clsidStr) noexcept
    {
        // Use our existing registration properties to fill friendly name/version where possible.
        APO_REG_PROPERTIES* props = nullptr;
        HRESULT hr;
        {
            Equalizer tmp;
            hr = tmp.GetRegistrationProperties(&props);
            if (FAILED(hr)) return hr;
        }

        if (!props) return E_UNEXPECTED;

        // Everything the catalog holds comes from the same APO_REG_PROPERTIES
        // the engine gets from GetRegistrationProperties(), so the two agree.
        RegistryUtil::ApoCatalogEntry e;
        e.friendlyName = props->szFriendlyName;
        e.copyright = props->szCopyrightInfo;
        e.majorVersion = props->u32MajorVersion;
        e.minorVersion = props->u32MinorVersion;
        e.flags = static_cast<DWORD>(props->Flags);
        e.minInputConnections = props->u32MinInputConnections;
        e.maxInputConnections = props->u32MaxInputConnections;
        e.minOutputConnections = props->u32MinOutputConnections;
        e.maxOutputConnections = props->u32MaxOutputConnections;
        e.maxInstances = props->u32MaxInstances;
        e.numApoInterfaces = props->u32NumAPOInterfaces;
        e.apoInterfaces = props->iidAPOInterfaceList;
        hr = RegistryUtil::RegisterApoCatalogEntry(HKEY_LOCAL_MACHINE, kApoCatalogKeyPrefix, clsidStr, e);
        CoTaskMemFree(props);
        return hr;
    }

    HRESULT UnregisterAsAudioProcessingObject(const wchar_t* clsidStr) noexcept
    {
        return RegistryUtil::UnregisterApoCatalogEntry(HKEY_LOCAL_MACHINE, kApoCatalogKeyPrefix, clsidStr);
    }

    class EqualizerClassFactory final : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IClassFactory>
    {
    public:
        STDMETHODIMP CreateInstance(IUnknown* pUnkOuter, REFIID riid, void** ppvObject) override
        {
            if (!ppvObject)
                return E_POINTER;
            *ppvObject = nullptr;

            // The audio engine always aggregates its APOs (see Equalizer.h),
            // and refusing that is what kept this APO out of audiodg's chain
            // (LIVE_TEST_PLAN.md F17). COM's one rule here: an aggregating
            // caller must ask for IUnknown, since it needs the inner unknown.
            if (pUnkOuter && !IsEqualIID(riid, __uuidof(IUnknown)))
            {
                Diagnostics::TraceIid(L"CreateInstance (aggregated)", riid, CLASS_E_NOAGGREGATION);
                return CLASS_E_NOAGGREGATION;
            }

            auto* instance = new (std::nothrow) Equalizer(pUnkOuter);
            if (!instance)
                return E_OUTOFMEMORY;

            // Hold a reference across the query so a failed one (or a caller
            // asking for an interface we lack) deletes the object again.
            IUnknown* inner = instance->GetInnerUnknown();
            inner->AddRef();
            const HRESULT hr = inner->QueryInterface(riid, ppvObject);
            inner->Release();
            Diagnostics::TraceIid(pUnkOuter ? L"CreateInstance (aggregated)" : L"CreateInstance", riid, hr);
            return hr;
        }

        STDMETHODIMP LockServer(BOOL fLock) override
        {
            if (fLock)
                InterlockedIncrement(&g_serverLocks);
            else
                InterlockedDecrement(&g_serverLocks);
            return S_OK;
        }
    };
}

STDAPI DllGetClassObject(REFCLSID rclsid, REFIID riid, void** ppv)
{
    if (!ppv)
        return E_POINTER;
    *ppv = nullptr;

    if (rclsid != CLSID_Equalizer)
        return CLASS_E_CLASSNOTAVAILABLE;

    // Trace COM activation attempts. This used to open and append to a
    // hardcoded C:\driver\eq_apo.txt on *every* activation, from inside
    // audiodg.exe -- a protected, restricted-token process where that path is
    // neither writable nor appropriate, and where per-activation file I/O is
    // not something a shipping build should be doing. Diagnostics::DebugLog
    // goes to the debugger only; the file sink is opt-in at build time (see
    // Diagnostics.h) and off by default.
    Diagnostics::DebugLog(L"DllGetClassObject: requested");
    Diagnostics::AppendFileLine(Diagnostics::kDefaultLogPath, L"DllGetClassObject: requested");

    auto factory = Make<EqualizerClassFactory>();
    if (!factory)
        return E_OUTOFMEMORY;

    return factory.CopyTo(riid, ppv);
}

STDAPI DllCanUnloadNow(void)
{
    // Both conditions matter. This used to consult g_moduleRefCount alone,
    // which only ever counted explicit IClassFactory::LockServer() holds --
    // objects handed out by CreateInstance() never touched it. So the DLL
    // reported "safe to unload" while the audio engine still held live
    // Equalizer instances, and unloading under them is a crash in audiodg.
    // Module<>::GetObjectCount() counts the class factory (a RuntimeClass) and
    // every Equalizer (which counts itself, see Equalizer.h).
    if (InterlockedCompareExchange(&g_serverLocks, 0, 0) != 0)
        return S_FALSE;

    return (Module<InProc>::GetModule().GetObjectCount() == 0) ? S_OK : S_FALSE;
}

STDAPI DllRegisterServer(void)
{
    wchar_t clsidStr[64]{};
    HRESULT hr = RegistryUtil::GuidToString(CLSID_Equalizer, clsidStr, _countof(clsidStr));
    if (FAILED(hr)) return hr;

    wchar_t modulePath[MAX_PATH]{};
    hr = GetModulePath(modulePath, _countof(modulePath));
    if (FAILED(hr)) return hr;

    wchar_t clsidKey[256]{};
    hr = StringCchPrintfW(clsidKey, _countof(clsidKey), L"Software\\Classes\\CLSID\\%s", clsidStr);
    if (FAILED(hr)) return hr;

    wchar_t inprocKey[300]{};
    hr = StringCchPrintfW(inprocKey, _countof(inprocKey), L"%s\\InprocServer32", clsidKey);
    if (FAILED(hr)) return hr;

    // Roll back on any failure. Registration writes several keys across two
    // hives-worth of locations; bailing out midway used to leave a partially
    // registered CLSID behind -- enough for COM to try to activate the APO
    // but not enough for it to work, and with no obvious way to clean up.
    auto rollback = [&](HRESULT failure) -> HRESULT {
        (void)UnregisterAsAudioProcessingObject(clsidStr);
        (void)RegistryUtil::DeleteTree(HKEY_LOCAL_MACHINE, clsidKey);
        return failure;
    };

    hr = RegistryUtil::SetStringValue(HKEY_LOCAL_MACHINE, clsidKey, nullptr, L"Equalizer");
    if (FAILED(hr)) return rollback(hr);

    hr = RegistryUtil::SetStringValue(HKEY_LOCAL_MACHINE, inprocKey, nullptr, modulePath);
    if (FAILED(hr)) return rollback(hr);

    hr = RegistryUtil::SetStringValue(HKEY_LOCAL_MACHINE, inprocKey, L"ThreadingModel", L"Both");
    if (FAILED(hr)) return rollback(hr);

    // Register under Audio Engine APO catalog.
    hr = RegisterAsAudioProcessingObject(clsidStr);
    if (FAILED(hr)) return rollback(hr);

    return S_OK;
}

STDAPI DllUnregisterServer(void)
{
    wchar_t clsidStr[64]{};
    HRESULT hr = RegistryUtil::GuidToString(CLSID_Equalizer, clsidStr, _countof(clsidStr));
    if (FAILED(hr)) return hr;

    // Best-effort: remove APO catalog entry first.
    (void)UnregisterAsAudioProcessingObject(clsidStr);

    wchar_t clsidKey[256]{};
    hr = StringCchPrintfW(clsidKey, _countof(clsidKey), L"Software\\Classes\\CLSID\\%s", clsidStr);
    if (FAILED(hr)) return hr;

    return RegistryUtil::DeleteTree(HKEY_LOCAL_MACHINE, clsidKey);
}