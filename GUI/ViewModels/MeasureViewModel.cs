using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reactive;
using System.Reactive.Linq;
using System.Threading;
using System.Threading.Tasks;
using EqualizerGUI.Models;
using EqualizerGUI.Services;
using ReactiveUI;

namespace EqualizerGUI.ViewModels;

/// <summary>
/// The Measure &amp; Test tab: LIVE_TEST_PLAN.md L2 (digital loopback) and L3
/// (acoustic loop) driven from buttons, every result drawn from the tool's
/// JSON report.
///
/// Safety rules, all enforced here and pinned by GUI.Tests:
/// nothing plays at startup or without an explicit click *and* a confirmation
/// naming the device, channel and level; the acoustic level starts at
/// <see cref="LiveTestSafety.DefaultAcousticDb"/> every time and is clamped to
/// <see cref="LiveTestSafety.MaxAcousticDb"/> (and livetest.py refuses above
/// it again); Equalizer APO's config.txt is only touched through
/// <see cref="EqApoSession"/>, which backs it up first.
/// </summary>
public sealed class MeasureViewModel : ReactiveObject
{
    private readonly IDialogService _dialogs;
    private readonly IProcessRunner _runner;
    private readonly Action<Action> _post;
    private readonly string? _settingsPath;
    private readonly LiveTestSettings _settings;
    private readonly LiveTestService _service;
    private CancellationTokenSource? _cts;

    /// <summary>Seconds to let Equalizer APO reload after live_test.txt changes.</summary>
    public TimeSpan ReloadDelay { get; set; } = TimeSpan.FromSeconds(3);

    public MeasureViewModel(IDialogService dialogs, IProcessRunner? runner = null,
                            Action<Action>? post = null, string? settingsPath = null,
                            IDaemonHost? daemonHost = null)
    {
        _dialogs = dialogs;
        _daemonHost = daemonHost ?? new DaemonHost();
        _runner = runner ?? new ProcessRunner();
        _post = post ?? (a => Avalonia.Threading.Dispatcher.UIThread.Post(a));
        _settingsPath = settingsPath;
        _settings = LiveTestSettings.Load(settingsPath);

        var cg = !string.IsNullOrWhiteSpace(_settings.CurveGenDir) ? _settings.CurveGenDir : ToolLocator.FindCurveGenDir() ?? "";
        _curveGenDir = cg;
        _pythonPath = !string.IsNullOrWhiteSpace(_settings.PythonPath) ? _settings.PythonPath : ToolLocator.FindPython(cg.Length > 0 ? cg : null);
        _resultsRoot = !string.IsNullOrWhiteSpace(_settings.ResultsRoot) ? _settings.ResultsRoot : ToolLocator.DefaultResultsRoot();
        _eqApoConfigDir = !string.IsNullOrWhiteSpace(_settings.EqApoConfigDir) ? _settings.EqApoConfigDir : ToolLocator.FindEqApoConfigDir();
        _micCalPath = _settings.MicCalPath;
        _targetPath = _settings.TargetCurvePath;
        _outputDevice = _settings.OutputDevice;
        _inputDevice = _settings.InputDevice;
        _loopbackDevice = _settings.LoopbackDevice;
        _takes = Math.Clamp(_settings.Takes, 1, 10);
        _silenceS = ClampSilence(_settings.SilenceS);
        _minSnrDb = ClampMinSnr(_settings.MinSnrDb);
        _smoothingIndex = Math.Clamp(_settings.SmoothingIndex, 0, SmoothingOptions.Count - 1);
        _engineIndex = _settings.Engine switch { "eqapo" => 0, "winapo" => 2, _ => 1 };
        _sinkDevice = _settings.DaemonSink;
        _daemonLatencyMs = Math.Clamp(_settings.DaemonLatencyMs, 5, 2000);

        _service = new LiveTestService(_runner, () => new ToolPaths(PythonPath, CurveGenDir), new ResultsStore(ResultsRoot));
        _inChannelIndex = Math.Max(_settings.InChannel - 1, 0);
        _service.InChannel = _inChannelIndex + 1;
        _service.SilenceS = _silenceS;
        _service.MinSnrDb = _minSnrDb;

        var idle = this.WhenAnyValue(x => x.IsBusy).Select(b => !b);
        RefreshDevicesCommand = ReactiveCommand.CreateFromTask(RefreshDevicesAsync, idle);
        LevelCheckCommand = ReactiveCommand.CreateFromTask(LevelCheckAsync, idle);
        MeasureBeforeCommand = ReactiveCommand.CreateFromTask(() => MeasureAsync("before"), idle);
        MeasureAfterCommand = ReactiveCommand.CreateFromTask(() => MeasureAsync("after"), idle);
        GenerateCurveCommand = ReactiveCommand.CreateFromTask(GenerateCurveAsync, idle);
        CompareMethodsCommand = ReactiveCommand.CreateFromTask(CompareMethodsAsync, idle);
        StartSessionCommand = ReactiveCommand.CreateFromTask(StartSessionAsync, idle);
        ApplyCurveCommand = ReactiveCommand.CreateFromTask(ApplyCurveAsync, idle);
        BypassCommand = ReactiveCommand.CreateFromTask(BypassAsync, idle);
        RestoreCommand = ReactiveCommand.CreateFromTask(RestoreAsync, idle);
        SignInCommand = ReactiveCommand.CreateFromTask(ToggleSignInAsync, idle);
        LoopbackCommand = ReactiveCommand.CreateFromTask<string>(LoopbackAsync, idle);
        CancelCommand = ReactiveCommand.Create(Cancel, this.WhenAnyValue(x => x.IsBusy));
        NewSessionCommand = ReactiveCommand.Create(NewResultsSession, idle);
        OpenSessionCommand = ReactiveCommand.CreateFromTask(OpenSessionAsync, idle);
        ExportPngCommand = ReactiveCommand.Create(ExportPng);
        OpenRunFolderCommand = ReactiveCommand.Create(OpenRunFolder);
        BrowseMicCalCommand = ReactiveCommand.CreateFromTask(async () =>
        {
            var p = await _dialogs.PickFileAsync("Microphone calibration file", "*.txt", "*.frd", "*.cal");
            if (p is not null) MicCalPath = p;
        });
        ClearMicCalCommand = ReactiveCommand.Create(() => { MicCalPath = ""; });
        BrowseTargetCommand = ReactiveCommand.CreateFromTask(async () =>
        {
            var p = await _dialogs.PickFileAsync("Target / house curve file", "*.txt", "*.frd", "*.csv");
            if (p is not null) TargetPath = p;
        });
        ClearTargetCommand = ReactiveCommand.Create(() => { TargetPath = ""; });
        BrowsePythonCommand = ReactiveCommand.CreateFromTask(async () =>
        {
            var p = await _dialogs.PickFileAsync("Python executable", "python*.exe", "python*");
            if (p is not null) PythonPath = p;
        });
        BrowseCurveGenCommand = ReactiveCommand.CreateFromTask(async () =>
        {
            var p = await _dialogs.PickFolderAsync("CurveGen folder (contains tools\\livetest.py)");
            if (p is not null) CurveGenDir = p;
        });
        BrowseResultsCommand = ReactiveCommand.CreateFromTask(async () =>
        {
            var p = await _dialogs.PickFolderAsync("Results folder");
            if (p is not null) ResultsRoot = p;
        });
        BrowseEqApoCommand = ReactiveCommand.CreateFromTask(async () =>
        {
            var p = await _dialogs.PickFolderAsync("Equalizer APO config folder");
            if (p is not null) EqApoConfigDir = p;
        });

        if (!string.IsNullOrEmpty(_outputDevice)) OutputDevices.Add(new AudioDevice(_outputDevice, "output", 0, 0));
        if (!string.IsNullOrEmpty(_inputDevice)) InputDevices.Add(new AudioDevice(_inputDevice, "input", 0, 0));
        if (!string.IsNullOrEmpty(_loopbackDevice) && _loopbackDevice != _outputDevice)
            OutputDevices.Add(new AudioDevice(_loopbackDevice, "output", 0, 0));
        _selectedOutput = OutputDevices.FirstOrDefault(d => d.Name == _outputDevice);
        _selectedInput = InputDevices.FirstOrDefault(d => d.Name == _inputDevice);
        _selectedLoopback = OutputDevices.FirstOrDefault(d => d.Name == _loopbackDevice);
        if (!string.IsNullOrEmpty(_sinkDevice) && OutputDevices.All(d => d.Name != _sinkDevice))
            OutputDevices.Add(new AudioDevice(_sinkDevice, "output", 0, 0));
        _selectedSink = OutputDevices.FirstOrDefault(d => d.Name == _sinkDevice);
        _liveConfigLabel = ReadLiveConfigLabel();
        StatusLine = "Ready. Nothing plays until you press a measurement button and confirm.";
        Eq = new EqLayersViewModel(this);
    }

    /// <summary>The EQ layers tab (auto-EQ + graphic + user filters).</summary>
    public EqLayersViewModel Eq { get; }

    // ── Setup ────────────────────────────────────────────────────────────────

    private string _pythonPath, _curveGenDir, _resultsRoot, _eqApoConfigDir, _micCalPath;
    public string PythonPath { get => _pythonPath; set => this.RaiseAndSetIfChanged(ref _pythonPath, value); }
    public string CurveGenDir { get => _curveGenDir; set => this.RaiseAndSetIfChanged(ref _curveGenDir, value); }
    public string ResultsRoot
    {
        get => _resultsRoot;
        set
        {
            this.RaiseAndSetIfChanged(ref _resultsRoot, value);
            _service.UseStore(new ResultsStore(value));
            this.RaisePropertyChanged(nameof(SessionFolder));
        }
    }
    public string EqApoConfigDir
    {
        get => _eqApoConfigDir;
        set
        {
            this.RaiseAndSetIfChanged(ref _eqApoConfigDir, value);
            LiveConfigLabel = ReadLiveConfigLabel();
            this.RaisePropertyChanged(nameof(SessionStatus));
        }
    }
    public string MicCalPath
    {
        get => _micCalPath;
        set { this.RaiseAndSetIfChanged(ref _micCalPath, value); this.RaisePropertyChanged(nameof(MicCalStatus)); }
    }
    private string _targetPath;
    /// <summary>
    /// A target / house curve ('Hz dB' lines, REW format): the response wanted
    /// after correction instead of flat. Used by Generate curve, the EQ tab's
    /// auto-EQ, and the after-measurement comparison (which then judges
    /// closeness to it). Takes the place of the Harman option while set.
    /// </summary>
    public string TargetPath
    {
        get => _targetPath;
        set { this.RaiseAndSetIfChanged(ref _targetPath, value); this.RaisePropertyChanged(nameof(TargetStatus)); }
    }
    public string TargetStatus => string.IsNullOrWhiteSpace(TargetPath)
        ? (Harman ? $"Target: Harman in-room curve (Olive et al. 2013), blend {HarmanBlend:0.00} ({HarmanBlendText})" : "Target: flat")
        : File.Exists(TargetPath) ? $"Target: {Path.GetFileName(TargetPath)} (Harman is ignored while a target file is set)"
        : $"Target file not found: {TargetPath}";

