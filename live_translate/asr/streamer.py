"""Nhận giọng theo luồng.

Ý tưởng:
- VAD mở câu khi có tiếng nói, đóng câu khi lặng đủ lâu.
- Trong lúc đang nói, cứ `decode_interval` giây lại giải mã toàn bộ đệm 1 lần. Từ nào giống nhau ở 2 lần
  giải mã liên tiếp thì coi là ổn định và CHỐT ngay (LocalAgreement-2) -> không phải chờ hết câu.
- Vừa lặng 0.16 s đã giải mã đón đầu; tới lúc đóng câu thì dùng luôn kết quả đó, khỏi giải mã lại.
- Đệm giải mã luôn kèm `context_keep` giây ÂM THANH THẬT liền trước phần chưa chốt (kể cả của câu trước, kể cả
  quãng lặng). Lý do, đo ngày 2026-11-28: Parakeet trả về RỖNG ở 16 % số lần khi đệm chỉ có 1.5 s ngữ cảnh (dù
  người nói rõ ràng), 0 % khi có 5 s. Ra rỗng là chốt muộn 2-3 giây và rớt chữ cuối câu.
- Vì đệm của câu mới chứa cả đuôi câu trước, ranh "đã chốt tới đâu" được nối từ câu trước sang: không lặp từ
  ("Two Two"), và chữ câu trước lỡ rớt thì câu sau nhặt lại.
- Vẫn nghi ra rỗng (VAD thấy có tiếng nói mà model không ra chữ nào mới) thì thử lại ngay, kèm 1 giây lặng ở cuối.
"""
from __future__ import annotations

import collections
import re
import threading
import time
from typing import Callable

import numpy as np

from ..config import AsrCfg, VadCfg
from ..log import log
from ..types import Word
from .vad import FRAME, SR

FRAME_S = FRAME / SR
SPEC_AT = 0.13          # lặng bấy nhiêu giây thì giải mã đón đầu
EDGE = 0.2              # từ cuối sát mép đệm hơn mức này thì chưa chốt (có thể bị cắt dở)
SUSPECT = 0.7           # có chừng này giây tiếng nói chưa chốt mà model không ra chữ nào mới -> nghi ra rỗng, thử lại
RETRY_PAD = 1.0         # thử lại kèm bấy nhiêu giây lặng ở cuối
NUMERIC = re.compile(r"\d|^(hundred|thousand|million|billion|trillion|percent|point)\b", re.I)

# on_words(words, final, wall_off, preview, tail_now): từ vừa chốt; final = câu đã đóng; giờ máy = word.t + wall_off;
# preview = các từ model đang thấy nhưng CHƯA chốt (chỉ để nhìn trước, có thể đổi); tail_now = từ chốt gần nhất
# theo lần giải mã mới (dấu câu hay đến muộn hơn chữ 1 nhịp).
WordsFn = Callable[..., None]


def norm(w: Word) -> str:
    return re.sub(r"[^\w']", "", w.text.lower())


def agree(a: list[Word], b: list[Word]) -> int:
    """Số từ đầu giống nhau giữa 2 giả thuyết (bỏ qua hoa thường, dấu câu)."""
    k = 0
    for x, y in zip(a, b):
        if norm(x) != norm(y):
            break
        k += 1
    return k


class Utterance:
    def __init__(self, t0: float, s0: int = 0):
        self.t0 = t0                    # giờ luồng của mẫu đầu tiên trong đệm
        self.s0 = s0                    # vị trí tuyệt đối (số mẫu) của mẫu đó: để máy chủ chỉ cần nhận phần mới
        self.voice_t0 = t0              # lúc người nói mở lời (đệm bắt đầu sớm hơn thế: có ngữ cảnh ở trước)
        self.before: "Utterance | None" = None     # câu liền trước: nối ranh đã chốt của nó sang
        self.chunks: list[np.ndarray] = []
        self.n = 0
        self.committed_t = t0           # đã chốt tới giờ luồng này
        self.tail: list[Word] = []      # vài từ chốt gần nhất (để khử lặp)
        self.prev: list[Word] = []      # giả thuyết lần trước, phần chưa chốt
        self.hyp_end_t = t0             # giả thuyết gần nhất phủ tới đâu
        self.tail_now = ""              # từ chốt gần nhất, viết theo giả thuyết mới nhất
        self.tail_is_last = False       # ... và nó là từ cuối cùng của giả thuyết đó (dấu hết câu chưa đáng tin)
        self.closing = ""               # từ chốt cuối cùng, viết kèm dấu như model thấy lần gần nhất
        self.last_voice_t = t0
        self.closed = False


