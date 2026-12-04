"""Live Vision: непрерывный фоновый захват экрана.

Даёт ассистенту «зрение в реальном времени» при работе с окнами и кодом.
"""
import threading, time, base64, io, logging
from collections import deque
from typing import Optional

log = logging.getLogger(__name__)


class LiveVision:
    """Фоновый захват видеопотока экрана."""

    def __init__(self, fps: int = 2, width: int = 640, monitor: int = 1, max_frames: int = 4) -> None:
        self.fps = fps
        self.width = width
        self.monitor = monitor
        self._frames: deque[bytes] = deque(maxlen=max_frames)
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """Запускает фоновый захват. True если mss доступен."""
        try:
            import mss  # noqa: F401
        except ImportError:
            log.warning("mss не установлен — live vision недоступен")
            return False
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True, name="LiveVision")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None

    def vision_enabled(self) -> bool:
        return self._running

    def latest_frame_b64(self) -> str | None:
        with self._lock:
            if not self._frames:
                return None
            return base64.b64encode(self._frames[-1]).decode("ascii")

    def latest_frame_bytes(self) -> bytes | None:
        with self._lock:
            return self._frames[-1] if self._frames else None

    def _capture_loop(self) -> None:
        import mss
        from PIL import Image
        interval = 1.0 / max(1, self.fps)
        with mss.mss() as sct:
            try:
                mon = sct.monitors[self.monitor]
            except IndexError:
                mon = sct.monitors[1]
            while self._running:
                t0 = time.time()
                try:
                    raw = sct.grab(mon)
                    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                    # Масштабируем к целевой ширине
                    if img.width > self.width:
                        ratio = self.width / img.width
                        img = img.resize((self.width, int(img.height * ratio)), Image.LANCZOS)
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=70)
                    jpeg = buf.getvalue()
                    with self._lock:
                        self._frames.append(jpeg)
                except Exception as exc:
                    log.debug("vision capture failed: %s", exc)
                elapsed = time.time() - t0
                sleep_for = max(0.0, interval - elapsed)
                if sleep_for > 0:
                    time.sleep(sleep_for)
