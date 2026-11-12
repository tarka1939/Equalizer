<#
.SYNOPSIS
  Point a render endpoint's FxProperties at the in-repo APO, or put them back.
  Must run as SYSTEM (as_task.ps1 -As System): Administrators may only read
  these keys.

  -Variant sfx       legacy PKEY_FX_StreamEffectClsid ({d04e05a6...},5) only
  -Variant sfx_mfx   ,5 and PKEY_FX_ModeEffectClsid (,6) -- what
                     LOCAL_TEST_GUIDE.md section 2.3 does
  -Variant csfx      PKEY_CompositeFX_StreamEffectClsid ({d04e05a6...},13),
                     a REG_MULTI_SZ list, our CLSID first
  -Variant restore   the key exactly as it was before the first change

  The first change exports the key to <Backup>; restore deletes the key and
  re-imports that export (or just deletes it if it did not exist).
#>
param(
    [Parameter(Mandatory)] [string] $Endpoint,
    [Parameter(Mandatory)] [ValidateSet('sfx', 'sfx_mfx', 'csfx', 'restore')] [string] $Variant,
    [string] $Clsid = '{8E259F55-B32B-4FB8-8995-5965798B2C08}',
    [string] $Backup = 'C:\eq\work\fxproperties-backup.reg'
)
$ErrorActionPreference = 'Stop'
$regKey = "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\$Endpoint\FxProperties"
$psKey = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\$Endpoint\FxProperties"
$P = '{d04e05a6-594b-4fb6-a80d-01af5eed7d1d}'

# reg.exe reports success on stderr for some verbs (import). Under 'Stop',
# PowerShell 5.1 turns a redirected stderr line into a terminating error, so
# judge reg.exe by its exit code only.
function Reg([string[]] $argv) {
    $ErrorActionPreference = 'Continue'
    & reg.exe @argv 2>&1 | ForEach-Object { Write-Host "  reg: $_" }
    if ($LASTEXITCODE) { throw "reg $($argv -join ' ') -> exit $LASTEXITCODE" }
}

Write-Host "whoami: $(whoami)"
if ($Variant -eq 'restore') {
    if (-not (Test-Path $Backup) -and -not (Test-Path "$Backup.absent")) { Write-Host 'nothing to restore'; exit 0 }
    if (Test-Path $psKey) { Reg @('delete', $regKey, '/f') }
    if (Test-Path $Backup) { Reg @('import', $Backup) }
    Write-Host "restored $regKey"
    exit 0
}

if (-not (Test-Path $Backup) -and -not (Test-Path "$Backup.absent")) {
    New-Item -ItemType Directory -Force (Split-Path $Backup) | Out-Null
    if (Test-Path $psKey) { Reg @('export', $regKey, $Backup, '/y') } else { New-Item "$Backup.absent" | Out-Null }
}
if (-not (Test-Path $psKey)) { New-Item -Force $psKey | Out-Null }

switch ($Variant) {
    'sfx' {
        Set-ItemProperty $psKey "$P,5" $Clsid -Type String
    }
    'sfx_mfx' {
        Set-ItemProperty $psKey "$P,5" $Clsid -Type String
        Set-ItemProperty $psKey "$P,6" $Clsid -Type String
    }
    'csfx' {
        $old = @((Get-ItemProperty $psKey -ErrorAction SilentlyContinue)."$P,13") | Where-Object { $_ -and $_ -ne $Clsid }
        Set-ItemProperty $psKey "$P,13" (@($Clsid) + $old) -Type MultiString
    }
}
$k = Get-Item $psKey
foreach ($n in $k.GetValueNames()) {
    "{0} [{1}] = {2}" -f $n, $k.GetValueKind($n), ((@($k.GetValue($n)) | ForEach-Object { "$_" }) -join ' | ')
}
