using EqualizerGUI.Models;
using EqualizerGUI.Services;
using Xunit;

namespace EqualizerGUI.Tests;

public class EqApoSessionTests
{
    private static (TempDir t, EqApoSession s) Make(string original = "Preamp: -3 dB\nInclude: mine.txt\n")
    {
        var t = new TempDir();
        File.WriteAllText(Path.Combine(t.Path, "config.txt"), original);
        return (t, new EqApoSession(t.Path));
    }

    [Fact]
    public void Begin_BacksUp_AndIncludesTestFile()
    {
        var (t, s) = Make();
        using var _ = t;
        s.Begin();
        Assert.True(s.IsActive);
        Assert.Equal("Preamp: -3 dB\nInclude: mine.txt\n", File.ReadAllText(s.BackupPath));
        Assert.Contains("Include: live_test.txt", File.ReadAllText(s.ConfigPath));
        Assert.StartsWith("# bypass", File.ReadAllText(s.TestPath));
    }

    [Fact]
    public void Begin_Twice_NeverOverwritesTheBackup()
    {
        var (t, s) = Make("ORIGINAL\n");
        using var _ = t;
        s.Begin();
        s.Begin();
        Assert.Equal("ORIGINAL\n", File.ReadAllText(s.BackupPath));
    }

    [Fact]
    public void Restore_PutsTheOriginalBack_ByteForByte()
    {
        var (t, s) = Make("Preamp: -6 dB\r\nFilter: ON PK Fc 100 Hz Gain 3 dB Q 1\r\n");
        using var _ = t;
        s.Begin();
        s.WriteTestConfig("Filter: ON PK Fc 1000 Hz Gain -3 dB Q 1\n");
        s.Restore();
        Assert.False(s.IsActive);
        Assert.Equal("Preamp: -6 dB\r\nFilter: ON PK Fc 100 Hz Gain 3 dB Q 1\r\n", File.ReadAllText(s.ConfigPath));
        Assert.False(File.Exists(s.TestPath));
    }

    [Fact]
    public void WriteWithoutSession_Throws_AndTouchesNothing()
    {
        var (t, s) = Make();
        using var _ = t;
        Assert.Throws<InvalidOperationException>(() => s.WriteTestConfig("x"));
        Assert.False(File.Exists(s.TestPath));
    }

    [Fact]
    public void Begin_WithoutConfigFolder_Throws()
    {
        using var t = new TempDir();
        var s = new EqApoSession(Path.Combine(t.Path, "missing"));
        Assert.Throws<InvalidOperationException>(() => s.Begin());
    }
}

public class SafetyTests
{
    [Theory]
    [InlineData(-100, -60)]
    [InlineData(-30, -30)]
    [InlineData(0, -3)]
    [InlineData(6, -3)]
    [InlineData(-4, -4)]
    public void Acoustic_IsClamped(double input, double expected) =>
        Assert.Equal(expected, LiveTestSafety.ClampAcoustic(input));

    [Fact]
    public void ToAmp_MatchesDb()
    {
        Assert.Equal(1.0, LiveTestSafety.ToAmp(0), 5);
        Assert.Equal(0.03162, LiveTestSafety.ToAmp(-30), 4);
        Assert.Equal(-3.0, LiveTestSafety.MaxAcousticDb);
        // livetest.py accepts its cap plus half a rounding step: 0.707946 + 0.000005.
        Assert.True(LiveTestSafety.ToAmp(LiveTestSafety.MaxAcousticDb) <= 0.707951);
    }

    [Fact]
    public void Default_IsQuiet() => Assert.True(LiveTestSafety.DefaultAcousticDb <= -30);
}

