"""Đo trễ từng mẩu câu, ghi CSV, in tóm tắt p50 / p95 khi thoát."""
from __future__ import annotations

import csv
import threading
import time
from pathlib import Path

import numpy as np

from .types import Unit

COLS = ["id", "status", "final", "words", "commit_lag", "mt_ms", "mt_backend", "tts_ttfa_ms", "speed",
        "e2e_end", "e2e_first", "voice", "f0", "late", "en", "vi"]


class Metrics:
    """commit_lag = từ lúc dứt lời tới lúc chốt chữ; e2e_end = dứt lời -> bắt đầu nghe tiếng Việt;
    e2e_first = từ đầu tiên của mẩu được nói -> bắt đầu nghe tiếng Việt (độ trễ người nghe cảm thấy);
    late = chế độ khớp hình: phát trễ hơn giờ hẹn bao nhiêu giây (0 = đúng giờ, khớp với hình)."""

    def __init__(self, log_dir: str | None = "logs"):
        self.units: list[Unit] = []
        self._lock = threading.Lock()
        self._f = None
        self._w = None
        self.path: Path | None = None
        if log_dir:
            d = Path(log_dir)
            d.mkdir(parents=True, exist_ok=True)
            self.path = d / f"metrics-{time.strftime('%Y%m%d-%H%M%S')}.csv"
            self._f = open(self.path, "w", newline="", encoding="utf-8-sig")
            self._w = csv.writer(self._f)
            self._w.writerow(COLS)

    def add(self, u: Unit) -> None:
        with self._lock:
            self.units.append(u)
            if self._w:
                ok = u.status == "ok"
                self._w.writerow([
                    u.id, u.status, int(u.final), len(u.text.split()), f"{u.t_commit - u.t_last:.3f}",
                    u.mt_ms, u.mt_backend, u.tts_ttfa_ms, f"{u.speed:.2f}",
                    f"{u.t_play - u.t_last:.3f}" if ok else "", f"{u.t_play - u.t_first:.3f}" if ok else "",
                    u.voice, f"{u.f0:.0f}", f"{u.t_play - u.slot:.3f}" if ok and u.slot else "",
                    u.text, u.vi])
                self._f.flush()

    def summary(self) -> str:
        with self._lock:
            us = list(self.units)
        if not us:
            return "chưa có mẩu câu nào"
        ok = [u for u in us if u.status == "ok"]
        lines = [f"mẩu câu: {len(us)} | phát được: {len(ok)} | bỏ vì dồn: "
                 f"{sum(u.status == 'skip-lag' for u in us)} | bỏ từ đệm lúc đang trễ: "
                 f"{sum(u.status == 'skip-filler' for u in us)} | lỗi: {sum('fail' in u.status for u in us)}"]

        def row(name: str, vals: list[float], unit: str) -> None:
            if vals:
                a = np.array(vals)
                lines.append(f"  {name:<34} p50 {np.percentile(a, 50):7.2f}{unit}   p95 {np.percentile(a, 95):7.2f}{unit}")

        row("dứt lời -> chốt chữ", [u.t_commit - u.t_last for u in ok], " s")
        row("dịch", [u.mt_ms for u in ok], " ms")
        row("đọc: tới tiếng đầu tiên", [u.tts_ttfa_ms for u in ok], " ms")
        row("dứt lời -> nghe tiếng Việt", [u.t_play - u.t_last for u in ok], " s")
        row("từ đầu mẩu -> nghe tiếng Việt", [u.t_play - u.t_first for u in ok], " s")
        row("tốc độ đọc", [u.speed for u in ok], " x")
        slot = [u.t_play - u.slot for u in ok if u.slot]
        if slot:
            row("khớp hình: trễ hơn giờ hẹn", slot, " s")
            lines.append(f"  khớp hình: {sum(v < 0.15 for v in slot)} / {len(slot)} mẩu đúng giờ (lệch dưới 0.15 s)")
        return "\n".join(lines)

    def close(self) -> None:
        if self._f:
            self._f.close()
            self._f = None
            self._w = None
