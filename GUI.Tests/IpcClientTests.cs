using System.Diagnostics;
using EqualizerGUI.Models;
using EqualizerGUI.Services;
using Xunit;

namespace EqualizerGUI.Tests;

/// <summary>
/// The real <see cref="IpcClient"/> against the real eq-daemon, started with
/// --no-audio (no device is opened) on a pipe / socket of the test's own
/// (--ipc), so a daemon already running is never touched. Opt-in: runs only
/// when EQGUI_DAEMON names the eq-daemon binary (build.ps1 -Test sets it);
/// otherwise each test returns at once.
/// </summary>
public sealed class IpcClientTests : IDisposable
{
    private readonly Process? _daemon;
    private readonly string _endpoint;

    public IpcClientTests()
    {
        _endpoint = OperatingSystem.IsWindows()
            ? "eq-daemon-guitest-" + Guid.NewGuid().ToString("N")[..8]
            : Path.Combine(Path.GetTempPath(), "eq-guitest-" + Guid.NewGuid().ToString("N")[..8] + ".sock");
        var exe = Environment.GetEnvironmentVariable("EQGUI_DAEMON");
        if (string.IsNullOrEmpty(exe) || !File.Exists(exe)) return;
        var ipc = OperatingSystem.IsWindows() ? @"\\.\pipe\" + _endpoint : _endpoint;
        var psi = new ProcessStartInfo(exe) { UseShellExecute = false, RedirectStandardOutput = true, CreateNoWindow = true };
        psi.ArgumentList.Add("--no-audio");
        psi.ArgumentList.Add("--ipc");
        psi.ArgumentList.Add(ipc);
        _daemon = Process.Start(psi);
    }

    public void Dispose()
    {
        if (_daemon is { HasExited: false }) { _daemon.Kill(); _daemon.WaitForExit(5000); }
        _daemon?.Dispose();
    }

    private async Task<IpcClient?> Connect()
    {
        if (_daemon is null) return null;
        for (int i = 0; i < 100; i++)
        {
            var c = new IpcClient(_endpoint);
            if (await c.ConnectAsync()) return c;
            c.Dispose();
            await Task.Delay(50);
        }
        throw new Xunit.Sdk.XunitException("eq-daemon did not start listening");
    }

    [Fact]
    public async Task TheGuiTalksToTheDaemon_OverItsPipe_WhenConfigured()
    {
        using var c = await Connect();
        if (c is null) return;
        Assert.True(c.IsSupported && c.IsConnected);
        Assert.True(await c.SetPreampAsync(-5.5));
        Assert.True(await c.SetFiltersAsync(new[] { new EqFilter("PK", 1000, 2, -3) }));
        var s = await c.GetStateAsync();
        Assert.NotNull(s);
        Assert.Equal(-5.5, s!.PreampDb);
        Assert.Equal("filters", s.Curve);
        Assert.Single(s.Filters);
        Assert.False(s.Running);                     // --no-audio
    }

    [Fact]
    public async Task AFir_StatedForAnotherRate_IsRefusedByTheDaemon()
    {
        using var c = await Connect();
        if (c is null) return;
        var s = await c.GetStateAsync();
        int rate = (int)Math.Round(s!.SampleRate);
        Assert.False(await c.SetFirAsync(new[] { 1.0, 0.0 }, rate == 44100 ? 48000 : 44100));
        Assert.Equal(0, (await c.GetStateAsync())!.FirLength);
        Assert.True(await c.SetFirAsync(new[] { 1.0, 0.0 }, rate));
        Assert.Equal(2, (await c.GetStateAsync())!.FirLength);
    }

    [Fact]
    public async Task NoDaemon_IsAFailedConnect_NotAnException()
    {
        using var c = new IpcClient("eq-daemon-nobody-" + Guid.NewGuid().ToString("N")[..8]);
        Assert.False(await c.ConnectAsync());
        Assert.False(c.IsConnected);
        Assert.Null(await c.GetStateAsync());
    }
}
