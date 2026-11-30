using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;

namespace EqualizerGUI.Services;

/// <summary>
/// Thin JSON-line IPC client for the eq-daemon.
/// - Linux/Mac: Unix domain socket at /tmp/eq-daemon.sock
/// - Windows:   Named pipe \\.\pipe\eq-daemon  (future)
///
/// The protocol is strictly request/response over a single connection, so
/// every exchange is serialised through <see cref="_ioGate"/>. Without it,
/// MainViewModel's three independent Rx subscriptions (bands, preamp,
/// enabled) could each be inside a write/ReadLine pair on the same stream at
/// the same time: their requests interleave on the wire and each caller reads
/// whichever reply happens to arrive first. Moving a slider while toggling
/// the enable switch was enough to trigger it.
/// </summary>
public sealed class IpcClient : IDaemonClient
{
    /// <summary>False on Windows: the daemon's named pipe is not implemented (ARCHITECTURE.md §7.2).</summary>
    public bool IsSupported => !RuntimeInformation.IsOSPlatform(OSPlatform.Windows);

    private const string UnixSocketPath = "/tmp/eq-daemon.sock";
    private const string WindowsPipeName = @"\\.\pipe\eq-daemon";

    private Socket?        _socket;
    private NetworkStream? _stream;
    private StreamReader?  _reader;

    private readonly SemaphoreSlim _ioGate = new(1, 1);

    public bool IsConnected => _socket?.Connected ?? false;

    // ── Connect / Disconnect ──────────────────────────────────────────────────

    public async Task<bool> ConnectAsync(CancellationToken ct = default)
    {
        await _ioGate.WaitAsync(ct);
        try
        {
            if (RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
            {
                // TODO: implement Named Pipe client for Windows.
                return false;
            }

            // Release any previous connection first. Reconnecting used to
            // overwrite these three fields and leak the old socket, stream
            // and reader (and the underlying file descriptor with them).
            CloseConnection();

            var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            try
            {
                var endPoint = new UnixDomainSocketEndPoint(UnixSocketPath);
                await socket.ConnectAsync(endPoint, ct);
            }
            catch
            {
                socket.Dispose();
                throw;
            }

            _socket = socket;
            _stream = new NetworkStream(_socket, ownsSocket: false);
            _reader = new StreamReader(_stream, Encoding.UTF8);
            return true;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"[IPC] Connect failed: {ex.Message}");
            return false;
        }
        finally
        {
            _ioGate.Release();
        }
    }

    private void CloseConnection()
    {
        _reader?.Dispose();
        _stream?.Dispose();
        _socket?.Dispose();
        _reader = null;
        _stream = null;
        _socket = null;
    }

    public void Dispose()
    {
        CloseConnection();
        _ioGate.Dispose();
    }

    // ── Commands ──────────────────────────────────────────────────────────────

    /// <summary>Push 10 band gains (dB) to the daemon.</summary>
    public Task<bool> SetBandsAsync(IEnumerable<double> gainsDb, CancellationToken ct = default)
    {
        var cmd = new { cmd = "set_bands", gains_db = gainsDb.ToArray() };
        return SendCommandAsync(cmd, ct);
    }

    /// <summary>
    /// Replace the daemon's curve with a list of up to <see cref="MaxFilters"/>
    /// engine biquads, PK LSC HSC LP HP BP NO AP (set_filters; DSP::FilterBank). Each has its own
    /// Fc, Q and gain; a disabled one is kept but not applied. The daemon
    /// rejects the whole list if any filter is out of range.
    /// </summary>
    public Task<bool> SetFiltersAsync(IEnumerable<Models.EqFilter> filters, CancellationToken ct = default)
        => SetFiltersAsync(filters.ToList(), null, null, ct);

    /// <summary>
    /// set_filters with per-channel scoping: <paramref name="channels"/>[i] limits filter i to
    /// those 0-based channels (null: all), <paramref name="channelGainsDb"/> is a gain per channel
    /// after the filters (Equalizer APO's Preamp under Channel:). Either may be null.
    /// </summary>
    public Task<bool> SetFiltersAsync(IReadOnlyList<Models.EqFilter> filters, IReadOnlyList<int[]?>? channels,
                                      IReadOnlyList<double>? channelGainsDb, CancellationToken ct = default)
    {
        var list = new List<Dictionary<string, object>>();
        for (int i = 0; i < filters.Count; i++)
        {
            var f = filters[i];
            var o = new Dictionary<string, object>
            {
                ["type"] = f.Type, ["fc"] = f.Fc, ["q"] = f.Q, ["gain_db"] = f.GainDb, ["enabled"] = f.Enabled,
            };
            if (channels is not null && i < channels.Count && channels[i] is { } c) o["channels"] = c;
            list.Add(o);
        }
        var cmd = new Dictionary<string, object> { ["cmd"] = "set_filters", ["filters"] = list };
        if (channelGainsDb is { Count: > 0 }) cmd["channel_gains_db"] = channelGainsDb.ToArray();
        return SendCommandAsync(cmd, ct);
    }

    /// <summary>The daemon's filter limit (eq::kMaxFilters, DSP::FilterBank::kMaxFilters).</summary>
    public const int MaxFilters = 128;

    /// <summary>Install FIR taps (set_fir; at most EnginePreset.MaxFirTaps). Runs before the filters.</summary>
    public Task<bool> SetFirAsync(IReadOnlyList<double> taps, CancellationToken ct = default)
    {
        var cmd = new { cmd = "set_fir", taps = taps.ToArray() };
        return SendCommandAsync(cmd, ct);
    }

