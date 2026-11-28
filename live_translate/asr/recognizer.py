"""Nhận giọng tiếng Anh bằng Parakeet TDT 0.6B v2. Trả về từ kèm mốc thời gian.

- RemoteRecognizer: model chạy trên máy GPU (giải mã ~40 ms). Mặc định khi máy chủ có sẵn.
- ParakeetRecognizer: model int8 chạy trên CPU laptop (giải mã ~200-400 ms). Dùng khi không có máy GPU.
- FallbackRecognizer: dùng máy GPU, lỗi thì tự chuyển sang CPU một lúc rồi thử lại.
"""
from __future__ import annotations

import time

import numpy as np

from ..config import AsrCfg
from ..types import Word

SR = 16000


def tokens_to_words(tokens: list[str], ts: list[float], dur: float) -> list[Word]:
    """Ghép mảnh từ (token) thành từ. Token mở đầu bằng dấu cách = bắt đầu từ mới; dấu câu dính vào từ trước."""
    raw: list[list] = []          # [text, t_start, t_last_token]
    new = True
    for tok, t in zip(tokens, ts):
        if tok.startswith(" "):
            new = True
        piece = tok.strip()
        if not piece:
            continue
        if new or not raw:
            raw.append([piece, float(t), float(t)])
            new = False
        else:
            raw[-1][0] += piece
            if any(c.isalnum() for c in piece):       # dấu câu hay bị đặt muộn (giữa quãng nghỉ): không tính vào mốc cuối từ
                raw[-1][2] = float(t)
    out = []
    for i, (text, s, last) in enumerate(raw):
        nxt = raw[i + 1][1] if i + 1 < len(raw) else dur
        e = min(last + 0.16, max(nxt, last + 0.04), dur)
        out.append(Word(text, s, max(e, s)))
    return out


