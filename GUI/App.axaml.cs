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
            var measure = new MeasureViewModel(new AvaloniaDialogService(window));
            window.DataContext = new MainViewModel { Measure = measure };
            // An eq-daemon the GUI started must not outlive it.
            desktop.Exit += (_, _) => measure.Shutdown();
            desktop.MainWindow = window;
        }
        base.OnFrameworkInitializationCompleted();
    }
}
