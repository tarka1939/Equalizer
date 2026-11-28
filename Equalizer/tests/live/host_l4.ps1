<#
.SYNOPSIS
  LIVE_TEST_PLAN.md L4 on this PC: does the project's own APO, Equalizer.dll,
  process live audio inside the Windows audio engine on the iBasso DC04U?

  It is measured digitally, by WASAPI loopback: a copy of what the engine
  hands the device, taken after every APO. Nothing has to be audible, and the
  volume or mute setting does not matter. Keep nothing plugged into the
  DC04U's jack anyway.

.HOW TO RUN
  1. Dry run. It only reads and checks, needs no admin, and prints what a real
     run would change:

       powershell -NoProfile -ExecutionPolicy Bypass -File "<repo>\Equalizer\tests\live\host_l4.ps1" -DryRun

  2. Real run, elevated. Windows shows a UAC prompt; then the script shows its
     plan and waits for you to type YES:

       Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File "<repo>\Equalizer\tests\live\host_l4.ps1"'

  -ExecutionPolicy Bypass applies to that one powershell process only. It does
  not change the machine's execution policy.

.WHAT A REAL RUN CHANGES (all undone at the end by host_l4_restore.ps1)
  A. Creates C:\Program Files\SystemEqualizerTest\, copies Equalizer.dll into
     it and registers it with regsvr32, which adds two registry keys named
     after our CLSID {8E259F55-B32B-4FB8-8995-5965798B2C08}:
       HKCR\CLSID\{8E259F55-...}                                  (COM class)
       HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\{8E259F55-...}
                                                                  (APO catalog)
  B. In the DC04U's FxProperties key, changes ONE value,
       {d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5   (the stream-effect slot)
     from Equalizer APO's pre-mix CLSID to ours. Equalizer APO's post-mix slot
     (,7) is left alone. Every value of the key is saved before the change.
  C. Restarts the Windows Audio service twice, once to load our APO and once
     after the undo. Sound in every app stops for a few seconds each time.

.WHAT IT NEVER TOUCHES
  DisableProtectedAudioDG (read only), Equalizer APO's files and config.txt,
  any other audio device, any other COM class, the volume and mute settings.
  Nothing is downloaded.

.RESULT
  Written to <repo>\Equalizer\tests\live\results\host-l4-<time>\ (git-ignored):
  transcript.txt (everything the window showed), summary.txt, one log per
  measurement, the FxProperties backup and state.clixml.
    Three checks against competing expectations; exactly one can match.
    02-once   exit 0  -> our APO runs and applies its built-in curve exactly
                         once: the L4 pass.
    03-flat   control: exit 1 on a passing run. exit 0 = it did not load, or
                         loaded and did not process.
    04-twice  control: exit 1 on a passing run. exit 0 = it ran twice.
  The window ends with one VERDICT line (green = pass) that reads all three.
  01-before and 05-after-restore must both be flat (exit 0).
#>

# -DryRun: do the read-only checks, print the plan, change nothing.
param([switch] $DryRun)

# Stop at the first error instead of carrying on. The finally block at the
# end still runs, so an error after a change is followed by the undo.
$ErrorActionPreference = 'Stop'

# Module search path. Started from PowerShell 7 with "Start-Process -Verb
# RunAs", this Windows PowerShell 5.1 process inherits PowerShell 7's
# PSModulePath. It then loads PowerShell 7's Microsoft.PowerShell.Utility
# module, which under 5.1 has no Get-FileHash, so the first hash check fails.
# That is what closed the first real run on 2026-11-28 before it changed
# anything. Use the machine-wide default instead. It also keeps an elevated
# script from loading modules out of folders a normal user can write to, such
# as Documents\PowerShell\Modules. PowerShell 7 itself ('Core') finds its own
# modules anyway, so this applies to 5.1 ('Desktop') only.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
}

# Catch-all for anything unexpected outside the try/catch further down, which
# in practice means the pre-flight checks. Instead of the window closing at
# once, print the error and where it happened, then wait for Enter.
# [Console] is used rather than Write-Host and Read-Host, because those come
# from a module, and a module that failed to load may be the error.
trap {
    [Console]::ForegroundColor = 'Red'
    [Console]::WriteLine("UNEXPECTED ERROR: $_")
    [Console]::WriteLine($_.InvocationInfo.PositionMessage)
    [Console]::ResetColor()
    [Console]::WriteLine('If this happened during the pre-flight checks, nothing was changed.')
    if (-not $DryRun) { [Console]::Write('Press Enter to close'); [void][Console]::ReadLine() }
    exit 1
}

