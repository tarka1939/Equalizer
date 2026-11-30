using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace EqualizerGUI.Models;

/// <summary>
/// One filter of an EQ project layer (CurveGen/curvegen/layers.py FILTER;
/// the types are curvegen/filters.py's).
///
/// <see cref="EngineTypes"/> are single biquads, Equalizer APO's: what a
/// version-2 preset and the daemon's set_filters carry. A project filter may
/// also be a corner shelf, LS / HS, with a slope in dB/oct (Equalizer APO's
/// "LS 12dB"), and an LP / HP may be 24, 36 or 48 dB/oct (Butterworth);
/// CurveGen expands those into engine biquads. <see cref="SlopeDb"/> is null
/// for every other type.
/// </summary>
public sealed record EqFilter(string Type, double Fc, double Q, double GainDb, bool Enabled = true, double? SlopeDb = null)
{
    /// <summary>Project types; the first three keep their old indices (the GUI's combo box).</summary>
    public static readonly string[] Types = { "PK", "LSC", "HSC", "LS", "HS", "LP", "HP", "BP", "NO", "AP" };
    /// <summary>DSP::FilterType / the daemon's FilterKind, in that order.</summary>
    public static readonly string[] EngineTypes = { "PK", "LSC", "HSC", "LP", "HP", "BP", "NO", "AP" };
    /// <summary>filters.PASS_SLOPES: an LP / HP's slopes.</summary>
    public static readonly double[] PassSlopes = { 12, 24, 36, 48 };
    public const double MaxShelfSlopeDb = 12.0;

    public static bool HasSlope(string type) => type is "LS" or "HS" or "LP" or "HP";
    public static bool UsesGain(string type) => type is "PK" or "LSC" or "HSC" or "LS" or "HS";

    public string Display => $"{Type,-3} {Fc,8:0.0} Hz  Q {Q,5:0.00}  {GainDb,6:+0.00;-0.00} dB" +
                             (SlopeDb is { } s ? $"  {s:0.#} dB/oct" : "");
}

/// <summary>One point of the curve layer (CurveGen/curvegen/fir.py): a gain at a frequency.</summary>
public sealed record CurvePoint(double Hz, double Db);

/// <summary>
/// An EQ project file (<c>"format": "curvegen-eq-project"</c>, version 1), as
/// CurveGen's layers.py reads and writes it.
///
/// The JSON tree itself is the state: this class only reads and replaces the
/// parts the GUI edits, so keys it does not know about (newer CurveGen fields,
/// the stored measurement) survive a save untouched. GUI-only state goes
/// under <c>"gui"</c>, which layers.py keeps but never reads.
///
/// Python stays the authority: <c>eq-curvegen layers</c> validates the file,
/// switches band sets, computes the preamp and renders the config and plots.
/// The limits enforced here only keep the GUI from writing a file it rejects.
/// </summary>
public sealed class EqProject
{
    public const string Format = "curvegen-eq-project";
    public const int Version = 1;
    public const double GraphicLimitDb = 12.0;
    public const double FilterLimitDb = 30.0;
    /// <summary>fir.CURVE_LIMIT_DB and fir.MAX_CURVE_POINTS.</summary>
    public const double CurveLimitDb = 30.0;
    public const int MaxCurvePoints = 2000;
    public static readonly int[] BandSets = { 10, 15, 31 };

    /// <summary>ISO 266 nominal centres, as layers.ISO_BANDS (for labels only).</summary>
    public static readonly IReadOnlyDictionary<int, double[]> IsoBands = new Dictionary<int, double[]>
    {
        [10] = new[] { 31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000 },
        [15] = new[] { 25.0, 40, 63, 100, 160, 250, 400, 630, 1000, 1600, 2500, 4000, 6300, 10000, 16000 },
        [31] = new[] { 20.0, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
                       1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000, 20000 },
    };

    public JsonObject Root { get; }

    private EqProject(JsonObject root) => Root = root;

    public static EqProject New(int sampleRate = 48000, int bands = 31)
    {
        if (!BandSets.Contains(bands)) throw new ArgumentException($"graphic bands must be 10, 15 or 31, got {bands}");
        var root = new JsonObject
        {
            ["format"] = Format, ["version"] = Version, ["sample_rate"] = sampleRate, ["preamp_db"] = "auto",
            ["auto"] = new JsonObject { ["enabled"] = true, ["settings"] = new JsonObject(), ["filters"] = new JsonArray() },
            ["graphic"] = new JsonObject
            {
                ["enabled"] = true, ["bands"] = bands,
                ["gains_db"] = new JsonArray(Enumerable.Repeat(0.0, bands).Select(v => (JsonNode?)v).ToArray()),
            },
            ["user"] = new JsonObject { ["enabled"] = true, ["filters"] = new JsonArray() },
            ["curve"] = new JsonObject { ["enabled"] = true, ["name"] = "", ["points"] = new JsonArray() },
        };
        return new EqProject(root);
    }

