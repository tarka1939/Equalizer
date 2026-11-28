# Technical Report - Equalizer APO
## An audio equalizer system for Windows

*English · [Polski](../pl/report.md)*

> Translated from the Polish original (version 1.0.0, January 2026). It
> describes the project as it stood then; where later work changed a fact,
> the current state is in [`ARCHITECTURE.md`](ARCHITECTURE.md) and
> [`TEST_RESULTS.md`](TEST_RESULTS.md).

---

## 1. Technical description of the development environment

### 1.1 Target platform
- **Operating system**: Windows 10/11 (64-bit)
- **Architecture**: x64
- **Development environment**: Microsoft Visual Studio
- **Programming language**: C++ (C++14/17 standard)

### 1.2 Technologies and frameworks
- **Windows Audio Session API (WASAPI)**
- **Audio Processing Objects (APO) API**
- **Component Object Model (COM)**
- **Windows Runtime C++ Template Library (WRL)**

### 1.3 Required system libraries
- `audioenginebaseapo.h` - Base class for APOs
- `audiopolicy.h` - Windows audio policies
- `mmdeviceapi.h` - Multimedia device management API
- `propkey.h` - System property keys
- `wrl.h` - Windows Runtime Library

### 1.4 Build
The project is configured as:
- **Type**: Dynamic Link Library (DLL)
- **Configurations**: Debug/Release
- **Platform**: x64
- **Output file**: `Equalizer.dll`

---

## 2. Technical solutions used

### 2.1 Audio Processing Object (APO)
An APO is a Windows Audio Engine component that processes audio streams in real time. The project implements a custom APO as a COM object.

**Key COM interfaces:**
- `IAudioProcessingObject` - The basic APO interface
- `IAudioProcessingObjectRT` - The real-time processing interface
- `IAudioProcessingObjectConfiguration` - APO configuration

**APO CLSID:**
```cpp
{12345678-9ABC-4DEF-8011-223344556677}
```

### 2.2 Digital signal processing (DSP) architecture

#### Biquad filters
The basic processing unit is the **biquad filter** (2nd-order IIR):
- A "peaking EQ" implementation (boosting/cutting a band)
- Filter coefficients: b0, b1, b2, a1, a2
- Double-buffered coefficients for safe changes in real time
- Atomic switching between coefficient sets

#### 10-band equalizer
- **10 independent frequency bands**
- Each band is a peaking biquad filter
- Filters connected in cascade
- One Q shared by all bands

#### RT-safe design
- Processing without memory allocation
- Without locks (lock-free)
- Atomic operations for shared data
- The real-time (RT) path separated from configuration (non-RT)

### 2.3 COM and APO registration

#### COM registration
Standard in-process server registration:
```
HKLM\SOFTWARE\Classes\CLSID\{CLSID}\InprocServer32
```
- Path to the DLL
- ThreadingModel = Both

#### Registration in the APO catalog
```
HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\{CLSID}
```
(that is, `HKCR\AudioEngine\AudioProcessingObjects`. Earlier versions
wrote this entry under `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\…`,
a key Windows does not read — `LIVE_TEST_PLAN.md` F15.)
Properties:
- FriendlyName
- MajorVersion/MinorVersion
- Flags
- MinInputConnections/MaxInputConnections

#### Activation on an endpoint
```
HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\{EndpointGUID}\FxProperties
```
Key properties:
- `{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5` - StreamEffectClsid
- `{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6` - ModeEffectClsid

### 2.4 Diagnostics and debugging
- **OutputDebugString**: Logs for the Visual Studio debugger
- **File logs**: `C:\driver\eq_apo.txt` to verify activation
- Tracking the DLL life cycle (DLL_PROCESS_ATTACH/DETACH)

---

## 3. Project architecture

### 3.1 Directory structure

