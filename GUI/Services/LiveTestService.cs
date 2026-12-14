using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using EqualizerGUI.Models;

namespace EqualizerGUI.Services;

/// <summary>Where the tools are: resolved from the settings at the moment a step runs.</summary>
public sealed record ToolPaths(string Python, string CurveGenDir)
{
    public string ToolsDir => Path.Combine(CurveGenDir, "tools");
    public string LiveTest => Path.Combine(ToolsDir, "livetest.py");
    public string Loopback => Path.Combine(ToolsDir, "loopback.py");
}

/// <param name="Target">A target / house curve file ('Hz dB' lines), or null for flat (or Harman).
/// CurveGen refuses it together with Harman, so a target wins and Harman is not passed.</param>
/// <param name="Mode">"parametric" or "graphic" (eq-curvegen eqapo, any channels), or
/// "hybrid", "fir", "inverse" (eq-curvegen autoeq: one curve, so one 'before' IR).</param>
/// <param name="CorrectRange">--correct-range (Hz); null = the whole range.</param>
/// <param name="HarmanBlend">--harman-blend with Harman: 0 = flat, 1 = the full Harman curve.</param>
/// <param name="Filters">--filters: the most filters a parametric or hybrid fit may use;
/// null = the tool's default (20 / 4). Ignored by the modes without filters.</param>
public sealed record CurveOptions(string Mode, bool Harman, double MaxGainDb, bool MatchChannels,
                                  string? Target = null, (double Lo, double Hi)? CorrectRange = null,
                                  double HarmanBlend = LiveTestService.DefaultHarmanBlend, int? Filters = null)
{
    /// <summary>The modes whose fit is a list of filters, so --filters means something.</summary>
    public bool UsesFilters => Mode is "parametric" or "hybrid";
    /// <summary>The modes eq-curvegen autoeq builds (an FIR in them), not eqapo.</summary>
    public static readonly string[] FirModes = { "hybrid", "fir", "inverse" };
    public bool IsFirMode => Array.IndexOf(FirModes, Mode) >= 0;
}

/// <summary>How a capture excites the speaker: livetest.py --method / --noise / --mls-order / --noise-dur.
/// MLS by default (2026-12-04, the thesis advisor's preference; livetest.py's default too).</summary>
public sealed record MethodOptions(string Method = "mls", string Noise = "pink", int MlsOrder = 16, double NoiseDur = 10.0)
{
    public static readonly MethodOptions Default = new();
    public static readonly MethodOptions Sweep = new("sweep");

    public IEnumerable<string> Args(bool includeMethod = true)
    {
        if (includeMethod) { yield return "--method"; yield return Method; }
        yield return "--noise"; yield return Noise;
        yield return "--mls-order"; yield return MlsOrder.ToString(CultureInfo.InvariantCulture);
        yield return "--noise-dur"; yield return NoiseDur.ToString("0.###", CultureInfo.InvariantCulture);
    }

    /// <summary>Rough playback time of one take, for the confirmation text.</summary>
    public double Seconds(string method, int sampleRate = 48000) => method switch
    {
        "mls" => 4.0 * ((1 << MlsOrder) - 1) / sampleRate + 1.5,
        "noise" => NoiseDur + 1.5,
        _ => 7.5,
    };

    public string Label(string method) => method switch { "mls" => "MLS", "noise" => $"{Noise} noise", _ => "sweep" };
}

/// <summary>
/// Runs every live-test step as a subprocess (CurveGen/tools/livetest.py,
/// loopback.py, python -m curvegen.cli) and turns what it wrote into a
/// <see cref="RunEntry"/>. All the measurement and judging is Python's (and
/// pytest's); this class only builds argument lists, keeps the run folder
/// complete, and makes sure a failure always comes back as an error report
/// carrying the tool's stderr, never as silence.
/// </summary>
public sealed class LiveTestService
{
    private readonly IProcessRunner _runner;
    private readonly Func<ToolPaths> _paths;
    public ResultsStore Store { get; private set; }
    /// <summary>The input the microphone is on, 1-based (livetest.py --in-channel).</summary>
    public int InChannel { get; set; } = 1;

