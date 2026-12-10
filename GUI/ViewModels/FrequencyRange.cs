using System;
using System.Globalization;
using System.Reactive;
using ReactiveUI;

namespace EqualizerGUI.ViewModels;

/// <summary>
/// The range the auto-EQ corrects (eq-curvegen autoeq / eqapo --correct-range):
/// the rest stays at 0 dB. Shown as two sliders in log10(Hz), so a drag covers
/// the octaves evenly; the two ends stay at least an octave apart.
///
/// The default, 20-300 Hz, is below the room's transition region, where a
/// one-microphone measurement can be equalised (Toole, Sound Reproduction,
/// 3rd ed. 12.2.3: 200-400 Hz in domestic rooms; 13.2.3: about 300-400 Hz).
/// Above it a single point mixes the speaker with reflections that change
/// with every step. Used by the EQ tab and the Measure &amp; Test tab.
/// </summary>
public sealed class FrequencyRange : ReactiveObject
{
    public const double DefaultLoHz = 20, DefaultHiHz = 300;
    public const double MinHz = 20, MaxHz = 20000;

    public FrequencyRange()
    {
        ResetCommand = ReactiveCommand.Create(Reset);
        WholeCommand = ReactiveCommand.Create(Whole);
    }

    public double Log10Min => Math.Log10(MinHz);
    public double Log10Max => Math.Log10(MaxHz);

    private double _loHz = DefaultLoHz, _hiHz = DefaultHiHz;
    public double LoHz
    {
        get => _loHz;
        set
        {
            var v = double.IsFinite(value) ? Math.Clamp(Math.Round(value), MinHz, _hiHz / 2) : DefaultLoHz;
            if (v == _loHz) return;
            this.RaiseAndSetIfChanged(ref _loHz, v);
            this.RaisePropertyChanged(nameof(LoLog));
            this.RaisePropertyChanged(nameof(Text));
            this.RaisePropertyChanged(nameof(IsWhole));
        }
    }
    public double HiHz
    {
        get => _hiHz;
        set
        {
            var v = double.IsFinite(value) ? Math.Clamp(Math.Round(value), _loHz * 2, MaxHz) : DefaultHiHz;
            if (v == _hiHz) return;
            this.RaiseAndSetIfChanged(ref _hiHz, v);
            this.RaisePropertyChanged(nameof(HiLog));
            this.RaisePropertyChanged(nameof(Text));
            this.RaisePropertyChanged(nameof(IsWhole));
        }
    }
    public double LoLog { get => Math.Log10(_loHz); set => LoHz = Math.Pow(10, value); }
    public double HiLog { get => Math.Log10(_hiHz); set => HiHz = Math.Pow(10, value); }
    public bool IsWhole => _loHz <= MinHz && _hiHz >= MaxHz;
    public string Text => $"{Hz(_loHz)} - {Hz(_hiHz)}";

    /// <summary>The --correct-range pair to send; the tools treat 20 Hz-20 kHz like no limit.</summary>
    public (double Lo, double Hi) Value => (_loHz, _hiHz);

    public ReactiveCommand<Unit, Unit> ResetCommand { get; }
    public ReactiveCommand<Unit, Unit> WholeCommand { get; }

    public void Reset() { HiHz = MaxHz; LoHz = DefaultLoHz; HiHz = DefaultHiHz; }
    public void Whole() { LoHz = MinHz; HiHz = MaxHz; }

    private static string Hz(double v) => v >= 1000
        ? (v / 1000).ToString(v >= 10000 ? "0.#" : "0.##", CultureInfo.InvariantCulture) + " kHz"
        : v.ToString("0", CultureInfo.InvariantCulture) + " Hz";
}
