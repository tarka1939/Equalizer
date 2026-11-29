using System.Globalization;
using System.Text.Json;

namespace EqualizerGUI.Models;

/// <summary>The preset's FIR stage: taps for set_fir, valid only at <see cref="SampleRate"/>.</summary>
public sealed record FirStage(int SampleRate, IReadOnlyList<double> Taps);

/// <summary>
/// A version-2 preset (shared/preset_schema.json): a list of engine biquads
/// (PK LSC HSC LP HP BP NO AP; a project's corner shelves and steep LP / HP
/// already expanded by CurveGen) and a preamp, and optionally a FIR (an EQ project's curve layer),
/// as <c>eq-curvegen layers --preset</c> writes it and eq-daemon applies it
/// (set_preamp + set_filters + set_fir / clear_fir). Read-only here: CurveGen
/// writes it from the EQ project, so the daemon gets exactly the chain the
/// Equalizer APO config describes. A per-speaker correction
/// (<c>eqapo --channels ... --preset</c>) also scopes filters to channels
/// (<see cref="FilterChannels"/>) and trims channels (<see cref="ChannelGainsDb"/>);
/// both go with set_filters, so they are never dropped on the way.
/// </summary>
public sealed record EnginePreset(string Name, double PreampDb, IReadOnlyList<EqFilter> Filters, FirStage? Fir = null)
{
    /// <summary>The daemon's FIR limit (EqState::kMaxFirTaps; curvegen.fir.MAX_FIR_TAPS).</summary>
    public const int MaxFirTaps = 65536;

    /// <summary>Per-channel gains a preset may carry (DSP::FilterBank::kMaxChannelGains).</summary>
    public const int MaxChannelGains = 8;

    /// <summary>Per filter (parallel to <see cref="Filters"/>): the 0-based channels it is limited to, or null for all.</summary>
    public IReadOnlyList<int[]?> FilterChannels { get; init; } = Array.Empty<int[]?>();

    /// <summary>Gain per channel in dB after the filters (index = channel); empty for none.</summary>
    public IReadOnlyList<double> ChannelGainsDb { get; init; } = Array.Empty<double>();

    /// <summary>True if any filter is limited to some channels or any channel has a gain.</summary>
    public bool IsPerChannel => FilterChannels.Any(c => c is not null) || ChannelGainsDb.Count > 0;

    public const int Version = 2;

    /// <summary>Parse and check a version-2 preset; throws InvalidDataException on anything else.</summary>
    public static EnginePreset Parse(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("version", out var v) ||
                v.ValueKind != JsonValueKind.Number || v.GetInt32() != Version)
                throw new InvalidDataException("not a version-2 (filter list) preset");
            var name = root.TryGetProperty("name", out var n) && n.ValueKind == JsonValueKind.String ? n.GetString()! : "";
            var preamp = root.GetProperty("preamp_db").GetDouble();
            var list = new List<EqFilter>();
            var scopes = new List<int[]?>();
            foreach (var f in root.GetProperty("filters").EnumerateArray())
            {
                var type = f.GetProperty("type").GetString() ?? "";
                if (Array.IndexOf(EqFilter.EngineTypes, type) < 0) throw new InvalidDataException($"unknown filter type {type}");
                bool on = !f.TryGetProperty("enabled", out var e) || e.GetBoolean();
                list.Add(new EqFilter(type, f.GetProperty("fc").GetDouble(), f.GetProperty("q").GetDouble(),
                                      f.GetProperty("gain_db").GetDouble(), on));
                int[]? chans = null;
                if (f.TryGetProperty("channels", out var ce))
                {
                    chans = ce.EnumerateArray().Select(x => x.GetInt32()).ToArray();
                    if (chans.Length == 0 || chans.Any(c => c is < 0 or > 31))
                        throw new InvalidDataException($"filter {list.Count}: channels must be 0-based indices 0..31");
                }
                scopes.Add(chans);
            }
            var gains = Array.Empty<double>();
            if (root.TryGetProperty("channel_gains_db", out var ge))
            {
                gains = ge.EnumerateArray().Select(x => x.GetDouble()).ToArray();
                if (gains.Length > MaxChannelGains || gains.Any(g => !double.IsFinite(g) || Math.Abs(g) > 60))
                    throw new InvalidDataException($"channel_gains_db must hold at most {MaxChannelGains} gains within +/-60 dB");
            }
            FirStage? fir = null;
            if (root.TryGetProperty("fir", out var fe) && fe.ValueKind == JsonValueKind.Object)
            {
                var taps = fe.GetProperty("taps").EnumerateArray().Select(x => x.GetDouble()).ToArray();
                if (taps.Length is 0 or > MaxFirTaps || taps.Any(x => !double.IsFinite(x)))
                    throw new InvalidDataException($"the FIR must have 1 to {MaxFirTaps} finite taps, got {taps.Length}");
                fir = new FirStage(fe.GetProperty("sample_rate").GetInt32(), taps);
            }
            return new EnginePreset(name, preamp, list, fir) { FilterChannels = scopes, ChannelGainsDb = gains };
        }
        catch (Exception ex) when (ex is JsonException or KeyNotFoundException or InvalidOperationException or FormatException)
        {
            throw new InvalidDataException($"malformed filter preset: {ex.Message}", ex);
        }
    }

    public static EnginePreset Load(string path) => Parse(File.ReadAllText(path));

    public string Describe() =>
        string.Format(CultureInfo.InvariantCulture, "preamp {0:+0.00;-0.00} dB, {1} filter(s), {2} active",
                      PreampDb, Filters.Count, Filters.Count(f => f.Enabled)) +
        (IsPerChannel ? ", per channel" : "") +
        (Fir is { } f ? string.Format(CultureInfo.InvariantCulture, ", curve as a {0}-tap FIR at {1} Hz",
                                      f.Taps.Count, f.SampleRate) : "");
}
