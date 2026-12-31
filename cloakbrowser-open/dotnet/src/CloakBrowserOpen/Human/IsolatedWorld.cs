using System.Globalization;
using System.Text.Json;
using Microsoft.Playwright;

namespace CloakBrowserOpen.Human;

public sealed record ElementTargetInfo(
    bool Found,
    bool Visible,
    bool Editable,
    bool InViewport,
    bool CenterHit,
    string TagName,
    BoundingBox? Rect,
    double ViewportWidth,
    double ViewportHeight);

/// <summary>
/// Minimal CDP transport abstraction so <see cref="IsolatedWorld"/> can be
/// unit-tested without mocking Playwright's <see cref="ICDPSession"/>.
/// </summary>
internal interface ICdpTransport
{
    Task<JsonElement?> SendAsync(string method, Dictionary<string, object>? args = null);

    Task DetachAsync();
}

/// <summary>
/// CDP isolated-world DOM evaluator (<c>Page.createIsolatedWorld</c>).
/// Inspects selector bounds, visibility, and <c>elementFromPoint</c> hit targets
/// without exposing scripts or globals in the page's main world.
/// </summary>
public sealed class IsolatedWorld : IAsyncDisposable
{
    private sealed class CdpSessionTransport : ICdpTransport
    {
        private readonly ICDPSession _session;

        public CdpSessionTransport(ICDPSession session)
        {
            _session = session ?? throw new ArgumentNullException(nameof(session));
        }

        public Task<JsonElement?> SendAsync(string method, Dictionary<string, object>? args = null) =>
            _session.SendAsync(method, args);

        public Task DetachAsync() => _session.DetachAsync();
    }

    private readonly IPage? _page;
    private readonly bool _ownsSession;
    private ICdpTransport? _cdp;
    private string? _frameId;
    private int? _contextId;

    public IsolatedWorld(IPage page, string? frameId = null)
    {
        _page = page ?? throw new ArgumentNullException(nameof(page));
        _frameId = frameId;
        _ownsSession = true;
    }

    public IsolatedWorld(ICDPSession cdpSession, string? frameId = null)
        : this(new CdpSessionTransport(cdpSession), frameId, ownsSession: false)
    {
    }

    internal IsolatedWorld(ICdpTransport transport, string? frameId = null, bool ownsSession = false)
    {
        _cdp = transport ?? throw new ArgumentNullException(nameof(transport));
        _frameId = frameId;
        _ownsSession = ownsSession;
    }

    public void Invalidate() => _contextId = null;

    private async Task<ICdpTransport> EnsureCdpAsync()
    {
        if (_cdp is not null)
        {
            return _cdp;
        }
        if (_page is null)
        {
            throw new InvalidOperationException("No Playwright page was provided to create a CDP session.");
        }
        IPage page = _page;
        ICDPSession session = await page.Context.NewCDPSessionAsync(page).ConfigureAwait(false);
        _cdp = new CdpSessionTransport(session);
        return _cdp;
    }

    public async Task<int> EnsureContextIdAsync()
    {
        if (_contextId.HasValue)
        {
            return _contextId.Value;
        }

        ICdpTransport cdp = await EnsureCdpAsync().ConfigureAwait(false);
        if (string.IsNullOrEmpty(_frameId))
        {
            JsonElement? tree = await cdp.SendAsync("Page.getFrameTree").ConfigureAwait(false);
            if (!tree.HasValue)
            {
                throw new InvalidOperationException("Page.getFrameTree returned an empty response.");
            }
            _frameId = tree.Value
                .GetProperty("frameTree")
                .GetProperty("frame")
                .GetProperty("id")
                .GetString();
            if (string.IsNullOrEmpty(_frameId))
            {
                throw new InvalidOperationException("Unable to resolve main frameId from Page.getFrameTree.");
            }
        }

        JsonElement? created = await cdp.SendAsync(
            "Page.createIsolatedWorld",
            new Dictionary<string, object>
            {
                ["frameId"] = _frameId,
                ["worldName"] = string.Empty,
                ["grantUniveralAccess"] = false,
            }).ConfigureAwait(false);

        if (!created.HasValue || !created.Value.TryGetProperty("executionContextId", out JsonElement ctxElem))
        {
            throw new InvalidOperationException("Page.createIsolatedWorld did not return executionContextId.");
        }

        _contextId = ctxElem.GetInt32();
        return _contextId.Value;
    }

    /// <summary>Evaluate a JavaScript expression inside the isolated world and return its JSON value.</summary>
    public async Task<JsonElement?> EvaluateAsync(string expression)
    {
        int contextId = await EnsureContextIdAsync().ConfigureAwait(false);
        ICdpTransport cdp = await EnsureCdpAsync().ConfigureAwait(false);

        for (int attempt = 0; attempt < 2; attempt++)
        {
            try
            {
                JsonElement? response = await cdp.SendAsync(
                    "Runtime.evaluate",
                    new Dictionary<string, object>
                    {
                        ["expression"] = expression,
                        ["contextId"] = contextId,
                        ["returnByValue"] = true,
                        ["awaitPromise"] = false,
                        ["userGesture"] = false,
                    }).ConfigureAwait(false);

                if (!response.HasValue)
                {
                    return null;
                }

                if (response.Value.TryGetProperty("exceptionDetails", out _))
                {
                    if (attempt == 0)
                    {
                        Invalidate();
                        contextId = await EnsureContextIdAsync().ConfigureAwait(false);
                        continue;
                    }
                    return null;
                }

                if (response.Value.TryGetProperty("result", out JsonElement resElem) &&
                    resElem.TryGetProperty("value", out JsonElement valElem))
                {
                    return valElem.Clone();
                }

                return null;
            }
            catch (PlaywrightException) when (attempt == 0)
            {
                Invalidate();
                contextId = await EnsureContextIdAsync().ConfigureAwait(false);
            }
        }

        return null;
    }

