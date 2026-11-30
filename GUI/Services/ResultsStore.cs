using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;
using EqualizerGUI.Models;

namespace EqualizerGUI.Services;

/// <summary>run.json: what was run, when, and how it ended. Written next to
/// report.json and log.txt in every run folder.</summary>
public sealed class RunManifest
{
    [JsonPropertyName("kind")]      public string Kind { get; set; } = "";
    [JsonPropertyName("title")]     public string Title { get; set; } = "";
    [JsonPropertyName("started")]   public DateTime Started { get; set; }
    [JsonPropertyName("finished")]  public DateTime Finished { get; set; }
    [JsonPropertyName("exit_code")] public int ExitCode { get; set; }
    [JsonPropertyName("cancelled")] public bool Cancelled { get; set; }
    [JsonPropertyName("verdict")]   public string Verdict { get; set; } = "";
    [JsonPropertyName("command")]   public List<string> Command { get; set; } = new();
}

/// <summary>A run as the history list shows it, live or reopened from disk.</summary>
public sealed class RunEntry
{
    public required string Folder { get; init; }
    public required RunManifest Manifest { get; init; }
    public required LiveTestReport Report { get; init; }
    public string Log { get; init; } = "";

    public string Title => Report.Title is { Length: > 0 } t ? t : Manifest.Title;
    public string Verdict => Report.Verdict.ToUpperInvariant();
    public string When => Manifest.Started.ToString("HH:mm:ss", CultureInfo.InvariantCulture);
    public string Display => $"{When}  {Verdict,-5}  {Title}";
}

/// <summary>
/// Results on disk: one folder per session (timestamped), one numbered
/// subfolder per run with everything the run wrote -- WAVs, configs,
/// report.json, run.json, log.txt -- so any run can be reopened and its
/// plots redrawn later, without the GUI having to remember anything.
/// </summary>
public sealed class ResultsStore
{
    public const string ReportName = "report.json";
    public const string ManifestName = "run.json";
    public const string LogName = "log.txt";

    public string Root { get; }
    public string SessionDir { get; private set; }

    public ResultsStore(string root, string? sessionDir = null)
    {
        Root = root;
        SessionDir = sessionDir ?? "";
    }

    public string EnsureSession()
    {
        if (string.IsNullOrEmpty(SessionDir) || !Directory.Exists(SessionDir))
            SessionDir = NewSession();
        return SessionDir;
    }

    public string NewSession()
    {
        var name = DateTime.Now.ToString("yyyyMMdd-HHmmss", CultureInfo.InvariantCulture);
        var dir = Path.Combine(Root, name);
        for (int i = 2; Directory.Exists(dir); i++) dir = Path.Combine(Root, $"{name}-{i}");
        Directory.CreateDirectory(dir);
        SessionDir = dir;
        return dir;
    }

    public void OpenSession(string dir)
    {
        if (!Directory.Exists(dir)) throw new DirectoryNotFoundException(dir);
        SessionDir = dir;
    }

    public string CreateRunDir(string kind)
    {
        var session = EnsureSession();
        int n = Directory.GetDirectories(session).Length + 1;
        string safe = new(kind.Select(c => char.IsLetterOrDigit(c) || c == '-' ? c : '-').ToArray());
        var dir = Path.Combine(session, $"{n:00}-{DateTime.Now:HHmmss}-{safe}");
        Directory.CreateDirectory(dir);
        return dir;
    }

    private static readonly JsonSerializerOptions Indented = new() { WriteIndented = true };

    public static void WriteManifest(string runDir, RunManifest m) =>
        File.WriteAllText(Path.Combine(runDir, ManifestName), JsonSerializer.Serialize(m, Indented));

    /// <summary>Every run in a session folder, oldest first. Folders that are
    /// not runs, or whose files are damaged, are reported as error entries
    /// rather than dropped silently.</summary>
    public static List<RunEntry> LoadSession(string sessionDir)
    {
        var list = new List<RunEntry>();
        foreach (var dir in Directory.GetDirectories(sessionDir).OrderBy(d => d, StringComparer.Ordinal))
        {
            var entry = LoadRun(dir);
            if (entry is not null) list.Add(entry);
        }
        return list;
    }

    public static RunEntry? LoadRun(string dir)
    {
        var manifestPath = Path.Combine(dir, ManifestName);
        var reportPath = Path.Combine(dir, ReportName);
        if (!File.Exists(manifestPath) && !File.Exists(reportPath)) return null;
        RunManifest manifest;
        try { manifest = JsonSerializer.Deserialize<RunManifest>(File.ReadAllText(manifestPath)) ?? new(); }
        catch (Exception ex) when (ex is IOException or JsonException)
        {
            manifest = new RunManifest { Title = Path.GetFileName(dir), Started = Directory.GetCreationTime(dir) };
        }
        LiveTestReport report;
        try { report = LiveTestReport.Load(reportPath); }
        catch (Exception ex) when (ex is IOException or JsonException)
        {
            report = LiveTestReport.Error(manifest.Kind, manifest.Title,
                new[] { $"report.json missing or unreadable in {dir}: {ex.Message}" });
        }
        var logPath = Path.Combine(dir, LogName);
        return new RunEntry
        {
            Folder = dir, Manifest = manifest, Report = report,
            Log = File.Exists(logPath) ? File.ReadAllText(logPath) : "",
        };
    }
}
