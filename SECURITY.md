# Bảo mật

## App mở những cổng nào
Chỉ nghe ở `127.0.0.1` (máy khác không vào được):

| Cổng | Việc | Bảo vệ |
|---|---|---|
| 8765 | Điều khiển cho extension trình duyệt (bật / tắt, khớp hình) | Chỉ nhận yêu cầu có header `X-Live-Translate: 1` và không mang `Origin` của trang web: trang web không tự gắn được header này. Lệnh duy nhất là bật / tắt dịch và bật / tắt khớp hình |
| 8027 | Máy chủ model chạy tại chỗ (nhận giọng, dịch, đọc) | Không có xác thực; chỉ nhận từ chính máy này |
| 8017 | Đầu đường hầm SSH tới máy GPU riêng (chỉ khi bạn dùng máy GPU) | Như trên |

Đổi cổng: `control.http_port`, `local.port`, `engine.url` trong `config.toml` (đổi 8765 thì sửa cả `extension/`).

## Dữ liệu
- Âm thanh, chữ nhận ra, bản dịch đều xử lý trên máy bạn (hoặc máy GPU của chính bạn). Không có đo đạc từ xa.
- Ngoại lệ duy nhất: khi model dịch lỗi, app gửi **mẩu câu tiếng Anh** tới Google Dịch làm dự phòng. Tắt: `mt.backends = ["engine"]`.
- `logs\app.log` và `logs\metrics-*.csv` chứa chữ đã nhận ra và bản dịch. Chúng nằm trên máy bạn; xoá lúc nào cũng được.
- Mật khẩu SSH (nếu dùng) chỉ đọc từ biến môi trường hoặc hộp hỏi, không ghi ra file.

## Extension
Extension cần quyền chạy trên mọi trang để phủ hình trễ lên thẻ `<video>` (tính năng khớp hình). Nó không đọc nội dung trang,
không gửi gì ra ngoài; nó chỉ nói chuyện với `127.0.0.1:8765`.

## Báo lỗ hổng
Mở issue với nhãn `security`, hoặc dùng mục "Report a vulnerability" của GitHub nếu lỗi nhạy cảm.
