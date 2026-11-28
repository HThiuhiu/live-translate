# Live Translate EN → VI

Obsidian: AI\Projects\Live Translate\

## Luật của repo
- **Không gọi API của AI / LLM trên mây** (OpenAI, Groq, DeepSeek, Claude...). Chỉ model tự chạy trên máy người dùng (hoặc máy GPU của chính họ) và API của app / công cụ (vd Google Dịch làm dự phòng). Không dùng Ollama.
- **Repo này sẽ công khai.** Không commit địa chỉ máy riêng, tên đăng nhập, mật khẩu, đường dẫn cá nhân. Cấu hình riêng của từng máy nằm ở `config.local.toml` (đã bị `.gitignore` bỏ qua). Mật khẩu SSH chỉ qua biến môi trường `GPU_SSH_PASS` hoặc khoá SSH.
- **Model mặc định phải có giấy phép cho phân phối lại** (MIT, Apache-2.0, CC-BY). Model AGPL / phi thương mại chỉ được là tuỳ chọn người dùng tự tải; ghi vào `THIRD_PARTY_NOTICES.md`.
- Đổi chính sách trễ (config `chunk.*`, `vad.*`, `asr.*`, `tts.*speed*`, `sync.*`, `local.*`) phải kèm số đo trước / sau (`bench` trên cùng 1 file, hoặc CSV trong `logs/`).
- Không tự thêm app vào mục chạy cùng Windows; không đổi cài đặt hệ thống mà không trả lại (loa mặc định, âm lượng riêng của app khác đều có file trạng thái để trả lại sau khi chết đột ngột).
- Code làm trên branch `ai/<việc>`, commit, không push, không merge (chỉ push khi người dùng bảo).
- Repo công khai: https://github.com/HThiuhiu/live-translate. `main` trên GitHub có lịch sử riêng, bắt đầu từ 1 commit sạch
  (0.2.0). Các nhánh cũ trong máy (`legacy-main`, `ai/*` tạo trước 0.2.0) có địa chỉ máy riêng trong lịch sử: **không bao giờ push**.
  Việc mới: tách nhánh từ `main`. Hook `.git/hooks/pre-push` (chỉ có trong máy) chặn push lịch sử cũ và chữ riêng trong `config.local.toml`.

## Lệnh
- Test: `.venv\Scripts\python -m pytest` (không cần thiết bị / mạng / model)
- Tự kiểm máy: `.venv\Scripts\python -m live_translate doctor`
- Chạy thử không cần loa: `.venv\Scripts\python -m live_translate bench --wav <file.wav> [--mode local|remote] [--sync]`
- Chạy thật có hạn giờ: `.venv\Scripts\python -m live_translate run --duration 120`
- Chạy nền có hạn giờ: `.venv\Scripts\pythonw -m live_translate tray --on --duration 40` (log: `logs\app.log`, `logs\engine.log`)
- Máy chủ model tại chỗ chạy tay (xem log trực tiếp): `.venv\Scripts\python -m live_translate serve`
- Cài từ đầu: `powershell -ExecutionPolicy Bypass -File scripts\install.ps1`

## Bản đồ code
- `live_translate/app.py`: bộ điều khiển chế độ TẮT (nhả hẳn âm thanh) <-> BẬT (dịch). Mọi nút đều gọi `App.toggle()`.
- `live_translate/remote/link.py`: chọn nơi chạy 3 model (`engine.mode`): máy này (`LocalEngine`, tiến trình con) hoặc máy GPU (đường hầm SSH); `auto` tự chuyển về máy này khi máy GPU không tới được.
- `live_translate/local_engine.py`: máy chủ model TẠI CHỖ (CPU), cùng giao thức HTTP với `server/lt_engine.py`. Parakeet int8 + quickmt + VieNeu ONNX.
- `live_translate/winperf.py`: xin Windows đừng hãm tốc tiến trình nền; đếm nhân mạnh.
- `live_translate/pipeline.py`: ghép các khâu + chính sách giữ trễ thấp + hẹn giờ phát khi khớp hình.
- `live_translate/asr/streamer.py`: chốt chữ theo luồng (LocalAgreement-2, luôn kèm ngữ cảnh thật). Phần khó nhất, có test riêng.
- `live_translate/asr/recognizer.py`: bộ nhận giọng (gửi theo phiên tới máy chủ model). `asr/pitch.py`: cao độ người nói (chỉ khi `tts.voice = "auto"`).
- `live_translate/text/chunker.py`: luật cắt mẩu câu đem dịch.
- `live_translate/audio/tap.py`: thu tiếng theo từng app (không driver) + hạ / trả âm lượng riêng của app nguồn.
- `live_translate/audio/`: mixer (trộn, hạ tiếng gốc, giữ trễ, bù lệch đồng hồ), session (chọn cách thu, tự nối lại tai nghe), devices (VB-Cable: đổi / trả loa mặc định).
- `live_translate/ui.py` (nút nổi), `control.py` (khay hệ thống, phím tắt, cổng điều khiển 8765 cho extension).
- `extension/`: extension Chrome / Edge (MV3). `bg.js` bật / tắt qua cổng 8765; `sync.js` giữ hình video trễ lại (khớp hình).
- `server/`: tuỳ chọn, chạy trên máy GPU riêng. `lt_engine.py` là cửa vào (cổng 8017), `asr_server.py` nhận giọng (8018, nội bộ).
- `scripts/`: `install.ps1` (cài 1 lệnh), `install-shortcuts.ps1`, `install-vbcable.ps1` (cách thu dự phòng).
- `docs/DESIGN.md`: kiến trúc + số đo + lý do. `docs/DESIGN-v0.md` + `reference/`: bản thiết kế và code demo ban đầu.
