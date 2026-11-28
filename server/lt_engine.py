"""Máy chủ trên máy GPU: cửa vào duy nhất cho laptop (1 cổng, chỉ nghe ở 127.0.0.1, đi qua đường hầm SSH).

  POST /v1/audio/speech   ĐỌC tiếng Việt: VieNeu-TTS v3 Turbo, trả PCM s16le 48 kHz theo luồng (API kiểu OpenAI)
  POST /v1/translate      DỊCH Anh -> Việt: CTranslate2. {"text": "..."} -> {"text": "...", "ms": 85}
  POST /v1/asr            NHẬN GIỌNG: chuyển tiếp sang asr_server.py (tiến trình riêng, cổng 8018)
  GET  /health            trạng thái bộ đọc
  GET  /v1/engine         trạng thái chung
Chạy: start.sh (đặt HOST, PORT, biến VIENEU_*).
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "VieNeu-TTS"))
os.environ.setdefault("VIENEU_MAX_STREAMS", "2")
os.environ.setdefault("VIENEU_WATERMARK", "0")
os.environ.setdefault("HOST", "127.0.0.1")
os.environ.setdefault("PORT", "8017")

import requests  # noqa: E402
import torch  # noqa: E402,F401  (nạp thư viện CUDA trước để CTranslate2 dùng chung)
import uvicorn  # noqa: E402
from fastapi import Body, HTTPException, Request, Response  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from apps.openai_speech import app, engine  # noqa: E402  (ứng dụng FastAPI của VieNeu)

MT_DIR = os.environ.get("LT_MT_DIR", os.path.join(HERE, "models", "en2vi-ct2"))
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")


class Translator:
    """vinai-translate-en2vi-v2 (mBART) đã chuyển sang CTranslate2, chạy float16 trên GPU."""

    def __init__(self):
        import ctranslate2
        import transformers
        self.tok = transformers.AutoTokenizer.from_pretrained(MT_DIR, src_lang="en_XX")
        device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        self.tr = ctranslate2.Translator(MT_DIR, device=device,
                                         compute_type="float16" if device == "cuda" else "int8")
        self.device = device
        self.lock = threading.Lock()
        self("Hello, this is a warm-up sentence.")

    def __call__(self, text: str, beam: int = 3) -> str:
        sents = [s.strip() for s in _SPLIT.split(text.strip()) if s.strip()]
        if not sents:
            return ""
        src = [self.tok.convert_ids_to_tokens(self.tok.encode(s)) for s in sents]
        with self.lock:
            res = self.tr.translate_batch(src, target_prefix=[["vi_VN"]] * len(src), beam_size=beam,
                                          max_decoding_length=200, repetition_penalty=1.1)
        out = []
        for r in res:
            # Giả thuyết có thể kèm hoặc không kèm mã ngôn ngữ đích; skip_special_tokens lo việc bỏ nó.
            ids = self.tok.convert_tokens_to_ids(r.hypotheses[0])
            out.append(self.tok.decode(ids, skip_special_tokens=True).strip())
        return " ".join(out)


_MT: Translator | None = None
_MT_ERR = ""


def mt() -> Translator:
    global _MT
    if _MT is None:
        _MT = Translator()
    return _MT


class TrReq(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    beam: int = Field(3, ge=1, le=8)


@app.on_event("startup")
def _load_mt() -> None:
    global _MT_ERR
    try:
        mt()
    except Exception as e:   # noqa: BLE001
        _MT_ERR = f"{type(e).__name__}: {e}"
        print("MT load failed:", _MT_ERR, flush=True)


@app.post("/v1/translate")
def translate(req: TrReq):
    t = time.perf_counter()
    out = mt()(req.text, req.beam)
    return {"text": out, "ms": int((time.perf_counter() - t) * 1000)}


ASR_URL = os.environ.get("LT_ASR_URL", "http://127.0.0.1:8018")
_asr = requests.Session()


@app.post("/v1/asr")
def asr(request: Request, body: bytes = Body(b"", media_type="application/octet-stream")):
    # Chuyển tiếp nguyên các header X-LT-* (gửi theo phiên: chỉ phần âm thanh mới) và mã trả về (409 = gửi lại cả đệm).
    fwd = {k: v for k, v in request.headers.items() if k.lower().startswith("x-lt-")}
    try:
        r = _asr.post(ASR_URL + "/v1/asr", data=body, headers=fwd, timeout=10)
    except requests.RequestException as e:
        raise HTTPException(503, f"asr server: {type(e).__name__}")
    return Response(content=r.content, status_code=r.status_code, media_type="application/json")


def _asr_info() -> dict:
    try:
        r = _asr.get(ASR_URL + "/health", timeout=1)
        return {"ok": r.status_code == 200, "sessions": bool(r.json().get("sessions"))}
    except (requests.RequestException, ValueError):
        return {"ok": False, "sessions": False}


@app.get("/v1/engine")
def status():
    eng = engine()
    gpu = {}
    if torch.cuda.is_available():
        free, total = torch.cuda.mem_get_info()
        gpu = {"name": torch.cuda.get_device_name(0), "free_mb": free // 2**20, "total_mb": total // 2**20}
    return {"tts": {"backend": eng.backend, "active": eng.active, "max_streams": eng.max_streams},
            "mt": {"ok": _MT is not None, "device": getattr(_MT, "device", None), "error": _MT_ERR},
            "asr": _asr_info(),
            "gpu": gpu}


if __name__ == "__main__":
    uvicorn.run(app, host=os.environ["HOST"], port=int(os.environ["PORT"]), workers=1, log_level="info")