    public const double DefaultSilenceS = 2.0, MinSilenceS = 0.5, MaxSilenceS = 30.0;
    public const double DefaultMinSnrDb = 10.0, MaxMinSnrDb = 60.0;
    /// <summary>Silence recorded before each take (capture --silence, 0.5-30 s).</summary>
    public double SilenceS { get; set; } = DefaultSilenceS;
    /// <summary>Noise threshold, dB SNR (--min-snr): where the speaker was less than this
    /// above the silence is a dead zone every fit leaves alone; 0 = no dead zones.</summary>
    public double MinSnrDb { get; set; } = DefaultMinSnrDb;
    private string[] MinSnrArgs => new[] { "--min-snr", F(MinSnrDb) };
    private string[] InArgs => new[] { "--in-channel", InChannel.ToString(CultureInfo.InvariantCulture) };

    public LiveTestService(IProcessRunner runner, Func<ToolPaths> paths, ResultsStore store)
    {
        _runner = runner;
        _paths = paths;
        Store = store;
    }

    public void UseStore(ResultsStore store) => Store = store;

    private static string F(double v) => v.ToString("0.#####", CultureInfo.InvariantCulture);

    /// <summary>The GUI's Harman blend: the full curve. eq-curvegen's own default
    /// (--harman alone) is 0.5, halfway to flat, which the GUI used to send
    /// without showing it.</summary>
    public const double DefaultHarmanBlend = 1.0;

    /// <summary>--target FILE, or --harman --harman-blend B, or nothing (flat). Never both:
    /// CurveGen refuses that.</summary>
    public static IEnumerable<string> TargetArgs(string? target, bool harman, double harmanBlend = DefaultHarmanBlend)
    {
        if (!string.IsNullOrWhiteSpace(target)) { yield return "--target"; yield return target; }
        else if (harman)
        {
            yield return "--harman";
            yield return "--harman-blend";
            yield return F(Math.Clamp(harmanBlend, 0, 1));
        }
    }

    private static IEnumerable<string> CalArgs(string? micCal, int smoothing)
    {
        if (!string.IsNullOrWhiteSpace(micCal)) { yield return "--mic-cal"; yield return micCal; }
        yield return "--smoothing";
        yield return smoothing.ToString(CultureInfo.InvariantCulture);
    }

    // ── Steps ────────────────────────────────────────────────────────────────

    public async Task<(RunEntry Run, List<AudioDevice> Devices)> ListDevicesAsync(CancellationToken ct)
    {
        var run = await LiveTestAsync("devices", "Audio devices", new[] { "devices" }, null, ct);
        return (run, AudioDevice.FromReport(run.Report));
    }

    public Task<RunEntry> LevelCheckAsync(string outDev, string inDev, double amp, string channel,
                                          Action<string>? onLine, CancellationToken ct) =>
        LiveTestAsync("level", "Level check", new[]
        {
            "level", "--out-dev", outDev, "--in-dev", inDev, "--amp", F(amp), "--channel", channel,
            "--in-channel", InChannel.ToString(CultureInfo.InvariantCulture),
        }, onLine, ct);

    /// <summary>N sweeps of one channel; the IRs land in the run folder as &lt;role&gt;_&lt;CH&gt;_take&lt;k&gt;.wav.</summary>
    public Task<RunEntry> CaptureAsync(string role, string outDev, string inDev, double amp, string channel,
                                       int takes, string? micCal, int smoothing,
                                       Action<string>? onLine, CancellationToken ct, MethodOptions? method = null)
    {
        method ??= MethodOptions.Default;
        var dir = Store.CreateRunDir($"{role}-{channel}");
        var args = new List<string>
        {
            "capture", "--out-dev", outDev, "--in-dev", inDev, "--amp", F(amp), "--channel", channel,
            "--takes", takes.ToString(CultureInfo.InvariantCulture),
            "--prefix", Path.Combine(dir, $"{role}_{channel}"),
            "--silence", F(SilenceS),
        };
        args.AddRange(MinSnrArgs);
        args.AddRange(InArgs);
        args.AddRange(method.Args());
        args.AddRange(CalArgs(micCal, smoothing));
        return RunInDirAsync(dir, "capture", $"Measure {role} ({channel}, {method.Label(method.Method)})", _paths().Python,
                             Prepend(_paths().LiveTest, args), _paths().ToolsDir, onLine, ct);
    }

