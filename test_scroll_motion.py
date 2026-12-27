import unittest

from scroll_motion import ScrollMotion


class ScrollMotionTests(unittest.TestCase):
    def test_vertical_sign_and_native_quantization(self):
        motion = ScrollMotion(momentum=False)
        motion.begin(0.0, (100, 100))
        events = motion.update(0.1, (100, 35))
        self.assertEqual(events, [("v", 120)])
        self.assertTrue(motion.active)
        self.assertEqual(motion.end(0.11), [])
        self.assertFalse(motion.active)

    def test_horizontal_axis_lock_ignores_vertical_drift(self):
        motion = ScrollMotion(momentum=False)
        motion.begin(0.0, (0, 0))
        motion.update(0.1, (40, 12))
        events = motion.update(0.2, (80, 30))
        self.assertTrue(events)
        self.assertTrue(all(axis == "h" and delta > 0 for axis, delta in events))

    def test_natural_direction_reverses_both_axes(self):
        motion = ScrollMotion(natural=True, momentum=False)
        motion.begin(0.0, (0, 100))
        self.assertEqual(motion.update(0.1, (0, 35)), [("v", -120)])

    def test_fractional_movement_accumulates(self):
        motion = ScrollMotion(momentum=False)
        motion.begin(0.0, (0, 100))
        self.assertEqual(motion.update(0.1, (0, 70)), [])
        self.assertEqual(motion.update(0.2, (0, 40)), [("v", 120)])

    def test_fast_swipe_scrolls_faster(self):
        slow = ScrollMotion(momentum=False)
        fast = ScrollMotion(momentum=False)
        slow.begin(0.0, (0, 200))
        fast.begin(0.0, (0, 200))
        slow_events = slow.update(1.0, (0, 80))
        fast_events = fast.update(0.05, (0, 80))
        self.assertGreater(fast_events[0][1], slow_events[0][1])

    def test_tap_emits_middle_only_on_end(self):
        motion = ScrollMotion()
        motion.begin(1.0, (20, 30))
        self.assertEqual(motion.update(1.1, (22, 31)), [])
        self.assertEqual(motion.end(1.12), [("middle", 0)])
        self.assertFalse(motion.active)

    def test_zoom_tap_does_not_emit_middle(self):
        motion = ScrollMotion()
        motion.begin(1.0, (20, 30), zoom=True)
        self.assertEqual(motion.end(1.1), [])

    def test_returning_to_start_is_not_a_tap(self):
        motion = ScrollMotion(momentum=False)
        motion.begin(0.0, (0, 0))
        motion.update(0.1, (10, 0))
        motion.update(0.2, (0, 0))
        self.assertEqual(motion.end(0.21), [])

    def test_initial_jitter_does_not_lock_axis_or_start_inertia(self):
        motion = ScrollMotion()
        motion.begin(0.0, (0, 0))
        motion.update(0.01, (3, 2))
        motion.update(0.02, (0, 0))
        self.assertIsNone(motion._axis)
        motion.end(0.03)
        self.assertFalse(motion.inertia)

    def test_tiny_update_interval_has_bounded_velocity(self):
        motion = ScrollMotion()
        motion.begin(0.0, (0, 100))
        motion.update(0.000001, (0, 0))
        self.assertLessEqual(abs(motion._velocity), motion._MAX_VELOCITY)

    def test_moved_gesture_is_not_a_tap(self):
        motion = ScrollMotion(momentum=False)
        motion.begin(0.0, (0, 0))
        motion.update(0.1, (0, 20))
        self.assertEqual(motion.end(0.11), [])

    def test_release_starts_decaying_momentum_and_quickly_stops(self):
        motion = ScrollMotion()
        motion.begin(0.0, (0, 400))
        motion.update(0.02, (0, 300))
        motion.update(0.04, (0, 200))
        motion.end(0.05)
        self.assertTrue(motion.inertia)
        first = motion.tick(0.10)
        self.assertTrue(first)
        total = sum(abs(delta) for _, delta in first)
        now = 0.10
        for _ in range(30):
            now += 0.05
            total += sum(abs(delta) for _, delta in motion.tick(now))
        self.assertFalse(motion.inertia)
        self.assertLess(total, 5000)

    def test_zoom_forces_vertical_and_disables_momentum(self):
        motion = ScrollMotion()
        motion.begin(0.0, (10, 100), zoom=True)
        motion.update(0.02, (300, 30))
        self.assertEqual(motion._axis, "v")
        motion.end(0.03)
        self.assertFalse(motion.inertia)

    def test_reset_clears_active_and_inertia(self):
        motion = ScrollMotion()
        motion.begin(0.0, (0, 200))
        motion.update(0.02, (0, 100))
        motion.end(0.03)
        motion.reset()
        self.assertFalse(motion.active)
        self.assertFalse(motion.inertia)
        self.assertEqual(motion.tick(1.0), [])


if __name__ == "__main__":
    unittest.main()
