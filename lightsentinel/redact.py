"""Hide credentials in logs."""

from __future__ import annotations

import re

# Credentials in URLs such as rtsp://user:password@host:554/stream
_URL_CREDENTIALS_RE = re.compile(r"(rtsps?://)([^\s/]+)@")


def redact_rtsp_url(url: str) -> str:
    """Hide RTSP URL credentials (userinfo)."""
    return _URL_CREDENTIALS_RE.sub(r"\1***@", url)


def redact_text(text: str) -> str:
    """Hide RTSP URL credentials in arbitrary log text."""
    return _URL_CREDENTIALS_RE.sub(r"\1***@", text)
