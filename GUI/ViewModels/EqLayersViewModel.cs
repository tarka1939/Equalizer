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

/// <summary>An IR the auto-EQ can be fitted to.</summary>
public sealed record IrOption(string Label, string Path)
{
    public override string ToString() => Label;
}

/// <summary>An auto-EQ filter row: read-only values, an on/off switch.</summary>
public sealed class AutoFilterRow : ReactiveObject
{
    private readonly Action<int, bool> _changed;
    private bool _enabled;
    public int Index { get; }
    public EqFilter Filter { get; }
    public string Number => (Index + 1).ToString(CultureInfo.InvariantCulture);

    public AutoFilterRow(int index, EqFilter filter, Action<int, bool> changed)
    {
        Index = index;
        Filter = filter;
        _enabled = filter.Enabled;
        _changed = changed;
    }

    public bool Enabled
    {
        get => _enabled;
        set { if (_enabled == value) return; this.RaiseAndSetIfChanged(ref _enabled, value); _changed(Index, value); }
    }
}

/// <summary>One ISO graphic-EQ band: a vertical slider, +/-12 dB.</summary>
public sealed class BandRow : ReactiveObject
{
    private readonly Action<int, double> _changed;
    private double _gain;
    public int Index { get; }
    public string Label { get; }

    public BandRow(int index, double hz, double gain, Action<int, double> changed)
    {
        Index = index;
        Label = EqProject.FormatHz(hz);
        _gain = gain;
        _changed = changed;
    }

    public double Gain
    {
        get => _gain;
        set
        {
            var v = Math.Round(Math.Clamp(value, -EqProject.GraphicLimitDb, EqProject.GraphicLimitDb), 1);
            if (v == _gain) return;
            this.RaiseAndSetIfChanged(ref _gain, v);
            this.RaisePropertyChanged(nameof(GainText));
            _changed(Index, v);
        }
    }

    public string GainText => _gain.ToString("+0.0;-0.0;0.0", CultureInfo.InvariantCulture);
}

/// <summary>One user filter: any of EqFilter.Types, with a slope for LS / HS / LP / HP.</summary>
public sealed class UserFilterRow : ReactiveObject
{
    private readonly Action _changed;
    private int _typeIndex;
    private double _fc, _q, _gain, _slope;
    private bool _enabled;

    public UserFilterRow(EqFilter f, Action changed)
    {
        _typeIndex = Math.Max(0, Array.IndexOf(EqFilter.Types, f.Type));
        _fc = f.Fc; _q = f.Q; _gain = f.GainDb; _enabled = f.Enabled;
        _slope = f.SlopeDb ?? 12;
        _changed = changed;
    }

    /// <summary>Same order as EqFilter.Types.</summary>
    public IReadOnlyList<string> TypeNames { get; } = new[]
    {
        "PK (peak)", "LSC (low shelf, centre, Q)", "HSC (high shelf, centre, Q)",
        "LS (low shelf, corner, slope)", "HS (high shelf, corner, slope)",
        "LP (low-pass)", "HP (high-pass)", "BP (band-pass)", "NO (notch)", "AP (all-pass)",
    };
    public int TypeIndex
    {
        get => _typeIndex;
        set
        {
            Set(ref _typeIndex, Math.Clamp(value, 0, EqFilter.Types.Length - 1));
            this.RaisePropertyChanged(nameof(HasSlope));
            this.RaisePropertyChanged(nameof(UsesGain));
            this.RaisePropertyChanged(nameof(UsesQ));
        }
    }
    public string Type => EqFilter.Types[_typeIndex];
    public double Fc { get => _fc; set => Set(ref _fc, value); }
    public double Q { get => _q; set => Set(ref _q, value); }
    public double GainDb { get => _gain; set => Set(ref _gain, value); }
    /// <summary>dB/oct: LS / HS up to 12; LP / HP 12, 24, 36 or 48 (others snap to the nearest on save).</summary>
    public double SlopeDb { get => _slope; set { Set(ref _slope, value); this.RaisePropertyChanged(nameof(UsesQ)); } }
    public bool Enabled { get => _enabled; set => Set(ref _enabled, value); }

    public bool HasSlope => EqFilter.HasSlope(Type);
    public bool UsesGain => EqFilter.UsesGain(Type);
    /// <summary>A corner shelf takes its shape from the slope; a steep LP / HP is Butterworth.</summary>
    public bool UsesQ => Type is not ("LS" or "HS") && !(Type is "LP" or "HP" && _slope > 12);

    public EqFilter ToFilter() => new(Type, _fc, _q, _gain, _enabled, HasSlope ? _slope : null);

    private void Set<T>(ref T field, T value, [System.Runtime.CompilerServices.CallerMemberName] string? name = null)
    {
        if (EqualityComparer<T>.Default.Equals(field, value)) return;
        field = value;
        this.RaisePropertyChanged(name);
        _changed();
    }
}

/// <summary>One point of the curve layer: a frequency and a gain.</summary>
public sealed class CurvePointRow : ReactiveObject
{
    private readonly Action _changed;
    private double _hz, _db;

    public CurvePointRow(CurvePoint p, Action changed)
    {
        _hz = p.Hz; _db = p.Db;
        _changed = changed;
    }

    public double Hz { get => _hz; set { if (_hz == value) return; this.RaiseAndSetIfChanged(ref _hz, value); _changed(); } }
    public double Db { get => _db; set { if (_db == value) return; this.RaiseAndSetIfChanged(ref _db, value); _changed(); } }
    public CurvePoint ToPoint() => new(_hz, _db);
}

