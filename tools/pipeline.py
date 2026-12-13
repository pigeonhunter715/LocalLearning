"""Recognize complete speech segments during transfer. Publish only after final verification."""

import subprocess
import threading

from settings import SETTINGS


class Speech:
    """A bounded pipe provides backpressure without a second copy of the download."""

    def __init__(self, expected_ms):
        self.expected = expected_ms
        self.proc = None
        self.thread = None
        self.failed = False
        self.decoded = 0
        self.rows = []
        self.complete = False

    def __enter__(self):
        return self

    def progress(self, elapsed):
        if elapsed > min(self.expected + 3000, SETTINGS.search.max_clip_seconds * 1000 + 1000):
            raise ValueError("提前解码超过时长限制")
        self.decoded = elapsed

    def recognize(self):
        try:
            from engines import asr, detect
            from inference import require_memory
            from ingestion import timed
            from model_keys import KEYS

            model = None
            for a, b, audio in detect(self.proc.stdout, progress=self.progress):
                if self.failed:
                    break
                if model is None:
                    require_memory(SETTINGS.models.asr_ram_mib)
                    model = asr()
                text = model(audio)
                if text:
                    self.rows.append(timed("speech", a, b, text, KEYS.audio))
                    if len(self.rows) == 1 or len(self.rows) % 30 == 0:
                        print(f"下载期间已转写 {len(self.rows)} 段，等待校验", flush=True)
            self.complete = self.proc.wait(timeout=10) == 0
        except Exception:
            # A non-seekable decoder may stop early. The regular file pass remains authoritative.
            self.stop()

    def stop(self):
        self.failed = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()

    def feed(self, chunk):
        if self.failed:
            return
        try:
            if self.proc is None:
                # A trailing moov box needs seeking. A partially resumed transfer is never fed.
                if chunk[4:8] == b"ftyp" and (
                    b"moov" not in chunk or 0 <= chunk.find(b"mdat") < chunk.find(b"moov")
                ):
                    self.failed = True
                    return
                cmd = [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-xerror",
                    "-nostdin",
                    "-protocol_whitelist",
                    "pipe",
                    "-format_whitelist",
                    "mov,matroska,webm,mp3,ogg,wav,flac",
                    "-i",
                    "pipe:0",
                    "-map",
                    "0:a:0",
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-f",
                    "s16le",
                    "pipe:1",
                ]
                self.proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
                )
                self.thread = threading.Thread(target=self.recognize, daemon=True)
                self.thread.start()
            self.proc.stdin.write(chunk)
        except (OSError, ValueError):
            self.stop()

    def __exit__(self, exc_type, exc, tb):
        if not self.proc:
            return
        if exc_type:
            self.stop()
        try:
            self.proc.stdin.close()
        except OSError:
            self.stop()
        self.thread.join(timeout=90)
        if self.thread.is_alive():
            self.stop()
            self.thread.join(timeout=5)
        self.proc.wait(timeout=5)
        self.proc.stdout.close()

    def verified(self, duration_ms=None):
        actual = duration_ms or self.expected
        if not self.failed and self.complete and self.rows and abs(self.decoded - actual) <= 1000:
            print(f"校验通过，复用下载期间的 {len(self.rows)} 段转写", flush=True)
            return self.rows
        return []