# ----------------------------------------------------------------- settings --
# This script sits in <repo>\Equalizer\tests\live\, so the repo is three up.
$repo    = (Resolve-Path "$PSScriptRoot\..\..\..").Path
# CurveGen's Python environment; it has numpy and soundcard, which the
# measurement needs.
$py      = "$repo\.venv\Scripts\python.exe"
# The measurement tool's folder (loopback.py).
$tools   = "$repo\CurveGen\tools"
# The helper that writes the DC04U's FxProperties key. That key denies writes
# even to administrators. set_fx.ps1 opens it with the backup/restore
# privileges instead of taking ownership or changing its permissions, and
# saves every value before its first change. Read its header for the details.
$setfx   = "$repo\vm\windows\set_fx.ps1"
# The undo, run at the end of every run. It can also be run by hand.
$restore = "$PSScriptRoot\host_l4_restore.ps1"
# The APO as built by Visual Studio (Equalizer.vcxproj, Release|x64).
$srcDll  = "$repo\Equalizer\x64\Release\Equalizer.dll"
# Where the DLL is copied for the test. audiodg.exe has to be able to read the
# DLL, and anything under Program Files is readable by it.
$dir     = 'C:\Program Files\SystemEqualizerTest'
$dll     = "$dir\Equalizer.dll"
# Our APO's COM class ID, from Equalizer/Equalizer.h.
$clsid   = '{8E259F55-B32B-4FB8-8995-5965798B2C08}'
# Equalizer APO's pre-mix APO. The DC04U's ,5 slot holds it now; the
# pre-flight checks insist on that before changing anything.
$eqapoPre = '{EACD2258-FCAC-4FF4-B36D-419E924A6D79}'
# The registry value name of the stream-effect slot (PKEY_FX_StreamEffectClsid).
$P5      = '{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5'

# SHA-256 of every file this script runs or installs, pinned when it was
# written, so that a file changed since then is not run with administrator
# rights. Equalizer.dll is the Release|x64 build of commit 95bf953 (rebuilt on
# 2026-11-28). After a rebuild or an edit, the hashes stop matching and the
# pre-flight checks stop the run. Update them only after you have reviewed
# the change.
$pinned = [ordered]@{
    $srcDll              = '09898C8485F737AF56377D623E9D1D36145C374DB00CF0C384AD8565EB3666FB'
    $setfx               = 'FCDABF035A2A6AEBDA01800F5B584865459BABB3CC239B9B35ED2B9EED3DF48B'
    "$tools\loopback.py" = 'C60CD00DF6E57BF3B977B6D190A47DEAB8DA998EEE8B2AF1252EDAD3300CE63D'
    $restore             = '362C16AB078966A0A2B2007BC8787CE59F574FF4930543B225D858DF7707942B'
}

# ------------------------------------------------------------------ helpers --
# Append the piped lines to a text file as ASCII and pass them on. Not
# Tee-Object -Append, which in Windows PowerShell 5.1 writes UTF-16, so one
# summary.txt ended up half ASCII, half UTF-16 (the 2026-11-28 run).
function Log([string] $path) { process { Add-Content -Encoding ascii -LiteralPath $path -Value $_; $_ } }
# Measure the DC04U once. loopback.py plays a quiet sine sweep (-26 dBFS;
# -40 dBFS for the flat checks), records the engine's loopback of it, and
# compares the response with $expect: an Equalizer APO-style list of filters,
# or flat when $expect is empty.
# Its exit code: 0 = matches within 0.25 dB, 1 = does not match, 2 = no clean
# recording in 8 tries. The output goes to the window and to <name>.log.
function Loopback([string] $name, [string] $expect, [double] $amp = 0.05) {
    # Python writes warnings to stderr; do not let them stop the script.
    $ErrorActionPreference = 'Continue'
    $argv = @('-u', 'loopback.py', '--device', 'DC04U', '--amp', $amp)
    if ($expect) { $argv += @('--expect', $expect) }
    Push-Location $tools
    try { & $py @argv 2>&1 | ForEach-Object { "$_" } | Tee-Object "$out\$name.log" | Write-Host; $rc = $LASTEXITCODE }
    finally { Pop-Location }
    "RESULT $name exit $rc" | Log "$out\summary.txt" | Write-Host
    return $rc
}