    public string MicCalStatus => string.IsNullOrWhiteSpace(MicCalPath)
        ? "No microphone calibration: results include the mic's own response."
        : File.Exists(MicCalPath) ? $"Calibration: {Path.GetFileName(MicCalPath)} (subtracted from every measurement)"
        : $"Calibration file not found: {MicCalPath}";

    public ObservableCollection<AudioDevice> OutputDevices { get; } = new();
    public ObservableCollection<AudioDevice> InputDevices { get; } = new();

    private string _outputDevice, _inputDevice, _loopbackDevice;
    private AudioDevice? _selectedOutput, _selectedInput, _selectedLoopback;
    public AudioDevice? SelectedOutput
    {
        get => _selectedOutput;
        set
        {
            this.RaiseAndSetIfChanged(ref _selectedOutput, value);
            if (value is not null) _outputDevice = value.Name;
            UpdateChannelOptions();
        }
    }
    public AudioDevice? SelectedInput
    {
        get => _selectedInput;
        set
        {
            this.RaiseAndSetIfChanged(ref _selectedInput, value);
            if (value is not null) _inputDevice = value.Name;
            this.RaisePropertyChanged(nameof(InChannelOptions));
            if (value is not null && _inChannelIndex >= value.Channels) InChannelIndex = 0;
        }
    }
    public AudioDevice? SelectedLoopback
    {
        get => _selectedLoopback;
        set { this.RaiseAndSetIfChanged(ref _selectedLoopback, value); if (value is not null) _loopbackDevice = value.Name; }
    }

    public string AnechoicNote =>
        "In an anechoic chamber the measurement contains no room: a curve generated from it corrects the " +
        "speaker (and, without a calibration file, the microphone). It is not a room correction. Below the " +
        "chamber's cutoff frequency the chamber is not anechoic; read the low bands with that in mind.";

    // ── Level ────────────────────────────────────────────────────────────────

    private double _levelDb = LiveTestSafety.DefaultAcousticDb;
    /// <summary>Sweep level in dBFS. Always starts at the default; never persisted.</summary>
    public double LevelDb
    {
        get => _levelDb;
        set
        {
            this.RaiseAndSetIfChanged(ref _levelDb, LiveTestSafety.ClampAcoustic(Math.Round(value, 1)));
            this.RaisePropertyChanged(nameof(LevelText));
        }
    }
    public double MinLevelDb => LiveTestSafety.MinAcousticDb;
    public double MaxLevelDb => LiveTestSafety.MaxAcousticDb;
    public string LevelText => $"{LevelDb:+0.0;-0.0} dBFS (amplitude {LiveTestSafety.ToAmp(LevelDb):0.000})"
                               + (LevelDb > LiveTestSafety.LoudAcousticDb ? "  LOUD" : "");

    // Positions are Equalizer APO's names; livetest.py places them by the
    // device's own layout (RL/RR are outputs 3/4 on a 4-channel interface).
    // Plug and play: the menu offers what the selected output really opens
    // with (the devices step probes it), so RL/RR appear only on 4 channels.
    private static readonly (string Label, string[] Set)[] StereoChannels =
    {
        ("L", new[] { "L" }), ("R", new[] { "R" }),
        ("L then R (each speaker alone)", new[] { "L", "R" }), ("all (every output at once)", new[] { "all" }),
    };
    private static readonly (string Label, string[] Set)[] QuadChannels =
    {
        ("L", new[] { "L" }), ("R", new[] { "R" }),
        ("RL (rear left, output 3)", new[] { "RL" }), ("RR (rear right, output 4)", new[] { "RR" }),
        ("L then R (each speaker alone)", new[] { "L", "R" }),
        ("L, R, RL, RR (each of 4 speakers alone)", new[] { "L", "R", "RL", "RR" }),
        ("all (every output at once)", new[] { "all" }),
    };
    private (string Label, string[] Set)[] _channelSets = StereoChannels;
    public IReadOnlyList<string> ChannelOptions => _channelSets.Select(c => c.Label).ToList();
    private int _channelIndex;
    public int ChannelIndex
    {
        get => _channelIndex;
        set => this.RaiseAndSetIfChanged(ref _channelIndex, Math.Clamp(value, 0, _channelSets.Length - 1));
    }
    public IReadOnlyList<string> SelectedChannels => _channelSets[Math.Clamp(ChannelIndex, 0, _channelSets.Length - 1)].Set;

    private void UpdateChannelOptions()
    {
        var sets = (SelectedOutput?.SpeakerChannels ?? 2) >= 4 ? QuadChannels : StereoChannels;
        if (ReferenceEquals(sets, _channelSets)) return;
        var label = _channelSets[Math.Clamp(ChannelIndex, 0, _channelSets.Length - 1)].Label;
        _channelSets = sets;
        this.RaisePropertyChanged(nameof(ChannelOptions));
        var keep = Array.FindIndex(sets, c => c.Label == label);
        _channelIndex = -1;                       // force the ComboBox to re-read it
        ChannelIndex = keep >= 0 ? keep : 0;
    }

    /// <summary>The input the microphone is on (1-based); the input may have to be opened whole.</summary>
    public IReadOnlyList<string> InChannelOptions =>
        Enumerable.Range(1, Math.Max(SelectedInput?.Channels ?? 1, 1)).Select(i => $"Input {i}").ToList();
    private int _inChannelIndex;
    public int InChannelIndex
    {
        get => _inChannelIndex;
        set
        {
            this.RaiseAndSetIfChanged(ref _inChannelIndex, Math.Max(value, 0));
            _service.InChannel = _inChannelIndex + 1;
        }
    }

    // ── Acoustic ─────────────────────────────────────────────────────────────

    private int _takes;
    public int Takes { get => _takes; set => this.RaiseAndSetIfChanged(ref _takes, Math.Clamp(value, 1, 10)); }

    private static double ClampSilence(double s) =>
        double.IsFinite(s) ? Math.Clamp(s, LiveTestService.MinSilenceS, LiveTestService.MaxSilenceS)
                           : LiveTestService.DefaultSilenceS;
    private static double ClampMinSnr(double db) =>
        double.IsFinite(db) ? Math.Clamp(db, 0, LiveTestService.MaxMinSnrDb) : LiveTestService.DefaultMinSnrDb;

    /// <summary>Silence recorded before each take, for the background noise (0.5-30 s).</summary>
    private double _silenceS;
    public double SilenceS
    {
        get => _silenceS;
        set { this.RaiseAndSetIfChanged(ref _silenceS, ClampSilence(value)); _service.SilenceS = _silenceS; }
    }

    /// <summary>The noise threshold (dB SNR): below it a frequency is a dead zone the
    /// curve leaves alone (the capture report, Generate curve and the EQ tab's
    /// auto-EQ all use it). 0 = ignore the noise recording.</summary>
    private double _minSnrDb;
    public double MinSnrDb
    {
        get => _minSnrDb;
        set { this.RaiseAndSetIfChanged(ref _minSnrDb, ClampMinSnr(value)); _service.MinSnrDb = _minSnrDb; }
    }

    public IReadOnlyList<string> SmoothingOptions { get; } = new[] { "none", "1/1 octave", "1/3 octave", "1/6 octave", "1/12 octave", "1/24 octave" };
    private static readonly int[] SmoothingValues = { 0, 1, 3, 6, 12, 24 };
    private int _smoothingIndex;
    public int SmoothingIndex { get => _smoothingIndex; set => this.RaiseAndSetIfChanged(ref _smoothingIndex, value); }
    public int Smoothing => SmoothingValues[Math.Clamp(SmoothingIndex, 0, SmoothingValues.Length - 1)];

    // Measurement method (phase 1). Every method's level is its peak; MLS is
    // played a further 3 dB down by livetest.py, noise peaks at the level set.
    // MLS is the default (the thesis advisor's preference).
    public IReadOnlyList<string> MethodNames { get; } = new[] { "Sweep", "MLS", "Noise" };
    private static readonly string[] MethodIds = { "sweep", "mls", "noise" };
    private int _methodIndex = 1;
    public int MethodIndex
    {
        get => _methodIndex;
        set { this.RaiseAndSetIfChanged(ref _methodIndex, Math.Clamp(value, 0, 2)); this.RaisePropertyChanged(nameof(IsNoise)); }
    }
    public string Method => MethodIds[MethodIndex];
    public bool IsNoise => Method == "noise";
    public IReadOnlyList<string> NoiseNames { get; } = new[] { "Pink", "White" };
    private int _noiseIndex;
    public int NoiseIndex { get => _noiseIndex; set => this.RaiseAndSetIfChanged(ref _noiseIndex, Math.Clamp(value, 0, 1)); }
    public string Noise => NoiseIndex == 1 ? "white" : "pink";
    private int _mlsOrder = 16;
    public int MlsOrder { get => _mlsOrder; set => this.RaiseAndSetIfChanged(ref _mlsOrder, Math.Clamp(value, 10, 20)); }
    private double _noiseDur = 10.0;
    public double NoiseDur { get => _noiseDur; set => this.RaiseAndSetIfChanged(ref _noiseDur, Math.Clamp(value, 1, 60)); }
    public MethodOptions MethodOptions => new(Method, Noise, MlsOrder, NoiseDur);

    private bool _cmpSweep = true, _cmpMls = true, _cmpNoise = true;
    public bool CompareSweep { get => _cmpSweep; set => this.RaiseAndSetIfChanged(ref _cmpSweep, value); }
    public bool CompareMls { get => _cmpMls; set => this.RaiseAndSetIfChanged(ref _cmpMls, value); }
    public bool CompareNoise { get => _cmpNoise; set => this.RaiseAndSetIfChanged(ref _cmpNoise, value); }
    public IReadOnlyList<string> ComparedMethods =>
        new[] { (CompareSweep, "sweep"), (CompareMls, "mls"), (CompareNoise, "noise") }.Where(t => t.Item1).Select(t => t.Item2).ToList();

