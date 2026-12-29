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
        bright.append((9, 9))  # Every saturated pixel counts.
        metrics = analyze_frame(make_frame(10, 10, bright), 10, 10, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 17 / 100)

    def test_isolated_pixels(self):
        frame = make_frame(5, 5, [(0, 0), (2, 2), (4, 4)])
        metrics = analyze_frame(frame, 5, 5, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 3 / 25)

    def test_sum_blobs(self):
        bright = [(0, 0), (1, 0), (2, 0), (3, 0)]  # Size 4.
        bright += [(5 + x, 5 + y) for y in range(3) for x in range(3)]  # Size 9.
        metrics = analyze_frame(make_frame(10, 10, bright), 10, 10, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 13 / 100)

    def test_row_wrap(self):
        frame = make_frame(4, 4, [(3, 0), (0, 1)])
        metrics = analyze_frame(frame, 4, 4, 235)
        self.assertAlmostEqual(metrics.blob_ratio, 2 / 16)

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
            pixel_luma=235, rise=0.005, cooldown_seconds=60.0
        )

    def test_jump(self):
        self.assertTrue(
            self.thresholds.is_jump(FrameMetrics(blob_ratio=0.02), 0.0)
        )

    def test_small_rise(self):
        self.assertFalse(
            self.thresholds.is_jump(FrameMetrics(blob_ratio=0.02), 0.017)
        )

    def test_rise_ok(self):
        self.assertTrue(
            self.thresholds.is_jump(FrameMetrics(blob_ratio=0.01), 0.004)
        )

    def test_fall_no_jump(self):
        self.assertFalse(
            self.thresholds.is_jump(FrameMetrics(blob_ratio=0.01), 0.02)
        )


class GlareDetectorTests(unittest.TestCase):
    def setUp(self):
        self.thresholds = GlareThresholds(
            pixel_luma=235, rise=0.005, cooldown_seconds=0.0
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

    def test_first_frame_baseline(self):
        self.assertIsNone(self.detector.update(FrameMetrics(0.03), 0.0))
        self.assertEqual(self.detector.last_rise, 0.0)
        self.assertIsNone(self.detector.update(FrameMetrics(0.03), 1.0))
        event = self.detector.update(FrameMetrics(0.04), 2.0)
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
        self.assertIsNone(events[0])  # Baseline.
        self.assertIsNotNone(events[1])
        assert events[1] is not None
        self.assertEqual(events[1].state, EventState.ON)
        self.assertIsNotNone(events[2])
        assert events[2] is not None
        self.assertEqual(events[2].state, EventState.OFF)
        self.assertIsNone(events[3])

    def test_cooldown_blocks(self):
        thresholds = GlareThresholds(
            pixel_luma=235, rise=0.005, cooldown_seconds=60.0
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
        self.detector.update(FrameMetrics(0.0), 0.0)  # Baseline.
        self.detector.update(FrameMetrics(0.03), 1.0)  # ON.
        event = self.detector.reset()
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.kind, EventKind.GLARE_CLEARED)
        self.assertEqual(event.state, EventState.OFF)
        self.assertIsNone(self.detector.reset())
        # Reset clears baseline and cooldown: first frame is reference.
        self.assertIsNone(self.detector.update(FrameMetrics(0.03), 2.0))
        again = self.detector.update(FrameMetrics(0.04), 3.0)
        self.assertIsNotNone(again)
        assert again is not None
        self.assertEqual(again.state, EventState.ON)

    def test_soft_light_blob(self):
        # 5x5 patch at luma 190: visible soft lamp, below old 235 threshold.
        frame = make_frame(160, 90, [])
        data = bytearray(frame)
        for y in range(20, 25):
            for x in range(20, 25):
                data[y * 160 + x] = 190
        metrics = analyze_frame(bytes(data), 160, 90, pixel_threshold=180)
        self.assertEqual(round(metrics.blob_ratio * 14400), 25)
        detector = GlareDetector(
            GlareThresholds(
                pixel_luma=180, rise=0.001, cooldown_seconds=60.0
            )
        )
        dark = FrameMetrics(blob_ratio=0.0)
        self.assertIsNone(detector.update(dark, 0.0))
        event = detector.update(metrics, 1.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.state, EventState.ON)
        off = detector.update(metrics, 2.0)
        self.assertIsNotNone(off)
        assert off is not None
        self.assertEqual(off.state, EventState.OFF)

    def test_last_rise(self):
        self.assertEqual(self.detector.last_rise, 0.0)
        self.detector.update(FrameMetrics(0.0), 0.0)
        self.assertAlmostEqual(self.detector.last_rise, 0.0)
        self.detector.update(FrameMetrics(0.03), 1.0)
        self.assertAlmostEqual(self.detector.last_rise, 0.03)
        self.detector.update(FrameMetrics(0.034), 2.0)
        self.assertAlmostEqual(self.detector.last_rise, 0.004)
        self.detector.update(FrameMetrics(0.02), 3.0)
        self.assertAlmostEqual(self.detector.last_rise, -0.014)
        self.detector.reset()
        self.assertEqual(self.detector.last_rise, 0.0)

    def test_time_regression(self):
        self.detector.update(FrameMetrics(0.03), 5.0)
        with self.assertRaises(ValueError):
            self.detector.update(FrameMetrics(0.0), 4.0)


if __name__ == "__main__":
    unittest.main()