/// <summary>
/// The EQ tab, Equalizer APO / REW style: four layers summed into one config.
///   1. Auto-EQ -- the best-fit parametric filters from a measurement
///      (<c>eq-curvegen autoeq</c>), read-only, each switchable;
///   2. graphic EQ on ISO bands (10 / 15 / 31, default 31), +/-12 dB;
///   3. the user's own PK / LSC / HSC filters;
///   4. an arbitrary curve as frequency / gain points, typed in or imported
///      from a REW-style 'Hz dB' file (Equalizer APO: a GraphicEQ line;
///      eq-daemon: a minimum-phase FIR).
///
/// The GUI only edits the project JSON. <c>eq-curvegen layers</c> renders it
/// (config + plots) after each edit, so what is drawn is exactly what would
/// be written. Applying goes through the Measure tab's Equalizer APO session
/// (live_test.txt, with config.txt backed up) -- never anywhere else.
/// </summary>
public sealed class EqLayersViewModel : ReactiveObject
{
    private readonly MeasureViewModel _host;
    private readonly SemaphoreSlim _renderGate = new(1, 1);
    private CancellationTokenSource? _debounce;
    private EqProject? _project;
    private bool _loading;

    /// <summary>Delay between an edit and its re-render; null renders only on demand (tests).</summary>
    public TimeSpan? AutoRenderDelay { get; set; } = TimeSpan.FromMilliseconds(500);

    public EqLayersViewModel(MeasureViewModel host)
    {
        _host = host;
        var idle = host.WhenAnyValue(x => x.IsBusy).Select(b => !b);
        var hasProject = this.WhenAnyValue(x => x.HasProject);
        var idleWithProject = idle.CombineLatest(hasProject, (a, b) => a && b);

        NewProjectCommand = ReactiveCommand.CreateFromTask(NewProjectAsync, idle);
        OpenProjectCommand = ReactiveCommand.CreateFromTask(OpenProjectAsync, idle);
        AutoEqCommand = ReactiveCommand.CreateFromTask(AutoEqAsync, idle);
        ResetCorrectRangeCommand = ReactiveCommand.Create(ResetCorrectRange);
        CorrectWholeRangeCommand = ReactiveCommand.Create(CorrectWholeRange);
        BrowseIrCommand = ReactiveCommand.CreateFromTask(async () =>
        {
            var p = await _host.Dialogs.PickFileAsync("Impulse response (WAV)", "*.wav");
            if (p is not null) { _irBrowsed = true; IrPath = p; }
        });
        RenderCommand = ReactiveCommand.CreateFromTask(() => RenderAsync(), hasProject);
        ApplyCommand = ReactiveCommand.CreateFromTask(ApplyAsync, idleWithProject);
        ApplyToDaemonCommand = ReactiveCommand.CreateFromTask(ApplyToDaemonAsync, idleWithProject);
        ApplyToApoCommand = ReactiveCommand.CreateFromTask(ApplyToApoAsync, idleWithProject);
        RemoveFromApoCommand = ReactiveCommand.CreateFromTask(RemoveFromApoAsync, idle);
        AddUserFilterCommand = ReactiveCommand.Create(AddUserFilter, hasProject);
        RemoveUserFilterCommand = ReactiveCommand.Create<UserFilterRow>(RemoveUserFilter);
        ResetGraphicCommand = ReactiveCommand.Create(ResetGraphic, hasProject);
        AddCurvePointCommand = ReactiveCommand.Create(AddCurvePoint, hasProject);
        RemoveCurvePointCommand = ReactiveCommand.Create<CurvePointRow>(RemoveCurvePoint);
        ImportCurveCommand = ReactiveCommand.CreateFromTask(ImportCurveAsync, idleWithProject);
        ImportConfigCommand = ReactiveCommand.CreateFromTask(ImportConfigAsync, idleWithProject);
        ClearCurveCommand = ReactiveCommand.Create(ClearCurve, hasProject);

        // Offer the Measure tab's 'before' IRs as auto-EQ inputs as they appear.
        host.WhenAnyValue(x => x.BeforeStatus).Subscribe(_ => RefreshIrOptions());
    }

    // ── Project ─────────────────────────────────────────────────────────────

    private string _projectPath = "";
    public string ProjectPath { get => _projectPath; private set { this.RaiseAndSetIfChanged(ref _projectPath, value); this.RaisePropertyChanged(nameof(ProjectStatus)); } }
    public bool HasProject { get => _hasProject; private set => this.RaiseAndSetIfChanged(ref _hasProject, value); }
    private bool _hasProject;
    public string ProjectStatus => _project is null
        ? "No EQ project yet: run Auto-EQ on a 'before' measurement, or start an empty one."
        : $"Project: {ProjectPath}" + (_project.HasMeasurement ? $"\nFitted to: {_project.MeasurementSource}" : "\nNo measurement attached (no measured/predicted plot).");

    /// <summary>Where a project made by this session lives: &lt;session&gt;/eq/project.json.</summary>
    private string SessionProjectPath => Path.Combine(_host.Service.Store.EnsureSession(), "eq", LiveTestService.LayersProjectName);

    private string PreviewDir => Path.Combine(_host.Service.Store.EnsureSession(), "eq", "preview");

    public async Task NewProjectAsync()
    {
        var path = SessionProjectPath;
        if (File.Exists(path) && !await _host.Dialogs.ConfirmAsync("New EQ project",
                $"Replace the EQ project\n  {path}\nwith an empty one (all layers flat)?", "Replace"))
            return;
        var p = EqProject.New(bands: BandSet);
        p.Save(path);
        await LoadProjectAsync(path);
    }

    private async Task OpenProjectAsync()
    {
        var path = await _host.Dialogs.PickFileAsync("EQ project (curvegen-eq-project JSON)", "*.json");
        if (path is not null) await LoadProjectAsync(path);
    }

    /// <summary>Open a project file; edits are saved back to it.</summary>
    public async Task LoadProjectAsync(string path)
    {
        try { _project = EqProject.Load(path); }
        catch (Exception ex) when (ex is IOException or System.Text.Json.JsonException or UnauthorizedAccessException)
        {
            Status = $"Cannot open {path}: {ex.Message}";
            return;
        }
        ProjectPath = path;
        HasProject = true;
        Rebuild();
        await RenderAsync();
    }

    // ── Layer 1: auto-EQ ────────────────────────────────────────────────────

