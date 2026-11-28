"""Máy chủ model chạy TẠI CHỖ (chỉ CPU của máy này), cùng giao thức HTTP với máy chủ GPU (`server/lt_engine.py`).

App nói chuyện với nó y như với máy GPU, chỉ khác địa chỉ. Chạy ở tiến trình riêng để:
- xin Windows cho chạy hết tốc lực (tiến trình nền bị hãm 2-3 lần, xem `winperf.py`) mà không đụng tiến trình lo âm thanh;
- model có treo hay chết thì app vẫn sống, bấm tắt / bật lại là xong.

  python -m live_translate serve --port 8027 [--parent PID]

  POST /v1/asr            thân = PCM s16le 16 kHz mono -> {"tokens": [...], "timestamps": [...], "ms": 400}
                          (gửi theo phiên bằng header X-LT-*: chỉ gửi phần âm thanh mới, như server/asr_server.py)
  POST /v1/translate      {"text": "..."} -> {"text": "...", "ms": 35}
  POST /v1/audio/speech   {"input": "...", "voice": "..."} -> PCM s16le 48 kHz, trả theo luồng
  GET  /v1/engine         trạng thái (đang tải model nào, lỗi gì)
  GET  /v1/voices | /health

Ba model (tải về ở lần chạy đầu, ~2 GB):
  nhận giọng  NVIDIA Parakeet TDT 0.6B v2, ONNX int8 (qua onnx-asr)      CC-BY-4.0
  dịch        quickmt-en-vi, CTranslate2 int8                           CC-BY-4.0
  đọc         VieNeu-TTS v3 Turbo, ONNX int8 (gói `vieneu`)             Apache-2.0
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

from .config import Config, LocalCfg
from .winperf import high_qos, parent_alive, perf_cores

SR = 16000
TTS_SR = 48000
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")


def say(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [ENGINE] {msg}", flush=True)


def threads_for(cfg: LocalCfg) -> dict[str, int]:
    """Số luồng cho từng model. Tự chọn theo số nhân mạnh: đọc là việc nặng và phải kịp thời gian thực nên được nhiều nhất."""
    # Đo 2026-11-28 trên máy 6 nhân mạnh, cả 3 model cùng chạy: 4 / 2 / 4 luồng nhanh bằng hoặc hơn 6 / 2 / 6
    # (giải mã 380 so với 384 ms, tới tiếng đầu 272 so với 316 ms) vì ít tranh nhau hơn.
    p = perf_cores()
    n = max(2, min(4, round(p * 2 / 3)))
    auto = {"asr": n, "mt": 2, "tts": n}
    return {"asr": cfg.asr_threads or auto["asr"], "mt": cfg.mt_threads or auto["mt"], "tts": cfg.tts_threads or auto["tts"]}


# ---------------------------------------------------------------------------- model
class Asr:
    name = "parakeet-tdt-0.6b-v2 int8"

    def __init__(self, cfg: Config, threads: int):
        import onnx_asr
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        self.model = onnx_asr.load_model(cfg.asr.model, quantization=cfg.asr.quantization or None,
                                         sess_options=so).with_timestamps()
        self.lock = threading.Lock()
        self.sessions: dict[str, dict] = {}
        self.recognize(np.zeros(SR, np.float32))

    def recognize(self, x: np.ndarray) -> tuple[list[str], list[float]]:
        if len(x) < SR // 2:
            x = np.concatenate([x, np.zeros(SR // 2 - len(x), np.float32)])
        with self.lock:
            r = self.model.recognize(x.astype(np.float32, copy=False), sample_rate=SR)
        return list(r.tokens or []), [float(v) for v in (r.timestamps or [])]

    def buffer(self, sid: str, start: int, frm: int, x: np.ndarray) -> np.ndarray | None:
        """Ghép phần âm thanh mới vào đệm của phiên. None = không còn phần đầu (báo 409 để bên kia gửi lại cả đệm)."""
        now = time.time()
        if frm != start:
            s = self.sessions.get(sid)
            if s is None or s["start"] > start or s["start"] + len(s["buf"]) != frm or frm < start:
                return None
            x = np.concatenate([s["buf"][start - s["start"]:], x])
        if len(x) > 60 * SR:
            start += len(x) - 60 * SR
            x = x[-60 * SR:]
        self.sessions[sid] = {"start": start, "buf": x, "t": now}
        for k in [k for k, v in self.sessions.items() if now - v["t"] > 120]:
            del self.sessions[k]
        return x


class Mt:
    """quickmt-en-vi (mặc định), hoặc 1 thư mục model CTranslate2 kiểu mBART do người dùng tự chuẩn bị (vd vinai-translate)."""

    REPO = "quickmt/quickmt-en-vi"

    def __init__(self, cfg: LocalCfg, threads: int):
        import ctranslate2
        self.kind = "quickmt" if cfg.mt_model in ("", "quickmt") else "mbart"
        if self.kind == "quickmt":
            import sentencepiece as spm
            from huggingface_hub import snapshot_download
            d = Path(snapshot_download(self.REPO, allow_patterns=["model.bin", "*.spm.model", "config.json", "*vocabulary.json"]))
            self.src = spm.SentencePieceProcessor(model_file=str(d / "src.spm.model"))
            self.tgt = spm.SentencePieceProcessor(model_file=str(d / "tgt.spm.model"))
            self.name = "quickmt-en-vi int8"
        else:
            import transformers
            d = Path(cfg.mt_model)
            if not (d / "model.bin").exists():
                raise FileNotFoundError(f"local.mt_model = '{cfg.mt_model}': không thấy model.bin trong thư mục đó")
            self.tok = transformers.AutoTokenizer.from_pretrained(str(d), src_lang="en_XX")
            self.name = f"{d.name} int8"
        self.tr = ctranslate2.Translator(str(d), device="cpu", compute_type="int8", intra_threads=threads)
        self.lock = threading.Lock()
        self("Hello, this is a warm-up sentence.")

    def __call__(self, text: str) -> str:
        sents = [s.strip() for s in _SPLIT.split(text.strip()) if s.strip()]
        if not sents:
            return ""
        with self.lock:
            if self.kind == "quickmt":
                src = [t + ["</s>"] for t in self.src.encode(sents, out_type=str)]
                res = self.tr.translate_batch(src, beam_size=2, max_decoding_length=200, repetition_penalty=1.1)
                out = [self.tgt.decode(r.hypotheses[0]) for r in res]
            else:
                src = [self.tok.convert_ids_to_tokens(self.tok.encode(s)) for s in sents]
                res = self.tr.translate_batch(src, target_prefix=[["vi_VN"]] * len(src), beam_size=3,
                                              max_decoding_length=200, repetition_penalty=1.1)
                out = [self.tok.decode(self.tok.convert_tokens_to_ids(r.hypotheses[0]), skip_special_tokens=True) for r in res]
        return " ".join(o.replace("️", "").strip() for o in out).strip()


class Tts:
    def __init__(self, cfg: LocalCfg, threads: int):
        from vieneu import Vieneu
        self.tts = Vieneu(precision=cfg.tts_precision, threads=threads)
        self.name = f"vieneu-v3-turbo onnx {cfg.tts_precision}"
        self.lock = threading.Lock()                 # CPU: mỗi lúc 1 luồng đọc (2 luồng cùng lúc là không kịp thời gian thực)
        self.active = 0
        self._voices = [{"id": v, "name": label} for label, v in self.tts.list_preset_voices()]
        self.default = self._voices[0]["id"] if self._voices else ""
        for _ in self.stream("Xin chào.", None):
            pass

    def voices(self) -> list[dict]:
        return self._voices

    def stream(self, text: str, voice: str | None):
        ids = {v["id"] for v in self._voices}
        v = voice if voice in ids else self.default
        with self.lock:
            self.active = 1
            try:
                for chunk in self.tts.infer_stream(text, voice=v):
                    if chunk is not None and len(chunk):
                        yield np.asarray(chunk, dtype=np.float32)
            finally:
                self.active = 0


# ---------------------------------------------------------------------------- trạng thái + nạp model
class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.threads = threads_for(cfg.local)
        self.asr: Asr | None = None
        self.mt: Mt | None = None
        self.tts: Tts | None = None
        self.loading = "khởi động"
        self.errors: dict[str, str] = {}
        self.t0 = time.time()

    def load(self) -> None:
        steps = [("asr", "nhận giọng (Parakeet, ~650 MB ở lần đầu)", lambda: Asr(self.cfg, self.threads["asr"])),
                 ("mt", "dịch (quickmt-en-vi, ~400 MB ở lần đầu)", lambda: Mt(self.cfg.local, self.threads["mt"])),
                 ("tts", "đọc (VieNeu-TTS, ~500 MB ở lần đầu)", lambda: Tts(self.cfg.local, self.threads["tts"]))]
        for key, label, make in steps:
            self.loading = f"đang nạp model {label}"
            say(self.loading)
            t = time.time()
            try:
                setattr(self, key, make())
                say(f"xong {key} sau {time.time() - t:.1f}s: {getattr(self, key).name}")
            except Exception as e:   # noqa: BLE001
                self.errors[key] = f"{type(e).__name__}: {e}"
                say(f"LỖI nạp {key}: {self.errors[key]}")
        self.loading = ""
        say(f"sẵn sàng sau {time.time() - self.t0:.1f}s | luồng: {self.threads} | nhân mạnh: {perf_cores()}")

    def status(self) -> dict:
        return {"local": True, "ready": not self.loading, "loading": self.loading,
                "tts": {"backend": self.tts.name if self.tts else "", "ok": self.tts is not None,
                        "active": self.tts.active if self.tts else 0, "max_streams": 1, "error": self.errors.get("tts", "")},
                "mt": {"ok": self.mt is not None, "device": "cpu", "model": self.mt.name if self.mt else "",
                       "error": self.errors.get("mt", "")},
                "asr": {"ok": self.asr is not None, "sessions": True, "model": Asr.name, "error": self.errors.get("asr", "")},
                "cpu": {"perf_cores": perf_cores(), "threads": self.threads}}


# ---------------------------------------------------------------------------- HTTP
def make_handler(eng: Engine):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def do_GET(self) -> None:
            if self.path == "/v1/engine":
                return self._json(200, eng.status())
            if self.path == "/health":
                return self._json(200, {"status": "ok", "local": True, "ready": not eng.loading})
            if self.path == "/v1/voices":
                return self._json(200, {"object": "list", "data": eng.tts.voices() if eng.tts else []})
            self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            body = self._body()
            try:
                if self.path == "/v1/asr":
                    return self._asr(body)
                if self.path == "/v1/translate":
                    return self._translate(body)
                if self.path == "/v1/audio/speech":
                    return self._speech(body)
            except (BrokenPipeError, ConnectionError):
                return
            except Exception as e:   # noqa: BLE001
                say(f"lỗi {self.path}: {type(e).__name__}: {e}")
                try:
                    return self._json(500, {"error": f"{type(e).__name__}: {e}"})
                except OSError:
                    return
            self._json(404, {"error": "not found"})

        def _asr(self, body: bytes) -> None:
            if eng.asr is None:
                return self._json(503, {"error": eng.errors.get("asr") or eng.loading or "asr chưa sẵn sàng"})
            x = np.frombuffer(body[: len(body) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
            sid = self.headers.get("X-LT-Session")
            if sid:
                try:
                    start, frm = int(self.headers["X-LT-Start"]), int(self.headers["X-LT-From"])
                except (TypeError, ValueError):
                    return self._json(400, {"error": "bad session headers"})
                x = eng.asr.buffer(sid, start, frm, x)
                if x is None:
                    return self._json(409, {"error": "resync"})
            pad = min(5.0, max(0.0, float(self.headers.get("X-LT-Pad-End") or 0)))
            if pad:
                x = np.concatenate([x, np.zeros(int(pad * SR), np.float32)])
            t = time.perf_counter()
            tokens, stamps = eng.asr.recognize(x)
            self._json(200, {"tokens": tokens, "timestamps": stamps, "ms": int((time.perf_counter() - t) * 1000)})

        def _translate(self, body: bytes) -> None:
            if eng.mt is None:
                return self._json(503, {"error": eng.errors.get("mt") or eng.loading or "mt chưa sẵn sàng"})
            text = str(json.loads(body or b"{}").get("text", ""))[:2000]
            t = time.perf_counter()
            out = eng.mt(text)
            self._json(200, {"text": out, "ms": int((time.perf_counter() - t) * 1000)})

        def _speech(self, body: bytes) -> None:
            if eng.tts is None:
                return self._json(503, {"error": eng.errors.get("tts") or eng.loading or "tts chưa sẵn sàng"})
            req = json.loads(body or b"{}")
            text = str(req.get("input", "")).strip()
            if not text:
                return self._json(400, {"error": "input rỗng"})
            self.send_response(200)
            self.send_header("Content-Type", "audio/pcm")
            self.send_header("X-Sample-Rate", str(TTS_SR))
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            gen = eng.tts.stream(text, req.get("voice"))
            try:
                for chunk in gen:
                    pcm = (np.clip(chunk, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                    self.wfile.write(f"{len(pcm):X}\r\n".encode("ascii") + pcm + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            finally:
                gen.close()                   # bên kia ngắt giữa chừng (tắt dịch): dừng sinh tiếng ngay

        def log_message(self, *args) -> None:
            pass

    return Handler


def main(argv: list[str] | None = None) -> int:
    from . import config as config_mod
    ap = argparse.ArgumentParser(prog="live_translate.local_engine")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--parent", type=int, default=0, help="PID của app: app chết thì máy chủ này tự thoát")
    args = ap.parse_args(argv)
    return serve(config_mod.load(), args.port, args.parent)


def serve(cfg: Config, port: int = 0, parent: int = 0) -> int:
    for s in (sys.stdout, sys.stderr):
        if s is not None and hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    port = port or cfg.local.port
    say(f"tắt hãm tốc của Windows cho tiến trình này: {'được' if high_qos() else 'không được'}")
    eng = Engine(cfg)
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(eng))
    except OSError as e:
        say(f"không mở được cổng {port}: {e}")
        return 2
    srv.daemon_threads = True
    threading.Thread(target=eng.load, name="load", daemon=True).start()
    if parent:
        def watch() -> None:
            while parent_alive(parent):
                time.sleep(2.0)
            say("app đã thoát: máy chủ model tự dừng")
            os._exit(0)
        threading.Thread(target=watch, name="parent", daemon=True).start()
    say(f"nghe ở http://127.0.0.1:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