# After the audio service restarts, endpoints take a few seconds to come back.
# Wait, up to 90 s, until loopback.py lists the DC04U again.
function Wait-Endpoint {
    $ErrorActionPreference = 'Continue'
    $deadline = (Get-Date).AddSeconds(90)
    while ($true) {
        Push-Location $tools
        $l = (& $py loopback.py --list 2>$null) -join "`n"
        Pop-Location
        if ($l -match 'DC04U') { return }
        if ((Get-Date) -gt $deadline) { throw 'DC04U did not come back after the audio restart' }
        Start-Sleep 2
    }
}

# Is our DLL loaded in audiodg.exe right now? Lists the modules of the
# process, read only.
function Audiodg-Has-Dll {
    try {
        $m = @((Get-Process audiodg -ErrorAction Stop).Modules | Where-Object { $_.FileName -like '*SystemEqualizerTest*' })
        return ($m.Count -gt 0)
    } catch { return "unknown ($_)" }
}

# A pre-flight check failed: say why and stop. Nothing has been changed when
# this runs. The pause keeps the elevated window open long enough to read it.
function Fail([string] $why) {
    Write-Host "PRE-FLIGHT FAILED: $why" -ForegroundColor Red
    Write-Host 'Nothing was changed.'
    if (-not $DryRun) { Read-Host 'Press Enter to close' }
    exit 1
}

# --------------------------------------------------------------- pre-flight --
# Everything in this section only reads. Any failure stops the script before
# the first change.
Write-Host '=== pre-flight checks (read-only)'

# 1. Administrator rights; a dry run does without them.
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin -and -not $DryRun) { Fail 'not running as administrator (use the Start-Process ... -Verb RunAs command)' }

# 2. Every file the run will execute or install is the one pinned above.
foreach ($f in $pinned.Keys) {
    if (-not (Test-Path $f)) { Fail "missing $f" }
    $h = (Get-FileHash $f -Algorithm SHA256).Hash
    if ($h -ne $pinned[$f]) { Fail "$f has SHA-256 $h, expected $($pinned[$f])" }
    Write-Host "  hash ok: $f"
}
if (-not (Test-Path $py)) { Fail "missing $py" }

# 3. Exactly one active playback device called DC04U. Windows gives the DC04U
#    a new endpoint ID now and then, so it is found by name, not by ID.
#    DeviceState 1 = active. The name is PKEY_DeviceInterface_FriendlyName.
$fn   = '{b3f8fa53-0004-438e-9003-51a46e139bfc},6'
$base = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
$eps  = @(Get-ChildItem $base | Where-Object {
    (Get-ItemProperty $_.PSPath).DeviceState -eq 1 -and
    (Get-ItemProperty "$($_.PSPath)\Properties" -ErrorAction SilentlyContinue).$fn -eq 'DC04U' })
if ($eps.Count -ne 1) { Fail "expected exactly one active DC04U endpoint, found $($eps.Count) (is it plugged in?)" }
$ep  = $eps[0].PSChildName
$sub = "SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\$ep\FxProperties"

# 4. The slot this run changes holds what it was written for: Equalizer APO's
#    pre-mix. Anything else means the machine is not in the expected state, so
#    nothing is overwritten.
$v5  = (Get-ItemProperty "HKLM:\$sub").$P5
Write-Host "  DC04U endpoint: $ep"
Write-Host "  its ,5 slot now: $v5"
if ($v5 -ne $eqapoPre) { Fail "the DC04U's ,5 slot holds '$v5', not Equalizer APO's pre-mix $eqapoPre" }

# 5. Nothing of ours is installed yet. The undo removes our CLSID's keys and
#    the test folder, so they must not exist before the run; otherwise the
#    undo could delete something this run did not create.
if (Test-Path "Registry::HKEY_CLASSES_ROOT\CLSID\$clsid") { Fail "$clsid is already registered as a COM class" }
if (Test-Path "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid") { Fail "$clsid is already in the APO catalog" }
if (Test-Path $dir) { Fail "$dir already exists" }

# 6. Record DisableProtectedAudioDG for the report. It is only read.
$dpadg = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio' -ErrorAction SilentlyContinue).DisableProtectedAudioDG
Write-Host "  DisableProtectedAudioDG: $dpadg (read only, never written)"
Write-Host '  pre-flight: all checks passed'

# ------------------------------------------------------- plan + confirmation --
Write-Host @"

