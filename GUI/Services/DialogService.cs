using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Platform.Storage;

namespace EqualizerGUI.Services;

/// <summary>Questions the Measure &amp; Test tab asks the operator. An interface
/// so the view model's safety rules (nothing plays unconfirmed) are testable.</summary>
public interface IDialogService
{
    /// <summary>true only on an explicit click of <paramref name="confirmText"/>; closing the window is "no".</summary>
    Task<bool> ConfirmAsync(string title, string message, string confirmText = "Play", bool loud = false);
    Task<string?> PickFileAsync(string title, params string[] patterns);
    Task<string?> PickFolderAsync(string title);
}

public sealed class AvaloniaDialogService : IDialogService
{
    private readonly Window _owner;
    public AvaloniaDialogService(Window owner) => _owner = owner;

    public async Task<bool> ConfirmAsync(string title, string message, string confirmText = "Play", bool loud = false)
    {
        bool result = false;
        var ok = new Button { Content = confirmText, MinWidth = 100 };
        var cancel = new Button { Content = "Cancel", MinWidth = 100, IsDefault = true, IsCancel = true };
        var dlg = new Window
        {
            Title = title, Width = 520, SizeToContent = SizeToContent.Height,
            WindowStartupLocation = WindowStartupLocation.CenterOwner, CanResize = false,
            Background = new SolidColorBrush(Color.Parse(loud ? "#3A1A22" : "#1E1E36")),
            Content = new StackPanel
            {
                Margin = new Avalonia.Thickness(18), Spacing = 14,
                Children =
                {
                    new TextBlock
                    {
                        Text = message, TextWrapping = TextWrapping.Wrap,
                        Foreground = Brushes.White, FontSize = 13,
                    },
                    new StackPanel
                    {
                        Orientation = Orientation.Horizontal, Spacing = 10,
                        HorizontalAlignment = HorizontalAlignment.Right,
                        Children = { cancel, ok },
                    },
                },
            },
        };
        // Cancel is the default button: Enter must never start playback by accident.
        ok.Click += (_, _) => { result = true; dlg.Close(); };
        cancel.Click += (_, _) => dlg.Close();
        await dlg.ShowDialog(_owner);
        return result;
    }

    public async Task<string?> PickFileAsync(string title, params string[] patterns)
    {
        var files = await _owner.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = title, AllowMultiple = false,
            FileTypeFilter = patterns.Length == 0 ? null : new List<FilePickerFileType>
            {
                new(title) { Patterns = patterns.ToList() },
                new("All files") { Patterns = new[] { "*" } },
            },
        });
        return files.Count > 0 ? files[0].TryGetLocalPath() : null;
    }

    public async Task<string?> PickFolderAsync(string title)
    {
        var dirs = await _owner.StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions { Title = title });
        return dirs.Count > 0 ? dirs[0].TryGetLocalPath() : null;
    }
}
