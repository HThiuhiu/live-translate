# Live Translate EN → VI: thiết kế

Bản này thay `DESIGN-v0.md` (bản gốc, giữ lại để đối chiếu). Số đo lấy ngày 2026-11-27 và 2026-11-28 trên máy thật
(laptop Intel i7-13700H, 6 nhân mạnh + 8 nhân tiết kiệm, 16 GB, không GPU NVIDIA; máy GPU riêng RTX 3060 khi có ghi).

## 1. Mục tiêu và ràng buộc

Âm thanh tiếng Anh phát trên máy tính → tiếng Việt nói ra, gần thời gian thực, đúng nghĩa, tiếng rõ. Mã nguồn mở: phần lớn
người dùng chỉ có 1 laptop Windows bình thường.

| Ràng buộc | Hệ quả |
|---|---|
| Đa số máy không có GPU NVIDIA | **Đường chính: 3 model chạy trên CPU của chính máy đó** (`engine.mode = "local"`). Máy GPU riêng là tuỳ chọn để nhanh hơn ~1 s |
| Người dùng ít kinh nghiệm kỹ thuật | Không driver, không quyền admin, cài 1 lệnh, model tự tải ở lần đầu, lệnh `doctor` tự kiểm |
| Không gọi API của AI / LLM. Không dùng Ollama | Model tự chạy: Parakeet, quickmt-en-vi, VieNeu-TTS |
| Phát hành công khai | Model mặc định phải có giấy phép cho phân phối lại: vinai-translate (AGPL-3.0) chỉ còn là tuỳ chọn tự cài |
| Tai nghe Bluetooth (Bose QC45), không lập trình được | Mọi xử lý trên máy tính. Không mở mic tai nghe (kéo Bluetooth về chế độ gọi, tiếng tệ) |
| Mạng quốc tế từ đây chậm và thất thường | Không phụ thuộc dịch vụ ngoài. Đo thật: Google Dịch 0.5-1 s; edge-tts giọng Việt lỗi nhiều, trễ 3-7 s |

## 2. Thu tiếng của máy

### Mặc định: thu theo từng app (không driver, không đổi loa mặc định)

`audio.capture = "auto"` → `tap` nếu Windows cho (Windows 10 bản 2004 trở lên), không thì VB-Cable nếu đã cài (`audio/tap.py`,
`audio/session.py::resolve_capture`). Dùng API "process loopback" của Windows (thứ OBS dùng cho *Application Audio Capture*) qua gói
`proc-tap`: mỗi app đang có phiên âm thanh (trừ chính app này) được thu riêng, các luồng được cộng lại theo nhịp của 1 app "giữ nhịp".

Cái bẫy, đo trên máy thật 2026-11-28 (tiến trình phát tiếng bíp, đổi âm lượng riêng của nó trong lúc thu):

| Âm lượng riêng của app nguồn | 1.00 | 0.50 | 0.10 | 0.01 |
|---|---|---|---|---|
| Đỉnh tín hiệu thu được (so với mức 1.0) | 1.000 | 0.500 | 0.100 | 0.010 |

Tức là tiếng thu được lấy **sau** nút âm lượng của app nguồn; tắt tiếng app nguồn thì thu về toàn số 0. Nên app:
1. hạ âm lượng riêng của app nguồn còn `audio.tap_level` (1 %): tiếng gốc phát thẳng ra loa gần như không còn nghe thấy;
2. nhân tiếng thu với 1 / 1 % để lấy lại mức gốc (đo: tín hiệu / nhiễu 58 dB sau khi nhân bù);
3. tự phát lại tiếng gốc nhỏ qua Mixer như trước, nên vẫn hạ được lúc đang đọc và giữ trễ được khi khớp hình.

Mức âm lượng cũ được ghi ra `%LOCALAPPDATA%\live-translate\ducked.json` **trước** khi đổi; app nguồn ngừng phát thì trả ngay; app chết
giữa chừng thì lần mở sau trả lại (Windows nhớ âm lượng riêng của từng app, không trả thì app đó kẹt ở 1 %).
Trễ thu đo được: ~18 ms sau khi mẫu ra loa; khung 10 ms, 48 kHz, 2 kênh. Lúc app nguồn im, vẫn có khung lặng đều đặn.
Thử thật đầu-cuối (`ffplay` phát đoạn tiếng Anh 22 s): ffplay bị hạ còn 0.01 khi đang dịch, về 1.0 sau khi tắt; loa mặc định không đổi.

Giới hạn: app phát kiểu độc quyền (exclusive mode) hay nội dung có khoá bản quyền không thu được; tiếng gốc còn 1 % đi thẳng ra loa
(không bị giữ trễ khi khớp hình, ở mức −40 dB gần như không nghe ra). Khi đó dùng cách dự phòng dưới đây.

### Dự phòng: cáp ảo VB-Cable

```
Ứng dụng ─► "CABLE Input" (app đặt làm loa mặc định khi chạy, thoát thì trả lại)
                │  người dùng không nghe trực tiếp tiếng gốc
                ▼
        thu "CABLE Output" ─► Mixer ─► tai nghe
                                ▲
                       tiếng Việt từ khâu đọc
```

