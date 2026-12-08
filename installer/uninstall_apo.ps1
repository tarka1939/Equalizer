<#
.SYNOPSIS
  Undo install_apo.ps1: every device it was installed on gets its
  FxProperties back exactly as they were, DisableProtectedAudioDG gets its old
  value back if install_apo.ps1 changed it, and the APO is unregistered and
  its folder deleted.

.HOW TO RUN
  Read-only preview, no admin:

    powershell -NoProfile -ExecutionPolicy Bypass -File "<repo>\installer\uninstall_apo.ps1" -DryRun

  Elevated:

    Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File "<repo>\installer\uninstall_apo.ps1"'

  Running it twice is harmless: each step first checks whether there is
  anything to undo. The preset (%ProgramData%\SystemEqualizer\apo_preset.json)
  is the user's curve and is kept; delete the folder by hand if you want it
  gone.

.EXIT CODE
  0 = everything is back. 1 = something could not be put back; each problem
  is printed in red.
#>
param([switch] $DryRun)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
}

$repo     = (Resolve-Path "$PSScriptRoot\..").Path
$setfx    = "$repo\vm\windows\set_fx.ps1"
$clsid    = '{8E259F55-B32B-4FB8-8995-5965798B2C08}'
$dir      = Join-Path $env:ProgramFiles 'SystemEqualizer'
$target   = Join-Path $dir 'Equalizer.dll'
$state    = Join-Path $env:ProgramData 'SystemEqualizer\install'
$recordPath = Join-Path $state 'install.clixml'
$audioKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio'
$render   = 'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
$problems = @()

if (-not (Test-Path $recordPath)) { Write-Host "No ${recordPath}: install_apo.ps1 has not installed anything here."; exit 0 }
$record = Import-Clixml $recordPath

Write-Host '=== plan'
foreach ($ep in @($record.Endpoints)) { Write-Host "  restore FxProperties of endpoint $ep from fxproperties-$ep.clixml" }
if ($record.DpadgChanged) { Write-Host "  put DisableProtectedAudioDG back to $(if ($null -eq $record.DpadgOld) { '(not set)' } else { $record.DpadgOld })" }
Write-Host '  restart Windows Audio'
if ($record.Registered) { Write-Host "  regsvr32 /u $target, delete $dir" }
if ($DryRun) { Write-Host "`nDry run: nothing was changed."; exit 0 }

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Run this elevated (see HOW TO RUN in the header).' }

# 1. FxProperties of every device, then compared value by value with the backup.
$left = @()
foreach ($ep in @($record.Endpoints)) {
    $backup = Join-Path $state "fxproperties-$ep.clixml"
    if (-not (Test-Path $backup)) { $problems += "no backup for endpoint $ep"; $left += $ep; continue }
    try {
        & $setfx -Endpoint $ep -Variant restore -Backup $backup
        $saved = Import-Clixml $backup
        $now = Get-Item "HKLM:\$render\$ep\FxProperties"
        $bad = @()
        foreach ($n in $saved.Keys) {
            $was = (@($saved[$n].Data) | ForEach-Object { "$_" }) -join '|'
            $is  = (@($now.GetValue($n, $null, 'DoNotExpandEnvironmentNames')) | ForEach-Object { "$_" }) -join '|'
            if ($was -ne $is) { $bad += "$n is '$is', was '$was'" }
        }
        foreach ($n in $now.GetValueNames()) { if (-not $saved.Contains($n)) { $bad += "$n was not there before" } }
        if ($bad) { $problems += $bad | ForEach-Object { "endpoint ${ep}: $_" }; $left += $ep }
        else { Remove-Item $backup; Write-Host "endpoint ${ep}: FxProperties restored" }
    } catch { $problems += "endpoint ${ep}: $_"; $left += $ep }
}
$record.Endpoints = $left

# 2. DisableProtectedAudioDG, only if install_apo.ps1 changed it.
if ($record.DpadgChanged) {
    if ($null -eq $record.DpadgOld) { Remove-ItemProperty $audioKey -Name DisableProtectedAudioDG -ErrorAction SilentlyContinue }
    else { Set-ItemProperty $audioKey -Name DisableProtectedAudioDG -Value $record.DpadgOld -Type DWord }
    $record.DpadgChanged = $false
    Write-Host 'DisableProtectedAudioDG put back'
}
$record | Export-Clixml $recordPath

# 3. Windows Audio, so audiodg.exe lets go of the DLL.
Write-Host '--- restarting Windows Audio'
$deps = @((Get-Service audiosrv).DependentServices | Where-Object Status -eq 'Running' | ForEach-Object Name)
Restart-Service audiosrv -Force
Start-Sleep 3
Get-Service $deps -ErrorAction SilentlyContinue | Where-Object Status -ne 'Running' |
    ForEach-Object { try { Start-Service $_.Name } catch { $problems += "could not restart service $($_.Name)" } }

# 4. Unregister and delete, only once no device uses it any more.
if ($record.Registered -and -not $left) {
    if (Test-Path $target) {
        $p = Start-Process "$env:windir\System32\regsvr32.exe" -ArgumentList '/u', '/s', "`"$target`"" -Wait -PassThru
        Write-Host "regsvr32 /u exit $($p.ExitCode)"
    }
    if (Test-Path "Registry::HKEY_CLASSES_ROOT\CLSID\$clsid") { $problems += "COM class $clsid is still registered" }
    if (Test-Path "HKLM:\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$clsid") { $problems += "APO catalog entry $clsid is still there" }
    $extra = @(Get-ChildItem $dir -Force -ErrorAction SilentlyContinue | Where-Object Name -ne 'Equalizer.dll')
    if ($extra) { $problems += "$dir holds files install_apo.ps1 did not put there; left alone" }
    elseif (Test-Path $dir) {
        try { Remove-Item $dir -Recurse -Force } catch { $problems += "could not delete $dir (reboot, then delete it): $_" }
    }
    if (-not $problems) { Remove-Item $recordPath }
}

if ($problems) { $problems | ForEach-Object { Write-Host "PROBLEM: $_" -ForegroundColor Red }; exit 1 }
Write-Host 'UNINSTALLED: every device is back as it was; the preset folder is kept.' -ForegroundColor Green
exit 0