    public ObservableCollection<AutoFilterRow> AutoFilters { get; } = new();
    public bool AutoEnabled { get => _autoEnabled; set => SetLayer(ref _autoEnabled, value, "auto"); }
    private bool _autoEnabled = true;

    public ObservableCollection<IrOption> IrOptions { get; } = new();
    private IrOption? _selectedIr;
    public IrOption? SelectedIr
    {
        get => _selectedIr;
        set { this.RaiseAndSetIfChanged(ref _selectedIr, value); if (value is not null) IrPath = value.Path; }
    }
    private string _irPath = "";
    private bool _irBrowsed;
    public string IrPath { get => _irPath; set => this.RaiseAndSetIfChanged(ref _irPath, value); }
    /// <summary>The parametric auto-EQ's filter ceiling: CurveGen's parametric.DEFAULT_FILTERS.</summary>
    public const int DefaultAutoFilters = 20;
    private int _autoFilterCount = DefaultAutoFilters;
    public int AutoFilterCount { get => _autoFilterCount; set => this.RaiseAndSetIfChanged(ref _autoFilterCount, Math.Clamp(value, 1, 30)); }

    /// <summary>eq-curvegen autoeq --mode values, in <see cref="AutoModeOptions"/> order.</summary>
    public static readonly string[] AutoModes = { "parametric", "hybrid", "fir", "inverse" };
    public string[] AutoModeOptions { get; } =
    {
        "Parametric filters",
        "Hybrid: wide filters + precise FIR",
        "FIR: one FIR, notches left alone",
        "Inverse: the response flipped, every dip filled",
    };

    /// <summary>How the auto layer is realised (autoeq --mode). Parametric is
    /// the default. "hybrid": a few wide bells and the precise rest as an FIR;
    /// "fir": no filters, the whole correction as an FIR fitted at 1/12 octave
    /// with narrow notches left alone; "inverse": no filters, the measured
    /// response flipped around the target, 1/24 octave, every dip filled (or
    /// the raw response, with Fit to: none). Before 2026-12-10 "fir" was
    /// today's hybrid. Changing the mode moves the filter count (20 / 4) and
    /// the notch depth (6 / 0 dB) to that mode's default.</summary>
    private int _autoModeIndex;
    public int AutoModeIndex
    {
        get => _autoModeIndex;
        set
        {
            value = Math.Clamp(value, 0, AutoModes.Length - 1);
            if (value == _autoModeIndex) return;
            this.RaiseAndSetIfChanged(ref _autoModeIndex, value);
            if (value <= 1) AutoFilterCount = value == 1 ? 4 : DefaultAutoFilters;
            if (value >= 2) NotchDepthDb = value == 2 ? DefaultNotchDepthDb : 0;
            this.RaisePropertyChanged(nameof(AutoHybridMode));
            this.RaisePropertyChanged(nameof(AutoUsesFilters));
            this.RaisePropertyChanged(nameof(AutoUsesFir));
            this.RaisePropertyChanged(nameof(AutoIsFirOnly));
        }
    }
    /// <summary>The fir and inverse modes: no filters, so notches can be skipped.</summary>
    public bool AutoIsFirOnly => _autoModeIndex >= 2;

    /// <summary>FIR and inverse modes: a dip at least this deep below its surroundings and
    /// at most 1/3 octave wide is a notch (a cancellation) and is not filled
    /// (autoeq --notch-depth); 0 = fill every dip (the inverse mode's default).</summary>
    public const double DefaultNotchDepthDb = 6.0;
    private double _notchDepthDb = DefaultNotchDepthDb;
    public double NotchDepthDb
    {
        get => _notchDepthDb;
        set => this.RaiseAndSetIfChanged(ref _notchDepthDb, double.IsFinite(value) ? Math.Clamp(value, 0, 40) : DefaultNotchDepthDb);
    }
    public string AutoMode => AutoModes[_autoModeIndex];
    /// <summary>The "hybrid" mode (wide filters + precise FIR) on or off.</summary>
    public bool AutoHybridMode { get => _autoModeIndex == 1; set => AutoModeIndex = value ? 1 : 0; }
    public bool AutoUsesFilters => _autoModeIndex <= 1;
    public bool AutoUsesFir => _autoModeIndex != 0;

