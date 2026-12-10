using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace EqualizerGUI.Services;

/// <summary>
/// Where "start eq-daemon at sign-in" lives: one command line, or none. An
/// interface so GUI.Tests never touches the real registry.
/// </summary>
public interface IAutostart
{
    /// <summary>The command started at sign-in, or null if there is none.</summary>
    string? Command { get; }
    /// <summary>Set the command, or remove it (null).</summary>
    void Set(string? command);
}

/// <summary>
/// The current user's Run key (HKCU\Software\Microsoft\Windows\CurrentVersion\Run),
/// value <see cref="DaemonAutostart.ValueName"/>: what Windows starts when this
/// user signs in. Per user, no administrator rights, and removed by unticking
/// the box (or deleting the value in regedit). Nothing is read or written
/// until <see cref="Command"/> or <see cref="Set"/> is called.
/// </summary>
public sealed class RegistryAutostart : IAutostart
{
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";

    public string? Command
    {
        get
        {
            if (!OperatingSystem.IsWindows()) return null;
            using var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(RunKey);
            return key?.GetValue(DaemonAutostart.ValueName) as string;
        }
    }

    public void Set(string? command)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException("sign-in start is Windows-only here");
        using var key = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(RunKey, writable: true);
        if (command is null) key.DeleteValue(DaemonAutostart.ValueName, throwOnMissingValue: false);
        else key.SetValue(DaemonAutostart.ValueName, command);
    }
}

/// <summary>
/// eq-daemon as the everyday engine: the command line started at sign-in and
/// the curve it starts with. That curve is the last one the GUI applied to the
/// daemon (<see cref="RememberPreset"/>), passed as <c>--preset</c>; the
/// daemon writes what it prints to <c>--log</c>, since it has no console then.
/// </summary>
public static class DaemonAutostart
{
    public const string ValueName = "SystemEqualizer eq-daemon";
    public const string PresetName = "daemon_preset.json";
    public const string LogName = "eq-daemon.log";

    /// <summary>
    /// The sign-in command: the daemon on <paramref name="launch"/>'s routing,
    /// starting with <paramref name="presetPath"/>, waiting for a device not
    /// plugged in yet, logging to
    /// <paramref name="logPath"/>, without a console window.
    /// </summary>
    public static string CommandLine(DaemonLaunch launch, string presetPath, string logPath)
    {
        var args = new List<string> { launch.Exe };
        args.AddRange(launch.Arguments());
        // --wait-for-devices: at sign-in a USB DAC may not be plugged in yet (L7.5).
        args.AddRange(new[] { "--preset", presetPath, "--log", logPath, "--wait-for-devices", "--detach" });
        return string.Join(" ", args.Select(Quote));
    }

    /// <summary>One argument as Windows' command-line parser reads it back.
    /// Device names have spaces and parentheses; none has a double quote,
    /// which would need escaping rules no caller should depend on.</summary>
    public static string Quote(string arg)
    {
        if (arg.Contains('"')) throw new ArgumentException($"cannot start a command with a '\"' in an argument: {arg}");
        if (arg.Length > 0 && !arg.Any(c => char.IsWhiteSpace(c))) return arg;
        return "\"" + (arg.EndsWith('\\') ? arg + "\\" : arg) + "\"";
    }

    /// <summary>Keep a copy of the preset just applied, for the next start.
    /// False (and the reason) if it could not be written.</summary>
    public static bool RememberPreset(string presetPath, string dest, out string? error)
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
            var tmp = dest + ".part";
            File.Copy(presetPath, tmp, overwrite: true);
            File.Move(tmp, dest, overwrite: true);
            error = null;
            return true;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            error = ex.Message;
            return false;
        }
    }
}