=== plan
  1. measure the DC04U as it is now (expect flat)
  2. copy Equalizer.dll to $dir and run regsvr32 on it
  3. save the DC04U's FxProperties, then set
       $P5
     from $v5 to $clsid
  4. restart Windows Audio; measure: curve once / flat / curve twice
  5. UNDO: restore FxProperties from the backup, restart Windows Audio,
     regsvr32 /u, delete $dir, verify, measure again (expect flat)
"@
if ($DryRun) { Write-Host "`nDry run: stopping here. Nothing was changed."; exit 0 }

# Exactly YES, upper case (-cne is the case-sensitive comparison).
$answer = Read-Host "`nType YES to make these changes (anything else cancels)"
if ($answer -cne 'YES') { Write-Host 'Cancelled. Nothing was changed.'; Read-Host 'Press Enter to close'; exit 0 }

# --------------------------------------------------------------- run setup --
# The results folder, named after the start time.
$out = "$PSScriptRoot\results\host-l4-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
New-Item -ItemType Directory -Force $out | Out-Null
# Copy everything the window shows into transcript.txt.
Start-Transcript "$out\transcript.txt" | Out-Null
# The services running now.
$running = @(Get-Service | Where-Object Status -eq 'Running' | ForEach-Object Name)
# Of those, the ones that depend on Windows Audio: the only ones the audio
# restart stops, so the only ones started again afterwards.
$audioDeps = @((Get-Service audiosrv).DependentServices | Where-Object Status -eq 'Running' | ForEach-Object Name)
"services that depend on Windows Audio and are running: $(if ($audioDeps) { $audioDeps -join ', ' } else { 'none' })"
# Write what the undo needs before the first change. If this window dies
# mid-run, host_l4_restore.ps1 can still finish the job from this file.
[pscustomobject]@{ Endpoint = $ep; Running = $audioDeps } | Export-Clixml "$out\state.clixml"
"endpoint $ep; DisableProtectedAudioDG $dpadg; dll sha256 $($pinned[$srcDll])" | Set-Content "$out\summary.txt"

# The curve compiled into the APO (Equalizer/BandEqualizer.cpp: six peaking
# filters, Q 1, no preamp), written in Equalizer APO syntax because that is
# what loopback.py --expect reads. inrepo_twice.txt is the same curve applied
# twice, which is what two instances of the APO would do.
$curve = @('Filter: ON PK Fc 31.25 Hz Gain 5 dB Q 1', 'Filter: ON PK Fc 62.5 Hz Gain 3 dB Q 1',
    'Filter: ON PK Fc 125 Hz Gain 2 dB Q 1', 'Filter: ON PK Fc 4000 Hz Gain 2 dB Q 1',
    'Filter: ON PK Fc 8000 Hz Gain 3 dB Q 1', 'Filter: ON PK Fc 16000 Hz Gain 5 dB Q 1')
(@('Preamp: 0 dB') + $curve) | Set-Content -Encoding ascii "$out\inrepo_default.txt"
(@('Preamp: 0 dB') + $curve + $curve) | Set-Content -Encoding ascii "$out\inrepo_twice.txt"

