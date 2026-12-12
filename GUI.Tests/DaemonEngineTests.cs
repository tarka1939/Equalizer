using EqualizerGUI.Models;
using EqualizerGUI.Services;
using EqualizerGUI.ViewModels;
using Xunit;

namespace EqualizerGUI.Tests;

/// <summary>Records launches; never starts a process.</summary>
/// <summary>The Run key, in memory.</summary>
public sealed class FakeAutostart : IAutostart
{
    public string? Command { get; private set; }
    public int Writes { get; private set; }
    public void Set(string? command) { Command = command; Writes++; }
}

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
/// the pipe; Equalizer APO, if installed, is bypassed for the session the way
/// its own test session does it (config.txt backed up, an empty live_test.txt)
/// and put back when it ends -- it equalises every device it is on, so left
/// alone it equalised the daemon's DAC on top. Fakes only: no process, no
/// pipe, nothing plays.
/// </summary>
public sealed class DaemonEngineTests : IDisposable
{
    private readonly TempDir _tmp = new();
    private readonly FakeDialogs _dialogs = new() { Answer = true };
    private readonly FakeRunner _runner = new();
    private readonly FakeDaemonHost _host = new();
    private readonly FakeDaemon _daemon = new();
    private readonly FakeAutostart _autostart = new();
    /// <summary>A daemon this tab did not start is on the pipe (sign-in start).</summary>
    private bool _external;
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
        // The pipe answers while a daemon runs: one the fake host started, or an external one.
        vm.DaemonClientFactory = () => { _daemon.Connects = _host.IsRunning || _external; return _daemon; };
        vm.Autostart = _autostart;
        vm.OutputDevices.Add(_source);
        vm.OutputDevices.Add(_dac);
        vm.InputDevices.Add(_mic);
        vm.SelectedOutput = _source;
        vm.SelectedSink = _dac;
        vm.SelectedInput = _mic;
        return vm;
    }

    /// <summary>Equalizer APO bypassed for the session: the original backed up, config.txt only includes an empty test config.</summary>
    private void AssertApoBypassed()
    {
        Assert.Equal("Preamp: -1 dB\n", File.ReadAllText(Path.Combine(ApoDir, EqApoSession.BackupName)));
        Assert.DoesNotContain("Preamp: -1 dB", File.ReadAllText(Path.Combine(ApoDir, "config.txt")));
        Assert.Contains($"Include: {EqApoSession.TestName}", File.ReadAllText(Path.Combine(ApoDir, "config.txt")));
        Assert.StartsWith("# bypass", File.ReadAllText(Path.Combine(ApoDir, EqApoSession.TestName)));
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
        Assert.Contains(_dialogs.Asked, a => a.Title == "Start eq-daemon" && a.Message.Contains("Equalizer APO is installed"));
        AssertApoBypassed();
        Assert.Contains("Equalizer APO: bypassed", vm.SessionStatus);
    }

    [Fact]
    public async Task WithoutEqualizerApo_TheDaemonSessionCreatesNothingThere()
    {
        var vm = Vm();
        File.Delete(Path.Combine(ApoDir, "config.txt"));
        await vm.StartSessionAsync();
        Assert.Single(_host.Launches);
        Assert.Empty(Directory.GetFiles(ApoDir));
        await vm.RestoreAsync();
        Assert.Empty(Directory.GetFiles(ApoDir));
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
        Assert.Contains("curve", vm.AppliedStatus);
        AssertApoBypassed();                               // the daemon's curve, not Equalizer APO's on top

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
    public async Task SwitchingDuringASession_AsksToEndIt_ThenSwitches()
    {
        var vm = Vm();
        await vm.StartSessionAsync();
        _dialogs.Answer = false;                           // declined: nothing changes
        await vm.SwitchEngineAsync(0);
        Assert.True(vm.IsDaemonEngine);
        Assert.True(_host.IsRunning);
        Assert.Contains("still active", vm.StatusLine);

        _dialogs.Answer = true;
        await vm.SwitchEngineAsync(0);
        var asked = _dialogs.Asked.Last();
        Assert.Equal("Switch the engine under test", asked.Title);
        Assert.Contains("eq-daemon is stopped", asked.Message);
        Assert.Contains("config.txt is put back", asked.Message);
        Assert.False(vm.IsDaemonEngine);
        Assert.False(_host.IsRunning);
        AssertApoUntouched();                              // restored byte for byte

        vm.EngineIndex = 1;                                // no session: switches at once
        Assert.True(vm.IsDaemonEngine);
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

    [Fact]
    public void EqDaemonIsTheDefaultEngine()
    {
        Assert.Equal("daemon", new LiveTestSettings().Engine);
        var vm = new MeasureViewModel(_dialogs, _runner, a => a(), Path.Combine(_tmp.Path, "fresh.json"), _host);
        Assert.True(vm.IsDaemonEngine);
    }

    [Fact]
    public async Task AppliedCurve_IsSavedBesideTheSettings_ForTheNextStart()
    {
        var vm = Vm();
        CurveTools();
        await vm.StartSessionAsync();
        vm.BeforeIrs["L"] = Path.Combine(_tmp.Path, "before_L_take1.wav");
        await vm.GenerateCurveAsync();
        await vm.ApplyCurveAsync();
        Assert.Equal(Path.Combine(_tmp.Path, "daemon_preset.json"), vm.DaemonPresetPath);
        Assert.True(File.Exists(vm.DaemonPresetPath));
        Assert.Equal(-3.0, EnginePreset.Load(vm.DaemonPresetPath).PreampDb);
        await vm.RestoreAsync();
        Assert.True(File.Exists(vm.DaemonPresetPath));      // stopping keeps it
    }

    [Fact]
    public async Task SignIn_IsAddedOnlyAfterConfirming_WithTheRoutingTheSavedCurveAndALog()
    {
        var vm = Vm();
        _dialogs.Answer = false;
        await vm.ToggleSignInAsync();
        Assert.Equal(0, _autostart.Writes);
        Assert.False(vm.StartsAtSignIn);

        _dialogs.Answer = true;
        await vm.ToggleSignInAsync();
        var cmd = _autostart.Command!;
        Assert.True(vm.StartsAtSignIn);
        Assert.Contains("Run key", _dialogs.Asked.Last().Message);
        Assert.Contains($"--source \"{_source.Name}\"", cmd);
        Assert.Contains($"--sink \"{_dac.Name}\"", cmd);
        Assert.Contains($"--preset {Quote(vm.DaemonPresetPath)}", cmd);
        Assert.Contains($"--log {Quote(vm.DaemonLogPath)}", cmd);
        Assert.EndsWith("--wait-for-devices --detach", cmd);
        Assert.Empty(_host.Launches);                         // nothing started now
        AssertApoUntouched();

        await vm.ToggleSignInAsync();                         // and off again
        Assert.Null(_autostart.Command);
        Assert.False(vm.StartsAtSignIn);
    }

    private static string Quote(string p) => DaemonAutostart.Quote(p);

    [Fact]
    public async Task SignIn_RefusesTheSameDeviceAsSourceAndDac()
    {
        var vm = Vm();
        vm.SelectedSink = _source;
        await vm.ToggleSignInAsync();
        Assert.Equal(0, _autostart.Writes);
        Assert.Contains("must differ", vm.StatusLine);
    }

    [Fact]
    public void Quote_IsWhatTheWindowsCommandLineReadsBack()
    {
        Assert.Equal("plain", DaemonAutostart.Quote("plain"));
        Assert.Equal("\"Speakers (MAYA44 USB)\"", DaemonAutostart.Quote("Speakers (MAYA44 USB)"));
        Assert.Equal("\"C:\\a b\\\\\"", DaemonAutostart.Quote("C:\\a b\\"));   // a trailing backslash is doubled
        Assert.Throws<ArgumentException>(() => DaemonAutostart.Quote("a\"b"));
    }

    [Fact]
    public async Task ARunningDaemon_IsTakenOver_NotStartedTwice_AndHandedBackWithTheSavedCurve()
    {
        var vm = Vm();
        _external = true;
        File.WriteAllText(vm.DaemonPresetPath, FakePresetJson);
        await vm.StartSessionAsync();
        Assert.Empty(_host.Launches);
        Assert.Contains("already running", _dialogs.Asked.Last().Message);
        Assert.Equal(false, _daemon.Enabled);                 // bypassed for the session
        Assert.True(vm.DaemonSessionActive);

        await vm.RestoreAsync();
        Assert.Equal(0, _host.Stops);                         // not ours to stop
        Assert.Equal(true, _daemon.Enabled);
        Assert.Equal(-2.0, _daemon.Preamp);                   // the saved curve went back
        Assert.False(vm.DaemonSessionActive);
        Assert.Contains("keeps running", vm.StatusLine);
    }

    [Fact]
    public async Task ARunningDaemon_NotTakenOver_StartsNothing()
    {
        var vm = Vm();
        _external = true;
        _dialogs.Answer = false;
        await vm.StartSessionAsync();
        Assert.Empty(_host.Launches);
        Assert.Null(_daemon.Enabled);
        Assert.False(vm.DaemonSessionActive);
    }

    private const string FakePresetJson = """
        {"version": 2, "name": "saved", "preamp_db": -2.0, "filters": [
          {"type": "PK", "fc": 500.0, "q": 1.0, "gain_db": -2.0}]}
        """;
}