    public static EqProject Parse(string json)
    {
        var node = JsonNode.Parse(json) as JsonObject
                   ?? throw new InvalidDataException("An EQ project must be a JSON object.");
        if ((string?)node["format"] != Format)
            throw new InvalidDataException($"Not an EQ project (format '{node["format"]}', expected '{Format}').");
        var p = new EqProject(node);
        p.Normalise();
        return p;
    }

    public static EqProject Load(string path) => Parse(File.ReadAllText(path));

    public void Save(string path)
    {
        var dir = Path.GetDirectoryName(path);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        // Default escaping keeps the file ASCII, which is what layers.py writes too.
        var text = Root.ToJsonString(new JsonSerializerOptions { WriteIndented = true });
        File.WriteAllText(path, text + "\n", new UTF8Encoding(false));
    }

    /// <summary>Fill the optional parts the GUI edits, the way layers.validate does.</summary>
    private void Normalise()
    {
        Root["preamp_db"] ??= "auto";
        foreach (var name in new[] { "auto", "user" })
        {
            var layer = Layer(name);
            layer["enabled"] ??= true;
            if (layer["filters"] is not JsonArray) layer["filters"] = new JsonArray();
        }
        var g = Layer("graphic");
        g["enabled"] ??= true;
        int n = (int)Num(g["bands"], 31);
        if (!BandSets.Contains(n)) throw new InvalidDataException($"graphic bands must be 10, 15 or 31, got {n}");
        g["bands"] = n;
        if (g["gains_db"] is not JsonArray arr || arr.Count != n)
            g["gains_db"] = new JsonArray(Enumerable.Repeat(0.0, n).Select(v => (JsonNode?)v).ToArray());
        var c = Layer("curve");
        c["enabled"] ??= true;
        c["name"] ??= "";
        if (c["points"] is not JsonArray) c["points"] = new JsonArray();
    }

    private JsonObject Layer(string name)
    {
        if (Root[name] is JsonObject o) return o;
        var created = new JsonObject();
        Root[name] = created;
        return created;
    }

    /// <summary>A number, whether parsed from text or set in memory as an int
    /// (an in-memory JsonValue&lt;int&gt; does not convert to double by itself).</summary>
    private static double Num(JsonNode? n, double fallback = 0)
    {
        if (n is not JsonValue v) return fallback;
        if (v.TryGetValue(out double d)) return double.IsFinite(d) ? d : fallback;
        if (v.TryGetValue(out int i)) return i;
        if (v.TryGetValue(out long l)) return l;
        return fallback;
    }

    private static bool Flag(JsonNode? n) => n is not JsonValue v || !v.TryGetValue(out bool b) || b;

    // ── Project-wide ────────────────────────────────────────────────────────

    public int SampleRate => (int)Num(Root["sample_rate"], 48000);

    /// <summary>null = "auto" (minus the combined chain's largest boost).</summary>
    public double? PreampDb
    {
        get => Root["preamp_db"] is JsonValue v && v.TryGetValue(out double d) ? d : null;
        set => Root["preamp_db"] = value is { } d ? JsonValue.Create(Math.Round(Math.Clamp(d, -30, 6), 2)) : "auto";
    }

    public bool HasMeasurement => Root["measurement"] is JsonObject;

    public string MeasurementSource => Root["measurement"] is JsonObject m ? (string?)m["ir"] ?? "" : "";

    /// <summary>The GUI's own state (layers.py keeps it, never reads it).</summary>
    public JsonObject Gui
    {
        get
        {
            if (Root["gui"] is JsonObject o) return o;
            var created = new JsonObject();
            Root["gui"] = created;
            return created;
        }
    }

    // ── Layers ──────────────────────────────────────────────────────────────

    public bool IsLayerEnabled(string layer) => Flag(Layer(layer)["enabled"]);

    public void SetLayerEnabled(string layer, bool on) => Layer(layer)["enabled"] = on;

    public List<EqFilter> Filters(string layer)
    {
        var list = new List<EqFilter>();
        if (Layer(layer)["filters"] is not JsonArray arr) return list;
        foreach (var f in arr.OfType<JsonObject>())
            list.Add(new EqFilter(((string?)f["type"] ?? "PK").ToUpperInvariant(), Num(f["fc"], 1000),
                                  Num(f["q"], 1), Num(f["gain_db"]), Flag(f["enabled"]),
                                  f["slope_db"] is JsonValue ? Num(f["slope_db"], 12) : null));
        return list;
    }

