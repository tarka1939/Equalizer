using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using EqualizerGUI.Services;
using EqualizerGUI.ViewModels;
using EqualizerGUI.Views;

namespace EqualizerGUI;

public partial class App : Application
{
    public override void Initialize() => AvaloniaXamlLoader.Load(this);

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var window = new MainWindow();
            // The Measure & Test view model only reads its settings here; it
            // runs nothing (and plays nothing) until a button is pressed.
            window.DataContext = new MainViewModel
            {
                Measure = new MeasureViewModel(new AvaloniaDialogService(window)),
            };
            desktop.MainWindow = window;
        }
        base.OnFrameworkInitializationCompleted();
    }
}
