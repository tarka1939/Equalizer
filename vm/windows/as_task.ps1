<#
.SYNOPSIS
  Run a PowerShell command as a scheduled task, wait for it, relay its output
  and exit code.

.DESCRIPTION
  VBoxManage guestcontrol starts processes in session 0, as a separate logon
  of the test user. Two things cannot be done from there:
    -As User    the command needs the logged-on user's desktop (UI
                automation of Equalizer APO's Device Selector) or their audio
                session.
    -As System  the command must run as LocalSystem (writing an endpoint's
                FxProperties, which Administrators may only read).
  A scheduled task with the matching principal gives both, with no extra
  tools (no PsExec) in the guest.

.EXAMPLE
  as_task.ps1 -As System -Command "& C:\eq\src\vm\windows\set_fx.ps1 -Clsid {...}"
#>
param(
    [Parameter(Mandatory)] [string] $Command,
    [ValidateSet('User', 'System')] [string] $As = 'User',
    [int] $TimeoutSec = 3600
)
$ErrorActionPreference = 'Stop'

$dir = 'C:\eq\tasks'
New-Item -ItemType Directory -Force $dir | Out-Null
$name = 'eq-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$log = Join-Path $dir "$name.log"
$rc = Join-Path $dir "$name.rc"
$wrap = Join-Path $dir "$name.ps1"

# The wrapper records the exit code in a file: a task's LastTaskResult is not
# reliably the script's exit code, and the file also marks completion.
@"
`$global:LASTEXITCODE = 0
try {
    & { $Command } *>&1 | Out-File -Encoding utf8 -Width 400 '$log'
    `$code = [int]`$global:LASTEXITCODE    # set by a script's `exit N`
} catch {
    `$_ | Out-String | Out-File -Append -Encoding utf8 '$log'
    `$code = 99
}
Set-Content -Path '$rc' -Value `$code
"@ | Set-Content -Encoding utf8 $wrap

$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$wrap`""
if ($As -eq 'System') {
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
} else {
    # Interactive: runs in the session of the user who is logged on (autologon),
    # and needs no stored password.
    $principal = New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\$env:USERNAME" `
        -LogonType Interactive -RunLevel Highest
}
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds $TimeoutSec) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -Settings $settings | Out-Null
try {
    Start-ScheduledTask -TaskName $name
    $deadline = (Get-Date).AddSeconds($TimeoutSec + 30)
    while (-not (Test-Path $rc)) {
        if ((Get-Date) -gt $deadline) { throw "task $name timed out after $TimeoutSec s" }
        $state = (Get-ScheduledTask -TaskName $name).State
        $info = Get-ScheduledTaskInfo -TaskName $name
        # Ready + a result means it ended without reaching the wrapper's last line.
        if ($state -eq 'Ready' -and $info.LastRunTime -gt [datetime]'2000-01-01' -and -not (Test-Path $rc)) {
            Start-Sleep 2
            if (-not (Test-Path $rc)) { throw "task $name ended without a result (0x{0:x})" -f $info.LastTaskResult }
        }
        Start-Sleep 1
    }
    if (Test-Path $log) { Get-Content $log }
    exit [int](Get-Content $rc)
} finally {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
}
