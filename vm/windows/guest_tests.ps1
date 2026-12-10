<#
.SYNOPSIS
  One test step inside eq-win. run_tests.py calls this once per step, through
  as_task.ps1 -As User (the logged-on desktop and audio session), and records
  the exit code: 0 = PASS.

  Layout in the guest:
    C:\eq\src      the commit under test (git archive), CurveGen installed -e
    C:\eq\venv     Python 3.12 + numpy/scipy/soundcard/sounddevice
    C:\eq\work     generated rooms, curves and configs
    C:\driver      the in-repo Equalizer.dll, built on the host

  Steps (LIVE_TEST_PLAN.md ids in brackets):
    setup             install CurveGen from C:\eq\src, make rooms and curves
    pytest            CurveGen's unit tests on a clean Windows install
    inventory         endpoints, FxProperties, audiodg modules -- informational
    baseline          [L2.1]  loopback of the bare endpoint is flat
    eqapo_attach      [L2.2 precondition]  Device Selector, through UIA
    eqapo_check       Equalizer APO's registration landed on the endpoint
    eqapo -Variant synthetic|param|perch|leak|fullscale|graphiceq|graphiceq_steep|autoeq_fir   [L2.2-L2.5]
    inrepo_register   [L4 section 1]  regsvr32, COM + APO catalog entries
    inrepo -Variant sfx|sfx_mfx|csfx   [L4]  see set_fx.ps1; append _dpadg0 or
                      _dpadg1 to force DisableProtectedAudioDG for that run
    inrepo_preset     [L4.5]  the APO's preset file, loaded live (sfx layout)
#>
param(
    [Parameter(Mandatory)] [string] $Step,
    [string] $Variant = ''
)
$ErrorActionPreference = 'Stop'
$src = 'C:\eq\src'
$py = 'C:\eq\venv\Scripts\python.exe'
$curvegen = 'C:\eq\venv\Scripts\eq-curvegen.exe'
$tools = "$src\CurveGen\tools"
$work = 'C:\eq\work'
$here = "$src\vm\windows"
$clsid = '{8E259F55-B32B-4FB8-8995-5965798B2C08}'
New-Item -ItemType Directory -Force $work | Out-Null