    /// <summary>Channel -> the first take's IR of the latest measurement.</summary>
    public Dictionary<string, string> BeforeIrs { get; } = new();
    public Dictionary<string, string> AfterIrs { get; } = new();
    public string BeforeStatus => BeforeIrs.Count == 0 ? "No 'before' measurement yet."
        : "Before: " + string.Join(", ", BeforeIrs.Select(kv => $"{kv.Key} = {Path.GetFileName(kv.Value)}"));

    // ── Correction ───────────────────────────────────────────────────────────

    // Auto-EQ (best-fit parametric: Fc, Q and gain per filter) is the default;
    // the 10-band graphic solver stays as an option, and is what L3.2 judges.
    // The three FIR modes are the EQ tab's (eq-curvegen autoeq: one curve, so
    // one 'before' measurement); the first two keep their indices.
    public IReadOnlyList<string> Modes { get; } = new[]
    {
        "Parametric filters (best fit)", "Graphic (10-band)",
        "Hybrid: wide filters + precise FIR", "FIR: one FIR, notches left alone",
        "Inverse: the response flipped, every dip filled",
    };
    private static readonly string[] ModeIds = { "parametric", "graphic", "hybrid", "fir", "inverse" };
    /// <summary>The range the curve corrects (--correct-range), default 20-300 Hz.</summary>
    public FrequencyRange CorrectRange { get; } = new();
    /// <summary>The hybrid mode's default filter ceiling: CurveGen's layers.HYBRID_FILTERS.</summary>
    public const int DefaultHybridFilters = 4;
    private int _modeIndex;
    /// <summary>Choosing parametric or hybrid moves the filter count to that mode's
    /// default (20 / 4), as on the EQ tab.</summary>
    public int ModeIndex
    {
        get => _modeIndex;
        set
        {
            if (value == _modeIndex) return;
            this.RaiseAndSetIfChanged(ref _modeIndex, value);
            if (Mode == "parametric") FilterCount = EqLayersViewModel.DefaultAutoFilters;
            else if (Mode == "hybrid") FilterCount = DefaultHybridFilters;
            this.RaisePropertyChanged(nameof(UsesFilters));
        }
    }
    public string Mode => ModeIds[Math.Clamp(ModeIndex, 0, ModeIds.Length - 1)];
    private int _filterCount = EqLayersViewModel.DefaultAutoFilters;
    /// <summary>--filters: the most filters the parametric or hybrid fit may use (a ceiling, not a count).</summary>
    public int FilterCount { get => _filterCount; set => this.RaiseAndSetIfChanged(ref _filterCount, Math.Clamp(value, 1, 30)); }
    public bool UsesFilters => Mode is "parametric" or "hybrid";
    private bool _harman;
    /// <summary>Off by default: in a chamber the target for a speaker is flat, and L3's RMS criteria assume flat.</summary>
    public bool Harman
    {
        get => _harman;
        set { this.RaiseAndSetIfChanged(ref _harman, value); this.RaisePropertyChanged(nameof(TargetStatus)); }
    }
    private double _harmanBlend = LiveTestService.DefaultHarmanBlend;
    /// <summary>How far toward the Harman curve the target goes (--harman-blend): 0 = flat,
    /// 1 = the full curve (the default, as the room profiles of TEST_RESULTS run 16 used).</summary>
    public double HarmanBlend
    {
        get => _harmanBlend;
        set
        {
            var v = double.IsFinite(value) ? Math.Round(Math.Clamp(value, 0, 1), 2) : LiveTestService.DefaultHarmanBlend;
            this.RaiseAndSetIfChanged(ref _harmanBlend, v);
            this.RaisePropertyChanged(nameof(HarmanBlendText));
            this.RaisePropertyChanged(nameof(TargetStatus));
        }
    }
    public string HarmanBlendText => _harmanBlend >= 1 ? "full Harman" : _harmanBlend <= 0 ? "flat" : $"{_harmanBlend * 100:0}% of the way to Harman";
    private double _maxGainDb = 12.0;
    public double MaxGainDb { get => _maxGainDb; set => this.RaiseAndSetIfChanged(ref _maxGainDb, Math.Clamp(value, 1, 20)); }
    private bool _matchChannels;
    public bool MatchChannels { get => _matchChannels; set => this.RaiseAndSetIfChanged(ref _matchChannels, value); }

    private string? _curveConfig, _curvePreset;
    private string _curveMode = "parametric";
    public string? CurveConfig { get => _curveConfig; private set { this.RaiseAndSetIfChanged(ref _curveConfig, value); this.RaisePropertyChanged(nameof(CurveStatus)); } }
    public string CurveStatus => CurveConfig is null ? "No curve generated yet." : $"Curve ({_curveMode}): {CurveConfig}";

    private string? _appliedConfig;
    private string? _curveTarget, _appliedTarget;   // the target the curve was made for, and the applied one's
    private string _appliedMode = "parametric";
    /// <summary>L3.2's graphic RMS per channel, which L3.4's parametric run must beat.</summary>
    public Dictionary<string, double> GraphicRms { get; } = new();

    // ── Equalizer APO session ────────────────────────────────────────────────

    private EqApoSession Session => new(EqApoConfigDir);
    public string SessionStatus => IsWinApoEngine
        ? WinApoSession.Describe() + (WinApoSession.IsActive ? $"\nApplied: {LiveConfigLabel}" : "") +
          (ApoRegistered() == false ? "\nEqualizer.dll is NOT in the APO catalog: install it first (installer\\install_apo.ps1)." : "") +
          (Session.IsActive ? "\nEqualizer APO: bypassed for the session (config.txt backed up)."
           : ApoInstalled ? "\nEqualizer APO: its own config.txt applies (bypassed once a session starts)." : "")
        : IsDaemonEngine
        ? (DaemonUp
            ? $"eq-daemon is running: {_daemonRoute}\nApplied: {LiveConfigLabel}{_daemonHealth}"
            : "eq-daemon is not running. 'Start test session' starts it (bypassed), or uses one already running.")
          + (Session.IsActive ? "\nEqualizer APO: bypassed for the session (config.txt backed up)."
             : ApoInstalled ? "\nEqualizer APO: its own config.txt applies (bypassed once a session starts)." : "")
        : Session.Describe() + (Session.IsActive ? $"\nlive_test.txt: {LiveConfigLabel}" : "");

    // ── Engine: Equalizer APO or eq-daemon ───────────────────────────────────

    private readonly IDaemonHost _daemonHost;
    private string _daemonRoute = "", _daemonHealth = "";
    /// <summary>Connects to the running daemon; tests swap in a fake.</summary>
    public Func<IDaemonClient> DaemonClientFactory { get; set; } = () => new IpcClient();

    public IReadOnlyList<string> EngineOptions { get; } = new[]
    {
        "Equalizer APO (config.txt via live_test.txt)",
        "eq-daemon (plays to its source, renders to the DAC)",
        "Windows APO (this repo's Equalizer.dll, apo_preset.json)",
    };
    private int _engineIndex;
    /// <summary>What applies the curves under test. During a test session a
    /// switch first asks to end it (<see cref="SwitchEngineAsync"/>); the
    /// drop-down is put back meanwhile. Avalonia ignores a property change
    /// raised inside the setter its own binding is calling, so the put-back
    /// is posted -- raising it here left the drop-down showing the engine
    /// that was refused.</summary>
    public int EngineIndex
    {
        get => _engineIndex;
        set
        {
            value = Math.Clamp(value, 0, EngineOptions.Count - 1);
            if (value == _engineIndex) return;
            if (EngineActive)
            {
                _post(() => this.RaisePropertyChanged(nameof(EngineIndex)));
                _ = SwitchEngineAsync(value);
                return;
            }
            SetEngine(value);
        }
    }

    private void SetEngine(int value)
    {
        this.RaiseAndSetIfChanged(ref _engineIndex, value, nameof(EngineIndex));
        this.RaisePropertyChanged(nameof(IsDaemonEngine));
        this.RaisePropertyChanged(nameof(IsWinApoEngine));
        this.RaisePropertyChanged(nameof(SessionStatus));
        this.RaisePropertyChanged(nameof(AppliedStatus));
        LiveConfigLabel = IsDaemonEngine ? ""
            : IsWinApoEngine ? (WinApoSession.IsActive ? "the preset an earlier session left" : "")
            : ReadLiveConfigLabel();
        _appliedConfig = null;
    }

    /// <summary>Switch engines during a session: end it (restore config.txt,
    /// stop or hand back eq-daemon) once the user agrees, then switch.</summary>
    public Task SwitchEngineAsync(int value) => Busy("Switch engine", async ct =>
    {
        value = Math.Clamp(value, 0, EngineOptions.Count - 1);
        if (value == _engineIndex) return;
        if (EngineActive)
        {
            if (!await _dialogs.ConfirmAsync("Switch the engine under test",
                    $"A test session is active. Switching to {EngineOptions[value]} ends it first:\n\n" +
                    EndSessionWhat() + "\n\nA curve applied in it is not carried over.", "End session and switch"))
            {
                StatusLine = "The engine was not switched: the test session is still active.";
                return;
            }
            await EndSessionAsync(ct);
        }
        SetEngine(value);
        StatusLine = $"Engine under test: {EngineOptions[value]}.";
    });
    public bool IsDaemonEngine => _engineIndex == 1;
    /// <summary>This repo's APO (installer\install_apo.ps1) on the output device: curves go
    /// to its preset file through <see cref="ApoSession"/>.</summary>
    public bool IsWinApoEngine => _engineIndex == 2;
    internal ApoSession WinApoSession => new(ApoPreset.Path);

    /// <summary>A test session is active: eq-daemon running, or Equalizer APO's
    /// config.txt backed up and pointed at live_test.txt -- which an eq-daemon
    /// session does too, so Equalizer APO does not equalise the daemon's
    /// source or DAC behind its back.</summary>
    internal bool EngineActive => IsDaemonEngine ? DaemonUp || Session.IsActive
                                : IsWinApoEngine ? WinApoSession.IsActive || Session.IsActive
                                : Session.IsActive;
    /// <summary>The engine under test is up and can take a curve.</summary>
    private bool EngineReady => IsDaemonEngine ? DaemonUp : IsWinApoEngine ? WinApoSession.IsActive : Session.IsActive;

