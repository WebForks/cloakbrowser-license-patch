import random
import unittest

from cloakbrowser_open.human import (
    HumanConfig,
    key_info,
    plan_click_timing,
    plan_mouse_move,
    plan_scroll,
    typing_schedule,
)


class TestHuman(unittest.TestCase):
    def test_mouse_move_stroke_endpoint_and_timing(self):
        cfg = HumanConfig(mouse_overshoot_chance=0.0)
        rng = random.Random(42)
        points = plan_mouse_move((10, 20), (240, 160), cfg=cfg, rng=rng)
        self.assertGreaterEqual(len(points), cfg.mouse_steps[0])
        self.assertEqual((round(points[-1][0]), round(points[-1][1])), (240, 160))
        for (x, y, dt) in points:
            self.assertGreater(dt, 0)
            self.assertTrue(0 <= x <= 400 and 0 <= y <= 400)
        # Consecutive points differ (no duplicate frames)
        for (x1, y1, _), (x2, y2, _) in zip(points, points[1:]):
            self.assertTrue((x1, y1) != (x2, y2))

    def test_mouse_short_move_noop(self):
        self.assertEqual(plan_mouse_move((5, 5), (5, 5)), [])

    def test_scroll_plan_sums_and_timing(self):
        cfg = HumanConfig()
        steps = plan_scroll(650, cfg=cfg, rng=random.Random(7))
        self.assertTrue(steps)
        self.assertAlmostEqual(sum(dy for dy, _ in steps), 650, places=2)
        self.assertTrue(all(dt > 0 for _, dt in steps))
        negative = plan_scroll(-200, cfg=cfg, rng=random.Random(8))
        self.assertAlmostEqual(sum(dy for dy, _ in negative), -200, places=2)

    def test_typing_schedule_shift_and_delays(self):
        cfg = HumanConfig(typing_pause_chance=0.0, mistype_chance=0.0)
        events = typing_schedule("A!", cfg=cfg, rng=random.Random(3))
        self.assertTrue(events)
        keys = [e.key for e in events]
        self.assertIn("Shift", keys)
        # Each character down is followed by an up
        downs = [e for e in events if e.action == "down"]
        ups = [e for e in events if e.action == "up"]
        self.assertGreaterEqual(len(ups), len(downs))
        self.assertTrue(all(e.delay_ms >= 0 for e in events))
        # Shift pressed before the shifted key
        first_shift = next(i for i, e in enumerate(events) if e.key == "Shift" and e.action == "down")
        self.assertTrue(any(e.action == "down" and e.key == "A" for e in events[first_shift:]))

    def test_key_info(self):
        key, code, vk, shift, text = key_info("!")
        self.assertEqual((key, code, vk, shift), ("!", "Digit1", 49, True))
        key, code, vk, shift, text = key_info("a")
        self.assertEqual((key, code, vk, shift), ("a", "KeyA", 65, False))
        key, code, vk, shift, text = key_info(" ")
        self.assertEqual((key, code, vk, shift), (" ", "Space", 32, False))

    def test_click_timing_positive(self):
        aim, hold = plan_click_timing(rng=random.Random(2))
        self.assertGreater(aim, 0)
        self.assertGreater(hold, 0)


if __name__ == "__main__":
    unittest.main()
