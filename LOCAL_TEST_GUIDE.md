# Local testing guide (install / enable / verify / disable / uninstall)

> **Before doing any of this by hand:** two automated test projects now cover
> part of what this guide otherwise checks manually — `Equalizer/tests/EqualizerRegistryUtilTests.vcxproj`
> (registry read/write logic, against a `HKEY_CURRENT_USER` scratch key, no
> admin needed) and `Equalizer/tests/EqualizerComExportsTests.vcxproj`
> (`DllGetClassObject`/`DllCanUnloadNow`/class factory behavior, and
> `APOProcess()` called directly with real connection buffers). Both are in
> `Equalizer.sln`. They do **not** replace this guide — actually registering
> the DLL (`DllRegisterServer`/`regsvr32`) and wiring it to a real render
> endpoint's `FxProperties` still needs the manual steps below, since that
> requires admin rights and mutates real `HKEY_LOCAL_MACHINE` state — but
> running the automated tests first is a faster way to catch a broken build
> before going through this whole procedure. See `ARCHITECTURE.md` §9 for
> what each test file covers.

This guide is for testing the `Equalizer.dll` APO on a Windows machine with minimal long‑standing effects.

> Assumptions
> - 64-bit Windows (Win10/Win11)
> - You have built **Release x64** `Equalizer.dll`
> - You will copy it to: `C:\driver\Equalizer.dll`
> - APO CLSID: `{8E259F55-B32B-4FB8-8995-5965798B2C08}`

> [!IMPORTANT]
> **The APO CLSID changed.** It used to be the hand-typed placeholder
> `{12345678-9ABC-4DEF-8011-223344556677}`. If you registered an earlier
> build on this machine, unregister it with the **old** GUID *before*
> installing a new one — otherwise the old `HKLM\SOFTWARE\Classes\CLSID\…`
> and APO-catalog keys are orphaned and still point at the DLL. In an
> elevated CMD:
>
> ```cmd
> reg delete "HKLM\SOFTWARE\Classes\CLSID\{12345678-9ABC-4DEF-8011-223344556677}" /f
> reg delete "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{12345678-9ABC-4DEF-8011-223344556677}" /f
> ```
>
> Also clear any `FxProperties` values on your render endpoint that still
> reference the old GUID (see the uninstall section below), then reboot.

> [!IMPORTANT]
> **The APO catalog entry moved too.** Builds before the fix for
> `LIVE_TEST_PLAN.md` F15 wrote it to
> `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{CLSID}`
> (that is what the second `reg delete` above removes). Windows neither
> creates nor reads that key, so the catalog never listed the APO. The real
> catalog is `HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects`
> (`HKCR\AudioEngine\…`), next to every other APO on the machine. If you ran
> `regsvr32` on such a build, remove its orphan:
>
> ```cmd
> reg delete "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{8E259F55-B32B-4FB8-8995-5965798B2C08}" /f
> ```

---

## 0) Safety: create backups you can restore

Run in **elevated CMD**:

```cmd
mkdir C:\driver 2>NUL
reg export "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render" "C:\driver\mmdevices_render_backup.reg" /y
reg export "HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects" "C:\driver\apo_catalog_backup.reg" /y
reg export "HKLM\SOFTWARE\Classes\CLSID\{8E259F55-B32B-4FB8-8995-5965798B2C08}" "C:\driver\clsid_backup.reg" /y
```

Notes:
- The CLSID export may fail if it doesn’t exist yet; that’s OK.

---

## 1) Install (COM + APO catalog registration)

### 1.1 Copy the DLL
Copy your **Release x64** build to `C:\driver\Equalizer.dll`.

### 1.2 Register
Run in **elevated CMD**:

```cmd
C:\Windows\System32\regsvr32.exe /u "C:\driver\Equalizer.dll"
C:\Windows\System32\regsvr32.exe "C:\driver\Equalizer.dll"
```

### 1.3 Verify COM registration
Run in **PowerShell (admin)**:

```powershell
$clsid = "{8E259F55-B32B-4FB8-8995-5965798B2C08}"
Get-ItemProperty "HKLM:\SOFTWARE\Classes\CLSID\$clsid\InprocServer32" | Select '(default)', ThreadingModel
```

Expected:
- `(default)` points to `C:\driver\Equalizer.dll`
- `ThreadingModel` is `Both`

### 1.4 Verify APO catalog registration
Run in **PowerShell (admin)**:

```powershell
$clsid = "{8E259F55-B32B-4FB8-8995-5965798B2C08}"
Get-ItemProperty "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid" |
  Select FriendlyName, MajorVersion, MinorVersion, Flags, MaxInstances, NumAPOInterfaces, APOInterface0
```

Expect the same twelve values every other entry in that key has
(`FriendlyName` … `NumAPOInterfaces`, `APOInterface0`), all taken from what
`Equalizer::GetRegistrationProperties()` reports.

