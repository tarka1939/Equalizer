using System.Text.Json;
using EqualizerGUI.Models;
using EqualizerGUI.Services;
using EqualizerGUI.ViewModels;
using Xunit;

namespace EqualizerGUI.Tests;

/// <summary>
/// The safety rules of the Measure &amp; Test tab. Every test here runs
/// against <see cref="FakeRunner"/>: no process starts, nothing plays.
/// </summary>
public class MeasureViewModelTests : IDisposable
{
    private readonly TempDir _t = new();
    private readonly FakeRunner _runner = new();
    private readonly FakeDialogs _dialogs = new();
    private readonly string _apo;

    public MeasureViewModelTests()
    {
        _apo = _t.Sub("apo");
        File.WriteAllText(Path.Combine(_apo, "config.txt"), "ORIGINAL\n");
        var settings = new LiveTestSettings
        {
            PythonPath = "py.exe", CurveGenDir = _t.Sub("CurveGen"), ResultsRoot = _t.Sub("results"),
            EqApoConfigDir = _apo, OutputDevice = "Spk", InputDevice = "Mic", LoopbackDevice = "Spk",
            Engine = "eqapo",
        };
        settings.Save(SettingsPath);
    }

    private string SettingsPath => Path.Combine(_t.Path, "settings.json");

    private MeasureViewModel Vm() =>
        new(_dialogs, _runner, a => a(), SettingsPath) { ReloadDelay = TimeSpan.Zero };

    public void Dispose() => _t.Dispose();

    [Fact]
    public void Startup_RunsNothing_AndStartsQuiet()
    {
        var vm = Vm();
        Assert.Empty(_runner.Calls);
        Assert.Empty(_dialogs.Asked);
        Assert.Equal(LiveTestSafety.DefaultAcousticDb, vm.LevelDb);
        Assert.Equal("Spk", vm.SelectedOutput?.Name);
    }

    [Fact]
    public void Level_IsCapped()
    {
        var vm = Vm();
        vm.LevelDb = 0;
        Assert.Equal(LiveTestSafety.MaxAcousticDb, vm.LevelDb);
        vm.LevelDb = -200;
        Assert.Equal(LiveTestSafety.MinAcousticDb, vm.LevelDb);
    }

    [Fact]
    public async Task LevelCheck_Declined_PlaysNothing()
    {
        var vm = Vm();
        _dialogs.Answer = false;
        await vm.LevelCheckAsync();
        Assert.Single(_dialogs.Asked);
        Assert.Empty(_runner.Calls);
    }

    [Fact]
    public async Task LevelCheck_Confirmed_PassesTheShownLevel()
    {
        var vm = Vm();
        _dialogs.Answer = true;
        vm.LevelDb = -40;
        await vm.LevelCheckAsync();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("0.01", FakeRunner.Arg(call, "--amp"));
        Assert.Contains("-40.0 dBFS", _dialogs.Asked[0].Message);
        Assert.Contains("Spk", _dialogs.Asked[0].Message);
    }

    [Fact]
    public async Task LoudLevel_IsFlaggedInTheConfirmation()
    {
        var vm = Vm();
        _dialogs.Answer = false;
        vm.LevelDb = -10;
        await vm.LevelCheckAsync();
        Assert.True(_dialogs.Asked[0].Loud);
    }

    [Fact]
    public async Task MeasureLR_AsksBeforeEachChannel_AndStopsOnDecline()
    {
        var vm = Vm();
        new EqApoSession(_apo).Begin();
        vm.EqApoConfigDir = _apo; // re-read the live_test.txt label
        vm.ChannelIndex = 2; // L then R (a stereo device)
        int asked = 0;
        _dialogs.Answer = true;
        _runner.Behaviour = r =>
        {
            asked++;
            _dialogs.Answer = false; // decline the second channel
            return FakeRunner.WriteReport(r, "pass", files: new() { ["take1"] = FakeRunner.Arg(r, "--prefix") + "_take1.wav" });
        };
        await vm.MeasureAsync("before");
        Assert.Equal(1, asked);
        Assert.Equal(2, _dialogs.Asked.Count);
        Assert.Equal("L", FakeRunner.Arg(_runner.Calls[0], "--channel"));
    }

