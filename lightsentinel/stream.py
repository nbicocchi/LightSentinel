"""RTSP frame capture driver: ffmpeg decodes, scales and emits gray frames."""

from __future__ import annotations

import collections
import logging
import queue
import subprocess
import threading
from dataclasses import dataclass
from enum import StrEnum

from .redact import redact_text

log = logging.getLogger(__name__)


class Transport(StrEnum):
    TCP = "tcp"
    UDP = "udp"


FFMPEG_BIN = "ffmpeg"
FFMPEG_LOGLEVEL = "error"
RAW_FORMAT = "rawvideo"
PIXEL_FORMAT = "gray"
STDOUT_PIPE = "pipe:1"
MICROS_PER_SECOND = 1_000_000
QUEUE_MAXSIZE = 2
STDERR_TAIL_LINES = 8
STDERR_LINE_MAX = 300
STOP_TIMEOUT_SECONDS = 2.0
FAILURE_TAIL_LINES = 3


@dataclass(frozen=True)
class StreamSettings:
    """RTSP capture parameters owned by the stream driver."""

    rtsp_url: str
    transport: Transport
    sample_fps: float
    width: int
    height: int
    stall_timeout_seconds: float


@dataclass(frozen=True)
class Frame:
    data: bytes  # width * height grayscale bytes


def _build_command(settings: StreamSettings) -> list[str]:
    video_filter = (
        f"fps={settings.sample_fps:g},"
        f"scale={settings.width}:{settings.height}:flags=bilinear,"
        f"format={PIXEL_FORMAT}"
    )
    timeout_us = int(settings.stall_timeout_seconds * MICROS_PER_SECOND)

    return [
        FFMPEG_BIN,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        FFMPEG_LOGLEVEL,
        "-rtsp_transport",
        settings.transport.value,
        "-timeout",
        str(timeout_us),
        "-i",
        settings.rtsp_url,
        "-an",
        "-sn",
        "-dn",
        "-vf",
        video_filter,
        "-f",
        RAW_FORMAT,
        "-pix_fmt",
        PIXEL_FORMAT,
        STDOUT_PIPE,
    ]


class FrameSource:
    """ffmpeg subprocess plus reader threads; serves frames through a tiny queue."""

    def __init__(self, settings: StreamSettings) -> None:
        self._settings = settings
        self._frame_size = settings.width * settings.height
        self._proc: subprocess.Popen[bytes] | None = None
        self._queue: queue.Queue[Frame] | None = None
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._stderr_tail: collections.deque[str] = collections.deque(
            maxlen=STDERR_TAIL_LINES
        )
        self._stderr_lock = threading.Lock()

    def start(self) -> None:
        if self._proc is not None:
            raise RuntimeError("FrameSource already started")

        self._queue = queue.Queue(maxsize=QUEUE_MAXSIZE)
        log.debug(
            "Starting ffmpeg: transport=%s fps=%g size=%sx%s",
            self._settings.transport.value,
            self._settings.sample_fps,
            self._settings.width,
            self._settings.height,
        )
        self._proc = subprocess.Popen(
            _build_command(self._settings),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        self._reader = threading.Thread(
            target=self._read_frames, name="ffmpeg-stdout", daemon=True
        )
        self._stderr_reader = threading.Thread(
            target=self._read_stderr, name="ffmpeg-stderr", daemon=True
        )
        self._reader.start()
        self._stderr_reader.start()

    def _read_exact(self, stream, size: int) -> bytes | None:
        buffer = bytearray()
        while len(buffer) < size:
            chunk = stream.read(size - len(buffer))
            if not chunk:
                return None
            buffer.extend(chunk)
        return bytes(buffer)

    def _enqueue(self, frame: Frame) -> None:
        try:
            self._queue.put_nowait(frame)
            return
        except queue.Full:
            pass

        # Drop the oldest frame: only the latest one matters.
        try:
            self._queue.get_nowait()
        except queue.Empty:
            pass
        try:
            self._queue.put_nowait(frame)
        except queue.Full:
            pass

    def _read_frames(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        stdout = self._proc.stdout
        try:
            while True:
                data = self._read_exact(stdout, self._frame_size)
                if data is None:
                    break
                self._enqueue(Frame(data))
        except (OSError, ValueError):
            # Pipe closed during stop.
            pass

    def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        stderr = self._proc.stderr
        try:
            for raw_line in iter(stderr.readline, b""):
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                line = redact_text(line)
                if len(line) > STDERR_LINE_MAX:
                    line = line[:STDERR_LINE_MAX] + "..."
                with self._stderr_lock:
                    self._stderr_tail.append(line)
                log.debug("ffmpeg: %s", line)
        except (OSError, ValueError):
            pass

    def get_frame(self, timeout: float) -> Frame | None:
        if self._queue is None:
            return None
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def failure_details(self) -> str:
        """Readable ffmpeg exit reason, without URL credentials."""
        if self._proc is None:
            return "ffmpeg not started"
        with self._stderr_lock:
            tail = list(self._stderr_tail)
        parts = [f"exit code={self._proc.poll()}"]
        if tail:
            parts.append("last error: " + " | ".join(tail[-FAILURE_TAIL_LINES:]))
        return "; ".join(parts)

    def stop(self) -> None:
        proc = self._proc
        if proc is None:
            return

        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=STOP_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:  # pragma: no cover
                    log.warning("ffmpeg did not exit after SIGKILL")

        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        for thread in (self._reader, self._stderr_reader):
            if thread is not None and thread.is_alive():
                thread.join(timeout=STOP_TIMEOUT_SECONDS)

        self._proc = None
        self._reader = None
        self._stderr_reader = None
        self._queue = None
