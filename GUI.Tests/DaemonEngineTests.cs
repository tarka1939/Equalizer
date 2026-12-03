using EqualizerGUI.Models;
using EqualizerGUI.Services;
using EqualizerGUI.ViewModels;
using Xunit;

namespace EqualizerGUI.Tests;

/// <summary>Records launches; never starts a process.</summary>
public sealed class FakeDaemonHost : IDaemonHost
{
    public List<DaemonLaunch> Launches { get; } = new();
    public int Stops { get; private set; }
    public string? FailWith { get; set; }
    public bool IsRunning { get; private set; }
    public string Log => "fake daemon log";
    public Task<string?> StartAsync(DaemonLaunch launch, CancellationToken ct)
    {
        Launches.Add(launch);
        IsRunning = FailWith is null;
        return Task.FromResult(FailWith);
    }
    public void Stop() { if (IsRunning) Stops++; IsRunning = false; }
    public void Dispose() => Stop();
}

/// <summary>
/// The Measure &amp; Test tab with eq-daemon as the engine under test: the
/// output device is the daemon's source, the sink its DAC; curves go over
/// the pipe; Equalizer APO's folder is never touched. Fakes only: no process,
/// no pipe, nothing plays.
/// </summary>
public sealed class DaemonEngineTests : IDisposable
{
    private readonly TempDir _tmp = new();
    private readonly FakeDialogs _dialogs = new() { Answer = true };
    private readonly FakeRunner _runner = new();
    private readonly FakeDaemonHost _host = new();
    private readonly FakeDaemon _daemon = new();
    private readonly AudioDevice _source = new("CABLE Input (VB-Audio Virtual Cable)", "output", 2, 48000);
    private readonly AudioDevice _dac = new("Speakers (MAYA44 USB)", "output", 4, 48000);
    private readonly AudioDevice _mic = new("Line (MAYA44 USB)", "input", 4, 48000);
    private string SettingsPath => Path.Combine(_tmp.Path, "settings.json");
    private string ApoDir => Path.Combine(_tmp.Path, "apo");

    public void Dispose() => _tmp.Dispose();

    private MeasureViewModel Vm(bool daemonEngine = true)
    {
        Directory.CreateDirectory(ApoDir);
        File.WriteAllText(Path.Combine(ApoDir, "config.txt"), "Preamp: -1 dB\n");
        var exe = Path.Combine(_tmp.Path, "eq-daemon.exe");
        File.WriteAllText(exe, "");
        new LiveTestSettings
        {
            ResultsRoot = _tmp.Sub("results"), EqApoConfigDir = ApoDir, PythonPath = "python", CurveGenDir = _tmp.Path,
            Engine = daemonEngine ? "daemon" : "eqapo", DaemonExe = exe,
        }.Save(SettingsPath);
        var vm = new MeasureViewModel(_dialogs, _runner, a => a(), SettingsPath, _host) { ReloadDelay = TimeSpan.Zero };
        vm.DaemonClientFactory = () => _daemon;
        vm.OutputDevices.Add(_source);
        vm.OutputDevices.Add(_dac);
        vm.InputDevices.Add(_mic);
        vm.SelectedOutput = _source;
        vm.SelectedSink = _dac;
        vm.SelectedInput = _mic;
        return vm;
    }

    private void AssertApoUntouched()
    {
        Assert.Equal(new[] { "config.txt" }, Directory.GetFiles(ApoDir).Select(Path.GetFileName).ToArray());
        Assert.Equal("Preamp: -1 dB\n", File.ReadAllText(Path.Combine(ApoDir, "config.txt")));
    }

    [Fact]
    public async Task StartSession_StartsTheDaemon_FromTheOutputDeviceToTheDac_Bypassed()
    {
        var vm = Vm();
        Assert.True(vm.IsDaemonEngine);
        await vm.StartSessionAsync();
        var l = Assert.Single(_host.Launches);
        Assert.Equal(_source.Name, l.Source);
        Assert.Equal(_dac.Name, l.Sink);
        Assert.Contains(_dialogs.Asked, a => a.Title == "Start eq-daemon" && a.Message.Contains(_dac.Name));
        Assert.Equal(false, _daemon.Enabled);
        Assert.Contains("running", vm.SessionStatus);
        AssertApoUntouched();
    }

    [Fact]
    public async Task StartSession_RefusesTheSameDeviceAsSourceAndDac()
    {
        var vm = Vm();
        vm.SelectedSink = _source;
        await vm.StartSessionAsync();
        Assert.Empty(_host.Launches);
        Assert.Contains("must differ", vm.StatusLine);
    }