- VB-Cable là thiết bị ảo. App tự đổi loa mặc định của Windows (PolicyConfig qua `pycaw`), ghi trạng thái ra
  `%LOCALAPPDATA%\live-translate\route_state.json` để lần sau tự trả lại nếu app chết đột ngột.
- Không dịch thì app **ẩn** cáp ảo khỏi danh sách loa của Windows (như Disable trong bảng Sound, không cần admin), lúc bật mới
  hiện lại. Lý do (gặp thật 2026-11-28): tai nghe ngắt thì Windows tự chọn loa dùng gần nhất làm mặc định, tức là cáp ảo → máy câm.
- Tai nghe rớt Bluetooth: app nhả cáp ảo (máy không bị câm), chờ tai nghe về rồi tự nối lại và dịch tiếp.
- Âm lượng hệ thống: tiếng gốc đi qua cáp đã theo âm lượng Windows; tiếng dịch được nhân cùng hệ số đó.
- Cấm thu loopback của chính tai nghe đang phát (bản dịch bị thu lại thành vòng lặp); app chặn cấu hình này.

### Chế độ TẮT / BẬT (nút chế độ)

App chạy nền như 1 tiện ích (`tray`): nút nổi + khay hệ thống + `Ctrl+Alt+T`, tất cả gọi `App.toggle()` (`app.py`).

| Chế độ | Loa mặc định | App làm gì |
|---|---|---|
| TẮT | tai nghe | Không gì cả: không thu, không phát, không dùng máy GPU. Nghe đúng như chưa cài app |
| BẬT | cáp ảo | Thu, nhận giọng, dịch, đọc, phát ra tai nghe |

Chỗ bấm thứ tư là **extension Chrome / Edge** (`extension/`, MV3): nút trên thanh công cụ gọi cổng điều khiển cục bộ
`http://127.0.0.1:8765` của app (`GET /status`, `POST /toggle|/on|/off`). Cổng chỉ nhận yêu cầu có header
`X-Live-Translate: 1` và không mang `Origin` của trang web, nên trang web không bật / tắt hộ được.
Extension không tự mở được app: app phải đang chạy nền.

TẮT là nhả hẳn (không phải cho tiếng gốc đi vòng qua app), nên không thêm trễ, không đổi chất lượng tiếng.
Đường hầm và các khâu AI đã nạp được giữ lại: bật lần đầu ~8 s, bật lại ~1.5 s, tắt ~0.8 s (đo 2026-11-28).

## 3. Các khâu

Mỗi khâu 1 thread, nối bằng hàng đợi. Không khâu nào chặn khâu thu âm.

| Khâu | Ở đâu | Dùng gì | File |
|---|---|---|---|
| Thu / phát | máy này | thu theo từng app (`proc-tap`) hoặc VB-Cable; phát bằng `sounddevice` (WASAPI), 48 kHz stereo, block 20 ms | `audio/tap.py`, `audio/io.py`, `audio/session.py` |
| Trộn | laptop | tiếng gốc nhỏ + hạ thêm khi đang đọc; bù lệch đồng hồ ±0.5 % | `audio/mixer.py` |
| Phân tích | laptop | 48→16 kHz (soxr), AGC, Silero VAD từng khung 32 ms | `pipeline.py`, `asr/vad.py` |
| Chốt chữ theo luồng | laptop | giải mã lặp + LocalAgreement-2 | `asr/streamer.py` |
| Nhận giọng | máy chủ model (máy này hoặc máy GPU) | Parakeet TDT 0.6B v2, ONNX (int8 trên CPU) | `asr/recognizer.py`, `local_engine.py`, `server/asr_server.py` |
| Cắt mẩu câu | laptop | luật theo dấu câu, từ nối, tuổi của chữ | `text/chunker.py` |
| Dịch | máy chủ model (dự phòng: Google Dịch) | máy này: quickmt-en-vi, CTranslate2 int8. Máy GPU: vinai-translate-en2vi-v2 float16 | `mt/`, `local_engine.py`, `server/lt_engine.py` |
| Đọc | máy chủ model | VieNeu-TTS v3 Turbo (máy này: ONNX int8; máy GPU: PyTorch), luồng PCM 48 kHz | `tts/`, `local_engine.py`, `server/lt_engine.py` |
| Hậu xử lý tiếng đọc | laptop | cắt lặng đầu / đuôi, nén thời gian WSOLA khi bị dồn | `audio/stretch.py` |
| Nơi chạy model | máy này | `engine.mode`: local (tiến trình con `serve`) / remote (đường hầm SSH: khoá qua ssh.exe hoặc mật khẩu qua paramiko) / auto | `remote/link.py`, `remote/` |
| Điều khiển | laptop | bộ điều khiển chế độ, nút nổi, khay hệ thống, phím tắt, bám âm lượng | `app.py`, `ui.py`, `control.py` |