class StreamingTranscriber:
    def __init__(self, recognizer, vad, vad_cfg: VadCfg, asr_cfg: AsrCfg, on_words: WordsFn,
                 on_tick: Callable[[], None] | None = None, clock: Callable[[], float] = time.time):
        self.rec = recognizer
        self.vad = vad
        self.vc = vad_cfg
        self.ac = asr_cfg
        self.on_words = on_words
        self.on_tick = on_tick
        self.clock = clock
        self.enabled = True
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._finals: collections.deque[Utterance] = collections.deque()
        self._cur: Utterance | None = None
        self._want_partial = False
        self._pend = np.zeros(0, np.float32)
        self._t = 0.0                   # giờ luồng: cuối khung vừa xử lý
        self._wall_off = clock()
        self._n = 0                     # số khung đã nhận
        self._pre_frames = max(1, int(vad_cfg.pre_roll / FRAME_S))
        self._ctx_frames = max(self._pre_frames, int(asr_cfg.context_keep / FRAME_S))
        self._hist: collections.deque[np.ndarray] = collections.deque(maxlen=self._ctx_frames)
        self._fill_history()
        self._last_u: Utterance | None = None
        self.retries = 0                # số lần phải thử lại vì nghi ra rỗng (để đo)
        self._voiced_run = 0
        self._silence = 0.0
        self._spec = False
        self._last_req_t = 0.0
        self.decode_ms: collections.deque[int] = collections.deque(maxlen=200)
        self.speaking = False
        self._th = threading.Thread(target=self._run, name="asr", daemon=True)

    def start(self) -> None:
        self._th.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._th.is_alive() and threading.current_thread() is not self._th:
            self._th.join(timeout=1.5)       # chờ lượt giải mã đang chạy xong (để nó không gọi mạng lúc đang đóng)

    # ------------------------------------------------------------------ phía thu âm
    def feed(self, x: np.ndarray) -> None:
        """Nhận âm thanh 16 kHz mono. Gọi từ 1 thread duy nhất."""
        buf = np.concatenate([self._pend, x]) if len(self._pend) else x
        k = len(buf) // FRAME
        for i in range(k):
            self._on_frame(buf[i * FRAME:(i + 1) * FRAME])
        self._pend = buf[k * FRAME:].copy()
        self._wall_off = self.clock() - self._t

    def _fill_history(self) -> None:
        """Chưa có âm thanh thật nào ở trước: coi như lặng (model vẫn chạy ổn hơn hẳn so với không có gì)."""
        self._hist.clear()
        self._hist.extend([np.zeros(FRAME, np.float32)] * self._ctx_frames)

    def reset(self) -> None:
        """Bỏ câu đang dở (khi tắt dịch)."""
        with self._lock:
            self._cur = None
            self._finals.clear()
            self._want_partial = False
            self._last_u = None
        self._fill_history()
        self._voiced_run = 0
        self.speaking = False
        self.vad.reset()

    def _on_frame(self, frame: np.ndarray) -> None:
        self._t += FRAME_S
        self._n += 1
        t = self._t
        if not self.enabled:
            return
        p = self.vad.prob(frame)
        u = self._cur
        self._hist.append(frame)
        if u is None:
            self._voiced_run = self._voiced_run + 1 if p >= self.vc.threshold else 0
            if self._voiced_run >= self.vc.start_frames:
                ctx = list(self._hist)                       # ngữ cảnh thật: tối đa context_keep giây vừa qua
                u = Utterance(t - len(ctx) * FRAME_S, (self._n - len(ctx)) * FRAME)
                u.chunks = ctx
                u.n = len(ctx) * FRAME
                u.voice_t0 = t - self._pre_frames * FRAME_S
                u.committed_t = u.voice_t0                   # mặc định: chỉ lấy chữ từ lúc mở lời
                u.before = self._last_u
                u.last_voice_t = t
                with self._lock:
                    self._cur = u
                self._silence = 0.0
                self._spec = False
                self._last_req_t = t
                self.speaking = True
            return

        with self._lock:
            u.chunks.append(frame)
            u.n += FRAME
        if p >= self.vc.threshold - 0.15:
            u.last_voice_t = t
            self._silence = 0.0
            self._spec = False
        else:
            self._silence += FRAME_S

        if self._silence >= self.vc.end_silence:
            with self._lock:
                u.closed = True
                self._finals.append(u)
                self._cur = None
                self._last_u = u
            self._voiced_run = 0
            self.speaking = False
            self._wake.set()
        elif not self._spec and self._silence >= SPEC_AT:
            self._spec = True
            self._request(t)
        elif self._silence == 0.0 and t - self._last_req_t >= self.ac.decode_interval:
            self._request(t)

    def _request(self, t: float) -> None:
        self._last_req_t = t
        self._want_partial = True
        self._wake.set()

    # ------------------------------------------------------------------ thread giải mã
    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(0.1)
            self._wake.clear()
            while not self._stop.is_set():
                with self._lock:
                    if self._finals:
                        job = (self._finals.popleft(), True)
                    elif self._want_partial and self._cur is not None:
                        job = (self._cur, False)
                    else:
                        job = None
                    self._want_partial = False
                if job is None:
                    break
                try:
                    self._decode(*job)
                except Exception as e:   # noqa: BLE001
                    log("ERR", f"ASR lỗi: {type(e).__name__}: {e}")
            if self.on_tick:
                self.on_tick()

    def _decode(self, u: Utterance, final: bool) -> None:
        with self._lock:
            b, u.before = u.before, None
            if b is not None and b.committed_t > u.t0:
                # Đuôi câu trước nằm trong đệm này: lấy chữ từ đúng chỗ câu trước đã chốt tới (không lặp, không rớt).
                u.committed_t = b.committed_t
                u.tail = list(b.tail)
            speech = u.last_voice_t - max(u.committed_t, u.voice_t0)      # giây tiếng nói chưa chốt
            # Đóng câu: dùng lại lần giải mã đón đầu, trừ khi nó rỗng mà rõ ràng còn tiếng nói chưa có chữ.
            reuse = final and u.hyp_end_t >= u.last_voice_t + 0.08 and (bool(u.prev) or speech < 0.4)
            if reuse:
                new, u.prev = u.prev, []
                if new:
                    u.committed_t = new[-1].end
                    u.tail = (u.tail + new)[-5:]
                closing = "" if new else u.closing       # người nói ngừng thật: dấu hết câu của từ cuối giờ mới đáng tin
            else:
                audio = np.concatenate(u.chunks) if len(u.chunks) > 1 else u.chunks[0].copy()
                t0, s0, done_t = u.t0, u.s0, u.committed_t
        if reuse:
            self._emit(new, True, [], closing)
            return

        t = time.perf_counter()
        rel = self.rec.transcribe(audio, s0)
        if speech >= SUSPECT and not any(t0 + (w.start + w.end) / 2 > done_t for w in rel):
            self.retries += 1
            rel = self.rec.transcribe(audio, s0, RETRY_PAD)
        self.decode_ms.append(int((time.perf_counter() - t) * 1000))
        end_t = t0 + len(audio) / SR
        words = [Word(w.text, t0 + w.start, t0 + w.end) for w in rel]

        with self._lock:
            new = self._apply(u, words, end_t, final)
            preview, tail_now = list(u.prev), u.tail_now
            if not final and u.tail_is_last:
                tail_now = tail_now.rstrip(".?!")
        self._emit(new, final, preview, tail_now)

    def _apply(self, u: Utterance, words: list[Word], end_t: float, final: bool) -> list[Word]:
        cand = self._uncommitted(u, words)
        u.hyp_end_t = end_t
        if final:
            new, u.prev = cand, []
        else:
            k = agree(u.prev, cand)
            if k and k == len(cand) and end_t - cand[-1].end < EDGE:
                k -= 1
            # Số đứng sát đuôi chưa chốt vội: model còn viết lại theo từ sau ("3.5 million" + "dollars" -> "$3.5 million").
            while k and NUMERIC.search(cand[k - 1].text) and all(NUMERIC.search(w.text) for w in cand[k:]):
                k -= 1
            if k == 0 and end_t - max(u.committed_t, u.voice_t0) > self.ac.max_buffer and len(cand) > 1:
                k = len(cand) - 1            # quá lâu mà chưa chốt được gì: ép chốt, chừa từ cuối
            new, u.prev = cand[:k], cand[k:]
            # Nhớ cách model vừa viết từ chốt cuối (kèm dấu): lúc người nói ngừng thật sẽ gửi nó cho chunker.
            if new:
                u.closing = new[-1].text
            elif u.tail_now:
                u.closing = u.tail_now
            if new and k == len(cand) and new[-1].text[-1:] in ".?!":
                # Từ cuối cùng của giả thuyết: dấu hết câu ở đây chưa đáng tin (model tưởng hết câu vì hết đệm).
                # Chốt chữ, bỏ dấu; có chữ đi tiếp thì lần giải mã sau cho dấu đúng, ngừng thật thì lúc đóng câu có dấu.
                new[-1] = Word(new[-1].text.rstrip(".?!"), new[-1].start, new[-1].end)
        if new:
            u.committed_t = new[-1].end
            u.tail = (u.tail + new)[-5:]
            self._trim(u)
        return new

    @staticmethod
    def _uncommitted(u: Utterance, words: list[Word]) -> list[Word]:
        """Phần giả thuyết nằm sau ranh đã chốt.

        Mốc thời gian của cùng 1 từ xê dịch ±1-2 khung giữa các lần giải mã, nên chỉ dựa vào giờ thì từ sát ranh
        dễ bị lặp hoặc rớt. Vì vậy: tìm lại mấy từ vừa chốt (đuôi) trong giả thuyết mới, quanh đúng chỗ từ chốt cuối
        BẮT ĐẦU (mốc đầu từ ổn định hơn mốc cuối); thấy thì lấy phần sau chỗ khớp. Không thấy mới dùng luật
        "tâm từ nằm sau ranh" (từ dài quá 0.6 s chỉ tính 0.6 s đầu, phòng mốc cuối bị kéo dài qua quãng nghỉ)."""
        tail = [norm(w) for w in u.tail[-3:]]
        keys = [norm(w) for w in words]
        for n in range(len(tail), 0, -1):
            pat = tail[-n:]
            tol = 0.6 if n > 1 else 0.3
            best = None
            for i in range(len(words) - n + 1):
                d = abs(words[i + n - 1].start - u.tail[-1].start)
                if keys[i:i + n] == pat and d <= tol and (best is None or d < best[0]):
                    best = (d, i + n)
            if best is not None:
                u.tail_now = words[best[1] - 1].text
                u.tail_is_last = best[1] == len(words)
                return words[best[1]:]
        u.tail_now = ""
        return [w for w in words if w.start + min(w.end - w.start, 0.6) / 2 > u.committed_t]

    def _trim(self, u: Utterance) -> None:
        cut = u.committed_t - self.ac.context_keep
        if cut - u.t0 < 1.0:
            return
        drop = int((cut - u.t0) * SR)
        audio = np.concatenate(u.chunks)[drop:]
        u.chunks = [audio]
        u.n = len(audio)
        u.t0 += drop / SR
        u.s0 += drop

    def _emit(self, words: list[Word], final: bool, preview: list[Word], tail_now: str) -> None:
        if words or final or preview or tail_now:
            self.on_words(words, final, self._wall_off, preview, tail_now)
