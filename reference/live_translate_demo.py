#!/usr/bin/env python3
"""
live_translate.py — Nghe âm thanh tiếng Anh trên máy tính -> phát tiếng Việt vào tai nghe (vd. Bose QC35).

Luồng xử lý (mỗi khâu một thread, nối bằng queue để không khâu nào chặn khâu nào):

  [Capture]  bắt âm thanh hệ thống (VB-Cable / BlackHole)  ──► (tuỳ chọn) phát tiếng gốc nhỏ vào tai nghe
      │ energy-VAD cắt theo khoảng lặng (tối đa --max-seg giây, cắt ở điểm nhỏ tiếng nhất)
      ▼
  [ASR]      faster-whisper (EN)
      ▼
  [Dịch]     Google (deep-translator) hoặc LLM bất kỳ có API kiểu OpenAI (Ollama, LM Studio, OpenAI...)
      ▼
  [TTS]      edge-tts giọng Việt (HoaiMy / NamMinh), tự đọc nhanh hơn khi bị dồn
      ▼
  [Player]   sounddevice -> tai nghe; tự hạ tiếng gốc (ducking) khi đang đọc bản dịch

Chạy:  python live_translate.py --list-devices
       python live_translate.py --capture "CABLE Output" --output "Bose"
"""
import argparse
import asyncio
import collections
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.request

import numpy as np

ASR_SR = 16000
BLOCK_SEC = 0.03  # 30 ms mỗi block thu âm


def log(tag, msg):
    print(f"{time.strftime('%H:%M:%S')} [{tag}] {msg}", flush=True)


def ms_since(t0):
    return int((time.time() - t0) * 1000)


# ───────────────────────────── Thiết bị âm thanh ─────────────────────────────
HOSTAPI_PREF = ["Windows WASAPI", "Core Audio", "Windows DirectSound", "MME"]


def list_devices():
    import soundcard as sc
    import sounddevice as sd

    print("\n== Nguồn thu (dùng cho --capture) ==")
    for m in sc.all_microphones(include_loopback=True):
        print(f"   {m.name}{'   (loopback)' if m.isloopback else ''}")
    print("\n== Thiết bị phát (dùng cho --output) ==")
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0:
            api = sd.query_hostapis(d["hostapi"])["name"]
            print(f"   [{i}] {d['name']}   ({api}, {int(d['default_samplerate'])} Hz)")
    print()


def find_output(name):
    import sounddevice as sd

    cands = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0 and name.lower() in d["name"].lower():
            api = sd.query_hostapis(d["hostapi"])["name"]
            rank = HOSTAPI_PREF.index(api) if api in HOSTAPI_PREF else len(HOSTAPI_PREF)
            cands.append((rank, i, d))
    if not cands:
        raise SystemExit(f"Không thấy thiết bị phát nào chứa '{name}'. Chạy --list-devices để xem tên.")
    cands.sort(key=lambda c: c[0])
    _, idx, info = cands[0]
    return idx, info


def find_capture(name):
    import soundcard as sc

    for m in sc.all_microphones(include_loopback=True):
        if name.lower() in m.name.lower():
            return m
    raise SystemExit(f"Không thấy nguồn thu nào chứa '{name}'. Chạy --list-devices để xem tên.")


# ───────────────────────────── Bộ đệm phát ─────────────────────────────
class Fifo:
    """Hàng đợi mẫu âm thanh float32, kéo ra theo số mẫu."""

    def __init__(self):
        self.q = collections.deque()
        self.pos = 0
        self.n = 0

    def push(self, a):
        if len(a):
            self.q.append(a)
            self.n += len(a)

    def pull(self, k):
        out = np.zeros(k, np.float32)
        i = 0
        while i < k and self.q:
            cur = self.q[0]
            t = min(k - i, len(cur) - self.pos)
            out[i:i + t] = cur[self.pos:self.pos + t]
            i += t
            self.pos += t
            if self.pos >= len(cur):
                self.q.popleft()
                self.pos = 0
        self.n -= i
        return out, i

    def trim(self, max_n):
        """Bỏ mẫu cũ nhất để bộ đệm không dài quá max_n (chống trôi đồng hồ giữa 2 thiết bị)."""
        while self.n > max_n and self.q:
            cur = self.q[0]
            drop = min(len(cur) - self.pos, self.n - max_n)
            self.pos += drop
            self.n -= drop
            if self.pos >= len(cur):
                self.q.popleft()
                self.pos = 0