    [Fact]
    public async Task MeasureFourSpeakers_MeasuresL_R_RL_RR_InTurn()
    {
        var vm = Vm();
        new EqApoSession(_apo).Begin();
        vm.EqApoConfigDir = _apo;
        vm.SelectedOutput = new AudioDevice("Spk", "output", 4, 48000, 4);
        vm.ChannelIndex = 5; // L, R, RL, RR
        vm.InChannelIndex = 2;
        _dialogs.Answer = true;
        _runner.Behaviour = r =>
            FakeRunner.WriteReport(r, "pass", files: new() { ["take1"] = FakeRunner.Arg(r, "--prefix") + "_take1.wav" });
        await vm.MeasureAsync("before");
        Assert.Equal(new[] { "L", "R", "RL", "RR" }, _runner.Calls.Select(c => FakeRunner.Arg(c, "--channel")));
        Assert.Equal(new[] { "L", "R", "RL", "RR" }, vm.BeforeIrs.Keys.OrderBy(k => k.Length).ThenBy(k => k));
        Assert.All(_runner.Calls, c => Assert.Equal("3", FakeRunner.Arg(c, "--in-channel")));
    }

    [Fact]
    public void ChannelMenu_FollowsWhatTheOutputOpensWith()
    {
        var vm = Vm();
        Assert.DoesNotContain(vm.ChannelOptions, o => o.StartsWith("RL"));
        vm.SelectedOutput = new AudioDevice("Quad", "output", 4, 48000, 4);
        Assert.Contains(vm.ChannelOptions, o => o.StartsWith("RL"));
        vm.ChannelIndex = 1;                                   // R
        // Reports 4, but Windows has it as stereo: only what opens is offered,
        // and the chosen position is kept.
        vm.SelectedOutput = new AudioDevice("Quad", "output", 4, 48000, 2);
        Assert.DoesNotContain(vm.ChannelOptions, o => o.StartsWith("RL"));
        Assert.Equal(new[] { "R" }, vm.SelectedChannels);
    }

    [Fact]
    public async Task Loopback_WithoutSession_DoesNothing()
    {
        var vm = Vm();
        _dialogs.Answer = true;
        await vm.LoopbackAsync("L2.1");
        Assert.Empty(_runner.Calls);
        Assert.False(File.Exists(Path.Combine(_apo, "live_test.txt")));
    }

    [Fact]
    public async Task FullScaleLoopback_Declined_PlaysNothing_ButTheWarningIsLoud()
    {
        var vm = Vm();
        new EqApoSession(_apo).Begin();
        _runner.Behaviour = r => FakeRunner.WriteReport(r, "info", files: new()
        {
            ["synthetic"] = WriteConfig("synthetic.txt"), ["bypass"] = WriteConfig("bypass.txt"),
        });
        _dialogs.Answer = false;
        await vm.LoopbackAsync("L2.4");
        Assert.Single(_runner.Calls); // l2configs only: writes files, plays nothing
        Assert.Equal("l2configs", _runner.Calls[0].Arguments[1]);
        Assert.True(_dialogs.Asked.Single().Loud);
        Assert.Contains("DISCONNECT", _dialogs.Asked.Single().Message);
    }

    [Fact]
    public async Task Session_StartAndRestore_LeaveTheOriginalIntact()
    {
        var vm = Vm();
        _dialogs.Answer = true;
        await vm.StartSessionAsync();
        Assert.Contains("Include: live_test.txt", File.ReadAllText(Path.Combine(_apo, "config.txt")));
        await vm.RestoreAsync();
        Assert.Equal("ORIGINAL\n", File.ReadAllText(Path.Combine(_apo, "config.txt")));
        Assert.Empty(_runner.Calls);
    }

    [Fact]
    public async Task Session_Declined_ChangesNothing()
    {
        var vm = Vm();
        _dialogs.Answer = false;
        await vm.StartSessionAsync();
        Assert.Equal("ORIGINAL\n", File.ReadAllText(Path.Combine(_apo, "config.txt")));
        Assert.False(new EqApoSession(_apo).IsActive);
    }

    [Fact]
    public async Task ReopenedSession_ShowsItsRuns()
    {
        var vm = Vm();
        await vm.RefreshDevicesAsync();
        var dir = Directory.GetDirectories(Path.Combine(_t.Path, "results")).Single();
        var vm2 = Vm();
        vm2.LoadSession(dir);
        Assert.Single(vm2.Runs);
        Assert.NotNull(vm2.SelectedRun);
    }

    [Fact]
    public async Task Capture_DefaultsToMls()
    {
        // The thesis advisor's preferred excitation (2026-12-04).
        var vm = Vm();
        _dialogs.Answer = true;
        Assert.Equal("mls", vm.Method);
        await vm.MeasureAsync("before");
        Assert.Equal("mls", FakeRunner.Arg(Assert.Single(_runner.Calls), "--method"));
        Assert.Contains("MLS", _dialogs.Asked.Last().Message);
    }

