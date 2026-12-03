using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using EqualizerGUI.Models;

namespace EqualizerGUI.Views;

/// <summary>
/// Draws one <see cref="PlotSpec"/> from a live-test report: log or linear
/// x axis, dB y axis (autoscaled unless the report fixes it), any number of
/// series, horizontal limit lines and a legend.
///
/// Hand-drawn like <see cref="EqCurveView"/> rather than a charting package:
/// the plots are simple, the report already carries every number, and this
/// keeps the GUI's dependency list as it was. <see cref="SavePng"/> renders
/// the same drawing to a file.
/// </summary>
public sealed class PlotView : Control
{
    public static readonly StyledProperty<PlotSpec?> SpecProperty =
        AvaloniaProperty.Register<PlotView, PlotSpec?>(nameof(Spec));

    public PlotSpec? Spec
    {
        get => GetValue(SpecProperty);
        set => SetValue(SpecProperty, value);
    }

    static PlotView() => AffectsRender<PlotView>(SpecProperty);

    private static readonly Color[] Palette =
    {
        Color.Parse("#5DA5FF"), Color.Parse("#FFB04D"), Color.Parse("#6FD08C"), Color.Parse("#FF6B7A"),
        Color.Parse("#C08CFF"), Color.Parse("#4FD1D9"), Color.Parse("#E8D44D"), Color.Parse("#B0B0C0"),
    };

    private static readonly IBrush Background = new SolidColorBrush(Color.Parse("#14142A"));
    private static readonly IBrush TextBrush = new SolidColorBrush(Color.Parse("#A0A0C0"));
    private static readonly IBrush TitleBrush = new SolidColorBrush(Color.Parse("#D8D8F0"));
    private static readonly Pen GridPen = new(new SolidColorBrush(Color.Parse("#26264A")), 1);
    private static readonly Pen AxisPen = new(new SolidColorBrush(Color.Parse("#4A4A70")), 1);
    private static readonly Pen LimitPen = new(new SolidColorBrush(Color.Parse("#FF6B7A")), 1, new DashStyle(new double[] { 6, 4 }, 0));
    // Spans sit behind everything: a dead zone greyed out, a notch tinted amber.
    private static readonly IBrush DeadBrush = new SolidColorBrush(Color.FromArgb(60, 160, 160, 190));
    private static readonly IBrush NotchBrush = new SolidColorBrush(Color.FromArgb(55, 255, 176, 77));
    private static readonly IBrush SpanTextBrush = new SolidColorBrush(Color.Parse("#8A8AAA"));

    private const double Left = 56, Right = 14, Top = 26, Bottom = 36;

    public override void Render(DrawingContext ctx)
    {
        var w = Bounds.Width;
        var h = Bounds.Height;
        ctx.FillRectangle(Background, new Rect(0, 0, w, h), 6);
        var spec = Spec;
        if (spec is null || w < Left + Right + 20 || h < Top + Bottom + 20)
            return;
        Draw(ctx, spec, w, h);
    }

    /// <summary>Renders <paramref name="spec"/> to a PNG file.</summary>
    public static void SavePng(PlotSpec spec, string path, int width = 1200, int height = 600)
    {
        var view = new PlotView { Spec = spec, Width = width, Height = height };
        view.Measure(new Size(width, height));
        view.Arrange(new Rect(0, 0, width, height));
        using var bmp = new RenderTargetBitmap(new PixelSize(width, height), new Vector(96, 96));
        bmp.Render(view);
        using var fs = File.Create(path);
        bmp.Save(fs);
    }

    // ── Layout ───────────────────────────────────────────────────────────────