**Máy chủ model** là 1 giao thức HTTP, 2 cách chạy: `local_engine.py` (CPU của máy này, cổng 8027, tiến trình riêng, tự thoát khi app thoát)
và `server/lt_engine.py` (máy GPU, cổng 8017 qua đường hầm SSH). Cả hai chỉ nghe ở 127.0.0.1: `/v1/asr` (gửi theo phiên),
`/v1/translate`, `/v1/audio/speech`, `/v1/engine`. App chỉ đổi địa chỉ. Tách tiến trình để (1) xin Windows cho chạy hết tốc lực mà
không đụng tiến trình lo âm thanh, (2) model treo hay chết thì app vẫn sống.
Nhận giọng chạy ở tiến trình riêng (cổng 8018 nội bộ, môi trường `onnxruntime-gpu` riêng) vì thư viện CUDA của nó
khác bản mà bộ đọc dùng; `lt_engine.py` chuyển tiếp sang.

### Hợp đồng dữ liệu

| Từ → tới | Phần tử |
|---|---|
| thu → phân tích (`an_q`) | block float32 `[960, 2]` @48 kHz |
| chốt chữ → cắt câu | `on_words(words: list[Word], final: bool, wall_off: float)`; `Word(text, start, end)` theo giờ luồng |
| cắt câu → dịch (`mt_q`) | `Unit(id, text, t_first, t_last, t_commit, final)` |
| dịch → đọc (`tts_q`) | cùng `Unit`, thêm `vi, mt_ms, mt_backend` |
| đọc → trộn | `mixer.push_tts(float32 mono @48 kHz)`; `Unit` thêm `tts_ttfa_ms, speed, t_play, status` |

`Unit` mang đủ mốc thời gian từ lúc nói tới lúc phát; `metrics.py` ghi từng mẩu ra CSV và in p50 / p95 khi thoát.

## 4. Chốt chữ theo luồng (khác biệt lớn nhất so với v0)

v0 chờ người nói ngừng 0.5 s (hoặc đủ 6 s) mới đem đi nhận giọng. Với người nói liền mạch, chữ đầu đoạn phải chờ tới 6-8 s.

v1:
1. VAD mở câu khi có tiếng nói, đóng khi lặng 0.30 s.
2. Đang nói: cứ 0.2 s (máy GPU) / 0.4 s (CPU) giải mã lại cả đệm. Từ nào **giống nhau ở 2 lần giải mã liên tiếp** thì chốt ngay.
3. Vừa lặng 0.13 s đã giải mã đón đầu; tới lúc đóng câu dùng luôn kết quả đó (trừ khi nó rỗng mà rõ ràng còn tiếng nói chưa có chữ).
4. Đệm giải mã **luôn kèm 5 s âm thanh thật liền trước** phần chưa chốt (kể cả đuôi câu trước, kể cả quãng lặng). Xem "Model trả rỗng" bên dưới.
5. Ranh giữa phần đã chốt và chưa chốt được dò lại **bằng chữ** (tìm mấy từ vừa chốt trong giả thuyết mới, quanh mốc ĐẦU của từ chốt cuối), vì mốc thời gian xê dịch ±1-2 khung làm lặp / rớt từ. Ranh này được **nối từ câu trước sang câu sau**: đệm câu sau chứa đuôi câu trước nhưng không từ nào bị lặp, và chữ câu trước lỡ rớt thì câu sau nhặt lại.
6. Số đứng sát đuôi chưa chốt vội: model viết lại theo từ sau ("3.5 million" + "dollars" → "$3.5 million").
7. Dấu chấm ở **từ cuối cùng của giả thuyết** chưa đáng tin (model tưởng hết câu vì hết đệm: "The art of war, then."). Chốt chữ, bỏ dấu; có chữ đi tiếp thì lần giải mã sau cho dấu đúng, người nói ngừng thật thì lúc đóng câu mới gắn dấu.

### Model trả rỗng (lỗi lớn nhất tìm được ngày 2026-11-28)

Parakeet trả về **rỗng** cho đệm ngắn dù người nói rõ ràng. Bản cũ chỉ giữ 1.5 s ngữ cảnh nên dính thường xuyên: chữ đứng yên 2-3 giây rồi mới ra cả cụm; người nói ngừng đúng lúc đó thì cả cụm mất hẳn ("when seeking to determine the conditions obtaining in the field" chỉ còn "seeking to").

| Cách dựng đệm (268 đệm thử trên 2 đoạn sách nói) | Không ra chữ mới |
|---|---|
| 1.5 s ngữ cảnh (bản cũ) | 16.0 % |
| Cắt tại đầu từ / chỗ nhỏ tiếng nhất / thêm 0.3 s lặng hay nhiễu ở đầu | 10-24 % (không cứu được) |
| 3 s ngữ cảnh thật | 12.7 % |
| **4-5 s ngữ cảnh thật** | **0 %** |
| Đầu câu sau quãng lặng (150 đệm): chỉ đoạn nói / kèm 5 s lặng trước / thử lại kèm 1 s lặng sau | 5.3 % / 0.7 % / 0 % |

Nên: giữ 5 s ngữ cảnh thật (`asr.context_keep`), và khi VAD thấy ≥ 0.7 s tiếng nói chưa chốt mà model không ra chữ nào mới thì thử lại ngay kèm 1 s lặng ở cuối.
Đệm dài hơn (6-8 s thay vì 2-4 s) nên laptop gửi **theo phiên**: máy chủ giữ đệm, mỗi lần chỉ gửi phần âm thanh mới kèm vị trí tuyệt đối (35 KB/s thay vì ~150 KB/s); máy chủ mất đệm thì trả 409, laptop gửi lại cả đoạn.
Kết quả trên file mẫu: chữ thiếu / sai 5.6 % → 0.3 % (đoạn A), 3.8 % → 2.4 % (đoạn B); chữ thừa / lặp 5.3 % → 1.5 %, 5.9 % → 3.8 %.

