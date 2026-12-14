using System.Text.Json;

namespace EqualizerGUI.Services;

/// <summary>
/// The test session for this repo's own Windows APO (<c>Equalizer.dll</c>),
/// the way <see cref="EqApoSession"/> is Equalizer APO's: the APO's preset
/// file (<see cref="ApoPresetFile"/>, polled every 250 ms) is copied aside,
/// replaced by a flat preset (bypass), then by each curve under test, and put
/// back at the end.
///
/// The copy *is* the session marker, beside the preset, so a session survives
/// a closed GUI and <see cref="Begin"/> never overwrites it (a second Begin
/// after a crash must not replace the user's curve with the session's flat
/// one). With no preset there at the start, an empty marker file says so, and
/// <see cref="Restore"/> takes the session's preset away again. Nothing the
/// user owns is deleted: the session's last preset is moved into the folder
/// the caller names.
/// </summary>
public sealed class ApoSession
{
    public const string BackupSuffix = ".pre-live-test";
    public const string NoneSuffix = ".pre-live-test.none";
    public const string BypassName = "bypass (live test session)";

    public ApoSession(string presetPath) => PresetPath = presetPath;

    public string PresetPath { get; }
    public string BackupPath => PresetPath + BackupSuffix;
    /// <summary>The session started with no preset file (the APO played its built-in curve).</summary>
    public string NonePath => PresetPath + NoneSuffix;
    public bool IsActive => File.Exists(BackupPath) || File.Exists(NonePath);

    public string Describe() => IsActive
        ? $"Windows APO test session ACTIVE: {PresetPath} is the session's; " +
          (File.Exists(BackupPath) ? $"the original is saved as {Path.GetFileName(BackupPath)}" : "there was none before (built-in curve)")
        : $"No test session: the Windows APO plays {(File.Exists(PresetPath) ? PresetPath : "its built-in curve (no preset file)")}";

    /// <summary>Save the preset there now (or that there was none) and make the APO flat.</summary>
    public string Begin()
    {
        if (IsActive) return "A Windows APO test session is already active: " + Describe();
        Directory.CreateDirectory(Path.GetDirectoryName(PresetPath)!);
        if (File.Exists(PresetPath)) File.Copy(PresetPath, BackupPath);
        else File.WriteAllText(NonePath, "");
        SetBypass();
        return $"Windows APO test session started: {PresetPath} is flat now" +
               (File.Exists(BackupPath) ? $"; the original is saved as {Path.GetFileName(BackupPath)}." : ".");
    }

    /// <summary>A version-2 preset with no filters and 0 dB: the APO passes the sound through.</summary>
    public void SetBypass() => Write(JsonSerializer.Serialize(new
    {
        version = 2,
        name = BypassName,
        preamp_db = 0.0,
        filters = Array.Empty<object>(),
        description = "Flat: the GUI's Measure & Test session (bypass).",
    }, new JsonSerializerOptions { WriteIndented = true }));

    /// <summary>Make <paramref name="presetFile"/> (a version-2 preset) the one under test.</summary>
    public void Apply(string presetFile) => Write(File.ReadAllText(presetFile));

    /// <summary>
    /// End the session: the original preset back (or none, as at the start),
    /// the session's own last preset moved into <paramref name="keepDir"/>.
    /// </summary>
    public string Restore(string keepDir)
    {
        if (!IsActive) return "No Windows APO test session is active.";
        if (File.Exists(PresetPath))
        {
            Directory.CreateDirectory(keepDir);
            File.Move(PresetPath, Path.Combine(keepDir, "apo_preset.session.json"), overwrite: true);
        }
        if (File.Exists(BackupPath))
        {
            File.Move(BackupPath, PresetPath);
            return $"Windows APO: the original {Path.GetFileName(PresetPath)} is back.";
        }
        File.Delete(NonePath);   // the session's own marker
        return "Windows APO: no preset file again, as before the session (built-in curve).";
    }

    // Through a sibling and a rename, so the APO's 250 ms poll never reads half a file.
    private void Write(string text)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(PresetPath)!);
        var part = PresetPath + ".part";
        File.WriteAllText(part, text);
        File.Move(part, PresetPath, overwrite: true);
    }
}