    /// <summary>One take per method on the same channel, overlaid (livetest.py compare-methods).</summary>
    public Task<RunEntry> CompareMethodsAsync(string outDev, string inDev, double amp, string channel,
                                              IReadOnlyList<string> methods, MethodOptions opt, string? micCal,
                                              int smoothing, Action<string>? onLine, CancellationToken ct)
    {
        if (methods.Count == 0) throw new InvalidOperationException("Tick at least one method to compare.");
        var dir = Store.CreateRunDir($"methods-{channel}");
        var args = new List<string>
        {
            "compare-methods", "--out-dev", outDev, "--in-dev", inDev, "--amp", F(amp), "--channel", channel,
            "--methods", string.Join(",", methods), "--prefix", Path.Combine(dir, $"methods_{channel}"),
        };
        args.AddRange(InArgs);
        args.AddRange(opt.Args(includeMethod: false));
        args.AddRange(CalArgs(micCal, smoothing));
        return RunInDirAsync(dir, "compare-methods", $"Measurement methods ({channel})", _paths().Python,
                             Prepend(_paths().LiveTest, args), _paths().ToolsDir, onLine, ct);
    }

    /// <summary>eq-curvegen eqapo into the run folder, then livetest predict on it.</summary>
    public async Task<RunEntry> GenerateCurveAsync(IReadOnlyDictionary<string, string> beforeIrs, CurveOptions opt,
                                                   string? micCal, int smoothing,
                                                   Action<string>? onLine, CancellationToken ct)
    {
        if (beforeIrs.Count == 0)
            throw new InvalidOperationException("Measure 'before' first: there is nothing to correct.");
        if (opt.IsFirMode && beforeIrs.Count != 1)
            throw new InvalidOperationException(
                $"The {opt.Mode} mode fits one curve: measure one channel (or 'all'), or use parametric / graphic for L and R.");
        var p = _paths();
        var dir = Store.CreateRunDir($"curve-{opt.Mode}");
        var config = Path.Combine(dir, "curve.txt");
        // The same correction as a version-2 preset too, for eq-daemon (DaemonPresetName).
        var tool = opt.IsFirMode ? "autoeq" : "eqapo";
        var cg = opt.IsFirMode
            ? new List<string> { "-m", "curvegen.cli", "autoeq", "--ir", beforeIrs.Values.First(),
                                 "--project", Path.Combine(dir, LayersProjectName), "--eqapo", config,
                                 "--preset", Path.Combine(dir, CurvePresetName),
                                 "--mode", opt.Mode, "--max-gain", F(opt.MaxGainDb) }
            : new List<string> { "-m", "curvegen.cli", "eqapo", "--ir", "--output", config,
                                 "--preset", Path.Combine(dir, CurvePresetName),
                                 "--mode", opt.Mode, "--max-gain", F(opt.MaxGainDb) };
        if (opt.IsFirMode) { }
        else if (beforeIrs.Count == 1)
            cg.AddRange(new[] { "--input", beforeIrs.Values.First() });
        else
        {
            foreach (var (label, path) in beforeIrs.OrderBy(kv => kv.Key, StringComparer.Ordinal))
                cg.AddRange(new[] { "--channel-input", $"{label}={path}" });
            if (opt.MatchChannels) cg.Add("--match-channels");
        }
        if (opt.CorrectRange is { } cr) cg.AddRange(new[] { "--correct-range", F(cr.Lo), F(cr.Hi) });
        if (opt.UsesFilters && opt.Filters is { } n)
            cg.AddRange(new[] { "--filters", n.ToString(CultureInfo.InvariantCulture) });
        cg.AddRange(TargetArgs(opt.Target, opt.Harman, opt.HarmanBlend));
        cg.AddRange(MinSnrArgs);
        if (!string.IsNullOrWhiteSpace(micCal)) cg.AddRange(new[] { "--mic-cal", micCal });

        var started = DateTime.Now;
        var gen = await _runner.RunAsync(new ProcessRequest(p.Python, cg, p.CurveGenDir), onLine, ct);
        var log = new StringBuilder();
        AppendLog(log, p.Python, cg, gen);
        if (!gen.Started || gen.Cancelled || gen.ExitCode != 0 || !File.Exists(config))
        {
            var why = !gen.Started ? gen.StartError!
                    : gen.Cancelled ? "Cancelled."
                    : $"eq-curvegen {tool} failed (exit {gen.ExitCode}).";
            var report = LiveTestReport.Error("predict", "Correction curve",
                new[] { why }.Concat(Tail(gen.Stderr.Length > 0 ? gen.Stderr : gen.Stdout)));
            return Finish(dir, "predict", "Correction curve", started, cg.Prepend(p.Python), gen, report, log.ToString());
        }

        var args = new List<string> { "predict", "--config", config };
        foreach (var (label, path) in beforeIrs.OrderBy(kv => kv.Key, StringComparer.Ordinal))
            args.AddRange(new[] { "--channel-ir", $"{label}={path}" });
        args.AddRange(CalArgs(micCal, smoothing));
        if (!string.IsNullOrWhiteSpace(opt.Target)) args.AddRange(new[] { "--target", opt.Target });
        return await RunInDirAsync(dir, "predict", $"Correction curve ({opt.Mode})", p.Python,
                                   Prepend(p.LiveTest, args), p.ToolsDir, onLine, ct, log.ToString());
    }

