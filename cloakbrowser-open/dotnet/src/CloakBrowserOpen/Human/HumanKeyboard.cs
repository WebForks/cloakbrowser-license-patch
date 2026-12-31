namespace CloakBrowserOpen.Human;

public sealed record KeyEvent(
    string Action,
    string Key,
    string Code,
    int Vk,
    bool Shift,
    double DelayMs,
    string Text = "");

public sealed record KeyInfo(
    string Key,
    string Code,
    int Vk,
    bool NeedsShift,
    string Text);

/// <summary>
/// Humanized keyboard planner: log-normal cadence, Shift rollover/symbols,
/// nearby-key mistype + Backspace correction, and US virtual key codes.
/// </summary>
public static class HumanKeyboard
{
    public static readonly IReadOnlySet<char> ShiftSymbols =
        new HashSet<char>("~!@#$%^&*()_+{}|:\"<>?");

    public static readonly IReadOnlyDictionary<char, string> NearbyKeys =
        new Dictionary<char, string>
        {
            ['a'] = "sqwz", ['b'] = "vghn", ['c'] = "xdfv", ['d'] = "sfecx", ['e'] = "wrsdf",
            ['f'] = "dgrtcv", ['g'] = "fhtyb", ['h'] = "gjybn", ['i'] = "ujko", ['j'] = "hkunm",
            ['k'] = "jloi", ['l'] = "kop", ['m'] = "njk", ['n'] = "bhjm", ['o'] = "iklp",
            ['p'] = "ol", ['q'] = "wa", ['r'] = "edft", ['s'] = "awedxz", ['t'] = "rfgy",
            ['u'] = "yhji", ['v'] = "cfgb", ['w'] = "qase", ['x'] = "zsdc", ['y'] = "tghu",
            ['z'] = "asx",
        };

    private static readonly Dictionary<char, (string Code, int Vk)> BaseKeycodes = new()
    {
        ['1'] = ("Digit1", 49), ['2'] = ("Digit2", 50), ['3'] = ("Digit3", 51),
        ['4'] = ("Digit4", 52), ['5'] = ("Digit5", 53), ['6'] = ("Digit6", 54),
        ['7'] = ("Digit7", 55), ['8'] = ("Digit8", 56), ['9'] = ("Digit9", 57),
        ['0'] = ("Digit0", 48), ['-'] = ("Minus", 189), ['='] = ("Equal", 187),
        ['['] = ("BracketLeft", 219), [']'] = ("BracketRight", 221),
        ['\\'] = ("Backslash", 220), [';'] = ("Semicolon", 186),
        ['\''] = ("Quote", 222), [','] = ("Comma", 188), ['.'] = ("Period", 190),
        ['/'] = ("Slash", 191), ['`'] = ("Backquote", 192),
    };

    private static readonly Dictionary<char, char> ShiftBase = new()
    {
        ['~'] = '`', ['!'] = '1', ['@'] = '2', ['#'] = '3', ['$'] = '4', ['%'] = '5', ['^'] = '6',
        ['&'] = '7', ['*'] = '8', ['('] = '9', [')'] = '0', ['_'] = '-', ['+'] = '=', ['{'] = '[',
        ['}'] = ']', ['|'] = '\\', [':'] = ';', ['"'] = '\'', ['<'] = ',', ['>'] = '.', ['?'] = '/',
    };

    /// <summary>Return US-layout key metadata for <paramref name="ch"/>.</summary>
    public static KeyInfo GetKeyInfo(char ch)
    {
        if (ch == ' ') return new KeyInfo(" ", "Space", 32, false, " ");
        if (ch == '\n') return new KeyInfo("Enter", "Enter", 13, false, "\r");
        if (ch == '\t') return new KeyInfo("Tab", "Tab", 9, false, "\t");
        if (ch == '\b') return new KeyInfo("Backspace", "Backspace", 8, false, "");

        char baseChar = ShiftBase.TryGetValue(ch, out char mapped) ? mapped : ch;
        bool needsShift = ShiftSymbols.Contains(ch) || char.IsAsciiLetterUpper(ch);

        string code;
        int vk;
        if (char.IsAsciiLetter(baseChar))
        {
            char upper = char.ToUpperInvariant(baseChar);
            code = $"Key{upper}";
            vk = upper;
        }
        else if (BaseKeycodes.TryGetValue(baseChar, out var pair))
        {
            code = pair.Code;
            vk = pair.Vk;
        }
        else
        {
            code = string.Empty;
            vk = 0;
        }

        string key = needsShift ? ch.ToString() : baseChar.ToString();
        return new KeyInfo(key, code, vk, needsShift, ch.ToString());
    }

