"""Cao độ giọng người đang nói (F0), để chọn giọng đọc nam / nữ cho khớp với người trong video.

Cách làm: tự tương quan trên khung 64 ms, lấy đỉnh trong dải 70-350 Hz. Từng khung có thể sai (nhạc nền, phụ âm),
nên chỉ dùng TRUNG VỊ của nhiều khung trong đúng khoảng thời gian của mẩu câu.
"""
from __future__ import annotations

import collections
import threading

import numpy as np

WIN = 1024              # 64 ms @16 kHz
HOP = 512               # 32 ms
F_MIN, F_MAX = 70.0, 350.0
MALE_BELOW = 150.0      # trung vị thấp hơn mức này: giọng nam
FEMALE_ABOVE = 175.0    # cao hơn mức này: giọng nữ. Ở giữa: giữ nguyên lựa chọn trước
MIN_FRAMES = 8          # cần chừng này khung có giọng (~0.25 s) mới kết luận


def f0_of(frame: np.ndarray, sr: int = 16000, win: np.ndarray | None = None) -> float:
    """F0 (Hz) của 1 khung, 0.0 nếu khung không có giọng rõ."""
    x = frame - frame.mean()
    e = float(np.dot(x, x))
    if e < 1e-4 * len(x):                      # quá nhỏ
        return 0.0
    if win is not None:
        x = x * win
    spec = np.fft.rfft(x, 2 * len(x))
    r = np.fft.irfft(spec.real ** 2 + spec.imag ** 2)
    if r[0] <= 0:
        return 0.0
    lo, hi = int(sr / F_MAX), int(sr / F_MIN)
    seg = r[lo:hi + 1] / r[0]
    peak = float(seg.max())
    if peak < 0.45:
        return 0.0
    # Tự tương quan cũng có đỉnh ở 2, 3 lần chu kỳ: lấy đỉnh SỚM nhất gần bằng đỉnh cao nhất (tránh tụt quãng tám).
    ok = np.flatnonzero(seg >= 0.9 * peak)
    i = int(ok[0])
    while i + 1 < len(seg) and seg[i + 1] > seg[i]:
        i += 1
    return sr / (lo + i)


class PitchTracker:
    """Nhận âm thanh 16 kHz (theo luồng), nhớ F0 của ~30 giây gần nhất kèm giờ máy."""

    def __init__(self, sr: int = 16000, keep_s: float = 30.0):
        self.sr = sr
        self._buf = np.zeros(0, np.float32)
        self._win = np.hanning(WIN).astype(np.float32)
        self._f0: collections.deque[tuple[float, float]] = collections.deque(maxlen=int(keep_s * sr / HOP))
        self._lock = threading.Lock()

    def feed(self, x: np.ndarray, now: float) -> None:
        """`now` = giờ máy của mẫu CUỐI trong x."""
        buf = np.concatenate([self._buf, x]) if len(self._buf) else x
        n = (len(buf) - WIN) // HOP + 1 if len(buf) >= WIN else 0
        out = []
        for i in range(n):
            f = f0_of(buf[i * HOP:i * HOP + WIN], self.sr, self._win)
            if f:
                t = now - (len(buf) - (i * HOP + WIN // 2)) / self.sr
                out.append((t, f))
        self._buf = buf[n * HOP:].copy() if n else buf
        if out:
            with self._lock:
                self._f0.extend(out)

    def median(self, t0: float, t1: float) -> tuple[float, int]:
        """(F0 trung vị, số khung) trong khoảng giờ máy [t0, t1]."""
        with self._lock:
            v = [f for t, f in self._f0 if t0 <= t <= t1]
        return (float(np.median(v)), len(v)) if v else (0.0, 0)


class VoicePicker:
    """Chọn giọng đọc theo người nói: nam -> giọng nam, nữ -> giọng nữ.

    Giới tính của giọng là thứ đổi chậm, còn cao độ từng mẩu câu thì nhảy nhiều (lên giọng, nhấn mạnh). Nên xét trung vị
    của `WINDOW` giây tiếng nói gần nhất, không xét riêng từng mẩu: người nói cao độ lưng chừng không làm giọng đọc đổi
    qua đổi lại (gặp thật 2026-11-28, người nói ~158 Hz), còn khi đổi người nói thật thì giọng đọc đổi theo sau vài giây."""

    WINDOW = 6.0

    def __init__(self, tracker: PitchTracker, male: str, female: str, default: str):
        self.tracker = tracker
        self.male, self.female = male, female
        self.current = default

    def pick(self, t0: float, t1: float) -> tuple[str, float]:
        """Giọng cho mẩu câu được nói trong [t0, t1]. Trả về (tên giọng, F0 trung vị của mấy giây gần nhất)."""
        f0, n = self.tracker.median(min(t0, t1 - self.WINDOW) - 0.1, t1 + 0.1)
        if n >= MIN_FRAMES:
            if f0 < MALE_BELOW:
                self.current = self.male
            elif f0 > FEMALE_ABOVE:
                self.current = self.female
        return self.current, f0
