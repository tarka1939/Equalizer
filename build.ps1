<#
.SYNOPSIS
    Builds System Equalizer on Windows into a ready-to-run dist\ folder.

.DESCRIPTION
    One command for what docs/en/README.md "Build" describes piece by piece:

      1. Python   .venv in the repo root (created if missing), CurveGen
                  installed into it editable with its dev extras, plus
                  sounddevice and soundcard, which the GUI's Measure & Test
                  tab needs to play and record.
      2. Native   Visual Studio found with vswhere, its x64 build environment
                  loaded into this process, then the CMake build (DSP, the
                  daemon, WavEqTest, the cross-platform tests) in
                  build\msvc\ and Equalizer.dll (the in-repo APO) with
                  msbuild.
      3. GUI      dotnet publish into dist\GUI\.
      4. dist\    eq-daemon.exe and WavEqTest.exe in dist\bin\,
                  Equalizer.dll in dist\apo\, and dist\README.txt.

    With -Test it also runs every test suite: ctest, the two Windows-only APO
    test programs, CurveGen's pytest and GUI.Tests.

    What it never does:
      - register Equalizer.dll, write to the audio registry keys, touch
        Equalizer APO's config.txt or anything under %ProgramData%. Installing
        the APO is a separate, deliberate step: see dist\README.txt.
      - need administrator rights. Run it from a normal PowerShell.
      - delete anything outside build\msvc\ and dist\, both generated and
        ignored by git; and those only with -Clean.

    dist\ sits inside the repo on purpose: the GUI finds CurveGen by walking
    up from its own folder to the folder holding CurveGen\tools\livetest.py,
    and the Python to run it with as that folder's .venv
    (GUI/Services/LiveTestSettings.cs, ToolLocator). From dist\GUI\ both are
    found with no settings. Copy dist\GUI\ elsewhere and you must set the
    Python and CurveGen paths in the GUI's settings.

    Needs: Python 3.11+ (the "py" launcher or python.exe on PATH), Visual
    Studio 2022 or later with "Desktop development with C++", and the .NET 8
    SDK. None has to be on PATH except Python and dotnet; CMake and Ninja
    come from Visual Studio's own copies when they are not on PATH.

    On Linux, build with the commands in docs/en/README.md instead: the
    daemon needs PipeWire, which this script does not handle.

.PARAMETER Test
    Run every test suite after building. Nothing plays audio; the APO
    registry tests write only under a scratch key in HKEY_CURRENT_USER and
    remove it.

.PARAMETER Clean
    Delete build\msvc\ and dist\ first, for a from-scratch build.

.PARAMETER SkipPython
    Leave .venv as it is (no pip install). Use when offline.

.PARAMETER SkipNative
    Skip the C++ builds (CMake and Equalizer.dll).

.PARAMETER SkipGui
    Skip the GUI publish.

.EXAMPLE
    .\build.ps1
    Build everything into dist\.

.EXAMPLE
    .\build.ps1 -Clean -Test
    From scratch, then run all the tests.
#>
[CmdletBinding()]
param(
    [switch]$Test,
    [switch]$Clean,
    [switch]$SkipPython,
    [switch]$SkipNative,
    [switch]$SkipGui
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'

# Everything is relative to this script's folder, the repo root, whatever the
# caller's current directory is.
$Root     = $PSScriptRoot
$BuildDir = Join-Path $Root 'build\msvc'
$Dist     = Join-Path $Root 'dist'
$Venv     = Join-Path $Root '.venv'
$VenvPy   = Join-Path $Venv 'Scripts\python.exe'

if (-not (Test-Path (Join-Path $Root 'CurveGen\tools\livetest.py'))) {
    throw "build.ps1 must stay in the repo root (no CurveGen\tools\livetest.py next to it: $Root)"
}
if ($env:OS -ne 'Windows_NT') {
    throw 'build.ps1 is for Windows. On Linux, follow the Build section of docs/en/README.md.'
}

$started = Get-Date
$results = New-Object System.Collections.Generic.List[string]

function Write-Step([string]$text) {
    Write-Host ''
    Write-Host "==> $text" -ForegroundColor Cyan
}

# Runs a native program and stops the script if it fails. PowerShell does not
# stop on a non-zero exit code by itself.
function Invoke-Native([string]$exe, [string[]]$arguments) {
    Write-Host "    $exe $($arguments -join ' ')" -ForegroundColor DarkGray
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "'$exe' failed with exit code $LASTEXITCODE" }
}

