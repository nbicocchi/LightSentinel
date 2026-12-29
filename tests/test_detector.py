import unittest

from lightsentinel.detector import (
    EventKind,
    EventState,
    FrameMetrics,
    GlareDetector,
    GlareThresholds,
    analyze_frame,
)


class AnalyzeFrameTests(unittest.TestCase):
    def test_mean_and_ratio(self):
        metrics = analyze_frame(bytes([0, 235, 236, 100]), pixel_threshold=235)
        self.assertAlmostEqual(metrics.mean_luma, 571 / 4)
        self.assertAlmostEqual(metrics.bright_ratio, 0.5)

    def test_below_threshold(self):
        metrics = analyze_frame(bytes([10, 20, 30, 40]), pixel_threshold=235)
        self.assertEqual(metrics.mean_luma, 25.0)
        self.assertEqual(metrics.bright_ratio, 0.0)

    def test_zero_threshold(self):
        metrics = analyze_frame(bytes([0, 0, 255]), pixel_threshold=0)
        self.assertEqual(metrics.bright_ratio, 1.0)

    def test_empty_frame_rejected(self):
        with self.assertRaises(ValueError):
            analyze_frame(b"", pixel_threshold=235)


class GlareThresholdsTests(unittest.TestCase):
    def setUp(self):
        self.thresholds = GlareThresholds(
            mean_luma=160.0, pixel_luma=235, bright_ratio=0.20
        )

    def test_mean_triggers(self):
        metrics = FrameMetrics(mean_luma=160.0, bright_ratio=0.0)
        self.assertTrue(self.thresholds.is_glare(metrics))

    def test_ratio_triggers(self):
        metrics = FrameMetrics(mean_luma=40.0, bright_ratio=0.20)
        self.assertTrue(self.thresholds.is_glare(metrics))

    def test_below_both(self):
        metrics = FrameMetrics(mean_luma=159.9, bright_ratio=0.1999)
        self.assertFalse(self.thresholds.is_glare(metrics))


class GlareDetectorTests(unittest.TestCase):
    def setUp(self):
        self.thresholds = GlareThresholds(
            mean_luma=160.0, pixel_luma=235, bright_ratio=0.20
        )

    @staticmethod
    def bright() -> FrameMetrics:
        return FrameMetrics(mean_luma=200.0, bright_ratio=0.5)

    @staticmethod
    def normal() -> FrameMetrics:
        return FrameMetrics(mean_luma=45.0, bright_ratio=0.0)

    def test_on_hysteresis(self):
        detector = GlareDetector(self.thresholds, on_seconds=2.0, off_seconds=5.0)
        self.assertIsNone(detector.update(self.bright(), 0.0))
        self.assertIsNone(detector.update(self.bright(), 1.0))
        event = detector.update(self.bright(), 2.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)
        self.assertEqual(event.kind, EventKind.GLARE_DETECTED)
        self.assertEqual(event.metrics, self.bright())
        # No duplicate event while glare persists.
        self.assertIsNone(detector.update(self.bright(), 3.0))

    def test_transient_ignored(self):
        detector = GlareDetector(self.thresholds, on_seconds=2.0, off_seconds=5.0)
        self.assertIsNone(detector.update(self.bright(), 0.0))
        self.assertIsNone(detector.update(self.normal(), 1.0))  # Reset timer.
        self.assertIsNone(detector.update(self.bright(), 2.0))
        self.assertIsNone(detector.update(self.bright(), 3.9))
        event = detector.update(self.bright(), 4.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_off_hysteresis(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=5.0)
        event = detector.update(self.bright(), 0.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

        for moment in (1.0, 2.0, 3.0, 4.0, 5.0):
            self.assertIsNone(detector.update(self.normal(), moment))

        event = detector.update(self.normal(), 6.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.OFF)
        self.assertEqual(event.kind, EventKind.GLARE_CLEARED)
        self.assertIsNone(detector.update(self.normal(), 7.0))

    def test_flicker_resets(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=5.0)
        detector.update(self.bright(), 0.0)
        self.assertIsNone(detector.update(self.normal(), 1.0))
        self.assertIsNone(detector.update(self.normal(), 2.0))
        self.assertIsNone(detector.update(self.bright(), 3.0))  # Reset clear timer.

        for moment in (4.0, 5.0, 6.0, 7.0, 8.0):
            self.assertIsNone(detector.update(self.normal(), moment))

        event = detector.update(self.normal(), 9.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.OFF)

    def test_zero_delay(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=0.0)
        on = detector.update(self.bright(), 0.0)
        self.assertIsNotNone(on)
        assert on is not None
        self.assertEqual(on.state, EventState.ON)

        off = detector.update(self.normal(), 1.0)
        self.assertIsNotNone(off)
        assert off is not None
        self.assertEqual(off.state, EventState.OFF)

    def test_gap_resets_timer(self):
        detector = GlareDetector(
            self.thresholds, on_seconds=2.0, off_seconds=5.0, max_gap_seconds=3.0
        )
        self.assertIsNone(detector.update(self.bright(), 0.0))
        # 10s gap: timer restarts at 10, not at 0.
        self.assertIsNone(detector.update(self.bright(), 10.0))
        self.assertIsNone(detector.update(self.bright(), 11.9))
        event = detector.update(self.bright(), 12.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_gap_keeps_state(self):
        detector = GlareDetector(
            self.thresholds, on_seconds=0.0, off_seconds=5.0, max_gap_seconds=3.0
        )
        detector.update(self.bright(), 0.0)
        self.assertIsNone(detector.update(self.normal(), 1.0))
        # Gap: clear timer restarts at 20.
        self.assertIsNone(detector.update(self.normal(), 20.0))

        for moment in (21.0, 22.0, 23.0, 24.0):
            self.assertIsNone(detector.update(self.normal(), moment))

        event = detector.update(self.normal(), 25.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.OFF)

    def test_reset_clears(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=0.0)
        detector.update(self.bright(), 0.0)
        detector.reset()
        # Would emit OFF immediately if reset had not cleared glare state.
        self.assertIsNone(detector.update(self.normal(), 1.0))
        event = detector.update(self.bright(), 2.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_time_regression(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=0.0)
        detector.update(self.bright(), 5.0)
        with self.assertRaises(ValueError):
            detector.update(self.normal(), 4.0)


if __name__ == "__main__":
    unittest.main()
