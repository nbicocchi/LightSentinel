import unittest

from lightsentinel.detector import (
    EventKind,
    EventState,
    FrameMetrics,
    GlareDetector,
    GlareThresholds,
    analyze_frame,
)


def make_frame(width, height, bright=(), color=()):
    data = bytearray(width * height * 3)
    for x, y in bright:
        offset = (y * width + x) * 3
        data[offset : offset + 3] = b"\xff\xff\xff"
    for x, y in color:
        offset = (y * width + x) * 3
        data[offset : offset + 3] = bytes((0, 255, 0))
    return bytes(data)


class AnalyzeFrameTests(unittest.TestCase):
    def test_no_bright_pixels(self):
        metrics = analyze_frame(bytes(16 * 3), 4, 4, pixel_threshold=235)
        self.assertEqual(metrics.blob_ratio, 0.0)
        self.assertEqual(metrics.color_ratio, 0.0)

    def test_single_block(self):
        bright = [(x, y) for y in range(2, 6) for x in range(2, 6)]
        bright.append((9, 9))  # Isolated pixel does not join the blob.
        metrics = analyze_frame(make_frame(10, 10, bright), 10, 10, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 16 / 100)

    def test_isolated_pixels(self):
        frame = make_frame(5, 5, [(0, 0), (2, 2), (4, 4)])
        metrics = analyze_frame(frame, 5, 5, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 1 / 25)

    def test_largest_wins(self):
        bright = [(0, 0), (1, 0), (2, 0), (3, 0)]  # Size 4.
        bright += [(5 + x, 5 + y) for y in range(3) for x in range(3)]  # Size 9.
        metrics = analyze_frame(make_frame(10, 10, bright), 10, 10, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 9 / 100)

    def test_row_wrap(self):
        # Row end (0,3) must not connect to next row start (1,0).
        frame = make_frame(4, 4, [(3, 0), (0, 1)])
        metrics = analyze_frame(frame, 4, 4, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 1 / 16)

    def test_threshold_edge(self):
        frame = bytes(
            [234, 234, 234, 235, 235, 235, 0, 0, 0, 0, 0, 0]
        )
        metrics = analyze_frame(frame, 2, 2, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 1 / 4)

    def test_color_ratio(self):
        frame = make_frame(5, 5, color=[(x, 0) for x in range(5)])
        metrics = analyze_frame(frame, 5, 5, 235)
        self.assertAlmostEqual(metrics.color_ratio, 5 / 25)
        self.assertEqual(metrics.blob_ratio, 0.0)

    def test_invalid_size(self):
        with self.assertRaises(ValueError):
            analyze_frame(b"", 4, 4, 235)
        with self.assertRaises(ValueError):
            analyze_frame(bytes(4), 0, 4, 235)


class GlareThresholdsTests(unittest.TestCase):
    def setUp(self):
        self.thresholds = GlareThresholds(pixel_luma=235, blob_ratio=0.01)

    def test_at_threshold(self):
        self.assertTrue(self.thresholds.is_glare(FrameMetrics(blob_ratio=0.01)))

    def test_below_threshold(self):
        self.assertFalse(self.thresholds.is_glare(FrameMetrics(blob_ratio=0.0099)))

    def test_color_frame_rejected(self):
        metrics = FrameMetrics(blob_ratio=0.5, color_ratio=0.11)
        self.assertFalse(self.thresholds.is_glare(metrics))

    def test_mono_accepted(self):
        metrics = FrameMetrics(blob_ratio=0.5, color_ratio=0.019)
        self.assertTrue(self.thresholds.is_glare(metrics))


