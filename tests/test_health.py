import os
import tempfile
import time
import unittest
from pathlib import Path

from lightsentinel.health import MAX_AGE_SECONDS, is_healthy, touch_heartbeat


class HealthTests(unittest.TestCase):
    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "heartbeat"
            self.assertFalse(is_healthy(path))

    def test_fresh_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "heartbeat"
            touch_heartbeat(path)
            self.assertTrue(is_healthy(path))
            self.assertFalse(is_healthy(path, now=time.time() + MAX_AGE_SECONDS + 1))

    def test_stale_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "heartbeat"
            path.write_text("0", encoding="ascii")
            old = time.time() - MAX_AGE_SECONDS - 10
            os.utime(path, (old, old))
            self.assertFalse(is_healthy(path))


if __name__ == "__main__":
    unittest.main()
