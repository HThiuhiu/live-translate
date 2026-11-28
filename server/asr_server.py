"""Máy chủ NHẬN GIỌNG tiếng Anh trên GPU: Parakeet TDT 0.6B v2 (ONNX, CUDA).

Chạy ở môi trường riêng (env_asr: onnxruntime-gpu) để không đụng thư viện của bộ đọc.
Chỉ nghe ở 127.0.0.1:8018; lt_engine.py chuyển tiếp /v1/asr sang đây nên laptop chỉ cần 1 cổng.

  POST /v1/asr   thân = PCM s16le 16 kHz mono  ->  {"tokens": [...], "timestamps": [...], "ms": 35}
  GET  /health

Gửi theo phiên (không bắt buộc), để laptop chỉ phải gửi phần âm thanh MỚI của 1 đệm đang dài dần:
  X-LT-Session: mã phiên        X-LT-Start: vị trí tuyệt đối (số mẫu) của đầu đệm cần giải mã
  X-LT-From: vị trí tuyệt đối của mẫu đầu tiên trong thân (From = Start: thân là cả đệm)
  X-LT-Pad-End: số giây lặng thêm vào cuối trước khi giải mã
Máy chủ không còn phần đầu của đệm (vừa khởi động lại, phiên hết hạn) -> 409, laptop gửi lại cả đệm.
"""
from __future__ import annotations

import os
import time

import numpy as np
import onnxruntime as ort

try:
    ort.preload_dlls()            # nạp CUDA / cuDNN từ gói pip nvidia-*
except Exception as e:            # noqa: BLE001
    print("preload_dlls:", e, flush=True)

import onnx_asr  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

SR = 16000
MODEL = os.environ.get("LT_ASR_MODEL", "nemo-parakeet-tdt-0.6b-v2")
app = FastAPI(title="live-translate ASR")
# Tải model về thư mục thật (không phải cache toàn liên kết của Hugging Face): onnxruntime từ chối file
# trọng số nằm ngoài thư mục model ("External data path escapes model directory").
from huggingface_hub import snapshot_download  # noqa: E402

MODEL_DIR = snapshot_download(
    os.environ.get("LT_ASR_REPO", "istupakov/parakeet-tdt-0.6b-v2-onnx"),
    local_dir=os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "parakeet-v2"),
    allow_patterns=["config.json", "vocab.txt", "nemo128.onnx", "encoder-model.onnx", "encoder-model.onnx.data",
                    "decoder_joint-model.onnx"])
model = onnx_asr.load_model(MODEL, path=MODEL_DIR,
                            providers=["CUDAExecutionProvider", "CPUExecutionProvider"]).with_timestamps()
for _ in range(3):                # làm nóng (lần đầu CUDA còn cấp phát bộ nhớ)
    model.recognize(np.zeros(SR * 3, np.float32), sample_rate=SR)
PROVIDERS = ort.get_available_providers()
SESSIONS: dict[str, dict] = {}    # mã phiên -> {"start": vị trí tuyệt đối của buf[0], "buf": float32, "t": lần dùng cuối}
MAX_SESSION_S = 60                # 1 đệm không dài quá chừng này giây


@app.post("/v1/asr")
async def asr(req: Request):
    raw = await req.body()
    x = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
    sid = req.headers.get("x-lt-session")
    if sid:
        try:
            start, frm = int(req.headers["x-lt-start"]), int(req.headers["x-lt-from"])
        except (KeyError, ValueError):
            return JSONResponse({"error": "bad session headers"}, status_code=400)
        now = time.time()
        if frm != start:
            s = SESSIONS.get(sid)
            if s is None or s["start"] > start or s["start"] + len(s["buf"]) != frm or frm < start:
                return JSONResponse({"error": "resync"}, status_code=409)
            x = np.concatenate([s["buf"][start - s["start"]:], x])
        if len(x) > MAX_SESSION_S * SR:
            start += len(x) - MAX_SESSION_S * SR
            x = x[-MAX_SESSION_S * SR:]
        SESSIONS[sid] = {"start": start, "buf": x, "t": now}
        for k in [k for k, v in SESSIONS.items() if now - v["t"] > 120]:
            del SESSIONS[k]
    pad = min(5.0, max(0.0, float(req.headers.get("x-lt-pad-end") or 0)))
    if pad:
        x = np.concatenate([x, np.zeros(int(pad * SR), np.float32)])
    if len(x) < SR // 2:
        x = np.concatenate([x, np.zeros(SR // 2 - len(x), np.float32)])
    t = time.perf_counter()
    r = model.recognize(x, sample_rate=SR)
    return {"tokens": r.tokens or [], "timestamps": [float(v) for v in (r.timestamps or [])],
            "ms": int((time.perf_counter() - t) * 1000)}


@app.get("/health")
def health():
    return {"status": "ok", "model": MODEL, "providers": PROVIDERS, "sessions": True}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("ASR_PORT", "8018")), workers=1, log_level="warning")
