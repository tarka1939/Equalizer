using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace EqualizerGUI.Models;

/// <summary>
/// The JSON report every live-test tool writes with <c>--json</c>
/// (schema "eq-livetest-report/1", documented in CurveGen/tools/report.py --
/// keep the two in step). The GUI never parses a tool's human-readable text;
/// everything it shows -- plots, pass criteria, files -- comes from here.
/// </summary>
public sealed class LiveTestReport
{
    public const string SchemaId = "eq-livetest-report/1";

    [JsonPropertyName("schema")]   public string Schema { get; set; } = SchemaId;
    [JsonPropertyName("kind")]     public string Kind { get; set; } = "";
    [JsonPropertyName("title")]    public string Title { get; set; } = "";
    [JsonPropertyName("verdict")]  public string Verdict { get; set; } = "info";
    [JsonPropertyName("summary")]  public List<string> Summary { get; set; } = new();
    [JsonPropertyName("criteria")] public List<Criterion> Criteria { get; set; } = new();
    [JsonPropertyName("plots")]    public List<PlotSpec> Plots { get; set; } = new();
    [JsonPropertyName("files")]    public Dictionary<string, string?> Files { get; set; } = new();
    [JsonPropertyName("data")]     public JsonElement Data { get; set; }

    public bool IsPass  => Verdict == "pass";
    public bool IsFail  => Verdict == "fail";
    public bool IsError => Verdict == "error";

    private static readonly JsonSerializerOptions Options = new()
    {
        PropertyNameCaseInsensitive = true,
        NumberHandling = JsonNumberHandling.AllowReadingFromString,
    };

    public static LiveTestReport Parse(string json) =>
        JsonSerializer.Deserialize<LiveTestReport>(json, Options)
        ?? throw new JsonException("empty report");

    public static LiveTestReport Load(string path) => Parse(System.IO.File.ReadAllText(path));

    /// <summary>A report for a run that produced none: the tool never started,
    /// crashed before writing, or was cancelled.</summary>
    public static LiveTestReport Error(string kind, string title, IEnumerable<string> lines) => new()
    {
        Kind = kind, Title = title, Verdict = "error", Summary = lines.ToList(),
        Data = JsonDocument.Parse("{}").RootElement.Clone(),
    };

    /// <summary>A file the run wrote, by its key in "files", or null.</summary>
    public string? FilePath(string key) => Files.TryGetValue(key, out var v) ? v : null;

    /// <summary>data.&lt;path&gt; as a double, or null when absent / not a number.</summary>
    public double? DataNumber(params string[] path)
    {
        var e = DataAt(path);
        return e is { ValueKind: JsonValueKind.Number } n ? n.GetDouble() : null;
    }

    public JsonElement? DataAt(params string[] path)
    {
        if (Data.ValueKind != JsonValueKind.Object) return null;
        var cur = Data;
        foreach (var key in path)
        {
            if (cur.ValueKind != JsonValueKind.Object || !cur.TryGetProperty(key, out var next))
                return null;
            cur = next;
        }
        return cur;
    }
}

public sealed class Criterion
{
    [JsonPropertyName("id")]        public string Id { get; set; } = "";
    [JsonPropertyName("text")]      public string Text { get; set; } = "";
    [JsonPropertyName("value")]     public double? Value { get; set; }
    [JsonPropertyName("threshold")] public double? Threshold { get; set; }
    [JsonPropertyName("unit")]      public string Unit { get; set; } = "";
    /// <summary>null: shown, not judged.</summary>
    [JsonPropertyName("pass")]      public bool? Pass { get; set; }

    public string Badge => Pass switch { true => "PASS", false => "FAIL", _ => "info" };

    public string ValueText =>
        (Value is { } v ? $"{v:0.00} {Unit}" : "n/a")
        + (Threshold is { } t ? $"  (limit {t:0.00} {Unit})" : "");
}

public sealed class PlotSpec
{
    [JsonPropertyName("title")]   public string Title { get; set; } = "";
    [JsonPropertyName("x_label")] public string XLabel { get; set; } = "";
    [JsonPropertyName("y_label")] public string YLabel { get; set; } = "";
    [JsonPropertyName("log_x")]   public bool LogX { get; set; }
    [JsonPropertyName("y_min")]   public double? YMin { get; set; }
    [JsonPropertyName("y_max")]   public double? YMax { get; set; }
    [JsonPropertyName("series")]  public List<SeriesSpec> Series { get; set; } = new();
    [JsonPropertyName("hlines")]  public List<HLineSpec> HLines { get; set; } = new();
    /// <summary>Shaded x ranges: where the auto-EQ corrects nothing ("dead"), a notch it left alone ("notch").</summary>
    [JsonPropertyName("spans")]   public List<SpanSpec> Spans { get; set; } = new();
}

public sealed class SpanSpec
{
    [JsonPropertyName("x0")]    public double X0 { get; set; }
    [JsonPropertyName("x1")]    public double X1 { get; set; }
    [JsonPropertyName("label")] public string Label { get; set; } = "";
    /// <summary>dead | notch</summary>
    [JsonPropertyName("kind")]  public string Kind { get; set; } = "dead";
}

public sealed class SeriesSpec
{
    [JsonPropertyName("name")]  public string Name { get; set; } = "";
    [JsonPropertyName("x")]     public List<double?> X { get; set; } = new();
    [JsonPropertyName("y")]     public List<double?> Y { get; set; } = new();
    /// <summary>solid | dashed | dotted | markers</summary>
    [JsonPropertyName("style")] public string Style { get; set; } = "solid";
}

public sealed class HLineSpec
{
    [JsonPropertyName("y")]     public double Y { get; set; }
    [JsonPropertyName("label")] public string Label { get; set; } = "";
}

/// <summary>One WASAPI endpoint as livetest.py's "devices" step lists it.
/// <paramref name="PlayableChannels"/> is what an output really opens with
/// (0 = not known, or it would not open); the channel menu follows it.</summary>
public sealed record AudioDevice(string Name, string Kind, int Channels, int MixRate, int PlayableChannels = 0)
{
    public bool IsOutput => Kind == "output";
    /// <summary>Output channels to offer speaker positions for.</summary>
    public int SpeakerChannels => PlayableChannels > 0 ? PlayableChannels : Channels;
    public override string ToString() =>
        MixRate <= 0 ? $"{Name}  (remembered; press Refresh devices)"
        : IsOutput && PlayableChannels > 0 && PlayableChannels != Channels
            ? $"{Name}  ({MixRate} Hz, {Channels} ch, opens as {PlayableChannels})"
            : $"{Name}  ({MixRate} Hz, {Channels} ch)";

    public static List<AudioDevice> FromReport(LiveTestReport report)
    {
        var list = new List<AudioDevice>();
        if (report.DataAt("devices") is not { ValueKind: JsonValueKind.Array } arr) return list;
        foreach (var d in arr.EnumerateArray())
        {
            string S(string k) => d.TryGetProperty(k, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString()! : "";
            int I(string k) => d.TryGetProperty(k, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : 0;
            list.Add(new AudioDevice(S("name"), S("kind"), I("channels"), I("mix_rate"), I("playable_channels")));
        }
        return list;
    }
}