    public Task<RunEntry> CompareAsync(string config, IReadOnlyDictionary<string, string> before,
                                       IReadOnlyDictionary<string, string> after, string mode,
                                       IReadOnlyDictionary<string, double>? referenceRms,
                                       string? micCal, int smoothing, Action<string>? onLine, CancellationToken ct,
                                       string? target = null)
    {
        var args = new List<string> { "compare", "--config", config, "--mode", mode };
        foreach (var (label, path) in before.OrderBy(kv => kv.Key, StringComparer.Ordinal))
        {
            if (!after.TryGetValue(label, out var a))
                throw new InvalidOperationException($"No 'after' measurement for channel {label}.");
            args.AddRange(new[] { "--before-ir", $"{label}={path}", "--after-ir", $"{label}={a}" });
        }
        foreach (var (label, rms) in referenceRms ?? new Dictionary<string, double>())
            args.AddRange(new[] { "--reference-rms", $"{label}={F(rms)}" });
        args.AddRange(CalArgs(micCal, smoothing));
        if (!string.IsNullOrWhiteSpace(target)) args.AddRange(new[] { "--target", target });
        return LiveTestAsync("compare", $"Correction result ({mode})", args, onLine, ct);
    }

    public Task<RunEntry> L2ConfigsAsync(CancellationToken ct)
    {
        var dir = Store.CreateRunDir("l2configs");
        return RunInDirAsync(dir, "l2configs", "L2 test configs", _paths().Python,
            Prepend(_paths().LiveTest, new[] { "l2configs", "--out-dir", dir }), _paths().ToolsDir, null, ct);
    }

    /// <summary>The curve's version-2 preset, next to its curve.txt, for eq-daemon.</summary>
    public const string CurvePresetName = "curve.json";

    /// <param name="recordDevice">eq-daemon: record this endpoint's loopback (the
    /// daemon's sink) instead of <paramref name="device"/>'s (its source), check the
    /// daemon's drift counters around each take, and judge against
    /// <paramref name="expectPreset"/> (what was sent to it) rather than a config.</param>
    public Task<RunEntry> LoopbackAsync(string testId, string device, string? expectConfig, double amp,
                                        Action<string>? onLine, CancellationToken ct,
                                        string? recordDevice = null, string? expectPreset = null)
    {
        var dir = Store.CreateRunDir($"loopback-{testId}");
        var args = new List<string> { "--device", device, "--amp", F(amp) };
        if (!string.IsNullOrWhiteSpace(recordDevice))
            args.AddRange(new[] { "--record", recordDevice, "--daemon" });
        if (!string.IsNullOrWhiteSpace(expectPreset))
        {
            var copy = Path.Combine(dir, "expected_preset.json");
            File.Copy(expectPreset, copy, overwrite: true);
            args.AddRange(new[] { "--expect-preset", copy });
        }
        else if (!string.IsNullOrWhiteSpace(expectConfig))
        {
            // Keep the exact expectation with the result, so a reopened run says what it judged against.
            var copy = Path.Combine(dir, "expected_config.txt");
            File.Copy(expectConfig, copy, overwrite: true);
            args.AddRange(new[] { "--expect", copy });
        }
        return RunInDirAsync(dir, "loopback", $"{testId} loopback", _paths().Python,
                             Prepend(_paths().Loopback, args), _paths().ToolsDir, onLine, ct);
    }