    /// <summary>Switch the FIR stage off (clear_fir).</summary>
    public Task<bool> ClearFirAsync(CancellationToken ct = default) => SendCommandAsync(new { cmd = "clear_fir" }, ct);

    /// <summary>Set global preamp.</summary>
    public Task<bool> SetPreampAsync(double gainDb, CancellationToken ct = default)
    {
        var cmd = new { cmd = "set_preamp", gain_db = gainDb };
        return SendCommandAsync(cmd, ct);
    }

    /// <summary>Enable or bypass the equalizer.</summary>
    public Task<bool> SetEnabledAsync(bool enabled, CancellationToken ct = default)
    {
        var cmd = new { cmd = "set_enabled", enabled };
        return SendCommandAsync(cmd, ct);
    }

    /// <summary>Request full daemon state.</summary>
    public async Task<DaemonState?> GetStateAsync(CancellationToken ct = default)
    {
        var resp = await ExchangeAsync(new { cmd = "get_state" }, ct);
        if (resp is null) return null;
        try { return JsonSerializer.Deserialize<DaemonState>(resp); }
        catch { return null; }
    }

    // ── Helpers ───────────────────────────────────────────────────────────────

    /// <summary>
    /// Write one command line and read exactly one response line, holding the
    /// I/O gate for the whole round trip so concurrent callers can't
    /// interleave on the shared stream. Returns null on any failure.
    /// </summary>
    private async Task<string?> ExchangeAsync<T>(T command, CancellationToken ct)
    {
        if (!IsConnected) return null;

        await _ioGate.WaitAsync(ct);
        try
        {
            // Re-check inside the gate: another caller may have hit an error
            // and torn the connection down while we were queued.
            if (_stream is null || _reader is null) return null;

            var line  = JsonSerializer.Serialize(command) + "\n";
            var bytes = Encoding.UTF8.GetBytes(line);
            await _stream.WriteAsync(bytes, ct);
            await _stream.FlushAsync(ct);

            return await _reader.ReadLineAsync(ct);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"[IPC] Command failed: {ex.Message}");
            return null;
        }
        finally
        {
            _ioGate.Release();
        }
    }

    private async Task<bool> SendCommandAsync<T>(T command, CancellationToken ct)
    {
        var resp = await ExchangeAsync(command, ct);
        if (resp is null) return false;
        try
        {
            using var doc = JsonDocument.Parse(resp);
            return doc.RootElement.TryGetProperty("ok", out var ok) && ok.GetBoolean();
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"[IPC] Malformed response: {ex.Message}");
            return false;
        }
    }
}

/// <summary>Deserialisation target for the daemon's get_state response.</summary>
public sealed class DaemonState
{
    [System.Text.Json.Serialization.JsonPropertyName("gains_db")]    public double[] GainsDb    { get; set; } = Array.Empty<double>();
    [System.Text.Json.Serialization.JsonPropertyName("preamp_db")]   public double   PreampDb   { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("enabled")]     public bool     Enabled    { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("sample_rate")] public double   SampleRate { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("channels")]    public int      Channels   { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("fir_length")]  public int      FirLength  { get; set; }
    /// <summary>"bands" (set_bands, 10 bands) or "filters" (set_filters); empty from an older daemon.</summary>
    [System.Text.Json.Serialization.JsonPropertyName("curve")]       public string   Curve      { get; set; } = "";
    [System.Text.Json.Serialization.JsonPropertyName("filters")]     public DaemonFilter[] Filters { get; set; } = Array.Empty<DaemonFilter>();
    /// <summary>The filter list's per-channel gains; empty for none or from an older daemon.</summary>
    [System.Text.Json.Serialization.JsonPropertyName("channel_gains_db")] public double[] ChannelGainsDb { get; set; } = Array.Empty<double>();
}

/// <summary>One filter of get_state's "filters" list.</summary>
public sealed class DaemonFilter
{
    [System.Text.Json.Serialization.JsonPropertyName("type")]    public string Type    { get; set; } = "";
    [System.Text.Json.Serialization.JsonPropertyName("fc")]      public double Fc      { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("q")]       public double Q       { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("gain_db")] public double GainDb  { get; set; }
    [System.Text.Json.Serialization.JsonPropertyName("enabled")] public bool   Enabled { get; set; }
    /// <summary>The 0-based channels it is limited to; null for every channel.</summary>
    [System.Text.Json.Serialization.JsonPropertyName("channels")] public int[]? Channels { get; set; }
}

/// <summary>
/// What the GUI needs from eq-daemon. <see cref="IpcClient"/> is the real one;
/// GUI.Tests uses a fake, so no test ever opens a socket.
/// </summary>
public interface IDaemonClient : IDisposable
{
    /// <summary>False where there is no transport to the daemon (Windows, for now).</summary>
    bool IsSupported { get; }
    Task<bool> ConnectAsync(CancellationToken ct = default);
    Task<bool> SetPreampAsync(double gainDb, CancellationToken ct = default);
    Task<bool> SetFiltersAsync(IEnumerable<Models.EqFilter> filters, CancellationToken ct = default);
    Task<bool> SetFiltersAsync(IReadOnlyList<Models.EqFilter> filters, IReadOnlyList<int[]?>? channels,
                               IReadOnlyList<double>? channelGainsDb, CancellationToken ct = default);
    Task<bool> SetFirAsync(IReadOnlyList<double> taps, CancellationToken ct = default);
    Task<bool> ClearFirAsync(CancellationToken ct = default);
    Task<DaemonState?> GetStateAsync(CancellationToken ct = default);
}
