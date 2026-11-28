"""Vào / ra âm thanh thật (sounddevice + soundcard) và bản giả lập cho test."""
from __future__ import annotations

import threading
import time
import wave
from typing import Callable

import numpy as np

from ..log import log
from .mixer import Mixer

BlockFn = Callable[[np.ndarray], None]   # nhận block float32 [n, 2]


class Player:
    """Mở luồng phát ra tai nghe; callback kéo khung từ Mixer."""

    def __init__(self, mixer: Mixer, device_index: int):
        self.mixer = mixer
        self.device_index = device_index
        self.stream = None
        self.latency = 0.0

    def start(self) -> None:
        import sounddevice as sd
        self.stream = sd.OutputStream(
            device=self.device_index, samplerate=self.mixer.sr, channels=self.mixer.channels,
            dtype="float32", latency="low", callback=self._cb)
        self.stream.start()
        self.latency = float(self.stream.latency)

    def _cb(self, outdata, frames, timeinfo, status) -> None:
        outdata[:] = self.mixer.render(frames)

    def alive(self) -> bool:
        return self.stream is not None and self.stream.active

    def stop(self) -> None:
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None


class Capture:
    """Thu từ thiết bị thu thường (vd "CABLE Output") bằng sounddevice."""

    def __init__(self, device_index: int, sr: int, block: int, on_block: BlockFn):
        self.device_index = device_index
        self.sr = sr
        self.block = block
        self.on_block = on_block
        self.stream = None

    def start(self) -> None:
        import sounddevice as sd
        self.stream = sd.InputStream(
            device=self.device_index, samplerate=self.sr, channels=2, dtype="float32",
            blocksize=self.block, latency="low", callback=self._cb,
            extra_settings=sd.WasapiSettings(auto_convert=True))
        self.stream.start()

    def _cb(self, indata, frames, timeinfo, status) -> None:
        self.on_block(indata.copy())

    def alive(self) -> bool:
        return self.stream is not None and self.stream.active

    def stop(self) -> None:
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None


class LoopbackCapture:
    """Thu loopback của 1 loa (không cần cáp ảo) bằng soundcard. Loa đó phải KHÁC loa đang phát bản dịch."""

    def __init__(self, speaker_name: str, sr: int, block: int, on_block: BlockFn):
        self.name = speaker_name
        self.sr = sr
        self.block = block
        self.on_block = on_block
        self._stop = threading.Event()
        self._th: threading.Thread | None = None
        self._err: Exception | None = None

    def start(self) -> None:
        self._th = threading.Thread(target=self._run, name="loopback", daemon=True)
        self._th.start()

    def _run(self) -> None:
        try:
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)
            import soundcard as sc
            mic = next((m for m in sc.all_microphones(include_loopback=True)
                        if m.isloopback and self.name.lower() in m.name.lower()), None)
            if mic is None:
                raise RuntimeError(f"không thấy loopback của '{self.name}'")
            with mic.recorder(samplerate=self.sr, channels=2, blocksize=self.block) as rec:
                while not self._stop.is_set():
                    self.on_block(rec.record(numframes=self.block).astype(np.float32))
        except Exception as e:   # noqa: BLE001
            self._err = e
            log("ERR", f"thu loopback lỗi: {e}")

    def alive(self) -> bool:
        return self._th is not None and self._th.is_alive()

    def stop(self) -> None:
        self._stop.set()


# ---------------- giả lập (test, đo offline) ----------------
class FileCapture:
    """Đọc file WAV rồi đẩy block đúng nhịp thời gian thực, như đang thu thật."""

    def __init__(self, path: str, sr: int, block: int, on_block: BlockFn, speed: float = 1.0):
        self.path = path
        self.sr = sr
        self.block = block
        self.on_block = on_block
        self.speed = speed
        self.done = threading.Event()
        self._stop = threading.Event()
        self._th: threading.Thread | None = None

    def _load(self) -> np.ndarray:
        with wave.open(self.path, "rb") as w:
            sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
        if sw != 2:
            raise ValueError("chỉ nhận WAV 16-bit")
        x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
        x = x.reshape(-1, ch)
        if ch == 1:
            x = np.repeat(x, 2, axis=1)
        if sr != self.sr:
            import soxr
            x = soxr.resample(x, sr, self.sr).astype(np.float32)
        return x[:, :2]

    def start(self) -> None:
        self._th = threading.Thread(target=self._run, name="filecap", daemon=True)
        self._th.start()

    def _run(self) -> None:
        x = self._load()
        dt = self.block / self.sr / self.speed
        t = time.perf_counter()
        for i in range(0, len(x), self.block):
            if self._stop.is_set():
                break
            b = x[i:i + self.block]
            if len(b) < self.block:
                b = np.vstack([b, np.zeros((self.block - len(b), 2), np.float32)])
            self.on_block(b)
            t += dt
            d = t - time.perf_counter()
            if d > 0:
                time.sleep(d)
        self.done.set()

    def alive(self) -> bool:
        return True

    def stop(self) -> None:
        self._stop.set()


class WavSink:
    """Thay cho tai nghe: kéo khung từ Mixer đúng nhịp thật và ghi ra WAV."""

    def __init__(self, mixer: Mixer, path: str | None = None, block_ms: int = 10):
        self.mixer = mixer
        self.path = path
        self.block = int(mixer.sr * block_ms / 1000)
        self.latency = 0.0
        self.frames: list[np.ndarray] = []
        self._stop = threading.Event()
        self._th: threading.Thread | None = None

    def start(self) -> None:
        self._th = threading.Thread(target=self._run, name="wavsink", daemon=True)
        self._th.start()

    def _run(self) -> None:
        dt = self.block / self.mixer.sr
        t = time.perf_counter()
        while not self._stop.is_set():
            out = self.mixer.render(self.block)
            if self.path:
                self.frames.append(out.copy())
            t += dt
            d = t - time.perf_counter()
            if d > 0:
                time.sleep(d)

    def alive(self) -> bool:
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._th:
            self._th.join(timeout=1)
        if self.path and self.frames:
            from pathlib import Path
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            x = np.concatenate(self.frames)
            with wave.open(self.path, "wb") as w:
                w.setnchannels(x.shape[1])
                w.setsampwidth(2)
                w.setframerate(self.mixer.sr)
                w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
