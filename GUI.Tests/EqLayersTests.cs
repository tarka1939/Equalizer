using System.Reactive.Linq;
using System.Globalization;
using System.Text.Json.Nodes;
using EqualizerGUI.Models;
using EqualizerGUI.Services;
using EqualizerGUI.ViewModels;
using Xunit;

namespace EqualizerGUI.Tests;

/// <summary>
/// The EQ tab: project JSON editing, the eq-curvegen autoeq / layers calls it
/// makes, and Apply going only through the test session. FakeRunner stands in
/// for Python; nothing starts and nothing plays.
/// </summary>
public class EqLayersTests : IDisposable
{
    private readonly TempDir _t = new();
    private readonly FakeRunner _runner = new();
    private readonly FakeDialogs _dialogs = new();
    private readonly string _apo, _results;

    private const string FakeConfig = "Preamp: -3.00 dB\n\n# Auto-EQ (best fit to the measurement)\nFilter: ON PK Fc 120.00 Hz Gain -6.00 dB Q 2.00\n";

    /// <summary>The same chain as `layers --preset` writes it (version 2).</summary>
    private const string FakePreset = """
        {"version": 2, "name": "project", "preamp_db": -3.0, "filters": [
          {"type": "PK", "fc": 120.0, "q": 2.0, "gain_db": -6.0, "enabled": true},
          {"type": "PK", "fc": 2500.0, "q": 4.0, "gain_db": 3.0, "enabled": false},
          {"type": "LSC", "fc": 80.0, "q": 0.7, "gain_db": 2.0}]}
        """;

    public EqLayersTests()
    {
        _apo = _t.Sub("apo");
        _results = _t.Sub("results");
        File.WriteAllText(Path.Combine(_apo, "config.txt"), "ORIGINAL\n");
        new LiveTestSettings
        {
            PythonPath = "py.exe", CurveGenDir = _t.Sub("CurveGen"), ResultsRoot = _results, EqApoConfigDir = _apo,
            OutputDevice = "Spk", InputDevice = "Mic", LoopbackDevice = "Spk",
            ApoPresetPath = ApoPresetPath, Engine = "eqapo",
        }.Save(SettingsPath);
        _runner.Behaviour = FakeCurveGen;
    }

    public void Dispose() => _t.Dispose();

    private string SettingsPath => Path.Combine(_t.Path, "settings.json");

    private MeasureViewModel Vm()
    {
        var vm = new MeasureViewModel(_dialogs, _runner, a => a(), SettingsPath) { ReloadDelay = TimeSpan.Zero };
        vm.Eq.AutoRenderDelay = null;
        return vm;
    }

    private static string Sub(ProcessRequest r) => r.Arguments.Count > 2 && r.Arguments[0] == "-m" ? r.Arguments[2] : "";

    /// <summary>What eq-curvegen autoeq / layers would write, minus the maths.</summary>
    private static ProcessResult FakeCurveGen(ProcessRequest r)
    {
        var project = FakeRunner.Arg(r, "--project")!;
        if (Sub(r) == "autoeq")
        {
            var p = File.Exists(project) ? EqProject.Load(project) : EqProject.New(48000, int.Parse(FakeRunner.Arg(r, "--bands")!));
            p.Root["auto"]!["filters"] = new JsonArray(
                new JsonObject { ["type"] = "PK", ["fc"] = 120.0, ["q"] = 2.0, ["gain_db"] = -6.0, ["enabled"] = true },
                new JsonObject { ["type"] = "PK", ["fc"] = 2500.0, ["q"] = 4.0, ["gain_db"] = 3.0, ["enabled"] = true });
            p.Root["measurement"] = new JsonObject { ["ir"] = FakeRunner.Arg(r, "--ir"), ["freqs"] = new JsonArray(), ["magnitude_db"] = new JsonArray() };
            p.Save(project);
        }
        else if (FakeRunner.Arg(r, "--bands") is { } b)
        {
            var p = EqProject.Load(project);
            int n = int.Parse(b);
            p.Root["graphic"]!["bands"] = n;
            p.Root["graphic"]!["gains_db"] = new JsonArray(Enumerable.Range(0, n).Select(i => (JsonNode?)(i == 0 ? 2.5 : 0.0)).ToArray());
            p.Save(project);
        }
        if (Sub(r) == "import")
        {
            // A file with Channel: lines is refused without --channel, as eqapo_import.py does.
            var input = FakeRunner.Arg(r, "--input")!;
            var channel = FakeRunner.Arg(r, "--channel");
            if (File.ReadAllText(input).Contains("Channel:") && channel is null)
                return new ProcessResult(1, "", $"[curvegen] error: {Path.GetFileName(input)} treats channels differently " +
                                                "(L differs from R); an EQ project is one curve for every channel, so choose " +
                                                "the channel to import\n[curvegen] Nothing was imported; the project is unchanged.\n", false);
            var p = EqProject.Load(project);
            p.SetUserFilters(p.Filters("user").Append(new EqFilter("PK", channel == "R" ? 3000 : 70, 5, -9)));
            p.Save(project);
        }
        if (FakeRunner.Arg(r, "--curve") is { } curveFile)
        {
            var p = EqProject.Load(project);
            p.SetCurvePoints(File.ReadLines(curveFile).Select(l => l.Split(' '))
                                 .Select(a => new CurvePoint(double.Parse(a[0], CultureInfo.InvariantCulture),
                                                             double.Parse(a[1], CultureInfo.InvariantCulture))),
                             Path.GetFileNameWithoutExtension(curveFile));
            p.Save(project);
        }
        File.WriteAllText(FakeRunner.Arg(r, "--eqapo")!, FakeConfig);
        if (FakeRunner.Arg(r, "--preset") is { } preset)
        {
            // With a curve, the preset carries it as a FIR at the project's rate, as layers.py does.
            var p = EqProject.Load(project);
            File.WriteAllText(preset, p.CurvePoints.Count == 0 || !p.IsLayerEnabled("curve") ? FakePreset
                : FakePreset.TrimEnd().TrimEnd('}') + $", \"fir\": {{\"sample_rate\": {p.SampleRate}, \"taps\": [1.0, 0.25, -0.125]}}}}");
        }
        return FakeRunner.WriteReport(r, "info", new { preamp_db = -3.0 });
    }

    private string Ir()
    {
        var p = Path.Combine(_t.Sub("irs"), "before_L_take1.wav");
        File.WriteAllBytes(p, new byte[44]);
        return p;
    }

    // ── EqProject ───────────────────────────────────────────────────────────

    [Fact]
    public void Project_KeepsUnknownKeysAndGuiState_AndClampsWhatItWrites()
    {
        var path = Path.Combine(_t.Path, "p.json");
        var p = EqProject.New();
        p.Root["future_field"] = new JsonObject { ["x"] = 1 };
        p.Gui["note"] = "hello";
        p.SetGraphicGain(0, 40);
        p.SetUserFilters(new[] { new EqFilter("LSC", 1e9, -1, 99), new EqFilter("XX", 100, 1, -3) });
        p.PreampDb = -4.567;
        p.Save(path);

        var q = EqProject.Load(path);
        Assert.Equal(1, (int)q.Root["future_field"]!["x"]!);
        Assert.Equal("hello", (string?)q.Gui["note"]);
        Assert.Equal(31, q.Bands);
        Assert.Equal(12.0, q.GraphicGains[0]);
        var u = q.Filters("user");
        Assert.Equal("LSC", u[0].Type);
        Assert.True(u[0].Fc < 24000 && u[0].Q >= 0.1 && u[0].GainDb == 30);
        Assert.Equal("PK", u[1].Type);
        Assert.Equal(-4.57, q.PreampDb);
        q.PreampDb = null;
        Assert.Equal("auto", (string?)q.Root["preamp_db"]);
        Assert.All(File.ReadAllText(path), c => Assert.True(c < 128));
    }