## 5. Cắt mẩu câu đem dịch

Theo thứ tự: (1) gặp `. ? !` → đẩy; (2) gặp `, ; :` và đã ≥ 4 từ → đẩy; (2b) đã ≥ 8 từ mà chưa có dấu → cắt ngay **trước** từ nối
(and, but, which, how...): tiếng Anh và tiếng Việt cùng trật tự chủ-vị-tân nên hai nửa vẫn dịch đúng;
(3) ≥ 24 từ → ép cắt; (4) người nói ngừng → đẩy hết, mẩu < 3 từ chờ 0.8 s để gộp; (5) chữ chờ quá 2.5 s → tìm chỗ cắt đẹp, quá 3.75 s thì cắt đại.

**Nói tự nhiên, giảng bài** (thêm 2026-11-28 sau khi người dùng nghe 1 bài giảng và thấy "ngắt quãng, không liền mạch"). Người giảng hay
ngừng lấy hơi giữa câu, và Parakeet hay đặt dấu chấm ở chỗ ngừng ("have borne." rồi "that out."). Luật thêm:
- Dấu chấm mà từ ngay sau **viết thường** là chỗ ngừng, không phải hết câu (Parakeet viết hoa sau hết câu thật): không cắt ở đó, và bỏ
  dấu chấm đó trước khi dịch. Dấu chấm sau "the / a / of / to / by..." cũng vậy.
- Người nói ngừng khi câu còn dở ("... similar in some regards to"): chờ tới `chunk.hold_open` = 1.2 s để nối với phần sau, không đọc nửa câu.
- Câu 1-2 từ ở chỗ ngừng chờ `hold` để gộp, trừ câu trả lời ngắn đứng riêng được ("Okay.", "Right?", "Thank you.").
- Mẩu chỉ gồm "and / or / but / so": chờ gộp với phần sau; không có thì bỏ (đọc riêng chữ "và" vô nghĩa).
- Câu hỏi đuôi của câu trước bị dồn sang đầu mẩu sau ("right? So, not only...") → bỏ, khỏi đọc "Phải không?" lạc chỗ.
- Cắt ép không để mẩu dừng ở "the / a / of / through...": lùi lại, các từ đó sang mẩu sau.

**Nhìn trước:** bộ chốt chữ gửi kèm các từ model đang thấy nhưng chưa chốt. Chunker không đẩy các từ đó đi, chỉ dùng để quyết: đã thấy
từ nối + 2 từ sau nó thì cắt luôn (khỏi chờ chúng được chốt); quá hạn nhưng dấu câu sắp tới trong 1-2 từ nữa thì chờ thêm 1 nhịp
(tránh "the same general | conclusions" → dịch thành "vị tướng"). Dấu câu đến muộn hơn chữ 1 nhịp ("day" → "day,") cũng được cập nhật vào từ đang chờ.

Đây là núm vặn chính giữa **trễ thấp** và **dịch đúng** (`chunk.*` trong config).

## 6. Chính sách giữ trễ thấp

1. Không để trễ tích luỹ: hàng đợi phân tích đầy → bỏ block cũ; dịch gom mọi mẩu đang chờ thành 1 lượt.
2. Tốc độ đọc (WSOLA, không đổi cao độ): nền 1.06×; câu Việt ước lượng dài hơn câu gốc thì nhanh vừa đủ để vừa khít (ước lượng = số âm tiết / tốc độ giọng, app tự đo tốc độ từng giọng khi chạy); dồn ≥ 0.5 s thì nhanh thêm, đạt tối đa 1.3× khi dồn 2.5 s. **Đọc liền mạch thì tốc độ chỉ đổi từng bước 0.1** giữa 2 mẩu (`tts.speed_step`): trước đó 1.06× → 1.40× → 1.06× giữa các mẩu liền nhau nghe giật; có quãng lặng ở giữa thì đổi thẳng. Khớp hình: trễ giờ hẹn quá 0.15 s là bắt đầu đuổi (lệch miệng 0.3 s đã thấy được), không chờ 0.5 s như khi chỉ dồn hàng. Trễ > 6 s → bỏ mẩu; đang trễ > 0.6 s mà mẩu chỉ là từ đệm ("Okay.", "All right, so") → bỏ. Log `SKIP`.
3. Giọng đọc theo người nói (`tts.voice = "auto"`): đo cao độ (F0 trung vị) trong đúng mẩu câu; dưới 150 Hz đọc giọng nam "Xuân Vĩnh" (5.15 âm tiết/s), trên 175 Hz đọc giọng nữ "Trúc Ly" (5.25), lưng chừng thì giữ giọng đang dùng. Tốn 0.2 % CPU.
4. Cắt lặng đầu câu của bộ đọc (60-120 ms, lặng đầu = trễ thừa), rút lặng đuôi còn 100 ms.
5. Phát ngay khi có 60 ms âm thanh (bộ đọc gửi khối đầu 160 ms, sinh nhanh gấp 4 lần phát; phát từ khối đầu vẫn dư đệm 160 ms).
6. Đường hầm mật khẩu chạy ở tiến trình con: chạy chung tiến trình thì yêu cầu dịch khựng 0.5-4 s khi CPU bận (đã đo).
7. Một đường lỗi thì nghỉ 6 s rồi thử lại, trong lúc đó dùng đường dự phòng (dịch: Google; nhận giọng: CPU laptop).
8. Gọi máy GPU gặp lỗi kết nối thì gửi lại đúng 1 lần: máy chủ đóng kết nối giữ sẵn sau 5 s im; đóng đúng lúc ta gửi thì mất 1 mẩu câu (gặp thật).