class Player:
    def __init__(self, device_index, sr, channels, orig_volume, duck):
        self.sr = sr
        self.channels = channels
        self.device_index = device_index
        self.orig_volume = orig_volume
        self.duck = duck
        self.lock = threading.Lock()
        self.tts = Fifo()
        self.orig = Fifo()
        self.gain = orig_volume
        self.stream = None

    def start(self):
        import sounddevice as sd

        self.stream = sd.OutputStream(
            device=self.device_index, samplerate=self.sr, channels=self.channels,
            dtype="float32", latency="low", callback=self._cb)
        self.stream.start()

    def stop(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()

    def backlog(self):
        """Số giây bản dịch đang chờ phát."""
        with self.lock:
            return self.tts.n / self.sr

    def enqueue_tts(self, pcm):
        with self.lock:
            self.tts.push(pcm.astype(np.float32))

    def push_orig(self, block):
        if self.orig_volume <= 0:
            return
        with self.lock:
            self.orig.push(block)
            self.orig.trim(int(self.sr * 0.25))

    def _cb(self, outdata, frames, timeinfo, status):
        with self.lock:
            out, n_tts = self.tts.pull(frames)
            if self.orig_volume > 0:
                orig, _ = self.orig.pull(frames)
                target = self.orig_volume * (self.duck if n_tts > 0 else 1.0)
                ramp = np.linspace(self.gain, target, frames, dtype=np.float32)  # tránh tiếng "tách"
                self.gain = target
                out += orig * ramp
        outdata[:] = np.clip(out, -1.0, 1.0)[:, None]


# ───────────────────────────── VAD / cắt câu ─────────────────────────────
def rms_db(b):
    return 20.0 * np.log10(np.sqrt(np.mean(b * b)) + 1e-9)


class Segmenter:
    """VAD theo năng lượng: gom block có tiếng, nhả đoạn khi gặp khoảng lặng
    hoặc khi dài quá max_seg (cắt ở block nhỏ tiếng nhất trong 40% cuối)."""

    def __init__(self, sr, thr_db=-42.0, min_silence=0.5, min_speech=0.35, max_seg=6.0, pre_roll=0.25):
        self.sr = sr
        self.thr = thr_db
        self.min_sil = max(1, int(min_silence / BLOCK_SEC))
        self.min_sp = max(1, int(min_speech / BLOCK_SEC))
        self.max_blocks = int(max_seg / BLOCK_SEC)
        self.tail = int(0.15 / BLOCK_SEC)
        self.pre = collections.deque(maxlen=max(1, int(pre_roll / BLOCK_SEC)))
        self._reset()

    def _reset(self):
        self.active = False
        self.buf = []
        self.silence = 0
        self.voiced = 0

    @staticmethod
    def _join(items):
        return np.concatenate([b for b, _ in items]).astype(np.float32)

    def push(self, b):
        e = rms_db(b)
        if not self.active:
            self.pre.append((b, e))
            if e > self.thr:
                self.active = True
                self.buf = list(self.pre)
                self.pre.clear()
                self.voiced, self.silence = 1, 0
            return None

        self.buf.append((b, e))
        if e > self.thr:
            self.voiced += 1
            self.silence = 0
        else:
            self.silence += 1

        if self.silence >= self.min_sil:
            keep = len(self.buf) - self.silence + self.tail
            seg, voiced = self.buf[:keep], self.voiced
            self._reset()
            return self._join(seg) if voiced >= self.min_sp else None

        if len(self.buf) >= self.max_blocks:
            start = int(len(self.buf) * 0.6)
            k = start + int(np.argmin([x[1] for x in self.buf[start:]]))
            seg, rest = self.buf[:k + 1], self.buf[k + 1:]
            self.buf = rest
            self.voiced = sum(1 for _, x in rest if x > self.thr)
            self.silence = 0
            return self._join(seg)
        return None


# ───────────────────────────── ASR ─────────────────────────────
HALLUCINATIONS = {
    "you", "thank you", "thank you.", "thanks for watching", "thanks for watching!",
    "thank you for watching", "thank you for watching.", "bye", "bye.", "so", "okay", "oh",
    "please subscribe", "subtitles by the amara.org community",
}


def is_hallucination(t):
    s = t.strip().lower()
    return len(s) < 2 or s in HALLUCINATIONS or not re.search(r"[a-z0-9]", s)


def pick_device(pref):
    if pref != "auto":
        return pref, ("float16" if pref == "cuda" else "int8")
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    return "cpu", "int8"


def asr_worker(args, cap_sr, seg_q, tr_q, stop):
    from faster_whisper import WhisperModel
    from scipy.signal import resample_poly

    device, ctype = pick_device(args.device)
    log("ASR", f"đang nạp model {args.model} trên {device}/{ctype} ...")
    model = WhisperModel(args.model, device=device, compute_type=ctype)
    list(model.transcribe(np.zeros(ASR_SR, np.float32), language="en")[0])  # warm-up
    log("ASR", "sẵn sàng — bật video/audio tiếng Anh lên nhé.")

    g = int(np.gcd(ASR_SR, cap_sr))
    up, down = ASR_SR // g, cap_sr // g
    prev = ""
    while not stop.is_set():
        try:
            audio, t_end = seg_q.get(timeout=0.2)
        except queue.Empty:
            continue
        t0 = time.time()
        x = audio if cap_sr == ASR_SR else resample_poly(audio, up, down).astype(np.float32)
        segs, _ = model.transcribe(
            x, language="en", beam_size=args.beam, vad_filter=True,
            condition_on_previous_text=False, without_timestamps=True,
            initial_prompt=prev[-200:] or None)
        text = " ".join(s.text.strip() for s in segs
                        if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0).strip()
        if not text or is_hallucination(text):
            continue
        prev = (prev + " " + text)[-400:]
        log("EN", f"{text}   (asr {ms_since(t0)} ms)")
        tr_q.put((text, t_end))


# ───────────────────────────── Dịch ─────────────────────────────
SYS_PROMPT = (
    "Bạn là phiên dịch viên cabin. Dịch câu tiếng Anh người dùng gửi sang tiếng Việt văn nói, "
    "tự nhiên, ngắn gọn, dễ nghe. Giữ nguyên tên riêng và thuật ngữ kỹ thuật phổ biến. "
    "Câu có thể bị cắt dở, cứ dịch phần đang có. Chỉ trả về bản dịch, không giải thích."
)


class Translator:
    def __init__(self, args):
        self.backend = args.translator
        self.hist = collections.deque(maxlen=3)  # vài câu trước làm ngữ cảnh cho LLM
        if self.backend == "google":
            from deep_translator import GoogleTranslator
            self.g = GoogleTranslator(source="en", target="vi")
        else:
            self.url = args.llm_url.rstrip("/") + "/chat/completions"
            self.model = args.llm_model
            self.key = os.environ.get("LLM_API_KEY", "none")

    def __call__(self, text):
        if self.backend == "google":
            return (self.g.translate(text) or "").strip()
        msgs = [{"role": "system", "content": SYS_PROMPT}]
        for en, vi in self.hist:
            msgs += [{"role": "user", "content": en}, {"role": "assistant", "content": vi}]
        msgs.append({"role": "user", "content": text})
        body = json.dumps({"model": self.model, "messages": msgs,
                           "temperature": 0.2, "stream": False}).encode()
        req = urllib.request.Request(self.url, data=body, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {self.key}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            out = json.load(r)["choices"][0]["message"]["content"]
        out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
        self.hist.append((text, out))
        return out


def translate_worker(args, tr_q, tts_q, stop):
    tr = Translator(args)
    while not stop.is_set():
        try:
            text, t_end = tr_q.get(timeout=0.2)
        except queue.Empty:
            continue
        # Nếu ASR đã đẩy thêm câu trong lúc chờ -> gộp lại dịch một lần (ít lượt gọi, ngữ cảnh tốt hơn)
        while True:
            try:
                more, t_end = tr_q.get_nowait()
                text += " " + more
            except queue.Empty:
                break
        t0 = time.time()
        try:
            vi = tr(text)
        except Exception as e:
            log("ERR", f"dịch lỗi: {e}")
            continue
        if vi:
            tts_q.put((vi, t_end, ms_since(t0)))


# ───────────────────────────── TTS ─────────────────────────────
def tts_worker(args, tts_q, player, stop):
    import edge_tts
    import miniaudio

    loop = asyncio.new_event_loop()

    async def synth(text, rate):
        c = edge_tts.Communicate(text, args.voice, rate=rate)
        buf = bytearray()
        async for ch in c.stream():
            if ch["type"] == "audio":
                buf += ch["data"]
        return bytes(buf)

    while not stop.is_set():
        try:
            vi, t_end, tr_ms = tts_q.get(timeout=0.2)
        except queue.Empty:
            continue
        lag = player.backlog()
        if lag > args.max_lag:
            log("SKIP", f"đang trễ {lag:.1f}s > {args.max_lag}s, bỏ câu: {vi}")
            continue
        boost = 0 if lag < 1.5 else 15 if lag < 4 else 30  # bị dồn thì đọc nhanh hơn
        rate = f"{args.rate + boost:+d}%"
        t0 = time.time()
        try:
            mp3 = loop.run_until_complete(synth(vi, rate))
        except Exception as e:
            log("ERR", f"TTS lỗi: {e}")
            continue
        if not mp3:
            continue
        dec = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.FLOAT32,
                               nchannels=1, sample_rate=player.sr)
        pcm = np.frombuffer(dec.samples, dtype=np.float32) * args.tts_volume
        e2e = time.time() - t_end + player.backlog()
        player.enqueue_tts(pcm)
        log("VI", f"{vi}   (dịch {tr_ms} ms, tts {ms_since(t0)} ms, rate {rate} | trễ ≈ {e2e:.1f}s)")


# ───────────────────────────── main ─────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="Dịch realtime âm thanh máy tính EN -> VI ra tai nghe")
    ap.add_argument("--list-devices", action="store_true", help="liệt kê thiết bị rồi thoát")
    ap.add_argument("--capture", default="CABLE Output", help="tên (một phần) nguồn thu âm thanh hệ thống")
    ap.add_argument("--output", default="Bose", help="tên (một phần) tai nghe")
    ap.add_argument("--model", default="small.en", help="tiny.en / base.en / small.en / medium.en / distil-large-v3")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--beam", type=int, default=1, help="beam size ASR (1 = nhanh nhất)")
    ap.add_argument("--translator", default="google", choices=["google", "llm"])
    ap.add_argument("--llm-url", default="http://localhost:11434/v1", help="API kiểu OpenAI (mặc định Ollama)")
    ap.add_argument("--llm-model", default="qwen2.5:7b")
    ap.add_argument("--voice", default="vi-VN-HoaiMyNeural", help="hoặc vi-VN-NamMinhNeural")
    ap.add_argument("--rate", type=int, default=10, help="tốc độ đọc cơ bản, %%")
    ap.add_argument("--tts-volume", type=float, default=1.0)
    ap.add_argument("--original-volume", type=float, default=0.0,
                    help="phát kèm tiếng gốc với âm lượng này (0 = chỉ nghe tiếng Việt), vd 0.3")
    ap.add_argument("--duck", type=float, default=0.3, help="hệ số hạ tiếng gốc khi đang đọc bản dịch")
    ap.add_argument("--max-lag", type=float, default=6.0, help="trễ quá số giây này thì bỏ câu để đuổi kịp")
    ap.add_argument("--vad-db", type=float, default=-42.0, help="ngưỡng có tiếng (dBFS); nhạc nền to thì tăng lên")
    ap.add_argument("--min-silence", type=float, default=0.5, help="khoảng lặng để chốt câu (giây)")
    ap.add_argument("--max-seg", type=float, default=6.0, help="độ dài tối đa một đoạn gửi ASR (giây)")
    args = ap.parse_args()

    if args.list_devices:
        list_devices()
        return

    if args.output.lower() in args.capture.lower():
        log("WARN", "Nguồn thu trùng tai nghe -> bản dịch sẽ bị thu lại (vòng lặp). Hãy dùng VB-Cable/BlackHole.")

    out_idx, out_info = find_output(args.output)
    sr = int(out_info["default_samplerate"])
    channels = min(2, int(out_info["max_output_channels"]))
    mic = find_capture(args.capture)
    log("DEV", f"thu: {mic.name}  ->  phát: {out_info['name']} ({sr} Hz)")

    stop = threading.Event()
    seg_q, tr_q, tts_q = queue.Queue(), queue.Queue(), queue.Queue()
    player = Player(out_idx, sr, channels, args.original_volume, args.duck)
    player.start()

    workers = [
        threading.Thread(target=asr_worker, args=(args, sr, seg_q, tr_q, stop), daemon=True),
        threading.Thread(target=translate_worker, args=(args, tr_q, tts_q, stop), daemon=True),
        threading.Thread(target=tts_worker, args=(args, tts_q, player, stop), daemon=True),
    ]
    for w in workers:
        w.start()

    seg = Segmenter(sr, args.vad_db, args.min_silence, 0.35, args.max_seg)
    frames = int(sr * BLOCK_SEC)
    # Thu âm ở main thread (soundcard trên Windows ổn định nhất khi chạy ở thread chính)
    try:
        with mic.recorder(samplerate=sr, channels=1, blocksize=frames) as rec:
            while True:
                b = rec.record(numframes=frames)
                b = (b.mean(axis=1) if b.ndim == 2 else b).astype(np.float32)
                player.push_orig(b)
                s = seg.push(b)
                if s is not None:
                    if seg_q.qsize() >= 3:  # ASR không kịp -> bỏ đoạn cũ nhất
                        try:
                            seg_q.get_nowait()
                            log("SKIP", "ASR chậm hơn thời gian thực, bỏ 1 đoạn (thử model nhỏ hơn / GPU)")
                        except queue.Empty:
                            pass
                    seg_q.put((s, time.time()))
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        player.stop()
        log("BYE", "đã dừng.")


if __name__ == "__main__":
    main()