    /// <summary>The smoothing the fit sees (autoeq --fit-smoothing), in
    /// <see cref="FitSmoothingOptions"/> order; null = the mode's own default
    /// (parametric 1/3, hybrid and fir 1/12, inverse 1/24 octave). "none" is the
    /// raw response: there to show why every fit smooths.</summary>
    public static readonly string?[] FitSmoothings = { null, "3", "6", "12", "24", "48", "var", "none" };
    public string[] FitSmoothingOptions { get; } =
        { "mode default", "1/3 octave", "1/6 octave", "1/12 octave", "1/24 octave", "1/48 octave", "variable (fine bass)",
          "none (raw response)" };
    private int _fitSmoothingIndex;
    public int FitSmoothingIndex
    {
        get => _fitSmoothingIndex;
        set => this.RaiseAndSetIfChanged(ref _fitSmoothingIndex, Math.Clamp(value, 0, FitSmoothings.Length - 1));
    }
    public string? FitSmoothing => FitSmoothings[_fitSmoothingIndex];
    /// <summary>The range the auto-EQ corrects (autoeq --correct-range); the rest stays at
    /// 0 dB. The default, 20-300 Hz, is below the room's transition region, where a
    /// one-microphone measurement can be equalised (Toole, Sound Reproduction 3rd ed.
    /// 12.2.3: 200-400 Hz in domestic rooms; 13.2.3: about 300-400 Hz). Above it a
    /// single point mixes the speaker with reflections that move with every step.
    /// The sliders are log10(Hz), so a drag covers the octaves evenly.</summary>
    public const double DefaultCorrectLoHz = 20, DefaultCorrectHiHz = 300;
    public const double CorrectMinHz = 20, CorrectMaxHz = 20000;
    public double CorrectLog10Min => Math.Log10(CorrectMinHz);
    public double CorrectLog10Max => Math.Log10(CorrectMaxHz);
    private double _correctLoHz = DefaultCorrectLoHz, _correctHiHz = DefaultCorrectHiHz;
    public double CorrectLoHz
    {
        get => _correctLoHz;
        set
        {
            var v = double.IsFinite(value) ? Math.Clamp(Math.Round(value), CorrectMinHz, _correctHiHz / 2) : DefaultCorrectLoHz;
            if (v == _correctLoHz) return;
            this.RaiseAndSetIfChanged(ref _correctLoHz, v);
            this.RaisePropertyChanged(nameof(CorrectLoLog));
            this.RaisePropertyChanged(nameof(CorrectRangeText));
        }
    }
    public double CorrectHiHz
    {
        get => _correctHiHz;
        set
        {
            var v = double.IsFinite(value) ? Math.Clamp(Math.Round(value), _correctLoHz * 2, CorrectMaxHz) : DefaultCorrectHiHz;
            if (v == _correctHiHz) return;
            this.RaiseAndSetIfChanged(ref _correctHiHz, v);
            this.RaisePropertyChanged(nameof(CorrectHiLog));
            this.RaisePropertyChanged(nameof(CorrectRangeText));
        }
    }
    public double CorrectLoLog { get => Math.Log10(_correctLoHz); set => CorrectLoHz = Math.Pow(10, value); }
    public double CorrectHiLog { get => Math.Log10(_correctHiHz); set => CorrectHiHz = Math.Pow(10, value); }
    public string CorrectRangeText => $"{Hz(_correctLoHz)} - {Hz(_correctHiHz)}";
    private static string Hz(double v) => v >= 1000
        ? (v / 1000).ToString(v >= 10000 ? "0.#" : "0.##", System.Globalization.CultureInfo.InvariantCulture) + " kHz"
        : v.ToString("0", System.Globalization.CultureInfo.InvariantCulture) + " Hz";
    public void ResetCorrectRange() { CorrectHiHz = CorrectMaxHz; CorrectLoHz = DefaultCorrectLoHz; CorrectHiHz = DefaultCorrectHiHz; }
    public void CorrectWholeRange() { CorrectLoHz = CorrectMinHz; CorrectHiHz = CorrectMaxHz; }

    /// <summary>Highest frequency the FIR part corrects; 0 = the whole fit range.</summary>
    private double _autoFirMaxHz;
    public double AutoFirMaxHz { get => _autoFirMaxHz; set => this.RaiseAndSetIfChanged(ref _autoFirMaxHz, Math.Clamp(value, 0, 20000)); }

    private void RefreshIrOptions()
    {
        IrOptions.Clear();
        foreach (var (label, path) in _host.BeforeIrs.OrderBy(kv => kv.Key, StringComparer.Ordinal))
            IrOptions.Add(new IrOption($"before {label}: {Path.GetFileName(path)}", path));
        // A newer 'before' replaces the fitted IR, unless the operator browsed for one.
        if (!_irBrowsed && IrOptions.Count > 0) SelectedIr = IrOptions[0];
    }

    /// <summary>Fit layer 1 to the chosen IR (nothing plays). Layers 2 and 3 are kept.</summary>
    public Task AutoEqAsync() => _host.RunBusy("Auto-EQ", async ct =>
    {
        var ir = IrPath.Trim();
        if (ir.Length == 0 || !File.Exists(ir))
        {
            Status = "Choose an impulse response: measure 'before' in the Measure & Test tab, or Browse for a WAV.";
            return;
        }
        var path = _project is null ? SessionProjectPath : ProjectPath;
        if (_project is not null) SaveProject();
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        if (_host.Target is { } t && !File.Exists(t))
        {
            Status = $"Target file not found: {t} (Measure & Test tab, step 5).";
            return;
        }
        var run = await _host.Service.AutoEqAsync(ir, path, BandSet, AutoFilterCount, _host.MaxGainDb, _host.Harman,
                                                  _host.MicCal, null, ct, _host.Target,
                                                  AutoMode, AutoFirMaxHz > 0 ? AutoFirMaxHz : null, FitSmoothing,
                                                  AutoIsFirOnly ? NotchDepthDb : null,
                                                  (CorrectLoHz, CorrectHiHz));
        _host.AddRun(run);
        if (run.Report.IsError) { Show(run); return; }
        _project = EqProject.Load(path);
        ProjectPath = path;
        HasProject = true;
        Rebuild();
        Show(run);
    });

    // ── Layer 2: graphic EQ ─────────────────────────────────────────────────

    public IReadOnlyList<string> BandSetNames { get; } = new[] { "10 bands (1/1 octave)", "15 bands (2/3 octave)", "31 bands (1/3 octave)" };
    private int _bandSetIndex = 2;
    public int BandSetIndex
    {
        get => _bandSetIndex;
        set
        {
            value = Math.Clamp(value, 0, 2);
            if (value == _bandSetIndex) return;
            this.RaiseAndSetIfChanged(ref _bandSetIndex, value);
            if (!_loading && _project is not null) _ = SwitchBandsAsync(EqProject.BandSets[value]);
        }
    }
    public int BandSet => EqProject.BandSets[_bandSetIndex];
    public ObservableCollection<BandRow> Bands { get; } = new();
    public bool GraphicEnabled { get => _graphicEnabled; set => SetLayer(ref _graphicEnabled, value, "graphic"); }
    private bool _graphicEnabled = true;

    /// <summary>layers.py moves the curve onto the new band set (keeping its shape); then reload.</summary>
    public async Task SwitchBandsAsync(int bands)
    {
        if (_project is null) return;
        SaveProject();
        await RenderAsync(bands);
        try { _project = EqProject.Load(ProjectPath); }
        catch (Exception ex) when (ex is IOException or System.Text.Json.JsonException) { Status = ex.Message; }
        Rebuild();
    }

    private void ResetGraphic()
    {
        if (_project is null) return;
        _project.ResetGraphic();
        Rebuild();
        Edited();
    }