Số đo đọc mượt (2026-11-28, giọng Xuân Vĩnh). "Giật" = tốc độ đổi ≥ 0.15 giữa 2 mẩu đọc liền nhau.

| | Trước | Sau |
|---|---|---|
| **Bài giảng** 150 s thu từ trình duyệt (`bench --mode local`): giật | 22 / 65 | **4 / 64** |
| như trên: mẩu đọc ≥ 1.2×, tốc độ p90 / cao nhất | 27, 1.40 / 1.40 | 13, 1.26 / 1.30 |
| như trên: mẩu ≤ 2 từ; mở đầu "right?"; dừng ở "the, of, to, by..." | 6; 4; 3 | 4; **0; 0** |
| như trên: dứt lời → nghe p50 / p90; từ đầu mẩu → nghe p90 | 2.01 / 3.66; 6.26 s | 2.01 / 3.53; 5.41 s |
| **Sách nói** đoạn A (`bench --mode local`): giật; dứt lời → nghe p50 / p90 | 11 / 52; 1.43 / 2.32 s | **0 / 51**; 1.35 / 2.50 s |
| **Dùng thật** trên máy GPU, cùng bài giảng (9 phút bản cũ / 8 phút bản mới; bản mới ở đây dùng mức thử đầu, chờ nối lâu hơn): giật | 75 / 222 | **6 / 174** |
| như trên: mẩu ≤ 2 từ; mở đầu "right?"; dừng giữa cụm | 35; 14; 15 | 17; 1; 2 |
| như trên: dứt lời → nghe p50 / p90 | 1.20 / 2.44 s | 1.19 / 2.45 s |
| Khớp hình, sách nói đoạn A, giữ 5 s: mẩu đúng giờ (lệch < 0.15 s) | 50 / 56 | **47 / 51**, trễ giờ hẹn p95 0.39 s (cũ 0.57 s). Chưa có luật đuổi sớm 0.15 s: 42 / 51 và 44 / 50 |

Mức thử đầu (bắt đầu tăng tốc khi dồn 0.8 s, bước 0.08, chờ nối 0.9 / 1.4 s) cũng mượt như vậy nhưng trên CPU trễ hơn rõ
(sách nói 1.70 / 3.00 s): chờ nối lâu hơn, và đuổi chậm nên hàng đọc dồn hơn lúc dày chữ. Mức ở giữa (0.5 s, bước 0.1, 0.8 / 1.2 s) giữ được cả hai.

## 6b. Khớp hình (video trong Chrome / Edge)

Tiếng Việt luôn ra sau lời gốc ~3 giây (phải nghe hết mẩu câu mới dịch được), nên nhìn video thấy lệch. Không rút được về 0; cách duy nhất để **khớp** là giữ hình trễ lại đúng bằng chừng đó.

- `extension/sync.js` (chạy trong trang có video): chụp từng khung hình (`requestVideoFrameCallback` + `createImageBitmap`), vẽ lại khung của `sync.delay` giây trước lên 1 tấm canvas phủ khít video (nằm trên video, dưới các nút của trang). Giữ tối đa ~400 MB khung hình: video lớn thì giữ ở cỡ nhỏ hơn (4 s, 30 khung/giây → khoảng 1216×684).
- Mỗi giây trang báo qua extension tới app (`POST /sync/beat`). Đang nhận nhịp báo thì app: giữ **tiếng gốc** trễ theo (`Mixer.set_delay`), và **hẹn giờ** từng mẩu tiếng Việt: phát đúng `sync.delay` giây sau lúc câu gốc bắt đầu (xong sớm thì chèn lặng tới đúng giờ, chính xác tới từng mẫu). Kết quả: người trong video mở miệng là nghe tiếng Việt của đúng câu đó.
- Mất nhịp báo 3.5 s (đóng tab, hết video, nguồn không phải trình duyệt) → app tự về cách "phát sớm nhất có thể".
- Khi khớp hình: đọc đúng 1.0× (không cần vội), mẩu chờ lâu nhất được phép = `sync.delay - 0.5` s.
- Chọn `sync.delay = 4.0`: đo trên 165 mẩu, 4.0 s cho 80 % mẩu kịp giờ (89 % nếu tính lệch dưới 0.3 s), 3.2 s chỉ 59 %, 4.4 s được 93 %. Trên phiên dùng thật của người dùng (87 mẩu): 4.0 s → 92 %.
- Giá phải trả: bấm dừng / tua thì hình phản ứng chậm `sync.delay` giây; hình mềm hơn 1 chút với video 1080p; video có khoá bản quyền (Netflix) không chụp được khung → tự bỏ qua; video phóng toàn màn hình bằng chính thẻ `<video>` thì tấm phủ không hiện.

