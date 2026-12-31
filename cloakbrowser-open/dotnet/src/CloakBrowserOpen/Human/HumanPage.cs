using Microsoft.Playwright;

namespace CloakBrowserOpen.Human;

/// <summary>
/// Ergonomic humanized interaction wrapper around a Playwright <see cref="IPage"/>.
/// Uses <see cref="IsolatedWorld"/> for DOM target resolution (never injecting into
/// the page's main world) and drives input via <see cref="HumanMouse"/>,
/// <see cref="HumanKeyboard"/>, and <see cref="HumanScroll"/>.
/// </summary>
public sealed class HumanPage : IAsyncDisposable
{
    private readonly IPage _page;
    private readonly IsolatedWorld _world;
    private readonly HumanConfig _cfg;
    private readonly Random _rng;
    private readonly double _timeScale;
    private readonly bool _sleep;
    private double _cursorX;
    private double _cursorY;
    private bool _cursorInitialized;
    private string? _cachedPlatform;

    public IPage Page => _page;
    public IsolatedWorld World => _world;
    public HumanConfig Config => _cfg;

    public HumanPage(
        IPage page,
        HumanPreset preset = HumanPreset.Default,
        HumanConfig? customConfig = null,
        int? rngSeed = null,
        double timeScale = 1.0,
        bool sleep = true)
    {
        _page = page ?? throw new ArgumentNullException(nameof(page));
        _world = new IsolatedWorld(page);
        _cfg = HumanConfigFactory.Resolve(preset, customConfig);
        _rng = rngSeed.HasValue ? new Random(rngSeed.Value) : Random.Shared;
        _timeScale = timeScale;
        _sleep = sleep;
        _page.FrameNavigated += OnFrameNavigated;
    }

    private void OnFrameNavigated(object? sender, IFrame frame)
    {
        if (frame == _page.MainFrame)
        {
            _world.Invalidate();
            _cachedPlatform = null;
        }
    }

    private async Task WaitAsync(double delayMs, CancellationToken ct)
    {
        if (!_sleep || delayMs <= 0.0 || _timeScale <= 0.0)
        {
            return;
        }
        int ms = (int)Math.Round(delayMs * _timeScale);
        if (ms > 0)
        {
            await Task.Delay(ms, ct).ConfigureAwait(false);
        }
    }

    private async Task EnsureCursorInitializedAsync(CancellationToken ct)
    {
        if (_cursorInitialized)
        {
            return;
        }
        _cursorX = Math.Round(HumanMath.Uniform(_rng, 400.0, 700.0));
        _cursorY = Math.Round(HumanMath.Uniform(_rng, 45.0, 60.0));
        await _page.Mouse.MoveAsync((float)_cursorX, (float)_cursorY).ConfigureAwait(false);
        _cursorInitialized = true;
        await WaitAsync(HumanMath.Uniform(_rng, 25.0, 70.0), ct).ConfigureAwait(false);
    }

    private async Task<bool> IsMacPlatformAsync()
    {
        string? platform = _cachedPlatform;
        if (platform is null)
        {
            platform = await _world.GetPlatformAsync().ConfigureAwait(false);
            _cachedPlatform = platform;
        }
        return platform.StartsWith("Mac", StringComparison.OrdinalIgnoreCase);
    }

    /// <summary>Move the mouse pointer along a humanized Bezier trajectory.</summary>
    public async Task MoveToAsync(double x, double y, CancellationToken ct = default)
    {
        await EnsureCursorInitializedAsync(ct).ConfigureAwait(false);
        List<MousePoint> points = HumanMouse.PlanMouseMove((_cursorX, _cursorY), (x, y), _cfg, _rng);
        foreach (MousePoint pt in points)
        {
            await WaitAsync(pt.DelayMs, ct).ConfigureAwait(false);
            await _page.Mouse.MoveAsync((float)pt.X, (float)pt.Y).ConfigureAwait(false);
            _cursorX = pt.X;
            _cursorY = pt.Y;
        }
        _cursorX = x;
        _cursorY = y;
    }