public class ReportTests
{
    // The shape tools/report.py writes (eq-livetest-report/1).
    private const string Sample = """
    {"schema": "eq-livetest-report/1", "kind": "compare", "title": "Correction result",
     "verdict": "fail", "summary": ["L: RMS 2.10 -> 1.70 dB"],
     "criteria": [{"id": "L3.2", "text": "RMS below 1.61 dB", "value": 1.7, "threshold": 1.61, "unit": "dB", "pass": false},
                  {"id": "L3.4", "text": "beats graphic", "value": null, "threshold": null, "unit": "dB", "pass": null}],
     "plots": [{"title": "L", "x_label": "Hz", "y_label": "dB", "log_x": true,
                "series": [{"name": "before", "x": [20, 1000, 20000], "y": [1.0, null, -2.0], "style": "dashed"}],
                "hlines": [{"y": 0, "label": "flat"}]}],
     "files": {"take1": "C:/x/before_L_take1.wav", "none": null},
     "data": {"L": {"rms_after_db": 1.7}, "devices": [{"name": "Speakers", "kind": "output", "channels": 2, "mix_rate": 48000}]}}
    """;

    [Fact]
    public void Parses_PythonReport()
    {
        var r = LiveTestReport.Parse(Sample);
        Assert.True(r.IsFail);
        Assert.Equal(2, r.Criteria.Count);
        Assert.Equal("FAIL", r.Criteria[0].Badge);
        Assert.Equal("info", r.Criteria[1].Badge);
        Assert.Null(r.Plots[0].Series[0].Y[1]);
        Assert.True(r.Plots[0].LogX);
        Assert.Equal("C:/x/before_L_take1.wav", r.FilePath("take1"));
        Assert.Null(r.FilePath("none"));
        Assert.Equal(1.7, r.DataNumber("L", "rms_after_db"));
        var dev = Assert.Single(AudioDevice.FromReport(r));
        Assert.Equal(48000, dev.MixRate);
        Assert.True(dev.IsOutput);
    }

    [Fact]
    public void ErrorReport_Serialises()
    {
        var e = LiveTestReport.Error("x", "X", new[] { "boom" });
        Assert.True(e.IsError);
        var back = LiveTestReport.Parse(System.Text.Json.JsonSerializer.Serialize(e));
        Assert.Contains("boom", back.Summary);
    }
}

public class ResultsStoreTests
{
    [Fact]
    public async Task RunsRoundTrip_ThroughTheSessionFolder()
    {
        using var t = new TempDir();
        var runner = new FakeRunner();
        var svc = new LiveTestService(runner, () => new ToolPaths("python.exe", t.Path), new ResultsStore(t.Path));
        var a = await svc.L2ConfigsAsync(CancellationToken.None);
        var b = (await svc.ListDevicesAsync(CancellationToken.None)).Run;
        var loaded = ResultsStore.LoadSession(svc.Store.SessionDir);
        Assert.Equal(2, loaded.Count);
        Assert.Equal(a.Folder, loaded[0].Folder);
        Assert.Equal(b.Folder, loaded[1].Folder);
        Assert.Equal("INFO", loaded[1].Verdict);
        Assert.Contains("> python.exe", loaded[1].Log);
    }

    [Fact]
    public void DamagedRun_IsShownAsError_NotDropped()
    {
        using var t = new TempDir();
        var run = t.Sub("s", "01-000000-x");
        File.WriteAllText(Path.Combine(run, ResultsStore.ReportName), "{not json");
        var e = Assert.Single(ResultsStore.LoadSession(Path.Combine(t.Path, "s")));
        Assert.True(e.Report.IsError);
    }
}

public class LiveTestServiceTests
{
    private static (TempDir, FakeRunner, LiveTestService) Make()
    {
        var t = new TempDir();
        var runner = new FakeRunner();
        var svc = new LiveTestService(runner, () => new ToolPaths("py.exe", Path.Combine(t.Path, "CurveGen")),
                                      new ResultsStore(Path.Combine(t.Path, "results")));
        return (t, runner, svc);
    }