## 7. Số đo

Trễ mạng laptop ↔ máy GPU: ~30 ms.

| Khâu | Số đo |
|---|---|
| Nhận giọng trên CPU laptop (int8, 6 luồng) | đệm 3 s: 330 ms; 6 s: 570 ms; 8 s: 780 ms |
| Nhận giọng trên máy GPU | đệm 6-8 s: ~35 ms trên máy chủ, ~105 ms tính cả mạng |
| Dịch (trên máy chủ / tính cả mạng) | 30-75 ms / 80-140 ms |
| Đọc: tới tiếng đầu tiên | 100-200 ms |
| VRAM máy GPU | ~5.4 GB (nhận giọng ~3.5, đọc ~1, dịch ~1) |

Đầu-cuối (p50 / p95, giây):

| Lần đo | Dứt lời → nghe tiếng Việt | Từ đầu mẩu → nghe tiếng Việt | Ghi chú |
|---|---|---|---|
| Nghe thật #1, 70 mẩu | 2.31 / ~4.3 | 4.92 / ~7.1 | bản đầu: nhận giọng CPU, giọng Mai Anh, mẩu dài |
| Nghe thật #2, 49 mẩu | 1.50 / 2.87 | 3.91 / 4.67 | sau chỉnh: giọng nhanh, cắt mẩu sớm, đường hầm tách tiến trình |
| Tự phát file qua cáp ảo, 10 mẩu | 1.05 / 2.03 | 2.87 / 3.84 | thêm nhận giọng trên máy GPU |
| File mẫu (`bench`), 9 mẩu | 0.64 / 1.60 | 3.44 / 3.78 | không qua thiết bị âm thanh |
| Dùng thật 2026-11-28 13:31, 69 mẩu, loa máy | 1.28 / 2.84 | 3.06 / 4.01 | bài giảng; bản trước khi sửa nhận giọng |

Trước / sau khi sửa nhận giọng + tốc độ đọc (2026-11-28, `bench` trên 2 đoạn sách nói LibriVox 150 s, p50 / p90 / tệ nhất, giây):

| Chỉ số | Đoạn A trước | Đoạn A sau | Đoạn B trước | Đoạn B sau |
|---|---|---|---|---|
| Dứt lời → nghe tiếng Việt | 0.99 / 2.22 / 3.68 | 0.78 / 1.51 / 2.96 | 0.78 / 2.01 / 3.69 | 0.86 / 1.46 / 3.11 |
| Chốt chữ sau khi dứt lời | 0.58 / 1.60 / 3.48 | 0.56 / 0.94 / 1.28 | 0.47 / 1.31 / 3.52 | 0.62 / 1.06 / 1.31 |
| Từ đầu mẩu → nghe tiếng Việt | 3.05 / 4.04 / 4.47 | 2.92 / 4.09 / 4.59 | 3.28 / 4.06 / 4.76 | 3.61 / 4.56 / 4.88 |
| Chữ thiếu hoặc sai | 5.6 % | 0.3 % | 3.8 % | 2.4 % |

Mức thường gặp gần như không đổi; phần đuôi (những lúc chậm) giảm ~30 %; chữ không còn bị rớt. "Từ đầu mẩu" của đoạn B tăng nhẹ vì mẩu câu giờ dài và trọn ý hơn (hết bị cắt vụn bởi dấu chấm giả).
Khớp hình (`bench --sync`, đoạn giọng nam, giữ trễ 4.0 s): 53 / 58 mẩu đúng giờ (lệch dưới 0.15 s), mẩu trễ thì p95 trễ 0.34 s; đọc 1.00×.
Hình trễ đo trong Edge thật: đặt 3.20 s → đo 3.24 s, 30 khung/giây (video 1080p giữ ở 960×540, ~195 MB).

Mục tiêu v0: ≤ 2.5 s (v1), ≤ 1.2 s (tối ưu) cho "dứt lời → nghe tiếng Việt". Cộng thêm ~0.2 s của Bluetooth, không đo được từ phần mềm.
"Từ đầu mẩu" bị chặn dưới bởi độ dài mẩu câu (2-3 s tiếng nói): muốn thấp hơn phải dịch mẩu ngắn hơn, đổi lấy câu vụn.
Chưa đo: người dùng nghe thật với bản có nhận giọng trên máy GPU; chạy liền 1 giờ.

## 7a. Chạy tại chỗ: chế độ chính (2026-11-28, sau 3 việc đo)

`engine.mode = "local"` (mặc định khi chưa khai máy GPU). Bộ model: Parakeet TDT 0.6B v2 int8 (onnx-asr), quickmt-en-vi int8
(CTranslate2, beam 2), VieNeu-TTS v3 Turbo ONNX int8. Luồng tự chọn theo số nhân mạnh: 4 / 2 / 4 (nhận giọng / dịch / đọc) trên máy 6 nhân mạnh.
Ngữ cảnh nhận giọng 4 s (máy GPU: 5 s), đệm phát 250 ms, khớp hình giữ trễ 5 s (máy GPU: 4 s).

