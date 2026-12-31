namespace CloakBrowserOpen.Human;

public readonly record struct MousePoint(double X, double Y, double DelayMs);

public readonly record struct ClickTiming(double AimDelayMs, double HoldMs);

public readonly record struct BoundingBox(double X, double Y, double Width, double Height);

/// <summary>
/// Cubic Bezier + Fitts' law mouse trajectory planner with overshoot and click
/// timing matching <c>cloakbrowser_open/human.py</c>.
/// </summary>
public static class HumanMouse
{
    private static double EaseInOutCubic(double t)
    {
        if (t < 0.5)
        {
            return 4.0 * t * t * t;
        }
        return 1.0 - Math.Pow(-2.0 * t + 2.0, 3.0) / 2.0;
    }

    private static (double X, double Y) CubicBezier(
        (double X, double Y) p0,
        (double X, double Y) p1,
        (double X, double Y) p2,
        (double X, double Y) p3,
        double t)
    {
        double u = 1.0 - t;
        double uu = u * u;
        double uuu = uu * u;
        double tt = t * t;
        double ttt = tt * t;
        double x = uuu * p0.X + 3.0 * uu * t * p1.X + 3.0 * u * tt * p2.X + ttt * p3.X;
        double y = uuu * p0.Y + 3.0 * uu * t * p1.Y + 3.0 * u * tt * p2.Y + ttt * p3.Y;
        return (x, y);
    }

    /// <summary>Plan a single pointer stroke from <paramref name="start"/> to <paramref name="end"/>.</summary>
    public static List<MousePoint> PlanMouseStroke(
        (double X, double Y) start,
        (double X, double Y) end,
        HumanConfig? cfg = null,
        Random? rng = null)
    {
        cfg ??= HumanConfigFactory.Default;
        rng ??= Random.Shared;

        double sx = start.X;
        double sy = start.Y;
        double ex = end.X;
        double ey = end.Y;
        double dist = double.Hypot(ex - sx, ey - sy);
        if (dist < 0.5)
        {
            return new List<MousePoint>();
        }

        double totalMs = HumanMath.LognormalMs(
            rng,
            120.0 + 95.0 * Math.Log2(1.0 + dist / 8.0),
            0.28,
            33.0,
            1400.0);
        int steps = (int)Math.Round(totalMs / 16.6);
        steps = Math.Max(cfg.MouseSteps.Min, Math.Min(cfg.MouseSteps.Max, steps));
        steps = Math.Max(1, steps);

        double dx = ex - sx;
        double dy = ey - sy;
        double px = -dy / dist;
        double py = dx / dist;
        double curvature = HumanMath.Uniform(rng, -0.16, 0.16) * dist;
        double bend2 = curvature * HumanMath.Uniform(rng, 0.2, 1.1);
        var cp1 = (sx + dx * 0.25 + px * curvature, sy + dy * 0.25 + py * curvature);
        var cp2 = (sx + dx * 0.72 + px * bend2, sy + dy * 0.72 + py * bend2);

        double peak = HumanMath.Uniform(rng, 0.24, 0.38);
        double k = Math.Log(0.5) / Math.Log(peak);
        double wobbleAmp = Math.Min(cfg.MouseWobblePx, dist * 0.015) * HumanMath.Uniform(rng, -1.0, 1.0);
        double waves = HumanMath.Uniform(rng, 0.5, 1.4);
        double phase = HumanMath.Uniform(rng, 0.0, Math.PI);

        var points = new List<MousePoint>(steps);
        double lastX = sx;
        double lastY = sy;
        double prevT = 0.0;

        for (int i = 1; i <= steps; i++)
        {
            double t = 1.0;
            double x;
            double y;

            if (i == steps)
            {
                x = Math.Round(ex);
                y = Math.Round(ey);
                if (x == lastX && y == lastY && points.Count > 0)
                {
                    MousePoint prev = points[^1];
                    points[^1] = new MousePoint(x, y, prev.DelayMs + (1.0 - prevT) * totalMs);
                    break;
                }
                if (x == lastX && y == lastY)
                {
                    break;
                }
            }
            else
            {
                double jitter = HumanMath.Uniform(rng, -0.18, 0.18);
                t = HumanMath.Clamp((i + jitter) / steps, 0.0, 1.0);
                double progressT = EaseInOutCubic(t);
                double u = progressT > 0.0 ? Math.Pow(progressT, k) : 0.0;
                double p = peak < 0.5 ? EaseInOutCubic(u) : 3.0 * u * u - 2.0 * u * u * u;
                var (bx, by) = CubicBezier((sx, sy), cp1, cp2, (ex, ey), p);
                double w = wobbleAmp * Math.Sin(Math.PI * t) * Math.Sin(phase + 2.0 * Math.PI * waves * t);
                x = Math.Round(bx - py * w);
                y = Math.Round(by + px * w);
                if (x == lastX && y == lastY)
                {
                    continue;
                }
            }

            double dtMs = Math.Max(1.0, (t - prevT) * totalMs);
            prevT = t;
            points.Add(new MousePoint(x, y, dtMs));
            lastX = x;
            lastY = y;
        }

        return points;
    }