    private static List<KeyEvent> KeyDownUp(
        char ch,
        double holdMs,
        double shiftGapMs = 0.0,
        double shiftReleaseOffsetMs = 0.0)
    {
        KeyInfo info = GetKeyInfo(ch);
        var events = new List<KeyEvent>(4);

        if (info.NeedsShift)
        {
            events.Add(new KeyEvent("down", "Shift", "ShiftLeft", 16, true, 0.0));
        }

        events.Add(new KeyEvent(
            "down",
            info.Key,
            info.Code,
            info.Vk,
            info.NeedsShift,
            info.NeedsShift ? shiftGapMs : 0.0,
            info.NeedsShift ? ch.ToString() : info.Text));

        if (info.NeedsShift && shiftReleaseOffsetMs < 0.0)
        {
            double shiftUpWait = Math.Max(5.0, holdMs + shiftReleaseOffsetMs);
            double keyUpWait = Math.Max(1.0, holdMs - shiftUpWait);
            events.Add(new KeyEvent("up", "Shift", "ShiftLeft", 16, false, shiftUpWait));
            events.Add(new KeyEvent("up", info.Key, info.Code, info.Vk, false, keyUpWait));
        }
        else
        {
            events.Add(new KeyEvent("up", info.Key, info.Code, info.Vk, info.NeedsShift, holdMs));
            if (info.NeedsShift)
            {
                events.Add(new KeyEvent(
                    "up", "Shift", "ShiftLeft", 16, false, Math.Max(0.0, shiftReleaseOffsetMs)));
            }
        }

        return events;
    }

    /// <summary>Generate a timed key-down / key-up schedule for typing <paramref name="text"/>.</summary>
    public static List<KeyEvent> PlanTypingSchedule(
        string text,
        HumanConfig? cfg = null,
        Random? rng = null)
    {
        cfg ??= HumanConfigFactory.Default;
        rng ??= Random.Shared;

        var events = new List<KeyEvent>(text.Length * 2);
        char? prevChar = null;

        foreach (char ch in text)
        {
            if (events.Count > 0 &&
                rng.NextDouble() < cfg.TypingPauseChance * (prevChar == ' ' ? 1.0 : 0.1))
            {
                double pause = HumanMath.RandRange(rng, cfg.TypingPauseMs);
                KeyEvent last = events[^1];
                events[^1] = last with { DelayMs = last.DelayMs + pause };
            }

            char lower = char.ToLowerInvariant(ch);
            if (cfg.MistypeChance > 0.0 &&
                NearbyKeys.TryGetValue(lower, out string? neighbors) &&
                rng.NextDouble() < cfg.MistypeChance)
            {
                char wrong = neighbors[rng.Next(neighbors.Length)];
                if (char.IsAsciiLetterUpper(ch))
                {
                    wrong = char.ToUpperInvariant(wrong);
                }
                events.AddRange(KeyDownUp(wrong, HumanMath.RandRange(rng, cfg.KeyHoldMs)));
                if (events.Count > 0)
                {
                    double notice = HumanMath.Uniform(rng, 90.0, 320.0);
                    KeyEvent last = events[^1];
                    events[^1] = last with { DelayMs = last.DelayMs + notice };
                }
                events.AddRange(KeyDownUp('\b', HumanMath.Uniform(rng, 35.0, 90.0)));
            }

            double hold = HumanMath.LognormalMs(
                rng,
                (cfg.KeyHoldMs.Min + cfg.KeyHoldMs.Max) / 2.0,
                0.32,
                cfg.KeyHoldMs.Min,
                cfg.KeyHoldMs.Max);

            bool needsShift = ShiftSymbols.Contains(ch) || char.IsAsciiLetterUpper(ch);
            double shiftDelay = needsShift
                ? HumanMath.LognormalMs(
                    rng,
                    (cfg.ShiftDownMs.Min + cfg.ShiftDownMs.Max) / 2.0,
                    0.35,
                    cfg.ShiftDownMs.Min,
                    cfg.ShiftDownMs.Max)
                : 0.0;
            double shiftUpOffset = needsShift ? HumanMath.RandRange(rng, cfg.ShiftUpMs) : 0.0;

            double gap = prevChar.HasValue
                ? HumanMath.LognormalMs(rng, cfg.TypingDelayMs, cfg.TypingSpread, 35.0, 650.0)
                : HumanMath.LognormalMs(rng, cfg.TypingDelayMs, 0.25, 60.0, 300.0);

            List<KeyEvent> chunk = KeyDownUp(ch, hold, shiftDelay, shiftUpOffset);
            if (chunk.Count > 0)
            {
                chunk[0] = chunk[0] with { DelayMs = gap };
            }
            events.AddRange(chunk);
            prevChar = ch;
        }

        return events;
    }
}