    [Fact]
    public void Project_FilterTypesAndSlopes_AreKeptAndClamped()
    {
        var path = Path.Combine(_t.Path, "p.json");
        var p = EqProject.New();
        p.SetUserFilters(new[]
        {
            new EqFilter("LS", 100, 1, 4, SlopeDb: 9),
            new EqFilter("HS", 8000, 1, -2, SlopeDb: 40),        // a shelf is at most 12 dB/oct
            new EqFilter("HP", 30, 0.7071, 0, SlopeDb: 30),      // snaps to 24
            new EqFilter("LP", 18000, 0.7071, 0),                // no slope given: 12
            new EqFilter("PK", 1000, 2, 1, SlopeDb: 24),         // PK has none
            new EqFilter("NO", 50, 30, 0), new EqFilter("BP", 2000, 0.5, 0), new EqFilter("AP", 500, 0.7, 0),
        });
        p.Save(path);

        var u = EqProject.Load(path).Filters("user");
        Assert.Equal(new[] { "LS", "HS", "HP", "LP", "PK", "NO", "BP", "AP" }, u.Select(f => f.Type));
        Assert.Equal(new double?[] { 9, 12, 24, 12, null, null, null, null }, u.Select(f => f.SlopeDb));
        var json = File.ReadAllText(path);
        Assert.Equal(4, json.Split("slope_db").Length - 1);

        var rows = u.Select(f => new UserFilterRow(f, () => { })).ToList();
        Assert.Equal(new[] { false, false, false, true, true, true, true, true }, rows.Select(r => r.UsesQ));
        Assert.Equal(new[] { true, true, false, false, true, false, false, false }, rows.Select(r => r.UsesGain));
        Assert.Equal(u, rows.Select(r => r.ToFilter()));
        rows[4].TypeIndex = Array.IndexOf(EqFilter.Types, "LP");
        Assert.True(rows[4].HasSlope);
        Assert.Equal(new EqFilter("LP", 1000, 2, 1, true, 12), rows[4].ToFilter());
    }

    [Fact]
    public void Project_RejectsOtherJson()
    {
        Assert.Throws<InvalidDataException>(() => EqProject.Parse("{\"format\": \"something-else\"}"));
        Assert.Throws<InvalidDataException>(() => EqProject.Parse("[1, 2]"));
    }

    // ── View model ──────────────────────────────────────────────────────────

    [Fact]
    public void Startup_RunsNothing_AndCreatesNoFolders()
    {
        var vm = Vm();
        Assert.Empty(_runner.Calls);
        Assert.False(vm.Eq.HasProject);
        Assert.Empty(Directory.GetDirectories(_results));
        Assert.Equal(31, vm.Eq.BandSet);
    }

    [Fact]
    public async Task AutoEq_WithoutAnIr_RunsNothing()
    {
        var vm = Vm();
        await vm.Eq.AutoEqAsync();
        Assert.Empty(_runner.Calls);
        Assert.Contains("impulse response", vm.Eq.Status);
    }

    [Fact]
    public async Task AutoEq_FitsTheIr_IntoTheSessionProject_AndListsTheFilters()
    {
        var vm = Vm();
        var ir = Ir();
        vm.Eq.IrPath = ir;
        await vm.Eq.AutoEqAsync();

        var call = Assert.Single(_runner.Calls);
        Assert.Equal("autoeq", Sub(call));
        Assert.Equal(ir, FakeRunner.Arg(call, "--ir"));
        Assert.Equal("31", FakeRunner.Arg(call, "--bands"));
        Assert.Equal("20", FakeRunner.Arg(call, "--filters"));
        Assert.NotNull(FakeRunner.Arg(call, "--max-gain"));
        Assert.EndsWith(Path.Combine("eq", "project.json"), FakeRunner.Arg(call, "--project"));
        Assert.DoesNotContain(call.Arguments, a => a.Contains("livetest") || a.Contains("capture"));

        Assert.True(vm.Eq.HasProject);
        Assert.Equal(2, vm.Eq.AutoFilters.Count);
        Assert.Equal(31, vm.Eq.Bands.Count);
        Assert.Contains("Filter: ON PK", vm.Eq.ConfigText);
        Assert.Contains(vm.Runs, r => r.Manifest.Kind == "autoeq");
    }

    [Fact]
    public async Task AutoEq_IsParametricUnlessFirModeIsChosen()
    {
        var vm = Vm();
        vm.Eq.IrPath = Ir();
        await vm.Eq.AutoEqAsync();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("parametric", FakeRunner.Arg(call, "--mode"));
        Assert.DoesNotContain("--fir-max-hz", call.Arguments);

        _runner.Calls.Clear();
        vm.Eq.AutoHybridMode = true;
        Assert.Equal(4, vm.Eq.AutoFilterCount);
        vm.Eq.AutoFirMaxHz = 300;
        await vm.Eq.AutoEqAsync();
        call = Assert.Single(_runner.Calls);
        Assert.Equal("hybrid", FakeRunner.Arg(call, "--mode"));
        Assert.Equal("4", FakeRunner.Arg(call, "--filters"));
        Assert.Equal("300", FakeRunner.Arg(call, "--fir-max-hz"));

        _runner.Calls.Clear();
        vm.Eq.AutoFirMaxHz = 0;
        await vm.Eq.AutoEqAsync();
        Assert.DoesNotContain("--fir-max-hz", Assert.Single(_runner.Calls).Arguments);

        vm.Eq.AutoHybridMode = false;
        Assert.Equal(20, vm.Eq.AutoFilterCount);
    }

    [Fact]
    public async Task AutoEq_CorrectsOnlyTheChosenRange_DefaultBelowTheTransitionRegion()
    {
        var vm = Vm();
        vm.Eq.IrPath = Ir();
        Assert.Equal(20, vm.Eq.CorrectRange.LoHz);
        Assert.Equal(300, vm.Eq.CorrectRange.HiHz);
        Assert.Equal("20 Hz - 300 Hz", vm.Eq.CorrectRange.Text);
        await vm.Eq.AutoEqAsync();
        var call = Assert.Single(_runner.Calls);
        var i = call.Arguments.ToList().IndexOf("--correct-range");
        Assert.True(i >= 0);
        Assert.Equal(new[] { "20", "300" }, call.Arguments.Skip(i + 1).Take(2));

        // The sliders are log10(Hz); the ends never cross (at least an octave apart).
        vm.Eq.CorrectRange.HiLog = 3.0;
        Assert.Equal(1000, vm.Eq.CorrectRange.HiHz);
        Assert.Equal("20 Hz - 1 kHz", vm.Eq.CorrectRange.Text);
        vm.Eq.CorrectRange.LoHz = 5000;
        Assert.Equal(500, vm.Eq.CorrectRange.LoHz);
        vm.Eq.CorrectRange.HiHz = 1;
        Assert.Equal(1000, vm.Eq.CorrectRange.HiHz);

        vm.Eq.CorrectRange.WholeCommand.Execute().Subscribe();
        Assert.Equal((20, 20000), (vm.Eq.CorrectRange.LoHz, vm.Eq.CorrectRange.HiHz));
        vm.Eq.CorrectRange.ResetCommand.Execute().Subscribe();
        Assert.Equal((20, 300), (vm.Eq.CorrectRange.LoHz, vm.Eq.CorrectRange.HiHz));
    }

