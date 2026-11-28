# Thành phần của bên thứ ba / Third-party notices

Mã nguồn của Live Translate theo giấy phép MIT (xem `LICENSE`). App **không kèm** model hay driver nào trong repo:
model được tải về máy người dùng ở lần chạy đầu, từ kho của chính tác giả model. Mỗi thành phần giữ giấy phép riêng của nó.

Đây là bản tổng hợp để tiện tra cứu, không phải tư vấn pháp lý. Trước khi dùng cho mục đích thương mại, hãy đọc giấy phép gốc ở các link dưới.

## Model (tải về khi chạy)

| Model | Dùng cho | Giấy phép | Nguồn | Ghi chú |
|---|---|---|---|---|
| NVIDIA Parakeet TDT 0.6B v2 (bản ONNX của istupakov) | Nhận giọng tiếng Anh | CC-BY-4.0 | https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2 · https://huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx | Phải ghi công NVIDIA |
| quickmt-en-vi | Dịch Anh → Việt (mặc định) | CC-BY-4.0 | https://huggingface.co/quickmt/quickmt-en-vi | Phải ghi công tác giả quickmt |
| VieNeu-TTS v3 Turbo (kèm giọng mẫu) | Đọc tiếng Việt | Apache-2.0 | https://huggingface.co/pnnbao-ump/VieNeu-TTS-v3-Turbo · https://github.com/pnnbao97/VieNeu-TTS | Thẻ model cấm nhái giọng người thật khi chưa được phép. App chỉ dùng giọng mẫu |
| Silero VAD | Dò tiếng nói | MIT | https://github.com/snakers4/silero-vad | |
| vinai-translate-en2vi-v2 | Dịch Anh → Việt (**tuỳ chọn, không mặc định**) | **AGPL-3.0** | https://huggingface.co/vinai/vinai-translate-en2vi-v2 | App không tải, không kèm, không chứa lại model này. Muốn dùng thì tự tải, tự chuyển sang CTranslate2 và trỏ `local.mt_model` tới thư mục đó; khi ấy bạn tự chịu các điều khoản AGPL |

## Thư viện Python (cài qua pip)

| Gói | Giấy phép | Dùng cho |
|---|---|---|
| onnxruntime | MIT | Chạy model ONNX |
| onnx-asr | MIT | Chạy Parakeet |
| CTranslate2 | MIT | Chạy model dịch |
| sentencepiece | Apache-2.0 | Tách từ cho model dịch |
| vieneu | Apache-2.0 | Bộ đọc tiếng Việt |
| sea-g2p, kaldi-native-fbank, tokenizers | Apache-2.0 | Phụ thuộc của bộ đọc |
| soundfile / PyYAML | BSD-3-Clause / MIT | Phụ thuộc của bộ đọc |
| soundcard | BSD-3-Clause | Thu loopback (cách thu phụ) |
| huggingface_hub | Apache-2.0 | Tải model |
| numpy | BSD-3-Clause | |
| soxr (python-soxr; libsoxr là LGPL-2.1) | LGPL-2.1-or-later | Đổi tần số lấy mẫu |
| sounddevice (PortAudio: MIT) | MIT | Thu / phát âm thanh |
| proc-tap | MIT | Thu tiếng theo từng app trên Windows |
| pycaw, comtypes, psutil | MIT / MIT / BSD-3-Clause | Âm lượng và thiết bị âm thanh của Windows |
| pystray | LGPL-3.0 | Biểu tượng khay hệ thống |
| Pillow | MIT-CMU (HPND) | Vẽ biểu tượng |
| requests | Apache-2.0 | Gọi máy chủ model |
| paramiko | LGPL-2.1 | Đường hầm SSH tới máy GPU (chỉ khi dùng máy GPU) |

## Không kèm theo

- **VB-CABLE** (VB-Audio, donationware, mã đóng): chỉ là cách thu âm dự phòng. App không cài, không phân phối. Tải tại https://vb-audio.com/Cable/ nếu cần.
- **Google Dịch** (điểm cuối web công khai): chỉ là đường dịch dự phòng khi model dịch lỗi; có thể tắt bằng `mt.backends = ["engine"]`.

## Dùng có trách nhiệm

App dịch và đọc lại âm thanh đang phát trên máy của chính bạn, cho mục đích nghe hiểu cá nhân. Việc ghi lại, phát lại
hay phân phối nội dung có bản quyền đã được dịch / lồng tiếng là trách nhiệm của người dùng theo luật nơi họ ở.
