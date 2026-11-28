# Nhật ký thay đổi

## 0.2.2 (2026-11-28)
- Extension 1.1.1: cài hoặc cập nhật xong là khớp hình chạy ngay trên các tab video đang mở, không phải tải lại trang
  (tải lại có thể làm mất chỗ đang xem). Thêm quyền `scripting`; extension vốn đã chạy trên mọi trang nên không thêm cảnh báo mới.

## 0.2.1 (2026-11-28)
- **Đọc mượt hơn khi nghe giảng / nói tự nhiên.** Tốc độ đọc chỉ đổi từng bước khi đọc liền mạch (hết cảnh 1.06× rồi 1.40× rồi 1.06×),
  trần 1.3×. Nối các mẩu bị cắt ở chỗ người nói ngừng lấy hơi ("have borne." + "that out."), chờ thêm khi câu còn dở ("... to"),
  bỏ "and / or" đứng một mình và câu hỏi đuôi "right?" lạc sang đầu câu sau. Đo trên 1 bài giảng: tốc độ đổi giật 22 → 4 lần / 64 mẩu,
  mẩu dừng giữa cụm 3 → 0; độ trễ giữ như cũ (số đo ở `docs/DESIGN.md` mục 6).
- Thêm `chunk.hold_open`, `tts.speed_step`; đổi `tts.max_speed` 1.4 → 1.3, `tts.speedup_from` 0.3 → 0.5, `tts.speedup_full` 1.8 → 2.5, `chunk.hold` 0.6 → 0.8.

## 0.2.0 (2026-11-28)
Bản đầu tiên chạy được thuần trên máy người dùng.

- **Chạy tại chỗ, chỉ cần CPU** (`engine.mode = "local"`): máy chủ model chạy ở tiến trình riêng trên chính máy này, cùng giao thức với máy GPU. Nhận giọng Parakeet int8, dịch quickmt-en-vi, đọc VieNeu-TTS ONNX int8. Tự tắt việc Windows hãm tốc tiến trình nền.
- **Thu tiếng theo từng app, không cần driver** (`audio.capture = "auto"`): không còn bắt buộc VB-Cable, không đổi loa mặc định. VB-Cable còn là cách dự phòng.
- **Tự chọn nơi chạy** (`engine.mode = "auto"`): có khai máy GPU thì dùng máy GPU, không tới được thì tự về máy này.
- **Khớp hình video** (extension 1.1.0): giữ hình video trễ lại, tiếng Việt phát đúng lúc người trong video nói câu đó.
- Giọng đọc: mặc định 1 giọng cố định (Trúc Ly); tuỳ chọn `tts.voice = "auto"` để nam đọc giọng nam, nữ đọc giọng nữ.
- Nhận giọng: hết rớt chữ cuối câu và chốt muộn (luôn giải mã kèm 5 giây ngữ cảnh thật); gửi âm thanh theo phiên.
- Bộ dịch mặc định đổi sang quickmt-en-vi (CC-BY-4.0). vinai-translate (AGPL-3.0) chỉ còn là tuỳ chọn tự cài.
- Cài bằng 1 lệnh: `scripts\install.ps1`. Thêm `LICENSE` (MIT), `THIRD_PARTY_NOTICES.md`, CI.

## 0.1.x (2026-11-27 → 2026-11-28, nội bộ)
Pipeline theo luồng với model trên máy GPU qua SSH, VB-Cable, nút chế độ, extension bật / tắt.
