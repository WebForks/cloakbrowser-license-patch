namespace CloakBrowserOpen.Human;

public readonly record struct ScrollNotch(double DeltaY, double DelayMs);

/// <summary>Notched wheel scroll planner matching <c>cloakbrowser_open/human.py</c>.</summary>
public static class HumanScroll
{
    /// <summary>Return timed wheel notches summing to <paramref name="deltaY"/>.</summary>
    public static List<ScrollNotch> PlanScroll(
        double deltaY,
        HumanConfig? cfg = null,
        Random? rng = null)
    {
        cfg ??= HumanConfigFactory.Default;
        rng ??= Random.Shared;

        if (deltaY == 0.0)
        {
            return new List<ScrollNotch>();
        }

        double sign = deltaY > 0.0 ? 1.0 : -1.0;
        double remaining = Math.Abs(deltaY);
        double notch = Math.Max(1.0, cfg.ScrollNotchPx);
        var rawSteps = new List<double>();

        while (remaining > 0.0)
        {
            double step = Math.Min(notch * HumanMath.Uniform(rng, 0.85, 1.15), remaining);
            rawSteps.Add(sign * step);
            remaining -= step;
        }

        int accel = Math.Max(1, rng.Next(cfg.ScrollAccelNotches.Min, cfg.ScrollAccelNotches.Max + 1));
        var result = new List<ScrollNotch>(rawSteps.Count);

        for (int i = 0; i < rawSteps.Count; i++)
        {
            double delay = i < accel
                ? HumanMath.Uniform(rng, cfg.ScrollPauseMs.Min * 0.7, cfg.ScrollPauseMs.Max * 0.7)
                : HumanMath.LognormalMs(
                    rng,
                    (cfg.ScrollPauseMs.Min + cfg.ScrollPauseMs.Max) / 2.0,
                    0.35,
                    cfg.ScrollPauseMs.Min / 2.0,
                    cfg.ScrollPauseMs.Max * 2.0);
            result.Add(new ScrollNotch(Math.Round(rawSteps[i], 2), delay));
        }

        if (result.Count > 0)
        {
            ScrollNotch last = result[^1];
            result[^1] = new ScrollNotch(
                last.DeltaY,
                last.DelayMs + HumanMath.RandRange(rng, cfg.ScrollSettleMs));
        }

        return result;
    }
}
