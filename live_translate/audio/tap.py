"""Thu tiếng của các app đang phát mà KHÔNG cần driver cáp ảo và KHÔNG đổi loa mặc định (Windows 10 2004+ / Windows 11).

Windows cho thu riêng tiếng của 1 tiến trình ("process loopback", thứ OBS dùng cho Application Audio Capture).
Cái bẫy, đã đo trên máy thật ngày 2026-11-28: tiếng thu được lấy SAU nút âm lượng riêng của app nguồn, đúng tỉ lệ
(âm lượng 0.5 -> thu được 0.500 lần; 0.01 -> 0.010 lần). Tắt hẳn tiếng app nguồn thì thu về toàn số 0. Vì vậy:

  1. hạ âm lượng riêng của app nguồn còn `level` (mặc định 1 %): tiếng gốc phát thẳng ra loa gần như không nghe thấy;
  2. nhân tiếng thu với 1 / level để lấy lại đúng mức gốc (đo: tín hiệu / nhiễu 58 dB sau khi nhân bù 100 lần);
  3. app tự phát lại tiếng gốc nhỏ qua Mixer như thường, nên vẫn hạ được lúc đang đọc và giữ trễ được khi khớp hình.

Mức âm lượng cũ của từng app được ghi ra file TRƯỚC khi đổi, để trả lại kể cả khi app này chết giữa chừng
(Windows nhớ âm lượng riêng của từng app, không trả thì app nguồn kẹt ở mức 1 %).

Trễ thu đo được: ~18 ms sau khi mẫu ra loa. Khung 10 ms, 48 kHz, 2 kênh, float32.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from ..log import log
from .mixer import Fifo

STATE_FILE = Path(os.environ.get("LOCALAPPDATA", ".")) / "live-translate" / "ducked.json"
TAP_SR = 48000
POLL = 0.3              # giây: bao lâu dò lại 1 lần xem có app mới phát tiếng không
BlockFn = Callable[[np.ndarray], None]


def available() -> str:
    """Rỗng = dùng được. Không thì trả lý do."""
    import sys
    if sys.platform != "win32":
        return "chỉ có trên Windows"
    if sys.getwindowsversion().build < 19041:
        return "cần Windows 10 bản 2004 trở lên"
    try:
        import proctap  # noqa: F401
        import pycaw  # noqa: F401
    except ImportError as e:
        return f"thiếu gói {e.name} (pip install proc-tap pycaw)"
    return ""


# ---------------------------------------------------------------------------- âm lượng riêng của từng app
def _load() -> dict[str, dict]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(state: dict[str, dict]) -> None:
    if not state:
        STATE_FILE.unlink(missing_ok=True)
        return
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def _sessions() -> list:
    from pycaw.pycaw import AudioUtilities
    return [s for s in AudioUtilities.GetAllSessions() if s.ProcessId]


def restore_stale() -> list[str]:
    """Lần trước app chết khi đang hạ tiếng app khác: trả âm lượng lại. Trả về tên các app đã trả."""
    state = _load()
    if not state:
        return []
    done = []
    try:
        import comtypes
        comtypes.CoInitialize()
        for s in _sessions():
            saved = state.get(s.Identifier)
            if saved is not None:
                s.SimpleAudioVolume.SetMasterVolume(float(saved["volume"]), None)
                done.append(saved.get("name", "?"))
    except Exception as e:   # noqa: BLE001
        log("WARN", f"không trả lại được âm lượng app nguồn: {e}")
        return done
    _save({})
    return done


class Ducker:
    """Hạ âm lượng riêng của app nguồn, nhớ mức cũ. Mọi lệnh gọi phải ở cùng 1 thread (COM)."""

    def __init__(self, level: float):
        self.level = level
        self.state = _load()             # Identifier -> {"volume": mức cũ, "name": tên app}
        self.held: dict[str, object] = {}
        self.pids: dict[int, set[str]] = {}

    def duck(self, s) -> None:
        key = s.Identifier
        vol = s.SimpleAudioVolume
        if key not in self.state:
            name = s.Process.name() if s.Process is not None else str(s.ProcessId)
            self.state[key] = {"volume": float(vol.GetMasterVolume()), "name": name}
            _save(self.state)            # ghi TRƯỚC khi đổi: chết ngay sau đó vẫn trả lại được
        vol.SetMasterVolume(max(0.0, min(1.0, self.state[key]["volume"] * self.level)), None)
        self.held[key] = vol
        self.pids.setdefault(s.ProcessId, set()).add(key)

    def _back(self, key: str) -> None:
        vol = self.held.pop(key, None)
        if vol is None:
            return
        try:
            vol.SetMasterVolume(float(self.state[key]["volume"]), None)
            self.state.pop(key, None)
        except Exception:   # noqa: BLE001  (không trả được: giữ trong file, lần sau app đó phát tiếng sẽ lấy lại mức cũ)
            pass

    def release(self, pid: int) -> None:
        """App nguồn vừa thoát hoặc đóng luồng tiếng: trả mức cũ ngay, vì Windows nhớ âm lượng theo app cho lần sau."""
        for key in self.pids.pop(pid, ()):
            self._back(key)
        _save(self.state)

    def restore(self) -> None:
        for key in list(self.held):
            self._back(key)
        self.pids.clear()
        _save(self.state)


# ---------------------------------------------------------------------------- thu
class TapCapture:
    """Thu mọi app đang phát tiếng (trừ chính app này), trộn lại, đưa từng block cho `on_block` như `Capture`."""

    def __init__(self, sr: int, block: int, on_block: BlockFn, level: float = 0.01):
        self.sr = sr
        self.block = block
        self.on_block = on_block
        self.level = level
        self.gain = 1.0 / level
        self._stop = threading.Event()
        self._th: threading.Thread | None = None
        self._lock = threading.Lock()
        self._taps: dict[int, object] = {}            # pid -> ProcessAudioCapture
        self._queues: dict[int, Fifo] = {}            # tiếng của các app không phải app "giữ nhịp"
        self._master: int | None = None               # app đang giữ nhịp: block ra theo nhịp khung của nó
        self._master_t = 0.0
        self._carry = np.zeros((0, 2), np.float32)
        self._rs = None
        self.names: dict[int, str] = {}
        self.error = ""

    # ---- vòng dò app nguồn (1 thread, giữ mọi lệnh COM ở đây) ----
    def start(self) -> None:
        if self.sr != TAP_SR:
            import soxr
            self._rs = soxr.ResampleStream(TAP_SR, self.sr, 2, dtype="float32", quality="HQ")
        self._th = threading.Thread(target=self._run, name="tap", daemon=True)
        self._th.start()

    def _run(self) -> None:
        import comtypes
        from proctap import ProcessAudioCapture
        comtypes.CoInitialize()
        duck = Ducker(self.level)
        me = os.getpid()
        try:
            while not self._stop.is_set():
                try:
                    live = {}
                    for s in _sessions():
                        if s.ProcessId != me and s.State != 2:          # 2 = phiên đã hết hạn
                            live.setdefault(s.ProcessId, []).append(s)
                    for pid, sess in live.items():
                        for s in sess:
                            duck.duck(s)                                # gọi lại vô hại; bắt cả phiên mới của app cũ
                        if pid not in self._taps:
                            name = sess[0].Process.name() if sess[0].Process is not None else str(pid)
                            tap = ProcessAudioCapture(pid, on_data=lambda data, n=None, pid=pid: self._on_data(pid, data),
                                                      resample_quality="fast")
                            tap.start()
                            with self._lock:
                                self._taps[pid] = tap
                                self._queues[pid] = Fifo(2)
                            self.names[pid] = name
                            log("TAP", f"thu tiếng của '{name}' (hạ tiếng gốc phát thẳng còn {self.level * 100:.0f} %)")
                    for pid in [p for p in self._taps if p not in live]:
                        self._drop(pid)
                        duck.release(pid)
                    self.error = ""
                except Exception as e:   # noqa: BLE001
                    if str(e) != self.error:
                        self.error = str(e)
                        log("WARN", f"thu theo app lỗi: {type(e).__name__}: {e}")
                self._stop.wait(POLL)
        finally:
            for pid in list(self._taps):
                self._drop(pid)
            duck.restore()
            comtypes.CoUninitialize()

    def _drop(self, pid: int) -> None:
        with self._lock:
            tap = self._taps.pop(pid, None)
            self._queues.pop(pid, None)
            if self._master == pid:
                self._master = None
        if tap is not None:
            try:
                tap.stop()
            except Exception:   # noqa: BLE001
                pass

    # ---- gọi từ thread của từng luồng thu ----
    def _on_data(self, pid: int, data: bytes) -> None:
        x = np.frombuffer(data, dtype=np.float32).reshape(-1, 2) * self.gain
        now = time.monotonic()
        with self._lock:
            if self._master is None or (pid != self._master and now - self._master_t > 0.2):
                self._master = pid               # app giữ nhịp im quá 0.2 s (đóng luồng): app khác lên thay
            if pid != self._master:
                q = self._queues.get(pid)
                if q is not None:
                    q.push(x)
                    if q.n > TAP_SR // 5:
                        q.drop(q.n - TAP_SR // 10)
                return
            self._master_t = now
            for other, q in self._queues.items():
                if other != pid and q.n:
                    x = x + q.pull(len(x))[0]
            if self._rs is not None:
                x = self._rs.resample_chunk(x)
            buf = np.concatenate([self._carry, x]) if len(self._carry) else x
            k = len(buf) // self.block
            self._carry = buf[k * self.block:].copy()
        for i in range(k):
            self.on_block(buf[i * self.block:(i + 1) * self.block])

    def alive(self) -> bool:
        return self._th is not None and self._th.is_alive()

    def stop(self) -> None:
        self._stop.set()
        if self._th is not None:
            self._th.join(timeout=3.0)           # chờ trả xong âm lượng các app nguồn