    // ── Layer 3: user parametric ────────────────────────────────────────────

    public ObservableCollection<UserFilterRow> UserFilters { get; } = new();
    public bool UserEnabled { get => _userEnabled; set => SetLayer(ref _userEnabled, value, "user"); }
    private bool _userEnabled = true;

    private void AddUserFilter()
    {
        UserFilters.Add(new UserFilterRow(new EqFilter("PK", 1000, 1.0, 0.0), UserChanged));
        UserChanged();
    }

    private void RemoveUserFilter(UserFilterRow row)
    {
        UserFilters.Remove(row);
        UserChanged();
    }

    private void UserChanged()
    {
        if (_loading || _project is null) return;
        _project.SetUserFilters(UserFilters.Select(r => r.ToFilter()));
        Edited();
    }

    // ── Layer 4: curve ──────────────────────────────────────────────────────

    /// <summary>Above this many points the curve is not edited row by row (import replaces it).</summary>
    public const int MaxEditableCurvePoints = 64;

    public ObservableCollection<CurvePointRow> CurvePoints { get; } = new();
    public bool CurveEnabled { get => _curveEnabled; set => SetLayer(ref _curveEnabled, value, "curve"); }
    private bool _curveEnabled = true;
    private bool _curveEditable = true;
    public bool CurveEditable { get => _curveEditable; private set => this.RaiseAndSetIfChanged(ref _curveEditable, value); }
    private string _curveStatus = "";
    public string CurveStatus { get => _curveStatus; private set => this.RaiseAndSetIfChanged(ref _curveStatus, value); }

    private void AddCurvePoint()
    {
        if (!CurveEditable) return;
        var last = CurvePoints.Count > 0 ? CurvePoints.Max(r => r.Hz) : 0;
        var hz = last <= 0 ? 1000 : Math.Min(20000, Math.Round(last * 2));
        if (hz <= last) { Status = "The curve already ends at 20 kHz; edit a point instead."; return; }
        CurvePoints.Add(new CurvePointRow(new CurvePoint(hz, 0), CurveChanged));
        CurveChanged();
    }

    private void RemoveCurvePoint(CurvePointRow row)
    {
        CurvePoints.Remove(row);
        CurveChanged();
    }

    private void CurveChanged()
    {
        if (_loading || _project is null || !CurveEditable) return;
        _project.SetCurvePoints(CurvePoints.Select(r => r.ToPoint()));
        UpdateCurveStatus();
        Edited();
    }

    private void ClearCurve()
    {
        if (_project is null) return;
        _project.SetCurvePoints(Array.Empty<CurvePoint>(), "");
        Rebuild();
        Edited();
    }

    /// <summary>Replace the curve with a 'Hz dB' file, read by CurveGen (layers --curve), then reload.</summary>
    private async Task ImportCurveAsync()
    {
        if (_project is null) return;
        var file = await _host.Dialogs.PickFileAsync("Curve ('Hz dB' lines, REW format)", "*.txt", "*.frd", "*.csv");
        if (file is null) return;
        await RenderAsync(curveFile: file);
        try { _project = EqProject.Load(ProjectPath); }
        catch (Exception ex) when (ex is IOException or System.Text.Json.JsonException) { Status = ex.Message; }
        Rebuild();
    }

    /// <summary>
    /// Add an Equalizer APO config's or a REW filter export's filters to the
    /// user layer and its GraphicEQ to the curve layer, read by CurveGen
    /// (<c>eq-curvegen import</c>), then reload. A project is one curve for
    /// every channel, so for a file with a different chain per channel the
    /// operator picks the left or the right one. Nothing is played or applied.
    /// </summary>
    private async Task ImportConfigAsync()
    {
        if (_project is null) return;
        var file = await _host.Dialogs.PickFileAsync("Equalizer APO config or REW filter export", "*.txt", "*.cfg");
        if (file is null) return;
        var run = await ImportOnceAsync(file, null);
        if (run is { Report.IsError: true } && run.Report.Summary.Any(s => s.Contains("treats channels differently", StringComparison.Ordinal)))
        {
            string name = Path.GetFileName(file);
            string? channel =
                await _host.Dialogs.ConfirmAsync("Import", $"{name} has a different EQ for each channel, and a project holds one " +
                                                 "curve for every channel.\n\nImport the left speaker's (L)?", "Import L") ? "L"
                : await _host.Dialogs.ConfirmAsync("Import", $"Import the right speaker's (R) from {name} instead?", "Import R") ? "R"
                : null;
            if (channel is null)
            {
                Status = "Nothing imported.";
                return;
            }
            run = await ImportOnceAsync(file, channel);
        }
        try { _project = EqProject.Load(ProjectPath); }
        catch (Exception ex) when (ex is IOException or System.Text.Json.JsonException) { Status = ex.Message; }
        Rebuild();
    }

    private async Task<RunEntry?> ImportOnceAsync(string file, string? channel)
    {
        await _renderGate.WaitAsync();
        try
        {
            SaveProject();
            var run = await _host.Service.ImportIntoProjectAsync(ProjectPath, PreviewDir, file, channel, null, CancellationToken.None);
            Show(run);
            return run;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException)
        {
            Status = $"Import failed: {ex.Message}";
            return null;
        }
        finally { _renderGate.Release(); }
    }

    private void UpdateCurveStatus()
    {
        if (_project is null) { CurveStatus = ""; return; }
        var pts = _project.CurvePoints;
        var name = _project.CurveName;
        CurveStatus = pts.Count == 0
            ? "No curve (flat). Add points, or import a 'Hz dB' file."
            : $"{pts.Count} point(s){(name.Length > 0 ? $" ({name})" : "")}, " +
              $"{EqProject.FormatHz(pts[0].Hz)}-{EqProject.FormatHz(pts[^1].Hz)} Hz" +
              (CurveEditable ? "" : $"; too many to edit here (over {MaxEditableCurvePoints}): import again or Clear.");
    }

    // ── Preamp ──────────────────────────────────────────────────────────────

