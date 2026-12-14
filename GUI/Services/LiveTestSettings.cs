using System;
using System.IO;
using System.Text.Json;

namespace EqualizerGUI.Services;

/// <summary>
/// What the Measure &amp; Test tab remembers between runs. Deliberately *not*
/// the playback level: that always starts at <see cref="LiveTestSafety.DefaultAcousticDb"/>,
/// so a loud level left over from a previous session can never be the first
/// thing that plays.
/// </summary>
public sealed class LiveTestSettings
{
    public string PythonPath { get; set; } = "";
    public string CurveGenDir { get; set; } = "";
    public string ResultsRoot { get; set; } = "";
    public string EqApoConfigDir { get; set; } = "";
    public string OutputDevice { get; set; } = "";
    public string InputDevice { get; set; } = "";
    /// <summary>The input the microphone is on, 1-based.</summary>
    public int InChannel { get; set; } = 1;
    public string LoopbackDevice { get; set; } = "";
    public string MicCalPath { get; set; } = "";
    public string TargetCurvePath { get; set; } = "";
    /// <summary>The in-repo APO's preset file; empty means where the APO looks
    /// (<see cref="ApoPresetFile.DefaultPath"/>). Tests point it at a temp folder.</summary>
    public string ApoPresetPath { get; set; } = "";
    public int Takes { get; set; } = 3;
    /// <summary>Silence recorded before each take (s), for the background noise (capture --silence).</summary>
    public double SilenceS { get; set; } = LiveTestService.DefaultSilenceS;
    /// <summary>The noise threshold (dB SNR) below which the fit leaves a frequency alone
    /// (--min-snr of capture's report, eqapo and autoeq); 0 = ignore the noise recording.</summary>
    public double MinSnrDb { get; set; } = LiveTestService.DefaultMinSnrDb;
    public int SmoothingIndex { get; set; } = 3;
    /// <summary>What the tests run through: "daemon" (eq-daemon, the default
    /// since 2026-12-04: the output device is its source, <see cref="DaemonSink"/>
    /// the DAC it renders to) or "eqapo" (Equalizer APO's config.txt).</summary>
    public string Engine { get; set; } = "daemon";
    public string DaemonSink { get; set; } = "";
    public int DaemonLatencyMs { get; set; } = 40;
    /// <summary>eq-daemon's binary; empty = found next to the GUI (dist\bin).</summary>
    public string DaemonExe { get; set; } = "";

    public static string DefaultPath =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                     "SystemEqualizer", "livetest-settings.json");

    public static LiveTestSettings Load(string? path = null)
    {
        path ??= DefaultPath;
        try
        {
            if (File.Exists(path))
                return JsonSerializer.Deserialize<LiveTestSettings>(File.ReadAllText(path)) ?? new();
        }
        catch (Exception ex) when (ex is IOException or JsonException or UnauthorizedAccessException)
        {
            // A corrupt settings file must not stop the GUI from starting.
        }
        return new LiveTestSettings();
    }

    public void Save(string? path = null)
    {
        path ??= DefaultPath;
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllText(path, JsonSerializer.Serialize(this, new JsonSerializerOptions { WriteIndented = true }));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            // Best effort: losing the remembered device is not worth an error dialog.
        }
    }
}

/// <summary>Playback levels, in dBFS of the sweep. Python enforces the hard cap again.</summary>
public static class LiveTestSafety
{
    /// <summary>Where the acoustic level starts every time the GUI opens.</summary>
    public const double DefaultAcousticDb = -30.0;
    public const double MinAcousticDb = -60.0;
    /// <summary>Hard cap for anything played into a speaker (livetest.py ACOUSTIC_MAX_AMP).
    /// -3 dBFS since 2026-12-14 (was -6), so quiet speakers can be measured at a usable level.</summary>
    public const double MaxAcousticDb = -3.0;
    /// <summary>Above this the confirmation says, in capitals, that it is loud.</summary>
    public const double LoudAcousticDb = -20.0;

    /// <summary>LIVE_TEST_PLAN.md: L2.1 at -40 dBFS, L2.2/L2.3 at -26 dBFS, L2.4 at 0 dBFS.</summary>
    public const double LoopbackBypassDb = -40.0;
    public const double LoopbackCurveDb = -26.0;
    public const double LoopbackFullScaleDb = 0.0;

    public static double ClampAcoustic(double db) => Math.Clamp(db, MinAcousticDb, MaxAcousticDb);

    /// <summary>dBFS -> linear amplitude, rounded so the argument stays readable in the log.</summary>
    public static double ToAmp(double db) => Math.Round(Math.Pow(10.0, db / 20.0), 5);
}

/// <summary>Finds the repo's CurveGen folder and venv when the settings do not name them.</summary>
public static class ToolLocator
{
    /// <summary>Walks up from <paramref name="start"/> to the folder holding CurveGen/tools/livetest.py.</summary>
    public static string? FindCurveGenDir(string? start = null)
    {
        var dir = new DirectoryInfo(start ?? AppContext.BaseDirectory);
        while (dir is not null)
        {
            var candidate = Path.Combine(dir.FullName, "CurveGen");
            if (File.Exists(Path.Combine(candidate, "tools", "livetest.py"))) return candidate;
            dir = dir.Parent;
        }
        return null;
    }

    /// <summary>The repo's .venv python (TEST_PLAN.md 0.2), else "python" on PATH.</summary>
    public static string FindPython(string? curveGenDir)
    {
        if (curveGenDir is not null)
        {
            var root = Directory.GetParent(curveGenDir)?.FullName;
            foreach (var rel in new[] { Path.Combine(".venv", "Scripts", "python.exe"), Path.Combine(".venv", "bin", "python") })
            {
                if (root is null) break;
                var p = Path.Combine(root, rel);
                if (File.Exists(p)) return p;
            }
        }
        return OperatingSystem.IsWindows() ? "python.exe" : "python3";
    }

    /// <summary>Equalizer APO's config folder: its registry value, read only, else the default install path.</summary>
    public static string FindEqApoConfigDir()
    {
        if (OperatingSystem.IsWindows())
        {
            try
            {
                using var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SOFTWARE\EqualizerAPO");
                if (key?.GetValue("ConfigPath") is string p && !string.IsNullOrWhiteSpace(p)) return p;
            }
            catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException) { }
        }
        return @"C:\Program Files\EqualizerAPO\config";
    }

    public static string DefaultResultsRoot() =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "SystemEqualizer", "LiveTests");
}
