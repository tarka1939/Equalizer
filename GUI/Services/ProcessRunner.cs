using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace EqualizerGUI.Services;

public sealed record ProcessRequest(string FileName, IReadOnlyList<string> Arguments, string WorkingDirectory);

public sealed record ProcessResult(int ExitCode, string Stdout, string Stderr, bool Cancelled, string? StartError = null)
{
    public bool Started => StartError is null;
}

/// <summary>Runs a child process. An interface so view-model and service tests
/// can stand in for Python without starting anything (or playing anything).</summary>
public interface IProcessRunner
{
    /// <param name="onLine">Called (on a worker thread) for every stdout and stderr line as it arrives.</param>
    Task<ProcessResult> RunAsync(ProcessRequest request, Action<string>? onLine, CancellationToken ct);
}

public sealed class ProcessRunner : IProcessRunner
{
    public async Task<ProcessResult> RunAsync(ProcessRequest request, Action<string>? onLine, CancellationToken ct)
    {
        var psi = new ProcessStartInfo
        {
            FileName = request.FileName,
            WorkingDirectory = request.WorkingDirectory,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };
        // ArgumentList quotes each argument itself: device names and paths
        // with spaces ("Zestaw mikrofonow", "Program Files") stay one argument.
        foreach (var a in request.Arguments) psi.ArgumentList.Add(a);
        // Progress lines must arrive as they are printed, not when the pipe
        // buffer fills; and the tools print ASCII, so UTF-8 is just a superset.
        psi.Environment["PYTHONUNBUFFERED"] = "1";
        psi.Environment["PYTHONIOENCODING"] = "utf-8:replace";

        var stdout = new StringBuilder();
        var stderr = new StringBuilder();
        using var proc = new Process { StartInfo = psi, EnableRaisingEvents = true };
        proc.OutputDataReceived += (_, e) =>
        {
            if (e.Data is null) return;
            lock (stdout) stdout.AppendLine(e.Data);
            onLine?.Invoke(e.Data);
        };
        proc.ErrorDataReceived += (_, e) =>
        {
            if (e.Data is null) return;
            lock (stderr) stderr.AppendLine(e.Data);
            onLine?.Invoke(e.Data);
        };

        try
        {
            if (!proc.Start())
                return new ProcessResult(-1, "", "", false, $"could not start {request.FileName}");
        }
        catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            return new ProcessResult(-1, "", "", false, $"could not start {request.FileName}: {ex.Message}");
        }
        proc.BeginOutputReadLine();
        proc.BeginErrorReadLine();

        bool cancelled = false;
        try
        {
            await proc.WaitForExitAsync(ct).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            cancelled = true;
            // The whole tree: python may have children, and a sweep must stop
            // now, not when the take ends.
            try { proc.Kill(entireProcessTree: true); } catch (InvalidOperationException) { }
            try { await proc.WaitForExitAsync(CancellationToken.None).WaitAsync(TimeSpan.FromSeconds(5)).ConfigureAwait(false); }
            catch (TimeoutException) { }
        }
        // WaitForExitAsync returns once the pipes hit EOF, so both buffers are complete.
        string o, e2;
        lock (stdout) o = stdout.ToString();
        lock (stderr) e2 = stderr.ToString();
        int code = proc.HasExited ? proc.ExitCode : -1;
        return new ProcessResult(code, o, e2, cancelled);
    }
}
