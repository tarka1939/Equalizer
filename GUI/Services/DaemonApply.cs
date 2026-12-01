using System;
using System.Threading;
using System.Threading.Tasks;
using EqualizerGUI.Models;

namespace EqualizerGUI.Services;

/// <summary>
/// Sends a version-2 preset to eq-daemon: set_preamp, set_filters (with its
/// channel scoping and gains), set_fir or clear_fir, then reads get_state
/// back to check the daemon holds that chain. A FIR is only right at the
/// rate it was designed for, so with one the daemon's rate is checked first
/// and nothing is sent on a mismatch. Shared by the EQ tab's "Apply to
/// eq-daemon" and the Measure &amp; Test tab's daemon engine.
/// </summary>
public static class DaemonApply
{
    /// <returns>(true, what now runs) or (false, why not / what state it was left in).</returns>
    public static async Task<(bool Ok, string Status)> SendAsync(IDaemonClient daemon, EnginePreset preset,
                                                                 CancellationToken ct)
    {
        if (preset.Filters.Count > IpcClient.MaxFilters)
            return (false, $"{preset.Filters.Count} filters: eq-daemon takes at most {IpcClient.MaxFilters}.");
        if (preset.Fir is { } fir)
        {
            var before = await daemon.GetStateAsync(ct);
            if (before is null) return (false, "eq-daemon did not answer get_state; nothing sent.");
            if ((int)Math.Round(before.SampleRate) != fir.SampleRate)
                return (false, $"eq-daemon runs at {before.SampleRate:0} Hz; the curve's FIR is designed for " +
                               $"{fir.SampleRate} Hz. Nothing sent. Make the EQ project's sample rate match the " +
                               "daemon's (Auto-EQ on a measurement at that rate sets it).");
        }
        if (!await daemon.SetPreampAsync(preset.PreampDb, ct))
            return (false, "eq-daemon refused the preamp; nothing changed.");
        if (!await daemon.SetFiltersAsync(preset.Filters, preset.FilterChannels, preset.ChannelGainsDb, ct))
            return (false, $"eq-daemon refused the filter list (its curve is unchanged, its preamp is now " +
                           $"{preset.PreampDb:+0.00;-0.00} dB).");
        bool firOk = preset.Fir is { } t ? await daemon.SetFirAsync(t.Taps, t.SampleRate, ct) : await daemon.ClearFirAsync(ct);
        if (!firOk)
            return (false, $"eq-daemon refused {(preset.Fir is null ? "clear_fir" : "the curve's FIR")}; " +
                           "its preamp and filters are the new ones, its FIR stage is unchanged.");
        var state = await daemon.GetStateAsync(ct);
        int taps = preset.Fir?.Taps.Count ?? 0;
        if (state is { Curve: "filters" } && state.Filters.Length == preset.Filters.Count && state.FirLength == taps)
            return (true, $"eq-daemon now runs {preset.Describe()}.");
        return (false, "Sent, but eq-daemon's get_state does not show that chain" +
                       (state is null ? " (no reply)."
                                      : $" (curve '{state.Curve}', {state.Filters.Length} filters, FIR {state.FirLength} taps)."));
    }
}