    [Fact]
    public async Task TheSilenceAndTheNoiseThreshold_ReachEveryTool_AndAreRemembered()
    {
        var vm = Vm();
        vm.SilenceS = 4.5;
        vm.MinSnrDb = 20;
        vm.Eq.IrPath = Ir();
        await vm.Eq.AutoEqAsync();
        Assert.Equal("20", FakeRunner.Arg(Assert.Single(_runner.Calls), "--min-snr"));

        var svc = vm.Service;
        var fake = _runner.Behaviour;
        _runner.Behaviour = _ => new ProcessResult(1, "", "", false);   // only the arguments matter here
        _runner.Calls.Clear();
        await svc.CaptureAsync("before", "Spk", "Mic", 0.03, "L", 1, null, 6, null, CancellationToken.None);
        var cap = Assert.Single(_runner.Calls);
        Assert.Equal("4.5", FakeRunner.Arg(cap, "--silence"));
        Assert.Equal("20", FakeRunner.Arg(cap, "--min-snr"));

        _runner.Calls.Clear();
        await svc.GenerateCurveAsync(new Dictionary<string, string> { ["L"] = Ir() },
                                     new CurveOptions("parametric", false, 6, false), null, 6, null,
                                     CancellationToken.None);
        Assert.Equal("20", FakeRunner.Arg(_runner.Calls[0], "--min-snr"));
        _runner.Behaviour = fake;

        // Out of range is clamped, 0 (no dead zones) is allowed; both are saved.
        vm.SilenceS = 0.1;
        Assert.Equal(0.5, vm.SilenceS);
        vm.MinSnrDb = 0;
        Assert.Equal(0, vm.MinSnrDb);
        await vm.Eq.AutoEqAsync();                 // settings are saved when an action starts
        Assert.Equal("0", FakeRunner.Arg(_runner.Calls.Last(), "--min-snr"));
        var again = Vm();
        Assert.Equal(0.5, again.SilenceS);
        Assert.Equal(0, again.MinSnrDb);
        Assert.Equal(0, again.Service.MinSnrDb);
    }

    [Fact]
    public async Task AutoEq_InverseModeAndFitSmoothingReachTheCli()
    {
        var vm = Vm();
        vm.Eq.IrPath = Ir();
        await vm.Eq.AutoEqAsync();
        Assert.DoesNotContain("--fit-smoothing", Assert.Single(_runner.Calls).Arguments);

        _runner.Calls.Clear();
        vm.Eq.AutoModeIndex = 3;
        Assert.False(vm.Eq.AutoHybridMode);
        Assert.False(vm.Eq.AutoUsesFilters);
        Assert.True(vm.Eq.AutoUsesFir);
        vm.Eq.FitSmoothingIndex = 6;
        await vm.Eq.AutoEqAsync();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("inverse", FakeRunner.Arg(call, "--mode"));
        Assert.Equal("var", FakeRunner.Arg(call, "--fit-smoothing"));

        _runner.Calls.Clear();
        vm.Eq.FitSmoothingIndex = 4;
        vm.Eq.AutoModeIndex = 0;
        Assert.Equal(20, vm.Eq.AutoFilterCount);
        await vm.Eq.AutoEqAsync();
        call = Assert.Single(_runner.Calls);
        Assert.Equal("parametric", FakeRunner.Arg(call, "--mode"));
        Assert.Equal("24", FakeRunner.Arg(call, "--fit-smoothing"));
        Assert.Null(FakeRunner.Arg(call, "--notch-depth"));            // fir / inverse modes only
        Assert.False(vm.Eq.AutoIsFirOnly);

        _runner.Calls.Clear();
        vm.Eq.AutoModeIndex = 2;                                        // fir: notches left alone
        Assert.True(vm.Eq.AutoIsFirOnly);
        Assert.Equal("Layer 1: Auto-EQ (FIR)", vm.Eq.AutoHeader);
        Assert.False(vm.Eq.AutoUsesFilters);
        Assert.Equal(6, vm.Eq.NotchDepthDb);
        await vm.Eq.AutoEqAsync();
        call = Assert.Single(_runner.Calls);
        Assert.Equal("fir", FakeRunner.Arg(call, "--mode"));
        Assert.Equal("6", FakeRunner.Arg(call, "--notch-depth"));

        _runner.Calls.Clear();
        vm.Eq.AutoModeIndex = 3;                                        // inverse: every dip filled
        Assert.Equal(0, vm.Eq.NotchDepthDb);
        vm.Eq.FitSmoothingIndex = 7;
        await vm.Eq.AutoEqAsync();
        call = Assert.Single(_runner.Calls);
        Assert.Equal("0", FakeRunner.Arg(call, "--notch-depth"));
        Assert.Equal("none", FakeRunner.Arg(call, "--fit-smoothing"));
        vm.Eq.NotchDepthDb = 99;
        Assert.Equal(40, vm.Eq.NotchDepthDb);
    }

    [Fact]
    public void ThePlotModel_ReadsShadedSpans()
    {
        var spec = System.Text.Json.JsonSerializer.Deserialize<PlotSpec>(
            "{\"title\":\"EQ layers\",\"series\":[],\"spans\":[{\"x0\":10,\"x1\":42,\"kind\":\"dead\"," +
            "\"label\":\"not corrected\"},{\"x0\":2700,\"x1\":2900,\"kind\":\"notch\",\"label\":\"notch\"}]}")!;
        Assert.Equal(2, spec.Spans.Count);
        Assert.Equal(("dead", 10.0, 42.0), (spec.Spans[0].Kind, spec.Spans[0].X0, spec.Spans[0].X1));
        Assert.Equal("notch", spec.Spans[1].Kind);
        Assert.Empty(System.Text.Json.JsonSerializer.Deserialize<PlotSpec>("{\"title\":\"x\"}")!.Spans);
    }

    [Fact]
    public async Task AutoEq_PassesTheTargetCurveFromTheMeasureTab()
    {
        var vm = Vm();
        var target = Path.Combine(_t.Path, "house.txt");
        File.WriteAllText(target, "20 4\n1000 0\n20000 -4\n");
        vm.TargetPath = target;
        vm.Eq.IrPath = Ir();
        await vm.Eq.AutoEqAsync();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal(target, FakeRunner.Arg(call, "--target"));

        _runner.Calls.Clear();
        vm.TargetPath = Path.Combine(_t.Path, "gone.txt");
        await vm.Eq.AutoEqAsync();
        Assert.Empty(_runner.Calls);
        Assert.Contains("Target file not found", vm.Eq.Status);
    }

