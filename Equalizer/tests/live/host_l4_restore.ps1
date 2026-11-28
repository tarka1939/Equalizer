<#
.SYNOPSIS
  Undo everything host_l4.ps1 changed on this PC.

  host_l4.ps1 runs this script itself at the end of every run, including runs
  that fail. Run it by hand only if a run was cut short: the window was closed,
  or the PC restarted or lost power, before "=== putting everything back"
  finished. Elevated, with the run's results folder:

    Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File "<repo>\Equalizer\tests\live\host_l4_restore.ps1" -Results "<repo>\Equalizer\tests\live\results\host-l4-<time>"'

  Running it twice, or after a run that changed nothing, is harmless: every
  step first checks whether there is anything to undo.

.WHAT IT UNDOES, IN ORDER
  1. The DC04U's FxProperties registry values, written back from the copy
     host_l4.ps1 saved before changing them, then compared one by one with it.
  2. Restarts the Windows Audio service, so audiodg.exe lets go of our DLL,
     and starts again any service that depends on it, was running before
     the test and is stopped now.
  3. Unregisters our APO (regsvr32 /u), which removes its two registry keys,
     and checks that both are gone.
  4. Deletes the folder the test created for the DLL, but only if it holds
     nothing except that DLL.

.WHAT IT NEVER TOUCHES
  DisableProtectedAudioDG, Equalizer APO's files and config.txt, any other
  audio device, any other COM class.

.EXIT CODE
  0 = everything is back as it was. 1 = something could not be put back; each
  problem is printed in red and appended to <Results>\summary.txt.
#>

# -Results:  the run's folder; host_l4.ps1 prints it, and it holds the backups.
# -Running:  the services that depend on Windows Audio and were running before
#            the test. host_l4.ps1 passes
#            it; by hand, leave it out and it is read from state.clixml.
param(
    [Parameter(Mandatory)] [string] $Results,
    [string[]] $Running = @()
)

# Stop at the first error instead of carrying on with half the steps done.
$ErrorActionPreference = 'Stop'

# Same as in host_l4.ps1: when this is started elevated from PowerShell 7,
# Windows PowerShell 5.1 inherits PowerShell 7's module path and loads modules
# it cannot use. Use the machine-wide default instead, which also keeps
# user-writable module folders out of an elevated process.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
}

# Append the piped lines to a text file as ASCII and pass them on. Not
# Tee-Object -Append, which in Windows PowerShell 5.1 writes UTF-16, so one
# summary.txt ended up half ASCII, half UTF-16 (the 2026-11-28 run).
function Log([string] $path) { process { Add-Content -Encoding ascii -LiteralPath $path -Value $_; $_ } }

# ---------------------------------------------------------------- constants --
# This script sits in <repo>\Equalizer\tests\live\, so the repo root is three
# folders up.
$repo   = (Resolve-Path "$PSScriptRoot\..\..\..").Path
# The helper that writes the protected FxProperties key (see its own header).
$setfx  = "$repo\vm\windows\set_fx.ps1"
# Where host_l4.ps1 put the DLL. Fixed path, so nothing here deletes anything
# else.
$dir    = 'C:\Program Files\SystemEqualizerTest'
$dll    = "$dir\Equalizer.dll"
# Our APO's COM class ID (Equalizer/Equalizer.h). Only keys named after it are
# checked or removed.
$clsid  = '{8E259F55-B32B-4FB8-8995-5965798B2C08}'
# The backup of every FxProperties value, written before the first change.
$backup = Join-Path $Results 'fxproperties-backup.clixml'
# The endpoint ID and the running services, written by host_l4.ps1 before its
# first change.
$state  = Join-Path $Results 'state.clixml'
# Everything that could not be put back is collected here and reported at the
# end, rather than stopping at the first one and skipping the rest.
$problems = @()

# ------------------------------------------------------------ preconditions --
# Writing HKLM, regsvr32 and restarting a service all need administrator
# rights; without them, stop before trying anything.
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Run this elevated (as administrator).' }

# No state file means host_l4.ps1 stopped before its first change.
if (-not (Test-Path $state)) { throw "No $state - host_l4.ps1 changed nothing in this run, so there is nothing to undo." }

# Read back which endpoint was changed and which services were running.
$s  = Import-Clixml $state
$ep = $s.Endpoint
if (-not $Running) { $Running = $s.Running }
# The registry key under HKLM that host_l4.ps1 changed.
$sub = "SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\$ep\FxProperties"
Write-Host "endpoint: $ep"