    private static void Draw(DrawingContext ctx, PlotSpec spec, double w, double h)
    {
        var plot = new Rect(Left, Top, w - Left - Right, h - Top - Bottom);
        var series = spec.Series.Where(s => s.X.Count > 0).ToList();

        // x range
        var xs = series.SelectMany(s => s.X).Where(v => v is { } d && double.IsFinite(d) && (!spec.LogX || d > 0))
                       .Select(v => v!.Value).ToList();
        double x0 = xs.Count > 0 ? xs.Min() : (spec.LogX ? 20 : 0);
        double x1 = xs.Count > 0 ? xs.Max() : (spec.LogX ? 20000 : 1);
        if (x1 <= x0) x1 = spec.LogX ? x0 * 10 : x0 + 1;

        // y range: the data, the limit lines, padded; or what the report fixes
        var ys = series.SelectMany(s => s.Y).Where(v => v is { } d && double.IsFinite(d)).Select(v => v!.Value)
                       .Concat(spec.HLines.Select(l => l.Y)).ToList();
        double y0 = ys.Count > 0 ? ys.Min() : -1, y1 = ys.Count > 0 ? ys.Max() : 1;
        double pad = Math.Max((y1 - y0) * 0.08, 0.05);
        y0 -= pad; y1 += pad;
        if (y1 - y0 < 1.0) { double mid = (y0 + y1) / 2; y0 = mid - 0.5; y1 = mid + 0.5; }
        if (spec.YMin is { } fy0) y0 = fy0;
        if (spec.YMax is { } fy1) y1 = fy1;
        if (y1 <= y0) y1 = y0 + 1;

        double lx0 = spec.LogX ? Math.Log10(x0) : x0, lx1 = spec.LogX ? Math.Log10(x1) : x1;
        double X(double x) => plot.Left + ((spec.LogX ? Math.Log10(Math.Max(x, 1e-12)) : x) - lx0) / (lx1 - lx0) * plot.Width;
        double Y(double y) => plot.Bottom - (Math.Clamp(y, y0 - (y1 - y0), y1 + (y1 - y0)) - y0) / (y1 - y0) * plot.Height;

        // shaded spans (dead zones, notches), clipped to the plot, under the grid
        using (ctx.PushClip(plot))
        {
            foreach (var s in spec.Spans)
            {
                if (spec.LogX && (s.X0 <= 0 || s.X1 <= 0)) continue;
                double a = Math.Max(X(Math.Min(s.X0, s.X1)), plot.Left), b = Math.Min(X(Math.Max(s.X0, s.X1)), plot.Right);
                if (b - a < 0.5) b = a + 1;                   // a narrow notch stays visible
                if (b <= plot.Left || a >= plot.Right) continue;
                ctx.FillRectangle(s.Kind == "notch" ? NotchBrush : DeadBrush, new Rect(a, plot.Top, b - a, plot.Height));
                if (b - a > 60)
                    DrawText(ctx, s.Label, new Point((a + b) / 2, plot.Top + 4), SpanTextBrush, 9, centreX: true);
            }
        }

        // grid + ticks
        foreach (var t in YTicks(y0, y1))
        {
            double y = Y(t);
            ctx.DrawLine(GridPen, new Point(plot.Left, y), new Point(plot.Right, y));
            DrawText(ctx, FormatTick(t), new Point(plot.Left - 6, y), TextBrush, 10, alignRight: true, centreY: true);
        }
        foreach (var t in spec.LogX ? LogXTicks(x0, x1) : YTicks(x0, x1))
        {
            double x = X(t);
            ctx.DrawLine(GridPen, new Point(x, plot.Top), new Point(x, plot.Bottom));
            DrawText(ctx, spec.LogX ? FormatHz(t) : FormatTick(t), new Point(x, plot.Bottom + 4), TextBrush, 10, centreX: true);
        }
        ctx.DrawRectangle(null, AxisPen, plot);

        DrawText(ctx, spec.Title, new Point(plot.Left, 5), TitleBrush, 12);
        DrawText(ctx, spec.XLabel, new Point(plot.Left + plot.Width / 2, plot.Bottom + 19), TextBrush, 10, centreX: true);
        using (ctx.PushTransform(Matrix.CreateRotation(-Math.PI / 2) * Matrix.CreateTranslation(4, plot.Top + plot.Height / 2)))
            DrawText(ctx, spec.YLabel, new Point(0, 0), TextBrush, 10, centreX: true);

        // limit lines
        using (ctx.PushClip(plot))
        {
            foreach (var l in spec.HLines)
            {
                double y = Y(l.Y);
                ctx.DrawLine(LimitPen, new Point(plot.Left, y), new Point(plot.Right, y));
                DrawText(ctx, l.Label, new Point(plot.Right - 4, y - 13), LimitPen.Brush!, 9, alignRight: true);
            }

            // series
            int colour = -1;
            var colours = new List<Color>();
            foreach (var s in series)
            {
                // A markers series marks the line before it (the band values of a curve), so it shares its colour.
                if (!(s.Style == "markers" && colour >= 0)) colour++;
                var c = Palette[colour % Palette.Length];
                colours.Add(c);
                DrawSeries(ctx, s, c, X, Y);
            }
            DrawLegend(ctx, series, colours, plot);
        }
    }