---

## 2) Enable on an output endpoint (stream/mode FX)

### 2.1 Identify render endpoints
Run in **PowerShell (admin)**:

```powershell
$renderBase = "Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
Get-ChildItem $renderBase | ForEach-Object {
  $props = "Registry::$($_.Name)\Properties"
  $name = (Get-ItemProperty -Path $props -ErrorAction SilentlyContinue)."{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
  [PSCustomObject]@{ RenderGuid = $_.PSChildName; FriendlyName = $name }
} | Format-Table -AutoSize
```

Pick the `{GUID}` you want to modify (the active output).

### 2.2 Look at the current FX values
`set_fx.ps1` (§2.3) saves the whole key before it changes anything. To see
what is there first, in **PowerShell (admin)** (replace the endpoint GUID):

```powershell
$ep = "{312a1cfb-cb49-4bbe-a050-6745dd210145}"
$fx = Get-Item "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\$ep\FxProperties"
$fx.GetValueNames() | ForEach-Object { "{0} = {1}" -f $_, ((@($fx.GetValue($_)) | ForEach-Object { "$_" }) -join ' | ') }
```

`{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5` / `,6` / `,7` are the legacy
stream / mode / endpoint effect APOs, `,13` / `,14` / `,15` the Windows 11
composite lists. `{d3993a3f…}` values are processing modes, not APOs.

### 2.3 Point the endpoint's stream effect at the Equalizer CLSID
The endpoint's `FxProperties` key **denies writes to everyone, SYSTEM
included** (`LIVE_TEST_PLAN.md` F16). An elevated PowerShell gets
"Requested registry access is not allowed", and so does a SYSTEM shell
(PsExec `-s`, a SYSTEM scheduled task) — which is where Approaches 3 and 7
in `REPORT_APO_INSTALL_ATTEMPTS.md` stopped. Two things get past it:

- taking ownership of the key and rewriting its ACL, which is what Equalizer
  APO's Device Selector does — a lasting change to a system key; or
- opening the key with `REG_OPTION_BACKUP_RESTORE` under
  `SeBackupPrivilege` and `SeRestorePrivilege`. Elevated administrators hold
  both, disabled by default. This leaves the ACL alone.

`vm/windows/set_fx.ps1` does the second. In an **elevated PowerShell**, from
the repo root (replace the endpoint GUID):

```powershell
$ep = "{312a1cfb-cb49-4bbe-a050-6745dd210145}"
.\vm\windows\set_fx.ps1 -Endpoint $ep -Variant sfx -Backup C:\driver\fxproperties-backup.clixml
```

Its first change saves every value of the key (name, kind, raw data) to
`-Backup`; §4 puts them back from there. Keep that file.

`-Variant sfx` sets only `PKEY_FX_StreamEffectClsid` (`{d04e05a6…},5`).
That is the layout to use: in the `eq-win` VM it applies the compiled-in
curve once, to 0.014 dB (`TEST_RESULTS.md` Run 4).

This guide used to set `PKEY_FX_ModeEffectClsid` (`,6`) to the same CLSID
too. Don't: the engine creates two instances despite the APO's
`u32MaxInstances = 1`, and the curve is applied **twice** (measured by
`-Variant sfx_mfx`: it matches the doubled curve to 0.023 dB). `-Variant
csfx` instead puts the CLSID first in the Windows 11 composite list
`{d04e05a6…},13`; on an endpoint that still has the legacy `,5` value the
engine ignores it, and the APO is not even loaded.

`DisableProtectedAudioDG` made no difference in the VM: the unsigned APO
loaded and processed with the value at 0 and at 1. audiodg's module list
stayed readable both ways, though, so that guest never ran a protected
audiodg; on a machine that does, set the value to 1 (Equalizer APO's
installer does), as below, before restarting audio. It lets unsigned DLLs
into audiodg and can stop DRM-protected audio from playing, so remove it
when you are done testing (unless Equalizer APO is installed, which needs it).

```powershell
New-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio' -Name DisableProtectedAudioDG -PropertyType DWord -Value 1 -Force
```

### 2.4 Restart audio engine
Run in **elevated CMD**:

```cmd
net stop audiosrv
net start audiosrv
```

---

## 3) Verify it is actually loaded/active

### 3.1 Check audiodg and loaded modules
Run in **PowerShell (admin)**:

```powershell
Get-Process audiodg -ErrorAction SilentlyContinue | Select Id, ProcessName
(Get-Process audiodg -ErrorAction SilentlyContinue).Modules |
  Where-Object { $_.ModuleName -ieq 'Equalizer.dll' } |
  Select FileName
```
**Loaded is not processing.** Before the fix for `LIVE_TEST_PLAN.md` F17,
audiodg loaded `Equalizer.dll` here and then ran the endpoint without it,
because the class factory refused COM aggregation. Measure the output (L4,
or `CurveGen/tools/loopback.py --expect`) or read the trace below.

