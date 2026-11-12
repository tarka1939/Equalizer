<#
.SYNOPSIS
  Attach Equalizer APO to the active render endpoint by driving its Device
  Selector through UI Automation -- the same clicks a user makes, so the
  registry ends up exactly as Equalizer APO itself writes it.

  Device Selector has no command line. This must run on the logged-on user's
  desktop (as_task.ps1 -As User). The UIA tree is dumped to the log first, so
  a failure shows what the window actually contained.
#>
param([Parameter(Mandatory)] [string] $Match)   # substring of the device row, e.g. "Speakers"
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$AE = [System.Windows.Automation.AutomationElement]
$Scope = [System.Windows.Automation.TreeScope]
$True_ = [System.Windows.Automation.Condition]::TrueCondition

function Windows-Of($procId) {
    $c = New-Object System.Windows.Automation.PropertyCondition($AE::ProcessIdProperty, $procId)
    @($AE::RootElement.FindAll($Scope::Children, $c))
}
function Dump($el, $indent = '') {
    $c = $el.Current
    $pats = ($el.GetSupportedPatterns() | ForEach-Object { $_.ProgrammaticName -replace 'Identifiers.Pattern', '' }) -join ','
    Write-Host ("{0}{1} '{2}' [{3}]" -f $indent, $c.ControlType.ProgrammaticName, $c.Name, $pats)
    foreach ($ch in $el.FindAll($Scope::Children, $True_)) { Dump $ch "$indent  " }
}
function Click($win, $name) {
    $c = New-Object System.Windows.Automation.AndCondition(
        (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)),
        (New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, $name)))
    $b = $win.FindFirst($Scope::Descendants, $c)
    if (-not $b) { return $false }
    $b.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Host "clicked '$name'"
    return $true
}

$exe = Join-Path (Get-ItemProperty 'HKLM:\SOFTWARE\EqualizerAPO').InstallPath 'DeviceSelector.exe'
# Its own folder as the working directory, as the Start menu shortcut does.
# Device Selector adds its Qt plugin folder as the *relative* path "qt"
# (QCoreApplication::addLibraryPath, no applicationDirPath), so started from
# anywhere else it finds no platform plugin and shows only "This application
# failed to start because no Qt platform plugin could be initialized".
$proc = Start-Process $exe -WorkingDirectory (Split-Path $exe) -PassThru
$deadline = (Get-Date).AddSeconds(90)
do { Start-Sleep 2; $wins = Windows-Of $proc.Id } until ($wins.Count -gt 0 -or (Get-Date) -gt $deadline)
if (-not $wins) { throw 'Device Selector window never appeared' }
Start-Sleep 5   # it tests each device's APO installation before the list settles
$win = (Windows-Of $proc.Id)[0]
Write-Host '--- UIA tree'
Dump $win

# Device rows are checkable tree items; the troubleshooting check boxes are
# CheckBox controls and must not be touched.
$rows = @($win.FindAll($Scope::Descendants, $True_) | Where-Object {
        $_.Current.ControlType.ProgrammaticName -match 'TreeItem|DataItem|ListItem' -and
        [bool]$_.GetCurrentPropertyValue($AE::IsTogglePatternAvailableProperty) })
Write-Host "--- checkable rows: $($rows.Count)"
$rows | ForEach-Object { Write-Host ("  '{0}'" -f $_.Current.Name) }
$hit = @($rows | Where-Object { $_.Current.Name -like "*$Match*" })
if ($hit.Count -ne 1) { throw "expected one row matching '$Match', found $($hit.Count)" }
$row = $hit[0]
$toggle = $row.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
function Ticked { $toggle.Current.ToggleState -eq 'On' }

# Qt maps UIA's Toggle() on an item-view cell to its "toggle" action, which
# for a table cell toggles the *selection*, not the check box (Equalizer APO
# 1.4.2's Qt 6: the row stayed Off). So tick it the way a user does: click
# the check indicator, and failing that, make the row current and press
# Space. Both need real input on this desktop, which as_task -As User gives.
Add-Type -Namespace EqAttach -Name Input -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
[DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, System.UIntPtr extra);
[DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, System.UIntPtr extra);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(System.IntPtr hwnd);
'@
function Click-At([double] $x, [double] $y) {
    [void][EqAttach.Input]::SetCursorPos([int]$x, [int]$y)
    Start-Sleep -Milliseconds 200
    [EqAttach.Input]::mouse_event(0x2, 0, 0, 0, [UIntPtr]::Zero)   # left down
    [EqAttach.Input]::mouse_event(0x4, 0, 0, 0, [UIntPtr]::Zero)   # left up
    Start-Sleep -Milliseconds 700
}
$attempts = @(
    @('UIA Toggle()', { $toggle.Toggle(); Start-Sleep -Milliseconds 500 }),
    # The check indicator is the first thing in the cell, after a ~3 px margin
    # (QStyledItemDelegate); the cell's rectangle excludes the tree's indent.
    @('click on the check box', {
        $r = $row.Current.BoundingRectangle
        Click-At ($r.Left + [Math]::Min(10, $r.Height / 2 + 1)) ($r.Top + $r.Height / 2) }),
    @('click on the row, then Space', {
        $r = $row.Current.BoundingRectangle
        Click-At ($r.Left + $r.Width / 2) ($r.Top + $r.Height / 2)
        if (-not (Ticked)) {   # that click may itself have hit the box
            [EqAttach.Input]::keybd_event(0x20, 0, 0, [UIntPtr]::Zero)
            [EqAttach.Input]::keybd_event(0x20, 0, 0x2, [UIntPtr]::Zero)
            Start-Sleep -Milliseconds 700
        } })
)
foreach ($a in $attempts) {
    if (Ticked) { break }
    [void][EqAttach.Input]::SetForegroundWindow([IntPtr]$win.Current.NativeWindowHandle)
    & $a[1]
    Write-Host ("{0}: row '{1}' at {2} -> {3}" -f $a[0], $row.Current.Name, $row.Current.BoundingRectangle,
        $toggle.Current.ToggleState)
}
if (-not (Ticked)) { throw 'could not tick the device' }

if (-not (Click $win 'OK')) { throw 'no OK button' }
# Then: possibly an Info box about DisableProtectedAudioDG, then "Reboot now?".
# Answer No: the test harness reboots the VM itself.
$deadline = (Get-Date).AddSeconds(120)
while (-not $proc.HasExited -and (Get-Date) -lt $deadline) {
    Start-Sleep 2
    foreach ($w in Windows-Of $proc.Id) {
        $text = ($w.FindAll($Scope::Descendants, $True_) | ForEach-Object { $_.Current.Name }) -join ' / '
        Write-Host "dialog: $($w.Current.Name): $text"
        if (-not (Click $w 'No')) { [void](Click $w 'OK') }
    }
}
if (-not $proc.HasExited) { $proc.Kill(); throw 'Device Selector did not close' }
Write-Host "Device Selector exited $($proc.ExitCode)"