# Native programs: under 'Stop', PowerShell 5.1 turns any stderr line (a pip
# notice, a soundcard warning) into a terminating error once it is redirected.
# Functions get their own scope, so 'Continue' here does not leak out.
function Native([string] $exe, [string[]] $argv) {
    $ErrorActionPreference = 'Continue'
    & $exe @argv 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE) { throw "$exe $argv -> exit $LASTEXITCODE" }
}
function Speaker {
    $ErrorActionPreference = 'Continue'
    $deadline = (Get-Date).AddSeconds(60)
    while ($true) {   # endpoints vanish for a few seconds after an audiosrv restart
        $n = (& $py -c "import soundcard as sc; s = sc.default_speaker(); print(s.name if s else '')" 2>$null)
        if ($n) { return "$n".Trim() }
        if ((Get-Date) -gt $deadline) { throw 'no default render endpoint' }
        Start-Sleep 2
    }
}
function Endpoint {
    $base = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
    $act = @(Get-ChildItem $base | Where-Object { (Get-ItemProperty $_.PSPath).DeviceState -eq 1 })
    if ($act.Count -ne 1) { throw "expected one active render endpoint, found $($act.Count)" }
    $act[0].PSChildName
}
function Loopback([string] $expect, [double] $amp = 0.05) {
    $ErrorActionPreference = 'Continue'
    # -u: a crash must not take the output so far with it (stdout to a pipe is
    # block-buffered).
    $argv = @('-u', 'loopback.py', '--device', (Speaker), '--amp', $amp)
    if ($expect) { $argv += @('--expect', $expect) }
    # loopback.py exits 0 (pass), 1 (fail) or 2 (no trustworthy take). Any
    # other code is python.exe itself dying: in this VM it died with
    # 0xC000070A in ntdll in 2 takes of 15, printing nothing
    # (LIVE_TEST_PLAN.md F19). Such a take measured nothing, so retake it, and
    # call the expectation untested (2) if it keeps happening.
    for ($try = 1; ; $try++) {
        Push-Location $tools
        try { $out = @(& $py @argv 2>&1 | ForEach-Object { "$_" }); $rc = $LASTEXITCODE } finally { Pop-Location }
        $out | Write-Host
        if ($rc -in 0, 1, 2) { break }
        Write-Host ('loopback.py died, exit 0x{0:X8}' -f $rc)
        if ($try -ge 3) { Write-Host 'RIG FAILURE: python.exe died in every try'; $rc = 2; break }
        Write-Host 'retaking'
    }
    return [pscustomobject]@{ rc = $rc; text = ($out -join "`n") }
}
function Restart-Audio {
    Restart-Service AudioEndpointBuilder -Force
    Start-Service audiosrv
    Start-Sleep 3
    [void](Speaker)
    # Prime the engine so audiodg exists (it starts on first stream).
    $ErrorActionPreference = 'Continue'
    & $py -c "import soundcard as sc, numpy as np; sc.default_speaker().play(np.zeros((4800, 2), 'float32'), samplerate=48000)"
}
function AudiodgModules {
    $p = Get-Process audiodg -ErrorAction SilentlyContinue
    if (-not $p) { return @('(audiodg not running)') }
    # A protected audiodg (DisableProtectedAudioDG absent or 0) refuses to
    # list its modules even to an administrator. That is a result, not an error.
    try { $mods = @($p.Modules) } catch { return @("(audiodg modules unreadable: $($_.Exception.InnerException.Message))") }
    @($mods | Where-Object { $_.FileName -notlike "$env:windir\*" } | ForEach-Object { $_.FileName })
}
function Get-Dpadg {
    (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio' -ErrorAction SilentlyContinue).DisableProtectedAudioDG
}
function Set-Dpadg($value) {   # $null removes the value
    $k = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio'
    if ($null -eq $value) { As-System "Remove-ItemProperty '$k' DisableProtectedAudioDG -ErrorAction SilentlyContinue" }
    # Never New-Item -Force an existing registry key: it recreates it empty.
    else { As-System "New-ItemProperty '$k' DisableProtectedAudioDG -Value $value -PropertyType DWord -Force | Out-Null" }
}
function As-System([string] $command) {
    & "$here\as_task.ps1" -As System -Command $command
    if ($LASTEXITCODE) { throw "SYSTEM task failed ($LASTEXITCODE): $command" }
}

switch ($Step) {

'setup' {
    # No build isolation: that downloads setuptools from PyPI on every run, and
    # pip's network access can hang in this guest (truststore's call into the
    # Windows certificate API faults, then the retry never returns; see
    # provision.ps1). provision.ps1 puts setuptools in the venv; a snapshot from
    # before that gets it here, once per run, with certifi's CAs.
    $haveBackend = & {   # own scope: an ImportError on stderr must not stop the step
        $ErrorActionPreference = 'Continue'
        & $py -c 'import setuptools, wheel' 2>$null
        $LASTEXITCODE -eq 0
    }
    if (-not $haveBackend) {
        'the venv has no setuptools/wheel (snapshot predates provision.ps1 installing them); installing'
        Native $py @('-m', 'pip', 'install', '-q', '--use-deprecated=legacy-certs', 'setuptools', 'wheel')
    }
    Native $py @('-m', 'pip', 'install', '-q', '--no-deps', '--no-build-isolation', '-e', "$src\CurveGen")
    Push-Location $work
    try {
        Native $py @("$here\make_rooms.py", $work)
        Native $curvegen @('eqapo', '--input', 'synthetic_ir.wav', '--ir', '--output', 'synthetic_config.txt')
        Native $curvegen @('eqapo', '--input', 'room_L.wav', '--ir', '--mode', 'parametric', '--output', 'param.txt')
        Native $curvegen @('eqapo', '--channel-input', 'L=room_L.wav', '--channel-input', 'R=room_R.wav',
            '--ir', '--mode', 'parametric', '--match-channels', '--output', 'perch.txt',
            '--preset', 'perch_preset.json')
        # L4.5: a curve layer, i.e. a FIR in the APO and GraphicEQ for Equalizer
        # APO. The FIR is designed in inrepo_preset itself, at the endpoint's
        # mix rate, which this step does not know.
        'GraphicEQ: 20 0; 80 0; 300 4; 1000 -3; 4000 2; 12000 0; 20000 0' | Set-Content curve_in.txt
        # L2.5: the same curve layer through Equalizer APO itself, as the
        # GraphicEQ line `layers` writes (rate-independent, so made here), and
        # a steep one where the interpolation between points decides the
        # answer: octave-apart swings of 12 dB in the bass, a 16 dB step
        # across a fifth at 1.2-1.5 kHz, a -10 dB shelf from 10 kHz.
        foreach ($c in @(@('curve_in.txt', 'graphiceq'),
                         @('curve_steep_in.txt', 'graphiceq_steep'))) {
            if ($c[1] -eq 'graphiceq_steep') {
                'GraphicEQ: 25 -6; 40 6; 63 -6; 100 6; 160 0; 1000 0; 1200 8; 1500 -8; 2000 0; 8000 0; 10000 -10; 20000 -10' |
                    Set-Content $c[0]
            }
            Remove-Item "$($c[1])_project.json" -ErrorAction SilentlyContinue
            Native $curvegen @('import', '--input', $c[0], '--project', "$($c[1])_project.json")
            Native $curvegen @('layers', '--project', "$($c[1])_project.json", '--eqapo', "$($c[1]).txt")
        }
        # L2.5, auto-EQ as FIR (ARCHITECTURE.md 6.4 step 2): a room with narrow
        # modes fitted in hybrid mode (a few wide bells, the rest as a GraphicEQ
        # line), plus a small curve layer, so the config has two GraphicEQ lines
        # that Equalizer APO must sum as parse_eqapo does.
        '20 0', '300 3', '1000 -2', '4000 1', '20000 0' | Set-Content autoeq_fir_curve.txt
        Remove-Item autoeq_fir_project.json -ErrorAction SilentlyContinue
        Native $curvegen @('autoeq', '--ir', 'room_modes.wav', '--project', 'autoeq_fir_project.json',
            '--mode', 'hybrid', '--fir-max-hz', '500')
        Native $curvegen @('layers', '--project', 'autoeq_fir_project.json', '--curve', 'autoeq_fir_curve.txt',
            '--eqapo', 'autoeq_fir.txt')
        # L2.3 negative control: drop the trailing "Channel: all" and append a
        # filter; Equalizer APO should apply it to the last channel block only.
        $perch = Get-Content perch.txt
        $last = ($perch | Select-String -Pattern '^\s*Channel:\s*all\s*$' | Select-Object -Last 1).LineNumber
        if (-not $last) { throw 'perch.txt has no trailing Channel: all' }
        ($perch[0..($last - 2)] + 'Filter: ON PK Fc 1000 Hz Gain 6 dB Q 1') | Set-Content leak.txt
        # L4: the APO's compiled-in curve (Equalizer/BandEqualizer.cpp, Q 1, no preamp),
        # once and twice (an APO instantiated in two slots applies it twice).
        $curve = @('Filter: ON PK Fc 31.25 Hz Gain 5 dB Q 1', 'Filter: ON PK Fc 62.5 Hz Gain 3 dB Q 1',
            'Filter: ON PK Fc 125 Hz Gain 2 dB Q 1', 'Filter: ON PK Fc 4000 Hz Gain 2 dB Q 1',
            'Filter: ON PK Fc 8000 Hz Gain 3 dB Q 1', 'Filter: ON PK Fc 16000 Hz Gain 5 dB Q 1')
        (@('Preamp: 0 dB') + $curve) | Set-Content inrepo_default.txt
        (@('Preamp: 0 dB') + $curve + $curve) | Set-Content inrepo_twice.txt
        Get-ChildItem *.txt | ForEach-Object { "--- $($_.Name)"; Get-Content $_ }
    } finally { Pop-Location }
}

'pytest' {
    Push-Location "$src\CurveGen"
    $ErrorActionPreference = 'Continue'
    try { & $py -m pytest tests -q -p no:cacheprovider 2>&1 | ForEach-Object { "$_" }; exit $LASTEXITCODE }
    finally { Pop-Location }
}

'inventory' {
    $os = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
    "Windows: $($os.ProductName) $($os.DisplayVersion) build $($os.CurrentBuild).$($os.UBR)"
    "audiosrv: $((Get-Service audiosrv).Status)   AudioEndpointBuilder: $((Get-Service AudioEndpointBuilder).Status)"
    $a = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio' -ErrorAction SilentlyContinue
    "DisableProtectedAudioDG: $($a.DisableProtectedAudioDG)"
    $base = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
    foreach ($e in Get-ChildItem $base) {
        $props = Get-ItemProperty "$($e.PSPath)\Properties" -ErrorAction SilentlyContinue
        $ename = $props.'{a45c254e-df1c-4efd-8020-67d146a850e0},2'    # PKEY_Device_DeviceDesc ("Speakers")
        $iface = $props.'{b3f8fa53-0004-438e-9003-51a46e139bfc},6'    # PKEY_DeviceInterface_FriendlyName
        "endpoint $($e.PSChildName) state=$((Get-ItemProperty $e.PSPath).DeviceState) name='$ename ($iface)'"
        $fx = Get-Item "$($e.PSPath)\FxProperties" -ErrorAction SilentlyContinue
        if ($fx) {
            foreach ($n in $fx.GetValueNames()) {
                "    FX {0} [{1}] = {2}" -f $n, $fx.GetValueKind($n), ((@($fx.GetValue($n)) | ForEach-Object { "$_" }) -join ' | ')
            }
        } else { '    (no FxProperties key)' }
    }
    "Equalizer APO child APOs: " + ((Get-ChildItem 'HKLM:\SOFTWARE\EqualizerAPO\Child APOs' -ErrorAction SilentlyContinue | ForEach-Object PSChildName) -join ', ')
    "default speaker: $(Speaker)"
    Push-Location $tools
    try { Native $py @('loopback.py', '--list') } finally { Pop-Location }
    "audiodg non-Windows modules: $((AudiodgModules) -join ', ')"
}

'baseline' {
    $r = Loopback '' 0.01
    exit $r.rc
}

'eqapo_attach' {
    # The device row shows the endpoint name ("Speakers") and the adapter.
    $name = (Speaker) -replace '\s*\(.*$', ''
    & "$here\eqapo_attach.ps1" -Match $name
    exit $LASTEXITCODE
}

'eqapo_check' {
    $ep = Endpoint
    $child = Get-Item "HKLM:\SOFTWARE\EqualizerAPO\Child APOs\$ep" -ErrorAction SilentlyContinue
    if (-not $child) { throw "no Equalizer APO child-APO entry for $ep" }
    "child APO entry: $($child.Name)"
    $cfg = Join-Path (Get-ItemProperty 'HKLM:\SOFTWARE\EqualizerAPO').ConfigPath 'config.txt'
    Copy-Item $cfg "$work\config.txt.as-installed" -Force
    "--- config.txt as installed"; Get-Content $cfg
    # Test session: every eqapo step writes the config under test to live_test.txt.
    Set-Content $cfg @('# VM TEST SESSION', 'Include: live_test.txt')
    Set-Content (Join-Path (Split-Path $cfg) 'live_test.txt') '# empty'
    Start-Sleep 2
    Restart-Audio   # a fresh audiodg, so the module list reflects the new chain
    "audiodg non-Windows modules: $((AudiodgModules) -join ', ')"
    if (-not ((AudiodgModules) -match 'EqualizerAPO')) { throw 'EqualizerAPO.dll is not loaded in audiodg' }
}

'eqapo' {
    $cfgDir = (Get-ItemProperty 'HKLM:\SOFTWARE\EqualizerAPO').ConfigPath
    $file = @{ synthetic = 'synthetic_config.txt'; param = 'param.txt'; perch = 'perch.txt'
               leak = 'leak.txt'; fullscale = 'synthetic_config.txt'
               graphiceq = 'graphiceq.txt'; graphiceq_steep = 'graphiceq_steep.txt'
               autoeq_fir = 'autoeq_fir.txt' }[$Variant]
    if (-not $file) { throw "unknown eqapo variant '$Variant'" }
    Copy-Item "$work\$file" "$cfgDir\live_test.txt" -Force
    Start-Sleep 3   # Equalizer APO reloads on change
    $amp = if ($Variant -eq 'fullscale') { 1.0 } else { 0.05 }
    $r = Loopback "$work\$file" $amp
    $rc = $r.rc
    if ($Variant -eq 'fullscale' -and $r.text -match 'CLIPPED') { Write-Host 'FAIL: output reached 0 dBFS'; $rc = 1 }
    if ($rc -eq 1) {
        # Evidence for a wrong result, then one retake on a fresh engine: a
        # retake that passes points at the reload, not at the config. The
        # step's verdict stays the first take's. The restart also hands the
        # next variant a working engine.
        '=== diagnostics'
        "audiodg non-Windows modules: $((AudiodgModules) -join ', ')"
        "--- $cfgDir\live_test.txt"; Get-Content "$cfgDir\live_test.txt"
        As-System ("Get-ChildItem 'C:\Windows\ServiceProfiles\LocalService\AppData\Local\Temp' -Filter 'EqualizerAPO*.log' " +
                   "-ErrorAction SilentlyContinue | ForEach-Object { '--- ' + `$_.FullName; Get-Content `$_.FullName -Tail 60 }")
        Get-WinEvent -FilterHashtable @{ LogName = 'Application'; StartTime = (Get-Date).AddMinutes(-15) } -ErrorAction SilentlyContinue |
            Where-Object { $_.ProviderName -in 'Application Error', 'Windows Error Reporting', 'Application Hang' } |
            Select-Object -First 5 | ForEach-Object { "event $($_.TimeCreated) $($_.ProviderName): $($_.Message)" }
        '=== retake after an audio engine restart'
        Restart-Audio
        "audiodg non-Windows modules: $((AudiodgModules) -join ', ')"
        $retake = Loopback "$work\$file" $amp
        "RETAKE exit $($retake.rc)"
    }
    exit $rc
}

'inrepo_register' {
    New-Item -ItemType Directory -Force C:\driver | Out-Null
    Copy-Item "$src\..\Equalizer.dll" C:\driver\Equalizer.dll -Force
    $p = Start-Process C:\Windows\System32\regsvr32.exe -ArgumentList '/s', 'C:\driver\Equalizer.dll' -Wait -PassThru
    "regsvr32 exit $($p.ExitCode)"
    if ($p.ExitCode) { exit $p.ExitCode }
    $com = (Get-ItemProperty "Registry::HKEY_CLASSES_ROOT\CLSID\$clsid\InprocServer32" -ErrorAction SilentlyContinue).'(default)'
    $apo = Get-ItemProperty "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid" -ErrorAction SilentlyContinue
    "COM InprocServer32: $com"
    "APO catalog: " + ($(if ($apo) { $apo | Format-List | Out-String } else { 'MISSING' }))
    if (-not $com -or -not $apo) { exit 1 }
}

'inrepo' {
    # Exit 0 when the measured response is the compiled-in curve applied
    # exactly once. For sfx_mfx that is not the expected outcome (see
    # set_fx.ps1); the log says which expectation matched instead.
    # <layout>_dpadg0 / _dpadg1 run <layout> with DisableProtectedAudioDG
    # forced to 0 / 1 (the unsigned-APO hypothesis, F5), then put it back.
    $layout, $dpadg = $Variant, $null
    if ($Variant -match '^(.+)_dpadg([01])$') { $layout, $dpadg = $Matches[1], [int]$Matches[2] }
    $dpadgBefore = Get-Dpadg
    $ep = Endpoint
    try {
        if ($null -ne $dpadg) { Set-Dpadg $dpadg }
        "DisableProtectedAudioDG: before=$(if ($null -eq $dpadgBefore) { 'absent' } else { $dpadgBefore }) now=$(Get-Dpadg)"
        As-System "& '$here\set_fx.ps1' -Endpoint '$ep' -Variant $layout"
        Restart-Audio
        $mods = AudiodgModules
        "audiodg non-Windows modules: $($mods -join ', ')"
        $loaded = [bool]($mods -match 'Equalizer\.dll')
        "Equalizer.dll loaded in audiodg: $loaded"
        $res = [ordered]@{}
        foreach ($e in @(@('flat', ''), @('once', "$work\inrepo_default.txt"), @('twice', "$work\inrepo_twice.txt"))) {
            "=== expect $($e[0])"
            $res[$e[0]] = (Loopback $e[1]).rc
        }
        # loopback.py exits 2 when it got no trustworthy take: that expectation
        # was never tested, which is not the same as "did not match".
        $matched = @($res.Keys | Where-Object { $res[$_] -eq 0 })
        $untested = @($res.Keys | Where-Object { $res[$_] -eq 2 })
        "RESULT variant=$Variant loaded=$loaded matched=$(if ($matched) { $matched -join ',' } else { 'none' })" +
            $(if ($untested) { " untested=$($untested -join ',')" } else { '' })
        $code = if ($res['once'] -eq 0) { 0 } elseif ($untested) { 2 } else { 1 }
    } finally {
        # Exit 3 if the VM is not back as it was: run_tests.py then skips the
        # remaining variants instead of measuring them on a modified endpoint.
        try {
            As-System "& '$here\set_fx.ps1' -Endpoint '$ep' -Variant restore"
            if ($null -ne $dpadg) { Set-Dpadg $dpadgBefore }
            Restart-Audio
        } catch {
            "RESTORE FAILED: $_"
            exit 3
        }
    }
    exit $code
}

'inrepo_preset' {
    # [L4.5] The in-repo APO's preset file, live: one layout (sfx), then
    #   default   no file: the compiled-in curve, as 'inrepo' measures it
    #   perch     perch_preset.json (per-speaker parametric + channel gains,
    #             eqapo --preset) copied in while audio runs: no restart,
    #             the watcher has to pick it up
    #   fir       curve_preset.json (an EQ project's curve layer: a 4096-tap
    #             FIR designed at the endpoint's mix rate, layers --preset),
    #             likewise
    #   wrongrate the same curve's FIR designed at another rate, then audio
    #             restarted so the APO locks again: it must refuse the file
    #             and play the compiled-in curve (taps carry no rate; at the
    #             wrong one the curve lands on the wrong frequencies)
    #   removed   the file deleted: the compiled-in curve again
    # each judged by loopback.py against the Equalizer APO config CurveGen
    # wrote for the same correction. Exit 0 only if all five match.
    #
    # The APO reads the file again whenever the engine locks it, which it may
    # do for any new stream, so a refused file is judged after a fresh lock:
    # between locks the curve playing stays, and at a lock the default does.
    $ep = Endpoint
    $dir = Join-Path $env:ProgramData 'SystemEqualizer'
    $preset = Join-Path $dir 'apo_preset.json'
    $hadDir = Test-Path $dir
    if (Test-Path $preset) { throw "$preset already exists; this step will not overwrite it" }
    try {
        As-System "& '$here\set_fx.ps1' -Endpoint '$ep' -Variant sfx"
        Restart-Audio
        $mods = AudiodgModules
        "Equalizer.dll loaded in audiodg: $([bool]($mods -match 'Equalizer\.dll'))"
        New-Item -ItemType Directory -Force $dir | Out-Null
        # The FIR at the rate the APO will run at, and once at another one.
        $spk = Speaker
        $rate = [int](& $py -c "import sys; sys.path.insert(0, sys.argv[1]); import loopback; print(loopback.mix_rate(sys.argv[2]) or 0)" $tools $spk)
        if (-not $rate) { throw "could not read the mix rate of '$spk'" }
        $other = if ($rate -eq 48000) { 44100 } else { 48000 }
        "Mix rate $rate Hz; wrong-rate FIR at $other Hz"
        foreach ($r in @(@($rate, 'curve'), @($other, 'curve_wrong'))) {
            Remove-Item "$work\$($r[1])_project.json" -ErrorAction SilentlyContinue
            Native $curvegen @('import', '--input', "$work\curve_in.txt", '--project', "$work\$($r[1])_project.json",
                '--sample-rate', "$($r[0])")
            Native $curvegen @('layers', '--project', "$work\$($r[1])_project.json", '--eqapo', "$work\$($r[1]).txt",
                '--preset', "$work\$($r[1])_preset.json")
        }
        $res = [ordered]@{}
        "=== default (no preset file)"
        $res['default'] = (Loopback "$work\inrepo_default.txt").rc
        foreach ($e in @(@('perch', 'perch_preset.json', 'perch.txt'), @('fir', 'curve_preset.json', 'curve.txt'))) {
            "=== $($e[0]): $($e[1]) copied in, expect $($e[2])"
            # Through a sibling and a rename, as a careful writer does.
            Copy-Item "$work\$($e[1])" "$preset.part" -Force
            Move-Item "$preset.part" $preset -Force
            Start-Sleep 2      # the watcher polls every 250 ms
            $res[$e[0]] = (Loopback "$work\$($e[2])").rc
        }
        "=== wrongrate: curve_wrong_preset.json ($other Hz FIR) copied in, audio restarted, expect inrepo_default.txt"
        Copy-Item "$work\curve_wrong_preset.json" "$preset.part" -Force
        Move-Item "$preset.part" $preset -Force
        Restart-Audio
        $res['wrongrate'] = (Loopback "$work\inrepo_default.txt").rc
        "=== removed (preset file deleted)"
        Remove-Item $preset -Force
        Start-Sleep 2
        $res['removed'] = (Loopback "$work\inrepo_default.txt").rc
        $failed = @($res.Keys | Where-Object { $res[$_] -ne 0 })
        $untested = @($res.Keys | Where-Object { $res[$_] -eq 2 })
        "RESULT " + (($res.Keys | ForEach-Object { "$_=$(if ($res[$_] -eq 0) { 'PASS' } elseif ($res[$_] -eq 2) { 'UNTESTED' } else { 'FAIL' })" }) -join ' ')
        $code = if (-not $failed) { 0 } elseif ($untested.Count -eq $failed.Count) { 2 } else { 1 }
    } finally {
        try {
            Remove-Item $preset, "$preset.part" -Force -ErrorAction SilentlyContinue
            if (-not $hadDir) { Remove-Item $dir -Force -ErrorAction SilentlyContinue }
            As-System "& '$here\set_fx.ps1' -Endpoint '$ep' -Variant restore"
            Restart-Audio
        } catch {
            "RESTORE FAILED: $_"
            exit 3
        }
    }
    exit $code
}

default { throw "unknown step '$Step'" }
}