class GlareDetectorTests(unittest.TestCase):
    def setUp(self):
        self.thresholds = GlareThresholds(pixel_luma=235, blob_ratio=0.01)

    @staticmethod
    def bright() -> FrameMetrics:
        return FrameMetrics(blob_ratio=0.5)

    @staticmethod
    def normal() -> FrameMetrics:
        return FrameMetrics(blob_ratio=0.0)

    def test_on_hysteresis(self):
        detector = GlareDetector(self.thresholds, on_seconds=2.0, off_seconds=1.0)
        self.assertIsNone(detector.update(self.bright(), 0.0))
        self.assertIsNone(detector.update(self.bright(), 1.0))
        event = detector.update(self.bright(), 2.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)
        self.assertEqual(event.kind, EventKind.GLARE_DETECTED)
        self.assertEqual(event.metrics, self.bright())

    def test_no_blob_no_trigger(self):
        detector = GlareDetector(self.thresholds, on_seconds=2.0, off_seconds=1.0)
        for moment in (0.0, 1.0, 2.0, 3.0, 4.0):
            self.assertIsNone(detector.update(self.normal(), moment))

    def test_color_frame_no_trigger(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=1.0)
        day = FrameMetrics(blob_ratio=0.5, color_ratio=0.11)
        for moment in (0.0, 1.0, 2.0, 3.0):
            self.assertIsNone(detector.update(day, moment))

    def test_transient_ignored(self):
        detector = GlareDetector(self.thresholds, on_seconds=2.0, off_seconds=1.0)
        self.assertIsNone(detector.update(self.bright(), 0.0))
        self.assertIsNone(detector.update(self.normal(), 1.0))  # Reset timer.
        self.assertIsNone(detector.update(self.bright(), 2.0))
        self.assertIsNone(detector.update(self.bright(), 3.9))
        event = detector.update(self.bright(), 4.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_auto_off(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=1.0)
        on = detector.update(self.bright(), 0.0)
        self.assertIsNotNone(on)
        self.assertIsNone(detector.update(self.bright(), 0.5))
        off = detector.update(self.bright(), 1.0)
        self.assertIsNotNone(off)
        assert off is not None
        self.assertEqual(off.state, EventState.OFF)
        self.assertEqual(off.kind, EventKind.GLARE_CLEARED)

    def test_latch_until_clear(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=1.0)
        detector.update(self.bright(), 0.0)  # ON.
        off = detector.update(self.bright(), 1.0)  # Auto OFF, blob persists.
        self.assertIsNotNone(off)
        self.assertIsNone(detector.update(self.bright(), 2.0))
        self.assertIsNone(detector.update(self.bright(), 3.0))
        self.assertIsNone(detector.update(self.normal(), 4.0))  # Clear latch.
        event = detector.update(self.bright(), 5.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_latch_blocks_repeat(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=1.0)
        detector.update(self.bright(), 0.0)
        detector.update(self.bright(), 1.0)  # OFF, latched.
        for moment in (2.0, 3.0, 4.0, 5.0):
            self.assertIsNone(detector.update(self.bright(), moment))

    def test_pulse_ends_normal(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=2.0)
        detector.update(self.bright(), 0.0)  # ON.
        self.assertIsNone(detector.update(self.normal(), 1.0))
        off = detector.update(self.normal(), 2.0)
        self.assertIsNotNone(off)
        event = detector.update(self.bright(), 3.0)
        self.assertIsNotNone(event)  # Not latched after normal expiry.
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_zero_delay(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=0.0)
        on = detector.update(self.bright(), 0.0)
        self.assertIsNotNone(on)
        off = detector.update(self.bright(), 1.0)
        self.assertIsNotNone(off)
        assert off is not None
        self.assertEqual(off.state, EventState.OFF)

    def test_gap_resets_timer(self):
        detector = GlareDetector(
            self.thresholds, on_seconds=2.0, off_seconds=1.0, max_gap_seconds=3.0
        )
        self.assertIsNone(detector.update(self.bright(), 0.0))
        # 10s gap: candidate timer restarts at 10, not at 0.
        self.assertIsNone(detector.update(self.bright(), 10.0))
        self.assertIsNone(detector.update(self.bright(), 11.9))
        event = detector.update(self.bright(), 12.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_gap_ends_pulse(self):
        detector = GlareDetector(
            self.thresholds, on_seconds=0.0, off_seconds=5.0, max_gap_seconds=3.0
        )
        detector.update(self.bright(), 0.0)  # ON.
        off = detector.update(self.normal(), 20.0)
        self.assertIsNotNone(off)
        assert off is not None
        self.assertEqual(off.state, EventState.OFF)
        event = detector.update(self.bright(), 21.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_reset_emits_off(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=5.0)
        detector.update(self.bright(), 0.0)  # ON.
        event = detector.reset()
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.kind, EventKind.GLARE_CLEARED)
        self.assertEqual(event.state, EventState.OFF)
        self.assertIsNone(detector.reset())

    def test_time_regression(self):
        detector = GlareDetector(self.thresholds, on_seconds=0.0, off_seconds=0.0)
        detector.update(self.bright(), 5.0)
        with self.assertRaises(ValueError):
            detector.update(self.normal(), 4.0)


if __name__ == "__main__":
    unittest.main()