    /// <summary>Scroll the mouse wheel using notched bursts.</summary>
    public async Task WheelAsync(double deltaX, double deltaY, CancellationToken ct = default)
    {
        if (deltaY == 0.0)
        {
            if (deltaX != 0.0)
            {
                await _page.Mouse.WheelAsync((float)deltaX, 0f).ConfigureAwait(false);
            }
            return;
        }

        await EnsureCursorInitializedAsync(ct).ConfigureAwait(false);
        List<ScrollNotch> notches = HumanScroll.PlanScroll(deltaY, _cfg, _rng);
        float perNotchX = notches.Count > 0 ? (float)(deltaX / notches.Count) : 0f;
        foreach (ScrollNotch notch in notches)
        {
            await WaitAsync(notch.DelayMs, ct).ConfigureAwait(false);
            await _page.Mouse.WheelAsync(perNotchX, (float)notch.DeltaY).ConfigureAwait(false);
        }
    }

    /// <summary>Convenience vertical wheel scroll.</summary>
    public Task ScrollAsync(double deltaY, CancellationToken ct = default) =>
        WheelAsync(0.0, deltaY, ct);

    /// <summary>Move to <c>(x, y)</c> and perform a humanized mouse click.</summary>
    public async Task ClickPointAsync(
        double x,
        double y,
        MouseButton button = MouseButton.Left,
        int clickCount = 1,
        CancellationToken ct = default)
    {
        await MoveToAsync(x, y, ct).ConfigureAwait(false);
        ClickTiming timing = HumanMouse.PlanClickTiming(_cfg, _rng);
        await WaitAsync(timing.AimDelayMs, ct).ConfigureAwait(false);

        for (int i = 1; i <= clickCount; i++)
        {
            await _page.Mouse.DownAsync(new MouseDownOptions
            {
                Button = button,
                ClickCount = i,
            }).ConfigureAwait(false);
            await WaitAsync(timing.HoldMs, ct).ConfigureAwait(false);
            await _page.Mouse.UpAsync(new MouseUpOptions
            {
                Button = button,
                ClickCount = i,
            }).ConfigureAwait(false);

            if (i < clickCount)
            {
                await WaitAsync(HumanMath.Uniform(_rng, 45.0, 110.0), ct).ConfigureAwait(false);
            }
        }
    }

    /// <summary>Type text with humanized log-normal inter-key timing, Shift handling, and optional mistypes.</summary>
    public async Task TypeTextAsync(string text, CancellationToken ct = default)
    {
        List<KeyEvent> schedule = HumanKeyboard.PlanTypingSchedule(text, _cfg, _rng);
        foreach (KeyEvent ev in schedule)
        {
            await WaitAsync(ev.DelayMs, ct).ConfigureAwait(false);
            if (ev.Action == "down")
            {
                if (string.IsNullOrEmpty(ev.Code) && !string.IsNullOrEmpty(ev.Text))
                {
                    await _page.Keyboard.InsertTextAsync(ev.Text).ConfigureAwait(false);
                }
                else
                {
                    await _page.Keyboard.DownAsync(ev.Key).ConfigureAwait(false);
                }
            }
            else if (!string.IsNullOrEmpty(ev.Code) || ev.Key == "Shift")
            {
                await _page.Keyboard.UpAsync(ev.Key).ConfigureAwait(false);
            }
        }
    }

    private static void EnsureActionable(string selector, ElementTargetInfo target, bool requireEditable)
    {
        if (!target.Found)
        {
            throw new InvalidOperationException($"Element not found for selector: '{selector}'.");
        }
        if (!target.Visible)
        {
            throw new InvalidOperationException($"Element not visible for selector: '{selector}'.");
        }
        if (requireEditable && !target.Editable)
        {
            throw new InvalidOperationException($"Element is not editable for selector: '{selector}'.");
        }
    }

    private async Task<ElementTargetInfo> ValidateTargetAsync(
        string selector,
        bool requireEditable,
        CancellationToken ct)
    {
        ElementTargetInfo target = await _world.ResolveSelectorTargetAsync(selector).ConfigureAwait(false);
        EnsureActionable(selector, target, requireEditable);

        BoundingBox? currentRect = target.Rect;
        if (currentRect.HasValue && !target.InViewport)
        {
            double delta = IsolatedWorld.ComputeScrollDelta(target);
            if (delta != 0.0)
            {
                await WheelAsync(0.0, delta, ct).ConfigureAwait(false);
                target = await _world.ResolveSelectorTargetAsync(selector).ConfigureAwait(false);
                EnsureActionable(selector, target, requireEditable);
                currentRect = target.Rect;
            }
        }

        if (!currentRect.HasValue || currentRect.Value.Width <= 0 || currentRect.Value.Height <= 0)
        {
            LocatorBoundingBoxResult? fallback = await _page.Locator(selector).BoundingBoxAsync().ConfigureAwait(false);
            if (fallback is not null && fallback.Width > 0 && fallback.Height > 0)
            {
                target = target with
                {
                    Rect = new BoundingBox(fallback.X, fallback.Y, fallback.Width, fallback.Height),
                };
            }
        }

        BoundingBox? rect = target.Rect;
        if (!rect.HasValue || rect.Value.Width <= 0 || rect.Value.Height <= 0)
        {
            throw new InvalidOperationException($"Element has no clickable bounding box for selector: '{selector}'.");
        }

        return target;
    }