class ParakeetRecognizer:
    def __init__(self, cfg: AsrCfg):
        import onnx_asr
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = cfg.threads
        model = onnx_asr.load_model(cfg.model, quantization=cfg.quantization or None, sess_options=so)
        self.model = model.with_timestamps()
        self.transcribe(np.zeros(SR, np.float32))   # làm nóng

    def transcribe(self, x: np.ndarray, pos: int | None = None, pad_end: float = 0.0) -> list[Word]:
        """`pos` (vị trí tuyệt đối của mẫu đầu) chỉ bản chạy trên máy GPU dùng. `pad_end` = thêm lặng ở cuối."""
        dur = len(x) / SR
        if pad_end > 0:
            x = np.concatenate([x, np.zeros(int(pad_end * SR), np.float32)])
        if len(x) < SR // 2:                         # quá ngắn thì đệm cho đủ nửa giây
            x = np.concatenate([x, np.zeros(SR // 2 - len(x), np.float32)])
        r = self.model.recognize(x.astype(np.float32, copy=False), sample_rate=SR)
        if not r.tokens:
            return []
        return tokens_to_words(r.tokens, r.timestamps, dur)


class RemoteRecognizer:
    """Gửi đoạn âm thanh (PCM 16-bit) lên máy chủ GPU, nhận lại mảnh từ + mốc thời gian.

    Gửi theo phiên (`sessions`): bộ chốt chữ giải mã lại gần như cùng 1 đệm mỗi 0.2 s, chỉ dài thêm 1 chút. Máy chủ giữ
    đệm của phiên, laptop chỉ gửi phần MỚI kèm vị trí tuyệt đối -> mỗi lần ~6 KB thay vì cả đệm ~200 KB. Máy chủ mất
    đệm (vừa khởi động lại) thì báo 409, laptop gửi lại cả đoạn."""

    def __init__(self, url: str, timeout: float = 3.0, sessions: bool = False):
        import uuid

        import requests
        self.url = url.rstrip("/") + "/v1/asr"
        self.timeout = (1.0, timeout)
        self.s = requests.Session()
        self.sessions = sessions
        self.sid = uuid.uuid4().hex[:16]
        self._have: tuple[int, int] | None = None      # khoảng mẫu tuyệt đối máy chủ đang giữ cho phiên này
        self.sent = 0                                  # tổng số byte đã gửi (để đo)
        self.transcribe(np.zeros(SR, np.float32))

    def _post(self, x: np.ndarray, headers: dict):
        pcm = (np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        self.sent += len(pcm)
        from ..remote.http import post
        return post(self.s, self.url, data=pcm, headers={"Content-Type": "application/octet-stream", **headers},
                    timeout=self.timeout)

    def transcribe(self, x: np.ndarray, pos: int | None = None, pad_end: float = 0.0) -> list[Word]:
        dur = len(x) / SR
        if not self.sessions or pos is None:
            if pad_end > 0:
                x = np.concatenate([x, np.zeros(int(pad_end * SR), np.float32)])
            r = self._post(x, {})
        else:
            a0, a1 = pos, pos + len(x)
            have, self._have = self._have, None        # lỗi giữa chừng: coi như không biết máy chủ đang giữ gì
            frm = have[1] if have and have[0] <= a0 <= have[1] <= a1 else a0
            while True:
                r = self._post(x[frm - a0:], {"X-LT-Session": self.sid, "X-LT-Start": str(a0), "X-LT-From": str(frm),
                                              "X-LT-Pad-End": f"{pad_end:.2f}"})
                if r.status_code == 409 and frm != a0:
                    frm = a0                           # máy chủ không còn phần đầu: gửi lại cả đoạn
                    continue
                break
            if r.status_code == 200:
                self._have = (a0, a1)
        r.raise_for_status()
        d = r.json()
        return tokens_to_words(d["tokens"], d["timestamps"], dur) if d["tokens"] else []


class FallbackRecognizer:
    """Ưu tiên máy GPU; lỗi thì nạp model CPU (1 lần) và dùng nó trong `cooldown` giây rồi thử lại GPU."""

    def __init__(self, remote: RemoteRecognizer, cfg: AsrCfg, cooldown: float = 30.0):
        self.remote = remote
        self.cfg = cfg
        self.cooldown = cooldown
        self.local: ParakeetRecognizer | None = None
        self._until = 0.0

    def transcribe(self, x: np.ndarray, pos: int | None = None, pad_end: float = 0.0) -> list[Word]:
        if time.time() >= self._until:
            try:
                return self.remote.transcribe(x, pos, pad_end)
            except Exception as e:   # noqa: BLE001
                from ..log import log
                self._until = time.time() + self.cooldown
                log("ASR", f"máy GPU không nhận giọng được ({type(e).__name__}); chuyển sang CPU {self.cooldown:.0f}s")
        if self.local is None:
            self.local = ParakeetRecognizer(self.cfg)
        return self.local.transcribe(x, None, pad_end)


def build(cfg, engine_status: dict | None, url: str | None = None):
    """Chọn bộ nhận giọng theo asr.backend: auto | engine | local. Trả về (bộ nhận giọng, nơi chạy).

    Nơi chạy: "máy GPU", "máy này" (máy chủ model tại chỗ, tiến trình riêng), "trong app" (nạp model ngay trong app)."""
    url = url or cfg.engine.url
    remote_ok = bool(engine_status and engine_status.get("asr", {}).get("ok"))
    if cfg.asr.backend == "local" or (cfg.asr.backend == "auto" and not remote_ok):
        return ParakeetRecognizer(cfg.asr), "trong app"
    if not remote_ok:
        raise RuntimeError("asr.backend = engine nhưng máy chủ model chưa có phần nhận giọng")
    sessions = bool(engine_status["asr"].get("sessions"))      # máy chủ bản cũ không có: gửi cả đệm như trước
    if engine_status.get("local"):
        return RemoteRecognizer(url, timeout=8.0, sessions=sessions), "máy này"
    return FallbackRecognizer(RemoteRecognizer(url, sessions=sessions), cfg.asr), "máy GPU"