    [Fact]
    public async Task Edits_AreSavedToTheProject_AndRenderUsesLayers()
    {
        var vm = Vm();
        vm.Eq.IrPath = Ir();
        await vm.Eq.AutoEqAsync();
        var path = vm.Eq.ProjectPath;
        var before = EqProject.Load(path);
        before.Root["future_field"] = 7;
        before.Save(path);
        await vm.Eq.LoadProjectAsync(path);
        _runner.Calls.Clear();

        vm.Eq.AutoFilters[1].Enabled = false;
        vm.Eq.Bands[5].Gain = 30;              // clamped to the +/-12 dB the layer allows
        vm.Eq.GraphicEnabled = false;
        vm.Eq.AddUserFilterCommand.Execute().Subscribe();
        vm.Eq.UserFilters[0].TypeIndex = 2;    // HSC
        vm.Eq.UserFilters[0].Fc = 8000;
        vm.Eq.UserFilters[0].GainDb = -3;
        vm.Eq.PreampAuto = false;
        vm.Eq.PreampFixedDb = -6;
        Assert.Empty(_runner.Calls);           // no auto-render in tests

        var p = EqProject.Load(path);
        Assert.False(p.Filters("auto")[1].Enabled);
        Assert.True(p.Filters("auto")[0].Enabled);
        Assert.Equal(12.0, p.GraphicGains[5]);
        Assert.False(p.IsLayerEnabled("graphic"));
        Assert.Equal(new EqFilter("HSC", 8000, 1.0, -3), p.Filters("user")[0]);
        Assert.Equal(-6.0, p.PreampDb);
        Assert.Equal(7, (int)p.Root["future_field"]!);
        Assert.NotNull(p.Gui["last_saved"]);

        await vm.Eq.RenderAsync();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("layers", Sub(call));
        Assert.Equal(path, FakeRunner.Arg(call, "--project"));
        Assert.NotNull(FakeRunner.Arg(call, "--eqapo"));
        Assert.NotNull(FakeRunner.Arg(call, "--json"));
        Assert.Null(FakeRunner.Arg(call, "--bands"));
        Assert.NotNull(vm.Eq.RenderedConfig);

        vm.Eq.RemoveUserFilterCommand.Execute(vm.Eq.UserFilters[0]).Subscribe();
        Assert.Empty(EqProject.Load(path).Filters("user"));
    }

    [Fact]
    public async Task SwitchingBandSets_GoesThroughLayers_AndReloadsTheSliders()
    {
        var vm = Vm();
        await vm.Eq.NewProjectAsync();
        Assert.Equal(31, vm.Eq.Bands.Count);
        _runner.Calls.Clear();

        await vm.Eq.SwitchBandsAsync(15);
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("layers", Sub(call));
        Assert.Equal("15", FakeRunner.Arg(call, "--bands"));
        Assert.Equal(15, vm.Eq.Bands.Count);
        Assert.Equal(2.5, vm.Eq.Bands[0].Gain);
        Assert.Equal(1, vm.Eq.BandSetIndex);
        Assert.Equal("25", vm.Eq.Bands[0].Label);
    }

    [Fact]
    public async Task Apply_NeedsATestSession_AndAConfirmation()
    {
        var vm = Vm();
        vm.Eq.IrPath = Ir();
        await vm.Eq.AutoEqAsync();
        var live = Path.Combine(_apo, EqApoSession.TestName);

        await vm.Eq.ApplyAsync();                       // no session: nothing written, nothing asked
        Assert.False(File.Exists(live));
        Assert.Empty(_dialogs.Asked);
        Assert.Contains("test session", vm.Eq.Status);

        _dialogs.Answer = true;
        await vm.StartSessionAsync();
        var bypass = File.ReadAllText(live);
        Assert.DoesNotContain("Filter", bypass);

        _dialogs.Answer = false;
        await vm.Eq.ApplyAsync();
        Assert.Equal(bypass, File.ReadAllText(live));      // declined
        Assert.Contains("Apply EQ layers", _dialogs.Asked.Last().Title);
        Assert.Contains("-3.00 dB", _dialogs.Asked.Last().Message);
        Assert.Contains("1 active filter", _dialogs.Asked.Last().Message);

        _dialogs.Answer = true;
        await vm.Eq.ApplyAsync();
        Assert.Equal(FakeConfig, File.ReadAllText(live).Replace("\r\n", "\n"));
        Assert.Equal("ORIGINAL\n", File.ReadAllText(Path.Combine(_apo, EqApoSession.BackupName)));
        Assert.Contains("layers", vm.CurveStatus);
        var applied = vm.Runs.Last(r => r.Manifest.Kind == "layers");
        Assert.True(File.Exists(Path.Combine(applied.Folder, LiveTestService.LayersProjectName)));
        Assert.Contains("eq-apply", applied.Folder);
    }

    // ── Apply to eq-daemon ──────────────────────────────────────────────────

    private (MeasureViewModel Vm, FakeDaemon Daemon) VmWithDaemon()
    {
        var vm = Vm();
        var daemon = new FakeDaemon();
        vm.Eq.DaemonFactory = () => daemon;
        return (vm, daemon);
    }

    [Fact]
    public async Task ApplyToDaemon_RendersAPreset_Confirms_AndSendsTheFilterList()
    {
        var (vm, daemon) = VmWithDaemon();
        vm.Eq.IrPath = Ir();
        await vm.Eq.AutoEqAsync();
        _runner.Calls.Clear();
        var live = Path.Combine(_apo, EqApoSession.TestName);

        _dialogs.Answer = false;
        await vm.Eq.ApplyToDaemonAsync();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("layers", Sub(call));
        Assert.EndsWith(LiveTestService.LayersPresetName, FakeRunner.Arg(call, "--preset"));
        Assert.Contains("eq-daemon", FakeRunner.Arg(call, "--preset"));
        Assert.Equal("Apply to eq-daemon", _dialogs.Asked.Last().Title);
        Assert.Contains("preamp -3.00 dB, 3 filter(s), 2 active", _dialogs.Asked.Last().Message);
        Assert.False(daemon.Connected);                  // declined: not even connected
        Assert.Empty(daemon.Sent);
        Assert.Equal("Not sent.", vm.Eq.Status);

        _dialogs.Answer = true;
        await vm.Eq.ApplyToDaemonAsync();
        Assert.Equal(new[] { "set_preamp", "set_filters", "clear_fir", "get_state", "set_enabled true" }, daemon.Sent);
        Assert.True(File.Exists(Path.Combine(_t.Path, "daemon_preset.json")));   // kept for the next start, beside the settings
        Assert.Equal(-3.0, daemon.Preamp);
        Assert.Equal(new[]
        {
            new EqFilter("PK", 120, 2, -6), new EqFilter("PK", 2500, 4, 3, false), new EqFilter("LSC", 80, 0.7, 2),
        }, daemon.Filters);
        Assert.Equal(3, daemon.FilterChannels!.Count);   // passed along, all channels here
        Assert.All(daemon.FilterChannels, Assert.Null);
        Assert.Empty(daemon.ChannelGainsDb!);
        Assert.True(daemon.Disposed);
        Assert.Contains("eq-daemon now runs", vm.Eq.Status);
        Assert.False(File.Exists(live));                 // Equalizer APO untouched
        Assert.Equal("ORIGINAL\n", File.ReadAllText(Path.Combine(_apo, "config.txt")));
        Assert.Contains(vm.Runs, r => r.Report.FilePath("preset") is { } p && File.Exists(p));
    }

    [Fact]
    public async Task ApplyToDaemon_WhereThereIsNoTransport_RunsNothing()
    {
        var (vm, daemon) = VmWithDaemon();
        await vm.Eq.NewProjectAsync();
        _runner.Calls.Clear();
        daemon.IsSupported = false;
        _dialogs.Answer = true;

        await vm.Eq.ApplyToDaemonAsync();
        Assert.Empty(_runner.Calls);
        Assert.Empty(_dialogs.Asked);
        Assert.Empty(daemon.Sent);
        Assert.Contains("no transport", vm.Eq.Status);
    }