    private async Task<(double X, double Y)> PickVerifiedPointAsync(string selector, BoundingBox box)
    {
        List<(double X, double Y)> candidates = HumanMouse.BuildCandidatePoints(box, _rng);
        foreach ((double x, double y) in candidates)
        {
            if (await _world.HitTestAsync(x, y, selector).ConfigureAwait(false))
            {
                return (x, y);
            }
        }
        throw new InvalidOperationException(
            $"Element for selector '{selector}' is occluded at all candidate points.");
    }

    private async Task<(double X, double Y)> ResolveActionPointAsync(
        string selector,
        bool requireEditable,
        CancellationToken ct)
    {
        ElementTargetInfo target = await ValidateTargetAsync(selector, requireEditable, ct).ConfigureAwait(false);
        BoundingBox? rect = target.Rect;
        if (!rect.HasValue)
        {
            throw new InvalidOperationException($"Element has no clickable bounding box for selector: '{selector}'.");
        }
        return await PickVerifiedPointAsync(selector, rect.Value).ConfigureAwait(false);
    }

    /// <summary>Scroll into view if needed (via isolated world) and click <paramref name="selector"/>.</summary>
    public async Task ClickAsync(
        string selector,
        MouseButton button = MouseButton.Left,
        int clickCount = 1,
        CancellationToken ct = default)
    {
        (double x, double y) = await ResolveActionPointAsync(selector, requireEditable: false, ct).ConfigureAwait(false);
        await ClickPointAsync(x, y, button, clickCount, ct).ConfigureAwait(false);
    }

    /// <summary>Double-click <paramref name="selector"/> with humanized trajectory and timing.</summary>
    public Task DoubleClickAsync(string selector, CancellationToken ct = default) =>
        ClickAsync(selector, MouseButton.Left, clickCount: 2, ct: ct);

    /// <summary>Hover over <paramref name="selector"/> along a humanized trajectory.</summary>
    public async Task HoverAsync(string selector, CancellationToken ct = default)
    {
        (double x, double y) = await ResolveActionPointAsync(selector, requireEditable: false, ct).ConfigureAwait(false);
        await MoveToAsync(x, y, ct).ConfigureAwait(false);
    }

    /// <summary>Click <paramref name="selector"/> and type <paramref name="text"/>.</summary>
    public async Task TypeAsync(string selector, string text, CancellationToken ct = default)
    {
        (double x, double y) = await ResolveActionPointAsync(selector, requireEditable: true, ct).ConfigureAwait(false);
        await ClickPointAsync(x, y, ct: ct).ConfigureAwait(false);
        await TypeTextAsync(text, ct).ConfigureAwait(false);
    }

    /// <summary>Click <paramref name="selector"/>, select-all + delete existing value, and type <paramref name="value"/>.</summary>
    public async Task FillAsync(string selector, string value, CancellationToken ct = default)
    {
        (double x, double y) = await ResolveActionPointAsync(selector, requireEditable: true, ct).ConfigureAwait(false);
        await ClickPointAsync(x, y, ct: ct).ConfigureAwait(false);
        string selectAll = await IsMacPlatformAsync().ConfigureAwait(false) ? "Meta+a" : "Control+a";
        await _page.Keyboard.PressAsync(selectAll).ConfigureAwait(false);
        await WaitAsync(HumanMath.Uniform(_rng, 35.0, 90.0), ct).ConfigureAwait(false);
        await _page.Keyboard.PressAsync("Backspace").ConfigureAwait(false);
        if (!string.IsNullOrEmpty(value))
        {
            await TypeTextAsync(value, ct).ConfigureAwait(false);
        }
    }