    private bool _preampAuto = true;
    public bool PreampAuto
    {
        get => _preampAuto;
        set { this.RaiseAndSetIfChanged(ref _preampAuto, value); PreampChanged(); }
    }
    private double _preampFixedDb;
    public double PreampFixedDb
    {
        get => _preampFixedDb;
        set { this.RaiseAndSetIfChanged(ref _preampFixedDb, Math.Clamp(value, -30, 6)); if (!_preampAuto) PreampChanged(); }
    }

    private void PreampChanged()
    {
        if (_loading || _project is null) return;
        _project.PreampDb = _preampAuto ? null : _preampFixedDb;
        Edited();
    }

    // ── Render / plot ───────────────────────────────────────────────────────

    private IReadOnlyList<PlotSpec> _plots = new List<PlotSpec>();
    public IReadOnlyList<PlotSpec> Plots { get => _plots; private set => this.RaiseAndSetIfChanged(ref _plots, value); }
    private string _summary = "";
    public string Summary { get => _summary; private set => this.RaiseAndSetIfChanged(ref _summary, value); }
    private string _configText = "";
    public string ConfigText { get => _configText; private set => this.RaiseAndSetIfChanged(ref _configText, value); }
    private string _status = "Nothing plays from this tab. Apply writes live_test.txt only, through the test session.";
    public string Status { get => _status; private set => this.RaiseAndSetIfChanged(ref _status, value); }

    /// <summary>The last successful render's config (null when the project changed since, or failed).</summary>
    public string? RenderedConfig { get; private set; }

    /// <summary>Save, then <c>eq-curvegen layers</c> into the preview folder and redraw.</summary>
    public async Task RenderAsync(int? bands = null, string? curveFile = null)
    {
        if (_project is null) return;
        await _renderGate.WaitAsync();
        try
        {
            SaveProject();
            var run = await _host.Service.RenderLayersAsync(ProjectPath, PreviewDir, bands, null, CancellationToken.None,
                                                            curveFile: curveFile);
            Show(run);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException)
        {
            Status = $"Render failed: {ex.Message}";
        }
        finally { _renderGate.Release(); }
    }

    private void Show(RunEntry run)
    {
        Plots = run.Report.Plots;
        Summary = string.Join("\n", run.Report.Summary);
        var cfg = run.Report.FilePath("config");
        RenderedConfig = run.Report.IsError ? null : cfg;
        ConfigText = cfg is not null && File.Exists(cfg) ? File.ReadAllText(cfg) : "";
        Status = run.Report.IsError ? $"ERROR: {run.Report.Summary.FirstOrDefault()}" : $"Rendered {DateTime.Now:HH:mm:ss}.";
    }

    // ── Apply ───────────────────────────────────────────────────────────────

    /// <summary>
    /// Render into a new run folder (kept: config, project snapshot, plots),
    /// confirm, and write that config to live_test.txt through the session.
    /// </summary>
    public Task ApplyAsync() => _host.RunBusy("Apply EQ layers", async ct =>
    {
        if (_project is null) return;
        if (!_host.SessionActive)
        {
            Status = "Start the Equalizer APO test session in the Measure & Test tab first (it backs config.txt up).";
            return;
        }
        SaveProject();
        var run = await _host.Service.RenderLayersAsync(ProjectPath, _host.Service.Store.CreateRunDir("eq-apply"), null, null, ct);
        _host.AddRun(run);
        Show(run);
        if (run.Report.IsError || run.Report.FilePath("config") is not { } cfg) return;
        int filters = File.ReadLines(cfg).Count(l => l.StartsWith("Filter: ON", StringComparison.Ordinal));
        bool curve = File.ReadLines(cfg).Any(l => l.StartsWith("GraphicEQ:", StringComparison.Ordinal));
        var preamp = run.Report.DataNumber("preamp_db") is { } p ? $"{p:+0.00;-0.00} dB" : "?";
        if (!await _host.Dialogs.ConfirmAsync("Apply EQ layers",
                $"Write the combined EQ to live_test.txt?\n\n  preamp {preamp}, {filters} active filter(s)" +
                (curve ? " and the curve (GraphicEQ)" : "") + $"\n  {cfg}\n\n" +
                "Equalizer APO applies it to everything this device plays. Nothing is played now.", "Apply"))
        {
            Status = "Not applied.";
            return;
        }
        await _host.ApplyLayeredConfigAsync(cfg, ct);
        Status = $"Applied {Path.GetFileName(Path.GetDirectoryName(cfg))}/{Path.GetFileName(cfg)}. " +
                 "Use 'Measure AFTER + compare' in the Measure & Test tab to check it.";
    });

    // ── Apply to eq-daemon ──────────────────────────────────────────────────

    /// <summary>Makes the connection to eq-daemon; tests swap in a fake.</summary>
    public Func<IDaemonClient> DaemonFactory { get; set; } = () => new IpcClient();

