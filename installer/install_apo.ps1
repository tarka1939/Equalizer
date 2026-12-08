<#
.SYNOPSIS
  Install the project's own APO (Equalizer.dll) on one playback device, for
  everyday use: it stays installed across reboots and processes everything
  that device plays, until uninstall_apo.ps1 takes it out again.

  Unlike Equalizer\tests\live\host_l4.ps1 (one measured test that undoes
  itself at the end), this leaves the APO in place. Every value it changes is
  saved first, under %ProgramData%\SystemEqualizer\install\, and
  uninstall_apo.ps1 writes them back.

.HOW TO RUN
  1. See the devices and what a run would change. Read-only, no admin:

       powershell -NoProfile -ExecutionPolicy Bypass -File "<repo>\installer\install_apo.ps1" -List
       powershell -NoProfile -ExecutionPolicy Bypass -File "<repo>\installer\install_apo.ps1" -Device "Speakers" -DryRun

  2. Install, elevated. It shows its plan and waits for you to type YES:

       Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File "<repo>\installer\install_apo.ps1" -Device "Speakers"'

  Run it again with another -Device to add a second device; the DLL is
  registered only once. The curve then comes from
  %ProgramData%\SystemEqualizer\apo_preset.json: the GUI's EQ tab writes it
  ("Apply to Windows APO"), or eq-curvegen layers --preset. With no file the
  APO plays its built-in default curve.

.WHAT IT CHANGES
  A. Copies Equalizer.dll to C:\Program Files\SystemEqualizer\ (a folder only
     administrators can write, so nobody else can swap the code audiodg.exe
     loads) and registers it with regsvr32: the COM class and the APO catalog
     entry, both named after our CLSID {8E259F55-B32B-4FB8-8995-5965798B2C08}.
  B. In the chosen device's FxProperties key, sets the stream-effect slot
       {d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5
     to our CLSID. Whatever was there (a vendor effect, Equalizer APO's
     pre-mix APO) is off until uninstall. Only this one slot: putting the APO
     in the mode slot (,6) as well applies the curve twice (measured as
     variant sfx_mfx, TEST_RESULTS.md). Every value of the key is saved first
     (vm\windows\set_fx.ps1).
  C. Creates %ProgramData%\SystemEqualizer\ and lets local users modify it,
     so the GUI can write apo_preset.json without admin rights.
  D. Only with -AllowUnprotectedAudioDG, and only if it is not already 1:
     sets HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\
     DisableProtectedAudioDG to 1. Windows loads an unsigned APO only then;
     Equalizer APO's installer sets the same value. It lowers a protection
     of the audio engine for every APO, which is why it is a separate
     switch. The old value is saved and put back by uninstall_apo.ps1.
  E. Restarts the Windows Audio service. Sound stops for a few seconds.

.WHAT IT NEVER TOUCHES
  Other devices, other COM classes, Equalizer APO's files and config.txt,
  volume and mute. Nothing is downloaded.
#>
param(
    # The playback device, by its name as Windows shows it. An exact name
    # wins; otherwise a part of the name that matches exactly one device.
    [string] $Device,
    # List the active playback devices and what their stream-effect slot
    # holds, then stop.
    [switch] $List,
    # Do the read-only checks and print the plan; change nothing.
    [switch] $DryRun,
    # Allow step D (see the header).
    [switch] $AllowUnprotectedAudioDG,
    # The DLL to install. Default: dist\apo\Equalizer.dll (build.ps1), else
    # Equalizer\x64\Release\Equalizer.dll (Visual Studio).
    [string] $Dll
)
$ErrorActionPreference = 'Stop'
# Started elevated from PowerShell 7, Windows PowerShell 5.1 inherits a module
# path it cannot use (host_l4.ps1 has the story); use the machine's own.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
}

$repo    = (Resolve-Path "$PSScriptRoot\..").Path
$setfx   = "$repo\vm\windows\set_fx.ps1"
$clsid   = '{8E259F55-B32B-4FB8-8995-5965798B2C08}'
$dir     = Join-Path $env:ProgramFiles 'SystemEqualizer'
$target  = Join-Path $dir 'Equalizer.dll'
$data    = Join-Path $env:ProgramData 'SystemEqualizer'
$state   = Join-Path $data 'install'
$P5      = '{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5'
$fn      = '{b3f8fa53-0004-438e-9003-51a46e139bfc},6'   # PKEY_DeviceInterface_FriendlyName
$devname = '{a45c254e-df1c-4efd-8020-67d146a850e0},2'   # PKEY_Device_FriendlyName ("Speakers (...)")
$render  = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
$audioKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio'