    [Fact]
    public async Task ApplyToDaemon_ReportsANoShowOrARefusal()
    {
        var (vm, daemon) = VmWithDaemon();
        await vm.Eq.NewProjectAsync();
        _dialogs.Answer = true;

        daemon.Connects = false;
        await vm.Eq.ApplyToDaemonAsync();
        Assert.Empty(daemon.Sent);
        Assert.Contains("Cannot connect", vm.Eq.Status);

        daemon.Connects = true;
        daemon.AcceptsFilters = false;
        await vm.Eq.ApplyToDaemonAsync();
        Assert.Equal(new[] { "set_preamp", "set_filters" }, daemon.Sent);
        Assert.Contains("refused the filter list", vm.Eq.Status);
    }

    // ── Apply to the Windows APO ────────────────────────────────────────────

    private string ApoPresetPath => Path.Combine(_t.Path, "programdata", "SystemEqualizer", "apo_preset.json");

    private static void PickOutput(MeasureViewModel vm, int mixRate)
    {
        var d = new AudioDevice("Spk", "output", 2, mixRate);
        vm.OutputDevices.Add(d);
        vm.SelectedOutput = d;
    }

    [Fact]
    public async Task ApplyToApo_RendersAPreset_Confirms_AndWritesTheAposFile_KeepingTheOneBefore()
    {
        var vm = Vm();
        vm.Eq.ApoRegistered = () => true;
        await vm.Eq.NewProjectAsync();
        _runner.Calls.Clear();

        _dialogs.Answer = false;
        await vm.Eq.ApplyToApoAsync();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("layers", Sub(call));
        Assert.Contains("eq-winapo", FakeRunner.Arg(call, "--preset"));
        Assert.Equal("Apply to Windows APO", _dialogs.Asked.Last().Title);
        Assert.Contains("preamp -3.00 dB, 3 filter(s), 2 active", _dialogs.Asked.Last().Message);
        Assert.Contains(ApoPresetPath, _dialogs.Asked.Last().Message);
        Assert.DoesNotContain("NOT registered", _dialogs.Asked.Last().Message);
        Assert.False(File.Exists(ApoPresetPath));        // declined: nothing written, no folder made
        Assert.False(Directory.Exists(Path.GetDirectoryName(ApoPresetPath)));
        Assert.Equal("Not written.", vm.Eq.Status);

        _dialogs.Answer = true;
        await vm.Eq.ApplyToApoAsync();
        var rendered = FakeRunner.Arg(_runner.Calls.Last(), "--preset")!;
        Assert.Equal(File.ReadAllText(rendered), File.ReadAllText(ApoPresetPath));
        Assert.False(File.Exists(ApoPresetPath + ".part"));
        Assert.StartsWith("Wrote ", vm.Eq.Status);
        Assert.Equal("ORIGINAL\n", File.ReadAllText(Path.Combine(_apo, "config.txt")));   // Equalizer APO untouched
        Assert.False(File.Exists(Path.Combine(_apo, EqApoSession.TestName)));

        // Again: the file that was there is kept in the new run folder.
        File.WriteAllText(ApoPresetPath, "{\"hand\": \"edited\"}");
        await vm.Eq.ApplyToApoAsync();
        Assert.Contains("kept in the run folder", _dialogs.Asked.Last().Message);
        var second = FakeRunner.Arg(_runner.Calls.Last(), "--preset")!;
        var kept = Path.Combine(Path.GetDirectoryName(second)!, ApoPresetFile.PreviousName);
        Assert.Equal("{\"hand\": \"edited\"}", File.ReadAllText(kept));
        Assert.Equal(File.ReadAllText(second), File.ReadAllText(ApoPresetPath));
        Assert.Contains("previous file", vm.Eq.Status);
    }

    [Fact]
    public async Task ApplyToApo_WithACurveLayer_NeedsTheOutputsMixRate_AndRefusesAnother()
    {
        var vm = Vm();
        vm.Eq.ApoRegistered = () => true;
        await vm.Eq.NewProjectAsync();
        vm.Eq.AddCurvePointCommand.Execute().Subscribe();
        vm.Eq.CurvePoints[0].Db = 3;
        _dialogs.Answer = true;

        await vm.Eq.ApplyToApoAsync();                   // the remembered device: no rate read yet
        Assert.Empty(_dialogs.Asked);
        Assert.False(File.Exists(ApoPresetPath));
        Assert.Contains("Refresh devices", vm.Eq.Status);

        PickOutput(vm, 44100);
        await vm.Eq.ApplyToApoAsync();
        Assert.Empty(_dialogs.Asked);
        Assert.False(File.Exists(ApoPresetPath));
        Assert.Contains("mixes at 44100 Hz", vm.Eq.Status);

        PickOutput(vm, 48000);
        await vm.Eq.ApplyToApoAsync();
        Assert.Contains("curve as a 3-tap FIR at 48000 Hz", _dialogs.Asked.Last().Message);
        Assert.True(File.Exists(ApoPresetPath));

        // Without a curve layer the rate does not matter: biquads are designed at the stream's.
        vm.Eq.CurveEnabled = false;
        PickOutput(vm, 44100);
        await vm.Eq.ApplyToApoAsync();
        Assert.StartsWith("Wrote ", vm.Eq.Status);
        Assert.DoesNotContain("\"fir\"", File.ReadAllText(ApoPresetPath));
    }

    [Fact]
    public async Task ApplyToApo_SaysSoWhenTheApoIsNotRegistered()
    {
        var vm = Vm();
        vm.Eq.ApoRegistered = () => false;
        await vm.Eq.NewProjectAsync();
        _dialogs.Answer = true;
        await vm.Eq.ApplyToApoAsync();
        Assert.Contains("NOT registered", _dialogs.Asked.Last().Message);
        Assert.True(File.Exists(ApoPresetPath));
        Assert.Contains("not registered", vm.Eq.Status);
    }

    [Fact]
    public async Task RemoveFromApo_MovesTheFileIntoARunFolder_NeverDeletesIt()
    {
        var vm = Vm();
        await vm.Eq.NewProjectAsync();
        _dialogs.Answer = true;
        await vm.Eq.RemoveFromApoAsync();
        Assert.Empty(_dialogs.Asked);
        Assert.Contains("already plays its built-in curve", vm.Eq.Status);

        Directory.CreateDirectory(Path.GetDirectoryName(ApoPresetPath)!);
        File.WriteAllText(ApoPresetPath, "{\"mine\": 1}");
        _dialogs.Answer = false;
        await vm.Eq.RemoveFromApoAsync();
        Assert.True(File.Exists(ApoPresetPath));
        Assert.Equal("Not removed.", vm.Eq.Status);

        _dialogs.Answer = true;
        await vm.Eq.RemoveFromApoAsync();
        Assert.False(File.Exists(ApoPresetPath));
        var kept = Directory.GetFiles(_results, ApoPresetFile.PreviousName, SearchOption.AllDirectories);
        Assert.Equal("{\"mine\": 1}", File.ReadAllText(Assert.Single(kept)));
        Assert.Contains("built-in curve", vm.Eq.Status);
    }