    /// <summary>A daemon is under test: one this tab started, or one already
    /// running (started at sign-in) that the session took over.</summary>
    private bool DaemonUp => _daemonHost.IsRunning || _daemonAdopted;
    private bool _daemonAdopted;

    private string _sinkDevice;
    private AudioDevice? _selectedSink;
    /// <summary>eq-daemon's output: the DAC the equalised audio is rendered to.</summary>
    public AudioDevice? SelectedSink
    {
        get => _selectedSink;
        set { this.RaiseAndSetIfChanged(ref _selectedSink, value); if (value is not null) _sinkDevice = value.Name; }
    }
    private int _daemonLatencyMs;
    public int DaemonLatencyMs { get => _daemonLatencyMs; set => this.RaiseAndSetIfChanged(ref _daemonLatencyMs, Math.Clamp(value, 5, 2000)); }
    public string DaemonLog => _daemonHost.Log;

    private string? _appliedPreset;

    // ── eq-daemon as the everyday engine: its saved curve, sign-in start ─────

    /// <summary>Where sign-in start finds it; tests swap in a fake.</summary>
    public IAutostart Autostart { get; set; } = new RegistryAutostart();

    private string SettingsDir => Path.GetDirectoryName(_settingsPath ?? LiveTestSettings.DefaultPath)!;
    /// <summary>The last curve applied to eq-daemon, which it starts with
    /// (--preset). Beside the settings file, so a test's lives in its temp folder.</summary>
    public string DaemonPresetPath => Path.Combine(SettingsDir, DaemonAutostart.PresetName);
    public string DaemonLogPath => Path.Combine(SettingsDir, DaemonAutostart.LogName);

    /// <summary>Keep the preset just applied for the daemon's next start; the
    /// text to add to the status line.</summary>
    internal string RememberDaemonPreset(string presetPath) =>
        DaemonAutostart.RememberPreset(presetPath, DaemonPresetPath, out var err)
            ? "" : $" (Not saved for the next start: {err})";