    /// <summary>Read <c>navigator.platform</c> inside the isolated world.</summary>
    public async Task<string> GetPlatformAsync()
    {
        JsonElement? value = await EvaluateAsync("navigator.platform || \"\"").ConfigureAwait(false);
        if (value.HasValue && value.Value.ValueKind == JsonValueKind.String)
        {
            return value.Value.GetString() ?? string.Empty;
        }
        return string.Empty;
    }

    /// <summary>Inspect selector geometry, visibility, editability, and hit-target status.</summary>
    public async Task<ElementTargetInfo> ResolveSelectorTargetAsync(string selector)
    {
        string selJson = JsonSerializer.Serialize(selector);
        string expr = $$"""
            (() => {
              const vw = window.innerWidth || document.documentElement.clientWidth || 0;
              const vh = window.innerHeight || document.documentElement.clientHeight || 0;
              const el = document.querySelector({{selJson}});
              if (!el) {
                return {
                  found: false, visible: false, editable: false, inViewport: false,
                  centerHit: false, tagName: "", rect: null, viewportWidth: vw, viewportHeight: vh
                };
              }
              const r = el.getBoundingClientRect();
              const cs = window.getComputedStyle(el);
              const visible =
                r.width > 0 && r.height > 0 &&
                cs.visibility !== "hidden" && cs.display !== "none" && parseFloat(cs.opacity || "1") > 0;
              const tag = (el.tagName || "").toUpperCase();
              const editable = tag === "INPUT" || tag === "TEXTAREA" || el.isContentEditable === true;
              const cx = r.left + r.width / 2;
              const cy = r.top + r.height / 2;
              const inViewport = cx >= 0 && cx <= vw && cy >= 0 && cy <= vh;
              let centerHit = false;
              if (visible && inViewport) {
                const hit = document.elementFromPoint(cx, cy);
                centerHit = hit === el || (hit !== null && (el.contains(hit) || hit.contains(el)));
              }
              return {
                found: true, visible, editable, inViewport, centerHit, tagName: tag,
                rect: { x: r.left, y: r.top, width: r.width, height: r.height },
                viewportWidth: vw, viewportHeight: vh
              };
            })()
            """;

        JsonElement? val = await EvaluateAsync(expr).ConfigureAwait(false);
        if (!val.HasValue || val.Value.ValueKind != JsonValueKind.Object)
        {
            return new ElementTargetInfo(false, false, false, false, false, string.Empty, null, 0, 0);
        }

        JsonElement obj = val.Value;
        BoundingBox? rect = null;
        if (obj.TryGetProperty("rect", out JsonElement rectElem) && rectElem.ValueKind == JsonValueKind.Object)
        {
            rect = new BoundingBox(
                rectElem.GetProperty("x").GetDouble(),
                rectElem.GetProperty("y").GetDouble(),
                rectElem.GetProperty("width").GetDouble(),
                rectElem.GetProperty("height").GetDouble());
        }

        return new ElementTargetInfo(
            Found: obj.GetProperty("found").GetBoolean(),
            Visible: obj.GetProperty("visible").GetBoolean(),
            Editable: obj.GetProperty("editable").GetBoolean(),
            InViewport: obj.GetProperty("inViewport").GetBoolean(),
            CenterHit: obj.GetProperty("centerHit").GetBoolean(),
            TagName: obj.GetProperty("tagName").GetString() ?? string.Empty,
            Rect: rect,
            ViewportWidth: obj.GetProperty("viewportWidth").GetDouble(),
            ViewportHeight: obj.GetProperty("viewportHeight").GetDouble());
    }

    /// <summary>Verify whether viewport coordinate <c>(x, y)</c> hits <paramref name="selector"/>.</summary>
    public async Task<bool> HitTestAsync(double x, double y, string selector)
    {
        string selJson = JsonSerializer.Serialize(selector);
        string xStr = x.ToString(CultureInfo.InvariantCulture);
        string yStr = y.ToString(CultureInfo.InvariantCulture);
        string expr = $$"""
            (() => {
              const el = document.querySelector({{selJson}});
              if (!el) return false;
              const hit = document.elementFromPoint({{xStr}}, {{yStr}});
              return hit === el || (hit !== null && (el.contains(hit) || hit.contains(el)));
            })()
            """;

        JsonElement? val = await EvaluateAsync(expr).ConfigureAwait(false);
        return val.HasValue && val.Value.ValueKind == JsonValueKind.True;
    }

    /// <summary>Compute vertical wheel delta needed to scroll an offscreen target comfortably into view.</summary>
    public static double ComputeScrollDelta(ElementTargetInfo target)
    {
        if (!target.Rect.HasValue || target.InViewport)
        {
            return 0.0;
        }
        double desiredCenterY = target.ViewportHeight * 0.45;
        double elementCenterY = target.Rect.Value.Y + target.Rect.Value.Height / 2.0;
        return Math.Round(elementCenterY - desiredCenterY);
    }

    public async ValueTask DisposeAsync()
    {
        if (_ownsSession && _cdp is not null)
        {
            try
            {
                await _cdp.DetachAsync().ConfigureAwait(false);
            }
            catch
            {
                // Best-effort CDP session detach.
            }
            _cdp = null;
        }
        _contextId = null;
    }
}