    [Fact]
    public async Task Capture_BuildsTheExpectedArguments()
    {
        var (t, runner, svc) = Make();
        using var _ = t;
        var run = await svc.CaptureAsync("before", "Spk", "Mic", 0.03162, "L", 3, "cal.txt", 6, null, CancellationToken.None);
        var call = Assert.Single(runner.Calls);
        Assert.Equal("py.exe", call.FileName);
        Assert.EndsWith("livetest.py", call.Arguments[0]);
        Assert.Equal("capture", call.Arguments[1]);
        Assert.Equal("0.03162", FakeRunner.Arg(call, "--amp"));
        Assert.Equal("L", FakeRunner.Arg(call, "--channel"));
        Assert.Equal("3", FakeRunner.Arg(call, "--takes"));
        Assert.Equal("cal.txt", FakeRunner.Arg(call, "--mic-cal"));
        Assert.Equal("6", FakeRunner.Arg(call, "--smoothing"));
        Assert.Equal("2", FakeRunner.Arg(call, "--silence"));       // the defaults
        Assert.Equal("10", FakeRunner.Arg(call, "--min-snr"));
        Assert.StartsWith(run.Folder, FakeRunner.Arg(call, "--prefix"));
        Assert.Equal(Path.Combine(run.Folder, "report.json"), FakeRunner.Arg(call, "--json"));
    }

    [Fact]
    public async Task NoReport_BecomesAnError_CarryingStderr()
    {
        var (t, runner, svc) = Make();
        using var _ = t;
        runner.Behaviour = _ => new ProcessResult(1, "", "Traceback...\nModuleNotFoundError: No module named 'soundcard'\n", false);
        var run = await svc.LevelCheckAsync("Spk", "Mic", 0.03, "L", null, CancellationToken.None);
        Assert.True(run.Report.IsError);
        Assert.Contains(run.Report.Summary, l => l.Contains("soundcard"));
        Assert.True(File.Exists(Path.Combine(run.Folder, "report.json")));
        Assert.True(File.Exists(Path.Combine(run.Folder, "run.json")));
    }

    [Fact]
    public async Task PythonMissing_SaysToCheckThePath()
    {
        var (t, runner, svc) = Make();
        using var _ = t;
        runner.Behaviour = _ => new ProcessResult(-1, "", "", false, "The system cannot find the file specified");
        var (run, devices) = await svc.ListDevicesAsync(CancellationToken.None);
        Assert.True(run.Report.IsError);
        Assert.Empty(devices);
        Assert.Contains(run.Report.Summary, l => l.Contains("Python path"));
    }

    [Fact]
    public async Task Cancelled_IsReported()
    {
        var (t, runner, svc) = Make();
        using var _ = t;
        runner.Behaviour = _ => new ProcessResult(-1, "", "", true);
        var run = await svc.LevelCheckAsync("Spk", "Mic", 0.03, "L", null, CancellationToken.None);
        Assert.True(run.Report.IsError);
        Assert.Contains(run.Report.Summary, l => l.Contains("Cancelled"));
    }

    [Fact]
    public async Task GenerateCurve_PerChannel_UsesChannelInputs_ThenPredicts()
    {
        var (t, runner, svc) = Make();
        using var _ = t;
        runner.Behaviour = r =>
        {
            if (r.Arguments.Contains("curvegen.cli"))
            {
                File.WriteAllText(FakeRunner.Arg(r, "--output")!, "Filter: ON PK Fc 100 Hz Gain -3 dB Q 1\n");
                return new ProcessResult(0, "", "", false);
            }
            return FakeRunner.WriteReport(r, "info", files: new() { ["config"] = FakeRunner.Arg(r, "--config")! });
        };
        var irs = new Dictionary<string, string> { ["R"] = "r.wav", ["L"] = "l.wav" };
        var run = await svc.GenerateCurveAsync(irs, new CurveOptions("parametric", false, 12, true), null, 6, null, CancellationToken.None);
        Assert.Equal(2, runner.Calls.Count);
        var gen = runner.Calls[0];
        Assert.Equal("parametric", FakeRunner.Arg(gen, "--mode"));
        Assert.Contains("L=l.wav", gen.Arguments);
        Assert.Contains("R=r.wav", gen.Arguments);
        Assert.Contains("--match-channels", gen.Arguments);
        Assert.Equal("predict", runner.Calls[1].Arguments[1]);
        Assert.EndsWith("curve.txt", run.Report.FilePath("config"));
    }

