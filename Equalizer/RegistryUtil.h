#pragma once
/*
 * RegistryUtil.h — small, testable registry helpers used by ComExports.cpp
 * (DllRegisterServer / DllUnregisterServer / the Audio Engine APO catalog
 * entry).
 *
 * Pulled out of the anonymous namespace in ComExports.cpp so tests can
 * exercise them against a scratch key (e.g. HKEY_CURRENT_USER) instead of
 * mutating the real HKEY_LOCAL_MACHINE registration. See
 * Equalizer/tests/test_registry_util.cpp -- Windows-only, builds via
 * EqualizerApoTests.vcxproj, not the cross-platform CMake build (the
 * registry APIs used here don't exist off Windows).
 */
#include <windows.h>
#include <objbase.h>

namespace RegistryUtil
{
    // Formats `guid` as "{XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX}" into buf.
    HRESULT GuidToString(REFGUID guid, _Out_writes_(cch) wchar_t* buf, size_t cch) noexcept;

    // Creates subKey under root (if needed) and sets a REG_SZ value.
    // valueName == nullptr sets the key's default (unnamed) value.
    HRESULT SetStringValue(HKEY root, const wchar_t* subKey, const wchar_t* valueName, const wchar_t* value) noexcept;

    // Creates subKey under root (if needed) and sets a REG_DWORD value.
    HRESULT SetDwordValue(HKEY root, const wchar_t* subKey, const wchar_t* valueName, DWORD value) noexcept;

    // Recursively deletes subKey under root. Treats "not found" as success
    // (idempotent -- matches DllUnregisterServer's best-effort cleanup
    // semantics).
    HRESULT DeleteTree(HKEY root, const wchar_t* subKey) noexcept;

    // The Audio Engine's APO catalog, under HKEY_LOCAL_MACHINE: i.e.
    // HKCR\AudioEngine\AudioProcessingObjects, where APO driver INFs and the
    // SDK's RegisterAPO() put their entries, and where every APO on a stock
    // Windows 11 is listed (Microsoft's own, OEM ones, Equalizer APO).
    // This used to be "SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\
    // AudioEngine\AudioProcessingObjects", a key Windows neither creates nor
    // reads, so regsvr32 "succeeded" while the catalog never listed us.
    // test_registry_util.cpp checks, read-only, that this key is the one
    // holding the real catalog on the machine running it.
    inline constexpr wchar_t kApoCatalogKey[] = L"SOFTWARE\\Classes\\AudioEngine\\AudioProcessingObjects";

    // One APO's catalog entry: the values an APO INF's AddReg writes (and the
    // SDK's RegisterAPO() writes from APO_REG_PROPERTIES). Twelve values, as
    // every entry in a real catalog has; APOInterface0..N-1 are the
    // apoInterfaces GUIDs as strings.
    struct ApoCatalogEntry
    {
        const wchar_t* friendlyName = nullptr;   // nullptr -> L"Equalizer"
        const wchar_t* copyright = nullptr;      // nullptr -> L""
        DWORD majorVersion = 1;
        DWORD minorVersion = 0;
        DWORD flags = 0;
        DWORD minInputConnections = 1;
        DWORD maxInputConnections = 1;
        DWORD minOutputConnections = 1;
        DWORD maxOutputConnections = 1;
        DWORD maxInstances = 1;
        DWORD numApoInterfaces = 0;
        const GUID* apoInterfaces = nullptr;     // numApoInterfaces entries
    };

    // Writes `entry` to "<catalogKeyPrefix>\<clsidStr>" under `root`, so tests
    // can point it at a scratch location (production: HKEY_LOCAL_MACHINE,
    // kApoCatalogKey).
    HRESULT RegisterApoCatalogEntry(HKEY root, const wchar_t* catalogKeyPrefix, const wchar_t* clsidStr,
                                     const ApoCatalogEntry& entry) noexcept;

    // Removes the catalog entry written by RegisterApoCatalogEntry.
    HRESULT UnregisterApoCatalogEntry(HKEY root, const wchar_t* catalogKeyPrefix, const wchar_t* clsidStr) noexcept;
}