```
Equalizer/
├── Equalizer/          # Main APO module
│   ├── Equalizer.cpp/h       # Main APO class
│   ├── BandEqualizer.cpp/h   # Band management
│   ├── ComExports.cpp        # COM exports (DllGetClassObject, DllRegisterServer)
│   ├── dllmain.cpp          # DLL entry point
│   ├── Diagnostics.h        # Diagnostic tools
│   └── Equalizer.def        # Export definition file
│
├── DSP/                # Signal processing module
│   ├── Biquad.cpp/h         # Biquad filter implementation
│   ├── Equalizer10Band.cpp/h # 10-band equalizer
│   └── Equalizer10Band.inline.h
│
├── installer/          # Installation files
│   ├── EqualizerRealtekExtension.inf  # INF for Realtek
│   └── EqualizerTest.inf              # Test INF
│
└── Tools/              # Test tools
    └── WavEqTest.cpp   # Equalizer test on WAV files
```

### 3.2 Class diagram

```
┌─────────────────────────────────────┐
│         Equalizer (APO)             │
│  ┌────────────────────────────┐    │
│  │ IAudioProcessingObject     │    │
│  │ IAudioProcessingObjectRT   │    │
│  │ IAudioProcessingObjectConfiguration │
│  └────────────────────────────┘    │
│                                     │
│  + APOProcess()                    │
│  + GetRegistrationProperties()     │
│  + LockForProcess()                │
└──────────────┬──────────────────────┘
               │ uses
               ▼
┌──────────────────────────────────────┐
│    DSP::Equalizer10Band             │
│                                      │
│  - m_bands: array<Biquad, 10>       │
│  + Process()                         │
│  + SetBandsPeaking()                 │
│  + Prepare()                         │
└──────────────┬───────────────────────┘
               │ is made of
               ▼
┌──────────────────────────────────────┐
│        DSP::Biquad                  │
│                                      │
│  - m_coeffs[2]: Coeffs              │
│  - m_activeIndex: atomic<uint32>    │
│  - m_states: vector<ChannelState>   │
│  + Process()                         │
│  + SetPeaking()                      │
│  + SetCoefficients()                 │
└──────────────────────────────────────┘
```

### 3.3 Audio data flow

```
Audio application (e.g. Spotify, Chrome)
         ↓
Windows Audio Engine (audiodg.exe)
         ↓
    APO Pipeline
         ↓
Equalizer::APOProcess()
         ↓
    [Preamp gain]
         ↓
DSP::Equalizer10Band::Process()
         ↓
    [10 Biquad filters in cascade]
         ↓
    [Safety clamp ±1.0f]
         ↓
    Audio output
         ↓
Audio device driver (Realtek/other)
         ↓
    Speakers/Headphones
```

---

## 4. How the program works

### 4.1 APO initialization

1. **Loading the DLL**: the Windows Audio Engine (`audiodg.exe`) loads `Equalizer.dll`
2. **Creating the instance**: COM creates the `Equalizer` object through `DllGetClassObject`
3. **Configuration**: the `Initialize()` and `LockForProcess()` methods are called
4. **Preparing the DSP**: the 10-band equalizer is initialized with the sample rate and channel count

### 4.2 Real-time processing

The audio engine calls `Equalizer::APOProcess()` for every audio buffer:

1. **Validation**: checking the input/output connections
2. **Preamp**: applying the pre-gain
   ```cpp
   out[i] = in[i] * m_gain;
   ```
3. **Equalization**: processing through the 10 bands
   ```cpp
   s_eq.Process(out, out, frameCount, channels);
   ```
4. **Clipping protection**: limiting to the range [-1.0, 1.0]
   ```cpp
   if (out[i] > 1.0f) out[i] = 1.0f;
   else if (out[i] < -1.0f) out[i] = -1.0f;
   ```

### 4.3 The biquad filter algorithm

For every audio sample:
```
y[n] = b0*x[n] + b1*x[n-1] + b2*x[n-2] - a1*y[n-1] - a2*y[n-2]
```

Where:
- x[n] = input sample
- y[n] = output sample
- b0, b1, b2, a1, a2 = filter coefficients

### 4.4 Computing the peaking EQ coefficients