    // ── EQ layers (curvegen/layers.py) ───────────────────────────────────────

    public const string LayersConfigName = "config.txt";
    public const string LayersProjectName = "project.json";
    /// <summary>The same chain as a version-2 filter preset, for eq-daemon (set_filters).</summary>
    public const string LayersPresetName = "engine.json";

    /// <summary>
    /// eq-curvegen autoeq: fit the auto layer of <paramref name="project"/> to
    /// an IR (the graphic and user layers are kept), in a new run folder. The
    /// folder gets the combined config, the report and a copy of the project
    /// as it was fitted.
    /// </summary>
    /// <param name="mode">--mode: "parametric"; "hybrid" (the filters stay wide,
    /// Q 0.4-1.4, and the precise rest becomes curve points the engine runs as
    /// its FIR, Equalizer APO a second GraphicEQ line); "fir" (no filters, the
    /// whole correction as those points, notches left alone); or "inverse"
    /// (the same, the response flipped with every dip filled).</param>
    /// <param name="firMaxHz">In the FIR modes, the highest frequency the FIR
    /// corrects (--fir-max-hz); null or &lt;= 0 = the whole fit range.</param>
    /// <param name="fitSmoothing">--fit-smoothing (N for 1/N octave, or "var");
    /// null = the mode's default.</param>
    /// <param name="notchDepthDb">FIR and inverse modes: --notch-depth (0 = fill every dip);
    /// null = the tool's default.</param>
    /// <param name="correctRange">--correct-range: the only range corrected (Hz);
    /// null = the whole range.</param>
    public async Task<RunEntry> AutoEqAsync(string ir, string project, int bands, int filters, double maxGainDb,
                                            bool harman, string? micCal, Action<string>? onLine, CancellationToken ct,
                                            string? target = null, string mode = "parametric", double? firMaxHz = null,
                                            string? fitSmoothing = null, double? notchDepthDb = null,
                                            (double Lo, double Hi)? correctRange = null,
                                            double harmanBlend = DefaultHarmanBlend)
    {
        var p = _paths();
        var dir = Store.CreateRunDir("autoeq");
        var config = Path.Combine(dir, LayersConfigName);
        var args = new List<string>
        {
            "-m", "curvegen.cli", "autoeq", "--ir", ir, "--project", project,
            "--bands", bands.ToString(CultureInfo.InvariantCulture),
            "--filters", filters.ToString(CultureInfo.InvariantCulture),
            "--max-gain", F(maxGainDb), "--eqapo", config,
            "--mode", mode,
        };
        if (mode != "parametric" && firMaxHz is > 0) args.AddRange(new[] { "--fir-max-hz", F(firMaxHz.Value) });
        if (!string.IsNullOrWhiteSpace(fitSmoothing)) args.AddRange(new[] { "--fit-smoothing", fitSmoothing });
        if (mode is "fir" or "inverse" && notchDepthDb is { } nd) args.AddRange(new[] { "--notch-depth", F(nd) });
        if (correctRange is { } cr) args.AddRange(new[] { "--correct-range", F(cr.Lo), F(cr.Hi) });
        args.AddRange(MinSnrArgs);
        args.AddRange(TargetArgs(target, harman, harmanBlend));
        if (!string.IsNullOrWhiteSpace(micCal)) args.AddRange(new[] { "--mic-cal", micCal });
        var run = await RunInDirAsync(dir, "autoeq", "Auto-EQ", p.Python, args, p.CurveGenDir, onLine, ct);
        return WithLayerFiles(run, project);
    }

