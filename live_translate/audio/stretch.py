"""Đổi tốc độ đọc mà không đổi cao độ (WSOLA), chạy theo luồng.

Bộ đọc trên máy GPU không nhận tham số tốc độ, nên khi bị dồn ta nén thời gian ở phía laptop.
"""
from __future__ import annotations

import numpy as np


class Wsola:
    def __init__(self, sr: int, speed: float):
        self.speed = float(speed)
        self.N = int(sr * 0.030) // 2 * 2          # khung 30 ms
        self.Hs = self.N // 2                      # bước ghép 15 ms
        self.Ha = self.Hs * self.speed             # bước lấy mẫu
        self.S = int(sr * 0.010)                   # tìm lệch ±10 ms
        self.dec = max(1, sr // 12000)             # tìm trên tín hiệu thưa cho nhẹ
        self.win = np.hanning(self.N + 1)[:-1].astype(np.float32)
        self.buf = np.zeros(0, np.float32)
        self.base = 0                              # chỉ số tuyệt đối của buf[0]
        self.pos = 0.0                             # vị trí lý tưởng của khung kế
        self.prev: int | None = None               # điểm đầu khung trước
        self.tail: np.ndarray | None = None

    def process(self, x: np.ndarray) -> np.ndarray:
        self.buf = np.concatenate([self.buf, x.astype(np.float32, copy=False)])
        out = []
        N, Hs, S = self.N, self.Hs, self.S
        while True:
            p = int(round(self.pos))
            end = self.base + len(self.buf)
            if self.prev is None:
                if p + N > end:
                    break
                start = p
                frame = self.buf[start - self.base:start - self.base + N]
                out.append(frame[:Hs].copy())
                self.tail = frame[Hs:] * self.win[Hs:]
            else:
                nat = self.prev + Hs                       # chỗ nối tự nhiên của khung trước
                lo = max(self.base, p - S)
                hi = p + S
                if max(hi, nat) + N > end:
                    break
                target = self.buf[nat - self.base:nat - self.base + N:self.dec]
                region = self.buf[lo - self.base:hi - self.base + N:self.dec]
                corr = np.correlate(region, target, "valid")
                start = lo + int(np.argmax(corr)) * self.dec
                frame = self.buf[start - self.base:start - self.base + N] * self.win
                out.append(self.tail + frame[:Hs])
                self.tail = frame[Hs:].copy()
            self.prev = start
            self.pos += self.Ha
            keep = max(self.base, min(self.prev + Hs, int(round(self.pos)) - S))
            if keep > self.base:
                self.buf = self.buf[keep - self.base:]
                self.base = keep
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def flush(self) -> np.ndarray:
        """Đẩy nốt phần còn lại (đệm số 0 cho đủ khung cuối)."""
        pad = np.zeros(self.N + 2 * self.S + self.Hs, np.float32)
        out = self.process(pad)
        if self.tail is not None:
            out = np.concatenate([out, self.tail])
            self.tail = None
        return out


class SilenceTrimmer:
    """Cắt lặng đầu câu (lặng đầu = trễ thừa) và rút ngắn lặng cuối câu của bộ đọc. Chạy theo luồng."""

    def __init__(self, sr: int, thr: float = 0.006, lead_keep: float = 0.01, tail_keep: float = 0.10):
        self.thr = thr
        self.lead = int(sr * lead_keep)
        self.tail = int(sr * tail_keep)
        self.started = False
        self.pending = np.zeros(0, np.float32)     # lặng đang giữ lại, chỉ phát nếu sau nó còn tiếng
        self.cut = 0                               # số mẫu đã cắt (để đo)

    def process(self, x: np.ndarray) -> np.ndarray:
        loud = np.flatnonzero(np.abs(x) > self.thr)
        if not self.started:
            if not len(loud):
                self.cut += len(x)
                return np.zeros(0, np.float32)
            s = max(0, int(loud[0]) - self.lead)
            self.cut += s
            x = x[s:]
            loud = loud - s
            self.started = True
        if not len(loud):
            self.pending = np.concatenate([self.pending, x])
            return np.zeros(0, np.float32)
        last = int(loud[-1]) + 1
        out = np.concatenate([self.pending, x[:last]]) if len(self.pending) else x[:last]
        self.pending = x[last:].copy()
        return out

    def flush(self) -> np.ndarray:
        out = self.pending[:self.tail]
        self.cut += len(self.pending) - len(out)
        self.pending = np.zeros(0, np.float32)
        return out


class Passthrough:
    speed = 1.0

    def process(self, x: np.ndarray) -> np.ndarray:
        return x

    def flush(self) -> np.ndarray:
        return np.zeros(0, np.float32)


def make_stretcher(sr: int, speed: float):
    return Passthrough() if abs(speed - 1.0) < 0.02 else Wsola(sr, speed)