    [Fact]
    public async Task Capture_PassesTheChosenMethod()
    {
        var vm = Vm();
        _dialogs.Answer = true;
        vm.MethodIndex = 2;   // noise
        vm.NoiseIndex = 1;    // white
        vm.NoiseDur = 5;
        await vm.MeasureAsync("before"); // no session: first dialog is "measure anyway"
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("noise", FakeRunner.Arg(call, "--method"));
        Assert.Equal("white", FakeRunner.Arg(call, "--noise"));
        Assert.Equal("5", FakeRunner.Arg(call, "--noise-dur"));
        Assert.Contains("white noise", _dialogs.Asked.Last().Message);
        Assert.Contains("continuous", _dialogs.Asked.Last().Message);
    }

    [Fact]
    public async Task CompareMethods_Declined_PlaysNothing_Confirmed_PassesTheTickedMethods()
    {
        var vm = Vm();
        vm.CompareMls = false;
        _dialogs.Answer = false;
        await vm.CompareMethodsAsync();
        Assert.Empty(_runner.Calls);
        Assert.Contains("sweep + pink noise", _dialogs.Asked.Single().Message);

        _dialogs.Answer = true;
        await vm.CompareMethodsAsync();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("compare-methods", call.Arguments[1]);
        Assert.Equal("sweep,noise", FakeRunner.Arg(call, "--methods"));
        Assert.Null(FakeRunner.Arg(call, "--method"));
    }

    [Fact]
    public async Task CompareMethods_NoneTicked_DoesNothing()
    {
        var vm = Vm();
        vm.CompareSweep = vm.CompareMls = vm.CompareNoise = false;
        _dialogs.Answer = true;
        await vm.CompareMethodsAsync();
        Assert.Empty(_runner.Calls);
        Assert.Empty(_dialogs.Asked);
    }

    [Fact]
    public async Task GenerateCurve_DefaultsToParametricAutoEq()
    {
        var vm = Vm();
        Assert.Equal("parametric", vm.Mode);
        vm.BeforeIrs["L"] = "before_L_take1.wav";
        await vm.GenerateCurveAsync();
        Assert.Equal("parametric", FakeRunner.Arg(_runner.Calls[0], "--mode"));
        vm.ModeIndex = 1;
        Assert.Equal("graphic", vm.Mode);
    }

    [Fact]
    public async Task GenerateCurve_PassesTheFilterCeiling_ForParametricAndHybridOnly()
    {
        var vm = Vm();
        vm.BeforeIrs["L"] = "before_L_take1.wav";
        Assert.Equal(20, vm.FilterCount);                   // parametric's default
        await vm.GenerateCurveAsync();
        Assert.Equal("20", FakeRunner.Arg(_runner.Calls[0], "--filters"));

        vm.FilterCount = 12;                                // the user's ceiling is what is sent
        _runner.Calls.Clear();
        await vm.GenerateCurveAsync();
        Assert.Equal("12", FakeRunner.Arg(_runner.Calls[0], "--filters"));

        vm.ModeIndex = 2;                                   // hybrid: its own default, then the user's
        Assert.Equal(4, vm.FilterCount);
        vm.FilterCount = 6;
        _runner.Calls.Clear();
        await vm.GenerateCurveAsync();
        Assert.Equal("6", FakeRunner.Arg(_runner.Calls[0], "--filters"));

        foreach (var index in new[] { 1, 3, 4 })            // graphic, fir, inverse: no filter ceiling
        {
            vm.ModeIndex = index;
            Assert.False(vm.UsesFilters);
            _runner.Calls.Clear();
            await vm.GenerateCurveAsync();
            Assert.DoesNotContain("--filters", _runner.Calls[0].Arguments);
        }
        vm.FilterCount = 99;
        Assert.Equal(30, vm.FilterCount);
    }

    [Fact]
    public void CorrectRange_TypedValuesAreKeptExactly_AndStayAnOctaveApart()
    {
        var r = new FrequencyRange();
        r.LoHz = 35; r.HiHz = 250;                          // the numeric fields set Hz directly
        Assert.Equal((35, 250), r.Value);
        Assert.Equal("35 Hz - 250 Hz", r.Text);
        r.LoHz = 200;                                       // more than half the upper edge: clamped
        Assert.Equal(125, r.LoHz);
        r.HiHz = 100;                                       // less than twice the lower edge: clamped
        Assert.Equal(250, r.HiHz);
        r.HiHz = 50000;
        Assert.Equal(FrequencyRange.MaxHz, r.HiHz);
    }