# Deletes a generated folder, but only one inside the repo root, so a wrong
# variable can never point this at anything else.
function Remove-Generated([string]$path) {
    $full = [System.IO.Path]::GetFullPath($path)
    $rootFull = [System.IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
    if (-not $full.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "refusing to delete ${full}: not inside $rootFull"
    }
    if (Test-Path $full) {
        Write-Host "    removing $full"
        Remove-Item -LiteralPath $full -Recurse -Force
    }
}

# ---------------------------------------------------------------------------
if ($Clean) {
    Write-Step 'Clean: build\msvc and dist'
    Remove-Generated $BuildDir
    Remove-Generated $Dist
}

# ---------------------------------------------------------------------------
# 1. Python: .venv + CurveGen
# ---------------------------------------------------------------------------
function Find-Python {
    # The py launcher first: "python" on PATH is often the Microsoft Store stub.
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) { $candidates += , @('py', '-3') }
    if (Get-Command python -ErrorAction SilentlyContinue) { $candidates += , @('python') }
    foreach ($c in $candidates) {
        $exe = $c[0]
        $pre = @($c | Select-Object -Skip 1)
        $ok = & $exe @pre -c 'import sys; print(int(sys.version_info >= (3, 11)))' 2>$null
        if ($LASTEXITCODE -eq 0 -and "$ok".Trim() -eq '1') { return , $c }
    }
    throw 'Python 3.11 or later not found (tried "py -3" and "python"). Install it from python.org.'
}

if (-not $SkipPython) {
    Write-Step 'Python: .venv and CurveGen'
    if (-not (Test-Path $VenvPy)) {
        $py = Find-Python
        $pre = @($py | Select-Object -Skip 1)
        Invoke-Native $py[0] ($pre + @('-m', 'venv', $Venv))
    } else {
        Write-Host "    using the existing $Venv"
    }
    Invoke-Native $VenvPy @('-m', 'pip', 'install', '--quiet', '--upgrade', 'pip')
    # Editable: the GUI and the tools run the code in CurveGen\ itself, so a
    # git pull needs no reinstall (only new dependencies would).
    Invoke-Native $VenvPy @('-m', 'pip', 'install', '--quiet', '-e', "$Root\CurveGen[dev]")
    # Not CurveGen dependencies (eq-curvegen never touches audio devices), but
    # the GUI's Measure & Test tab plays and records through them.
    Invoke-Native $VenvPy @('-m', 'pip', 'install', '--quiet', 'sounddevice', 'soundcard')
    $results.Add('Python: .venv with CurveGen (editable), sounddevice, soundcard')
} elseif (-not (Test-Path $VenvPy)) {
    Write-Warning "-SkipPython given but there is no $VenvPy; the GUI will fall back to python.exe on PATH."
}