    /// <summary>
    /// eq-curvegen layers: render a project to the combined Equalizer APO
    /// config and the layers plot, in <paramref name="dir"/> (a fixed preview
    /// folder, or a new run folder when the result is to be kept).
    /// <paramref name="bands"/> switches the graphic band set first, keeping
    /// its shape, and saves the project. With <paramref name="enginePreset"/>
    /// it also writes the chain as a filter preset (<see cref="LayersPresetName"/>,
    /// <c>--preset</c>) for eq-daemon, recorded as the report's "preset" file;
    /// a missing preset then makes the run an error.
    /// </summary>
    public async Task<RunEntry> RenderLayersAsync(string project, string dir, int? bands,
                                                  Action<string>? onLine, CancellationToken ct,
                                                  bool enginePreset = false, string? curveFile = null)
    {
        var p = _paths();
        Directory.CreateDirectory(dir);
        var config = Path.Combine(dir, LayersConfigName);
        var preset = Path.Combine(dir, LayersPresetName);
        if (File.Exists(config)) File.Delete(config);
        if (File.Exists(preset)) File.Delete(preset);
        var args = new List<string> { "-m", "curvegen.cli", "layers", "--project", project, "--eqapo", config };
        if (bands is { } n) args.AddRange(new[] { "--bands", n.ToString(CultureInfo.InvariantCulture) });
        if (enginePreset) args.AddRange(new[] { "--preset", preset });
        if (!string.IsNullOrWhiteSpace(curveFile)) args.AddRange(new[] { "--curve", curveFile });
        var run = await RunInDirAsync(dir, "layers", "EQ layers", p.Python, args, p.CurveGenDir, onLine, ct);
        run = WithLayerFiles(run, project);
        if (enginePreset && !run.Report.IsError)
        {
            if (File.Exists(preset)) run.Report.Files["preset"] = preset;
            else
            {
                run.Report.Verdict = "error";
                run.Report.Summary.Insert(0, $"eq-curvegen wrote no {LayersPresetName}.");
            }
        }
        return run;
    }

    /// <summary>
    /// eq-curvegen import: add an Equalizer APO config's or a Room EQ Wizard
    /// filter export's filters to the project's user layer and its GraphicEQ
    /// to the curve layer (curvegen/eqapo_import.py), then render like
    /// <see cref="RenderLayersAsync"/> into <paramref name="dir"/>.
    /// <paramref name="channel"/> picks one channel's chain from a file that
    /// treats channels differently (CurveGen refuses such a file without it).
    /// A refused import leaves the project file as it was.
    /// </summary>
    public async Task<RunEntry> ImportIntoProjectAsync(string project, string dir, string file, string? channel,
                                                       Action<string>? onLine, CancellationToken ct)
    {
        var p = _paths();
        Directory.CreateDirectory(dir);
        var config = Path.Combine(dir, LayersConfigName);
        if (File.Exists(config)) File.Delete(config);
        var args = new List<string> { "-m", "curvegen.cli", "import", "--input", file, "--project", project, "--eqapo", config };
        if (!string.IsNullOrWhiteSpace(channel)) args.AddRange(new[] { "--channel", channel });
        var run = await RunInDirAsync(dir, "import", "Import", p.Python, args, p.CurveGenDir, onLine, ct);
        return WithLayerFiles(run, project);
    }

    /// <summary>The layers report lists no files; record the config written and a project snapshot.</summary>
    private static RunEntry WithLayerFiles(RunEntry run, string project)
    {
        if (run.Report.IsError) return run;
        var config = Path.Combine(run.Folder, LayersConfigName);
        if (!File.Exists(config))
        {
            run.Report.Verdict = "error";
            run.Report.Summary.Insert(0, $"eq-curvegen wrote no {LayersConfigName}.");
            return run;
        }
        run.Report.Files["config"] = config;
        var snapshot = Path.Combine(run.Folder, LayersProjectName);
        try
        {
            if (!string.Equals(Path.GetFullPath(project), Path.GetFullPath(snapshot), StringComparison.OrdinalIgnoreCase))
                File.Copy(project, snapshot, overwrite: true);
            run.Report.Files["project"] = snapshot;
        }
        catch (IOException) { /* the snapshot is a convenience; the config is what matters */ }
        return run;
    }

    // ── Plumbing ─────────────────────────────────────────────────────────────

    private static List<string> Prepend(string script, IEnumerable<string> args) => new[] { script }.Concat(args).ToList();