```cpp
omega = 2 * PI * centerHz / sampleRate
alpha = sin(omega) / (2 * Q)
A = 10^(gainDb / 40)

b0 = 1 + alpha * A
b1 = -2 * cos(omega)
b2 = 1 - alpha * A
a0 = 1 + alpha / A
a1 = -2 * cos(omega)
a2 = 1 - alpha / A
```

### 4.5 Default frequency bands

The 10-band equalizer works on the following centre frequencies (standard bands):
- 31 Hz
- 62 Hz
- 125 Hz
- 250 Hz
- 500 Hz
- 1 kHz
- 2 kHz
- 4 kHz
- 8 kHz
- 16 kHz

---

## 5. Example build and run

### 5.1 Building the project

#### In Visual Studio:
1. Open the project in Visual Studio
2. Choose the configuration: **Release**
3. Choose the platform: **x64**
4. Build → Build Solution (Ctrl+Shift+B)
5. Output file: `x64\Release\Equalizer.dll`

#### From the command line (MSBuild):
```cmd
"C:\Program Files\Microsoft Visual Studio\2022\Community\MSBuild\Current\Bin\MSBuild.exe" Equalizer.sln /p:Configuration=Release /p:Platform=x64
```

### 5.2 Installing the APO

#### Step 1: Copying the DLL
```cmd
mkdir C:\driver
copy x64\Release\Equalizer.dll C:\driver\
```

#### Step 2: COM registration (as Administrator)
```cmd
C:\Windows\System32\regsvr32.exe "C:\driver\Equalizer.dll"
```

It should report: "DllRegisterServer in C:\driver\Equalizer.dll succeeded."

#### Step 3: Verifying the COM registration
```powershell
$clsid = "{12345678-9ABC-4DEF-8011-223344556677}"
Get-ItemProperty "HKLM:\SOFTWARE\Classes\CLSID\$clsid\InprocServer32"
```

#### Step 4: Verifying the APO catalog
```powershell
Get-ItemProperty "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid"
```

### 5.3 Activation on an audio endpoint

#### Listing the available devices:
```powershell
$renderBase = "Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
Get-ChildItem $renderBase | ForEach-Object {
  $props = "Registry::$($_.Name)\Properties"
  $name = (Get-ItemProperty -Path $props -ErrorAction SilentlyContinue)."{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
  [PSCustomObject]@{ RenderGuid = $_.PSChildName; FriendlyName = $name }
}
```

#### Activation (needs SYSTEM rights):
```powershell
# Run PowerShell as SYSTEM
# psexec -i -s powershell.exe

$ep = "{YOUR-ENDPOINT-GUID}"
$fx = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\$ep\FxProperties"
$clsid = "{12345678-9ABC-4DEF-8011-223344556677}"

Set-ItemProperty $fx -Name "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5" -Value $clsid -Type String
Set-ItemProperty $fx -Name "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6" -Value $clsid -Type String
```

> Later work found that both of these steps are wrong: SYSTEM is denied
> writes to `FxProperties` too (F16; `vm/windows/set_fx.ps1` writes it with
> the backup/restore privileges instead), and setting `,5` *and* `,6` makes
> the engine create two instances and apply the curve twice (`TEST_RESULTS.md`
> Run 4). Use `,5` alone.

#### Restarting the audio engine:
```cmd
net stop audiosrv
net start audiosrv
```

### 5.4 Uninstalling

#### COM unregistration:
```cmd
regsvr32 /u "C:\driver\Equalizer.dll"
```

#### Restoring the original endpoint settings:
```cmd
reg import C:\driver\mmdevices_render_backup.reg
```

---

## 6. Tests

### 6.1 Unit test of the Biquad filter

**Location**: `Tools\WavEqTest.cpp`

**Purpose**: Testing the equalizer's processing on WAV files

**Functionality**:
- Reading a WAV file (32-bit float)
- Configuring the 10-band equalizer
- Processing the audio buffer
- Writing the resulting WAV file