    /// <summary>Switch one auto-EQ filter on or off; the fitted values are never edited here.</summary>
    public void SetAutoFilterEnabled(int index, bool on)
    {
        if (Layer("auto")["filters"] is JsonArray arr && index >= 0 && index < arr.Count && arr[index] is JsonObject f)
            f["enabled"] = on;
    }

    /// <summary>Replace the user layer's filters, each clamped to what layers.py accepts.</summary>
    public void SetUserFilters(IEnumerable<EqFilter> filters)
    {
        var arr = new JsonArray();
        foreach (var f in filters.Select(Clamp))
        {
            var o = new JsonObject
            {
                ["type"] = f.Type, ["fc"] = f.Fc, ["q"] = f.Q, ["gain_db"] = f.GainDb, ["enabled"] = f.Enabled,
            };
            if (f.SlopeDb is { } s) o["slope_db"] = s;
            arr.Add(o);
        }
        Layer("user")["filters"] = arr;
    }

    public EqFilter Clamp(EqFilter f)
    {
        var type = EqFilter.Types.Contains(f.Type) ? f.Type : "PK";
        double nyq = SampleRate / 2.0;
        return f with
        {
            Type = type,
            Fc = Math.Round(Math.Clamp(Finite(f.Fc, 1000), 10, nyq * 0.95), 2),
            Q = Math.Round(Math.Clamp(Finite(f.Q, 1), 0.1, 30), 3),
            GainDb = Math.Round(Math.Clamp(Finite(f.GainDb, 0), -FilterLimitDb, FilterLimitDb), 2),
            SlopeDb = ClampSlope(type, f.SlopeDb),
        };
    }

    /// <summary>A slope layers.py accepts: LP / HP to the nearest of 12/24/36/48, LS / HS within 1..12; none for the rest.</summary>
    public static double? ClampSlope(string type, double? slope)
    {
        if (!EqFilter.HasSlope(type)) return null;
        double s = Finite(slope ?? 12, 12);
        if (type is "LP" or "HP")
            return EqFilter.PassSlopes.OrderBy(p => Math.Abs(p - s)).First();
        return Math.Round(Math.Clamp(s, 1, EqFilter.MaxShelfSlopeDb), 1);
    }

    private static double Finite(double v, double fallback) => double.IsFinite(v) ? v : fallback;

    public int Bands => (int)Num(Layer("graphic")["bands"], 31);

    public double[] BandHz => IsoBands[Bands];

    public double[] GraphicGains =>
        (Layer("graphic")["gains_db"] as JsonArray)?.Select(n => Num(n)).ToArray() ?? new double[Bands];

    public void SetGraphicGain(int index, double db)
    {
        if (Layer("graphic")["gains_db"] is JsonArray arr && index >= 0 && index < arr.Count)
            arr[index] = Math.Round(Math.Clamp(Finite(db, 0), -GraphicLimitDb, GraphicLimitDb), 1);
    }

    public void ResetGraphic()
    {
        for (int i = 0; i < Bands; i++) SetGraphicGain(i, 0);
    }

    // ── Layer 4: curve ──────────────────────────────────────────────────────

    public string CurveName => Layer("curve")["name"] is JsonValue v && v.TryGetValue(out string? s) ? s ?? "" : "";

    /// <summary>The curve's [hz, db] points as stored (layers.py has already checked them).</summary>
    public List<CurvePoint> CurvePoints =>
        (Layer("curve")["points"] as JsonArray)?.OfType<JsonArray>().Where(p => p.Count == 2)
            .Select(p => new CurvePoint(Num(p[0]), Num(p[1]))).ToList() ?? new List<CurvePoint>();

    /// <summary>
    /// Replace the curve's points: clamped to what layers.py accepts (Hz &gt; 0,
    /// +/-30 dB), sorted, a repeated frequency dropped, at most MaxCurvePoints.
    /// </summary>
    public void SetCurvePoints(IEnumerable<CurvePoint> points, string? name = null)
    {
        var arr = new JsonArray();
        double last = 0;
        foreach (var p in points.Select(p => new CurvePoint(Math.Round(Math.Clamp(Finite(p.Hz, 1000), 1, 100000), 2),
                                                            Math.Round(Math.Clamp(Finite(p.Db, 0), -CurveLimitDb, CurveLimitDb), 2)))
                                .OrderBy(p => p.Hz))
        {
            if (p.Hz <= last) continue;
            if (arr.Count == MaxCurvePoints) break;
            arr.Add(new JsonArray(p.Hz, p.Db));
            last = p.Hz;
        }
        var c = Layer("curve");
        c["points"] = arr;
        if (name is not null) c["name"] = name;
    }

    public static string FormatHz(double hz) =>
        hz >= 1000 ? (hz / 1000).ToString(hz % 1000 == 0 ? "0" : "0.##", CultureInfo.InvariantCulture) + "k"
                   : hz.ToString("0.#", CultureInfo.InvariantCulture);
}