# ------------------------------------------------- 1. restore FxProperties --
if (Test-Path $backup) {
    # set_fx.ps1 -Variant restore deletes every value the backup does not list,
    # then writes each listed value back with its original type and data.
    & $setfx -Endpoint $ep -Variant restore -Backup $backup

    # Verify, independently of set_fx.ps1: read the key as it is now and
    # compare each value with the backup. Values are compared as text, with
    # list entries joined by '|', which covers strings, lists and binary data.
    $saved = Import-Clixml $backup
    $now = Get-Item "HKLM:\$sub"          # reading this key needs no special rights
    foreach ($n in $saved.Keys) {
        $was = (@($saved[$n].Data) | ForEach-Object { "$_" }) -join '|'
        $is  = (@($now.GetValue($n, $null, 'DoNotExpandEnvironmentNames')) | ForEach-Object { "$_" }) -join '|'
        if ($was -ne $is) { $problems += "FxProperties $n is '$is', was '$was'" }
    }
    # And nothing may be there that was not there before.
    foreach ($n in $now.GetValueNames()) {
        if (-not $saved.Contains($n)) { $problems += "FxProperties has a value that was not there before: $n" }
    }
    if (-not $problems) { Write-Host "FxProperties: all $($saved.Count) values match the backup" }
} else {
    # No backup means set_fx.ps1 never ran, so the key was never changed.
    # Check that, rather than assume it.
    Write-Host 'FxProperties: no backup, so the key was never changed'
    $v5 = (Get-ItemProperty "HKLM:\$sub" -ErrorAction SilentlyContinue).'{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5'
    if ($v5 -eq $clsid) { $problems += 'FxProperties ,5 holds our CLSID but there is no backup to restore it from' }
}

# ---------------------------------------------- 2. restart Windows Audio --
# audiodg.exe keeps the APO chain it loaded until the service restarts, and
# holds our DLL open until then, so the DLL could not be deleted before this.
Write-Host '--- restarting Windows Audio'
# -Force: also stops the services that depend on audiosrv...
Restart-Service audiosrv -Force
Start-Sleep 3
# ...but does not start them again. $Running lists only the services that
# depend on audiosrv and were running before the test; start any of those
# that are stopped now. Services unrelated to audio are not touched.
Get-Service $Running -ErrorAction SilentlyContinue | Where-Object Status -ne 'Running' | ForEach-Object {
    $svc = $_.Name                      # saved: inside catch, $_ is the error
    Write-Host "starting $svc again"
    try { Start-Service $svc } catch { $problems += "could not restart service ${svc}: $_" }
}

# ------------------------------------------------ 3. unregister our APO --
# regsvr32 /u calls the DLL's own DllUnregisterServer, which removes exactly
# the two keys its DllRegisterServer wrote:
#   HKCR\CLSID\{8E259F55-...}                                  (COM class)
#   HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\{8E259F55-...}
# /s = no message box.
if (Test-Path $dll) {
    $p = Start-Process "$env:windir\System32\regsvr32.exe" -ArgumentList '/u', '/s', "`"$dll`"" -Wait -PassThru
    Write-Host "regsvr32 /u exit $($p.ExitCode)"
}
# Check the keys are really gone, whatever regsvr32's exit code said.
if (Test-Path "Registry::HKEY_CLASSES_ROOT\CLSID\$clsid") { $problems += "COM class $clsid is still registered" }
if (Test-Path "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid") { $problems += "APO catalog entry $clsid is still there" }

# ------------------------------------------------ 4. delete the test folder --
if (Test-Path $dir) {
    # Only delete it if the test's DLL is the only thing in it; anything else
    # was not put there by the test, so it is left alone and reported.
    $extra = @(Get-ChildItem $dir -Force | Where-Object Name -ne 'Equalizer.dll')
    if ($extra.Count) { $problems += "$dir holds files the test did not put there; left alone: $($extra.Name -join ', ')" }
    else {
        try { Remove-Item $dir -Recurse -Force }
        catch { $problems += "could not delete $dir (something still holds the DLL; reboot, then delete the folder): $_" }
    }
}

# ------------------------------------------------------------------- report --
if ($problems) {
    $problems | ForEach-Object { "RESTORE PROBLEM: $_" } |
        Log (Join-Path $Results 'summary.txt') | Write-Host -ForegroundColor Red
    exit 1
}
'RESTORED: FxProperties match the backup, our APO is unregistered, test folder gone' |
    Log (Join-Path $Results 'summary.txt') | Write-Host -ForegroundColor Green
exit 0