$verdict = $null   # set after the measurements; printed last
try {
    # ---------------------------------------------------- 1. baseline -----
    # Before any change the DC04U must measure flat; Equalizer APO is on it
    # with a config.txt whose lines are all commented out.
    [void](Loopback '01-before' '' 0.01)

    # ----------------------------------------------- 2. copy + register (A) --
    New-Item -ItemType Directory $dir | Out-Null
    Copy-Item $srcDll $dll
    # Check that the copy is still the pinned build.
    if ((Get-FileHash $dll).Hash -ne $pinned[$srcDll]) { throw 'copied DLL hash differs' }
    # regsvr32 calls the DLL's DllRegisterServer, which writes the two keys
    # listed in the header. /s = no message box.
    $p = Start-Process "$env:windir\System32\regsvr32.exe" -ArgumentList '/s', "`"$dll`"" -Wait -PassThru
    "regsvr32 exit $($p.ExitCode)"
    if ($p.ExitCode) { throw "regsvr32 failed with $($p.ExitCode)" }
    # Show the keys it wrote, so the transcript records them.
    "COM InprocServer32: $((Get-ItemProperty "Registry::HKEY_CLASSES_ROOT\CLSID\$clsid\InprocServer32").'(default)')"
    "APO catalog entry: $(Test-Path "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid")"

    # ------------------------------------- 3. point the DC04U at it (B) -----
    # -Variant sfx sets only the ,5 value. On its first call set_fx.ps1 saves
    # every value of the key to the backup file before writing anything.
    & $setfx -Endpoint $ep -Variant sfx -Backup "$out\fxproperties-backup.clixml"
    if (-not (Test-Path "$out\fxproperties-backup.clixml")) { throw 'set_fx.ps1 wrote no backup' }

    # ------------------------------------ 4. restart audio (C) + measure ---
    # audiodg.exe reads an endpoint's APO list only when it starts, so the
    # service has to restart for the change to take effect.
    Write-Host '--- restarting Windows Audio'
    Restart-Service audiosrv -Force
    Start-Sleep 3
    # Start again the services the restart stopped. Restart-Service -Force
    # stops the services that depend on audiosrv without starting them again.
    # Only those are considered: other services (Group Policy Client,
    # AppX Deployment, ...) start and stop on their own, and the first host
    # run wrongly tried to start one of them.
    Get-Service $audioDeps -ErrorAction SilentlyContinue | Where-Object Status -ne 'Running' |
        ForEach-Object { $svc = $_.Name; Write-Host "starting $svc again"; try { Start-Service $svc } catch { Write-Host "  could not start ${svc}: $_" } }
    Wait-Endpoint

    # Compare the output with all three expectations; the one that passes
    # says what happened (see .RESULT in the header).
    # Exactly one of these three can match. 03 and 04 are controls: on a
    # passing run they FAIL (loopback.py exit 1). That proves the measurement
    # can tell "curve once" from "not processed" and from "applied twice".
    Write-Host '--- 02: is the curve applied once? (the L4 test)'
    $rcOnce  = Loopback '02-once'  "$out\inrepo_default.txt"
    $loaded  = Audiodg-Has-Dll
    "Equalizer.dll loaded in audiodg: $loaded" | Log "$out\summary.txt"
    Write-Host '--- 03: control, is the audio unprocessed? (should FAIL)'
    $rcFlat  = Loopback '03-flat'  ''
    Write-Host '--- 04: control, is the curve applied twice? (should FAIL)'
    $rcTwice = Loopback '04-twice' "$out\inrepo_twice.txt"

    # One verdict from the three exit codes (0 = matches, 1 = does not,
    # 2 = no clean recording, so that expectation was not tested).
    $verdict =
        if ($rcOnce -eq 0 -and $rcFlat -eq 1 -and $rcTwice -eq 1) { 'L4 PASS: our APO runs in audiodg and applies its curve exactly once (03/04 failing is correct)' }
        elseif ($rcFlat -eq 0) { 'L4 FAIL: output is unprocessed - the APO did not load, or loaded and did nothing' }
        elseif ($rcTwice -eq 0) { 'L4 FAIL: the curve is applied twice - two instances of the APO are running' }
        elseif (2 -in @($rcOnce, $rcFlat, $rcTwice)) { 'L4 INCONCLUSIVE: a measurement had no clean recording; run again' }
        else { 'L4 FAIL: the output matches none of the three expectations' }
    "VERDICT $verdict" | Log "$out\summary.txt" | Out-Null
} catch {
    # A failure after a change: record it. The finally block below undoes
    # everything anyway.
    "ERROR: $_" | Log "$out\summary.txt" | Write-Host -ForegroundColor Red
} finally {
    # ------------------------------------------------------------ 5. undo --
    # Runs after success, after an error and after Ctrl+C. It does not run if
    # the window is closed or the PC goes down; then run host_l4_restore.ps1
    # by hand (its header has the command).
    Write-Host '=== putting everything back'
    try {
        & $restore -Results $out -Running $audioDeps
        # The DC04U must measure flat again, as it did before the change.
        Wait-Endpoint
        [void](Loopback '05-after-restore' '' 0.01)
    } catch {
        "RESTORE FAILED: $_ -- run host_l4_restore.ps1 -Results `"$out`" elevated" |
            Log "$out\summary.txt" | Write-Host -ForegroundColor Red
    }
    Stop-Transcript | Out-Null
    Write-Host "`n=== summary"; Get-Content "$out\summary.txt" | Write-Host
    # The verdict last and in colour, so it is the one line to read.
    if ($verdict) {
        $colour = if ($verdict -like 'L4 PASS*') { 'Green' } elseif ($verdict -like '*INCONCLUSIVE*') { 'Yellow' } else { 'Red' }
        Write-Host "`n$verdict" -ForegroundColor $colour
    }
    Write-Host "`nResults: $out"
    Read-Host 'Press Enter to close'
}
