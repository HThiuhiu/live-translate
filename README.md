# Live Translate EN → VI

[![tests](https://github.com/HThiuhiu/live-translate/actions/workflows/tests.yml/badge.svg)](https://github.com/HThiuhiu/live-translate/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Mọi âm thanh **tiếng Anh** đang phát trên máy tính (YouTube, khoá học, họp trực tuyến...) được dịch và **đọc ra tiếng Việt**
gần như ngay lúc đó. Chạy hoàn toàn trên máy bạn: không cần GPU, không cần tài khoản, không gọi API AI nào.

> **English:** Real-time English → Vietnamese speech translation for any audio playing on a Windows PC. Streaming ASR
> (Parakeet) → clause-level MT (quickmt) → Vietnamese TTS (VieNeu), all running locally on CPU. A browser extension can delay
> the video picture so that picture, original audio and the Vietnamese voice stay in sync. MIT licensed. Docs are in Vietnamese.

```
App đang phát tiếng (trình duyệt, Zoom...)
        │  thu riêng tiếng của app đó (không cần driver)
        ▼
  nhận giọng tiếng Anh ─► cắt thành mẩu câu ─► dịch Anh → Việt ─► đọc tiếng Việt
   (Parakeet, theo luồng)                        (quickmt)          (VieNeu-TTS)
        │                                                               │
        └──────────── tiếng gốc nhỏ + tiếng Việt ───────────────────────┴──► loa / tai nghe
```

## Nó làm được gì

- **Dịch theo luồng**: không chờ hết câu. Người nói dứt một mẩu câu, khoảng 1-2 giây sau bạn nghe tiếng Việt.
- **Khớp với hình** (video trong Chrome / Edge): extension giữ hình trễ lại vài giây, nên người trong video mở miệng là
  nghe đúng câu tiếng Việt đó.
- **Giọng đọc tự nhiên**, tốc độ gần với người nói. Có thể bật kiểu giọng theo người nói (nam đọc giọng nam, nữ đọc giọng nữ).
- **Một nút bật / tắt** (nút nổi `VI`, khay hệ thống, `Ctrl+Alt+T`, nút trên trình duyệt). Tắt là nghe như bình thường.
- **Không đụng hệ thống**: không cài driver, không đổi loa mặc định, không tự chạy cùng Windows.

## Máy cần gì

| | Tối thiểu | Nên có |
|---|---|---|
| Hệ điều hành | Windows 10 bản 2004 | Windows 11 |
| CPU | 4 nhân, có AVX2 | 6 nhân mạnh trở lên (Intel đời 12+, Ryzen 5000+) |
| RAM | 8 GB (app dùng ~2 GB) | 16 GB |
| Đĩa | 3 GB (model ~2 GB) | |
| GPU | không cần | |
| Python | 3.11 trở lên | 3.12 |

Chưa đo trên máy 4 nhân: bộ đọc tiếng Việt có thể không kịp thời gian thực. Xem [Máy yếu](#máy-yếu).

## Cài

1. Cài [Python 3.12](https://www.python.org/downloads/) (tick *Add python.exe to PATH*).
2. Tải repo này về: nút **Code → Download ZIP** rồi giải nén, hoặc
   `git clone https://github.com/HThiuhiu/live-translate.git`.
3. Mở PowerShell trong thư mục vừa giải nén và chạy:

```
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

Lệnh này tạo môi trường riêng trong thư mục `.venv` (~480 MB), cài các gói, tạo lối tắt **Live Translate** trên Desktop và chạy tự kiểm
(vài phút). Model (~2 GB) được tải ở lần bật dịch đầu tiên.
Không cần quyền admin. Gỡ: xoá thư mục và lối tắt.

## Dùng

Bấm đúp lối tắt **Live Translate**. Hiện một nút nhỏ `VI` ở góc màn hình và một biểu tượng ở khay hệ thống.

| Nút | Nghĩa |
|---|---|
| Xám `VI TẮT` | Nghe bình thường. App không đụng vào âm thanh |
| Vàng `VI ...` | Đang bật. **Lần đầu tiên phải tải ~2 GB model**, các lần sau ~20 giây |
| Xanh `VI BẬT` | Đang dịch sang tiếng Việt |
| Đỏ `VI LỖI` | Không bật được; bấm phải vào nút để xem lý do |

- **Bấm trái** vào nút (hoặc `Ctrl+Alt+T`): bật / tắt. **Kéo** để dời chỗ. **Bấm phải**: chỉnh tiếng gốc, khớp hình, thoát.
- Khi đang dịch, tiếng gốc còn 20 % để bạn vẫn nghe được giọng thật; chỉnh trong menu.
- Xem log trực tiếp: chạy `LiveTranslate.cmd`. Chạy nền thì log ở `logs\app.log` (app) và `logs\engine.log` (model).

### Nút trên Chrome / Edge và khớp hình

1. Mở `chrome://extensions` (Edge: `edge://extensions`), bật **Developer mode**.
2. Bấm **Load unpacked**, chọn thư mục `extension` trong repo. (Không phải *Pack extension*.)
3. Ghim **Live Translate EN → VI** lên thanh công cụ.

Đã nạp bản cũ thì bấm **Tải lại** (↻) trên thẻ của extension ở `chrome://extensions`: tab video đang mở nhận bản mới luôn, không cần tải lại trang.

Bấm nút = bật / tắt dịch. Khi đang dịch một video, extension **giữ hình trễ lại** (mặc định 4 giây); app giữ tiếng gốc trễ
theo và phát từng câu tiếng Việt đúng lúc người trong video nói câu đó.

- Tắt / bật khớp hình: bấm **phải** vào nút extension (hoặc nút `VI`) → *Khớp hình*.
- Cái giá: bấm dừng / tua thì hình phản ứng chậm đúng số giây đó. Video có khoá bản quyền (Netflix...) không khớp hình được.
- Tai nghe Bluetooth trễ thêm ~0.15-0.2 giây: nếu thấy tiếng đi sau hình, đặt `sync.trim_ms = -150` trong `config.toml`.

## Nhanh chậm thế nào

Đo trên laptop Intel i7-13700H (6 nhân mạnh + 8 nhân tiết kiệm), 16 GB, **không dùng GPU**, đoạn sách nói tiếng Anh 150 giây:

| Chỉ số | Thường gặp (p50) | Lúc chậm (p90) |
|---|---|---|
| Người nói dứt mẩu câu → nghe tiếng Việt | 1.4 giây | 2.3 giây |
| Từ đầu mẩu câu → nghe tiếng Việt | 3.7 giây | 5.0 giây |
| CPU (cả máy, 20 luồng) | 35 % | đỉnh 47 % |
| RAM | 1.7 GB | |

Con số thứ hai lớn vì phải nghe hết một mẩu câu (2-3 giây) mới dịch đúng được; phiên dịch viên thật cũng đi sau người nói 2-4 giây.
Tính năng khớp hình sinh ra để che đúng khoảng này. Số đo chi tiết, cách đo và lý do từng lựa chọn: [docs/DESIGN.md](docs/DESIGN.md).

Có sẵn một máy Linux có GPU NVIDIA? Đẩy model sang đó thì nhanh hơn khoảng 1 giây và laptop nhẹ hẳn: [server/README.md](server/README.md).

## Chỉnh

Mọi tham số ở `config.toml` (có chú thích). Cấu hình riêng của máy bạn nên ghi vào `config.local.toml` (không bị commit).

| Muốn | Sửa |
|---|---|
| Chỉ nghe tiếng Việt | `audio.original_volume = 0` |
| Đổi giọng đọc | `tts.voice = "Xuân Vĩnh"` (nam; mặc định Trúc Ly, nữ). Nam khác: Phạm Tuyên, Thiện Minh; nữ: Ngọc Huyền, Đoan Trang. `"auto"` = nam đọc `voice_male`, nữ đọc `voice_female` |
| Trễ thấp hơn, chấp nhận câu vụn hơn | `chunk.max_wait` 2.5 → 1.8, `chunk.eager_words` 8 → 6 |
| Câu dịch tròn ý hơn, chấp nhận trễ hơn | `chunk.max_wait` → 4, `chunk.clause_words` → 7 |
| Nghe giảng thấy câu bị ngắt giữa chừng | `chunk.hold_open` 1.2 → 2.0 (chờ người nói lấy hơi lâu hơn) |
| Tốc độ đọc đổi nghe giật / muốn đuổi kịp nhanh hơn | `tts.speed_step` 0.1 → 0.05 / → 0.2 |
| Hình bớt trễ / nhiều câu khớp hơn | `sync.delay` 4.0 → 3.2 / → 5.0 |
| Tiếng đọc bị méo, lắp bắp | `local.tts_precision = "fp32"` (CPU không có VNNI) |
| Dùng VB-Cable thay vì thu theo app | `audio.capture = "CABLE Output"` (cài bằng `scripts\install-vbcable.ps1`) |
| Không cho dùng Google Dịch làm dự phòng | `mt.backends = ["engine"]` |

### Máy yếu

- Tiếng Việt bị ngắt quãng: CPU không kịp. Thử `local.tts_threads = 4`, `local.asr_threads = 2`, `asr.decode_interval = 0.6`; đóng bớt app nặng; cắm sạc.
- Windows 11 coi app chạy nền là việc ưu tiên thấp và hãm tốc nó. App đã tự xin bỏ hãm; nếu vẫn chậm, đặt *Power mode* của Windows thành **Best performance**.

## Lệnh phụ

| Lệnh | Việc |
|---|---|
| `LiveTranslate.cmd doctor` | Tự kiểm: thu âm, loa, gói, model |
| `LiveTranslate.cmd bench --wav a.wav [--mode local] [--sync]` | Chạy cả chuỗi bằng file, đo trễ, không đụng loa |
| `LiveTranslate.cmd devices` | Liệt kê thiết bị âm thanh |
| `LiveTranslate.cmd route --restore` | Mất tiếng sau khi app chết đột ngột (chỉ khi dùng VB-Cable) |
| `LiveTranslate.cmd tray [--on]` | Chạy nền có nút chế độ (lối tắt Desktop gọi lệnh này) |
| `LiveTranslate.cmd engine start\|stop\|status` | Bật / tắt máy chủ trên máy GPU riêng |

## Lỗi hay gặp

| Triệu chứng | Cách xử lý |
|---|---|
| Bấm bật lần đầu, nút vàng rất lâu | Đang tải ~2 GB model. Xem tiến độ ở `logs\engine.log` |
| Bật rồi mà không nghe gì | Xem loa mặc định của Windows (bấm biểu tượng loa ở khay). Cắm màn hình rời thì Windows hay tự chọn loa của màn hình. App phát ra loa đang là mặc định lúc bật |
| Tắt app rồi mà một app khác nhỏ tiếng hẳn | App chết đột ngột khi đang hạ tiếng app đó. Mở lại Live Translate là nó tự trả; hoặc chỉnh trong *Volume mixer* của Windows |
| App nào đó không được dịch | App phát kiểu độc quyền hoặc nội dung có khoá bản quyền: Windows không cho thu. Thử `audio.capture = "CABLE Output"` |
| `Ctrl+Alt+T` / extension bấm không ăn | App chưa chạy nền. Bấm đúp lối tắt **Live Translate** trước |
| Âm thanh rè, mono | Mic của tai nghe Bluetooth đang bật (chế độ gọi). Tắt app đang dùng mic |
| Log có `SKIP` | Người nói quá nhanh, app bỏ bớt để đuổi kịp: tăng `tts.max_speed` |
| Nhạc nền làm câu mở mãi | Tăng `vad.threshold` (0.5 → 0.6) |

## Riêng tư

Âm thanh, chữ nhận ra và bản dịch đều xử lý trên máy bạn. Không có đo đạc từ xa. Ngoại lệ duy nhất: khi model dịch lỗi,
mẩu câu tiếng Anh được gửi tới Google Dịch làm dự phòng (tắt được, xem bảng trên). Chi tiết: [SECURITY.md](SECURITY.md).

## Giấy phép

Mã nguồn: [MIT](LICENSE). Model và thư viện giữ giấy phép riêng; app không kèm model nào trong repo mà tải từ kho của tác giả ở
lần chạy đầu. Danh sách đầy đủ: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Cảm ơn: NVIDIA (Parakeet), nhóm quickmt, Phạm Nguyễn Ngọc Bảo (VieNeu-TTS), Silero (VAD), istupakov (onnx-asr),
OpenNMT (CTranslate2), và các tác giả thư viện trong danh sách trên.

## Đóng góp

Xem [CONTRIBUTING.md](CONTRIBUTING.md). Test: `.venv\Scripts\python -m pytest` (không cần thiết bị, mạng hay model).