| Đoạn A, 150 s (`bench --mode local`) | Bản đo thử đầu (vinai, 6 luồng) | Bản chính hiện tại | Máy GPU (tham chiếu) |
|---|---|---|---|
| Dứt lời → nghe tiếng Việt, p50 / p90 / tệ nhất | 1.68 / 2.78 / 4.07 s | **1.43 / 2.32 / 3.17 s** | 0.78 / 1.51 / 2.96 s |
| Từ đầu mẩu câu → nghe tiếng Việt, p50 / p90 | 3.95 / 5.37 s | **3.70 / 5.04 s** | 2.92 / 4.09 s |
| Chốt chữ sau khi dứt lời, p50 | 0.92 s | 0.84 s | 0.56 s |
| Dịch 1 mẩu, p50 | 186 ms | 49 ms | 73 ms |
| Đọc: tới tiếng đầu tiên, p50 | 292 ms | 269 ms | 118 ms |
| CPU máy chủ model (cả máy, 20 luồng) | ~55 % (cả app) | **35 %**, đỉnh 47 % | gần 0 |
| RAM máy chủ model | ~2.0 GB | 1.7 GB | — |
| Mẩu bị bỏ / lỗi | 0 / 0 | 0 / 0 | 0 / 0 |

Đoạn C (giọng nam): 1.87 / 2.28 s, từ đầu mẩu 3.81 s. Khớp hình (đoạn A, giữ 5 s): 50 / 56 mẩu đúng giờ, mẩu trễ p95 0.57 s, đọc 1.00×.
Bật lần đầu (đã có model): ~25 s; lần đầu tải model trên mạng ở đây mất ~3 phút.

### Việc 1: bộ dịch, quickmt-en-vi so với vinai-translate-en2vi-v2 (đo 2026-11-28, CPU, int8)

| Chỉ số | vinai-translate v2 (beam 3) | quickmt-en-vi (beam 2) |
|---|---|---|
| FLORES-200 devtest 500 câu, BLEU / chrF (bản dịch người) | 44.0 / 60.7 | **44.3 / 60.6** |
| Như trên nhưng đầu vào chữ thường, bỏ dấu câu | 39.5 / 58.3 | 31.1 / 52.7 |
| 163 mẩu câu thật từ sách nói, chrF so với Google Dịch (tham chiếu tạm) | 69.8 | 66.9 |
| 1 mẩu (trung vị 6 từ), 6 luồng: p50 / p90 | 152 / 216 ms | **32 / 44 ms** |
| Như trên, 2 luồng | 314 / 479 ms | 60 / 109 ms |
| RAM thêm vào / file model | ~540 MB / 846 MB | **~225 MB / 402 MB** |
| Giấy phép | AGPL-3.0 | CC-BY-4.0 |

Kết luận: chất lượng ngang nhau trên câu có dấu (bộ nhận giọng cho dấu câu và chữ hoa), quickmt nhanh gấp ~5 lần, nhẹ gấp ~2 lần,
giấy phép sạch → mặc định cho chạy tại chỗ. Điểm yếu thật: đầu vào không dấu thì quickmt kém hẳn; mẩu câu cụt hơi kém hơn vinai
(chrF −3). Beam 1 nhanh hơn chút nhưng kém rõ (chrF 64.2) → giữ beam 2. Thử viết hoa / thêm dấu chấm cho mẩu câu cụt: không giúp.

### Việc 2: nhận giọng, Moonshine v2 streaming so với Parakeet (đo 2026-11-28, CPU, đúng nhịp thật, đoạn A)

| Chỉ số | Parakeet TDT v2 int8, giải mã lại đệm mỗi 0.4 s | Moonshine v2 Medium, cập nhật 0.5 s | Moonshine v2 Small, 0.2 s |
|---|---|---|---|
| CPU (cả máy) | 47 % | **10 %** | 6 % |
| Chốt từ sau khi từ dứt, p50 / p90 | **0.83 / 1.15 s** | 2.02 / 8.51 s | 14.4 / 64.7 s |
| Thiếu / sai so với bản chép chuẩn | **0.6 %** | 1.2 % | 1.8 % |
| Dấu câu, chữ hoa | có | có (nhiều dấu chấm hơn) | có |

Moonshine rẻ CPU hơn ~5 lần và có dấu câu, nhưng với cách chốt chữ của app (2 lần cập nhật giống nhau thì chốt), dòng của nó chỉ
"xong" muộn, nhiều từ phải chờ hàng chục giây → **chưa dùng được làm mặc định**. Giữ Parakeet (đã sửa lỗi rỗng). Hướng tiếp: viết
cách chốt riêng cho Moonshine (dựa vào cờ hoàn thành dòng + mốc từ của nó) rồi đo lại; nếu đạt thì thành bậc cho máy yếu.

### Việc 3: thu theo app
Xem mục 2. Chạy được, đúng như dự đoán (cả cái bẫy âm lượng); thành mặc định.

## 7b. Chạy thuần trên laptop, không máy GPU: lần đo thử đầu (2026-11-28, trước khi có chế độ chính)