    [Fact]
    public async Task GenerateCurve_WithATarget_PassesItToTheCurveAndThePrediction_NotHarman()
    {
        var (t, runner, svc) = Make();
        using var _ = t;
        runner.Behaviour = r =>
        {
            if (r.Arguments.Contains("curvegen.cli"))
            {
                File.WriteAllText(FakeRunner.Arg(r, "--output")!, "Filter: ON PK Fc 100 Hz Gain -3 dB Q 1\n");
                return new ProcessResult(0, "", "", false);
            }
            return FakeRunner.WriteReport(r, "info", files: new() { ["config"] = FakeRunner.Arg(r, "--config")! });
        };
        var irs = new Dictionary<string, string> { ["L"] = "l.wav" };
        await svc.GenerateCurveAsync(irs, new CurveOptions("parametric", true, 12, false, "house.txt"),
                                     null, 6, null, CancellationToken.None);
        Assert.Equal("house.txt", FakeRunner.Arg(runner.Calls[0], "--target"));
        Assert.DoesNotContain("--harman", runner.Calls[0].Arguments);   // CurveGen refuses both
        Assert.Equal("house.txt", FakeRunner.Arg(runner.Calls[1], "--target"));
    }

    [Fact]
    public void TargetArgs_TargetWins_ThenHarman_ThenNothing()
    {
        Assert.Equal(new[] { "--target", "t.txt" }, LiveTestService.TargetArgs("t.txt", true));
        Assert.Equal(new[] { "--harman", "--harman-blend", "1" }, LiveTestService.TargetArgs(" ", true));   // the full curve
        Assert.Equal(new[] { "--harman", "--harman-blend", "0.5" }, LiveTestService.TargetArgs(null, true, 0.5));
        Assert.Equal(new[] { "--harman", "--harman-blend", "1" }, LiveTestService.TargetArgs(null, true, 7));
        Assert.Empty(LiveTestService.TargetArgs(null, false));
    }

    [Fact]
    public async Task GenerateCurve_Failure_ShowsCurvegenStderr()
    {
        var (t, runner, svc) = Make();
        using var _ = t;
        runner.Behaviour = _ => new ProcessResult(1, "", "ValueError: bad wav\n", false);
        var run = await svc.GenerateCurveAsync(new Dictionary<string, string> { ["L"] = "l.wav" },
            new CurveOptions("graphic", false, 12, false), null, 6, null, CancellationToken.None);
        Assert.True(run.Report.IsError);
        Assert.Contains(run.Report.Summary, l => l.Contains("bad wav"));
        Assert.Single(runner.Calls);
    }

    [Fact]
    public async Task Loopback_KeepsACopyOfTheExpectation()
    {
        var (t, runner, svc) = Make();
        using var _ = t;
        var cfg = Path.Combine(t.Path, "synthetic.txt");
        File.WriteAllText(cfg, "Preamp: -6 dB\n");
        var run = await svc.LoopbackAsync("L2.2", "Spk", cfg, 0.05, null, CancellationToken.None);
        var call = Assert.Single(runner.Calls);
        Assert.EndsWith("loopback.py", call.Arguments[0]);
        Assert.Equal(Path.Combine(run.Folder, "expected_config.txt"), FakeRunner.Arg(call, "--expect"));
        Assert.Equal("0.05", FakeRunner.Arg(call, "--amp"));
    }
}