    [Fact]
    public void ApoPresetFile_DefaultPath_IsWhereTheApoLooks()
    {
        // Equalizer::DefaultPresetPath(): %ProgramData%\SystemEqualizer\apo_preset.json.
        Assert.EndsWith(Path.Combine("SystemEqualizer", "apo_preset.json"), ApoPresetFile.DefaultPath());
        // Never the default in these tests.
        Assert.Equal(ApoPresetPath, Vm().ApoPresetForTests.Path);
    }

    // ── Layer 4: curve ──────────────────────────────────────────────────────

    [Fact]
    public void Project_CurvePoints_AreClampedSortedAndDeduplicated()
    {
        var p = EqProject.New();
        Assert.Empty(p.CurvePoints);
        p.SetCurvePoints(new[]
        {
            new CurvePoint(1000, 50), new CurvePoint(100, -3.333), new CurvePoint(100.001, 1),
            new CurvePoint(double.NaN, 2), new CurvePoint(-5, 0),
        }, "house");
        Assert.Equal(new[] { new CurvePoint(1, 0), new CurvePoint(100, -3.33), new CurvePoint(1000, 30) }, p.CurvePoints);
        Assert.Equal("house", p.CurveName);
        // An older project without the layer gets an empty one.
        var old = EqProject.New();
        old.Root.Remove("curve");
        var back = EqProject.Parse(old.Root.ToJsonString());
        Assert.Empty(back.CurvePoints);
        Assert.True(back.IsLayerEnabled("curve"));
    }

    [Fact]
    public async Task CurveLayer_EditsAreSaved_AndImportGoesThroughLayers()
    {
        var vm = Vm();
        await vm.Eq.NewProjectAsync();
        Assert.Contains("No curve", vm.Eq.CurveStatus);
        vm.Eq.AddCurvePointCommand.Execute().Subscribe();
        vm.Eq.AddCurvePointCommand.Execute().Subscribe();
        Assert.Equal(new[] { 1000.0, 2000.0 }, vm.Eq.CurvePoints.Select(r => r.Hz));
        vm.Eq.CurvePoints[0].Hz = 60;
        vm.Eq.CurvePoints[0].Db = 5;
        var saved = EqProject.Load(vm.Eq.ProjectPath);
        Assert.Equal(new[] { new CurvePoint(60, 5), new CurvePoint(2000, 0) }, saved.CurvePoints);
        Assert.Contains("2 point(s)", vm.Eq.CurveStatus);

        vm.Eq.RemoveCurvePointCommand.Execute(vm.Eq.CurvePoints[1]).Subscribe();
        Assert.Single(EqProject.Load(vm.Eq.ProjectPath).CurvePoints);

        // Import: CurveGen reads the file (layers --curve), the GUI reloads.
        var file = Path.Combine(_t.Path, "room curve.txt");
        File.WriteAllLines(file, Enumerable.Range(0, 100).Select(i => $"{20 * Math.Pow(1.07, i):0.###} {i % 7 - 3}"));
        _dialogs.PickedFile = file;
        _runner.Calls.Clear();
        await vm.Eq.ImportCurveCommand.Execute();
        Assert.Equal(file, FakeRunner.Arg(Assert.Single(_runner.Calls), "--curve"));
        Assert.Equal(100, EqProject.Load(vm.Eq.ProjectPath).CurvePoints.Count);
        Assert.False(vm.Eq.CurveEditable);               // too many rows to edit here
        Assert.Empty(vm.Eq.CurvePoints);
        Assert.Contains("100 point(s) (room curve)", vm.Eq.CurveStatus);
        vm.Eq.AddCurvePointCommand.Execute().Subscribe();   // ignored: not editable
        Assert.Equal(100, EqProject.Load(vm.Eq.ProjectPath).CurvePoints.Count);

        vm.Eq.ClearCurveCommand.Execute().Subscribe();
        Assert.Empty(EqProject.Load(vm.Eq.ProjectPath).CurvePoints);
        Assert.True(vm.Eq.CurveEditable);
    }

    [Fact]
    public async Task ImportConfig_AddsTheFilesFilters_AndAsksForAChannelWhenTheyDiffer()
    {
        var vm = Vm();
        await vm.Eq.NewProjectAsync();
        vm.Eq.AddUserFilterCommand.Execute().Subscribe();
        var rew = Path.Combine(_t.Path, "rew filters.txt");
        File.WriteAllText(rew, "Filter Settings file\nFilter  1: ON  PK  Fc 70 Hz  Gain -9 dB  Q 5\n");
        _dialogs.PickedFile = rew;
        _runner.Calls.Clear();
        await vm.Eq.ImportConfigCommand.Execute();
        var call = Assert.Single(_runner.Calls);
        Assert.Equal("import", Sub(call));
        Assert.Equal(rew, FakeRunner.Arg(call, "--input"));
        Assert.Equal(vm.Eq.ProjectPath, FakeRunner.Arg(call, "--project"));
        Assert.Null(FakeRunner.Arg(call, "--channel"));
        Assert.Null(FakeRunner.Arg(call, "--replace"));               // the GUI adds; it never replaces
        Assert.Equal(2, vm.Eq.UserFilters.Count);                      // the one already there is kept
        Assert.Equal(70, vm.Eq.UserFilters[1].Fc);
        Assert.Empty(_dialogs.Asked);                                  // one curve: nothing to ask
        Assert.Equal("ORIGINAL\n", File.ReadAllText(Path.Combine(_apo, "config.txt")));   // nothing applied

        // A different chain per channel: refused, then the operator picks one.
        var stereo = Path.Combine(_t.Path, "config.txt");
        File.WriteAllText(stereo, "Channel: L\nFilter: ON PK Fc 70 Hz Gain -9 dB Q 5\nChannel: R\nFilter: ON PK Fc 3000 Hz Gain 6 dB Q 2\n");
        _dialogs.PickedFile = stereo;
        _dialogs.Answer = false;                                       // neither L nor R
        _runner.Calls.Clear();
        await vm.Eq.ImportConfigCommand.Execute();
        Assert.Single(_runner.Calls);
        Assert.Equal(2, _dialogs.Asked.Count);
        Assert.Contains("different EQ for each channel", _dialogs.Asked[0].Message);
        Assert.Equal("Nothing imported.", vm.Eq.Status);
        Assert.Equal(2, EqProject.Load(vm.Eq.ProjectPath).Filters("user").Count);

        _dialogs.Answer = true;                                        // L
        _runner.Calls.Clear();
        await vm.Eq.ImportConfigCommand.Execute();
        Assert.Equal(2, _runner.Calls.Count);
        Assert.Equal("L", FakeRunner.Arg(_runner.Calls[1], "--channel"));
        Assert.Equal(3, vm.Eq.UserFilters.Count);
    }