    /// <summary>
    /// Send the same chain to this project's own engine: render it into a new
    /// run folder as a version-2 filter preset (<c>layers --preset</c>), confirm,
    /// then set_preamp + set_filters + set_fir (the curve layer) or clear_fir,
    /// and read get_state back to check the daemon holds that chain. A FIR is
    /// only right at the rate it was designed for, so with one the daemon's
    /// rate is checked first and nothing is sent on a mismatch. Equalizer
    /// APO's files are not touched. On Windows the daemon is reached over
    /// its named pipe.
    /// </summary>
    public Task ApplyToDaemonAsync() => _host.RunBusy("Apply to eq-daemon", async ct =>
    {
        if (_project is null) return;
        using var daemon = DaemonFactory();
        if (!daemon.IsSupported)
        {
            Status = "This build has no transport to eq-daemon. Use 'Apply to Equalizer APO' here.";
            return;
        }
        SaveProject();
        var run = await _host.Service.RenderLayersAsync(ProjectPath, _host.Service.Store.CreateRunDir("eq-daemon"),
                                                        null, null, ct, enginePreset: true);
        _host.AddRun(run);
        Show(run);
        if (run.Report.IsError || run.Report.FilePath("preset") is not { } path) return;
        EnginePreset preset;
        try { preset = EnginePreset.Load(path); }
        catch (Exception ex) when (ex is IOException or InvalidDataException) { Status = $"Cannot read {path}: {ex.Message}"; return; }
        if (preset.Filters.Count > IpcClient.MaxFilters)
        {
            Status = $"{preset.Filters.Count} filters: eq-daemon takes at most {IpcClient.MaxFilters}.";
            return;
        }
        if (preset.Fir is { } f0 && f0.SampleRate != _project.SampleRate)
        {
            Status = $"The preset's FIR is for {f0.SampleRate} Hz but the project runs at {_project.SampleRate} Hz.";
            return;
        }
        if (!await _host.Dialogs.ConfirmAsync("Apply to eq-daemon",
                $"Send the combined EQ to eq-daemon?\n\n  {preset.Describe()}\n  {path}\n\n" +
                "The daemon applies it to everything routed through it. Nothing is played now.", "Apply"))
        {
            Status = "Not sent.";
            return;
        }
        if (!await daemon.ConnectAsync(ct))
        {
            Status = "Cannot connect to eq-daemon. Is it running? (Measure & Test: engine eq-daemon, Start session.)";
            return;
        }
        var (ok, msg) = await DaemonApply.SendAsync(daemon, preset, ct);
        // A bypassed daemon (a test session's, or set so by hand) would take
        // the curve and not be heard with it (TEST_RESULTS run 15).
        if (ok && !await daemon.SetEnabledAsync(true, ct)) { ok = false; msg = "eq-daemon took the curve but refused set_enabled true."; }
        Status = ok ? msg.TrimEnd('.') + $" ({Path.GetFileName(Path.GetDirectoryName(path))})." +
                      _host.RememberDaemonPreset(path) : msg;
        // In a daemon test session this is now the applied curve that
        // "Measure AFTER + compare" judges against (its Equalizer APO twin).
        if (ok && run.Report.FilePath("config") is { } cfg) _host.MarkDaemonApplied(cfg, path);
    });

    // ── Apply to the Windows APO (in-repo Equalizer.dll) ─────────────────────

    /// <summary>Whether Equalizer.dll is in the APO catalog; tests swap in a fake.</summary>
    public Func<bool?> ApoRegistered { get; set; } = ApoPresetFile.IsApoRegistered;

    /// <summary>
    /// Give the same chain to this repo's own Windows APO: render it as a
    /// version-2 filter preset (<c>layers --preset</c>) into a new run folder,
    /// confirm, then put it where the APO reads it (<see cref="ApoPresetFile"/>),
    /// which applies it within about a second with no audio restart. A file
    /// already there is kept in the run folder. With a curve layer (a FIR) the
    /// selected output's mix rate must be known and equal the project's,
    /// because the APO refuses a FIR at any other rate and then plays its
    /// built-in curve. Equalizer APO's files are not touched.
    /// </summary>
    public Task ApplyToApoAsync() => _host.RunBusy("Apply to Windows APO", async ct =>
    {
        if (_project is null) return;
        SaveProject();
        var run = await _host.Service.RenderLayersAsync(ProjectPath, _host.Service.Store.CreateRunDir("eq-winapo"),
                                                        null, null, ct, enginePreset: true);
        _host.AddRun(run);
        Show(run);
        if (run.Report.IsError || run.Report.FilePath("preset") is not { } path) return;
        EnginePreset preset;
        try { preset = EnginePreset.Load(path); }
        catch (Exception ex) when (ex is IOException or InvalidDataException) { Status = $"Cannot read {path}: {ex.Message}"; return; }
        if (preset.Filters.Count > IpcClient.MaxFilters)
        {
            Status = $"{preset.Filters.Count} filters: the APO takes at most {IpcClient.MaxFilters}.";
            return;
        }
        if (preset.Fir is { } fir)
        {
            int mix = _host.OutputMixRate;
            if (mix <= 0)
            {
                Status = "The curve layer is a FIR, which is only right at the device's mix rate, and that is not known yet: " +
                         "press 'Refresh devices' in the Measure & Test tab and pick the output. Nothing written.";
                return;
            }
            if (mix != fir.SampleRate)
            {
                Status = $"{_host.OutputName} mixes at {mix} Hz; the curve's FIR is designed for {fir.SampleRate} Hz, " +
                         "so the APO would refuse it and play its built-in curve. Nothing written. Make the EQ project's " +
                         "sample rate match (Auto-EQ on a measurement at that rate sets it), or switch the curve layer off.";
                return;
            }
        }
        var target = _host.ApoPreset;
        var registered = ApoRegistered();
        var note = registered switch
        {
            false => "\n\nEqualizer.dll is NOT registered on this machine, so the file does nothing until it is " +
                     "(LIVE_TEST_PLAN.md L4).",
            null => "\n\nWhether Equalizer.dll is registered could not be read.",
            _ => "",
        };
        if (!await _host.Dialogs.ConfirmAsync("Apply to Windows APO",
                $"Write the combined EQ to the in-repo APO's preset file?\n\n  {preset.Describe()}\n  {target.Path}" +
                (target.Exists ? "\n\nThe file there now is kept in the run folder." : "") +
                "\n\nThe APO applies it within a second to everything the device it is installed on plays. " +
                "Equalizer APO's config is not touched. Nothing is played now." + note, "Apply"))
        {
            Status = "Not written.";
            return;
        }
        string? previous;
        try { previous = target.Install(path, Path.GetDirectoryName(path)!); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Status = $"Cannot write {target.Path}: {ex.Message}";
            return;
        }
        Status = $"Wrote {target.Path} ({preset.Describe()})." +
                 (previous is null ? "" : $" The previous file is in {Path.GetFileName(Path.GetDirectoryName(path))}.") +
                 (registered == false ? " Equalizer.dll is not registered, so nothing plays it yet." : "");
    });