**Example use**:
```cpp
// Read the WAV file
FmtChunk fmt;
std::vector<float> samples;
if (!ReadWavFloat32("input.wav", fmt, samples)) {
    printf("Error reading WAV\n");
    return 1;
}

// Configure the equalizer
DSP::Equalizer10Band eq;
eq.Prepare(fmt.sampleRate, fmt.numChannels);

// Set the band gains
std::array<float, 10> centerHz = {31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000};
std::array<float, 10> gainDb = {6, 3, 0, -3, 0, 0, 3, 6, 3, 0}; // Example V curve
eq.SetBandsPeaking(centerHz, gainDb, 1.0f);

// Process
const uint32_t frames = samples.size() / fmt.numChannels;
eq.Process(samples.data(), samples.data(), frames, fmt.numChannels);

// Write
WriteWavFloat32("output.wav", fmt, samples);
```

### 6.2 Test verifying that the APO loads

**Purpose**: Checking whether the Windows Audio Engine loads the APO

**Method 1: Process Monitor**
```
1. Start Process Monitor (Sysinternals)
2. Filter: Process Name is audiodg.exe
3. Filter: Path contains Equalizer.dll
4. Start playing audio
5. Check whether the DLL is loaded
```

**Method 2: File logs**
Add to `DllMain`:
```cpp
case DLL_PROCESS_ATTACH:
    CreateFileW(L"C:\\driver\\eq_apo_loaded.txt", GENERIC_WRITE, ...);
    break;
```

**Method 3: ListDLLs (Sysinternals)**
```cmd
listdlls audiodg.exe | findstr /i equalizer
```

### 6.3 Test of signal-processing correctness

**Sine wave test signal**:
```cpp
// Generate a 1 kHz tone
const float freq = 1000.0f;
const float sampleRate = 48000.0f;
const uint32_t duration = 1; // second
const uint32_t samples = sampleRate * duration;

std::vector<float> sine(samples);
for (uint32_t i = 0; i < samples; ++i) {
    sine[i] = std::sin(2.0f * M_PI * freq * i / sampleRate);
}

// Apply the equalizer with a boost at 1 kHz
DSP::Equalizer10Band eq;
eq.Prepare(sampleRate, 1);
std::array<float, 10> gains = {0, 0, 0, 0, 0, 6, 0, 0, 0, 0}; // +6dB @ 1kHz
eq.SetBandsPeaking(centerHz, gains, 1.0f);
eq.Process(sine.data(), sine.data(), samples, 1);

// Verify the gain: the amplitude should rise ~2x for +6dB
```

### 6.4 RT-safety performance test

**Measuring the processing time**:
```cpp
#include <chrono>

auto start = std::chrono::high_resolution_clock::now();
eq.Process(buffer, buffer, frames, channels);
auto end = std::chrono::high_resolution_clock::now();

auto duration = std::chrono::duration_cast<std::chrono::microseconds>(end - start);
float samplesPerSecond = (frames * channels) / (duration.count() / 1e6f);

// For RT: samplesPerSecond should be >> sampleRate
printf("Throughput: %.2f Msps (%.2fx realtime)\n", 
       samplesPerSecond / 1e6f, 
       samplesPerSecond / sampleRate);
```

---

## 7. Problems encountered

### 7.1 Problem: The Audio Engine does not load the APO

**Symptoms**:
- COM registration and the APO catalog done correctly
- Endpoint FxProperties set to the equalizer's CLSID
- The diagnostic file `C:\driver\eq_apo.txt` is not created
- `audiodg.exe` does not load `Equalizer.dll`

**Cause**:
On Windows 11 with an OEM audio stack (Realtek UAPO + Nahimic APO), the standard approach of setting `StreamEffectClsid`/`ModeEffectClsid` is not enough. The OEM driver uses a more complex chain-effects mechanism with additional properties:
```
{d3993a3f-99c2-4402-b5ec-a92a0367664b},5/6/7/11/12 (MultiString lists)
{670173E3-78CF-11E5-A837-0800200C9A66} (mode-related GUID groups)
```