    /// <summary>Plan a pointer move, optionally overshooting slightly then correcting onto the target.</summary>
    public static List<MousePoint> PlanMouseMove(
        (double X, double Y) start,
        (double X, double Y) end,
        HumanConfig? cfg = null,
        Random? rng = null)
    {
        cfg ??= HumanConfigFactory.Default;
        rng ??= Random.Shared;

        double dist = double.Hypot(end.X - start.X, end.Y - start.Y);
        if (dist < 0.5)
        {
            return new List<MousePoint>();
        }

        if (dist > 40.0 && rng.NextDouble() < cfg.MouseOvershootChance)
        {
            double angle = Math.Atan2(end.Y - start.Y, end.X - start.X) + HumanMath.Uniform(rng, -0.22, 0.22);
            double magnitude = dist * HumanMath.Uniform(rng, 0.01, 0.04) + HumanMath.RandRange(rng, cfg.MouseOvershootPx);
            if (rng.NextDouble() < 0.3)
            {
                magnitude = -magnitude;
            }
            double mx = Math.Round(end.X + Math.Cos(angle) * magnitude);
            double my = Math.Round(end.Y + Math.Sin(angle) * magnitude);

            List<MousePoint> first = PlanMouseStroke(start, (mx, my), cfg, rng);
            double pause = HumanMath.Uniform(rng, 35.0, 120.0);
            List<MousePoint> correction = PlanMouseStroke((mx, my), end, cfg, rng);
            if (first.Count > 0 && correction.Count > 0)
            {
                MousePoint c0 = correction[0];
                correction[0] = new MousePoint(c0.X, c0.Y, c0.DelayMs + pause);
                first.AddRange(correction);
                return first;
            }
        }

        return PlanMouseStroke(start, end, cfg, rng);
    }

    /// <summary>Return pre-click aim settle delay and button hold duration.</summary>
    public static ClickTiming PlanClickTiming(HumanConfig? cfg = null, Random? rng = null)
    {
        cfg ??= HumanConfigFactory.Default;
        rng ??= Random.Shared;

        double aim = HumanMath.LognormalMs(rng, HumanMath.RandRange(rng, cfg.ClickAimMs), 0.35, 15.0, 500.0);
        double hold = HumanMath.LognormalMs(rng, HumanMath.RandRange(rng, cfg.ClickHoldMs), 0.35, 20.0, 350.0);
        return new ClickTiming(aim, hold);
    }

    /// <summary>Pick an organic off-center interior click point within <paramref name="box"/>.</summary>
    public static (double X, double Y) PickTargetPoint(BoundingBox box, Random? rng = null)
    {
        rng ??= Random.Shared;
        double rx = HumanMath.Clamp(0.5 + HumanMath.Gauss(rng, 0.0, 0.14), 0.2, 0.8);
        double ry = HumanMath.Clamp(0.5 + HumanMath.Gauss(rng, 0.0, 0.14), 0.2, 0.8);
        return (Math.Round(box.X + box.Width * rx), Math.Round(box.Y + box.Height * ry));
    }

    /// <summary>
    /// Build an ordered list of candidate click points inside <paramref name="box"/>.
    /// The first point follows natural human aim bias; the remaining points spread
    /// across quadrants and edges so actionability checks can retry when a point is occluded.
    /// </summary>
    public static List<(double X, double Y)> BuildCandidatePoints(
        BoundingBox box,
        Random? rng = null,
        int attempts = 6)
    {
        rng ??= Random.Shared;
        int count = Math.Max(1, attempts);
        var points = new List<(double X, double Y)>(count);

        (double firstX, double firstY) = PickTargetPoint(box, rng);
        points.Add((
            HumanMath.Clamp(firstX, box.X, box.X + box.Width),
            HumanMath.Clamp(firstY, box.Y, box.Y + box.Height)));

        (double Qx, double Qy)[] fallbackFractions =
        [
            (0.20, 0.25),
            (0.80, 0.75),
            (0.80, 0.25),
            (0.20, 0.75),
            (0.50, 0.50),
            (0.15, 0.50),
            (0.85, 0.50),
            (0.50, 0.15),
            (0.50, 0.85),
        ];

        foreach ((double qx, double qy) in fallbackFractions)
        {
            if (points.Count >= count)
            {
                break;
            }
            double jx = HumanMath.Clamp(qx + HumanMath.Uniform(rng, -0.04, 0.04), 0.05, 0.95);
            double jy = HumanMath.Clamp(qy + HumanMath.Uniform(rng, -0.04, 0.04), 0.05, 0.95);
            double px = Math.Round(box.X + box.Width * jx, 2);
            double py = Math.Round(box.Y + box.Height * jy, 2);
            points.Add((
                HumanMath.Clamp(px, box.X, box.X + box.Width),
                HumanMath.Clamp(py, box.Y, box.Y + box.Height)));
        }

        while (points.Count < count)
        {
            double fx = HumanMath.Uniform(rng, 0.10, 0.90);
            double fy = HumanMath.Uniform(rng, 0.10, 0.90);
            double px = Math.Round(box.X + box.Width * fx, 2);
            double py = Math.Round(box.Y + box.Height * fy, 2);
            points.Add((
                HumanMath.Clamp(px, box.X, box.X + box.Width),
                HumanMath.Clamp(py, box.Y, box.Y + box.Height)));
        }

        return points;
    }
}
