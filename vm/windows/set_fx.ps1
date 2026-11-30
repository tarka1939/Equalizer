<#
.SYNOPSIS
  Point a render endpoint's FxProperties at the in-repo APO, or put them back.
  Run it as SYSTEM (as_task.ps1 -As System) or as an elevated administrator.

  -Variant sfx       legacy PKEY_FX_StreamEffectClsid ({d04e05a6...},5) only
  -Variant sfx_mfx   ,5 and PKEY_FX_ModeEffectClsid (,6) -- what
                     LOCAL_TEST_GUIDE.md section 2.3 does
  -Variant csfx      PKEY_CompositeFX_StreamEffectClsid ({d04e05a6...},13),
                     a REG_MULTI_SZ list, our CLSID first
  -Variant restore   the key's values exactly as they were before the first
                     change

  The endpoint's FxProperties key denies writes to everyone, SYSTEM included
  ("Requested registry access is not allowed"; REPORT_APO_INSTALL_ATTEMPTS.md
  hit the same wall). Equalizer APO's Device Selector gets past it by taking
  ownership of the key and rewriting its ACL. This script leaves the ACL
  alone: it opens the key with REG_OPTION_BACKUP_RESTORE under the backup
  and restore privileges, which SYSTEM and Administrators hold but have
  disabled by default.

  The first change saves every value of the key (name, kind, raw data) to
  <Backup> (Export-Clixml); restore deletes what was added and writes the
  saved values back.
#>
param(
    [Parameter(Mandatory)] [string] $Endpoint,
    [Parameter(Mandatory)] [ValidateSet('sfx', 'sfx_mfx', 'csfx', 'restore')] [string] $Variant,
    [string] $Clsid = '{8E259F55-B32B-4FB8-8995-5965798B2C08}',
    [string] $Backup = 'C:\eq\work\fxproperties-backup.clixml'
)
$ErrorActionPreference = 'Stop'
$sub = "SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\$Endpoint\FxProperties"
$P = '{d04e05a6-594b-4fb6-a80d-01af5eed7d1d}'

Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

public static class BackupRestoreKey
{
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct TokenPrivileges { public int Count; public long Luid; public int Attributes; }

    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool OpenProcessToken(IntPtr process, int access, out IntPtr token);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool LookupPrivilegeValueW(string system, string name, out long luid);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool AdjustTokenPrivileges(IntPtr token, bool disableAll, ref TokenPrivileges state,
                                             int length, IntPtr previous, IntPtr returned);
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode)]
    static extern int RegCreateKeyExW(IntPtr key, string subKey, int reserved, string cls, int options,
                                      int sam, IntPtr security, out IntPtr result, out int disposition);

    static void Enable(string privilege)
    {
        IntPtr token;
        if (!OpenProcessToken(GetCurrentProcess(), 0x28 /* ADJUST_PRIVILEGES | QUERY */, out token))
            throw new Win32Exception();
        try
        {
            var tp = new TokenPrivileges { Count = 1, Attributes = 2 /* SE_PRIVILEGE_ENABLED */ };
            if (!LookupPrivilegeValueW(null, privilege, out tp.Luid)) throw new Win32Exception();
            // Succeeds without enabling anything if the token lacks the privilege.
            if (!AdjustTokenPrivileges(token, false, ref tp, 0, IntPtr.Zero, IntPtr.Zero) ||
                Marshal.GetLastWin32Error() != 0)
                throw new Win32Exception(Marshal.GetLastWin32Error(), privilege + " is not held");
        }
        finally { CloseHandle(token); }
    }

    // HKLM\subKey, created if missing, open for reading and writing whatever
    // its ACL says: REG_OPTION_BACKUP_RESTORE ignores the requested access and
    // grants KEY_READ (SeBackupPrivilege) plus KEY_WRITE and DELETE
    // (SeRestorePrivilege).
    public static RegistryKey Open(string subKey)
    {
        Enable("SeBackupPrivilege");
        Enable("SeRestorePrivilege");
        IntPtr hklm = new IntPtr(unchecked((int)0x80000002));
        IntPtr h;
        int disposition;
        int rc = RegCreateKeyExW(hklm, subKey, 0, null, 0x4 /* REG_OPTION_BACKUP_RESTORE */,
                                 0x20019 | 0x20006 | 0x0100 /* READ | WRITE | WOW64_64KEY */,
                                 IntPtr.Zero, out h, out disposition);
        if (rc != 0) throw new Win32Exception(rc, "RegCreateKeyEx(HKLM\\" + subKey + ")");
        return RegistryKey.FromHandle(new SafeRegistryHandle(h, true));
    }
}
'@

function Show($key) {
    foreach ($n in $key.GetValueNames()) {
        "{0} [{1}] = {2}" -f $n, $key.GetValueKind($n), ((@($key.GetValue($n)) | ForEach-Object { "$_" }) -join ' | ')
    }
}
$raw = [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames

Write-Host "whoami: $(whoami)"
$key = [BackupRestoreKey]::Open($sub)
try {
    if ($Variant -eq 'restore') {
        if (-not (Test-Path $Backup)) { Write-Host 'nothing to restore'; exit 0 }
        $saved = Import-Clixml $Backup
        foreach ($n in $key.GetValueNames()) {
            if (-not $saved.Contains($n)) { $key.DeleteValue($n) }
        }
        foreach ($n in $saved.Keys) {
            # Import-Clixml returns arrays as ArrayList, which SetValue refuses.
            # (Not a switch: its output would unroll them into Object[] again.)
            $kind = [Microsoft.Win32.RegistryValueKind]$saved[$n].Kind
            if ($kind -eq 'MultiString') { [string[]]$data = @($saved[$n].Data) }
            elseif ($kind -eq 'Binary') { [byte[]]$data = @($saved[$n].Data) }
            else { $data = $saved[$n].Data }
            $key.SetValue($n, $data, $kind)
            Remove-Variable data
        }
        Write-Host "restored HKLM\$sub"
        Show $key
        exit 0
    }

    if (-not (Test-Path $Backup)) {
        New-Item -ItemType Directory -Force (Split-Path $Backup) | Out-Null
        $saved = [ordered]@{}
        foreach ($n in $key.GetValueNames()) {
            $saved[$n] = @{ Kind = [string]$key.GetValueKind($n); Data = $key.GetValue($n, $null, $raw) }
        }
        $saved | Export-Clixml $Backup
        Write-Host "saved $($saved.Count) values to $Backup"
    }

    $sz = [Microsoft.Win32.RegistryValueKind]::String
    switch ($Variant) {
        'sfx' { $key.SetValue("$P,5", $Clsid, $sz) }
        'sfx_mfx' { $key.SetValue("$P,5", $Clsid, $sz); $key.SetValue("$P,6", $Clsid, $sz) }
        'csfx' {
            $old = @($key.GetValue("$P,13")) | Where-Object { $_ -and $_ -ne $Clsid }
            $key.SetValue("$P,13", [string[]](@($Clsid) + $old), [Microsoft.Win32.RegistryValueKind]::MultiString)
        }
    }
    Show $key
} finally {
    $key.Dispose()
}
