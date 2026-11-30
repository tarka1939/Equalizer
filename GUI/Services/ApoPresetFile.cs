using System;
using System.IO;

namespace EqualizerGUI.Services;

/// <summary>
/// The in-repo Windows APO's preset file (<c>%ProgramData%\SystemEqualizer\apo_preset.json</c>,
/// <c>Equalizer::DefaultPresetPath()</c>). The APO reads it at every stream
/// lock and polls it every 250 ms while locked, so writing it changes what
/// the device plays within about a second (<c>ARCHITECTURE.md</c> §3).
///
/// Nothing here deletes a file: a file this replaces or removes is moved
/// into the run folder the caller names first, so the previous curve can
/// always be put back by hand. The new file goes in through a sibling and a
/// rename, so the APO never reads half of it.
/// </summary>
public sealed class ApoPresetFile
{
    public const string PreviousName = "apo_preset.previous.json";

    public ApoPresetFile(string path) => Path = path;

    public string Path { get; }

    public bool Exists => File.Exists(Path);

    /// <summary>Where the APO looks, as it computes it (ProgramData, else C:\ProgramData).</summary>
    public static string DefaultPath()
    {
        var pd = Environment.GetEnvironmentVariable("ProgramData");
        if (string.IsNullOrWhiteSpace(pd)) pd = @"C:\ProgramData";
        return System.IO.Path.Combine(pd, "SystemEqualizer", "apo_preset.json");
    }

    /// <summary>
    /// Put <paramref name="preset"/> in place. A file already there is moved to
    /// <paramref name="backupDir"/>/<see cref="PreviousName"/> first; the path
    /// of that copy is returned (null when there was none).
    /// </summary>
    public string? Install(string preset, string backupDir)
    {
        var dir = System.IO.Path.GetDirectoryName(Path)!;
        Directory.CreateDirectory(dir);
        string? previous = null;
        if (File.Exists(Path))
        {
            previous = System.IO.Path.Combine(backupDir, PreviousName);
            File.Copy(Path, previous, overwrite: true);
        }
        var part = Path + ".part";
        File.Copy(preset, part, overwrite: true);
        File.Move(part, Path, overwrite: true);
        return previous;
    }

    /// <summary>
    /// Take the file away (the APO goes back to its built-in curve), moving it
    /// to <paramref name="backupDir"/>/<see cref="PreviousName"/>. Returns that
    /// path, or null when there was no file.
    /// </summary>
    public string? Remove(string backupDir)
    {
        if (!File.Exists(Path)) return null;
        var previous = System.IO.Path.Combine(backupDir, PreviousName);
        File.Move(Path, previous, overwrite: true);
        return previous;
    }

    /// <summary>
    /// Whether <c>Equalizer.dll</c> is in the machine's APO catalog
    /// (<c>HKCR\AudioEngine\AudioProcessingObjects\{CLSID_Equalizer}</c>,
    /// <c>RegistryUtil::kApoCatalogKey</c>), read only. Null where it cannot be
    /// told (not Windows, or the key unreadable). Being in the catalog does not
    /// mean an endpoint uses it: that is the FxProperties step of
    /// <c>LIVE_TEST_PLAN.md</c> L4.
    /// </summary>
    public static bool? IsApoRegistered()
    {
        if (!OperatingSystem.IsWindows()) return null;
        try
        {
            using var key = Microsoft.Win32.Registry.ClassesRoot.OpenSubKey(
                @"AudioEngine\AudioProcessingObjects\{8E259F55-B32B-4FB8-8995-5965798B2C08}");
            return key is not null;
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException)
        {
            return null;
        }
    }
}