    /// <summary>The sign-in command, or null; an unreadable key reads as none.</summary>
    private string? SignInCommandLine
    {
        get
        {
            try { return Autostart.Command; }
            catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException) { return null; }
        }
    }
    public bool StartsAtSignIn => SignInCommandLine is not null;
    public string SignInStatus => SignInCommandLine is { } cmd
        ? $"Starts at sign-in: {cmd}"
        : "eq-daemon does not start at sign-in.";

    /// <summary>
    /// Switch sign-in start on (the output device above -> the DAC, with the
    /// last applied curve) or off. Either way only after a confirmation: it
    /// is a standing change to what Windows starts for this user.
    /// </summary>
    public Task ToggleSignInAsync() => Busy("Start at sign-in", async _ =>
    {
        if (StartsAtSignIn)
        {
            if (await _dialogs.ConfirmAsync("Start at sign-in",
                    "Stop starting eq-daemon at sign-in?\n\nA daemon running now keeps running. Whatever " +
                    $"plays to its source device is not heard on the DAC after the next sign-in unless " +
                    "eq-daemon is started some other way.", "Remove"))
            {
                Autostart.Set(null);
                StatusLine = "eq-daemon no longer starts at sign-in.";
            }
            RaiseSignIn();
            return;
        }
        if (SelectedOutput is null || SelectedSink is null)
        {
            StatusLine = "Choose the output device (what plays into eq-daemon) and the DAC it renders to first.";
            RaiseSignIn();
            return;
        }
        if (SelectedOutput.Name == SelectedSink.Name)
        {
            StatusLine = "The output device and eq-daemon's DAC must differ.";
            RaiseSignIn();
            return;
        }
        var exe = !string.IsNullOrWhiteSpace(_settings.DaemonExe) ? _settings.DaemonExe : DaemonHost.FindDaemon();
        if (exe is null) { StatusLine = "eq-daemon not found (build it: build.ps1 puts it in dist\\bin)."; RaiseSignIn(); return; }
        string cmd;
        try
        {
            cmd = DaemonAutostart.CommandLine(new DaemonLaunch(exe, SelectedOutput.Name, SelectedSink.Name, DaemonLatencyMs),
                                              DaemonPresetPath, DaemonLogPath);
        }
        catch (ArgumentException ex) { StatusLine = ex.Message; RaiseSignIn(); return; }
        var curve = File.Exists(DaemonPresetPath)
            ? $"the last curve applied to it ({DaemonPresetPath})"
            : "no curve yet (flat) until one is applied: Apply curve here, or the EQ tab's Apply to eq-daemon";
        if (await _dialogs.ConfirmAsync("Start at sign-in",
                $"Start eq-daemon every time you sign in to Windows:\n\n  everything played to {SelectedOutput.Name}\n" +
                $"  is equalised and played on {SelectedSink.Name}\n  with {curve}.\n\n" +
                "This adds one value to your user's Run key (HKCU\\...\\CurrentVersion\\Run); untick to remove it. " +
                $"Its log: {DaemonLogPath}.\n\nFor sound to reach the DAC, {SelectedOutput.Name} must stay the " +
                "Windows default output (or the app's output).\n\n" + cmd, "Add"))
        {
            Autostart.Set(cmd);
            StatusLine = "eq-daemon starts at sign-in.";
        }
        RaiseSignIn();
    });

    private void RaiseSignIn()
    {
        this.RaisePropertyChanged(nameof(StartsAtSignIn));
        this.RaisePropertyChanged(nameof(SignInStatus));
    }

    /// <summary>
    /// A daemon already on the pipe (started at sign-in, or by hand): measure
    /// through it rather than fail to start a second one (the pipe admits one
    /// daemon). Its routing cannot be read from it, so the user confirms it.
    /// </summary>
    private async Task<bool> TryAdoptDaemonAsync(CancellationToken ct)
    {
        using var c = DaemonClientFactory();
        if (!await c.ConnectAsync(ct)) return false;
        if (!await _dialogs.ConfirmAsync("Use the running eq-daemon",
                "eq-daemon is already running (started at sign-in, or by hand). The test session will use it:\n\n" +
                $"  it must be equalising {SelectedOutput?.Name ?? "the output device above"}\n" +
                $"  and playing on {SelectedSink?.Name ?? "the DAC above"}.\n\nIt is bypassed now; " +
                "'End test session' gives it back with the saved curve, still running." + ApoBypassNote(), "Use it"))
        {
            StatusLine = "Not started: another eq-daemon is running.";
            return true;
        }
        _daemonAdopted = true;
        _daemonRoute = $"{SelectedOutput?.Name} -> EQ -> {SelectedSink?.Name} (already running)";
        _appliedConfig = null;
        BypassEqualizerApo();
        await SetBypassAsync(ct);
        StatusLine = $"Using the running eq-daemon, bypassed: {_daemonRoute}." + ApoBypassedSuffix();
        return true;
    }

    /// <summary>End a session on a daemon this tab did not start: it keeps
    /// running, with the saved curve (or flat) and its EQ on.</summary>
    private async Task HandBackDaemonAsync(CancellationToken ct)
    {
        string msg;
        using (var c = await DaemonAsync(ct))
        {
            if (c is null) msg = "The running eq-daemon is gone.";
            else if (File.Exists(DaemonPresetPath))
            {
                EnginePreset? preset = null;
                try { preset = EnginePreset.Load(DaemonPresetPath); }
                catch (Exception ex) when (ex is IOException or InvalidDataException) { msg = $"Cannot read {DaemonPresetPath}: {ex.Message}"; }
                var (ok, m) = preset is null ? (false, "") : await DaemonApply.SendAsync(c, preset, ct);
                msg = ok && await c.SetEnabledAsync(true, ct)
                    ? "The running eq-daemon keeps running with the saved curve."
                    : $"The running eq-daemon keeps running, but the saved curve did not go back: {m}";
            }
            else msg = await c.SetEnabledAsync(true, ct)
                ? "The running eq-daemon keeps running (no saved curve: flat)."
                : "The running eq-daemon refused set_enabled.";
        }
        _daemonAdopted = false;
        LiveConfigLabel = "";
        _appliedConfig = null;
        _daemonHealth = "";
        StatusLine = msg;
    }

    /// <summary>The EQ tab sent a chain to the daemon: in a daemon session it is the applied curve.</summary>
    internal void MarkDaemonApplied(string config, string preset)
    {
        if (!IsDaemonEngine || !DaemonUp) return;
        _appliedConfig = config;
        _appliedPreset = preset;
        _appliedMode = "parametric";
        _curveMode = "layers";
        CurveConfig = config;
        _curvePreset = preset;
        _appliedTarget = _curveTarget = TargetOrNull;
        LiveConfigLabel = CurveLabel(config);
    }

    private async Task<IDaemonClient?> DaemonAsync(CancellationToken ct)
    {
        var c = DaemonClientFactory();
        if (await c.ConnectAsync(ct)) return c;
        c.Dispose();
        StatusLine = "Cannot reach eq-daemon on its pipe. Is it still running? (See its log below.)";
        return null;
    }

    private async Task RefreshDaemonHealthAsync(IDaemonClient c, CancellationToken ct)
    {
        var s = await c.GetStateAsync(ct);
        _daemonHealth = s is null ? "\n(no get_state reply)"
            : $"\n{s.SampleRate:0} Hz, {s.Channels} ch, {(s.Enabled ? "EQ on" : "bypass")}, " +
              $"{(s.Running ? "streaming" : "NOT streaming")}, underruns {s.Underruns}, overruns {s.Overruns}";
        this.RaisePropertyChanged(nameof(SessionStatus));
        this.RaisePropertyChanged(nameof(DaemonLog));
    }

    /// <summary>Bypass in either engine: an empty live_test.txt, or the daemon's set_enabled false.</summary>
    private async Task SetBypassAsync(CancellationToken ct)
    {
        if (IsWinApoEngine)
        {
            WinApoSession.SetBypass();
            LiveConfigLabel = Bypass;
            await Task.Delay(WinApoReloadDelay, ct);
            return;
        }
        if (!IsDaemonEngine) { await SetLiveConfigAsync(() => Session.SetBypass(), Bypass, ct); return; }
        using var c = await DaemonAsync(ct);
        if (c is null) throw new InvalidOperationException("eq-daemon is not reachable");
        if (!await c.SetEnabledAsync(false, ct)) throw new InvalidOperationException("eq-daemon refused set_enabled");
        LiveConfigLabel = Bypass;
        await RefreshDaemonHealthAsync(c, ct);
    }

    /// <summary>Write a curve's preset where the Windows APO reads it. A FIR is
    /// only right at the rate it was designed for; the APO refuses it at any
    /// other and plays flat, so a mismatch writes nothing.</summary>
    private async Task<bool> ApplyToWinApoAsync(string presetPath, string label, CancellationToken ct)
    {
        EnginePreset preset;
        try { preset = EnginePreset.Load(presetPath); }
        catch (Exception ex) when (ex is IOException or InvalidDataException) { StatusLine = $"Cannot read {presetPath}: {ex.Message}"; return false; }
        if (preset.Fir is { } fir && OutputMixRate != fir.SampleRate)
        {
            StatusLine = OutputMixRate <= 0
                ? "The curve has a FIR, which is only right at the device's mix rate, and that is not known: Refresh devices. Nothing written."
                : $"{SelectedOutput?.Name} mixes at {OutputMixRate} Hz; the curve's FIR is for {fir.SampleRate} Hz, so the APO " +
                  "would refuse it. Nothing written.";
            return false;
        }
        WinApoSession.Apply(presetPath);
        LiveConfigLabel = label;
        StatusLine = $"Windows APO preset := {label} ({preset.Describe()}).";
        await Task.Delay(WinApoReloadDelay, ct);
        return true;
    }

    /// <summary>Send a curve's preset to the daemon and switch its EQ on.</summary>
    private async Task<bool> ApplyToDaemonAsync(string presetPath, string label, CancellationToken ct)
    {
        EnginePreset preset;
        try { preset = EnginePreset.Load(presetPath); }
        catch (Exception ex) when (ex is IOException or InvalidDataException) { StatusLine = $"Cannot read {presetPath}: {ex.Message}"; return false; }
        using var c = await DaemonAsync(ct);
        if (c is null) return false;
        var (ok, msg) = await DaemonApply.SendAsync(c, preset, ct);
        if (ok && !await c.SetEnabledAsync(true, ct)) { ok = false; msg = "eq-daemon took the curve but refused set_enabled true."; }
        if (ok) msg += RememberDaemonPreset(presetPath);
        StatusLine = msg;
        if (ok) LiveConfigLabel = label;
        await RefreshDaemonHealthAsync(c, ct);
        return ok;
    }
    private string _liveConfigLabel;
    public string LiveConfigLabel
    {
        get => _liveConfigLabel;
        private set
        {
            this.RaiseAndSetIfChanged(ref _liveConfigLabel, value);
            this.RaisePropertyChanged(nameof(SessionStatus));
            this.RaisePropertyChanged(nameof(AppliedStatus));
        }
    }
    /// <summary>What the engine under test applies now, shown beside Apply curve / Bypass.</summary>
    public string AppliedStatus => EngineReady
        ? $"Applied now: {(string.IsNullOrEmpty(LiveConfigLabel) ? "(unknown)" : LiveConfigLabel)}"
        : "No test session: start one in step 2 before applying a curve.";
    private const string Bypass = "bypass";

    private string ReadLiveConfigLabel()
    {
        try
        {
            var s = new EqApoSession(EqApoConfigDir);
            if (!s.IsActive || !File.Exists(s.TestPath)) return "";
            return File.ReadAllText(s.TestPath).StartsWith("# bypass", StringComparison.Ordinal) ? Bypass : "a config from an earlier run";
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException) { return ""; }
    }

    // ── Runs ─────────────────────────────────────────────────────────────────

    public ObservableCollection<RunEntry> Runs { get; } = new();
    private RunEntry? _selectedRun;
    public RunEntry? SelectedRun
    {
        get => _selectedRun;
        set
        {
            this.RaiseAndSetIfChanged(ref _selectedRun, value);
            this.RaisePropertyChanged(nameof(SelectedPlots));
            this.RaisePropertyChanged(nameof(SelectedCriteria));
            this.RaisePropertyChanged(nameof(SelectedSummary));
            this.RaisePropertyChanged(nameof(SelectedVerdict));
            this.RaisePropertyChanged(nameof(SelectedTitle));
        }
    }
    public IReadOnlyList<PlotSpec> SelectedPlots => SelectedRun?.Report.Plots ?? new List<PlotSpec>();
    public IReadOnlyList<Criterion> SelectedCriteria => SelectedRun?.Report.Criteria ?? new List<Criterion>();
    public string SelectedSummary => SelectedRun is null ? "" : string.Join("\n", SelectedRun.Report.Summary)
        + $"\n\nFolder: {SelectedRun.Folder}\n\n--- log ---\n{SelectedRun.Log}";
    public string SelectedVerdict => SelectedRun?.Verdict ?? "";
    public string SelectedTitle => SelectedRun?.Title ?? "Results appear here.";
    public string SessionFolder => _service.Store.SessionDir.Length > 0 ? _service.Store.SessionDir : $"(new session under {ResultsRoot} on the first run)";

    // ── Busy state ───────────────────────────────────────────────────────────

    private bool _isBusy;
    public bool IsBusy { get => _isBusy; private set => this.RaiseAndSetIfChanged(ref _isBusy, value); }
    private string _statusLine = "";
    public string StatusLine { get => _statusLine; private set => this.RaiseAndSetIfChanged(ref _statusLine, value); }
    private string _progressText = "";
    public string ProgressText { get => _progressText; private set => this.RaiseAndSetIfChanged(ref _progressText, value); }

    // ── Commands ─────────────────────────────────────────────────────────────

    public ReactiveCommand<Unit, Unit> RefreshDevicesCommand { get; }
    public ReactiveCommand<Unit, Unit> LevelCheckCommand { get; }
    public ReactiveCommand<Unit, Unit> MeasureBeforeCommand { get; }
    public ReactiveCommand<Unit, Unit> MeasureAfterCommand { get; }
    public ReactiveCommand<Unit, Unit> GenerateCurveCommand { get; }
    public ReactiveCommand<Unit, Unit> CompareMethodsCommand { get; }
    public ReactiveCommand<Unit, Unit> StartSessionCommand { get; }
    public ReactiveCommand<Unit, Unit> ApplyCurveCommand { get; }
    public ReactiveCommand<Unit, Unit> BypassCommand { get; }
    public ReactiveCommand<Unit, Unit> RestoreCommand { get; }
    public ReactiveCommand<Unit, Unit> SignInCommand { get; }
    public ReactiveCommand<string, Unit> LoopbackCommand { get; }
    public ReactiveCommand<Unit, Unit> CancelCommand { get; }
    public ReactiveCommand<Unit, Unit> NewSessionCommand { get; }
    public ReactiveCommand<Unit, Unit> OpenSessionCommand { get; }
    public ReactiveCommand<Unit, Unit> ExportPngCommand { get; }
    public ReactiveCommand<Unit, Unit> OpenRunFolderCommand { get; }
    public ReactiveCommand<Unit, Unit> BrowseMicCalCommand { get; }
    public ReactiveCommand<Unit, Unit> ClearMicCalCommand { get; }
    public ReactiveCommand<Unit, Unit> BrowseTargetCommand { get; }
    public ReactiveCommand<Unit, Unit> ClearTargetCommand { get; }
    public ReactiveCommand<Unit, Unit> BrowsePythonCommand { get; }
    public ReactiveCommand<Unit, Unit> BrowseCurveGenCommand { get; }
    public ReactiveCommand<Unit, Unit> BrowseResultsCommand { get; }
    public ReactiveCommand<Unit, Unit> BrowseEqApoCommand { get; }

    // ── Steps ────────────────────────────────────────────────────────────────

    public Task RefreshDevicesAsync() => Busy("Listing audio devices (nothing plays)", async ct =>
    {
        var (run, devices) = await _service.ListDevicesAsync(ct);
        Add(run);
        if (devices.Count == 0) return;
        Replace(OutputDevices, devices.Where(d => d.IsOutput));
        Replace(InputDevices, devices.Where(d => !d.IsOutput));
        SelectedOutput = OutputDevices.FirstOrDefault(d => d.Name == _outputDevice);
        SelectedInput = InputDevices.FirstOrDefault(d => d.Name == _inputDevice);
        SelectedLoopback = OutputDevices.FirstOrDefault(d => d.Name == _loopbackDevice) ?? SelectedOutput;
        SelectedSink = OutputDevices.FirstOrDefault(d => d.Name == _sinkDevice);
        SaveSettings();
    });

    public Task LevelCheckAsync() => Busy("Level check", async ct =>
    {
        if (!DevicesChosen()) return;
        var ch = SelectedChannels[0];
        if (!await ConfirmAcousticAsync("Level check", ch, 1, LevelDb)) return;
        Add(await _service.LevelCheckAsync(SelectedOutput!.Name, SelectedInput!.Name,
                                           LiveTestSafety.ToAmp(LevelDb), ch, OnLine, ct));
    });

    public Task MeasureAsync(string role) => Busy($"Measure {role}", async ct =>
    {
        if (!DevicesChosen()) return;
        if (IsDaemonEngine && !DaemonUp)
        {
            StatusLine = "The engine is eq-daemon and it is not running: 'Start test session' first " +
                         "(the output device is what plays into it).";
            return;
        }
        if (role == "before")
        {
            if (!EngineActive)
            {
                if (!await _dialogs.ConfirmAsync("No test session",
                        "No test session is active, so whatever the engine applies right now (your own config.txt, " +
                        "the APO's own preset) " +
                        "becomes part of the 'before' measurement.\n\nFor a clean 'before', press Cancel and use " +
                        "'Start test session (bypass)' first.", "Measure anyway"))
                    return;
            }
            else if (LiveConfigLabel != Bypass)
            {
                if (!await _dialogs.ConfirmAsync("Not bypassed",
                        $"{(IsDaemonEngine ? "eq-daemon" : IsWinApoEngine ? "The Windows APO" : "live_test.txt")} currently applies {LiveConfigLabel}. " +
                        "A 'before' measurement must be taken with nothing applied.", "Set bypass and measure"))
                    return;
                await SetBypassAsync(ct);
            }
        }
        else if (_appliedConfig is null || LiveConfigLabel != CurveLabel(_appliedConfig))
        {
            if (!await _dialogs.ConfirmAsync("No curve applied",
                    "No generated curve is applied through the test session, so this 'after' measurement " +
                    "cannot be compared with a prediction.", "Measure anyway"))
                return;
        }

        var irs = role == "before" ? BeforeIrs : AfterIrs;
        var channels = SelectedChannels;
        var measured = new Dictionary<string, string>();
        for (int i = 0; i < channels.Count; i++)
        {
            var ch = channels[i];
            var opt = MethodOptions;
            if (!await ConfirmAcousticAsync($"Measure {role}: {ch} ({i + 1} of {channels.Count})", ch, Takes, LevelDb,
                                            new[] { opt.Method }, opt))
                return;
            var run = await _service.CaptureAsync(role, SelectedOutput!.Name, SelectedInput!.Name,
                                                  LiveTestSafety.ToAmp(LevelDb), ch, Takes, MicCalOrNull,
                                                  Smoothing, OnLine, ct, opt);
            Add(run);
            var ir = run.Report.FilePath("take1");
            if (run.Report.IsError || ir is null || ct.IsCancellationRequested) return;
            measured[ch.ToUpperInvariant()] = ir;
        }
        if (role == "before")
        {
            BeforeIrs.Clear();
            AfterIrs.Clear();
        }
        foreach (var kv in measured) irs[kv.Key] = kv.Value;
        this.RaisePropertyChanged(nameof(BeforeStatus));

        if (role == "after" && _appliedConfig is not null)
        {
            var common = BeforeIrs.Where(kv => AfterIrs.ContainsKey(kv.Key)).ToDictionary(kv => kv.Key, kv => kv.Value);
            if (common.Count == 0) return;
            var run = await _service.CompareAsync(_appliedConfig, common, AfterIrs, _appliedMode,
                                                  _appliedMode == "parametric" ? GraphicRms : null,
                                                  MicCalOrNull, Smoothing, OnLine, ct, _appliedTarget);
            Add(run);
            if (_appliedMode == "graphic" && !run.Report.IsError)
                foreach (var ch in common.Keys)
                    if (run.Report.DataNumber(ch, "rms_after_db") is { } rms) GraphicRms[ch] = rms;
        }
    });

    /// <summary>One take of each ticked method on the first selected channel, overlaid.</summary>
    public Task CompareMethodsAsync() => Busy("Compare measurement methods", async ct =>
    {
        if (!DevicesChosen()) return;
        var methods = ComparedMethods;
        if (methods.Count == 0) { StatusLine = "Tick at least one method to compare."; return; }
        var ch = SelectedChannels[0];
        var opt = MethodOptions;
        if (!await ConfirmAcousticAsync($"Compare methods on {ch}", ch, 1, LevelDb, methods, opt)) return;
        Add(await _service.CompareMethodsAsync(SelectedOutput!.Name, SelectedInput!.Name, LiveTestSafety.ToAmp(LevelDb),
                                               ch, methods, opt, MicCalOrNull, Smoothing, OnLine, ct));
    });

    public Task GenerateCurveAsync() => Busy("Generate correction curve", async ct =>
    {
        if (BeforeIrs.Count == 0)
        {
            StatusLine = "Measure 'before' first: there is nothing to correct.";
            return;
        }
        if (TargetOrNull is { } t && !File.Exists(t)) { StatusLine = $"Target file not found: {t}"; return; }
        var opt = new CurveOptions(Mode, Harman, MaxGainDb, MatchChannels && BeforeIrs.Count > 1, TargetOrNull,
                                   CorrectRange.Value, HarmanBlend, UsesFilters ? FilterCount : null);
        if (opt.IsFirMode && BeforeIrs.Count != 1)
        {
            StatusLine = $"The {Mode} mode fits one curve: measure one channel (or 'all'), or use parametric / graphic for L and R.";
            return;
        }
        var run = await _service.GenerateCurveAsync(BeforeIrs, opt, MicCalOrNull, Smoothing, OnLine, ct);
        Add(run);
        if (!run.Report.IsError && run.Report.FilePath("config") is { } cfg)
        {
            _curveMode = Mode;
            _curveTarget = TargetOrNull;
            CurveConfig = cfg;
            var preset = Path.Combine(Path.GetDirectoryName(cfg)!, LiveTestService.CurvePresetName);
            _curvePreset = File.Exists(preset) ? preset : null;
        }
    });

    public Task StartSessionAsync() => Busy(IsDaemonEngine ? "Start eq-daemon" : "Start Equalizer APO test session", async ct =>
    {
        if (IsDaemonEngine) { await StartDaemonAsync(ct); return; }
        if (IsWinApoEngine) { await StartWinApoAsync(ct); return; }
        var s = Session;
        if (s.IsActive) { StatusLine = s.Begin(); return; }
        if (!await _dialogs.ConfirmAsync("Start test session",
                $"This copies\n  {s.ConfigPath}\nto\n  {s.BackupPath}\nand replaces config.txt with one line, " +
                $"'Include: {EqApoSession.TestName}', which starts empty (bypass).\n\nUse 'End test session' " +
                "when you are done.", "Start session"))
            return;
        StatusLine = s.Begin();
        LiveConfigLabel = Bypass;
    });

    /// <summary>Whether Equalizer.dll is in the APO catalog; tests swap in a fake.</summary>
    public Func<bool?> ApoRegistered { get; set; } = ApoPresetFile.IsApoRegistered;

    /// <summary>
    /// The Windows APO session: its preset file saved aside and made flat, and
    /// Equalizer APO bypassed too -- the installer puts our APO in the stream
    /// slot and leaves Equalizer APO's in the others, so both run on the device.
    /// </summary>
    private async Task StartWinApoAsync(CancellationToken ct)
    {
        var s = WinApoSession;
        if (s.IsActive) { StatusLine = s.Begin(); BypassEqualizerApo(); return; }
        var registered = ApoRegistered();
        if (!await _dialogs.ConfirmAsync("Start Windows APO test session",
                $"This copies the in-repo APO's preset\n  {s.PresetPath}\nto {Path.GetFileName(s.BackupPath)} " +
                "(or notes that there is none) and makes it flat (bypass). Every curve applied in the session goes " +
                "there; 'End test session' puts the original back.\n\nThe APO applies it to the device it is " +
                "installed on (installer\\install_apo.ps1): pick that device as the output above." +
                (registered == false ? "\n\nEqualizer.dll is NOT in the APO catalog: nothing will play through it." : "") +
                ApoBypassNote(), "Start session"))
            return;
        StatusLine = s.Begin();
        BypassEqualizerApo();
        LiveConfigLabel = Bypass;
        StatusLine += ApoBypassedSuffix();
        await Task.Delay(WinApoReloadDelay, ct);
    }

    /// <summary>The APO polls its preset every 250 ms; tests set zero.</summary>
    public TimeSpan WinApoReloadDelay { get; set; } = TimeSpan.FromSeconds(1);

    private async Task StartDaemonAsync(CancellationToken ct)
    {
        if (DaemonUp) { StatusLine = "eq-daemon is already running."; return; }
        if (await TryAdoptDaemonAsync(ct)) return;
        if (SelectedOutput is null || SelectedSink is null)
        {
            StatusLine = "Choose the output device (what plays into eq-daemon) and the DAC it renders to (Refresh devices).";
            return;
        }
        if (SelectedOutput.Name == SelectedSink.Name)
        {
            StatusLine = "The output device and eq-daemon's DAC must differ: the daemon captures what plays to the " +
                         "output device and renders it to the DAC; the same device would feed it its own output.";
            return;
        }
        var exe = !string.IsNullOrWhiteSpace(_settings.DaemonExe) ? _settings.DaemonExe : DaemonHost.FindDaemon();
        if (exe is null) { StatusLine = "eq-daemon not found (build it: build.ps1 puts it in dist\\bin)."; return; }
        if (!await _dialogs.ConfirmAsync("Start eq-daemon",
                $"Start eq-daemon:\n\n  everything played to {SelectedOutput.Name}\n  is equalised and played on " +
                $"{SelectedSink.Name}\n  ({DaemonLatencyMs} ms buffer).\n\nIt starts in bypass. Anything else playing " +
                $"to {SelectedOutput.Name} is heard on {SelectedSink.Name} too. Nothing is played by this step." +
                ApoBypassNote(), "Start"))
            return;
        var err = await _daemonHost.StartAsync(new DaemonLaunch(exe, SelectedOutput.Name, SelectedSink.Name, DaemonLatencyMs), ct);
        if (err is not null) { StatusLine = $"eq-daemon did not start: {err}"; this.RaisePropertyChanged(nameof(DaemonLog)); return; }
        BypassEqualizerApo();
        _daemonRoute = $"{SelectedOutput.Name} -> EQ -> {SelectedSink.Name}";
        _appliedConfig = null;
        await SetBypassAsync(ct);
        StatusLine = $"eq-daemon is running, bypassed: {_daemonRoute}." + ApoBypassedSuffix();
    }

    /// <summary>
    /// Equalizer APO equalises every device it is installed on from one
    /// config.txt, so with it on the daemon's DAC (or its source) an
    /// eq-daemon session measured the daemon *plus* whatever profile was on:
    /// a "bypass" that was not one. The daemon session therefore takes
    /// Equalizer APO's test session too (the same backup + empty
    /// live_test.txt), and ending it puts config.txt back. No Equalizer APO
    /// folder (not installed): nothing to do.
    /// </summary>
    private bool ApoInstalled => File.Exists(Session.ConfigPath);
    private string ApoBypassNote() => ApoInstalled && !Session.IsActive
        ? $"\n\nEqualizer APO is installed: its config.txt is backed up to {EqApoSession.BackupName} and set to " +
          "bypass for the session, so it does not equalise the daemon's devices on top. Ending the session puts it back."
        : "";
    private void BypassEqualizerApo()
    {
        if (!ApoInstalled) return;
        var s = Session;
        if (s.IsActive) s.SetBypass(); else s.Begin();
    }
    private string ApoBypassedSuffix() => Session.IsActive ? " Equalizer APO is bypassed (config.txt backed up)." : "";

    /// <summary>What ending the session does, for the dialogs that ask.</summary>
    private string EndSessionWhat()
    {
        var what = new List<string>();
        if (IsDaemonEngine && DaemonUp)
            what.Add(_daemonAdopted ? "  the running eq-daemon is handed back (kept running, saved curve)" : "  eq-daemon is stopped");
        if (IsWinApoEngine && WinApoSession.IsActive) what.Add("  the Windows APO's own preset is put back");
        if (Session.IsActive) what.Add($"  config.txt is put back from {EqApoSession.BackupName}");
        return string.Join("\n", what);
    }

    /// <summary>End the session without asking: stop or hand back the daemon,
    /// restore config.txt. Callers ask first.</summary>
    private async Task EndSessionAsync(CancellationToken ct)
    {
        var msgs = new List<string>();
        if (IsDaemonEngine && DaemonUp)
        {
            if (_daemonAdopted) { await HandBackDaemonAsync(ct); msgs.Add(StatusLine); }
            else
            {
                _daemonHost.Stop();
                _daemonHealth = "";
                msgs.Add("eq-daemon stopped. The last curve applied stays saved for its next start (" +
                         $"{DaemonAutostart.PresetName}); nothing else stays behind.");
                this.RaisePropertyChanged(nameof(DaemonLog));
            }
        }
        if (IsWinApoEngine && WinApoSession.IsActive)
            msgs.Add(WinApoSession.Restore(_service.Store.CreateRunDir("winapo-session-end")));
        if (Session.IsActive) msgs.Add(Session.Restore());
        LiveConfigLabel = "";
        _appliedConfig = null;
        StatusLine = msgs.Count > 0 ? string.Join(" ", msgs) : "No test session was active.";
    }

    public Task ApplyCurveAsync() => Busy("Apply curve", async ct =>
    {
        if (CurveConfig is null) { StatusLine = "Generate a curve first."; return; }
        if (IsDaemonEngine)
        {
            if (!DaemonUp) { StatusLine = "Start eq-daemon first ('Start test session')."; return; }
            if (_curvePreset is null) { StatusLine = "This curve has no eq-daemon preset: generate it again."; return; }
            if (!await ApplyToDaemonAsync(_curvePreset, CurveLabel(CurveConfig), ct)) return;
            _appliedConfig = CurveConfig;
            _appliedPreset = _curvePreset;
            _appliedMode = _curveMode == "graphic" ? "graphic" : "parametric";
            _appliedTarget = _curveTarget;
            return;
        }
        if (IsWinApoEngine)
        {
            if (!WinApoSession.IsActive) { StatusLine = "Start a test session first, so the APO's preset is saved."; return; }
            if (_curvePreset is null) { StatusLine = "This curve has no engine preset: generate it again."; return; }
            if (!await ApplyToWinApoAsync(_curvePreset, CurveLabel(CurveConfig), ct)) return;
            _appliedConfig = CurveConfig;
            _appliedPreset = _curvePreset;
            _appliedMode = _curveMode == "graphic" ? "graphic" : "parametric";
            _appliedTarget = _curveTarget;
            return;
        }
        if (!Session.IsActive) { StatusLine = "Start a test session first, so config.txt is backed up."; return; }
        var cfg = CurveConfig;
        await SetLiveConfigAsync(() => Session.WriteTestConfigFrom(cfg), CurveLabel(cfg), ct);
        _appliedConfig = cfg;
        _appliedMode = _curveMode == "graphic" ? "graphic" : "parametric";   // "layers" compares as parametric
        _appliedTarget = _curveTarget;
    });

    public Task BypassAsync() => Busy("Bypass", async ct =>
    {
        if (!EngineActive) { StatusLine = "No test session is active."; return; }
        await SetBypassAsync(ct);
    });

    /// <summary>End the test session: stop (or hand back) eq-daemon and put
    /// Equalizer APO's config.txt back, whichever of the two the session holds.</summary>
    public Task RestoreAsync() => Busy("End test session", async ct =>
    {
        if (IsWinApoEngine)
        {
            if (!EngineActive) { StatusLine = "No Windows APO test session is active."; return; }
            await EndSessionAsync(ct);
            return;
        }
        if (IsDaemonEngine)
        {
            if (!DaemonUp && !Session.IsActive) { StatusLine = "eq-daemon is not running; config.txt is not in a test session."; return; }
            await EndSessionAsync(ct);
            return;
        }
        var s = Session;
        if (!s.IsActive) { StatusLine = s.Restore(); return; }
        if (!await _dialogs.ConfirmAsync("Restore config.txt",
                $"Put your original config.txt back from {EqApoSession.BackupName} and remove the session files?",
                "Restore"))
            return;
        await EndSessionAsync(ct);
    });

    private Dictionary<string, string>? _l2Files;

    /// <summary>
    /// LIVE_TEST_PLAN.md L2: write the config under test to live_test.txt,
    /// let Equalizer APO reload, and measure the endpoint's loopback against it.
    /// </summary>
    public Task LoopbackAsync(string test) => Busy($"Loopback {test}", async ct =>
    {
        if (IsDaemonEngine) { await DaemonLoopbackAsync(test, ct); return; }
        if (IsWinApoEngine) { await WinApoLoopbackAsync(test, ct); return; }
        if (SelectedLoopback is null) { StatusLine = "Choose the loopback (render) device first."; return; }
        if (!Session.IsActive)
        {
            StatusLine = "Loopback checks write live_test.txt: start a test session first.";
            return;
        }
        string? config;
        double db = LiveTestSafety.LoopbackCurveDb;
        string label;
        if (test == "curve")
        {
            config = CurveConfig;
            label = "the generated curve";
            if (config is null) { StatusLine = "Generate a curve first."; return; }
        }
        else
        {
            if (_l2Files is null)
            {
                var gen = await _service.L2ConfigsAsync(ct);
                Add(gen);
                if (gen.Report.IsError) return;
                _l2Files = gen.Report.Files.Where(kv => kv.Value is not null).ToDictionary(kv => kv.Key, kv => kv.Value!);
            }
            (string key, double level, string name) = test switch
            {
                "L2.1" => ("bypass", LiveTestSafety.LoopbackBypassDb, "bypass (flat)"),
                "L2.2" => ("synthetic", LiveTestSafety.LoopbackCurveDb, "synthetic 10-band curve"),
                "L2.3p" => ("param", LiveTestSafety.LoopbackCurveDb, "parametric curve"),
                "L2.3c" => ("perch", LiveTestSafety.LoopbackCurveDb, "per-channel curve"),
                "L2.3n" => ("leak", LiveTestSafety.LoopbackCurveDb, "negative control (no trailing Channel: all)"),
                "L2.4" => ("synthetic", LiveTestSafety.LoopbackFullScaleDb, "synthetic curve at FULL SCALE"),
                _ => throw new ArgumentException($"unknown loopback test {test}"),
            };
            config = _l2Files.GetValueOrDefault(key);
            db = level;
            label = name;
            if (config is null) { StatusLine = $"l2configs wrote no '{key}' config."; return; }
        }

        bool fullScale = db >= LiveTestSafety.LoopbackFullScaleDb;
        var msg = $"{test}: plays a sweep at {db:+0;-0} dBFS on\n  {SelectedLoopback.Name}\nand records its loopback, " +
                  $"with live_test.txt set to {label}.\n\nAnything connected to this device plays the sweep too.";
        if (fullScale)
            msg = "FULL SCALE (0 dBFS).\n\nDISCONNECT the speaker / amplifier from this DAC before continuing. " +
                  "Loopback is captured inside Windows, before the DAC, so the test needs no transducer.\n\n" + msg;
        if (!await _dialogs.ConfirmAsync($"Loopback {test}", msg, fullScale ? "Transducers disconnected: play" : "Play", loud: fullScale))
            return;

        var cfgPath = config;
        await SetLiveConfigAsync(() => Session.WriteTestConfigFrom(cfgPath), $"{test} ({label})", ct);
        Add(await _service.LoopbackAsync(test, SelectedLoopback.Name, config, LiveTestSafety.ToAmp(db), OnLine, ct));
    });

    /// <summary>
    /// L2 through eq-daemon: play a sweep to its source, record its sink's
    /// loopback, and judge against what the daemon was given (bypass, or the
    /// applied curve's preset). A take during which the daemon's drift buffer
    /// corrected is retaken. Digital: no transducer is needed, but whatever is
    /// connected to the DAC plays the sweep.
    /// </summary>
    private async Task DaemonLoopbackAsync(string test, CancellationToken ct)
    {
        if (!DaemonUp || SelectedOutput is null || SelectedSink is null)
        {
            StatusLine = "Start eq-daemon first ('Start test session').";
            return;
        }
        string? preset;
        double db;
        if (test == "L2.1") { preset = null; db = LiveTestSafety.LoopbackBypassDb; }
        else if (test == "curve")
        {
            preset = _appliedPreset;
            db = LiveTestSafety.LoopbackCurveDb;
            if (preset is null || _appliedConfig is null) { StatusLine = "Apply a curve to eq-daemon first."; return; }
        }
        else
        {
            StatusLine = $"{test} checks Equalizer APO's config syntax; through eq-daemon only L2.1 (bypass) and the " +
                         "applied curve are checked.";
            return;
        }
        var msg = $"{test} through eq-daemon: plays a sweep at {db:+0;-0} dBFS to\n  {SelectedOutput.Name}\nand records " +
                  $"the loopback of\n  {SelectedSink.Name}\nwith eq-daemon {(preset is null ? "bypassed" : "applying " + LiveConfigLabel)}." +
                  $"\n\nAnything connected to {SelectedSink.Name} plays the sweep too.";
        if (!await _dialogs.ConfirmAsync($"Loopback {test}", msg, "Play")) return;
        if (preset is null) await SetBypassAsync(ct);
        else if (LiveConfigLabel == Bypass && !await ApplyToDaemonAsync(preset, CurveLabel(_appliedConfig!), ct)) return;
        Add(await _service.LoopbackAsync(test, SelectedOutput.Name, null, LiveTestSafety.ToAmp(db), OnLine, ct,
                                         recordDevice: SelectedSink.Name, expectPreset: preset));
        using var c = await DaemonAsync(ct);
        if (c is not null) await RefreshDaemonHealthAsync(c, ct);
    }

    /// <summary>L2 through the Windows APO: record the device's loopback and judge it
    /// against the preset applied (L2.1: flat). The other L2 tests check Equalizer
    /// APO's config syntax, which this engine does not read.</summary>
    private async Task WinApoLoopbackAsync(string test, CancellationToken ct)
    {
        if (!WinApoSession.IsActive || SelectedLoopback is null)
        {
            StatusLine = "Start the Windows APO test session first, and choose the loopback device (the APO's device).";
            return;
        }
        string? preset;
        double db;
        if (test == "L2.1") { preset = null; db = LiveTestSafety.LoopbackBypassDb; }
        else if (test == "curve")
        {
            preset = _appliedPreset;
            db = LiveTestSafety.LoopbackCurveDb;
            if (preset is null || _appliedConfig is null) { StatusLine = "Apply a curve to the Windows APO first."; return; }
        }
        else
        {
            StatusLine = $"{test} checks Equalizer APO's config syntax; through the Windows APO only L2.1 (bypass) and " +
                         "the applied curve are checked.";
            return;
        }
        if (!await _dialogs.ConfirmAsync($"Loopback {test}",
                $"{test} through the Windows APO: plays a sweep at {db:+0;-0} dBFS to\n  {SelectedLoopback.Name}\nand " +
                $"records its loopback, with the APO {(preset is null ? "flat" : "applying " + LiveConfigLabel)}.\n\n" +
                "Anything connected to it plays the sweep too.", "Play"))
            return;
        if (preset is null) await SetBypassAsync(ct);
        else if (LiveConfigLabel == Bypass && !await ApplyToWinApoAsync(preset, CurveLabel(_appliedConfig!), ct)) return;
        Add(await _service.LoopbackAsync(test, SelectedLoopback.Name, null, LiveTestSafety.ToAmp(db), OnLine, ct,
                                         expectPreset: preset));
    }

    /// <summary>Stop a daemon the GUI started (the window is closing).</summary>
    public void Shutdown() => _daemonHost.Stop();

    // ── Hooks for the EQ layers tab (EqLayersViewModel) ─────────────────────

    internal LiveTestService Service => _service;
    internal IDialogService Dialogs => _dialogs;
    internal Action<Action> Post => _post;
    internal string? MicCal => MicCalOrNull;
    internal string? Target => TargetOrNull;
    internal bool SessionActive => Session.IsActive;
    internal bool DaemonSessionActive => IsDaemonEngine && DaemonUp;
    internal ApoPresetFile ApoPreset =>
        new(!string.IsNullOrWhiteSpace(_settings.ApoPresetPath) ? _settings.ApoPresetPath : ApoPresetFile.DefaultPath());
    public ApoPresetFile ApoPresetForTests => ApoPreset;
    /// <summary>The selected output's shared-mode mix rate; 0 until Refresh devices has read it.</summary>
    internal int OutputMixRate => SelectedOutput?.MixRate ?? 0;
    internal string OutputName => SelectedOutput?.Name ?? "";
    internal Task RunBusy(string what, Func<CancellationToken, Task> body) => Busy(what, body);
    internal void AddRun(RunEntry run) => Add(run);

    /// <summary>
    /// Write a combined EQ-layers config to live_test.txt (session required:
    /// config.txt is already backed up) and make it the curve that
    /// "Measure AFTER + compare" and the "curve" loopback check judge against.
    /// Its filters have free Fc and Q, so it is compared as parametric.
    /// </summary>
    internal async Task ApplyLayeredConfigAsync(string config, CancellationToken ct)
    {
        if (!Session.IsActive) throw new InvalidOperationException("Start a test session first, so config.txt is backed up.");
        await SetLiveConfigAsync(() => Session.WriteTestConfigFrom(config), CurveLabel(config), ct);
        _curveMode = "layers";
        CurveConfig = config;
        _appliedConfig = config;
        _appliedMode = "parametric";
        _appliedTarget = _curveTarget = TargetOrNull;
    }

    // ── Helpers ──────────────────────────────────────────────────────────────

    private static string CurveLabel(string path) => $"curve {Path.GetFileName(Path.GetDirectoryName(path))}/{Path.GetFileName(path)}";

    private string? MicCalOrNull => string.IsNullOrWhiteSpace(MicCalPath) ? null : MicCalPath;
    private string? TargetOrNull => string.IsNullOrWhiteSpace(TargetPath) ? null : TargetPath;

    private async Task SetLiveConfigAsync(Action write, string label, CancellationToken ct)
    {
        write();
        LiveConfigLabel = label;
        StatusLine = $"live_test.txt := {label}; waiting {ReloadDelay.TotalSeconds:0} s for Equalizer APO to reload";
        await Task.Delay(ReloadDelay, ct);
    }

    private bool DevicesChosen()
    {
        if (SelectedOutput is null || SelectedInput is null)
        {
            StatusLine = "Choose the playback device and the microphone first (Refresh devices).";
            return false;
        }
        return true;
    }

    private Task<bool> ConfirmAcousticAsync(string what, string channel, int takes, double db,
                                            IReadOnlyList<string>? methods = null, MethodOptions? opt = null)
    {
        bool loud = db > LiveTestSafety.LoudAcousticDb;
        opt ??= MethodOptions.Sweep;
        methods ??= new[] { "level" };
        double secs = methods[0] == "level" ? 3 : takes * (methods.Sum(m => opt.Seconds(m)) + SilenceS);
        var names = methods[0] == "level" ? "short sweep" : string.Join(" + ", methods.Select(opt.Label));
        var msg = $"{what}\n\nPlays {(takes > 1 ? $"{takes} x " : "")}{names} (about {secs:0} s) at " +
                  $"{db:+0.0;-0.0} dBFS peak through\n  {SelectedOutput!.Name}, channel {channel}" +
                  (IsDaemonEngine && SelectedSink is not null ? $"\n  -> eq-daemon -> {SelectedSink.Name}" : "") +
                  $"\nrecording\n  {SelectedInput!.Name}." +
                  (methods.Contains("noise") ? "\n\nNoise is continuous for its whole duration and sounds louder than a sweep." : "") +
                  (loud ? $"\n\nThis is LOUDER than {LiveTestSafety.LoudAcousticDb:0} dBFS. Check the amplifier gain and " +
                          "that nobody is in the chamber without hearing protection." : "") +
                  "\n\nPosition the microphone for this channel, then press Play.";
        return _dialogs.ConfirmAsync(what, msg, "Play", loud);
    }

    private void OnLine(string line) => _post(() =>
    {
        if (line.StartsWith("PROGRESS ", StringComparison.Ordinal)) ProgressText = line[9..];
        else if (line.Trim().Length > 0) StatusLine = line.Trim();
    });

    private void Add(RunEntry run)
    {
        Runs.Add(run);
        SelectedRun = run;
        this.RaisePropertyChanged(nameof(SessionFolder));
        StatusLine = $"{run.Verdict}: {run.Title}";
    }

    private async Task Busy(string what, Func<CancellationToken, Task> body)
    {
        if (IsBusy) return;
        IsBusy = true;
        _cts = new CancellationTokenSource();
        StatusLine = what + "...";
        ProgressText = "";
        SaveSettings();
        try
        {
            await body(_cts.Token);
        }
        catch (OperationCanceledException)
        {
            StatusLine = $"{what}: cancelled.";
        }
        catch (Exception ex) when (ex is IOException or InvalidOperationException or UnauthorizedAccessException or ArgumentException)
        {
            StatusLine = $"{what} failed: {ex.Message}";
        }
        finally
        {
            IsBusy = false;
            ProgressText = "";
            _cts.Dispose();
            _cts = null;
            this.RaisePropertyChanged(nameof(SessionStatus));
        }
    }

    public void Cancel() => _cts?.Cancel();

    private void NewResultsSession()
    {
        _service.Store.NewSession();
        Runs.Clear();
        SelectedRun = null;
        this.RaisePropertyChanged(nameof(SessionFolder));
        StatusLine = $"New results session: {_service.Store.SessionDir}";
    }

    private async Task OpenSessionAsync()
    {
        var dir = await _dialogs.PickFolderAsync("Open a results session folder");
        if (dir is null) return;
        LoadSession(dir);
    }

    /// <summary>Reopen a past session: every run's plots and verdicts come back from its report.json.</summary>
    public void LoadSession(string dir)
    {
        _service.Store.OpenSession(dir);
        Runs.Clear();
        foreach (var r in ResultsStore.LoadSession(dir)) Runs.Add(r);
        SelectedRun = Runs.LastOrDefault();
        this.RaisePropertyChanged(nameof(SessionFolder));
        StatusLine = $"Opened {dir}: {Runs.Count} run(s). New runs are added to this session.";
    }

    private void ExportPng()
    {
        var run = SelectedRun;
        if (run is null || run.Report.Plots.Count == 0) { StatusLine = "The selected run has no plots."; return; }
        try
        {
            var written = new List<string>();
            for (int i = 0; i < run.Report.Plots.Count; i++)
            {
                var path = Path.Combine(run.Folder, $"plot{i + 1}.png");
                Views.PlotView.SavePng(run.Report.Plots[i], path);
                written.Add(Path.GetFileName(path));
            }
            StatusLine = $"Saved {string.Join(", ", written)} in {run.Folder}";
        }
        catch (Exception ex)
        {
            StatusLine = $"PNG export failed: {ex.Message}";
        }
    }

    private void OpenRunFolder()
    {
        var dir = SelectedRun?.Folder ?? _service.Store.SessionDir;
        if (string.IsNullOrEmpty(dir) || !Directory.Exists(dir)) return;
        try { System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo { FileName = dir, UseShellExecute = true }); }
        catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException) { StatusLine = ex.Message; }
    }

    private static void Replace<T>(ObservableCollection<T> target, IEnumerable<T> items)
    {
        target.Clear();
        foreach (var i in items) target.Add(i);
    }

    private void SaveSettings()
    {
        _settings.PythonPath = PythonPath;
        _settings.CurveGenDir = CurveGenDir;
        _settings.ResultsRoot = ResultsRoot;
        _settings.EqApoConfigDir = EqApoConfigDir;
        _settings.MicCalPath = MicCalPath;
        _settings.TargetCurvePath = TargetPath;
        _settings.OutputDevice = _outputDevice;
        _settings.InputDevice = _inputDevice;
        _settings.InChannel = InChannelIndex + 1;
        _settings.LoopbackDevice = _loopbackDevice;
        _settings.Takes = Takes;
        _settings.SilenceS = SilenceS;
        _settings.MinSnrDb = MinSnrDb;
        _settings.SmoothingIndex = SmoothingIndex;
        _settings.Engine = IsDaemonEngine ? "daemon" : IsWinApoEngine ? "winapo" : "eqapo";
        _settings.DaemonSink = _sinkDevice;
        _settings.DaemonLatencyMs = DaemonLatencyMs;
        _settings.Save(_settingsPath);
    }
}