    [Fact]
    public async Task ApplyToDaemon_SendsTheCurveAsAFir_OnlyAtTheDaemonsRate()
    {
        var (vm, daemon) = VmWithDaemon();
        await vm.Eq.NewProjectAsync();
        vm.Eq.AddCurvePointCommand.Execute().Subscribe();
        vm.Eq.CurvePoints[0].Db = 3;
        _dialogs.Answer = true;

        daemon.SampleRate = 44100;
        await vm.Eq.ApplyToDaemonAsync();
        Assert.Contains("curve as a 3-tap FIR at 48000 Hz", _dialogs.Asked.Last().Message);
        Assert.Equal(new[] { "get_state" }, daemon.Sent);    // wrong rate: nothing changed
        Assert.Contains("runs at 44100 Hz", vm.Eq.Status);
        Assert.Null(daemon.Preamp);

        daemon.Sent.Clear();
        daemon.SampleRate = 48000;
        await vm.Eq.ApplyToDaemonAsync();
        Assert.Equal(new[] { "get_state", "set_preamp", "set_filters", "set_fir", "get_state", "set_enabled true" }, daemon.Sent);
        Assert.Equal(new[] { 1.0, 0.25, -0.125 }, daemon.Fir);
        Assert.Contains("eq-daemon now runs", vm.Eq.Status);

        // Curve switched off: the next apply clears the FIR.
        daemon.Sent.Clear();
        vm.Eq.CurveEnabled = false;
        await vm.Eq.ApplyToDaemonAsync();
        Assert.Equal(new[] { "set_preamp", "set_filters", "clear_fir", "get_state", "set_enabled true" }, daemon.Sent);
        Assert.True(File.Exists(Path.Combine(_t.Path, "daemon_preset.json")));   // kept for the next start, beside the settings
        Assert.Null(daemon.Fir);
    }

    [Fact]
    public void EnginePreset_ReadsVersion2_AndRejectsEverythingElse()
    {
        var p = EnginePreset.Parse(FakePreset);
        Assert.Equal(-3.0, p.PreampDb);
        Assert.Equal(3, p.Filters.Count);
        Assert.True(p.Filters[2].Enabled);               // "enabled" defaults to true
        Assert.Throws<InvalidDataException>(() => EnginePreset.Parse("{\"version\": 1, \"name\": \"x\", \"preamp_db\": 0, \"bands\": []}"));
        Assert.Throws<InvalidDataException>(() => EnginePreset.Parse("{\"version\": 2, \"preamp_db\": 0, \"filters\": [{\"type\": \"LS\", \"fc\": 1, \"q\": 1, \"gain_db\": 0}]}"));   // a project type
        var all = EnginePreset.Parse("{\"version\": 2, \"preamp_db\": 0, \"filters\": [" +
            string.Join(", ", EqFilter.EngineTypes.Select(t => $"{{\"type\": \"{t}\", \"fc\": 100, \"q\": 1, \"gain_db\": 0}}")) + "]}");
        Assert.Equal(EqFilter.EngineTypes, all.Filters.Select(f => f.Type));
        Assert.Throws<InvalidDataException>(() => EnginePreset.Parse("{\"version\": 2, \"filters\": []}"));
        Assert.Throws<InvalidDataException>(() => EnginePreset.Parse("not json"));
        Assert.Null(p.Fir);
        var withFir = EnginePreset.Parse("{\"version\": 2, \"preamp_db\": 0, \"filters\": [], \"fir\": {\"sample_rate\": 44100, \"taps\": [0.5, 0.5]}}");
        Assert.Equal(44100, withFir.Fir!.SampleRate);
        Assert.Equal(new[] { 0.5, 0.5 }, withFir.Fir.Taps);
        Assert.Throws<InvalidDataException>(() => EnginePreset.Parse("{\"version\": 2, \"preamp_db\": 0, \"filters\": [], \"fir\": {\"sample_rate\": 44100, \"taps\": []}}"));
        Assert.False(p.IsPerChannel);
        Assert.All(p.FilterChannels, Assert.Null);
    }

    [Fact]
    public void EnginePreset_PerChannelScoping_IsReadAndRefusedWhenBad()
    {
        // eqapo --channels L,R --match-channels --preset: filters per speaker, a trim on R.
        var p = EnginePreset.Parse((
            "{'version': 2, 'name': 'room', 'preamp_db': -4.0, 'filters': [" +
            " {'type': 'PK', 'fc': 70, 'q': 5, 'gain_db': -9, 'channels': [0]}," +
            " {'type': 'PK', 'fc': 3000, 'q': 2, 'gain_db': 7, 'channels': [1]}," +
            " {'type': 'HSC', 'fc': 8000, 'q': 0.7, 'gain_db': -2}]," +
            " 'channel_gains_db': [0, -2.0]}").Replace('\'', '"'));
        Assert.True(p.IsPerChannel);
        Assert.Equal(new[] { 0 }, p.FilterChannels[0]);
        Assert.Equal(new[] { 1 }, p.FilterChannels[1]);
        Assert.Null(p.FilterChannels[2]);
        Assert.Equal(new[] { 0.0, -2.0 }, p.ChannelGainsDb);
        Assert.Contains("per channel", p.Describe());
        foreach (var bad in new[] {
            "{\"version\": 2, \"preamp_db\": 0, \"filters\": [{\"type\": \"PK\", \"fc\": 1, \"q\": 1, \"gain_db\": 0, \"channels\": []}]}",
            "{\"version\": 2, \"preamp_db\": 0, \"filters\": [{\"type\": \"PK\", \"fc\": 1, \"q\": 1, \"gain_db\": 0, \"channels\": [32]}]}",
            "{\"version\": 2, \"preamp_db\": 0, \"filters\": [], \"channel_gains_db\": [0, 0, 0, 0, 0, 0, 0, 0, 0]}",
            "{\"version\": 2, \"preamp_db\": 0, \"filters\": [], \"channel_gains_db\": [61]}" })
            Assert.Throws<InvalidDataException>(() => EnginePreset.Parse(bad));
    }

    /// <summary>
    /// The real eq-curvegen on a synthetic impulse (offline: nothing plays).
    /// Runs only when EQGUI_PYTHON names the repo's .venv python and
    /// EQGUI_CURVEGEN the CurveGen folder; otherwise it returns at once.
    /// </summary>
    /// <summary>The real eq-curvegen in fir mode: the precise part reaches Equalizer
    /// APO's config as its own GraphicEQ line and the daemon as the FIR. Same
    /// opt-in as the test below.</summary>
    [Fact]
    public async Task RealCurveGen_FirMode_SendsThePrecisePartAsTheFir_WhenConfigured()
    {
        var py = Environment.GetEnvironmentVariable("EQGUI_PYTHON");
        var cg = Environment.GetEnvironmentVariable("EQGUI_CURVEGEN");
        if (string.IsNullOrEmpty(py) || string.IsNullOrEmpty(cg)) return;
        new LiveTestSettings { PythonPath = py, CurveGenDir = cg, ResultsRoot = _results, EqApoConfigDir = _apo }.Save(SettingsPath);
        var vm = new MeasureViewModel(_dialogs, new ProcessRunner(), a => a(), SettingsPath) { ReloadDelay = TimeSpan.Zero };
        vm.Eq.AutoRenderDelay = null;

        vm.Eq.IrPath = WriteImpulseWav(Path.Combine(_t.Sub("irs"), "impulse.wav"));
        vm.Eq.AutoHybridMode = true;
        vm.Eq.AutoFirMaxHz = 400;
        await vm.Eq.AutoEqAsync();
        Assert.True(vm.Eq.HasProject, vm.Eq.Status + "\n" + vm.Eq.Summary);
        Assert.True(vm.Eq.AutoFilters.Count <= 4);
        Assert.True(vm.Eq.ConfigText.Contains("precise part"), vm.Eq.ConfigText);

        var daemon = new FakeDaemon();
        vm.Eq.DaemonFactory = () => daemon;
        _dialogs.Answer = true;
        await vm.Eq.ApplyToDaemonAsync();
        Assert.True(daemon.Fir is not null, vm.Eq.Status + "\n" + vm.Eq.Summary);
        Assert.Equal(16384, daemon.Fir!.Count);
    }