    /// <summary>Click <paramref name="selector"/> and press a Playwright key or chord (e.g. <c>Enter</c>, <c>Control+A</c>).</summary>
    public async Task PressAsync(string selector, string key, CancellationToken ct = default)
    {
        (double x, double y) = await ResolveActionPointAsync(selector, requireEditable: false, ct).ConfigureAwait(false);
        await ClickPointAsync(x, y, ct: ct).ConfigureAwait(false);
        await WaitAsync(HumanMath.Uniform(_rng, 25.0, 70.0), ct).ConfigureAwait(false);
        await _page.Keyboard.PressAsync(key).ConfigureAwait(false);
    }

    /// <summary>Click <paramref name="selector"/> if it is not already checked.</summary>
    public Task CheckAsync(string selector, CancellationToken ct = default) =>
        SetCheckedAsync(selector, desired: true, ct);

    /// <summary>Click <paramref name="selector"/> if it is currently checked.</summary>
    public Task UncheckAsync(string selector, CancellationToken ct = default) =>
        SetCheckedAsync(selector, desired: false, ct);

    private async Task SetCheckedAsync(string selector, bool desired, CancellationToken ct)
    {
        ElementTargetInfo target = await ValidateTargetAsync(selector, requireEditable: false, ct).ConfigureAwait(false);
        bool isChecked = await _page.Locator(selector).IsCheckedAsync().ConfigureAwait(false);
        if (isChecked == desired)
        {
            return;
        }
        BoundingBox? rect = target.Rect;
        if (!rect.HasValue)
        {
            throw new InvalidOperationException($"Element has no clickable bounding box for selector: '{selector}'.");
        }
        (double x, double y) = await PickVerifiedPointAsync(selector, rect.Value).ConfigureAwait(false);
        await ClickPointAsync(x, y, MouseButton.Left, 1, ct).ConfigureAwait(false);
    }

    /// <summary>Click <paramref name="selector"/> and select an option by value, index, or label.</summary>
    public async Task<IReadOnlyList<string>> SelectOptionAsync(
        string selector,
        string? value = null,
        int? index = null,
        string? label = null,
        CancellationToken ct = default)
    {
        (double x, double y) = await ResolveActionPointAsync(selector, requireEditable: false, ct).ConfigureAwait(false);
        await ClickPointAsync(x, y, MouseButton.Left, 1, ct).ConfigureAwait(false);

        var spec = new SelectOptionValue();
        bool hasSpec = false;
        if (value is not null)
        {
            spec.Value = value;
            hasSpec = true;
        }
        if (index.HasValue)
        {
            spec.Index = index.Value;
            hasSpec = true;
        }
        if (label is not null)
        {
            spec.Label = label;
            hasSpec = true;
        }
        if (!hasSpec)
        {
            throw new ArgumentException("At least one of value, index, or label must be provided.", nameof(value));
        }

        return await _page.Locator(selector).SelectOptionAsync(spec).ConfigureAwait(false);
    }

    /// <summary>Drag from <paramref name="source"/> to <paramref name="target"/> with humanized motion and holds.</summary>
    public async Task DragAndDropAsync(string source, string target, CancellationToken ct = default)
    {
        (double sx, double sy) = await ResolveActionPointAsync(source, requireEditable: false, ct).ConfigureAwait(false);
        (double tx, double ty) = await ResolveActionPointAsync(target, requireEditable: false, ct).ConfigureAwait(false);

        await MoveToAsync(sx, sy, ct).ConfigureAwait(false);
        ClickTiming timing = HumanMouse.PlanClickTiming(_cfg, _rng);
        await WaitAsync(timing.AimDelayMs, ct).ConfigureAwait(false);

        bool pressed = false;
        try
        {
            await _page.Mouse.DownAsync(new MouseDownOptions
            {
                Button = MouseButton.Left,
                ClickCount = 1,
            }).ConfigureAwait(false);
            pressed = true;
            await WaitAsync(HumanMath.Uniform(_rng, 50.0, 140.0), ct).ConfigureAwait(false);
            await MoveToAsync(tx, ty, ct).ConfigureAwait(false);
            await WaitAsync(HumanMath.Uniform(_rng, 50.0, 140.0), ct).ConfigureAwait(false);
        }
        finally
        {
            if (pressed)
            {
                await _page.Mouse.UpAsync(new MouseUpOptions
                {
                    Button = MouseButton.Left,
                    ClickCount = 1,
                }).ConfigureAwait(false);
            }
        }
    }

    public async ValueTask DisposeAsync()
    {
        _page.FrameNavigated -= OnFrameNavigated;
        await _world.DisposeAsync().ConfigureAwait(false);
    }
}
