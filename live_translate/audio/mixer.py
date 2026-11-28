"""Bộ trộn: tiếng dịch (mono) + tiếng gốc (stereo) -> khung phát. Không đụng API âm thanh nên test được."""
from __future__ import annotations

import collections
import threading

import numpy as np


class Fifo:
    """Hàng đợi mẫu float32 (1 chiều hoặc [n, kênh]), kéo ra theo số mẫu."""

    def __init__(self, channels: int = 1):
        self.channels = channels
        self.q: collections.deque[np.ndarray] = collections.deque()
        self.pos = 0
        self.n = 0

    def push(self, a: np.ndarray) -> None:
        if len(a):
            self.q.append(a)
            self.n += len(a)

    def pull(self, k: int) -> tuple[np.ndarray, int]:
        shape = (k,) if self.channels == 1 else (k, self.channels)
        out = np.zeros(shape, np.float32)
        i = 0
        while i < k and self.q:
            cur = self.q[0]
            t = min(k - i, len(cur) - self.pos)
            out[i:i + t] = cur[self.pos:self.pos + t]
            i += t
            self.pos += t
            if self.pos >= len(cur):
                self.q.popleft()
                self.pos = 0
        self.n -= i
        return out, i

    def drop(self, k: int) -> None:
        """Bỏ k mẫu cũ nhất."""
        k = min(k, self.n)
        while k > 0 and self.q:
            cur = self.q[0]
            t = min(k, len(cur) - self.pos)
            self.pos += t
            self.n -= t
            k -= t
            if self.pos >= len(cur):
                self.q.popleft()
                self.pos = 0

    def clear(self) -> None:
        self.q.clear()
        self.pos = 0
        self.n = 0


class Mixer:
    """Giữ 2 hàng đợi và trộn theo yêu cầu của thiết bị phát.

    - Tiếng dịch: phát nguyên, nhân `tts_volume * master`.
    - Tiếng gốc: nhỏ (`original_volume`), hạ thêm (`duck`) khi đang đọc bản dịch; tắt dịch thì phát 100 %.
    - Bù lệch đồng hồ giữa thiết bị thu và phát: kéo nhanh / chậm tối đa 0.5 % để giữ bộ đệm quanh mức đích.
    - Chế độ khớp hình: `set_delay(d)` giữ tiếng gốc lại thêm d giây (video cũng được extension giữ trễ chừng đó),
      để tiếng gốc, tiếng Việt và hình cùng khớp nhau.
    """

    TARGET = 0.06      # giây tiếng gốc giữ trong bộ đệm
    OVERFLOW = 0.30    # nhiều hơn mức này thì cắt thẳng về đích
    HANG = 0.35        # giữ hạ tiếng gốc thêm chừng này sau khi bản dịch dứt (tránh phập phồng)
    SLEW = 0.12        # giây để đổi gain hết thang

    def __init__(self, sr: int, channels: int = 2, original_volume: float = 0.2,
                 duck: float = 0.35, tts_volume: float = 1.0):
        self.sr = sr
        self.channels = channels
        self.original_volume = original_volume
        self.duck = duck
        self.tts_volume = tts_volume
        self.master = 1.0            # theo âm lượng hệ thống (cáp ảo)
        self.translate_on = True
        self.lock = threading.Lock()
        self.tts = Fifo(1)
        self.orig = Fifo(channels)
        self._gain = 0.0
        self._hang = 0
        self._primed = False
        self._frac = 0.0
        self.delay = 0.0             # giây giữ tiếng gốc lại thêm (chế độ khớp hình)
        self.underruns = 0
        self.trims = 0

    # ---- phía ghi ----
    def push_tts(self, pcm: np.ndarray) -> None:
        with self.lock:
            self.tts.push(np.ascontiguousarray(pcm, dtype=np.float32))

    def push_orig(self, block: np.ndarray) -> None:
        if block.ndim == 1:
            block = np.repeat(block[:, None], self.channels, axis=1)
        with self.lock:
            self.orig.push(np.ascontiguousarray(block, dtype=np.float32))
            if self.orig.n > (self.OVERFLOW + self.delay) * self.sr:
                self.orig.drop(self.orig.n - int((self.TARGET + self.delay) * self.sr))
                self.trims += 1

    def set_delay(self, seconds: float) -> None:
        """Giữ tiếng gốc lại thêm `seconds` giây. Tăng: im tới khi đệm đủ. Giảm: bỏ phần thừa, nghe tiếp ngay."""
        seconds = max(0.0, float(seconds))
        with self.lock:
            if seconds > self.delay + 0.01:
                self._primed = False
            elif seconds < self.delay - 0.01:
                extra = self.orig.n - int((self.TARGET + seconds) * self.sr)
                if extra > 0:
                    self.orig.drop(extra)
            self.delay = seconds

    def clear_tts(self) -> None:
        with self.lock:
            self.tts.clear()

    def tts_backlog(self) -> float:
        """Số giây bản dịch đang chờ phát."""
        with self.lock:
            return self.tts.n / self.sr

    # ---- phía đọc (gọi từ callback âm thanh) ----
    def _pull_orig(self, frames: int) -> np.ndarray:
        target = int((self.TARGET + self.delay) * self.sr)
        if not self._primed:
            if self.orig.n < target:
                return np.zeros((frames, self.channels), np.float32)
            self._primed = True
        err = (self.orig.n - target) / self.sr
        ratio = 1.0 + float(np.clip(err * 0.05, -0.005, 0.005))
        want = frames * ratio + self._frac
        k = int(want)
        self._frac = want - k
        data, got = self.orig.pull(k)
        if got < k:
            self._primed = False
            self.underruns += 1
        if k == frames:
            return data
        src = np.linspace(0.0, k - 1, frames, dtype=np.float32)
        i0 = np.floor(src).astype(np.int32)
        i1 = np.minimum(i0 + 1, k - 1)
        w = (src - i0)[:, None]
        return data[i0] * (1.0 - w) + data[i1] * w

    def render(self, frames: int) -> np.ndarray:
        with self.lock:
            tts, n_tts = self.tts.pull(frames)
            orig = self._pull_orig(frames)
            # Khoảng lặng chèn để chờ tới giờ hẹn (chế độ khớp hình) không tính là đang đọc: không hạ tiếng gốc.
            speaking = n_tts > 0 and float(np.abs(tts).max()) > 1e-4
            if speaking:
                self._hang = int(self.HANG * self.sr)
            else:
                self._hang = max(0, self._hang - frames)
            if not self.translate_on:
                target = 1.0
            else:
                target = self.original_volume * (self.duck if (speaking or self._hang > 0) else 1.0)
            g0 = self._gain
            step = frames / (self.SLEW * self.sr)
            g1 = g0 + float(np.clip(target - g0, -step, step))
            self._gain = g1
            tts_gain = self.tts_volume * self.master
        ramp = np.linspace(g0, g1, frames, dtype=np.float32)[:, None]
        out = orig * ramp
        if speaking:
            out += (tts * tts_gain)[:, None]
        np.clip(out, -1.0, 1.0, out=out)
        return out