    /// <summary>
    /// Take the APO's preset file away so it plays its built-in curve again.
    /// The file is moved into a new run folder, not deleted.
    /// </summary>
    public Task RemoveFromApoAsync() => _host.RunBusy("Windows APO: built-in curve", async ct =>
    {
        var target = _host.ApoPreset;
        if (!target.Exists)
        {
            Status = $"No preset file at {target.Path}; the APO already plays its built-in curve.";
            return;
        }
        if (!await _host.Dialogs.ConfirmAsync("Windows APO: built-in curve",
                $"Remove the in-repo APO's preset file so it plays its built-in curve again?\n\n  {target.Path}\n\n" +
                "The file is moved to a new run folder, not deleted.", "Remove"))
        {
            Status = "Not removed.";
            return;
        }
        var dir = _host.Service.Store.CreateRunDir("eq-winapo-off");
        try
        {
            var kept = target.Remove(dir);
            Status = $"Removed; the APO plays its built-in curve. The file is in {kept}.";
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Status = $"Cannot move {target.Path}: {ex.Message}";
        }
        await Task.CompletedTask;
    });

    // ── Plumbing ────────────────────────────────────────────────────────────

    public ReactiveCommand<Unit, Unit> ApplyToDaemonCommand { get; }
    public ReactiveCommand<Unit, Unit> ApplyToApoCommand { get; }
    public ReactiveCommand<Unit, Unit> RemoveFromApoCommand { get; }
    public ReactiveCommand<Unit, Unit> NewProjectCommand { get; }
    public ReactiveCommand<Unit, Unit> ResetCorrectRangeCommand { get; }
    public ReactiveCommand<Unit, Unit> CorrectWholeRangeCommand { get; }
    public ReactiveCommand<Unit, Unit> OpenProjectCommand { get; }
    public ReactiveCommand<Unit, Unit> AutoEqCommand { get; }
    public ReactiveCommand<Unit, Unit> BrowseIrCommand { get; }
    public ReactiveCommand<Unit, Unit> RenderCommand { get; }
    public ReactiveCommand<Unit, Unit> ApplyCommand { get; }
    public ReactiveCommand<Unit, Unit> AddUserFilterCommand { get; }
    public ReactiveCommand<UserFilterRow, Unit> RemoveUserFilterCommand { get; }
    public ReactiveCommand<Unit, Unit> ResetGraphicCommand { get; }
    public ReactiveCommand<Unit, Unit> AddCurvePointCommand { get; }
    public ReactiveCommand<CurvePointRow, Unit> RemoveCurvePointCommand { get; }
    public ReactiveCommand<Unit, Unit> ImportCurveCommand { get; }
    public ReactiveCommand<Unit, Unit> ImportConfigCommand { get; }
    public ReactiveCommand<Unit, Unit> ClearCurveCommand { get; }

    public MeasureViewModel Host => _host;

    private void SetLayer(ref bool field, bool value, string layer)
    {
        if (field == value) return;
        this.RaiseAndSetIfChanged(ref field, value);
        if (_loading || _project is null) return;
        _project.SetLayerEnabled(layer, value);
        Edited();
    }

    /// <summary>Rebuild every row from the project (after load, auto-EQ or a band switch).</summary>
    private void Rebuild()
    {
        if (_project is null) return;
        _loading = true;
        try
        {
            AutoFilters.Clear();
            var auto = _project.Filters("auto");
            for (int i = 0; i < auto.Count; i++)
                AutoFilters.Add(new AutoFilterRow(i, auto[i], (k, on) => { _project?.SetAutoFilterEnabled(k, on); Edited(); }));
            AutoEnabled = _project.IsLayerEnabled("auto");

            BandSetIndex = Math.Max(0, Array.IndexOf(EqProject.BandSets, _project.Bands));
            Bands.Clear();
            var gains = _project.GraphicGains;
            var hz = _project.BandHz;
            for (int i = 0; i < hz.Length; i++)
                Bands.Add(new BandRow(i, hz[i], i < gains.Length ? gains[i] : 0, (k, db) => { _project?.SetGraphicGain(k, db); Edited(); }));
            GraphicEnabled = _project.IsLayerEnabled("graphic");

            UserFilters.Clear();
            foreach (var f in _project.Filters("user")) UserFilters.Add(new UserFilterRow(f, UserChanged));
            UserEnabled = _project.IsLayerEnabled("user");

            CurvePoints.Clear();
            var pts = _project.CurvePoints;
            CurveEditable = pts.Count <= MaxEditableCurvePoints;
            if (CurveEditable)
                foreach (var p in pts) CurvePoints.Add(new CurvePointRow(p, CurveChanged));
            CurveEnabled = _project.IsLayerEnabled("curve");
            UpdateCurveStatus();

            PreampAuto = _project.PreampDb is null;
            PreampFixedDb = _project.PreampDb ?? 0;
        }
        finally { _loading = false; }
        this.RaisePropertyChanged(nameof(ProjectStatus));
    }

    private void SaveProject()
    {
        if (_project is null) return;
        _project.Gui["last_saved"] = DateTime.Now.ToString("s", CultureInfo.InvariantCulture);
        _project.Save(ProjectPath);
    }

    /// <summary>An edit: save it now, re-render shortly (edits in a burst render once).</summary>
    private void Edited()
    {
        if (_loading || _project is null) return;
        RenderedConfig = null;
        try { SaveProject(); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { Status = $"Cannot save the project: {ex.Message}"; return; }
        if (AutoRenderDelay is not { } delay) { Status = "Edited; press Render to redraw."; return; }
        _debounce?.Cancel();
        var cts = _debounce = new CancellationTokenSource();
        _ = DebouncedRenderAsync(delay, cts.Token);
    }

    private async Task DebouncedRenderAsync(TimeSpan delay, CancellationToken ct)
    {
        try { await Task.Delay(delay, ct); }
        catch (OperationCanceledException) { return; }
        _host.Post(() => _ = RenderAsync());
    }
}
