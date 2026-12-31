namespace CloakBrowserOpen.Human;

/// <summary>Predefined timing/trajectory presets for humanized input.</summary>
public enum HumanPreset
{
    Default,
    Careful,
}

/// <summary>
/// Timing and trajectory parameters for humanized mouse, keyboard, and scroll
/// planners. Defaults match <c>cloakbrowser_open/human.py</c>.
/// </summary>
public sealed record HumanConfig
{
    // Keyboard
    public double TypingDelayMs { get; init; } = 150.0;
    public double TypingSpread { get; init; } = 0.48;
    public (double Min, double Max) KeyHoldMs { get; init; } = (55.0, 165.0);
    public (double Min, double Max) ShiftDownMs { get; init; } = (45.0, 160.0);
    public (double Min, double Max) ShiftUpMs { get; init; } = (-45.0, 25.0);
    public double TypingPauseChance { get; init; } = 0.12;
    public (double Min, double Max) TypingPauseMs { get; init; } = (280.0, 900.0);
    public double MistypeChance { get; init; } = 0.0;

    // Mouse
    public (int Min, int Max) MouseSteps { get; init; } = (12, 34);
    public double MouseWobblePx { get; init; } = 2.0;
    public double MouseOvershootChance { get; init; } = 0.10;
    public (double Min, double Max) MouseOvershootPx { get; init; } = (1.0, 8.0);
    public (double Min, double Max) ClickHoldMs { get; init; } = (45.0, 135.0);
    public (double Min, double Max) ClickAimMs { get; init; } = (40.0, 180.0);

    // Scroll
    public double ScrollNotchPx { get; init; } = 100.0;
    public (double Min, double Max) ScrollPauseMs { get; init; } = (25.0, 95.0);
    public (int Min, int Max) ScrollAccelNotches { get; init; } = (2, 5);
    public (double Min, double Max) ScrollSettleMs { get; init; } = (80.0, 220.0);
}

/// <summary>Factory for resolving <see cref="HumanPreset"/> into <see cref="HumanConfig"/>.</summary>
public static class HumanConfigFactory
{
    public static HumanConfig Default { get; } = new();

    public static HumanConfig Careful { get; } = new()
    {
        TypingDelayMs = 195.0,
        TypingSpread = 0.52,
        KeyHoldMs = (65.0, 185.0),
        TypingPauseChance = 0.18,
        TypingPauseMs = (350.0, 1150.0),
        MistypeChance = 0.02,
        MouseSteps = (16, 42),
        MouseWobblePx = 2.4,
        MouseOvershootChance = 0.15,
        ClickHoldMs = (60.0, 155.0),
        ClickAimMs = (70.0, 230.0),
        ScrollPauseMs = (35.0, 120.0),
        ScrollSettleMs = (120.0, 280.0),
    };

    public static HumanConfig Resolve(HumanPreset preset = HumanPreset.Default, HumanConfig? custom = null)
    {
        if (custom is not null)
        {
            return custom;
        }
        return preset == HumanPreset.Careful ? Careful : Default;
    }
}

internal static class HumanMath
{
    public static double Clamp(double value, double lo, double hi) =>
        Math.Max(lo, Math.Min(hi, value));

    public static double Uniform(Random rng, double lo, double hi) =>
        lo + (hi - lo) * rng.NextDouble();

    public static double RandRange(Random rng, (double Min, double Max) range) =>
        Uniform(rng, range.Min, range.Max);

    public static double Gauss(Random rng, double mean = 0.0, double stdDev = 1.0)
    {
        double u1 = 1.0 - rng.NextDouble();
        double u2 = 1.0 - rng.NextDouble();
        double z0 = Math.Sqrt(-2.0 * Math.Log(u1)) * Math.Cos(2.0 * Math.PI * u2);
        return mean + z0 * stdDev;
    }

    public static double LognormalMs(Random rng, double median, double sigma, double lo, double hi)
    {
        double val = median * Math.Exp(Gauss(rng, 0.0, sigma));
        return Clamp(val, lo, hi);
    }
}
