using System;
using System.IO;
using System.Security.Cryptography;

namespace EqualizerGUI.Services;

/// <summary>
/// The test session in Equalizer APO's config folder, exactly as
/// LIVE_TEST_PLAN.md L2.2 does it by hand:
/// <code>
/// copy config.txt config.txt.pre-live-test
/// config.txt := "Include: live_test.txt"
/// </code>
/// and every test then writes the config under test to live_test.txt
/// (Equalizer APO reloads on save). <see cref="Restore"/> puts the original
/// back byte for byte and checks it by SHA-256.
///
/// The backup file *is* the session marker: while it exists a session is
/// active, and <see cref="Begin"/> never overwrites it -- a second Begin after
/// a crash must not replace the user's real config with the session's
/// one-line include. The folder is a parameter, never hard-coded; tests run
/// against a temp folder.
/// </summary>
public sealed class EqApoSession
{
    public const string ConfigName = "config.txt";
    public const string BackupName = "config.txt.pre-live-test";
    public const string TestName = "live_test.txt";
    public const string SessionHeader = "# LIVE TEST SESSION -- original saved as " + BackupName;

    public string ConfigDir { get; }
    public string ConfigPath => Path.Combine(ConfigDir, ConfigName);
    public string BackupPath => Path.Combine(ConfigDir, BackupName);
    public string TestPath => Path.Combine(ConfigDir, TestName);

    public EqApoSession(string configDir) => ConfigDir = configDir;

    public bool IsActive => File.Exists(BackupPath);

    public string Describe() =>
        !Directory.Exists(ConfigDir) ? $"Config folder not found: {ConfigDir}"
        : IsActive ? $"Test session ACTIVE: config.txt includes {TestName}; original saved as {BackupName}"
        : "No test session: Equalizer APO applies the user's own config.txt";

    /// <summary>Back up config.txt and point it at live_test.txt, which starts empty (bypass).</summary>
    public string Begin()
    {
        if (!Directory.Exists(ConfigDir))
            throw new InvalidOperationException($"Equalizer APO config folder not found: {ConfigDir}");
        if (IsActive)
            return $"Session already active (backup {BackupName} kept as it is).";
        if (!File.Exists(ConfigPath))
            throw new InvalidOperationException($"{ConfigPath} does not exist: is this Equalizer APO's config folder?");

        File.Copy(ConfigPath, BackupPath, overwrite: false);
        if (!SameBytes(ConfigPath, BackupPath))
        {
            File.Delete(BackupPath);
            throw new IOException("the backup of config.txt does not match the original; nothing was changed");
        }
        File.WriteAllText(TestPath, "# bypass: nothing applied\n");
        File.WriteAllText(ConfigPath, $"{SessionHeader}\nInclude: {TestName}\n");
        return $"Session started: {BackupName} saved, config.txt now includes {TestName} (bypass).";
    }

    /// <summary>Make <paramref name="configText"/> the config under test.</summary>
    public void WriteTestConfig(string configText)
    {
        if (!IsActive)
            throw new InvalidOperationException("No test session: start one first, so config.txt is backed up.");
        File.WriteAllText(TestPath, configText);
    }

    public void WriteTestConfigFrom(string sourcePath) => WriteTestConfig(File.ReadAllText(sourcePath));

    public void SetBypass() => WriteTestConfig("# bypass: nothing applied\n");

    /// <summary>Put the original config.txt back, verify it, and remove the session files.</summary>
    public string Restore()
    {
        if (!IsActive)
            return "No test session to restore: config.txt was not changed by this tool.";
        File.Copy(BackupPath, ConfigPath, overwrite: true);
        if (!SameBytes(BackupPath, ConfigPath))
            throw new IOException($"config.txt does not match {BackupName} after the copy; the backup was kept");
        var hash = Hash(ConfigPath);
        if (File.Exists(TestPath)) File.Delete(TestPath);
        File.Delete(BackupPath);
        return $"config.txt restored (SHA-256 {hash[..16]}... identical to the backup); session files removed.";
    }

    private static string Hash(string path)
    {
        using var s = File.OpenRead(path);
        return Convert.ToHexString(SHA256.HashData(s));
    }

    private static bool SameBytes(string a, string b) => Hash(a) == Hash(b);
}