    private Task<RunEntry> LiveTestAsync(string kind, string title, IEnumerable<string> args,
                                         Action<string>? onLine, CancellationToken ct)
    {
        var dir = Store.CreateRunDir(kind);
        return RunInDirAsync(dir, kind, title, _paths().Python, Prepend(_paths().LiveTest, args),
                             _paths().ToolsDir, onLine, ct);
    }

    private async Task<RunEntry> RunInDirAsync(string dir, string kind, string title, string exe,
                                               List<string> args, string cwd, Action<string>? onLine,
                                               CancellationToken ct, string logPrefix = "")
    {
        var reportPath = Path.Combine(dir, ResultsStore.ReportName);
        args = args.Concat(new[] { "--json", reportPath }).ToList();
        var started = DateTime.Now;
        if (File.Exists(reportPath)) File.Delete(reportPath);
        var result = await _runner.RunAsync(new ProcessRequest(exe, args, cwd), onLine, ct);

        var log = new StringBuilder(logPrefix);
        AppendLog(log, exe, args, result);
        LiveTestReport report;
        if (!result.Started)
            report = LiveTestReport.Error(kind, title, new[]
            {
                result.StartError!,
                "Check the Python path in Setup (it should be the repo's .venv\\Scripts\\python.exe).",
            });
        else if (result.Cancelled)
            report = LiveTestReport.Error(kind, title, new[] { "Cancelled by the operator; playback was stopped." }
                .Concat(Tail(result.Stderr)));
        else if (File.Exists(reportPath))
        {
            try { report = LiveTestReport.Load(reportPath); }
            catch (JsonException ex)
            {
                report = LiveTestReport.Error(kind, title, new[] { $"Unreadable report: {ex.Message}" }.Concat(Tail(result.Stderr)));
            }
        }
        else
            // The tool died before writing its report: an import error, a bad
            // argument, argparse. Its stderr is the only explanation there is.
            report = LiveTestReport.Error(kind, title,
                new[] { $"{Path.GetFileName(args.FirstOrDefault() ?? exe)} exited with code {result.ExitCode} and wrote no report." }
                    .Concat(Tail(result.Stderr.Length > 0 ? result.Stderr : result.Stdout)));

        if (report.Kind.Length == 0) report.Kind = kind;
        return Finish(dir, kind, title, started, args.Prepend(exe), result, report, log.ToString());
    }

    private static RunEntry Finish(string dir, string kind, string title, DateTime started, IEnumerable<string> command,
                                   ProcessResult result, LiveTestReport report, string log)
    {
        var manifest = new RunManifest
        {
            Kind = kind, Title = report.Title.Length > 0 ? report.Title : title,
            Started = started, Finished = DateTime.Now, ExitCode = result.ExitCode,
            Cancelled = result.Cancelled, Verdict = report.Verdict, Command = command.ToList(),
        };
        try
        {
            ResultsStore.WriteManifest(dir, manifest);
            File.WriteAllText(Path.Combine(dir, ResultsStore.LogName), log);
            var reportPath = Path.Combine(dir, ResultsStore.ReportName);
            if (!File.Exists(reportPath))
                File.WriteAllText(reportPath, JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = true }));
        }
        catch (IOException) { /* the result is still shown; only reopening it later is lost */ }
        return new RunEntry { Folder = dir, Manifest = manifest, Report = report, Log = log };
    }

    private static void AppendLog(StringBuilder log, string exe, IEnumerable<string> args, ProcessResult r)
    {
        log.AppendLine("> " + string.Join(" ", new[] { exe }.Concat(args).Select(Quote)));
        log.AppendLine($"exit {r.ExitCode}{(r.Cancelled ? " (cancelled)" : "")}{(r.StartError is { } e ? " -- " + e : "")}");
        if (r.Stdout.Length > 0) log.AppendLine("--- stdout").Append(r.Stdout);
        if (r.Stderr.Length > 0) log.AppendLine("--- stderr").Append(r.Stderr);
        log.AppendLine();
    }

    private static string Quote(string a) => a.Contains(' ') ? $"\"{a}\"" : a;

    private static IEnumerable<string> Tail(string text, int lines = 15) =>
        text.Split('\n').Select(l => l.TrimEnd('\r')).Where(l => l.Length > 0).TakeLast(lines);
}
