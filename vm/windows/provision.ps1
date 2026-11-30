<#
.SYNOPSIS
  One-time setup of the eq-win guest, run by create_vm.py through guestcontrol
  (as "eq", UAC off, so with full admin rights).

  Expects in C:\eq\setup:
    python-3.12.10-amd64.exe     python.org, Authenticode-signed by the PSF
    vc_redist.x64.exe            Microsoft VC++ 2015-2022 runtime: the in-repo
                                 Equalizer.dll links it dynamically (/MD)
    EqualizerAPO-x64-1.4.2.exe   sourceforge.net/projects/equalizerapo, unsigned
                                 upstream; MD5 410aab9749ae4673b950bc29a4eb226f
                                 per SourceForge's file listing
    as_task.ps1, guest-password.txt

  Equalizer APO is installed but attached to no device. Attaching it is part
  of the tests, so that the snapshot can also serve the in-repo APO tests,
  which need the endpoint free of it.
#>
param([Parameter(Mandatory)] [string] $PasswordFile)
$ErrorActionPreference = 'Stop'
$setup = 'C:\eq\setup'
Start-Transcript -Path C:\eq\provision.log -Force | Out-Null

# 1618 (ERROR_INSTALL_ALREADY_IN_PROGRESS): another Windows Installer job is
# running -- on a fresh guest, Windows' own first-boot installs, or the
# previous installer's children. Wait it out. 1638: this or a newer version
# is already installed, which a re-run (create_vm.py --resume) meets.
# -Close: a program the installer starts and then waits on, closed as soon as
# it appears (Equalizer APO's Device Selector, below).
function Install($exe, [string[]] $argv, [int] $timeoutSec = 1800, [string] $Close) {
    for ($try = 1; ; $try++) {
        Write-Host "== $exe $argv"
        $p = Start-Process -FilePath (Join-Path $setup $exe) -ArgumentList $argv -PassThru
        $deadline = (Get-Date).AddSeconds($timeoutSec)
        while (-not $p.WaitForExit(5000)) {
            if ($Close) {
                Get-Process $Close -ErrorAction SilentlyContinue | ForEach-Object {
                    Write-Host "   closing $($_.Name) (pid $($_.Id)), which $exe is waiting on"
                    $_ | Stop-Process -Force
                }
            }
            if ((Get-Date) -gt $deadline) { $p.Kill(); throw "$exe timed out" }
        }
        if ($p.ExitCode -ne 1618 -or $try -ge 40) { break }
        Write-Host "   another installation is in progress (1618); retrying in 30 s"
        Start-Sleep 30
    }
    if ($p.ExitCode -notin 0, 3010, 1638) { throw "$exe exited $($p.ExitCode)" }
}

# --- Make the guest quiet and predictable ---------------------------------
$winlogon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
Set-ItemProperty $winlogon AutoAdminLogon '1'
Set-ItemProperty $winlogon DefaultUserName 'eq'
Set-ItemProperty $winlogon DefaultDomainName $env:COMPUTERNAME
Set-ItemProperty $winlogon DefaultPassword ((Get-Content -Raw $PasswordFile).Trim())
Remove-ItemProperty $winlogon AutoLogonCount -ErrorAction SilentlyContinue
Remove-Item $PasswordFile

foreach ($kv in @(
        @('HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU', 'NoAutoUpdate', 1),
        @('HKLM:\SOFTWARE\Policies\Microsoft\Windows\Personalization', 'NoLockScreen', 1),
        @('HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent', 'DisableWindowsConsumerFeatures', 1),
        @('HKLM:\SOFTWARE\Policies\Microsoft\Windows\OOBE', 'DisablePrivacyExperience', 1))) {
    # -Force on an existing registry key would recreate it empty.
    if (-not (Test-Path $kv[0])) { New-Item -Force $kv[0] | Out-Null }
    New-ItemProperty $kv[0] $kv[1] -Value $kv[2] -PropertyType DWord -Force | Out-Null
}
powercfg /change standby-timeout-ac 0
powercfg /change monitor-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
try { Add-MpPreference -ExclusionPath 'C:\eq' } catch { Write-Host "Defender exclusion: $_" }

# pip verifies TLS through truststore, i.e. ctypes calls into the Windows
# certificate API. In this guest (Windows build 26300) that call once raised
# "access violation writing 0x48" and pip's retry then hung for good; pip hung
# twice more without -v to say where, each time on the first run after a boot. legacy-certs makes pip use its
# bundled certifi CAs instead; it is checked to work with pip 26.3.
$env:PIP_USE_DEPRECATED = 'legacy-certs'
function Py([string[]] $argv) {   # see guest_tests.ps1: stderr vs 'Stop'
    $ErrorActionPreference = 'Continue'
    & C:\eq\venv\Scripts\python.exe @argv 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE) { throw "python $argv -> exit $LASTEXITCODE" }
}

# --- Toolchain -------------------------------------------------------------
Install 'vc_redist.x64.exe' @('/install', '/quiet', '/norestart')
Install 'python-3.12.10-amd64.exe' @('/quiet', 'InstallAllUsers=1', 'PrependPath=1',
    'Include_test=0', 'TargetDir=C:\Python312')
& C:\Python312\python.exe -m venv C:\eq\venv
if ($LASTEXITCODE) { throw 'venv failed' }
Py @('-m', 'pip', 'install', '-q', '--upgrade', 'pip')
# CurveGen's own deps + test deps + the two audio libraries loopback.py needs.
# CurveGen itself is installed per run, from the source under test, with
# --no-build-isolation: its build backend (setuptools, wheel) is installed
# here, so a test run needs no network. Without it pip fetched setuptools from
# PyPI on every run, and once hung on that for the step's whole 30 minutes.
Py @('-m', 'pip', 'install', '-q', 'numpy', 'scipy', 'matplotlib', 'jsonschema',
    'pytest', 'pytest-cov', 'soundcard', 'sounddevice', 'setuptools', 'wheel')
Py @('-m', 'pip', 'freeze') | Set-Content C:\eq\provision-pip.txt

# --- Equalizer APO, installed, attached to nothing ------------------------
# Even with /S, the installer ends by running "DeviceSelector.exe /i" on the
# logged-on user's desktop and waits for it to close; unattended, that is
# forever. Everything is installed by then, and attaching a device is the
# tests' job (eqapo_attach.ps1), so close it.
Install 'EqualizerAPO-x64-1.4.2.exe' @('/S') 900 -Close DeviceSelector

# --- Record the starting state --------------------------------------------
$audio = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio'
[pscustomobject]@{
    Windows                 = (Get-CimInstance Win32_OperatingSystem).Caption + ' ' +
                              (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').DisplayVersion +
                              ' build ' + [Environment]::OSVersion.Version.Build
    Python                  = (& C:\eq\venv\Scripts\python.exe --version)
    EqualizerAPO            = (Get-ItemProperty 'HKLM:\SOFTWARE\EqualizerAPO' -ErrorAction SilentlyContinue).InstallPath
    DisableProtectedAudioDG = (Get-ItemProperty $audio -ErrorAction SilentlyContinue).DisableProtectedAudioDG
    AudioSrv                = (Get-Service audiosrv).Status
} | Format-List | Tee-Object -FilePath C:\eq\provision-state.txt

Stop-Transcript | Out-Null
Write-Host 'provision: done'
