# Live Translate EN → VI cho tai nghe (Bose QC35)

> Tài liệu thiết kế + quy trình triển khai. Đưa file này (kèm `live_translate.py` làm bản tham chiếu) cho Claude Code để dựng dự án.

## 1. Mục tiêu

Mọi âm thanh tiếng Anh phát trên máy (YouTube, Zoom/Meet, khóa học, game) → người dùng nghe **tiếng Việt** trong QC35, gần thời gian thực.

| Chỉ số | Mục tiêu v1 | Mục tiêu tối ưu |
|---|---|---|
| Trễ đầu-cuối (hết câu EN → bắt đầu nghe VI) | ≤ 2.5 s | ≤ 1.2 s |
| Trễ không tích luỹ | luôn < `max_lag` (6 s) | < 3 s |
| Chạy liên tục | 1 giờ không crash | — |

Ngoài phạm vi v1: dịch giọng của chính người dùng, nhiều người nói (diarization), nhân bản giọng gốc.

## 2. Ràng buộc phần cứng

- QC35 **không lập trình được** (không SDK/firmware mở) → toàn bộ xử lý chạy trên máy tính, tai nghe chỉ là đầu ra Bluetooth A2DP.
- **Không dùng mic QC35**: mở mic làm Bluetooth chuyển sang HFP (mono, ~16 kHz) → âm thanh tệ.
- Bluetooth tự cộng ~150–250 ms trễ, không bỏ được.

## 3. Định tuyến âm thanh

```
Ứng dụng (YouTube/Zoom) ──► thiết bị ảo (VB-Cable "CABLE Input" / BlackHole)
                                   │  (người dùng KHÔNG nghe trực tiếp tiếng gốc)
                                   ▼
                       live_translate (thu "CABLE Output")
                                   │
                ┌──────────────────┴───────────────────┐
                ▼                                      ▼
      tiếng gốc nhỏ (tuỳ chọn, ducking)       bản dịch tiếng Việt
                └──────────────────┬───────────────────┘
                                   ▼
                              Bose QC35
```

- Windows: cài **VB-Cable**, đặt *Default playback* = `CABLE Input`.
- macOS: cài **BlackHole 2ch**, đặt output hệ thống = BlackHole.
- **Cấm** thu loopback của chính QC35: bản dịch bị thu lại → vòng lặp phản hồi.

## 4. Kiến trúc pipeline

Mỗi khâu một thread, nối bằng queue; không khâu nào được chặn khâu thu âm.

```
[Capture 30ms block] → [VAD/Segmenter] → seg_q → [ASR] → tr_q → [Translate] → tts_q → [TTS] → [Player FIFO] → QC35
       │                                                                                         ▲
       └────────────────────────────── passthrough (tiếng gốc) ──────────────────────────────────┘
```

| Khâu | Lựa chọn v1 | Phương án thay thế / nâng cấp |
|---|---|---|
| Capture | `soundcard` (WASAPI / CoreAudio), mono, SR = SR của tai nghe | `pyaudiowpatch` |
| VAD | Energy VAD: ngưỡng dBFS, chốt câu sau 0.5 s lặng, tối đa 6 s (cắt tại block nhỏ tiếng nhất trong 40% cuối), pre-roll 0.25 s | silero-vad (tốt hơn khi có nhạc nền) |
| ASR | `faster-whisper` `small.en`, beam=1, `vad_filter`, prompt = 200 ký tự trước | `distil-large-v3` (GPU), whisper.cpp; streaming LocalAgreement |
| Dịch | Google (`deep-translator`) | LLM qua API kiểu OpenAI (Ollama `qwen2.5:7b`, LM Studio), kèm 3 cặp câu trước làm ngữ cảnh |
| TTS | `edge-tts` `vi-VN-HoaiMyNeural` / `NamMinhNeural`, decode bằng `miniaudio` | Piper / VieNeu-TTS (offline) |
| Player | `sounddevice` OutputStream callback, FIFO, mix tiếng gốc có ducking + gain ramp | — |