    [Fact]
    public async Task StartSession_NotConfirmed_StartsNothing()
    {
        var vm = Vm();
        _dialogs.Answer = false;
        await vm.StartSessionAsync();
        Assert.Empty(_host.Launches);
    }

    [Fact]
    public async Task ADaemonThatFailsToStart_IsReported()
    {
        var vm = Vm();
        _host.FailWith = "eq-daemon exited (code 1):\n[WASAPI] Sink: no output device matches";
        await vm.StartSessionAsync();
        Assert.Contains("no output device matches", vm.StatusLine);
        Assert.False(_daemon.Connected);
    }

    [Fact]
    public async Task MeasureBefore_WithoutTheDaemonRunning_PlaysNothing()
    {
        var vm = Vm();
        await vm.MeasureAsync("before");
        Assert.Empty(_runner.Calls);
        Assert.Contains("not running", vm.StatusLine);
    }

    private void CurveTools()
    {
        _runner.Behaviour = r =>
        {
            var output = FakeRunner.Arg(r, "--output");
            if (output is not null)
            {
                File.WriteAllText(output, "Preamp: -3 dB\nFilter 1: ON PK Fc 1000.00 Hz Gain -3.00 dB Q 1.4100\n");
                File.WriteAllText(FakeRunner.Arg(r, "--preset")!,
                    "{\"version\":2,\"name\":\"curve\",\"preamp_db\":-3.0,\"filters\":[" +
                    "{\"type\":\"PK\",\"fc\":1000.0,\"q\":1.41,\"gain_db\":-3.0,\"enabled\":true}]}");
                return new ProcessResult(0, "", "", false);
            }
            var cfg = FakeRunner.Arg(r, "--config");
            return FakeRunner.WriteReport(r, "info", files: cfg is null ? null : new() { ["config"] = cfg });
        };
    }

    [Fact]
    public async Task ApplyCurve_SendsTheCurvesPresetOverThePipe_AndSwitchesTheEqOn()
    {
        var vm = Vm();
        CurveTools();
        await vm.StartSessionAsync();
        vm.BeforeIrs["L"] = Path.Combine(_tmp.Path, "before_L_take1.wav");
        await vm.GenerateCurveAsync();
        Assert.Contains(_runner.Calls, c => c.Arguments.Contains("--preset"));
        await vm.ApplyCurveAsync();
        Assert.Equal(-3.0, _daemon.Preamp);
        var f = Assert.Single(_daemon.Filters!);
        Assert.Equal(1000.0, f.Fc);
        Assert.Equal(true, _daemon.Enabled);
        Assert.Contains("curve", vm.SessionStatus);
        AssertApoUntouched();

        // ... and the loopback check judges the sink against that preset.
        await vm.LoopbackAsync("curve");
        var call = _runner.Calls.Last();
        Assert.Equal(_source.Name, FakeRunner.Arg(call, "--device"));
        Assert.Equal(_dac.Name, FakeRunner.Arg(call, "--record"));
        Assert.Contains("--daemon", call.Arguments);
        Assert.NotNull(FakeRunner.Arg(call, "--expect-preset"));
        Assert.Null(FakeRunner.Arg(call, "--expect"));
    }

    [Fact]
    public async Task Bypass_AndStop()
    {
        var vm = Vm();
        await vm.StartSessionAsync();
        await vm.BypassAsync();
        Assert.Equal(false, _daemon.Enabled);
        await vm.RestoreAsync();
        Assert.Equal(1, _host.Stops);
        Assert.False(_host.IsRunning);
        Assert.Contains("not running", vm.SessionStatus);
        AssertApoUntouched();
    }

    [Fact]
    public async Task TheEngineCannotBeSwitchedDuringASession()
    {
        var vm = Vm();
        await vm.StartSessionAsync();
        vm.EngineIndex = 0;
        Assert.True(vm.IsDaemonEngine);
        await vm.RestoreAsync();
        vm.EngineIndex = 0;
        Assert.False(vm.IsDaemonEngine);
    }

    [Fact]
    public async Task TheEngineAndTheDacAreRemembered()
    {
        var vm = Vm();
        vm.EngineIndex = 0;                                // Equalizer APO
        vm.SelectedSink = _dac;
        Assert.Equal("daemon", LiveTestSettings.Load(SettingsPath).Engine);   // not saved on every click...
        _dialogs.Answer = false;
        await vm.StartSessionAsync();                      // ... but when an action starts
        var saved = LiveTestSettings.Load(SettingsPath);
        Assert.Equal("eqapo", saved.Engine);
        Assert.Equal(_dac.Name, saved.DaemonSink);
    }
}
