"""Ghép các khâu. Mỗi khâu 1 thread, nối bằng hàng đợi; không khâu nào chặn khâu thu âm.

  Capture ──► Mixer (tiếng gốc) ───────────────────────────────────────────────► tai nghe
     │                                                                              ▲
     └► an_q ► [Analysis: 16 kHz + AGC + VAD] ► [ASR theo luồng] ► [Chunker]         │
                                                  └► mt_q ► [Dịch] ► tts_q ► [Đọc] ─┘ (Mixer: tiếng dịch)

Chính sách giữ trễ thấp:
- Hàng đợi âm thanh phân tích đầy -> bỏ block cũ (không để dồn).
- Dịch: gom mọi mẩu đang chờ thành 1 lượt.
- Đọc: mặc định tốc độ tự nhiên. Câu Việt dài hơn câu gốc thì đọc nhanh vừa đủ để vừa khít (khỏi dồn sang câu sau);
  đang trễ thì nhanh thêm; trễ quá max_lag thì bỏ mẩu; đang trễ mà mẩu chỉ là từ đệm ("Okay.") thì bỏ.

Giọng đọc: `tts.voice = "auto"` -> đo cao độ người nói trong đúng mẩu đó, nam đọc giọng nam, nữ đọc giọng nữ.

Hai cách phát:
- Sớm nhất có thể (mặc định): mẩu nào xong là phát ngay.
- Khớp hình (`set_sync(d)`): extension giữ hình video trễ d giây; mỗi mẩu hẹn phát đúng d giây sau lúc câu gốc
  bắt đầu, tiếng gốc cũng giữ trễ d giây -> hình, tiếng gốc và tiếng Việt cùng khớp.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from typing import Callable

import numpy as np

from .asr.pitch import PitchTracker, VoicePicker
from .asr.streamer import StreamingTranscriber
from .asr.vad import SR as ASR_SR
from .audio.mixer import Mixer
from .audio.stretch import SilenceTrimmer, make_stretcher
from .config import Config
from .log import log
from .metrics import Metrics
from .text.chunker import Chunker
from .types import Unit


CAPTURE_LATENCY = 0.03     # giây: cáp ảo + 1 block thu
TTFA_EST = 0.12            # giây: bộ đọc cần chừng này mới có tiếng đầu tiên
LATE_SKIP = 0.6            # đang trễ hơn mức này (giây) thì bỏ mẩu chỉ gồm từ đệm
SYNC_SPEEDUP_FROM = 0.15   # khớp hình: trễ giờ hẹn quá mức này (giây, = ngưỡng "đúng giờ") thì bắt đầu đọc nhanh lên
DISCOURSE = {"okay", "ok", "right", "alright", "all right", "so", "now", "well", "yeah", "yep", "you know",
             "i mean", "okay so", "so okay", "all right so", "right so", "and so", "mhm", "uh huh", "anyway"}


def is_discourse(text: str) -> bool:
    """Mẩu chỉ gồm từ đệm ("Okay.", "All right, so"): bỏ đi không mất ý."""
    return " ".join(re.sub(r"[^a-z ]", " ", text.lower()).split()) in DISCOURSE


def syllables(vi: str) -> int:
    """Số âm tiết tiếng Việt ~ số tiếng tách bằng khoảng trắng."""
    return len(re.findall(r"[^\W_]+", vi))


class Agc:
    """Nâng âm lượng cho khâu phân tích khi nguồn nhỏ (vd âm lượng hệ thống thấp). Không ảnh hưởng tiếng phát ra."""

    def __init__(self, target: float = 0.5, max_gain: float = 30.0, decay: float = 0.996):
        self.target, self.max_gain, self.decay = target, max_gain, decay
        self.peak = target

    def __call__(self, x: np.ndarray) -> np.ndarray:
        p = float(np.max(np.abs(x))) if len(x) else 0.0
        self.peak = max(p, self.peak * self.decay, self.target / self.max_gain)
        g = min(self.max_gain, max(1.0, self.target / self.peak))
        return x if g == 1.0 else x * g


class Pipeline:
    def __init__(self, cfg: Config, mixer: Mixer, recognizer, vad, translator, tts, metrics: Metrics,
                 out_latency: float = 0.0, clock: Callable[[], float] = time.time):
        self.cfg = cfg
        self.mixer = mixer
        self.translator = translator
        self.tts = tts
        self.metrics = metrics
        self.out_latency = out_latency
        self.clock = clock
        self.sr = mixer.sr
        self.block = int(self.sr * cfg.audio.block_ms / 1000)
        self.an_q: queue.Queue[np.ndarray] = queue.Queue()
        self.mt_q: queue.Queue[Unit] = queue.Queue()
        self.tts_q: queue.Queue[Unit] = queue.Queue()
        self._stop = threading.Event()
        self.sync_delay = 0.0                # > 0: chế độ khớp hình
        self.pitch = PitchTracker(ASR_SR)
        t = cfg.tts
        self.voices = VoicePicker(self.pitch, t.voice_male, t.voice_female, t.voice_female) if t.voice == "auto" else None
        self.rate: dict[str, float] = {}     # giọng -> âm tiết / giây đo được
        self.chunker = Chunker(cfg.chunk, self._on_unit, clock)
        self.transcriber = StreamingTranscriber(recognizer, vad, cfg.vad, cfg.asr, self.chunker.on_words,
                                                on_tick=self.chunker.tick, clock=clock)
        self._threads = [
            threading.Thread(target=self._analysis, name="analysis", daemon=True),
            threading.Thread(target=self._translate, name="mt", daemon=True),
            threading.Thread(target=self._speak, name="tts", daemon=True),
        ]
        self.dropped_blocks = 0
        self.injected = 0
        self._mt_busy = False                # đang dịch 1 mẩu (đã lấy khỏi hàng đợi)
        self._tts_busy = False               # đang đọc 1 mẩu (có thể chưa đưa gì vào Mixer)
        self._prev_speed: float | None = None  # tốc độ của mẩu vừa đọc

    # ------------------------------------------------------------------ điều khiển
    def start(self) -> None:
        self.transcriber.start()
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        self.transcriber.stop()

    def set_translate(self, on: bool) -> None:
        """Bật: nghe tiếng Việt. Tắt: nghe tiếng gốc 100 %, các khâu AI nghỉ."""
        self.mixer.translate_on = on
        self.transcriber.enabled = on
        if not on:
            self.transcriber.reset()
            for q in (self.mt_q, self.tts_q):
                while True:
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break
            self.mixer.clear_tts()
        log("CTL", "DỊCH: BẬT" if on else "DỊCH: TẮT (nghe tiếng gốc)")

    def set_sync(self, delay: float) -> None:
        """delay > 0: khớp hình (hẹn giờ phát + giữ tiếng gốc trễ theo). 0: phát sớm nhất có thể."""
        self.sync_delay = max(0.0, float(delay))
        # Mẩu chờ lâu nhất được phép: phải còn ~0.5 s cho chốt + dịch + đọc để kịp giờ hẹn.
        self.chunker.hard_wait = min(self.cfg.chunk.max_wait * 1.5, self.sync_delay - 0.5) if self.sync_delay > 1.5 else None
        hold = self.sync_delay - self.out_latency - self.mixer.TARGET - CAPTURE_LATENCY + self.cfg.sync.trim_ms / 1000
        self.mixer.set_delay(max(0.0, hold) if self.sync_delay > 0 else 0.0)

    def _on_unit(self, u: Unit) -> None:
        if self.voices is not None:
            u.voice, u.f0 = self.voices.pick(u.t_first, u.t_last)
        else:
            u.voice = self.cfg.tts.voice
        self.mt_q.put(u)

    def idle(self) -> bool:
        return (self.mt_q.empty() and self.tts_q.empty() and not self.chunker.pending and not self._mt_busy
                and not self._tts_busy and not self.transcriber.speaking and self.mixer.tts_backlog() < 0.05)

    # ------------------------------------------------------------------ khâu thu -> phân tích
    def on_block(self, block: np.ndarray) -> None:
        """Gọi từ callback thu âm: phải thật nhanh."""
        self.mixer.push_orig(block)
        if self.an_q.qsize() > 150:          # ~3 giây: khâu phân tích nghẽn -> bỏ block cũ
            try:
                self.an_q.get_nowait()
                self.dropped_blocks += 1
            except queue.Empty:
                pass
        self.an_q.put(block)

    def _analysis(self) -> None:
        import soxr
        rs = soxr.ResampleStream(self.sr, ASR_SR, 1, dtype="float32", quality="HQ") if self.sr != ASR_SR else None
        agc = Agc()
        wait = 3 * self.block / self.sr
        silence = np.zeros(self.block, np.float32)
        while not self._stop.is_set():
            try:
                b = self.an_q.get(timeout=wait)
                mono = b.mean(axis=1) if b.ndim == 2 else b
            except queue.Empty:
                # Nguồn thu im (loopback không gửi gì khi máy không phát tiếng): bơm lặng để câu vẫn được chốt.
                mono = silence
                self.injected += 1
            x = rs.resample_chunk(mono) if rs is not None else mono
            if len(x):
                if self.voices is not None and self.transcriber.enabled:
                    self.pitch.feed(x, self.clock())
                self.transcriber.feed(agc(x))

    # ------------------------------------------------------------------ khâu dịch
    def _translate(self) -> None:
        while not self._stop.is_set():
            try:
                u = self.mt_q.get(timeout=0.2)
            except queue.Empty:
                continue
            self._mt_busy = True
            while True:                       # gom các mẩu đang chờ thành 1 lượt dịch
                try:
                    more = self.mt_q.get_nowait()
                    u.text += " " + more.text
                    u.t_last, u.final = more.t_last, more.final
                except queue.Empty:
                    break
            t0 = time.perf_counter()
            try:
                u.vi, u.mt_backend = self.translator(u.text)
            except Exception as e:   # noqa: BLE001
                u.status = "mt-fail"
                log("ERR", f"dịch lỗi, bỏ mẩu: {e}")
                self.metrics.add(u)
                self._mt_busy = False
                continue
            u.mt_ms = int((time.perf_counter() - t0) * 1000)
            log("EN", u.text)
            self.tts_q.put(u)
            self._mt_busy = False

    # ------------------------------------------------------------------ khâu đọc
    def _speed_for(self, u: Unit, late: float, contiguous: bool = False) -> float:
        """Tốc độ đọc cho 1 mẩu.

        1) Vừa khít: ước lượng câu Việt dài bao lâu (số âm tiết / tốc độ giọng đã đo); dài hơn câu gốc thì đọc
           nhanh vừa đủ để vừa khít. Ngắn hơn thì đọc tự nhiên, không nén (nén là thứ làm giọng nghe giả).
        2) Đang trễ `late` giây (dồn hàng, hoặc không kịp giờ hẹn khi khớp hình): nhanh thêm.
        3) `contiguous`: mẩu này đọc nối ngay sau mẩu trước, không có quãng lặng. Tai nghe rõ tốc độ đổi đột ngột
           (log 2026-11-28: 1.06 -> 1.40 -> 1.06 giữa các mẩu liền nhau nghe giật), nên chỉ đổi từng bước `speed_step`.
           Có quãng lặng ở giữa thì đổi bao nhiêu cũng không ai thấy."""
        c = self.cfg.tts
        est = syllables(u.vi) / self.rate.get(u.voice, c.rate)
        slack = 0.1 if self.sync_delay > 0 else c.fit_slack
        span = max(0.8, u.t_last - u.t_first) + slack + (0.3 if u.final else 0.0)
        base = 1.0 if self.sync_delay > 0 else c.base_speed       # khớp hình: không cần vội, đọc đúng tự nhiên
        fit = max(base, est / span)
        # Khớp hình: trễ giờ hẹn 0.3 s là đã lệch miệng thấy được, nên bắt đầu đuổi sớm hơn hẳn so với lúc chỉ dồn hàng.
        start = min(c.speedup_from, SYNC_SPEEDUP_FROM) if self.sync_delay > 0 else c.speedup_from
        k = float(np.clip((late - start) / max(1e-6, c.speedup_full - start), 0.0, 1.0))
        s = fit + (c.max_speed - base) * k
        if contiguous and self._prev_speed is not None:
            s = min(max(s, self._prev_speed - c.speed_step), self._prev_speed + c.speed_step)
        return float(np.clip(s, base, c.max_speed))

    def _learn_rate(self, u: Unit, seconds: float) -> None:
        """Đo tốc độ thật của giọng (âm tiết / giây, trước khi nén) để lần sau ước lượng đúng."""
        n = syllables(u.vi)
        if n >= 5 and seconds > 0.6:
            r = float(np.clip(n / seconds, 3.0, 7.5))
            old = self.rate.get(u.voice)
            self.rate[u.voice] = r if old is None else 0.75 * old + 0.25 * r

    def _speak(self) -> None:
        import soxr
        c = self.cfg.tts
        tts_sr = getattr(self.tts, "sr", self.sr)
        while not self._stop.is_set():
            try:
                u = self.tts_q.get(timeout=0.2)
            except queue.Empty:
                continue
            self._tts_busy = True
            if not u.voice:
                u.voice = c.voice_female if c.voice == "auto" else c.voice
            backlog = self.mixer.tts_backlog()
            if self.sync_delay > 0:
                # Khớp hình: hẹn phát đúng sync_delay giây sau lúc câu gốc bắt đầu. Trễ = không kịp giờ hẹn.
                u.slot = u.t_first + self.sync_delay
                late = max(0.0, self.clock() + backlog + self.out_latency + TTFA_EST - u.slot)
            else:
                late = backlog
            if late > c.max_lag:
                u.status = "skip-lag"
                log("SKIP", f"đang trễ {late:.1f}s > {c.max_lag}s, bỏ: {u.vi}")
                self.metrics.add(u)
                self._tts_busy = False
                continue
            if late > LATE_SKIP and is_discourse(u.text):
                u.status = "skip-filler"
                log("SKIP", f"đang trễ {late:.1f}s, bỏ từ đệm: {u.text}")
                self.metrics.add(u)
                self._tts_busy = False
                continue
            u.speed = self._speed_for(u, late, contiguous=backlog > 0.05)
            self._prev_speed = u.speed
            stretch = make_stretcher(self.sr, u.speed)
            trim = SilenceTrimmer(self.sr)
            rs = soxr.ResampleStream(tts_sr, self.sr, 1, dtype="float32", quality="HQ") if tts_sr != self.sr else None
            need = int(self.sr * c.prebuffer_ms / 1000)
            pre: list[np.ndarray] = []
            pre_n = 0
            started = False
            raw_n = 0
            t0 = time.perf_counter()
            try:
                for pcm in self.tts.stream(u.vi, u.voice):
                    if not self.mixer.translate_on:
                        break
                    if not u.tts_ttfa_ms:
                        u.tts_ttfa_ms = int((time.perf_counter() - t0) * 1000)
                    if rs is not None:
                        pcm = rs.resample_chunk(pcm)
                    pcm = trim.process(pcm)
                    raw_n += len(pcm)
                    if len(pcm):
                        pcm = stretch.process(pcm)
                    if not len(pcm):
                        continue
                    if started:
                        self.mixer.push_tts(pcm)
                        continue
                    pre.append(pcm)
                    pre_n += len(pcm)
                    if pre_n >= need or self.mixer.tts_backlog() > 0.15:
                        self._begin(u, np.concatenate(pre))
                        started = True
                last = trim.flush()
                raw_n += len(last)
                tail = np.concatenate([stretch.process(last), stretch.flush()])
                if started:
                    self.mixer.push_tts(tail)
                elif pre_n and self.mixer.translate_on:
                    self._begin(u, np.concatenate(pre + [tail]))
                    started = True
            except Exception as e:   # noqa: BLE001
                log("ERR", f"đọc lỗi: {type(e).__name__}: {e}")
            if not started:
                u.status = "tts-fail" if self.mixer.translate_on else "empty"
            else:
                self._learn_rate(u, raw_n / self.sr)
                sync = f", lệch giờ hẹn {u.t_play - u.slot:+.2f}s" if u.slot else ""
                log("VI", f"{u.vi}   (chốt {u.t_commit - u.t_last:+.2f}s, dịch {u.mt_ms} ms/{u.mt_backend}, "
                          f"đọc {u.tts_ttfa_ms} ms, {u.voice} x{u.speed:.2f} | trễ ≈ {u.t_play - u.t_last:.1f}s{sync})")
            self.metrics.add(u)
            self._tts_busy = False

    def _begin(self, u: Unit, pcm: np.ndarray) -> None:
        start = self.clock() + self.mixer.tts_backlog() + self.out_latency
        if u.slot and start < u.slot:
            # Khớp hình: xong sớm hơn giờ hẹn -> chèn lặng cho tới đúng giờ (chính xác tới từng mẫu).
            wait = min(u.slot - start, 8.0)
            self.mixer.push_tts(np.zeros(int(wait * self.sr), np.float32))
            start += wait
        u.t_play = start
        self.mixer.push_tts(pcm)
