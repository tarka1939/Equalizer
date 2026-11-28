using System.Text.Json;
using EqualizerGUI.Services;

namespace EqualizerGUI.Tests;

/// <summary>A temp folder per test, removed afterwards.</summary>
public sealed class TempDir : IDisposable
{
    public string Path { get; } = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "eqgui-tests-" + Guid.NewGuid().ToString("N"));
    public TempDir() => Directory.CreateDirectory(Path);
    public string Sub(params string[] parts)
    {
        var p = System.IO.Path.Combine(new[] { Path }.Concat(parts).ToArray());
        Directory.CreateDirectory(p);
        return p;
    }
    public void Dispose()
    {
        try { Directory.Delete(Path, recursive: true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
    }
}

/// <summary>
/// Stands in for the Python tools. Nothing is ever started: each call is
/// recorded, and <see cref="Behaviour"/> decides what the "tool" wrote.
/// </summary>
public sealed class FakeRunner : IProcessRunner
{
    public List<ProcessRequest> Calls { get; } = new();
    public Func<ProcessRequest, ProcessResult> Behaviour { get; set; } = r => WriteReport(r, "info");

    public Task<ProcessResult> RunAsync(ProcessRequest request, Action<string>? onLine, CancellationToken ct)
    {
        Calls.Add(request);
        ct.ThrowIfCancellationRequested();
        return Task.FromResult(Behaviour(request));
    }

    public static string? Arg(ProcessRequest r, string name)
    {
        var a = r.Arguments;
        for (int i = 0; i < a.Count - 1; i++) if (a[i] == name) return a[i + 1];
        return null;
    }

    /// <summary>Write a minimal schema-valid report where --json points, as livetest.py does.</summary>
    public static ProcessResult WriteReport(ProcessRequest r, string verdict, object? data = null,
                                            Dictionary<string, string>? files = null, int exit = 0)
    {
        var path = Arg(r, "--json") ?? throw new InvalidOperationException("no --json in the call");
        var report = new Dictionary<string, object?>
        {
            ["schema"] = "eq-livetest-report/1", ["kind"] = r.Arguments.Count > 1 ? r.Arguments[1] : "",
            ["title"] = "fake", ["verdict"] = verdict, ["summary"] = new[] { "fake run" },
            ["criteria"] = Array.Empty<object>(), ["plots"] = Array.Empty<object>(),
            ["files"] = files ?? new Dictionary<string, string>(), ["data"] = data ?? new { },
        };
        File.WriteAllText(path, JsonSerializer.Serialize(report));
        return new ProcessResult(exit, "PROGRESS 1/1 fake\n", "", false);
    }
}

/// <summary>Answers every confirmation with <see cref="Answer"/> and records the questions.</summary>
public sealed class FakeDialogs : IDialogService
{
    public bool Answer { get; set; }
    public List<(string Title, string Message, bool Loud)> Asked { get; } = new();
    public Task<bool> ConfirmAsync(string title, string message, string confirmText = "Play", bool loud = false)
    {
        Asked.Add((title, message, loud));
        return Task.FromResult(Answer);
    }
    public Task<string?> PickFileAsync(string title, params string[] patterns) => Task.FromResult<string?>(null);
    public Task<string?> PickFolderAsync(string title) => Task.FromResult<string?>(null);
}
