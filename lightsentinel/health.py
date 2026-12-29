"""Heartbeat file shared by the app and the Docker healthcheck."""

from __future__ import annotations

import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

HEARTBEAT_PATH = Path("/tmp/lightsentinel-heartbeat")
MAX_AGE_SECONDS = 90.0


def touch_heartbeat(path: Path = HEARTBEAT_PATH) -> None:
    """Update heartbeat mtime; failures are non-fatal."""
    try:
        path.write_text(str(time.time()), encoding="ascii")
    except OSError as exc:
        log.debug("Cannot update heartbeat %s: %s", path, exc)


def is_healthy(path: Path = HEARTBEAT_PATH, *, now: float | None = None) -> bool:
    """True when the heartbeat exists and is younger than MAX_AGE_SECONDS."""
    current = time.time() if now is None else now
    try:
        return current - path.stat().st_mtime < MAX_AGE_SECONDS
    except OSError:
        return False


def main() -> int:
    return 0 if is_healthy() else 1


if __name__ == "__main__":
    raise SystemExit(main())
