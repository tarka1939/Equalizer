using EqualizerGUI.Models;
using EqualizerGUI.Services;
using EqualizerGUI.ViewModels;
using Xunit;

namespace EqualizerGUI.Tests;

/// <summary>
/// The Measure &amp; Test tab with this repo's Windows APO as the engine under
/// test: its apo_preset.json is saved aside and made flat for the session,
/// takes each curve, and comes back at the end; Equalizer APO is bypassed for
/// the session too (the installer leaves it in the device's other slots). The
/// preset and Equalizer APO's folder are both in a TempDir; nothing plays.
/// </summary>
public sealed class WinApoEngineTests : IDisposable
{
    private readonly TempDir _tmp = new();
    private readonly FakeDialogs _dialogs = new() { Answer = true };
    private readonly FakeRunner _runner = new();
    private readonly AudioDevice _dac = new("Speakers (MAYA44 USB)", "output", 4, 48000);
    private readonly AudioDevice _mic = new("Line (MAYA44 USB)", "input", 4, 48000);
    private string SettingsPath => Path.Combine(_tmp.Path, "settings.json");
    private string ApoDir => Path.Combine(_tmp.Path, "apo");
    private string PresetPath => Path.Combine(_tmp.Path, "programdata", "apo_preset.json");
    private const string UserPreset = "{\"version\":2,\"name\":\"mine\",\"preamp_db\":-2.0,\"filters\":[]}";

    public void Dispose() => _tmp.Dispose();

    private MeasureViewModel Vm(bool withPreset = true)
    {
        Directory.CreateDirectory(ApoDir);
        File.WriteAllText(Path.Combine(ApoDir, "config.txt"), "Preamp: -1 dB\n");
        Directory.CreateDirectory(Path.GetDirectoryName(PresetPath)!);
        if (withPreset) File.WriteAllText(PresetPath, UserPreset);
        new LiveTestSettings
        {
            ResultsRoot = _tmp.Sub("results"), EqApoConfigDir = ApoDir, PythonPath = "python", CurveGenDir = _tmp.Path,
            Engine = "winapo", ApoPresetPath = PresetPath,
        }.Save(SettingsPath);
        var vm = new MeasureViewModel(_dialogs, _runner, a => a(), SettingsPath)
        {
            ReloadDelay = TimeSpan.Zero, WinApoReloadDelay = TimeSpan.Zero, ApoRegistered = () => true,
        };
        vm.OutputDevices.Add(_dac);
        vm.InputDevices.Add(_mic);
        vm.SelectedOutput = _dac;
        vm.SelectedLoopback = _dac;
        vm.SelectedInput = _mic;
        return vm;
    }

    private string Preset => File.ReadAllText(PresetPath);

    [Fact]
    public void TheWindowsApoIsAnEngineChoice_AndIsRemembered()
    {
        var vm = Vm();
        Assert.Equal(3, vm.EngineOptions.Count);
        Assert.True(vm.IsWinApoEngine);
        Assert.False(vm.IsDaemonEngine);
        Assert.Contains("No test session", vm.SessionStatus);
    }

    [Fact]
    public async Task StartSession_SavesThePreset_MakesItFlat_AndBypassesEqualizerApo_ThenEndPutsBothBack()
    {
        var vm = Vm();
        await vm.StartSessionAsync();
        Assert.Contains(_dialogs.Asked, a => a.Title == "Start Windows APO test session" && a.Message.Contains("Equalizer APO is installed"));
        Assert.Equal(UserPreset, File.ReadAllText(PresetPath + ApoSession.BackupSuffix));
        Assert.Contains(ApoSession.BypassName, Preset);
        Assert.Contains("\"filters\": []", Preset);
        Assert.True(File.Exists(Path.Combine(ApoDir, EqApoSession.BackupName)));   // Equalizer APO bypassed
        Assert.Contains("bypass", vm.AppliedStatus);

        await vm.RestoreAsync();
        Assert.Equal(UserPreset, Preset);
        Assert.False(File.Exists(PresetPath + ApoSession.BackupSuffix));
        Assert.Equal(new[] { "config.txt" }, Directory.GetFiles(ApoDir).Select(Path.GetFileName).ToArray());
        Assert.Equal("Preamp: -1 dB\n", File.ReadAllText(Path.Combine(ApoDir, "config.txt")));
        // The session's last preset is kept, not deleted.
        Assert.Single(Directory.GetFiles(_tmp.Sub("results"), "apo_preset.session.json", SearchOption.AllDirectories));
    }