    private static void DrawSeries(DrawingContext ctx, SeriesSpec s, Color c, Func<double, double> X, Func<double, double> Y)
    {
        var brush = new SolidColorBrush(c);
        int n = Math.Min(s.X.Count, s.Y.Count);
        if (s.Style == "markers")
        {
            for (int i = 0; i < n; i++)
                if (s.X[i] is { } x && s.Y[i] is { } y && double.IsFinite(x) && double.IsFinite(y))
                    ctx.DrawEllipse(brush, null, new Point(X(x), Y(y)), 3.5, 3.5);
            return;
        }
        var dash = s.Style switch
        {
            "dashed" => new DashStyle(new double[] { 5, 3 }, 0),
            "dotted" => new DashStyle(new double[] { 1, 3 }, 0),
            _ => null,
        };
        var pen = new Pen(brush, s.Style == "solid" ? 1.8 : 1.6, dash);
        var geom = new StreamGeometry();
        using (var g = geom.Open())
        {
            bool open = false;
            for (int i = 0; i < n; i++)
            {
                if (s.X[i] is not { } x || s.Y[i] is not { } y || !double.IsFinite(x) || !double.IsFinite(y))
                {
                    if (open) { g.EndFigure(false); open = false; }    // a gap, not a line through it
                    continue;
                }
                var p = new Point(X(x), Y(y));
                if (!open) { g.BeginFigure(p, false); open = true; }
                else g.LineTo(p);
            }
            if (open) g.EndFigure(false);
        }
        ctx.DrawGeometry(null, pen, geom);
    }

    private static void DrawLegend(DrawingContext ctx, List<SeriesSpec> series, List<Color> colours, Rect plot)
    {
        if (series.Count == 0) return;
        double rowH = 14, width = 8 + 22 + series.Max(s => Measure(s.Name, 10).Width) + 8;
        var box = new Rect(plot.Left + 6, plot.Top + 6, width, series.Count * rowH + 6);
        ctx.FillRectangle(new SolidColorBrush(Color.FromArgb(200, 20, 20, 42)), box, 4);
        for (int i = 0; i < series.Count; i++)
        {
            double y = box.Top + 3 + i * rowH + rowH / 2;
            var brush = new SolidColorBrush(colours[i]);
            if (series[i].Style == "markers")
                ctx.DrawEllipse(brush, null, new Point(box.Left + 18, y), 3.5, 3.5);
            else
                ctx.DrawLine(new Pen(brush, 2, series[i].Style == "dashed" ? new DashStyle(new double[] { 4, 2 }, 0)
                                             : series[i].Style == "dotted" ? new DashStyle(new double[] { 1, 2 }, 0) : null),
                             new Point(box.Left + 8, y), new Point(box.Left + 28, y));
            DrawText(ctx, series[i].Name, new Point(box.Left + 34, y), TextBrush, 10, centreY: true);
        }
    }

    // ── Ticks and text ───────────────────────────────────────────────────────

    internal static IEnumerable<double> YTicks(double lo, double hi)
    {
        double span = hi - lo, raw = span / 6, mag = Math.Pow(10, Math.Floor(Math.Log10(raw)));
        double step = new[] { 1.0, 2.0, 2.5, 5.0, 10.0 }.Select(m => m * mag).First(s => s >= raw);
        for (double t = Math.Ceiling(lo / step) * step; t <= hi + step * 1e-9; t += step)
            yield return Math.Abs(t) < step * 1e-9 ? 0 : t;
    }

    internal static IEnumerable<double> LogXTicks(double lo, double hi)
    {
        for (int e = (int)Math.Floor(Math.Log10(lo)); e <= (int)Math.Ceiling(Math.Log10(hi)); e++)
            foreach (var m in new[] { 1.0, 2.0, 5.0 })
            {
                double t = m * Math.Pow(10, e);
                if (t >= lo * 0.999 && t <= hi * 1.001) yield return t;
            }
    }

    private static string FormatHz(double hz) => hz >= 1000 ? $"{hz / 1000:0.#}k" : hz.ToString("0.#", CultureInfo.InvariantCulture);
    private static string FormatTick(double v) => v.ToString(Math.Abs(v) < 10 && v != Math.Round(v) ? "0.##" : "0.#", CultureInfo.InvariantCulture);

    private static FormattedText Measure(string text, double size) =>
        new(text, CultureInfo.InvariantCulture, FlowDirection.LeftToRight, Typeface.Default, size, TextBrush);

    private static void DrawText(DrawingContext ctx, string text, Point at, IBrush brush, double size,
                                 bool alignRight = false, bool centreX = false, bool centreY = false)
    {
        if (string.IsNullOrEmpty(text)) return;
        var ft = new FormattedText(text, CultureInfo.InvariantCulture, FlowDirection.LeftToRight, Typeface.Default, size, brush);
        double x = alignRight ? at.X - ft.Width : centreX ? at.X - ft.Width / 2 : at.X;
        double y = centreY ? at.Y - ft.Height / 2 : at.Y;
        ctx.DrawText(ft, new Point(x, y));
    }
}