### 3.2 Check file-based trace (if built with tracing)
A build with `EQUALIZER_ENABLE_FILE_LOG` defined (for MSBuild, set the
environment variable `CL=/DEQUALIZER_ENABLE_FILE_LOG` before building) logs
every activation, `QueryInterface` and APO call, with its result, to:
- `C:\driver\eq_apo.txt`

audiodg runs as LocalService with a write-restricted token, so it can
neither create that file nor write to it by default. Create it first and
grant Everyone and the write-restricted SID modify rights:

```powershell
New-Item -ItemType File C:\driver\eq_apo.txt -Force | Out-Null
icacls C:\driver\eq_apo.txt /grant '*S-1-1-0:(M)' '*S-1-5-33:(M)' '*S-1-5-19:(M)'
```

A working APO logs, in order: an aggregated `CreateInstance` for
`IID_IUnknown`, `QueryInterface` for the APO interfaces, `Initialize`,
`IsInputFormatSupported`, `LockForProcess` and the first `APOProcess`.
The file is UTF-16; check it:

```powershell
Get-Content "C:\driver\eq_apo.txt" -Encoding Unicode -ErrorAction SilentlyContinue
```

---

## 4) Disable (restore previous settings)

In an **elevated PowerShell**, from the repo root, with the same endpoint and
backup file as §2.3:

```powershell
.\vm\windows\set_fx.ps1 -Endpoint $ep -Variant restore -Backup C:\driver\fxproperties-backup.clixml
```

It deletes values that were not in the backup and writes every saved value
back, kind and data unchanged. Then restart audio:

```cmd
net stop audiosrv
net start audiosrv
```

---

## 5) Uninstall (clean removal)

### 5.1 Unregister
Run in **elevated CMD**:

```cmd
C:\Windows\System32\regsvr32.exe /u "C:\driver\Equalizer.dll"
```

### 5.2 Restore registry backups (optional)
Run in **elevated CMD**. The `mmdevices_render_backup.reg` import cannot write
the endpoints' `FxProperties` keys (same ACL as §2.3) and reports access
denied for them; §4 is what restores those.

```cmd
reg import "C:\driver\mmdevices_render_backup.reg"
reg import "C:\driver\apo_catalog_backup.reg"
```

Restart audio:

```cmd
net stop audiosrv
net start audiosrv
```

### 5.3 Delete the DLL (optional)
```cmd
del "C:\driver\Equalizer.dll"
```

---

## Other installation option: INF-based (test-only)

If direct edits to `...\\MMDevices\\Audio\\Render\\{...}\\FxProperties` are blocked (access denied), you can try installing via the test INF in this repo: `installer/EqualizerTest.inf`.

### A) Prepare the INF
1. Copy your built `Equalizer.dll` into the same directory as the INF (e.g. `C:\driver\eqinf`).
2. Open `EqualizerTest.inf` and replace:
   - `{REPLACE-WITH-ENDPOINT-GUID}` with your target render endpoint GUID.

### B) Install
Run in **elevated CMD**:

```cmd
rundll32.exe setupapi.dll,InstallHinfSection DefaultInstall 132 C:\driver\eqinf\EqualizerTest.inf
```

### C) Uninstall
Run in **elevated CMD**:

```cmd
rundll32.exe setupapi.dll,InstallHinfSection DefaultUninstall 132 C:\driver\eqinf\EqualizerTest.inf
```

### D) Logs if the install fails
Check:
- `C:\Windows\INF\setupapi.dev.log`

## Other installation option: Realtek device extension INF (test-only)

If you want the package to be device-associated (better chance on Win11), use:
- `installer/EqualizerRealtekExtension.inf`

### A) Prepare
1. Copy your built `Equalizer.dll` next to the INF (e.g. `C:\driver\eqext`).
2. Copy `installer/EqualizerRealtekExtension.inf` into the same folder.
3. Edit the INF and replace:
   - `{REPLACE-WITH-ENDPOINT-GUID}` with your Realtek render endpoint GUID.

### B) Install (device-associated)
Run in **elevated CMD**:

```cmd
pnputil /add-driver C:\driver\eqext\EqualizerRealtekExtension.inf /install
```

### C) Uninstall
List installed driver packages and remove the one that corresponds to your INF:

```cmd
pnputil /enum-drivers
```

Then:

```cmd
pnputil /delete-driver oemXX.inf /uninstall /force
```

(Replace `oemXX.inf` with the published name printed by `/enum-drivers`.)

Optional manual cleanup using the INF section:

```cmd
rundll32.exe setupapi.dll,InstallHinfSection DefaultUninstall 132 C:\driver\eqext\EqualizerRealtekExtension.inf