Câu hỏi: bỏ máy GPU, chạy cả 3 model trên CPU laptop (i7-13700H, 16 GB) thì ra sao. Đo bằng kịch bản tạm (cùng pipeline, thay 3 khâu bằng bản
chạy tại chỗ): Parakeet int8 (onnx-asr, 6 luồng, giải mã mỗi 0.4 s), vinai-translate CTranslate2 int8, VieNeu-TTS v3 Turbo ONNX int8 (gói `vieneu`, 6 luồng).

| Chỉ số (đoạn A, 150 s, 53 mẩu) | Máy GPU (đang dùng) | Thuần CPU laptop |
|---|---|---|
| Dứt lời → nghe tiếng Việt (p50 / p90 / tệ nhất) | 0.78 / 1.51 / 2.96 s | 1.68 / 2.78 / 4.07 s |
| Từ đầu mẩu câu → nghe tiếng Việt (p50 / p90) | 2.92 / 4.09 s | 3.95 / 5.37 s |
| Chốt chữ sau khi dứt lời (p50 / p90) | 0.56 / 0.94 s | 0.92 / 1.38 s |
| Một lần giải mã nhận giọng (đệm 6-8 s) | ~105 ms cả mạng | 409 ms (p90 568 ms) |
| Dịch 1 mẩu (p50 / p90) | 73 / 96 ms | 186 / 325 ms |
| Đọc: tới tiếng đầu tiên (p50 / p90) | 118 / 151 ms | 292 / 340 ms |
| CPU laptop do app dùng | vài % | trung bình 55 % cả máy, đỉnh 69 % |
| RAM | ~0.4 GB | ~2.0 GB |
| Model trên đĩa laptop | ~0 | ~2.5 GB |
| Mẩu bị bỏ / lỗi | 0 / 0 | 0 / 0 |

Tức là: **chạy được, chậm hơn khoảng 0.9-1 giây, và ngốn hơn nửa CPU** (máy nóng, quạt kêu, pin tụt nhanh).

Điều kiện bắt buộc tìm ra khi đo: **Windows hãm tốc tiến trình chạy nền.** Cùng bộ đọc int8, chạy như app nền bình thường thì sinh 1 giây tiếng mất 1.1-1.6 giây
(không kịp thời gian thực, tiếng đầu ~500-700 ms); gọi `SetProcessInformation(ProcessPowerThrottling, EXECUTION_SPEED tắt)` + ưu tiên trên bình thường thì còn
0.40-0.67 giây (tiếng đầu 170-300 ms). Dùng 6 luồng tốt hơn 8 hay 12; ghim vào nhân mạnh không giúp. Bản fp32 của bộ đọc chậm hơn nữa (1.8 khi bị hãm).

Số từng khâu (đo riêng): nhận giọng int8 6 luồng đệm 3 / 6 / 8 s = 330 / 570 / 780 ms khi bị hãm; dịch int8 beam 3 p50 216 ms (beam 1: 175 ms), 570 MB RAM;
bộ đọc int8 ~700 MB RAM, fp32 ~1.3 GB.

Chưa đo: có bị ngắt tiếng giữa câu khi CPU bận không; chạy bằng pin; máy yếu hơn (4 nhân, 8 GB); card Intel Arc A370M (OpenVINO).

## 8. Khác v0 và lý do

| v0 | Bây giờ | Vì sao |
|---|---|---|
| faster-whisper `small.en` | Parakeet TDT 0.6B v2 (ONNX int8 trên CPU, hoặc máy GPU) | Đúng hơn, không bịa chữ khi im lặng, có sẵn dấu câu |
| VAD năng lượng, chờ hết câu | Silero VAD + chốt chữ theo luồng | Người nói liền mạch không phải chờ hết câu |
| Google Dịch | quickmt-en-vi trên máy (máy GPU: vinai-translate), Google làm dự phòng | Google từ đây 0.5-1 s và là điểm phụ thuộc ngoài; quickmt nhanh, giấy phép sạch |
| edge-tts | VieNeu-TTS v3 Turbo (ONNX int8 trên CPU, hoặc máy GPU) | edge-tts giọng Việt lỗi nhiều, trễ 3-7 s khi đo; VieNeu 48 kHz |
| Tốc độ đọc qua tham số TTS | WSOLA ở máy này | Bộ đọc không nhận tham số tốc độ |
| Người dùng tự cài VB-Cable, tự đổi loa mặc định | Thu theo từng app, không driver; VB-Cable là dự phòng | Cài đặt được cho người không rành kỹ thuật |
| LLM (Ollama) để dịch | Bỏ | Không muốn API AI, không muốn Ollama; LLM nhỏ trên CPU vẫn 0.5-1.5 s mỗi mẩu |

## 9. Việc mở

- Nhận giọng Moonshine v2 với cách chốt riêng (rẻ CPU hơn ~5 lần): bậc cho máy yếu.
- Đo trên máy 4 nhân / 8 GB thật; chạy bằng pin; chạy liền nhiều giờ.
- Bản cài 1 tệp (PyInstaller + Inno Setup), ký số (SignPath), extension lên Chrome Web Store.
- Từ điển thuật ngữ cho khâu dịch; phụ đề nổi song song.