function Fail([string] $why) {
    Write-Host "STOPPED: $why" -ForegroundColor Red
    Write-Host 'Nothing was changed.'
    exit 1
}

# Every active playback device: endpoint ID, the name Windows shows
# ("Speakers (DC04U)") and what its stream-effect slot holds.
function Get-Endpoints {
    foreach ($k in Get-ChildItem $render) {
        if ((Get-ItemProperty $k.PSPath).DeviceState -ne 1) { continue }
        $p = Get-ItemProperty "$($k.PSPath)\Properties" -ErrorAction SilentlyContinue
        $fx = Get-ItemProperty "$($k.PSPath)\FxProperties" -ErrorAction SilentlyContinue
        $name = if ($p.$devname -and $p.$fn) { "$($p.$devname) ($($p.$fn))" } elseif ($p.$fn) { $p.$fn } else { $k.PSChildName }
        [pscustomobject]@{ Id = $k.PSChildName; Name = $name; Slot5 = $fx.$P5 }
    }
}

$eps = @(Get-Endpoints)
if ($List -or -not $Device) {
    Write-Host 'Active playback devices (name | stream-effect slot ,5):'
    foreach ($e in $eps) { Write-Host ("  {0} | {1}" -f $e.Name, $(if ($e.Slot5) { $e.Slot5 } else { '(empty)' })) }
    if (-not $List) { Write-Host "`nGive one with -Device `"<name>`"." }
    exit 0
}

# ---------------------------------------------------------------- pre-flight --
Write-Host '=== pre-flight checks (read-only)'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin -and -not $DryRun) { Fail 'run it elevated (see HOW TO RUN in the header), or with -DryRun' }
if (-not (Test-Path $setfx)) { Fail "missing $setfx" }

if (-not $Dll) {
    $Dll = @("$repo\dist\apo\Equalizer.dll", "$repo\Equalizer\x64\Release\Equalizer.dll") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Dll -or -not (Test-Path $Dll)) { Fail 'no Equalizer.dll: run build.ps1 first, or give -Dll' }
$Dll = (Resolve-Path $Dll).Path
Write-Host "  DLL: $Dll"

# The device: exact name first, else a unique part of a name.
$hit = @($eps | Where-Object { $_.Name -eq $Device -or ($_.Name -split ' \(|\)' -contains $Device) })
if (-not $hit) { $hit = @($eps | Where-Object { $_.Name -like "*$Device*" }) }
if ($hit.Count -eq 0) { Fail "no active playback device matches '$Device' (see -List)" }
if ($hit.Count -gt 1) { Fail "'$Device' matches $($hit.Count) devices: $(($hit.Name) -join '; ')" }
$ep = $hit[0]
Write-Host "  device: $($ep.Name)"
Write-Host "  endpoint: $($ep.Id)"
Write-Host "  stream-effect slot ,5 now: $(if ($ep.Slot5) { $ep.Slot5 } else { '(empty)' })"

$backup = Join-Path $state "fxproperties-$($ep.Id).clixml"
if ($ep.Slot5 -eq $clsid) { Fail 'the APO is already installed on this device' }
if (Test-Path $backup) { Fail "$backup exists: run uninstall_apo.ps1 first" }

# Already registered from somewhere else (host_l4.ps1's test folder, a
# hand-run regsvr32)? Then this is not ours to overwrite.
$inproc = (Get-ItemProperty "Registry::HKEY_CLASSES_ROOT\CLSID\$clsid\InprocServer32" -ErrorAction SilentlyContinue).'(default)'
$registered = [bool]$inproc
if ($registered -and $inproc -ne $target) { Fail "$clsid is registered from $inproc, not ${target}: undo that first" }

$dpadg = (Get-ItemProperty $audioKey -ErrorAction SilentlyContinue).DisableProtectedAudioDG
Write-Host "  DisableProtectedAudioDG: $(if ($null -eq $dpadg) { '(not set)' } else { $dpadg })"
$needDpadg = ($dpadg -ne 1)
if ($needDpadg -and -not $AllowUnprotectedAudioDG) {
    Fail ("Windows will not load an unsigned APO while audiodg is protected. Run again with " +
          "-AllowUnprotectedAudioDG to set DisableProtectedAudioDG = 1 (step D in the header; undone by uninstall_apo.ps1).")
}
Write-Host '  pre-flight: all checks passed'

# ------------------------------------------------------ plan + confirmation --
$steps = @()
if (-not $registered) { $steps += "copy the DLL to $dir and register it (regsvr32)" }
else { $steps += "the DLL is already registered from ${target}: leave it" }
$steps += "create $data and let local users modify it (the GUI writes apo_preset.json there)"
if ($needDpadg) { $steps += "set DisableProtectedAudioDG from $(if ($null -eq $dpadg) { '(not set)' } else { $dpadg }) to 1 (saved first)" }
$steps += "save the device's FxProperties to $backup, then set ,5 to $clsid" +
          $(if ($ep.Slot5) { " (replacing $($ep.Slot5), which is off until uninstall)" } else { '' })
$steps += 'restart Windows Audio'
Write-Host "`n=== plan"
for ($i = 0; $i -lt $steps.Count; $i++) { Write-Host "  $($i + 1). $($steps[$i])" }
Write-Host "Undo: installer\uninstall_apo.ps1 (elevated)."
if ($DryRun) { Write-Host "`nDry run: stopping here. Nothing was changed."; exit 0 }
$answer = Read-Host "`nType YES to make these changes (anything else cancels)"
if ($answer -cne 'YES') { Write-Host 'Cancelled. Nothing was changed.'; exit 0 }

# --------------------------------------------------------------------- run --
New-Item -ItemType Directory -Force $state | Out-Null
# The install record uninstall_apo.ps1 reads. Written before the first change.
$recordPath = Join-Path $state 'install.clixml'
$record = if (Test-Path $recordPath) { Import-Clixml $recordPath } else {
    [pscustomobject]@{ Dll = $target; Registered = $false; DpadgChanged = $false; DpadgOld = $null; Endpoints = @() }
}
$record.Endpoints = @(@($record.Endpoints) + $ep.Id | Select-Object -Unique)
$record | Export-Clixml $recordPath

if (-not $registered) {
    New-Item -ItemType Directory -Force $dir | Out-Null
    Copy-Item $Dll $target -Force
    $p = Start-Process "$env:windir\System32\regsvr32.exe" -ArgumentList '/s', "`"$target`"" -Wait -PassThru
    if ($p.ExitCode) { throw "regsvr32 failed with $($p.ExitCode)" }
    if (-not (Test-Path "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid")) { throw 'regsvr32 wrote no APO catalog entry' }
    $record.Registered = $true
    $record | Export-Clixml $recordPath
    Write-Host "registered $target"
}

# Local users may write the preset folder (S-1-5-32-545 = BUILTIN\Users).
New-Item -ItemType Directory -Force $data | Out-Null
$acl = Get-Acl $data
$users = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-545'
$rule = New-Object Security.AccessControl.FileSystemAccessRule($users, 'Modify', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
$acl.AddAccessRule($rule)
Set-Acl $data $acl
Write-Host "preset folder: $data"

if ($needDpadg) {
    $record.DpadgChanged = $true
    $record.DpadgOld = $dpadg
    $record | Export-Clixml $recordPath
    Set-ItemProperty $audioKey -Name DisableProtectedAudioDG -Value 1 -Type DWord
    Write-Host 'DisableProtectedAudioDG = 1'
}

& $setfx -Endpoint $ep.Id -Variant sfx -Clsid $clsid -Backup $backup
if (-not (Test-Path $backup)) { throw 'set_fx.ps1 wrote no backup' }

Write-Host '--- restarting Windows Audio'
$deps = @((Get-Service audiosrv).DependentServices | Where-Object Status -eq 'Running' | ForEach-Object Name)
Restart-Service audiosrv -Force
Start-Sleep 3
Get-Service $deps -ErrorAction SilentlyContinue | Where-Object Status -ne 'Running' | ForEach-Object { Start-Service $_.Name }

Write-Host "`nINSTALLED on $($ep.Name)." -ForegroundColor Green
Write-Host "Play something on it: audiodg.exe loads the APO when the device opens a stream."
Write-Host "The curve: $data\apo_preset.json (GUI EQ tab, or eq-curvegen layers --preset); without it, the built-in default."
Write-Host 'Undo: installer\uninstall_apo.ps1 (elevated).'
