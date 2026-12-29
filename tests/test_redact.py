import unittest

from lightsentinel.redact import redact_rtsp_url, redact_text


class RedactTests(unittest.TestCase):
    def test_url_credentials(self):
        self.assertEqual(
            redact_rtsp_url("rtsp://user:secret@camera.local:554/sub"),
            "rtsp://***@camera.local:554/sub",
        )

    def test_password_with_at_sign(self):
        self.assertEqual(
            redact_rtsp_url("rtsp://user:p@ss@camera.local/sub"),
            "rtsp://***@camera.local/sub",
        )

    def test_public_url_unchanged(self):
        url = "rtsp://camera.local:554/sub"
        self.assertEqual(redact_rtsp_url(url), url)

    def test_text_with_multiple_urls(self):
        text = "rtsp://u:p@host/a and rtsps://x:y@host/b failed"
        self.assertEqual(
            redact_text(text),
            "rtsp://***@host/a and rtsps://***@host/b failed",
        )


if __name__ == "__main__":
    unittest.main()