    [Fact]
    public async Task GenerateCurve_FirModesRunAutoEq_WithTheRange_AndNeedOneChannel()
    {
        var vm = Vm();
        Assert.Equal((20, 300), vm.CorrectRange.Value);
        vm.BeforeIrs["L"] = "before_L_take1.wav";
        await vm.GenerateCurveAsync();                      // parametric: eqapo, with the range
        var call = Assert.Single(_runner.Calls);
        Assert.Contains("eqapo", call.Arguments);
        var i = call.Arguments.ToList().IndexOf("--correct-range");
        Assert.Equal(new[] { "20", "300" }, call.Arguments.Skip(i + 1).Take(2));

        foreach (var (index, mode) in new[] { (2, "hybrid"), (3, "fir"), (4, "inverse") })
        {
            _runner.Calls.Clear();
            vm.ModeIndex = index;
            Assert.Equal(mode, vm.Mode);
            vm.CorrectRange.Whole();
            await vm.GenerateCurveAsync();
            call = _runner.Calls[0];
            Assert.Contains("autoeq", call.Arguments);
            Assert.Equal(mode, FakeRunner.Arg(call, "--mode"));
            Assert.Equal("before_L_take1.wav", FakeRunner.Arg(call, "--ir"));
            Assert.NotNull(FakeRunner.Arg(call, "--eqapo"));
            Assert.NotNull(FakeRunner.Arg(call, "--preset"));
            Assert.Equal("20", FakeRunner.Arg(call, "--correct-range"));
        }

        // L and R: one curve cannot hold two; nothing runs.
        _runner.Calls.Clear();
        vm.BeforeIrs["R"] = "before_R_take1.wav";
        await vm.GenerateCurveAsync();
        Assert.Empty(_runner.Calls);
        Assert.Contains("fits one curve", vm.StatusLine);
    }

    [Fact]
    public async Task GenerateCurve_HarmanBlend_DefaultsToTheFullCurve_AndReachesTheCli()
    {
        var vm = Vm();
        Assert.Equal(1.0, vm.HarmanBlend);
        Assert.Equal("full Harman", vm.HarmanBlendText);
        vm.Harman = true;
        Assert.Contains("blend 1.00", vm.TargetStatus);
        vm.BeforeIrs["L"] = "before_L_take1.wav";
        await vm.GenerateCurveAsync();
        Assert.Equal("1", FakeRunner.Arg(_runner.Calls[0], "--harman-blend"));

        _runner.Calls.Clear();
        vm.HarmanBlend = 0.537;                                 // snapped to 0.01
        Assert.Equal(0.54, vm.HarmanBlend);
        Assert.Equal("54% of the way to Harman", vm.HarmanBlendText);
        await vm.GenerateCurveAsync();
        Assert.Equal("0.54", FakeRunner.Arg(_runner.Calls[0], "--harman-blend"));
        vm.HarmanBlend = -1;
        Assert.Equal("flat", vm.HarmanBlendText);
    }

    [Fact]
    public async Task GenerateCurve_WithAMissingTargetFile_RunsNothing()
    {
        var vm = Vm();
        vm.BeforeIrs["L"] = "before_L_take1.wav";
        vm.TargetPath = Path.Combine(_t.Path, "nope.txt");
        await vm.GenerateCurveAsync();
        Assert.Empty(_runner.Calls);
        Assert.Contains("not found", vm.TargetStatus);
    }

    [Fact]
    public async Task GenerateCurve_UsesTheTargetFile_AndTheSettingIsRemembered()
    {
        var target = Path.Combine(_t.Path, "house.txt");
        File.WriteAllText(target, "20 4\n1000 0\n20000 -4\n");
        var vm = Vm();
        vm.Harman = true;
        vm.TargetPath = target;
        Assert.Contains("Harman is ignored", vm.TargetStatus);
        vm.BeforeIrs["L"] = "before_L_take1.wav";
        await vm.GenerateCurveAsync();
        Assert.Equal(target, FakeRunner.Arg(_runner.Calls[0], "--target"));
        Assert.DoesNotContain("--harman", _runner.Calls[0].Arguments);

        // Busy() saves the settings before every run.
        Assert.Equal(target, Vm().TargetPath);
    }

    private string WriteConfig(string name)
    {
        var p = Path.Combine(_t.Path, name);
        File.WriteAllText(p, "Preamp: -6 dB\n");
        return p;
    }
}
