import unittest

from lightsentinel.config import Transport
from lightsentinel.stream import StreamSettings, _build_command


class BuildCommandTests(unittest.TestCase):
    def test_command_contains_options(self):
        settings = StreamSettings(
            rtsp_url="rtsp://camera.local/stream",
            transport=Transport.UDP,
            sample_fps=0.5,
            width=160,
            height=90,
            stall_timeout_seconds=15.0,
        )
        command = _build_command(settings)

        self.assertEqual(command[0], "ffmpeg")
        self.assertIn("udp", command)
        self.assertIn("15000000", command)
        self.assertEqual(
            command[command.index("-vf") + 1],
            "fps=0.5,scale=160:90:flags=bilinear,format=rgb24",
        )
        self.assertEqual(command[-1], "pipe:1")


if __name__ == "__main__":
    unittest.main()
