# Máy GPU riêng (không bắt buộc)

Live Translate chạy được hoàn toàn trên máy bạn. Thư mục này chỉ dành cho ai **có sẵn 1 máy Linux có GPU NVIDIA** và muốn
đẩy 3 model sang đó: tiếng Việt ra sớm hơn khoảng 1 giây và laptop gần như không tốn CPU.

| Đo trên cùng 1 đoạn mẫu 150 giây | Máy này (i7-13700H, chỉ CPU) | Máy GPU (RTX 3060) qua SSH |
|---|---|---|
| Dứt mẩu câu → nghe tiếng Việt (thường gặp) | ~1.7 s | ~0.8 s |
| CPU laptop | ~50 % | vài % |

## Dựng
Trên máy GPU (không cần sudo; cần conda / miniconda, ~11 GB đĩa, ~5.5 GB VRAM):
```
mkdir -p ~/live_translate && cd ~/live_translate      # chép các file trong thư mục server/ này vào đây
bash setup.sh          # tạo 2 môi trường, tải model
bash start.sh          # bật (app cũng tự bật khi cần)
bash stop.sh           # tắt, trả lại GPU
```
Máy chủ chỉ nghe ở `127.0.0.1` của máy GPU; laptop vào qua đường hầm SSH, không mở cổng nào ra mạng.

Trên laptop, ghi vào `config.local.toml` (file này không bị commit):
```toml
[engine]
mode = "auto"          # có máy GPU thì dùng; không tới được thì tự chạy trên máy này
ssh_host = "ten-hoac-ip-may-gpu"
ssh_port = 22
ssh_user = "ten-dang-nhap"
```
Đăng nhập bằng khoá SSH (nên dùng): `type %USERPROFILE%\.ssh\id_ed25519.pub | ssh ten-dang-nhap@may-gpu "cat >> ~/.ssh/authorized_keys"`.
Hoặc mật khẩu qua biến môi trường `GPU_SSH_PASS` (cần `pip install -e .[remote]`). Mật khẩu không bao giờ ghi vào file.

## Lưu ý giấy phép
`setup.sh` tải model dịch `vinai/vinai-translate-en2vi-v2` (**AGPL-3.0**) về máy GPU của bạn và chuyển sang CTranslate2.
Đây là việc bạn tự làm trên máy mình; repo này không chứa và không phân phối model đó. Muốn tránh AGPL, sửa `LT_MT_DIR`
trỏ tới 1 model CTranslate2 khác.

File: `lt_engine.py` (cửa vào, cổng 8017: đọc + dịch + chuyển tiếp nhận giọng), `asr_server.py` (nhận giọng, cổng 8018 nội bộ).