> Later work found other causes: the catalog entry was written to a key
> Windows does not read (F15), and the APO refused the COM aggregation
> audiodg uses (F17). The `{d3993a3f…}` values list processing modes, not
> APOs. See `ARCHITECTURE.md` §7.7.

### 7.2 Problem: Access Denied when writing to the endpoint registry

**Symptoms**:
```
Set-ItemProperty : Requested registry access is not allowed.
```

**Cause**:
The keys in `HKLM\...\MMDevices\Audio\Render\{GUID}\FxProperties` are protected by:
- Advanced ACLs (Access Control Lists)
- Security descriptors defined by the driver
- Even the SYSTEM account has restricted access

**Workarounds tested**:
1. ✗ Running PowerShell as Administrator - not enough
2. ✗ Running as SYSTEM (PsExec) - still blocked
3. ✓ Installing through an INF with `InstallHinfSection` - works partly
4. ✓ An extension INF for a specific device - needs a signed driver

**Solution**:
Using an INF file with an `AddReg` section, installed with:
```cmd
rundll32 setupapi.dll,InstallHinfSection DefaultInstall 132 .\installer\EqualizerTest.inf
```

### 7.3 Problem: Secure Boot and VBS block it

**Symptoms**:
- PnP rejects installing the extension INF
- "INF is not a valid extension driver package"

**Cause**:
- **Secure Boot** requires a digitally signed driver (a .cat catalog)
- **Virtualization-Based Security** (VBS/Device Guard) blocks unsigned kernel-mode components

**Temporary solution**:
1. Turn off Secure Boot in the BIOS/UEFI
2. Turn off VBS:
   ```cmd
   bcdedit /set hypervisorlaunchtype off
   reg add "HKLM\SYSTEM\CurrentControlSet\Control\DeviceGuard" /v EnableVirtualizationBasedSecurity /t REG_DWORD /d 0 /f
   ```
3. Restart the system

**Production solution**:
- Getting a code signing certificate (Extended Validation)
- Creating a catalog file (.cat) with `inf2cat`
- Signing the driver with `signtool`
- Submitting it to the Microsoft Hardware Dev Center for attestation signing

### 7.4 Problem: Conflicts with existing OEM APOs

**Symptoms**:
- Realtek UAPO (`RltkAPOU642.dll`) and Nahimic APO (`NahimicAPO4.dll`) are already loaded
- The custom equalizer is not added to the pipeline

**Cause**:
The OEM driver builds a closed effects chain. Overwriting `StreamEffectClsid` replaces the OEM chain entirely, which loses the manufacturer's features (e.g. virtual surround, noise reduction).


### 7.5 Problem: No documentation for Audio Effects Discovery

**Symptoms**:
- The extension INF is accepted, but the APO is not activated
- No clear examples of integrating with Realtek UAPO

**Cause**:
Microsoft introduced a new **Audio Effects Discovery** model in Windows 11, but its documentation is fragmentary. The model requires:
- Property store keys for effects capabilities
- Declaring effect types (EQ, Reverb, etc.)
- Integration with the Settings app

### 7.6 Problem: APO threading model

**Symptoms**:
- Occasional audio crackling
- Race conditions when changing parameters

**Cause**:
`APOProcess()` is called on a high-priority thread (the RT thread). Any lock or memory allocation causes missed buffers (underruns).

---

## Summary

The project implements a working 10-band equalizer as a Windows Audio Processing Object, with the following achievements:

✅ **Complete DSP implementation**: RT-safe biquad filters with configurable coefficients  
✅ **Full COM/APO integration**: All the required WASAPI interfaces  
✅ **Working code**: The equalizer processes audio correctly in test environments  
✅ **Test tools**: WavEqTest for offline testing   

⚠️ **Main challenge**: Integrating with OEM audio stacks (Realtek UAPO) on Windows 11 requires a digitally signed extension driver.

---

**Author**: Krzysztof Tarka  
**Date**: 29 January 2026  
**Version**: 1.0.0