### Hợp đồng dữ liệu giữa các khâu

| Queue | Phần tử |
|---|---|
| `seg_q` | `(audio: float32[N] @ capture_sr, t_end: float)` |
| `tr_q` | `(text_en: str, t_end)` |
| `tts_q` | `(text_vi: str, t_end, translate_ms: int)` |
| Player | `enqueue_tts(pcm float32 @ out_sr)`, `push_orig(block)`, `backlog() -> giây` |

`t_end` (thời điểm chốt đoạn) đi theo suốt pipeline để đo trễ đầu-cuối.

## 5. Chính sách giữ trễ thấp (phần quan trọng nhất)

1. **Không bao giờ để trễ tích luỹ.** Khi bị dồn thì ưu tiên bỏ bớt hoặc nói nhanh lên, không xếp hàng vô hạn.
2. `seg_q` ≥ 3 đoạn → bỏ đoạn cũ nhất (ASR chậm hơn thời gian thực → báo đổi model).
3. Translate gom tất cả câu đang chờ trong `tr_q` thành **một** lượt dịch.
4. TTS đọc nhanh dần theo backlog: < 1.5 s → +0%; < 4 s → +15%; còn lại → +30% (cộng vào `--rate` cơ bản).
5. Backlog > `max_lag` → bỏ câu, log `SKIP`.
6. Passthrough tiếng gốc: trim bộ đệm ≤ 0.25 s để bù lệch đồng hồ giữa hai thiết bị.
7. Warm-up model ASR trước khi báo sẵn sàng.

### Ngân sách trễ ước tính

| Khâu | GPU | CPU |
|---|---|---|
| Chờ chốt câu (VAD) | 0.5 s | 0.5 s |
| ASR (đoạn ~3 s) | 0.15–0.3 s | 0.6–1.5 s |
| Dịch (Google / LLM 7B) | 0.2 s / 0.3–0.6 s | — |
| TTS edge-tts | 0.3–0.6 s | — |
| Bluetooth | 0.2 s | 0.2 s |
| **Tổng** | **~1.4–2.2 s** | **~2–3 s** |

Đòn bẩy giảm trễ theo thứ tự hiệu quả: TTS streaming (phát ngay chunk đầu thay vì chờ cả file) → `min_silence` 0.35 s → ASR streaming + dịch theo cụm (wait-k) → TTS offline cục bộ.

## 6. Cấu hình (CLI)

```
--list-devices
--capture "CABLE Output"     --output "Bose"
--model small.en             --device auto|cuda|cpu     --beam 1
--translator google|llm      --llm-url http://localhost:11434/v1   --llm-model qwen2.5:7b   (env LLM_API_KEY)
--voice vi-VN-HoaiMyNeural   --rate 10   --tts-volume 1.0
--original-volume 0.0        --duck 0.3
--max-lag 6                  --vad-db -42   --min-silence 0.5   --max-seg 6
```

## 7. Cấu trúc dự án đề xuất

```
live-translate/
├── live_translate/
│   ├── __main__.py        # CLI, khởi tạo thread, vòng thu âm ở main thread
│   ├── devices.py         # list/find thiết bị, ưu tiên WASAPI
│   ├── segmenter.py       # energy VAD (sau: silero)
│   ├── asr.py             # faster-whisper worker + lọc hallucination
│   ├── translate.py       # backend google / llm
│   ├── tts.py             # edge-tts worker, rate thích ứng
│   ├── player.py          # Fifo + Player (mix, ducking)
│   └── metrics.py         # đo trễ từng khâu, ghi CSV
├── tests/                 # test segmenter, fifo, player callback, e2e offline từ file wav
├── DESIGN.md
├── requirements.txt
└── README.md
```

## 8. Quy trình triển khai (từng giai đoạn cho Claude Code)

