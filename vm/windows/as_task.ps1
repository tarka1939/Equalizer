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
$started = Join-Path $dir "$name.started"
$wrap = Join-Path $dir "$name.ps1"

# The wrapper records the exit code in a file: a task's LastTaskResult is not
# reliably the script's exit code, and the file also marks completion. Its
# first line marks that it started at all (see the wait loop below).
@"
Set-Content -Path '$started' -Value (Get-Date -Format o)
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
# A step that hangs or is killed has still logged something; keep it.
function Fail([string] $why) {
    if (Test-Path $log) { Get-Content $log | Write-Host }
    throw $why
}
try {
    Start-ScheduledTask -TaskName $name
    $t0 = Get-Date
    # A guard against a task that never gets a process: if no wrapper process
    # exists after a while, say so and start the task again. It was added for
    # a task that seemed to wait 14.5 minutes to start in the eq-win VM; that
    # turned out to be the whole VM frozen by its host (docs/en/vm.md, "Host
    # requirements"), which no restart helps, and the guard has not fired
    # since. (Not the marker alone: in that VM PowerShell itself took over a
    # minute to start.)
    $kicks = 0
    $kickAt = $t0.AddSeconds(120)
    $deadline = $t0.AddSeconds($TimeoutSec + 30)
    while (-not (Test-Path $rc)) {
        if ($kicks -lt 5 -and (Get-Date) -gt $kickAt -and -not (Test-Path $started) -and
                -not (Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
                      Where-Object { $_.CommandLine -like "*$name.ps1*" })) {
            $kicks++
            $info = Get-ScheduledTaskInfo -TaskName $name
            Write-Host ("as_task: {0} has no process after {1:n0} s (state {2}, last result 0x{3:x}); starting it again" -f
                $name, ((Get-Date) - $t0).TotalSeconds, (Get-ScheduledTask -TaskName $name).State, $info.LastTaskResult)
            Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            Start-ScheduledTask -TaskName $name
            $kickAt = (Get-Date).AddSeconds(120)
            Start-Sleep 2
            continue
        }
        if ((Get-Date) -gt $deadline) { Fail "task $name timed out after $TimeoutSec s" }
        $state = (Get-ScheduledTask -TaskName $name).State
        $info = Get-ScheduledTaskInfo -TaskName $name
        # Ready + a result means it ended without reaching the wrapper's last line.
        if ($state -eq 'Ready' -and $info.LastRunTime -gt [datetime]'2000-01-01' -and -not (Test-Path $rc)) {
            Start-Sleep 2
            if (-not (Test-Path $rc)) {
                # 0x41306 (SCHED_S_TASK_TERMINATED) is also what hitting the
                # task's ExecutionTimeLimit (-TimeoutSec) looks like.
                Fail ("task $name ended without a result (0x{0:x}{1})" -f $info.LastTaskResult,
                    $(if ($info.LastTaskResult -eq 0x41306) { ": terminated, e.g. at its $TimeoutSec s limit" } else { '' }))
            }
        }
        Start-Sleep 1
    }
    if ($kicks) {
        Write-Host ("as_task: {0} started at {1}, {2} restart(s) after it was first started at {3}" -f
            $name, (Get-Content $started), $kicks, $t0.ToString('o'))
    }
    if (Test-Path $log) { Get-Content $log }
    exit [int](Get-Content $rc)
} finally {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
}
