using System.Globalization;
using System.Text.Json;

namespace EqualizerGUI.Models;

/// <summary>
/// A version-2 preset (shared/preset_schema.json): a list of PK / LSC / HSC
/// filters and a preamp, as <c>eq-curvegen layers --preset</c> writes it and
/// eq-daemon applies it (set_preamp + set_filters). Read-only here: CurveGen
/// writes it from the EQ project, so the daemon gets exactly the chain the
/// Equalizer APO config describes.
/// </summary>
public sealed record EnginePreset(string Name, double PreampDb, IReadOnlyList<EqFilter> Filters)
{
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
            foreach (var f in root.GetProperty("filters").EnumerateArray())
            {
                var type = f.GetProperty("type").GetString() ?? "";
                if (Array.IndexOf(EqFilter.Types, type) < 0) throw new InvalidDataException($"unknown filter type {type}");
                bool on = !f.TryGetProperty("enabled", out var e) || e.GetBoolean();
                list.Add(new EqFilter(type, f.GetProperty("fc").GetDouble(), f.GetProperty("q").GetDouble(),
                                      f.GetProperty("gain_db").GetDouble(), on));
            }
            return new EnginePreset(name, preamp, list);
        }
        catch (Exception ex) when (ex is JsonException or KeyNotFoundException or InvalidOperationException or FormatException)
        {
            throw new InvalidDataException($"malformed filter preset: {ex.Message}", ex);
        }
    }

    public static EnginePreset Load(string path) => Parse(File.ReadAllText(path));

    public string Describe() =>
        string.Format(CultureInfo.InvariantCulture, "preamp {0:+0.00;-0.00} dB, {1} filter(s), {2} active",
                      PreampDb, Filters.Count, Filters.Count(f => f.Enabled));
}