# ---------------------------------------------------------------------------
# 2. Native: Visual Studio environment, CMake, Equalizer.dll
# ---------------------------------------------------------------------------
function Import-VsEnvironment {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path $vswhere)) { throw "vswhere.exe not found ($vswhere): is Visual Studio installed?" }
    $vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $vs) { throw 'No Visual Studio with the C++ x64 tools ("Desktop development with C++").' }
    $vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
    Write-Host "    Visual Studio: $vs"
    # vcvars64.bat sets its variables in a cmd.exe; run it there, print the
    # environment, and copy it into this PowerShell process (not the machine
    # or user environment: nothing outlives this script).
    $lines = & cmd.exe /d /s /c "`"$vcvars`" >nul 2>&1 && set"
    if ($LASTEXITCODE -ne 0) { throw "vcvars64.bat failed ($vcvars)" }
    foreach ($line in $lines) {
        $i = $line.IndexOf('=')
        if ($i -gt 0) { Set-Item -Path "Env:$($line.Substring(0, $i))" -Value $line.Substring($i + 1) }
    }
    # Visual Studio ships CMake and Ninja; use them when none is on PATH.
    $bundled = Join-Path $vs 'Common7\IDE\CommonExtensions\Microsoft\CMake'
    foreach ($tool in @(@('cmake', 'CMake\bin'), @('ninja', 'Ninja'))) {
        if (-not (Get-Command $tool[0] -ErrorAction SilentlyContinue)) {
            $dir = Join-Path $bundled $tool[1]
            if (-not (Test-Path $dir)) { throw "$($tool[0]) is not on PATH and not in Visual Studio ($dir)" }
            $env:PATH = "$dir;$env:PATH"
        }
    }
}

if (-not $SkipNative) {
    Write-Step 'Native: Visual Studio build environment'
    Import-VsEnvironment

    Write-Step 'Native: CMake (DSP, eq-daemon, WavEqTest, tests) in build\msvc'
    if (-not (Test-Path (Join-Path $BuildDir 'build.ninja'))) {
        Invoke-Native 'cmake' @('-S', $Root, '-B', $BuildDir, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release')
    }
    Invoke-Native 'cmake' @('--build', $BuildDir)
    $results.Add('CMake: build\msvc (eq-daemon.exe, WavEqTest.exe, test programs)')

    Write-Step 'Native: Equalizer.dll (the in-repo APO)'
    $msb = @('/p:Configuration=Release', '/p:Platform=x64', '/m', '/v:minimal', '/nologo')
    Invoke-Native 'msbuild' (@("$Root\Equalizer\Equalizer.vcxproj") + $msb)
    $results.Add('msbuild: Equalizer\x64\Release\Equalizer.dll')
    if ($Test) {
        # Windows-only: they need the real COM and registry headers.
        Invoke-Native 'msbuild' (@("$Root\Equalizer\tests\EqualizerComExportsTests.vcxproj") + $msb)
        Invoke-Native 'msbuild' (@("$Root\Equalizer\tests\EqualizerRegistryUtilTests.vcxproj") + $msb)
    }
}

# ---------------------------------------------------------------------------
# 3. GUI
# ---------------------------------------------------------------------------
if (-not $SkipGui) {
    Write-Step 'GUI: dotnet publish into dist\GUI'
    if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) { throw 'dotnet not found: install the .NET 8 SDK.' }
    Invoke-Native 'dotnet' @('publish', "$Root\GUI\GUI.csproj", '-c', 'Release', '-o', "$Dist\GUI", '--nologo')
    $results.Add('GUI: dist\GUI\EqualizerGUI.exe')
}

# ---------------------------------------------------------------------------
# 4. dist\
# ---------------------------------------------------------------------------
Write-Step 'dist: collect the programs'
New-Item -ItemType Directory -Force -Path $Dist | Out-Null
$copies = @(
    @("$BuildDir\daemon\eq-daemon.exe", 'bin'),
    @("$BuildDir\WavEqTest.exe", 'bin'),
    @("$Root\Equalizer\x64\Release\Equalizer.dll", 'apo')
)
foreach ($c in $copies) {
    if (Test-Path $c[0]) {
        $to = Join-Path $Dist $c[1]
        New-Item -ItemType Directory -Force -Path $to | Out-Null
        Copy-Item -LiteralPath $c[0] -Destination $to -Force
        Write-Host "    $($c[1])\$(Split-Path $c[0] -Leaf)"
    } elseif (-not $SkipNative) {
        Write-Warning "expected build output missing: $($c[0])"
    }
}

$readme = @"
System Equalizer -- built by build.ps1 on $(Get-Date -Format 'yyyy-MM-dd HH:mm') from $(git -C $Root rev-parse --short HEAD 2>$null)

GUI\EqualizerGUI.exe
    The application: measure (Measure & Test tab), build an EQ from layers
    (EQ tab), apply it to Equalizer APO or the in-repo APO. Needs the .NET 8
    runtime. It uses the repo's CurveGen and .venv, found by walking up from
    this folder, so keep dist\ inside the repo (or set the paths in its
    settings). Nothing plays without a click and a confirmation.

..\.venv\Scripts\eq-curvegen.exe
    The command-line curve generator (eq-curvegen --help).

bin\WavEqTest.exe
    Runs a WAV file through the 10-band EQ, offline.

bin\eq-daemon.exe
    The audio daemon: a PipeWire filter on Linux; on Windows a bridge from
    a (virtual cable's) output to your DAC (--source / --sink; --list-devices).

apo\Equalizer.dll
    The in-repo APO. NOT installed by build.ps1: registering it changes the
    system's audio processing and needs administrator rights. To use it:
    ..\installer\install_apo.ps1 -List, then -Device "<name>" (elevated;
    -DryRun first); ..\installer\uninstall_apo.ps1 puts everything back.
    See docs\en\README.md, "Windows: the in-repo APO for everyday use".

Docs: docs\en\README.md (English), docs\pl\README.md (Polski).
"@
Set-Content -Path (Join-Path $Dist 'README.txt') -Value $readme -Encoding UTF8

# ---------------------------------------------------------------------------
# 5. Tests (-Test)
# ---------------------------------------------------------------------------
if ($Test) {
    if (-not $SkipNative) {
        Write-Step 'Test: ctest'
        Invoke-Native 'ctest' @('--test-dir', $BuildDir, '--output-on-failure')
        Write-Step 'Test: Equalizer COM exports (the real APO, no audio device)'
        Invoke-Native "$Root\Equalizer\tests\x64\Release\EqualizerComExportsTests.exe" @()
        Write-Step 'Test: Equalizer registry helpers (scratch key under HKCU)'
        Invoke-Native "$Root\Equalizer\tests\x64\Release\EqualizerRegistryUtilTests.exe" @()
        $results.Add('Tests: ctest, COM exports, registry helpers passed')
    }
    if (Test-Path $VenvPy) {
        Write-Step 'Test: CurveGen pytest'
        Push-Location (Join-Path $Root 'CurveGen')
        try { Invoke-Native $VenvPy @('-m', 'pytest', 'tests', '-q', '-p', 'no:cacheprovider') }
        finally { Pop-Location }
        $results.Add('Tests: CurveGen pytest passed')
    }
    if (-not $SkipGui) {
        Write-Step 'Test: GUI.Tests (fake process runner; opt-in tests run the real eq-curvegen offline and eq-daemon --no-audio)'
        $env:EQGUI_PYTHON = $VenvPy
        $env:EQGUI_CURVEGEN = Join-Path $Root 'CurveGen'
        $env:EQGUI_DAEMON = Join-Path $Dist 'bin\eq-daemon.exe'
        Invoke-Native 'dotnet' @('test', "$Root\GUI.Tests\GUI.Tests.csproj", '--nologo')
        $results.Add('Tests: GUI.Tests passed')
    }
}

# ---------------------------------------------------------------------------
Write-Step "Done in $([int]((Get-Date) - $started).TotalSeconds) s"
$results | ForEach-Object { Write-Host "    $_" }
Write-Host ''
Write-Host "    Run the GUI:  $Dist\GUI\EqualizerGUI.exe" -ForegroundColor Green
Write-Host "    What is where, and how the APO is installed (by hand): $Dist\README.txt"