    [Fact]
    public async Task RealCurveGen_ReadsWhatTheGuiWrites_WhenConfigured()
    {
        var py = Environment.GetEnvironmentVariable("EQGUI_PYTHON");
        var cg = Environment.GetEnvironmentVariable("EQGUI_CURVEGEN");
        if (string.IsNullOrEmpty(py) || string.IsNullOrEmpty(cg)) return;
        new LiveTestSettings { PythonPath = py, CurveGenDir = cg, ResultsRoot = _results, EqApoConfigDir = _apo }.Save(SettingsPath);
        var vm = new MeasureViewModel(_dialogs, new ProcessRunner(), a => a(), SettingsPath) { ReloadDelay = TimeSpan.Zero };
        vm.Eq.AutoRenderDelay = null;

        vm.Eq.IrPath = WriteImpulseWav(Path.Combine(_t.Sub("irs"), "impulse.wav"));
        await vm.Eq.AutoEqAsync();
        Assert.True(vm.Eq.HasProject, vm.Eq.Status + "\n" + vm.Eq.Summary);
        Assert.Equal("100", vm.Eq.Bands[7].Label);
        vm.Eq.Bands[7].Gain = 4;                             // 100 Hz on the 31-band set
        vm.Eq.AddUserFilterCommand.Execute().Subscribe();
        vm.Eq.UserFilters[0].TypeIndex = 1;                  // LSC
        vm.Eq.UserFilters[0].Fc = 80;
        vm.Eq.UserFilters[0].GainDb = 3;
        vm.Eq.AddUserFilterCommand.Execute().Subscribe();
        vm.Eq.UserFilters[1].TypeIndex = Array.IndexOf(EqFilter.Types, "HP");
        vm.Eq.UserFilters[1].Fc = 25;
        vm.Eq.UserFilters[1].SlopeDb = 24;                   // Butterworth, two biquads
        vm.Eq.AutoFilters.ToList().ForEach(r => r.Enabled = false);
        vm.Eq.AddCurvePointCommand.Execute().Subscribe();    // 1 kHz
        vm.Eq.AddCurvePointCommand.Execute().Subscribe();    // 2 kHz
        vm.Eq.CurvePoints[1].Db = -2.5;
        await vm.Eq.RenderAsync();
        Assert.NotNull(vm.Eq.RenderedConfig);
        Assert.True(vm.Eq.ConfigText.Contains("Filter: ON LSC Fc 80 Hz Gain 3.00 dB Q 1.00"), vm.Eq.ConfigText + vm.Eq.Status);
        Assert.Contains("Filter: ON PK Fc 100 Hz Gain 4.00 dB Q 4.32", vm.Eq.ConfigText);
        Assert.Contains("GraphicEQ: 1000 0.00; 2000 -2.50", vm.Eq.ConfigText);
        Assert.Contains("Filter: ON HPQ Fc 25 Hz Q 0.5412", vm.Eq.ConfigText);
        Assert.Contains("Filter: ON HPQ Fc 25 Hz Q 1.3066", vm.Eq.ConfigText);
        Assert.Contains(vm.Eq.Plots, p => p.Title == "EQ layers");

        var daemon = new FakeDaemon();                       // the real preset, a fake daemon
        vm.Eq.DaemonFactory = () => daemon;
        _dialogs.Answer = true;
        await vm.Eq.ApplyToDaemonAsync();
        Assert.True(daemon.Filters is not null, vm.Eq.Status + "\n" + vm.Eq.Summary);
        Assert.Contains(new EqFilter("LSC", 80, 1.0, 3.0), daemon.Filters!);
        Assert.Contains(daemon.Filters!, f => f.Type == "PK" && f.Fc == 100 && f.GainDb == 4.0);
        Assert.Equal(new[] { 0.5412, 1.3066 }, daemon.Filters!.Where(f => f.Type == "HP").Select(f => f.Q));
        Assert.Equal(vm.Eq.AutoFilters.Count, daemon.Filters!.Count(f => !f.Enabled));   // switched-off auto filters ride along, off
        Assert.Equal(16384, daemon.Fir!.Count);   // curvegen.fir.DEFAULT_FIR_TAPS                        // the curve, as a FIR at 48 kHz

        await vm.Eq.SwitchBandsAsync(10);
        Assert.Equal(10, vm.Eq.Bands.Count);
        Assert.True(vm.Eq.Bands[2].Gain > 0);                // 125 Hz picks up the 100 Hz boost

        // eq-curvegen import: a REW export's filters join the user layer; a
        // config with a chain per channel asks, and L's is taken.
        var rew = Path.Combine(_t.Path, "rew.txt");
        File.WriteAllText(rew, "Filter Settings file\n\nRoom EQ V5.31\nNotes:\n\nEqualiser: Generic\n" +
                               "Filter  1: ON  PK       Fc   49.80 Hz  Gain  -7.10 dB  Q  6.170\nFilter  2: ON  None\n");
        _dialogs.PickedFile = rew;
        await vm.Eq.ImportConfigCommand.Execute();
        Assert.True(vm.Eq.UserFilters.Count == 3, vm.Eq.Status + "\n" + vm.Eq.Summary);
        Assert.Equal(49.8, vm.Eq.UserFilters[2].Fc);
        Assert.StartsWith("Imported rew.txt: 1 filter(s)", vm.Eq.Summary);
        var stereo = Path.Combine(_t.Path, "stereo.txt");
        File.WriteAllText(stereo, "Channel: L\nFilter: ON PK Fc 70 Hz Gain -9 dB Q 5\nChannel: R\nFilter: ON HP Fc 30 Hz\nChannel: all\n");
        _dialogs.PickedFile = stereo;
        _dialogs.Asked.Clear();
        _dialogs.Answer = false;                             // the real tool refuses; not L, not R
        await vm.Eq.ImportConfigCommand.Execute();
        Assert.Equal(2, _dialogs.Asked.Count);
        Assert.Equal(3, vm.Eq.UserFilters.Count);
        _dialogs.Answer = true;                              // L
        await vm.Eq.ImportConfigCommand.Execute();
        Assert.True(vm.Eq.UserFilters.Count == 4, vm.Eq.Status + "\n" + vm.Eq.Summary);
        Assert.Equal(70, vm.Eq.UserFilters[3].Fc);
    }

    private static string WriteImpulseWav(string path, int sr = 48000, int n = 8192)
    {
        using var w = new BinaryWriter(File.Create(path));
        w.Write("RIFF"u8); w.Write(36 + n * 2); w.Write("WAVE"u8);
        w.Write("fmt "u8); w.Write(16); w.Write((short)1); w.Write((short)1); w.Write(sr); w.Write(sr * 2); w.Write((short)2); w.Write((short)16);
        w.Write("data"u8); w.Write(n * 2);
        for (int i = 0; i < n; i++) w.Write((short)(i == 100 ? 30000 : 0));
        return path;
    }

    [Fact]
    public async Task ARenderError_IsShown_AndCannotBeApplied()
    {
        var vm = Vm();
        await vm.Eq.NewProjectAsync();
        _runner.Behaviour = r => new ProcessResult(1, "", "ValueError: graphic band gains must be within +/-12 dB\n", false);
        await vm.Eq.RenderAsync();
        Assert.StartsWith("ERROR", vm.Eq.Status);
        Assert.Null(vm.Eq.RenderedConfig);
        Assert.Contains("ValueError", vm.Eq.Summary);
    }
}
