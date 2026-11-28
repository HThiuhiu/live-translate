# Đóng góp

Cảm ơn bạn. Dự án nhỏ, luật cũng ít.

## Dựng môi trường
```
git clone <repo>
cd live-translate
powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -NoShortcut
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m pytest
```
Test không cần thiết bị âm thanh, mạng hay model.

## Luật của repo
- **Không gọi API AI / LLM trên mây.** Mọi model phải tự chạy được trên máy người dùng (hoặc máy GPU của chính họ).
- **Model mới phải có giấy phép cho phép phân phối lại** (MIT, Apache-2.0, CC-BY...). Model AGPL hay phi thương mại chỉ được là tuỳ chọn người dùng tự tải; ghi rõ trong `THIRD_PARTY_NOTICES.md`.
- **Đổi chính sách trễ phải kèm số đo trước / sau.** Dùng `LiveTranslate.cmd bench --wav <file.wav>` trên cùng 1 file; dán bảng vào mô tả PR. Các khoá liên quan: `chunk.*`, `vad.*`, `asr.*`, `tts.*speed*`, `sync.*`.
- Không thêm thứ gì tự chạy cùng Windows, tự đổi cài đặt hệ thống mà không trả lại, hay gửi dữ liệu ra ngoài.
- Không ghi mật khẩu, địa chỉ máy riêng vào file được commit. Cấu hình riêng nằm ở `config.local.toml` (đã bị bỏ qua).

## Bản đồ code
Xem mục *Bản đồ code* trong `CLAUDE.md` và `docs/DESIGN.md` (kiến trúc, số đo, lý do từng lựa chọn).

## Kiểu code
Python 3.11+, dòng tối đa ~130 ký tự, chú thích giải thích *vì sao* (nhất là các con số đo được). Mỗi lỗi đã gặp thật nên có 1 test giữ lại.
