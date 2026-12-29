import unittest

from lightsentinel.detector import (
    EventKind,
    EventState,
    FrameMetrics,
    GlareDetector,
    GlareThresholds,
    analyze_frame,
)


def make_frame(width, height, bright):
    data = bytearray(width * height)
    for x, y in bright:
        data[y * width + x] = 255
    return bytes(data)


class AnalyzeFrameTests(unittest.TestCase):
    def test_no_bright_pixels(self):
        metrics = analyze_frame(bytes(16), 4, 4, pixel_threshold=235)
        self.assertEqual(metrics.blob_ratio, 0.0)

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
        metrics = analyze_frame(bytes([234, 235, 0, 0]), 2, 2, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 1 / 4)

    def test_invalid_size(self):
        with self.assertRaises(ValueError):
            analyze_frame(b"", 4, 4, 235)
        with self.assertRaises(ValueError):
            analyze_frame(bytes(4), 0, 4, 235)


class GlareThresholdsTests(unittest.TestCase):
    def setUp(self):
        self.thresholds = GlareThresholds(
            pixel_luma=235, min_blob=0.005, rise=0.005
        )

    def test_jump(self):
        self.assertTrue(
            self.thresholds.is_jump(FrameMetrics(blob_ratio=0.02), 0.0)
        )

    def test_small_blob(self):
        self.assertFalse(
            self.thresholds.is_jump(FrameMetrics(blob_ratio=0.004), 0.0)
        )

    def test_small_rise(self):
        self.assertFalse(
            self.thresholds.is_jump(FrameMetrics(blob_ratio=0.02), 0.017)
        )

    def test_rise_ok(self):
        self.assertTrue(
            self.thresholds.is_jump(FrameMetrics(blob_ratio=0.01), 0.004)
        )


class GlareDetectorTests(unittest.TestCase):
    def setUp(self):
        self.thresholds = GlareThresholds(
            pixel_luma=235, min_blob=0.005, rise=0.005, cooldown_seconds=0.0
        )
        self.detector = GlareDetector(self.thresholds)

    def test_flash_pulse(self):
        frames = [
            FrameMetrics(blob_ratio=0.0),
            FrameMetrics(blob_ratio=0.03),
            FrameMetrics(blob_ratio=0.034),
            FrameMetrics(blob_ratio=0.02),
            FrameMetrics(blob_ratio=0.0),
        ]
        events = [
            self.detector.update(metrics, float(step))
            for step, metrics in enumerate(frames)
        ]
        self.assertIsNone(events[0])
        on = events[1]
        self.assertIsNotNone(on)
        assert on is not None
        self.assertEqual(on.kind, EventKind.GLARE_DETECTED)
        self.assertEqual(on.state, EventState.ON)
        off = events[2]
        self.assertIsNotNone(off)
        assert off is not None
        self.assertEqual(off.kind, EventKind.GLARE_CLEARED)
        self.assertEqual(off.state, EventState.OFF)
        self.assertIsNone(events[3])
        self.assertIsNone(events[4])

    def test_first_frame_jump(self):
        event = self.detector.update(FrameMetrics(blob_ratio=0.03), 0.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)

    def test_slow_ramp_no_trigger(self):
        for step in range(1, 20):
            metrics = FrameMetrics(blob_ratio=step * 0.001)
            self.assertIsNone(self.detector.update(metrics, float(step)))

    def test_small_noise(self):
        for step, value in enumerate((0.0, 0.001, 0.004, 0.0, 0.004)):
            metrics = FrameMetrics(value)
            self.assertIsNone(self.detector.update(metrics, float(step)))

    def test_second_flash(self):
        values = [0.0, 0.03, 0.03, 0.0, 0.03]
        events = [
            self.detector.update(FrameMetrics(value), float(step))
            for step, value in enumerate(values)
        ]
        assert events[1] is not None
        assert events[2] is not None
        assert events[4] is not None
        self.assertEqual(events[1].state, EventState.ON)
        self.assertEqual(events[2].state, EventState.OFF)
        self.assertIsNone(events[3])
        self.assertEqual(events[4].state, EventState.ON)

    def test_pulse_next_frame(self):
        metrics = [
            FrameMetrics(0.01),
            FrameMetrics(0.02),
            FrameMetrics(0.02),
            FrameMetrics(0.02),
        ]
        events = [
            self.detector.update(item, float(step))
            for step, item in enumerate(metrics)
        ]
        self.assertIsNotNone(events[0])
        self.assertIsNotNone(events[1])
        assert events[1] is not None
        self.assertEqual(events[1].state, EventState.OFF)
        self.assertIsNone(events[2])
        self.assertIsNone(events[3])

    def test_cooldown_blocks(self):
        thresholds = GlareThresholds(
            pixel_luma=235, min_blob=0.005, rise=0.005, cooldown_seconds=60.0
        )
        detector = GlareDetector(thresholds)
        times = [0.0, 1.0, 2.0, 3.0, 4.0, 60.0, 61.0]
        values = [0.0, 0.03, 0.034, 0.0, 0.03, 0.0, 0.03]
        events = [
            detector.update(FrameMetrics(value), moment)
            for moment, value in zip(times, values)
        ]
        self.assertIsNotNone(events[1])
        self.assertIsNotNone(events[2])
        self.assertIsNone(events[4])  # Cooldown active.
        self.assertIsNotNone(events[6])  # Cooldown expired.
        assert events[6] is not None
        self.assertEqual(events[6].state, EventState.ON)

    def test_reset_emits_off(self):
        self.detector.update(FrameMetrics(0.03), 0.0)  # ON.
        event = self.detector.reset()
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.kind, EventKind.GLARE_CLEARED)
        self.assertEqual(event.state, EventState.OFF)
        self.assertIsNone(self.detector.reset())
        # Reset also clears cooldown.
        again = self.detector.update(FrameMetrics(0.03), 1.0)
        self.assertIsNotNone(again)
        assert again is not None
        self.assertEqual(again.state, EventState.ON)

    def test_time_regression(self):
        self.detector.update(FrameMetrics(0.03), 5.0)
        with self.assertRaises(ValueError):
            self.detector.update(FrameMetrics(0.0), 4.0)


if __name__ == "__main__":
    unittest.main()