    [Fact]
    public async Task WithNoPresetAtTheStart_TheEndLeavesNoneAgain()
    {
        var vm = Vm(withPreset: false);
        await vm.StartSessionAsync();
        Assert.True(File.Exists(PresetPath + ApoSession.NoneSuffix));
        Assert.Contains(ApoSession.BypassName, Preset);
        await vm.RestoreAsync();
        Assert.False(File.Exists(PresetPath));
        Assert.False(File.Exists(PresetPath + ApoSession.NoneSuffix));
    }

    [Fact]
    public async Task ASessionSurvivesTheGui_AndASecondStartDoesNotOverwriteTheBackup()
    {
        var vm = Vm();
        await vm.StartSessionAsync();
        var vm2 = new MeasureViewModel(_dialogs, _runner, a => a(), SettingsPath)
            { WinApoReloadDelay = TimeSpan.Zero, ApoRegistered = () => true };
        Assert.Contains("ACTIVE", vm2.SessionStatus);
        await vm2.StartSessionAsync();
        Assert.Equal(UserPreset, File.ReadAllText(PresetPath + ApoSession.BackupSuffix));
    }

    private void CurveTools(string preset)
    {
        _runner.Behaviour = r =>
        {
            var output = FakeRunner.Arg(r, "--output");
            if (output is not null)
            {
                File.WriteAllText(output, "Preamp: -3 dB\nFilter 1: ON PK Fc 1000.00 Hz Gain -3.00 dB Q 1.4100\n");
                File.WriteAllText(FakeRunner.Arg(r, "--preset")!, preset);
                return new ProcessResult(0, "", "", false);
            }
            var cfg = FakeRunner.Arg(r, "--config");
            return FakeRunner.WriteReport(r, "info", files: cfg is null ? null : new() { ["config"] = cfg });
        };
    }

    private const string CurvePreset =
        "{\"version\":2,\"name\":\"curve\",\"preamp_db\":-3.0,\"filters\":[" +
        "{\"type\":\"PK\",\"fc\":1000.0,\"q\":1.41,\"gain_db\":-3.0,\"enabled\":true}]}";

    [Fact]
    public async Task ApplyCurve_WritesItsPreset_AndTheLoopbackJudgesThatPreset()
    {
        var vm = Vm();
        CurveTools(CurvePreset);
        await vm.StartSessionAsync();
        vm.BeforeIrs["L"] = Path.Combine(_tmp.Path, "before_L_take1.wav");
        await vm.GenerateCurveAsync();
        await vm.ApplyCurveAsync();
        Assert.Equal(CurvePreset, Preset);
        Assert.Contains("curve", vm.AppliedStatus);

        await vm.LoopbackAsync("curve");
        var call = _runner.Calls.Last();
        Assert.Equal(_dac.Name, FakeRunner.Arg(call, "--device"));
        Assert.NotNull(FakeRunner.Arg(call, "--expect-preset"));
        Assert.DoesNotContain("--daemon", call.Arguments);

        await vm.BypassAsync();
        Assert.Contains(ApoSession.BypassName, Preset);
    }

    [Fact]
    public async Task ACurveWithAFirAtAnotherRate_IsNotWritten()
    {
        var vm = Vm();
        CurveTools("{\"version\":2,\"name\":\"fir\",\"preamp_db\":0.0,\"filters\":[]," +
                   "\"fir\":{\"sample_rate\":44100,\"taps\":[1.0,0.0]}}");
        await vm.StartSessionAsync();
        vm.BeforeIrs["L"] = Path.Combine(_tmp.Path, "before_L_take1.wav");
        await vm.GenerateCurveAsync();
        await vm.ApplyCurveAsync();
        Assert.Contains("44100 Hz", vm.StatusLine);
        Assert.Contains(ApoSession.BypassName, Preset);       // still flat
    }

    [Fact]
    public async Task SwitchingAwayDuringASession_EndsIt()
    {
        var vm = Vm();
        await vm.StartSessionAsync();
        await vm.SwitchEngineAsync(0);
        Assert.Contains("Windows APO's own preset", _dialogs.Asked.Last().Message);
        Assert.False(vm.IsWinApoEngine);
        Assert.Equal(UserPreset, Preset);
    }
}
