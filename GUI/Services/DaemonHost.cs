using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace EqualizerGUI.Services;

/// <summary>
/// Starts and stops eq-daemon for the Measure &amp; Test tab's "eq-daemon"
/// engine. On Windows the daemon equalises whatever is played to its
/// <c>--source</c> endpoint and renders it to its <c>--sink</c> (the DAC);
/// see daemon/wasapi_backend.h. An interface so GUI.Tests never starts it.
/// </summary>
public interface IDaemonHost : IDisposable
{
    bool IsRunning { get; }
    /// <summary>The daemon's output so far (what it printed), newest last.</summary>
    string Log { get; }
    /// <summary>
    /// Start the daemon and wait until it listens on its pipe and audio flows
    /// (get_state running). Returns null on success, else why it failed (the
    /// daemon is stopped again then).
    /// </summary>
    Task<string?> StartAsync(DaemonLaunch launch, CancellationToken ct);
    void Stop();
}

/// <summary>What to start: the binary, the routing, and (tests) another pipe.</summary>
public sealed record DaemonLaunch(string Exe, string Source, string Sink, int LatencyMs = 40,
                                  bool SourceIsInput = false, string? Endpoint = null)
{
    public IReadOnlyList<string> Arguments()
    {
        var a = new List<string> { "--source", Source, "--sink", Sink, "--latency-ms", LatencyMs.ToString() };
        if (SourceIsInput) a.Add("--source-input");
        if (!string.IsNullOrEmpty(Endpoint)) a.AddRange(new[] { "--ipc", @"\\.\pipe\" + Endpoint });
        return a;
    }
}

public sealed class DaemonHost : IDaemonHost
{
    private Process? _proc;
    private readonly StringBuilder _log = new();
    private readonly Func<string?, IDaemonClient> _client;

    /// <param name="client">Connects to the daemon (endpoint, null = default); tests pass a fake.</param>
    public DaemonHost(Func<string?, IDaemonClient>? client = null)
    {
        _client = client ?? (e => new IpcClient(e));
    }

    public bool IsRunning => _proc is { HasExited: false };

    public string Log { get { lock (_log) return _log.ToString(); } }

    /// <summary>eq-daemon next to the GUI (dist\bin beside dist\GUI), else the repo's build.</summary>
    public static string? FindDaemon(string? start = null)
    {
        var exe = OperatingSystem.IsWindows() ? "eq-daemon.exe" : "eq-daemon";
        var dir = new DirectoryInfo(start ?? AppContext.BaseDirectory);
        while (dir is not null)
        {
            foreach (var rel in new[] { Path.Combine("bin", exe), Path.Combine("dist", "bin", exe),
                                        Path.Combine("build", "msvc", "daemon", exe) })
            {
                var p = Path.Combine(dir.FullName, rel);
                if (File.Exists(p)) return p;
            }
            dir = dir.Parent;
        }
        return null;
    }

    public async Task<string?> StartAsync(DaemonLaunch launch, CancellationToken ct)
    {
        if (IsRunning) return null;
        if (!File.Exists(launch.Exe)) return $"eq-daemon not found: {launch.Exe}";
        lock (_log) _log.Clear();
        var psi = new ProcessStartInfo(launch.Exe)
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
        };
        foreach (var a in launch.Arguments()) psi.ArgumentList.Add(a);
        var proc = new Process { StartInfo = psi, EnableRaisingEvents = true };
        void Line(object? _, DataReceivedEventArgs e) { if (e.Data is not null) lock (_log) _log.AppendLine(e.Data); }
        proc.OutputDataReceived += Line;
        proc.ErrorDataReceived += Line;
        try { proc.Start(); }
        catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            proc.Dispose();
            return $"could not start {launch.Exe}: {ex.Message}";
        }
        proc.BeginOutputReadLine();
        proc.BeginErrorReadLine();
        _proc = proc;

        // Up when it answers on its pipe and says audio is flowing; down if it
        // exits first (a device name that matches nothing, say).
        var deadline = DateTime.UtcNow + TimeSpan.FromSeconds(10);
        while (DateTime.UtcNow < deadline && !ct.IsCancellationRequested)
        {
            if (proc.HasExited) break;
            using (var c = _client(launch.Endpoint))
            {
                if (await c.ConnectAsync(ct) && await c.GetStateAsync(ct) is { Running: true }) return null;
            }
            try { await Task.Delay(200, ct); } catch (OperationCanceledException) { break; }
        }
        var why = proc.HasExited ? $"eq-daemon exited (code {proc.ExitCode})"
                : ct.IsCancellationRequested ? "cancelled" : "eq-daemon did not start streaming within 10 s";
        Stop();
        var tail = string.Join("\n", Log.Split('\n', StringSplitOptions.RemoveEmptyEntries).TakeLast(8));
        return tail.Length > 0 ? $"{why}:\n{tail}" : why;
    }

    public void Stop()
    {
        var p = _proc;
        _proc = null;
        if (p is null) return;
        try
        {
            // The streams are released by Windows when the process goes; the
            // daemon holds nothing else (no config file, no registry).
            if (!p.HasExited) { p.Kill(entireProcessTree: true); p.WaitForExit(5000); }
        }
        catch (InvalidOperationException) { }
        p.Dispose();
    }

    public void Dispose() => Stop();
}