**Giai đoạn 0 – Môi trường**
- Python 3.10+, `pip install faster-whisper soundcard sounddevice numpy scipy edge-tts miniaudio deep-translator`.
- Cài VB-Cable/BlackHole; GPU: CUDA 12 + cuDNN 9 (cho ctranslate2 4.x).
- ✅ Xong khi: `--list-devices` thấy cả `CABLE Output` và `Bose`.

**Giai đoạn 1 – Đường âm thanh thuần (chưa có AI)**
- Thu `CABLE Output` → phát thẳng ra QC35 qua Player (passthrough 100%).
- ✅ Xong khi: nghe YouTube bình thường, không rè, chạy 10 phút không trôi trễ.

**Giai đoạn 2 – VAD + ASR**
- Segmenter + ASR worker, in `[EN]` kèm `asr ms`.
- ✅ Xong khi: phụ đề EN đúng với video thử; ASR nhanh hơn thời gian thực (RTF < 0.3).

**Giai đoạn 3 – Dịch + TTS + phát**
- Translate worker, TTS worker, ducking.
- ✅ Xong khi: nghe tiếng Việt liên tục 15 phút, trễ in ra ≤ 2.5 s, không có `SKIP` với video nói tốc độ bình thường.

**Giai đoạn 4 – Đo đạc & độ bền**
- `metrics.py`: ghi CSV `t_end, asr_ms, tr_ms, tts_ms, backlog, e2e` mỗi câu; in p50/p95 khi thoát.
- Test e2e offline: đưa file wav tiếng Anh vào thay cho capture, kiểm tra pipeline ra đủ câu.
- Xử lý lỗi mạng (retry 1 lần, rồi bỏ câu), tai nghe ngắt Bluetooth (mở lại stream).

**Giai đoạn 5 – Tối ưu trễ** (làm theo thứ tự ở mục 5, đo p95 trước và sau mỗi thay đổi)

**Giai đoạn 6 – Tiện dụng (tuỳ chọn)**
- Phím tắt bật/tắt dịch, tray icon, overlay phụ đề song song, file `config.toml`.

## 9. Kiểm thử

- Unit: Segmenter (lặng / câu ngắn bị bỏ / câu dài bị cắt ≤ `max_seg`), Fifo (pull/trim), Player callback (ducking, clip).
- Offline e2e: wav → pipeline với TTS/dịch giả lập (mock) → kiểm tra thứ tự và số câu.
- Thực tế: 3 loại nội dung — talk chậm (TED), podcast nhanh, video có nhạc nền; ghi p50/p95 trễ và tỉ lệ `SKIP`.

## 10. Lỗi hay gặp

| Triệu chứng | Nguyên nhân / cách xử lý |
|---|---|
| Âm thanh rè, mono | Mic QC35 đang bật (HFP) → tắt mic, chọn đúng thiết bị "Stereo/Headphones" |
| Bản dịch lặp vô tận | Đang thu loopback của QC35 → chuyển sang VB-Cable |
| `fromstring` / lỗi binary mode | `soundcard` cũ với numpy 2 → nâng soundcard hoặc `pip install "numpy<2"` |
| ASR ra "Thank you." khi im lặng | Hallucination Whisper → danh sách lọc + `no_speech_prob` |
| Nhạc nền làm cắt câu liên tục | Tăng `--vad-db` (vd. -35) hoặc chuyển silero-vad |
| `SKIP` nhiều | ASR/TTS chậm → model nhỏ hơn, GPU, hoặc giảm `--max-seg` |

## 11. Prompt gợi ý cho Claude Code

> Đọc `DESIGN.md` và bản tham chiếu `live_translate.py`. Tách thành package theo mục 7, làm lần lượt Giai đoạn 0 → 4 ở mục 8. Hết mỗi giai đoạn thì dừng lại, cho tôi lệnh chạy thử và tiêu chí "Xong khi". Viết test ở mục 9 trước khi chuyển giai đoạn. Không đổi các chính sách trễ ở mục 5 nếu chưa có số đo.
